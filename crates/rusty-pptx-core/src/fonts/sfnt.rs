//! The face FreeType 2.14.3 builds from an SFNT file, read as `sfnt_load_face`,
//! `tt_face_init`, `tt_face_load_loca` and `tt_face_build_cmaps` do, so that damaged
//! tables are accepted, repaired or refused as they are there.

use std::sync::Arc;

use skrifa::outline::{FaceSource, Frame};

use super::bytes::Bytes;
use super::cff::CffFont;
use super::cff_interp::Runner;
use super::cmap::CharMaps;
use super::psnames::NameMap;
use super::sbit::{Bitmap, Env, Failure, Sbit};

/// A FreeType error as Pillow reports it: the message of its error code.
pub type FtError = &'static str;

pub mod error {
    use super::FtError;

    pub const UNKNOWN_FILE_FORMAT: FtError = "unknown file format";
    pub const INVALID_TABLE: FtError = "broken table";
    pub const TABLE_MISSING: FtError = "SFNT font table missing";
    pub const HORIZ_HEADER_MISSING: FtError = "horizontal header (hhea) table missing";
    pub const LOCATIONS_MISSING: FtError = "locations (loca) table missing";
    pub const HMTX_TABLE_MISSING: FtError = "horizontal metrics (hmtx) table missing";
    pub const INVALID_STREAM_OPERATION: FtError = "invalid stream operation";
    pub const ARRAY_TOO_LARGE: FtError = "array allocation size too large";
    pub const INVALID_ARGUMENT: FtError = "invalid argument";
    pub const BROKEN_FILE: FtError = "broken file";
    pub const UNIMPLEMENTED_FEATURE: FtError = "unimplemented feature";
    pub const INVALID_COMPOSITE: FtError = "invalid composite glyph";
    pub const STACK_UNDERFLOW: FtError = "argument stack underflow";
    pub const GLYPH_TOO_BIG: FtError = "glyph too big";
    pub const INVALID_SIZE_HANDLE: FtError = "invalid size handle";
    pub const SYNTAX_ERROR: FtError = "opcode syntax error";
}

/// `IsMacBinary` reads this many bytes before it can refuse a file.
const MAC_HEADER_LEN: usize = 128;
const TTC_TAG: u32 = 0x7474_6366;
const SFNT_TAGS: [u32; 3] = [0x0001_0000, 0x7472_7565, 0x0002_0000];
const OTTO_TAG: u32 = 0x4F54_544F;

/// `sfnt_open_font` for a TrueType collection: where face 0 starts.
fn ttc_face_offset(data: &[u8]) -> Result<usize, FtError> {
    let count = u32_at(data, 8).ok_or(error::INVALID_STREAM_OPERATION)? as i32;
    if count == 0 {
        return Err(error::INVALID_TABLE);
    }
    if count < 0 || count as usize > data.len() / (28 + 4) {
        return Err(error::ARRAY_TOO_LARGE);
    }
    if 12 + 4 * count as usize > data.len() {
        return Err(error::INVALID_STREAM_OPERATION);
    }
    let offset = u32_at(data, 12).ok_or(error::INVALID_STREAM_OPERATION)? as usize;
    Ok(offset)
}

#[derive(Clone, Copy)]
struct Table {
    tag: [u8; 4],
    offset: usize,
    length: usize,
}

#[derive(Clone, Copy, Default)]
struct Hhea {
    ascender: i16,
    descender: i16,
    number_of_hmetrics: u16,
}

#[derive(Clone, Copy)]
pub struct Os2 {
    pub version: u16,
    pub fs_selection: u16,
    pub typo_ascender: i16,
    pub typo_descender: i16,
    pub win_ascent: u16,
}

impl Os2 {
    fn is_present(os2: &Option<Os2>) -> Option<&Os2> {
        os2.as_ref().filter(|os2| os2.version != 0xFFFF)
    }
}

/// See `Face::loader_header`.
#[derive(Clone, Copy)]
pub struct LoaderHeader {
    pub contours: i16,
    pub y_min: i16,
    pub left_bearing: i16,
    pub advance: u16,
}

pub struct Face {
    data: Bytes,
    dir: Vec<Table>,
    units_per_em: u16,
    head_flags: u16,
    index_to_loc_format: i16,
    num_glyphs: u32,
    hhea: Hhea,
    hmtx: (usize, usize),
    os2: Option<Os2>,
    glyf_offset: usize,
    glyf_len: usize,
    loca_offset: usize,
    num_locations: usize,
    cmaps: CharMaps,
    cff: bool,
    sbit: Sbit,
    /// `cffface->ascender` of a face that has no `head` table (a bare CFF in an sfnt).
    cff_ascender: Option<i64>,
    /// The charstrings of a CFF table as FreeType runs them.
    cff_source: Option<Arc<Runner>>,
    scalable: bool,
    has_sbix: bool,
}

fn u16_at(data: &[u8], at: usize) -> Option<u16> {
    let b = data.get(at..at.checked_add(2)?)?;
    Some(u16::from_be_bytes([b[0], b[1]]))
}

fn i16_at(data: &[u8], at: usize) -> Option<i16> {
    u16_at(data, at).map(|v| v as i16)
}

