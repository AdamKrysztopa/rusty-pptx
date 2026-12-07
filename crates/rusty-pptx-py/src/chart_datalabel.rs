//! `pptx.chart.datalabel`: `DataLabels` and `DataLabel`.

use crate::kit;
use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyString, PyTuple};
use rusty_pptx_core::chart::datalabel::{
    DataLabel as CoreLabel, DataLabels as CoreLabels, PointLabel, Show,
};
use rusty_pptx_core::oxml::pyval::PyVal;
use rusty_pptx_core::oxml::schema_generated::ENUM_XL_DATA_LABEL_POSITION;
use rusty_pptx_core::oxml::{CLASSES, EnumMember, SimpleType, engine};

use crate::chart_part::{super_init, wrong_count};
use crate::element::{Element, enum_val_from_py, int_val_from_py, val_from_py, wrap};
use crate::kit::recursion::Hops;
use crate::oxml_hand::HandMethod;
use crate::shared::plain_name;
use crate::slide::{element_attr, ours};

fn module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.datalabel")
}

/// Whether nothing was assigned on this element object. Upstream calls an element's methods by
/// name, so an element carrying its own gets upstream's statements instead of a typed arm.
pub(crate) fn untouched(el: &Bound<'_, Element>) -> PyResult<bool> {
    Ok(el.getattr("__dict__")?.cast::<PyDict>()?.is_empty())
}

/// `obj` when it is the untouched package element python-pptx makes of class `class`. A typed
/// core arm is written for one class; any other object gets upstream's own statements.
pub(crate) fn of_class<'py>(
    obj: &Bound<'py, PyAny>,
    class: &str,
) -> PyResult<Option<Bound<'py, Element>>> {
    let Some(el) = ours(obj) else {
        return Ok(None);
    };
    let found = el.get().read(obj.py(), engine::class_of)?;
    let fits = found.is_some_and(|c| CLASSES[c].name == class) && untouched(&el)?;
    Ok(fits.then_some(el))
}

// Frames python-pptx is inside below the proxy's own member when it asks something of a user's
// value; each count is the call chain named, and `tests/chart/test_datalabel_legend_binding.py`
// compares the depth reached with it.
/// `ser.get_dLbl`, `dLbls.get_dLbl_for_point`.
const INDEX_FORMAT: usize = 2;
/// `get_or_add_dLbl`, `get_or_add_dLbl_for_point`, `_insert_dLbl_in_sequence`, the setter of
/// `c:idx/@val`, `to_xml`, `convert_to_xml`.
const INDEX_WRITE: usize = 6;
/// The attribute setter, as it compares the value with its default.
pub(crate) const ATTRIBUTE: usize = 1;
/// The attribute setter, `to_xml` of the enum class.
pub(crate) const ENUM_VALUE: usize = 2;
/// The attribute setter, `to_xml`, `validate` or `convert_to_xml`.
const BOOL_VALUE: usize = 3;

/// Runs `f` with `frames` more frames below this entry.
pub(crate) fn below<T>(
    py: Python<'_>,
    frames: usize,
    f: impl FnOnce() -> PyResult<T>,
) -> PyResult<T> {
    let mut hops = Hops::begin();
    for _ in 0..frames {
        hops.hop(py)?;
    }
    f()
}

/// The wrapper of a node just reached in `el`'s document. It keeps the node alive and follows it,
/// so Python code run before the next step may move or detach it.
pub(crate) fn held<'py>(
    el: &Bound<'py, Element>,
    node: rusty_pptx_core::xml::NodeId,
) -> PyResult<Bound<'py, Element>> {
    Ok(wrap(el.py(), &el.get().loc(), node)?.cast_into::<Element>()?)
}

fn position_object<'py>(
    py: Python<'py>,
    member: Option<&'static EnumMember>,
) -> PyResult<Bound<'py, PyAny>> {
    match member {
        Some(m) => crate::values::xml_enum_member(py, &ENUM_XL_DATA_LABEL_POSITION, m),
        None => Ok(py.None().into_bound(py)),
    }
}

