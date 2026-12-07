//! `template % n` for one `int`, as CPython's `PyUnicode_Format` does it: `next_partname`
//! formats user templates this way, and their errors are part of its behaviour.

use crate::error::{Error, Result};

struct Spec {
    left: bool,
    plus: bool,
    space: bool,
    alt: bool,
    zero: bool,
    width: usize,
    precision: Option<usize>,
}

enum Seg<'a> {
    Text(&'a str),
    Zeros(usize),
}

impl Seg<'_> {
    fn len(&self) -> usize {
        match self {
            Seg::Text(t) => t.chars().count(),
            Seg::Zeros(n) => *n,
        }
    }
}

const INT_MAX: usize = i32::MAX as usize;
const SSIZE_MAX: usize = isize::MAX as usize;
/// Float digits past the exact decimal expansion of an `i64` (at most 19 digits) are zeros.
const EXACT_DIGITS: usize = 40;

static FLOAT_PRECISION_CAPPED: std::sync::atomic::AtomicBool =
    std::sync::atomic::AtomicBool::new(false);

static PY315_ERRORS: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// Whether this interpreter refuses a float conversion's precision above [`FLOAT_PRECISION_ROOM`]
/// below `INT_MAX` ("precision too big"). Patch releases of 3.10 to 3.14 from 2026 do and earlier
/// ones answer, so the binding probes `"%.2147483647e" % 1.0` once at load instead of reading a version.
pub fn set_float_precision_cap(capped: bool) {
    FLOAT_PRECISION_CAPPED.store(capped, std::sync::atomic::Ordering::Relaxed);
}

/// Whether this interpreter uses CPython 3.15+ formatting error wording (`unsupported format %q`,
/// `stray % at position`, `format requires a mapping, not int`).
pub fn set_py315_errors(py315: bool) {
    PY315_ERRORS.store(py315, std::sync::atomic::Ordering::Relaxed);
}

/// The largest precision `e`, `f` and `g` conversions take is `INT_MAX` less this, measured on
/// 3.10.22, 3.11.18, 3.12.16, 3.13.18, 3.14.10 and 3.15.2 for each of the six conversions.
const FLOAT_PRECISION_ROOM: usize = 1024;

pub fn format_int(template: &str, n: i64) -> Result<String> {
    format_int_with(
        template,
        n,
        FLOAT_PRECISION_CAPPED.load(std::sync::atomic::Ordering::Relaxed),
        PY315_ERRORS.load(std::sync::atomic::Ordering::Relaxed),
    )
}

pub fn format_int_capped(template: &str, n: i64, capped: bool) -> Result<String> {
    format_int_with(template, n, capped, false)
}

pub fn format_int_with(template: &str, n: i64, capped: bool, py315: bool) -> Result<String> {
    let chars: Vec<char> = template.chars().collect();
    let mut out = String::with_capacity(template.len() + 8);
    let mut arg = Some(n);
    let mut i = 0;
    while i < chars.len() {
        if chars[i] != '%' {
            out.push(chars[i]);
            i += 1;
            continue;
        }
        let pct = i;
        i += 1;
        if chars.get(i) == Some(&'%') {
            out.push('%');
            i += 1;
            continue;
        }
        if chars.get(i) == Some(&'(') {
            return Err(Error::Type(if py315 {
                "format requires a mapping, not int".into()
            } else {
                "format requires a mapping".into()
            }));
        }
        let mut spec = Spec {
            left: false,
            plus: false,
            space: false,
            alt: false,
            zero: false,
            width: 0,
            precision: None,
        };
        while let Some(&c) = chars.get(i) {
            match c {
                '-' => spec.left = true,
                '+' => spec.plus = true,
                ' ' => spec.space = true,
                '#' => spec.alt = true,
                '0' => spec.zero = true,
                _ => break,
            }
            i += 1;
        }
        if chars.get(i) == Some(&'*') {
            let w = star(&mut arg, py315)?;
            if w < 0 {
                spec.left = true;
            }
            spec.width = if w == i64::MIN {
                0
            } else {
                w.unsigned_abs() as usize
            };
            i += 1;
        } else {
            spec.width = digits(
                &chars,
                &mut i,
                SSIZE_MAX,
                "width too big",
                py315.then_some(pct),
            )?;
        }
        if chars.get(i) == Some(&'.') {
            i += 1;
            if chars.get(i) == Some(&'*') {
                let p = i32::try_from(star(&mut arg, py315)?).map_err(|_| {
                    Error::Overflow("Python int too large to convert to C int".into())
                })?;
                spec.precision = Some(p.max(0) as usize);
                i += 1;
            } else {
                spec.precision = Some(digits(
                    &chars,
                    &mut i,
                    INT_MAX,
                    "precision too big",
                    py315.then_some(pct),
                )?);
            }
        }
        if matches!(chars.get(i), Some('h' | 'l' | 'L')) {
            i += 1;
        }
        let Some(&conv) = chars.get(i) else {
            return Err(Error::Value(if py315 {
                format!("stray % at position {pct}")
            } else {
                "incomplete format".into()
            }));
        };
        let value = arg.take().ok_or_else(|| missing_argument(py315))?;
        convert(&mut out, conv, value, &spec, pct, i, capped, py315)?;
        i += 1;
    }
    if arg.is_some() {
        return Err(Error::Type(if py315 {
            "not all arguments converted during string formatting (required 0, got 1)".into()
        } else {
            "not all arguments converted during string formatting".into()
        }));
    }
    Ok(out)
}

