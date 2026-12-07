//! Inventory, metadata and thumbnail on decks built from literal XML.

use std::collections::{BTreeMap, BTreeSet};

use super::lean::LeanIndex;
use super::model::{DeckModel, InventoryModel, ShapeModel, TextFrameModel};
use super::tests::{Builder, builder, slide};
use super::{FastError, metadata, thumbnail};
use crate::opc::constants::ct;
use crate::opc::zipio::{Deflated, ZipArchive, ZipWriter};

const GROUP_OPEN: &str = "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"5\" name=\"g\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>";
const GROUP_CLOSE: &str = "</p:grpSp>";

fn textbox(id: u32, faces: &[&str]) -> String {
    let runs: String = faces
        .iter()
        .map(|face| {
            let font = if face.is_empty() {
                String::new()
            } else {
                format!("<a:latin typeface=\"{face}\"/>")
            };
            format!("<a:r><a:rPr>{font}</a:rPr><a:t>x</a:t></a:r>")
        })
        .collect();
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"t{id}\"/><p:cNvSpPr txBox=\"1\"/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:p>{runs}</a:p></p:txBody></p:sp>"
    )
}

fn table(id: u32, faces: &[&str]) -> String {
    let cells: String = faces
        .iter()
        .map(|face| {
            format!(
                "<a:tc><a:txBody><a:bodyPr/><a:p><a:r><a:rPr><a:latin typeface=\"{face}\"/></a:rPr><a:t>c</a:t></a:r></a:p></a:txBody></a:tc>"
            )
        })
        .collect();
    format!(
        "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"{id}\" name=\"tbl\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/table\"><a:tbl><a:tblGrid/><a:tr h=\"1\">{cells}</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
    )
}

fn picture(id: u32, rid: &str) -> String {
    format!(
        "<p:pic><p:nvPicPr><p:cNvPr id=\"{id}\" name=\"p{id}\"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed=\"{rid}\"/></p:blipFill><p:spPr/></p:pic>"
    )
}

fn frame_fonts(frame: &Option<TextFrameModel>, into: &mut BTreeSet<String>) {
    for paragraph in frame.iter().flat_map(|f| &f.paragraphs) {
        for run in &paragraph.runs {
            if let Some(face) = run.font_name.as_deref().filter(|f| !f.is_empty()) {
                into.insert(face.to_owned());
            }
        }
    }
}

fn fold_shapes(
    shapes: &[ShapeModel],
    kinds: &mut BTreeMap<&'static str, i64>,
    fonts: &mut BTreeSet<String>,
) {
    for shape in shapes {
        *kinds.entry(shape.kind).or_insert(0) += 1;
        frame_fonts(&shape.text_frame, fonts);
        for cell in shape
            .table
            .iter()
            .flat_map(|t| &t.rows)
            .flat_map(|r| &r.cells)
        {
            frame_fonts(&cell.text_frame, fonts);
        }
        fold_shapes(&shape.shapes, kinds, fonts);
    }
}

/// The summary of a full parse, the way the plan defines it.
fn fold(deck: &DeckModel) -> InventoryModel {
    let mut kinds = BTreeMap::new();
    let mut fonts = BTreeSet::new();
    let mut layouts = BTreeSet::new();
    let mut notes = 0;
    for slide in &deck.slides {
        fold_shapes(&slide.shapes, &mut kinds, &mut fonts);
        if let (Some(p), Some(n)) = (&slide.layout_partname, &slide.layout_name) {
            layouts.insert((p.clone(), n.clone()));
        }
        notes += i64::from(slide.notes.is_some());
    }
    let mut links = BTreeSet::new();
    let parts = deck.parts.iter().map(|p| &p.relationships);
    for rel in parts.chain([&deck.relationships]).flatten() {
        if rel.is_external {
            links.insert(rel.target.clone());
        }
    }
    InventoryModel {
        slide_count: deck.slides.len() as i64,
        slide_width: deck.slide_width,
        slide_height: deck.slide_height,
        layouts_used: layouts.into_iter().collect(),
        fonts_used: fonts.into_iter().collect(),
        shape_counts: kinds.into_iter().collect(),
        media: Vec::new(),
        external_links: links.into_iter().collect(),
        has_notes_count: notes,
    }
}

fn inventory_of(bytes: &[u8], workers: usize) -> Result<InventoryModel, FastError> {
    LeanIndex::new(ZipArchive::new(bytes).unwrap())?.inventory(workers)
}

fn inventory(b: &Builder) -> InventoryModel {
    let bytes = b.bytes();
    let one = inventory_of(&bytes, 1).unwrap();
    assert_eq!(inventory_of(&bytes, 4).unwrap(), one, "1 and 4 workers");
    one
}

