//! Slot allocation, pins and reclamation.
//!
//! A node is live while it is reachable from the document (the parsed root's component or
//! the document-level chain) or while any node of its detached component is pinned. Detached,
//! unpinned components are reclaimed only by [`Document::reclaim`] / [`Document::maybe_reclaim`],
//! so ids held across calls without a pin stay valid until the caller reaches a safe point.
//! [`take_reclaim_due`] tells that caller when a document has gathered enough to be worth it.
//! A reclaimed slot's generation moves on, so an old id reports "stale node" instead of
//! aliasing whatever reuses the slot.

use std::cell::Cell;
use std::fmt;
use std::sync::atomic::{AtomicBool, AtomicU16, AtomicU64, Ordering};

/// `PinCell::tag` of an element whose name is not a registered tag.
const NO_TAG: u16 = u16::MAX;
/// `PinCell::tag` of a node that is no element: the node kinds, which no tag index reaches.
const KIND_COMMENT: u16 = u16::MAX - 1;
const KIND_PI: u16 = u16::MAX - 2;
const KIND_ENTITY: u16 = u16::MAX - 3;
const FIRST_KIND: u16 = KIND_ENTITY;
use std::sync::{Arc, Weak};

use parking_lot::{Mutex, MutexGuard};

use rustc_hash::{FxHashMap, FxHashSet};
use smallvec::SmallVec;

use super::store::Span32;
use super::{Atom, Document, NIL, Node, NodeId, NodeKind, QName, Slot};

/// Detach records that make a sweep due. A removed subtree is held until then: at 1024 and 8192
/// below, adding and removing a chart on one slide held 1.5 MB more than at these.
const MIN_SWEEP: usize = 256;
/// Live nodes that make a sweep due with any record outstanding, so large removed trees do not
/// wait for `MIN_SWEEP` of them.
const MIN_LIVE: usize = 2048;

thread_local! {
    static RECLAIM_DUE: Cell<bool> = const { Cell::new(false) };
}

/// Whether a document detached a node on this thread, since the last call, and is now due for
/// [`Document::maybe_reclaim`].
pub fn take_reclaim_due() -> bool {
    RECLAIM_DUE.replace(false)
}

type PinMap = FxHashMap<NodeId, Cells>;

/// The pins on one node; the usual one needs no allocation of its own.
#[derive(Default)]
enum Cells {
    #[default]
    Empty,
    One(Weak<PinCell>),
    Many(Vec<Weak<PinCell>>),
}

impl Cells {
    fn push(&mut self, cell: Weak<PinCell>) {
        match std::mem::take(self) {
            Cells::Empty => *self = Cells::One(cell),
            Cells::One(first) => *self = Cells::Many(vec![first, cell]),
            Cells::Many(mut all) => {
                all.push(cell);
                *self = Cells::Many(all);
            }
        }
    }

    fn iter(&self) -> std::slice::Iter<'_, Weak<PinCell>> {
        match self {
            Cells::Empty => [].iter(),
            Cells::One(cell) => std::slice::from_ref(cell).iter(),
            Cells::Many(all) => all.iter(),
        }
    }

    fn retain(&mut self, mut keep: impl FnMut(&Weak<PinCell>) -> bool) {
        match self {
            Cells::Empty => {}
            Cells::One(cell) => {
                if !keep(cell) {
                    *self = Cells::Empty;
                }
            }
            Cells::Many(all) => all.retain(|cell| keep(cell)),
        }
    }

    fn is_empty(&self) -> bool {
        match self {
            Cells::Empty => true,
            Cells::One(_) => false,
            Cells::Many(all) => all.is_empty(),
        }
    }

    fn extend(&mut self, cells: impl IntoIterator<Item = Weak<PinCell>>) {
        for cell in cells {
            self.push(cell);
        }
    }

    fn upgrade_any(&self) -> Option<Arc<PinCell>> {
        match self {
            Cells::Empty => None,
            Cells::One(cell) => cell.upgrade(),
            Cells::Many(all) => all.iter().find_map(Weak::upgrade),
        }
    }
}

impl<'a> IntoIterator for &'a Cells {
    type Item = &'a Weak<PinCell>;
    type IntoIter = std::slice::Iter<'a, Weak<PinCell>>;

    fn into_iter(self) -> Self::IntoIter {
        self.iter()
    }
}

/// What a pin keeps alive, besides its node, once the node was adopted by a document: the
/// document's provider hands out the user data (a strong reference to wherever the document
/// lives), so a holder that only has the pin can still find and keep alive its node's document.
pub trait KeepProvider: Send + Sync {
    fn keep(&self) -> Option<Arc<dyn std::any::Any + Send + Sync>>;
}

#[derive(Default)]
struct PinTable {
    map: Mutex<PinMap>,
    provider: Mutex<Option<Arc<dyn KeepProvider>>>,
    /// Called when the last pin goes ([`Document::on_unpinned`]).
    unpinned: Mutex<Option<fn()>>,
}

