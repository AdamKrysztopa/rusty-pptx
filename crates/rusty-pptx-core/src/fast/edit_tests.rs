//! `replace_text` and `set_core_properties` over decks built from literal XML.

use std::convert::Infallible;

use super::edit::{EditError, Literal, Matcher, Plan, Request, Scope, plan_replace, write_plan};
use super::edit_props::{Prop, plan_props};
use super::extract;
use super::model::DeckModel;
use super::tests::{builder, slide};
use crate::coreprops::{Stamp, Text};
use crate::opc::Package;
use crate::opc::constants::{ct, rt};
use crate::opc::zipio::ZipArchive;

const NOTES_REL: &str = "notesSlide";

fn run_xml(text: &str, props: &str) -> String {
    format!("<a:r><a:rPr {props}/><a:t>{text}</a:t></a:r>")
}

fn sp(id: u32, paragraphs: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"S{id}\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>"
    )
}

fn para(inner: &str) -> String {
    format!("<a:p>{inner}</a:p>")
}

fn plain(text: &str) -> String {
    para(&run_xml(text, ""))
}

fn replace(
    bytes: &[u8],
    pairs: &[(&str, &str)],
    match_case: bool,
    scope: Scope,
) -> Result<(Plan, Vec<u8>), EditError<Infallible>> {
    let keys: Vec<String> = pairs.iter().map(|p| p.0.to_owned()).collect();
    let values: Vec<String> = pairs.iter().map(|p| p.1.to_owned()).collect();
    let archive = ZipArchive::new(bytes).unwrap();
    let mut matcher = Literal::new(&keys, match_case);
    let request = Request {
        scope,
        replacements: &values,
    };
    let plan = plan_replace(&archive, &request, &mut matcher)?;
    let out = write_plan(&archive, &plan, Vec::new()).unwrap();
    Ok((plan, out))
}

fn all(bytes: &[u8], pairs: &[(&str, &str)]) -> (Plan, DeckModel) {
    let (plan, out) = replace(bytes, pairs, true, Scope::All).unwrap();
    (plan, extract(&Package::open(&out).unwrap(), false).unwrap())
}

fn runs(deck: &DeckModel, slide: usize, shape: usize, paragraph: usize) -> Vec<String> {
    let frame = deck.slides[slide].shapes[shape]
        .text_frame
        .as_ref()
        .unwrap();
    frame.paragraphs[paragraph]
        .runs
        .iter()
        .map(|r| r.text.clone())
        .collect()
}

#[test]
fn a_match_inside_one_run_keeps_the_run_and_reports_its_paragraph() {
    let xml = sp(2, &(plain("keep") + &plain("hello world")));
    let bytes = builder().slide(slide(&xml)).bytes();
    let (plan, deck) = all(&bytes, &[("world", "there")]);
    assert_eq!(runs(&deck, 0, 0, 1), ["hello there"]);
    assert_eq!(plan.report.replacements, 1);
    assert_eq!(plan.report.per_slide_counts, [1]);
    let a = &plan.report.addresses;
    assert_eq!(a.len(), 1);
    assert_eq!(
        (
            a[0].slide_index,
            a[0].slide_id,
            a[0].partname.as_str(),
            a[0].path.as_slice()
        ),
        (0, 256, "/ppt/slides/slide1.xml", [0, 1].as_slice())
    );
    assert_eq!(plan.replaced.len(), 1);
}

