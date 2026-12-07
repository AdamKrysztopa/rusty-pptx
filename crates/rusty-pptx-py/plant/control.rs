//! Control: what the kit allows, with every lint on. Must pass clippy -D warnings.
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[kit::pyclass(name = "PlantControl", module = "rusty_pptx.plant", frozen)]
pub struct Control;

#[kit::pymethods]
impl Control {}

#[kit::pyfunction]
fn plant_control_fn() {}

#[kit::pyfunction]
fn plant_control_returns(py: Python<'_>) -> PyResult<Vec<Py<Control>>> {
    Ok(vec![kit::new(py, Control)?.unbind()])
}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Control>(m)?;
    kit::register_function(m, plant_control_fn_kit)?;
    kit::register_function(m, plant_control_returns_kit)?;
    kit::constant(m, "PLANT", 1)
}
