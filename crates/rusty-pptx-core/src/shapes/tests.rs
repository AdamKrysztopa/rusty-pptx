use super::*;
use crate::oxml::pyval::PyVal;

// Expected values are pasted from python-pptx 1.0.2 probes (2026-11-22, CT_GroupShape and the
// shape elements parsed with `parse_xml`).
const NS: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"";

type Xfrm = Option<(i64, i64, Option<(i64, i64)>)>;

fn sp(id: u32, xfrm: Xfrm) -> String {
    let xf = match xfrm {
        None => String::new(),
        Some((x, y, ext)) => {
            let e = ext
                .map(|(cx, cy)| format!("<a:ext cx=\"{cx}\" cy=\"{cy}\"/>"))
                .unwrap_or_default();
            format!("<a:xfrm><a:off x=\"{x}\" y=\"{y}\"/>{e}</a:xfrm>")
        }
    };
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"S{id}\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr>{xf}</p:spPr></p:sp>"
    )
}

fn tree(tag: &str, kids: &[String]) -> Document {
    let xml = format!(
        "<{tag} {NS}><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"G\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}</{tag}>",
        kids.concat()
    );
    Document::parse(xml.as_bytes()).unwrap()
}

#[test]
fn c_nv_pr_is_the_first_child_of_the_non_visual_properties() {
    let doc = tree("p:grpSp", &[sp(2, None)]);
    let name = |el| match val(&doc, c_nv_pr(&doc, el).unwrap(), "name").unwrap() {
        PyVal::Str(s) => s,
        other => panic!("not text: {other:?}"),
    };
    assert_eq!(name(doc.root()), "G");
    let second = doc.children(doc.root()).unwrap().nth(2).unwrap();
    assert_eq!(name(second), "S2");
}

fn text(v: &PyVal) -> String {
    match v {
        PyVal::None => "None".into(),
        PyVal::Int(i) => format!("{i:?}"),
        PyVal::Length { emu, .. } => format!("Emu({emu:?})"),
        other => format!("{other:?}"),
    }
}

fn extents_text(doc: &Document) -> Result<Vec<String>> {
    Ok(child_extents(doc, doc.root())?.iter().map(text).collect())
}

fn type_error(r: Result<Vec<String>>) -> String {
    match r {
        Err(Error::Type(m)) => m,
        other => panic!("expected TypeError, got {other:?}"),
    }
}

#[test]
fn child_extents_are_the_bounding_box_with_emu_origin_and_int_size() {
    let doc = tree(
        "p:grpSp",
        &[
            sp(2, Some((10, 20, Some((30, 40))))),
            sp(3, Some((5, 50, Some((100, 10))))),
        ],
    );
    let [x, y, cx, cy] = child_extents(&doc, doc.root()).unwrap();
    assert!(matches!(&x, PyVal::Length { emu, .. } if *emu == PyInt::Small(5)));
    assert!(matches!(&y, PyVal::Length { emu, .. } if *emu == PyInt::Small(20)));
    assert!(matches!(&cx, PyVal::Int(i) if *i == PyInt::Small(100)));
    assert!(matches!(&cy, PyVal::Int(i) if *i == PyInt::Small(40)));
}

#[test]
fn child_extents_of_an_empty_group_are_four_emu_zeros() {
    let doc = tree("p:grpSp", &[]);
    let got = child_extents(&doc, doc.root()).unwrap();
    assert!(
        got.iter()
            .all(|v| matches!(v, PyVal::Length { emu, .. } if *emu == PyInt::Small(0)))
    );
}

