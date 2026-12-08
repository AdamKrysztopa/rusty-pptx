//! Decks built from literal XML, one feature each.

use super::lean::read_with;
use super::model::{DeckModel, RunModel, Span, Underline};
use super::{FastError, extract};
use crate::opc::Package;
use crate::opc::zipio::{Deflated, ZipWriter};

mod bullets;
mod fp7;

pub(super) const NS: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" \
     xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\" \
     xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" \
     xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"";

const REL_NS: &str = "http://schemas.openxmlformats.org/package/2006/relationships";
const R: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";

/// One slide: the XML between `p:spTree`'s group properties and its end, and the relationships
/// beyond the layout.
pub(super) struct SlideSpec {
    pub shapes: String,
    pub rels: Vec<(String, String, String, bool)>,
}

pub(super) fn slide(shapes: &str) -> SlideSpec {
    SlideSpec {
        shapes: shapes.to_owned(),
        rels: Vec::new(),
    }
}

impl SlideSpec {
    pub fn rel(mut self, id: &str, reltype: &str, target: &str) -> Self {
        self.rels.push((
            id.to_owned(),
            format!("{R}/{reltype}"),
            target.to_owned(),
            false,
        ));
        self
    }

    pub fn external(mut self, id: &str, reltype: &str, target: &str) -> Self {
        self.rels.push((
            id.to_owned(),
            format!("{R}/{reltype}"),
            target.to_owned(),
            true,
        ));
        self
    }
}

pub(super) struct Builder {
    pub slides: Vec<SlideSpec>,
    pub extra: Vec<(String, &'static str, String)>,
    pub presentation_children: String,
    pub package_rels: String,
    pub extra_sld_ids: String,
    pub layout_shapes: String,
    pub master_shapes: String,
    /// What follows `p:cSld` in the master.
    pub master_children: String,
}

pub(super) fn builder() -> Builder {
    Builder {
        slides: Vec::new(),
        extra: Vec::new(),
        presentation_children: "<p:sldSz cx=\"9144000\" cy=\"6858000\"/>".to_owned(),
        package_rels: String::new(),
        extra_sld_ids: String::new(),
        layout_shapes: String::new(),
        master_shapes: String::new(),
        master_children: String::new(),
    }
}

fn rels_xml(rels: &[(String, String, String, bool)]) -> String {
    let mut out = format!("<Relationships xmlns=\"{REL_NS}\">");
    for (id, ty, target, external) in rels {
        let mode = if *external {
            " TargetMode=\"External\""
        } else {
            ""
        };
        out.push_str(&format!(
            "<Relationship Id=\"{id}\" Type=\"{ty}\" Target=\"{target}\"{mode}/>"
        ));
    }
    out.push_str("</Relationships>");
    out
}

impl Builder {
    pub fn slide(mut self, slide: SlideSpec) -> Self {
        self.slides.push(slide);
        self
    }

    pub fn part(mut self, name: &str, content_type: &'static str, body: &str) -> Self {
        self.extra
            .push((name.to_owned(), content_type, body.to_owned()));
        self
    }

    pub fn bytes(&self) -> Vec<u8> {
        let mut members: Vec<(String, String)> = Vec::new();
        let mut overrides = String::new();
        let mut over = |name: &str, ct: &str| {
            overrides.push_str(&format!(
                "<Override PartName=\"/{name}\" ContentType=\"{ct}\"/>"
            ));
        };
        let mut prs_rels: Vec<(String, String, String, bool)> = vec![(
            "rIdM".into(),
            format!("{R}/slideMaster"),
            "slideMasters/slideMaster1.xml".into(),
            false,
        )];
        let mut ids = String::new();
        for (i, spec) in self.slides.iter().enumerate() {
            let n = i + 1;
            let name = format!("ppt/slides/slide{n}.xml");
            prs_rels.push((
                format!("rId{n}"),
                format!("{R}/slide"),
                format!("slides/slide{n}.xml"),
                false,
            ));
            ids.push_str(&format!("<p:sldId id=\"{}\" r:id=\"rId{n}\"/>", 255 + n));
            members.push((
                name.clone(),
                format!(
                    "<p:sld {NS}><p:cSld name=\"S{n}\"><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}</p:spTree></p:cSld></p:sld>",
                    spec.shapes
                ),
            ));
            let mut rels = vec![(
                "rIdL".to_owned(),
                format!("{R}/slideLayout"),
                "../slideLayouts/slideLayout1.xml".to_owned(),
                false,
            )];
            rels.extend(spec.rels.iter().cloned());
            members.push((
                format!("ppt/slides/_rels/slide{n}.xml.rels"),
                rels_xml(&rels),
            ));
            over(&name, crate::opc::constants::ct::PML_SLIDE);
        }
        members.push((
            "ppt/presentation.xml".into(),
            format!(
                "<p:presentation {NS}><p:sldMasterIdLst><p:sldMasterId id=\"2147483648\" r:id=\"rIdM\"/></p:sldMasterIdLst><p:sldIdLst>{ids}{}</p:sldIdLst>{}</p:presentation>",
                self.extra_sld_ids, self.presentation_children
            ),
        ));
        members.push((
            "ppt/_rels/presentation.xml.rels".into(),
            rels_xml(&prs_rels),
        ));
        over(
            "ppt/presentation.xml",
            crate::opc::constants::ct::PML_PRESENTATION_MAIN,
        );
        members.push((
            "ppt/slideMasters/slideMaster1.xml".into(),
            format!("<p:sldMaster {NS}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}</p:spTree></p:cSld>{}</p:sldMaster>", self.master_shapes, self.master_children),
        ));
        members.push((
            "ppt/slideMasters/_rels/slideMaster1.xml.rels".into(),
            rels_xml(&[(
                "rId1".into(),
                format!("{R}/slideLayout"),
                "../slideLayouts/slideLayout1.xml".into(),
                false,
            )]),
        ));
        over(
            "ppt/slideMasters/slideMaster1.xml",
            crate::opc::constants::ct::PML_SLIDE_MASTER,
        );
        members.push((
            "ppt/slideLayouts/slideLayout1.xml".into(),
            format!("<p:sldLayout {NS}><p:cSld name=\"Blank\"><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}</p:spTree></p:cSld></p:sldLayout>", self.layout_shapes),
        ));
        members.push((
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels".into(),
            rels_xml(&[(
                "rId1".into(),
                format!("{R}/slideMaster"),
                "../slideMasters/slideMaster1.xml".into(),
                false,
            )]),
        ));
        over(
            "ppt/slideLayouts/slideLayout1.xml",
            crate::opc::constants::ct::PML_SLIDE_LAYOUT,
        );
        for (name, ct, body) in &self.extra {
            members.push((name.clone(), body.clone()));
            over(name, ct);
        }
        members.push((
            "[Content_Types].xml".into(),
            format!(
                "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/><Default Extension=\"png\" ContentType=\"image/png\"/>{overrides}</Types>"
            ),
        ));
        let mut package_rels = format!(
            "<Relationship Id=\"rId1\" Type=\"{R}/officeDocument\" Target=\"ppt/presentation.xml\"/>"
        );
        package_rels.push_str(&self.package_rels);
        members.push((
            "_rels/.rels".into(),
            format!("<Relationships xmlns=\"{REL_NS}\">{package_rels}</Relationships>"),
        ));
        let mut w = ZipWriter::new(Vec::new());
        for (name, data) in &members {
            w.add(&Deflated::new(name, data.as_bytes())).unwrap();
        }
        w.finish().unwrap()
    }

    pub fn package(&self) -> Package {
        Package::open(&self.bytes()).unwrap()
    }

    /// The deck through `Package`; the lean reader must give the same one on 1 and on 4 threads.
    pub fn parse(&self) -> DeckModel {
        let bytes = self.bytes();
        let deck = extract(&Package::open(&bytes).unwrap(), false).unwrap();
        for workers in [1, 4] {
            let lean = read_with(&bytes, false, workers).unwrap();
            assert_eq!(lean, deck, "lean reader on {workers} threads");
        }
        deck
    }

