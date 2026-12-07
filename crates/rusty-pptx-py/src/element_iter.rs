//! The live iterators behind `element.iter()`, `itertext()` and `iterfind()`: lxml's
//! `ElementDepthFirstIterator`, `ElementTextIterator` and the generator chain of ElementPath.
//!
//! Each `next()` reads the tree as it is then, from nodes the iterator keeps pinned, so an edit
//! made between two steps is seen exactly where lxml's pointer walk sees it, and a removed node
//! is never dereferenced: its pin keeps it valid until the iterator lets go.

use std::collections::VecDeque;

use parking_lot::Mutex;
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use pyo3::types::PyString;
use rusty_pptx_core::error::Result;
use rusty_pptx_core::opc::Package;
use rusty_pptx_core::xml::elementpath::{self, Plan, Step, TagMatch};
use rusty_pptx_core::xml::{Document, NodeId, NodeKind, PinGuard, walk};

use crate::element::{
    Element, Loc, TagSpec, has_hand_text, pin_loc, read_pin_plain, tag_matches, wrap_from_pin,
    wrap_from_pin_with_alias, wrap_opt, wrap_pinned,
};
use crate::handle::Handle;
use crate::kit::gc::StoredId;
use crate::kit::iter::{Body, IterCore, SharedBody};
use crate::kit::{self, GcRefs};
use crate::locks::put;

fn wrap_el(py: Python<'_>, from: &Element, found: Option<NodeId>) -> PyResult<Option<Py<Element>>> {
    wrap_opt(py, &from.loc(), found)?
        .map(|b| Ok(b.cast_into::<Element>()?.unbind()))
        .transpose()
}

fn wrap_pinned_el(
    py: Python<'_>,
    loc: Loc,
    found: Option<(PinGuard, bool)>,
) -> PyResult<Option<Py<Element>>> {
    found
        .map(|(pin, reused)| {
            Ok(wrap_from_pin(py, loc, pin, reused)?
                .cast_into::<Element>()?
                .unbind())
        })
        .transpose()
}

#[derive(kit::NoRefs)]
enum TextSlot {
    Ready(Box<TextState>),
    Busy,
    Done,
}

/// The state out of its slot, which reads `Busy` until it is put back; `None` once the walk is over.
fn take_text(slot: &Mutex<TextSlot>) -> PyResult<Option<Box<TextState>>> {
    match put(slot, TextSlot::Busy) {
        TextSlot::Ready(state) => Ok(Some(state)),
        TextSlot::Busy => Err(kit::iter::already_executing()),
        TextSlot::Done => {
            drop(put(slot, TextSlot::Done));
            Ok(None)
        }
    }
}

// ----------------------------------------------------------------------------- iterancestors()

#[kit::pyclass(
    name = "ElementAncestorIterator",
    module = "rusty_pptx.oxml.xmlchemy",
    frozen
)]
pub(crate) struct AncestorIter {
    core: IterCore,
}

#[derive(GcRefs)]
struct AncestorWalk {
    #[gc(skip)]
    loc: Loc,
    #[gc(skip)]
    current: PinGuard,
    #[gc(skip)]
    specs: Option<Vec<TagSpec>>,
    #[gc(skip)]
    started: bool,
    #[gc(skip)]
    pending: Option<AncestorNext>,
}

#[derive(kit::NoRefs)]
struct AncestorNext {
    loc: Loc,
    pin: PinGuard,
    reused: bool,
    alias: Option<PinGuard>,
}

impl AncestorWalk {
    fn advance(&self, py: Python<'_>) -> PyResult<Option<AncestorNext>> {
        let specs = self.specs.clone();
        let (loc, found) = read_pin_plain(py, &self.loc, &self.current, move |doc, node| {
            let mut current = node;
            while let Some(parent) = doc.parent(current)? {
                if tag_matches(doc, parent, &specs)? {
                    let alias = doc.constructor_parent_alias(parent);
                    let (pin, reused) = doc.pin_reuse(parent)?;
                    return Ok(Some((pin, reused, alias)));
                }
                current = parent;
            }
            Ok(None)
        })?;
        Ok(found.map(|(pin, reused, alias)| AncestorNext {
            loc,
            pin,
            reused,
            alias,
        }))
    }
}

