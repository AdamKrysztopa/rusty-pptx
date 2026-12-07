//! A part id read out of a stored key without recording its package.
#![allow(dead_code)]
use rusty_pptx_core::opc::PartId;

pub fn read(key: crate::lease::PartKey) -> PartId {
    key.0
}
