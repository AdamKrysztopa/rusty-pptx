//! `pptx.table`: Table, _Cell, _Column, _Row and their collections, and the table side of a graphic
//! frame. State lives in the instance `__dict__` under upstream's attribute names and every step is the
//! operation upstream performs, so a stand-in element or an unusual argument reaches the error
//! upstream reaches. The three iterators are one generator class.

use pyo3::exceptions::{PyIndexError, PyNotImplementedError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyInt, PyIterator, PyString, PyTuple};
use rusty_pptx_core::table as core;

use crate::convert::percent_format;
use crate::dml::{ecall, eget, eset};
use crate::kit::iter::{Body, Held, Hold, IterCore};
use crate::kit::recursion::{RecursionScope, with_extra};
use crate::kit::{self, GcRefs};
use crate::shapes::Subshape;
use crate::shared::plain_name;
use crate::slide::ours;

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn module_class<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

/// `(_Cell(tc, parent) ...)`: the class is looked up when the cell is made, as a global is.
fn new_cell<'py>(
    py: Python<'py>,
    tc: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    module_class(py, "rusty_pptx.table", "_Cell")?.call1((tc, parent))
}

/// `if idx < 0 or idx >= size: raise IndexError(template % idx)`.
fn check_index(
    idx: &Bound<'_, PyAny>,
    size: impl FnOnce() -> PyResult<usize>,
    template: &str,
) -> PyResult<()> {
    if idx.lt(0)? || idx.ge(size()?)? {
        let message = percent_format(idx.py(), template, idx)?;
        return Err(PyIndexError::new_err((message.unbind(),)));
    }
    Ok(())
}

// ------------------------------------------------------------------------------------ iterators

fn step<'py>(it: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
    let mut iterator = it.clone().cast_into::<PyIterator>()?;
    iterator.next().transpose()
}

/// Whether stepping `source` runs Python code of its own (a generator, or a class whose
/// `__next__` is a Python function), which upstream's generator enters as one more frame.
fn runs_python_code(source: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = source.py();
    let types = py.import("types")?;
    let ty = source.get_type();
    if ty.is(&types.getattr("GeneratorType")?) {
        return Ok(true);
    }
    match ty.getattr("__next__") {
        Ok(next) => next.is_instance(&types.getattr("FunctionType")?),
        Err(_) => Ok(false),
    }
}

/// Python frames a row's `tc_lst` read holds below the generator that makes it.
const ROW_ACCESSOR: usize = 1;
/// Python frames `_Cell(tc, parent)` holds below the generator that makes it, measured against
/// python-pptx at the depth where a chain starts to fail (`test_nested_table_iterators_fail_at_the_depth_upstream_fails`).
const CELL_CONSTRUCTION: usize = 4;
/// Before CPython 3.12 the real calls of `_Cell(tc, parent)` count in the counter the level is
/// charged to, three of the four (`test_nested_table_iterators_fail_at_the_depth_upstream_fails`).
const CELL_CONSTRUCTION_BEFORE_3_12: usize = 3;

pub(crate) const ITER_CELLS: &str = "Table.iter_cells.<locals>.<genexpr>";
pub(crate) const ROW_CELLS: &str = "_CellCollection.__iter__.<locals>.<genexpr>";
pub(crate) const ITER_TCS: &str = "CT_Table.iter_tcs.<locals>.<genexpr>";

#[derive(GcRefs)]
struct GuardedTableSourceBody {
    source: Py<PyAny>,
}

impl Body for GuardedTableSourceBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        step(self.source.bind(py)).map(|item| item.map(Bound::unbind))
    }
}

#[kit::pyclass(name = "_GuardedTableSource", module = "rusty_pptx.table", frozen)]
struct GuardedTableSource {
    core: IterCore,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl GuardedTableSource {}

static MAKE_CELL: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static FUNCTION_TYPE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// The generator expression `name` that `module` (`python/rusty_pptx/`) holds, as the function
/// `types.FunctionType` makes of its code over `globals`: the generator it makes has its code in
/// that file, as upstream's generators have theirs in `pptx/table.py` and `pptx/oxml/table.py`.
fn adapter_function<'py>(
    py: Python<'py>,
    module: &str,
    name: &str,
    globals: &Bound<'py, PyAny>,
    closure: Option<&Bound<'py, PyTuple>>,
) -> PyResult<Bound<'py, PyAny>> {
    let function_type = FUNCTION_TYPE.get_or_try_init(py, || {
        Ok::<_, PyErr>(py.import("types")?.getattr("FunctionType")?.unbind())
    })?;
    let code = py.import(module)?.getattr(name)?.getattr("gi_code")?;
    function_type
        .bind(py)
        .call1((code, globals, py.None(), py.None(), closure))
}

