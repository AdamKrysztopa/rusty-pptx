//! What a lock entry on an element hands out. A node id is good only until another thread moves
//! the node, so every id in an answer is pinned in the entry that found it, and the pin is kept
//! with the place the entry ran at until the thread's outermost call ends
//! ([`crate::reclaim`]). A wrapper made from the id is made from that pin.

use std::cell::{Cell, RefCell};

use rustc_hash::FxHashMap;
use rusty_pptx_core::chart::category::Flat;
use rusty_pptx_core::chart::lexical::Lexical;
use rusty_pptx_core::chart::oxml_chart::CatPts;
use rusty_pptx_core::chart::series::{SeriesKind, Values};
use rusty_pptx_core::coreprops::Moment;
use rusty_pptx_core::enums::XlChartType;
use rusty_pptx_core::error::Error;
use rusty_pptx_core::oxml::{EnumMember, PyVal};
use rusty_pptx_core::slide::{PhSpec, ShapeClass};
use rusty_pptx_core::xml::elementpath::{Step, TagMatch};
use rusty_pptx_core::xml::{Document, NodeId, PinGuard, VocabKey};
use smallvec::SmallVec;

use crate::loc::Loc;

pub(crate) enum Named<'a> {
    Node(NodeId),
    #[allow(dead_code)]
    Pinned(&'a PinGuard),
}

/// A value a lock entry on an element answers with: it shows every node it names.
pub(crate) trait Answer {
    const MAY_NAME_NODES: bool = true;

    #[inline]
    fn has_nodes(&self) -> bool {
        Self::MAY_NAME_NODES
    }

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>));
}

/// Types that name no node.
macro_rules! no_nodes {
    ($($t:ty),* $(,)?) => {
        $(impl $crate::answer::Answer for $t {
            const MAY_NAME_NODES: bool = false;
            fn named<'a>(&'a self, _each: &mut dyn FnMut($crate::answer::Named<'a>)) {}
        })*
    };
}

pub(crate) use no_nodes;

no_nodes!(
    (),
    bool,
    u8,
    u32,
    u64,
    usize,
    i32,
    i64,
    i128,
    isize,
    f64,
    String,
    str
);
no_nodes!(
    Document,
    EnumMember,
    Error,
    Flat,
    Lexical,
    Moment,
    PhSpec,
    PyVal,
    SeriesKind,
    ShapeClass,
    Step,
    TagMatch,
    Values,
    VocabKey,
    XlChartType,
);

impl Answer for CatPts {
    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        self.present.values().for_each(|n| each(Named::Node(*n)));
    }
}

impl<T: Answer + ?Sized> Answer for &T {
    const MAY_NAME_NODES: bool = T::MAY_NAME_NODES;

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        (**self).named(each);
    }
}

impl Answer for NodeId {
    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        each(Named::Node(*self));
    }
}

/// A pin already follows its node and is handed back with the place it was made at.
impl Answer for PinGuard {
    const MAY_NAME_NODES: bool = false;

    fn named<'a>(&'a self, _each: &mut dyn FnMut(Named<'a>)) {}
}

impl<T: Answer> Answer for Option<T> {
    const MAY_NAME_NODES: bool = T::MAY_NAME_NODES;

    #[inline]
    fn has_nodes(&self) -> bool {
        Self::MAY_NAME_NODES && self.as_ref().is_some_and(Answer::has_nodes)
    }

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        if let Some(value) = self {
            value.named(each);
        }
    }
}

impl<T: Answer, E> Answer for Result<T, E> {
    const MAY_NAME_NODES: bool = T::MAY_NAME_NODES;

    #[inline]
    fn has_nodes(&self) -> bool {
        Self::MAY_NAME_NODES && self.as_ref().is_ok_and(Answer::has_nodes)
    }

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        if let Ok(value) = self {
            value.named(each);
        }
    }
}

impl<T: Answer> Answer for [T] {
    const MAY_NAME_NODES: bool = T::MAY_NAME_NODES;

    #[inline]
    fn has_nodes(&self) -> bool {
        Self::MAY_NAME_NODES && !self.is_empty()
    }

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        self.iter().for_each(|value| value.named(each));
    }
}

impl<T: Answer> Answer for Vec<T> {
    const MAY_NAME_NODES: bool = T::MAY_NAME_NODES;

