//! `pptx.opc.package`: `OpcPackage`, `Part`, `XmlPart`, `PartFactory`'s native half,
//! `_Relationships` and `_Relationship`.
//!
//! A part is either *bound* to a Rust package (its state is the package's) or *local*, a plain
//! object holding what its constructor was given: that is what a part is while `PartFactory`
//! is still loading a package, and what `Part(None, None, None, b"blob")` is. Binding moves
//! the state into the package and keeps the Python object, so identity survives.
//!
//! Python objects for parts are kept by the package for as long as it lives, so a subclass
//! instance keeps its state; the cycle package, part, package is visible to the garbage collector.
//!
//! A *managed* part lives as upstream's does instead: the package finds it through a weak
//! reference, each relationship to it keeps it through the relationship object its source's
//! collection holds from the moment the relationship is made, and it keeps its own collection (see
//! [`crate::lease`]). A part that joins an open package is managed from the start. A part read
//! from a file becomes managed when upstream could free it: when a removed relationship cuts it
//! off from the package, or when reading the package again replaces it.

#![allow(non_snake_case)]

use crate::kit::iter::{Body, IterCore, SharedBody};
use crate::kit::{self, GcRefs};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock};

use parking_lot::Mutex;
use pyo3::exceptions::{PyAssertionError, PyAttributeError, PyTypeError, PyValueError};
use pyo3::ffi;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::pybacked::PyBackedBytes;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyBool, PyBytes, PyDict, PyIterator, PyList, PySet, PyString, PyTuple, PyType,
    PyWeakrefMethods, PyWeakrefReference,
};
use rustc_hash::{FxHashMap, FxHashSet};
use rusty_pptx_core::error::{Error, Result};
use rusty_pptx_core::opc::constants::{rt, rtm};
use rusty_pptx_core::opc::oxml as ropc;
use rusty_pptx_core::opc::{
    Blob, DictSlots, Hold, LoadHook, Owner, PackUri, Package, PartBody, PartId, PartKind,
    PartRegistry, Rel, RelLazy, Rels, Target,
};
use rusty_pptx_core::xml::Document;

use crate::element::{self, Element, Loc};
use crate::errors::to_py_err;
use crate::handle::Handle;
use crate::kit::args::wrong_count;
use crate::lease::{PartKey, PartLease, RelsLease};
use crate::locks::put;
use crate::values::pack_uri;
use crate::{registry, streams};

const MODULE: &str = "rusty_pptx.opc.package";

static PACK_URI: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static RELS_CLASS: PyOnceLock<Py<PyType>> = PyOnceLock::new();

use crate::kit::typename::type_name;

fn external(e: PyErr) -> Error {
    Error::External(Box::new(e))
}

fn is_pack_uri(py: Python<'_>, obj: &Bound<'_, PyAny>) -> PyResult<bool> {
    let cls = PACK_URI.import(py, "rusty_pptx.opc.packuri", "PackURI")?;
    obj.is_instance(cls)
}

fn rels_class(py: Python<'_>) -> PyResult<&Bound<'_, PyType>> {
    RELS_CLASS.import(py, MODULE, "_Relationships")
}

fn new_blank<'py>(cls: &Bound<'py, PyType>) -> PyResult<Bound<'py, PyAny>> {
    cls.call_method1("__new__", (cls,))
}

/// The state of a `_Relationships` object, read the way `object.__getattribute__` reads, so no
/// method of a subclass runs; `None` for any other object and before one is given.
fn held_state<'py>(collection: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, Relationships>>> {
    let py = collection.py();
    let name = intern!(py, "_kit_state");
    // SAFETY: both objects are live; the call returns a new reference or null with an error set.
    let held = unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            ffi::PyObject_GenericGetAttr(collection.as_ptr(), name.as_ptr()),
        )
    };
    match held {
        Ok(held) => Ok(held.cast_into::<Relationships>().ok()),
        Err(e) if e.is_instance_of::<PyAttributeError>(py) => Ok(None),
        Err(e) => Err(e),
    }
}

/// The state of a `_Relationships` object, made empty on the first read of one that has none, as
/// upstream's `_rels` lazyproperty makes its dictionary. A copy of the object made before that has
/// its own; one made afterwards shares it.
fn state_of<'py>(collection: &Bound<'py, PyAny>) -> PyResult<Bound<'py, Relationships>> {
    if let Some(held) = held_state(collection)? {
        return Ok(held);
    }
    let py = collection.py();
    let state = kit::new(
        py,
        Relationships {
            written: crate::kit::gc::Written::new(),
            state: Mutex::new(RelsState::Standalone {
                entries: Vec::new(),
                slots: DictSlots::default(),
            }),
            cache: Mutex::new(FxHashMap::default()),
        },
    )?;
    set_own(collection, intern!(py, "_kit_state"), state.as_any())?;
    Ok(state)
}

/// `object.__setattr__(obj, name, value)`.
fn set_own(
    obj: &Bound<'_, PyAny>,
    name: &Bound<'_, PyString>,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    // SAFETY: all three objects are live; a failure sets an error.
    let done = unsafe { ffi::PyObject_GenericSetAttr(obj.as_ptr(), name.as_ptr(), value.as_ptr()) };
    if done != 0 {
        return Err(PyErr::fetch(obj.py()));
    }
    Ok(())
}

fn bytes_like(obj: &Bound<'_, PyAny>) -> PyResult<Vec<u8>> {
    let py = obj.py();
    if obj.is_instance_of::<PyBytes>()
        || obj.is_instance_of::<pyo3::types::PyByteArray>()
        || obj.is_instance_of::<pyo3::types::PyMemoryView>()
    {
        return py.get_type::<PyBytes>().call1((obj,))?.extract();
    }
    Err(PyTypeError::new_err(format!(
        "a bytes-like object is required, not '{}'",
        type_name(obj)
    )))
}

fn python_blob<'py>(py: Python<'py>, bytes: &Blob) -> Bound<'py, PyBytes> {
    match bytes.backing::<PyBackedBytes>() {
        Some(backing) => backing.into_pyobject(py).unwrap(),
        None => PyBytes::new(py, bytes),
    }
}

/// Exact bytes are immutable and can back native reads directly. Other values stay on the
/// Python part and are consulted by the writer at the member's turn.
fn split_blob(blob: &Bound<'_, PyAny>) -> (Blob, Option<ForeignBlob>) {
    if let Ok(bytes) = blob.cast_exact::<PyBytes>() {
        return (Blob::shared(PyBackedBytes::from(bytes.clone())), None);
    }
    let foreign = if blob.is_none() {
        ForeignBlob::None
    } else {
        ForeignBlob::Object(blob.clone().unbind())
    };
    (Vec::new().into(), Some(foreign))
}

// ----------------------------------------------------------------------------- class table

#[derive(GcRefs)]
struct ClassEntry {
    class: Py<PyAny>,
    python_load: bool,
}

#[derive(Default, GcRefs)]
struct Classes(Mutex<Vec<ClassEntry>>);

impl Classes {
    fn class_of(&self, py: Python<'_>, id: u32) -> Option<Py<PyAny>> {
        self.0
            .lock()
            .get(id as usize)
            .map(|c| c.class.clone_ref(py))
    }

    /// The id of `class`, registering it on first sight.
    fn register(&self, py: Python<'_>, class: &Bound<'_, PyAny>, python_load: bool) -> u32 {
        let mut table = self.0.lock();
        if let Some(i) = table
            .iter()
            .position(|c| c.class.bind(py).is(class) && c.python_load == python_load)
        {
            return i as u32;
        }
        table.push(ClassEntry {
            class: class.clone().unbind(),
            python_load,
        });
        (table.len() - 1) as u32
    }

    fn python_load(&self, id: u32) -> bool {
        self.0
            .lock()
            .get(id as usize)
            .is_some_and(|c| c.python_load)
    }
}

fn first_definer<'py>(cls: &Bound<'py, PyType>, name: &str) -> PyResult<Option<Bound<'py, PyAny>>> {
    for k in cls.getattr("__mro__")?.try_iter()? {
        let k = k?;
        if k.getattr("__dict__")?.contains(name)? {
            return Ok(Some(k));
        }
    }
    Ok(None)
}

/// Whether some class of `ty`'s MRO other than the classes the binding builds defines `__new__`
/// in Python; the natively built classes carry a builtin `__new__`.
fn defines_new_in_python(py: Python<'_>, ty: &Bound<'_, PyType>) -> PyResult<bool> {
    let Some(owner) = first_definer(ty, "__new__")? else {
        return Ok(false);
    };
    let found = owner.getattr("__dict__")?.get_item("__new__")?;
    let builtin = py.import("types")?.getattr("BuiltinFunctionType")?;
    Ok(!found.is_instance(&builtin)?)
}

/// A class needs Python at open when it defines `load`, `__init__`, `__new__` or `__del__`
/// itself, or its metaclass calls it differently from `type`.
fn needs_python(py: Python<'_>, cls: &Bound<'_, PyAny>) -> PyResult<bool> {
    let Ok(ty) = cls.clone().cast_into::<PyType>() else {
        return Ok(true);
    };
    let native = [
        py.get_type::<Part>().into_any(),
        py.get_type::<XmlPart>().into_any(),
        py.get_type::<RelatableMixin>().into_any(),
        py.get_type::<crate::image::ImagePart>().into_any(),
    ];
    let object = py.get_type::<pyo3::types::PyAny>().into_any();
    for name in ["load", "__init__", "__del__"] {
        if let Some(owner) = first_definer(&ty, name)?
            && !owner.is(&object)
            && !native.iter().any(|n| n.is(&owner))
        {
            return Ok(true);
        }
    }
    if defines_new_in_python(py, &ty)? {
        return Ok(true);
    }
    let meta = ty.get_type();
    let type_type = py.get_type::<PyType>().into_any();
    Ok(first_definer(&meta, "__call__")?.is_some_and(|owner| !owner.is(&type_type)))
}

/// A part class that defines `blob` itself: `PackageWriter` reads the property, so a save does.
fn overrides_blob_type(py: Python<'_>, ty: &Bound<'_, PyType>) -> PyResult<bool> {
    let native = [
        py.get_type::<Part>().into_any(),
        py.get_type::<XmlPart>().into_any(),
    ];
    Ok(first_definer(ty, "blob")?.is_some_and(|owner| !native.iter().any(|n| n.is(&owner))))
}

fn overrides_blob(py: Python<'_>, part: &Bound<'_, PyAny>) -> PyResult<bool> {
    overrides_blob_type(py, &part.get_type())
}

/// Whether opening must use the loader that dispatches relationship methods on Python parts.
fn has_relationship_loader_override(py: Python<'_>) -> PyResult<bool> {
    let factory = py.import(MODULE)?.getattr("PartFactory")?;
    let table = factory.getattr("part_type_for")?;
    let Some(table) = table.cast::<PyDict>().ok() else {
        return Ok(false);
    };
    let stock = py.get_type::<Part>();
    for class in table.values() {
        if let Ok(class) = class.cast::<PyType>()
            && first_definer(class, "load_rels_from_xml")?.is_some_and(|owner| !owner.is(&stock))
        {
            return Ok(true);
        }
    }
    Ok(false)
}

fn classify(py: Python<'_>, classes: &Classes, content_type: &str) -> PyResult<PartKind> {
    let module = py.import(MODULE)?;
    let factory = module.getattr("PartFactory")?;
    let cls = factory.call_method1("_part_cls_for", (content_type,))?;
    if cls.is(py.get_type::<Part>()) {
        return Ok(PartKind::Part);
    }
    let python_load = needs_python(py, &cls)?;
    let xml = match cls.clone().cast_into::<PyType>() {
        Ok(ty) => ty.is_subclass(&py.get_type::<XmlPart>())?,
        Err(_) => false,
    };
    let id = classes.register(py, &cls, python_load);
    Ok(PartKind::Custom {
        id,
        xml: xml && !python_load,
    })
}

struct PyRegistry(Arc<Classes>);

impl PartRegistry for PyRegistry {
    fn class_for(&self, _content_type: &str) -> PartKind {
        PartKind::Part
    }

    fn try_class_for(&self, content_type: &str) -> Result<PartKind> {
        Python::attach(|py| classify(py, &self.0, content_type)).map_err(external)
    }
}

struct PyHook {
    classes: Arc<Classes>,
    package: Py<PyAny>,
    objects: Vec<(PackUri, Py<PyAny>)>,
    warnings: Vec<String>,
    /// What the first custom `load` that returned a non-part raised, held until the other parts
    /// are loaded: upstream's loader checks its results only after building all of them.
    refused: Option<PyErr>,
}

impl LoadHook for PyHook {
    fn warn(&mut self, message: &str) {
        self.warnings.push(message.to_owned());
    }

    fn warn_checked(&mut self, message: &str) -> Result<()> {
        Python::attach(|py| -> PyResult<()> {
            let warn = py.import("warnings")?.getattr("warn")?;
            let category = py.get_type::<pyo3::exceptions::PyUserWarning>();
            warn.call1((message, &category))?;
            Ok(())
        })
        .map_err(external)
    }

    fn load_part(
        &mut self,
        partname: &PackUri,
        content_type: &str,
        kind: PartKind,
        blob: Blob,
        tree: Option<Document>,
    ) -> Result<PartBody> {
        let default = |blob: Blob, tree: Option<Document>| match tree {
            Some(doc) => PartBody::from_tree(doc),
            None => PartBody::Opaque { bytes: blob },
        };
        let PartKind::Custom { id, .. } = kind else {
            return Ok(default(blob, tree));
        };
        if !self.classes.python_load(id) {
            return Ok(default(blob, tree));
        }
        let loaded = Python::attach(|py| -> PyResult<Loaded> {
            let class = self
                .classes
                .class_of(py, id)
                .ok_or_else(|| PyValueError::new_err("unknown part class"))?;
            let obj = class.bind(py).call_method1(
                "load",
                (
                    pack_uri(py, partname.as_str())?,
                    content_type,
                    self.package.clone_ref(py),
                    python_blob(py, &blob),
                ),
            )?;
            if obj.cast::<Part>().is_err() {
                return Ok(Loaded::Refused(not_a_part(&obj)));
            }
            let body = body_of_loaded(py, &obj)?;
            Ok(Loaded::Part(body, obj.unbind()))
        })
        .map_err(external)?;
        match loaded {
            Loaded::Part(body, obj) => {
                self.objects.push((partname.clone(), obj));
                Ok(body)
            }
            Loaded::Refused(error) => {
                self.refused.get_or_insert(error);
                Ok(PartBody::opaque(Vec::new()))
            }
        }
    }
}

#[allow(clippy::large_enum_variant)]
enum Loaded {
    Part(PartBody, Py<PyAny>),
    Refused(PyErr),
}

fn not_a_part(obj: &Bound<'_, PyAny>) -> PyErr {
    PyAttributeError::new_err(format!(
        "'{}' object has no attribute 'load_rels_from_xml'",
        type_name(obj)
    ))
}

/// What a part object `load` returned stands for in the package being built.
fn body_of_loaded(py: Python<'_>, obj: &Bound<'_, PyAny>) -> PyResult<PartBody> {
    let part = obj.cast::<Part>().map_err(|_| not_a_part(obj))?;
    let local = part.get().local_snapshot(py)?;
    match (local.element, local.blob) {
        (Some(element), _) => {
            let el = element.bind(py).cast::<Element>().map_err(|_| {
                PyTypeError::new_err("an XmlPart element must be a BaseOxmlElement")
            })?;
            let doc = take_scratch_doc(py, el.get())?;
            Ok(PartBody::from_tree(doc))
        }
        (None, blob) => {
            let blob = blob.bind(py);
            if blob.is_none() {
                Ok(PartBody::opaque(Vec::new()))
            } else {
                Ok(PartBody::opaque(bytes_like(blob)?))
            }
        }
    }
}

/// The tree of a scratch document, with `el` as its root.
fn take_scratch_doc(py: Python<'_>, el: &Element) -> PyResult<Document> {
    el.write_package(py, |pkg, part, node| {
        if !element::is_scratch_part(pkg, part) {
            return Err(Error::NotImplemented(
                "an element that belongs to a part cannot become another part's element".into(),
            ));
        }
        let doc = pkg.xml_mut(part)?;
        if doc.root() != node {
            doc.swap_root(node)?;
        }
        let empty = Document::parse(b"<_/>")?;
        match pkg.replace_body(part, PartBody::from_document(empty)) {
            PartBody::Xml { tree, .. } => Ok(tree),
            PartBody::Opaque { .. } | PartBody::Released => {
                Err(Error::Value("not an XML part".into()))
            }
        }
    })
}

/// The chain of a part that is not set up yet, for a native subclass of `Part` to extend.
pub(crate) fn blank_part() -> PyClassInitializer<Part> {
    PyClassInitializer::from(RelatableMixin).add_subclass(Part::blank())
}

/// The chain of a package that is not opened yet, for a native subclass of `OpcPackage`.
pub(crate) fn blank_package() -> PyClassInitializer<OpcPackage> {
    PyClassInitializer::from(RelatableMixin).add_subclass(OpcPackage {
        written: crate::kit::gc::Written::new(),
        handle: OnceLock::new(),
        file: Mutex::new(None),
        tables: Mutex::new(Tables::default()),
        classes: Mutex::new(Arc::new(Classes::default())),
        loading: AtomicBool::new(false),
        has_invalid_content_type: AtomicBool::new(false),
    })
}

/// The chain of a part that is not set up yet, for a native subclass of `XmlPart` to extend.
pub(crate) fn blank_xml_part() -> PyClassInitializer<XmlPart> {
    PyClassInitializer::from(RelatableMixin)
        .add_subclass(Part::blank())
        .add_subclass(XmlPart)
}

// ----------------------------------------------------------------------------- the mixin

#[kit::pyclass(
    name = "_RelatableMixin",
    module = "rusty_pptx.opc.package",
    subclass,
    frozen
)]
pub struct RelatableMixin;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.package._RelatableMixin", gc)]
impl RelatableMixin {
    fn part_related_by<'py>(
        slf: &Bound<'py, Self>,
        reltype: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_rels")?
            .call_method1("part_with_reltype", (reltype,))
    }

    #[pyo3(
        signature = (target, reltype, is_external=Python::attach(|py| PyBool::new(py, false).to_owned().into_any().unbind()))
    )]
    fn relate_to<'py>(
        slf: &Bound<'py, Self>,
        target: &Bound<'py, PyAny>,
        reltype: &Bound<'py, PyAny>,
        is_external: Py<PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        if target.is_instance_of::<PyString>() {
            if !is_external.bind(slf.py()).is_truthy()? {
                return Err(PyAssertionError::new_err(()));
            }
            return slf
                .getattr("_rels")?
                .call_method1("get_or_add_ext_rel", (reltype, target));
        }
        slf.getattr("_rels")?
            .call_method1("get_or_add", (reltype, target))
    }

    fn related_part<'py>(
        slf: &Bound<'py, Self>,
        rId: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_rels")?.get_item(rId)?.getattr("target_part")
    }

    fn target_ref<'py>(
        slf: &Bound<'py, Self>,
        rId: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_rels")?.get_item(rId)?.getattr("target_ref")
    }

    // The base is traversed and cleared by functions of its own: PyO3 finds a class's base
    // slot by comparing function addresses, and the linker folds identical functions into one,
    // so two classes of a chain without distinct slots send the walk round in circles.
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_rels")]
fn relatable_mixin_rels(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Err(pyo3::exceptions::PyNotImplementedError::new_err(format!(
        "`{}` must implement `.rels`",
        type_name(slf)
    )))
}

// ----------------------------------------------------------------------------- the package

/// What a relationship of a bound collection points at, as read under the lock.
enum Linked3 {
    Part(PartId),
    Url(String),
    Object(u32),
}

/// A relationship of a bound collection as read under the lock; `lazy` is shared by the
/// package's relationship and every object made from it, so it says which relationship an
/// object stands for when an rId has been used twice.
struct RelData {
    base: String,
    id: String,
    reltype: String,
    target: Linked3,
    lazy: Arc<RelLazy>,
}

impl RelData {
    fn of(rel: &Rel) -> Self {
        RelData {
            base: rel.base_uri().to_owned(),
            id: rel.rId().to_owned(),
            reltype: rel.reltype().to_owned(),
            target: match rel.target() {
                Target::Part(id) => Linked3::Part(*id),
                Target::External(url) => Linked3::Url(url.clone()),
                Target::Object(token) => Linked3::Object(*token),
            },
            lazy: rel.lazy().clone(),
        }
    }
}

fn part_targets(rels: &Rels) -> Vec<PartId> {
    rels.iter().filter_map(|r| r.target_part().ok()).collect()
}

/// What a relationship target resolves to in a package.
pub(crate) enum Linked {
    Part(PartId),
    Object(u32),
}

