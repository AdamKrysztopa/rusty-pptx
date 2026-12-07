//! `pptx.text.fonts`: `FontFiles`, the catalogue of the machine's fonts. The only cache is the
//! `_font_files` attribute of the class `find` is called on, as upstream.

use std::ffi::OsString;
use std::path::PathBuf;

use pyo3::exceptions::{PyKeyError, PyOSError, PyRuntimeError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyIterator, PyList, PyTuple};
use rusty_pptx_core::fonts::{self, FontFileError};

use crate::kit;
use crate::kit::iter::{Body, IterCore};

pub struct FontFiles;

/// `os` and `sys` of `rusty_pptx.text.fonts`, looked up where upstream's code looks them up.
fn global<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("rusty_pptx.text.fonts")?.getattr(name)
}

/// A class-based singleton serving as a lazy cache for system font details.
#[guard_macros::guarded_methods]
#[kit::mixin("pptx.text.fonts.FontFiles", export = "FontFiles", repr = object)]
impl FontFiles {
    /// Return the absolute path to an installed OpenType font.
    ///
    /// File is matched by `family_name` and the styles `is_bold` and `is_italic`.
    ///
    #[classmethod]
    fn find<'py>(
        cls: &Bound<'py, PyAny>,
        family_name: &Bound<'py, PyAny>,
        is_bold: &Bound<'py, PyAny>,
        is_italic: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        if cls.getattr("_font_files")?.is_none() {
            let installed = cls.getattr("_installed_fonts")?.call0()?;
            cls.setattr("_font_files", installed)?;
        }
        let key = PyTuple::new(cls.py(), [family_name, is_bold, is_italic])?;
        cls.getattr("_font_files")?.get_item(key)
    }

    #[classmethod]
    fn _installed_fonts<'py>(cls: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let found = PyDict::new(cls.py());
        for directory in cls.getattr("_font_directories")?.call0()?.try_iter()? {
            let files = cls.getattr("_iter_font_files_in")?.call1((directory?,))?;
            for item in files.try_iter()? {
                let (key, path) = kit::args::unpack2(&item?)?;
                found.set_item(key, path)?;
            }
        }
        Ok(found.into_any())
    }

    #[classmethod]
    fn _font_directories<'py>(cls: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let platform = global(cls.py(), "sys")?.getattr("platform")?;
        for (prefix, member) in [
            ("darwin", "_os_x_font_directories"),
            ("win32", "_windows_font_directories"),
        ] {
            if platform
                .call_method1("startswith", (prefix,))?
                .is_truthy()?
            {
                return cls.getattr(member)?.call0();
            }
        }
        Err(PyOSError::new_err("unsupported operating system"))
    }

    #[classmethod]
    fn _iter_font_files_in<'py>(
        cls: &Bound<'py, PyAny>,
        directory: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let body = Files {
            directory: Some(directory.clone().unbind()),
            folders: None,
            root: None,
            names: None,
        };
        let files = FontFileIter {
            core: IterCore::named(body, "_iter_font_files_in", "FontFiles._iter_font_files_in"),
        };
        Ok(kit::new(cls.py(), files)?.into_any())
    }

    #[classmethod]
    fn _os_x_font_directories<'py>(cls: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyList>> {
        let py = cls.py();
        let home = global(py, "os")?
            .getattr("environ")?
            .call_method1("get", ("HOME",))?;
        let home = if home.is_none() {
            None
        } else {
            Some(home.extract::<OsString>()?)
        };
        paths(py, fonts::os_x_font_directories(home.as_deref()))
    }

    #[classmethod]
    fn _windows_font_directories<'py>(cls: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyList>> {
        paths(cls.py(), fonts::windows_font_directories())
    }
}

