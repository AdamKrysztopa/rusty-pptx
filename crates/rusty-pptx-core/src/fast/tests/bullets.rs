//! `Paragraph.bullet`: one test per style source, each source with a marker of its own.

use super::super::lean::read_with;
use super::super::model::{DeckModel, ShapeModel, TextFrameModel};
use super::super::{FastError, extract};
use super::{Builder, builder, slide};

fn char_of(letter: &str) -> String {
    format!("<a:buChar char=\"{letter}\"/>")
}

fn paragraph(level: i64, bullet: &str) -> String {
    format!("<a:p><a:pPr lvl=\"{level}\">{bullet}</a:pPr></a:p>")
}

/// A `p:sp` with `ph` attributes (none for a plain shape), list style and paragraphs.
fn shape(ph: Option<&str>, list_style: &str, paragraphs: &str) -> String {
    let ph = ph.map_or_else(String::new, |attrs| format!("<p:ph {attrs}/>"));
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"s\"/><p:cNvSpPr/><p:nvPr>{ph}</p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle>{list_style}</a:lstStyle>{paragraphs}</p:txBody></p:sp>"
    )
}

fn read(builder: &Builder) -> DeckModel {
    extract(&builder.package(), false).unwrap()
}

fn marks(frame: &TextFrameModel) -> Vec<Option<String>> {
    frame
        .paragraphs
        .iter()
        .map(|p| {
            p.bullet.as_ref().map(|b| match b.kind {
                "char" => b.char.clone().unwrap_or_default(),
                "autonum" => format!("autonum:{:?}:{:?}", b.scheme, b.start_at),
                kind => kind.to_owned(),
            })
        })
        .collect()
}

fn frame_of(shape: &ShapeModel) -> &TextFrameModel {
    shape.text_frame.as_ref().unwrap()
}

fn some(marks: &[&str]) -> Vec<Option<String>> {
    marks
        .iter()
        .map(|m| (!m.is_empty()).then(|| (*m).to_owned()))
        .collect()
}

fn codes(deck: &DeckModel) -> Vec<&str> {
    deck.diagnostics.iter().map(|d| d.code).collect()
}

#[test]
fn the_paragraphs_own_choice_wins_and_the_list_style_comes_next() {
    let style = format!(
        "<a:lvl1pPr>{}</a:lvl1pPr><a:lvl2pPr><a:buNone/></a:lvl2pPr><a:defPPr>{}</a:defPPr>",
        char_of("S"),
        char_of("X")
    );
    let paragraphs = [
        paragraph(0, &char_of("P")),
        paragraph(0, "<a:buNone/>"),
        paragraph(0, ""),
        paragraph(1, ""),
        paragraph(2, ""),
        paragraph(1, "<a:buAutoNum type=\"arabicPeriod\" startAt=\"4\"/>"),
        paragraph(1, "<a:buBlip/>"),
        "<a:p/>".to_owned(),
    ]
    .concat();
    let deck = read(&builder().slide(slide(&shape(None, &style, &paragraphs))));
    assert_eq!(
        marks(frame_of(&deck.slides[0].shapes[0])),
        some(&[
            "P",
            "",
            "S",
            "",
            "",
            "autonum:Some(\"arabicPeriod\"):Some(4)",
            "blip",
            "S"
        ])
    );
    assert_eq!(codes(&deck), Vec::<&str>::new());
}

#[test]
fn the_first_of_two_declarations_wins_and_a_level_outside_the_nine_is_clamped() {
    let style = format!(
        "<a:lvl1pPr>{}</a:lvl1pPr><a:lvl9pPr>{}</a:lvl9pPr>",
        char_of("first"),
        char_of("last")
    );
    let paragraphs = [
        paragraph(0, &format!("{}<a:buNone/>", char_of("P"))),
        paragraph(0, &format!("<a:buNone/>{}", char_of("P"))),
        paragraph(9, ""),
        paragraph(-1, ""),
    ]
    .concat();
    let deck = read(&builder().slide(slide(&shape(None, &style, &paragraphs))));
    let frame = frame_of(&deck.slides[0].shapes[0]);
    assert_eq!(marks(frame), some(&["P", "", "last", "first"]));
    assert_eq!(
        frame.paragraphs.iter().map(|p| p.level).collect::<Vec<_>>(),
        [0, 0, 9, -1]
    );
    assert_eq!(
        codes(&deck),
        [
            "bullet-conflict",
            "bullet-conflict",
            "bad-level",
            "bad-level"
        ]
    );
}

fn level(n: usize, bullet: &str) -> String {
    format!("<a:lvl{n}pPr>{bullet}</a:lvl{n}pPr>", n = n + 1)
}

