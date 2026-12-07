//! lxml's ElementPath (`lxml/_elementpath.py` with `_Element.find*` and the tag matching of
//! `iterchildren(tag)`), for `find`, `findall`, `iterfind` and `findtext`.
//!
//! Namespaces are a Python dict: `(None, uri)` or `(Some(""), uri)` is the default namespace.
//! `findall` and `find` collect eagerly; the lazy `iterfind` of the bindings runs the steps through `Plan`.

use crate::error::{Error, Result};
use crate::py::{decimal_value, isspace as py_isspace, repr_str as py_repr};
use crate::xml::{Document, NodeId, NodeKind};

pub type Namespaces<'a> = [(Option<&'a str>, &'a str)];

fn is_decimal(s: &str) -> bool {
    !s.is_empty() && s.chars().all(|c| decimal_value(c).is_some())
}

/// `re.match(r"-?\d+$", s)`.
fn is_index(s: &str) -> bool {
    is_decimal(s.strip_prefix('-').unwrap_or(s))
}

/// Python `int(s)` for the strings a path token can hold; `None` is a `ValueError`.
fn py_int(s: &str) -> Option<i128> {
    let (neg, body) = match s.as_bytes().first() {
        Some(b'-') => (true, &s[1..]),
        Some(b'+') => (false, &s[1..]),
        _ => (false, s),
    };
    if body.is_empty() || body.starts_with('_') || body.ends_with('_') || body.contains("__") {
        return None;
    }
    let mut v: i128 = 0;
    for c in body.chars() {
        if c == '_' {
            continue;
        }
        v = v
            .saturating_mul(10)
            .saturating_add(decimal_value(c)? as i128);
    }
    Some(if neg { -v } else { v })
}

#[derive(Clone, Debug, PartialEq)]
struct Token {
    ttype: String,
    tag: String,
}

impl Token {
    fn new(ttype: &str, tag: &str) -> Token {
        Token {
            ttype: ttype.into(),
            tag: tag.into(),
        }
    }

    fn is_blank(&self) -> bool {
        self.ttype.is_empty() && self.tag.is_empty()
    }
}

/// `xpath_tokenizer_re.findall(pattern)`.
fn raw_tokens(p: &str) -> Vec<Token> {
    let excluded = |c: char| matches!(c, '/' | '[' | ']' | '(' | ')' | '@' | '=') || py_isspace(c);
    let mut out = Vec::new();
    let mut i = 0;
    while i < p.len() {
        let rest = &p[i..];
        let c = rest.chars().next().unwrap_or('\0');
        if (c == '\'' || c == '"')
            && let Some(end) = rest[1..].find(c)
        {
            out.push(Token::new(&rest[..end + 2], ""));
            i += end + 2;
            continue;
        }
        let two = rest.get(..2);
        if two == Some("::") || two == Some("//") || two == Some("..") || two == Some("()") {
            out.push(Token::new(&rest[..2], ""));
            i += 2;
            continue;
        }
        if matches!(c, '/' | '.' | '*' | ':' | '[' | ']' | '(' | ')' | '@' | '=') {
            out.push(Token::new(&rest[..1], ""));
            i += 1;
            continue;
        }
        if py_isspace(c) {
            let n: usize = rest
                .chars()
                .take_while(|&c| py_isspace(c))
                .map(char::len_utf8)
                .sum();
            out.push(Token::new("", ""));
            i += n;
            continue;
        }
        let run = |s: &str| -> usize {
            s.chars()
                .take_while(|&c| !excluded(c))
                .map(char::len_utf8)
                .sum()
        };
        let mut len = 0;
        if c == '{'
            && let Some(close) = rest[1..].find('}')
            && close > 0
        {
            let tail = run(&rest[close + 2..]);
            if tail > 0 {
                len = close + 2 + tail;
            }
        }
        if len == 0 {
            len = run(rest);
        }
        out.push(Token::new("", &rest[..len]));
        i += len;
    }
    out
}

fn lookup<'a>(ns: &'a Namespaces<'a>, key: Option<&str>) -> Option<&'a str> {
    ns.iter().find(|(k, _)| *k == key).map(|(_, v)| *v)
}

