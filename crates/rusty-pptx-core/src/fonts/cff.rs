//! The CFF part of an OpenType/CFF face as FreeType 2.14.3's `cff` driver reads it
//! (`cff_font_load`, `cff_subfont_load`, `cff_parser_run`, `cff_charset_load`,
//! `cff_encoding_load`, `cff_index_init` and the normalisation in `cff_face_init`), so that
//! a damaged table is accepted, repaired or refused with the error FreeType gives.
//!
//! FreeType reads the table through the stream of the whole file: offsets are relative to
//! the start of the table but nothing stops at its end, only at the end of the file.

use std::collections::HashMap;
use std::sync::Arc;

use super::psnames::NameMap;
use super::sfnt::{FtError, error};

static SID_NAMES: &str = include_str!("data/cff_sid_names.txt");
static CHARSETS: &str = include_str!("data/cff_charsets.txt");
static STANDARD_ENCODING: &str = include_str!("data/cff_standard_encoding.txt");

/// `cff_standard_encoding`: the SID the Standard Encoding gives a character code.
pub fn standard_encoding(code: usize) -> u16 {
    STANDARD_ENCODING
        .split_ascii_whitespace()
        .nth(code)
        .and_then(|v| v.parse().ok())
        .unwrap_or(0)
}

const MAX_STACK_DEPTH: usize = 96;
const CFF2_STACK: usize = 513;
const MAX_CID_FONTS: u64 = 256;
const NO_SID: u32 = 0xFFFF;

/// FreeType's `FT_Long` is 64-bit on LP64 (macOS, Linux) and 32-bit on Windows (LLP64).
const IS_WIN32_LONG: bool = cfg!(windows);

#[inline]
fn ft_long(v: i64, win32: bool) -> i64 {
    if win32 { i64::from(v as i32) } else { v }
}

#[inline]
fn ft_long_max(win32: bool) -> i64 {
    if win32 { i64::from(i32::MAX) } else { i64::MAX }
}

fn parse_int5(bytes: [u8; 4], win32: bool) -> i64 {
    ft_long(i64::from(u32::from_be_bytes(bytes)), win32)
}

fn div_fix_width(a: i64, b: i64, win32: bool) -> i64 {
    let (a, b) = (ft_long(a, win32), ft_long(b, win32));
    let negative = (a < 0) != (b < 0);
    let (a, b) = (a.unsigned_abs(), b.unsigned_abs());
    let q = a
        .wrapping_shl(16)
        .wrapping_add(b >> 1)
        .checked_div(b)
        .unwrap_or(0x7FFF_FFFF) as i64;
    let q = ft_long(q, win32);
    if negative {
        ft_long(q.wrapping_neg(), win32)
    } else {
        q
    }
}

fn div_fix(a: i64, b: i64) -> i64 {
    div_fix_width(a, b, IS_WIN32_LONG)
}

/// `FT_MulDiv`.
fn mul_div_width(a: i64, b: i64, c: i64, win32: bool) -> i64 {
    let (a, b, c) = (ft_long(a, win32), ft_long(b, win32), ft_long(c, win32));
    let negative = ((a < 0) != (b < 0)) != (c < 0);
    let (a, b, c) = (a.unsigned_abs(), b.unsigned_abs(), c.unsigned_abs());
    let d = a
        .wrapping_mul(b)
        .wrapping_add(c >> 1)
        .checked_div(c)
        .map_or(0x7FFF_FFFF, |d| d as i64);
    let d = ft_long(d, win32);
    if negative {
        ft_long(d.wrapping_neg(), win32)
    } else {
        d
    }
}

fn mul_div(a: i64, b: i64, c: i64) -> i64 {
    mul_div_width(a, b, c, IS_WIN32_LONG)
}

/// `FT_Matrix_Multiply_Scaled` on [xx, yx, xy, yy]: `b = a * b`.
fn matrix_multiply_scaled(a: &[i64; 4], b: &mut [i64; 4], scaling: i64) {
    let val = 0x10000 * scaling;
    let [axx, ayx, axy, ayy] = *a;
    let [bxx, byx, bxy, byy] = *b;
    b[0] = mul_div(axx, bxx, val).wrapping_add(mul_div(axy, byx, val));
    b[2] = mul_div(axx, bxy, val).wrapping_add(mul_div(axy, byy, val));
    b[1] = mul_div(ayx, bxx, val).wrapping_add(mul_div(ayy, byx, val));
    b[3] = mul_div(ayx, bxy, val).wrapping_add(mul_div(ayy, byy, val));
}

/// `FT_Vector_Transform_Scaled`.
fn vector_transform_scaled(v: &mut [i64; 2], m: &[i64; 4], scaling: i64) {
    let val = 0x10000 * scaling;
    let [x, y] = *v;
    v[0] = mul_div(x, m[0], val).wrapping_add(mul_div(y, m[2], val));
    v[1] = mul_div(x, m[1], val).wrapping_add(mul_div(y, m[3], val));
}

fn round_fix(a: i64) -> i64 {
    a.wrapping_add(0x8000) & !0xFFFF
}

/// FreeType's `FT_Stream` over the memory of a font file.
struct Stream<'a> {
    data: &'a [u8],
    pos: u64,
}

type R<T> = Result<T, FtError>;

impl<'a> Stream<'a> {
    fn size(&self) -> u64 {
        self.data.len() as u64
    }

    fn seek(&mut self, pos: u64) -> R<()> {
        if pos > self.size() {
            return Err(error::INVALID_STREAM_OPERATION);
        }
        self.pos = pos;
        Ok(())
    }

    fn skip(&mut self, distance: u64) -> R<()> {
        if (distance as i64) < 0 {
            return Err(error::INVALID_STREAM_OPERATION);
        }
        self.seek(self.pos.wrapping_add(distance))
    }

    fn bytes(&mut self, n: u64) -> R<u64> {
        if self.pos.wrapping_add(n).wrapping_sub(1) >= self.size() || n == 0 {
            return Err(error::INVALID_STREAM_OPERATION);
        }
        let mut v = 0u64;
        for i in 0..n {
            v = (v << 8) | u64::from(self.data[(self.pos + i) as usize]);
        }
        self.pos += n;
        Ok(v)
    }

    fn byte(&mut self) -> R<u8> {
        self.bytes(1).map(|v| v as u8)
    }

    fn ushort(&mut self) -> R<u32> {
        self.bytes(2).map(|v| v as u32)
    }

    fn ulong(&mut self) -> R<u32> {
        self.bytes(4).map(|v| v as u32)
    }

    /// `FT_FRAME_EXTRACT`: the start of `count` bytes at the current position.
    fn frame(&mut self, count: u64) -> R<usize> {
        if self.pos >= self.size() || self.size() - self.pos < count {
            return Err(error::INVALID_STREAM_OPERATION);
        }
        let start = self.pos as usize;
        self.pos += count;
        Ok(start)
    }
}

/// `CFF_IndexRec`.
#[derive(Default, Clone)]
struct Index {
    start: u64,
    hdr_size: u64,
    count: u64,
    off_size: u64,
    data_offset: u64,
    data_size: u64,
    bytes: Option<usize>,
    offsets: Option<Vec<u64>>,
}

impl Index {
    /// `cff_index_init`.
    fn init(s: &mut Stream, load: bool, cff2: bool) -> R<Index> {
        let mut idx = Index {
            start: s.pos,
            ..Index::default()
        };
        let count = if cff2 {
            idx.hdr_size = 5;
            u64::from(s.ulong()?)
        } else {
            idx.hdr_size = 3;
            u64::from(s.ushort()?)
        };
        if count > 0 {
            let off_size = s.byte()?;
            if !(1..=4).contains(&off_size) {
                return Err(error::INVALID_TABLE);
            }
            idx.count = count;
            idx.off_size = u64::from(off_size);
            let size = (count + 1) * idx.off_size;
            idx.data_offset = idx.start + idx.hdr_size + size;
            s.skip(size - idx.off_size)?;
            let last = idx.read_offset(s)?;
            if last == 0 {
                return Err(error::INVALID_TABLE);
            }
            let size = last - 1;
            idx.data_size = size;
            if load {
                idx.bytes = Some(s.frame(size)?);
            } else {
                s.skip(size)?;
            }
        }
        Ok(idx)
    }

    /// `cff_index_read_offset`.
    fn read_offset(&self, s: &mut Stream) -> R<u64> {
        if s.pos >= s.size() || s.size() - s.pos < self.off_size {
            return Err(error::INVALID_STREAM_OPERATION);
        }
        s.bytes(self.off_size)
    }

    /// `cff_index_load_offsets`.
    fn load_offsets(&mut self, s: &mut Stream) -> R<()> {
        if self.count > 0 && self.offsets.is_none() {
            let size = (self.count + 1) * self.off_size;
            s.seek(self.start + self.hdr_size)?;
            let at = s.frame(size)?;
            let off = self.off_size as usize;
            self.offsets = Some(
                (0..=self.count as usize)
                    .map(|i| {
                        s.data[at + i * off..at + (i + 1) * off]
                            .iter()
                            .fold(0u64, |v, &b| (v << 8) | u64::from(b))
                    })
                    .collect(),
            );
        }
        Ok(())
    }

