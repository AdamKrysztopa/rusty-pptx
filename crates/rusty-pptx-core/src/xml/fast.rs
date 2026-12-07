//! Single-pass parser for the XML that OOXML producers write: UTF-8, no DOCTYPE, only the
//! predefined entities and character references, ASCII names, no CDATA, no `xml:id`.
//! It builds the tree [`parse::parse`](super::parse::parse) would build, with strings as spans
//! of one pool, or gives up (`None`) at the first construct it does not handle or any input
//! libxml2 would report, so every diagnostic and every unusual input goes to the exact parser.

use memchr::{memchr, memmem};
use rustc_hash::{FxHashMap, FxHashSet};

use std::borrow::Cow;
use std::sync::Arc;
use std::sync::atomic::{AtomicU8, Ordering};

use super::atoms;
use super::conform::{MAX_TEXT_LEN, first_invalid_char, is_char, is_uri_reference};
use super::ns::XMLNS_NS;
use super::sstr::Pool;
use super::store::{Span32, TextPair};
use super::{Atom, Attr, Document, NIL, Node, NodeKind, Ns, NsDecl, QName, SStr, Slot, Store};

const BOM: &[u8] = b"\xEF\xBB\xBF";
/// Deeper trees go to the exact parser, which reports libxml2's limit of 256.
const MAX_OPEN: usize = 255;
const MAX_NAME: usize = 1000;

pub(crate) fn parse(bytes: &[u8]) -> Option<Document> {
    if bytes.len() >= MAX_TEXT_LEN || bytes.len() >= u32::MAX as usize {
        return None;
    }
    let text = std::str::from_utf8(bytes).ok()?;
    if first_invalid_char(bytes).is_some() {
        return None;
    }
    let mut p = Fast::new(text);
    p.document()?;
    Some(p.finish())
}

/// 1: may start an NCName; 2: may continue one.
static NAME: [u8; 256] = {
    let mut t = [0u8; 256];
    let mut c = 0;
    while c < 256 {
        let b = c as u8;
        t[c] = if b.is_ascii_alphabetic() || b == b'_' {
            3
        } else if b.is_ascii_digit() || b == b'-' || b == b'.' {
            2
        } else {
            0
        };
        c += 1;
    }
    t
};

/// Bytes an attribute value cannot keep as they are.
static ATTR_SPECIAL: [bool; 256] = {
    let mut t = [false; 256];
    t[b'&' as usize] = true;
    t[b'<' as usize] = true;
    t[b'\t' as usize] = true;
    t[b'\n' as usize] = true;
    t[b'\r' as usize] = true;
    t
};

/// `is_uri_reference` of each static name, once per process: 0 not yet, 1 `None`,
/// 2 `Some(false)`, 3 `Some(true)`.
static URI_CHECKED: [AtomicU8; atoms::N] = [const { AtomicU8::new(0) }; atoms::N];

/// Names up to this many bytes are cached by their bytes, which a key holds exactly.
const KEY_MAX: usize = 15;
const CACHE_BITS: u32 = 10;

/// The bytes of a name of at most [`KEY_MAX`] bytes and its length, as two words.
#[inline]
fn name_key(b: &[u8], i: usize, len: usize) -> (u64, u64) {
    debug_assert!(len <= KEY_MAX);
    let mask = |n: usize| {
        if n >= 8 {
            u64::MAX
        } else {
            (1u64 << (8 * n)) - 1
        }
    };
    let word = |at: usize, n: usize| -> u64 {
        if let Some(w) = b.get(at..at + 8) {
            u64::from_le_bytes(w.try_into().expect("8 bytes")) & mask(n)
        } else {
            let mut w = [0u8; 8];
            w[..n].copy_from_slice(&b[at..at + n]);
            u64::from_le_bytes(w)
        }
    };
    let w0 = word(i, len.min(8));
    let w1 = if len > 8 { word(i + 8, len - 8) } else { 0 };
    (w0, w1 | (len as u64) << 56)
}

#[derive(Clone, Copy, Default)]
struct CacheEntry {
    key: (u64, u64),
    atom: Option<u32>,
}

/// Only generated static vocabulary IDs may persist in the per-thread cache.
type AtomCache = Box<[CacheEntry; 1 << CACHE_BITS]>;

thread_local! {
    static ATOM_CACHE: std::cell::Cell<Option<AtomCache>> = const { std::cell::Cell::new(None) };
}

/// `b[x..x + len] == b[y..y + len]`, word by word: names are short, a `memcmp` call is not.
#[inline]
fn same_bytes(b: &[u8], x: usize, y: usize, len: usize) -> bool {
    let mut k = 0;
    while k + 8 <= len {
        let w = |at: usize| u64::from_le_bytes(b[at..at + 8].try_into().expect("8 bytes"));
        if w(x + k) != w(y + k) {
            return false;
        }
        k += 8;
    }
    b[x + k..x + len]
        .iter()
        .zip(&b[y + k..y + len])
        .all(|(p, q)| p == q)
}