/// How the package finds an object of a part.
#[derive(GcRefs)]
enum Kept {
    /// For as long as the package lives.
    Strong(Py<PyAny>),
    /// A weak reference: a managed part's object, or its collection.
    Weak(Py<PyAny>),
}

impl Kept {
    fn weak(obj: &Bound<'_, PyAny>) -> PyResult<Kept> {
        Ok(Kept::Weak(
            PyWeakrefReference::new(obj)?.into_any().unbind(),
        ))
    }

    /// The object while it lives; runs no Python.
    fn live(&self, py: Python<'_>) -> Option<Py<PyAny>> {
        match self {
            Kept::Strong(obj) => Some(obj.clone_ref(py)),
            Kept::Weak(weak) => weak
                .bind(py)
                .cast::<PyWeakrefReference>()
                .ok()?
                .upgrade()
                .map(Bound::unbind),
        }
    }
}

/// What the table holds for one part, which a later part of the same slot replaces.
#[derive(GcRefs)]
struct Entry {
    #[gc(skip)]
    key: PartKey,
    kept: Kept,
}

/// Both tables are indexed by slot, so a released part's entry is taken over with its slot.
#[derive(Default, GcRefs)]
struct Tables {
    parts: Vec<Option<Entry>>,
    package_rels: Option<Py<PyAny>>,
    rels: FxHashMap<u32, Entry>,
    /// Targets of relationships that are neither parts nor URLs, by token.
    objects: Vec<Py<PyAny>>,
    /// Parts of other packages this package's relationships reach: the copy that stands for
    /// each in this package's graph, by the part's home (package key, part).
    #[gc(skip)]
    foreign: FxHashMap<(u64, PartKey), PartKey>,
    /// Some part of the package is managed.
    #[gc(skip)]
    manages: bool,
}

impl Tables {
    fn part_entry(&self, id: PartId) -> Option<&Entry> {
        self.parts
            .get(id.index())?
            .as_ref()
            .filter(|e| e.key.is(id))
    }

    fn part(&self, py: Python<'_>, id: PartId) -> Option<Py<PyAny>> {
        self.part_entry(id)?.kept.live(py)
    }

    /// Whether the package keeps the object of `id` only weakly.
    fn is_weak(&self, id: PartId) -> bool {
        matches!(
            self.part_entry(id),
            Some(Entry {
                kept: Kept::Weak(_),
                ..
            })
        )
    }

    /// Replaces the entry of `id`'s slot; the caller drops the displaced one outside the lock.
    fn put_part(&mut self, id: PartId, kept: Kept) -> Option<Entry> {
        if self.parts.len() <= id.index() {
            self.parts.resize_with(id.index() + 1, || None);
        }
        let key = PartKey::new(id);
        self.parts[id.index()].replace(Entry { key, kept })
    }

    fn rels(&self, py: Python<'_>, owner: Owner) -> Option<Py<PyAny>> {
        match owner {
            Owner::Package => self.package_rels.as_ref().map(|r| r.clone_ref(py)),
            Owner::Part(id) => self
                .rels
                .get(&(id.index() as u32))
                .filter(|e| e.key.is(id))?
                .kept
                .live(py),
        }
    }

    fn put_rels(&mut self, id: PartId, kept: Kept) -> Option<Entry> {
        let key = PartKey::new(id);
        self.rels.insert(id.index() as u32, Entry { key, kept })
    }
}

