use std::cell::UnsafeCell;
use std::cmp::Ordering as Cmp;
use std::fmt;
use std::num::NonZeroU32;
use std::ops::Deref;
use std::ptr::null_mut;
#[cfg(unix)]
use std::sync::atomic::AtomicU8;
use std::sync::atomic::{AtomicBool, AtomicPtr, AtomicU32, AtomicU64, AtomicUsize, Ordering};

use super::atoms;
use super::conform::is_ncname;
use super::ns;
use crate::error::{Error, Result};

/// A name. The generated vocabulary is a static table found by perfect hash; any other name is
/// interned while something holds it and freed with its last holder. One id per live string, so
/// equality and hashing are by id, and the value stays four bytes (`Option<Atom>` too): node
/// storage is sized for it (`node_storage_is_compact`).
///
/// Ids below [`DYN_BASE`] are vocabulary indexes plus one, which need no accounting; the others
/// are `DYN_BASE` plus a slot of the dynamic table, whose entry counts its holders.
#[derive(PartialEq, Eq, Hash)]
pub struct Atom(NonZeroU32);

const DYN_BASE: u32 = 1 << 31;

/// Dynamic entries live in segments of `DYN_SEG0 << k` entries that are never moved, so
/// reading a held name needs no lock. Everything else about the table is under `LOCK`, a
/// self-contained spinlock guarded by `pthread_atfork` (no parking-table lock that `fork()`
/// could strand).
const DYN_SEG0: usize = 64;
const DYN_SEGS: usize = 26;

struct Entry {
    ptr: AtomicPtr<u8>,
    len: AtomicUsize,
    holders: AtomicU32,
    next: AtomicU32,
    hash: AtomicU64,
}

static DYN: [AtomicPtr<Entry>; DYN_SEGS] = [const { AtomicPtr::new(null_mut()) }; DYN_SEGS];
static LOCK: AtomicBool = AtomicBool::new(false);

struct Table {
    heads: Vec<u32>,
    free: Vec<u32>,
    issued: u32,
    live: usize,
    /// Live names per segment: an empty segment is given back.
    segment_live: [u32; DYN_SEGS],
}

struct Locked(UnsafeCell<Table>);

// SAFETY: the table is only touched while `LOCK` is held.
unsafe impl Sync for Locked {}

static TABLE: Locked = Locked(UnsafeCell::new(Table {
    heads: Vec::new(),
    free: Vec::new(),
    issued: 0,
    live: 0,
    segment_live: [0; DYN_SEGS],
}));

struct InternGuard;

impl InternGuard {
    fn acquire() -> Self {
        while LOCK
            .compare_exchange_weak(false, true, Ordering::Acquire, Ordering::Relaxed)
            .is_err()
        {
            while LOCK.load(Ordering::Relaxed) {
                std::hint::spin_loop();
            }
        }
        InternGuard
    }

    fn table(&mut self) -> &mut Table {
        // SAFETY: the guard proves `LOCK` is held, which serializes every access.
        unsafe { &mut *TABLE.0.get() }
    }
}

impl Drop for InternGuard {
    fn drop(&mut self) {
        LOCK.store(false, Ordering::Release);
    }
}

#[cfg(unix)]
const FORK_UNREGISTERED: u8 = 0;
#[cfg(unix)]
const FORK_REGISTERING: u8 = 1;
#[cfg(unix)]
const FORK_REGISTERED: u8 = 2;
#[cfg(unix)]
static ATFORK_STATE: AtomicU8 = AtomicU8::new(FORK_UNREGISTERED);

#[cfg(unix)]
unsafe extern "C" {
    fn pthread_atfork(
        prepare: Option<unsafe extern "C" fn()>,
        parent: Option<unsafe extern "C" fn()>,
        child: Option<unsafe extern "C" fn()>,
    ) -> i32;
}

#[cfg(unix)]
unsafe extern "C" fn atfork_prepare() {
    std::mem::forget(InternGuard::acquire());
}

#[cfg(unix)]
unsafe extern "C" fn atfork_unlock() {
    LOCK.store(false, Ordering::Release);
}

/// A fork between a last release's decrement and its unlink leaves a name with no holders linked
/// in the child, with no thread to finish the release: the child frees such names before it
/// runs anything. The forking thread's `atfork_prepare` still holds the lock.
#[cfg(unix)]
unsafe extern "C" fn atfork_child() {
    // SAFETY: `atfork_prepare` took `LOCK` and nothing else runs in the child yet.
    let table = unsafe { &mut *TABLE.0.get() };
    sweep_unheld(table);
    LOCK.store(false, Ordering::Release);
}

/// Frees every linked name nothing holds. Called with the table locked.
fn sweep_unheld(table: &mut Table) {
    if table.heads.is_empty() {
        return;
    }
    for slot in 0..table.issued {
        let Some(e) = dyn_entry_opt(slot as usize) else {
            continue;
        };
        if e.ptr.load(Ordering::Acquire).is_null() || e.holders.load(Ordering::Acquire) != 0 {
            continue;
        }
        let mask = table.heads.len() - 1;
        let bucket = e.hash.load(Ordering::Relaxed) as usize & mask;
        let next = e.next.load(Ordering::Relaxed);
        if table.heads[bucket] == slot + 1 {
            table.heads[bucket] = next;
        } else {
            let mut at = table.heads[bucket];
            while at != 0 {
                let prev = dyn_entry(at as usize - 1, false);
                let after = prev.next.load(Ordering::Relaxed);
                if after == slot + 1 {
                    prev.next.store(next, Ordering::Relaxed);
                    break;
                }
                at = after;
            }
        }
        let ptr = e.ptr.swap(null_mut(), Ordering::AcqRel);
        let len = e.len.swap(0, Ordering::Relaxed);
        // SAFETY: the `Box<str>` leaked by `intern_dynamic`, held by nothing.
        drop(unsafe { Box::from_raw(std::ptr::slice_from_raw_parts_mut(ptr, len) as *mut str) });
        table.free.push(slot);
        table.live -= 1;
        LIVE_DYNAMIC.store(table.live, Ordering::Release);
        segment_gave(table, slot);
    }
}