/// `xpath_tokenizer`: prefixes resolved, the default namespace applied to element names.
fn tokens(p: &str, ns: Option<&Namespaces<'_>>) -> Result<Vec<Token>> {
    let ns = ns.filter(|n| !n.is_empty());
    let default = ns.and_then(|n| {
        lookup(n, None)
            .filter(|u| !u.is_empty())
            .or_else(|| lookup(n, Some("")).filter(|u| !u.is_empty()))
    });
    let mut parsing_attribute = false;
    let mut out = Vec::new();
    for t in raw_tokens(p) {
        if !t.tag.is_empty() && !t.tag.starts_with('{') {
            if let Some((prefix, local)) = t.tag.split_once(':') {
                let uri = ns.and_then(|n| lookup(n, Some(prefix))).ok_or_else(|| {
                    Error::Syntax(format!(
                        "prefix {} not found in prefix map",
                        py_repr(prefix)
                    ))
                })?;
                out.push(Token {
                    ttype: t.ttype,
                    tag: format!("{{{uri}}}{local}"),
                });
            } else if is_decimal(&t.tag) {
                out.push(t);
            } else if let Some(d) = default
                && !parsing_attribute
            {
                out.push(Token {
                    ttype: t.ttype,
                    tag: format!("{{{d}}}{}", t.tag),
                });
            } else {
                out.push(t);
            }
            parsing_attribute = false;
        } else {
            parsing_attribute = t.ttype == "@";
            out.push(t);
        }
    }
    Ok(out)
}

/// `_MultiTagMatcher` for one string tag.
#[derive(Clone, Debug)]
pub enum TagMatch {
    AnyElement,
    /// `ns`: `None` any namespace, `Some("")` none; `local`: `None` any name.
    Name {
        ns: Option<String>,
        local: Option<String>,
    },
}

/// `_getNsTag` validation, as `iterchildren(tag)` and `get(key)` apply it.
fn split_tag(tag: &str) -> Result<(Option<&str>, &str)> {
    super::tree::check_str(tag)?;
    if let Some(rest) = tag.strip_prefix('{') {
        let Some(end) = rest.find('}') else {
            return Err(Error::Value("Invalid tag name".into()));
        };
        let local = &rest[end + 1..];
        if local.is_empty() {
            return Err(Error::Value("Empty tag name".into()));
        }
        let ns = &rest[..end];
        return Ok(((!ns.is_empty()).then_some(ns), local));
    }
    if tag.is_empty() {
        return Err(Error::Value("Empty tag name".into()));
    }
    Ok((None, tag))
}

pub fn tag_matcher(tag: &str) -> Result<TagMatch> {
    if tag == "*" || tag == "{*}*" {
        return Ok(TagMatch::AnyElement);
    }
    let (ns, local) = split_tag(tag)?;
    let ns = match ns {
        None => Some(String::new()),
        Some("*") => None,
        Some(n) => Some(n.to_owned()),
    };
    Ok(TagMatch::Name {
        ns,
        local: (local != "*").then(|| local.to_owned()),
    })
}

pub enum Step {
    Child(String),
    Star,
    Current,
    Parent,
    Descendant(String),
    HasAttr(String),
    AttrEq(String, String),
    HasChild(String),
    ChildText(String, String),
    SelfText(String),
    Index(i128),
}

pub fn build(path: &str, ns: Option<&Namespaces<'_>>) -> Result<Vec<Step>> {
    build_validating(path, ns, &mut |_, _| Ok(()))
}

