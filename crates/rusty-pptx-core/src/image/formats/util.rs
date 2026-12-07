//! Python semantics shared by the format ports: `int()`, `float()`, `repr()`.

use crate::image::fp::{Fail, R};
use crate::image::{Opened, RawDpi};

pub(crate) const WS: &[u8] = b" \t\n\x0b\x0c\r";

pub(crate) fn opened(format: &'static str, size: (i128, i128), dpi: RawDpi) -> R<Opened> {
    Ok(Opened::new(format, size, true, dpi))
}

/// A Python `int` parsed from text; values beyond `i128` keep their decimal digits.
#[derive(Clone, Debug, PartialEq)]
pub(crate) enum PyInt {
    Small(i128),
    Huge { neg: bool, digits: String },
}

impl PyInt {
    pub(crate) fn saturating(&self) -> i128 {
        match self {
            PyInt::Small(v) => *v,
            PyInt::Huge { neg: true, .. } => i128::MIN,
            PyInt::Huge { neg: false, .. } => i128::MAX,
        }
    }

    pub(crate) fn digits(&self) -> String {
        match self {
            PyInt::Small(v) => v.unsigned_abs().to_string(),
            PyInt::Huge { digits, .. } => digits.clone(),
        }
    }

    pub(crate) fn is_huge(&self) -> bool {
        matches!(self, PyInt::Huge { neg: false, .. })
    }
}

/// `int(text)` or, failing that, `float(text)`.
#[derive(Clone, Debug, PartialEq)]
pub(crate) enum Number {
    Int(PyInt),
    Float(f64),
}

impl Number {
    fn as_f64(&self) -> f64 {
        match self {
            Number::Int(v) => v.saturating() as f64,
            Number::Float(v) => *v,
        }
    }

    /// `min(sizes) <= 0` as Python answers it: a NaN is replaced by nothing, and replaces
    /// nothing.
    pub(crate) fn smallest_at_most_zero(sizes: &[Number]) -> bool {
        let mut sides = sizes.iter().map(Number::as_f64);
        let first = sides.next().unwrap_or(0.0);
        sides.fold(first, |least, side| if side < least { side } else { least }) <= 0.0
    }

    /// The reported side; an integer past `i64` never gets past the pixel limit.
    pub(crate) fn px(&self) -> crate::image::Px {
        match self {
            Number::Int(v) => {
                crate::image::Px::Int(i64::try_from(v.saturating()).unwrap_or(i64::MAX))
            }
            Number::Float(v) => crate::image::Px::Float(*v),
        }
    }
}

impl From<crate::image::Px> for Number {
    fn from(px: crate::image::Px) -> Self {
        match px {
            crate::image::Px::Int(v) => Number::Int(PyInt::Small(v.into())),
            crate::image::Px::Float(v) => Number::Float(v),
        }
    }
}

pub(crate) enum IntError {
    Invalid,
    /// CPython refuses to parse more than 4300 decimal digits.
    TooManyDigits(usize),
}

/// Python `int(bytes)`.
pub(crate) fn py_int_checked(s: &[u8]) -> Result<PyInt, IntError> {
    let t = std::str::from_utf8(s)
        .map_err(|_| IntError::Invalid)?
        .trim_matches(|c: char| c.is_ascii_whitespace() || c == '\x0b');
    let (neg, digits) = match t.as_bytes().first().ok_or(IntError::Invalid)? {
        b'-' => (true, &t[1..]),
        b'+' => (false, &t[1..]),
        _ => (false, t),
    };
    if digits.is_empty()
        || digits.starts_with('_')
        || digits.ends_with('_')
        || digits.contains("__")
        || !digits.bytes().all(|b| b.is_ascii_digit() || b == b'_')
    {
        return Err(IntError::Invalid);
    }
    let clean = digits.replace('_', "");
    if clean.len() > 4300 {
        return Err(IntError::TooManyDigits(clean.len()));
    }
    Ok(match clean.parse::<i128>() {
        Ok(v) => PyInt::Small(if neg { -v } else { v }),
        Err(_) => PyInt::Huge {
            neg,
            digits: clean.trim_start_matches('0').to_owned(),
        },
    })
}

pub(crate) fn py_int(s: &[u8]) -> Option<PyInt> {
    py_int_checked(s).ok()
}

