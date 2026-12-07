//! `pptx.chart.category`: `Categories` and `CategoryLevel` (`Category` is T13's verbatim copy).
//! The members read the attributes upstream reads through Python and hand an element of its own
//! class to core; anything else runs upstream's statements on the object.

use crate::kit;
use pyo3::basic::CompareOp;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyInt, PyIterator, PyList, PySlice, PyString, PySuper, PyTuple};
use rusty_pptx_core::chart::category::{
    Categories as CoreCategories, CategoryLevel as CoreLevel, Flat,
};
use rusty_pptx_core::error::Result;
use rusty_pptx_core::xml::Document;

use crate::chart_plot::member;
use crate::element::{Element, wrap};
use crate::kit::GcRefs;
use crate::kit::iter::{Body, IterCore};
use crate::kit::recursion::{CUnits, Hops, per_interpreter};
use crate::slide::ours;

/// Frames upstream holds below the call at each point native code stands for it, measured by
/// `tests/test_t27b_recursion.py` as the first failing level count and stack depth: on CPython
/// 3.13 and 3.14, and four more before 3.12, where builtin calls count too.
fn upstream_frames(modern: usize) -> usize {
    per_interpreter(modern, modern + 4, modern + 4)
}
/// Below the flat `flattened_labels` property.
const FLAT_FRAMES: usize = 6;
/// Below `flattened_labels`, beyond one per level walked.
const LEVEL_FRAMES: usize = 7;
/// Below a `_parentage` frame while it reads an `idx`.
const PARENT_READ_FRAMES: usize = 5;
/// Below the `__iter__` generator while `cat_pts` reads each `idx`.
const CAT_PTS_FRAMES: usize = 5;
/// Below `CategoryLevel.__getitem__` while it makes the `Category`.
const LEVEL_ITEM_FRAMES: usize = 4;

/// What the shipped classes resolve each attribute the flattened walk goes through to; core
/// answers for them only while every one still resolves to the same object. `None` stands for an
/// attribute the class does not have.
type Resolved = Vec<Option<Py<PyAny>>>;
static STOCK: PyOnceLock<Resolved> = PyOnceLock::new();
/// The `Category` the declaration module defines, with what it resolves its attributes to.
static SHIPPED_CATEGORY: PyOnceLock<(Py<PyAny>, Resolved)> = PyOnceLock::new();
const CATEGORIES_MEMBERS: [&str; 8] = [
    "levels",
    "_iter_flattened_categories",
    "_parentage",
    "__iter__",
    "__getitem__",
    "__getattribute__",
    "__getattr__",
    "_xChart",
];
const LEVEL_MEMBERS: [&str; 6] = [
    "__getitem__",
    "__len__",
    "__iter__",
    "__bool__",
    "__getattribute__",
    "_lvl",
];
const CATEGORY_MEMBERS: [&str; 11] = [
    "__new__",
    "__init__",
    "__str__",
    "__getattribute__",
    "__getattr__",
    "__setattr__",
    "idx",
    "label",
    "_element",
    "_pt",
    "_idx",
];

fn category_module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.category")
}

fn category<'py>(
    py: Python<'py>,
    args: impl pyo3::call::PyCallArgs<'py>,
) -> PyResult<Bound<'py, PyAny>> {
    category_module(py)?.getattr("Category")?.call1(args)
}

/// `read` on the categories over `x_chart`, `None` when it is not an element of a plot class.
fn categories_read<'py, R: crate::answer::Answer + Send>(
    x_chart: &Bound<'py, PyAny>,
    read: impl FnOnce(&Document, CoreCategories) -> Result<R> + Send,
) -> PyResult<Option<(Bound<'py, Element>, R)>> {
    let Some(el) = ours(x_chart) else {
        return Ok(None);
    };
    let found = el.get().read(x_chart.py(), move |doc, n| {
        CoreCategories::of_element(doc, n)?
            .map(|categories| read(doc, categories))
            .transpose()
    })?;
    Ok(found.map(|value| (el, value)))
}

