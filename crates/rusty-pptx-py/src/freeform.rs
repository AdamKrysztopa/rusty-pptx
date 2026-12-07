//! `pptx.shapes.freeform`: `FreeformBuilder` and its drawing operations. They are plain Python
//! classes over `Sequence` and `object` as upstream's are, built by `kit::mixin` from the ledger
//! rows: their methods are Python functions that forward to the native bodies below, so `self` is a
//! keyword and the argument errors are CPython's. Every number goes through the Python operation
//! upstream applies (`round`, `int`, `+`, `*`, `min`, `max`), so a float, a `Fraction` or an
//! integer of any size scales as it does there.

use crate::kit;
use pyo3::exceptions::PyNotImplementedError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyTuple};

use crate::values::{LengthCls, length_class};

fn builtin<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("builtins")?.getattr(name)
}

/// `Emu(value)`.
fn emu<'py>(py: Python<'py>, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    length_class(py, LengthCls::Emu)?.call1((value,))
}

/// `int(round(value))`.
fn round_int<'py>(py: Python<'py>, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let rounded = builtin(py, "round")?.call1((value,))?;
    builtin(py, "int")?.call1((rounded,))
}

fn module<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    py.import("rusty_pptx.shapes.freeform").map(Bound::into_any)
}

/// `super(Class, slf).__init__()` for the class of `type(slf).__mro__` with this qualified name:
/// upstream's initializers open with it, so a mixin's initializer runs next in a subclass.
fn init_next(slf: &Bound<'_, PyAny>, qualname: &str) -> PyResult<()> {
    let py = slf.py();
    let mro = slf.get_type().getattr("__mro__")?;
    for class in mro.try_iter()? {
        let class = class?;
        if class
            .getattr("__module__")?
            .eq("rusty_pptx.shapes.freeform")?
            && class.getattr("__qualname__")?.eq(qualname)?
        {
            builtin(py, "super")?
                .call1((class, slf))?
                .call_method0("__init__")?;
            return Ok(());
        }
    }
    Err(pyo3::exceptions::PyTypeError::new_err(format!(
        "super(type, obj): obj must be an instance or subtype of type {qualname}"
    )))
}

/// `self._drawing_operations.append`, looked up before the operation it will receive is made.
fn appender<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_drawing_operations")?.getattr("append")
}

// ------------------------------------------------------------------------------ FreeformBuilder

/// `FreeformBuilder`'s members, in upstream's order. The class itself is a `class` statement in
/// `python/` (see `register`): its `Sequence[DrawingOperation]` base cannot be written as a `py_bases`
/// entry, so this mixin only supplies the members.
pub struct FreeformBuilderMembers;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.freeform.FreeformBuilder",
    export = "_FreeformBuilderMembers"
)]
impl FreeformBuilderMembers {
    fn __init__(
        slf: &Bound<'_, PyAny>,
        shapes: &Bound<'_, PyAny>,
        start_x: &Bound<'_, PyAny>,
        start_y: &Bound<'_, PyAny>,
        x_scale: &Bound<'_, PyAny>,
        y_scale: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        init_next(slf, "FreeformBuilder")?;
        slf.setattr("_shapes", shapes)?;
        slf.setattr("_start_x", start_x)?;
        slf.setattr("_start_y", start_y)?;
        slf.setattr("_x_scale", x_scale)?;
        slf.setattr("_y_scale", y_scale)
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        idx: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_drawing_operations")?
            .call_method1("__getitem__", (idx,))
    }

