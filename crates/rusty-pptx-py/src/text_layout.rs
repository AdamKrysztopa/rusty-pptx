//! `pptx.text.layout`: `TextFitter` and its helpers. On plain input and unreplaced helpers the
//! search is core's; anything else runs python-pptx's own steps, each helper a member that calls
//! the others as upstream does. `_Fonts.fonts` keeps every font for the life of the process, as
//! upstream, and `ImageFont.truetype` is here for the object given as the font file.

use std::cell::RefCell;
use std::ffi::OsString;
use std::path::{Path, PathBuf};

use parking_lot::Mutex;
use pyo3::basic::CompareOp;
use pyo3::exceptions::{
    PyAttributeError, PyIndexError, PyOSError, PyUnicodeDecodeError, PyValueError,
};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBytes, PyInt, PyList, PySlice, PyString, PyTuple, PyType};
use rusty_pptx_core::fonts::{self, Depth, FitError, Font, FontError, Measure, SizedFont, Words};

use crate::kit::iter::{Body, IterCore};
use crate::kit::recursion::{Hops, per_interpreter};
use crate::kit::{self, GcRefs};
use crate::slide::with_context;

const MODULE: &str = "rusty_pptx.text.layout";

/// A name of the module, looked up where upstream's code looks it up.
fn global<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(MODULE)?.getattr(name)
}

/// The helpers as they were made: each module global, and each member of the helper classes.
type Originals = Vec<(&'static str, Option<String>, Py<PyAny>)>;
static ORIGINALS: PyOnceLock<Originals> = PyOnceLock::new();

const TREE: &[&str] = &["_BinarySearchTree"];
const LINES: &[&str] = &["_LineSource", "_Line"];
const ALL: &[&str] = &[
    "TextFitter",
    "_BinarySearchTree",
    "_LineSource",
    "_Line",
    "_Fonts",
    "_rendered_size",
];

/// Whether none of the helpers `names`, nor a member of one, was replaced.
fn unreplaced(py: Python<'_>, names: &[&str]) -> PyResult<bool> {
    let module = py.import(MODULE)?;
    let Some(originals) = ORIGINALS.get(py) else {
        return Ok(false);
    };
    for (name, member, original) in originals {
        if !names.contains(name) {
            continue;
        }
        let mut found = module.getattr(*name)?;
        if let Some(member) = member {
            let own = found.getattr("__dict__")?;
            if !own.contains(member)? {
                return Ok(false);
            }
            found = own.get_item(member)?;
        }
        if !found.is(original) {
            return Ok(false);
        }
    }
    Ok(true)
}

fn remember(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let mut originals = Originals::new();
    for &name in ALL {
        let value = m.getattr(name)?;
        if value.is_instance_of::<PyType>() {
            for item in value
                .getattr("__dict__")?
                .call_method0("items")?
                .try_iter()?
            {
                let (member, found) = item?.extract::<(String, Py<PyAny>)>()?;
                if !matches!(member.as_str(), "__doc__" | "__module__") {
                    originals.push((name, Some(member), found));
                }
            }
        }
        originals.push((name, None, value.unbind()));
    }
    // The module is registered once in a process.
    let _ = ORIGINALS.set(m.py(), originals);
    Ok(())
}

pub struct TextFitter;

/// Value object that knows how to fit text into given rectangular extents.
#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.text.layout.TextFitter",
    py_bases = ["builtins.tuple"],
    export = "TextFitter"
)]
impl TextFitter {
    #[staticmethod]
    fn __new__<'py>(
        cls: &Bound<'py, PyAny>,
        line_source: &Bound<'py, PyAny>,
        extents: &Bound<'py, PyAny>,
        font_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let (width, height) = kit::args::unpack2(extents)?;
        let items = PyTuple::new(py, [line_source, &width, &height, font_file])?;
        py.get_type::<PyTuple>()
            .getattr("__new__")?
            .call1((cls, items))
    }

    /// Return whole-number best fit point size less than or equal to `max_size`.
    ///
    /// The return value is the largest whole-number point size less than or equal to
    /// `max_size` that allows `text` to fit completely within `extents` when rendered
    /// using font defined in `font_file`.
    ///
    #[classmethod]
    fn best_fit_font_size<'py>(
        cls: &Bound<'py, PyAny>,
        text: &Bound<'py, PyAny>,
        extents: &Bound<'py, PyAny>,
        max_size: &Bound<'py, PyAny>,
        font_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let line_source = global(py, "_LineSource")?.call1((text,))?;
        let fitter = cls.call1((line_source, extents, font_file))?;
        fitter.call_method1("_best_fit_font_size", (max_size,))
    }

    /// Return the largest whole-number point size less than or equal to *max_size* that this
    /// fitter can fit.
    fn _best_fit_font_size<'py>(
        slf: &Bound<'py, PyAny>,
        max_size: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        if plain(slf)? {
            return Ok(search(slf, max_size)?.into_pyobject(py)?);
        }
        let predicate = slf.getattr("_fits_inside_predicate")?;
        if !unreplaced(py, TREE)? {
            let (_, sizes) = sizes_to(max_size)?;
            return global(py, "_BinarySearchTree")?
                .call_method1("from_ordered_sequence", (sizes,))?
                .call_method1("find_max", (predicate,));
        }
        // The same probes in the same order, without upstream's list of every size.
        let (largest, sizes) = sizes_to(max_size)?;
        if largest.le(0)? {
            return Err(no_sizes());
        }
        let sizes = sizes.len()? as u64;
        // Each probe is `level` frames of `find_max` below this one.
        let best = fonts::find_max(sizes, |size, level| {
            below(py, level, || predicate.call1((size,))?.is_truthy())
        })?;
        Ok(best.into_pyobject(py)?)
    }

    /// Return a (line, remainder) pair where *line* is the longest line in *line_source* that
    /// will fit in this fitter's width and *remainder* is a |_LineSource| object containing the
    /// text following the break point.
    fn _break_line<'py>(
        slf: &Bound<'py, PyAny>,
        line_source: &Bound<'py, PyAny>,
        point_size: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let lazy = unreplaced(py, TREE)?
            && unreplaced(py, LINES)?
            && line_source.get_type().is(&global(py, "_LineSource")?);
        let mut lines = line_source.clone();
        if lazy {
            // Upstream calls `split` two frames down: `from_ordered_sequence` and `__iter__`.
            let words = below(py, 2, || {
                line_source.getattr("_text")?.call_method0("split")
            })?;
            match plain_words(&words)? {
                Some(words) => return longest_line(slf, words, point_size),
                // `split` ran once, as upstream runs it; its lines are made from the answer.
                None => lines = lines_of(&words)?.into_any(),
            }
        }
        let tree =
            global(py, "_BinarySearchTree")?.call_method1("from_ordered_sequence", (lines,))?;
        let predicate = slf.call_method1("_fits_in_width_predicate", (point_size,))?;
        tree.call_method1("find_max", (predicate,))
    }

    /// Return a function taking a text string value and returns |True| if that text fits in
    /// this fitter when rendered at *point_size*. Used as predicate for _break_line()
    fn _fits_in_width_predicate(
        slf: &Bound<'_, PyAny>,
        point_size: &Bound<'_, PyAny>,
    ) -> PyResult<Py<FitPredicate>> {
        predicate(slf, Some(point_size))
    }

    /// Return  function taking an integer point size argument.
    ///
    /// The function returns |True| if the text in this fitter can be wrapped to fit entirely
    /// within its extents when rendered at that point size.
    #[getter]
    fn _fits_inside_predicate(slf: &Bound<'_, PyAny>) -> PyResult<Py<FitPredicate>> {
        predicate(slf, None)
    }

    #[getter]
    fn _font_file<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.get_item(3)
    }

    #[getter]
    fn _height<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.get_item(2)
    }

    #[getter]
    fn _line_source<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.get_item(0)
    }

    #[getter]
    fn _width<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.get_item(1)
    }

    /// Return a sequence of str values representing the text in *line_source* wrapped within
    /// this fitter when rendered at *point_size*.
    fn _wrap_lines<'py>(
        slf: &Bound<'py, PyAny>,
        line_source: &Bound<'py, PyAny>,
        point_size: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyList>> {
        let py = slf.py();
        py.check_signals()?;
        let broken = slf.call_method1("_break_line", (line_source, point_size))?;
        let (text, remainder) = kit::args::unpack2(&broken)?;
        let lines = PyList::new(py, [text])?;
        if remainder.is_truthy()? {
            let rest = slf.call_method1("_wrap_lines", (remainder, point_size))?;
            lines.call_method1("extend", (rest,))?;
        }
        Ok(lines)
    }
}

