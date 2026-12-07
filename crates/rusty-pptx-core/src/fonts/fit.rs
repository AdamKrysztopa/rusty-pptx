//! python-pptx's `TextFitter`: the largest point size at which a text wraps into a box.

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::fmt;
use std::ops::Range;
use std::path::Path;

use super::metrics::open_shared;
use super::{Font, FontError, SizedFont};

/// The characters `str.split()` splits at: Rust's white space and U+001C..U+001F.
fn is_python_space(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}')
}

/// The words of a text, joined by single spaces so that every candidate line is a slice.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Words {
    joined: String,
    spans: Vec<Range<usize>>,
}

impl Words {
    /// `text.split()`.
    pub fn split(text: &str) -> Words {
        let mut words = Words::default();
        for word in text.split(is_python_space).filter(|w| !w.is_empty()) {
            if !words.spans.is_empty() {
                words.joined.push(' ');
            }
            let start = words.joined.len();
            words.joined.push_str(word);
            words.spans.push(start..words.joined.len());
        }
        words
    }

    pub fn len(&self) -> usize {
        self.spans.len()
    }

    pub fn is_empty(&self) -> bool {
        self.spans.is_empty()
    }

    /// `" ".join(words[first:first + count])`, for `count >= 1`.
    fn line(&self, first: usize, count: usize) -> &str {
        &self.joined[self.spans[first].start..self.spans[first + count - 1].end]
    }
}

/// How many Python frames python-pptx has below `TextFitter._best_fit_font_size` at a step,
/// without the frames every step of that kind adds (the caller knows its interpreter's).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Depth {
    /// Building the tree of sizes: `_insert_from_ordered_sequence`, `insert` and the node.
    Sizes(usize),
    /// Building a tree of candidate lines, which compares them as it inserts them.
    Lines(usize),
    /// Measuring a candidate line inside a width search.
    Measure(usize),
}

/// What a search asks of its caller: the measurements, the comparisons with the box and
/// the recursion accounting.
pub trait Measure {
    type Error;

    /// `self._line_source` split into words, which python-pptx does for every probed size.
    fn words(&mut self) -> Result<Words, Self::Error>;

    /// `_rendered_size(text, point_size, font_file)`.
    fn rendered_size(&mut self, text: &str, point_size: u64) -> Result<(i64, i64), Self::Error>;

    /// `line_width <= box_width`.
    fn fits_width(&mut self, line_width: i64) -> Result<bool, Self::Error>;

    /// `line_height * lines <= box_height`.
    fn fits_height(&mut self, line_height: i64, lines: usize) -> Result<bool, Self::Error>;

    /// Called where python-pptx is about to be `depth` frames deep.
    fn recurse(&mut self, depth: Depth) -> Result<(), Self::Error> {
        let _ = depth;
        Ok(())
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum FitError<E> {
    /// A search over no sizes or no words: python-pptx's `IndexError`.
    Empty,
    /// No prefix of the remaining words fits the width: python-pptx's `TypeError`.
    LineDoesNotFit,
    Measure(E),
}

impl<E: fmt::Display> fmt::Display for FitError<E> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            FitError::Empty => f.write_str("pop from empty list"),
            FitError::LineDoesNotFit => f.write_str("cannot unpack non-iterable NoneType object"),
            FitError::Measure(e) => e.fmt(f),
        }
    }
}

impl<E: fmt::Debug + fmt::Display> std::error::Error for FitError<E> {}

impl<E> From<E> for FitError<E> {
    fn from(e: E) -> Self {
        FitError::Measure(e)
    }
}

/// `_BinarySearchTree.find_max` over `1..=n` without building the tree: the largest value
/// is the root and the rest is bisected at `len // 2`. `fits` gets each probed value and
/// its level, 1 for the root, in upstream's order.
pub fn find_max<E>(
    n: u64,
    mut fits: impl FnMut(u64, usize) -> Result<bool, E>,
) -> Result<Option<u64>, E> {
    if fits(n, 1)? {
        return Ok(Some(n));
    }
    let (mut low, mut high, mut level, mut best) = (1, n, 2, None);
    while low < high {
        let middle = low + (high - low) / 2;
        if fits(middle, level)? {
            best = Some(middle);
            low = middle + 1;
        } else {
            high = middle;
        }
        level += 1;
    }
    Ok(best)
}

