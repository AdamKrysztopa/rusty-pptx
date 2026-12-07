//! The ways to a node id from a pin. [`crate::reclaim`] has to know which packages a running call
//! holds ids of, so clippy refuses `PinGuard::node` and `node_and_keep` everywhere else.

#![allow(clippy::disallowed_methods)]

use std::any::Any;
use std::sync::Arc;

use rusty_pptx_core::xml::{NodeId, PinGuard};

/// The node `pin` holds, for a closure under a package lock that uses it on that lock's documents
/// only.
pub(crate) fn locked(pin: &PinGuard) -> NodeId {
    pin.node()
}

/// The node `pin` holds with what an adoption left beside it. It records nothing: the caller keeps
/// the pin beside the id (a wrapper, an iterator's frame), or records the package it names.
pub(crate) fn kept(pin: &PinGuard) -> (NodeId, Option<Arc<dyn Any + Send + Sync>>) {
    pin.node_and_keep()
}