/// Whether the fork handlers are installed.
#[cfg(all(unix, test))]
pub(super) fn fork_handlers_installed() -> bool {
    ATFORK_STATE.load(Ordering::Acquire) == FORK_REGISTERED
}

/// Register the `pthread_atfork` guard for the dynamic name table. Safe to call repeatedly.
pub fn ensure_fork_safe() {
    try_ensure_fork_safe().expect("cannot register the XML name table fork handlers");
}

/// Register the fork handlers before permitting any dynamic names, reporting OS refusal.
pub fn try_ensure_fork_safe() -> std::io::Result<()> {
    #[cfg(unix)]
    {
        loop {
            match ATFORK_STATE.load(Ordering::Acquire) {
                FORK_REGISTERED => return Ok(()),
                FORK_REGISTERING => wait_for_fork_registration(&ATFORK_STATE),
                _ => {}
            }
            if ATFORK_STATE
                .compare_exchange(
                    FORK_UNREGISTERED,
                    FORK_REGISTERING,
                    Ordering::AcqRel,
                    Ordering::Acquire,
                )
                .is_err()
            {
                continue;
            }
            // SAFETY: the handlers only take and release `LOCK` and free unheld names.
            let rc = unsafe {
                pthread_atfork(
                    Some(atfork_prepare),
                    Some(atfork_unlock),
                    Some(atfork_child),
                )
            };
            if rc == 0 {
                ATFORK_STATE.store(FORK_REGISTERED, Ordering::Release);
                return Ok(());
            }
            ATFORK_STATE.store(FORK_UNREGISTERED, Ordering::Release);
            return Err(std::io::Error::from_raw_os_error(rc));
        }
    }
    #[cfg(not(unix))]
    Ok(())
}

#[cfg(unix)]
fn wait_for_fork_registration(state: &AtomicU8) {
    // Both success and refusal end the in-flight attempt. A later caller can retry refusal.
    while state.load(Ordering::Acquire) == FORK_REGISTERING {
        std::hint::spin_loop();
    }
}

fn dyn_locate(k: usize) -> (usize, usize) {
    let x = k / DYN_SEG0 + 1;
    let seg = (usize::BITS - 1 - x.leading_zeros()) as usize;
    (seg, k - DYN_SEG0 * ((1 << seg) - 1))
}

/// The entry of slot `k`; `grow` allocates its segment (under `LOCK`) when it is missing.
fn dyn_entry(k: usize, grow: bool) -> &'static Entry {
    let (seg, off) = dyn_locate(k);
    let mut base = DYN[seg].load(Ordering::Acquire);
    if base.is_null() {
        assert!(grow, "a held atom names an allocated segment");
        let made: Box<[Entry]> = (0..DYN_SEG0 << seg)
            .map(|_| Entry {
                ptr: AtomicPtr::new(null_mut()),
                len: AtomicUsize::new(0),
                holders: AtomicU32::new(0),
                next: AtomicU32::new(0),
                hash: AtomicU64::new(0),
            })
            .collect();
        base = Box::leak(made).as_mut_ptr();
        DYN[seg].store(base, Ordering::Release);
    }
    // SAFETY: `base` points to `DYN_SEG0 << seg` initialized entries and is never freed.
    unsafe { &*base.add(off) }
}

/// The entry of slot `k` if its segment is allocated.
fn dyn_entry_opt(k: usize) -> Option<&'static Entry> {
    let (seg, off) = dyn_locate(k);
    let base = DYN[seg].load(Ordering::Acquire);
    // SAFETY: a non-null `base` points to `DYN_SEG0 << seg` initialized entries.
    (!base.is_null()).then(|| unsafe { &*base.add(off) })
}

/// Books one more live name in `slot`'s segment.
fn segment_took(table: &mut Table, slot: u32) {
    table.segment_live[dyn_locate(slot as usize).0] += 1;
}

/// Books the end of the name in `slot`; a segment left with none is freed (the first stays), the
/// slots it held leave the free list, and a table with no live name starts over. No holder can
/// read a freed segment: it has no live name.
fn segment_gave(table: &mut Table, slot: u32) {
    let seg = dyn_locate(slot as usize).0;
    table.segment_live[seg] -= 1;
    if table.segment_live[seg] == 0 && seg > 0 {
        let first = (DYN_SEG0 * ((1usize << seg) - 1)) as u32;
        let last = first + (DYN_SEG0 << seg) as u32;
        table.free.retain(|&k| k < first || k >= last);
        let base = DYN[seg].swap(null_mut(), Ordering::AcqRel);
        if !base.is_null() {
            // SAFETY: the boxed slice leaked by `dyn_entry` with this pointer and length; nothing
            // reads it (no live name) and the table lock is held.
            drop(unsafe {
                Box::from_raw(std::ptr::slice_from_raw_parts_mut(base, DYN_SEG0 << seg))
            });
        }
    }
    if table.live == 0 {
        // Nothing is live: numbering starts over, and what the peak grew is given back.
        table.issued = 0;
        table.free.clear();
        if table.free.capacity() > 1024 {
            table.free = Vec::new();
        }
        if table.heads.len() > 1024 {
            table.heads = vec![0; 1024];
        }
    }
}

