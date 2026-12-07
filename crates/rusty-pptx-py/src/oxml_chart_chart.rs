//! The hand-written members of `pptx.oxml.chart.chart`, `.plot` and the layout and title
//! parts of `.shared`, as an element answers for them. Core's element layer
//! (`rusty_pptx_core::chart::oxml_chart`) decides every XML question; this file converts
//! arguments, wraps nodes and makes the three generators.

use crate::kit;
use pyo3::exceptions::{PyMemoryError, PyStopIteration};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyList, PyString, PyTuple};
use rusty_pptx_core::chart::oxml_chart::{self as core, CatPts};
use rusty_pptx_core::error::Result;
use rusty_pptx_core::xml::{Document, NodeId, QName};

use crate::chart_part::wrong_count;
use crate::element::{self, Element, wrap};
use crate::kit::GcRefs;
use crate::kit::iter::{Body, IterCore};
use crate::oxml_hand::Hand;
use crate::oxml_shapes::{engine_call, engine_set};

fn nodes_tuple<'py>(
    el: &Bound<'py, Element>,
    read: fn(&Document, NodeId) -> Result<Vec<NodeId>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let found = el.get().read(py, read)?;
    let loc = el.get().loc();
    let items = found
        .into_iter()
        .map(|n| wrap(py, &loc, n))
        .collect::<PyResult<Vec<_>>>()?;
    Ok(PyTuple::new(py, items)?.into_any())
}

fn cat_pts<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let found = el.get().read(py, core::x_chart_cat_pts)?;
    let list = cat_pt_slots(py, &found)?;
    let loc = el.get().loc();
    for (at, node) in found.present {
        list.set_item(at, wrap(py, &loc, node)?)?;
    }
    Ok(list.into_any())
}

/// `[None] * count`: the list upstream builds for `cat_pts`, made by the interpreter, so a count
/// it cannot hold fails as it fails there.
pub(crate) fn cat_pt_slots<'py>(py: Python<'py>, pts: &CatPts) -> PyResult<Bound<'py, PyList>> {
    let Some(count) = pts.len() else {
        return Err(PyMemoryError::new_err(()));
    };
    Ok(PyList::new(py, [py.None()])?
        .call_method1("__mul__", (count,))?
        .cast_into::<PyList>()?)
}

fn has_legend_get<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    engine_call(el, "has_legend")
}

fn has_legend_set(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let on = PyBool::new(el.py(), value.is_truthy()?);
    engine_set(el, "has_legend", on.as_any())
}

fn bool_explicit_get<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    engine_call(el, "val")
}

fn bool_explicit_set(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let on = PyBool::new(el.py(), value.is_truthy()?);
    engine_set(el, "val", on.as_any())
}

fn layout_get<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    engine_call(el, "horz_offset")
}

/// `CT_Layout.horz_offset = offset`: `offset == 0.0` is Python's comparison.
fn layout_set(el: &Bound<'_, Element>, offset: &Bound<'_, PyAny>) -> PyResult<()> {
    if offset.eq(0.0_f64)? {
        el.call_method0("_remove_manualLayout")?;
        return Ok(());
    }
    el.call_method0("get_or_add_manualLayout")?
        .setattr("horz_offset", offset)
}

// ------------------------------------------------------------------------------- generators

#[kit::pyclass(name = "generator", module = "builtins", frozen, weakref)]
pub struct ChartIter {
    core: IterCore,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl ChartIter {}

impl ChartIter {
    fn named(body: impl Body, name: &str, qualname: &str) -> ChartIter {
        ChartIter {
            core: IterCore::named(body, name, qualname),
        }
    }
}

fn next_of<'py>(it: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
    match it.call_method0("__next__") {
        Ok(item) => Ok(Some(item)),
        Err(e) if e.is_instance_of::<PyStopIteration>(it.py()) => Ok(None),
        Err(e) => Err(e),
    }
}

/// The items upstream's generator expression walks, taken when it was made.
#[derive(GcRefs)]
struct Snapshot {
    /// In reverse, so `pop` is the next item.
    items: Vec<Py<PyAny>>,
}

