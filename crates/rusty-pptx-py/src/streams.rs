//! Open sources and save targets exactly as `OpcPackage.open` / `save` handle them.
//!
//! Open: a `str` is a path (a directory is an extracted package) read by the core in the
//! running interpreter's zipfile mode; anything else goes to `zipfile.ZipFile(file)` and its
//! members are read as `_ZipPkgReader._blobs` does, so a stream sees zipfile's own calls on
//! every Python version.
//!
//! Save: `PackageWriter._write` is replayed call for call over members the core serialized
//! and deflated: the `ZipFile` is opened lazily at the first member and closed in `__exit__`,
//! each member goes through `_open_to_write`, `_ZipWriteFile.write/close`, and the central
//! directory through `_write_end_record`, with zipfile's seeks, tells, writes and flush, its
//! data-descriptor layout for unseekable streams and its exception chaining.
//!
//! Python I/O happens before the package exists or with its lock released, so a stream
//! callback may use the package; a write closure that ran meanwhile makes the remaining
//! members serialize again, as upstream reads each blob when its turn comes.

use std::sync::Arc;

use pyo3::exceptions::{PyAttributeError, PyOSError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::pybacked::PyBackedBytes;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBytes, PyCFunction, PyInt, PyString, PyType};
use rustc_hash::{FxHashMap, FxHashSet};
use rusty_pptx_core::error::Result as CoreResult;
use rusty_pptx_core::opc::zipio::{
    self, Deflated, FLAG_DATA_DESCRIPTOR, MemberBudget, MemberInfo, Offset, ZIP_FILECOUNT_LIMIT,
    ZIP64_LIMIT, data_descriptor, try_local_header,
};
use rusty_pptx_core::opc::{
    Blob, DefaultRegistry, LoadHook, OpenOptions, Package, PartId, PartRegistry, SaveMember,
    SavePlan, Seek, Warnings,
};

use crate::errors::{is_zip_decode_error, to_py_err};
use crate::handle::{self, DeflateRegistration, Handle};
use crate::zipmode::{self, zip_mode};

static PATH_LIKE: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static FSPATH: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static IO_OPEN: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static ZIP_FILE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static IADD: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static STRUCT_PACK: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static MIN: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// `try: body finally: cleanup` (and `with`, whose `__exit__` runs while `body`'s exception
/// is handled).
fn finally<T>(
    py: Python<'_>,
    body: PyResult<T>,
    cleanup: impl FnOnce() -> PyResult<()>,
) -> PyResult<T> {
    match body {
        Ok(value) => cleanup().map(|()| value),
        Err(first) => {
            crate::slide::with_handled_exception(first.value(py), || {
                cleanup().inspect_err(|error| {
                    // Normalize errors constructed in Rust while the body error is active too.
                    error.value(py);
                })
            })?;
            Err(first)
        }
    }
}

fn is_os_or_attribute(py: Python<'_>, e: &PyErr) -> bool {
    e.is_instance_of::<PyAttributeError>(py) || e.is_instance_of::<PyOSError>(py)
}

// ------------------------------------------------------------------------------------ open

pub fn open(py: Python<'_>, src: &Bound<'_, PyAny>) -> PyResult<Package> {
    open_with(py, src, &DefaultRegistry, &mut Warnings::default())
}

/// Owns the Python-backed inputs for the duration of a detached open.
///
/// The interpreter token keeps the entire guard out of a detached closure. The Drop
/// implementation also prevents moving just the backing field into that closure.
pub(crate) struct AttachedStreamOwners<'py> {
    _attached: Python<'py>,
    backing: Vec<Blob>,
}

impl<'py> AttachedStreamOwners<'py> {
    pub(crate) fn new(py: Python<'py>, blobs: &[(String, Blob)]) -> Self {
        Self {
            _attached: py,
            backing: blobs.iter().map(|(_, blob)| blob.clone()).collect(),
        }
    }
}

impl Drop for AttachedStreamOwners<'_> {
    fn drop(&mut self) {
        self.backing.clear();
    }
}

/// [`open`] with the registry and load hook a Python `PartFactory` needs; both are called on
/// the opening thread, with the GIL released around the Rust work.
pub fn open_with(
    py: Python<'_>,
    src: &Bound<'_, PyAny>,
    registry: &(dyn PartRegistry + Sync),
    hook: &mut (dyn LoadHook + Send),
) -> PyResult<Package> {
    handle::ensure_unlocked()?;
    if src.is_instance_of::<PyString>() {
        let path: std::path::PathBuf = src.extract()?;
        let opts = OpenOptions {
            zip: zip_mode(py, Seek::File)?,
            ..OpenOptions::default()
        };
        return py
            .detach(|| Package::open_path_with(&path, registry, opts, hook))
            .map_err(|e| to_py_err(py, e));
    }
    let blobs = read_blobs(py, src, true)?;
    // Keep ownership of the Python buffers across the detached load. Otherwise a detached
    // thread can drop the last reference into PyO3's deferred-reference pool while another
    // thread forks, leaving the child with the pool mutex locked by a vanished thread.
    // Clone the shared handles only. The caller's buffers stay alive through part callbacks,
    // as in python-pptx's ZIP reader.
    let owners = AttachedStreamOwners::new(py, &blobs);
    let result =
        py.detach(|| Package::open_owned_blobs(blobs, registry, OpenOptions::default(), hook));
    drop(owners);
    result.map_err(|e| to_py_err(py, e))
}

