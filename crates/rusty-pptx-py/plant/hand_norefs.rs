//! A hand-written NoRefs impl hiding a Python object: must not compile (the trait is sealed).
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit::gc::NoRefs as Empty;

pub struct Hides {
    held: Py<PyAny>,
}

impl Empty for Hides {}