/// Compile while reporting the integer conversions performed by ElementPath predicates.
pub fn build_validating(
    path: &str,
    ns: Option<&Namespaces<'_>>,
    validate_int: &mut impl FnMut(&str, bool) -> Result<()>,
) -> Result<Vec<Step>> {
    let mut path = path.to_owned();
    if path.ends_with('/') {
        path.push('*');
    }
    if let Some(n) = ns
        && let Some(d) = lookup(n, None)
        && let Some(e) = lookup(n, Some(""))
        && d != e
    {
        return Err(Error::Value(format!(
            "Ambiguous default namespace provided: {} versus {}",
            py_repr(d),
            py_repr(e)
        )));
    }
    if path.starts_with('/') {
        return Err(Error::Syntax("cannot use absolute path on element".into()));
    }
    let toks = tokens(&path, ns)?;
    let mut it = toks.into_iter();
    let invalid = || Error::Syntax("invalid path".into());
    let Some(mut token) = it.next() else {
        return Err(Error::Syntax("empty path expression".into()));
    };
    let mut steps = Vec::new();
    loop {
        let step = match token.ttype.as_str() {
            "" => Step::Child(token.tag.clone()),
            "*" => Step::Star,
            "." => Step::Current,
            ".." => Step::Parent,
            "//" => {
                let t = it.next().ok_or_else(invalid)?;
                if t.ttype == "*" {
                    Step::Descendant("*".into())
                } else if t.ttype.is_empty() {
                    Step::Descendant(t.tag)
                } else {
                    return Err(Error::Syntax("invalid descendant".into()));
                }
            }
            "[" => predicate(&mut it, validate_int)?,
            other => return Err(Error::Key(py_repr(other))),
        };
        steps.push(step);
        let Some(t) = it.next() else { break };
        token = t;
        if token.ttype == "/" {
            match it.next() {
                Some(t) => token = t,
                None => break,
            }
        }
    }
    Ok(steps)
}

fn predicate(
    it: &mut impl Iterator<Item = Token>,
    validate_int: &mut impl FnMut(&str, bool) -> Result<()>,
) -> Result<Step> {
    let mut signature = String::new();
    let mut pred: Vec<String> = Vec::new();
    loop {
        let mut t = it
            .next()
            .ok_or_else(|| Error::Syntax("invalid path".into()))?;
        if t.ttype == "]" {
            break;
        }
        if t.is_blank() {
            continue;
        }
        if t.ttype.starts_with('\'') || t.ttype.starts_with('"') {
            let inner = t.ttype[1..t.ttype.len() - 1].to_owned();
            t = Token {
                ttype: "'".into(),
                tag: inner,
            };
        }
        signature.push_str(if t.ttype.is_empty() { "-" } else { &t.ttype });
        pred.push(t.tag);
    }
    let sig = signature.as_str();
    if sig == "@-" {
        return Ok(Step::HasAttr(pred[1].clone()));
    }
    if sig == "@-='" {
        return Ok(Step::AttrEq(pred[1].clone(), pred[pred.len() - 1].clone()));
    }
    if sig == "-" && !is_index(&pred[0]) {
        return Ok(Step::HasChild(pred[0].clone()));
    }
    if sig == ".='" || (sig == "-='" && !is_index(&pred[0])) {
        let value = pred[pred.len() - 1].clone();
        return Ok(if pred[0].is_empty() {
            Step::SelfText(value)
        } else {
            Step::ChildText(pred[0].clone(), value)
        });
    }
    if sig == "-" || sig == "-()" || sig == "-()-" {
        let index = if sig == "-" {
            validate_int(&pred[0], false)?;
            let index = py_int(&pred[0]).unwrap_or(0) - 1;
            if index < 0 {
                return Err(Error::Syntax(if index == -1 {
                    "indices in path predicates are 1-based, not 0-based".into()
                } else {
                    "path index >= 1 expected".into()
                }));
            }
            index
        } else {
            if pred[0] != "last" {
                return Err(Error::Syntax("unsupported function".into()));
            }
            if sig == "-()-" {
                validate_int(&pred[2], true)?;
                py_int(&pred[2]).ok_or_else(|| Error::Syntax("unsupported expression".into()))? - 1
            } else {
                -1
            }
        };
        return Ok(Step::Index(index));
    }
    Err(Error::Syntax("invalid predicate".into()))
}

struct Walker<'d> {
    doc: &'d Document,
}

