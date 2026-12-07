//! `pptx.parts.chart`: `ChartPart` (the part a chart frame relates to) and `ChartWorkbook`. The
//! chart classes of every other `chart_*` file are built the same way: state is what upstream's
//! `__init__` stores, in the instance `__dict__` under upstream's names.

use crate::kit;
use pyo3::exceptions::PyRuntimeError;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple, PyType};
use rusty_pptx_core::chart::part::PARTNAME_TEMPLATE;
use rusty_pptx_core::opc::constants::{ct, rt};
use std::sync::atomic::{AtomicBool, Ordering};

use crate::parts::{XmlPart, blank_xml_part};
use crate::shared::plain_name;

pub(crate) fn wrong_count() -> PyErr {
    PyRuntimeError::new_err("argument binding returned the wrong count")
}

/// `super(cls, slf).__init__(*args)`.
pub(crate) fn super_init<'py>(
    slf: &Bound<'py, PyAny>,
    cls: &Bound<'py, PyType>,
    args: Bound<'py, PyTuple>,
) -> PyResult<()> {
    let py = slf.py();
    py.import("builtins")?
        .getattr("super")?
        .call1((cls, slf))?
        .call_method1("__init__", args)
        .map(|_| ())
}

/// A chart part.
///
/// Corresponds to parts having partnames matching ppt/charts/chart[1-9][0-9]*.xml
#[kit::pyclass(
    name = "ChartPart",
    module = "rusty_pptx.parts.chart",
    extends = XmlPart,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ChartPart {
    #[gc(skip)]
    workbook_deferred: AtomicBool,
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.chart.ChartPart", gc)]
impl ChartPart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        blank_xml_part().add_subclass(ChartPart {
            workbook_deferred: AtomicBool::new(false),
        })
    }

    /// Return new |ChartPart| instance added to `package`.
    ///
    /// Returned chart-part contains a chart of `chart_type` depicting `chart_data`.
    #[classmethod]
    #[allow(clippy::new_ret_no_self)]
    #[pyo3(signature = (*args, **kwargs))]
    fn new<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [chart_type, chart_data, package] =
            kit::bind!("pptx.parts.chart.ChartPart.new", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        let (chart_type, chart_data, package) = (&chart_type, &chart_data, &package);
        let load = cls.getattr(intern!(cls.py(), "load"))?;
        let next_partname = package.getattr(intern!(cls.py(), "next_partname"))?;
        let partname =
            next_partname.call1((cls.getattr(intern!(cls.py(), "partname_template"))?,))?;
        let xml_bytes = chart_data.getattr(intern!(cls.py(), "xml_bytes"))?;
        let chart_part = load.call1((
            partname,
            ct::DML_CHART,
            package,
            xml_bytes.call1((chart_type,))?,
        ))?;
        let update = workbook_for_new_part(&chart_part)?
            .getattr(intern!(cls.py(), "update_from_xlsx_blob"))?;
        update.call1((chart_data.getattr(intern!(cls.py(), "xlsx_blob"))?,))?;
        Ok(chart_part)
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let deferred = &slf.get().workbook_deferred;
        if deferred.load(Ordering::Relaxed) {
            // A newly created upstream part already has this entry when copied.
            slf.getattr(intern!(slf.py(), "chart_workbook"))?;
            deferred.store(false, Ordering::Relaxed);
        }
        slf.py()
            .get_type::<XmlPart>()
            .call_method1(intern!(slf.py(), "__getstate__"), (slf,))
    }
}

/// Open the workbook for initialization without giving a new built-in chart part
/// a reference cycle. The public property still caches the workbook on access.
fn workbook_for_new_part<'py>(part: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = part.py();
    let name = intern!(py, "chart_workbook");
    if let Ok(native) = part.cast_exact::<ChartPart>() {
        let class_dict = part.get_type().getattr(intern!(py, "__dict__"))?;
        let property = class_dict.call_method1(intern!(py, "get"), (name,))?;
        let module = py.import(intern!(py, "rusty_pptx.parts.chart"))?;
        if property.is(&module.getattr(intern!(py, "_chart_workbook_property"))?)
            && part
                .getattr(intern!(py, "__dict__"))?
                .cast::<PyDict>()?
                .get_item(name)?
                .is_none()
        {
            let workbook = property.getattr(intern!(py, "_fget"))?.call1((part,))?;
            native
                .get()
                .workbook_deferred
                .store(true, Ordering::Relaxed);
            return Ok(workbook);
        }
    }
    part.getattr(name)
}

