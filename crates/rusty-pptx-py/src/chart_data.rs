//! `pptx.chart.data`: the chart data objects a user fills in and hands to `add_chart`. Their state
//! lives in each instance's `__dict__` under upstream's private names, so subclasses, copies and
//! mocks see what they see on python-pptx; the classes here are layout-free mixins that carry the
//! methods, and `python/rusty_pptx/chart/data.py` declares the real classes over them.

use crate::kit::{self, GcRefs};
use pyo3::exceptions::{PyAttributeError, PyNotImplementedError, PyValueError};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyList, PyModule, PyString, PySuper, PyTuple, PyType};

use crate::chart_walk as walk;
use crate::convert::percent_format;
use crate::kit::iter::{Body, IterCore};

static DATA: PyOnceLock<Py<PyModule>> = PyOnceLock::new();
static DATETIME: PyOnceLock<Py<PyModule>> = PyOnceLock::new();
static NUMBER: PyOnceLock<Py<PyType>> = PyOnceLock::new();

fn data_module(py: Python<'_>) -> PyResult<&Bound<'_, PyModule>> {
    Ok(DATA
        .get_or_try_init(py, || py.import("rusty_pptx.chart.data").map(Bound::unbind))?
        .bind(py))
}

fn datetime_module(py: Python<'_>) -> PyResult<&Bound<'_, PyModule>> {
    Ok(DATETIME
        .get_or_try_init(py, || py.import("datetime").map(Bound::unbind))?
        .bind(py))
}

/// `name(*args)` with `name` read from the module namespace on each call, as upstream's global
/// lookup does.
pub(crate) fn construct<'py>(
    py: Python<'py>,
    module: &Bound<'py, PyModule>,
    name: &str,
    args: impl pyo3::call::PyCallArgs<'py>,
) -> PyResult<Bound<'py, PyAny>> {
    let _ = py;
    module.getattr(name)?.call1(args)
}

/// `getattr(obj, name, default)`: only `AttributeError` selects the default.
fn getattr_or<'py>(
    obj: &Bound<'py, PyAny>,
    name: &Bound<'py, PyString>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    match obj.getattr(name) {
        Ok(v) => Ok(Some(v)),
        Err(e) if e.is_instance_of::<PyAttributeError>(obj.py()) => Ok(None),
        Err(e) => Err(e),
    }
}

fn general(py: Python<'_>) -> Bound<'_, PyAny> {
    PyString::new(py, "General").into_any()
}

fn super_init<'py>(
    cls: Bound<'py, PyType>,
    slf: &Bound<'py, PyAny>,
    args: impl pyo3::call::PyCallArgs<'py>,
) -> PyResult<()> {
    PySuper::new(&cls, slf)?.call_method1(intern!(slf.py(), "__init__"), args)?;
    Ok(())
}

fn is_date_like(label: &Bound<'_, PyAny>) -> PyResult<bool> {
    let dt = datetime_module(label.py())?;
    label.is_instance(&dt.getattr("date")?)
}

// ---------------------------------------------------------------------------------------
// _BaseChartData
// ---------------------------------------------------------------------------------------