impl Walker<'_> {
    fn is_element(&self, n: NodeId) -> bool {
        self.doc.kind(n).is_ok_and(|k| k == NodeKind::Element)
    }

    fn matches(&self, m: &TagMatch, n: NodeId) -> bool {
        if !self.is_element(n) {
            return false;
        }
        match m {
            TagMatch::AnyElement => true,
            TagMatch::Name { ns, local } => {
                let Ok(q) = self.doc.name(n) else {
                    return false;
                };
                let ns_ok = match ns.as_deref() {
                    None => true,
                    Some("") => q.ns().is_none(),
                    Some(u) => q.ns().is_some_and(|x| x.uri() == u),
                };
                ns_ok && local.as_deref().is_none_or(|l| q.local().as_str() == l)
            }
        }
    }

    /// lxml parses an iterator's tag only for an element with child nodes, text included.
    fn has_children(&self, n: NodeId) -> Result<bool> {
        Ok(self.is_element(n) && (self.doc.text(n)?.is_some() || self.doc.child_count(n)? > 0))
    }

    fn children(&self, n: NodeId, m: &TagMatch) -> Result<Vec<NodeId>> {
        if !self.is_element(n) {
            return Ok(Vec::new());
        }
        Ok(self
            .doc
            .children(n)?
            .filter(|&c| self.matches(m, c))
            .collect())
    }

    /// Descendant elements in document order, iteratively (API-built trees can be very deep).
    fn descendants(&self, n: NodeId, m: &TagMatch, out: &mut Vec<NodeId>) -> Result<()> {
        if !self.is_element(n) {
            return Ok(());
        }
        let mut stack: Vec<NodeId> = self.doc.children(n)?.collect();
        stack.reverse();
        while let Some(c) = stack.pop() {
            if self.matches(m, c) {
                out.push(c);
            }
            if self.is_element(c) {
                let first = stack.len();
                stack.extend(self.doc.children(c)?);
                stack[first..].reverse();
            }
        }
        Ok(())
    }

    /// `"".join(e.itertext())`, iteratively.
    fn itertext(&self, n: NodeId, out: &mut String) -> Result<()> {
        enum Step {
            Enter(NodeId),
            Tail(NodeId),
        }
        let mut stack = vec![Step::Enter(n)];
        while let Some(step) = stack.pop() {
            match step {
                Step::Tail(c) => {
                    if let Some(t) = self.doc.tail(c)? {
                        out.push_str(t);
                    }
                }
                Step::Enter(e) => {
                    if matches!(self.doc.kind(e)?, NodeKind::Element | NodeKind::Entity)
                        && let Some(t) = self.doc.text(e)?
                    {
                        out.push_str(t);
                    }
                    if self.is_element(e) {
                        let kids: Vec<NodeId> = self.doc.children(e)?.collect();
                        for &c in kids.iter().rev() {
                            stack.push(Step::Tail(c));
                            stack.push(Step::Enter(c));
                        }
                    }
                }
            }
        }
        Ok(())
    }

    fn get(&self, n: NodeId, key: &str) -> Result<Option<String>> {
        let (ns, local) = split_tag(key)?;
        if !self.is_element(n) {
            return Ok(None);
        }
        Ok(self
            .doc
            .attrs(n)?
            .iter()
            .find(|a| {
                a.name.ns().as_ref().map(|u| u.uri()) == ns && a.name.local().as_str() == local
            })
            .map(|a| a.value.as_str().to_owned()))
    }

    fn select(&self, step: &Step, input: Vec<NodeId>) -> Result<Vec<NodeId>> {
        let mut out = Vec::new();
        match step {
            Step::Child(tag) => {
                for e in input {
                    if !self.has_children(e)? {
                        continue;
                    }
                    let m = tag_matcher(tag)?;
                    out.extend(self.children(e, &m)?);
                }
            }
            Step::Star => {
                for e in input {
                    out.extend(self.children(e, &TagMatch::AnyElement)?);
                }
            }
            Step::Current => out = input,
            Step::Parent => {
                for e in input {
                    if let Some(p) = self.doc.parent(e)? {
                        out.push(p);
                    }
                }
            }
            Step::Descendant(tag) => {
                for e in input {
                    if !self.has_children(e)? {
                        continue;
                    }
                    let m = tag_matcher(tag)?;
                    self.descendants(e, &m, &mut out)?;
                }
            }
            Step::HasAttr(key) => {
                for e in input {
                    if self.get(e, key)?.is_some() {
                        out.push(e);
                    }
                }
            }
            Step::AttrEq(key, value) => {
                for e in input {
                    if self.get(e, key)?.as_deref() == Some(value.as_str()) {
                        out.push(e);
                    }
                }
            }
            Step::HasChild(tag) => {
                for e in input {
                    if !self.has_children(e)? {
                        continue;
                    }
                    let m = tag_matcher(tag)?;
                    if !self.children(e, &m)?.is_empty() {
                        out.push(e);
                    }
                }
            }
            Step::ChildText(tag, value) => {
                for e in input {
                    if !self.has_children(e)? {
                        continue;
                    }
                    let m = tag_matcher(tag)?;
                    for c in self.children(e, &m)? {
                        let mut s = String::new();
                        self.itertext(c, &mut s)?;
                        if &s == value {
                            out.push(e);
                            break;
                        }
                    }
                }
            }
            Step::SelfText(value) => {
                for e in input {
                    let mut s = String::new();
                    self.itertext(e, &mut s)?;
                    if &s == value {
                        out.push(e);
                    }
                }
            }
            Step::Index(index) => {
                for e in input {
                    let Some(p) = self.doc.parent(e)? else {
                        continue;
                    };
                    let m = tag_matcher(&self.doc.name(e)?.clark())?;
                    let elems = self.children(p, &m)?;
                    let n = elems.len() as i128;
                    let i = if *index < 0 { n + index } else { *index };
                    if (0..n).contains(&i) && elems[i as usize] == e {
                        out.push(e);
                    }
                }
            }
        }
        Ok(out)
    }
}

