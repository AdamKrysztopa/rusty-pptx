//! `pptx.shapes.autoshape`: `Adjustment`, `AdjustmentCollection` and `AutoShapeType`. State lives in
//! the instance `__dict__` where upstream keeps it, and numbers are handled with Python's own
//! operators so a stand-in value behaves as it does upstream.

use crate::kit;
use pyo3::exceptions::{PyKeyError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyInt, PyList, PyString, PySuper, PyTuple, PyType};

use crate::convert::percent_format;
use crate::kit::args::unpack2;
use crate::shared::plain_name;

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn module<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    Ok(py.import(name)?.into_any())
}

fn int_of<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    value.py().get_type::<PyInt>().call1((value,))
}

// ------------------------------------------------------------------------------------ Adjustment

/// An adjustment value for an autoshape.
///
/// An adjustment value corresponds to the position of an adjustment handle on an auto shape.
/// Adjustment handles are the small yellow diamond-shaped handles that appear on certain auto
/// shapes and allow the outline of the shape to be adjusted. For example, a rounded rectangle has
/// an adjustment handle that allows the radius of its corner rounding to be adjusted.
///
/// Values are |float| and generally range from 0.0 to 1.0, although the value can be negative or
/// greater than 1.0 in certain circumstances.
#[kit::pyclass(
    name = "Adjustment",
    module = "rusty_pptx.shapes.autoshape",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Adjustment;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.autoshape.Adjustment", gc)]
impl Adjustment {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Adjustment
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let given = kit::bind!("pptx.shapes.autoshape.Adjustment.__init__", args, kwargs)?;
        let [Some(name), Some(def_val), actual] = &given[..] else {
            return Err(wrong_count());
        };
        if !slf.is_exact_instance_of::<Self>() {
            PySuper::new(&py.get_type::<Self>(), slf.as_any())?.call_method0("__init__")?;
        }
        slf.setattr("name", name)?;
        slf.setattr("def_val", def_val)?;
        match actual {
            Some(actual) => slf.setattr("actual", actual),
            None => slf.setattr("actual", py.None()),
        }
    }

    /// Read/write |float| representing normalized adjustment value for this adjustment.
    ///
    /// Actual values are a large-ish integer expressed in shape coordinates, nominally between 0
    /// and 100,000. The effective value is normalized to a corresponding value nominally between
    /// 0.0 and 1.0. Intuitively this represents the proportion of the width or height of the shape
    /// at which the adjustment value is located from its starting point. For simple shapes such as
    /// a rounded rectangle, this intuitive correspondence holds. For more complicated shapes and
    /// at more extreme shape proportions (e.g. width is much greater than height), the value can
    /// become negative or greater than 1.0.
    #[getter]
    fn effective_value<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let actual = slf.getattr("actual")?;
        let raw = if !actual.is_none() {
            slf.getattr("actual")?
        } else {
            slf.getattr("def_val")?
        };
        slf.call_method1("_normalize", (raw,))
    }

    #[setter(effective_value)]
    fn set_effective_value(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let number = module(py, "numbers")?.getattr("Number")?;
        if !value.is_instance(&number)? {
            return Err(PyValueError::new_err(format!(
                "adjustment value must be numeric, got {}",
                value.repr()?.to_cow()?
            )));
        }
        let actual = slf.call_method1("_denormalize", (value,))?;
        slf.setattr("actual", actual)
    }

    /// Return integer corresponding to normalized `raw_value` on unit basis of 100,000.
    ///
    /// See Adjustment.normalize for additional details.
    #[staticmethod]
    #[pyo3(signature = (value))]
    fn _denormalize<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        int_of(&value.mul(100000.0_f64)?)
    }

    /// Return normalized value for `raw_value`.
    ///
    /// A normalized value is a |float| between 0.0 and 1.0 for nominal raw values between 0 and
    /// 100,000. Raw values less than 0 and greater than 100,000 are valid and return values
    /// calculated on the same unit basis of 100,000.
    #[staticmethod]
    #[pyo3(signature = (raw_value))]
    fn _normalize<'py>(raw_value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        raw_value.div(100000.0_f64)
    }

    /// Denormalized effective value.
    ///
    /// Expressed in shape coordinates, this is suitable for using in the XML.
    #[getter]
    fn val<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let actual = slf.getattr("actual")?;
        if !actual.is_none() {
            slf.getattr("actual")
        } else {
            slf.getattr("def_val")
        }
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        crate::convert::default_object_repr(slf.as_any())
    }
}

