//! Text extents as Pillow 13.0.0 measures them with its BASIC layout.
//!
//! python-pptx sizes text with `ImageFont.truetype(path, size).getbbox(text)`. Pillow
//! loads each glyph with `FT_LOAD_DEFAULT` from the FreeType 2.14.3 it bundles, adds
//! legacy `kern` table kerning, and reports the union of the hinted control boxes and
//! the pen line. The hinted outlines come from skrifa's TrueType interpreter, which
//! the vendored patch brings to FreeType 2.14.3.

use std::collections::HashMap;
use std::ffi::OsString;
use std::fmt;
use std::path::Path;
use std::sync::{Arc, LazyLock, Mutex, OnceLock, Weak};

use skrifa::instance::{LocationRef, Size};
use skrifa::outline::{
    DrawError, DrawSettings, Engine, GlyphStyles, HintingInstance, HintingOptions,
    OutlineGlyphCollection, OutlinePen, TwilightAccess, TwilightPool,
};
use skrifa::raw::tables::glyf::bytecode::{HintErrorKind, Opcode};
use skrifa::{FontRef, GlyphId, MetadataProvider};

use super::bytes::Bytes;
use super::cff::GlyphFrame;
use super::cff_interp::Runner;
use super::sbit::Failure;
use super::sfnt::{Face, error};

#[derive(Debug)]
pub enum FontError {
    Io(std::io::Error),
    InvalidSize(u32),
    /// What Pillow raises as `OSError`, carrying FreeType's error string.
    FreeType(String),
    /// What Pillow raises as `ValueError` for a text over [`MAX_STRING_LENGTH`].
    TooManyCharacters,
}

/// `ImageFont.MAX_STRING_LENGTH`.
const MAX_STRING_LENGTH: usize = 1_000_000;

impl fmt::Display for FontError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            FontError::Io(e) => write!(f, "{e}"),
            FontError::InvalidSize(size) => {
                write!(f, "font size must be greater than 0, not {size}")
            }
            FontError::FreeType(msg) => f.write_str(msg),
            FontError::TooManyCharacters => f.write_str("too many characters in string"),
        }
    }
}

impl std::error::Error for FontError {}

impl From<std::io::Error> for FontError {
    fn from(e: std::io::Error) -> Self {
        FontError::Io(e)
    }
}

/// `(left, top, right, bottom)` in pixels, as `FreeTypeFont.getbbox` returns it.
#[derive(Copy, Clone, Debug, Default, PartialEq, Eq)]
pub struct BBox {
    pub left: i64,
    pub top: i64,
    pub right: i64,
    pub bottom: i64,
}

/// An sfnt header with no tables.
static NO_TABLES: [u8; 12] = [0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];

/// A TrueType font file, parsed once and measured at any number of sizes.
#[derive(Clone)]
pub struct Font(Arc<FontData>);

struct FontData {
    face: Arc<Face>,
    kern: Kern,
    /// The face's tables in a file of their own, for the automatic hinter, which reads
    /// them by tag; made when the first size of a face FreeType autohints needs it.
    view: OnceLock<Vec<u8>>,
    /// The style of each glyph for the automatic hinter, the same at every size.
    styles: OnceLock<GlyphStyles>,
}

impl Font {
    /// `ImageFont.truetype(path, size)`: the file is mapped, not read, as FreeType reads
    /// a face from its stream.
    pub fn open(path: &Path) -> Result<Font, FontError> {
        let file = std::fs::File::open(path)?;
        Font::new(Bytes::map(&file)?, true)
    }

    /// `ImageFont.truetype` on the bytes of a font file: what FreeType's loader
    /// refuses is refused here with its message.
    pub fn from_bytes(data: Vec<u8>) -> Result<Font, FontError> {
        // Pillow does not hand FreeType an empty buffer.
        if data.is_empty() {
            return Err(FontError::FreeType("cannot open resource".into()));
        }
        Font::new(Bytes::from_vec(data), false)
    }

    fn new(data: Bytes, by_path: bool) -> Result<Font, FontError> {
        let face = Face::load(data, by_path).map_err(|e| FontError::FreeType(e.into()))?;
        let kern = Kern::parse(face.table(b"kern"));
        Ok(Font(Arc::new(FontData {
            face: Arc::new(face),
            kern,
            view: OnceLock::new(),
            styles: OnceLock::new(),
        })))
    }

    /// `FT_Get_Char_Index` with the Unicode charmap `FT_Open_Face` selected.
    pub fn glyph_index(&self, code: u32) -> u32 {
        self.0.face.char_index(code)
    }

    /// The outlines of the face. Every table comes from the face's own directory: the
    /// interpreter reads none through the `FontRef`, which then stands empty, and the
    /// automatic hinter reads the face's tables in a file made of them.
    ///
    /// A PostScript face takes its charstrings from `source`, that of one sized font.
    fn outlines_with(
        &self,
        source: Option<Arc<Runner>>,
    ) -> Result<OutlineGlyphCollection<'_>, FontError> {
        let unreadable = || FontError::FreeType(error::INVALID_TABLE.into());
        let face = &self.0.face;
        if face.is_cff() {
            let view = self.0.view.get_or_init(|| face.sfnt_view());
            let font = FontRef::new(view).map_err(|_| unreadable())?;
            return match source {
                Some(source) => OutlineGlyphCollection::with_cff_source(&font, source),
                None => Some(font.outline_glyphs()),
            }
            .ok_or_else(unreadable);
        }
        let tables: &[u8] = if face.autohinted() {
            self.0.view.get_or_init(|| face.sfnt_view())
        } else {
            &NO_TABLES
        };
        let font = FontRef::new(tables).map_err(|_| unreadable())?;
        OutlineGlyphCollection::with_face(&font, face.clone(), face.data()).ok_or_else(unreadable)
    }

    /// The font at `size` pixels per em, as `ImageFont.truetype(path, size)`.
    ///
    /// Like Pillow's `FreeTypeFont`, the result keeps FreeType's hinting state:
    /// glyph programs that write the twilight zone change how later glyphs are
    /// hinted, in this call and in later ones.
    pub fn at_size(&self, size: u32) -> Result<SizedFont, FontError> {
        self.at_fractional_size(f64::from(size))
    }

    /// Load using FreeType's 26.6 point-size precision.
    pub fn at_fractional_size(&self, requested: f64) -> Result<SizedFont, FontError> {
        if !requested.is_finite() || requested * 64.0 > i64::MAX as f64 {
            return Err(FontError::FreeType("invalid ppem value".into()));
        }
        if requested > f64::from(u32::MAX) {
            return Err(FontError::FreeType("invalid pixel size".into()));
        }
        let size_26_6 = (requested * 64.0) as i64;
        let size = ((size_26_6 + 32) >> 6) as u32;
        if size_26_6 <= 0 {
            return Err(FontError::InvalidSize(size));
        }
        if size == 0 {
            return Err(FontError::FreeType("invalid ppem value".into()));
        }
        // A face that is only bitmaps takes the sizes of its strikes.
        if !self.0.face.accepts_pixel_size(size) {
            return Err(FontError::FreeType("invalid pixel size".into()));
        }
        let face = &self.0.face;
        let strike = face.strike_for(size);
        // An `OTTO` face with an `sbix` table is not scalable, and its driver answers a
        // request that names no strike with no metrics: glyphs load unscaled, and at a
        // strike's size they load as if a unit were 1/64 pixel (`FT_Select_Metrics`).
        let cff_bitmaps = face.is_cff() && !face.is_scalable();
        // FT_Request_Metrics refuses a ppem that does not fit FT_UShort.
        if size > u32::from(u16::MAX) && !cff_bitmaps {
            return Err(FontError::FreeType("invalid pixel size".into()));
        }
        // A face with bitmaps only never draws an outline.
        let cff = face
            .cff_source()
            .map(|source| Arc::new(source.with_fresh_cache()));
        let hinter = if cff_bitmaps {
            match strike {
                Some(_) => new_hinter(
                    &self.outlines_with(cff.clone())?,
                    f32::from(face.units_per_em()) / 64.0,
                    None,
                ),
                None => Err(String::new()),
            }
        } else if face.is_scalable() {
            let outlines = self.outlines_with(cff.clone())?;
            let styles = face.autohinted().then(|| {
                self.0
                    .styles
                    .get_or_init(|| GlyphStyles::new(&outlines))
                    .clone()
            });
            new_hinter(&outlines, size_26_6 as f32 / 64.0, styles)
        } else {
            Err(String::new())
        };
        let (ppem, scale) = match (cff_bitmaps, strike) {
            (true, Some(_)) => (i64::from(size), 1 << 16),
            (true, None) => (0, 1 << 16),
            (false, _) => (
                i64::from(size),
                div_fix(size_26_6, i64::from(face.units_per_em())),
            ),
        };
        Ok(SizedFont {
            font: self.clone(),
            hinter,
            cff,
            ppem,
            scale,
            unscaled: cff_bitmaps && strike.is_none(),
            strike,
            bitmaps: HashMap::new(),
            memo: Memo::new(MEMO_BUDGET),
        })
    }
}

