//! Input decoding and the XML declaration, following libxml2's `xmlDetectEncoding` and
//! `xmlParseXMLDecl`: autodetected UTF-16/UCS-4 wins over the declaration; otherwise the
//! declared encoding takes over right after its closing quote.

use std::borrow::Cow;

use encoding_rs::Encoding;

use super::charsets::{Charset, EXCEPTIONS, Exceptions, LABELS, TABLES, UNDEFINED};

use super::conform::{Diags, PResult, is_blank};
use super::decode_iso as iso;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Auto {
    None,
    Utf8,
    Utf16Le,
    Utf16Be,
    Utf32Le,
    Utf32Be,
    Other,
}

pub(crate) struct Decoded<'a> {
    pub text: Cow<'a, str>,
    pub version: Option<String>,
    pub encoding: Option<String>,
    pub standalone: Option<bool>,
    /// Offset just past the XML declaration (0 if there is none).
    pub decl_end: usize,
    /// The input stops decoding at this offset of `text`, which holds the decodable prefix.
    pub trunc: Option<(usize, Trunc)>,
}

pub(crate) enum Trunc {
    /// Undecodable UTF-8, which libxml2 meets while reading: an earlier error still wins.
    /// A sequence cut short by the end of the input has its own message in character data.
    InStream(String, Option<String>),
    /// A converter holds an incomplete trailing sequence, reported only when libxml2
    /// flushes it at the end of a document without earlier errors.
    Incomplete,
    /// An invalid sequence follows in input that libxml2 converts only if the parser reads
    /// to within [`INPUT_CHUNK`] bytes of this offset.
    Lazy,
}

/// libxml2 reads memory input in pieces of this many bytes.
const PIECE: usize = 4000;
/// The conversion that follows an encoding switch stops after this many bytes of output.
const SWITCH_OUT: usize = 4000;
/// `xmlParserGrow` reads and converts the next piece once fewer bytes than this are left.
pub(crate) const INPUT_CHUNK: usize = 250;

/// How much of `text` libxml2 has converted before the conversion that meets the invalid
/// sequence ending `end` bytes into input that starts `offset` bytes into the document;
/// `None` if the switch itself meets it. `decoded(n)` is the length of the text the first
/// `n` bytes of that input decode to.
fn converted_before(
    text: &str,
    end: usize,
    offset: usize,
    decoded: impl Fn(usize) -> usize,
) -> Option<usize> {
    // the input read by the time the switch happens, and the end of the invalid sequence
    let read = ((offset + INPUT_CHUNK) / PIECE + 1) * PIECE;
    let fail = offset + end;
    let at_switch = text.floor_char_boundary(SWITCH_OUT);
    if fail <= read {
        return (text.len() > SWITCH_OUT).then_some(at_switch);
    }
    let before = (fail - 1) / PIECE * PIECE;
    let seen = decoded(before - offset);
    Some(if before == read {
        seen.min(at_switch)
    } else {
        seen
    })
}

impl Decoding {
    fn text_len(&self) -> usize {
        match self {
            Decoding::Done(s) | Decoding::Incomplete(s) => s.len(),
            Decoding::Failed { text, .. } => text.len(),
        }
    }
}

