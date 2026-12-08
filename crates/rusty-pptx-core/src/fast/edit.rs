//! `replace_text`: a path-to-path edit of the text of slides and speaker notes. Only the parts
//! that change are re-serialised; every other member is copied through the ZIP passthrough
//! writer.

use std::io::Write;

use memchr::memmem;

use super::budget::{MAX_ARCHIVE_BYTES, MAX_GROUP_DEPTH};
use super::ctx::{FastError, xsd_bool};
use super::names::Q;
use crate::error::Error;
use crate::opc::constants::rt;
use crate::opc::content_types::ContentTypeMap;
use crate::opc::packuri::PackUri;
use crate::opc::zipio::ZipArchive;
use crate::opc::zipio::passthrough::{WriteMember, write};
use crate::presentation::is_pptx_main;
use crate::py::{PyInt, parse_int};
use crate::text::escape_ctrl_chars;
use crate::xml::{Document, NodeId, NodeKind, QName};

const CONTENT_TYPES: &str = "[Content_Types].xml";
const REL_NS: &str = "http://schemas.openxmlformats.org/package/2006/relationships";

/// Which parts `replace_text` visits.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Scope {
    All,
    Slides,
    Notes,
}

/// A paragraph that changed: where it is, in the terms of the read API.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Address {
    pub slide_index: i64,
    pub slide_id: i64,
    pub partname: String,
    pub path: Vec<u32>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Report {
    pub replacements: usize,
    pub per_slide_counts: Vec<usize>,
    pub addresses: Vec<Address>,
}

/// The members of the output that differ from the source, and what the edit reported.
#[derive(Debug, Default)]
pub struct Plan {
    /// Source entry index and its new uncompressed bytes, in entry order.
    pub replaced: Vec<(usize, Vec<u8>)>,
    /// Members that are not in the source, appended after its last entry.
    pub appended: Vec<(String, Vec<u8>)>,
    pub report: Report,
}

/// Why an edit stopped.
#[derive(Debug)]
pub enum EditError<E> {
    /// The matcher failed; the binding turns `E` back into its own exception.
    Matcher(E),
    /// A match without width.
    ZeroWidth,
    Fast(FastError),
}

impl<E> From<FastError> for EditError<E> {
    fn from(e: FastError) -> Self {
        EditError::Fast(e)
    }
}

impl<E> From<Error> for EditError<E> {
    fn from(e: Error) -> Self {
        EditError::Fast(FastError::Core(e))
    }
}

pub(super) fn invalid(message: impl Into<String>) -> FastError {
    FastError::Core(Error::Value(message.into()))
}

/// Finds the next occurrence of each key in a segment of text.
pub trait Matcher {
    type Error;

    fn keys(&self) -> usize;

    /// A new segment begins; anything remembered about the last one is void.
    fn reset(&mut self);

    /// The leftmost match of key `key` that starts at or after byte `from` of `text`, as a byte
    /// range on `char` boundaries.
    fn find(
        &mut self,
        key: usize,
        text: &str,
        from: usize,
    ) -> Result<Option<(usize, usize)>, Self::Error>;
}

#[derive(Clone, Copy)]
enum Seen {
    Unknown,
    Absent,
    At(usize, usize),
}

/// Remembers what each key found last. A match that starts at or after the next `from` is still
/// the leftmost one, and so is an absence.
struct Memo(Vec<Seen>);

impl Memo {
    fn new(keys: usize) -> Memo {
        Memo(vec![Seen::Unknown; keys])
    }

    fn reset(&mut self) {
        self.0.fill(Seen::Unknown);
    }

    fn recall(&self, key: usize, from: usize) -> Option<Option<(usize, usize)>> {
        match self.0[key] {
            Seen::Absent => Some(None),
            Seen::At(s, e) if s >= from => Some(Some((s, e))),
            _ => None,
        }
    }

    fn keep(&mut self, key: usize, found: Option<(usize, usize)>) {
        self.0[key] = found.map_or(Seen::Absent, |(s, e)| Seen::At(s, e));
    }
}

/// Literal keys, case-sensitive or compared per Unicode scalar after lowercasing.
pub struct Literal {
    finders: Vec<memmem::Finder<'static>>,
    fold: bool,
    memo: Memo,
    folded: Folded,
}