fn notes_part() -> String {
    format!(
        "<p:notes {}><p:cSld><p:spTree/></p:cSld></p:notes>",
        super::tests::NS
    )
}

fn rich_deck() -> Builder {
    let group = format!(
        "{GROUP_OPEN}{}{}{GROUP_CLOSE}",
        textbox(6, &["Courier", "Arial"]),
        table(7, &["Wingdings"])
    );
    builder()
        .slide(
            slide(&format!(
                "{}{group}{}",
                textbox(2, &["Calibri", "", "Calibri"]),
                picture(3, "rIdP")
            ))
            .rel("rIdP", "image", "../media/image1.png")
            .rel("rIdN", "notesSlide", "../notesSlides/notesSlide1.xml")
            .external("rIdX", "hyperlink", "https://example.test/b")
            .external("rIdY", "hyperlink", "https://example.test/a"),
        )
        .slide(slide(&textbox(2, &["Georgia"])).external(
            "rIdX",
            "hyperlink",
            "https://example.test/a",
        ))
        .part("ppt/media/image1.png", "image/png", "not a real png")
        .part(
            "ppt/notesSlides/notesSlide1.xml",
            ct::PML_NOTES_SLIDE,
            &notes_part(),
        )
}

#[test]
fn the_summary_is_the_fold_of_a_full_parse() {
    let b = rich_deck();
    let deck = b.parse();
    let mut expected = fold(&deck);
    let got = inventory(&b);
    expected.media = got.media.clone();
    assert_eq!(got, expected);
    assert_eq!(got.slide_count, 2);
    assert_eq!(got.has_notes_count, 1);
    assert_eq!(
        got.fonts_used,
        ["Arial", "Calibri", "Courier", "Georgia", "Wingdings"]
    );
    assert_eq!(
        got.external_links,
        ["https://example.test/a", "https://example.test/b"]
    );
    let kinds: BTreeMap<_, _> = got.shape_counts.iter().copied().collect();
    assert_eq!(kinds["TEXT_BOX"], 3);
    assert_eq!(kinds["GROUP"], 1);
    assert_eq!(kinds["TABLE"], 1);
    assert_eq!(kinds["PICTURE"], 1);
    assert_eq!(
        got.layouts_used,
        [(
            "/ppt/slideLayouts/slideLayout1.xml".to_owned(),
            "Blank".to_owned()
        )]
    );
}

#[test]
fn many_slides_give_the_same_summary_on_every_worker_count() {
    let mut b = builder();
    for n in 0..40u32 {
        b = b.slide(slide(&textbox(2, &[&format!("Face{}", n % 7)])));
    }
    let got = inventory(&b);
    assert_eq!(got.slide_count, 40);
    assert_eq!(got.fonts_used.len(), 7);
}

#[test]
fn media_is_decided_by_content_type_or_relationship_and_listed_once() {
    let b = builder()
        .slide(
            slide("")
                .rel("rIdI", "image", "../media/image1.png")
                .rel("rIdV", "video", "../media/movie1.mp4")
                .rel(
                    "rIdM",
                    "http://schemas.microsoft.com/office/2007/relationships/media",
                    "../media/movie1.mp4",
                )
                .rel("rIdO", "oleObject", "../embeddings/obj.bin")
                .rel("rIdW", "package", "../embeddings/book.xlsx"),
        )
        .slide(slide("").rel("rIdI", "image", "../media/image1.png"))
        .part("ppt/media/image1.png", "image/PNG", "png")
        .part("ppt/media/movie1.mp4", "video/mp4", "mp4")
        .part(
            "ppt/movies/poster.bin",
            "application/octet-stream",
            "by relationship",
        )
        .part(
            "ppt/embeddings/obj.bin",
            "application/vnd.openxmlformats-officedocument.oleObject",
            "ole",
        )
        .part(
            "ppt/embeddings/book.xlsx",
            "application/vnd.ms-excel",
            "xlsx",
        )
        .part("ppt/tags/orphan.png", "image/png", "orphan");
    let mut b = b;
    b.package_rels = "<Relationship Id=\"rId9\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/image\" Target=\"ppt/movies/poster.bin\"/>".to_owned();
    let got = inventory(&b);
    let names: Vec<&str> = got.media.iter().map(|m| m.partname.as_str()).collect();
    assert_eq!(
        names,
        [
            "/ppt/media/image1.png",
            "/ppt/media/movie1.mp4",
            "/ppt/movies/poster.bin"
        ]
    );
    assert!(got.media.iter().all(|m| m.output_name.is_none()));
    assert_eq!(got.media[0].content_type.as_deref(), Some("image/PNG"));
}

