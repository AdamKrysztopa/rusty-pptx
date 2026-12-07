//! `rusty_pptx.fast.select_slides`, `split` and `merge`: path-to-path slide operations written
//! through the ZIP passthrough writer.

use std::ffi::OsString;
use std::fs::{File, OpenOptions};
use std::io::BufWriter;
use std::path::{Path, PathBuf};

use pyo3::exceptions::{PyIndexError, PyOverflowError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyString, PyTuple};
use rusty_pptx_core::fast::slides::{
    LinkDrop, MergeInput, MergeSet, SelectOutcome, SlideError, SlideSet,
};
use rusty_pptx_core::opc::zipio::ZipArchive;
use rusty_pptx_core::opc::{Seek, ZipMode};

use super::{Field, Get, directory_error, os_error_at, parse_error, plain, quoted};
use crate::kit;
use crate::zipmode::zip_mode;

const SINK_BUFFER: usize = 1 << 20;
const MIN_NAME_DIGITS: usize = 4;

fast_class!(
    SelectReport,
    "FastSelectReport",
    {
        dst: Py<PyString>,
        indices: Py<PyTuple>,
        slide_ids: Py<PyTuple>,
        dropped_links: Py<PyTuple>,
        omitted_metadata: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.SelectReport {} slides={}>",
        quoted(&s.dst, py),
        s.slide_ids.bind(py).len()
    )
);

fast_class!(
    SplitReport,
    "FastSplitReport",
    {
        outputs: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.SplitReport outputs={}>",
        s.outputs.bind(py).len()
    )
);

fast_class!(
    MergeReport,
    "FastMergeReport",
    {
        dst: Py<PyString>,
        source_slide_counts: Py<PyTuple>,
        slide_count: i64,
        masters_reused: i64,
        layouts_reused: i64,
        dropped_links: Py<PyTuple>,
        omitted_metadata: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.MergeReport {} slides={}>",
        quoted(&s.dst, py),
        s.slide_count
    )
);

enum Failure {
    Os {
        error: std::io::Error,
        path: Option<PathBuf>,
    },
    Directory(PathBuf),
    Slide(SlideError),
}

impl From<SlideError> for Failure {
    fn from(error: SlideError) -> Failure {
        match error {
            SlideError::Os(error) => Failure::Os { error, path: None },
            other => Failure::Slide(other),
        }
    }
}

fn os(path: &Path) -> impl Fn(std::io::Error) -> Failure + '_ {
    move |error| Failure::Os {
        error,
        path: Some(path.to_owned()),
    }
}

fn raise(py: Python<'_>, failure: Failure) -> PyErr {
    match failure {
        Failure::Os { error, path } => os_error_at(&error, path.map(OsString::from)),
        Failure::Directory(path) => directory_error(path),
        Failure::Slide(SlideError::Parse(message)) => parse_error(py, message),
        Failure::Slide(SlideError::Value(message)) => PyValueError::new_err(message),
        Failure::Slide(SlideError::Index(message)) => PyIndexError::new_err(message),
        Failure::Slide(SlideError::Os(error)) => os_error_at(&error, None),
    }
}

fn path_arg(arg: &Bound<'_, PyAny>) -> PyResult<PathBuf> {
    let py = arg.py();
    let value = py.import("os")?.getattr("fspath")?.call1((arg,))?;
    let text = value
        .cast::<PyString>()
        .map_err(|_| PyTypeError::new_err("a path must be a str or an os.PathLike of str"))?;
    let path: OsString = text.extract()?;
    if path.as_encoded_bytes().contains(&0) {
        return Err(PyValueError::new_err("embedded null byte"));
    }
    Ok(PathBuf::from(path))
}

const MAX_INDICES: usize = 1 << 22;
const MAX_SOURCES: usize = 4096;

fn snapshot<T>(
    items: &Bound<'_, PyAny>,
    limit: usize,
    what: &str,
    mut each: impl FnMut(&Bound<'_, PyAny>) -> PyResult<T>,
) -> PyResult<Vec<T>> {
    let mut out = Vec::new();
    for item in items.try_iter()? {
        if out.len() == limit {
            return Err(PyValueError::new_err(format!(
                "more than {limit} {what} given"
            )));
        }
        out.push(each(&item?)?);
    }
    Ok(out)
}

fn index_arg(item: &Bound<'_, PyAny>) -> PyResult<i64> {
    if item.is_instance_of::<PyBool>() {
        return Err(PyTypeError::new_err(
            "a slide index must be an int, not bool",
        ));
    }
    // SAFETY: `item` is live; `PyNumber_Index` returns a new reference or null with the error set.
    let index = unsafe {
        Bound::from_owned_ptr_or_err(item.py(), pyo3::ffi::PyNumber_Index(item.as_ptr()))
    }?;
    index.extract::<i64>().map_err(|error| {
        if error.is_instance_of::<PyOverflowError>(item.py()) {
            PyIndexError::new_err("slide index out of range")
        } else {
            error
        }
    })
}

fn open_source(path: &Path) -> Result<File, Failure> {
    if std::fs::metadata(path).map_err(os(path))?.is_dir() {
        return Err(Failure::Directory(path.to_owned()));
    }
    File::open(path).map_err(os(path))
}

fn open_archive<'f>(file: &'f File, path: &Path, zip: ZipMode) -> Result<ZipArchive<'f>, Failure> {
    ZipArchive::with_file_hook(file, zip, &mut |_| Ok(())).map_err(|error| {
        Failure::from(match SlideError::from(error) {
            SlideError::Parse(message) => {
                SlideError::Parse(format!("{}: {message}", path.display()))
            }
            other => other,
        })
    })
}

