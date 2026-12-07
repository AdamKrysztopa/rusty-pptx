//! When removed elements and unowned parts are freed: a package is swept once no running call
//! can hold one of its node or part ids.
//!
//! A part id is had from a lock too, or from what a Python object keeps ([`crate::lease`],
//! [`crate::element::Loc`]), whose accessors record the package as they hand the id out.
//!
//! The binding passes node ids from one lock entry to the next without a pin, across Python code
//! it calls and across thread switches, so a sweep under such a call could free a node it still
//! names. A call gets an id two ways only: from the documents of a package it locks
//! ([`Handle`]'s methods, the only ways to a package), or from a pin
//! ([`PinGuard::node`](rusty_pptx_core::xml::PinGuard::node), which clippy refuses outside the
//! few places that record the package, hold its lock, or keep the pin beside the id). A lock,
//! and an id taken out of its pin, record the package against the thread ([`holds`]) until its
//! outermost entry ends. Every entry holds a
//! [`Reentry`](crate::kit::recursion::Reentry) until its body, locals and arguments are dropped
//! (`crates/guard-check`), and what Python objects keep is pinned or never read through
//! ([`StoredId`](crate::kit::gc::StoredId)). So a package no running entry has recorded has no
//! unpinned id outside its arenas. A sweep runs under the GIL and calls no Python.
//!
//! The records change only with the GIL held (a guard takes the interpreter's recursion units,
//! and the build script refuses a free-threaded interpreter), which orders the threads: plain
//! loads and stores keep a locked instruction out of every Python call.

use std::cell::Cell;
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicPtr, AtomicU64, AtomicUsize, Ordering};

use parking_lot::Mutex;

use crate::handle::{Handle, Swept, WeakHandle};

/// Packages one thread records by key; a call that reaches more holds every package.
const TRACKED: usize = 8;

/// What one thread's running calls hold. Records are never freed: a thread that ends leaves its
/// record to the next one, and the list can be read without a lock, in a forked child too.
struct Thread {
    /// Entries running, one inside the other.
    depth: AtomicUsize,
    /// Keys recorded in `keys`; above `TRACKED`, every package.
    held: AtomicUsize,
    keys: [AtomicU64; TRACKED],
    unused: AtomicBool,
    next: AtomicPtr<Thread>,
}

static THREADS: AtomicPtr<Thread> = AtomicPtr::new(ptr::null_mut());
static DUE: AtomicBool = AtomicBool::new(false);
static PENDING: Mutex<Vec<WeakHandle>> = Mutex::new(Vec::new());

thread_local! {
    /// This thread's record; no destructor, so a forked child and a dying thread can read it.
    static MINE: Cell<*const Thread> = const { Cell::new(ptr::null()) };
    static LEAVING: Leaving = const { Leaving };
}

/// Hands the thread's record on when the thread ends.
struct Leaving;

impl Drop for Leaving {
    fn drop(&mut self) {
        if let Some(thread) = mine() {
            MINE.set(ptr::null());
            thread.unused.store(true, Ordering::Release);
        }
    }
}

fn threads() -> impl Iterator<Item = &'static Thread> {
    let mut next = THREADS.load(Ordering::Acquire);
    std::iter::from_fn(move || {
        // SAFETY: a record is leaked when it is made and never freed.
        let thread = unsafe { next.as_ref() }?;
        next = thread.next.load(Ordering::Acquire);
        Some(thread)
    })
}

#[inline]
fn mine() -> Option<&'static Thread> {
    // SAFETY: as in `threads`.
    unsafe { MINE.get().as_ref() }
}

/// A record for this thread: one a dead thread left, or a new one. The GIL is held.
#[cold]
fn claim() -> &'static Thread {
    let thread = threads()
        .find(|t| t.unused.load(Ordering::Acquire))
        .unwrap_or_else(|| {
            let new = Box::leak(Box::new(Thread {
                depth: AtomicUsize::new(0),
                held: AtomicUsize::new(0),
                keys: Default::default(),
                unused: AtomicBool::new(false),
                next: AtomicPtr::new(THREADS.load(Ordering::Relaxed)),
            }));
            THREADS.store(new, Ordering::Release);
            new
        });
    // A thread ended in the middle of a call leaves its counts behind.
    thread.depth.store(0, Ordering::Relaxed);
    thread.held.store(0, Ordering::Relaxed);
    thread.unused.store(false, Ordering::Relaxed);
    MINE.set(thread);
    // A thread already past its destructors keeps the record: it is never handed on.
    let _ = LEAVING.try_with(|_| ());
    thread
}