// Probe 2026-11-22 (python-pptx 1.0.2): the same inputs through CT_GroupShape/BaseShapeElement
// members parsed with parse_xml; the values and messages below are what it printed.
#[test]
fn a_child_without_extents_raises_the_type_error_python_does() {
    let one = tree("p:grpSp", &[sp(2, None)]);
    assert_eq!(
        type_error(extents_text(&one)),
        "unsupported operand type(s) for +: 'NoneType' and 'NoneType'"
    );
    let none_first = tree("p:grpSp", &[sp(2, None), sp(3, Some((1, 2, Some((3, 4)))))]);
    assert_eq!(
        type_error(extents_text(&none_first)),
        "'<' not supported between instances of 'Emu' and 'NoneType'"
    );
    let none_second = tree("p:grpSp", &[sp(3, Some((1, 2, Some((3, 4))))), sp(2, None)]);
    assert_eq!(
        type_error(extents_text(&none_second)),
        "'<' not supported between instances of 'NoneType' and 'Emu'"
    );
    let off_only = tree("p:grpSp", &[sp(2, Some((1, 2, None)))]);
    assert_eq!(
        type_error(extents_text(&off_only)),
        "unsupported operand type(s) for +: 'Emu' and 'NoneType'"
    );
    let two_none = tree("p:grpSp", &[sp(2, None), sp(3, None)]);
    assert_eq!(
        type_error(extents_text(&two_none)),
        "'<' not supported between instances of 'NoneType' and 'NoneType'"
    );
}

#[test]
fn recalculate_extents_writes_the_group_and_child_transform() {
    let mut doc = tree("p:spTree", &[]);
    let group = format!(
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"3\" name=\"G\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}{}</p:grpSp>",
        sp(2, Some((10, 20, Some((30, 40))))),
        sp(4, Some((5, 50, Some((100, 10)))))
    );
    let grp = detached(&mut doc, &format!("<p:x {NS}>{group}</p:x>")).unwrap();
    let grp = doc.children(grp).unwrap().next().unwrap();
    let root = doc.root();
    doc.append(root, grp).unwrap();
    recalculate_extents(&mut doc, grp).unwrap();
    let mut out = Vec::new();
    doc.serialize_node(grp, &mut out).unwrap();
    let xml = String::from_utf8(out).unwrap();
    assert!(xml.contains("<a:off x=\"5\" y=\"20\"/><a:ext cx=\"100\" cy=\"40\"/><a:chOff x=\"5\" y=\"20\"/><a:chExt cx=\"100\" cy=\"40\"/>"), "{xml}");
}

// Probe 2026-11-23 (python-pptx 1.0.2, CPython 3.13.11): one group holding one shape at (10, 20, 30, 40),
// `add_shape` at recursion limits 8 to 39 with `_recalculate_extents` the caller: limits up to 12 write
// nothing, 13 writes only `chOff.x` (`self.chOff.x = self.x = x` fails at `self.x`), 14 and up write all
// eight. The same holds for the outermost group of 2, 12 and 40 nested groups (tests/test_recursion_c_stack.py).
#[test]
fn recalculate_extents_with_little_room_writes_what_upstream_does_before_the_recursion_error() {
    let outcome = |room: usize| {
        let mut doc = tree("p:spTree", &[]);
        let group = format!(
            "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"3\" name=\"G\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}</p:grpSp>",
            sp(2, Some((10, 20, Some((30, 40)))))
        );
        let grp = detached(&mut doc, &format!("<p:x {NS}>{group}</p:x>")).unwrap();
        let grp = doc.children(grp).unwrap().next().unwrap();
        let root = doc.root();
        doc.append(root, grp).unwrap();
        let stopped = recalculate_extents_within(&mut doc, grp, room).unwrap();
        let mut out = Vec::new();
        doc.serialize_node(grp, &mut out).unwrap();
        (stopped, String::from_utf8(out).unwrap())
    };
    let (stopped, xml) = outcome(0);
    assert!(stopped && !xml.contains("chOff"), "{xml}");
    let (stopped, xml) = outcome(9);
    assert!(stopped && !xml.contains("chOff"), "{xml}");
    let (stopped, xml) = outcome(10);
    assert!(
        stopped && xml.contains("<p:grpSpPr><a:xfrm><a:chOff x=\"10\"/></a:xfrm></p:grpSpPr>"),
        "{xml}"
    );
    let (stopped, xml) = outcome(11);
    assert!(
        !stopped && xml.contains("<a:off x=\"10\" y=\"20\"/>"),
        "{xml}"
    );
    assert!(!outcome(usize::MAX).0);
}

