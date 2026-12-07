//! The element proxy: python-pptx's lxml-subset `.element` API over the Rust tree.
//!
//! One wrapper per live node (see `registry`), holding a pin so a removed subtree stays valid
//! while a Python reference to it exists, and the node's current home, which moves when an
//! adoption carries the node into another part or package.
//!
//! Nothing here runs Python while a package lock is held: every closure handed to the handle
//! sees only Rust values, and wrappers are built after the lock is released.

use std::cell::Cell;
use std::time::{Duration, Instant};

use crate::kit::iter::{Body, IterCore};
use crate::kit::{self, GcRefs};
use parking_lot::Mutex;
use pyo3::exceptions::{
    PyAttributeError, PyIndexError, PyModuleNotFoundError, PyNotImplementedError, PyRuntimeError,
    PySyntaxError, PyTypeError, PyValueError,
};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyBool, PyByteArray, PyBytes, PyDict, PyFloat, PyInt, PyList, PySlice, PyString, PyTuple,
    PyType,
};
use rusty_pptx_core::error::{Error, Result};
use rusty_pptx_core::opc::{PackUri, Package, PartBody, PartId, PartKind};
use rusty_pptx_core::oxml::engine::{self, Arg, Ret};
use rusty_pptx_core::oxml::schema_generated::BASEOXMLELEMENT;
use rusty_pptx_core::oxml::simpletypes::SimpleType;
use rusty_pptx_core::oxml::{CLASSES, NeedText, Op, PyVal, Text, Which, class_by_name};
use rusty_pptx_core::xml::elementpath::TagMatch;
use rusty_pptx_core::xml::ns::{NSMAP, prefix_for_uri, uri_for_prefix};
use rusty_pptx_core::xml::{
    Document, NodeId, NodeKind, PinGuard, Place, QName, Slice, VocabKey, XItem, XValue, adopt,
    adopt_into, elementpath,
};
use smallvec::SmallVec;

use crate::answer::{self, Answer, Named};
use crate::element_iter::{AncestorIter, DepthIter, TextIter};
use crate::errors::to_py_err;
use crate::handle::{Handle, Pair};
use crate::loc::HomeKeep;
use crate::locks::put;
use crate::registry;

type PathNs = Vec<(Option<String>, String)>;
type UserNs = Vec<(Option<String>, Option<String>)>;

static XML_SIMPLE_TYPES: PyOnceLock<Py<PyDict>> = PyOnceLock::new();

/// Keep the classes that XML descriptors declare even if a module name is rebound later.
#[guard_macros::guarded]
#[kit::pyfunction]
fn _bind_xml_simple_types(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = module.py();
    XML_SIMPLE_TYPES.get_or_try_init(py, || {
        let types = PyDict::new(py);
        for simple_type in SimpleType::ALL {
            let name = simple_type.name();
            types.set_item(name, module.getattr(name)?)?;
        }
        Ok::<_, PyErr>(types.unbind())
    })?;
    Ok(())
}

/// Mirror lxml's process-local, 101-entry selector cache for integer conversion timing. Only
/// fixed-size hashes are retained, so a series of long selector strings cannot grow the cache.
fn prepare_element_path(py: Python<'_>, path: &str, ns: &Option<PathNs>) -> PyResult<()> {
    use std::hash::Hasher;
    // Two independent 64-bit SipHash lanes, so the key is 128 bits without a digest crate.
    let mut lanes = [
        std::collections::hash_map::DefaultHasher::new(),
        std::collections::hash_map::DefaultHasher::new(),
    ];
    lanes[1].write_u8(0xA5);
    // lxml normalizes a trailing slash to an implicit wildcard before constructing its key,
    // so `a/` and `a/*` are one selector.
    let normalized_len = path.len() + usize::from(path.ends_with('/'));
    for lane in &mut lanes {
        lane.write_u64(normalized_len as u64);
        lane.write(path.as_bytes());
        if path.ends_with('/') {
            lane.write(b"*");
        }
    }
    let mut put = |bytes: &[u8]| {
        for lane in &mut lanes {
            lane.write_u64(bytes.len() as u64);
            lane.write(bytes);
        }
    };
    if let Some(ns) = ns {
        let mut entries = ns.iter().collect::<Vec<_>>();
        entries.sort();
        for (prefix, uri) in entries {
            match prefix {
                Some(prefix) => {
                    put(&[1]);
                    put(prefix.as_bytes());
                }
                None => put(&[0]),
            }
            put(uri.as_bytes());
        }
    }
    let mut bytes = [0u8; 16];
    bytes[..8].copy_from_slice(&lanes[0].finish().to_be_bytes());
    bytes[8..].copy_from_slice(&lanes[1].finish().to_be_bytes());
    let module = py.import("rusty_pptx._native")?;
    let cache = module
        .getattr("_elementpath_cache")?
        .cast_into::<PyDict>()?;
    let key = PyBytes::new(py, &bytes);
    if cache.contains(&key)? {
        return Ok(());
    }
    if cache.len() > 100 {
        cache.clear();
    }
    let limit = if path.len() > 640 {
        crate::handle::current_digit_limit(py)?
    } else {
        0
    };
    let mut conversion_error = None;
    let pairs = ns_refs(ns);
    let result = elementpath::build_validating(path, pairs.as_deref(), &mut |text, caught| {
        if limit == 0 || text.chars().filter(|c| c.is_numeric()).count() <= limit {
            return Ok(());
        }
        match py
            .import("builtins")
            .and_then(|m| m.getattr("int"))
            .and_then(|f| f.call1((text,)))
        {
            Ok(_) => Ok(()),
            Err(error) => {
                conversion_error = Some(if caught {
                    PySyntaxError::new_err("unsupported expression")
                } else {
                    error
                });
                Err(Error::Value(
                    "element path integer conversion failed".into(),
                ))
            }
        }
    });
    if let Some(error) = conversion_error {
        return Err(error);
    }
    result.map_err(|error| to_py_err(py, error))?;
    cache.set_item(key, py.None())?;
    Ok(())
}

pub(crate) const SCRATCH: &str = "/_scratch.xml";
const BODY_PLACEHOLDER: &[u8] = b"<_/>";

pub use crate::loc::Loc;

#[kit::pyclass(
    name = "_Element",
    module = "lxml.etree",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Element {
    #[gc(skip)]
    loc: Mutex<Loc>,
    #[gc(skip)]
    pin: PinGuard,
    #[gc(skip)]
    registered: registry::Registered,
    /// The `str` the last read of `tag` answered, kept so a held element answers every read with
    /// one object (lxml's does) and without rebuilding it.
    #[gc(skip)]
    tag_cache: kit::gc::LeafStr,
}

/// The registered class of `CLASSES[class]`, found once per process: importing its module
/// and reading its registry for every wrapper cost two calls through the interpreter, and a
/// second recursion unit under a tight limit that python-pptx's C proxy factory never spends.
pub(crate) fn registered_class<'py>(
    py: Python<'py>,
    class: usize,
) -> PyResult<Option<Bound<'py, PyType>>> {
    let slots =
        REGISTERED_CLASSES.get_or_init(py, || CLASSES.iter().map(|_| PyOnceLock::new()).collect());
    if let Some(found) = slots[class].get(py) {
        return Ok(Some(found.bind(py).clone()));
    }
    let spec = &CLASSES[class];
    let module_name = format!(
        "rusty_pptx.{}",
        spec.module.strip_prefix("pptx.").unwrap_or(spec.module)
    );
    let module = match py.import(&module_name) {
        Ok(module) => module,
        Err(error) if error.is_instance_of::<PyModuleNotFoundError>(py) => {
            let missing: Option<String> = error.value(py).getattr("name")?.extract()?;
            if missing.as_deref().is_some_and(|name| {
                module_name == name || module_name.starts_with(&format!("{name}."))
            }) {
                return Ok(None);
            }
            return Err(error);
        }
        Err(error) => return Err(error),
    };
    // Each module captures its registered classes when first imported, just as the upstream
    // parser keeps its class mapping even if a module's public binding later changes.
    let found = match module.getattr("_element_class_registry") {
        Ok(registry) => registry.cast::<PyDict>()?.get_item(spec.name)?,
        Err(error) if error.is_instance_of::<PyAttributeError>(py) => None,
        Err(error) => return Err(error),
    };
    let found = match found {
        Some(found) => found,
        None => match module.getattr(spec.name) {
            Ok(found) => found,
            Err(error) if error.is_instance_of::<PyAttributeError>(py) => return Ok(None),
            Err(error) => return Err(error),
        },
    };
    let found = found.cast_into::<PyType>()?;
    let base = py.get_type::<BaseElement>();
    if !found.is_subclass(&base)? {
        return Err(PyTypeError::new_err(
            "registered XML class does not inherit BaseOxmlElement",
        ));
    }
    for layout in [
        "__basicsize__",
        "__itemsize__",
        "__dictoffset__",
        "__weakrefoffset__",
    ] {
        if found.getattr(layout)?.ne(base.getattr(layout)?)?
            || found
                .getattr(layout)?
                .ne(py.get_type::<Element>().getattr(layout)?)?
        {
            return Err(PyTypeError::new_err(
                "registered XML class does not share the BaseOxmlElement layout",
            ));
        }
    }
    let _ = slots[class].set(py, found.clone().unbind());
    Ok(Some(found))
}

static REGISTERED_CLASSES: PyOnceLock<Vec<PyOnceLock<Py<PyType>>>> = PyOnceLock::new();

/// Build an internable wrapper only after the document lock is released. The tag was
/// captured alongside the pin, so this does not re-enter the document for class lookup.
fn new_element<'py>(py: Python<'py>, loc: Loc, pin: PinGuard) -> PyResult<Bound<'py, Element>> {
    let class = pin.pinned_class();
    let Some(class) = class else {
        let kind = pin.pinned_non_element();
        let exact = kit::new(py, Element::new(loc, pin))?;
        if let Some(kind) = kind {
            let class = match kind {
                NodeKind::Comment => py.get_type::<CommentElement>(),
                NodeKind::Pi => py.get_type::<ProcessingInstructionElement>(),
                _ => py.get_type::<EntityElement>(),
            };
            swap_class(&exact, &class);
        }
        return Ok(exact);
    };
    let Some(class) = registered_class(py, class)? else {
        return kit::new(py, Element::new(loc, pin));
    };
    // Allocation and any Python callbacks run without document locks. The base constructor is
    // called as a slot, not through `__new__`, so a registered class costs the caller no frame
    // that python-pptx's C proxy factory does not.
    let exact = kit::new(py, Element::new(loc, pin))?;
    // SAFETY: `exact` is a fresh, unshared instance of the base class, and `registered_class`
    // admitted `class` only after checking that it is a heap subclass whose instances have the
    // base class's size, dictionary and weak-reference offsets, which is what makes CPython's own
    // `object.__class__` assignment valid; this is that assignment without its attribute lookup,
    // audit event and layout re-check (a reference moves from the old type to the new one).
    swap_class(&exact, &class);
    if let Some(tag) = exact.get().pin.pinned_tag()
        && let Some(text) = registered_tag(py, tag)
    {
        // A registered element answers its tag from this first reference, as an element does
        // that has been read once.
        exact.get().set_tag_cache(py, Some(&text));
    }
    Ok(exact)
}

/// `object.__class__ = class` for a fresh, unshared instance, without the attribute lookup, the
/// audit event and the layout re-check.
///
/// The caller passes a class that is a heap subclass of the object's own with its layout: the
/// registered classes are checked for it by [`registered_class`], the three kind classes below add
/// no field.
fn swap_class(object: &Bound<'_, Element>, class: &Bound<'_, PyType>) {
    // SAFETY: `object` is a fresh, unshared instance of the base class, and `class` has its size,
    // dictionary and weak-reference offsets (see above), which is what makes CPython's own
    // assignment valid; a reference moves from the old type to the new one.
    unsafe {
        let pointer = object.as_ptr();
        let old = pyo3::ffi::Py_TYPE(pointer);
        pyo3::ffi::Py_INCREF(class.as_ptr());
        (*pointer).ob_type = class.as_type_ptr();
        pyo3::ffi::Py_DECREF(old.cast());
    }
}

/// Whether `element` is one of lxml's own element classes, with no members of python-pptx's.
fn is_plain(element: &Bound<'_, Element>) -> bool {
    let class = element.get_type();
    class.is(element.py().get_type::<Element>()) || element.is_instance_of::<ContentOnlyElement>()
}

/// `lxml.etree.__ContentOnlyElement`: what a comment, a processing instruction and an entity
/// reference are, so that a missing member is named after the node.
#[kit::pyclass(
    name = "__ContentOnlyElement",
    module = "lxml.etree",
    extends = Element,
    subclass,
    frozen
)]
pub struct ContentOnlyElement;

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl ContentOnlyElement {}

#[kit::pyclass(
    name = "_Comment",
    module = "lxml.etree",
    extends = ContentOnlyElement,
    subclass,
    frozen
)]
pub struct CommentElement;

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl CommentElement {}

#[kit::pyclass(
    name = "_ProcessingInstruction",
    module = "lxml.etree",
    extends = ContentOnlyElement,
    subclass,
    frozen
)]
pub struct ProcessingInstructionElement;

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl ProcessingInstructionElement {}

#[kit::pyclass(
    name = "_Entity",
    module = "lxml.etree",
    extends = ContentOnlyElement,
    subclass,
    frozen
)]
pub struct EntityElement;

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl EntityElement {}

/// The `{uri}local` string of a name made of vocabulary names, made once for the process: the
/// names of the vocabulary are few and fixed, which a name a document brings is not.
fn vocabulary_tag(py: Python<'_>, key: VocabKey) -> Py<PyAny> {
    use std::sync::LazyLock;
    type Made = rustc_hash::FxHashMap<VocabKey, Py<PyAny>>;
    static MADE: LazyLock<Mutex<Made>> = LazyLock::new(|| Mutex::new(Made::default()));
    let found = MADE.lock().get(&key).map(Py::as_ptr);
    if let Some(found) = found {
        // SAFETY: an entry is never removed, so the string it names is alive, and the interpreter
        // is held by this call.
        return unsafe { Bound::<PyAny>::from_borrowed_ptr(py, found) }.unbind();
    }
    let clark = key.clark();
    let made = PyString::new(py, &clark).into_any().unbind();
    let kept = made.clone_ref(py);
    let rejected = match MADE.lock().entry(key) {
        std::collections::hash_map::Entry::Occupied(_) => Some(kept),
        std::collections::hash_map::Entry::Vacant(slot) => {
            slot.insert(kept);
            None
        }
    };
    drop(rejected);
    made
}

/// The `{uri}local` string of `TAGS[tag]`, made once: a registered tag is a fixed name, so every
/// element of it reads one object, as an element reads the one its last read left.
fn registered_tag(py: Python<'_>, tag: usize) -> Option<Py<PyAny>> {
    static STRINGS: PyOnceLock<Vec<PyOnceLock<Py<PyString>>>> = PyOnceLock::new();
    let slots = STRINGS.get_or_init(py, || {
        rusty_pptx_core::oxml::TAGS
            .iter()
            .map(|_| PyOnceLock::new())
            .collect()
    });
    let slot = slots.get(tag)?;
    if let Some(found) = slot.get(py) {
        return Some(found.clone_ref(py).into_any());
    }
    let (nsptag, _) = rusty_pptx_core::oxml::TAGS[tag];
    let (prefix, local) = nsptag.split_once(':')?;
    let clark = format!("{{{}}}{local}", uri_for_prefix(prefix)?);
    let text = PyString::new(py, &clark).unbind();
    let _ = slot.set(py, text);
    slot.get(py).map(|found| found.clone_ref(py).into_any())
}

impl Drop for Element {
    fn drop(&mut self) {
        let cached = self.tag_cache.take_mut();
        if !cached.is_null() {
            // SAFETY: the cache owns this reference; the wrapper is being freed under the GIL.
            Python::attach(|py| drop(unsafe { Bound::<PyAny>::from_owned_ptr(py, cached) }));
        }
    }
}

impl registry::Wrapper for Element {
    fn registered(&self) -> &registry::Registered {
        &self.registered
    }
}

// ----------------------------------------------------------------------------- conversions

use crate::kit::typename::type_name;

fn bytes_or_unicode(obj: &Bound<'_, PyAny>) -> PyErr {
    PyTypeError::new_err(format!(
        "Argument must be bytes or unicode, got '{}'",
        type_name(obj)
    ))
}

const NOT_XML_STRING: &str =
    "All strings must be XML compatible: Unicode or ASCII, no NULL bytes or control characters";

#[cfg(unix)]
type AsUtf8AndSize = unsafe extern "C" fn(
    *mut pyo3::ffi::PyObject,
    *mut pyo3::ffi::Py_ssize_t,
) -> *const std::os::raw::c_char;

/// `PyUnicode_AsUTF8AndSize` where the stable ABI has it, from CPython 3.10. Looked up rather than
/// linked: a `cp39-abi3` wheel may name only the symbols of 3.9's stable ABI.
#[cfg(unix)]
fn as_utf8_and_size(py: Python<'_>) -> Option<AsUtf8AndSize> {
    static FOUND: PyOnceLock<Option<AsUtf8AndSize>> = PyOnceLock::new();
    *FOUND.get_or_init(py, || {
        if py.version_info() < (3, 10) {
            return None;
        }
        // SAFETY: the name is a C string; a null answer is refused below.
        let symbol =
            unsafe { libc::dlsym(libc::RTLD_DEFAULT, c"PyUnicode_AsUTF8AndSize".as_ptr()) };
        // SAFETY: the stable ABI fixes this function's signature for every 3.10 and later.
        (!symbol.is_null())
            .then(|| unsafe { std::mem::transmute::<*mut libc::c_void, AsUtf8AndSize>(symbol) })
    })
}

/// Whether `str_text` borrows the interpreter's UTF-8 form: CPython 3.10 and later on Unix.
#[cfg(feature = "test-hooks")]
pub(crate) fn str_text_borrows(py: Python<'_>) -> bool {
    #[cfg(unix)]
    return as_utf8_and_size(py).is_some();
    #[cfg(not(unix))]
    return {
        let _ = py;
        false
    };
}

/// The borrowed path of `str_text`; `None` where the interpreter has no such function.
#[cfg(unix)]
pub(crate) fn str_text_borrowed<'a>(
    s: &'a Bound<'_, PyString>,
) -> Option<PyResult<std::borrow::Cow<'a, str>>> {
    let as_utf8_and_size = as_utf8_and_size(s.py())?;
    let mut size = 0;
    // SAFETY: `s` is a live `str`; the buffer it answers belongs to the object, stays valid
    // as long as the object lives, and holds `size` bytes of UTF-8.
    let data = unsafe { as_utf8_and_size(s.as_ptr(), &mut size) };
    if data.is_null() {
        return Some(Err(PyErr::fetch(s.py())));
    }
    // SAFETY: as above; the interpreter's UTF-8 form is valid UTF-8.
    let bytes = unsafe { std::slice::from_raw_parts(data.cast::<u8>(), size as usize) };
    Some(Ok(std::borrow::Cow::Borrowed(unsafe {
        std::str::from_utf8_unchecked(bytes)
    })))
}

/// The text of a `str`, borrowed from the object where the interpreter keeps its UTF-8 form. The
/// limited API of 3.9 has only `PyUnicode_AsUTF8String`, which makes a `bytes` per call.
pub(crate) fn str_text<'a>(s: &'a Bound<'_, PyString>) -> PyResult<std::borrow::Cow<'a, str>> {
    #[cfg(unix)]
    if let Some(borrowed) = str_text_borrowed(s) {
        return borrowed;
    }
    s.to_cow()
}

/// lxml `_utf8`: a `str`, or ASCII `bytes`.
pub(crate) fn utf8(obj: &Bound<'_, PyAny>) -> PyResult<String> {
    if let Ok(s) = obj.cast::<PyString>() {
        return Ok(s.to_cow()?.into_owned());
    }
    if let Ok(b) = obj.cast::<PyBytes>() {
        return match std::str::from_utf8(b.as_bytes()) {
            Ok(s) if s.is_ascii() => Ok(s.to_owned()),
            _ => Err(pyo3::exceptions::PyValueError::new_err(NOT_XML_STRING)),
        };
    }
    Err(bytes_or_unicode(obj))
}

/// What `element.tag = value` takes: a `str`, ASCII bytes (`bytes`, `bytearray`, or a subclass
/// through `bytes(value)`), or an `lxml.etree.QName`; its text, and the object `tag` then answers.
fn tag_value<'py>(value: &Bound<'py, PyAny>) -> PyResult<(String, Bound<'py, PyAny>)> {
    let py = value.py();
    if value.is_exact_instance_of::<PyString>() {
        return Ok((check_xml_text(utf8(value)?)?, value.clone()));
    }
    if let Ok(text) = value.cast::<PyString>() {
        let text = check_xml_text(text.to_cow()?.into_owned())?;
        return Ok((text.clone(), PyString::new(py, &text).into_any()));
    }
    if value.is_instance_of::<PyBytes>() || value.is_instance_of::<pyo3::types::PyByteArray>() {
        let exact = if value.is_exact_instance_of::<PyBytes>()
            || value.is_exact_instance_of::<pyo3::types::PyByteArray>()
        {
            value.clone()
        } else {
            py.get_type::<PyBytes>().call1((value,))?
        };
        let raw: Vec<u8> = exact.extract()?;
        let text = match std::str::from_utf8(&raw) {
            Ok(s) if s.is_ascii() => s.to_owned(),
            _ => return Err(pyo3::exceptions::PyValueError::new_err(NOT_XML_STRING)),
        };
        return Ok((check_xml_text(text)?, exact));
    }
    if let Ok(etree) = py.import("sys")?.getattr("modules")?.get_item("lxml.etree")
        && let Ok(qname) = etree.getattr("QName")
        && value.is_instance(&qname)?
    {
        let text: String = value.getattr("text")?.extract()?;
        // The cache keeps no object that can reach the element (a QName subclass may).
        let text = check_xml_text(text)?;
        return Ok((text.clone(), PyString::new(py, &text).into_any()));
    }
    Err(bytes_or_unicode(value))
}

fn check_xml_text(text: String) -> PyResult<String> {
    if text.chars().any(|c| {
        matches!(c, '\u{0}'..='\u{8}' | '\u{b}' | '\u{c}' | '\u{e}'..='\u{1f}' | '\u{fffe}' | '\u{ffff}')
    }) {
        return Err(pyo3::exceptions::PyValueError::new_err(NOT_XML_STRING));
    }
    Ok(text)
}

fn opt_utf8(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
    if obj.is_none() {
        Ok(None)
    } else {
        utf8(obj).map(Some)
    }
}

fn incorrect_type(arg: &str, expected: &str, obj: &Bound<'_, PyAny>) -> PyErr {
    PyTypeError::new_err(format!(
        "Argument '{arg}' has incorrect type (expected {expected}, got {})",
        type_name(obj)
    ))
}

pub(crate) fn element_arg<'py>(
    obj: &Bound<'py, PyAny>,
    arg: &str,
) -> PyResult<Bound<'py, Element>> {
    obj.clone()
        .cast_into::<Element>()
        .map_err(|_| incorrect_type(arg, "lxml.etree._Element", obj))
}

fn str_opt(py: Python<'_>, s: Option<&str>) -> Py<PyAny> {
    match s {
        Some(s) => PyString::new(py, s).into_any().unbind(),
        None => py.None(),
    }
}

/// `PyNumber_Index` then `PyLong_AsSsize_t`, as lxml's `__getitem__` takes its index: an int beyond
/// the C word raises `OverflowError: Python int too large to convert to C ssize_t`.
fn int_index(obj: &Bound<'_, PyAny>) -> PyResult<isize> {
    let py = obj.py();
    // SAFETY: `obj` is live; `PyNumber_Index` returns a new reference or null with the error
    // set, and `PyLong_AsSsize_t` returns -1 with the error set when it fails.
    unsafe {
        let index = Bound::from_owned_ptr_or_err(py, pyo3::ffi::PyNumber_Index(obj.as_ptr()))?;
        let value = pyo3::ffi::PyLong_AsSsize_t(index.as_ptr());
        if value == -1 && !pyo3::ffi::PyErr_Occurred().is_null() {
            return Err(PyErr::fetch(py));
        }
        Ok(value)
    }
}

/// lxml converts the step, then asks for the child count: an element with no children answers
/// before either end is converted, so `empty` leaves them unread.
fn slice_of(slice: &Bound<'_, PySlice>, empty: bool) -> PyResult<Slice> {
    let part = |name: &str| -> PyResult<Option<isize>> {
        let v = slice.getattr(name)?;
        if v.is_none() {
            return Ok(None);
        }
        let not_an_index = || {
            PyTypeError::new_err(
                "slice indices must be integers or None or have an __index__ method",
            )
        };
        // SAFETY: `v` is live; `PyNumber_Index` returns a new reference or null with the error set.
        let index =
            unsafe { Bound::from_owned_ptr_or_err(v.py(), pyo3::ffi::PyNumber_Index(v.as_ptr())) }
                .map_err(|error| {
                    if error.is_instance_of::<PyTypeError>(v.py())
                        && !v.hasattr("__index__").unwrap_or(false)
                    {
                        not_an_index()
                    } else {
                        error
                    }
                })?;
        match index.extract::<isize>() {
            Ok(i) => Ok(Some(i)),
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyOverflowError>(v.py()) => {
                Ok(Some(if index.lt(0)? { isize::MIN } else { isize::MAX }))
            }
            Err(e) => Err(e),
        }
    };
    let step = part("step")?.map(|s| s.max(-isize::MAX));
    if step == Some(0) {
        return Ok(Slice {
            start: None,
            stop: None,
            step,
        });
    }
    if empty {
        return Ok(Slice {
            start: None,
            stop: None,
            step,
        });
    }
    Ok(Slice {
        start: part("start")?,
        stop: part("stop")?,
        step,
    })
}