/// In a forked child only the thread that forked is left: the others' calls will never end, and
/// their ids are never used again. Its own calls go on, and keep what they hold.
#[cfg(unix)]
pub(crate) fn watch_forks() -> std::io::Result<()> {
    static STATUS: std::sync::OnceLock<i32> = std::sync::OnceLock::new();
    extern "C" fn in_child() {
        let survivor = MINE.get();
        for thread in threads().filter(|t| !ptr::eq(*t, survivor)) {
            thread.depth.store(0, Ordering::Relaxed);
            thread.held.store(0, Ordering::Relaxed);
            thread.unused.store(true, Ordering::Relaxed);
        }
    }
    crate::handle::register_fork_child(&STATUS, in_child)
}

#[cfg(not(unix))]
pub(crate) fn watch_forks() -> std::io::Result<()> {
    Ok(())
}

/// Called with the GIL held.
#[inline]
pub(crate) fn entered() {
    let thread = mine().unwrap_or_else(claim);
    let depth = thread.depth.load(Ordering::Relaxed);
    thread.depth.store(depth + 1, Ordering::Relaxed);
}

/// Called with the GIL held, after the entry's own values are gone.
#[inline]
pub(crate) fn left() {
    let Some(thread) = mine() else {
        return;
    };
    let depth = thread.depth.load(Ordering::Relaxed) - 1;
    thread.depth.store(depth, Ordering::Relaxed);
    if depth == 0 {
        crate::answer::clear();
        thread.held.store(0, Ordering::Relaxed);
        if DUE.load(Ordering::Relaxed) {
            sweep();
        }
    }
}

/// The running call may hold node ids of the package `key`, until the thread's outermost entry
/// ends. Called with the GIL held, before the id is had.
#[inline]
pub(crate) fn holds(key: u64) {
    let Some(thread) = mine() else {
        return;
    };
    let held = thread.held.load(Ordering::Relaxed);
    let recorded = thread.keys.iter().take(held);
    if held > TRACKED
        || recorded
            .into_iter()
            .any(|k| k.load(Ordering::Relaxed) == key)
    {
        return;
    }
    if let Some(free) = thread.keys.get(held) {
        free.store(key, Ordering::Relaxed);
    }
    thread.held.store(held + 1, Ordering::Relaxed);
}

/// Some running call may hold node ids of the package `key`.
fn is_held(key: u64) -> bool {
    threads().any(|thread| {
        if thread.unused.load(Ordering::Acquire) {
            return false;
        }
        let held = thread.held.load(Ordering::Relaxed);
        thread.depth.load(Ordering::Relaxed) > 0
            && (held > TRACKED
                || thread
                    .keys
                    .iter()
                    .take(held)
                    .any(|k| k.load(Ordering::Relaxed) == key))
    })
}

/// `handle`'s package has something to free: a write left a document with enough removed, or a
/// part or its package lost an owner.
pub(crate) fn due(handle: &Handle) {
    queue(handle);
    DUE.store(true, Ordering::Relaxed);
}

fn queue(handle: &Handle) {
    let mut pending = PENDING.lock();
    if !pending.iter().any(|h| h.key() == handle.key()) {
        pending.push(handle.downgrade());
    }
}

/// A tree a sweep left for its pins has lost the last one. Takes no lock and needs no
/// interpreter; the package is already queued.
pub(crate) fn unpinned() {
    DUE.store(true, Ordering::Relaxed);
}

/// Sweeps the due packages nothing holds; the rest stay due.
#[cold]
fn sweep() {
    if std::thread::panicking() {
        return;
    }
    // Cleared first, so that an `unpinned` from a thread without the interpreter, during the
    // sweep, is not lost.
    DUE.store(false, Ordering::Relaxed);
    let pending = std::mem::take(&mut *PENDING.lock());
    let mut kept = Vec::new();
    let mut again = false;
    for weak in pending {
        let Some(handle) = weak.upgrade() else {
            continue;
        };
        if is_held(handle.key()) {
            again = true;
        } else {
            match handle.reclaim() {
                Swept::Done => continue,
                Swept::Locked => again = true,
                Swept::Waiting => {}
            }
        }
        kept.push(weak);
    }
    if again {
        DUE.store(true, Ordering::Relaxed);
    }
    // Nothing was added meanwhile: the sweep runs no Python and keeps the GIL.
    let none = std::mem::replace(&mut *PENDING.lock(), kept);
    drop(none);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_dead_thread_no_longer_holds_packages() {
        for held in [1, TRACKED + 1] {
            std::thread::spawn(move || {
                // Model a call whose guard never runs, then let thread-local cleanup run.
                entered();
                for key in 1..=held as u64 {
                    holds(key);
                }
                assert!(is_held(1));
                assert_eq!(is_held(100), held > TRACKED);
            })
            .join()
            .unwrap();

            assert!(!is_held(1), "an exited thread still holds its package");
            assert!(!is_held(100), "an exited thread still holds all packages");
        }
    }
}
