use serde_json::Value;

use crate::error::Error;
use crate::oxml::engine::{self, Arg};
use crate::oxml::schema_generated::BASEOXMLELEMENT;
use crate::oxml::{CLASSES, class_by_name};
use crate::xml::Document;

fn deferred() -> Value {
    let path = format!(
        "{}/tests/fixtures/chart_oxml/deferred.json",
        env!("CARGO_MANIFEST_DIR")
    );
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

/// A tag whose class has `class` in its MRO, to call the members `class` defines on.
fn tag_deriving_from(class: usize) -> String {
    CLASSES
        .iter()
        .find(|c| c.mro.contains(&class) && !c.tags.is_empty())
        .map(|c| c.tags[0].to_owned())
        .unwrap_or_else(|| panic!("no tag for {}", CLASSES[class].name))
}

#[test]
fn orientation_dispatch_validates_the_actual_equality_accepted_value() {
    use crate::oxml::pyval::PyVal;

    let mut doc = Document::parse(
        br#"<c:catAx xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:scaling/></c:catAx>"#,
    )
    .unwrap();
    let root = doc.root();
    let class = class_by_name("BaseAxisElement").unwrap();
    let result = super::set_with_orientation_match(
        &mut doc,
        root,
        class,
        "orientation",
        &PyVal::Str("descending".to_owned()),
        Some(true),
    )
    .unwrap();
    assert!(matches!(result, Err(Error::Value(_))));
    let mut xml = Vec::new();
    doc.serialize(&mut xml);
    assert!(String::from_utf8(xml).unwrap().contains("<c:orientation/>"));
}

#[test]
fn every_chart_hand_member_has_an_arm_or_is_deferred() {
    let deferred = deferred();
    let (mut called, mut handed) = (0, 0);
    for (cid, c) in CLASSES.iter().enumerate() {
        if !c.module.starts_with("pptx.oxml.chart.") {
            continue;
        }
        for h in c.hand {
            let tag = tag_deriving_from(cid);
            let prefix = tag.split(':').next().unwrap();
            let uri = crate::xml::ns::uri_for_prefix(prefix).unwrap();
            let xml = format!("<{tag} xmlns:{prefix}=\"{uri}\"/>");
            let mut doc = Document::parse(xml.as_bytes()).unwrap();
            let el = doc.root();
            let outcome = engine::call(&mut doc, el, BASEOXMLELEMENT, h, Arg::None);
            match outcome {
                Err(Error::NotImplemented(m)) if m.contains("is written by hand upstream") => {
                    assert!(
                        deferred["members"].get(*h).is_some(),
                        "{}.{h} has no Python entry and is not deferred: {m}",
                        c.name
                    );
                    handed += 1;
                }
                _ => called += 1,
            }
        }
    }
    assert_eq!(called + handed, 77, "the chart hand members of the ledger");
    assert!(class_by_name("CT_PlotArea").is_some());
}

#[test]
fn the_deferred_list_is_exactly_the_members_without_an_entry() {
    let d = deferred();
    let mut names: Vec<_> = d["members"].as_object().unwrap().keys().cloned().collect();
    names.sort();
    assert_eq!(
        names,
        [
            "cat_pts",
            "iter_sers",
            "iter_xCharts",
            "new_chart",
            "new_dLbl",
            "new_dLbls",
            "new_dPt",
            "new_title"
        ]
    );
}