#[test]
fn a_match_across_runs_takes_the_first_runs_formatting_and_keeps_the_rest() {
    let xml = sp(
        2,
        &para(&(run_xml("ab", "b=\"1\"") + &run_xml("cd", "i=\"1\""))),
    );
    let bytes = builder().slide(slide(&xml)).bytes();
    let (plan, deck) = all(&bytes, &[("bc", "X")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["aX", "d"]);
    let frame = deck.slides[0].shapes[0].text_frame.as_ref().unwrap();
    let runs = &frame.paragraphs[0].runs;
    assert_eq!((runs[0].bold, runs[0].italic), (Some(true), None));
    assert_eq!((runs[1].bold, runs[1].italic), (None, Some(true)));
    assert_eq!(plan.report.replacements, 1);
}

#[test]
fn a_run_emptied_by_a_match_stays() {
    let xml = sp(
        2,
        &para(&(run_xml("a", "") + &run_xml("b", "") + &run_xml("c", ""))),
    );
    let bytes = builder().slide(slide(&xml)).bytes();
    let (_, deck) = all(&bytes, &[("abc", "Z")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["Z", "", ""]);
}

#[test]
fn breaks_and_fields_end_a_matchable_segment() {
    let xml = sp(
        2,
        &para(
            &(run_xml("a", "")
                + "<a:br/>"
                + &run_xml("b", "")
                + "<a:fld id=\"{1}\" type=\"slidenum\"><a:t>b</a:t></a:fld>"
                + &run_xml("b", "")),
        ),
    );
    let bytes = builder().slide(slide(&xml)).bytes();
    let (plan, deck) = all(&bytes, &[("ab", "X"), ("b", "Y")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["a", "Y", "Y"]);
    assert_eq!(plan.report.replacements, 2);
}

#[test]
fn the_earliest_match_wins_then_the_first_key_and_inserted_text_is_not_searched() {
    let xml = sp(2, &plain("abcabc"));
    let bytes = builder().slide(slide(&xml)).bytes();
    let (_, deck) = all(&bytes, &[("bc", "1"), ("abc", "2"), ("a", "bc")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["22"]);
    let (_, deck) = all(&bytes, &[("a", "bc"), ("bc", "a")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["bcabca"]);
}

#[test]
fn an_empty_value_deletes_and_an_identity_replacement_is_not_an_edit() {
    let xml = sp(2, &(plain("a-b") + &plain("same")));
    let bytes = builder().slide(slide(&xml)).bytes();
    let (plan, deck) = all(&bytes, &[("-", ""), ("same", "same")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["ab"]);
    assert_eq!(plan.report.replacements, 1);
    assert_eq!(plan.report.addresses.len(), 1);
    let (plan, _) = all(&bytes, &[("same", "same")]);
    assert!(plan.replaced.is_empty());
    assert_eq!(plan.report.replacements, 0);
}

#[test]
fn matches_that_cancel_out_are_neither_counted_nor_addressed() {
    let xml = sp(2, &(plain("ab") + &plain("a")));
    let bytes = builder().slide(slide(&xml)).bytes();
    let (plan, deck) = all(&bytes, &[("a", "ab"), ("b", "")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["ab"]);
    assert_eq!(runs(&deck, 0, 0, 1), ["ab"]);
    assert_eq!(plan.report.replacements, 1);
    assert_eq!(plan.report.per_slide_counts, [1]);
    assert_eq!(plan.report.addresses.len(), 1);
    assert_eq!(plan.report.addresses[0].path, [0, 1]);
    let only = sp(2, &plain("ab"));
    let bytes = builder().slide(slide(&only)).bytes();
    let (plan, _) = all(&bytes, &[("a", "ab"), ("b", "")]);
    assert!(plan.replaced.is_empty());
    assert_eq!(plan.report.replacements, 0);
    assert!(plan.report.addresses.is_empty());
}

#[test]
fn control_characters_are_stored_escaped_and_xml_is_escaped() {
    let xml = sp(2, &plain("x"));
    let bytes = builder().slide(slide(&xml)).bytes();
    let (_, deck) = all(&bytes, &[("x", "<&>\u{b}")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["<&>_x000B_"]);
}

#[test]
fn a_carriage_return_is_escaped_in_every_changed_run_and_identity_is_judged_raw() {
    let xml = sp(2, &(plain("a&#13;b") + &plain("x&#13;y")));
    let bytes = builder().slide(slide(&xml)).bytes();
    let (plan, deck) = all(&bytes, &[("b", "c")]);
    assert_eq!(runs(&deck, 0, 0, 0), ["a_x000D_c"]);
    assert_eq!(runs(&deck, 0, 0, 1), ["x\ry"]);
    assert_eq!(plan.report.replacements, 1);
    let (plan, _) = all(&bytes, &[("\r", "\r")]);
    assert!(plan.replaced.is_empty());
    assert_eq!(plan.report.replacements, 0);
}

#[test]
fn case_folding_is_per_scalar_and_keeps_original_boundaries() {
    let xml = sp(2, &(plain("CAFÉ café") + &plain("STRASSE Straße")));
    let bytes = builder().slide(slide(&xml)).bytes();
    let (_, out) = replace(&bytes, &[("É", "e")], false, Scope::All).unwrap();
    let deck = extract(&Package::open(&out).unwrap(), false).unwrap();
    assert_eq!(runs(&deck, 0, 0, 0), ["CAFe cafe"]);
    let (_, out) = replace(&bytes, &[("ss", "_")], false, Scope::All).unwrap();
    let deck = extract(&Package::open(&out).unwrap(), false).unwrap();
    assert_eq!(runs(&deck, 0, 0, 1), ["STRA_E Straße"]);
}

#[test]
fn a_match_ending_inside_a_lowercase_expansion_is_rejected() {
    let xml = sp(2, &plain("\u{130}x i"));
    let bytes = builder().slide(slide(&xml)).bytes();
    let (plan, _) = replace(&bytes, &[("i", "_")], false, Scope::All).unwrap();
    assert_eq!(plan.report.replacements, 1);
}

#[test]
fn groups_and_table_cells_are_walked_in_order_and_spanned_cells_skipped() {
    let inner = sp(5, &plain("tok"));
    let group = format!(
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"4\" name=\"G\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{inner}</p:grpSp>"
    );
    let cell = |attrs: &str, text: &str| {
        format!(
            "<a:tc{attrs}><a:txBody><a:bodyPr/>{}</a:txBody></a:tc>",
            plain(text)
        )
    };
    let table = format!(
        "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"6\" name=\"T\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm/><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/table\"><a:tbl><a:tblGrid><a:gridCol w=\"1\"/><a:gridCol w=\"1\"/></a:tblGrid><a:tr h=\"1\">{}{}</a:tr><a:tr h=\"1\">{}{}</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>",
        cell(" gridSpan=\"2\"", "tok"),
        cell(" hMerge=\"1\"", "tok"),
        cell("", "tok"),
        cell("", "tok"),
    );
    let xml = sp(2, &plain("tok")) + &group + &table;
    let bytes = builder().slide(slide(&xml)).bytes();
    let (plan, _) = all(&bytes, &[("tok", "X")]);
    let paths: Vec<&[u32]> = plan
        .report
        .addresses
        .iter()
        .map(|a| a.path.as_slice())
        .collect();
    assert_eq!(
        paths,
        [
            [0, 0].as_slice(),
            [1, 0, 0].as_slice(),
            [2, 0, 0, 0].as_slice(),
            [2, 1, 0, 0].as_slice(),
            [2, 1, 1, 0].as_slice()
        ]
    );
}

fn with_notes(body: &str) -> Vec<u8> {
    let slide_xml = sp(2, &plain("tok"));
    let notes = format!(
        "<p:notes xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{body}</p:spTree></p:cSld></p:notes>"
    );
    builder()
        .slide(slide(&slide_xml).rel("rIdN", NOTES_REL, "../notesSlides/notesSlide1.xml"))
        .part(
            "ppt/notesSlides/notesSlide1.xml",
            ct::PML_NOTES_SLIDE,
            &notes,
        )
        .bytes()
}

fn notes_body(paragraphs: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"Notes\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"body\" idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>"
    )
}

#[test]
fn scope_picks_slides_notes_or_both_and_counts_notes_with_their_slide() {
    let bytes = with_notes(&notes_body(&plain("tok tok")));
    let go = |scope| replace(&bytes, &[("tok", "X")], true, scope).unwrap().0;
    let both = go(Scope::All);
    assert_eq!(both.report.replacements, 3);
    assert_eq!(both.report.per_slide_counts, [3]);
    let names: Vec<&str> = both
        .report
        .addresses
        .iter()
        .map(|a| a.partname.as_str())
        .collect();
    assert_eq!(
        names,
        ["/ppt/slides/slide1.xml", "/ppt/notesSlides/notesSlide1.xml"]
    );
    assert_eq!(both.report.addresses[1].path, [0, 0]);
    assert_eq!(go(Scope::Slides).report.replacements, 1);
    assert_eq!(go(Scope::Notes).report.replacements, 2);
    assert_eq!(go(Scope::Notes).replaced.len(), 1);
}

#[test]
fn a_notes_slide_without_a_body_placeholder_is_left_alone() {
    let bytes = with_notes("");
    let plan = replace(&bytes, &[("tok", "X")], true, Scope::Notes)
        .unwrap()
        .0;
    assert_eq!(plan.report.replacements, 0);
    assert!(plan.replaced.is_empty());
}

struct Zero;

impl Matcher for Zero {
    type Error = Infallible;

    fn keys(&self) -> usize {
        1
    }

    fn reset(&mut self) {}

    fn find(
        &mut self,
        _: usize,
        _: &str,
        from: usize,
    ) -> Result<Option<(usize, usize)>, Infallible> {
        Ok(Some((from, from)))
    }
}

#[test]
fn a_winning_zero_width_match_is_an_error() {
    let bytes = builder().slide(slide(&sp(2, &plain("abc")))).bytes();
    let archive = ZipArchive::new(&bytes).unwrap();
    let request = Request {
        scope: Scope::All,
        replacements: &["x".to_owned()],
    };
    let err = plan_replace(&archive, &request, &mut Zero).unwrap_err();
    assert!(matches!(err, EditError::ZeroWidth));
}

#[test]
fn unedited_members_are_copied_in_order_and_unchanged() {
    let bytes = with_notes(&notes_body(&plain("nothing")));
    let (plan, out) = replace(&bytes, &[("tok", "X")], true, Scope::All).unwrap();
    assert_eq!(plan.replaced.len(), 1);
    let before = ZipArchive::new(&bytes).unwrap();
    let after = ZipArchive::new(&out).unwrap();
    assert_eq!(
        before.names().collect::<Vec<_>>(),
        after.names().collect::<Vec<_>>()
    );
    let changed = plan.replaced[0].0;
    for index in 0..before.entries().len() {
        if index != changed {
            assert_eq!(before.read(index).unwrap(), after.read(index).unwrap());
        }
    }
    assert_ne!(before.read(changed).unwrap(), after.read(changed).unwrap());
}

#[test]
fn a_slide_listed_twice_is_refused() {
    let mut b = builder().slide(slide(""));
    b.extra_sld_ids = "<p:sldId id=\"300\" r:id=\"rId1\"/>".to_owned();
    let bytes = b.bytes();
    let archive = ZipArchive::new(&bytes).unwrap();
    let request = Request {
        scope: Scope::All,
        replacements: &["x".to_owned()],
    };
    let mut matcher = Literal::new(&["a".to_owned()], true);
    let err = plan_replace(&archive, &request, &mut matcher).unwrap_err();
    assert!(matches!(err, EditError::Fast(_)));
}

// ------------------------------------------------------------------------------ properties

const CORE: &str = "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\"><dc:title>Old</dc:title></cp:coreProperties>";

fn with_core() -> Vec<u8> {
    let mut b = builder().slide(slide(""));
    b.package_rels = format!(
        "<Relationship Id=\"rId2\" Type=\"{}\" Target=\"docProps/core.xml\"/>",
        rt::CORE_PROPERTIES
    );
    b.part("docProps/core.xml", ct::OPC_CORE_PROPERTIES, CORE)
        .bytes()
}

fn core_of(bytes: &[u8]) -> super::model::CorePropsModel {
    extract(&Package::open(bytes).unwrap(), false)
        .unwrap()
        .core_properties
        .unwrap()
}

fn apply(bytes: &[u8], props: &[Prop]) -> (Plan, Vec<u8>) {
    let archive = ZipArchive::new(bytes).unwrap();
    let plan = plan_props(&archive, props, "2030-01-02T03:04:05Z").unwrap();
    let out = write_plan(&archive, &plan, Vec::new()).unwrap();
    (plan, out)
}

#[test]
fn existing_core_properties_change_in_place_and_others_keep_their_values() {
    let bytes = with_core();
    let (plan, out) = apply(
        &bytes,
        &[
            Prop::Text(Text::Author, "Ann".to_owned()),
            Prop::Revision("7".to_owned()),
            Prop::Stamp(Stamp::Created, "2020-05-06T07:08:09Z".to_owned()),
        ],
    );
    assert_eq!(plan.replaced.len(), 1);
    assert!(plan.appended.is_empty());
    let core = core_of(&out);
    assert_eq!(core.title, "Old");
    assert_eq!(core.author, "Ann");
    assert_eq!(core.revision, crate::py::PyInt::Small(7));
    assert_eq!(core.created.unwrap().year, 2020);
}

#[test]
fn a_setter_that_changes_nothing_takes_the_copy_path() {
    let bytes = with_core();
    let (plan, out) = apply(&bytes, &[Prop::Text(Text::Title, "Old".to_owned())]);
    assert!(plan.replaced.is_empty() && plan.appended.is_empty());
    assert_eq!(
        ZipArchive::new(&bytes).unwrap().names().count(),
        ZipArchive::new(&out).unwrap().names().count()
    );
}

#[test]
fn a_package_without_core_properties_gets_the_default_part() {
    let bytes = builder().slide(slide("")).bytes();
    let (plan, out) = apply(&bytes, &[Prop::Text(Text::Author, "Ann".to_owned())]);
    assert_eq!(plan.replaced.len(), 2);
    assert_eq!(plan.appended.len(), 1);
    let core = core_of(&out);
    assert_eq!(core.title, "PowerPoint Presentation");
    assert_eq!(core.last_modified_by, "python-pptx");
    assert_eq!(core.revision, crate::py::PyInt::Small(1));
    assert_eq!(core.author, "Ann");
    assert_eq!(core.modified.unwrap().year, 2030);
    let names: Vec<String> = ZipArchive::new(&out)
        .unwrap()
        .names()
        .map(str::to_owned)
        .collect();
    assert_eq!(names.last().unwrap(), "docProps/core.xml");
}

#[test]
fn creation_is_refused_when_an_unreferenced_part_is_in_the_way() {
    let bytes = builder()
        .slide(slide(""))
        .part("docProps/core.xml", ct::OPC_CORE_PROPERTIES, CORE)
        .bytes();
    let archive = ZipArchive::new(&bytes).unwrap();
    assert!(plan_props(&archive, &[Prop::Text(Text::Title, "x".to_owned())], "now").is_err());
}

#[test]
fn utc_now_has_the_stored_shape() {
    let now = super::edit_props::utc_now();
    assert_eq!(now.len(), 20);
    assert!(now.ends_with('Z') && now.as_bytes()[10] == b'T');
}

fn with_core_rels(rels: &str) -> Vec<u8> {
    let mut b = builder().slide(slide(""));
    b.package_rels = rels.to_owned();
    b.bytes()
}

#[test]
fn a_dangling_external_or_duplicate_core_relationship_is_refused() {
    let core = rt::CORE_PROPERTIES;
    let rel = |id: &str, target: &str, mode: &str| {
        format!("<Relationship Id=\"{id}\" Type=\"{core}\" Target=\"{target}\"{mode}/>")
    };
    let cases = [
        rel("rId2", "docProps/gone.xml", ""),
        rel(
            "rId2",
            "http://example.com/core",
            " TargetMode=\"External\"",
        ),
        rel("rId2", "docProps/core.xml", "") + &rel("rId3", "docProps/core.xml", ""),
    ];
    for rels in cases {
        let bytes = with_core_rels(&rels);
        let archive = ZipArchive::new(&bytes).unwrap();
        let props = [Prop::Text(Text::Title, "x".to_owned())];
        assert!(plan_props(&archive, &props, "now").is_err(), "{rels}");
    }
}

#[test]
fn text_over_the_limit_is_refused_before_anything_is_planned() {
    let bytes = with_core();
    let archive = ZipArchive::new(&bytes).unwrap();
    let long = "x".repeat(256);
    assert!(plan_props(&archive, &[Prop::Text(Text::Title, long)], "now").is_err());
}

#[test]
fn a_created_part_takes_the_first_unused_relationship_id() {
    let bytes = with_core_rels(
        "<Relationship Id=\"rId2\" Type=\"http://example.com/t\" Target=\"x\" TargetMode=\"External\"/>",
    );
    let (_, out) = apply(&bytes, &[Prop::Text(Text::Title, "T".to_owned())]);
    let archive = ZipArchive::new(&out).unwrap();
    let rels = String::from_utf8(
        archive
            .read(archive.index_of("_rels/.rels").unwrap())
            .unwrap(),
    )
    .unwrap();
    assert!(
        rels.contains("Id=\"rId3\"") && rels.contains("docProps/core.xml"),
        "{rels}"
    );
    let types = String::from_utf8(
        archive
            .read(archive.index_of("[Content_Types].xml").unwrap())
            .unwrap(),
    )
    .unwrap();
    assert!(types.contains("/docProps/core.xml"), "{types}");
}

#[test]
fn only_the_first_body_placeholder_of_the_notes_is_edited() {
    let image = "<p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"Img\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"sldImg\"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>";
    let number = "<p:sp><p:nvSpPr><p:cNvPr id=\"4\" name=\"Num\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"sldNum\" idx=\"2\"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:p><a:r><a:t>tok</a:t></a:r></a:p></p:txBody></p:sp>";
    let second = notes_body(&plain("tok"));
    let bytes = with_notes(&format!(
        "{image}{}{number}{second}",
        notes_body(&plain("tok"))
    ));
    let plan = replace(&bytes, &[("tok", "X")], true, Scope::Notes)
        .unwrap()
        .0;
    assert_eq!(plan.report.replacements, 1);
    assert_eq!(plan.report.addresses[0].path, [1, 0]);
}
