//! TrueType glyph loading as FreeType 2.14.3 front-ends it: the face supplies where
//! a glyph's bytes are, and the checks of `TT_Load_Glyph_Header`,
//! `TT_Load_Simple_Glyph` and `TT_Load_Composite_Glyph` decide whether they are
//! accepted before read-fonts parses them.

use read_fonts::{
    tables::glyf::{Anchor, Component, CompositeGlyphFlags, Glyph, Transform},
    types::F2Dot14,
    FontData, FontRead,
};

use super::DrawError;
use read_fonts::types::GlyphId;

/// Where a glyph's bytes lie in the font file.
#[derive(Copy, Clone, Debug, PartialEq, Eq)]
pub struct Frame {
    pub offset: usize,
    pub len: usize,
}

/// What a glyph load needs from the face FreeType would have built, with FreeType's
/// own error strings for what it refuses.
pub trait FaceSource: Send + Sync {
    /// `face->num_glyphs`.
    fn glyph_count(&self) -> u32;
    /// `FT_Get_Char_Index` with the Unicode character map `FT_Open_Face` selected; 0
    /// for no glyph.
    fn char_index(&self, code: u32) -> u32;
    fn units_per_em(&self) -> u16;
    /// The table as HarfBuzz finds it, reading the file's directory itself: FreeType gives
    /// it the whole mapped face.
    fn shaping_table(&self, tag: [u8; 4]) -> Option<&[u8]>;
    /// `tt_face_goto_table`: where the table lies, as FreeType's directory finds it.
    fn table_frame(&self, tag: [u8; 4]) -> Option<Frame>;
    /// Whether `FT_Load_Glyph` hints with the automatic hinter: the face has glyph
    /// locations, no font program and a control value program of at most 7 bytes.
    fn autohinted(&self) -> bool;
    /// Bit 3 of `head.flags`.
    fn integer_ppem(&self) -> bool;
    /// `tt_face_get_location` and the frame `TT_Access_Glyph_Frame` opens: `None`
    /// for a glyph without data.
    fn frame(&self, glyph: u32) -> Result<Option<Frame>, &'static str>;
    /// `tt_face_get_metrics` for horizontal metrics: left side bearing and advance.
    fn h_metrics(&self, glyph: u32) -> (i16, u16);
    /// `TT_Get_VMetrics` of a font without vertical metrics: top side bearing and
    /// advance height for a glyph whose `yMax` is given.
    fn v_metrics(&self, y_max: i32) -> (i16, u16);
}

const REPEAT_FLAG: u8 = 0x08;
const X_SHORT_VECTOR: u8 = 0x02;
const Y_SHORT_VECTOR: u8 = 0x04;
const SAME_X: u8 = 0x10;
const SAME_Y: u8 = 0x20;

const INVALID_OUTLINE: &str = "invalid outline";
const TOO_MANY_HINTS: &str = "too many hints";

/// FreeType's recursion limit for composite glyphs.
pub(crate) const MAX_COMPONENT_DEPTH: usize = 100;

/// What FreeType makes of a glyph's bytes once the header is read.
pub(crate) enum Loaded<'a> {
    /// No bytes, or no contours: a glyph with a zeroed box.
    Empty,
    Glyph(Glyph<'a>),
}

fn be16(bytes: &[u8], at: usize) -> usize {
    usize::from(u16::from_be_bytes([bytes[at], bytes[at + 1]]))
}