/// `for key, value in item` as lxml's compiled code unpacks it: it reads at most three items
/// and words the failures its own way.
fn lxml_unpack2<'py>(item: &Bound<'py, PyAny>) -> PyResult<(Bound<'py, PyAny>, Bound<'py, PyAny>)> {
    let mut iter = item.try_iter()?;
    let mut take = |have: usize| -> PyResult<Bound<'py, PyAny>> {
        match iter.next().transpose()? {
            Some(v) => Ok(v),
            None => Err(pyo3::exceptions::PyValueError::new_err(format!(
                "need more than {have} value{} to unpack",
                if have == 1 { "" } else { "s" }
            ))),
        }
    };
    let first = take(0)?;
    let second = take(1)?;
    if iter.next().transpose()?.is_some() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "too many values to unpack (expected 2)",
        ));
    }
    Ok((first, second))
}

fn ns_value(k: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
    if k.is_none() {
        Ok(None)
    } else {
        Ok(Some(utf8(k)?))
    }
}

/// The pairs of an XPath `namespaces` argument: a dict's items, else any iterable of pairs.
fn xpath_pairs(ns: &Bound<'_, PyAny>) -> PyResult<UserNs> {
    let mut out = Vec::new();
    if let Ok(dict) = ns.cast::<PyDict>() {
        for (k, v) in dict.iter() {
            out.push((ns_value(&k)?, ns_value(&v)?));
        }
        return Ok(out);
    }
    for item in crate::kit::iter::interruptible(ns)? {
        let (k, v) = lxml_unpack2(&item?)?;
        out.push((ns_value(&k)?, ns_value(&v)?));
    }
    Ok(out)
}

/// The pairs of an element path `namespaces` argument: whatever has `items()`.
fn path_pairs(ns: &Bound<'_, PyAny>) -> PyResult<UserNs> {
    if let Ok(dict) = ns.cast::<PyDict>() {
        return dict_pairs(dict.as_any());
    }
    ns.contains(ns.py().None())?;
    let mut out = Vec::new();
    for item in crate::kit::iter::interruptible(&ns.call_method0("items")?)? {
        let (k, v) = lxml_unpack2(&item?)?;
        out.push((ns_value(&k)?, ns_value(&v)?));
    }
    Ok(out)
}

/// The `(path, namespaces)` of a call of lxml's own `_Element.xpath`.
fn lxml_xpath_args(
    _py: Python<'_>,
    args: &Bound<'_, PyTuple>,
    kwargs: Option<&Bound<'_, PyDict>>,
) -> PyResult<(String, Option<UserNs>, bool)> {
    let path_keyword = kwargs.map(|k| k.get_item("_path")).transpose()?.flatten();
    if args.len() > 1 || (args.is_empty() && path_keyword.is_none()) {
        return Err(PyTypeError::new_err(format!(
            "xpath() takes exactly 1 positional argument ({} given)",
            args.len()
        )));
    }
    if !args.is_empty() && path_keyword.is_some() {
        return Err(PyTypeError::new_err(
            "xpath() got multiple values for keyword argument '_path'",
        ));
    }
    let path = if args.is_empty() {
        path_keyword.expect("checked above")
    } else {
        args.get_item(0)?
    };
    let ns = kwargs
        .map(|k| k.get_item("namespaces"))
        .transpose()?
        .flatten()
        .filter(|n| !n.is_none())
        .map(|n| xpath_pairs(&n))
        .transpose()?;
    let smart = kwargs
        .map(|k| k.get_item("smart_strings"))
        .transpose()?
        .flatten()
        .map(|v| v.is_truthy())
        .transpose()?
        .unwrap_or(true);
    Ok((utf8(&path)?, ns, smart))
}

/// `expr` from `el`, with the caller's namespaces, else upstream's own when `pptx_ns`.
fn evaluate_xpath<'py>(
    el: &Element,
    py: Python<'py>,
    expr: String,
    ns: Option<UserNs>,
    pptx_ns: bool,
    smart: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let replay_expr = expr.clone();
    let replay_ns = ns.clone();
    let (loc, result) = el
        .read_at(py, move |doc, n| {
            let value = match &ns {
                Some(pairs) => {
                    let refs: Vec<(Option<&str>, Option<&str>)> = pairs
                        .iter()
                        .map(|(p, u)| (p.as_deref(), u.as_deref()))
                        .collect();
                    doc.xpath_ns(n, &expr, &refs)?
                }
                None if pptx_ns => doc.xpath_ns(n, &expr, &nsmap_pairs())?,
                None => doc.xpath_ns(n, &expr, &[])?,
            };
            Ok(walk_value(value, smart))
        })
        .map_err(|error| {
            xpath_error_with_log(el, py, error, &replay_expr, replay_ns.as_ref(), pptx_ns)
        })?;
    to_py(py, &loc, result)
}

/// Replay a failed operation when lxml is available, to obtain its isolated diagnostic log.
fn xpath_error_with_log(
    el: &Element,
    py: Python<'_>,
    error: PyErr,
    expr: &str,
    ns: Option<&UserNs>,
    pptx_ns: bool,
) -> PyErr {
    let replay = || -> PyResult<Option<PyErr>> {
        let etree = py.import("lxml.etree")?;
        if !error.is_instance(py, &etree.getattr("XPathEvalError")?) {
            return Ok(None);
        }
        let (xml, indices) = el.read(py, |doc, node| {
            let mut current = node;
            let mut indices = Vec::new();
            while let Some(parent) = doc.parent(current)? {
                indices.push(doc.index_of(parent, current)?.expect("child of parent"));
                current = parent;
            }
            let mut xml = Vec::new();
            doc.serialize_node(current, &mut xml)?;
            indices.reverse();
            Ok((xml, indices))
        })?;
        let mut root = etree.call_method1("XML", (PyBytes::new(py, &xml),))?;
        for index in indices {
            root = root.get_item(index)?;
        }
        let kwargs = PyDict::new(py);
        let namespaces = PyDict::new(py);
        if let Some(pairs) = ns {
            for (prefix, uri) in pairs {
                if let (Some(prefix), Some(uri)) = (prefix, uri) {
                    namespaces.set_item(prefix, uri)?;
                }
            }
        } else if pptx_ns {
            for (prefix, uri) in nsmap_pairs() {
                if let (Some(prefix), Some(uri)) = (prefix, uri) {
                    namespaces.set_item(prefix, uri)?;
                }
            }
        }
        kwargs.set_item("namespaces", namespaces)?;
        Ok(root.call_method("xpath", (expr,), Some(&kwargs)).err())
    };
    match replay() {
        Ok(Some(actual)) if actual.to_string() == error.to_string() => actual,
        _ => error,
    }
}

/// lxml `_ElementTree.xpath`: `el`'s own `xpath` of lxml, without upstream's namespaces.
pub(crate) fn tree_xpath<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let (expr, ns, smart) = lxml_xpath_args(py, args, kwargs)?;
    evaluate_xpath(el.get(), py, expr, ns, false, smart)
}

// ----------------------------------------------------------------------------- tag matching

#[derive(Clone, Debug, kit::NoRefs)]
pub(crate) enum TagSpec {
    AnyElement,
    Kind(NodeKind),
    Name { ns: NsSpec, local: Option<String> },
}

#[derive(Clone, Debug, kit::NoRefs)]
pub(crate) enum NsSpec {
    None,
    Any,
    Uri(String),
}

/// `_getNsTag`'s verdict on one tag string, with its `ValueError`s.
fn tag_spec(py: Python<'_>, s: &str) -> PyResult<TagSpec> {
    Ok(
        match elementpath::tag_matcher(s).map_err(|e| to_py_err(py, e))? {
            TagMatch::AnyElement => TagSpec::AnyElement,
            TagMatch::Name { ns, local } => TagSpec::Name {
                ns: match ns {
                    None => NsSpec::Any,
                    Some(u) if u.is_empty() => NsSpec::None,
                    Some(u) => NsSpec::Uri(u),
                },
                local,
            },
        },
    )
}

/// The deepest nesting of lists in a tag filter that is followed. lxml recurses on the C stack
/// and crashes between 80,000 and 100,000 levels; a list holding itself never ends.
const MAX_FILTER_NESTING: usize = 100_000;

/// The tag objects that are not strings: the `Comment`, `ProcessingInstruction` and `Entity`
/// factories of this package and of `lxml.etree` (when it is loaded), lxml's `Element` factory,
/// which selects elements, and lxml's `QName`, which names a tag.
struct TagObjects<'py> {
    factories: Vec<(Bound<'py, PyAny>, NodeKind)>,
    qname: Option<Bound<'py, PyAny>>,
}

impl<'py> TagObjects<'py> {
    fn load(py: Python<'py>) -> PyResult<TagObjects<'py>> {
        let kinds = [
            ("Comment", NodeKind::Comment),
            ("ProcessingInstruction", NodeKind::Pi),
            ("Entity", NodeKind::Entity),
        ];
        let mut factories = Vec::new();
        let native = py.import("rusty_pptx._native")?;
        for (name, kind) in kinds {
            factories.push((native.getattr(name)?, kind));
        }
        let mut qname = None;
        if let Ok(etree) = py.import("sys")?.getattr("modules")?.get_item("lxml.etree") {
            for (name, kind) in kinds {
                factories.push((etree.getattr(name)?, kind));
            }
            factories.push((etree.getattr("Element")?, NodeKind::Element));
            qname = Some(etree.getattr("QName")?);
        }
        Ok(TagObjects { factories, qname })
    }

    /// What `item` selects, when it is one of these objects.
    fn spec(&self, py: Python<'_>, item: &Bound<'py, PyAny>) -> PyResult<Option<TagSpec>> {
        if let Some((_, kind)) = self.factories.iter().find(|(f, _)| item.is(f)) {
            return Ok(Some(TagSpec::Kind(*kind)));
        }
        match &self.qname {
            Some(q) if item.is_instance(q)? => {
                let text: String = item.getattr("text")?.extract()?;
                tag_spec(py, &text).map(Some)
            }
            _ => Ok(None),
        }
    }
}

/// lxml's `_MultiTagMatcher._storeTags`: a tag string or ASCII bytes, one of the objects above,
/// or any iterable of those, followed with a stack of iterators.
fn store_tags(t: &Bound<'_, PyAny>, out: &mut Vec<TagSpec>) -> PyResult<()> {
    let py = t.py();
    let mut objects = None;
    let mut open: Vec<Bound<'_, pyo3::types::PyIterator>> = Vec::new();
    let mut next = Some(t.clone());
    loop {
        let item = match next.take() {
            Some(item) => item,
            None => {
                let Some(top) = open.last_mut() else {
                    return Ok(());
                };
                py.check_signals()?;
                match top.next() {
                    Some(item) => item?,
                    None => {
                        open.pop();
                        continue;
                    }
                }
            }
        };
        if let Ok(s) = item.cast::<PyString>() {
            out.push(tag_spec(py, &s.to_cow()?)?);
        } else if item.is_instance_of::<PyBytes>() {
            let tag = utf8(&item)?;
            // `_storeTags` tests only the Unicode `"*"` for "every element"; `b"*"` is a wildcard
            // local name in no namespace.
            let tag = if tag == "*" { "{}*".to_owned() } else { tag };
            out.push(tag_spec(py, &tag)?);
        } else {
            if objects.is_none() {
                objects = Some(TagObjects::load(py)?);
            }
            if let Some(spec) = objects.as_ref().map_or(Ok(None), |o| o.spec(py, &item))? {
                out.push(spec);
            } else {
                if open.len() >= MAX_FILTER_NESTING {
                    return Err(crate::kit::recursion::recursion_error());
                }
                let items = item.try_iter().map_err(|_| {
                    PyTypeError::new_err(format!("'{}' object is not iterable", type_name(&item)))
                })?;
                open.push(items);
            }
        }
    }
}

/// `None` stands for "every node"; otherwise the list of accepted tags. As lxml's
/// `iter(tag=None, *tags)`: only `tag` may be `None`, a `None` among `tags` is not iterable.
pub(crate) fn tag_specs(
    tag: &Bound<'_, PyAny>,
    more: &Bound<'_, PyTuple>,
) -> PyResult<Option<Vec<TagSpec>>> {
    if tag.is_none() && more.is_empty() {
        return Ok(None);
    }
    let mut out = Vec::new();
    // lxml appends a non-None `tag` to `tags`, so `tags` are checked first.
    for t in more.iter().chain((!tag.is_none()).then(|| tag.clone())) {
        store_tags(&t, &mut out)?;
    }
    Ok(Some(out))
}

pub(crate) fn tag_matches(doc: &Document, n: NodeId, specs: &Option<Vec<TagSpec>>) -> Result<bool> {
    let Some(specs) = specs else {
        return Ok(true);
    };
    let kind = doc.kind(n)?;
    if kind != NodeKind::Element {
        return Ok(specs
            .iter()
            .any(|s| matches!(s, TagSpec::Kind(k) if *k == kind)));
    }
    let q = doc.name(n)?;
    Ok(specs.iter().any(|s| match s {
        TagSpec::Kind(k) => *k == NodeKind::Element,
        TagSpec::AnyElement => true,
        TagSpec::Name { ns, local } => {
            let ns_ok = match (ns, q.ns()) {
                (NsSpec::Any, _) => true,
                (NsSpec::None, None) => true,
                (NsSpec::Uri(u), Some(have)) => have.uri() == u,
                _ => false,
            };
            ns_ok && local.as_deref().is_none_or(|l| q.local().as_str() == l)
        }
    }))
}

// ----------------------------------------------------------------------------- xpath and paths

fn nsmap_pairs() -> Vec<(Option<&'static str>, Option<&'static str>)> {
    NSMAP.iter().map(|(p, u)| (Some(*p), Some(*u))).collect()
}

fn dict_pairs(ns: &Bound<'_, PyAny>) -> PyResult<UserNs> {
    let dict = ns.cast::<PyDict>().map_err(|_| {
        PyTypeError::new_err(format!("'{}' object is not a mapping", type_name(ns)))
    })?;
    let mut out = Vec::new();
    for (k, v) in dict.iter() {
        let key = if k.is_none() { None } else { Some(utf8(&k)?) };
        let val = if v.is_none() { None } else { Some(utf8(&v)?) };
        out.push((key, val));
    }
    Ok(out)
}

/// lxml checks `len(nsmap)` before asking a nonempty namespace mapping for its items, then takes
/// each entry in turn: both parts must be text (the value cannot be `None`) and the entry must be
/// a valid declaration before the next entry is read.
fn oxml_nsmap_pairs(ns: &Bound<'_, PyAny>) -> PyResult<UserNs> {
    let py = ns.py();
    if ns.len()? == 0 {
        return Ok(Vec::new());
    }
    let mut out = Vec::new();
    let mut take = |key: Bound<'_, PyAny>, value: Bound<'_, PyAny>| -> PyResult<()> {
        let value = xml_bytes_or_text(&value)?;
        rusty_pptx_core::xml::check_ns_uri(&value).map_err(|e| to_py_err(py, e))?;
        let key = if key.is_none() {
            None
        } else {
            Some(xml_bytes_or_text(&key)?)
        };
        rusty_pptx_core::xml::check_ns_prefix(key.as_deref()).map_err(|e| to_py_err(py, e))?;
        out.push((key, Some(value)));
        Ok(())
    };
    if ns.is_exact_instance_of::<PyDict>() {
        let dict = ns.cast::<PyDict>()?;
        for (key, value) in dict.iter() {
            take(key, value)?;
        }
    } else {
        for item in crate::kit::iter::interruptible(&ns.call_method0("items")?)? {
            let (key, value) = lxml_unpack2(&item?)?;
            take(key, value)?;
        }
    }
    Ok(out)
}

enum Walked {
    Node(NodeId),
    Plain(String),
    Namespace {
        prefix: Option<String>,
        uri: String,
    },
    Smart {
        value: String,
        origin: Option<NodeId>,
        is_attr: bool,
        is_tail: bool,
        attr_name: Option<QName>,
    },
    Num(f64),
    Bool(bool),
    List(Vec<Walked>),
}

impl Answer for Walked {
    #[inline]
    fn has_nodes(&self) -> bool {
        match self {
            Walked::Node(_) => true,
            Walked::List(items) => !items.is_empty(),
            Walked::Smart { origin, .. } => origin.is_some(),
            Walked::Plain(_) | Walked::Namespace { .. } | Walked::Num(_) | Walked::Bool(_) => false,
        }
    }

    fn named<'a>(&'a self, each: &mut dyn FnMut(Named<'a>)) {
        match self {
            Walked::Node(n) => n.named(each),
            Walked::Smart {
                origin: Some(n), ..
            } => n.named(each),
            // `xpath` answers one flat list.
            Walked::List(items) => items.iter().for_each(|item| match item {
                Walked::Node(n)
                | Walked::Smart {
                    origin: Some(n), ..
                } => {
                    each(Named::Node(*n));
                }
                _ => {}
            }),
            Walked::Smart { origin: None, .. }
            | Walked::Plain(_)
            | Walked::Namespace { .. }
            | Walked::Num(_)
            | Walked::Bool(_) => {}
        }
    }
}

fn walk_value(v: XValue, smart: bool) -> Walked {
    match v {
        XValue::Bool(b) => Walked::Bool(b),
        XValue::Num(n) => Walked::Num(n),
        XValue::Str(value) if !smart => Walked::Plain(value),
        XValue::Str(value) => Walked::Smart {
            value,
            origin: None,
            is_attr: false,
            is_tail: false,
            attr_name: None,
        },
        XValue::Items(items) => Walked::List(
            items
                .into_iter()
                .map(|i| match i {
                    XItem::Node(n) => Walked::Node(n),
                    XItem::Namespace { prefix, uri } => Walked::Namespace { prefix, uri },
                    XItem::Str { value, .. } if !smart => Walked::Plain(value),
                    XItem::Str {
                        value,
                        origin,
                        is_attr,
                        is_tail,
                        attr_name,
                    } => Walked::Smart {
                        value,
                        origin,
                        is_attr,
                        is_tail,
                        attr_name,
                    },
                })
                .collect(),
        ),
    }
}

#[kit::pyclass(name = "_SmartParentDescriptor", module = "rusty_pptx._native", frozen)]
struct SmartParentDescriptor;

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl SmartParentDescriptor {
    #[new]
    fn new() -> Self {
        Self
    }

    fn __call__(&self, instance: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        Ok(smart_field(instance, 0)?.unbind())
    }

    fn __get__(
        slf: &Bound<'_, Self>,
        instance: Option<&Bound<'_, PyAny>>,
        _owner: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let Some(instance) = instance.filter(|i| !i.is_none()) else {
            return Ok(slf.clone().into_any().unbind());
        };
        let fun = py
            .import("rusty_pptx._native")?
            .getattr("_smart_getparent")?;
        Ok(py
            .import("types")?
            .getattr("MethodType")?
            .call1((fun, instance))?
            .unbind())
    }
}

/// A native function bound to the smart string it is read from, as a method is:
/// `__getattr__`, `__setattr__` and `__delattr__` of the result class.
#[kit::pyclass(name = "_SmartMethodDescriptor", module = "rusty_pptx._native", frozen)]
struct SmartMethodDescriptor {
    #[gc(skip)]
    which: u8,
}

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl SmartMethodDescriptor {
    #[new]
    fn new(which: &str) -> PyResult<Self> {
        match which {
            "getattr" => Ok(Self { which: 0 }),
            "setattr" => Ok(Self { which: 1 }),
            "delattr" => Ok(Self { which: 2 }),
            "reduce_ex" => Ok(Self { which: 3 }),
            _ => Err(PyValueError::new_err("unknown smart-string method")),
        }
    }

    fn __get__(
        slf: &Bound<'_, Self>,
        instance: Option<&Bound<'_, PyAny>>,
        _owner: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let Some(instance) = instance.filter(|i| !i.is_none()) else {
            return Ok(slf.clone().into_any().unbind());
        };
        let native = py.import("rusty_pptx._native")?;
        let fun = native.getattr(match slf.get().which {
            0 => "_smart_getattr",
            1 => "_smart_setattr",
            2 => "_smart_delattr",
            _ => "_smart_reduce",
        })?;
        Ok(py
            .import("types")?
            .getattr("MethodType")?
            .call1((fun, instance))?
            .unbind())
    }
}

/// The hidden slot of a smart string: `(parent, attrname, is_attribute, is_text, is_tail)`.
/// lxml keeps these in C fields no Python code can name, so the class's slot descriptor is taken
/// off the class once the class exists and is read here.
static SMART_SLOT: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_seal(cls: &Bound<'_, PyType>) -> PyResult<()> {
    let py = cls.py();
    let slot = cls.getattr("__dict__")?.get_item("_state")?;
    let _ = SMART_SLOT.set(py, slot.unbind());
    cls.as_any().delattr("_state")?;
    cls.as_any().delattr("__slots__")
}

fn smart_state<'py>(instance: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyTuple>>> {
    let py = instance.py();
    let Some(slot) = SMART_SLOT.get(py) else {
        return Ok(None);
    };
    match slot.bind(py).call_method1("__get__", (instance,)) {
        Ok(state) => Ok(Some(state.cast_into::<PyTuple>()?)),
        Err(e) if e.is_instance_of::<PyAttributeError>(py) => Ok(None),
        Err(e) => Err(e),
    }
}

fn smart_field<'py>(instance: &Bound<'py, PyAny>, index: usize) -> PyResult<Bound<'py, PyAny>> {
    match smart_state(instance)? {
        Some(state) => state.get_item(index),
        None if index == 0 || index == 1 => Ok(instance.py().None().into_bound(instance.py())),
        None => Ok(PyBool::new(instance.py(), false).to_owned().into_any()),
    }
}

fn smart_set_state<'py>(
    instance: &Bound<'py, PyAny>,
    fields: [Bound<'py, PyAny>; 5],
) -> PyResult<()> {
    let py = instance.py();
    let slot = SMART_SLOT
        .get(py)
        .ok_or_else(|| PyRuntimeError::new_err("smart strings are not sealed"))?;
    slot.bind(py)
        .call_method1("__set__", (instance, PyTuple::new(py, fields)?))
        .map(drop)
}

fn detached_state(py: Python<'_>) -> [Bound<'_, PyAny>; 5] {
    let none = || py.None().into_bound(py);
    let no = || PyBool::new(py, false).to_owned().into_any();
    [none(), none(), no(), no(), no()]
}

/// `_ElementUnicodeResult.__new__`: `str.__new__`, with the text detached (no parent, no flags)
/// until the walk that found it sets its origin.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(signature = (cls, *args, **kwargs))]
fn _smart_new<'py>(
    cls: &Bound<'py, PyType>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let mut all = vec![cls.as_any().clone()];
    all.extend(args.iter());
    let made = py
        .get_type::<PyString>()
        .call_method("__new__", PyTuple::new(py, all)?, kwargs)?;
    smart_set_state(&made, detached_state(py))?;
    Ok(made)
}

/// What a copy or a pickle of a smart string rebuilds: a detached one of the same text. The
/// class names lxml's module, which a pickle cannot import without lxml, so it is rebuilt here.
#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_restore<'py>(text: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    smart_class(text.py())?.call1((text,))
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_reduce(instance: &Bound<'_, PyAny>, protocol: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = instance.py();
    protocol.extract::<i32>()?;
    let text = py.get_type::<PyString>().call1((instance,))?;
    let restore = py.import("rusty_pptx._native")?.getattr("_smart_restore")?;
    Ok((restore, (text,)).into_pyobject(py)?.into_any().unbind())
}

fn smart_class(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    static CLASS: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
    Ok(CLASS
        .get_or_try_init(py, || {
            py.import("rusty_pptx.oxml.xmlchemy")?
                .getattr("_ElementUnicodeResult")
                .map(Bound::unbind)
        })?
        .bind(py)
        .clone())
}

const SMART_NAME: &str = "lxml.etree._ElementUnicodeResult";

/// A new object of a class named as lxml's smart strings are, which has no `__dict__`: what the
/// interpreter words an attribute error against. The class is made once; each call gets an
/// object of its own, so what is assigned to the object (`__class__`) reaches nothing else.
fn smart_twin(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    static TWIN: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
    let class = TWIN
        .get_or_try_init(py, || -> PyResult<Py<PyAny>> {
            let bases = PyTuple::new(py, [py.get_type::<PyString>()])?;
            let namespace = PyDict::new(py);
            namespace.set_item("__slots__", PyTuple::empty(py))?;
            namespace.set_item("getparent", py.None())?;
            let class = py
                .get_type::<PyType>()
                .call1((SMART_NAME, bases, namespace))?;
            class.delattr("__slots__")?;
            Ok(class.unbind())
        })?
        .bind(py);
    py.get_type::<PyString>().call_method1("__new__", (class,))
}

