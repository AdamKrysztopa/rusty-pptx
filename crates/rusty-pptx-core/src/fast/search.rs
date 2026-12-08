//! Search over the paragraphs of a parsed deck. A match lies inside one paragraph's text, so it
//! can cross runs, fields and soft breaks and never a paragraph boundary. Offsets are code
//! points of the paragraph text, the unit a Python string indexes by.

use std::fmt;

use memchr::memmem::Finder;

use super::model::{DeckModel, NotesModel, ParagraphModel, ShapeModel, SlideModel, TextFrameModel};

/// Whether this build can search with regular expressions.
pub const REGEX_BUILT: bool = cfg!(feature = "fast-regex");

/// The compiled-size limit of a regular expression, in bytes.
#[cfg(feature = "fast-regex")]
const REGEX_SIZE_LIMIT: usize = 1 << 20;

/// One match: where it is and what it matched.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HitModel {
    pub slide_index: i64,
    pub slide_id: i64,
    /// The paragraph is in the slide's notes; `path` then starts at the notes placeholder.
    pub notes: bool,
    pub path: Vec<u32>,
    pub start: usize,
    pub end: usize,
    pub text: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PatternError {
    Empty,
    /// A regular expression was asked for in a build without `fast-regex`.
    RegexNotBuilt,
    Invalid(String),
}

impl fmt::Display for PatternError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            PatternError::Empty => f.write_str("the pattern is empty"),
            PatternError::RegexNotBuilt => {
                f.write_str("this build of rusty_pptx has no regular-expression search")
            }
            PatternError::Invalid(why) => write!(f, "invalid pattern: {why}"),
        }
    }
}

impl std::error::Error for PatternError {}

