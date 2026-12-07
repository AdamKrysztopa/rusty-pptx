//! `fill_template`: text substitutions, repeated table rows and chart replacement in one pass
//! over the slides and notes of a deck. Only the parts that change are re-serialised; every
//! other member goes through the ZIP passthrough writer.

use std::collections::HashMap;
use std::fmt;

use super::budget::{MAX_ARCHIVE_BYTES, MAX_GROUP_DEPTH};
use super::ctx::FastError;
use super::edit::{self, Plan, Reader, Run, SlideRef, Spread, Walk, invalid, is_true, run_of};
use super::names::Q;
use crate::error::Error;
use crate::opc::packuri::PackUri;
use crate::opc::zipio::ZipArchive;
use crate::qn;
use crate::text::escape_ctrl_chars;
use crate::xml::{Document, NodeId, NodeKind, QName};

mod chart;
pub mod syntax;

pub use chart::{ChartData, ChartSeries, Num};
use syntax::{Marker, Piece};

/// Rows one fill may clone, and nodes those clones may add.
pub const MAX_CLONED_ROWS: usize = 100_000;
pub const MAX_CLONED_NODES: usize = 4_000_000;

/// The largest `cy` of a graphic frame (`ST_PositiveCoordinate`).
const MAX_FRAME_HEIGHT: u64 = 27_273_042_316_900;

/// What a token with no entry in the data does.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Missing {
    Error,
    Keep,
    Empty,
}

/// A text field of one record of a repeat.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Field {
    Text(String),
    /// A value that is not a `str`; naming its kind, it fails where it is used.
    Other(String),
}

pub type Record = HashMap<String, Field>;

#[derive(Clone, Debug)]
pub enum Value {
    Text(String),
    Rows(Vec<Record>),
    Chart(ChartData),
    Other(String),
}

pub type Data = HashMap<String, Value>;

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct FillReport {
    pub replacements: usize,
    pub row_templates_expanded: usize,
    pub rows_inserted: usize,
    pub charts_updated: usize,
    pub missing_keys: Vec<String>,
    /// Partnames with their leading `/`, in the order of the source archive.
    pub changed_parts: Vec<String>,
}

#[derive(Debug)]
pub enum TemplateError {
    /// A key the data lacks, under `missing="error"`.
    Missing {
        key: String,
        location: String,
    },
    Type(String),
    Value(String),
    Fast(FastError),
}

impl From<FastError> for TemplateError {
    fn from(e: FastError) -> Self {
        TemplateError::Fast(e)
    }
}

impl From<Error> for TemplateError {
    fn from(e: Error) -> Self {
        TemplateError::Fast(FastError::Core(e))
    }
}

impl fmt::Display for TemplateError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            TemplateError::Missing { key, location } => {
                write!(f, "{key:?} is missing at {location}")
            }
            TemplateError::Type(m) | TemplateError::Value(m) => f.write_str(m),
            TemplateError::Fast(e) => e.fmt(f),
        }
    }
}

fn bad(message: impl Into<String>) -> TemplateError {
    TemplateError::Fast(invalid(message))
}

fn budget(message: impl Into<String>) -> TemplateError {
    TemplateError::Fast(FastError::Budget(message.into()))
}

/// Where a token is, for an error.
#[derive(Clone, Copy)]
struct Loc<'a> {
    part: &'a str,
    path: &'a [u32],
}

impl fmt::Display for Loc<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} {:?}", self.part, self.path)
    }
}

struct Names {
    nv_graphic_frame_pr: QName,
    ext_lst: QName,
}

/// A chart frame that names data and has it.
struct Job<'d> {
    slide: PackUri,
    rid: String,
    data: &'d ChartData,
    location: String,
}

/// One thing a slide holds, in document order.
enum Item {
    Para(Vec<u32>, NodeId),
    Table {
        path: Vec<u32>,
        frame: NodeId,
        tbl: NodeId,
    },
    Chart {
        path: Vec<u32>,
        rid: String,
        key: Option<String>,
    },
}