#[kit::pyclass(
    name = "OpcPackage",
    module = "rusty_pptx.opc.package",
    extends = RelatableMixin,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct OpcPackage {
    #[gc(skip)]
    handle: OnceLock<Handle>,
    file: Mutex<Option<Py<PyAny>>>,
    tables: Mutex<Tables>,
    classes: Mutex<Arc<Classes>>,
    #[gc(skip)]
    loading: AtomicBool,
    #[gc(skip)]
    has_invalid_content_type: AtomicBool,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl OpcPackage {
    pub(crate) fn handle(&self) -> PyResult<&Handle> {
        self.handle.get().ok_or_else(|| {
            PyAttributeError::new_err("'OpcPackage' object has no attribute '_pkg_file'")
        })
    }

    fn classes(&self) -> Arc<Classes> {
        self.classes.lock().clone()
    }

    fn loc(&self, part: PartId) -> PyResult<Loc> {
        Ok(Loc::new(self.handle()?.clone(), part))
    }

    /// The Python object of part `id`, built on first use from the class its content type
    /// maps to.
    fn part_object(slf: &Bound<'_, Self>, id: PartId) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let me = slf.get();
        let found = me.tables.lock().part(py, id);
        if let Some(obj) = found {
            return Ok(obj);
        }
        let handle = me.handle()?.clone();
        let (kind, hold) = handle.read(py, move |pkg| {
            Ok((pkg.try_part(id)?.kind(), pkg.hold_part(id)?))
        })?;
        let class = match kind {
            PartKind::Custom { id: cid, .. } => me.classes().class_of(py, cid),
            _ => None,
        }
        .unwrap_or_else(|| py.get_type::<Part>().into_any().unbind());
        let class = class.bind(py).clone().cast_into::<PyType>()?;
        let obj = new_blank(&class)?;
        let part = obj
            .cast::<Part>()
            .map_err(|_| PyTypeError::new_err("a registered part class must derive from Part"))?;
        let managed = hold.is_some();
        part.get()
            .set_bound(slf.clone().unbind(), PartLease::new(&handle, id, hold));
        let kept = if managed {
            Kept::weak(&obj)?
        } else {
            Kept::Strong(obj.clone().unbind())
        };
        let (winner, spare) = {
            let mut tables = me.tables.lock();
            match tables.part(py, id) {
                Some(winner) => (winner, Some(kept)),
                None => {
                    let displaced = tables.put_part(id, kept);
                    (obj.unbind(), displaced.map(|e| e.kept))
                }
            }
        };
        drop(spare);
        Ok(winner)
    }

    /// Keeps `obj` as the object of `id` for as long as the package lives.
    fn register_part(&self, id: PartId, obj: &Bound<'_, PyAny>) {
        let displaced = self
            .tables
            .lock()
            .put_part(id, Kept::Strong(obj.clone().unbind()));
        drop(displaced);
    }

    /// `obj` was just given as the part `id`: a managed part's object is found through it again,
    /// also after the collector dropped the reference and a finalizer kept the object.
    fn seen(&self, id: PartId, obj: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = obj.py();
        let stale = {
            let tables = self.tables.lock();
            tables.is_weak(id) && !tables.part(py, id).is_some_and(|o| o.bind(py).is(obj))
        };
        if stale {
            let weak = Kept::weak(obj)?;
            let displaced = self.tables.lock().put_part(id, weak);
            drop(displaced);
        }
        Ok(())
    }

    /// Adds a part that joins the package while it is open, managed from the start: `object`,
    /// the Python object that stands for it, is found weakly from here on, and each
    /// relationship to the part keeps it through the relationship object its source's collection
    /// holds. The part is added and made managed, and its hold taken, in one lock entry.
    fn admit(
        slf: &Bound<'_, Self>,
        object: &Bound<'_, PyAny>,
        add: impl FnOnce(&mut Package) -> PartId + Send,
    ) -> PyResult<(PartId, Option<Hold>)> {
        let py = slf.py();
        let weak = Kept::weak(object)?;
        let handle = slf.get().handle()?.clone();
        let (id, hold) = handle.write(py, move |p| {
            let id = add(p);
            p.manage(id)?;
            Ok((id, p.hold_part(id)?))
        })?;
        let displaced = {
            let mut tables = slf.get().tables.lock();
            tables.manages = true;
            tables.put_part(id, weak)
        };
        drop(displaced);
        Ok((id, hold))
    }

    /// Moves the collection of a managed part from the package to the part's object, bound with
    /// the hold `lease` took.
    fn own_rels(
        slf: &Bound<'_, Self>,
        part: &Bound<'_, Part>,
        id: PartId,
        collection: &Bound<'_, PyAny>,
        lease: RelsLease,
    ) -> PyResult<()> {
        state_of(collection)?
            .get()
            .bind_to(slf.clone().unbind(), lease);
        let displaced = put(&part.get().owned_rels, Some(collection.clone().unbind()));
        let weak = Kept::weak(collection)?;
        let entry = slf.get().tables.lock().put_rels(id, weak);
        drop((displaced, entry));
        Ok(())
    }

    fn rels_object(slf: &Bound<'_, Self>, owner: Owner) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let me = slf.get();
        let found = me.tables.lock().rels(py, owner);
        if let Some(r) = found {
            return Ok(r);
        }
        let handle = me.handle()?.clone();
        let managed = match owner {
            Owner::Part(id) if me.tables.lock().is_weak(id) => Some(id),
            _ => None,
        };
        let hold = match managed {
            Some(id) => handle.read(py, move |p| p.hold_rels(id))?,
            None => None,
        };
        let obj = new_blank(rels_class(py)?)?;
        let base = handle.read(py, move |p| Ok(p.try_rels(owner)?.base_uri().to_owned()))?;
        set_own(
            &obj,
            intern!(py, "_base_uri"),
            PyString::new(py, &base).as_any(),
        )?;
        state_of(&obj)?
            .get()
            .bind_to(slf.clone().unbind(), RelsLease::new(&handle, owner, hold));
        let weak = match managed {
            Some(_) => Some(Kept::weak(&obj)?),
            None => None,
        };
        let part = match managed {
            Some(id) => me.tables.lock().part(py, id),
            None => None,
        };
        let obj = obj.unbind();
        let (winner, spare) = {
            let mut tables = me.tables.lock();
            match (tables.rels(py, owner), owner) {
                (Some(winner), _) => (winner, None),
                (None, Owner::Package) => {
                    tables.package_rels = Some(obj.clone_ref(py));
                    (obj, None)
                }
                (None, Owner::Part(id)) => {
                    let kept = weak.unwrap_or_else(|| Kept::Strong(obj.clone_ref(py)));
                    (obj, tables.put_rels(id, kept))
                }
            }
        };
        drop(spare);
        // A managed part owns its collection; a collection whose part is gone owns itself.
        if let Some(part) = part {
            let part = part.bind(py).cast::<Part>()?;
            let mine = winner.clone_ref(py);
            let displaced = part.get().owned_rels.lock().replace(mine);
            drop(displaced);
        }
        Ok(winner)
    }

    /// Run relationship callbacks on the local parts before publishing the root edges.
    fn load_with_relationship_overrides(
        slf: &Bound<'_, Self>,
        file: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let loader = py.get_type::<PackageLoader>().call1((file, slf))?;
        let me = slf.get();
        let was_loading = me.loading.swap(true, Ordering::SeqCst);
        let prepared = (|| {
            let parts = loader.getattr("_parts")?;
            let xml_rels = loader.getattr("_xml_rels")?;
            for part in parts.cast::<PyDict>()?.values() {
                if part.cast::<Part>().is_err() {
                    return Err(not_a_part(&part));
                }
            }
            load_part_relationships(&parts, &xml_rels)?;
            let root = rels_class(py)?.call1(("/",))?;
            root.call_method1(
                "load_from_xml",
                ("/", xml_rels.get_item("/")?, parts.clone()),
            )?;
            let entries = state_of(&root)?
                .get()
                .standalone(py)
                .ok_or_else(wrong_count)?;
            Ok((parts, entries))
        })();
        me.loading.store(was_loading, Ordering::SeqCst);
        // Keep the entire local graph alive while its root targets are adopted.
        let (_parts, entries) = prepared?;
        let collection = Self::rels_object(slf, Owner::Package)?.into_bound(py);
        let state = state_of(&collection)?;
        let mut loaded = Rels::new("/");
        for (rid, rel) in &entries {
            let rel = rel.bind(py);
            let lazy = rel.cast::<Relationship>()?.get().lazy()?;
            let target = rel.getattr("_target")?;
            let reltype: String = rel.getattr("reltype")?.extract()?;
            if rel.getattr("is_external")?.is_truthy()? {
                loaded.insert_external_with(rid, &reltype, &target.extract::<String>()?, lazy);
            } else {
                let id = Self::as_part_id(slf, &target)?;
                loaded.insert_internal_with(rid, &reltype, id, lazy);
            }
        }
        let removed = me.handle()?.write(py, move |p| {
            let root = p.try_rels_mut(Owner::Package)?;
            let removed = part_targets(root);
            root.reset();
            *root = loaded;
            Ok(removed)
        })?;
        let old = std::mem::replace(
            &mut *state.get().cache.lock(),
            entries.into_iter().collect(),
        );
        drop(old);
        Self::cut_off(slf, removed)
    }

    /// What removing relationships to `from` cut off from the package, handed to the objects
    /// that hold it. The relationships are gone by now, so a failure keeps the parts as they were
    /// and is only reported: upstream's removal does not fail.
    fn cut_off(slf: &Bound<'_, Self>, from: Vec<PartId>) -> PyResult<()> {
        if from.is_empty() {
            return Ok(());
        }
        let py = slf.py();
        let handle = slf.get().handle()?.clone();
        // A managed part no object of this package owns, as a copy is, loses its last
        // relationship without a lease dropping.
        if slf.get().tables.lock().manages {
            crate::reclaim::due(&handle);
        }
        let cut = handle.read(py, move |p| Ok(p.cut_off(&from)))?;
        if cut.is_empty() {
            return Ok(());
        }
        let done = crate::rel_gap::fire(py, "cut").and_then(|()| OpcPackage::hand_over(slf, &cut));
        match done {
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyException>(py) => {
                e.write_unraisable(py, Some(slf.as_any()));
                Ok(())
            }
            other => other,
        }
    }

    /// Hands `parts`, which the package's relationships no longer reach, over to the objects
    /// that hold them. Every one gets its object and, if it has any, its collection; then each
    /// becomes managed in the entry that gives its object and collection their holds, and the
    /// package finds them weakly from there on, as it does a created slide; then every live
    /// collection gets the relationship objects that keep those parts. What nothing holds goes
    /// with the collector. A failure on the way leaves the parts not reached yet kept as before.
    /// A part that was managed already is not among them: one that nothing owns must not get an
    /// owner here.
    fn hand_over(slf: &Bound<'_, Self>, parts: &[PartId]) -> PyResult<()> {
        let py = slf.py();
        let me = slf.get();
        let handle = me.handle()?.clone();
        let mut owned = Vec::with_capacity(parts.len());
        for &id in parts {
            let obj = OpcPackage::part_object(slf, id)?;
            let made = me.tables.lock().rels(py, Owner::Part(id)).is_some();
            let collection = if made || handle.read(py, move |p| Ok(p.try_part(id)?.has_rels()))? {
                Some(OpcPackage::rels_object(slf, Owner::Part(id))?)
            } else {
                None
            };
            owned.push((id, obj, collection));
        }
        me.tables.lock().manages = true;
        for (id, obj, collection) in &owned {
            let id = *id;
            let (part_hold, rels_hold) = handle.write(py, move |p| {
                p.manage(id)?;
                Ok((p.hold_part(id)?, p.hold_rels(id)?))
            })?;
            let part = obj.bind(py).cast::<Part>()?;
            part.get()
                .set_bound(slf.clone().unbind(), PartLease::new(&handle, id, part_hold));
            if let Some(collection) = collection {
                let lease = RelsLease::new(&handle, Owner::Part(id), rels_hold);
                OpcPackage::own_rels(slf, part, id, collection.bind(py), lease)?;
            }
            let weak = Kept::weak(obj.bind(py))?;
            let displaced = me.tables.lock().put_part(id, weak);
            drop(displaced);
        }
        crate::rel_gap::fire(py, "handed")?;
        let targets: FxHashSet<PartId> = parts.iter().copied().collect();
        let incoming = handle.read(py, move |p| Ok(p.relationships_into(&targets)))?;
        for (owner, rid) in incoming {
            let collection = me.tables.lock().rels(py, owner);
            if let Some(collection) = collection {
                let collection = state_of(collection.bind(py))?;
                let collection = collection.get();
                collection.edge_object(py, slf, owner, &rid)?;
            }
        }
        drop(owned);
        Ok(())
    }

    /// The copy this package keeps of the part `key` names, while it keeps one.
    fn known_copy(slf: &Bound<'_, Self>, key: (u64, PartKey)) -> PyResult<Option<PartId>> {
        let py = slf.py();
        let known = slf.get().tables.lock().foreign.get(&key).copied();
        let Some(copy) = known else {
            return Ok(None);
        };
        let handle = slf.get().handle()?;
        let id = copy.id(py, handle);
        if handle.read(py, move |p| Ok(p.try_part(id).is_ok()))? {
            return Ok(Some(id));
        }
        slf.get().tables.lock().foreign.remove(&key);
        Ok(None)
    }

    /// Binds a local part object to this package: its state becomes a Rust part, and so do the
    /// parts its relationships reach. Upstream only stores a relationship, so a chain of parts
    /// related one to the next is as long as the caller made it; the walk over it keeps an explicit
    /// stack of the parts whose relationships it is still reading, in the order a recursion visits
    /// them, and takes no native stack for them.
    fn adopt(slf: &Bound<'_, Self>, part: &Bound<'_, Part>) -> PyResult<PartId> {
        let py = slf.py();
        let (root, rels) = match OpcPackage::join_part(slf, part)? {
            Joined::Already(id) => return Ok(id),
            Joined::Fresh(id, rels) => (id, rels),
        };
        let mut stack: Vec<AdoptFrame> = Vec::new();
        stack.extend(OpcPackage::begin_frame(py, root, rels)?);
        while let Some(at) = stack.len().checked_sub(1) {
            let frame = &mut stack[at];
            if frame.next == frame.entries.len() {
                let done = stack.pop().expect("a frame was just read");
                OpcPackage::finish_frame(slf, done)?;
                continue;
            }
            let (rid, rel) = {
                let (rid, rel) = &frame.entries[frame.next];
                (rid.clone(), rel.clone_ref(py))
            };
            let rel = rel.bind(py);
            if let Some((target, lazy)) = frame.awaiting.take() {
                let reltype: String = rel.getattr("reltype")?.extract()?;
                frame
                    .specs
                    .push((rid, reltype, Ok(Linked::Part(target)), lazy));
                frame.next += 1;
                continue;
            }
            let lazy = rel.cast::<Relationship>()?.get().lazy()?;
            let target = rel.getattr("_target")?;
            let resolved = if rel.getattr("is_external")?.is_truthy()? {
                Err(target.extract::<String>()?)
            } else if let Ok(local) = target.cast::<Part>()
                && local.get().bound(py).is_none()
            {
                match OpcPackage::join_part(slf, local)? {
                    Joined::Already(id) => Ok(Linked::Part(id)),
                    Joined::Fresh(id, rels) => {
                        stack[at].awaiting = Some((id, lazy));
                        stack.extend(OpcPackage::begin_frame(py, id, rels)?);
                        continue;
                    }
                }
            } else {
                Ok(OpcPackage::target_of(slf, &target)?)
            };
            let frame = &mut stack[at];
            frame
                .specs
                .push((rid, rel.getattr("reltype")?.extract()?, resolved, lazy));
            frame.next += 1;
        }
        Ok(root)
    }

    fn join_part(slf: &Bound<'_, Self>, part: &Bound<'_, Part>) -> PyResult<Joined> {
        let py = slf.py();
        let me = slf.get();
        if let Some((pkg, id)) = part.get().bound(py) {
            if pkg.bind(py).is(slf) {
                return Ok(Joined::Already(id));
            }
            return Err(pyo3::exceptions::PyNotImplementedError::new_err(
                "a part of another package cannot be related to this package's parts",
            ));
        }
        let local = part.get().local_snapshot(py)?;
        let partname = local.partname.bind(py).extract::<String>().map_err(|_| {
            PyTypeError::new_err("a part needs a PackURI partname to join a package")
        })?;
        let partname = PackUri::new(partname).map_err(|e| to_py_err(py, e))?;
        let (content_type, ct_override) = match local.content_type.bind(py) {
            absent if absent.is_none() => (None, None),
            given => match given.extract::<String>() {
                Ok(s) => (Some(s), None),
                Err(_) => (None, Some(local.content_type.clone_ref(py))),
            },
        };
        let mut foreign_blob = None;
        let (body, xml) = match &local.element {
            Some(el) => {
                let el = el.bind(py).cast::<Element>()?;
                (
                    PartBody::from_document(take_scratch_doc(py, el.get())?),
                    true,
                )
            }
            None => {
                let (bytes, foreign) = split_blob(local.blob.bind(py));
                foreign_blob = foreign;
                (PartBody::Opaque { bytes }, false)
            }
        };
        let class = part.get_type();
        let classes = me.classes();
        let python_load = needs_python(py, class.as_any())?;
        let cid = classes.register(py, class.as_any(), python_load);
        let handle = me.handle()?.clone();
        let doc_tag = match &body {
            PartBody::Xml { tree, .. } => Some(tree.root().doc()),
            PartBody::Opaque { .. } | PartBody::Released => None,
        };
        let destination = handle.clone();
        let (id, hold) = OpcPackage::admit(slf, part.as_any(), move |pkg| {
            let id = pkg.add_part_with(
                partname,
                content_type.as_deref(),
                PartKind::Custom { id: cid, xml },
                body,
            );
            if xml {
                let home = Loc::new(destination, id);
                pkg.xml(id)
                    .expect("new XML part has its document")
                    .publish_pin_home(home.keep_provider());
            }
            id
        })?;
        if ct_override.is_some() {
            me.has_invalid_content_type.store(true, Ordering::Release);
        }
        let pkg_override = (!local.package.bind(py).is(slf)).then(|| local.package.clone_ref(py));
        let extras = if ct_override.is_some() || pkg_override.is_some() || foreign_blob.is_some() {
            Some(Box::new(BoundExtras {
                content_type: ct_override,
                package: pkg_override,
                blob: foreign_blob,
            }))
        } else {
            None
        };
        part.get().set_bound_with_extras(
            slf.clone().unbind(),
            PartLease::new(&handle, id, hold),
            extras,
        );
        if let Some(tag) = doc_tag {
            let home = me.loc(id)?;
            crate::answer::moved_whole(tag);
            for (_, live) in registry::live_in_doc(py, tag) {
                if let Ok(el) = live.cast::<Element>() {
                    el.get().set_loc(home.clone());
                }
            }
        }
        Ok(Joined::Fresh(
            id,
            local.rels.as_ref().map(|rels| rels.clone_ref(py)),
        ))
    }

    /// The relationships a local part collected, read once its turn comes.
    fn begin_frame(
        py: Python<'_>,
        id: PartId,
        rels: Option<Py<PyAny>>,
    ) -> PyResult<Option<AdoptFrame>> {
        let Some(rels) = rels else {
            return Ok(None);
        };
        let collection = rels.bind(py);
        if !collection.is_instance(rels_class(py)?)? {
            return Ok(None);
        }
        let Some(entries) = state_of(collection)?.get().standalone(py) else {
            return Ok(None);
        };
        Ok(Some(AdoptFrame {
            id,
            rels,
            entries,
            next: 0,
            specs: Vec::new(),
            awaiting: None,
        }))
    }

    /// The relationships a local part collected move into the package with it, and the
    /// collection object the part handed out becomes the package's view of them.
    fn finish_frame(slf: &Bound<'_, Self>, frame: AdoptFrame) -> PyResult<()> {
        let py = slf.py();
        let AdoptFrame {
            id,
            rels,
            entries,
            specs,
            ..
        } = frame;
        let rels = rels.bind(py);
        let collection = state_of(rels)?;
        let handle = slf.get().handle()?.clone();
        crate::rel_gap::fire(py, "adopt")?;
        handle.write(py, move |p| {
            let list = p.rels_mut(Owner::Part(id));
            for (rid, reltype, target, lazy) in specs {
                match target {
                    Ok(Linked::Part(part)) => {
                        list.insert_internal_with(&rid, &reltype, part, lazy);
                    }
                    Ok(Linked::Object(token)) => {
                        list.insert_object_with(&rid, &reltype, token, lazy);
                    }
                    Err(url) => list.insert_external_with(&rid, &reltype, &url, lazy),
                }
            }
            Ok(())
        })?;
        let weak = slf.get().tables.lock().is_weak(id);
        let hold = match weak {
            true => handle.read(py, move |p| p.hold_rels(id))?,
            false => None,
        };
        let lease = RelsLease::new(&handle, Owner::Part(id), hold);
        collection.get().bind_to(slf.clone().unbind(), lease);
        let seeded: Vec<(String, Py<PyAny>)> = entries;
        let displaced: Vec<Py<PyAny>> = {
            let mut cache = collection.get().cache.lock();
            seeded
                .into_iter()
                .filter_map(|(rid, rel)| cache.insert(rid, rel))
                .collect()
        };
        drop(displaced);
        let found = slf.get().tables.lock().part(py, id);
        let (kept, replaced) = match found {
            Some(part) if weak => {
                let part = part.bind(py).cast::<Part>()?.get();
                let replaced = put(&part.owned_rels, Some(rels.clone().unbind()));
                (Kept::weak(rels)?, replaced)
            }
            _ => (Kept::Strong(rels.clone().unbind()), None),
        };
        let displaced = slf.get().tables.lock().put_rels(id, kept);
        drop((displaced, replaced));
        Ok(())
    }

    /// The part id of a relationship target that has to be a part.
    fn as_part_id(slf: &Bound<'_, Self>, target: &Bound<'_, PyAny>) -> PyResult<PartId> {
        match OpcPackage::target_of(slf, target)? {
            Linked::Part(id) => Ok(id),
            Linked::Object(_) => Err(PyTypeError::new_err(format!(
                "a relationship target must be a Part, got '{}'",
                type_name(target)
            ))),
        }
    }

    /// What `target` is in this package: a part of it (a local part joins it, a part of another
    /// package is stood for by a copy kept current with it) or an object upstream stores
    /// as it is.
    pub(crate) fn target_of(slf: &Bound<'_, Self>, target: &Bound<'_, PyAny>) -> PyResult<Linked> {
        let py = slf.py();
        let Ok(part) = target.cast::<Part>() else {
            return Ok(Linked::Object(OpcPackage::object_token(slf, target)));
        };
        if let Some((home, _)) = part.get().bound(py)
            && !home.bind(py).is(slf)
        {
            return OpcPackage::foreign_proxy(slf, part).map(Linked::Part);
        }
        let id = OpcPackage::adopt(slf, part)?;
        slf.get().seen(id, part.as_any())?;
        Ok(Linked::Part(id))
    }

    /// The token of a non-part target, the same for the same object.
    fn object_token(slf: &Bound<'_, Self>, obj: &Bound<'_, PyAny>) -> u32 {
        let py = slf.py();
        let mut tables = slf.get().tables.lock();
        if let Some(i) = tables.objects.iter().position(|o| o.bind(py).is(obj)) {
            return i as u32;
        }
        tables.objects.push(obj.clone().unbind());
        (tables.objects.len() - 1) as u32
    }

    fn object_of(slf: &Bound<'_, Self>, token: u32) -> Py<PyAny> {
        let py = slf.py();
        slf.get().tables.lock().objects[token as usize].clone_ref(py)
    }

    /// The copy in this package's graph of a part that lives in another package: its
    /// partname, content type, bytes and relationships are read from the part's own package
    /// (here, and again by `sync_foreign` before the graph is walked or saved), and every
    /// reach for it from Python returns the part itself.
    fn foreign_proxy(slf: &Bound<'_, Self>, part: &Bound<'_, Part>) -> PyResult<PartId> {
        let (id, made) = OpcPackage::copy_of(slf, part)?;
        if made {
            OpcPackage::sync_foreign(slf)?;
        }
        Ok(id)
    }

    /// What a walk of the whole graph (`iter_parts`, a save) starts with: the copies of parts
    /// of other packages are current, and no relationship points at something that is not a
    /// part, which upstream's walk fails on with an `AssertionError`.
    fn walkable(slf: &Bound<'_, Self>) -> PyResult<()> {
        let py = slf.py();
        OpcPackage::sync_foreign(slf)?;
        if slf
            .get()
            .handle()?
            .read(py, |pkg| Ok(pkg.has_object_target()))?
        {
            return Err(pyo3::exceptions::PyAssertionError::new_err(()));
        }
        Ok(())
    }

    /// Brings every copy of a part of another package, and the parts they reach in turn, up to
    /// date with the part itself: a save or a walk of the graph reads the copies.
    pub(crate) fn sync_foreign(slf: &Bound<'_, Self>) -> PyResult<()> {
        let py = slf.py();
        let keys: Vec<(u64, PartKey)> = slf.get().tables.lock().foreign.keys().copied().collect();
        if keys.is_empty() {
            return Ok(());
        }
        let mut work: Vec<(Py<PyAny>, PartId)> = Vec::new();
        for key in keys {
            let Some(copy) = OpcPackage::known_copy(slf, key)? else {
                continue;
            };
            let found = slf.get().tables.lock().part(py, copy);
            work.extend(found.map(|obj| (obj, copy)));
        }
        let mut done: std::collections::HashSet<PartId> = std::collections::HashSet::new();
        let handle = slf.get().handle()?.clone();
        let mut removed = Vec::new();
        while let Some((obj, proxy)) = work.pop() {
            if !done.insert(proxy) {
                continue;
            }
            let part = obj.bind(py).cast::<Part>()?;
            let Some((home, hid)) = part.get().bound(py) else {
                continue;
            };
            let home_handle = home.bind(py).get().handle()?.clone();
            let view = home_handle.read(py, move |p| p.part_view(hid))?;
            let mut rels = Rels::mirror(&view.base_uri);
            for rv in &view.rels {
                match &rv.target {
                    Target::External(url) => {
                        rels.insert_external_with(&rv.rid, &rv.reltype, url, rv.lazy.clone());
                    }
                    Target::Object(token) => {
                        let object = OpcPackage::object_of(home.bind(py), *token);
                        let mine = OpcPackage::object_token(slf, object.bind(py));
                        rels.insert_object_with(&rv.rid, &rv.reltype, mine, rv.lazy.clone());
                    }
                    Target::Part(target) => {
                        let target_obj = OpcPackage::part_object(home.bind(py), *target)?;
                        let target_part = target_obj.bind(py).cast::<Part>()?;
                        let linked = match target_part.get().bound(py) {
                            Some((thome, _)) if thome.bind(py).is(slf) => {
                                OpcPackage::adopt(slf, target_part)?
                            }
                            _ => {
                                let (id, _) = OpcPackage::copy_of(slf, target_part)?;
                                work.push((target_obj.clone_ref(py), id));
                                id
                            }
                        };
                        rels.insert_internal_with(&rv.rid, &rv.reltype, linked, rv.lazy.clone());
                    }
                }
            }
            let before = handle.write(py, move |p| {
                let before = part_targets(p.try_rels(Owner::Part(proxy))?);
                p.refresh_part(proxy, &view, rels);
                Ok(before)
            })?;
            removed.extend(before);
        }
        OpcPackage::cut_off(slf, removed)
    }

    /// The copy of `part`, made if the package has none, and whether it was made now; the
    /// rest of the graph is left to `sync_foreign`. A copy is managed and holds nothing: it
    /// stays while a relationship leads to it, and its object is the part's own.
    fn copy_of(slf: &Bound<'_, Self>, part: &Bound<'_, Part>) -> PyResult<(PartId, bool)> {
        let py = slf.py();
        let Some((home, hid, has_ct_override)) = part.get().bound_with_ct_flag(py) else {
            return Ok((OpcPackage::adopt(slf, part)?, false));
        };
        if has_ct_override {
            slf.get()
                .has_invalid_content_type
                .store(true, Ordering::Release);
        }
        let key = (home.bind(py).get().handle()?.key(), PartKey::new(hid));
        if let Some(copy) = OpcPackage::known_copy(slf, key)? {
            return Ok((copy, false));
        }
        let view = home
            .bind(py)
            .get()
            .handle()?
            .read(py, move |p| p.part_view(hid))?;
        let (id, _) = OpcPackage::admit(slf, part.as_any(), move |p| {
            p.add_part_with(
                view.partname.clone(),
                view.content_type.as_deref(),
                PartKind::Part,
                PartBody::opaque(view.blob.clone()),
            )
        })?;
        slf.get()
            .tables
            .lock()
            .foreign
            .insert(key, PartKey::new(id));
        crate::rel_gap::fire(py, "copied")?;
        // Nothing relates a copy yet, and no object of its own would ask for its release.
        crate::reclaim::due(slf.get().handle()?);
        Ok((id, true))
    }
}

/// Elements may outlive the package object; they keep their own trees, not the package's parts.
impl Drop for OpcPackage {
    fn drop(&mut self) {
        if let Some(handle) = self.handle.get() {
            handle.close();
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.package.OpcPackage", gc)]
impl OpcPackage {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(RelatableMixin).add_subclass(OpcPackage {
            written: crate::kit::gc::Written::new(),
            handle: OnceLock::new(),
            file: Mutex::new(None),
            tables: Mutex::new(Tables::default()),
            classes: Mutex::new(Arc::new(Classes::default())),
            loading: AtomicBool::new(false),
            has_invalid_content_type: AtomicBool::new(false),
        })
    }

    fn __init__(slf: &Bound<'_, Self>, pkg_file: Py<PyAny>) -> PyResult<()> {
        let me = slf.get();
        let _ = me.handle.set(Handle::new(Package::detached()));
        drop(put(&me.file, Some(pkg_file)));
        Ok(())
    }

    #[classmethod]
    fn open<'py>(
        cls: &Bound<'py, PyType>,
        pkg_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        cls.call1((pkg_file,))?.call_method0("_load")
    }

    fn _load<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, Self>> {
        let py = slf.py();
        let me = slf.get();
        let file = me
            .file
            .lock()
            .as_ref()
            .map(|f| f.clone_ref(py))
            .ok_or_else(|| {
                PyAttributeError::new_err("'OpcPackage' object has no attribute '_pkg_file'")
            })?;
        if has_relationship_loader_override(py)? {
            Self::load_with_relationship_overrides(slf, file.bind(py))?;
            return Ok(slf.clone());
        }
        // The classes of the parts being replaced stay known by their ids.
        let classes = me.classes();
        let registry = PyRegistry(classes.clone());
        let mut hook = PyHook {
            classes: classes.clone(),
            package: slf.clone().into_any().unbind(),
            objects: Vec::new(),
            warnings: Vec::new(),
            refused: None,
        };
        me.loading.store(true, Ordering::SeqCst);
        let opened = streams::open_with(py, file.bind(py), &registry, &mut hook);
        me.loading.store(false, Ordering::SeqCst);
        let emit_warnings = |warnings: Vec<String>| -> PyResult<()> {
            let warn = py.import("warnings")?.getattr("warn")?;
            let category = py.get_type::<pyo3::exceptions::PyUserWarning>();
            for message in warnings {
                warn.call1((message, &category))?;
            }
            Ok(())
        };
        let opened = match opened {
            Ok(p) => p,
            Err(e) => {
                emit_warnings(std::mem::take(&mut hook.warnings))?;
                return Err(e);
            }
        };
        if let Some(error) = hook.refused.take() {
            emit_warnings(std::mem::take(&mut hook.warnings))?;
            return Err(error);
        }
        let handle = me.handle()?.clone();
        let (names, objects): (Vec<PackUri>, Vec<Py<PyAny>>) =
            std::mem::take(&mut hook.objects).into_iter().unzip();
        let (replaced, ids) = handle.write(py, move |pkg| {
            let built = names
                .iter()
                .map(|name| {
                    opened
                        .parts()
                        .find(|(_, p)| p.partname() == name)
                        .map(|(id, _)| id)
                        .ok_or_else(|| Error::Key(name.as_str().to_owned()))
                })
                .collect::<Result<Vec<_>>>()?;
            let replaced = pkg.lasting_parts();
            let moved: FxHashMap<PartId, PartId> = pkg.publish(opened).into_iter().collect();
            let ids: Vec<PartId> = built.iter().map(|id| moved[id]).collect();
            Ok((replaced, ids))
        })?;
        crate::rel_gap::fire(py, "reload")?;
        if !replaced.is_empty() {
            // The package's collection forgets the relationships of the graph replaced.
            let package_rels = me.tables.lock().rels(py, Owner::Package);
            if let Some(collection) = package_rels {
                let state = state_of(collection.bind(py))?;
                let old = std::mem::take(&mut *state.get().cache.lock());
                drop(old);
            }
            OpcPackage::hand_over(slf, &replaced)?;
        }
        for (id, obj) in ids.into_iter().zip(objects) {
            let obj = obj.bind(py);
            let part = obj.cast::<Part>()?;
            part.get()
                .set_bound(slf.clone().unbind(), PartLease::new(&handle, id, None));
            me.register_part(id, obj);
            let tag = handle.read(py, move |pkg| Ok(pkg.xml(id).ok().map(|d| d.root().doc())))?;
            if let Some(tag) = tag {
                let home = me.loc(id)?;
                crate::answer::moved_whole(tag);
                for (_, live) in registry::live_in_doc(py, tag) {
                    if let Ok(el) = live.cast::<Element>() {
                        el.get().set_loc(home.clone());
                    }
                }
            }
        }
        emit_warnings(std::mem::take(&mut hook.warnings))?;
        Ok(slf.clone())
    }

    fn drop_rel(slf: &Bound<'_, Self>, rId: &Bound<'_, PyAny>) -> PyResult<()> {
        let rels = OpcPackage::rels_object(slf, Owner::Package)?;
        rels.bind(slf.py()).call_method1("pop", (rId,)).map(drop)
    }

    /// Generate exactly one reference to each part in the package: a generator that walks the
    /// relationship graph as it is at each step.
    fn iter_parts(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let iter = IterRelsGen {
            core: IterCore::named(
                PartsWalk {
                    package: slf.clone().into_any().unbind(),
                    rels: None,
                    visited: PySet::empty(py)?.unbind(),
                    pending: None,
                },
                "iter_parts",
                "OpcPackage.iter_parts",
            ),
        };
        Ok(kit::new(py, iter)?.into_any().unbind())
    }

    /// Generate exactly one reference to each relationship in package, depth first.
    fn iter_rels(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let iter = IterRelsGen {
            core: IterCore::named(
                RelsWalk {
                    package: slf.clone().into_any().unbind(),
                    started: false,
                    stack: Vec::new(),
                    pending: None,
                    visited: PySet::empty(py)?.unbind(),
                },
                "iter_rels",
                "OpcPackage.iter_rels",
            ),
        };
        Ok(kit::new(py, iter)?.into_any().unbind())
    }

    #[getter]
    fn main_document_part(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let rels = OpcPackage::rels_object(slf, Owner::Package)?;
        Ok(rels
            .bind(py)
            .call_method1("part_with_reltype", (rt::OFFICE_DOCUMENT,))?
            .unbind())
    }

    fn next_partname(slf: &Bound<'_, Self>, tmpl: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        if let Ok(text) = tmpl.cast::<PyString>() {
            let tmpl_str = text.to_cow()?.into_owned();
            OpcPackage::walkable(slf)?;
            match slf.get().handle()?.read(py, move |pkg| {
                Ok(pkg.next_partname(&tmpl_str)?.into_string())
            }) {
                Ok(name) => return pack_uri(py, &name),
                Err(e) => {
                    let _ = tmpl.rem(42)?;
                    return Err(e);
                }
            }
        }
        let marker = tmpl.rem(42)?.call_method1("find", ("42",))?;
        let prefix = tmpl.get_item(pyo3::types::PySlice::new(
            py,
            0,
            marker.extract::<isize>()?,
            1,
        ))?;
        let mut names = Vec::new();
        for part in slf.call_method0("iter_parts")?.try_iter()? {
            let partname = part?.getattr("partname")?;
            if partname
                .call_method1("startswith", (&prefix,))?
                .is_truthy()?
            {
                names.push(partname);
            }
        }
        let set = pyo3::types::PySet::new(py, &names)?;
        for n in (1..=set.len() + 1).rev() {
            let candidate = tmpl.rem(n)?;
            if !set.contains(&candidate)? {
                return Ok(py
                    .import("rusty_pptx.opc.packuri")?
                    .getattr("PackURI")?
                    .call1((candidate,))?
                    .unbind());
            }
        }
        Err(pyo3::exceptions::PyException::new_err(
            "ProgrammingError: ran out of candidate_partnames",
        ))
    }

    fn save(slf: &Bound<'_, Self>, pkg_file: &Bound<'_, PyAny>) -> PyResult<()> {
        OpcPackage::walkable(slf)?;
        let py = slf.py();
        if !streams::zipfile_packer_is_stock(py)? {
            let writer = py
                .import("rusty_pptx.opc.serialized")?
                .getattr("PackageWriter")?;
            let rels = slf.getattr("_rels")?;
            let parts = py
                .get_type::<PyTuple>()
                .call1((slf.call_method0("iter_parts")?,))?;
            return writer
                .call_method1("write", (pkg_file, rels, parts))
                .map(drop);
        }
        let handle = slf.get().handle()?;
        // Upstream writes `tuple(self.iter_parts())`: every part object lives until the end.
        let mut hooks = PackageSave {
            slf,
            held: FxHashMap::default(),
        };
        streams::save_with(py, handle, pkg_file, &mut hooks)
    }

    #[getter]
    fn _pkg_file(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        self.file
            .lock()
            .as_ref()
            .map(|f| f.clone_ref(py))
            .ok_or_else(|| {
                PyAttributeError::new_err("'OpcPackage' object has no attribute '_pkg_file'")
            })
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let me = slf.get();
        let own = copy_dict_out(slf.as_any())?;
        let (has_file, file) = match me.file.lock().as_ref() {
            Some(f) => (true, f.clone_ref(py)),
            None => (false, py.None()),
        };
        let rels = if me.handle.get().is_some() {
            OpcPackage::rels_object(slf, Owner::Package)?
        } else {
            py.None()
        };
        PyTuple::new(
            py,
            [
                own.into_bound(py),
                PyBool::new(py, has_file).to_owned().into_any(),
                file.into_bound(py),
                rels.into_bound(py),
            ],
        )
    }

    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        let own = state.get_item(0)?;
        let has_file = state.get_item(1)?.is_truthy()?;
        let file = state.get_item(2)?;
        let rels = state.get_item(3)?;
        copy_dict_in(slf.as_any(), &own)?;
        let me = slf.get();
        let _ = me.handle.set(Handle::new(Package::detached()));
        if has_file {
            drop(put(&me.file, Some(file.unbind())));
        }
        if !rels.is_none() {
            let displaced = me.tables.lock().package_rels.replace(rels.unbind());
            drop(displaced);
        }
        Ok(())
    }
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_rels")]
fn opc_package_rels(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let pkg = slf.cast::<OpcPackage>()?;
    OpcPackage::rels_object(pkg, Owner::Package)
}

/// `rel.is_external` and `rel.target_part` of a relationship: read from the native object when
/// it is one, through the attribute otherwise (a subclass may replace either).
fn rel_external_target<'py>(
    rel: &Bound<'py, PyAny>,
) -> PyResult<(bool, Option<Bound<'py, PyAny>>)> {
    let py = rel.py();
    if rel.is_exact_instance_of::<Relationship>() {
        if rel_is_external(rel)?.bind(py).is_truthy()? {
            return Ok((true, None));
        }
        return Ok((false, Some(rel_target_part(rel)?.into_bound(py))));
    }
    if rel.getattr("is_external")?.is_truthy()? {
        return Ok((true, None));
    }
    Ok((false, Some(rel.getattr("target_part")?)))
}