fn entry_text(e: &Entry) -> &str {
    let ptr = e.ptr.load(Ordering::Acquire);
    let len = e.len.load(Ordering::Relaxed);
    assert!(!ptr.is_null(), "a held atom has its text");
    // SAFETY: `ptr` is a leaked UTF-8 string of `len` bytes, freed only after its last holder.
    unsafe { std::str::from_utf8_unchecked(std::slice::from_raw_parts(ptr, len)) }
}

/// How many dynamic names are live, as of the last change under the table lock: a lookup that
/// finds none has nothing to look through, and takes no lock.
static LIVE_DYNAMIC: AtomicUsize = AtomicUsize::new(0);

fn lookup_dynamic(s: &str) -> Option<Atom> {
    if LIVE_DYNAMIC.load(Ordering::Acquire) == 0 {
        return None;
    }
    let hash = name_hash(s.as_bytes());
    let mut guard = InternGuard::acquire();
    let table = guard.table();
    if table.heads.is_empty() {
        return None;
    }
    let mut at = table.heads[hash as usize & (table.heads.len() - 1)];
    while at != 0 {
        let e = dyn_entry(at as usize - 1, false);
        if e.hash.load(Ordering::Relaxed) == hash && entry_text(e) == s {
            hold(e);
            return Some(Atom(
                NonZeroU32::new(DYN_BASE + at - 1).expect("dynamic ids are not zero"),
            ));
        }
        at = e.next.load(Ordering::Relaxed);
    }
    None
}

fn intern_dynamic(s: &str) -> Atom {
    intern_after_fork_registration(s, try_ensure_fork_safe())
        .expect("cannot register the XML name table fork handlers")
}

fn intern_after_fork_registration(
    s: &str,
    registered: std::io::Result<()>,
) -> std::io::Result<Atom> {
    registered.map(|()| intern_registered(s))
}

fn intern_registered(s: &str) -> Atom {
    let hash = name_hash(s.as_bytes());
    let mut guard = InternGuard::acquire();
    let table = guard.table();
    if table.heads.is_empty() {
        table.heads = vec![0; 1024];
    }
    let mask = table.heads.len() - 1;
    let mut at = table.heads[hash as usize & mask];
    while at != 0 {
        let e = dyn_entry(at as usize - 1, false);
        if e.hash.load(Ordering::Relaxed) == hash && entry_text(e) == s {
            hold(e);
            return Atom(NonZeroU32::new(DYN_BASE + at - 1).expect("dynamic ids are not zero"));
        }
        at = e.next.load(Ordering::Relaxed);
    }
    let slot = table.free.pop().unwrap_or_else(|| {
        let slot = table.issued;
        assert!(slot < DYN_BASE - 1, "too many live XML names");
        table.issued += 1;
        slot
    });
    let e = dyn_entry(slot as usize, true);
    segment_took(table, slot);
    let text: Box<str> = s.into();
    e.len.store(text.len(), Ordering::Relaxed);
    e.ptr
        .store(Box::into_raw(text).cast::<u8>(), Ordering::Release);
    e.hash.store(hash, Ordering::Relaxed);
    e.holders.store(1, Ordering::Release);
    let bucket = hash as usize & mask;
    e.next.store(table.heads[bucket], Ordering::Relaxed);
    table.heads[bucket] = slot + 1;
    table.live += 1;
    LIVE_DYNAMIC.store(table.live, Ordering::Release);
    if table.live > table.heads.len() {
        let mut heads = vec![0u32; table.heads.len() * 2];
        let mask = heads.len() - 1;
        for k in 0..table.issued {
            let Some(e) = dyn_entry_opt(k as usize) else {
                continue;
            };
            if e.ptr.load(Ordering::Relaxed).is_null() {
                continue;
            }
            let bucket = e.hash.load(Ordering::Relaxed) as usize & mask;
            e.next.store(heads[bucket], Ordering::Relaxed);
            heads[bucket] = k + 1;
        }
        table.heads = heads;
    }
    Atom(NonZeroU32::new(DYN_BASE + slot).expect("dynamic ids are not zero"))
}

/// The count a name stops counting at: two billion holders do not happen, but a count that
/// wrapped to zero would free text a holder still reads, so a name that reaches the ceiling
/// stays in the table until the process ends (neither `hold` nor `release_dynamic` moves it).
const HOLDERS_CEILING: u32 = u32::MAX;

fn hold(e: &Entry) {
    let _ = e
        .holders
        .fetch_update(Ordering::AcqRel, Ordering::Relaxed, |n| {
            (n != HOLDERS_CEILING).then(|| n + 1)
        });
}

fn release_dynamic(slot: u32) {
    let e = dyn_entry(slot as usize, false);
    let before = e
        .holders
        .fetch_update(Ordering::AcqRel, Ordering::Relaxed, |n| {
            (n != HOLDERS_CEILING).then(|| n - 1)
        });
    if before != Ok(1) {
        return;
    }
    let mut guard = InternGuard::acquire();
    // A lookup may have taken the name back between the last release and this lock, and a
    // release that followed it may have freed the entry, and its segment, first: the entry is
    // asked for again under the lock.
    let Some(e) = dyn_entry_opt(slot as usize) else {
        return;
    };
    if e.holders.load(Ordering::Acquire) != 0 || e.ptr.load(Ordering::Acquire).is_null() {
        return;
    }
    let table = guard.table();
    let mask = table.heads.len() - 1;
    let bucket = e.hash.load(Ordering::Relaxed) as usize & mask;
    let next = e.next.load(Ordering::Relaxed);
    if table.heads[bucket] == slot + 1 {
        table.heads[bucket] = next;
    } else {
        let mut at = table.heads[bucket];
        while at != 0 {
            let prev = dyn_entry(at as usize - 1, false);
            let after = prev.next.load(Ordering::Relaxed);
            if after == slot + 1 {
                prev.next.store(next, Ordering::Relaxed);
                break;
            }
            at = after;
        }
    }
    let ptr = e.ptr.swap(null_mut(), Ordering::AcqRel);
    let len = e.len.swap(0, Ordering::Relaxed);
    // SAFETY: `ptr` and `len` are the `Box<str>` leaked by `intern_dynamic`, and nothing holds it.
    drop(unsafe { Box::from_raw(std::ptr::slice_from_raw_parts_mut(ptr, len) as *mut str) });
    table.free.push(slot);
    table.live -= 1;
    LIVE_DYNAMIC.store(table.live, Ordering::Release);
    segment_gave(table, slot);
}