fn create(path: &Path) -> Result<File, Failure> {
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)
        .map_err(os(path))
}

fn finish(sink: BufWriter<File>) -> Result<(), Failure> {
    sink.into_inner().map(drop).map_err(|e| Failure::Os {
        error: e.into_error(),
        path: None,
    })
}

fn index_of(indices: &[i64]) -> Result<Vec<usize>, Failure> {
    indices
        .iter()
        .map(|&at| {
            usize::try_from(at).map_err(|_| {
                Failure::Slide(SlideError::Index(format!(
                    "slide index {at} is out of range"
                )))
            })
        })
        .collect()
}

fn tuple_of<'py, T: IntoPyObject<'py>>(
    py: Python<'py>,
    items: impl IntoIterator<Item = T, IntoIter: ExactSizeIterator>,
) -> PyResult<Py<PyTuple>> {
    Ok(PyTuple::new(py, items)?.unbind())
}

fn drops_tuple(py: Python<'_>, drops: &[LinkDrop]) -> PyResult<Py<PyTuple>> {
    let rows = drops
        .iter()
        .map(|d| {
            PyTuple::new(
                py,
                [
                    (d.source as i64).into_pyobject(py)?.into_any(),
                    d.owner.as_str().into_pyobject(py)?.into_any(),
                    d.rid.as_str().into_pyobject(py)?.into_any(),
                    d.target.as_str().into_pyobject(py)?.into_any(),
                ],
            )
        })
        .collect::<PyResult<Vec<_>>>()?;
    tuple_of(py, rows)
}

fn strings_tuple(py: Python<'_>, items: &[&str]) -> PyResult<Py<PyTuple>> {
    tuple_of(py, items.iter().copied())
}

fn select_report(
    py: Python<'_>,
    dst: &Path,
    indices: &[i64],
    done: &SelectOutcome,
) -> PyResult<Py<SelectReport>> {
    let report = SelectReport {
        dst: dst.as_os_str().into_pyobject(py)?.unbind(),
        indices: tuple_of(py, indices.iter().copied())?,
        slide_ids: tuple_of(py, done.slide_ids.iter().copied())?,
        dropped_links: drops_tuple(py, &done.dropped_links)?,
        omitted_metadata: strings_tuple(py, &done.omitted_metadata)?,
    };
    Ok(kit::new(py, report)?.unbind())
}

fn select_to(
    src: &Path,
    dst: &Path,
    indices: &[i64],
    zip: ZipMode,
) -> Result<SelectOutcome, Failure> {
    let file = open_source(src)?;
    let archive = open_archive(&file, src, zip)?;
    let set = SlideSet::open(&archive)?;
    let wanted = index_of(indices)?;
    set.check_indices(&wanted)?;
    let sink = BufWriter::with_capacity(SINK_BUFFER, create(dst)?);
    match set.select(&wanted, sink) {
        Ok((sink, done)) => match finish(sink) {
            Ok(()) => Ok(done),
            Err(failure) => {
                let _ = std::fs::remove_file(dst);
                Err(failure)
            }
        },
        Err(error) => {
            let _ = std::fs::remove_file(dst);
            Err(error.into())
        }
    }
}

/// `rusty_pptx.fast.select_slides`. TODO(docs): docstring.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "select_slides", signature = (src, dst, indices))]
pub(crate) fn fast_select_slides(
    py: Python<'_>,
    src: &Bound<'_, PyAny>,
    dst: &Bound<'_, PyAny>,
    indices: &Bound<'_, PyAny>,
) -> PyResult<Py<SelectReport>> {
    let (src, dst) = (path_arg(src)?, path_arg(dst)?);
    let indices = snapshot(indices, MAX_INDICES, "slide indices", index_arg)?;
    let zip = zip_mode(py, Seek::File)?;
    match py.detach(|| select_to(&src, &dst, &indices, zip)) {
        Ok(done) => select_report(py, &dst, &indices, &done),
        Err(failure) => Err(raise(py, failure)),
    }
}

fn output_name(at: usize, width: usize) -> String {
    format!("slide-{at:0width$}.pptx")
}

