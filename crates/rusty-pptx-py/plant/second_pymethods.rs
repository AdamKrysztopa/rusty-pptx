//! A second raw #[pymethods] block on a kit class: must not compile (multiple-pymethods is off).
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[kit::pyclass(name = "PlantTwo", module = "rusty_pptx.plant", frozen)]
pub struct Two;

#[kit::pymethods]
impl Two {}

#[::pyo3::pymethods]
impl Two {
    fn smuggled(&self) -> u8 {
        1
    }
}
