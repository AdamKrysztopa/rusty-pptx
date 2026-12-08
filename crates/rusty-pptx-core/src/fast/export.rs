//! Slide text and Markdown, rendered from the model without making any Python object.

use std::fmt::Write as _;

use super::model::{DeckModel, ShapeModel, SlideModel, TableModel, TextFrameModel};

/// What `extract_text` reports for one slide.
#[derive(Debug, Clone, PartialEq)]
pub struct SlideTextModel {
    pub index: i64,
    pub slide_id: i64,
    pub title: Option<String>,
    pub text: String,
    pub notes: Option<String>,
    pub hidden: bool,
}

/// The first top-level placeholder with `idx == 0`: what `slide.shapes.title` finds. A hidden one
/// leaves the slide without a title when `include_hidden` is false.
fn title_shape(slide: &SlideModel, include_hidden: bool) -> Option<&ShapeModel> {
    slide
        .shapes
        .iter()
        .find(|s| s.placeholder.as_ref().is_some_and(|p| p.idx == 0))
        .filter(|s| include_hidden || !s.hidden)
}

/// Depth first; without `include_hidden` a hidden shape takes its subtree with it.
fn visit<'a>(
    shapes: &'a [ShapeModel],
    include_hidden: bool,
    each: &mut impl FnMut(&'a ShapeModel),
) {
    for shape in shapes.iter().filter(|s| include_hidden || !s.hidden) {
        each(shape);
        visit(&shape.shapes, include_hidden, each);
    }
}

fn frame_text(frame: &TextFrameModel) -> String {
    let mut out = String::new();
    for (i, p) in frame.paragraphs.iter().enumerate() {
        if i > 0 {
            out.push('\n');
        }
        out.push_str(&p.text);
    }
    out
}

/// A cell's text; a spanned cell and a cell without a frame are empty.
fn cell_text(frame: Option<&TextFrameModel>, spanned: bool) -> String {
    match frame {
        Some(frame) if !spanned => frame_text(frame),
        _ => String::new(),
    }
}

fn table_text(table: &TableModel) -> String {
    let mut out = String::new();
    for (r, row) in table.rows.iter().enumerate() {
        if r > 0 {
            out.push('\n');
        }
        for (c, cell) in row.cells.iter().enumerate() {
            if c > 0 {
                out.push('\t');
            }
            out.push_str(&cell_text(cell.text_frame.as_ref(), cell.is_spanned));
        }
    }
    out
}

fn notes_frame(slide: &SlideModel, include_hidden: bool) -> Option<&TextFrameModel> {
    slide
        .notes
        .as_ref()
        .filter(|n| n.frame_in_source && (include_hidden || !n.hidden))
        .and_then(|n| n.text_frame.as_ref())
}

fn slide_text(
    slide: &SlideModel,
    notes: bool,
    tables: bool,
    include_hidden: bool,
) -> SlideTextModel {
    let title =
        title_shape(slide, include_hidden).and_then(|s| s.text_frame.as_ref().map(frame_text));
    let mut blocks: Vec<String> = Vec::new();
    visit(&slide.shapes, include_hidden, &mut |shape| {
        if let Some(frame) = &shape.text_frame {
            blocks.push(frame_text(frame));
        }
        if tables && let Some(table) = &shape.table {
            blocks.push(table_text(table));
        }
    });
    blocks.retain(|b| !b.is_empty());
    SlideTextModel {
        index: slide.index,
        slide_id: slide.slide_id,
        title,
        text: blocks.join("\n"),
        notes: notes_frame(slide, include_hidden)
            .filter(|_| notes)
            .map(frame_text),
        hidden: slide.hidden,
    }
}

/// The slides an export reads. Each keeps its own index when hidden ones are left out.
fn slides(deck: &DeckModel, include_hidden: bool) -> impl Iterator<Item = &SlideModel> {
    deck.slides
        .iter()
        .filter(move |s| include_hidden || !s.hidden)
}

