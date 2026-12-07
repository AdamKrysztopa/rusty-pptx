//! `fast.replace_text` and `fast.set_core_properties`: path-to-path edits that rewrite only the
//! members that change.

use std::convert::Infallible;
use std::fs::{File, OpenOptions};
use std::io::BufWriter;
use std::path::{Path, PathBuf};
use std::time::Instant;

use pyo3::exceptions::{PyKeyError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyDict, PyInt, PyString, PyTuple};
use rusty_pptx_core::coreprops::{self, Stamp, Text};
use rusty_pptx_core::error::Error;
use rusty_pptx_core::fast::FastError;
use rusty_pptx_core::fast::edit::{
    Cached, EditError, Literal, Matcher, Plan, Report, Request, Scope, plan_replace, write_plan,
};
use rusty_pptx_core::fast::edit_props::{Prop, plan_props, utc_now};
use rusty_pptx_core::opc::zipio::ZipArchive;
use rusty_pptx_core::opc::{Seek, ZipMode};

use super::{Field, Get, Input, classify, directory_error, os_error_for, parse_error};
use crate::kit;
use crate::zipmode::zip_mode;

const SINK_BUFFER: usize = 1 << 20;

fast_class!(
    ReplaceReport,
    "FastReplaceReport",
    {
        replacements: i64,
        per_slide_counts: Py<PyTuple>,
        addresses_touched: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.ReplaceReport replacements={} slides={}>",
        s.replacements,
        s.per_slide_counts.bind(py).len()
    )
);

fn nanos(since: Instant) -> u64 {
    u64::try_from(since.elapsed().as_nanos()).unwrap_or(u64::MAX)
}

pub(super) enum Fail {
    Os { error: std::io::Error, path: String },
    Directory(String),
    Parse(String),
    Value(String),
    Key { key: String, location: String },
    Type(String),
    Py(PyErr),
}

trait IntoFail {
    fn into_fail(self) -> Fail;
}

impl IntoFail for Infallible {
    fn into_fail(self) -> Fail {
        match self {}
    }
}

impl IntoFail for PyErr {
    fn into_fail(self) -> Fail {
        Fail::Py(self)
    }
}

pub(super) fn core_fail(error: Error, path: &str) -> Fail {
    match error {
        Error::Io(error) => Fail::Os {
            error,
            path: path.to_owned(),
        },
        Error::Memory => Fail::Parse("the archive is over a limit".to_owned()),
        other => Fail::Parse(other.to_string()),
    }
}

pub(super) fn fast_fail(error: FastError, path: &str) -> Fail {
    match error {
        FastError::Core(error) => core_fail(error, path),
        other => Fail::Parse(other.to_string()),
    }
}

fn edit_fail<E: IntoFail>(error: EditError<E>, path: &str) -> Fail {
    match error {
        EditError::Matcher(e) => e.into_fail(),
        EditError::ZeroWidth => Fail::Value(
            "a pattern matched the empty string; a pattern must match at least one character"
                .to_owned(),
        ),
        EditError::Fast(e) => fast_fail(e, path),
    }
}

pub(super) fn raise(py: Python<'_>, fail: Fail) -> PyErr {
    match fail {
        Fail::Os { error, path } => os_error_for(&error, Some(&path)),
        Fail::Directory(path) => directory_error(path),
        Fail::Parse(message) => parse_error(py, message),
        Fail::Value(message) => PyValueError::new_err(message),
        Fail::Key { key, location } => PyKeyError::new_err((key, location)),
        Fail::Type(message) => PyTypeError::new_err(message),
        Fail::Py(error) => error,
    }
}