/// These implementations expose no Python read callback, and their returned buffers can be
/// consumed as they arrive. Subclasses and wrappers keep ZipFile's exact read() requests.
fn is_builtin_source(py: Python<'_>, src: &Bound<'_, PyAny>) -> PyResult<bool> {
    let io = py.import("io")?;
    let cls = src.get_type();
    let file = io.getattr("FileIO")?;
    Ok(cls.is(&file)
        || cls.is(&io.getattr("BytesIO")?)
        || ((cls.is(&io.getattr("BufferedReader")?) || cls.is(&io.getattr("BufferedRandom")?))
            && src.getattr("raw")?.get_type().is(&file)))
}

fn read_blobs(
    py: Python<'_>,
    src: &Bound<'_, PyAny>,
    stream_builtin: bool,
) -> PyResult<Vec<(String, Blob)>> {
    let zf = ZIP_FILE
        .import(py, "zipfile", "ZipFile")?
        .call1((src, "r"))?;
    let budget = MemberBudget::new();
    let body = (|| {
        // Inspect the stream ZipFile actually reads, including files it opened for path-likes.
        let chunked = stream_builtin && is_builtin_source(py, &zf.getattr("fp")?)?;
        let mut blobs: Vec<(String, Option<Blob>)> = Vec::new();
        let mut index = FxHashMap::default();
        for name in zf.call_method0("namelist")?.try_iter()? {
            let name = name?;
            let text: String = name.extract()?;
            let uri = format!("/{text}");
            let i = *index.entry(uri.clone()).or_insert_with(|| {
                let i = blobs.len();
                blobs.push((uri, None));
                i
            });
            if let Some(old) = blobs[i].1.take() {
                budget.release(old.retained_bytes());
            }
            blobs[i].1 = Some(read_member(py, &zf, &name, &budget, chunked)?);
        }
        Ok(blobs
            .into_iter()
            .map(|(uri, blob)| (uri, blob.expect("each member was read")))
            .collect())
    })();
    finally(py, body, || zf.call_method0("close").map(drop))
}

fn read_member(
    py: Python<'_>,
    zf: &Bound<'_, PyAny>,
    name: &Bound<'_, PyAny>,
    budget: &MemberBudget,
    chunked: bool,
) -> PyResult<Blob> {
    if chunked {
        let entry = zf.call_method1("getinfo", (name,))?;
        let compressed = entry.getattr("compress_size")?.extract::<u64>()?;
        let method = entry.getattr("compress_type")?.extract::<u64>()?;
        if matches!(method, 0 | 8) {
            let declared = entry.getattr("file_size")?.extract::<u64>()?;
            if declared.max(compressed) > 1 << 20 {
                let fp = zf.call_method1("open", (name, "r"))?;
                let body = read_regular_member(py, &fp, budget, declared, compressed, method == 8);
                let mut closed = false;
                let result = finally(py, body, || {
                    fp.call_method0("close")?;
                    closed = true;
                    Ok(())
                });
                match result {
                    // A short read can encounter CRC before a later decompression error. Re-run
                    // zipfile's read() on this error path so it chooses the final exception.
                    Err(error) if closed && is_zip_decode_error(py, &error)? => {}
                    result => return result,
                }
            }
        }
    }
    let bytes = zf.call_method1("read", (name,))?.cast_into::<PyBytes>()?;
    budget
        .claim(bytes.as_bytes().len())
        .map_err(|e| to_py_err(py, e))?;
    Ok(Blob::shared(PyBackedBytes::from(bytes)))
}

const READ_PIECE: usize = 1 << 20;

