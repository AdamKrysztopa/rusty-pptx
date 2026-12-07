//! `pptx.text.text`: TextFrame, Font, _Hyperlink, _Paragraph and _Run, and the text accessors of
//! `Shape`. State lives in the instance `__dict__` under upstream's attribute names, and every step
//! is the operation upstream performs, so a stand-in element or an unusual value reaches the error
//! upstream reaches. Elements of this package answer through core's engine, any other object
//! through its attributes; a text read of an element of ours is one lock entry.

use parking_lot::Mutex;
use pyo3::exceptions::{PyAssertionError, PyUnicodeEncodeError, PyValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyString, PyTuple};
use rusty_pptx_core::error::{Error, Result as CoreResult};
use rusty_pptx_core::text as core;
use rusty_pptx_core::xml::{Document, NodeId, PinGuard};

use crate::convert::percent_format;
use crate::dml::{ecall, eget, eset};
use crate::element::{Element, Loc};
use crate::kit;
use crate::kit::recursion::{Hops, per_interpreter};
use crate::kit::typename::type_name;
use crate::locks::put;
use crate::shapes::Subshape;
use crate::shared::plain_name;
use crate::slide::ours;

/// Where an element-valued attribute of a paragraph or a run is held: as the node and its pin
/// until Python asks for the element (no wrapper is made to read the text of a run), then as the
/// interned element.
#[derive(Default, kit::GcRefs)]
enum State {
    #[default]
    Empty,
    Native(#[gc(skip)] Loc, #[gc(skip)] PinGuard),
    Py(kit::gc::Link<PyAny>),
}

#[derive(kit::GcRefs)]
struct Cell(Mutex<State>);

impl Cell {
    fn empty() -> Cell {
        Cell(Mutex::new(State::Empty))
    }

    fn native(loc: Loc, pin: PinGuard) -> Cell {
        Cell(Mutex::new(State::Native(loc, pin)))
    }

    /// The location and pin while no element has been asked for.
    fn native_pin(&self) -> Option<(Loc, PinGuard)> {
        match &*self.0.lock() {
            State::Native(loc, pin) => Some((loc.clone(), pin.clone())),
            _ => None,
        }
    }

    fn get<'py>(&self, slf: &Bound<'py, PyAny>, name: &str) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let pending = {
            let state = self.0.lock();
            match &*state {
                State::Py(held) => return Ok(held.bind(py).clone()),
                State::Native(loc, pin) => (loc.clone(), pin.clone()),
                State::Empty => {
                    drop(state);
                    let class = type_name(slf);
                    return Err(crate::missing(&class, name));
                }
            }
        };
        let element = crate::element::wrap_pinned(py, &pending.0, pending.1)?;
        let displaced = {
            let mut state = self.0.lock();
            match &*state {
                State::Native(..) => Some(std::mem::replace(
                    &mut *state,
                    State::Py(kit::gc::Link::new(element.clone().unbind())),
                )),
                _ => None,
            }
        };
        drop(displaced);
        Ok(element)
    }

    fn set(&self, value: Py<PyAny>) {
        drop(put(&self.0, State::Py(kit::gc::Link::new(value))));
    }
}

/// The location of an element of ours and the pins of the children `find` answers, taken in one
/// lock entry.
fn pinned_children(
    py: Python<'_>,
    el: &Element,
    find: fn(&Document, NodeId) -> CoreResult<Vec<NodeId>>,
) -> PyResult<(Loc, Vec<PinGuard>)> {
    el.read_plain_at(py, move |doc, n| {
        Ok(doc.pin_many_reuse(&find(doc, n)?)?.into_vec())
    })
}

const WRAP_SQUARE: &str = "square";
const WRAP_NONE: &str = "none";

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn import<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

/// The message `re` raises for `obj` as a subject: CPython words it, naming the type as it does
/// (`array.array` for a static type of a module, the bare name for a class), or says the object is
/// bytes-like. `None` when `re` takes it.
fn re_message(obj: &Bound<'_, PyAny>) -> Option<String> {
    let py = obj.py();
    // A failure to make the pattern is not a verdict on `obj`.
    let pattern = py.import("re").ok()?.call_method1("compile", ("x",)).ok()?;
    match pattern.call_method1("search", (obj,)) {
        Ok(_) => None,
        Err(e) => e.value(py).str().ok().map(|s| s.to_string()),
    }
}

const BYTES_LIKE: &str = "cannot use a string pattern on a bytes-like object";

/// The name CPython words an error with for the type of `obj` (`tp_name`).
pub(crate) fn tp_name(obj: &Bound<'_, PyAny>) -> String {
    re_message(obj)
        .and_then(|m| {
            m.strip_prefix("expected string or bytes-like object, got '")
                .and_then(|r| r.strip_suffix('\''))
                .map(str::to_owned)
        })
        .unwrap_or_else(|| type_name(obj))
}

/// Whether `re` takes `obj` for bytes: it supports the buffer protocol.
pub(crate) fn supports_buffer(obj: &Bound<'_, PyAny>) -> bool {
    re_message(obj).is_some_and(|m| m == BYTES_LIKE)
}

/// What `re.sub` and `re.split` raise for a value that is not a `str`.
pub(crate) fn pattern_error(obj: &Bound<'_, PyAny>) -> Error {
    match re_message(obj) {
        Some(message) => Error::Type(message),
        None if obj.py().version_info() < (3, 11) => {
            Error::Type("expected string or bytes-like object".into())
        }
        None => Error::Type(format!(
            "expected string or bytes-like object, got '{}'",
            type_name(obj)
        )),
    }
}

fn str_of(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
    match obj.cast::<PyString>() {
        Ok(s) => Ok(Some(s.to_cow()?.into_owned())),
        Err(_) => Ok(None),
    }
}

// ------------------------------------------------------------------------------ constructors