/// `TT_Load_Simple_Glyph` up to the last coordinate.
fn check_simple(bytes: &[u8], n_contours: usize) -> Result<(), &'static str> {
    let limit = bytes.len();
    let mut p = 10;
    if n_contours >= 0xFFF || p + 2 * n_contours + 2 > limit {
        return Err(INVALID_OUTLINE);
    }
    let mut last = -1i32;
    for _ in 0..n_contours {
        let end = be16(bytes, p) as i32;
        p += 2;
        if end <= last {
            return Err(INVALID_OUTLINE);
        }
        last = end;
    }
    let n_points = (last + 1) as usize;
    let n_ins = be16(bytes, p);
    p += 2;
    if p + n_ins > limit {
        return Err(TOO_MANY_HINTS);
    }
    p += n_ins;
    let mut flags = Vec::with_capacity(n_points);
    while flags.len() < n_points {
        if p + 1 > limit {
            return Err(INVALID_OUTLINE);
        }
        let c = bytes[p];
        p += 1;
        flags.push(c);
        if c & REPEAT_FLAG != 0 {
            if p + 1 > limit {
                return Err(INVALID_OUTLINE);
            }
            let count = usize::from(bytes[p]);
            p += 1;
            if flags.len() + count > n_points {
                return Err(INVALID_OUTLINE);
            }
            flags.extend(std::iter::repeat_n(c, count));
        }
    }
    for (short, same) in [(X_SHORT_VECTOR, SAME_X), (Y_SHORT_VECTOR, SAME_Y)] {
        for &f in &flags {
            if f & short != 0 {
                if p + 1 > limit {
                    return Err(INVALID_OUTLINE);
                }
                p += 1;
            } else if f & same == 0 {
                if p + 2 > limit {
                    return Err(INVALID_OUTLINE);
                }
                p += 2;
            }
        }
    }
    Ok(())
}

/// The end of the component records of a composite and the flags of the last one,
/// as `TT_Load_Composite_Glyph` accepts them.
pub(crate) fn check_composite(
    bytes: &[u8],
    num_glyphs: u32,
) -> Result<(usize, CompositeGlyphFlags), &'static str> {
    const INVALID_COMPOSITE: &str = "invalid composite glyph";
    let limit = bytes.len();
    let mut p = 10;
    loop {
        if p + 4 > limit {
            return Err(INVALID_COMPOSITE);
        }
        let flags = be16(bytes, p) as u16;
        let index = be16(bytes, p + 2) as u32;
        p += 4;
        if index >= num_glyphs {
            return Err(INVALID_COMPOSITE);
        }
        let mut count = 2;
        if flags & 0x0001 != 0 {
            count += 2;
        }
        if flags & 0x0008 != 0 {
            count += 2;
        } else if flags & 0x0040 != 0 {
            count += 4;
        } else if flags & 0x0080 != 0 {
            count += 8;
        }
        if p + count > limit {
            return Err(INVALID_COMPOSITE);
        }
        p += count;
        if flags & 0x0020 == 0 {
            return Ok((p, CompositeGlyphFlags::from_bits_truncate(flags)));
        }
    }
}

/// `load_truetype_glyph` up to the point where it reads the body of a glyph.
pub(crate) fn load<'a>(
    face: &dyn FaceSource,
    file: &'a [u8],
    glyph: GlyphId,
) -> Result<Loaded<'a>, DrawError> {
    let gid = glyph.to_u32();
    if gid >= face.glyph_count() {
        return Err(DrawError::FreeType("invalid glyph index"));
    }
    let Some(frame) = face.frame(gid).map_err(DrawError::FreeType)? else {
        return Ok(Loaded::Empty);
    };
    let bytes = &file[frame.offset..frame.offset + frame.len];
    if bytes.len() < 10 {
        return Err(DrawError::FreeType(INVALID_OUTLINE));
    }
    let n_contours = i16::from_be_bytes([bytes[0], bytes[1]]);
    if n_contours == 0 {
        return Ok(Loaded::Empty);
    }
    if n_contours > 0 {
        check_simple(bytes, n_contours as usize).map_err(DrawError::FreeType)?;
    } else {
        check_composite(bytes, face.glyph_count()).map_err(DrawError::FreeType)?;
    }
    Glyph::read(FontData::new(bytes))
        .map(Loaded::Glyph)
        .map_err(|_| DrawError::Malformed)
}