impl Body for AncestorWalk {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        if !self.started {
            self.started = true;
            self.pending = self.advance(py)?;
        }
        let Some(AncestorNext {
            loc,
            pin,
            reused,
            alias,
        }) = self.pending.take()
        else {
            return Ok(None);
        };
        let wrapper =
            wrap_from_pin_with_alias(py, loc.clone(), pin.clone(), reused, alias.clone())?;
        self.loc = loc;
        self.current = match alias {
            Some(alias)
                if wrapper
                    .cast::<Element>()
                    .is_ok_and(|element| element.get().pin().same_pin(&alias)) =>
            {
                alias
            }
            _ => pin,
        };
        self.pending = self.advance(py)?;
        Ok(Some(wrapper.unbind()))
    }
}

impl AncestorIter {
    pub(crate) fn new(start: &Bound<'_, Element>, specs: Option<Vec<TagSpec>>) -> Self {
        Self {
            core: IterCore::new(AncestorWalk {
                loc: start.get().loc(),
                current: start.get().pin().clone(),
                specs,
                started: false,
                pending: None,
            }),
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, iterator)]
impl AncestorIter {}

// ----------------------------------------------------------------------------- iter()

#[kit::pyclass(
    name = "ElementDepthFirstIterator",
    module = "rusty_pptx.oxml.xmlchemy",
    frozen
)]
pub(crate) struct DepthIter {
    core: IterCore,
}

#[derive(GcRefs)]
struct DepthWalk {
    top: Py<Element>,
    next: Option<Py<Element>>,
    #[gc(skip)]
    specs: Option<Vec<TagSpec>>,
}

fn depth_advance(
    py: Python<'_>,
    top: &Element,
    from: &Element,
    specs: &Option<Vec<TagSpec>>,
) -> PyResult<Option<Py<Element>>> {
    let top = top.pin();
    let (loc, found) = from.read_plain_at(py, |doc, n| {
        let stop = kit::pins::locked(top);
        walk::next_match(doc, stop, n, |c| tag_matches(doc, c, specs))?
            .map(|hit| doc.pin_reuse(hit))
            .transpose()
    })?;
    wrap_pinned_el(py, loc, found)
}

impl Body for DepthWalk {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let Some(current) = self.next.take() else {
            return Ok(None);
        };
        self.next = depth_advance(py, self.top.get(), current.get(), &self.specs)?;
        Ok(Some(current.into_any()))
    }
}

impl DepthIter {
    pub(crate) fn new(
        py: Python<'_>,
        start: &Bound<'_, Element>,
        specs: Option<Vec<TagSpec>>,
    ) -> PyResult<DepthIter> {
        let me = start.get();
        let first = if me.read_plain(py, |doc, n| tag_matches(doc, n, &specs))? {
            Some(start.clone().unbind())
        } else {
            depth_advance(py, me, me, &specs)?
        };
        Ok(DepthIter {
            core: IterCore::new(DepthWalk {
                top: start.clone().unbind(),
                next: first,
                specs,
            }),
        })
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, iterator)]
impl DepthIter {}

// ----------------------------------------------------------------------------- itertext()

#[derive(Clone, Copy, kit::NoRefs)]
enum Ev {
    Start,
    End,
    Side,
}

/// A node the walk holds: its pin, where it was last known to live, and the write count of that
/// package seen while holding its lock, so the pin is asked again only after some write could
/// have moved the node. `stamp` is `None` until the location has been confirmed under the lock
/// of the package it names.
#[derive(Clone, kit::NoRefs)]
struct Frame {
    pin: PinGuard,
    loc: Loc,
    node: StoredId,
    stamp: Option<u64>,
}

