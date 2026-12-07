//! Test-only package accessors over `Handle`, `registry` and `streams` (`--features
//! test-hooks`): enough surface to drive the lock and identity rules before the public
//! classes exist.

use crate::kit;
use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::OnceLock;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};

use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};
use rusty_pptx_core::error::{Error, Result};
use rusty_pptx_core::opc::constants::rt;
use rusty_pptx_core::opc::{Owner, PackUri, Package, PartId};
use rusty_pptx_core::qn;
use rusty_pptx_core::xml::{NodeId, PinGuard, QName};

use crate::handle::{self, Handle, Pair};
use crate::lease::PartKey;
use crate::values::{LengthCls, length};
use crate::{registry, streams};

pub struct Counting;

static ALLOCS: AtomicU64 = AtomicU64::new(0);
/// Bytes the extension has allocated and not freed.
static LIVE: AtomicU64 = AtomicU64::new(0);

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        ALLOCS.fetch_add(1, Ordering::Relaxed);
        LIVE.fetch_add(layout.size() as u64, Ordering::Relaxed);
        unsafe { System.alloc(layout) }
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        LIVE.fetch_sub(layout.size() as u64, Ordering::Relaxed);
        unsafe { System.dealloc(ptr, layout) }
    }
    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        ALLOCS.fetch_add(1, Ordering::Relaxed);
        LIVE.fetch_add(new_size as u64, Ordering::Relaxed);
        LIVE.fetch_sub(layout.size() as u64, Ordering::Relaxed);
        unsafe { System.realloc(ptr, layout, new_size) }
    }
}

static HOLDING: AtomicBool = AtomicBool::new(false);

fn cx() -> QName {
    static CX: OnceLock<QName> = OnceLock::new();
    CX.get_or_init(|| QName::from_parts(None, "cx")).clone()
}

fn sld_sz(pkg: &Package) -> Result<(PartId, NodeId)> {
    let part = pkg.main_part()?;
    let doc = pkg.xml(part)?;
    let node = doc
        .first_child_named(doc.root(), &qn!("p:sldSz"))?
        .ok_or_else(|| Error::Key("p:sldSz".into()))?;
    Ok((part, node))
}

fn slide_width(pkg: &Package) -> Result<i64> {
    let (part, node) = sld_sz(pkg)?;
    let text = pkg.xml(part)?.attr(node, &cx())?.unwrap_or("0");
    text.parse()
        .map_err(|_| Error::Value(format!("bad cx {text:?}")))
}

fn set_slide_width(pkg: &mut Package, value: i64) -> Result<()> {
    let (part, node) = sld_sz(pkg)?;
    pkg.xml_mut(part)?.set_attr(node, cx(), &value.to_string())
}

fn find(pkg: &Package, partname: &str) -> Result<PartId> {
    pkg.parts()
        .find(|(id, _)| pkg.partname(*id).as_str() == partname)
        .map(|(id, _)| id)
        .ok_or_else(|| Error::Key(partname.to_owned()))
}

#[kit::pyclass(module = "rusty_pptx._native", frozen, weakref)]
struct _TestPackage {
    #[gc(skip)]
    handle: Handle,
}

#[guard_macros::guarded_methods]
#[kit::pymethods()]
impl _TestPackage {
    #[staticmethod]
    fn open(py: Python<'_>, src: &Bound<'_, PyAny>) -> PyResult<Self> {
        Ok(_TestPackage {
            handle: Handle::new(streams::open(py, src)?),
        })
    }

    #[staticmethod]
    fn default(py: Python<'_>) -> PyResult<Self> {
        let pkg = py
            .detach(Package::default_template)
            .map_err(|e| crate::errors::to_py_err(py, e))?;
        Ok(_TestPackage {
            handle: Handle::new(pkg),
        })
    }

    fn save(&self, py: Python<'_>, dst: &Bound<'_, PyAny>) -> PyResult<()> {
        streams::save(py, &self.handle, dst)
    }

    #[getter]
    fn key(&self) -> u64 {
        self.handle.key()
    }

    #[getter]
    fn get_slide_width(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let emu = self.handle.read(py, slide_width)?;
        length(py, LengthCls::Emu, emu)
    }

    #[setter]
    fn set_slide_width(&self, py: Python<'_>, value: i64) -> PyResult<()> {
        self.handle.write(py, |pkg| set_slide_width(pkg, value))
    }

