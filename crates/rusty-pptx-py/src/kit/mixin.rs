//! Classes with no Rust storage: a mixin built from ledger rows.
//!
//! python-pptx has classes that only add members to others (`_InheritsDimensions`), and three of its
//! classes inherit from that and from a class with a native layout, so the mixin cannot be a
//! pyclass. `#[kit::mixin]` generates the native function behind each member; [`build`] makes the
//! class with `type(name, bases, dict)` when it is registered:
//!
//! * a `property-ro` / `property-rw` row is a `property` over a Python function for the getter and
//!   one for the setter, made as the methods are;
//! * a `method`, `classmethod` or `staticmethod` row is a plain Python function whose parameters,
//!   defaults and qualified name are the row's and whose body forwards its arguments to the native
//!   function, so `inspect.isfunction` holds, `self=` is a keyword, and CPython words the argument
//!   errors (its names, its counts, its order). That function is the frame upstream has: the native
//!   body behind it takes the C units alone (`guard-macros` makes every entry of a mixin impl
//!   frameless). The function is built from a source the kit lists
//!   (`_kit_sources`), here and nowhere else: `scripts/check_bindings.py` refuses `py.run`,
//!   `PyModule::from_code` and `compile` in any other file;
//! * `__module__` is the ledger's with `pptx` replaced by `rusty_pptx`, `__qualname__` and `__doc__`
//!   are upstream's.
//!
//! A mixin holds no Rust field: its state is the instance's `__dict__`, its identity and lifetime
//! are CPython's, and `GcRefs` has nothing to walk.

#![allow(clippy::disallowed_methods)]

use std::ffi::CString;

use parking_lot::Mutex;
use pyo3::exceptions::{PyRuntimeError, PyTypeError};
use pyo3::impl_::pyfunction::{PyFunctionDef, WrapPyFunctionArg};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyCFunction, PyDict, PyString, PyTuple, PyType};

use super::docs;
use super::register::private::Sealed;
use super::surface::{ParamSpec, default_of};

/// A class that can be the base of a mixin: a kit pyclass, or a mixin that is registered earlier.
pub trait Base {
    fn class(py: Python<'_>) -> PyResult<Bound<'_, PyType>>;
}

/// Plain functions installed on a class that already exists (`#[kit::mixin(.., onto = Class)]`):
/// no class is built, so no second `Sealed` or `Base` impl is made for `Self`.
pub trait Install: 'static {
    type Target: super::register::KitClass;

    fn spec() -> &'static MixinSpec;
}

pub trait Mixin: Sealed + 'static {
    fn spec() -> &'static MixinSpec;
    fn slot() -> &'static PyOnceLock<Py<PyType>>;
}

#[derive(Clone, Copy)]
pub enum MemberKind {
    Method,
    ClassMethod,
    StaticMethod,
    PropertyRo,
    PropertyRw,
}

pub struct MixinMember {
    pub name: &'static str,
    pub kind: MemberKind,
    pub def: &'static PyFunctionDef,
    pub setter: Option<&'static PyFunctionDef>,
    pub params: &'static [ParamSpec],
    /// The parameters of the setter of a property.
    pub setter_params: &'static [ParamSpec],
    /// upstream's return annotation as text.
    pub ret: Option<&'static str>,
}

pub type BaseOf = for<'py> fn(Python<'py>) -> PyResult<Bound<'py, PyType>>;

pub struct MixinSpec {
    pub module: &'static str,
    pub name: &'static str,
    pub export: &'static str,
    pub bases: &'static [BaseOf],
    pub py_bases: &'static [&'static str],
    pub members: &'static [MixinMember],
}

static SOURCES: Mutex<Vec<String>> = Mutex::new(Vec::new());

/// The class of a mixin that is registered, as a base for another.
pub fn registered<M: Mixin>(py: Python<'_>) -> PyResult<Bound<'_, PyType>> {
    match M::slot().get(py) {
        Some(class) => Ok(class.bind(py).clone()),
        None => Err(PyRuntimeError::new_err(format!(
            "kit::mixin: {} is a base of a class registered before it is",
            M::spec().export
        ))),
    }
}

/// The source of every function a mixin made, in the order they were made.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _kit_sources() -> Vec<String> {
    SOURCES.lock().clone()
}