#[derive(Default)]
struct Folded {
    ready: bool,
    text: String,
    /// `(original offset, folded offset)` at the start of every scalar and at the end.
    bounds: Vec<(usize, usize)>,
}

fn lower(text: &str) -> String {
    text.chars().flat_map(char::to_lowercase).collect()
}

impl Literal {
    pub fn new(keys: &[String], match_case: bool) -> Literal {
        let finders = keys
            .iter()
            .map(|key| {
                let key = if match_case { key.clone() } else { lower(key) };
                memmem::Finder::new(key.as_bytes()).into_owned()
            })
            .collect();
        Literal {
            finders,
            fold: !match_case,
            memo: Memo::new(keys.len()),
            folded: Folded::default(),
        }
    }

    fn fold(&mut self, text: &str) {
        let f = &mut self.folded;
        if f.ready {
            return;
        }
        f.text.clear();
        f.bounds.clear();
        for (at, c) in text.char_indices() {
            f.bounds.push((at, f.text.len()));
            f.text.extend(c.to_lowercase());
        }
        f.bounds.push((text.len(), f.text.len()));
        f.ready = true;
    }

    fn find_folded(&mut self, key: usize, text: &str, from: usize) -> Option<(usize, usize)> {
        self.fold(text);
        let f = &self.folded;
        let finder = &self.finders[key];
        let width = finder.needle().len();
        let by_original = |at: usize| f.bounds.binary_search_by_key(&at, |b| b.0).ok();
        let by_folded = |at: usize| {
            f.bounds
                .binary_search_by(|b| b.1.cmp(&at))
                .ok()
                .map(|i| f.bounds[i].0)
        };
        let mut at = by_original(from).map_or(f.text.len(), |i| f.bounds[i].1);
        loop {
            let found = at + finder.find(&f.text.as_bytes()[at..])?;
            // Boundaries inside a lowercase expansion are not boundaries of the original.
            match (by_folded(found), by_folded(found + width)) {
                (Some(start), Some(end)) => return Some((start, end)),
                _ => at = found + 1,
            }
        }
    }
}

impl Matcher for Literal {
    type Error = std::convert::Infallible;

    fn keys(&self) -> usize {
        self.finders.len()
    }

    fn reset(&mut self) {
        self.memo.reset();
        self.folded.ready = false;
    }

    fn find(
        &mut self,
        key: usize,
        text: &str,
        from: usize,
    ) -> Result<Option<(usize, usize)>, Self::Error> {
        if let Some(seen) = self.memo.recall(key, from) {
            return Ok(seen);
        }
        let found = if self.fold {
            self.find_folded(key, text, from)
        } else {
            let width = self.finders[key].needle().len();
            self.finders[key]
                .find(&text.as_bytes()[from..])
                .map(|at| (from + at, from + at + width))
        };
        self.memo.keep(key, found);
        Ok(found)
    }
}

/// Remembers the leftmost matches of a matcher whose answers do not depend on `from` beyond a
/// lower bound.
pub struct Cached<M> {
    pub inner: M,
    memo: Memo,
}

impl<M: Matcher> Cached<M> {
    pub fn new(inner: M) -> Cached<M> {
        let keys = inner.keys();
        Cached {
            inner,
            memo: Memo::new(keys),
        }
    }
}

impl<M: Matcher> Matcher for Cached<M> {
    type Error = M::Error;

    fn keys(&self) -> usize {
        self.inner.keys()
    }

    fn reset(&mut self) {
        self.memo.reset();
        self.inner.reset();
    }

    fn find(
        &mut self,
        key: usize,
        text: &str,
        from: usize,
    ) -> Result<Option<(usize, usize)>, Self::Error> {
        if let Some(seen) = self.memo.recall(key, from) {
            return Ok(seen);
        }
        let found = self.inner.find(key, text, from)?;
        self.memo.keep(key, found);
        Ok(found)
    }
}

// ------------------------------------------------------------------------------ package access

pub(super) struct RelRow {
    pub rid: String,
    pub reltype: String,
    target: String,
    external: bool,
}

pub(super) struct Reader<'r, 'a> {
    pub archive: &'r ZipArchive<'a>,
}

impl Reader<'_, '_> {
    pub fn index(&self, partname: &PackUri) -> Option<usize> {
        self.archive.index_of(partname.membername())
    }

