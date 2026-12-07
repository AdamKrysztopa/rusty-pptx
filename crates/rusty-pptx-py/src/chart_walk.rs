//! The recursive reads of a category hierarchy (`depth`, `leaf_count`, `index`, `idx`,
//! `levels`), done without recursion on the native stack.
//!
//! python-pptx recurses through Python frames and raises `RecursionError` when they pass
//! `sys.getrecursionlimit()`. Each walk here keeps an explicit stack, in upstream's evaluation
//! order, and counts the frames upstream's recursion would hold (`vd`, the virtual depth) against
//! the interpreter's own accounting, so a hierarchy of any depth either answers or raises the
//! same error at the same depth, and never grows the C stack with the hierarchy.

pub(crate) use crate::kit::recursion::{RecursionScope, with_extra};

use pyo3::exceptions::{PyAttributeError, PyValueError};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;

/// C re-entries of `sum(c.leaf_count for c in ...)` per level, measured on CPython 3.13: the
/// `sum` call and the generator's resume. Before 3.12 the frame counter holds them: 3.9 and 3.10
/// count one a level. The 3.11 cold hierarchy reserves seven units once before a nested sum.
const LEAF_UNITS: usize = 2;
/// C re-entries a leaf count holds beyond two per level, measured on CPython 3.13 against the
/// interpreter's limit of 10000: the deepest hierarchy `Categories.leaf_count` counts is 4961
/// levels and `Category.leaf_count` 4964.
const LEAF_UNITS_BASE: [usize; 2] = [
    76 - crate::kit::recursion::REENTRY_UNITS,
    72 - crate::kit::recursion::REENTRY_UNITS,
];

const DEPTH: usize = 0;
const LEAF_COUNT: usize = 1;
const CATEGORY_INDEX: usize = 2;
const CATEGORIES_INDEX: usize = 3;
const IDX: usize = 4;

static STOCK: PyOnceLock<[Py<PyAny>; 5]> = PyOnceLock::new();
static PROPERTY: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// Records what `Category.depth`, `Category.leaf_count`, `Category.index`, `Categories.index` and
/// `Category.idx` are made of as shipped, from the module being built, before any code can
/// replace them on the classes: the two `index` entries are the native descriptors and the others
/// the getters their `property` wraps.
pub(crate) fn record_stock(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    let category = m.getattr("Category")?;
    let categories = m.getattr("Categories")?;
    let getter = |name: &str| category.getattr(name)?.getattr("fget");
    let stock = [
        getter("depth")?.unbind(),
        getter("leaf_count")?.unbind(),
        category.getattr("index")?.unbind(),
        categories.getattr("index")?.unbind(),
        getter("idx")?.unbind(),
    ];
    let property = py.import("builtins")?.getattr("property")?.unbind();
    let _ = STOCK.set(py, stock);
    let _ = PROPERTY.set(py, property);
    Ok(())
}

/// Whether `node`'s class has the shipped attribute `name` (slot `which`), so that reading it is
/// the walk written here.
fn is_stock(node: &Bound<'_, PyAny>, name: &str, which: usize) -> PyResult<bool> {
    let py = node.py();
    let (Some(stock), Some(property)) = (STOCK.get(py), PROPERTY.get(py)) else {
        return Ok(false);
    };
    let Ok(found) = node.get_type().getattr(name) else {
        return Ok(false);
    };
    let shipped = stock[which].bind(py);
    if which == CATEGORY_INDEX || which == CATEGORIES_INDEX {
        return Ok(found.is(shipped) && !holds_its_own(node, name)?);
    }
    Ok(found.get_type().is(property.bind(py))
        && found
            .getattr(intern!(py, "fget"))
            .is_ok_and(|g| g.is(shipped)))
}