    /// `cff_index_access_element`: where the bytes of an element are, in the file.
    fn element(&self, s: &mut Stream, element: u64) -> R<Option<(usize, usize)>> {
        if self.count <= element {
            return Err(error::INVALID_ARGUMENT);
        }
        let mut element = element;
        let mut read_error = Ok(());
        let mut off2 = 0u64;
        let off1;
        match &self.offsets {
            None => {
                s.seek(self.start + self.hdr_size + element * self.off_size)?;
                off1 = self.read_offset(s)?;
                if off1 != 0 {
                    loop {
                        element += 1;
                        match self.read_offset(s) {
                            Ok(v) => {
                                off2 = v;
                                read_error = Ok(());
                            }
                            Err(e) => {
                                off2 = 0;
                                read_error = Err(e);
                            }
                        }
                        if !(off2 == 0 && element < self.count) {
                            break;
                        }
                    }
                }
            }
            Some(offsets) => {
                off1 = offsets[element as usize];
                if off1 != 0 {
                    loop {
                        element += 1;
                        off2 = offsets[element as usize];
                        if !(off2 == 0 && element < self.count) {
                            break;
                        }
                    }
                }
            }
        }
        let size = s.size();
        if off2 > size.wrapping_add(1) || self.data_offset > size.wrapping_sub(off2).wrapping_add(1)
        {
            off2 = size.wrapping_sub(self.data_offset).wrapping_add(1);
        }
        let found = if off1 != 0 && off2 > off1 {
            let len = off2 - off1;
            match self.bytes {
                Some(bytes) => Some((bytes + (off1 as usize - 1), len as usize)),
                None => {
                    s.seek(self.data_offset.wrapping_add(off1).wrapping_sub(1))?;
                    Some((s.frame(len)?, len as usize))
                }
            }
        } else {
            None
        };
        read_error?;
        Ok(found)
    }

    /// `cff_index_get_pointers` without a pool: where each element starts in the loaded
    /// data, and the end of the last, after the clamping of the offsets.
    fn pointers(&self) -> Vec<usize> {
        let Some(offsets) = &self.offsets else {
            return Vec::new();
        };
        if self.count == 0 {
            return Vec::new();
        }
        let mut cur = offsets[0].wrapping_sub(1);
        if cur != 0 {
            cur = 0;
        }
        let mut out = vec![cur as usize];
        for offset in &offsets[1..=self.count as usize] {
            let mut next = offset.wrapping_sub(1);
            if next < cur {
                next = cur;
            } else if next > self.data_size {
                next = self.data_size;
            }
            out.push(next as usize);
            cur = next;
        }
        out
    }

    /// `cff_index_get_pointers` for the strings of an INDEX, as C strings (`pool` set).
    fn strings(&mut self, s: &mut Stream) -> R<Vec<Vec<u8>>> {
        self.load_offsets(s)?;
        if self.count == 0 {
            return Ok(Vec::new());
        }
        let offsets = self.offsets.as_ref().expect("offsets are loaded");
        let org = self.bytes.unwrap_or(0);
        let mut pool = vec![0u8; (self.data_size + self.count) as usize];
        let mut pointers = vec![0usize; self.count as usize + 1];
        let mut cur = offsets[0].wrapping_sub(1);
        if cur != 0 {
            cur = 0;
        }
        pointers[0] = cur as usize;
        let mut extra = 0usize;
        for n in 1..=self.count as usize {
            let mut next = offsets[n].wrapping_sub(1);
            if next < cur {
                next = cur;
            } else if next > self.data_size {
                next = self.data_size;
            }
            pointers[n] = next as usize + extra;
            if next != cur {
                let len = pointers[n] - pointers[n - 1];
                let from = org + cur as usize;
                pool[pointers[n - 1]..pointers[n - 1] + len]
                    .copy_from_slice(&s.data[from..from + len]);
                pool[pointers[n]] = 0;
                pointers[n] += 1;
                extra += 1;
            }
            cur = next;
        }
        Ok((0..self.count as usize)
            .map(|i| {
                let tail = &pool[pointers[i]..];
                tail[..tail.iter().position(|&b| b == 0).unwrap_or(tail.len())].to_vec()
            })
            .collect())
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Num,
    Fixed,
    FixedThousand,
    Delta(u64),
    DeltaFixed(u64),
    FontMatrix,
    Maxstack,
    Vsindex,
    Blend,
    FontBbox,
    PrivateDict,
    MultipleMaster,
    CidRos,
}

#[derive(Clone, Copy, PartialEq)]
enum Field {
    Ignored,
    CharsetOffset,
    EncodingOffset,
    CharstringsOffset,
    CidFdArrayOffset,
    CidFdSelectOffset,
    LocalSubrsOffset,
    DefaultWidth,
    NominalWidth,
    BlueValues,
    OtherBlues,
    FamilyBlues,
    FamilyOtherBlues,
    BlueScale,
    BlueShift,
    BlueFuzz,
    LanguageGroup,
    InitialRandomSeed,
    VstoreOffset,
}

#[derive(Clone, Copy, PartialEq)]
enum DictKind {
    Top1,
    Top2,
    Font2,
}

#[derive(Clone, Copy)]
enum Object {
    Top,
    Private,
    Top2,
    Font2,
    Private2,
}

/// The entries of `cfftoken.h` for the Top DICT and the Private DICT of CFF 1.
fn field(object: Object, code: u16) -> Option<(Kind, Field)> {
    use Field::Ignored as I;
    use Kind::*;
    Some(match (object, code) {
        (Object::Top, 0..=4 | 13 | 0x100 | 0x101 | 0x103..=0x106 | 0x108) => (Num, I),
        (Object::Top, 0x102) => (Fixed, I),
        (Object::Top, 0x107) => (FontMatrix, I),
        (Object::Top, 5) => (FontBbox, I),
        (Object::Top, 15) => (Num, Field::CharsetOffset),
        (Object::Top, 16) => (Num, Field::EncodingOffset),
        (Object::Top, 17) => (Num, Field::CharstringsOffset),
        (Object::Top, 18) => (PrivateDict, I),
        (Object::Top, 0x114 | 0x115 | 0x11F..=0x123 | 0x126) => (Num, I),
        (Object::Top, 0x118) => (MultipleMaster, I),
        (Object::Top, 0x11E) => (CidRos, I),
        (Object::Top, 0x124) => (Num, Field::CidFdArrayOffset),
        (Object::Top, 0x125) => (Num, Field::CidFdSelectOffset),
        (Object::Private, 6) => (DeltaFixed(14), Field::BlueValues),
        (Object::Private, 8) => (DeltaFixed(14), Field::FamilyBlues),
        (Object::Private, 7) => (DeltaFixed(10), Field::OtherBlues),
        (Object::Private, 9) => (DeltaFixed(10), Field::FamilyOtherBlues),
        (Object::Private, 0x109) => (FixedThousand, Field::BlueScale),
        (Object::Private, 0x10A) => (Num, Field::BlueShift),
        (Object::Private, 0x10B) => (Num, Field::BlueFuzz),
        (Object::Private, 0x111) => (Num, Field::LanguageGroup),
        (Object::Private, 0x113) => (Num, Field::InitialRandomSeed),
        (Object::Private, 10 | 11 | 0x10E | 0x110) => (Num, I),
        (Object::Private, 20) => (Num, Field::DefaultWidth),
        (Object::Private, 21) => (Num, Field::NominalWidth),
        (Object::Private, 0x10C | 0x10D) => (Delta(13), I),
        (Object::Private, 0x10F | 0x112) => (Fixed, I),
        (Object::Private, 19) => (Num, Field::LocalSubrsOffset),
        (Object::Top2, 0x107) => (FontMatrix, I),
        (Object::Top2, 17) => (Num, Field::CharstringsOffset),
        (Object::Top2, 0x124) => (Num, Field::CidFdArrayOffset),
        (Object::Top2, 0x125) => (Num, Field::CidFdSelectOffset),
        (Object::Top2, 24) => (Num, Field::VstoreOffset),
        (Object::Top2, 25) => (Maxstack, I),
        (Object::Font2, 18) => (PrivateDict, I),
        (Object::Font2, 0x107) => (FontMatrix, I),
        (Object::Private2, 6) => (DeltaFixed(14), Field::BlueValues),
        (Object::Private2, 8) => (DeltaFixed(14), Field::FamilyBlues),
        (Object::Private2, 7) => (DeltaFixed(10), Field::OtherBlues),
        (Object::Private2, 9) => (DeltaFixed(10), Field::FamilyOtherBlues),
        (Object::Private2, 0x109) => (FixedThousand, Field::BlueScale),
        (Object::Private2, 0x10A) => (Num, Field::BlueShift),
        (Object::Private2, 0x10B) => (Num, Field::BlueFuzz),
        (Object::Private2, 0x111) => (Num, Field::LanguageGroup),
        (Object::Private2, 10 | 11) => (Num, I),
        (Object::Private2, 0x10C | 0x10D) => (Delta(13), I),
        (Object::Private2, 0x112) => (Fixed, I),
        (Object::Private2, 22) => (Vsindex, I),
        (Object::Private2, 23) => (Blend, I),
        (Object::Private2, 19) => (Num, Field::LocalSubrsOffset),
        _ => return None,
    })
}

/// The item variation store of a CFF2 table, as far as the default instance reads it
/// (`cff_vstore_load`): the region count and range validity of each variation data.
#[derive(Clone, Default)]
pub struct VStore {
    /// Per VarData: `(region_index_count, all_indices_in_range)`.
    data: Vec<(usize, bool)>,
}

impl VStore {
    pub fn has_data(&self) -> bool {
        !self.data.is_empty()
    }

