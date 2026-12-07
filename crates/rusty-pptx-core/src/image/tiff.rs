//! TIFF image file directories as Pillow's `ImageFileDirectory_v2` decodes them, plus `TiffImageFile`.

use super::fp::{Fail, Fp, R, idx};
use super::tiff_tables::{COMPRESSION_INFO, OPEN_INFO};
use super::{DpiValue, Opened, RawDpi};

const MM: &[u8] = b"MM";

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"MM\x00\x2a")
        || prefix.starts_with(b"II\x2a\x00")
        || prefix.starts_with(b"MM\x2a\x00")
        || prefix.starts_with(b"II\x00\x2a")
        || prefix.starts_with(b"MM\x00\x2b")
        || prefix.starts_with(b"II\x2b\x00")
}

/// A decoded tag value, shaped the way Pillow stores it (scalar, tuple, bytes, str, IFDRational).
#[derive(Clone, Debug)]
pub(crate) enum V {
    Int(i128),
    Float(f64),
    /// IFDRational: a zero denominator is NaN.
    Rat(i128, i128),
    Str(String),
    Bytes(Vec<u8>),
    Tuple(Vec<V>),
}

impl V {
    pub(crate) fn float(&self) -> Option<f64> {
        match self {
            V::Int(i) => Some(*i as f64),
            V::Float(f) => Some(*f),
            V::Rat(_, 0) => Some(f64::NAN),
            V::Rat(n, d) => Some(*n as f64 / *d as f64),
            _ => None,
        }
    }

    /// Python `value == n` for an integer `n`.
    pub(crate) fn eq_int(&self, n: i128) -> bool {
        match self {
            V::Int(i) => *i == n,
            V::Float(f) => *f == n as f64,
            V::Rat(_, 0) => false,
            V::Rat(a, b) => *a == n * *b,
            _ => false,
        }
    }

    pub(crate) fn int(&self) -> Option<i128> {
        match self {
            V::Int(i) => Some(*i),
            _ => None,
        }
    }

    pub(crate) fn truthy(&self) -> bool {
        match self {
            V::Int(i) => *i != 0,
            V::Float(f) => *f != 0.0,
            V::Rat(_, 0) => true,
            V::Rat(n, _) => *n != 0,
            V::Str(s) => !s.is_empty(),
            V::Bytes(b) => !b.is_empty(),
            V::Tuple(t) => !t.is_empty(),
        }
    }

    /// The value as `info["dpi"]` holds it.
    pub(crate) fn dpi_value(&self) -> DpiValue {
        match self {
            V::Int(i) => DpiValue::Int(*i),
            V::Float(f) => DpiValue::Float(*f),
            V::Rat(n, d) => DpiValue::Rational(*n, *d),
            V::Str(s) => DpiValue::Str(s.clone()),
            V::Bytes(b) => DpiValue::Bytes(b.clone()),
            V::Tuple(t) => DpiValue::Tuple(t.iter().map(V::dpi_value).collect()),
        }
    }

    /// `value * 2.54`; None when Python raises TypeError.
    fn times_2_54(&self) -> Option<f64> {
        self.float().map(|f| f * 2.54)
    }
}

fn int_eq_any(v: &V, set: &[i128]) -> bool {
    set.iter().any(|n| v.eq_int(*n))
}

#[derive(Clone, Copy)]
enum Typ {
    Byte,
    Ascii,
    Rational,
    Undefined,
    SRational,
    Basic(usize, char),
}

fn typ_info(typ: u16) -> Option<(usize, Typ)> {
    Some(match typ {
        1 => (1, Typ::Byte),
        2 => (1, Typ::Ascii),
        3 => (2, Typ::Basic(2, 'H')),
        4 => (4, Typ::Basic(4, 'L')),
        5 => (8, Typ::Rational),
        6 => (1, Typ::Basic(1, 'b')),
        7 => (1, Typ::Undefined),
        8 => (2, Typ::Basic(2, 'h')),
        9 => (4, Typ::Basic(4, 'l')),
        10 => (8, Typ::SRational),
        11 => (4, Typ::Basic(4, 'f')),
        12 => (8, Typ::Basic(8, 'd')),
        13 => (4, Typ::Basic(4, 'L')),
        16 => (8, Typ::Basic(8, 'Q')),
        _ => return None,
    })
}