/// `int(max_size)` and `range(1, int(max_size) + 1)`.
fn sizes_to<'py>(max_size: &Bound<'py, PyAny>) -> PyResult<(Bound<'py, PyAny>, Bound<'py, PyAny>)> {
    let builtins = max_size.py().import("builtins")?;
    let largest = builtins.getattr("int")?.call1((max_size,))?;
    let sizes = builtins.getattr("range")?.call1((1, largest.add(1)?))?;
    Ok((largest, sizes))
}

/// `call`, made `frames` Python frames deeper, where upstream makes it.
fn below<T>(py: Python<'_>, frames: usize, call: impl FnOnce() -> PyResult<T>) -> PyResult<T> {
    let mut held = Hops::begin();
    for _ in 0..frames {
        held.hop(py)?;
    }
    call()
}

/// Pillow's `truetype`, `freetype` and `FreeTypeFont.__init__`, under which it calls the
/// program's `__fspath__` and `read`.
const PILLOW_FRAMES: usize = 3;

/// `words` when `split()` answered a list of exact strings, whose lines can be made one at a time.
fn plain_words<'py>(words: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyList>>> {
    let Ok(list) = words.cast_exact::<PyList>() else {
        return Ok(None);
    };
    let plain = list
        .iter()
        .all(|word| word.is_exact_instance_of::<PyString>());
    Ok(plain.then(|| list.clone()))
}

/// `_Line(" ".join(words[:count]), _LineSource(" ".join(words[count:])))`.
fn line_of<'py>(words: &Bound<'py, PyAny>, count: isize) -> PyResult<Bound<'py, PyAny>> {
    let py = words.py();
    let space = PyString::new(py, " ");
    let slice = |first: isize, last: isize| words.get_item(PySlice::new(py, first, last, 1));
    let text = space.call_method1("join", (slice(0, count)?,))?;
    let rest = space.call_method1("join", (slice(count, isize::MAX)?,))?;
    let remainder = global(py, "_LineSource")?.call1((rest,))?;
    global(py, "_Line")?.call1((text, remainder))
}