fn new_text_frame<'py>(
    py: Python<'py>,
    tx_body: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let class = module_class(py, "rusty_pptx.shapes.autoshape", "TextFrame")?;
    if !class.is(py.get_type::<TextFrame>()) {
        return class.call1((tx_body, parent));
    }
    let init = PyClassInitializer::from(Subshape::with_parent(parent.clone().unbind()))
        .add_subclass(TextFrame);
    let frame = kit::new(py, init)?.into_any();
    frame.setattr("_element", tx_body)?;
    frame.setattr("_txBody", tx_body)?;
    Ok(frame)
}

fn new_paragraph<'py>(
    py: Python<'py>,
    p: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let class = module_class(py, "rusty_pptx.text.text", "_Paragraph")?;
    if !class.is(py.get_type::<Paragraph>()) {
        return class.call1((p, parent));
    }
    let init = PyClassInitializer::from(Subshape::with_parent(parent.clone().unbind()))
        .add_subclass(Paragraph {
            written: crate::kit::gc::Written::new(),
            element: Cell::empty(),
            p: Cell::empty(),
        });
    let paragraph = kit::new(py, init)?;
    paragraph.get().element.set(p.clone().unbind());
    paragraph.get().p.set(p.clone().unbind());
    Ok(paragraph.into_any())
}

fn new_lean_paragraph<'py>(
    py: Python<'py>,
    loc: &Loc,
    pin: PinGuard,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let init = PyClassInitializer::from(Subshape::with_parent(parent.clone().unbind()))
        .add_subclass(Paragraph {
            written: crate::kit::gc::Written::new(),
            element: Cell::native(loc.clone(), pin.clone()),
            p: Cell::native(loc.clone(), pin),
        });
    Ok(kit::new(py, init)?.into_any())
}

fn new_lean_run<'py>(
    py: Python<'py>,
    loc: &Loc,
    pin: PinGuard,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let init = PyClassInitializer::from(Subshape::with_parent(parent.clone().unbind()))
        .add_subclass(Run {
            written: crate::kit::gc::Written::new(),
            r: Cell::native(loc.clone(), pin),
        });
    Ok(kit::new(py, init)?.into_any())
}

fn new_run<'py>(
    py: Python<'py>,
    r: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let class = module_class(py, "rusty_pptx.text.text", "_Run")?;
    if !class.is(py.get_type::<Run>()) {
        return class.call1((r, parent));
    }
    let init = PyClassInitializer::from(Subshape::with_parent(parent.clone().unbind()))
        .add_subclass(Run {
            written: crate::kit::gc::Written::new(),
            r: Cell::empty(),
        });
    let run = kit::new(py, init)?;
    run.get().r.set(r.clone().unbind());
    Ok(run.into_any())
}

fn new_hyperlink<'py>(
    py: Python<'py>,
    r_pr: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let class = module_class(py, "rusty_pptx.text.text", "_Hyperlink")?;
    if !class.is(py.get_type::<Hyperlink>()) {
        return class.call1((r_pr, parent));
    }
    let init = PyClassInitializer::from(Subshape::with_parent(parent.clone().unbind()))
        .add_subclass(Hyperlink);
    let link = kit::new(py, init)?.into_any();
    link.setattr("_rPr", r_pr)?;
    Ok(link)
}

fn new_font<'py>(py: Python<'py>, r_pr: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let class = module_class(py, "rusty_pptx.text.text", "Font")?;
    if !class.is(py.get_type::<Font>()) {
        return class.call1((r_pr,));
    }
    let font = kit::new(py, Font)?.into_any();
    font.setattr("_element", r_pr)?;
    font.setattr("_rPr", r_pr)?;
    Ok(font)
}

/// The class a name in `pptx.text.text` (or another module) is bound to now: upstream builds its
/// objects through module globals, so a replaced name is what gets called.
fn module_class<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    static TEXT: pyo3::sync::PyOnceLock<Py<PyModule>> = pyo3::sync::PyOnceLock::new();
    static AUTOSHAPE: pyo3::sync::PyOnceLock<Py<PyModule>> = pyo3::sync::PyOnceLock::new();
    let cell = if module == "rusty_pptx.text.text" {
        &TEXT
    } else {
        &AUTOSHAPE
    };
    let held = cell.get_or_try_init(py, || py.import(module).map(Bound::unbind))?;
    held.bind(py).getattr(name)
}

fn tuple_of<'py>(py: Python<'py>, items: Vec<Bound<'py, PyAny>>) -> PyResult<Bound<'py, PyTuple>> {
    PyTuple::new(py, items)
}

// ------------------------------------------------------------------------------- TextFrame

/// The part of a shape that contains its text.
///
/// Not all shapes have a text frame. Corresponds to the `p:txBody` element that can
/// appear as a child element of `p:sp`. Not intended to be constructed directly.
#[kit::pyclass(
    name = "TextFrame",
    module = "rusty_pptx.text.text",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct TextFrame;

