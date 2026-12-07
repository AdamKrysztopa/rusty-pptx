//! The one way a class or a function reaches the extension module.
//!
//! A module exposes a class through [`register`], bounded on [`KitClass`], and a function through
//! [`register_function`], bounded on [`KitFunction`]. Both traits are sealed: only the code
//! `#[kit::pyclass]`, `#[kit::pymethods]` and `#[kit::pyfunction]` generate implements them, so a
//! raw `#[pyclass]` or `#[pyfunction]` has no way into the module. The raw ways in
//! (`PyModuleMethods::add_class`, `add_function`, `add_wrapped`, `add`, `add_submodule` and
//! `wrap_pyfunction!`) are `disallowed-methods` of `crates/rusty-pptx-py/clippy.toml`, allowed in
//! this file alone. Under the test hooks every registration is recorded, and
//! `tests/kit/test_registry.py` walks the built module against the record.

#![allow(clippy::disallowed_methods)]

use pyo3::BoundObject;
use pyo3::impl_::pyfunction::{PyFunctionDef, WrapPyFunctionArg};
use pyo3::prelude::*;
use pyo3::types::{PyCFunction, PyType};

use super::docs;
use super::gc::Tracked;
use super::mixin::{self, Mixin};
use super::surface::{self, Surface};

#[doc(hidden)]
pub mod private {
    pub trait Sealed {}
}

/// A class built by `#[kit::pyclass]` and `#[kit::pymethods]`.
pub trait KitClass: pyo3::PyClass + Surface + Tracked + private::Sealed {}

impl<T: pyo3::PyClass + Surface + Tracked + private::Sealed> KitClass for T {}

/// A function built by `#[kit::pyfunction]`; the macro makes a marker value of it.
pub trait KitFunction: private::Sealed {
    fn def() -> &'static PyFunctionDef;

    /// The row whose docstring the function holds.
    fn doc_id() -> Option<&'static str> {
        None
    }

    /// The row of a function whose receiver upstream names `self`, which a native function cannot
    /// take as a keyword: [`register_function`] exposes the Python function of the row over it.
    fn row() -> Option<&'static FunctionRow> {
        None
    }
}

/// What a Python function over a native one needs of its ledger row.
pub struct FunctionRow {
    /// the ledger module, `pptx.shapes.freeform`.
    pub module: &'static str,
    /// `FreeformBuilder._drawing_operations`.
    pub qualname: &'static str,
    pub name: &'static str,
    pub params: &'static [surface::ParamSpec],
    pub ret: Option<&'static str>,
    /// The copy of the native function whose guard is the forwarded one: the Python function calls
    /// it, while `F::def()` keeps the guard of a direct entry.
    pub forwarded: fn() -> &'static PyFunctionDef,
}

/// The native function of `F`, with this interpreter's docstring.
fn native_function<'py, F: KitFunction>(
    function: Bound<'py, PyCFunction>,
) -> PyResult<Bound<'py, PyCFunction>> {
    match F::doc_id() {
        Some(id) => Ok(docs::function(function.into_any(), id)?.cast_into::<PyCFunction>()?),
        None => Ok(function),
    }
}

/// The function a module exposes for `F`: the native one, or the Python function of its row over it.
fn exposed<'py, F: KitFunction>(m: &Bound<'py, PyModule>) -> PyResult<(String, Bound<'py, PyAny>)> {
    let native: Bound<'py, PyCFunction> =
        native_function::<F>(WrapPyFunctionArg::wrap_pyfunction(m, F::def())?)?;
    let name: String = native.getattr("__name__")?.extract()?;
    match F::row() {
        None => Ok((name, native.into_any())),
        Some(row) => {
            let native: Bound<'py, PyCFunction> =
                WrapPyFunctionArg::wrap_pyfunction(m, (row.forwarded)())?;
            let module = row.module.replacen("pptx", "rusty_pptx", 1);
            let function = mixin::forwarder(
                m.py(),
                row.qualname,
                &module,
                row.name,
                row.params,
                row.ret,
                docs::of_member(m.py(), row.module, row.qualname),
                native.into_any(),
            )?;
            Ok((name, function))
        }
    }
}

