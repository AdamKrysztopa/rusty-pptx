//! The Dublin Core properties part (`pptx.oxml.coreprops.CT_CoreProperties` and the logic of
//! `pptx.parts.coreprops.CorePropertiesPart`): text properties limited to 255 characters, W3CDTF
//! timestamps read the way `datetime.strptime` reads them, and the revision number.

use crate::error::{Error, Result};
use crate::oxml::schema_generated::ct_core_properties as cp;
use crate::py::{PyInt, decimal_value, parse_int};
use crate::xml::ns::uri_for_prefix;
use crate::xml::{Document, NodeId, QName};

pub const TEXT_LIMIT: usize = 255;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Text {
    Author,
    Category,
    Comments,
    ContentStatus,
    Identifier,
    Keywords,
    Language,
    LastModifiedBy,
    Subject,
    Title,
    Version,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Stamp {
    Created,
    LastPrinted,
    Modified,
}

impl Stamp {
    fn has_w3cdtf_type(self) -> bool {
        matches!(self, Stamp::Created | Stamp::Modified)
    }
}

fn child(doc: &Document, root: NodeId, which: Text) -> Result<Option<NodeId>> {
    match which {
        Text::Author => cp::creator(doc, root),
        Text::Category => cp::category(doc, root),
        Text::Comments => cp::description(doc, root),
        Text::ContentStatus => cp::contentStatus(doc, root),
        Text::Identifier => cp::identifier(doc, root),
        Text::Keywords => cp::keywords(doc, root),
        Text::Language => cp::language(doc, root),
        Text::LastModifiedBy => cp::lastModifiedBy(doc, root),
        Text::Subject => cp::subject(doc, root),
        Text::Title => cp::title(doc, root),
        Text::Version => cp::version(doc, root),
    }
}

fn child_or_add(doc: &mut Document, root: NodeId, which: Text) -> Result<NodeId> {
    match which {
        Text::Author => cp::get_or_add_creator(doc, root),
        Text::Category => cp::get_or_add_category(doc, root),
        Text::Comments => cp::get_or_add_description(doc, root),
        Text::ContentStatus => cp::get_or_add_contentStatus(doc, root),
        Text::Identifier => cp::get_or_add_identifier(doc, root),
        Text::Keywords => cp::get_or_add_keywords(doc, root),
        Text::Language => cp::get_or_add_language(doc, root),
        Text::LastModifiedBy => cp::get_or_add_lastModifiedBy(doc, root),
        Text::Subject => cp::get_or_add_subject(doc, root),
        Text::Title => cp::get_or_add_title(doc, root),
        Text::Version => cp::get_or_add_version(doc, root),
    }
}

fn stamp_child(doc: &Document, root: NodeId, which: Stamp) -> Result<Option<NodeId>> {
    match which {
        Stamp::Created => cp::created(doc, root),
        Stamp::LastPrinted => cp::lastPrinted(doc, root),
        Stamp::Modified => cp::modified(doc, root),
    }
}

/// `CT_CoreProperties.new_coreProperties()`: an empty `cp:coreProperties` with the three
/// namespaces `nsdecls("cp", "dc", "dcterms")` declares.
pub fn new_core_properties_xml() -> String {
    let decl = |p: &str| format!("xmlns:{p}=\"{}\"", uri_for_prefix(p).unwrap_or_default());
    format!(
        "<cp:coreProperties {} {} {}/>\n",
        decl("cp"),
        decl("dc"),
        decl("dcterms")
    )
}

pub fn new_core_properties() -> Result<Document> {
    Document::parse(new_core_properties_xml().as_bytes())
}

/// `_text_of_element`: the element's text, `""` when the element or its text is absent.
pub fn text_of(doc: &Document, root: NodeId, which: Text) -> Result<String> {
    let Some(el) = child(doc, root, which)? else {
        return Ok(String::new());
    };
    Ok(doc.text(el)?.unwrap_or("").to_owned())
}

/// The message of the 255-character limit for `value`.
pub fn limit_message(value: &str) -> String {
    format!("exceeded {TEXT_LIMIT} char limit for property, got:\n\n'{value}'")
}

/// The error lxml raises for text that XML cannot hold, before anything is written.
pub fn check_text(value: &str) -> Result<()> {
    crate::xml::check_str(value)
}

/// `_get_or_add(prop_name)`, the step of `_set_element_text` between the length check and the
/// assignment.
pub fn add_text_element(doc: &mut Document, root: NodeId, which: Text) -> Result<NodeId> {
    child_or_add(doc, root, which)
}

/// `_set_element_text` for a value already converted with `str()`.
pub fn set_text(doc: &mut Document, root: NodeId, which: Text, value: &str) -> Result<()> {
    if value.chars().count() > TEXT_LIMIT {
        return Err(Error::Value(limit_message(value)));
    }
    let el = add_text_element(doc, root, which)?;
    doc.set_text(el, Some(value))
}

/// `revision_number` (getter): absent, empty, non-integer, negative and over-long revisions are
/// 0, under the integer-string limit this thread last set (`py::set_int_digit_limit`).
pub fn revision_of(doc: &Document, root: NodeId) -> Result<PyInt> {
    let zero = PyInt::Small(0);
    let Some(el) = cp::revision(doc, root)? else {
        return Ok(zero);
    };
    let Some(text) = doc.text(el)? else {
        return Ok(zero);
    };
    Ok(match parse_int(text) {
        Some(n) if !n.is_neg() => n,
        _ => zero,
    })
}

/// `get_or_add_revision()`, the first step of the revision setter.
pub fn add_revision_element(doc: &mut Document, root: NodeId) -> Result<NodeId> {
    cp::get_or_add_revision(doc, root)
}

/// `revision.text = str(value)`.
pub fn set_revision_text(doc: &mut Document, revision: NodeId, text: &str) -> Result<()> {
    doc.set_text(revision, Some(text))
}

/// A naive timestamp with whole seconds, as the W3CDTF templates produce.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Moment {
    pub year: i32,
    pub month: u8,
    pub day: u8,
    pub hour: u8,
    pub minute: u8,
    pub second: u8,
}