#[test]
fn recalculate_extents_of_a_shape_tree_does_nothing_and_of_a_loose_group_is_an_attribute_error() {
    let mut tree_doc = tree("p:spTree", &[sp(2, Some((1, 1, Some((1, 1)))))]);
    let root = tree_doc.root();
    recalculate_extents(&mut tree_doc, root).unwrap();
    let mut loose = tree("p:grpSp", &[]);
    let root = loose.root();
    let Err(Error::Attribute(m)) = recalculate_extents(&mut loose, root) else {
        panic!("expected AttributeError");
    };
    assert_eq!(
        m,
        "'NoneType' object has no attribute 'recalculate_extents'"
    );
}

#[test]
fn next_shape_id_fills_gaps_from_one_and_max_shape_id_is_the_largest() {
    let doc = tree("p:spTree", &[sp(2, None), sp(4, None), sp(5, None)]);
    assert_eq!(next_shape_id(&doc, doc.root()).unwrap(), 3);
    assert_eq!(max_shape_id(&doc, doc.root()).unwrap(), PyInt::Small(5));
    let empty = tree("p:spTree", &[]);
    assert_eq!(next_shape_id(&empty, empty.root()).unwrap(), 2);
    assert_eq!(max_shape_id(&empty, empty.root()).unwrap(), PyInt::Small(1));
}

fn shape(xfrm: Xfrm) -> (Document, NodeId) {
    let xml = sp(2, xfrm).replacen("<p:sp>", &format!("<p:sp {NS}>"), 1);
    let doc = Document::parse(xml.as_bytes()).unwrap();
    let root = doc.root();
    (doc, root)
}

// Probe 2026-11-22 (python-pptx 1.0.2): the same inputs through CT_GroupShape/BaseShapeElement
// members parsed with parse_xml; the values and messages below are what it printed.
#[test]
fn xfrm_attributes_read_as_upstream_does() {
    let (doc, el) = shape(Some((1, 2, Some((3, 4)))));
    assert_eq!(
        text(&get_xfrm_attr(&doc, el, "x").unwrap()),
        "Emu(Small(1))"
    );
    assert_eq!(
        text(&get_xfrm_attr(&doc, el, "cx").unwrap()),
        "Emu(Small(3))"
    );
    assert!(matches!(rot(&doc, el).unwrap(), PyVal::Float(f) if f == 0.0));
    assert!(matches!(
        flip(&doc, el, "flipH").unwrap(),
        PyVal::Bool(false)
    ));
    let (doc, el) = shape(None);
    assert_eq!(text(&get_xfrm_attr(&doc, el, "x").unwrap()), "None");
    assert!(matches!(rot(&doc, el).unwrap(), PyVal::Float(f) if f == 0.0));
    assert!(matches!(
        flip(&doc, el, "flipH").unwrap(),
        PyVal::Bool(false)
    ));
    assert!(xfrm(&doc, el).unwrap().is_none());
}

#[test]
fn setting_a_position_adds_the_transform_and_a_zero_other_coordinate() {
    let (mut doc, el) = shape(None);
    set_xfrm_attr(&mut doc, el, "x", &PyVal::int(100)).unwrap();
    let mut out = Vec::new();
    doc.serialize_node(el, &mut out).unwrap();
    assert!(
        String::from_utf8(out)
            .unwrap()
            .contains("<a:xfrm><a:off x=\"100\" y=\"0\"/></a:xfrm>")
    );
    set_rot(&mut doc, el, &PyVal::Float(-45.0)).unwrap();
    set_xfrm_attr(&mut doc, el, "flipH", &PyVal::Bool(true)).unwrap();
    let mut out = Vec::new();
    doc.serialize_node(el, &mut out).unwrap();
    assert!(
        String::from_utf8(out)
            .unwrap()
            .contains("<a:xfrm rot=\"18900000\" flipH=\"1\">")
    );
    assert!(matches!(rot(&doc, el).unwrap(), PyVal::Float(f) if f == 315.0));
}

