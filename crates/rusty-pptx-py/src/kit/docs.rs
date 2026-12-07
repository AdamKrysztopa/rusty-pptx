//! python-pptx's docstrings, from `contracts/docstrings.json`, for the objects whose `__doc__` can
//! be set once they exist. A kit class, its properties and its Python functions take theirs when
//! they are registered; what a declaration module makes (its own `__doc__`, a `class` statement,
//! an assigned `lazyproperty`) takes it from `_apply_docstrings(__name__)`, the module's last line.

use std::ffi::{CString, c_char};

use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyModule, PyString, PyType};

type Row = (&'static str, Option<(&'static str, &'static str)>);

static DOCSTRINGS: &[Row] = rusty_pptx_kit_macros::docstring_table!();

fn pick(py: Python<'_>, texts: Option<(&'static str, &'static str)>) -> Option<&'static str> {
    // CPython 3.13 strips the indentation of a docstring when it compiles it.
    texts.map(|(raw, compiled)| {
        if py.version_info() >= (3, 13) {
            compiled
        } else {
            raw
        }
    })
}

/// `__doc__` of row `id` as this interpreter shows python-pptx's.
pub fn of(py: Python<'_>, id: &str) -> Option<&'static str> {
    let at = DOCSTRINGS.binary_search_by_key(&id, |row| row.0).ok()?;
    pick(py, DOCSTRINGS[at].1)
}

/// [`of`] the row `<module>.<qualname>`; `module` is the ledger's or the extension's name of it.
pub fn of_member(py: Python<'_>, module: &str, qualname: &str) -> Option<&'static str> {
    let module = module.strip_prefix("rusty_").unwrap_or(module);
    of(py, &format!("{module}.{qualname}"))
}

/// The docstring of row `id` when a native object, which holds the text as CPython 3.13 stores it,
/// has to be made again for this interpreter to show python-pptx's.
fn unlike_built(py: Python<'_>, id: &str) -> Option<&'static str> {
    let at = DOCSTRINGS.binary_search_by_key(&id, |row| row.0).ok()?;
    let (raw, compiled) = DOCSTRINGS[at].1?;
    (py.version_info() < (3, 13) && raw != compiled).then_some(raw)
}

/// A method definition of the C function behind `native`, a builtin function or bound method, with
/// the docstring `doc` after its text signature. Leaked: the object made of it is the class's or the
/// module's for the life of the process.
fn definition(native: &Bound<'_, PyAny>, doc: &str) -> PyResult<&'static mut ffi::PyMethodDef> {
    let py = native.py();
    let name: String = native.getattr("__name__")?.extract()?;
    let signature: Option<String> = native.getattr("__text_signature__")?.extract()?;
    let doc = match signature {
        Some(signature) => format!("{name}{signature}\n--\n\n{doc}"),
        None => doc.to_owned(),
    };
    // SAFETY: `native` is a builtin function or method, which both calls answer.
    let (function, flags) = unsafe {
        (
            ffi::PyCFunction_GetFunction(native.as_ptr()),
            ffi::PyCFunction_GetFlags(native.as_ptr()),
        )
    };
    let Some(function) = function else {
        return Err(PyErr::fetch(py));
    };
    let leaked = |text: String| -> PyResult<*const c_char> {
        let text = CString::new(text).map_err(PyValueError::new_err)?;
        Ok(Box::leak(text.into_boxed_c_str()).as_ptr())
    };
    Ok(Box::leak(Box::new(ffi::PyMethodDef {
        ml_name: leaked(name)?,
        ml_meth: ffi::PyMethodDefPointer {
            PyCFunction: function,
        },
        ml_flags: flags,
        ml_doc: leaked(doc)?,
    })))
}

/// The builtin function `native`, made again with the docstring `doc` after its text signature.
fn function_with<'py>(native: Bound<'py, PyAny>, doc: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = native.py();
    let def = definition(&native, doc)?;
    let module = native.getattr("__module__")?;
    // SAFETY: as in `function`.
    unsafe {
        let owner = ffi::PyCFunction_GetSelf(native.as_ptr());
        Bound::from_owned_ptr_or_err(py, ffi::PyCFunction_NewEx(def, owner, module.as_ptr()))
    }
}

/// The module function `native` of row `id`, made again when its docstring is not this
/// interpreter's.
pub fn function<'py>(native: Bound<'py, PyAny>, id: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = native.py();
    let Some(doc) = unlike_built(py, id) else {
        return Ok(native);
    };
    function_with(native, doc)
}

/// The `getset_descriptor` of `name` on `class`, made again with the docstring `doc`.
fn getset<'py>(class: &Bound<'py, PyType>, name: &str, doc: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    // SAFETY: `class` is a heap type, which every interpreter `abi3-py39` covers answers
    // `PyType_GetSlot` for; its `tp_getset` is an array ended by a null name that lives as long as
    // the type, and the copy made of one entry is leaked.
    unsafe {
        let mut entry =
            ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_getset).cast::<ffi::PyGetSetDef>();
        while !entry.is_null() && !(*entry).name.is_null() {
            if std::ffi::CStr::from_ptr((*entry).name).to_bytes() == name.as_bytes() {
                let doc = CString::new(doc).map_err(PyValueError::new_err)?;
                let mut copy = std::ptr::read(entry);
                copy.doc = Box::leak(doc.into_boxed_c_str()).as_ptr();
                let copy = Box::leak(Box::new(copy));
                return Bound::from_owned_ptr_or_err(
                    py,
                    ffi::PyDescr_NewGetSet(class.as_type_ptr(), copy),
                );
            }
            entry = entry.add(1);
        }
    }
    Err(PyRuntimeError::new_err(format!(
        "{name}: no getset of the class has this name"
    )))
}

/// The method descriptor of `name` on `class`, made again with the docstring `doc` after the text
/// signature the method already has.
fn method<'py>(class: &Bound<'py, PyType>, name: &str, doc: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    // SAFETY: as in `getset`: a heap type's `tp_methods` is an array ended by a null name that
    // lives as long as the type; the copy made of one entry is leaked.
    unsafe {
        let mut entry =
            ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_methods).cast::<ffi::PyMethodDef>();
        while !entry.is_null() && !(*entry).ml_name.is_null() {
            if std::ffi::CStr::from_ptr((*entry).ml_name).to_bytes() == name.as_bytes() {
                if (*entry).ml_flags & (ffi::METH_CLASS | ffi::METH_STATIC) != 0 {
                    return Err(PyRuntimeError::new_err(format!(
                        "{name}: only an instance method takes a docstring here"
                    )));
                }
                let mut copy = std::ptr::read(entry);
                let signature = if copy.ml_doc.is_null() {
                    String::new()
                } else {
                    let old = std::ffi::CStr::from_ptr(copy.ml_doc).to_string_lossy();
                    old.find("\n--\n\n")
                        .map(|at| old[..at + 5].to_owned())
                        .unwrap_or_default()
                };
                let doc =
                    CString::new(format!("{signature}{doc}")).map_err(PyValueError::new_err)?;
                copy.ml_doc = Box::leak(doc.into_boxed_c_str()).as_ptr();
                let copy = Box::leak(Box::new(copy));
                return Bound::from_owned_ptr_or_err(
                    py,
                    ffi::PyDescr_NewMethod(class.as_type_ptr(), copy),
                );
            }
            entry = entry.add(1);
        }
    }
    Err(PyRuntimeError::new_err(format!(
        "{name}: no method of the class has this name"
    )))
}

