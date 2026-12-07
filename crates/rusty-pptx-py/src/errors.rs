//! `Error` to `PyErr`: stdlib classes exactly as python-pptx raises them, the `rusty_pptx.exc`
//! classes, same-named stand-ins for lxml and Pillow errors, and Python exceptions restored as
//! they were raised.

use std::io;

use pyo3::PyTypeInfo;
use pyo3::exceptions::{
    PyAttributeError, PyEOFError, PyException, PyIndexError, PyKeyError, PyMemoryError,
    PyModuleNotFoundError, PyNotImplementedError, PyOSError, PyOverflowError, PyRuntimeError,
    PySyntaxError, PyTypeError, PyUnicodeDecodeError, PyValueError,
};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyTuple, PyType};
use rusty_pptx_core::error::Error;

const ENOENT: i32 = 2;

static PACKAGE_NOT_FOUND: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static INVALID_XML: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static BAD_ZIP: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static ZLIB: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static LZMA: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static ZSTD: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static STRERROR: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

pub fn to_py_err(py: Python<'_>, e: Error) -> PyErr {
    let raised = match e {
        Error::PackageNotFound(m) => instance(
            py,
            &PACKAGE_NOT_FOUND,
            "rusty_pptx.exc",
            "PackageNotFoundError",
            m,
        ),
        Error::InvalidXml(m) => instance(py, &INVALID_XML, "rusty_pptx.exc", "InvalidXmlError", m),
        Error::XmlSyntax {
            msg,
            line,
            col,
            code,
            log,
            input,
        } => {
            rusty_pptx_core::xml::diaglog::record(log);
            match input {
                Some(bytes) => {
                    let replay = pyo3::types::PyBytes::new(py, &bytes).into_any();
                    xml_syntax_error(py, &msg, line, col, code, Some(&replay))
                }
                None => xml_syntax_error(py, &msg, line, col, code, None),
            }
        }
        Error::UnidentifiedImage(m) => foreign_error(py, Foreign::UnidentifiedImage, m),
        Error::BadZip(m) => instance(py, &BAD_ZIP, "zipfile", "BadZipFile", m),
        Error::FileNotFound(path) => os_error(py, ENOENT, Some(path)),
        Error::Value(m) => return PyValueError::new_err(m),
        Error::Key(m) => return PyKeyError::new_err(m),
        Error::Index(m) => return PyIndexError::new_err(m),
        Error::Type(m) => return PyTypeError::new_err(m),
        Error::Attribute(m) => return PyAttributeError::new_err(m),
        Error::NoElementAttribute { attr, .. } => return no_element_attribute(py, &attr, None),
        Error::NoSetter { attr, class } => {
            return PyAttributeError::new_err(match py.version_info() {
                v if v < (3, 10) => "can't set attribute".to_owned(),
                v if v < (3, 11) => format!("can't set attribute '{attr}'"),
                _ => format!("property '{attr}' of '{class}' object has no setter"),
            });
        }
        Error::Assertion => return pyo3::exceptions::PyAssertionError::new_err(()),
        Error::IntText(n) => {
            return match crate::kit::text::int_to_py(py, n)
                .and_then(|v| crate::kit::text::int_text(&v))
            {
                Err(e) => e,
                Ok(_) => PyValueError::new_err("an int past the digit limit has no decimal text"),
            };
        }
        Error::NotImplemented(m) => return PyNotImplementedError::new_err(m),
        Error::XPathEval(m) => foreign_error(py, Foreign::XPathEval, m),
        Error::Syntax(m) => return PySyntaxError::new_err(m),
        Error::Overflow(m) => return PyOverflowError::new_err(m),
        Error::Memory => return PyMemoryError::new_err(()),
        Error::Runtime(m) => return PyRuntimeError::new_err(m),
        Error::Eof(m) if m.is_empty() => return PyEOFError::new_err(()),
        Error::Eof(m) => return PyEOFError::new_err(m),
        Error::Zlib(m) => instance(py, &ZLIB, "zlib", "error", m),
        Error::Lzma(m) => instance(py, &LZMA, "lzma", "LZMAError", m),
        Error::Zstd(m) => instance(py, &ZSTD, "compression.zstd", "ZstdError", m),
        Error::UnicodeDecode {
            encoding,
            object,
            start,
            end,
            reason,
        } => unicode_decode_error(py, &encoding, &object, start..end, &reason),
        Error::Io(e) => return io_error(py, e),
        Error::External(e) => return external(py, e),
    };
    raised.unwrap_or_else(|failure| failure)
}

