//! Embedded bitmap strikes (`EBLC`/`EBDT`, `bloc`/`bdat`, `CBLC`/`CBDT`, `sbix`) as
//! FreeType 2.14.3 reads them in `sfnt/ttsbit.c`: the strikes a face offers, the size
//! metrics a strike gives, and the box of the bitmap of a glyph. Pixels are not
//! produced; a bitmap is decoded as far as FreeType's checks on it reach.

use super::metrics::{div_fix, mul_fix};
use super::png;
use super::sfnt::{FtError, error};
use std::collections::HashMap;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Kind {
    Eblc,
    Sbix,
}

/// The strikes of a face, as `available_sizes` keeps them.
#[derive(Default)]
pub struct Sbit {
    kind: Option<Kind>,
    /// `face->sbit_table`: where it starts in the file and its length.
    table: (usize, usize),
    /// `face->ebdt_start` and `ebdt_size`.
    data: (usize, usize),
    strikes: Vec<Strike>,
}

#[derive(Clone, Copy)]
struct Strike {
    /// The index in the table, which `sbit_strike_map` gives for the kept index.
    real: usize,
    ppem_x: u16,
    ppem_y: u16,
    /// `FT_Size_Metrics.ascender` of the strike, 26.6.
    ascender: i64,
}

/// Why a glyph has no bitmap: `Missing_Bitmap`, or another FreeType error.
#[derive(Debug, PartialEq, Eq)]
pub enum Failure {
    Missing,
    Error(FtError),
}

fn fail<T>(e: FtError) -> Result<T, Failure> {
    Err(Failure::Error(e))
}

/// The bitmap of a glyph as the glyph slot holds it, in pixels.
#[derive(Debug, PartialEq, Eq)]
pub struct Bitmap {
    pub left: i64,
    pub top: i64,
    pub width: i64,
    pub rows: i64,
    /// `horiAdvance` of the strike's metrics, in whole pixels.
    pub advance: i64,
}

fn u16_at(d: &[u8], at: usize) -> Option<u16> {
    let b = d.get(at..at.checked_add(2)?)?;
    Some(u16::from_be_bytes([b[0], b[1]]))
}

fn u32_at(d: &[u8], at: usize) -> Option<u32> {
    let b = d.get(at..at.checked_add(4)?)?;
    Some(u32::from_be_bytes([b[0], b[1], b[2], b[3]]))
}

impl Sbit {
    /// `tt_face_load_sbit` and the strike loop of `sfnt_load_face`. `span` finds a
    /// table in the file by tag; `hhea_ascender` and `upem` stand for the `sbix` metrics.
    pub fn load(
        file: &[u8],
        span: impl Fn(&[u8; 4]) -> Option<(usize, usize)>,
        upem: u16,
        hhea_ascender: i16,
    ) -> Sbit {
        let eblc = [b"CBLC", b"EBLC", b"bloc"].iter().find_map(|tag| span(tag));
        if let Some(table) = eblc {
            return Sbit::load_eblc(file, table, span);
        }
        if let Some(table) = span(b"sbix") {
            return Sbit::load_sbix(file, table, upem, hhea_ascender);
        }
        Sbit::default()
    }

