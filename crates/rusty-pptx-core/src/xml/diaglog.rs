//! The error log lxml keeps for a thread: what each parse reported, the last hundred entries,
//! warnings of parses that succeeded included. The parser records here; the binding reads a copy
//! when it raises an `XMLSyntaxError` and when lxml is not there to hold the log itself.

use std::cell::{Cell, RefCell};
use std::collections::VecDeque;

use super::conform::Level;

/// `lxml.etree._ListErrorLog` keeps this many entries (libxml2's `MAX_ERRORS`-sized ring).
pub(crate) const LIMIT: usize = 100;

/// libxml2's `XML_FROM_PARSER` and `XML_FROM_NAMESPACE`.
pub const PARSER: u8 = 1;
pub const NAMESPACE: u8 = 3;
/// `XML_FROM_IO`.
pub const IO: u8 = 8;

/// One entry of the log: lxml's `_LogEntry` (`domain`, `type`, `level`, `line`, `column`,
/// `message`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LogEntry {
    pub domain: u8,
    /// `ErrorLevels`: 1 warning, 2 error, 3 fatal.
    pub level: u8,
    /// An `ErrorTypes` value.
    pub code: i32,
    pub line: u64,
    pub column: u64,
    pub message: String,
}

impl LogEntry {
    pub(crate) fn new(level: Level, message: String, line: u64, column: u64) -> LogEntry {
        let (domain, code) = classify_at(level, &message);
        LogEntry {
            domain,
            level: match level {
                Level::Warning => 1,
                Level::Error => 2,
                Level::Fatal => 3,
            },
            code,
            line,
            column,
            message,
        }
    }
}

thread_local! {
    static RING: RefCell<VecDeque<LogEntry>> = const { RefCell::new(VecDeque::new()) };
    static WARNED: Cell<bool> = const { Cell::new(false) };
}

/// Appends what one parse reported to this thread's log.
pub fn record(entries: Vec<LogEntry>) {
    if entries.is_empty() {
        return;
    }
    if entries.iter().any(|e| e.level == 1) {
        WARNED.set(true);
    }
    RING.with_borrow_mut(|ring| {
        for entry in entries {
            if ring.len() == LIMIT {
                ring.pop_front();
            }
            ring.push_back(entry);
        }
    });
}

/// This thread's log, oldest first.
pub fn snapshot() -> Vec<LogEntry> {
    RING.with_borrow(|ring| ring.iter().cloned().collect())
}

/// `etree.clear_error_log()` for this thread.
pub fn clear() {
    RING.with_borrow_mut(VecDeque::clear);
    WARNED.set(false);
}

/// Whether a parse on this thread logged a warning that [`take_warned`] has not yet taken.
pub fn has_warned() -> bool {
    WARNED.get()
}

/// Whether a parse on this thread logged a warning since the last call: lxml, when it is the one
/// holding the log, has to be told of it.
pub fn take_warned() -> bool {
    WARNED.replace(false)
}

/// The domain and `ErrorTypes` value libxml2 reports a message with. A message the table does not
/// know is the generic `ERR_INTERNAL_ERROR` of the parser.
pub fn classify(message: &str) -> (u8, i32) {
    classify_at(Level::Fatal, message)
}

fn classify_at(level: Level, message: &str) -> (u8, i32) {
    let has = |s: &str| message.contains(s);
    let starts = |s: &str| message.starts_with(s);
    let ns = |code: i32| (NAMESPACE, code);
    let parser = |code: i32| (PARSER, code);
    // Namespace diagnostics first: `Namespaced Attribute .. redefined` is no `Attribute ..
    // redefined`.
    if starts("xmlns: URI ") && has(" is not absolute") {
        return ns(100);
    }
    if (starts("xmlns:") || starts("xmlns: ")) && has("is not a valid URI") {
        return ns(99);
    }
    if starts("xml namespace")
        || starts("reuse of the xmlns")
        || starts("redefinition of the xmlns")
        || has("Empty XML namespace is not allowed")
    {
        return ns(200);
    }
    if starts("Namespace prefix ") && has(" is not defined") {
        return ns(201);
    }
    if starts("Failed to parse QName") {
        return ns(202);
    }
    if starts("Namespaced Attribute ") && message.ends_with(" redefined") {
        return ns(203);
    }
    if starts("colons are forbidden from PI names") {
        return ns(205);
    }
    if starts("Invalid bytes in character encoding") {
        return (IO, 81);
    }
    if starts("xmlParsePITarget: invalid name prefix") {
        return parser(64);
    }
    if level == Level::Warning && starts("Entity '") && message.ends_with("' not defined") {
        return parser(27);
    }
    if starts("Unsupported version") {
        return parser(if level == Level::Warning { 97 } else { 108 });
    }
    if starts("Invalid value \"") && has("for xml:space") {
        return parser(102);
    }
    const PREFIXES: &[(&str, i32)] = &[
        ("Document is empty", 4),
        ("Start tag expected, '<' not found", 4),
        ("Extra content at the end of the document", 5),
        ("CharRef: invalid hexadecimal value", 6),
        ("CharRef: invalid decimal value", 7),
        ("xmlParseCharRef: invalid xmlChar value", 9),
        ("xmlParseCharRef: character reference out of bounds", 9),
        ("PCDATA invalid Char value", 9),
        ("invalid character in attribute value", 9),
        ("xmlParseComment: invalid xmlChar value", 9),
        ("Invalid character: Char ", 9),
        ("EntityRef: expecting ';'", 23),
        ("Unsupported encoding", 32),
        ("String not closed expecting", 34),
        ("Unescaped '<' not allowed in attributes values", 38),
        ("AttValue: \" or ' expected", 39),
        ("AttValue: ' expected", 40),
        ("AttValue: \" expected", 40),
        ("Specification mandates value for attribute", 41),
        ("Comment not terminated", 45),
        ("parsing XML declaration: '?>' expected", 57),
        ("DOCTYPE improperly terminated", 61),
        ("Sequence ']]>' not allowed in content", 62),
        ("CData section not finished", 63),
        (
            "XML declaration allowed only at the start of the document",
            64,
        ),
        ("attributes construct error", 65),
        ("Blank needed here", 65),
        ("String not started expecting", 33),
        ("Malformed declaration expecting version", 96),
        ("StartTag: invalid element name", 68),
        ("xmlParseEntityRef: no name", 68),
        ("Couldn't find end of Start Tag", 73),
        ("Opening and ending tag mismatch", 76),
        ("Premature end of data in tag", 77),
        ("standalone accepts only 'yes' or 'no'", 78),
        ("Double hyphen within comment", 80),
        ("Comment must not contain '--'", 80),
        ("Detected an entity reference loop", 89),
        ("Content error in the internal subset", 118),
    ];
    for (prefix, code) in PREFIXES {
        if starts(prefix) {
            return parser(*code);
        }
    }
    if starts("Entity '") && message.ends_with("' not defined") {
        return parser(26);
    }
    if starts("Attribute ") && message.ends_with(" redefined") {
        return parser(42);
    }
    if starts("Space required") || (starts("ParsePI: PI ") && message.ends_with(" space expected"))
    {
        return parser(65);
    }
    if starts("ParsePI: PI ") && has(" never end") {
        return parser(47);
    }
    parser(1)
}
