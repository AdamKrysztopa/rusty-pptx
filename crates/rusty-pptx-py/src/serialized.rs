//! `pptx.opc.serialized`: the physical readers and writers, as upstream composes them from
//! `zipfile`, `os` and the part objects it is given. `OpcPackage.open` and `save` do not use
//! them; they are the public classes for code that reads or writes a package member by member.

#![allow(non_snake_case)]

use crate::kit;
use parking_lot::Mutex;
use pyo3::exceptions::{PyKeyError, PyNotImplementedError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyString, PyTuple, PyType};
use rusty_pptx_core::opc::oxml as ropc;

use crate::element::{Loc, scratch, wrap};
use crate::errors::to_py_err;
use crate::locks::put;

const MODULE: &str = "rusty_pptx.opc.serialized";

static PACK_URI: PyOnceLock<Py<PyType>> = PyOnceLock::new();

use crate::kit::typename::type_name;

fn must_implement(slf: &Bound<'_, PyAny>, method: &str) -> PyErr {
    PyNotImplementedError::new_err(format!("`{}` must implement `.{method}()`", type_name(slf)))
}

fn lazy(slot: &Mutex<Option<Py<PyAny>>>, py: Python<'_>) -> Option<Py<PyAny>> {
    slot.lock().as_ref().map(|v| v.clone_ref(py))
}

fn store(slot: &Mutex<Option<Py<PyAny>>>, py: Python<'_>, value: Py<PyAny>) -> Py<PyAny> {
    let (kept, spare) = {
        let mut guard = slot.lock();
        match guard.as_ref() {
            Some(held) => (held.clone_ref(py), Some(value)),
            None => (value.clone_ref(py), guard.replace(value)),
        }
    };
    drop(spare);
    kept
}

fn is_pack_uri(py: Python<'_>, obj: &Bound<'_, PyAny>) -> PyResult<bool> {
    obj.is_instance(PACK_URI.import(py, "rusty_pptx.opc.packuri", "PackURI")?)
}

// ----------------------------------------------------------------------------- readers

pub struct PhysPkgReader;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.opc.serialized._PhysPkgReader",
    py_bases = ["typing.Container[builtins.bytes]"],
    export = "_PhysPkgReader"
)]
impl PhysPkgReader {
    fn __contains__(slf: &Bound<'_, PyAny>, _item: &Bound<'_, PyAny>) -> PyResult<bool> {
        Err(must_implement(slf, "__contains__"))
    }

    fn __getitem__(slf: &Bound<'_, PyAny>, _pack_uri: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        Err(must_implement(slf, "__contains__"))
    }

    #[classmethod]
    fn factory<'py>(
        cls: &Bound<'py, PyAny>,
        pkg_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let module = py.import(MODULE)?;
        if !pkg_file.is_instance_of::<PyString>() {
            return module.getattr("_ZipPkgReader")?.call1((pkg_file,));
        }
        let os_path = py.import("os")?.getattr("path")?;
        if os_path.call_method1("isdir", (pkg_file,))?.is_truthy()? {
            return module.getattr("_DirPkgReader")?.call1((pkg_file,));
        }
        if py
            .import("zipfile")?
            .call_method1("is_zipfile", (pkg_file,))?
            .is_truthy()?
        {
            return module.getattr("_ZipPkgReader")?.call1((pkg_file,));
        }
        Err(to_py_err(
            py,
            rusty_pptx_core::error::Error::PackageNotFound(format!(
                "Package not found at '{}'",
                pkg_file.str()?
            )),
        ))
    }
}

pub struct DirPkgReader;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.opc.serialized._DirPkgReader",
    bases = [PhysPkgReader],
    export = "_DirPkgReader"
)]
impl DirPkgReader {
    fn __init__(slf: &Bound<'_, PyAny>, path: &Bound<'_, PyAny>) -> PyResult<()> {
        let abs = slf
            .py()
            .import("os")?
            .getattr("path")?
            .call_method1("abspath", (path,))?;
        slf.setattr("_path", abs)
    }

    fn __contains__(slf: &Bound<'_, PyAny>, pack_uri: &Bound<'_, PyAny>) -> PyResult<bool> {
        let py = slf.py();
        if !is_pack_uri(py, pack_uri)? {
            return Ok(false);
        }
        let path = slf.getattr("_path")?;
        let joined = py
            .import("posixpath")?
            .call_method1("join", (path, pack_uri.getattr("membername")?))?;
        py.import("os")?
            .getattr("path")?
            .call_method1("exists", (joined,))?
            .is_truthy()
    }