fn read_regular_member(
    py: Python<'_>,
    fp: &Bound<'_, PyAny>,
    budget: &MemberBudget,
    declared: u64,
    compressed: u64,
    deflated: bool,
) -> PyResult<Blob> {
    // Python 3.9's zlib grows one output buffer by reallocating it. Keep that scratch small
    // when a short deflate stream expands into a large member we already allocated room for.
    let piece = if deflated && compressed < READ_PIECE as u64 && py.version_info() < (3, 10) {
        64 << 10
    } else {
        READ_PIECE
    };
    let len = usize::try_from(declared).unwrap_or(usize::MAX);
    if let Err(error) = budget.claim(len) {
        // A forged directory size can overstate the output. Count actual bytes with bounded
        // scratch space and retry the whole read only if they fit the remaining budget.
        let mut remaining = budget.remaining();
        loop {
            let chunk = fp.call_method1("read", (piece,))?.cast_into::<PyBytes>()?;
            let read = chunk.as_bytes().len();
            if read == 0 {
                return Err(pyo3::exceptions::PyEOFError::new_err(()));
            }
            let Some(left) = remaining.checked_sub(read) else {
                return Err(to_py_err(py, error));
            };
            remaining = left;
        }
    }
    let body = PyBytes::new_with(py, len, |out| {
        let mut written = 0;
        while written < len {
            let chunk = fp.call_method1("read", (piece,))?.cast_into::<PyBytes>()?;
            let bytes = chunk.as_bytes();
            if bytes.is_empty() || bytes.len() > len - written {
                return Err(pyo3::exceptions::PyEOFError::new_err(()));
            }
            out[written..written + bytes.len()].copy_from_slice(bytes);
            written += bytes.len();
        }
        if !fp
            .call_method1("read", (1,))?
            .cast_into::<PyBytes>()?
            .as_bytes()
            .is_empty()
        {
            return Err(pyo3::exceptions::PyEOFError::new_err(()));
        }
        if deflated {
            // Bounded ZipExtFile reads stop at its advertised output length. The unbounded read
            // also checks the compressed bytes it pulled in that call, including a damaged suffix.
            let decoder = fp.getattr("_decompressor")?;
            while !decoder.getattr("eof")?.is_truthy()? {
                let mut input = decoder.getattr("unconsumed_tail")?.cast_into::<PyBytes>()?;
                if input.as_bytes().is_empty() {
                    if fp.getattr("_compress_left")?.extract::<u64>()? == 0 {
                        break;
                    }
                    input = fp
                        .call_method1("_read2", (piece,))?
                        .cast_into::<PyBytes>()?;
                }
                decoder.call_method1("decompress", (input, piece))?;
            }
        }
        Ok(())
    });
    match body {
        Ok(bytes) => Ok(Blob::shared(PyBackedBytes::from(bytes))),
        Err(error) => {
            budget.release(len);
            Err(error)
        }
    }
}

/// `_ZipPkgReader._blobs`: `{PackURI("/" + name): z.read(name)}` for a path or stream.
pub fn read_blob_dict(py: Python<'_>, src: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let dict = pyo3::types::PyDict::new(py);
    for (uri, blob) in read_blobs(py, src, false)? {
        let backing = blob
            .backing::<PyBackedBytes>()
            .expect("whole reads keep Python bytes");
        dict.set_item(
            crate::values::pack_uri(py, &uri)?,
            backing.into_pyobject(py)?,
        )?;
    }
    Ok(dict.into_any().unbind())
}

// ------------------------------------------------------------------------------------ save

enum Mode<'py> {
    Seekable,
    /// `tell()` works, `seek()` does not: data descriptors, positions from `tell()`.
    TellOnly,
    /// No `tell()`: zipfile's `_Tellable` wrapper counts what `write()` returns.
    Tellable(Bound<'py, PyAny>),
}

struct Entry<'py> {
    info: MemberInfo,
    flags: u16,
    header_offset: Bound<'py, PyAny>,
}

/// An exact `int` that fits `u64`: the only positions handled without Python's arithmetic.
fn small(v: &Bound<'_, PyAny>) -> Option<u64> {
    if v.is_exact_instance_of::<PyInt>() {
        v.extract().ok()
    } else {
        None
    }
}

/// `v > limit` as Python evaluates it.
fn above(v: &Bound<'_, PyAny>, limit: u64) -> PyResult<bool> {
    match small(v) {
        Some(n) => Ok(n > limit),
        None => v.gt(limit),
    }
}

/// `struct.pack(fmt, v)` for one integer field: the value or the `struct.error` zipfile gets.
fn pack<const N: usize>(py: Python<'_>, fmt: &str, v: &Bound<'_, PyAny>) -> PyResult<[u8; N]> {
    let stock = STRUCT_PACK.get_or_try_init(py, || {
        let current = py.import("_struct")?.getattr("pack")?;
        if !is_struct_builtin(py, &current)? {
            return Err(PyRuntimeError::new_err(
                "native ZIP needs the builtin _struct.pack",
            ));
        }
        Ok(current.unbind())
    })?;
    let packed = stock.bind(py).call1((fmt, v))?.cast_into::<PyBytes>()?;
    let data = packed.as_bytes();
    packed_field(data).map_err(|_| {
        PyValueError::new_err(format!(
            "struct.pack({fmt:?}) returned {} bytes, expected {N}",
            data.len()
        ))
    })
}

fn packed_field<const N: usize>(data: &[u8]) -> Result<[u8; N], std::array::TryFromSliceError> {
    data.try_into()
}

fn is_struct_builtin(py: Python<'_>, value: &Bound<'_, PyAny>) -> PyResult<bool> {
    Ok(value.is_instance_of::<PyCFunction>()
        && value.getattr("__name__")?.eq("pack")?
        && value.getattr("__self__")?.is(py.import("_struct")?))
}