fn position_value(value: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    let (py, class) = (value.py(), "XL_DATA_LABEL_POSITION");
    below(py, ENUM_VALUE, || {
        enum_val_from_py(py, "rusty_pptx.enum.chart", class, value)
    })
}

/// What `c:numFmt.formatCode = value` takes: a str, or a refusal naming the type alone.
fn format_code(value: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    if value.is_instance_of::<PyString>() {
        return val_from_py(value);
    }
    refused_by_type(value)
}

/// A value a simple type refuses with a message naming its type, so nothing else is asked of
/// it. `tp_name` stays empty: finding it runs `re` on the value, which can call its code.
pub(crate) fn refused_by_type(value: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    Ok(PyVal::Other {
        type_repr: crate::convert::upstream_type_str(value)?
            .to_cow()?
            .into_owned(),
        repr: String::new().into(),
        str: String::new().into(),
        tp_name: String::new(),
        buffer: false,
    })
}

/// What `c:numFmt.sourceLinked = value` writes, asked in upstream's order: `value == None`, the
/// attribute's default, then `value in (True, False)`, whose dict lookup picks the text. A value
/// that is neither is refused here, because its text is the interpreter's and may not be one core
/// can hold (a lone surrogate).
fn linked_value(value: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    let py = value.py();
    if value.is_none() || value.is_instance_of::<PyBool>() {
        return val_from_py(value);
    }
    if below(py, ATTRIBUTE, || value.eq(py.None()))? {
        return Ok(PyVal::None);
    }
    if below(py, BOOL_VALUE, || {
        PyTuple::new(py, [true, false])?.contains(value)
    })? {
        let texts = PyDict::new(py);
        texts.set_item(true, true)?;
        texts.set_item(false, false)?;
        let on = below(py, BOOL_VALUE, || texts.as_any().get_item(value))?;
        return Ok(PyVal::Bool(on.extract()?));
    }
    let message = below(py, BOOL_VALUE, || {
        let template = "only True or False (and possibly None) may be assigned, got '%s'";
        Ok(PyString::new(py, template).rem(value)?.unbind())
    })?;
    Err(PyTypeError::new_err(message))
}

/// `self._element.get_or_add_<child>().val`.
fn show<'py>(
    slf: &Bound<'py, PyAny>,
    which: Show,
    get_or_add: &'static str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    let Some(el) = of_class(&element, "CT_DLbls")? else {
        return element.call_method0(get_or_add)?.getattr("val");
    };
    let on = el
        .get()
        .write(py, move |doc, n| CoreLabels(n).show(doc, which))?;
    Ok(PyBool::new(py, on).to_owned().into_any())
}

/// `self._element.get_or_add_<child>().val = bool(value)`.
fn set_show(
    slf: &Bound<'_, PyAny>,
    which: Show,
    get_or_add: &'static str,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = slf.py();
    let on = value.is_truthy()?;
    let element = element_attr(slf)?;
    let Some(el) = of_class(&element, "CT_DLbls")? else {
        let child = element.call_method0(get_or_add)?;
        return child.setattr("val", PyBool::new(py, on).as_any());
    };
    el.get()
        .write(py, move |doc, n| CoreLabels(n).set_show(doc, which, on))
}

/// An index whose `"%d" % idx` and written value core makes without running Python code. A `str`
/// is not one: it may hold what core cannot, and upstream only ever refuses it.
fn plain(idx: &Bound<'_, PyAny>) -> bool {
    idx.is_none()
        || idx.is_instance_of::<PyBool>()
        || idx.is_exact_instance_of::<PyInt>()
        || idx.is_exact_instance_of::<PyFloat>()
}

/// `"%d" % idx`, by the interpreter.
fn index_text(idx: &Bound<'_, PyAny>) -> PyResult<String> {
    PyString::new(idx.py(), "%d").rem(idx)?.extract()
}

fn check_index(value: &PyVal) -> rusty_pptx_core::error::Result<()> {
    SimpleType::XsdUnsignedInt.to_xml(value).map(drop)
}

