//! `_native._fast_zip_rewrite`: a private entry point that copies an archive's members into a
//! new file through the ZIP passthrough writer, for tests and measurement.

use std::fs::{File, OpenOptions};
use std::io::BufWriter;
use std::time::Instant;

use pyo3::prelude::*;
use rusty_pptx_core::coreprops::{self, Text};
use rusty_pptx_core::error::{Error, Result};
use rusty_pptx_core::opc::zipio::ZipArchive;
use rusty_pptx_core::opc::zipio::passthrough::{WriteMember, write};
use rusty_pptx_core::opc::{Seek, ZipMode};
use rusty_pptx_core::xml::Document;

use crate::errors::to_py_err;
use crate::fast::{directory_error, os_error_for};
use crate::kit;
use crate::zipmode::zip_mode;

const CORE_PART: &str = "docProps/core.xml";
const SINK_BUFFER: usize = 1 << 20;

fn nanos(since: Instant) -> u64 {
    u64::try_from(since.elapsed().as_nanos()).unwrap_or(u64::MAX)
}

fn retitled_core(archive: &ZipArchive<'_>, index: usize, title: &str) -> Result<Vec<u8>> {
    let mut doc = Document::parse_part(&archive.read(index)?)?;
    let root = doc.root();
    coreprops::set_text(&mut doc, root, Text::Title, title)?;
    Ok(doc.to_bytes())
}

enum Failure {
    Os {
        error: std::io::Error,
        path: Option<String>,
    },
    Directory(String),
    Core(Error),
}

fn os(path: &str) -> impl Fn(std::io::Error) -> Failure + '_ {
    move |error| Failure::Os {
        error,
        path: Some(path.to_owned()),
    }
}

/// An I/O error of a core call becomes an OS error naming `path` when there is one.
fn at(path: Option<&str>) -> impl Fn(Error) -> Failure + '_ {
    move |error| match error {
        Error::Io(error) => Failure::Os {
            error,
            path: path.map(str::to_owned),
        },
        other => Failure::Core(other),
    }
}

fn rewrite(
    src: &str,
    dst: &str,
    core_title: Option<&str>,
    zip: ZipMode,
) -> std::result::Result<[u64; 3], Failure> {
    let opened = Instant::now();
    if std::fs::metadata(src).map_err(os(src))?.is_dir() {
        return Err(Failure::Directory(src.to_owned()));
    }
    let file = File::open(src).map_err(os(src))?;
    let archive = ZipArchive::with_file_hook(&file, zip, &mut |_| Ok(())).map_err(at(Some(src)))?;
    let open_ns = nanos(opened);

    let editing = Instant::now();
    let core = match core_title {
        Some(title) => {
            let index = archive.index_of(CORE_PART).ok_or_else(|| {
                Failure::Core(Error::PackageNotFound(format!("no part {CORE_PART}")))
            })?;
            let bytes = retitled_core(&archive, index, title).map_err(at(Some(src)))?;
            Some((index, bytes))
        }
        None => None,
    };
    let members: Vec<WriteMember<'_>> = archive
        .entries()
        .iter()
        .enumerate()
        .map(|(index, entry)| match &core {
            Some((at, bytes)) if *at == index => WriteMember::Deflate {
                name: &entry.name,
                bytes,
            },
            _ => WriteMember::Copy {
                archive: &archive,
                index,
                name: &entry.name,
            },
        })
        .collect();
    let edit_ns = nanos(editing);

    let saving = Instant::now();
    let sink = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(dst)
        .map_err(os(dst))?;
    let written = write(BufWriter::with_capacity(SINK_BUFFER, sink), &members)
        .and_then(|sink| sink.into_inner().map_err(|e| Error::Io(e.into_error())));
    if let Err(error) = written {
        let _ = std::fs::remove_file(dst);
        return Err(at(None)(error));
    }
    Ok([open_ns, edit_ns, nanos(saving)])
}

/// Copy the archive at `src` to a new file at `dst`, in the order of its central directory,
/// with the title of `docProps/core.xml` replaced when `core_title` is given. Returns the
/// nanoseconds of the open, edit and save phases. TODO(docs): docstring.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_zip_rewrite", signature = (src, dst, *, core_title=None))]
pub(crate) fn fast_zip_rewrite(
    py: Python<'_>,
    src: &str,
    dst: &str,
    core_title: Option<&str>,
) -> PyResult<(u64, u64, u64)> {
    let zip = zip_mode(py, Seek::File)?;
    match py.detach(|| rewrite(src, dst, core_title, zip)) {
        Ok([open, edit, save]) => Ok((open, edit, save)),
        Err(Failure::Os { error, path }) => Err(os_error_for(&error, path.as_deref())),
        Err(Failure::Directory(path)) => Err(directory_error(path)),
        Err(Failure::Core(error)) => Err(to_py_err(py, error)),
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function_as(m, "_fast_zip_rewrite", fast_zip_rewrite_kit)
}