/// Every line `_LineSource.__iter__` makes of `words`.
fn lines_of<'py>(words: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyList>> {
    let py = words.py();
    let lines = PyList::empty(py);
    for count in 1..=words.len()? {
        py.check_signals()?;
        lines.append(line_of(words, count as isize)?)?;
    }
    Ok(lines)
}

/// `_break_line` over `words`, making only the lines the search probes.
fn longest_line<'py>(
    fitter: &Bound<'py, PyAny>,
    words: Bound<'py, PyList>,
    point_size: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = fitter.py();
    let predicate = fitter.call_method1("_fits_in_width_predicate", (point_size,))?;
    if words.is_empty() {
        return Err(no_sizes());
    }
    let mut longest = py.None().into_bound(py);
    fonts::find_max(words.len() as u64, |count, level| {
        let line = line_of(words.as_any(), count as isize)?;
        let fits = below(py, level, || predicate.call1((&line,))?.is_truthy())?;
        if fits {
            longest = line;
        }
        Ok::<_, PyErr>(fits)
    })?;
    Ok(longest)
}

/// The nested `predicate` functions of the two searches.
#[kit::pyclass(name = "_FitPredicate", module = "rusty_pptx.text.layout", frozen)]
pub struct FitPredicate {
    fitter: Py<PyAny>,
    /// The size a line is measured at; `None` for the predicate over sizes.
    point_size: Option<Py<PyAny>>,
}

fn predicate(
    fitter: &Bound<'_, PyAny>,
    point_size: Option<&Bound<'_, PyAny>>,
) -> PyResult<Py<FitPredicate>> {
    let made = FitPredicate {
        fitter: fitter.clone().unbind(),
        point_size: point_size.map(|size| size.clone().unbind()),
    };
    Ok(kit::new(fitter.py(), made)?.unbind())
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl FitPredicate {
    fn __call__<'py>(&self, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = value.py();
        let fitter = self.fitter.bind(py);
        let rendered = |text: &Bound<'py, PyAny>, size: &Bound<'py, PyAny>| {
            global(py, "_rendered_size")?.call1((text, size, fitter.getattr("_font_file")?))
        };
        match &self.point_size {
            Some(point_size) => {
                let text = value.getattr("text")?;
                let width = rendered(&text, point_size.bind(py))?.get_item(0)?;
                let limit = fitter.getattr("_width")?;
                compared(py, || width.rich_compare(limit, CompareOp::Le))
            }
            None => {
                let lines =
                    fitter.call_method1("_wrap_lines", (fitter.getattr("_line_source")?, value))?;
                let sample = PyString::new(py, "Ty").into_any();
                let height = rendered(&sample, value)?.get_item(1)?;
                let height = height.mul(lines.len()?)?;
                let limit = fitter.getattr("_height")?;
                compared(py, || height.rich_compare(limit, CompareOp::Le))
            }
        }
    }
}

/// `compare`, which before CPython 3.12 python-pptx makes one level of the shared recursion
/// count further down.
fn compared<T>(py: Python<'_>, compare: impl FnOnce() -> PyResult<T>) -> PyResult<T> {
    below(py, per_interpreter(0, 1, 1), compare)
}