/// What `c:idx.val = idx` writes. An object that is no integer is refused by its type alone.
fn index_value(idx: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    if !idx.is_instance_of::<PyInt>() {
        let integral = idx.py().import("numbers")?.getattr("Integral")?;
        if !idx.is_instance(&integral)? {
            return refused_by_type(idx);
        }
    }
    int_val_from_py(idx, check_index)
}

/// `ser.get_dLbl(idx)` on a series element.
fn d_lbl_in<'py>(
    ser: &Bound<'py, Element>,
    idx: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = ser.py();
    let (holder, found) = if plain(idx) {
        let idx = val_from_py(idx)?;
        let found = ser
            .get()
            .read(py, move |doc, n| CoreLabel { ser: n, idx: &idx }.d_lbl(doc))?;
        (ser.clone(), found)
    } else {
        let Some(d_lbls) = ser.get().read(py, CoreLabel::d_lbls)? else {
            return Ok(py.None().into_bound(py));
        };
        let d_lbls = held(ser, d_lbls)?;
        let text = below(py, INDEX_FORMAT, || index_text(idx))?;
        let found = d_lbls
            .get()
            .read(py, move |doc, n| CoreLabel::find_in(doc, n, &text))?;
        (d_lbls, found)
    };
    match found {
        Some(node) => wrap(py, &holder.get().loc(), node),
        None => Ok(py.None().into_bound(py)),
    }
}

/// `ser.get_or_add_dLbl(idx)` on a series element.
fn get_or_add_d_lbl_in<'py>(
    ser: &Bound<'py, Element>,
    idx: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = ser.py();
    if plain(idx) {
        let idx = val_from_py(idx)?;
        let node = ser.get().write(py, move |doc, n| {
            CoreLabel { ser: n, idx: &idx }.get_or_add_d_lbl(doc)
        })?;
        return wrap(py, &ser.get().loc(), node);
    }
    let d_lbls = ser.get().write(py, CoreLabel::d_lbls_target)?;
    let d_lbls = held(ser, d_lbls)?;
    let text = below(py, INDEX_FORMAT, || index_text(idx))?;
    let found = d_lbls
        .get()
        .read(py, move |doc, n| CoreLabel::find_in(doc, n, &text))?;
    let node = match found {
        Some(node) => node,
        None => {
            let value = below(py, INDEX_WRITE, || index_value(idx))?;
            d_lbls
                .get()
                .write(py, move |doc, n| CoreLabel::insert_in(doc, n, &value))?
        }
    };
    wrap(py, &d_lbls.get().loc(), node)
}

/// `self._ser.<method>(self._idx)`, from core when `_ser` is a series element.
fn series_label<'py>(
    slf: &Bound<'py, PyAny>,
    method: &'static str,
    native: fn(&Bound<'py, Element>, &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let ser = slf.getattr("_ser")?;
    let bound = ser.getattr(method)?;
    let idx = slf.getattr("_idx")?;
    // the typed arm stands for the package's own method alone
    match of_class(&ser, "CT_SeriesComposite")? {
        Some(ser) if bound.is_instance_of::<HandMethod>() => native(&ser, &idx),
        _ => bound.call1((idx,)),
    }
}

/// `dLbl = self._get_or_add_dLbl()`, its `c:spPr` and `c:txPr` removed, then `dLbl.<then>()`.
fn text_target<'py>(
    slf: &Bound<'py, PyAny>,
    native: fn(
        PointLabel,
        &mut rusty_pptx_core::xml::Document,
    ) -> rusty_pptx_core::error::Result<rusty_pptx_core::xml::NodeId>,
    then: &'static str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let d_lbl = slf.call_method0("_get_or_add_dLbl")?;
    let Some(el) = of_class(&d_lbl, "CT_DLbl")? else {
        d_lbl.call_method0("_remove_spPr")?;
        d_lbl.call_method0("_remove_txPr")?;
        return d_lbl.call_method0(then);
    };
    let node = el
        .get()
        .write(py, move |doc, n| native(PointLabel(n), doc))?;
    wrap(py, &el.get().loc(), node)
}