    pub fn parse_err(&self, strict: bool) -> FastError {
        let bytes = self.bytes();
        let err = extract(&Package::open(&bytes).unwrap(), strict).unwrap_err();
        for workers in [1, 4] {
            let lean = read_with(&bytes, strict, workers).unwrap_err();
            assert_eq!(
                format!("{lean:?}"),
                format!("{err:?}"),
                "lean reader on {workers} threads"
            );
        }
        err
    }
}

#[test]
fn deck_lists_slides_in_order_with_ids_names_and_layout() {
    let deck = builder().slide(slide("")).slide(slide("")).parse();
    assert_eq!(deck.slide_width, Some(9_144_000));
    assert_eq!(deck.slide_height, Some(6_858_000));
    assert_eq!(deck.slides.len(), 2);
    let second = &deck.slides[1];
    assert_eq!(second.index, 1);
    assert_eq!(second.slide_id, 257);
    assert_eq!(second.partname, "/ppt/slides/slide2.xml");
    assert_eq!(second.name, "S2");
    assert_eq!(
        second.layout_partname.as_deref(),
        Some("/ppt/slideLayouts/slideLayout1.xml")
    );
    assert_eq!(second.layout_name.as_deref(), Some("Blank"));
    assert!(deck.diagnostics.is_empty());
}

#[test]
fn list_diagnostics_stand_where_the_serial_walk_raises_them() {
    let bad_slide = slide(&sp(
        2,
        "",
        "<a:xfrm><a:off x=\"1\" y=\"1\"/><a:ext cx=\"w\" cy=\"1\"/></a:xfrm>",
    ));
    let mut b = builder().slide(bad_slide).slide(slide(""));
    b.extra_sld_ids =
        "<p:sldId id=\"300\" r:id=\"rIdNope\"/><p:sldId id=\"x\" r:id=\"rId2\"/>".to_owned();
    assert_eq!(codes_of(&b), ["bad-int", "dangling-rel", "bad-int"]);
    match b.parse_err(true) {
        FastError::Strict(d) => assert_eq!(d.partname.as_deref(), Some("/ppt/slides/slide1.xml")),
        other => panic!("{other}"),
    }
}

#[test]
fn parts_and_relationships_keep_the_package_order() {
    let deck = builder()
        .slide(slide("").external("rIdX", "hyperlink", "https://example.test/a"))
        .parse();
    assert_eq!(deck.parts[0].partname, "/ppt/presentation.xml");
    assert_eq!(deck.relationships.len(), 1);
    assert_eq!(deck.relationships[0].target, "/ppt/presentation.xml");
    assert!(!deck.relationships[0].is_external);
    let slide_part = &deck.parts[deck.slides[0].part_index.unwrap()];
    assert_eq!(slide_part.partname, "/ppt/slides/slide1.xml");
    let external = slide_part
        .relationships
        .iter()
        .find(|r| r.r_id == "rIdX")
        .unwrap();
    assert!(external.is_external);
    assert_eq!(external.target, "https://example.test/a");
}

#[test]
fn a_deck_without_a_slide_list_has_no_slides() {
    let mut b = builder();
    b.presentation_children = String::new();
    let deck = b.parse();
    assert_eq!(deck.slide_width, None);
    assert!(deck.slides.is_empty());
}

#[test]
fn a_slide_list_entry_without_a_part_is_a_diagnostic_and_strict_stops() {
    let mut b = builder().slide(slide(""));
    b.extra_sld_ids = "<p:sldId id=\"300\" r:id=\"rIdNope\"/>".to_owned();
    let deck = b.parse();
    assert_eq!(deck.slides.len(), 1);
    assert_eq!(deck.diagnostics.len(), 1);
    assert_eq!(deck.diagnostics[0].code, "dangling-rel");
    assert_eq!(
        deck.diagnostics[0].partname.as_deref(),
        Some("/ppt/presentation.xml")
    );
    match b.parse_err(true) {
        FastError::Strict(d) => assert_eq!(d.code, "dangling-rel"),
        other => panic!("{other}"),
    }
}

#[test]
fn a_package_that_is_not_a_presentation_is_an_error() {
    let mut b = builder();
    b.package_rels = String::new();
    let bytes = b.bytes();
    let mut pkg = Package::open(&bytes).unwrap();
    let main = pkg.main_part().unwrap();
    pkg.part_mut(main).content_type = Some("text/plain".to_owned());
    assert!(matches!(extract(&pkg, false), Err(FastError::Core(_))));
}

fn sp(id: u32, extra_nv: &str, body: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"Shape {id}\"/><p:cNvSpPr{extra_nv}/><p:nvPr/></p:nvSpPr><p:spPr>{body}</p:spPr></p:sp>"
    )
}

fn xfrm(x: i64, y: i64, cx: i64, cy: i64) -> String {
    format!("<a:xfrm><a:off x=\"{x}\" y=\"{y}\"/><a:ext cx=\"{cx}\" cy=\"{cy}\"/></a:xfrm>")
}

fn only_slide(shapes: &str) -> Vec<super::model::ShapeModel> {
    builder()
        .slide(slide(shapes))
        .parse()
        .slides
        .remove(0)
        .shapes
}

#[test]
fn kind_follows_the_shape_element_and_the_content_of_a_frame() {
    let prst = "<a:prstGeom prst=\"rect\"/>";
    let shapes = [
        sp(2, "", &format!("{}{prst}", xfrm(1, 2, 3, 4))),
        sp(3, " txBox=\"1\"", prst),
        sp(4, "", "<a:custGeom/>"),
        sp(5, "", ""),
        "<p:sp><p:nvSpPr><p:cNvPr id=\"6\" name=\"ph\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"title\"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>".to_owned(),
        "<p:cxnSp><p:nvCxnSpPr><p:cNvPr id=\"7\" name=\"c\"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr><p:spPr/></p:cxnSp>".to_owned(),
        "<p:pic><p:nvPicPr><p:cNvPr id=\"8\" name=\"p\"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill><a:blip/></p:blipFill><p:spPr/></p:pic>".to_owned(),
        "<p:pic><p:nvPicPr><p:cNvPr id=\"9\" name=\"m\"/><p:cNvPicPr/><p:nvPr><a:videoFile r:link=\"rId9\"/></p:nvPr></p:nvPicPr><p:blipFill><a:blip/></p:blipFill><p:spPr/></p:pic>".to_owned(),
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"10\" name=\"g\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:grpSp>".to_owned(),
    ]
    .concat();
    let frames: Vec<String> = [
        "http://schemas.openxmlformats.org/drawingml/2006/chart",
        "http://schemas.openxmlformats.org/drawingml/2006/table",
        "http://schemas.openxmlformats.org/presentationml/2006/ole",
        "http://example.test/other",
    ]
    .iter()
    .enumerate()
    .map(|(i, uri)| {
        let ole = if i == 2 {
            "<p:oleObj><p:embed/></p:oleObj>"
        } else {
            ""
        };
        format!(
            "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"{}\" name=\"f\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"{uri}\">{ole}</a:graphicData></a:graphic></p:graphicFrame>",
            20 + i
        )
    })
    .collect();
    let kinds: Vec<&str> = only_slide(&format!("{shapes}{}", frames.concat()))
        .iter()
        .map(|s| s.kind)
        .collect();
    assert_eq!(
        kinds,
        [
            "AUTO_SHAPE",
            "TEXT_BOX",
            "FREEFORM",
            "UNKNOWN",
            "PLACEHOLDER",
            "LINE",
            "PICTURE",
            "MEDIA",
            "GROUP",
            "CHART",
            "TABLE",
            "EMBEDDED_OLE_OBJECT",
            "UNKNOWN",
        ]
    );
}

#[test]
fn geometry_rotation_and_duplicate_ids_are_kept_as_stored() {
    let shapes = only_slide(&format!(
        "{}{}",
        sp(
            2,
            "",
            "<a:xfrm rot=\"-5400000\"><a:off x=\"-5\" y=\"7\"/><a:ext cx=\"30\" cy=\"40\"/></a:xfrm>"
        ),
        sp(2, "", "")
    ));
    assert_eq!(shapes.len(), 2);
    let first = &shapes[0];
    assert_eq!(
        [first.left, first.top, first.width, first.height],
        [Some(-5), Some(7), Some(30), Some(40)]
    );
    assert_eq!(first.rotation, 270.0);
    assert_eq!((shapes[0].shape_id, shapes[1].shape_id), (2, 2));
    assert_eq!(shapes[1].left, None);
    assert_eq!(shapes[1].rotation, 0.0);
}

#[test]
fn groups_nest_and_keep_child_order() {
    let inner = sp(5, "", &xfrm(1, 1, 1, 1));
    let mid = format!(
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"3\" name=\"mid\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}{inner}</p:grpSp>",
        sp(4, "", "")
    );
    let outer = format!(
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"2\" name=\"top\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x=\"9\" y=\"9\"/><a:ext cx=\"9\" cy=\"9\"/></a:xfrm></p:grpSpPr>{mid}</p:grpSp>"
    );
    let shapes = only_slide(&outer);
    assert_eq!(shapes[0].kind, "GROUP");
    assert_eq!(shapes[0].left, Some(9));
    let mid = &shapes[0].shapes[0];
    assert_eq!(mid.name, "mid");
    assert_eq!(
        mid.shapes.iter().map(|s| s.shape_id).collect::<Vec<_>>(),
        [4, 5]
    );
    assert_eq!(mid.shapes[1].left, Some(1));
}

fn nested_groups(depth: usize) -> String {
    let mut xml = sp(9, "", "");
    for level in 0..depth {
        xml = format!(
            "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"{}\" name=\"g\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{xml}</p:grpSp>",
            100 + level
        );
    }
    xml
}

#[test]
fn group_depth_is_a_budget_not_a_diagnostic() {
    let at_limit = builder().slide(slide(&nested_groups(super::budget::MAX_GROUP_DEPTH)));
    assert!(extract(&at_limit.package(), false).is_ok());
    for strict in [false, true] {
        let over = builder().slide(slide(&nested_groups(super::budget::MAX_GROUP_DEPTH + 1)));
        match over.parse_err(strict) {
            FastError::Budget(message) => assert!(message.contains("nested groups")),
            other => panic!("{other}"),
        }
    }
}

fn placeholder_sp(id: u32, ph: &str, body: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"P{id}\"/><p:cNvSpPr/><p:nvPr><p:ph {ph}/></p:nvPr></p:nvSpPr><p:spPr>{body}</p:spPr></p:sp>"
    )
}