/// `TiffTags.lookup(tag).enum` for tags that accept ASCII enum names in `_setitem`.
fn cvt_enum(tag: u16, s: &str) -> Option<i128> {
    Some(match (tag, s) {
        (259, "Uncompressed") => 1,
        (259, "CCITT 1d") => 2,
        (259, "Group 3 Fax") => 3,
        (259, "Group 4 Fax") => 4,
        (259, "LZW") => 5,
        (259, "JPEG") => 6,
        (259, "PackBits") => 32773,
        (262, "WhiteIsZero") => 0,
        (262, "BlackIsZero") => 1,
        (262, "RGB") => 2,
        (262, "RGB Palette") => 3,
        (262, "Transparency Mask") => 4,
        (262, "CMYK") => 5,
        (262, "YCbCr") => 6,
        (262, "CieLAB") => 8,
        (262, "CFA") => 32803,
        (262, "LinearRaw") => 32892,
        (284, "Contiguous") => 1,
        (284, "Separate") => 2,
        (296, "none") => 1,
        (296, "inch") => 2,
        (296, "cm") => 3,
        (317, "none") => 1,
        (317, "Horizontal Differencing") => 2,
        (50741, "Unsafe") => 0,
        (50741, "Safe") => 1,
        _ => return None,
    })
}

/// `TiffTags.lookup(tag).length` for the tags this module reads.
fn tag_length(tag: u16) -> Option<usize> {
    match tag {
        258 | 273 | 320 | 324 | 338 | 339 | 700 => Some(0),
        256 | 257 | 259 | 262 | 266 | 274 | 277 | 278 | 282 | 283 | 284 | 296 | 322 | 323
        | 34665 | 34675 | 34853 | 45057 | 45058 => Some(1),
        _ => None,
    }
}

pub(crate) struct Ifd {
    big: bool,
    bigtiff: bool,
    pub(crate) next: u64,
    entries: Vec<(u16, u16, Vec<u8>)>,
    pub(crate) tag_data_size: u128,
}

impl Ifd {
    pub(crate) fn new(ifh: &[u8]) -> R<Ifd> {
        if !accept(ifh) {
            return Err(Fail::Skip);
        }
        let big = &ifh[..2] == MM;
        let bigtiff = idx(ifh, 2)? == 43;
        let mut ifd = Ifd {
            big,
            bigtiff,
            next: 0,
            entries: Vec::new(),
            tag_data_size: 0,
        };
        ifd.next = if bigtiff {
            ifd.unpack_exact(ifh.get(8..).unwrap_or(&[]), 8)?
        } else {
            ifd.unpack_exact(ifh.get(4..).unwrap_or(&[]), 4)?
        };
        Ok(ifd)
    }

    fn unpack_exact(&self, s: &[u8], n: usize) -> R<u64> {
        if s.len() != n {
            return Err(Fail::Skip);
        }
        Ok(self.uint(s))
    }

    fn uint(&self, s: &[u8]) -> u64 {
        let mut v = 0u64;
        if self.big {
            for &b in s {
                v = (v << 8) | u64::from(b);
            }
        } else {
            for &b in s.iter().rev() {
                v = (v << 8) | u64::from(b);
            }
        }
        v
    }

    pub(crate) fn prefix_is_mm(&self) -> bool {
        self.big
    }

    pub(crate) fn contains(&self, tag: u16) -> bool {
        self.entries.iter().any(|e| e.0 == tag)
    }

    /// `ImageFileDirectory_v2.load`; a short read ends loading without an error.
    pub(crate) fn load(&mut self, stream: &[u8], offset: usize, limit: Option<u128>) {
        self.entries.clear();
        self.tag_data_size = 0;
        let mut fp = Fp::new(stream);
        fp.seek(offset);
        let mut limit_bytes = stream.len() as u128;
        if let Some(l) = limit {
            limit_bytes = limit_bytes.min(l);
        }
        let _ = self.load_inner(&mut fp, limit_bytes);
    }