impl Frame {
    fn new(doc: &Document, loc: &Loc, node: NodeId, stamp: Option<u64>) -> Result<Frame> {
        Ok(Frame {
            pin: doc.pin(node)?,
            loc: loc.clone(),
            node: StoredId(node),
            stamp,
        })
    }

    /// Looks for a move of the node; only meaningful with `lock`'s package locked by the caller.
    /// A frame that names another package is left as it is: its count cannot be read coherently
    /// without that package's lock.
    fn sync(&mut self, lock: &Handle) {
        if self.loc.handle.key() != lock.key() {
            return;
        }
        let now = lock.writes();
        if self.stamp == Some(now) {
            return;
        }
        let (loc, node) = pin_loc(&self.loc, &self.pin);
        self.stamp = (loc.handle.key() == lock.key()).then_some(now);
        self.loc = loc;
        self.node = StoredId(node);
    }

    fn refresh(&mut self) {
        let (loc, node) = pin_loc(&self.loc, &self.pin);
        self.loc = loc;
        self.node = StoredId(node);
        self.stamp = None;
    }

    /// Whether `frame`, just resolved under `lock`, is this node.
    fn is(&mut self, frame: &Frame, lock: &Handle) -> bool {
        self.sync(lock);
        if self.loc.handle.key() != lock.key() {
            self.refresh();
        }
        self.loc.same_part(&frame.loc) && self.node == frame.node
    }
}

/// The document and node of `frame`, or the place to lock instead when it is in another package.
fn resolve<'p>(
    pkg: &'p Package,
    lock: &Handle,
    frame: &mut Frame,
) -> Result<std::result::Result<(&'p Document, NodeId), Loc>> {
    frame.sync(lock);
    if frame.loc.handle.key() != lock.key() {
        return Ok(Err(frame.loc.clone()));
    }
    Ok(Ok((pkg.xml(frame.loc.locked_part(pkg))?, frame.node.0)))
}

/// `None` stands for the top of the stack (a start event is queued right after its node
/// is pushed, and nothing is pushed or popped until it is taken).
#[derive(kit::NoRefs)]
struct Event {
    ev: Ev,
    frame: Option<Frame>,
}

#[derive(kit::NoRefs)]
struct TextState {
    stack: Vec<Frame>,
    events: VecDeque<Event>,
    start: Frame,
    specs: Option<Vec<TagSpec>>,
    with_tail: bool,
    buf: String,
    /// The scan of the top frame's children is over and the walk is climbing out of it: a retry
    /// after a switch of package resumes the climb instead of scanning again.
    ascending: bool,
    /// Monotonic count of structural walk progress, independent of package moves.
    progress: u64,
}

/// The nodes a scan walks past and into, as ids: `iterwalk._process_non_elements`, the comments and
/// processing instructions (events only with tails) up to the next node that is walked into.
struct Scan {
    sides: Vec<NodeId>,
    child: Option<(NodeId, bool)>,
}

fn scan_from(
    doc: &Document,
    from: Option<NodeId>,
    with_tail: bool,
    specs: &Option<Vec<TagSpec>>,
) -> Result<Scan> {
    let mut sides = Vec::new();
    let mut cur = from;
    while let Some(n) = cur {
        match doc.kind(n)? {
            NodeKind::Comment | NodeKind::Pi => {
                if with_tail {
                    sides.push(n);
                }
                cur = doc.next_sibling(n)?;
            }
            _ => {
                let hit = tag_matches(doc, n, specs)?;
                return Ok(Scan {
                    sides,
                    child: Some((n, hit)),
                });
            }
        }
    }
    Ok(Scan { sides, child: None })
}

enum Pc {
    Text,
    Hand(Frame),
    Over,
    Switch(Loc),
}