fn u32_at(data: &[u8], at: usize) -> Option<u32> {
    let b = data.get(at..at.checked_add(4)?)?;
    Some(u32::from_be_bytes([b[0], b[1], b[2], b[3]]))
}

impl Face {
    /// `FT_New_Memory_Face` for a TrueType file, or `FT_New_Face` with `by_path`.
    pub fn load(data: Bytes, by_path: bool) -> Result<Face, FtError> {
        // `FT_Open_Face` takes a `Table_Missing` from the TrueType driver for an
        // SFNT-wrapped PostScript font, which this is not, and no driver after it
        // accepts the file.
        let size = data.len();
        let otto = Face::is_otto(&data);
        Face::open(data).map_err(|e| {
            // The Mac-format retry after `Table_Missing` is the TrueType driver's alone; the
            // `cff` driver, which takes an `OTTO` face, gives its error as it is.
            let e = if e == error::TABLE_MISSING && !otto {
                error::UNKNOWN_FILE_FORMAT
            } else {
                e
            };
            // After a driver's unknown format or stream error `FT_Open_Face` tries the Mac
            // resource formats. The first of them reads a header of 128 bytes: from memory a
            // shorter file fails there on the stream, from a path the next step, the resource
            // fork, ends in an unknown format as does a longer file.
            if e == error::UNKNOWN_FILE_FORMAT || e == error::INVALID_STREAM_OPERATION {
                if by_path || size >= MAC_HEADER_LEN {
                    error::UNKNOWN_FILE_FORMAT
                } else {
                    error::INVALID_STREAM_OPERATION
                }
            } else {
                e
            }
        })
    }

    fn is_otto(data: &[u8]) -> bool {
        let base = match u32_at(data, 0) {
            Some(TTC_TAG) => ttc_face_offset(data).unwrap_or(0),
            _ => 0,
        };
        u32_at(data, base) == Some(OTTO_TAG)
    }

    fn open(data: Bytes) -> Result<Face, FtError> {
        let first = u32_at(&data, 0).ok_or(error::INVALID_STREAM_OPERATION)?;
        let base = if first == TTC_TAG {
            ttc_face_offset(&data)?
        } else {
            0
        };
        // A collection whose first face cannot be read is, for Pillow, no font at all:
        // after the TrueType driver's stream error `FT_Open_Face` tries Mac resource
        // formats and reports an unknown format.
        let in_collection = |e| {
            if base == 0 {
                e
            } else {
                error::UNKNOWN_FILE_FORMAT
            }
        };
        let tag =
            u32_at(&data, base).ok_or_else(|| in_collection(error::INVALID_STREAM_OPERATION))?;
        let cff = tag == OTTO_TAG;
        if base == 0 && !cff && !SFNT_TAGS.contains(&tag) {
            return Err(error::UNKNOWN_FILE_FORMAT);
        }
        let dir = load_font_dir(&data, base, !cff).map_err(|e| {
            if e == error::INVALID_STREAM_OPERATION {
                in_collection(e)
            } else {
                e
            }
        })?;
        if !cff && !SFNT_TAGS.contains(&tag) {
            return Err(error::UNKNOWN_FILE_FORMAT);
        }
        let mut face = Face {
            data,
            dir,
            units_per_em: 0,
            head_flags: 0,
            index_to_loc_format: 0,
            num_glyphs: 0,
            hhea: Hhea::default(),
            hmtx: (0, 0),
            os2: None,
            glyf_offset: 0,
            glyf_len: 0,
            loca_offset: 0,
            num_locations: 0,
            cmaps: CharMaps::default(),
            cff,
            sbit: Sbit::default(),
            cff_ascender: None,
            cff_source: None,
            scalable: true,
            has_sbix: false,
        };
        if cff {
            face.init_cff(tag)?;
            return Ok(face);
        }
        face.load_sfnt(tag)?;
        if face.scalable || face.has_sbix {
            face.load_loca()?;
            // A face whose only outline is `.notdef` is no longer scalable.
            if !face.sbit.is_empty() && face.only_notdef_has_an_outline() {
                face.scalable = false;
            }
        }
        Ok(face)
    }

    /// `cff_face_init` after `sfnt_init_face`: the sfnt tables when there is a `head`, the
    /// CFF table always.
    fn init_cff(&mut self, format_tag: u32) -> Result<(), FtError> {
        let pure_cff = self.lookup(b"head").is_none();
        if !pure_cff {
            self.load_sfnt(format_tag)?;
        }
        let (table, cff2) = match self.lookup(b"CFF2") {
            Some(t) => (t, true),
            None => (self.lookup(b"CFF ").ok_or(error::TABLE_MISSING)?, false),
        };
        let font = CffFont::load(
            &self.data,
            table.offset as u64,
            pure_cff,
            cff2,
            u64::from(self.units_per_em),
        )?;
        self.num_glyphs = font.num_glyphs;
        let face_upem = if pure_cff {
            font.units_per_em as u16
        } else {
            self.units_per_em
        };
        if pure_cff {
            self.units_per_em = font.units_per_em as u16;
            self.cff_ascender = Some((font.bbox[3].wrapping_add(0xFFFF) >> 16) as i16 as i64);
        }
        if !(pure_cff && font.cid_keyed) {
            self.cmaps.synthesize_for_cff(font.unicode_map());
            self.cmaps.select_unicode();
        }
        self.cff_source = Some(Arc::new(Runner::new(
            self.data.clone(),
            Arc::new(font.glyphs),
            face_upem,
        )));
        Ok(())
    }