/// Maximum selector state transitions per ElementPath query before failing safely.
const MAX_STREAM_WORK: usize = 10_000_000;

enum Frame {
    Single(Option<NodeId>),
    Children {
        next: Option<NodeId>,
        matcher: TagMatch,
    },
    Descendants {
        stop: NodeId,
        cur: NodeId,
        matcher: TagMatch,
    },
}

struct Stream<'d, 's> {
    w: Walker<'d>,
    steps: &'s [Step],
    frames: Vec<Frame>,
    work_left: usize,
}

impl<'d, 's> Stream<'d, 's> {
    fn new(doc: &'d Document, elem: NodeId, steps: &'s [Step]) -> Result<Self> {
        let mut s = Stream {
            w: Walker { doc },
            steps,
            frames: Vec::with_capacity(steps.len()),
            work_left: MAX_STREAM_WORK,
        };
        if !steps.is_empty() {
            let f = s.enter(&steps[0], elem)?;
            s.frames.push(f);
        }
        Ok(s)
    }

    fn enter(&self, step: &Step, n: NodeId) -> Result<Frame> {
        match step {
            Step::Current => Ok(Frame::Single(Some(n))),
            Step::Parent => Ok(Frame::Single(self.w.doc.parent(n)?)),
            Step::Child(tag) => {
                if !self.w.has_children(n)? {
                    return Ok(Frame::Single(None));
                }
                let matcher = tag_matcher(tag)?;
                let next = self.w.doc.children(n)?.next();
                Ok(Frame::Children { next, matcher })
            }
            Step::Star => {
                if !self.w.is_element(n) {
                    return Ok(Frame::Single(None));
                }
                let next = self.w.doc.children(n)?.next();
                Ok(Frame::Children {
                    next,
                    matcher: TagMatch::AnyElement,
                })
            }
            Step::Descendant(tag) => {
                if !self.w.has_children(n)? {
                    return Ok(Frame::Single(None));
                }
                let matcher = tag_matcher(tag)?;
                Ok(Frame::Descendants {
                    stop: n,
                    cur: n,
                    matcher,
                })
            }
            _ => {
                let mut v = self.w.select(step, vec![n])?;
                Ok(Frame::Single(v.pop()))
            }
        }
    }