#[test]
fn placeholder_geometry_comes_from_layout_then_master_one_value_at_a_time() {
    let mut b = builder().slide(slide(&format!(
        "{}{}{}",
        placeholder_sp(2, "type=\"body\" idx=\"1\"", ""),
        placeholder_sp(
            3,
            "type=\"body\" idx=\"1\"",
            "<a:xfrm><a:off x=\"50\" y=\"60\"/><a:ext cx=\"70\" cy=\"80\"/></a:xfrm>"
        ),
        placeholder_sp(4, "type=\"title\"", "")
    )));
    b.layout_shapes = format!(
        "{}{}",
        placeholder_sp(
            2,
            "type=\"body\" idx=\"1\"",
            "<a:xfrm><a:off x=\"10\" y=\"20\"/></a:xfrm>"
        ),
        placeholder_sp(3, "type=\"title\"", "")
    );
    b.master_shapes = format!(
        "{}{}",
        placeholder_sp(
            2,
            "type=\"body\" idx=\"1\"",
            "<a:xfrm><a:off x=\"1\" y=\"2\"/><a:ext cx=\"3\" cy=\"4\"/></a:xfrm>"
        ),
        placeholder_sp(
            3,
            "type=\"title\"",
            "<a:xfrm><a:off x=\"100\" y=\"200\"/><a:ext cx=\"300\" cy=\"400\"/></a:xfrm>"
        )
    );
    let shapes = b.parse().slides.remove(0).shapes;
    let geom = |s: &super::model::ShapeModel| [s.left, s.top, s.width, s.height];
    assert_eq!(geom(&shapes[0]), [Some(10), Some(20), Some(3), Some(4)]);
    assert_eq!(geom(&shapes[1]), [Some(50), Some(60), Some(70), Some(80)]);
    // idx 0 is the title-type placeholder of the layout, which has none of its own values.
    assert_eq!(
        geom(&shapes[2]),
        [Some(100), Some(200), Some(300), Some(400)]
    );
    let ph = shapes[0].placeholder.as_ref().unwrap();
    assert_eq!((ph.ty, ph.idx), ("BODY", 1));
}

/// Probe of python-pptx 1.0.2 (a title and a populated picture placeholder moved into a group of a
/// slide made from layout 8): `Shape.left` is `None` and the picture's `shape_type` is `PICTURE`.
#[test]
fn a_placeholder_inside_a_group_keeps_its_stored_geometry_and_the_base_kind() {
    let pic = "<p:pic><p:nvPicPr><p:cNvPr id=\"5\" name=\"Pic\"/><p:cNvPicPr/><p:nvPr><p:ph type=\"pic\" idx=\"1\"/></p:nvPr></p:nvPicPr><p:blipFill/><p:spPr/></p:pic>";
    let group = format!(
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"9\" name=\"G\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}{pic}</p:grpSp>",
        placeholder_sp(4, "type=\"title\"", "")
    );
    let mut b = builder().slide(slide(&format!(
        "{}{group}",
        placeholder_sp(2, "type=\"title\"", "")
    )));
    b.layout_shapes = format!(
        "{}{}",
        placeholder_sp(2, "type=\"title\"", &xfrm(1, 2, 3, 4)),
        placeholder_sp(3, "type=\"pic\" idx=\"1\"", &xfrm(5, 6, 7, 8)),
    );
    let shapes = b.parse().slides.remove(0).shapes;
    let geom = |s: &super::model::ShapeModel| [s.left, s.top, s.width, s.height];
    assert_eq!(geom(&shapes[0]), [Some(1), Some(2), Some(3), Some(4)]);
    let children = &shapes[1].shapes;
    assert_eq!(geom(&children[0]), [None; 4]);
    assert_eq!(children[0].kind, "PLACEHOLDER");
    assert_eq!(geom(&children[1]), [None; 4]);
    assert_eq!(children[1].kind, "PICTURE");
    assert_eq!(children[1].placeholder.as_ref().unwrap().ty, "PICTURE");
}

#[test]
fn a_placeholder_without_a_layout_match_keeps_none() {
    let shapes = only_slide(&placeholder_sp(2, "type=\"body\" idx=\"7\"", ""));
    assert_eq!(shapes[0].left, None);
    assert_eq!(shapes[0].placeholder.as_ref().unwrap().idx, 7);
}

#[test]
fn pictures_resolve_their_image_part_and_dangling_ones_are_diagnostics() {
    let pic = |id: u32, rid: &str| {
        format!(
            "<p:pic><p:nvPicPr><p:cNvPr id=\"{id}\" name=\"p\"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed=\"{rid}\"/></p:blipFill><p:spPr/></p:pic>"
        )
    };
    let b = builder()
        .slide(
            slide(&format!("{}{}", pic(2, "rIdImg"), pic(3, "rIdGone"))).rel(
                "rIdImg",
                "image",
                "../media/image1.png",
            ),
        )
        .part("ppt/media/image1.png", "image/png", "not really a png");
    let deck = b.parse();
    let shapes = &deck.slides[0].shapes;
    let ok = shapes[0].picture.as_ref().unwrap();
    assert_eq!(ok.r_id.as_deref(), Some("rIdImg"));
    assert_eq!(ok.partname.as_deref(), Some("/ppt/media/image1.png"));
    assert_eq!(ok.content_type.as_deref(), Some("image/png"));
    let gone = shapes[1].picture.as_ref().unwrap();
    assert_eq!(gone.r_id.as_deref(), Some("rIdGone"));
    assert_eq!(gone.partname, None);
    assert_eq!(deck.diagnostics.len(), 1);
    let d = &deck.diagnostics[0];
    assert_eq!(d.code, "dangling-rel");
    assert_eq!(d.slide_index, Some(0));
    assert_eq!(d.path, Some(vec![1]));
    assert_eq!(d.partname.as_deref(), Some("/ppt/slides/slide1.xml"));
}

#[test]
fn a_bad_integer_is_none_with_a_diagnostic_and_strict_raises() {
    let body = "<a:xfrm><a:off x=\"1\" y=\"7\"/><a:ext cx=\"wide\" cy=\"4\"/></a:xfrm>";
    let b = builder().slide(slide(&sp(2, "", body)));
    let deck = b.parse();
    let shape = &deck.slides[0].shapes[0];
    assert_eq!(
        (shape.left, shape.width, shape.height),
        (Some(1), None, Some(4))
    );
    assert_eq!(deck.diagnostics.len(), 1);
    assert_eq!(deck.diagnostics[0].code, "bad-int");
    assert_eq!(deck.diagnostics[0].path, Some(vec![0]));
    assert!(matches!(b.parse_err(true), FastError::Strict(d) if d.code == "bad-int"));
}

#[test]
fn offsets_take_universal_measures_and_a_bad_one_is_a_length_diagnostic() {
    let body = "<a:xfrm><a:off x=\"1in\" y=\"2.5cm\"/><a:ext cx=\"3\" cy=\"4\"/></a:xfrm>";
    let deck = builder().slide(slide(&sp(2, "", body))).parse();
    let shape = &deck.slides[0].shapes[0];
    assert_eq!((shape.left, shape.top), (Some(914_400), Some(900_000)));
    assert!(deck.diagnostics.is_empty());

    let body = "<a:xfrm><a:off x=\"left\" y=\"7\"/><a:ext cx=\"3\" cy=\"4\"/></a:xfrm>";
    let b = builder().slide(slide(&sp(2, "", body)));
    let deck = b.parse();
    let shape = &deck.slides[0].shapes[0];
    assert_eq!((shape.left, shape.top), (None, Some(7)));
    assert_eq!(deck.diagnostics.len(), 1);
    assert_eq!(deck.diagnostics[0].code, "bad-length");
    assert!(matches!(b.parse_err(true), FastError::Strict(d) if d.code == "bad-length"));
}

fn text_shape(id: u32, paragraphs: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"T{id}\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>"
    )
}

#[test]
fn paragraph_text_joins_runs_breaks_and_fields_and_runs_keep_only_a_r() {
    let shapes = only_slide(&text_shape(
        2,
        "<a:p><a:pPr lvl=\"2\"/><a:r><a:t>one</a:t></a:r><a:br/><a:fld id=\"{1}\" type=\"slidenum\"><a:t>7</a:t></a:fld><a:r><a:t/></a:r></a:p><a:p/>",
    ));
    let frame = shapes[0].text_frame.as_ref().unwrap();
    assert_eq!(frame.paragraphs.len(), 2);
    let first = &frame.paragraphs[0];
    assert_eq!(first.level, 2);
    assert_eq!(first.text, "one\u{b}7");
    assert_eq!(first.runs.len(), 2);
    assert_eq!(first.runs[1].text, "");
    assert_eq!(
        first.spans,
        [
            Span::Run(0),
            Span::Break,
            Span::Field("7".to_owned()),
            Span::Run(1)
        ]
    );
    let empty = &frame.paragraphs[1];
    assert_eq!(
        (empty.level, empty.text.as_str(), empty.runs.len()),
        (0, "", 0)
    );
}

#[test]
fn a_shape_without_a_body_has_no_text_frame_and_an_empty_body_has_a_frame() {
    let bare = sp(2, "", "");
    let empty = text_shape(3, "");
    let shapes = only_slide(&format!("{bare}{empty}"));
    assert!(shapes[0].text_frame.is_none());
    assert_eq!(shapes[1].text_frame.as_ref().unwrap().paragraphs.len(), 0);
}

