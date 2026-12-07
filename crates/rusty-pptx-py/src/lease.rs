//! What a Python object may keep of a part: a lease, which keeps what it names, or a key, which
//! only looks it up. A bare `PartId` or `Owner` is no [`NoRefs`](crate::kit::gc::NoRefs), so a
//! class cannot store one.
//!
//! A *managed* part (see [`rusty_pptx_core::opc::Package::release_unowned`]) is released by a
//! sweep of [`crate::reclaim`] once no lease, relationship or pinned element owns what it holds,
//! and no running call has recorded its package. A bare id comes from a package lock or from one
//! of the types here and [`crate::loc::Loc`], which all record the package, so the ids a running
//! call holds stay good. Elements own their tree through their pins. A part that is not managed
//! lives as long as its package, and its leases are empty.

use pyo3::prelude::*;
use rusty_pptx_core::opc::{Hold, Owner, PartId};

use crate::handle::{Handle, WeakHandle};

/// A hold on a managed part's payload; dropping it asks for a release.
struct Held {
    hold: Option<Hold>,
    home: WeakHandle,
}

impl Held {
    fn new(handle: &Handle, hold: Option<Hold>) -> Option<Held> {
        hold.map(|hold| Held {
            hold: Some(hold),
            home: handle.downgrade(),
        })
    }
}

/// Dropped with the interpreter held, as every Python object that owns one is.
impl Drop for Held {
    fn drop(&mut self) {
        drop(self.hold.take());
        if let Some(home) = self.home.upgrade() {
            crate::reclaim::due(&home);
        }
    }
}

/// A part object's ownership of its part: the whole payload.
pub(crate) struct PartLease {
    package: u64,
    id: PartId,
    _held: Option<Held>,
}

impl PartLease {
    /// `hold` is what [`rusty_pptx_core::opc::Package::hold_part`] answered for `id`.
    pub(crate) fn new(handle: &Handle, id: PartId, hold: Option<Hold>) -> PartLease {
        PartLease {
            package: handle.key(),
            id,
            _held: Held::new(handle, hold),
        }
    }

    /// Good while this lease lives, and for the rest of the running call, which holds the
    /// package from here on.
    pub(crate) fn id(&self, _py: Python<'_>) -> PartId {
        crate::reclaim::holds(self.package);
        self.id
    }
}

/// A relationship collection's ownership of the package's or a part's relationships.
pub(crate) struct RelsLease {
    package: u64,
    owner: Owner,
    _held: Option<Held>,
}

impl RelsLease {
    /// `hold` is what [`rusty_pptx_core::opc::Package::hold_rels`] answered for the owner.
    pub(crate) fn new(handle: &Handle, owner: Owner, hold: Option<Hold>) -> RelsLease {
        RelsLease {
            package: handle.key(),
            owner,
            _held: Held::new(handle, hold),
        }
    }

    /// As [`PartLease::id`].
    pub(crate) fn owner(&self, _py: Python<'_>) -> Owner {
        crate::reclaim::holds(self.package);
        self.owner
    }
}

/// A part named for lookup only: it owns nothing, and the package answers an error for it once the
/// part is released, also after another part took its slot.
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) struct PartKey(PartId);

impl PartKey {
    pub(crate) fn new(id: PartId) -> PartKey {
        PartKey(id)
    }

    pub(crate) fn is(self, id: PartId) -> bool {
        self.0 == id
    }

    /// The id of a part of `package`, for a call that goes on to use it.
    pub(crate) fn id(self, _py: Python<'_>, package: &Handle) -> PartId {
        crate::reclaim::holds(package.key());
        self.0
    }
}