    fn __iter__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_drawing_operations")?.call_method0("__iter__")
    }

    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let held = slf.getattr("_drawing_operations")?;
        crate::kit::recursion::call_kept(&held, pyo3::intern!(slf.py(), "__len__"))
    }

    /// Return a new |FreeformBuilder| object.
    ///
    /// The initial pen location is specified (in local coordinates) by (`start_x`, `start_y`).
    #[classmethod]
    fn new<'py>(
        cls: &Bound<'py, PyAny>,
        shapes: &Bound<'py, PyAny>,
        start_x: &Bound<'py, PyAny>,
        start_y: &Bound<'py, PyAny>,
        x_scale: &Bound<'py, PyAny>,
        y_scale: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let start_x = emu(py, &round_int(py, start_x)?)?;
        let start_y = emu(py, &round_int(py, start_y)?)?;
        cls.call1((shapes, start_x, start_y, x_scale, y_scale))
    }

    /// Add a straight line segment to each point in `vertices`.
    ///
    /// `vertices` must be an iterable of (x, y) pairs (2-tuples). Each x and y value is rounded to
    /// the nearest integer before use. The optional `close` parameter determines whether the
    /// resulting contour is `closed` or left `open`.
    ///
    /// Returns this |FreeformBuilder| object so it can be used in chained calls.
    fn add_line_segments<'py>(
        slf: &Bound<'py, PyAny>,
        vertices: &Bound<'py, PyAny>,
        close: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        for vertex in crate::kit::iter::interruptible(vertices)? {
            let (x, y) = kit::args::unpack2(&vertex?)?;
            let add = slf.getattr("_add_line_segment")?;
            add.call1((x, y))?;
        }
        if close.is_truthy()? {
            slf.call_method0("_add_close")?;
        }
        Ok(slf.clone())
    }

    /// Return new freeform shape positioned relative to specified offset.
    ///
    /// `origin_x` and `origin_y` locate the origin of the local coordinate system in slide
    /// coordinates (EMU), perhaps most conveniently by use of a |Length| object.
    ///
    /// Note that this method may be called more than once to add multiple shapes of the same
    /// geometry in different locations on the slide.
    fn convert_to_shape<'py>(
        slf: &Bound<'py, PyAny>,
        origin_x: &Bound<'py, PyAny>,
        origin_y: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let sp = slf.call_method1("_add_freeform_sp", (origin_x, origin_y))?;
        let path = slf.call_method1("_start_path", (&sp,))?;
        for operation in crate::kit::iter::interruptible(slf)? {
            operation?.call_method1("apply_operation_to", (&path,))?;
        }
        slf.getattr("_shapes")?
            .call_method1("_shape_factory", (sp,))
    }

    /// Move pen to (x, y) (local coordinates) without drawing line.
    ///
    /// Returns this |FreeformBuilder| object so it can be used in chained calls.
    fn move_to<'py>(
        slf: &Bound<'py, PyAny>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let append = appender(slf)?;
        let operation = module(slf.py())?
            .getattr("_MoveTo")?
            .call_method1("new", (slf, x, y))?;
        append.call1((operation,))?;
        Ok(slf.clone())
    }

    /// Return x distance of shape origin from local coordinate origin.
    ///
    /// The returned integer represents the leftmost extent of the freeform shape, in local
    /// coordinates. Note that the bounding box of the shape need not start at the local origin.
    #[getter]
    fn shape_offset_x<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        emu(slf.py(), &extent(slf, "_start_x", "x", true)?)
    }

    /// Return y distance of shape origin from local coordinate origin.
    ///
    /// The returned integer represents the topmost extent of the freeform shape, in local
    /// coordinates. Note that the bounding box of the shape need not start at the local origin.
    #[getter]
    fn shape_offset_y<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        emu(slf.py(), &extent(slf, "_start_y", "y", true)?)
    }

    /// Add a close |_Close| operation to the drawing sequence.
    fn _add_close(slf: &Bound<'_, PyAny>) -> PyResult<()> {
        let append = appender(slf)?;
        let operation = module(slf.py())?.getattr("_Close")?.call_method0("new")?;
        append.call1((operation,)).map(drop)
    }

    /// Add a freeform `p:sp` element having no drawing elements.
    ///
    /// `origin_x` and `origin_y` are specified in slide coordinates, and represent the location of
    /// the local coordinates origin on the slide.
    fn _add_freeform_sp<'py>(
        slf: &Bound<'py, PyAny>,
        origin_x: &Bound<'py, PyAny>,
        origin_y: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let sp_tree = slf.getattr("_shapes")?.getattr("_spTree")?;
        let add = sp_tree.getattr("add_freeform_sp")?;
        let x = origin_x.add(slf.getattr("_left")?)?;
        let y = origin_y.add(slf.getattr("_top")?)?;
        let width = slf.getattr("_width")?;
        let height = slf.getattr("_height")?;
        add.call1((x, y, width, height))
    }

    /// Add a |_LineSegment| operation to the drawing sequence.
    fn _add_line_segment(
        slf: &Bound<'_, PyAny>,
        x: &Bound<'_, PyAny>,
        y: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let append = appender(slf)?;
        let operation = module(slf.py())?
            .getattr("_LineSegment")?
            .call_method1("new", (slf, x, y))?;
        append.call1((operation,)).map(drop)
    }

    /// Return width of this shape's path in local units.
    #[getter]
    fn _dx<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        span(slf, "_start_x", "x")
    }

    /// Return integer height of this shape's path in local units.
    #[getter]
    fn _dy<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        span(slf, "_start_y", "y")
    }

    /// Return vertical size of this shape's path in slide coordinates.
    ///
    /// This value is based on the actual extents of the shape and does not include any positioning
    /// offset.
    #[getter]
    fn _height<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        scaled(slf, "_dy", "_y_scale")
    }

    /// Return leftmost extent of this shape's path in slide coordinates.
    ///
    /// Note that this value does not include any positioning offset; it assumes the drawing (local)
    /// coordinate origin is at (0, 0) on the slide.
    #[getter]
    fn _left<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        scaled(slf, "shape_offset_x", "_x_scale")
    }

    /// Translate local coordinates point to shape coordinates.
    ///
    /// Shape coordinates have the same unit as local coordinates, but are offset such that the origin
    /// of the shape coordinate system (0, 0) is located at the top-left corner of the shape bounding
    /// box.
    fn _local_to_shape<'py>(
        slf: &Bound<'py, PyAny>,
        local_x: &Bound<'py, PyAny>,
        local_y: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let x = emu(py, &local_x.sub(slf.getattr("shape_offset_x")?)?)?;
        let y = emu(py, &local_y.sub(slf.getattr("shape_offset_y")?)?)?;
        Ok(PyTuple::new(py, [x, y])?.into_any())
    }

    /// Return a newly created `a:path` element added to `sp`.
    ///
    /// The returned `a:path` element has an `a:moveTo` element representing the shape starting point
    /// as its only child.
    fn _start_path<'py>(
        slf: &Bound<'py, PyAny>,
        sp: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let add_path = sp.getattr("add_path")?;
        let named = PyDict::new(py);
        named.set_item("w", slf.getattr("_dx")?)?;
        named.set_item("h", slf.getattr("_dy")?)?;
        let path = add_path.call((), Some(&named))?;
        let add_move_to = path.getattr("add_moveTo")?;
        let local_to_shape = slf.getattr("_local_to_shape")?;
        let place = local_to_shape.call1((slf.getattr("_start_x")?, slf.getattr("_start_y")?))?;
        kit::source::call_starred(&add_move_to, &place)?;
        Ok(path)
    }

    /// Return topmost extent of this shape's path in slide coordinates.
    ///
    /// Note that this value does not include any positioning offset; it assumes the drawing (local)
    /// coordinate origin is located at slide coordinates (0, 0) (top-left corner of slide).
    #[getter]
    fn _top<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        scaled(slf, "shape_offset_y", "_y_scale")
    }

    /// Return width of this shape's path in slide coordinates.
    ///
    /// This value is based on the actual extents of the shape path and does not include any
    /// positioning offset.
    #[getter]
    fn _width<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        scaled(slf, "_dx", "_x_scale")
    }
}