impl TextFrame {
    fn body_pr<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_txBody")?, "bodyPr")
    }

    /// `self._bodyPr`, which a subclass may override.
    fn body_pr_overridable<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_bodyPr")
    }

    fn paragraphs_of<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let body = slf.getattr("_txBody")?;
        let mut items = Vec::new();
        let lean =
            module_class(py, "rusty_pptx.text.text", "_Paragraph")?.is(py.get_type::<Paragraph>());
        if let (true, Some(el)) = (lean, ours(&body)) {
            let (loc, pins) = pinned_children(py, el.get(), core::p_lst)?;
            for pin in pins {
                items.push(new_lean_paragraph(py, &loc, pin, slf.as_any())?);
            }
        } else {
            for p in eget(&body, "p_lst")?.try_iter()? {
                items.push(new_paragraph(py, &p?, slf.as_any())?);
            }
        }
        tuple_of(py, items)
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.text.text.TextFrame", gc)]
impl TextFrame {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(Subshape::blank()).add_subclass(TextFrame)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [tx_body, parent] = kit::bind!("pptx.text.text.TextFrame.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_parent", &parent)?;
        slf.setattr("_element", &tx_body)?;
        slf.setattr("_txBody", tx_body)?;
        slf.setattr("_parent", parent)
    }

    #[getter(_bodyPr)]
    fn body_pr_attr<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Self::body_pr(slf)
    }

    /// Return new |_Paragraph| instance appended to the sequence of
    /// paragraphs contained in this text frame.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_paragraph<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!("pptx.text.text.TextFrame.add_paragraph", args, kwargs)?;
        let p = ecall(&slf.getattr("_txBody")?, "add_p")?;
        new_paragraph(slf.py(), &p, slf.as_any())
    }

    /// Resizing strategy used to fit text within this shape.
    #[getter]
    fn auto_size<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Self::body_pr_overridable(slf)?.getattr("autofit")
    }

    #[setter]
    fn set_auto_size(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        Self::body_pr_overridable(slf)?.setattr("autofit", value)
    }

    /// Remove all paragraphs except one empty one.
    #[pyo3(signature = (*args, **kwargs))]
    fn clear<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        kit::bind!("pptx.text.text.TextFrame.clear", args, kwargs)?;
        let lst = eget(&slf.getattr("_txBody")?, "p_lst")?;
        let rest = lst.get_item(
            py.get_type::<pyo3::types::PySlice>()
                .call1((1, py.None()))?,
        )?;
        for p in rest.try_iter()? {
            let p = p?;
            slf.getattr("_txBody")?.call_method1("remove", (p,))?;
        }
        slf.getattr("paragraphs")?
            .get_item(0)?
            .call_method0("clear")?;
        Ok(py.None().into_bound(py))
    }

    /// |Length| value representing the inset of text from the bottom text frame border.
    #[getter]
    fn margin_bottom<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&Self::body_pr_overridable(slf)?, "bIns")
    }

    #[setter]
    fn set_margin_bottom(slf: &Bound<'_, Self>, emu: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&Self::body_pr_overridable(slf)?, "bIns", emu)
    }

    /// Inset of text from left text frame border as |Length| value.
    #[getter]
    fn margin_left<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&Self::body_pr_overridable(slf)?, "lIns")
    }

    #[setter]
    fn set_margin_left(slf: &Bound<'_, Self>, emu: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&Self::body_pr_overridable(slf)?, "lIns", emu)
    }

    /// Inset of text from right text frame border as |Length| value.
    #[getter]
    fn margin_right<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&Self::body_pr_overridable(slf)?, "rIns")
    }

    #[setter]
    fn set_margin_right(slf: &Bound<'_, Self>, emu: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&Self::body_pr_overridable(slf)?, "rIns", emu)
    }

    /// Inset of text from top text frame border as |Length| value.
    #[getter]
    fn margin_top<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&Self::body_pr_overridable(slf)?, "tIns")
    }

    #[setter]
    fn set_margin_top(slf: &Bound<'_, Self>, emu: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&Self::body_pr_overridable(slf)?, "tIns", emu)
    }

    /// Sequence of paragraphs in this text frame.
    ///
    /// A text frame always contains at least one paragraph.
    #[getter]
    fn paragraphs<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        Self::paragraphs_of(slf)
    }

    /// All text in this text-frame as a single string.
    #[getter]
    fn text<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let mut lines = Vec::new();
        for paragraph in slf.getattr("paragraphs")?.try_iter()? {
            lines.push(paragraph?.getattr("text")?);
        }
        PyString::new(py, "\n").call_method1("join", (lines,))
    }

    #[setter]
    fn set_text(slf: &Bound<'_, Self>, text: &Bound<'_, PyAny>) -> PyResult<()> {
        let body = slf.getattr("_txBody")?;
        if let Some(el) = ours(&body) {
            if let Ok(text) = text.cast_exact::<PyString>() {
                match text.to_cow() {
                    Ok(s) => {
                        let s = s.into_owned();
                        return el
                            .get()
                            .write(slf.py(), move |doc, n| core::set_frame_text(doc, n, &s));
                    }
                    Err(error) if error.is_instance_of::<PyUnicodeEncodeError>(slf.py()) => {}
                    Err(error) => return Err(error),
                }
            }
            // Upstream enters clear_content and its generated p_lst getter before split.
            Hops::begin().reach(slf.py(), per_interpreter(4, 6, 6))?;
        }
        // Split lookup, the call, and iterator advancement can all reenter the document.
        ecall(&body, "clear_content")?;
        let paragraphs = text.call_method1("split", ("\n",))?.try_iter()?;
        for p_text in paragraphs {
            let p_text = p_text?;
            let p = ecall(&body, "add_p")?;
            p.call_method1("append_text", (p_text,))?;
        }
        Ok(())
    }

    /// Represents the vertical alignment of text in this text frame.
    ///
    /// |None| indicates the effective value should be inherited from this object's style hierarchy.
    #[getter]
    fn vertical_anchor<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&Self::body_pr(slf)?, "anchor")
    }

    #[setter]
    fn set_vertical_anchor(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&Self::body_pr(slf)?, "anchor", value)
    }

    /// `True` when lines of text in this shape are wrapped to fit within the shape's width.
    #[getter]
    fn word_wrap<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let wrap = eget(&Self::body_pr(slf)?, "wrap")?;
        let lookup = PyDict::new(py);
        lookup.set_item(WRAP_SQUARE, true)?;
        lookup.set_item(WRAP_NONE, false)?;
        lookup.set_item(py.None(), py.None())?;
        lookup.as_any().get_item(wrap)
    }

    #[setter]
    fn set_word_wrap(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let allowed = PyTuple::new(
            py,
            [
                pyo3::types::PyBool::new(py, true).to_owned().into_any(),
                pyo3::types::PyBool::new(py, false).to_owned().into_any(),
                py.None().into_bound(py),
            ],
        )?;
        if !allowed.contains(value)? {
            let msg = percent_format(
                py,
                "assigned value must be True, False, or None, got %s",
                value,
            )?;
            return Err(PyValueError::new_err((msg.unbind(),)));
        }
        let lookup = PyDict::new(py);
        lookup.set_item(true, WRAP_SQUARE)?;
        lookup.set_item(false, WRAP_NONE)?;
        lookup.set_item(py.None(), py.None())?;
        let mapped = lookup.as_any().get_item(value)?;
        eset(&Self::body_pr(slf)?, "wrap", &mapped)
    }
}