fn star(arg: &mut Option<i64>, py315: bool) -> Result<i64> {
    // 3.15 checks that a star has both a field-size argument and a value before
    // parsing the rest of the directive. A part-name template receives one argument.
    if py315 {
        return Err(missing_argument(py315));
    }
    arg.take().ok_or_else(|| missing_argument(py315))
}

fn missing_argument(py315: bool) -> Error {
    Error::Type(if py315 {
        "not enough arguments for format string (got 1)".into()
    } else {
        "not enough arguments for format string".into()
    })
}

/// A run of digits whose value may not exceed `max`; the first digit never overflows.
fn digits(
    chars: &[char],
    i: &mut usize,
    max: usize,
    too_big: &str,
    directive_position: Option<usize>,
) -> Result<usize> {
    let mut v = 0usize;
    let mut first = true;
    while let Some(d) = chars.get(*i).and_then(|c| c.to_digit(10)) {
        let d = d as usize;
        if !first && v > (max - d) / 10 {
            let message = match directive_position {
                Some(position) => format!("{too_big} at position {position}"),
                None => too_big.into(),
            };
            return Err(Error::Value(message));
        }
        v = v * 10 + d;
        first = false;
        *i += 1;
    }
    Ok(v)
}

#[allow(clippy::too_many_arguments)]
fn convert(
    out: &mut String,
    conv: char,
    n: i64,
    spec: &Spec,
    pct: usize,
    at: usize,
    capped: bool,
    py315: bool,
) -> Result<()> {
    match conv {
        'd' | 'i' | 'u' => number(out, n, Radix::Dec, "", spec),
        'o' => number(out, n, Radix::Oct, if spec.alt { "0o" } else { "" }, spec),
        'x' => number(out, n, Radix::Hex, if spec.alt { "0x" } else { "" }, spec),
        'X' => number(
            out,
            n,
            Radix::UpperHex,
            if spec.alt { "0X" } else { "" },
            spec,
        ),
        'e' | 'E' | 'f' | 'F' | 'g' | 'G' => {
            if capped
                && spec
                    .precision
                    .is_some_and(|p| p > INT_MAX - FLOAT_PRECISION_ROOM)
            {
                return Err(Error::Value("precision too big".into()));
            }
            float(out, n as f64, conv, spec)
        }
        'c' => {
            let c = u32::try_from(n)
                .ok()
                .and_then(char::from_u32)
                .ok_or_else(|| Error::Overflow("%c arg not in range(0x110000)".into()))?;
            put(
                out,
                spec,
                "",
                "",
                &[Seg::Text(c.encode_utf8(&mut [0; 4]))],
                false,
            )
        }
        's' | 'r' | 'a' => {
            let text = n.to_string();
            let text = match spec.precision {
                Some(p) => text.chars().take(p).collect(),
                None => text,
            };
            put(out, spec, "", "", &[Seg::Text(&text)], false)
        }
        other if py315 => {
            if other.is_ascii_alphabetic() {
                Err(Error::Value(format!(
                    "unsupported format %{other} at position {pct}"
                )))
            } else if other.is_ascii_graphic() {
                Err(Error::Value(format!(
                    "stray % at position {pct} or unexpected format character '{other}' at position {at}"
                )))
            } else if !other.is_control() && other > '\u{7f}' {
                Err(Error::Value(format!(
                    "stray % at position {pct} or unexpected format character '{other}' (U+{:04X}) at position {at}",
                    other as u32
                )))
            } else {
                Err(Error::Value(format!(
                    "stray % at position {pct} or unexpected format character U+{:04X} at position {at}",
                    other as u32
                )))
            }
        }
        other => {
            let shown = if ('\u{1f}'..='~').contains(&other) {
                other
            } else {
                '?'
            };
            Err(Error::Value(format!(
                "unsupported format character '{shown}' (0x{:x}) at index {at}",
                other as u32
            )))
        }
    }
}