enum Engine {
    Exact(Finder<'static>),
    /// The needle and every haystack scalar lowercased one by one.
    Folded(Finder<'static>),
    #[cfg(feature = "fast-regex")]
    Regex(regex::Regex),
}

/// One search, compiled once and shared by every worker.
pub struct Matcher {
    engine: Engine,
}

const NO_ORIGIN: usize = usize::MAX;

/// Buffers a worker reuses from paragraph to paragraph.
#[derive(Default)]
pub struct Scratch {
    lowered: String,
    /// For each byte of `lowered`, the byte offset in the original text when that byte starts the
    /// lowercase form of a scalar; one more entry for the end.
    origin: Vec<usize>,
}

fn lower_into(out: &mut String, ch: char) {
    out.extend(ch.to_lowercase());
}

impl Matcher {
    pub fn new(pattern: &str, regex: bool, ignore_case: bool) -> Result<Matcher, PatternError> {
        if pattern.is_empty() {
            return Err(PatternError::Empty);
        }
        if regex {
            return Self::regex(pattern, ignore_case);
        }
        let engine = if ignore_case {
            let mut lowered = String::with_capacity(pattern.len());
            pattern.chars().for_each(|ch| lower_into(&mut lowered, ch));
            Engine::Folded(Finder::new(lowered.as_bytes()).into_owned())
        } else {
            Engine::Exact(Finder::new(pattern.as_bytes()).into_owned())
        };
        Ok(Matcher { engine })
    }

    #[cfg(feature = "fast-regex")]
    fn regex(pattern: &str, ignore_case: bool) -> Result<Matcher, PatternError> {
        let built = regex::RegexBuilder::new(pattern)
            .case_insensitive(ignore_case)
            .size_limit(REGEX_SIZE_LIMIT)
            .build()
            .map_err(|e| PatternError::Invalid(e.to_string()))?;
        Ok(Matcher {
            engine: Engine::Regex(built),
        })
    }

    #[cfg(not(feature = "fast-regex"))]
    fn regex(_pattern: &str, _ignore_case: bool) -> Result<Matcher, PatternError> {
        Err(PatternError::RegexNotBuilt)
    }

    /// Calls `each(start, end)` with the byte range of every match in `text`, leftmost first and
    /// never overlapping.
    pub fn each(&self, text: &str, scratch: &mut Scratch, mut each: impl FnMut(usize, usize)) {
        match &self.engine {
            Engine::Exact(finder) => {
                let width = finder.needle().len();
                for start in finder.find_iter(text.as_bytes()) {
                    each(start, start + width);
                }
            }
            Engine::Folded(needle) => folded(needle, text, scratch, &mut each),
            #[cfg(feature = "fast-regex")]
            Engine::Regex(re) => {
                for found in re.find_iter(text) {
                    each(found.start(), found.end());
                }
            }
        }
    }
}

/// Matches on the lowercased haystack that start and end where a scalar's lowercase form does.
/// A rejected candidate is skipped by one byte, so a valid match that overlaps it is still found.
fn folded(
    needle: &Finder<'static>,
    text: &str,
    scratch: &mut Scratch,
    each: &mut impl FnMut(usize, usize),
) {
    scratch.lowered.clear();
    scratch.origin.clear();
    for (at, ch) in text.char_indices() {
        scratch.origin.push(at);
        lower_into(&mut scratch.lowered, ch);
        scratch.origin.resize(scratch.lowered.len(), NO_ORIGIN);
    }
    scratch.origin.push(text.len());
    let haystack = scratch.lowered.as_bytes();
    let width = needle.needle().len();
    let mut from = 0;
    while let Some(found) = needle.find(&haystack[from..]) {
        let (start, end) = (from + found, from + found + width);
        let (first, last) = (scratch.origin[start], scratch.origin[end]);
        if first != NO_ORIGIN && last != NO_ORIGIN {
            each(first, last);
            from = end;
        } else {
            from = start + 1;
        }
    }
}

struct Walk<'a> {
    matcher: &'a Matcher,
    scratch: Scratch,
    hits: Vec<HitModel>,
    path: Vec<u32>,
    slide_index: i64,
    slide_id: i64,
    notes: bool,
    include_hidden: bool,
}

impl Walk<'_> {
    fn slide(&mut self, slide: &SlideModel, notes: bool) {
        self.slide_index = slide.index;
        self.slide_id = slide.slide_id;
        self.notes = false;
        self.path.clear();
        self.shapes(&slide.shapes);
        let shown = |n: &&NotesModel| self.include_hidden || !n.hidden;
        if let Some(n) = slide.notes.as_ref().filter(|_| notes).filter(shown) {
            self.notes_body(n);
        }
    }

    fn notes_body(&mut self, notes: &NotesModel) {
        let Some(frame) = notes.text_frame.as_ref().filter(|_| notes.frame_in_source) else {
            return;
        };
        self.notes = true;
        self.path.clear();
        self.path.push(notes.placeholder_index);
        self.frame(frame);
        self.path.clear();
    }

    fn shapes(&mut self, shapes: &[ShapeModel]) {
        for (i, shape) in shapes.iter().enumerate() {
            if shape.hidden && !self.include_hidden {
                continue;
            }
            self.path.push(i as u32);
            self.shape(shape);
            self.path.pop();
        }
    }

    fn shape(&mut self, shape: &ShapeModel) {
        if let Some(frame) = &shape.text_frame {
            self.frame(frame);
        }
        if let Some(table) = &shape.table {
            for (r, row) in table.rows.iter().enumerate() {
                for (c, cell) in row.cells.iter().enumerate() {
                    let Some(frame) = cell.text_frame.as_ref().filter(|_| !cell.is_spanned) else {
                        continue;
                    };
                    self.path.push(r as u32);
                    self.path.push(c as u32);
                    self.frame(frame);
                    self.path.truncate(self.path.len() - 2);
                }
            }
        }
        self.shapes(&shape.shapes);
    }

    fn frame(&mut self, frame: &TextFrameModel) {
        for (i, paragraph) in frame.paragraphs.iter().enumerate() {
            self.path.push(i as u32);
            self.paragraph(paragraph);
            self.path.pop();
        }
    }