#[test]
fn run_properties_are_the_explicit_attributes_only() {
    let run = |props: &str| format!("<a:p><a:r><a:rPr{props}</a:rPr><a:t>x</a:t></a:r></a:p>");
    let body = [
        run(" b=\"1\" i=\"0\" u=\"sng\" sz=\"1800\"><a:latin typeface=\"Calibri\"/>"),
        run(" u=\"none\">"),
        run(" u=\"dbl\">"),
        "<a:p><a:r><a:t>plain</a:t></a:r></a:p>".to_owned(),
    ]
    .concat();
    let shapes = only_slide(&text_shape(2, &body));
    let runs: Vec<&RunModel> = shapes[0]
        .text_frame
        .as_ref()
        .unwrap()
        .paragraphs
        .iter()
        .map(|p| &p.runs[0])
        .collect();
    assert_eq!(runs[0].bold, Some(true));
    assert_eq!(runs[0].italic, Some(false));
    assert_eq!(runs[0].underline, Underline::Single);
    assert_eq!(runs[0].size, Some(18 * 100 * 127));
    assert_eq!(runs[0].font_name.as_deref(), Some("Calibri"));
    assert_eq!(runs[1].underline, Underline::None);
    assert_eq!(runs[2].underline, Underline::Other("dbl".to_owned()));
    assert_eq!(
        **runs.last().unwrap(),
        RunModel {
            text: "plain".to_owned(),
            ..RunModel::default()
        }
    );
}

#[test]
fn hyperlinks_resolve_external_and_internal_targets_and_dangling_ones_are_diagnostics() {
    let link = |rid: &str| {
        format!("<a:p><a:r><a:rPr><a:hlinkClick r:id=\"{rid}\"/></a:rPr><a:t>x</a:t></a:r></a:p>")
    };
    let b = builder()
        .slide(
            slide(&text_shape(
                2,
                &[link("rIdWeb"), link("rIdGone"), link(""), link("rIdSlide")].concat(),
            ))
            .external("rIdWeb", "hyperlink", "https://example.test/a")
            .rel("rIdSlide", "slide", "slide2.xml"),
        )
        .slide(slide(""));
    let deck = b.parse();
    let links: Vec<Option<&str>> = deck.slides[0].shapes[0]
        .text_frame
        .as_ref()
        .unwrap()
        .paragraphs
        .iter()
        .map(|p| p.runs[0].hyperlink.as_deref())
        .collect();
    assert_eq!(
        links,
        [
            Some("https://example.test/a"),
            None,
            None,
            Some("/ppt/slides/slide2.xml")
        ]
    );
    assert_eq!(deck.diagnostics.len(), 1);
    assert_eq!(deck.diagnostics[0].code, "dangling-rel");
    assert_eq!(deck.diagnostics[0].path, Some(vec![0, 1, 0]));
}

#[test]
fn a_table_reports_grid_rows_cells_and_merges() {
    let cell = |attrs: &str, body: bool| {
        let text = if body {
            "<a:txBody><a:bodyPr/><a:p><a:r><a:t>c</a:t></a:r></a:p></a:txBody>"
        } else {
            ""
        };
        format!("<a:tc{attrs}>{text}</a:tc>")
    };
    let rows = [
        format!(
            "<a:tr h=\"300\">{}{}</a:tr>",
            cell(" gridSpan=\"2\"", true),
            cell(" hMerge=\"1\"", false)
        ),
        format!(
            "<a:tr h=\"400\">{}{}</a:tr>",
            cell(" rowSpan=\"2\"", true),
            cell("", true)
        ),
        format!(
            "<a:tr h=\"500\">{}{}</a:tr>",
            cell(" vMerge=\"1\"", false),
            cell("", true)
        ),
    ]
    .concat();
    let frame = format!(
        "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"2\" name=\"t\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/table\"><a:tbl><a:tblGrid><a:gridCol w=\"10\"/><a:gridCol w=\"20\"/></a:tblGrid>{rows}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
    );
    let shapes = only_slide(&frame);
    assert_eq!(shapes[0].kind, "TABLE");
    let table = shapes[0].table.as_ref().unwrap();
    assert_eq!(table.column_widths, [10, 20]);
    assert_eq!(
        table.rows.iter().map(|r| r.height).collect::<Vec<_>>(),
        [300, 400, 500]
    );
    let flags = |r: usize, c: usize| {
        let cell = &table.rows[r].cells[c];
        (
            cell.is_merge_origin,
            cell.is_spanned,
            cell.span_height,
            cell.span_width,
            cell.text_frame.is_some(),
        )
    };
    assert_eq!(flags(0, 0), (true, false, 1, 2, true));
    assert_eq!(flags(0, 1), (false, true, 1, 1, false));
    assert_eq!(flags(1, 0), (true, false, 2, 1, true));
    assert_eq!(flags(2, 0), (false, true, 1, 1, false));
    assert_eq!(flags(2, 1), (false, false, 1, 1, true));
}

fn notes_part(body: &str) -> String {
    format!(
        "<p:notes {NS}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{body}</p:spTree></p:cSld></p:notes>"
    )
}

#[test]
fn notes_are_absent_empty_or_text_and_never_created() {
    let image = "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"img\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"sldImg\"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>";
    let body = |text: &str| {
        format!(
            "<p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"n\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"body\" idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>"
        )
    };
    let no_body = "<p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"n\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"body\" idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>";
    let b = builder()
        .slide(slide("").rel("rIdN", "notesSlide", "../notesSlides/notesSlide1.xml"))
        .slide(slide("").rel("rIdN", "notesSlide", "../notesSlides/notesSlide2.xml"))
        .slide(slide("").rel("rIdN", "notesSlide", "../notesSlides/notesSlide3.xml"))
        .slide(slide(""))
        .part(
            "ppt/notesSlides/notesSlide1.xml",
            crate::opc::constants::ct::PML_NOTES_SLIDE,
            &notes_part(&format!("{image}{}", body("spoken"))),
        )
        .part(
            "ppt/notesSlides/notesSlide2.xml",
            crate::opc::constants::ct::PML_NOTES_SLIDE,
            &notes_part(image),
        )
        .part(
            "ppt/notesSlides/notesSlide3.xml",
            crate::opc::constants::ct::PML_NOTES_SLIDE,
            &notes_part(no_body),
        );
    let deck = b.parse();
    let notes = deck.slides[0].notes.as_ref().unwrap();
    assert_eq!(notes.partname, "/ppt/notesSlides/notesSlide1.xml");
    assert_eq!(notes.placeholder_index, 1);
    assert_eq!(
        notes.text_frame.as_ref().unwrap().paragraphs[0].text,
        "spoken"
    );
    assert!(deck.slides[1].notes.as_ref().unwrap().text_frame.is_none());
    // Probe of python-pptx 1.0.2: a body placeholder with its `p:txBody` removed answers
    // `text_frame` with one paragraph, text `""`, no runs.
    let frame = deck.slides[2]
        .notes
        .as_ref()
        .unwrap()
        .text_frame
        .as_ref()
        .unwrap();
    assert_eq!(frame.paragraphs.len(), 1);
    assert_eq!(frame.paragraphs[0].text, "");
    assert!(frame.paragraphs[0].runs.is_empty());
    assert!(deck.slides[3].notes.is_none());
    assert!(deck.diagnostics.is_empty());
}

#[test]
fn two_notes_relationships_are_a_diagnostic() {
    let b = builder()
        .slide(
            slide("")
                .rel("rIdN", "notesSlide", "../notesSlides/notesSlide1.xml")
                .rel("rIdM", "notesSlide", "../notesSlides/notesSlide1.xml"),
        )
        .part(
            "ppt/notesSlides/notesSlide1.xml",
            crate::opc::constants::ct::PML_NOTES_SLIDE,
            &notes_part(""),
        );
    let deck = b.parse();
    assert!(deck.slides[0].notes.is_none());
    assert_eq!(deck.diagnostics[0].code, "notes-unreadable");
}

#[test]
fn core_properties_are_read_when_the_relationship_exists_and_absent_otherwise() {
    assert!(builder().slide(slide("")).parse().core_properties.is_none());
    let mut b = builder().slide(slide("")).part(
        "docProps/core.xml",
        crate::opc::constants::ct::OPC_CORE_PROPERTIES,
        "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\" xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\"><dc:title>Quarterly</dc:title><dc:creator>An Author</dc:creator><cp:revision>7</cp:revision><dcterms:created xsi:type=\"dcterms:W3CDTF\">2020-02-03T04:05:06Z</dcterms:created></cp:coreProperties>",
    );
    b.package_rels = format!(
        "<Relationship Id=\"rId2\" Type=\"{}\" Target=\"docProps/core.xml\"/>",
        crate::opc::constants::rt::CORE_PROPERTIES
    );
    let props = b.parse().core_properties.unwrap();
    assert_eq!(props.title, "Quarterly");
    assert_eq!(props.author, "An Author");
    assert_eq!(props.subject, "");
    assert_eq!(props.revision, crate::py::PyInt::Small(7));
    let created = props.created.unwrap();
    assert_eq!(
        (
            created.year,
            created.month,
            created.day,
            created.hour,
            created.minute,
            created.second
        ),
        (2020, 2, 3, 4, 5, 6)
    );
    assert!(props.modified.is_none());
}

