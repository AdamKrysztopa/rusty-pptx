//! Control: a kit class whose field type is written relative to the parent module
//! (`super::OuterByte`) and whose field is `pub(super)`, read by the parent. The class stays
//! where it is written, so both resolve as they would for a plain struct. Must pass clippy
//! -D warnings.
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[derive(kit::NoRefs)]
pub struct OuterByte(pub u8);

pub mod inner {
    use crate::kit;

    #[kit::pyclass(name = "PlantPaths", module = "rusty_pptx.plant", frozen)]
    pub struct Holder {
        #[gc(skip)]
        pub(super) byte: super::OuterByte,
        #[gc(skip)]
        pub(in crate::plant_control_paths) wide: super::OuterByte,
        #[gc(skip)]
        own: u8,
    }

    #[kit::pymethods]
    impl Holder {
        pub fn own(&self) -> u8 {
            self.own
        }
    }

    pub fn make() -> Holder {
        Holder {
            byte: super::OuterByte(7),
            wide: super::OuterByte(8),
            own: 1,
        }
    }

    pub(super) struct Private {
        pub(super) byte: super::OuterByte,
    }
}

pub fn read(h: &inner::Holder) -> u8 {
    h.byte.0 + h.wide.0
}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<inner::Holder>(m)
}
