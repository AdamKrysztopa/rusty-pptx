//! The chart part (`pptx/parts/chart.py`); its read operations are T26a's.

use super::workbook;
use crate::error::{Error, Result};
use crate::opc::constants::{ct, rt};
use crate::opc::package::{Owner, Package};
use crate::opc::{PartBody, PartId, PartKind};
use crate::table;
use crate::xml::{Document, NodeId};

pub const PARTNAME_TEMPLATE: &str = "/ppt/charts/chart%d.xml";

/// `ChartPart.new(chart_type, chart_data, package)` for chart XML and workbook bytes that are
/// already made: the part is named, parsed, and given its embedded workbook, and is related to
/// nothing. A failure leaves no part reachable from the package.
pub fn new_chart_part(pkg: &mut Package, xml: &[u8], xlsx_blob: Vec<u8>) -> Result<PartId> {
    let partname = pkg.next_partname(PARTNAME_TEMPLATE)?;
    let tree = Document::parse(xml)?;
    let part = pkg.add_part(
        partname,
        ct::DML_CHART,
        PartKind::Chart,
        PartBody::from_document(tree),
    );
    workbook::update_from_xlsx_blob(pkg, part, xlsx_blob)?;
    Ok(part)
}

/// `SlidePart.add_chart_part`: `new_chart_part`, then the slide's relationship to it; returns its rId.
pub fn add_chart_part(
    pkg: &mut Package,
    slide: PartId,
    xml: &[u8],
    xlsx_blob: Vec<u8>,
) -> Result<String> {
    let chart = new_chart_part(pkg, xml, xlsx_blob)?;
    Ok(pkg
        .rels_mut(Owner::Part(slide))
        .get_or_add(rt::CHART, chart))
}

/// `CT_GraphicalObjectFrame.chart_rId`: `None` for a frame without a chart.
pub fn chart_r_id(doc: &Document, frame: NodeId) -> Result<Option<String>> {
    if table::frame_chart(doc, frame)?.is_none() {
        return Ok(None);
    }
    table::frame_chart_r_id(doc, frame)?.str().map(Some)
}