/// What a step of the text walk hands back once the iterator is free to be stepped again.
enum Got {
    Text(Py<PyAny>),
    Hand(Frame),
    End,
}

enum Adv {
    More,
    Over,
    Switch(Loc),
}

impl TextState {
    fn absorb(
        &mut self,
        doc: &Document,
        loc: &Loc,
        stamp: u64,
        scan: Scan,
    ) -> Result<Option<(Frame, bool)>> {
        for side in scan.sides {
            self.progress = self.progress.wrapping_add(1);
            self.events.push_back(Event {
                ev: Ev::Side,
                frame: Some(Frame::new(doc, loc, side, Some(stamp))?),
            });
        }
        scan.child
            .map(|(n, hit)| Ok((Frame::new(doc, loc, n, Some(stamp))?, hit)))
            .transpose()
    }

    /// `iterwalk.__next__`'s search for the next event, from the nodes the walk holds, read as
    /// the tree is now.
    fn advance(&mut self, pkg: &Package, lock: &Handle) -> Result<Adv> {
        while !self.stack.is_empty() {
            let mut child = if self.ascending {
                None
            } else {
                let top = self.stack.last_mut().expect("the stack is not empty");
                let (doc, n) = match resolve(pkg, lock, top)? {
                    Ok(at) => at,
                    Err(loc) => return Ok(Adv::Switch(loc)),
                };
                let first = doc.children(n)?.next();
                let scan = scan_from(doc, first, self.with_tail, &self.specs)?;
                let loc = top.loc.clone();
                self.absorb(doc, &loc, lock.writes(), scan)?
            };
            self.ascending = child.is_none();
            while child.is_none() {
                let last = self.stack.len() - 1;
                if last == 0 {
                    self.stack.pop();
                    self.progress = self.progress.wrapping_add(1);
                    self.ascending = false;
                    break;
                }
                let (doc, n) = match resolve(pkg, lock, &mut self.stack[last])? {
                    Ok(at) => at,
                    Err(loc) => return Ok(Adv::Switch(loc)),
                };
                let next = doc.next_sibling(n)?;
                let hit = tag_matches(doc, n, &self.specs)?;
                let scan = scan_from(doc, next, self.with_tail, &self.specs)?;
                let popped = self.stack.pop().expect("a frame was just resolved");
                self.progress = self.progress.wrapping_add(1);
                if self.with_tail && hit {
                    self.events.push_back(Event {
                        ev: Ev::End,
                        frame: Some(popped.clone()),
                    });
                }
                child = self.absorb(doc, &popped.loc, lock.writes(), scan)?;
            }
            self.ascending = false;
            if let Some((frame, hit)) = child {
                self.stack.push(frame);
                self.progress = self.progress.wrapping_add(1);
                if hit {
                    self.events.push_back(Event {
                        ev: Ev::Start,
                        frame: None,
                    });
                }
            }
            if !self.events.is_empty() {
                return Ok(Adv::More);
            }
        }
        Ok(Adv::Over)
    }

    /// The next piece of text, read now, in `buf`.
    fn piece(&mut self, pkg: &Package, lock: &Handle) -> Result<Pc> {
        loop {
            if self.events.is_empty() {
                match self.advance(pkg, lock)? {
                    Adv::More => {}
                    Adv::Over => return Ok(Pc::Over),
                    Adv::Switch(loc) => return Ok(Pc::Switch(loc)),
                }
            }
            let Some(front) = self.events.front_mut() else {
                continue;
            };
            let frame = match &mut front.frame {
                Some(f) => f,
                None => self
                    .stack
                    .last_mut()
                    .expect("a start event has its node on the stack"),
            };
            let (doc, n) = match resolve(pkg, lock, frame)? {
                Ok(at) => at,
                Err(loc) => return Ok(Pc::Switch(loc)),
            };
            let ev = front.ev;
            self.buf.clear();
            let text = match ev {
                Ev::Start => {
                    if doc.kind(n)? == NodeKind::Element && has_hand_text(doc.name(n)?) {
                        let hand = frame.clone();
                        self.events.pop_front();
                        self.progress = self.progress.wrapping_add(1);
                        return Ok(Pc::Hand(hand));
                    }
                    doc.text(n)?
                }
                Ev::End | Ev::Side => {
                    if self.start.is(frame, lock) {
                        None
                    } else {
                        doc.tail(n)?
                    }
                }
            };
            let found = match text {
                Some(t) => {
                    self.buf.push_str(t);
                    true
                }
                None => false,
            };
            self.events.pop_front();
            self.progress = self.progress.wrapping_add(1);
            if found {
                return Ok(Pc::Text);
            }
        }
    }

