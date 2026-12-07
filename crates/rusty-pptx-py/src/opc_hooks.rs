//! Differential-test entry points for the OPC package layer (`--features test-hooks`).
//! Errors come back as the exceptions the public API will raise (`errors::to_py_err`).

use crate::kit;
use std::path::PathBuf;

use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rusty_pptx_core::error::{Error, Result};
use rusty_pptx_core::opc::package::{LoadHook, Warnings};
use rusty_pptx_core::opc::{
    DefaultRegistry, OpenOptions, Owner, PackUri, Package, PartKind, PartRegistry, SaveOptions,
    Seek, Target,
};

use crate::errors::to_py_err;
use crate::zipmode::zip_mode;

fn run<T: Send>(py: Python<'_>, f: impl FnOnce() -> Result<T> + Send) -> PyResult<T> {
    py.detach(f).map_err(|e| to_py_err(py, e))
}

/// Open options for this interpreter; `file` reads like a real file (a path or `open()`),
/// otherwise like `io.BytesIO`.
fn options(py: Python<'_>, file: bool) -> PyResult<OpenOptions> {
    let seek = if file { Seek::File } else { Seek::Memory };
    Ok(OpenOptions {
        parallel: None,
        zip: zip_mode(py, seek)?,
    })
}

fn open(data: &[u8], opts: OpenOptions) -> Result<Package> {
    Package::open_with(data, &DefaultRegistry, opts)
}

fn save(pkg: &Package) -> Result<Vec<u8>> {
    pkg.save_with(Vec::new(), SaveOptions::default())
}

fn find(pkg: &Package, partname: &str) -> Result<rusty_pptx_core::opc::PartId> {
    pkg.iter_parts()
        .into_iter()
        .find(|&p| pkg.partname(p).as_str() == partname)
        .ok_or_else(|| Error::Key(partname.to_owned()))
}

/// `OpcPackage.open(BytesIO(data)).save(out)`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
#[pyo3(signature = (data, file = false))]
fn _pkg_roundtrip<'py>(py: Python<'py>, data: &[u8], file: bool) -> PyResult<Bound<'py, PyBytes>> {
    let opts = options(py, file)?;
    let out = run(py, || save(&open(data, opts)?))?;
    Ok(PyBytes::new(py, &out))
}

/// `OpcPackage.open(path).save(out)` with `path` a `str` (directory or ZIP file).
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_roundtrip_path<'py>(py: Python<'py>, path: PathBuf) -> PyResult<Bound<'py, PyBytes>> {
    let opts = options(py, true)?;
    let out = run(py, || {
        let mut hook = Warnings::default();
        save(&Package::open_path_with(
            &path,
            &DefaultRegistry,
            opts,
            &mut hook,
        )?)
    })?;
    Ok(PyBytes::new(py, &out))
}

/// A writer that fails once with `ENOSPC`: on the `nth` local header written for `name`, or,
/// with `after_header`, on the first non-empty write that follows that header.
struct FailingWriter {
    name: Vec<u8>,
    nth: usize,
    after_header: bool,
    seen: usize,
    armed: bool,
    fault: Option<&'static str>,
}