    fn ensure_read<'a>(fp: &mut Fp<'a>, n: usize) -> Result<&'a [u8], ()> {
        let s = fp.read(n);
        if s.len() == n { Ok(s) } else { Err(()) }
    }

    fn load_inner(&mut self, fp: &mut Fp, limit: u128) -> Result<(), ()> {
        let count_len = if self.bigtiff { 8 } else { 2 };
        let tag_count = self.uint(Self::ensure_read(fp, count_len)?);
        let (entry_len, inline) = if self.bigtiff { (20, 8) } else { (12, 4) };
        let mut total: u128 = 0;
        let mut seen = std::collections::HashSet::new();
        let mut i = 0;
        while i < tag_count {
            i += 1;
            let e = Self::ensure_read(fp, entry_len)?;
            let tag = self.uint(&e[..2]) as u16;
            let typ = self.uint(&e[2..4]) as u16;
            let count = if self.bigtiff {
                u128::from(self.uint(&e[4..12]))
            } else {
                u128::from(self.uint(&e[4..8]))
            };
            let field = &e[entry_len - inline..];
            if seen.contains(&tag) {
                continue;
            }
            let Some((unit, _)) = typ_info(typ) else {
                continue;
            };
            let size = count * unit as u128;
            let data: Vec<u8>;
            if size > inline as u128 {
                let here = fp.tell();
                let off = self.uint(field);
                if off >= 1 << 63 {
                    continue;
                }
                total += size;
                if total > limit {
                    continue;
                }
                self.tag_data_size += size;
                fp.seek(usize::try_from(off).unwrap_or(usize::MAX));
                let got = fp.read(usize::try_from(size).unwrap_or(usize::MAX));
                if (got.len() as u128) < size {
                    return Err(());
                }
                data = got.to_vec();
                fp.seek(here);
            } else {
                data = field[..size as usize].to_vec();
            }
            if data.is_empty() {
                continue;
            }
            seen.insert(tag);
            self.entries.push((tag, typ, data));
        }
        let n = Self::ensure_read(fp, if self.bigtiff { 8 } else { 4 })?;
        self.next = self.uint(n);
        Ok(())
    }

    /// `ifd.get(tag)` after `_setitem`'s shaping; None for a missing tag (KeyError).
    pub(crate) fn get(&self, tag: u16) -> Option<V> {
        let (_, typ, data) = self.entries.iter().find(|e| e.0 == tag)?;
        let (unit, kind) = typ_info(*typ)?;
        let values: Vec<V> = match kind {
            Typ::Byte | Typ::Undefined => vec![V::Bytes(data.clone())],
            Typ::Ascii => {
                let d = data.strip_suffix(&[0]).unwrap_or(data);
                let s: String = d.iter().map(|&b| b as char).collect();
                let v = match cvt_enum(tag, &s) {
                    Some(n) => V::Int(n),
                    None => V::Str(s),
                };
                vec![v]
            }
            Typ::Rational | Typ::SRational => {
                let signed = matches!(kind, Typ::SRational);
                data.as_chunks::<8>()
                    .0
                    .iter()
                    .map(|c| {
                        let (a, b) = (self.uint(&c[..4]), self.uint(&c[4..]));
                        if signed {
                            V::Rat(i128::from(a as u32 as i32), i128::from(b as u32 as i32))
                        } else {
                            V::Rat(i128::from(a), i128::from(b))
                        }
                    })
                    .collect()
            }
            Typ::Basic(size, fmt) => data
                .chunks_exact(unit)
                .map(|c| self.basic(c, size, fmt))
                .collect(),
        };
        let length = tag_length(tag);
        let scalar = length == Some(1)
            || (length.is_none() && values.len() == 1)
            || matches!(kind, Typ::Byte);
        if !scalar {
            return Some(V::Tuple(values));
        }
        if values.len() == 1 || tag != 262 {
            values.into_iter().next()
        } else {
            None
        }
    }

    fn basic(&self, c: &[u8], size: usize, fmt: char) -> V {
        let u = self.uint(c);
        match fmt {
            'H' | 'L' | 'Q' => V::Int(i128::from(u)),
            'b' => V::Int(i128::from(u as u8 as i8)),
            'h' => V::Int(i128::from(u as u16 as i16)),
            'l' => V::Int(i128::from(u as u32 as i32)),
            'f' => V::Float(f64::from(f32::from_bits(u as u32))),
            'd' => V::Float(f64::from_bits(u)),
            _ => V::Int(size as i128),
        }
    }
}