/// `Chart(self._element, self)` with `Chart` the module global of `pptx.parts.chart`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.chart.ChartPart.chart")]
#[pyo3(name = "chart")]
fn chart_part_chart<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let chart = slf
        .py()
        .import("rusty_pptx.parts.chart")?
        .getattr("Chart")?;
    chart.call1((slf.getattr("_element")?, slf))
}

/// `ChartWorkbook(self._element, self)` with `ChartWorkbook` the module global of
/// `pptx.parts.chart`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.chart.ChartPart.chart_workbook")]
#[pyo3(name = "chart_workbook")]
fn chart_part_chart_workbook<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let workbook = slf
        .py()
        .import("rusty_pptx.parts.chart")?
        .getattr("ChartWorkbook")?;
    workbook.call1((slf.getattr("_element")?, slf))
}

/// Provides access to external chart data in a linked or embedded Excel workbook.
#[kit::pyclass(
    name = "ChartWorkbook",
    module = "rusty_pptx.parts.chart",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ChartWorkbook;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.chart.ChartWorkbook", gc)]
impl ChartWorkbook {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        ChartWorkbook
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [chart_space, chart_part] =
            kit::bind!("pptx.parts.chart.ChartWorkbook.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        let py = slf.py();
        super_init(
            slf.as_any(),
            &py.get_type::<ChartWorkbook>(),
            PyTuple::empty(py),
        )?;
        slf.setattr("_chartSpace", chart_space)?;
        slf.setattr("_chart_part", chart_part)
    }

    /// Replace the Excel spreadsheet in the related |EmbeddedXlsxPart| with the Excel binary in
    /// `xlsx_blob`, adding a new |EmbeddedXlsxPart| if there isn't one.
    #[pyo3(signature = (*args, **kwargs))]
    fn update_from_xlsx_blob<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [xlsx_blob] = kit::bind!(
            "pptx.parts.chart.ChartWorkbook.update_from_xlsx_blob",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let xlsx_blob = &xlsx_blob;
        let xlsx_part = slf.getattr(intern!(py, "xlsx_part"))?;
        if xlsx_part.is_none() {
            let cls = py
                .import("rusty_pptx.parts.chart")?
                .getattr(intern!(py, "EmbeddedXlsxPart"))?;
            let package = slf
                .getattr(intern!(py, "_chart_part"))?
                .getattr(intern!(py, "package"))?;
            let new_part = cls.call_method1(intern!(py, "new"), (xlsx_blob, package))?;
            return slf.setattr(intern!(py, "xlsx_part"), new_part);
        }
        xlsx_part.setattr(intern!(py, "blob"), xlsx_blob)
    }

    /// Optional |EmbeddedXlsxPart| object containing data for this chart.
    ///
    /// This related part has its rId at `c:chartSpace/c:externalData/@rId`. This value is |None|
    /// if there is no `<c:externalData>` element.
    #[getter]
    fn xlsx_part<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let r_id = slf
            .getattr(intern!(py, "_chartSpace"))?
            .getattr(intern!(py, "xlsx_part_rId"))?;
        if r_id.is_none() {
            return Ok(py.None().into_bound(py));
        }
        slf.getattr(intern!(py, "_chart_part"))?
            .call_method1(intern!(py, "related_part"), (r_id,))
    }

    /// Set the related |EmbeddedXlsxPart| to `xlsx_part`. Assume one does not already exist.
    #[setter(xlsx_part)]
    fn set_xlsx_part<'py>(slf: &Bound<'py, Self>, xlsx_part: &Bound<'py, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let r_id = slf
            .getattr(intern!(py, "_chart_part"))?
            .call_method1(intern!(py, "relate_to"), (xlsx_part, rt::PACKAGE))?;
        let external_data = slf
            .getattr(intern!(py, "_chartSpace"))?
            .call_method0(intern!(py, "get_or_add_externalData"))?;
        external_data.setattr(intern!(py, "rId"), r_id)
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register::<ChartPart>(m)?;
    kit::register::<ChartWorkbook>(m)?;
    plain_name(&py.get_type::<ChartPart>())?;
    plain_name(&py.get_type::<ChartWorkbook>())?;
    kit::constant(m, "_CHART_PARTNAME_TEMPLATE", PARTNAME_TEMPLATE)?;
    kit::register_function_as(m, "_chart_part_chart", chart_part_chart_kit)?;
    kit::register_function_as(
        m,
        "_chart_part_chart_workbook",
        chart_part_chart_workbook_kit,
    )?;
    Ok(())
}