/// Whether the whole search can run in core with nothing to observe: the class itself over
/// unreplaced helpers, a `str`, extents that compare as integers and a path.
fn plain(fitter: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = fitter.py();
    if !fitter.get_type().is(&global(py, "TextFitter")?) || !unreplaced(py, ALL)? {
        return Ok(false);
    }
    let source = fitter.get_item(0)?;
    if !source.get_type().is(&global(py, "_LineSource")?)
        || !source.getattr("_text")?.is_exact_instance_of::<PyString>()
    {
        return Ok(false);
    }
    let int = py.get_type::<PyInt>();
    for side in [fitter.get_item(1)?, fitter.get_item(2)?] {
        if !side.is_instance_of::<PyInt>()
            || !side
                .get_type()
                .getattr("__ge__")?
                .is(&int.getattr("__ge__")?)
        {
            return Ok(false);
        }
    }
    let font_file = fitter.get_item(3)?;
    if font_file.is_exact_instance_of::<PyString>() || font_file.is_exact_instance_of::<PyBytes>() {
        return Ok(true);
    }
    let pathlib = py.import("pathlib")?;
    for name in ["PosixPath", "WindowsPath"] {
        if font_file.get_type().is(&pathlib.getattr(name)?) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `TextFitter._best_fit_font_size(max_size)`.
fn search(fitter: &Bound<'_, PyAny>, max_size: &Bound<'_, PyAny>) -> PyResult<Option<u64>> {
    let py = fitter.py();
    let builtins = py.import("builtins")?;
    let largest = builtins.getattr("int")?.call1((max_size,))?;
    if largest.le(0)? {
        return Err(no_sizes());
    }
    // Upstream lists `range(1, largest + 1)`; its length refuses what a list cannot index.
    let sizes = builtins
        .getattr("range")?
        .call1((1, largest.add(1)?))?
        .len()? as u64;
    let mut fitting = Fitting {
        fitter,
        frames: Hops::begin(),
    };
    match fonts::best_fit(sizes, &mut fitting) {
        Ok(size) => Ok(size),
        Err(FitError::Empty) => Err(no_sizes()),
        // `text, remainder = None`, in the interpreter's words.
        Err(FitError::LineDoesNotFit) => Err(kit::args::unpack2(py.None().bind(py)).unwrap_err()),
        Err(FitError::Measure(error)) => Err(error),
    }
}

fn no_sizes() -> PyErr {
    PyIndexError::new_err("pop from empty list")
}

/// `text.split()` of an exact `str`.
fn words_of(text: &Bound<'_, PyAny>) -> PyResult<Words> {
    Ok(Words::split(&text_of(text.cast::<PyString>()?)?))
}

/// The characters of `text` as the font measures them.
fn text_of(text: &Bound<'_, PyString>) -> PyResult<String> {
    if let Ok(text) = text.to_cow() {
        return Ok(text.into_owned());
    }
    // A lone surrogate, which no font maps, is measured as the unmapped U+10FFFF.
    let py = text.py();
    let encoded = py
        .get_type::<PyString>()
        .getattr("encode")?
        .call1((text, "utf-32-le", "surrogatepass"))?
        .cast_into::<PyBytes>()?;
    Ok(encoded
        .as_bytes()
        .as_chunks::<4>()
        .0
        .iter()
        .map(|&unit| char::from_u32(u32::from_le_bytes(unit)).unwrap_or('\u{10ffff}'))
        .collect())
}

struct Fitting<'a, 'py> {
    fitter: &'a Bound<'py, PyAny>,
    frames: Hops,
}

impl Measure for Fitting<'_, '_> {
    type Error = PyErr;

    fn words(&mut self) -> PyResult<Words> {
        words_of(&self.fitter.get_item(0)?.getattr("_text")?)
    }

    fn rendered_size(&mut self, text: &str, point_size: u64) -> PyResult<(i64, i64)> {
        let py = self.fitter.py();
        let font_file = self.fitter.get_item(3)?;
        let point_size = point_size.into_pyobject(py)?.into_any();
        let font = cached_font(&global(py, "_Fonts")?, &font_file, &point_size)?;
        match font.cast_exact::<FreeTypeFont>() {
            Ok(font) => font.get().rendered_size(py, text),
            // Something else was put into `_Fonts.fonts`.
            Err(_) => global(py, "_rendered_size")?
                .call1((text, point_size, font_file))?
                .extract(),
        }
    }

    fn fits_width(&mut self, line_width: i64) -> PyResult<bool> {
        let width = line_width.into_pyobject(self.fitter.py())?.into_any();
        at_most(&width, &self.fitter.get_item(1)?)
    }

    fn fits_height(&mut self, line_height: i64, lines: usize) -> PyResult<bool> {
        let height = line_height.into_pyobject(self.fitter.py())?.mul(lines)?;
        at_most(&height, &self.fitter.get_item(2)?)
    }

    fn recurse(&mut self, depth: Depth) -> PyResult<()> {
        let py = self.fitter.py();
        let [sizes, lines, measure] = uncounted(py);
        let frames = match depth {
            Depth::Sizes(below) => below + sizes,
            // One step for each line.
            Depth::Lines(below) => {
                py.check_signals()?;
                below + lines
            }
            Depth::Measure(below) => below + measure,
        };
        self.frames.reach(py, frames)
    }
}

/// Upstream's frames under `best_fit_font_size` that a [`Depth`] does not count, for the tree
/// of sizes, a tree of lines and a measurement: fitted to python-pptx's lowest recursion limits
/// on each minor from 3.9 to 3.14.
fn uncounted(py: Python<'_>) -> [usize; 3] {
    match py.version_info().minor {
        14.. => [0, 1, 4],
        12 => [1, 2, 4],
        _ => [2, per_interpreter(2, 3, 3), per_interpreter(4, 4, 5)],
    }
}

fn at_most(value: &Bound<'_, PyAny>, limit: &Bound<'_, PyAny>) -> PyResult<bool> {
    value.rich_compare(limit, CompareOp::Le)?.is_truthy()
}

/// `if key not in cls.fonts: cls.fonts[key] = ImageFont.truetype(..)` and `return
/// cls.fonts[key]`, a new key each time.
fn cached_font<'py>(
    cls: &Bound<'py, PyAny>,
    font_path: &Bound<'py, PyAny>,
    point_size: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let key = || PyTuple::new(py, [font_path, point_size]);
    if !cls.getattr("fonts")?.contains(key()?)? {
        let size: f64 = point_size.extract()?;
        if size <= 0.0 {
            return Err(PyValueError::new_err(format!(
                "font size must be greater than 0, not {}",
                point_size.str()?
            )));
        }
        let font = FreeTypeFont {
            font: Mutex::new(truetype(font_path, size)?),
        };
        let font = kit::new(py, font)?;
        cls.getattr("fonts")?.set_item(key()?, font)?;
    }
    cls.getattr("fonts")?.get_item(key()?)
}

/// What `_Fonts.fonts` holds in place of Pillow's `FreeTypeFont`: a font at one size.
#[kit::pyclass(name = "_FreeTypeFont", module = "rusty_pptx.text.layout", frozen)]
pub struct FreeTypeFont {
    #[gc(skip)]
    font: Mutex<SizedFont>,
}

impl FreeTypeFont {
    fn rendered_size(&self, py: Python<'_>, text: &str) -> PyResult<(i64, i64)> {
        let limit = string_limit(py)?;
        self.font
            .lock()
            .rendered_size_within(text, limit)
            .map_err(font_error)
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl FreeTypeFont {
    /// `(left, top, right, bottom)` of `text` in pixels.
    fn getbbox(&self, text: &Bound<'_, PyString>) -> PyResult<(i64, i64, i64, i64)> {
        let limit = string_limit(text.py())?;
        let text = text_of(text)?;
        let found = self
            .font
            .lock()
            .bbox_within(&text, limit)
            .map_err(font_error)?;
        Ok((found.left, found.top, found.right, found.bottom))
    }
}

/// `ImageFont.MAX_STRING_LENGTH`, as the program set it where Pillow is imported.
fn string_limit(py: Python<'_>) -> PyResult<Option<usize>> {
    const PILLOWS: usize = 1_000_000;
    let modules = py.import("sys")?.getattr("modules")?;
    let found = modules.call_method1("get", ("PIL.ImageFont",))?;
    if found.is_none() {
        return Ok(Some(PILLOWS));
    }
    match found.getattr_opt("MAX_STRING_LENGTH")? {
        None => Ok(Some(PILLOWS)),
        Some(limit) if limit.is_none() => Ok(None),
        Some(limit) => Ok(Some(limit.extract::<i64>()?.max(0) as usize)),
    }
}

fn font_error(error: FontError) -> PyErr {
    match error {
        FontError::Io(error) => error.into(),
        error @ (FontError::InvalidSize(_) | FontError::TooManyCharacters) => {
            PyValueError::new_err(error.to_string())
        }
        FontError::FreeType(message) => PyOSError::new_err(message),
    }
}

/// Pillow's `ImageFont.truetype(font_file, point_size)`: a path that raises `OSError` is
/// looked up by its file name in the system's font folders.
fn truetype(font_file: &Bound<'_, PyAny>, point_size: f64) -> PyResult<SizedFont> {
    let py = font_file.py();
    let error = match free_type(font_file, point_size) {
        Err(error) if error.is_instance_of::<PyOSError>(py) => error,
        outcome => return outcome,
    };
    // What fails while upstream handles the first error has it as its context.
    let retried = is_path(font_file).and_then(|path| {
        if !path {
            return Ok(None);
        }
        by_file_name(font_file)?
            .map(|found| free_type(&found, point_size))
            .transpose()
    });
    match retried {
        Ok(Some(font)) => Ok(font),
        Ok(None) => Err(error),
        Err(again) => Err(with_context(py, again, error)),
    }
}

/// Pillow's `is_path`, an `isinstance` call, which asks a stand-in for its `__class__`.
fn is_path(font_file: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = font_file.py();
    let path_like = py.import("os")?.getattr("PathLike")?;
    let types = PyTuple::new(
        py,
        [
            py.get_type::<PyBytes>().into_any(),
            py.get_type::<PyString>().into_any(),
            path_like,
        ],
    )?;
    font_file.is_instance(&types)
}

/// `FreeTypeFont(font_file, point_size)`.
fn free_type(font_file: &Bound<'_, PyAny>, point_size: f64) -> PyResult<SizedFont> {
    if is_path(font_file)? {
        from_path(font_file, point_size)
    } else {
        from_reader(font_file, point_size)
    }
}

/// `FreeTypeFont.__init__` of a path.
fn from_path(font_file: &Bound<'_, PyAny>, point_size: f64) -> PyResult<SizedFont> {
    let py = font_file.py();
    let fspath = py.import("os")?.getattr("fspath")?;
    let own =
        font_file.is_exact_instance_of::<PyString>() || font_file.is_exact_instance_of::<PyBytes>();
    let frames = if own {
        0
    } else {
        PILLOW_FRAMES + per_interpreter(0, 1, 2)
    };
    let path = below(py, frames, || fspath.call1((font_file,)))?;
    if py.import("sys")?.getattr("platform")?.eq("win32")? {
        let encoded = if path.is_instance_of::<PyBytes>() {
            path.clone()
        } else {
            path.call_method0("encode")?
        };
        if let Err(ascii) = encoded.call_method1("decode", ("ascii",)) {
            if !ascii.is_instance_of::<PyUnicodeDecodeError>(py) {
                return Err(ascii);
            }
            // FreeType cannot open such a name on Windows, so Pillow reads the file, inside the
            // handler of this error.
            return from_file(&path, point_size).map_err(|error| with_context(py, error, ascii));
        }
    }
    let path = file_system_path(&path)?;
    fonts::load_shared_fractional_font(&path, point_size).map_err(font_error)
}

/// The path `getfont` opens for `path`, a `str` or `bytes`: converted in C, so no method of a
/// subclass runs.
fn file_system_path(path: &Bound<'_, PyAny>) -> PyResult<PathBuf> {
    let py = path.py();
    let encoded = match path.cast::<PyBytes>() {
        Ok(bytes) => bytes.clone(),
        // SAFETY: `os.fspath` supplies str or bytes, and the bytes arm handled those.
        // The encoder checks the input type and returns a new bytes reference or sets an error.
        Err(_) => unsafe {
            Bound::from_owned_ptr_or_err(py, ffi::PyUnicode_EncodeFSDefault(path.as_ptr()))?
                .cast_into::<PyBytes>()?
        },
    };
    let bytes = encoded.as_bytes();
    if bytes.contains(&0) {
        return Err(PyValueError::new_err("embedded null byte"));
    }
    // SAFETY: the pointer and length are those of a live `bytes`; the call returns a new `str`
    // reference, or null with an exception set.
    let text = unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            ffi::PyUnicode_DecodeFSDefaultAndSize(bytes.as_ptr().cast(), bytes.len() as isize),
        )?
    };
    Ok(Path::new(&text.extract::<OsString>()?).to_path_buf())
}

/// `FreeTypeFont.__init__` of the file at `path`, read through `open`.
fn from_file(path: &Bound<'_, PyAny>, point_size: f64) -> PyResult<SizedFont> {
    let open = path.py().import("builtins")?.getattr("open")?;
    let file = open.call1((path, "rb"))?;
    let read = from_reader(&file, point_size);
    file.call_method0("close")?;
    read
}

/// The path `truetype` tries instead of one it cannot open, as a `str`.
fn by_file_name<'py>(font_file: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = font_file.py();
    let os = py.import("os")?;
    let name = os
        .getattr("path")?
        .getattr("basename")?
        .call1((font_file,))?;
    let platform: String = py.import("sys")?.getattr("platform")?.extract()?;
    let failed = RefCell::new(None);
    let keep = |error: PyErr| {
        failed.borrow_mut().get_or_insert(error);
    };
    let directories = fonts::fallback_directories(
        &platform,
        |variable| {
            os.getattr("environ")
                .and_then(|environ| environ.call_method1("get", (variable,)))
                .and_then(|value| {
                    if value.is_none() {
                        Ok(None)
                    } else {
                        value.extract::<OsString>().map(Some)
                    }
                })
                .unwrap_or_else(|error| {
                    keep(error);
                    None
                })
        },
        |path| {
            os.getattr("path")
                .and_then(|module| module.call_method1("expanduser", (path,)))
                .and_then(|expanded| expanded.extract::<OsString>())
                .unwrap_or_else(|error| {
                    keep(error);
                    OsString::new()
                })
        },
    );
    if let Some(error) = failed.into_inner() {
        return Err(error);
    }
    // A `bytes` name equals no name `os.walk` gives for a `str` folder.
    if !name.is_instance_of::<PyString>() {
        return Ok(None);
    }
    let name: OsString = name.extract()?;
    fonts::find_by_file_name(&name, &directories)
        .map(|found| Ok(found.as_os_str().into_pyobject(py)?.into_any()))
        .transpose()
}