/// The frame of `OpcPackage.iter_rels`: upstream's nested `walk_rels` generators as a stack of
/// the iterators over each `rels.values()`, so a relationship added to a part not yet reached
/// is seen when the walk gets there, and one added to a collection being walked is seen or
/// refused as the dictionary iterator of that collection does.
#[derive(GcRefs)]
struct RelsWalk {
    package: Py<PyAny>,
    #[gc(skip)]
    started: bool,
    /// Each level: the collection and the iterator over its keys; `ValuesView` reads
    /// `mapping[key]` for each key the mapping gives, which is done here without its generator.
    stack: Vec<Level>,
    pending: Option<Py<PyAny>>,
    visited: Py<PySet>,
}

/// One collection of the walk. An unmodified `_Relationships` of ours is stepped through its
/// state with the cursor `__iter__` would make, as the interpreter would step it through the
/// collection's own `__iter__` and `__getitem__`; anything else is stepped through those.
#[derive(GcRefs)]
enum Level {
    Ours {
        rels: Py<PyAny>,
        state: Py<Relationships>,
        #[gc(skip)]
        cursor: Arc<Mutex<IterCursor>>,
    },
    Other {
        values: Py<PyIterator>,
    },
}

impl RelsWalk {
    fn enter(&mut self, rels: Bound<'_, PyAny>) -> PyResult<()> {
        let py = rels.py();
        let stock = rels
            .get_type()
            .is(&crate::kit::mixin::registered::<RelationshipCollection>(
                py,
            )?);
        if stock && let Some(state) = held_state(&rels)? {
            let len = state.get().len(py)?;
            let cursor = Arc::new(Mutex::new(IterCursor {
                used: Some(len),
                pos: 0,
                remaining: len,
                done: false,
            }));
            self.stack.push(Level::Ours {
                rels: rels.unbind(),
                state: state.unbind(),
                cursor,
            });
            return Ok(());
        }
        let values = rels.call_method0("values")?.try_iter()?.unbind();
        self.stack.push(Level::Other { values });
        Ok(())
    }

    /// The next relationship of the innermost collection, `None` once it is spent.
    fn next_rel(&self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        match self.stack.last() {
            None => Ok(None),
            Some(Level::Other { values }) => match values.bind(py).clone().next() {
                None => Ok(None),
                Some(rel) => Ok(Some(rel?.unbind())),
            },
            Some(Level::Ours { state, cursor, .. }) => match state.get().step(py, cursor)? {
                Step::Key(rid) => Ok(Some(state.get().rel_of_key(py, &rid)?)),
                Step::Done => Ok(None),
                Step::Resized => Err(pyo3::exceptions::PyRuntimeError::new_err(
                    "dictionary changed size during iteration",
                )),
                Step::KeysChanged => Err(pyo3::exceptions::PyRuntimeError::new_err(
                    "dictionary keys changed during iteration",
                )),
            },
        }
    }
}

impl Body for RelsWalk {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        if !self.started {
            self.started = true;
            if let Ok(package) = self.package.bind(py).cast::<OpcPackage>() {
                OpcPackage::sync_foreign(package)?;
            }
            let rels = self.package.bind(py).getattr("_rels")?;
            self.enter(rels)?;
        }
        loop {
            if let Some(rel) = self.pending.take() {
                let rel = rel.into_bound(py);
                if let (false, Some(part)) = rel_external_target(&rel)? {
                    let visited = self.visited.bind(py);
                    if !visited.contains(&part)? {
                        visited.add(&part)?;
                        let rels = part.getattr("rels")?;
                        self.enter(rels)?;
                    }
                }
            }
            if self.stack.is_empty() {
                return Ok(None);
            }
            let Some(rel) = self.next_rel(py)? else {
                self.stack.pop();
                continue;
            };
            self.pending = Some(rel.clone_ref(py));
            return Ok(Some(rel));
        }
    }
}

/// The frame of `OpcPackage.iter_parts`: the target of each internal relationship
/// `iter_rels()` gives, once; a part is remembered after it was yielded, as upstream does.
#[derive(GcRefs)]
struct PartsWalk {
    package: Py<PyAny>,
    rels: Option<Py<PyIterator>>,
    visited: Py<PySet>,
    pending: Option<Py<PyAny>>,
}

impl Body for PartsWalk {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        if let Some(part) = self.pending.take() {
            self.visited.bind(py).add(part)?;
        }
        if self.rels.is_none() {
            let rels = self.package.bind(py).call_method0("iter_rels")?;
            self.rels = Some(rels.try_iter()?.unbind());
        }
        loop {
            let Some(rel) = self
                .rels
                .as_ref()
                .and_then(|rels| rels.bind(py).clone().next())
            else {
                return Ok(None);
            };
            let rel = rel?;
            let (external, part) = rel_external_target(&rel)?;
            let Some(part) = part.filter(|_| !external) else {
                continue;
            };
            if self.visited.bind(py).contains(&part)? {
                continue;
            }
            self.pending = Some(part.clone().unbind());
            return Ok(Some(part.unbind()));
        }
    }
}

#[kit::pyclass(name = "generator", module = "builtins", frozen)]
pub struct IterRelsGen {
    core: IterCore,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl IterRelsGen {}

// ----------------------------------------------------------------------------- parts

#[derive(GcRefs)]
struct BoundExtras {
    content_type: Option<Py<PyAny>>,
    package: Option<Py<PyAny>>,
    blob: Option<ForeignBlob>,
}

/// What a bound part was given as its blob when that was not plain bytes: `None` itself, or an
/// object its member asks again when it is written.
#[derive(GcRefs)]
enum ForeignBlob {
    None,
    Object(Py<PyAny>),
}

#[derive(GcRefs)]
struct Local {
    partname: Py<PyAny>,
    content_type: Py<PyAny>,
    package: Py<PyAny>,
    blob: Py<PyAny>,
    element: Option<Py<PyAny>>,
    rels: Option<Py<PyAny>>,
}

#[derive(Default, GcRefs)]
enum State {
    #[default]
    Blank,
    Local(Local),
    Bound(
        Py<OpcPackage>,
        #[gc(skip)] PartLease,
        Option<Box<BoundExtras>>,
    ),
}

#[kit::pyclass(
    name = "Part",
    module = "rusty_pptx.opc.package",
    extends = RelatableMixin,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Part {
    state: Mutex<State>,
    /// The wrapper of a bound XML part's root, kept as upstream's `_element` is.
    root: Mutex<Option<Py<PyAny>>>,
    /// A managed part's relationship collection, which no package table keeps for it.
    owned_rels: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl Part {
    fn blank() -> Part {
        Part {
            written: crate::kit::gc::Written::new(),
            state: Mutex::new(State::Blank),
            root: Mutex::new(None),
            owned_rels: Mutex::new(None),
        }
    }
}

struct Snapshot {
    partname: Py<PyAny>,
    content_type: Py<PyAny>,
    package: Py<PyAny>,
    blob: Py<PyAny>,
    element: Option<Py<PyAny>>,
    rels: Option<Py<PyAny>>,
}

impl Part {
    fn bound(&self, py: Python<'_>) -> Option<(Py<OpcPackage>, PartId)> {
        match &*self.state.lock() {
            State::Bound(p, lease, _) => Some((p.clone_ref(py), lease.id(py))),
            _ => None,
        }
    }

    fn bound_with_ct_flag(&self, py: Python<'_>) -> Option<(Py<OpcPackage>, PartId, bool)> {
        match &*self.state.lock() {
            State::Bound(p, lease, extras) => Some((
                p.clone_ref(py),
                lease.id(py),
                extras.as_ref().is_some_and(|e| e.content_type.is_some()),
            )),
            _ => None,
        }
    }

    /// What the part keeps instead of bytes: `None` when it holds bytes, `Some(None)` for a
    /// raw `None`, else the object.
    fn kept_blob(&self, py: Python<'_>) -> Option<Option<Py<PyAny>>> {
        match &*self.state.lock() {
            State::Bound(_, _, Some(extras)) => extras.blob.as_ref().map(|b| match b {
                ForeignBlob::None => None,
                ForeignBlob::Object(o) => Some(o.clone_ref(py)),
            }),
            _ => None,
        }
    }

    /// Whether the part's member must ask its blob object when it is written.
    fn live_blob(&self) -> bool {
        match &*self.state.lock() {
            State::Bound(_, _, Some(extras)) => {
                matches!(extras.blob, Some(ForeignBlob::Object(_)))
            }
            _ => false,
        }
    }

    /// Replace the blob object kept; the old one is handed back to be dropped outside the lock.
    fn replace_foreign_blob(&self, blob: Option<ForeignBlob>) -> Option<ForeignBlob> {
        let mut state = self.state.lock();
        let State::Bound(_, _, extras) = &mut *state else {
            return None;
        };
        match (extras.as_mut(), blob) {
            (Some(extras), blob) => std::mem::replace(&mut extras.blob, blob),
            (None, Some(blob)) => {
                *extras = Some(Box::new(BoundExtras {
                    content_type: None,
                    package: None,
                    blob: Some(blob),
                }));
                None
            }
            (None, None) => None,
        }
    }

    fn set_bound(&self, pkg: Py<OpcPackage>, lease: PartLease) {
        self.set_bound_with_extras(pkg, lease, None);
    }

    fn set_bound_with_extras(
        &self,
        pkg: Py<OpcPackage>,
        lease: PartLease,
        extras: Option<Box<BoundExtras>>,
    ) {
        let old = std::mem::replace(&mut *self.state.lock(), State::Bound(pkg, lease, extras));
        drop(old);
    }

    fn local_snapshot(&self, py: Python<'_>) -> PyResult<Snapshot> {
        match &*self.state.lock() {
            State::Local(l) => Ok(Snapshot {
                partname: l.partname.clone_ref(py),
                content_type: l.content_type.clone_ref(py),
                package: l.package.clone_ref(py),
                blob: l.blob.clone_ref(py),
                element: l.element.as_ref().map(|e| e.clone_ref(py)),
                rels: l.rels.as_ref().map(|r| r.clone_ref(py)),
            }),
            State::Bound(..) => Err(PyValueError::new_err(
                "the part is already part of a package",
            )),
            State::Blank => Err(missing_attr("Part", "_partname")),
        }
    }

    fn set_local(&self, local: Local) {
        let old = std::mem::replace(&mut *self.state.lock(), State::Local(local));
        drop(old);
    }

    fn get_content_type(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let (pkg, id) = {
            let guard = slf.get().state.lock();
            match &*guard {
                State::Local(l) => return Ok(l.content_type.clone_ref(py)),
                State::Bound(_, _, Some(extras)) if extras.content_type.is_some() => {
                    return Ok(extras.content_type.as_ref().unwrap().clone_ref(py));
                }
                State::Bound(p, lease, _) => (p.clone_ref(py), lease.id(py)),
                State::Blank => return Err(missing_attr(&class_name(slf), "_partname")),
            }
        };
        let handle = pkg.bind(py).get().handle()?.clone();
        let ct = handle.read(py, move |p| {
            Ok(p.try_part(id)?.content_type().map(str::to_owned))
        })?;
        Ok(match ct {
            Some(ct) => PyString::new(py, &ct).into_any().unbind(),
            None => py.None(),
        })
    }

    fn get_package(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        match &*slf.get().state.lock() {
            State::Local(l) => Ok(l.package.clone_ref(py)),
            State::Bound(_, _, Some(extras)) if extras.package.is_some() => {
                Ok(extras.package.as_ref().unwrap().clone_ref(py))
            }
            State::Bound(pkg, _, _) => Ok(pkg.clone_ref(py).into_any()),
            State::Blank => Err(missing_attr(&class_name(slf), "_package")),
        }
    }

    fn get__rels(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        match locate(slf)? {
            Where::Bound(pkg, id) => {
                // Also for a part a finalizer kept, which the package no longer finds.
                let mine = slf
                    .get()
                    .owned_rels
                    .lock()
                    .as_ref()
                    .map(|r| r.clone_ref(py));
                match mine {
                    Some(rels) => Ok(rels),
                    None => OpcPackage::rels_object(pkg.bind(py), Owner::Part(id)),
                }
            }
            Where::Local => {
                if let Some(r) =
                    with_local(slf, "_rels", |l| l.rels.as_ref().map(|r| r.clone_ref(py)))?
                {
                    return Ok(r);
                }
                let partname = Part::partname(slf)?;
                let base = partname.bind(py).getattr("baseURI")?;
                let rels = rels_class(py)?.call1((base,))?.unbind();
                let handle = rels.clone_ref(py);
                let displaced = with_local(slf, "_rels", move |l| l.rels.replace(handle))?;
                drop(displaced);
                Ok(rels)
            }
        }
    }
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "content_type")]
fn part_content_type(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Part::get_content_type(slf.cast::<Part>()?)
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "package")]
fn part_package(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Part::get_package(slf.cast::<Part>()?)
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "rels")]
fn part_rels(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Ok(slf.getattr("_rels")?.unbind())
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_rels")]
fn part_rels_private(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Part::get__rels(slf.cast::<Part>()?)
}

fn copy_dict_out(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    match slf.getattr("__dict__") {
        Ok(d) => Ok(d.call_method0("copy")?.unbind()),
        Err(e) if e.is_instance_of::<PyAttributeError>(py) => Ok(py.None()),
        Err(e) => Err(e),
    }
}

fn copy_dict_in(slf: &Bound<'_, PyAny>, own: &Bound<'_, PyAny>) -> PyResult<()> {
    if own.is_none() {
        return Ok(());
    }
    let dst = slf.getattr("__dict__")?;
    dst.call_method1("update", (own,))?;
    Ok(())
}

fn missing_attr(class: &str, name: &str) -> PyErr {
    PyAttributeError::new_err(format!("'{class}' object has no attribute '{name}'"))
}

fn class_name(slf: &Bound<'_, Part>) -> String {
    type_name(slf.as_any())
}

/// The class as a property's "has no setter" error names it: the qualified name.
fn qualified_class_name(slf: &Bound<'_, Part>) -> String {
    slf.get_type()
        .qualname()
        .map_or_else(|_| class_name(slf), |n| n.to_string())
}

enum Where {
    Bound(Py<OpcPackage>, PartId),
    Local,
}

fn locate(slf: &Bound<'_, Part>) -> PyResult<Where> {
    let py = slf.py();
    match &*slf.get().state.lock() {
        State::Bound(p, lease, _) => Ok(Where::Bound(p.clone_ref(py), lease.id(py))),
        State::Local(_) => Ok(Where::Local),
        State::Blank => Err(missing_attr(&class_name(slf), "_partname")),
    }
}

fn with_local<R>(
    slf: &Bound<'_, Part>,
    name: &str,
    f: impl FnOnce(&mut Local) -> R,
) -> PyResult<R> {
    match &mut *slf.get().state.lock() {
        State::Local(l) => Ok(f(l)),
        _ => Err(missing_attr(&class_name(slf), name)),
    }
}

fn want_bind(
    py: Python<'_>,
    package: &Bound<'_, PyAny>,
    partname: &Bound<'_, PyAny>,
    ct: &Bound<'_, PyAny>,
) -> bool {
    let Ok(pkg) = package.cast::<OpcPackage>() else {
        return false;
    };
    if pkg.get().loading.load(Ordering::SeqCst) || pkg.get().handle.get().is_none() {
        return false;
    }
    let _ = py;
    partname
        .extract::<String>()
        .is_ok_and(|s| s.starts_with('/'))
        && ct.extract::<String>().is_ok()
}

pub(crate) fn init_part(
    slf: &Bound<'_, Part>,
    partname: &Bound<'_, PyAny>,
    content_type: &Bound<'_, PyAny>,
    package: &Bound<'_, PyAny>,
    blob: Option<&Bound<'_, PyAny>>,
    element: Option<&Bound<'_, PyAny>>,
) -> PyResult<()> {
    let py = slf.py();
    let none = || py.None();
    slf.get().set_local(Local {
        partname: partname.clone().unbind(),
        content_type: content_type.clone().unbind(),
        package: package.clone().unbind(),
        blob: blob.map_or_else(none, |b| b.clone().unbind()),
        element: element.map(|e| e.clone().unbind()),
        rels: None,
    });
    let element_ok = element.is_none_or(|e| e.cast::<Element>().is_ok());
    if want_bind(py, package, partname, content_type) && element_ok {
        let pkg = package.cast::<OpcPackage>()?;
        match OpcPackage::adopt(pkg, slf) {
            Ok(_) => {}
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyNotImplementedError>(py) => {
                return Err(e);
            }
            Err(e) => return Err(e),
        }
    }
    Ok(())
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.package.Part", gc)]
impl Part {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(RelatableMixin).add_subclass(Part::blank())
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<()> {
        let given = kit::bind!("pptx.opc.package.Part.__init__", args, kwargs)?;
        let [Some(partname), Some(content_type), Some(package), blob] = &given[..] else {
            return Err(wrong_count());
        };
        init_part(slf, partname, content_type, package, blob.as_ref(), None)
    }

    #[classmethod]
    fn load<'py>(
        cls: &Bound<'py, PyType>,
        partname: &Bound<'py, PyAny>,
        content_type: &Bound<'py, PyAny>,
        package: &Bound<'py, PyAny>,
        blob: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        cls.call1((partname, content_type, package, blob))
    }

    #[getter]
    fn blob(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        match locate(slf)? {
            Where::Local => {
                let blob = with_local(slf, "_blob", |l| l.blob.clone_ref(py))?;
                if blob.bind(py).is_truthy()? {
                    Ok(blob)
                } else {
                    Ok(PyBytes::new(py, b"").into_any().unbind())
                }
            }
            Where::Bound(pkg, id) => {
                match slf.get().kept_blob(py) {
                    Some(Some(object)) if object.bind(py).is_truthy()? => return Ok(object),
                    Some(_) => return Ok(PyBytes::new(py, b"").into_any().unbind()),
                    None => {}
                }
                let handle = pkg.bind(py).get().handle()?.clone();
                let bytes = handle.read(py, move |p| p.owned_blob(id))?;
                Ok(python_blob(py, &bytes).into_any().unbind())
            }
        }
    }

    #[setter]
    fn set_blob(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        match locate(slf)? {
            Where::Local => {
                let old = with_local(slf, "_blob", |l| {
                    std::mem::replace(&mut l.blob, value.clone().unbind())
                })?;
                drop(old);
                Ok(())
            }
            Where::Bound(pkg, id) => {
                let (bytes, foreign) = split_blob(value);
                let handle = pkg.bind(py).get().handle()?.clone();
                let class = qualified_class_name(slf);
                let part = slf.get();
                let old = handle.write(py, move |p| {
                    match p.set_owned_blob(id, bytes) {
                        Err(Error::NoSetter { attr, .. }) => Err(Error::NoSetter { attr, class }),
                        other => other,
                    }?;
                    Ok(part.replace_foreign_blob(foreign))
                })?;
                drop(old);
                Ok(())
            }
        }
    }

    #[getter]
    fn _content_type(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        Part::get_content_type(slf)
    }

    #[getter]
    fn _package(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        Part::get_package(slf)
    }

    #[getter]
    fn partname(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        match locate(slf)? {
            Where::Local => with_local(slf, "_partname", |l| l.partname.clone_ref(py)),
            Where::Bound(pkg, id) => {
                let handle = pkg.bind(py).get().handle()?.clone();
                let name = handle.read(py, move |p| {
                    Ok(p.try_part(id)?.partname().as_str().to_owned())
                })?;
                pack_uri(py, &name)
            }
        }
    }

    #[setter]
    fn set_partname(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        if !is_pack_uri(py, value)? {
            return Err(PyTypeError::new_err(format!(
                "partname must be instance of PackURI, got '{}'",
                type_name(value)
            )));
        }
        match locate(slf)? {
            Where::Local => {
                let old = with_local(slf, "_partname", |l| {
                    std::mem::replace(&mut l.partname, value.clone().unbind())
                })?;
                drop(old);
                Ok(())
            }
            Where::Bound(pkg, id) => {
                let name =
                    PackUri::new(value.extract::<String>()?).map_err(|e| to_py_err(py, e))?;
                let handle = pkg.bind(py).get().handle()?.clone();
                handle.write(py, move |p| {
                    p.try_part(id)?;
                    p.set_partname(id, name);
                    Ok(())
                })
            }
        }
    }

    #[getter]
    fn _partname(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        Part::partname(slf)
    }

    #[setter]
    fn set__partname(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        Part::set_partname(slf, value)
    }

    #[getter]
    fn _blob(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        if slf.is_instance_of::<XmlPart>() {
            return Ok(py.None());
        }
        match locate(slf)? {
            Where::Local => with_local(slf, "_blob", |l| l.blob.clone_ref(py)),
            Where::Bound(..) => match slf.get().kept_blob(py) {
                Some(Some(object)) => Ok(object),
                Some(None) => Ok(py.None()),
                None => Part::blob(slf),
            },
        }
    }

    #[setter]
    fn set__blob(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        Part::set_blob(slf, value)
    }

    fn load_rels_from_xml(
        slf: &Bound<'_, Self>,
        xml_rels: &Bound<'_, PyAny>,
        parts: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let base = Part::partname(slf)?.bind(slf.py()).getattr("baseURI")?;
        slf.getattr("_rels")?
            .call_method1("load_from_xml", (base, xml_rels, parts))
            .map(drop)
    }

    #[pyo3(signature = (file))]
    fn _blob_from_file<'py>(
        &self,
        py: Python<'py>,
        file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        if file.is_instance_of::<PyString>() {
            let io = py.import("io")?;
            let f = io.call_method1("open", (file, "rb"))?;
            let out = f.call_method0("read");
            let closed = f.call_method0("close");
            let out = out?;
            closed?;
            return Ok(out);
        }
        if file.getattr("seek")?.is_callable() {
            file.call_method1("seek", (0,))?;
        }
        file.call_method0("read")
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let own = copy_dict_out(slf.as_any())?;
        let native = match locate(slf) {
            Err(_) => py.None().into_bound(py),
            Ok(Where::Local) => {
                let snap = slf.get().local_snapshot(py)?;
                let pkg = with_local(slf, "_package", |l| l.package.clone_ref(py))?;
                PyTuple::new(
                    py,
                    [
                        snap.partname.into_bound(py),
                        snap.content_type.into_bound(py),
                        pkg.into_bound(py),
                        snap.blob.into_bound(py),
                        snap.element
                            .map_or_else(|| py.None().into_bound(py), |e| e.into_bound(py)),
                        snap.rels
                            .map_or_else(|| py.None().into_bound(py), |r| r.into_bound(py)),
                    ],
                )?
                .into_any()
            }
            Ok(Where::Bound(..)) => {
                let partname = Part::partname(slf)?;
                let content_type = Part::get_content_type(slf)?;
                let package = Part::get_package(slf)?;
                let is_xml = slf.is_instance_of::<XmlPart>();
                let (blob, element) = if is_xml {
                    (py.None(), Some(slf.getattr("_element")?.unbind()))
                } else {
                    (Part::blob(slf)?, None)
                };
                let rels = Part::get__rels(slf)?;
                PyTuple::new(
                    py,
                    [
                        partname.into_bound(py),
                        content_type.into_bound(py),
                        package.into_bound(py),
                        blob.into_bound(py),
                        element.map_or_else(|| py.None().into_bound(py), |e| e.into_bound(py)),
                        rels.into_bound(py),
                    ],
                )?
                .into_any()
            }
        };
        PyTuple::new(py, [own.into_bound(py), native])
    }

    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        let own = state.get_item(0)?;
        let native = state.get_item(1)?;
        copy_dict_in(slf.as_any(), &own)?;
        if !native.is_none() {
            let partname = native.get_item(0)?.unbind();
            let content_type = native.get_item(1)?.unbind();
            let package = native.get_item(2)?.unbind();
            let blob = native.get_item(3)?.unbind();
            let element = native.get_item(4)?;
            let element = (!element.is_none()).then(|| element.unbind());
            let rels = native.get_item(5)?;
            let rels = (!rels.is_none()).then(|| rels.unbind());
            slf.get().set_local(Local {
                partname,
                content_type,
                package,
                blob,
                element,
                rels,
            });
        }
        Ok(())
    }
}

