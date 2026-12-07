//! Python file-object and `struct` semantics that Pillow's plugins rely on.

use crate::image::formats::util::Number;

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum Fail {
    /// SyntaxError, IndexError, TypeError, KeyError, EOFError or struct.error: Pillow tries the next plugin.
    Skip,
    /// Any other exception propagates out of `Image.open`.
    Raise { exc: &'static str, msg: String },
}

impl Fail {
    pub(crate) fn raise(exc: &'static str, msg: impl Into<String>) -> Self {
        Fail::Raise {
            exc,
            msg: msg.into(),
        }
    }
}

pub(crate) type R<T> = Result<T, Fail>;

pub(crate) const SAFEBLOCK: usize = 1024 * 1024;

pub(crate) struct Fp<'a> {
    pub data: &'a [u8],
    pub pos: usize,
}

impl<'a> Fp<'a> {
    pub(crate) fn new(data: &'a [u8]) -> Self {
        Fp { data, pos: 0 }
    }

    pub(crate) fn read(&mut self, n: usize) -> &'a [u8] {
        let start = self.pos.min(self.data.len());
        let end = start.saturating_add(n).min(self.data.len());
        self.pos = self
            .pos
            .saturating_add(n.min(self.data.len().saturating_sub(self.pos)));
        &self.data[start..end]
    }

    pub(crate) fn tell(&self) -> usize {
        self.pos
    }

    pub(crate) fn seek(&mut self, pos: usize) {
        self.pos = pos;
    }

    /// `fp.seek(n, SEEK_CUR)`; a negative result clamps to the start.
    pub(crate) fn seek_cur(&mut self, n: i128) {
        let p = (self.pos as i128).saturating_add(n).max(0);
        self.pos = usize::try_from(p).unwrap_or(usize::MAX);
    }

    /// `fp.readline(limit)`: up to and including the next newline.
    pub(crate) fn readline(&mut self, limit: Option<usize>) -> &'a [u8] {
        let start = self.pos.min(self.data.len());
        let mut end = self.data.len();
        if let Some(l) = limit {
            end = end.min(start.saturating_add(l));
        }
        let mut stop = end;
        if let Some(i) = self.data[start..end].iter().position(|&b| b == b'\n') {
            stop = start + i + 1;
        }
        self.pos = stop.max(self.pos);
        &self.data[start..stop]
    }

    /// `ImageFile._safe_read`: a short read raises OSError.
    pub(crate) fn safe_read(&mut self, n: i128) -> R<&'a [u8]> {
        if n <= 0 {
            return Ok(&[]);
        }
        let n = usize::try_from(n).unwrap_or(usize::MAX);
        let got = self.read(n);
        if got.len() < n {
            return Err(Fail::raise("OSError", "Truncated File Read"));
        }
        Ok(got)
    }
}

pub(crate) fn idx(s: &[u8], i: usize) -> R<u8> {
    s.get(i).copied().ok_or(Fail::Skip)
}

fn field<const N: usize>(s: &[u8], off: usize) -> R<[u8; N]> {
    s.get(off..off + N)
        .and_then(|b| b.try_into().ok())
        .ok_or(Fail::Skip)
}

pub(crate) fn be16(s: &[u8], off: usize) -> R<u16> {
    field::<2>(s, off).map(u16::from_be_bytes)
}
pub(crate) fn le16(s: &[u8], off: usize) -> R<u16> {
    field::<2>(s, off).map(u16::from_le_bytes)
}
pub(crate) fn be32(s: &[u8], off: usize) -> R<u32> {
    field::<4>(s, off).map(u32::from_be_bytes)
}
pub(crate) fn le32(s: &[u8], off: usize) -> R<u32> {
    field::<4>(s, off).map(u32::from_le_bytes)
}
pub(crate) fn sle16(s: &[u8], off: usize) -> R<i16> {
    field::<2>(s, off).map(i16::from_le_bytes)
}
pub(crate) fn sle32(s: &[u8], off: usize) -> R<i32> {
    field::<4>(s, off).map(i32::from_le_bytes)
}

pub(crate) const MAX_IMAGE_PIXELS: i128 = 1024 * 1024 * 1024 / 4 / 3;

