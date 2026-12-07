//! Parser driven by quick-xml events, with libxml2's checks, positions and messages layered on
//! top (lxml `XMLParser(remove_blank_text=True, resolve_entities=False)`).

use quick_xml::events::Event;
use quick_xml::reader::Reader;
use rustc_hash::{FxHashMap, FxHashSet};

use super::conform::{
    Diags, MAX_DEPTH, MAX_NAME_LEN, MAX_TEXT_LEN, PResult, Pos, Stop, blanks_len,
    first_invalid_char, is_blank, is_char, is_ncname_4th, is_uri_reference, line_col, name_len,
    ncname_len, nmtoken_len,
};
use super::decode::{self, INPUT_CHUNK, INVALID_BYTES, Trunc};
use super::dtd::{self, DISCARD, Dtd, ElemType, EntityKind};
use super::ns::{XML_NS, XMLNS_NS};
use super::store::{Span32, TextPair};
use super::{Atom, Ns, QName};
use super::{Attr, Doctype, Document, NIL, Node, NodeKind, NsDecl, SStr, Slot, Store};
use crate::error::{Error, Result};

pub(crate) fn parse(bytes: &[u8]) -> Result<Document> {
    let mut diags = Diags::default();
    let decoded = match decode::decode(bytes, &mut diags) {
        Ok(d) => d,
        Err(text) => return Err(diags.into_error(&text, &[])),
    };
    let text: &str = &decoded.text;
    let mut cx = Ctx {
        diags,
        dtd: Dtd::default(),
        standalone: decoded.standalone,
        atoms: FxHashMap::default(),
        entities: FxHashMap::default(),
        drift: Vec::new(),
        inputs: 0,
        depth_base: 0,
        entity_work: 0,
        main_consumed: 0,
        ids: FxHashSet::default(),
        stopped_at: None,
        converted: match decoded.trunc {
            Some((e, Trunc::Lazy)) => Some(e),
            _ => None,
        },
        grew_at: None,
        grew_inside: false,
        cut: matches!(decoded.trunc, Some((_, Trunc::InStream(..)))),
        ended_in_content: false,
    };
    let mut p = Parser::new(text, &mut cx, Some(Tree::default()));
    let mut outcome = p.document(decoded.decl_end);
    let lazy = p.cx.converted;
    if let Some((t, kind)) = &decoded.trunc
        && lazy.is_none()
        && outcome.is_ok()
        && p.root_done
    {
        let t = *t;
        p.cx.stopped_at = Some(t);
        // no earlier error: undecoded UTF-8 is trailing content, a converter flush fails
        if !p.cx.diags.has_error() {
            let msg = match kind {
                Trunc::InStream(..) => "Extra content at the end of the document",
                Trunc::Incomplete | Trunc::Lazy => INVALID_BYTES,
            };
            outcome = Err(p.cx.diags.fatal(msg, t));
        }
    }
    let tree = p.tree.take();
    let doctype = p.doctype.take();
    if let Some(e) = lazy {
        let near = |q: usize| q + INPUT_CHUNK > e;
        // trailing content libxml2 does not read keeps it from converting the next piece
        if cx.stopped_at.is_none_or(near) {
            let grew = cx.stopped_at.or(cx.grew_at);
            // an error found where more input is converted is reported before the conversion
            let earlier = match (cx.diags.first_pos(), cx.stopped_at) {
                (None, _) => false,
                (Some(_), Some(_)) => outcome.is_ok(),
                (Some(Pos::Off(o)), None) => cx
                    .grew_at
                    .map_or(!near(o), |g| o < g || (o == g && cx.grew_inside && o < e)),
                (Some(Pos::Lc(..)), None) => true,
            };
            let mut d = if earlier { cx.diags } else { Diags::default() };
            d.fatal(INVALID_BYTES, grew.unwrap_or(e));
            return Err(d.into_error(text, &cx.drift));
        }
    }
    if let Some((t, Trunc::InStream(msg_any, in_content))) = decoded
        .trunc
        .as_ref()
        .filter(|(t, _)| cx.stopped_at.is_none_or(|s| *t < s))
    {
        let t = *t;
        let earlier =
            matches!(cx.diags.first_pos(), Some(Pos::Off(o)) if o < t) && cx.diags.rejected();
        if !earlier {
            let mut d = Diags::default();
            let msg = in_content.as_ref().filter(|_| cx.ended_in_content);
            d.fatal(msg.unwrap_or(msg_any).clone(), t);
            return Err(d.into_error(text, &cx.drift));
        }
    }
    if outcome.is_err() || cx.diags.rejected() {
        return Err(cx.diags.into_error(text, &cx.drift));
    }
    let Some(mut tree) = tree else {
        return Err(Error::Value("parser built no tree".into()));
    };
    let log = cx.diags.entries(text, &cx.drift);
    tree.flush();
    let mut doc = Document::from_parts(
        tree.slots,
        tree.top.first().copied().unwrap_or(NIL),
        tree.root,
        decoded.version.unwrap_or_else(|| "1.0".into()).into(),
        decoded.encoding.map(Into::into),
        decoded.standalone,
        doctype,
        internal_entities(&cx.dtd),
        Store {
            texts: tree.texts,
            attrs: tree.attrs,
            decls: tree.decls,
            ..Store::default()
        },
    );
    doc.register_parsed_ids();
    doc.log = log;
    Ok(doc)
}

fn internal_entities(dtd: &Dtd) -> std::sync::Arc<FxHashMap<Box<str>, Box<str>>> {
    let map = dtd
        .general
        .iter()
        .filter_map(|(k, e)| match &e.kind {
            EntityKind::Internal(v) => Some((k.as_str().into(), v.as_str().into())),
            _ => None,
        })
        .collect();
    std::sync::Arc::new(map)
}

pub(crate) struct Ctx {
    pub diags: Diags,
    pub dtd: Dtd,
    pub standalone: Option<bool>,
    atoms: FxHashMap<Box<str>, Atom>,
    entities: FxHashMap<String, EntState>,
    pub drift: Vec<(usize, i64)>,
    /// Entity and parameter-entity texts being parsed, the inputs libxml2 stacks on the document.
    pub inputs: usize,
    /// Open elements (and libxml2's fake entity roots) above the current entity text.
    pub depth_base: usize,
    /// Cumulative bytes/work charged to entity expansion (libxml2 `sizeentities`).
    pub entity_work: u64,
    /// Latest main-document byte offset reached, for entity amplification accounting.
    pub main_consumed: u64,
    /// Values of the ID attributes seen so far.
    ids: FxHashSet<Box<str>>,
    /// Where libxml2 stopped reading: trailing content it never looks at.
    pub stopped_at: Option<usize>,
    /// The end of the text when it is only what libxml2 converts before an invalid sequence.
    pub converted: Option<usize>,
    /// The first piece of content that starts close enough to `converted` to convert more.
    pub grew_at: Option<usize>,
    /// `grew_at` lies inside a piece of content, so an error found there comes first.
    pub grew_inside: bool,
    /// The text stops at undecodable UTF-8 rather than at the end of the input.
    pub cut: bool,
    /// The text ran out between the tags of an open element.
    pub ended_in_content: bool,
}