/// The error `setattr` or `delattr` of `name` gives on lxml's smart string, worded by the
/// interpreter: a read-only attribute as a getset's, anything else as an object of a class of
/// that name without a `__dict__`.
fn smart_refusal(
    py: Python<'_>,
    name: &Bound<'_, PyAny>,
    value: Option<&Bound<'_, PyAny>>,
) -> PyResult<()> {
    if let Ok(text) = name.extract::<String>()
        && matches!(
            text.as_str(),
            "attrname" | "is_text" | "is_tail" | "is_attribute"
        )
    {
        let message = match 1_i32.into_pyobject(py)?.setattr("real", 1) {
            Err(e) => e
                .value(py)
                .to_string()
                .replace("'real'", &format!("'{text}'"))
                .replace("'int'", &format!("'{SMART_NAME}'")),
            Ok(()) => format!("attribute '{text}' of '{SMART_NAME}' objects is not writable"),
        };
        return Err(PyAttributeError::new_err(message));
    }
    let twin = smart_twin(py)?;
    let builtins = py.import("builtins")?;
    match value {
        Some(value) => {
            builtins.getattr("setattr")?.call1((&twin, name, value))?;
            // the twin took a class lxml's smart string would refuse
            let class = value.get_type().name()?.to_cow()?.into_owned();
            Err(PyTypeError::new_err(format!(
                "__class__ assignment: '{class}' object layout differs from '{SMART_NAME}'"
            )))
        }
        None => builtins.getattr("delattr")?.call1((twin, name)).map(drop),
    }
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_getattr(instance: &Bound<'_, PyAny>, name: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let py = instance.py();
    Ok(py
        .import("builtins")?
        .getattr("getattr")?
        .call1((smart_twin(py)?, name))?
        .unbind())
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_setattr(
    instance: &Bound<'_, PyAny>,
    name: &Bound<'_, PyAny>,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    smart_refusal(instance.py(), name, Some(value))
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_delattr(instance: &Bound<'_, PyAny>, name: &Bound<'_, PyAny>) -> PyResult<()> {
    smart_refusal(instance.py(), name, None)
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_getparent(instance: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Ok(smart_field(instance, 0)?.unbind())
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_attrname(instance: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Ok(smart_field(instance, 1)?.unbind())
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_is_attribute(instance: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Ok(smart_field(instance, 2)?.unbind())
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_is_text(instance: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Ok(smart_field(instance, 3)?.unbind())
}

#[guard_macros::guarded]
#[kit::pyfunction]
fn _smart_is_tail(instance: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    Ok(smart_field(instance, 4)?.unbind())
}

fn to_py<'py>(py: Python<'py>, loc: &Loc, w: Walked) -> PyResult<Bound<'py, PyAny>> {
    Ok(match w {
        Walked::Node(n) => wrap(py, loc, n)?,
        Walked::Plain(s) => PyString::new(py, &s).into_any(),
        Walked::Namespace { prefix, uri } => (prefix, uri).into_pyobject(py)?.into_any(),
        Walked::Smart {
            value,
            origin,
            is_attr,
            is_tail,
            attr_name,
        } => {
            let result = smart_class(py)?.call1((value,))?;
            let parent = match origin {
                Some(n) => wrap(py, loc, n)?.unbind(),
                None => py.None(),
            };
            let flag = |on: bool| PyBool::new(py, on).to_owned().into_any();
            smart_set_state(
                &result,
                [
                    parent.into_bound(py),
                    attr_name.map(|a| a.clark()).into_pyobject(py)?.into_any(),
                    flag(is_attr),
                    flag(origin.is_some() && !is_attr && !is_tail),
                    flag(is_tail),
                ],
            )?;
            result
        }
        Walked::Num(n) => PyFloat::new(py, n).into_any(),
        Walked::Bool(b) => PyBool::new(py, b).to_owned().into_any(),
        Walked::List(items) => {
            let list = PyList::empty(py);
            for i in items {
                list.append(to_py(py, loc, i)?)?;
            }
            list.into_any()
        }
    })
}

fn path_str(obj: &Bound<'_, PyAny>) -> PyResult<String> {
    if let Ok(s) = obj.cast::<PyString>() {
        return Ok(s.to_cow()?.into_owned());
    }
    if obj.cast::<PyBytes>().is_ok() {
        return Err(PyTypeError::new_err(
            "cannot use a string pattern on a bytes-like object",
        ));
    }
    let py = obj.py();
    if let Ok(etree) = py.import("sys")?.getattr("modules")?.get_item("lxml.etree")
        && let Ok(qname) = etree.getattr("QName")
        && obj.is_instance(&qname)?
    {
        return obj.getattr("text")?.extract();
    }
    // lxml's ElementPath caches on `(path, namespaces)`, then slices the path, then hands it to
    // a regular expression: each step raises its own error for what it cannot take.
    obj.hash()?;
    obj.get_item(PySlice::new(py, -1, isize::MAX, 1))
        .map_err(|error| {
            if error.is_instance_of::<PyTypeError>(py)
                && error.value(py).to_string().contains("not subscriptable")
            {
                PyTypeError::new_err(format!("'{}' object is unsliceable", type_name(obj)))
            } else {
                error
            }
        })?;
    Err(PyTypeError::new_err(format!(
        "expected string or bytes-like object, got '{}'",
        type_name(obj)
    )))
}

/// `{prefix: uri}` as the element path code takes it, `None` URIs as lxml's code sees them.
fn path_namespaces(ns: Option<&Bound<'_, PyAny>>) -> PyResult<Option<PathNs>> {
    let Some(ns) = ns.filter(|n| !n.is_none()) else {
        return Ok(None);
    };
    if !ns.is_truthy()? {
        return Ok(None);
    }
    // lxml reads a default namespace of `None` as no default namespace, and a prefix bound to
    // `None` as the text "None". The selector cache keys the two apart from the strings they
    // resemble, so a marker entry (a prefix no path can use) records which values were `None`.
    let mut out = Vec::new();
    let mut nones = Vec::new();
    for (index, (prefix, uri)) in path_pairs(ns)?.into_iter().enumerate() {
        match (prefix, uri) {
            (None, None) => nones.push(index.to_string()),
            (prefix, None) => {
                nones.push(index.to_string());
                out.push((prefix, "None".to_owned()));
            }
            (prefix, Some(uri)) => out.push((prefix, uri)),
        }
    }
    if !nones.is_empty() {
        out.push((Some("\0none".to_owned()), nones.join(",")));
    }
    Ok(Some(out))
}

// ----------------------------------------------------------------------------- the wrapper

#[cfg(feature = "test-hooks")]
pub(crate) mod stats {
    /// Element wrappers made since the process started.
    pub static WRAPPERS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
}

impl Element {
    pub(crate) fn new(loc: Loc, pin: PinGuard) -> Element {
        #[cfg(feature = "test-hooks")]
        stats::WRAPPERS.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        Element {
            loc: Mutex::new(loc),
            pin,
            registered: registry::Registered::default(),
            tag_cache: kit::gc::LeafStr::empty(),
        }
    }

    /// An element of a scratch document that no constructor has run for yet: what `_Element()`
    /// makes, and the base of `BaseOxmlElement()` before its `__init__`.
    fn blank(py: Python<'_>) -> PyResult<Element> {
        let doc = Document::parse(BODY_PLACEHOLDER).map_err(|e| to_py_err(py, e))?;
        let pin = doc.pin(doc.root()).map_err(|e| to_py_err(py, e))?;
        let (handle, part) = scratch(doc);
        let element = Element::new(Loc::new(handle, part), pin);
        element.registered.set_initialized(false);
        Ok(element)
    }

    /// Replaces the cached `tag` string (the old one is released); a constructor that renames
    /// the element clears it.
    /// What `tag` answers without entering the package: the object an earlier read or an
    /// assignment left, or the string of the registered tag the pin names.
    fn tag_at_hand(slf: &Bound<'_, Self>) -> Option<Py<PyAny>> {
        let me = slf.get();
        if !me.registered.initialized() {
            return None;
        }
        let py = slf.py();
        let cached = me.tag_cache.get();
        if !cached.is_null() {
            // SAFETY: the cache owns a reference, released only with the GIL held (in
            // `set_tag_cache` and `Drop`); this call holds the GIL, so the object is alive for
            // the new reference.
            return Some(unsafe { Bound::<PyAny>::from_borrowed_ptr(py, cached) }.unbind());
        }
        registered_tag(py, me.pin.pinned_tag()?)
    }

    fn set_tag_cache(&self, py: Python<'_>, text: Option<&Py<PyAny>>) {
        let new = text.map_or(std::ptr::null_mut(), |text| text.clone_ref(py).into_ptr());
        let old = self.tag_cache.replace(new);
        if !old.is_null() {
            // SAFETY: the cache owned this reference and the GIL is held.
            drop(unsafe { Bound::<PyAny>::from_owned_ptr(py, old) });
        }
    }

    fn require_initialized(&self) -> PyResult<()> {
        if self.registered.initialized() {
            Ok(())
        } else {
            Err(pyo3::exceptions::PyAssertionError::new_err(
                "invalid Element proxy",
            ))
        }
    }

    fn require_bound(slf: &Bound<'_, Self>) -> PyResult<()> {
        if slf.get().registered.initialized() {
            Ok(())
        } else {
            Err(pyo3::exceptions::PyAssertionError::new_err(format!(
                "invalid Element proxy at {}",
                slf.as_ptr() as usize
            )))
        }
    }

    /// The node and where it is, read as one: the place the node was moved to once another
    /// thread moved it, whether or not its wrappers say so yet. The call holds the package from
    /// here on ([`crate::reclaim`]).
    fn here(&self) -> (Loc, NodeId) {
        let (node, moved) = kit::pins::kept(&self.pin);
        let moved = moved
            .filter(|_| self.registered.key() != Some(node))
            .and_then(|k| k.downcast::<Loc>().ok());
        let loc = match moved {
            Some(moved) => (*moved).clone(),
            None => self.loc.lock().clone(),
        };
        crate::reclaim::holds(loc.handle.key());
        (loc, node)
    }

    /// The bytes `serialize_part_xml` gives for this element as a part's XML.
    pub(crate) fn part_bytes(&self, py: Python<'_>) -> PyResult<Vec<u8>> {
        self.read(py, |doc, n| {
            if doc.root() == n {
                return Ok(doc.to_bytes());
            }
            let mut out = rusty_pptx_core::opc::oxml::XML_DECL.to_vec();
            doc.serialize_node(n, &mut out)?;
            Ok(out)
        })
    }

    pub(crate) fn set_loc(&self, loc: Loc) {
        drop(put(&self.loc, loc));
    }

    pub(crate) fn loc(&self) -> Loc {
        self.loc.lock().clone()
    }

    pub(crate) fn pin(&self) -> &PinGuard {
        &self.pin
    }

    pub(crate) fn read<R: Answer + Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
    ) -> PyResult<R> {
        read_doc_value(py, Lock::Converting, Target::Element(self), f)
    }

    /// [`Element::read`] for a read that converts no text to an integer.
    pub(crate) fn read_plain<R: Answer + Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
    ) -> PyResult<R> {
        read_doc_value(py, Lock::Plain, Target::Element(self), f)
    }

    /// [`Element::read`] with the place it ran at, for a caller that keeps a pin it answers.
    pub(crate) fn read_at<R: Answer + Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
    ) -> PyResult<(Loc, R)> {
        read_doc(py, Lock::Converting, Target::Element(self), f)
    }

    /// [`Element::read_at`] for a read that converts no text to an integer.
    pub(crate) fn read_plain_at<R: Answer + Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
    ) -> PyResult<(Loc, R)> {
        read_doc(py, Lock::Plain, Target::Element(self), f)
    }

    /// Reads an optional node in one lock entry and wraps it directly from its pin without
    /// touching `answer::KEPT`.
    pub(crate) fn read_wrap_opt<'py>(
        &self,
        py: Python<'py>,
        f: impl FnOnce(&Document, NodeId) -> Result<Option<NodeId>> + Send,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        let (loc, found) = self.read_at(py, move |doc, n| {
            f(doc, n)?.map(|hit| doc.pin_reuse(hit)).transpose()
        })?;
        found
            .map(|(pin, reused)| wrap_from_pin(py, loc, pin, reused))
            .transpose()
    }

    /// [`Element::read_wrap_opt`] for a read that converts no text to an integer.
    pub(crate) fn read_plain_wrap_opt<'py>(
        &self,
        py: Python<'py>,
        f: impl FnOnce(&Document, NodeId) -> Result<Option<NodeId>> + Send,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        let (loc, found) = self.read_plain_at(py, move |doc, n| {
            f(doc, n)?.map(|hit| doc.pin_reuse(hit)).transpose()
        })?;
        found
            .map(|(pin, reused)| wrap_from_pin(py, loc, pin, reused))
            .transpose()
    }

    /// The node, for a test hook that reads it outside an entry.
    #[cfg(feature = "test-hooks")]
    pub(crate) fn node_id(&self) -> NodeId {
        self.here().1
    }

    /// `same` on the document `self` and `other` are both in, in one entry; `None` when they are
    /// in two.
    pub(crate) fn write_with<R: Send>(
        &self,
        py: Python<'_>,
        other: &Element,
        same: impl FnOnce(&mut Document, NodeId, NodeId) -> Result<R> + Send,
    ) -> PyResult<Option<R>> {
        with_pair(py, self, other, move |docs, a, b, _| match docs {
            Docs::One(doc) => same(doc, a, b).map(Some),
            Docs::Two { .. } => Ok(None),
        })
        .map(|(_, done)| done)
    }

    pub(crate) fn write<R: Answer + Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&mut Document, NodeId) -> Result<R> + Send,
    ) -> PyResult<R> {
        write_doc_value(py, Target::Element(self), f)
    }

    /// [`Element::write`] with the place it ran at.
    pub(crate) fn write_at<R: Answer + Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&mut Document, NodeId) -> Result<R> + Send,
    ) -> PyResult<(Loc, R)> {
        write_doc(py, Target::Element(self), f)
    }

    /// A write that changes the package around the element's part too.
    pub(crate) fn write_package<R: Answer + Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&mut Package, PartId, NodeId) -> Result<R> + Send,
    ) -> PyResult<R> {
        write_node(py, &self.pin, &|| self.here(), f)
    }
}

// ----------------------------------------------------------------------------- the node's entry

#[derive(Clone, Copy)]
pub(crate) enum Lock {
    Converting,
    /// A read that converts no text to an integer ([`Handle::read_plain`]).
    Plain,
}

#[derive(Clone, Copy)]
enum Target<'a> {
    Element(&'a Element),
    Pin(&'a Loc, &'a PinGuard),
}

impl<'a> Target<'a> {
    fn require_initialized(self) -> PyResult<()> {
        match self {
            Target::Element(element) => element.require_initialized(),
            Target::Pin(_, _) => Ok(()),
        }
    }

    #[inline]
    fn pin(self) -> &'a PinGuard {
        match self {
            Target::Element(el) => &el.pin,
            Target::Pin(_, pin) => pin,
        }
    }

    #[inline]
    fn here_owned(self) -> (Loc, NodeId) {
        match self {
            Target::Element(el) => el.here(),
            Target::Pin(loc, pin) => held_at(loc, pin),
        }
    }

    /// Runs `f` with the target's current `(&Loc, NodeId)` without cloning `Loc` when `self` is
    /// an unmoved `Target::Pin`.
    #[inline]
    fn with_here<R>(self, f: impl FnOnce(&Loc, NodeId) -> R) -> R {
        match self {
            Target::Element(el) => {
                let (loc, node) = el.here();
                f(&loc, node)
            }
            Target::Pin(loc, pin) => {
                let (node, keep) = kit::pins::kept(pin);
                match keep.and_then(|k| k.downcast::<Loc>().ok()) {
                    Some(moved) => {
                        crate::reclaim::holds(moved.handle.key());
                        f(&moved, node)
                    }
                    None => {
                        crate::reclaim::holds(loc.handle.key());
                        f(loc, node)
                    }
                }
            }
        }
    }
}

/// Non-generic core for value-returning reads (`R::MAY_NAME_NODES == false` and caller does not
/// need `Loc`): one indirect call (`body`), no `Pins`, and no `Loc` clone on unmoved `Target::Pin`.
fn run_read_doc_value(
    py: Python<'_>,
    lock: Lock,
    target: Target<'_>,
    body: &mut (dyn FnMut(&Document, NodeId) -> Result<()> + Send),
) -> PyResult<()> {
    let pin = target.pin();
    let plain = matches!(lock, Lock::Plain);
    let mut attempt = |last: bool| -> PyResult<bool> {
        target.with_here(|loc, node| {
            let mut ran = false;
            loc.handle.read_fast(py, plain, |pkg| {
                let part = loc.locked_part(pkg);
                if !last {
                    if kit::pins::locked(pin) != node {
                        return Ok(());
                    }
                    let Ok(doc) = pkg.xml(part) else {
                        return Ok(());
                    };
                    if doc.doc_tag() != node.doc() {
                        return Ok(());
                    }
                    body(doc, node)?;
                    ran = true;
                    return Ok(());
                }
                let doc = pkg.xml(part)?;
                body(doc, node)?;
                ran = true;
                Ok(())
            })?;
            Ok(ran)
        })
    };
    if !attempt(false)? {
        settled_retry(py, &mut attempt)?;
    }
    crate::rel_gap::fire(py, "answered")
}

/// Non-generic core of [`read_doc`] returning `Loc`, when `body` names no nodes.
fn run_read_doc_at_plain(
    py: Python<'_>,
    lock: Lock,
    target: Target<'_>,
    body: &mut (dyn FnMut(&Document, NodeId) -> Result<()> + Send),
) -> PyResult<Loc> {
    let pin = target.pin();
    let plain = matches!(lock, Lock::Plain);
    let mut loc_out: Option<Loc> = None;
    let mut attempt = |last: bool| -> PyResult<bool> {
        let (loc, node) = target.here_owned();
        let mut ran = false;
        loc.handle.read_fast(py, plain, |pkg| {
            let part = loc.locked_part(pkg);
            if !last {
                if kit::pins::locked(pin) != node {
                    return Ok(());
                }
                let Ok(doc) = pkg.xml(part) else {
                    return Ok(());
                };
                if doc.doc_tag() != node.doc() {
                    return Ok(());
                }
                body(doc, node)?;
                ran = true;
                return Ok(());
            }
            let doc = pkg.xml(part)?;
            body(doc, node)?;
            ran = true;
            Ok(())
        })?;
        if ran {
            loc_out = Some(loc);
        }
        Ok(ran)
    };
    if !attempt(false)? {
        settled_retry(py, &mut attempt)?;
    }
    let loc = loc_out.expect("settled read produced no location");
    crate::rel_gap::fire(py, "answered")?;
    Ok(loc)
}

/// Non-generic core of [`read_doc`] when `body` may return `NodeId`s that must be pinned into
/// `answer::KEPT`.
fn run_read_doc_pinned(
    py: Python<'_>,
    lock: Lock,
    target: Target<'_>,
    body: &mut (dyn FnMut(&Document, NodeId) -> Result<Pins> + Send),
) -> PyResult<Loc> {
    let pin = target.pin();
    let plain = matches!(lock, Lock::Plain);
    let mut loc_out: Option<Loc> = None;
    let mut pins_out = Pins::new();
    let mut attempt = |last: bool| -> PyResult<bool> {
        let (loc, node) = target.here_owned();
        let mut ran = false;
        loc.handle.read_fast(py, plain, |pkg| {
            let part = loc.locked_part(pkg);
            if !last {
                if kit::pins::locked(pin) != node {
                    return Ok(());
                }
                let Ok(doc) = pkg.xml(part) else {
                    return Ok(());
                };
                if doc.doc_tag() != node.doc() {
                    return Ok(());
                }
                pins_out = body(doc, node)?;
                ran = true;
                return Ok(());
            }
            let doc = pkg.xml(part)?;
            pins_out = body(doc, node)?;
            ran = true;
            Ok(())
        })?;
        if ran {
            loc_out = Some(loc);
        }
        Ok(ran)
    };
    if !attempt(false)? {
        settled_retry(py, &mut attempt)?;
    }
    let loc = loc_out.expect("settled read produced no location");
    if !pins_out.is_empty() {
        answer::keep(&loc, pins_out);
    }
    crate::rel_gap::fire(py, "answered")?;
    Ok(loc)
}

/// Retain a core-originated attribute target before releasing the package lock. The Python
/// exception and its wrapper are made later, after the lock has been dropped.
type DeferredAttribute = (String, PinGuard, bool);

fn defer_attribute<T>(
    doc: &Document,
    deferred: &mut Option<DeferredAttribute>,
    outcome: Result<T>,
) -> Result<Option<T>> {
    match outcome {
        Err(Error::NoElementAttribute {
            attr,
            node: Some(node),
        }) => {
            let (pin, reused) = doc.pin_reuse(node)?;
            *deferred = Some((attr, pin, reused));
            Ok(None)
        }
        Err(error) => Err(error),
        Ok(value) => Ok(Some(value)),
    }
}

fn finish_attribute(py: Python<'_>, loc: Loc, deferred: DeferredAttribute) -> PyResult<PyErr> {
    let (attr, pin, reused) = deferred;
    let target = wrap_from_pin(py, loc, pin, reused)?;
    Ok(crate::errors::no_element_attribute(
        py,
        &attr,
        Some(&target),
    ))
}

/// Non-generic core for value-returning writes (`R::MAY_NAME_NODES == false` and caller does not
/// need `Loc`).
fn run_write_doc_value(
    py: Python<'_>,
    target: Target<'_>,
    body: &mut (dyn FnMut(&mut Document, NodeId) -> Result<()> + Send),
) -> PyResult<()> {
    let pin = target.pin();
    let mut deferred = None;
    let mut attempt = |last: bool| -> PyResult<bool> {
        target.with_here(|loc, node| {
            let mut ran = false;
            loc.handle.write_fast(py, |pkg| {
                let part = loc.locked_part(pkg);
                if !last {
                    if kit::pins::locked(pin) != node {
                        return Ok(());
                    }
                    let Ok(doc) = pkg.xml_mut(part) else {
                        return Ok(());
                    };
                    if doc.doc_tag() != node.doc() {
                        return Ok(());
                    }
                    let outcome = body(doc, node);
                    let _ = defer_attribute(doc, &mut deferred, outcome)?;
                    ran = true;
                    return Ok(());
                }
                let doc = pkg.xml_mut(part)?;
                let outcome = body(doc, node);
                let _ = defer_attribute(doc, &mut deferred, outcome)?;
                ran = true;
                Ok(())
            })?;
            if let Some(error) = deferred.take() {
                return Err(finish_attribute(py, loc.clone(), error)?);
            }
            Ok(ran)
        })
    };
    if !attempt(false)? {
        settled_retry(py, &mut attempt)?;
    }
    crate::rel_gap::fire(py, "answered")
}

/// Non-generic core of [`write_doc`] returning `Loc`, when `body` names no nodes.
fn run_write_doc_at_plain(
    py: Python<'_>,
    target: Target<'_>,
    body: &mut (dyn FnMut(&mut Document, NodeId) -> Result<()> + Send),
) -> PyResult<Loc> {
    let pin = target.pin();
    let mut deferred = None;
    let mut loc_out: Option<Loc> = None;
    let mut attempt = |last: bool| -> PyResult<bool> {
        let (loc, node) = target.here_owned();
        let mut ran = false;
        loc.handle.write_fast(py, |pkg| {
            let part = loc.locked_part(pkg);
            if !last {
                if kit::pins::locked(pin) != node {
                    return Ok(());
                }
                let Ok(doc) = pkg.xml_mut(part) else {
                    return Ok(());
                };
                if doc.doc_tag() != node.doc() {
                    return Ok(());
                }
                let outcome = body(doc, node);
                let _ = defer_attribute(doc, &mut deferred, outcome)?;
                ran = true;
                return Ok(());
            }
            let doc = pkg.xml_mut(part)?;
            let outcome = body(doc, node);
            let _ = defer_attribute(doc, &mut deferred, outcome)?;
            ran = true;
            Ok(())
        })?;
        if let Some(error) = deferred.take() {
            return Err(finish_attribute(py, loc.clone(), error)?);
        }
        if ran {
            loc_out = Some(loc);
        }
        Ok(ran)
    };
    if !attempt(false)? {
        settled_retry(py, &mut attempt)?;
    }
    let loc = loc_out.expect("settled write produced no location");
    crate::rel_gap::fire(py, "answered")?;
    Ok(loc)
}

/// Non-generic core of [`write_doc`] when `body` may return `NodeId`s that must be pinned into
/// `answer::KEPT`.
fn run_write_doc_pinned(
    py: Python<'_>,
    target: Target<'_>,
    body: &mut (dyn FnMut(&mut Document, NodeId) -> Result<Pins> + Send),
) -> PyResult<Loc> {
    let pin = target.pin();
    let mut deferred = None;
    let mut loc_out: Option<Loc> = None;
    let mut pins_out = Pins::new();
    let mut attempt = |last: bool| -> PyResult<bool> {
        let (loc, node) = target.here_owned();
        let mut ran = false;
        loc.handle.write_fast(py, |pkg| {
            let part = loc.locked_part(pkg);
            if !last {
                if kit::pins::locked(pin) != node {
                    return Ok(());
                }
                let Ok(doc) = pkg.xml_mut(part) else {
                    return Ok(());
                };
                if doc.doc_tag() != node.doc() {
                    return Ok(());
                }
                let outcome = body(doc, node);
                if let Some(pins) = defer_attribute(doc, &mut deferred, outcome)? {
                    pins_out = pins;
                }
                ran = true;
                return Ok(());
            }
            let doc = pkg.xml_mut(part)?;
            let outcome = body(doc, node);
            if let Some(pins) = defer_attribute(doc, &mut deferred, outcome)? {
                pins_out = pins;
            }
            ran = true;
            Ok(())
        })?;
        if let Some(error) = deferred.take() {
            return Err(finish_attribute(py, loc.clone(), error)?);
        }
        if ran {
            loc_out = Some(loc);
        }
        Ok(ran)
    };
    if !attempt(false)? {
        settled_retry(py, &mut attempt)?;
    }
    let loc = loc_out.expect("settled write produced no location");
    if !pins_out.is_empty() {
        answer::keep(&loc, pins_out);
    }
    crate::rel_gap::fire(py, "answered")?;
    Ok(loc)
}

