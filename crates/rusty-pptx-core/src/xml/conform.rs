//! Well-formedness rules shared by the parser: character classes, names, limits and the
//! libxml2 diagnostic model that decides accept/reject the way lxml does.

use crate::error::Error;

/// libxml2 limits without `XML_PARSE_HUGE` (lxml `huge_tree=False`), verified against lxml.
pub(crate) const MAX_DEPTH: usize = 256;
pub(crate) const MAX_NAME_LEN: usize = 50_000;
pub(crate) const MAX_TEXT_LEN: usize = 10_000_000;

pub(crate) fn is_char(c: char) -> bool {
    matches!(c as u32, 0x9 | 0xA | 0xD | 0x20..=0xD7FF | 0xE000..=0xFFFD | 0x10000..=0x10FFFF)
}

pub(crate) fn is_blank(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\n' | b'\r')
}

/// XML 1.0 fifth-edition NameStartChar, as libxml2 applies it to every document.
pub(crate) fn is_name_start(c: char) -> bool {
    matches!(c as u32,
        0x3A | 0x41..=0x5A | 0x5F | 0x61..=0x7A | 0xC0..=0xD6 | 0xD8..=0xF6 | 0xF8..=0x2FF
        | 0x370..=0x37D | 0x37F..=0x1FFF | 0x200C..=0x200D | 0x2070..=0x218F
        | 0x2C00..=0x2FEF | 0x3001..=0xD7FF | 0xF900..=0xFDCF | 0xFDF0..=0xFFFD
        | 0x10000..=0xEFFFF)
}

pub(crate) fn is_name_char(c: char) -> bool {
    is_name_start(c)
        || matches!(c as u32, 0x2D | 0x2E | 0x30..=0x39 | 0xB7 | 0x300..=0x36F | 0x203F..=0x2040)
}

/// `xmlValidateNCName`, which still uses the character classes of XML 1.0 fourth edition.
pub(crate) fn is_ncname_4th(s: &str) -> bool {
    use super::ncname4::{LATER, START};
    let within = |ranges: &[(u32, u32)], c: char| {
        let c = c as u32;
        let i = ranges.partition_point(|&(_, hi)| hi < c);
        ranges.get(i).is_some_and(|&(lo, _)| lo <= c)
    };
    let mut chars = s.chars();
    chars.next().is_some_and(|c| within(&START, c)) && chars.all(|c| within(&LATER, c))
}

/// Whether `s` is an XML 1.0 fifth-edition name without a namespace prefix.
pub fn is_ncname(s: &str) -> bool {
    let mut it = s.chars();
    matches!(it.next(), Some(c) if c != ':' && is_name_start(c))
        && it.all(|c| c != ':' && is_name_char(c))
}

pub(crate) fn is_pubid_char(b: u8) -> bool {
    matches!(b,
        b' ' | b'\r' | b'\n' | b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9'
        | b'-' | b'\'' | b'(' | b')' | b'+' | b',' | b'.' | b'/' | b':' | b'=' | b'?'
        | b';' | b'!' | b'*' | b'#' | b'@' | b'$' | b'_' | b'%')
}

const NAME_START: u8 = 1;
const NAME_CHAR: u8 = 2;

static ASCII_NAME: [u8; 128] = {
    let mut t = [0u8; 128];
    let mut i = 0;
    while i < 128 {
        let c = i as u8;
        let start = c == b':' || c == b'_' || c.is_ascii_alphabetic();
        let name = start || c == b'-' || c == b'.' || c.is_ascii_digit();
        t[i] = (if start { NAME_START } else { 0 }) | (if name { NAME_CHAR } else { 0 });
        i += 1;
    }
    t
};