/// An archive over whatever `input` is, and the name its failures are reported under.
pub(super) fn with_archive<T>(
    input: Input<'_>,
    zip: ZipMode,
    body: impl FnOnce(&ZipArchive<'_>) -> Result<T, Fail>,
) -> Result<T, Fail> {
    match input {
        Input::Path(path) => {
            let shown = path.to_string_lossy().into_owned();
            let os = |error| Fail::Os {
                error,
                path: shown.clone(),
            };
            if std::fs::metadata(&path).map_err(os)?.is_dir() {
                return Err(Fail::Directory(shown));
            }
            let file = File::open(&path).map_err(os)?;
            let archive = ZipArchive::with_file_hook(&file, zip, &mut |_| Ok(()))
                .map_err(|e| core_fail(e, &shown))?;
            body(&archive)
        }
        Input::Borrowed(data) => {
            body(&ZipArchive::with_mode(data, zip).map_err(|e| core_fail(e, ""))?)
        }
        Input::Owned(data) => {
            body(&ZipArchive::with_mode(&data, zip).map_err(|e| core_fail(e, ""))?)
        }
    }
}

/// Write `plan` to a new file at `dst`; a file this call created is removed on failure.
pub(super) fn save(archive: &ZipArchive<'_>, plan: &Plan, dst: &Path) -> Result<(), Fail> {
    let shown = dst.to_string_lossy().into_owned();
    let sink = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(dst)
        .map_err(|error| Fail::Os {
            error,
            path: shown.clone(),
        })?;
    let written = write_plan(archive, plan, BufWriter::with_capacity(SINK_BUFFER, sink))
        .and_then(|sink| sink.into_inner().map_err(|e| Error::Io(e.into_error())));
    if let Err(error) = written {
        let _ = std::fs::remove_file(dst);
        return Err(core_fail(error, &shown));
    }
    Ok(())
}

// ------------------------------------------------------------------------------ regex matching

/// Byte offsets of the code points of a segment, for a pattern that counts in code points.
enum Offsets {
    Ascii,
    Chars(Vec<usize>),
}

impl Offsets {
    fn new(text: &str) -> Offsets {
        if text.is_ascii() {
            return Offsets::Ascii;
        }
        let mut at: Vec<usize> = text.char_indices().map(|(i, _)| i).collect();
        at.push(text.len());
        Offsets::Chars(at)
    }

    fn char_of(&self, byte: usize) -> usize {
        match self {
            Offsets::Ascii => byte,
            Offsets::Chars(at) => at.binary_search(&byte).unwrap_or_else(|i| i),
        }
    }

    fn byte_of(&self, char: usize) -> usize {
        match self {
            Offsets::Ascii => char,
            Offsets::Chars(at) => at[char.min(at.len() - 1)],
        }
    }
}

struct Regex {
    patterns: Vec<Py<PyAny>>,
    segment: Option<(Py<PyString>, Offsets)>,
}

impl Matcher for Regex {
    type Error = PyErr;

    fn keys(&self) -> usize {
        self.patterns.len()
    }

    fn reset(&mut self) {
        self.segment = None;
    }

    fn find(
        &mut self,
        key: usize,
        text: &str,
        from: usize,
    ) -> Result<Option<(usize, usize)>, PyErr> {
        Python::attach(|py| {
            let (string, offsets) = self
                .segment
                .get_or_insert_with(|| (PyString::new(py, text).unbind(), Offsets::new(text)));
            let found = self.patterns[key]
                .bind(py)
                .call_method1("search", (string.bind(py), offsets.char_of(from)))?;
            if found.is_none() {
                return Ok(None);
            }
            let start: usize = found.call_method0("start")?.extract()?;
            let end: usize = found.call_method0("end")?.extract()?;
            Ok(Some((offsets.byte_of(start), offsets.byte_of(end))))
        })
    }
}

fn compile(py: Python<'_>, keys: &[String], match_case: bool) -> PyResult<Vec<Py<PyAny>>> {
    keys.iter()
        .map(|key| {
            let source = if match_case {
                key.clone()
            } else {
                format!("(?i){key}")
            };
            py.import("re")?
                .call_method1("compile", (source,))
                .map(Bound::unbind)
                .map_err(|e| PyValueError::new_err(format!("invalid pattern {key:?}: {e}")))
        })
        .collect()
}

// ------------------------------------------------------------------------------ arguments

static MAPPING: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

pub(super) fn mapping_class(py: Python<'_>) -> PyResult<&Bound<'_, PyAny>> {
    MAPPING.import(py, "collections.abc", "Mapping")
}

fn pairs(mapping: &Bound<'_, PyAny>) -> PyResult<(Vec<String>, Vec<String>)> {
    let py = mapping.py();
    if !mapping.is_instance(mapping_class(py)?)? {
        return Err(PyTypeError::new_err(
            "mapping must be a Mapping of str to str",
        ));
    }
    let (mut keys, mut values) = (Vec::new(), Vec::new());
    for item in mapping.call_method0("items")?.try_iter()? {
        let (key, value): (Bound<'_, PyAny>, Bound<'_, PyAny>) = item?.extract()?;
        let (Ok(key), Ok(value)) = (key.cast::<PyString>(), value.cast::<PyString>()) else {
            return Err(PyTypeError::new_err("mapping keys and values must be str"));
        };
        let key = key.to_cow()?;
        if key.is_empty() {
            return Err(PyValueError::new_err("mapping keys must not be empty"));
        }
        keys.push(key.into_owned());
        values.push(value.to_cow()?.into_owned());
    }
    Ok((keys, values))
}

fn scope_of(scope: &str) -> PyResult<Scope> {
    match scope {
        "all" => Ok(Scope::All),
        "slides" => Ok(Scope::Slides),
        "notes" => Ok(Scope::Notes),
        other => Err(PyValueError::new_err(format!(
            "scope must be 'all', 'slides' or 'notes', got {other:?}"
        ))),
    }
}

pub(super) fn destination(dst: &Bound<'_, PyAny>) -> PyResult<PathBuf> {
    if !(dst.is_instance_of::<PyString>() || dst.hasattr("__fspath__")?) {
        return Err(PyTypeError::new_err("dst must be a str or an os.PathLike"));
    }
    let path: PathBuf = dst.extract()?;
    if path.as_os_str().as_encoded_bytes().contains(&0) {
        return Err(PyValueError::new_err("embedded null byte"));
    }
    Ok(path)
}

fn report_object(py: Python<'_>, report: Report) -> PyResult<Py<ReplaceReport>> {
    let counts = PyTuple::new(py, report.per_slide_counts.iter().map(|&n| n as i64))?;
    let mut addresses = Vec::with_capacity(report.addresses.len());
    for a in &report.addresses {
        let path = PyTuple::new(py, a.path.iter().copied())?;
        addresses.push(PyTuple::new(
            py,
            [
                a.slide_index.into_pyobject(py)?.into_any(),
                a.slide_id.into_pyobject(py)?.into_any(),
                PyString::new(py, &a.partname).into_any(),
                path.into_any(),
            ],
        )?);
    }
    let object = ReplaceReport {
        replacements: report.replacements as i64,
        per_slide_counts: counts.unbind(),
        addresses_touched: PyTuple::new(py, addresses)?.unbind(),
    };
    Ok(kit::new(py, object)?.unbind())
}

// ------------------------------------------------------------------------------ replace_text

struct Done {
    report: Report,
    replace_ns: u64,
    save_ns: u64,
}

fn replace<M: Matcher>(
    archive: &ZipArchive<'_>,
    request: &Request<'_>,
    matcher: &mut M,
    dst: &Path,
    src_path: &str,
) -> Result<Done, Fail>
where
    M::Error: IntoFail,
{
    let planning = Instant::now();
    let plan = plan_replace(archive, request, matcher).map_err(|e| edit_fail(e, src_path))?;
    let replace_ns = nanos(planning);
    let saving = Instant::now();
    save(archive, &plan, dst)?;
    Ok(Done {
        report: plan.report,
        replace_ns,
        save_ns: nanos(saving),
    })
}

fn replace_text_impl(
    src: &Bound<'_, PyAny>,
    dst: &Bound<'_, PyAny>,
    mapping: &Bound<'_, PyAny>,
    regex: bool,
    match_case: bool,
    scope: &str,
) -> PyResult<(Py<ReplaceReport>, [u64; 3])> {
    let py = src.py();
    let started = Instant::now();
    let scope = scope_of(scope)?;
    let (keys, values) = pairs(mapping)?;
    let patterns = if regex {
        Some(compile(py, &keys, match_case)?)
    } else {
        None
    };
    let dst = destination(dst)?;
    let input = classify(src)?;
    let (seek, src_path) = match &input {
        Input::Path(path) => (Seek::File, path.to_string_lossy().into_owned()),
        _ => (Seek::Memory, String::new()),
    };
    let zip = zip_mode(py, seek)?;
    let request = Request {
        scope,
        replacements: &values,
    };
    let outcome = py.detach(|| {
        with_archive(input, zip, |archive| {
            let opened = nanos(started);
            let done = match patterns {
                Some(patterns) => {
                    let mut matcher = Cached::new(Regex {
                        patterns,
                        segment: None,
                    });
                    replace(archive, &request, &mut matcher, &dst, &src_path)
                }
                None => {
                    let mut matcher = Literal::new(&keys, match_case);
                    replace(archive, &request, &mut matcher, &dst, &src_path)
                }
            }?;
            Ok((done, opened))
        })
    });
    let (done, opened) = outcome.map_err(|fail| raise(py, fail))?;
    let report = report_object(py, done.report)?;
    Ok((report, [opened, done.replace_ns, done.save_ns]))
}

/// `rusty_pptx.fast.replace_text`. TODO(docs): docstring.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(
    name = "replace_text",
    signature = (src, dst, mapping, *, regex=false, match_case=true, scope="all")
)]
pub(crate) fn fast_replace_text(
    src: &Bound<'_, PyAny>,
    dst: &Bound<'_, PyAny>,
    mapping: &Bound<'_, PyAny>,
    regex: bool,
    match_case: bool,
    scope: &str,
) -> PyResult<Py<ReplaceReport>> {
    replace_text_impl(src, dst, mapping, regex, match_case, scope).map(|(report, _)| report)
}

