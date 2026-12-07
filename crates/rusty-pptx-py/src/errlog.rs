//! `lxml.etree._LogEntry` and `_ListErrorLog` as the exception of a rejected parse carries them
//! when the parser, not lxml, made the log.

use pyo3::prelude::*;
use pyo3::types::PyList;
use rusty_pptx_core::xml::diaglog::{self, LogEntry};

use crate::kit;

const DOMAINS: [&str; 31] = [
    "NONE",
    "PARSER",
    "TREE",
    "NAMESPACE",
    "DTD",
    "HTML",
    "MEMORY",
    "OUTPUT",
    "IO",
    "FTP",
    "HTTP",
    "XINCLUDE",
    "XPATH",
    "XPOINTER",
    "REGEXP",
    "DATATYPE",
    "SCHEMASP",
    "SCHEMASV",
    "RELAXNGP",
    "RELAXNGV",
    "CATALOG",
    "C14N",
    "XSLT",
    "VALID",
    "CHECK",
    "WRITER",
    "MODULE",
    "I18N",
    "SCHEMATRONV",
    "BUFFER",
    "URI",
];

const LEVELS: [&str; 4] = ["NONE", "WARNING", "ERROR", "FATAL"];

/// The `lxml.etree.ErrorTypes` names of the codes the parser reports.
const TYPES: &[(i32, &str)] = &[
    (1, "ERR_INTERNAL_ERROR"),
    (4, "ERR_DOCUMENT_EMPTY"),
    (5, "ERR_DOCUMENT_END"),
    (6, "ERR_INVALID_HEX_CHARREF"),
    (7, "ERR_INVALID_DEC_CHARREF"),
    (9, "ERR_INVALID_CHAR"),
    (23, "ERR_ENTITYREF_SEMICOL_MISSING"),
    (26, "ERR_UNDECLARED_ENTITY"),
    (32, "ERR_UNSUPPORTED_ENCODING"),
    (34, "ERR_STRING_NOT_CLOSED"),
    (38, "ERR_LT_IN_ATTRIBUTE"),
    (39, "ERR_ATTRIBUTE_NOT_STARTED"),
    (40, "ERR_ATTRIBUTE_NOT_FINISHED"),
    (41, "ERR_ATTRIBUTE_WITHOUT_VALUE"),
    (42, "ERR_ATTRIBUTE_REDEFINED"),
    (45, "ERR_COMMENT_NOT_FINISHED"),
    (47, "ERR_PI_NOT_FINISHED"),
    (57, "ERR_XMLDECL_NOT_FINISHED"),
    (61, "ERR_DOCTYPE_NOT_FINISHED"),
    (62, "ERR_MISPLACED_CDATA_END"),
    (63, "ERR_CDATA_NOT_FINISHED"),
    (64, "ERR_RESERVED_XML_NAME"),
    (65, "ERR_SPACE_REQUIRED"),
    (68, "ERR_NAME_REQUIRED"),
    (73, "ERR_GT_REQUIRED"),
    (76, "ERR_TAG_NAME_MISMATCH"),
    (77, "ERR_TAG_NOT_FINISHED"),
    (78, "ERR_STANDALONE_VALUE"),
    (80, "ERR_HYPHEN_IN_COMMENT"),
    (81, "ERR_INVALID_ENCODING"),
    (27, "WAR_UNDECLARED_ENTITY"),
    (33, "ERR_STRING_NOT_STARTED"),
    (96, "ERR_VERSION_MISSING"),
    (89, "ERR_ENTITY_LOOP"),
    (97, "WAR_UNKNOWN_VERSION"),
    (99, "WAR_NS_URI"),
    (100, "WAR_NS_URI_RELATIVE"),
    (102, "WAR_SPACE_VALUE"),
    (108, "ERR_UNKNOWN_VERSION"),
    (118, "ERR_INT_SUBSET_NOT_FINISHED"),
    (200, "NS_ERR_XML_NAMESPACE"),
    (201, "NS_ERR_UNDEFINED_NAMESPACE"),
    (202, "NS_ERR_QNAME"),
    (203, "NS_ERR_ATTRIBUTE_REDEFINED"),
    (205, "NS_ERR_COLON"),
];