/// Native ZIP records use Rust packing. Let zipfile write them if its packer has been replaced.
pub(crate) fn zipfile_packer_is_stock(py: Python<'_>) -> PyResult<bool> {
    let live = py.import("zipfile")?.getattr("struct")?.getattr("pack")?;
    if let Some(stock) = STRUCT_PACK.get(py) {
        return Ok(live.is(stock.bind(py)));
    }
    if !is_struct_builtin(py, &live)? {
        return Ok(false);
    }
    let stock = STRUCT_PACK.get_or_init(py, || live.clone().unbind());
    Ok(live.is(stock.bind(py)))
}

fn pack_u32(py: Python<'_>, v: &Bound<'_, PyAny>) -> PyResult<u32> {
    match small(v) {
        Some(n) if n <= u64::from(u32::MAX) => Ok(n as u32),
        _ => pack(py, "<L", v).map(u32::from_le_bytes),
    }
}

fn pack_u64(py: Python<'_>, v: &Bound<'_, PyAny>) -> PyResult<u64> {
    match small(v) {
        Some(n) => Ok(n),
        None => pack(py, "<Q", v).map(u64::from_le_bytes),
    }
}

fn check_header_u16(py: Python<'_>, len: usize) -> PyResult<()> {
    if len > usize::from(u16::MAX) {
        let _ = pack::<2>(py, "<H", &len.into_pyobject(py)?.into_any())?;
    }
    Ok(())
}

/// A `ZipFile(file, "w", ZIP_DEFLATED)` in progress. Positions are the objects `tell()`
/// returned, as zipfile keeps them: arithmetic, comparison and `struct.pack` on them raise
/// what zipfile raises for a float, a negative number or an `int` subclass.
struct Sink<'py> {
    py: Python<'py>,
    fp: Option<Bound<'py, PyAny>>,
    /// zipfile opened the file itself (`_filePassed == 0`) and closes it.
    owned: bool,
    mode: Mode<'py>,
    start_dir: Bound<'py, PyAny>,
    entries: Vec<Entry<'py>>,
    /// `ZipFile.NameToInfo`: the members written completely.
    names: FxHashSet<String>,
}