    pub fn tree(&self, index: usize) -> Result<Document, FastError> {
        Ok(Document::parse_part(&self.archive.read(index)?)?)
    }

    pub fn member(&self, name: &str) -> Result<usize, FastError> {
        self.archive
            .index_of(name)
            .ok_or_else(|| invalid(format!("the package has no member {name}")))
    }

    pub fn rels(&self, owner: &PackUri) -> Result<Vec<RelRow>, FastError> {
        let uri = owner.rels_uri();
        let Some(index) = self.archive.index_of(uri.membername()) else {
            return Ok(Vec::new());
        };
        let doc = self.tree(index)?;
        let root = doc.root();
        let rels = QName::from_parts(Some(REL_NS), "Relationships");
        let rel = QName::from_parts(Some(REL_NS), "Relationship");
        if doc.name(root)? != rels {
            return Err(invalid(format!(
                "{} is not a relationships part",
                uri.as_str()
            )));
        }
        let attr = |el, name: &str| -> Result<String, FastError> {
            doc.attr(el, &QName::from_parts(None, name))?
                .map(str::to_owned)
                .ok_or_else(|| invalid(format!("a relationship in {} has no {name}", uri.as_str())))
        };
        let mut rows = Vec::new();
        for el in doc.children(root)? {
            if doc.kind(el)? != NodeKind::Element || doc.name(el)? != rel {
                continue;
            }
            let mode = doc.attr(el, &QName::from_parts(None, "TargetMode"))?;
            rows.push(RelRow {
                rid: attr(el, "Id")?,
                reltype: attr(el, "Type")?,
                target: attr(el, "Target")?,
                external: mode == Some("External"),
            });
        }
        Ok(rows)
    }

    pub fn resolve(&self, owner: &PackUri, row: &RelRow) -> Result<PackUri, FastError> {
        if row.external {
            return Err(invalid(format!(
                "relationship {} of {} is external",
                row.rid,
                owner.as_str()
            )));
        }
        Ok(PackUri::from_rel_ref(owner.baseURI(), &row.target)?)
    }
}

/// The relationship of `reltype` of `owner`, which must be the only one.
fn only_rel<'a>(
    owner: &PackUri,
    rows: &'a [RelRow],
    reltype: &str,
) -> Result<Option<&'a RelRow>, FastError> {
    let mut found = rows.iter().filter(|r| r.reltype == reltype);
    let first = found.next();
    if found.next().is_some() {
        return Err(invalid(format!(
            "{} holds several relationships of type {reltype}",
            owner.as_str()
        )));
    }
    Ok(first)
}

pub(super) struct SlideRef {
    pub index: i64,
    pub slide_id: i64,
    pub partname: PackUri,
    pub member: usize,
    pub notes: Option<(PackUri, usize)>,
}

/// The main part named by the package relationships, checked to be a presentation.
pub(super) fn main_part(reader: &Reader<'_, '_>) -> Result<PackUri, FastError> {
    let package = PackUri::package();
    let rows = reader.rels(&package)?;
    let Some(row) = only_rel(&package, &rows, rt::OFFICE_DOCUMENT)? else {
        return Err(invalid(format!(
            "no relationship of type {} in the package",
            rt::OFFICE_DOCUMENT
        )));
    };
    let main = reader.resolve(&package, row)?;
    if reader.index(&main).is_none() {
        return Err(invalid(format!(
            "the main part {} is missing",
            main.as_str()
        )));
    }
    let types = reader.member(CONTENT_TYPES)?;
    let map = ContentTypeMap::from_xml(&reader.archive.read(types)?)?;
    let content_type = map.get(&main)?;
    if !is_pptx_main(content_type) {
        return Err(invalid(format!(
            "package is not a PowerPoint file, content type is '{content_type}'"
        )));
    }
    Ok(main)
}