fn cell_generator<'py>(
    py: Python<'py>,
    source: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let make_cell = MAKE_CELL.get_or_try_init(py, || {
        let module = kit::source::module(
            py,
            c"import rusty_pptx.table as table\ndef _cell(cell, parent):\n    return table._Cell(cell, parent)\ndef _construct(cell, parent):\n    return _cell(cell, parent)\ndef _make_cell(cell, parent):\n    return _construct(cell, parent)\n",
            c"rusty_pptx_table_iterator.py",
            c"rusty_pptx_table_iterator",
        )?;
        Ok::<_, PyErr>(module.getattr("_make_cell")?.unbind())
    })?;
    // Before 3.12, generator steps recurse on the native stack without an interpreter
    // stack check. The native source enters the shared guard for each generator level.
    let guarded;
    let source = if py.version_info() < (3, 12) {
        guarded = kit::new(
            py,
            GuardedTableSource {
                core: IterCore::new(GuardedTableSourceBody {
                    source: source.clone().unbind(),
                }),
            },
        )?
        .into_any();
        &guarded
    } else {
        source
    };
    let globals = PyDict::new(py);
    globals.set_item("__builtins__", py.import("builtins")?)?;
    globals.set_item("_make_cell", make_cell.bind(py))?;
    let self_cell = py.import("types")?.getattr("CellType")?.call1((parent,))?;
    let closure = PyTuple::new(py, [self_cell])?;
    let function = adapter_function(
        py,
        "rusty_pptx.table",
        "_iter_cells_adapter",
        &globals,
        Some(&closure),
    )?;
    let generator = function.call1((source.try_iter()?,))?;
    generator.setattr("__qualname__", ITER_CELLS)?;
    Ok(generator)
}

/// `(item for item in source)` with its code in the table module `qualname` names: a table
/// generator of `rusty_pptx/oxml/table.py` or of `rusty_pptx/table.py`.
pub(crate) fn wrap_table_generator<'py>(
    py: Python<'py>,
    source: Bound<'py, PyAny>,
    qualname: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let (module, name) = if qualname.starts_with("CT_Table") || qualname.starts_with("TcRange") {
        ("rusty_pptx.oxml.table", "_generator_adapter")
    } else {
        ("rusty_pptx.table", "_generator_adapter")
    };
    let globals = py.import(module)?.getattr("__dict__")?;
    let function = adapter_function(py, module, name, &globals, None)?;
    let generator = function.call1((source.try_iter()?,))?;
    generator.setattr("__qualname__", qualname)?;
    Ok(generator)
}

/// The frame of the generator expression upstream runs: the cells of `iter_tcs()` (the row list
/// is taken when the iterator is made, each row's cells when its turn comes) or, for `_Cell(tc, parent)`
/// mapping, the `_Cell` of each item of another iterator. A mapping iterator holds its owner only
/// until it is exhausted, fails or is cleared; a chain of mapping iterators is stepped from its
/// innermost source outwards, so its depth costs heap and not native stack.
#[derive(GcRefs)]
struct TableBody {
    source: Option<Py<PyAny>>,
    current: Option<Py<PyAny>>,
    parent: Option<Py<PyAny>>,
    #[gc(skip)]
    mapped: bool,
}

/// What a chain of mapping levels finally draws from.
enum Tail<'py> {
    Finished,
    Rows(Held<TableBody>),
    Foreign(Bound<'py, PyAny>),
}