/// [`categories_read`] for a `c:lvl`.
fn level_read<'py, R: crate::answer::Answer + Send>(
    lvl: &Bound<'py, PyAny>,
    read: impl FnOnce(&Document, CoreLevel) -> Result<R> + Send,
) -> PyResult<Option<(Bound<'py, Element>, R)>> {
    let Some(el) = ours(lvl) else {
        return Ok(None);
    };
    let found = el.get().read(lvl.py(), move |doc, n| {
        CoreLevel::of_element(doc, n)?
            .map(|level| read(doc, level))
            .transpose()
    })?;
    Ok(found.map(|value| (el, value)))
}

/// `index` as a machine integer when it is an exact `int` that fits one: the indexes core and
/// CPython's list agree on without asking the object anything.
fn exact_index(index: &Bound<'_, PyAny>) -> Option<isize> {
    index
        .is_exact_instance_of::<PyInt>()
        .then(|| index.extract().ok())
        .flatten()
}

/// `levels[1:]`.
fn rest<'py>(levels: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = levels.py();
    let from_one = py.get_type::<PySlice>().call1((1, py.None()))?;
    levels.get_item(from_one)
}

fn builtin<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("builtins")?.getattr(name)
}

fn resolve(class: &Bound<'_, PyAny>, names: &[&str]) -> PyResult<Resolved> {
    names
        .iter()
        .map(|name| Ok(class.getattr_opt(*name)?.map(Bound::unbind)))
        .collect()
}

fn stock_members(py: Python<'_>) -> PyResult<Resolved> {
    let categories = crate::kit::mixin::registered::<Categories>(py)?;
    let level = crate::kit::mixin::registered::<CategoryLevel>(py)?;
    let mut members = resolve(categories.as_any(), &CATEGORIES_MEMBERS)?;
    members.extend(resolve(level.as_any(), &LEVEL_MEMBERS)?);
    Ok(members)
}

fn unchanged(py: Python<'_>, shipped: &Resolved, now: &Resolved) -> bool {
    shipped.len() == now.len()
        && shipped.iter().zip(now).all(|pair| match pair {
            (Some(shipped), Some(now)) => shipped.bind(py).is(now.bind(py)),
            (None, None) => true,
            _ => false,
        })
}

/// Records the `Category` `rusty_pptx.chart.category` defines, which that module calls once as it
/// is imported, before any other code can hold the class. Later calls change nothing.
#[guard_macros::guarded]
#[kit::pyfunction]
pub(crate) fn _record_shipped_category(class: &Bound<'_, PyAny>) -> PyResult<()> {
    let resolved = resolve(class, &CATEGORY_MEMBERS)?;
    // The first record stands.
    let _ = SHIPPED_CATEGORY.set(class.py(), (class.clone().unbind(), resolved));
    Ok(())
}

/// Whether `class` is the shipped `Category` and resolves every attribute as it did when made.
fn is_shipped_category(class: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = class.py();
    let Some((shipped, resolved)) = SHIPPED_CATEGORY.get(py) else {
        return Ok(false);
    };
    Ok(class.is(shipped.bind(py)) && unchanged(py, resolved, &resolve(class, &CATEGORY_MEMBERS)?))
}

/// Whether reading `slf.flattened_labels` runs only shipped code: `slf` is a `Categories` itself,
/// shadows none of the members the walk goes through, and the classes it builds are the shipped
/// ones, each resolving its attributes as shipped.
fn walks_shipped_code(slf: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = slf.py();
    let class = crate::kit::mixin::registered::<Categories>(py)?;
    if !slf.get_type().is(&class) {
        return Ok(false);
    }
    let module = category_module(py)?;
    if !module
        .getattr("CategoryLevel")?
        .is(&crate::kit::mixin::registered::<CategoryLevel>(py)?)
    {
        return Ok(false);
    }
    let Some(stock) = STOCK.get(py) else {
        return Ok(false);
    };
    if !unchanged(py, stock, &stock_members(py)?) {
        return Ok(false);
    }
    let own = slf.getattr("__dict__")?.cast_into::<PyDict>()?;
    for name in ["_iter_flattened_categories", "_parentage"] {
        if own.contains(name)? {
            return Ok(false);
        }
    }
    is_shipped_category(&module.getattr("Category")?)
}