/// Provides access to properties of data labels for a plot or a series.
#[kit::pyclass(
    name = "DataLabels",
    module = "rusty_pptx.chart.datalabel",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct DataLabels;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.datalabel.DataLabels", gc)]
impl DataLabels {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        DataLabels
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [d_lbls] = kit::bind!("pptx.chart.datalabel.DataLabels.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let py = slf.py();
        super_init(
            slf.as_any(),
            &py.get_type::<DataLabels>(),
            PyTuple::empty(py),
        )?;
        slf.setattr("_element", d_lbls)
    }

    #[getter]
    fn number_format<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_DLbls")? else {
            let num_fmt = element.getattr("numFmt")?;
            return if num_fmt.is_none() {
                Ok(PyString::new(py, "General").into_any())
            } else {
                num_fmt.getattr("formatCode")
            };
        };
        let code = el
            .get()
            .read(py, |doc, n| CoreLabels(n).number_format(doc))?;
        Ok(PyString::new(py, &code).into_any())
    }

    #[setter(number_format)]
    fn set_number_format(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        match of_class(&element, "CT_DLbls")? {
            Some(el) => {
                let num_fmt = el
                    .get()
                    .write(py, |doc, n| CoreLabels(n).begin_number_format(doc))?;
                let num_fmt = held(&el, num_fmt)?;
                let code = format_code(value)?;
                num_fmt.get().write(py, move |doc, n| {
                    CoreLabels::finish_format_code(doc, n, &code)
                })?;
            }
            None => element
                .call_method0("get_or_add_numFmt")?
                .setattr("formatCode", value)?,
        }
        slf.setattr("number_format_is_linked", false)
    }

    #[getter]
    fn number_format_is_linked<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let linked = PyBool::new(py, true).to_owned().into_any();
        let Some(el) = of_class(&element, "CT_DLbls")? else {
            let num_fmt = element.getattr("numFmt")?;
            if num_fmt.is_none() || num_fmt.getattr("sourceLinked")?.is_none() {
                return Ok(linked);
            }
            return num_fmt.getattr("sourceLinked");
        };
        let on = el
            .get()
            .read(py, |doc, n| CoreLabels(n).number_format_is_linked(doc))?;
        Ok(PyBool::new(py, on).to_owned().into_any())
    }

    #[setter(number_format_is_linked)]
    fn set_number_format_is_linked(
        slf: &Bound<'_, Self>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_DLbls")? else {
            let num_fmt = element.call_method0("get_or_add_numFmt")?;
            return num_fmt.setattr("sourceLinked", value);
        };
        let num_fmt = el
            .get()
            .write(py, |doc, n| CoreLabels(n).begin_number_format(doc))?;
        let num_fmt = held(&el, num_fmt)?;
        let value = linked_value(value)?;
        num_fmt.get().write(py, move |doc, n| {
            CoreLabels::finish_number_format_is_linked(doc, n, &value)
        })
    }

    #[getter]
    fn position<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_DLbls")? else {
            let pos = element.getattr("dLblPos")?;
            return if pos.is_none() {
                Ok(pos)
            } else {
                pos.getattr("val")
            };
        };
        let member = el.get().read(py, |doc, n| CoreLabels(n).position(doc))?;
        position_object(py, member)
    }

    #[setter(position)]
    fn set_position(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        if value.is_none() {
            return match of_class(&element, "CT_DLbls")? {
                Some(el) => el
                    .get()
                    .write(py, |doc, n| CoreLabels(n).remove_position(doc)),
                None => element.call_method0("_remove_dLblPos").map(drop),
            };
        }
        let Some(el) = of_class(&element, "CT_DLbls")? else {
            let pos = element.call_method0("get_or_add_dLblPos")?;
            return pos.setattr("val", value);
        };
        let pos = el
            .get()
            .write(py, |doc, n| CoreLabels(n).begin_position(doc))?;
        let pos = held(&el, pos)?;
        let value = position_value(value)?;
        pos.get().write(py, move |doc, n| {
            CoreLabels::finish_position(doc, n, &value)
        })
    }

    #[getter]
    fn show_category_name<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        show(slf.as_any(), Show::CategoryName, "get_or_add_showCatName")
    }

    #[setter(show_category_name)]
    fn set_show_category_name(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_show(
            slf.as_any(),
            Show::CategoryName,
            "get_or_add_showCatName",
            value,
        )
    }

    #[getter]
    fn show_legend_key<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        show(slf.as_any(), Show::LegendKey, "get_or_add_showLegendKey")
    }

    #[setter(show_legend_key)]
    fn set_show_legend_key(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_show(
            slf.as_any(),
            Show::LegendKey,
            "get_or_add_showLegendKey",
            value,
        )
    }

    #[getter]
    fn show_percentage<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        show(slf.as_any(), Show::Percentage, "get_or_add_showPercent")
    }

    #[setter(show_percentage)]
    fn set_show_percentage(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_show(
            slf.as_any(),
            Show::Percentage,
            "get_or_add_showPercent",
            value,
        )
    }

    #[getter]
    fn show_series_name<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        show(slf.as_any(), Show::SeriesName, "get_or_add_showSerName")
    }

    #[setter(show_series_name)]
    fn set_show_series_name(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_show(
            slf.as_any(),
            Show::SeriesName,
            "get_or_add_showSerName",
            value,
        )
    }

    #[getter]
    fn show_value<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        show(slf.as_any(), Show::Value, "get_or_add_showVal")
    }

    #[setter(show_value)]
    fn set_show_value(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_show(slf.as_any(), Show::Value, "get_or_add_showVal", value)
    }
}