/// Decode `bytes`; on failure the second value is the text to locate the error in.
pub(crate) fn decode<'a>(bytes: &'a [u8], diags: &mut Diags) -> Result<Decoded<'a>, String> {
    if bytes.starts_with(&[0x4C, 0x6F, 0xA7, 0x94]) {
        diags.fatal("Unsupported encoding: detecting EBCDIC\n", 0);
        return Err(String::new());
    }
    let (auto, body) = detect(bytes);
    let convert = |b: &[u8]| match auto {
        Auto::Utf16Le => Some(utf16(b, false)),
        Auto::Utf16Be => Some(utf16(b, true)),
        Auto::Utf32Le => Some(ucs4(b, false, false)),
        Auto::Utf32Be => Some(ucs4(b, true, false)),
        Auto::Other => Some(ucs4(b, body.starts_with(&[0, 0, 0, b'<']), false)),
        _ => None,
    };
    let converted = convert(body);
    let (text, trunc): (Cow<'a, str>, Option<(usize, Trunc)>) = match (auto, converted) {
        (_, Some(Decoding::Done(s))) => (Cow::Owned(s), None),
        (_, Some(Decoding::Incomplete(s))) => {
            let t = s.len();
            (Cow::Owned(s), Some((t, Trunc::Incomplete)))
        }
        (_, Some(Decoding::Failed { mut text, end })) => {
            let decoded = |n: usize| convert(&body[..n]).map_or(0, |d| d.text_len());
            let Some(e) = converted_before(&text, end, bytes.len() - body.len(), decoded) else {
                diags.fatal(INVALID_BYTES, 0);
                return Err(String::new());
            };
            text.truncate(e);
            (Cow::Owned(text), Some((e, Trunc::Lazy)))
        }
        (Auto::Utf8, None) => utf8(body),
        _ => return no_bom(body, diags),
    };
    let b = text.as_bytes();
    if !(b.starts_with(b"<?xml") && b.len() > 5 && is_blank(b[5])) {
        return Ok(Decoded {
            text,
            version: None,
            encoding: None,
            standalone: None,
            decl_end: 0,
            trunc,
        });
    }
    let head = decl_head(b, diags).map_err(|_| text.to_string())?;
    if let Some((name, _)) = &head.encoding {
        let allowed: &[&str] = match auto {
            Auto::Utf8 => &["UTF-8", "UTF8"],
            Auto::Utf16Le => &["UTF-16", "UTF-16LE", "UTF16"],
            Auto::Utf16Be => &["UTF-16", "UTF-16BE", "UTF16"],
            _ => &[],
        };
        if !allowed.is_empty() && !allowed.iter().any(|a| a.eq_ignore_ascii_case(name)) {
            diags.warning();
        }
    }
    let (standalone, end) =
        decl_tail(b, head.pos, head.encoding.is_some(), diags).map_err(|_| text.to_string())?;
    Ok(Decoded {
        version: head.version,
        encoding: head.encoding.map(|(n, _)| n),
        standalone,
        decl_end: end,
        text,
        trunc,
    })
}

pub(crate) const INVALID_BYTES: &str = "Invalid bytes in character encoding";

fn detect(b: &[u8]) -> (Auto, &[u8]) {
    if b.len() < 4 {
        return (Auto::None, b);
    }
    match (b[0], b[1], b[2], b[3]) {
        (0, 0, 0xFE, 0xFF) => (Auto::Utf32Be, &b[4..]),
        (0xFF, 0xFE, 0, 0) => (Auto::Utf32Le, &b[4..]),
        (0, 0, 0, 0x3C) | (0x3C, 0, 0, 0) => (Auto::Other, b),
        (0, 0x3C, 0, 0x3F) => (Auto::Utf16Be, b),
        (0x3C, 0, 0x3F, 0) => (Auto::Utf16Le, b),
        (0xEF, 0xBB, 0xBF, _) => (Auto::Utf8, &b[3..]),
        (0xFE, 0xFF, _, _) => (Auto::Utf16Be, &b[2..]),
        (0xFF, 0xFE, _, _) => (Auto::Utf16Le, &b[2..]),
        _ => (Auto::None, b),
    }
}

fn utf8(b: &[u8]) -> (Cow<'_, str>, Option<(usize, Trunc)>) {
    match std::str::from_utf8(b) {
        Ok(s) => (Cow::Borrowed(s), None),
        Err(e) => {
            let valid = e.valid_up_to();
            let prefix = std::str::from_utf8(&b[..valid]).unwrap_or_default();
            let incomplete = format!("Incomplete UTF-8 sequence starting with {:02X}", b[valid]);
            let cut = e.error_len().is_none() || utf8_cut_short(&b[valid..]);
            let trunc = Trunc::InStream(INVALID_BYTES.to_owned(), cut.then_some(incomplete));
            (Cow::Borrowed(prefix), Some((valid, trunc)))
        }
    }
}