// ------------------------------------------------------------------------------------- Font

/// Character properties object, providing font size, font name, bold, italic, etc.
///
/// Corresponds to `a:rPr` child element of a run. Also appears as `a:defRPr` and
/// `a:endParaRPr` in paragraph and `a:defRPr` in list style elements.
#[kit::pyclass(
    name = "Font",
    module = "rusty_pptx.text.text",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Font;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.text.text.Font", gc)]
impl Font {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Font
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [r_pr] = kit::bind!("pptx.text.text.Font.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_element", &r_pr)?;
        slf.setattr("_rPr", r_pr)
    }

    /// Get or set boolean bold value of |Font|, e.g. `paragraph.font.bold = True`.
    #[getter]
    fn bold<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_rPr")?, "b")
    }

    #[setter]
    fn set_bold(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&slf.getattr("_rPr")?, "b", value)
    }

    /// Get or set boolean italic value of |Font| instance.
    #[getter]
    fn italic<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_rPr")?, "i")
    }

    #[setter]
    fn set_italic(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&slf.getattr("_rPr")?, "i", value)
    }

    /// Get or set the language id of this |Font| instance.
    #[getter]
    fn language_id<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let r_pr = slf.getattr("_rPr")?;
        if eget(&r_pr, "lang")?.is_none() {
            return import(py, "rusty_pptx.enum.lang", "MSO_LANGUAGE_ID")?.getattr("NONE");
        }
        eget(&slf.getattr("_rPr")?, "lang")
    }

    #[setter]
    fn set_language_id(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let none = text_global(py, "MSO_LANGUAGE_ID")?.getattr("NONE")?;
        let value = if value.eq(none)? {
            py.None().into_bound(py)
        } else {
            value.clone()
        };
        eset(&slf.getattr("_rPr")?, "lang", &value)
    }

    /// Get or set the typeface name for this |Font| instance.
    #[getter]
    fn name<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let latin = eget(&slf.getattr("_rPr")?, "latin")?;
        if latin.is_none() {
            return Ok(py.None().into_bound(py));
        }
        eget(&latin, "typeface")
    }

    #[setter]
    fn set_name(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let r_pr = slf.getattr("_rPr")?;
        if value.is_none() {
            ecall(&r_pr, "_remove_latin")?;
        } else {
            let latin = ecall(&r_pr, "get_or_add_latin")?;
            eset(&latin, "typeface", value)?;
        }
        Ok(())
    }

    /// Indicates the font height in English Metric Units (EMU).
    #[getter]
    fn size<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let sz = eget(&slf.getattr("_rPr")?, "sz")?;
        if sz.is_none() {
            return Ok(py.None().into_bound(py));
        }
        crate::values::length_class(py, crate::values::LengthCls::Centipoints)?.call1((sz,))
    }

    #[setter]
    fn set_size(slf: &Bound<'_, Self>, emu: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let sz = if emu.is_none() {
            emu.clone()
        } else {
            text_global(py, "Emu")?
                .call1((emu,))?
                .getattr("centipoints")?
        };
        eset(&slf.getattr("_rPr")?, "sz", &sz)
    }

    /// Indicaties the underline setting for this font.
    #[getter]
    fn underline<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let u = eget(&slf.getattr("_rPr")?, "u")?;
        let members = import(py, "rusty_pptx.enum.text", "MSO_UNDERLINE")?;
        if u.is(&members.getattr("NONE")?) {
            return Ok(pyo3::types::PyBool::new(py, false).to_owned().into_any());
        }
        if u.is(&members.getattr("SINGLE_LINE")?) {
            return Ok(pyo3::types::PyBool::new(py, true).to_owned().into_any());
        }
        Ok(u)
    }

    #[setter]
    fn set_underline(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let members = import(py, "rusty_pptx.enum.text", "MSO_UNDERLINE")?;
        let value = if value.is(pyo3::types::PyBool::new(py, true)) {
            members.getattr("SINGLE_LINE")?
        } else if value.is(pyo3::types::PyBool::new(py, false)) {
            members.getattr("NONE")?
        } else {
            value.clone()
        };
        eset(&slf.getattr("_element")?, "u", &value)
    }
}

/// `Font.fill`: `FillFormat.from_fill_parent(self._rPr)`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.text.text.Font.fill")]
#[pyo3(name = "fill")]
fn font_fill<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    import(slf.py(), "rusty_pptx.dml.fill", "FillFormat")?
        .call_method1("from_fill_parent", (slf.getattr("_rPr")?,))
}

/// `Font.color`: the solid fill's foreground colour, making the fill solid first.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.text.text.Font.color")]
#[pyo3(name = "color")]
fn font_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let solid = import(py, "rusty_pptx.enum.dml", "MSO_FILL")?.getattr("SOLID")?;
    if slf.getattr("fill")?.getattr("type")?.ne(solid)? {
        slf.getattr("fill")?.call_method0("solid")?;
    }
    slf.getattr("fill")?.getattr("fore_color")
}

// ------------------------------------------------------------------------------- _Hyperlink

/// Text run hyperlink object.
///
/// Corresponds to `a:hlinkClick` child element of the run's properties element (`a:rPr`).
#[kit::pyclass(
    name = "_Hyperlink",
    module = "rusty_pptx.text.text",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Hyperlink;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.text.text._Hyperlink", gc)]
