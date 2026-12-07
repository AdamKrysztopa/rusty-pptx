//! What changed between two parsed decks: slide additions, removals and moves; shape additions,
//! removals, geometry and name changes; and text edits in shapes and table cells.
//!
//! Identity across revisions is best effort: slides pair by stored id (or by index), shapes by
//! stored id and then by position. Everything here reads the plain models, so it never touches
//! Python.

use std::collections::HashMap;

use super::model::{DeckModel, ShapeModel, SlideModel, TextFrameModel};

/// How slides of the two decks pair up.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SlideMatch {
    /// By stored slide id; a repeated id pairs its occurrences in each deck's order.
    SlideId,
    /// By zero-based position; an unmatched tail is added or removed.
    Index,
}

/// Cells of the longest-common-subsequence table one text frame may use.
pub const FRAME_CELL_CAP: usize = 65_536;
/// Cells of those tables over one comparison.
pub const CALL_CELL_CAP: usize = 1_048_576;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SlideRef {
    pub index: i64,
    pub slide_id: i64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SlideMove {
    pub before: SlideRef,
    pub after: SlideRef,
}

/// `(slide_index, slide_id, path)` of a shape in its own deck.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Addr {
    pub slide_index: i64,
    pub slide_id: i64,
    pub path: Vec<u32>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Key {
    pub before: Option<Addr>,
    pub after: Option<Addr>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ChangeKind {
    Added,
    Removed,
    Modified,
}

impl ChangeKind {
    pub fn as_str(self) -> &'static str {
        match self {
            ChangeKind::Added => "added",
            ChangeKind::Removed => "removed",
            ChangeKind::Modified => "modified",
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum Value {
    None,
    Int(i64),
    Float(f64),
    Str(String),
}

#[derive(Clone, Debug, PartialEq)]
pub struct FieldChange {
    pub name: &'static str,
    pub before: Value,
    pub after: Value,
}

/// A half-open replacement in code point offsets of the two flattened frames.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TextSpan {
    pub before_start: usize,
    pub before_end: usize,
    pub after_start: usize,
    pub after_end: usize,
    pub before_text: String,
    pub after_text: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TextChange {
    /// `(row, column)` of a table cell; `None` is the shape's own frame.
    pub cell: Option<(usize, usize)>,
    pub before_present: bool,
    pub after_present: bool,
    pub coarse: bool,
    pub spans: Vec<TextSpan>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct ShapeChange {
    pub kind: ChangeKind,
    pub before_shape_id: Option<i64>,
    pub after_shape_id: Option<i64>,
    pub before_name: Option<String>,
    pub after_name: Option<String>,
    pub fields: Vec<FieldChange>,
    pub text_changes: Vec<TextChange>,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct DeckDiffModel {
    pub added_slides: Vec<SlideRef>,
    pub removed_slides: Vec<SlideRef>,
    pub moved_slides: Vec<SlideMove>,
    pub shape_changes: Vec<(Key, ShapeChange)>,
}

pub fn compare(a: &DeckModel, b: &DeckModel, by: SlideMatch) -> DeckDiffModel {
    let b_to_a = match_slides(&a.slides, &b.slides, by);
    let mut a_matched = vec![false; a.slides.len()];
    for at in b_to_a.iter().flatten() {
        a_matched[*at] = true;
    }
    let mut diff = DeckDiffModel::default();
    for (slide, matched) in b.slides.iter().zip(&b_to_a) {
        if matched.is_none() {
            diff.added_slides.push(slide_ref(slide));
        }
    }
    for (slide, matched) in a.slides.iter().zip(&a_matched) {
        if !matched {
            diff.removed_slides.push(slide_ref(slide));
        }
    }
    if by == SlideMatch::SlideId {
        diff.moved_slides = moves(&a.slides, &b.slides, &b_to_a);
    }
    let mut budget = CALL_CELL_CAP;
    for (slide_b, matched) in b.slides.iter().zip(&b_to_a) {
        let Some(at) = matched else { continue };
        let slide_a = &a.slides[*at];
        let mut walk = Walk {
            budget,
            out: &mut diff.shape_changes,
            before: Frame::new(slide_a),
            after: Frame::new(slide_b),
        };
        walk.siblings(&slide_a.shapes, &slide_b.shapes);
        budget = walk.budget;
    }
    diff
}

fn slide_ref(slide: &SlideModel) -> SlideRef {
    SlideRef {
        index: slide.index,
        slide_id: slide.slide_id,
    }
}

/// For each slide of `b`, the position in `a` it pairs with.
fn match_slides(a: &[SlideModel], b: &[SlideModel], by: SlideMatch) -> Vec<Option<usize>> {
    match by {
        SlideMatch::Index => (0..b.len()).map(|i| (i < a.len()).then_some(i)).collect(),
        SlideMatch::SlideId => {
            let mut queues: HashMap<i64, (Vec<usize>, usize)> = HashMap::new();
            for (at, slide) in a.iter().enumerate() {
                queues.entry(slide.slide_id).or_default().0.push(at);
            }
            b.iter()
                .map(|slide| {
                    let (found, cursor) = queues.get_mut(&slide.slide_id)?;
                    let at = found.get(*cursor).copied()?;
                    *cursor += 1;
                    Some(at)
                })
                .collect()
        }
    }
}

/// The matched slides that are not in one longest increasing run of `a` positions, in `b` order.
fn moves(a: &[SlideModel], b: &[SlideModel], b_to_a: &[Option<usize>]) -> Vec<SlideMove> {
    let matched: Vec<(usize, usize)> = b_to_a
        .iter()
        .enumerate()
        .filter_map(|(bi, at)| at.map(|ai| (bi, ai)))
        .collect();
    let mut tails: Vec<usize> = Vec::new();
    let mut previous = vec![usize::MAX; matched.len()];
    for (k, &(_, ai)) in matched.iter().enumerate() {
        let at = tails.partition_point(|&t| matched[t].1 < ai);
        if at > 0 {
            previous[k] = tails[at - 1];
        }
        if at == tails.len() {
            tails.push(k);
        } else {
            tails[at] = k;
        }
    }
    let mut kept = vec![false; matched.len()];
    let mut at = tails.last().copied().unwrap_or(usize::MAX);
    while at != usize::MAX {
        kept[at] = true;
        at = previous[at];
    }
    matched
        .iter()
        .zip(&kept)
        .filter(|(_, kept)| !**kept)
        .map(|(&(bi, ai), _)| SlideMove {
            before: slide_ref(&a[ai]),
            after: slide_ref(&b[bi]),
        })
        .collect()
}

struct Frame {
    slide_index: i64,
    slide_id: i64,
    path: Vec<u32>,
}

impl Frame {
    fn new(slide: &SlideModel) -> Frame {
        Frame {
            slide_index: slide.index,
            slide_id: slide.slide_id,
            path: Vec::new(),
        }
    }

    fn addr(&self) -> Addr {
        Addr {
            slide_index: self.slide_index,
            slide_id: self.slide_id,
            path: self.path.clone(),
        }
    }
}

struct Walk<'a> {
    budget: usize,
    out: &'a mut Vec<(Key, ShapeChange)>,
    before: Frame,
    after: Frame,
}

impl Walk<'_> {
    fn siblings(&mut self, a: &[ShapeModel], b: &[ShapeModel]) {
        let pairs = pair_siblings(a, b);
        let mut taken = vec![false; a.len()];
        for at in pairs.iter().flatten() {
            taken[*at] = true;
        }
        for (j, shape_b) in b.iter().enumerate() {
            self.after.path.push(j as u32);
            match pairs[j] {
                Some(i) => {
                    self.before.path.push(i as u32);
                    self.compare_shape(&a[i], shape_b);
                    self.siblings(&a[i].shapes, &shape_b.shapes);
                    self.before.path.pop();
                }
                None => self.out.push((
                    Key {
                        before: None,
                        after: Some(self.after.addr()),
                    },
                    ShapeChange {
                        kind: ChangeKind::Added,
                        before_shape_id: None,
                        after_shape_id: Some(shape_b.shape_id),
                        before_name: None,
                        after_name: Some(shape_b.name.clone()),
                        fields: Vec::new(),
                        text_changes: Vec::new(),
                    },
                )),
            }
            self.after.path.pop();
        }
        for (i, shape_a) in a.iter().enumerate() {
            if taken[i] {
                continue;
            }
            self.before.path.push(i as u32);
            self.out.push((
                Key {
                    before: Some(self.before.addr()),
                    after: None,
                },
                ShapeChange {
                    kind: ChangeKind::Removed,
                    before_shape_id: Some(shape_a.shape_id),
                    after_shape_id: None,
                    before_name: Some(shape_a.name.clone()),
                    after_name: None,
                    fields: Vec::new(),
                    text_changes: Vec::new(),
                },
            ));
            self.before.path.pop();
        }
    }

    fn compare_shape(&mut self, a: &ShapeModel, b: &ShapeModel) {
        let mut fields = Vec::new();
        if a.name != b.name {
            fields.push(FieldChange {
                name: "name",
                before: Value::Str(a.name.clone()),
                after: Value::Str(b.name.clone()),
            });
        }
        if a.kind != b.kind {
            fields.push(FieldChange {
                name: "kind",
                before: Value::Str(a.kind.to_owned()),
                after: Value::Str(b.kind.to_owned()),
            });
        }
        for (name, x, y) in [
            ("left", a.left, b.left),
            ("top", a.top, b.top),
            ("width", a.width, b.width),
            ("height", a.height, b.height),
        ] {
            if x != y {
                fields.push(FieldChange {
                    name,
                    before: x.map_or(Value::None, Value::Int),
                    after: y.map_or(Value::None, Value::Int),
                });
            }
        }
        if !(a.rotation == b.rotation || a.rotation.is_nan() && b.rotation.is_nan()) {
            fields.push(FieldChange {
                name: "rotation",
                before: Value::Float(a.rotation),
                after: Value::Float(b.rotation),
            });
        }
        let mut text_changes = Vec::new();
        if let Some(change) = self.frame(None, a.text_frame.as_ref(), b.text_frame.as_ref()) {
            text_changes.push(change);
        }
        self.cells(a, b, &mut text_changes);
        if fields.is_empty() && text_changes.is_empty() {
            return;
        }
        self.out.push((
            Key {
                before: Some(self.before.addr()),
                after: Some(self.after.addr()),
            },
            ShapeChange {
                kind: ChangeKind::Modified,
                before_shape_id: Some(a.shape_id),
                after_shape_id: Some(b.shape_id),
                before_name: Some(a.name.clone()),
                after_name: Some(b.name.clone()),
                fields,
                text_changes,
            },
        ));
    }

    fn cells(&mut self, a: &ShapeModel, b: &ShapeModel, into: &mut Vec<TextChange>) {
        let (rows_a, rows_b) = (
            a.table.as_ref().map_or(&[][..], |t| &t.rows),
            b.table.as_ref().map_or(&[][..], |t| &t.rows),
        );
        for row in 0..rows_a.len().max(rows_b.len()) {
            let cells_a = rows_a.get(row).map_or(&[][..], |r| &r.cells);
            let cells_b = rows_b.get(row).map_or(&[][..], |r| &r.cells);
            for col in 0..cells_a.len().max(cells_b.len()) {
                let frame_a = cells_a.get(col).and_then(|c| c.text_frame.as_ref());
                let frame_b = cells_b.get(col).and_then(|c| c.text_frame.as_ref());
                if let Some(change) = self.frame(Some((row, col)), frame_a, frame_b) {
                    into.push(change);
                }
            }
        }
    }

    fn frame(
        &mut self,
        cell: Option<(usize, usize)>,
        a: Option<&TextFrameModel>,
        b: Option<&TextFrameModel>,
    ) -> Option<TextChange> {
        let (before_present, after_present) = (a.is_some(), b.is_some());
        if let (Some(x), Some(y)) = (a, b)
            && same_paragraphs(x, y)
        {
            return None;
        }
        let flat_a = a.map(flatten).unwrap_or_default();
        let flat_b = b.map(flatten).unwrap_or_default();
        if before_present == after_present && flat_a == flat_b {
            return None;
        }
        let (spans, coarse) = self.spans(&flat_a, &flat_b);
        Some(TextChange {
            cell,
            before_present,
            after_present,
            coarse,
            spans,
        })
    }

    fn spans(&mut self, before: &str, after: &str) -> (Vec<TextSpan>, bool) {
        if before == after {
            return (Vec::new(), false);
        }
        let (prefix, prefix_bytes) = common_prefix(before, after);
        let rest_a = &before[prefix_bytes..];
        let rest_b = &after[prefix_bytes..];
        let (_, suffix_bytes) = common_suffix(rest_a, rest_b);
        let mid_a = &rest_a[..rest_a.len() - suffix_bytes];
        let mid_b = &rest_b[..rest_b.len() - suffix_bytes];
        let (m, n) = (mid_a.chars().count(), mid_b.chars().count());
        let whole = |coarse| {
            (
                vec![TextSpan {
                    before_start: prefix,
                    before_end: prefix + m,
                    after_start: prefix,
                    after_end: prefix + n,
                    before_text: mid_a.to_owned(),
                    after_text: mid_b.to_owned(),
                }],
                coarse,
            )
        };
        if m == 0 || n == 0 {
            return whole(false);
        }
        let cells = (m + 1)
            .checked_mul(n + 1)
            .filter(|&c| c <= FRAME_CELL_CAP && c <= self.budget);
        let Some(cells) = cells else {
            return whole(true);
        };
        self.budget -= cells;
        let chars_a: Vec<char> = mid_a.chars().collect();
        let chars_b: Vec<char> = mid_b.chars().collect();
        (align(&chars_a, &chars_b, prefix), false)
    }
}

fn same_paragraphs(a: &TextFrameModel, b: &TextFrameModel) -> bool {
    a.paragraphs.len() == b.paragraphs.len()
        && a.paragraphs
            .iter()
            .zip(&b.paragraphs)
            .all(|(x, y)| x.text == y.text)
}

fn flatten(frame: &TextFrameModel) -> String {
    let mut out = String::new();
    for (i, paragraph) in frame.paragraphs.iter().enumerate() {
        if i > 0 {
            out.push('\n');
        }
        out.push_str(&paragraph.text);
    }
    out
}

/// Code points and bytes of the longest common prefix.
fn common_prefix(a: &str, b: &str) -> (usize, usize) {
    let (mut chars, mut bytes) = (0, 0);
    for (x, y) in a.chars().zip(b.chars()) {
        if x != y {
            break;
        }
        chars += 1;
        bytes += x.len_utf8();
    }
    (chars, bytes)
}

/// Code points and bytes of the longest common suffix.
fn common_suffix(a: &str, b: &str) -> (usize, usize) {
    let (mut chars, mut bytes) = (0, 0);
    for (x, y) in a.chars().rev().zip(b.chars().rev()) {
        if x != y {
            break;
        }
        chars += 1;
        bytes += x.len_utf8();
    }
    (chars, bytes)
}

/// The replacements that turn `a` into `b`, by a longest-common-subsequence table over suffixes;
/// `base` is the number of code points before both slices.
fn align(a: &[char], b: &[char], base: usize) -> Vec<TextSpan> {
    let (m, n) = (a.len(), b.len());
    let width = n + 1;
    let mut table = vec![0u32; (m + 1) * width];
    for i in (0..m).rev() {
        for j in (0..n).rev() {
            table[i * width + j] = if a[i] == b[j] {
                table[(i + 1) * width + j + 1] + 1
            } else {
                table[(i + 1) * width + j].max(table[i * width + j + 1])
            };
        }
    }
    let mut spans = Vec::new();
    let (mut i, mut j) = (0, 0);
    let mut open: Option<(usize, usize)> = None;
    let close = |spans: &mut Vec<TextSpan>, open: &mut Option<(usize, usize)>, i, j| {
        if let Some((si, sj)) = open.take() {
            spans.push(TextSpan {
                before_start: base + si,
                before_end: base + i,
                after_start: base + sj,
                after_end: base + j,
                before_text: a[si..i].iter().collect(),
                after_text: b[sj..j].iter().collect(),
            });
        }
    };
    while i < m && j < n {
        if a[i] == b[j] {
            close(&mut spans, &mut open, i, j);
            i += 1;
            j += 1;
            continue;
        }
        open.get_or_insert((i, j));
        if table[(i + 1) * width + j] >= table[i * width + j + 1] {
            i += 1;
        } else {
            j += 1;
        }
    }
    if i < m || j < n {
        open.get_or_insert((i, j));
    }
    close(&mut spans, &mut open, m, n);
    spans
}

/// For each shape of `b`, the position in `a` it pairs with: a stored id occurring once on each
/// side first, then equal `(id, name, kind)` at the same position.
fn pair_siblings(a: &[ShapeModel], b: &[ShapeModel]) -> Vec<Option<usize>> {
    let mut in_a: HashMap<i64, (usize, usize)> = HashMap::new();
    for (i, shape) in a.iter().enumerate() {
        if shape.shape_id > 0 {
            in_a.entry(shape.shape_id).or_insert((i, 0)).1 += 1;
        }
    }
    let mut in_b: HashMap<i64, usize> = HashMap::new();
    for shape in b {
        if shape.shape_id > 0 {
            *in_b.entry(shape.shape_id).or_default() += 1;
        }
    }
    let mut taken = vec![false; a.len()];
    let mut pairs: Vec<Option<usize>> = b
        .iter()
        .map(|shape| {
            let &(i, count) = in_a.get(&shape.shape_id)?;
            if shape.shape_id > 0 && count == 1 && in_b[&shape.shape_id] == 1 {
                taken[i] = true;
                Some(i)
            } else {
                None
            }
        })
        .collect();
    for (j, shape) in b.iter().enumerate() {
        if pairs[j].is_some() || j >= a.len() || taken[j] {
            continue;
        }
        let other = &a[j];
        if (other.shape_id, &other.name, other.kind) == (shape.shape_id, &shape.name, shape.kind) {
            taken[j] = true;
            pairs[j] = Some(j);
        }
    }
    pairs
}
