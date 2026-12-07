use super::*;
use crate::error::Error;
use crate::oxml::pyval::PyVal;

// Expected values are pasted from python-pptx 1.0.2 probes (2026-11-22): `CT_Picture.new_pic(7,
// "Picture 6", "d", "rId9", 100, 200, 300, 400)` and `pic._fill_cropping(...)`.

fn pic() -> Document {
    let xml = PIC_TMPL
        .replacen("%d", "7", 1)
        .replacen("%s", "Picture 6", 1)
        .replacen("%s", "d", 1)
        .replacen("%s", "rId9", 1)
        .replacen("%d", "100", 1)
        .replacen("%d", "200", 1)
        .replacen("%d", "300", 1)
        .replacen("%d", "400", 1);
    Document::parse(xml.as_bytes()).unwrap()
}

fn xml_of(doc: &Document, el: NodeId) -> String {
    let mut out = Vec::new();
    doc.serialize_node(el, &mut out).unwrap();
    String::from_utf8(out).unwrap()
}

fn ratio(w: i64, h: i64) -> f64 {
    w as f64 / h as f64
}

#[test]
fn a_view_narrower_than_the_image_crops_left_and_right() {
    assert_eq!(
        fill_cropping(ratio(300, 300), ratio(400, 300)),
        Some([0.125, 0.0, 0.125, 0.0])
    );
}

#[test]
fn a_view_wider_than_the_image_crops_top_and_bottom() {
    assert_eq!(
        fill_cropping(ratio(300, 300), ratio(300, 400)),
        Some([0.0, 0.125, 0.0, 0.125])
    );
    assert_eq!(
        fill_cropping(ratio(2, 1), ratio(1, 1)),
        Some([0.0, 0.25, 0.0, 0.25])
    );
}

// Probe 2026-11-22 (python-pptx 1.0.2): `pic._fill_cropping((0, 5), (-3, 3))`, `((-1, 1), (0, 5))` and
// `((-1, 1), (0.0, -5))` each raise `ZeroDivisionError: float division by zero`.
#[test]
fn a_zero_divisor_is_refused_where_python_divides() {
    assert_eq!(fill_cropping(ratio(-3, 3), ratio(0, 5)), None);
    assert_eq!(fill_cropping(ratio(0, 5), ratio(-1, 1)), None);
    assert_eq!(fill_cropping(-0.0, -5.0), None);
    assert_eq!(fill_cropping(0.0, -5.0), None);
}

#[test]
fn equal_ratios_crop_nothing_and_so_do_unordered_ones() {
    assert_eq!(fill_cropping(1.0, 1.0), Some([0.0; 4]));
    assert_eq!(fill_cropping(f64::NAN, 1.0), Some([0.0; 4]));
}

#[test]
fn a_zero_width_image_crops_top_and_bottom_by_half() {
    assert_eq!(
        fill_cropping(ratio(3, 3), ratio(0, 5)),
        Some([0.0, 0.5, 0.0, 0.5])
    );
}

#[test]
fn the_blip_embed_is_the_r_id_and_absent_parts_are_none() {
    let doc = pic();
    assert!(matches!(blip_r_id(&doc, doc.root()).unwrap(), PyVal::Str(s) if &*s == "rId9"));
    let bare = Document::parse(
        br#"<p:pic xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:nvPicPr><p:cNvPr id="1" name="x"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill><a:blip/></p:blipFill><p:spPr/></p:pic>"#,
    )
    .unwrap();
    assert!(matches!(
        blip_r_id(&bare, bare.root()).unwrap(),
        PyVal::None
    ));
}

#[test]
fn a_picture_without_blip_fill_is_invalid_xml() {
    let doc = Document::parse(
        br#"<p:pic xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:nvPicPr/></p:pic>"#,
    )
    .unwrap();
    assert!(matches!(
        blip_r_id(&doc, doc.root()),
        Err(Error::InvalidXml(_))
    ));
}

#[test]
fn a_side_without_src_rect_reads_zero_and_setting_adds_it_before_stretch() {
    let mut doc = pic();
    let root = doc.root();
    for side in ["l", "t", "r", "b"] {
        assert!(matches!(
            src_rect_value(&doc, root, side).unwrap(),
            PyVal::Float(f) if f == 0.0
        ));
    }
    set_src_rect(&mut doc, root, "l", &PyVal::Float(0.25)).unwrap();
    let xml = xml_of(&doc, root);
    assert!(
        xml.contains("<a:blip r:embed=\"rId9\"/><a:srcRect l=\"25000\"/><a:stretch>"),
        "{xml}"
    );
    assert!(matches!(
        src_rect_value(&doc, root, "l").unwrap(),
        PyVal::Float(f) if f == 0.25
    ));
    set_src_rect(&mut doc, root, "b", &PyVal::int(1)).unwrap();
    assert!(xml_of(&doc, root).contains("<a:srcRect l=\"25000\" b=\"100000\"/>"));
    assert!(matches!(
        src_rect_value(&doc, root, "b").unwrap(),
        PyVal::Float(f) if f == 1.0
    ));
}

#[test]
fn a_rejected_side_value_still_leaves_the_added_src_rect() {
    let mut doc = pic();
    let root = doc.root();
    let bad = PyVal::Str("x".into());
    assert!(set_src_rect(&mut doc, root, "b", &bad).is_err());
    assert!(xml_of(&doc, root).contains("<a:srcRect/>"));
}

#[test]
fn the_outline_is_absent_until_added_and_then_last_in_sp_pr() {
    let mut doc = pic();
    let root = doc.root();
    assert!(ln(&doc, root).unwrap().is_none());
    let added = get_or_add_ln(&mut doc, root).unwrap();
    assert_eq!(ln(&doc, root).unwrap(), Some(added));
    assert!(xml_of(&doc, root).contains("</a:prstGeom><a:ln/></p:spPr>"));
}

// Probe 2026-11-22 (python-pptx 1.0.2): `CT_Picture._pic_tmpl()`, `_pic_ph_tmpl()` and
// `_pic_video_tmpl()` printed with `json.dumps`; the counts below are their `%` placeholders.
#[test]
fn the_templates_carry_the_namespaces_in_declared_order() {
    assert!(PIC_TMPL.starts_with("<p:pic xmlns:a="));
    assert!(PIC_PH_TMPL.starts_with("<p:pic xmlns:p="));
    assert!(PIC_VIDEO_TMPL.starts_with("<p:pic xmlns:a="));
    assert_eq!(PIC_TMPL.matches('%').count(), 8);
    assert_eq!(PIC_PH_TMPL.matches('%').count(), 4);
    assert_eq!(PIC_VIDEO_TMPL.matches('%').count(), 9);
}