/// `FreeTypeFont.__init__` of a file-like object: `getfont` of what `read()` returns.
fn from_reader(font_file: &Bound<'_, PyAny>, point_size: f64) -> PyResult<SizedFont> {
    // `read` is one frame further down than `__fspath__`.
    let frames = PILLOW_FRAMES + 1 + per_interpreter(0, 1, 1);
    let data = below(font_file.py(), frames, || {
        font_file.getattr("read")?.call0()
    })?;
    let data = read_only_bytes(&data)?;
    Font::from_bytes(data)
        .and_then(|font| font.at_fractional_size(point_size))
        .map_err(font_error)
}

#[cfg_attr(
    all(windows, target_arch = "x86"),
    link(name = "python3", kind = "raw-dylib", import_name_type = "undecorated")
)]
#[cfg_attr(
    all(windows, not(target_arch = "x86")),
    link(name = "python3", kind = "raw-dylib")
)]
unsafe extern "C" {
    // Stable ABI (abi3 since 3.2) PY_SSIZE_T_CLEAN variant required for `y#` on CPython 3.9-3.12
    // (where plain `PyArg_ParseTuple` warns or raises SystemError) and kept as an alias on 3.13+.
    #[cfg_attr(
        all(windows, target_arch = "x86"),
        link_name = "__PyArg_ParseTuple_SizeT"
    )]
    fn _PyArg_ParseTuple_SizeT(
        arg1: *mut ffi::PyObject,
        arg2: *const std::ffi::c_char,
        ...
    ) -> std::ffi::c_int;
}