/// Names alive in the dynamic table.
#[cfg(test)]
pub(super) fn live_dynamic_names() -> usize {
    InternGuard::acquire().table().live
}

/// Whether some holder keeps `s` in the dynamic table.
#[cfg(test)]
pub(super) fn is_held(s: &str) -> bool {
    let hash = name_hash(s.as_bytes());
    let mut guard = InternGuard::acquire();
    let table = guard.table();
    if table.heads.is_empty() {
        return false;
    }
    let mut at = table.heads[hash as usize & (table.heads.len() - 1)];
    while at != 0 {
        let e = dyn_entry(at as usize - 1, false);
        if e.hash.load(Ordering::Relaxed) == hash && entry_text(e) == s {
            return true;
        }
        at = e.next.load(Ordering::Relaxed);
    }
    false
}

impl Clone for Atom {
    #[inline]
    fn clone(&self) -> Atom {
        let raw = self.0.get();
        if raw >= DYN_BASE {
            hold(dyn_entry((raw - DYN_BASE) as usize, false));
        }
        Atom(self.0)
    }
}

impl Drop for Atom {
    #[inline]
    fn drop(&mut self) {
        let raw = self.0.get();
        if raw >= DYN_BASE {
            release_dynamic(raw - DYN_BASE);
        }
    }
}

/// Shared with `scripts/gen_atoms.py`, which builds the table with the same function.
#[inline]
pub(super) fn name_hash(b: &[u8]) -> u64 {
    const K0: u64 = 0x9E37_79B9_7F4A_7C15;
    const K1: u64 = 0x517C_C1B7_2722_0A95;
    let mut h = (b.len() as u64).wrapping_mul(K0);
    let (chunks, rest) = b.as_chunks::<8>();
    for c in chunks {
        h = (h.rotate_left(5) ^ u64::from_le_bytes(*c)).wrapping_mul(K1);
    }
    if !rest.is_empty() {
        let mut w = [0u8; 8];
        w[..rest.len()].copy_from_slice(rest);
        h = (h.rotate_left(5) ^ u64::from_le_bytes(w)).wrapping_mul(K1);
    }
    h ^= h >> 32;
    h = h.wrapping_mul(K0);
    h ^ (h >> 29)
}

#[inline]
fn static_lookup(b: &[u8]) -> Option<u32> {
    let h = name_hash(b);
    let d = atoms::DISP[((h >> 40) % atoms::BUCKETS as u64) as usize] as u64;
    let mut x = (h ^ d.wrapping_mul(0xC2B2_AE3D_27D4_EB4F)).wrapping_mul(0xFF51_AFD7_ED55_8CCD);
    x ^= x >> 33;
    let i = atoms::SLOTS[(x % atoms::SLOTS_N as u64) as usize];
    (i != u16::MAX && atoms::NAMES[i as usize].as_bytes() == b).then_some(i as u32)
}

impl Atom {
    pub(super) const EMPTY: Atom = Atom::from_static(atoms::ID_EMPTY);
    pub(super) const COMMENT: Atom = Atom::from_static(atoms::ID_COMMENT);
    pub(super) const XML: Atom = Atom::from_static(atoms::ID_XML);
    pub(super) const XML_NS: Atom = Atom::from_static(atoms::ID_XML_NS);

    pub(super) const fn from_static(i: u32) -> Self {
        match NonZeroU32::new(i + 1) {
            Some(id) => Atom(id),
            None => panic!("vocabulary index overflow"),
        }
    }

    pub fn new(s: &str) -> Atom {
        Self::from_bytes(s.as_bytes()).unwrap_or_else(|| intern_dynamic(s))
    }

    /// The atom of `s` when it is a vocabulary name or some holder keeps it, and `None` for a name
    /// no document carries: a read of an attribute by an unseen name creates no entry.
    pub fn lookup(s: &str) -> Option<Atom> {
        Self::from_bytes(s.as_bytes()).or_else(|| lookup_dynamic(s))
    }

    #[inline]
    pub(super) fn from_bytes(b: &[u8]) -> Option<Atom> {
        static_lookup(b).map(Atom::from_static)
    }

    #[inline]
    pub fn as_str(&self) -> &str {
        let raw = self.0.get();
        if raw < DYN_BASE {
            atoms::NAMES[raw as usize - 1]
        } else {
            entry_text(dyn_entry((raw - DYN_BASE) as usize, false))
        }
    }

    pub(crate) fn static_index(&self) -> Option<u32> {
        let raw = self.0.get();
        (raw < DYN_BASE).then(|| raw - 1)
    }
}

impl Default for Atom {
    fn default() -> Atom {
        Atom::EMPTY
    }
}

impl PartialOrd for Atom {
    fn partial_cmp(&self, other: &Self) -> Option<Cmp> {
        Some(self.cmp(other))
    }
}

impl Ord for Atom {
    fn cmp(&self, other: &Self) -> Cmp {
        self.as_str().cmp(other.as_str())
    }
}