    fn load_eblc(
        file: &[u8],
        table: (usize, usize),
        span: impl Fn(&[u8; 4]) -> Option<(usize, usize)>,
    ) -> Sbit {
        let Some(t) = file
            .get(table.0..table.0 + table.1)
            .filter(|t| t.len() >= 8)
        else {
            return Sbit::default();
        };
        let data = [b"CBDT", b"EBDT", b"bdat"].iter().find_map(|tag| span(tag));
        let version = u32_at(t, 0).unwrap_or(0);
        let num = u32_at(t, 4).unwrap_or(0) as usize;
        // One font has the two halves of the version swapped.
        let known = [0x0002_0000, 0x0003_0000].contains(&(version & 0xFFFF_0000))
            || [0x0200, 0x0300].contains(&(version & 0xFFFF));
        let Some(data) = data.filter(|_| known && num < 0x10000) else {
            return Sbit::default();
        };
        let count = num.min((t.len() - 8) / 48);
        let strikes = (0..count)
            .filter_map(|real| {
                let s = &t[8 + 48 * real..8 + 48 * (real + 1)];
                let (ppem_x, ppem_y) = (u16::from(s[44]), u16::from(s[45]));
                (ppem_x != 0 && ppem_y != 0).then_some(Strike {
                    real,
                    ppem_x,
                    ppem_y,
                    ascender: eblc_ascender(s, ppem_y),
                })
            })
            .collect();
        Sbit {
            kind: Some(Kind::Eblc),
            table,
            data,
            strikes,
        }
    }

    fn load_sbix(file: &[u8], table: (usize, usize), upem: u16, hhea_ascender: i16) -> Sbit {
        let Some(t) = file
            .get(table.0..table.0 + table.1)
            .filter(|t| t.len() >= 8)
        else {
            return Sbit::default();
        };
        let version = u16_at(t, 0).unwrap_or(0);
        let flags = u16_at(t, 2).unwrap_or(0);
        let num = u32_at(t, 4).unwrap_or(0) as usize;
        if version < 1 || !(flags == 1 || flags == 3) || num >= 0x10000 {
            return Sbit::default();
        }
        let count = num.min((t.len() - 8) / 4);
        let strikes = (0..count)
            .filter_map(|real| {
                // `tt_face_load_strike_metrics` refuses an offset whose four bytes
                // do not fit in the table; the sum is an `FT_UInt`.
                let offset = u32_at(t, 8 + 4 * real)?;
                if u64::from(offset.wrapping_add(4)) > t.len() as u64 {
                    return None;
                }
                let ppem = u16_at(t, offset as usize)?;
                let scale = div_fix(i64::from(ppem) * 64, i64::from(upem));
                (ppem != 0).then_some(Strike {
                    real,
                    ppem_x: ppem,
                    ppem_y: ppem,
                    ascender: mul_fix(i64::from(hhea_ascender), scale),
                })
            })
            .collect();
        Sbit {
            kind: Some(Kind::Sbix),
            table: (table.0, 8 + 4 * count),
            data: table,
            strikes,
        }
    }

    /// `face->sbit_table_type == TT_SBIT_TABLE_TYPE_SBIX`, which is not the same as the
    /// face having an `sbix` table: `CBLC` and `EBLC` come first.
    pub fn is_sbix(&self) -> bool {
        self.kind == Some(Kind::Sbix)
    }

    pub fn is_empty(&self) -> bool {
        self.strikes.is_empty()
    }

    /// `FT_Match_Size` for a request of `size` pixels in both directions: the position
    /// among the strikes of the first whose ppem is `size`.
    pub fn match_size(&self, size: u32) -> Option<usize> {
        self.strikes
            .iter()
            .position(|s| u32::from(s.ppem_x) == size && u32::from(s.ppem_y) == size)
    }

    /// `FT_Size_Metrics.ascender` after selecting the strike, which a face that is not
    /// scalable takes from the strike.
    pub fn ascender(&self, strike: usize) -> i64 {
        self.strikes[strike].ascender
    }

    /// `tt_face_load_sbit_image` for the glyph `gid` of the strike at `strike`, with
    /// `ppem` the size the face is set to and `advance_of` the `hmtx` advance of a glyph.
    pub fn load_glyph(
        &self,
        file: &[u8],
        strike: usize,
        gid: u32,
        env: &Env<'_>,
    ) -> Result<Bitmap, Failure> {
        let real = self.strikes[strike].real;
        let (Some(table), Some(data)) = (
            file.get(self.table.0..self.table.0 + self.table.1),
            file.get(self.data.0..self.data.0 + self.data.1),
        ) else {
            return fail(error::INVALID_STREAM_OPERATION);
        };
        match self.kind {
            Some(Kind::Sbix) => load_sbix_image(table, data, real, gid, env),
            Some(Kind::Eblc) => load_eblc_image(table, data, real, gid),
            None => fail(error::UNKNOWN_FILE_FORMAT),
        }
    }
}