/// The bytes `getfont` takes as its fifth argument, which must be a read-only buffer; the
/// interpreter words the refusal.
fn read_only_bytes(data: &Bound<'_, PyAny>) -> PyResult<Vec<u8>> {
    let py = data.py();
    if let Ok(bytes) = data.cast::<PyBytes>() {
        return Ok(bytes.as_bytes().to_vec());
    }
    let none = py.None();
    let other = none.bind(py);
    let arguments = PyTuple::new(py, [other, other, other, other, data])?;
    let mut skipped = [std::ptr::null_mut::<ffi::PyObject>(); 4];
    let mut start: *const std::ffi::c_char = std::ptr::null();
    let mut len: ffi::Py_ssize_t = 0;
    let [a, b, c, d] = &mut skipped;
    // SAFETY: the format takes four objects and a (pointer, Py_ssize_t length) pair (`y#`), so
    // `_PyArg_ParseTuple_SizeT` takes the buffer's explicit length without scanning for a trailing
    // NUL; `arguments` holds five objects that outlive the call.
    let parsed = unsafe {
        _PyArg_ParseTuple_SizeT(
            arguments.as_ptr(),
            c"OOOOy#".as_ptr(),
            a as *mut *mut ffi::PyObject,
            b as *mut *mut ffi::PyObject,
            c as *mut *mut ffi::PyObject,
            d as *mut *mut ffi::PyObject,
            &mut start as *mut *const std::ffi::c_char,
            &mut len as *mut ffi::Py_ssize_t,
        )
    };
    if parsed == 0 {
        return Err(PyErr::fetch(py));
    }
    py.import("builtins")?
        .getattr("memoryview")?
        .call1((data,))?
        .call_method0("tobytes")?
        .extract()
}