/// The slides of `p:sldIdLst` in stored order, each with its notes part.
pub(super) fn slides(reader: &Reader<'_, '_>, q: &Q) -> Result<Vec<SlideRef>, FastError> {
    let main = main_part(reader)?;
    let main_index = reader.index(&main).expect("main_part checked it");
    let doc = reader.tree(main_index)?;
    let rows = reader.rels(&main)?;
    let Some(list) = doc.first_child_named(doc.root(), &q.sld_id_lst)? else {
        return Ok(Vec::new());
    };
    let mut out: Vec<SlideRef> = Vec::new();
    for entry in doc.children(list)? {
        if doc.kind(entry)? != NodeKind::Element || doc.name(entry)? != q.sld_id {
            continue;
        }
        let index = out.len() as i64;
        let rid = doc.attr(entry, &q.r_id)?.unwrap_or_default();
        let row = rows
            .iter()
            .find(|r| r.rid == rid)
            .ok_or_else(|| invalid(format!("slide list entry {rid:?} has no slide part")))?;
        let partname = reader.resolve(&main, row)?;
        let member = reader
            .index(&partname)
            .ok_or_else(|| invalid(format!("slide {} is missing", partname.as_str())))?;
        if out.iter().any(|s| s.partname == partname) {
            return Err(invalid(format!(
                "slide {} is listed more than once",
                partname.as_str()
            )));
        }
        let slide_id = doc
            .attr(entry, &q.id)?
            .and_then(parse_int)
            .and_then(|n| match n {
                PyInt::Small(v) => i64::try_from(v).ok(),
                _ => None,
            })
            .unwrap_or(0);
        let slide_rows = reader.rels(&partname)?;
        let notes = match only_rel(&partname, &slide_rows, rt::NOTES_SLIDE)? {
            None => None,
            Some(row) => {
                let notes = reader.resolve(&partname, row)?;
                let at = reader
                    .index(&notes)
                    .ok_or_else(|| invalid(format!("notes slide {} is missing", notes.as_str())))?;
                if out
                    .iter()
                    .any(|s| s.notes.as_ref().is_some_and(|n| n.0 == notes))
                {
                    return Err(invalid(format!(
                        "notes slide {} belongs to several slides",
                        notes.as_str()
                    )));
                }
                Some((notes, at))
            }
        };
        out.push(SlideRef {
            index,
            slide_id,
            partname,
            member,
            notes,
        });
    }
    Ok(out)
}

// ------------------------------------------------------------------------------ the walk

pub(super) type Visit<'v, E> = dyn FnMut(&[u32], NodeId) -> Result<(), EditError<E>> + 'v;

pub(super) struct Walk<'d> {
    pub doc: &'d Document,
    pub q: &'d Q,
}

pub(super) fn is_true(value: Option<&str>) -> bool {
    value.and_then(xsd_bool) == Some(true)
}

