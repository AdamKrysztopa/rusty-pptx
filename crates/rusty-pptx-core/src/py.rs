//! Python's value formatting and parsing where upstream messages and XML text depend on it.

pub fn decimal_value(c: char) -> Option<u32> {
    decimal_value_for_minor(c, python_minor())
}

pub fn decimal_value_for_minor(c: char, minor: u8) -> Option<u32> {
    let zeros = crate::py_printable::decimal_zeros_for_minor(minor);
    let c = c as u32;
    let i = zeros.partition_point(|&z| z <= c);
    let z = *zeros.get(i.checked_sub(1)?)?;
    (c - z < 10).then_some(c - z)
}

/// `str.isdigit()` for one character.
pub fn isdigit(c: char) -> bool {
    isdigit_for_minor(c, python_minor())
}

pub fn isdigit_for_minor(c: char, minor: u8) -> bool {
    let code = c as u32;
    decimal_value_for_minor(c, minor).is_some()
        || crate::py_printable::non_decimal_digits_for_minor(minor)
            .iter()
            .any(|&(lo, hi)| (lo..=hi).contains(&code))
}

fn in_ranges(code: u32, ranges: &[(u32, u32)]) -> bool {
    ranges
        .binary_search_by(|&(lo, hi)| {
            if hi < code {
                std::cmp::Ordering::Less
            } else if lo > code {
                std::cmp::Ordering::Greater
            } else {
                std::cmp::Ordering::Equal
            }
        })
        .is_ok()
}

/// `str.isalpha()` for one character, matching the running CPython minor's Unicode database.
pub fn isalpha(c: char) -> bool {
    in_ranges(
        c as u32,
        crate::py_printable::alpha_for_minor(python_minor()),
    )
}

/// `str.isalnum()` for one character, matching the running CPython minor's Unicode database.
pub fn isalnum(c: char) -> bool {
    let minor = python_minor();
    let code = c as u32;
    in_ranges(code, crate::py_printable::alpha_for_minor(minor))
        || in_ranges(code, crate::py_printable::numeric_for_minor(minor))
}

/// `str.isspace()`.
pub fn isspace(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Whitespace stripped by Python's `int()` and `float()`: ASCII ` \t\n\v\f\r` plus non-ASCII
/// Unicode whitespace (excludes U+001C..=U+001F).
pub fn is_num_space(c: char) -> bool {
    matches!(c, ' ' | '\t'..='\r') || (!c.is_ascii() && isspace(c))
}

static PYTHON_MINOR: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(13);

/// The CPython minor version whose Unicode database `repr_str` follows; the binding sets it
/// from `sys.version_info` when the extension loads.
pub fn set_python_minor(minor: u8) {
    PYTHON_MINOR.store(minor, std::sync::atomic::Ordering::Relaxed);
}

/// The CPython minor version the binding found when the extension loaded.
pub fn python_minor() -> u8 {
    PYTHON_MINOR.load(std::sync::atomic::Ordering::Relaxed)
}

fn printable(c: char) -> bool {
    let c = c as u32;
    if c < 0x7f {
        return c >= 0x20;
    }
    crate::py_printable::for_minor(PYTHON_MINOR.load(std::sync::atomic::Ordering::Relaxed))
        .binary_search_by(|&(lo, hi)| {
            if hi < c {
                std::cmp::Ordering::Less
            } else if lo > c {
                std::cmp::Ordering::Greater
            } else {
                std::cmp::Ordering::Equal
            }
        })
        .is_err()
}

/// `repr(str)`.
pub fn repr_str(s: &str) -> String {
    let q = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(q);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            c if c == q => {
                out.push('\\');
                out.push(c);
            }
            c if printable(c) => out.push(c),
            c if (c as u32) < 0x100 => out.push_str(&format!("\\x{:02x}", c as u32)),
            c if (c as u32) < 0x10000 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push_str(&format!("\\U{:08x}", c as u32)),
        }
    }
    out.push(q);
    out
}