/// Base class providing common members for chart data objects.
pub struct BaseChartData;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data._BaseChartData", py_bases = ["collections.abc.Sequence"])]
impl BaseChartData {
    #[getter]
    fn number_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_number_format"))
    }

    #[getter]
    fn xlsx_blob<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_workbook_writer"))?
            .getattr(intern!(slf.py(), "xlsx_blob"))
    }

    #[getter]
    fn _workbook_writer(slf: &Bound<'_, PyAny>) -> PyResult<()> {
        base_workbook_writer(slf)
    }

    fn __init__(slf: &Bound<'_, PyAny>, number_format: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        super_init(crate::kit::mixin::registered::<BaseChartData>(py)?, slf, ())?;
        slf.setattr(intern!(py, "_number_format"), number_format)?;
        slf.setattr(intern!(py, "_series"), PyList::empty(py))
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        index: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_series"))?
            .call_method1(intern!(slf.py(), "__getitem__"), (index,))
    }

    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let held = slf.getattr(intern!(slf.py(), "_series"))?;
        crate::kit::recursion::call_kept(&held, intern!(slf.py(), "__len__"))
    }

    fn append<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_series"))?
            .call_method1(intern!(slf.py(), "append"), (series,))
    }

    /// The total integer number of data points appearing in the series of this chart that are
    /// prior to *series* in this sequence.
    fn data_point_offset<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let mut count = 0usize.into_pyobject(py)?.into_any();
        for this_series in crate::kit::iter::interruptible(slf)? {
            let this_series = this_series?;
            if series.is(&this_series) {
                return Ok(count);
            }
            count = count.add(this_series.len()?)?;
        }
        Err(PyValueError::new_err("series not in chart data object"))
    }

    /// Return the integer index of *series* in this sequence.
    fn series_index(slf: &Bound<'_, PyAny>, series: &Bound<'_, PyAny>) -> PyResult<usize> {
        for (idx, s) in crate::kit::iter::interruptible(slf)?.enumerate() {
            if series.is(&s?) {
                return Ok(idx);
            }
        }
        Err(PyValueError::new_err("series not in chart data object"))
    }

    /// Return the Excel worksheet reference to the cell containing the name for *series*.
    fn series_name_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        workbook_writer(slf)?.call_method1(intern!(slf.py(), "series_name_ref"), (series,))
    }

    /// The Excel worksheet reference to the X values for *series* (not including the column
    /// label).
    fn x_values_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        workbook_writer(slf)?.call_method1(intern!(slf.py(), "x_values_ref"), (series,))
    }

    /// The Excel worksheet reference to the Y values for *series* (not including the column
    /// label).
    fn y_values_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        workbook_writer(slf)?.call_method1(intern!(slf.py(), "y_values_ref"), (series,))
    }

    /// Return a blob containing the XML for a chart of *chart_type* containing the series in
    /// this chart data object, as bytes suitable for writing directly to a file.
    fn xml_bytes<'py>(
        slf: &Bound<'py, PyAny>,
        chart_type: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        slf.call_method1(intern!(py, "_xml"), (chart_type,))?
            .call_method1(intern!(py, "encode"), ("utf-8",))
    }

    /// Return (as unicode text) the XML for a chart of *chart_type* populated with the values
    /// in this chart data object.
    fn _xml<'py>(
        slf: &Bound<'py, PyAny>,
        chart_type: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        construct(py, data_module(py)?, "ChartXmlWriter", (chart_type, slf))?
            .getattr(intern!(py, "xml"))
    }
}

fn workbook_writer<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr(intern!(slf.py(), "_workbook_writer"))
}

fn base_workbook_writer(_slf: &Bound<'_, PyAny>) -> PyResult<()> {
    Err(PyNotImplementedError::new_err(
        "must be implemented by all subclasses",
    ))
}

/// `CategoryChartData._workbook_writer`, evaluated once per instance by `lazyproperty`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_workbook_writer")]
fn category_workbook_writer<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    crate::kit::recursion::Hops::begin().reach(py, 1)?;
    construct(py, data_module(py)?, "CategoryWorkbookWriter", (slf,))
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_workbook_writer")]
fn xy_workbook_writer<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    crate::kit::recursion::Hops::begin().reach(py, 1)?;
    construct(py, data_module(py)?, "XyWorkbookWriter", (slf,))
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_workbook_writer")]
fn bubble_workbook_writer<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    crate::kit::recursion::Hops::begin().reach(py, 1)?;
    construct(py, data_module(py)?, "BubbleWorkbookWriter", (slf,))
}

// ---------------------------------------------------------------------------------------
// CategoryChartData
// ---------------------------------------------------------------------------------------

/// Accumulates data specifying the categories and series values for a chart and acts as a
/// proxy for the chart data table that will be written to an Excel worksheet.
pub struct CategoryChartData;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.CategoryChartData", bases = [BaseChartData])]
impl CategoryChartData {
    #[getter]
    fn categories<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        category_chart_data_categories(slf)
    }

    #[setter(categories)]
    fn set_categories(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        category_chart_data_set_categories(slf, value)
    }

    #[getter]
    fn categories_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_workbook_writer"))?
            .getattr(intern!(slf.py(), "categories_ref"))
    }

    /// Return a newly created |data.Category| object having *label* and appended to the end of
    /// the category collection for this chart.
    fn add_category<'py>(
        slf: &Bound<'py, PyAny>,
        label: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        slf.getattr(intern!(py, "categories"))?
            .call_method1(intern!(py, "add_category"), (label,))
    }

    /// Add a series to this data set entitled *name* and having the data points specified by
    /// *values*, an iterable of numeric values.
    fn add_series<'py>(
        slf: &Bound<'py, PyAny>,
        name: &Bound<'py, PyAny>,
        values: &Bound<'py, PyAny>,
        number_format: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let series_data = construct(
            py,
            data_module(py)?,
            "CategorySeriesData",
            (slf, name, number_format),
        )?;
        slf.call_method1(intern!(py, "append"), (&series_data,))?;
        for value in crate::kit::iter::interruptible(values)? {
            series_data.call_method1(intern!(py, "add_data_point"), (value?,))?;
        }
        Ok(series_data)
    }

    /// The Excel worksheet reference to the values for *series* (not including the column
    /// heading).
    fn values_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        workbook_writer(slf)?.call_method1(intern!(slf.py(), "values_ref"), (series,))
    }
}