/// Byte length of the name at `s`; `colon` decides whether `:` is a name character.
fn scan_name(s: &str, colon: bool) -> usize {
    let b = s.as_bytes();
    let ok_ascii = |c: u8, class: u8| ASCII_NAME[c as usize] & class != 0 && (colon || c != b':');
    match b.first() {
        Some(&c) if c < 0x80 => {
            if !ok_ascii(c, NAME_START) {
                return 0;
            }
        }
        Some(_) => {
            let c = s.chars().next().unwrap_or('\0');
            if !is_name_start(c) {
                return 0;
            }
        }
        None => return 0,
    }
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if c < 0x80 {
            if !ok_ascii(c, NAME_CHAR) {
                return i;
            }
            i += 1;
        } else {
            let ch = s[i..].chars().next().unwrap_or('\0');
            if !is_name_char(ch) {
                return i;
            }
            i += ch.len_utf8();
        }
    }
    b.len()
}

/// Byte length of the Name starting at `s` (0 if none).
pub(crate) fn name_len(s: &str) -> usize {
    scan_name(s, true)
}

/// Byte length of the NCName starting at `s` (0 if none).
pub(crate) fn ncname_len(s: &str) -> usize {
    scan_name(s, false)
}

pub(crate) fn nmtoken_len(s: &str) -> usize {
    s.char_indices()
        .find(|&(_, c)| !is_name_char(c))
        .map_or(s.len(), |(i, _)| i)
}

pub(crate) fn blanks_len(s: &[u8]) -> usize {
    s.iter().position(|&b| !is_blank(b)).unwrap_or(s.len())
}

/// Offset of the first character libxml2 rejects anywhere in a document, if any.
pub(crate) fn first_invalid_char(b: &[u8]) -> Option<usize> {
    const LO: u64 = 0x0101_0101_0101_0101;
    const HI: u64 = 0x8080_8080_8080_8080;
    let (chunks, _) = b.as_chunks::<8>();
    let mut base = 0;
    for &c in chunks {
        let x = u64::from_le_bytes(c);
        // a byte below 0x20, or 0xEF (lead byte of U+FFFE/U+FFFF), flags the chunk
        let below = x.wrapping_sub(LO * 0x20) & !x & HI;
        let ef = x ^ (LO * 0xEF);
        let is_ef = ef.wrapping_sub(LO) & !ef & HI;
        if below | is_ef != 0
            && let Some(i) = scan_invalid(b, base, base + 8)
        {
            return Some(i);
        }
        base += 8;
    }
    scan_invalid(b, base, b.len())
}

fn scan_invalid(b: &[u8], from: usize, to: usize) -> Option<usize> {
    (from..to).find(|&i| {
        let c = b[i];
        (c < 0x20 && !matches!(c, b'\t' | b'\n' | b'\r'))
            || (c == 0xEF
                && b.get(i + 1) == Some(&0xBF)
                && b.get(i + 2).is_some_and(|&d| d & 0xFE == 0xBE))
    })
}

/// 1-based (line, column) as libxml2 reports them: columns count characters.
pub(crate) fn line_col(text: &str, offset: usize) -> (u64, u64) {
    let offset = offset.min(text.len());
    let before = &text.as_bytes()[..offset];
    let line = 1 + before.iter().filter(|&&b| b == b'\n').count() as u64;
    let start = before
        .iter()
        .rposition(|&b| b == b'\n')
        .map_or(0, |p| p + 1);
    let col = 1 + before[start..]
        .iter()
        .filter(|&&b| (b & 0xC0) != 0x80)
        .count() as u64;
    (line, col)
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum Level {
    Warning,
    Error,
    Fatal,
}

/// Where a diagnostic is reported: an offset in the document text, or a position libxml2
/// takes from an enclosing entity's replacement text.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Pos {
    Off(usize),
    Lc(u64, u64),
}

impl From<usize> for Pos {
    fn from(o: usize) -> Pos {
        Pos::Off(o)
    }
}

/// Raised to unwind the parser after a fatal error; the message lives in [`Diags`].
#[derive(Debug)]
pub(crate) struct Stop;

