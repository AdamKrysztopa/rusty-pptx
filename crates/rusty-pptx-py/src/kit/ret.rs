//! The return path of a kit function: a class it returns is a registered kind of class.
//!
//! `#[kit::pyfunction]` and `#[kit::pymethods]` probe each type their return type names
//! (`crates/rusty-pptx-kit-macros/src/ret.rs`) with autoref specialization: a `KitClass` is fine,
//! any other `pyo3::PyClass` makes the probe's result `RawPyclassMustBeAKitClass` where `()` is
//! expected, which does not compile, and a type that is no class is fine. A raw `#[pyclass]` that
//! is never exported cannot therefore be handed out by a function.

use std::marker::PhantomData;

use super::register::KitClass;

pub struct Probe<T: ?Sized>(PhantomData<fn() -> *const T>);

impl<T: ?Sized> Probe<T> {
    pub const fn new() -> Self {
        Probe(PhantomData)
    }
}

impl<T: ?Sized> Default for Probe<T> {
    fn default() -> Self {
        Self::new()
    }
}

/// The probe's result for a class that did not go through `#[kit::pyclass]`.
pub struct RawPyclassMustBeAKitClass;

pub trait KitClassReturn {
    fn kit_check(&self) {}
}
impl<T: KitClass> KitClassReturn for &&Probe<T> {}

pub trait RawPyclass {
    fn kit_check(&self) -> RawPyclassMustBeAKitClass {
        RawPyclassMustBeAKitClass
    }
}
impl<T: pyo3::PyClass> RawPyclass for &Probe<T> {}

pub trait Fine {
    fn kit_check(&self) {}
}
impl<T: ?Sized> Fine for Probe<T> {}