    fn blob<'py>(&self, py: Python<'py>, partname: &str) -> PyResult<Bound<'py, PyBytes>> {
        let blob = self
            .handle
            .read(py, |pkg| Ok(pkg.blob(find(pkg, partname)?)?.into_owned()))?;
        Ok(PyBytes::new(py, &blob))
    }

    /// `part.blob = stream.read()` with the read done before the lock is taken.
    fn set_blob_from(
        &self,
        py: Python<'_>,
        partname: &str,
        stream: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let blob = stream
            .call_method0("read")?
            .cast::<PyBytes>()?
            .as_bytes()
            .to_vec();
        self.handle.write(py, |pkg| {
            let id = find(pkg, partname)?;
            pkg.set_blob(id, blob)
        })
    }

    /// `self.slide_width = other.slide_width` under both locks.
    fn copy_slide_width_from(&self, py: Python<'_>, other: &_TestPackage) -> PyResult<()> {
        Handle::write_pair(py, &self.handle, &other.handle, |pair| match pair {
            Pair::Same(_) => Ok(()),
            Pair::Two(dst, src) => set_slide_width(dst, slide_width(src)?),
        })
    }

    /// Holds the lock for `seconds` with the GIL released.
    fn hold(&self, py: Python<'_>, seconds: f64) {
        self.handle.hold(py, seconds, &HOLDING);
    }

    /// Holds the lock for `seconds` with the GIL released, then panics under it.
    fn hold_then_panic(&self, py: Python<'_>, seconds: f64) {
        self.handle.hold_then_panic(py, seconds, &HOLDING);
    }

    fn panic_under_lock(&self, py: Python<'_>) -> PyResult<()> {
        self.handle
            .write(py, |_| -> Result<()> { panic!("deliberate") })
    }

    /// Calls `callback` from inside a read closure, breaking the lock rule on purpose.
    fn call_under_lock(&self, py: Python<'_>, callback: Py<PyAny>) -> PyResult<()> {
        self.handle.read(py, move |_| {
            Python::attach(|py| callback.call0(py).map(drop))
                .map_err(|e| Error::External(Box::new(e)))
        })
    }

    /// `part.partname = PackURI(new)`.
    fn rename_part(&self, py: Python<'_>, old: &str, new: &str) -> PyResult<()> {
        let new = PackUri::new(new.to_owned()).map_err(|e| crate::errors::to_py_err(py, e))?;
        self.handle.write(py, |pkg| {
            let id = find(pkg, old)?;
            pkg.set_partname(id, new);
            Ok(())
        })
    }

    /// `main_document_part.relate_to(target, RT.HYPERLINK, is_external=True)`.
    fn add_hyperlink(&self, py: Python<'_>, target: &str) -> PyResult<String> {
        self.handle.write(py, |pkg| {
            let main = pkg.main_part()?;
            Ok(pkg
                .rels_mut(Owner::Part(main))
                .get_or_add_ext_rel(rt::HYPERLINK, target))
        })
    }

    /// The element at child-index `path` below the main part's root, weakly interned.
    fn element<'py>(&self, py: Python<'py>, path: Vec<isize>) -> PyResult<Bound<'py, PyAny>> {
        let node = self.handle.read(py, |pkg| {
            let part = pkg.main_part()?;
            let doc = pkg.xml(part)?;
            let mut node = doc.root();
            for &i in &path {
                node = doc
                    .child_at(node, i)?
                    .ok_or_else(|| Error::Index("child index out of range".into()))?;
            }
            Ok((part, node))
        })?;
        registry::interned(py, node.1, || {
            let (part, id) = node;
            let pin = self.handle.read(py, move |pkg| pkg.xml(part)?.pin(id))?;
            kit::new(
                py,
                _TestElement {
                    handle: self.handle.clone(),
                    part: PartKey::new(node.0),
                    pin,
                    registered: Default::default(),
                },
            )
        })
    }
}

#[kit::pyclass(module = "rusty_pptx._native", frozen, weakref)]
struct _TestElement {
    #[gc(skip)]
    handle: Handle,
    #[gc(skip)]
    part: PartKey,
    #[gc(skip)]
    pin: PinGuard,
    #[gc(skip)]
    registered: registry::Registered,
}

impl registry::Wrapper for _TestElement {
    fn registered(&self) -> &registry::Registered {
        &self.registered
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods()]
impl _TestElement {
    #[getter]
    fn tag(&self, py: Python<'_>) -> PyResult<String> {
        let part = self.part.id(py, &self.handle);
        self.handle.read(py, |pkg| {
            let node = crate::kit::pins::locked(&self.pin);
            Ok(pkg.xml(part)?.name(node)?.clark())
        })
    }