/// `CategoryChartData.categories`: the stored |data.Categories|, replaced by a new one while it
/// is empty, because upstream tests its truth value.
fn category_chart_data_categories<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let name = intern!(py, "_categories");
    let kept = getattr_or(slf, name)?;
    let usable = match &kept {
        Some(c) => c.is_truthy()?,
        None => false,
    };
    if !usable {
        slf.setattr(name, construct(py, data_module(py)?, "Categories", ())?)?;
    }
    slf.getattr(name)
}

fn category_chart_data_set_categories<'py>(
    slf: &Bound<'py, PyAny>,
    category_labels: &Bound<'py, PyAny>,
) -> PyResult<()> {
    let py = slf.py();
    let categories = construct(py, data_module(py)?, "Categories", ())?;
    for label in crate::kit::iter::interruptible(category_labels)? {
        categories.call_method1(intern!(py, "add_category"), (label?,))?;
    }
    slf.setattr(intern!(py, "_categories"), categories)
}

// ---------------------------------------------------------------------------------------
// XyChartData, BubbleChartData
// ---------------------------------------------------------------------------------------

/// A specialized ChartData object suitable for use with an XY (aka. scatter) chart.
pub struct XyChartData;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.XyChartData", bases = [BaseChartData])]
impl XyChartData {
    /// Return an |XySeriesData| object newly created and added at the end of this sequence,
    /// identified by *name* and values formatted with *number_format*.
    fn add_series<'py>(
        slf: &Bound<'py, PyAny>,
        name: &Bound<'py, PyAny>,
        number_format: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let series_data = construct(
            py,
            data_module(py)?,
            "XySeriesData",
            (slf, name, number_format),
        )?;
        slf.call_method1(intern!(py, "append"), (&series_data,))?;
        Ok(series_data)
    }
}

/// A specialized ChartData object suitable for use with a bubble chart.
pub struct BubbleChartData;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.BubbleChartData", bases = [XyChartData])]
impl BubbleChartData {
    /// Return a |BubbleSeriesData| object newly created and added at the end of this sequence,
    /// and having series named *name* and values formatted with *number_format*.
    fn add_series<'py>(
        slf: &Bound<'py, PyAny>,
        name: &Bound<'py, PyAny>,
        number_format: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let series_data = construct(
            py,
            data_module(py)?,
            "BubbleSeriesData",
            (slf, name, number_format),
        )?;
        slf.call_method1(intern!(py, "append"), (&series_data,))?;
        Ok(series_data)
    }

    /// The Excel worksheet reference for the range containing the bubble sizes for *series*.
    fn bubble_sizes_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        workbook_writer(slf)?.call_method1(intern!(slf.py(), "bubble_sizes_ref"), (series,))
    }
}

// ---------------------------------------------------------------------------------------
// Categories
// ---------------------------------------------------------------------------------------

/// A sequence of |data.Category| objects, also having certain hierarchical graph behaviors for
/// support of multi-level (nested) categories.
pub struct Categories;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.Categories", py_bases = ["collections.abc.Sequence"])]
impl Categories {
    #[getter]
    fn are_dates(slf: &Bound<'_, PyAny>) -> PyResult<bool> {
        categories_are_dates(slf)
    }

    #[getter]
    fn are_numeric(slf: &Bound<'_, PyAny>) -> PyResult<bool> {
        categories_are_numeric(slf)
    }