    fn lookup(&self, tag: &[u8; 4]) -> Option<Table> {
        self.dir
            .iter()
            .find(|t| &t.tag == tag && t.length != 0)
            .copied()
    }

    /// `tt_face_load_generic_header`: the `head` fields from the start of `tag`'s table,
    /// read from the file whatever the table's length.
    fn load_header(&mut self, tag: &[u8; 4]) -> Result<(), FtError> {
        let table = self.lookup(tag).ok_or(error::TABLE_MISSING)?;
        let h = self
            .data
            .get(table.offset..)
            .filter(|h| h.len() >= 54)
            .ok_or(error::INVALID_STREAM_OPERATION)?;
        self.units_per_em = u16_at(h, 18).unwrap_or(0);
        self.head_flags = u16_at(h, 16).unwrap_or(0);
        self.index_to_loc_format = i16_at(h, 50).unwrap_or(0);
        Ok(())
    }

    fn load_sfnt(&mut self, format_tag: u32) -> Result<(), FtError> {
        let mut has_outline = [b"glyf", b"CFF ", b"CFF2"]
            .iter()
            .any(|tag| self.lookup(tag).is_some());
        let has_sbix = self.lookup(b"sbix").is_some();
        // A font with bitmaps and no outlines may carry its header in `bhed`.
        let is_apple_sbit = !has_outline && self.load_header(b"bhed").is_ok();
        if !is_apple_sbit || has_sbix {
            self.load_header(b"head")?;
        }
        // Bitmap glyphs of CBLC and CBDT fonts replace their outlines.
        if self.lookup(b"CBLC").is_some() || self.lookup(b"CBDT").is_some() {
            has_outline = false;
        }
        if !(16..=16384).contains(&self.units_per_em) {
            return Err(error::INVALID_TABLE);
        }
        let num_glyphs = self.load_maxp();
        self.num_glyphs = num_glyphs;
        self.cmaps = self.load_cmaps();
        if !is_apple_sbit {
            match self.load_hhea() {
                Ok(()) => match self.lookup(b"hmtx") {
                    Some(t) => self.hmtx = (t.offset, t.length),
                    None => return Err(error::HMTX_TABLE_MISSING),
                },
                Err(e) if e == error::TABLE_MISSING => {
                    if format_tag != 0x7472_7565 {
                        return Err(error::HORIZ_HEADER_MISSING);
                    }
                    has_outline = false;
                }
                Err(e) => return Err(e),
            }
            self.os2 = self.load_os2();
        }
        let names = self.glyph_name_map(num_glyphs);
        self.cmaps.synthesize(|| names);
        self.cmaps.select_unicode();
        // FT_FACE_FLAG_SBIX needs outlines to go with the bitmaps.
        self.has_sbix = has_outline && has_sbix;
        self.sbit = self.load_strikes();
        // Without outlines, or with `sbix` bitmaps, a face with strikes is not scalable.
        self.scalable = (has_outline && !has_sbix) || self.sbit.is_empty();
        Ok(())
    }

    /// `tt_check_single_notdef` for the case the face names without a glyph name table.
    fn only_notdef_has_an_outline(&self) -> bool {
        let mut outlined = (0..self.num_locations as u32).filter(|&g| self.location(g).1 > 0);
        outlined.next() == Some(0) && outlined.next().is_none()
    }

    /// The strikes of `tt_face_load_sbit` that FreeType keeps: both ppems non-zero.
    fn load_strikes(&self) -> Sbit {
        let span = |tag: &[u8; 4]| {
            self.lookup(tag)
                .filter(|t| {
                    t.offset
                        .checked_add(t.length)
                        .is_some_and(|end| end <= self.data.len())
                })
                .map(|t| (t.offset, t.length))
        };
        Sbit::load(&self.data, span, self.units_per_em, self.hhea.ascender)
    }

    /// `FT_Request_Size` on a face that is not scalable but has strikes takes only a size
    /// that names the ppem of one (`FT_Match_Size`).
    pub fn accepts_pixel_size(&self, size: u32) -> bool {
        // The `cff` driver goes on to `FT_Request_Metrics`, which a face that is not scalable
        // answers with no metrics and no error.
        self.scalable || self.cff || self.sbit.is_empty() || self.sbit.match_size(size).is_some()
    }

    /// `FT_IS_SCALABLE`.
    pub fn is_scalable(&self) -> bool {
        self.scalable
    }

    /// The strike `FT_Request_Size` selects for `size` pixels, if any.
    pub fn strike_for(&self, size: u32) -> Option<usize> {
        self.sbit.match_size(size)
    }

    /// `FT_Size_Metrics.ascender` of a face that is not scalable once a strike is selected.
    pub fn strike_ascender(&self, strike: usize) -> i64 {
        self.sbit.ascender(strike)
    }