    /// `cff_blend_build_vector` with no normalised vector: the number of masters of
    /// `vsindex`, or the error of a store that does not hold it.
    pub fn masters(&self, vsindex: u32) -> R<usize> {
        let Some(&(count, all_valid)) = self.data.get(vsindex as usize) else {
            return Err(error::BROKEN_FILE);
        };
        if !all_valid {
            return Err(error::BROKEN_FILE);
        }
        Ok(count + 1)
    }

    /// `cff_vstore_load`.
    fn load(s: &mut Stream, base: u64, offset: u64) -> R<VStore> {
        let mut store = VStore::default();
        if offset == 0 {
            return Ok(store);
        }
        s.seek(base.wrapping_add(offset))?;
        s.skip(2)?;
        let vs_offset = s.pos;
        if s.ushort()? != 1 {
            return Err(error::BROKEN_FILE);
        }
        let region_list = u64::from(s.ulong()?);
        let data_count = s.ushort()?;
        let mut offsets = Vec::new();
        for _ in 0..data_count {
            offsets.push(u64::from(s.ulong()?));
        }
        s.seek(vs_offset.wrapping_add(region_list))?;
        let axis_count = s.ushort()?;
        let region_count = s.ushort()?;
        for _ in 0..region_count {
            for _ in 0..axis_count {
                s.ushort()?;
                s.ushort()?;
                s.ushort()?;
            }
        }
        let mut seen: std::collections::HashMap<u64, (usize, bool)> =
            std::collections::HashMap::new();
        store.data.reserve(offsets.len());
        for offset in offsets {
            let entry = if let Some(&cached) = seen.get(&offset) {
                cached
            } else {
                s.seek(vs_offset.wrapping_add(offset))?;
                s.skip(4)?;
                let count = s.ushort()? as usize;
                let mut all_valid = true;
                for _ in 0..count {
                    if s.ushort()? >= region_count {
                        all_valid = false;
                    }
                }
                let entry = (count, all_valid);
                seen.insert(offset, entry);
                entry
            };
            store.data.push(entry);
        }
        Ok(store)
    }
}

/// `CFF_BlendRec` for the default instance: whether the blend vector was built and
/// whether a blend operator has been used.
pub struct BlendState<'a> {
    store: &'a VStore,
    used: bool,
}

impl<'a> BlendState<'a> {
    pub fn new(store: &'a VStore) -> Self {
        BlendState { store, used: false }
    }

    fn vector(&self, vsindex: u32) -> R<usize> {
        self.store.masters(vsindex)
    }
}

/// What a DICT sets that the rest of the load, or the face, reads.
#[derive(Clone, Default)]
struct Dict {
    charset_offset: u64,
    encoding_offset: u64,
    charstrings_offset: u64,
    private_offset: u64,
    private_size: u64,
    cid_registry: u32,
    cid_fd_array_offset: u64,
    cid_fd_select_offset: u64,
    local_subrs_offset: u64,
    vstore_offset: u64,
    vsindex: u32,
    default_width: i64,
    nominal_width: i64,
    blues: [Vec<i64>; 4],
    blue_scale: i64,
    blue_shift: i64,
    blue_fuzz: i64,
    language_group: i64,
    initial_random_seed: i64,
    has_font_matrix: bool,
    /// The operands of FontMatrix as they stand in the DICT, when FreeType keeps them.
    font_matrix_raw: Option<(usize, usize)>,
    matrix: [i64; 4],
    offset: [i64; 2],
    units_per_em: u64,
    bbox: [i64; 4],
}

impl Dict {
    fn top_defaults() -> Dict {
        Dict {
            cid_registry: NO_SID,
            matrix: [0x10000, 0, 0, 0x10000],
            ..Dict::default()
        }
    }
}

const POWER_TENS: [i64; 10] = [
    1, 10, 100, 1000, 10000, 100000, 1000000, 10000000, 100000000, 1000000000,
];

/// One slot on the DICT parser's operand stack: either a byte offset into the DICT or a
/// fixed-point value produced by the CFF2 `blend` operator.
#[derive(Clone, Copy)]
enum Operand {
    At(usize),
    Blended(i32),
}

struct Parser<'a> {
    data: &'a [u8],
    limit: usize,
}

impl<'a> Parser<'a> {
    fn new(data: &'a [u8], limit: usize) -> Self {
        Parser { data, limit }
    }

    fn at(&self, i: usize) -> u8 {
        self.data.get(i).copied().unwrap_or(0)
    }

    /// `cff_parse_integer`.
    fn integer(&self, start: usize) -> i64 {
        let v = i64::from(self.at(start));
        let p = start + 1;
        let bad = |n: usize| p + n > self.limit && self.limit >= p;
        if v == 28 {
            if bad(2) {
                return 0;
            }
            i64::from(i16::from_be_bytes([self.at(p), self.at(p + 1)]))
        } else if v == 29 {
            if bad(4) {
                return 0;
            }
            parse_int5(
                [self.at(p), self.at(p + 1), self.at(p + 2), self.at(p + 3)],
                IS_WIN32_LONG,
            )
        } else if v < 247 {
            v - 139
        } else if v < 251 {
            if bad(1) {
                return 0;
            }
            (v - 247) * 256 + i64::from(self.at(p)) + 108
        } else {
            if bad(1) {
                return 0;
            }
            -(v - 251) * 256 - i64::from(self.at(p)) - 108
        }
    }

    /// `cff_parse_real`; `scaling` is `Some` when the caller wants the scaling factor.
    fn real(&self, start: usize, power_ten: i64, mut scaling: Option<&mut i64>) -> i64 {
        let mut p = start;
        if let Some(s) = scaling.as_deref_mut() {
            *s = 0;
        }
        let (mut number, mut exponent, mut exponent_add) = (0i64, 0i64, 0i64);
        let (mut integer_length, mut fraction_length) = (0i64, 0i64);
        let (mut sign, mut exponent_sign, mut have_overflow) = (false, false, false);
        let mut phase = 4u32;
        let mut nib;
        let advance = |p: &mut usize, phase: u32| -> bool {
            if phase != 0 {
                *p += 1;
                if *p + 1 > self.limit && self.limit >= *p {
                    return false;
                }
            }
            true
        };
        loop {
            if !advance(&mut p, phase) {
                return 0;
            }
            nib = i64::from((self.at(p) >> phase) & 0xF);
            phase = 4 - phase;
            if nib == 0xE {
                sign = true;
            } else if nib > 9 {
                break;
            } else if number >= 0xCCC_CCCC {
                exponent_add += 1;
            } else if nib != 0 || number != 0 {
                integer_length += 1;
                number = number * 10 + nib;
            }
        }
        if nib == 0xA {
            loop {
                if !advance(&mut p, phase) {
                    return 0;
                }
                nib = i64::from((self.at(p) >> phase) & 0xF);
                phase = 4 - phase;
                if nib >= 10 {
                    break;
                }
                if nib == 0 && number == 0 {
                    exponent_add -= 1;
                } else if number < 0xCCC_CCCC && fraction_length < 9 {
                    fraction_length += 1;
                    number = number * 10 + nib;
                }
            }
        }
        if nib == 12 {
            exponent_sign = true;
            nib = 11;
        }
        if nib == 11 {
            loop {
                if !advance(&mut p, phase) {
                    return 0;
                }
                nib = i64::from((self.at(p) >> phase) & 0xF);
                phase = 4 - phase;
                if nib >= 10 {
                    break;
                }
                if exponent > 1000 {
                    have_overflow = true;
                } else {
                    exponent = exponent * 10 + nib;
                }
            }
            if exponent_sign {
                exponent = -exponent;
            }
        }
        let signed = |result: i64| if sign { -result } else { result };
        if number == 0 {
            return signed(0);
        }
        if have_overflow {
            return signed(if exponent_sign { 0 } else { 0x7FFF_FFFF });
        }
        exponent += power_ten + exponent_add;
        let result;
        if let Some(scaling) = scaling {
            fraction_length += integer_length;
            exponent += integer_length;
            if fraction_length <= 5 {
                if number > 0x7FFF {
                    result = div_fix(number, 10);
                    *scaling = exponent - fraction_length + 1;
                } else {
                    if exponent > 0 {
                        let new_fraction_length = exponent.min(5);
                        let shift = new_fraction_length - fraction_length;
                        if shift > 0 {
                            exponent -= new_fraction_length;
                            number *= POWER_TENS[shift as usize];
                            if number > 0x7FFF {
                                number /= 10;
                                exponent += 1;
                            }
                        } else {
                            exponent -= fraction_length;
                        }
                    } else {
                        exponent -= fraction_length;
                    }
                    result = ((number as u64) << 16) as i64;
                    *scaling = exponent;
                }
            } else if number / POWER_TENS[(fraction_length - 5) as usize] > 0x7FFF {
                result = div_fix(number, POWER_TENS[(fraction_length - 4) as usize]);
                *scaling = exponent - 4;
            } else {
                result = div_fix(number, POWER_TENS[(fraction_length - 5) as usize]);
                *scaling = exponent - 5;
            }
        } else {
            integer_length += exponent;
            fraction_length -= exponent;
            if integer_length > 5 {
                return signed(0x7FFF_FFFF);
            }
            if integer_length < -5 {
                return signed(0);
            }
            if integer_length < 0 {
                number /= POWER_TENS[(-integer_length) as usize];
                fraction_length += integer_length;
            }
            if fraction_length == 10 {
                number /= 10;
                fraction_length -= 1;
            }
            if fraction_length > 0 {
                if number / POWER_TENS[fraction_length as usize] > 0x7FFF {
                    return signed(0);
                }
                result = div_fix(number, POWER_TENS[fraction_length as usize]);
            } else {
                number *= POWER_TENS[(-fraction_length) as usize];
                if number > 0x7FFF {
                    return signed(0x7FFF_FFFF);
                }
                result = ((number as u64) << 16) as i64;
            }
        }
        signed(result)
    }