/// Adds the class to the module and installs the descriptors the ledger asks of it.
pub fn register<T: KitClass>(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<T>()?;
    let class: Bound<'_, PyType> = m.py().get_type::<T>();
    #[cfg(feature = "test-hooks")]
    record::class(
        class.getattr("__module__")?.extract()?,
        class.getattr("__name__")?.extract()?,
        T::TRACKED,
    );
    // PyO3 leaves an empty string on a class with no doc comment, where CPython has `None`.
    let module = class.getattr("__module__")?.extract::<String>()?;
    // PyO3 makes `tp_name` "module.Name", which CPython words into a missing attribute or a
    // refused operation; assigning `__name__` leaves the name alone there, as upstream's classes
    // have it. A class standing in for a built-in keeps its own (DIV-093).
    if module.starts_with("rusty_pptx") {
        class.setattr("__name__", class.getattr("__name__")?)?;
    }
    let id = format!(
        "{}.{}",
        module.strip_prefix("rusty_").unwrap_or(&module),
        class.getattr("__qualname__")?.extract::<String>()?
    );
    class.setattr("__doc__", docs::of(m.py(), &id))?;
    surface::apply(&class, T::members())?;
    docs::class_members(&class, &id)
}

/// Builds the class of a `#[kit::mixin]` and adds it to the module under its export name.
pub fn register_mixin<M: Mixin>(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_mixin_as::<M>(m, M::spec().export)
}

/// [`register_mixin`] under `name`. A mixin is registered before the classes that name it as a base.
pub fn register_mixin_as<M: Mixin>(m: &Bound<'_, PyModule>, name: &str) -> PyResult<()> {
    let py = m.py();
    let class = mixin::build::<M>(py)?;
    if M::slot().set(py, class.clone().unbind()).is_err() {
        return Err(pyo3::exceptions::PyRuntimeError::new_err(format!(
            "kit::mixin: {name} is registered twice"
        )));
    }
    m.add(name, &class)?;
    if !m.hasattr("_kit_sources")? {
        register_function(m, mixin::_kit_sources_kit)?;
    }
    #[cfg(feature = "test-hooks")]
    {
        record::class(
            class.getattr("__module__")?.extract()?,
            name.to_owned(),
            false,
        );
        for function in mixin::function_names(M::spec()) {
            record::function(function);
        }
    }
    Ok(())
}

/// Sets the generated functions of a `#[kit::mixin(.., onto = Class)]` on that class, which is
/// registered already. The functions keep what a mixin's have: `inspect.isfunction`, the row's
/// parameters, annotations and defaults, CPython's argument errors.
pub fn install<I: mixin::Install>(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    mixin::install::<I>(py)?;
    if !m.hasattr("_kit_sources")? {
        register_function(m, mixin::_kit_sources_kit)?;
    }
    #[cfg(feature = "test-hooks")]
    for function in mixin::function_names(I::spec()) {
        record::function(function);
    }
    Ok(())
}

/// The instance of a kit class that `init` describes. A pyclass instance is made here and nowhere
/// else (`Py::new`, `Bound::new` and `PyClassInitializer::create_class_object` are clippy
/// `disallowed-methods`), so a class that did not go through `#[kit::pyclass]` has no way to
/// become a Python object that the module did not register.
pub fn new<'py, T: KitClass>(
    py: Python<'py>,
    init: impl Into<pyo3::PyClassInitializer<T>>,
) -> PyResult<Bound<'py, T>> {
    Bound::new(py, init)
}

/// Adds the function to the module under its own name.
pub fn register_function<F: KitFunction>(m: &Bound<'_, PyModule>, _marker: F) -> PyResult<()> {
    let (name, function) = exposed::<F>(m)?;
    #[cfg(feature = "test-hooks")]
    record::function(name.clone());
    m.add(name, function)
}