/// `replace_text` and the nanoseconds its open, replace and save phases took.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(
    name = "_fast_replace_text_timed",
    signature = (src, dst, mapping, *, regex=false, match_case=true, scope="all")
)]
pub(crate) fn fast_replace_text_timed<'py>(
    src: &Bound<'py, PyAny>,
    dst: &Bound<'py, PyAny>,
    mapping: &Bound<'py, PyAny>,
    regex: bool,
    match_case: bool,
    scope: &str,
) -> PyResult<Bound<'py, PyTuple>> {
    let py = src.py();
    let (report, phases) = replace_text_impl(src, dst, mapping, regex, match_case, scope)?;
    let phases = PyTuple::new(py, phases)?;
    PyTuple::new(py, [report.into_bound(py).into_any(), phases.into_any()])
}

// ------------------------------------------------------------------------------ properties

fn text_property(name: &str) -> Option<Text> {
    Some(match name {
        "title" => Text::Title,
        "subject" => Text::Subject,
        "author" => Text::Author,
        "keywords" => Text::Keywords,
        "comments" => Text::Comments,
        "category" => Text::Category,
        "last_modified_by" => Text::LastModifiedBy,
        "content_status" => Text::ContentStatus,
        "identifier" => Text::Identifier,
        "language" => Text::Language,
        "version" => Text::Version,
        _ => return None,
    })
}

