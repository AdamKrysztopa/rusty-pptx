//! Weakly interned element wrappers (R25): one Python wrapper per live node, keyed by the
//! node id (which carries its document), built lazily on first request and after the package
//! lock is released.
//!
//! The table holds borrowed pointers, so a wrapper costs no `weakref`. What keeps that sound:
//! a registered object owns a [`Registered`] naming its key, whose drop (part of the object's
//! deallocation, before its memory is freed) removes the entry; and an entry answers only while
//! its object's reference count is above zero, because a deallocation runs Python (weakref
//! callbacks) before that drop. So removing an entry is always safe, and an entry may only name
//! the object whose [`Registered`] holds that key.
//!
//! The table is touched only with the GIL attached and never while Python code can run: object creation and every decref that could
//! free an object happen outside the table lock, because a GC pass or finalizer may run
//! arbitrary Python, switch threads and come back here. The pointer reads rely on the GIL; the
//! build script refuses a free-threaded interpreter.

use std::collections::hash_map::Entry as MapEntry;
use std::ptr::NonNull;

use parking_lot::Mutex;
use pyo3::PyClass;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::pyclass::boolean_struct::True;
use rustc_hash::FxHashMap;
use rusty_pptx_core::xml::NodeId;
use std::sync::atomic::{AtomicU32, Ordering};

use crate::handle;

pub type Key = NodeId;

#[derive(Clone, Copy)]
struct Entry(NonNull<ffi::PyObject>);

// SAFETY: the pointer is dereferenced only with the GIL attached.
unsafe impl Send for Entry {}

impl Entry {
    /// A new reference to the object, unless it is being deallocated.
    fn live<'py>(self, py: Python<'py>) -> Option<Bound<'py, PyAny>> {
        // The count is the low 32 bits of `ob_refcnt`: from CPython 3.14 flags share the field,
        // and code built for `abi3-py39` would read it whole.
        #[cfg(target_endian = "big")]
        compile_error!("the low half of ob_refcnt is read as its first four bytes");
        // SAFETY: an entry is removed before its object's memory is freed (module comment), so
        // the pointer is to an object, and the GIL is held.
        unsafe {
            let count = self.0.as_ptr().cast::<u32>().read();
            (count != 0).then(|| Bound::from_borrowed_ptr(py, self.0.as_ptr()))
        }
    }
}

static TABLE: Mutex<Option<FxHashMap<Key, Entry>>> = Mutex::new(None);

/// The key a wrapper is registered under, a field of every class that is interned: dropping it
/// with the wrapper removes the entry.
///
/// Sixteen bytes: the key as three words and a state word. The state also carries the wrapper's
/// "not yet initialized" flag, which a lone field would have cost eight bytes of every element.
#[derive(Default, crate::kit::NoRefs)]
pub struct Registered {
    key: [AtomicU32; 3],
    state: AtomicU32,
}

const KEY_SET: u32 = 1;
const UNINITIALIZED: u32 = 2;

impl Registered {
    /// The key the wrapper is registered under.
    pub(crate) fn key(&self) -> Option<Key> {
        (self.state.load(Ordering::Acquire) & KEY_SET != 0).then(|| {
            Key::from_parts([
                self.key[0].load(Ordering::Relaxed),
                self.key[1].load(Ordering::Relaxed),
                self.key[2].load(Ordering::Relaxed),
            ])
        })
    }

    /// Records the key; the value it displaces is a plain id, with nothing to drop.
    fn name(&self, key: Key) {
        for (cell, word) in self.key.iter().zip(key.to_parts()) {
            cell.store(word, Ordering::Relaxed);
        }
        self.state.fetch_or(KEY_SET, Ordering::Release);
    }

    /// Whether the wrapper holds a constructed element.
    pub(crate) fn initialized(&self) -> bool {
        self.state.load(Ordering::Acquire) & UNINITIALIZED == 0
    }

    /// Sets the flag and answers what it was.
    pub(crate) fn set_initialized(&self, initialized: bool) -> bool {
        let before = if initialized {
            self.state.fetch_and(!UNINITIALIZED, Ordering::AcqRel)
        } else {
            self.state.fetch_or(UNINITIALIZED, Ordering::AcqRel)
        };
        before & UNINITIALIZED == 0
    }
}

impl Drop for Registered {
    fn drop(&mut self) {
        if let Some(key) = self.key() {
            Python::attach(|py| forget(py, &key));
        }
    }
}

/// A class whose instances the table can hold.
pub trait Wrapper: PyClass<Frozen = True> + Sync {
    fn registered(&self) -> &Registered;
}