/// The data label associated with an individual data point.
#[kit::pyclass(
    name = "DataLabel",
    module = "rusty_pptx.chart.datalabel",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct DataLabel;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.datalabel.DataLabel", gc)]
impl DataLabel {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        DataLabel
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [ser, idx] = kit::bind!("pptx.chart.datalabel.DataLabel.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let py = slf.py();
        super_init(
            slf.as_any(),
            &py.get_type::<DataLabel>(),
            PyTuple::empty(py),
        )?;
        slf.setattr("_ser", &ser)?;
        slf.setattr("_element", ser)?;
        slf.setattr("_idx", idx)
    }

    #[getter]
    fn has_text_frame(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let py = slf.py();
        let d_lbl = slf.getattr("_dLbl")?;
        if d_lbl.is_none() {
            return Ok(false);
        }
        match of_class(&d_lbl, "CT_DLbl")? {
            Some(el) => el.get().read(py, |doc, n| PointLabel(n).has_rich(doc)),
            None => d_lbl.call_method1("xpath", ("c:tx/c:rich",))?.is_truthy(),
        }
    }

    #[setter(has_text_frame)]
    fn set_has_text_frame(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let method = if value.is_truthy()? {
            "_get_or_add_tx_rich"
        } else {
            "_remove_tx_rich"
        };
        slf.call_method0(method).map(drop)
    }