    fn focus(&self) -> Option<Handle> {
        let frame = match self.events.front() {
            Some(Event { frame: Some(f), .. }) => Some(f),
            _ => self.stack.last(),
        };
        frame.map(|f| f.loc.handle.clone())
    }
}

#[kit::pyclass(
    name = "ElementTextIterator",
    module = "rusty_pptx.oxml.xmlchemy",
    frozen
)]
pub(crate) struct TextIter {
    core: IterCore,
}

/// lxml's `ElementTextIterator` is a class over an `iterwalk`, not a generator: a step that fails
/// leaves it where it was, and the `text` of a hand-written class is read with the walk free, so
/// a callback may step it again. Only the search for the next piece holds the walk.
#[derive(GcRefs)]
struct TextWalk {
    #[gc(skip)]
    state: Mutex<TextSlot>,
}

impl TextIter {
    pub(crate) fn new(
        py: Python<'_>,
        start: &Bound<'_, Element>,
        specs: Option<Vec<TagSpec>>,
        with_tail: bool,
    ) -> PyResult<TextIter> {
        let me = start.get();
        let first_specs = specs.clone();
        let (loc, (hit, pin)) = me.read_at(py, |doc, n| {
            Ok((tag_matches(doc, n, &first_specs)?, doc.pin(n)?))
        })?;
        let node = StoredId(kit::pins::kept(&pin).0);
        let frame = Frame {
            pin,
            loc,
            node,
            stamp: None,
        };
        let mut state = TextState {
            stack: vec![frame.clone()],
            events: VecDeque::new(),
            start: frame,
            specs,
            with_tail,
            buf: String::new(),
            ascending: false,
            progress: 0,
        };
        if hit {
            state.events.push_back(Event {
                ev: Ev::Start,
                frame: None,
            });
        }
        Ok(TextIter {
            core: IterCore::shared(TextWalk {
                state: Mutex::new(TextSlot::Ready(Box::new(state))),
            }),
        })
    }
}

/// Consecutive cross-package switches without stack or event progress before `itertext` gives up.
const MAX_TEXT_SWITCHES: usize = 64;