impl Walk<'_> {
    pub fn element(&self, n: NodeId) -> Result<bool, FastError> {
        Ok(self.doc.kind(n)? == NodeKind::Element)
    }

    pub fn is_shape(&self, n: NodeId) -> Result<bool, FastError> {
        let name = self.doc.name(n)?;
        let q = self.q;
        Ok(name == q.sp
            || name == q.grp_sp
            || name == q.graphic_frame
            || name == q.cxn_sp
            || name == q.pic
            || name == q.content_part)
    }

    /// The paragraphs of a text body, each with `path` extended by its index.
    fn body<E>(
        &self,
        body: NodeId,
        path: &mut Vec<u32>,
        visit: &mut Visit<'_, E>,
    ) -> Result<(), EditError<E>> {
        let mut index = 0u32;
        for p in self.doc.children(body)? {
            if !self.element(p)? || self.doc.name(p)? != self.q.a_p {
                continue;
            }
            path.push(index);
            let done = visit(path, p);
            path.pop();
            done?;
            index += 1;
        }
        Ok(())
    }

    fn table<E>(
        &self,
        tbl: NodeId,
        path: &mut Vec<u32>,
        visit: &mut Visit<'_, E>,
    ) -> Result<(), EditError<E>> {
        let (doc, q) = (self.doc, self.q);
        let mut row = 0u32;
        for tr in doc.children(tbl)? {
            if !self.element(tr)? || doc.name(tr)? != q.tr {
                continue;
            }
            let mut col = 0u32;
            for tc in doc.children(tr)? {
                if !self.element(tc)? || doc.name(tc)? != q.tc {
                    continue;
                }
                let spanned =
                    is_true(doc.attr(tc, &q.h_merge)?) || is_true(doc.attr(tc, &q.v_merge)?);
                if !spanned && let Some(body) = doc.first_child_named(tc, &q.a_tx_body)? {
                    path.push(row);
                    path.push(col);
                    let done = self.body(body, path, visit);
                    path.truncate(path.len() - 2);
                    done?;
                }
                col += 1;
            }
            row += 1;
        }
        Ok(())
    }

    /// The shapes below `parent`, in the order of the read API.
    fn shapes<E>(
        &self,
        parent: NodeId,
        path: &mut Vec<u32>,
        groups: usize,
        visit: &mut Visit<'_, E>,
    ) -> Result<(), EditError<E>> {
        let (doc, q) = (self.doc, self.q);
        let mut index = 0u32;
        for shape in doc.children(parent)? {
            if !self.element(shape)? || !self.is_shape(shape)? {
                continue;
            }
            path.push(index);
            index += 1;
            let name = doc.name(shape)?;
            let done = if name == q.sp {
                match doc.first_child_named(shape, &q.tx_body)? {
                    Some(body) => self.body(body, path, visit),
                    None => Ok(()),
                }
            } else if name == q.graphic_frame {
                match self.table_of(shape)? {
                    Some(tbl) => self.table(tbl, path, visit),
                    None => Ok(()),
                }
            } else if name == q.grp_sp {
                if groups >= MAX_GROUP_DEPTH {
                    Err(
                        FastError::Budget(format!("more than {MAX_GROUP_DEPTH} nested groups"))
                            .into(),
                    )
                } else {
                    self.shapes(shape, path, groups + 1, visit)
                }
            } else {
                Ok(())
            };
            path.pop();
            done?;
        }
        Ok(())
    }

    pub fn table_of(&self, frame: NodeId) -> Result<Option<NodeId>, FastError> {
        let (doc, q) = (self.doc, self.q);
        let Some(graphic) = doc.first_child_named(frame, &q.graphic)? else {
            return Ok(None);
        };
        let Some(data) = doc.first_child_named(graphic, &q.graphic_data)? else {
            return Ok(None);
        };
        Ok(doc.first_child_named(data, &q.tbl)?)
    }

    /// The paragraphs of a slide.
    fn slide<E>(&self, visit: &mut Visit<'_, E>) -> Result<(), EditError<E>> {
        let (doc, q) = (self.doc, self.q);
        let Some(c_sld) = doc.first_child_named(doc.root(), &q.c_sld)? else {
            return Ok(());
        };
        let Some(tree) = doc.first_child_named(c_sld, &q.sp_tree)? else {
            return Ok(());
        };
        self.shapes(tree, &mut Vec::new(), 0, visit)
    }

    /// The paragraphs of the first body placeholder of a notes slide.
    pub fn notes<E>(&self, visit: &mut Visit<'_, E>) -> Result<(), EditError<E>> {
        let (doc, q) = (self.doc, self.q);
        let Some(c_sld) = doc.first_child_named(doc.root(), &q.c_sld)? else {
            return Ok(());
        };
        let Some(tree) = doc.first_child_named(c_sld, &q.sp_tree)? else {
            return Ok(());
        };
        let mut index = 0u32;
        for shape in doc.children(tree)? {
            if !self.element(shape)? || !self.is_shape(shape)? {
                continue;
            }
            let here = index;
            index += 1;
            if !self.is_body_placeholder(shape)? {
                continue;
            }
            if doc.name(shape)? == q.sp
                && let Some(body) = doc.first_child_named(shape, &q.tx_body)?
            {
                return self.body(body, &mut vec![here], visit);
            }
            return Ok(());
        }
        Ok(())
    }

    pub fn is_body_placeholder(&self, shape: NodeId) -> Result<bool, FastError> {
        let (doc, q) = (self.doc, self.q);
        for first in doc.children(shape)? {
            if !self.element(first)? {
                continue;
            }
            for nv in doc.children(first)? {
                if self.element(nv)?
                    && doc.name(nv)? == q.nv_pr
                    && let Some(ph) = doc.first_child_named(nv, &q.ph)?
                {
                    return Ok(doc.attr(ph, &q.ty)? == Some("body"));
                }
            }
            break;
        }
        Ok(false)
    }
}

// ------------------------------------------------------------------------------ the edit

/// A match: start, end and the index of its key.
type Found = (usize, usize, usize);

pub(super) struct Run<'d> {
    pub t: Option<NodeId>,
    pub text: &'d str,
}

struct Planner<'m, M> {
    matcher: &'m mut M,
    /// The replacement of each key as given.
    replacements: &'m [String],
    /// How many bytes each replacement takes once stored.
    stored: &'m [usize],
    held: usize,
    joined: String,
}