fn stamp_property(name: &str) -> Option<Stamp> {
    Some(match name {
        "created" => Stamp::Created,
        "modified" => Stamp::Modified,
        "last_printed" => Stamp::LastPrinted,
        _ => return None,
    })
}

const STRFTIME: &str = "%Y-%m-%dT%H:%M:%SZ";

fn prop_of(name: &str, value: &Bound<'_, PyAny>) -> PyResult<Prop> {
    let py = value.py();
    if let Some(which) = text_property(name) {
        let text = value.str()?;
        let text = text.to_cow()?;
        if text.chars().count() > coreprops::TEXT_LIMIT {
            return Err(PyValueError::new_err(coreprops::limit_message(&text)));
        }
        coreprops::check_text(&text).map_err(|e| PyValueError::new_err(e.to_string()))?;
        return Ok(Prop::Text(which, text.into_owned()));
    }
    if let Some(which) = stamp_property(name) {
        let datetime = py.import("datetime")?.getattr("datetime")?;
        if !value.is_instance(&datetime)? {
            return Err(PyTypeError::new_err(format!(
                "{name} must be a datetime.datetime"
            )));
        }
        let formatted = value.call_method1("strftime", (STRFTIME,))?;
        return Ok(Prop::Stamp(which, formatted.str()?.to_cow()?.into_owned()));
    }
    if name == "revision" {
        if value.is_instance_of::<PyBool>() || !value.is_instance_of::<PyInt>() {
            return Err(PyTypeError::new_err("revision must be an int"));
        }
        if value.lt(1)? {
            return Err(PyValueError::new_err(
                "revision property requires positive int",
            ));
        }
        return Ok(Prop::Revision(value.str()?.to_cow()?.into_owned()));
    }
    Err(PyTypeError::new_err(format!(
        "set_core_properties() got an unexpected keyword argument {name:?}"
    )))
}

/// `rusty_pptx.fast.set_core_properties`. TODO(docs): docstring.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "set_core_properties", signature = (src, dst, **props))]
pub(crate) fn fast_set_core_properties(
    src: &Bound<'_, PyAny>,
    dst: &Bound<'_, PyAny>,
    props: Option<&Bound<'_, PyDict>>,
) -> PyResult<()> {
    let py = src.py();
    let mut wanted = Vec::new();
    if let Some(props) = props {
        for (name, value) in props.iter() {
            wanted.push(prop_of(&name.cast::<PyString>()?.to_cow()?, &value)?);
        }
    }
    let dst = destination(dst)?;
    let input = classify(src)?;
    let (seek, src_path) = match &input {
        Input::Path(path) => (Seek::File, path.to_string_lossy().into_owned()),
        _ => (Seek::Memory, String::new()),
    };
    let zip = zip_mode(py, seek)?;
    let now = utc_now();
    py.detach(|| {
        with_archive(input, zip, |archive| {
            let plan = plan_props(archive, &wanted, &now).map_err(|e| fast_fail(e, &src_path))?;
            save(archive, &plan, &dst)
        })
    })
    .map_err(|fail| raise(py, fail))
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<ReplaceReport>(m)?;
    super::plain::<ReplaceReport>(m, "ReplaceReport")?;
    kit::register_function_as(m, "_fast_replace_text", fast_replace_text_kit)?;
    kit::register_function_as(m, "_fast_replace_text_timed", fast_replace_text_timed_kit)?;
    kit::register_function_as(m, "_fast_set_core_properties", fast_set_core_properties_kit)
}