impl TableBody {
    /// The next cell element of an iterator over rows, whose generator frame sits `depth` frames
    /// below the caller: reading a row's `tc_lst` is a call of Python code from that frame.
    fn next_tc<'py>(
        &mut self,
        py: Python<'py>,
        frames: &mut RecursionScope,
        depth: usize,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        loop {
            let Some(source) = self.source.as_ref().map(|s| s.clone_ref(py)) else {
                return Ok(None);
            };
            if let Some(cells) = self.current.as_ref().map(|c| c.clone_ref(py)) {
                if let Some(tc) = step(cells.bind(py))? {
                    return Ok(Some(tc));
                }
                drop(self.current.take());
                continue;
            }
            let Some(tr) = step(source.bind(py))? else {
                return Ok(None);
            };
            frames.enter(depth + ROW_ACCESSOR)?;
            let cells = eget(&tr, "tc_lst")?.try_iter()?;
            drop(self.current.replace(cells.into_any().unbind()));
        }
    }

    /// Holds the mapping levels from this one inwards (outermost first, this one not among them)
    /// until the source that none of them maps.
    #[inline(never)]
    fn walk_in<'py>(&self, py: Python<'py>, held: &mut Vec<Held<TableBody>>) -> Tail<'py> {
        let mut next = self.source.as_ref().map(|s| s.clone_ref(py));
        loop {
            let Some(source) = next.take() else {
                return Tail::Finished;
            };
            let source = source.into_bound(py);
            let Ok(inner) = source.clone().cast_into::<TableIter>() else {
                return Tail::Foreign(source);
            };
            match inner.get().core.hold::<TableBody>() {
                Ok(mut level) => {
                    if level.body_mut().mapped {
                        next = level.body_mut().source.as_ref().map(|s| s.clone_ref(py));
                        held.push(level);
                    } else {
                        return Tail::Rows(level);
                    }
                }
                Err(Hold::Finished) => return Tail::Finished,
                Err(Hold::Busy | Hold::Other) => return Tail::Foreign(source),
            }
        }
    }

    /// The step of the innermost source: a held rows level, or any other iterator.
    #[inline(never)]
    fn step_tail<'py>(
        py: Python<'py>,
        frames: &mut RecursionScope,
        tail: Tail<'py>,
        levels: usize,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        match tail {
            Tail::Finished => Ok(None),
            Tail::Rows(mut inner) => {
                let item = inner.body_mut().next_tc(py, frames, levels + 1);
                if matches!(item, Ok(Some(_))) {
                    inner.suspend();
                } else {
                    inner.finish();
                }
                item
            }
            Tail::Foreign(source) => {
                let python = runs_python_code(&source)?;
                if python {
                    // Before 3.12 the source's own frame counts when it is entered.
                    frames.enter(levels + kit::recursion::per_interpreter(1, 0, 0))?;
                } else if py.version_info() < (3, 13) {
                    // Up to 3.12 a generator being resumed is a frame the limit counts, so a
                    // chain over a source that runs no Python code is as deep as its levels.
                    frames.enter(levels)?;
                }
                with_extra(levels, || step(&source))
            }
        }
    }

    /// The `_Cell` of `item` made by the level at `index` (0 for the outermost), or the item that
    /// ended it.
    fn map_level<'py>(
        py: Python<'py>,
        frames: &mut RecursionScope,
        parent: Option<&Py<PyAny>>,
        index: usize,
        item: PyResult<Option<Bound<'py, PyAny>>>,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        match item {
            Ok(Some(tc)) => match parent {
                Some(parent) => frames
                    .enter(
                        index
                            + 1
                            + kit::recursion::per_interpreter(
                                CELL_CONSTRUCTION - 1,
                                CELL_CONSTRUCTION_BEFORE_3_12,
                                CELL_CONSTRUCTION_BEFORE_3_12,
                            ),
                    )
                    .and_then(|()| new_cell(py, &tc, parent.bind(py)))
                    .map(Some),
                None => Ok(None),
            },
            done => done,
        }
    }

    /// Maps the item outwards from the innermost held level: a level that is not given an item is
    /// finished, together with every level outside it, and the levels inside it are put back.
    #[inline(never)]
    fn map_out<'py>(
        &self,
        py: Python<'py>,
        frames: &mut RecursionScope,
        held: Vec<Held<TableBody>>,
        mut item: PyResult<Option<Bound<'py, PyAny>>>,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        for (index, mut level) in held.into_iter().enumerate().rev() {
            item = Self::map_level(
                py,
                frames,
                level.body_mut().parent.as_ref(),
                index + 1,
                item,
            );
            if matches!(item, Ok(Some(_))) {
                level.suspend();
            } else {
                level.finish();
            }
        }
        Self::map_level(py, frames, self.parent.as_ref(), 0, item)
    }
}

impl Body for TableBody {
    /// Each level of a chain is a generator frame upstream, so a level is charged to the
    /// interpreter's recursion accounting as one; the iterators entered before the one that
    /// exceeds the limit end, as the generators they stand for do.
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let mut frames = RecursionScope::new(py)?;
        let item = if self.mapped {
            let mut held = Vec::new();
            let tail = self.walk_in(py, &mut held);
            let item = Self::step_tail(py, &mut frames, tail, held.len() + 1);
            self.map_out(py, &mut frames, held, item)
        } else {
            self.next_tc(py, &mut frames, 1)
        };
        Ok(item?.map(Bound::unbind))
    }
}

#[kit::pyclass(name = "generator", module = "builtins", frozen, weakref)]
pub struct TableIter {
    core: IterCore,
}

impl TableIter {
    pub(crate) fn over_rows(rows: Py<PyAny>, qualname: &str) -> TableIter {
        TableIter::new(
            TableBody {
                source: Some(rows),
                current: None,
                parent: None,
                mapped: false,
            },
            qualname,
        )
    }

    fn mapped(source: Py<PyAny>, parent: Py<PyAny>, qualname: &str) -> TableIter {
        TableIter::new(
            TableBody {
                source: Some(source),
                current: None,
                parent: Some(parent),
                mapped: true,
            },
            qualname,
        )
    }