#[test]
fn thumbnails_external_targets_and_orphans_are_not_media() {
    let mut b = builder()
        .slide(slide("").external("rIdE", "image", "https://example.test/x.png"))
        .part("docProps/thumbnail.jpeg", "image/jpeg", "jpeg")
        .part("ppt/media/orphan.png", "image/png", "orphan");
    b.package_rels = "<Relationship Id=\"rId9\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail\" Target=\"docProps/thumbnail.jpeg\"/>".to_owned();
    let got = inventory(&b);
    assert_eq!(got.media, []);
    assert_eq!(got.external_links, ["https://example.test/x.png"]);
}

#[test]
fn sizes_come_from_the_directory_and_the_payload_is_never_read() {
    let b = builder()
        .slide(slide("").rel("rIdV", "video", "../media/movie1.mp4"))
        .part("ppt/media/movie1.mp4", "video/mp4", &"frames ".repeat(500));
    let mut bytes = b.bytes();
    let clean = inventory_of(&bytes, 1).unwrap();
    let movie = &clean.media[0];
    assert_eq!(movie.stored_size, 3500);
    assert!(movie.compressed_size < 3500 && movie.compressed_size > 0);

    let name = b"ppt/media/movie1.mp4";
    let header = bytes
        .windows(4 + 26 + name.len())
        .position(|w| &w[..4] == b"PK\x03\x04" && &w[30..] == name)
        .expect("local header");
    let data = header + 30 + name.len();
    for byte in &mut bytes[data..data + 8] {
        *byte ^= 0xff;
    }
    assert_eq!(inventory_of(&bytes, 1).unwrap(), clean);
}

#[test]
fn a_selected_member_named_twice_is_an_error() {
    let b = builder()
        .slide(slide("").rel("rIdI", "image", "../media/image1.png"))
        .part("ppt/media/image1.png", "image/png", "a");
    let mut writer = ZipWriter::new(Vec::new());
    let members = [
        ("ppt/media/image1.png", b"one".as_slice()),
        ("ppt/media/image1.png", b"two".as_slice()),
    ];
    let single = b.bytes();
    let zip = ZipArchive::new(&single).unwrap();
    for (i, name) in zip.names().enumerate() {
        if name != "ppt/media/image1.png" {
            writer
                .add(&Deflated::new(name, &zip.read(i).unwrap()))
                .unwrap();
        }
    }
    for (name, data) in members {
        writer.add(&Deflated::new(name, data)).unwrap();
    }
    let bytes = writer.finish().unwrap();
    let err = inventory_of(&bytes, 1).unwrap_err();
    assert!(matches!(err, FastError::Core(_)), "{err:?}");
}

#[test]
fn groups_nested_past_the_limit_are_a_budget_error() {
    let depth = super::budget::MAX_GROUP_DEPTH + 1;
    let shapes = format!("{}{}", GROUP_OPEN.repeat(depth), GROUP_CLOSE.repeat(depth));
    let b = builder().slide(slide(&shapes));
    let err = inventory_of(&b.bytes(), 1).unwrap_err();
    assert!(matches!(err, FastError::Budget(_)), "{err:?}");
}

#[test]
fn a_dangling_slide_entry_is_not_counted() {
    let mut b = builder().slide(slide(""));
    b.extra_sld_ids = "<p:sldId id=\"300\" r:id=\"rIdGone\"/>".to_owned();
    assert_eq!(inventory(&b).slide_count, 1);
}

fn with_core(extra_rels: &str, core: Option<&str>) -> Vec<u8> {
    let mut b = builder().slide(slide(""));
    if let Some(body) = core {
        b = b.part("docProps/custom-name.xml", ct::OPC_CORE_PROPERTIES, body);
    }
    b.package_rels = extra_rels.to_owned();
    b.bytes()
}

const CORE_REL: &str = "<Relationship Id=\"rId7\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties\" Target=\"docProps/custom-name.xml\"/>";

const CORE_XML: &str = "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\" xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\"><dc:title>T</dc:title><cp:revision>4</cp:revision><dcterms:created xsi:type=\"dcterms:W3CDTF\">2020-01-02T03:04:05Z</dcterms:created></cp:coreProperties>";

fn properties(bytes: &[u8]) -> Result<super::model::CorePropsModel, FastError> {
    metadata(&ZipArchive::new(bytes).unwrap())
}

