//! `pptx.oxml.table.TcRange`: a 2D block of `a:tc` elements, used by `_Cell.merge`. It is a plain
//! Python class over `object` as upstream's is (`python/rusty_pptx/oxml/table.py`), so a stand-in
//! with `tbl`, `row_idx` and `col_idx` is read through the same attributes. Every step is the
//! operation upstream performs, in its order, so the errors and the number of attribute reads are
//! upstream's; the five iterators are the generators upstream's methods are.

use pyo3::prelude::*;
use pyo3::types::{PyInt, PyIterator, PyTuple};

use crate::kit;
use crate::kit::GcRefs;
use crate::kit::iter::{Body, IterCore};
use crate::shared::plain_name;

fn builtin<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("builtins")?.getattr(name)
}

/// `sequence[start:stop]`.
fn sliced<'py>(
    sequence: &Bound<'py, PyAny>,
    start: &Bound<'py, PyAny>,
    stop: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let slice = builtin(sequence.py(), "slice")?.call1((start, stop))?;
    sequence.get_item(slice)
}

fn one(py: Python<'_>) -> Bound<'_, PyAny> {
    PyInt::new(py, 1).into_any()
}

pub struct TcRangeMembers;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.oxml.table.TcRange", export = "_TcRangeMembers")]
impl TcRangeMembers {
    fn __init__(
        slf: &Bound<'_, PyAny>,
        tc: &Bound<'_, PyAny>,
        other_tc: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        slf.setattr("_tc", tc)?;
        slf.setattr("_other_tc", other_tc)
    }

    /// Return instance created from merge-origin tc element.
    #[classmethod]
    fn from_merge_origin<'py>(
        cls: &Bound<'py, PyAny>,
        tc: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let find = tc.getattr("tbl")?.getattr("tc")?;
        let row = tc
            .getattr("row_idx")?
            .add(tc.getattr("rowSpan")?)?
            .sub(one(py))?;
        let col = tc
            .getattr("col_idx")?
            .add(tc.getattr("gridSpan")?)?
            .sub(one(py))?;
        cls.call1((tc, find.call1((row, col))?))
    }

    /// Generate each `a:tc` element not in leftmost column of range.
    fn iter_except_left_col_tcs<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        range_generator(slf, Kind::ExceptLeftCol, "iter_except_left_col_tcs")
    }

    /// Generate each `a:tc` element in non-first rows of range.
    fn iter_except_top_row_tcs<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        range_generator(slf, Kind::ExceptTopRow, "iter_except_top_row_tcs")
    }

    /// Generate each `a:tc` element in leftmost column of range.
    fn iter_left_col_tcs<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        range_generator(slf, Kind::LeftCol, "iter_left_col_tcs")
    }

    /// Generate each `a:tc` element in this range.
    ///
    /// Cell elements are generated left-to-right, top-to-bottom.
    fn iter_tcs<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let rows = sliced(
            &slf.getattr("_tbl")?.getattr("tr_lst")?,
            &slf.getattr("_top")?,
            &slf.getattr("_bottom")?,
        )?;
        let body = RangeBody {
            range: slf.clone().unbind(),
            kind: Kind::All,
            started: true,
            rows: Some(rows.try_iter()?.into_any().unbind()),
            cells: None,
            col_idx: None,
        };
        let name = "TcRange.iter_tcs.<locals>.<genexpr>";
        let iter = kit::new(py, RangeIter::new(body, "<genexpr>", name))?;
        crate::table::wrap_table_generator(py, iter.into_any(), name)
    }

    /// Generate each `a:tc` element in topmost row of range.
    fn iter_top_row_tcs<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        range_generator(slf, Kind::TopRow, "iter_top_row_tcs")
    }

    /// Move all paragraphs in range to origin cell.
    fn move_content_to_origin(slf: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let tcs = builtin(py, "list")?.call1((slf.call_method0("iter_tcs")?,))?;
        let origin_tc = tcs.get_item(0)?;
        let rest = sliced(&tcs, &one(py), &py.None().into_bound(py))?;
        for spanned_tc in rest.try_iter()? {
            origin_tc.call_method1("append_ps_from", (spanned_tc?,))?;
        }
        Ok(())
    }
}

