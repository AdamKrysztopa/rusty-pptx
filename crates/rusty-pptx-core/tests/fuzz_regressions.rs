//! Minimised fuzz findings (`fuzz/regressions/<target>/`) replayed against the core. An open one
//! asserts the failure it has today, so the fix turns it red and rewrites it to the right result.

use rusty_pptx_core::xml::{Document, XValue, xpath_ns};

fn xpath_input(input: &[u8]) -> rusty_pptx_core::error::Result<XValue> {
    let split = input.iter().position(|&b| b == b'\n').expect("two parts");
    let expression = std::str::from_utf8(&input[..split]).expect("utf-8");
    let doc = Document::parse(&input[split + 1..]).expect("well formed");
    xpath_ns(&doc, doc.root(), expression, &[])
}

/// T33a-F4: sorting a union that meets an element's first attribute computed `0 - 1`, discarded
/// but evaluated (`Model::prev`), which panics with overflow checks.
#[test]
fn t33a_f4_union_of_two_attributes_answers_both() {
    let result = xpath_input(include_bytes!(
        "../../../fuzz/regressions/xpath/union-of-two-attributes"
    ));
    assert!(
        matches!(&result, Ok(XValue::Items(items)) if items.len() == 2),
        "{result:?}"
    );
}