impl Body for Snapshot {
    fn resume(&mut self, _py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        Ok(self.items.pop())
    }
}

/// `CT_PlotArea.iter_xCharts`: `for child in self.iterchildren()`, keeping the children whose
/// `tag` is one of the plot tags (`child.tag not in plot_tags` is Python's membership test).
#[derive(GcRefs)]
struct XCharts {
    plot_area: Py<PyAny>,
    tags: Py<PyTuple>,
    children: Option<Py<PyAny>>,
}

impl Body for XCharts {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let children = match &self.children {
            Some(children) => children.clone_ref(py),
            None => {
                let children = self
                    .plot_area
                    .bind(py)
                    .call_method0("iterchildren")?
                    .try_iter()?
                    .into_any()
                    .unbind();
                self.children = Some(children.clone_ref(py));
                children
            }
        };
        while let Some(child) = next_of(children.bind(py))? {
            if self.tags.bind(py).contains(child.getattr("tag")?)? {
                return Ok(Some(child.unbind()));
            }
        }
        Ok(None)
    }
}

/// `CT_PlotArea.iter_sers`: the series of each plot, one plot at a time.
#[derive(GcRefs)]
struct PlotSers {
    plot_area: Py<PyAny>,
    outer: Option<Py<PyAny>>,
    inner: Option<Py<PyAny>>,
}

impl Body for PlotSers {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let outer = match &self.outer {
            Some(outer) => outer.clone_ref(py),
            None => {
                let outer = self
                    .plot_area
                    .bind(py)
                    .call_method0("iter_xCharts")?
                    .try_iter()?
                    .into_any()
                    .unbind();
                self.outer = Some(outer.clone_ref(py));
                outer
            }
        };
        loop {
            if let Some(inner) = self.inner.as_ref().map(|i| i.clone_ref(py)) {
                if let Some(ser) = next_of(inner.bind(py))? {
                    return Ok(Some(ser.unbind()));
                }
                drop(self.inner.take());
            }
            let Some(x_chart) = next_of(outer.bind(py))? else {
                return Ok(None);
            };
            let sers = x_chart.call_method0("iter_sers")?.try_iter()?.into_any();
            self.inner = Some(sers.unbind());
        }
    }
}

fn plot_area_iter_sers<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.chart.chart.CT_PlotArea.iter_sers", args, kwargs)?;
    let body = PlotSers {
        plot_area: el.clone().into_any().unbind(),
        outer: None,
        inner: None,
    };
    kit::new(
        el.py(),
        ChartIter::named(body, "iter_sers", "CT_PlotArea.iter_sers"),
    )
    .map(Bound::into_any)
}

fn plot_area_iter_x_charts<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!(
        "pptx.oxml.chart.chart.CT_PlotArea.iter_xCharts",
        args,
        kwargs
    )?;
    let tags = core::PLOT_TAGS
        .iter()
        .map(|t| QName::from_prefixed(t).map(|q| q.clark()))
        .collect::<Result<Vec<_>>>()
        .map_err(|e| crate::errors::to_py_err(el.py(), e))?;
    let body = XCharts {
        plot_area: el.clone().into_any().unbind(),
        tags: PyTuple::new(el.py(), tags)?.unbind(),
        children: None,
    };
    kit::new(
        el.py(),
        ChartIter::named(body, "iter_xCharts", "CT_PlotArea.iter_xCharts"),
    )
    .map(Bound::into_any)
}

/// `BaseChartElement.iter_sers`: the `c:ser` children sorted by `c:order` now; the generator
/// walks that list.
fn x_chart_iter_sers<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!(
        "pptx.oxml.chart.plot.BaseChartElement.iter_sers",
        args,
        kwargs
    )?;
    let py = el.py();
    let found = el.get().read(py, core::x_chart_sers)?;
    let loc = el.get().loc();
    let mut items = found
        .into_iter()
        .map(|n| wrap(py, &loc, n).map(Bound::unbind))
        .collect::<PyResult<Vec<_>>>()?;
    items.reverse();
    kit::new(
        py,
        ChartIter::named(
            Snapshot { items },
            "<genexpr>",
            "BaseChartElement.iter_sers.<locals>.<genexpr>",
        ),
    )
    .map(Bound::into_any)
}