    fn __getitem__(slf: &Bound<'_, PyAny>, pack_uri: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let path = slf.getattr("_path")?;
        let joined = py
            .import("os")?
            .getattr("path")?
            .call_method1("join", (path, pack_uri.getattr("membername")?))?;
        let io = py.import("io")?;
        let read_result = (|| -> PyResult<Py<PyAny>> {
            let f = io.call_method1("open", (joined, "rb"))?;
            let data = f.call_method0("read");
            let closed = f.call_method0("close");
            let data = data?;
            closed?;
            Ok(data.unbind())
        })();
        match read_result {
            Ok(data) => Ok(data),
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyOSError>(py) => {
                let err =
                    PyKeyError::new_err(format!("no member '{}' in package", pack_uri.str()?));
                Err(crate::slide::with_context(py, err, e))
            }
            Err(e) => Err(e),
        }
    }
}

pub struct ZipPkgReader;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.opc.serialized._ZipPkgReader",
    bases = [PhysPkgReader],
    export = "_ZipPkgReader"
)]
impl ZipPkgReader {
    fn __init__(slf: &Bound<'_, PyAny>, pkg_file: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.setattr("_pkg_file", pkg_file)
    }

    fn __contains__(slf: &Bound<'_, PyAny>, pack_uri: &Bound<'_, PyAny>) -> PyResult<bool> {
        slf.getattr("_blobs")?.contains(pack_uri)
    }

    fn __getitem__(slf: &Bound<'_, PyAny>, pack_uri: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        if !slf.getattr("_blobs")?.contains(pack_uri)? {
            return Err(PyKeyError::new_err(format!(
                "no member '{}' in package",
                pack_uri.str()?
            )));
        }
        Ok(slf.getattr("_blobs")?.get_item(pack_uri)?.unbind())
    }
}

/// `_ZipPkgReader._blobs`, evaluated once per instance by `lazyproperty`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.opc.serialized._ZipPkgReader._blobs")]
#[pyo3(name = "_blobs")]
fn zip_pkg_reader_blobs(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    crate::streams::read_blob_dict(slf.py(), &slf.getattr("_pkg_file")?)
}

pub struct PackageReader;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.opc.serialized.PackageReader",
    py_bases = ["typing.Container[builtins.bytes]"],
    export = "PackageReader"
)]
impl PackageReader {
    fn __init__(slf: &Bound<'_, PyAny>, pkg_file: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.setattr("_pkg_file", pkg_file)
    }

    fn __contains__(slf: &Bound<'_, PyAny>, pack_uri: &Bound<'_, PyAny>) -> PyResult<bool> {
        slf.getattr("_blob_reader")?.contains(pack_uri)
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        pack_uri: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_blob_reader")?.get_item(pack_uri)
    }

    fn rels_xml_for<'py>(
        slf: &Bound<'py, PyAny>,
        partname: &Bound<'py, PyAny>,
    ) -> PyResult<Option<Bound<'py, PyAny>>> {
        let reader = slf.getattr("_blob_reader")?;
        let uri = partname.getattr("rels_uri")?;
        if reader.contains(&uri)? {
            Ok(Some(reader.get_item(&uri)?))
        } else {
            Ok(None)
        }
    }
}

/// `PackageReader._blob_reader`, evaluated once per instance by `lazyproperty`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.opc.serialized.PackageReader._blob_reader")]
#[pyo3(name = "_blob_reader")]
fn package_reader_blob_reader<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .import(MODULE)?
        .getattr("_PhysPkgReader")?
        .call_method1("factory", (slf.getattr("_pkg_file")?,))
}

// ----------------------------------------------------------------------------- writers

#[kit::pyclass(
    name = "_PhysPkgWriter",
    module = "rusty_pptx.opc.serialized",
    subclass,
    frozen
)]
pub struct PhysPkgWriter;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.serialized._PhysPkgWriter", gc)]
impl PhysPkgWriter {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        PhysPkgWriter
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let has_kwargs = kwargs.is_some_and(|k| !k.is_empty());
        if slf.get_type().is(slf.py().get_type::<Self>()) && (!args.is_empty() || has_kwargs) {
            return Err(pyo3::exceptions::PyTypeError::new_err(
                "_PhysPkgWriter() takes no arguments",
            ));
        }
        Ok(())
    }

    #[classmethod]
    fn factory<'py>(
        cls: &Bound<'py, PyType>,
        pkg_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        cls.py()
            .import(MODULE)?
            .getattr("_ZipPkgWriter")?
            .call1((pkg_file,))
    }

    #[allow(unused_variables)]
    fn write(
        slf: &Bound<'_, Self>,
        pack_uri: &Bound<'_, PyAny>,
        blob: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        Err(must_implement(slf.as_any(), "write"))
    }
}

