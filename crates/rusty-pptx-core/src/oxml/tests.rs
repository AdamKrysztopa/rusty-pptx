//! Expected values are pasted from python-pptx 1.0.2 probes.

use super::pyval::PyVal;
use super::schema_generated::ct_cat_ax;
use super::simpletypes::SimpleType as S;
use crate::error::Error;
use crate::xml::{Document, QName};

fn err(r: crate::error::Result<String>) -> String {
    match r {
        Err(Error::Type(m)) => format!("TypeError: {m}"),
        Err(Error::Value(m)) => format!("ValueError: {m}"),
        Err(Error::InvalidXml(m)) => format!("InvalidXmlError: {m}"),
        other => panic!("{other:?}"),
    }
}

#[test]
fn tuple_values_format_like_python_percent() {
    let t = |v: Vec<PyVal>| err(S::XsdBoolean.to_xml(&PyVal::Tuple(v)));
    assert_eq!(
        t(vec![PyVal::int(1), PyVal::int(2)]),
        "TypeError: not all arguments converted during string formatting"
    );
    assert_eq!(
        t(vec![]),
        "TypeError: not enough arguments for format string"
    );
    assert_eq!(
        t(vec![PyVal::int(5)]),
        "TypeError: only True or False (and possibly None) may be assigned, got '5'"
    );
}

#[test]
fn simple_type_messages_and_text() {
    assert_eq!(
        err(S::Percentage.to_xml(&PyVal::Str("x".into()))),
        "TypeError: value must be a number, got <class 'str'>"
    );
    assert_eq!(
        err(S::HexColorRGB.to_xml(&PyVal::Str("ab12".into()))),
        "ValueError: RGB string must be six characters long, got 'ab12'"
    );
    assert_eq!(S::Angle.to_xml(&PyVal::Float(-42.42)).unwrap(), "19054800");
    assert_eq!(
        S::PositiveFixedAngle
            .to_xml(&PyVal::Float(-427.42))
            .unwrap(),
        "17554800"
    );
    assert_eq!(
        err(S::TextFontScalePercentOrPercentString.to_xml(&PyVal::Float(f64::NAN))),
        "ValueError: cannot convert float NaN to integer"
    );
    assert_eq!(S::XsdInt.to_xml(&PyVal::Bool(true)).unwrap(), "True");
    assert_eq!(
        err(S::LineWidth.to_xml(&PyVal::int(20116801))),
        "ValueError: value must be in range 0-20116800 inclusive (0-1584 points), got 20116801"
    );
    assert_eq!(
        S::Coordinate.from_xml("1.5in").unwrap().repr().unwrap(),
        "1371600"
    );
    assert_eq!(
        S::Coordinate.from_xml("1.5in").unwrap().type_repr(),
        "<class 'pptx.util.Emu'>"
    );
    assert_eq!(
        err(S::Coordinate.from_xml("1xx").and_then(|v| v.repr())),
        "ValueError: invalid literal for int() with base 10: '1xx'"
    );
    assert_eq!(
        S::Percentage.from_xml("42.5%").unwrap().repr().unwrap(),
        "0.425"
    );
    assert_eq!(
        err(S::XsdBoolean.from_xml("yes").and_then(|v| v.repr())),
        "InvalidXmlError: value must be one of '1', '0', 'true' or 'false', got 'yes'"
    );
}

#[test]
fn generated_get_or_add_inserts_before_successors_and_hand_members_are_reported() {
    let mut d = Document::parse(b"<scratch/>").unwrap();
    let ax = d.create(QName::from_prefixed("c:catAx").unwrap());
    for t in ["c:numFmt", "c:txPr"] {
        let c = d.create(QName::from_prefixed(t).unwrap());
        d.append(ax, c).unwrap();
    }
    let crosses = ct_cat_ax::get_or_add_crosses(&mut d, ax).unwrap();
    assert_eq!(ct_cat_ax::get_or_add_crosses(&mut d, ax).unwrap(), crosses);
    let mut out = Vec::new();
    d.serialize_node(ax, &mut out).unwrap();
    assert_eq!(
        String::from_utf8(out).unwrap(),
        r#"<c:catAx xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:numFmt/><c:txPr/><c:crosses/></c:catAx>"#
    );
    // BaseAxisElement._new_title is ported (T26): the generated adder reaches it.
    let title = ct_cat_ax::get_or_add_title(&mut d, ax).unwrap();
    assert_eq!(
        d.name(title).unwrap(),
        QName::from_prefixed("c:title").unwrap()
    );
    assert_eq!(d.child_count(title).unwrap(), 2);
}

