//! The one `Package` behind every Python object of a presentation, and the lock rules:
//! closures under the lock get no Python token, waiting for the lock releases the GIL, and
//! two-package operations lock in `key` order.

use std::any::Any;
use std::cell::Cell;
use std::panic::{self, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, OnceLock, Weak};
use std::time::Duration;

use parking_lot::{Mutex, MutexGuard};
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use rustc_hash::FxHashMap;
use rusty_pptx_core::error::{Error, Result};
use rusty_pptx_core::opc::{Blob, Package};
use rusty_pptx_core::xml::take_reclaim_due;

use crate::errors::to_py_err;
use crate::streams::SharedDeflate;

pub const LOCK_HELD: &str =
    "cannot use any rusty_pptx package from Python while a package lock is held";
pub const POISONED: &str = "the package is unusable: a Rust panic interrupted a change to it";

static NEXT_KEY: AtomicU64 = AtomicU64::new(1);

/// Incremented in every forked child, so a lock taken before the fork can be told apart.
static FORK_GEN: AtomicU64 = AtomicU64::new(0);

#[cfg(feature = "test-hooks")]
static T30B_UNMARKED: AtomicBool = AtomicBool::new(false);

/// Hold a package lock before publishing its generation, to exercise the fork race.
#[cfg(feature = "test-hooks")]
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _t30b_hold_unmarked(py: Python<'_>, element: &Bound<'_, crate::element::Element>) {
    let handle = element.get().loc().handle;
    py.detach(move || {
        let admission = handle.admission();
        let _guard = handle.shared.pkg.lock();
        T30B_UNMARKED.store(true, Ordering::SeqCst);
        std::thread::sleep(Duration::from_millis(300));
        handle.mark();
        drop(admission);
        T30B_UNMARKED.store(false, Ordering::SeqCst);
    });
}

#[cfg(feature = "test-hooks")]
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _t30b_unmarked_active() -> bool {
    T30B_UNMARKED.load(Ordering::SeqCst)
}

#[cfg(feature = "test-hooks")]
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _t30b_reclaim_status(element: &Bound<'_, crate::element::Element>) -> &'static str {
    match element.get().loc().handle.reclaim() {
        Swept::Done => "done",
        Swept::Locked => "locked",
        Swept::Waiting => "waiting",
    }
}

#[cfg(unix)]
pub(crate) fn watch_forks() -> std::io::Result<()> {
    static STATUS: OnceLock<i32> = OnceLock::new();
    extern "C" fn in_child() {
        FORK_GEN.fetch_add(1, Ordering::SeqCst);
    }
    register_fork_child(&STATUS, in_child)
}

#[cfg(not(unix))]
pub(crate) fn watch_forks() -> std::io::Result<()> {
    Ok(())
}

#[cfg(unix)]
pub(crate) fn register_fork_child(
    status: &OnceLock<i32>,
    in_child: extern "C" fn(),
) -> std::io::Result<()> {
    registration_result(status, || {
        // SAFETY: the callback has static lifetime and performs only fork-safe operations.
        unsafe { libc::pthread_atfork(None, None, Some(in_child)) }
    })
}

#[cfg(unix)]
fn registration_result(
    status: &OnceLock<i32>,
    register: impl FnOnce() -> i32,
) -> std::io::Result<()> {
    match *status.get_or_init(register) {
        0 => Ok(()),
        code => Err(std::io::Error::from_raw_os_error(code)),
    }
}

#[cfg(all(unix, test))]
#[test]
fn a_refused_fork_handler_is_never_reported_as_registered() {
    let status = OnceLock::new();
    let first = registration_result(&status, || libc::ENOMEM).unwrap_err();
    let repeated =
        registration_result(&status, || panic!("registration was already attempted")).unwrap_err();
    assert_eq!(first.raw_os_error(), Some(libc::ENOMEM));
    assert_eq!(repeated.raw_os_error(), first.raw_os_error());
}

thread_local! {
    static HELD: Cell<u32> = const { Cell::new(0) };
}

/// An attribute error whose target remains pinned until the interpreter can wrap it.
pub(crate) struct DeferredAttributeError {
    attr: String,
    loc: crate::loc::Loc,
    pin: rusty_pptx_core::xml::PinGuard,
    reused: bool,
}

impl std::fmt::Debug for DeferredAttributeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("DeferredAttributeError")
            .field("attr", &self.attr)
            .finish_non_exhaustive()
    }
}