    fn new(body: TableBody, qualname: &str) -> TableIter {
        TableIter {
            core: IterCore::named(body, "<genexpr>", qualname),
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl TableIter {}

// --------------------------------------------------------------------------------------- Table

/// A DrawingML table object.
///
/// Not intended to be constructed directly, use
/// :meth:`.Slide.shapes.add_table` to add a table to a slide.
#[kit::pyclass(
    name = "Table",
    module = "rusty_pptx.table",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Table;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.table.Table", gc)]
impl Table {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Table
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [tbl, graphic_frame] = kit::bind!("pptx.table.Table.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_tbl", tbl)?;
        slf.setattr("_graphic_frame", graphic_frame)
    }

    /// Return cell at `row_idx`, `col_idx`.
    ///
    /// Return value is an instance of |_Cell|. `row_idx` and `col_idx` are zero-based, e.g.
    /// cell(0, 0) is the top, left cell in the table.
    #[pyo3(signature = (*args, **kwargs))]
    fn cell<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [row_idx, col_idx] = kit::bind!("pptx.table.Table.cell", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let cell = module_class(slf.py(), "rusty_pptx.table", "_Cell")?;
        let tc = slf
            .getattr("_tbl")?
            .call_method1("tc", (row_idx, col_idx))?;
        cell.call1((tc, slf))
    }

    /// Read/write. Distinct formatting is used, for example, when the first column contains row
    /// headings (is a side-heading column).
    #[getter]
    fn first_col<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tbl")?, "firstCol")
    }

    #[setter(first_col)]
    fn set_first_col(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::oxml_table::set_table_boolean(&slf.getattr("_tbl")?, "firstCol", value)
    }

    /// Read/write. Distinct formatting is used, for example, when the first row contains column
    /// headings.
    #[getter]
    fn first_row<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tbl")?, "firstRow")
    }

    #[setter(first_row)]
    fn set_first_row(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::oxml_table::set_table_boolean(&slf.getattr("_tbl")?, "firstRow", value)
    }

    /// Read/write. Used to allow rows to be traversed more easily without losing track of which
    /// row is being read.
    #[getter]
    fn horz_banding<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tbl")?, "bandRow")
    }

    #[setter(horz_banding)]
    fn set_horz_banding(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::oxml_table::set_table_boolean(&slf.getattr("_tbl")?, "bandRow", value)
    }

    /// Generate _Cell object for each cell in this table.
    ///
    /// Each grid cell is generated in left-to-right, top-to-bottom order.
    #[pyo3(signature = (*args, **kwargs))]
    fn iter_cells<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!("pptx.table.Table.iter_cells", args, kwargs)?;
        let py = slf.py();
        let tcs = slf.getattr("_tbl")?.call_method0("iter_tcs")?;
        let source = tcs.try_iter()?.into_any();
        cell_generator(py, &source, slf.as_any())
    }

    /// Read/write. Used, for example, when a row totals column appears at the far right of the
    /// table.
    #[getter]
    fn last_col<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tbl")?, "lastCol")
    }

    #[setter(last_col)]
    fn set_last_col(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::oxml_table::set_table_boolean(&slf.getattr("_tbl")?, "lastCol", value)
    }

    /// Read/write. Used, for example, when a totals row appears as the bottom row.
    #[getter]
    fn last_row<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tbl")?, "lastRow")
    }

    #[setter(last_row)]
    fn set_last_row(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::oxml_table::set_table_boolean(&slf.getattr("_tbl")?, "lastRow", value)
    }

    /// Called by a row when its height changes.
    ///
    /// Triggers the graphic frame to recalculate its total height (as the sum of the row
    /// heights).
    #[pyo3(signature = (*args, **kwargs))]
    fn notify_height_changed<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!("pptx.table.Table.notify_height_changed", args, kwargs)?;
        let py = slf.py();
        let module = py.import("rusty_pptx.table")?;
        let emu = module.getattr("Emu")?;
        let sum = kit::source::resolve_global(&module, "sum")?;
        let mut heights = Vec::new();
        for row in slf.getattr("rows")?.try_iter()? {
            heights.push(row?.getattr("height")?);
        }
        let total = sum.call1((pyo3::types::PyList::new(py, heights)?,))?;
        let height = emu.call1((total,))?;
        slf.getattr("_graphic_frame")?.setattr("height", height)?;
        Ok(py.None().into_bound(py))
    }

    /// Called by a column when its width changes.
    ///
    /// Triggers the graphic frame to recalculate its total width (as the sum of the column
    /// widths).
    #[pyo3(signature = (*args, **kwargs))]
    fn notify_width_changed<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!("pptx.table.Table.notify_width_changed", args, kwargs)?;
        let py = slf.py();
        let module = py.import("rusty_pptx.table")?;
        let emu = module.getattr("Emu")?;
        let sum = kit::source::resolve_global(&module, "sum")?;
        let mut widths = Vec::new();
        for col in slf.getattr("columns")?.try_iter()? {
            widths.push(col?.getattr("width")?);
        }
        let total = sum.call1((pyo3::types::PyList::new(py, widths)?,))?;
        let width = emu.call1((total,))?;
        slf.getattr("_graphic_frame")?.setattr("width", width)?;
        Ok(py.None().into_bound(py))
    }

    /// The package part containing this table.
    #[getter]
    fn part<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_graphic_frame")?.getattr("part")
    }

    /// Read/write. Used to allow columns to be traversed more easily without losing track of
    /// which column is being read.
    #[getter]
    fn vert_banding<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tbl")?, "bandCol")
    }

    #[setter(vert_banding)]
    fn set_vert_banding(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::oxml_table::set_table_boolean(&slf.getattr("_tbl")?, "bandCol", value)
    }
}