pub(crate) type PResult<T> = Result<T, Stop>;

/// Diagnostics in libxml2's model. lxml rejects a document when libxml2 saw a fatal error,
/// or when the last diagnostic is an error and some error is not about an undeclared entity.
/// The reported message is the first error or fatal error.
#[derive(Default)]
pub(crate) struct Diags {
    first: Option<(String, Pos)>,
    fatal: bool,
    last: Option<Level>,
    non_entity_error: bool,
    /// Every diagnostic reported, in order, for the thread's error log.
    log: std::collections::VecDeque<(Level, String, Pos)>,
}

/// Diagnostics one parse keeps for the log; a parse that reports more is not a parse of a
/// document anyone reads the log of.
const LOGGED_PER_PARSE: usize = super::diaglog::LIMIT;

impl Diags {
    pub(crate) fn fatal(&mut self, msg: impl Into<String>, at: impl Into<Pos>) -> Stop {
        self.record(Level::Fatal, msg.into(), at.into());
        self.fatal = true;
        self.last = Some(Level::Fatal);
        Stop
    }

    pub(crate) fn error(&mut self, msg: impl Into<String>, at: impl Into<Pos>) {
        self.record(Level::Error, msg.into(), at.into());
        self.last = Some(Level::Error);
        self.non_entity_error = true;
    }

    pub(crate) fn warning(&mut self) {
        self.last = Some(Level::Warning);
    }

    /// [`Diags::warning`] for one libxml2 names in its log.
    pub(crate) fn warning_at(&mut self, msg: impl Into<String>, at: impl Into<Pos>) {
        self.log_entry(Level::Warning, msg.into(), at.into());
        self.last = Some(Level::Warning);
    }

    fn record(&mut self, level: Level, msg: String, at: Pos) {
        if self.first.is_none() {
            self.first = Some((msg.clone(), at));
        }
        self.log_entry(level, msg, at);
    }

    /// The last [`LOGGED_PER_PARSE`] diagnostics are kept, each cut to the length libxml2 keeps.
    fn log_entry(&mut self, level: Level, mut msg: String, at: Pos) {
        const MESSAGE_BYTES: usize = 63_999;
        if msg.len() > MESSAGE_BYTES {
            let mut end = MESSAGE_BYTES;
            while !msg.is_char_boundary(end) {
                end -= 1;
            }
            msg.truncate(end);
        }
        if self.log.len() == LOGGED_PER_PARSE {
            self.log.pop_front();
        }
        self.log.push_back((level, msg, at));
    }

    /// What this parse reported, with positions found in one pass over the text.
    pub(crate) fn entries(
        &mut self,
        text: &str,
        drift: &[(usize, i64)],
    ) -> Vec<super::diaglog::LogEntry> {
        let reported: Vec<_> = std::mem::take(&mut self.log).into_iter().collect();
        let places = locate_many(
            &reported.iter().map(|(_, _, at)| *at).collect::<Vec<_>>(),
            text,
            drift,
        );
        reported
            .into_iter()
            .zip(places)
            .map(|((level, message, _), (line, col))| {
                super::diaglog::LogEntry::new(level, message, line, col)
            })
            .collect()
    }

    pub(crate) fn rejected(&self) -> bool {
        self.fatal || (self.last == Some(Level::Error) && self.non_entity_error)
    }

    /// libxml2's `errNo` is set: some error or fatal error was reported.
    pub(crate) fn has_error(&self) -> bool {
        self.first.is_some()
    }

    pub(crate) fn first_pos(&self) -> Option<Pos> {
        self.first.as_ref().map(|(_, p)| *p)
    }

    /// `drift`: (offset, delta) points where libxml2's column counter goes out of step with
    /// characters for the rest of that line.
    pub(crate) fn into_error(mut self, text: &str, drift: &[(usize, i64)]) -> Error {
        let (msg, at) = self
            .first
            .take()
            .unwrap_or_else(|| ("Document is not well formed".into(), Pos::Off(0)));
        let (line, col) = locate(at, text, drift);
        let code = super::diaglog::classify(&msg).1;
        Error::XmlSyntax {
            msg,
            line,
            col,
            code,
            log: self.entries(text, drift),
            input: None,
        }
    }
}

