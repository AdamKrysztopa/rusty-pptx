use super::util::{PyInt, WS, opened_big, py_float, py_int_or_raise};
use crate::image::fp::{Fail, Fp, R, le32};
use crate::image::{Opened, RawDpi};

const LIMB_BASE: u64 = 1_000_000_000;

/// Exact arbitrary-precision signed integer for Python's `int(float(s))` in `%%BoundingBox:`.
#[derive(Clone, Debug)]
struct BigInt {
    neg: bool,
    limbs: Vec<u32>,
}

impl BigInt {
    fn from_u64(mut v: u64, neg: bool) -> Self {
        let mut limbs = Vec::new();
        while v > 0 {
            limbs.push((v % LIMB_BASE) as u32);
            v /= LIMB_BASE;
        }
        Self {
            neg: neg && !limbs.is_empty(),
            limbs,
        }
    }

    fn from_f64_trunc(f: f64) -> Option<Self> {
        if !f.is_finite() {
            return None;
        }
        let neg = f.is_sign_negative();
        let abs = f.abs();
        if abs < 1.0 {
            return Some(Self {
                neg: false,
                limbs: Vec::new(),
            });
        }
        let bits = abs.to_bits();
        let exp = ((bits >> 52) & 0x7ff) as i32 - 1023;
        let mant = (bits & ((1u64 << 52) - 1)) | (1u64 << 52);
        if exp < 52 {
            return Some(Self::from_u64(mant >> (52 - exp), neg));
        }
        let mut out = Self::from_u64(mant, neg);
        let mut shift = (exp - 52) as u32;
        while shift > 0 {
            let step = shift.min(30);
            let mult = 1u64 << step;
            let mut carry = 0u64;
            for limb in &mut out.limbs {
                let prod = u64::from(*limb) * mult + carry;
                *limb = (prod % LIMB_BASE) as u32;
                carry = prod / LIMB_BASE;
            }
            while carry > 0 {
                out.limbs.push((carry % LIMB_BASE) as u32);
                carry /= LIMB_BASE;
            }
            shift -= step;
        }
        Some(out)
    }

    fn cmp_mag(a: &[u32], b: &[u32]) -> std::cmp::Ordering {
        a.len()
            .cmp(&b.len())
            .then_with(|| a.iter().rev().cmp(b.iter().rev()))
    }

    fn add_mag(a: &[u32], b: &[u32]) -> Vec<u32> {
        let len = a.len().max(b.len());
        let mut out = Vec::with_capacity(len + 1);
        let mut carry = 0u64;
        for i in 0..len {
            let sum =
                u64::from(*a.get(i).unwrap_or(&0)) + u64::from(*b.get(i).unwrap_or(&0)) + carry;
            out.push((sum % LIMB_BASE) as u32);
            carry = sum / LIMB_BASE;
        }
        if carry > 0 {
            out.push(carry as u32);
        }
        out
    }

    fn sub_mag(a: &[u32], b: &[u32]) -> Vec<u32> {
        let mut out = Vec::with_capacity(a.len());
        let mut borrow = 0i64;
        for (i, &limb) in a.iter().enumerate() {
            let mut diff = i64::from(limb) - i64::from(*b.get(i).unwrap_or(&0)) - borrow;
            if diff < 0 {
                diff += LIMB_BASE as i64;
                borrow = 1;
            } else {
                borrow = 0;
            }
            out.push(diff as u32);
        }
        while out.last() == Some(&0) {
            out.pop();
        }
        out
    }