impl std::fmt::Display for DeferredAttributeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "element has no writable attribute {}", self.attr)
    }
}

impl std::error::Error for DeferredAttributeError {}

impl DeferredAttributeError {
    pub(crate) fn into_py(self, py: Python<'_>) -> PyErr {
        match crate::element::wrap_from_pin(py, self.loc, self.pin, self.reused) {
            Ok(target) => crate::errors::no_element_attribute(py, &self.attr, Some(&target)),
            Err(error) => error,
        }
    }
}

/// Marks the current thread as holding a package lock until dropped, unwinding included.
struct Held;

impl Held {
    fn enter() -> Held {
        HELD.with(|h| h.set(h.get() + 1));
        Held
    }
}

impl Drop for Held {
    fn drop(&mut self) {
        HELD.with(|h| h.set(h.get() - 1));
    }
}

/// `Err` when this thread holds a package lock. A closure under the lock gets no `Python`
/// token, but `Python::attach` could still reach Python; every entry point checks this, so
/// re-entering a package (or locking a second one) from inside a closure raises instead of
/// deadlocking.
pub fn ensure_unlocked() -> PyResult<()> {
    if HELD.with(Cell::get) == 0 {
        Ok(())
    } else {
        Err(PyRuntimeError::new_err(LOCK_HELD))
    }
}

type DeflateKey = (usize, usize);

#[derive(Default, crate::kit::NoRefs)]
struct DeflateCache {
    generation: u64,
    entries: FxHashMap<DeflateKey, Weak<SharedDeflate>>,
}

#[derive(crate::kit::NoRefs)]
struct Shared {
    pkg: Mutex<Package>,
    large_writes: Mutex<DeflateCache>,
    /// Write closures entered; a save re-serializes its remaining members once this moves.
    writes: AtomicU64,
    /// `FORK_GEN` when the lock was last taken.
    taken_in: AtomicU64,
    /// The newest `FORK_GEN` for which a lock inherited from a vanished thread was released.
    freed_in: AtomicU64,
    /// Child-generation and count of lock attempts not yet marked.
    admitting: AtomicU64,
    poisoned: OnceLock<String>,
    /// The package's Python object is gone: the next sweep keeps its pinned trees only.
    closing: AtomicBool,
}

/// A compressed payload unregisters itself when the last writer releases it.
pub(crate) struct DeflateRegistration {
    owner: Weak<Shared>,
    generation: u64,
    key: DeflateKey,
}

impl DeflateRegistration {
    pub(crate) fn remove(&self, active: &SharedDeflate) {
        let Some(owner) = self.owner.upgrade() else {
            return;
        };
        let mut cache = owner.large_writes.lock();
        // A writer may have replaced this entry after its strong count reached zero.
        let removed = if cache.generation == self.generation
            && cache
                .entries
                .get(&self.key)
                .is_some_and(|entry| std::ptr::eq(entry.as_ptr(), active))
        {
            cache.entries.remove(&self.key)
        } else {
            None
        };
        drop(cache);
        drop(removed);
    }
}

struct Admission<'a> {
    counter: &'a AtomicU64,
    epoch: u64,
}

impl Drop for Admission<'_> {
    fn drop(&mut self) {
        let _ = self
            .counter
            .fetch_update(Ordering::SeqCst, Ordering::SeqCst, |old| {
                (old >> 32 == self.epoch >> 32 && old as u32 != 0).then(|| old - 1)
            });
    }
}

#[derive(Clone, crate::kit::NoRefs)]
pub struct Handle {
    shared: Arc<Shared>,
    key: u64,
}

/// A handle that does not keep its package alive.
#[derive(Clone)]
pub struct WeakHandle {
    shared: std::sync::Weak<Shared>,
    key: u64,
}