fn text<'py>(py: Python<'py>, label: &Option<String>) -> Bound<'py, PyString> {
    PyString::new(py, label.as_deref().unwrap_or("None"))
}

/// The tuple of label tuples core's walk answers, with upstream's recursion charged for the
/// levels it walked; `None` for a `_xChart` that is not an element of a plot class.
fn walked_labels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = slf.py();
    let x_chart = slf.getattr("_xChart")?;
    let mut hops = Hops::begin();
    let level_frames = upstream_frames(LEVEL_FRAMES);
    let budget = hops.climbs(py)?.saturating_sub(level_frames);
    let Some((_, flat)) = categories_read(&x_chart, move |doc, categories| {
        categories.flattened_labels(doc, budget)
    })?
    else {
        return Ok(None);
    };
    match flat {
        Flat::Levels {
            rows,
            levels_walked,
        } => {
            if !rows.is_empty() || levels_walked > 0 {
                hops.reach(py, levels_walked + level_frames)?;
            }
            let rows = rows
                .iter()
                .map(|row| PyTuple::new(py, row.iter().map(|label| text(py, label))))
                .collect::<PyResult<Vec<_>>>()?;
            Ok(Some(PyTuple::new(py, rows)?.into_any()))
        }
        Flat::Leaves {
            count,
            labels,
            error,
        } => {
            hops.reach(py, upstream_frames(FLAT_FRAMES))?;
            let rows = PyList::new(py, [py.None()])?
                .call_method1("__mul__", (count,))?
                .cast_into::<PyList>()?;
            if let Some(error) = error {
                return Err(crate::errors::to_py_err(py, error));
            }
            for at in 0..count {
                let label = match labels.get(&at) {
                    Some(label) => text(py, label),
                    None => PyString::new(py, ""),
                };
                rows.set_item(at, PyTuple::new(py, [label])?)?;
            }
            Ok(Some(rows.to_tuple().into_any()))
        }
    }
}

/// `Categories.flattened_labels`, one upstream statement at a time (category.py:67-79).
fn stated_labels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let cat = member(&slf.getattr("_xChart")?, "cat")?;
    if cat.is_none() {
        return Ok(PyTuple::empty(py).into_any());
    }
    let rows = PyList::empty(py);
    if member(&cat, "multiLvlStrRef")?.is_none() {
        for category in crate::kit::iter::interruptible(slf)? {
            rows.append(PyTuple::new(py, [category?.getattr("label")?])?)?;
        }
    } else {
        for flat_cat in
            crate::kit::iter::interruptible(&slf.call_method0("_iter_flattened_categories")?)?
        {
            let labels = PyList::empty(py);
            let backwards = builtin(py, "reversed")?.call1((flat_cat?,))?;
            for category in crate::kit::iter::interruptible(&backwards)? {
                labels.append(category?.getattr("label")?)?;
            }
            rows.append(labels.to_tuple())?;
        }
    }
    Ok(rows.to_tuple().into_any())
}