// Probe 2026-11-22 (python-pptx 1.0.2): the same inputs through CT_GroupShape/BaseShapeElement
// members parsed with parse_xml; the values and messages below are what it printed.
#[test]
fn a_bad_coordinate_is_the_upstream_type_or_value_error() {
    let (mut doc, el) = shape(None);
    let Err(Error::Type(m)) = set_xfrm_attr(&mut doc, el, "x", &PyVal::Str("a".into())) else {
        panic!("expected TypeError");
    };
    assert_eq!(m, "value must be an integral type, got <class 'str'>");
    let Err(Error::Value(m)) = set_xfrm_attr(&mut doc, el, "cx", &PyVal::int(-1)) else {
        panic!("expected ValueError");
    };
    assert_eq!(
        m,
        "value must be in range 0 to 27273042316900 inclusive, got -1"
    );
}

#[test]
fn guides_are_rewritten_and_listed() {
    let xml = format!(
        "<a:prstGeom {NS} prst=\"roundRect\"><a:avLst><a:gd name=\"adj\" fmla=\"val 7\"/></a:avLst></a:prstGeom>"
    );
    let mut doc = Document::parse(xml.as_bytes()).unwrap();
    let g = doc.root();
    assert_eq!(gd_lst(&doc, g).unwrap().len(), 1);
    let av = reset_av_lst(&mut doc, g).unwrap();
    assert!(gd_lst(&doc, g).unwrap().is_empty());
    let gd = add_gd(&mut doc, av, &PyVal::Str("adj".into())).unwrap();
    set_fmla(&mut doc, gd, &PyVal::Str("val 12500".into())).unwrap();
    let mut out = Vec::new();
    doc.serialize_node(g, &mut out).unwrap();
    assert!(
        String::from_utf8(out)
            .unwrap()
            .contains("<a:avLst><a:gd name=\"adj\" fmla=\"val 12500\"/></a:avLst>")
    );
}

// Pasted from python-pptx 1.0.2 `CT_Connector.new_cxnSp` and `CT_Shape.new_freeform_sp` (probe 2026-11-22).
const CXN_EXPECTED: &str = concat!(
    "<p:cxnSp xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">\n",
    "  <p:nvCxnSpPr>\n",
    "    <p:cNvPr id=\"7\" name=\"Connector 6\"/>\n",
    "    <p:cNvCxnSpPr/>\n",
    "    <p:nvPr/>\n",
    "  </p:nvCxnSpPr>\n",
    "  <p:spPr>\n",
    "    <a:xfrm FLIP>\n",
    "      <a:off x=\"1\" y=\"2\"/>\n",
    "      <a:ext cx=\"3\" cy=\"4\"/>\n",
    "    </a:xfrm>\n",
    "    <a:prstGeom prst=\"line\">\n",
    "      <a:avLst/>\n",
    "    </a:prstGeom>\n",
    "  </p:spPr>\n",
    "  <p:style>\n",
    "    <a:lnRef idx=\"2\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:lnRef>\n",
    "    <a:fillRef idx=\"0\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:fillRef>\n",
    "    <a:effectRef idx=\"1\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:effectRef>\n",
    "    <a:fontRef idx=\"minor\">\n",
    "      <a:schemeClr val=\"tx1\"/>\n",
    "    </a:fontRef>\n",
    "  </p:style>\n",
    "</p:cxnSp>"
);

fn cxn(flip_h: bool, flip_v: bool) -> String {
    cxn_sp_xml(&CxnFields {
        id: "7",
        name: "Connector 6",
        prst: "line",
        x: "1",
        y: "2",
        cx: "3",
        cy: "4",
        flip_h,
        flip_v,
    })
}

#[test]
fn a_connector_element_is_the_upstream_template_with_each_flip_marked_in_the_transform() {
    for (h, v, flip) in [
        (false, false, ""),
        (true, false, " flipH=\"1\""),
        (false, true, " flipV=\"1\""),
        (true, true, " flipH=\"1\" flipV=\"1\""),
    ] {
        assert_eq!(cxn(h, v), CXN_EXPECTED.replace(" FLIP", flip));
    }
}