struct Fill<'d> {
    data: &'d Data,
    missing: Missing,
    report: FillReport,
    held: usize,
    rows: usize,
    nodes: usize,
    q: Q,
    names: Names,
    jobs: Vec<Job<'d>>,
    /// Something of the part in hand changed.
    dirty: bool,
    /// Chart frames per slide relationship, over every frame, bound or not.
    frames: HashMap<(String, String), usize>,
}

enum Found<'d> {
    Text(&'d str),
    Skip,
}

fn stored_len(text: &str) -> usize {
    text.len()
        + 6 * text
            .bytes()
            .filter(|b| matches!(b, 0x00..=0x08 | 0x0B..=0x1F))
            .count()
}

impl<'d> Fill<'d> {
    fn note_missing(&mut self, key: &str) {
        if !self.report.missing_keys.iter().any(|k| k == key) {
            self.report.missing_keys.push(key.to_owned());
        }
    }

    /// What an absent key does.
    fn absent(&mut self, key: &str, at: &Loc<'_>) -> Result<Found<'d>, TemplateError> {
        match self.missing {
            Missing::Error => Err(TemplateError::Missing {
                key: key.to_owned(),
                location: at.to_string(),
            }),
            Missing::Keep => {
                self.note_missing(key);
                Ok(Found::Skip)
            }
            Missing::Empty => {
                self.note_missing(key);
                Ok(Found::Text(""))
            }
        }
    }

    fn scalar(
        &mut self,
        key: &str,
        record: Option<&'d Record>,
        at: &Loc<'_>,
    ) -> Result<Found<'d>, TemplateError> {
        if let Some(field) = record.and_then(|r| r.get(key)) {
            return match field {
                Field::Text(t) => Ok(Found::Text(t)),
                Field::Other(kind) => Err(TemplateError::Type(format!(
                    "the record value for {key:?} must be a str, got {kind} (at {at})"
                ))),
            };
        }
        let data: &'d Data = self.data;
        match data.get(key) {
            Some(Value::Text(t)) => Ok(Found::Text(t)),
            Some(Value::Rows(_)) => Err(wrong(key, "a str", "a list of records", at)),
            Some(Value::Chart(_)) => Err(wrong(key, "a str", "chart data", at)),
            Some(Value::Other(kind)) => Err(wrong(key, "a str", kind, at)),
            None => self.absent(key, at),
        }
    }

    /// The edits one stretch of consecutive runs needs.
    fn segment(
        &mut self,
        runs: &mut Vec<Run<'_>>,
        record: Option<&'d Record>,
        at: &Loc<'_>,
        edits: &mut Vec<(NodeId, String)>,
    ) -> Result<(), TemplateError> {
        if runs.is_empty() {
            return Ok(());
        }
        let mut joined = String::new();
        for run in runs.iter() {
            joined.push_str(run.text);
        }
        if !syntax::has_token(&joined) {
            runs.clear();
            return Ok(());
        }
        let mut pieces = Vec::new();
        syntax::scan(&joined, &mut pieces);
        let mut found: Vec<(usize, usize, &str)> = Vec::with_capacity(pieces.len());
        let mut scalars = 0;
        for piece in pieces {
            match piece {
                Piece::Escape { start, end, text } => found.push((start, end, text)),
                Piece::Scalar { start, end, key } => {
                    if let Found::Text(value) = self.scalar(key, record, at)?
                        && joined[start..end] != *value
                    {
                        found.push((start, end, value));
                        scalars += 1;
                    }
                }
            }
        }
        if found.is_empty() {
            runs.clear();
            return Ok(());
        }
        let mut grown = joined.len();
        for &(s, e, value) in &found {
            grown = grown
                .saturating_add(stored_len(value))
                .saturating_sub(e - s);
        }
        self.held = self.held.saturating_add(grown);
        if self.held > MAX_ARCHIVE_BYTES {
            return Err(budget(format!(
                "the edited text is over the {MAX_ARCHIVE_BYTES} byte limit"
            )));
        }
        let mut ends = Vec::with_capacity(runs.len());
        let mut end = 0;
        for run in runs.iter() {
            end += run.text.len();
            ends.push(end);
        }
        let mut spread = Spread {
            text: &joined,
            ends,
            finals: vec![String::new(); runs.len()],
            run: 0,
        };
        let mut cursor = 0;
        for &(s, e, value) in &found {
            spread.copy(cursor, s);
            spread.put(s, value);
            cursor = e;
        }
        spread.copy(cursor, joined.len());
        let before = edits.len();
        for (run, text) in runs.iter().zip(spread.finals) {
            if let Some(t) = run.t
                && text != run.text
            {
                edits.push((t, escape_ctrl_chars(&text)));
            }
        }
        if edits.len() > before {
            self.report.replacements += scalars;
        }
        runs.clear();
        Ok(())
    }