/// A sequence of |Category| objects, each representing a category label on the plot.
pub struct Categories;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.category.Categories",
    py_bases = ["collections.abc.Sequence"],
    export = "_PlotCategories",
    repr = object
)]
impl Categories {
    fn __init__(slf: &Bound<'_, PyAny>, x_chart: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let module = py.import("rusty_pptx.chart.category")?;
        let parent = kit::source::resolve_global(&module, "super")?
            .call1((kit::source::resolve_global(&module, "Categories")?, slf))?;
        let init = parent.getattr("__init__")?;
        // At the end of the MRO, upstream reinitializes the temporary super object.
        // The generated wrapper has no __class__ cell for that zero-argument call.
        let reinitializes_super = parent.is_exact_instance_of::<PySuper>()
            && init
                .getattr_opt("__self__")?
                .is_some_and(|obj| obj.is(&parent));
        if !reinitializes_super {
            init.call0()?;
        }
        slf.setattr("_xChart", x_chart)
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        idx: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let x_chart = slf.getattr("_xChart")?;
        let found = match exact_index(idx) {
            Some(index) => categories_read(&x_chart, |doc, categories| categories.cat_pts(doc))?
                .map(|found| (index, found)),
            None => None,
        };
        let pt = match found {
            Some((index, (el, pts))) => {
                let len = pts
                    .len()
                    // Preserve the allocation failure for astronomically large lists while
                    // allowing normal sparse indexes without materializing the list.
                    .filter(|&n| (n as u128) <= (1_u128 << 40))
                    .ok_or_else(|| pyo3::exceptions::PyMemoryError::new_err(()))?;
                let at = if index < 0 {
                    len.checked_sub(index.unsigned_abs())
                } else {
                    Some(index.unsigned_abs()).filter(|&at| at < len)
                };
                if at.is_none() {
                    return Err(pyo3::exceptions::PyIndexError::new_err(
                        "list index out of range",
                    ));
                }
                match at.and_then(|at| pts.present.get(&at)) {
                    Some(&node) => wrap(py, &el.get().loc(), node)?,
                    None => py.None().into_bound(py),
                }
            }
            None => x_chart.getattr("cat_pts")?.get_item(idx)?,
        };
        category(py, (pt, idx))
    }

    fn __iter__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let iterator = CategoriesIter::new(slf.clone().unbind());
        Ok(kit::new(slf.py(), iterator)?.into_any())
    }

    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let x_chart = slf.getattr("_xChart")?;
        match categories_read(&x_chart, |doc, categories| categories.len(doc))? {
            Some((_, count)) => kit::text::int_to_py(slf.py(), count),
            None => member(&x_chart, "cat_pt_count"),
        }
    }

    /// An integer representing the number of hierarchical levels in this category collection: 1
    /// for non-hierarchical categories and 0 if no categories are present.
    #[getter]
    fn depth<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let x_chart = slf.getattr("_xChart")?;
        let int = |depth: usize| -> PyResult<Bound<'py, PyAny>> {
            Ok(depth.into_pyobject(py)?.into_any())
        };
        if let Some((_, depth)) =
            categories_read(&x_chart, |doc, categories| categories.depth(doc))?
        {
            return int(depth);
        }
        let cat = member(&x_chart, "cat")?;
        if cat.is_none() {
            return int(0);
        }
        if member(&cat, "multiLvlStrRef")?.is_none() {
            return int(1);
        }
        int(member(&cat, "lvls")?.len()?)
    }

    /// A sequence of tuples, each containing the flattened hierarchy of category labels for a
    /// leaf category, in parent to child order.
    #[getter]
    fn flattened_labels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        if walks_shipped_code(slf)?
            && let Some(labels) = walked_labels(slf)?
        {
            return Ok(labels);
        }
        stated_labels(slf)
    }

    /// A sequence of |CategoryLevel| objects representing the hierarchy of this category
    /// collection, leaf level first.
    #[getter]
    fn levels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let x_chart = slf.getattr("_xChart")?;
        let level_of =
            |lvl: Bound<'py, PyAny>| category_module(py)?.getattr("CategoryLevel")?.call1((lvl,));
        let levels = PyList::empty(py);
        if let Some((el, found)) =
            categories_read(&x_chart, |doc, categories| categories.levels(doc))?
        {
            for node in found {
                levels.append(level_of(wrap(py, &el.get().loc(), node)?)?)?;
            }
            return Ok(levels.into_any());
        }
        let cat = member(&x_chart, "cat")?;
        if !cat.is_none() {
            for lvl in crate::kit::iter::interruptible(&member(&cat, "lvls")?)? {
                levels.append(level_of(lvl?)?)?;
            }
        }
        Ok(levels.into_any())
    }

    /// Generate a tuple for each leaf category: the leaf category followed by its parents.
    fn _iter_flattened_categories<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let iterator = FlattenedIter::new(slf.clone().unbind());
        Ok(kit::new(slf.py(), iterator)?.into_any())
    }

    /// A tuple formed by recursively concatenating *categories* with its next ancestor from
    /// *levels* (category.py:111-142). Where `self._parentage` is this method itself, the next
    /// level is a turn of a loop that counts upstream's frame, so a hierarchy of any depth keeps
    /// off the C stack.
    fn _parentage<'py>(
        slf: &Bound<'py, PyAny>,
        categories: &Bound<'py, PyAny>,
        levels: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let tuple = |of: &Bound<'py, PyAny>| builtin(py, "tuple")?.call1((of,));
        let (mut categories, mut levels) = (categories.clone(), levels.clone());
        let mut frames = Hops::begin();
        loop {
            if !levels.is_truthy()? || !levels.get_item(0)?.is_truthy()? {
                return tuple(&categories);
            }
            let parent_level = levels.get_item(0)?;
            let remaining = rest(&levels)?;
            let leaf_node = categories.get_item(0)?;
            let mut parent = parent_level.get_item(0)?;
            frames.reach(py, frames.count() + upstream_frames(PARENT_READ_FRAMES))?;
            for candidate in crate::kit::iter::interruptible(&parent_level)? {
                let candidate = candidate?;
                let past = candidate
                    .getattr("idx")?
                    .rich_compare(leaf_node.getattr("idx")?, CompareOp::Gt)?;
                if past.is_truthy()? {
                    break;
                }
                parent = candidate;
            }
            let extended = tuple(&categories)?.add(PyTuple::new(py, [parent])?)?;
            let next = slf.getattr("_parentage")?;
            if !is_stock_parentage(slf, &next)? {
                return next.call1((extended, remaining));
            }
            frames.hop(py)?;
            (categories, levels) = (extended, remaining);
        }
    }
}