/// A layout with one body placeholder at index 1 and a date placeholder at 10, over a master
/// with its own list styles and text styles.
fn inheriting() -> Builder {
    let every = |letter: &str| -> String {
        (0..9)
            .map(|n| level(n, &char_of(&format!("{letter}{n}"))))
            .collect()
    };
    Builder {
        layout_shapes: [
            shape(
                Some("type=\"obj\" idx=\"1\""),
                &(level(1, &char_of("L")) + &level(2, "<a:buNone/>")),
                "<a:p/>",
            ),
            shape(Some("type=\"dt\" idx=\"10\""), "", "<a:p/>"),
        ]
        .concat(),
        master_shapes: [
            shape(
                Some("type=\"body\" idx=\"7\""),
                &(level(2, &char_of("M2")) + &level(3, &char_of("M"))),
                "<a:p/>",
            ),
            shape(
                Some("type=\"dt\" idx=\"2\""),
                &level(1, &char_of("MD")),
                "<a:p/>",
            ),
        ]
        .concat(),
        master_children: format!(
            "<p:txStyles><p:titleStyle>{}</p:titleStyle><p:bodyStyle>{}</p:bodyStyle><p:otherStyle>{}</p:otherStyle></p:txStyles>",
            every("T"),
            every("B"),
            every("O")
        ),
        ..builder()
    }
}

fn ladder(levels: &[i64]) -> String {
    levels.iter().map(|&n| paragraph(n, "")).collect()
}

#[test]
fn a_placeholder_inherits_layout_master_and_text_style_in_that_order() {
    let shapes = [
        shape(Some("idx=\"1\""), "", &ladder(&[0, 1, 2, 3])),
        shape(Some("type=\"title\""), "", &ladder(&[0])),
        shape(Some("type=\"dt\" idx=\"10\""), "", &ladder(&[0, 1])),
        shape(Some("idx=\"42\""), "", &ladder(&[0, 3])),
        shape(Some("type=\"dt\" idx=\"43\""), "", &ladder(&[1])),
        shape(Some("type=\"ctrTitle\" idx=\"44\""), "", &ladder(&[0])),
        shape(Some("type=\"hdr\" idx=\"45\""), "", &ladder(&[0])),
        shape(Some("type=\"ftr\" idx=\"46\""), "", &ladder(&[0])),
        shape(Some("type=\"sldNum\" idx=\"47\""), "", &ladder(&[0])),
        shape(Some("type=\"subTitle\" idx=\"48\""), "", &ladder(&[0])),
    ]
    .concat();
    let b = inheriting().slide(slide(&shapes));
    let deck = read(&b);
    let found: Vec<_> = deck.slides[0]
        .shapes
        .iter()
        .map(|s| marks(frame_of(s)))
        .collect();
    assert_eq!(
        found,
        [
            some(&["B0", "L", "", "M"]),
            some(&["T0"]),
            some(&["O0", "MD"]),
            some(&["B0", "B3"]),
            some(&["O1"]),
            some(&["T0"]),
            some(&["O0"]),
            some(&["O0"]),
            some(&["O0"]),
            some(&["B0"]),
        ]
    );
    assert_eq!(codes(&deck), Vec::<&str>::new());
    assert_eq!(read_with(&b.bytes(), false, 4).unwrap(), deck);
}

#[test]
fn another_shape_takes_the_presentation_default_and_a_placeholder_does_not() {
    let mut b = inheriting();
    b.presentation_children.push_str(&format!(
        "<p:defaultTextStyle>{}{}</p:defaultTextStyle>",
        level(0, &char_of("D0")),
        level(4, &char_of("D4"))
    ));
    let grouped = format!(
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"9\" name=\"g\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}</p:grpSp>",
        shape(None, "", &ladder(&[0]))
    );
    let shapes = [
        shape(None, "", &ladder(&[0, 4, 5])),
        shape(Some("idx=\"42\""), "", &ladder(&[4])),
        grouped,
    ]
    .concat();
    let b = b.slide(slide(&shapes)).slide(slide(&shapes));
    let deck = read(&b);
    for slide in &deck.slides {
        assert_eq!(marks(frame_of(&slide.shapes[0])), some(&["D0", "D4", ""]));
        assert_eq!(marks(frame_of(&slide.shapes[1])), some(&["B4"]));
        assert_eq!(marks(frame_of(&slide.shapes[2].shapes[0])), some(&["D0"]));
    }
    assert_eq!(read_with(&b.bytes(), false, 1).unwrap(), deck);
    assert_eq!(read_with(&b.bytes(), false, 4).unwrap(), deck);
}