impl Hyperlink {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(Subshape::blank()).add_subclass(Hyperlink)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [r_pr, parent] = kit::bind!("pptx.text.text._Hyperlink.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_parent", parent)?;
        slf.setattr("_rPr", r_pr)
    }

    /// The URL of the hyperlink.
    ///
    /// Read/write. URL can be on http, https, mailto, or file scheme; others may work.
    #[getter]
    fn address<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        if slf.getattr("_hlinkClick")?.is_none() {
            return Ok(py.None().into_bound(py));
        }
        let target_ref = slf.getattr("part")?.getattr("target_ref")?;
        let r_id = eget(&slf.getattr("_hlinkClick")?, "rId")?;
        target_ref.call1((r_id,))
    }

    #[setter]
    fn set_address(slf: &Bound<'_, Self>, url: &Bound<'_, PyAny>) -> PyResult<()> {
        if !slf.getattr("_hlinkClick")?.is_none() {
            slf.call_method0("_remove_hlinkClick")?;
        }
        if url.is_truthy()? {
            slf.call_method1("_add_hlinkClick", (url,))?;
        }
        Ok(())
    }

    #[pyo3(name = "_add_hlinkClick")]
    fn add_hlink_click(slf: &Bound<'_, Self>, url: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let relationship_type =
            import(py, "rusty_pptx.opc.constants", "RELATIONSHIP_TYPE")?.getattr("HYPERLINK")?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("is_external", true)?;
        let r_id = slf.getattr("part")?.call_method(
            "relate_to",
            (url, relationship_type),
            Some(&kwargs),
        )?;
        slf.getattr("_rPr")?
            .call_method1("add_hlinkClick", (r_id,))?;
        Ok(())
    }

    #[getter(_hlinkClick)]
    fn hlink_click<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_rPr")?, "hlinkClick")
    }

    #[pyo3(name = "_remove_hlinkClick")]
    fn remove_hlink_click(slf: &Bound<'_, Self>) -> PyResult<()> {
        let optimized = slf
            .py()
            .import("sys")?
            .getattr("flags")?
            .getattr("optimize")?
            .extract::<i32>()?
            > 0;
        if !optimized && slf.getattr("_hlinkClick")?.is_none() {
            return Err(PyAssertionError::new_err(()));
        }
        let drop_rel = slf.getattr("part")?.getattr("drop_rel")?;
        let r_id = eget(&slf.getattr("_hlinkClick")?, "rId")?;
        drop_rel.call1((r_id,))?;
        ecall(&slf.getattr("_rPr")?, "_remove_hlinkClick")?;
        Ok(())
    }
}

// ------------------------------------------------------------------------------- _Paragraph

/// Paragraph object. Not intended to be constructed directly.
#[kit::pyclass(
    name = "_Paragraph",
    module = "rusty_pptx.text.text",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Paragraph {
    element: Cell,
    p: Cell,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl Paragraph {
    fn p_pr<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        ecall(&slf.getattr("_p")?, "get_or_add_pPr")
    }

    /// `self._pPr`, which a subclass may override.
    fn p_pr_overridable<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_pPr")
    }
}