#[kit::pyclass(
    name = "_ZipPkgWriter",
    module = "rusty_pptx.opc.serialized",
    extends = PhysPkgWriter,
    subclass,
    frozen
)]
pub struct ZipPkgWriter {
    pkg_file: Mutex<Option<Py<PyAny>>>,
    zipf: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl ZipPkgWriter {
    fn zipf<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        if let Some(z) = lazy(&self.zipf, py) {
            return Ok(z.into_bound(py));
        }
        let file =
            lazy(&self.pkg_file, py).ok_or_else(|| crate::missing("_ZipPkgWriter", "_pkg_file"))?;
        let zipfile = py.import("zipfile")?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("compression", zipfile.getattr("ZIP_DEFLATED")?)?;
        kwargs.set_item("strict_timestamps", false)?;
        let made = zipfile
            .getattr("ZipFile")?
            .call((file.bind(py), "w"), Some(&kwargs))?;
        Ok(store(&self.zipf, py, made.unbind()).into_bound(py))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.serialized._ZipPkgWriter", gc)]
impl ZipPkgWriter {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(PhysPkgWriter).add_subclass(ZipPkgWriter {
            written: crate::kit::gc::Written::new(),
            pkg_file: Mutex::new(None),
            zipf: Mutex::new(None),
        })
    }

    fn __init__(&self, pkg_file: Py<PyAny>) -> PyResult<()> {
        drop(put(&self.pkg_file, Some(pkg_file)));
        Ok(())
    }

    fn __enter__(slf: &Bound<'_, Self>) -> Py<PyAny> {
        slf.clone().into_any().unbind()
    }

    #[pyo3(signature = (*exc))]
    #[allow(unused_variables)]
    fn __exit__(&self, py: Python<'_>, exc: &Bound<'_, PyTuple>) -> PyResult<()> {
        self.zipf(py)?.call_method0("close").map(drop)
    }

    fn write(
        &self,
        py: Python<'_>,
        pack_uri: &Bound<'_, PyAny>,
        blob: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        self.zipf(py)?
            .call_method1("writestr", (pack_uri.getattr("membername")?, blob))
            .map(drop)
    }

    #[getter]
    fn _pkg_file(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        lazy(&self.pkg_file, py).ok_or_else(|| crate::missing("_ZipPkgWriter", "_pkg_file"))
    }

    #[setter]
    fn set__pkg_file(&self, value: Py<PyAny>) -> PyResult<()> {
        drop(put(&self.pkg_file, Some(value)));
        Ok(())
    }

    #[getter]
    fn _zipf(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self.zipf(py)?.unbind())
    }
}

#[kit::pyclass(
    name = "_ContentTypesItem",
    module = "rusty_pptx.opc.serialized",
    subclass,
    frozen
)]
pub struct ContentTypesItem {
    parts: Mutex<Option<Py<PyAny>>>,
    xml: Mutex<Option<Py<PyAny>>>,
    pair: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl ContentTypesItem {
    fn defaults_and_overrides<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        if let Some(p) = lazy(&self.pair, py) {
            return Ok(p.into_bound(py).cast_into::<PyTuple>()?);
        }
        let parts =
            lazy(&self.parts, py).ok_or_else(|| crate::missing("_ContentTypesItem", "_parts"))?;
        let ct = py
            .import("rusty_pptx.opc.constants")?
            .getattr("CONTENT_TYPE")?;
        let dict_class = py
            .import("rusty_pptx.opc.shared")?
            .getattr("CaseInsensitiveDict")?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("rels", ct.getattr("OPC_RELATIONSHIPS")?)?;
        kwargs.set_item("xml", ct.getattr("XML")?)?;
        let defaults = dict_class.call((), Some(&kwargs))?;
        let overrides = PyDict::new(py);
        let known = py
            .import("rusty_pptx.opc.spec")?
            .getattr("default_content_types")?;
        for part in crate::kit::iter::interruptible(parts.bind(py))? {
            let part = part?;
            let partname = part.getattr("partname")?;
            let content_type = part.getattr("content_type")?;
            let ext = partname.getattr("ext")?;
            let key = PyTuple::new(py, [ext.call_method0("lower")?, content_type.clone()])?;
            if known.contains(&key)? {
                defaults.set_item(&ext, &content_type)?;
            } else {
                overrides.set_item(&partname, &content_type)?;
            }
        }
        let pair = PyTuple::new(py, [defaults, overrides.into_any()])?;
        Ok(store(&self.pair, py, pair.clone().into_any().unbind())
            .into_bound(py)
            .cast_into::<PyTuple>()?)
    }

