//! `rusty_pptx.fast.diff`: what changed between two decks, as frozen objects.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};
use rusty_pptx_core::fast::diff::{
    Addr, DeckDiffModel, FieldChange, Key, ShapeChange as ShapeChangeModel, SlideMatch,
    SlideRef as SlideRefModel, TextChange as TextChangeModel, TextSpan as TextSpanModel, Value,
    compare,
};

use super::{
    DeckJob, Failure, Field, Get, Reader, classify, failure, open_and_extract, plain, zip_mode_of,
};
use crate::kit;

fn count(items: &Py<PyTuple>, py: Python<'_>) -> usize {
    items.bind(py).len()
}

// TODO(docs): final wording of the class docstrings.
fast_class!(
    DeckDiff,
    "FastDeckDiff",
    {
        added_slides: Py<PyTuple>,
        removed_slides: Py<PyTuple>,
        moved_slides: Py<PyTuple>,
        shape_changes: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.DeckDiff added={} removed={} moved={} shape_changes={}>",
        count(&s.added_slides, py),
        count(&s.removed_slides, py),
        count(&s.moved_slides, py),
        count(&s.shape_changes, py)
    )
);

fast_class!(
    no_gc SlideRef,
    "FastSlideRef",
    {
        index: i64,
        slide_id: i64,
    },
    |s, _| format!(
        "<rusty_pptx.fast.SlideRef index={} slide_id={}>",
        s.index, s.slide_id
    )
);

fast_class!(
    SlideMove,
    "FastSlideMove",
    {
        before: Py<SlideRef>,
        after: Py<SlideRef>,
    },
    |s, _| format!(
        "<rusty_pptx.fast.SlideMove {} -> {}>",
        s.before.get().index,
        s.after.get().index
    )
);

fast_class!(
    ShapeChange,
    "FastShapeChange",
    {
        kind: Py<PyString>,
        before_shape_id: Option<i64>,
        after_shape_id: Option<i64>,
        before_name: Option<Py<PyString>>,
        after_name: Option<Py<PyString>>,
        fields: Py<PyTuple>,
        text_changes: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.ShapeChange {} fields={} text_changes={}>",
        s.kind.bind(py),
        count(&s.fields, py),
        count(&s.text_changes, py)
    )
);

fast_class!(
    TextChange,
    "FastTextChange",
    {
        cell: Option<Py<PyTuple>>,
        before_present: bool,
        after_present: bool,
        coarse: bool,
        spans: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.TextChange spans={} coarse={}>",
        count(&s.spans, py),
        s.coarse
    )
);

fast_class!(
    TextSpan,
    "FastTextSpan",
    {
        before_start: i64,
        before_end: i64,
        after_start: i64,
        after_end: i64,
        before_text: Py<PyString>,
        after_text: Py<PyString>,
    },
    |s, _| format!(
        "<rusty_pptx.fast.TextSpan {}..{} -> {}..{}>",
        s.before_start, s.before_end, s.after_start, s.after_end
    )
);

fn text(py: Python<'_>, text: &str) -> Py<PyString> {
    PyString::new(py, text).unbind()
}

fn offset(n: usize) -> i64 {
    i64::try_from(n).unwrap_or(i64::MAX)
}

fn items<T: pyo3::PyTypeInfo>(py: Python<'_>, items: Vec<Py<T>>) -> PyResult<Py<PyTuple>> {
    Ok(PyTuple::new(py, items)?.unbind())
}

fn slide_ref(py: Python<'_>, r: SlideRefModel) -> PyResult<Py<SlideRef>> {
    let object = SlideRef {
        index: r.index,
        slide_id: r.slide_id,
    };
    Ok(kit::new(py, object)?.unbind())
}

fn addr<'py>(py: Python<'py>, a: Option<&Addr>) -> PyResult<Bound<'py, PyAny>> {
    let Some(a) = a else {
        return Ok(py.None().into_bound(py));
    };
    let path = PyTuple::new(py, a.path.iter().copied())?;
    Ok(PyTuple::new(
        py,
        [
            a.slide_index.into_pyobject(py)?.into_any(),
            a.slide_id.into_pyobject(py)?.into_any(),
            path.into_any(),
        ],
    )?
    .into_any())
}

fn key<'py>(py: Python<'py>, k: &Key) -> PyResult<Bound<'py, PyAny>> {
    Ok(PyTuple::new(
        py,
        [addr(py, k.before.as_ref())?, addr(py, k.after.as_ref())?],
    )?
    .into_any())
}

fn value<'py>(py: Python<'py>, v: &Value) -> PyResult<Bound<'py, PyAny>> {
    Ok(match v {
        Value::None => py.None().into_bound(py),
        Value::Int(i) => i.into_pyobject(py)?.into_any(),
        Value::Float(f) => f.into_pyobject(py)?.into_any(),
        Value::Str(s) => PyString::new(py, s).into_any(),
    })
}

fn field<'py>(py: Python<'py>, f: &FieldChange) -> PyResult<Bound<'py, PyAny>> {
    Ok(PyTuple::new(
        py,
        [
            PyString::new(py, f.name).into_any(),
            value(py, &f.before)?,
            value(py, &f.after)?,
        ],
    )?
    .into_any())
}