/// Ask the running interpreter to format a no-dictionary assignment failure. This runs after
/// core locks are released, and the synthetic object's type name matches lxml's plain element.
pub(crate) fn no_element_attribute(
    py: Python<'_>,
    attr: &str,
    target: Option<&Bound<'_, PyAny>>,
) -> PyErr {
    fn make(py: Python<'_>, attr: &str, target: Option<&Bound<'_, PyAny>>) -> PyResult<PyErr> {
        let builtins = py.import("builtins")?;
        let bases = PyTuple::new(py, [builtins.getattr("object")?])?;
        let dict = PyDict::new(py);
        dict.set_item("__slots__", PyTuple::empty(py))?;
        let class = builtins
            .getattr("type")?
            .call1(("lxml.etree._Element", bases, dict))?;
        let dummy = class.call0()?;
        let error = match dummy.setattr(attr, py.None()) {
            Err(error) => error,
            Ok(()) => {
                return Err(PyRuntimeError::new_err(
                    "slotted attribute probe unexpectedly succeeded",
                ));
            }
        };
        if py.version_info() >= (3, 10) {
            if let Some(target) = target {
                error.value(py).setattr("obj", target)?;
            } else {
                error.value(py).setattr("obj", py.None())?;
            }
        }
        Ok(error)
    }
    make(py, attr, target).unwrap_or_else(|error| error)
}

/// Ask the interpreter for the version-specific error from deleting a property.
pub(crate) fn no_property_deleter(py: Python<'_>, class: &str, attr: &str) -> PyErr {
    fn make(py: Python<'_>, class: &str, attr: &str) -> PyResult<PyErr> {
        let builtins = py.import("builtins")?;
        let bases = PyTuple::new(py, [builtins.getattr("object")?])?;
        let dict = PyDict::new(py);
        dict.set_item(attr, builtins.getattr("property")?.call0()?)?;
        let cls = builtins.getattr("type")?.call1((class, bases, dict))?;
        let instance = cls.call0()?;
        match instance.delattr(attr) {
            Err(error) => Ok(error),
            Ok(()) => Err(PyRuntimeError::new_err(
                "property deletion probe unexpectedly succeeded",
            )),
        }
    }
    make(py, class, attr).unwrap_or_else(|error| error)
}

fn instance(
    py: Python<'_>,
    cell: &PyOnceLock<Py<PyType>>,
    module: &str,
    name: &str,
    message: String,
) -> Result<PyErr, PyErr> {
    let cls = cell.import(py, module, name)?;
    Ok(PyErr::from_value(cls.call1((message,))?))
}

/// Errors stock ZipExtFile can raise while decoding. A custom subclass can come from
/// a signal handler, so only match the concrete decoder errors.
pub(crate) fn is_zip_decode_error(py: Python<'_>, error: &PyErr) -> PyResult<bool> {
    if !error.is_instance_of::<PyException>(py) {
        return Ok(false);
    }
    let cls = error.get_type(py);
    Ok(cls.is(PyEOFError::type_object(py))
        || cls.is(BAD_ZIP.import(py, "zipfile", "BadZipFile")?)
        || cls.is(ZLIB.import(py, "zlib", "error")?))
}

/// A class of lxml or Pillow that python-pptx lets through.
#[derive(Clone, Copy)]
pub(crate) enum Foreign {
    XmlSyntax,
    XPathEval,
    UnidentifiedImage,
    DecompressionBombError,
    DecompressionBombWarning,
    IfdRational,
}

static FOREIGN: [PyOnceLock<Py<PyType>>; 6] = [const { PyOnceLock::new() }; 6];

impl Foreign {
    fn home(self) -> (&'static str, &'static str) {
        match self {
            Foreign::XmlSyntax => ("lxml.etree", "XMLSyntaxError"),
            Foreign::XPathEval => ("lxml.etree", "XPathEvalError"),
            Foreign::UnidentifiedImage => ("PIL", "UnidentifiedImageError"),
            Foreign::DecompressionBombError => ("PIL.Image", "DecompressionBombError"),
            Foreign::DecompressionBombWarning => ("PIL.Image", "DecompressionBombWarning"),
            Foreign::IfdRational => ("PIL.TiffImagePlugin", "IFDRational"),
        }
    }