/// Whether `method`, what `self._parentage` resolved to, is the shipped method bound to `slf`.
fn is_stock_parentage(slf: &Bound<'_, PyAny>, method: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = slf.py();
    let at = CATEGORIES_MEMBERS
        .iter()
        .position(|name| *name == "_parentage");
    let Some(shipped) = STOCK
        .get(py)
        .zip(at)
        .and_then(|(stock, at)| stock[at].as_ref())
    else {
        return Ok(false);
    };
    let (Ok(function), Ok(bound_to)) = (method.getattr("__func__"), method.getattr("__self__"))
    else {
        return Ok(false);
    };
    Ok(method
        .get_type()
        .is(py.import("types")?.getattr("MethodType")?)
        && function.is(shipped.bind(py))
        && bound_to.is(slf))
}

/// The frame of upstream's `Categories.__iter__` generator: the first resume reads `cat_pts`.
#[derive(GcRefs)]
struct CategoriesBody {
    slf: Py<PyAny>,
    points: Option<Py<PyIterator>>,
    #[gc(skip)]
    started: bool,
    #[gc(skip)]
    next: u64,
}

impl Body for CategoriesBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        // Before 3.12 upstream's generator also counts the builtin call its body makes.
        let _units = CUnits::enter(py, per_interpreter(0, 1, 1))?;
        if !self.started {
            self.started = true;
            let x_chart = self.slf.bind(py).getattr("_xChart")?;
            if ours(&x_chart).is_some() {
                Hops::begin().reach(py, upstream_frames(CAT_PTS_FRAMES))?;
            }
            let cat_pts = x_chart.getattr("cat_pts")?;
            self.points = Some(cat_pts.try_iter()?.unbind());
        }
        let Some(points) = &self.points else {
            return Ok(None);
        };
        let Some(pt) = points.bind(py).clone().next() else {
            return Ok(None);
        };
        let idx = self.next;
        self.next += 1;
        Ok(Some(category(py, (pt?, idx))?.unbind()))
    }
}