impl SharedBody for TextWalk {
    fn advance(&self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        loop {
            let Some(mut state) = take_text(&self.state)? else {
                return Ok(None);
            };
            let mut lock = state.focus();
            let mut switches = 0usize;
            let mut progress = state.progress;
            let step = loop {
                let Some(handle) = lock.take() else {
                    break Ok(Pc::Over);
                };
                // The hook runs with no package lock and lets a regression move the focused
                // node before every read, deterministically exercising repeated switches.
                #[cfg(feature = "test-hooks")]
                if let Err(e) = crate::rel_gap::fire(py, "text_iter_before_read") {
                    break Err(e);
                }
                match handle.read_plain(py, |pkg| state.piece(pkg, &handle)) {
                    Ok(Pc::Switch(loc)) => {
                        if let Err(e) = py.check_signals() {
                            break Err(e);
                        }
                        let now = state.progress;
                        if now != progress {
                            progress = now;
                            switches = 0;
                        } else {
                            switches += 1;
                            if switches >= MAX_TEXT_SWITCHES {
                                break Ok(Pc::Switch(loc));
                            }
                        }
                        lock = Some(loc.handle);
                    }
                    other => break other,
                }
            };
            let (settled, outcome) = match step {
                Ok(Pc::Text) => {
                    let text = PyString::new(py, &state.buf).into_any().unbind();
                    (TextSlot::Ready(state), Ok(Got::Text(text)))
                }
                Ok(Pc::Hand(frame)) => (TextSlot::Ready(state), Ok(Got::Hand(frame))),
                Ok(Pc::Over) => (TextSlot::Done, Ok(Got::End)),
                Ok(Pc::Switch(_)) => (
                    TextSlot::Ready(state),
                    Err(PyRuntimeError::new_err("itertext lost track of its node")),
                ),
                Err(e) => (TextSlot::Ready(state), Err(e)),
            };
            drop(put(&self.state, settled));
            match outcome? {
                Got::Text(text) => return Ok(Some(text)),
                Got::Hand(frame) => {
                    if let Some(text) = hand_text(py, &frame)? {
                        return Ok(Some(text));
                    }
                }
                Got::End => return Ok(None),
            }
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, iterator)]
impl TextIter {}

/// The `text` a class that writes it by hand answers, through its wrapper.
fn hand_text(py: Python<'_>, frame: &Frame) -> PyResult<Option<Py<PyAny>>> {
    let el = wrap_pinned(py, &frame.loc, frame.pin.clone())?;
    let text = el.getattr("text")?;
    Ok((!text.is_none()).then(|| text.unbind()))
}

// ----------------------------------------------------------------------------- iterfind()

#[derive(GcRefs)]
enum Cursor {
    Idle,
    Children {
        next: Option<Py<Element>>,
        #[gc(skip)]
        m: TagMatch,
    },
    Depth {
        top: Py<Element>,
        next: Option<Py<Element>>,
        #[gc(skip)]
        m: TagMatch,
    },
}

impl Cursor {
    fn open(py: Python<'_>, plan: &Plan<'_>, input: &Py<Element>) -> PyResult<Cursor> {
        let el = input.get();
        let (tag, depth) = match plan {
            Plan::Children(tag) => (*tag, false),
            Plan::Descendants(tag) => (*tag, true),
            _ => return Ok(Cursor::Idle),
        };
        let (loc, opened) = el.read_at(py, |doc, n| {
            if !elementpath::has_children(doc, n)? {
                return Ok(None);
            }
            let m = elementpath::tag_matcher(tag)?;
            let first = if depth {
                walk::next_match(doc, n, n, |c| Ok(elementpath::tag_hit(doc, &m, c)))?
            } else {
                walk::sibling_match(doc, doc.children(n)?.next(), |c| {
                    Ok(elementpath::tag_hit(doc, &m, c))
                })?
            };
            let first = first.map(|hit| doc.pin_reuse(hit)).transpose()?;
            Ok(Some((m, first)))
        })?;
        let Some((m, first)) = opened else {
            return Ok(Cursor::Idle);
        };
        let next = wrap_pinned_el(py, loc, first)?;
        Ok(if depth {
            Cursor::Depth {
                top: input.clone_ref(py),
                next,
                m,
            }
        } else {
            Cursor::Children { next, m }
        })
    }