    /// The package's own class where it is installed, so that `except` clauses, warning
    /// filters and `isinstance` naming it apply; else the same-named stand-in of
    /// `rusty_pptx._foreign`. Neither package is imported before a class of it is needed.
    pub(crate) fn class(self, py: Python<'_>) -> PyResult<Bound<'_, PyType>> {
        let cell = &FOREIGN[self as usize];
        if let Some(class) = cell.get(py) {
            return Ok(class.bind(py).clone());
        }
        let (module, name) = self.home();
        let own = py
            .import(module)
            .and_then(|m| m.getattr(name))
            .and_then(|class| Ok(class.cast_into::<PyType>()?));
        let (class, settled) = match own {
            Ok(class) => (class, true),
            Err(error) if !error.is_instance_of::<PyException>(py) => return Err(error),
            Err(error) => {
                let stand_in = py
                    .import("rusty_pptx._foreign")?
                    .getattr(name)?
                    .cast_into::<PyType>()?;
                // Only an absent package settles it: a failed import may succeed later.
                (stand_in, error.is_instance_of::<PyModuleNotFoundError>(py))
            }
        };
        if settled {
            // An import above may have resolved it already; the first answer stands.
            let _ = cell.set(py, class.unbind());
            return Ok(cell.get(py).expect("just set").bind(py).clone());
        }
        Ok(class)
    }
}

fn foreign_error(py: Python<'_>, which: Foreign, message: String) -> Result<PyErr, PyErr> {
    Ok(PyErr::from_value(which.class(py)?.call1((message,))?))
}

/// What `etree.fromstring(input, oxml_parser)` raises, when lxml is installed: `input` is the
/// object the caller parsed (an immutable `bytes` is handed over as it is, never copied).
fn lxml_parse_error<'py>(py: Python<'py>, input: &Bound<'py, PyAny>) -> PyResult<Option<PyErr>> {
    let etree = py.import("lxml.etree")?;
    let options = PyDict::new(py);
    options.set_item("remove_blank_text", true)?;
    options.set_item("resolve_entities", false)?;
    let parser = etree.getattr("XMLParser")?.call((), Some(&options))?;
    Ok(etree.getattr("fromstring")?.call1((input, parser)).err())
}

/// After a parse that succeeded with a warning: lxml, which holds the thread's error log when it
/// is installed, parses the input too, so a later error carries that warning as lxml's own does.
pub(crate) fn lxml_note_warnings(py: Python<'_>, input: &Bound<'_, PyAny>) {
    if rusty_pptx_core::xml::diaglog::take_warned()
        && Foreign::XmlSyntax
            .class(py)
            .and_then(|class| Ok(class.module()?.to_cow()? == "lxml.etree"))
            .unwrap_or(false)
    {
        let _ = lxml_parse_error(py, input);
    }
}

/// lxml's `XMLSyntaxError` as `etree.fromstring` raises it: the message carries the position,
/// `position` is `(line, column)` and `offset` is `column - 1`. Given the object that was
/// parsed, lxml's own parse of it supplies the exception where it agrees on the message, so
/// `code` and `error_log` are lxml's; otherwise `code` and `error_log` are the parser's own.
pub(crate) fn xml_syntax_error(
    py: Python<'_>,
    msg: &str,
    line: u64,
    col: u64,
    code: i32,
    replay: Option<&Bound<'_, PyAny>>,
) -> Result<PyErr, PyErr> {
    let class = Foreign::XmlSyntax.class(py)?;
    let text = format!("{msg}, line {line}, column {col}");
    if class.module()?.to_cow()? == "lxml.etree" {
        if let Some(input) = replay
            && let Some(error) = lxml_parse_error(py, input)?
            && error.get_type(py).is(&class)
        {
            return Ok(error);
        }
        let exc = class.call1((text, code, line, col, "<string>"))?;
        exc.setattr("error_log", crate::errlog::thread_log(py)?)?;
        return Ok(PyErr::from_value(exc));
    }
    let exc = class.call1((text,))?;
    exc.setattr("lineno", line)?;
    exc.setattr("offset", col.saturating_sub(1))?;
    exc.setattr("position", (line, col))?;
    exc.setattr("filename", "<string>")?;
    exc.setattr("code", code)?;
    exc.setattr("error_log", crate::errlog::thread_log(py)?)?;
    Ok(PyErr::from_value(exc))
}