#[inline]
fn is_blank(c: u8) -> bool {
    matches!(c, b' ' | b'\t' | b'\n' | b'\r')
}

#[derive(Clone)]
struct Bind {
    prefix: Option<Atom>,
    uri: Atom,
}

struct Open {
    slot: u32,
    name: (usize, usize),
    ns_mark: usize,
    /// libxml2's xml:space state: 1 preserve, 0 default, -1 inherit, -2 text seen.
    space: i8,
}

enum Piece {
    Span(usize, usize),
    Buf(String),
}

struct Pending {
    node: u32,
    tail: bool,
    piece: Piece,
}

struct RawAttr<'a> {
    prefix: Option<&'a [u8]>,
    local: &'a [u8],
    /// Range of the value in the pool.
    value: (u32, u32),
}

struct Fast<'a> {
    b: &'a [u8],
    s: &'a str,
    i: usize,
    /// Text and attribute values, in document order; spans are cut once it is final.
    pool: String,
    slots: Vec<Slot>,
    /// Pool ranges of each text and tail; spans are made once the pool is final.
    texts: Vec<[Option<(u32, u32)>; 2]>,
    /// Pool range of each attribute value, by index in `attrs`.
    values: Vec<(u32, u32)>,
    attrs: Vec<Attr>,
    decls: Vec<NsDecl>,
    ns: Vec<Bind>,
    ns_index: FxHashMap<Option<Atom>, Vec<usize>>,
    ns_indexed: bool,
    open: Vec<Open>,
    names: FxHashMap<&'a [u8], Atom>,
    /// Taken from the thread for the parse and given back on drop.
    cache: Option<AtomCache>,
    uris: FxHashMap<Atom, Option<bool>>,
    pending: Option<Pending>,
    raw: Vec<RawAttr<'a>>,
    resolved: Vec<(Option<Ns>, Option<Atom>, Atom)>,
    ns_seen: FxHashSet<Option<Atom>>,
    attr_seen: FxHashSet<(Option<Ns>, Atom)>,
    head: u32,
    last_top: u32,
    root: u32,
    version: Option<Box<str>>,
    encoding: Option<Box<str>>,
    standalone: Option<bool>,
}