/// True if one or more cells in range are part of a merged cell.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange.contains_merged_cell")]
#[pyo3(name = "_tc_range_contains_merged_cell")]
fn contains_merged_cell<'py>(slf: &Bound<'py, PyAny>) -> PyResult<bool> {
    for tc in kit::iter::interruptible(&slf.call_method0("iter_tcs")?)? {
        let tc = tc?;
        if tc.getattr("gridSpan")?.gt(1)?
            || tc.getattr("rowSpan")?.gt(1)?
            || tc.getattr("hMerge")?.is_truthy()?
            || tc.getattr("vMerge")?.is_truthy()?
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// (row_count, col_count) pair describing size of range.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange.dimensions")]
#[pyo3(name = "_tc_range_dimensions")]
fn dimensions<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
    let [_, _, width, height] = extents_of(slf)?;
    PyTuple::new(slf.py(), [height, width])
}

/// True if both cells provided to constructor are in same table.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange.in_same_table")]
#[pyo3(name = "_tc_range_in_same_table")]
fn in_same_table(slf: &Bound<'_, PyAny>) -> PyResult<bool> {
    let tc = slf.getattr("_tc")?.getattr("tbl")?;
    let other = slf.getattr("_other_tc")?.getattr("tbl")?;
    Ok(tc.is(&other))
}

/// Index of row following last row of range
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange._bottom")]
#[pyo3(name = "_tc_range_bottom")]
fn bottom<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let [_, top, _, height] = extents_of(slf)?;
    top.add(height)
}

/// A (left, top, width, height) tuple describing range extents.
///
/// Note this is normalized to accommodate the various orderings of the corner cells provided
/// on construction, which may be in any of four configurations such as (top-left,
/// bottom-right), (bottom-left, top-right), etc.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange._extents")]
#[pyo3(name = "_tc_range_extents")]
fn extents<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
    let py = slf.py();
    let (tc, other_tc) = (slf.getattr("_tc")?, slf.getattr("_other_tc")?);
    let start_and_size = |idx: Bound<'py, PyAny>, other: Bound<'py, PyAny>| {
        let start = builtin(py, "min")?.call1((&idx, &other))?;
        let size = builtin(py, "abs")?
            .call1((idx.sub(&other)?,))?
            .add(one(py))?;
        PyResult::Ok((start, size))
    };
    let (left, width) = start_and_size(tc.getattr("col_idx")?, other_tc.getattr("col_idx")?)?;
    let (top, height) = start_and_size(tc.getattr("row_idx")?, other_tc.getattr("row_idx")?)?;
    PyTuple::new(py, [left, top, width, height])
}

/// Index of leftmost column in range.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange._left")]
#[pyo3(name = "_tc_range_left")]
fn left<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let [left, _, _, _] = extents_of(slf)?;
    Ok(left)
}

/// Index of column following the last column in range.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange._right")]
#[pyo3(name = "_tc_range_right")]
fn right<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let [left, _, width, _] = extents_of(slf)?;
    left.add(width)
}

/// `a:tbl` element containing this cell range.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange._tbl")]
#[pyo3(name = "_tc_range_tbl")]
fn tbl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_tc")?.getattr("tbl")
}

/// Index of topmost row in range.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.table.TcRange._top")]
#[pyo3(name = "_tc_range_top")]
fn top<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let [_, top, _, _] = extents_of(slf)?;
    Ok(top)
}

/// `left, top, width, height = self._extents`.
fn extents_of<'py>(slf: &Bound<'py, PyAny>) -> PyResult<[Bound<'py, PyAny>; 4]> {
    let mut items = slf.getattr("_extents")?.try_iter()?;
    let mut take = || -> PyResult<Bound<'py, PyAny>> {
        match items.next() {
            Some(item) => item,
            None => Err(pyo3::exceptions::PyValueError::new_err(
                "not enough values to unpack (expected 4)",
            )),
        }
    };
    let found = [take()?, take()?, take()?, take()?];
    if items.next().is_some() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "too many values to unpack (expected 4)",
        ));
    }
    Ok(found)
}

// -------------------------------------------------------------------------------------- iterators

#[derive(Clone, Copy, kit::NoRefs)]
enum Kind {
    All,
    ExceptLeftCol,
    ExceptTopRow,
    LeftCol,
    TopRow,
}

/// The frame of one of upstream's generator functions: nothing runs before the first step.
#[derive(GcRefs)]
struct RangeBody {
    range: Py<PyAny>,
    #[gc(skip)]
    kind: Kind,
    #[gc(skip)]
    started: bool,
    rows: Option<Py<PyAny>>,
    cells: Option<Py<PyAny>>,
    col_idx: Option<Py<PyAny>>,
}

fn next_of<'py>(iterator: &Py<PyAny>, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
    let mut iterator = iterator.bind(py).clone().cast_into::<PyIterator>()?;
    iterator.next().transpose()
}