/// Digits of `int(s)` / `float(s)` after Python's underscore rule, mapped to ASCII.
fn ascii_digits(body: &str) -> Option<String> {
    let mut out = String::new();
    let mut prev_digit = false;
    let chars: Vec<char> = body.chars().collect();
    for (i, &c) in chars.iter().enumerate() {
        if c == '_' {
            let next_digit = chars
                .get(i + 1)
                .is_some_and(|&n| decimal_value(n).is_some());
            if !prev_digit || !next_digit {
                return None;
            }
            prev_digit = false;
            continue;
        }
        match decimal_value(c) {
            Some(d) => {
                out.push(char::from(b'0' + d as u8));
                prev_digit = true;
            }
            None => {
                out.push(c);
                prev_digit = false;
            }
        }
    }
    Some(out)
}

thread_local! {
    static INT_DIGIT_LIMIT: std::cell::Cell<usize> = const { std::cell::Cell::new(4300) };
}

/// The interpreter's `sys.get_int_max_str_digits()` as `int(str)` applies it (0 for no limit),
/// for the conversions this thread runs next: the binding sets it once it holds the package
/// lock, so no other thread's reading of the limit can reach them.
pub fn set_int_digit_limit(limit: usize) {
    INT_DIGIT_LIMIT.with(|l| l.set(limit));
}

pub(crate) fn int_digit_limit() -> usize {
    INT_DIGIT_LIMIT.with(std::cell::Cell::get)
}

/// The sign and the ASCII digits of `int(s)` when `s` is an integer literal, leading zeros kept.
fn int_literal(s: &str) -> Option<(bool, String)> {
    let t = s.trim_matches(is_num_space);
    let (neg, body) = match t.chars().next() {
        Some('-') => (true, &t[1..]),
        Some('+') => (false, &t[1..]),
        _ => (false, t),
    };
    if body.is_empty() {
        return None;
    }
    let digits = ascii_digits(body)?;
    digits
        .bytes()
        .all(|b| b.is_ascii_digit())
        .then_some((neg, digits))
}

/// `int(s)` for a str; `None` is Python's `ValueError`.
pub fn parse_int(s: &str) -> Option<PyInt> {
    let (neg, digits) = int_literal(s)?;
    let limit = int_digit_limit();
    if limit > 0 && digits.len() > limit {
        return None;
    }
    Some(PyInt::from_decimal(neg, &digits))
}

fn cmp_digits(a: &str, b: &str) -> std::cmp::Ordering {
    a.len().cmp(&b.len()).then_with(|| a.cmp(b))
}

fn add_digits(a: &str, b: &str) -> String {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    let mut out = Vec::with_capacity(a.len().max(b.len()) + 1);
    let mut carry = 0u8;
    for i in 0..a.len().max(b.len()) {
        let x = a.len().checked_sub(i + 1).map_or(0, |j| a[j] - b'0');
        let y = b.len().checked_sub(i + 1).map_or(0, |j| b[j] - b'0');
        let s = x + y + carry;
        out.push(b'0' + s % 10);
        carry = s / 10;
    }
    if carry > 0 {
        out.push(b'0' + carry);
    }
    out.reverse();
    String::from_utf8(out).unwrap_or_default()
}

/// `a - b` for digit strings with `a >= b`.
fn sub_digits(a: &str, b: &str) -> String {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    let mut out = Vec::with_capacity(a.len());
    let mut borrow = 0u8;
    for i in 0..a.len() {
        let x = a[a.len() - 1 - i] - b'0';
        let y = b.len().checked_sub(i + 1).map_or(0, |j| b[j] - b'0') + borrow;
        let (d, br) = if x >= y { (x - y, 0) } else { (x + 10 - y, 1) };
        out.push(b'0' + d);
        borrow = br;
    }
    out.reverse();
    String::from_utf8(out).unwrap_or_default()
}

/// A Python `int`: machine-sized while it fits, otherwise its exact decimal digits.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PyInt {
    Small(i128),
    /// Canonical signed decimal (no leading zeros) outside the `i128` range.
    Big(String),
    /// Past the interpreter's digit limit, which no decimal text may be made of: the sign and the
    /// magnitude as lowercase hexadecimal without leading zeros.
    Huge {
        neg: bool,
        hex: String,
    },
}

