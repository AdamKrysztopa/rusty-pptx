//! Differential-test entry points, compiled only with `--features test-hooks`.

use crate::kit;
use pyo3::exceptions::{PySyntaxError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};
use rusty_pptx_core::error::Error;
use rusty_pptx_core::xml::{self, Document, ns};

fn to_py(e: Error) -> PyErr {
    match e {
        Error::XmlSyntax { msg, line, col, .. } => {
            PySyntaxError::new_err((msg, ("<string>", line, col, Option::<String>::None)))
        }
        other => PyValueError::new_err(other.to_string()),
    }
}

/// Accept or reject like `etree.fromstring(data, oxml_parser)`; raises `SyntaxError(msg, (file, line, col, None))`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _xml_check(py: Python<'_>, data: &[u8]) -> PyResult<()> {
    py.detach(|| Document::check(data)).map_err(to_py)
}

/// Makes the next document take identity `next`, which the tests of the 32-bit boundary choose.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _xml_seed_document_identity(next: u64) {
    rusty_pptx_core::xml::seed_document_identity(next);
}

/// `serialize_part_xml(parse_xml(data))`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _xml_roundtrip<'py>(py: Python<'py>, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    let out = py
        .detach(|| Document::parse(data).map(|d| d.to_bytes()))
        .map_err(to_py)?;
    Ok(PyBytes::new(py, &out))
}

/// `serialize_part_xml(parse_xml(data))` through the exact parser alone.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _xml_roundtrip_exact<'py>(py: Python<'py>, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    let out = py
        .detach(|| Document::parse_exact(data).map(|d| d.to_bytes()))
        .map_err(to_py)?;
    Ok(PyBytes::new(py, &out))
}

/// Fast path against the exact parser: `("bail" | "equal" | "mismatch", detail)`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _xml_fast_compare(py: Python<'_>, data: &[u8]) -> (&'static str, String) {
    match py.detach(|| xml::fast_vs_exact(data)) {
        xml::FastCheck::Bailed => ("bail", String::new()),
        xml::FastCheck::Equal => ("equal", String::new()),
        xml::FastCheck::Mismatch(m) => ("mismatch", m),
    }
}

/// The pre-exception CJK decoding, used by `scripts/gen_charsets.py`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _xml_cjk_base_decode(label: &str, data: &[u8]) -> PyResult<Option<String>> {
    xml::cjk_base_decode(label, data)
        .ok_or_else(|| PyValueError::new_err(format!("not a CJK label: {label}")))
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _xml_nsmap(py: Python<'_>) -> PyResult<Bound<'_, PyDict>> {
    let d = PyDict::new(py);
    for (p, u) in ns::NSMAP {
        d.set_item(p, u)?;
    }
    Ok(d)
}

fn attribute_error_from_core(
    doc: &mut Document,
    node: xml::NodeId,
) -> rusty_pptx_core::error::Result<()> {
    use rusty_pptx_core::oxml::engine::{self, Arg};
    use rusty_pptx_core::oxml::{PyVal, schema_generated::BASEOXMLELEMENT};
    let attrs = [("custom", PyVal::Str("value".to_owned()))];
    engine::call(
        doc,
        node,
        BASEOXMLELEMENT,
        "_add_minorGridlines",
        Arg::Attrs(&attrs),
    )
    .map(drop)
}

/// Exercise a core-originated attribute error through the ordinary element write path.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _t30b_106_core_attribute(element: &Bound<'_, crate::element::Element>) -> PyResult<()> {
    element.get().write(element.py(), attribute_error_from_core)
}

/// Exercise the same core error through a package-level write.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _t30b_106_package_attribute(element: &Bound<'_, crate::element::Element>) -> PyResult<()> {
    element
        .get()
        .write_package(element.py(), |pkg, part, node| {
            attribute_error_from_core(pkg.xml_mut(part)?, node)
        })
}

/// Exercise both-package locking and error conversion after both locks are released.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _t30b_106_pair_attribute(
    element: &Bound<'_, crate::element::Element>,
    other: &Bound<'_, crate::element::Element>,
) -> PyResult<()> {
    let py = element.py();
    let loc = element.get().loc();
    let other_loc = other.get().loc();
    let part = loc.part(py);
    let node = crate::kit::pins::kept(element.get().pin()).0;
    crate::handle::Handle::write_pair(py, &loc.handle, &other_loc.handle, |pair| {
        let pkg = match pair {
            crate::handle::Pair::Same(pkg) | crate::handle::Pair::Two(pkg, _) => pkg,
        };
        attribute_error_from_core(pkg.xml_mut(part)?, node)
    })
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function(m, _xml_check_kit)?;
    kit::register_function(m, _xml_seed_document_identity_kit)?;
    kit::register_function(m, _t30b_106_core_attribute_kit)?;
    kit::register_function(m, _t30b_106_package_attribute_kit)?;
    kit::register_function(m, _t30b_106_pair_attribute_kit)?;
    kit::register_function(m, _xml_roundtrip_kit)?;
    kit::register_function(m, _xml_roundtrip_exact_kit)?;
    kit::register_function(m, _xml_fast_compare_kit)?;
    kit::register_function(m, _xml_nsmap_kit)?;
    kit::register_function(m, _xml_cjk_base_decode_kit)?;
    kit::register_function(m, crate::edit_script::_xml_edit_script_kit)?;
    kit::register_function(m, crate::oxml_script::_oxml_script_kit)?;
    kit::register_function(m, crate::oxml_script::_py_float_str_kit)?;
    kit::register_function(m, crate::oxml_script::_xpath_deep_chain_kit)?;
    kit::register_function(m, crate::oxml_script::_py_repr_kit)?;
    Ok(())
}