impl Deref for Atom {
    type Target = str;
    fn deref(&self) -> &str {
        self.as_str()
    }
}

impl fmt::Debug for Atom {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Debug::fmt(self.as_str(), f)
    }
}

impl fmt::Display for Atom {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// A namespace URI (never empty).
#[derive(Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Debug)]
pub struct Ns(Atom);

impl Ns {
    pub fn new(uri: &str) -> Option<Ns> {
        (!uri.is_empty()).then(|| Ns(Atom::new(uri)))
    }

    pub(crate) fn from_atom(a: Atom) -> Ns {
        Ns(a)
    }

    pub fn uri(&self) -> &str {
        self.0.as_str()
    }

    pub fn atom(&self) -> Atom {
        self.0.clone()
    }

    pub(crate) fn atom_ref(&self) -> &Atom {
        &self.0
    }
}

/// The vocabulary indexes of a name's namespace (`u32::MAX` for none) and local name; only
/// [`QName::static_key`] makes one, so every key names something.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub struct VocabKey(u32, u32);

impl VocabKey {
    pub fn clark(self) -> String {
        let local = atoms::NAMES[self.1 as usize];
        if self.0 == u32::MAX {
            local.to_owned()
        } else {
            format!("{{{}}}{local}", atoms::NAMES[self.0 as usize])
        }
    }
}

#[derive(Clone, Default, PartialEq, Eq, Hash, PartialOrd, Ord, Debug)]
pub struct QName {
    ns: Option<Ns>,
    local: Atom,
}

/// The namespace and local part of `{ns}local`, as lxml splits a tag.
fn split_clark(s: &str) -> Result<(&str, &str)> {
    match s.strip_prefix('{') {
        Some(rest) => {
            let end = rest
                .find('}')
                .ok_or_else(|| Error::Value("Invalid tag name".into()))?;
            let local = &rest[end + 1..];
            if local.is_empty() {
                return Err(Error::Value("Empty tag name".into()));
            }
            Ok((&rest[..end], local))
        }
        None if s.is_empty() => Err(Error::Value("Empty tag name".into())),
        None => Ok(("", s)),
    }
}

impl QName {
    pub fn new(ns: Option<Ns>, local: Atom) -> QName {
        QName { ns, local }
    }

    pub fn from_parts(ns: Option<&str>, local: &str) -> QName {
        QName {
            ns: ns.and_then(Ns::new),
            local: Atom::new(local),
        }
    }

    /// The namespace without cloning it.
    pub fn ns_ref(&self) -> Option<&Ns> {
        self.ns.as_ref()
    }

    /// The local name without cloning it.
    pub fn local_ref(&self) -> &Atom {
        &self.local
    }

    pub fn ns(&self) -> Option<Ns> {
        self.ns.clone()
    }

    /// The vocabulary indexes of the namespace (`u32::MAX` for none) and the local name, when
    /// both are vocabulary names: a key for what is the same name in every document.
    pub fn static_key(&self) -> Option<VocabKey> {
        let ns = match &self.ns {
            None => u32::MAX,
            Some(ns) => ns.atom_ref().static_index()?,
        };
        Some(VocabKey(ns, self.local.static_index()?))
    }

    pub fn local(&self) -> Atom {
        self.local.clone()
    }

    pub fn clark(&self) -> String {
        match &self.ns {
            Some(ns) => format!("{{{}}}{}", ns.uri(), self.local.as_str()),
            None => self.local.as_str().to_owned(),
        }
    }

    /// Parse `{uri}local` or `local` with lxml's tag validation and messages.
    pub fn try_from_clark(s: &str) -> Result<QName> {
        let (ns, local) = split_clark(s)?;
        if !is_ncname(local) {
            return Err(Error::Value(format!("Invalid tag name {}", py_repr(local))));
        }
        Ok(QName::from_parts(Some(ns), local))
    }

    /// A Clark name as lxml takes an attribute's: it must be XML text whose braces close, and
    /// the inner `Err` holds a local part no attribute can have, which a read finds absent.
    pub fn attribute_from_clark(s: &str) -> Result<std::result::Result<QName, &str>> {
        super::tree::check_str(s)?;
        let (ns, local) = split_clark(s)?;
        Ok(if is_ncname(local) {
            Ok(QName::from_parts(Some(ns), local))
        } else {
            Err(local)
        })
    }

    /// [`QName::attribute_from_clark`] for a read: the name an attribute would have, or `None`
    /// when no attribute of any document can (a local part that is no name, or a name nothing
    /// holds). It interns nothing.
    pub fn attribute_probe(s: &str) -> Result<Option<QName>> {
        super::tree::check_str(s)?;
        let (ns, local) = split_clark(s)?;
        if !is_ncname(local) {
            return Ok(None);
        }
        let ns = if ns.is_empty() {
            None
        } else {
            let Some(atom) = Atom::lookup(ns) else {
                return Ok(None);
            };
            Some(Ns::from_atom(atom))
        };
        Ok(Atom::lookup(local).map(|local| QName { ns, local }))
    }

    /// The error of a write under a local part [`QName::attribute_from_clark`] refuses.
    pub fn invalid_attribute_name(local: &str) -> Error {
        Error::Value(format!("Invalid attribute name {}", py_repr(local)))
    }

    /// Upstream `qn("p:sp")`: resolve a prefixed tag against the upstream prefix table.
    pub fn from_prefixed(tag: &str) -> Result<QName> {
        let mut parts = tag.split(':');
        let (Some(pfx), Some(local), None) = (parts.next(), parts.next(), parts.next()) else {
            let n = tag.split(':').count();
            return Err(Error::Value(if n < 2 {
                format!("not enough values to unpack (expected 2, got {n})")
            } else {
                "too many values to unpack (expected 2)".into()
            }));
        };
        let uri = ns::uri_for_prefix(pfx).ok_or_else(|| Error::Key(py_repr(pfx)))?;
        Ok(QName::from_parts(Some(uri), local))
    }
}

impl fmt::Display for QName {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.clark())
    }
}