impl WeakHandle {
    pub fn key(&self) -> u64 {
        self.key
    }

    pub fn upgrade(&self) -> Option<Handle> {
        self.shared.upgrade().map(|shared| Handle {
            shared,
            key: self.key,
        })
    }
}

/// What a sweep of a package leaves to do.
pub(crate) enum Swept {
    Done,
    /// The lock is taken; the package stays due.
    Locked,
    /// A tree waits for its last pin to go ([`crate::reclaim::unpinned`]).
    Waiting,
}

/// Both packages of a two-package operation, in the caller's argument order.
pub enum Pair<'a> {
    Same(&'a mut Package),
    Two(&'a mut Package, &'a mut Package),
}

fn panic_text(payload: &(dyn Any + Send)) -> String {
    payload
        .downcast_ref::<&str>()
        .map(|s| (*s).to_owned())
        .or_else(|| payload.downcast_ref::<String>().cloned())
        .unwrap_or_default()
}

/// The digit limit as the interpreter has it now, taken while this thread holds the package lock
/// and the interpreter, so a conversion under the lock sees the limit of that moment.
fn refresh_limit(py: Python<'_>) -> Result<()> {
    crate::convert::sync_int_digit_limit(py)
        .map(drop)
        .map_err(|e| Error::External(Box::new(e)))
}

/// The interpreter's current digit limit, for a caller outside a package lock.
pub(crate) fn current_digit_limit(py: Python<'_>) -> PyResult<usize> {
    crate::convert::sync_int_digit_limit(py)
}

/// `refresh_limit` for a thread that waited for the lock with the interpreter detached.
fn refresh_limit_attaching() -> Result<()> {
    Python::attach(refresh_limit)
}

impl Handle {
    pub fn new(pkg: Package) -> Handle {
        Handle {
            shared: Arc::new(Shared {
                pkg: Mutex::new(pkg),
                large_writes: Mutex::new(DeflateCache::default()),
                writes: AtomicU64::new(0),
                taken_in: AtomicU64::new(0),
                freed_in: AtomicU64::new(0),
                admitting: AtomicU64::new(0),
                poisoned: OnceLock::new(),
                closing: AtomicBool::new(false),
            }),
            key: NEXT_KEY.fetch_add(1, Ordering::Relaxed),
        }
    }

    pub fn key(&self) -> u64 {
        self.key
    }

    /// The cache is touched with the GIL held and runs no Python while locked. A child process
    /// never waits for a compression started in its parent.
    pub(crate) fn deflate_for_write(&self, _py: Python<'_>, source: Blob) -> Arc<SharedDeflate> {
        let generation = FORK_GEN.load(Ordering::SeqCst);
        let key = (source.as_ptr() as usize, source.len());
        let mut cache = self.shared.large_writes.lock();
        let inherited = (cache.generation != generation).then(|| {
            std::mem::replace(
                &mut *cache,
                DeflateCache {
                    generation,
                    entries: FxHashMap::default(),
                },
            )
        });
        let (active, replaced) =
            if let Some(active) = cache.entries.get(&key).and_then(Weak::upgrade) {
                (active, None)
            } else {
                let registration = DeflateRegistration {
                    owner: Arc::downgrade(&self.shared),
                    generation,
                    key,
                };
                let active = Arc::new(SharedDeflate::new(source, registration));
                let replaced = cache.entries.insert(key, Arc::downgrade(&active));
                (active, replaced)
            };
        drop(cache);
        drop(replaced);
        drop(inherited);
        active
    }

    #[cfg(feature = "test-hooks")]
    pub(crate) fn deflate_entries(&self) -> usize {
        self.shared.large_writes.lock().entries.len()
    }

    pub fn downgrade(&self) -> WeakHandle {
        WeakHandle {
            shared: Arc::downgrade(&self.shared),
            key: self.key,
        }
    }

    pub fn writes(&self) -> u64 {
        self.shared.writes.load(Ordering::SeqCst)
    }

