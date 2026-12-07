//! The decisions of upstream's `_OleObjectElementCreator` (`pptx/shapes/shapetree.py:1002-1190`)
//! that depend only on the `progId` argument: the icon, its size, the shape's name and the
//! relationship type of the embedded object.

pub use crate::enums::ProgId;
use crate::error::Result;
use crate::opc::constants::rt;
use crate::opc::{Owner, Package, PartId};
use crate::shapes::movie;
use crate::xml::NodeId;
use crate::{embedded, table};

pub const DEFAULT_ICON_CX: i64 = 965_200;
pub const DEFAULT_ICON_CY: i64 = 609_600;

const GENERIC_ICON: &str = "generic-icon.emf";

static DOCX_ICON: &[u8] = include_bytes!("../../templates/docx-icon.emf");
static GENERIC_ICON_BYTES: &[u8] = include_bytes!("../../templates/generic-icon.emf");
static PPTX_ICON: &[u8] = include_bytes!("../../templates/pptx-icon.emf");
static XLSX_ICON: &[u8] = include_bytes!("../../templates/xlsx-icon.emf");

pub fn prog_id_text(p: ProgId) -> &'static str {
    p.prog_id()
}

/// `_icon_image_file`: a `PROG_ID` member's icon, else the generic one.
pub fn icon_filename(p: Option<ProgId>) -> &'static str {
    p.map_or(GENERIC_ICON, ProgId::icon_filename)
}

pub fn icon_bytes(p: Option<ProgId>) -> &'static [u8] {
    match p {
        Some(ProgId::Docx) => DOCX_ICON,
        Some(ProgId::Pptx) => PPTX_ICON,
        Some(ProgId::Xlsx) => XLSX_ICON,
        None => GENERIC_ICON_BYTES,
    }
}

/// `_cx` and `_cy` when the caller gave none.
pub fn shape_size(p: Option<ProgId>) -> (i64, i64) {
    p.map_or((DEFAULT_ICON_CX, DEFAULT_ICON_CY), |p| {
        (p.width(), p.height())
    })
}

/// `SlidePart.add_embedded_ole_object_part`: a `PROG_ID` member relates its object as a
/// package, any other `progId` as an OLE object.
pub fn ole_reltype(p: Option<ProgId>) -> &'static str {
    match p {
        Some(_) => rt::PACKAGE,
        None => rt::OLE_OBJECT,
    }
}

/// `_shape_name`: `"Object %d" % (shape_id - 1)`.
pub fn shape_name(shape_id: i64) -> String {
    format!("Object {}", shape_id - 1)
}

/// The arguments of `add_ole_object`; the lengths are EMU, `None` where upstream has a default.
#[derive(Clone, Debug)]
pub struct OleObject<'a> {
    pub blob: Vec<u8>,
    /// A `PROG_ID` member, or any other `progId` string.
    pub prog_id: std::result::Result<ProgId, &'a str>,
    pub x: i64,
    pub y: i64,
    pub cx: Option<i64>,
    pub cy: Option<i64>,
    /// The icon's bytes; the shipped icon of `prog_id` when `None`.
    pub icon: Option<&'a [u8]>,
    pub icon_width: Option<i64>,
    pub icon_height: Option<i64>,
}