    fn xml<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let me = slf.get();
        if let Some(x) = lazy(&me.xml, py) {
            return Ok(x.into_bound(py));
        }
        let pair = slf.getattr("_defaults_and_overrides")?;
        let (defaults, overrides) = (pair.get_item(0)?, pair.get_item(1)?);
        let sorted = py.import("builtins")?.getattr("sorted")?;
        let mut doc = ropc::types_new();
        let root = doc.root();
        let listed = sorted.call1((defaults.call_method0("items")?,))?;
        for item in crate::kit::iter::interruptible(&listed)? {
            let item = item?;
            let ext = crate::convert::validate_string(&item.get_item(0)?)?
                .to_cow()?
                .into_owned();
            let ct = crate::convert::validate_string(&item.get_item(1)?)?
                .to_cow()?
                .into_owned();
            ropc::add_default(&mut doc, root, &ext, &ct).map_err(|e| to_py_err(py, e))?;
        }
        let listed = sorted.call1((overrides.call_method0("items")?,))?;
        for item in crate::kit::iter::interruptible(&listed)? {
            let item = item?;
            let name = crate::convert::validate_string(&item.get_item(0)?)?
                .to_cow()?
                .into_owned();
            let ct = crate::convert::validate_string(&item.get_item(1)?)?
                .to_cow()?
                .into_owned();
            ropc::add_override(&mut doc, root, &name, &ct).map_err(|e| to_py_err(py, e))?;
        }
        let (handle, part) = scratch(doc);
        let el = wrap(py, &Loc::new(handle, part), root)?;
        Ok(store(&me.xml, py, el.unbind()).into_bound(py))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.serialized._ContentTypesItem", gc)]
impl ContentTypesItem {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        ContentTypesItem {
            written: crate::kit::gc::Written::new(),
            parts: Mutex::new(None),
            xml: Mutex::new(None),
            pair: Mutex::new(None),
        }
    }

    fn __init__(&self, parts: Py<PyAny>) -> PyResult<()> {
        drop(put(&self.parts, Some(parts)));
        Ok(())
    }

    #[classmethod]
    fn xml_for<'py>(
        cls: &Bound<'py, PyType>,
        parts: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        cls.call1((parts,))?.getattr("_xml")
    }

    #[getter]
    fn _parts(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        lazy(&self.parts, py).ok_or_else(|| crate::missing("_ContentTypesItem", "_parts"))
    }

    #[setter]
    fn set__parts(&self, value: Py<PyAny>) -> PyResult<()> {
        drop(put(&self.parts, Some(value)));
        Ok(())
    }

    #[getter]
    fn _xml<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Self::xml(slf)
    }

    #[getter]
    fn _defaults_and_overrides<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        self.defaults_and_overrides(py)
    }
}

#[kit::pyclass(
    name = "PackageWriter",
    module = "rusty_pptx.opc.serialized",
    subclass,
    frozen
)]
pub struct PackageWriter {
    pkg_file: Mutex<Option<Py<PyAny>>>,
    pkg_rels: Mutex<Option<Py<PyAny>>>,
    parts: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.opc.serialized.PackageWriter", gc)]
impl PackageWriter {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        PackageWriter {
            written: crate::kit::gc::Written::new(),
            pkg_file: Mutex::new(None),
            pkg_rels: Mutex::new(None),
            parts: Mutex::new(None),
        }
    }

    fn __init__(&self, pkg_file: Py<PyAny>, pkg_rels: Py<PyAny>, parts: Py<PyAny>) -> PyResult<()> {
        drop(put(&self.pkg_file, Some(pkg_file)));
        drop(put(&self.pkg_rels, Some(pkg_rels)));
        drop(put(&self.parts, Some(parts)));
        Ok(())
    }

    #[getter]
    fn _pkg_file(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        lazy(&self.pkg_file, py).ok_or_else(|| crate::missing("PackageWriter", "_pkg_file"))
    }

    #[setter]
    fn set__pkg_file(&self, value: Py<PyAny>) -> PyResult<()> {
        drop(put(&self.pkg_file, Some(value)));
        Ok(())
    }

    #[getter]
    fn _pkg_rels(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        lazy(&self.pkg_rels, py).ok_or_else(|| crate::missing("PackageWriter", "_pkg_rels"))
    }

    #[setter]
    fn set__pkg_rels(&self, value: Py<PyAny>) -> PyResult<()> {
        drop(put(&self.pkg_rels, Some(value)));
        Ok(())
    }