#[kit::pyclass(
    name = "XmlPart",
    module = "rusty_pptx.opc.package",
    extends = Part,
    subclass,
    frozen,
    weakref
)]
pub struct XmlPart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.package.XmlPart", gc)]
impl XmlPart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(RelatableMixin)
            .add_subclass(Part::blank())
            .add_subclass(XmlPart)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<()> {
        let [partname, content_type, package, element] =
            kit::bind!("pptx.opc.package.XmlPart.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        let part = slf.as_super();
        init_part(
            part,
            &partname,
            &content_type,
            &package,
            None,
            Some(&element),
        )
    }

    #[classmethod]
    fn load<'py>(
        cls: &Bound<'py, PyType>,
        partname: &Bound<'py, PyAny>,
        content_type: &Bound<'py, PyAny>,
        package: &Bound<'py, PyAny>,
        blob: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let element = element::parse_xml(py, blob)?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("element", element)?;
        cls.call((partname, content_type, package), Some(&kwargs))
    }

    #[getter]
    fn blob(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let part = slf.as_super();
        match locate(part)? {
            Where::Bound(..) => Part::blob(part),
            Where::Local => {
                let element = with_local(part, "_element", |l| {
                    l.element.as_ref().map(|e| e.clone_ref(py))
                })?
                .ok_or_else(|| missing_attr(&class_name(part), "_element"))?;
                let el = element.bind(py).cast::<Element>().map_err(|_| {
                    PyAttributeError::new_err(format!(
                        "'{}' object has no attribute 'tag'",
                        type_name(element.bind(py))
                    ))
                })?;
                let bytes = el.get().part_bytes(py)?;
                Ok(PyBytes::new(py, &bytes).into_any().unbind())
            }
        }
    }

    #[getter]
    #[frameless]
    fn _element(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let part = slf.as_super();
        match locate(part)? {
            Where::Local => with_local(part, "_element", |l| {
                l.element.as_ref().map(|e| e.clone_ref(py))
            })?
            .ok_or_else(|| missing_attr(&class_name(part), "_element")),
            Where::Bound(pkg, id) => {
                let cached = part.get().root.lock().as_ref().map(|r| r.clone_ref(py));
                if let Some(root) = cached {
                    return Ok(root);
                }
                let handle = pkg.bind(py).get().handle()?.clone();
                let root = handle.read(py, move |p| Ok(p.xml(id)?.root()))?;
                let loc = Loc::new(handle, id);
                let el = element::wrap(py, &loc, root)?.unbind();
                let winner = part
                    .get()
                    .root
                    .lock()
                    .get_or_insert_with(|| el.clone_ref(py))
                    .clone_ref(py);
                Ok(winner)
            }
        }
    }

    #[setter]
    fn set__element(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let part = slf.as_super();
        match locate(part)? {
            Where::Local => {
                let old = with_local(part, "_element", |l| {
                    l.element.replace(value.clone().unbind())
                })?;
                drop(old);
                Ok(())
            }
            Where::Bound(..) => {
                let current = XmlPart::_element(slf)?;
                if current.bind(slf.py()).is(value) {
                    Ok(())
                } else {
                    Err(pyo3::exceptions::PyNotImplementedError::new_err(
                        "the element of a part that belongs to a package cannot be replaced",
                    ))
                }
            }
        }
    }

    fn drop_rel(slf: &Bound<'_, Self>, rId: &Bound<'_, PyAny>) -> PyResult<()> {
        let count: usize = slf.call_method1("_rel_ref_count", (rId,))?.extract()?;
        if count < 2 {
            slf.getattr("_rels")?.call_method1("pop", (rId,))?;
        }
        Ok(())
    }

    #[getter]
    fn part(slf: &Bound<'_, Self>) -> Py<PyAny> {
        slf.clone().into_any().unbind()
    }

    fn _rel_ref_count(slf: &Bound<'_, Self>, rId: &Bound<'_, PyAny>) -> PyResult<usize> {
        let element = slf.getattr("_element")?;
        let ids = element.call_method1("xpath", ("//@r:id",))?;
        let mut n = 0;
        for r in ids.try_iter()? {
            if r?.eq(rId)? {
                n += 1;
            }
        }
        Ok(n)
    }
}

// ----------------------------------------------------------------------------- relationships

#[derive(Default, GcRefs)]
struct RelCache {
    is_external: Option<Py<PyAny>>,
    reltype: Option<Py<PyAny>>,
    rid: Option<Py<PyAny>>,
    target_part: Option<Py<PyAny>>,
    target_partname: Option<Py<PyAny>>,
    target_ref: Option<Py<PyAny>>,
}

#[derive(GcRefs)]
struct RelFields {
    base_uri: Py<PyAny>,
    rid: Py<PyAny>,
    reltype: Py<PyAny>,
    target_mode: Py<PyAny>,
    target: Py<PyAny>,
    /// Shared with the Rust relationship, whichever package it joins, so the lazy values are one.
    #[gc(skip)]
    lazy: Arc<RelLazy>,
}

/// A relationship of a local part, as read for the package it joins.
type Spec = (
    String,
    String,
    std::result::Result<Linked, String>,
    Arc<RelLazy>,
);

/// A part that has joined a package and whose relationships are being read.
struct AdoptFrame {
    id: PartId,
    rels: Py<PyAny>,
    entries: Vec<(String, Py<PyAny>)>,
    next: usize,
    specs: Vec<Spec>,
    /// The part joined for the relationship being read, until that part's own are done.
    awaiting: Option<(PartId, Arc<RelLazy>)>,
}

/// What joining a local part came to.
enum Joined {
    Already(PartId),
    Fresh(PartId, Option<Py<PyAny>>),
}

#[kit::pyclass(
    name = "_Relationship",
    module = "rusty_pptx.opc.package",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Relationship {
    fields: Mutex<Option<RelFields>>,
    cache: Mutex<RelCache>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl Drop for Relationship {
    fn drop(&mut self) {
        if let Some(fields) = self.fields.get_mut().take() {
            crate::kit::gc::release(fields.target);
        }
        if let Some(part) = self.cache.get_mut().target_part.take() {
            crate::kit::gc::release(part);
        }
    }
}

impl Relationship {
    fn make(
        py: Python<'_>,
        base_uri: &str,
        rid: &str,
        reltype: &str,
        target_mode: &str,
        target: Py<PyAny>,
        lazy: Arc<RelLazy>,
    ) -> PyResult<Py<PyAny>> {
        let obj = kit::new(
            py,
            Relationship {
                written: crate::kit::gc::Written::new(),
                fields: Mutex::new(Some(RelFields {
                    base_uri: PyString::new(py, base_uri).into_any().unbind(),
                    rid: PyString::new(py, rid).into_any().unbind(),
                    reltype: PyString::new(py, reltype).into_any().unbind(),
                    target_mode: PyString::new(py, target_mode).into_any().unbind(),
                    target,
                    lazy,
                })),
                cache: Mutex::new(RelCache::default()),
            },
        )?;
        Ok(obj.into_any().unbind())
    }

    fn field<R>(&self, f: impl FnOnce(&RelFields) -> R) -> PyResult<R> {
        match &*self.fields.lock() {
            Some(fields) => Ok(f(fields)),
            None => Err(missing_attr("_Relationship", "_rId")),
        }
    }

    fn cached(
        &self,
        py: Python<'_>,
        pick: impl Fn(&mut RelCache) -> &mut Option<Py<PyAny>>,
        compute: impl FnOnce() -> PyResult<Py<PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let hit = pick(&mut self.cache.lock())
            .as_ref()
            .map(|v| v.clone_ref(py));
        if let Some(v) = hit {
            return Ok(v);
        }
        let v = compute()?;
        let (kept, spare) = {
            let mut cache = self.cache.lock();
            let slot = pick(&mut cache);
            match slot.as_ref() {
                Some(held) => (held.clone_ref(py), Some(v)),
                None => (v.clone_ref(py), slot.replace(v)),
            }
        };
        drop(spare);
        Ok(kept)
    }

    fn lazy(&self) -> PyResult<Arc<RelLazy>> {
        self.field(|f| f.lazy.clone())
    }
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "is_external")]
fn rel_is_external(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let me = slf.cast::<Relationship>()?.get();
    me.cached(
        py,
        |c| &mut c.is_external,
        || {
            let mode = me.field(|f| f.target_mode.clone_ref(py))?;
            Ok(mode
                .bind(py)
                .eq(rtm::EXTERNAL)?
                .into_pyobject(py)?
                .to_owned()
                .into_any()
                .unbind())
        },
    )
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "reltype")]
fn rel_reltype(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let me = slf.cast::<Relationship>()?.get();
    me.cached(
        py,
        |c| &mut c.reltype,
        || me.field(|f| f.reltype.clone_ref(py)),
    )
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "rId")]
fn rel_rid(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let me = slf.cast::<Relationship>()?.get();
    me.cached(py, |c| &mut c.rid, || me.field(|f| f.rid.clone_ref(py)))
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "target_part")]
fn rel_target_part(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let me = slf.cast::<Relationship>()?.get();
    me.cached(
        py,
        |c| &mut c.target_part,
        || {
            if slf.getattr("is_external")?.is_truthy()? {
                return Err(PyValueError::new_err(
                    "`.target_part` property on _Relationship is undefined when target-mode is external",
                ));
            }
            let target = me.field(|f| f.target.clone_ref(py))?;
            if !target.bind(py).is_instance_of::<Part>() {
                return Err(PyAssertionError::new_err(()));
            }
            Ok(target)
        },
    )
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "target_partname")]
fn rel_target_partname(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let me = slf.cast::<Relationship>()?.get();
    me.cached(
        py,
        |c| &mut c.target_partname,
        || {
            if slf.getattr("is_external")?.is_truthy()? {
                return Err(PyValueError::new_err(
                    "`.target_partname` property on _Relationship is undefined when target-mode is external",
                ));
            }
            let lazy = me.lazy()?;
            if let Some(name) = lazy.partname() {
                return pack_uri(py, name.as_str());
            }
            let target = me.field(|f| f.target.clone_ref(py))?;
            if !target.bind(py).is_instance_of::<Part>() {
                return Err(PyAssertionError::new_err(()));
            }
            let name = target.bind(py).getattr("partname")?;
            let Some(first) = name
                .extract::<String>()
                .ok()
                .and_then(|s| PackUri::new(s).ok())
            else {
                return Ok(name.unbind());
            };
            let kept = lazy.seed_partname(first);
            if name.extract::<String>().is_ok_and(|s| s == kept.as_str()) {
                return Ok(name.unbind());
            }
            pack_uri(py, kept.as_str())
        },
    )
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "target_ref")]
fn rel_target_ref(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let me = slf.cast::<Relationship>()?.get();
    me.cached(
        py,
        |c| &mut c.target_ref,
        || {
            let lazy = me.lazy()?;
            if let Some(r) = lazy.target_ref() {
                return Ok(PyString::new(py, r).into_any().unbind());
            }
            let value = if slf.getattr("is_external")?.is_truthy()? {
                let target = me.field(|f| f.target.clone_ref(py))?;
                if !target.bind(py).is_instance_of::<PyString>() {
                    return Err(PyAssertionError::new_err(()));
                }
                target
            } else {
                let base = me.field(|f| f.base_uri.clone_ref(py))?;
                slf.getattr("target_partname")?
                    .call_method1("relative_ref", (base,))?
                    .unbind()
            };
            let Ok(text) = value.bind(py).extract::<String>() else {
                return Ok(value);
            };
            let kept = lazy.seed_target_ref(text.clone());
            if kept == text {
                Ok(value)
            } else {
                Ok(PyString::new(py, kept).into_any().unbind())
            }
        },
    )
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.package._Relationship", gc)]
impl Relationship {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Relationship {
            written: crate::kit::gc::Written::new(),
            fields: Mutex::new(None),
            cache: Mutex::new(RelCache::default()),
        }
    }

    fn __init__(
        &self,
        base_uri: Py<PyAny>,
        rId: Py<PyAny>,
        reltype: Py<PyAny>,
        target_mode: Py<PyAny>,
        target: Py<PyAny>,
    ) -> PyResult<()> {
        drop(put(
            &self.fields,
            Some(RelFields {
                base_uri,
                rid: rId,
                reltype,
                target_mode,
                target,
                lazy: Arc::default(),
            }),
        ));
        Ok(())
    }

    #[classmethod]
    fn from_xml<'py>(
        cls: &Bound<'py, PyType>,
        base_uri: &Bound<'py, PyAny>,
        rel: &Bound<'py, PyAny>,
        parts: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let fields = RelXml::read(rel)?;
        let target = if fields.mode.bind(py).eq(rtm::EXTERNAL)? {
            fields.target_ref.clone_ref(py).into_bound(py)
        } else {
            let packuri = PACK_URI.import(py, "rusty_pptx.opc.packuri", "PackURI")?;
            let key =
                packuri.call_method1("from_rel_ref", (base_uri, fields.target_ref.bind(py)))?;
            parts.get_item(key)?
        };
        cls.call1((base_uri, fields.rid, fields.reltype, fields.mode, target))
    }

    #[getter]
    fn _target(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        self.field(|f| f.target.clone_ref(py))
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let fields = slf.get().fields.lock().as_ref().map(|f| {
            (
                f.base_uri.clone_ref(py),
                f.rid.clone_ref(py),
                f.reltype.clone_ref(py),
                f.target_mode.clone_ref(py),
                f.target.clone_ref(py),
            )
        });
        match fields {
            Some((b, r, rt, m, t)) => Ok(PyTuple::new(
                py,
                [
                    b.into_bound(py),
                    r.into_bound(py),
                    rt.into_bound(py),
                    m.into_bound(py),
                    t.into_bound(py),
                ],
            )?
            .into_any()),
            None => Ok(py.None().into_bound(py)),
        }
    }

    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        if state.is_none() {
            let old = slf.get().fields.lock().take();
            let old_cache = std::mem::take(&mut *slf.get().cache.lock());
            drop((old, old_cache));
            return Ok(());
        }
        let next = RelFields {
            base_uri: state.get_item(0)?.unbind(),
            rid: state.get_item(1)?.unbind(),
            reltype: state.get_item(2)?.unbind(),
            target_mode: state.get_item(3)?.unbind(),
            target: state.get_item(4)?.unbind(),
            lazy: Arc::default(),
        };
        let old = slf.get().fields.lock().replace(next);
        let old_cache = std::mem::take(&mut *slf.get().cache.lock());
        drop((old, old_cache));
        Ok(())
    }
}

type RelEntries = Vec<(String, Py<PyAny>)>;

/// A `<Relationship>` element as `CT_Relationship` reads it: through its accessors when the
/// object has them, from the XML attributes when it is a plain element.
struct RelXml {
    rid: Py<PyAny>,
    reltype: Py<PyAny>,
    mode: Py<PyAny>,
    target_ref: Py<PyAny>,
}