impl<'py> Sink<'py> {
    /// `ZipFile.__init__` for mode `"w"`.
    fn open(py: Python<'py>, file: &Bound<'py, PyAny>) -> PyResult<Sink<'py>> {
        let mut file = file.clone();
        if file.is_instance(PATH_LIKE.import(py, "os", "PathLike")?)? {
            file = FSPATH.import(py, "os", "fspath")?.call1((&file,))?;
        }
        let owned = file.is_instance_of::<PyString>();
        let fp = if owned {
            open_for_write(py, &file)?
        } else {
            match file.getattr("name") {
                Ok(_) => {}
                Err(e) if e.is_instance_of::<pyo3::exceptions::PyAttributeError>(py) => {}
                Err(e) => return Err(e),
            }
            file
        };
        let mode = (|| match fp.call_method0("tell") {
            Err(e) if is_os_or_attribute(py, &e) => {
                let zero = 0u64.into_pyobject(py)?.into_any();
                Ok((Mode::Tellable(zero.clone()), zero))
            }
            Err(e) => Err(e),
            Ok(start) => match fp.call_method1("seek", (&start,)) {
                Err(e) if is_os_or_attribute(py, &e) => Ok((Mode::TellOnly, start)),
                Err(e) => Err(e),
                Ok(_) => Ok((Mode::Seekable, start)),
            },
        })();
        match mode {
            Ok((mode, start_dir)) => Ok(Sink {
                py,
                fp: Some(fp),
                owned,
                mode,
                start_dir,
                entries: Vec::new(),
                names: FxHashSet::default(),
            }),
            Err(e) if owned => finally(py, Err(e), || fp.call_method0("close").map(drop)),
            Err(e) => Err(e),
        }
    }

    fn fp(&self) -> &Bound<'py, PyAny> {
        self.fp.as_ref().expect("used only while open")
    }

    fn write(&mut self, data: &[u8]) -> PyResult<()> {
        self.write_bytes(PyBytes::new(self.py, data))
    }

    /// `write(data)` with `data` given up first: it is copied into the `bytes` object and freed
    /// before the stream is called, so a save that waits in `write` holds the member once.
    fn write_owned(&mut self, data: Vec<u8>) -> PyResult<()> {
        let bytes = bytes_consuming(self.py, data)?;
        self.write_bytes(bytes)
    }

    fn write_bytes(&mut self, bytes: Bound<'py, PyBytes>) -> PyResult<()> {
        let n = self.fp().call_method1("write", (bytes,))?;
        if let Mode::Tellable(offset) = &mut self.mode {
            *offset = IADD
                .import(self.py, "operator", "iadd")?
                .call1((&*offset, n))?;
        }
        Ok(())
    }

    fn tell(&self) -> PyResult<Bound<'py, PyAny>> {
        match &self.mode {
            Mode::Tellable(offset) => Ok(offset.clone()),
            _ => self.fp().call_method0("tell"),
        }
    }

    fn seek(&self, pos: &Bound<'py, PyAny>) -> PyResult<()> {
        self.fp().call_method1("seek", (pos,)).map(drop)
    }

    fn seekable(&self) -> bool {
        matches!(self.mode, Mode::Seekable)
    }

    /// `ZipFile._open_to_write`: the member's local header. `info.file_size` is what
    /// `zinfo.file_size` held when it was written.
    fn begin_member(&mut self, info: &MemberInfo) -> PyResult<(u16, bool, Bound<'py, PyAny>)> {
        let zip64 = info.local_zip64();
        let flags = if self.seekable() {
            0
        } else {
            FLAG_DATA_DESCRIPTOR
        };
        if self.seekable() {
            self.seek(&self.start_dir)?;
        }
        let header_offset = self.tell()?;
        if self.names.contains(&info.name) {
            zipmode::warn_duplicate_name(self.py, &info.name)?;
        }
        check_header_u16(self.py, info.name_and_flags().0.len())?;
        let header = try_local_header(info, flags, 0, 0, info.file_size, zip64)
            .map_err(|e| to_py_err(self.py, e))?;
        self.write(&header)?;
        Ok((flags, zip64, header_offset))
    }

    /// `writestr(name, blob)`: `_open_to_write`, then `dest.write(blob)` inside `with`, whose
    /// exit closes the member even when the write failed.
    fn writestr(&mut self, mut m: Deflated) -> PyResult<()> {
        let info = m.info();
        let (flags, zip64, header_offset) = self.begin_member(&info)?;
        let body = if m.split > COPY_STEP {
            let flushed = m.data.split_off(m.split);
            let body = self.write_owned(std::mem::replace(&mut m.data, flushed));
            m.split = 0;
            body
        } else {
            self.write(&m.data[..m.split])
        };
        finally(self.py, body, || {
            self.write(&m.data[m.split..])?;
            self.close_member(info, flags, zip64, header_offset)
        })
    }

    fn writestr_shared(&mut self, name: &str, shared: Arc<SharedDeflate>) -> PyResult<()> {
        let encoded = shared.encode(self.py)?;
        let body = encoded.body.bind(self.py).clone();
        let flush = encoded.flush.bind(self.py).clone();
        let mut info = MemberInfo::new(name, shared.blob.len() as u64);
        info.crc = encoded.crc;
        info.csize = (body.as_bytes().len() + flush.as_bytes().len()) as u64;
        let (flags, zip64, header_offset) = self.begin_member(&info)?;
        let body = self.write_bytes(body);
        drop(shared);
        finally(self.py, body, || {
            self.write_bytes(flush)?;
            self.close_member(info, flags, zip64, header_offset)
        })
    }

    /// `writestr(name, data)` for a `data` Python holds, in the order `ZipFile` takes: a `str`
    /// is encoded, `len(data)` is the declared size, the header is written, and only then is
    /// `data` read (`_ZipWriteFile.write`: a buffer, counted before its CRC). A failure there
    /// leaves the member closed over what was counted.
    fn write_live(&mut self, name: &str, data: &Bound<'py, PyAny>) -> PyResult<()> {
        let mut data = data.clone();
        if data.is_instance_of::<PyString>() {
            data = data.call_method1("encode", ("utf-8",))?;
        }
        let declared = data.len()? as u64;
        let py = self.py;
        let mut info = MemberInfo::new(name, declared);
        let (flags, zip64, header_offset) = self.begin_member(&info)?;
        info.file_size = 0;
        let zlib = py.import("zlib")?;
        let compressor = zlib.call_method1("compressobj", (-1, 8, -15))?;
        let body = (|| {
            let input = if data.is_instance_of::<PyBytes>()
                || data.is_instance_of::<pyo3::types::PyByteArray>()
            {
                info.file_size = data.len()? as u64;
                data.clone()
            } else {
                let view = pyo3::types::PyMemoryView::from(&data)?.into_any();
                info.file_size = view.getattr("nbytes")?.extract()?;
                view
            };
            info.crc = zlib.call_method1("crc32", (&input, 0))?.extract()?;
            let compressed = compressor
                .call_method1("compress", (&input,))?
                .cast_into::<PyBytes>()?;
            drop(input);
            info.csize = compressed.as_bytes().len() as u64;
            self.write_bytes(compressed)
        })();
        finally(py, body, || {
            let flushed = compressor.call_method0("flush")?.cast_into::<PyBytes>()?;
            info.csize += flushed.as_bytes().len() as u64;
            self.write_bytes(flushed)?;
            self.close_member(info, flags, zip64, header_offset)
        })
    }

    /// `_ZipWriteFile.close`.
    fn close_member(
        &mut self,
        info: MemberInfo,
        flags: u16,
        zip64: bool,
        header_offset: Bound<'py, PyAny>,
    ) -> PyResult<()> {
        let legacy = self.py.version_info() < (3, 11);
        if !zip64 && (!legacy || flags & FLAG_DATA_DESCRIPTOR == 0) {
            if info.file_size > ZIP64_LIMIT {
                return Err(PyRuntimeError::new_err(if legacy {
                    "File size unexpectedly exceeded ZIP64 limit"
                } else {
                    "File size too large, try using force_zip64"
                }));
            }
            if info.csize > ZIP64_LIMIT {
                return Err(PyRuntimeError::new_err(if legacy {
                    "Compressed size unexpectedly exceeded ZIP64 limit"
                } else {
                    "Compressed size too large, try using force_zip64"
                }));
            }
        }
        if flags & FLAG_DATA_DESCRIPTOR != 0 {
            if !zip64 {
                for size in [info.csize, info.file_size] {
                    if size > u64::from(u32::MAX) {
                        pack_u32(self.py, &size.into_pyobject(self.py)?.into_any())?;
                    }
                }
            }
            self.write(&data_descriptor(&info, zip64))?;
            self.start_dir = self.tell()?;
        } else {
            self.start_dir = self.tell()?;
            self.seek(&header_offset)?;
            check_header_u16(self.py, info.name_and_flags().0.len())?;
            let header = try_local_header(&info, 0, info.crc, info.csize, info.file_size, zip64)
                .map_err(|e| to_py_err(self.py, e))?;
            self.write(&header)?;
            self.seek(&self.start_dir)?;
        }
        self.names.insert(info.name.clone());
        self.entries.push(Entry {
            info,
            flags,
            header_offset,
        });
        Ok(())
    }

    /// `ZipFile.close`.
    fn close(&mut self) -> PyResult<()> {
        if self.fp.is_none() {
            return Ok(());
        }
        let body = (|| {
            if self.seekable() {
                self.seek(&self.start_dir)?;
            }
            self.write_end_record()
        })();
        let fp = self.fp.take().expect("checked above");
        finally(self.py, body, || {
            if self.owned {
                fp.call_method0("close")?;
            }
            Ok(())
        })
    }

    /// `ZipFile._write_end_record`.
    fn write_end_record(&mut self) -> PyResult<()> {
        let py = self.py;
        let entries = std::mem::take(&mut self.entries);
        for e in &entries {
            let offset = if above(&e.header_offset, ZIP64_LIMIT)? {
                Offset::Zip64(pack_u64(py, &e.header_offset)?)
            } else {
                Offset::Plain(pack_u32(py, &e.header_offset)?)
            };
            check_header_u16(py, e.info.name_and_flags().0.len())?;
            let (central, extra) = zipio::try_central_entry_at(&e.info, e.flags, offset)
                .map_err(|e| to_py_err(py, e))?;
            self.write(&central)?;
            self.write(e.info.name_and_flags().0)?;
            self.write(&extra)?;
            self.write(b"")?;
        }
        let pos2 = self.tell()?;
        let count = entries.len() as u64;
        let mut size = pos2.sub(&self.start_dir)?;
        let mut offset = self.start_dir.clone();
        let mut count_field = count;
        if count > ZIP_FILECOUNT_LIMIT || above(&offset, ZIP64_LIMIT)? || above(&size, ZIP64_LIMIT)?
        {
            let record = zipio::end_record64(count, pack_u64(py, &size)?, pack_u64(py, &offset)?);
            self.write(&record)?;
            self.write(&zipio::end_locator64(pack_u64(py, &pos2)?))?;
            let min = MIN.import(py, "builtins", "min")?;
            count_field = count.min(0xFFFF);
            size = min.call1((&size, u64::from(u32::MAX)))?;
            offset = min.call1((&offset, u64::from(u32::MAX)))?;
        }
        let end = zipio::end_record(
            count_field as u16,
            pack_u32(py, &size)?,
            pack_u32(py, &offset)?,
        );
        self.write(&end)?;
        self.write(b"")?;
        self.fp().call_method0("flush").map(drop)
    }
}