/// `xmlCurrentChar`, which reads character data, counts the bytes left before it looks at
/// them, so an invalid lead byte near the end of the input reads as a sequence cut short.
fn utf8_cut_short(rest: &[u8]) -> bool {
    let continues = |i: usize| rest[i] & 0xC0 == 0x80;
    match rest {
        [_] => true,
        [c, _] => *c >= 0xE0 && continues(1),
        [c, _, _] => *c >= 0xF0 && continues(1) && continues(2),
        _ => false,
    }
}

fn utf16(b: &[u8], big: bool) -> Decoding {
    let (units, rest) = b.as_chunks::<2>();
    let unit = |k: usize| {
        if big {
            u16::from_be_bytes(units[k])
        } else {
            u16::from_le_bytes(units[k])
        }
    };
    let mut out = String::with_capacity(b.len() / 2);
    let mut k = 0;
    while k < units.len() {
        let c = unit(k);
        let high = (0xD800..0xDC00).contains(&c);
        // a high surrogate in the last unit still waits for its pair
        if high && k + 1 == units.len() {
            return Decoding::Incomplete(out);
        }
        let n = 1 + usize::from(high);
        let pair = [c, if high { unit(k + 1) } else { 0 }];
        k += n;
        match char::decode_utf16(pair[..n].iter().copied()).next() {
            Some(Ok(ch)) => out.push(ch),
            _ => {
                return Decoding::Failed {
                    text: out,
                    end: 2 * k,
                };
            }
        }
    }
    if rest.is_empty() {
        Decoding::Done(out)
    } else {
        Decoding::Incomplete(out)
    }
}

/// `lenient`: iconv's UCS-4 passes any value up to 0x7FFFFFFF, which libxml2 then rejects
/// as a character; U+FFFF stands in for those. UTF-32 and autodetection are strict.
fn ucs4(b: &[u8], big: bool, lenient: bool) -> Decoding {
    let (units, rest) = b.as_chunks::<4>();
    let mut out = String::with_capacity(b.len() / 4);
    for (k, &c) in units.iter().enumerate() {
        let v = if big {
            u32::from_be_bytes(c)
        } else {
            u32::from_le_bytes(c)
        };
        match char::from_u32(v) {
            Some(ch) => out.push(ch),
            None if lenient && v <= 0x7FFF_FFFF => out.push('\u{FFFF}'),
            None => {
                return Decoding::Failed {
                    text: out,
                    end: 4 * (k + 1),
                };
            }
        }
    }
    if rest.is_empty() {
        Decoding::Done(out)
    } else {
        Decoding::Incomplete(out)
    }
}

/// No BOM or autodetected encoding: the declaration (ASCII) may switch the decoder.
fn no_bom<'a>(b: &'a [u8], diags: &mut Diags) -> Result<Decoded<'a>, String> {
    if !(b.starts_with(b"<?xml") && b.len() > 5 && is_blank(b[5])) {
        let (text, trunc) = utf8(b);
        return Ok(Decoded {
            text,
            version: None,
            encoding: None,
            standalone: None,
            decl_end: 0,
            trunc,
        });
    }
    let ascii_prefix = |end: usize| String::from_utf8_lossy(&b[..end.min(b.len())]).into_owned();
    let head = match decl_head(b, diags) {
        Ok(h) => h,
        Err(_) => return Err(ascii_prefix(b.len())),
    };
    let mut trunc = None;
    let text: Cow<'a, str> = match &head.encoding {
        Some((name, at)) if !is_utf8_label(name) => {
            let at = *at;
            let mut s = ascii_prefix(at);
            let body = &b[at..];
            match decode_named(name, body) {
                Some(Decoding::Done(rest)) => s.push_str(&rest),
                Some(Decoding::Incomplete(rest)) => {
                    s.push_str(&rest);
                    trunc = Some((s.len(), Trunc::Incomplete));
                }
                Some(Decoding::Failed { text, end }) => {
                    let decoded =
                        |n: usize| decode_named(name, &body[..n]).map_or(0, |d| d.text_len());
                    let Some(e) = converted_before(&text, end, at, decoded) else {
                        diags.fatal(INVALID_BYTES, at);
                        return Err(s);
                    };
                    s.push_str(&text[..e]);
                    trunc = Some((s.len(), Trunc::Lazy));
                }
                None => {
                    diags.fatal(format!("Unsupported encoding: {name}"), at);
                    return Err(s);
                }
            }
            Cow::Owned(s)
        }
        _ => {
            let (t, tr) = utf8(b);
            trunc = tr;
            t
        }
    };
    let (standalone, end) = decl_tail(text.as_bytes(), head.pos, head.encoding.is_some(), diags)
        .map_err(|_| text.to_string())?;
    Ok(Decoded {
        version: head.version,
        encoding: head.encoding.map(|(n, _)| n),
        standalone,
        decl_end: end,
        text,
        trunc,
    })
}