/// `_BaseGroupShapes.add_ole_object` with the object file already read: the shape id, the
/// embedded part and its relationship, the icon image and its relationship, then the frame
/// appended to `sp_tree` and a group refitted around it. A failure leaves what was added
/// before it.
pub fn add_ole_object(
    pkg: &mut Package,
    slide: PartId,
    sp_tree: NodeId,
    object: OleObject<'_>,
) -> Result<NodeId> {
    let shape_id = crate::shapes::next_shape_id(pkg.xml(slide)?, sp_tree)?;
    let member = object.prog_id.ok();
    let embedded = member.map(|p| match p {
        ProgId::Docx => embedded::ProgId::Docx,
        ProgId::Pptx => embedded::ProgId::Pptx,
        ProgId::Xlsx => embedded::ProgId::Xlsx,
    });
    let part = embedded::new_embedded(pkg, embedded, object.blob)?;
    let ole_r_id = pkg
        .rels_mut(Owner::Part(slide))
        .get_or_add(ole_reltype(member), part);
    let icon = object.icon.unwrap_or_else(|| icon_bytes(member));
    let icon_r_id = movie::image_rid(pkg, slide, icon)?;
    let (width, height) = shape_size(member);
    let xml = table::ole_graphic_frame_xml(&table::OleFrameText {
        id: &shape_id.to_string(),
        name: &shape_name(i64::try_from(shape_id).unwrap_or(i64::MAX)),
        ole_r_id: &ole_r_id,
        prog_id: match object.prog_id {
            Ok(member) => prog_id_text(member),
            Err(other) => other,
        },
        icon_r_id: &icon_r_id,
        x: &object.x.to_string(),
        y: &object.y.to_string(),
        cx: &object.cx.unwrap_or(width).to_string(),
        cy: &object.cy.unwrap_or(height).to_string(),
        img_w: &object.icon_width.unwrap_or(DEFAULT_ICON_CX).to_string(),
        img_h: &object.icon_height.unwrap_or(DEFAULT_ICON_CY).to_string(),
    });
    let doc = pkg.xml_mut(slide)?;
    let frame = crate::shapes::detached(doc, &xml)?;
    doc.append(sp_tree, frame)?;
    crate::shapes::recalculate_extents(doc, sp_tree)?;
    Ok(frame)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::error::Error;
    use crate::opc::constants::ct;
    use crate::opc::{Owner, PackUri, PartBody, PartKind};
    use crate::slide::sld_xml;
    use crate::xml::Document;

    fn deck() -> (Package, PartId, NodeId) {
        let mut pkg = Package::detached();
        let doc = Document::parse(sld_xml().as_bytes()).unwrap();
        let slide = pkg.add_part(
            PackUri::new("/ppt/slides/slide1.xml").unwrap(),
            ct::PML_SLIDE,
            PartKind::Slide,
            PartBody::from_document(doc),
        );
        pkg.rels_mut(Owner::Package).get_or_add(rt::SLIDE, slide);
        let sp_tree = {
            let doc = pkg.xml(slide).unwrap();
            crate::slide::sp_tree(doc, doc.root()).unwrap()
        };
        (pkg, slide, sp_tree)
    }

    fn object(
        blob: &[u8],
        prog_id: std::result::Result<ProgId, &'static str>,
    ) -> OleObject<'static> {
        OleObject {
            blob: blob.to_vec(),
            prog_id,
            x: 0,
            y: 0,
            cx: None,
            cy: None,
            icon: None,
            icon_width: None,
            icon_height: None,
        }
    }

    fn rels(pkg: &Package, slide: PartId) -> Vec<(String, String, String)> {
        pkg.rels(Owner::Part(slide))
            .iter()
            .map(|r| {
                (
                    r.rId().to_owned(),
                    r.reltype().rsplit('/').next().unwrap().to_owned(),
                    pkg.partname(r.target_part().unwrap()).as_str().to_owned(),
                )
            })
            .collect()
    }

    fn xml_of(pkg: &Package, slide: PartId) -> String {
        String::from_utf8(pkg.blob(slide).unwrap().into_owned()).unwrap()
    }

    // Planner probe p4.py 2026-11-22 (T24-plan §2): `ole rels`, `ole xml`, `ole =>`.
    #[test]
    fn a_prog_id_member_embeds_a_package_and_its_icon() {
        let (mut pkg, slide, sp_tree) = deck();
        add_ole_object(
            &mut pkg,
            slide,
            sp_tree,
            object(b"XLSXBYTES", Ok(ProgId::Xlsx)),
        )
        .unwrap();
        assert_eq!(
            rels(&pkg, slide),
            [
                (
                    "rId1",
                    "package",
                    "/ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"
                ),
                ("rId2", "image", "/ppt/media/image1.wmf"),
            ]
            .map(|(a, b, c)| (a.to_owned(), b.to_owned(), c.to_owned()))
        );
        let xml = xml_of(&pkg, slide);
        assert!(
            xml.contains(r#"<p:cNvPr id="2" name="Object 1"/>"#),
            "{xml}"
        );
        assert!(xml.contains(r#"<a:ext cx="965200" cy="609600"/>"#));
        assert!(
            xml.contains(r#"r:id="rId1" imgW="965200" imgH="609600" progId="Excel.Sheet.12""#),
            "{xml}"
        );
        assert!(xml.contains(r#"<a:blip r:embed="rId2"/>"#));
    }

    // `str progid`, `same blob twice`: an `oleObject%d.bin` part every time, never shared; one
    // icon image for all.
    #[test]
    fn any_other_prog_id_embeds_an_ole_object_and_never_shares_it() {
        let (mut pkg, slide, sp_tree) = deck();
        for _ in 0..2 {
            add_ole_object(&mut pkg, slide, sp_tree, object(b"B", Err("Foo.Bar.1"))).unwrap();
        }
        let r = rels(&pkg, slide);
        assert_eq!(r.len(), 3);
        assert_eq!(
            (r[0].1.as_str(), r[0].2.as_str()),
            ("oleObject", "/ppt/embeddings/oleObject1.bin")
        );
        assert_eq!(r[2].2, "/ppt/embeddings/oleObject2.bin");
        assert!(xml_of(&pkg, slide).contains(r#"progId="Foo.Bar.1""#));
    }

    // `custom sizes`: the four size arguments replace the defaults one by one.
    #[test]
    fn explicit_sizes_replace_the_defaults() {
        let (mut pkg, slide, sp_tree) = deck();
        let mut custom = object(b"F", Ok(ProgId::Docx));
        (custom.cx, custom.cy, custom.icon_width, custom.icon_height) =
            (Some(111), Some(222), Some(333), Some(444));
        add_ole_object(&mut pkg, slide, sp_tree, custom).unwrap();
        let xml = xml_of(&pkg, slide);
        assert!(xml.contains(r#"<a:ext cx="111" cy="222"/>"#), "{xml}");
        assert!(xml.contains(r#"imgW="333" imgH="444" progId="Word.Document.12""#));
    }

    // `after bad icon`: the object part and its rel stay, no shape is added.
    #[test]
    fn a_bad_icon_leaves_the_object_part_and_no_shape() {
        let (mut pkg, slide, sp_tree) = deck();
        let mut bad = object(b"G", Ok(ProgId::Pptx));
        bad.icon = Some(b"bad");
        let err = add_ole_object(&mut pkg, slide, sp_tree, bad).unwrap_err();
        assert!(matches!(err, Error::UnidentifiedImage(_)), "{err:?}");
        assert_eq!(rels(&pkg, slide).len(), 1);
        assert!(!xml_of(&pkg, slide).contains("graphicFrame"));
    }

    // `group ole => ('Object 10', 965200, 609600)`: the group takes the child's extents.
    #[test]
    fn a_group_is_refitted_around_its_new_object() {
        let (mut pkg, slide, sp_tree) = deck();
        let group = {
            let doc = pkg.xml_mut(slide).unwrap();
            let xml = crate::shapes::GRPSP_TMPL
                .replacen("%d", "2", 1)
                .replacen("%s", "Group 1", 1);
            let node = crate::shapes::detached(doc, &xml).unwrap();
            doc.append(sp_tree, node).unwrap();
            node
        };
        add_ole_object(&mut pkg, slide, group, object(b"H", Ok(ProgId::Xlsx))).unwrap();
        let xml = xml_of(&pkg, slide);
        assert!(
            xml.contains(r#"<a:chExt cx="965200" cy="609600"/>"#),
            "{xml}"
        );
    }

    // Planner probe p4.py 2026-11-22 (T24-plan §2): `ole => (…, 965200, 609600, …, 'Excel.Sheet.12', …)`,
    // `str progid => ('Object 2', …, 'Foo.Bar.1', 965200, 609600)`, `ole rels` and `progid 42`.
    #[test]
    fn a_prog_id_member_gives_its_icon_size_and_name() {
        assert_eq!(prog_id_text(ProgId::Xlsx), "Excel.Sheet.12");
        assert_eq!(prog_id_text(ProgId::Docx), "Word.Document.12");
        assert_eq!(prog_id_text(ProgId::Pptx), "PowerPoint.Show.12");
        assert_eq!(shape_size(Some(ProgId::Xlsx)), (965_200, 609_600));
        assert_eq!(icon_filename(Some(ProgId::Pptx)), "pptx-icon.emf");
        assert_eq!(ole_reltype(Some(ProgId::Docx)), rt::PACKAGE);
    }

    #[test]
    fn any_other_prog_id_gets_the_generic_icon_and_default_size() {
        assert_eq!(icon_filename(None), "generic-icon.emf");
        assert_eq!(shape_size(None), (DEFAULT_ICON_CX, DEFAULT_ICON_CY));
        assert_eq!(ole_reltype(None), rt::OLE_OBJECT);
        assert_eq!((DEFAULT_ICON_CX, DEFAULT_ICON_CY), (965_200, 609_600));
    }

    #[test]
    fn the_shape_name_counts_from_the_id_less_one() {
        assert_eq!(shape_name(2), "Object 1");
        assert_eq!(shape_name(11), "Object 10");
    }

    // Oracle probe (python-pptx 1.0.2 `pptx/templates/{docx,pptx,xlsx,generic}-icon.emf` SHA-1
    // digests and byte lengths; pptx/shapes/shapetree.py:1117-1124).
    #[test]
    fn the_icon_bytes_are_the_files_upstream_ships() {
        for (p, name, len, sha1) in [
            (
                Some(ProgId::Docx),
                "docx-icon.emf",
                127_228,
                "a4f10278dfb2983cceb9d202bf2cf90aee5d31e7",
            ),
            (
                Some(ProgId::Pptx),
                "pptx-icon.emf",
                5_492,
                "33f93ff323ee3166745e2e2c290492602b15d715",
            ),
            (
                Some(ProgId::Xlsx),
                "xlsx-icon.emf",
                130_380,
                "239f25995365c40c834f9c227025f78567a6f1c7",
            ),
            (
                None,
                "generic-icon.emf",
                5_396,
                "fb36da5428b0315ffaa9d933f5052c34c068276c",
            ),
        ] {
            let bytes = icon_bytes(p);
            assert_eq!(bytes.len(), len, "{name}");
            assert_eq!(crate::image::sha1_hex(bytes), sha1, "{name}");
            assert_eq!(icon_filename(p), name);
        }
    }
}