impl<'a> Fast<'a> {
    fn new(s: &'a str) -> Fast<'a> {
        let b = s.as_bytes();
        Fast {
            b,
            s,
            i: 0,
            pool: String::with_capacity(b.len() / 4),
            slots: Vec::with_capacity(b.len() / 24 + 4),
            texts: Vec::new(),
            values: Vec::new(),
            attrs: Vec::with_capacity(b.len() / 48 + 4),
            decls: Vec::new(),
            ns: Vec::new(),
            ns_index: FxHashMap::default(),
            ns_indexed: false,
            open: Vec::new(),
            names: FxHashMap::default(),
            cache: Some(
                ATOM_CACHE
                    .take()
                    .unwrap_or_else(|| Box::new([CacheEntry::default(); 1 << CACHE_BITS])),
            ),
            uris: FxHashMap::default(),
            pending: None,
            raw: Vec::new(),
            resolved: Vec::new(),
            ns_seen: FxHashSet::default(),
            attr_seen: FxHashSet::default(),
            head: NIL,
            last_top: NIL,
            root: NIL,
            version: None,
            encoding: None,
            standalone: None,
        }
    }

    #[inline]
    fn at(&self, i: usize) -> u8 {
        self.b.get(i).copied().unwrap_or(0)
    }

    fn starts(&self, i: usize, lit: &[u8]) -> bool {
        self.b.get(i..).is_some_and(|r| r.starts_with(lit))
    }

    fn skip_blanks(&self, mut i: usize) -> usize {
        while is_blank(self.at(i)) {
            i += 1;
        }
        i
    }

    /// The atom of a name taken from the input.
    #[inline]
    fn name_atom(&mut self, n: &'a [u8]) -> Atom {
        if n.len() > KEY_MAX {
            return self.atom(n);
        }
        let at = n.as_ptr() as usize - self.b.as_ptr() as usize;
        let key = name_key(self.b, at, n.len());
        let h = (key.0 ^ key.1.rotate_left(29)).wrapping_mul(0x9E37_79B9_7F4A_7C15);
        let i = (h >> (64 - CACHE_BITS)) as usize;
        let cache = self.cache.as_mut().expect("cache held while parsing");
        if cache[i].key == key
            && let Some(a) = cache[i].atom
        {
            return Atom::from_static(a);
        }
        let a = self.atom(n);
        if let Some(id) = a.static_index() {
            self.cache.as_mut().expect("cache held while parsing")[i] = CacheEntry {
                key,
                atom: Some(id),
            };
        }
        a
    }

    fn atom(&mut self, n: &'a [u8]) -> Atom {
        if let Some(a) = Atom::from_bytes(n) {
            return a;
        }
        if let Some(a) = self.names.get(n) {
            return a.clone();
        }
        // names and URIs are cut at ASCII delimiters of a valid `str`, so they are `str` too
        let a = Atom::new(std::str::from_utf8(n).expect("slice of a str at ASCII delimiters"));
        self.names.insert(n, a.clone());
        a
    }

    /// An ASCII NCName at `i`; returns its end.
    #[inline]
    fn ncname(&self, i: usize) -> Option<usize> {
        let r = self.b.get(i..)?;
        if NAME[*r.first()? as usize] & 1 == 0 {
            return None;
        }
        let n = 1 + r[1..]
            .iter()
            .take_while(|&&c| NAME[c as usize] != 0)
            .count();
        (n <= MAX_NAME).then_some(i + n)
    }

    /// `[prefix:]local` at `i`: (prefix, local, end).
    #[allow(clippy::type_complexity)]
    fn qname(&self, i: usize) -> Option<(Option<&'a [u8]>, &'a [u8], usize)> {
        let e = self.ncname(i)?;
        if self.at(e) == b':' {
            let e2 = self.ncname(e + 1)?;
            Some((Some(&self.b[i..e]), &self.b[e + 1..e2], e2))
        } else {
            Some((None, &self.b[i..e], e))
        }
    }

    // ------------------------------------------------------------ pool and text

    fn pool_push(&mut self, s: &str) -> (u32, u32) {
        let start = self.pool.len() as u32;
        self.pool.push_str(s);
        (start, self.pool.len() as u32)
    }

    fn has(&self, node: u32, tail: bool) -> bool {
        if let Some(p) = &self.pending
            && p.node == node
            && p.tail == tail
        {
            return true;
        }
        let t = self.slots[node as usize].node.texts;
        t != NIL && self.texts[t as usize][tail as usize].is_some()
    }

    fn target(&self, e: u32) -> (u32, bool) {
        let last = self.slots[e as usize].node.last;
        if last == NIL {
            (e, false)
        } else {
            (last, true)
        }
    }

    fn add_text(&mut self, e: u32, piece: Piece) {
        let (node, tail) = self.target(e);
        match &mut self.pending {
            Some(p) if p.node == node && p.tail == tail => {
                let add = match &piece {
                    Piece::Span(a, b) => &self.s[*a..*b],
                    Piece::Buf(s) => s.as_str(),
                };
                match &mut p.piece {
                    Piece::Buf(buf) => buf.push_str(add),
                    Piece::Span(a, b) => {
                        let mut buf = String::with_capacity(*b - *a + add.len() + 16);
                        buf.push_str(&self.s[*a..*b]);
                        buf.push_str(add);
                        p.piece = Piece::Buf(buf);
                    }
                }
            }
            _ => {
                self.flush();
                self.pending = Some(Pending { node, tail, piece });
            }
        }
    }

    fn flush(&mut self) -> Option<()> {
        let Some(p) = self.pending.take() else {
            return Some(());
        };
        let r = match &p.piece {
            Piece::Span(a, b) => self.pool_push(&self.s[*a..*b]),
            Piece::Buf(s) => self.pool_push(s),
        };
        self.set_text(p.node, p.tail, r);
        Some(())
    }

    fn set_text(&mut self, node: u32, tail: bool, r: (u32, u32)) {
        let mut t = self.slots[node as usize].node.texts;
        if t == NIL {
            t = self.texts.len() as u32;
            self.texts.push([None, None]);
            self.slots[node as usize].node.texts = t;
        }
        self.texts[t as usize][tail as usize] = Some(r);
    }

    /// A run of character data before the `<` or `&` at `j`, with libxml2's blank removal
    /// (`areBlanks` without a DTD). Without CR the run is one chunk.
    fn text_run(&mut self, a: usize, j: usize) -> Option<()> {
        let seg = &self.b[a..j];
        if memchr(b']', seg).is_some() && memmem::find(seg, b"]]>").is_some() {
            return None;
        }
        if memchr(b'\r', seg).is_some() {
            return self.text_run_cr(a, j);
        }
        let blank = seg.iter().all(|&c| matches!(c, b' ' | b'\t' | b'\n'));
        self.deliver(Piece::Span(a, j), j, blank)
    }

    /// `xmlCharacters` for one chunk ending before `next`: drop it if `areBlanks` says so.
    fn deliver(&mut self, piece: Piece, next: usize, blank: bool) -> Option<()> {
        let o = self.open.last()?;
        let (e, space) = (o.slot, o.space);
        let raw = self.at(next);
        if blank && space != 1 && space != -2 && (raw == b'<' || raw == b'\r') {
            let has_children = self.has(e, false) || self.slots[e as usize].node.first != NIL;
            let keep = (!has_children && raw == b'<' && self.at(next + 1) == b'/') || {
                let (n, tail) = self.target(e);
                self.has(n, tail) || self.has(e, false)
            };
            if !keep {
                return Some(());
            }
        }
        self.add_text(e, piece);
        if let Some(o) = self.open.last_mut()
            && o.space == -1
        {
            o.space = -2;
        }
        Some(())
    }

    fn deliver_span(&mut self, a: usize, b: usize, next: usize, blank_chunk: bool) -> Option<()> {
        let blank = blank_chunk || self.b[a..b].iter().all(|&c| is_blank(c));
        self.deliver(Piece::Span(a, b), next, blank)
    }

    fn deliver_buf(&mut self, s: String, next: usize) -> Option<()> {
        let blank = s.bytes().all(is_blank);
        self.deliver(Piece::Buf(s), next, blank)
    }

    /// `xmlParseCharDataInternal` for a run holding CR: CR LF and lone CR end chunks, and
    /// each chunk meets the blank test on its own.
    fn text_run_cr(&mut self, a: usize, end: usize) -> Option<()> {
        let plain = |c: u8| {
            c == 0x09 || ((0x20..=0x7F).contains(&c) && c != b'<' && c != b'&' && c != b']')
        };
        let mut cur = a;
        let mut i = a;
        'fast: loop {
            loop {
                while self.at(i) == b' ' {
                    i += 1;
                }
                if self.at(i) == b'\n' {
                    while self.at(i) == b'\n' {
                        i += 1;
                    }
                    continue;
                }
                break;
            }
            if i >= end && self.at(i) == b'<' {
                if i > cur {
                    self.deliver_span(cur, i, i, true)?;
                }
                return Some(());
            }
            loop {
                while i < end && plain(self.at(i)) {
                    i += 1;
                }
                if i < end && self.at(i) == b'\n' {
                    while i < end && self.at(i) == b'\n' {
                        i += 1;
                    }
                    continue;
                }
                if i < end && self.at(i) == b']' {
                    i += 1;
                    continue;
                }
                break;
            }
            if i > cur {
                self.deliver_span(cur, i, i, false)?;
            }
            cur = i;
            if i < end && self.at(i) == b'\r' && self.at(i + 1) == b'\n' {
                cur = i + 1;
                i += 2;
                let c = self.at(i);
                if (0x20..=0x7F).contains(&c) || c == 0x09 || c == 0x0A {
                    continue 'fast;
                }
                break 'fast;
            }
            if i >= end {
                return Some(());
            }
            break;
        }
        self.text_complex(cur, end)
    }