/// A node in a binary search tree. Uniform for root, subtree root, and leaf nodes.
pub struct BinarySearchTree;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.text.layout._BinarySearchTree", export = "_BinarySearchTree", repr = object)]
impl BinarySearchTree {
    fn __init__(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.setattr("_value", value)?;
        slf.setattr("_lesser", slf.py().None())?;
        slf.setattr("_greater", slf.py().None())
    }

    /// Return the largest item in or under this node that satisfies *predicate*.
    fn find_max<'py>(
        slf: &Bound<'py, PyAny>,
        predicate: &Bound<'py, PyAny>,
        max_: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let mut best = max_.clone();
        let next = if predicate.call1((slf.getattr("value")?,))?.is_truthy()? {
            best = slf.getattr("value")?;
            slf.getattr("_greater")?
        } else {
            slf.getattr("_lesser")?
        };
        if next.is_none() {
            return Ok(best);
        }
        next.call_method1("find_max", (predicate, best))
    }

    /// Return the root of a balanced binary search tree populated with the values in iterable
    /// *iseq*.
    #[classmethod]
    fn from_ordered_sequence<'py>(
        cls: &Bound<'py, PyAny>,
        iseq: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let list = cls.py().get_type::<PyList>().call1((iseq,))?;
        // Longest first, for the common case where everything fits.
        let tree = cls.call1((list.call_method0("pop")?,))?;
        tree.call_method1("_insert_from_ordered_sequence", (list,))?;
        Ok(tree)
    }

    /// Insert a new node containing *value* into this tree such that its structure as a binary
    /// search tree is preserved.
    fn insert(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let lesser = value
            .rich_compare(slf.getattr("value")?, CompareOp::Lt)?
            .is_truthy()?;
        let side = if lesser { "_lesser" } else { "_greater" };
        let child = slf.getattr(side)?;
        if child.is_none() {
            let node = global(slf.py(), "_BinarySearchTree")?.call1((value,))?;
            slf.setattr(side, node)
        } else {
            child.call_method1("insert", (value,)).map(drop)
        }
    }

    /// A string representation of the tree rooted in this node, useful for debugging purposes.
    fn tree<'py>(
        slf: &Bound<'py, PyAny>,
        level: &Bound<'py, PyAny>,
        prefix: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let line = PyString::new(py, "%s%s\n");
        let shown = slf.getattr("value")?.getattr("text")?;
        let mut text = line.rem(PyTuple::new(py, [prefix.clone(), shown])?)?;
        let indent = PyString::new(py, "    ").mul(level)?;
        let below =
            PyString::new(py, "%s\u{2514}\u{2500}\u{2500} ").rem(PyTuple::new(py, [indent])?)?;
        for side in ["_lesser", "_greater"] {
            if slf.getattr(side)?.is_truthy()? {
                let child = slf.getattr(side)?;
                let part = child.call_method1("tree", (level.add(1)?, &below))?;
                text = text.add(part)?;
            }
        }
        Ok(text)
    }

    /// The value object contained in this node.
    #[getter]
    fn value<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_value")
    }

    /// Return a (medial_value, greater_values, lesser_values) 3-tuple obtained by bisecting
    /// sequence *seq*.
    #[staticmethod]
    fn _bisect<'py>(seq: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
        let py = seq.py();
        if seq.len()? == 0 {
            let empty = || PyList::empty(py).into_any();
            return PyTuple::new(py, [empty(), py.None().into_bound(py), empty()]);
        }
        let middle = (seq.len()? / 2) as isize;
        let mid = seq.get_item(middle)?;
        let greater = seq.get_item(PySlice::new(py, middle + 1, isize::MAX, 1))?;
        let lesser = seq.get_item(PySlice::new(py, 0, middle, 1))?;
        PyTuple::new(py, [mid, greater, lesser])
    }

    /// Insert the new values contained in *seq* into this tree such that a balanced tree is
    /// produced.
    fn _insert_from_ordered_sequence(
        slf: &Bound<'_, PyAny>,
        seq: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        if seq.len()? == 0 {
            return Ok(());
        }
        slf.py().check_signals()?;
        let parts = slf.call_method1("_bisect", (seq,))?;
        let (mid, greater, lesser) = kit::args::unpack3(&parts)?;
        slf.call_method1("insert", (mid,))?;
        slf.call_method1("_insert_from_ordered_sequence", (greater,))?;
        slf.call_method1("_insert_from_ordered_sequence", (lesser,))?;
        Ok(())
    }
}

/// Generates all the possible even-word line breaks in a string of text.
pub struct LineSource;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.text.layout._LineSource", export = "_LineSource")]
impl LineSource {
    fn __init__(slf: &Bound<'_, PyAny>, text: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.setattr("_text", text)
    }

    /// Gives this object boolean behaviors (in Python 3). bool(line_source) is False if it
    /// contains the empty string or whitespace only.
    fn __bool__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        stripped_is_not_empty(slf)
    }

    fn __eq__<'py>(
        slf: &Bound<'py, PyAny>,
        other: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_text")?
            .rich_compare(other.getattr("_text")?, CompareOp::Eq)
    }

    /// Generate a (text, remainder) pair for each possible even-word line break in this line
    /// source.
    fn __iter__(slf: &Bound<'_, PyAny>) -> PyResult<Py<LineIter>> {
        let lines = LineIter {
            core: IterCore::new(Lines {
                source: Some(slf.clone().unbind()),
                words: None,
                made: 0,
                total: 0,
            }),
        };
        Ok(kit::new(slf.py(), lines)?.unbind())
    }

    /// Gives this object boolean behaviors (in Python 2). bool(line_source) is False if it
    /// contains the empty string or whitespace only.
    fn __nonzero__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        stripped_is_not_empty(slf)
    }

    fn __repr__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        PyString::new(slf.py(), "<_LineSource('%s')>").rem(slf.getattr("_text")?)
    }
}