    /// `cff_parse_num`.
    fn num(&self, d: Operand) -> i64 {
        let d = match d {
            Operand::Blended(sum) => {
                let v = ((sum >> 8) as u32 & 0x00FF_FFFF) + 0x80;
                return i64::from((v >> 8) as i16);
            }
            Operand::At(d) => d,
        };
        if self.at(d) == 30 {
            self.real(d, 0, None) >> 16
        } else {
            self.integer(d)
        }
    }

    /// `cff_parse_fixed` and `cff_parse_fixed_scaled`.
    fn fixed(&self, d: Operand, scaling: usize) -> i64 {
        let d = match d {
            Operand::Blended(sum) => {
                let mut val = i64::from(sum);
                if scaling != 0 {
                    let limit = ft_long_max(IS_WIN32_LONG) / POWER_TENS[scaling];
                    if val.abs() > limit {
                        return if val > 0 { 0x7FFF_FFFF } else { -0x7FFF_FFFF };
                    }
                    val *= POWER_TENS[scaling];
                }
                return val;
            }
            Operand::At(d) => d,
        };
        if self.at(d) == 30 {
            return self.real(d, scaling as i64, None);
        }
        let mut val = self.integer(d);
        if scaling != 0 {
            let limit = ft_long_max(IS_WIN32_LONG) / POWER_TENS[scaling];
            if (val.abs() << 16) > limit {
                return if val > 0 { 0x7FFF_FFFF } else { -0x7FFF_FFFF };
            }
            val *= POWER_TENS[scaling];
        }
        if val > 0x7FFF {
            0x7FFF_FFFF
        } else if val < -0x7FFF {
            -0x7FFF_FFFF
        } else {
            ((val as u64) << 16) as i64
        }
    }

    /// `cff_parse_fixed_dynamic`.
    fn fixed_dynamic(&self, d: Operand, scaling: &mut i64) -> i64 {
        let d = match d {
            Operand::Blended(sum) => {
                // `cff_parse_integer` on the byte 255 of the 5-byte number.
                *scaling = 0;
                let number = -4 * 256 - i64::from((sum >> 24) as u8) - 108;
                return ((number as u64) << 16) as i64;
            }
            Operand::At(d) => d,
        };
        if self.at(d) == 30 {
            return self.real(d, 0, Some(scaling));
        }
        let number = self.integer(d);
        if number > 0x7FFF {
            let mut integer_length = 5usize;
            while integer_length < 10 {
                if number < POWER_TENS[integer_length] {
                    break;
                }
                integer_length += 1;
            }
            if number / POWER_TENS[integer_length - 5] > 0x7FFF {
                *scaling = integer_length as i64 - 4;
                div_fix(number, POWER_TENS[integer_length - 4])
            } else {
                *scaling = integer_length as i64 - 5;
                div_fix(number, POWER_TENS[integer_length - 5])
            }
        } else {
            *scaling = 0;
            ((number as u64) << 16) as i64
        }
    }

    /// `cff_parse_font_matrix`.
    fn font_matrix(&self, stack: &[Operand], op_at: usize, dict: &mut Dict) -> R<()> {
        if stack.len() < 6 {
            return Err(error::STACK_UNDERFLOW);
        }
        dict.has_font_matrix = true;
        let mut values = [0i64; 6];
        let mut scalings = [0i64; 6];
        let (mut max_scaling, mut min_scaling) = (i64::MIN, i64::MAX);
        for i in 0..6 {
            values[i] = self.fixed_dynamic(stack[i], &mut scalings[i]);
            if values[i] != 0 {
                max_scaling = max_scaling.max(scalings[i]);
                min_scaling = min_scaling.min(scalings[i]);
            }
        }
        dict.font_matrix_raw = None;
        let unlikely = |dict: &mut Dict| {
            dict.matrix = [0x10000, 0, 0, 0x10000];
            dict.offset = [0, 0];
            dict.units_per_em = 1;
        };
        if !(-9..=0).contains(&max_scaling) || !(0..=9).contains(&(max_scaling - min_scaling)) {
            unlikely(dict);
            return Ok(());
        }
        for i in 0..6 {
            let value = values[i];
            if value == 0 {
                continue;
            }
            let divisor = POWER_TENS[(max_scaling - scalings[i]) as usize];
            let half = divisor >> 1;
            values[i] = if value < 0 {
                if i64::MIN + half < value {
                    (value - half) / divisor
                } else {
                    i64::MIN / divisor
                }
            } else if i64::MAX - half > value {
                (value + half) / divisor
            } else {
                i64::MAX / divisor
            };
        }
        dict.matrix = [values[0], values[1], values[2], values[3]];
        dict.offset = [values[4], values[5]];
        dict.units_per_em = POWER_TENS[(-max_scaling) as usize] as u64;
        if !matrix_check(dict.matrix) {
            unlikely(dict);
        } else if let Operand::At(first) = stack[0] {
            dict.font_matrix_raw = Some((first, op_at));
        }
        Ok(())
    }

