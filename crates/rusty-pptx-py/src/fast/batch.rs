//! `rusty_pptx.fast.search` and the batch forms of `parse`, `to_json` and `extract_text`.
//!
//! The call classifies every source and reads every stream on the calling thread, in input
//! order. It then detaches once and hands the valid inputs to the shared scheduler, which opens
//! each deck with the lean reader on one inner worker, projects it to the result the call needs
//! and drops it. The outcomes are matched to their input ordinals when the call is attached
//! again.

use std::cell::RefCell;
use std::collections::HashSet;
use std::sync::{Arc, Condvar, Mutex, PoisonError};
use std::thread::ThreadId;
use std::time::Duration;

use pyo3::exceptions::{
    PyException, PyMemoryError, PyNotImplementedError, PyOverflowError, PyTypeError, PyValueError,
};
use pyo3::prelude::*;
use pyo3::types::{
    PyBool, PyByteArray, PyBytes, PyDict, PyInt, PyList, PyMemoryView, PyString, PyTuple,
};
use rusty_pptx_core::fast::model::DeckModel;
use rusty_pptx_core::fast::{HitModel, Matcher, PatternError, SlideTextModel, extract_text};
use rusty_pptx_core::opc::ZipMode;
use rusty_pptx_core::xml::{default_parse_workers, map_largest_first};

use super::{
    Deck, DeckJob, Extracted, Failure, Field, Get, Input, Materialise, Reader, classify, failure,
    indent_of, open_and_extract, parse_error, slide_texts, zip_mode_of,
};
use crate::kit;

// A match: the input it came from, the slide, the paragraph's address and the code-point range.
// `path` is the paragraph's FAST path; a notes paragraph's starts with -1.
fast_class!(
    no_gc Hit,
    "FastHit",
    {
        source: i64,
        slide_index: i64,
        slide_id: i64,
        path: Vec<i64>,
        start: i64,
        end: i64,
        text: String,
    },
    |s, _| format!(
        "<rusty_pptx.fast.Hit source={} slide={} {}..{}>",
        s.source, s.slide_index, s.start, s.end
    )
);

/// An input after the attached phase: ready for the detached one, or already failed.
enum Staged<'py> {
    Failed(PyErr),
    Ready { held: Held<'py>, zip: ZipMode },
}

/// What keeps an input's bytes alive while the call is detached.
enum Held<'py> {
    Path(std::path::PathBuf),
    Bytes(Bound<'py, PyBytes>),
    Owned(Vec<u8>),
}

/// An input the scheduler can take: Rust values only.
struct Job<'a> {
    ordinal: usize,
    input: Input<'a>,
    zip: ZipMode,
}

/// An exception that must end the call instead of filling one input's slot.
fn ends_the_call(py: Python<'_>, error: &PyErr) -> bool {
    !error.is_instance_of::<PyException>(py) || error.is_instance_of::<PyMemoryError>(py)
}

fn stage_one<'py>(item: &Bound<'py, PyAny>) -> PyResult<Staged<'py>> {
    let py = item.py();
    let staged = classify(item).and_then(|input| {
        let zip = zip_mode_of(py, &input)?;
        let held = match input {
            Input::Path(path) => Held::Path(path),
            Input::Borrowed(_) => Held::Bytes(item.clone().cast_into::<PyBytes>()?),
            Input::Owned(data) => Held::Owned(data),
        };
        Ok(Staged::Ready { held, zip })
    });
    match staged {
        Err(e) if ends_the_call(py, &e) => Err(e),
        Err(e) => Ok(Staged::Failed(e)),
        Ok(staged) => Ok(staged),
    }
}

/// `sources` as one iterable of inputs; a single input is a mistake the call names.
fn reject_single_source(sources: &Bound<'_, PyAny>) -> PyResult<()> {
    if sources.is_instance_of::<PyString>()
        || sources.is_instance_of::<PyBytes>()
        || sources.is_instance_of::<PyByteArray>()
        || sources.is_instance_of::<PyMemoryView>()
        || sources.hasattr("__fspath__")?
        || sources.hasattr("read")?
    {
        return Err(PyTypeError::new_err(
            "sources must be an iterable of paths, bytes or binary file objects, not a single one",
        ));
    }
    Ok(())
}

fn stage<'py>(sources: &Bound<'py, PyAny>) -> PyResult<Vec<Staged<'py>>> {
    reject_single_source(sources)?;
    let mut out = Vec::new();
    for item in sources.try_iter()? {
        out.push(stage_one(&item?)?);
    }
    Ok(out)
}