const COPY_STEP: usize = 1 << 20;

/// A compressed member that lives as long as a writer needs its payload. The immutable input
/// keeps its address from being reused for another blob while other writers can find this entry.
pub(crate) struct SharedDeflate {
    blob: Blob,
    encoded: PyOnceLock<EncodedDeflate>,
    registration: DeflateRegistration,
}

struct EncodedDeflate {
    crc: u32,
    body: Py<PyBytes>,
    flush: Py<PyBytes>,
}

impl SharedDeflate {
    pub(crate) fn new(blob: Blob, registration: DeflateRegistration) -> Self {
        Self {
            blob,
            encoded: PyOnceLock::new(),
            registration,
        }
    }

    fn encode(&self, py: Python<'_>) -> PyResult<&EncodedDeflate> {
        self.encoded.get_or_try_init(py, || {
            let Deflated {
                crc,
                mut data,
                split,
                ..
            } = py.detach(|| Deflated::new("", &self.blob));
            let flush = PyBytes::new(py, &data.split_off(split)).unbind();
            let body = bytes_consuming(py, data)?.unbind();
            Ok(EncodedDeflate { crc, body, flush })
        })
    }
}

impl Drop for SharedDeflate {
    fn drop(&mut self) {
        self.registration.remove(self);
    }
}