    /// `cff_parser_run`; `stack_size` is the capacity of the operand stack.
    fn run(
        &self,
        start: usize,
        object: Object,
        stack_size: usize,
        dict: &mut Dict,
        mut blend: Option<&mut BlendState>,
    ) -> R<()> {
        let mut p = start;
        let mut stack: Vec<Operand> = Vec::new();
        while p < self.limit {
            let mut v = u32::from(self.at(p));
            if v >= 27 && v != 31 && v != 255 {
                if stack.len() >= stack_size {
                    return Err(error::INVALID_ARGUMENT);
                }
                stack.push(Operand::At(p));
                if v == 30 {
                    p += 1;
                    loop {
                        if p >= self.limit {
                            return Ok(());
                        }
                        v = u32::from(self.at(p) >> 4);
                        if v == 15 {
                            break;
                        }
                        v = u32::from(self.at(p) & 0xF);
                        if v == 15 {
                            break;
                        }
                        p += 1;
                    }
                } else if v == 28 {
                    p += 2;
                } else if v == 29 {
                    p += 4;
                } else if v > 246 {
                    p += 1;
                }
            } else {
                if stack.len() >= stack_size {
                    return Err(error::INVALID_ARGUMENT);
                }
                let num_args = stack.len();
                let op_at = p;
                let mut code = v as u16;
                if v == 12 {
                    p += 1;
                    if p >= self.limit {
                        return Err(error::INVALID_ARGUMENT);
                    }
                    code = 0x100 | u16::from(self.at(p));
                }
                if let Some((kind, target)) = field(object, code) {
                    if !matches!(kind, Kind::Delta(_) | Kind::DeltaFixed(_)) && num_args < 1 {
                        return Err(error::INVALID_ARGUMENT);
                    }
                    match kind {
                        Kind::Num | Kind::Fixed | Kind::FixedThousand => {
                            let val = match kind {
                                Kind::Num => self.num(stack[0]),
                                Kind::Fixed => self.fixed(stack[0], 0),
                                _ => self.fixed(stack[0], 3),
                            };
                            match target {
                                Field::CharsetOffset => dict.charset_offset = val as u64,
                                Field::EncodingOffset => dict.encoding_offset = val as u64,
                                Field::CharstringsOffset => dict.charstrings_offset = val as u64,
                                Field::CidFdArrayOffset => dict.cid_fd_array_offset = val as u64,
                                Field::CidFdSelectOffset => dict.cid_fd_select_offset = val as u64,
                                Field::LocalSubrsOffset => dict.local_subrs_offset = val as u64,
                                Field::VstoreOffset => dict.vstore_offset = val as u64,
                                Field::DefaultWidth => dict.default_width = val,
                                Field::NominalWidth => dict.nominal_width = val,
                                Field::BlueScale => dict.blue_scale = val,
                                Field::BlueShift => dict.blue_shift = val,
                                Field::BlueFuzz => dict.blue_fuzz = val,
                                Field::LanguageGroup => dict.language_group = i64::from(val as i32),
                                Field::InitialRandomSeed => dict.initial_random_seed = val,
                                _ => {}
                            }
                        }
                        Kind::Delta(max) | Kind::DeltaFixed(max) => {
                            let n = (num_args as u64).min(max) as usize;
                            let mut sum = 0i64;
                            let mut values = Vec::with_capacity(n);
                            for &at in &stack[..n] {
                                let v = if matches!(kind, Kind::Delta(_)) {
                                    self.num(at)
                                } else {
                                    self.fixed(at, 0)
                                };
                                sum = sum.wrapping_add(v);
                                values.push(sum);
                            }
                            match target {
                                Field::BlueValues => dict.blues[0] = values,
                                Field::OtherBlues => dict.blues[1] = values,
                                Field::FamilyBlues => dict.blues[2] = values,
                                Field::FamilyOtherBlues => dict.blues[3] = values,
                                _ => {}
                            }
                        }
                        Kind::FontMatrix => self.font_matrix(&stack, op_at, dict)?,
                        Kind::Maxstack => {}
                        Kind::Vsindex => {
                            let state = blend.as_deref_mut().ok_or(error::BROKEN_FILE)?;
                            if state.used {
                                return Err(error::SYNTAX_ERROR);
                            }
                            dict.vsindex = self.num(stack[0]) as u32;
                        }
                        Kind::Blend => {
                            let state = blend.as_deref_mut().ok_or(error::BROKEN_FILE)?;
                            let len = state.vector(dict.vsindex)?;
                            let blends = self.num(stack[stack.len() - 1]) as u32 as usize;
                            if blends > stack_size {
                                return Err(error::BROKEN_FILE);
                            }
                            let operands = blends.wrapping_mul(len);
                            let count = stack.len() - 1;
                            if operands > count {
                                return Err(error::STACK_UNDERFLOW);
                            }
                            let base = count - operands;
                            for i in 0..blends {
                                let sum = self.fixed(stack[base + i], 0) as i32;
                                stack[base + i] = Operand::Blended(sum);
                            }
                            stack.truncate(base + blends);
                            state.used = true;
                            p += 1;
                            continue;
                        }
                        Kind::FontBbox => {
                            if stack.len() < 4 {
                                return Err(error::STACK_UNDERFLOW);
                            }
                            for (i, slot) in dict.bbox.iter_mut().enumerate() {
                                *slot = round_fix(self.fixed(stack[i], 0));
                            }
                        }
                        Kind::PrivateDict => {
                            if stack.len() < 2 {
                                return Err(error::STACK_UNDERFLOW);
                            }
                            let size = self.num(stack[0]);
                            if size < 0 {
                                return Err(error::BROKEN_FILE);
                            }
                            dict.private_size = size as u64;
                            let offset = self.num(stack[1]);
                            if offset < 0 {
                                return Err(error::BROKEN_FILE);
                            }
                            dict.private_offset = offset as u64;
                        }
                        Kind::MultipleMaster => {
                            if stack.len() < 5 {
                                return Err(error::STACK_UNDERFLOW);
                            }
                            let designs = self.num(stack[0]);
                            if !(2..=16).contains(&designs) {
                                return Err(error::BROKEN_FILE);
                            }
                        }
                        Kind::CidRos => {
                            if stack.len() < 3 {
                                return Err(error::STACK_UNDERFLOW);
                            }
                            dict.cid_registry = self.num(stack[0]) as u32;
                            self.num(stack[1]);
                            self.num(stack[2]);
                        }
                    }
                }
                stack.clear();
            }
            p += 1;
        }
        Ok(())
    }
}

/// `FT_Matrix_Check`.
fn matrix_check([xx, xy, yx, yy]: [i64; 4]) -> bool {
    let val = xx.abs() | xy.abs() | yx.abs() | yy.abs();
    if val == 0 || val > 0x7FFF_FFFF {
        return false;
    }
    let shift = (63 - val.leading_zeros() as i32) - 12;
    let (mut xx, mut xy, mut yx, mut yy) = (xx, xy, yx, yy);
    if shift > 0 {
        xx >>= shift;
        xy >>= shift;
        yx >>= shift;
        yy >>= shift;
    }
    let temp1 = 32u64.wrapping_mul(
        xx.wrapping_mul(yy)
            .wrapping_sub(xy.wrapping_mul(yx))
            .unsigned_abs(),
    );
    let temp2 = (xx.wrapping_mul(xx) as u64)
        .wrapping_add(xy.wrapping_mul(xy) as u64)
        .wrapping_add(yx.wrapping_mul(yx) as u64)
        .wrapping_add(yy.wrapping_mul(yy) as u64);
    temp1 > temp2
}

/// The elements of an INDEX that is read through pointers: the offsets of their starts
/// in the file, `count + 1` of them.
#[derive(Clone, Default)]
pub struct Subrs {
    pub bytes: usize,
    pub pointers: Vec<usize>,
}

impl Subrs {
    fn of(index: &Index) -> Subrs {
        Subrs {
            bytes: index.bytes.unwrap_or(0),
            pointers: index.pointers(),
        }
    }

    pub fn count(&self) -> usize {
        self.pointers.len().saturating_sub(1)
    }
}

#[derive(Clone)]
pub struct SubFont {
    dict: Dict,
    pub default_width: i64,
    pub nominal_width: i64,
    private: Dict,
    pub locals: Arc<Subrs>,
}

impl SubFont {
    pub fn vsindex(&self) -> u32 {
        self.private.vsindex
    }

    pub fn initial_random_seed(&self) -> u32 {
        let seed = self.private.initial_random_seed as i32;
        if seed > 0 { seed as u32 } else { 987_654_321 }
    }
}

/// `CFF_FDSelect`: where its data is in the file.
#[derive(Clone)]
pub struct FdSelect {
    format: u8,
    start: usize,
    size: usize,
}

/// The range cache of `cff_fd_select_get`, which a face keeps between glyph loads.
#[derive(Clone, Copy, Default)]
pub struct FdCache {
    first: u32,
    count: u32,
    fd: u8,
}

impl FdSelect {
    /// Whether `get` answers the same for a glyph whatever it was asked before. Its cache
    /// holds the range last found, and that range is the whole answer for its glyphs only
    /// when the range boundaries of the face increase.
    pub fn is_stateless(&self, data: &[u8]) -> bool {
        if self.format != 3 {
            return true;
        }
        let d = data.get(self.start..self.start + self.size).unwrap_or(&[]);
        let boundary = |i: usize| {
            d.get(3 * i..3 * i + 2)
                .map(|b| u16::from_be_bytes([b[0], b[1]]))
        };
        let boundaries = self.size.saturating_sub(2) / 3 + 1;
        (1..boundaries).all(|i| boundary(i - 1) < boundary(i))
    }

    /// `cff_fd_select_get`, with its cache.
    pub fn get(&self, data: &[u8], glyph: u32, cache: &mut FdCache) -> u8 {
        let d = data.get(self.start..self.start + self.size).unwrap_or(&[]);
        match self.format {
            0 => d.get(glyph as usize).copied().unwrap_or(0),
            3 => {
                if glyph.wrapping_sub(cache.first) < cache.count {
                    return cache.fd;
                }
                let at = |i: usize| d.get(i).copied().map_or(0, u32::from);
                let short = |i: usize| (at(i) << 8) | at(i + 1);
                let mut p = 0usize;
                let mut first = short(p);
                p += 2;
                loop {
                    if glyph < first {
                        return 0;
                    }
                    let fd = at(p) as u8;
                    p += 1;
                    let limit = short(p);
                    p += 2;
                    if glyph < limit {
                        *cache = FdCache {
                            first,
                            count: limit.wrapping_sub(first),
                            fd,
                        };
                        return fd;
                    }
                    first = limit;
                    if p >= d.len() {
                        return 0;
                    }
                }
            }
            _ => 0,
        }
    }
}

/// A DICT number for a 16.16 fixed-point value: an integer when it is one, else a real.
fn dict_number(out: &mut Vec<u8>, fixed: i64) {
    if fixed & 0xFFFF == 0 && (i64::from(i32::MIN)..=i64::from(i32::MAX)).contains(&(fixed >> 16)) {
        out.push(29);
        out.extend(((fixed >> 16) as i32).to_be_bytes());
        return;
    }
    let magnitude = fixed.unsigned_abs();
    let mut text = String::new();
    if fixed < 0 {
        text.push('-');
    }
    text.push_str(&(magnitude >> 16).to_string());
    let fraction = magnitude & 0xFFFF;
    if fraction != 0 {
        let digits = format!("{:016}", fraction * 152_587_890_625);
        text.push('.');
        text.push_str(digits.trim_end_matches('0'));
    }
    let mut nibbles: Vec<u8> = text
        .bytes()
        .map(|c| match c {
            b'-' => 0xE,
            b'.' => 0xA,
            d => d - b'0',
        })
        .collect();
    nibbles.push(0xF);
    if nibbles.len() % 2 == 1 {
        nibbles.push(0xF);
    }
    out.push(30);
    out.extend(nibbles.chunks(2).map(|pair| (pair[0] << 4) | pair[1]));
}