/// libxml2's input stack holds the document plus at most 19 entities without XML_PARSE_HUGE.
pub(crate) const MAX_INPUTS: usize = 20;
pub(crate) const NESTING: &str = "Maximum entity nesting depth exceeded";
pub(crate) const CHAR_0: &str = "Invalid character: Char 0x0 out of allowed range\n";
#[cfg(test)]
thread_local! {
    /// Prefix comparisons of the linear scan over defaulted namespace declarations.
    pub(super) static DEFAULT_SCANS: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

/// libxml2 2.14 `xmlParserEntityCheck` limits (without `XML_PARSE_HUGE`).
pub(crate) const ALLOWED_EXPANSION: u64 = 1_000_000;
pub(crate) const MAX_AMPLIFICATION: u64 = 5;
pub(crate) const ENTITY_FIXED_COST: u64 = 20;
pub(crate) const AMPLIFICATION_MSG: &str =
    "Maximum entity amplification factor exceeded, see xmlCtxtSetMaxAmplification.";

#[derive(Clone, Copy, PartialEq, Eq)]
enum EntState {
    Expanding,
    Checked(u64),
}

impl Ctx {
    pub(crate) fn atom(&mut self, s: &str) -> Atom {
        if let Some(a) = self.atoms.get(s) {
            return a.clone();
        }
        let a = Atom::new(s);
        self.atoms.insert(s.into(), a.clone());
        a
    }

    /// libxml2 `xmlHandleUndeclaredEntity`: fatal unless an external subset or a PE
    /// reference could have declared it (and the document is not standalone).
    pub(crate) fn undeclared(&mut self, name: &str, at: Pos) -> PResult<()> {
        if self.standalone == Some(true) || (!self.dtd.has_external_subset && !self.dtd.has_perefs)
        {
            return Err(self.diags.fatal(format!("Entity '{name}' not defined"), at));
        }
        self.diags
            .warning_at(format!("Entity '{name}' not defined"), at);
        Ok(())
    }
}

#[derive(Default)]
struct Tree {
    slots: Vec<Slot>,
    top: Vec<u32>,
    root: u32,
    /// (node, is_tail, text) still growing; the node already holds a non-empty prefix.
    pending: Option<(u32, bool, String)>,
    texts: Vec<TextPair>,
    attrs: Vec<Attr>,
    decls: Vec<NsDecl>,
}

impl Tree {
    fn push(&mut self, kind: NodeKind, name: QName, text: Option<Box<str>>) -> u32 {
        let id = self.slots.len() as u32;
        let texts = match text {
            None => NIL,
            Some(t) => {
                self.texts.push(TextPair {
                    text: Some(SStr::from(t)),
                    tail: None,
                });
                (self.texts.len() - 1) as u32
            }
        };
        self.slots.push(Slot {
            generation: 0,
            node: Node {
                kind,
                top: false,
                name,
                prefix: None,
                parent: NIL,
                first: NIL,
                last: NIL,
                prev: NIL,
                next: NIL,
                vdoc: 0,
                texts,
                attrs: Span32::default(),
                ns_decls: Span32::default(),
            },
        });
        id
    }

    fn set_attrs(&mut self, id: u32, attrs: impl Iterator<Item = Attr>, decls: Vec<NsDecl>) {
        let start = self.attrs.len() as u32;
        self.attrs.extend(attrs);
        let n = &mut self.slots[id as usize].node;
        n.attrs = Span32 {
            start,
            len: self.attrs.len() as u32 - start,
        };
        n.ns_decls = Span32 {
            start: self.decls.len() as u32,
            len: decls.len() as u32,
        };
        self.decls.extend(decls);
    }

    fn append(&mut self, parent: u32, child: u32) {
        self.flush();
        if parent == NIL {
            // document-level nodes are siblings without a parent, as in lxml
            if let Some(&prev) = self.top.last() {
                self.slots[prev as usize].node.next = child;
                self.slots[child as usize].node.prev = prev;
            }
            self.slots[child as usize].node.top = true;
            self.top.push(child);
            return;
        }
        let last = self.slots[parent as usize].node.last;
        {
            let c = &mut self.slots[child as usize].node;
            c.parent = parent;
            c.prev = last;
        }
        if last == NIL {
            self.slots[parent as usize].node.first = child;
        } else {
            self.slots[last as usize].node.next = child;
        }
        self.slots[parent as usize].node.last = child;
    }

    fn slot_text(&mut self, node: u32, tail: bool) -> &mut Option<SStr> {
        let mut t = self.slots[node as usize].node.texts;
        if t == NIL {
            self.texts.push(TextPair::default());
            t = (self.texts.len() - 1) as u32;
            self.slots[node as usize].node.texts = t;
        }
        let p = &mut self.texts[t as usize];
        if tail { &mut p.tail } else { &mut p.text }
    }

    fn get_text(&self, node: u32, tail: bool) -> Option<&SStr> {
        let t = self.slots[node as usize].node.texts;
        if t == NIL {
            return None;
        }
        let p = &self.texts[t as usize];
        if tail {
            p.tail.as_ref()
        } else {
            p.text.as_ref()
        }
    }

    /// Append character data to `parent`'s text or last child's tail; returns the new length.
    /// Later chunks for the same slot grow a pending buffer, written back by [`Tree::flush`].
    fn append_text(&mut self, parent: u32, s: &str) -> usize {
        let last = self.slots[parent as usize].node.last;
        let target = if last == NIL {
            (parent, false)
        } else {
            (last, true)
        };
        if let Some((node, tail, buf)) = self.pending.as_mut()
            && (*node, *tail) == target
        {
            buf.push_str(s);
            return buf.len();
        }
        self.flush();
        let slot = self.slot_text(target.0, target.1);
        match slot {
            None => {
                *slot = Some(SStr::from(s));
                s.len()
            }
            Some(t) => {
                let mut buf = String::with_capacity(2 * (t.len() + s.len()));
                buf.push_str(t);
                buf.push_str(s);
                let len = buf.len();
                self.pending = Some((target.0, target.1, buf));
                len
            }
        }
    }

    fn flush(&mut self) {
        if let Some((node, tail, buf)) = self.pending.take() {
            *self.slot_text(node, tail) = Some(SStr::from(buf));
        }
    }

    fn has_children(&self, e: u32) -> bool {
        self.get_text(e, false).is_some() || self.slots[e as usize].node.first != NIL
    }

    fn last_is_text(&self, e: u32) -> bool {
        let n = &self.slots[e as usize].node;
        if n.last == NIL {
            self.get_text(e, false).is_some()
        } else {
            self.get_text(n.last, true).is_some()
        }
    }

    fn first_is_text(&self, e: u32) -> bool {
        self.get_text(e, false).is_some()
    }
}

struct Open<'t> {
    slot: u32,
    local: &'t str,
    prefix: Option<&'t str>,
    start: usize,
    ns_count: usize,
    /// libxml2's xml:space state: 1 preserve, 0 default, -1 inherit, -2 text seen.
    space: i8,
    decl: Option<ElemType>,
}

struct NsBind {
    prefix: Option<Atom>,
    uri: Atom,
}

const PREDEFINED: [(&str, &str); 5] = [
    ("lt", "<"),
    ("gt", ">"),
    ("amp", "&"),
    ("apos", "'"),
    ("quot", "\""),
];

fn predefined(name: &str) -> Option<&'static str> {
    PREDEFINED.iter().find(|(n, _)| *n == name).map(|(_, v)| *v)
}

/// Test byte classes of libxml2's `test_char_data`: ASCII text that needs no special handling.
fn plain_char_data(b: u8) -> bool {
    b == 0x09 || ((0x20..=0x7F).contains(&b) && b != b'<' && b != b'&' && b != b']')
}

pub(crate) struct Parser<'t, 'c> {
    text: &'t str,
    b: &'t [u8],
    cx: &'c mut Ctx,
    tree: Option<Tree>,
    open: Vec<Open<'t>>,
    ns: Vec<NsBind>,
    ns_index: FxHashMap<Option<Atom>, Vec<usize>>,
    ns_indexed: bool,
    /// Inside entity replacement text, every diagnostic is reported at this offset.
    at_override: Option<Pos>,
    /// Inside a parameter entity, diagnostics at its end are reported here instead.
    eof_override: Option<Pos>,
    /// Most recent standalone CR consumed by SKIP_BLANKS_PE in the main input.
    pe_cr_base: Option<(usize, u64)>,
    doctype: Option<Doctype>,
    root_done: bool,
    names: FxHashMap<&'t str, Atom>,
    /// First character libxml2 rejects in this text, if any.
    bad_char: Option<usize>,
    scratch: Vec<RawAttr<'t>>,
    resolved: Vec<(Option<Atom>, Option<Atom>, Atom)>,
    ns_seen: FxHashSet<Option<Atom>>,
}

struct RawAttr<'a> {
    prefix: Option<&'a str>,
    local: &'a str,
    value: String,
    raw: Option<String>,
}

impl<'t, 'c> Parser<'t, 'c> {
    fn new(text: &'t str, cx: &'c mut Ctx, tree: Option<Tree>) -> Self {
        Parser {
            text,
            b: text.as_bytes(),
            cx,
            tree,
            open: Vec::new(),
            ns: Vec::new(),
            ns_index: FxHashMap::default(),
            ns_indexed: false,
            at_override: None,
            eof_override: None,
            pe_cr_base: None,
            doctype: None,
            root_done: false,
            names: FxHashMap::default(),
            bad_char: first_invalid_char(text.as_bytes()),
            scratch: Vec::new(),
            resolved: Vec::new(),
            ns_seen: FxHashSet::default(),
        }
    }

    pub(super) fn at(&self, p: usize) -> u8 {
        self.b.get(p).copied().unwrap_or(0)
    }

    pub(super) fn starts(&self, p: usize, s: &str) -> bool {
        self.b.get(p..).is_some_and(|r| r.starts_with(s.as_bytes()))
    }

    pub(super) fn skip_blanks(&self, p: usize) -> usize {
        p + blanks_len(&self.b[p.min(self.b.len())..])
    }

    pub(super) fn pos(&self, at: usize) -> Pos {
        match self.eof_override {
            Some(eof) if at >= self.b.len() => eof,
            _ => self.at_override.unwrap_or_else(|| {
                if let Some((start, line)) = self.pe_cr_base
                    && at >= start
                {
                    let (relative_line, col) = line_col(&self.text[start..], at - start);
                    Pos::Lc(line + relative_line - 1, col)
                } else {
                    Pos::Off(at)
                }
            }),
        }
    }

    /// Unlike ordinary blank scanning, libxml2 advances the line for CR while leaving a PE.
    pub(super) fn note_pe_blanks(&mut self, mut p: usize) {
        if !self.in_main() {
            return;
        }
        while p < self.b.len() && is_blank(self.b[p]) {
            if self.b[p] == b'\r' && self.b.get(p + 1) != Some(&b'\n') {
                let line = match self.pos(p) {
                    Pos::Off(off) => line_col(self.text, off).0,
                    Pos::Lc(line, _) => line,
                };
                self.pe_cr_base = Some((p + 1, line + 1));
            }
            p += 1;
        }
    }

    pub(super) fn fatal(&mut self, msg: impl Into<String>, at: usize) -> Stop {
        let at = self.pos(at);
        self.cx.diags.fatal(msg, at)
    }

    pub(super) fn error(&mut self, msg: impl Into<String>, at: usize) {
        let at = self.pos(at);
        self.cx.diags.error(msg, at)
    }

    /// Where parsing continues after a parameter-entity reference ending at `end`, once
    /// libxml2's `SKIP_BLANKS_PE` has popped every input exhausted there.
    pub(super) fn continuation_pos(&self, end: usize) -> Pos {
        let after = self.skip_blanks(end);
        match (self.at_override, self.eof_override) {
            (None, _) => self.pos(after),
            (Some(_), Some(eof)) if after >= self.b.len() => eof,
            // more text follows in this parameter entity: reported as its parent input
            (Some(at), _) => at,
        }
    }

    fn line_of(&self, offset: usize) -> u64 {
        line_col(self.text, offset).0
    }

    fn bad_char_in(&self, start: usize, end: usize) -> Option<usize> {
        self.bad_char.filter(|&o| o >= start && o < end)
    }

    fn char_at(&self, p: usize) -> char {
        self.text[p..].chars().next().unwrap_or('\0')
    }

    fn invalid_char(&mut self, at: usize, what: &str) -> Stop {
        let c = self.char_at(at) as u32;
        if c == 0 && what != "attr" {
            return self.fatal(CHAR_0, at);
        }
        let msg = match what {
            "attr" => "invalid character in attribute value".to_owned(),
            "comment" => format!("xmlParseComment: invalid xmlChar value {c}"),
            "pi" | "cdata" | "literal" => format!("Char 0x{c:X} out of allowed range"),
            _ => format!("PCDATA invalid Char value {c}"),
        };
        self.fatal(msg, at)
    }

    /// libxml2 reads the character that ends a name, and reading a NUL that is not the end
    /// of the input is an error.
    pub(super) fn name_end(&mut self, end: usize) -> PResult<()> {
        if self.b.get(end) == Some(&0) {
            return Err(self.fatal(CHAR_0, end));
        }
        Ok(())
    }

    pub(super) fn name_at(&mut self, p: usize) -> PResult<usize> {
        let n = name_len(&self.text[p.min(self.text.len())..]);
        self.name_end(p + n)?;
        Ok(n)
    }

    fn check_name_len(&mut self, len: usize, at: usize, what: &str) -> PResult<()> {
        if len > MAX_NAME_LEN {
            return Err(self.fatal(format!("Name too long: {what}"), at + len));
        }
        Ok(())
    }