/// `Table.columns`: |_ColumnCollection| instance for this table.
///
/// Provides access to |_Column| objects representing the table's columns. |_Column| objects
/// are accessed using list notation, e.g. `col = tbl.columns[0]`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "columns")]
fn table_columns<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    module_class(slf.py(), "rusty_pptx.table", "_ColumnCollection")?
        .call1((slf.getattr("_tbl")?, slf))
}

/// `Table.rows`: |_RowCollection| instance for this table.
///
/// Provides access to |_Row| objects representing the table's rows. |_Row| objects are
/// accessed using list notation, e.g. `col = tbl.rows[0]`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "rows")]
fn table_rows<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    module_class(slf.py(), "rusty_pptx.table", "_RowCollection")?.call1((slf.getattr("_tbl")?, slf))
}

// ---------------------------------------------------------------------------------------- _Cell

/// Table cell
#[kit::pyclass(
    name = "_Cell",
    module = "rusty_pptx.table",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Cell;

fn cell_chain() -> PyClassInitializer<Cell> {
    PyClassInitializer::from(Subshape::blank()).add_subclass(Cell)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.table._Cell", gc)]
impl Cell {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        cell_chain()
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [tc, parent] = kit::bind!("pptx.table._Cell.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_parent", parent)?;
        slf.setattr("_tc", tc)
    }

    /// |True| if this object proxies the same element as `other`.
    ///
    /// Equality for proxy objects is defined as referring to the same XML element, whether or not
    /// they are the same proxy object instance.
    #[pyo3(signature = (*args, **kwargs))]
    fn __eq__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<bool> {
        let [other] = kit::bind!("pptx.table._Cell.__eq__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        if !other.is_instance(&slf.get_type())? {
            return Ok(false);
        }
        Ok(slf.getattr("_tc")?.is(&other.getattr("_tc")?))
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __ne__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<bool> {
        let [other] = kit::bind!("pptx.table._Cell.__ne__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        if !other.is_instance(&slf.get_type())? {
            return Ok(true);
        }
        Ok(!slf.getattr("_tc")?.is(&other.getattr("_tc")?))
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        crate::convert::default_object_repr(slf.as_any())
    }

    /// True if this cell is the top-left grid cell in a merged cell.
    #[getter]
    fn is_merge_origin<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "is_merge_origin")
    }

    /// True if this cell is spanned by a merge-origin cell.
    ///
    /// A merge-origin cell "spans" the other grid cells in its merge range, consuming their area
    /// and "shadowing" the spanned grid cells.
    ///
    /// Note this value is |False| for a merge-origin cell. A merge-origin cell spans other grid
    /// cells, but is not itself a spanned cell.
    #[getter]
    fn is_spanned<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "is_spanned")
    }

    #[getter]
    fn margin_left<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "marL")
    }

    #[setter(margin_left)]
    fn set_margin_left(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.call_method1("_validate_margin_value", (value,))?;
        eset(&slf.getattr("_tc")?, "marL", value)
    }

    #[getter]
    fn margin_right<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "marR")
    }

    #[setter(margin_right)]
    fn set_margin_right(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.call_method1("_validate_margin_value", (value,))?;
        eset(&slf.getattr("_tc")?, "marR", value)
    }

    #[getter]
    fn margin_top<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "marT")
    }

    #[setter(margin_top)]
    fn set_margin_top(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.call_method1("_validate_margin_value", (value,))?;
        eset(&slf.getattr("_tc")?, "marT", value)
    }

    #[getter]
    fn margin_bottom<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "marB")
    }

    #[setter(margin_bottom)]
    fn set_margin_bottom(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.call_method1("_validate_margin_value", (value,))?;
        eset(&slf.getattr("_tc")?, "marB", value)
    }

    /// Create merged cell from this cell to `other_cell`.
    ///
    /// This cell and `other_cell` specify opposite corners of the merged cell range. Either
    /// diagonal of the cell region may be specified in either order, e.g. self=bottom-right,
    /// other_cell=top-left, etc.
    ///
    /// Raises |ValueError| if the specified range already contains merged cells anywhere within
    /// its extents or if `other_cell` is not in the same table as `self`.
    #[pyo3(signature = (*args, **kwargs))]
    fn merge<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [other_cell] = kit::bind!("pptx.table._Cell.merge", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let tc = slf.getattr("_tc")?;
        let other_tc = other_cell.getattr("_tc")?;
        match (ours(&tc), ours(&other_tc)) {
            (Some(a), Some(b)) => {
                let merged = a.get().write_with(py, b.get(), core::merge)?;
                if merged.is_none() {
                    a.get().read(py, |doc, n| core::tc_tbl(doc, n).map(drop))?;
                    b.get().read(py, |doc, n| core::tc_tbl(doc, n).map(drop))?;
                    return Err(PyValueError::new_err("other_cell from different table"));
                }
            }
            _ => {
                tc.getattr("tbl")?;
                other_tc.getattr("tbl")?;
                return Err(PyNotImplementedError::new_err(
                    "a cell of a foreign element cannot be merged",
                ));
            }
        }
        Ok(py.None().into_bound(py))
    }

    /// int count of rows spanned by this cell.
    ///
    /// The value of this property may be misleading (often 1) on cells where `.is_merge_origin`
    /// is not |True|, since only a merge-origin cell contains complete span information. This
    /// property is only intended for use on cells known to be a merge origin by testing
    /// `.is_merge_origin`.
    #[getter]
    fn span_height<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "rowSpan")
    }

    /// int count of columns spanned by this cell.
    ///
    /// The value of this property may be misleading (often 1) on cells where `.is_merge_origin`
    /// is not |True|, since only a merge-origin cell contains complete span information. This
    /// property is only intended for use on cells known to be a merge origin by testing
    /// `.is_merge_origin`.
    #[getter]
    fn span_width<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "gridSpan")
    }

    /// Remove merge from this (merge-origin) cell.
    ///
    /// The merged cell represented by this object will be "unmerged", yielding a separate
    /// unmerged cell for each grid cell previously spanned by this merge.
    ///
    /// Raises |ValueError| when this cell is not a merge-origin cell. Test with
    /// `.is_merge_origin` before calling.
    #[pyo3(signature = (*args, **kwargs))]
    fn split<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!("pptx.table._Cell.split", args, kwargs)?;
        let py = slf.py();
        if !slf.getattr("is_merge_origin")?.is_truthy()? {
            return Err(PyValueError::new_err(
                "not a merge-origin cell; only a merge-origin cell can be split",
            ));
        }
        let tc = slf.getattr("_tc")?;
        match ours(&tc) {
            Some(el) => el.get().write(py, core::split)?,
            None => {
                tc.getattr("tbl")?;
                return Err(PyNotImplementedError::new_err(
                    "a cell of a foreign element cannot be split",
                ));
            }
        }
        Ok(py.None().into_bound(py))
    }

    /// Textual content of cell as a single string.
    #[getter]
    fn text<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("text_frame")?.getattr("text")
    }

    #[setter(text)]
    fn set_text(slf: &Bound<'_, Self>, text: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.getattr("text_frame")?.setattr("text", text)
    }

    /// |TextFrame| containing the text that appears in the cell.
    #[getter]
    fn text_frame<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let tx_body = ecall(&slf.getattr("_tc")?, "get_or_add_txBody")?;
        module_class(py, "rusty_pptx.text.text", "TextFrame")?.call1((tx_body, slf))
    }

    /// Vertical alignment of this cell.
    ///
    /// This value is a member of the :ref:`MsoVerticalAnchor` enumeration or |None|. A value of
    /// |None| indicates the cell has no explicitly applied vertical anchor setting and its
    /// effective value is inherited from its style-hierarchy ancestors.
    ///
    /// Assigning |None| to this property causes any explicitly applied vertical anchor setting to
    /// be cleared and inheritance of its effective value to be restored.
    #[getter]
    fn vertical_anchor<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tc")?, "anchor")
    }

    #[setter(vertical_anchor)]
    fn set_vertical_anchor(
        slf: &Bound<'_, Self>,
        mso_anchor_idx: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        eset(&slf.getattr("_tc")?, "anchor", mso_anchor_idx)
    }

    /// Raise ValueError if `margin_value` is not a positive integer value or |None|.
    #[staticmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _validate_margin_value(
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [margin_value] = kit::bind!("pptx.table._Cell._validate_margin_value", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        if !margin_value.is_instance_of::<PyInt>() && !margin_value.is_none() {
            let message = percent_format(
                margin_value.py(),
                "margin value must be integer or None, got '%s'",
                &margin_value,
            )?;
            return Err(PyTypeError::new_err((message.unbind(),)));
        }
        Ok(())
    }
}