/// The live wrapper for `key`, if any.
pub fn peek<'py>(py: Python<'py>, key: &Key) -> Option<Bound<'py, PyAny>> {
    lookup(py, key)
}

/// Take owned references under the table lock; inspect and drop them only after unlocking.
pub(crate) fn live_snapshot(py: Python<'_>) -> Vec<Bound<'_, PyAny>> {
    let table = TABLE.lock();
    table.as_ref().map_or_else(Vec::new, |map| {
        map.values().filter_map(|entry| entry.live(py)).collect()
    })
}

/// Removes the entry of `key` unless it answers a live wrapper.
fn forget(py: Python<'_>, key: &Key) {
    let mut table = TABLE.lock();
    if let Some(map) = table.as_mut()
        && let MapEntry::Occupied(entry) = map.entry(*key)
        && entry.get().live(py).is_none()
    {
        entry.remove();
    }
}

/// Inserts `made` for `key` under a single table lock, returning the live winner if another
/// thread registered one first.
fn insert_made<'py, T: Wrapper>(
    py: Python<'py>,
    key: Key,
    made: Bound<'py, T>,
) -> Bound<'py, PyAny> {
    let winner = {
        let mut table = TABLE.lock();
        let map = table.get_or_insert_with(FxHashMap::default);
        match map.entry(key) {
            MapEntry::Occupied(mut slot) => {
                if let Some(live) = slot.get().live(py) {
                    Some(live)
                } else {
                    // SAFETY: a `Bound` is never null.
                    let pointer = unsafe { NonNull::new_unchecked(made.as_ptr()) };
                    made.get().registered().name(key);
                    slot.insert(Entry(pointer));
                    None
                }
            }
            MapEntry::Vacant(slot) => {
                // SAFETY: a `Bound` is never null.
                let pointer = unsafe { NonNull::new_unchecked(made.as_ptr()) };
                made.get().registered().name(key);
                slot.insert(Entry(pointer));
                None
            }
        }
    };
    // A wrapper that lost the race is dropped here, outside the table lock.
    winner.unwrap_or_else(|| made.into_any())
}

/// The live wrapper for `key`, or the one `make` builds, which becomes the interned one.
pub fn interned<'py, T: Wrapper>(
    py: Python<'py>,
    key: Key,
    make: impl FnOnce() -> PyResult<Bound<'py, T>>,
) -> PyResult<Bound<'py, PyAny>> {
    handle::ensure_unlocked()?;
    if let Some(live) = lookup(py, &key) {
        return Ok(live);
    }
    Ok(insert_made(py, key, make()?))
}

/// [`interned`] when the caller expects `key` to be absent (e.g. a freshly created pin), avoiding
/// the initial table lookup while still handling races safely under one lock.
pub fn interned_new<'py, T: Wrapper>(
    py: Python<'py>,
    key: Key,
    make: impl FnOnce() -> PyResult<Bound<'py, T>>,
) -> PyResult<Bound<'py, PyAny>> {
    handle::ensure_unlocked()?;
    Ok(insert_made(py, key, make()?))
}

fn lookup<'py>(py: Python<'py>, key: &Key) -> Option<Bound<'py, PyAny>> {
    TABLE.lock().as_ref()?.get(key)?.live(py)
}

/// Moves the entry of `wrapper` from `old` to `new`, as an adoption moves its node (the caller
/// updates the wrapper itself). A stale entry already at `new` is replaced.
pub fn rekey<T: Wrapper>(wrapper: &Bound<'_, T>, old: Key, new: Key) {
    let mut table = TABLE.lock();
    let Some(map) = table.as_mut() else {
        return;
    };
    if map
        .get(&old)
        .is_none_or(|e| e.0.as_ptr() != wrapper.as_ptr())
    {
        return;
    }
    if let Some(entry) = map.remove(&old) {
        wrapper.get().registered().name(new);
        map.insert(new, entry);
    }
}

/// Every live wrapper whose node belongs to document `doc`.
pub fn live_in_doc<'py>(py: Python<'py>, doc: u64) -> Vec<(Key, Bound<'py, PyAny>)> {
    let table = TABLE.lock();
    let Some(map) = table.as_ref() else {
        return Vec::new();
    };
    map.iter()
        .filter(|(k, _)| k.doc() == doc)
        .filter_map(|(k, e)| e.live(py).map(|live| (*k, live)))
        .collect()
}

#[cfg(feature = "test-hooks")]
pub(crate) fn size() -> usize {
    TABLE.lock().as_ref().map_or(0, |m| m.len())
}