fn read_doc_value<R: Answer + Send>(
    py: Python<'_>,
    lock: Lock,
    target: Target<'_>,
    f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
) -> PyResult<R> {
    target.require_initialized()?;
    if !R::MAY_NAME_NODES {
        let mut f = Some(f);
        let mut out = None;
        run_read_doc_value(py, lock, target, &mut |doc, node| {
            out = Some(f.take().ok_or_else(spent)?(doc, node)?);
            Ok(())
        })?;
        return Ok(out.expect("settled read produced no answer"));
    }
    read_doc(py, lock, target, f).map(|(_, answer)| answer)
}

/// The one lock entry on a held node, with [`write_doc`]. `target` reads where the node is; `f`
/// runs under that package's lock only while the node is still there, so a move by another thread
/// makes it read again. Every node `f` answers with is pinned in the same entry and kept with the
/// place it ran at ([`crate::answer`]).
fn read_doc<R: Answer + Send>(
    py: Python<'_>,
    lock: Lock,
    target: Target<'_>,
    f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
) -> PyResult<(Loc, R)> {
    target.require_initialized()?;
    let mut f = Some(f);
    let mut out = None;
    let loc = if !R::MAY_NAME_NODES {
        run_read_doc_at_plain(py, lock, target, &mut |doc, node| {
            out = Some(f.take().ok_or_else(spent)?(doc, node)?);
            Ok(())
        })?
    } else {
        run_read_doc_pinned(py, lock, target, &mut |doc, node| {
            let answer = f.take().ok_or_else(spent)?(doc, node)?;
            let pins = if answer.has_nodes() {
                pinned_with(doc, &mut |each| answer.named(each))?
            } else {
                Pins::new()
            };
            out = Some(answer);
            Ok(pins)
        })?
    };
    Ok((loc, out.expect("settled read produced no answer")))
}

fn write_doc_value<R: Answer + Send>(
    py: Python<'_>,
    target: Target<'_>,
    f: impl FnOnce(&mut Document, NodeId) -> Result<R> + Send,
) -> PyResult<R> {
    target.require_initialized()?;
    if !R::MAY_NAME_NODES {
        let mut f = Some(f);
        let mut out = None;
        run_write_doc_value(py, target, &mut |doc, node| {
            out = Some(f.take().ok_or_else(spent)?(doc, node)?);
            Ok(())
        })?;
        return Ok(out.expect("settled write produced no answer"));
    }
    write_doc(py, target, f).map(|(_, answer)| answer)
}

/// [`read_doc`] for a write on the node's document.
fn write_doc<R: Answer + Send>(
    py: Python<'_>,
    target: Target<'_>,
    f: impl FnOnce(&mut Document, NodeId) -> Result<R> + Send,
) -> PyResult<(Loc, R)> {
    target.require_initialized()?;
    let mut f = Some(f);
    let mut out = None;
    let loc = if !R::MAY_NAME_NODES {
        run_write_doc_at_plain(py, target, &mut |doc, node| {
            out = Some(f.take().ok_or_else(spent)?(doc, node)?);
            Ok(())
        })?
    } else {
        run_write_doc_pinned(py, target, &mut |doc, node| {
            let answer = f.take().ok_or_else(spent)?(doc, node)?;
            let pins = if answer.has_nodes() {
                pinned_with(doc, &mut |each| answer.named(each))?
            } else {
                Pins::new()
            };
            out = Some(answer);
            Ok(pins)
        })?
    };
    Ok((loc, out.expect("settled write produced no answer")))
}

/// Package-level write entry on a held node (e.g. `take_scratch_doc`).
fn write_node<R: Answer + Send>(
    py: Python<'_>,
    pin: &PinGuard,
    here: &dyn Fn() -> (Loc, NodeId),
    f: impl FnOnce(&mut Package, PartId, NodeId) -> Result<R> + Send,
) -> PyResult<R> {
    let mut f = Some(f);
    let (loc, answer, pins) = settled(py, |last| {
        let (loc, node) = here();
        let (part, f) = (loc.part(py), &mut f);
        let done = loc.handle.write(py, move |pkg| {
            if !last && !stayed(pkg, part, pin, node) {
                return Ok(None);
            }
            let answer = f.take().ok_or_else(spent)?(pkg, part, node)?;
            let pins = if R::MAY_NAME_NODES && answer.has_nodes() {
                pinned_with(pkg.xml(part)?, &mut |each| answer.named(each))?
            } else {
                Pins::new()
            };
            Ok(Some((answer, pins)))
        })?;
        Ok(done.map(|(answer, pins)| (loc, answer, pins)))
    })?;
    if !pins.is_empty() {
        answer::keep(&loc, pins);
    }
    crate::rel_gap::fire(py, "answered")?;
    Ok(answer)
}

/// [`read_doc`] of the node a holder with a pin and no wrapper reads: `loc` is where the pin
/// was made.
#[allow(dead_code)]
pub(crate) fn read_pin<R: Answer + Send>(
    py: Python<'_>,
    loc: &Loc,
    pin: &PinGuard,
    f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
) -> PyResult<(Loc, R)> {
    read_doc(py, Lock::Converting, Target::Pin(loc, pin), f)
}

/// [`read_pin`] for a read that converts no text to an integer.
pub(crate) fn read_pin_plain<R: Answer + Send>(
    py: Python<'_>,
    loc: &Loc,
    pin: &PinGuard,
    f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
) -> PyResult<(Loc, R)> {
    read_doc(py, Lock::Plain, Target::Pin(loc, pin), f)
}

/// [`read_pin_plain`] when the caller does not need the location back (avoids cloning `Loc`).
pub(crate) fn read_pin_plain_value<R: Answer + Send>(
    py: Python<'_>,
    loc: &Loc,
    pin: &PinGuard,
    f: impl FnOnce(&Document, NodeId) -> Result<R> + Send,
) -> PyResult<R> {
    read_doc_value(py, Lock::Plain, Target::Pin(loc, pin), f)
}

/// Where the node `pin` holds is, for an entry on it.
fn held_at(loc: &Loc, pin: &PinGuard) -> (Loc, NodeId) {
    let (loc, node) = pin_loc(loc, pin);
    crate::reclaim::holds(loc.handle.key());
    (loc, node)
}

/// The place and pin of a node an earlier entry of this call answered with. Its id is old once a
/// move has run, so a later entry reaches the node through the pin.
pub(crate) fn answered(node: NodeId) -> PyResult<(Loc, PinGuard)> {
    answer::kept(node)
        .ok_or_else(|| pyo3::exceptions::PyRuntimeError::new_err("no entry answered this node"))
}

/// A write on a node an earlier entry of this call answered with, wherever it is now.
pub(crate) fn write_answered<R: Answer + Send>(
    py: Python<'_>,
    node: NodeId,
    f: impl FnOnce(&mut Document, NodeId) -> Result<R> + Send,
) -> PyResult<R> {
    let (loc, pin) = answered(node)?;
    write_doc_value(py, Target::Pin(&loc, &pin), f)
}

type Pins = SmallVec<[(NodeId, PinGuard, Option<PinGuard>); 2]>;
type AnswerWalker<'a> = dyn FnMut(&mut dyn FnMut(Named<'_>)) + 'a;

/// A pin of every node `answer` names, all of them in `doc`, beside the id the node has now,
/// while the lock keeps it there.
fn pinned_with(doc: &Document, walk: &mut AnswerWalker<'_>) -> Result<Pins> {
    let (mut nodes, mut pins) = (SmallVec::<[NodeId; 2]>::new(), Pins::new());
    walk(&mut |named| match named {
        Named::Node(n) => nodes.push(n),
        Named::Pinned(pin) => {
            let node = kit::pins::locked(pin);
            pins.push((node, pin.clone(), doc.constructor_parent_alias(node)));
        }
    });
    if !nodes.is_empty() {
        let made = doc.pin_many_reuse(&nodes)?;
        pins.extend(
            nodes
                .into_iter()
                .zip(made)
                .map(|(node, pin)| (node, pin, doc.constructor_parent_alias(node))),
        );
    }
    Ok(pins)
}

/// Publish the wrapper before calling its lxml-style initializer, so reentrant lookups reuse it.
fn interned_element<'py>(
    py: Python<'py>,
    node: NodeId,
    is_new: bool,
    make: impl FnOnce() -> PyResult<Bound<'py, Element>>,
) -> PyResult<Bound<'py, PyAny>> {
    let made = Cell::new(None);
    let make = || {
        let object = make()?;
        made.set(Some(object.as_ptr() as usize));
        Ok(object)
    };
    let object = if is_new {
        registry::interned_new(py, node, make)?
    } else {
        registry::interned(py, node, make)?
    };
    if made.get() == Some(object.as_ptr() as usize) {
        call_registered_initializer(&object)?;
    }
    Ok(object)
}

fn call_registered_initializer(object: &Bound<'_, PyAny>) -> PyResult<()> {
    object.call_method0(pyo3::intern!(object.py(), "_init"))?;
    Ok(())
}

/// The interned wrapper of `node`, built after the package lock is released. A node an entry of
/// this call answered with is found where its pin is now; `loc` serves any other.
pub(crate) fn wrap<'py>(py: Python<'py>, loc: &Loc, node: NodeId) -> PyResult<Bound<'py, PyAny>> {
    if let Some((home, pin, alias)) = answer::kept_with_alias(node) {
        return wrap_from_pin_with_alias(py, home, pin, true, alias);
    }
    if let Some(live) = registry::peek(py, &node) {
        return Ok(live);
    }
    interned_element(py, node, false, || {
        let part = loc.part(py);
        let pin = loc.handle.read(py, move |pkg| pkg.xml(part)?.pin(node))?;
        new_element(py, loc.clone(), pin)
    })
}

/// The names of the elements whose class has a hand-written `text` answered through the engine,
/// read from the hand-member registry so a class gaining one is dispatched without another list.
fn hand_text_tags() -> &'static [QName] {
    static TAGS: std::sync::OnceLock<Vec<QName>> = std::sync::OnceLock::new();
    TAGS.get_or_init(|| {
        CLASSES
            .iter()
            .filter(|c| {
                matches!(
                    crate::oxml_hand::lookup(c.name, "text"),
                    Some(crate::oxml_hand::Hand::Engine { .. })
                )
            })
            .flat_map(|c| c.tags.iter())
            .filter_map(|t| QName::from_prefixed(t).ok())
            .collect()
    })
}

pub(crate) fn has_hand_text(name: QName) -> bool {
    hand_text_tags().contains(&name)
}

/// The node `pin` holds and its location: `loc` until an adoption moved the node, then the
/// location its new document gave the pin. It records nothing ([`kit::pins::kept`]).
pub(crate) fn pin_loc(loc: &Loc, pin: &PinGuard) -> (Loc, NodeId) {
    let (node, keep) = kit::pins::kept(pin);
    match keep.and_then(|k| k.downcast::<Loc>().ok()) {
        Some(moved) => ((*moved).clone(), node),
        None => (loc.clone(), node),
    }
}

/// Owned form of [`pin_loc`]: avoids cloning `loc` when `pin` has not moved.
fn pin_loc_owned(loc: Loc, pin: &PinGuard) -> (Loc, NodeId) {
    let (node, keep) = kit::pins::kept(pin);
    match keep.and_then(|k| k.downcast::<Loc>().ok()) {
        Some(moved) => ((*moved).clone(), node),
        None => (loc, node),
    }
}

/// The interned wrapper of the node `pin` holds, built directly from `(loc, pin)` with one
/// `registry::TABLE` lock. When `reused` is false the pin was just created, so no live wrapper is
/// expected to exist yet.
pub(crate) fn wrap_from_pin<'py>(
    py: Python<'py>,
    loc: Loc,
    pin: PinGuard,
    reused: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let (loc, node) = pin_loc_owned(loc, &pin);
    interned_element(py, node, !reused, || new_element(py, loc, pin))
}

/// Resolve an old-tree shell to its live parent wrapper after releasing the document lock.
pub(crate) fn wrap_from_pin_with_alias<'py>(
    py: Python<'py>,
    loc: Loc,
    pin: PinGuard,
    reused: bool,
    alias: Option<PinGuard>,
) -> PyResult<Bound<'py, PyAny>> {
    if let Some(alias) = alias {
        // The wrapper of a pin is registered under that pin's node: one lookup. While an
        // adoption is moving the node its wrapper may still sit under the old key, and only then
        // is every live wrapper looked at.
        if let Some(wrapper) = registry::peek(py, &kit::pins::kept(&alias).0)
            && let Ok(element) = wrapper.cast::<Element>()
            && element.get().pin.same_pin(&alias)
        {
            return Ok(wrapper);
        }
        for wrapper in registry::live_snapshot(py) {
            if let Ok(element) = wrapper.cast::<Element>()
                && element.get().pin.same_pin(&alias)
            {
                return Ok(wrapper);
            }
        }
    }
    wrap_from_pin(py, loc, pin, reused)
}

/// The interned wrapper of the node `pin` holds, made from that pin when none is alive. `loc`
/// is where the pin was made.
pub(crate) fn wrap_pinned<'py>(
    py: Python<'py>,
    loc: &Loc,
    pin: PinGuard,
) -> PyResult<Bound<'py, PyAny>> {
    let (loc, node) = pin_loc(loc, &pin);
    interned_element(py, node, false, || new_element(py, loc, pin))
}

/// The element `find` answers for `el`, wrapped, with a single lock entry.
pub(crate) fn wrap_first<'py>(
    py: Python<'py>,
    el: &Element,
    find: fn(&Document, NodeId) -> Result<Option<NodeId>>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    el.read_plain_wrap_opt(py, find)
}

pub(crate) fn wrap_opt<'py>(
    py: Python<'py>,
    loc: &Loc,
    node: Option<NodeId>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    node.map(|n| wrap(py, loc, n)).transpose()
}

pub(crate) fn wrap_list<'py>(
    py: Python<'py>,
    loc: &Loc,
    nodes: Vec<NodeId>,
) -> PyResult<Bound<'py, PyList>> {
    let list = PyList::empty(py);
    for n in nodes {
        list.append(wrap(py, loc, n)?)?;
    }
    Ok(list)
}

/// A fresh scratch package whose only part holds `doc`.
pub(crate) fn scratch(doc: Document) -> (Handle, PartId) {
    let mut pkg = Package::detached();
    let part = pkg.add_part(
        PackUri::new(SCRATCH).expect("a valid partname"),
        "application/xml",
        PartKind::Part,
        PartBody::from_document(doc),
    );
    (Handle::new(pkg), part)
}

pub(crate) fn is_scratch_part(pkg: &Package, part: PartId) -> bool {
    is_scratch(pkg, part)
}

fn is_scratch(pkg: &Package, part: PartId) -> bool {
    // A part released since its id was read is no scratch part; the operation then fails on it.
    pkg.try_part(part)
        .is_ok_and(|p| p.partname().as_str() == SCRATCH)
}

/// `Element(clark)` in a scratch document of its own.
fn detached_element<'py>(
    py: Python<'py>,
    make: impl FnOnce(&mut Document) -> Result<NodeId> + Send,
) -> PyResult<Bound<'py, PyAny>> {
    let doc = Document::parse(BODY_PLACEHOLDER).map_err(|e| to_py_err(py, e))?;
    let (handle, part) = scratch(doc);
    let node = handle.write(py, move |pkg| {
        let doc = pkg.xml_mut(part)?;
        let node = make(doc)?;
        // The element is its document's root, as `getroottree` of a new lxml element answers.
        doc.swap_root(node)?;
        Ok(node)
    })?;
    wrap(py, &Loc::new(handle, part), node)
}

// ----------------------------------------------------------------------------- moving nodes

#[derive(Clone, Copy)]
enum How {
    Append,
    Insert(isize),
    Next,
    Prev,
    SetChild(isize),
}

fn place_of(how: How, target: NodeId) -> Place {
    match how {
        How::Append => Place::Append(target),
        How::Insert(i) => Place::Insert(target, i),
        How::Next => Place::Next(target),
        How::Prev => Place::Prev(target),
        How::SetChild(i) => Place::SetChild(target, i),
    }
}

fn same_doc_op(doc: &mut Document, how: How, t: NodeId, c: NodeId) -> Result<()> {
    match how {
        How::Append => doc.append(t, c),
        How::Insert(i) => doc.insert(t, i, c),
        How::Next => doc.add_next(t, c),
        How::Prev => doc.add_prev(t, c),
        How::SetChild(i) => doc.set_child(t, i, c),
    }
}

/// Moves `c` from `src` into `dst` at `how`, making a scratch document's parsed root movable
/// first (lxml moves a parsed root like any element).
fn cross_op(
    dst: &mut Document,
    src: &mut Document,
    src_scratch: bool,
    how: How,
    t: NodeId,
    c: NodeId,
    home: std::sync::Arc<HomeKeep>,
) -> Result<Vec<(NodeId, NodeId)>> {
    dst.set_adopt_keep(home);
    if src_scratch && src.root() == c {
        let placeholder = src.create(QName::from_parts(None, "_"));
        src.swap_root(placeholder)?;
    }
    let mut moved = Vec::new();
    adopt_into(dst, place_of(how, t), src, c, &mut |o, n| {
        moved.push((o, n))
    })?;
    Ok(moved)
}

/// The documents an operation on two elements holds: one when both nodes are in it.
enum Docs<'a> {
    One(&'a mut Document),
    Two {
        dst: &'a mut Document,
        src: &'a mut Document,
        scratch_src: bool,
    },
}

/// How long [`settled`] waits for the thread that moved a node to record where it went, which it
/// does as soon as it has the interpreter again.
const MOVE_RECORDED_WITHIN: Duration = Duration::from_secs(30);

#[cold]
#[inline(never)]
fn settled_retry(py: Python<'_>, attempt: &mut dyn FnMut(bool) -> PyResult<bool>) -> PyResult<()> {
    let since = Instant::now();
    loop {
        py.check_signals()?;
        py.detach(std::thread::yield_now);
        if since.elapsed() >= MOVE_RECORDED_WITHIN {
            return Err(pyo3::exceptions::PyRuntimeError::new_err(
                "timed out while an element was moving",
            ));
        }
        if attempt(false)? {
            return Ok(());
        }
    }
}

/// Runs `attempt` until it answers. `None` says a node is no longer where it was read: another
/// thread moved it while this one waited for the lock, so the places are read again. An attempt
/// is always validated; an unresolved move times out without running the body.
fn settled<R>(py: Python<'_>, mut attempt: impl FnMut(bool) -> PyResult<Option<R>>) -> PyResult<R> {
    if let Some(done) = attempt(false)? {
        return Ok(done);
    }
    let mut out = None;
    settled_retry(py, &mut |last| {
        out = attempt(last)?;
        Ok(out.is_some())
    })?;
    Ok(out.expect("settled retry produced no value"))
}

/// Whether the node `pin` holds is still `node`, in `part`: asked under that package's lock,
/// where nothing can move it any more.
fn stayed(pkg: &Package, part: PartId, pin: &PinGuard, node: NodeId) -> bool {
    kit::pins::locked(pin) == node && pkg.xml(part).is_ok_and(|doc| doc.doc_tag() == node.doc())
}

fn spent() -> Error {
    Error::Runtime("a locked operation ran twice".into())
}