impl PyInt {
    pub fn from_decimal(neg: bool, digits: &str) -> PyInt {
        let d = digits.trim_start_matches('0');
        let d = if d.is_empty() { "0" } else { d };
        let text = if neg && d != "0" {
            format!("-{d}")
        } else {
            d.to_owned()
        };
        match text.parse::<i128>() {
            Ok(v) => PyInt::Small(v),
            Err(_) => PyInt::Big(text),
        }
    }

    /// `int(f)` for a finite float, exactly.
    pub fn from_f64_trunc(f: f64) -> PyInt {
        let t = f.trunc();
        if t.abs() < 1e37 {
            return PyInt::Small(t as i128);
        }
        let text = format!("{t:.0}");
        let (neg, d) = match text.strip_prefix('-') {
            Some(d) => (true, d),
            None => (false, text.as_str()),
        };
        PyInt::from_decimal(neg, d)
    }

    pub fn is_neg(&self) -> bool {
        match self {
            PyInt::Small(v) => *v < 0,
            PyInt::Big(s) => s.starts_with('-'),
            PyInt::Huge { neg, .. } => *neg,
        }
    }

    /// The value clamped to `i128`: exact ordering against any `i128` bound.
    pub fn saturated(&self) -> i128 {
        match self {
            PyInt::Small(v) => *v,
            PyInt::Big(_) | PyInt::Huge { .. } if self.is_neg() => i128::MIN,
            PyInt::Big(_) | PyInt::Huge { .. } => i128::MAX,
        }
    }

    fn sign_and_digits(&self) -> (bool, String) {
        if let PyInt::Huge { neg, hex } = self {
            return (*neg, hex_to_decimal(hex));
        }
        let text = self.digits_unchecked();
        match text.strip_prefix('-') {
            Some(d) => (true, d.to_owned()),
            None => (false, text),
        }
    }

    /// Python's ordering when at least one operand is `Huge`, on the exact magnitudes.
    pub fn cmp_with_huge(&self, other: &PyInt) -> std::cmp::Ordering {
        use std::cmp::Ordering::{Greater, Less};
        let ((an, ad), (bn, bd)) = match (self, other) {
            (PyInt::Huge { neg: x, hex: p }, PyInt::Huge { neg: y, hex: q }) => {
                return match (x, y) {
                    (true, false) => Less,
                    (false, true) => Greater,
                    (neg, _) => {
                        let order = p.len().cmp(&q.len()).then_with(|| p.cmp(q));
                        if *neg { order.reverse() } else { order }
                    }
                };
            }
            _ => (self.sign_and_digits(), other.sign_and_digits()),
        };
        match (an, bn) {
            (true, false) => Less,
            (false, true) => Greater,
            (neg, _) => {
                let order = cmp_digits(&ad, &bd);
                if neg { order.reverse() } else { order }
            }
        }
    }

    /// `-self`.
    pub fn negated(&self) -> PyInt {
        if let PyInt::Small(v) = self
            && let Some(n) = v.checked_neg()
        {
            return PyInt::Small(n);
        }
        if let PyInt::Huge { neg, hex } = self {
            return PyInt::Huge {
                neg: !neg,
                hex: hex.clone(),
            };
        }
        let (neg, d) = self.sign_and_digits();
        PyInt::from_decimal(!neg, &d)
    }

    /// `self + other`, exact for any size.
    pub fn plus(&self, other: &PyInt) -> PyInt {
        if let (PyInt::Small(a), PyInt::Small(b)) = (self, other)
            && let Some(s) = a.checked_add(*b)
        {
            return PyInt::Small(s);
        }
        let (an, ad) = self.sign_and_digits();
        let (bn, bd) = other.sign_and_digits();
        if an == bn {
            return PyInt::from_decimal(an, &add_digits(&ad, &bd));
        }
        match cmp_digits(&ad, &bd) {
            std::cmp::Ordering::Equal => PyInt::Small(0),
            std::cmp::Ordering::Greater => PyInt::from_decimal(an, &sub_digits(&ad, &bd)),
            std::cmp::Ordering::Less => PyInt::from_decimal(bn, &sub_digits(&bd, &ad)),
        }
    }

    /// `self - other`, exact for any size.
    pub fn minus(&self, other: &PyInt) -> PyInt {
        self.plus(&other.negated())
    }