    fn plan_paragraph(
        &mut self,
        doc: &Document,
        p: NodeId,
        record: Option<&'d Record>,
        at: &Loc<'_>,
    ) -> Result<Vec<(NodeId, String)>, TemplateError> {
        let mut edits = Vec::new();
        let mut runs = Vec::new();
        for child in doc.children(p)? {
            if doc.kind(child)? != NodeKind::Element {
                continue;
            }
            if doc.name(child)? == self.q.a_r {
                runs.push(run_of(doc, &self.q, child)?);
            } else {
                self.segment(&mut runs, record, at, &mut edits)?;
            }
        }
        self.segment(&mut runs, record, at, &mut edits)?;
        Ok(edits)
    }

    fn fill_paragraph(
        &mut self,
        doc: &mut Document,
        p: NodeId,
        record: Option<&'d Record>,
        at: &Loc<'_>,
    ) -> Result<bool, TemplateError> {
        let edits = self.plan_paragraph(doc, p, record, at)?;
        let changed = !edits.is_empty();
        for (t, text) in edits {
            doc.set_text(t, Some(&text))?;
        }
        self.dirty |= changed;
        Ok(changed)
    }

    // ------------------------------------------------------------------------ the walk

    fn collect_body(
        &self,
        doc: &Document,
        body: NodeId,
        path: &mut Vec<u32>,
        items: &mut Vec<Item>,
    ) -> Result<(), TemplateError> {
        let mut index = 0u32;
        for p in doc.children(body)? {
            if doc.kind(p)? != NodeKind::Element || doc.name(p)? != self.q.a_p {
                continue;
            }
            path.push(index);
            items.push(Item::Para(path.clone(), p));
            path.pop();
            index += 1;
        }
        Ok(())
    }

    fn chart_frame(
        &self,
        doc: &Document,
        frame: NodeId,
        path: &[u32],
    ) -> Result<Option<Item>, TemplateError> {
        let q = &self.q;
        let Some(graphic) = doc.first_child_named(frame, &q.graphic)? else {
            return Ok(None);
        };
        let Some(data) = doc.first_child_named(graphic, &q.graphic_data)? else {
            return Ok(None);
        };
        let Some(chart) = doc.first_child_named(data, &q.c_chart)? else {
            return Ok(None);
        };
        let Some(rid) = doc.attr(chart, &q.r_id)? else {
            return Ok(None);
        };
        let key = match doc.first_child_named(frame, &self.names.nv_graphic_frame_pr)? {
            Some(nv) => match doc.first_child_named(nv, &q.c_nv_pr)? {
                Some(c_nv) => doc
                    .attr(c_nv, &q.name)?
                    .and_then(syntax::marker)
                    .and_then(|(kind, key)| (kind == Marker::Chart).then(|| key.to_owned())),
                None => None,
            },
            None => None,
        };
        Ok(Some(Item::Chart {
            path: path.to_vec(),
            rid: rid.to_owned(),
            key,
        }))
    }