/// Loads remembered per glyph that read the twilight zone. Damaged programs
/// that rewrite what they read rarely repeat a load; sound ones repeat the first.
const LOADS_PER_GLYPH: usize = 8;

/// What one `SizedFont` remembers of its glyph loads, as `Memo` counts it, before
/// it forgets them all. python-pptx keeps one per (font, size) for the life of
/// the process, and a Pillow `FreeTypeFont` measures about 0.5 MB.
const MEMO_BUDGET: usize = 256 << 10;

/// One Pillow `FreeTypeFont`: a font at one size, with FreeType's hinting state.
pub struct SizedFont {
    font: Font,
    hinter: Result<HintingInstance, String>,
    /// The charstring source of this face: its FDSelect range cache is FreeType's `FT_Face`
    /// state, which a font at another size does not share.
    cff: Option<Arc<Runner>>,
    ppem: i64,
    scale: i64,
    /// The strike `FT_Request_Size` selected, whose bitmaps replace outlines.
    strike: Option<usize>,
    /// The face has no metrics at this size and its outlines load as they are drawn.
    unscaled: bool,
    /// What loading each glyph's bitmap gave; `None` where outlines are used.
    bitmaps: HashMap<u32, Result<Option<Glyph>, &'static str>>,
    memo: Memo,
}

fn new_hinter(
    outlines: &OutlineGlyphCollection<'_>,
    ppem: f32,
    styles: Option<GlyphStyles>,
) -> Result<HintingInstance, String> {
    let engine = styles.map_or(Engine::AutoFallback, |styles| Engine::Auto(Some(styles)));
    // FreeType runs fpgm and prep at the first glyph load and fails every
    // load after a failure there, so the error waits for a glyph.
    HintingInstance::new(
        outlines,
        Size::new(ppem),
        LocationRef::default(),
        HintingOptions {
            engine,
            ..HintingOptions::default()
        },
    )
    .map(|mut hinter| {
        hinter.set_persistent_twilight(true);
        hinter
    })
    .map_err(|e| freetype_message(&e))
}

/// A glyph and the subfont of its charstring: FreeType's loader depends on both.
type Key = (u32, u8);

/// Glyph loads already made at one size. Forgetting any of them only costs
/// time: the load runs again and gives the same result.
struct Memo {
    /// Loads that read neither the twilight zone nor the flags FreeType's loader
    /// keeps, so they repeat whatever those hold.
    plain: HashMap<Key, Plain>,
    /// Earlier loads of each other glyph, newest last, with what each read from
    /// the twilight zone and the loader's flags and left there.
    twilight: HashMap<Key, Vec<Load>>,
    pool: TwilightPool,
    bytes: usize,
    budget: usize,
    /// How often glyph programs had rewritten the control value table when these
    /// loads were made.
    cvt_changes: u64,
}

struct Plain {
    glyph: Packed,
    /// The flags the load left in the loader's slot.
    flags: Box<[u8]>,
}

struct Load {
    access: TwilightAccess,
    glyph: Packed,
}

/// A memoized `Glyph`, keeping full 64-bit precision so replaying a load never drops range checks.
#[derive(Copy, Clone)]
struct Packed {
    advance: i64,
    cbox: [i64; 4],
}

impl Packed {
    fn new(glyph: Glyph) -> Packed {
        let (x0, y0, x1, y1) = glyph.cbox;
        Packed {
            advance: glyph.advance,
            cbox: [x0, y0, x1, y1],
        }
    }

    fn glyph(self) -> Glyph {
        let [x0, y0, x1, y1] = self.cbox;
        Glyph {
            advance: self.advance,
            cbox: (x0, y0, x1, y1),
        }
    }
}

impl Memo {
    fn new(budget: usize) -> Self {
        Memo {
            plain: HashMap::new(),
            twilight: HashMap::new(),
            pool: TwilightPool::default(),
            bytes: 0,
            budget,
            cvt_changes: 0,
        }
    }

    /// Drops every load made before the control value table last changed.
    fn forget_before(&mut self, cvt_changes: u64) {
        if self.cvt_changes != cvt_changes {
            *self = Memo::new(self.budget);
            self.cvt_changes = cvt_changes;
        }
    }

    /// The glyph an earlier load of `gid` made under the state the hinter holds now,
    /// with that load's effects on the hinter applied.
    fn find(&self, hinter: &HintingInstance, key: Key) -> Option<Glyph> {
        if let Some(plain) = self.plain.get(&key) {
            hinter.apply_slot_flags(&plain.flags);
            return Some(plain.glyph.glyph());
        }
        let load = self
            .twilight
            .get(&key)?
            .iter()
            .rev()
            .find(|load| hinter.twilight_matches(&load.access))?;
        hinter.apply_twilight(&load.access);
        Some(load.glyph.glyph())
    }

    fn insert(&mut self, key: Key, access: TwilightAccess, glyph: Glyph) {
        if self.budget == 0 {
            return;
        }
        if self.bytes + self.pool.bytes() > self.budget {
            let changes = self.cvt_changes;
            *self = Memo::new(self.budget);
            self.cvt_changes = changes;
        }
        let glyph = Packed::new(glyph);
        if access.is_empty() {
            let flags: Box<[u8]> = access.slot_flags().into();
            self.bytes += size_of::<(Key, Plain)>() + flags.len();
            self.plain.insert(key, Plain { glyph, flags });
            return;
        }
        let load = Load {
            access: self.pool.intern(access),
            glyph,
        };
        let loads = self.twilight.entry(key).or_default();
        if loads.len() == LOADS_PER_GLYPH {
            self.bytes -= size_of::<Load>() + loads.remove(0).access.unshared_bytes();
        }
        self.bytes += size_of::<Load>() + load.access.unshared_bytes();
        loads.push(load);
    }
}