impl PinTable {
    fn lock(&self) -> MutexGuard<'_, PinMap> {
        #[cfg(test)]
        TABLE_LOCKS.with(|n| n.set(n.get() + 1));
        self.map.lock()
    }

    fn keep(&self) -> Option<Arc<dyn std::any::Any + Send + Sync>> {
        let provider = self.provider.lock().clone();
        provider.and_then(|p| p.keep())
    }

    fn emptied(&self) {
        let hook = *self.unpinned.lock();
        if let Some(hook) = hook {
            hook();
        }
    }
}

#[derive(Default)]
pub(crate) struct Pins(Arc<PinTable>);

/// A clone is a different document: guards of the original do not pin its nodes.
impl Clone for Pins {
    fn clone(&self) -> Pins {
        Pins::default()
    }
}

impl fmt::Debug for Pins {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Pins({})", self.0.lock().len())
    }
}

type Keep = Option<Arc<dyn std::any::Any + Send + Sync>>;

/// Where a pin is, and what its document asked to keep with it.
struct Home {
    table: Arc<PinTable>,
    node: NodeId,
    keep: Keep,
}

/// Where a guard currently pins; an adoption moves it to the destination document.
/// `initial` and `moved` let unmoved pins answer without locking `away`, which holds the new home
/// once there is one: a pin that never moves costs the fields before it only.
struct PinCell {
    initial: NodeId,
    moved: AtomicBool,
    /// The index in `oxml::TAGS` of the pinned element's name ([`NO_TAG`] for none), read without
    /// a lock.
    tag: AtomicU16,
    /// The table of the document the pin was made in, until the pin moves: then the new home holds
    /// the table and this is emptied, so a moved pin does not keep its first document's table.
    table: Mutex<Option<Arc<PinTable>>>,
    away: Mutex<Option<Box<Home>>>,
}

impl PinCell {
    #[inline]
    fn node(&self) -> NodeId {
        if !self.moved.load(Ordering::Acquire) {
            return self.initial;
        }
        self.away.lock().as_ref().map_or(self.initial, |h| h.node)
    }

    fn set(&self, table: Arc<PinTable>, node: NodeId, keep: Keep) {
        let old = self
            .away
            .lock()
            .replace(Box::new(Home { table, node, keep }));
        self.moved.store(true, Ordering::Release);
        let first = self.table.lock().take();
        drop(old);
        drop(first);
    }
}

impl Drop for PinCell {
    fn drop(&mut self) {
        let me = self as *const PinCell;
        let (id, table) = match self.away.get_mut() {
            Some(home) => (home.node, &home.table),
            None => match self.table.get_mut() {
                Some(table) => (self.initial, &*table),
                None => return,
            },
        };
        let mut map = table.lock();
        if let Some(cells) = map.get_mut(&id) {
            cells.retain(|w| w.as_ptr() != me);
            if cells.is_empty() {
                map.remove(&id);
            }
        }
        let none_left = map.is_empty();
        drop(map);
        if none_left {
            table.emptied();
        }
    }
}

/// Keeps a node's detached component from being reclaimed until dropped. It follows the node
/// when [`adopt`](super::adopt) or [`adopt_into`](super::adopt_into) moves it to another
/// document; [`PinGuard::node`] then gives the new id. Clones share one pin.
#[derive(Clone)]
pub struct PinGuard(Arc<PinCell>);

/// A non-owning link to an existing pin, used for old constructor-tree aliases.
#[derive(Clone)]
pub(super) struct WeakPin(Weak<PinCell>);

impl WeakPin {
    pub(super) fn upgrade(&self) -> Option<PinGuard> {
        self.0.upgrade().map(PinGuard)
    }
}

#[derive(Default)]
pub(super) struct ConstructorAliases(pub(super) FxHashMap<NodeId, WeakPin>);

// A document clone has different node ids and must not inherit aliases to the original.
impl Clone for ConstructorAliases {
    fn clone(&self) -> Self {
        Self::default()
    }
}

impl fmt::Debug for ConstructorAliases {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_tuple("ConstructorAliases")
            .field(&self.0.len())
            .finish()
    }
}

impl PinGuard {
    /// A pin of `n` that `table` does not list yet.
    fn new(table: &Arc<PinTable>, n: NodeId, tag: Option<u16>) -> PinGuard {
        #[cfg(feature = "test-hooks")]
        PINS_CREATED.fetch_add(1, Ordering::Relaxed);
        PinGuard(Arc::new(PinCell {
            initial: n,
            moved: AtomicBool::new(false),
            tag: AtomicU16::new(tag.unwrap_or(NO_TAG)),
            table: Mutex::new(Some(table.clone())),
            away: Mutex::new(None),
        }))
    }

    /// The registered class of the element observed while this particular pin was obtained under
    /// the document lock. It travels with the pin so bindings can choose a wrapper class without
    /// another lock entry, and holds no name.
    pub fn pinned_class(&self) -> Option<usize> {
        self.pinned_tag().map(|tag| crate::oxml::TAGS[tag].1)
    }

    /// The index in `oxml::TAGS` of the name of the element, as of the pin: which registered tag
    /// it is, so its `tag` is known without a lock entry.
    pub fn pinned_tag(&self) -> Option<usize> {
        match self.0.tag.load(Ordering::Relaxed) {
            tag if tag >= FIRST_KIND => None,
            tag => Some(usize::from(tag)),
        }
    }