    #[getter]
    fn depth<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        categories_depth(slf)
    }

    #[getter]
    fn leaf_count<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        categories_leaf_count(slf)
    }

    #[getter]
    fn levels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        categories_levels(slf)
    }

    #[getter]
    fn number_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        categories_number_format(slf)
    }

    #[setter(number_format)]
    fn set_number_format(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        categories_set_number_format(slf, value)
    }

    fn __init__(slf: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        super_init(crate::kit::mixin::registered::<Categories>(py)?, slf, ())?;
        slf.setattr(intern!(py, "_categories"), PyList::empty(py))?;
        slf.setattr(intern!(py, "_number_format"), py.None())
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        idx: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_categories"))?
            .call_method1(intern!(slf.py(), "__getitem__"), (idx,))
    }

    /// Return the count of the highest level of category in this sequence.
    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let held = slf.getattr(intern!(slf.py(), "_categories"))?;
        crate::kit::recursion::call_kept(&held, intern!(slf.py(), "__len__"))
    }

    /// Return a newly created |data.Category| object having *label* and appended to the end of
    /// this category sequence.
    fn add_category<'py>(
        slf: &Bound<'py, PyAny>,
        label: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let category = construct(py, data_module(py)?, "Category", (label, slf))?;
        slf.getattr(intern!(py, "_categories"))?
            .call_method1(intern!(py, "append"), (&category,))?;
        Ok(category)
    }

    /// The offset of *category* in the overall sequence of leaf categories. A non-leaf category
    /// gets the index of its first sub-category.
    fn index<'py>(
        slf: &Bound<'py, PyAny>,
        category: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        walk::root_categories_index(slf, category)
    }
}

fn categories_depth<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    walk::root_depth(slf, false)
}

fn categories_leaf_count<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    walk::root_leaf_count(slf, false)
}

/// `Categories.are_dates` and `Categories.are_numeric`: the first category's label tested
/// against `kinds`, for a single-level hierarchy only.
fn first_label_is<'py>(slf: &Bound<'py, PyAny>, numeric: bool) -> PyResult<bool> {
    let py = slf.py();
    if walk::with_extra(1, || slf.getattr(intern!(py, "depth")))?.ne(1)? {
        return Ok(false);
    }
    let label = slf.get_item(0)?.getattr(intern!(py, "label"))?;
    if is_date_like(&label)? {
        return Ok(true);
    }
    if !numeric {
        return Ok(false);
    }
    let number = NUMBER.import(py, "numbers", "Number")?;
    label.is_instance(number)
}

fn categories_are_dates(slf: &Bound<'_, PyAny>) -> PyResult<bool> {
    first_label_is(slf, false)
}

fn categories_are_numeric(slf: &Bound<'_, PyAny>) -> PyResult<bool> {
    first_label_is(slf, true)
}

fn categories_number_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let defined = slf.getattr(intern!(py, "_number_format"))?;
    if !defined.is_none() {
        return Ok(defined);
    }
    if walk::with_extra(1, || slf.getattr(intern!(py, "depth")))?.ne(1)? {
        return Ok(general(py));
    }
    let label = slf.get_item(0)?.getattr(intern!(py, "label"))?;
    if is_date_like(&label)? {
        return Ok(PyString::new(py, r"yyyy\-mm\-dd").into_any());
    }
    Ok(general(py))
}

fn categories_set_number_format(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    slf.setattr(intern!(slf.py(), "_number_format"), value)
}

/// The category lists of the hierarchy, deepest level first. The walk down the sub-categories
/// happens on the first `next()`, as it does on the first `next()` of python-pptx's generator.
#[kit::pyclass(name = "_LevelChain", module = "rusty_pptx.chart.data", frozen)]
pub struct LevelChain {
    core: IterCore,
}

/// The generator's frame: the top level until the first `next()`, then the levels still to give.
#[derive(GcRefs)]
struct LevelBody {
    top: Option<Py<PyAny>>,
    pending: Vec<Py<PyAny>>,
}

impl Body for LevelBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        if let Some(top) = self.top.take() {
            self.pending = LevelChain::descend(py, top)?;
        }
        Ok(self.pending.pop())
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl LevelChain {}