/// Decimal product of two non-negative integers given as digit strings.
pub(crate) fn mul_decimal(a: &str, b: &str) -> String {
    let (a, b): (Vec<u32>, Vec<u32>) = (
        a.bytes().rev().map(|c| u32::from(c - b'0')).collect(),
        b.bytes().rev().map(|c| u32::from(c - b'0')).collect(),
    );
    let mut out = vec![0u32; a.len() + b.len() + 1];
    for (i, x) in a.iter().enumerate() {
        let mut carry = 0;
        for (j, y) in b.iter().enumerate() {
            let cur = out[i + j] + x * y + carry;
            out[i + j] = cur % 10;
            carry = cur / 10;
        }
        let mut k = i + b.len();
        while carry > 0 {
            let cur = out[k] + carry;
            out[k] = cur % 10;
            carry = cur / 10;
            k += 1;
        }
    }
    while out.len() > 1 && out.last() == Some(&0) {
        out.pop();
    }
    out.iter()
        .rev()
        .map(|d| char::from(b'0' + *d as u8))
        .collect()
}

fn bomb_error(pixels: &str) -> Fail {
    if pixels.len() > 4300 {
        return Fail::raise(
            "ValueError",
            "Exceeds the limit (4300 digits) for integer string conversion; use sys.set_int_max_str_digits() to increase the limit",
        );
    }
    Fail::raise(
        "DecompressionBombError",
        format!(
            "Image size ({pixels} pixels) exceeds limit of {} pixels, could be decompression bomb DOS attack.",
            2 * MAX_IMAGE_PIXELS
        ),
    )
}

/// `max(1, width) * max(1, height)`: an `int`, or a `float` when a float side is above one.
pub(crate) enum Pixels {
    Int(String),
    Float(f64),
}

impl Pixels {
    pub(crate) fn text(&self) -> String {
        match self {
            Pixels::Int(digits) => digits.clone(),
            Pixels::Float(v) => crate::py::py_float_str(*v),
        }
    }

    fn above(&self, limit: i128) -> bool {
        match self {
            Pixels::Int(digits) => digits.parse::<i128>().map_or(true, |v| v > limit),
            Pixels::Float(v) => *v > limit as f64,
        }
    }
}

pub(crate) fn pixels(width: &Number, height: &Number) -> R<Pixels> {
    let side = |n: &Number| match n {
        Number::Float(v) if *v > 1.0 => Pixels::Float(*v),
        Number::Int(v) if v.saturating() > 1 => Pixels::Int(v.digits()),
        _ => Pixels::Int("1".to_owned()),
    };
    let float = |digits: &str| match digits.parse::<f64>() {
        Ok(v) if v.is_finite() => Ok(v),
        _ => Err(Fail::raise(
            "OverflowError",
            "int too large to convert to float",
        )),
    };
    Ok(match (side(width), side(height)) {
        (Pixels::Int(w), Pixels::Int(h)) => Pixels::Int(mul_decimal(&w, &h)),
        (Pixels::Float(w), Pixels::Float(h)) => Pixels::Float(w * h),
        (Pixels::Float(w), Pixels::Int(h)) => Pixels::Float(w * float(&h)?),
        (Pixels::Int(w), Pixels::Float(h)) => Pixels::Float(float(&w)? * h),
    })
}

/// [`bomb_check`] for an IM size that holds a float.
pub(crate) fn bomb_check_numbers(width: &Number, height: &Number) -> R<bool> {
    let pixels = pixels(width, height)?;
    if pixels.above(2 * MAX_IMAGE_PIXELS) {
        return Err(bomb_error(&pixels.text()));
    }
    Ok(pixels.above(MAX_IMAGE_PIXELS))
}

/// `Image._decompression_bomb_check`; returns whether the warning would fire.
/// `digits` carries dimensions that do not fit `i128`; the product then always exceeds the limit.
pub(crate) fn bomb_check(
    size: (i128, i128),
    digits: Option<&(String, String)>,
    error_only: bool,
) -> R<bool> {
    if let Some((w, h)) = digits {
        let pick = |d: &str, v: i128| if v < 1 { "1".to_owned() } else { d.to_owned() };
        return Err(bomb_error(&mul_decimal(&pick(w, size.0), &pick(h, size.1))));
    }
    let (w, h) = (size.0.max(1), size.1.max(1));
    let Some(pixels) = w.checked_mul(h) else {
        return Err(bomb_error(&mul_decimal(&w.to_string(), &h.to_string())));
    };
    if pixels > 2 * MAX_IMAGE_PIXELS {
        return Err(bomb_error(&pixels.to_string()));
    }
    Ok(!error_only && pixels > MAX_IMAGE_PIXELS)
}