    fn collect_shapes(
        &self,
        walk: &Walk<'_>,
        parent: NodeId,
        path: &mut Vec<u32>,
        groups: usize,
        items: &mut Vec<Item>,
    ) -> Result<(), TemplateError> {
        let (doc, q) = (walk.doc, &self.q);
        let mut index = 0u32;
        for shape in doc.children(parent)? {
            if !walk.element(shape)? || !walk.is_shape(shape)? {
                continue;
            }
            path.push(index);
            index += 1;
            let name = doc.name(shape)?;
            let done = if name == q.sp {
                match doc.first_child_named(shape, &q.tx_body)? {
                    Some(body) => self.collect_body(doc, body, path, items),
                    None => Ok(()),
                }
            } else if name == q.graphic_frame {
                if let Some(tbl) = walk.table_of(shape)? {
                    items.push(Item::Table {
                        path: path.clone(),
                        frame: shape,
                        tbl,
                    });
                    Ok(())
                } else if let Some(item) = self.chart_frame(doc, shape, path)? {
                    items.push(item);
                    Ok(())
                } else {
                    Ok(())
                }
            } else if name == q.grp_sp {
                if groups >= MAX_GROUP_DEPTH {
                    Err(budget(format!("more than {MAX_GROUP_DEPTH} nested groups")))
                } else {
                    self.collect_shapes(walk, shape, path, groups + 1, items)
                }
            } else {
                Ok(())
            };
            path.pop();
            done?;
        }
        Ok(())
    }

    fn collect_slide(&self, doc: &Document) -> Result<Vec<Item>, TemplateError> {
        let q = &self.q;
        let mut items = Vec::new();
        let Some(c_sld) = doc.first_child_named(doc.root(), &q.c_sld)? else {
            return Ok(items);
        };
        let Some(tree) = doc.first_child_named(c_sld, &q.sp_tree)? else {
            return Ok(items);
        };
        let walk = Walk { doc, q };
        self.collect_shapes(&walk, tree, &mut Vec::new(), 0, &mut items)?;
        Ok(items)
    }

    fn collect_notes(&self, doc: &Document) -> Result<Vec<Item>, TemplateError> {
        let walk = Walk { doc, q: &self.q };
        let mut items = Vec::new();
        let mut visit =
            |path: &[u32], p: NodeId| -> Result<(), edit::EditError<std::convert::Infallible>> {
                items.push(Item::Para(path.to_vec(), p));
                Ok(())
            };
        match walk.notes(&mut visit) {
            Ok(()) => Ok(items),
            Err(edit::EditError::Fast(e)) => Err(e.into()),
            Err(_) => unreachable!("the visitor cannot fail"),
        }
    }

    // ------------------------------------------------------------------------ tables

    /// The first text paragraph of a row's first cell, when it is a repeat marker, with its key
    /// and the `a:t` of its runs.
    fn prototype(
        &self,
        doc: &Document,
        tr: NodeId,
    ) -> Result<Option<(String, Vec<NodeId>)>, TemplateError> {
        let q = &self.q;
        let mut first = None;
        for tc in doc.children(tr)? {
            if doc.kind(tc)? == NodeKind::Element && doc.name(tc)? == q.tc {
                first = Some(tc);
                break;
            }
        }
        let Some(tc) = first else { return Ok(None) };
        let Some(body) = doc.first_child_named(tc, &q.a_tx_body)? else {
            return Ok(None);
        };
        let Some(p) = doc.first_child_named(body, &q.a_p)? else {
            return Ok(None);
        };
        let mut text = String::new();
        let mut ts = Vec::new();
        for child in doc.children(p)? {
            if doc.kind(child)? != NodeKind::Element {
                continue;
            }
            let name = doc.name(child)?;
            if name == q.a_r {
                let run = run_of(doc, q, child)?;
                text.push_str(run.text);
                ts.extend(run.t);
            } else if name != q.p_pr && name != self.names_end_para() {
                return Ok(None);
            }
        }
        Ok(syntax::marker(&text)
            .filter(|(kind, _)| *kind == Marker::Repeat)
            .map(|(_, key)| (key.to_owned(), ts)))
    }