/// One glyph load by the hinting instance, and what it read from and left in the
/// twilight zone.
fn run_load(
    hinter: &HintingInstance,
    outlines: &OutlineGlyphCollection<'_>,
    gid: u32,
    hmtx: Hmtx,
    frame: Option<GlyphFrame>,
    scale: i64,
    cff: Option<&Runner>,
) -> (Result<Glyph, FontError>, Option<TwilightAccess>) {
    let glyph = match outlines.try_get(GlyphId::new(gid)) {
        Ok(glyph) => glyph,
        Err(e) => return (Err(FontError::FreeType(freetype_message(&e))), None),
    };
    let mut cbox = ControlBox {
        postscript: cff.is_some(),
        frame: frame.filter(|frame| !frame.is_identity()),
        ..ControlBox::default()
    };
    if !hinter.is_glyf_interpreter() {
        let mut drawn = glyph.draw(DrawSettings::hinted(hinter, false), &mut cbox);
        let too_big = matches!(&drawn, Err(DrawError::FreeType(m)) if *m == error::GLYPH_TOO_BIG);
        if too_big {
            // `cff_slot_load` draws the glyph again unhinted, in font units, and scales it
            // after the font matrix.
            cbox.bounds = None;
            cbox.start = None;
            cbox.unhinted_scale = Some(scale);
            drawn = glyph.draw(
                DrawSettings::unhinted(Size::unscaled(), LocationRef::default()),
                &mut cbox,
            );
        }
        let loaded = drawn
            .map_err(|e| FontError::FreeType(freetype_message(&e)))
            .and_then(|metrics| {
                let advance = match (hmtx.advance, hmtx.preferred, metrics.advance_width) {
                    (Some(advance), true, _) => advance,
                    (_, _, _) if cff.is_some() => {
                        // The glyph's own width, scaled and rounded to whole pixels as
                        // FT_Load_Glyph hands it out.
                        let units = cff.map_or(0, Runner::advance);
                        mul_fix(units, scale).wrapping_add(32) & !63
                    }
                    (Some(advance), _, None) => advance,
                    (_, _, Some(advance)) => to_26dot6(advance),
                    (None, _, None) => return Err(FontError::FreeType("invalid outline".into())),
                };
                Ok(Glyph {
                    advance,
                    cbox: cbox.pixels(),
                })
            });
        return (loaded, Some(TwilightAccess::default()));
    }
    hinter.start_twilight_log();
    let drawn = glyph.with_hinted_glyf_outline(hinter, false, None, |scaled, advance| {
        for point in scaled.points.iter() {
            cbox.add(i64::from(point.x.to_bits()), i64::from(point.y.to_bits()));
        }
        Ok(advance)
    });
    let access = hinter.finish_twilight_log();
    let loaded = drawn
        .map(|advance| Glyph {
            advance: i64::from(advance),
            cbox: cbox.pixels(),
        })
        .map_err(|e| FontError::FreeType(freetype_message(&e)));
    (loaded, access)
}

#[derive(Copy, Clone)]
struct Hmtx {
    advance: Option<i64>,
    preferred: bool,
}

#[derive(Copy, Clone)]
struct Glyph {
    advance: i64,
    cbox: (i64, i64, i64, i64),
}

impl SizedFont {
    /// `glyph->x_scale` of `cff_slot_load`: the size's scale, multiplied by the ratio of the
    /// units per em of the top font and of the subfont of `gid`.
    fn cff_scale(&self, gid: u32) -> i64 {
        match self.cff.as_ref().map(|cff| cff.frame(gid)) {
            Some(frame) if frame.top_upm != frame.sub_upm => {
                mul_div(self.scale, frame.top_upm, frame.sub_upm)
            }
            _ => self.scale,
        }
    }

    /// The advance FreeType's loaders take from `hmtx` when the face has horizontal
    /// metrics: scaled and rounded to whole pixels. The `cff` driver prefers it to the
    /// width of the charstring; for the other faces it stands where the hinter gives none.
    fn hmtx(&self, gid: u32) -> Hmtx {
        let face = &self.font.0.face;
        let frame = self.cff.as_ref().map(|cff| cff.frame(gid));
        Hmtx {
            advance: face.has_h_metrics().then(|| {
                let (_, advance) = face.glyph_h_metrics(gid);
                let (advance, scale) = match frame {
                    Some(frame) => (
                        mul_fix(i64::from(advance), frame.matrix[0]).wrapping_add(frame.offset[0]),
                        if frame.top_upm == frame.sub_upm {
                            self.scale
                        } else {
                            mul_div(self.scale, frame.top_upm, frame.sub_upm)
                        },
                    ),
                    None => (i64::from(advance), self.scale),
                };
                (mul_fix(advance, scale).wrapping_add(32)) & !63
            }),
            preferred: face.is_cff(),
        }
    }

