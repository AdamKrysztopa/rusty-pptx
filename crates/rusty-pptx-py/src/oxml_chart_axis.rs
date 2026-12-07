//! The hand-written members of `pptx.oxml.chart.axis`.

use pyo3::prelude::*;

use crate::element::Element;
use crate::oxml_hand::Hand;
use crate::oxml_shapes::engine_call;

fn orientation_get<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    engine_call(el, "orientation")
}

/// `BaseAxisElement.orientation = value`: the old child goes first, then `value ==
/// ST_Orientation.MAX_MIN` is Python's comparison and `value` itself is assigned.
fn orientation_set(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    el.getattr("scaling")?.call_method0("_remove_orientation")?;
    if value.eq("maxMin")? {
        let orientation = el
            .getattr("scaling")?
            .call_method0("get_or_add_orientation")?;
        let xml_value = el
            .py()
            .import("rusty_pptx.oxml.chart.axis")?
            .getattr("ST_Orientation")?
            .call_method1("to_xml", (value,))?;
        orientation.call_method1("set", ("val", xml_value))?;
    }
    Ok(())
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("BaseAxisElement", "_new_title") => Hand::EngineMethod("BaseAxisElement._new_title"),
        ("BaseAxisElement", "_new_txPr") => Hand::EngineMethod("BaseAxisElement._new_txPr"),
        ("BaseAxisElement", "defRPr") => Hand::Engine { settable: false },
        ("BaseAxisElement", "orientation") => Hand::Settable(orientation_get, orientation_set),
        ("CT_Scaling", "maximum" | "minimum") => Hand::Engine { settable: true },
        _ => return None,
    })
}