impl RelXml {
    fn read(rel: &Bound<'_, PyAny>) -> PyResult<RelXml> {
        let py = rel.py();
        if rel.is_instance_of::<Element>() {
            let attr = |name: &str| -> PyResult<Py<PyAny>> {
                match rel.call_method1("get", (name,))? {
                    v if v.is_none() => Err(invalid_attribute(py, name, rel)),
                    v => Ok(v.unbind()),
                }
            };
            let mode = match rel.call_method1("get", ("TargetMode",))? {
                v if v.is_none() => PyString::new(py, rtm::INTERNAL).into_any().unbind(),
                v => v.unbind(),
            };
            let target_ref = attr("Target")?;
            let rid = attr("Id")?;
            let reltype = attr("Type")?;
            return Ok(RelXml {
                rid,
                reltype,
                mode,
                target_ref,
            });
        }
        let mode = rel.getattr("targetMode")?.unbind();
        let target_ref = rel.getattr("target_ref")?.unbind();
        Ok(RelXml {
            rid: rel.getattr("rId")?.unbind(),
            reltype: rel.getattr("reltype")?.unbind(),
            mode,
            target_ref,
        })
    }
}

fn invalid_attribute(py: Python<'_>, name: &str, rel: &Bound<'_, PyAny>) -> PyErr {
    let tag = rel
        .getattr("tag")
        .and_then(|t| t.extract::<String>())
        .unwrap_or_default();
    to_py_err(
        py,
        Error::InvalidXml(format!(
            "required '{name}' attribute not present on element {tag}"
        )),
    )
}

#[derive(Default, GcRefs)]
enum RelsState {
    #[default]
    Blank,
    Bound(Py<OpcPackage>, #[gc(skip)] RelsLease),
    Standalone {
        entries: Vec<(String, Py<PyAny>)>,
        #[gc(skip)]
        slots: DictSlots,
    },
}

/// What a `_Relationships` object holds, in its instance dictionary as `_kit_state`.
#[kit::pyclass(
    name = "_RelationshipsState",
    module = "rusty_pptx.opc.package",
    subclass,
    frozen
)]
pub struct Relationships {
    state: Mutex<RelsState>,
    cache: Mutex<FxHashMap<String, Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

/// Whether `obj` is a relationship object made from the package relationship `lazy` belongs to.
fn made_from(py: Python<'_>, obj: &Py<PyAny>, lazy: &Arc<RelLazy>) -> bool {
    obj.bind(py)
        .cast::<Relationship>()
        .ok()
        .and_then(|r| r.get().lazy().ok())
        .is_some_and(|mine| Arc::ptr_eq(&mine, lazy))
}

/// Whether the relationship object `obj` stands for a relationship the package still holds.
fn is_live(py: Python<'_>, obj: &Py<PyAny>) -> bool {
    obj.bind(py)
        .cast::<Relationship>()
        .ok()
        .and_then(|r| r.get().lazy().ok())
        .is_some_and(|lazy| !lazy.is_removed())
}

fn rel_not_found(rid: &Bound<'_, PyAny>) -> PyErr {
    match crate::convert::percent_format(rid.py(), "no relationship with key '%s'", rid) {
        Ok(message) => pyo3::exceptions::PyKeyError::new_err((message.unbind(),)),
        Err(e) => e,
    }
}

enum Step {
    Key(String),
    Done,
    Resized,
    KeysChanged,
}

impl Relationships {
    /// One `next()` of an iterator over the collection's rIds: the scan and the move of the
    /// shared cursor happen under the lock that guards the collection, so concurrent readers
    /// each take a different key. The cursor lock is taken last and held over Rust code only.
    fn step(&self, py: Python<'_>, cursor: &Arc<Mutex<IterCursor>>) -> PyResult<Step> {
        if let Some((pkg, owner)) = self.bound(py) {
            let handle = pkg.bind(py).get().handle()?.clone();
            let cursor = Arc::clone(cursor);
            return handle.read(py, move |p| {
                let rels = p.try_rels(owner)?;
                let mut at = cursor.lock();
                let found = rels
                    .scan_from(at.pos)
                    .map(|(rel, slot)| (rel.rId().to_owned(), slot));
                Ok(at.advance(rels.len(), found))
            });
        }
        match &*self.state.lock() {
            RelsState::Standalone { entries, slots, .. } => {
                let mut at = cursor.lock();
                let found = slots
                    .scan_from(at.pos)
                    .map(|(i, slot)| (entries[i].0.clone(), slot));
                Ok(at.advance(entries.len(), found))
            }
            _ => Err(missing_attr("_Relationships", "_rels")),
        }
    }

    /// `self[rid]` for a key the collection itself just gave.
    fn rel_of_key(&self, py: Python<'_>, rid: &str) -> PyResult<Py<PyAny>> {
        if let Some((pkg, owner)) = self.bound(py) {
            if let Some(found) = self.cached_live(py, rid) {
                return Ok(found);
            }
            return self.bound_rel(py, pkg.bind(py), owner, rid);
        }
        self.get_item(py, PyString::new(py, rid).as_any())
    }

    fn bind_to(&self, pkg: Py<OpcPackage>, lease: RelsLease) {
        let old = std::mem::replace(&mut *self.state.lock(), RelsState::Bound(pkg, lease));
        drop(old);
    }

    fn bound(&self, py: Python<'_>) -> Option<(Py<OpcPackage>, Owner)> {
        match &*self.state.lock() {
            RelsState::Bound(p, lease) => Some((p.clone_ref(py), lease.owner(py))),
            _ => None,
        }
    }

    fn standalone(&self, py: Python<'_>) -> Option<RelEntries> {
        match &*self.state.lock() {
            RelsState::Standalone { entries, .. } => Some(
                entries
                    .iter()
                    .map(|(k, v)| (k.clone(), v.clone_ref(py)))
                    .collect(),
            ),
            _ => None,
        }
    }

    /// The `_Relationship` object of `rid` in a bound collection, kept so `rels[k] is rels[k]`.
    /// The cache is a lock of its own, apart from the package's: an object counts only while
    /// the relationship it was made from is still in the package, because a popped rId is
    /// handed out again and must not reach the object of its previous holder.
    fn bound_rel(
        &self,
        py: Python<'_>,
        pkg: &Bound<'_, OpcPackage>,
        owner: Owner,
        rid: &str,
    ) -> PyResult<Py<PyAny>> {
        if let Some(found) = self.cached_live(py, rid) {
            return Ok(found);
        }
        let handle = pkg.get().handle()?.clone();
        let want = rid.to_owned();
        let data = handle.read(py, move |p| Ok(RelData::of(p.try_rels(owner)?.get(&want)?)));
        let data = match data {
            Ok(d) => d,
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyKeyError>(py) => {
                return Err(pyo3::exceptions::PyKeyError::new_err(format!(
                    "no relationship with key '{rid}'"
                )));
            }
            Err(e) => return Err(e),
        };
        crate::rel_gap::fire(py, "read")?;
        let obj = Self::object_of_rel(py, pkg, &data)?;
        Ok(self.keep(py, rid, &data.lazy, obj))
    }

    fn object_of_rel(
        py: Python<'_>,
        pkg: &Bound<'_, OpcPackage>,
        data: &RelData,
    ) -> PyResult<Py<PyAny>> {
        let (mode, target) = match &data.target {
            Linked3::Part(part) => (rtm::INTERNAL, OpcPackage::part_object(pkg, *part)?),
            Linked3::Url(url) => (rtm::EXTERNAL, PyString::new(py, url).into_any().unbind()),
            Linked3::Object(token) => (rtm::INTERNAL, OpcPackage::object_of(pkg, *token)),
        };
        let lazy = data.lazy.clone();
        Relationship::make(py, &data.base, &data.id, &data.reltype, mode, target, lazy)
    }

    /// The cached object of `rid` while its relationship is still in the package; one that is
    /// not is dropped.
    fn cached_live(&self, py: Python<'_>, rid: &str) -> Option<Py<PyAny>> {
        let found = self.cache.lock().get(rid).map(|r| r.clone_ref(py))?;
        if is_live(py, &found) {
            return Some(found);
        }
        let stale = {
            let mut cache = self.cache.lock();
            match cache.get(rid) {
                Some(held) if held.is(&found) => cache.remove(rid),
                _ => None,
            }
        };
        drop(stale);
        None
    }

    /// Caches `obj` for `rid` unless an object made from the same relationship is there
    /// already, or the relationship has left the package since it was read, and answers the
    /// object that stays.
    fn keep(&self, py: Python<'_>, rid: &str, lazy: &Arc<RelLazy>, obj: Py<PyAny>) -> Py<PyAny> {
        let (kept, spare) = {
            let mut cache = self.cache.lock();
            match cache.get(rid) {
                Some(held) if made_from(py, held, lazy) => (held.clone_ref(py), Some(obj)),
                _ if lazy.is_removed() => (obj, None),
                _ => (obj.clone_ref(py), cache.insert(rid.to_owned(), obj)),
            }
        };
        drop(spare);
        kept
    }

    fn all_rels(&self, py: Python<'_>) -> PyResult<Vec<Py<PyAny>>> {
        if let Some((pkg, owner)) = self.bound(py) {
            let handle = pkg.bind(py).get().handle()?.clone();
            let rids: Vec<String> = handle.read(py, move |p| {
                Ok(p.try_rels(owner)?.rids().map(str::to_owned).collect())
            })?;
            return rids
                .iter()
                .map(|r| self.bound_rel(py, pkg.bind(py), owner, r))
                .collect();
        }
        match self.standalone(py) {
            Some(entries) => Ok(entries.into_iter().map(|(_, r)| r).collect()),
            None => Err(missing_attr("_Relationships", "_rels")),
        }
    }

    /// The object of the relationship `rid` when its target is a managed part.
    fn managed_edge(
        &self,
        py: Python<'_>,
        pkg: &Bound<'_, OpcPackage>,
        owner: Owner,
        rid: &str,
    ) -> PyResult<Option<Py<PyAny>>> {
        if !pkg.get().tables.lock().manages {
            return Ok(None);
        }
        let handle = pkg.get().handle()?.clone();
        let want = rid.to_owned();
        let target = handle.read(py, move |p| {
            let rels = p.try_rels(owner)?;
            let found = rels.get(&want).ok().and_then(|r| r.target_part().ok());
            Ok(found)
        })?;
        match target {
            Some(id) if pkg.get().tables.lock().is_weak(id) => {
                self.edge_object(py, pkg, owner, rid)
            }
            _ => Ok(None),
        }
    }

    /// `bound_rel`, with `None` for a relationship another thread has removed meanwhile.
    fn edge_object(
        &self,
        py: Python<'_>,
        pkg: &Bound<'_, OpcPackage>,
        owner: Owner,
        rid: &str,
    ) -> PyResult<Option<Py<PyAny>>> {
        match self.bound_rel(py, pkg, owner, rid) {
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyKeyError>(py) => Ok(None),
            other => other.map(Some),
        }
    }

    /// The object cached for `rid` when it was made from the relationship `gone`, removed
    /// from the cache; an object of a later relationship with the same rId stays.
    fn take_cached(&self, py: Python<'_>, rid: &str, gone: &Arc<RelLazy>) -> Option<Py<PyAny>> {
        let mut cache = self.cache.lock();
        if cache.get(rid).is_some_and(|held| made_from(py, held, gone)) {
            return cache.remove(rid);
        }
        None
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl Relationships {
    #[new]
    fn __new__() -> Self {
        Relationships {
            written: crate::kit::gc::Written::new(),
            state: Mutex::new(RelsState::Blank),
            cache: Mutex::new(FxHashMap::default()),
        }
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        if matches!(&*slf.get().state.lock(), RelsState::Blank) {
            return Ok(py.None().into_bound(py));
        }
        let rels = slf.get().all_rels(py)?;
        let out = PyList::empty(py);
        for rel in rels {
            let rid = rel.bind(py).getattr("rId")?;
            out.append(PyTuple::new(py, [rid, rel.into_bound(py)])?)?;
        }
        Ok(out.into_any())
    }

    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        if state.is_none() {
            let old = std::mem::replace(&mut *slf.get().state.lock(), RelsState::Blank);
            let old_cache = std::mem::take(&mut *slf.get().cache.lock());
            drop((old, old_cache));
            return Ok(());
        }
        let mut entries = Vec::new();
        let mut slots = DictSlots::default();
        for item in state.try_iter()? {
            let item = item?;
            let rid: String = item.get_item(0)?.extract()?;
            let rel = item.get_item(1)?.unbind();
            slots.push();
            entries.push((rid, rel));
        }
        let old = std::mem::replace(
            &mut *slf.get().state.lock(),
            RelsState::Standalone { entries, slots },
        );
        let old_cache = std::mem::take(&mut *slf.get().cache.lock());
        drop((old, old_cache));
        Ok(())
    }
}

/// The members of `_Relationships`, over the state its object holds.
impl Relationships {
    fn resolve_bound_rid(
        &self,
        py: Python<'_>,
        pkg: &Bound<'_, OpcPackage>,
        owner: Owner,
        rId: &Bound<'_, PyAny>,
        wanted_hash: isize,
    ) -> PyResult<Option<String>> {
        let handle = pkg.get().handle()?.clone();
        if rId.is_exact_instance_of::<PyString>() {
            let rid = rId.extract::<String>()?;
            let probe = rid.clone();
            let present = handle.read(py, move |p| Ok(p.try_rels(owner)?.contains(&probe)))?;
            return Ok(present.then_some(rid));
        }
        let rids: Vec<String> = handle.read(py, move |p| {
            Ok(p.try_rels(owner)?.rids().map(str::to_owned).collect())
        })?;
        for k in rids {
            let ks = PyString::new(py, &k);
            if ks.hash()? == wanted_hash && ks.as_any().eq(rId)? {
                return Ok(Some(k));
            }
        }
        Ok(None)
    }

    fn contains(&self, py: Python<'_>, rId: &Bound<'_, PyAny>) -> PyResult<bool> {
        let wanted_hash = rId.hash()?;
        if let Some((pkg, owner)) = self.bound(py) {
            return Ok(self
                .resolve_bound_rid(py, pkg.bind(py), owner, rId, wanted_hash)?
                .is_some());
        }
        match self.standalone(py) {
            Some(entries) => {
                for (k, _) in entries {
                    let ks = PyString::new(py, &k);
                    if ks.hash()? == wanted_hash && ks.as_any().eq(rId)? {
                        return Ok(true);
                    }
                }
                Ok(false)
            }
            None => Err(missing_attr("_Relationships", "_rels")),
        }
    }

    fn get_item(&self, py: Python<'_>, rId: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let wanted_hash = rId.hash()?;
        if let Some((pkg, owner)) = self.bound(py) {
            if rId.is_exact_instance_of::<PyString>() {
                let rid = rId.extract::<String>()?;
                if let Some(found) = self.cached_live(py, &rid) {
                    return Ok(found);
                }
            }
            let Some(rid) = self.resolve_bound_rid(py, pkg.bind(py), owner, rId, wanted_hash)?
            else {
                return Err(rel_not_found(rId));
            };
            return self.bound_rel(py, pkg.bind(py), owner, &rid);
        }
        match self.standalone(py) {
            Some(entries) => {
                for (k, v) in entries {
                    let ks = PyString::new(py, &k);
                    if ks.hash()? == wanted_hash && ks.as_any().eq(rId)? {
                        return Ok(v);
                    }
                }
                Err(rel_not_found(rId))
            }
            None => Err(missing_attr("_Relationships", "_rels")),
        }
    }

    fn len(&self, py: Python<'_>) -> PyResult<usize> {
        if let Some((pkg, owner)) = self.bound(py) {
            let handle = pkg.bind(py).get().handle()?.clone();
            return handle.read(py, move |p| Ok(p.try_rels(owner)?.len()));
        }
        Ok(self
            .standalone(py)
            .ok_or_else(|| missing_attr("_Relationships", "_rels"))?
            .len())
    }

    fn get_or_add(
        slf: &Bound<'_, Self>,
        collection: &Bound<'_, PyAny>,
        reltype: &Bound<'_, PyAny>,
        target_part: &Bound<'_, PyAny>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        reltype.hash()?;
        let me = slf.get();
        if let Some((pkg, owner)) = me.bound(py) {
            let reltype: String = reltype.extract()?;
            let handle = pkg.bind(py).get().handle()?.clone();
            let target = match OpcPackage::target_of(pkg.bind(py), target_part)? {
                Linked::Part(id) => Target::Part(id),
                Linked::Object(token) => Target::Object(token),
            };
            let to = match target {
                Target::Part(id) => Some(id),
                _ => None,
            };
            let rid = handle.write(py, move |p| {
                p.try_rels_mut(owner)?.try_get_or_add(&reltype, target)
            })?;
            // The collection holds the object of a relationship to a managed part from the
            // moment the relationship is there, which is what keeps that part. Asked after the
            // write: a part being handed over meanwhile finds the relationship, or is weak here.
            if to.is_some_and(|id| pkg.bind(py).get().tables.lock().is_weak(id)) {
                crate::rel_gap::fire(py, "publish")?;
                me.edge_object(py, pkg.bind(py), owner, &rid)?;
            }
            return Ok(PyString::new(py, &rid).into_any().unbind());
        }
        me.standalone_add(collection, reltype, target_part, false)
    }

    fn get_or_add_ext_rel(
        slf: &Bound<'_, Self>,
        collection: &Bound<'_, PyAny>,
        reltype: &Bound<'_, PyAny>,
        target_ref: &Bound<'_, PyAny>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        reltype.hash()?;
        let me = slf.get();
        if let Some((pkg, owner)) = me.bound(py) {
            let reltype: String = reltype.extract()?;
            let url: String = target_ref.extract()?;
            let handle = pkg.bind(py).get().handle()?.clone();
            let rid = handle.write(py, move |p| {
                Ok(p.try_rels_mut(owner)?.get_or_add_ext_rel(&reltype, &url))
            })?;
            return Ok(PyString::new(py, &rid).into_any().unbind());
        }
        me.standalone_add(collection, reltype, target_ref, true)
    }

    fn load_from_xml(
        slf: &Bound<'_, Self>,
        base_uri: &Bound<'_, PyAny>,
        xml_rels: &Bound<'_, PyAny>,
        parts: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let me = slf.get();
        me.clear(py)?;
        let rel_class = py.get_type::<Relationship>();
        let rels_tag = format!(
            "{{{}}}Relationships",
            rusty_pptx_core::opc::constants::ns::OPC_RELATIONSHIPS
        );
        let rels: Bound<'_, PyAny> =
            if xml_rels.is_instance_of::<Element>() && xml_rels.getattr("tag")?.eq(&rels_tag)? {
                xml_rels.call_method1(
                    "findall",
                    (format!(
                        "{{{}}}Relationship",
                        rusty_pptx_core::opc::constants::ns::OPC_RELATIONSHIPS
                    ),),
                )?
            } else {
                xml_rels.getattr("relationship_lst")?
            };
        for rel in rels.try_iter()? {
            let rel = rel?;
            let fields = RelXml::read(&rel)?;
            if fields.mode.bind(py).eq(rtm::INTERNAL)? {
                let packuri = PACK_URI.import(py, "rusty_pptx.opc.packuri", "PackURI")?;
                let name =
                    packuri.call_method1("from_rel_ref", (base_uri, fields.target_ref.bind(py)))?;
                if !parts.contains(&name)? {
                    continue;
                }
            }
            let r = rel_class.call_method1("from_xml", (base_uri, &rel, parts))?;
            let rid: String = r.getattr("rId")?.extract()?;
            if let Some((pkg, owner)) = me.bound(py) {
                let handle = pkg.bind(py).get().handle()?.clone();
                let lazy = r.cast::<Relationship>()?.get().lazy()?;
                let target = r.getattr("_target")?;
                let resolved = if r.getattr("is_external")?.is_truthy()? {
                    Err(target.extract::<String>()?)
                } else {
                    Ok(OpcPackage::as_part_id(pkg.bind(py), &target)?)
                };
                let reltype: String = r.getattr("reltype")?.extract()?;
                let rid_write = rid.clone();
                let target_id = resolved.as_ref().ok().copied();
                let new_lazy = lazy.clone();
                let prev = handle.write(py, move |p| {
                    let rels = p.try_rels_mut(owner)?;
                    let prev = rels
                        .get(&rid_write)
                        .ok()
                        .map(|x| (x.target_part().ok(), x.lazy().clone()));
                    match resolved {
                        Ok(id) => rels.insert_internal_with(&rid_write, &reltype, id, lazy),
                        Err(url) => rels.insert_external_with(&rid_write, &reltype, &url, lazy),
                    }
                    Ok(prev)
                })?;
                if let Some((_, ref old_lazy)) = prev {
                    drop(me.take_cached(py, &rid, old_lazy));
                }
                let target_is_weak =
                    target_id.is_some_and(|id| pkg.bind(py).get().tables.lock().is_weak(id));
                if target_is_weak {
                    drop(me.keep(py, &rid, &new_lazy, r.unbind()));
                }
                if let Some((Some(prev), _)) = prev {
                    OpcPackage::cut_off(pkg.bind(py), vec![prev])?;
                }
            } else {
                let displaced = {
                    let mut state = me.state.lock();
                    if let RelsState::Standalone { entries, slots, .. } = &mut *state {
                        if let Some((_, existing)) = entries.iter_mut().find(|(k, _)| k == &rid) {
                            Some(std::mem::replace(existing, r.unbind()))
                        } else {
                            slots.push();
                            entries.push((rid, r.unbind()));
                            None
                        }
                    } else {
                        None
                    }
                };
                drop(displaced);
            }
        }
        Ok(())
    }