/// `workers` as a positive count, or the scheduler's default for `None`.
fn workers_of(workers: Option<&Bound<'_, PyAny>>) -> PyResult<usize> {
    let Some(workers) = workers.filter(|w| !w.is_none()) else {
        return Ok(default_parse_workers());
    };
    if workers.is_instance_of::<PyBool>() || !workers.is_instance_of::<PyInt>() {
        return Err(PyTypeError::new_err("workers must be an int or None"));
    }
    let not_positive = || PyValueError::new_err("workers must be at least 1");
    match workers.extract::<usize>() {
        Ok(0) => Err(not_positive()),
        Ok(n) => Ok(n),
        Err(e) if e.is_instance_of::<PyOverflowError>(workers.py()) => {
            let below_zero = workers
                .py()
                .get_type::<PyInt>()
                .call_method1("__lt__", (workers, 0))?;
            if below_zero.is_truthy()? {
                Err(not_positive())
            } else {
                Err(PyOverflowError::new_err("workers is too large"))
            }
        }
        Err(e) => Err(e),
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum OnError {
    Raise,
    Return,
}

fn on_error_of(on_error: &str) -> PyResult<OnError> {
    match on_error {
        "raise" => Ok(OnError::Raise),
        "return" => Ok(OnError::Return),
        _ => Err(PyValueError::new_err(
            "on_error must be \"raise\" or \"return\"",
        )),
    }
}

/// A test's view of the batches one thread makes: who projected a deck and how many did at
/// once. The first projections wait for `parties` of them, so an overlap that is possible
/// happens, and one that is not is given up on.
struct Probe {
    parties: usize,
    seen: Mutex<Seen>,
    arrived: Condvar,
}

#[derive(Default)]
struct Seen {
    threads: HashSet<ThreadId>,
    inner: usize,
    inside: usize,
    together: usize,
    gave_up: bool,
}

const RENDEZVOUS: Duration = Duration::from_secs(20);

thread_local! {
    static PROBE: RefCell<Option<Arc<Probe>>> = const { RefCell::new(None) };
}

impl Probe {
    fn seen(&self) -> std::sync::MutexGuard<'_, Seen> {
        self.seen.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn around<R>(&self, inner: usize, project: impl FnOnce() -> R) -> R {
        let mut seen = self.seen();
        seen.threads.insert(std::thread::current().id());
        seen.inner = seen.inner.max(inner);
        seen.inside += 1;
        seen.together = seen.together.max(seen.inside);
        self.arrived.notify_all();
        let (mut seen, wait) = self
            .arrived
            .wait_timeout_while(seen, RENDEZVOUS, |s| {
                s.together < self.parties && !s.gave_up
            })
            .unwrap_or_else(PoisonError::into_inner);
        if wait.timed_out() {
            seen.gave_up = true;
            self.arrived.notify_all();
        }
        drop(seen);
        let out = project();
        self.seen().inside -= 1;
        out
    }
}

type Outcome<R> = Result<R, PyErr>;

/// Reads every staged input into a result of `project`, on up to `workers` threads, with the GIL
/// released once for the whole batch. The outcomes are in input order.
fn dispatch<R: Send>(
    py: Python<'_>,
    staged: Vec<Staged<'_>>,
    workers: usize,
    project: impl Fn(DeckModel) -> R + Sync,
) -> Vec<Outcome<R>> {
    let mut outcomes: Vec<Option<Outcome<R>>> = (0..staged.len()).map(|_| None).collect();
    let mut jobs = Vec::new();
    for (ordinal, slot) in staged.iter().enumerate() {
        match slot {
            Staged::Failed(_) => {}
            Staged::Ready { held, zip } => {
                let input = match held {
                    Held::Path(path) => Input::Path(path.clone()),
                    Held::Bytes(bytes) => Input::Borrowed(bytes.as_bytes()),
                    Held::Owned(data) => Input::Borrowed(data),
                };
                jobs.push(Job {
                    ordinal,
                    input,
                    zip: *zip,
                });
            }
        }
    }
    if !jobs.is_empty() {
        let probe = PROBE.with(|p| p.borrow().clone());
        let done = py.detach(|| {
            let weights: Vec<usize> = jobs.iter().map(weight).collect();
            let at: Vec<usize> = (0..jobs.len()).collect();
            map_largest_first(
                &at,
                workers,
                2,
                |&i| weights[i],
                |&i| {
                    let job = &jobs[i];
                    let loaded = open_and_extract(
                        &job.input,
                        DeckJob::plain(false),
                        job.zip,
                        Reader::Lean,
                        Some(1),
                    );
                    loaded.map(|Extracted { model, threads, .. }| match &probe {
                        Some(probe) => probe.around(threads, || project(model)),
                        None => project(model),
                    })
                },
            )
        });
        for (job, result) in jobs.iter().zip(done) {
            outcomes[job.ordinal] = Some(result.map_err(|f: Failure| failure(py, f)));
        }
    }
    staged
        .into_iter()
        .zip(outcomes)
        .map(|(slot, outcome)| match (slot, outcome) {
            (Staged::Failed(e), _) => Err(e),
            (_, Some(outcome)) => outcome,
            (_, None) => unreachable!("every ready input has an outcome"),
        })
        .collect()
}

/// A file's size, best effort, or the buffer's length: the scheduler starts the big ones first.
fn weight(job: &Job<'_>) -> usize {
    match &job.input {
        Input::Path(path) => std::fs::metadata(path)
            .map_or(0, |meta| usize::try_from(meta.len()).unwrap_or(usize::MAX)),
        Input::Borrowed(data) => data.len(),
        Input::Owned(data) => data.len(),
    }
}

/// A slot's error as the `ParseError` a `return` call puts in the list.
fn as_parse_error(py: Python<'_>, error: PyErr) -> PyErr {
    let class = parse_error(py, String::new()).get_type(py);
    if error.is_instance(py, class.as_any()) {
        return error;
    }
    let message = error
        .value(py)
        .str()
        .map_or_else(|_| error.to_string(), |s| s.to_string());
    let wrapped = parse_error(py, message);
    wrapped.set_cause(py, Some(error));
    wrapped
}

/// One result per input, converted by `convert`; a failed input raises the lowest ordinal's
/// error or, with `on_error="return"`, takes its place in the list as a `ParseError`.
fn results<'py, R>(
    py: Python<'py>,
    outcomes: Vec<Outcome<R>>,
    on_error: OnError,
    mut convert: impl FnMut(R) -> PyResult<Py<PyAny>>,
) -> PyResult<Bound<'py, PyList>> {
    let mut out = Vec::with_capacity(outcomes.len());
    if on_error == OnError::Raise {
        for value in lowest_error_first(outcomes)? {
            out.push(convert(value)?);
        }
    } else {
        for outcome in outcomes {
            out.push(match outcome {
                Ok(value) => convert(value)?,
                Err(error) => as_parse_error(py, error).into_value(py).into_any(),
            });
        }
    }
    PyList::new(py, out)
}