    /// `tt_face_load_sbit_image` for `gid` in the strike at `strike`, with the face
    /// set to `ppem` pixels.
    pub fn strike_bitmap(&self, strike: usize, gid: u32, ppem: u16) -> Result<Bitmap, Failure> {
        let advance_of = |gid: u32| self.h_metrics(gid).1;
        let env = Env {
            num_glyphs: self.num_glyphs,
            upem: self.units_per_em,
            x_ppem: ppem,
            advance_of: &advance_of,
        };
        self.sbit.load_glyph(&self.data, strike, gid, &env)
    }

    /// `FT_HAS_SBIX`: bitmaps from an `sbix` table next to outlines.
    pub fn has_sbix(&self) -> bool {
        self.has_sbix
    }

    /// Whether the strikes come from an `sbix` table.
    pub fn strikes_are_sbix(&self) -> bool {
        self.sbit.is_sbix()
    }

    /// Whether `hmtx` was loaded (`face->horz_metrics_size`).
    pub fn has_hmtx(&self) -> bool {
        self.hmtx.1 != 0
    }

    /// What `load_truetype_glyph` leaves in the loader of a glyph read for its header
    /// only: the contour count, the box's bottom edge, the left side bearing and the
    /// advance in font units. A glyph whose header cannot be read gives `None`.
    pub fn loader_header(&self, gid: u32) -> Option<LoaderHeader> {
        if gid as usize >= self.num_glyphs as usize {
            return None;
        }
        let (offset, len) = self.location(gid);
        let (contours, y_min) = if len > 0 {
            if self.glyf_offset == 0 {
                return None;
            }
            let start = self.glyf_offset.checked_add(offset)?;
            let frame = self.data.get(start..start.checked_add(len)?)?;
            if frame.len() < 10 {
                return None;
            }
            (i16_at(frame, 0)?, i16_at(frame, 4)?)
        } else {
            (0, 0)
        };
        let (left_bearing, advance) = self.h_metrics(gid);
        Some(LoaderHeader {
            contours,
            y_min,
            left_bearing,
            advance,
        })
    }

    /// `tt_face_load_maxp`; a table that cannot be read leaves zero glyphs.
    fn load_maxp(&self) -> u32 {
        let Some(t) = self.lookup(b"maxp") else {
            return 0;
        };
        u16_at(&self.data, t.offset + 4).map_or(0, u32::from)
    }

    fn load_hhea(&mut self) -> Result<(), FtError> {
        let t = self.lookup(b"hhea").ok_or(error::TABLE_MISSING)?;
        let h = self
            .data
            .get(t.offset..t.offset + 36)
            .ok_or(error::INVALID_STREAM_OPERATION)?;
        self.hhea = Hhea {
            ascender: i16_at(h, 4).unwrap_or(0),
            descender: i16_at(h, 6).unwrap_or(0),
            number_of_hmetrics: u16_at(h, 34).unwrap_or(0),
        };
        Ok(())
    }

    /// `tt_face_load_os2`; any failure leaves the table treated as absent.
    fn load_os2(&self) -> Option<Os2> {
        let t = self.lookup(b"OS/2")?;
        let d = self.data.get(t.offset..)?;
        if d.len() < 78 {
            return None;
        }
        let version = u16_at(d, 0)?;
        let mut needed = 78;
        if version >= 1 {
            needed += 8;
            if version >= 2 {
                needed += 10;
                if version >= 5 {
                    needed += 4;
                }
            }
        }
        if d.len() < needed {
            return None;
        }
        Some(Os2 {
            version,
            fs_selection: u16_at(d, 62)?,
            typo_ascender: i16_at(d, 68)?,
            typo_descender: i16_at(d, 70)?,
            win_ascent: u16_at(d, 74)?,
        })
    }

    /// The Unicode map of the glyph names in `post`, when FreeType would have it: the
    /// table loads, it is not format 3.0, and a name stands for a code point.
    fn glyph_name_map(&self, glyphs: u32) -> Option<NameMap> {
        let t = self.lookup(b"post")?;
        let format = u32_at(&self.data, t.offset)?;
        if t.offset + 32 > self.data.len()
            || ![0x0001_0000, 0x0002_0000, 0x0002_5000].contains(&format)
        {
            return None;
        }
        let post = self.data.get(t.offset..t.offset + t.length)?;
        NameMap::build(post, format, glyphs, glyphs)
    }