/// Makes the native class methods and getsets of `class` (row `id`) again where their docstring is
/// not this interpreter's.
pub fn class_members(class: &Bound<'_, PyType>, id: &str) -> PyResult<()> {
    let py = class.py();
    if py.version_info() >= (3, 13) {
        return Ok(());
    }
    let prefix = format!("{id}.");
    let start = DOCSTRINGS.partition_point(|row| row.0 < prefix.as_str());
    let own = class.getattr("__dict__")?;
    for (row, _) in &DOCSTRINGS[start..] {
        let Some(member) = row.strip_prefix(&prefix) else {
            break;
        };
        let Some(doc) = unlike_built(py, row) else {
            continue;
        };
        if member.contains('.') || !own.contains(member)? {
            continue;
        }
        let entry = own.get_item(member)?;
        let made = match &*entry.get_type().name()?.to_cow()? {
            "classmethod_descriptor" => {
                let bound = entry.call_method1("__get__", (py.None(), class))?;
                let def = definition(&bound, doc)?;
                // SAFETY: `def` is leaked; the call returns a new reference or null with an
                // error set.
                unsafe {
                    Bound::from_owned_ptr_or_err(
                        py,
                        ffi::PyDescr_NewClassMethod(class.as_type_ptr(), def),
                    )?
                }
            }
            "getset_descriptor" => getset(class, member, doc)?,
            _ => continue,
        };
        class.setattr(member, made)?;
    }
    Ok(())
}