/// The Private DICT the hinter reads, written from the values FreeType took.
fn encode_private(private: &Dict) -> Vec<u8> {
    let mut out = Vec::new();
    let int = |out: &mut Vec<u8>, v: i64| {
        out.push(29);
        out.extend((v as i32).to_be_bytes());
    };
    for (values, op) in private.blues.iter().zip([6u8, 7, 8, 9]) {
        if values.is_empty() {
            continue;
        }
        // A zone list FreeType reads two values at a time takes a zero for the missing
        // one; `cf2_blues_init` ignores a FamilyBlues list of a single value.
        if op == 8 && values.len() == 1 {
            continue;
        }
        let mut absolute = values.clone();
        if absolute.len() % 2 == 1 {
            absolute.push(0);
        }
        let mut previous = 0i32;
        for v in absolute {
            let v = v as i32;
            dict_number(&mut out, i64::from(v.wrapping_sub(previous)));
            previous = v;
        }
        out.push(op);
    }
    // skrifa reads a BlueScale written as a real by FreeType's rule (times 1000, zero when
    // that does not fit); a scale above 30 is far past the clamp by the zone heights.
    dict_number(
        &mut out,
        div_fix(private.blue_scale, 1000 << 16).min(30 << 16),
    );
    out.extend([12, 9]);
    int(&mut out, private.blue_shift);
    out.extend([12, 10]);
    int(&mut out, private.blue_fuzz);
    out.extend([12, 11]);
    int(&mut out, private.language_group);
    out.extend([12, 17]);
    int(&mut out, private.default_width);
    out.push(20);
    int(&mut out, private.nominal_width);
    out.push(21);
    out
}

/// What a glyph load reads of the font: the CharStrings INDEX, the subroutines and the
/// subfonts.
#[derive(Clone)]
pub struct Glyphs {
    pub num_glyphs: u32,
    charstrings: Index,
    pub globals: Subrs,
    pub top: SubFont,
    pub subfonts: Vec<SubFont>,
    pub fd_select: Option<FdSelect>,
    pub sids: Option<Vec<u16>>,
    pub cff2: bool,
    pub vstore: VStore,
}

/// What `cff_slot_load` takes from the subfont of a glyph: the font matrix and offset
/// (normalised) and the two units per em that scale the glyph when they differ.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct GlyphFrame {
    pub matrix: [i64; 4],
    pub offset: [i64; 2],
    pub top_upm: i64,
    pub sub_upm: i64,
}

impl GlyphFrame {
    pub fn is_identity(&self) -> bool {
        self.matrix == [0x10000, 0, 0, 0x10000] && self.offset == [0, 0]
    }
}

impl Glyphs {
    /// The frame of subfont `fd` (clamped as `cff_slot_load` does), or of the top font.
    pub fn frame(&self, fd: u8) -> GlyphFrame {
        let top = &self.top.dict;
        match self.subfonts.len() {
            0 => GlyphFrame {
                matrix: top.matrix,
                offset: top.offset,
                top_upm: top.units_per_em as i64,
                sub_upm: top.units_per_em as i64,
            },
            n => {
                let sub = &self.subfonts[usize::from(fd).min(n - 1)].dict;
                GlyphFrame {
                    matrix: sub.matrix,
                    offset: sub.offset,
                    top_upm: top.units_per_em as i64,
                    sub_upm: sub.units_per_em as i64,
                }
            }
        }
    }

    /// The CFF table skrifa reads in place of the face's own: a Top DICT written from the
    /// values FreeType took from the original, whatever else that held, an empty
    /// CharStrings INDEX (the charstrings are run from the original) and the Private DICT
    /// as FreeType read it.
    pub fn skrifa_table(&self) -> Vec<u8> {
        let top = &self.top.dict;
        let cid = top.cid_registry != NO_SID;
        // The Private DICTs: the top font's, or one for each of a CID font's subfonts.
        let with_fds = cid || self.cff2;
        let owners: Vec<&SubFont> = if with_fds {
            self.subfonts.iter().collect()
        } else if top.private_offset != 0 && top.private_size != 0 {
            vec![&self.top]
        } else {
            Vec::new()
        };
        let privates: Vec<Vec<u8>> = owners
            .iter()
            .map(|sub| {
                if sub.dict.private_offset != 0 && sub.dict.private_size != 0 {
                    encode_private(&sub.private)
                } else {
                    Vec::new()
                }
            })
            .collect();
        let int = |out: &mut Vec<u8>, v: u64| {
            out.push(29);
            out.extend((v as u32).to_be_bytes());
        };
        let font_dicts = |private_ats: &[usize]| -> Vec<Vec<u8>> {
            owners
                .iter()
                .zip(&privates)
                .zip(private_ats)
                .map(|((_, private), &at)| {
                    let mut dict = Vec::new();
                    // A Font DICT without a Private operator is refused by skrifa; an empty
                    // Private DICT (size 0) is what FreeType skips.
                    int(&mut dict, private.len() as u64);
                    int(&mut dict, at as u64);
                    dict.push(18);
                    dict
                })
                .collect()
        };
        let fd_array = |private_ats: &[usize]| -> Vec<u8> {
            let dicts = font_dicts(private_ats);
            let mut out = Vec::new();
            out.extend((dicts.len() as u16).to_be_bytes());
            if dicts.is_empty() {
                return out;
            }
            out.push(4);
            let mut at = 1u32;
            out.extend(at.to_be_bytes());
            for dict in &dicts {
                at += dict.len() as u32;
                out.extend(at.to_be_bytes());
            }
            for dict in dicts {
                out.extend(dict);
            }
            out
        };
        let build =
            |charstrings_at: usize, fd_array_at: usize, fd_select_at: usize, private_at: usize| {
                let mut dict = Vec::new();
                int(&mut dict, charstrings_at as u64);
                dict.push(17);
                if cid {
                    int(&mut dict, u64::from(top.cid_registry));
                    int(&mut dict, 0);
                    int(&mut dict, 0);
                    dict.extend([12, 30]);
                }
                if with_fds {
                    int(&mut dict, fd_array_at as u64);
                    dict.extend([12, 36]);
                    int(&mut dict, fd_select_at as u64);
                    dict.extend([12, 37]);
                } else if let Some(private) = privates.first().filter(|p| !p.is_empty()) {
                    int(&mut dict, private.len() as u64);
                    int(&mut dict, private_at as u64);
                    dict.push(18);
                }
                let mut out = vec![1, 0, 4, 4];
                out.extend([0, 1, 1, 1, 2, b'A']);
                out.extend([0, 1, 2, 0, 1]);
                out.extend(((dict.len() + 1) as u16).to_be_bytes());
                out.extend(dict);
                out.extend([0, 0, 0, 0]);
                out
            };
        // FreeType picks the subfont of a glyph itself; skrifa is given a selection that
        // always parses.
        const FD_SELECT: [u8; 8] = [3, 0, 1, 0, 0, 0, 0xFF, 0xFF];
        let head = build(0, 0, 0, 0).len();
        let fd_len = if with_fds {
            fd_array(&vec![0; owners.len()]).len()
        } else {
            0
        };
        let select_len = if with_fds { FD_SELECT.len() } else { 0 };
        let mut private_ats = Vec::new();
        let mut at = head + 2 + fd_len + select_len;
        for private in &privates {
            private_ats.push(at);
            at += private.len();
        }
        let mut table = build(
            head,
            head + 2,
            head + 2 + fd_len,
            private_ats.first().copied().unwrap_or(0),
        );
        table.extend([0, 0]);
        if with_fds {
            table.extend(fd_array(&private_ats));
            table.extend(FD_SELECT);
        }
        for private in &privates {
            table.extend(private);
        }
        table
    }

    /// `cff_get_glyph_data`: the bytes of a charstring, empty when the element is.
    pub fn charstring(&self, data: &[u8], glyph: u32) -> R<(usize, usize)> {
        let mut s = Stream { data, pos: 0 };
        Ok(self
            .charstrings
            .element(&mut s, u64::from(glyph))?
            .unwrap_or((0, 0)))
    }
}

/// A CFF font as the `cff` driver holds it after `cff_face_init`.
pub struct CffFont {
    pub num_glyphs: u32,
    /// The glyph names' string table and the SID of each glyph, absent when the
    /// charset was not loaded (no glyphs).
    sids: Option<Vec<u16>>,
    strings: Vec<Vec<u8>>,
    pub cid_keyed: bool,
    pub units_per_em: u64,
    pub bbox: [i64; 4],
    pub glyphs: Glyphs,
}

fn standard_string(sid: u32) -> Option<&'static str> {
    SID_NAMES.lines().nth(sid as usize)
}

impl CffFont {
    /// `cff_index_get_sid_string`.
    fn sid_string(&self, sid: u32) -> Option<Vec<u8>> {
        if sid == NO_SID {
            return None;
        }
        if sid > 390 {
            return self.strings.get(sid as usize - 391).cloned();
        }
        standard_string(sid).map(|s| s.as_bytes().to_vec())
    }

