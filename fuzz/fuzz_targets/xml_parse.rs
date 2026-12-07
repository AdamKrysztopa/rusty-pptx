//! The part parser, and the serializer on whatever it accepts.
#![no_main]

use libfuzzer_sys::fuzz_target;
use rusty_pptx_core::xml::Document;

fuzz_target!(|data: &[u8]| {
    let _ = Document::check(data);
    if let Ok(doc) = Document::parse(data) {
        let _ = Document::parse(&doc.to_bytes());
    }
});