#[test]
fn metadata_follows_the_relationship_not_the_conventional_name() {
    let props = properties(&with_core(CORE_REL, Some(CORE_XML))).unwrap();
    assert_eq!(props.title, "T");
    assert_eq!(props.revision, super::model::PyInt::Small(4));
    assert!(props.created.is_some());
    let deck = LeanIndex::new(ZipArchive::new(&with_core(CORE_REL, Some(CORE_XML))).unwrap())
        .unwrap()
        .extract(false, 1)
        .unwrap();
    assert_eq!(deck.core_properties.as_ref(), Some(&props));
}

#[test]
fn a_package_without_core_properties_has_empty_ones() {
    let props = properties(&with_core("", None)).unwrap();
    assert_eq!(props.title, "");
    assert_eq!(props.revision, super::model::PyInt::Small(0));
    assert!(props.created.is_none() && props.modified.is_none() && props.last_printed.is_none());
}

#[test]
fn a_core_properties_relationship_that_cannot_be_followed_is_an_error() {
    let external = "<Relationship Id=\"rId7\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties\" Target=\"https://example.test/core.xml\" TargetMode=\"External\"/>";
    let twice = format!("{CORE_REL}{}", CORE_REL.replace("rId7", "rId8"));
    for rels in [external.to_owned(), CORE_REL.to_owned(), twice] {
        let body = (rels != CORE_REL).then_some(CORE_XML);
        assert!(properties(&with_core(&rels, body)).is_err(), "{rels}");
    }
}

#[test]
fn unrelated_corruption_does_not_stop_metadata() {
    let bytes = with_core(CORE_REL, Some(CORE_XML));
    let zip = ZipArchive::new(&bytes).unwrap();
    let mut writer = ZipWriter::new(Vec::new());
    for (i, name) in zip.names().enumerate() {
        let data = zip.read(i).unwrap();
        let data = if name.starts_with("ppt/") {
            b"<broken".to_vec()
        } else {
            data
        };
        writer.add(&Deflated::new(name, &data)).unwrap();
    }
    let broken = writer.finish().unwrap();
    assert_eq!(properties(&broken).unwrap().title, "T");
}

#[test]
fn metadata_needs_a_root_that_names_a_presentation() {
    let mut w = ZipWriter::new(Vec::new());
    w.add(&Deflated::new("a.txt", b"x")).unwrap();
    assert!(properties(&w.finish().unwrap()).is_err());

    let mut b = builder().slide(slide(""));
    b.package_rels = String::new();
    let bytes = b.bytes();
    let zip = ZipArchive::new(&bytes).unwrap();
    let mut w = ZipWriter::new(Vec::new());
    for (i, name) in zip.names().enumerate() {
        if name != "_rels/.rels" {
            w.add(&Deflated::new(name, &zip.read(i).unwrap())).unwrap();
        }
    }
    assert!(properties(&w.finish().unwrap()).is_err());
}

fn with_thumbnails(names: &[&str]) -> Vec<u8> {
    let single = builder().slide(slide("")).bytes();
    let zip = ZipArchive::new(&single).unwrap();
    let mut w = ZipWriter::new(Vec::new());
    for (i, name) in zip.names().enumerate() {
        w.add(&Deflated::new(name, &zip.read(i).unwrap())).unwrap();
    }
    for name in names {
        w.add(&Deflated::new(name, name.as_bytes())).unwrap();
    }
    w.finish().unwrap()
}

#[test]
fn the_thumbnail_is_the_one_member_of_its_directory() {
    let read = |names: &[&str]| thumbnail(&ZipArchive::new(&with_thumbnails(names)).unwrap());
    assert_eq!(read(&[]).unwrap(), None);
    assert_eq!(
        read(&["docProps/thumbnail.jpeg"]).unwrap().as_deref(),
        Some(b"docProps/thumbnail.jpeg".as_slice())
    );
    for name in [
        "docProps/thumbnail.",
        "docProps/Thumbnail.jpeg",
        "docProps/thumbnail",
        "docProps/sub/thumbnail.png",
        "ppt/docProps/thumbnail.png",
    ] {
        assert_eq!(read(&[name]).unwrap(), None, "{name}");
    }
    assert!(read(&["docProps/thumbnail.jpeg", "docProps/thumbnail.png"]).is_err());
    assert!(read(&["docProps/thumbnail.jpeg", "docProps/thumbnail.jpeg"]).is_err());
}

#[test]
fn a_thumbnail_is_known_by_its_relationship_and_by_its_name() {
    let mut b = builder()
        .slide(slide("").rel("rIdI", "image", "../../docProps/thumbnail.png"))
        .part("docProps/preview.jpeg", "image/jpeg", "preview")
        .part("docProps/thumbnail.png", "image/png", "by name");
    b.package_rels = "<Relationship Id=\"rId9\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail\" Target=\"docProps/preview.jpeg\"/>".to_owned();
    assert_eq!(inventory(&b).media, []);
}