/// [`locate`] of each place, the text read once up to the furthest.
fn locate_many(ats: &[Pos], text: &str, drift: &[(usize, i64)]) -> Vec<(u64, u64)> {
    let bytes = text.as_bytes();
    let mut order: Vec<usize> = (0..ats.len()).collect();
    order.sort_by_key(|&i| match ats[i] {
        Pos::Off(o) => o.min(bytes.len()),
        Pos::Lc(..) => 0,
    });
    let mut out = vec![(0, 0); ats.len()];
    let (mut at, mut line, mut line_start, mut chars) = (0usize, 1u64, 0usize, 0u64);
    for i in order {
        let Pos::Off(o) = ats[i] else {
            out[i] = locate(ats[i], text, drift);
            continue;
        };
        let o = o.min(bytes.len());
        while at < o {
            let b = bytes[at];
            if b == b'\n' {
                line += 1;
                line_start = at + 1;
                chars = 0;
            } else if b & 0xC0 != 0x80 {
                chars += 1;
            }
            at += 1;
        }
        let shift: i64 = drift
            .iter()
            .filter(|(d, _)| *d >= line_start && *d <= o)
            .map(|(_, d)| d)
            .sum();
        out[i] = (line, ((chars + 1) as i64 + shift).max(1) as u64);
    }
    out
}

/// The 1-based line and column of `at` in `text`, as libxml2 counts them.
fn locate(at: Pos, text: &str, drift: &[(usize, i64)]) -> (u64, u64) {
    match at {
        Pos::Off(o) => {
            let (line, col) = line_col(text, o);
            let o = o.min(text.len());
            let line_start = text.as_bytes()[..o]
                .iter()
                .rposition(|&b| b == b'\n')
                .map_or(0, |p| p + 1);
            let d: i64 = drift
                .iter()
                .filter(|(at, _)| *at >= line_start && *at <= o)
                .map(|(_, d)| d)
                .sum();
            (line, (col as i64 + d).max(1) as u64)
        }
        Pos::Lc(l, c) => (l, c),
    }
}

/// libxml2 `xmlParse3986URIReference` (strict): `None` if invalid, else whether it is absolute.
pub(crate) fn is_uri_reference(s: &str) -> Option<bool> {
    let b = s.as_bytes();
    if uri_absolute(b) {
        return Some(true);
    }
    uri_relative(b).then_some(false)
}

fn ub(b: &[u8], i: usize) -> u8 {
    b.get(i).copied().unwrap_or(0)
}

fn u_unreserved(c: u8) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, b'-' | b'.' | b'_' | b'~')
}

fn u_sub_delim(c: u8) -> bool {
    matches!(
        c,
        b'!' | b'$' | b'&' | b'\'' | b'(' | b')' | b'*' | b'+' | b',' | b';' | b'='
    )
}

fn u_pct(b: &[u8], i: usize) -> bool {
    ub(b, i) == b'%' && ub(b, i + 1).is_ascii_hexdigit() && ub(b, i + 2).is_ascii_hexdigit()
}

fn u_pchar(b: &[u8], i: usize) -> bool {
    let c = ub(b, i);
    u_unreserved(c) || u_pct(b, i) || u_sub_delim(c) || c == b':' || c == b'@'
}

fn u_next(b: &[u8], i: usize) -> usize {
    if ub(b, i) == b'%' { i + 3 } else { i + 1 }
}

fn u_segment(b: &[u8], mut i: usize, forbid: u8, empty: bool) -> Option<usize> {
    if !u_pchar(b, i) || ub(b, i) == forbid {
        return empty.then_some(i);
    }
    i = u_next(b, i);
    while u_pchar(b, i) && ub(b, i) != forbid {
        i = u_next(b, i);
    }
    Some(i)
}

