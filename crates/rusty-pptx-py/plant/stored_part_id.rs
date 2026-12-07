//! A class that keeps a bare part id: it would name a released part. A stored id is a lease
//! (`crate::lease`) or a lookup key.
#![allow(dead_code)]
use rusty_pptx_core::opc::PartId;

use crate::kit;

#[kit::pyclass(name = "PlantStoredPartId", module = "rusty_pptx.plant", frozen)]
pub struct Holder {
    #[gc(skip)]
    id: PartId,
}