/// Copy a large member into Python bytes, releasing the source pages as they are copied on
/// platforms that support it.
fn bytes_consuming(py: Python<'_>, mut data: Vec<u8>) -> PyResult<Bound<'_, PyBytes>> {
    let len = data.len();
    if len <= COPY_STEP {
        return Ok(PyBytes::new(py, &data));
    }
    // SAFETY: a null buffer asks for a `bytes` object of `len` bytes left unwritten, which the
    // loop below fills completely, through the pointer and not through a reference, before
    // anything can read it. Nothing in it runs Python code.
    let object = unsafe {
        let made = pyo3::ffi::PyBytes_FromStringAndSize(std::ptr::null(), len as isize);
        Bound::from_owned_ptr_or_err(py, made)?.cast_into::<PyBytes>()?
    };
    // SAFETY: the object is new and not shared, so nothing else reads or writes its buffer.
    unsafe {
        let to = pyo3::ffi::PyBytes_AsString(object.as_ptr()).cast::<u8>();
        zipio::small_pages(to, len);
        let mut end = len;
        while end > 0 {
            let start = end.saturating_sub(COPY_STEP);
            std::ptr::copy_nonoverlapping(data.as_ptr().add(start), to.add(start), end - start);
            zipio::release_pages(&mut data[start..end]);
            end = start;
        }
    }
    Ok(object)
}

/// `io.open(file, "w+b")`, retried as `"wb"` on `OSError` as `ZipFile.__init__` does. The
/// retry runs after its `except` block was left (`continue`), so nothing is chained.
fn open_for_write<'py>(py: Python<'py>, file: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let io_open = IO_OPEN.import(py, "io", "open")?;
    match io_open.call1((file, "w+b")) {
        Err(e) if e.is_instance_of::<PyOSError>(py) => io_open.call1((file, "wb")),
        other => other,
    }
}

/// What a save asks of the package it writes when Python is in the way.
pub trait SaveHooks {
    /// The parts whose bytes Python computes (a `blob` of its own, or a value that is not
    /// bytes), among `parts`, when the save starts.
    fn custom(&mut self, _py: Python<'_>, _parts: &[PartId]) -> PyResult<Vec<PartId>> {
        Ok(Vec::new())
    }

    /// Whether the bytes of `id` are Python's now; asked again at the part's turn once the
    /// package has changed.
    fn is_custom(&mut self, _py: Python<'_>, _id: PartId) -> PyResult<bool> {
        Ok(false)
    }

    /// `part.blob` of a part for which [`SaveHooks::is_custom`] holds.
    fn blob<'py>(&mut self, py: Python<'py>, _id: PartId) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyBytes::new(py, b"").into_any())
    }

    /// The package holds copies of parts of other packages, which change without this
    /// package's write count moving: nothing is built ahead and each is brought up to date
    /// before a member is written.
    fn volatile(&self) -> bool {
        false
    }

    fn refresh(&mut self, _py: Python<'_>) -> PyResult<()> {
        Ok(())
    }

    fn check_content_types(&self) -> bool {
        false
    }

    fn validate_content_types(&mut self, _py: Python<'_>, _parts: &[PartId]) -> PyResult<()> {
        Ok(())
    }
}

struct Plain;

impl SaveHooks for Plain {}

/// The members of a save deflated ahead: the window built last, and the package's write count
/// when it was.
struct Ahead {
    enabled: bool,
    writes: u64,
    end: usize,
    queue: std::vec::IntoIter<CoreResult<Option<Deflated>>>,
}

impl Ahead {
    /// The member of `turn` as built ahead; a window is built when the last one is used up and
    /// the package is still as it was when that one was built.
    fn next(
        &mut self,
        py: Python<'_>,
        handle: &Handle,
        plan: &SavePlan,
        turn: usize,
        parallel: bool,
    ) -> PyResult<Option<CoreResult<Option<Deflated>>>> {
        if self.enabled && handle.writes() != self.writes {
            self.enabled = false;
            self.queue = Vec::new().into_iter();
        }
        if self.enabled && turn >= self.end {
            handle.read_detached(py, |pkg| {
                if handle.writes() != self.writes {
                    self.enabled = false;
                } else {
                    self.fill(pkg, plan, turn, parallel);
                }
                Ok(())
            })?;
        }
        Ok(self.queue.next())
    }

    fn fill(&mut self, pkg: &Package, plan: &SavePlan, from: usize, parallel: bool) {
        self.end = pkg.save_window(plan, from);
        self.queue = pkg
            .save_members_in(plan, from..self.end, parallel)
            .into_iter();
    }
}

/// `Package.save(file)`: `PackageWriter._write` over `_ZipPkgWriter`.
pub fn save(py: Python<'_>, handle: &Handle, file: &Bound<'_, PyAny>) -> PyResult<()> {
    save_with(py, handle, file, &mut Plain)
}