/// Whether `node`'s instance dictionary holds `name`, which a method read finds before the
/// class's. The dictionary is read with `object`'s own `__getattribute__`, so no method of the
/// node's class runs for a read upstream does not make.
fn holds_its_own(node: &Bound<'_, PyAny>, name: &str) -> PyResult<bool> {
    let py = node.py();
    let read = py
        .import(intern!(py, "builtins"))?
        .getattr(intern!(py, "object"))?
        .getattr(intern!(py, "__getattribute__"))?;
    match read.call1((node, intern!(py, "__dict__"))) {
        Ok(own) => own.contains(name),
        Err(error) if error.is_instance_of::<PyAttributeError>(py) => Ok(false),
        Err(error) => Err(error),
    }
}

fn zero<'py>(py: Python<'py>, n: usize) -> PyResult<Bound<'py, PyAny>> {
    Ok(n.into_pyobject(py)?.into_any())
}

struct Level<'py> {
    items: Vec<Bound<'py, PyAny>>,
    next: usize,
    value: Option<Bound<'py, PyAny>>,
    vd: usize,
    category: bool,
}

fn items_of<'py>(node: &Bound<'py, PyAny>, category: bool) -> PyResult<Vec<Bound<'py, PyAny>>> {
    let py = node.py();
    let items = node.getattr(if category {
        intern!(py, "_sub_categories")
    } else {
        intern!(py, "_categories")
    })?;
    if category && !items.is_truthy()? {
        return Ok(Vec::new());
    }
    crate::kit::iter::interruptible(&items)?.collect()
}

/// `Categories.depth` (`category` false) or `Category.depth` of `node`, whose getter is the frame
/// at virtual depth `vd`.
pub(crate) fn depth_of<'py>(
    frames: &mut RecursionScope,
    node: &Bound<'py, PyAny>,
    category: bool,
    vd: usize,
) -> PyResult<Bound<'py, PyAny>> {
    let py = node.py();
    let push =
        |frames: &mut RecursionScope, node: &Bound<'py, PyAny>, category: bool, vd: usize| {
            frames.enter(vd)?;
            PyResult::Ok(Level {
                items: items_of(node, category)?,
                next: 0,
                value: None,
                vd,
                category,
            })
        };
    let mut stack = vec![push(frames, node, category, vd)?];
    let mut delivered: Option<Bound<'py, PyAny>> = None;
    loop {
        let top = stack
            .last_mut()
            .expect("the root frame stays until the end");
        if let Some(value) = delivered.take() {
            match &top.value {
                None => top.value = Some(value),
                Some(first) => {
                    if value.ne(first)? {
                        return Err(PyValueError::new_err("category depth not uniform"));
                    }
                }
            }
            top.next += 1;
        }
        if top.next < top.items.len() {
            let child = top.items[top.next].clone();
            let child_vd = top.vd + 1;
            if is_stock(&child, "depth", DEPTH)? {
                let level = push(frames, &child, true, child_vd)?;
                stack.push(level);
            } else {
                delivered = Some(with_extra(child_vd - 1, || {
                    child.getattr(intern!(py, "depth"))
                })?);
            }
            continue;
        }
        let done = stack.pop().expect("a frame was just read");
        let value = match (done.value, done.category) {
            (Some(first), true) => first.add(1)?,
            (Some(first), false) => first,
            (None, true) => zero(py, 1)?,
            (None, false) => zero(py, 0)?,
        };
        if stack.is_empty() {
            return Ok(value);
        }
        delivered = Some(value);
    }
}