/// A list of `str`.
fn paths(py: Python<'_>, found: Vec<PathBuf>) -> PyResult<Bound<'_, PyList>> {
    PyList::new(py, found.iter().map(|path| path.as_os_str()))
}

/// The generator `_iter_font_files_in`: the directory until the first item is asked for, then
/// `os.walk` of it and, inside a folder, that folder's file names.
#[derive(kit::GcRefs)]
struct Files {
    directory: Option<Py<PyAny>>,
    folders: Option<Py<PyIterator>>,
    root: Option<Py<PyAny>>,
    names: Option<Py<PyIterator>>,
}

#[kit::pyclass(
    name = "_FontFileIter",
    module = "rusty_pptx.text.fonts",
    frozen,
    weakref
)]
pub struct FontFileIter {
    core: IterCore,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl FontFileIter {}

impl Body for Files {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let os = global(py, "os")?;
        if let Some(directory) = self.directory.take() {
            let walk = os.getattr("walk")?.call1((directory,))?;
            self.folders = Some(walk.try_iter()?.unbind());
        }
        loop {
            py.check_signals()?;
            if let (Some(root), Some(names)) = (&self.root, &self.names) {
                match names.bind(py).clone().next() {
                    Some(name) => {
                        if let Some(item) = font_file(&os, root.bind(py), &name?)? {
                            return Ok(Some(item));
                        }
                    }
                    None => self.names = None,
                }
                if self.names.is_some() {
                    continue;
                }
                self.root = None;
            }
            let Some(folders) = &self.folders else {
                return Ok(None);
            };
            let Some(folder) = folders.bind(py).clone().next() else {
                return Ok(None);
            };
            let (root, _below, names) = kit::args::unpack3(&folder?)?;
            self.names = Some(names.try_iter()?.unbind());
            self.root = Some(root.unbind());
        }
    }
}

/// The pair `_iter_font_files_in` yields for the file `name` of the folder `root`, if its name
/// is a font's.
fn font_file<'py>(
    os: &Bound<'py, PyAny>,
    root: &Bound<'py, PyAny>,
    name: &Bound<'py, PyAny>,
) -> PyResult<Option<Py<PyAny>>> {
    let py = os.py();
    let path = os.getattr("path")?;
    let extension = path.call_method1("splitext", (name,))?.get_item(1)?;
    let lower = extension.call_method0("lower")?;
    if !PyTuple::new(py, [".otf", ".ttf"])?.contains(lower)? {
        return Ok(None);
    }
    let joined = path.call_method1("join", (root, name))?;
    let full = path.call_method1("abspath", (joined,))?;
    let file = PathBuf::from(full.extract::<OsString>()?);
    let key = fonts::read_key(&file).map_err(|error| key_error(py, error, &full))?;
    let key = (key.family, key.bold, key.italic);
    Ok(Some((key, full).into_pyobject(py)?.into_any().unbind()))
}

/// The exception of the Python call that fails in `_Font` where core's reading failed.
fn key_error(py: Python<'_>, error: FontFileError, path: &Bound<'_, PyAny>) -> PyErr {
    let raised = || -> PyResult<()> {
        match &error {
            FontFileError::Io(_) => {
                let builtins = py.import("builtins")?;
                builtins
                    .getattr("open")?
                    .call1((path, "rb"))?
                    .call_method0("close")?;
            }
            FontFileError::Unpack {
                format,
                data,
                offset,
            } => {
                py.import("struct")?.getattr("unpack_from")?.call1((
                    format,
                    PyBytes::new(py, data),
                    *offset,
                ))?;
            }
            FontFileError::Decode { data, encoding } => {
                PyBytes::new(py, data).call_method1("decode", (*encoding,))?;
            }
            FontFileError::MissingName => return Err(PyKeyError::new_err("name")),
        }
        Ok(())
    };
    match (raised(), error) {
        (Err(python), _) => python,
        (Ok(()), FontFileError::Io(io)) => io.into(),
        (Ok(()), other) => PyRuntimeError::new_err(other.to_string()),
    }
}

/// Before CPython 3.13 the compiler keeps a docstring's indentation, eight spaces in a method.
pub(crate) fn as_compiled(method: &Bound<'_, PyAny>) -> PyResult<()> {
    if method.py().version_info() >= (3, 13) {
        return Ok(());
    }
    let doc: String = method.getattr("__doc__")?.extract()?;
    let mut lines = doc.split('\n').peekable();
    let mut raw = lines.next().unwrap_or_default().to_owned();
    while let Some(line) = lines.next() {
        raw.push('\n');
        if !line.is_empty() || lines.peek().is_none() {
            raw.push_str("        ");
        }
        raw.push_str(line);
    }
    method.setattr("__doc__", raw)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<FontFiles>(m)?;
    let find = m
        .getattr("FontFiles")?
        .getattr("find")?
        .getattr("__func__")?;
    as_compiled(&find)?;
    kit::register::<FontFileIter>(m)
}
