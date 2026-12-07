//! XPath over a parsed document: the first line is the expression, the rest the document.
#![no_main]

use libfuzzer_sys::fuzz_target;
use rusty_pptx_core::xml::{Document, xpath_ns};

const NAMESPACES: &[(Option<&str>, Option<&str>)] = &[
    (
        Some("a"),
        Some("http://schemas.openxmlformats.org/drawingml/2006/main"),
    ),
    (
        Some("p"),
        Some("http://schemas.openxmlformats.org/presentationml/2006/main"),
    ),
    (
        Some("r"),
        Some("http://schemas.openxmlformats.org/officeDocument/2006/relationships"),
    ),
];

fuzz_target!(|data: &[u8]| {
    let Some(split) = data.iter().position(|&b| b == b'\n') else {
        return;
    };
    let Ok(expression) = std::str::from_utf8(&data[..split]) else {
        return;
    };
    let Ok(doc) = Document::parse(&data[split + 1..]) else {
        return;
    };
    let root = doc.root();
    let _ = xpath_ns(&doc, root, expression, NAMESPACES);
    let inner = doc.children(root).ok().and_then(|mut c| c.next());
    if let Some(node) = inner {
        let _ = xpath_ns(&doc, node, expression, NAMESPACES);
    }
});