fn pattern_error(error: PatternError) -> PyErr {
    match error {
        PatternError::RegexNotBuilt => PyNotImplementedError::new_err(error.to_string()),
        PatternError::Empty | PatternError::Invalid(_) => PyValueError::new_err(error.to_string()),
    }
}

/// `rusty_pptx.fast.search`: TODO(docs).
///
/// `ignore_case` lowercases by Rust's Unicode tables, not the interpreter's. TODO(docs).
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(
    name = "search",
    signature = (
        sources, pattern, *, regex=false, ignore_case=false, notes=true, include_hidden=true,
        workers=None
    )
)]
pub(crate) fn fast_search<'py>(
    sources: &Bound<'py, PyAny>,
    pattern: &str,
    regex: bool,
    ignore_case: bool,
    notes: bool,
    include_hidden: bool,
    workers: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyList>> {
    let py = sources.py();
    let matcher = Matcher::new(pattern, regex, ignore_case).map_err(pattern_error)?;
    let workers = workers_of(workers)?;
    let staged = stage(sources)?;
    let outcomes = dispatch(py, staged, workers, |model| {
        rusty_pptx_core::fast::search(&model, &matcher, notes, include_hidden)
    });
    let per_input = lowest_error_first(outcomes)?;
    let total = per_input.iter().map(Vec::len).sum();
    let mut hits = Vec::with_capacity(total);
    for (source, found) in per_input.into_iter().enumerate() {
        for HitModel {
            slide_index,
            slide_id,
            notes,
            path,
            start,
            end,
            text,
        } in found
        {
            let notes_step = notes.then_some(-1);
            let object = Hit {
                source: source as i64,
                slide_index,
                slide_id,
                path: notes_step
                    .into_iter()
                    .chain(path.into_iter().map(i64::from))
                    .collect(),
                start: start as i64,
                end: end as i64,
                text,
            };
            hits.push(kit::new(py, object)?);
        }
    }
    PyList::new(py, hits)
}

