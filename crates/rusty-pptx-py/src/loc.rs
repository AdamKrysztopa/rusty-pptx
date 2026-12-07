//! Where a node lives. The part id is private: it is had by recording its package for the running
//! call ([`crate::reclaim`]), or under a package lock, which records it.

use std::any::Any;
use std::sync::Arc;

use pyo3::prelude::*;
use rusty_pptx_core::opc::{Package, PartId};

use crate::handle::{Handle, WeakHandle};

/// A part's tree inside one package.
#[derive(Clone)]
pub struct Loc {
    pub handle: Handle,
    part: PartId,
}

impl Loc {
    pub(crate) fn new(handle: Handle, part: PartId) -> Loc {
        Loc { handle, part }
    }

    /// The part, for a call that goes on to use the id: the call holds the package from here on.
    pub(crate) fn part(&self, _py: Python<'_>) -> PartId {
        crate::reclaim::holds(self.handle.key());
        self.part
    }

    /// The part, for a closure under the lock of this location's package, whose documents are
    /// all it is used on.
    pub(crate) fn locked_part(&self, _locked: &Package) -> PartId {
        self.part
    }

    pub(crate) fn same_part(&self, other: &Loc) -> bool {
        self.handle.key() == other.handle.key() && self.part == other.part
    }

    /// What a document that adopts nodes hands to their pins: this location, held strongly by
    /// each pin, so a holder with only a pin finds its node's current part and keeps that
    /// package alive as a materialized wrapper would.
    pub(crate) fn keep_provider(&self) -> Arc<HomeKeep> {
        Arc::new(HomeKeep {
            handle: self.handle.downgrade(),
            part: self.part,
        })
    }
}

pub(crate) struct HomeKeep {
    handle: WeakHandle,
    part: PartId,
}

impl rusty_pptx_core::xml::KeepProvider for HomeKeep {
    fn keep(&self) -> Option<Arc<dyn Any + Send + Sync>> {
        let handle = self.handle.upgrade()?;
        Some(Arc::new(Loc::new(handle, self.part)))
    }
}