impl<M: Matcher> Planner<'_, M> {
    /// The matches of `text` that change it, left to right.
    fn matches(&mut self, text: &str) -> Result<Vec<Found>, EditError<M::Error>> {
        self.matcher.reset();
        let mut out = Vec::new();
        let mut cursor = 0;
        loop {
            let mut best: Option<Found> = None;
            for key in 0..self.matcher.keys() {
                let found = self
                    .matcher
                    .find(key, text, cursor)
                    .map_err(EditError::Matcher)?;
                if let Some((s, e)) = found
                    && best.is_none_or(|b| s < b.0)
                {
                    best = Some((s, e, key));
                }
            }
            let Some((s, e, key)) = best else {
                return Ok(out);
            };
            if s == e {
                return Err(EditError::ZeroWidth);
            }
            if text[s..e] != self.replacements[key] {
                out.push((s, e, key));
            }
            cursor = e;
        }
    }

    /// The edits of one run of consecutive `a:r`, as new text for their `a:t`.
    fn segment(
        &mut self,
        runs: &mut Vec<Run<'_>>,
        edits: &mut Vec<(NodeId, String)>,
    ) -> Result<usize, EditError<M::Error>> {
        if runs.is_empty() {
            return Ok(0);
        }
        let mut joined = std::mem::take(&mut self.joined);
        joined.clear();
        for run in runs.iter() {
            joined.push_str(run.text);
        }
        let found = self.matches(&joined);
        let outcome = found.and_then(|found| self.apply(runs, &joined, &found, edits));
        self.joined = joined;
        runs.clear();
        outcome
    }

    fn apply(
        &mut self,
        runs: &[Run<'_>],
        text: &str,
        found: &[Found],
        edits: &mut Vec<(NodeId, String)>,
    ) -> Result<usize, EditError<M::Error>> {
        if found.is_empty() {
            return Ok(0);
        }
        let mut grown = text.len();
        for &(s, e, key) in found {
            grown = grown.saturating_add(self.stored[key]).saturating_sub(e - s);
        }
        self.held = self.held.saturating_add(grown);
        if self.held > MAX_ARCHIVE_BYTES {
            return Err(FastError::Budget(format!(
                "the edited text is over the {MAX_ARCHIVE_BYTES} byte limit"
            ))
            .into());
        }
        let mut ends = Vec::with_capacity(runs.len());
        let mut at = 0;
        for run in runs {
            at += run.text.len();
            ends.push(at);
        }
        let mut spread = Spread {
            text,
            ends,
            finals: vec![String::new(); runs.len()],
            run: 0,
        };
        let mut cursor = 0;
        for &(s, e, key) in found {
            spread.copy(cursor, s);
            spread.put(s, &self.replacements[key]);
            cursor = e;
        }
        spread.copy(cursor, text.len());
        let before = edits.len();
        for (run, text) in runs.iter().zip(spread.finals) {
            if let Some(t) = run.t
                && text != run.text
            {
                edits.push((t, escape_ctrl_chars(&text)));
            }
        }
        Ok(if edits.len() > before { found.len() } else { 0 })
    }
}

/// The text of a segment dealt back out to its runs.
pub(super) struct Spread<'t> {
    pub text: &'t str,
    pub ends: Vec<usize>,
    pub finals: Vec<String>,
    pub run: usize,
}

impl Spread<'_> {
    /// Keep `text[from..to]` in the runs it came from.
    pub fn copy(&mut self, from: usize, to: usize) {
        let mut pos = from;
        while pos < to {
            while self.ends[self.run] <= pos {
                self.run += 1;
            }
            let take = to.min(self.ends[self.run]);
            self.finals[self.run].push_str(&self.text[pos..take]);
            pos = take;
        }
    }

    /// Put `with` in the run that holds byte `at`.
    pub fn put(&mut self, at: usize, with: &str) {
        while self.ends[self.run] <= at {
            self.run += 1;
        }
        self.finals[self.run].push_str(with);
    }
}

/// The leading `a:t` text of a run: what the read API calls its text.
pub(super) fn run_of<'d>(doc: &'d Document, q: &Q, r: NodeId) -> Result<Run<'d>, FastError> {
    let t = doc.first_child_named(r, &q.a_t)?;
    let text = match t {
        Some(t) => doc.text(t)?.unwrap_or(""),
        None => "",
    };
    Ok(Run { t, text })
}