    fn part_with_reltype(&self, py: Python<'_>, reltype: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        reltype.hash()?;
        if let Some((pkg, owner)) = self.bound(py) {
            let key: String = reltype.extract()?;
            let handle = pkg.bind(py).get().handle()?.clone();
            let id = handle.read(py, move |p| p.try_rels(owner)?.part_with_reltype(&key))?;
            return OpcPackage::part_object(pkg.bind(py), id);
        }
        let mut matching = Vec::new();
        for r in self.all_rels(py)? {
            if r.bind(py).getattr("reltype")?.eq(reltype)? {
                matching.push(r);
            }
        }
        let shown = reltype.str()?;
        match matching.len() {
            0 => Err(pyo3::exceptions::PyKeyError::new_err(format!(
                "no relationship of type '{shown}' in collection"
            ))),
            1 => Ok(matching[0].bind(py).getattr("target_part")?.unbind()),
            _ => Err(PyValueError::new_err(format!(
                "multiple relationships of type '{shown}' in collection"
            ))),
        }
    }

    fn pop(&self, py: Python<'_>, rId: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        // `dict.pop` answers an empty dict before hashing the key
        if self.len(py)? == 0 {
            return Err(crate::key_error(rId));
        }
        let wanted_hash = rId.hash()?;
        if let Some((pkg, owner)) = self.bound(py) {
            let Some(rid) = self.resolve_bound_rid(py, pkg.bind(py), owner, rId, wanted_hash)?
            else {
                return Err(crate::key_error(rId));
            };
            let handle = pkg.bind(py).get().handle()?.clone();
            // A managed target is owned across the removal, so that the popped object has it.
            let held = self.managed_edge(py, pkg.bind(py), owner, &rid)?;
            let want = rid.clone();
            let data = handle.write(py, move |p| {
                p.try_rels_mut(owner)?
                    .pop(&want)
                    .map(|rel| RelData::of(&rel))
            })?;
            crate::rel_gap::fire(py, "pop")?;
            let popped = match self.take_cached(py, &rid, &data.lazy) {
                Some(found) => found,
                None => match held.filter(|h| made_from(py, h, &data.lazy)) {
                    Some(held) => held,
                    None => Self::object_of_rel(py, pkg.bind(py), &data)?,
                },
            };
            if let Linked3::Part(target) = data.target {
                OpcPackage::cut_off(pkg.bind(py), vec![target])?;
            }
            return Ok(popped);
        }
        let entries = self
            .standalone(py)
            .ok_or_else(|| missing_attr("_Relationships", "_rels"))?;
        for (key, _) in &entries {
            let ks = PyString::new(py, key);
            if ks.hash()? == wanted_hash && ks.as_any().eq(rId)? {
                let mut state = self.state.lock();
                if let RelsState::Standalone { entries, slots, .. } = &mut *state
                    && let Some(i) = entries.iter().position(|(k, _)| k == key)
                {
                    slots.remove(i);
                    let (_, rel) = entries.remove(i);
                    return Ok(rel);
                }
            }
        }
        Err(crate::key_error(rId))
    }

    fn xml(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        if let Some((pkg, owner)) = self.bound(py) {
            OpcPackage::sync_foreign(pkg.bind(py))?;
            let handle = pkg.bind(py).get().handle()?.clone();
            let bytes = handle.read(py, move |p| p.rels_xml_of(owner))?;
            return Ok(PyBytes::new(py, &bytes).into_any().unbind());
        }
        let mut doc = ropc::relationships_new();
        let root = doc.root();
        let mut rels: Vec<(u128, String, Py<PyAny>)> = Vec::new();
        for r in self.all_rels(py)? {
            let rid: String = r.bind(py).getattr("rId")?.extract()?;
            let n = rid
                .strip_prefix("rId")
                .filter(|d| !d.is_empty() && d.chars().all(|c| c.is_ascii_digit()))
                .and_then(|d| d.parse::<u128>().ok())
                .unwrap_or(0);
            rels.push((n, rid, r));
        }
        rels.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
        for (_, rid, r) in rels {
            let r = r.bind(py);
            let reltype: String = r.getattr("reltype")?.extract()?;
            let target: String = r.getattr("target_ref")?.extract()?;
            let external = r.getattr("is_external")?.is_truthy()?;
            ropc::add_rel(&mut doc, root, &rid, &reltype, &target, external)
                .map_err(|e| to_py_err(py, e))?;
        }
        Ok(PyBytes::new(py, &ropc::xml_file_bytes(&doc))
            .into_any()
            .unbind())
    }

    fn dict_get_item(&self, py: Python<'_>, rId: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        match self.get_item(py, rId) {
            Ok(v) => Ok(v),
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyKeyError>(py) => {
                Err(crate::key_error(rId))
            }
            Err(e) => Err(e),
        }
    }

    fn set_item(
        &self,
        py: Python<'_>,
        rId: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        rId.hash()?;
        if let Some((pkg, owner)) = self.bound(py) {
            let rid: String = rId.extract()?;
            let handle = pkg.bind(py).get().handle()?.clone();
            let lazy = value
                .cast::<Relationship>()
                .ok()
                .and_then(|r| r.get().lazy().ok())
                .unwrap_or_default();
            let reltype: String = value.getattr("reltype")?.extract()?;
            let is_ext = value.getattr("is_external")?.is_truthy()?;
            let target_obj = value.getattr("_target")?;
            let target = if is_ext {
                Target::External(target_obj.extract::<String>()?)
            } else {
                match OpcPackage::target_of(pkg.bind(py), &target_obj)? {
                    Linked::Part(id) => Target::Part(id),
                    Linked::Object(token) => Target::Object(token),
                }
            };
            let rid_write = rid.clone();
            let prev = handle.write(py, move |p| {
                let rels = p.try_rels_mut(owner)?;
                let prev = rels.get(&rid_write).ok().and_then(|r| r.target_part().ok());
                match target {
                    Target::Part(id) => rels.insert_internal_with(&rid_write, &reltype, id, lazy),
                    Target::External(url) => {
                        rels.insert_external_with(&rid_write, &reltype, &url, lazy)
                    }
                    Target::Object(token) => {
                        rels.insert_object_with(&rid_write, &reltype, token, lazy)
                    }
                }
                Ok(prev)
            })?;
            let displaced = self.cache.lock().insert(rid, value.clone().unbind());
            drop(displaced);
            if let Some(prev) = prev {
                OpcPackage::cut_off(pkg.bind(py), vec![prev])?;
            }
            return Ok(());
        }
        let entries = self
            .standalone(py)
            .ok_or_else(|| missing_attr("_Relationships", "_rels"))?;
        let mut matched: Option<String> = None;
        for (k, _) in &entries {
            if PyString::new(py, k).as_any().eq(rId)? {
                matched = Some(k.clone());
                break;
            }
        }
        let rid = match matched {
            Some(k) => k,
            None => rId.extract::<String>()?,
        };
        let displaced = {
            let mut state = self.state.lock();
            match &mut *state {
                RelsState::Standalone { entries, slots, .. } => {
                    if let Some((_, existing)) = entries.iter_mut().find(|(k, _)| k == &rid) {
                        Some(std::mem::replace(existing, value.clone().unbind()))
                    } else {
                        slots.push();
                        entries.push((rid, value.clone().unbind()));
                        None
                    }
                }
                _ => return Err(missing_attr("_Relationships", "_rels")),
            }
        };
        drop(displaced);
        Ok(())
    }

    fn clear(&self, py: Python<'_>) -> PyResult<()> {
        if let Some((pkg, owner)) = self.bound(py) {
            let handle = pkg.bind(py).get().handle()?.clone();
            let removed = handle.write(py, move |p| {
                let rels = p.try_rels_mut(owner)?;
                let removed = part_targets(rels);
                rels.reset();
                Ok(removed)
            })?;
            let old = std::mem::take(&mut *self.cache.lock());
            drop(old);
            return OpcPackage::cut_off(pkg.bind(py), removed);
        }
        let mut old = Vec::new();
        {
            let mut state = self.state.lock();
            match &mut *state {
                RelsState::Standalone { entries, slots, .. } => {
                    slots.reset();
                    // Swap without dropping Python references while the guard is held.
                    std::mem::swap(entries, &mut old);
                }
                _ => return Err(missing_attr("_Relationships", "_rels")),
            }
        }
        drop(old);
        Ok(())
    }

    fn snapshot_dict<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let d = PyDict::new(py);
        for r in self.all_rels(py)? {
            d.set_item(r.bind(py).getattr("rId")?, r)?;
        }
        Ok(d)
    }
}

#[kit::pyclass(name = "_RelsDict", module = "rusty_pptx.opc.package", frozen)]
pub struct RelsDict {
    collection: Mutex<Option<Py<PyAny>>>,
}

impl RelsDict {
    fn state<'py>(
        &self,
        py: Python<'py>,
    ) -> PyResult<(Bound<'py, PyAny>, Bound<'py, Relationships>)> {
        let collection = self
            .collection
            .lock()
            .as_ref()
            .map(|c| c.clone_ref(py))
            .ok_or_else(|| missing_attr("_Relationships", "_rels"))?;
        let collection = collection.into_bound(py);
        let state = state_of(&collection)?;
        Ok((collection, state))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl RelsDict {
    #[new]
    fn __new__() -> Self {
        RelsDict {
            collection: Mutex::new(None),
        }
    }

    fn __getstate__(&self, py: Python<'_>) -> Py<PyAny> {
        self.collection
            .lock()
            .as_ref()
            .map_or_else(|| py.None(), |c| c.clone_ref(py))
    }

    fn __setstate__(&self, state: &Bound<'_, PyAny>) {
        let next = (!state.is_none()).then(|| state.clone().unbind());
        drop(put(&self.collection, next));
    }

    fn __len__(&self, py: Python<'_>) -> PyResult<usize> {
        self.state(py)?.1.get().len(py)
    }

    fn __bool__(&self, py: Python<'_>) -> PyResult<bool> {
        Ok(self.state(py)?.1.get().len(py)? != 0)
    }

    fn __contains__(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        self.state(py)?.1.get().contains(py, key)
    }

    fn __getitem__(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        self.state(py)?.1.get().dict_get_item(py, key)
    }

    fn __setitem__(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        self.state(py)?.1.get().set_item(py, key, value)
    }

    fn __delitem__(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<()> {
        self.state(py)?.1.get().pop(py, key).map(drop)
    }

    fn __iter__(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self.state(py)?.0.call_method0("__iter__")?.unbind())
    }

    #[pyo3(signature = (key, *args))]
    fn pop(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        args: &Bound<'_, PyTuple>,
    ) -> PyResult<Py<PyAny>> {
        if args.len() > 1 {
            return Err(PyTypeError::new_err(format!(
                "pop expected at most 2 arguments, got {}",
                args.len() + 1
            )));
        }
        match self.state(py)?.1.get().pop(py, key) {
            Ok(v) => Ok(v),
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyKeyError>(py) && args.len() == 1 => {
                Ok(args.get_item(0)?.unbind())
            }
            Err(e) => Err(e),
        }
    }

    #[pyo3(signature = (key, default = None))]
    fn get(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        default: Option<Py<PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        match self.state(py)?.1.get().dict_get_item(py, key) {
            Ok(v) => Ok(v),
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyKeyError>(py) => {
                Ok(default.unwrap_or_else(|| py.None()))
            }
            Err(e) => Err(e),
        }
    }

    fn keys(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self
            .state(py)?
            .1
            .get()
            .snapshot_dict(py)?
            .call_method0("keys")?
            .unbind())
    }

    fn values(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self
            .state(py)?
            .1
            .get()
            .snapshot_dict(py)?
            .call_method0("values")?
            .unbind())
    }

    fn items(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self
            .state(py)?
            .1
            .get()
            .snapshot_dict(py)?
            .call_method0("items")?
            .unbind())
    }

    fn copy(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self
            .state(py)?
            .1
            .get()
            .snapshot_dict(py)?
            .into_any()
            .unbind())
    }

    fn clear(&self, py: Python<'_>) -> PyResult<()> {
        self.state(py)?.1.get().clear(py)
    }

    #[pyo3(signature = (key, default = None))]
    fn setdefault(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        default: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let (_, state) = self.state(py)?;
        match state.get().dict_get_item(py, key) {
            Ok(v) => Ok(v),
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyKeyError>(py) => {
                let none = py.None().into_bound(py);
                let val = default.unwrap_or(&none);
                state.get().set_item(py, key, val)?;
                Ok(val.clone().unbind())
            }
            Err(e) => Err(e),
        }
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn update(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let tmp = PyDict::new(py);
        tmp.call_method("update", args, kwargs)?;
        let (_, state) = self.state(py)?;
        for (k, v) in tmp.iter() {
            state.get().set_item(py, &k, &v)?;
        }
        Ok(())
    }

    fn __eq__(&self, py: Python<'_>, other: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let lhs = self.state(py)?.1.get().snapshot_dict(py)?;
        if let Ok(rhs) = other.cast::<RelsDict>() {
            let rhs = rhs.get().state(py)?.1.get().snapshot_dict(py)?;
            return Ok(PyBool::new(py, lhs.as_any().eq(rhs.as_any())?)
                .to_owned()
                .into_any()
                .unbind());
        }
        if other.is_instance_of::<PyDict>() {
            return Ok(PyBool::new(py, lhs.as_any().eq(other)?)
                .to_owned()
                .into_any()
                .unbind());
        }
        Ok(py.NotImplemented())
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self
            .state(py)?
            .1
            .get()
            .snapshot_dict(py)?
            .repr()?
            .into_any()
            .unbind())
    }
}

pub struct RelationshipCollection;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.opc.package._Relationships",
    py_bases = ["typing.Mapping[builtins.str, builtins.object]"],
    export = "_Relationships"
)]
impl RelationshipCollection {
    fn __init__(slf: &Bound<'_, PyAny>, base_uri: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.setattr("_base_uri", base_uri)
    }

    fn __contains__(slf: &Bound<'_, PyAny>, rId: &Bound<'_, PyAny>) -> PyResult<bool> {
        state_of(slf)?.get().contains(slf.py(), rId)
    }

    fn __getitem__(slf: &Bound<'_, PyAny>, rId: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        state_of(slf)?.get().get_item(slf.py(), rId)
    }

    fn __iter__(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let len = state_of(slf)?.get().len(py)?;
        let it = RelsIter {
            core: IterCore::shared(RelsBody {
                rels: Mutex::new(Some(slf.clone().unbind())),
                cursor: Arc::new(Mutex::new(IterCursor {
                    used: Some(len),
                    pos: 0,
                    remaining: len,
                    done: false,
                })),
            }),
        };
        Ok(kit::new(py, it)?.into_any().unbind())
    }

    fn __len__(slf: &Bound<'_, PyAny>) -> PyResult<usize> {
        state_of(slf)?.get().len(slf.py())
    }

    fn get_or_add(
        slf: &Bound<'_, PyAny>,
        reltype: &Bound<'_, PyAny>,
        target_part: &Bound<'_, PyAny>,
    ) -> PyResult<Py<PyAny>> {
        Relationships::get_or_add(&state_of(slf)?, slf, reltype, target_part)
    }

    fn get_or_add_ext_rel(
        slf: &Bound<'_, PyAny>,
        reltype: &Bound<'_, PyAny>,
        target_ref: &Bound<'_, PyAny>,
    ) -> PyResult<Py<PyAny>> {
        Relationships::get_or_add_ext_rel(&state_of(slf)?, slf, reltype, target_ref)
    }

    fn load_from_xml(
        slf: &Bound<'_, PyAny>,
        base_uri: &Bound<'_, PyAny>,
        xml_rels: &Bound<'_, PyAny>,
        parts: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        Relationships::load_from_xml(&state_of(slf)?, base_uri, xml_rels, parts)
    }

    fn part_with_reltype(
        slf: &Bound<'_, PyAny>,
        reltype: &Bound<'_, PyAny>,
    ) -> PyResult<Py<PyAny>> {
        state_of(slf)?.get().part_with_reltype(slf.py(), reltype)
    }

    fn pop(slf: &Bound<'_, PyAny>, rId: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        state_of(slf)?.get().pop(slf.py(), rId)
    }

    #[getter]
    fn xml(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        state_of(slf)?.get().xml(slf.py())
    }
}

/// `_Relationships._rels`: the live relationships mapping by rId.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_rels")]
fn relationships_rels(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let _ = state_of(slf)?;
    let view = RelsDict {
        collection: Mutex::new(Some(slf.clone().unbind())),
    };
    Ok(kit::new(py, view)?.into_any().unbind())
}

impl Relationships {
    fn standalone_add(
        &self,
        collection: &Bound<'_, PyAny>,
        reltype: &Bound<'_, PyAny>,
        target: &Bound<'_, PyAny>,
        external: bool,
    ) -> PyResult<Py<PyAny>> {
        let py = collection.py();
        let entries = self
            .standalone(py)
            .ok_or_else(|| missing_attr("_Relationships", "_rels"))?;
        for (rid, r) in &entries {
            let r = r.bind(py);
            if !r.getattr("reltype")?.eq(reltype)? {
                continue;
            }
            if r.getattr("is_external")?.is_truthy()? != external {
                continue;
            }
            let have = if external {
                r.getattr("target_ref")?
            } else {
                r.getattr("target_part")?
            };
            if have.eq(target)? {
                return Ok(PyString::new(py, rid).into_any().unbind());
            }
        }
        if self.bound(py).is_some() {
            let state = state_of(collection)?;
            return if external {
                Self::get_or_add_ext_rel(&state, collection, reltype, target)
            } else {
                Self::get_or_add(&state, collection, reltype, target)
            };
        }
        let n = entries.len();
        let mut rid = (1..=n + 1)
            .rev()
            .map(|i| format!("rId{i}"))
            .find(|c| !entries.iter().any(|(k, _)| k == c))
            .expect("more distinct rIds than relationships");
        let mode = if external {
            rtm::EXTERNAL
        } else {
            rtm::INTERNAL
        };
        let base = collection.getattr("_base_uri")?.unbind();
        let rel = kit::new(
            py,
            Relationship {
                written: crate::kit::gc::Written::new(),
                fields: Mutex::new(Some(RelFields {
                    base_uri: base,
                    rid: PyString::new(py, &rid).into_any().unbind(),
                    reltype: reltype.clone().unbind(),
                    target_mode: PyString::intern(py, mode).into_any().unbind(),
                    target: target.clone().unbind(),
                    lazy: Arc::default(),
                })),
                cache: Mutex::new(RelCache::default()),
            },
        )?;
        let became_bound = {
            let mut state = self.state.lock();
            match &mut *state {
                RelsState::Standalone { entries, slots, .. } => {
                    if entries.iter().any(|(k, _)| k == &rid) {
                        rid = (1..=entries.len() + 1)
                            .rev()
                            .map(|i| format!("rId{i}"))
                            .find(|c| !entries.iter().any(|(k, _)| k == c))
                            .expect("more distinct rIds than relationships");
                        if let Some(fields) = rel.get().fields.lock().as_mut() {
                            fields.rid = PyString::new(py, &rid).into_any().unbind();
                        }
                    }
                    slots.push();
                    entries.push((rid.clone(), rel.into_any().unbind()));
                    false
                }
                RelsState::Bound(..) => true,
                RelsState::Blank => return Err(missing_attr("_Relationships", "_rels")),
            }
        };
        if became_bound {
            let state = state_of(collection)?;
            return if external {
                Self::get_or_add_ext_rel(&state, collection, reltype, target)
            } else {
                Self::get_or_add(&state, collection, reltype, target)
            };
        }
        Ok(PyString::new(py, &rid).into_any().unbind())
    }
}

#[derive(Clone, Copy, kit::NoRefs)]
struct IterCursor {
    /// The size the dict had when the iterator last agreed with it; `None` once it saw it change.
    used: Option<usize>,
    pos: usize,
    remaining: usize,
    done: bool,
}

