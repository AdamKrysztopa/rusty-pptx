//! A raw Py_EnterRecursiveCall outside kit::recursion: clippy's disallowed-methods refuses it.
#![allow(dead_code)]

pub fn enter() -> bool {
    // SAFETY: planted violation; never built into a module that ships.
    unsafe { pyo3::ffi::Py_EnterRecursiveCall(c"".as_ptr()) != 0 }
}