pub(crate) enum Decoding {
    Done(String),
    /// Everything decoded except an incomplete sequence at the very end.
    Incomplete(String),
    /// An invalid sequence ends `end` bytes into the input, after `text`.
    Failed {
        text: String,
        end: usize,
    },
}

fn is_utf8_label(name: &str) -> bool {
    name.eq_ignore_ascii_case("UTF-8") || name.eq_ignore_ascii_case("UTF8")
}

/// `None` when lxml's iconv does not know the label (or no decoder exists here).
fn decode_named(name: &str, b: &[u8]) -> Option<Decoding> {
    let upper = name.to_ascii_uppercase();
    let i = LABELS
        .binary_search_by(|(l, _)| (*l).cmp(upper.as_str()))
        .ok()?;
    Some(match LABELS[i].1 {
        Charset::Utf8 => match std::str::from_utf8(b) {
            Ok(s) => Decoding::Done(s.to_owned()),
            Err(e) => Decoding::Failed {
                text: String::from_utf8_lossy(&b[..e.valid_up_to()]).into_owned(),
                end: e.valid_up_to() + 1,
            },
        },
        Charset::Utf16Bom => match b {
            [0xFE, 0xFF, rest @ ..] => utf16(rest, true),
            [0xFF, 0xFE, rest @ ..] => utf16(rest, false),
            _ => utf16(b, false),
        },
        Charset::Utf16Be => utf16(b, true),
        Charset::Utf16Le => utf16(b, false),
        Charset::Ucs4Be => ucs4(b, true, true),
        Charset::Ucs4Le => ucs4(b, false, true),
        Charset::Utf32Be => ucs4(b, true, false),
        Charset::Utf32Le => ucs4(b, false, false),
        Charset::Table(t) => {
            let table = &TABLES[t as usize];
            let mut out = String::with_capacity(b.len());
            for (i, &c) in b.iter().enumerate() {
                match char::from_u32(table[c as usize]) {
                    Some(ch) if table[c as usize] != UNDEFINED => out.push(ch),
                    _ => {
                        return Some(Decoding::Failed {
                            text: out,
                            end: i + 1,
                        });
                    }
                }
            }
            Decoding::Done(out)
        }
        Charset::Cjk(label, exceptions) => {
            let enc = Encoding::for_label_no_replacement(label.as_bytes())?;
            decode_cjk(enc, &EXCEPTIONS[exceptions as usize], b)
        }
        Charset::Iso2022Jp => iso::iso2022jp(b, None),
        Charset::Iso2022Jp1 => iso::iso2022jp(b, Some(iso::Jp::Jp1)),
        Charset::Iso2022Jp2 => iso::iso2022jp(b, Some(iso::Jp::Jp2)),
        Charset::Cp50221 => iso::cp50221(b),
        Charset::Iso2022Kr => iso::iso2022kr(b),
        Charset::Iso2022Cn => iso::iso2022cn(b, false),
        Charset::Iso2022CnExt => iso::iso2022cn(b, true),
        Charset::Hz => iso::hz(b),
        Charset::EucTw => iso::euc_tw(b),
        Charset::Utf7 => iso::utf7(b),
        Charset::Johab => iso::johab(b),
        Charset::C99 => iso::c99(b),
        Charset::Java => iso::java(b),
        Charset::Raw94(set) => iso::raw94(set, b),
    })
}