fn stripped_is_not_empty<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_text")?
        .call_method0("strip")?
        .rich_compare("", CompareOp::Ne)
}

#[derive(GcRefs)]
struct Lines {
    source: Option<Py<PyAny>>,
    words: Option<Py<PyAny>>,
    #[gc(skip)]
    made: usize,
    #[gc(skip)]
    total: usize,
}

impl Body for Lines {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        if let Some(source) = self.source.take() {
            let words = source.bind(py).getattr("_text")?.call_method0("split")?;
            self.total = words.len()?;
            self.words = Some(words.unbind());
        }
        let Some(words) = &self.words else {
            return Ok(None);
        };
        if self.made >= self.total {
            return Ok(None);
        }
        self.made += 1;
        Ok(Some(line_of(words.bind(py), self.made as isize)?.unbind()))
    }
}

#[kit::pyclass(name = "_LineIter", module = "rusty_pptx.text.layout", frozen, weakref)]
pub struct LineIter {
    core: IterCore,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl LineIter {}

/// A candidate line broken at an even word boundary from a string of text, and a |_LineSource|
/// value containing the text that remains after the line is broken at this spot.
pub struct Line;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.text.layout._Line",
    py_bases = ["builtins.tuple"],
    export = "_Line"
)]
impl Line {
    #[staticmethod]
    fn __new__<'py>(
        cls: &Bound<'py, PyAny>,
        text: &Bound<'py, PyAny>,
        remainder: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let items = PyTuple::new(py, [text, remainder])?;
        py.get_type::<PyTuple>()
            .getattr("__new__")?
            .call1((cls, items))
    }

    fn __gt__<'py>(
        slf: &Bound<'py, PyAny>,
        other: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let ours = slf.getattr("text")?.len()?;
        let theirs = other.getattr("text")?.len()?;
        Ok((ours > theirs)
            .into_pyobject(slf.py())?
            .to_owned()
            .into_any())
    }

    fn __lt__(slf: &Bound<'_, PyAny>, other: &Bound<'_, PyAny>) -> PyResult<bool> {
        Ok(!slf.call_method1("__gt__", (other,))?.is_truthy()?)
    }

    fn __len__(slf: &Bound<'_, PyAny>) -> PyResult<usize> {
        slf.getattr("text")?.len()
    }

    fn __repr__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let shown = PyTuple::new(py, [slf.getattr("text")?, slf.getattr("remainder")?])?;
        PyString::new(py, "'%s' => '%s'").rem(shown)
    }

    #[getter]
    fn remainder<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.get_item(1)
    }

    #[getter]
    fn text<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.get_item(0)
    }
}

/// A memoizing cache for ImageFont objects.
pub struct Fonts;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.text.layout._Fonts", export = "_Fonts", repr = object)]
impl Fonts {
    #[classmethod]
    fn font<'py>(
        cls: &Bound<'py, PyAny>,
        font_path: &Bound<'py, PyAny>,
        point_size: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        cached_font(cls, font_path, point_size)
    }
}

/// Return a (width, height) pair representing the size of *text* in English Metric Units (EMU)
/// when rendered at *point_size* in the font defined in *font_file*.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.text.layout._rendered_size")]
fn _rendered_size<'py>(
    text: &Bound<'py, PyAny>,
    point_size: &Bound<'py, PyAny>,
    font_file: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyTuple>> {
    let py = text.py();
    let font = global(py, "_Fonts")?.call_method1("font", (font_file, point_size))?;
    let (width, height) = match font
        .getattr("getsize")
        .and_then(|getsize| getsize.call1((text,)))
    {
        Ok(size) => kit::args::unpack2(&size)?,
        Err(error) if error.is_instance_of::<PyAttributeError>(py) => {
            let bbox = font.call_method1("getbbox", (text,))?;
            let [left, top, right, bottom] = kit::args::unpack4(&bbox)?;
            (right.sub(left)?, bottom.sub(top)?)
        }
        Err(error) => return Err(error),
    };
    let int = py.import("builtins")?.getattr("int")?;
    let emu = |pixels: Bound<'py, PyAny>| int.call1((pixels.div(72.0)?.mul(914_400)?,));
    PyTuple::new(py, [emu(width)?, emu(height)?])
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<FitPredicate>(m)?;
    kit::register::<FreeTypeFont>(m)?;
    kit::register::<LineIter>(m)?;
    kit::register_mixin::<TextFitter>(m)?;
    kit::register_mixin::<BinarySearchTree>(m)?;
    kit::register_mixin::<LineSource>(m)?;
    kit::register_mixin::<Line>(m)?;
    kit::register_mixin::<Fonts>(m)?;
    kit::register_function(m, _rendered_size_kit)?;
    remember(m)?;
    let fit = m
        .getattr("TextFitter")?
        .getattr("best_fit_font_size")?
        .getattr("__func__")?;
    crate::text_fonts::as_compiled(&fit)
}
