//! A function that hands a bare part id to Python, where it would outlive every owner.
#![allow(dead_code)]
use pyo3::prelude::*;
use rusty_pptx_core::opc::PartId;

use crate::kit;

#[kit::pyfunction]
fn plant_returned_part_id(slot: usize) -> PyResult<PartId> {
    let _ = slot;
    Err(pyo3::exceptions::PyValueError::new_err("never"))
}