    /// The glyph `TT_Load_Glyph` takes from the selected strike, where it has one.
    /// A face that is not scalable has nothing else to take; a scalable one draws the
    /// outline of a glyph whose bitmap cannot be loaded.
    fn bitmap_glyph(&mut self, gid: u32) -> Result<Option<Glyph>, &'static str> {
        let Some(strike) = self.strike else {
            return Ok(None);
        };
        if let Some(cached) = self.bitmaps.get(&gid) {
            return *cached;
        }
        let face = &self.font.0.face;
        let scalable = face.is_scalable();
        // (left, top, width, rows, advance in 26.6) of what `load_sbit_image` leaves in the slot.
        let slot = match face.strike_bitmap(strike, gid, self.ppem as u16) {
            Ok(b) => Ok(Some((b.left, b.top, b.width, b.rows, b.advance * 64))),
            Err(_) if scalable || face.is_cff() => Ok(None),
            // A glyph with no bitmap in a face with bitmaps only is a space.
            Err(Failure::Missing) if face.has_hmtx() => {
                let (_, advance) = face.glyph_h_metrics(gid);
                Ok(Some((0, 0, 0, 0, mul_fix(i64::from(advance), self.scale))))
            }
            Err(Failure::Missing) => Err("missing bitmap in strike"),
            Err(Failure::Error(message)) => Err(message),
        };
        let loaded = slot.map(|slot| {
            slot.map(|(mut left, mut top, width, rows, mut advance)| {
                // The `cff` driver takes the bitmap as it is; `TT_Load_Glyph` goes on to the outline's
                // linear advance and, for `sbix`, the contour's bearing.
                if !face.is_cff() && (scalable || face.has_sbix()) {
                    let header = face.loader_header(gid);
                    let linear = header.map_or(0, |h| i64::from(h.advance));
                    // The bitmap of an `sbix` glyph that has a contour hangs from the
                    // corner of the contour's box.
                    if let Some(h) = header.filter(|h| face.strikes_are_sbix() && h.contours > 0) {
                        left += mul_fix(i64::from(h.left_bearing), self.scale) >> 6;
                        top += mul_fix(i64::from(h.y_min), self.scale) >> 6;
                    }
                    if advance == 0 && linear != 0 {
                        advance = mul_fix(linear, self.scale);
                    }
                }
                Glyph {
                    advance,
                    cbox: (left, top - rows, left + width, top),
                }
            })
        });
        self.bitmaps.insert(gid, loaded);
        loaded
    }

    /// `FT_Load_Glyph` at a size with no metrics: FreeType sets `FT_LOAD_NO_SCALE`, so the
    /// outline stays in font units, which the control box reads as 26.6, and the advance is
    /// the unscaled one.
    fn load_unscaled(
        &self,
        outlines: &OutlineGlyphCollection<'_>,
        gid: u32,
    ) -> Result<Glyph, FontError> {
        let glyph = outlines
            .try_get(GlyphId::new(gid))
            .map_err(|e| FontError::FreeType(freetype_message(&e)))?;
        let mut cbox = ControlBox {
            frame: self
                .cff
                .as_ref()
                .map(|cff| cff.frame(gid))
                .filter(|frame| !frame.is_identity()),
            ..ControlBox::default()
        };
        let mut units = UnitBox(&mut cbox);
        let drawn = glyph
            .draw(
                DrawSettings::unhinted(Size::unscaled(), LocationRef::default()),
                &mut units,
            )
            .map_err(|e| FontError::FreeType(freetype_message(&e)))?;
        let face = &self.font.0.face;
        let advance = if face.has_h_metrics() {
            i64::from(face.glyph_h_metrics(gid).1)
        } else {
            match drawn.advance_width {
                Some(width) => width.round() as i64,
                None => return Err(FontError::FreeType("invalid outline".into())),
            }
        };
        Ok(Glyph {
            advance,
            cbox: cbox.pixels(),
        })
    }

    /// `FT_Load_Glyph(face, gid, FT_LOAD_DEFAULT)`.
    fn load(
        &mut self,
        outlines: Option<&OutlineGlyphCollection<'_>>,
        gid: u32,
    ) -> Result<Glyph, FontError> {
        // tt_glyph_load checks the index before running fpgm or prep.
        if gid >= self.font.0.face.num_glyphs() {
            return Err(FontError::FreeType("invalid argument".into()));
        }
        if let Some(glyph) = self
            .bitmap_glyph(gid)
            .map_err(|m| FontError::FreeType(m.into()))?
        {
            return Ok(glyph);
        }
        let outlines =
            outlines.ok_or_else(|| FontError::FreeType(error::INVALID_ARGUMENT.into()))?;
        if self.unscaled {
            return self.load_unscaled(outlines, gid);
        }
        let hinter = self
            .hinter
            .as_ref()
            .map_err(|e| FontError::FreeType(e.clone()))?;
        let cvt_changes = hinter.cvt_changes();
        self.memo.forget_before(cvt_changes);
        let memoize = !self.cff.as_ref().is_some_and(|cff| cff.has_fd_cache());
        let key = (gid, self.cff.as_ref().map_or(0, |cff| cff.fd_index(gid)));
        if memoize && let Some(glyph) = self.memo.find(hinter, key) {
            return Ok(glyph);
        }
        let (loaded, access) = run_load(
            hinter,
            outlines,
            gid,
            self.hmtx(gid),
            self.cff.as_ref().map(|cff| cff.frame(gid)),
            self.cff_scale(gid),
            self.cff.as_deref(),
        );
        let glyph = loaded?;
        // A glyph program that rewrote the control value table changed what every
        // load, its own included, would compute from now on.
        if hinter.cvt_changes() != cvt_changes {
            self.memo.forget_before(hinter.cvt_changes());
        } else if let (true, Some(access)) = (
            memoize && !self.cff.as_ref().is_some_and(|cff| cff.used_random()),
            access,
        ) {
            self.memo.insert(key, access, glyph);
        }
        Ok(glyph)
    }

    /// The advance and the control box, both in 26.6, of one glyph hinted by the
    /// automatic hinter or the CFF engine; for comparing glyph by glyph with FreeType.
    #[cfg(any(test, feature = "test-hooks"))]
    pub fn debug_glyph(&self, gid: u32) -> Result<(i64, [i64; 4]), FontError> {
        if gid >= self.font.0.face.num_glyphs() {
            return Err(FontError::FreeType("invalid argument".into()));
        }
        let outlines = self.font.outlines_with(self.cff.clone())?;
        let hinter = self
            .hinter
            .as_ref()
            .map_err(|e| FontError::FreeType(e.clone()))?;
        let glyph = outlines
            .try_get(GlyphId::new(gid))
            .map_err(|e| FontError::FreeType(freetype_message(&e)))?;
        let mut cbox = ControlBox {
            postscript: self.cff.is_some(),
            ..ControlBox::default()
        };
        let metrics = glyph
            .draw(DrawSettings::hinted(hinter, false), &mut cbox)
            .map_err(|e| FontError::FreeType(freetype_message(&e)))?;
        let hmtx = self.hmtx(gid);
        let advance = match (hmtx.advance, hmtx.preferred, metrics.advance_width) {
            (Some(advance), true, _) | (Some(advance), _, None) => advance,
            (_, _, Some(advance)) => to_26dot6(advance),
            (None, _, None) => return Err(FontError::FreeType("invalid outline".into())),
        };
        let [x0, y0, x1, y1] = cbox.bounds.map_or([0; 4], |b| [b.0, b.1, b.2, b.3]);
        Ok((advance, [x0, y0, x1, y1]))
    }

    /// The points the pen of `debug_glyph` receives, in 26.6.
    #[cfg(any(test, feature = "test-hooks"))]
    pub fn debug_points(&self, gid: u32) -> Result<Vec<(i64, i64)>, FontError> {
        struct Points(Vec<(i64, i64)>);
        impl OutlinePen for Points {
            fn move_to(&mut self, x: f32, y: f32) {
                self.0.push((to_26dot6(x), to_26dot6(y)));
            }
            fn line_to(&mut self, x: f32, y: f32) {
                self.0.push((to_26dot6(x), to_26dot6(y)));
            }
            fn quad_to(&mut self, cx0: f32, cy0: f32, x: f32, y: f32) {
                self.0.push((to_26dot6(cx0), to_26dot6(cy0)));
                self.0.push((to_26dot6(x), to_26dot6(y)));
            }
            fn curve_to(&mut self, cx0: f32, cy0: f32, cx1: f32, cy1: f32, x: f32, y: f32) {
                self.0.push((to_26dot6(cx0), to_26dot6(cy0)));
                self.0.push((to_26dot6(cx1), to_26dot6(cy1)));
                self.0.push((to_26dot6(x), to_26dot6(y)));
            }
            fn close(&mut self) {}
        }
        let outlines = self.font.outlines_with(self.cff.clone())?;
        let hinter = self
            .hinter
            .as_ref()
            .map_err(|e| FontError::FreeType(e.clone()))?;
        let glyph = outlines
            .try_get(GlyphId::new(gid))
            .map_err(|e| FontError::FreeType(freetype_message(&e)))?;
        let mut points = Points(Vec::new());
        glyph
            .draw(DrawSettings::hinted(hinter, false), &mut points)
            .map_err(|e| FontError::FreeType(freetype_message(&e)))?;
        Ok(points.0)
    }

    /// FreeType's `FT_Get_Kerning` in `FT_KERNING_DEFAULT` mode, in 26.6.
    fn kerning(&self, left: u32, right: u32) -> i64 {
        let mut delta = mul_fix(self.font.0.kern.value(left, right), self.scale);
        if self.ppem < 25 {
            delta = mul_div(delta, self.ppem, 25);
        }
        (delta + 32) & !63
    }

    /// `FreeTypeFont.getbbox(text)` with the BASIC layout and the default `la` anchor.
    ///
    /// Pillow loads every glyph twice, in text order: once for the advances
    /// (`text_layout_fallback`) and once for the control boxes
    /// (`bounding_box_and_anchors`).
    pub fn bbox(&mut self, text: &str) -> Result<BBox, FontError> {
        self.bbox_within(text, Some(MAX_STRING_LENGTH))
    }

    /// [`SizedFont::bbox`] under another `ImageFont.MAX_STRING_LENGTH`, `None` for no limit.
    pub fn bbox_within(&mut self, text: &str, limit: Option<usize>) -> Result<BBox, FontError> {
        // Counted only when the bytes could hold that many characters.
        if limit.is_some_and(|limit| text.len() > limit && text.chars().count() > limit) {
            return Err(FontError::TooManyCharacters);
        }
        let font = self.font.clone();
        let gids: Vec<u32> = text
            .chars()
            .map(|c| font.0.face.char_index(c as u32))
            .collect();
        if gids.is_empty() {
            return Ok(BBox::default());
        }
        let outlines = (font.0.face.is_scalable() || font.0.face.is_cff())
            .then(|| font.outlines_with(self.cff.clone()))
            .transpose()?;
        let kerning = !self.font.0.kern.subtables.is_empty();
        let mut advances = Vec::with_capacity(gids.len());
        for i in 0..gids.len() {
            let glyph = self.load(outlines.as_ref(), gids[i])?;
            if kerning && i > 0 && gids[i - 1] != 0 && gids[i] != 0 {
                // Pillow adds the kerning in whole pixels to an advance kept in 26.6.
                advances[i - 1] += pixel(self.kerning(gids[i - 1], gids[i]));
            }
            advances.push(glyph.advance);
        }
        let (mut position, mut x_min, mut x_max, mut y_min, mut y_max) = (0i64, 0, 0, 0, 0);
        for (&gid, advance) in gids.iter().zip(&advances) {
            let px = pixel(position);
            position += advance;
            x_max = x_max.max(pixel(position));
            let glyph = self.load(outlines.as_ref(), gid)?;
            // FT_Get_Glyph keeps the advance in 16.16 and refuses one that does
            // not fit.
            if glyph.advance.abs() >= 0x8000 * 64 {
                return Err(FontError::FreeType("invalid argument".into()));
            }
            let (x0, y0, x1, y1) = glyph.cbox;
            x_max = x_max.max(x1 + px);
            x_min = x_min.min(x0 + px);
            y_max = y_max.max(y1);
            y_min = y_min.min(y0);
        }
        let face = &self.font.0.face;
        let ascender = match self.strike.filter(|_| !face.is_scalable()) {
            // `FT_Select_Metrics` of a face that is not scalable: the ppem in 26.6.
            Some(_) if face.is_cff() => self.ppem << 6,
            Some(strike) => face.strike_ascender(strike),
            None if face.is_cff() && !face.is_scalable() => 0,
            None => (mul_fix(face.ascender(), self.scale) + 63) & !63,
        };
        let y_anchor = pixel(ascender);
        Ok(BBox {
            left: x_min,
            top: y_anchor - y_max,
            right: x_max,
            bottom: y_anchor - y_min,
        })
    }

    /// python-pptx `text.layout._rendered_size` with this font: the extent in EMU.
    pub fn rendered_size(&mut self, text: &str) -> Result<(i64, i64), FontError> {
        self.rendered_size_within(text, Some(MAX_STRING_LENGTH))
    }

    /// [`SizedFont::rendered_size`] under another `ImageFont.MAX_STRING_LENGTH`.
    pub fn rendered_size_within(
        &mut self,
        text: &str,
        limit: Option<usize>,
    ) -> Result<(i64, i64), FontError> {
        let bbox = self.bbox_within(text, limit)?;
        let emu = |px: i64| (px as f64 / 72.0 * 914400.0) as i64;
        Ok((emu(bbox.right - bbox.left), emu(bbox.bottom - bbox.top)))
    }
}