/// One record per slide, in presentation order.
pub fn extract_text(
    deck: &DeckModel,
    notes: bool,
    tables: bool,
    include_hidden: bool,
) -> Vec<SlideTextModel> {
    slides(deck, include_hidden)
        .map(|slide| slide_text(slide, notes, tables, include_hidden))
        .collect()
}

/// `text` as literal Markdown: syntax characters backslash-escaped, `&`, `<` and `>` as entities.
fn escape_into(out: &mut String, text: &str) {
    for ch in text.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '\\' | '`' | '*' | '_' | '[' | ']' | '|' | '~' => {
                out.push('\\');
                out.push(ch);
            }
            _ => out.push(ch),
        }
    }
}

/// Text on one line: CRLF and CR are line feeds, and every line feed and vertical tab (the hard
/// break) is a `<br>`.
fn inline(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut chars = text.chars().peekable();
    let mut piece = String::new();
    let flush = |out: &mut String, piece: &mut String, last: bool| {
        escape_into(out, piece);
        piece.clear();
        if !last {
            out.push_str("<br>");
        }
    };
    while let Some(ch) = chars.next() {
        match ch {
            '\r' => {
                if chars.peek() == Some(&'\n') {
                    chars.next();
                }
                flush(&mut out, &mut piece, false);
            }
            '\n' | '\u{b}' => flush(&mut out, &mut piece, false),
            _ => piece.push(ch),
        }
    }
    flush(&mut out, &mut piece, true);
    out
}

/// A line of Markdown with what would start a block (a heading, a list item, an indented code
/// block) made literal.
fn literal_start(mut out: String) -> String {
    let digits = out.bytes().take_while(u8::is_ascii_digit).count();
    let at = if matches!(out.as_bytes().first(), Some(b'#' | b'-' | b'+' | b'=')) {
        Some(0)
    } else if digits > 0 && matches!(out.as_bytes().get(digits), Some(b'.' | b')')) {
        Some(digits)
    } else {
        None
    };
    if let Some(at) = at {
        out.insert(at, '\\');
    } else if out.starts_with(' ') {
        out.replace_range(..1, "&#32;");
    } else if out.starts_with('\t') {
        out.replace_range(..1, "&#9;");
    }
    out
}

fn block(text: &str) -> String {
    literal_start(inline(text))
}

/// A heading's text with its closing run of `#` made literal, which a heading would drop.
fn heading_text(text: &str) -> String {
    let mut out = String::new();
    escape_into(&mut out, text);
    let kept = out.trim_end_matches('#').len();
    let hashes = out.len() - kept;
    out.truncate(kept);
    for _ in 0..hashes {
        out.push_str("\\#");
    }
    out
}

/// The blocks of one slide.
struct Blocks {
    out: Vec<String>,
    /// The last block is a list item.
    listed: bool,
}

impl Blocks {
    fn push(&mut self, block: String) {
        self.out.push(block);
        self.listed = false;
    }

    /// `opens` is the first item of a list. Markdown joins it to a list just above, so an
    /// empty comment ends that one.
    fn item(&mut self, block: String, opens: bool) {
        if opens && self.listed {
            self.out.push("<!-- -->".to_owned());
        }
        self.out.push(block);
        self.listed = true;
    }
}

fn blank(text: &str) -> bool {
    !text.contains('\u{b}') && text.trim().is_empty()
}

fn frame_blocks(frame: &TextFrameModel, blocks: &mut Blocks) {
    // The list items open above: their level and the column their text starts in. A text
    // frame and a paragraph without a bullet end the list.
    let mut open: Vec<(i64, usize)> = Vec::new();
    for p in &frame.paragraphs {
        let Some(bullet) = &p.bullet else {
            open.clear();
            if !blank(&p.text) {
                blocks.push(block(&p.text));
            }
            continue;
        };
        if blank(&p.text) {
            continue;
        }
        let text = block(&p.text);
        let opens = open.is_empty();
        let level = p.level.clamp(0, 8);
        let marker = if bullet.kind == "autonum" {
            "1. "
        } else {
            "- "
        };
        while open.last().is_some_and(|&(above, _)| above >= level) {
            open.pop();
        }
        let indent = open.last().map_or(0, |&(_, column)| column);
        open.push((level, indent + marker.len()));
        blocks.item(format!("{:indent$}{marker}{text}", ""), opens);
    }
}