// ---------------------------------------------------------------------------------- factories

/// `CT_Chart.new_chart(rId)`: the `c:chart` element whose `r:id` is `f"{rId}"`.
fn new_chart<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [r_id] = kit::bind!("pptx.oxml.chart.chart.CT_Chart.new_chart", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    let text = py
        .import("builtins")?
        .getattr("format")?
        .call1((r_id, ""))?;
    let xml = core::new_chart_xml(&text.extract::<String>()?);
    element::parse_xml(py, PyString::new(py, &xml).as_any())
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.chart.chart.CT_Chart.new_chart")]
#[pyo3(name = "new_chart", signature = (*args, **kwargs))]
fn ct_chart_new_chart<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    new_chart(args.py(), args, kwargs)
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("CT_PlotArea", "sers") => Hand::Prop(|el| nodes_tuple(el, core::plot_area_sers)),
        ("CT_PlotArea", "xCharts") => Hand::Prop(|el| nodes_tuple(el, core::plot_area_x_charts)),
        ("CT_PlotArea", "last_ser" | "next_idx" | "next_order") => Hand::Engine { settable: false },
        ("CT_PlotArea", "iter_sers") => Hand::Method("CT_PlotArea.iter_sers", plot_area_iter_sers),
        ("CT_PlotArea", "iter_xCharts") => {
            Hand::Method("CT_PlotArea.iter_xCharts", plot_area_iter_x_charts)
        }
        ("BaseChartElement", "sers") => Hand::Prop(|el| nodes_tuple(el, core::x_chart_sers)),
        ("BaseChartElement", "cat_pts") => Hand::Prop(cat_pts),
        ("BaseChartElement", "cat" | "cat_pt_count" | "grouping_val")
        | ("CT_BarChart", "grouping_val") => Hand::Engine { settable: false },
        ("BaseChartElement", "iter_sers") => {
            Hand::Method("BaseChartElement.iter_sers", x_chart_iter_sers)
        }
        ("BaseChartElement", "_new_dLbls") => Hand::EngineMethod("BaseChartElement._new_dLbls"),
        ("CT_Chart", "_new_title") => Hand::EngineMethod("CT_Chart._new_title"),
        ("CT_Chart", "has_legend") => Hand::Settable(has_legend_get, has_legend_set),
        ("CT_Chart", "new_chart") => {
            Hand::Method("CT_Chart.new_chart", |el, a, k| new_chart(el.py(), a, k))
        }
        ("CT_ChartSpace", "_add_externalData") => {
            Hand::EngineMethod("CT_ChartSpace._add_externalData")
        }
        ("CT_ChartSpace", "_new_txPr") => Hand::EngineMethod("CT_ChartSpace._new_txPr"),
        ("CT_ChartSpace", "get_or_add_title") => {
            Hand::EngineMethod("CT_ChartSpace.get_or_add_title")
        }
        (
            "CT_ChartSpace",
            "catAx_lst" | "dateAx_lst" | "valAx_lst" | "date_1904" | "plotArea" | "xlsx_part_rId",
        ) => Hand::Engine { settable: false },
        ("CT_Boolean_Explicit", "val") => Hand::Settable(bool_explicit_get, bool_explicit_set),
        ("CT_Layout", "horz_offset") => Hand::Settable(layout_get, layout_set),
        ("CT_ManualLayout", "horz_offset") => Hand::Engine { settable: true },
        ("CT_Tx", "_new_rich") => Hand::EngineMethod("CT_Tx._new_rich"),
        _ => return None,
    })
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<ChartIter>(m)?;
    kit::register_function_as(m, "_ct_chart_new_chart", ct_chart_new_chart_kit)
}
