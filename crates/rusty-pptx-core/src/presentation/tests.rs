use super::*;
use crate::error::Error;
use crate::oxml::pyval::PyVal;
use crate::py::PyInt;

const PRS: &str = "<p:presentation xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">\
                   <p:sldSz cx=\"9144000\" cy=\"6858000\"/><p:notesSz cx=\"1\" cy=\"2\"/></p:presentation>";

fn length(v: &PyVal) -> i128 {
    match v {
        PyVal::Length {
            class: "pptx.util.Emu",
            emu: PyInt::Small(n),
        } => *n,
        other => panic!("{other:?}"),
    }
}

#[test]
fn reads_the_slide_size_as_emu() {
    let doc = Document::parse(PRS.as_bytes()).unwrap();
    let root = doc.root();
    let w = slide_size(&doc, root, Dim::Width).unwrap().unwrap();
    let h = slide_size(&doc, root, Dim::Height).unwrap().unwrap();
    assert_eq!((length(&w), length(&h)), (9144000, 6858000));
}

#[test]
fn no_slide_size_reads_as_none() {
    let doc = Document::parse(
        b"<p:presentation xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>",
    )
    .unwrap();
    assert!(slide_size(&doc, doc.root(), Dim::Width).unwrap().is_none());
}

#[test]
fn a_size_element_missing_its_attribute_is_invalid_xml() {
    let doc = Document::parse(
        b"<p:presentation xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"><p:sldSz cy=\"5\"/></p:presentation>",
    )
    .unwrap();
    let Err(Error::InvalidXml(msg)) = slide_size(&doc, doc.root(), Dim::Width) else {
        panic!("expected InvalidXmlError");
    };
    assert!(
        msg.starts_with("required 'cx' attribute not present on element"),
        "{msg}"
    );
}

#[test]
fn setting_adds_the_size_element_before_notes_size_and_writes_text() {
    let mut doc = Document::parse(
        b"<p:presentation xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"><p:notesSz cx=\"1\" cy=\"2\"/></p:presentation>",
    )
    .unwrap();
    let root = doc.root();
    let sz = add_slide_size(&mut doc, root).unwrap();
    set_slide_size_text(&mut doc, sz, Dim::Height, "5143500").unwrap();
    let first = doc.children(root).unwrap().next().unwrap();
    assert_eq!(first, sz);
    let w = slide_size(&doc, root, Dim::Height).unwrap().unwrap();
    assert_eq!(length(&w), 5143500);
}

// pptx/api.py:46-49 (_is_pptx_package); the four verdicts below are scripts/probe_pptx_main_types.py
// run on .venv-oracle (python-pptx 1.0.2): true, true, false, false for these four inputs, in order.
#[test]
fn only_the_presentation_and_macro_enabled_main_types_are_pptx() {
    assert!(is_pptx_main(
        "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
    ));
    assert!(is_pptx_main(
        "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml"
    ));
    assert!(!is_pptx_main(
        "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml"
    ));
    assert!(!is_pptx_main(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    ));
}

#[test]
fn an_over_long_integer_text_fails_like_int_does() {
    use crate::py::{int_error, parse_int, set_int_digit_limit};
    let zeros = format!("{}1", "0".repeat(4300));
    set_int_digit_limit(4300);
    assert!(parse_int(&zeros).is_none());
    assert!(parse_int(&zeros[1..]).is_some());
    assert!(parse_int("x").is_none());
    assert!(int_error(&zeros).starts_with("Exceeds the limit (4300"));
    assert!(int_error(&zeros).contains("value has 4301 digits"));
    assert_eq!(
        int_error("x1"),
        "invalid literal for int() with base 10: 'x1'"
    );
    set_int_digit_limit(0);
    assert!(parse_int(&zeros).is_some());
    set_int_digit_limit(4300);
}