/// The instructions of a composite as `TT_Process_Composite_Glyph` reads them: from the
/// file, at the end of the component records, whatever the glyph data says.
pub(crate) fn composite_instructions<'a>(
    face: &dyn FaceSource,
    file: &'a [u8],
    glyph: GlyphId,
) -> Result<&'a [u8], DrawError> {
    let gid = glyph.to_u32();
    let Some(frame) = face.frame(gid).map_err(DrawError::FreeType)? else {
        return Ok(&[]);
    };
    let bytes = &file[frame.offset..frame.offset + frame.len];
    let Ok((end, last)) = check_composite(bytes, face.glyph_count()) else {
        return Ok(&[]);
    };
    if !last.contains(CompositeGlyphFlags::WE_HAVE_INSTRUCTIONS) {
        return Ok(&[]);
    }
    const STREAM: DrawError = DrawError::FreeType("invalid stream operation");
    let at = frame.offset + end;
    let n_ins = file.get(at..at + 2).ok_or(STREAM)?;
    let n_ins = usize::from(u16::from_be_bytes([n_ins[0], n_ins[1]]));
    if n_ins == 0 {
        return Ok(&[]);
    }
    if n_ins > frame.len {
        return Err(DrawError::FreeType(TOO_MANY_HINTS));
    }
    file.get(at + 2..at + 2 + n_ins).ok_or(STREAM)
}

/// The component records of a composite glyph `check_composite` accepted, read as
/// `TT_Load_Composite_Glyph` reads them.
pub(crate) fn parse_components(bytes: &[u8]) -> Vec<Component> {
    let mut out = Vec::new();
    let mut p = 10;
    loop {
        let flags = be16(bytes, p) as u16;
        let glyph = be16(bytes, p + 2) as u32;
        p += 4;
        let words = flags & 0x0001 != 0;
        let anchor = if flags & 0x0002 != 0 {
            if words {
                let (x, y) = (
                    be16(bytes, p) as u16 as i16,
                    be16(bytes, p + 2) as u16 as i16,
                );
                p += 4;
                Anchor::Offset { x, y }
            } else {
                let (x, y) = (bytes[p] as i8, bytes[p + 1] as i8);
                p += 2;
                Anchor::Offset {
                    x: i16::from(x),
                    y: i16::from(y),
                }
            }
        } else if words {
            let (base, component) = (be16(bytes, p) as u16, be16(bytes, p + 2) as u16);
            p += 4;
            Anchor::Point { base, component }
        } else {
            let (base, component) = (u16::from(bytes[p]), u16::from(bytes[p + 1]));
            p += 2;
            Anchor::Point { base, component }
        };
        let short = |p: &mut usize| {
            let v = be16(bytes, *p) as u16 as i16;
            *p += 2;
            F2Dot14::from_bits(v)
        };
        let one = F2Dot14::from_bits(0x4000);
        let zero = F2Dot14::from_bits(0);
        let transform = if flags & 0x0008 != 0 {
            let xx = short(&mut p);
            Transform {
                xx,
                yx: zero,
                xy: zero,
                yy: xx,
            }
        } else if flags & 0x0040 != 0 {
            let xx = short(&mut p);
            let yy = short(&mut p);
            Transform {
                xx,
                yx: zero,
                xy: zero,
                yy,
            }
        } else if flags & 0x0080 != 0 {
            let xx = short(&mut p);
            let yx = short(&mut p);
            let xy = short(&mut p);
            let yy = short(&mut p);
            Transform { xx, yx, xy, yy }
        } else {
            Transform {
                xx: one,
                yx: zero,
                xy: zero,
                yy: one,
            }
        };
        out.push(Component {
            flags: CompositeGlyphFlags::from_bits_truncate(flags),
            glyph: GlyphId::new(glyph),
            anchor,
            transform,
        });
        if flags & 0x0020 == 0 {
            return out;
        }
    }
}
