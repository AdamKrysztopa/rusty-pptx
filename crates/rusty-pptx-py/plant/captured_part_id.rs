//! A closure that captures a part id, put where a class may store it: the id hides inside the
//! closure's type, where no field check sees it.
#![allow(dead_code)]
use rusty_pptx_core::opc::PartId;

use crate::kit::gc::{NativeFn, NoRefs};

fn storable<T: NoRefs>(_: &T) {}

pub fn keep(id: PartId) {
    storable(&NativeFn(move || id));
}
