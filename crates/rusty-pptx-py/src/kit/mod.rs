//! The binding kit: the Python-object behaviour every binding needs, built once.
//!
//! * [`surface`]: signatures, descriptor kinds and `__init__` of a class, from the ledger
//!   (`contracts/public.json`) through `#[kit::pymethods]`;
//! * [`gc`]: the reference walk of a class (`#[kit::pyclass]`, `#[derive(GcRefs)]`);
//! * [`iter`]: Python generator semantics for collection iterators;
//! * [`mixin`]: classes with no Rust storage, built from ledger rows (`#[kit::mixin]`);
//! * [`source`]: the one place Python is built from a string;
//! * [`ret`]: what a kit function may return;
//! * [`recursion`]: Python's recursion accounting for native walks;
//! * [`register`]: the only way a class or a function reaches the module;
//! * [`args`]: CPython-ordered argument binding and its error messages;
//! * [`typename`]: the canonical text of a type in an upstream message.
//!
//! `scripts/check_bindings.py` fails on a binding that rolls its own equivalent.

pub mod args;
pub mod docs;
pub mod gc;
pub mod iter;
pub mod mixin;
pub mod pins;
pub mod recursion;
pub mod register;
pub mod ret;
pub mod source;
pub mod surface;
pub mod text;
pub mod typename;

pub use register::{
    constant, function_object, install, install_factory, new, register, register_function,
    register_function_as, register_mixin, register_mixin_as,
};
#[cfg(feature = "test-hooks")]
pub use register::{registered_classes, registered_functions};
pub use rusty_pptx_kit_macros::{GcRefs, NoRefs, bind, mixin, pyclass, pyfunction, pymethods};
pub use surface::construct;

/// Rebuilds the crate when the ledger the macros read changes.
const _LEDGER: &[u8] = include_bytes!("../../../../contracts/public.json");
const _PRIVATE_LEDGER: &[u8] = include_bytes!("../../../../contracts/private-signatures.json");
const _OXML_LEDGER: &[u8] = include_bytes!("../../../../contracts/oxml.json");
const _DOCSTRINGS: &[u8] = include_bytes!("../../../../contracts/docstrings.json");