fn split_to(
    src: &Path,
    dest: &Path,
    zip: ZipMode,
) -> Result<Vec<(PathBuf, SelectOutcome)>, Failure> {
    let file = open_source(src)?;
    let archive = open_archive(&file, src, zip)?;
    let set = SlideSet::open(&archive)?;
    std::fs::create_dir(dest).map_err(os(dest))?;
    let count = set.slide_count();
    let width = count.to_string().len().max(MIN_NAME_DIGITS);
    let mut made: Vec<PathBuf> = Vec::new();
    let mut outputs = Vec::with_capacity(count);
    let result = (|| {
        for at in 0..count {
            let path = dest.join(output_name(at + 1, width));
            let sink = BufWriter::with_capacity(SINK_BUFFER, create(&path)?);
            made.push(path.clone());
            let (sink, done) = set.select(&[at], sink)?;
            finish(sink)?;
            outputs.push((path, done));
        }
        Ok::<(), Failure>(())
    })();
    if let Err(failure) = result {
        for path in &made {
            let _ = std::fs::remove_file(path);
        }
        let _ = std::fs::remove_dir(dest);
        return Err(failure);
    }
    Ok(outputs)
}

/// `rusty_pptx.fast.split`. TODO(docs): docstring.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "split", signature = (src, dest_dir))]
pub(crate) fn fast_split(
    py: Python<'_>,
    src: &Bound<'_, PyAny>,
    dest_dir: &Bound<'_, PyAny>,
) -> PyResult<Py<SplitReport>> {
    let (src, dest) = (path_arg(src)?, path_arg(dest_dir)?);
    let zip = zip_mode(py, Seek::File)?;
    let outputs = match py.detach(|| split_to(&src, &dest, zip)) {
        Ok(outputs) => outputs,
        Err(failure) => return Err(raise(py, failure)),
    };
    let mut reports = Vec::with_capacity(outputs.len());
    for (at, (path, done)) in outputs.iter().enumerate() {
        reports.push(select_report(py, path, &[at as i64], done)?);
    }
    let report = SplitReport {
        outputs: tuple_of(py, reports)?,
    };
    Ok(kit::new(py, report)?.unbind())
}

fn merge_to(
    sources: &[PathBuf],
    dst: &Path,
    zip: ZipMode,
) -> Result<rusty_pptx_core::fast::slides::MergeOutcome, Failure> {
    let files = sources
        .iter()
        .map(|path| open_source(path))
        .collect::<Result<Vec<_>, _>>()?;
    let archives = files
        .iter()
        .zip(sources)
        .map(|(file, path)| open_archive(file, path, zip))
        .collect::<Result<Vec<_>, _>>()?;
    let inputs: Vec<MergeInput<'_>> = archives
        .iter()
        .zip(sources)
        .enumerate()
        .map(|(at, (zip, path))| MergeInput {
            zip,
            label: format!("source {} ({})", at + 1, path.display()),
        })
        .collect();
    let set = MergeSet::open(&inputs)?;
    let sink = BufWriter::with_capacity(SINK_BUFFER, create(dst)?);
    match set.write(sink) {
        Ok((sink, done)) => match finish(sink) {
            Ok(()) => Ok(done),
            Err(failure) => {
                let _ = std::fs::remove_file(dst);
                Err(failure)
            }
        },
        Err(error) => {
            let _ = std::fs::remove_file(dst);
            Err(error.into())
        }
    }
}

/// `rusty_pptx.fast.merge`. TODO(docs): docstring.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "merge", signature = (sources, dst))]
pub(crate) fn fast_merge(
    py: Python<'_>,
    sources: &Bound<'_, PyAny>,
    dst: &Bound<'_, PyAny>,
) -> PyResult<Py<MergeReport>> {
    let sources = snapshot(sources, MAX_SOURCES, "source decks", path_arg)?;
    let dst = path_arg(dst)?;
    if sources.is_empty() {
        return Err(PyValueError::new_err(
            "merge needs at least one source deck",
        ));
    }
    let zip = zip_mode(py, Seek::File)?;
    let done = match py.detach(|| merge_to(&sources, &dst, zip)) {
        Ok(done) => done,
        Err(failure) => return Err(raise(py, failure)),
    };
    let report = MergeReport {
        dst: dst.as_os_str().into_pyobject(py)?.unbind(),
        source_slide_counts: tuple_of(py, done.source_slide_counts.iter().map(|&n| n as i64))?,
        slide_count: done.slide_count as i64,
        masters_reused: done.masters_reused as i64,
        layouts_reused: done.layouts_reused as i64,
        dropped_links: drops_tuple(py, &done.dropped_links)?,
        omitted_metadata: strings_tuple(py, &done.omitted_metadata)?,
    };
    Ok(kit::new(py, report)?.unbind())
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<SelectReport>(m)?;
    plain::<SelectReport>(m, "SelectReport")?;
    kit::register::<SplitReport>(m)?;
    plain::<SplitReport>(m, "SplitReport")?;
    kit::register::<MergeReport>(m)?;
    plain::<MergeReport>(m, "MergeReport")?;
    kit::register_function_as(m, "_fast_select_slides", fast_select_slides_kit)?;
    kit::register_function_as(m, "_fast_split", fast_split_kit)?;
    kit::register_function_as(m, "_fast_merge", fast_merge_kit)?;
    Ok(())
}