fn paragraph_clear(p: &Bound<'_, PyAny>) -> PyResult<()> {
    let children = p.getattr("_element")?.getattr("content_children")?;
    for elm in children.try_iter()? {
        let elm = elm?;
        p.getattr("_element")?.call_method1("remove", (elm,))?;
    }
    Ok(())
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.text.text._Paragraph", gc)]
impl Paragraph {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(Subshape::blank()).add_subclass(Paragraph {
            written: crate::kit::gc::Written::new(),
            element: Cell::empty(),
            p: Cell::empty(),
        })
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [p, parent] = kit::bind!("pptx.text.text._Paragraph.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_parent", parent)?;
        slf.get().element.set(p.clone().unbind());
        slf.get().p.set(p.unbind());
        Ok(())
    }

    #[getter]
    #[frameless]
    fn _element<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.get().element.get(slf.as_any(), "_element")
    }

    #[setter(_element)]
    #[frameless]
    fn replace_element(&self, value: Py<PyAny>) {
        self.element.set(value);
    }

    #[getter]
    #[frameless]
    fn _p<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.get().p.get(slf.as_any(), "_p")
    }

    #[setter(_p)]
    #[frameless]
    fn replace_p(&self, value: Py<PyAny>) {
        self.p.set(value);
    }

    /// The element that defines the default run properties for runs in this paragraph.
    ///
    /// Causes the element to be added if not present.
    #[getter(_defRPr)]
    fn def_r_pr<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        ecall(&slf.getattr("_pPr")?, "get_or_add_defRPr")
    }

    /// Contains the properties for this paragraph.
    ///
    /// Causes the element to be added if not present.
    #[getter(_pPr)]
    fn p_pr_attr<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Self::p_pr(slf)
    }

    /// Add line break at end of this paragraph.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_line_break<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        kit::bind!("pptx.text.text._Paragraph.add_line_break", args, kwargs)?;
        slf.getattr("_p")?.call_method0("add_br")?;
        Ok(py.None().into_bound(py))
    }

    /// Return a new run appended to the runs in this paragraph.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_run<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!("pptx.text.text._Paragraph.add_run", args, kwargs)?;
        let r = slf.getattr("_p")?.call_method0("add_r")?;
        new_run(slf.py(), &r, slf.as_any())
    }

    /// Horizontal alignment of this paragraph.
    #[getter]
    fn alignment<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&Self::p_pr_overridable(slf)?, "algn")
    }

    #[setter]
    fn set_alignment(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&Self::p_pr_overridable(slf)?, "algn", value)
    }

    /// Remove all content from this paragraph.
    ///
    /// Paragraph properties are preserved. Content includes runs, line breaks, and fields.
    #[pyo3(signature = (*args, **kwargs))]
    fn clear<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!("pptx.text.text._Paragraph.clear", args, kwargs)?;
        paragraph_clear(slf.as_any())?;
        Ok(slf.clone().into_any())
    }

    /// |Font| object containing default character properties for the runs in this paragraph.
    #[getter]
    fn font<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        new_font(slf.py(), &slf.getattr("_defRPr")?)
    }

    /// Indentation level of this paragraph.
    #[getter]
    fn level<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&Self::p_pr_overridable(slf)?, "lvl")
    }

    #[setter]
    fn set_level(slf: &Bound<'_, Self>, level: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&Self::p_pr_overridable(slf)?, "lvl", level)
    }

    /// The space between baselines in successive lines of this paragraph.
    #[getter]
    fn line_spacing<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let p_pr = eget(&slf.getattr("_p")?, "pPr")?;
        if p_pr.is_none() {
            return Ok(py.None().into_bound(py));
        }
        p_pr.getattr("line_spacing")
    }

    #[setter]
    fn set_line_spacing(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        Self::p_pr(slf)?.setattr("line_spacing", value)
    }

    /// Sequence of runs in this paragraph.
    #[getter]
    fn runs<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let mut items = Vec::new();
        let lean = module_class(py, "rusty_pptx.text.text", "_Run")?.is(py.get_type::<Run>());
        if let (true, Some((loc, pin))) = (lean, slf.get().element.native_pin()) {
            let (loc, pins) = crate::element::read_pin_plain(py, &loc, &pin, |doc, n| {
                Ok(doc.pin_many_reuse(&core::r_lst(doc, n)?)?.into_vec())
            })?;
            for pin in pins {
                items.push(new_lean_run(py, &loc, pin, slf.as_any())?);
            }
            return tuple_of(py, items);
        }
        let element = slf.getattr("_element")?;
        if let (true, Some(el)) = (lean, ours(&element)) {
            let (loc, pins) = pinned_children(py, el.get(), core::r_lst)?;
            for pin in pins {
                items.push(new_lean_run(py, &loc, pin, slf.as_any())?);
            }
        } else {
            for r in eget(&element, "r_lst")?.try_iter()? {
                items.push(new_run(py, &r?, slf.as_any())?);
            }
        }
        tuple_of(py, items)
    }

    /// The spacing to appear between this paragraph and the subsequent paragraph.
    #[getter]
    fn space_after<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let p_pr = eget(&slf.getattr("_p")?, "pPr")?;
        if p_pr.is_none() {
            return Ok(py.None().into_bound(py));
        }
        p_pr.getattr("space_after")
    }

    #[setter]
    fn set_space_after(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        Self::p_pr(slf)?.setattr("space_after", value)
    }

    /// The spacing to appear between this paragraph and the prior paragraph.
    #[getter]
    fn space_before<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let p_pr = eget(&slf.getattr("_p")?, "pPr")?;
        if p_pr.is_none() {
            return Ok(py.None().into_bound(py));
        }
        p_pr.getattr("space_before")
    }

    #[setter]
    fn set_space_before(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        Self::p_pr(slf)?.setattr("space_before", value)
    }

    /// Text of paragraph as a single string.
    #[getter]
    fn text<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        if let Some((loc, pin)) = slf.get().element.native_pin() {
            let text = crate::element::read_pin_plain_value(py, &loc, &pin, core::paragraph_text)?;
            return Ok(PyString::new(py, &text).into_any());
        }
        let element = slf.getattr("_element")?;
        if let Some(el) = ours(&element) {
            let text = el.get().read_plain(py, core::paragraph_text)?;
            return Ok(PyString::new(py, &text).into_any());
        }
        let mut parts = Vec::new();
        for elm in element.getattr("content_children")?.try_iter()? {
            parts.push(elm?.getattr("text")?);
        }
        PyString::new(py, "").call_method1("join", (parts,))
    }

    #[setter]
    fn set_text(slf: &Bound<'_, Self>, text: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.call_method0("clear")?;
        slf.getattr("_element")?
            .call_method1("append_text", (text,))?;
        Ok(())
    }
}

// ------------------------------------------------------------------------------------ _Run

/// Text run object. Corresponds to `a:r` child element in a paragraph.
#[kit::pyclass(
    name = "_Run",
    module = "rusty_pptx.text.text",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Run {
    r: Cell,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.text.text._Run", gc)]
impl Run {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(Subshape::blank()).add_subclass(Run {
            written: crate::kit::gc::Written::new(),
            r: Cell::empty(),
        })
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [r, parent] = kit::bind!("pptx.text.text._Run.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_parent", parent)?;
        slf.get().r.set(r.unbind());
        Ok(())
    }

    #[getter]
    #[frameless]
    fn _r<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.get().r.get(slf.as_any(), "_r")
    }

    #[setter(_r)]
    #[frameless]
    fn replace_r(&self, value: Py<PyAny>) {
        self.r.set(value);
    }

    /// |Font| instance containing run-level character properties for the text in this run.
    #[getter]
    fn font<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let r_pr = ecall(&slf.getattr("_r")?, "get_or_add_rPr")?;
        new_font(slf.py(), &r_pr)
    }

    /// Read/write. A unicode string containing the text in this run.
    #[getter]
    fn text<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        if let Some((loc, pin)) = slf.get().r.native_pin() {
            let text = crate::element::read_pin_plain_value(py, &loc, &pin, core::run_text)?;
            return Ok(PyString::new(py, &text).into_any());
        }
        let r = slf.getattr("_r")?;
        match ours(&r) {
            Some(el) => {
                let text = el.get().read_plain(py, core::run_text)?;
                Ok(PyString::new(py, &text).into_any())
            }
            None => r.getattr("text"),
        }
    }

    #[setter]
    fn set_text(slf: &Bound<'_, Self>, text: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let r = slf.getattr("_r")?;
        match ours(&r) {
            Some(el) => {
                let payload = match str_of(text) {
                    Ok(Some(s)) => Ok(s),
                    Ok(None) => Err(pattern_error(text)),
                    Err(error) if error.is_instance_of::<PyUnicodeEncodeError>(py) => {
                        return r.setattr("text", text);
                    }
                    Err(error) => return Err(error),
                };
                el.get().write(py, move |doc, n| {
                    core::set_run_text(doc, n, &rusty_pptx_core::oxml::PyVal::Str(payload?))
                })
            }
            None => r.setattr("text", text),
        }
    }
}

/// `_Run.hyperlink`: a proxy for the `a:hlinkClick` of the run properties, made on demand.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.text.text._Run.hyperlink")]
#[pyo3(name = "hyperlink")]
fn run_hyperlink<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let r_pr = ecall(&slf.getattr("_r")?, "get_or_add_rPr")?;
    new_hyperlink(slf.py(), &r_pr, slf)
}