fn source_of(name: &str, params: &[ParamSpec]) -> String {
    let mut signature: Vec<String> = Vec::new();
    let mut call: Vec<&str> = Vec::new();
    let has_var_positional = params.iter().any(|p| p.kind == 2);
    let last_positional_only = params.iter().rposition(|p| p.kind == 0);
    let mut star_done = has_var_positional;
    for (at, p) in params.iter().enumerate() {
        match p.kind {
            0 | 1 => signature.push(p.name.to_owned()),
            2 => signature.push(format!("*{}", p.name)),
            3 => {
                if !star_done {
                    signature.push("*".to_owned());
                    star_done = true;
                }
                signature.push(p.name.to_owned());
            }
            _ => signature.push(format!("**{}", p.name)),
        }
        call.push(p.name);
        if last_positional_only == Some(at) {
            signature.push("/".to_owned());
        }
    }
    format!(
        "def {name}({}):\n    return _target({})\n",
        signature.join(", "),
        call.join(", ")
    )
}

/// A Python function named `name` with the parameters of a row that forwards them to `target`.
#[allow(clippy::too_many_arguments)]
pub(crate) fn forwarder<'py>(
    py: Python<'py>,
    qualname: &str,
    module: &str,
    name: &str,
    params: &[ParamSpec],
    ret: Option<&str>,
    doc: Option<&str>,
    target: Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let source = source_of(name, params);
    let globals = PyDict::new(py);
    globals.set_item("_target", target)?;
    globals.set_item("__name__", module)?;
    let code = CString::new(source.clone())
        .map_err(|_| PyTypeError::new_err("a mixin source holds a NUL"))?;
    super::source::run(py, &code, Some(&globals), None)?;
    let function = globals
        .get_item(name)?
        .ok_or_else(|| PyRuntimeError::new_err("the mixin source defines no function"))?;
    function.setattr("__qualname__", qualname)?;
    function.setattr("__module__", module)?;
    function.setattr("__doc__", doc)?;
    let inspect = py.import("inspect")?;
    let empty = inspect.getattr("Parameter")?.getattr("empty")?;
    let mut positional: Vec<Bound<'py, PyAny>> = Vec::new();
    let kwdefaults = PyDict::new(py);
    let mut seen_default = false;
    for p in params {
        let value = default_of(py, p.default, &empty)?;
        let has = !value.is(&empty);
        match p.kind {
            0 | 1 => {
                if has {
                    seen_default = true;
                    positional.push(value);
                } else if seen_default {
                    return Err(PyTypeError::new_err(format!(
                        "{qualname}: a required parameter follows a default"
                    )));
                }
            }
            3 if has => kwdefaults.set_item(p.name, value)?,
            _ => {}
        }
    }
    let annotations = PyDict::new(py);
    for p in params {
        if let Some(text) = p.annotation {
            annotations.set_item(p.name, text)?;
        }
    }
    if let Some(text) = ret {
        annotations.set_item("return", text)?;
    }
    function.setattr("__annotations__", annotations)?;
    if !positional.is_empty() {
        function.setattr("__defaults__", PyTuple::new(py, positional)?)?;
    }
    if !kwdefaults.is_empty() {
        function.setattr("__kwdefaults__", kwdefaults)?;
    }
    SOURCES.lock().push(source);
    Ok(function)
}

/// python-pptx's docstring of a member of `spec`.
fn member_doc(py: Python<'_>, spec: &MixinSpec, member: &MixinMember) -> Option<&'static str> {
    docs::of_member(py, spec.module, &format!("{}.{}", spec.name, member.name))
}

fn make_function<'py>(
    py: Python<'py>,
    spec: &MixinSpec,
    module: &str,
    member: &MixinMember,
    target: Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    forwarder(
        py,
        &format!("{}.{}", spec.name, member.name),
        module,
        member.name,
        member.params,
        member.ret,
        member_doc(py, spec, member),
        target,
    )
}

fn native<'py>(py: Python<'py>, def: &'static PyFunctionDef) -> PyResult<Bound<'py, PyAny>> {
    Ok(WrapPyFunctionArg::wrap_pyfunction(py, def)?.into_any())
}

/// A base written as a path, optionally subscripted (`typing.Sequence[builtins.int]`), resolved as
/// the expression in a class statement would be; the parameters are paths too.
fn resolve_path<'py>(py: Python<'py>, path: &str) -> PyResult<Bound<'py, PyAny>> {
    let path = path.trim();
    let (owner, name) = path
        .rsplit_once('.')
        .ok_or_else(|| PyTypeError::new_err(format!("py_bases: {path} has no module")))?;
    let owner = if owner == "pptx" || owner.starts_with("pptx.") {
        owner.replacen("pptx", "rusty_pptx", 1)
    } else {
        owner.to_owned()
    };
    py.import(owner.as_str())?.getattr(name)
}