impl RangeBody {
    /// The statements of the function that run before its first `yield`.
    fn start<'py>(&mut self, range: &Bound<'py, PyAny>) -> PyResult<()> {
        let py = range.py();
        let list = || range.getattr("_tbl")?.getattr("tr_lst");
        match self.kind {
            Kind::All => {}
            Kind::ExceptLeftCol => {
                let rows = sliced(
                    &list()?,
                    &range.getattr("_top")?,
                    &range.getattr("_bottom")?,
                )?;
                self.rows = Some(rows.try_iter()?.into_any().unbind());
            }
            Kind::ExceptTopRow => {
                let rows = sliced(
                    &list()?,
                    &range.getattr("_top")?.add(one(py))?,
                    &range.getattr("_bottom")?,
                )?;
                self.rows = Some(rows.try_iter()?.into_any().unbind());
            }
            Kind::LeftCol => {
                self.col_idx = Some(range.getattr("_left")?.unbind());
                let rows = sliced(
                    &list()?,
                    &range.getattr("_top")?,
                    &range.getattr("_bottom")?,
                )?;
                self.rows = Some(rows.try_iter()?.into_any().unbind());
            }
            Kind::TopRow => {
                let tr = range
                    .getattr("_tbl")?
                    .getattr("tr_lst")?
                    .get_item(range.getattr("_top")?)?;
                let cells = sliced(
                    &tr.getattr("tc_lst")?,
                    &range.getattr("_left")?,
                    &range.getattr("_right")?,
                )?;
                self.cells = Some(cells.try_iter()?.into_any().unbind());
            }
        }
        Ok(())
    }

    /// `tr.tc_lst[...]` for the row just read.
    fn cells_of<'py>(
        &self,
        range: &Bound<'py, PyAny>,
        tr: &Bound<'py, PyAny>,
    ) -> PyResult<Py<PyAny>> {
        let py = range.py();
        let list = tr.getattr("tc_lst")?;
        let from = match self.kind {
            Kind::ExceptLeftCol => range.getattr("_left")?.add(one(py))?,
            _ => range.getattr("_left")?,
        };
        let cells = sliced(&list, &from, &range.getattr("_right")?)?;
        Ok(cells.try_iter()?.into_any().unbind())
    }
}

impl Body for RangeBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let range = self.range.bind(py).clone();
        if !self.started {
            self.started = true;
            self.start(&range)?;
        }
        loop {
            if let Some(cells) = &self.cells {
                if let Some(tc) = next_of(cells, py)? {
                    return Ok(Some(tc.unbind()));
                }
                self.cells = None;
                if matches!(self.kind, Kind::TopRow) {
                    return Ok(None);
                }
            }
            let Some(rows) = &self.rows else {
                return Ok(None);
            };
            let Some(tr) = next_of(rows, py)? else {
                return Ok(None);
            };
            if let (Kind::LeftCol, Some(col_idx)) = (self.kind, &self.col_idx) {
                let tc = tr.getattr("tc_lst")?.get_item(col_idx.bind(py))?;
                return Ok(Some(tc.unbind()));
            }
            self.cells = Some(self.cells_of(&range, &tr)?);
        }
    }
}

#[kit::pyclass(name = "generator", module = "builtins", frozen, weakref)]
pub struct RangeIter {
    core: IterCore,
}

impl RangeIter {
    fn new(body: RangeBody, name: &str, qualname: &str) -> RangeIter {
        RangeIter {
            core: IterCore::named(body, name, qualname),
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl RangeIter {}

/// The generator a `def` with `yield` makes: its body is not entered before the first step.
fn range_generator<'py>(
    slf: &Bound<'py, PyAny>,
    kind: Kind,
    name: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let body = RangeBody {
        range: slf.clone().unbind(),
        kind,
        started: false,
        rows: None,
        cells: None,
        col_idx: None,
    };
    let qualname = format!("TcRange.{name}");
    let iter = kit::new(py, RangeIter::new(body, name, &qualname))?;
    let generator = crate::table::wrap_table_generator(py, iter.into_any(), &qualname)?;
    generator.setattr("__name__", name)?;
    Ok(generator)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register_mixin::<TcRangeMembers>(m)?;
    kit::register::<RangeIter>(m)?;
    plain_name(&py.get_type::<RangeIter>())?;
    kit::register_function_as(
        m,
        "_tc_range_contains_merged_cell",
        contains_merged_cell_kit,
    )?;
    kit::register_function_as(m, "_tc_range_dimensions", dimensions_kit)?;
    kit::register_function_as(m, "_tc_range_in_same_table", in_same_table_kit)?;
    kit::register_function_as(m, "_tc_range_bottom", bottom_kit)?;
    kit::register_function_as(m, "_tc_range_extents", extents_kit)?;
    kit::register_function_as(m, "_tc_range_left", left_kit)?;
    kit::register_function_as(m, "_tc_range_right", right_kit)?;
    kit::register_function_as(m, "_tc_range_tbl", tbl_kit)?;
    kit::register_function_as(m, "_tc_range_top", top_kit)?;
    Ok(())
}