    #[getter]
    fn package_key(&self) -> u64 {
        self.handle.key()
    }
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _handle_stats(py: Python<'_>) -> PyResult<Bound<'_, PyDict>> {
    use handle::stats::{CONTENDED, DETACHED, FAST};
    let d = PyDict::new(py);
    d.set_item("fast", FAST.load(Ordering::Relaxed))?;
    d.set_item("contended", CONTENDED.load(Ordering::Relaxed))?;
    d.set_item("detached", DETACHED.load(Ordering::Relaxed))?;
    d.set_item("rust_allocs", ALLOCS.load(Ordering::Relaxed))?;
    d.set_item("rust_live", LIVE.load(Ordering::Relaxed))?;
    d.set_item(
        "wrappers",
        crate::element::stats::WRAPPERS.load(Ordering::Relaxed),
    )?;
    d.set_item("pins", rusty_pptx_core::xml::pins_created())?;
    Ok(d)
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _handle_stats_reset() {
    use handle::stats::{CONTENDED, DETACHED, FAST};
    for counter in [&FAST, &CONTENDED, &DETACHED, &ALLOCS] {
        counter.store(0, Ordering::Relaxed);
    }
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pair_test_seam(pause_us: u64, unordered: bool) {
    handle::seam::PAUSE_US.store(pause_us, Ordering::Relaxed);
    handle::seam::UNORDERED.store(unordered, Ordering::Relaxed);
}

/// Holds an `OpcPackage`'s lock for `seconds` with the GIL released.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _hold_opc_package(
    py: Python<'_>,
    package: &Bound<'_, crate::parts::OpcPackage>,
    seconds: f64,
) -> PyResult<()> {
    package.get().handle()?.hold(py, seconds, &HOLDING);
    Ok(())
}

/// Holds the package of `element` for `seconds` with the GIL released.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _hold_element_package(
    py: Python<'_>,
    element: &Bound<'_, crate::element::Element>,
    seconds: f64,
) {
    element.get().loc().handle.hold(py, seconds, &HOLDING);
}

/// Frees the detached subtrees of `element`'s document that no pin keeps, as a sweep between two
/// edits would; the number of slots freed.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _reclaim_element_arena(
    py: Python<'_>,
    element: &Bound<'_, crate::element::Element>,
) -> PyResult<usize> {
    element.get().write(py, |doc, _| Ok(doc.reclaim()))
}

/// The nodes `element`'s document holds, removed ones that were not freed included.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _arena_nodes(py: Python<'_>, element: &Bound<'_, crate::element::Element>) -> PyResult<usize> {
    element.get().read(py, |doc, _| Ok(doc.live_node_count()))
}

/// How many of the ids of `root`'s children, held as raw ids while `during` runs, are still
/// nodes afterwards. `route` says how they were had: from the wrappers of `held`, which is then
/// emptied so that no pin is left, or by reading the document through one of the ways to a
/// package.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _ids_across_a_call(
    py: Python<'_>,
    root: &Bound<'_, crate::element::Element>,
    held: &Bound<'_, PyList>,
    other: &Bound<'_, crate::element::Element>,
    route: &str,
    during: &Bound<'_, PyAny>,
) -> PyResult<usize> {
    let (loc, beside) = (root.get().loc(), other.get().loc());
    let part = loc.part(py);
    let children = move |pkg: &Package| -> Result<Vec<NodeId>> {
        let doc = pkg.xml(part)?;
        Ok(doc.children(doc.root())?.collect())
    };
    let ids = match route {
        "pins" => {
            let mut ids = Vec::new();
            for item in held.iter() {
                ids.push(item.cast::<crate::element::Element>()?.get().node_id());
            }
            ids
        }
        "read" => loc.handle.read(py, children)?,
        "plain" => loc.handle.read_plain(py, children)?,
        "detached" => loc.handle.read_detached(py, children)?,
        "pair" => Handle::write_pair(py, &loc.handle, &beside.handle, move |pair| match pair {
            Pair::Two(pkg, _) => children(pkg),
            Pair::Same(_) => Err(Error::Value("two packages are asked for".into())),
        })?,
        _ => return Err(pyo3::exceptions::PyValueError::new_err("unknown route")),
    };
    held.call_method0("clear")?;
    during.call0()?;
    loc.handle.read(py, move |pkg| {
        let doc = pkg.xml(part)?;
        Ok(ids.iter().filter(|&&n| doc.kind(n).is_ok()).count())
    })
}