/// What `tt_face_load_sbit_image` needs of the face beyond its tables.
pub struct Env<'a> {
    pub num_glyphs: u32,
    pub upem: u16,
    /// The pixel size the face is set to (`size->metrics.x_ppem`).
    pub x_ppem: u16,
    pub advance_of: &'a dyn Fn(u32) -> u16,
}

/// The ascender of an `EBLC` strike as `tt_face_load_strike_metrics` settles it.
fn eblc_ascender(strike: &[u8], ppem_y: u16) -> i64 {
    let ascender = i64::from(strike[16] as i8) * 64;
    let descender = i64::from(strike[17] as i8) * 64;
    // Many fonts set both to zero, which is wrong; the extremes stand in for them.
    if ascender != 0 || descender != 0 {
        return ascender;
    }
    let (max_before_bl, min_after_bl) = (i64::from(strike[24] as i8), i64::from(strike[25] as i8));
    if max_before_bl != 0 || min_after_bl != 0 {
        max_before_bl * 64
    } else {
        i64::from(ppem_y) * 64
    }
}

fn load_sbix_image(
    table: &[u8],
    data: &[u8],
    strike: usize,
    mut gid: u32,
    env: &Env<'_>,
) -> Result<Bitmap, Failure> {
    let strike_offset = u32_at(table, 8 + 4 * strike).unwrap_or(0) as u64;
    let size = data.len() as u64;
    let mut depth = 0;
    let (origin_x, origin_y, glyph_start, glyph_end) = loop {
        if gid > env.num_glyphs {
            return fail(error::INVALID_ARGUMENT);
        }
        if strike_offset >= size || size - strike_offset < 4 + u64::from(gid) * 4 + 8 {
            return fail(error::BROKEN_FILE);
        }
        let at = (strike_offset + 4 + u64::from(gid) * 4) as usize;
        let start = u32_at(data, at).ok_or(Failure::Error(error::INVALID_STREAM_OPERATION))?;
        let end = u32_at(data, at + 4).ok_or(Failure::Error(error::INVALID_STREAM_OPERATION))?;
        if start == end {
            return Err(Failure::Missing);
        }
        if start > end || end - start < 8 || size - strike_offset < u64::from(end) {
            return fail(error::BROKEN_FILE);
        }
        let g = (strike_offset + u64::from(start)) as usize;
        let origin_x = u16_at(data, g).unwrap_or(0) as i16;
        let origin_y = u16_at(data, g + 2).unwrap_or(0) as i16;
        let tag = data.get(g + 4..g + 8).unwrap_or(&[0; 4]);
        match tag {
            b"flip" | b"dupe" => {
                if depth < 4 {
                    depth += 1;
                    // `FT_GET_USHORT` reads 0 where less than two bytes of the frame are left.
                    gid = if end - start >= 10 {
                        u32::from(u16_at(data, g + 8).unwrap_or(0))
                    } else {
                        0
                    };
                    continue;
                }
                return fail(error::BROKEN_FILE);
            }
            b"png " => break (origin_x, origin_y, g + 8, g + (end - start) as usize),
            b"jpg " | b"tiff" | b"rgbl" => return fail(error::UNKNOWN_FILE_FORMAT),
            _ => return fail(error::UNIMPLEMENTED_FEATURE),
        }
    };
    let body = data
        .get(glyph_start..glyph_end)
        .ok_or(Failure::Error(error::INVALID_STREAM_OPERATION))?;
    let (width, height) = png::dimensions(body, png::Want::Populate).map_err(|e| match e {
        png::Error::Broken => Failure::Error(error::BROKEN_FILE),
        png::Error::TooLarge => Failure::Error(error::ARRAY_TOO_LARGE),
    })?;
    let advance =
        i32::from((*env.advance_of)(gid)).wrapping_mul(i32::from(env.x_ppem)) / i32::from(env.upem);
    Ok(Bitmap {
        left: i64::from(origin_x),
        top: i64::from((i64::from(origin_y) + i64::from(height as u16)) as i16),
        width: i64::from(width as u16),
        rows: i64::from(height as u16),
        advance: i64::from(advance as u16),
    })
}