    fn sub(&self, rhs: &Self) -> Self {
        let rhs_neg = !rhs.neg && !rhs.limbs.is_empty();
        if self.neg == rhs_neg {
            let limbs = Self::add_mag(&self.limbs, &rhs.limbs);
            Self {
                neg: self.neg && !limbs.is_empty(),
                limbs,
            }
        } else {
            match Self::cmp_mag(&self.limbs, &rhs.limbs) {
                std::cmp::Ordering::Equal => Self {
                    neg: false,
                    limbs: Vec::new(),
                },
                std::cmp::Ordering::Greater => Self {
                    neg: self.neg,
                    limbs: Self::sub_mag(&self.limbs, &rhs.limbs),
                },
                std::cmp::Ordering::Less => Self {
                    neg: rhs_neg,
                    limbs: Self::sub_mag(&rhs.limbs, &self.limbs),
                },
            }
        }
    }

    fn to_py_int(&self) -> PyInt {
        if self.limbs.is_empty() {
            return PyInt::Small(0);
        }
        use std::fmt::Write;
        let mut digits = String::with_capacity(self.limbs.len() * 9);
        let mut iter = self.limbs.iter().rev();
        if let Some(&first) = iter.next() {
            let _ = write!(digits, "{first}");
        }
        for &limb in iter {
            let _ = write!(digits, "{limb:09}");
        }
        let parsed = if self.neg {
            format!("-{digits}").parse::<i128>()
        } else {
            digits.parse::<i128>()
        };
        match parsed {
            Ok(v) => PyInt::Small(v),
            Err(_) => PyInt::Huge {
                neg: self.neg,
                digits,
            },
        }
    }
}

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"%!PS") || le32(prefix, 0).is_ok_and(|v| v == 0xC6D3_D0C5)
}

fn py_space(c: char) -> bool {
    matches!(c, ' ' | '\t'..='\r' | '\x1c'..='\x1f' | '\u{85}' | '\u{a0}')
}

fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

#[derive(Default)]
struct Info {
    ps_adobe: bool,
    bounding_box: bool,
}

impl Info {
    fn check_required(&self) -> R<()> {
        if self.ps_adobe && self.bounding_box {
            Ok(())
        } else {
            Err(Fail::Skip)
        }
    }
}

struct Parser {
    info: Info,
    bounding_box: Option<Vec<BigInt>>,
    reading_trailer_comments: bool,
    trailer_reached: bool,
}