/// A diagnostic of the parser, as the core reports it.
#[derive(Clone, kit::NoRefs)]
struct Row {
    domain: u8,
    level: u8,
    code: i32,
    line: u64,
    column: u64,
    message: String,
}

impl From<LogEntry> for Row {
    fn from(e: LogEntry) -> Row {
        Row {
            domain: e.domain,
            level: e.level,
            code: e.code,
            line: e.line,
            column: e.column,
            message: e.message,
        }
    }
}

fn domain_name(row: &Row) -> &'static str {
    DOMAINS.get(usize::from(row.domain)).copied().unwrap_or("")
}

fn level_name(row: &Row) -> &'static str {
    LEVELS.get(usize::from(row.level)).copied().unwrap_or("")
}

fn type_name(row: &Row) -> &'static str {
    TYPES
        .iter()
        .find(|(code, _)| *code == row.code)
        .map_or("", |(_, name)| name)
}

fn repr(row: &Row) -> String {
    format!(
        "<string>:{}:{}:{}:{}:{}: {}",
        row.line,
        row.column,
        level_name(row),
        domain_name(row),
        type_name(row),
        row.message
    )
}

/// `_LogEntry`: one diagnostic of the parser.
#[kit::pyclass(name = "_LogEntry", module = "lxml.etree", frozen)]
pub(crate) struct Entry {
    #[gc(skip)]
    entry: Row,
}

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl Entry {
    #[getter]
    fn domain(&self) -> u8 {
        self.entry.domain
    }

    #[getter]
    fn domain_name(&self) -> &'static str {
        domain_name(&self.entry)
    }

    #[getter(r#type)]
    fn type_(&self) -> i32 {
        self.entry.code
    }

    #[getter]
    fn type_name(&self) -> &'static str {
        type_name(&self.entry)
    }

    #[getter]
    fn level(&self) -> u8 {
        self.entry.level
    }

    #[getter]
    fn level_name(&self) -> &'static str {
        level_name(&self.entry)
    }

    #[getter]
    fn line(&self) -> u64 {
        self.entry.line
    }

    #[getter]
    fn column(&self) -> u64 {
        self.entry.column
    }

    #[getter]
    fn message(&self) -> &str {
        &self.entry.message
    }

    #[getter]
    fn filename(&self) -> &'static str {
        "<string>"
    }

    #[getter]
    fn path(&self) -> Option<&'static str> {
        None
    }

    fn __repr__(&self) -> String {
        repr(&self.entry)
    }
}

/// `_ListErrorLog`: the entries the thread's parses reported, oldest first. The entries are
/// objects made once, so an entry read twice, copied or filtered is the same object.
#[kit::pyclass(name = "_ListErrorLog", module = "lxml.etree", frozen)]
pub(crate) struct ListErrorLog {
    entries: Vec<Py<Entry>>,
    last: Option<Py<Entry>>,
}

impl ListErrorLog {
    fn filtered(
        &self,
        py: Python<'_>,
        keep: impl Fn(&Entry) -> PyResult<bool>,
    ) -> PyResult<ListErrorLog> {
        let mut kept = Vec::new();
        for e in &self.entries {
            if keep(e.bind(py).get())? {
                kept.push(e.clone_ref(py));
            }
        }
        let last = kept.last().map(|e| e.clone_ref(py));
        Ok(ListErrorLog {
            entries: kept,
            last,
        })
    }
}