/// `GraphicFrame.chart_part` over the slide part that holds `frame` (graphfrm.py:51-57).
pub fn chart_part_of(pkg: &Package, slide: PartId, frame: NodeId) -> Result<PartId> {
    match chart_r_id(pkg.xml(slide)?, frame)? {
        None => Err(Error::Value(
            "this graphic frame does not contain a chart".to_owned(),
        )),
        Some(r_id) => pkg.related_part(Owner::Part(slide), &r_id),
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::chart::xmlwriter::{
        self,
        tests::{NativeData, fixture_json},
    };
    use crate::opc::PackUri;
    use crate::xml::QName;

    pub(crate) const SLIDE_XML: &str =
        "<p:sld xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>";

    /// A package with one slide related to a layout, the shape of a blank-layout slide: the
    /// first relationship the slide adds is `rId2`.
    pub(crate) fn package_with_slide() -> (Package, PartId) {
        let mut pkg = Package::default_template().unwrap();
        let main = pkg.main_part().unwrap();
        let slide = pkg.add_part(
            PackUri::new("/ppt/slides/slide1.xml").unwrap(),
            ct::PML_SLIDE,
            PartKind::Slide,
            PartBody::from_document(Document::parse(SLIDE_XML.as_bytes()).unwrap()),
        );
        pkg.rels_mut(Owner::Part(main)).get_or_add(rt::SLIDE, slide);
        let layout = pkg
            .parts()
            .find(|(_, p)| p.content_type() == Some(ct::PML_SLIDE_LAYOUT))
            .map(|(id, _)| id)
            .unwrap();
        pkg.rels_mut(Owner::Part(slide))
            .get_or_add(rt::SLIDE_LAYOUT, layout);
        (pkg, slide)
    }

    /// `COLUMN_CLUSTERED` chart XML for the first golden category input.
    pub(crate) fn chart_xml() -> Vec<u8> {
        let mut src = NativeData::new(fixture_json("input/category__one.json"));
        xmlwriter::write(xmlwriter::WriterKind::Bar, 51, &mut src).unwrap()
    }

    fn reachable_chart_and_embedded(pkg: &Package) -> Vec<String> {
        let mut v: Vec<String> = pkg
            .iter_parts()
            .into_iter()
            .map(|p| pkg.partname(p).as_str().to_owned())
            .filter(|n| n.contains("/charts/") || n.contains("/embeddings/"))
            .collect();
        v.sort();
        v
    }

    // Probe 2026-11-24, oracle 1.0.2 (two add_chart calls on a blank-layout slide).
    #[test]
    fn two_charts_get_chart_and_sheet_numbers_in_order_and_slide_rids_after_the_layout() {
        let (mut pkg, slide) = package_with_slide();
        let r1 = add_chart_part(&mut pkg, slide, &chart_xml(), b"x1".to_vec()).unwrap();
        let r2 = add_chart_part(&mut pkg, slide, &chart_xml(), b"x2".to_vec()).unwrap();
        assert_eq!((r1.as_str(), r2.as_str()), ("rId2", "rId3"));
        assert_eq!(
            reachable_chart_and_embedded(&pkg),
            [
                "/ppt/charts/chart1.xml",
                "/ppt/charts/chart2.xml",
                "/ppt/embeddings/Microsoft_Excel_Sheet1.xlsx",
                "/ppt/embeddings/Microsoft_Excel_Sheet2.xlsx",
            ]
        );
        let c1 = pkg.related_part(Owner::Part(slide), "rId2").unwrap();
        assert_eq!(pkg.partname(c1).as_str(), "/ppt/charts/chart1.xml");
        assert_eq!(pkg.content_type(c1), Some(ct::DML_CHART));
        let c2 = pkg.related_part(Owner::Part(slide), "rId3").unwrap();
        let sheet = pkg.related_part(Owner::Part(c2), "rId1").unwrap();
        assert_eq!(
            pkg.partname(sheet).as_str(),
            "/ppt/embeddings/Microsoft_Excel_Sheet2.xlsx"
        );
        assert_eq!(&*pkg.blob(sheet).unwrap(), b"x2");
    }

    // An unrelated part is not reachable, so a chart part nobody related leaves the name free.
    #[test]
    fn a_new_chart_part_that_is_not_related_does_not_take_a_name() {
        let (mut pkg, slide) = package_with_slide();
        let lone = new_chart_part(&mut pkg, &chart_xml(), b"x".to_vec()).unwrap();
        assert_eq!(pkg.partname(lone).as_str(), "/ppt/charts/chart1.xml");
        let again = add_chart_part(&mut pkg, slide, &chart_xml(), b"x".to_vec()).unwrap();
        assert_eq!(again, "rId2");
        let c = pkg.related_part(Owner::Part(slide), "rId2").unwrap();
        assert_eq!(pkg.partname(c).as_str(), "/ppt/charts/chart1.xml");
    }

    // parts/chart.py:35-41: the XML is parsed by `load`, so malformed XML is the conformance
    // layer's error, and nothing was added to the package graph.
    #[test]
    fn malformed_xml_is_an_xml_syntax_error_and_nothing_is_reachable() {
        let (mut pkg, slide) = package_with_slide();
        let before = reachable_chart_and_embedded(&pkg);
        match add_chart_part(&mut pkg, slide, b"<c:chartSpace>", b"x".to_vec()) {
            Err(Error::XmlSyntax { .. }) => {}
            other => panic!("{other:?}"),
        }
        assert_eq!(reachable_chart_and_embedded(&pkg), before);
        assert_eq!(pkg.rels(Owner::Part(slide)).len(), 1);
        let ok = add_chart_part(&mut pkg, slide, &chart_xml(), b"x".to_vec()).unwrap();
        assert_eq!(ok, "rId2");
    }

    // Probe 2026-11-24, oracle 1.0.2: a series value of `object()` writes `<object object at 0x..>`
    // into `c:v`, which parses as "Specification mandates value for attribute object, line 40, column 39".
    #[test]
    fn a_value_whose_text_is_not_xml_fails_where_the_oracle_fails() {
        let mut input = fixture_json("input/category__one.json");
        let items = input["categories"]["items"].as_array().unwrap()[..1].to_vec();
        input["categories"]["items"] = items.into();
        input["categories"]["leaf_count"] = serde_json::json!({"v": 1});
        input["categories"]["levels"] = serde_json::json!([[[0, "a"]]]);
        input["series"] = serde_json::json!([input["series"][0].clone()]);
        input["series"][0]["name"] = "n".into();
        input["series"][0]["len"] = 1.into();
        input["series"][0]["values"] = serde_json::json!(["<object object at 0x7f0000000000>"]);
        let mut src = NativeData::new(input);
        let xml = xmlwriter::write(xmlwriter::WriterKind::Pie, 5, &mut src).unwrap();
        let (mut pkg, slide) = package_with_slide();
        match add_chart_part(&mut pkg, slide, &xml, b"x".to_vec()) {
            Err(Error::XmlSyntax { msg, line, col, .. }) => {
                assert!(
                    msg.starts_with("Specification mandates value for attribute object"),
                    "{msg}"
                );
                assert_eq!((line, col), (40, 39));
            }
            other => panic!("{other:?}"),
        }
        assert!(reachable_chart_and_embedded(&pkg).is_empty());
    }

    // parts/chart.py:26.
    #[test]
    fn partname_template_is_upstream() {
        assert_eq!(PARTNAME_TEMPLATE, "/ppt/charts/chart%d.xml");
        assert!(ct::DML_CHART.ends_with("drawingml.chart+xml"));
    }

    // features/steps/test_files/cht-charts.pptx, python-pptx 1.0.2 probe 2026-11-24: slide 0
    // holds one GraphicFrame, `chart_rId` "rId2", `chart_part` a ChartPart at /ppt/charts/chart1.xml.
    fn chart_deck() -> Package {
        let path = concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../features/steps/test_files/cht-charts.pptx"
        );
        Package::open(&std::fs::read(path).unwrap()).unwrap()
    }

    fn find_frame(doc: &Document) -> Option<NodeId> {
        let mut stack = vec![doc.root()];
        while let Some(n) = stack.pop() {
            if doc.name(n).unwrap().local().as_str() == "graphicFrame" {
                return Some(n);
            }
            stack.extend(doc.children(n).unwrap().collect::<Vec<_>>());
        }
        None
    }

    fn chart_frame(pkg: &Package) -> (PartId, NodeId) {
        pkg.iter_parts()
            .into_iter()
            .filter(|&p| pkg.part(p).body.is_xml())
            .find_map(|p| find_frame(pkg.xml(p).unwrap()).map(|f| (p, f)))
            .unwrap()
    }

    #[test]
    fn chart_r_id_of_chart_frame() {
        let pkg = chart_deck();
        let (slide, frame) = chart_frame(&pkg);
        assert_eq!(
            chart_r_id(pkg.xml(slide).unwrap(), frame)
                .unwrap()
                .as_deref(),
            Some("rId2")
        );
    }

    #[test]
    fn chart_r_id_of_table_frame_is_none() {
        let xml = concat!(
            r#"<p:graphicFrame xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main""#,
            r#" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphic>"#,
            r#"<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"/>"#,
            r#"</a:graphic></p:graphicFrame>"#
        );
        let doc = Document::parse(xml.as_bytes()).unwrap();
        assert_eq!(chart_r_id(&doc, doc.root()).unwrap(), None);
    }

    // python-pptx 1.0.2: `c:chart/@r:id` set to an rId the slide part lacks gives
    // KeyError("no relationship with key 'rId99'") for both chart_part and chart.
    #[test]
    fn chart_part_of_dangling_rid_is_key_error() {
        let mut pkg = chart_deck();
        let (slide, frame) = chart_frame(&pkg);
        let found = chart_part_of(&pkg, slide, frame).unwrap();
        assert_eq!(pkg.partname(found).as_str(), "/ppt/charts/chart1.xml");
        let doc = pkg.xml_mut(slide).unwrap();
        let chart = table::frame_chart(doc, frame).unwrap().unwrap();
        let r_id = QName::try_from_clark(
            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id",
        )
        .unwrap();
        doc.set_attr(chart, r_id, "rId99").unwrap();
        match chart_part_of(&pkg, slide, frame) {
            Err(Error::Key(text)) => assert_eq!(text, "no relationship with key 'rId99'"),
            other => panic!("{other:?}"),
        }
    }
}