/// Runs `op` with the documents of `target` and `child` locked and both nodes in them, and answers
/// where `target` was.
fn with_pair<R: Send>(
    py: Python<'_>,
    target: &Element,
    child: &Element,
    op: impl FnOnce(Docs<'_>, NodeId, NodeId, std::sync::Arc<HomeKeep>) -> Result<R> + Send,
) -> PyResult<(Loc, R)> {
    target.require_initialized()?;
    child.require_initialized()?;
    let mut op = Some(op);
    settled(py, |last| {
        let (tl, tn) = target.here();
        let (cl, cn) = child.here();
        let (tp, cp) = (tl.part(py), cl.part(py));
        let home = tl.keep_provider();
        let (tpin, cpin, op) = (&target.pin, &child.pin, &mut op);
        let done = if tl.handle.key() == cl.handle.key() {
            tl.handle.write(py, move |pkg| {
                if !last && !(stayed(pkg, tp, tpin, tn) && stayed(pkg, cp, cpin, cn)) {
                    return Ok(None);
                }
                let op = op.take().ok_or_else(spent)?;
                let docs = if tp == cp {
                    Docs::One(pkg.xml_mut(tp)?)
                } else {
                    let scratch_src = is_scratch(pkg, cp);
                    let (dst, src) = pkg.xml_pair_mut(tp, cp)?;
                    Docs::Two {
                        dst,
                        src,
                        scratch_src,
                    }
                };
                op(docs, tn, cn, home).map(Some)
            })?
        } else {
            Handle::write_pair(py, &tl.handle, &cl.handle, move |pair| match pair {
                Pair::Two(dst_pkg, src_pkg) => {
                    if !last && !(stayed(dst_pkg, tp, tpin, tn) && stayed(src_pkg, cp, cpin, cn)) {
                        return Ok(None);
                    }
                    let op = op.take().ok_or_else(spent)?;
                    let scratch_src = is_scratch(src_pkg, cp);
                    let docs = Docs::Two {
                        dst: dst_pkg.xml_mut(tp)?,
                        src: src_pkg.xml_mut(cp)?,
                        scratch_src,
                    };
                    op(docs, tn, cn, home).map(Some)
                }
                Pair::Same(_) => Err(Error::Value("the same package twice".into())),
            })?
        };
        Ok(done.map(|answer| (tl, answer)))
    })
}

fn place_child(py: Python<'_>, target: &Element, child: &Element, how: How) -> PyResult<()> {
    let (home, moved) = with_pair(py, target, child, move |docs, t, c, home| match docs {
        Docs::One(doc) => same_doc_op(doc, how, t, c).map(|()| Vec::new()),
        Docs::Two {
            dst,
            src,
            scratch_src,
        } => cross_op(dst, src, scratch_src, how, t, c, home),
    })?;
    let gap = if moved.is_empty() {
        Ok(())
    } else {
        crate::rel_gap::fire(py, "moved")
    };
    relocate(py, &home, moved);
    gap
}

type Moved = Vec<(NodeId, NodeId)>;

/// Moves `c` out of `src` into `dst` as a detached node, with its tail.
fn adopt_out(
    dst: &mut Document,
    src: &mut Document,
    scratch_src: bool,
    c: NodeId,
    home: std::sync::Arc<HomeKeep>,
) -> Result<(NodeId, Moved)> {
    dst.set_adopt_keep(home);
    if scratch_src && src.root() == c {
        let placeholder = src.create(QName::from_parts(None, "_"));
        src.swap_root(placeholder)?;
    }
    let mut moved = Vec::new();
    let new = adopt(dst, src, c, &mut |o, n| moved.push((o, n)))?;
    Ok((new, moved))
}

/// `child`'s node in `target`'s document: itself when it is there already, else moved in as a
/// detached node (its wrapper follows).
fn adopt_detached(py: Python<'_>, target: &Element, child: &Element) -> PyResult<NodeId> {
    if let Some(node) = child.node_in(target) {
        return Ok(node);
    }
    let (home, (node, moved)) = with_pair(py, target, child, |docs, _, c, home| match docs {
        Docs::One(_) => Ok((c, Vec::new())),
        Docs::Two {
            dst,
            src,
            scratch_src,
        } => adopt_out(dst, src, scratch_src, c, home),
    })?;
    relocate(py, &home, moved);
    Ok(node)
}

/// Brings `child` into `target`'s document and runs `then(document, target, child)` on it, in one
/// lock entry.
fn adopted_then<R: Send>(
    py: Python<'_>,
    target: &Element,
    child: &Element,
    then: impl FnOnce(&mut Document, NodeId, NodeId) -> Result<R> + Send,
) -> PyResult<(Loc, R)> {
    let (home, (out, moved)) = with_pair(py, target, child, move |docs, t, c, home| match docs {
        Docs::One(doc) => Ok((then(doc, t, c), Vec::new())),
        Docs::Two {
            dst,
            src,
            scratch_src,
        } => {
            let (new, moved) = adopt_out(dst, src, scratch_src, c, home)?;
            Ok((then(dst, t, new), moved))
        }
    })?;
    // The wrappers follow the moved nodes even when what came after the move failed.
    relocate(py, &home, moved);
    Ok((home, out.map_err(|e| to_py_err(py, e))?))
}

/// The nodes an adoption carried into `home` take their wrappers along. Another thread may have
/// moved one on before this runs, so a wrapper goes where its pin is now.
pub(crate) fn relocate(py: Python<'_>, home: &Loc, moved: Vec<(NodeId, NodeId)>) {
    for (old, _) in moved {
        if let Some(live) = registry::peek(py, &old)
            && let Ok(el) = live.cast::<Element>()
        {
            let (loc, node) = pin_loc(home, &el.get().pin);
            el.get().set_loc(loc);
            registry::rekey(el, old, node);
        }
    }
}

// ----------------------------------------------------------------------------- generated members

impl Answer for Member {
    const MAY_NAME_NODES: bool = false;

    fn named<'a>(&'a self, _each: &mut dyn FnMut(Named<'a>)) {}
}

#[derive(Clone, Copy, PartialEq)]
enum Member {
    Prop,
    /// A read-only property of a child declaration (`ZeroOrOne` and the like have no setter),
    /// with the name of upstream's getter function.
    Child(&'static str),
    Method,
}

/// The members `scripts/gen_oxml.py` generates for `class` (the child and attribute rows of
/// `contracts/oxml.json`), as upstream's xmlchemy declarations put them on the class. A
/// hand-written member of the same name takes precedence, as in `engine::resolve`.
fn generated_member(class: usize, member: &str) -> Option<Member> {
    for &k in CLASSES[class].mro {
        let c = &CLASSES[k];
        if c.hand.contains(&member) {
            return None;
        }
        for d in c.children {
            if let Some((_, op)) = d.members.iter().find(|(m, _)| *m == member) {
                return Some(match op {
                    Op::Get | Op::GetRequired | Op::ChoiceGet(_) => {
                        Member::Child("get_child_element")
                    }
                    Op::List => Member::Child("get_child_element_list"),
                    Op::Group => Member::Child("get_group_member_element"),
                    _ => Member::Method,
                });
            }
        }
        if c.attrs.iter().any(|a| a.prop == member) {
            return Some(Member::Prop);
        }
    }
    None
}

pub(crate) fn val_to_py<'py>(py: Python<'py>, v: PyVal) -> PyResult<Bound<'py, PyAny>> {
    Ok(match v {
        PyVal::None => py.None().into_bound(py),
        PyVal::Bool(b) => PyBool::new(py, b).to_owned().into_any(),
        PyVal::Str(s) => PyString::new(py, &s).into_any(),
        PyVal::Float(f) => PyFloat::new(py, f).into_any(),
        PyVal::Int(i) => crate::kit::text::int_to_py(py, i)?,
        PyVal::Length { class, emu } => {
            let cls = if class == rusty_pptx_core::oxml::pyval::CENTIPOINTS {
                crate::values::LengthCls::Centipoints
            } else {
                crate::values::LengthCls::Emu
            };
            match emu {
                emu if crate::kit::text::small_int(&emu).is_some() => {
                    let v = crate::kit::text::small_int(&emu).unwrap_or_default();
                    crate::values::length(py, cls, v)?.into_bound(py)
                }
                big => {
                    let value = crate::kit::text::int_to_py(py, big)?;
                    crate::values::length_class(py, cls)?.call1((value,))?
                }
            }
        }
        PyVal::Enum { cls, member } => crate::values::xml_enum_member(py, cls, member)?,
        PyVal::Tuple(items) => {
            let items = items
                .into_iter()
                .map(|v| val_to_py(py, v))
                .collect::<PyResult<Vec<_>>>()?;
            pyo3::types::PyTuple::new(py, items)?.into_any()
        }
        other => {
            return Err(PyNotImplementedError::new_err(format!(
                "a generated member returning {other:?} is bound by the task that owns its type"
            )));
        }
    })
}

/// `cls(value)` of a package enum class, evaluated by Python as upstream's `to_xml` does (so a
/// number equal to a member's value, a callback of the value and the message of a rejected value
/// are the interpreter's), then the member as a `PyVal`.
pub(crate) fn enum_val_from_py(
    py: Python<'_>,
    module: &str,
    class: &str,
    value: &Bound<'_, PyAny>,
) -> PyResult<PyVal> {
    let member = py.import(module)?.getattr(class)?.call1((value,))?;
    enum_member_val(&member)?.ok_or_else(|| {
        pyo3::exceptions::PyRuntimeError::new_err(format!("{class}(value) is not a package enum"))
    })
}

/// A value for an integer simple type, with the callbacks upstream makes and no others: `check`
/// (the type's own checks) runs on the integer alone, and only a value that passes is asked for
/// `str(value)`. A `numbers.Integral` of any class is accepted, and `repr` is never taken.
pub(crate) fn int_val_from_py(
    obj: &Bound<'_, PyAny>,
    check: fn(&PyVal) -> rusty_pptx_core::error::Result<()>,
) -> PyResult<PyVal> {
    let py = obj.py();
    let checked = |v: &PyVal| check(v).map_err(|e| crate::errors::to_py_err(py, e));
    if obj.cast::<PyBool>().is_ok() || obj.is_exact_instance_of::<pyo3::types::PyInt>() {
        let v = val_from_py(obj)?;
        checked(&v)?;
        return Ok(v);
    }
    if let Some(v) = enum_member_val(obj)? {
        checked(&v)?;
        return Ok(v);
    }
    let integral = py.import("numbers")?.getattr("Integral")?;
    if !obj.is_instance(&integral)? {
        let v = PyVal::Other {
            type_repr: crate::convert::upstream_type_str(obj)?
                .to_cow()?
                .into_owned(),
            repr: Text::Ready(String::new()),
            str: Text::Ready(String::new()),
            tp_name: crate::text::tp_name(obj),
            buffer: false,
        };
        checked(&v)?;
        return Ok(v);
    }
    let int = if obj.is_instance_of::<pyo3::types::PyInt>() {
        obj.clone()
    } else {
        py.get_type::<pyo3::types::PyInt>().call1((obj,))?
    };
    let number = |str: String| -> PyResult<PyVal> {
        Ok(PyVal::IntSub {
            value: crate::kit::text::core_int_exact(&int)?,
            type_repr: String::new(),
            repr: Text::Ready(String::new()),
            str: Text::Ready(str),
        })
    };
    checked(&number(String::new())?)?;
    number(obj.str()?.to_cow()?.into_owned())
}

/// The `PyVal` of a member of one of the package's own enum classes.
fn enum_member_val(obj: &Bound<'_, PyAny>) -> PyResult<Option<PyVal>> {
    let ty = obj.get_type();
    let module = ty.module()?;
    if !module.to_cow()?.starts_with("rusty_pptx.enum") {
        return Ok(None);
    }
    let class = ty.name()?;
    let class = class.to_cow()?;
    let Some(cls) = rusty_pptx_core::oxml::schema_generated::ENUMS
        .iter()
        .find(|e| e.name == class)
    else {
        return Ok(None);
    };
    let name = obj.getattr("name")?;
    let name = name.cast::<PyString>()?.to_cow()?;
    Ok(cls
        .members
        .iter()
        .find(|m| m.name == name)
        .map(|member| PyVal::Enum { cls, member }))
}

/// Convert an XML Boolean or double using the live Python operand. For other types
/// [`run_taking_text`] takes any Python text the engine asks for.
fn xml_attr_val_from_py(
    el: &Bound<'_, Element>,
    member: &str,
    value: &Bound<'_, PyAny>,
    taken: &Taken,
    class: Option<usize>,
) -> PyResult<PyVal> {
    let py = el.py();
    if value.is_none() {
        return Ok(PyVal::None);
    }
    let class = match class {
        Some(class) => Some(class),
        None => el.get().read(py, engine::class_of)?,
    };
    let target = class.and_then(|class| engine::resolve(class, member));
    match target {
        Some(engine::Target::Attr(a)) if a.st == SimpleType::XsdDouble => {
            return crate::convert::validate_float(value).map(PyVal::Float);
        }
        Some(engine::Target::Attr(a)) if a.st == SimpleType::XsdBoolean => (),
        _ => return val_deferred(value, taken),
    }
    let choices = PyTuple::new(py, [true, false])?;
    if !choices.contains(value)? {
        let message = PyString::new(
            py,
            "only True or False (and possibly None) may be assigned, got '%s'",
        )
        .rem(value)?;
        return Err(PyTypeError::new_err(
            message.cast::<PyString>()?.to_cow()?.into_owned(),
        ));
    }
    let mapping = PyDict::new(py);
    mapping.set_item(true, true)?;
    mapping.set_item(false, false)?;
    let result = mapping
        .get_item(value)?
        .ok_or_else(|| pyo3::exceptions::PyKeyError::new_err(value.clone().unbind()))?;
    Ok(PyVal::Bool(result.is_truthy()?))
}

/// A Python subclass or registered numeric type can change the default comparison, range
/// checks and the text written to XML. Use the shipped simple type on the original operand.
fn set_attr_with_python_operand(
    el: &Bound<'_, Element>,
    class: Option<usize>,
    member: &str,
    value: &Bound<'_, PyAny>,
) -> PyResult<bool> {
    if value.is_none()
        || value.is_exact_instance_of::<PyBool>()
        || value.is_exact_instance_of::<PyInt>()
        || value.is_exact_instance_of::<PyFloat>()
        || value.is_exact_instance_of::<PyString>()
    {
        return Ok(false);
    }
    let py = el.py();
    let class = match class {
        Some(class) => Some(class),
        None => el.get().read(py, engine::class_of)?,
    };
    let Some(engine::Target::Attr(attr)) = class.and_then(|class| engine::resolve(class, member))
    else {
        return Ok(false);
    };
    if matches!(attr.st, SimpleType::Enum(_) | SimpleType::XsdDouble) {
        return Ok(false);
    }

    let qname = engine::attr_qname(attr).map_err(|error| to_py_err(py, error))?;
    let mut frames = kit::recursion::Hops::begin();
    // On legacy interpreters, the entry charge does not include xmlchemy's setter closure.
    // On newer interpreters the entry already accounts for it, so only check that there
    // is also room for the first Python call from the setter.
    if kit::recursion::is_legacy() {
        frames.hop(py)?;
    } else {
        frames.reach(py, 1)?;
    }
    if !attr.required && value.eq(val_to_py(py, engine::default_value(attr.default))?)? {
        el.get()
            .write(py, move |doc, n| doc.remove_attr(n, &qname))?;
    } else {
        // These types inherit BaseStringType's validation and return the operand unchanged.
        // Use the binding's canonical type name when a package value fails that check.
        let text = if matches!(
            attr.st,
            SimpleType::XsdAnyUri
                | SimpleType::XsdId
                | SimpleType::XsdString
                | SimpleType::XsdToken
                | SimpleType::ContentType
                | SimpleType::Extension
                | SimpleType::RelationshipId
                | SimpleType::TextTypeface
        ) {
            if !value.is_instance(&py.get_type::<PyString>())? {
                return Err(crate::convert::type_error(value, "a string"));
            }
            xml_bytes_or_text(value)?
        } else {
            let types = XML_SIMPLE_TYPES
                .get(py)
                .ok_or_else(|| PyRuntimeError::new_err("XML simple types are not bound"))?;
            let simple_type = types.bind(py).as_any().get_item(attr.st.name())?;
            let text = simple_type.call_method1("to_xml", (value,))?;
            xml_bytes_or_text(&text)?
        };
        el.get()
            .write(py, move |doc, n| doc.set_attr(n, qname, &text))?;
    }
    Ok(true)
}

/// The texts of a value taken so far.
#[derive(Default)]
pub(crate) struct Taken {
    repr: Option<String>,
    str: Option<String>,
    /// `tp_name` and the buffer probe of the value, which run `re` on it: once, whatever the retries.
    probe: std::cell::OnceCell<(String, bool)>,
}

impl Taken {
    fn has(&self, which: Which) -> bool {
        match which {
            Which::Repr => self.repr.is_some(),
            Which::Str => self.str.is_some(),
        }
    }

    fn take(&mut self, obj: &Bound<'_, PyAny>, which: Which) -> PyResult<()> {
        match which {
            Which::Repr => self.repr = Some(obj.repr()?.to_cow()?.into_owned()),
            Which::Str => self.str = Some(obj.str()?.to_cow()?.into_owned()),
        }
        Ok(())
    }

    fn text(&self, which: Which) -> Text {
        let taken = match which {
            Which::Repr => &self.repr,
            Which::Str => &self.str,
        };
        taken.clone().map_or(Text::Deferred, Text::Ready)
    }
}

/// What an operation that ran under the lock asked for.
#[derive(Clone, Default)]
pub(crate) struct Asked(std::sync::Arc<std::sync::atomic::AtomicU8>);

impl Asked {
    /// `error` as it is, noting the text it asks for.
    pub(crate) fn note(&self, error: Error) -> Error {
        if let Error::External(inner) = &error
            && let Some(NeedText(which)) = inner.downcast_ref::<NeedText>()
        {
            let code = match which {
                Which::Repr => 1,
                Which::Str => 2,
            };
            self.0.store(code, std::sync::atomic::Ordering::Relaxed);
        }
        error
    }
}

/// Converts `value` and runs `run` on it, the text of the value taken only when `run` asks for it
/// (it cannot take it under the lock: the value's own code could re-enter the package). An
/// operation asks before it changes anything, so the run that follows starts from the same document.
pub(crate) fn run_taking_text<R>(
    value: &Bound<'_, PyAny>,
    convert: impl Fn(&Taken) -> PyResult<PyVal>,
    run: impl Fn(PyVal, &Asked) -> PyResult<R>,
) -> PyResult<R> {
    let mut taken = Taken::default();
    loop {
        let asked = Asked::default();
        let result = run(convert(&taken)?, &asked);
        let wanted = match asked.0.load(std::sync::atomic::Ordering::Relaxed) {
            1 => Some(Which::Repr),
            2 => Some(Which::Str),
            _ => None,
        };
        match (result, wanted) {
            (Err(_), Some(which)) if !taken.has(which) => taken.take(value, which)?,
            (result, _) => return result,
        }
    }
}

pub(crate) fn val_from_py(obj: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    val_from_py_with(obj, None)
}

/// [`val_from_py`] for a value whose `repr` and `str` are left to [`run_taking_text`].
pub(crate) fn val_deferred(obj: &Bound<'_, PyAny>, taken: &Taken) -> PyResult<PyVal> {
    val_from_py_with(obj, Some(taken))
}

fn val_from_py_with(obj: &Bound<'_, PyAny>, deferred: Option<&Taken>) -> PyResult<PyVal> {
    let text = |r: PyResult<Bound<'_, PyString>>| {
        r.and_then(|s| s.to_cow().map(|c| c.into_owned()))
            .unwrap_or_default()
    };
    let texts = |obj: &Bound<'_, PyAny>| match deferred {
        Some(taken) => (taken.text(Which::Repr), taken.text(Which::Str)),
        None => (Text::Ready(text(obj.repr())), Text::Ready(text(obj.str()))),
    };
    if obj.is_none() {
        Ok(PyVal::None)
    } else if let Ok(b) = obj.cast::<PyBool>() {
        Ok(PyVal::Bool(b.is_true()))
    } else if let Ok(s) = obj.cast::<PyString>() {
        Ok(PyVal::Str(s.to_cow()?.into_owned()))
    } else if let Some(v) = enum_member_val(obj)? {
        Ok(v)
    } else if obj.is_instance_of::<pyo3::types::PyInt>() {
        let value = crate::kit::text::core_int_exact(obj)?;
        if obj.is_exact_instance_of::<pyo3::types::PyInt>() {
            return Ok(PyVal::Int(value));
        }
        let (repr, str) = texts(obj);
        Ok(PyVal::IntSub {
            value,
            type_repr: text(crate::convert::upstream_type_str(obj)),
            repr,
            str,
        })
    } else if let Ok(f) = obj.cast::<PyFloat>() {
        Ok(PyVal::Float(f.value()))
    } else {
        let (repr, str) = texts(obj);
        let probe = || (crate::text::tp_name(obj), crate::text::supports_buffer(obj));
        let (tp_name, buffer) = match deferred {
            Some(taken) => taken.probe.get_or_init(probe).clone(),
            None => probe(),
        };
        Ok(PyVal::Other {
            type_repr: text(crate::convert::upstream_type_str(obj)),
            repr,
            str,
            tp_name,
            buffer,
        })
    }
}

pub(crate) enum Generated {
    Node(PinGuard, bool),
    MaybeNode(Option<(PinGuard, bool)>),
    Nodes(SmallVec<[PinGuard; 2]>),
    Val(PyVal),
    Unit,
}

impl Answer for Generated {
    const MAY_NAME_NODES: bool = false;

    fn named<'a>(&'a self, _each: &mut dyn FnMut(Named<'a>)) {}
}

pub(crate) fn generated(doc: &Document, ret: Ret) -> Result<Generated> {
    Ok(match ret {
        Ret::Node(n) => {
            let (pin, reused) = doc.pin_reuse(n)?;
            Generated::Node(pin, reused)
        }
        Ret::MaybeNode(n) => Generated::MaybeNode(n.map(|n| doc.pin_reuse(n)).transpose()?),
        Ret::Nodes(v) => Generated::Nodes(doc.pin_many_reuse(&v)?),
        Ret::Val(v) => Generated::Val(v),
        Ret::Unit => Generated::Unit,
    })
}

pub(crate) fn generated_py<'py>(
    py: Python<'py>,
    loc: Loc,
    g: Generated,
) -> PyResult<Bound<'py, PyAny>> {
    if matches!(
        &g,
        Generated::Node(..) | Generated::MaybeNode(Some(_)) | Generated::Nodes(_)
    ) {
        crate::rel_gap::fire(py, "generated_nodes")?;
    }
    Ok(match g {
        Generated::Node(pin, reused) => wrap_from_pin(py, loc, pin, reused)?,
        Generated::MaybeNode(n) => match n {
            Some((pin, reused)) => wrap_from_pin(py, loc, pin, reused)?,
            None => py.None().into_bound(py),
        },
        Generated::Nodes(pins) => {
            let list = PyList::empty(py);
            for pin in pins {
                list.append(wrap_pinned(py, &loc, pin)?)?;
            }
            list.into_any()
        }
        Generated::Val(v) => val_to_py(py, v)?,
        Generated::Unit => py.None().into_bound(py),
    })
}

/// A generated method of an element, as `getattr` returns it.
#[kit::pyclass(name = "_GeneratedMethod", module = "rusty_pptx.oxml.xmlchemy", frozen)]
struct GeneratedMethod {
    element: Py<Element>,
    #[gc(skip)]
    member: &'static str,
    /// The class the member was bound in: it stays the class of the object when its tag changes.
    #[gc(skip)]
    fallback: Option<usize>,
}

impl GeneratedMethod {
    /// What the generated function is called, as the interpreter words an argument error:
    /// `(qualified, short)` for `_add_x`, `_remove_x`, `_new_x`, `_insert_x`, `get_or_add_x` and
    /// `get_or_change_to_x` of xmlchemy.
    fn names(&self) -> (&'static str, &'static str) {
        let m = self.member;
        if m.starts_with("add_") {
            (
                "OneOrMore._add_public_adder.<locals>.add_child",
                "add_child",
            )
        } else if m.starts_with("_remove_eg_") {
            (
                "ZeroOrOneChoice._add_group_remover.<locals>._remove_choice_group",
                "_remove_choice_group",
            )
        } else if m.starts_with("get_or_add_") {
            (
                "ZeroOrOne._add_get_or_adder.<locals>.get_or_add_child",
                "get_or_add_child",
            )
        } else if m.starts_with("_add_") {
            (
                "_BaseChildElement._add_adder.<locals>._add_child",
                "_add_child",
            )
        } else if m.starts_with("_remove_") {
            (
                "ZeroOrOne._add_remover.<locals>._remove_child",
                "_remove_child",
            )
        } else if m.starts_with("_new_") {
            (
                "_BaseChildElement._creator.<locals>.new_child_element",
                "new_child_element",
            )
        } else if m.starts_with("_insert_") {
            (
                "_BaseChildElement._add_inserter.<locals>._insert_child",
                "_insert_child",
            )
        } else {
            (
                "Choice._add_get_or_change_to_method.<locals>.get_or_change_to_child",
                "get_or_change_to_child",
            )
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl GeneratedMethod {
    #[pyo3(signature = (*args, **kwargs))]
    fn __call__(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let (qual, short) = self.names();
        let name = if py.version_info() >= (3, 10) {
            qual
        } else {
            short
        };
        let inserts = self.member.starts_with("_insert_");
        let adds = self.member.starts_with("_add_");
        let takes = if inserts { 2 } else { 1 };
        if inserts
            && let Some(k) =
                kwargs.and_then(|k| k.keys().iter().find(|k| !k.eq("child").unwrap_or(false)))
        {
            // CPython names an unknown keyword before it counts the positional arguments.
            return Err(PyTypeError::new_err(format!(
                "{name}() got an unexpected keyword argument '{}'",
                k.str()?
            )));
        }
        if args.len() + 1 > takes {
            return Err(PyTypeError::new_err(format!(
                "{name}() takes {takes} positional argument{} but {} were given",
                if takes == 1 { "" } else { "s" },
                args.len() + 1
            )));
        }
        if !adds
            && !inserts
            && let Some(k) = kwargs.and_then(|k| k.keys().iter().next())
        {
            return Err(PyTypeError::new_err(format!(
                "{name}() got an unexpected keyword argument '{}'",
                k.str()?
            )));
        }
        let receiver = self.element.bind(py);
        if let Some(prop) = self.member.strip_prefix("_add_")
            && let Some(kwargs) = kwargs.filter(|kwargs| !kwargs.is_empty())
        {
            // Keyword arguments are assignments on the child before it joins the tree.
            // Run the descriptor's setter with the original Python value and no native lock held.
            let child = receiver.call_method0(format!("_new_{prop}"))?;
            for (key, value) in kwargs.iter() {
                child.setattr(key.cast::<PyString>()?, value)?;
            }
            receiver.call_method1(format!("_insert_{prop}"), (&child,))?;
            return Ok(child.unbind());
        }
        let el = receiver.get();
        let member = self.member;
        let fallback = self.fallback;
        if inserts {
            let mut bound = crate::kit::args::bind_required(qual, &["child"], args, kwargs)?;
            let child = bound.pop().ok_or_else(crate::kit::args::wrong_count)?;
            let child = child.clone().cast_into::<Element>().map_err(|_| {
                PyTypeError::new_err(format!(
                    "Argument 'element' has incorrect type (expected lxml.etree._Element, got {})",
                    type_name(&child)
                ))
            })?;
            adopted_then(py, el, child.get(), move |doc, n, c| {
                let class = match fallback {
                    Some(class) => class,
                    None => engine::class_of(doc, n)?
                        .ok_or_else(|| Error::Attribute(format!("no member {member}")))?,
                };
                engine::call_in(doc, n, class, member, Arg::Child(c)).map(drop)
            })?;
            // `_insert_child` answers the element it was given; wrapping the node again would
            // take the lock again, after another thread may have moved it.
            return Ok(child.into_any().unbind());
        }
        let (loc, r) = el.write_at(py, move |doc, n| {
            let class = match fallback {
                Some(class) => class,
                None => engine::class_of(doc, n)?
                    .ok_or_else(|| Error::Attribute(format!("no member {member}")))?,
            };
            let ret = engine::call_in(doc, n, class, member, Arg::None)?;
            generated(doc, ret)
        })?;
        Ok(generated_py(py, loc, r)?.unbind())
    }
}

// ----------------------------------------------------------------------------- class members

/// The class of `instance` among the registered ones, for an element whose own name is of none:
/// the first class of its MRO that is one.
fn spec_of_instance(instance: &Bound<'_, PyAny>, defining: usize) -> usize {
    let py = instance.py();
    let class = instance.get_type();
    // The defining class is first in its own MRO. A subclass needs its live MRO each
    // time because CPython can replace it and the old bases can become unreachable.
    if let Some(shipped) = REGISTERED_CLASSES
        .get(py)
        .and_then(|slots| slots[defining].get(py))
        && class.is(shipped.bind(py))
    {
        return defining;
    }
    class
        .getattr(pyo3::intern!(py, "__mro__"))
        .ok()
        .and_then(|mro| mro.cast_into::<PyTuple>().ok())
        .and_then(|mro| spec_in_mro(&mro))
        .unwrap_or(defining)
}

fn spec_in_mro(mro: &Bound<'_, PyTuple>) -> Option<usize> {
    for class in mro.iter() {
        let (Ok(name), Ok(module)) = (class.getattr("__name__"), class.getattr("__module__"))
        else {
            continue;
        };
        let (Ok(name), Ok(module)) = (name.extract::<String>(), module.extract::<String>()) else {
            continue;
        };
        if let Some(found) = class_by_name(&name)
            && format!("rusty_{}", CLASSES[found].module) == module
        {
            return Some(found);
        }
    }
    None
}

/// `element.<name>` of a generated child or attribute: the engine's answer in `class`, the Python
/// class of the element.
fn get_generated<'py>(
    element: &Bound<'py, Element>,
    name: &str,
    class: usize,
) -> PyResult<Bound<'py, PyAny>> {
    let py = element.py();
    let name = name.to_owned();
    let (loc, found) = element.get().write_at(py, move |doc, n| {
        let ret = engine::call_in(doc, n, class, &name, Arg::None)?;
        generated(doc, ret)
    })?;
    generated_py(py, loc, found)
}

/// Assignment through a descriptor, an XML element or a public proxy.
pub(crate) fn set_member(
    element: &Bound<'_, Element>,
    name: &str,
    value: &Bound<'_, PyAny>,
    class: Option<usize>,
) -> PyResult<()> {
    let py = element.py();
    if set_attr_with_python_operand(element, class, name, value)? {
        return Ok(());
    }
    run_taking_text(
        value,
        |taken| xml_attr_val_from_py(element, name, value, taken, class),
        |v, asked| {
            let (name, asked) = (name.to_owned(), asked.clone());
            element.get().write(py, move |doc, n| {
                let result = match class {
                    Some(class) => engine::call_in(doc, n, class, &name, Arg::Value(&v)),
                    None => engine::call(doc, n, BASEOXMLELEMENT, &name, Arg::Value(&v)),
                };
                result.map(drop).map_err(|e| asked.note(e))
            })
        },
    )
}

/// What the class property's writer does with `(element, value)`.
fn write_through(args: &Bound<'_, PyTuple>, class: usize, name: &str) -> PyResult<()> {
    let (instance, value) = (args.get_item(0)?, args.get_item(1)?);
    set_member(
        &element_of(&instance)?,
        name,
        &value,
        Some(spec_of_instance(&instance, class)),
    )
}

/// What the class property's deleter does with `(element,)`.
fn delete_through(args: &Bound<'_, PyTuple>, getter: &str) -> PyResult<()> {
    let class = args.get_item(0)?.get_type().name()?.to_cow()?.into_owned();
    Err(crate::errors::no_property_deleter(
        args.py(),
        &class,
        getter,
    ))
}

fn element_of<'py>(instance: &Bound<'py, PyAny>) -> PyResult<Bound<'py, Element>> {
    Ok(instance.clone().cast_into::<Element>()?)
}