fn resolve_base<'py>(py: Python<'py>, text: &str) -> PyResult<Bound<'py, PyAny>> {
    let Some((head, rest)) = text.split_once('[') else {
        return resolve_path(py, text);
    };
    let inner = rest
        .strip_suffix(']')
        .ok_or_else(|| PyTypeError::new_err(format!("py_bases: {text} has no closing bracket")))?;
    if inner.contains(['[', ']']) {
        return Err(PyTypeError::new_err(format!(
            "py_bases: {text} nests its parameters; only one level is supported"
        )));
    }
    let args = inner
        .split(',')
        .map(|arg| resolve_path(py, arg))
        .collect::<PyResult<Vec<_>>>()?;
    let key: Bound<'py, PyAny> = if args.len() == 1 {
        args[0].clone()
    } else {
        PyTuple::new(py, args)?.into_any()
    };
    resolve_path(py, head)?.get_item(key)
}

/// The module name of a ledger module: `pptx.shapes.base` is `rusty_pptx.shapes.base`.
fn module_of(spec: &MixinSpec) -> String {
    spec.module.replacen("pptx", "rusty_pptx", 1)
}

/// The members of `spec`, in impl order: the functions and properties its rows describe.
fn members<'py>(
    py: Python<'py>,
    spec: &MixinSpec,
) -> PyResult<Vec<(&'static str, Bound<'py, PyAny>)>> {
    let module = module_of(spec);
    let builtins = py.import("builtins")?;
    let property = builtins.getattr("property")?;
    let mut made = Vec::with_capacity(spec.members.len());
    for member in spec.members {
        let value = match member.kind {
            MemberKind::PropertyRo | MemberKind::PropertyRw => {
                let get = make_function(py, spec, &module, member, native(py, member.def)?)?;
                let set = match member.setter {
                    Some(def) => forwarder(
                        py,
                        &format!("{}.{}", spec.name, member.name),
                        &module,
                        member.name,
                        member.setter_params,
                        None,
                        None,
                        native(py, def)?,
                    )?,
                    None => py.None().into_bound(py),
                };
                let doc = member_doc(py, spec, member);
                property.call1((get, set, py.None(), doc))?
            }
            kind => {
                let function = make_function(py, spec, &module, member, native(py, member.def)?)?;
                match kind {
                    MemberKind::ClassMethod => {
                        builtins.getattr("classmethod")?.call1((function,))?
                    }
                    MemberKind::StaticMethod => {
                        builtins.getattr("staticmethod")?.call1((function,))?
                    }
                    _ => function,
                }
            }
        };
        made.push((member.name, value));
    }
    Ok(made)
}

/// Builds the class of `M` as a class statement would: the bases go through `__mro_entries__`
/// (`types.new_class`), so a subscripted generic base gives `Generic` in `__bases__` and the
/// written bases in `__orig_bases__`. The caller keeps it in `M::slot()` and puts it on the module.
pub(crate) fn build<M: Mixin>(py: Python<'_>) -> PyResult<Bound<'_, PyType>> {
    let spec = M::spec();
    let module = module_of(spec);
    let mut bases: Vec<Bound<'_, PyAny>> = Vec::new();
    for base in spec.bases {
        bases.push(base(py)?.into_any());
    }
    for text in spec.py_bases {
        bases.push(resolve_base(py, text)?);
    }
    let dict = PyDict::new(py);
    dict.set_item("__module__", &module)?;
    dict.set_item("__qualname__", spec.name)?;
    if let Some(doc) = docs::of_member(py, spec.module, spec.name) {
        dict.set_item("__doc__", doc)?;
    }
    for (name, value) in members(py, spec)? {
        dict.set_item(name, value)?;
    }
    let fill = {
        let dict = dict.clone().unbind();
        PyCFunction::new_closure(
            py,
            None,
            None,
            crate::kit::recursion::guarded_closure(move |args, _| -> PyResult<()> {
                let py = args.py();
                args.get_item(0)?.call_method1("update", (dict.bind(py),))?;
                Ok(())
            }),
        )?
    };
    let made = py.import("types")?.getattr("new_class")?.call1((
        PyString::new(py, spec.name),
        PyTuple::new(py, bases)?,
        py.None(),
        fill,
    ))?;
    Ok(made.cast_into::<PyType>()?)
}

/// Sets the functions of `I` on its existing class.
pub(crate) fn install<I: Install>(py: Python<'_>) -> PyResult<()> {
    let spec = I::spec();
    let class = py.get_type::<I::Target>();
    for (name, value) in members(py, spec)? {
        class.setattr(name, value)?;
    }
    Ok(())
}

/// What the registry records of a mixin: the qualified name of each function it made.
#[cfg(feature = "test-hooks")]
pub(crate) fn function_names(spec: &MixinSpec) -> Vec<String> {
    spec.members
        .iter()
        .filter(|m| !matches!(m.kind, MemberKind::PropertyRo | MemberKind::PropertyRw))
        .map(|m| format!("{}.{}", spec.name, m.name))
        .collect()
}