    fn names_end_para(&self) -> QName {
        qn!("a:endParaRPr")
    }

    fn check_prototype(
        &self,
        doc: &Document,
        tr: NodeId,
        count: usize,
        at: &Loc<'_>,
    ) -> Result<(), TemplateError> {
        let q = &self.q;
        let mut identities = doc.first_child_named(tr, &self.names.ext_lst)?.is_some();
        for tc in doc.children(tr)? {
            if doc.kind(tc)? != NodeKind::Element || doc.name(tc)? != q.tc {
                continue;
            }
            let span = |name: &QName| -> Result<bool, TemplateError> {
                Ok(doc
                    .attr(tc, name)?
                    .is_some_and(|v| v.parse::<u64>().map_or(true, |n| n > 1)))
            };
            if is_true(doc.attr(tc, &q.h_merge)?)
                || is_true(doc.attr(tc, &q.v_merge)?)
                || span(&q.grid_span)?
                || span(&q.row_span)?
            {
                return Err(bad(format!(
                    "the repeated row at {at} intersects merged cells"
                )));
            }
            identities |= doc.first_child_named(tc, &self.names.ext_lst)?.is_some();
        }
        if identities && count >= 2 {
            return Err(bad(format!(
                "the repeated row at {at} holds extension identities that clones would duplicate"
            )));
        }
        Ok(())
    }

    fn subtree_nodes(&self, doc: &Document, root: NodeId) -> Result<usize, TemplateError> {
        let mut stack = vec![root];
        let mut count = 0;
        while let Some(n) = stack.pop() {
            count += 1;
            stack.extend(doc.children(n)?);
        }
        Ok(count)
    }

    /// The paragraphs of the cells of `tr` that hold text of their own.
    fn row_paragraphs(&self, doc: &Document, tr: NodeId) -> Result<Vec<NodeId>, TemplateError> {
        let q = &self.q;
        let mut out = Vec::new();
        for tc in doc.children(tr)? {
            if doc.kind(tc)? != NodeKind::Element || doc.name(tc)? != q.tc {
                continue;
            }
            if is_true(doc.attr(tc, &q.h_merge)?) || is_true(doc.attr(tc, &q.v_merge)?) {
                continue;
            }
            if let Some(body) = doc.first_child_named(tc, &q.a_tx_body)? {
                for p in doc.children(body)? {
                    if doc.kind(p)? == NodeKind::Element && doc.name(p)? == q.a_p {
                        out.push(p);
                    }
                }
            }
        }
        Ok(out)
    }

    fn fill_row(
        &mut self,
        doc: &mut Document,
        tr: NodeId,
        record: Option<&'d Record>,
        at: &Loc<'_>,
    ) -> Result<(), TemplateError> {
        for p in self.row_paragraphs(doc, tr)? {
            self.fill_paragraph(doc, p, record, at)?;
        }
        Ok(())
    }