    /// `float(i)`; `None` is Python's `OverflowError`.
    pub fn to_f64(&self) -> Option<f64> {
        match self {
            PyInt::Small(v) => Some(*v as f64),
            PyInt::Big(s) => s.parse::<f64>().ok().filter(|f| f.is_finite()),
            PyInt::Huge { .. } => None,
        }
    }

    /// `self % m` for a positive `m` (Python's floored modulo).
    pub fn rem_euclid(&self, m: i128) -> i128 {
        match self {
            PyInt::Small(v) => v.rem_euclid(m),
            PyInt::Big(s) => {
                let neg = s.starts_with('-');
                let mut r: i128 = 0;
                for b in s.trim_start_matches('-').bytes() {
                    r = (r * 10 + (b - b'0') as i128) % m;
                }
                if neg && r != 0 { m - r } else { r }
            }
            PyInt::Huge { neg, hex } => {
                let mut r: i128 = 0;
                for c in hex.chars() {
                    r = (r * 16 + i128::from(c.to_digit(16).unwrap_or(0))) % m;
                }
                if *neg && r != 0 { m - r } else { r }
            }
        }
    }

    /// `self * k` for a small non-negative `k`.
    pub fn mul_small(&self, k: u32) -> PyInt {
        if let PyInt::Small(v) = self
            && let Some(p) = v.checked_mul(k as i128)
        {
            return PyInt::Small(p);
        }
        let (neg, d) = self.sign_and_digits();
        let d = d.as_str();
        let mut out: Vec<u8> = Vec::new();
        let mut carry: u64 = 0;
        for b in d.bytes().rev() {
            let x = (b - b'0') as u64 * k as u64 + carry;
            out.push(b'0' + (x % 10) as u8);
            carry = x / 10;
        }
        while carry > 0 {
            out.push(b'0' + (carry % 10) as u8);
            carry /= 10;
        }
        out.reverse();
        PyInt::from_decimal(neg, std::str::from_utf8(&out).unwrap_or("0"))
    }
}

impl PyInt {
    /// Every digit, whatever the interpreter's limit: for arithmetic on the digits, never for text
    /// a user sees (that is [`int_to_str`]).
    pub(crate) fn digits_unchecked(&self) -> String {
        match self {
            PyInt::Small(v) => v.to_string(),
            PyInt::Big(s) => s.clone(),
            PyInt::Huge { neg, hex } => {
                format!("{}{}", if *neg { "-" } else { "" }, hex_to_decimal(hex))
            }
        }
    }
}

/// The `ValueError` of a failed `int(s)`: the literal is invalid, or it has more digits than the
/// interpreter's limit allows.
pub fn int_error(s: &str) -> String {
    let limit = int_digit_limit();
    if let Some((_, digits)) = int_literal(s)
        && limit > 0
        && digits.len() > limit
    {
        let unit = if PYTHON_MINOR.load(std::sync::atomic::Ordering::Relaxed) >= 11 {
            " digits"
        } else {
            ""
        };
        return format!(
            "Exceeds the limit ({limit}{unit}) for integer string conversion: value has {} digits; use sys.set_int_max_str_digits() to increase the limit",
            digits.len()
        );
    }
    let r: String = repr_str(s).chars().take(200).collect();
    format!("invalid literal for int() with base 10: {r}")
}

/// `str(n)`, or `n` itself when it has more digits than the interpreter's limit allows: the core has
/// no text for it, and `Error::IntText` has the binding ask CPython, which raises its own error.
pub fn int_to_str(n: &PyInt) -> std::result::Result<String, PyInt> {
    let limit = int_digit_limit();
    match n {
        PyInt::Big(s) if limit > 0 && s.trim_start_matches('-').len() > limit => Err(n.clone()),
        PyInt::Huge { .. } => Err(n.clone()),
        _ => Ok(n.digits_unchecked()),
    }
}