struct Seq {
    items: Vec<V>,
    is_tuple: bool,
}

fn seq_of(v: Option<V>, default: &[i128]) -> R<Seq> {
    match v {
        None => Ok(Seq {
            items: default.iter().map(|&n| V::Int(n)).collect(),
            is_tuple: true,
        }),
        Some(V::Tuple(t)) => Ok(Seq {
            items: t,
            is_tuple: true,
        }),
        Some(V::Bytes(b)) => Ok(Seq {
            items: b.into_iter().map(|x| V::Int(i128::from(x))).collect(),
            is_tuple: false,
        }),
        Some(V::Str(s)) => Ok(Seq {
            items: s.chars().map(|c| V::Str(c.to_string())).collect(),
            is_tuple: false,
        }),
        Some(_) => Err(Fail::Skip),
    }
}

fn v_ord_float(v: &V) -> R<f64> {
    match v {
        V::Rat(_, 0) => Err(Fail::Skip),
        _ => v.float().ok_or(Fail::Skip),
    }
}

/// Python left-to-right `max()` on numeric tag values (order-dependent for NaN; zero-denom rational raises TypeError).
fn py_max(items: &[V]) -> R<V> {
    let mut best = items.first().ok_or(Fail::Skip)?;
    for x in &items[1..] {
        if v_ord_float(x)? > v_ord_float(best)? {
            best = x;
        }
    }
    Ok(best.clone())
}

/// Python left-to-right `min()` on numeric tag values.
fn py_min(items: &[V]) -> R<V> {
    let mut best = items.first().ok_or(Fail::Skip)?;
    for x in &items[1..] {
        if v_ord_float(x)? < v_ord_float(best)? {
            best = x;
        }
    }
    Ok(best.clone())
}

fn v_eq_num(a: &V, b: &V) -> bool {
    match (a, b) {
        (V::Rat(_, 0), _) | (_, V::Rat(_, 0)) => false,
        _ => match (a.float(), b.float()) {
            (Some(x), Some(y)) => x == y,
            _ => false,
        },
    }
}

fn v_sub_int(v: &V, k: i128) -> R<V> {
    match v {
        V::Int(n) => Ok(V::Int(n - k)),
        V::Float(f) => Ok(V::Float(*f - k as f64)),
        V::Rat(a, b) if *b != 0 => Ok(V::Rat(a - k * b, *b)),
        _ => Err(Fail::Skip),
    }
}

/// `tag_v2.get(tag, default)` for tags stored as scalars.
fn scalar(ifd: &Ifd, tag: u16, default: i128) -> V {
    ifd.get(tag).unwrap_or(V::Int(default))
}

fn slice_end<T: Clone>(v: &[T], end: i128) -> Vec<T> {
    let len = v.len() as i128;
    let e = if end < 0 {
        (len + end).max(0)
    } else {
        end.min(len)
    };
    v[..e as usize].to_vec()
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let mut ifh = fp.read(8).to_vec();
    if idx(&ifh, 2)? == 43 {
        ifh.extend_from_slice(fp.read(8));
    }
    let mut ifd = Ifd::new(&ifh)?;
    let first = ifd.next;
    if first == 0 {
        return Err(Fail::Skip);
    }
    if first >= 1 << 63 {
        return Err(Fail::raise("ValueError", "Unable to seek to frame"));
    }
    let offset = usize::try_from(first).unwrap_or(usize::MAX);
    ifd.load(data, offset, None);
    setup(&ifd)
}