fn sign(negative: bool, spec: &Spec) -> &'static str {
    match (negative, spec.plus, spec.space) {
        (true, _, _) => "-",
        (false, true, _) => "+",
        (false, false, true) => " ",
        _ => "",
    }
}

#[derive(Clone, Copy)]
enum Radix {
    Dec,
    Oct,
    Hex,
    UpperHex,
}

fn number(out: &mut String, n: i64, radix: Radix, prefix: &str, spec: &Spec) -> Result<()> {
    if spec.precision.is_some_and(|p| p > INT_MAX - 3) {
        return Err(Error::Overflow("precision too large".into()));
    }
    let digits = match radix {
        Radix::Oct => format!("{:o}", n.unsigned_abs()),
        Radix::Hex => format!("{:x}", n.unsigned_abs()),
        Radix::UpperHex => format!("{:X}", n.unsigned_abs()),
        Radix::Dec => n.unsigned_abs().to_string(),
    };
    let zeros = spec.precision.map_or(0, |p| p.saturating_sub(digits.len()));
    put(
        out,
        spec,
        sign(n < 0, spec),
        prefix,
        &[Seg::Zeros(zeros), Seg::Text(&digits)],
        true,
    )
}

fn reserve(out: &mut String, extra: usize) -> Result<()> {
    if extra > SSIZE_MAX - out.len() || out.try_reserve(extra).is_err() {
        return Err(Error::Memory);
    }
    Ok(())
}

fn fill(out: &mut String, c: char, mut n: usize) {
    const BLOCK: &str = "0000000000000000000000000000000000000000000000000000000000000000";
    let block = if c == '0' {
        BLOCK.to_owned()
    } else {
        " ".repeat(BLOCK.len())
    };
    while n > 0 {
        let k = n.min(block.len());
        out.push_str(&block[..k]);
        n -= k;
    }
}

/// One converted field padded to the width: the sign and prefix go before the zero fill
/// of a numeric field, and a left-justified field is padded with spaces on the right.
fn put(
    out: &mut String,
    spec: &Spec,
    sign: &str,
    prefix: &str,
    segs: &[Seg],
    numeric: bool,
) -> Result<()> {
    let len = sign.len() + prefix.len() + segs.iter().map(Seg::len).fold(0, usize::saturating_add);
    let pad = spec.width.saturating_sub(len);
    reserve(out, len.saturating_add(pad))?;
    let zero = numeric && spec.zero && !spec.left;
    if !spec.left && !zero {
        fill(out, ' ', pad);
    }
    out.push_str(sign);
    out.push_str(prefix);
    if zero {
        fill(out, '0', pad);
    }
    for seg in segs {
        match seg {
            Seg::Text(t) => out.push_str(t),
            Seg::Zeros(n) => fill(out, '0', *n),
        }
    }
    if spec.left {
        fill(out, ' ', pad);
    }
    Ok(())
}