/// `_Cell.fill`: |FillFormat| instance for this cell.
///
/// Provides access to fill properties such as foreground color.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "fill")]
fn cell_fill<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let tc_pr = ecall(&slf.getattr("_tc")?, "get_or_add_tcPr")?;
    module_class(slf.py(), "rusty_pptx.dml.fill", "FillFormat")?
        .call_method1("from_fill_parent", (tc_pr,))
}

// ------------------------------------------------------------------------------------ _Column

/// Table column
#[kit::pyclass(
    name = "_Column",
    module = "rusty_pptx.table",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Column;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.table._Column", gc)]
impl Column {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(Subshape::blank()).add_subclass(Column)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [grid_col, parent] = kit::bind!("pptx.table._Column.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_parent", &parent)?;
        slf.setattr("_parent", parent)?;
        slf.setattr("_gridCol", grid_col)
    }

    /// Width of column in EMU.
    #[getter]
    fn width<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_gridCol")?, "w")
    }

    #[setter(width)]
    fn set_width(slf: &Bound<'_, Self>, width: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&slf.getattr("_gridCol")?, "w", width)?;
        slf.getattr("_parent")?
            .call_method0("notify_width_changed")
            .map(drop)
    }
}

// --------------------------------------------------------------------------------------- _Row

/// Table row
#[kit::pyclass(
    name = "_Row",
    module = "rusty_pptx.table",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Row;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.table._Row", gc)]