/// `TT_SBitDecoderRec`, without the pixels.
struct Decoder<'a> {
    table: &'a [u8],
    data: &'a [u8],
    array: usize,
    count: u64,
    bit_depth: u8,
    height: u16,
    width: u16,
    bearing_x: i16,
    bearing_y: i16,
    advance: u16,
    metrics_loaded: bool,
    allocated: bool,
    /// The glyph slot's bitmap: size and whether it holds a buffer.
    bitmap_width: u32,
    bitmap_rows: u32,
    buffer: bool,
    /// Images loaded for this glyph, components included.
    loads: u32,
    /// Work spent scanning index entries and decoding bitmap data for this glyph.
    work: u32,
    png_checks: HashMap<(u64, u64, u16, u16), bool>,
}

/// The most images one glyph may load, components included. A compound bitmap may name
/// compound bitmaps, so the loads multiply with depth and FreeType, which only limits the
/// depth, takes unbounded time on a font built for it (DIV-062); a font of any use loads a
/// handful. Six levels of 20 components load 67,368,421 images and are within it.
pub const LOAD_BUDGET: u32 = 1 << 27;
const WORK_BUDGET: u32 = 1 << 28;

type Step = Result<(), Failure>;

fn load_eblc_image(table: &[u8], data: &[u8], strike: usize, gid: u32) -> Result<Bitmap, Failure> {
    let mut d = Decoder::new(table, data, strike)?;
    d.load_image(gid, 0, 0, 0)?;
    Ok(Bitmap {
        left: i64::from(d.bearing_x),
        top: i64::from(d.bearing_y),
        width: i64::from(d.bitmap_width),
        rows: i64::from(d.bitmap_rows),
        advance: i64::from(d.advance),
    })
}

