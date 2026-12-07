//! A class that keeps a bare relationship owner: it would name the collection of a released part.
#![allow(dead_code)]
use rusty_pptx_core::opc::Owner;

use crate::kit;

#[kit::pyclass(name = "PlantStoredOwner", module = "rusty_pptx.plant", frozen)]
pub struct Holder {
    #[gc(skip)]
    owner: Owner,
}