    // ---------------------------------------------------------------- document

    fn document(&mut self, decl_end: usize) -> PResult<()> {
        if self.b.is_empty() || (decl_end == 0 && self.b[0] == 0) {
            return Err(self.fatal("Document is empty", 0));
        }
        let mut p = self.skip_blanks(decl_end);
        p = self.misc(p)?;
        if self.starts(p, "<!DOCTYPE") {
            p = dtd::doctype(self, p)?;
            p = self.misc(p)?;
        }
        if self.at(p) != b'<' {
            return Err(self.fatal("Start tag expected, '<' not found", p));
        }
        self.content(p)
    }

    /// Comments, PIs and blanks before the root.
    fn misc(&mut self, mut p: usize) -> PResult<usize> {
        loop {
            p = self.skip_blanks(p);
            if self.starts(p, "<?") {
                p = self.pi(p, NIL)?;
            } else if self.starts(p, "<!--") {
                p = self.comment(p, NIL)?;
            } else {
                return Ok(p);
            }
        }
    }

    pub(super) fn pe_expanding(&self, key: &str) -> bool {
        self.cx.entities.get(key) == Some(&EntState::Expanding)
    }

    pub(super) fn set_pe_expanding(&mut self, key: &str, on: bool) {
        if on {
            self.cx.entities.insert(key.to_owned(), EntState::Expanding);
        } else {
            self.cx.entities.remove(key);
        }
    }

    /// Run `f` over replacement text whose diagnostics are reported at `at`.
    pub(super) fn sub_parser<R>(
        &mut self,
        text: &str,
        at: Pos,
        eof: Pos,
        f: impl FnOnce(&mut Parser<'_, '_>) -> PResult<R>,
    ) -> PResult<R> {
        let mut sub = Parser::new(text, self.cx, None);
        sub.at_override = Some(at);
        sub.eof_override = Some(eof);
        f(&mut sub)
    }

    pub(super) fn att_value_in_dtd(
        &mut self,
        p: usize,
        normalize: bool,
    ) -> PResult<(String, Option<String>, usize)> {
        self.att_value(p, normalize, false)
    }

    pub(crate) fn set_doctype(&mut self, d: Doctype) {
        self.doctype = Some(d);
    }