    /// The kind of the pinned node when it is no element (a comment, a processing instruction or
    /// an entity reference), as of the pin.
    pub fn pinned_non_element(&self) -> Option<NodeKind> {
        match self.0.tag.load(Ordering::Relaxed) {
            KIND_COMMENT => Some(NodeKind::Comment),
            KIND_PI => Some(NodeKind::Pi),
            KIND_ENTITY => Some(NodeKind::Entity),
            _ => None,
        }
    }

    /// Whether two guards share the same moving pin cell.
    pub fn same_pin(&self, other: &PinGuard) -> bool {
        Arc::ptr_eq(&self.0, &other.0)
    }

    pub(super) fn downgrade(&self) -> WeakPin {
        WeakPin(Arc::downgrade(&self.0))
    }

    #[inline]
    pub fn node(&self) -> NodeId {
        self.0.node()
    }

    /// The node and, once an adoption moved it, what its new document asked to keep with it.
    #[inline]
    pub fn node_and_keep(&self) -> (NodeId, Keep) {
        if !self.0.moved.load(Ordering::Acquire) {
            return (self.0.initial, None);
        }
        match self.0.away.lock().as_ref() {
            Some(home) => (home.node, home.keep.clone()),
            None => (self.0.initial, None),
        }
    }
}

impl fmt::Debug for PinGuard {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_tuple("PinGuard").field(&self.node()).finish()
    }
}