impl LevelChain {
    /// The category lists from the top level down to the first without sub-categories, the
    /// deepest last, each with its position from the top. Reading them holds the frames of
    /// python-pptx's nested generators, a list comprehension and the `sub_categories` getter.
    fn descend<'py>(py: Python<'py>, top: Py<PyAny>) -> PyResult<Vec<Py<PyAny>>> {
        let mut frames = walk::RecursionScope::new(py)?;
        let mut chain = vec![top];
        // Charge repeated references, rather than genuine input nodes, against the
        // expansion budget. This bounds cycles while allowing wide acyclic trees.
        const MAX_REPEATED_CATEGORIES: usize = 65_536;
        const MAX_DISTINCT_CATEGORIES: usize = 1_048_576;
        let mut seen = std::collections::HashSet::new();
        let mut repeated = 0_usize;
        loop {
            frames.enter_bounded(chain.len() + 2, MAX_DISTINCT_CATEGORIES)?;
            let sub = PyList::empty(py);
            let current = chain.last().expect("the chain starts with the top level");
            for c in crate::kit::iter::interruptible(current.bind(py))? {
                let c = c?;
                let below =
                    walk::with_extra(chain.len() + 1, || c.getattr(intern!(py, "sub_categories")))?;
                for sc in crate::kit::iter::interruptible(&below)? {
                    let sc = sc?;
                    let identity = sc.as_ptr() as usize;
                    if seen.contains(&identity) {
                        // A single successor grows linearly; branching expansions can
                        // grow exponentially. Both retain an allocation ceiling.
                        let linear = current
                            .bind(py)
                            .cast::<PyList>()
                            .is_ok_and(|list| list.len() == 1);
                        let budget = if linear && sub.is_empty() {
                            MAX_DISTINCT_CATEGORIES
                        } else {
                            MAX_REPEATED_CATEGORIES
                        };
                        if repeated >= budget {
                            return Err(pyo3::exceptions::PyMemoryError::new_err(()));
                        }
                        repeated += 1;
                    } else {
                        if seen.len() == MAX_DISTINCT_CATEGORIES {
                            return Err(pyo3::exceptions::PyMemoryError::new_err(()));
                        }
                        seen.insert(identity);
                    }
                    sub.append(sc)?;
                }
            }
            if sub.is_empty() {
                return chain
                    .into_iter()
                    .enumerate()
                    .map(|(at, level)| {
                        PyTuple::new(py, [at.into_pyobject(py)?.into_any(), level.into_bound(py)])
                            .map(|tuple| tuple.into_any().unbind())
                    })
                    .collect();
            }
            chain.push(sub.into_any().unbind());
        }
    }
}

/// `[(cat.idx, cat.label) for cat in categories]` for the level `(depth, categories)`, read in the
/// generator `depth` levels below the top.
#[guard_macros::guarded]
#[kit::pyfunction]
fn level_pairs<'py>(level: &Bound<'py, PyTuple>) -> PyResult<Bound<'py, PyList>> {
    let py = level.py();
    let (depth, categories): (usize, Bound<'py, PyAny>) = level.extract()?;
    let mut frames = walk::RecursionScope::new(py)?;
    frames.enter(depth + 2)?;
    let pairs = PyList::empty(py);
    for cat in crate::kit::iter::interruptible(&categories)? {
        let cat = cat?;
        let idx = walk::child_idx(&mut frames, &cat, depth + 2)?;
        let label = walk::with_extra(depth + 2, || cat.getattr(intern!(py, "label")))?;
        pairs.append(PyTuple::new(py, [idx, label])?)?;
    }
    Ok(pairs)
}

/// `Categories.levels`: a generator of the `(idx, label)` lists from the bottom level up. A
/// generator expression over the lazy chain gives python-pptx's object type and its laziness.
fn categories_levels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let chain = kit::new(
        py,
        LevelChain {
            core: IterCore::new(LevelBody {
                top: Some(slf.clone().unbind()),
                pending: Vec::new(),
            }),
        },
    )?;
    let scope = PyDict::new(py);
    scope.set_item("pairs", kit::function_object(py, None, level_pairs_kit)?)?;
    scope.set_item("chain", chain)?;
    kit::source::eval(py, c"(pairs(level) for level in chain)", Some(&scope), None)
}

// ---------------------------------------------------------------------------------------
// Category
// ---------------------------------------------------------------------------------------