/// Edit the paragraph `p`: each stretch of consecutive regular runs is matched as one text.
fn paragraph<M: Matcher>(
    planner: &mut Planner<'_, M>,
    doc: &Document,
    q: &Q,
    p: NodeId,
    edits: &mut Vec<(NodeId, String)>,
) -> Result<usize, EditError<M::Error>> {
    let mut runs = Vec::new();
    let mut count = 0;
    for child in doc.children(p)? {
        if doc.kind(child)? != NodeKind::Element {
            continue;
        }
        if doc.name(child)? == q.a_r {
            runs.push(run_of(doc, q, child)?);
        } else {
            count += planner.segment(&mut runs, edits)?;
        }
    }
    Ok(count + planner.segment(&mut runs, edits)?)
}

/// What is wanted of `replace_text` beyond the matcher.
pub struct Request<'a> {
    pub scope: Scope,
    /// The replacement of every key, as given.
    pub replacements: &'a [String],
}

/// Find every edit. Nothing is written.
pub fn plan_replace<M: Matcher>(
    archive: &ZipArchive<'_>,
    request: &Request<'_>,
    matcher: &mut M,
) -> Result<Plan, EditError<M::Error>> {
    let reader = Reader { archive };
    let q = Q::new();
    let stored: Vec<usize> = request
        .replacements
        .iter()
        .map(|r| escape_ctrl_chars(r).len())
        .collect();
    let slides = slides(&reader, &q)?;
    let mut plan = Plan::default();
    plan.report.per_slide_counts = vec![0; slides.len()];
    let mut planner = Planner {
        matcher,
        replacements: request.replacements,
        stored: &stored,
        held: 0,
        joined: String::new(),
    };
    for slide in &slides {
        let mut parts = Vec::with_capacity(2);
        if request.scope != Scope::Notes {
            parts.push((slide.member, &slide.partname, false));
        }
        if request.scope != Scope::Slides
            && let Some((name, member)) = &slide.notes
        {
            parts.push((*member, name, true));
        }
        for (member, partname, notes) in parts {
            let mut doc = reader.tree(member)?;
            let mut edits = Vec::new();
            let mut touched = Vec::new();
            let mut replaced = 0;
            {
                let walk = Walk { doc: &doc, q: &q };
                let mut visit = |path: &[u32], p: NodeId| -> Result<(), EditError<M::Error>> {
                    let n = paragraph(&mut planner, &doc, &q, p, &mut edits)?;
                    if n > 0 {
                        replaced += n;
                        touched.push(path.to_vec());
                    }
                    Ok(())
                };
                if notes {
                    walk.notes(&mut visit)?;
                } else {
                    walk.slide(&mut visit)?;
                }
            }
            if edits.is_empty() {
                continue;
            }
            for (t, text) in edits {
                doc.set_text(t, Some(&text))?;
            }
            let bytes = doc.to_bytes();
            plan.report.replacements += replaced;
            plan.report.per_slide_counts[slide.index as usize] += replaced;
            for path in touched {
                plan.report.addresses.push(Address {
                    slide_index: slide.index,
                    slide_id: slide.slide_id,
                    partname: partname.as_str().to_owned(),
                    path,
                });
            }
            plan.replaced.push((member, bytes));
        }
    }
    plan.replaced.sort_by_key(|r| r.0);
    Ok(plan)
}

/// Write the whole archive with the members of `plan` replaced or appended.
pub fn write_plan<W: Write>(
    archive: &ZipArchive<'_>,
    plan: &Plan,
    sink: W,
) -> crate::error::Result<W> {
    let mut members = Vec::with_capacity(archive.entries().len() + plan.appended.len());
    for (index, entry) in archive.entries().iter().enumerate() {
        let changed = plan
            .replaced
            .binary_search_by(|r| r.0.cmp(&index))
            .ok()
            .map(|i| &plan.replaced[i].1);
        members.push(match changed {
            Some(bytes) => WriteMember::Deflate {
                name: &entry.name,
                bytes,
            },
            None => WriteMember::Copy {
                archive,
                index,
                name: &entry.name,
            },
        });
    }
    for (name, bytes) in &plan.appended {
        members.push(WriteMember::Deflate { name, bytes });
    }
    write(sink, &members)
}