// ----------------------------------------------------------------------------------- Shape

/// `Shape.text_frame`: a TextFrame over the shape's `p:txBody`, which is added if absent.
pub(crate) fn shape_text_frame<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let sp = slf.getattr("_sp")?;
    if let Some(el) = ours(&sp)
        && let Some(tx_body) = crate::element::wrap_first(py, el.get(), core::existing_tx_body)?
    {
        return new_text_frame(py, &tx_body, slf);
    }
    let tx_body = ecall(&sp, "get_or_add_txBody")?;
    new_text_frame(py, &tx_body, slf)
}

/// `Shape.text`.
pub(crate) fn shape_text<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("text_frame")?.getattr("text")
}

pub(crate) fn shape_set_text(slf: &Bound<'_, PyAny>, text: &Bound<'_, PyAny>) -> PyResult<()> {
    slf.getattr("text_frame")?.setattr("text", text)
}

// --------------------------------------------------------------------------- fit_text

/// A name of `rusty_pptx.text.text`, looked up where upstream's code looks it up.
fn text_global<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    kit::source::resolve_global(&py.import("rusty_pptx.text.text")?, name)
}

/// `TextFrame.fit_text`, a Python function as upstream. What upstream does in private helpers is
/// done here, through the same module names and members, with their frames charged.
pub struct TextFrameFit;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.text.text.TextFrame", onto = TextFrame)]
impl TextFrameFit {
    /// Fit text-frame text entirely within bounds of its shape.
    ///
    /// Make the text in this text frame fit entirely within the bounds of its shape by setting
    /// word wrap on and applying the "best-fit" font size to all the text it contains.
    ///
    /// :attr:`TextFrame.auto_size` is set to :attr:`MSO_AUTO_SIZE.NONE`. The font size will not
    /// be set larger than `max_size` points. If the path to a matching TrueType font is provided
    /// as `font_file`, that font file will be used for the font metrics. If `font_file` is |None|,
    /// best efforts are made to locate a font file with matchhing `font_family`, `bold`, and
    /// `italic` installed on the current system (usually succeeds if the font is installed).
    ///
    fn fit_text<'py>(
        slf: &Bound<'py, PyAny>,
        font_family: &Bound<'py, PyAny>,
        max_size: &Bound<'py, PyAny>,
        bold: &Bound<'py, PyAny>,
        italic: &Bound<'py, PyAny>,
        font_file: &Bound<'py, PyAny>,
    ) -> PyResult<()> {
        // No-op when empty, as fit behaviour is not defined for that case.
        if slf.getattr("text")?.eq("")? {
            return Ok(());
        }
        let py = slf.py();
        let [read, ..] = deepest(py);
        Hops::begin().reach(py, read)?;
        let size = if own_helper(slf, "_best_fit_font_size")? {
            let mut frame = Hops::begin();
            frame.hop(py)?;
            best_size(slf, font_family, max_size, bold, italic, font_file)?
        } else {
            let given = (font_family, max_size, bold, italic, font_file);
            slf.call_method1("_best_fit_font_size", given)?
        };
        if own_helper(slf, "_apply_fit")? {
            let mut frame = Hops::begin();
            frame.hop(py)?;
            apply_fit(slf, font_family, &size, bold, italic)
        } else {
            let given = (font_family, size, bold, italic);
            slf.call_method1("_apply_fit", given).map(drop)
        }
    }

    /// Arrange text in this text frame to fit inside its extents.
    ///
    /// This is accomplished by setting auto size off, wrap on, and setting the font of all its
    /// text to `font_family`, `font_size`, `is_bold`, and `is_italic`.
    fn _apply_fit(
        slf: &Bound<'_, PyAny>,
        font_family: &Bound<'_, PyAny>,
        font_size: &Bound<'_, PyAny>,
        is_bold: &Bound<'_, PyAny>,
        is_italic: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        apply_fit(slf, font_family, font_size, is_bold, is_italic)
    }

    /// Return font-size in points that best fits text in this text-frame.
    ///
    /// The best-fit font size is the largest integer point size not greater than `max_size` that
    /// allows all the text in this text frame to fit inside its extents when rendered using the
    /// font described by `family`, `bold`, and `italic`. If `font_file` is specified, it is
    /// used to calculate the fit, whether or not it matches `family`, `bold`, and `italic`.
    fn _best_fit_font_size<'py>(
        slf: &Bound<'py, PyAny>,
        family: &Bound<'py, PyAny>,
        max_size: &Bound<'py, PyAny>,
        bold: &Bound<'py, PyAny>,
        italic: &Bound<'py, PyAny>,
        font_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        best_size(slf, family, max_size, bold, italic, font_file)
    }

    /// (cx, cy) 2-tuple representing the effective rendering area of this text-frame.
    ///
    /// Margins are taken into account.
    #[getter]
    fn _extents<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
        extents(slf)
    }

    /// Set the font properties of all the text in this text frame.
    fn _set_font(
        slf: &Bound<'_, PyAny>,
        family: &Bound<'_, PyAny>,
        size: &Bound<'_, PyAny>,
        bold: &Bound<'_, PyAny>,
        italic: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        set_fonts(slf, family, size, bold, italic)
    }
}

const HELPERS: [&str; 4] = ["_apply_fit", "_best_fit_font_size", "_extents", "_set_font"];
static OWN_HELPERS: PyOnceLock<[Py<PyAny>; 4]> = PyOnceLock::new();

/// Whether the helper `name` of this text frame is the one `TextFrame` was made with, which the
/// caller may then run without the call.
fn own_helper(slf: &Bound<'_, PyAny>, name: &str) -> PyResult<bool> {
    if let Some(own) = slf.getattr_opt("__dict__")?
        && own.contains(name)?
    {
        return Ok(false);
    }
    let found = slf.get_type().getattr(name)?;
    Ok(OWN_HELPERS.get(slf.py()).is_some_and(|originals| {
        HELPERS
            .iter()
            .zip(originals)
            .any(|(helper, original)| *helper == name && found.is(original))
    }))
}