    /// `tt_face_load_loca`, with the repairs and the errors of `tt_face_init`.
    fn load_loca(&mut self) -> Result<(), FtError> {
        match self.lookup(b"glyf") {
            Some(t) => {
                self.glyf_len = t.length;
                self.glyf_offset = t.offset;
            }
            None => {
                self.glyf_len = 0;
                self.glyf_offset = 0;
            }
        }
        let Some(loca) = self.lookup(b"loca") else {
            return Err(if self.glyf_len == 0 {
                error::UNKNOWN_FILE_FORMAT
            } else {
                error::LOCATIONS_MISSING
            });
        };
        let shift = if self.index_to_loc_format != 0 { 2 } else { 1 };
        let mut table_len = loca.length;
        if table_len > 0x10000usize << shift {
            table_len = 0x10000usize << shift;
        }
        self.num_locations = table_len >> shift;
        let wanted = self.num_glyphs as usize + 1;
        if self.num_locations != wanted && self.num_locations < wanted {
            let new_len = wanted << shift;
            let pos = loca.offset as i64;
            let mut dist = 0x7FFF_FFFFi64;
            let mut found = false;
            for t in &self.dir {
                let diff = t.offset as i64 - pos;
                if diff > 0 && diff < dist {
                    dist = diff;
                    found = true;
                }
            }
            if !found {
                dist = self.data.len() as i64 - pos;
            }
            if new_len as i64 <= dist {
                self.num_locations = wanted;
                table_len = new_len;
            } else {
                self.num_glyphs = if self.num_locations != 0 {
                    self.num_locations as u32 - 1
                } else {
                    0
                };
            }
        }
        if loca
            .offset
            .checked_add(table_len)
            .is_none_or(|end| end > self.data.len())
        {
            return Err(error::INVALID_STREAM_OPERATION);
        }
        self.loca_offset = loca.offset;
        Ok(())
    }

    pub fn units_per_em(&self) -> u16 {
        self.units_per_em
    }

    /// Whether the outlines are PostScript (`OTTO`), which skrifa reads from the face's
    /// tables as they are.
    pub fn is_cff(&self) -> bool {
        self.cff
    }

    /// Whether `FT_Load_Glyph` hints with the automatic hinter (`ftobjs.c`): glyph
    /// locations, no font program, at most 7 bytes of control value program.
    pub fn autohinted(&self) -> bool {
        self.num_locations != 0
            && self.lookup(b"fpgm").is_none()
            && self.lookup(b"prep").is_none_or(|t| t.length <= 7)
    }

    /// The tables of the directory as FreeType keeps them, in a file of their own: what
    /// a reader that finds tables by tag sees where `tt_face_goto_table` would look.
    pub fn sfnt_view(&self) -> Vec<u8> {
        if self.cff && self.cff_source.is_some() {
            return self.cff_view();
        }
        self.directory_view()
    }

    /// The face as skrifa reads a PostScript outline: a CFF table made from what the `cff`
    /// driver read, and the few sfnt tables skrifa asks for made to fit this face, so that
    /// only the CFF data decides what it can draw.
    fn cff_view(&self) -> Vec<u8> {
        let cff = &self
            .cff_source
            .as_ref()
            .expect("a CFF face has its charstrings")
            .glyphs()
            .skrifa_table();
        let mut head = vec![0u8; 54];
        head[..4].copy_from_slice(&0x0001_0000u32.to_be_bytes());
        head[18..20].copy_from_slice(&self.units_per_em.to_be_bytes());
        let mut hhea = vec![0u8; 36];
        hhea[..4].copy_from_slice(&0x0001_0000u32.to_be_bytes());
        let mut maxp = vec![0u8; 6];
        maxp[..4].copy_from_slice(&0x0000_5000u32.to_be_bytes());
        maxp[4..6].copy_from_slice(&(self.num_glyphs.min(0xFFFF) as u16).to_be_bytes());
        let hmtx = vec![0u8; 4];
        let mut tables: Vec<([u8; 4], &[u8])> = vec![
            (*b"CFF ", cff),
            (*b"head", &head),
            (*b"hhea", &hhea),
            (*b"hmtx", &hmtx),
            (*b"maxp", &maxp),
        ];
        tables.sort_by_key(|t| t.0);
        assemble(&tables)
    }

    fn directory_view(&self) -> Vec<u8> {
        // Tags that read-fonts takes for the tables of the next OpenType revision (a
        // 24-bit glyph count, another character map, wider metrics); FreeType never
        // looks for them.
        const NOT_READ: [&[u8; 4]; 9] = [
            b"MAXP", b"HHEA", b"HMTX", b"VHEA", b"VMTX", b"GLYF", b"LOCA", b"GVAR", b"DMAP",
        ];
        let mut tables: Vec<Table> = self
            .dir
            .iter()
            .filter(|t| t.length != 0 && !NOT_READ.contains(&&t.tag))
            .copied()
            .collect();
        tables.sort_by_key(|t| t.tag);
        for t in &mut tables {
            // `tt_face_load_maxp` reads its 32 bytes whatever the length.
            if &t.tag == b"maxp" {
                t.length = t
                    .length
                    .max(32.min(self.data.len().saturating_sub(t.offset)));
            }
        }
        let contents: Vec<([u8; 4], &[u8])> = tables
            .iter()
            .map(|t| (t.tag, &self.data[t.offset..t.offset + t.length]))
            .collect();
        assemble(&contents)
    }

    /// The charstrings of a CFF table, which the outlines take from FreeType's interpreter.
    pub fn cff_source(&self) -> Option<Arc<Runner>> {
        self.cff_source.clone()
    }

    pub fn num_glyphs(&self) -> u32 {
        self.num_glyphs
    }

    pub fn data(&self) -> &[u8] {
        &self.data
    }

    /// The contents of a table, as FreeType's directory finds it.
    pub fn table(&self, tag: &[u8; 4]) -> Option<&[u8]> {
        let t = self.lookup(tag)?;
        self.data.get(t.offset..t.offset + t.length)
    }