    /// `xmlParseCharDataComplex`: 300-byte chunks once a long run of blanks leads.
    fn text_complex(&mut self, mut p: usize, end: usize) -> Option<()> {
        let s = self.s;
        let lead = self.b[p..end].iter().take_while(|&&c| is_blank(c)).count();
        if lead < 300 && lead < end - p {
            return self.deliver_buf(normalize_eol(&s[p..end]).into_owned(), end);
        }
        let mut buf = String::new();
        while p < end {
            let c = s[p..].chars().next()?;
            if c == '\r' {
                buf.push('\n');
                p += if self.at(p + 1) == b'\n' { 2 } else { 1 };
            } else {
                buf.push(c);
                p += c.len_utf8();
            }
            if buf.len() >= 300 {
                self.deliver_buf(std::mem::take(&mut buf), p)?;
            }
        }
        if !buf.is_empty() {
            self.deliver_buf(buf, p)?;
        }
        Some(())
    }

    /// `&...;` at `j`: a character reference or one of the five predefined entities.
    fn reference(&mut self, j: usize) -> Option<(char, usize)> {
        if self.at(j + 1) == b'#' {
            return self.char_ref(j);
        }
        let end = j + 1 + memchr(b';', self.b.get(j + 1..(j + 7).min(self.b.len()))?)?;
        let c = match &self.b[j + 1..end] {
            b"lt" => '<',
            b"gt" => '>',
            b"amp" => '&',
            b"apos" => '\'',
            b"quot" => '"',
            _ => return None,
        };
        Some((c, end + 1))
    }

    /// `xmlParseCharRef`, giving up where it reports an error.
    fn char_ref(&self, j: usize) -> Option<(char, usize)> {
        let hex = self.at(j + 2) == b'x';
        let mut q = j + if hex { 3 } else { 2 };
        let mut val: u32 = 0;
        while self.at(q) != b';' {
            let c = self.at(q);
            let d = match c {
                b'0'..=b'9' => (c - b'0') as u32,
                b'a'..=b'f' if hex => (c - b'a') as u32 + 10,
                b'A'..=b'F' if hex => (c - b'A') as u32 + 10,
                _ => return None,
            };
            val = (val * if hex { 16 } else { 10 } + d).min(0x110000);
            q += 1;
        }
        let c = char::from_u32(val).filter(|&c| is_char(c))?;
        Some((c, q + 1))
    }