    fn expand(
        &mut self,
        doc: &mut Document,
        tr: NodeId,
        records: &'d [Record],
        at: &Loc<'_>,
    ) -> Result<(), TemplateError> {
        let count = records.len();
        self.check_prototype(doc, tr, count, at)?;
        self.rows = self.rows.saturating_add(count);
        if self.rows > MAX_CLONED_ROWS {
            return Err(budget(format!(
                "more than {MAX_CLONED_ROWS} rows would be cloned"
            )));
        }
        if count > 0 {
            let nodes = self.subtree_nodes(doc, tr)?;
            self.nodes = self.nodes.saturating_add(nodes.saturating_mul(count));
            if self.nodes > MAX_CLONED_NODES {
                return Err(budget(format!(
                    "more than {MAX_CLONED_NODES} nodes would be cloned"
                )));
            }
            let mut xml = Vec::new();
            doc.serialize_node(tr, &mut xml)?;
            self.held = self.held.saturating_add(xml.len().saturating_mul(count));
            if self.held > MAX_ARCHIVE_BYTES {
                return Err(budget(format!(
                    "the edited text is over the {MAX_ARCHIVE_BYTES} byte limit"
                )));
            }
        }
        let mut prev = tr;
        for record in records {
            let clone = doc.deep_copy(tr)?;
            if let Some((_, ts)) = self.prototype(doc, clone)? {
                for t in ts {
                    doc.set_text(t, Some(""))?;
                }
            }
            self.fill_row(doc, clone, Some(record), at)?;
            doc.add_next(prev, clone)?;
            prev = clone;
        }
        doc.remove(tr)?;
        self.dirty = true;
        self.report.row_templates_expanded += 1;
        self.report.rows_inserted += count;
        Ok(())
    }

    fn table(
        &mut self,
        doc: &mut Document,
        frame: NodeId,
        tbl: NodeId,
        part: &str,
        path: &[u32],
    ) -> Result<(), TemplateError> {
        let at = Loc { part, path };
        let mut rows = Vec::new();
        for n in doc.children(tbl)? {
            if doc.kind(n)? == NodeKind::Element && doc.name(n)? == self.q.tr {
                rows.push(n);
            }
        }
        let mut expanded = false;
        for tr in rows {
            let Some((key, _)) = self.prototype(doc, tr)? else {
                self.fill_row(doc, tr, None, &at)?;
                continue;
            };
            let data: &'d Data = self.data;
            match data.get(&key) {
                Some(Value::Rows(records)) => {
                    self.expand(doc, tr, records, &at)?;
                    expanded = true;
                }
                Some(Value::Text(_)) => return Err(wrong(&key, "a list of records", "a str", &at)),
                Some(Value::Chart(_)) => {
                    return Err(wrong(&key, "a list of records", "chart data", &at));
                }
                Some(Value::Other(kind)) => {
                    return Err(wrong(&key, "a list of records", kind, &at));
                }
                None => {
                    if let Found::Text(_) = self.absent(&key, &at)? {
                        self.expand(doc, tr, &[], &at)?;
                        expanded = true;
                    }
                }
            }
        }
        if expanded {
            self.resize(doc, frame, tbl, &at)?;
        }
        Ok(())
    }

    /// The table has a row left, and its frame is as high as the rows together.
    fn resize(
        &mut self,
        doc: &mut Document,
        frame: NodeId,
        tbl: NodeId,
        at: &Loc<'_>,
    ) -> Result<(), TemplateError> {
        let q = &self.q;
        let mut total: u64 = 0;
        let mut rows = 0usize;
        for tr in doc.children(tbl)? {
            if doc.kind(tr)? != NodeKind::Element || doc.name(tr)? != q.tr {
                continue;
            }
            rows += 1;
            let height = doc
                .attr(tr, &q.h)?
                .and_then(|h| h.parse::<u64>().ok())
                .ok_or_else(|| bad(format!("a row of the table at {at} has no height")))?;
            total = total
                .checked_add(height)
                .filter(|t| *t <= MAX_FRAME_HEIGHT)
                .ok_or_else(|| {
                    bad(format!(
                        "the table at {at} is over the largest frame height"
                    ))
                })?;
        }
        if rows == 0 {
            return Err(bad(format!("the table at {at} would be left with no row")));
        }
        let ext = doc
            .first_child_named(frame, &q.p_xfrm)?
            .map(|x| doc.first_child_named(x, &q.ext))
            .transpose()?
            .flatten()
            .ok_or_else(|| bad(format!("the table frame at {at} has no extent")))?;
        doc.set_attr(ext, q.cy.clone(), &total.to_string())?;
        Ok(())
    }

    // ------------------------------------------------------------------------ parts