    /// Frees the parts nothing owns and what the package's due documents no longer reach (see
    /// [`crate::reclaim`], which calls it only when no running call holds the package). It
    /// changes no saved byte, so it counts as no write.
    pub(crate) fn reclaim(&self) -> Swept {
        if self.shared.poisoned.get().is_some() {
            return Swept::Done;
        }
        let Some(mut pkg) = self.try_marked() else {
            // A lock taken before a fork is never released, so it is neither waited for nor
            // retried.
            let stale = self.stale_lock();
            return if stale { Swept::Done } else { Swept::Locked };
        };
        let swept = panic::catch_unwind(AssertUnwindSafe(|| {
            if self.shared.closing.swap(false, Ordering::SeqCst) {
                pkg.close();
            }
            let waiting = pkg.release_unowned(crate::reclaim::unpinned);
            pkg.reclaim_elements();
            waiting
        }));
        let waiting = swept.map(|waiting| if waiting { Swept::Waiting } else { Swept::Done });
        waiting.unwrap_or_else(|payload| {
            self.poison(&*payload);
            Swept::Done
        })
    }

    /// The package's Python object is going away; called with the interpreter held.
    pub(crate) fn close(&self) {
        self.shared.closing.store(true, Ordering::SeqCst);
        crate::reclaim::due(self);
    }

    /// `f`, a write, then a note to [`crate::reclaim`] when it left a document due for a sweep.
    /// The note is made with the GIL held, so a fork cannot find its list locked.
    fn noting<R>(handles: &[&Handle], f: impl FnOnce() -> R) -> R {
        take_reclaim_due();
        let out = f();
        if take_reclaim_due() {
            handles.iter().for_each(|h| crate::reclaim::due(h));
        }
        out
    }