/// A chart category, primarily having a label to be displayed on the category axis, but also
/// able to be configured in a hierarchy for support of multi-level category charts.
pub struct Category;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.Category")]
impl Category {
    #[getter]
    fn depth<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        category_depth(slf)
    }

    #[getter]
    fn idx<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        category_idx(slf)
    }

    #[getter]
    fn label<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        category_label(slf)
    }

    #[getter]
    fn leaf_count<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        category_leaf_count(slf)
    }

    #[getter]
    fn sub_categories<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_sub_categories"))
    }

    fn __init__(
        slf: &Bound<'_, PyAny>,
        label: &Bound<'_, PyAny>,
        parent: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        super_init(crate::kit::mixin::registered::<Category>(py)?, slf, ())?;
        slf.setattr(intern!(py, "_label"), label)?;
        slf.setattr(intern!(py, "_parent"), parent)?;
        slf.setattr(intern!(py, "_sub_categories"), PyList::empty(py))
    }

    /// Return a newly created |data.Category| object having *label* and appended to the end of
    /// the sub-category sequence for this category.
    fn add_sub_category<'py>(
        slf: &Bound<'py, PyAny>,
        label: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let category = construct(py, data_module(py)?, "Category", (label, slf))?;
        slf.getattr(intern!(py, "_sub_categories"))?
            .call_method1(intern!(py, "append"), (&category,))?;
        Ok(category)
    }

    /// The offset of *sub_category* in the overall sequence of leaf categories.
    fn index<'py>(
        slf: &Bound<'py, PyAny>,
        sub_category: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        walk::root_category_index(slf, sub_category)
    }

    /// The string representation of the numeric (or date) label of this category, suitable for
    /// use in the XML `c:pt` element for this category.
    fn numeric_str_val<'py>(
        slf: &Bound<'py, PyAny>,
        date_1904: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let label = slf.getattr(intern!(py, "_label"))?;
        if is_date_like(&label)? {
            let number = slf.call_method1(intern!(py, "_excel_date_number"), (date_1904,))?;
            return percent_format(py, "%.1f", number);
        }
        Ok(label.str()?.into_any())
    }

    /// The number of days since January 1, 1900 (or 1904 if *date_1904* is true) of the date
    /// label of this category, counting Excel's non-existent 1900-02-29.
    fn _excel_date_number<'py>(
        slf: &Bound<'py, PyAny>,
        date_1904: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let date = datetime_module(py)?.getattr("date")?;
        let label = slf.getattr(intern!(py, "_label"))?;
        let date_ = date.call1((
            label.getattr("year")?,
            label.getattr("month")?,
            label.getattr("day")?,
        ))?;
        let epoch = if date_1904.is_truthy()? {
            date.call1((1904, 1, 1))?
        } else {
            date.call1((1899, 12, 31))?
        };
        let mut excel_day_number = date_.sub(epoch)?.getattr("days")?;
        if !date_1904.is_truthy()? && excel_day_number.gt(59)? {
            excel_day_number = excel_day_number.add(1)?;
        }
        Ok(excel_day_number)
    }
}

fn category_depth<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    walk::root_depth(slf, true)
}

fn category_idx<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    walk::root_idx(slf)
}

fn category_leaf_count<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    walk::root_leaf_count(slf, true)
}

fn category_label<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let label = slf.getattr(intern!(py, "_label"))?;
    if label.is_none() {
        return Ok(PyString::new(py, "").into_any());
    }
    Ok(label)
}

// ---------------------------------------------------------------------------------------
// Series data
// ---------------------------------------------------------------------------------------

/// Base class providing common members for series data objects.
pub struct BaseSeriesData;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data._BaseSeriesData", py_bases = ["collections.abc.Sequence"])]
impl BaseSeriesData {
    #[getter]
    fn data_point_offset<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .call_method1(intern!(slf.py(), "data_point_offset"), (slf,))
    }

    #[getter]
    fn index<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .call_method1(intern!(slf.py(), "series_index"), (slf,))
    }

    #[getter]
    fn name<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let value = slf.getattr(intern!(slf.py(), "_name"))?;
        if value.is_none() {
            return Ok(PyString::new(slf.py(), "").into_any());
        }
        Ok(value)
    }

    #[getter]
    fn name_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .call_method1(intern!(slf.py(), "series_name_ref"), (slf,))
    }

    #[getter]
    fn number_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        series_number_format(slf)
    }

    #[getter]
    fn x_values<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let out = PyList::empty(slf.py());
        for point in
            crate::kit::iter::interruptible(&slf.getattr(intern!(slf.py(), "_data_points"))?)?
        {
            out.append(point?.getattr(intern!(slf.py(), "x"))?)?;
        }
        Ok(out.into_any())
    }

    #[getter]
    fn x_values_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .call_method1(intern!(slf.py(), "x_values_ref"), (slf,))
    }

    #[getter]
    fn y_values<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let out = PyList::empty(slf.py());
        for point in
            crate::kit::iter::interruptible(&slf.getattr(intern!(slf.py(), "_data_points"))?)?
        {
            out.append(point?.getattr(intern!(slf.py(), "y"))?)?;
        }
        Ok(out.into_any())
    }

    #[getter]
    fn y_values_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .call_method1(intern!(slf.py(), "y_values_ref"), (slf,))
    }

    fn __init__(
        slf: &Bound<'_, PyAny>,
        chart_data: &Bound<'_, PyAny>,
        name: &Bound<'_, PyAny>,
        number_format: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        slf.setattr(intern!(py, "_chart_data"), chart_data)?;
        slf.setattr(intern!(py, "_name"), name)?;
        slf.setattr(intern!(py, "_number_format"), number_format)?;
        slf.setattr(intern!(py, "_data_points"), PyList::empty(py))
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        index: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_data_points"))?
            .call_method1(intern!(slf.py(), "__getitem__"), (index,))
    }

    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let held = slf.getattr(intern!(slf.py(), "_data_points"))?;
        crate::kit::recursion::call_kept(&held, intern!(slf.py(), "__len__"))
    }

    fn append<'py>(
        slf: &Bound<'py, PyAny>,
        data_point: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_data_points"))?
            .call_method1(intern!(slf.py(), "append"), (data_point,))
    }
}