/// Return the sequence of drawing operation objects for freeform.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.shapes.freeform.FreeformBuilder._drawing_operations")]
#[pyo3(name = "_drawing_operations")]
fn freeform_builder_drawing_operations<'py>(
    slf: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyList>> {
    Ok(PyList::empty(slf.py()))
}

/// The smallest (`low`) or largest local coordinate of the drawing operations that have one,
/// starting from the pen start.
fn extent<'py>(
    slf: &Bound<'py, PyAny>,
    start: &str,
    member: &str,
    low: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let freeform = module(py)?;
    let pick = builtin(py, if low { "min" } else { "max" })?;
    let mut value = slf.getattr(start)?;
    for operation in crate::kit::iter::interruptible(slf)? {
        let operation = operation?;
        if operation.is_instance(&freeform.getattr("_Close")?)? {
            continue;
        }
        value = pick.call1((&value, operation.getattr(member)?))?;
    }
    Ok(value)
}

/// `max - min` of the local coordinates, read together: both ends are updated for each
/// operation, as upstream's single loop does.
fn span<'py>(slf: &Bound<'py, PyAny>, start: &str, member: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let freeform = module(py)?;
    let (min, max) = (builtin(py, "min")?, builtin(py, "max")?);
    let first = slf.getattr(start)?;
    let (mut low, mut high) = (first.clone(), first);
    for operation in crate::kit::iter::interruptible(slf)? {
        let operation = operation?;
        if operation.is_instance(&freeform.getattr("_Close")?)? {
            continue;
        }
        low = min.call1((&low, operation.getattr(member)?))?;
        high = max.call1((&high, operation.getattr(member)?))?;
    }
    emu(py, &high.sub(&low)?)
}

fn scaled<'py>(slf: &Bound<'py, PyAny>, local: &str, scale: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let size = slf.getattr(local)?;
    let factor = slf.getattr(scale)?;
    round_int(py, &size.mul(&factor)?)
}

// ------------------------------------------------------------------------------ drawing operations

pub struct BaseDrawingOperation;

