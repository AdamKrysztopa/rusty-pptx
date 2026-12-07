//! Expected values come from python-pptx 1.0.2 probes (`CT_CoreProperties` run on CPython 3.13).

use super::*;
use crate::error::Error;
use crate::py::PyInt;
use crate::xml::Document;

fn moment(year: i32, month: u8, day: u8, hour: u8, minute: u8, second: u8) -> Moment {
    Moment {
        year,
        month,
        day,
        hour,
        minute,
        second,
    }
}

fn parsed(text: &str) -> std::result::Result<Moment, String> {
    parse_w3cdtf(text).map_err(|e| match e {
        Error::Value(m) | Error::Overflow(m) => m,
        other => panic!("{other:?}"),
    })
}

#[test]
fn parses_every_template_and_the_offsets() {
    let cases = [
        ("2003", moment(2003, 1, 1, 0, 0, 0)),
        ("2003-12", moment(2003, 12, 1, 0, 0, 0)),
        ("2003-12-31", moment(2003, 12, 31, 0, 0, 0)),
        ("2003-12-31T10:14:55Z", moment(2003, 12, 31, 10, 14, 55)),
        (
            "2003-12-31T10:14:55-08:00",
            moment(2003, 12, 31, 18, 14, 55),
        ),
        ("2003-12-31T10:14:55+05:30", moment(2003, 12, 31, 4, 44, 55)),
        ("2003-1-1T1:2:3", moment(2003, 1, 1, 1, 2, 3)),
        ("2003-12-31t10:14:55", moment(2003, 12, 31, 10, 14, 55)),
        ("2003-12-31T10:14:55.123Z", moment(2003, 12, 31, 10, 14, 55)),
        ("2003-12-31T10:14:55+5:30", moment(2003, 12, 31, 10, 14, 55)),
        (
            "2003-12-31T10:14:55 +05:30",
            moment(2003, 12, 31, 10, 14, 55),
        ),
        ("2003-12- 5", moment(2003, 12, 5, 0, 0, 0)),
        ("2003-12-31T10:14:5", moment(2003, 12, 31, 10, 14, 5)),
        (
            "2003-12-31T10:14:55+05:30:00",
            moment(2003, 12, 31, 10, 14, 55),
        ),
        ("2004-02-29", moment(2004, 2, 29, 0, 0, 0)),
        (
            "2003-12-31T10:14:55+\u{660}\u{665}:\u{663}\u{660}",
            moment(2003, 12, 31, 4, 44, 55),
        ),
    ];
    for (text, want) in cases {
        assert_eq!(parsed(text), Ok(want), "{text}");
    }
}

#[test]
fn rejects_what_strptime_rejects() {
    for text in [
        "2003-02-30",
        "2003-02-29",
        "2003-12-31T24:00:00",
        "2003-12-31T10:14:60",
        "2003-12-31T10:14:61Z",
        "0000",
        "\u{662}\u{660}\u{660}\u{663}-\u{661}\u{662}-\u{663}\u{661}",
        " 2003",
        "2003 ",
        "2003-12-31 10:14:55",
        "",
        "x",
        "2003-12-31T1:14:55Z",
    ] {
        assert_eq!(
            parsed(text),
            Err(format!("could not parse W3CDTF datetime string '{text}'")),
            "{text:?}"
        );
    }
}

#[test]
fn six_character_offsets_are_validated_and_can_overflow() {
    assert_eq!(
        parsed("2003-12-31T10:14:55+05:3x"),
        Err("'+05:3x' is not a valid offset string".into())
    );
    assert_eq!(
        parsed("0001-01-01T00:00:00+01:00"),
        Err("date value out of range".into())
    );
    assert_eq!(
        parsed("9999-12-31T23:59:59-01:00"),
        Err("date value out of range".into())
    );
    assert_eq!(
        parsed("2000-03-01T00:30:00+01:00"),
        Ok(moment(2000, 2, 29, 23, 30, 0))
    );
}

fn core() -> (Document, NodeId) {
    let doc = new_core_properties().unwrap();
    let root = doc.root();
    (doc, root)
}

#[test]
fn a_new_part_is_an_empty_element_with_three_namespaces() {
    let (doc, root) = core();
    let mut out = Vec::new();
    doc.serialize_node(root, &mut out).unwrap();
    assert_eq!(
        String::from_utf8(out).unwrap(),
        "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" \
         xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\"/>"
    );
}