/// What a class of python-pptx's xmlchemy puts on the class for an attribute or a child: a
/// property. Reading the class answers a `property` that reads the member of an element.
#[kit::pyclass(
    name = "_GeneratedProperty",
    module = "rusty_pptx.oxml.xmlchemy",
    frozen
)]
struct GeneratedProperty {
    /// The registered class that declares the member.
    #[gc(skip)]
    class: usize,
    #[gc(skip)]
    name: &'static str,
    /// The name of upstream's getter for a child, which has no setter; none for an attribute.
    #[gc(skip)]
    getter: Option<&'static str>,
}

/// The `property` each descriptor's class answers, made once, by the descriptor's address (a
/// descriptor lives as long as its class).
static STAND_INS: std::sync::LazyLock<Mutex<rustc_hash::FxHashMap<usize, Py<PyAny>>>> =
    std::sync::LazyLock::new(|| Mutex::new(rustc_hash::FxHashMap::default()));

impl GeneratedProperty {
    fn new(class: usize, name: &'static str, getter: Option<&'static str>) -> GeneratedProperty {
        GeneratedProperty {
            class,
            name,
            getter,
        }
    }

    /// A property with the reader, and for an attribute the writer, of the member, which is what
    /// `Class.member` is upstream.
    fn property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        use pyo3::types::PyCFunction;
        let py = slf.py();
        if let Some(made) = STAND_INS.lock().get(&(slf.as_ptr() as usize)) {
            return Ok(made.bind(py).clone());
        }
        let (class, name) = (slf.get().class, slf.get().name);
        let setter = if slf.get().getter.is_none() {
            Some(PyCFunction::new_closure(
                py,
                None,
                None,
                crate::kit::recursion::guarded_closure(move |args, _| {
                    write_through(args, class, name)
                }),
            )?)
        } else {
            None
        };
        let me = slf.get();
        let getter = me.getter.unwrap_or(me.name);
        let deleter = PyCFunction::new_closure(
            py,
            None,
            None,
            crate::kit::recursion::guarded_closure(move |args, _| delete_through(args, getter)),
        )?;
        let made = py
            .import("builtins")?
            .getattr("property")?
            .call1((slf, setter, deleter))?;
        STAND_INS
            .lock()
            .insert(slf.as_ptr() as usize, made.clone().unbind());
        Ok(made)
    }

    fn fallback(&self, instance: &Bound<'_, PyAny>) -> usize {
        spec_of_instance(instance, self.class)
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl GeneratedProperty {
    fn __get__(
        slf: &Bound<'_, Self>,
        instance: Option<&Bound<'_, PyAny>>,
        _owner: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let Some(instance) = instance.filter(|i| !i.is_none()) else {
            return Ok(Self::property(slf)?.unbind());
        };
        let _reentry =
            crate::kit::recursion::Reentry::enter_form(py, crate::kit::recursion::Form::Accessor)?;
        let me = slf.get();
        Ok(get_generated(&element_of(instance)?, me.name, me.fallback(instance))?.unbind())
    }

    fn __set__(
        slf: &Bound<'_, Self>,
        instance: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let me = slf.get();
        match me.getter {
            Some(getter) => Err(crate::slide::read_only_named(
                slf.py(),
                &instance.get_type().name()?.to_cow()?,
                getter,
            )),
            None => set_member(
                &element_of(instance)?,
                me.name,
                value,
                Some(me.fallback(instance)),
            ),
        }
    }

    fn __delete__(slf: &Bound<'_, Self>, _instance: &Bound<'_, PyAny>) -> PyResult<()> {
        let me = slf.get();
        Err(crate::errors::no_property_deleter(
            slf.py(),
            &_instance.get_type().name()?.to_cow()?,
            me.getter.unwrap_or(me.name),
        ))
    }

    /// What the property of the class reads with: the member of `element`.
    fn __call__(slf: &Bound<'_, Self>, element: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let me = slf.get();
        Ok(get_generated(&element_of(element)?, me.name, me.fallback(element))?.unbind())
    }
}

/// What xmlchemy puts on the class for a method it generates (`_add_x`, `get_or_add_x`, ..): a
/// function, which binds to an element as a method does.
#[kit::pyclass(
    name = "_GeneratedFunction",
    module = "rusty_pptx.oxml.xmlchemy",
    frozen
)]
struct GeneratedFunction {
    #[gc(skip)]
    class: usize,
    #[gc(skip)]
    name: &'static str,
}

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl GeneratedFunction {
    fn __get__(
        slf: &Bound<'_, Self>,
        instance: Option<&Bound<'_, PyAny>>,
        _owner: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let Some(instance) = instance.filter(|i| !i.is_none()) else {
            return Ok(slf.clone().into_any().unbind());
        };
        let me = slf.get();
        Ok(kit::new(
            py,
            GeneratedMethod {
                element: element_of(instance)?.unbind(),
                member: me.name,
                fallback: Some(spec_of_instance(instance, me.class)),
            },
        )?
        .into_any()
        .unbind())
    }

    /// `Class.method(obj, ..)`.
    #[pyo3(signature = (obj, *args, **kwargs))]
    fn __call__(
        slf: &Bound<'_, Self>,
        obj: &Bound<'_, PyAny>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let bound = Self::__get__(slf, Some(obj), None)?;
        Ok(bound.bind(slf.py()).call(args, kwargs)?.unbind())
    }
}

/// Puts the members `scripts/gen_oxml.py` generates for each class `module` defines on the class
/// itself, as xmlchemy does: the class attribute exists, the element's `dir()` lists it, and an
/// instance made by calling the class has it. A name the class (or a hand-written member) already
/// has is left as it is.
pub(crate) fn install_members(py: Python<'_>) -> PyResult<()> {
    for (index, spec) in CLASSES.iter().enumerate() {
        let module_name = format!(
            "rusty_pptx.{}",
            spec.module.strip_prefix("pptx.").unwrap_or(spec.module)
        );
        let Ok(module) = py.import(&module_name) else {
            continue;
        };
        let Ok(class) = module.getattr(spec.name) else {
            continue;
        };
        let Ok(class) = class.cast_into::<PyType>() else {
            continue;
        };
        let own = class.getattr("__dict__")?;
        let put = |member: &str, descriptor: Bound<'_, PyAny>| -> PyResult<()> {
            if spec.hand.contains(&member) || own.contains(member)? {
                return Ok(());
            }
            class.setattr(member, descriptor)
        };
        let put_hand = |member: &str, descriptor: Bound<'_, PyAny>| -> PyResult<()> {
            if own.contains(member)? {
                return Ok(());
            }
            class.setattr(member, descriptor)
        };
        for decl in spec.children {
            for (member, op) in decl.members {
                match op {
                    Op::Get | Op::GetRequired | Op::ChoiceGet(_) => put(
                        member,
                        kit::new(
                            py,
                            GeneratedProperty::new(index, member, Some("get_child_element")),
                        )?
                        .into_any(),
                    )?,
                    Op::List => put(
                        member,
                        kit::new(
                            py,
                            GeneratedProperty::new(index, member, Some("get_child_element_list")),
                        )?
                        .into_any(),
                    )?,
                    Op::Group => put(
                        member,
                        kit::new(
                            py,
                            GeneratedProperty::new(index, member, Some("get_group_member_element")),
                        )?
                        .into_any(),
                    )?,
                    _ => put(
                        member,
                        kit::new(
                            py,
                            GeneratedFunction {
                                class: index,
                                name: member,
                            },
                        )?
                        .into_any(),
                    )?,
                }
            }
        }
        // The hand-written members of the class and of its bases; a few are written for the name of
        // the concrete class (`spTree` of each slide-like root), so each class asks for them all.
        let hand_names = spec
            .mro
            .iter()
            .flat_map(|&k| CLASSES[k].hand.iter().copied());
        for member in hand_names {
            let Some(hand) = crate::oxml_hand::lookup_own(spec.name, member) else {
                continue;
            };
            let descriptor = match hand {
                crate::oxml_hand::Hand::Method(..) | crate::oxml_hand::Hand::EngineMethod(_) => {
                    kit::new(py, crate::oxml_hand::HandFunction::new(hand))?.into_any()
                }
                _ => kit::new(py, crate::oxml_hand::HandProperty::new(member, hand))?.into_any(),
            };
            put_hand(member, descriptor)?;
        }
        for attr in spec.attrs {
            put(
                attr.prop,
                kit::new(py, GeneratedProperty::new(index, attr.prop, None))?.into_any(),
            )?;
        }
    }
    Ok(())
}

// ----------------------------------------------------------------------------- iterators

#[kit::pyclass(
    name = "_ElementChildIterator",
    module = "rusty_pptx.oxml.xmlchemy",
    frozen
)]
struct ChildIter {
    core: IterCore,
}

#[derive(GcRefs)]
struct ChildWalk {
    next: Option<Py<PyAny>>,
    #[gc(skip)]
    forward: bool,
    #[gc(skip)]
    specs: Option<Vec<TagSpec>>,
}

impl Body for ChildWalk {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let Some(current) = self.next.take() else {
            return Ok(None);
        };
        self.next = ChildIter::advance(
            py,
            current.bind(py).cast::<Element>()?.get(),
            self.forward,
            &self.specs,
        )?;
        Ok(Some(current))
    }
}

impl ChildIter {
    /// The sibling after (or before) `from` that matches `specs`, found and pinned in one entry.
    fn scan(
        doc: &Document,
        from: NodeId,
        forward: bool,
        specs: &Option<Vec<TagSpec>>,
    ) -> Result<Option<NodeId>> {
        let mut cur = from;
        loop {
            let next = if forward {
                doc.next_sibling(cur)?
            } else {
                doc.prev_sibling(cur)?
            };
            match next {
                None => return Ok(None),
                Some(c) if tag_matches(doc, c, specs)? => return Ok(Some(c)),
                Some(c) => cur = c,
            }
        }
    }

    fn advance(
        py: Python<'_>,
        from: &Element,
        forward: bool,
        specs: &Option<Vec<TagSpec>>,
    ) -> PyResult<Option<Py<PyAny>>> {
        let specs = specs.clone();
        Ok(from
            .read_plain_wrap_opt(py, move |doc, n| ChildIter::scan(doc, n, forward, &specs))?
            .map(Bound::unbind))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, iterator)]
impl ChildIter {}

// ----------------------------------------------------------------------------- attrib

#[kit::pyclass(name = "_Attrib", module = "rusty_pptx.oxml.xmlchemy", frozen)]
struct Attrib {
    element: Py<Element>,
}

impl Attrib {
    fn el<'a>(&'a self, py: Python<'a>) -> &'a Element {
        self.element.bind(py).get()
    }

    fn pairs(&self, py: Python<'_>) -> PyResult<Vec<(String, String)>> {
        self.el(py).read(py, |doc, n| {
            Ok(doc
                .attrs(n)?
                .iter()
                .map(|a| (listed_name(a), a.value.as_str().to_owned()))
                .collect())
        })
    }

    fn as_dict<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let d = PyDict::new(py);
        for (k, v) in self.pairs(py)? {
            d.set_item(k, v)?;
        }
        Ok(d)
    }
}

/// An attribute's key as lxml lists it. A prefix a DTD binds to the empty namespace
/// (`xmlns:q=""`) is part of the name in the tree, and lxml shows it as `{}local`.
fn listed_name(a: &rusty_pptx_core::xml::Attr) -> String {
    let clark = a.name.clark();
    match (a.name.ns(), clark.split_once(':')) {
        (None, Some((_, local))) => format!("{{}}{local}"),
        _ => clark,
    }
}

/// Attribute-name inputs in lxml's `_getNsTag`, including C-level QName text.
fn attr_text<'a>(key: &'a Bound<'_, PyAny>) -> PyResult<std::borrow::Cow<'a, str>> {
    if let Ok(text) = key.cast::<PyString>() {
        return str_text(text);
    }
    if !key.is_instance_of::<PyBytes>()
        && !key.is_instance_of::<PyByteArray>()
        && let Some(text) = etree_qname_text(key)?
    {
        return utf8(&text).map(std::borrow::Cow::Owned);
    }
    xml_bytes_or_text(key).map(std::borrow::Cow::Owned)
}

fn xml_bytes_or_text(value: &Bound<'_, PyAny>) -> PyResult<String> {
    if value.is_instance_of::<PyByteArray>()
        || (value.is_instance_of::<PyBytes>() && !value.is_exact_instance_of::<PyBytes>())
    {
        return utf8(&value.py().get_type::<PyBytes>().call1((value,))?);
    }
    utf8(value)
}

fn etree_qname_text<'py>(value: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = value.py();
    if let Ok(etree) = py.import("sys")?.getattr("modules")?.get_item("lxml.etree")
        && let Ok(qname) = etree.getattr("QName")
        && value.get_type().is_subclass(&qname)?
    {
        return qname
            .getattr("text")?
            .call_method1("__get__", (value,))
            .map(Some);
    }
    Ok(None)
}