/// How deep python-pptx goes, past what the native members spend, in `self.text` of a text
/// with a run, in `self._extents` of a text box and in the size setter of a font: fitted to its
/// lowest recursion limits, the XML it leaves and the re-entry counts on 3.9 to 3.14.
fn deepest(py: Python<'_>) -> [usize; 3] {
    match py.version_info().minor {
        ..11 => [12, 13, 14],
        11 => [12, 12, 11],
        _ => [8, 10, 0],
    }
}

/// The body of `self._best_fit_font_size(..)`; the caller charges its frame.
fn best_size<'py>(
    slf: &Bound<'py, PyAny>,
    family: &Bound<'py, PyAny>,
    max_size: &Bound<'py, PyAny>,
    bold: &Bound<'py, PyAny>,
    italic: &Bound<'py, PyAny>,
    font_file: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let font_file = if font_file.is_none() {
        text_global(py, "FontFiles")?
            .getattr("find")?
            .call1((family, bold, italic))?
    } else {
        font_file.clone()
    };
    let best_fit = text_global(py, "TextFitter")?.getattr("best_fit_font_size")?;
    let text = slf.getattr("text")?;
    let extents = if own_helper(slf, "_extents")? {
        let mut property = Hops::begin();
        property.hop(py)?;
        let [_, sizes, _] = deepest(py);
        property.reach(py, sizes)?;
        extents(slf)?.into_any()
    } else {
        slf.getattr("_extents")?
    };
    best_fit.call1((text, extents, max_size, font_file))
}

/// `self._extents`: the shape's size less the frame's margins.
fn extents<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
    let py = slf.py();
    let parent = slf.getattr("_parent")?;
    let length = |side: &str, near: &str, far: &str| {
        let class = text_global(py, "Length")?;
        let inside = parent
            .getattr(side)?
            .sub(slf.getattr(near)?)?
            .sub(slf.getattr(far)?)?;
        class.call1((inside,))
    };
    let width = length("width", "margin_left", "margin_right")?;
    let height = length("height", "margin_top", "margin_bottom")?;
    PyTuple::new(py, [width, height])
}

/// `element.name()`: core's engine, unless something was assigned under that name on the
/// element object, which upstream would call.
fn element_method<'py>(
    element: &Bound<'py, PyAny>,
    name: &'static str,
) -> PyResult<Bound<'py, PyAny>> {
    if let Some(own) = ours(element)
        && own.getattr("__dict__")?.cast::<PyDict>()?.contains(name)?
    {
        return element.getattr("__dict__")?.get_item(name)?.call0();
    }
    ecall(element, name)
}

/// The body of `self._apply_fit(..)`: auto size off, word wrap on, and the font of all the
/// text. The caller charges its frame.
fn apply_fit(
    slf: &Bound<'_, PyAny>,
    family: &Bound<'_, PyAny>,
    size: &Bound<'_, PyAny>,
    bold: &Bound<'_, PyAny>,
    italic: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = slf.py();
    let none = text_global(py, "MSO_AUTO_SIZE")?.getattr("NONE")?;
    slf.setattr("auto_size", none)?;
    slf.setattr("word_wrap", true)?;
    if own_helper(slf, "_set_font")? {
        let mut frame = Hops::begin();
        frame.hop(py)?;
        set_fonts(slf, family, size, bold, italic)
    } else {
        slf.call_method1("_set_font", (family, size, bold, italic))
            .map(drop)
    }
}

/// The body of `self._set_font(..)`; the caller charges its frame.
fn set_fonts(
    slf: &Bound<'_, PyAny>,
    family: &Bound<'_, PyAny>,
    size: &Bound<'_, PyAny>,
    bold: &Bound<'_, PyAny>,
    italic: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = slf.py();
    // The function upstream calls for each `a:rPr`.
    let mut frames = Hops::begin();
    frames.hop(py)?;
    let set_font = |r_pr: Bound<'_, PyAny>| -> PyResult<()> {
        let font = text_global(py, "Font")?.call1((r_pr,))?;
        let points = text_global(py, "Pt")?.call1((size,))?;
        font.setattr("name", family)?;
        let [.., size_setter] = deepest(py);
        Hops::begin().reach(py, size_setter)?;
        font.setattr("size", points)?;
        font.setattr("bold", bold)?;
        font.setattr("italic", italic)
    };
    let body = slf.getattr("_element")?;
    for p in eget(&body, "p_lst")?.try_iter()? {
        let p = p?;
        for child in p.getattr("content_children")?.try_iter()? {
            set_font(element_method(&child?, "get_or_add_rPr")?)?;
        }
        set_font(element_method(&p, "get_or_add_endParaRPr")?)?;
    }
    Ok(())
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register::<TextFrame>(m)?;
    kit::register::<Font>(m)?;
    kit::register::<Hyperlink>(m)?;
    kit::register::<Paragraph>(m)?;
    kit::register::<Run>(m)?;
    plain_name(&py.get_type::<TextFrame>())?;
    plain_name(&py.get_type::<Font>())?;
    plain_name(&py.get_type::<Hyperlink>())?;
    plain_name(&py.get_type::<Paragraph>())?;
    plain_name(&py.get_type::<Run>())?;
    kit::register_function_as(m, "_font_fill", font_fill_kit)?;
    kit::register_function_as(m, "_font_color", font_color_kit)?;
    kit::register_function_as(m, "_run_hyperlink", run_hyperlink_kit)?;
    kit::install::<TextFrameFit>(m)?;
    let class = py.get_type::<TextFrame>();
    let [a, b, c, d] = HELPERS.map(|name| class.getattr(name).map(Bound::unbind));
    // The module is registered once in a process.
    let _ = OWN_HELPERS.set(py, [a?, b?, c?, d?]);
    crate::text_fonts::as_compiled(&py.get_type::<TextFrame>().getattr("fit_text")?)
}