/// A strict parse of one text box keeps the fault as a diagnostic.
fn strict_records(list_style: &str, paragraph: &str, code: &str) {
    let b = builder().slide(slide(&shape(None, list_style, paragraph)));
    let strict = read_with(&b.bytes(), true, 1).unwrap();
    assert_eq!(codes(&strict), [code]);
    assert_eq!(strict, read(&b));
}

#[test]
fn strict_records_a_level_outside_the_nine() {
    strict_records("", "<a:p><a:pPr lvl=\"9\"/></a:p>", "bad-level");
}

#[test]
fn strict_records_two_declarations_of_a_paragraph() {
    let p = "<a:p><a:pPr><a:buNone/><a:buBlip/></a:pPr></a:p>";
    strict_records("", p, "bullet-conflict");
}

#[test]
fn strict_records_two_declarations_of_a_level_no_paragraph_uses() {
    let style = "<a:lvl5pPr><a:buNone/><a:buBlip/></a:lvl5pPr>";
    strict_records(style, "<a:p/>", "bullet-conflict");
}

#[test]
fn strict_records_a_number_start_that_is_not_one() {
    let p = "<a:p><a:pPr><a:buAutoNum type=\"arabicPeriod\" startAt=\"y\"/></a:pPr></a:p>";
    strict_records("", p, "bad-int");
}

#[test]
fn a_level_too_large_for_the_public_number_still_takes_the_ninth_style() {
    let style = format!(
        "<a:lvl1pPr>{}</a:lvl1pPr><a:lvl9pPr>{}</a:lvl9pPr>",
        char_of("first"),
        char_of("last")
    );
    let paragraphs: String = [
        "9223372036854775808",
        "-9223372036854775809",
        "999999999999999999999999999999999999999999",
    ]
    .iter()
    .map(|lvl| format!("<a:p><a:pPr lvl=\"{lvl}\"/></a:p>"))
    .collect();
    let deck = read(&builder().slide(slide(&shape(None, &style, &paragraphs))));
    let frame = frame_of(&deck.slides[0].shapes[0]);
    assert_eq!(marks(frame), some(&["last", "first", "last"]));
    assert!(frame.paragraphs.iter().all(|p| p.level == 0));
    assert_eq!(codes(&deck), ["bad-int"; 3]);
}

fn picture_placeholder(ph: &str) -> String {
    format!(
        "<p:pic><p:nvPicPr><p:cNvPr id=\"5\" name=\"p\"/><p:cNvPicPr/><p:nvPr><p:ph {ph}/></p:nvPr></p:nvPicPr><p:blipFill/><p:spPr/></p:pic>"
    )
}

#[test]
fn any_matched_layout_placeholder_leads_to_the_master_one_and_names_the_text_style() {
    let mut b = inheriting();
    b.layout_shapes = [
        shape(Some("type=\"ctrTitle\" idx=\"5\""), "", "<a:p/>"),
        picture_placeholder("type=\"pic\" idx=\"6\""),
    ]
    .concat();
    b.master_shapes = shape(
        Some("type=\"body\" idx=\"1\""),
        &level(0, &char_of("M")),
        "<a:p/>",
    );
    let shapes = [
        shape(Some("type=\"obj\" idx=\"5\""), "", &ladder(&[0])),
        shape(Some("idx=\"6\""), "", &ladder(&[0, 1])),
    ]
    .concat();
    let deck = read(&b.slide(slide(&shapes)));
    assert_eq!(marks(frame_of(&deck.slides[0].shapes[0])), some(&["T0"]));
    assert_eq!(
        marks(frame_of(&deck.slides[0].shapes[1])),
        some(&["M", "B1"])
    );
}

/// The shape with geometry of its own, so nothing but its bullets could need the master.
fn placed(shape: &str) -> String {
    shape.replace(
        "<p:spPr/>",
        "<p:spPr><a:xfrm><a:off x=\"1\" y=\"1\"/><a:ext cx=\"1\" cy=\"1\"/></a:xfrm></p:spPr>",
    )
}

fn broken_master() -> Builder {
    let mut b = inheriting();
    b.master_shapes = "<p:sp>".to_owned();
    b
}

#[test]
fn a_master_that_no_paragraph_needs_is_not_read_for_bullets() {
    let local = placed(&shape(
        Some("idx=\"1\""),
        &level(1, &char_of("S")),
        &[paragraph(0, &char_of("P")), paragraph(1, "")].concat(),
    ));
    let b = broken_master().slide(slide(&local));
    let deck = read_with(&b.bytes(), true, 1).unwrap();
    assert_eq!(
        marks(frame_of(&deck.slides[0].shapes[0])),
        some(&["P", "S"])
    );
    assert_eq!(codes(&deck), Vec::<&str>::new());
}

