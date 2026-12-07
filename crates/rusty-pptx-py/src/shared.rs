//! `pptx.shared`: the proxy bases of everything that wraps an oxml element. A proxy holds its
//! element (and, for a part's root, the part) and is equal to any proxy of the same element.

use crate::kit;
use parking_lot::Mutex;
use pyo3::exceptions::PyAttributeError;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple, PyType};

use crate::locks::put;

fn unreachable_arity() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn unset(slf: &Bound<'_, PyAny>, name: &str) -> PyErr {
    let class = slf
        .get_type()
        .name()
        .map_or_else(|_| "object".to_owned(), |n| n.to_string());
    crate::missing(&class, name)
}

/// These chart proxies are not covered by the approved native-field divergences.
fn chart_proxy_uses_dict(slf: &Bound<'_, PyAny>) -> bool {
    slf.is_instance_of::<crate::chart_marker::Marker>()
        || slf.is_instance_of::<crate::chart_title::ChartTitle>()
        || slf.is_instance_of::<crate::chart_axis::AxisTitle>()
        || slf.is_instance_of::<crate::chart_axis::MajorGridlines>()
        || slf.is_instance_of::<crate::chtfmt::ChartFormat>()
        || slf.is_instance_of::<crate::chart_chart::Chart>()
}

fn dict_field(slf: &Bound<'_, PyAny>, name: &str) -> PyResult<Py<PyAny>> {
    let dict = slf.getattr("__dict__")?.cast_into::<PyDict>()?;
    dict.get_item(name)?
        .map(Bound::unbind)
        .ok_or_else(|| unset(slf, name))
}

/// The attributes upstream keeps in a proxy's `__dict__` that some proxy classes hold natively.
const STORED: [&str; 5] = ["_element", "_parent", "_part", "_p", "_r"];

/// The `__getstate__` of a proxy: its `__dict__` and the natively held attributes, which
/// `copyreg` assigns on the object it makes. Without it a class with native fields "cannot be
/// pickled", so `copy.copy` fails where it copies upstream.
pub(crate) fn proxy_state<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
    let py = slf.py();
    let _reentry = crate::kit::recursion::Reentry::enter(py)?;
    let own = slf.getattr(intern!(py, "__dict__"))?;
    let held = PyDict::new(py);
    for name in STORED {
        if own.contains(name)? {
            continue;
        }
        match slf.getattr(name) {
            Ok(value) => held.set_item(name, value)?,
            Err(e) if e.is_instance_of::<PyAttributeError>(py) => {}
            Err(e) => return Err(e),
        }
    }
    PyTuple::new(py, [own, held.into_any()])
}