/// The FreeType error string Pillow would raise as `OSError` for `error`.
fn freetype_message(error: &DrawError) -> String {
    let DrawError::HintingFailed(hint) = error else {
        return match error {
            DrawError::GlyphNotFound(_) => "invalid glyph index",
            DrawError::InvalidAnchorPoint(..) | DrawError::InvalidComponent(_) => {
                "invalid composite glyph"
            }
            DrawError::FreeType(message) => message,
            DrawError::InsufficientMemory => "out of memory",
            _ => "invalid outline",
        }
        .into();
    };
    use HintErrorKind::*;
    match hint.kind {
        UnexpectedEndOfBytecode | DefinitionTooLarge => "code overflow",
        UnhandledOpcode(Opcode::DEBUG) => "found debug opcode",
        UnhandledOpcode(_) => "invalid opcode",
        DefinitionInGlyphProgram => "found FDEF or IDEF opcode in glyf bytecode",
        NestedDefinition => "nested DEFS",
        TooManyDefinitions if hint.opcode == Some(Opcode::IDEF) => {
            "too many instruction definitions"
        }
        TooManyDefinitions => "too many function definitions",
        ValueStackOverflow | CallStackOverflow => "stack overflow",
        ValueStackUnderflow => "too few arguments",
        CallStackUnderflow => "found ENDF opcode in execution stream",
        DivideByZero => "division by zero",
        ExceededExecutionBudget => "execution context too long",
        InvalidStackValue(_) | NegativeLoopCounter | InvalidJump => "bad argument",
        _ => "invalid reference",
    }
    .into()
}

/// What tells a font file that changed since a size of it was loaded: its size, its
/// modification time and, where there is one, its identity.
#[derive(PartialEq, Eq)]
struct Stamp {
    len: u64,
    modified: Option<std::time::SystemTime>,
    #[cfg(unix)]
    identity: (u64, u64),
}

impl Stamp {
    fn of(file: &std::fs::File) -> std::io::Result<Stamp> {
        let meta = file.metadata()?;
        #[cfg(unix)]
        let identity = {
            use std::os::unix::fs::MetadataExt;
            (meta.dev(), meta.ino())
        };
        Ok(Stamp {
            len: meta.len(),
            modified: meta.modified().ok(),
            #[cfg(unix)]
            identity,
        })
    }
}

/// The font of the file at `path`, sharing the bytes of one already open and unchanged. The
/// registry holds no font: the last size dropped frees it.
#[derive(Default)]
struct Opened {
    entries: HashMap<OsString, (Stamp, Weak<FontData>)>,
    insertions: usize,
}

static OPENED: LazyLock<Mutex<Opened>> = LazyLock::new(Mutex::default);