/// Adds the function to the module under `name`.
pub fn register_function_as<F: KitFunction>(
    m: &Bound<'_, PyModule>,
    name: &str,
    _marker: F,
) -> PyResult<()> {
    let (_, function) = exposed::<F>(m)?;
    #[cfg(feature = "test-hooks")]
    record::function(name.to_owned());
    m.add(name, function)
}

/// Makes `factory` the `__new__` of `class` (python-pptx's `_Fill.__new__` picks the class of its
/// result), takes the pyclass `__new__` out of `subclasses` so it cannot shadow it, and, where
/// `inspect` skips a builtin `__new__` (before 3.10), gives `class` the signature of the factory
/// without `cls`, as a Python `__new__` gives it.
pub fn install_factory<F: KitFunction>(
    m: &Bound<'_, PyModule>,
    class: &Bound<'_, pyo3::types::PyType>,
    subclasses: &[Bound<'_, pyo3::types::PyType>],
    marker: F,
) -> PyResult<()> {
    let py = m.py();
    let factory = function_object(py, Some(m), marker)?.into_any();
    class.setattr(
        "__new__",
        py.import("builtins")?
            .getattr("staticmethod")?
            .call1((&factory,))?,
    )?;
    for sub in subclasses {
        if sub.getattr("__dict__")?.contains("__new__")? {
            sub.delattr("__new__")?;
        }
    }
    if py.version_info() < (3, 10) {
        let inspect = py.import("inspect")?;
        let signature = inspect.getattr("signature")?.call1((&factory,))?;
        let parameters: Vec<Bound<'_, PyAny>> = signature
            .getattr("parameters")?
            .call_method0("values")?
            .try_iter()?
            .skip(1)
            .collect::<PyResult<_>>()?;
        let kwargs = pyo3::types::PyDict::new(py);
        kwargs.set_item("parameters", parameters)?;
        class.setattr(
            "__signature__",
            signature.call_method("replace", (), Some(&kwargs))?,
        )?;
    }
    Ok(())
}

/// The function as a Python object that is not put on a module (an argument, a scope entry).
pub fn function_object<'py, F: KitFunction>(
    py: Python<'py>,
    module: Option<&Bound<'py, PyModule>>,
    _marker: F,
) -> PyResult<Bound<'py, PyCFunction>> {
    native_function::<F>(match module {
        Some(m) => WrapPyFunctionArg::wrap_pyfunction(m, F::def())?,
        None => WrapPyFunctionArg::wrap_pyfunction(py, F::def())?,
    })
}

/// Sets a module attribute that is neither a class nor a callable (a version, a flag).
pub fn constant<'py, V: IntoPyObject<'py>>(
    m: &Bound<'py, PyModule>,
    name: &str,
    value: V,
) -> PyResult<()> {
    let value = value
        .into_pyobject(m.py())
        .map_err(Into::into)?
        .into_bound()
        .into_any();
    if value.is_instance_of::<PyType>() || value.is_callable() {
        return Err(pyo3::exceptions::PyTypeError::new_err(format!(
            "{name}: a class or a function reaches the module through kit::register"
        )));
    }
    m.add(name, value)
}

#[cfg(feature = "test-hooks")]
mod record {
    use parking_lot::Mutex;

    static CLASSES: Mutex<Vec<(String, String, bool)>> = Mutex::new(Vec::new());
    static FUNCTIONS: Mutex<Vec<String>> = Mutex::new(Vec::new());

    pub fn class(module: String, name: String, tracked: bool) {
        CLASSES.lock().push((module, name, tracked));
    }

    pub fn function(name: String) {
        FUNCTIONS.lock().push(name);
    }

    pub fn classes() -> Vec<(String, String, bool)> {
        CLASSES.lock().clone()
    }

    pub fn functions() -> Vec<String> {
        FUNCTIONS.lock().clone()
    }
}

/// `(module, name, tracked)` of each class registered so far.
#[cfg(feature = "test-hooks")]
pub fn registered_classes() -> Vec<(String, String, bool)> {
    record::classes()
}

/// The name of each function registered so far.
#[cfg(feature = "test-hooks")]
pub fn registered_functions() -> Vec<String> {
    record::functions()
}