/// `Categories.leaf_count` (`category` false) or `Category.leaf_count` of `node`, whose getter
/// is the frame at virtual depth `vd`.
pub(crate) fn leaf_count_of<'py>(
    frames: &mut RecursionScope,
    node: &Bound<'py, PyAny>,
    category: bool,
    vd: usize,
) -> PyResult<Bound<'py, PyAny>> {
    struct SumLevel<'py, I> {
        items: Option<I>,
        total: Bound<'py, PyAny>,
        vd: usize,
        units: usize,
    }

    let py = node.py();
    let push = |frames: &mut RecursionScope,
                node: &Bound<'py, PyAny>,
                category: bool,
                vd: usize| {
        frames.enter(vd)?;
        let items_name = if category {
            intern!(py, "_sub_categories")
        } else {
            intern!(py, "_categories")
        };
        let leaf = category && !node.getattr(items_name)?.is_truthy()?;
        let items = if leaf {
            None
        } else {
            // The generator expression reads the attribute again after the truth test.
            Some(crate::kit::iter::interruptible(&node.getattr(items_name)?)?)
        };
        let mut units = 0;
        if !leaf {
            frames.enter(vd + 1)?;
            let base = if vd == 1 {
                crate::kit::recursion::per_interpreter(LEAF_UNITS_BASE[usize::from(category)], 0, 0)
            } else {
                0
            };
            units =
                frames.units(crate::kit::recursion::per_interpreter(LEAF_UNITS, 0, 1) + base)?;
        }
        PyResult::Ok(SumLevel {
            units,
            items,
            total: zero(py, usize::from(leaf))?,
            vd,
        })
    };
    let mut stack = vec![push(frames, node, category, vd)?];
    // T13l fitted the 3.11 allowance to a hierarchy with nested sums. A flat chart only
    // calls leaf getters and must not pay that allowance. Keep it across the remaining
    // walk once it enters a nested sum or dispatches to a getter we cannot classify.
    let mut deferred = if vd == 1 {
        crate::kit::recursion::per_interpreter(0, 7, 0)
    } else {
        0
    };
    let mut delivered: Option<Bound<'py, PyAny>> = None;
    loop {
        let top = stack
            .last_mut()
            .expect("the root frame stays until the end");
        if let Some(value) = delivered.take() {
            top.total = top.total.add(value)?;
        }
        if let Some(child) = top.items.as_mut().and_then(Iterator::next).transpose()? {
            let child_vd = top.vd + 2;
            if is_stock(&child, "leaf_count", LEAF_COUNT)? {
                let level = push(frames, &child, true, child_vd)?;
                if deferred > 0 && level.items.is_some() {
                    stack[0].units += frames.units(std::mem::take(&mut deferred))?;
                }
                stack.push(level);
            } else {
                if deferred > 0 {
                    stack[0].units += frames.units(std::mem::take(&mut deferred))?;
                }
                delivered = Some(with_extra(child_vd - 1, || {
                    child.getattr(intern!(py, "leaf_count"))
                })?);
            }
            continue;
        }
        let done = stack.pop().expect("a frame was just read");
        frames.release(done.units);
        let value = done.total;
        if stack.is_empty() {
            return Ok(value);
        }
        delivered = Some(value);
    }
}

fn child_leaf_count<'py>(
    frames: &mut RecursionScope,
    child: &Bound<'py, PyAny>,
    getter_vd: usize,
) -> PyResult<Bound<'py, PyAny>> {
    if is_stock(child, "leaf_count", LEAF_COUNT)? {
        leaf_count_of(frames, child, true, getter_vd)
    } else {
        with_extra(getter_vd - 1, || {
            child.getattr(intern!(child.py(), "leaf_count"))
        })
    }
}

/// `Categories.index(category)` with the method's frame at virtual depth `vd`.
fn categories_index<'py>(
    frames: &mut RecursionScope,
    categories: &Bound<'py, PyAny>,
    category: &Bound<'py, PyAny>,
    vd: usize,
) -> PyResult<Bound<'py, PyAny>> {
    let py = categories.py();
    frames.enter(vd)?;
    let mut index = zero(py, 0)?;
    for this_category in
        crate::kit::iter::interruptible(&categories.getattr(intern!(py, "_categories"))?)?
    {
        let this_category = this_category?;
        if category.is(&this_category) {
            return Ok(index);
        }
        index = index.add(child_leaf_count(frames, &this_category, vd + 1)?)?;
    }
    Err(PyValueError::new_err(
        "category not in top-level categories",
    ))
}

/// `parent.index(child)` with the method's frame at virtual depth `vd`, for a parent that is not a
/// shipped `Category`.
fn other_parent_index<'py>(
    frames: &mut RecursionScope,
    parent: &Bound<'py, PyAny>,
    child: &Bound<'py, PyAny>,
    vd: usize,
) -> PyResult<Bound<'py, PyAny>> {
    if is_stock(parent, "index", CATEGORIES_INDEX)? {
        return categories_index(frames, parent, child, vd);
    }
    with_extra(vd - 1, || {
        parent.call_method1(intern!(parent.py(), "index"), (child,))
    })
}