pub(super) fn open_shared(path: &Path) -> Result<Font, FontError> {
    let file = std::fs::File::open(path)?;
    let stamp = Stamp::of(&file)?;
    let mut opened = OPENED
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    if let Some((kept, font)) = opened.entries.get(path.as_os_str())
        && *kept == stamp
        && let Some(font) = font.upgrade()
    {
        return Ok(Font(font));
    }
    // Retain at most a small batch of expired paths while keeping live fonts shared.
    opened.insertions += 1;
    if opened.insertions == 64 {
        opened
            .entries
            .retain(|_, (_, font)| font.strong_count() != 0);
        opened.insertions = 0;
    }
    let font = Font::new(Bytes::map(&file)?, true)?;
    opened.entries.insert(
        path.as_os_str().to_owned(),
        (stamp, Arc::downgrade(&font.0)),
    );
    Ok(font)
}

/// The control box of a hinted outline: every point, on or off the curve, in pixels
/// rounded outwards, as `FT_Glyph_Get_CBox(FT_GLYPH_BBOX_PIXELS)`.
#[derive(Default)]
struct ControlBox {
    bounds: Option<(i64, i64, i64, i64)>,
    /// A PostScript outline: the start of a contour counts when something is drawn from it,
    /// as FreeType starts the contour at its first segment. A TrueType outline keeps every
    /// point, a contour of one among them.
    postscript: bool,
    start: Option<(i64, i64)>,
    /// The font matrix and offset FreeType applies to the outline of a CFF glyph.
    frame: Option<GlyphFrame>,
    /// The outline is in font units, as the engine gives it unhinted, and is scaled by this
    /// after the matrix.
    unhinted_scale: Option<i64>,
}

impl OutlinePen for ControlBox {
    fn move_to(&mut self, x: f32, y: f32) {
        let point = (self.coord(x), self.coord(y));
        if self.postscript {
            self.start = Some(point);
        } else {
            self.add(point.0, point.1);
        }
    }

    fn line_to(&mut self, x: f32, y: f32) {
        self.begin();
        self.add(self.coord(x), self.coord(y));
    }

    fn quad_to(&mut self, cx0: f32, cy0: f32, x: f32, y: f32) {
        self.begin();
        self.add(self.coord(cx0), self.coord(cy0));
        self.add(self.coord(x), self.coord(y));
    }

    fn curve_to(&mut self, cx0: f32, cy0: f32, cx1: f32, cy1: f32, x: f32, y: f32) {
        self.begin();
        self.add(self.coord(cx0), self.coord(cy0));
        self.add(self.coord(cx1), self.coord(cy1));
        self.add(self.coord(x), self.coord(y));
    }

    fn close(&mut self) {}
}

/// The points of an unscaled outline, whole font units, as 26.6 values.
struct UnitBox<'a>(&'a mut ControlBox);

impl OutlinePen for UnitBox<'_> {
    fn move_to(&mut self, x: f32, y: f32) {
        self.0.add(x.round() as i64, y.round() as i64);
    }

    fn line_to(&mut self, x: f32, y: f32) {
        self.move_to(x, y);
    }

    fn quad_to(&mut self, cx0: f32, cy0: f32, x: f32, y: f32) {
        self.move_to(cx0, cy0);
        self.move_to(x, y);
    }

    fn curve_to(&mut self, cx0: f32, cy0: f32, cx1: f32, cy1: f32, x: f32, y: f32) {
        self.move_to(cx0, cy0);
        self.move_to(cx1, cy1);
        self.move_to(x, y);
    }

    fn close(&mut self) {}
}

/// An `f32` coordinate in 26.6.
fn to_26dot6(v: f32) -> i64 {
    (f64::from(v) * 64.0).round() as i64
}

impl ControlBox {
    /// A pen coordinate as the outline holds it: 26.6, or whole font units where the engine
    /// drew unscaled (`ps_builder_add_point` drops the fraction of a 16.16 number scaled
    /// by 1/64).
    fn coord(&self, v: f32) -> i64 {
        if self.unhinted_scale.is_some() {
            ((f64::from(v) * 65536.0).round() as i64).wrapping_add(32) >> 16
        } else {
            to_26dot6(v)
        }
    }

    fn begin(&mut self) {
        if let Some((x, y)) = self.start.take() {
            self.add(x, y);
        }
    }

    fn add(&mut self, x: i64, y: i64) {
        let (x, y) = match self.frame {
            Some(frame) => (
                mul_fix(x, frame.matrix[0])
                    .wrapping_add(mul_fix(y, frame.matrix[2]))
                    .wrapping_add(frame.offset[0]),
                mul_fix(x, frame.matrix[1])
                    .wrapping_add(mul_fix(y, frame.matrix[3]))
                    .wrapping_add(frame.offset[1]),
            ),
            None => (x, y),
        };
        let (x, y) = match self.unhinted_scale {
            Some(scale) => (mul_fix(x, scale), mul_fix(y, scale)),
            None => (x, y),
        };
        self.bounds = Some(match self.bounds {
            None => (x, y, x, y),
            Some((x0, y0, x1, y1)) => (x0.min(x), y0.min(y), x1.max(x), y1.max(y)),
        });
    }

    fn pixels(&self) -> (i64, i64, i64, i64) {
        let Some((x0, y0, x1, y1)) = self.bounds else {
            return (0, 0, 0, 0);
        };
        let floor = |v: i64| (v & !63) >> 6;
        let ceil = |v: i64| ((v + 63) & !63) >> 6;
        (floor(x0), floor(y0), ceil(x1), ceil(y1))
    }
}

/// The format 0 horizontal subtables of a legacy `kern` table, accepted and searched
/// as FreeType's `tt_face_load_kern` and `tt_face_get_kerning` do.
struct Kern {
    subtables: Vec<KernSubtable>,
}

struct KernSubtable {
    overrides: bool,
    pairs: Vec<(u32, i16)>,
    ordered: bool,
}

impl Kern {
    fn parse(data: Option<&[u8]>) -> Kern {
        let mut subtables = Vec::new();
        let Some(d) = data.filter(|d| d.len() >= 4) else {
            return Kern { subtables };
        };
        let u16_at = |o: usize| u16::from_be_bytes([d[o], d[o + 1]]);
        let num_tables = usize::from(u16_at(2)).min(32);
        let mut p = 4;
        for _ in 0..num_tables {
            if p + 6 > d.len() {
                break;
            }
            let length = usize::from(u16_at(p + 2));
            let coverage = u16_at(p + 4);
            if length <= 6 + 8 {
                break;
            }
            let next = (p + length).min(d.len());
            if coverage >> 8 == 0 && coverage & 3 == 1 && p + 6 + 8 <= next {
                let start = p + 14;
                let num_pairs = usize::from(u16_at(p + 6)).min((next - start) / 6);
                let pairs: Vec<(u32, i16)> = (0..num_pairs)
                    .map(|i| {
                        let o = start + 6 * i;
                        let key = (u32::from(u16_at(o)) << 16) | u32::from(u16_at(o + 2));
                        (key, u16_at(o + 4) as i16)
                    })
                    .collect();
                let ordered = !pairs.is_empty() && pairs.windows(2).all(|w| w[0].0 <= w[1].0);
                subtables.push(KernSubtable {
                    overrides: coverage & 8 != 0,
                    pairs,
                    ordered,
                });
            }
            p = next;
        }
        Kern { subtables }
    }