fn seq_key(seq: &[u8]) -> u64 {
    ((seq.len() as u64) << 32) | seq.iter().fold(0, |k, &c| (k << 8) | u64::from(c))
}

fn in_ranges(ranges: &[(u64, u64)], key: u64) -> bool {
    let r = ranges.partition_point(|&(_, hi)| hi < key);
    ranges.get(r).is_some_and(|&(lo, _)| lo <= key)
}

/// The `encoding_rs` decoding of one unit, `false` if it has none.
fn push_base(enc: &'static Encoding, unit: &[u8], out: &mut String) -> bool {
    if let [c @ 0..0x80] = unit {
        out.push(*c as char);
        return true;
    }
    let (s, bad) = enc.decode_without_bom_handling(unit);
    out.push_str(&s);
    !bad
}

/// Split the stream into units as iconv does (a prefix it holds as incomplete takes the
/// next byte) and decode each with `encoding_rs`, except where iconv differs.
pub(crate) fn decode_cjk(enc: &'static Encoding, exc: &Exceptions, b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        let mut n = 1;
        while n < 4 && in_ranges(exc.incomplete, seq_key(&b[i..i + n])) {
            if i + n == b.len() {
                return Decoding::Incomplete(out);
            }
            n += 1;
        }
        let unit = &b[i..i + n];
        let key = seq_key(unit);
        let known = out.len();
        let valid = if in_ranges(exc.invalid, key) {
            false
        } else if let Ok(j) = exc.mapped.binary_search_by_key(&key, |e| e.0) {
            out.push_str(exc.mapped[j].1);
            true
        } else {
            push_base(enc, unit, &mut out)
        };
        i += n;
        if !valid {
            out.truncate(known);
            return Decoding::Failed { text: out, end: i };
        }
    }
    Decoding::Done(out)
}

/// The `encoding_rs` decoding of one unit of a CJK label; `None` if not a CJK label.
#[cfg(feature = "test-hooks")]
pub fn cjk_base_decode(label: &str, b: &[u8]) -> Option<Option<String>> {
    let upper = label.to_ascii_uppercase();
    let i = LABELS
        .binary_search_by(|(l, _)| (*l).cmp(upper.as_str()))
        .ok()?;
    match LABELS[i].1 {
        Charset::Cjk(name, _) => {
            let enc = Encoding::for_label_no_replacement(name.as_bytes())?;
            let mut s = String::new();
            Some(push_base(enc, b, &mut s).then_some(s))
        }
        _ => None,
    }
}

struct Head {
    version: Option<String>,
    encoding: Option<(String, usize)>,
    pos: usize,
}

fn skip_blanks(b: &[u8], mut p: usize) -> usize {
    while p < b.len() && is_blank(b[p]) {
        p += 1;
    }
    p
}

fn at(b: &[u8], p: usize) -> u8 {
    b.get(p).copied().unwrap_or(0)
}

const STRING_NOT_CLOSED: &str = "String not closed expecting \" or '";
const STRING_NOT_STARTED: &str = "String not started expecting ' or \"";