    pub fn read<R: Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&Package) -> Result<R> + Send,
    ) -> PyResult<R> {
        let mut f = Some(f);
        let mut out = None;
        self.read_dyn(py, &mut |pkg| {
            let f = f
                .take()
                .ok_or_else(|| Error::Runtime("a locked operation ran twice".into()))?;
            out = Some(f(pkg)?);
            Ok(())
        })?;
        Ok(out.expect("locked operation completed without value"))
    }

    pub fn write<R: Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&mut Package) -> Result<R> + Send,
    ) -> PyResult<R> {
        let mut f = Some(f);
        let mut out = None;
        self.write_dyn(py, &mut |pkg| {
            let f = f
                .take()
                .ok_or_else(|| Error::Runtime("a locked operation ran twice".into()))?;
            out = Some(f(pkg)?);
            Ok(())
        })?;
        Ok(out.expect("locked operation completed without value"))
    }

    /// Inline fast-path read for the non-generic helpers in `element.rs`: keeps the package-lock
    /// check and `f` in one frame, delegating contention to the cold out-of-line path.
    #[inline]
    pub(crate) fn read_fast(
        &self,
        py: Python<'_>,
        plain: bool,
        mut f: impl FnMut(&Package) -> Result<()> + Send,
    ) -> PyResult<()> {
        self.usable()?;
        crate::reclaim::holds(self.key);
        let Some(pkg) = self.try_marked() else {
            return self
                .locked_contended(py, false, &mut |pkg| f(pkg))
                .map_err(|e| to_py_err(py, e));
        };
        stats::fast();
        let out = self.intact().and_then(|()| {
            let _held = Held::enter();
            if !plain {
                refresh_limit(py)?;
            }
            f(&pkg)
        });
        drop(pkg);
        out.map_err(|e| to_py_err(py, e))
    }

    /// Inline fast-path write for the non-generic helpers in `element.rs`.
    #[inline]
    pub(crate) fn write_fast(
        &self,
        py: Python<'_>,
        mut f: impl FnMut(&mut Package) -> Result<()> + Send,
    ) -> PyResult<()> {
        self.usable()?;
        crate::reclaim::holds(self.key);
        Handle::noting(&[self], || match self.try_marked() {
            Some(mut pkg) => {
                stats::fast();
                self.intact().and_then(|()| {
                    let _held = Held::enter();
                    refresh_limit(py)?;
                    self.run_dyn(true, &mut pkg, &mut f)
                })
            }
            None => self.locked_contended(py, true, &mut f),
        })
        .map_err(|e| to_py_err(py, e))
    }

    /// Non-generic entry for [`Handle::read`], keeping monomorphized lock paths out of every caller.
    pub(crate) fn read_dyn(
        &self,
        py: Python<'_>,
        f: &mut (dyn FnMut(&Package) -> Result<()> + Send),
    ) -> PyResult<()> {
        self.locked_dyn(py, false, &mut |pkg| f(pkg))
    }

    /// Non-generic entry for [`Handle::write`].
    pub(crate) fn write_dyn(
        &self,
        py: Python<'_>,
        f: &mut (dyn FnMut(&mut Package) -> Result<()> + Send),
    ) -> PyResult<()> {
        self.locked_dyn(py, true, f)
    }

    /// `read` for a closure that converts no text to an integer, so the interpreter's digit limit
    /// is not fetched (a Python call) when the lock is free.
    pub fn read_plain<R: Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&Package) -> Result<R> + Send,
    ) -> PyResult<R> {
        let mut f = Some(f);
        let mut out = None;
        self.read_plain_dyn(py, &mut |pkg| {
            let f = f
                .take()
                .ok_or_else(|| Error::Runtime("a locked operation ran twice".into()))?;
            out = Some(f(pkg)?);
            Ok(())
        })?;
        Ok(out.expect("locked operation completed without value"))
    }

    /// Non-generic entry for [`Handle::read_plain`].
    pub(crate) fn read_plain_dyn(
        &self,
        py: Python<'_>,
        f: &mut (dyn FnMut(&Package) -> Result<()> + Send),
    ) -> PyResult<()> {
        self.usable()?;
        crate::reclaim::holds(self.key);
        let Some(pkg) = self.try_marked() else {
            return self.read_dyn(py, f);
        };
        stats::fast();
        let out = self.intact().and_then(|()| {
            let _held = Held::enter();
            f(&pkg)
        });
        drop(pkg);
        out.map_err(|e| to_py_err(py, e))
    }

    /// For long operations (save, bulk edits): always runs with the GIL released.
    pub fn read_detached<R: Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&Package) -> Result<R> + Send,
    ) -> PyResult<R> {
        self.usable()?;
        crate::reclaim::holds(self.key);
        stats::detached();
        py.detach(|| {
            let pkg = self.wait()?;
            self.intact()?;
            let _held = Held::enter();
            refresh_limit_attaching()?;
            f(&pkg)
        })
        .map_err(|e| to_py_err(py, e))
    }

    fn poison_text(&self) -> Option<String> {
        self.shared
            .poisoned
            .get()
            .map(|msg| format!("{POISONED} ({msg})"))
    }

    fn usable(&self) -> PyResult<()> {
        ensure_unlocked()?;
        match self.poison_text() {
            Some(text) => Err(PyRuntimeError::new_err(text)),
            None => Ok(()),
        }
    }

    /// `usable()` again, once the lock is held: a thread that waited for the lock may have
    /// been behind the one that panicked.
    fn intact(&self) -> Result<()> {
        match self.poison_text() {
            Some(text) => Err(Error::Runtime(text)),
            None => Ok(()),
        }
    }

    fn mark(&self) {
        self.shared
            .taken_in
            .store(FORK_GEN.load(Ordering::SeqCst), Ordering::SeqCst);
    }

    /// Announce a child-process acquisition before the mutex can become visibly locked.
    fn admission(&self) -> Option<Admission<'_>> {
        let generation = FORK_GEN.load(Ordering::SeqCst);
        if generation == 0 {
            return None;
        }
        let epoch = (generation as u32 as u64) << 32;
        self.shared
            .admitting
            .fetch_update(Ordering::SeqCst, Ordering::SeqCst, |old| {
                let count = if old >> 32 == epoch >> 32 {
                    old as u32
                } else {
                    0
                };
                count.checked_add(1).map(|n| epoch | u64::from(n))
            })
            .expect("too many concurrent lock acquisitions");
        Some(Admission {
            counter: &self.shared.admitting,
            epoch,
        })
    }

    fn try_marked(&self) -> Option<MutexGuard<'_, Package>> {
        let admission = self.admission();
        let guard = self.shared.pkg.try_lock();
        if guard.is_some() {
            self.mark();
        }
        drop(admission);
        guard
    }

    fn stale_lock(&self) -> bool {
        let generation = FORK_GEN.load(Ordering::SeqCst);
        let epoch = (generation as u32 as u64) << 32;
        let active = || {
            let value = self.shared.admitting.load(Ordering::SeqCst);
            value >> 32 == epoch >> 32 && value as u32 != 0
        };
        generation != 0
            && !active()
            && self.shared.taken_in.load(Ordering::SeqCst) < generation
            && !active()
            && self.shared.taken_in.load(Ordering::SeqCst) < generation
    }

    /// Releases a lock that a thread which does not exist in this forked child took before the
    /// fork, as `python-pptx` has none to hold. One caller per fork generation does it, and only
    /// while the lock still reads as inherited, so a lock a thread of the child has since taken
    /// is never released from under it.
    fn free_inherited_lock(&self) {
        let generation = FORK_GEN.load(Ordering::SeqCst);
        let seen = self.shared.freed_in.load(Ordering::SeqCst);
        if seen >= generation
            || !self.stale_lock()
            || self
                .shared
                .freed_in
                .compare_exchange(seen, generation, Ordering::SeqCst, Ordering::SeqCst)
                .is_err()
        {
            return;
        }
        // SAFETY: the lock was taken before the fork, its holder was another thread and is gone
        // from this process, and the compare-exchange admits one release per generation. Threads
        // of the parent may have been parked on the lock; they are gone as well, so they are
        // dropped from the wait queue first, which leaves nothing for the release to hand the
        // lock to.
        unsafe {
            let key = std::ptr::from_ref(self.shared.pkg.raw()) as usize;
            parking_lot_core::unpark_all(key, parking_lot_core::UnparkToken(0));
            self.shared.pkg.force_unlock();
        }
    }

    fn poison(&self, payload: &(dyn Any + Send)) {
        let _ = self.shared.poisoned.set(panic_text(payload));
    }

    /// Blocks (the caller has released the GIL) until the lock is free. In a forked child a
    /// lock taken before the fork is never released by its holder, so it is released here
    /// instead of waited on; that takes two observations, because a thread of this process may
    /// have just taken the lock and not yet marked it. A child never parks on the lock, so the
    /// wait queue it inherited is only ever emptied by [`Handle::free_inherited_lock`].
    fn wait(&self) -> Result<MutexGuard<'_, Package>> {
        if FORK_GEN.load(Ordering::SeqCst) == 0 {
            loop {
                if let Some(pkg) = self.shared.pkg.try_lock_for(Duration::from_millis(5)) {
                    self.mark();
                    return Ok(pkg);
                }
            }
        }
        let mut stale = 0;
        loop {
            if let Some(pkg) = self.try_marked() {
                return Ok(pkg);
            }
            if self.stale_lock() {
                stale += 1;
                if stale == 2 {
                    self.free_inherited_lock();
                    stale = 0;
                }
            } else {
                stale = 0;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    /// Preserve the node named by a semantic core error while its package is still locked.
    /// The rare error path scans loaded parts; no interpreter code runs here.
    fn pin_attribute_error(&self, pkg: &Package, error: Error) -> Error {
        let Error::NoElementAttribute {
            attr,
            node: Some(node),
        } = error
        else {
            return error;
        };
        for (part, _) in pkg.parts() {
            if let Ok(doc) = pkg.xml(part)
                && doc.doc_tag() == node.doc()
                && let Ok((pin, reused)) = doc.pin_reuse(node)
            {
                return Error::External(Box::new(DeferredAttributeError {
                    attr,
                    loc: crate::loc::Loc::new(self.clone(), part),
                    pin,
                    reused,
                }));
            }
        }
        Error::NoElementAttribute {
            attr,
            node: Some(node),
        }
    }

    fn run_dyn(
        &self,
        write: bool,
        pkg: &mut Package,
        f: &mut dyn FnMut(&mut Package) -> Result<()>,
    ) -> Result<()> {
        if !write {
            return f(pkg);
        }
        self.shared.writes.fetch_add(1, Ordering::SeqCst);
        panic::catch_unwind(AssertUnwindSafe(|| f(pkg)))
            .unwrap_or_else(|payload| {
                self.poison(&*payload);
                panic::resume_unwind(payload)
            })
            .map_err(|error| self.pin_attribute_error(pkg, error))
    }

    #[cold]
    #[inline(never)]
    fn locked_contended(
        &self,
        py: Python<'_>,
        write: bool,
        f: &mut (dyn FnMut(&mut Package) -> Result<()> + Send),
    ) -> Result<()> {
        stats::contended();
        py.detach(|| {
            let mut pkg = self.wait()?;
            self.intact()?;
            let _held = Held::enter();
            if write {
                // A fork must never copy a package between the steps of a change.
                return Python::attach(|py| {
                    refresh_limit(py)?;
                    self.run_dyn(true, &mut pkg, f)
                });
            }
            refresh_limit_attaching()?;
            self.run_dyn(false, &mut pkg, f)
        })
    }

    fn locked_dyn(
        &self,
        py: Python<'_>,
        write: bool,
        f: &mut (dyn FnMut(&mut Package) -> Result<()> + Send),
    ) -> PyResult<()> {
        self.usable()?;
        crate::reclaim::holds(self.key);
        let mut run = || match self.try_marked() {
            Some(mut pkg) => {
                stats::fast();
                self.intact().and_then(|()| {
                    let _held = Held::enter();
                    refresh_limit(py)?;
                    self.run_dyn(write, &mut pkg, f)
                })
            }
            None => self.locked_contended(py, write, f),
        };
        let out = if write {
            Handle::noting(&[self], run)
        } else {
            run()
        };
        out.map_err(|e| to_py_err(py, e))
    }

    pub fn write_pair<R: Send>(
        py: Python<'_>,
        a: &Handle,
        b: &Handle,
        f: impl FnOnce(Pair<'_>) -> Result<R> + Send,
    ) -> PyResult<R> {
        if Arc::ptr_eq(&a.shared, &b.shared) {
            return a.write(py, |pkg| f(Pair::Same(pkg)));
        }
        a.usable()?;
        b.usable()?;
        crate::reclaim::holds(a.key);
        crate::reclaim::holds(b.key);
        let a_first = a.key < b.key || seam::unordered();
        let (first, second) = if a_first { (a, b) } else { (b, a) };
        let run = move |x: &mut Package, y: &mut Package| {
            for h in [first, second] {
                h.shared.writes.fetch_add(1, Ordering::SeqCst);
            }
            seam::mid_write();
            panic::catch_unwind(AssertUnwindSafe(|| {
                if a_first {
                    f(Pair::Two(&mut *x, &mut *y))
                } else {
                    f(Pair::Two(&mut *y, &mut *x))
                }
            }))
            .unwrap_or_else(|payload| {
                first.poison(&*payload);
                second.poison(&*payload);
                panic::resume_unwind(payload)
            })
            .map_err(|error| {
                let error = first.pin_attribute_error(x, error);
                second.pin_attribute_error(y, error)
            })
        };
        Handle::noting(&[first, second], || {
            if !seam::pausing()
                && let Some(mut x) = first.try_marked()
                && let Some(mut y) = second.try_marked()
            {
                stats::fast();
                let result = first
                    .intact()
                    .and_then(|()| second.intact())
                    .and_then(|()| {
                        let _held = Held::enter();
                        refresh_limit(py)?;
                        run(&mut x, &mut y)
                    });
                drop(y);
                drop(x);
                return result.map_err(|e| to_py_err(py, e));
            }
            stats::contended();
            py.detach(|| {
                let mut x = first.wait()?;
                seam::pause();
                let mut y = second.wait()?;
                first.intact()?;
                second.intact()?;
                let _held = Held::enter();
                Python::attach(|py| {
                    refresh_limit(py)?;
                    run(&mut x, &mut y)
                })
            })
            .map_err(|e| to_py_err(py, e))
        })
    }

    #[cfg(feature = "test-hooks")]
    pub(crate) fn hold(
        &self,
        py: Python<'_>,
        seconds: f64,
        holding: &std::sync::atomic::AtomicBool,
    ) {
        py.detach(|| {
            let _pkg = self.wait().expect("test lock acquisition");
            holding.store(true, Ordering::SeqCst);
            std::thread::sleep(Duration::from_secs_f64(seconds));
            holding.store(false, Ordering::SeqCst);
        });
    }

    /// Holds the lock for `seconds` with the GIL released, then panics inside a write.
    #[cfg(feature = "test-hooks")]
    pub(crate) fn hold_then_panic(
        &self,
        py: Python<'_>,
        seconds: f64,
        holding: &std::sync::atomic::AtomicBool,
    ) {
        py.detach(|| {
            let mut pkg = self.wait().expect("test lock acquisition");
            holding.store(true, Ordering::SeqCst);
            std::thread::sleep(Duration::from_secs_f64(seconds));
            holding.store(false, Ordering::SeqCst);
            let _ = self.run_dyn(true, &mut pkg, &mut |_| panic!("deliberate"));
        });
    }
}

#[cfg(feature = "test-hooks")]
pub(crate) mod stats {
    use std::sync::atomic::{AtomicU64, Ordering::Relaxed};

    pub static FAST: AtomicU64 = AtomicU64::new(0);
    pub static CONTENDED: AtomicU64 = AtomicU64::new(0);
    pub static DETACHED: AtomicU64 = AtomicU64::new(0);

    pub fn fast() {
        FAST.fetch_add(1, Relaxed);
    }
    pub fn contended() {
        CONTENDED.fetch_add(1, Relaxed);
        DETACHED.fetch_add(1, Relaxed);
    }
    pub fn detached() {
        DETACHED.fetch_add(1, Relaxed);
    }
}

#[cfg(not(feature = "test-hooks"))]
mod stats {
    #[inline(always)]
    pub fn fast() {}
    #[inline(always)]
    pub fn contended() {}
    #[inline(always)]
    pub fn detached() {}
}

/// Test seam for the lock-order tests: a pause between the two acquisitions, and a switch
/// that ignores key order (the negative control).
#[cfg(feature = "test-hooks")]
pub(crate) mod seam {
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::Relaxed};

    pub static PAUSE_US: AtomicU64 = AtomicU64::new(0);
    pub static UNORDERED: AtomicBool = AtomicBool::new(false);
    /// 0 off, 1 armed, 2 a two-package write is stopped between its count bump and its change.
    pub static GATE: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);

    pub fn unordered() -> bool {
        UNORDERED.load(Relaxed)
    }
    pub fn pausing() -> bool {
        PAUSE_US.load(Relaxed) > 0
    }
    pub fn pause() {
        let us = PAUSE_US.load(Relaxed);
        if us > 0 {
            std::thread::sleep(std::time::Duration::from_micros(us));
        }
    }
    /// The armed gate holds the first two-package write here until it is opened; the
    /// interpreter is released meanwhile, as a write that waits for a lock has it released.
    pub fn mid_write() {
        if GATE.compare_exchange(1, 2, Relaxed, Relaxed).is_ok() {
            pyo3::Python::attach(|py| {
                py.detach(|| {
                    while GATE.load(Relaxed) == 2 {
                        std::thread::sleep(std::time::Duration::from_millis(1));
                    }
                });
            });
        }
    }
}

#[cfg(not(feature = "test-hooks"))]
mod seam {
    #[inline(always)]
    pub fn unordered() -> bool {
        false
    }
    #[inline(always)]
    pub fn pausing() -> bool {
        false
    }
    #[inline(always)]
    pub fn pause() {}
    #[inline(always)]
    pub fn mid_write() {}
}