/// Arms the gate: the next two-package write stops after counting itself and before changing
/// anything, until `_gate_open`. It needs the detached path, so `_pair_test_seam(1, False)` first.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _gate_arm() {
    handle::seam::GATE.store(1, Ordering::SeqCst);
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _gate_reached() -> bool {
    handle::seam::GATE.load(Ordering::SeqCst) == 2
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _gate_open() {
    handle::seam::GATE.store(0, Ordering::SeqCst);
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _holding() -> bool {
    HOLDING.load(Ordering::SeqCst)
}

/// What the package behind an `OpcPackage` or an element holds ([`Package::census`]).
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _package_census<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyDict>> {
    let py = obj.py();
    let handle = match obj.cast::<crate::parts::OpcPackage>() {
        Ok(package) => package.get().handle()?.clone(),
        Err(_) => obj.cast::<crate::element::Element>()?.get().loc().handle,
    };
    let census = handle.read(py, |pkg| Ok(pkg.census()))?;
    let d = PyDict::new(py);
    d.set_item("slots", census.slots)?;
    d.set_item("parts", census.parts)?;
    d.set_item("documents", census.documents)?;
    d.set_item("rel_states", census.rel_states)?;
    d.set_item("blob_bytes", census.blob_bytes)?;
    Ok(d)
}

/// Has a bare part id the way `route` names (`"loc"`, from an element's location; `"lease"`, from
/// a part object or a relationship collection), lets go of the object, runs `during` and answers
/// whether the id still names its part: nothing but the running call's record of the package
/// keeps it.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _part_id_across_a_call(
    py: Python<'_>,
    holder: &Bound<'_, PyList>,
    route: &str,
    during: &Bound<'_, PyAny>,
) -> PyResult<bool> {
    let item = holder.get_item(0)?;
    let (handle, part) = match route {
        "loc" => {
            let loc = item.cast::<crate::element::Element>()?.get().loc();
            let part = loc.part(py);
            (loc.handle, part)
        }
        "lease" => crate::parts::leased_part_for_test(&item)?,
        _ => return Err(pyo3::exceptions::PyValueError::new_err("unknown route")),
    };
    drop(item);
    during.call0()?;
    handle.read(py, move |pkg| Ok(pkg.try_part(part).is_ok()))
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _registry_size() -> usize {
    registry::size()
}

/// Reaches Python from inside a lock closure, which the runtime guard must refuse.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _lock_rule_violation(py: Python<'_>) -> PyResult<()> {
    let handle =
        Handle::new(Package::default_template().map_err(|e| crate::errors::to_py_err(py, e))?);
    let inner = handle.read(py, |pkg| {
        let node = pkg.xml(pkg.main_part()?)?.root();
        let refused = Python::attach(|py| {
            registry::interned::<_TestElement>(py, node, || {
                Err(pyo3::exceptions::PyRuntimeError::new_err(
                    "the guard let a closure reach Python",
                ))
            })
            .map(|_| ())
            .map_err(|e| e.to_string())
        });
        Ok(refused)
    })?;
    inner.map_err(pyo3::exceptions::PyRuntimeError::new_err)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<_TestPackage>(m)?;
    kit::register::<_TestElement>(m)?;
    kit::register_function(m, _handle_stats_kit)?;
    kit::register_function(m, _handle_stats_reset_kit)?;
    kit::register_function(m, _pair_test_seam_kit)?;
    kit::register_function(m, _holding_kit)?;
    kit::register_function(m, _hold_opc_package_kit)?;
    kit::register_function(m, _hold_element_package_kit)?;
    kit::register_function(m, _gate_arm_kit)?;
    kit::register_function(m, _gate_reached_kit)?;
    kit::register_function(m, _gate_open_kit)?;
    kit::register_function(m, _reclaim_element_arena_kit)?;
    kit::register_function(m, _arena_nodes_kit)?;
    kit::register_function(m, _package_census_kit)?;
    kit::register_function(m, _ids_across_a_call_kit)?;
    kit::register_function(m, _part_id_across_a_call_kit)?;
    kit::register_function(m, _registry_size_kit)?;
    kit::register_function(m, _lock_rule_violation_kit)?;
    Ok(())
}