    /// `FT_Face.ascender` as `sfnt_load_face` chooses it.
    pub fn ascender(&self) -> i64 {
        if let Some(ascender) = self.cff_ascender {
            return ascender;
        }
        let os2 = Os2::is_present(&self.os2);
        if let Some(os2) = os2
            && os2.fs_selection & 128 != 0
        {
            return i64::from(os2.typo_ascender);
        }
        let Hhea {
            ascender,
            descender,
            ..
        } = self.hhea;
        if ascender != 0 || descender != 0 {
            return i64::from(ascender);
        }
        match os2 {
            Some(os2) if os2.typo_ascender != 0 || os2.typo_descender != 0 => {
                i64::from(os2.typo_ascender)
            }
            Some(os2) => i64::from(os2.win_ascent as i16),
            None => 0,
        }
    }

    /// `FT_Get_Char_Index` with the charmap `FT_Open_Face` selected.
    pub fn char_index(&self, c: u32) -> u32 {
        let index = self.cmaps.char_index(self.cmap_table(), c, self.num_glyphs);
        if index >= self.num_glyphs { 0 } else { index }
    }

    fn cmap_table(&self) -> &[u8] {
        self.table(b"cmap").unwrap_or(&[])
    }

    fn load_cmaps(&self) -> CharMaps {
        CharMaps::build(self.cmap_table(), self.num_glyphs)
    }

    /// `tt_face_get_location`: the offset into `glyf` and the length of a glyph.
    fn location(&self, gid: u32) -> (usize, usize) {
        let gid = gid as usize;
        let (mut pos1, mut pos2) = (0usize, 0usize);
        if gid < self.num_locations {
            let loca = &self.data[self.loca_offset..];
            if self.index_to_loc_format != 0 {
                pos1 = u32_at(loca, gid * 4).unwrap_or(0) as usize;
                pos2 = pos1;
                if gid + 1 < self.num_locations {
                    pos2 = u32_at(loca, (gid + 1) * 4).unwrap_or(0) as usize;
                }
            } else {
                pos1 = usize::from(u16_at(loca, gid * 2).unwrap_or(0));
                pos2 = pos1;
                if gid + 1 < self.num_locations {
                    pos2 = usize::from(u16_at(loca, (gid + 1) * 2).unwrap_or(0));
                }
                pos1 <<= 1;
                pos2 <<= 1;
            }
        }
        if pos1 > self.glyf_len {
            return (0, 0);
        }
        if pos2 > self.glyf_len {
            if gid + 2 == self.num_locations {
                pos2 = self.glyf_len;
            } else {
                return (0, 0);
            }
        }
        if pos2 >= pos1 {
            (pos1, pos2 - pos1)
        } else {
            (pos1, self.glyf_len - pos1)
        }
    }

    pub fn has_h_metrics(&self) -> bool {
        self.hhea.number_of_hmetrics != 0
    }

    pub fn glyph_h_metrics(&self, gid: u32) -> (i16, u16) {
        self.h_metrics(gid)
    }

    /// `tt_get_metrics`: left side bearing and advance width in font units.
    fn h_metrics(&self, gid: u32) -> (i16, u16) {
        let (pos, size) = self.hmtx;
        let end = pos + size;
        let k = u32::from(self.hhea.number_of_hmetrics);
        if k == 0 {
            return (0, 0);
        }
        let read = |at: usize| u16_at(&self.data, at);
        if gid < k {
            let at = pos + 4 * gid as usize;
            if at + 4 > end {
                return (0, 0);
            }
            return match (read(at), read(at + 2)) {
                (Some(advance), Some(lsb)) => (lsb as i16, advance),
                _ => (0, 0),
            };
        }
        let at = pos + 4 * (k as usize - 1);
        if at + 2 > end {
            return (0, 0);
        }
        let Some(advance) = read(at) else {
            return (0, 0);
        };
        let lsb_at = at + 4 + 2 * (gid - k) as usize;
        let lsb = if lsb_at + 2 > end {
            0
        } else {
            read(lsb_at).map_or(0, |v| v as i16)
        };
        (lsb, advance)
    }
}

/// An sfnt file of `tables`, which are already sorted by tag.
fn assemble(tables: &[([u8; 4], &[u8])]) -> Vec<u8> {
    let count = tables.len();
    let mut out = Vec::new();
    out.extend(0x0001_0000u32.to_be_bytes());
    out.extend((count as u16).to_be_bytes());
    let entry_selector = usize::BITS - 1 - count.max(1).leading_zeros();
    let search_range = 16usize << entry_selector;
    out.extend((search_range as u16).to_be_bytes());
    out.extend((entry_selector as u16).to_be_bytes());
    out.extend(((count * 16).saturating_sub(search_range) as u16).to_be_bytes());
    let mut at = 12 + 16 * count;
    for (tag, bytes) in tables {
        out.extend(tag);
        out.extend(0u32.to_be_bytes());
        out.extend((at as u32).to_be_bytes());
        out.extend((bytes.len() as u32).to_be_bytes());
        at += (bytes.len() + 3) & !3;
    }
    for (_, bytes) in tables {
        out.extend(*bytes);
        out.resize((out.len() + 3) & !3, 0);
    }
    out
}