#[test]
fn text_is_empty_until_set_and_limited_to_255_characters() {
    let (mut doc, root) = core();
    assert_eq!(text_of(&doc, root, Text::Title).unwrap(), "");
    set_text(&mut doc, root, Text::Title, "Dissertation").unwrap();
    assert_eq!(text_of(&doc, root, Text::Title).unwrap(), "Dissertation");
    let long = "x".repeat(256);
    let Err(Error::Value(msg)) = set_text(&mut doc, root, Text::Author, &long) else {
        panic!("a 256 character value must be refused");
    };
    assert_eq!(
        msg,
        format!("exceeded 255 char limit for property, got:\n\n'{long}'")
    );
    assert_eq!(text_of(&doc, root, Text::Author).unwrap(), "");
    set_text(&mut doc, root, Text::Author, &"\u{e5}".repeat(255)).unwrap();
}

#[test]
fn each_text_property_maps_to_its_element() {
    let cases = [
        (Text::Author, "dc:creator"),
        (Text::Category, "cp:category"),
        (Text::Comments, "dc:description"),
        (Text::ContentStatus, "cp:contentStatus"),
        (Text::Identifier, "dc:identifier"),
        (Text::Keywords, "cp:keywords"),
        (Text::Language, "dc:language"),
        (Text::LastModifiedBy, "cp:lastModifiedBy"),
        (Text::Subject, "dc:subject"),
        (Text::Title, "dc:title"),
        (Text::Version, "cp:version"),
    ];
    for (which, tag) in cases {
        let (mut doc, root) = core();
        set_text(&mut doc, root, which, "v").unwrap();
        let first = doc.children(root).unwrap().next().unwrap();
        let name = doc.name(first).unwrap();
        let want = QName::from_prefixed(tag).unwrap();
        assert_eq!(name, want, "{which:?}");
    }
}

#[test]
fn revision_reads_zero_for_anything_but_a_non_negative_integer() {
    for (text, want) in [
        (Some("42"), PyInt::Small(42)),
        (None, PyInt::Small(0)),
        (Some("foobar"), PyInt::Small(0)),
        (Some("-17"), PyInt::Small(0)),
        (Some("32.7"), PyInt::Small(0)),
        (Some(" 7 "), PyInt::Small(7)),
        (Some("1_0"), PyInt::Small(10)),
        (Some("0"), PyInt::Small(0)),
    ] {
        let (mut doc, root) = core();
        if let Some(t) = text {
            let el = add_revision_element(&mut doc, root).unwrap();
            set_revision_text(&mut doc, el, t).unwrap();
        }
        crate::py::set_int_digit_limit(4300);
        assert_eq!(revision_of(&doc, root).unwrap(), want, "{text:?}");
    }
}

#[test]
fn created_and_modified_carry_the_w3cdtf_type_and_declare_xsi_on_the_root() {
    let (mut doc, root) = core();
    let el = add_stamp_element(&mut doc, root, Stamp::Created).unwrap();
    set_stamp_text(
        &mut doc,
        root,
        el,
        Stamp::Created,
        Some("2001-02-03T04:05:00Z"),
    )
    .unwrap();
    let xml = String::from_utf8(doc.to_bytes()).unwrap();
    assert!(xml.contains("xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\""));
    assert!(xml.contains("<dcterms:created xsi:type=\"dcterms:W3CDTF\">2001-02-03T04:05:00Z"));
    assert!(!xml.contains("xsi:foo"));
    assert_eq!(
        stamp_of(&doc, root, Stamp::Created).unwrap(),
        Some(moment(2001, 2, 3, 4, 5, 0))
    );
    assert_eq!(stamp_of(&doc, root, Stamp::Modified).unwrap(), None);
}

#[test]
fn last_printed_has_no_type_attribute() {
    let (mut doc, root) = core();
    let el = add_stamp_element(&mut doc, root, Stamp::LastPrinted).unwrap();
    set_stamp_text(
        &mut doc,
        root,
        el,
        Stamp::LastPrinted,
        Some("2014-06-04T04:00:00Z"),
    )
    .unwrap();
    let xml = String::from_utf8(doc.to_bytes()).unwrap();
    assert!(xml.contains("<cp:lastPrinted>2014-06-04T04:00:00Z</cp:lastPrinted>"));
    assert!(!xml.contains("xsi"));
}

#[test]
fn an_unparseable_stamp_reads_as_none_and_an_overflowing_one_raises() {
    let (mut doc, root) = core();
    let el = add_stamp_element(&mut doc, root, Stamp::Modified).unwrap();
    doc.set_text(el, Some("yesterday")).unwrap();
    assert_eq!(stamp_of(&doc, root, Stamp::Modified).unwrap(), None);
    doc.set_text(el, Some("0001-01-01T00:00:00+01:00")).unwrap();
    assert!(matches!(
        stamp_of(&doc, root, Stamp::Modified),
        Err(Error::Overflow(_))
    ));
    doc.set_text(el, None).unwrap();
    assert_eq!(stamp_of(&doc, root, Stamp::Modified).unwrap(), None);
}