/// [`save`] where `hooks` stands for what upstream does through Python: each part whose bytes
/// it computes is written when its member's turn comes, outside every lock, from the value
/// `PackageWriter._write_parts` reads as `part.blob` and in the phases `ZipFile.writestr`
/// takes with it.
pub fn save_with(
    py: Python<'_>,
    handle: &Handle,
    file: &Bound<'_, PyAny>,
    hooks: &mut dyn SaveHooks,
) -> PyResult<()> {
    handle::ensure_unlocked()?;
    let writes = handle.writes();
    let reachable = handle.read(py, |pkg| Ok(pkg.iter_parts()))?;
    let custom: FxHashSet<PartId> = hooks.custom(py, &reachable)?.into_iter().collect();
    let volatile = hooks.volatile();
    let (mut plan, parallel, mut ahead) = handle.read_detached(py, |pkg| {
        let mut plan = pkg.save_plan();
        plan.defer(custom.iter().copied());
        plan.defer_large_blobs();
        let parallel = !volatile && pkg.save_parallel(&plan, None);
        let mut ahead = Ahead {
            enabled: !volatile && handle.writes() == writes,
            writes,
            end: 0,
            queue: Vec::new().into_iter(),
        };
        if ahead.enabled && !plan.members().is_empty() {
            ahead.fill(pkg, &plan, 0, parallel);
        }
        Ok((plan, parallel, ahead))
    })?;
    let order = plan.members().to_vec();
    let mut zipf: Option<Sink<'_>> = None;
    let body = (|| {
        'members: for (turn, member) in order.iter().copied().enumerate() {
            if hooks.check_content_types() && member == SaveMember::ContentTypes {
                if zipf.is_none() {
                    zipf = Some(Sink::open(py, file)?);
                }
                hooks.validate_content_types(py, &reachable)?;
            }
            let ready = ahead.next(py, handle, &plan, turn, parallel)?;
            if volatile {
                hooks.refresh(py)?;
            }
            let mut ready = ready;
            let deflated = loop {
                let stamp = handle.writes();
                let unchanged = !volatile && stamp == ahead.writes;
                if let SaveMember::Blob(id) = member {
                    let live = if unchanged {
                        custom.contains(&id)
                    } else {
                        hooks.is_custom(py, id)?
                    };
                    if live {
                        // `phys_writer.write(part.partname, part.blob)`: the name first.
                        let name = handle.read_detached(py, |pkg| {
                            Ok(pkg.try_part(id)?.partname().membername().to_owned())
                        })?;
                        let value = hooks.blob(py, id)?;
                        if zipf.is_none() {
                            zipf = Some(Sink::open(py, file)?);
                        }
                        zipf.as_mut()
                            .expect("opened above")
                            .write_live(&name, &value)?;
                        continue 'members;
                    }
                    plan.undefer(id);
                    if unchanged && matches!(&ready, Some(Ok(None))) {
                        let large = handle.read_detached(py, |pkg| {
                            if handle.writes() != stamp {
                                return Ok(None);
                            }
                            let part = pkg.try_part(id)?;
                            Ok(plan.deferred_large_blob(part).map(|blob| {
                                (part.partname().membername().to_owned(), blob.clone())
                            }))
                        })?;
                        if let Some((name, blob)) = large {
                            let shared = handle.deflate_for_write(py, blob);
                            if zipf.is_none() {
                                zipf = Some(Sink::open(py, file)?);
                            }
                            zipf.as_mut()
                                .expect("opened above")
                                .writestr_shared(&name, shared)?;
                            continue 'members;
                        }
                        ready = None;
                    }
                }
                match ready.take() {
                    Some(Ok(mut ready)) if unchanged => {
                        if let Some(member) = ready.as_mut() {
                            member.commit();
                        }
                        break ready;
                    }
                    _ => {
                        if let Some(deflated) = handle.read_detached(py, |pkg| {
                            if matches!(member, SaveMember::Blob(_)) && handle.writes() != stamp {
                                return Ok(None);
                            }
                            pkg.save_member(&plan, member).map(Some)
                        })? {
                            break deflated;
                        }
                    }
                }
            };
            let Some(deflated) = deflated else { continue };
            if zipf.is_none() {
                zipf = Some(Sink::open(py, file)?);
            }
            zipf.as_mut().expect("opened above").writestr(deflated)?;
        }
        Ok(())
    })();
    finally(py, body, || {
        if zipf.is_none() {
            zipf = Some(Sink::open(py, file)?);
        }
        zipf.as_mut().expect("opened above").close()
    })
}

#[cfg(test)]
mod tests {
    use super::packed_field;

    #[test]
    fn invalid_packed_field_length_returns_an_error() {
        for data in [&[][..], &[0; 5][..]] {
            assert!(packed_field::<4>(data).is_err());
        }
        assert_eq!(packed_field::<4>(&[1, 2, 3, 4]).unwrap(), [1, 2, 3, 4]);
    }
}
