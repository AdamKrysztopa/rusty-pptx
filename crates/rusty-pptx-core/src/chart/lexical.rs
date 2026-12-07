//! The text of a number as the chart XML stores it (`c:v`, `c:ptCount/@val`), kept as text
//! until a caller asks for the number, so `int(text)` and `float(text)` fail where Python's do,
//! with Python's messages, and the common case is read without a conversion call.

use crate::error::{Error, Result};
use crate::py::{PyInt, float_error, int_error, parse_float, parse_int, python_minor};

/// CPython 3.10 changed "a number" to "a real number" in the conversion errors of int() and float().
fn real_number_prefix() -> &'static str {
    if python_minor() >= 10 { "real " } else { "" }
}

/// Which conversion upstream applies to the text.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NumKind {
    Int,
    Float,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Num {
    Int(PyInt),
    Float(f64),
}

/// `text` is `None` for an element with no text (`<c:v/>`), as lxml's `.text` is.
#[derive(Clone, Debug, PartialEq)]
pub struct Lexical {
    pub text: Option<String>,
    pub kind: NumKind,
}

/// Longest literal read without the full Python conversion.
const PLAIN_MAX: usize = 32;

impl Lexical {
    pub fn new(text: Option<&str>, kind: NumKind) -> Lexical {
        Lexical {
            text: text.map(str::to_owned),
            kind,
        }
    }

    /// The number when the text is a plain ASCII literal `[+-]?digits[.digits][(e|E)[+-]?digits]`
    /// of at most 32 bytes whose value is finite (an int kind: no point or exponent, within
    /// `i64`); `None` for everything else, which `to_num` decides, as Python would.
    pub fn plain(&self) -> Option<Num> {
        let t = self.text.as_deref()?;
        if t.len() > PLAIN_MAX {
            return None;
        }
        let b = t.as_bytes();
        let digits = |mut i: usize| {
            let start = i;
            while i < b.len() && b[i].is_ascii_digit() {
                i += 1;
            }
            (i, i - start)
        };
        let mut i = usize::from(matches!(b.first(), Some(b'+' | b'-')));
        let (j, n) = digits(i);
        if n == 0 {
            return None;
        }
        i = j;
        let mut integral = true;
        if b.get(i) == Some(&b'.') {
            let (j, n) = digits(i + 1);
            if n == 0 {
                return None;
            }
            i = j;
            integral = false;
        }
        if matches!(b.get(i), Some(b'e' | b'E')) {
            let k = i + 1 + usize::from(matches!(b.get(i + 1), Some(b'+' | b'-')));
            let (j, n) = digits(k);
            if n == 0 {
                return None;
            }
            i = j;
            integral = false;
        }
        if i != b.len() {
            return None;
        }
        match self.kind {
            NumKind::Int if integral => t
                .parse::<i64>()
                .ok()
                .map(|v| Num::Int(PyInt::Small(v.into()))),
            NumKind::Int => None,
            NumKind::Float => t
                .parse::<f64>()
                .ok()
                .filter(|v| v.is_finite())
                .map(Num::Float),
        }
    }

    /// `int(text)` or `float(text)`, failing with Python's exception and message.
    pub fn to_num(&self) -> Result<Num> {
        match (self.text.as_deref(), self.kind) {
            (None, NumKind::Float) => Err(Error::Type(format!(
                "float() argument must be a string or a {}number, not 'NoneType'",
                real_number_prefix()
            ))),
            (None, NumKind::Int) => Err(Error::Type(format!(
                "int() argument must be a string, a bytes-like object or a {}number, not 'NoneType'",
                real_number_prefix()
            ))),
            (Some(t), NumKind::Int) => parse_int(t)
                .map(Num::Int)
                .ok_or_else(|| Error::Value(int_error(t))),
            (Some(t), NumKind::Float) => parse_float(t)
                .map(Num::Float)
                .ok_or_else(|| Error::Value(float_error(t))),
        }
    }
}

#[cfg(test)]
mod tests;