/// Probe of python-pptx 1.0.2: `core_properties.revision = 10**20` is written and read back as the
/// same integer.
#[test]
fn a_revision_past_machine_size_is_kept_exactly() {
    let mut b = builder().slide(slide("")).part(
        "docProps/core.xml",
        crate::opc::constants::ct::OPC_CORE_PROPERTIES,
        "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\"><cp:revision>100000000000000000000</cp:revision></cp:coreProperties>",
    );
    b.package_rels = format!(
        "<Relationship Id=\"rId2\" Type=\"{}\" Target=\"docProps/core.xml\"/>",
        crate::opc::constants::rt::CORE_PROPERTIES
    );
    let deck = b.parse();
    assert_eq!(
        deck.core_properties.unwrap().revision,
        crate::py::PyInt::from_decimal(false, "100000000000000000000")
    );
    assert!(deck.diagnostics.is_empty());
}

fn chart_frame(id: u32, rid: &str) -> String {
    format!(
        "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"{id}\" name=\"Chart {id}\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"><c:chart r:id=\"{rid}\"/></a:graphicData></a:graphic></p:graphicFrame>"
    )
}

fn num_cache(count: &str, pts: &[(u32, &str)]) -> String {
    let pts: String = pts
        .iter()
        .map(|(i, v)| format!("<c:pt idx=\"{i}\"><c:v>{v}</c:v></c:pt>"))
        .collect();
    format!(
        "<c:numRef><c:f>S!A1</c:f><c:numCache><c:formatCode>General</c:formatCode><c:ptCount val=\"{count}\"/>{pts}</c:numCache></c:numRef>"
    )
}

fn str_cache(labels: &[&str]) -> String {
    let pts: String = labels
        .iter()
        .enumerate()
        .map(|(i, v)| format!("<c:pt idx=\"{i}\"><c:v>{v}</c:v></c:pt>"))
        .collect();
    format!(
        "<c:strRef><c:f>S!A1</c:f><c:strCache><c:ptCount val=\"{}\"/>{pts}</c:strCache></c:strRef>",
        labels.len()
    )
}

fn ser(idx: u32, order: u32, name: &str, parts: &str) -> String {
    format!(
        "<c:ser><c:idx val=\"{idx}\"/><c:order val=\"{order}\"/><c:tx><c:strRef><c:f>S!B1</c:f><c:strCache><c:ptCount val=\"1\"/><c:pt idx=\"0\"><c:v>{name}</c:v></c:pt></c:strCache></c:strRef></c:tx>{parts}</c:ser>"
    )
}

fn chart_deck(plots: &str) -> Builder {
    let space = format!(
        "<c:chartSpace {NS}><c:chart><c:plotArea>{plots}</c:plotArea></c:chart></c:chartSpace>"
    );
    builder()
        .slide(slide(&chart_frame(2, "rIdC")).rel("rIdC", "chart", "../charts/chart1.xml"))
        .part(
            "ppt/charts/chart1.xml",
            crate::opc::constants::ct::DML_CHART,
            &space,
        )
}

fn only_chart(b: &Builder) -> (super::model::ChartModel, Vec<super::model::Diagnostic>) {
    let mut deck = b.parse();
    let chart = deck.slides.remove(0).shapes.remove(0).chart.unwrap();
    (chart, deck.diagnostics)
}

#[test]
fn a_bar_chart_has_labels_ordered_series_and_a_gap_as_none() {
    let cat = format!("<c:cat>{}</c:cat>", str_cache(&["A", "B", "C"]));
    let sers = format!(
        "{}{}",
        ser(
            1,
            1,
            "Second",
            &format!(
                "{cat}<c:val>{}</c:val>",
                num_cache("3", &[(0, "4"), (2, "6.5")])
            )
        ),
        ser(
            0,
            0,
            "First",
            &format!(
                "{cat}<c:val>{}</c:val>",
                num_cache("3", &[(0, "1"), (2, "3")])
            )
        ),
    );
    let (chart, diags) = only_chart(&chart_deck(&format!(
        "<c:barChart><c:barDir val=\"col\"/>{sers}</c:barChart>"
    )));
    assert!(diags.is_empty(), "{diags:?}");
    assert_eq!(chart.partname, "/ppt/charts/chart1.xml");
    assert_eq!(chart.chart_type, Some("COLUMN_CLUSTERED"));
    let plot = &chart.plots[0];
    assert_eq!(plot.kind, "BarPlot");
    assert_eq!(plot.categories.labels, ["A", "B", "C"]);
    assert_eq!(plot.categories.depth, 1);
    assert_eq!(
        plot.categories.flattened_labels,
        [vec!["A"], vec!["B"], vec!["C"]]
    );
    let names: Vec<_> = plot.series.iter().map(|s| (&*s.name, s.index)).collect();
    assert_eq!(names, [("First", 0), ("Second", 1)]);
    assert_eq!(plot.series[0].values, [Some(1.0), None, Some(3.0)]);
    assert_eq!(plot.series[1].values, [Some(4.0), None, Some(6.5)]);
    assert_eq!(plot.series[0].x_values, None);
    assert_eq!(plot.series[0].bubble_sizes, None);
}

#[test]
fn multi_level_categories_keep_their_hierarchy() {
    let lvl = |pts: &[(u32, &str)]| {
        let pts: String = pts
            .iter()
            .map(|(i, v)| format!("<c:pt idx=\"{i}\"><c:v>{v}</c:v></c:pt>"))
            .collect();
        format!("<c:lvl>{pts}</c:lvl>")
    };
    let cat = format!(
        "<c:cat><c:multiLvlStrRef><c:f>S!A1</c:f><c:multiLvlStrCache><c:ptCount val=\"3\"/>{}{}</c:multiLvlStrCache></c:multiLvlStrRef></c:cat>",
        lvl(&[(0, "a"), (1, "b"), (2, "c")]),
        lvl(&[(0, "X"), (2, "Y")]),
    );
    let sers = ser(
        0,
        0,
        "S",
        &format!("{cat}<c:val>{}</c:val>", num_cache("3", &[(0, "1")])),
    );
    let (chart, diags) = only_chart(&chart_deck(&format!(
        "<c:barChart><c:barDir val=\"bar\"/>{sers}</c:barChart>"
    )));
    assert!(diags.is_empty(), "{diags:?}");
    let cats = &chart.plots[0].categories;
    assert_eq!(cats.depth, 2);
    assert_eq!(cats.labels, ["a", "b", "c"]);
    assert_eq!(
        cats.flattened_labels,
        [vec!["X", "a"], vec!["X", "b"], vec!["Y", "c"]]
    );
}

#[test]
fn xy_and_bubble_series_read_their_own_caches() {
    let xy = ser(
        0,
        0,
        "P",
        &format!(
            "<c:xVal>{}</c:xVal><c:yVal>{}</c:yVal><c:bubbleSize>{}</c:bubbleSize>",
            num_cache("2", &[(0, "1.5"), (1, "2.5")]),
            num_cache("2", &[(0, "10"), (1, "20")]),
            num_cache("2", &[(1, "7")]),
        ),
    );
    let (chart, diags) = only_chart(&chart_deck(&format!(
        "<c:bubbleChart>{xy}</c:bubbleChart><c:scatterChart><c:scatterStyle val=\"lineMarker\"/></c:scatterChart>"
    )));
    assert!(diags.is_empty(), "{diags:?}");
    let kinds: Vec<_> = chart.plots.iter().map(|p| p.kind).collect();
    assert_eq!(kinds, ["BubblePlot", "XyPlot"]);
    let s = &chart.plots[0].series[0];
    assert_eq!(s.values, [Some(10.0), Some(20.0)]);
    assert_eq!(s.x_values, Some(vec![Some(1.5), Some(2.5)]));
    assert_eq!(s.bubble_sizes, Some(vec![None, Some(7.0)]));
    assert!(chart.plots[1].series.is_empty());
}

#[test]
fn string_x_values_and_unreadable_numbers_are_diagnostics_with_the_series_address() {
    let s = ser(
        0,
        0,
        "P",
        &format!(
            "<c:xVal>{}</c:xVal><c:yVal>{}</c:yVal>",
            str_cache(&["a", "b"]),
            num_cache("3", &[(0, "1"), (1, "n/a"), (2, "x")]),
        ),
    );
    let b = chart_deck(&format!("<c:scatterChart>{s}</c:scatterChart>"));
    let (chart, diags) = only_chart(&b);
    let series = &chart.plots[0].series[0];
    assert_eq!(series.x_values, None);
    assert_eq!(series.values, [Some(1.0), None, None]);
    let codes: Vec<_> = diags.iter().map(|d| d.code).collect();
    assert_eq!(codes, ["chart-bad-number", "chart-x-not-numeric"]);
    for d in &diags {
        assert_eq!(d.path, Some(vec![0, 0, 0]));
        assert_eq!(d.slide_index, Some(0));
        assert_eq!(d.partname.as_deref(), Some("/ppt/charts/chart1.xml"));
    }
    assert!(matches!(b.parse_err(true), FastError::Strict(d) if d.code == "chart-bad-number"));
}

#[test]
fn an_unknown_plot_is_skipped_and_a_3d_area_plot_has_no_series() {
    let s = ser(
        0,
        0,
        "S",
        &format!("<c:val>{}</c:val>", num_cache("1", &[(0, "1")])),
    );
    let (chart, diags) = only_chart(&chart_deck(&format!(
        "<c:stockChart/><c:area3DChart>{s}</c:area3DChart><c:lineChart>{s}</c:lineChart>"
    )));
    let kinds: Vec<_> = chart.plots.iter().map(|p| p.kind).collect();
    assert_eq!(kinds, ["Area3DPlot", "LinePlot"]);
    assert!(chart.plots[0].series.is_empty());
    assert_eq!(chart.plots[1].series.len(), 1);
    assert_eq!(chart.chart_type, None);
    let codes: Vec<_> = diags.iter().map(|d| (d.code, d.path.clone())).collect();
    assert_eq!(
        codes,
        [
            ("chart-unknown-plot", Some(vec![0])),
            ("chart-unknown-plot", Some(vec![0, 0])),
        ]
    );
}

