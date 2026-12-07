//! A part id read out of a stored location without recording its package: a sweep on another
//! thread could release the part under the call.
#![allow(dead_code)]
use rusty_pptx_core::opc::PartId;

pub fn read(loc: &crate::loc::Loc) -> PartId {
    loc.part
}