fn series_number_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let number_format = slf.getattr(intern!(py, "_number_format"))?;
    if number_format.is_none() {
        return slf
            .getattr(intern!(py, "_chart_data"))?
            .getattr(intern!(py, "number_format"));
    }
    Ok(number_format)
}

/// The data specific to a particular category chart series.
pub struct CategorySeriesData;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.CategorySeriesData", bases = [BaseSeriesData])]
impl CategorySeriesData {
    #[getter]
    fn categories<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .getattr(intern!(slf.py(), "categories"))
    }

    #[getter]
    fn categories_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .getattr(intern!(slf.py(), "categories_ref"))
    }

    #[getter]
    fn values<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let out = PyList::empty(slf.py());
        for point in
            crate::kit::iter::interruptible(&slf.getattr(intern!(slf.py(), "_data_points"))?)?
        {
            out.append(point?.getattr(intern!(slf.py(), "value"))?)?;
        }
        Ok(out.into_any())
    }

    #[getter]
    fn values_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .call_method1(intern!(slf.py(), "values_ref"), (slf,))
    }

    /// Return a CategoryDataPoint object newly created with value *value*, an optional
    /// *number_format*, and appended to this sequence.
    fn add_data_point<'py>(
        slf: &Bound<'py, PyAny>,
        value: &Bound<'py, PyAny>,
        number_format: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let data_point = construct(
            py,
            data_module(py)?,
            "CategoryDataPoint",
            (slf, value, number_format),
        )?;
        slf.call_method1(intern!(py, "append"), (&data_point,))?;
        Ok(data_point)
    }
}

/// The data specific to a particular XY chart series.
pub struct XySeriesData;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.XySeriesData", bases = [BaseSeriesData])]
impl XySeriesData {
    /// Return an XyDataPoint object newly created with values *x* and *y*, and appended to
    /// this sequence.
    fn add_data_point<'py>(
        slf: &Bound<'py, PyAny>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
        number_format: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let data_point = construct(
            py,
            data_module(py)?,
            "XyDataPoint",
            (slf, x, y, number_format),
        )?;
        slf.call_method1(intern!(py, "append"), (&data_point,))?;
        Ok(data_point)
    }
}

/// The data specific to a particular Bubble chart series.
pub struct BubbleSeriesData;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.BubbleSeriesData", bases = [XySeriesData])]
impl BubbleSeriesData {
    #[getter]
    fn bubble_sizes<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let out = PyList::empty(slf.py());
        for point in
            crate::kit::iter::interruptible(&slf.getattr(intern!(slf.py(), "_data_points"))?)?
        {
            out.append(point?.getattr(intern!(slf.py(), "bubble_size"))?)?;
        }
        Ok(out.into_any())
    }

    #[getter]
    fn bubble_sizes_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_chart_data"))?
            .call_method1(intern!(slf.py(), "bubble_sizes_ref"), (slf,))
    }

    /// Append a new BubbleDataPoint object having the values *x*, *y*, and *size*.
    fn add_data_point<'py>(
        slf: &Bound<'py, PyAny>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
        size: &Bound<'py, PyAny>,
        number_format: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let data_point = construct(
            py,
            data_module(py)?,
            "BubbleDataPoint",
            (slf, x, y, size, number_format),
        )?;
        slf.call_method1(intern!(py, "append"), (&data_point,))?;
        Ok(data_point)
    }
}