/// Python `int(bytes, 16)`, validating arbitrary-length hex digits and keeping the low 24 bits.
pub(crate) fn py_int_hex(s: &[u8]) -> Option<i128> {
    let t = std::str::from_utf8(s)
        .ok()?
        .trim_matches(|c: char| c.is_ascii_whitespace() || c == '\x0b');
    let (neg, rest) = match t.as_bytes().first()? {
        b'-' => (true, &t[1..]),
        b'+' => (false, &t[1..]),
        _ => (false, t),
    };
    let (rest, has_prefix) = match rest.strip_prefix("0x").or_else(|| rest.strip_prefix("0X")) {
        Some(r) => (r, true),
        None => (rest, false),
    };
    let rest = if has_prefix {
        rest.strip_prefix('_').unwrap_or(rest)
    } else {
        rest
    };
    if rest.is_empty()
        || rest.starts_with('_')
        || rest.ends_with('_')
        || rest.contains("__")
        || !rest.bytes().all(|b| b.is_ascii_hexdigit() || b == b'_')
    {
        return None;
    }
    let mut low = 0u32;
    for b in rest.bytes() {
        let digit = match b {
            b'0'..=b'9' => u32::from(b - b'0'),
            b'a'..=b'f' => u32::from(b - b'a' + 10),
            b'A'..=b'F' => u32::from(b - b'A' + 10),
            b'_' => continue,
            _ => return None,
        };
        low = ((low << 4) | digit) & 0x00FF_FFFF;
    }
    let v = i128::from(low);
    Some(if neg { -v } else { v })
}

/// Python `float(text)`.
pub(crate) fn py_float(s: &[u8]) -> Option<f64> {
    let t = std::str::from_utf8(s)
        .ok()?
        .trim_matches(|c: char| c.is_ascii_whitespace() || c == '\x0b');
    let b = t.as_bytes();
    let bad_underscore = t.starts_with('_')
        || t.ends_with('_')
        || b.windows(2).any(|w| {
            (w[0] == b'_' && !w[1].is_ascii_digit()) || (w[1] == b'_' && !w[0].is_ascii_digit())
        });
    if bad_underscore {
        return None;
    }
    t.replace('_', "").parse::<f64>().ok()
}

/// Python `repr(bytes)`.
pub(crate) fn bytes_repr(b: &[u8]) -> String {
    let quote = if b.contains(&b'\'') && !b.contains(&b'"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from("b");
    out.push(quote);
    for &c in b {
        match c {
            b'\\' => out.push_str("\\\\"),
            b'\t' => out.push_str("\\t"),
            b'\n' => out.push_str("\\n"),
            b'\r' => out.push_str("\\r"),
            c if c == quote as u8 => {
                out.push('\\');
                out.push(c as char);
            }
            0x20..=0x7e => out.push(c as char),
            c => out.push_str(&format!("\\x{c:02x}")),
        }
    }
    out.push(quote);
    out
}

/// Python `repr(str)` for the ASCII subset the header parsers produce.
pub(crate) fn str_repr(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            ' '..='~' => out.push(c),
            c if (c as u32) < 0x100 && !c.is_control() && c as u32 >= 0xa1 => out.push(c),
            c => out.push_str(&format!("\\x{:02x}", c as u32)),
        }
    }
    out.push(quote);
    out
}

pub(crate) fn value_error_int(token: &[u8]) -> Fail {
    Fail::raise(
        "ValueError",
        format!(
            "invalid literal for int() with base 10: {}",
            bytes_repr(token)
        ),
    )
}

fn digit_limit_error(n: usize) -> Fail {
    Fail::raise(
        "ValueError",
        format!(
            "Exceeds the limit (4300 digits) for integer string conversion: value has {n} digits; use sys.set_int_max_str_digits() to increase the limit"
        ),
    )
}

pub(crate) fn py_int_or_raise(token: &[u8]) -> R<PyInt> {
    py_int_checked(token).map_err(|e| match e {
        IntError::Invalid => value_error_int(token),
        IntError::TooManyDigits(n) => digit_limit_error(n),
    })
}

/// An `Opened` whose dimensions are Python ints, possibly beyond `i128`.
pub(crate) fn opened_big(format: &'static str, w: &PyInt, h: &PyInt, dpi: RawDpi) -> R<Opened> {
    let huge = (w.is_huge() || h.is_huge()).then(|| (w.digits(), h.digits()));
    Ok(Opened::new(format, (w.saturating(), h.saturating()), true, dpi).with_huge(huge))
}