/// `<?xml` S VersionInfo EncodingDecl? — stops right after the encoding name's closing quote.
fn decl_head(b: &[u8], diags: &mut Diags) -> PResult<Head> {
    let mut p = skip_blanks(b, 5);
    let mut version = None;
    if b[p..].starts_with(b"version") {
        p = skip_blanks(b, p + 7);
        if at(b, p) != b'=' {
            return Err(diags.fatal("expected '='", p));
        }
        p = skip_blanks(b, p + 1);
        let q = at(b, p);
        if q == b'"' || q == b'\'' {
            p += 1;
            let start = p;
            let mut ok = b.get(p).is_some_and(u8::is_ascii_digit) && at(b, p + 1) == b'.';
            if ok {
                p += 2;
                while at(b, p).is_ascii_digit() {
                    p += 1;
                }
            } else {
                p += usize::from(at(b, p).is_ascii_digit());
                ok = false;
            }
            let num = ok.then(|| String::from_utf8_lossy(&b[start..p]).into_owned());
            if at(b, p) != q {
                return Err(diags.fatal(STRING_NOT_CLOSED, p));
            }
            p += 1;
            version = num;
        } else {
            return Err(diags.fatal(STRING_NOT_STARTED, p));
        }
    }
    match &version {
        None => return Err(diags.fatal("Malformed declaration expecting version", p)),
        Some(v) if v != "1.0" => {
            if v.starts_with("1.") {
                diags.warning_at(format!("Unsupported version '{v}'"), p);
            } else {
                return Err(diags.fatal(format!("Unsupported version '{v}'"), p));
            }
        }
        _ => {}
    }
    if !is_blank(at(b, p)) {
        if at(b, p) == b'?' && at(b, p + 1) == b'>' {
            return Ok(Head {
                version,
                encoding: None,
                pos: p,
            });
        }
        return Err(diags.fatal("Blank needed here", p));
    }
    p = skip_blanks(b, p);
    if !b[p..].starts_with(b"encoding") {
        return Ok(Head {
            version,
            encoding: None,
            pos: p,
        });
    }
    p = skip_blanks(b, p + 8);
    if at(b, p) != b'=' {
        return Err(diags.fatal("expected '='", p));
    }
    p = skip_blanks(b, p + 1);
    let q = at(b, p);
    if q != b'"' && q != b'\'' {
        return Err(diags.fatal(STRING_NOT_STARTED, p));
    }
    p += 1;
    let start = p;
    if !at(b, p).is_ascii_alphabetic() {
        return Err(diags.fatal("Invalid XML encoding name", p));
    }
    while matches!(at(b, p), b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'.' | b'_' | b'-') {
        p += 1;
    }
    let name = String::from_utf8_lossy(&b[start..p]).into_owned();
    if at(b, p) != q {
        return Err(diags.fatal(STRING_NOT_CLOSED, p));
    }
    p += 1;
    Ok(Head {
        version,
        encoding: Some((name, p)),
        pos: p,
    })
}

/// The rest of the declaration after [`decl_head`], on decoded text.
fn decl_tail(
    b: &[u8],
    mut p: usize,
    has_encoding: bool,
    diags: &mut Diags,
) -> PResult<(Option<bool>, usize)> {
    if at(b, p) == b'?' && at(b, p + 1) == b'>' {
        return Ok((None, p + 2));
    }
    if has_encoding && !is_blank(at(b, p)) {
        return Err(diags.fatal("Blank needed here", p));
    }
    p = skip_blanks(b, p);
    let mut standalone = None;
    if b[p..].starts_with(b"standalone") {
        p = skip_blanks(b, p + 10);
        if at(b, p) != b'=' {
            return Err(diags.fatal("expected '='", p));
        }
        p = skip_blanks(b, p + 1);
        let q = at(b, p);
        if q != b'"' && q != b'\'' {
            return Err(diags.fatal(STRING_NOT_STARTED, p));
        }
        p += 1;
        if b[p..].starts_with(b"no") {
            standalone = Some(false);
            p += 2;
        } else if b[p..].starts_with(b"yes") {
            standalone = Some(true);
            p += 3;
        } else {
            return Err(diags.fatal("standalone accepts only 'yes' or 'no'", p));
        }
        if at(b, p) != q {
            return Err(diags.fatal(STRING_NOT_CLOSED, p));
        }
        p += 1;
    }
    p = skip_blanks(b, p);
    if at(b, p) == b'?' && at(b, p + 1) == b'>' {
        return Ok((standalone, p + 2));
    }
    Err(diags.fatal("parsing XML declaration: '?>' expected", p))
}