#[kit::pyclass(name = "generator", module = "builtins", frozen, weakref)]
pub struct CategoriesIter {
    core: IterCore,
}

impl CategoriesIter {
    fn new(slf: Py<PyAny>) -> CategoriesIter {
        let body = CategoriesBody {
            slf,
            points: None,
            started: false,
            next: 0,
        };
        CategoriesIter {
            core: IterCore::named(body, "__iter__", "Categories.__iter__"),
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl CategoriesIter {}

/// The frame of upstream's `_iter_flattened_categories` generator.
#[derive(GcRefs)]
struct FlattenedBody {
    slf: Py<PyAny>,
    leaves: Option<Py<PyIterator>>,
    remaining: Option<Py<PyAny>>,
    #[gc(skip)]
    started: bool,
}

impl Body for FlattenedBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let slf = self.slf.bind(py).clone();
        if !self.started {
            self.started = true;
            let levels = slf.getattr("levels")?;
            if !levels.is_truthy()? {
                return Ok(None);
            }
            let leaf_level = levels.get_item(0)?;
            self.remaining = Some(rest(&levels)?.unbind());
            self.leaves = Some(leaf_level.try_iter()?.unbind());
        }
        let (Some(leaves), Some(remaining)) = (&self.leaves, &self.remaining) else {
            return Ok(None);
        };
        let Some(category) = leaves.bind(py).clone().next() else {
            return Ok(None);
        };
        let categories = PyTuple::new(py, [category?])?;
        let row = slf.call_method1("_parentage", (categories, remaining.bind(py)))?;
        Ok(Some(row.unbind()))
    }
}

#[kit::pyclass(name = "generator", module = "builtins", frozen, weakref)]
pub struct FlattenedIter {
    core: IterCore,
}

impl FlattenedIter {
    fn new(slf: Py<PyAny>) -> FlattenedIter {
        let body = FlattenedBody {
            slf,
            leaves: None,
            remaining: None,
            started: false,
        };
        FlattenedIter {
            core: IterCore::named(
                body,
                "_iter_flattened_categories",
                "Categories._iter_flattened_categories",
            ),
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl FlattenedIter {}

/// A sequence of |Category| objects representing a single level in a hierarchical category axis.
pub struct CategoryLevel;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.category.CategoryLevel",
    py_bases = ["collections.abc.Sequence"],
    export = "CategoryLevel",
    repr = object
)]
impl CategoryLevel {
    fn __init__(slf: &Bound<'_, PyAny>, lvl: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.setattr("_element", lvl)?;
        slf.setattr("_lvl", lvl)
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        offset: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let class = category_module(py)?.getattr("Category")?;
        let lvl = slf.getattr("_lvl")?;
        let found = match exact_index(offset) {
            Some(index) => level_read(&lvl, |doc, level| level.pt_at(doc, index))?,
            None => None,
        };
        let pt = match found {
            Some((el, node)) => wrap(py, &el.get().loc(), node)?,
            None => member(&lvl, "pt_lst")?.get_item(offset)?,
        };
        if ours(&pt).is_some() {
            Hops::begin().reach(py, upstream_frames(LEVEL_ITEM_FRAMES))?;
        }
        class.call1((pt,))
    }

    fn __len__(slf: &Bound<'_, PyAny>) -> PyResult<usize> {
        let lvl = slf.getattr("_lvl")?;
        match level_read(&lvl, |doc, level| level.len(doc))? {
            Some((_, len)) => Ok(len),
            None => member(&lvl, "pt_lst")?.len(),
        }
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register_mixin::<Categories>(m)?;
    kit::register_mixin::<CategoryLevel>(m)?;
    kit::register::<CategoriesIter>(m)?;
    kit::register::<FlattenedIter>(m)?;
    kit::register_function(m, _record_shipped_category_kit)?;
    // A second import of the module records the same objects.
    let _ = STOCK.set(py, stock_members(py)?);
    Ok(())
}