#[test]
fn a_revision_over_the_digit_limit_reads_as_zero_leading_zeros_included() {
    for (text, limit, want) in [
        ("1".repeat(4300), 4300, true),
        ("1".repeat(4301), 4300, false),
        (format!("{}1", "0".repeat(4300)), 4300, false),
        (format!("{}1", "0".repeat(4299)), 4300, true),
        (format!(" {} ", "1".repeat(4300)), 4300, true),
        (format!("+{}", "1".repeat(4301)), 4300, false),
        ("1".repeat(5000), 0, true),
    ] {
        let (mut doc, root) = core();
        let el = add_revision_element(&mut doc, root).unwrap();
        set_revision_text(&mut doc, el, &text).unwrap();
        crate::py::set_int_digit_limit(limit);
        let got = revision_of(&doc, root).unwrap();
        assert_eq!(got != PyInt::Small(0), want, "{} digits", text.len());
    }
}

#[test]
fn a_stamp_without_text_keeps_the_type_attribute() {
    let (mut doc, root) = core();
    let el = add_stamp_element(&mut doc, root, Stamp::Created).unwrap();
    set_stamp_text(
        &mut doc,
        root,
        el,
        Stamp::Created,
        Some("2001-02-03T04:05:00Z"),
    )
    .unwrap();
    set_stamp_text(&mut doc, root, el, Stamp::Created, None).unwrap();
    let xml = String::from_utf8(doc.to_bytes()).unwrap();
    assert!(
        xml.contains("<dcterms:created xsi:type=\"dcterms:W3CDTF\"/>"),
        "{xml}"
    );
    assert_eq!(stamp_of(&doc, root, Stamp::Created).unwrap(), None);
}

#[test]
fn the_text_element_is_added_before_the_value_is_stored() {
    let (mut doc, root) = core();
    let el = add_text_element(&mut doc, root, Text::Author).unwrap();
    assert_eq!(text_of(&doc, root, Text::Author).unwrap(), "");
    doc.set_text(el, Some("a")).unwrap();
    assert_eq!(text_of(&doc, root, Text::Author).unwrap(), "a");
    assert!(limit_message("zz").ends_with("got:\n\n'zz'"));
}