// ----------------------------------------------------------------------- AdjustmentCollection

/// Sequence of |Adjustment| instances for an auto shape.
///
/// Each represents an available adjustment for a shape of its type. Supports `len()` and indexed
/// access, e.g. `shape.adjustments[1] = 0.15`.
#[kit::pyclass(
    name = "AdjustmentCollection",
    module = "rusty_pptx.shapes.autoshape",
    subclass,
    frozen,
    weakref,
    dict,
    sequence
)]
pub struct AdjustmentCollection;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.autoshape.AdjustmentCollection", gc)]
impl AdjustmentCollection {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        AdjustmentCollection
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [prst_geom] = kit::bind!(
            "pptx.shapes.autoshape.AdjustmentCollection.__init__",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        if !slf.is_exact_instance_of::<Self>() {
            PySuper::new(&slf.py().get_type::<Self>(), slf.as_any())?.call_method0("__init__")?;
        }
        let adjustments = slf.call_method1("_initialized_adjustments", (&prst_geom,))?;
        slf.setattr("_adjustments_", adjustments)?;
        slf.setattr("_prstGeom", prst_geom)
    }

    /// Provides indexed access, (e.g. 'adjustments[9]').
    #[pyo3(signature = (*args, **kwargs))]
    fn __getitem__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [idx] = kit::bind!(
            "pptx.shapes.autoshape.AdjustmentCollection.__getitem__",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        slf.getattr("_adjustments_")?
            .get_item(idx)?
            .getattr("effective_value")
    }

    /// Provides item assignment via an indexed expression, e.g. `adjustments[9] = 999.9`.
    ///
    /// Causes all adjustment values in collection to be written to the XML.
    #[pyo3(signature = (*args, **kwargs))]
    fn __setitem__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [idx, value] = kit::bind!(
            "pptx.shapes.autoshape.AdjustmentCollection.__setitem__",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        slf.getattr("_adjustments_")?
            .get_item(idx)?
            .setattr("effective_value", value)?;
        slf.call_method0("_rewrite_guides")?;
        Ok(())
    }

    /// Return an initialized list of adjustment values based on the contents of `prstGeom`.
    #[pyo3(signature = (*args, **kwargs))]
    fn _initialized_adjustments<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [prst_geom] = kit::bind!(
            "pptx.shapes.autoshape.AdjustmentCollection._initialized_adjustments",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let prst_geom = &prst_geom;
        if prst_geom.is_none() {
            return Ok(PyList::empty(py).into_any());
        }
        let autoshape = py.import("rusty_pptx.shapes.autoshape")?;
        let davs = autoshape.getattr("AutoShapeType")?.call_method1(
            "default_adjustment_values",
            (crate::shapes::read_member(prst_geom, "prst")?,),
        )?;
        let adjustment = autoshape.getattr("Adjustment")?;
        let adjustments = PyList::empty(py);
        for dav in crate::kit::iter::interruptible(&davs)? {
            let (name, def_val) = unpack2(&dav?)?;
            adjustments.append(adjustment.call1((name, def_val))?)?;
        }
        slf.call_method1(
            "_update_adjustments_with_actuals",
            (
                &adjustments,
                crate::shapes::read_member(prst_geom, "gd_lst")?,
            ),
        )?;
        Ok(adjustments.into_any())
    }