impl std::io::Write for FailingWriter {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        let nospace = || std::io::Error::from_raw_os_error(28);
        if self.armed && !buf.is_empty() {
            self.armed = false;
            self.fault = Some("payload");
            return Err(nospace());
        }
        let is_header = buf.starts_with(b"PK\x03\x04")
            && buf.len() >= 30
            && buf[30..].starts_with(&self.name)
            && usize::from(u16::from_le_bytes([buf[26], buf[27]])) == self.name.len();
        if is_header {
            if self.seen + 1 == self.nth {
                if self.after_header {
                    self.armed = true;
                } else {
                    self.fault = Some("header");
                    return Err(nospace());
                }
            }
            self.seen += 1;
        }
        Ok(buf.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

type SaveFailureReceipt = (Vec<String>, Option<PyErr>, usize, Option<&'static str>);

/// Open and save into a writer that fails once (see `FailingWriter`): the `UserWarning`
/// texts emitted before the failure, the exception, the number of matching headers accepted,
/// and the write on which this writer injected the fault.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_save_failing(
    py: Python<'_>,
    data: &[u8],
    name: &str,
    nth: usize,
    after_header: bool,
) -> PyResult<SaveFailureReceipt> {
    let opts = options(py, false)?;
    let mut hook = Warnings::default();
    let mut writer = FailingWriter {
        name: name.as_bytes().to_vec(),
        nth,
        after_header,
        seen: 0,
        armed: false,
        fault: None,
    };
    let result = py.detach(|| {
        let pkg = Package::open_hooked(data, &DefaultRegistry, opts, &mut hook)?;
        pkg.save_hooked(&mut writer, SaveOptions::default(), &mut hook)
            .map(|_| ())
    });
    Ok((
        hook.0,
        result.err().map(|e| to_py_err(py, e)),
        writer.seen,
        writer.fault,
    ))
}

/// The `UserWarning` texts an open and save emit, and the outcome (`None` or the exception).
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_open_warnings(py: Python<'_>, data: &[u8]) -> PyResult<(Vec<String>, Option<PyErr>)> {
    let opts = options(py, false)?;
    let mut hook = Warnings::default();
    let result = py.detach(|| {
        let pkg = Package::open_hooked(data, &DefaultRegistry, opts, &mut hook)?;
        pkg.save_hooked(Vec::new(), SaveOptions::default(), &mut hook)
            .map(|_| ())
    });
    Ok((hook.0, result.err().map(|e| to_py_err(py, e))))
}

/// `PartFactory.part_type_for` with `overrides` `{content_type: "Part" | "XmlPart"}` (each a
/// custom class), then open and save; the load hook records the custom loads in order.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_roundtrip_registry<'py>(
    py: Python<'py>,
    data: &[u8],
    overrides: Vec<(String, String)>,
) -> PyResult<(Bound<'py, PyBytes>, Vec<String>)> {
    struct Registry(Vec<(String, PartKind)>);
    impl PartRegistry for Registry {
        fn class_for(&self, content_type: &str) -> PartKind {
            self.0
                .iter()
                .find(|(c, _)| c == content_type)
                .map_or_else(|| DefaultRegistry.class_for(content_type), |(_, k)| *k)
        }
    }
    struct Loads(Vec<String>);
    impl LoadHook for Loads {
        fn load(&mut self, partname: &PackUri, _: &str, _: PartKind, _: &[u8]) -> Result<()> {
            self.0.push(partname.to_string());
            Ok(())
        }
    }
    let registry = Registry(
        overrides
            .into_iter()
            .enumerate()
            .map(|(i, (ct, cls))| {
                let xml = cls == "XmlPart";
                (ct, PartKind::Custom { id: i as u32, xml })
            })
            .collect(),
    );
    let mut loads = Loads(Vec::new());
    let opts = options(py, false)?;
    let out = py
        .detach(|| {
            let pkg = Package::open_hooked(data, &registry, opts, &mut loads)?;
            save(&pkg)
        })
        .map_err(|e| to_py_err(py, e))?;
    Ok((PyBytes::new(py, &out), loads.0))
}

/// `[(partname, content_type or None, class_name)]` in `iter_parts` order.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_parts(py: Python<'_>, data: &[u8]) -> PyResult<Vec<(String, Option<String>, String)>> {
    let opts = options(py, false)?;
    run(py, || {
        let pkg = open(data, opts)?;
        Ok(pkg
            .iter_parts()
            .into_iter()
            .map(|p| {
                (
                    pkg.partname(p).to_string(),
                    pkg.content_type(p).map(str::to_owned),
                    pkg.part(p).kind().class_name().to_owned(),
                )
            })
            .collect())
    })
}