    fn pull(&mut self, py: Python<'_>) -> PyResult<Option<Py<Element>>> {
        let (slot, current, loc, found) = match self {
            Cursor::Idle => return Ok(None),
            Cursor::Children { next, m } => {
                let Some(current) = next.take() else {
                    return Ok(None);
                };
                let (loc, found) = current.get().read_at(py, |doc, n| {
                    walk::sibling_match(doc, doc.next_sibling(n)?, |c| {
                        Ok(elementpath::tag_hit(doc, m, c))
                    })?
                    .map(|hit| doc.pin_reuse(hit))
                    .transpose()
                })?;
                (next, current, loc, found)
            }
            Cursor::Depth { top, next, m } => {
                let Some(current) = next.take() else {
                    return Ok(None);
                };
                let top = top.get().pin();
                let (loc, found) = current.get().read_at(py, |doc, n| {
                    let stop = kit::pins::locked(top);
                    walk::next_match(doc, stop, n, |c| Ok(elementpath::tag_hit(doc, m, c)))?
                        .map(|hit| doc.pin_reuse(hit))
                        .transpose()
                })?;
                (next, current, loc, found)
            }
        };
        *slot = wrap_pinned_el(py, loc, found)?;
        Ok(Some(current))
    }
}

#[derive(GcRefs)]
struct PathState {
    source: Option<Py<Element>>,
    cursors: Vec<Cursor>,
}

#[derive(GcRefs)]
struct PathWalk {
    chain: PathState,
    #[gc(skip)]
    steps: Vec<Step>,
}

/// Where the pull of the generator chain stands: asking level `k` for its next element, or
/// handing one (or the end) of level `k` up to the step that consumes it.
enum Pull {
    Down(usize),
    Up(usize, Option<Py<Element>>),
}

impl PathState {
    /// The next element of what the first `top` steps produce, as their generators would; the
    /// chain is walked with a loop, so a path of any length takes the same native stack.
    fn pull(
        &mut self,
        py: Python<'_>,
        steps: &[Step],
        top: usize,
    ) -> PyResult<Option<Py<Element>>> {
        let mut at = Pull::Down(top);
        loop {
            at = match at {
                Pull::Down(0) => Pull::Up(0, self.source.take()),
                Pull::Down(k) => match steps[k - 1].plan() {
                    Plan::Pass | Plan::Map => Pull::Down(k - 1),
                    _ => match self.cursors[k - 1].pull(py)? {
                        Some(el) => Pull::Up(k, Some(el)),
                        None => {
                            self.cursors[k - 1] = Cursor::Idle;
                            Pull::Down(k - 1)
                        }
                    },
                },
                Pull::Up(k, out) if k == top => return Ok(out),
                Pull::Up(k, None) => Pull::Up(k + 1, None),
                Pull::Up(k, Some(input)) => {
                    let step = &steps[k];
                    match step.plan() {
                        Plan::Pass => Pull::Up(k + 1, Some(input)),
                        Plan::Map => {
                            let nodes = input
                                .get()
                                .read(py, |doc, n| elementpath::apply_one(doc, step, n))?;
                            let mut hit = None;
                            for found in nodes {
                                if let Some(el) = wrap_el(py, input.get(), Some(found))? {
                                    hit = Some(el);
                                    break;
                                }
                            }
                            match hit {
                                Some(el) => Pull::Up(k + 1, Some(el)),
                                None => Pull::Down(k),
                            }
                        }
                        plan => {
                            self.cursors[k] = Cursor::open(py, &plan, &input)?;
                            Pull::Down(k + 1)
                        }
                    }
                }
            };
        }
    }
}

#[kit::pyclass(
    name = "_ElementPathIterator",
    module = "rusty_pptx.oxml.xmlchemy",
    frozen
)]
pub(crate) struct PathIter {
    core: IterCore,
}

pub(crate) fn path_iter(start: &Bound<'_, Element>, steps: Vec<Step>) -> PyResult<PathIter> {
    let cursors = steps.iter().map(|_| Cursor::Idle).collect();
    Ok(PathIter {
        core: IterCore::new(PathWalk {
            chain: PathState {
                source: Some(start.clone().unbind()),
                cursors,
            },
            steps,
        }),
    })
}

impl Body for PathWalk {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let top = self.steps.len();
        Ok(self.chain.pull(py, &self.steps, top)?.map(Py::into_any))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, iterator)]
impl PathIter {}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<AncestorIter>(m)?;
    kit::register::<DepthIter>(m)?;
    kit::register::<TextIter>(m)?;
    kit::register::<PathIter>(m)?;
    Ok(())
}