    /// Write `a:gd` elements to the XML, one for each adjustment value.
    ///
    /// Any existing guide elements are overwritten.
    fn _rewrite_guides(slf: &Bound<'_, Self>) -> PyResult<()> {
        let py = slf.py();
        let guides = PyList::empty(py);
        for adj in crate::kit::iter::interruptible(&slf.getattr("_adjustments_")?)? {
            let adj = adj?;
            guides.append((adj.getattr("name")?, adj.getattr("val")?))?;
        }
        slf.getattr("_prstGeom")?
            .call_method1("rewrite_guides", (guides,))?;
        Ok(())
    }

    /// Update |Adjustment| instances in `adjustments` with actual values held in `guides`.
    ///
    /// `guides` is a list of `a:gd` elements. Guides with a name that does not match an adjustment
    /// object are skipped.
    #[staticmethod]
    #[pyo3(signature = (adjustments, guides))]
    fn _update_adjustments_with_actuals(
        adjustments: &Bound<'_, PyAny>,
        guides: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = adjustments.py();
        let by_name = PyDict::new(py);
        for adj in crate::kit::iter::interruptible(adjustments)? {
            let adj = adj?;
            by_name.set_item(adj.getattr("name")?, &adj)?;
        }
        for gd in crate::kit::iter::interruptible(guides)? {
            let gd = gd?;
            let name = crate::shapes::read_member(&gd, "name")?;
            let tail = crate::shapes::read_member(&gd, "fmla")?.get_item(
                py.get_type::<pyo3::types::PySlice>()
                    .call1((4, py.None(), py.None()))?,
            )?;
            let actual = int_of(&tail)?;
            let adjustment = match by_name.get_item(&name) {
                Ok(Some(adjustment)) => adjustment,
                Ok(None) => continue,
                Err(e) if e.is_instance_of::<PyKeyError>(py) => continue,
                Err(e) => return Err(e),
            };
            adjustment.setattr("actual", actual)?;
        }
        Ok(())
    }

    /// Sequence of |Adjustment| objects contained in collection.
    #[getter]
    fn _adjustments<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        py.get_type::<PyTuple>()
            .call1((slf.getattr("_adjustments_")?,))
    }

    /// Implement built-in function len()
    #[replaces(1)]
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        slf.getattr("_adjustments_")?.len()
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        crate::convert::default_object_repr(slf.as_any())
    }
}

// --------------------------------------------------------------------------------- AutoShapeType

#[kit::pyclass(
    name = "AutoShapeType",
    module = "rusty_pptx.shapes.autoshape",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct AutoShapeTypeBase;