fn setup(ifd: &Ifd) -> R<Opened> {
    if ifd.contains(0xBC01) {
        return Err(Fail::raise(
            "OSError",
            "Windows Media Photo files not yet supported",
        ));
    }
    let compression_value = scalar(ifd, 259, 1);
    let compression = COMPRESSION_INFO
        .iter()
        .find(|(k, _)| compression_value.eq_int(i128::from(*k)))
        .map(|(_, n)| *n)
        .ok_or(Fail::Skip)?;
    let planar = scalar(ifd, 284, 1);
    let mut photo = scalar(ifd, 262, 0);
    if compression == "tiff_jpeg" {
        photo = V::Int(6);
    }
    let fill_order = scalar(ifd, 266, 1);

    let (Some(xs), Some(ys)) = (ifd.get(256), ifd.get(257)) else {
        return Err(Fail::Skip);
    };
    let (Some(xsize), Some(ysize)) = (xs.int(), ys.int()) else {
        return Err(Fail::raise("ValueError", "Invalid dimensions"));
    };
    let orientation = ifd.get(274);
    let size = if orientation
        .as_ref()
        .is_some_and(|o| int_eq_any(o, &[5, 6, 7, 8]))
    {
        (ysize, xsize)
    } else {
        (xsize, ysize)
    };

    let mut sample_format = seq_of(ifd.get(339), &[1])?;
    if sample_format.items.len() > 1 {
        let hi = py_max(&sample_format.items)?;
        let lo = py_min(&sample_format.items)?;
        if v_eq_num(&hi, &lo) {
            sample_format = Seq {
                items: vec![sample_format.items[0].clone()],
                is_tuple: true,
            };
        }
    }
    let mut bps = seq_of(ifd.get(258), &[1])?;
    let mut extra = seq_of(ifd.get(338), &[])?;
    let mut samples = ifd.get(277).unwrap_or(V::Int(
        if compression == "tiff_jpeg" && int_eq_any(&photo, &[2, 6]) {
            3
        } else {
            1
        },
    ));
    if planar.eq_int(2) && !extra.items.is_empty() && py_max(&extra.items)?.eq_int(0) {
        let n_extra = extra.items.len() as i128;
        bps.items = slice_end(&bps.items, -n_extra);
        samples = v_sub_int(&samples, n_extra)?;
        extra = Seq {
            items: Vec::new(),
            is_tuple: true,
        };
    }
    let spp_f = v_ord_float(&samples)?;
    let max_samples = OPEN_INFO.iter().map(|r| r.4.len()).max().unwrap_or(0) as f64;
    if spp_f > max_samples {
        return Err(Fail::Skip);
    }
    let actual = bps.items.len() as f64;
    if spp_f < actual {
        let spp_i = samples.int().ok_or(Fail::Skip)?;
        bps.items = slice_end(&bps.items, spp_i);
    } else if spp_f > actual && bps.items.len() == 1 {
        let spp_i = samples.int().ok_or(Fail::Skip)?;
        let one = bps.items[0].clone();
        bps.items = vec![one; usize::try_from(spp_i).unwrap_or(0)];
    }
    if !samples.eq_int(bps.items.len() as i128) {
        return Err(Fail::Skip);
    }

    let to_ints = |vs: &[V]| -> Option<Vec<i128>> {
        vs.iter()
            .map(|v| {
                let f = v.float()?;
                (f.fract() == 0.0 && f.is_finite()).then_some(f as i128)
            })
            .collect()
    };
    let key_ints = (
        to_ints(std::slice::from_ref(&photo)),
        sample_format
            .is_tuple
            .then(|| to_ints(&sample_format.items))
            .flatten(),
        to_ints(std::slice::from_ref(&fill_order)),
        bps.is_tuple.then(|| to_ints(&bps.items)).flatten(),
        extra.is_tuple.then(|| to_ints(&extra.items)).flatten(),
    );
    let lookup = |fo: Option<i128>| -> Option<(&'static str, &'static str)> {
        let (Some(p), Some(sf), Some(_), Some(b), Some(e)) = (
            key_ints.0.as_ref(),
            key_ints.1.as_ref(),
            key_ints.2.as_ref(),
            key_ints.3.as_ref(),
            key_ints.4.as_ref(),
        ) else {
            return None;
        };
        let fo = fo.or_else(|| key_ints.2.as_ref().map(|v| v[0]))?;
        OPEN_INFO
            .iter()
            .find(|r| {
                r.0 == ifd.prefix_is_mm()
                    && i128::from(r.1) == p[0]
                    && r.2.iter().map(|&x| i128::from(x)).eq(sf.iter().copied())
                    && i128::from(r.3) == fo
                    && r.4.iter().map(|&x| i128::from(x)).eq(b.iter().copied())
                    && r.5.iter().map(|&x| i128::from(x)).eq(e.iter().copied())
            })
            .map(|r| (r.6, r.7))
    };
    let (mode, rawmode) = lookup(None).ok_or(Fail::Skip)?;

    let mut dpi = RawDpi::Missing;
    let xres = scalar(ifd, 282, 1);
    let yres = scalar(ifd, 283, 1);
    if xres.truthy() && yres.truthy() {
        let resunit = ifd.get(296);
        match &resunit {
            Some(r) if r.eq_int(2) => dpi = RawDpi::Pair(xres.dpi_value(), yres.dpi_value()),
            Some(r) if r.eq_int(3) => {
                let (Some(x), Some(y)) = (xres.times_2_54(), yres.times_2_54()) else {
                    return Err(Fail::Skip);
                };
                dpi = RawDpi::pair(x, y);
            }
            None => dpi = RawDpi::Pair(xres.dpi_value(), yres.dpi_value()),
            Some(_) => {}
        }
    }

    if compression != "raw" {
        if fill_order.eq_int(2) {
            lookup(Some(1)).ok_or(Fail::Skip)?;
        }
    } else if ifd.contains(273) || ifd.contains(324) {
        let (offsets, w, h);
        if ifd.contains(273) {
            offsets = seq_of(ifd.get(273), &[])?;
            h = ifd.get(278).unwrap_or(V::Int(ysize));
            w = V::Int(xsize);
        } else {
            offsets = seq_of(ifd.get(324), &[])?;
            let (tw, tl) = (ifd.get(322), ifd.get(323));
            let (Some(tw), Some(tl)) = (
                tw.filter(|v| v.int().is_some()),
                tl.filter(|v| v.int().is_some()),
            ) else {
                return Err(Fail::raise("ValueError", "Invalid tile dimensions"));
            };
            h = tl;
            w = tw;
        }
        let w_f = w.float().ok_or(Fail::Skip)?;
        let h_f = h.float().ok_or(Fail::Skip)?;
        if planar.eq_int(2) {
            let (mut x, mut y, mut layer) = (0.0f64, 0.0f64, 0usize);
            let (xf, yf) = (xsize as f64, ysize as f64);
            for _ in 0..offsets.items.len() {
                if layer >= rawmode.chars().count() {
                    return Err(Fail::Skip);
                }
                x += w_f;
                if x >= xf {
                    x = 0.0;
                    y += h_f;
                    if y >= yf {
                        y = 0.0;
                        layer += 1;
                    }
                }
            }
        }
    } else {
        return Err(Fail::Skip);
    }

    if matches!(mode, "P" | "PA") {
        match ifd.get(320) {
            None => return Err(Fail::Skip),
            Some(V::Tuple(t)) if t.iter().any(|v| v.float().is_none()) => return Err(Fail::Skip),
            Some(V::Str(_)) => return Err(Fail::Skip),
            Some(_) => {}
        }
    }
    Ok(Opened::new("TIFF", (size.0, size.1), true, dpi))
}