/// `%e`-style mantissa and Python's exponent (sign and at least two digits).
fn exponent(x: f64, p: usize, alt: bool) -> (String, String) {
    let s = format!("{x:.p$e}");
    let (mantissa, exp) = s.split_once('e').expect("exponent form");
    let exp: i32 = exp.parse().expect("exponent digits");
    let mantissa = if alt && p == 0 {
        format!("{mantissa}.")
    } else {
        mantissa.to_owned()
    };
    let sign = if exp < 0 { '-' } else { '+' };
    (mantissa, format!("e{sign}{:02}", exp.abs()))
}

fn strip_zeros(s: &str) -> String {
    if !s.contains('.') {
        return s.to_owned();
    }
    let t = s.trim_end_matches('0');
    t.strip_suffix('.').unwrap_or(t).to_owned()
}

fn float(out: &mut String, x: f64, conv: char, spec: &Spec) -> Result<()> {
    let p = spec.precision.unwrap_or(6);
    let (head, zeros, tail) = match conv.to_ascii_lowercase() {
        'f' => {
            let p0 = p.min(EXACT_DIGITS);
            let s = format!("{:.p0$}", x.abs());
            if spec.alt && p == 0 {
                (format!("{s}."), 0, String::new())
            } else {
                (s, p - p0, String::new())
            }
        }
        'e' => {
            // CPython asks dtoa for `precision + 1` digits in an `int`, which wraps at INT_MAX
            let p = if p == INT_MAX { 0 } else { p };
            let p0 = p.min(EXACT_DIGITS);
            let (mantissa, tail) = exponent(x.abs(), p0, spec.alt);
            (mantissa, p - p0, tail)
        }
        _ => {
            let p = p.max(1);
            let p0 = p.min(EXACT_DIGITS);
            let probe = format!("{:.*e}", p0 - 1, x.abs());
            let exp: i32 = probe
                .split_once('e')
                .expect("exponent form")
                .1
                .parse()
                .expect("digits");
            if -4 <= exp && exp < p as i32 {
                let decimals = (p0 as i32 - 1 - exp) as usize;
                let s = format!("{:.decimals$}", x.abs());
                if spec.alt {
                    let s = if s.contains('.') { s } else { format!("{s}.") };
                    (s, p - p0, String::new())
                } else {
                    (strip_zeros(&s), 0, String::new())
                }
            } else {
                let (mantissa, tail) = exponent(x.abs(), p - 1, spec.alt);
                if spec.alt {
                    (mantissa, 0, tail)
                } else {
                    (strip_zeros(&mantissa), 0, tail)
                }
            }
        }
    };
    let upper = conv.is_ascii_uppercase();
    let case = |s: String| if upper { s.to_uppercase() } else { s };
    let (head, tail) = (case(head), case(tail));
    put(
        out,
        spec,
        sign(x < 0.0, spec),
        "",
        &[Seg::Text(&head), Seg::Zeros(zeros), Seg::Text(&tail)],
        true,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    // Probed on CPython 3.15.2 (2026-11-27).
    #[test]
    fn py315_formatting_errors_match_cpython_315() {
        assert!(matches!(
            format_int_with("/ppt/x%q.xml", 1, false, true),
            Err(Error::Value(m)) if m == "unsupported format %q at position 6"
        ));
        assert!(matches!(
            format_int_with("/ppt/x%", 1, false, true),
            Err(Error::Value(m)) if m == "stray % at position 6"
        ));
        assert!(matches!(
            format_int_with("/ppt/x%(k)d.xml", 1, false, true),
            Err(Error::Type(m)) if m == "format requires a mapping, not int"
        ));
        assert!(matches!(
            format_int_with("/ppt/x%\x01.xml", 1, false, true),
            Err(Error::Value(m)) if m == "stray % at position 6 or unexpected format character U+0001 at position 7"
        ));
        assert!(matches!(
            format_int_with("/ppt/x%é.xml", 1, false, true),
            Err(Error::Value(m)) if m == "stray % at position 6 or unexpected format character 'é' (U+00E9) at position 7"
        ));
    }
}
