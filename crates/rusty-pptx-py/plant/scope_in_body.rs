//! A recursion scope stored in an iterator body: a body is Send, a scope belongs to the thread
//! whose counters it holds, so this does not compile.
#![allow(dead_code)]
use pyo3::prelude::*;
use pyo3::{PyTraverseError, PyVisit};

use crate::kit::gc::Refs;
use crate::kit::iter::Body;
use crate::kit::recursion::RecursionScope;

pub struct Leaky {
    scope: RecursionScope,
}

impl Refs for Leaky {
    fn visit(&self, _: &PyVisit<'_>) -> Result<(), PyTraverseError> {
        Ok(())
    }
}

impl Body for Leaky {
    fn resume(&mut self, _py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let _ = &self.scope;
        Ok(None)
    }
}