    fn paragraph(&mut self, paragraph: &ParagraphModel) {
        let text = paragraph.text.as_str();
        let (mut byte, mut point) = (0, 0);
        let Walk {
            matcher,
            scratch,
            hits,
            path,
            slide_index,
            slide_id,
            notes,
            include_hidden: _,
        } = self;
        matcher.each(text, scratch, |start, end| {
            let begin = point + text[byte..start].chars().count();
            let finish = begin + text[start..end].chars().count();
            (byte, point) = (end, finish);
            hits.push(HitModel {
                slide_index: *slide_index,
                slide_id: *slide_id,
                notes: *notes,
                path: path.clone(),
                start: begin,
                end: finish,
                text: text[start..end].to_owned(),
            });
        });
    }
}

/// Every match in `deck`: slides in order, each slide's shapes depth first (a shape's own frame,
/// then its table cells row by row with spanned cells skipped, then its children), then the
/// notes body when `notes`. Without `include_hidden`, hidden slides and hidden shapes (with their
/// subtrees) are passed over; every path keeps its own indexes.
pub fn search(
    deck: &DeckModel,
    matcher: &Matcher,
    notes: bool,
    include_hidden: bool,
) -> Vec<HitModel> {
    let mut walk = Walk {
        matcher,
        scratch: Scratch::default(),
        hits: Vec::new(),
        path: Vec::new(),
        slide_index: 0,
        slide_id: 0,
        notes: false,
        include_hidden,
    };
    for slide in deck.slides.iter().filter(|s| include_hidden || !s.hidden) {
        walk.slide(slide, notes);
    }
    walk.hits
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fast::model::{CellModel, RowModel, TableModel};

    fn found(
        pattern: &str,
        regex: bool,
        ignore_case: bool,
        text: &str,
    ) -> Vec<(usize, usize, String)> {
        let matcher = Matcher::new(pattern, regex, ignore_case).expect("pattern");
        let paragraph = ParagraphModel {
            text: text.to_owned(),
            ..ParagraphModel::default()
        };
        let mut walk = Walk {
            matcher: &matcher,
            scratch: Scratch::default(),
            hits: Vec::new(),
            path: Vec::new(),
            slide_index: 0,
            slide_id: 0,
            notes: false,
            include_hidden: true,
        };
        walk.paragraph(&paragraph);
        walk.hits
            .into_iter()
            .map(|h| (h.start, h.end, h.text))
            .collect()
    }

    fn literal(pattern: &str, text: &str) -> Vec<(usize, usize, String)> {
        found(pattern, false, false, text)
    }

    fn folded_hits(pattern: &str, text: &str) -> Vec<(usize, usize, String)> {
        found(pattern, false, true, text)
    }

    fn hit(start: usize, end: usize, text: &str) -> (usize, usize, String) {
        (start, end, text.to_owned())
    }

    #[test]
    fn a_literal_is_leftmost_and_never_overlaps() {
        assert_eq!(literal("aa", "aaaaa"), [hit(0, 2, "aa"), hit(2, 4, "aa")]);
        assert_eq!(
            literal("ab", "abab ab"),
            [hit(0, 2, "ab"), hit(2, 4, "ab"), hit(5, 7, "ab")]
        );
        assert_eq!(literal("x", "abc"), []);
    }

    #[test]
    fn offsets_are_code_points_not_bytes_or_utf16_units() {
        let text = "😀 Zażółć café budget 😀 café budget";
        assert_eq!(
            literal("café budget", text),
            [hit(9, 20, "café budget"), hit(23, 34, "café budget")]
        );
    }

    #[test]
    fn a_match_can_contain_a_soft_break() {
        assert_eq!(
            literal("é\u{b}b", "café\u{b}budget"),
            [hit(3, 6, "é\u{b}b")]
        );
    }

    #[test]
    fn case_folding_lowercases_each_scalar() {
        assert_eq!(
            folded_hits("café", "CAFÉ Café café"),
            [hit(0, 4, "CAFÉ"), hit(5, 9, "Café"), hit(10, 14, "café")]
        );
        assert_eq!(folded_hits("ß", "ß SS ẞ"), [hit(0, 1, "ß"), hit(5, 6, "ẞ")]);
        assert_eq!(folded_hits("ss", "ß"), []);
        assert_eq!(folded_hits("σ", "Σ ς"), [hit(0, 1, "Σ")]);
    }

    #[test]
    fn case_folding_follows_the_rust_tables_not_an_interpreter_s() {
        // A newer version changes what `tests/fast/search_reference.py` has to leave out.
        assert_eq!(char::UNICODE_VERSION, (17, 0, 0));
        assert_eq!(folded_hits("\u{264}", "\u{a7cb}"), [hit(0, 1, "\u{a7cb}")]);
    }

    #[test]
    fn a_match_that_ends_inside_a_lowercase_expansion_is_rejected() {
        let dotted = "\u{130}";
        assert_eq!(folded_hits("i", dotted), []);
        assert_eq!(folded_hits("i\u{307}", dotted), [hit(0, 1, dotted)]);
        assert_eq!(folded_hits("\u{307}", dotted), []);
    }

    #[test]
    fn a_rejected_candidate_does_not_hide_a_valid_overlapping_one() {
        assert_eq!(folded_hits("i", "\u{130}i"), [hit(1, 2, "i")]);
        assert_eq!(
            folded_hits("i\u{307}i", "i\u{130}i i\u{307}i"),
            [hit(1, 3, "\u{130}i"), hit(4, 7, "i\u{307}i")]
        );
    }

    #[test]
    fn an_empty_pattern_is_refused() {
        assert_eq!(
            Matcher::new("", false, false).err(),
            Some(PatternError::Empty)
        );
        assert_eq!(
            Matcher::new("", true, true).err(),
            Some(PatternError::Empty)
        );
    }

    #[cfg(not(feature = "fast-regex"))]
    #[test]
    fn a_regex_is_refused_without_the_feature() {
        assert_eq!(
            Matcher::new("a+", true, false).err(),
            Some(PatternError::RegexNotBuilt)
        );
    }

    #[cfg(feature = "fast-regex")]
    mod with_regex {
        use super::*;

        #[test]
        fn a_regex_matches_leftmost_in_code_points() {
            assert_eq!(
                found("caf.", true, false, "😀 café cafe"),
                [hit(2, 6, "café"), hit(7, 11, "cafe")]
            );
            assert_eq!(found("CAF.", true, true, "café"), [hit(0, 4, "café")]);
        }

        #[test]
        fn lookaround_and_backreferences_are_refused() {
            for pattern in ["(?=a)a", "(?<=a)b", r"(a)\1", "(", "[a-"] {
                assert!(
                    matches!(
                        Matcher::new(pattern, true, false),
                        Err(PatternError::Invalid(_))
                    ),
                    "{pattern}"
                );
            }
        }

        #[test]
        fn zero_width_matches_follow_find_iter() {
            assert_eq!(
                found("a*", true, false, "baab"),
                ZERO_WIDTH_BAAB.map(|(s, e, t)| hit(s, e, t))
            );
            assert_eq!(found(r"\b", true, false, "ab cd").len(), 4);
        }

        const ZERO_WIDTH_BAAB: [(usize, usize, &str); 3] = [(0, 0, ""), (1, 3, "aa"), (4, 4, "")];

        #[test]
        fn a_regex_too_large_to_compile_is_invalid() {
            let big = "((a{100}){100}){100}";
            assert!(matches!(
                Matcher::new(big, true, false),
                Err(PatternError::Invalid(_))
            ));
        }
    }

    fn paragraphs(texts: &[&str]) -> TextFrameModel {
        TextFrameModel {
            paragraphs: texts
                .iter()
                .map(|t| ParagraphModel {
                    text: (*t).to_owned(),
                    ..ParagraphModel::default()
                })
                .collect(),
        }
    }

    fn shape(frame: Option<TextFrameModel>, children: Vec<ShapeModel>) -> ShapeModel {
        ShapeModel {
            shape_id: 1,
            name: String::new(),
            kind: "TEXT_BOX",
            left: None,
            top: None,
            width: None,
            height: None,
            rotation: 0.0,
            placeholder: None,
            text_frame: frame,
            table: None,
            chart: None,
            picture: None,
            shapes: children,
            hidden: false,
            alt_text: None,
            alt_title: None,
        }
    }

    fn cell(text: Option<&str>, spanned: bool) -> CellModel {
        CellModel {
            text_frame: text.map(|t| paragraphs(&[t])),
            is_spanned: spanned,
            ..CellModel::default()
        }
    }

    fn slide(
        index: i64,
        slide_id: i64,
        shapes: Vec<ShapeModel>,
        notes: Option<NotesModel>,
    ) -> SlideModel {
        SlideModel {
            index,
            slide_id,
            partname: String::new(),
            name: String::new(),
            layout_partname: None,
            layout_name: None,
            shapes,
            notes,
            part_index: None,
            hidden: false,
        }
    }

    #[test]
    fn addresses_follow_the_deck_in_document_order() {
        let mut table_shape = shape(None, Vec::new());
        table_shape.table = Some(TableModel {
            column_widths: vec![1, 1],
            rows: vec![
                RowModel {
                    height: 1,
                    cells: vec![
                        cell(Some("hit origin"), false),
                        cell(Some("hit shadow"), true),
                    ],
                },
                RowModel {
                    height: 1,
                    cells: vec![cell(None, false), cell(Some("hit last"), false)],
                },
            ],
        });
        let group = shape(
            None,
            vec![
                shape(Some(paragraphs(&["no", "a hit hit"])), Vec::new()),
                table_shape,
            ],
        );
        let notes = NotesModel {
            partname: String::new(),
            text_frame: Some(paragraphs(&["hit in notes"])),
            frame_in_source: true,
            placeholder_index: 1,
            hidden: false,
        };
        let deck = DeckModel {
            slides: vec![
                slide(
                    0,
                    256,
                    vec![shape(Some(paragraphs(&["hit"])), vec![group])],
                    None,
                ),
                slide(3, 300, Vec::new(), Some(notes)),
            ],
            ..DeckModel::default()
        };
        let matcher = Matcher::new("hit", false, false).unwrap();
        let at = |hits: &[HitModel]| -> Vec<(i64, i64, bool, Vec<u32>, usize)> {
            hits.iter()
                .map(|h| (h.slide_index, h.slide_id, h.notes, h.path.clone(), h.start))
                .collect()
        };
        assert_eq!(
            at(&search(&deck, &matcher, true, true)),
            [
                (0, 256, false, vec![0, 0], 0),
                (0, 256, false, vec![0, 0, 0, 1], 2),
                (0, 256, false, vec![0, 0, 0, 1], 6),
                (0, 256, false, vec![0, 0, 1, 0, 0, 0], 0),
                (0, 256, false, vec![0, 0, 1, 1, 1, 0], 0),
                (3, 300, true, vec![1, 0], 0),
            ]
        );
        assert!(
            search(&deck, &matcher, false, true)
                .iter()
                .all(|h| !h.notes)
        );
    }

    #[test]
    fn notes_without_a_body_in_the_file_are_not_searched() {
        let notes = NotesModel {
            partname: String::new(),
            text_frame: Some(paragraphs(&[""])),
            frame_in_source: false,
            placeholder_index: 1,
            hidden: false,
        };
        let deck = DeckModel {
            slides: vec![slide(0, 256, Vec::new(), Some(notes))],
            ..DeckModel::default()
        };
        let matcher = Matcher::new("x", false, false).unwrap();
        assert!(search(&deck, &matcher, true, true).is_empty());
    }
}