#[cfg(test)]
thread_local! {
    static TABLE_LOCKS: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

#[cfg(test)]
thread_local! {
    static HEAD_STEPS: Cell<usize> = const { Cell::new(0) };
}

#[cfg(feature = "test-hooks")]
static PINS_CREATED: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

/// Pins made since the process started, for the tests that count what a walk costs.
#[cfg(feature = "test-hooks")]
pub fn pins_created() -> u64 {
    PINS_CREATED.load(Ordering::Relaxed)
}

static NEXT_DOC: AtomicU64 = AtomicU64::new(1);

/// Document identities stay below this, which lets a node id hold one in 48 bits beside a
/// 32-bit slot and a 16-bit generation. At a million documents a second the space lasts nine
/// years.
const DOC_LIMIT: u64 = 1 << 48;

fn next_doc_tag(counter: &AtomicU64) -> u64 {
    counter
        .fetch_update(Ordering::Relaxed, Ordering::Relaxed, |n| {
            n.checked_add(1).filter(|&next| next < DOC_LIMIT)
        })
        .expect("XML document identity space exhausted")
}

/// The next document identity, for a test that wants the old 32-bit boundary close.
#[cfg(feature = "test-hooks")]
pub fn seed_document_identity(next: u64) {
    NEXT_DOC.fetch_max(next, Ordering::Relaxed);
}

/// A document's identity in its node ids; a clone is another document.
#[derive(Debug)]
pub(crate) struct DocTag(u64);

impl Default for DocTag {
    fn default() -> DocTag {
        DocTag(next_doc_tag(&NEXT_DOC))
    }
}

impl Clone for DocTag {
    fn clone(&self) -> DocTag {
        DocTag::default()
    }
}

#[derive(Clone, Debug, Default)]
pub(crate) struct Arena {
    doc: DocTag,
    pub(super) free: Vec<u32>,
    /// Slots with an odd generation: free or retired.
    pub(super) vacant: usize,
    pins: Pins,
    pub(super) constructor_aliases: ConstructorAliases,
    /// Nodes that may head a detached component; filtered at each sweep.
    pub(super) candidates: Vec<u32>,
    sweep_at: usize,
    live_at: usize,
    ns_counters: FxHashMap<u32, u32>,
    next_vdoc: u32,
}

impl Arena {
    pub(super) fn doc_tag(&self) -> u64 {
        self.doc.0
    }
}

impl Node {
    pub(super) fn vacant() -> Node {
        Node {
            kind: NodeKind::Comment,
            top: false,
            name: QName::new(None, Atom::EMPTY),
            prefix: None,
            parent: NIL,
            first: NIL,
            last: NIL,
            prev: NIL,
            next: NIL,
            vdoc: 0,
            texts: NIL,
            attrs: Span32::default(),
            ns_decls: Span32::default(),
        }
    }
}

impl Document {
    /// The document identity carried by every node id issued by this document.
    #[inline]
    pub fn doc_tag(&self) -> u64 {
        self.arena.doc_tag()
    }

    /// The user data a pin carries after an adoption into this document: replaced on each call.
    pub fn set_adopt_keep(&self, provider: Arc<dyn KeepProvider>) {
        let old = self.arena.pins.0.provider.lock().replace(provider);
        drop(old);
    }

    /// Publishes the new home of a whole document to every outstanding pin, including pins
    /// that have not yet acquired a Python wrapper.
    pub fn publish_pin_home(&self, provider: Arc<dyn KeepProvider>) {
        let table = self.arena.pins.0.clone();
        let keep = provider.keep();
        self.set_adopt_keep(provider);
        let pins: Vec<_> = {
            let map = table.lock();
            map.iter()
                .flat_map(|(&node, cells)| {
                    cells
                        .iter()
                        .filter_map(move |cell| cell.upgrade().map(|cell| (node, cell)))
                })
                .collect()
        };
        for (node, cell) in pins {
            cell.set(table.clone(), node, keep.clone());
        }
    }

    /// Some guard still pins a node of this document.
    pub(crate) fn is_pinned(&self) -> bool {
        let map = self.arena.pins.0.lock();
        map.values()
            .any(|cells| cells.iter().any(|w| w.strong_count() > 0))
    }

    /// `hook` runs each time the document's last pin goes. It may run on any thread, inside a
    /// package lock and without the interpreter, so it only takes a note.
    pub(crate) fn on_unpinned(&self, hook: fn()) {
        *self.arena.pins.0.unpinned.lock() = Some(hook);
    }

    /// Snapshot the element tag before leaving the document lock.
    fn pin_tag(&self, n: NodeId) -> crate::error::Result<Option<u16>> {
        let node = self.node(n)?;
        Ok(match node.kind {
            NodeKind::Element => crate::oxml::tag_for_qname(&node.name)
                .map(|tag| u16::try_from(tag).expect("tag ids fit 16 bits")),
            NodeKind::Comment => Some(KIND_COMMENT),
            NodeKind::Pi => Some(KIND_PI),
            NodeKind::Entity => Some(KIND_ENTITY),
        })
    }

    /// Store the registered tag of `n`'s current name in every pin of it: the name changed.
    pub(super) fn refresh_pin_class(&self, n: NodeId) {
        let tag = self.pin_tag(n).ok().flatten().unwrap_or(NO_TAG);
        if let Some(cells) = self.arena.pins.0.lock().get(&n) {
            for cell in cells.iter().filter_map(Weak::upgrade) {
                cell.tag.store(tag, Ordering::Relaxed);
            }
        }
    }

    #[cfg(test)]
    pub(crate) fn pin_table_alive(&self) -> impl Fn() -> bool + use<> {
        let table = Arc::downgrade(&self.arena.pins.0);
        move || table.upgrade().is_some()
    }

    /// Keep `n`'s component alive (and `n` valid) across [`Document::reclaim`].
    pub fn pin(&self, n: NodeId) -> crate::error::Result<PinGuard> {
        let tag = self.pin_tag(n)?;
        let table = self.arena.pins.0.clone();
        let guard = PinGuard::new(&table, n, tag);
        table
            .lock()
            .entry(n)
            .or_default()
            .push(Arc::downgrade(&guard.0));
        Ok(guard)
    }

    /// [`Document::pin`] of each node, in order, with one lock of the pin table; when any of the
    /// ids is stale none is pinned.
    pub fn pin_many(&self, ids: &[NodeId]) -> crate::error::Result<SmallVec<[PinGuard; 2]>> {
        let tags: SmallVec<[Option<u16>; 2]> = ids
            .iter()
            .map(|&n| self.pin_tag(n))
            .collect::<crate::error::Result<_>>()?;
        let table = self.arena.pins.0.clone();
        let guards: SmallVec<[PinGuard; 2]> = ids
            .iter()
            .zip(tags)
            .map(|(&n, tag)| PinGuard::new(&table, n, tag))
            .collect();
        let mut map = table.lock();
        for (&n, guard) in ids.iter().zip(&guards) {
            map.entry(n).or_default().push(Arc::downgrade(&guard.0));
        }
        drop(map);
        Ok(guards)
    }

    /// Returns a live pin on `n` (with `reused = true`) if one already exists, otherwise creates
    /// and registers a fresh pin (`reused = false`).
    pub fn pin_reuse(&self, n: NodeId) -> crate::error::Result<(PinGuard, bool)> {
        self.slot_of(n)?;
        let table = &self.arena.pins.0;
        let mut map = table.lock();
        let cells = map.entry(n).or_default();
        if let Some(cell) = cells.upgrade_any() {
            return Ok((PinGuard(cell), true));
        }
        let guard = PinGuard::new(table, n, self.pin_tag(n)?);
        cells.push(Arc::downgrade(&guard.0));
        Ok((guard, false))
    }

    /// [`Document::pin_reuse`] for every node in `ids`, under one lock of the pin table; when any
    /// id is stale none is pinned.
    pub fn pin_many_reuse(&self, ids: &[NodeId]) -> crate::error::Result<SmallVec<[PinGuard; 2]>> {
        for &n in ids {
            self.slot_of(n)?;
        }
        let table = &self.arena.pins.0;
        let mut guards = SmallVec::<[PinGuard; 2]>::with_capacity(ids.len());
        let mut map = table.lock();
        for &n in ids {
            let cells = map.entry(n).or_default();
            if let Some(cell) = cells.upgrade_any() {
                guards.push(PinGuard(cell));
            } else {
                let guard = PinGuard::new(table, n, self.pin_tag(n)?);
                cells.push(Arc::downgrade(&guard.0));
                guards.push(guard);
            }
        }
        Ok(guards)
    }

    /// Move the pins on `moved` (old id in `self`, new id in `dst`) into `dst`; returns the
    /// old ids that were pinned, in `moved` order.
    pub(super) fn move_pins(
        &self,
        dst: &Document,
        moved: &[(NodeId, NodeId)],
    ) -> Vec<(NodeId, NodeId)> {
        let mut taken = Vec::new();
        let none_left;
        {
            let mut map = self.arena.pins.0.lock();
            if map.is_empty() {
                return Vec::new();
            }
            for &(old, new) in moved {
                if let Some(cells) = map.remove(&old) {
                    taken.push((old, new, cells));
                }
            }
            none_left = map.is_empty();
        }
        let dst_table = dst.arena.pins.0.clone();
        let keep = dst_table.keep();
        let mut held = Vec::new();
        let mut entries = Vec::new();
        for (old, new, cells) in &taken {
            let mut live = Vec::new();
            for w in cells {
                if let Some(cell) = w.upgrade() {
                    cell.set(dst_table.clone(), *new, keep.clone());
                    live.push(w.clone());
                    held.push(cell);
                }
            }
            if !live.is_empty() {
                entries.push((*old, *new, live));
            }
        }
        {
            let mut map = dst_table.lock();
            for (_, new, live) in &entries {
                map.entry(*new).or_default().extend(live.iter().cloned());
            }
        }
        drop(held);
        if none_left {
            self.arena.pins.0.emptied();
        }
        entries.into_iter().map(|(o, n, _)| (o, n)).collect()
    }

    /// Some node of `s`'s subtree is pinned: lxml would find a proxy there.
    pub(super) fn subtree_pinned(&self, s: u32) -> bool {
        let map = self.arena.pins.0.lock();
        if map.is_empty() {
            return false;
        }
        let mut stack = vec![s];
        while let Some(cur) = stack.pop() {
            if map.contains_key(&self.id(cur)) {
                return true;
            }
            let mut c = self.slots[cur as usize].node.first;
            while c != NIL {
                stack.push(c);
                c = self.slots[c as usize].node.next;
            }
        }
        false
    }

    pub(super) fn ns_counter(&self, vdoc: u32) -> Option<u32> {
        self.arena.ns_counters.get(&vdoc).copied()
    }

    pub(super) fn restore_ns_counter(&mut self, vdoc: u32, value: Option<u32>) {
        match value {
            Some(v) => self.arena.ns_counters.insert(vdoc, v),
            None => self.arena.ns_counters.remove(&vdoc),
        };
    }

    /// `s` may head a detached component from now on.
    pub(super) fn note_detached(&mut self, s: u32) {
        self.arena.candidates.push(s);
        if self.reclaim_is_due() {
            RECLAIM_DUE.set(true);
        }
    }

    /// The side tables gained dead entries.
    pub(super) fn note_waste(&self) {
        if self.store_compaction_due() {
            RECLAIM_DUE.set(true);
        }
    }

    fn reclaim_is_due(&self) -> bool {
        let records = self.arena.candidates.len();
        self.store_compaction_due()
            || records >= self.arena.sweep_at.max(MIN_SWEEP)
            || (records > 0 && self.live_node_count() >= self.arena.live_at.max(MIN_LIVE))
    }

    /// Free every detached component that holds no pinned node; returns the slots freed.
    pub fn reclaim(&mut self) -> usize {
        let mut cands = std::mem::take(&mut self.arena.candidates);
        cands.retain(|&s| self.slots[s as usize].generation.is_multiple_of(2));
        // The heads already found, so pins at every level of a deep tree cost one walk of it.
        let mut known = FxHashMap::default();
        let mut keep = FxHashSet::default();
        let mut pinned_docs = FxHashSet::default();
        if self.head != NIL {
            keep.insert(self.head_of(self.head, &mut known));
        }
        keep.insert(self.head_of(self.root, &mut known));
        let main: Vec<u32> = keep.iter().copied().collect();
        let mut heads: Vec<u32> = cands
            .iter()
            .map(|&s| self.head_of(s, &mut known))
            .filter(|h| !main.contains(h))
            .collect();
        heads.sort_unstable();
        heads.dedup();
        if !heads.is_empty() {
            let pins = self.arena.pins.0.clone();
            let mut map = pins.lock();
            map.retain(|id, cells| {
                cells.retain(|w| w.strong_count() > 0);
                !cells.is_empty()
                    && self
                        .slots
                        .get(id.slot as usize)
                        .is_some_and(|s| s.generation == id.generation)
            });
            for id in map.keys() {
                keep.insert(self.head_of(id.slot, &mut known));
                pinned_docs.insert(self.slots[id.slot as usize].node.vdoc);
            }
        }
        let mut freed = 0;
        let mut survivors = Vec::new();
        for h in heads {
            if keep.contains(&h)
                || self
                    .document_root_doc(h)
                    .is_some_and(|v| pinned_docs.contains(&v))
            {
                survivors.push(h);
                continue;
            }
            let mut cur = h;
            while cur != NIL {
                let next = self.slots[cur as usize].node.next;
                freed += self.free_subtree(cur);
                cur = next;
            }
        }
        self.arena.sweep_at = MIN_SWEEP.max(2 * survivors.len());
        self.arena.live_at = MIN_LIVE.max(2 * self.live_node_count());
        self.arena.candidates = survivors;
        self.drop_dead_counters();
        self.maybe_compact_store();
        freed
    }

    /// Whether [`Document::reclaim`] would free `s` now: lxml frees such a node as soon as its
    /// last proxy goes, so anything that observes freeing (the ID table) treats it as gone.
    pub(crate) fn reclaimable(&self, s: u32) -> bool {
        let h = self.component_head(s);
        if (self.head != NIL && self.component_head(self.head) == h)
            || self.component_head(self.root) == h
        {
            return false;
        }
        let root_doc = self.document_root_doc(h);
        let map = self.arena.pins.0.lock();
        !map.iter().any(|(id, cells)| {
            cells.iter().any(|w| w.strong_count() > 0)
                && self
                    .slots
                    .get(id.slot as usize)
                    .is_some_and(|sl| sl.generation == id.generation)
                && (self.component_head(id.slot) == h
                    || root_doc == Some(self.slots[id.slot as usize].node.vdoc))
        })
    }

    /// The lxml document whose root element heads the component `h`: lxml keeps that root
    /// while any proxy still names the document, even one outside the root's own tree.
    fn document_root_doc(&self, h: u32) -> Option<u32> {
        let mut cur = h;
        while cur != NIL {
            let n = &self.slots[cur as usize].node;
            if n.top && n.kind == NodeKind::Element {
                return Some(n.vdoc);
            }
            cur = n.next;
        }
        None
    }

    /// [`Document::reclaim`] once enough components have been detached, or the arena has grown
    /// enough, since the last sweep, keeping the cost amortized; meant for the points where no
    /// unpinned id is held.
    pub fn maybe_reclaim(&mut self) -> usize {
        if self.reclaim_is_due() {
            self.reclaim()
        } else {
            0
        }
    }

    /// Slots in the arena, live or free.
    pub fn slot_count(&self) -> usize {
        self.slots.len()
    }

    pub fn live_node_count(&self) -> usize {
        self.slots.len() - self.arena.vacant
    }

    pub(super) fn component_head(&self, mut s: u32) -> u32 {
        loop {
            let n = &self.slots[s as usize].node;
            if n.parent != NIL {
                s = n.parent;
            } else if n.prev != NIL {
                s = n.prev;
            } else {
                return s;
            }
        }
    }

    /// A prefix counter belongs to an lxml document, which is gone once no node is in it: a node
    /// only ever joins the document of another node, a new one, or the parsed one (0), whose
    /// count therefore stays.
    fn drop_dead_counters(&mut self) {
        let counted = self.arena.ns_counters.keys().copied();
        let mut gone: FxHashSet<u32> = counted.filter(|&v| v != 0).collect();
        for slot in &self.slots {
            if gone.is_empty() {
                return;
            }
            if slot.generation.is_multiple_of(2) {
                gone.remove(&slot.node.vdoc);
            }
        }
        self.arena.ns_counters.retain(|v, _| !gone.contains(v));
    }

    /// [`Document::component_head`] with the heads already found.
    fn head_of(&self, s: u32, known: &mut FxHashMap<u32, u32>) -> u32 {
        let mut walked: SmallVec<[u32; 16]> = SmallVec::new();
        let mut cur = s;
        let head = loop {
            if let Some(&h) = known.get(&cur) {
                break h;
            }
            let n = &self.slots[cur as usize].node;
            let up = if n.parent != NIL { n.parent } else { n.prev };
            if up == NIL {
                break cur;
            }
            walked.push(cur);
            cur = up;
            #[cfg(test)]
            HEAD_STEPS.set(HEAD_STEPS.get() + 1);
        };
        known.extend(walked.into_iter().map(|w| (w, head)));
        head
    }

    pub(super) fn alloc(&mut self, node: Node) -> u32 {
        if let Some(s) = self.arena.free.pop() {
            let slot = &mut self.slots[s as usize];
            slot.generation += 1;
            slot.node = node;
            self.arena.vacant -= 1;
            return s;
        }
        let s = self.slots.len();
        if s >= NIL as usize {
            std::alloc::handle_alloc_error(std::alloc::Layout::new::<Slot>());
        }
        self.slots.push(Slot {
            generation: 0,
            node,
        });
        s as u32
    }

    /// Vacate one slot whose node has already been unlinked or moved out.
    pub(super) fn release(&mut self, s: u32) {
        let id = self.id(s);
        let _ = self.arena.constructor_aliases.0.remove(&id);
        self.id_freeing(s);
        self.release_store(s);
        let slot = &mut self.slots[s as usize];
        slot.node = Node::vacant();
        slot.generation += 1;
        self.arena.vacant += 1;
        // u16::MAX is odd, so a slot that reaches it is retired rather than ever reused.
        if slot.generation != u16::MAX {
            self.arena.free.push(s);
        }
    }

    fn free_subtree(&mut self, s: u32) -> usize {
        let mut stack = vec![s];
        let mut n = 0;
        while let Some(cur) = stack.pop() {
            let mut c = self.slots[cur as usize].node.first;
            while c != NIL {
                stack.push(c);
                c = self.slots[c as usize].node.next;
            }
            self.release(cur);
            n += 1;
        }
        n
    }

    pub(super) fn new_vdoc(&mut self) -> u32 {
        self.arena.next_vdoc = self.arena.next_vdoc.wrapping_add(1).max(1);
        self.arena.next_vdoc
    }

    /// lxml `_Document.buildNewPrefix`: `ns0`, `ns1`, ... per lxml document.
    pub(super) fn build_new_prefix(&mut self, vdoc: u32) -> Atom {
        let c = self.arena.ns_counters.entry(vdoc).or_insert(0);
        let p = Atom::new(&format!("ns{c}"));
        *c = c.wrapping_add(1);
        p
    }
}

#[cfg(test)]
mod pin_many_tests {
    use super::*;

    fn pinned(doc: &Document, n: NodeId) -> usize {
        doc.arena
            .pins
            .0
            .map
            .lock()
            .get(&n)
            .map_or(0, |c| c.iter().count())
    }

    fn two_children() -> (Document, NodeId, NodeId) {
        let doc = Document::parse(b"<r><a/><b/></r>").unwrap();
        let a = doc.children(doc.root()).unwrap().next().unwrap();
        let b = doc.next_sibling(a).unwrap().unwrap();
        (doc, a, b)
    }

    #[test]
    fn pins_every_node_in_order_under_one_table_lock() {
        let (doc, a, b) = two_children();
        let before = TABLE_LOCKS.with(std::cell::Cell::get);
        let guards = doc.pin_many(&[a, b, a]).unwrap();
        assert_eq!(TABLE_LOCKS.with(std::cell::Cell::get) - before, 1);
        let nodes: Vec<NodeId> = guards.iter().map(PinGuard::node).collect();
        assert_eq!(nodes, [a, b, a]);
        assert_eq!((pinned(&doc, a), pinned(&doc, b)), (2, 1));
        drop(guards);
        assert_eq!((pinned(&doc, a), pinned(&doc, b)), (0, 0));
    }

    #[test]
    fn a_stale_node_pins_nothing() {
        let (mut doc, a, b) = two_children();
        doc.remove(b).unwrap();
        doc.reclaim();
        assert!(doc.pin_many(&[a, b]).is_err());
        assert_eq!(pinned(&doc, a), 0);
    }

    #[test]
    fn pin_reuse_shares_a_live_pin_and_makes_one_when_unpinned() {
        let (doc, a, b) = two_children();
        let (g1, reused1) = doc.pin_reuse(a).unwrap();
        assert!(!reused1);
        let (g2, reused2) = doc.pin_reuse(a).unwrap();
        assert!(reused2);
        assert_eq!(pinned(&doc, a), 1);
        let many = doc.pin_many_reuse(&[a, b, b]).unwrap();
        assert_eq!((pinned(&doc, a), pinned(&doc, b)), (1, 1));
        assert_eq!(
            many.iter().map(PinGuard::node).collect::<Vec<_>>(),
            [a, b, b]
        );
        drop((g1, g2, many));
        assert_eq!((pinned(&doc, a), pinned(&doc, b)), (0, 0));
    }
}

#[cfg(test)]
mod sweep_tests {
    use super::*;

    fn local(name: &str) -> QName {
        QName::from_parts(None, name)
    }

    fn keep_doc() -> Document {
        Document::parse(b"<r><keep/></r>").unwrap()
    }

    /// A child of the root that was attached once and removed.
    fn removed(d: &mut Document) -> NodeId {
        let n = d.create(local("n"));
        d.append(d.root(), n).unwrap();
        d.remove(n).unwrap();
        n
    }

    #[test]
    fn a_sweep_is_due_at_the_record_threshold_and_not_before() {
        let mut d = keep_doc();
        take_reclaim_due();
        let held: Vec<NodeId> = (0..MIN_SWEEP / 2 - 1).map(|_| removed(&mut d)).collect();
        assert!(!take_reclaim_due());
        assert_eq!(d.maybe_reclaim(), 0);
        removed(&mut d);
        assert!(take_reclaim_due());
        assert!(!take_reclaim_due(), "taking it clears it");
        assert_eq!(d.maybe_reclaim(), held.len() + 1);
        assert!(held.iter().all(|&n| d.kind(n).is_err()));
    }

    #[test]
    fn large_removed_trees_do_not_wait_for_the_record_count() {
        let mut d = keep_doc();
        take_reclaim_due();
        let tree = d.create(local("tree"));
        d.append(d.root(), tree).unwrap();
        for _ in 0..MIN_LIVE {
            let c = d.create(local("c"));
            d.append(tree, c).unwrap();
        }
        d.reclaim();
        take_reclaim_due();
        let copies = 3;
        for _ in 0..copies {
            let copy = d.deep_copy(tree).unwrap();
            d.append(d.root(), copy).unwrap();
            d.remove(copy).unwrap();
        }
        assert!(take_reclaim_due());
        assert_eq!(d.maybe_reclaim(), copies * (MIN_LIVE + 1));
    }

    #[test]
    fn a_due_sweep_keeps_what_a_pin_can_reach() {
        let mut d = keep_doc();
        let top = removed(&mut d);
        let mid = d.create(local("mid"));
        let leaf = d.create(local("leaf"));
        let aunt = d.create(local("aunt"));
        d.append(top, aunt).unwrap();
        d.append(top, mid).unwrap();
        d.append(mid, leaf).unwrap();
        let pin = d.pin(leaf).unwrap();
        let beside = removed(&mut d);
        let after = d.create(local("after"));
        d.add_next(beside, after).unwrap();
        let second = d.pin(after).unwrap();
        let back = removed(&mut d);
        d.append(d.root(), back).unwrap();
        for _ in 0..MIN_SWEEP {
            removed(&mut d);
        }
        assert!(d.maybe_reclaim() >= MIN_SWEEP);
        for n in [top, aunt, mid, leaf, beside, after, back] {
            assert!(d.kind(n).is_ok(), "{n:?}");
        }
        drop((pin, second));
        d.reclaim();
        for n in [top, aunt, mid, leaf, beside, after] {
            assert!(d.kind(n).is_err(), "{n:?}");
        }
        assert!(d.kind(back).is_ok());
    }

    /// The entries of every table keyed by a node or a virtual document.
    fn keyed(d: &Document) -> [usize; 4] {
        [
            d.arena.ns_counters.len(),
            d.ids.len(),
            d.id_types.len(),
            d.arena.pins.0.map.lock().len(),
        ]
    }

    #[test]
    fn a_sweep_leaves_no_table_entry_for_what_it_freed_or_what_changed_document() {
        let mut d = Document::parse(b"<r><e xml:id='a'/></r>").unwrap();
        let e = d.children(d.root()).unwrap().next().unwrap();
        let foreign = |uri: &str| QName::from_parts(Some(uri), "k");
        let id = QName::from_parts(Some(crate::xml::ns::XML_NS), "id");
        let before = keyed(&d);
        for round in 0..50 {
            let copy = d.deep_copy(e).unwrap();
            d.set_attr(copy, foreign("urn:copy"), "v").unwrap();
            let second = d.deep_copy(e).unwrap();
            d.set_attr(second, id.clone(), &format!("i{round}"))
                .unwrap();
            let pin = d.pin(second).unwrap();
            // Its virtual document ends when it joins the tree, before anything is freed.
            let joined = d.create(local("n"));
            d.set_attr(joined, foreign("urn:joined"), "v").unwrap();
            d.append(d.root(), joined).unwrap();
            d.remove(joined).unwrap();
            drop(pin);
            d.reclaim();
            assert_eq!(keyed(&d), before, "round {round}");
        }
    }

    #[test]
    fn a_sweep_keeps_the_prefix_count_of_a_held_document() {
        let mut d = keep_doc();
        let held = d.create(local("held"));
        let child = d.create(local("child"));
        d.append(held, child).unwrap();
        let pin = d.pin(held).unwrap();
        let foreign = |uri: &str| QName::from_parts(Some(uri), "k");
        // `ns0` is declared on the child, so only the count keeps it from the parent.
        d.set_attr(child, foreign("urn:first"), "v").unwrap();
        removed(&mut d);
        assert_eq!(d.reclaim(), 1);
        d.set_attr(held, foreign("urn:second"), "v").unwrap();
        let mut out = Vec::new();
        d.serialize_node(held, &mut out).unwrap();
        let out = String::from_utf8(out).unwrap();
        assert!(out.contains(r#"ns1:k="v""#), "{out}");
        drop(pin);
    }

    #[test]
    fn a_pin_at_every_depth_costs_one_walk_of_the_tree() {
        let mut d = keep_doc();
        let tree = removed(&mut d);
        let n = 5_000;
        let mut deepest = tree;
        let pins: Vec<PinGuard> = (0..n)
            .map(|_| {
                let c = d.create(local("c"));
                d.append(deepest, c).unwrap();
                deepest = c;
                d.pin(c).unwrap()
            })
            .collect();
        removed(&mut d);
        HEAD_STEPS.set(0);
        assert_eq!(d.reclaim(), 1);
        assert!(HEAD_STEPS.get() < 3 * n, "{} steps", HEAD_STEPS.get());
        drop(pins);
    }

    #[test]
    fn a_slot_whose_generation_reaches_the_limit_is_retired_not_reused() {
        let mut d = Document::parse(b"<r/>").unwrap();
        let node = d.create(local("n"));
        let slot = d.slot_of(node).unwrap();
        d.slots[slot as usize].generation = u16::MAX - 1;
        let old = d.id(slot);
        d.release(slot);
        assert!(d.slot_of(old).is_err(), "the old id is stale");
        assert!(
            !d.arena.free.contains(&slot),
            "a retired slot is not offered again"
        );
        let fresh: Vec<u32> = (0..8).map(|_| d.alloc(Node::vacant())).collect();
        assert!(!fresh.contains(&slot));
    }

    #[test]
    fn doc_tag_issues_every_identity_below_the_limit() {
        let counter = AtomicU64::new(DOC_LIMIT - 3);
        assert_eq!(next_doc_tag(&counter), DOC_LIMIT - 3);
        assert_eq!(next_doc_tag(&counter), DOC_LIMIT - 2);
        let refused = std::panic::catch_unwind(|| next_doc_tag(&counter));
        assert!(refused.is_err(), "the identity at the limit is not issued");
    }

    #[test]
    #[should_panic(expected = "XML document identity space exhausted")]
    fn doc_tag_refuses_wraparound() {
        let counter = AtomicU64::new(DOC_LIMIT - 1);
        let _ = next_doc_tag(&counter);
    }
}