    pub(crate) fn text(&self) -> &'t str {
        self.text
    }

    pub(crate) fn cx(&mut self) -> &mut Ctx {
        self.cx
    }

    // ---------------------------------------------------------------- content

    fn content(&mut self, from: usize) -> PResult<()> {
        let mut reader = Reader::from_str(&self.text[from..]);
        let cfg = reader.config_mut();
        cfg.check_end_names = false;
        cfg.allow_unmatched_ends = true;
        cfg.allow_dangling_amp = true;
        cfg.check_comments = false;
        cfg.trim_markup_names_in_closing_tags = false;
        loop {
            let start = from + reader.buffer_position() as usize;
            let ev = reader.read_event();
            let end = from + reader.buffer_position() as usize;
            if let Some(e) = self.cx.converted
                && self.cx.grew_at.is_none()
                && end + INPUT_CHUNK > e
                && self.in_main()
            {
                // libxml2 scans ASCII text and comments to the end of what it has
                let comment = self.starts(start, "<!--");
                let closed = matches!(ev, Ok(Event::Comment(_)));
                let run = matches!(ev, Ok(Event::Text(_))) || closed || (ev.is_err() && comment);
                let zone = (e + 1).saturating_sub(INPUT_CHUNK);
                // a hyphen takes a comment off that path, as any non-ASCII byte does
                let body = if comment {
                    start + 4..end.saturating_sub(3).max(start + 4)
                } else {
                    start..start
                };
                let wide = (start..end)
                    .find(|&i| !self.b[i].is_ascii() || (body.contains(&i) && self.b[i] == b'-'))
                    .map(|i| i - start);
                if start >= zone {
                    self.cx.grew_at = Some(start);
                } else if !run {
                    let tag =
                        self.at(start) == b'<' && !matches!(self.at(start + 1), b'!' | b'?' | b'/');
                    self.cx.grew_at = Some(if tag {
                        self.growth_in_tag(start, end.min(e), zone)
                    } else {
                        zone
                    });
                } else if let Some(w) = wide {
                    self.cx.grew_at = Some(zone.max(start + w));
                } else if closed && end <= e {
                    // the closing `-->` is read the slow way
                    self.cx.grew_at = Some(zone.max(end - 3));
                }
                self.cx.grew_inside = self.cx.grew_at.is_some_and(|g| start < g && g < end);
            }
            if self.root_done {
                match ev {
                    Ok(Event::Text(_)) => {
                        let p = self.skip_blanks(start);
                        if p < end {
                            return self.extra_content(p);
                        }
                    }
                    Ok(Event::Comment(_)) => {
                        self.comment(start, NIL)?;
                    }
                    Ok(Event::PI(_) | Event::Decl(_)) => {
                        self.pi(start, NIL)?;
                    }
                    Ok(Event::Eof) => return Ok(()),
                    _ => {
                        let p = self.skip_blanks(start);
                        if p >= self.b.len() {
                            return Ok(());
                        }
                        if self.starts(p, "<?") {
                            self.pi(p, NIL)?;
                            return self.trailer(p);
                        }
                        if self.starts(p, "<!--") {
                            self.comment(p, NIL)?;
                            return self.trailer(p);
                        }
                        return self.extra_content(p);
                    }
                }
                continue;
            }
            if self.open.is_empty() && !matches!(ev, Ok(Event::Start(_) | Event::Empty(_))) {
                if ev.is_err()
                    && self.at(start) == b'<'
                    && !matches!(self.at(start + 1), b'!' | b'?' | b'/')
                {
                    return self.recover(start);
                }
                return Err(self.fatal("StartTag: invalid element name", start + 1));
            }
            match ev {
                Ok(Event::Start(_)) => self.start_tag(start)?,
                Ok(Event::Empty(_)) => self.start_tag(start)?,
                Ok(Event::End(_)) => self.end_tag(start)?,
                Ok(Event::Text(_)) => self.text_event(start, end)?,
                Ok(Event::GeneralRef(_)) => self.reference(start)?,
                Ok(Event::CData(_)) => {
                    self.cdata(start)?;
                }
                Ok(Event::Comment(_)) => {
                    let parent = self.current();
                    self.comment(start, parent)?;
                }
                Ok(Event::PI(_) | Event::Decl(_)) => {
                    let parent = self.current();
                    self.pi(start, parent)?;
                }
                Ok(Event::DocType(_)) => {
                    return Err(self.fatal("StartTag: invalid element name", start + 1));
                }
                Ok(Event::Eof) => return self.eof(),
                Err(_) => return self.recover(start),
            }
            if self.open.is_empty() && !self.root_done && self.tree.is_some() {
                self.root_done = true;
            }
        }
    }

    /// Where libxml2 converts more input in a start tag that crosses `zone`: inside an
    /// attribute value it waits until fewer than 10 bytes are left, or the value ends.
    fn growth_in_tag(&self, start: usize, end: usize, zone: usize) -> usize {
        let mut quote = 0;
        for &c in &self.b[start..zone.min(end)] {
            if quote == 0 && matches!(c, b'"' | b'\'') {
                quote = c;
            } else if c == quote {
                quote = 0;
            }
        }
        if quote == 0 || zone >= end {
            return zone;
        }
        let close = memchr::memchr(quote, &self.b[zone..end]).map_or(end, |i| zone + i);
        let last = (zone + INPUT_CHUNK).saturating_sub(10);
        (close + 1).min(last).max(zone)
    }

    /// Re-scan the epilog by hand after a construct quick-xml could not tokenize.
    fn trailer(&mut self, mut p: usize) -> PResult<()> {
        loop {
            p = self.skip_blanks(p);
            if p >= self.b.len() {
                return Ok(());
            }
            if self.starts(p, "<?") {
                p = self.pi(p, NIL)?;
            } else if self.starts(p, "<!--") {
                p = self.comment(p, NIL)?;
            } else {
                return self.extra_content(p);
            }
        }
    }

    /// `xmlParserCheckEOF`: trailing content is an error only if no error came before;
    /// either way libxml2 reads no further.
    fn extra_content(&mut self, p: usize) -> PResult<()> {
        self.cx.stopped_at = Some(p);
        if self.cx.diags.has_error() {
            return Ok(());
        }
        Err(self.fatal("Extra content at the end of the document", p))
    }

    /// quick-xml rejected the construct at `start`; let the hand scanners report it.
    fn recover(&mut self, start: usize) -> PResult<()> {
        if self.starts(start, "<!--") {
            self.comment(start, NIL)?;
        } else if self.starts(start, "<![CDATA[") {
            self.cdata(start)?;
        } else if self.starts(start, "<?") {
            self.pi(start, NIL)?;
        } else if self.starts(start, "</") {
            self.end_tag(start)?;
        } else if self.starts(start, "<!") {
            return Err(self.fatal("StartTag: invalid element name", start + 1));
        } else if self.at(start) == b'<' {
            self.start_tag(start)?;
        } else if self.at(start) == b'&' {
            self.reference(start)?;
        }
        Err(self.fatal("Premature end of data", self.b.len()))
    }

    fn eof(&mut self) -> PResult<()> {
        if let Some(o) = self.open.last() {
            self.cx.ended_in_content = true;
            let (local, line) = (o.local, self.line_of(o.start));
            let msg = format!("Premature end of data in tag {local} line {line}");
            return Err(self.fatal(msg, self.b.len()));
        }
        Ok(())
    }

    fn current(&self) -> u32 {
        self.open.last().map_or(NIL, |o| o.slot)
    }

    // ---------------------------------------------------------------- tags

    /// `[prefix:]local` at `p` like `xmlParseQNameHashed`; a malformed QName is a namespace
    /// error and becomes an unprefixed name. Returns (prefix, local, end), or `None`.
    fn qname(&mut self, p: usize) -> PResult<Option<(Option<&'t str>, &'t str, usize)>> {
        let text = self.text;
        let l = ncname_len(&text[p..]);
        let mut end = p + l;
        let mut prefix = None;
        let mut local = &text[p..end];
        let mut ok = l > 0;
        if ok && self.at(end) == b':' {
            let l2 = ncname_len(&text[end + 1..]);
            if l2 > 0 {
                prefix = Some(local);
                local = &text[end + 1..end + 1 + l2];
                end = end + 1 + l2;
            } else {
                ok = false;
            }
        }
        self.name_end(if ok || l == 0 { end } else { end + 1 })?;
        if !ok || self.at(end) == b':' {
            if l == 0 && self.at(p) != b':' {
                return Ok(None);
            }
            let mut q = end;
            q += nmtoken_len(&text[q..]);
            let whole = &text[p..q];
            self.check_name_len(whole.len(), p, "NCName")?;
            self.error(format!("Failed to parse QName '{whole}'"), q);
            return Ok(Some((None, whole, q)));
        }
        self.check_name_len(local.len().max(prefix.map_or(0, str::len)), p, "NCName")?;
        Ok(Some((prefix, local, end)))
    }

    /// Prefixed attributes the DTD gives a default: absent from the tag, they still have
    /// their prefix resolved and are checked against the attributes of the same namespace.
    fn resolve_defaulted(
        &mut self,
        elem: &str,
        local: &str,
        attrs: &[RawAttr<'t>],
        resolved: &[(Option<Atom>, Option<Atom>, Atom)],
        at: usize,
    ) {
        let defaults = self.cx.dtd.prefixed_defaults(elem);
        if defaults.is_empty() {
            return;
        }
        let explicit_raw: FxHashSet<(Option<&str>, &str)> =
            attrs.iter().map(|a| (a.prefix, a.local)).collect();
        let explicit_ns: FxHashSet<(Atom, &str)> = attrs
            .iter()
            .zip(resolved.iter())
            .filter_map(|(a, r)| a.prefix.and(r.0.clone()).map(|ns| (ns, a.local)))
            .collect();
        let absent: Vec<(String, String)> = defaults
            .iter()
            .filter(|(p, l)| !explicit_raw.contains(&(Some(p.as_str()), l.as_str())))
            .cloned()
            .collect();
        let mut seen: FxHashSet<(Atom, String)> = FxHashSet::default();
        for (pf, name) in absent {
            let ns = if pf == "xml" {
                Some(self.cx.atom(XML_NS))
            } else {
                let pa = self.cx.atom(&pf);
                self.lookup_ns_atom(Some(pa))
            };
            let Some(ns) = ns else {
                let msg = format!("Namespace prefix {pf} for {name} on {local} is not defined");
                self.error(msg, at);
                continue;
            };
            let explicit = explicit_ns.contains(&(ns.clone(), name.as_str()));
            if explicit || !seen.insert((ns.clone(), name.clone())) {
                let msg = format!("Namespaced Attribute {name} in '{}' redefined", ns.as_str());
                self.error(msg, at);
            }
        }
    }

    /// libxml2 keeps a table of IDs while it builds the tree: `xml:id` and attributes the
    /// DTD types as ID, unless the value still holds an entity reference. A second use of a
    /// value is an error, and so is an `xml:id` that is not an NCName between blanks.
    fn register_ids(&mut self, elem: &str, attrs: &[RawAttr<'t>], at: usize) {
        for a in attrs {
            let xml_id = a.prefix == Some("xml") && a.local == "id";
            if a.raw.is_some() || !(xml_id || self.cx.dtd.is_id_attr(elem, a.prefix, a.local)) {
                continue;
            }
            let v = a.value.as_str();
            if xml_id && !is_ncname_4th(v.trim_matches([' ', '\t', '\n', '\r'])) {
                self.error(format!("xml:id : attribute value {v} is not an NCName"), at);
            }
            // an empty value cannot be added, which libxml2 reports the same way
            if v.is_empty() || !self.cx.ids.insert(v.into()) {
                self.error(format!("ID {v} already defined"), at);
            }
        }
    }

    fn push_ns(&mut self, bind: NsBind) {
        let idx = self.ns.len();
        let prefix = bind.prefix.clone();
        self.ns.push(bind);
        if self.ns_indexed {
            self.ns_index.entry(prefix).or_default().push(idx);
        } else if self.ns.len() > 16 {
            self.ns_indexed = true;
            for (i, b) in self.ns.iter().enumerate() {
                self.ns_index.entry(b.prefix.clone()).or_default().push(i);
            }
        }
    }

    fn pop_ns(&mut self, mark: usize) {
        if self.ns_indexed {
            for b in self.ns.drain(mark..).rev() {
                if let Some(stack) = self.ns_index.get_mut(&b.prefix) {
                    stack.pop();
                }
            }
        } else {
            self.ns.truncate(mark);
        }
    }

    fn lookup_ns_atom(&self, pa: Option<Atom>) -> Option<Atom> {
        if self.ns_indexed {
            let &idx = self.ns_index.get(&pa)?.last()?;
            Some(self.ns[idx].uri.clone())
        } else {
            self.ns
                .iter()
                .rev()
                .find(|b| b.prefix == pa)
                .map(|b| b.uri.clone())
        }
    }

    fn lookup_ns(&mut self, prefix: Option<&'t str>) -> Option<Atom> {
        if prefix == Some("xml") {
            return None;
        }
        let pa = prefix.map(|s| self.name_atom(s));
        self.lookup_ns_atom(pa)
    }

    /// Atoms for names taken from this parser's text, cached per text.
    fn name_atom(&mut self, s: &'t str) -> Atom {
        if let Some(a) = self.names.get(s) {
            return a.clone();
        }
        let a = self.cx.atom(s);
        self.names.insert(s, a.clone());
        a
    }

    fn start_tag(&mut self, start: usize) -> PResult<()> {
        let Some((prefix, local, mut p)) = self.qname(start + 1)? else {
            return Err(self.fatal("StartTag: invalid element name", start + 1));
        };
        let parent_space = self.open.last().map_or(-1, |o| o.space);
        let mut space = if parent_space == -2 { -1 } else { parent_space };
        p = self.skip_blanks(p);
        let ns_mark = self.ns.len();
        if !self.ns_seen.is_empty() {
            self.ns_seen.clear();
        }
        let mut decls: Vec<NsDecl> = Vec::new();
        let mut attrs = std::mem::take(&mut self.scratch);
        attrs.clear();
        let inert = self.cx.dtd.is_inert();
        let elem_qname_raw = match prefix {
            _ if inert => String::new(),
            Some(pf) => format!("{pf}:{local}"),
            None => local.to_owned(),
        };
        loop {
            let c = self.at(p);
            if c == b'>'
                || (c == b'/' && self.at(p + 1) == b'>')
                || !(c >= 0x20 || matches!(c, 9 | 10 | 13))
            {
                break;
            }
            let Some((apfx, alocal, q)) = self.qname(p)? else {
                return Err(self.fatal("error parsing attribute name", p));
            };
            let mut q = self.skip_blanks(q);
            if self.at(q) != b'=' {
                return Err(self.fatal(
                    format!("Specification mandates value for attribute {alocal}"),
                    q,
                ));
            }
            q = self.skip_blanks(q + 1);
            let is_ns = (apfx.is_none() && alocal == "xmlns") || apfx == Some("xmlns");
            let normalize = !inert && self.cx.dtd.is_special_attr(&elem_qname_raw, apfx, alocal);
            let (value, raw, q) = self.att_value(q, normalize, is_ns)?;
            p = q;
            if apfx.is_none() && alocal == "xmlns" {
                self.ns_attr(None, &value, ns_mark, &mut decls, p)?;
            } else if apfx == Some("xmlns") {
                self.ns_attr(Some(alocal), &value, ns_mark, &mut decls, p)?;
            } else {
                if apfx == Some("xml") && alocal == "space" {
                    match value.as_str() {
                        "default" => space = 0,
                        "preserve" => space = 1,
                        other => {
                            let msg = format!(
                                "Invalid value \"{other}\" for xml:space : \"default\" or \"preserve\" expected"
                            );
                            let at = self.pos(p);
                            self.cx.diags.warning_at(msg, at);
                        }
                    }
                }
                attrs.push(RawAttr {
                    prefix: apfx,
                    local: alocal,
                    value,
                    raw,
                });
            }
            let c = self.at(p);
            if c == b'>' || (c == b'/' && self.at(p + 1) == b'>') {
                break;
            }
            let q = self.skip_blanks(p);
            if q == p {
                return Err(self.fatal("attributes construct error", p));
            }
            p = q;
        }
        let defaults = if inert {
            Vec::new()
        } else {
            self.cx.dtd.ns_defaults(&elem_qname_raw)
        };
        // Many defaulted declarations are checked against a set, as explicit ones are.
        let promote = self.ns_seen.is_empty() && defaults.len() > 8;
        let mut seen_defaults: FxHashSet<Option<Atom>> = FxHashSet::default();
        if promote {
            seen_defaults.extend(self.ns[ns_mark..].iter().map(|b| b.prefix.clone()));
        }
        for (pf, uri) in defaults {
            let pfa = pf.as_deref().map(|s| self.cx.atom(s));
            let present = if promote {
                seen_defaults.contains(&pfa)
            } else if !self.ns_seen.is_empty() {
                self.ns_seen.contains(&pfa)
            } else {
                self.ns[ns_mark..].iter().any(|b| {
                    #[cfg(test)]
                    DEFAULT_SCANS.with(|n| n.set(n.get() + 1));
                    b.prefix == pfa
                })
            };
            if !present && pf.as_deref() != Some("xml") {
                if promote {
                    seen_defaults.insert(pfa.clone());
                } else if !self.ns_seen.is_empty() {
                    self.ns_seen.insert(pfa.clone());
                }
                let ua = self.cx.atom(&uri);
                self.push_ns(NsBind {
                    prefix: pfa.clone(),
                    uri: ua.clone(),
                });
                decls.push(NsDecl {
                    prefix: pfa,
                    uri: ua,
                });
            }
        }
        // attribute prefixes, then duplicates, then the element prefix (libxml2 order)
        let mut resolved = std::mem::take(&mut self.resolved);
        resolved.clear();
        for a in &attrs {
            let ns = match a.prefix {
                None => None,
                Some("xml") => Some(self.cx.atom(XML_NS)),
                // a DTD default can bind a prefix to "": the attribute then has that empty
                // namespace for the duplicate check and keeps its prefixed name in the tree
                Some(pf) => match self.lookup_ns(Some(pf)) {
                    Some(u) => Some(u),
                    None => {
                        self.error(
                            format!(
                                "Namespace prefix {pf} for {} on {local} is not defined",
                                a.local
                            ),
                            p,
                        );
                        None
                    }
                },
            };
            let (prefix_atom, local_atom) = match (a.prefix, ns.clone().filter(|u| !u.is_empty())) {
                (Some(pf), Some(_)) => (Some(self.name_atom(pf)), self.name_atom(a.local)),
                (Some(pf), None) => (None, self.cx.atom(&format!("{pf}:{}", a.local))),
                (None, _) => (None, self.name_atom(a.local)),
            };
            resolved.push((ns, prefix_atom, local_atom));
        }
        if attrs.len() <= 8 {
            for i in 0..attrs.len() {
                if attrs[i].prefix.is_some() && resolved[i].0.is_none() {
                    continue;
                }
                let same = |j: &usize| {
                    !(attrs[*j].prefix.is_some() && resolved[*j].0.is_none())
                        && attrs[*j].local == attrs[i].local
                        && resolved[*j].0 == resolved[i].0
                };
                if !(0..i).any(|j| same(&j)) {
                    continue;
                }
                // the same name twice is fatal even behind another prefix for that namespace
                if (0..i).any(|j| same(&j) && attrs[i].prefix == attrs[j].prefix) {
                    let msg = match attrs[i].prefix {
                        Some(pf) => format!("Attribute {pf}:{} redefined", attrs[i].local),
                        None => format!("Attribute {} redefined", attrs[i].local),
                    };
                    return Err(self.fatal(msg, p));
                }
                let uri = resolved[i].0.as_ref().map_or("", |a| a.as_str());
                self.error(
                    format!(
                        "Namespaced Attribute {} in '{uri}' redefined",
                        attrs[i].local
                    ),
                    p,
                );
            }
        } else {
            let mut seen_raw: FxHashSet<(Option<&'t str>, &'t str)> =
                FxHashSet::with_capacity_and_hasher(attrs.len(), Default::default());
            let mut seen_ns: FxHashSet<(Option<Atom>, &'t str)> =
                FxHashSet::with_capacity_and_hasher(attrs.len(), Default::default());
            for i in 0..attrs.len() {
                if attrs[i].prefix.is_some() && resolved[i].0.is_none() {
                    continue;
                }
                let dup_ns = !seen_ns.insert((resolved[i].0.clone(), attrs[i].local));
                let dup_raw = !seen_raw.insert((attrs[i].prefix, attrs[i].local));
                if !dup_ns {
                    continue;
                }
                if dup_raw {
                    let msg = match attrs[i].prefix {
                        Some(pf) => format!("Attribute {pf}:{} redefined", attrs[i].local),
                        None => format!("Attribute {} redefined", attrs[i].local),
                    };
                    return Err(self.fatal(msg, p));
                }
                let uri = resolved[i].0.as_ref().map_or("", |a| a.as_str());
                self.error(
                    format!(
                        "Namespaced Attribute {} in '{uri}' redefined",
                        attrs[i].local
                    ),
                    p,
                );
            }
        }
        if !inert {
            self.resolve_defaulted(&elem_qname_raw, local, &attrs, &resolved, p);
        }
        let elem_ns = match prefix {
            Some(pf) => match self.lookup_ns(Some(pf)).filter(|u| !u.is_empty()) {
                Some(u) => Some(u),
                None if pf == "xml" => Some(self.cx.atom(XML_NS)),
                None => {
                    self.error(
                        format!("Namespace prefix {pf} on {local} is not defined"),
                        p,
                    );
                    None
                }
            },
            None => self.lookup_ns(None).filter(|u| !u.is_empty()),
        };
        if self.cx.depth_base + self.open.len() >= MAX_DEPTH {
            let msg =
                format!("Excessive depth in document: {MAX_DEPTH}, use XML_PARSE_HUGE option");
            return Err(self.fatal(msg, p));
        }
        if self.in_main() {
            self.register_ids(&elem_qname_raw, &attrs, p);
        }
        let empty = self.at(p) == b'/' && self.at(p + 1) == b'>';
        let (pfx_atom, local_atom) = match (prefix, elem_ns.clone()) {
            (Some(pf), Some(_)) => (Some(self.name_atom(pf)), self.name_atom(local)),
            (Some(pf), None) => (None, Atom::new(&format!("{pf}:{local}"))),
            (None, _) => (None, self.name_atom(local)),
        };
        let parent = self.open.last().map_or(NIL, |o| o.slot);
        let slot = if let Some(tree) = self.tree.as_mut() {
            let qn = QName::new(elem_ns.map(Ns::from_atom), local_atom);
            let id = tree.push(NodeKind::Element, qn, None);
            tree.slots[id as usize].node.prefix = pfx_atom;
            tree.set_attrs(
                id,
                attrs
                    .drain(..)
                    .zip(resolved.drain(..))
                    .map(|(a, (ns, pf, l))| Attr {
                        name: QName::new(ns.filter(|u| !u.is_empty()).map(Ns::from_atom), l),
                        prefix: pf,
                        value: SStr::from(a.value),
                        raw: a.raw.map(String::into_boxed_str),
                    }),
                decls,
            );
            tree.append(parent, id);
            if parent == NIL {
                tree.root = id;
            }
            id
        } else {
            NIL
        };
        self.scratch = attrs;
        self.resolved = resolved;
        let decl = if inert {
            None
        } else {
            self.cx.dtd.elements.get(&elem_qname_raw).copied()
        };
        if empty {
            self.pop_ns(ns_mark);
            if self.open.is_empty() && self.tree.is_some() {
                self.root_done = true;
            }
            return Ok(());
        }
        if self.at(p) != b'>' {
            let line = self.line_of(start);
            return Err(self.fatal(
                format!("Couldn't find end of Start Tag {local} line {line}"),
                p,
            ));
        }
        self.open.push(Open {
            slot,
            local,
            prefix,
            start,
            ns_count: ns_mark,
            space,
            decl,
        });
        Ok(())
    }

    fn ns_attr(
        &mut self,
        prefix: Option<&'t str>,
        uri: &str,
        mark: usize,
        decls: &mut Vec<NsDecl>,
        at: usize,
    ) -> PResult<()> {
        match prefix {
            None => {
                if !uri.is_empty() {
                    match is_uri_reference(uri) {
                        None => self.error(format!("xmlns: '{uri}' is not a valid URI"), at),
                        Some(false) => {
                            let msg = format!("xmlns: URI {uri} is not absolute");
                            let at = self.pos(at);
                            self.cx.diags.warning_at(msg, at);
                        }
                        Some(true) => {}
                    }
                    if uri == XML_NS {
                        self.error("xml namespace URI cannot be the default namespace", at);
                        return Ok(());
                    }
                    if uri == XMLNS_NS {
                        self.error("reuse of the xmlns namespace name is forbidden", at);
                        return Ok(());
                    }
                }
            }
            Some(pf) => {
                if pf == "xml" {
                    if uri != XML_NS {
                        self.error("xml namespace prefix mapped to wrong URI", at);
                    }
                    return Ok(());
                }
                if uri == XML_NS {
                    self.error("xml namespace URI mapped to wrong prefix", at);
                    return Ok(());
                }
                if pf == "xmlns" {
                    self.error("redefinition of the xmlns prefix is forbidden", at);
                    return Ok(());
                }
                if uri == XMLNS_NS {
                    self.error("reuse of the xmlns namespace name is forbidden", at);
                    return Ok(());
                }
                if uri.is_empty() {
                    self.error(
                        format!("xmlns:{pf}: Empty XML namespace is not allowed"),
                        at,
                    );
                    return Ok(());
                }
                if is_uri_reference(uri).is_none() {
                    self.error(format!("xmlns:{pf}: '{uri}' is not a valid URI"), at);
                }
            }
        }
        let pa = prefix.map(|s| self.name_atom(s));
        let dup_ns = if !self.ns_seen.is_empty() {
            !self.ns_seen.insert(pa.clone())
        } else if self.ns.len() - mark >= 8 {
            self.ns_seen
                .extend(self.ns[mark..].iter().map(|b| b.prefix.clone()));
            !self.ns_seen.insert(pa.clone())
        } else {
            self.ns[mark..].iter().any(|b| b.prefix == pa)
        };
        if dup_ns {
            let msg = match prefix {
                Some(pf) => format!("Attribute xmlns:{pf} redefined"),
                None => "Attribute xmlns redefined".to_owned(),
            };
            return Err(self.fatal(msg, at));
        }
        let ua = self.cx.atom(uri);
        self.push_ns(NsBind {
            prefix: pa.clone(),
            uri: ua.clone(),
        });
        decls.push(NsDecl {
            prefix: pa,
            uri: ua,
        });
        Ok(())
    }

    /// `xmlParseAttValueInternal`. Returns the lxml-visible value, the serialized form when
    /// entity references stay unexpanded, and the offset after the closing quote.
    pub(super) fn att_value(
        &mut self,
        p: usize,
        normalize: bool,
        expand: bool,
    ) -> PResult<(String, Option<String>, usize)> {
        let quote = self.at(p);
        if quote != b'"' && quote != b'\'' {
            return Err(self.fatal("AttValue: \" or ' expected", p));
        }
        let mut q = p + 1;
        if !normalize {
            let rest = &self.b[q..];
            let plain = rest
                .iter()
                .position(|&c| c == quote || c == b'&' || c == b'<' || c < 0x20);
            if let Some(n) = plain
                && rest[n] == quote
                && self.bad_char_in(q, q + n).is_none()
            {
                let value = self.text[q..q + n].to_owned();
                if value.len() >= MAX_TEXT_LEN {
                    let msg =
                        "Resource limit exceeded: Buffer size limit exceeded, try XML_PARSE_HUGE\n";
                    return Err(self.fatal(msg, q + n));
                }
                return Ok((value, None, q + n + 1));
            }
        }
        let mut value = String::new();
        let mut raw: Option<String> = None;
        let mut in_space = true;
        let mut chunk = q;
        loop {
            if q >= self.b.len() {
                return Err(self.fatal("AttValue: ' expected", q));
            }
            let c = self.b[q];
            if c >= 0x80 {
                if self.bad_char_in(q, q + 1) == Some(q) {
                    return Err(self.invalid_char(q, "attr"));
                }
                q += self.char_at(q).len_utf8();
                in_space = false;
                continue;
            }
            if c != b'&' {
                if c > 0x20 {
                    if c == quote {
                        break;
                    }
                    if c == b'<' {
                        return Err(self.fatal("Unescaped '<' not allowed in attributes values", q));
                    }
                    in_space = false;
                    q += 1;
                    continue;
                }
                if !matches!(c, 0x20 | 0x9 | 0xA | 0xD) {
                    return Err(self.invalid_char(q, "attr"));
                }
                push_attr_text(&mut value, &mut raw, &self.text[chunk..q]);
                if !(normalize && in_space) {
                    push_attr_text(&mut value, &mut raw, " ");
                }
                in_space = true;
                q += if c == 0xD && self.at(q + 1) == 0xA {
                    2
                } else {
                    1
                };
                chunk = q;
                continue;
            }
            push_attr_text(&mut value, &mut raw, &self.text[chunk..q]);
            if self.at(q + 1) == b'#' {
                let (v, end) = self.char_ref(q)?;
                q = end;
                if v == ' ' {
                    if !normalize || !in_space {
                        push_attr_text(&mut value, &mut raw, " ");
                    }
                    in_space = true;
                } else {
                    let mut buf = [0u8; 4];
                    push_attr_text(&mut value, &mut raw, v.encode_utf8(&mut buf));
                    in_space = false;
                }
                chunk = q;
                continue;
            }
            let (name, end) = self.entity_ref_name(q)?;
            q = end;
            chunk = q;
            if let Some(v) = predefined(name) {
                push_attr_text(&mut value, &mut raw, v);
                in_space = false;
                continue;
            }
            match self.cx.dtd.general.get(name).map(|e| e.kind.clone()) {
                None => self.cx.undeclared(name, self.pos(q))?,
                Some(EntityKind::Unparsed) => {
                    return Err(
                        self.fatal(format!("Entity reference to unparsed entity {name}"), q)
                    );
                }
                Some(EntityKind::External) => {
                    return Err(
                        self.fatal(format!("Attribute references external entity '{name}'"), q)
                    );
                }
                Some(EntityKind::Internal(content)) => {
                    let at = self.at_override.unwrap_or(Pos::Off(q));
                    let depth = self.cx.inputs + 2;
                    let rem = MAX_TEXT_LEN.saturating_sub(value.len());
                    let expanded =
                        self.expand_in_attr(name, &content, q, at, (depth, rem), expand)?;
                    if expand {
                        value.push_str(&expanded);
                    } else {
                        let r = raw.get_or_insert_with(|| super::write::escape_attr_owned(&value));
                        r.push('&');
                        r.push_str(name);
                        r.push(';');
                        value.push_str(&expanded);
                    }
                    in_space = false;
                }
            }
        }
        push_attr_text(&mut value, &mut raw, &self.text[chunk..q]);
        if normalize && in_space && value.ends_with(' ') {
            value.pop();
            if let Some(r) = raw.as_mut()
                && r.ends_with(' ')
            {
                r.pop();
            }
        }
        if value.len() >= MAX_TEXT_LEN {
            return Err(self.fatal(
                "Resource limit exceeded: Buffer size limit exceeded, try XML_PARSE_HUGE\n",
                q,
            ));
        }
        Ok((value, raw, q + 1))
    }

    /// Fully expanded text of an internal entity used in an attribute value, with libxml2's
    /// checks (`xmlCheckEntityInAttValue`): no `<`, no external or unparsed entities, no loops.
    fn expand_in_attr(
        &mut self,
        name: &str,
        content: &str,
        q: usize,
        at: Pos,
        nesting: (usize, usize),
        normalize_literal: bool,
    ) -> PResult<String> {
        let (depth, rem) = nesting;
        if depth > MAX_INPUTS {
            return Err(self.cx.diags.fatal(NESTING, at));
        }
        if self.cx.entities.get(name) == Some(&EntState::Expanding) {
            return Err(self.cx.diags.fatal("Detected an entity reference loop", at));
        }
        self.charge_entity(ENTITY_FIXED_COST + content.len() as u64, q)?;
        let prev = self
            .cx
            .entities
            .insert(name.to_owned(), EntState::Expanding);
        let before_children = self.cx.entity_work;
        let mut out = String::new();
        let b = content.as_bytes();
        let mut i = 0;
        let check_rem = |cx: &mut Ctx, cur: usize, add: usize| -> PResult<()> {
            if cur.saturating_add(add) >= rem {
                return Err(cx.diags.fatal(
                    "Resource limit exceeded: Buffer size limit exceeded, try XML_PARSE_HUGE\n",
                    at,
                ));
            }
            Ok(())
        };
        while i < b.len() {
            match b[i] {
                b'<' => {
                    let msg = format!("'<' in entity '{name}' is not allowed in attributes values");
                    return Err(self.cx.diags.fatal(msg, at));
                }
                b'&' if b.get(i + 1) == Some(&b'#') => {
                    let (c, end) = string_char_ref(content, i)
                        .ok_or_else(|| self.cx.diags.fatal("CharRef: invalid value", at))?;
                    check_rem(self.cx, out.len(), c.len_utf8())?;
                    out.push(c);
                    i = end;
                }
                b'&' => {
                    let n = name_len(&content[i + 1..]);
                    if n == 0 {
                        return Err(self.cx.diags.fatal("xmlParseStringEntityRef: no name", at));
                    }
                    if b.get(i + 1 + n) != Some(&b';') {
                        return Err(self.cx.diags.fatal("EntityRef: expecting ';'", at));
                    }
                    let inner = &content[i + 1..i + 1 + n];
                    i += n + 2;
                    if let Some(v) = predefined(inner) {
                        check_rem(self.cx, out.len(), v.len())?;
                        out.push_str(v);
                        continue;
                    }
                    match self.cx.dtd.general.get(inner).map(|e| e.kind.clone()) {
                        None => self.cx.undeclared(inner, at)?,
                        Some(EntityKind::Unparsed) => {
                            let msg = format!("Entity reference to unparsed entity {inner}");
                            return Err(self.cx.diags.fatal(msg, at));
                        }
                        Some(EntityKind::External) => {
                            let msg = format!("Attribute references external entity '{inner}'");
                            return Err(self.cx.diags.fatal(msg, at));
                        }
                        Some(EntityKind::Internal(c)) => {
                            let child_rem = rem.saturating_sub(out.len());
                            let s = self.expand_in_attr(
                                inner,
                                &c,
                                q,
                                at,
                                (depth + 1, child_rem),
                                normalize_literal,
                            )?;
                            check_rem(self.cx, out.len(), s.len())?;
                            out.push_str(&s);
                        }
                    }
                }
                _ => {
                    let ch = content[i..].chars().next().unwrap_or('\0');
                    check_rem(self.cx, out.len(), ch.len_utf8())?;
                    out.push(if normalize_literal && matches!(ch, '\t' | '\n' | '\r') {
                        ' '
                    } else {
                        ch
                    });
                    i += ch.len_utf8();
                }
            }
        }
        let expanded = match prev {
            Some(EntState::Checked(sz)) => sz,
            _ => (content.len() as u64)
                .saturating_add(self.cx.entity_work.saturating_sub(before_children)),
        };
        self.cx
            .entities
            .insert(name.to_owned(), EntState::Checked(expanded));
        Ok(out)
    }

    fn entity_ref_name(&mut self, p: usize) -> PResult<(&'t str, usize)> {
        let n = self.name_at(p + 1)?;
        if n == 0 {
            return Err(self.fatal("xmlParseEntityRef: no name", p + 1));
        }
        self.check_name_len(n, p + 1, "Name")?;
        if self.at(p + 1 + n) != b';' {
            return Err(self.fatal("EntityRef: expecting ';'", p + 1 + n));
        }
        Ok((&self.text[p + 1..p + 1 + n], p + n + 2))
    }

    /// `xmlParseCharRef` at `&#`.
    fn char_ref(&mut self, p: usize) -> PResult<(char, usize)> {
        let hex = self.at(p + 2) == b'x';
        let mut q = p + if hex { 3 } else { 2 };
        let mut val: u32 = 0;
        while self.at(q) != b';' {
            let c = self.at(q);
            let d = match c {
                b'0'..=b'9' => (c - b'0') as u32,
                b'a'..=b'f' if hex => (c - b'a') as u32 + 10,
                b'A'..=b'F' if hex => (c - b'A') as u32 + 10,
                _ => {
                    let msg = if hex {
                        "CharRef: invalid hexadecimal value"
                    } else {
                        "CharRef: invalid decimal value"
                    };
                    return Err(self.fatal(msg, q));
                }
            };
            val = (val * if hex { 16 } else { 10 } + d).min(0x110000);
            q += 1;
        }
        q += 1;
        if val >= 0x110000 {
            return Err(self.fatal("xmlParseCharRef: character reference out of bounds", q));
        }
        match char::from_u32(val).filter(|&c| is_char(c)) {
            Some(c) => Ok((c, q)),
            None => Err(self.fatal(format!("xmlParseCharRef: invalid xmlChar value {val}"), q)),
        }
    }

    fn end_tag(&mut self, start: usize) -> PResult<()> {
        let Some(open) = self.open.last() else {
            return Err(self.fatal("StartTag: invalid element name", start + 1));
        };
        let (local, prefix, open_start) = (open.local, open.prefix, open.start);
        let mut p = start + 2;
        let mut matched = false;
        let full_len = prefix.map_or(0, |s| s.len() + 1) + local.len();
        let lit_ok = match prefix {
            Some(pf) => {
                self.starts(p, pf)
                    && self.at(p + pf.len()) == b':'
                    && self.starts(p + pf.len() + 1, local)
            }
            None => self.starts(p, local),
        };
        let after = self.at(p + full_len);
        let mut found: Option<String> = None;
        if lit_ok {
            self.name_end(p + full_len)?;
        }
        if lit_ok && (after == b'>' || is_blank(after)) {
            matched = true;
            let name = &self.text[p..p + full_len];
            if !name.is_ascii() && self.in_main() {
                // libxml2 advances its column by bytes when an end tag matches
                let extra = name.len() - name.chars().count();
                self.cx.drift.push((p + full_len, extra as i64));
            }
            p += full_len;
        } else if prefix.is_some() {
            if let Some((pf2, l2, q)) = self.qname(p)? {
                matched = pf2 == prefix && l2 == local;
                found = Some(l2.to_owned());
                p = q;
            }
        } else {
            let n = self.name_at(p)?;
            if n > 0 {
                found = Some(self.text[p..p + n].to_owned());
                p += n;
            }
        }
        p = self.skip_blanks(p);
        if self.at(p) != b'>' {
            return Err(self.fatal("expected '>'", p));
        }
        p += 1;
        if !matched {
            let line = self.line_of(open_start);
            let found = found.unwrap_or_else(|| "unparsable".into());
            return Err(self.fatal(
                format!("Opening and ending tag mismatch: {local} line {line} and {found}"),
                p,
            ));
        }
        let open = self.open.pop().expect("open element");
        self.pop_ns(open.ns_count);
        Ok(())
    }

    // ---------------------------------------------------------------- character data

    fn text_event(&mut self, start: usize, end: usize) -> PResult<()> {
        if self.at(start) == b'&' {
            return self.reference(start);
        }
        if let Some(bad) = self.bad_char_in(start, end) {
            return Err(self.invalid_char(bad, "text"));
        }
        if self.tree.is_none() || self.open.is_empty() {
            if let Some(i) = memchr::memmem::find(&self.b[start..end], b"]]>") {
                return Err(self.fatal("Sequence ']]>' not allowed in content", start + i));
            }
            return Ok(());
        }
        self.char_data(start, end)
    }

    /// `xmlParseCharDataInternal` / `xmlParseCharDataComplex`: the chunking decides which
    /// whitespace runs libxml2 drops under `XML_PARSE_NOBLANKS`.
    fn char_data(&mut self, start: usize, end: usize) -> PResult<()> {
        let at = |i: usize| -> u8 { self.b.get(i).copied().unwrap_or(0) };
        let mut cur = start;
        let mut i = start;
        'fast: loop {
            loop {
                while at(i) == b' ' {
                    i += 1;
                }
                if at(i) == b'\n' {
                    while at(i) == b'\n' {
                        i += 1;
                    }
                    continue;
                }
                break;
            }
            if i >= end && at(i) == b'<' {
                if i > cur {
                    self.characters(cur, i, true)?;
                }
                return Ok(());
            }
            loop {
                while i < end && plain_char_data(at(i)) {
                    i += 1;
                }
                if i < end && at(i) == b'\n' {
                    while i < end && at(i) == b'\n' {
                        i += 1;
                    }
                    continue;
                }
                if i < end && at(i) == b']' {
                    if at(i + 1) == b']' && at(i + 2) == b'>' {
                        return Err(self.fatal("Sequence ']]>' not allowed in content", i));
                    }
                    i += 1;
                    continue;
                }
                break;
            }
            if i > cur {
                self.characters(cur, i, false)?;
            }
            cur = i;
            if i < end && at(i) == b'\r' && at(i + 1) == b'\n' {
                cur = i + 1;
                i += 2;
                let c = at(i);
                if (0x20..=0x7F).contains(&c) || c == 0x09 || c == 0x0A {
                    continue 'fast;
                }
                break 'fast;
            }
            if i >= end {
                return Ok(());
            }
            break;
        }
        self.char_data_complex(cur, end)
    }

    fn char_data_complex(&mut self, mut p: usize, end: usize) -> PResult<()> {
        // Once one chunk holds a non-blank the rest of the run is kept (the element's last
        // child is then text), so only a long leading run of blanks needs real chunking.
        let lead = blanks_len(&self.b[p..end]);
        if lead < 300 && lead < end - p {
            if let Some(i) = memchr::memmem::find(&self.b[p..end], b"]]>") {
                return Err(self.fatal("Sequence ']]>' not allowed in content", p + i));
            }
            let text = normalize_eol(&self.text[p..end]);
            return self.deliver(&text, end, false);
        }
        let mut buf = String::new();
        while p < end {
            let c = self.char_at(p);
            if c == ']' && self.at(p + 1) == b']' && self.at(p + 2) == b'>' {
                return Err(self.fatal("Sequence ']]>' not allowed in content", p));
            }
            if c == '\r' {
                buf.push('\n');
                p += if self.at(p + 1) == b'\n' { 2 } else { 1 };
            } else {
                buf.push(c);
                p += c.len_utf8();
            }
            if buf.len() >= 300 {
                self.deliver(&buf, p, false)?;
                buf.clear();
            }
        }
        if !buf.is_empty() {
            self.deliver(&buf, p, false)?;
        }
        Ok(())
    }

    fn characters(&mut self, from: usize, to: usize, is_blank: bool) -> PResult<()> {
        let s = &self.text[from..to];
        self.deliver(s, to, is_blank)
    }

    /// `xmlCharacters`: drop the chunk if `areBlanks` says so, else append it.
    fn deliver(&mut self, s: &str, next: usize, is_blank_chunk: bool) -> PResult<()> {
        if self.are_blanks(s, next, is_blank_chunk) {
            return Ok(());
        }
        self.append_text(s, next)?;
        if let Some(o) = self.open.last_mut()
            && o.space == -1
        {
            o.space = -2;
        }
        Ok(())
    }

    fn are_blanks(&self, s: &str, next: usize, is_blank_chunk: bool) -> bool {
        let Some(o) = self.open.last() else {
            return false;
        };
        if o.space == 1 || o.space == -2 {
            return false;
        }
        if !is_blank_chunk && !s.bytes().all(is_blank) {
            return false;
        }
        match o.decl {
            Some(ElemType::Element) => return true,
            Some(ElemType::Any | ElemType::Mixed) => return false,
            _ => {}
        }
        let raw = self.at(next);
        if raw != b'<' && raw != 0x0D {
            return false;
        }
        let tree = self.tree.as_ref().expect("tree");
        if !tree.has_children(o.slot) && raw == b'<' && self.at(next + 1) == b'/' {
            return false;
        }
        if tree.last_is_text(o.slot) {
            return false;
        }
        if tree.first_is_text(o.slot) {
            return false;
        }
        true
    }

    /// Append text without the blank check (character references, CDATA, predefined entities).
    fn append_text(&mut self, s: &str, at: usize) -> PResult<()> {
        let Some(o) = self.open.last() else {
            return Ok(());
        };
        let slot = o.slot;
        if let Some(tree) = self.tree.as_mut() {
            let n = tree.append_text(slot, s);
            if n > MAX_TEXT_LEN {
                return Err(self.fatal(
                    "Resource limit exceeded: Text node too long, try XML_PARSE_HUGE",
                    at,
                ));
            }
        }
        Ok(())
    }

    fn cdata(&mut self, start: usize) -> PResult<usize> {
        let body = start + 9;
        let found = memchr::memmem::find(&self.b[body..], b"]]>").map(|l| body + l);
        let bad = self.bad_char_in(body, found.unwrap_or(self.b.len()));
        let stop = bad.or(if found.is_none() {
            Some(self.b.len())
        } else {
            None
        });
        if let Some(stop) = stop {
            if bad.is_some() && self.char_at(stop) == '\0' {
                return Err(self.invalid_char(stop, "cdata"));
            }
            let chars: Vec<char> = normalize_eol(&self.text[body..stop]).chars().collect();
            if chars.len() < 2 {
                return Err(self.fatal("Unregistered error message", stop));
            }
            let kept: String = chars[..chars.len() - 2].iter().collect();
            let msg = format!("CData section not finished\n{}", truncate_bytes(&kept, 50));
            return Err(self.fatal(msg, stop));
        }
        let end = found.expect("terminated");
        if self.tree.is_some() && !self.open.is_empty() {
            let content = normalize_eol(&self.text[body..end]);
            self.append_text(&content, end + 3)?;
        }
        Ok(end + 3)
    }

    // ---------------------------------------------------------------- references

    fn reference(&mut self, p: usize) -> PResult<()> {
        if self.at(p + 1) == b'#' {
            let (c, q) = self.char_ref(p)?;
            let mut buf = [0u8; 4];
            return self.append_text(c.encode_utf8(&mut buf), q);
        }
        let (name, q) = self.entity_ref_name(p)?;
        if let Some(v) = predefined(name) {
            return self.append_text(v, q);
        }
        match self.cx.dtd.general.get(name).map(|e| e.kind.clone()) {
            None => {
                self.cx.undeclared(name, self.pos(q))?;
            }
            Some(EntityKind::Unparsed) => {
                return Err(self.fatal(format!("Entity reference to unparsed entity {name}"), q));
            }
            Some(EntityKind::External) => {}
            Some(EntityKind::Internal(content)) => match self.cx.entities.get(name).copied() {
                None => self.check_entity(name, &content, q)?,
                Some(EntState::Expanding) => {
                    let at = self.at_override.unwrap_or(Pos::Off(q));
                    return Err(self.cx.diags.fatal("Detected an entity reference loop", at));
                }
                Some(EntState::Checked(expanded)) => {
                    self.charge_entity(ENTITY_FIXED_COST + expanded, q)?;
                }
            },
        }
        self.entity_node(name);
        Ok(())
    }

    fn entity_node(&mut self, name: &str) {
        let parent = self.current();
        if let Some(tree) = self.tree.as_mut() {
            let qn = QName::new(None, Atom::new(name));
            let id = tree.push(NodeKind::Entity, qn, Some(format!("&{name};").into()));
            tree.append(parent, id);
        }
    }

    /// Where libxml2 reports diagnostics raised inside an entity referenced up to `q`: the
    /// position of the input holding the reference.
    pub(super) fn nested_pos(&self, q: usize) -> Pos {
        match self.at_override {
            None => self.pos(q),
            Some(_) => {
                let (l, c) = line_col(self.text, q);
                Pos::Lc(l, c)
            }
        }
    }

    pub(super) fn input_pos(&self, at: usize) -> Pos {
        self.at_override.unwrap_or_else(|| self.pos(at))
    }

    pub(super) fn in_pe(&self) -> bool {
        self.eof_override.is_some()
    }

    pub(super) fn in_main(&self) -> bool {
        self.at_override.is_none()
    }

    /// Charge `bytes` of entity work against libxml2's amplification budget.
    pub(super) fn charge_entity(&mut self, bytes: u64, end: usize) -> PResult<()> {
        if self.in_main() {
            self.cx.main_consumed = self.cx.main_consumed.max(end as u64);
        }
        self.cx.entity_work = self.cx.entity_work.saturating_add(bytes);
        if self.cx.entity_work > ALLOWED_EXPANSION
            && self.cx.entity_work > self.cx.main_consumed.saturating_mul(MAX_AMPLIFICATION)
        {
            let at = Pos::Off(self.cx.main_consumed as usize);
            return Err(self.cx.diags.fatal(AMPLIFICATION_MSG, at));
        }
        Ok(())
    }

    /// First reference to an internal entity: its replacement text must be well-formed content,
    /// and it cannot see the namespaces in scope.
    fn check_entity(&mut self, name: &str, content: &str, q: usize) -> PResult<()> {
        if self.cx.inputs + 1 >= MAX_INPUTS {
            let at = self.at_override.unwrap_or(Pos::Off(q));
            return Err(self.cx.diags.fatal(NESTING, at));
        }
        let at = self.nested_pos(q);
        // libxml2 parses entity content under a fake root node, which counts toward depth
        let depth = self.cx.depth_base + self.open.len();
        if depth >= MAX_DEPTH {
            let msg =
                format!("Excessive depth in document: {MAX_DEPTH}, use XML_PARSE_HUGE option");
            return Err(self.cx.diags.fatal(msg, at));
        }
        self.charge_entity(ENTITY_FIXED_COST + content.len() as u64, q)?;
        let before_children = self.cx.entity_work;
        self.cx
            .entities
            .insert(name.to_owned(), EntState::Expanding);
        let owned = content.to_owned();
        self.cx.inputs += 1;
        let saved = std::mem::replace(&mut self.cx.depth_base, depth + 1);
        let mut sub = Parser::new(&owned, self.cx, None);
        sub.at_override = Some(at);
        let r = sub.fragment();
        drop(sub);
        self.cx.depth_base = saved;
        self.cx.inputs -= 1;
        r?;
        let expanded = (content.len() as u64)
            .saturating_add(self.cx.entity_work.saturating_sub(before_children));
        self.cx
            .entities
            .insert(name.to_owned(), EntState::Checked(expanded));
        Ok(())
    }

    /// Entity replacement text parsed as element content (no tree is built).
    fn fragment(&mut self) -> PResult<()> {
        if self.b.is_empty() {
            return Ok(());
        }
        // quick-xml drops a leading BOM; in entity text U+FEFF is just character data
        let mut base = 0;
        while self.text[base..].starts_with('\u{FEFF}') {
            base += 3;
        }
        let mut reader = Reader::from_str(&self.text[base..]);
        let cfg = reader.config_mut();
        cfg.check_end_names = false;
        cfg.allow_unmatched_ends = true;
        cfg.allow_dangling_amp = true;
        cfg.check_comments = false;
        cfg.trim_markup_names_in_closing_tags = false;
        loop {
            let start = base + reader.buffer_position() as usize;
            let ev = reader.read_event();
            let end = base + reader.buffer_position() as usize;
            match ev {
                Ok(Event::Start(_)) => self.start_tag(start)?,
                Ok(Event::Empty(_)) => self.start_tag(start)?,
                Ok(Event::End(_)) => {
                    if self.open.is_empty() {
                        return Err(self.fatal("chunk is not well balanced", start));
                    }
                    self.end_tag(start)?
                }
                Ok(Event::Text(_)) => {
                    if self.at(start) == b'&' {
                        self.reference(start)?;
                    } else if let Some(i) = memchr::memmem::find(&self.b[start..end], b"]]>") {
                        return Err(self.fatal("Sequence ']]>' not allowed in content", start + i));
                    }
                }
                Ok(Event::GeneralRef(_)) => self.reference(start)?,
                Ok(Event::CData(_)) => {
                    self.cdata(start)?;
                }
                Ok(Event::Comment(_)) => {
                    self.comment(start, NIL)?;
                }
                Ok(Event::PI(_) | Event::Decl(_)) => {
                    self.pi(start, NIL)?;
                }
                Ok(Event::DocType(_)) => {
                    return Err(self.fatal("StartTag: invalid element name", start + 1));
                }
                Ok(Event::Eof) => return self.eof(),
                Err(_) => return self.recover(start),
            }
        }
    }

    // ---------------------------------------------------------------- comments and PIs

    /// Where libxml2's ASCII fast path for comments gives way to `xmlParseCommentComplex`:
    /// the first non-ASCII byte or lone CR.
    fn comment_complex_from(&self, from: usize, to: usize) -> Option<usize> {
        (from..to).find(|&i| {
            let c = self.b[i];
            c >= 0x80 || (c == b'\r' && self.at(i + 1) != b'\n')
        })
    }

    /// `xmlParseComment` at `<!--`; returns the offset after `-->`.
    pub(super) fn comment(&mut self, start: usize, parent: u32) -> PResult<usize> {
        let body = start + 4;
        let mut i = body;
        let end = loop {
            match memchr::memchr(b'-', &self.b[i..]) {
                None => {
                    let at = self.b.len();
                    if let Some(bad) = self.bad_char_in(body, at) {
                        return Err(self.invalid_char(bad, "comment"));
                    }
                    let complex = self.comment_complex_from(body, at);
                    let lookahead =
                        complex.map_or(0, |c| normalize_eol(&self.text[c..]).chars().count());
                    if lookahead < 3 {
                        return Err(self.fatal("Comment not terminated", at));
                    }
                    let chars: Vec<char> = normalize_eol(&self.text[body..]).chars().collect();
                    let kept: String = chars[..chars.len() - 2].iter().collect();
                    let msg = format!("Comment not terminated \n<!--{}", truncate_bytes(&kept, 50));
                    return Err(self.fatal(msg, at));
                }
                Some(k) => {
                    let d = i + k;
                    if self.at(d + 1) == b'-' {
                        if let Some(bad) = self.bad_char_in(body, d) {
                            return Err(self.invalid_char(bad, "comment"));
                        }
                        if self.at(d + 2) == b'>' {
                            break d;
                        }
                        if self.comment_complex_from(body, d).is_some() {
                            return Err(
                                self.fatal("Comment must not contain '--' (double-hyphen)", d + 2)
                            );
                        }
                        let before = normalize_eol(&self.text[body..d]);
                        let msg = if d == body {
                            "Double hyphen within comment".to_owned()
                        } else {
                            format!(
                                "Double hyphen within comment: <!--{}",
                                truncate_bytes(&before, 50)
                            )
                        };
                        return Err(self.fatal(msg, d));
                    }
                    i = d + 1;
                }
            }
        };
        if end - body > MAX_TEXT_LEN {
            return Err(self.fatal("Comment too big found", end));
        }
        let text = self.text;
        if parent != DISCARD
            && let Some(tree) = self.tree.as_mut()
        {
            let content = normalize_eol(&text[body..end]);
            let id = tree.push(
                NodeKind::Comment,
                QName::new(None, Atom::COMMENT),
                Some(content.into()),
            );
            tree.append(parent, id);
        }
        Ok(end + 3)
    }

    /// `xmlParsePI` at `<?`; returns the offset after `?>`.
    pub(super) fn pi(&mut self, start: usize, parent: u32) -> PResult<usize> {
        let p = start + 2;
        let n = self.name_at(p)?;
        if n == 0 {
            return Err(self.fatal("xmlParsePI : no target name", p));
        }
        self.check_name_len(n, p, "Name")?;
        let target = &self.text[p..p + n];
        let mut q = p + n;
        if target.len() >= 3 && target.as_bytes()[..3].eq_ignore_ascii_case(b"xml") {
            if target == "xml" {
                return Err(self.fatal(
                    "XML declaration allowed only at the start of the document",
                    q,
                ));
            } else if target.len() == 3 {
                return Err(self.fatal("Invalid PI name", q));
            } else if target != "xml-stylesheet" && target != "xml-model" {
                let at = self.pos(q);
                self.cx
                    .diags
                    .warning_at("xmlParsePITarget: invalid name prefix 'xml'", at);
            }
        }
        if target.contains(':') {
            self.error(format!("colons are forbidden from PI names '{target}'"), q);
        }
        let data: Option<String>;
        if self.starts(q, "?>") {
            data = None;
            q += 2;
        } else {
            let s = self.skip_blanks(q);
            if s == q {
                return Err(self.fatal(format!("ParsePI: PI {target} space expected"), q));
            }
            let end = memchr::memmem::find(&self.b[s..], b"?>");
            let scanned = end.map_or(self.b.len(), |len| s + len);
            if let Some(bad) = self.bad_char_in(s, scanned) {
                if self.b[bad] == 0 {
                    return Err(self.fatal(CHAR_0, bad));
                }
                return Err(self.fatal(format!("ParsePI: PI {target} never end ..."), bad));
            }
            let Some(len) = end else {
                return Err(self.fatal(format!("ParsePI: PI {target} never end ..."), self.b.len()));
            };
            if len > MAX_TEXT_LEN {
                return Err(self.fatal(format!("PI {target} too big found"), s + len));
            }
            data = Some(normalize_eol(&self.text[s..s + len]));
            q = s + len + 2;
        }
        if let Some(tree) = self.tree.as_mut().filter(|_| parent != DISCARD) {
            let qn = QName::new(None, Atom::new(target));
            let id = tree.push(NodeKind::Pi, qn, data.map(Into::into));
            tree.append(parent, id);
        }
        Ok(q)
    }
}

fn push_attr_text(value: &mut String, raw: &mut Option<String>, s: &str) {
    if s.is_empty() {
        return;
    }
    value.push_str(s);
    if let Some(r) = raw.as_mut() {
        super::write::escape_attr_into(r, s);
    }
}

pub(crate) fn normalize_eol(s: &str) -> String {
    if !s.contains('\r') {
        return s.to_owned();
    }
    s.replace("\r\n", "\n").replace('\r', "\n")
}

fn truncate_bytes(s: &str, n: usize) -> &str {
    if s.len() <= n {
        return s;
    }
    let mut end = n;
    while !s.is_char_boundary(end) {
        end -= 1;
    }
    &s[..end]
}

/// `xmlParseStringCharRef` over an entity value.
pub(crate) fn string_char_ref(s: &str, i: usize) -> Option<(char, usize)> {
    let b = s.as_bytes();
    let hex = b.get(i + 2) == Some(&b'x');
    let mut q = i + if hex { 3 } else { 2 };
    let mut val: u32 = 0;
    loop {
        let c = *b.get(q)?;
        if c == b';' {
            break;
        }
        let d = (c as char).to_digit(if hex { 16 } else { 10 })?;
        val = (val * if hex { 16 } else { 10 } + d).min(0x110000);
        q += 1;
    }
    char::from_u32(val)
        .filter(|&c| is_char(c))
        .map(|c| (c, q + 1))
}

impl From<Stop> for Error {
    fn from(_: Stop) -> Self {
        Error::XmlSyntax {
            msg: "Document is not well formed".into(),
            line: 0,
            col: 0,
            code: 1,
            log: Vec::new(),
            input: None,
        }
    }
}