fn spec_types<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    py.import("rusty_pptx.spec")?.getattr("autoshape_types")
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.autoshape.AutoShapeType", gc)]
impl AutoShapeTypeBase {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        AutoShapeTypeBase
    }

    /// Initialize attributes from constant values in `pptx.spec`.
    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [id] = kit::bind!("pptx.shapes.autoshape.AutoShapeType.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        if slf.hasattr("_loaded")? {
            return Ok(());
        }
        let types = spec_types(py)?;
        if !types.contains(&id)? {
            let text = percent_format(
                py,
                "no autoshape type with id '%s' in pptx.spec.autoshape_types",
                &id,
            )?;
            return Err(PyKeyError::new_err(
                text.cast::<PyString>()?.to_cow()?.into_owned(),
            ));
        }
        let autoshape_type = types.get_item(&id)?;
        slf.setattr("_autoshape_type_id", &id)?;
        slf.setattr("_basename", autoshape_type.get_item("basename")?)?;
        slf.setattr("_loaded", true)?;
        // Build a hash lookup whose values are the catalog's own keys. A linear
        // scan would invoke equality for keys with unrelated hashes.
        if let Ok(types) = types.cast::<PyDict>() {
            let canonical = PyDict::new(py);
            for key in types.keys() {
                canonical.set_item(&key, &key)?;
            }
            if let Some(key) = canonical.get_item(&id)? {
                slf.get_type().getattr("_instances")?.set_item(key, slf)?;
            }
        }
        Ok(())
    }

    /// MSO_AUTO_SHAPE_TYPE enumeration member identifying this auto shape type.
    #[getter]
    fn autoshape_type_id<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_autoshape_type_id")
    }

    /// Base of shape name for this auto shape type.
    ///
    /// A shape name is like "Rounded Rectangle 7" and appears as an XML attribute for example at
    /// `p:sp/p:nvSpPr/p:cNvPr{name}`. This basename value is the name less the distinguishing
    /// integer. This value is escaped because at least one autoshape-type name includes double
    /// quotes ('"No" Symbol').
    #[getter]
    fn basename<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let entities = PyDict::new(py);
        entities.set_item("\"", "&quot;")?;
        py.import("xml.sax.saxutils")?
            .getattr("escape")?
            .call1((slf.getattr("_basename")?, entities))
    }

    /// Sequence of (name, value) pair adjustment value defaults for `prst` autoshape-type.
    #[classmethod]
    #[pyo3(signature = (prst))]
    fn default_adjustment_values<'py>(
        cls: &Bound<'py, PyType>,
        prst: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        spec_types(cls.py())?.get_item(prst)?.get_item("avLst")
    }

    /// Select auto shape type with matching `prst`.
    ///
    /// e.g. `MSO_SHAPE.RECTANGLE` corresponding to preset geometry keyword `"rect"`.
    #[classmethod]
    #[pyo3(signature = (prst))]
    fn id_from_prst<'py>(
        cls: &Bound<'py, PyType>,
        prst: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        cls.py()
            .import("rusty_pptx.enum.shapes")?
            .getattr("MSO_AUTO_SHAPE_TYPE")?
            .call_method1("from_xml", (prst,))
    }

    /// Preset geometry identifier string for this auto shape. Used in the
    /// `prst` attribute of `a:prstGeom` element to specify the geometry
    /// to be used in rendering the shape, for example `'roundRect'`.
    #[getter]
    fn prst<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.py()
            .import("rusty_pptx.enum.shapes")?
            .getattr("MSO_AUTO_SHAPE_TYPE")?
            .call_method1("to_xml", (slf.getattr("_autoshape_type_id")?,))
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        crate::convert::default_object_repr(slf.as_any())
    }
}

/// `AutoShapeType.__new__`: only create a new instance on the first call for an id; after that,
/// use the cached instance.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.shapes.autoshape.AutoShapeType.__new__")]
#[pyo3(name = "__new__", signature = (*args, **kwargs))]
fn autoshape_type_new<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [cls, autoshape_type_id] =
        kit::bind!("pptx.shapes.autoshape.AutoShapeType.__new__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
    let cls = cls.cast::<PyType>()?;
    let autoshape_type_id = &autoshape_type_id;
    let instances = cls.getattr("_instances")?;
    if instances.contains(autoshape_type_id)? {
        return instances.get_item(autoshape_type_id);
    }
    kit::surface::allocate::<AutoShapeTypeBase>(cls)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register::<Adjustment>(m)?;
    kit::register::<AdjustmentCollection>(m)?;
    kit::register::<AutoShapeTypeBase>(m)?;
    plain_name(&py.get_type::<Adjustment>())?;
    plain_name(&py.get_type::<AdjustmentCollection>())?;
    plain_name(&py.get_type::<AutoShapeTypeBase>())?;
    let class = py.get_type::<AutoShapeTypeBase>();
    class.setattr("_instances", PyDict::new(py))?;
    class.setattr(
        "__new__",
        py.import("builtins")?
            .getattr("staticmethod")?
            .call1((kit::function_object(py, Some(m), autoshape_type_new_kit)?,))?,
    )?;
    Ok(())
}