/// The decimal digits of the non-negative integer whose hexadecimal digits are `hex`.
pub fn hex_to_decimal(hex: &str) -> String {
    const BASE: u64 = 1_000_000_000;
    let mut limbs: Vec<u64> = vec![0];
    for c in hex.chars() {
        let mut carry = u64::from(c.to_digit(16).unwrap_or(0));
        for limb in &mut limbs {
            let x = *limb * 16 + carry;
            *limb = x % BASE;
            carry = x / BASE;
        }
        if carry > 0 {
            limbs.push(carry);
        }
    }
    let mut out = limbs.last().map_or_else(String::new, ToString::to_string);
    for limb in limbs.iter().rev().skip(1) {
        out.push_str(&format!("{limb:09}"));
    }
    out
}

/// `float(s)` for a str; `None` is Python's `ValueError`.
pub fn parse_float(s: &str) -> Option<f64> {
    let t = s.trim_matches(is_num_space);
    let (sign, body) = match t.chars().next() {
        Some('-') => (-1.0, &t[1..]),
        Some('+') => (1.0, &t[1..]),
        _ => (1.0, t),
    };
    match body.to_ascii_lowercase().as_str() {
        "inf" | "infinity" => return Some(sign * f64::INFINITY),
        "nan" => return Some(f64::NAN.copysign(sign)),
        _ => {}
    }
    let d = ascii_digits(body)?;
    let b = d.as_bytes();
    let mut i = 0;
    let int_start = i;
    while i < b.len() && b[i].is_ascii_digit() {
        i += 1;
    }
    let mut ndigits = i - int_start;
    if i < b.len() && b[i] == b'.' {
        i += 1;
        let f = i;
        while i < b.len() && b[i].is_ascii_digit() {
            i += 1;
        }
        ndigits += i - f;
    }
    if ndigits == 0 {
        return None;
    }
    if i < b.len() && (b[i] == b'e' || b[i] == b'E') {
        i += 1;
        if i < b.len() && (b[i] == b'+' || b[i] == b'-') {
            i += 1;
        }
        let e = i;
        while i < b.len() && b[i].is_ascii_digit() {
            i += 1;
        }
        if i == e {
            return None;
        }
    }
    if i != b.len() {
        return None;
    }
    d.parse::<f64>().ok().map(|v| sign * v)
}

pub fn float_error(s: &str) -> String {
    // Before 3.10 the message showed the text after the whitespace had been stripped, which
    // only made a difference to a text that is all whitespace.
    let blank = python_minor() < 10
        && s.chars()
            .all(|c| matches!(c, ' ' | '\t'..='\r') || (!c.is_ascii() && isspace(c)));
    format!(
        "could not convert string to float: {}",
        repr_str(if blank { "" } else { s })
    )
}