impl<'a> Decoder<'a> {
    /// `tt_sbit_decoder_init`.
    fn new(table: &'a [u8], data: &'a [u8], strike: usize) -> Result<Decoder<'a>, Failure> {
        if data.is_empty() {
            return fail(error::TABLE_MISSING);
        }
        let size = table.len();
        if 8 + 48 * strike + 3 * 4 + 34 + 1 > size {
            return fail(error::BROKEN_FILE);
        }
        let p = 8 + 48 * strike;
        let array = u32_at(table, p).unwrap_or(0) as usize;
        let count = u64::from(u32_at(table, p + 8).unwrap_or(0));
        let bit_depth = table[p + 46];
        if array > size || count > ((size - array) / 8) as u64 {
            return fail(error::BROKEN_FILE);
        }
        Ok(Decoder {
            table,
            data,
            array,
            count,
            bit_depth,
            height: 0,
            width: 0,
            bearing_x: 0,
            bearing_y: 0,
            advance: 0,
            metrics_loaded: false,
            allocated: false,
            bitmap_width: 0,
            bitmap_rows: 0,
            buffer: false,
            loads: 0,
            work: 0,
            png_checks: HashMap::new(),
        })
    }

    fn charge(&mut self, amount: u32) -> Step {
        self.work = self
            .work
            .checked_add(amount)
            .ok_or(Failure::Error(error::INVALID_COMPOSITE))?;
        if self.work > WORK_BUDGET {
            return fail(error::INVALID_COMPOSITE);
        }
        Ok(())
    }

    /// `tt_sbit_decoder_alloc_bitmap`.
    fn alloc_bitmap(&mut self) -> Step {
        if !self.metrics_loaded {
            return fail(error::INVALID_ARGUMENT);
        }
        let (width, rows) = (u32::from(self.width), u32::from(self.height));
        self.bitmap_width = width;
        self.bitmap_rows = rows;
        let pitch = match self.bit_depth {
            1 => (width + 7) >> 3,
            2 => (width + 3) >> 2,
            4 => (width + 1) >> 1,
            8 => width,
            32 => width * 4,
            _ => return fail(error::BROKEN_FILE),
        };
        self.buffer = pitch != 0 && rows != 0;
        self.allocated = self.buffer;
        Ok(())
    }

    /// `tt_sbit_decoder_load_metrics`: `buf[*p..]` holds small or big metrics.
    fn load_metrics(&mut self, buf: &[u8], p: &mut usize, limit: usize, big: bool) -> Step {
        let at = *p;
        if at + 5 > limit {
            return fail(error::INVALID_ARGUMENT);
        }
        self.height = u16::from(buf[at]);
        self.width = u16::from(buf[at + 1]);
        self.bearing_x = i16::from(buf[at + 2] as i8);
        self.bearing_y = i16::from(buf[at + 3] as i8);
        self.advance = u16::from(buf[at + 4]);
        let mut next = at + 5;
        if big {
            if next + 3 > limit {
                return fail(error::INVALID_ARGUMENT);
            }
            next += 3;
        }
        self.metrics_loaded = true;
        *p = next;
        Ok(())
    }

    /// `tt_sbit_decoder_load_image`.
    fn load_image(&mut self, gid: u32, x_pos: i32, y_pos: i32, recurse: u32) -> Step {
        let table = self.table;
        let limit = table.len();
        if recurse > 100 {
            return fail(error::INVALID_TABLE);
        }
        self.loads += 1;
        if self.loads > LOAD_BUDGET {
            return fail(error::INVALID_COMPOSITE);
        }
        self.charge(1)?;
        let no_bitmap = |recurse: u32| {
            if recurse != 0 {
                fail(error::INVALID_COMPOSITE)
            } else {
                Err(Failure::Missing)
            }
        };
        let mut p = self.array;
        let mut ranges = self.count;
        let (start, image_offset) = loop {
            if ranges == 0 {
                return no_bitmap(recurse);
            }
            self.charge(1)?;
            let first = u32::from(u16_at(table, p).unwrap_or(0));
            let last = u32::from(u16_at(table, p + 2).unwrap_or(0));
            if gid >= first && gid <= last {
                break (first, u32_at(table, p + 4).unwrap_or(0));
            }
            p += 8;
            ranges -= 1;
        };
        if u64::from(image_offset) > (limit - self.array) as u64 {
            return fail(error::INVALID_TABLE);
        }
        let mut p = self.array + image_offset as usize;
        if p + 8 > limit {
            return no_bitmap(recurse);
        }
        let index_format = u16_at(table, p).unwrap_or(0);
        let image_format = u16_at(table, p + 2).unwrap_or(0);
        let image_offset = u64::from(u32_at(table, p + 4).unwrap_or(0));
        p += 8;
        let delta = (gid - start) as usize;
        let (image_start, image_end): (u64, u64);
        match index_format {
            1 => {
                p += 4 * delta;
                if p + 8 > limit {
                    return no_bitmap(recurse);
                }
                image_start = u64::from(u32_at(table, p).unwrap_or(0));
                image_end = u64::from(u32_at(table, p + 4).unwrap_or(0));
                if image_start == image_end {
                    return no_bitmap(recurse);
                }
            }
            2 => {
                if p + 12 > limit {
                    return no_bitmap(recurse);
                }
                let image_size = u64::from(u32_at(table, p).unwrap_or(0));
                p += 4;
                if self.load_metrics(table, &mut p, limit, true).is_err() {
                    return no_bitmap(recurse);
                }
                image_start = image_size.wrapping_mul(delta as u64);
                image_end = image_start.wrapping_add(image_size);
            }
            3 => {
                p += 2 * delta;
                if p + 4 > limit {
                    return no_bitmap(recurse);
                }
                image_start = u64::from(u16_at(table, p).unwrap_or(0));
                image_end = u64::from(u16_at(table, p + 2).unwrap_or(0));
                if image_start == image_end {
                    return no_bitmap(recurse);
                }
            }
            4 => {
                if p + 4 > limit {
                    return no_bitmap(recurse);
                }
                let num_glyphs = u64::from(u32_at(table, p).unwrap_or(0));
                p += 4;
                if p + 4 > limit || num_glyphs > (((limit - p) >> 2) as u64).wrapping_sub(1) {
                    return no_bitmap(recurse);
                }
                let mut found = None;
                for _ in 0..num_glyphs {
                    self.charge(1)?;
                    let index = u32::from(u16_at(table, p).unwrap_or(0));
                    p += 2;
                    if index == gid {
                        found = Some((
                            u64::from(u16_at(table, p).unwrap_or(0)),
                            u64::from(u16_at(table, p + 4).unwrap_or(0)),
                        ));
                        break;
                    }
                    p += 2;
                }
                let Some((s, e)) = found else {
                    return no_bitmap(recurse);
                };
                image_start = s;
                image_end = e;
            }
            5 | 19 => {
                if p + 16 > limit {
                    return no_bitmap(recurse);
                }
                let image_size = u64::from(u32_at(table, p).unwrap_or(0));
                p += 4;
                if self.load_metrics(table, &mut p, limit, true).is_err() {
                    return no_bitmap(recurse);
                }
                let num_glyphs = u64::from(u32_at(table, p).unwrap_or(0));
                p += 4;
                if num_glyphs > ((limit - p) >> 1) as u64 {
                    return no_bitmap(recurse);
                }
                let mut index = 0;
                while index < num_glyphs {
                    self.charge(1)?;
                    let candidate = u32::from(u16_at(table, p).unwrap_or(0));
                    p += 2;
                    if candidate == gid {
                        break;
                    }
                    index += 1;
                }
                if index >= num_glyphs {
                    return no_bitmap(recurse);
                }
                image_start = image_size.wrapping_mul(index);
                image_end = image_start.wrapping_add(image_size);
            }
            _ => return no_bitmap(recurse),
        }
        if image_start > image_end {
            return no_bitmap(recurse);
        }
        let size = image_end - image_start;
        let start = image_offset + image_start;
        self.load_bitmap(u32::from(image_format), start, size, x_pos, y_pos, recurse)
    }

    /// `tt_sbit_decoder_load_bitmap`.
    fn load_bitmap(
        &mut self,
        format: u32,
        start: u64,
        size: u64,
        x_pos: i32,
        y_pos: i32,
        recurse: u32,
    ) -> Step {
        let data = self.data;
        if size == 0 || start + size > data.len() as u64 {
            return fail(error::INVALID_ARGUMENT);
        }
        let glyph = &data[start as usize..(start + size) as usize];
        let limit = glyph.len();
        let mut p = 0usize;
        match format {
            1 | 2 | 8 | 17 => self.load_metrics(glyph, &mut p, limit, false)?,
            6 | 7 | 9 | 18 => self.load_metrics(glyph, &mut p, limit, true)?,
            _ => {}
        }
        let loader = match format {
            1 | 6 => Loader::ByteAligned,
            2 | 7 => {
                // Apple's AppleMyungJo.ttf says format 7 and holds format 6.
                let (width, height) = (u32::from(self.width), u32::from(self.height));
                let bit_size = (width.wrapping_mul(height).wrapping_add(7)) >> 3;
                let byte_size = height.wrapping_mul((width + 7) >> 3);
                if bit_size < byte_size && byte_size as usize == limit - p {
                    Loader::ByteAligned
                } else {
                    Loader::BitAligned
                }
            }
            5 => Loader::BitAligned,
            8 => {
                if p + 1 > limit {
                    return Ok(());
                }
                p += 1;
                Loader::Compound
            }
            9 => Loader::Compound,
            17..=19 => Loader::Png,
            _ => return fail(error::INVALID_TABLE),
        };
        if !self.allocated {
            self.alloc_bitmap()?;
        }
        let image = &glyph[..limit];
        match loader {
            Loader::ByteAligned => self.load_byte_aligned(image, p, x_pos, y_pos),
            Loader::BitAligned => self.load_bit_aligned(image, p, x_pos, y_pos),
            Loader::Compound => self.load_compound(image, p, x_pos, y_pos, recurse),
            Loader::Png => self.load_png(image, start, p, x_pos, y_pos),
        }
    }

    fn fits(&self, x_pos: i32, y_pos: i32) -> bool {
        let (width, height) = (i64::from(self.width), i64::from(self.height));
        x_pos >= 0
            && y_pos >= 0
            && (i64::from(x_pos) + width) as u32 <= self.bitmap_width
            && (i64::from(y_pos) + height) as u32 <= self.bitmap_rows
    }

    /// `tt_sbit_decoder_load_byte_aligned`.
    fn load_byte_aligned(&mut self, image: &[u8], p: usize, x_pos: i32, y_pos: i32) -> Step {
        if !self.buffer {
            return Ok(());
        }
        let line_bits = i64::from(self.width) * i64::from(self.bit_depth);
        if !self.fits(x_pos, y_pos) {
            return fail(error::BROKEN_FILE);
        }
        if (p as i64) + ((line_bits + 7) >> 3) * i64::from(self.height) > image.len() as i64 {
            return fail(error::BROKEN_FILE);
        }
        Ok(())
    }

    /// `tt_sbit_decoder_load_bit_aligned`.
    fn load_bit_aligned(&mut self, image: &[u8], p: usize, x_pos: i32, y_pos: i32) -> Step {
        let line_bits = i64::from(self.width) * i64::from(self.bit_depth);
        if !self.fits(x_pos, y_pos) {
            return fail(error::BROKEN_FILE);
        }
        if (p as i64) + ((line_bits * i64::from(self.height) + 7) >> 3) > image.len() as i64 {
            return fail(error::BROKEN_FILE);
        }
        Ok(())
    }

    /// `tt_sbit_decoder_load_compound`.
    fn load_compound(
        &mut self,
        image: &[u8],
        mut p: usize,
        x_pos: i32,
        y_pos: i32,
        recurse: u32,
    ) -> Step {
        let kept = (self.bearing_x, self.bearing_y, self.advance);
        let limit = image.len();
        if p + 2 > limit {
            return fail(error::BROKEN_FILE);
        }
        let components = usize::from(u16_at(image, p).unwrap_or(0));
        p += 2;
        if p + 4 * components > limit {
            return fail(error::BROKEN_FILE);
        }
        let mut result = Ok(());
        for _ in 0..components {
            let gindex = u32::from(u16_at(image, p).unwrap_or(0));
            let dx = i32::from(image[p + 2] as i8);
            let dy = i32::from(image[p + 3] as i8);
            p += 4;
            result = self.load_image(gindex, x_pos + dx, y_pos + dy, recurse + 1);
            if result.is_err() {
                break;
            }
        }
        (self.bearing_x, self.bearing_y, self.advance) = kept;
        self.width = u16::from(self.bitmap_width as u8);
        self.height = u16::from(self.bitmap_rows as u8);
        result
    }

    /// `tt_sbit_decoder_load_png` and `Load_SBit_Png` for an image that is not
    /// populating the glyph slot.
    fn load_png(&mut self, image: &[u8], start: u64, p: usize, x_pos: i32, y_pos: i32) -> Step {
        if image.len() - p < 4 {
            return fail(error::BROKEN_FILE);
        }
        let length = u64::from(u32_at(image, p).unwrap_or(0));
        let p = p + 4;
        if ((image.len() - p) as u64) < length {
            return fail(error::BROKEN_FILE);
        }
        if x_pos < 0 || y_pos < 0 {
            return fail(error::INVALID_ARGUMENT);
        }
        if u64::from(x_pos as u32) + u64::from(self.width) > u64::from(self.bitmap_width)
            || u64::from(y_pos as u32) + u64::from(self.height) > u64::from(self.bitmap_rows)
            || self.bit_depth != 32
        {
            return fail(error::INVALID_ARGUMENT);
        }
        let output_bytes = u64::from(self.width) * u64::from(self.height) * 4;
        let kib = (length + output_bytes).div_ceil(1024);
        self.charge(u32::try_from(kib).unwrap_or(u32::MAX))?;
        let expected = png::Want::Size(u32::from(self.width), u32::from(self.height));
        let key = (start + p as u64, length, self.width, self.height);
        let valid = *self
            .png_checks
            .entry(key)
            .or_insert_with(|| png::dimensions(&image[p..p + length as usize], expected).is_ok());
        if valid {
            Ok(())
        } else {
            fail(error::BROKEN_FILE)
        }
    }
}