#[test]
fn a_master_that_cannot_be_read_is_unavailable_to_bullets_and_noted_once_a_slide() {
    let needing = placed(&shape(Some("idx=\"1\""), "", &ladder(&[0, 1])));
    let b = broken_master()
        .slide(slide(&(needing.clone() + &needing)))
        .slide(slide(&needing));
    for strict in [false, true] {
        let deck = read_with(&b.bytes(), strict, 1).unwrap();
        assert_eq!(marks(frame_of(&deck.slides[0].shapes[0])), some(&["", "L"]));
        assert_eq!(codes(&deck), ["style-unreadable", "style-unreadable"]);
        assert_eq!(deck.diagnostics[1].slide_index, Some(1));
    }
}

#[test]
fn geometry_that_needs_an_unreadable_master_is_still_the_error() {
    let b = broken_master().slide(slide(&shape(Some("idx=\"1\""), "", "<a:p/>")));
    assert!(read_with(&b.bytes(), false, 1).is_err());
}

#[test]
fn the_first_placeholder_with_an_index_or_a_type_is_the_one_taken_after() {
    let entry =
        |ph: &str, n: usize, mark: &str| shape(Some(ph), &level(n, &char_of(mark)), "<a:p/>");
    let mut b = builder();
    b.layout_shapes =
        entry("type=\"obj\" idx=\"1\"", 0, "first") + &entry("type=\"obj\" idx=\"1\"", 0, "second");
    b.master_shapes =
        entry("type=\"body\" idx=\"1\"", 1, "m1") + &entry("type=\"body\" idx=\"2\"", 1, "m2");
    let deck = read(&b.slide(slide(&shape(Some("idx=\"1\""), "", &ladder(&[0, 1])))));
    assert_eq!(
        marks(frame_of(&deck.slides[0].shapes[0])),
        some(&["first", "m1"])
    );
}

#[test]
fn a_long_marker_is_one_value_and_both_json_writers_stop_at_their_limit() {
    let marker = "x".repeat(50_000);
    let style = level(0, &char_of(&marker));
    let deck = read(&builder().slide(slide(&shape(None, &style, &"<a:p/>".repeat(121)))));
    let paragraphs = &frame_of(&deck.slides[0].shapes[0]).paragraphs;
    let first = paragraphs[0].bullet.as_ref().unwrap();
    for p in paragraphs {
        assert!(std::sync::Arc::ptr_eq(first, p.bullet.as_ref().unwrap()));
    }

    let mut whole = Vec::new();
    deck.write_json(&mut whole).unwrap();
    let mut mirror = Vec::new();
    deck.write_mirror_json(&mut mirror).unwrap();
    assert!(whole.len() > 121 * 50_000 && mirror.len() > 121 * 50_000);

    for limit in [0, 1_000, 1 << 20, whole.len() - 1] {
        let mut out = b"kept".to_vec();
        let refused = deck.write_json_within(&mut out, None, limit);
        assert!(matches!(refused, Err(FastError::Budget(_))), "{limit}");
        assert_eq!(out, b"kept");
    }
    for limit in [0, 1 << 20, mirror.len() - 1] {
        let mut out = b"kept".to_vec();
        let refused = deck.write_mirror_json_within(&mut out, limit);
        assert!(matches!(refused, Err(FastError::Budget(_))), "{limit}");
        assert_eq!(out, b"kept");
    }
    let mut exact = Vec::new();
    deck.write_json_within(&mut exact, None, whole.len())
        .unwrap();
    assert_eq!(exact, whole);
    exact.clear();
    deck.write_mirror_json_within(&mut exact, mirror.len())
        .unwrap();
    assert_eq!(exact, mirror);
}

/// What the writers may hold while they refuse: never more than the limit, whatever the
/// indentation or the escaping would have added.
#[test]
fn a_refused_json_never_grows_past_its_limit() {
    let escaping = "&quot;\\&#10;&#9;".repeat(2_000);
    let style = level(0, &char_of(&escaping));
    let deck = read(&builder().slide(slide(&shape(None, &style, &"<a:p/>".repeat(400)))));
    type Writer = fn(&DeckModel, &mut Vec<u8>, usize) -> Result<(), FastError>;
    let writers: [Writer; 3] = [
        |d, out, n| d.write_json_within(out, Some(32), n),
        |d, out, n| d.write_json_within(out, None, n),
        |d, out, n| d.write_mirror_json_within(out, n),
    ];
    for (which, write) in writers.into_iter().enumerate() {
        for limit in [64, 4 << 10, 64 << 10, 1 << 20] {
            let mut out = Vec::new();
            let refused = write(&deck, &mut out, limit);
            assert!(
                matches!(refused, Err(FastError::Budget(_))),
                "{which} {limit}"
            );
            let held = out.capacity();
            assert!(held <= limit, "writer {which}, limit {limit}: held {held}");
        }
    }
}