/// `Category.index(node, sub_category)` with the method's frame at virtual depth `vd`: the chain
/// of parents is walked up first, as upstream's recursion goes, and the sibling counts are added
/// on the way back down.
pub(crate) fn category_index<'py>(
    frames: &mut RecursionScope,
    node: &Bound<'py, PyAny>,
    sub_category: &Bound<'py, PyAny>,
    vd: usize,
) -> PyResult<Bound<'py, PyAny>> {
    let py = node.py();
    let mut chain: Vec<(Bound<'py, PyAny>, Bound<'py, PyAny>, usize)> = Vec::new();
    let mut current = node.clone();
    let mut child = sub_category.clone();
    let mut depth = vd;
    let mut index = loop {
        frames.enter(depth)?;
        let parent = current.getattr(intern!(py, "_parent"))?;
        chain.push((current.clone(), child, depth));
        if is_stock(&parent, "index", CATEGORY_INDEX)? {
            child = current;
            current = parent;
            depth += 1;
        } else {
            break other_parent_index(frames, &parent, &current, depth + 1)?;
        }
    };
    while let Some((level, wanted, level_vd)) = chain.pop() {
        let mut found = false;
        for this_sub_category in
            crate::kit::iter::interruptible(&level.getattr(intern!(py, "_sub_categories"))?)?
        {
            let this_sub_category = this_sub_category?;
            if wanted.is(&this_sub_category) {
                found = true;
                break;
            }
            index = index.add(child_leaf_count(frames, &this_sub_category, level_vd + 1)?)?;
        }
        if !found {
            return Err(PyValueError::new_err("sub_category not in this category"));
        }
    }
    Ok(index)
}

/// `Category.idx` of `node`, whose getter is the frame at virtual depth `getter_vd`.
pub(crate) fn idx_of<'py>(
    frames: &mut RecursionScope,
    node: &Bound<'py, PyAny>,
    getter_vd: usize,
) -> PyResult<Bound<'py, PyAny>> {
    let py = node.py();
    frames.enter(getter_vd)?;
    let parent = node.getattr(intern!(py, "_parent"))?;
    if is_stock(&parent, "index", CATEGORY_INDEX)? {
        category_index(frames, &parent, node, getter_vd + 1)
    } else {
        other_parent_index(frames, &parent, node, getter_vd + 1)
    }
}

/// `child.idx` for a child read inside a frame at virtual depth `frame_vd`.
pub(crate) fn child_idx<'py>(
    frames: &mut RecursionScope,
    child: &Bound<'py, PyAny>,
    frame_vd: usize,
) -> PyResult<Bound<'py, PyAny>> {
    if is_stock(child, "idx", IDX)? {
        idx_of(frames, child, frame_vd + 1)
    } else {
        with_extra(frame_vd, || child.getattr(intern!(child.py(), "idx")))
    }
}

pub(crate) fn root_depth<'py>(
    node: &Bound<'py, PyAny>,
    category: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let mut frames = RecursionScope::new(node.py())?;
    depth_of(&mut frames, node, category, 1)
}

pub(crate) fn root_leaf_count<'py>(
    node: &Bound<'py, PyAny>,
    category: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let mut frames = RecursionScope::new(node.py())?;
    leaf_count_of(&mut frames, node, category, 1)
}

pub(crate) fn root_idx<'py>(node: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let mut frames = RecursionScope::new(node.py())?;
    idx_of(&mut frames, node, 1)
}

pub(crate) fn root_category_index<'py>(
    node: &Bound<'py, PyAny>,
    sub_category: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let mut frames = RecursionScope::new(node.py())?;
    category_index(&mut frames, node, sub_category, 1)
}

pub(crate) fn root_categories_index<'py>(
    node: &Bound<'py, PyAny>,
    category: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let mut frames = RecursionScope::new(node.py())?;
    categories_index(&mut frames, node, category, 1)
}