enum Loader {
    ByteAligned,
    BitAligned,
    Compound,
    Png,
}

#[cfg(test)]
mod work_budget_tests {
    use super::{Decoder, Failure, WORK_BUDGET, error};

    #[test]
    fn png_input_and_output_are_charged_before_decode() {
        let table = [0; 64];
        let data = [1];
        let mut decoder = Decoder::new(&table, &data, 0).unwrap();
        decoder.bit_depth = 32;
        decoder.width = 1;
        decoder.height = 1;
        decoder.bitmap_width = 1;
        decoder.bitmap_rows = 1;
        decoder.work = WORK_BUDGET - 1;
        let mut image = vec![0; 4 + 2048];
        image[..4].copy_from_slice(&2048u32.to_be_bytes());
        assert!(matches!(
            decoder.load_png(&image, 0, 0, 0, 0),
            Err(Failure::Error(error::INVALID_COMPOSITE))
        ));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn strike(ascender: i8, descender: i8, max_before: i8, min_after: i8) -> [u8; 48] {
        let mut s = [0u8; 48];
        s[16] = ascender as u8;
        s[17] = descender as u8;
        s[24] = max_before as u8;
        s[25] = min_after as u8;
        s
    }

    #[test]
    fn a_strike_with_no_ascender_or_descender_takes_the_extremes_or_the_ppem() {
        assert_eq!(eblc_ascender(&strike(7, -2, 0, 0), 9), 7 * 64);
        assert_eq!(eblc_ascender(&strike(0, -2, 5, 0), 9), 0);
        assert_eq!(eblc_ascender(&strike(0, 0, 8, -3), 9), 8 * 64);
        assert_eq!(eblc_ascender(&strike(0, 0, 0, -3), 9), 0);
        assert_eq!(eblc_ascender(&strike(0, 0, 0, 0), 9), 9 * 64);
    }

    #[test]
    fn strikes_match_a_request_by_both_ppems() {
        let sbit = Sbit {
            kind: Some(Kind::Eblc),
            strikes: [(9, 9), (12, 10), (12, 12)]
                .map(|(x, y)| Strike {
                    real: 0,
                    ppem_x: x,
                    ppem_y: y,
                    ascender: 0,
                })
                .to_vec(),
            ..Sbit::default()
        };
        assert_eq!(sbit.match_size(9), Some(0));
        assert_eq!(sbit.match_size(12), Some(2));
        assert_eq!(sbit.match_size(10), None);
    }
}