    #[getter]
    fn position<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let d_lbl = slf.getattr("_dLbl")?;
        if d_lbl.is_none() {
            return Ok(d_lbl);
        }
        let Some(el) = of_class(&d_lbl, "CT_DLbl")? else {
            let pos = d_lbl.getattr("dLblPos")?;
            return if pos.is_none() {
                Ok(pos)
            } else {
                pos.getattr("val")
            };
        };
        let member = el.get().read(py, |doc, n| PointLabel(n).position(doc))?;
        position_object(py, member)
    }

    #[setter(position)]
    fn set_position(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        if value.is_none() {
            let d_lbl = slf.getattr("_dLbl")?;
            if d_lbl.is_none() {
                return Ok(());
            }
            return match of_class(&d_lbl, "CT_DLbl")? {
                Some(el) => el
                    .get()
                    .write(py, |doc, n| PointLabel(n).remove_position(doc)),
                None => d_lbl.call_method0("_remove_dLblPos").map(drop),
            };
        }
        let d_lbl = slf.call_method0("_get_or_add_dLbl")?;
        let Some(el) = of_class(&d_lbl, "CT_DLbl")? else {
            let pos = d_lbl.call_method0("get_or_add_dLblPos")?;
            return pos.setattr("val", value);
        };
        let pos = el
            .get()
            .write(py, |doc, n| PointLabel(n).begin_position(doc))?;
        let pos = held(&el, pos)?;
        let value = position_value(value)?;
        pos.get().write(py, move |doc, n| {
            PointLabel::finish_position(doc, n, &value)
        })
    }

    /// The text frame of the label's own text, added when there is none.
    #[getter]
    fn text_frame<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let rich = slf.call_method0("_get_or_add_rich")?;
        module(slf.py())?.getattr("TextFrame")?.call1((rich, slf))
    }

    #[getter]
    #[allow(non_snake_case)]
    fn _dLbl<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        series_label(slf.as_any(), "get_dLbl", d_lbl_in)
    }

    #[allow(non_snake_case)]
    fn _get_or_add_dLbl<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        series_label(slf.as_any(), "get_or_add_dLbl", get_or_add_d_lbl_in)
    }

    fn _get_or_add_rich<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        text_target(slf.as_any(), PointLabel::rich_target, "get_or_add_rich")
    }

    fn _get_or_add_tx_rich<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        text_target(
            slf.as_any(),
            PointLabel::tx_rich_target,
            "get_or_add_tx_rich",
        )
    }

    #[allow(non_snake_case)]
    fn _get_or_add_txPr<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let d_lbl = slf.call_method0("_get_or_add_dLbl")?;
        let Some(el) = of_class(&d_lbl, "CT_DLbl")? else {
            return d_lbl.call_method0("get_or_add_txPr");
        };
        let node = el
            .get()
            .write(py, |doc, n| PointLabel(n).tx_pr_target(doc))?;
        wrap(py, &el.get().loc(), node)
    }

    fn _remove_tx_rich(slf: &Bound<'_, Self>) -> PyResult<()> {
        let py = slf.py();
        let d_lbl = slf.getattr("_dLbl")?;
        if d_lbl.is_none() {
            return Ok(());
        }
        match of_class(&d_lbl, "CT_DLbl")? {
            Some(el) => el
                .get()
                .write(py, |doc, n| PointLabel(n).remove_tx_rich(doc)),
            None => d_lbl.call_method0("remove_tx_rich").map(drop),
        }
    }
}

/// The font of these data labels, over `a:defRPr` of their `c:txPr`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.datalabel.DataLabels.font")]
#[pyo3(name = "font")]
fn data_labels_font<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    let def_rpr = match of_class(&element, "CT_DLbls")? {
        Some(el) => {
            let node = el
                .get()
                .write(py, |doc, n| CoreLabels(n).font_target(doc))?;
            wrap(py, &el.get().loc(), node)?
        }
        None => element.getattr("defRPr")?,
    };
    module(py)?.getattr("Font")?.call1((def_rpr,))
}

/// The font of this label's automatic text, from the first paragraph of its `c:txPr`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.datalabel.DataLabel.font")]
#[pyo3(name = "font")]
fn data_label_font<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let tx_pr = slf.call_method0("_get_or_add_txPr")?;
    let text_frame = module(slf.py())?
        .getattr("TextFrame")?
        .call1((tx_pr, slf))?;
    text_frame
        .getattr("paragraphs")?
        .get_item(0)?
        .getattr("font")
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register::<DataLabels>(m)?;
    kit::register::<DataLabel>(m)?;
    kit::register_function_as(m, "_data_labels_font", data_labels_font_kit)?;
    kit::register_function_as(m, "_data_label_font", data_label_font_kit)?;
    plain_name(&py.get_type::<DataLabels>())?;
    plain_name(&py.get_type::<DataLabel>())
}