/// The attribute a read asks for; `None` for a name no attribute can have.
fn attr_key(py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<Option<QName>> {
    let s = attr_text(key)?;
    QName::attribute_probe(&s).map_err(|e| to_py_err(py, e))
}

/// The attribute a write names.
fn new_attr_key(py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<QName> {
    let s = attr_text(key)?;
    match QName::attribute_from_clark(&s).map_err(|e| to_py_err(py, e))? {
        Ok(name) => Ok(name),
        Err(local) => {
            let repr = PyString::new(py, local).repr()?;
            Err(PyValueError::new_err(format!(
                "Invalid attribute name {repr}"
            )))
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl Attrib {
    fn __getitem__(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<String> {
        self.el(py)
            .attribute(py, key)?
            .ok_or_else(|| crate::key_error(key))
    }

    fn __setitem__(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        self.el(py).set_attribute(py, key, value)
    }

    fn __delitem__(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<()> {
        let removed = match attr_key(py, key)? {
            Some(q) => self
                .el(py)
                .write(py, move |doc, n| doc.remove_attr(n, &q))?,
            None => false,
        };
        if removed {
            Ok(())
        } else {
            Err(crate::key_error(key))
        }
    }

    fn __contains__(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        Ok(self.el(py).attribute(py, key)?.is_some())
    }

    #[native_upstream]
    fn __len__(&self, py: Python<'_>) -> PyResult<usize> {
        self.el(py).read_plain(py, |doc, n| Ok(doc.attrs(n)?.len()))
    }

    fn __iter__(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let keys: Vec<String> = self.pairs(py)?.into_iter().map(|(k, _)| k).collect();
        Ok(PyList::new(py, keys)?.call_method0("__iter__")?.unbind())
    }

    #[pyo3(signature = (key, default=None))]
    fn get(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        default: Option<Py<PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        self.el(py).get(py, key, default)
    }

    fn keys(&self, py: Python<'_>) -> PyResult<Vec<String>> {
        Ok(self.pairs(py)?.into_iter().map(|(k, _)| k).collect())
    }

    fn values(&self, py: Python<'_>) -> PyResult<Vec<String>> {
        Ok(self.pairs(py)?.into_iter().map(|(_, v)| v).collect())
    }

    fn items(&self, py: Python<'_>) -> PyResult<Vec<(String, String)>> {
        self.pairs(py)
    }

    #[pyo3(signature = (key, *default))]
    fn pop(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        default: &Bound<'_, PyTuple>,
    ) -> PyResult<Py<PyAny>> {
        if default.len() > 1 {
            return Err(PyTypeError::new_err(format!(
                "pop expected at most 2 arguments, got {}",
                default.len() + 1
            )));
        }
        let old = match attr_key(py, key)? {
            Some(q) => self.el(py).write(py, move |doc, n| {
                let old = doc.attr(n, &q)?.map(str::to_owned);
                if old.is_some() {
                    doc.remove_attr(n, &q)?;
                }
                Ok(old)
            })?,
            None => None,
        };
        match (old, default.get_item(0)) {
            (Some(v), _) => Ok(PyString::new(py, &v).into_any().unbind()),
            (None, Ok(d)) => Ok(d.unbind()),
            (None, Err(_)) => Err(crate::key_error(key)),
        }
    }

    #[pyo3(signature = (sequence=None, **kwargs))]
    fn update(
        &self,
        py: Python<'_>,
        sequence: Option<&Bound<'_, PyAny>>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        if let Some(seq) = sequence {
            if let Ok(a) = seq.cast::<Attrib>() {
                for (k, v) in a.get().as_dict(py)?.iter() {
                    self.el(py).set_attribute(py, &k, &v)?;
                }
            } else if let Ok(d) = seq.cast::<PyDict>() {
                for (k, v) in d.iter() {
                    self.el(py).set_attribute(py, &k, &v)?;
                }
            } else {
                for item in crate::kit::iter::interruptible(seq)? {
                    let (k, v) = lxml_unpack2(&item?)?;
                    self.el(py).set_attribute(py, &k, &v)?;
                }
            }
        }
        if let Some(kw) = kwargs {
            for (k, v) in kw.iter() {
                self.el(py).set_attribute(py, &k, &v)?;
            }
        }
        Ok(())
    }

    fn clear(&self, py: Python<'_>) -> PyResult<()> {
        self.el(py).write(py, |doc, n| {
            let names: Vec<QName> = doc.attrs(n)?.iter().map(|a| a.name.clone()).collect();
            for q in names {
                doc.remove_attr(n, &q)?;
            }
            Ok(())
        })
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        self.as_dict(py)?.repr()?.extract()
    }

    fn __bool__(&self, py: Python<'_>) -> PyResult<bool> {
        Ok(self.__len__(py)? > 0)
    }

    fn __richcmp__(
        &self,
        py: Python<'_>,
        other: &Bound<'_, PyAny>,
        op: pyo3::basic::CompareOp,
    ) -> PyResult<Py<PyAny>> {
        use pyo3::basic::CompareOp::{Eq, Ne};
        if !matches!(op, Eq | Ne) {
            return Ok(py.NotImplemented());
        }
        let mine = self.as_dict(py)?;
        let theirs: Bound<'_, PyAny> = match other.cast::<Attrib>() {
            Ok(a) => a.get().as_dict(py)?.into_any(),
            Err(_) => other.clone(),
        };
        Ok(mine.rich_compare(theirs, op)?.unbind())
    }
}

// ----------------------------------------------------------------------------- element methods

impl Element {
    fn attribute(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        match attr_key(py, key)? {
            Some(q) => self.read_plain(py, move |doc, n| Ok(doc.attr(n, &q)?.map(str::to_owned))),
            None => Ok(None),
        }
    }

    fn get(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        default: Option<Py<PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        Ok(match self.attribute(py, key)? {
            Some(v) => PyString::new(py, &v).into_any().unbind(),
            None => default.unwrap_or_else(|| py.None()),
        })
    }

    fn set_attribute(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let q = new_attr_key(py, key)?;
        if !value.is_instance_of::<PyString>()
            && !value.is_instance_of::<PyBytes>()
            && !value.is_instance_of::<PyByteArray>()
            && let Some(text) = etree_qname_text(value)?
        {
            let value = QName::try_from_clark(&utf8(&text)?).map_err(|e| to_py_err(py, e))?;
            return self.write(py, move |doc, n| doc.set_qname_attr(n, q, value));
        }
        let value = xml_bytes_or_text(value)?;
        self.write(py, move |doc, n| doc.set_attr(n, q, &value))
    }
}

const NOT_A_CHILD: &str = "Element is not a child of this node.";

fn warn_truth(py: Python<'_>) -> PyResult<()> {
    let category = py.get_type::<pyo3::exceptions::PyFutureWarning>();
    PyErr::warn(
        py,
        category.as_any(),
        c"Truth-testing of elements was a source of confusion and will always return True in future versions. Use specific 'len(elem)' or 'elem is not None' test instead.",
        1,
    )
}

fn arg_error(name: &str, class: &str, msg: String, py: Python<'_>) -> PyErr {
    let qual = if py.version_info() >= (3, 10) {
        format!("{class}.{name}")
    } else {
        name.to_owned()
    };
    PyTypeError::new_err(format!("{qual}() {msg}"))
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl Element {
    #[new]
    #[allow(unused_variables)]
    #[classmethod]
    #[frameless]
    #[pyo3(signature = (*args, **kwargs))]
    fn py_new(
        cls: &Bound<'_, PyType>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Self> {
        Element::blank(cls.py())
    }

    // lxml's stock initializer is a Cython no-op without a Python frame.
    #[frameless]
    fn _init(&self) {}

    #[getter]
    #[hit(Self::tag_at_hand)]
    fn tag(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        Self::require_bound(slf)?;
        let py = slf.py();
        let tag = slf.get().read_plain(py, |doc, n| {
            Ok(match doc.kind(n)? {
                NodeKind::Element => {
                    let name = doc.name(n)?;
                    match name.static_key() {
                        Some(key) => Ok((Some(key), String::new())),
                        None => Ok((None, name.clark())),
                    }
                }
                NodeKind::Comment => Err("Comment"),
                NodeKind::Pi => Err("ProcessingInstruction"),
                NodeKind::Entity => Err("Entity"),
            })
        })?;
        match tag {
            Ok((key, dynamic)) => {
                let text = match key {
                    Some(key) => vocabulary_tag(py, key),
                    None => PyString::new(py, &dynamic).into_any().unbind(),
                };
                slf.get().set_tag_cache(py, Some(&text));
                Ok(text)
            }
            Err(factory) => Ok(py.import("rusty_pptx._native")?.getattr(factory)?.unbind()),
        }
    }

    #[setter]
    fn set_tag(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        Self::require_bound(slf)?;
        let py = slf.py();
        let element = slf
            .get()
            .read_plain(py, |doc, n| Ok(doc.kind(n)? == NodeKind::Element))?;
        let (text, kept) = if element {
            tag_value(value)?
        } else {
            (String::new(), value.clone())
        };
        slf.get().write(py, move |doc, n| doc.rename(n, &text))?;
        // lxml answers the object it was given until the proxy goes; a subclass instance (which
        // may reach the element) is answered as its plain equal, so the cache holds no cycle.
        slf.get().set_tag_cache(py, Some(&kept.unbind()));
        Ok(())
    }

    /// lxml's `.text`, except on the classes whose `text` upstream writes by hand (a run, a field,
    /// a line break, a paragraph): there it is that member.
    #[getter]
    fn text(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        Self::require_bound(slf)?;
        let py = slf.py();
        let own = slf.get().read_plain(py, |doc, n| {
            if doc.kind(n)? == NodeKind::Element && has_hand_text(doc.name(n)?) {
                return Ok(None);
            }
            Ok(Some(doc.text(n)?.map(str::to_owned)))
        })?;
        match own {
            Some(t) => Ok(str_opt(py, t.as_deref())),
            None if is_plain(slf) => {
                let t = slf
                    .get()
                    .read_plain(py, |doc, n| Ok(doc.text(n)?.map(str::to_owned)))?;
                Ok(str_opt(py, t.as_deref()))
            }
            None => Ok(crate::oxml_shapes::engine_call(slf, "text")?.unbind()),
        }
    }

    #[setter]
    fn set_text(&self, py: Python<'_>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        // An element's text is removed before the new value is converted; a comment's or
        // processing instruction's content is converted first, and `None` makes it empty.
        let element = self.read_plain(py, |doc, n| Ok(doc.kind(n)? == NodeKind::Element))?;
        let v = match opt_utf8(value) {
            Ok(v) => v,
            Err(error) => {
                if element {
                    self.write(py, |doc, n| doc.set_text(n, None))?;
                }
                return Err(error);
            }
        };
        let v = if v.is_none() && !element {
            Some(String::new())
        } else {
            v
        };
        self.write(py, move |doc, n| doc.set_text(n, v.as_deref()))
    }

    #[getter]
    fn tail(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let t = self.read_plain(py, |doc, n| Ok(doc.tail(n)?.map(str::to_owned)))?;
        Ok(str_opt(py, t.as_deref()))
    }

    #[setter]
    fn set_tail(&self, py: Python<'_>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let v = match opt_utf8(value) {
            Ok(v) => v,
            Err(error) => {
                self.write(py, |doc, n| doc.set_tail(n, None))?;
                return Err(error);
            }
        };
        self.write(py, move |doc, n| doc.set_tail(n, v.as_deref()))
    }

    #[getter]
    fn attrib(slf: &Bound<'_, Self>) -> Attrib {
        Attrib {
            element: slf.clone().unbind(),
        }
    }

    #[getter]
    fn prefix(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let p = self.read(py, |doc, n| {
            Ok(match doc.kind(n)? {
                NodeKind::Element => doc.prefix(n)?.map(|a| a.as_str().to_owned()),
                _ => None,
            })
        })?;
        Ok(str_opt(py, p.as_deref()))
    }

    #[getter]
    fn nsmap<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let pairs: Vec<(Option<String>, String)> = self.read(py, |doc, n| {
            Ok(doc
                .nsmap_lxml(n)?
                .into_iter()
                .map(|(p, u)| (p.map(|a| a.as_str().to_owned()), u.as_str().to_owned()))
                .collect())
        })?;
        let d = PyDict::new(py);
        for (p, u) in pairs {
            d.set_item(p, u)?;
        }
        Ok(d)
    }

    #[pyo3(name = "get", signature = (*args, **kwargs))]
    #[cython_signature("($self, /, key, default=None)")]
    fn get_attr(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let positional = args.len();
        if positional > 2 {
            return Err(PyTypeError::new_err(format!(
                "get() takes at most 2 positional arguments ({positional} given)"
            )));
        }
        let mut args = args.iter();
        let mut key = args.next();
        let mut default = args.next();
        if let Some(kwargs) = kwargs {
            for (name, value) in kwargs.iter() {
                let name = name.cast::<PyString>()?.to_cow()?;
                let slot = match name.as_ref() {
                    "key" => &mut key,
                    "default" => &mut default,
                    _ => {
                        return Err(PyTypeError::new_err(format!(
                            "get() got an unexpected keyword argument '{name}'"
                        )));
                    }
                };
                if slot.replace(value).is_some() {
                    return Err(PyTypeError::new_err(format!(
                        "get() got multiple values for keyword argument '{name}'"
                    )));
                }
            }
        }
        let key = key.ok_or_else(|| {
            PyTypeError::new_err("get() takes at least 1 positional argument (0 given)")
        })?;
        Self::require_bound(slf)?;
        slf.get().get(slf.py(), &key, default.map(Bound::unbind))
    }

    fn set(
        &self,
        py: Python<'_>,
        key: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        self.set_attribute(py, key, value)
    }

    fn keys(&self, py: Python<'_>) -> PyResult<Vec<String>> {
        self.read(py, |doc, n| {
            Ok(doc.attrs(n)?.iter().map(listed_name).collect())
        })
    }

    fn values(&self, py: Python<'_>) -> PyResult<Vec<String>> {
        self.read(py, |doc, n| {
            Ok(doc
                .attrs(n)?
                .iter()
                .map(|a| a.value.as_str().to_owned())
                .collect())
        })
    }

    fn items(&self, py: Python<'_>) -> PyResult<Vec<(String, String)>> {
        self.read(py, |doc, n| {
            Ok(doc
                .attrs(n)?
                .iter()
                .map(|a| (listed_name(a), a.value.as_str().to_owned()))
                .collect())
        })
    }

    #[native_upstream]
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        Self::require_bound(slf)?;
        slf.get().read_plain(slf.py(), |doc, n| doc.child_count(n))
    }

    fn __bool__(slf: &Bound<'_, Self>) -> PyResult<bool> {
        warn_truth(slf.py())?;
        Ok(Self::__len__(slf)? > 0)
    }

    fn __getitem__(slf: &Bound<'_, Self>, key: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let me = slf.get();
        if let Ok(slice) = key.cast::<PySlice>() {
            let empty = me.read_plain(py, |doc, n| Ok(doc.child_count(n)? == 0))?;
            let s = slice_of(slice, empty)?;
            if s.step == Some(0) {
                if empty {
                    return Ok(PyList::empty(py).into_any().unbind());
                }
                return Err(PyValueError::new_err("slice step cannot be zero"));
            }
            let (loc, nodes) = me.read_plain_at(py, move |doc, n| doc.slice_children(n, s))?;
            return Ok(wrap_list(py, &loc, nodes)?.into_any().unbind());
        }
        let i = int_index(key)?;
        match me.read_plain_wrap_opt(py, move |doc, n| doc.child_at(n, i))? {
            Some(c) => Ok(c.unbind()),
            None => Err(PyIndexError::new_err("list index out of range")),
        }
    }

    fn __setitem__(
        slf: &Bound<'_, Self>,
        key: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let me = slf.get();
        if let Ok(slice) = key.cast::<PySlice>() {
            let empty = me.read_plain(py, |doc, n| Ok(doc.child_count(n)? == 0))?;
            let s = slice_of(slice, empty)?;
            if s.step == Some(0) {
                if value.is_none() {
                    return Err(PyValueError::new_err("cannot assign None"));
                }
                if me.read_plain(py, |doc, n| Ok(doc.child_count(n)? == 0))? {
                    return Err(pyo3::exceptions::PyAssertionError::new_err(0));
                }
                return Err(PyValueError::new_err("slice step cannot be zero"));
            }
            if value.is_none() {
                return Err(PyValueError::new_err("cannot assign None"));
            }
            let values = crate::kit::iter::interruptible(value)?.collect::<PyResult<Vec<_>>>()?;
            let count = values.len();
            me.read(py, move |doc, n| doc.check_slice_assign(n, s, count))?;
            let mut valid_count = 0;
            let mut invalid = None;
            for item in &values {
                match item.cast::<Element>() {
                    Ok(_) => valid_count += 1,
                    Err(_) => {
                        invalid = Some(if item.is_none() {
                            pyo3::exceptions::PyAssertionError::new_err("Node must not be None")
                        } else {
                            PyTypeError::new_err(format!(
                                "Cannot convert {} to lxml.etree._Element",
                                type_name(item)
                            ))
                        });
                        break;
                    }
                }
            }
            let items = &values[..valid_count];
            let pins: Vec<&PinGuard> = items
                .iter()
                .map(|el| el.cast::<Element>().map(|el| &el.get().pin))
                .collect::<std::result::Result<_, _>>()?;
            settled(py, |last| {
                let mut nodes = Vec::with_capacity(valid_count);
                for el in items {
                    let el = el.cast::<Element>()?;
                    nodes.push(adopt_detached(py, me, el.get())?);
                }
                let pins = &pins;
                me.write(py, move |doc, n| {
                    let kept = nodes.iter().zip(pins).all(|(&node, pin)| {
                        kit::pins::locked(pin) == node && doc.kind(node).is_ok()
                    });
                    if !last && !kept {
                        return Ok(None);
                    }
                    doc.replace_slice_partial(n, s, &nodes, count).map(Some)
                })
            })?;
            return match invalid {
                Some(e) => Err(e),
                None => Ok(()),
            };
        }
        let i = int_index(key)?;
        let el = value.cast::<Element>().map_err(|_| {
            PyTypeError::new_err(format!(
                "Cannot convert {} to lxml.etree._Element",
                type_name(value)
            ))
        })?;
        let present = me.read(py, move |doc, n| {
            if doc.kind(n)? != NodeKind::Element {
                return Err(Error::Type(
                    "this element does not have children or attributes".into(),
                ));
            }
            Ok(doc.child_at(n, i)?.is_some())
        })?;
        if !present {
            return Err(PyIndexError::new_err("list index out of range"));
        }
        place_child(py, me, el.get(), How::SetChild(i))
    }

    fn __delitem__(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<()> {
        if let Ok(slice) = key.cast::<PySlice>() {
            let empty = self.read_plain(py, |doc, n| Ok(doc.child_count(n)? == 0))?;
            let s = slice_of(slice, empty)?;
            if s.step == Some(0) {
                if empty {
                    return Ok(());
                }
                return Err(PyValueError::new_err("slice step cannot be zero"));
            }
            return self.write(py, move |doc, n| doc.delete_slice(n, s));
        }
        let i = int_index(key)?;
        match self.write(py, move |doc, n| doc.delete_child(n, i)) {
            Err(e) if e.is_instance_of::<PyIndexError>(py) => {
                // SAFETY: `key` is live; `PyObject_Format` with no spec is `format(key, "")`, as an
                // f-string takes it, and returns a new str reference or null with the error set;
                // `PyUnicode_Concat` joins two str objects without calling a reflected operator.
                let text = unsafe {
                    let shown = Bound::from_owned_ptr_or_err(
                        py,
                        pyo3::ffi::PyObject_Format(key.as_ptr(), std::ptr::null_mut()),
                    )?;
                    let head = PyString::new(py, "index out of range: ");
                    Bound::from_owned_ptr_or_err(
                        py,
                        pyo3::ffi::PyUnicode_Concat(head.as_ptr(), shown.as_ptr()),
                    )?
                };
                Err(PyIndexError::new_err(text.unbind()))
            }
            other => other,
        }
    }

    fn __contains__(&self, py: Python<'_>, item: &Bound<'_, PyAny>) -> PyResult<bool> {
        let Ok(el) = item.cast::<Element>() else {
            return Ok(false);
        };
        let child = &el.get().pin;
        // A node of another document has no parent here.
        self.read(py, move |doc, n| {
            Ok(doc.parent(kit::pins::locked(child)).ok().flatten() == Some(n))
        })
    }

    fn __iter__(slf: &Bound<'_, Self>) -> PyResult<ChildIter> {
        iterchildren(slf, None, false)
    }

    fn __reversed__(slf: &Bound<'_, Self>) -> PyResult<ChildIter> {
        iterchildren(slf, None, true)
    }

    #[pyo3(signature = (tag=None, *tags, reversed=false))]
    fn iterchildren(
        slf: &Bound<'_, Self>,
        tag: Option<&Bound<'_, PyAny>>,
        tags: &Bound<'_, PyTuple>,
        reversed: bool,
    ) -> PyResult<ChildIter> {
        let py = slf.py();
        let specs = match tag_specs(
            &tag.cloned().unwrap_or_else(|| py.None().into_bound(py)),
            tags,
        ) {
            Ok(specs) => specs,
            Err(error) => {
                // lxml matches tags only against a child that exists: an empty element answers
                // with nothing whatever the tags were. The check costs a lock entry only here.
                if slf
                    .get()
                    .read_plain(py, |doc, n| Ok(doc.child_count(n)? == 0))?
                {
                    return Ok(ChildIter {
                        core: IterCore::new(ChildWalk {
                            next: None,
                            forward: !reversed,
                            specs: None,
                        }),
                    });
                }
                return Err(error);
            }
        };
        iterchildren(slf, specs, reversed)
    }

    #[pyo3(signature = (tag=None, *tags))]
    fn iter<'py>(
        slf: &Bound<'py, Self>,
        tag: Option<&Bound<'py, PyAny>>,
        tags: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let specs = tag_specs(
            &tag.cloned().unwrap_or_else(|| py.None().into_bound(py)),
            tags,
        )?;
        Ok(kit::new(py, DepthIter::new(py, slf, specs)?)?.into_any())
    }

    #[pyo3(signature = (tag=None, *tags))]
    fn iterancestors<'py>(
        slf: &Bound<'py, Self>,
        tag: Option<&Bound<'py, PyAny>>,
        tags: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        slf.get().require_initialized()?;
        let specs = tag_specs(
            &tag.cloned().unwrap_or_else(|| py.None().into_bound(py)),
            tags,
        )?;
        Ok(kit::new(py, AncestorIter::new(slf, specs))?.into_any())
    }

    #[pyo3(signature = (tag=None, *tags, with_tail=true))]
    fn itertext<'py>(
        slf: &Bound<'py, Self>,
        tag: Option<&Bound<'py, PyAny>>,
        tags: &Bound<'py, PyTuple>,
        with_tail: bool,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let specs = tag_specs(
            &tag.cloned().unwrap_or_else(|| py.None().into_bound(py)),
            tags,
        )?;
        Ok(kit::new(py, TextIter::new(py, slf, specs, with_tail)?)?.into_any())
    }

    fn getparent<'py>(&self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        if !self.registered.initialized() {
            return Ok(None);
        }
        let (loc, found) = self.read_plain_at(py, |doc, n| {
            let Some(parent) = doc.parent(n)? else {
                return Ok(None);
            };
            let alias = doc.constructor_parent_alias(parent);
            let (pin, reused) = doc.pin_reuse(parent)?;
            Ok(Some((pin, reused, alias)))
        })?;
        let Some((pin, reused, alias)) = found else {
            return Ok(None);
        };
        Ok(Some(wrap_from_pin_with_alias(py, loc, pin, reused, alias)?))
    }

    fn getroottree<'py>(
        slf: &Bound<'py, Self>,
    ) -> PyResult<Bound<'py, crate::element_tree::ElementTree>> {
        crate::element_tree::tree_of(slf)
    }

    fn getnext<'py>(&self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        self.read_plain_wrap_opt(py, |doc, n| doc.next_sibling(n))
    }

    fn getprevious<'py>(&self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        self.read_plain_wrap_opt(py, |doc, n| doc.prev_sibling(n))
    }

    fn append(&self, py: Python<'_>, element: &Bound<'_, PyAny>) -> PyResult<()> {
        let child = element_arg(element, "element")?;
        place_child(py, self, child.get(), How::Append)
    }

    fn extend(&self, py: Python<'_>, elements: &Bound<'_, PyAny>) -> PyResult<()> {
        for item in crate::kit::iter::interruptible(elements)? {
            let item = item?;
            if item.is_none() {
                return Err(PyTypeError::new_err("Node must not be None"));
            }
            let child = item.cast::<Element>().map_err(|_| {
                PyTypeError::new_err(format!(
                    "Cannot convert {} to lxml.etree._Element",
                    type_name(&item)
                ))
            })?;
            place_child(py, self, child.get(), How::Append)?;
        }
        Ok(())
    }

    fn insert(
        &self,
        py: Python<'_>,
        index: &Bound<'_, PyAny>,
        element: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let i = match int_index(index) {
            Ok(i) => i,
            Err(e) if e.is_instance_of::<PyTypeError>(py) => {
                if index.is_instance_of::<pyo3::types::PyFloat>() {
                    int_index(&index.call_method0("__int__")?)?
                } else {
                    return Err(incorrect_type("index", "int", index));
                }
            }
            Err(e) => return Err(e),
        };
        let child = element_arg(element, "element")?;
        place_child(py, self, child.get(), How::Insert(i))
    }

    fn addnext(&self, py: Python<'_>, element: &Bound<'_, PyAny>) -> PyResult<()> {
        let child = element_arg(element, "element")?;
        place_child(py, self, child.get(), How::Next)
    }

    fn addprevious(&self, py: Python<'_>, element: &Bound<'_, PyAny>) -> PyResult<()> {
        let child = element_arg(element, "element")?;
        place_child(py, self, child.get(), How::Prev)
    }

    fn remove(&self, py: Python<'_>, element: &Bound<'_, PyAny>) -> PyResult<()> {
        let child = element_arg(element, "element")?;
        let child = &child.get().pin;
        self.write(py, move |doc, n| {
            let c = kit::pins::locked(child);
            if doc.parent(c).ok().flatten() != Some(n) {
                return Err(Error::Value(NOT_A_CHILD.into()));
            }
            doc.remove(c)
        })
    }

    fn replace(
        &self,
        py: Python<'_>,
        old_element: &Bound<'_, PyAny>,
        new_element: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let old = element_arg(old_element, "old_element")?;
        let new = element_arg(new_element, "new_element")?;
        let old = &old.get().pin;
        let (home, (out, moved)) = with_pair(py, self, new.get(), move |docs, t, c, home| {
            let o = kit::pins::locked(old);
            let not_a_child = || Error::Value(NOT_A_CHILD.into());
            match docs {
                Docs::One(doc) => {
                    doc.kind(o).map_err(|_| not_a_child())?;
                    Ok((doc.replace(t, o, c), Vec::new()))
                }
                Docs::Two {
                    dst,
                    src,
                    scratch_src,
                } => {
                    if dst.parent(o).ok().flatten() != Some(t) {
                        return Err(not_a_child());
                    }
                    let moved = cross_op(dst, src, scratch_src, How::Prev, o, c, home)?;
                    Ok((dst.remove(o), moved))
                }
            }
        })?;
        relocate(py, &home, moved);
        out.map_err(|e| to_py_err(py, e))
    }

    #[pyo3(signature = (child, start=None, stop=None))]
    fn index(
        &self,
        py: Python<'_>,
        child: &Bound<'_, PyAny>,
        start: Option<&Bound<'_, PyAny>>,
        stop: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<usize> {
        let bound = |v: Option<&Bound<'_, PyAny>>,
                     name: &str|
         -> PyResult<Option<Bound<'_, PyAny>>> {
            let Some(value) = v.filter(|v| !v.is_none()) else {
                return Ok(None);
            };
            // SAFETY: value is live; PyNumber_Check does not take ownership.
            if unsafe { pyo3::ffi::PyNumber_Check(value.as_ptr()) } == 0 {
                return Err(PyTypeError::new_err(format!(
                    "Argument '{name}' has incorrect type (expected int, got {})",
                    type_name(value)
                )));
            }
            // SAFETY: value is live; PyNumber_Long returns a new reference or sets an error.
            unsafe {
                Bound::from_owned_ptr_or_err(py, pyo3::ffi::PyNumber_Long(value.as_ptr())).map(Some)
            }
        };
        let (start, stop) = (bound(start, "start")?, bound(stop, "stop")?);
        let child = element_arg(child, "child")?;
        let child = &child.get().pin;
        let (position, len) = self.read(py, move |doc, n| {
            let c = kit::pins::locked(child);
            let position = doc
                .children(n)?
                .position(|k| k == c)
                .ok_or_else(|| Error::Value(NOT_A_CHILD.into()))?;
            Ok((position, doc.child_count(n)? as isize))
        })?;
        let narrow = |integer: Bound<'_, PyAny>| {
            // SAFETY: integer is a live Python int; -1 is an error only when one is set.
            let index = unsafe { pyo3::ffi::PyLong_AsSsize_t(integer.as_ptr()) };
            if index == -1 && unsafe { !pyo3::ffi::PyErr_Occurred().is_null() } {
                return Err(PyErr::fetch(py));
            }
            Ok(index)
        };
        let norm = |v: isize| if v < 0 { (v + len).max(0) } else { v.min(len) };
        let lo = start.map(narrow).transpose()?.map_or(0, norm);
        let hi = stop.map(narrow).transpose()?.map_or(len, norm);
        if (lo..hi).contains(&(position as isize)) {
            Ok(position)
        } else {
            Err(PyValueError::new_err("list.index(x): x not in slice"))
        }
    }

    #[pyo3(signature = (keep_tail=false))]
    fn clear(&self, py: Python<'_>, keep_tail: bool) -> PyResult<()> {
        self.write(py, move |doc, n| doc.clear(n, keep_tail))
    }

    #[pyo3(signature = (path, namespaces=None))]
    fn find<'py>(
        &self,
        py: Python<'py>,
        path: &Bound<'py, PyAny>,
        namespaces: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        let path = path_str(path)?;
        let ns = path_namespaces(namespaces)?;
        prepare_element_path(py, &path, &ns)?;
        self.read_wrap_opt(py, move |doc, n| {
            let pairs = ns_refs(&ns);
            elementpath::find(doc, n, &path, pairs.as_deref())
        })
    }

    #[pyo3(signature = (path, namespaces=None))]
    fn findall<'py>(
        &self,
        py: Python<'py>,
        path: &Bound<'py, PyAny>,
        namespaces: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Bound<'py, PyList>> {
        let path = path_str(path)?;
        let ns = path_namespaces(namespaces)?;
        prepare_element_path(py, &path, &ns)?;
        let found = self.read(py, move |doc, n| {
            let pairs = ns_refs(&ns);
            elementpath::findall(doc, n, &path, pairs.as_deref())
        })?;
        wrap_list(py, &self.loc(), found)
    }

    #[pyo3(signature = (path, namespaces=None))]
    fn iterfind<'py>(
        slf: &Bound<'py, Self>,
        path: &Bound<'py, PyAny>,
        namespaces: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let path = path_str(path)?;
        let ns = path_namespaces(namespaces)?;
        prepare_element_path(py, &path, &ns)?;
        let steps = slf.get().read(py, move |_, _| {
            let pairs = ns_refs(&ns);
            elementpath::build(&path, pairs.as_deref())
        })?;
        Ok(kit::new(py, crate::element_iter::path_iter(slf, steps)?)?.into_any())
    }

    #[pyo3(signature = (path, default=None, namespaces=None))]
    fn findtext(
        &self,
        py: Python<'_>,
        path: &Bound<'_, PyAny>,
        default: Option<Py<PyAny>>,
        namespaces: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let path = path_str(path)?;
        let ns = path_namespaces(namespaces)?;
        prepare_element_path(py, &path, &ns)?;
        let found = self.read(py, move |doc, n| {
            let pairs = ns_refs(&ns);
            elementpath::findtext(doc, n, &path, pairs.as_deref())
        })?;
        Ok(match found {
            Some(t) => PyString::new(py, &t).into_any().unbind(),
            None => default.unwrap_or_else(|| py.None()),
        })
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn xpath(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        Self::require_bound(slf)?;
        let py = slf.py();
        let (expr, ns, smart) = lxml_xpath_args(py, args, kwargs)?;
        Ok(evaluate_xpath(slf.get(), py, expr, ns, false, smart)?.unbind())
    }

    fn __deepcopy__(&self, py: Python<'_>, _memo: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        self.copy_node(py)
    }

    fn __copy__(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        self.copy_node(py)
    }

    fn __repr__(slf: &Bound<'_, Self>) -> PyResult<String> {
        let py = slf.py();
        let addr = slf.as_ptr() as usize;
        let plain = is_plain(slf);
        let class_name = slf.get_type().name()?.to_cow()?.into_owned();
        slf.get().read(py, move |doc, n| {
            Ok(match doc.kind(n)? {
                NodeKind::Comment => format!("<!--{}-->", doc.text(n)?.unwrap_or("")),
                NodeKind::Pi => {
                    let target = doc.name(n)?.local();
                    match doc.text(n)? {
                        Some(d) => format!("<?{} {d}?>", target.as_str()),
                        None => format!("<?{}?>", target.as_str()),
                    }
                }
                NodeKind::Entity => format!("&{};", doc.name(n)?.local().as_str()),
                NodeKind::Element => match if plain {
                    None
                } else {
                    Some(class_name.as_str())
                } {
                    Some(class) => {
                        let q = doc.name(n)?;
                        let nsptag = q
                            .ns()
                            .and_then(|ns| prefix_for_uri(ns.uri()))
                            .map(|p| format!("{p}:{}", q.local().as_str()))
                            .unwrap_or_default();
                        format!("<{class} '<{nsptag}>' at {addr:#x}>")
                    }
                    None => format!("<Element {} at {addr:#x}>", doc.name(n)?.clark()),
                },
            })
        })
    }

    fn __setattr__(slf: &Bound<'_, Self>, name: &str, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let me = slf.get();
        if !me.registered.initialized() {
            let key = PyString::new(py, name);
            // SAFETY: all arguments are live, and this runs without a package lock.
            let rc = unsafe {
                pyo3::ffi::PyObject_GenericSetAttr(slf.as_ptr(), key.as_ptr(), value.as_ptr())
            };
            return if rc == 0 {
                Ok(())
            } else {
                Err(PyErr::fetch(py))
            };
        }
        let plain = is_plain(slf);
        let (kind, class_id) = me.read(py, |doc, n| {
            let class = if plain {
                None
            } else {
                engine::class_of(doc, n)?
            };
            Ok((class.and_then(|c| generated_member(c, name)), class))
        })?;
        let class = class_id.map(|c| CLASSES[c].name);
        if let Some(c) = class
            && kind.is_none()
        {
            match crate::oxml_hand::lookup(c, name) {
                Some(crate::oxml_hand::Hand::Prop(_)) => {
                    return Err(crate::slide::read_only_named(py, c, name));
                }
                Some(crate::oxml_hand::Hand::Settable(_, set)) => return set(slf, value),
                Some(crate::oxml_hand::Hand::Engine { settable: false }) => {
                    return Err(crate::slide::read_only_named(py, c, name));
                }
                Some(crate::oxml_hand::Hand::Engine { settable: true }) => {
                    return crate::oxml_shapes::engine_set(slf, name, value);
                }
                _ => {}
            }
        }
        if let Some(Member::Child(getter)) = kind
            && let Some(c) = class
        {
            return Err(crate::slide::read_only_named(py, c, getter));
        }
        if kind != Some(Member::Prop) {
            if class.is_none() && is_plain(slf) && !has_data_descriptor(slf.as_any(), name)? {
                return Err(crate::errors::no_element_attribute(
                    py,
                    name,
                    Some(slf.as_any()),
                ));
            }
            let key = PyString::new(py, name);
            // SAFETY: the receiver, Unicode key and value are live Python objects.
            // No package lock is held while a descriptor may run.
            let rc = unsafe {
                pyo3::ffi::PyObject_GenericSetAttr(slf.as_ptr(), key.as_ptr(), value.as_ptr())
            };
            return if rc == 0 {
                Ok(())
            } else {
                Err(PyErr::fetch(py))
            };
        }
        set_member(slf, name, value, class_id)
    }

    fn __delattr__(slf: &Bound<'_, Self>, name: &str) -> PyResult<()> {
        let py = slf.py();
        let (kind, class, hand_text) = slf.get().read(py, |doc, n| {
            let class = engine::class_of(doc, n)?;
            Ok((
                class.and_then(|c| generated_member(c, name)),
                class.map(|c| CLASSES[c].name),
                name == "text" && doc.kind(n)? == NodeKind::Element && has_hand_text(doc.name(n)?),
            ))
        })?;
        if name == "text" && !hand_text {
            // lxml's own `text` has no deleter: only a class that writes `text` by hand
            // (a run, a field, a line break, a paragraph) answers differently.
            return Err(PyNotImplementedError::new_err("__del__"));
        }
        if let Some(class) = class {
            let attr = match kind {
                Some(Member::Prop) => Some(name),
                Some(Member::Child(getter)) => Some(getter),
                _ if matches!(
                    crate::oxml_hand::lookup(class, name),
                    Some(
                        crate::oxml_hand::Hand::Prop(_)
                            | crate::oxml_hand::Hand::Settable(_, _)
                            | crate::oxml_hand::Hand::Engine { .. }
                    )
                ) =>
                {
                    Some(name)
                }
                _ => None,
            };
            if let Some(attr) = attr {
                return Err(crate::errors::no_property_deleter(py, class, attr));
            }
        }
        if name == "tag" {
            // a comment's or processing instruction's `tag` has no setter and no deleter
            let element = slf
                .get()
                .read_plain(py, |doc, n| Ok(doc.kind(n)? == NodeKind::Element))?;
            if !element {
                slf.get().write(py, |doc, n| doc.rename(n, "x"))?;
            }
            return Err(PyNotImplementedError::new_err("__del__"));
        }
        if name == "tail" || (name == "text" && class.is_none()) {
            return Err(PyNotImplementedError::new_err("__del__"));
        }
        if class.is_none() && is_plain(slf) && !has_data_descriptor(slf.as_any(), name)? {
            return Err(crate::errors::no_element_attribute(
                py,
                name,
                Some(slf.as_any()),
            ));
        }
        let key = PyString::new(py, name);
        // SAFETY: the objects are live; a null value requests deletion and errors are fetched.
        let rc = unsafe {
            pyo3::ffi::PyObject_GenericSetAttr(slf.as_ptr(), key.as_ptr(), std::ptr::null_mut())
        };
        if rc == 0 {
            Ok(())
        } else {
            Err(PyErr::fetch(py))
        }
    }
}