fn u_path_abempty(b: &[u8], mut i: usize) -> Option<usize> {
    while ub(b, i) == b'/' {
        i = u_segment(b, i + 1, 0, true)?;
    }
    Some(i)
}

fn u_path_absolute(b: &[u8], i: usize) -> Option<usize> {
    if ub(b, i) != b'/' {
        return None;
    }
    let mut i = i + 1;
    if let Some(j) = u_segment(b, i, 0, false) {
        i = u_path_abempty(b, j)?;
    }
    Some(i)
}

fn u_path_rest(b: &[u8], i: usize, forbid: u8) -> Option<usize> {
    let i = u_segment(b, i, forbid, false)?;
    u_path_abempty(b, i)
}

fn u_dec_octet(b: &[u8], i: usize) -> Option<usize> {
    let d = |k: usize| ub(b, i + k).is_ascii_digit();
    let c = ub(b, i);
    if !d(0) {
        return None;
    }
    if !d(1) {
        Some(i + 1)
    } else if c != b'0' && d(1) && !d(2) {
        Some(i + 2)
    } else if (c == b'1' && d(1) && d(2))
        || (c == b'2' && (b'0'..=b'4').contains(&ub(b, i + 1)) && d(2))
        || (c == b'2' && ub(b, i + 1) == b'5' && ub(b, i + 2) >= b'0')
    {
        Some(i + 3)
    } else {
        None
    }
}

fn u_host(b: &[u8], i: usize) -> Option<usize> {
    if ub(b, i) == b'[' {
        let j = i + 1 + b.get(i + 1..)?.iter().position(|&c| c == b']')?;
        return Some(j + 1);
    }
    let ipv4 = || -> Option<usize> {
        let mut j = u_dec_octet(b, i)?;
        for _ in 0..3 {
            if ub(b, j) != b'.' {
                return None;
            }
            j = u_dec_octet(b, j + 1)?;
        }
        Some(j)
    };
    if ub(b, i).is_ascii_digit()
        && let Some(j) = ipv4()
        && matches!(ub(b, j), 0 | b':' | b'/' | b'?' | b'#')
    {
        return Some(j);
    }
    let mut j = i;
    while u_unreserved(ub(b, j)) || u_pct(b, j) || u_sub_delim(ub(b, j)) {
        j = u_next(b, j);
    }
    Some(j)
}

fn u_authority(b: &[u8], i: usize) -> Option<usize> {
    let mut j = i;
    while u_unreserved(ub(b, j)) || u_pct(b, j) || u_sub_delim(ub(b, j)) || ub(b, j) == b':' {
        j = u_next(b, j);
    }
    let start = if ub(b, j) == b'@' { j + 1 } else { i };
    let mut k = u_host(b, start)?;
    if ub(b, k) == b':' {
        k += 1;
        if !ub(b, k).is_ascii_digit() {
            return None;
        }
        let mut port: u64 = 0;
        while ub(b, k).is_ascii_digit() {
            port = port * 10 + u64::from(ub(b, k) - b'0');
            if port > i32::MAX as u64 {
                return None;
            }
            k += 1;
        }
    }
    Some(k)
}

fn u_query(b: &[u8], mut i: usize, fragment: bool) -> usize {
    loop {
        let c = ub(b, i);
        if u_pchar(b, i) || c == b'/' || c == b'?' || (fragment && (c == b'[' || c == b']')) {
            i = u_next(b, i);
        } else {
            return i;
        }
    }
}

fn u_tail(b: &[u8], mut i: usize) -> bool {
    if ub(b, i) == b'?' {
        i = u_query(b, i + 1, false);
    }
    if ub(b, i) == b'#' {
        i = u_query(b, i + 1, true);
    }
    i == b.len()
}