/// Python `repr(float)` / `str(float)`: the shortest digits that round-trip, printed as fixed
/// notation when the decimal exponent is in [-4, 16), else as `d.ddde±XX`.
pub fn py_float_str(v: f64) -> String {
    if v.is_nan() {
        return "nan".into();
    }
    if v.is_infinite() {
        return if v > 0.0 { "inf" } else { "-inf" }.into();
    }
    let a = v.abs();
    // Use Rust's shortest formatting for the digit count n (which handles asymmetric half-ULP
    // boundaries at powers of two), then prefer the correctly rounded n-digit string when it
    // round-trips to `a` (matching CPython's repr(float)).
    let shortest = format!("{a:e}");
    let n = shortest
        .split_once('e')
        .map_or(17, |(m, _)| m.bytes().filter(|&b| b != b'.').count());
    let s = if n > 0 {
        let cand = format!("{:.*e}", n - 1, a);
        if cand.parse::<f64>().ok() == Some(a) {
            cand
        } else {
            shortest
        }
    } else {
        shortest
    };
    let (mant, exp) = s.split_once('e').unwrap_or((&s, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let digits: String = mant.chars().filter(|c| *c != '.').collect();
    let decpt = exp + 1;
    let mut out = String::new();
    if v.is_sign_negative() {
        out.push('-');
    }
    if decpt <= -4 || decpt > 16 {
        out.push_str(&digits[..1]);
        if digits.len() > 1 {
            out.push('.');
            out.push_str(&digits[1..]);
        }
        out.push_str(&format!(
            "e{}{:02}",
            if exp < 0 { '-' } else { '+' },
            exp.unsigned_abs()
        ));
    } else if decpt <= 0 {
        out.push_str("0.");
        out.extend(std::iter::repeat_n('0', (-decpt) as usize));
        out.push_str(&digits);
    } else {
        let d = decpt as usize;
        if digits.len() <= d {
            out.push_str(&digits);
            out.extend(std::iter::repeat_n('0', d - digits.len()));
            out.push_str(".0");
        } else {
            out.push_str(&digits[..d]);
            out.push('.');
            out.push_str(&digits[d..]);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::py_float_str;

    #[test]
    fn matches_python_repr_on_probed_values() {
        let cases = [
            (0.0, "0.0"),
            (-0.0, "-0.0"),
            (1.0, "1.0"),
            (0.1, "0.1"),
            (1e16, "1e+16"),
            (1e15, "1000000000000000.0"),
            (0.0001, "0.0001"),
            (0.00001, "1e-05"),
            (123456789012345680.0, "1.2345678901234568e+17"),
            (1.5, "1.5"),
            (100.0, "100.0"),
            (2.5e-300, "2.5e-300"),
            (f64::MAX, "1.7976931348623157e+308"),
            (5e-324, "5e-324"),
            (f64::NAN, "nan"),
            (f64::NEG_INFINITY, "-inf"),
            (0.30000000000000004, "0.30000000000000004"),
            (9999999999999998.0, "9999999999999998.0"),
            (2.0_f64.powi(-24), "5.960464477539063e-08"),
            (2.0_f64.powi(-44), "5.684341886080802e-14"),
            (2.0_f64.powi(89), "6.189700196426902e+26"),
        ];
        for (v, want) in cases {
            assert_eq!(py_float_str(v), want, "{v:?}");
        }
    }

    #[test]
    fn t30b_209_digit_tables_follow_python_minor() {
        // scripts/gen_printable.py generates these tables from each interpreter.
        use super::decimal_value_for_minor;
        // Unicode 14/15 digits: rejected on 3.9/3.10, accepted on 3.13+
        for cp in [0x16AC1_u32, 0x11F51, 0x1E4F1] {
            let c = char::from_u32(cp).unwrap();
            assert_eq!(decimal_value_for_minor(c, 9), None, "3.9 U+{cp:X}");
            assert_eq!(decimal_value_for_minor(c, 10), None, "3.10 U+{cp:X}");
            assert_eq!(decimal_value_for_minor(c, 13), Some(1), "3.13 U+{cp:X}");
        }
        // Unicode 16 digits: rejected on 3.13, accepted on 3.14+
        for cp in [0x10D41_u32, 0x11BF1, 0x16131, 0x16D71, 0x1CCF1] {
            let c = char::from_u32(cp).unwrap();
            assert_eq!(decimal_value_for_minor(c, 13), None, "3.13 U+{cp:X}");
            assert_eq!(decimal_value_for_minor(c, 14), Some(1), "3.14 U+{cp:X}");
        }
    }

    #[test]
    fn t30b_211_ascii_separators_are_not_stripped_by_int_or_float() {
        use super::{parse_float, parse_int};
        for c in ['\u{1c}', '\u{1d}', '\u{1e}', '\u{1f}'] {
            let s = format!("{c}5");
            assert!(parse_int(&s).is_none(), "int({s:?})");
            assert!(parse_float(&s).is_none(), "float({s:?})");
        }
    }

    #[test]
    fn t30b_198_isalpha_and_isalnum_match_python_on_combining_marks_and_nl() {
        // scripts/gen_printable.py probes str.isalpha and str.isnumeric per interpreter.
        use super::{isalnum, isalpha};
        // U+0345 (Mn, Other_Alphabetic): Rust char::is_alphabetic() is true, Python isalpha/isalnum are false.
        assert!('\u{0345}'.is_alphabetic());
        assert!(!isalpha('\u{0345}'));
        assert!(!isalnum('\u{0345}'));
        // U+2160 (Nl, Roman Numeral One): Python isalpha is false, isalnum is true.
        assert!(!isalpha('\u{2160}'));
        assert!(isalnum('\u{2160}'));
        assert!(isalpha('A') && isalnum('A') && isalnum('7') && !isalpha('7'));
    }
}