/// Base class for lxml element proxy classes.
#[kit::pyclass(
    name = "ElementProxy",
    module = "rusty_pptx.shared",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ElementProxy {
    element: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl Drop for ElementProxy {
    fn drop(&mut self) {
        if let Some(element) = self.element.get_mut().take() {
            kit::gc::release(element);
        }
    }
}

impl ElementProxy {
    pub(crate) fn blank() -> ElementProxy {
        ElementProxy {
            written: crate::kit::gc::Written::new(),
            element: Mutex::new(None),
        }
    }

    pub(crate) fn held_element(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        if chart_proxy_uses_dict(slf.as_any()) {
            return dict_field(slf.as_any(), "_element");
        }
        let py = slf.py();
        slf.get()
            .element
            .lock()
            .as_ref()
            .map(|e| e.clone_ref(py))
            .ok_or_else(|| unset(slf.as_any(), "_element"))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shared.ElementProxy", gc)]
impl ElementProxy {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        ElementProxy::blank()
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [element] = kit::bind!("pptx.shared.ElementProxy.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| unreachable_arity())?;
        slf.setattr("_element", element)
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        proxy_state(slf.as_any())
    }

    /// Return |True| if this proxy object refers to the same oxml element as does *other*.
    ///
    /// ElementProxy objects are value objects and should maintain no mutable local state.
    /// Equality for proxy objects is defined as referring to the same XML element, whether or not
    /// they are the same proxy object instance.
    fn __eq__(slf: &Bound<'_, Self>, other: &Bound<'_, PyAny>) -> PyResult<bool> {
        if !other.is_instance_of::<ElementProxy>() {
            return Ok(false);
        }
        Ok(slf.getattr("_element")?.is(&other.getattr("_element")?))
    }

    fn __ne__(slf: &Bound<'_, Self>, other: &Bound<'_, PyAny>) -> PyResult<bool> {
        if !other.is_instance_of::<ElementProxy>() {
            return Ok(true);
        }
        Ok(!slf.getattr("_element")?.is(&other.getattr("_element")?))
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, pyo3::types::PyString>> {
        crate::convert::default_object_repr(slf.as_any())
    }

    /// The lxml element proxied by this object.
    #[getter]
    fn element(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        ElementProxy::held_element(slf)
    }

    #[getter]
    #[frameless]
    fn _element(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        ElementProxy::held_element(slf)
    }

    #[setter(_element)]
    #[frameless]
    fn replace_element(slf: &Bound<'_, Self>, value: Py<PyAny>) -> PyResult<()> {
        if chart_proxy_uses_dict(slf.as_any()) {
            return slf.getattr("__dict__")?.set_item("_element", value);
        }
        drop(put(&slf.get().element, Some(value)));
        Ok(())
    }
}

/// Provides common members for proxy-objects that wrap a part's root element, e.g. `p:sld`.
#[kit::pyclass(
    name = "PartElementProxy",
    module = "rusty_pptx.shared",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct PartElementProxy {
    part: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl Drop for PartElementProxy {
    fn drop(&mut self) {
        if let Some(part) = self.part.get_mut().take() {
            kit::gc::release(part);
        }
    }
}

impl PartElementProxy {
    pub(crate) fn blank() -> PartElementProxy {
        PartElementProxy {
            written: crate::kit::gc::Written::new(),
            part: Mutex::new(None),
        }
    }

    pub(crate) fn held_part(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        if slf.is_instance_of::<crate::chart_chart::Chart>() {
            return dict_field(slf.as_any(), "_part");
        }
        let py = slf.py();
        slf.get()
            .part
            .lock()
            .as_ref()
            .map(|p| p.clone_ref(py))
            .ok_or_else(|| unset(slf.as_any(), "_part"))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shared.PartElementProxy", gc)]
impl PartElementProxy {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(PartElementProxy::blank())
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [element, part] = kit::bind!("pptx.shared.PartElementProxy.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| unreachable_arity())?;
        slf.setattr("_element", element)?;
        slf.setattr("_part", part)
    }

    /// The package part containing this object.
    #[getter]
    fn part(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        PartElementProxy::held_part(slf)
    }

    #[getter]
    #[frameless]
    fn _part(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        PartElementProxy::held_part(slf)
    }

    #[setter(_part)]
    #[frameless]
    fn replace_part(slf: &Bound<'_, Self>, value: Py<PyAny>) -> PyResult<()> {
        if slf.is_instance_of::<crate::chart_chart::Chart>() {
            return slf.getattr("__dict__")?.set_item("_part", value);
        }
        drop(put(&slf.get().part, Some(value)));
        Ok(())
    }
}

/// Provides access to ancestor objects and part.
#[kit::pyclass(
    name = "ParentedElementProxy",
    module = "rusty_pptx.shared",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct ParentedElementProxy {
    parent: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl Drop for ParentedElementProxy {
    fn drop(&mut self) {
        if let Some(parent) = self.parent.get_mut().take() {
            crate::kit::gc::release(parent);
        }
    }
}

impl ParentedElementProxy {
    pub(crate) fn blank() -> ParentedElementProxy {
        ParentedElementProxy {
            written: crate::kit::gc::Written::new(),
            parent: Mutex::new(None),
        }
    }

    pub(crate) fn held_parent(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        slf.get()
            .parent
            .lock()
            .as_ref()
            .map(|p| p.clone_ref(py))
            .ok_or_else(|| unset(slf.as_any(), "_parent"))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shared.ParentedElementProxy", gc)]
impl ParentedElementProxy {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(ParentedElementProxy::blank())
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [element, parent] =
            kit::bind!("pptx.shared.ParentedElementProxy.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| unreachable_arity())?;
        slf.setattr("_element", element)?;
        slf.setattr("_parent", parent)
    }

    /// The ancestor proxy object to this one.
    ///
    /// For example, the parent of a shape is generally the |SlideShapes| object that contains it.
    #[getter]
    fn parent(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        ParentedElementProxy::held_parent(slf)
    }

    #[getter]
    #[frameless]
    fn _parent(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        ParentedElementProxy::held_parent(slf)
    }

    #[setter(_parent)]
    #[frameless]
    fn replace_parent(slf: &Bound<'_, Self>, value: Py<PyAny>) -> PyResult<()> {
        drop(put(&slf.get().parent, Some(value)));
        Ok(())
    }

    /// The package part containing this object.
    #[getter]
    fn part<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::shapes::part_of(slf.as_any(), false)
    }
}

/// CPython words some errors (the unhashable type) from `tp_name`, which for a native class is
/// `module.Name`; assigning the class its own `__name__` makes it the plain name of a Python class.
pub(crate) fn plain_name(class: &Bound<'_, PyType>) -> PyResult<()> {
    class.setattr("__name__", class.getattr("__name__")?)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register::<ElementProxy>(m)?;
    kit::register::<PartElementProxy>(m)?;
    kit::register::<ParentedElementProxy>(m)?;
    let base = py.get_type::<ElementProxy>();
    plain_name(&base)?;
    plain_name(&py.get_type::<PartElementProxy>())?;
    plain_name(&py.get_type::<ParentedElementProxy>())?;
    base.setattr("__hash__", py.None())?;
    Ok(())
}