    fn value(&self, left: u32, right: u32) -> i64 {
        let key = (left << 16) | right;
        let mut result = 0i64;
        for sub in &self.subtables {
            let found = if sub.ordered {
                binary_search(&sub.pairs, key)
            } else {
                sub.pairs.iter().find(|p| p.0 == key).map(|p| p.1)
            };
            if let Some(v) = found {
                if sub.overrides {
                    result = i64::from(v);
                } else {
                    result += i64::from(v);
                }
            }
        }
        result
    }
}

/// FreeType's bisection, which can land on any of several equal keys.
fn binary_search(pairs: &[(u32, i16)], key: u32) -> Option<i16> {
    let (mut min, mut max) = (0usize, pairs.len());
    while min < max {
        let mid = (min + max) >> 1;
        let (k, v) = pairs[mid];
        if k == key {
            return Some(v);
        }
        if k < key {
            min = mid + 1;
        } else {
            max = mid;
        }
    }
    None
}

/// Pillow's `PIXEL`: 26.6 to whole pixels, rounding half up.
fn pixel(x: i64) -> i64 {
    ((x + 32) & -64) >> 6
}

pub(super) fn mul_fix(a: i64, b: i64) -> i64 {
    let ab = a.wrapping_mul(b);
    ab.wrapping_add(0x8000).wrapping_sub(i64::from(ab < 0)) >> 16
}

pub(super) fn div_fix(a: i64, b: i64) -> i64 {
    let negative = (a < 0) != (b < 0);
    let (a, b) = (a.unsigned_abs(), b.unsigned_abs());
    let q = (((a << 16) + (b >> 1)) / b) as i64;
    if negative { -q } else { q }
}