/// [`to_py_err`] for a parse of `input`, which lxml may parse again to build its own exception.
pub(crate) fn to_py_err_replaying(py: Python<'_>, e: Error, input: &Bound<'_, PyAny>) -> PyErr {
    match e {
        Error::XmlSyntax {
            msg,
            line,
            col,
            code,
            log,
            ..
        } => {
            rusty_pptx_core::xml::diaglog::record(log);
            xml_syntax_error(py, &msg, line, col, code, Some(input))
                .unwrap_or_else(|failure| failure)
        }
        other => to_py_err(py, other),
    }
}

fn unicode_decode_error(
    py: Python<'_>,
    encoding: &str,
    object: &[u8],
    range: std::ops::Range<usize>,
    reason: &str,
) -> Result<PyErr, PyErr> {
    let c = |s: &str| std::ffi::CString::new(s).map_err(|e| PyValueError::new_err(e.to_string()));
    let exc = PyUnicodeDecodeError::new(py, &c(encoding)?, object, range, &c(reason)?)?;
    Ok(PyErr::from_value(exc.into_any()))
}

/// `OSError(errno, os.strerror(errno)[, filename])`, which picks the errno's subclass.
fn os_error(py: Python<'_>, errno: i32, filename: Option<String>) -> Result<PyErr, PyErr> {
    let strerror = STRERROR.import(py, "os", "strerror")?.call1((errno,))?;
    let exc = match filename {
        Some(f) => py.get_type::<PyOSError>().call1((errno, strerror, f))?,
        None => py.get_type::<PyOSError>().call1((errno, strerror))?,
    };
    Ok(PyErr::from_value(exc))
}

fn io_error(py: Python<'_>, e: io::Error) -> PyErr {
    if e.get_ref()
        .is_some_and(|inner| inner.is::<PyErr>() || inner.is::<Error>())
    {
        return external(py, e.into_inner().expect("checked above"));
    }
    match e.raw_os_error() {
        Some(errno) => os_error(py, errno, None).unwrap_or_else(|failure| failure),
        None => PyErr::from(e),
    }
}

fn external(py: Python<'_>, e: Box<dyn std::error::Error + Send + Sync>) -> PyErr {
    let e = match e.downcast::<crate::handle::DeferredAttributeError>() {
        Ok(err) => return err.into_py(py),
        Err(e) => e,
    };
    let e = match e.downcast::<PyErr>() {
        Ok(err) => return *err,
        Err(e) => e,
    };
    let e = match e.downcast::<Error>() {
        Ok(err) => return to_py_err(py, *err),
        Err(e) => e,
    };
    match e.downcast::<io::Error>() {
        Ok(err) => io_error(py, *err),
        Err(e) => PyRuntimeError::new_err(e.to_string()),
    }
}

#[cfg(feature = "test-hooks")]
pub(crate) mod hooks {
    use super::*;

    /// Every `Error` variant by name; the exhaustive match makes a new variant a compile error
    /// here until the hook and `tests/test_errors.py` cover it.
    pub const VARIANTS: [&str; 28] = [
        "PackageNotFound",
        "InvalidXml",
        "XmlSyntax",
        "UnidentifiedImage",
        "BadZip",
        "FileNotFound",
        "Value",
        "Key",
        "Index",
        "Type",
        "Attribute",
        "NotImplemented",
        "Io",
        "External",
        "XPathEval",
        "Syntax",
        "Overflow",
        "Runtime",
        "Eof",
        "Zlib",
        "Lzma",
        "UnicodeDecode",
        "Zstd",
        "NoSetter",
        "Memory",
        "Assertion",
        "IntText",
        "NoElementAttribute",
    ];