/// T33b mutation survivors of `coreprops.rs`: calendar arithmetic through the offset shift,
/// month lengths and leap years, the template edges. Probe: scripts/probe_t33b_provenance.py
/// calls python-pptx 1.0.2 CT_CoreProperties._parse_W3CDTF_to_datetime for each row.
#[test]
fn t33b_w3cdtf_calendar_edges_match_python_pptx() {
    let rows: &[(&str, &str)] = &[
        ("2000-03-01T00:30:00+01:00", "ok:2000-02-29T23:30:00"),
        ("1900-03-01T00:00:00+00:01", "ok:1900-02-28T23:59:00"),
        ("2100-03-01T00:00:00+00:01", "ok:2100-02-28T23:59:00"),
        ("2004-03-01T00:00:00+00:01", "ok:2004-02-29T23:59:00"),
        ("2001-05-01T00:00:00+00:01", "ok:2001-04-30T23:59:00"),
        ("2001-07-01T00:00:00+00:01", "ok:2001-06-30T23:59:00"),
        ("2001-10-01T00:00:00+00:01", "ok:2001-09-30T23:59:00"),
        ("2001-12-01T00:00:00+00:01", "ok:2001-11-30T23:59:00"),
        ("2001-03-01T00:00:00+00:01", "ok:2001-02-28T23:59:00"),
        (
            "2001-04-31T00:00:00",
            "ValueError: could not parse W3CDTF datetime string '2001-04-31T00:00:00'",
        ),
        ("2001-04-30T00:00:00", "ok:2001-04-30T00:00:00"),
        (
            "2001-06-31T00:00:00",
            "ValueError: could not parse W3CDTF datetime string '2001-06-31T00:00:00'",
        ),
        (
            "2001-09-31",
            "ValueError: could not parse W3CDTF datetime string '2001-09-31'",
        ),
        (
            "2001-11-31",
            "ValueError: could not parse W3CDTF datetime string '2001-11-31'",
        ),
        (
            "2001-02-29",
            "ValueError: could not parse W3CDTF datetime string '2001-02-29'",
        ),
        ("2000-02-29", "ok:2000-02-29T00:00:00"),
        (
            "1900-02-29",
            "ValueError: could not parse W3CDTF datetime string '1900-02-29'",
        ),
        (
            "2100-02-29",
            "ValueError: could not parse W3CDTF datetime string '2100-02-29'",
        ),
        ("2001-12-31T23:59:59-00:01", "ok:2002-01-01T00:00:59"),
        (
            "0001-01-01T00:00:00+00:01",
            "OverflowError: date value out of range",
        ),
        (
            "9999-12-31T23:59:59-00:01",
            "OverflowError: date value out of range",
        ),
        (
            "2001-01-01T24:00:00",
            "ValueError: could not parse W3CDTF datetime string '2001-01-01T24:00:00'",
        ),
        (
            "2001-01-01T23:60:00",
            "ValueError: could not parse W3CDTF datetime string '2001-01-01T23:60:00'",
        ),
        (
            "2001-01-01T23:59:60",
            "ValueError: could not parse W3CDTF datetime string '2001-01-01T23:59:60'",
        ),
        (
            "2001-13-01",
            "ValueError: could not parse W3CDTF datetime string '2001-13-01'",
        ),
        (
            "2001-00-01",
            "ValueError: could not parse W3CDTF datetime string '2001-00-01'",
        ),
        (
            "2001-01-00",
            "ValueError: could not parse W3CDTF datetime string '2001-01-00'",
        ),
        (
            "2001-01-32",
            "ValueError: could not parse W3CDTF datetime string '2001-01-32'",
        ),
        (
            "0000-01-01",
            "ValueError: could not parse W3CDTF datetime string '0000-01-01'",
        ),
        (
            "10000",
            "ValueError: could not parse W3CDTF datetime string '10000'",
        ),
        ("1969-12-31T23:59:59", "ok:1969-12-31T23:59:59"),
        ("1970-01-01T00:00:00", "ok:1970-01-01T00:00:00"),
        ("2024-02-29T12:00:00+05:30", "ok:2024-02-29T06:30:00"),
        ("1600-03-01T00:00:00+00:01", "ok:1600-02-29T23:59:00"),
        ("2400-03-01T00:00:00+00:01", "ok:2400-02-29T23:59:00"),
        ("0001-01-01T00:00:00", "ok:0001-01-01T00:00:00"),
        ("0001-01-01", "ok:0001-01-01T00:00:00"),
        ("9999-12-31T23:59:59", "ok:9999-12-31T23:59:59"),
        ("0001-01-01T00:00:00-00:01", "ok:0001-01-01T00:01:00"),
        ("1999-12-31T23:59:59-00:01", "ok:2000-01-01T00:00:59"),
        ("2000-01-01T00:00:00+00:01", "ok:1999-12-31T23:59:00"),
        ("1970-01-01T00:00:00+00:01", "ok:1969-12-31T23:59:00"),
        ("1969-12-31T23:59:59-00:01", "ok:1970-01-01T00:00:59"),
        ("1904-03-01T00:00:00+00:01", "ok:1904-02-29T23:59:00"),
        ("1996-03-01T00:00:00-23:59", "ok:1996-03-01T23:59:00"),
        ("2001-1-1", "ok:2001-01-01T00:00:00"),
        ("2001-1-12T1:2:3", "ok:2001-01-12T01:02:03"),
        ("2001-12-1T10:5:7", "ok:2001-12-01T10:05:07"),
        ("2001-1-1T1:1:1", "ok:2001-01-01T01:01:01"),
        (
            "2001-111",
            "ValueError: could not parse W3CDTF datetime string '2001-111'",
        ),
        (
            "20011-1",
            "ValueError: could not parse W3CDTF datetime string '20011-1'",
        ),
        (
            "2001-1-1T1:1",
            "ValueError: could not parse W3CDTF datetime string '2001-1-1T1:1'",
        ),
        ("2001-12-31T23:59:59Z", "ok:2001-12-31T23:59:59"),
        ("2001-12-31T23:59:59.5", "ok:2001-12-31T23:59:59"),
        ("2001-12-31T23:59:59+0100", "ok:2001-12-31T23:59:59"),
        (
            "2001-12-31 23:59:59",
            "ValueError: could not parse W3CDTF datetime string '2001-12-31 23:59:59'",
        ),
        ("2001-12-31T23:59:59+1:00", "ok:2001-12-31T23:59:59"),
        ("2001-12-31t23:59:59", "ok:2001-12-31T23:59:59"),
        (
            "2001-1-111",
            "ValueError: could not parse W3CDTF datetime string '2001-1-111'",
        ),
        ("2001-11-1T1:1:1", "ok:2001-11-01T01:01:01"),
        ("2001-01-01T1:01:01", "ok:2001-01-01T01:01:01"),
    ];
    for (text, want) in rows {
        let got = match parse_w3cdtf(text) {
            Ok(m) => format!(
                "ok:{:04}-{:02}-{:02}T{:02}:{:02}:{:02}",
                m.year, m.month, m.day, m.hour, m.minute, m.second
            ),
            Err(Error::Value(m)) => format!("ValueError: {m}"),
            Err(Error::Overflow(m)) => format!("OverflowError: {m}"),
            Err(other) => panic!("{other:?}"),
        };
        assert_eq!(&got, want, "{text}");
    }
}