fn leap(year: i32) -> bool {
    year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
}

fn month_len(year: i32, month: u8) -> u8 {
    match month {
        2 if leap(year) => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

fn days_from_civil(year: i32, month: u8, day: u8) -> i64 {
    let y = i64::from(year) - i64::from(month <= 2);
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let m = i64::from(month);
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + i64::from(day) - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

fn civil_from_days(z: i64) -> (i32, u8, u8) {
    let z = z + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = (doy - (153 * mp + 2) / 5 + 1) as u8;
    let month = if mp < 10 { mp + 3 } else { mp - 9 } as u8;
    let year = (yoe + era * 400 + i64::from(month <= 2)) as i32;
    (year, month, day)
}

impl Moment {
    fn valid(self) -> bool {
        (1..=9999).contains(&self.year)
            && (1..=12).contains(&self.month)
            && (1..=month_len(self.year, self.month)).contains(&self.day)
            && self.hour < 24
            && self.minute < 60
            && self.second < 60
    }

    fn shifted(self, minutes: i64) -> Result<Moment> {
        let seconds = days_from_civil(self.year, self.month, self.day) * 86_400
            + i64::from(self.hour) * 3600
            + i64::from(self.minute) * 60
            + i64::from(self.second)
            + minutes * 60;
        let (days, rest) = (seconds.div_euclid(86_400), seconds.rem_euclid(86_400));
        let (year, month, day) = civil_from_days(days);
        if !(1..=9999).contains(&year) {
            return Err(Error::Overflow("date value out of range".into()));
        }
        Ok(Moment {
            year,
            month,
            day,
            hour: (rest / 3600) as u8,
            minute: (rest % 3600 / 60) as u8,
            second: (rest % 60) as u8,
        })
    }
}

/// One element of a `strptime` format: a literal or a directive.
#[derive(Clone, Copy)]
enum Tok {
    Lit(char),
    Year,
    Month,
    Day,
    Hour,
    Minute,
    Second,
}

use Tok::{Day, Hour, Lit, Minute, Month, Second, Year};

const FULL: [Tok; 11] = [
    Year,
    Lit('-'),
    Month,
    Lit('-'),
    Day,
    Lit('T'),
    Hour,
    Lit(':'),
    Minute,
    Lit(':'),
    Second,
];
const DATE: [Tok; 5] = [Year, Lit('-'), Month, Lit('-'), Day];
const MONTH: [Tok; 3] = [Year, Lit('-'), Month];
const YEAR: [Tok; 1] = [Year];
const TEMPLATES: [&[Tok]; 4] = [&FULL, &DATE, &MONTH, &YEAR];

/// One character of a directive's regex alternative.
#[derive(Clone, Copy)]
enum Cls {
    Range(char, char),
    Is(char),
    Digit,
}

use Cls::{Digit, Is, Range};

impl Cls {
    fn takes(self, c: char) -> bool {
        match self {
            Range(lo, hi) => (lo..=hi).contains(&c),
            Is(x) => x == c,
            Digit => decimal_value(c).is_some(),
        }
    }
}

type Alt = &'static [Cls];

/// The alternatives of `_strptime`'s regex for a directive, in the order the regex tries them.
fn alternatives(tok: Tok, space_hour: bool) -> &'static [Alt] {
    match tok {
        Year => &[&[Digit, Digit, Digit, Digit]],
        Month => &[
            &[Is('1'), Range('0', '2')],
            &[Is('0'), Range('1', '9')],
            &[Range('1', '9')],
        ],
        Day => &[
            &[Is('3'), Range('0', '1')],
            &[Range('1', '2'), Digit],
            &[Is('0'), Range('1', '9')],
            &[Range('1', '9')],
            &[Is(' '), Range('1', '9')],
        ],
        Hour if space_hour => &[
            &[Is('2'), Range('0', '3')],
            &[Range('0', '1'), Digit],
            &[Digit],
            &[Is(' '), Digit],
        ],
        Hour => &[
            &[Is('2'), Range('0', '3')],
            &[Range('0', '1'), Digit],
            &[Digit],
        ],
        Minute => &[&[Range('0', '5'), Digit], &[Digit]],
        Second => &[
            &[Is('6'), Range('0', '1')],
            &[Range('0', '5'), Digit],
            &[Digit],
        ],
        Lit(_) => &[],
    }
}

fn number(chars: &[char]) -> i32 {
    chars
        .iter()
        .filter_map(|&c| decimal_value(c))
        .fold(0, |n, d| n * 10 + d as i32)
}

fn lit_matches(want: char, c: char) -> bool {
    want == c || (want.is_ascii_alphabetic() && want.eq_ignore_ascii_case(&c))
}

/// The directive values of a match, at most the six a template has.
#[derive(Default)]
struct Vals {
    seen: [i32; 6],
    len: usize,
}

impl Vals {
    fn push(&mut self, v: i32) {
        self.seen[self.len] = v;
        self.len += 1;
    }

    fn pop(&mut self) {
        self.len -= 1;
    }
}

/// Leftmost-first matching of `toks` at `at`, as the compiled regex does; the result is the
/// end position and the value of each directive.
fn run(toks: &[Tok], data: &[char], at: usize, vals: &mut Vals, space_hour: bool) -> Option<usize> {
    let Some((&tok, rest)) = toks.split_first() else {
        return Some(at);
    };
    if let Lit(want) = tok {
        return match data.get(at) {
            Some(&c) if lit_matches(want, c) => run(rest, data, at + 1, vals, space_hour),
            _ => None,
        };
    }
    'alt: for alt in alternatives(tok, space_hour) {
        let Some(span) = data.get(at..at + alt.len()) else {
            continue;
        };
        for (cls, &c) in alt.iter().zip(span) {
            if !cls.takes(c) {
                continue 'alt;
            }
        }
        vals.push(number(span));
        if let Some(end) = run(rest, data, at + alt.len(), vals, space_hour) {
            return Some(end);
        }
        vals.pop();
    }
    None
}

/// `datetime.strptime(data, template)`, `None` for the `ValueError` it raises.
fn strptime(data: &[char], toks: &[Tok], space_hour: bool) -> Option<Moment> {
    let mut vals = Vals::default();
    let end = run(toks, data, 0, &mut vals, space_hour)?;
    if end != data.len() {
        return None;
    }
    let mut it = vals.seen[..vals.len].iter().copied();
    let moment = Moment {
        year: it.next()?,
        month: it.next().unwrap_or(1) as u8,
        day: it.next().unwrap_or(1) as u8,
        hour: it.next().unwrap_or(0) as u8,
        minute: it.next().unwrap_or(0) as u8,
        second: it.next().unwrap_or(0) as u8,
    };
    moment.valid().then_some(moment)
}

fn could_not_parse(text: &str) -> Error {
    Error::Value(format!("could not parse W3CDTF datetime string '{text}'"))
}

/// `_offset_dt`: `offset` is `+hh:mm` or `-hh:mm`; the offset is subtracted for `+`.
fn offset_moment(base: Moment, offset: &[char]) -> Result<Moment> {
    let bad = || {
        Error::Value(format!(
            "{} is not a valid offset string",
            crate::py::repr_str(&offset.iter().collect::<String>())
        ))
    };
    let (sign, hh, mm) = match offset {
        [s @ ('+' | '-'), h1, h2, ':', m1, m2]
            if [h1, h2, m1, m2]
                .iter()
                .all(|c| decimal_value(**c).is_some()) =>
        {
            (*s, number(&[*h1, *h2]), number(&[*m1, *m2]))
        }
        _ => return Err(bad()),
    };
    let factor = if sign == '+' { -1 } else { 1 };
    base.shifted(i64::from(factor) * (i64::from(hh) * 60 + i64::from(mm)))
}

/// `_parse_W3CDTF_to_datetime`: `ValueError` when no template reads the first 19 characters,
/// `OverflowError` when a 6-character offset carries the result out of the datetime range.
pub fn parse_w3cdtf(text: &str) -> Result<Moment> {
    parse_w3cdtf_with_hour(text, false)
}

/// Parse with the running Python interpreter's space-padded hour behavior.
pub fn parse_w3cdtf_with_hour(text: &str, space_hour: bool) -> Result<Moment> {
    let mut head = ['\0'; 19];
    let mut tail = ['\0'; 7];
    let (mut heads, mut tails) = (0, 0);
    for c in text.chars() {
        if heads < head.len() {
            head[heads] = c;
            heads += 1;
        } else {
            if tails < tail.len() {
                tail[tails] = c;
            }
            tails += 1;
        }
    }
    let mut found = None;
    for toks in TEMPLATES {
        if let Some(m) = strptime(&head[..heads], toks, space_hour) {
            found = Some(m);
        }
    }
    let moment = found.ok_or_else(|| could_not_parse(text))?;
    if tails == 6 {
        return offset_moment(moment, &tail[..6]);
    }
    Ok(moment)
}

/// `_datetime_of_element`: `None` for an absent element, absent text or an unparseable text.
pub fn stamp_of(doc: &Document, root: NodeId, which: Stamp) -> Result<Option<Moment>> {
    stamp_of_with_hour(doc, root, which, false)
}

/// Read a timestamp with the running interpreter's space-padded hour behavior.
pub fn stamp_of_with_hour(
    doc: &Document,
    root: NodeId,
    which: Stamp,
    space_hour: bool,
) -> Result<Option<Moment>> {
    let Some(el) = stamp_child(doc, root, which)? else {
        return Ok(None);
    };
    let Some(text) = doc.text(el)? else {
        return Ok(None);
    };
    match parse_w3cdtf_with_hour(text, space_hour) {
        Ok(m) => Ok(Some(m)),
        Err(Error::Value(_)) => Ok(None),
        Err(e) => Err(e),
    }
}

/// The `_get_or_add(prop_name)` step of `_set_element_datetime`.
pub fn add_stamp_element(doc: &mut Document, root: NodeId, which: Stamp) -> Result<NodeId> {
    match which {
        Stamp::Created => cp::get_or_add_created(doc, root),
        Stamp::LastPrinted => cp::get_or_add_lastPrinted(doc, root),
        Stamp::Modified => cp::get_or_add_modified(doc, root),
    }
}

/// The rest of `_set_element_datetime`: the text, and for `created` and `modified` the
/// `xsi:type="dcterms:W3CDTF"` attribute, with the `xsi` declaration left on the root.
pub fn set_stamp_text(
    doc: &mut Document,
    root: NodeId,
    el: NodeId,
    which: Stamp,
    text: Option<&str>,
) -> Result<()> {
    doc.set_text(el, text)?;
    if which.has_w3cdtf_type() {
        let marker = QName::from_prefixed("xsi:foo")?;
        doc.set_attr(root, marker.clone(), "bar")?;
        doc.set_attr(el, QName::from_prefixed("xsi:type")?, "dcterms:W3CDTF")?;
        doc.remove_attr(root, &marker)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests;

#[cfg(test)]
mod space_hour_tests {
    use super::{Moment, parse_w3cdtf_with_hour};

    #[test]
    fn space_padded_hour_follows_interpreter_flag() {
        // Oracle probe (Python 3.13.18 + python-pptx 1.0.2): space-padded hours parse;
        // older CPython 3.9-3.12 rejects them.
        let cases = [
            (
                "2003-12-31T 1:02:03Z",
                Moment {
                    year: 2003,
                    month: 12,
                    day: 31,
                    hour: 1,
                    minute: 2,
                    second: 3,
                },
            ),
            (
                "2003-12-31T 1:02:03",
                Moment {
                    year: 2003,
                    month: 12,
                    day: 31,
                    hour: 1,
                    minute: 2,
                    second: 3,
                },
            ),
            (
                "2003-12-31T 9:00:00-01:00",
                Moment {
                    year: 2003,
                    month: 12,
                    day: 31,
                    hour: 10,
                    minute: 0,
                    second: 0,
                },
            ),
        ];
        for (text, want) in cases {
            assert_eq!(parse_w3cdtf_with_hour(text, true).unwrap(), want, "{text}");
            assert!(parse_w3cdtf_with_hour(text, false).is_err(), "{text}");
        }
    }
}