fn uri_absolute(b: &[u8]) -> bool {
    if !ub(b, 0).is_ascii_alphabetic() {
        return false;
    }
    let mut i = 1;
    while ub(b, i).is_ascii_alphanumeric() || matches!(ub(b, i), b'+' | b'-' | b'.') {
        i += 1;
    }
    if ub(b, i) != b':' {
        return false;
    }
    i += 1;
    let hier = if ub(b, i) == b'/' && ub(b, i + 1) == b'/' {
        u_authority(b, i + 2).and_then(|j| u_path_abempty(b, j))
    } else if ub(b, i) == b'/' {
        u_path_absolute(b, i)
    } else if u_pchar(b, i) {
        u_path_rest(b, i, 0)
    } else {
        Some(i)
    };
    hier.is_some_and(|j| u_tail(b, j))
}

fn uri_relative(b: &[u8]) -> bool {
    let path = if ub(b, 0) == b'/' && ub(b, 1) == b'/' {
        u_authority(b, 2).and_then(|j| u_path_abempty(b, j))
    } else if ub(b, 0) == b'/' {
        u_path_absolute(b, 0)
    } else if u_pchar(b, 0) {
        u_path_rest(b, 0, b':')
    } else {
        Some(0)
    };
    path.is_some_and(|j| u_tail(b, j))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn name_classes() {
        assert!(is_ncname("a") && is_ncname("é1-.") && is_ncname("_x"));
        assert!(!is_ncname("1a") && !is_ncname("a:b") && !is_ncname("") && !is_ncname("-"));
        assert_eq!(name_len("a:b c"), 3);
        assert_eq!(ncname_len("a:b"), 1);
        assert_eq!(nmtoken_len("12a>"), 3);
    }

    #[test]
    fn positions_count_chars() {
        assert_eq!(line_col("abc", 0), (1, 1));
        assert_eq!(line_col("ab\ncd", 4), (2, 2));
        assert_eq!(line_col("żółw", "żół".len()), (1, 4));
    }

    #[test]
    fn uris_like_libxml2() {
        assert_eq!(
            is_uri_reference("http://schemas.openxmlformats.org/drawingml/2006/main"),
            Some(true)
        );
        assert_eq!(
            is_uri_reference("urn:schemas-microsoft-com:vml"),
            Some(true)
        );
        assert_eq!(is_uri_reference("rel"), Some(false));
        assert_eq!(is_uri_reference("http://x/%41"), Some(true));
        assert_eq!(is_uri_reference("http://u/&v"), Some(true));
        assert_eq!(is_uri_reference("a b"), None);
        assert_eq!(is_uri_reference("%zz"), None);
        assert_eq!(is_uri_reference("é"), None);
    }

    #[test]
    fn invalid_chars_found_at_every_offset() {
        for at in 0..40 {
            let mut s = "x".repeat(40);
            s.replace_range(at..at + 1, "\u{1}");
            assert_eq!(
                first_invalid_char(s.as_bytes()),
                Some(at),
                "control at {at}"
            );
            let mut t = "x".repeat(40);
            t.replace_range(at..at + 1, "\u{FFFF}");
            assert_eq!(first_invalid_char(t.as_bytes()), Some(at), "U+FFFF at {at}");
            let mut u = "x".repeat(40);
            u.replace_range(at..at + 1, "\u{F8FF}\u{FFFD}");
            assert_eq!(
                first_invalid_char(u.as_bytes()),
                None,
                "valid EF-led chars at {at}"
            );
        }
    }

    #[test]
    fn invalid_chars_found() {
        assert_eq!(first_invalid_char("<a>\u{1}</a>".as_bytes()), Some(3));
        assert_eq!(first_invalid_char("<a>\u{FFFE}</a>".as_bytes()), Some(3));
        assert_eq!(first_invalid_char("<a>\t\r\n\u{FFFD}</a>".as_bytes()), None);
    }
}