impl Parser {
    /// `read_comment`: `^%%([^:]*):[ \t]*(.*)[ \t]*$`.
    fn read_comment(&mut self, s: &str) -> bool {
        let Some(rest) = s.strip_prefix("%%") else {
            return false;
        };
        let Some((k, v)) = rest.split_once(':') else {
            return false;
        };
        let v = v.trim_start_matches([' ', '\t']);
        if k == "PS-Adobe" {
            self.info.ps_adobe = true;
        }
        if k == "BoundingBox" {
            self.info.bounding_box = true;
            if v == "(atend)" {
                self.reading_trailer_comments = true;
            } else if self.bounding_box.as_ref().is_none_or(Vec::is_empty)
                || (self.trailer_reached && self.reading_trailer_comments)
            {
                let parsed: Option<Vec<BigInt>> = v
                    .split(|c: char| py_space(c))
                    .filter(|t| !t.is_empty())
                    .map(|t| py_float(t.as_bytes()).and_then(BigInt::from_f64_trunc))
                    .collect();
                if let Some(p) = parsed {
                    self.bounding_box = Some(p);
                }
            }
        }
        true
    }
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let s = fp.read(4);
    let offset;
    if s == b"%!PS" {
        offset = 0;
    } else if le32(s, 0)? == 0xC6D3_D0C5 {
        let s = fp.read(8);
        offset = usize::try_from(le32(s, 0)?).unwrap_or(usize::MAX);
        le32(s, 4)?;
    } else {
        return Err(Fail::Skip);
    }
    fp.seek(offset);
    let mut p = Parser {
        info: Info::default(),
        bounding_box: None,
        reading_trailer_comments: false,
        trailer_reached: false,
    };
    let mut imagedata_size: Option<(PyInt, PyInt)> = None;
    let mut buf = [0u8; 255];
    let mut n = 0usize;
    let mut header_comments = true;
    loop {
        let byte = fp.read(1);
        if byte.is_empty() {
            if n == 0 {
                if header_comments {
                    p.info.check_required()?;
                }
                break;
            }
        } else if byte[0] == b'\r' || byte[0] == b'\n' {
            if n == 0 {
                continue;
            }
        } else {
            if n >= 255 {
                if buf[0] == b'%' {
                    return Err(Fail::Skip);
                }
                if header_comments {
                    p.info.check_required()?;
                    header_comments = false;
                }
                n = 0;
            }
            buf[n] = byte[0];
            n += 1;
            continue;
        }
        let latin: String = buf[..n].iter().map(|&b| b as char).collect();
        if header_comments {
            if buf[0] != b'%' || &buf[..13] == b"%%EndComments" {
                p.info.check_required()?;
                header_comments = false;
                continue;
            }
            if !p.read_comment(&latin) {
                let mut chars = latin.chars();
                chars.next();
                let second = chars.next();
                let k: String = chars.collect();
                if second.is_some_and(|c| c == '%' || c == '!' || is_word(c)) && !k.contains(':') {
                    let (_, rest) =
                        latin.split_at(latin.char_indices().nth(2).map_or(latin.len(), |(i, _)| i));
                    if rest.starts_with("PS-Adobe") {
                        p.info.ps_adobe = true;
                    } else if rest == "BoundingBox" {
                        p.info.bounding_box = true;
                    }
                } else if !latin.starts_with('%') {
                    return Err(Fail::raise("OSError", "bad EPS header"));
                }
            }
        } else if &buf[..11] == b"%ImageData:" {
            if imagedata_size.is_some() {
                n = 0;
                continue;
            }
            let mut values = buf
                .get(11..n)
                .unwrap_or(&[])
                .split(|b| WS.contains(b))
                .filter(|t| !t.is_empty());
            let mut ints: [PyInt; 4] = [
                PyInt::Small(0),
                PyInt::Small(0),
                PyInt::Small(0),
                PyInt::Small(0),
            ];
            for (i, slot) in ints.iter_mut().enumerate() {
                let Some(v) = values.next() else {
                    return Err(Fail::raise(
                        "ValueError",
                        format!("not enough values to unpack (expected 4, got {i})"),
                    ));
                };
                *slot = py_int_or_raise(v)?;
            }
            let [columns, rows, bit_depth, mode_id] = ints;
            if bit_depth == PyInt::Small(1) {
            } else if bit_depth == PyInt::Small(8) {
                if !matches!(mode_id, PyInt::Small(1..=4)) {
                    return Err(Fail::Skip);
                }
            } else {
                break;
            }
            imagedata_size = Some((columns, rows));
        } else if &buf[..5] == b"%%EOF" {
            break;
        } else if p.trailer_reached && p.reading_trailer_comments {
            p.read_comment(&latin);
        } else if &buf[..9] == b"%%Trailer" {
            p.trailer_reached = true;
        } else if &buf[..14] == b"%%BeginBinary:" {
            let count = py_int_or_raise(buf.get(14..n).unwrap_or(&[]))?;
            let count = count.saturating();
            if count < 0 {
                return Err(Fail::raise(
                    "ValueError",
                    "BeginBinary bytecount cannot be negative",
                ));
            }
            fp.seek_cur(count);
        }
        n = 0;
    }
    let bbox = p.bounding_box.filter(|b| !b.is_empty());
    let Some(bbox) = bbox else {
        return Err(Fail::raise("OSError", "cannot determine EPS bounding box"));
    };
    let (w, h) = match imagedata_size {
        Some(s) => s,
        None => {
            if bbox.len() < 4 {
                return Err(Fail::Skip);
            }
            (
                bbox[2].sub(&bbox[0]).to_py_int(),
                bbox[3].sub(&bbox[1]).to_py_int(),
            )
        }
    };
    opened_big("EPS", &w, &h, RawDpi::Missing)
}