fn span(py: Python<'_>, s: TextSpanModel) -> PyResult<Py<TextSpan>> {
    let object = TextSpan {
        before_start: offset(s.before_start),
        before_end: offset(s.before_end),
        after_start: offset(s.after_start),
        after_end: offset(s.after_end),
        before_text: text(py, &s.before_text),
        after_text: text(py, &s.after_text),
    };
    Ok(kit::new(py, object)?.unbind())
}

fn text_change(py: Python<'_>, c: TextChangeModel) -> PyResult<Py<TextChange>> {
    let cell = c
        .cell
        .map(|(row, col)| PyTuple::new(py, [offset(row), offset(col)]).map(Bound::unbind))
        .transpose()?;
    let spans = c
        .spans
        .into_iter()
        .map(|s| span(py, s))
        .collect::<PyResult<Vec<_>>>()?;
    let object = TextChange {
        cell,
        before_present: c.before_present,
        after_present: c.after_present,
        coarse: c.coarse,
        spans: items(py, spans)?,
    };
    Ok(kit::new(py, object)?.unbind())
}

fn shape_change(py: Python<'_>, c: ShapeChangeModel) -> PyResult<Py<ShapeChange>> {
    let fields = c
        .fields
        .iter()
        .map(|f| field(py, f))
        .collect::<PyResult<Vec<_>>>()?;
    let changes = c
        .text_changes
        .into_iter()
        .map(|t| text_change(py, t))
        .collect::<PyResult<Vec<_>>>()?;
    let object = ShapeChange {
        kind: text(py, c.kind.as_str()),
        before_shape_id: c.before_shape_id,
        after_shape_id: c.after_shape_id,
        before_name: c.before_name.as_deref().map(|n| text(py, n)),
        after_name: c.after_name.as_deref().map(|n| text(py, n)),
        fields: PyTuple::new(py, fields)?.unbind(),
        text_changes: items(py, changes)?,
    };
    Ok(kit::new(py, object)?.unbind())
}

fn deck_diff(py: Python<'_>, diff: DeckDiffModel) -> PyResult<Py<DeckDiff>> {
    let refs = |list: Vec<SlideRefModel>| -> PyResult<Py<PyTuple>> {
        let made = list
            .into_iter()
            .map(|r| slide_ref(py, r))
            .collect::<PyResult<Vec<_>>>()?;
        items(py, made)
    };
    let mut moves = Vec::with_capacity(diff.moved_slides.len());
    for m in diff.moved_slides {
        let object = SlideMove {
            before: slide_ref(py, m.before)?,
            after: slide_ref(py, m.after)?,
        };
        moves.push(kit::new(py, object)?.unbind());
    }
    let mut changes = Vec::with_capacity(diff.shape_changes.len());
    for (k, c) in diff.shape_changes {
        let entry = [key(py, &k)?, shape_change(py, c)?.into_bound(py).into_any()];
        changes.push(PyTuple::new(py, entry)?);
    }
    let object = DeckDiff {
        added_slides: refs(diff.added_slides)?,
        removed_slides: refs(diff.removed_slides)?,
        moved_slides: items(py, moves)?,
        shape_changes: PyTuple::new(py, changes)?.unbind(),
    };
    Ok(kit::new(py, object)?.unbind())
}

fn slide_match(by: &str) -> PyResult<SlideMatch> {
    match by {
        "slide_id" => Ok(SlideMatch::SlideId),
        "index" => Ok(SlideMatch::Index),
        other => Err(PyValueError::new_err(format!(
            "by must be 'slide_id' or 'index', not {other:?}"
        ))),
    }
}

/// TODO(docs): final wording. What changed between the decks `a` and `b`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "diff", signature = (a, b, *, by="slide_id"))]
pub(crate) fn fast_diff(
    a: &Bound<'_, PyAny>,
    b: &Bound<'_, PyAny>,
    by: &str,
) -> PyResult<Py<DeckDiff>> {
    let py = a.py();
    let by = slide_match(by)?;
    let input_a = classify(a)?;
    let zip_a = zip_mode_of(py, &input_a)?;
    let input_b = classify(b)?;
    let zip_b = zip_mode_of(py, &input_b)?;
    let outcome = py.detach(|| -> Result<DeckDiffModel, Failure> {
        let first = open_and_extract(&input_a, DeckJob::plain(false), zip_a, Reader::Lean, None)?;
        let second = open_and_extract(&input_b, DeckJob::plain(false), zip_b, Reader::Lean, None)?;
        Ok(compare(&first.model, &second.model, by))
    });
    match outcome {
        Ok(diff) => deck_diff(py, diff),
        Err(error) => Err(failure(py, error)),
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    macro_rules! classes {
        ($($rust:ident => $name:literal),* $(,)?) => {$(
            kit::register::<$rust>(m)?;
            plain::<$rust>(m, $name)?;
        )*};
    }
    classes!(
        DeckDiff => "DeckDiff",
        SlideRef => "SlideRef",
        SlideMove => "SlideMove",
        ShapeChange => "ShapeChange",
        TextChange => "TextChange",
        TextSpan => "TextSpan",
    );
    kit::register_function_as(m, "_fast_diff", fast_diff_kit)?;
    Ok(())
}