/// Base class for freeform drawing operations.
///
/// A drawing operation has at least one location (x, y) in local coordinates.
#[guard_macros::guarded_methods]
#[kit::mixin("pptx.shapes.freeform._BaseDrawingOperation")]
impl BaseDrawingOperation {
    fn __init__(
        slf: &Bound<'_, PyAny>,
        freeform_builder: &Bound<'_, PyAny>,
        x: &Bound<'_, PyAny>,
        y: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        init_next(slf, "_BaseDrawingOperation")?;
        slf.setattr("_freeform_builder", freeform_builder)?;
        slf.setattr("_x", x)?;
        slf.setattr("_y", y)
    }

    /// Add the XML element(s) implementing this operation to `path`.
    ///
    /// Must be implemented by each subclass.
    fn apply_operation_to(_slf: &Bound<'_, PyAny>, _path: &Bound<'_, PyAny>) -> PyResult<()> {
        Err(PyNotImplementedError::new_err(
            "must be implemented by each subclass",
        ))
    }

    /// Return the horizontal (x) target location of this operation.
    ///
    /// The returned value is an integer in local coordinates.
    #[getter]
    fn x<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_x")
    }

    /// Return the vertical (y) target location of this operation.
    ///
    /// The returned value is an integer in local coordinates.
    #[getter]
    fn y<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_y")
    }
}

pub struct Close;

/// Specifies adding a `<a:close/>` element to the current contour.
#[guard_macros::guarded_methods]
#[kit::mixin("pptx.shapes.freeform._Close")]
impl Close {
    /// Return a new _Close object.
    #[classmethod]
    fn new<'py>(cls: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        cls.call0()
    }

    /// Add `a:close` element to `path`.
    fn apply_operation_to<'py>(
        _slf: &Bound<'py, PyAny>,
        path: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        path.call_method0("add_close")
    }
}

/// `cls(freeform_builder, Emu(int(round(x))), Emu(int(round(y))))`.
fn rounded_operation<'py>(
    cls: &Bound<'py, PyAny>,
    freeform_builder: &Bound<'py, PyAny>,
    x: &Bound<'py, PyAny>,
    y: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let x = emu(py, &round_int(py, x)?)?;
    let y = emu(py, &round_int(py, y)?)?;
    cls.call1((freeform_builder, x, y))
}

/// `path.add_lnTo` or `path.add_moveTo` at this operation's point relative to the shape's origin.
fn apply_point<'py>(
    slf: &Bound<'py, PyAny>,
    path: &Bound<'py, PyAny>,
    adder: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let add = path.getattr(adder)?;
    let builder = slf.getattr("_freeform_builder")?;
    let x = emu(
        py,
        &slf.getattr("_x")?.sub(builder.getattr("shape_offset_x")?)?,
    )?;
    let builder = slf.getattr("_freeform_builder")?;
    let y = emu(
        py,
        &slf.getattr("_y")?.sub(builder.getattr("shape_offset_y")?)?,
    )?;
    add.call1((x, y))
}

pub struct LineSegment;

/// Specifies a straight line segment ending at the specified point.
#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.freeform._LineSegment",
    bases = [BaseDrawingOperation]
)]
impl LineSegment {
    /// Return a new _LineSegment object ending at point *(x, y)*.
    ///
    /// Both `x` and `y` are rounded to the nearest integer before use.
    #[classmethod]
    fn new<'py>(
        cls: &Bound<'py, PyAny>,
        freeform_builder: &Bound<'py, PyAny>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        rounded_operation(cls, freeform_builder, x, y)
    }

    /// Add `a:lnTo` element to `path` for this line segment.
    ///
    /// Returns the `a:lnTo` element newly added to the path.
    fn apply_operation_to<'py>(
        slf: &Bound<'py, PyAny>,
        path: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        apply_point(slf, path, "add_lnTo")
    }
}

pub struct MoveTo;

/// Specifies a new pen position.
#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.freeform._MoveTo",
    bases = [BaseDrawingOperation]
)]
impl MoveTo {
    /// Return a new _MoveTo object for move to point `(x, y)`.
    ///
    /// Both `x` and `y` are rounded to the nearest integer before use.
    #[classmethod]
    fn new<'py>(
        cls: &Bound<'py, PyAny>,
        freeform_builder: &Bound<'py, PyAny>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        rounded_operation(cls, freeform_builder, x, y)
    }

    /// Add `a:moveTo` element to `path` for this line segment.
    fn apply_operation_to<'py>(
        slf: &Bound<'py, PyAny>,
        path: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        apply_point(slf, path, "add_moveTo")
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<FreeformBuilderMembers>(m)?;
    kit::register_mixin::<BaseDrawingOperation>(m)?;
    kit::register_mixin::<Close>(m)?;
    kit::register_mixin::<LineSegment>(m)?;
    kit::register_mixin::<MoveTo>(m)?;
    kit::register_function_as(
        m,
        "_freeform_builder_drawing_operations",
        freeform_builder_drawing_operations_kit,
    )
}