    // ------------------------------------------------------------ nodes

    fn new_node(&mut self, kind: NodeKind, name: QName) -> u32 {
        let id = self.slots.len() as u32;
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
                texts: NIL,
                attrs: Span32::default(),
                ns_decls: Span32::default(),
            },
        });
        id
    }

    fn link(&mut self, child: u32) -> Option<()> {
        self.flush()?;
        match self.open.last() {
            None => {
                let n = &mut self.slots[child as usize].node;
                n.top = true;
                n.prev = self.last_top;
                if self.last_top == NIL {
                    self.head = child;
                } else {
                    self.slots[self.last_top as usize].node.next = child;
                }
                self.last_top = child;
            }
            Some(o) => {
                let parent = o.slot;
                let last = self.slots[parent as usize].node.last;
                let c = &mut self.slots[child as usize].node;
                c.parent = parent;
                c.prev = last;
                if last == NIL {
                    self.slots[parent as usize].node.first = child;
                } else {
                    self.slots[last as usize].node.next = child;
                }
                self.slots[parent as usize].node.last = child;
            }
        }
        Some(())
    }

    // ------------------------------------------------------------ document

    fn document(&mut self) -> Option<()> {
        if self.b.starts_with(BOM) {
            self.i = 3;
        }
        let i = self.i;
        if self.starts(i, b"<?xml") && is_blank(self.at(i + 5)) {
            self.i = self.declaration(i)?;
        }
        loop {
            self.i = self.skip_blanks(self.i);
            if self.starts(self.i, b"<?") {
                self.i = self.pi(self.i)?;
            } else if self.starts(self.i, b"<!--") {
                self.i = self.comment(self.i)?;
            } else if self.at(self.i) == b'<' && NAME[self.at(self.i + 1) as usize] & 1 != 0 {
                break;
            } else {
                return None;
            }
        }
        self.content()?;
        loop {
            self.i = self.skip_blanks(self.i);
            if self.i >= self.b.len() {
                return Some(());
            }
            if self.starts(self.i, b"<?") {
                self.i = self.pi(self.i)?;
            } else if self.starts(self.i, b"<!--") {
                self.i = self.comment(self.i)?;
            } else {
                return None;
            }
        }
    }

    /// `<?xml version="1.0" [encoding="UTF-8"] [standalone="yes|no"] ?>` and nothing else.
    fn declaration(&mut self, start: usize) -> Option<usize> {
        let mut p = self.skip_blanks(start + 5);
        let quoted = |f: &Self, p: usize| -> Option<(usize, usize, usize)> {
            let mut p = f.skip_blanks(p);
            if f.at(p) != b'=' {
                return None;
            }
            p = f.skip_blanks(p + 1);
            let q = f.at(p);
            if q != b'"' && q != b'\'' {
                return None;
            }
            let end = p + 1 + memchr(q, &f.b[p + 1..])?;
            Some((p + 1, end, end + 1))
        };
        if !self.starts(p, b"version") {
            return None;
        }
        let (a, e, next) = quoted(self, p + 7)?;
        if &self.b[a..e] != b"1.0" {
            return None;
        }
        self.version = Some("1.0".into());
        p = next;
        if self.starts(p, b"?>") {
            return Some(p + 2);
        }
        if !is_blank(self.at(p)) {
            return None;
        }
        p = self.skip_blanks(p);
        if self.starts(p, b"encoding") {
            let (a, e, next) = quoted(self, p + 8)?;
            let name = &self.s[a..e];
            if !(name.eq_ignore_ascii_case("UTF-8") || name.eq_ignore_ascii_case("UTF8")) {
                return None;
            }
            self.encoding = Some(name.into());
            p = next;
            if self.starts(p, b"?>") {
                return Some(p + 2);
            }
            if !is_blank(self.at(p)) {
                return None;
            }
            p = self.skip_blanks(p);
        }
        if self.starts(p, b"standalone") {
            let (a, e, next) = quoted(self, p + 10)?;
            self.standalone = Some(match &self.b[a..e] {
                b"yes" => true,
                b"no" => false,
                _ => return None,
            });
            p = self.skip_blanks(next);
        }
        self.starts(p, b"?>").then_some(p + 2)
    }

    fn content(&mut self) -> Option<()> {
        let mut i = self.i;
        loop {
            if !self.open.is_empty() {
                // a byte loop beats `memchr2` here: runs of text in OOXML are a few bytes long
                let k = self.b[i..].iter().position(|&c| c == b'<' || c == b'&')?;
                let j = i + k;
                if j > i {
                    self.text_run(i, j)?;
                }
                if self.b[j] == b'&' {
                    let (c, next) = self.reference(j)?;
                    let e = self.open.last()?.slot;
                    let mut buf = [0u8; 4];
                    self.add_text(e, Piece::Buf(c.encode_utf8(&mut buf).to_owned()));
                    i = next;
                    continue;
                }
                i = j;
            }
            match self.at(i + 1) {
                b'/' => {
                    i = self.end_tag(i)?;
                    if self.open.is_empty() {
                        self.i = i;
                        return Some(());
                    }
                }
                b'!' if self.starts(i, b"<!--") => i = self.comment(i)?,
                b'?' => i = self.pi(i)?,
                _ => {
                    i = self.start_tag(i)?;
                    if self.open.is_empty() {
                        self.i = i;
                        return Some(());
                    }
                }
            }
        }
    }

    fn end_tag(&mut self, j: usize) -> Option<usize> {
        let o = self.open.last()?;
        let (a, e) = o.name;
        let len = e - a;
        if j + 2 + len > self.b.len() || !same_bytes(self.b, a, j + 2, len) {
            return None;
        }
        let mut p = j + 2 + len;
        if self.at(p) != b'>' {
            if !is_blank(self.at(p)) {
                return None;
            }
            p = self.skip_blanks(p);
            if self.at(p) != b'>' {
                return None;
            }
        }
        self.flush()?;
        let o = self.open.pop()?;
        self.pop_ns(o.ns_mark);
        Some(p + 1)
    }

    fn comment(&mut self, j: usize) -> Option<usize> {
        let body = j + 4;
        let end = body + memmem::find(&self.b[body..], b"--")?;
        if self.at(end + 2) != b'>' {
            return None;
        }
        let id = self.new_node(NodeKind::Comment, QName::new(None, Atom::COMMENT));
        self.link(id)?;
        let r = self.pool_push(&normalize_eol(&self.s[body..end]));
        self.set_text(id, false, r);
        Some(end + 3)
    }

    fn pi(&mut self, j: usize) -> Option<usize> {
        let t0 = j + 2;
        let te = self.ncname(t0)?;
        let target = &self.b[t0..te];
        if target.len() >= 3 && target[..3].eq_ignore_ascii_case(b"xml") {
            return None;
        }
        let (data, next) = if self.starts(te, b"?>") {
            (None, te + 2)
        } else {
            if !is_blank(self.at(te)) {
                return None;
            }
            let s = self.skip_blanks(te);
            let e = s + memmem::find(&self.b[s..], b"?>")?;
            (Some((s, e)), e + 2)
        };
        let name = QName::new(None, self.name_atom(target));
        let id = self.new_node(NodeKind::Pi, name);
        self.link(id)?;
        if let Some((s, e)) = data {
            let r = self.pool_push(&normalize_eol(&self.s[s..e]));
            self.set_text(id, false, r);
        }
        Some(next)
    }

    /// An attribute value at the opening quote `q`: its decoded text and the offset after
    /// the closing quote. `into_pool` writes the text to the pool; otherwise it is returned.
    fn att_value(&mut self, q: usize, into_pool: bool) -> Option<(Val, usize)> {
        let quote = self.at(q);
        if quote != b'"' && quote != b'\'' {
            return None;
        }
        let a = q + 1;
        let mut e = a;
        let mut special = false;
        loop {
            let c = *self.b.get(e)?;
            if c == quote {
                break;
            }
            special |= ATTR_SPECIAL[c as usize];
            e += 1;
        }
        let seg = &self.b[a..e];
        if !special {
            let v = if into_pool {
                Val::Pool(self.pool_push(&self.s[a..e]))
            } else {
                Val::Src(a, e)
            };
            return Some((v, e + 1));
        }
        let mut out = String::with_capacity(seg.len());
        let mut k = a;
        let mut chunk = a;
        while k < e {
            match self.b[k] {
                b'<' => return None,
                b'&' => {
                    out.push_str(&self.s[chunk..k]);
                    let (c, next) = self.reference(k)?;
                    if next > e {
                        return None;
                    }
                    out.push(c);
                    k = next;
                    chunk = k;
                }
                b'\t' | b'\n' | b'\r' => {
                    out.push_str(&self.s[chunk..k]);
                    out.push(' ');
                    k += if self.b[k] == b'\r' && self.at(k + 1) == b'\n' && k + 1 < e {
                        2
                    } else {
                        1
                    };
                    chunk = k;
                }
                _ => k += 1,
            }
        }
        out.push_str(&self.s[chunk..e]);
        let v = if into_pool {
            Val::Pool(self.pool_push(&out))
        } else {
            Val::Owned(out)
        };
        Some((v, e + 1))
    }

    fn uri_ok(&mut self, uri: Atom, default: bool) -> bool {
        let r = match uri.static_index() {
            Some(i) => {
                let cell = &URI_CHECKED[i as usize];
                match cell.load(Ordering::Relaxed) {
                    0 => {
                        let r = is_uri_reference(uri.as_str());
                        cell.store(1 + r.map_or(0, |ok| 1 + ok as u8), Ordering::Relaxed);
                        r
                    }
                    v => (v > 1).then_some(v == 3),
                }
            }
            None => match self.uris.get(&uri) {
                Some(&r) => r,
                None => {
                    let r = is_uri_reference(uri.as_str());
                    self.uris.insert(uri, r);
                    r
                }
            },
        };
        if default {
            r == Some(true)
        } else {
            r.is_some()
        }
    }

    fn push_ns(&mut self, bind: Bind) {
        let idx = self.ns.len();
        self.ns.push(bind.clone());
        if self.ns_indexed {
            self.ns_index.entry(bind.prefix).or_default().push(idx);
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

    fn lookup(&self, prefix: Option<Atom>) -> Option<Bind> {
        if self.ns_indexed {
            let &idx = self.ns_index.get(&prefix)?.last()?;
            Some(self.ns[idx].clone())
        } else {
            self.ns.iter().rev().find(|b| b.prefix == prefix).cloned()
        }
    }

    /// The namespace and prefix atom of a prefixed or default-namespace name.
    fn resolve(
        &mut self,
        prefix: Option<&'a [u8]>,
        is_attr: bool,
    ) -> Option<(Option<Ns>, Option<Atom>)> {
        match prefix.map(|pf| self.name_atom(pf)) {
            Some(ref prefix) if *prefix == Atom::XML => {
                Some((Some(Ns::from_atom(Atom::XML_NS)), Some(Atom::XML)))
            }
            Some(pa) => {
                let b = self.lookup(Some(pa))?;
                Some((Some(Ns::from_atom(b.uri)), b.prefix))
            }
            None if is_attr => Some((None, None)),
            None => Some((
                self.lookup(None)
                    .filter(|b| !b.uri.is_empty())
                    .map(|b| Ns::from_atom(b.uri)),
                None,
            )),
        }
    }

    fn start_tag(&mut self, j: usize) -> Option<usize> {
        if self.open.len() >= MAX_OPEN {
            return None;
        }
        let (prefix, local, name_end) = self.qname(j + 1)?;
        let ns_mark = self.ns.len();
        let decl_start = self.decls.len();
        let parent_space = self.open.last().map_or(-1, |o| o.space);
        let mut space = if parent_space == -2 { -1 } else { parent_space };
        self.raw.clear();
        if !self.ns_seen.is_empty() {
            self.ns_seen.clear();
        }
        let mut p = name_end;
        let empty = loop {
            let had_blank = is_blank(self.at(p));
            p = self.skip_blanks(p);
            match self.at(p) {
                b'>' => break false,
                b'/' => {
                    if self.at(p + 1) != b'>' {
                        return None;
                    }
                    break true;
                }
                _ if !had_blank => return None,
                _ => {}
            }
            let (apfx, alocal, ae) = self.qname(p)?;
            let mut q = self.skip_blanks(ae);
            if self.at(q) != b'=' {
                return None;
            }
            q = self.skip_blanks(q + 1);
            let is_decl = (apfx.is_none() && alocal == b"xmlns") || apfx == Some(b"xmlns");
            if is_decl {
                let (v, next) = self.att_value(q, false)?;
                p = next;
                let uri = match &v {
                    Val::Src(a, e) => self.atom(&self.b[*a..*e]),
                    Val::Owned(s) => Atom::new(s),
                    Val::Pool(_) => unreachable!("declarations are not pooled"),
                };
                let dpfx = apfx.map(|_| alocal);
                let forbidden = uri == Atom::XML_NS
                    || uri.as_str() == XMLNS_NS
                    || matches!(dpfx, Some(b"xml" | b"xmlns"));
                let valid = match dpfx {
                    None => uri.is_empty() || self.uri_ok(uri.clone(), true),
                    Some(_) => !uri.is_empty() && self.uri_ok(uri.clone(), false),
                };
                let prefix_atom = dpfx.map(|d| self.name_atom(d));
                let dup_ns = if !self.ns_seen.is_empty() {
                    !self.ns_seen.insert(prefix_atom.clone())
                } else if self.ns.len() - ns_mark >= 8 {
                    self.ns_seen
                        .extend(self.ns[ns_mark..].iter().map(|b| b.prefix.clone()));
                    !self.ns_seen.insert(prefix_atom.clone())
                } else {
                    self.ns[ns_mark..].iter().any(|b| b.prefix == prefix_atom)
                };
                if forbidden || !valid || dup_ns {
                    return None;
                }
                self.push_ns(Bind {
                    prefix: prefix_atom.clone(),
                    uri: uri.clone(),
                });
                self.decls.push(NsDecl {
                    prefix: prefix_atom,
                    uri,
                });
                continue;
            }
            let (v, next) = self.att_value(q, true)?;
            p = next;
            let Val::Pool(range) = v else {
                unreachable!("attribute values are pooled")
            };
            if apfx == Some(b"xml") {
                match alocal {
                    b"space" => {
                        space = match &self.pool[range.0 as usize..range.1 as usize] {
                            "default" => 0,
                            "preserve" => 1,
                            _ => return None,
                        }
                    }
                    b"id" => return None,
                    _ => {}
                }
            }
            self.raw.push(RawAttr {
                prefix: apfx,
                local: alocal,
                value: range,
            });
        };
        let (ns, pfx_atom) = self.resolve(prefix, false)?;
        let local_atom = self.name_atom(local);
        let mut resolved = std::mem::take(&mut self.resolved);
        resolved.clear();
        let use_hash = self.raw.len() > 8;
        if use_hash {
            self.attr_seen.clear();
            self.attr_seen.reserve(self.raw.len());
        }
        for k in 0..self.raw.len() {
            let (apfx, alocal) = (self.raw[k].prefix, self.raw[k].local);
            let (ans, ap) = self.resolve(apfx, true)?;
            let al = self.name_atom(alocal);
            let dup = if use_hash {
                !self.attr_seen.insert((ans.clone(), al.clone()))
            } else {
                resolved.iter().any(|(n, _, l)| *n == ans && *l == al)
            };
            if dup {
                return None;
            }
            resolved.push((ans, ap, al));
        }
        self.flush()?;
        let id = self.new_node(NodeKind::Element, QName::new(ns, local_atom));
        let attr_start = self.attrs.len() as u32;
        for (k, (ans, ap, al)) in resolved.iter().cloned().enumerate() {
            self.attrs.push(Attr {
                name: QName::new(ans, al),
                prefix: ap,
                value: SStr::EMPTY,
                raw: None,
            });
            self.values.push(self.raw[k].value);
        }
        self.resolved = resolved;
        {
            let n = &mut self.slots[id as usize].node;
            n.prefix = pfx_atom;
            n.attrs = Span32 {
                start: attr_start,
                len: self.raw.len() as u32,
            };
            n.ns_decls = Span32 {
                start: decl_start as u32,
                len: (self.decls.len() - decl_start) as u32,
            };
        }
        self.link(id)?;
        if self.open.is_empty() {
            self.root = id;
        }
        if empty {
            self.pop_ns(ns_mark);
            return Some(p + 2);
        }
        self.open.push(Open {
            slot: id,
            name: (j + 1, name_end),
            ns_mark,
            space,
        });
        Some(p + 1)
    }

    fn finish(mut self) -> Document {
        let pool = Pool::from(std::mem::take(&mut self.pool));
        let span = |r: (u32, u32)| {
            // SAFETY: `pool` is never written again and the document keeps it alive for as
            // long as it holds these spans.
            unsafe { SStr::span(&pool.as_str()[r.0 as usize..r.1 as usize]) }
        };
        let texts: Vec<TextPair> = self
            .texts
            .iter()
            .map(|[text, tail]| TextPair {
                text: text.map(span),
                tail: tail.map(span),
            })
            .collect();
        for (a, &r) in self.attrs.iter_mut().zip(&self.values) {
            a.value = span(r);
        }
        let mut slots = std::mem::take(&mut self.slots);
        let mut attrs = std::mem::take(&mut self.attrs);
        let mut decls = std::mem::take(&mut self.decls);
        slots.shrink_to_fit();
        attrs.shrink_to_fit();
        decls.shrink_to_fit();
        Document::from_parts(
            slots,
            self.head,
            self.root,
            self.version.take().unwrap_or_else(|| "1.0".into()),
            self.encoding.take(),
            self.standalone,
            None,
            Arc::default(),
            Store {
                pool,
                texts,
                attrs,
                decls,
            },
        )
    }
}

impl Drop for Fast<'_> {
    fn drop(&mut self) {
        if let Some(c) = self.cache.take() {
            ATOM_CACHE.set(Some(c));
        }
    }
}

enum Val {
    Src(usize, usize),
    Owned(String),
    Pool((u32, u32)),
}

fn normalize_eol(s: &str) -> Cow<'_, str> {
    if memchr(b'\r', s.as_bytes()).is_none() {
        return Cow::Borrowed(s);
    }
    Cow::Owned(s.replace("\r\n", "\n").replace('\r', "\n"))
}