    #[inline]
    fn has_nodes(&self) -> bool {
        Self::MAY_NAME_NODES && !self.is_empty()
    }

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        self.as_slice().named(each);
    }
}

impl<T: Answer, const N: usize> Answer for [T; N] {
    const MAY_NAME_NODES: bool = T::MAY_NAME_NODES;

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        self.as_slice().named(each);
    }
}

impl<T: Answer, const N: usize> Answer for smallvec::SmallVec<[T; N]> {
    const MAY_NAME_NODES: bool = T::MAY_NAME_NODES;

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        self.as_slice().named(each);
    }
}

macro_rules! tuples {
    ($(($($t:ident $i:tt),+))*) => {
        $(impl<$($t: Answer),+> Answer for ($($t,)+) {
            const MAY_NAME_NODES: bool = false $(|| $t::MAY_NAME_NODES)+;

            fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
                $(self.$i.named(each);)+
            }
        })*
    };
}
tuples!((A 0) (A 0, B 1) (A 0, B 1, C 2) (A 0, B 1, C 2, D 3) (A 0, B 1, C 2, D 3, E 4));

type Kept = FxHashMap<NodeId, (Loc, PinGuard, Option<PinGuard>)>;

const KEPT_CAPACITY: usize = 64;

thread_local! {
    static HAS_KEPT: Cell<bool> = const { Cell::new(false) };
    static KEPT: RefCell<Kept> = RefCell::new(Kept::default());
}

/// Keeps the pins of an entry that ran at `loc`, each under the id its node had there, until the
/// outermost call ends.
pub(crate) fn keep(loc: &Loc, pins: SmallVec<[(NodeId, PinGuard, Option<PinGuard>); 2]>) {
    if pins.is_empty() {
        return;
    }
    let _ = HAS_KEPT.try_with(|f| f.set(true));
    let mut displaced: SmallVec<[(Loc, PinGuard, Option<PinGuard>); 2]> = SmallVec::new();
    let _ = KEPT.try_with(|kept| {
        let mut kept = kept.borrow_mut();
        for (node, pin, alias) in pins {
            if let Some(old) = kept.insert(node, (loc.clone(), pin, alias)) {
                displaced.push(old);
            }
        }
    });
    drop(displaced);
}

/// Where an entry of this call found `node`, with the pin that follows it.
pub(crate) fn kept(node: NodeId) -> Option<(Loc, PinGuard)> {
    kept_with_alias(node).map(|(loc, pin, _)| (loc, pin))
}

/// The optional alias was captured while the named node's document was locked.
pub(crate) fn kept_with_alias(node: NodeId) -> Option<(Loc, PinGuard, Option<PinGuard>)> {
    if !HAS_KEPT.try_with(Cell::get).unwrap_or(false) {
        return None;
    }
    KEPT.try_with(|kept| kept.borrow().get(&node).cloned())
        .ok()
        .flatten()
}

/// The document `doc` now belongs to another part, with its node ids unchanged: the places kept
/// for them are old.
pub(crate) fn moved_whole(doc: u64) {
    if !HAS_KEPT.try_with(Cell::get).unwrap_or(false) {
        return;
    }
    let old: Vec<_> = KEPT
        .try_with(|kept| {
            let mut kept = kept.borrow_mut();
            let gone: Vec<NodeId> = kept.keys().filter(|n| n.doc() == doc).copied().collect();
            gone.iter().filter_map(|n| kept.remove(n)).collect()
        })
        .unwrap_or_default();
    drop(old);
}

/// The outermost call is over. A table a call grew is given back; a small one is kept, so that
/// a read costs no allocation. Dropping a pin or a place runs nothing that reads the table.
#[inline]
pub(crate) fn clear() {
    if HAS_KEPT.try_with(Cell::get).unwrap_or(false) {
        clear_slow();
    }
}

#[cold]
#[inline(never)]
fn clear_slow() {
    let _ = HAS_KEPT.try_with(|f| f.set(false));
    let _ = KEPT.try_with(|kept| {
        let mut kept = kept.borrow_mut();
        if kept.capacity() > KEPT_CAPACITY {
            *kept = Kept::default();
        } else {
            kept.clear();
        }
    });
}