    /// The Unicode map `cff_cmap_unicode_init` builds from the glyph names.
    pub fn unicode_map(&self) -> Option<NameMap> {
        let sids = self.sids.as_ref()?;
        NameMap::from_names(self.num_glyphs, |glyph| {
            let sid = u32::from(*sids.get(glyph as usize)?);
            self.sid_string(sid)
        })
    }

    /// `cff_font_load` for the table that starts at `base`, then the normalisation of
    /// `cff_face_init`. `head_upem` stands where the face has a `head` table.
    pub fn load(data: &[u8], base: u64, pure_cff: bool, cff2: bool, head_upem: u64) -> R<CffFont> {
        let mut s = Stream { data, pos: base };
        let version_major = s.byte()?;
        let _minor = s.byte()?;
        let header_size = s.byte()?;
        let early = |e: FtError| {
            if pure_cff {
                error::UNKNOWN_FILE_FORMAT
            } else {
                e
            }
        };
        let (font_dict_index, mut global_subrs, strings);
        if cff2 {
            if version_major != 2 || header_size < 5 {
                return Err(error::UNKNOWN_FILE_FORMAT);
            }
            let top_dict_length = s.ushort()?;
            s.seek(base.wrapping_add(u64::from(header_size)))
                .map_err(|_| early(error::INVALID_STREAM_OPERATION))?;
            font_dict_index = Index {
                data_offset: s.pos,
                data_size: u64::from(top_dict_length),
                ..Index::default()
            };
            s.skip(u64::from(top_dict_length))?;
            global_subrs = Index::init(&mut s, true, true)?;
            strings = Vec::new();
        } else {
            let absolute_offset = s.byte()?;
            if version_major != 1 || header_size < 4 || absolute_offset > 4 {
                return Err(error::UNKNOWN_FILE_FORMAT);
            }
            s.seek(base.wrapping_add(u64::from(header_size)))
                .map_err(|_| early(error::INVALID_STREAM_OPERATION))?;
            let name_index = Index::init(&mut s, false, false).map_err(early)?;
            if name_index.count > 1 && name_index.data_size < name_index.count {
                return Err(if pure_cff {
                    error::UNKNOWN_FILE_FORMAT
                } else {
                    error::BROKEN_FILE
                });
            }
            font_dict_index = Index::init(&mut s, false, false)?;
            let mut string_index = Index::init(&mut s, true, false)?;
            global_subrs = Index::init(&mut s, true, false)?;
            strings = string_index.strings(&mut s)?;
            if name_index.count > font_dict_index.count {
                return Err(error::BROKEN_FILE);
            }
            if !pure_cff && name_index.count > 1 {
                return Err(error::BROKEN_FILE);
            }
        }

        let no_store = VStore::default();
        let mut local_subrs: HashMap<u64, Arc<Subrs>> = HashMap::new();
        let top_kind = if cff2 { DictKind::Top2 } else { DictKind::Top1 };
        // The Private DICTs of a CFF2 table are parsed after its variation store, which
        // the Top DICT names; FreeType loads the Top DICT's own Private DICT first (none).
        let top = Self::subfont_load(
            &mut s,
            &font_dict_index,
            0,
            base,
            top_kind,
            &no_store,
            &mut local_subrs,
        )?;
        let dict = &top.dict;
        s.seek(base.wrapping_add(dict.charstrings_offset))?;
        let charstrings_index = Index::init(&mut s, false, cff2)?;

        let mut subfonts = Vec::new();
        let mut fd_select = None;
        let mut vstore = VStore::default();
        if dict.cid_registry != NO_SID || cff2 {
            vstore = VStore::load(&mut s, base, dict.vstore_offset)?;
            s.seek(base.wrapping_add(dict.cid_fd_array_offset))?;
            let fd_index = Index::init(&mut s, false, cff2)?;
            if fd_index.count <= MAX_CID_FONTS {
                let kind = if cff2 {
                    DictKind::Font2
                } else {
                    DictKind::Top1
                };
                for i in 0..fd_index.count {
                    subfonts.push(Self::subfont_load(
                        &mut s,
                        &fd_index,
                        i,
                        base,
                        kind,
                        &vstore,
                        &mut local_subrs,
                    )?);
                }
                if !cff2 || fd_index.count > 1 {
                    fd_select = Some(Self::load_fd_select(
                        &mut s,
                        charstrings_index.count,
                        base.wrapping_add(dict.cid_fd_select_offset),
                    )?);
                }
            }
        }
        if dict.charstrings_offset == 0 {
            return Err(error::BROKEN_FILE);
        }
        let num_glyphs = charstrings_index.count as u32;
        global_subrs.load_offsets(&mut s)?;
        let mut sids = None;
        if !cff2 && num_glyphs > 0 {
            let charset = Self::charset_load(&mut s, num_glyphs, base, dict.charset_offset)?;
            if dict.cid_registry == NO_SID {
                Self::encoding_load(&mut s, base, dict.encoding_offset)?;
            }
            sids = Some(charset);
        }

        let mut top = top;
        if !top.dict.has_font_matrix {
            top.dict.units_per_em = if pure_cff { 1000 } else { head_upem };
        }
        normalise(&mut top.dict);
        for sub in subfonts.iter_mut().rev() {
            let sub = &mut sub.dict;
            if sub.has_font_matrix {
                if top.dict.has_font_matrix {
                    let scaling = if top.dict.units_per_em > 1 && sub.units_per_em > 1 {
                        top.dict.units_per_em.min(sub.units_per_em) as i64
                    } else {
                        1
                    };
                    matrix_multiply_scaled(&top.dict.matrix, &mut sub.matrix, scaling);
                    vector_transform_scaled(&mut sub.offset, &top.dict.matrix, scaling);
                    sub.units_per_em = mul_div(
                        sub.units_per_em as i64,
                        top.dict.units_per_em as i64,
                        scaling,
                    ) as u64;
                }
            } else {
                sub.matrix = top.dict.matrix;
                sub.offset = top.dict.offset;
                sub.units_per_em = top.dict.units_per_em;
            }
            normalise(sub);
        }
        let units_per_em = top.dict.units_per_em;
        let bbox = top.dict.bbox;
        let cid_keyed = top.dict.cid_registry != NO_SID;
        let glyphs = Glyphs {
            num_glyphs,
            charstrings: charstrings_index,
            globals: Subrs::of(&global_subrs),
            top,
            subfonts,
            fd_select,
            sids: sids.clone(),
            cff2,
            vstore,
        };
        Ok(CffFont {
            num_glyphs,
            sids,
            strings,
            cid_keyed,
            units_per_em,
            bbox,
            glyphs,
        })
    }

    /// `cff_subfont_load` (`cff_load_private_dict` and the local subrs). `idx` holds the
    /// DICT: an INDEX, or for the Top DICT of a CFF2 table the bytes after the header.
    fn subfont_load(
        s: &mut Stream,
        idx: &Index,
        font_index: u64,
        base: u64,
        kind: DictKind,
        vstore: &VStore,
        local_subrs: &mut HashMap<u64, Arc<Subrs>>,
    ) -> R<SubFont> {
        let cff2 = kind != DictKind::Top1;
        let mut dict = Dict::top_defaults();
        let object = match kind {
            DictKind::Top1 => Object::Top,
            DictKind::Top2 => Object::Top2,
            DictKind::Font2 => Object::Font2,
        };
        let stack = if cff2 { CFF2_STACK } else { MAX_STACK_DEPTH };
        let range = if idx.count != 0 {
            idx.element(s, font_index)?
        } else {
            s.seek(idx.data_offset)?;
            let start = s.frame(idx.data_size)?;
            Some((start, idx.data_size as usize))
        };
        if let Some((start, len)) = range {
            Parser::new(s.data, start + len).run(start, object, stack, &mut dict, None)?;
        } else {
            Parser::new(s.data, 0).run(0, object, stack, &mut dict, None)?;
        }
        let mut private = Dict::default();
        let mut locals = Arc::new(Subrs::default());
        if dict.cid_registry != NO_SID {
            return Ok(SubFont {
                dict,
                default_width: 0,
                nominal_width: 0,
                private,
                locals,
            });
        }
        if dict.private_offset != 0 && dict.private_size != 0 {
            s.seek(base.wrapping_add(dict.private_offset))?;
            let start = s.frame(dict.private_size)?;
            let parser = Parser::new(s.data, start + dict.private_size as usize);
            private = Dict {
                blue_shift: 7,
                blue_fuzz: 1,
                blue_scale: (0.039625 * 65536.0 * 1000.0) as i64,
                ..Dict::default()
            };
            if cff2 {
                let mut blend = BlendState::new(vstore);
                parser.run(
                    start,
                    Object::Private2,
                    CFF2_STACK + 1,
                    &mut private,
                    Some(&mut blend),
                )?;
            } else {
                parser.run(
                    start,
                    Object::Private,
                    MAX_STACK_DEPTH + 1,
                    &mut private,
                    None,
                )?;
            }
            let even = private.blues[0].len() & !1;
            private.blues[0].truncate(even);
            if !(0..=1000).contains(&private.blue_shift) {
                private.blue_shift = 7;
            }
            if !(0..=1000).contains(&private.blue_fuzz) {
                private.blue_fuzz = 1;
            }
        }
        if private.local_subrs_offset != 0 {
            let pos = base
                .wrapping_add(dict.private_offset)
                .wrapping_add(private.local_subrs_offset);
            locals = if let Some(cached) = local_subrs.get(&pos) {
                Arc::clone(cached)
            } else {
                s.seek(pos)?;
                let mut local = Index::init(s, true, cff2)?;
                local.load_offsets(s)?;
                let loaded = Arc::new(Subrs::of(&local));
                local_subrs.insert(pos, Arc::clone(&loaded));
                loaded
            };
        }
        Ok(SubFont {
            dict,
            default_width: private.default_width,
            nominal_width: private.nominal_width,
            private,
            locals,
        })
    }