/// `lxml.etree.ElementBase`: what a class that python-pptx registers for a tag derives from. Its
/// constructor makes a new element named after the class.
#[kit::pyclass(
    name = "ElementBase",
    module = "lxml.etree",
    extends = Element,
    subclass,
    frozen
)]
pub struct ElementBase;

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl ElementBase {
    #[new]
    #[allow(unused_variables)]
    #[classmethod]
    #[frameless]
    #[pyo3(signature = (*args, **kwargs))]
    fn py_new(
        cls: &Bound<'_, PyType>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<PyClassInitializer<Self>> {
        Ok(PyClassInitializer::from(Element::blank(cls.py())?).add_subclass(ElementBase))
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        base: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let slf: &Bound<'_, Element> = base.as_super();
        let py = slf.py();
        let name = slf.get_type().name()?.to_cow()?.into_owned();
        let qname = QName::try_from_clark(&name).map_err(|e| to_py_err(py, e))?;
        let nsmap = match kwargs {
            Some(values) => values.get_item("nsmap")?,
            None => None,
        };
        let mut namespaces = Vec::new();
        if let Some(nsmap) = nsmap.filter(|value| !value.is_none()) {
            for (prefix, uri) in oxml_nsmap_pairs(&nsmap)? {
                let uri = uri.ok_or_else(|| {
                    PyTypeError::new_err("Argument must be bytes or unicode, got 'NoneType'")
                })?;
                namespaces.push((prefix, uri));
            }
        }
        let attrs = PyDict::new(py);
        if let Some(kwargs) = kwargs {
            if let Some(attrib) = kwargs.get_item("attrib")?
                && !attrib.is_none()
            {
                let dict = attrib.cast::<PyDict>().map_err(|_| {
                    PyTypeError::new_err(format!(
                        "Invalid attribute dictionary: {}",
                        type_name(&attrib)
                    ))
                })?;
                attrs.update(dict.as_mapping())?;
            }
            for (key, value) in kwargs.iter() {
                if key.eq("attrib")? || key.eq("nsmap")? {
                    continue;
                }
                attrs.set_item(key, value)?;
            }
        }
        let mut attributes = Vec::with_capacity(attrs.len());
        for (key, value) in attrs.iter() {
            attributes.push((new_attr_key(py, &key)?, utf8(&value)?));
        }
        // Validate names, namespaces and values before replacing any existing contents.
        let mut sample = Document::parse(BODY_PLACEHOLDER).map_err(|e| to_py_err(py, e))?;
        let refs: Vec<(Option<&str>, &str)> = namespaces
            .iter()
            .map(|(prefix, uri)| (prefix.as_deref(), uri.as_str()))
            .collect();
        let sample_root = sample
            .create_with_nsmap(qname.clone(), &refs)
            .map_err(|e| to_py_err(py, e))?;
        for (key, value) in &attributes {
            sample
                .set_attr(sample_root, key.clone(), value)
                .map_err(|e| to_py_err(py, e))?;
        }
        let was_initialized = slf.get().registered.set_initialized(true);
        let parent_pin = slf.get().pin.clone();
        let reset = slf.get().write(py, move |doc, node| {
            let refs: Vec<(Option<&str>, &str)> = namespaces
                .iter()
                .map(|(prefix, uri)| (prefix.as_deref(), uri.as_str()))
                .collect();
            doc.reset_for_constructor(node, qname, &refs, &parent_pin)?;
            for (key, value) in attributes {
                doc.set_attr(node, key, &value)?;
            }
            Ok(())
        });
        if let Err(error) = reset {
            slf.get().registered.set_initialized(was_initialized);
            return Err(error);
        }
        slf.get().set_tag_cache(py, None);
        let (loc, node) = slf.get().here();
        let _ = registry::interned_new(py, node, || Ok(slf.clone()))?;
        drop(loc);
        call_registered_initializer(slf.as_any())?;
        let mut last: Option<Py<Element>> = None;
        for item in args.iter() {
            if let Ok(text) = item.cast::<PyString>() {
                let addition = text.to_cow()?.into_owned();
                if let Some(child) = &last {
                    child.bind(py).get().write(py, move |doc, node| {
                        let mut old = doc.tail(node)?.unwrap_or("").to_owned();
                        old.push_str(&addition);
                        doc.set_tail(node, Some(&old))
                    })?;
                } else {
                    slf.get().write(py, move |doc, node| {
                        let mut old = doc.text(node)?.unwrap_or("").to_owned();
                        old.push_str(&addition);
                        doc.set_text(node, Some(&old))
                    })?;
                }
            } else if item.cast::<PyBytes>().is_ok() {
                return Err(PyTypeError::new_err(
                    "can only concatenate str (not \"bytes\") to str",
                ));
            } else if let Ok(child) = item.cast::<Element>() {
                slf.get().append(py, &item)?;
                last = Some(child.clone().unbind());
            } else {
                return Err(PyTypeError::new_err(format!(
                    "Invalid child type: {}",
                    item.get_type().repr()?
                )));
            }
        }
        Ok(())
    }
}

/// `pptx.oxml.xmlchemy.BaseOxmlElement`: the helpers upstream adds to `lxml.etree.ElementBase` for
/// every class it registers. An element of a tag it registers no class for is a plain `_Element`
/// without them.
#[kit::pyclass(
    name = "BaseOxmlElement",
    module = "rusty_pptx.oxml.xmlchemy",
    extends = ElementBase,
    subclass,
    frozen
)]
pub struct BaseElement;

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl BaseElement {
    #[new]
    #[allow(unused_variables)]
    #[classmethod]
    #[frameless]
    #[pyo3(signature = (*args, **kwargs))]
    fn py_new(
        cls: &Bound<'_, PyType>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<PyClassInitializer<Self>> {
        Ok(PyClassInitializer::from(Element::blank(cls.py())?)
            .add_subclass(ElementBase)
            .add_subclass(BaseElement))
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn xpath(
        base: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let slf: &Bound<'_, Element> = base.as_super().as_super();
        Element::require_bound(slf)?;
        let py = slf.py();
        let me = slf.get();
        let (expr, ns, smart): (String, Option<UserNs>, bool) = {
            let keyword = match kwargs {
                Some(kwargs) => {
                    let named = kwargs.get_item("xpath_str")?;
                    if let Some(other) = kwargs
                        .keys()
                        .iter()
                        .find(|key| !key.eq("xpath_str").unwrap_or(false))
                    {
                        return Err(arg_error(
                            "xpath",
                            "BaseOxmlElement",
                            format!("got an unexpected keyword argument '{}'", other.str()?),
                            py,
                        ));
                    }
                    named
                }
                None => None,
            };
            match (args.len(), keyword) {
                (0, None) => {
                    return Err(arg_error(
                        "xpath",
                        "BaseOxmlElement",
                        "missing 1 required positional argument: 'xpath_str'".into(),
                        py,
                    ));
                }
                (0, Some(named)) => (utf8(&named)?, None, true),
                (1, None) => (utf8(&args.get_item(0)?)?, None, true),
                (1, Some(_)) => {
                    return Err(arg_error(
                        "xpath",
                        "BaseOxmlElement",
                        "got multiple values for argument 'xpath_str'".into(),
                        py,
                    ));
                }
                (n, _) => {
                    return Err(arg_error(
                        "xpath",
                        "BaseOxmlElement",
                        format!("takes 2 positional arguments but {} were given", n + 1),
                        py,
                    ));
                }
            }
        };
        Ok(evaluate_xpath(me, py, expr, ns, true, smart)?.unbind())
    }

    #[getter]
    fn xml<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        static CLASS: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
        let py = slf.py();
        let this: &Element = slf.as_super().as_super().get();
        let text = this.read(py, |doc, n| {
            let mut out = Vec::new();
            doc.serialize_node_pretty(n, &mut out)?;
            Ok(String::from_utf8_lossy(&out).into_owned())
        })?;
        let class = CLASS.get_or_try_init(py, || {
            py.import("rusty_pptx.oxml.xmlchemy")?
                .getattr("XmlString")
                .map(Bound::unbind)
        })?;
        class.bind(py).call1((text,))
    }

    #[getter]
    fn _nsptag<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        static CLASS: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
        let py = slf.py();
        let class = CLASS.get_or_try_init(py, || {
            py.import("rusty_pptx.oxml.ns")?
                .getattr("NamespacePrefixedTag")
                .map(Bound::unbind)
        })?;
        class
            .bind(py)
            .call_method1("from_clark_name", (slf.getattr("tag")?,))
    }

    #[pyo3(signature = (*tagnames))]
    fn first_child_found_in<'py>(
        slf: &Bound<'py, Self>,
        tagnames: &Bound<'py, PyTuple>,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        let py = slf.py();
        let this: &Element = slf.as_super().as_super().get();
        for tag in tagnames.iter() {
            let name = prefixed_tag(py, &tag)?;
            if let Some(found) =
                this.read_plain_wrap_opt(py, move |doc, n| doc.first_child_named(n, &name))?
            {
                return Ok(Some(found));
            }
        }
        Ok(None)
    }

    #[pyo3(signature = (elm, *tagnames))]
    fn insert_element_before<'py>(
        slf: &Bound<'py, Self>,
        elm: &Bound<'py, PyAny>,
        tagnames: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let this: &Element = slf.as_super().as_super().get();
        let successor = Self::first_child_found_in(slf, tagnames)?;
        let child = element_arg(elm, "element")?;
        if let Some(successor) = successor {
            let successor = successor.cast::<Element>()?;
            place_child(py, successor.get(), child.get(), How::Prev)?;
        } else {
            place_child(py, this, child.get(), How::Append)?;
        }
        Ok(elm.clone())
    }

    #[pyo3(signature = (*tagnames))]
    fn remove_all(slf: &Bound<'_, Self>, tagnames: &Bound<'_, PyTuple>) -> PyResult<()> {
        let py = slf.py();
        let this: &Element = slf.as_super().as_super().get();
        for tag in tagnames.iter() {
            let q = prefixed_tag(py, &tag)?;
            this.write(py, move |doc, n| {
                let matching: Vec<NodeId> = doc
                    .children(n)?
                    .filter(|&c| {
                        doc.kind(c).is_ok_and(|k| k == NodeKind::Element)
                            && doc.name(c).is_ok_and(|name| name == q)
                    })
                    .collect();
                for c in matching {
                    doc.remove(c)?;
                }
                Ok(())
            })?;
        }
        Ok(())
    }
}

/// Whether normal object assignment is intercepted by a data descriptor on the Python type.
fn has_data_descriptor(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<bool> {
    for base in obj.get_type().getattr("__mro__")?.try_iter()? {
        let dict = base?.getattr("__dict__")?;
        if let Ok(descriptor) = dict.get_item(name) {
            return descriptor.get_type().hasattr("__set__");
        }
    }
    Ok(false)
}

impl Element {
    /// The node of `self` when it is in `other`'s document, else `ValueError`.
    /// This element's node when it is in `other`'s document.
    pub(crate) fn node_in(&self, other: &Element) -> Option<NodeId> {
        let (a, an) = self.here();
        let (b, _) = other.here();
        a.same_part(&b).then_some(an)
    }

    #[allow(dead_code)]
    fn same_doc_node(&self, other: &Element) -> PyResult<NodeId> {
        let (a, an) = self.here();
        let (b, _) = other.here();
        if a.same_part(&b) {
            Ok(an)
        } else {
            Err(PyNotImplementedError::new_err(
                "an element of another part cannot be used here; append it first",
            ))
        }
    }

    fn copy_node(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let n = self.write(py, |doc, n| doc.deep_copy(n))?;
        Ok(wrap(py, &self.loc(), n)?.unbind())
    }
}

fn ns_refs(ns: &Option<PathNs>) -> Option<Vec<(Option<&str>, &str)>> {
    ns.as_ref()
        .map(|v| v.iter().map(|(p, u)| (p.as_deref(), u.as_str())).collect())
}

fn prefixed_tag(py: Python<'_>, tag: &Bound<'_, PyAny>) -> PyResult<QName> {
    let (_, local, uri) = nsptag_parts(tag)?;
    QName::try_from_clark(&format!("{{{uri}}}{local}")).map_err(|e| to_py_err(py, e))
}

fn iterchildren(
    slf: &Bound<'_, Element>,
    specs: Option<Vec<TagSpec>>,
    reversed: bool,
) -> PyResult<ChildIter> {
    let py = slf.py();
    let me = slf.get();
    let probe = specs.clone();
    let start = me
        .read_plain_wrap_opt(py, move |doc, n| {
            let first = if reversed {
                doc.child_at(n, -1)?
            } else {
                doc.child_at(n, 0)?
            };
            match first {
                Some(c) if probe.is_some() && !tag_matches(doc, c, &probe)? => {
                    ChildIter::scan(doc, c, !reversed, &probe)
                }
                other => Ok(other),
            }
        })?
        .map(Bound::unbind);
    Ok(ChildIter {
        core: IterCore::new(ChildWalk {
            next: start,
            forward: !reversed,
            specs,
        }),
    })
}

// ----------------------------------------------------------------------------- helpers

/// `NamespacePrefixedTag(tag)`: the prefix and local part from `tag.split(":")`, then the
/// namespace of the prefix.
fn exact_nsptag_parts(tag: &Bound<'_, PyAny>) -> Option<(String, String, &'static str)> {
    // The common case, an exact `str` holding one registered prefix: what `str.split(":")` then
    // unpacking and the prefix lookup would give, without the calls. Every other input, and every
    // error, takes the path below.
    if let Ok(string) = tag.cast_exact::<PyString>()
        && let Ok(text) = string.to_cow()
        && let Some((prefix, local)) = text.split_once(':')
        && !local.contains(':')
        && let Some(uri) = uri_for_prefix(prefix)
    {
        return Some((prefix.to_owned(), local.to_owned(), uri));
    }
    None
}

fn split_nsptag<'py>(
    tag: &Bound<'py, PyAny>,
) -> PyResult<(String, Bound<'py, PyAny>, &'static str)> {
    let pieces = tag.call_method1("split", (":",))?;
    let (prefix, local) = crate::kit::args::unpack2(&pieces)?;
    let name: String = prefix.extract().map_err(|_| crate::key_error(&prefix))?;
    match uri_for_prefix(&name) {
        Some(uri) => Ok((name, local, uri)),
        None => Err(crate::key_error(&prefix)),
    }
}

fn nsptag_parts(tag: &Bound<'_, PyAny>) -> PyResult<(String, String, &'static str)> {
    if let Some(parts) = exact_nsptag_parts(tag) {
        return Ok(parts);
    }
    let (prefix, local, uri) = split_nsptag(tag)?;
    Ok((prefix, local.extract()?, uri))
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.ns.qn")]
pub(crate) fn qn(namespace_prefixed_tag: &Bound<'_, PyAny>) -> PyResult<String> {
    let (_, local, uri) = nsptag_parts(namespace_prefixed_tag)?;
    Ok(format!("{{{uri}}}{local}"))
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.ns.nsdecls")]
#[pyo3(signature = (*prefixes))]
pub(crate) fn nsdecls(prefixes: &Bound<'_, PyTuple>) -> PyResult<String> {
    // upstream reads the module's `_nsmap` dictionary on every call, so an entry added to it
    // (or changed) is seen, and a key is looked up by Python hashing and equality.
    let nsmap = live_nsmap(prefixes.py())?;
    let template = PyString::new(prefixes.py(), "xmlns:%s=\"%s\"");
    let mut out = Vec::new();
    for p in prefixes.iter() {
        let uri = nsmap.get_item(&p)?;
        out.push(
            template
                .call_method1("__mod__", ((&p, uri),))?
                .extract::<String>()?,
        );
    }
    Ok(out.join(" "))
}

/// `pptx.oxml.ns._nsmap`, the live dictionary of this package's `oxml.ns` module.
fn live_nsmap(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    py.import("rusty_pptx.oxml.ns")?.getattr("_nsmap")
}

#[guard_macros::guarded]
#[kit::pyfunction]
pub(crate) fn nsuri(nspfx: &str) -> PyResult<&'static str> {
    uri_for_prefix(nspfx).ok_or_else(|| pyo3::exceptions::PyKeyError::new_err(nspfx.to_owned()))
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(signature = (*prefixes))]
pub(crate) fn namespaces<'py>(
    py: Python<'py>,
    prefixes: &Bound<'py, PyTuple>,
) -> PyResult<Bound<'py, PyDict>> {
    let nsmap = live_nsmap(py)?;
    let d = PyDict::new(py);
    for p in prefixes.iter() {
        d.set_item(&p, nsmap.get_item(&p)?)?;
    }
    Ok(d)
}

/// lxml refuses a `str` that declares an encoding (`_hasEncodingDeclaration`).
fn declares_encoding(text: &str) -> bool {
    let Some(rest) = text.strip_prefix("<?xml") else {
        return false;
    };
    let Some(end) = rest.find('>') else {
        return false;
    };
    let decl = &rest[..end];
    decl.match_indices("encoding").any(|(at, _)| {
        let preceding = &decl[..at];
        if !preceding
            .char_indices()
            .next_back()
            .is_some_and(|(pos, c)| pos > 0 && rusty_pptx_core::py::isspace(c))
        {
            return false;
        }
        let after = decl[at + "encoding".len()..].trim_start_matches(rusty_pptx_core::py::isspace);
        let Some(after) = after.strip_prefix('=') else {
            return false;
        };
        let after = after.trim_start_matches(rusty_pptx_core::py::isspace);
        matches!(after.chars().next(), Some('"') | Some('\'')) && after[1..].contains(['"', '\''])
    })
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.parse_xml")]
pub(crate) fn parse_xml<'py>(
    py: Python<'py>,
    xml: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    // An immutable `bytes` is parsed where it lies; a `str` is parsed from its UTF-8 and a
    // `bytearray`, which another thread may change while the interpreter is released, from a copy.
    let text;
    let copy;
    let (bytes, original): (&[u8], Option<&Bound<'py, PyAny>>) = if let Ok(s) =
        xml.cast::<PyString>()
    {
        text = s.to_cow()?;
        if declares_encoding(&text) {
            return Err(pyo3::exceptions::PyValueError::new_err(
                "Unicode strings with encoding declaration are not supported. Please use bytes input or XML fragments without declaration.",
            ));
        }
        (text.as_bytes(), None)
    } else if let Ok(b) = xml.cast::<PyBytes>() {
        (b.as_bytes(), Some(xml))
    } else if let Ok(b) = xml.cast::<PyByteArray>() {
        copy = b.to_vec();
        (&copy, None)
    } else {
        return Err(PyTypeError::new_err(format!(
            "memoryview: a bytes-like object is required, not '{}'",
            type_name(xml)
        )));
    };
    let replay = || {
        original
            .cloned()
            .unwrap_or_else(|| PyBytes::new(py, bytes).into_any())
    };
    let mut doc = py
        .detach(|| Document::parse(bytes))
        .map_err(|e| crate::errors::to_py_err_replaying(py, e, &replay()))?;
    doc.publish_log();
    if rusty_pptx_core::xml::diaglog::has_warned() {
        crate::errors::lxml_note_warnings(py, &replay());
    }
    let root = doc.root();
    let (handle, part) = scratch(doc);
    wrap(py, &Loc::new(handle, part), root)
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.xmlchemy.OxmlElement")]
#[pyo3(name = "OxmlElement", signature = (nsptag_str, nsmap=None))]
pub(crate) fn oxml_element<'py>(
    py: Python<'py>,
    nsptag_str: &Bound<'py, PyAny>,
    nsmap: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let (prefix, local, uri) = match exact_nsptag_parts(nsptag_str) {
        Some(parts) => parts,
        None => {
            let (prefix, local, uri) = split_nsptag(nsptag_str)?;
            // lxml encodes NamespacePrefixedTag.clark_name, so a UnicodeEncodeError
            // reports an offset into the whole Clark name.
            let name = PyString::new(py, "{%s}%s").rem((uri, local))?;
            let text = str_text(name.cast::<PyString>()?)?;
            (prefix, text[uri.len() + 2..].to_owned(), uri)
        }
    };
    let local = check_xml_text(local)?;
    if local.is_empty() {
        return Err(PyValueError::new_err("Empty tag name"));
    }
    if !rusty_pptx_core::xml::conform::is_ncname(&local) {
        let repr = PyString::new(py, &local).repr()?;
        return Err(PyValueError::new_err(format!("Invalid tag name {repr}")));
    }
    let q = QName::from_parts(Some(uri), &local);
    match nsmap.filter(|m| !m.is_none()) {
        Some(m) => {
            let map: Vec<(Option<String>, String)> = oxml_nsmap_pairs(m)?
                .into_iter()
                .map(|(p, u)| (p, u.unwrap_or_default()))
                .collect();
            detached_element(py, move |doc| {
                let pairs: Vec<(Option<&str>, &str)> = map
                    .iter()
                    .map(|(p, u)| (p.as_deref(), u.as_str()))
                    .collect();
                doc.create_with_nsmap(q, &pairs)
            })
        }
        None => detached_element(py, move |doc| {
            Ok(doc.create_with_valid_nsmap(q, &[(Some(&prefix), uri)]))
        }),
    }
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "Comment")]
pub(crate) fn comment_factory() {}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "ProcessingInstruction")]
pub(crate) fn processing_instruction_factory() {}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "Entity")]
pub(crate) fn entity_factory() {}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::constant(m, "_elementpath_cache", PyDict::new(m.py()))?;
    kit::register_function(m, _bind_xml_simple_types_kit)?;
    kit::register::<Element>(m)?;
    kit::register::<ContentOnlyElement>(m)?;
    kit::register::<CommentElement>(m)?;
    kit::register::<ProcessingInstructionElement>(m)?;
    kit::register::<EntityElement>(m)?;
    kit::register::<ElementBase>(m)?;
    kit::register::<BaseElement>(m)?;
    kit::register::<Attrib>(m)?;
    kit::register::<ChildIter>(m)?;
    kit::register::<GeneratedMethod>(m)?;
    kit::register::<GeneratedProperty>(m)?;
    kit::register::<GeneratedFunction>(m)?;
    kit::register::<crate::oxml_hand::HandProperty>(m)?;
    kit::register::<crate::oxml_hand::HandFunction>(m)?;
    kit::register::<SmartParentDescriptor>(m)?;
    kit::register::<SmartMethodDescriptor>(m)?;
    kit::register_function(m, _smart_new_kit)?;
    kit::register_function(m, _smart_seal_kit)?;
    kit::register_function(m, _smart_getattr_kit)?;
    kit::register_function(m, _smart_restore_kit)?;
    kit::register_function(m, _smart_reduce_kit)?;
    kit::register_function(m, _smart_setattr_kit)?;
    kit::register_function(m, _smart_delattr_kit)?;
    kit::register_function(m, _smart_getparent_kit)?;
    kit::register_function(m, _smart_attrname_kit)?;
    kit::register_function(m, _smart_is_attribute_kit)?;
    kit::register_function(m, _smart_is_text_kit)?;
    kit::register_function(m, _smart_is_tail_kit)?;
    kit::register::<crate::element_tree::ElementTree>(m)?;
    kit::register_function(m, qn_kit)?;
    kit::register_function(m, nsdecls_kit)?;
    kit::register_function(m, nsuri_kit)?;
    kit::register_function(m, namespaces_kit)?;
    kit::register_function(m, parse_xml_kit)?;
    kit::register_function(m, oxml_element_kit)?;
    kit::register_function(m, comment_factory_kit)?;
    kit::register_function(m, processing_instruction_factory_kit)?;
    kit::register_function(m, entity_factory_kit)?;
    Ok(())
}