#[test]
fn a_chart_cache_over_the_point_limit_is_a_budget_error() {
    let cap = super::budget::MAX_CHART_POINTS;
    for count in [(cap + 1).to_string(), "99999999999999999999999".to_owned()] {
        let s = ser(
            0,
            0,
            "S",
            &format!("<c:val>{}</c:val>", num_cache(&count, &[(0, "1")])),
        );
        let b = chart_deck(&format!("<c:lineChart>{s}</c:lineChart>"));
        for strict in [false, true] {
            match b.parse_err(strict) {
                FastError::Budget(message) => assert!(message.contains("limit"), "{message}"),
                other => panic!("{other}"),
            }
        }
    }
    let at_cap = ser(
        0,
        0,
        "S",
        &format!(
            "<c:val>{}</c:val>",
            num_cache(&cap.to_string(), &[(0, "1")])
        ),
    );
    let (chart, _) = only_chart(&chart_deck(&format!("<c:lineChart>{at_cap}</c:lineChart>")));
    assert_eq!(chart.plots[0].series[0].values.len(), cap);
}

#[test]
fn a_category_count_over_the_point_limit_is_a_budget_error() {
    let cat = format!(
        "<c:cat><c:strRef><c:f>S!A1</c:f><c:strCache><c:ptCount val=\"{}\"/></c:strCache></c:strRef></c:cat>",
        super::budget::MAX_CHART_POINTS + 1
    );
    let s = ser(0, 0, "S", &cat);
    let b = chart_deck(&format!("<c:lineChart>{s}</c:lineChart>"));
    assert!(matches!(b.parse_err(false), FastError::Budget(_)));
}

#[test]
fn a_dangling_chart_relationship_is_a_diagnostic_and_the_chart_is_none() {
    let b = builder().slide(slide(&chart_frame(2, "rIdGone")));
    let deck = b.parse();
    assert!(deck.slides[0].shapes[0].chart.is_none());
    assert_eq!(deck.diagnostics.len(), 1);
    assert_eq!(deck.diagnostics[0].code, "dangling-rel");
}

fn codes_of(b: &Builder) -> Vec<&'static str> {
    b.parse().diagnostics.iter().map(|d| d.code).collect()
}

#[test]
fn every_diagnostic_code_has_a_deck_that_reports_it_and_the_set_is_closed() {
    let broken_chart = |plots: &str| chart_deck(plots);
    let cat_without_v = "<c:cat><c:strRef><c:f>S!A1</c:f><c:strCache><c:ptCount val=\"1\"/><c:pt idx=\"0\"/></c:strCache></c:strRef></c:cat>";
    let no_order = "<c:ser><c:idx val=\"0\"/></c:ser>";
    let sections = |ids: &str| Builder {
        presentation_children: format!(
            "<p:extLst><p:ext uri=\"x\"><p14:sectionLst xmlns:p14=\"http://schemas.microsoft.com/office/powerpoint/2010/main\"><p14:section><p14:sldIdLst>{ids}</p14:sldIdLst></p14:section></p14:sectionLst></p:ext></p:extLst>"
        ),
        ..builder()
    };
    let marked = |p_pr: &str| builder().slide(slide(&text_shape(2, &format!("<a:p>{p_pr}</a:p>"))));
    let decks: Vec<(&str, Builder)> = vec![
        ("bad-level", marked("<a:pPr lvl=\"9\"/>")),
        (
            "bullet-conflict",
            marked("<a:pPr><a:buNone/><a:buBlip/></a:pPr>"),
        ),
        (
            "style-unreadable",
            Builder {
                master_shapes: "<p:sp>".to_owned(),
                ..builder().slide(slide(
                    &placeholder_sp(
                        2,
                        "idx=\"1\"",
                        "<a:xfrm><a:off x=\"1\" y=\"1\"/><a:ext cx=\"1\" cy=\"1\"/></a:xfrm>",
                    )
                    .replace("</p:sp>", "<p:txBody><a:p/></p:txBody></p:sp>"),
                ))
            },
        ),
        ("section-dangling-slide", sections("<p14:sldId id=\"9\"/>")),
        (
            "section-duplicate-slide",
            sections("<p14:sldId id=\"256\"/><p14:sldId id=\"256\"/>").slide(slide("")),
        ),
        (
            "bad-int",
            builder().slide(slide(&sp(
                2,
                "",
                "<a:xfrm><a:off x=\"1\" y=\"1\"/><a:ext cx=\"w\" cy=\"1\"/></a:xfrm>",
            ))),
        ),
        (
            "bad-length",
            builder().slide(slide(&sp(
                2,
                "",
                "<a:xfrm><a:off x=\"w\" y=\"1\"/><a:ext cx=\"1\" cy=\"1\"/></a:xfrm>",
            ))),
        ),
        (
            "bad-enum",
            builder().slide(slide(&placeholder_sp(2, "type=\"weird\"", ""))),
        ),
        (
            "dangling-rel",
            builder().slide(slide(&chart_frame(2, "rIdGone"))),
        ),
        (
            "missing-part",
            builder()
                .slide(slide(&chart_frame(2, "rIdC")).rel("rIdC", "chart", "../charts/chart1.xml"))
                .part(
                    "ppt/charts/chart1.xml",
                    crate::opc::constants::ct::DML_CHART,
                    &format!("<c:other {NS}/>"),
                ),
        ),
        ("chart-unknown-plot", broken_chart("<c:stockChart/>")),
        (
            "chart-bad-number",
            broken_chart(&format!(
                "<c:lineChart>{}</c:lineChart>",
                ser(
                    0,
                    0,
                    "S",
                    &format!("<c:val>{}</c:val>", num_cache("1", &[(0, "x")]))
                )
            )),
        ),
        (
            "chart-x-not-numeric",
            broken_chart(&format!(
                "<c:scatterChart>{}</c:scatterChart>",
                ser(
                    0,
                    0,
                    "S",
                    &format!("<c:xVal>{}</c:xVal>", str_cache(&["a"]))
                )
            )),
        ),
        (
            "chart-malformed",
            broken_chart(&format!(
                "<c:lineChart>{no_order}{}</c:lineChart>",
                ser(1, 1, "S", cat_without_v)
            )),
        ),
        (
            "notes-unreadable",
            builder()
                .slide(
                    slide("")
                        .rel("rIdN", "notesSlide", "../notesSlides/notesSlide1.xml")
                        .rel("rIdM", "notesSlide", "../notesSlides/notesSlide1.xml"),
                )
                .part(
                    "ppt/notesSlides/notesSlide1.xml",
                    crate::opc::constants::ct::PML_NOTES_SLIDE,
                    &notes_part(""),
                ),
        ),
    ];
    let mut seen = std::collections::BTreeSet::new();
    for (code, b) in &decks {
        let recorded_only = matches!(*code, "bad-level" | "bullet-conflict" | "style-unreadable");
        let found = if recorded_only {
            // Only the lean reader: the other one parses every part on opening.
            let deck = read_with(&b.bytes(), true, 1).unwrap();
            deck.diagnostics.iter().map(|d| d.code).collect()
        } else {
            codes_of(b)
        };
        assert!(found.contains(code), "{code}: {found:?}");
        seen.extend(found);
        if recorded_only {
            continue;
        }
        match b.parse_err(true) {
            FastError::Strict(d) => assert_eq!(d.code, *code),
            FastError::Core(_) if matches!(*code, "missing-part" | "notes-unreadable") => {}
            other => panic!("{code}: {other}"),
        }
    }
    for code in &seen {
        assert!(super::model::DIAGNOSTIC_CODES.contains(code), "{code}");
    }
    let cut: Vec<_> = super::model::DIAGNOSTIC_CODES
        .iter()
        .filter(|c| !seen.contains(*c))
        .collect();
    assert_eq!(cut, [&"chart-multilevel-dropped"]);
}

#[test]
fn category_levels_over_the_budget_are_an_error() {
    let level = |n: usize| format!("<c:lvl><c:pt idx=\"0\"><c:v>l{n}</c:v></c:pt></c:lvl>");
    for (levels, ok) in [
        (super::budget::MAX_CATEGORY_LEVELS, true),
        (super::budget::MAX_CATEGORY_LEVELS + 2, false),
    ] {
        let lvls: String = (0..levels).map(level).collect();
        let cat = format!(
            "<c:cat><c:multiLvlStrRef><c:f>S!A1</c:f><c:multiLvlStrCache><c:ptCount val=\"1\"/>{lvls}</c:multiLvlStrCache></c:multiLvlStrRef></c:cat>"
        );
        let s = ser(0, 0, "S", &cat);
        let b = chart_deck(&format!("<c:lineChart>{s}</c:lineChart>"));
        let result = extract(&b.package(), false);
        assert_eq!(result.is_ok(), ok, "{levels} levels");
        if !ok {
            assert!(matches!(result, Err(FastError::Budget(m)) if m.contains("category levels")));
        }
    }
}