/// `tt_face_load_font_dir` with `check_table_dir`.
fn load_font_dir(data: &[u8], base: usize, checked: bool) -> Result<Vec<Table>, FtError> {
    let size = data.len();
    let num_tables = usize::from(u16_at(data, base + 4).ok_or(error::INVALID_STREAM_OPERATION)?);
    u16_at(data, base + 10).ok_or(error::INVALID_STREAM_OPERATION)?;
    let mut valid = 0usize;
    let mut has_head = false;
    let mut read = num_tables;
    for nn in 0..if checked { num_tables } else { 0 } {
        let at = base + 12 + 16 * nn;
        let Some(entry) = data.get(at..at + 16) else {
            read = nn;
            break;
        };
        let tag = [entry[0], entry[1], entry[2], entry[3]];
        let offset = u32_at(entry, 8).unwrap_or(0) as usize;
        let length = u32_at(entry, 12).unwrap_or(0) as usize;
        if offset > size {
            continue;
        }
        if length > size - offset {
            if &tag == b"hmtx" || &tag == b"vmtx" {
                valid += 1;
            } else {
                continue;
            }
        } else {
            valid += 1;
        }
        if &tag == b"head" || &tag == b"bhed" {
            has_head = true;
            if length < 0x36 {
                return Err(error::TABLE_MISSING);
            }
        }
    }
    if checked && valid == 0 {
        return Err(error::UNKNOWN_FILE_FORMAT);
    }
    if checked && !has_head {
        return Err(error::TABLE_MISSING);
    }
    if num_tables == 0 {
        return Err(error::UNKNOWN_FILE_FORMAT);
    }
    if !checked {
        // `FT_FRAME_ENTER( sfnt.num_tables * 16L )`: the whole directory must be in the file.
        let start = base + 12;
        if start > size || start >= size || size - start < num_tables * 16 {
            return Err(error::INVALID_STREAM_OPERATION);
        }
    }
    let mut dir: Vec<Table> = Vec::new();
    for nn in 0..read {
        let at = base + 12 + 16 * nn;
        let Some(entry) = data.get(at..at + 16) else {
            break;
        };
        let tag = [entry[0], entry[1], entry[2], entry[3]];
        let offset = u32_at(entry, 8).unwrap_or(0) as usize;
        let mut length = u32_at(entry, 12).unwrap_or(0) as usize;
        if offset > size {
            continue;
        }
        if length > size - offset {
            if &tag == b"hmtx" || &tag == b"vmtx" {
                length = (size - offset) & !3;
            } else {
                continue;
            }
        }
        if dir.iter().any(|t| t.tag == tag) {
            continue;
        }
        dir.push(Table {
            tag,
            offset,
            length,
        });
    }
    if dir.is_empty() {
        return Err(error::UNKNOWN_FILE_FORMAT);
    }
    Ok(dir)
}

/// The table `tag` of face 0 of a font file as HarfBuzz 14.5 finds it (hb-open-file.hh,
/// `_hb_face_for_data_reference_table`), which is not how FreeType does: a collection needs a
/// version it knows, a directory has to lie in the file whole, a directory of sixteen tables
/// or more is searched by halves, and a table is cut off at the end of the file.
fn harfbuzz_table(file: &[u8], tag: [u8; 4]) -> Option<&[u8]> {
    let be16 = |at: usize| Some(u16::from_be_bytes(file.get(at..at + 2)?.try_into().ok()?));
    let be32 = |at: usize| Some(u32::from_be_bytes(file.get(at..at + 4)?.try_into().ok()?));
    let directory = match <[u8; 4]>::try_from(file.get(..4)?).ok()? {
        [0, 1, 0, 0] => 0,
        kind if [*b"OTTO", *b"true", *b"typ1"].contains(&kind) => 0,
        kind if kind == *b"ttcf" => {
            if !matches!(be16(4)?, 1 | 2) {
                return None;
            }
            let faces = be32(8)? as usize;
            if faces == 0 || faces > file.len().saturating_sub(12) / 4 {
                return None;
            }
            match be32(12)? as usize {
                0 => return None,
                offset => offset,
            }
        }
        _ => return None,
    };
    let count = usize::from(be16(directory.checked_add(4)?)?);
    let records = file.get(directory + 12..directory + 12 + 16 * count)?;
    let record = |i: usize| &records[16 * i..16 * i + 16];
    let found = if count < 16 {
        (0..count).find(|&i| record(i)[..4] == tag)?
    } else {
        let (mut low, mut high) = (0, count);
        loop {
            if low >= high {
                return None;
            }
            let middle = (low + high - 1) / 2;
            match tag.as_slice().cmp(&record(middle)[..4]) {
                std::cmp::Ordering::Less => high = middle,
                std::cmp::Ordering::Greater => low = middle + 1,
                std::cmp::Ordering::Equal => break middle,
            }
        }
    };
    let word = |at: usize| u32::from_be_bytes(record(found)[at..at + 4].try_into().unwrap());
    let (offset, length) = (word(8) as usize, word(12) as usize);
    let table = file.get(offset..)?;
    Some(&table[..length.min(table.len())]).filter(|table| !table.is_empty())
}