impl Row {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(Subshape::blank()).add_subclass(Row)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [tr, parent] = kit::bind!("pptx.table._Row.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_parent", &parent)?;
        slf.setattr("_parent", parent)?;
        slf.setattr("_tr", tr)
    }

    /// Read-only reference to collection of cells in row.
    ///
    /// An individual cell is referenced using list notation, e.g. `cell = row.cells[0]`.
    #[getter]
    fn cells<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        module_class(slf.py(), "rusty_pptx.table", "_CellCollection")?
            .call1((slf.getattr("_tr")?, slf))
    }

    /// Height of row in EMU.
    #[getter]
    fn height<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_tr")?, "h")
    }

    #[setter(height)]
    fn set_height(slf: &Bound<'_, Self>, height: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&slf.getattr("_tr")?, "h", height)?;
        slf.getattr("_parent")?
            .call_method0("notify_height_changed")
            .map(drop)
    }
}

// -------------------------------------------------------------------------------- collections

#[kit::pyclass(
    name = "_CellCollection",
    module = "rusty_pptx.table",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct CellCollection;

#[kit::pyclass(
    name = "_ColumnCollection",
    module = "rusty_pptx.table",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ColumnCollection;

#[kit::pyclass(
    name = "_RowCollection",
    module = "rusty_pptx.table",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct RowCollection;

fn init_pair(
    slf: &Bound<'_, PyAny>,
    holder: &str,
    element: Bound<'_, PyAny>,
    parent: Bound<'_, PyAny>,
) -> PyResult<()> {
    slf.setattr("_parent", &parent)?;
    slf.setattr("_parent", parent)?;
    slf.setattr(holder, element)
}

fn collection_chain<T: pyo3::PyClass<BaseType = Subshape>>(value: T) -> PyClassInitializer<T> {
    PyClassInitializer::from(Subshape::blank()).add_subclass(value)
}

fn tc_lst<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    eget(&slf.getattr("_tr")?, "tc_lst")
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.table._CellCollection", gc)]
impl CellCollection {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        collection_chain(CellCollection)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        {
            let [tr, parent] = kit::bind!("pptx.table._CellCollection.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
            init_pair(slf.as_any(), "_tr", tr, parent)
        }
    }

    /// Provides indexed access, (e.g. 'cells[0]').
    #[pyo3(signature = (*args, **kwargs))]
    fn __getitem__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [idx] = kit::bind!("pptx.table._CellCollection.__getitem__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        check_index(
            &idx,
            || tc_lst(slf.as_any())?.len(),
            "cell index [%d] out of range",
        )?;
        let cell = module_class(slf.py(), "rusty_pptx.table", "_Cell")?;
        let tc = tc_lst(slf.as_any())?.get_item(&idx)?;
        cell.call1((tc, slf))
    }

    /// Provides iterability.
    fn __iter__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let source = tc_lst(slf.as_any())?.try_iter()?.into_any().unbind();
        let iter = kit::new(
            py,
            TableIter::mapped(source, slf.clone().into_any().unbind(), ROW_CELLS),
        )?;
        wrap_table_generator(py, iter.into_any(), ROW_CELLS)
    }

    /// Supports len() function (e.g. 'len(cells) == 1').
    #[replaces(1)]
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        tc_lst(slf.as_any())?.len()
    }
}

fn grid_col_lst<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    eget(&eget(&slf.getattr("_tbl")?, "tblGrid")?, "gridCol_lst")
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.table._ColumnCollection", gc)]
impl ColumnCollection {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        collection_chain(ColumnCollection)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        {
            let [tbl, parent] = kit::bind!("pptx.table._ColumnCollection.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
            init_pair(slf.as_any(), "_tbl", tbl, parent)
        }
    }