/// lxml's test of a filter argument: an integer is itself, anything else is asked `in`, which an
/// endless iterator answers as soon as it holds the value.
fn wanted(filter: &Bound<'_, PyAny>, value: i64) -> PyResult<bool> {
    match filter.extract::<i64>() {
        Ok(one) => Ok(one == value),
        Err(_) => filter.contains(value),
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl ListErrorLog {
    #[getter]
    fn last_error(&self, py: Python<'_>) -> Option<Py<Entry>> {
        self.last.as_ref().map(|e| e.clone_ref(py))
    }

    fn __len__(&self) -> usize {
        self.entries.len()
    }

    fn __iter__(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let items: Vec<_> = self.entries.iter().map(|e| e.clone_ref(py)).collect();
        Ok(PyList::new(py, items)?.call_method0("__iter__")?.unbind())
    }

    fn __getitem__(&self, py: Python<'_>, index: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let items: Vec<_> = self.entries.iter().map(|e| e.clone_ref(py)).collect();
        Ok(PyList::new(py, items)?.into_any().get_item(index)?.unbind())
    }

    fn __contains__(&self, py: Python<'_>, code: &Bound<'_, PyAny>) -> PyResult<bool> {
        let code = code.extract::<i32>()?;
        Ok(self
            .entries
            .iter()
            .any(|e| e.bind(py).get().entry.code == code))
    }

    fn __repr__(&self, py: Python<'_>) -> String {
        self.entries
            .iter()
            .map(|e| repr(&e.bind(py).get().entry))
            .collect::<Vec<_>>()
            .join("\n")
    }

    fn copy(&self, py: Python<'_>) -> ListErrorLog {
        ListErrorLog {
            entries: self.entries.iter().map(|e| e.clone_ref(py)).collect(),
            last: self.last.as_ref().map(|e| e.clone_ref(py)),
        }
    }

    fn filter_domains(&self, py: Python<'_>, domains: &Bound<'_, PyAny>) -> PyResult<ListErrorLog> {
        self.filtered(py, |e| wanted(domains, i64::from(e.entry.domain)))
    }

    fn filter_types(&self, py: Python<'_>, types: &Bound<'_, PyAny>) -> PyResult<ListErrorLog> {
        self.filtered(py, |e| wanted(types, i64::from(e.entry.code)))
    }

    fn filter_levels(&self, py: Python<'_>, levels: &Bound<'_, PyAny>) -> PyResult<ListErrorLog> {
        self.filtered(py, |e| wanted(levels, i64::from(e.entry.level)))
    }

    fn filter_from_level(
        &self,
        py: Python<'_>,
        level: &Bound<'_, PyAny>,
    ) -> PyResult<ListErrorLog> {
        let level = level.extract::<u8>()?;
        self.filtered(py, |e| Ok(e.entry.level >= level))
    }

    fn filter_from_fatals(&self, py: Python<'_>) -> PyResult<ListErrorLog> {
        self.filtered(py, |e| Ok(e.entry.level >= 3))
    }

    fn filter_from_errors(&self, py: Python<'_>) -> PyResult<ListErrorLog> {
        self.filtered(py, |e| Ok(e.entry.level >= 2))
    }

    fn filter_from_warnings(&self, py: Python<'_>) -> PyResult<ListErrorLog> {
        self.filtered(py, |e| Ok(e.entry.level >= 1))
    }
}

/// This thread's log, as the exception of a rejected parse carries it.
pub(crate) fn thread_log(py: Python<'_>) -> PyResult<Py<ListErrorLog>> {
    let entries = diaglog::snapshot()
        .into_iter()
        .map(|e| {
            Ok(kit::new(
                py,
                Entry {
                    entry: Row::from(e),
                },
            )?
            .unbind())
        })
        .collect::<PyResult<Vec<Py<Entry>>>>()?;
    let last = entries.last().map(|e| e.clone_ref(py));
    Ok(kit::new(py, ListErrorLog { entries, last })?.unbind())
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Entry>(m)?;
    kit::register::<ListErrorLog>(m)?;
    Ok(())
}