#[test]
fn a_placeholder_graphic_frame_has_the_kind_of_its_content() {
    let frame = |id: u32, uri: &str| {
        format!(
            "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"{id}\" name=\"f\"/><p:cNvGraphicFramePr/><p:nvPr><p:ph idx=\"1\"/></p:nvPr></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"{uri}\"/></a:graphic></p:graphicFrame>"
        )
    };
    let shapes = only_slide(
        &[
            frame(2, "http://schemas.openxmlformats.org/drawingml/2006/chart"),
            frame(3, "http://schemas.openxmlformats.org/drawingml/2006/table"),
            frame(4, "http://example.test/other"),
        ]
        .concat(),
    );
    let kinds: Vec<_> = shapes.iter().map(|s| s.kind).collect();
    assert_eq!(kinds, ["CHART", "TABLE", "UNKNOWN"]);
    assert!(shapes.iter().all(|s| s.placeholder.is_some()));
}

#[test]
fn numeric_text_in_a_string_x_cache_is_still_not_read() {
    let s = ser(
        0,
        0,
        "P",
        &format!(
            "<c:xVal>{}</c:xVal><c:yVal>{}</c:yVal>",
            str_cache(&["100", "250.5"]),
            num_cache("2", &[(0, "1"), (1, "2")]),
        ),
    );
    let (chart, diags) = only_chart(&chart_deck(&format!(
        "<c:scatterChart>{s}</c:scatterChart>"
    )));
    assert_eq!(chart.plots[0].series[0].x_values, None);
    let codes: Vec<_> = diags.iter().map(|d| d.code).collect();
    assert_eq!(codes, ["chart-x-not-numeric"]);
}

#[test]
fn every_string_source_of_x_is_a_diagnostic_and_none() {
    for source in [
        "<c:strLit><c:ptCount val=\"1\"/><c:pt idx=\"0\"><c:v>1</c:v></c:pt></c:strLit>",
        "<c:multiLvlStrRef><c:f>S!A1</c:f></c:multiLvlStrRef>",
    ] {
        let s = ser(
            0,
            0,
            "P",
            &format!(
                "<c:xVal>{source}</c:xVal><c:yVal>{}</c:yVal>",
                num_cache("1", &[(0, "1")]),
            ),
        );
        let (chart, diags) = only_chart(&chart_deck(&format!(
            "<c:scatterChart>{s}</c:scatterChart>"
        )));
        assert_eq!(chart.plots[0].series[0].x_values, None);
        assert_eq!(diags.len(), 1);
        assert_eq!(diags[0].code, "chart-x-not-numeric");
    }
}

#[test]
fn a_category_count_no_list_can_hold_is_a_budget_error() {
    let cat = "<c:cat><c:strRef><c:f>S!A1</c:f><c:strCache><c:ptCount val=\"99999999999999999999999\"/></c:strCache></c:strRef></c:cat>";
    let s = ser(0, 0, "S", cat);
    let b = chart_deck(&format!("<c:lineChart>{s}</c:lineChart>"));
    for strict in [false, true] {
        assert!(matches!(b.parse_err(strict), FastError::Budget(_)));
    }
}

mod json {
    use serde_json::{Value, json};

    use super::super::model::{
        BulletModel, CategoriesModel, CellModel, ChartModel, CorePropsModel, DeckModel, Diagnostic,
        Moment, NotesModel, ParagraphModel, PartModel, PictureModel, PlaceholderModel, PlotModel,
        RelModel, RowModel, RunModel, SectionModel, SeriesModel, ShapeModel, SlideModel, Span,
        TableModel, TextFrameModel, Underline,
    };
    use super::{builder, slide, sp, text_shape};

    fn to_value(deck: &DeckModel) -> Value {
        let mut out = Vec::new();
        deck.write_mirror_json(&mut out).unwrap();
        serde_json::from_slice(&out).expect("the writer emits valid JSON")
    }

    fn bare_shape(id: i64, kind: &'static str) -> ShapeModel {
        ShapeModel {
            shape_id: id,
            name: format!("Shape {id}"),
            kind,
            left: None,
            top: None,
            width: None,
            height: None,
            rotation: 0.0,
            placeholder: None,
            text_frame: None,
            table: None,
            chart: None,
            picture: None,
            shapes: Vec::new(),
            hidden: false,
            alt_text: None,
            alt_title: None,
        }
    }

    fn frame(text: &str, underline: Underline) -> TextFrameModel {
        TextFrameModel {
            paragraphs: vec![ParagraphModel {
                level: 1,
                text: text.to_owned(),
                runs: vec![RunModel {
                    text: text.to_owned(),
                    bold: Some(true),
                    underline,
                    size: Some(1800),
                    font_name: Some("Calibri".into()),
                    ..RunModel::default()
                }],
                spans: vec![Span::Run(0)],
                bullet: Some(std::sync::Arc::new(BulletModel {
                    kind: "autonum",
                    char: None,
                    scheme: Some("arabicPeriod".into()),
                    start_at: Some(2),
                })),
            }],
        }
    }

    fn rel(id: &str) -> RelModel {
        RelModel {
            r_id: id.into(),
            reltype: "t".into(),
            target: format!("/x/{id}"),
            is_external: id == "rId2",
        }
    }

    fn rich_deck() -> DeckModel {
        let mut inner = bare_shape(11, "autoshape");
        inner.text_frame = Some(frame("hi", Underline::Other("dbl".into())));
        inner.placeholder = Some(PlaceholderModel {
            ty: "title",
            idx: 0,
        });
        inner.rotation = 12.5;
        let mut group = bare_shape(10, "group");
        group.left = Some(-5);
        group.shapes = vec![bare_shape(12, "line"), inner];
        let mut grid = bare_shape(13, "table");
        grid.table = Some(TableModel {
            column_widths: vec![100, 200],
            rows: vec![RowModel {
                height: 7,
                cells: vec![
                    CellModel::default(),
                    CellModel {
                        text_frame: Some(frame("c", Underline::None)),
                        is_merge_origin: true,
                        span_width: 2,
                        ..CellModel::default()
                    },
                ],
            }],
        });
        let mut chart = bare_shape(14, "chart");
        chart.chart = Some(ChartModel {
            partname: "/ppt/charts/chart1.xml".into(),
            chart_type: Some("bar"),
            plots: vec![
                PlotModel {
                    kind: "bar",
                    categories: CategoriesModel {
                        labels: vec!["a".into(), "b".into()],
                        depth: 2,
                        flattened_labels: vec![vec!["x".into(), "a".into()], vec!["y".into()]],
                    },
                    series: vec![
                        SeriesModel {
                            name: "s0".into(),
                            index: 0,
                            values: vec![Some(1.0), None, Some(f64::NAN), Some(0.1)],
                            x_values: None,
                            bubble_sizes: None,
                        },
                        SeriesModel {
                            name: "s1".into(),
                            index: 1,
                            values: vec![Some(f64::INFINITY)],
                            x_values: Some(vec![Some(1e300), Some(-0.0)]),
                            bubble_sizes: Some(vec![None]),
                        },
                    ],
                },
                PlotModel {
                    kind: "line",
                    categories: CategoriesModel::default(),
                    series: Vec::new(),
                },
            ],
            title: None,
        });
        let mut pic = bare_shape(15, "picture");
        pic.picture = Some(PictureModel {
            r_id: Some("rId3".into()),
            partname: None,
            content_type: Some("image/png".into()),
        });
        DeckModel {
            slide_width: Some(9_144_000),
            slide_height: None,
            core_properties: Some(CorePropsModel {
                title: "T\u{1f600}".into(),
                revision: crate::py::PyInt::Small(7),
                created: Some(Moment {
                    year: 2020,
                    month: 2,
                    day: 3,
                    hour: 4,
                    minute: 5,
                    second: 6,
                }),
                ..super::empty_core_props()
            }),
            slides: vec![
                SlideModel {
                    index: 0,
                    slide_id: 256,
                    partname: "/ppt/slides/slide1.xml".into(),
                    name: "S1".into(),
                    layout_partname: Some("/l".into()),
                    layout_name: None,
                    shapes: vec![group, grid, chart, pic],
                    notes: Some(NotesModel {
                        partname: "/n".into(),
                        text_frame: Some(frame("note", Underline::Single)),
                        frame_in_source: true,
                        placeholder_index: 3,
                        hidden: false,
                    }),
                    hidden: false,
                    part_index: Some(1),
                },
                SlideModel {
                    index: 1,
                    slide_id: 257,
                    partname: "/ppt/slides/slide2.xml".into(),
                    name: "S2".into(),
                    layout_partname: None,
                    layout_name: None,
                    shapes: vec![bare_shape(2, "autoshape")],
                    notes: None,
                    part_index: None,
                    hidden: false,
                },
            ],
            parts: vec![
                PartModel {
                    partname: "/p0".into(),
                    content_type: None,
                    relationships: Vec::new(),
                },
                PartModel {
                    partname: "/p1".into(),
                    content_type: Some("ct".into()),
                    relationships: vec![rel("rId1"), rel("rId2")],
                },
            ],
            relationships: vec![rel("rId9")],
            diagnostics: vec![
                Diagnostic {
                    code: "bad-int",
                    message: "m".into(),
                    partname: Some("/p".into()),
                    slide_index: Some(0),
                    path: Some(vec![0, 1]),
                },
                Diagnostic {
                    code: "missing-part",
                    message: String::new(),
                    partname: None,
                    slide_index: None,
                    path: None,
                },
            ],
            sections: vec![SectionModel {
                section_id: Some("{A}".into()),
                name: None,
                slide_ids: vec![256, 257],
            }],
        }
    }