impl FaceSource for Face {
    fn glyph_count(&self) -> u32 {
        self.num_glyphs
    }

    fn units_per_em(&self) -> u16 {
        self.units_per_em
    }

    fn shaping_table(&self, tag: [u8; 4]) -> Option<&[u8]> {
        harfbuzz_table(self.data(), tag)
    }

    fn table_frame(&self, tag: [u8; 4]) -> Option<Frame> {
        let t = self.lookup(&tag)?;
        Some(Frame {
            offset: t.offset,
            len: t.length,
        })
    }

    fn autohinted(&self) -> bool {
        Face::autohinted(self)
    }

    fn char_index(&self, code: u32) -> u32 {
        Face::char_index(self, code)
    }

    fn integer_ppem(&self) -> bool {
        self.head_flags & 8 != 0
    }

    fn frame(&self, gid: u32) -> Result<Option<Frame>, &'static str> {
        let (pos, len) = self.location(gid);
        if len == 0 {
            return Ok(None);
        }
        if self.glyf_offset == 0 {
            return Err(error::INVALID_TABLE);
        }
        let offset = self.glyf_offset + pos;
        if offset >= self.data.len() || self.data.len() - offset < len {
            return Err(error::INVALID_STREAM_OPERATION);
        }
        Ok(Some(Frame { offset, len }))
    }

    fn h_metrics(&self, gid: u32) -> (i16, u16) {
        Face::h_metrics(self, gid)
    }

    fn v_metrics(&self, y_max: i32) -> (i16, u16) {
        let y_max = i64::from(y_max);
        let (ascender, descender) = match Os2::is_present(&self.os2) {
            Some(os2) => (i64::from(os2.typo_ascender), i64::from(os2.typo_descender)),
            None => (
                i64::from(self.hhea.ascender),
                i64::from(self.hhea.descender),
            ),
        };
        (
            (ascender - y_max) as i16,
            (ascender - descender).unsigned_abs() as u16,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The tables of `sfnt_view` are the directory's first record of each tag, sorted.
    #[test]
    fn view_keeps_the_first_record_of_each_tag() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/corpus/mini/Mini-TT.ttf");
        let mut data = std::fs::read(path).unwrap();
        let count = usize::from(u16::from_be_bytes([data[4], data[5]]));
        // The last record becomes a second `head`, with other bytes and a valid range.
        let last = 12 + 16 * (count - 1);
        let head = (0..count)
            .map(|k| 12 + 16 * k)
            .find(|&at| &data[at..at + 4] == b"head")
            .unwrap();
        let first_offset = u32::from_be_bytes(data[head + 8..head + 12].try_into().unwrap());
        data.copy_within(head..head + 4, last);
        data[last + 8..last + 12].copy_from_slice(&0u32.to_be_bytes());
        let face = Face::load(Bytes::from_vec(data.clone()), false).unwrap();
        let view = face.sfnt_view();
        let tables = usize::from(u16::from_be_bytes([view[4], view[5]]));
        let tags: Vec<[u8; 4]> = (0..tables)
            .map(|k| view[12 + 16 * k..16 + 16 * k].try_into().unwrap())
            .collect();
        let mut sorted = tags.clone();
        sorted.sort();
        sorted.dedup();
        assert_eq!(tags, sorted);
        let at = (0..tables).find(|&k| &tags[k] == b"head").unwrap();
        let offset = u32::from_be_bytes(
            view[12 + 16 * at + 8..12 + 16 * at + 12]
                .try_into()
                .unwrap(),
        );
        let first = &data[first_offset as usize..first_offset as usize + 54];
        assert_eq!(&view[offset as usize..offset as usize + 54], first);
    }

    /// Tags that read-fonts takes for tables of the next OpenType revision are not tables
    /// FreeType looks for, so `sfnt_view` leaves them out, `VHEA` and `VMTX` included.
    #[test]
    fn view_leaves_out_uppercase_alternate_tags() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/corpus/mini/Mini-TT.ttf");
        let mut data = std::fs::read(path).unwrap();
        let count = usize::from(u16::from_be_bytes([data[4], data[5]]));
        let kept = Face::load(Bytes::from_vec(data.clone()), false)
            .unwrap()
            .sfnt_view();
        let before = usize::from(u16::from_be_bytes([kept[4], kept[5]]));
        for (k, tag) in [(count - 1, b"VHEA"), (count - 2, b"VMTX")] {
            let at = 12 + 16 * k;
            data[at..at + 4].copy_from_slice(tag);
        }
        let view = Face::load(Bytes::from_vec(data), false)
            .unwrap()
            .sfnt_view();
        let after = usize::from(u16::from_be_bytes([view[4], view[5]]));
        let tags: Vec<&[u8]> = (0..after)
            .map(|k| &view[12 + 16 * k..16 + 16 * k])
            .collect();
        assert!(!tags.contains(&&b"VHEA"[..]) && !tags.contains(&&b"VMTX"[..]));
        assert!(
            after < before,
            "the two renamed tables had data: {before} then {after}"
        );
    }
}