/// Frames the deepest step of building a tree of `n` values reaches. Its lowest node lies
/// one level per halving of the `n - 1` values under the root, with as many
/// `_insert_from_ordered_sequence` frames as `insert` frames above it, and `leaf` frames
/// below: the node's `__init__`, or the comparison of two lines (`__lt__`, `__gt__`).
fn build_frames(n: u64, leaf: usize) -> usize {
    match (u64::BITS - n.saturating_sub(1).leading_zeros()) as usize {
        0 => 1,
        halvings => 2 * halvings + leaf,
    }
}

const SIZE_LEAF: usize = 1;
const LINE_LEAF: usize = 2;

/// The number of lines `_wrap_lines` makes of `words` at `point_size`. `above` is the
/// number of frames over its first call.
fn wrap<M: Measure>(
    words: &Words,
    point_size: u64,
    above: usize,
    measure: &mut M,
) -> Result<usize, FitError<M::Error>> {
    let (mut first, mut lines) = (0, 0);
    loop {
        lines += 1;
        // `_break_line` and `from_ordered_sequence`, below this level of `_wrap_lines`.
        let breaking = above + lines + 1;
        let rest = (words.len() - first) as u64;
        if rest == 0 {
            return Err(FitError::Empty);
        }
        measure.recurse(Depth::Lines(breaking + build_frames(rest, LINE_LEAF)))?;
        let taken = find_max(rest, |count, level| {
            measure.recurse(Depth::Measure(breaking + level))?;
            let line = words.line(first, count as usize);
            let (width, _) = measure.rendered_size(line, point_size)?;
            measure.fits_width(width)
        })?;
        first += taken.ok_or(FitError::LineDoesNotFit)? as usize;
        if first == words.len() {
            return Ok(lines);
        }
    }
}

/// `TextFitter._best_fit_font_size(max_size)`: the largest size of `1..=max_size` at which
/// the words wrap into the box, `None` when no probed size is low enough.
pub fn best_fit<M: Measure>(
    max_size: u64,
    measure: &mut M,
) -> Result<Option<u64>, FitError<M::Error>> {
    if max_size == 0 {
        return Err(FitError::Empty);
    }
    measure.recurse(Depth::Sizes(build_frames(max_size, SIZE_LEAF)))?;
    find_max(max_size, |size, level| {
        // `find_max` levels and the predicate stand over `_wrap_lines`.
        let words = measure.words()?;
        let lines = wrap(&words, size, level + 1, measure)?;
        let (_, height) = measure.rendered_size("Ty", size)?;
        Ok(measure.fits_height(height, lines)?)
    })
}

/// `point_size` as the sizes [`Font::at_size`] takes.
pub fn pixel_size(point_size: u64) -> Result<u32, FontError> {
    u32::try_from(point_size).map_err(|_| FontError::FreeType("invalid pixel size".into()))
}

/// `ImageFont.truetype(path, point_size)`: a new font of the file as it is now, with
/// Pillow's error. The file is opened before the size is judged.
pub fn load_font(path: &Path, point_size: u64) -> Result<SizedFont, FontError> {
    sized(Font::open(path), path, point_size)
}

/// Shared font loaded at Pillow's fractional point-size precision.
pub fn load_shared_fractional_font(path: &Path, point_size: f64) -> Result<SizedFont, FontError> {
    let font = open_shared(path).map_err(|error| match error {
        FontError::Io(_) if path.is_dir() => FontError::FreeType("unknown file format".into()),
        FontError::Io(_) => FontError::FreeType("cannot open resource".into()),
        other => other,
    })?;
    font.at_fractional_size(point_size)
}

/// [`load_font`] for a caller that keeps its fonts: sizes of an unchanged file share its bytes.
pub fn load_shared_font(path: &Path, point_size: u64) -> Result<SizedFont, FontError> {
    sized(open_shared(path), path, point_size)
}

fn sized(
    opened: Result<Font, FontError>,
    path: &Path,
    point_size: u64,
) -> Result<SizedFont, FontError> {
    let font = opened.map_err(|error| match error {
        FontError::Io(_) if path.is_dir() => FontError::FreeType("unknown file format".into()),
        FontError::Io(_) => FontError::FreeType("cannot open resource".into()),
        other => other,
    })?;
    font.at_size(pixel_size(point_size)?)
}

/// A box in EMU and the font that fills it, loaded once for each size of a search.
struct FontBox<'a> {
    text: &'a str,
    font: &'a Path,
    sizes: HashMap<u64, SizedFont>,
    width: i64,
    height: i64,
}