fn mul_div(a: i64, b: i64, c: i64) -> i64 {
    let negative = ((a < 0) != (b < 0)) != (c < 0);
    let (a, b, c) = (a.unsigned_abs(), b.unsigned_abs(), c.unsigned_abs());
    let d = a
        .wrapping_mul(b)
        .wrapping_add(c >> 1)
        .checked_div(c)
        .map_or(0x7FFF_FFFF, |d| d as i64);
    if negative { d.wrapping_neg() } else { d }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(unix)]
    #[test]
    fn shared_registry_evicts_expired_paths_but_shares_live_fonts() {
        use std::os::unix::fs::symlink;
        let dir = std::env::temp_dir().join(format!("rusty-font-churn-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let original = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/corpus/fonts/Carlito-Regular.ttf")
            .canonicalize()
            .unwrap();
        let live_path = dir.join("live");
        symlink(&original, &live_path).unwrap();
        let live = open_shared(&live_path).unwrap();
        assert!(Arc::ptr_eq(&live.0, &open_shared(&live_path).unwrap().0));
        for i in 0..256 {
            let path = dir.join(format!("font-{i}"));
            symlink(&original, &path).unwrap();
            drop(open_shared(&path).unwrap());
            std::fs::remove_file(path).unwrap();
        }
        let registry = OPENED.lock().unwrap();
        let retained = registry
            .entries
            .keys()
            .filter(|p| Path::new(p).starts_with(&dir))
            .count();
        assert!(retained <= 64, "{retained} retained paths");
        drop(registry);
        assert!(Arc::ptr_eq(&live.0, &open_shared(&live_path).unwrap().0));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn pixel_rounds_half_up() {
        assert_eq!(
            [-33, -32, -1, 0, 31, 32, 95, 96].map(pixel),
            [-1, 0, 0, 0, 0, 1, 1, 2]
        );
    }

    #[test]
    fn fixed_point_helpers_round_like_freetype() {
        assert_eq!(mul_fix(546, div_fix(5 << 6, 1000)), 175);
        assert_eq!(mul_fix(-546, div_fix(5 << 6, 1000)), -175);
        assert_eq!(div_fix(12 << 6, 2048), 24576);
        assert_eq!(mul_div(-100, 7, 25), -28);
    }

    type Pair = (u16, u16, i16);

    fn kern_table(subtables: &[(u16, &[Pair])]) -> Vec<u8> {
        let mut out = vec![0, 0];
        out.extend((subtables.len() as u16).to_be_bytes());
        for (coverage, pairs) in subtables {
            let length = 14 + 6 * pairs.len() as u16;
            out.extend([0, 0]);
            out.extend(length.to_be_bytes());
            out.extend(coverage.to_be_bytes());
            out.extend((pairs.len() as u16).to_be_bytes());
            out.extend([0; 6]);
            for (l, r, v) in *pairs {
                out.extend(l.to_be_bytes());
                out.extend(r.to_be_bytes());
                out.extend(v.to_be_bytes());
            }
        }
        out
    }

    #[test]
    fn kern_adds_and_overrides_across_subtables() {
        let data = kern_table(&[
            (0x0001, &[(1, 2, -50), (3, 4, 10)]),
            (0x0001, &[(1, 2, -5)]),
            (0x0009, &[(3, 4, 7)]),
            (0x0003, &[(1, 2, -1000)]),
            (0x0101, &[(1, 2, -1000)]),
        ]);
        let kern = Kern::parse(Some(&data));
        assert_eq!(kern.subtables.len(), 3);
        assert_eq!(kern.value(1, 2), -55);
        assert_eq!(kern.value(3, 4), 7);
        assert_eq!(kern.value(2, 1), 0);
    }

    #[test]
    fn kern_unordered_pairs_use_linear_search() {
        let data = kern_table(&[(0x0001, &[(5, 5, 1), (1, 1, 2), (3, 3, 3)])]);
        let kern = Kern::parse(Some(&data));
        assert!(!kern.subtables[0].ordered);
        assert_eq!(kern.value(1, 1), 2);
    }

    // Probe of Pillow 13.0.0 on DejaVuSans.ttf: scripts/probe_font_sizes.py (65536 -> "invalid
    // pixel size"), scripts/probe_font_truncated_open.py ("not a font" -> "invalid stream operation").
    #[test]
    fn empty_text_and_zero_size() {
        let path =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/corpus/fonts/DejaVuSans.ttf");
        let font = Font::open(&path).unwrap();
        assert_eq!(font.at_size(12).unwrap().bbox("").unwrap(), BBox::default());
        assert!(matches!(font.at_size(0), Err(FontError::InvalidSize(0))));
        assert!(font.at_size(65535).is_ok());
        assert_eq!(
            font.at_size(65536).err().map(|e| e.to_string()),
            Some("invalid pixel size".into())
        );
        assert_eq!(
            Font::from_bytes(b"not a font".to_vec())
                .err()
                .map(|e| e.to_string()),
            Some("invalid stream operation".into())
        );
    }

    fn remembered(memo: &Memo) -> usize {
        memo.plain.len() + memo.twilight.values().map(Vec::len).sum::<usize>()
    }

    #[test]
    fn forgetting_loads_changes_no_result() {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/corpus/fonts/Carlito-Regular.ttf");
        let font = Font::open(&path).unwrap();
        let texts = ["Typography AV", "Ty", "ąęś Ωμέγα Привет", "AVAVAVAV", "Ty"];
        for size in [9, 12, 33] {
            let mut kept = font.at_size(size).unwrap();
            let mut forgetful = font.at_size(size).unwrap();
            forgetful.memo = Memo::new(0);
            for text in texts {
                assert_eq!(forgetful.bbox(text).unwrap(), kept.bbox(text).unwrap());
                assert_eq!(remembered(&forgetful.memo), 0);
            }
            assert!(remembered(&kept.memo) > 1);
        }
    }

    fn mini_with(name: &str, edits: &[(usize, u8)]) -> Font {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/corpus/mini")
            .join(name);
        let mut data = std::fs::read(path).unwrap();
        for &(at, value) in edits {
            data[at] = value;
        }
        Font::from_bytes(data).unwrap()
    }

    /// Remembering loads never changes a result, for CID-keyed faces whose FDSelect ranges
    /// are in order (the loads are remembered) and for ones whose ranges overlap, where
    /// `cff_fd_select_get` answers from the range it found last (they are not).
    #[test]
    fn remembered_loads_of_cid_faces_change_no_result() {
        let texts = ["Typography AV ąęś", "Ty", "fí 😀 ט ǺǻĂă", "AVAVAV Ty", "Ty"];
        let faces = [
            ("Mini-CID.otf", vec![], true),
            ("Mini-CID-matrix.otf", vec![], true),
            ("Mini-CFF2.otf", vec![], true),
            ("Mini-CID-matrix.otf", vec![(777, 0)], false),
        ];
        for (name, edits, remembered_loads) in faces {
            let font = mini_with(name, &edits);
            for size in [1, 5, 12, 33, 72] {
                let mut kept = font.at_size(size).unwrap();
                let mut forgetful = font.at_size(size).unwrap();
                forgetful.memo = Memo::new(0);
                for text in texts.into_iter().chain(texts) {
                    let want = forgetful.bbox(text).map_err(|e| e.to_string());
                    assert_eq!(
                        kept.bbox(text).map_err(|e| e.to_string()),
                        want,
                        "{name} {size} px {text:?}"
                    );
                    assert_eq!(remembered(&forgetful.memo), 0);
                }
                if size >= 5 {
                    assert_eq!(
                        remembered(&kept.memo) > 0,
                        remembered_loads,
                        "{name} {edits:?} {size} px"
                    );
                }
            }
        }
    }

    /// DejaVuSans-BoldOblique with two bytes changed: Pillow 13.0.0 measures `À`
    /// by the phantom point flags that earlier loads left in FreeType's loader.
    fn flag_sensitive_font() -> Font {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/corpus/fonts/DejaVuSans-BoldOblique.ttf");
        let mut data = std::fs::read(path).unwrap();
        data[515479] = 0;
        data[515511] = 128;
        Font::from_bytes(data).unwrap()
    }

    #[test]
    fn remembered_loads_leave_the_loaders_flags_as_running_them_does() {
        let font = flag_sensitive_font();
        let pool: Vec<char> = "Typography AV ÀÉÎÕÜ ąęś Ωμ".chars().collect();
        let mut seed = 0x2545_F491u32;
        let mut next = move || {
            seed = seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            (seed >> 16) as usize
        };
        let mut saw_flag_dependence = false;
        for size in [9, 12, 40] {
            let fresh_a = font.at_size(size).unwrap().bbox("À").unwrap();
            let mut kept = font.at_size(size).unwrap();
            let mut forgetful = font.at_size(size).unwrap();
            forgetful.memo = Memo::new(0);
            for step in 0..300 {
                let text: String = (0..1 + next() % 5)
                    .map(|_| pool[next() % pool.len()])
                    .collect();
                assert_eq!(
                    kept.bbox(&text).unwrap(),
                    forgetful.bbox(&text).unwrap(),
                    "{size} px, load {step}, {text:?}"
                );
            }
            assert!(remembered(&kept.memo) > 0, "{size} px remembered no loads");
            assert!(
                kept.memo.plain.values().any(|p| !p.flags.is_empty()),
                "{size} px remembered no load carrying slot flags"
            );
            let after_loads = kept.bbox("À").unwrap();
            assert_eq!(after_loads, forgetful.bbox("À").unwrap());
            if after_loads != fresh_a {
                saw_flag_dependence = true;
            }
        }
        assert!(
            saw_flag_dependence,
            "mutated font did not make À depend on earlier loads"
        );
        // Pin one concrete sequence where earlier loads change À's box vs a fresh SizedFont.
        let fresh_12 = font.at_size(12).unwrap().bbox("À").unwrap();
        let mut seq = font.at_size(12).unwrap();
        let _ = seq.bbox("Typography AV ÉÎÕÜ ąęś Ωμ").unwrap();
        let after_seq = seq.bbox("À").unwrap();
        assert_ne!(
            after_seq, fresh_12,
            "À at 12 px must depend on earlier loads"
        );
    }

    /// The glyphs the automatic hinter treats specially (accents, tildes, bases of
    /// attached accents) come out as FreeType 2.14.3 makes them, advance and control box
    /// to the 64th of a pixel; tests/corpus/autohint_glyphs_expected.json is recorded by
    /// scripts/gen_autohint_glyphs.py.
    #[test]
    fn autohinted_glyphs_match_freetype() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let read = |path: &str| -> serde_json::Value {
            serde_json::from_str(&std::fs::read_to_string(root.join(path)).unwrap()).unwrap()
        };
        let expected = read("tests/corpus/autohint_glyphs_expected.json");
        let mutants = read("tests/corpus/font_tables_expected.json");
        let mut checked = 0;
        let mut failures = Vec::new();
        for entry in expected["fonts"].as_array().unwrap() {
            let id = entry["mutant"].as_str().unwrap();
            let mutant = mutants["mutants"]
                .as_array()
                .unwrap()
                .iter()
                .find(|m| m["id"] == id)
                .unwrap();
            let mut bytes = std::fs::read(
                root.join("tests/corpus/fonts")
                    .join(mutant["base"].as_str().unwrap()),
            )
            .unwrap();
            for edit in mutant["edits"].as_array().unwrap() {
                bytes[edit[0].as_u64().unwrap() as usize] = edit[1].as_u64().unwrap() as u8;
            }
            let font = Font::from_bytes(bytes).unwrap();
            for (size, rows) in entry["sizes"].as_object().unwrap() {
                let sized = font.at_size(size.parse().unwrap()).unwrap();
                for row in rows.as_array().unwrap() {
                    let row: Vec<i64> = row
                        .as_array()
                        .unwrap()
                        .iter()
                        .map(|v| v.as_i64().unwrap())
                        .collect();
                    let (advance, [x0, y0, x1, y1]) = sized.debug_glyph(row[0] as u32).unwrap();
                    checked += 1;
                    if [advance, x0, y0, x1, y1] != row[1..] {
                        failures.push(format!(
                            "{id} {size}px gid {}: {:?}, FreeType {:?}",
                            row[0],
                            [advance, x0, y0, x1, y1],
                            &row[1..]
                        ));
                    }
                }
            }
        }
        assert!(checked > 4000, "{checked} glyph loads");
        assert!(
            failures.is_empty(),
            "{} of {checked}: {:#?}",
            failures.len(),
            &failures[..failures.len().min(10)]
        );
    }
}