#[test]
fn a_connector_element_takes_its_values_as_given_without_escaping() {
    let xml = cxn_sp_xml(&CxnFields {
        id: "7.5",
        name: "<&>",
        prst: "li\"ne",
        x: "-1",
        y: "1e+20",
        cx: "",
        cy: "x",
        flip_h: false,
        flip_v: false,
    });
    assert!(xml.contains("<p:cNvPr id=\"7.5\" name=\"<&>\"/>"));
    assert!(xml.contains("<a:off x=\"-1\" y=\"1e+20\"/>"));
    assert!(xml.contains("<a:ext cx=\"\" cy=\"x\"/>"));
    assert!(xml.contains("<a:prstGeom prst=\"li\"ne\">"));
}

// The template and slot order are those of pptx/oxml/shapes/autoshape.py:295 (python-pptx 1.0.2); the
// probe printed the parsed element for `new_freeform_sp(7, "Freeform 6", 1, 2, 3, 4)`.
#[test]
fn the_freeform_template_has_six_slots_in_upstream_order_and_an_empty_path_list() {
    let slots: Vec<&str> = FREEFORM_SP_TMPL
        .match_indices('%')
        .map(|(i, _)| &FREEFORM_SP_TMPL[i..i + 2])
        .collect();
    assert_eq!(slots, ["%d", "%s", "%d", "%d", "%d", "%d"]);
    assert!(FREEFORM_SP_TMPL.contains("      <a:pathLst/>\n    </a:custGeom>"));
    assert!(FREEFORM_SP_TMPL.contains("<p:cNvPr id=\"%d\" name=\"%s\"/>"));
    assert!(FREEFORM_SP_TMPL.ends_with("</p:sp>"));
}

const TWO_128: &str = "340282366920938463463374607431768211456";
const TWO_128_PLUS_10: &str = "340282366920938463463374607431768211466";

fn sp_big(id: u32, x: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"S{id}\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x=\"{x}\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></a:xfrm></p:spPr></p:sp>"
    )
}

fn deep_tree(depth: usize) -> (Document, NodeId) {
    let mut doc = Document::parse(format!("<p:spTree {NS}/>").as_bytes()).unwrap();
    let mut parent = doc.root();
    for _ in 0..depth {
        let child = doc.create(QName::from_prefixed("p:extLst").unwrap());
        doc.append(parent, child).unwrap();
        parent = child;
    }
    doc.set_attr(parent, QName::from_parts(None, "id"), "7")
        .unwrap();
    (doc, parent)
}

#[test]
fn used_ids_walks_a_deep_tree_without_recursion() {
    std::thread::Builder::new()
        .stack_size(64 * 1024)
        .spawn(|| {
            let (doc, deepest) = deep_tree(20_000);
            assert_eq!(max_shape_id(&doc, doc.root()).unwrap(), PyInt::Small(7));
            assert_eq!(next_shape_id(&doc, doc.root()).unwrap(), 1);
            assert_eq!(max_shape_id(&doc, deepest).unwrap(), PyInt::Small(7));
            assert_eq!(crate::slide::max_shape_id(&doc).unwrap(), PyInt::Small(7));
        })
        .unwrap()
        .join()
        .unwrap();
}

#[test]
fn used_ids_of_a_removed_element_search_the_document_it_left() {
    let mut doc = tree("p:spTree", &[sp(2, None), sp(5, None)]);
    let group = doc.create(QName::from_prefixed("p:grpSp").unwrap());
    doc.append(doc.root(), group).unwrap();
    doc.remove(group).unwrap();
    assert_eq!(max_shape_id(&doc, group).unwrap(), PyInt::Small(5));
    assert_eq!(next_shape_id(&doc, group).unwrap(), 3);
}

#[test]
fn child_extents_of_big_coordinates_are_exact() {
    let doc = tree(
        "p:spTree",
        &[sp_big(2, TWO_128_PLUS_10), sp_big(3, TWO_128)],
    );
    assert_eq!(
        extents_text(&doc).unwrap(),
        [
            format!("Emu(Big(\"{TWO_128}\"))"),
            "Emu(Small(0))".to_owned(),
            "Small(11)".to_owned(),
            "Small(1)".to_owned(),
        ]
    );
}