pub(crate) fn py_repr(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(s.len() + 2);
    out.push(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 || c as u32 == 0x7f => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// `qn!("p:sp")` — a cached [`QName`] for an upstream-prefixed tag; panics on an unknown prefix.
#[macro_export]
macro_rules! qn {
    ($tag:literal) => {{
        static Q: ::std::sync::OnceLock<$crate::xml::QName> = ::std::sync::OnceLock::new();
        Q.get_or_init(|| {
            $crate::xml::QName::from_prefixed($tag).expect(concat!("qn!: bad tag ", $tag))
        })
        .clone()
    }};
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn qn_resolves_every_upstream_prefix() {
        assert_eq!(ns::NSMAP.len(), 26);
        for &(pfx, uri) in ns::NSMAP {
            let q = QName::from_prefixed(&format!("{pfx}:x")).unwrap();
            assert_eq!(q.clark(), format!("{{{uri}}}x"));
            assert_eq!(ns::prefix_for_uri(uri), Some(pfx));
        }
        assert_eq!(
            crate::qn!("p:sp").clark(),
            "{http://schemas.openxmlformats.org/presentationml/2006/main}sp"
        );
        assert_eq!(crate::qn!("a:t"), QName::from_prefixed("a:t").unwrap());
        assert!(matches!(QName::from_prefixed("mc:x"), Err(Error::Key(k)) if k == "'mc'"));
        assert!(matches!(QName::from_prefixed("x"), Err(Error::Value(_))));
        assert!(matches!(
            QName::from_prefixed("a:b:c"),
            Err(Error::Value(_))
        ));
    }

    #[test]
    fn try_from_clark_errors() {
        let q = QName::try_from_clark("{u}a").unwrap();
        assert_eq!(
            (q.ns().as_ref().map(|n| n.uri()), q.local().as_str()),
            (Some("u"), "a")
        );
        assert_eq!(QName::try_from_clark("{}a").unwrap().ns(), None);
        assert_eq!(QName::try_from_clark("é").unwrap().clark(), "é");
        let cases = [
            ("{u}", "Empty tag name"),
            ("", "Empty tag name"),
            ("{u", "Invalid tag name"),
            ("a:b", "Invalid tag name 'a:b'"),
            ("{u}a:b", "Invalid tag name 'a:b'"),
            ("a b", "Invalid tag name 'a b'"),
            ("1a", "Invalid tag name '1a'"),
            ("{u}1", "Invalid tag name '1'"),
            ("a}", "Invalid tag name 'a}'"),
        ];
        for (input, msg) in cases {
            match QName::try_from_clark(input) {
                Err(Error::Value(m)) => assert_eq!(m, msg, "{input:?}"),
                other => panic!("{input:?}: {other:?}"),
            }
        }
    }

    #[test]
    fn an_attribute_name_no_attribute_can_have_is_not_an_error() {
        for (input, local) in [("a:b", "a:b"), ("{u}bad name", "bad name"), ("a}", "a}")] {
            assert_eq!(QName::attribute_from_clark(input).unwrap(), Err(local));
        }
        assert!(QName::attribute_from_clark("{u}a").unwrap().is_ok());
        for refused in ["", "{u}", "{u", "x\0", "{u\0}a"] {
            assert!(QName::attribute_from_clark(refused).is_err(), "{refused:?}");
        }
    }

    #[test]
    fn atoms_intern() {
        let a = Atom::new("sp");
        let b = Atom::new(&String::from("sp"));
        assert_eq!(a, b);
        assert!(std::ptr::eq(a.as_str(), b.as_str()));
        assert_ne!(a, Atom::new("sp2"));
        let c = Atom::new("t30b001_interned_pair_6e12");
        let d = Atom::new(&String::from("t30b001_interned_pair_6e12"));
        assert_eq!(c, d);
        assert!(std::ptr::eq(c.as_str(), d.as_str()));
    }

    #[test]
    fn t30b_001_a_name_lives_exactly_as_long_as_its_holders() {
        let name = "t30b001_holders_6e12";
        assert!(!is_held(name));
        let first = Atom::new(name);
        let second = first.clone();
        let third = Atom::new(name);
        assert!(is_held(name));
        drop(first);
        drop(third);
        assert!(is_held(name), "one holder is left");
        assert_eq!(second.as_str(), name);
        drop(second);
        assert!(!is_held(name));
        // The slot is reused, and the new holder sees its own text.
        let again = Atom::new("t30b001_holders_again_6e12");
        assert_eq!(again.as_str(), "t30b001_holders_again_6e12");
    }

    #[test]
    fn t30b_001_discarded_document_names_are_not_globally_retained() {
        let name = "t30b001_unique_success_attribute_6e12";
        {
            let xml = format!("<r {name}='v'/>");
            let doc = super::super::Document::parse(xml.as_bytes()).unwrap();
            assert_eq!(doc.attrs(doc.root()).unwrap().len(), 1);
            assert!(is_held(name));
        }
        assert!(!is_held(name));
    }

    #[test]
    fn t30b_001_failed_parse_names_are_not_globally_retained() {
        let name = "t30b001_unique_failed_attribute_6e12";
        let xml = format!("<r {name}='v'><unclosed>");
        assert!(super::super::Document::parse(xml.as_bytes()).is_err());
        assert!(!is_held(name));
    }

    #[test]
    fn t30b_001_namespace_ownership_follows_document_clones_and_pins() {
        let uri = "urn:t30b:owned-namespace:6e12";
        let xml = format!("<p:root xmlns:p='{uri}'/>");
        let doc = super::super::Document::parse(xml.as_bytes()).unwrap();
        let pin = doc.pin(doc.root()).unwrap();
        let cloned = doc.clone();
        drop(doc);
        drop(cloned);
        drop(pin);
        assert!(!is_held(uri));
    }

    #[test]
    fn t30b_001_reclaimed_subtree_releases_namespace_owners_in_live_document() {
        let uri = "urn:t30b:reclaimed-declaration:6e12";
        let xml = format!("<r><p:child xmlns:p='{uri}'/></r>");
        let mut doc = super::super::Document::parse(xml.as_bytes()).unwrap();
        let child = doc.children(doc.root()).unwrap().next().unwrap();
        doc.remove(child).unwrap();
        doc.reclaim();
        assert!(!is_held(uri));
        assert_eq!(doc.name(doc.root()).unwrap().local().as_str(), "r");
    }

    #[test]
    fn t30b_001_adopted_node_name_outlives_source_and_releases_with_owners() {
        let name = "t30b001_adopted_element_6e12";
        let xml = format!("<r><{name}/></r>");
        let mut src = super::super::Document::parse(xml.as_bytes()).unwrap();
        let child = src.children(src.root()).unwrap().next().unwrap();
        let pin = src.pin(child).unwrap();
        let mut dst = super::super::Document::parse(b"<destination/>").unwrap();
        let moved = super::super::adopt(&mut dst, &mut src, child, &mut |_, _| {}).unwrap();
        drop(src);
        assert_eq!(dst.name(moved).unwrap().local().as_str(), name);
        assert_eq!(pin.node(), moved);
        drop(dst);
        drop(pin);
        assert!(!is_held(name));
    }

    #[test]
    fn t30b_001_missing_attribute_lookup_releases_query_name() {
        let name = "t30b001_missing_query_attribute_6e12";
        let doc = super::super::Document::parse(b"<r/>").unwrap();
        {
            let query = QName::from_parts(None, name);
            assert!(is_held(name));
            assert!(doc.attr(doc.root(), &query).unwrap().is_none());
        }
        assert!(!is_held(name));
        assert_eq!(doc.name(doc.root()).unwrap().local().as_str(), "r");
    }

    #[test]
    fn t30b_001_xpath_namespace_validation_releases_mapping_names() {
        let uri = "urn:t30b:query-namespace:6e12";
        let doc = super::super::Document::parse(b"<r/>").unwrap();
        {
            let map = super::super::NsMap::from_pairs([(Some("t30bquery"), uri)]);
            assert!(is_held(uri));
            assert!(super::super::xpath(&doc, doc.root(), "count(.)", &map).is_ok());
        }
        assert!(!is_held(uri));
        assert_eq!(doc.name(doc.root()).unwrap().local().as_str(), "r");
    }

    #[test]
    fn static_names_keep_generated_ids() {
        assert_eq!(Atom::new("sp").static_index(), static_lookup(b"sp"));
    }

    #[test]
    fn vocabulary_is_static() {
        for (i, &s) in super::super::atoms::NAMES.iter().enumerate() {
            let a = Atom::new(s);
            assert_eq!(a.as_str(), s);
            assert_eq!(a.static_index(), Some(i as u32), "{s:?}");
        }
        for s in ["sp", "txBody", "", "comment", ns::XML_NS] {
            assert!(Atom::new(s).static_index().is_some(), "{s:?}");
        }
        assert_eq!(Atom::new("no-such-ooxml-name-x1").static_index(), None);
    }

    #[test]
    fn dynamic_names_compare_equal_across_threads() {
        let names: Vec<String> = (0..300).map(|i| format!("dyn-{i}-q")).collect();
        let runs: Vec<Vec<Atom>> = std::thread::scope(|s| {
            let hs: Vec<_> = (0..4)
                .map(|_| s.spawn(|| names.iter().map(|n| Atom::new(n)).collect::<Vec<_>>()))
                .collect();
            hs.into_iter().map(|h| h.join().unwrap()).collect()
        });
        for r in &runs[1..] {
            assert_eq!(r, &runs[0]);
        }
        for (a, n) in runs[0].iter().zip(&names) {
            assert_eq!(a.as_str(), n);
            assert_eq!(a.static_index(), None);
        }
    }

    #[test]
    fn concurrent_dynamic_names_preserve_value_equality() {
        let names: Vec<String> = (0..6000).map(|i| format!("grow-{i}")).collect();
        let runs: Vec<Vec<Atom>> = std::thread::scope(|s| {
            let hs: Vec<_> = (0..4)
                .map(|t| {
                    let names = &names;
                    s.spawn(move || {
                        let mut v: Vec<Atom> = (0..names.len())
                            .map(|i| Atom::new(&names[(i + t * 1500) % names.len()]))
                            .collect();
                        v.rotate_right(t * 1500);
                        v
                    })
                })
                .collect();
            hs.into_iter().map(|h| h.join().unwrap()).collect()
        });
        for r in &runs[1..] {
            assert_eq!(r, &runs[0]);
        }
        for (a, n) in runs[0].iter().zip(&names) {
            assert_eq!(a.as_str(), n);
        }
    }

    #[test]
    fn atoms_order_by_text() {
        let mut v = [Atom::new("zz-dyn"), Atom::new("a"), Atom::new("sp")];
        v.sort();
        let s: Vec<&str> = v.iter().map(|a| a.as_str()).collect();
        assert_eq!(s, ["a", "sp", "zz-dyn"]);
    }

    #[test]
    fn dynamic_names_release_after_cross_thread_owners() {
        let names: Vec<String> = (0..2000)
            .map(|i| {
                if i % 2 == 0 {
                    format!("t30b001_lk{i}")
                } else {
                    format!("t30b001_a-name-longer-than-the-cache-key-{i}")
                }
            })
            .collect();
        let first: Vec<Atom> = names.iter().map(|n| Atom::new(n)).collect();
        std::thread::scope(|s| {
            let hs: Vec<_> = (0..4)
                .map(|_| s.spawn(|| names.iter().map(|n| Atom::new(n)).collect::<Vec<Atom>>()))
                .collect();
            for h in hs {
                assert_eq!(h.join().unwrap(), first);
            }
        });
        assert!(names.iter().all(|n| is_held(n)));
        drop(first);
        assert!(names.iter().all(|n| !is_held(n)));
    }

    #[test]
    fn concurrent_holders_and_releases_of_one_name_never_lose_it() {
        let name = "t30b001_contended_name_6e12";
        let anchor = Atom::new(name);
        std::thread::scope(|s| {
            for _ in 0..4 {
                s.spawn(|| {
                    for _ in 0..20_000 {
                        let a = Atom::new(name);
                        assert_eq!(a.as_str(), name);
                        drop(a.clone());
                    }
                });
            }
        });
        assert_eq!(anchor.as_str(), name);
        drop(anchor);
        assert!(!is_held(name));
    }

    #[test]
    fn churning_unique_names_leaves_none_of_them_behind() {
        for i in 0..20_000 {
            let name = format!("t30b001_churn_{i:06}");
            let atom = Atom::new(&name);
            assert_eq!(atom.as_str(), name);
            if i % 997 == 0 {
                assert!(is_held(&name));
            }
        }
        assert!(
            (0..20_000)
                .step_by(997)
                .all(|i| !is_held(&format!("t30b001_churn_{i:06}")))
        );
        assert!(live_dynamic_names() < 1_000_000);
    }

    /// Test hook: a name's holder count, set directly.
    fn set_holders(atom: &Atom, n: u32) {
        let raw = atom.0.get();
        dyn_entry((raw - DYN_BASE) as usize, false)
            .holders
            .store(n, Ordering::SeqCst);
    }

    fn holders(atom: &Atom) -> u32 {
        let raw = atom.0.get();
        dyn_entry((raw - DYN_BASE) as usize, false)
            .holders
            .load(Ordering::SeqCst)
    }

    #[test]
    fn t30b_xa_04_a_holder_count_at_the_ceiling_does_not_wrap() {
        let name = "t30b_xa04_ceiling_name";
        let atom = Atom::new(name);
        set_holders(&atom, u32::MAX - 1);
        let first = atom.clone();
        assert_eq!(holders(&atom), u32::MAX);
        let second = atom.clone();
        let third = Atom::new(name);
        assert_eq!(
            holders(&atom),
            u32::MAX,
            "an increment at the ceiling wrapped"
        );
        drop((first, second, third));
        assert_eq!(holders(&atom), u32::MAX, "a decrement left the ceiling");
        drop(atom);
        assert!(is_held(name), "text freed while the count was pinned");
    }

    #[cfg(unix)]
    #[test]
    fn t30b_xa_05_the_first_dynamic_name_installs_the_fork_handlers() {
        let _ = Atom::new("t30b_xa05_first_dynamic_name");
        assert!(fork_handlers_installed());
    }

    #[cfg(unix)]
    #[test]
    fn a_dynamic_name_is_not_interned_after_fork_registration_refusal() {
        let name = "an_unregistered_dynamic_name";
        let registration = Err(std::io::Error::from_raw_os_error(libc::ENOMEM));
        let error = intern_after_fork_registration(name, registration).unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::ENOMEM));
        assert!(!is_held(name));
    }

    #[cfg(unix)]
    #[test]
    fn a_fork_registration_waiter_returns_after_refusal() {
        use std::sync::mpsc;
        use std::time::Duration;

        // A waiter can first read the state just after a refused registration resets it.
        let state = AtomicU8::new(FORK_UNREGISTERED);
        std::thread::scope(|scope| {
            let (send, receive) = mpsc::channel();
            let shared = &state;
            let worker = scope.spawn(move || {
                wait_for_fork_registration(shared);
                send.send(()).unwrap();
            });
            let finished = receive.recv_timeout(Duration::from_secs(2));
            // Release the worker even if it is waiting for success, then report the failure.
            state.store(FORK_REGISTERED, Ordering::Release);
            worker.join().unwrap();
            assert!(finished.is_ok(), "waiter kept spinning after refusal");
        });
    }

    #[test]
    fn t30b_xa_05_a_name_left_unheld_by_an_interrupted_release_is_swept() {
        let name = "t30b_xa05_interrupted_release";
        let atom = Atom::new(name);
        // The state a fork between a last release's decrement and its unlink leaves behind.
        set_holders(&atom, 0);
        std::mem::forget(atom);
        assert!(is_held(name));
        let mut guard = InternGuard::acquire();
        sweep_unheld(guard.table());
        drop(guard);
        assert!(!is_held(name));
    }

    #[test]
    fn unknown_name_retention_is_bounded_per_name() {
        const N: usize = if cfg!(miri) { 200 } else { 20_000 };
        let names: Vec<String> = (0..N).map(|i| format!("retained-name-{i:06}")).collect();
        let before = super::super::counting::live();
        let held: Vec<Atom> = names.iter().map(|n| Atom::new(n)).collect();
        let per_name = (super::super::counting::live() - before) as f64 / N as f64;
        assert!(
            per_name <= 128.0,
            "{per_name:.1} B retained per unique name"
        );
        drop(held);
    }
}