impl Measure for FontBox<'_> {
    type Error = FontError;

    fn words(&mut self) -> Result<Words, FontError> {
        Ok(Words::split(self.text))
    }

    fn rendered_size(&mut self, text: &str, point_size: u64) -> Result<(i64, i64), FontError> {
        let font = match self.sizes.entry(point_size) {
            Entry::Occupied(loaded) => loaded.into_mut(),
            Entry::Vacant(vacant) => vacant.insert(load_font(self.font, point_size)?),
        };
        font.rendered_size(text)
    }

    fn fits_width(&mut self, line_width: i64) -> Result<bool, FontError> {
        Ok(line_width <= self.width)
    }

    fn fits_height(&mut self, line_height: i64, lines: usize) -> Result<bool, FontError> {
        Ok(i128::from(line_height) * lines as i128 <= i128::from(self.height))
    }
}

/// `TextFitter.best_fit_font_size(text, (width, height), max_size, font)` with the font at
/// a path that opens.
pub fn best_fit_font_size(
    text: &str,
    (width, height): (i64, i64),
    max_size: u64,
    font: &Path,
) -> Result<Option<u64>, FitError<FontError>> {
    let mut fitting = FontBox {
        text,
        font,
        sizes: HashMap::new(),
        width,
        height,
    };
    best_fit(max_size, &mut fitting)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A font whose every character is `size` wide and whose lines are `size` high.
    struct Fake {
        width: i64,
        height: i64,
        probed: Vec<(String, u64)>,
        depths: Vec<Depth>,
        text: String,
        /// What `words` answers before `text`, one for each ask.
        texts: Vec<&'static str>,
        asked: usize,
    }

    impl Fake {
        fn new(width: i64, height: i64) -> Fake {
            Fake {
                width,
                height,
                probed: Vec::new(),
                depths: Vec::new(),
                text: String::new(),
                texts: Vec::new(),
                asked: 0,
            }
        }
    }

    fn fit(fake: &mut Fake, text: &str, sizes: u64) -> Result<Option<u64>, FitError<String>> {
        fake.text = text.to_owned();
        best_fit(sizes, fake)
    }

    impl Measure for Fake {
        type Error = String;

        fn words(&mut self) -> Result<Words, String> {
            let text = self.texts.get(self.asked).copied().unwrap_or(&self.text);
            self.asked += 1;
            Ok(Words::split(text))
        }

        fn rendered_size(&mut self, text: &str, size: u64) -> Result<(i64, i64), String> {
            self.probed.push((text.to_owned(), size));
            let width = (text.chars().count() as i64).saturating_mul(size as i64);
            Ok((width, size as i64))
        }

        fn fits_width(&mut self, width: i64) -> Result<bool, String> {
            Ok(width <= self.width)
        }

        fn fits_height(&mut self, height: i64, lines: usize) -> Result<bool, String> {
            Ok(height * lines as i64 <= self.height)
        }

        fn recurse(&mut self, depth: Depth) -> Result<(), String> {
            self.depths.push(depth);
            Ok(())
        }
    }

    /// Probe of python-pptx 1.0.2 `_BinarySearchTree.from_ordered_sequence(range(1, n + 1))
    /// .find_max` accepting the values up to `limit`, with every value asked.
    #[test]
    fn search_order_matches_the_tree() {
        let cases: [(u64, u64, &[u64], Option<u64>); 16] = [
            (1, 0, &[1], None),
            (1, 1, &[1], Some(1)),
            (2, 0, &[2, 1], None),
            (2, 1, &[2, 1], Some(1)),
            (2, 2, &[2], Some(2)),
            (3, 0, &[3, 2, 1], None),
            (3, 1, &[3, 2, 1], Some(1)),
            (3, 2, &[3, 2], Some(2)),
            (7, 0, &[7, 4, 2, 1], None),
            (7, 2, &[7, 4, 2, 3], Some(2)),
            (7, 6, &[7, 4, 6], Some(6)),
            (7, 7, &[7], Some(7)),
            (18, 0, &[18, 9, 5, 3, 2, 1], None),
            (18, 6, &[18, 9, 5, 7, 6], Some(6)),
            (18, 17, &[18, 9, 14, 16, 17], Some(17)),
            (18, 18, &[18], Some(18)),
        ];
        for (n, limit, order, found) in cases {
            let mut asked = Vec::new();
            let got = find_max(n, |value, level| {
                asked.push(value);
                assert_eq!(level, asked.len());
                Ok::<bool, ()>(value <= limit)
            });
            assert_eq!((asked.as_slice(), got), (order, Ok(found)), "{n} {limit}");
        }
    }

    /// Probe: python-pptx 1.0.2 splits at exactly the characters `str.isspace()` accepts.
    #[test]
    fn words_split_as_python_does() {
        let spaces = [
            0x9, 0xa, 0xb, 0xc, 0xd, 0x1c, 0x1d, 0x1e, 0x1f, 0x20, 0x85, 0xa0, 0x1680, 0x2000,
            0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a, 0x2028,
            0x2029, 0x202f, 0x205f, 0x3000,
        ];
        let found: Vec<u32> = (0..=0x10ffff)
            .filter_map(char::from_u32)
            .filter(|&c| is_python_space(c))
            .map(u32::from)
            .collect();
        assert_eq!(found, spaces);
        let words = Words::split(" \u{1c}a\u{1f}bb \n\n c ");
        assert_eq!(words.len(), 3);
        assert_eq!(words.line(0, 3), "a bb c");
        assert_eq!(words.line(1, 2), "bb c");
        assert!(Words::split("\u{1d} \t").is_empty());
    }

    #[test]
    fn lines_are_measured_in_search_order_and_the_height_last() {
        let mut fake = Fake::new(8, 4);
        let found = fit(&mut fake, "aa bb cc", 2);
        assert_eq!(found, Ok(Some(1)));
        let asked: Vec<(&str, u64)> = fake.probed.iter().map(|(t, s)| (t.as_str(), *s)).collect();
        assert_eq!(
            asked,
            [
                ("aa bb cc", 2),
                ("aa bb", 2),
                ("aa", 2),
                ("bb cc", 2),
                ("bb", 2),
                ("cc", 2),
                ("Ty", 2),
                ("aa bb cc", 1),
                ("Ty", 1),
            ]
        );
    }

    #[test]
    fn the_height_decides_at_its_boundary() {
        for (height, size) in [(3, Some(3)), (2, Some(2)), (1, Some(1)), (0, None)] {
            let mut fake = Fake::new(1000, height);
            assert_eq!(fit(&mut fake, "a b", 3), Ok(size));
        }
    }

    #[test]
    fn a_word_that_does_not_fit_ends_the_search_at_the_first_size() {
        let mut fake = Fake::new(10, 100);
        let found = fit(&mut fake, "a elephant", 4);
        assert_eq!(found, Err(FitError::LineDoesNotFit));
        assert!(fake.probed.iter().all(|(_, size)| *size == 4));
    }

    #[test]
    fn no_sizes_and_no_words_are_empty() {
        let mut fake = Fake::new(10, 10);
        assert_eq!(fit(&mut fake, "a", 0), Err(FitError::Empty));
        assert_eq!(fit(&mut fake, "  ", 5), Err(FitError::Empty));
        assert!(fake.probed.is_empty());
    }

    #[test]
    fn a_huge_size_is_probed_without_listing_the_sizes() {
        let mut fake = Fake::new(i64::MAX, 7);
        let found = fit(&mut fake, "a", i64::MAX as u64);
        assert_eq!(found, Ok(Some(7)));
        // A line and "Ty" at the largest size, then at each of 63 halvings.
        assert_eq!(fake.probed.len(), 128);
    }

    #[test]
    fn the_depth_grows_by_one_for_every_wrapped_line() {
        let mut fake = Fake::new(2, 1000);
        let text = vec!["aa"; 50].join(" ");
        assert_eq!(fit(&mut fake, &text, 1), Ok(Some(1)));
        // Level 1 of the size search puts `_break_line` of line `k` at `k + 3`; one word
        // left has a tree of one value, whose build is one frame.
        assert!(fake.depths.contains(&Depth::Lines(50 + 3 + 1)));
        assert!(fake.depths.contains(&Depth::Measure(50 + 3 + 1)));
        assert_eq!(fake.depths[0], Depth::Sizes(1));
    }

    /// Probe: python-pptx 1.0.2 on CPython 3.13, the lowest recursion limit at which
    /// `best_fit_font_size` answers rises by twice the halvings of the tree, over 1, 2, 5 and
    /// 1025 sizes or words.
    #[test]
    fn a_tree_of_more_values_is_built_deeper() {
        let sizes = [1, 2, 5, 1025].map(|n| build_frames(n, SIZE_LEAF));
        assert_eq!(sizes, [1, 3, 7, 23]);
        let mut fake = Fake::new(1000, 1000);
        assert_eq!(fit(&mut fake, "a a a a a", 1), Ok(Some(1)));
        assert_eq!(fake.depths[1], Depth::Lines(4 + 8));
    }

    /// Probe: python-pptx 1.0.2 asks `_LineSource` to split its text once per probed size.
    #[test]
    fn the_words_are_asked_for_at_every_probed_size() {
        let mut fake = Fake::new(4, 100);
        fake.texts = vec!["aaaaa"];
        assert_eq!(fit(&mut fake, "c", 4), Err(FitError::LineDoesNotFit));
        assert_eq!(fake.asked, 1);
        let mut fake = Fake::new(4, 0);
        assert_eq!(fit(&mut fake, "c", 4), Ok(None));
        assert_eq!(fake.asked, 3);
    }

    /// Probe: Pillow 13.0.0 `getbbox` of 1,000,001 characters.
    #[test]
    fn a_text_over_the_limit_is_refused_after_the_font_loads() {
        let fonts = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/corpus/fonts");
        let long = "x".repeat(1_000_001);
        let measured =
            |font: &str| load_font(&fonts.join(font), 1).and_then(|mut sized| sized.bbox(&long));
        assert_eq!(
            measured("DejaVuSans.ttf").unwrap_err().to_string(),
            "too many characters in string"
        );
        assert_eq!(
            measured("zz-no-such.ttf").unwrap_err().to_string(),
            "cannot open resource"
        );
    }

    /// Probe: python-pptx 1.0.2 loads the font of a path object it has not seen.
    #[test]
    fn a_later_search_measures_the_file_as_it_is_then() {
        let fonts = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/corpus/fonts");
        let path = std::env::temp_dir().join(format!("rusty-pptx-fit-{}.ttf", std::process::id()));
        let found = ["DejaVuSans.ttf", "Carlito-Regular.ttf"].map(|font| {
            std::fs::copy(fonts.join(font), &path).unwrap();
            best_fit_font_size("MMMM", (800_000, 1_000_000_000), 18, &path).ok()
        });
        let _ = std::fs::remove_file(&path);
        assert_eq!(found, [None, Some(Some(18))]);
    }

    #[test]
    fn a_measurement_error_ends_the_search() {
        struct Broken;
        impl Measure for Broken {
            type Error = &'static str;
            fn words(&mut self) -> Result<Words, &'static str> {
                Ok(Words::split("a"))
            }
            fn rendered_size(&mut self, _: &str, _: u64) -> Result<(i64, i64), &'static str> {
                Err("broken")
            }
            fn fits_width(&mut self, _: i64) -> Result<bool, &'static str> {
                Ok(true)
            }
            fn fits_height(&mut self, _: i64, _: usize) -> Result<bool, &'static str> {
                Ok(true)
            }
        }
        assert_eq!(best_fit(3, &mut Broken), Err(FitError::Measure("broken")));
    }

    /// Probe: Pillow 13.0.0 `ImageFont.truetype(path, size)` on a missing path, a directory,
    /// an empty file and DejaVu Sans.
    #[test]
    fn loading_words_the_failure_as_pillow_does() {
        let fonts = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/corpus/fonts");
        let dejavu = fonts.join("DejaVuSans.ttf");
        let missing = fonts.join("zz-no-such.ttf");
        let empty =
            std::env::temp_dir().join(format!("rusty-pptx-empty-{}.ttf", std::process::id()));
        std::fs::write(&empty, b"").unwrap();
        let cases: [(&Path, u64, Option<&str>); 9] = [
            (&dejavu, 12, None),
            (&dejavu, 65535, None),
            (&dejavu, 65536, Some("invalid pixel size")),
            (&dejavu, 1 << 32, Some("invalid pixel size")),
            (&missing, 12, Some("cannot open resource")),
            (&missing, 65536, Some("cannot open resource")),
            (&missing, 1 << 32, Some("cannot open resource")),
            (&fonts, 12, Some("unknown file format")),
            (&empty, 12, Some("unknown file format")),
        ];
        let got: Vec<Option<String>> = cases
            .iter()
            .map(|(path, size, _)| load_font(path, *size).err().map(|e| e.to_string()))
            .collect();
        let _ = std::fs::remove_file(&empty);
        let wanted: Vec<Option<String>> = cases.iter().map(|c| c.2.map(str::to_owned)).collect();
        assert_eq!(got, wanted);
    }

    #[test]
    fn sizes_past_32_bits_are_invalid_pixel_sizes() {
        let error = pixel_size(1 << 32).unwrap_err();
        assert_eq!(error.to_string(), "invalid pixel size");
        assert_eq!(pixel_size(u64::from(u32::MAX)).unwrap(), u32::MAX);
    }
}
