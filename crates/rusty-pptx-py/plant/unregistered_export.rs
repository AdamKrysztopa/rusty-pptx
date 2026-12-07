//! Built into a module on purpose (tests/kit/test_registry.py is run against it to see it fail): a
//! raw class and a raw function exported with the lints allowed. The runtime registry check names both.
#![allow(dead_code, clippy::disallowed_methods)]
use pyo3::prelude::*;
use pyo3::wrap_pyfunction;

#[::pyo3::pyclass(frozen)]
pub struct PlantUnregistered;

#[::pyo3::pyfunction]
fn plant_unregistered_fn() {}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PlantUnregistered>()?;
    m.add_function(wrap_pyfunction!(plant_unregistered_fn, m)?)
}