#[test]
fn pyint_arithmetic_is_exact_across_the_i128_boundary() {
    let max = PyInt::Small(i128::MAX);
    let one = PyInt::Small(1);
    let beyond = max.plus(&one);
    assert_eq!(
        beyond,
        PyInt::Big("170141183460469231731687303715884105728".to_owned())
    );
    assert_eq!(beyond.minus(&one), max);
    assert_eq!(beyond.minus(&beyond), PyInt::Small(0));
    assert_eq!(PyInt::Small(i128::MIN).negated(), beyond);
    assert_eq!(
        beyond.negated().minus(&one),
        PyInt::Big("-170141183460469231731687303715884105729".to_owned())
    );
    let small_from_big =
        PyInt::Big(TWO_128.to_owned()).minus(&PyInt::Big(TWO_128_PLUS_10.to_owned()));
    assert_eq!(small_from_big, PyInt::Small(-10));
}

#[test]
fn a_huge_int_keeps_its_exact_residue_order_and_sign() {
    let huge = |neg: bool, hex: &str| PyInt::Huge {
        neg,
        hex: hex.to_owned(),
    };
    let two_80 = huge(false, "100000000000000000000");
    assert_eq!(
        two_80.rem_euclid(360),
        (1u128 << 80).rem_euclid(360) as i128
    );
    assert_eq!(
        huge(true, "100000000000000000000").rem_euclid(360),
        360 - (1u128 << 80).rem_euclid(360) as i128
    );
    assert_eq!(two_80.saturated(), i128::MAX);
    assert_eq!(huge(true, "1").saturated(), i128::MIN);
    assert_eq!(two_80.to_f64(), None);
    let bigger = huge(false, "1000000000000000000000");
    assert_eq!(
        crate::slide::pyint_cmp(&bigger, &two_80),
        std::cmp::Ordering::Greater
    );
    assert_eq!(
        crate::slide::pyint_cmp(&two_80, &PyInt::Small(i128::MAX)),
        std::cmp::Ordering::Less
    );
    assert_eq!(
        crate::slide::pyint_cmp(&huge(true, "100000000000000000000"), &PyInt::Small(-5)),
        std::cmp::Ordering::Less
    );
    assert_eq!(two_80.digits_unchecked(), "1208925819614629174706176");
    assert_eq!(
        two_80.plus(&PyInt::Small(1)).digits_unchecked(),
        "1208925819614629174706177"
    );
}

#[test]
fn no_decimal_text_is_made_of_a_huge_int_above_the_limit() {
    let huge = PyInt::Huge {
        neg: false,
        hex: "1".to_owned() + &"0".repeat(20_000),
    };
    crate::py::set_int_digit_limit(640);
    let shown = crate::py::int_to_str(&huge);
    let message = crate::oxml::pyval::percent1("got '%s'", &PyVal::Int(huge.clone()));
    let direct = crate::py::int_to_str(&huge);
    crate::py::set_int_digit_limit(4300);
    assert!(matches!(&shown, Err(n) if *n == huge));
    assert!(matches!(message, Err(Error::IntText(n)) if n == huge));
    assert!(direct.is_err());
}

#[test]
fn placeholder_must_not_become_digits_in_a_numeric_comparison() {
    crate::py::set_int_digit_limit(640);
    let huge = PyInt::Huge {
        neg: false,
        hex: "1".to_owned() + &"0".repeat(600),
    };
    let negated = huge.negated();
    let comparison =
        crate::slide::pyint_cmp(&negated, &PyInt::Big("-".to_owned() + &"9".repeat(100)));
    let sum = huge.plus(&PyInt::Small(1));
    let sum_vs_huge = crate::slide::pyint_cmp(&sum, &huge);
    let doubled = huge.mul_small(2);
    let doubled_vs_huge = crate::slide::pyint_cmp(&doubled, &huge);
    crate::py::set_int_digit_limit(4300);
    assert_eq!(comparison, std::cmp::Ordering::Less, "negated={negated:?}");
    assert_eq!(sum_vs_huge, std::cmp::Ordering::Greater);
    assert_eq!(doubled_vs_huge, std::cmp::Ordering::Greater);
}