/// The object whose `__doc__` the row `<module>.<path>` names, when it is one the module defines
/// and its `__doc__` can be set: the module, a class, or a member in the class's own dictionary.
fn target<'py>(module: &Bound<'py, PyModule>, path: &str) -> PyResult<Option<Bound<'py, PyAny>>> {
    if path.is_empty() {
        return Ok(Some(module.clone().into_any()));
    }
    let (name, member) = match path.split_once('.') {
        Some((name, member)) => (name, Some(member)),
        None => (path, None),
    };
    let Some(found) = module.dict().get_item(name)? else {
        return Ok(None);
    };
    let Ok(class) = found.cast_into::<PyType>() else {
        return Ok(None);
    };
    let Some(member) = member else {
        return Ok(Some(class.into_any()));
    };
    let own = class.getattr("__dict__")?;
    if !own.contains(member)? {
        return Ok(None);
    }
    let mut entry = own.get_item(member)?;
    let kind = entry.get_type().name()?;
    let kind = kind.to_cow()?;
    if kind == "staticmethod" || kind == "classmethod" {
        entry = entry.getattr("__func__")?;
    }
    let kind = entry.get_type().name()?;
    Ok(matches!(&*kind.to_cow()?, "property" | "lazyproperty" | "function").then_some(entry))
}

/// The native object of the FAST row `id`, made by `make` once per process: its definition is
/// leaked, and a reload applies the docstrings again.
fn made_once<'py>(
    py: Python<'py>,
    id: &str,
    make: impl FnOnce() -> PyResult<Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    static MADE: PyOnceLock<Py<PyDict>> = PyOnceLock::new();
    let made = MADE.get_or_init(py, || PyDict::new(py).unbind()).bind(py);
    if let Some(found) = made.get_item(id)? {
        return Ok(found);
    }
    let object = make()?;
    made.set_item(id, &object)?;
    Ok(object)
}

/// Sets the docstring of the FAST row `<module>.<path>`: the module, a class, a native getset or
/// method of a class, or a native function of the module. A native descriptor or function keeps its
/// signature and its behaviour; only its docstring is made again.
fn apply_fast_row(
    module: &Bound<'_, PyModule>,
    id: &str,
    path: &str,
    doc: Option<&'static str>,
) -> PyResult<()> {
    let Some(doc) = doc else {
        return Ok(());
    };
    if path.is_empty() {
        return module.setattr("__doc__", doc);
    }
    let (name, member) = match path.split_once('.') {
        Some((name, member)) => (name, Some(member)),
        None => (path, None),
    };
    let Some(found) = module.dict().get_item(name)? else {
        return Ok(());
    };
    if found.cast::<PyModule>().is_ok() {
        return Ok(());
    }
    let kind = found.get_type().name()?;
    if &*kind.to_cow()? == "builtin_function_or_method" {
        if member.is_some() {
            return Ok(());
        }
        let made = made_once(module.py(), id, || function_with(found, doc))?;
        return module.setattr(name, made);
    }
    let Ok(class) = found.cast_into::<PyType>() else {
        return Ok(());
    };
    let Some(member) = member else {
        return class.setattr("__doc__", doc);
    };
    let own = class.getattr("__dict__")?;
    if member.contains('.') || !own.contains(member)? {
        return Ok(());
    }
    let made = match &*own.get_item(member)?.get_type().name()?.to_cow()? {
        "getset_descriptor" => made_once(class.py(), id, || getset(&class, member, doc))?,
        "method_descriptor" => made_once(class.py(), id, || method(&class, member, doc))?,
        _ => return Ok(()),
    };
    class.setattr(member, made)?;
    Ok(())
}

/// Gives what the module `name` defines python-pptx's docstrings.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _apply_docstrings(name: &Bound<'_, PyString>) -> PyResult<()> {
    let py = name.py();
    let name = name.to_cow()?;
    let module = py.import(&*name)?;
    let ledger = name.strip_prefix("rusty_").unwrap_or(&name);
    let start = DOCSTRINGS.partition_point(|row| row.0 < ledger);
    for (id, texts) in &DOCSTRINGS[start..] {
        let Some(rest) = id.strip_prefix(ledger) else {
            break;
        };
        let path = match rest.strip_prefix('.') {
            Some(path) => path,
            None if rest.is_empty() => "",
            None => continue,
        };
        if ledger == "pptx.fast" || ledger.starts_with("pptx.fast.") {
            apply_fast_row(&module, id, path, pick(py, *texts))?;
        } else if let Some(object) = target(&module, path)? {
            object.setattr("__doc__", pick(py, *texts))?;
        }
    }
    if &*name == "rusty_pptx" {
        crate::element::install_members(py)?;
    }
    Ok(())
}