impl IterCursor {
    /// `dictiter_iternextkey`: the size check first, then the end, then the count of keys the
    /// dict had when the iterator was made.
    fn advance(&mut self, len: usize, found: Option<(String, usize)>) -> Step {
        if self.done {
            return Step::Done;
        }
        if self.used != Some(len) {
            self.used = None;
            return Step::Resized;
        }
        match found {
            None => {
                self.done = true;
                Step::Done
            }
            Some(_) if self.remaining == 0 => {
                self.done = true;
                Step::KeysChanged
            }
            Some((rid, slot)) => {
                self.pos = slot + 1;
                self.remaining -= 1;
                Step::Key(rid)
            }
        }
    }
}

/// `iter(rels._rels)`: a dict key iterator over the live collection, so a collection changed
/// during iteration fails as the dict does.
#[kit::pyclass(name = "dict_keyiterator", module = "builtins", frozen)]
pub struct RelsIter {
    core: IterCore,
}

#[derive(GcRefs)]
struct RelsBody {
    rels: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    cursor: Arc<Mutex<IterCursor>>,
}

impl SharedBody for RelsBody {
    fn advance(&self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let Some(rels) = self.rels.lock().as_ref().map(|r| r.clone_ref(py)) else {
            return Ok(None);
        };
        let step = state_of(rels.bind(py))?.get().step(py, &self.cursor)?;
        let ended = match step {
            Step::Key(rid) => return Ok(Some(PyString::new(py, &rid).into_any().unbind())),
            Step::Resized => {
                return Err(pyo3::exceptions::PyRuntimeError::new_err(
                    "dictionary changed size during iteration",
                ));
            }
            Step::Done => Ok(None),
            Step::KeysChanged => Err(pyo3::exceptions::PyRuntimeError::new_err(
                "dictionary keys changed during iteration",
            )),
        };
        let old = put(&self.rels, None);
        drop((old, rels));
        ended
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, iterator)]
impl RelsIter {
    fn __length_hint__(&self, py: Python<'_>) -> PyResult<usize> {
        let Some(Some((rels, cursor))) = self.core.peek_shared::<RelsBody, _>(|b| {
            b.rels
                .lock()
                .as_ref()
                .map(|r| (r.clone_ref(py), b.cursor.clone()))
        }) else {
            return Ok(0);
        };
        let len = state_of(rels.bind(py))?.get().len(py)?;
        let at = *cursor.lock();
        Ok(if !at.done && at.used == Some(len) {
            at.remaining
        } else {
            0
        })
    }
}

// ----------------------------------------------------------------------------- content types

#[kit::pyclass(
    name = "_ContentTypeMap",
    module = "rusty_pptx.opc.package",
    subclass,
    frozen,
    weakref
)]
pub struct ContentTypeMap {
    maps: Mutex<Option<(Py<PyAny>, Py<PyAny>)>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.package._ContentTypeMap", gc)]
impl ContentTypeMap {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        ContentTypeMap {
            written: crate::kit::gc::Written::new(),
            maps: Mutex::new(None),
        }
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__<'py>(
        &self,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<()> {
        let [overrides, defaults] =
            kit::bind!("pptx.opc.package._ContentTypeMap.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        drop(put(
            &self.maps,
            Some((overrides.unbind(), defaults.unbind())),
        ));
        Ok(())
    }

    fn __getitem__(&self, py: Python<'_>, partname: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        if !is_pack_uri(py, partname)? {
            return Err(PyTypeError::new_err(format!(
                "_ContentTypeMap key must be <type 'PackURI'>, got {}",
                type_name(partname)
            )));
        }
        let (overrides, defaults) = match &*self.maps.lock() {
            Some((o, d)) => (o.clone_ref(py), d.clone_ref(py)),
            None => return Err(missing_attr("_ContentTypeMap", "_overrides")),
        };
        let (overrides, defaults) = (overrides.bind(py), defaults.bind(py));
        if overrides.contains(partname)? {
            return Ok(overrides.get_item(partname)?.unbind());
        }
        let ext = partname.getattr("ext")?;
        if defaults.contains(&ext)? {
            return Ok(defaults.get_item(&ext)?.unbind());
        }
        Err(pyo3::exceptions::PyKeyError::new_err(format!(
            "no content-type for partname '{}' in [Content_Types].xml",
            partname.str()?
        )))
    }

    #[classmethod]
    fn from_xml<'py>(
        cls: &Bound<'py, PyType>,
        content_types_xml: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let bytes: Vec<u8> = match content_types_xml.cast::<PyString>() {
            Ok(s) => s.to_cow()?.as_bytes().to_vec(),
            Err(_) => bytes_like(content_types_xml)?,
        };
        let (overrides, defaults) =
            rusty_pptx_core::opc::content_types::ContentTypeMap::from_xml(&bytes)
                .map_err(|e| to_py_err(py, e))?
                .into_pairs();
        let dict_class = py
            .import("rusty_pptx.opc.shared")?
            .getattr("CaseInsensitiveDict")?;
        let build = |pairs: Vec<(String, String)>| dict_class.call1((pairs,));
        cls.call1((build(overrides)?, build(defaults)?))
    }
}

/// What `OpcPackage.save` hands the writer: the parts whose bytes Python computes, and the
/// reads of Python state a member's turn needs.
struct PackageSave<'a, 'py> {
    slf: &'a Bound<'py, OpcPackage>,
    held: FxHashMap<PartId, Py<PyAny>>,
}

impl PackageSave<'_, '_> {
    /// Whether the bytes of `id` are Python's now: its class defines `blob`, or it was given
    /// an object to ask. A part nobody made an object for is Python's only through its class.
    fn classify(&mut self, py: Python<'_>, id: PartId) -> PyResult<bool> {
        let me = self.slf.get();
        let object = me.tables.lock().part(py, id);
        if let Some(object) = object {
            let live = overrides_blob(py, object.bind(py))?
                || object
                    .bind(py)
                    .cast::<Part>()
                    .is_ok_and(|part| part.get().live_blob());
            self.held.insert(id, object);
            return Ok(live);
        }
        let kind = me.handle()?.read(py, |pkg| Ok(pkg.try_part(id)?.kind()))?;
        let PartKind::Custom { id: cid, .. } = kind else {
            return Ok(false);
        };
        let overrides = match me.classes().class_of(py, cid) {
            Some(cls) => match cls.bind(py).cast::<PyType>() {
                Ok(ty) => overrides_blob_type(py, ty)?,
                Err(_) => false,
            },
            None => false,
        };
        if overrides {
            let object = OpcPackage::part_object(self.slf, id)?;
            self.held.insert(id, object);
        }
        Ok(overrides)
    }
}

impl streams::SaveHooks for PackageSave<'_, '_> {
    fn custom(&mut self, py: Python<'_>, parts: &[PartId]) -> PyResult<Vec<PartId>> {
        let me = self.slf.get();
        let mut custom = Vec::new();
        let mut unmaterialized = Vec::new();
        for &id in parts {
            let object = me.tables.lock().part(py, id);
            if let Some(object) = object {
                if overrides_blob(py, object.bind(py))?
                    || object
                        .bind(py)
                        .cast::<Part>()
                        .is_ok_and(|part| part.get().live_blob())
                {
                    custom.push(id);
                }
                self.held.insert(id, object);
            } else {
                unmaterialized.push(id);
            }
        }
        if !unmaterialized.is_empty() {
            let classes = me.classes();
            let handle = me.handle()?;
            let kinds: Vec<(PartId, PartKind)> = handle.read(py, |pkg| {
                let mut out = Vec::with_capacity(unmaterialized.len());
                for &id in &unmaterialized {
                    out.push((id, pkg.try_part(id)?.kind()));
                }
                Ok(out)
            })?;
            let mut cid_overrides: FxHashMap<u32, bool> = FxHashMap::default();
            for (id, kind) in kinds {
                let PartKind::Custom { id: cid, .. } = kind else {
                    continue;
                };
                let overrides = match cid_overrides.get(&cid) {
                    Some(&v) => v,
                    None => {
                        let v = match classes.class_of(py, cid) {
                            Some(cls) => match cls.bind(py).cast::<PyType>() {
                                Ok(ty) => overrides_blob_type(py, ty)?,
                                Err(_) => false,
                            },
                            None => false,
                        };
                        cid_overrides.insert(cid, v);
                        v
                    }
                };
                if overrides {
                    let object = OpcPackage::part_object(self.slf, id)?;
                    custom.push(id);
                    self.held.insert(id, object);
                }
            }
        }
        Ok(custom)
    }

    fn is_custom(&mut self, py: Python<'_>, id: PartId) -> PyResult<bool> {
        self.classify(py, id)
    }

    fn blob<'py>(&mut self, py: Python<'py>, id: PartId) -> PyResult<Bound<'py, PyAny>> {
        let object = match self.held.get(&id) {
            Some(object) => object.clone_ref(py),
            None => {
                let object = OpcPackage::part_object(self.slf, id)?;
                self.held.insert(id, object.clone_ref(py));
                object
            }
        };
        object.into_bound(py).getattr("blob")
    }

    fn volatile(&self) -> bool {
        !self.slf.get().tables.lock().foreign.is_empty()
    }

    fn refresh(&mut self, _py: Python<'_>) -> PyResult<()> {
        OpcPackage::sync_foreign(self.slf)
    }

    fn check_content_types(&self) -> bool {
        self.slf
            .get()
            .has_invalid_content_type
            .load(Ordering::Acquire)
    }

    fn validate_content_types(&mut self, py: Python<'_>, parts: &[PartId]) -> PyResult<()> {
        let objects = parts
            .iter()
            .map(|&id| OpcPackage::part_object(self.slf, id))
            .collect::<PyResult<Vec<_>>>()?;
        let list = PyList::new(py, objects)?;
        py.import("rusty_pptx.opc.serialized")?
            .getattr("_ContentTypesItem")?
            .call_method1("xml_for", (list,))?;
        Ok(())
    }
}

/// `_PackageLoader` dispatches through the class and its instance, as upstream does.
#[kit::pyclass(
    name = "_PackageLoader",
    module = "rusty_pptx.opc.package",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct PackageLoader;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.package._PackageLoader", gc)]
impl PackageLoader {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        PackageLoader
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<()> {
        let [pkg_file, package] =
            kit::bind!("pptx.opc.package._PackageLoader.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        slf.setattr("_pkg_file", pkg_file)?;
        slf.setattr("_package", package)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn load<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [pkg_file, package] = kit::bind!("pptx.opc.package._PackageLoader.load", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        cls.call1((pkg_file, package))?.call_method0("_load")
    }

    /// `(pkg_xml_rels, parts)`: every part constructed, then given its relationships.
    #[pyo3(signature = (*args, **kwargs))]
    fn _load<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [] = kit::bind!("pptx.opc.package._PackageLoader._load", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let parts = slf.getattr(intern!(py, "_parts"))?;
        let xml_rels = slf.getattr(intern!(py, "_xml_rels"))?;
        load_part_relationships(&parts, &xml_rels)?;
        let package_uri = py
            .import("rusty_pptx.opc.packuri")?
            .getattr("PACKAGE_URI")?;
        PyTuple::new(py, [xml_rels.get_item(package_uri)?, parts]).map(Bound::into_any)
    }

    /// `CT_Relationships` parsed from the rels XML of `partname`, an empty one without.
    #[pyo3(signature = (*args, **kwargs))]
    fn _xml_rels_for<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [partname] = kit::bind!(
            "pptx.opc.package._PackageLoader._xml_rels_for",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let rels_xml = slf
            .getattr(intern!(py, "_package_reader"))?
            .call_method1(intern!(py, "rels_xml_for"), (partname,))?;
        let xml = if rels_xml.is_none() {
            PyBytes::new(py, EMPTY_RELATIONSHIPS).into_any()
        } else {
            rels_xml
        };
        py.import("rusty_pptx.oxml")?
            .getattr("parse_xml")?
            .call1((xml,))
    }
}

const EMPTY_RELATIONSHIPS: &[u8] =
    b"<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"/>";

/// Load each part's relationships after every part has been constructed.
fn load_part_relationships(parts: &Bound<'_, PyAny>, xml_rels: &Bound<'_, PyAny>) -> PyResult<()> {
    for item in parts.call_method0("items")?.try_iter()? {
        let (partname, part) = item?.extract::<(Bound<'_, PyAny>, Bound<'_, PyAny>)>()?;
        part.call_method1("load_rels_from_xml", (xml_rels.get_item(&partname)?, parts))?;
    }
    Ok(())
}

/// The `<Relationship>` children of a parsed `.rels` root.
fn relationship_elements<'py>(rels: &Bound<'py, PyAny>) -> PyResult<Vec<Bound<'py, PyAny>>> {
    rels.call_method1(
        "findall",
        ("{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",),
    )?
    .try_iter()?
    .collect()
}

/// `_PackageLoader._package_reader`, evaluated once per instance by `lazyproperty`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.opc.package._PackageLoader._package_reader")]
#[pyo3(name = "_package_reader")]
fn loader_package_reader<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    py.import("rusty_pptx.opc.serialized")?
        .getattr("PackageReader")?
        .call1((slf.getattr(intern!(py, "_pkg_file"))?,))
}

/// `_PackageLoader._content_types`, evaluated once per instance by `lazyproperty`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.opc.package._PackageLoader._content_types")]
#[pyo3(name = "_content_types")]
fn loader_content_types<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let uri = py
        .import("rusty_pptx.opc.packuri")?
        .getattr("CONTENT_TYPES_URI")?;
    let xml = slf.getattr(intern!(py, "_package_reader"))?.get_item(uri)?;
    py.import("rusty_pptx.opc.package")?
        .getattr("_ContentTypeMap")?
        .call_method1("from_xml", (xml,))
}

/// `_PackageLoader._xml_rels`: the rels of the package and of every part reached from it,
/// depth first as upstream's recursion visits them.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.opc.package._PackageLoader._xml_rels")]
#[pyo3(name = "_xml_rels")]
fn loader_xml_rels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let packuri = py.import("rusty_pptx.opc.packuri")?;
    let external = py
        .import("rusty_pptx.opc.constants")?
        .getattr("RELATIONSHIP_TARGET_MODE")?
        .getattr("EXTERNAL")?;
    let package_uri = packuri.getattr("PACKAGE_URI")?;
    let pack_uri = packuri.getattr("PackURI")?;
    let xml_rels = PyDict::new(py);
    let visited = pyo3::types::PySet::empty(py)?;
    let root = slf.call_method1(intern!(py, "_xml_rels_for"), (&package_uri,))?;
    xml_rels.set_item(&package_uri, &root)?;
    visited.add(&package_uri)?;
    let mut stack = vec![(
        package_uri.getattr("baseURI")?,
        relationship_elements(&root)?,
        0usize,
    )];
    while let Some((base_uri, rels, next)) = stack.last_mut() {
        let Some(rel) = rels.get(*next).cloned() else {
            stack.pop();
            continue;
        };
        *next += 1;
        if rel.getattr("targetMode")?.eq(&external)? {
            continue;
        }
        let target =
            pack_uri.call_method1("from_rel_ref", (&*base_uri, rel.getattr("target_ref")?))?;
        if visited.contains(&target)? {
            continue;
        }
        let child = slf.call_method1(intern!(py, "_xml_rels_for"), (&target,))?;
        xml_rels.set_item(&target, &child)?;
        visited.add(&target)?;
        let list = relationship_elements(&child)?;
        stack.push((target.getattr("baseURI")?, list, 0));
    }
    Ok(xml_rels.into_any())
}

/// `_PackageLoader._parts`: every part the relationships reach that the package holds, built by
/// `PartFactory`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.opc.package._PackageLoader._parts")]
#[pyo3(name = "_parts")]
fn loader_parts<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let content_types = slf.getattr(intern!(py, "_content_types"))?;
    let package = slf.getattr(intern!(py, "_package"))?;
    let reader = slf.getattr(intern!(py, "_package_reader"))?;
    let factory = py
        .import("rusty_pptx.opc.package")?
        .getattr("PartFactory")?;
    let parts = PyDict::new(py);
    for partname in slf.getattr(intern!(py, "_xml_rels"))?.try_iter()? {
        let partname = partname?;
        if partname.ne("/")? && reader.contains(&partname)? {
            let kwargs = PyDict::new(py);
            kwargs.set_item("blob", reader.get_item(&partname)?)?;
            let part = factory.call(
                (&partname, content_types.get_item(&partname)?, &package),
                Some(&kwargs),
            )?;
            parts.set_item(&partname, part)?;
        }
    }
    Ok(parts.into_any())
}

/// The package and the part a part object or its relationship collection names, had the way the
/// binding has them: from the lease the object keeps.
#[cfg(feature = "test-hooks")]
pub(crate) fn leased_part_for_test(obj: &Bound<'_, PyAny>) -> PyResult<(Handle, PartId)> {
    let py = obj.py();
    let bound = match obj.cast::<Part>() {
        Ok(part) => part.get().bound(py),
        Err(_) => match held_state(obj)?.and_then(|state| state.get().bound(py)) {
            Some((package, Owner::Part(id))) => Some((package, id)),
            _ => None,
        },
    };
    let (package, id) = bound.ok_or_else(|| PyValueError::new_err("no part of a package"))?;
    let handle = package.bind(py).get().handle()?.clone();
    Ok((handle, id))
}

/// `pptx.opc.oxml.serialize_part_xml`.
#[guard_macros::guarded]
#[kit::pyfunction]
pub(crate) fn serialize_part_xml<'py>(part_elm: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = part_elm.py();
    let el = part_elm.cast::<Element>().map_err(|_| {
        PyTypeError::new_err(format!(
            "Argument 'element_or_tree' has incorrect type (expected lxml.etree._Element, got {})",
            type_name(part_elm)
        ))
    })?;
    Ok(PyBytes::new(py, &el.get().part_bytes(py)?).into_any())
}

// ----------------------------------------------------------------------------- functions

pub struct PartFactoryMembers;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.opc.package.PartFactory", export = "_PartFactory")]
impl PartFactoryMembers {
    #[staticmethod]
    fn __new__<'py>(
        cls: &Bound<'py, PyAny>,
        partname: &Bound<'py, PyAny>,
        content_type: &Bound<'py, PyAny>,
        package: &Bound<'py, PyAny>,
        blob: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let part_class = cls.call_method1("_part_cls_for", (content_type,))?;
        part_class.call_method1("load", (partname, content_type, package, blob))
    }

    #[classmethod]
    fn _part_cls_for<'py>(
        cls: &Bound<'py, PyAny>,
        content_type: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let table = cls.getattr("part_type_for")?;
        if table.contains(content_type)? {
            return table.get_item(content_type);
        }
        Ok(py.get_type::<Part>().into_any())
    }
}

#[guard_macros::guarded]
#[kit::pyfunction]
pub(crate) fn _presentation_part<'py>(package: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    package.getattr("main_document_part")
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<RelatableMixin>(m)?;
    kit::register_function_as(m, "_relatable_mixin_rels", relatable_mixin_rels_kit)?;
    kit::register::<OpcPackage>(m)?;
    kit::register_function_as(m, "_opc_package_rels", opc_package_rels_kit)?;
    kit::register::<Part>(m)?;
    kit::register_function_as(m, "_part_content_type", part_content_type_kit)?;
    kit::register_function_as(m, "_part_package", part_package_kit)?;
    kit::register_function_as(m, "_part_rels", part_rels_kit)?;
    kit::register_function_as(m, "_part_rels_private", part_rels_private_kit)?;
    kit::register::<XmlPart>(m)?;
    kit::register::<Relationship>(m)?;
    kit::register_function_as(m, "_relationship_is_external", rel_is_external_kit)?;
    kit::register_function_as(m, "_relationship_reltype", rel_reltype_kit)?;
    kit::register_function_as(m, "_relationship_rid", rel_rid_kit)?;
    kit::register_function_as(m, "_relationship_target_part", rel_target_part_kit)?;
    kit::register_function_as(m, "_relationship_target_partname", rel_target_partname_kit)?;
    kit::register_function_as(m, "_relationship_target_ref", rel_target_ref_kit)?;
    kit::register::<Relationships>(m)?;
    kit::register_mixin::<RelationshipCollection>(m)?;
    kit::register_function_as(m, "_relationships_rels", relationships_rels_kit)?;
    kit::register::<ContentTypeMap>(m)?;
    kit::register::<PackageLoader>(m)?;
    kit::register_function_as(
        m,
        "_package_loader_package_reader",
        loader_package_reader_kit,
    )?;
    kit::register_function_as(m, "_package_loader_content_types", loader_content_types_kit)?;
    kit::register_function_as(m, "_package_loader_xml_rels", loader_xml_rels_kit)?;
    kit::register_function_as(m, "_package_loader_parts", loader_parts_kit)?;
    kit::register_function(m, serialize_part_xml_kit)?;
    kit::register_mixin::<PartFactoryMembers>(m)?;
    kit::register_function(m, _presentation_part_kit)?;
    Ok(())
}