    fn at<'a>(value: &'a Value, keys: &[&str]) -> &'a Value {
        keys.iter().fold(value, |v, k| match k.parse::<usize>() {
            Ok(i) => &v[i],
            Err(_) => &v[*k],
        })
    }

    #[test]
    fn a_deck_with_every_field_set_is_written_as_the_tree_the_classes_expose() {
        let v = to_value(&rich_deck());
        assert_eq!(v["schema_version"], 1);
        assert_eq!(v["slide_width"], 9_144_000);
        assert_eq!(v["slide_height"], Value::Null);
        assert_eq!(v["core_properties"]["title"], "T\u{1f600}");
        assert_eq!(v["core_properties"]["created"], "2020-02-03T04:05:06");
        assert_eq!(v["core_properties"]["modified"], Value::Null);
        assert_eq!(v["core_properties"]["revision"], 7);
        assert_eq!(
            v["diagnostics"],
            json!([
                {"code": "bad-int", "message": "m", "partname": "/p", "slide_index": 0, "path": [0, 1]},
                {"code": "missing-part", "message": "", "partname": null, "slide_index": null, "path": null},
            ])
        );
        assert_eq!(
            v["parts"][1]["relationships"],
            json!([
                {"r_id": "rId1", "reltype": "t", "target": "/x/rId1", "is_external": false},
                {"r_id": "rId2", "reltype": "t", "target": "/x/rId2", "is_external": true},
            ])
        );
        assert_eq!(v["relationships"][0]["r_id"], "rId9");
    }

    #[test]
    fn a_slide_shares_the_relationships_of_its_part_and_has_none_without_one() {
        let v = to_value(&rich_deck());
        assert_eq!(
            v["slides"][0]["relationships"],
            v["parts"][1]["relationships"]
        );
        assert_eq!(v["slides"][1]["relationships"], json!([]));
        assert_eq!(v["slides"][0]["layout_name"], Value::Null);
        assert_eq!(v["slides"][1]["layout_partname"], Value::Null);
    }

    #[test]
    fn addresses_follow_the_walk_the_classes_are_built_in() {
        let v = to_value(&rich_deck());
        let s0 = &v["slides"][0];
        let inner = at(s0, &["shapes", "0", "shapes", "1"]);
        assert_eq!(inner["path"], json!([0, 1]));
        assert_eq!(
            (&inner["slide_index"], &inner["slide_id"]),
            (&json!(0), &json!(256))
        );
        let run = at(inner, &["text_frame", "paragraphs", "0", "runs", "0"]);
        assert_eq!(run["path"], json!([0, 1, 0, 0]));
        assert_eq!(run["underline"], "dbl");
        assert_eq!(
            at(inner, &["text_frame", "paragraphs", "0"])["path"],
            json!([0, 1, 0])
        );
        let cell = at(s0, &["shapes", "1", "table", "rows", "0", "cells", "1"]);
        assert_eq!(cell["path"], json!([1, 0, 1]));
        assert_eq!(cell["is_merge_origin"], true);
        assert_eq!(cell["span_width"], 2);
        assert_eq!(
            at(cell, &["text_frame", "paragraphs", "0", "runs", "0"])["underline"],
            false
        );
        let plot = at(s0, &["shapes", "2", "chart", "plots", "1"]);
        assert_eq!(plot["path"], json!([2, 1]));
        let series = at(s0, &["shapes", "2", "chart", "plots", "0", "series", "1"]);
        assert_eq!(series["path"], json!([2, 0, 1]));
        let note = at(s0, &["notes", "text_frame", "paragraphs", "0"]);
        assert_eq!(note["path"], json!([3, 0]));
        assert_eq!(note["slide_id"], 256);
        assert_eq!(at(note, &["runs", "0"])["underline"], true);
        assert_eq!(
            at(&v["slides"][1], &["shapes", "0"])["slide_id"],
            257,
            "the second slide takes its own address"
        );
        assert_eq!(at(&v["slides"][1], &["shapes", "0"])["path"], json!([0]));
    }

    #[test]
    fn numbers_keep_their_round_trip_value_and_non_finite_ones_are_null() {
        let v = to_value(&rich_deck());
        let s0 = at(
            &v["slides"][0],
            &["shapes", "2", "chart", "plots", "0", "series", "0"],
        );
        assert_eq!(s0["values"], json!([1.0, null, null, 0.1]));
        let s1 = at(
            &v["slides"][0],
            &["shapes", "2", "chart", "plots", "0", "series", "1"],
        );
        assert_eq!(s1["values"], json!([null]));
        assert_eq!(s1["x_values"], json!([1e300, -0.0]));
        assert_eq!(s1["bubble_sizes"], json!([null]));
        assert_eq!(s0["x_values"], Value::Null);
        let inner = at(&v["slides"][0], &["shapes", "0", "shapes", "1"]);
        assert_eq!(inner["rotation"], 12.5);
        assert_eq!(at(&v["slides"][0], &["shapes", "0"])["left"], -5);
    }

    #[test]
    fn floats_survive_a_round_trip_bit_for_bit() {
        let samples = [
            0.1,
            1.0 / 3.0,
            f64::MAX,
            f64::MIN_POSITIVE,
            5e-324,
            1e21,
            123_456_789.012_345_67,
            -2.5e-8,
        ];
        let mut shape = bare_shape(1, "chart");
        shape.chart = Some(ChartModel {
            partname: "/c".into(),
            chart_type: None,
            plots: vec![PlotModel {
                kind: "bar",
                categories: CategoriesModel::default(),
                series: vec![SeriesModel {
                    values: samples.iter().map(|f| Some(*f)).collect(),
                    ..SeriesModel::default()
                }],
            }],
            title: None,
        });
        let mut deck = DeckModel::default();
        deck.slides.push(SlideModel {
            index: 0,
            slide_id: 1,
            partname: "/s".into(),
            name: String::new(),
            layout_partname: None,
            layout_name: None,
            shapes: vec![shape],
            notes: None,
            part_index: None,
            hidden: false,
        });
        let v = to_value(&deck);
        let got = at(
            &v["slides"][0],
            &[
                "shapes", "0", "chart", "plots", "0", "series", "0", "values",
            ],
        );
        for (sample, read) in samples.iter().zip(got.as_array().unwrap()) {
            assert_eq!(
                read.as_f64().unwrap().to_bits(),
                sample.to_bits(),
                "{sample:e}"
            );
        }
    }

    #[test]
    fn text_is_escaped_per_rfc_8259_and_read_back_unchanged() {
        let mut nasty = String::new();
        for c in 0u32..0x80 {
            nasty.push(char::from_u32(c).unwrap());
        }
        nasty.push_str("é\u{2028}\u{2029}\u{fffd}\u{ffff}\u{1f600}\u{10ffff}\"\\/\u{b}\u{7f}");
        let deck = DeckModel {
            core_properties: Some(CorePropsModel {
                title: nasty.clone(),
                ..super::empty_core_props()
            }),
            diagnostics: vec![Diagnostic {
                code: "bad-int",
                message: nasty.clone(),
                partname: None,
                slide_index: None,
                path: None,
            }],
            ..DeckModel::default()
        };
        let mut out = Vec::new();
        deck.write_mirror_json(&mut out).unwrap();
        let text = std::str::from_utf8(&out).expect("UTF-8");
        assert!(
            text.bytes().all(|b| b >= 0x20),
            "no raw control byte in the output"
        );
        assert!(text.contains("\\u000b"), "a vertical tab is a \\u escape");
        assert!(text.contains("\\u0000"));
        assert!(text.contains("\\n") && text.contains("\\t") && text.contains("\\b"));
        let v: Value = serde_json::from_str(text).unwrap();
        assert_eq!(v["core_properties"]["title"], nasty.as_str());
        assert_eq!(v["diagnostics"][0]["message"], nasty.as_str());
    }

    #[test]
    fn a_parsed_deck_is_written_as_valid_json_with_its_text() {
        let body = format!(
            "{}{}",
            text_shape(
                2,
                "<a:p><a:r><a:t>one \"two\"</a:t></a:r><a:br/><a:r><a:t>t\u{e9}</a:t></a:r></a:p>"
            ),
            sp(3, "", "")
        );
        let deck = builder().slide(slide(&body)).parse();
        let v = to_value(&deck);
        let shape = at(&v["slides"][0], &["shapes", "0"]);
        assert_eq!(shape["name"], deck.slides[0].shapes[0].name.as_str());
        assert_eq!(
            at(shape, &["text_frame", "paragraphs", "0"])["text"],
            deck.slides[0].shapes[0]
                .text_frame
                .as_ref()
                .unwrap()
                .paragraphs[0]
                .text
                .as_str()
        );
        assert_eq!(v["slides"][0]["shapes"].as_array().unwrap().len(), 2);
        assert_eq!(v["slide_width"], 9_144_000);
    }
}

fn empty_core_props() -> super::model::CorePropsModel {
    super::model::CorePropsModel {
        title: String::new(),
        subject: String::new(),
        author: String::new(),
        keywords: String::new(),
        comments: String::new(),
        category: String::new(),
        last_modified_by: String::new(),
        content_status: String::new(),
        identifier: String::new(),
        language: String::new(),
        version: String::new(),
        revision: crate::py::PyInt::Small(0),
        created: None,
        modified: None,
        last_printed: None,
    }
}
