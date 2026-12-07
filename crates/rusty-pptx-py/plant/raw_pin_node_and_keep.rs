//! A node id taken from a pin without holding its package, with what it keeps: clippy refuses it.
#![allow(dead_code)]
use rusty_pptx_core::xml::{NodeId, PinGuard};

pub fn take(pin: &PinGuard) -> NodeId {
    pin.node_and_keep().0
}