    fn variant_name(e: &Error) -> &'static str {
        match e {
            Error::PackageNotFound(_) => VARIANTS[0],
            Error::InvalidXml(_) => VARIANTS[1],
            Error::XmlSyntax { .. } => VARIANTS[2],
            Error::UnidentifiedImage(_) => VARIANTS[3],
            Error::BadZip(_) => VARIANTS[4],
            Error::FileNotFound(_) => VARIANTS[5],
            Error::Value(_) => VARIANTS[6],
            Error::Key(_) => VARIANTS[7],
            Error::Index(_) => VARIANTS[8],
            Error::Type(_) => VARIANTS[9],
            Error::Attribute(_) => VARIANTS[10],
            Error::NotImplemented(_) => VARIANTS[11],
            Error::Io(_) => VARIANTS[12],
            Error::External(_) => VARIANTS[13],
            Error::XPathEval(_) => VARIANTS[14],
            Error::Syntax(_) => VARIANTS[15],
            Error::Overflow(_) => VARIANTS[16],
            Error::Runtime(_) => VARIANTS[17],
            Error::Eof(_) => VARIANTS[18],
            Error::Zlib(_) => VARIANTS[19],
            Error::Lzma(_) => VARIANTS[20],
            Error::UnicodeDecode { .. } => VARIANTS[21],
            Error::Zstd(_) => VARIANTS[22],
            Error::NoSetter { .. } => VARIANTS[23],
            Error::Memory => VARIANTS[24],
            Error::Assertion => VARIANTS[25],
            Error::IntText(_) => VARIANTS[26],
            Error::NoElementAttribute { .. } => VARIANTS[27],
        }
    }

    #[derive(Debug)]
    struct Foreign(String);

    impl std::fmt::Display for Foreign {
        fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str(&self.0)
        }
    }

    impl std::error::Error for Foreign {}

    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _error_variants_for_test() -> Vec<&'static str> {
        VARIANTS.to_vec()
    }

    /// Raise `to_py_err(<variant>)`. `Io` uses `errno` when given, else an `io::ErrorKind` named
    /// by `msg`; `External` wraps `exc` (a Python exception) or, without one, a Rust error.
    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    #[pyo3(signature = (variant, msg = String::new(), line = 0, col = 0, errno = None, exc = None))]
    pub fn _raise_for_test(
        py: Python<'_>,
        variant: &str,
        msg: String,
        line: u64,
        col: u64,
        errno: Option<i32>,
        exc: Option<Bound<'_, PyAny>>,
    ) -> PyResult<()> {
        let e = match variant {
            "PackageNotFound" => Error::PackageNotFound(msg),
            "InvalidXml" => Error::InvalidXml(msg),
            "XmlSyntax" => Error::XmlSyntax {
                msg,
                line,
                col,
                code: 1,
                log: Vec::new(),
                input: None,
            },
            "UnidentifiedImage" => Error::UnidentifiedImage(msg),
            "BadZip" => Error::BadZip(msg),
            "FileNotFound" => Error::FileNotFound(msg),
            "Value" => Error::Value(msg),
            "Key" => Error::Key(msg),
            "Index" => Error::Index(msg),
            "Type" => Error::Type(msg),
            "Attribute" => Error::Attribute(msg),
            "NoElementAttribute" => Error::NoElementAttribute {
                attr: msg,
                node: None,
            },
            "NotImplemented" => Error::NotImplemented(msg),
            "XPathEval" => Error::XPathEval(msg),
            "Syntax" => Error::Syntax(msg),
            "Overflow" => Error::Overflow(msg),
            "Runtime" => Error::Runtime(msg),
            "Eof" => Error::Eof(msg),
            "Zlib" => Error::Zlib(msg),
            "Lzma" => Error::Lzma(msg),
            "Zstd" => Error::Zstd(msg),
            "Memory" => Error::Memory,
            "Assertion" => Error::Assertion,
            "IntText" => Error::IntText(crate::kit::text::core_int_from_decimal(&msg)),
            "NoSetter" => Error::NoSetter {
                attr: msg,
                class: "Part".into(),
            },
            "UnicodeDecode" => Error::UnicodeDecode {
                encoding: "utf-8".into(),
                object: msg.chars().map(|c| c as u8).collect(),
                start: line as usize,
                end: col as usize,
                reason: "invalid start byte".into(),
            },
            "Io" => Error::Io(match errno {
                Some(code) => io::Error::from_raw_os_error(code),
                None => io::Error::new(kind(&msg)?, msg),
            }),
            "External" => Error::External(match exc {
                Some(obj) => Box::new(PyErr::from_value(obj)),
                None => Box::new(Foreign(msg)),
            }),
            other => return Err(PyValueError::new_err(format!("no Error variant {other}"))),
        };
        assert_eq!(variant_name(&e), variant);
        Err(to_py_err(py, e))
    }

    fn kind(name: &str) -> PyResult<io::ErrorKind> {
        Ok(match name {
            "NotFound" => io::ErrorKind::NotFound,
            "PermissionDenied" => io::ErrorKind::PermissionDenied,
            "UnexpectedEof" => io::ErrorKind::UnexpectedEof,
            "Other" => io::ErrorKind::Other,
            other => return Err(PyValueError::new_err(format!("no io kind {other}"))),
        })
    }

    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _panic_for_test(msg: &str) {
        panic!("{msg}");
    }
}