/// (source partname, rId, reltype, target_ref, is_external)
type RelRow = (String, String, String, String, bool);

/// Every relationship in `iter_rels` order.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_rels(py: Python<'_>, data: &[u8]) -> PyResult<Vec<RelRow>> {
    let opts = options(py, false)?;
    run(py, || {
        let pkg = open(data, opts)?;
        let mut out = Vec::new();
        for r in pkg.iter_rels() {
            let source = match r.owner {
                Owner::Package => "/".to_owned(),
                Owner::Part(p) => pkg.partname(p).to_string(),
            };
            let rel = pkg.rels(r.owner).get(&r.rid)?;
            out.push((
                source,
                r.rid.clone(),
                rel.reltype().to_owned(),
                pkg.target_ref(rel)?.to_owned(),
                matches!(rel.target(), Target::External(_)),
            ));
        }
        Ok(out)
    })
}

/// `part.blob` for the reachable part named `partname`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_blob<'py>(py: Python<'py>, data: &[u8], partname: &str) -> PyResult<Bound<'py, PyBytes>> {
    let opts = options(py, false)?;
    let out = run(py, || {
        let pkg = open(data, opts)?;
        Ok(pkg.blob(find(&pkg, partname)?)?.into_owned())
    })?;
    Ok(PyBytes::new(py, &out))
}

/// A package operation, then save: `("next_partname", tmpl)`, `("next_image_partname",
/// ext)`, `("next_media_partname", ext)` return the partname; `("drop_rel", partname or
/// "/", rId)` and `("set_blob", partname, bytes)` return the saved package.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_op<'py>(
    py: Python<'py>,
    data: &[u8],
    op: &str,
    a: &str,
    b: Option<Vec<u8>>,
) -> PyResult<Bound<'py, PyAny>> {
    enum Out {
        Name(String),
        Bytes(Vec<u8>),
        Pair(Vec<u8>, Vec<u8>),
    }
    let opts = options(py, false)?;
    let out = run(py, || {
        let mut pkg = open(data, opts)?;
        let name = |p: PackUri| Ok(Out::Name(p.into_string()));
        match op {
            "next_partname" => name(pkg.next_partname(a)?),
            "next_image_partname" => name(pkg.next_image_partname(a)?),
            "next_media_partname" => name(pkg.next_media_partname(a)?),
            "drop_rel" => {
                let rid = String::from_utf8(b.unwrap_or_default())
                    .map_err(|e| Error::Value(e.to_string()))?;
                let owner = match a {
                    "/" => Owner::Package,
                    p => Owner::Part(find(&pkg, p)?),
                };
                pkg.drop_rel(owner, &rid)?;
                Ok(Out::Bytes(save(&pkg)?))
            }
            "touch" => {
                let id = find(&pkg, a)?;
                let doc = pkg.xml_mut(id)?;
                let root = doc.root();
                let q = rusty_pptx_core::xml::QName::from_parts(None, "rusty-touch");
                doc.set_attr(root, q.clone(), "1")?;
                doc.remove_attr(root, &q)?;
                let blob = pkg.blob(id)?.into_owned();
                let saved = save(&pkg)?;
                Ok(Out::Pair(blob, saved))
            }
            "set_blob" => {
                let id = find(&pkg, a)?;
                pkg.set_blob(id, b.unwrap_or_default())?;
                Ok(Out::Bytes(save(&pkg)?))
            }
            other => Err(Error::Value(format!("unknown op {other}"))),
        }
    })?;
    Ok(match out {
        Out::Name(s) => s.into_pyobject(py)?.into_any(),
        Out::Bytes(b) => PyBytes::new(py, &b).into_any(),
        Out::Pair(a, b) => (PyBytes::new(py, &a), PyBytes::new(py, &b))
            .into_pyobject(py)?
            .into_any(),
    })
}

