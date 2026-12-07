//! The running interpreter's `zipfile` behaviour, detected once by running it, so a package
//! opens or fails as python-pptx would on this Python.

use std::ffi::CString;

use pyo3::exceptions::PyUserWarning;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyString};
use rusty_pptx_core::opc::{Overlap, Seek, Ties, ZipMode};

static DETECTED: PyOnceLock<ZipMode> = PyOnceLock::new();
/// Where `ZipFile._writecheck`'s `stacklevel=3` warning is attributed on this interpreter.
static DUP_SITE: PyOnceLock<(Py<PyString>, i64)> = PyOnceLock::new();

const PROBE: &str = r#"
import io, struct, warnings, zipfile, zlib

def _archive(entries, cd_extra=()):
    out, cd = bytearray(), bytearray()
    for name, data, csize in entries:
        n = name.encode()
        cd += struct.pack("<4s4B4HL2L5H2L", b"PK\x01\x02", 20, 3, 20, 0, 0, 0, 0, 33,
                          zlib.crc32(data), csize, len(data), len(n), 0, 0, 0, 0, 0, len(out)) + n
        out += struct.pack("<4s2B4HL2L2H", b"PK\x03\x04", 20, 0, 0, 0, 0, 33,
                           zlib.crc32(data), csize, len(data), len(n), 0) + n + data
    for i in cd_extra:
        cd += cd[i[0]:i[1]]
    count = len(entries) + len(cd_extra)
    return bytes(out + cd + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, count, count,
                                        len(cd), len(out), 0))

def detect():
    overlap = "unchecked"
    long = _archive([("a", b"x", 40), ("b", b"y", 1)])
    try:
        zipfile.ZipFile(io.BytesIO(long)).read("a")
    except zipfile.BadZipFile:
        overlap = "strict"
    except Exception:
        pass
    first = 46 + 1
    shared = _archive([("a", b"x", 1)], cd_extra=[(0, first)])
    z = zipfile.ZipFile(io.BytesIO(shared))
    infos = z.infolist()
    ties = "earlier"
    if getattr(infos[1], "_end_offset", None) == infos[1].header_offset:
        ties = "later"
    if overlap == "strict":
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            try:
                z.open(infos[1] if ties == "later" else infos[0]).close()
            except UserWarning:
                overlap = "warn"
            except zipfile.BadZipFile:
                pass
    bad_magic = bytearray(_archive([("a", b"x", 1)]))
    at = bytes(bad_magic).index(b"PK\x01\x02")
    bad_magic[at + 3] ^= 0xFF
    strict_is_zipfile = not zipfile.is_zipfile(io.BytesIO(bytes(bad_magic)))
    member = zipfile.ZipInfo("a")
    member.extra = struct.pack("<HHBI", 0x7075, 6, 1, zlib.crc32(b"a")) + b"b"
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(member, b"")
    with zipfile.ZipFile(stream) as archive:
        unicode_path = archive.namelist() == ["b"]
    return overlap, ties, hasattr(zipfile, "ZIP_ZSTANDARD"), strict_is_zipfile, unicode_path

def duplicate_name_site():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with zipfile.ZipFile(io.BytesIO(), "w") as z:
            z.writestr("a", b"")
            z.writestr("a", b"")
    return caught[0].filename, caught[0].lineno
"#;

/// Runs the probe once; module init calls it so later opens never run `zipfile`.
pub fn detect(py: Python<'_>) -> PyResult<()> {
    DETECTED.get_or_try_init(py, || probe(py))?;
    duplicate_site(py).map(drop)
}

fn probe_module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    let code = CString::new(PROBE).expect("no NUL in the probe");
    crate::kit::source::module(
        py,
        &code,
        c"rusty_pptx_zip_probe.py",
        c"rusty_pptx_zip_probe",
    )
}

fn duplicate_site(py: Python<'_>) -> PyResult<&'static (Py<PyString>, i64)> {
    DUP_SITE.get_or_try_init(py, || {
        let (file, line): (Bound<'_, PyString>, i64) = probe_module(py)?
            .getattr("duplicate_name_site")?
            .call0()?
            .extract()?;
        Ok((file.unbind(), line))
    })
}

/// `warnings.warn("Duplicate name: %r" % name, stacklevel=3)` as `ZipFile._writecheck` makes
/// it: the same text and category, attributed to the same line of `zipfile` with its
/// `__warningregistry__`, so filters, `-W error` and once-per-location rules see no difference.
pub fn warn_duplicate_name(py: Python<'_>, name: &str) -> PyResult<()> {
    let (file, line) = duplicate_site(py)?;
    let zipfile = py.import("zipfile")?;
    let globals = zipfile.dict();
    let registry = globals.call_method1("setdefault", ("__warningregistry__", PyDict::new(py)))?;
    let message = format!("Duplicate name: {}", PyString::new(py, name).repr()?);
    let kwargs = PyDict::new(py);
    kwargs.set_item("module", "zipfile")?;
    kwargs.set_item("registry", registry)?;
    kwargs.set_item("module_globals", globals)?;
    py.import("warnings")?.call_method(
        "warn_explicit",
        (message, py.get_type::<PyUserWarning>(), file, *line),
        Some(&kwargs),
    )?;
    Ok(())
}

fn probe(py: Python<'_>) -> PyResult<ZipMode> {
    let module = probe_module(py)?;
    let (overlap, ties, zstd, strict_is_zipfile, unicode_path): (String, String, bool, bool, bool) =
        module.getattr("detect")?.call0()?.extract()?;
    let ties = if ties == "later" {
        Ties::LaterEntry
    } else {
        Ties::EarlierEntry
    };
    let overlap = match overlap.as_str() {
        "strict" => Overlap::Strict,
        "warn" => Overlap::WarnShared,
        _ => Overlap::Unchecked,
    };
    Ok(ZipMode {
        overlap,
        ties,
        zstd,
        strict_is_zipfile,
        unicode_path,
        seek: Seek::Memory,
    })
}

/// The interpreter's `zipfile` mode for an object of `seek` kind.
pub fn zip_mode(py: Python<'_>, seek: Seek) -> PyResult<ZipMode> {
    Ok(ZipMode {
        seek,
        ..*DETECTED.get_or_try_init(py, || probe(py))?
    })
}