    #[getter]
    fn _parts(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        lazy(&self.parts, py).ok_or_else(|| crate::missing("PackageWriter", "_parts"))
    }

    #[setter]
    fn set__parts(&self, value: Py<PyAny>) -> PyResult<()> {
        drop(put(&self.parts, Some(value)));
        Ok(())
    }

    #[classmethod]
    fn write<'py>(
        cls: &Bound<'py, PyType>,
        pkg_file: &Bound<'py, PyAny>,
        pkg_rels: &Bound<'py, PyAny>,
        parts: &Bound<'py, PyAny>,
    ) -> PyResult<()> {
        cls.call1((pkg_file, pkg_rels, parts))?
            .call_method0("_write")
            .map(drop)
    }

    fn _write(slf: &Bound<'_, Self>) -> PyResult<()> {
        let py = slf.py();
        let pkg_file = slf.getattr("_pkg_file")?;
        let writer = py
            .import(MODULE)?
            .getattr("_PhysPkgWriter")?
            .call_method1("factory", (pkg_file,))?;
        let entered = writer.call_method0("__enter__")?;
        let body = (|| -> PyResult<()> {
            slf.call_method1("_write_content_types_stream", (&entered,))?;
            slf.call_method1("_write_pkg_rels", (&entered,))?;
            slf.call_method1("_write_parts", (&entered,))?;
            Ok(())
        })();
        match body {
            Ok(()) => {
                let none = py.None();
                writer.call_method1("__exit__", (&none, &none, &none))?;
                Ok(())
            }
            Err(e) => {
                let value = e.value(py).clone();
                let tb = match value.getattr("__traceback__") {
                    Ok(tb) => tb,
                    Err(tb_err) => return Err(crate::slide::with_context(py, tb_err, e)),
                };
                match writer.call_method1("__exit__", (value.get_type(), &value, tb)) {
                    Ok(suppressed) => match suppressed.is_truthy() {
                        Ok(true) => Ok(()),
                        Ok(false) => Err(e),
                        Err(exit_err) => Err(crate::slide::with_context(py, exit_err, e)),
                    },
                    Err(exit_err) => Err(crate::slide::with_context(py, exit_err, e)),
                }
            }
        }
    }

    fn _write_content_types_stream(
        slf: &Bound<'_, Self>,
        phys_writer: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let parts = slf.getattr("_parts")?;
        let uri = py
            .import("rusty_pptx.opc.packuri")?
            .getattr("CONTENT_TYPES_URI")?;
        let element = py
            .import(MODULE)?
            .getattr("_ContentTypesItem")?
            .call_method1("xml_for", (parts,))?;
        let blob = py
            .import("rusty_pptx.opc.oxml")?
            .getattr("serialize_part_xml")?
            .call1((element,))?;
        phys_writer.call_method1("write", (uri, blob)).map(drop)
    }

    fn _write_parts(slf: &Bound<'_, Self>, phys_writer: &Bound<'_, PyAny>) -> PyResult<()> {
        let parts = slf.getattr("_parts")?;
        for part in crate::kit::iter::interruptible(&parts)? {
            let part = part?;
            let partname = part.getattr("partname")?;
            phys_writer.call_method1("write", (&partname, part.getattr("blob")?))?;
            if part.getattr("_rels")?.is_truthy()? {
                phys_writer.call_method1(
                    "write",
                    (
                        partname.getattr("rels_uri")?,
                        part.getattr("rels")?.getattr("xml")?,
                    ),
                )?;
            }
        }
        Ok(())
    }

    fn _write_pkg_rels(slf: &Bound<'_, Self>, phys_writer: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let pkg_rels = slf.getattr("_pkg_rels")?;
        let uri = py
            .import("rusty_pptx.opc.packuri")?
            .getattr("PACKAGE_URI")?
            .getattr("rels_uri")?;
        phys_writer
            .call_method1("write", (uri, pkg_rels.getattr("xml")?))
            .map(drop)
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<PhysPkgReader>(m)?;
    kit::register_mixin::<DirPkgReader>(m)?;
    kit::register_mixin::<ZipPkgReader>(m)?;
    kit::register_mixin::<PackageReader>(m)?;
    kit::register_function_as(m, "_zip_pkg_reader_blobs", zip_pkg_reader_blobs_kit)?;
    kit::register_function_as(
        m,
        "_package_reader_blob_reader",
        package_reader_blob_reader_kit,
    )?;
    kit::register::<PhysPkgWriter>(m)?;
    kit::register::<ZipPkgWriter>(m)?;
    kit::register::<ContentTypesItem>(m)?;
    kit::register::<PackageWriter>(m)?;
    Ok(())
}