    /// Provides indexed access, (e.g. 'columns[0]').
    #[pyo3(signature = (*args, **kwargs))]
    fn __getitem__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [idx] = kit::bind!("pptx.table._ColumnCollection.__getitem__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        check_index(
            &idx,
            || grid_col_lst(slf.as_any())?.len(),
            "column index [%d] out of range",
        )?;
        let column = module_class(slf.py(), "rusty_pptx.table", "_Column")?;
        let grid_col = grid_col_lst(slf.as_any())?.get_item(&idx)?;
        column.call1((grid_col, slf))
    }

    /// Supports len() function (e.g. 'len(columns) == 1').
    #[replaces(1)]
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        grid_col_lst(slf.as_any())?.len()
    }

    /// Called by a column when its width changes. Pass along to parent.
    #[pyo3(signature = (*args, **kwargs))]
    fn notify_width_changed<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!(
            "pptx.table._ColumnCollection.notify_width_changed",
            args,
            kwargs
        )?;
        slf.getattr("_parent")?.call_method0("notify_width_changed")
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.table._RowCollection", gc)]
impl RowCollection {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        collection_chain(RowCollection)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        {
            let [tbl, parent] = kit::bind!("pptx.table._RowCollection.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
            init_pair(slf.as_any(), "_tbl", tbl, parent)
        }
    }

    /// Provides indexed access, (e.g. 'rows[0]').
    #[pyo3(signature = (*args, **kwargs))]
    fn __getitem__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [idx] = kit::bind!("pptx.table._RowCollection.__getitem__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        check_index(&idx, || slf.as_any().len(), "row index [%d] out of range")?;
        let row = module_class(slf.py(), "rusty_pptx.table", "_Row")?;
        let tr = eget(&slf.getattr("_tbl")?, "tr_lst")?.get_item(&idx)?;
        row.call1((tr, slf))
    }

    /// Supports len() function (e.g. 'len(rows) == 1').
    #[replaces(1)]
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        eget(&slf.getattr("_tbl")?, "tr_lst")?.len()
    }

    /// Called by a row when its height changes. Pass along to parent.
    #[pyo3(signature = (*args, **kwargs))]
    fn notify_height_changed<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!(
            "pptx.table._RowCollection.notify_height_changed",
            args,
            kwargs
        )?;
        slf.getattr("_parent")?
            .call_method0("notify_height_changed")
    }
}

// -------------------------------------------------------------------------------- graphic frame

/// `GraphicFrame.has_chart` and `has_table`: whether `graphicData_uri` is `uri`.
pub(crate) fn frame_has<'py>(slf: &Bound<'py, PyAny>, uri: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    eget(&slf.getattr("_graphicFrame")?, "graphicData_uri")?
        .rich_compare(PyString::new(py, uri), pyo3::basic::CompareOp::Eq)
}

/// `GraphicFrame.shape_type`.
pub(crate) fn frame_shape_type<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    use pyo3::basic::CompareOp::Eq;
    let py = slf.py();
    let uri = eget(&slf.getattr("_graphicFrame")?, "graphicData_uri")?;
    let member = if uri
        .rich_compare(PyString::new(py, core::GRAPHIC_DATA_URI_CHART), Eq)?
        .is_truthy()?
    {
        "CHART"
    } else if uri
        .rich_compare(PyString::new(py, core::GRAPHIC_DATA_URI_TABLE), Eq)?
        .is_truthy()?
    {
        "TABLE"
    } else if uri
        .rich_compare(PyString::new(py, core::GRAPHIC_DATA_URI_OLEOBJ), Eq)?
        .is_truthy()?
    {
        if eget(&slf.getattr("_graphicFrame")?, "is_embedded_ole_obj")?.is_truthy()? {
            "EMBEDDED_OLE_OBJECT"
        } else {
            "LINKED_OLE_OBJECT"
        }
    } else {
        return Ok(py.None().into_bound(py));
    };
    module_class(py, "rusty_pptx.shapes.graphfrm", "MSO_SHAPE_TYPE")?.getattr(member)
}

/// `GraphicFrame.table`.
pub(crate) fn frame_table<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    if !slf.getattr("has_table")?.is_truthy()? {
        return Err(PyValueError::new_err("shape does not contain a table"));
    }
    let tbl = eget(
        &eget(
            &eget(&slf.getattr("_graphicFrame")?, "graphic")?,
            "graphicData",
        )?,
        "tbl",
    )?;
    module_class(slf.py(), "rusty_pptx.table", "Table")?.call1((tbl, slf))
}

/// `GraphicFrame.chart`: the guard upstream puts before the chart part is looked up.
pub(crate) fn frame_chart<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    if !slf.getattr("has_chart")?.is_truthy()? {
        return Err(PyValueError::new_err("shape does not contain a chart"));
    }
    slf.getattr("chart_part")?.getattr("chart")
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    macro_rules! classes {
        ($($c:ident),* $(,)?) => {$(
            kit::register::<$c>(m)?;
            plain_name(&py.get_type::<$c>())?;
        )*};
    }
    classes!(
        Table,
        Cell,
        Column,
        Row,
        CellCollection,
        ColumnCollection,
        RowCollection,
        TableIter,
        GuardedTableSource,
    );
    py.get_type::<Cell>().setattr("__hash__", py.None())?;
    kit::register_function_as(m, "_table_columns", table_columns_kit)?;
    kit::register_function_as(m, "_table_rows", table_rows_kit)?;
    kit::register_function_as(m, "_cell_fill", cell_fill_kit)?;
    Ok(())
}