    /// Count a chart frame and queue it when it names data; it is written once every frame of
    /// the deck is counted.
    fn bind_chart(
        &mut self,
        slide: &PackUri,
        rid: &str,
        key: Option<&str>,
        at: &Loc<'_>,
    ) -> Result<(), TemplateError> {
        *self
            .frames
            .entry((slide.as_str().to_owned(), rid.to_owned()))
            .or_default() += 1;
        let Some(key) = key else { return Ok(()) };
        let data: &'d Data = self.data;
        match data.get(key) {
            Some(Value::Chart(chart)) => self.jobs.push(Job {
                slide: slide.clone(),
                rid: rid.to_owned(),
                data: chart,
                location: at.to_string(),
            }),
            Some(Value::Text(_)) => return Err(wrong(key, "chart data", "a str", at)),
            Some(Value::Rows(_)) => {
                return Err(wrong(key, "chart data", "a list of records", at));
            }
            Some(Value::Other(kind)) => return Err(wrong(key, "chart data", kind, at)),
            None => {
                self.absent(key, at)?;
            }
        }
        Ok(())
    }

    /// Fill one slide or notes part; whether it changed.
    fn part(
        &mut self,
        doc: &mut Document,
        items: &[Item],
        slide: &PackUri,
        part: &str,
    ) -> Result<bool, TemplateError> {
        self.dirty = false;
        for item in items {
            match item {
                Item::Para(path, p) => {
                    let at = Loc { part, path };
                    self.fill_paragraph(doc, *p, None, &at)?;
                }
                Item::Table { path, frame, tbl } => self.table(doc, *frame, *tbl, part, path)?,
                Item::Chart { path, rid, key } => {
                    let at = Loc { part, path };
                    self.bind_chart(slide, rid, key.as_deref(), &at)?;
                }
            }
        }
        Ok(self.dirty)
    }
}

fn wrong(key: &str, want: &str, got: &str, at: &Loc<'_>) -> TemplateError {
    TemplateError::Type(format!(
        "the value of {key:?} must be {want}, got {got} (at {at})"
    ))
}

/// Find every edit. Nothing is written.
pub fn plan_fill(
    archive: &ZipArchive<'_>,
    data: &Data,
    missing: Missing,
) -> Result<(Plan, FillReport), TemplateError> {
    let reader = Reader { archive };
    let q = Q::new();
    let slides: Vec<SlideRef> = edit::slides(&reader, &q)?;
    let mut fill = Fill {
        data,
        missing,
        report: FillReport::default(),
        held: 0,
        rows: 0,
        nodes: 0,
        q,
        names: Names {
            nv_graphic_frame_pr: qn!("p:nvGraphicFramePr"),
            ext_lst: qn!("a:extLst"),
        },
        jobs: Vec::new(),
        dirty: false,
        frames: HashMap::new(),
    };
    let mut plan = Plan::default();
    let mut changed: Vec<(usize, String)> = Vec::new();
    for slide in &slides {
        let mut parts = vec![(slide.member, &slide.partname, false)];
        if let Some((name, member)) = &slide.notes {
            parts.push((*member, name, true));
        }
        for (member, partname, notes) in parts {
            let mut doc = reader.tree(member)?;
            let items = if notes {
                fill.collect_notes(&doc)?
            } else {
                fill.collect_slide(&doc)?
            };
            let part = partname.as_str();
            if fill.part(&mut doc, &items, &slide.partname, part)? {
                plan.replaced.push((member, doc.to_bytes()));
                changed.push((member, part.to_owned()));
            }
        }
    }
    chart::apply(&mut fill, &reader, &mut plan, &mut changed)?;
    plan.replaced.sort_by_key(|r| r.0);
    changed.sort_by_key(|c| c.0);
    fill.report.changed_parts = changed.into_iter().map(|c| c.1).collect();
    Ok((plan, fill.report))
}

#[cfg(test)]
mod tests;