#[test]
fn an_unimplemented_hand_setter_does_not_read_the_property() {
    use super::engine::{self, Arg, Ret};

    let mut doc = Document::parse(
        br#"<p:oleObj xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:embed/></p:oleObj>"#,
    )
    .unwrap();
    let el = doc.root();
    let class = super::class_for_tag("p:oleObj").unwrap();
    assert!(matches!(
        engine::call_ref(&doc, el, class, "is_embedded"),
        Ok(Ret::Val(PyVal::Bool(true)))
    ));
    assert!(matches!(
        engine::call(&mut doc, el, class, "is_embedded", Arg::Value(&PyVal::None)),
        Err(Error::NotImplemented(_))
    ));
}

/// A hand member that is not ported yet is reported with its class and owner when a generated
/// adder reaches it. The members are found in the schema, so the test follows each port.
#[test]
fn an_unported_hand_new_member_is_reported_by_its_generated_adder() {
    use super::CLASSES;
    use super::engine::{self, Arg};
    let (mut total, mut reported, mut ported) = (0, 0, 0);
    for (cid, c) in CLASSES.iter().enumerate() {
        for (i, h) in c.hand.iter().enumerate() {
            let (Some(prop), Some(tag)) = (h.strip_prefix("_new_"), c.tags.first()) else {
                continue;
            };
            total += 1;
            let prefix = tag.split(':').next().unwrap();
            let uri = crate::xml::ns::uri_for_prefix(prefix).unwrap();
            let xml = format!("<{tag} xmlns:{prefix}=\"{uri}\"/>");
            let mut d = Document::parse(xml.as_bytes()).unwrap();
            let el = d.root();
            let adder = format!("_add_{prop}");
            match engine::call(&mut d, el, cid, &adder, Arg::Attrs(&[])) {
                Ok(_) => ported += 1,
                Err(Error::NotImplemented(m)) => {
                    assert_eq!(
                        m,
                        format!(
                            "{}.{}.{h} is written by hand upstream and is ported by {}",
                            c.module, c.name, c.hand_owners[i]
                        )
                    );
                    reported += 1;
                }
                Err(e) => panic!("{}.{}.{adder} failed unexpectedly: {e:?}", c.module, c.name),
            }
        }
    }
    assert!(
        total > 0,
        "no hand _new_ member exists to reach through its generated adder"
    );
    assert_eq!(reported + ported, total);
    assert!(
        reported > 0 || ported == total,
        "the NotImplemented path was never exercised and not every hand _new_ member is ported"
    );
}

#[test]
fn big_ints_hex_prefixes_and_reprs_follow_python() {
    use crate::py::{PyInt, repr_str};
    let big = PyVal::Int(PyInt::from_decimal(false, &format!("1{}", "0".repeat(40))));
    assert_eq!(S::Angle.to_xml(&big).unwrap(), "16800000");
    assert_eq!(
        err(S::XsdInt.to_xml(&big)),
        format!(
            "ValueError: value must be in range -2147483648 to 2147483647 inclusive, got 1{}",
            "0".repeat(40)
        )
    );
    assert_eq!(
        S::XsdInt
            .from_xml(&format!("1{}", "0".repeat(50)))
            .unwrap()
            .repr()
            .unwrap(),
        format!("1{}", "0".repeat(50))
    );
    assert_eq!(
        S::HexColorRGB.to_xml(&PyVal::Str("0x_ff0".into())).unwrap(),
        "0X_FF0"
    );
    assert_eq!(
        repr_str("\u{200b}x\u{85}\u{1f600}\u{d7ff}\u{a0}é"),
        "'\\u200bx\\x85\u{1f600}\\ud7ff\\xa0\u{e9}'"
    );
}