/// `PackURI` members: `baseURI`, `ext`, `filename`, `idx`, `membername`, `rels_uri`,
/// `relative_ref(arg)`, `from_rel_ref(uri, arg)`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
#[pyo3(signature = (op, uri, arg = None))]
fn _packuri(py: Python<'_>, op: &str, uri: &str, arg: Option<&str>) -> PyResult<Py<PyAny>> {
    let err = |e| to_py_err(py, e);
    if op == "from_rel_ref" {
        let p = PackUri::from_rel_ref(uri, arg.unwrap_or_default()).map_err(err)?;
        return Ok(p.into_string().into_pyobject(py)?.into_any().unbind());
    }
    let p = PackUri::new(uri).map_err(err)?;
    Ok(match op {
        "baseURI" => p.baseURI().into_pyobject(py)?.into_any().unbind(),
        "ext" => p.ext().into_pyobject(py)?.into_any().unbind(),
        "filename" => p.filename().into_pyobject(py)?.into_any().unbind(),
        "idx" => p.idx().into_pyobject(py)?.into_any().unbind(),
        "membername" => p.membername().into_pyobject(py)?.into_any().unbind(),
        "rels_uri" => p
            .rels_uri()
            .into_string()
            .into_pyobject(py)?
            .into_any()
            .unbind(),
        "relative_ref" => p
            .relative_ref(arg.unwrap_or_default())
            .into_pyobject(py)?
            .into_any()
            .unbind(),
        other => {
            return Err(to_py_err(py, Error::Value(format!("unknown op {other}"))));
        }
    })
}

/// `template % n` as `next_partname` computes it.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _format_int(py: Python<'_>, template: &str, n: i64) -> PyResult<String> {
    rusty_pptx_core::opc::pyformat::format_int(template, n).map_err(|e| to_py_err(py, e))
}

/// The detected `zipfile` behaviour: ("unchecked" | "strict" | "warn", zstd available).
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _zip_mode(py: Python<'_>) -> PyResult<(&'static str, bool)> {
    let mode = zip_mode(py, Seek::Memory)?;
    let overlap = match mode.overlap {
        rusty_pptx_core::opc::Overlap::Unchecked => "unchecked",
        rusty_pptx_core::opc::Overlap::Strict => "strict",
        rusty_pptx_core::opc::Overlap::WarnShared => "warn",
    };
    Ok((overlap, mode.zstd))
}

/// Forces libzstd's Huffman dispatch for the process: "fast" (four-stream fast loop),
/// "strict", or "auto" (what the machine does).
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _zstd_huffman_dispatch(mode: &str) -> PyResult<()> {
    let forced = match mode {
        "auto" => None,
        "fast" => Some(true),
        "strict" => Some(false),
        other => {
            return Err(pyo3::exceptions::PyValueError::new_err(format!(
                "unknown dispatch {other:?}"
            )));
        }
    };
    rusty_pptx_core::opc::force_huffman_dispatch(forced);
    Ok(())
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _pkg_deflate_entries(package: &Bound<'_, crate::parts::OpcPackage>) -> PyResult<usize> {
    Ok(package.get().handle()?.deflate_entries())
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function(m, _zip_mode_kit)?;
    kit::register_function(m, _format_int_kit)?;
    kit::register_function(m, _zstd_huffman_dispatch_kit)?;
    kit::register_function(m, _pkg_roundtrip_kit)?;
    kit::register_function(m, _pkg_roundtrip_path_kit)?;
    kit::register_function(m, _pkg_open_warnings_kit)?;
    kit::register_function(m, _pkg_save_failing_kit)?;
    kit::register_function(m, _pkg_deflate_entries_kit)?;
    kit::register_function(m, _pkg_roundtrip_registry_kit)?;
    kit::register_function(m, _pkg_parts_kit)?;
    kit::register_function(m, _pkg_rels_kit)?;
    kit::register_function(m, _pkg_blob_kit)?;
    kit::register_function(m, _pkg_op_kit)?;
    kit::register_function(m, _packuri_kit)?;
    Ok(())
}