    fn next_item(&mut self) -> Result<Option<NodeId>> {
        while !self.frames.is_empty() {
            if self.work_left == 0 {
                return Err(Error::Runtime("ElementPath work limit exceeded".into()));
            }
            self.work_left -= 1;
            let depth = self.frames.len() - 1;
            let produced = match &mut self.frames[depth] {
                Frame::Single(slot) => slot.take(),
                Frame::Children { next, matcher } => {
                    let hit = super::walk::sibling_match(self.w.doc, *next, |c| {
                        Ok(self.w.matches(matcher, c))
                    })?;
                    *next = match hit {
                        Some(h) => self.w.doc.next_sibling(h)?,
                        None => None,
                    };
                    hit
                }
                Frame::Descendants { stop, cur, matcher } => {
                    let hit = super::walk::next_match(self.w.doc, *stop, *cur, |c| {
                        Ok(self.w.matches(matcher, c))
                    })?;
                    if let Some(h) = hit {
                        *cur = h;
                    }
                    hit
                }
            };
            match produced {
                None => {
                    self.frames.pop();
                }
                Some(node) if depth + 1 == self.steps.len() => {
                    return Ok(Some(node));
                }
                Some(node) => {
                    let next_frame = self.enter(&self.steps[depth + 1], node)?;
                    self.frames.push(next_frame);
                }
            }
        }
        Ok(None)
    }
}

/// `elem.iterfind(path, namespaces)`, collected.
pub fn iterfind(
    doc: &Document,
    elem: NodeId,
    path: &str,
    ns: Option<&Namespaces<'_>>,
) -> Result<Vec<NodeId>> {
    doc.slot_of(elem)?;
    let steps = build(path, ns)?;
    let mut stream = Stream::new(doc, elem, &steps)?;
    let mut out = Vec::new();
    while let Some(n) = stream.next_item()? {
        out.try_reserve(1).map_err(|_| Error::Memory)?;
        out.push(n);
    }
    Ok(out)
}

pub fn findall(
    doc: &Document,
    elem: NodeId,
    path: &str,
    ns: Option<&Namespaces<'_>>,
) -> Result<Vec<NodeId>> {
    iterfind(doc, elem, path, ns)
}

pub fn find(
    doc: &Document,
    elem: NodeId,
    path: &str,
    ns: Option<&Namespaces<'_>>,
) -> Result<Option<NodeId>> {
    doc.slot_of(elem)?;
    let steps = build(path, ns)?;
    let mut stream = Stream::new(doc, elem, &steps)?;
    stream.next_item()
}

/// `elem.findtext(path)`: `None` when nothing matches (the caller returns its `default`),
/// otherwise the match's `.text or ''`.
pub fn findtext(
    doc: &Document,
    elem: NodeId,
    path: &str,
    ns: Option<&Namespaces<'_>>,
) -> Result<Option<String>> {
    match find(doc, elem, path, ns)? {
        None => Ok(None),
        Some(e) => Ok(Some(doc.text(e)?.unwrap_or("").to_owned())),
    }
}

/// How a lazy `iterfind` runs a step: a step that opens a live walk below each input, or a
/// step that maps one input at once.
pub enum Plan<'a> {
    Pass,
    Children(&'a str),
    Descendants(&'a str),
    Map,
}

impl Step {
    pub fn plan(&self) -> Plan<'_> {
        match self {
            Step::Current => Plan::Pass,
            Step::Child(tag) => Plan::Children(tag),
            Step::Star => Plan::Children("*"),
            Step::Descendant(tag) => Plan::Descendants(tag),
            _ => Plan::Map,
        }
    }
}

/// Whether `n` is an element that `m` accepts.
pub fn tag_hit(doc: &Document, m: &TagMatch, n: NodeId) -> bool {
    Walker { doc }.matches(m, n)
}

/// Whether a walk below `n` has anything to look at (lxml parses an iterator's tag only then).
pub fn has_children(doc: &Document, n: NodeId) -> Result<bool> {
    Walker { doc }.has_children(n)
}

/// `step` applied to the one input `n`.
pub fn apply_one(doc: &Document, step: &Step, n: NodeId) -> Result<Vec<NodeId>> {
    Walker { doc }.select(step, vec![n])
}
