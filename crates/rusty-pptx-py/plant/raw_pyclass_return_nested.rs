//! A raw #[pyclass] that is never exported, inside the return type of a kit method
//! (`PyResult<Vec<Py<..>>>`): the return-path probe names it.
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[::pyo3::pyclass(frozen)]
pub struct Hidden;

#[kit::pyclass(name = "PlantHolder", module = "rusty_pptx.plant", frozen)]
pub struct Holder;

#[kit::pymethods]
impl Holder {
    fn all(&self, py: Python<'_>) -> PyResult<Vec<Py<Hidden>>> {
        Ok(vec![Py::new(py, Hidden)?])
    }
}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Holder>(m)
}