// ---------------------------------------------------------------------------------------
// Data points
// ---------------------------------------------------------------------------------------

/// Base class providing common members for data point objects.
pub struct BaseDataPoint;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data._BaseDataPoint")]
impl BaseDataPoint {
    #[getter]
    fn number_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        data_point_number_format(slf)
    }

    fn __init__(
        slf: &Bound<'_, PyAny>,
        series_data: &Bound<'_, PyAny>,
        number_format: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        super_init(crate::kit::mixin::registered::<BaseDataPoint>(py)?, slf, ())?;
        slf.setattr(intern!(py, "_series_data"), series_data)?;
        slf.setattr(intern!(py, "_number_format"), number_format)
    }
}

fn data_point_number_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let number_format = slf.getattr(intern!(py, "_number_format"))?;
    if number_format.is_none() {
        return slf
            .getattr(intern!(py, "_series_data"))?
            .getattr(intern!(py, "number_format"));
    }
    Ok(number_format)
}

/// A data point in a category chart series.
pub struct CategoryDataPoint;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.CategoryDataPoint", bases = [BaseDataPoint])]
impl CategoryDataPoint {
    #[getter]
    fn value<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_value"))
    }

    fn __init__(
        slf: &Bound<'_, PyAny>,
        series_data: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
        number_format: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        super_init(
            crate::kit::mixin::registered::<CategoryDataPoint>(py)?,
            slf,
            (series_data, number_format),
        )?;
        slf.setattr(intern!(py, "_value"), value)
    }
}

/// A data point in an XY chart series.
pub struct XyDataPoint;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.XyDataPoint", bases = [BaseDataPoint])]
impl XyDataPoint {
    #[getter]
    fn x<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_x"))
    }

    #[getter]
    fn y<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_y"))
    }

    fn __init__(
        slf: &Bound<'_, PyAny>,
        series_data: &Bound<'_, PyAny>,
        x: &Bound<'_, PyAny>,
        y: &Bound<'_, PyAny>,
        number_format: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        super_init(
            crate::kit::mixin::registered::<XyDataPoint>(py)?,
            slf,
            (series_data, number_format),
        )?;
        slf.setattr(intern!(py, "_x"), x)?;
        slf.setattr(intern!(py, "_y"), y)
    }
}

/// A data point in a bubble chart series.
pub struct BubbleDataPoint;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.data.BubbleDataPoint", bases = [XyDataPoint])]
impl BubbleDataPoint {
    #[getter]
    fn bubble_size<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr(intern!(slf.py(), "_size"))
    }

    fn __init__(
        slf: &Bound<'_, PyAny>,
        series_data: &Bound<'_, PyAny>,
        x: &Bound<'_, PyAny>,
        y: &Bound<'_, PyAny>,
        size: &Bound<'_, PyAny>,
        number_format: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        super_init(
            crate::kit::mixin::registered::<BubbleDataPoint>(py)?,
            slf,
            (series_data, x, y, number_format),
        )?;
        slf.setattr(intern!(py, "_size"), size)
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<BaseChartData>(m)?;
    kit::register_mixin::<CategoryChartData>(m)?;
    kit::register_mixin::<XyChartData>(m)?;
    kit::register_mixin::<BubbleChartData>(m)?;
    kit::register_mixin::<Categories>(m)?;
    kit::register_mixin::<Category>(m)?;
    kit::register_mixin::<BaseSeriesData>(m)?;
    kit::register_mixin::<CategorySeriesData>(m)?;
    kit::register_mixin::<XySeriesData>(m)?;
    kit::register_mixin::<BubbleSeriesData>(m)?;
    kit::register_mixin::<BaseDataPoint>(m)?;
    kit::register_mixin::<CategoryDataPoint>(m)?;
    kit::register_mixin::<XyDataPoint>(m)?;
    kit::register_mixin::<BubbleDataPoint>(m)?;
    kit::register::<LevelChain>(m)?;
    kit::register_function_as(
        m,
        "_category_chart_data_workbook_writer",
        category_workbook_writer_kit,
    )?;
    kit::register_function_as(m, "_xy_chart_data_workbook_writer", xy_workbook_writer_kit)?;
    kit::register_function_as(
        m,
        "_bubble_chart_data_workbook_writer",
        bubble_workbook_writer_kit,
    )?;
    walk::record_stock(m)?;

    Ok(())
}