/// Every outcome's value, or the error of the lowest input ordinal.
fn lowest_error_first<R>(outcomes: Vec<Outcome<R>>) -> PyResult<Vec<R>> {
    outcomes.into_iter().collect()
}

/// `rusty_pptx.fast.parse_many`: TODO(docs).
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "parse_many", signature = (sources, *, workers=None, on_error="raise"))]
pub(crate) fn fast_parse_many<'py>(
    sources: &Bound<'py, PyAny>,
    workers: Option<&Bound<'py, PyAny>>,
    on_error: &str,
) -> PyResult<Bound<'py, PyList>> {
    let py = sources.py();
    let on_error = on_error_of(on_error)?;
    let workers = workers_of(workers)?;
    let staged = stage(sources)?;
    let outcomes = dispatch(py, staged, workers, |model| model);
    results(py, outcomes, on_error, |model| {
        let deck: Py<Deck> = Materialise::new(py).deck(model)?;
        Ok(deck.into_any())
    })
}

/// `rusty_pptx.fast.to_json_many`: TODO(docs).
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(
    name = "to_json_many",
    signature = (sources, *, indent=None, workers=None, on_error="raise")
)]
pub(crate) fn fast_to_json_many<'py>(
    sources: &Bound<'py, PyAny>,
    indent: Option<&Bound<'py, PyAny>>,
    workers: Option<&Bound<'py, PyAny>>,
    on_error: &str,
) -> PyResult<Bound<'py, PyList>> {
    let py = sources.py();
    let on_error = on_error_of(on_error)?;
    let indent = indent_of(indent)?;
    let workers = workers_of(workers)?;
    let staged = stage(sources)?;
    let outcomes = dispatch(py, staged, workers, |model| {
        let mut out = Vec::new();
        model.write_json_indented(&mut out, indent).map(|()| out)
    })
    .into_iter()
    .map(|outcome| outcome.and_then(|json| json.map_err(|e| failure(py, e.into()))))
    .collect();
    results(py, outcomes, on_error, |json| {
        Ok(PyBytes::new(py, &json).into_any().unbind())
    })
}

/// `rusty_pptx.fast.extract_text_many`: TODO(docs).
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(
    name = "extract_text_many",
    signature = (
        sources, *, notes=false, tables=true, include_hidden=true, workers=None, on_error="raise"
    )
)]
pub(crate) fn fast_extract_text_many<'py>(
    sources: &Bound<'py, PyAny>,
    notes: bool,
    tables: bool,
    include_hidden: bool,
    workers: Option<&Bound<'py, PyAny>>,
    on_error: &str,
) -> PyResult<Bound<'py, PyList>> {
    let py = sources.py();
    let on_error = on_error_of(on_error)?;
    let workers = workers_of(workers)?;
    let staged = stage(sources)?;
    let outcomes = dispatch(py, staged, workers, |model| {
        extract_text(&model, notes, tables, include_hidden)
    });
    results(py, outcomes, on_error, |records: Vec<SlideTextModel>| {
        Ok(slide_texts(py, records)?.into_any().unbind())
    })
}

/// Runs `call` and reports on the batches it made: see [`Probe`].
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_batch_probe", signature = (call, parties))]
pub(crate) fn fast_batch_probe(
    call: &Bound<'_, PyAny>,
    parties: &Bound<'_, PyAny>,
) -> PyResult<(usize, usize, usize)> {
    let probe = Arc::new(Probe {
        parties: parties.extract()?,
        seen: Mutex::default(),
        arrived: Condvar::new(),
    });
    let outer = PROBE.with(|p| p.replace(Some(probe.clone())));
    let done = call.call0();
    PROBE.with(|p| p.replace(outer));
    done?;
    let seen = probe.seen();
    Ok((seen.threads.len(), seen.inner, seen.together))
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Hit>(m)?;
    super::plain::<Hit>(m, "Hit")?;
    kit::register_function_as(m, "_fast_search", fast_search_kit)?;
    kit::register_function_as(m, "_fast_parse_many", fast_parse_many_kit)?;
    kit::register_function_as(m, "_fast_to_json_many", fast_to_json_many_kit)?;
    kit::register_function_as(m, "_fast_extract_text_many", fast_extract_text_many_kit)?;
    kit::register_function_as(m, "_fast_batch_probe", fast_batch_probe_kit)?;
    Ok(())
}