fn cell_markdown(frame: Option<&TextFrameModel>, spanned: bool) -> String {
    match frame {
        Some(frame) if !spanned => {
            let mut out = String::new();
            // A cell holds no Markdown list, so its numbers are written out, by level.
            let mut counts = [0u64; 9];
            for (i, p) in frame.paragraphs.iter().enumerate() {
                if i > 0 {
                    out.push_str("<br>");
                }
                match &p.bullet {
                    None => counts = [0; 9],
                    Some(bullet) if !blank(&p.text) => {
                        let level = p.level.clamp(0, 8) as usize;
                        counts[level + 1..].fill(0);
                        if bullet.kind == "autonum" {
                            counts[level] += 1;
                            let _ = write!(out, "{}. ", counts[level]);
                        } else {
                            counts[level] = 0;
                            out.push_str("- ");
                        }
                    }
                    Some(_) => {}
                }
                out.push_str(&inline(&p.text));
            }
            out
        }
        _ => String::new(),
    }
}

/// A pipe table when every row has the same number of cells, otherwise one escaped line per row;
/// `None` for a table without cells.
fn table_markdown(table: &TableModel) -> Option<String> {
    let rows: Vec<Vec<String>> = table
        .rows
        .iter()
        .map(|row| {
            row.cells
                .iter()
                .map(|c| cell_markdown(c.text_frame.as_ref(), c.is_spanned))
                .collect()
        })
        .collect();
    let width = rows.first()?.len();
    if rows.iter().all(Vec::is_empty) {
        return None;
    }
    let mut out = String::new();
    if width > 0 && rows.iter().all(|r| r.len() == width) {
        for (i, row) in rows.iter().enumerate() {
            let _ = writeln!(out, "| {} |", row.join(" | "));
            if i == 0 {
                let _ = writeln!(out, "|{}", " --- |".repeat(width));
            }
        }
        out.pop();
    } else {
        let lines: Vec<String> = rows
            .iter()
            .map(|r| {
                if r.is_empty() {
                    "&#32;".to_owned()
                } else {
                    literal_start(r.join(" \\| "))
                }
            })
            .collect();
        out = lines.join("<br>\n");
    }
    Some(out)
}

fn slide_markdown(slide: &SlideModel, notes: bool, tables: bool, include_hidden: bool) -> String {
    let title = title_shape(slide, include_hidden);
    let mut head = format!("## Slide {}", slide.index + 1);
    if let Some(frame) = title.and_then(|s| s.text_frame.as_ref()) {
        let spaced = frame_text(frame)
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        if !spaced.is_empty() {
            head.push_str(" — ");
            head.push_str(&heading_text(&spaced));
        }
    }
    let mut blocks = Blocks {
        out: vec![head],
        listed: false,
    };
    visit(&slide.shapes, include_hidden, &mut |shape| {
        let is_title = title.is_some_and(|t| std::ptr::eq(t, shape));
        if let Some(frame) = shape.text_frame.as_ref().filter(|_| !is_title) {
            frame_blocks(frame, &mut blocks);
        }
        if tables
            && let Some(table) = &shape.table
            && let Some(text) = table_markdown(table)
        {
            blocks.push(text);
        }
    });
    if notes && let Some(frame) = notes_frame(slide, include_hidden) {
        blocks.push("### Notes".to_owned());
        frame_blocks(frame, &mut blocks);
    }
    blocks.out.join("\n\n")
}

/// The deck as Markdown: one section per slide in presentation order, a final line feed, and the
/// empty string for a deck without slides.
pub fn to_markdown(deck: &DeckModel, notes: bool, tables: bool, include_hidden: bool) -> String {
    let mut out = slides(deck, include_hidden)
        .map(|slide| slide_markdown(slide, notes, tables, include_hidden))
        .collect::<Vec<_>>()
        .join("\n\n");
    if !out.is_empty() {
        out.push('\n');
    }
    out
}
