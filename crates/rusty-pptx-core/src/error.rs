use std::fmt;

#[derive(Debug)]
pub enum Error {
    PackageNotFound(String),
    InvalidXml(String),
    XmlSyntax {
        msg: String,
        line: u64,
        col: u64,
        /// libxml2's `ErrorTypes` value of the first diagnostic (lxml's `code`).
        code: i32,
        /// Every diagnostic the parse reported, which the binding adds to its thread's log.
        log: Vec<crate::xml::diaglog::LogEntry>,
        /// The bytes of a package part that did not parse, from which the binding has lxml build
        /// its own exception. A parse of the caller's own object leaves it empty: the caller still
        /// has the object.
        input: Option<std::sync::Arc<[u8]>>,
    },
    UnidentifiedImage(String),
    BadZip(String),
    FileNotFound(String),
    Value(String),
    Key(String),
    Index(String),
    Type(String),
    Attribute(String),
    /// Assignment to an unregistered lxml element; Python supplies version-specific wording.
    NoElementAttribute {
        attr: String,
        node: Option<crate::xml::NodeId>,
    },
    NotImplemented(String),
    /// lxml `XPathEvalError` (a subclass of `lxml.etree.XPathError`).
    XPathEval(String),
    /// Python `SyntaxError`, raised by ElementPath for a malformed path.
    Syntax(String),
    /// Python `OverflowError`.
    Overflow(String),
    /// Python `MemoryError()`, which prints as nothing.
    Memory,
    /// Python `RuntimeError`.
    Runtime(String),
    /// Python `EOFError` (an empty message prints as nothing, like `EOFError()`).
    Eof(String),
    /// `zlib.error`.
    Zlib(String),
    /// `lzma.LZMAError`.
    Lzma(String),
    /// `compression.zstd.ZstdError` (CPython 3.14+).
    Zstd(String),
    /// `AttributeError` from assigning to a property without a setter; its text depends on
    /// the Python version, so `Display` gives 3.11's and the binding the running one's.
    NoSetter {
        attr: String,
        class: String,
    },
    /// Python `UnicodeDecodeError(encoding, object, start, end, reason)`.
    UnicodeDecode {
        encoding: String,
        object: Vec<u8>,
        start: usize,
        end: usize,
        reason: String,
    },
    /// Python `AssertionError()` (an `assert` with no message).
    Assertion,
    /// The decimal text of this int was asked for past the interpreter's digit limit. The core has
    /// no text for it: the binding asks CPython for the text, which raises its own `ValueError`.
    IntText(crate::py::PyInt),
    Io(std::io::Error),
    External(Box<dyn std::error::Error + Send + Sync>),
}

pub type Result<T> = std::result::Result<T, Error>;

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::XmlSyntax { msg, line, col, .. } => {
                write!(f, "{msg}, line {line}, column {col}")
            }
            Error::PackageNotFound(m)
            | Error::InvalidXml(m)
            | Error::UnidentifiedImage(m)
            | Error::BadZip(m)
            | Error::FileNotFound(m)
            | Error::Value(m)
            | Error::Key(m)
            | Error::Index(m)
            | Error::Type(m)
            | Error::Attribute(m)
            | Error::NotImplemented(m)
            | Error::XPathEval(m)
            | Error::Syntax(m)
            | Error::Overflow(m)
            | Error::Runtime(m)
            | Error::Eof(m)
            | Error::Zlib(m)
            | Error::Lzma(m)
            | Error::Zstd(m) => f.write_str(m),
            Error::Memory | Error::Assertion => Ok(()),
            Error::IntText(_) => f.write_str("an int past the digit limit has no decimal text"),
            Error::NoElementAttribute { attr, .. } => {
                write!(f, "'lxml.etree._Element' object has no attribute '{attr}'")
            }
            Error::NoSetter { attr, class } => {
                write!(f, "property '{attr}' of '{class}' object has no setter")
            }
            Error::UnicodeDecode {
                encoding,
                object,
                start,
                end,
                reason,
            } => {
                if end - start == 1 {
                    write!(
                        f,
                        "'{encoding}' codec can't decode byte 0x{:02x} in position {start}: {reason}",
                        object[*start]
                    )
                } else {
                    write!(
                        f,
                        "'{encoding}' codec can't decode bytes in position {start}-{}: {reason}",
                        end - 1
                    )
                }
            }
            Error::Io(e) => e.fmt(f),
            Error::External(e) => e.fmt(f),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Error::Io(e) => Some(e),
            Error::External(e) => Some(e.as_ref()),
            _ => None,
        }
    }
}

impl From<std::io::Error> for Error {
    fn from(e: std::io::Error) -> Self {
        Error::Io(e)
    }
}