    /// `CFF_Load_FD_Select`.
    fn load_fd_select(s: &mut Stream, num_glyphs: u64, offset: u64) -> R<FdSelect> {
        s.seek(offset)?;
        let format = s.byte()?;
        let data_size = match format {
            0 => num_glyphs,
            3 => {
                let ranges = u64::from(s.ushort()?);
                if ranges == 0 {
                    return Err(error::BROKEN_FILE);
                }
                ranges * 3 + 2
            }
            _ => return Err(error::BROKEN_FILE),
        };
        let start = s.frame(data_size)?;
        Ok(FdSelect {
            format,
            start,
            size: data_size as usize,
        })
    }

    /// `cff_charset_load`: the SID of each glyph.
    fn charset_load(s: &mut Stream, num_glyphs: u32, base: u64, offset: u64) -> R<Vec<u16>> {
        let count = num_glyphs as usize;
        if offset > 2 {
            s.seek(base.wrapping_add(offset))?;
            let format = s.byte()?;
            let mut sids = vec![0u16; count];
            match format {
                0 => {
                    if count > 0 {
                        s.frame((count as u64 - 1) * 2)?;
                        let at = s.pos as usize - (count - 1) * 2;
                        for (j, sid) in sids.iter_mut().enumerate().skip(1) {
                            let o = at + (j - 1) * 2;
                            *sid = u16::from_be_bytes([s.data[o], s.data[o + 1]]);
                        }
                    }
                }
                1 | 2 => {
                    let mut j = 1usize;
                    while j < count {
                        let mut glyph_sid = s.ushort()?;
                        let mut nleft = if format == 2 {
                            s.ushort()?
                        } else {
                            u32::from(s.byte()?)
                        };
                        if i64::from(glyph_sid) > 0xFFFF - i64::from(nleft) {
                            nleft = (0xFFFF - i64::from(glyph_sid)) as u32;
                        }
                        let mut i = 0;
                        while j < count && i <= nleft {
                            sids[j] = glyph_sid as u16;
                            i += 1;
                            j += 1;
                            glyph_sid += 1;
                        }
                    }
                }
                _ => return Err(error::BROKEN_FILE),
            }
            return Ok(sids);
        }
        let predefined = |len: usize, table: Option<usize>| -> R<Vec<u16>> {
            if count > len {
                return Err(error::BROKEN_FILE);
            }
            Ok(match table {
                None => (0..count as u16).collect(),
                Some(line) => CHARSETS
                    .lines()
                    .nth(line)
                    .unwrap_or("")
                    .split(' ')
                    .take(count)
                    .map(|v| v.parse().unwrap_or(0))
                    .collect(),
            })
        };
        match offset {
            0 => predefined(229, None),
            1 => predefined(166, Some(0)),
            _ => predefined(87, Some(1)),
        }
    }

    /// `cff_encoding_load`, for the errors it can give.
    fn encoding_load(s: &mut Stream, base: u64, offset: u64) -> R<()> {
        if offset <= 1 {
            return Ok(());
        }
        s.seek(base.wrapping_add(offset))?;
        let format = s.byte()?;
        let count = u64::from(s.byte()?);
        match format & 0x7F {
            0 => {
                s.frame(count)?;
            }
            1 => {
                for _ in 0..count {
                    s.byte()?;
                    s.byte()?;
                }
            }
            _ => return Err(error::BROKEN_FILE),
        }
        if format & 0x80 != 0 {
            for _ in 0..s.byte()? {
                s.byte()?;
                s.ushort()?;
            }
        }
        Ok(())
    }
}

/// The normalisation of the font matrix and units per em in `cff_face_init`.
fn normalise(dict: &mut Dict) {
    let temp = if dict.matrix[3] != 0 {
        dict.matrix[3].abs()
    } else {
        dict.matrix[1].abs()
    };
    if temp != 0x10000 {
        dict.units_per_em = div_fix(dict.units_per_em as i64, temp) as u64;
        for m in &mut dict.matrix {
            *m = div_fix(*m, temp);
        }
        for o in &mut dict.offset {
            *o = div_fix(*o, temp);
        }
    }
    for o in &mut dict.offset {
        *o >>= 16;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse_fixed(bytes: &[u8]) -> i64 {
        Parser::new(bytes, bytes.len()).fixed(Operand::At(0), 0)
    }

    /// The four results are `FT_MulDiv` of the same operands in Pillow's libfreetype, from the
    /// probe scripts/probe_font_cff_faces.py, run on the oracle interpreter.
    #[test]
    fn mul_div_wraps_in_64_bits_as_freetype_does() {
        assert_eq!(
            mul_div_width((1 << 33) + 1, 1 << 33, 3, false),
            2_863_311_531
        );
        assert_eq!(mul_div_width(-(1 << 40), 1 << 40, 7, false), 0);
        assert_eq!(mul_div_width(5, 7, 0, false), 0x7FFF_FFFF);
        assert_eq!(mul_div_width(5, -7, 0, false), -0x7FFF_FFFF);
        if !IS_WIN32_LONG {
            assert_eq!(mul_div((1 << 33) + 1, 1 << 33, 3), 2_863_311_531);
            assert_eq!(mul_div(-(1 << 40), 1 << 40, 7), 0);
        }
        assert_eq!(mul_div(5, 7, 0), 0x7FFF_FFFF);
        assert_eq!(mul_div(5, -7, 0), -0x7FFF_FFFF);
    }

    #[test]
    fn cff_loader_models_32bit_ft_long_for_windows() {
        // On Windows (32-bit FT_Long), a 5-byte DICT int >= 2^31 is negative; on LP64 it stays positive.
        assert_eq!(parse_int5([0x80, 0x00, 0x00, 0x00], true), -2_147_483_648);
        assert_eq!(parse_int5([0x80, 0x00, 0x00, 0x00], false), 2_147_483_648);
        assert_eq!(parse_int5([0xFF, 0xFF, 0xFF, 0xFF], true), -1);
        assert_eq!(parse_int5([0xFF, 0xFF, 0xFF, 0xFF], false), 4_294_967_295);
        // 32-bit FT_Long overflow limit for scaling=3 (1000) is i32::MAX / 1000 = 2_147_483.
        assert_eq!(ft_long_max(true) / POWER_TENS[3], 2_147_483);
        // div_fix wraps at 32 bits on Windows.
        assert_eq!(div_fix_width(0x1_0000, 1, true), 0);
        assert_eq!(div_fix_width(0x1_0000, 1, false), 1i64 << 32);
    }

    #[test]
    fn written_numbers_read_back_as_the_same_fixed_value() {
        for value in [
            0i64,
            1 << 16,
            -(1 << 16),
            3,
            -3,
            0x8000,
            0x4000,
            0x27A000,
            -0x6A_8000,
        ] {
            let mut bytes = Vec::new();
            dict_number(&mut bytes, value);
            let read = if bytes[0] == 29 {
                i64::from(i32::from_be_bytes(bytes[1..5].try_into().unwrap())) << 16
            } else {
                parse_fixed(&bytes)
            };
            assert_eq!(read, value, "{bytes:02x?}");
        }
    }

    #[test]
    fn a_frame_at_the_end_of_the_file_fails_even_when_empty() {
        let data = [0u8; 8];
        let mut s = Stream {
            data: &data,
            pos: 8,
        };
        assert_eq!(s.frame(0), Err(error::INVALID_STREAM_OPERATION));
        let mut s = Stream {
            data: &data,
            pos: 7,
        };
        assert!(s.frame(1).is_ok());
        let mut s = Stream {
            data: &data,
            pos: 0,
        };
        assert_eq!(s.seek(9), Err(error::INVALID_STREAM_OPERATION));
    }

    #[test]
    fn an_index_with_an_offset_size_of_zero_is_a_broken_table() {
        let data = [0u8, 1, 0, 1, 1];
        let mut s = Stream {
            data: &data,
            pos: 0,
        };
        assert_eq!(
            Index::init(&mut s, false, false).err(),
            Some(error::INVALID_TABLE)
        );
    }

    #[test]
    fn dict_operands_beyond_the_stack_are_an_invalid_argument() {
        let dict = vec![139u8; MAX_STACK_DEPTH + 1];
        let parser = Parser::new(&dict, dict.len());
        let mut out = Dict::top_defaults();
        assert_eq!(
            parser.run(0, Object::Top, MAX_STACK_DEPTH, &mut out, None),
            Err(error::INVALID_ARGUMENT)
        );
    }
}
