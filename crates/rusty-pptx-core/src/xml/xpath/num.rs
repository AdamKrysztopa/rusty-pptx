//! libxml2's XPath number reading and printing, digit for digit.

const MAX_FRAC: i32 = 20;

fn blank(b: u8) -> bool {
    matches!(b, 0x20 | 0x09 | 0x0a | 0x0d)
}

/// `acc * 10 + digit` in the two digit loops of `xmlXPathStringEvalNumber`/`xmlXPathCompNumber`,
/// rounded the way the libxml2 inside each lxml wheel is compiled (probed per platform):
///
/// | wheel | integer loop | fraction loop |
/// |---|---|---|
/// | macOS arm64 (clang, `-ffp-contract=on`) | unfused | fused |
/// | Linux aarch64 (GCC, `-ffp-contract=fast`) | fused | fused |
/// | x86_64, any OS (no FMA in the baseline ISA) | unfused | unfused |
///
/// Other targets follow the closest compiler family and are listed in DIV-025.
const FUSED_INT: bool = cfg!(all(target_arch = "aarch64", target_os = "linux"));
const FUSED_FRAC: bool = cfg!(all(target_arch = "aarch64", not(target_os = "windows")));

fn step(acc: f64, digit: f64, fused: bool) -> f64 {
    if fused {
        acc.mul_add(10.0, digit)
    } else {
        acc * 10.0 + digit
    }
}

/// Reads digits, fraction and exponent from `s[*i..]` the way `xmlXPathStringEvalNumber` and
/// `xmlXPathCompNumber` do: an integer accumulator, a fraction divided by `pow(10, n)`, and a
/// `pow(10, exp)` scale. `None` when neither digits nor a fraction follow.
pub(super) fn scan(s: &[u8], i: &mut usize) -> Option<f64> {
    let at = |k: usize| s.get(k).copied().unwrap_or(0);
    if at(*i) != b'.' && !at(*i).is_ascii_digit() {
        return None;
    }
    let mut ret = 0.0f64;
    let mut ok = false;
    while at(*i).is_ascii_digit() {
        ret = step(ret, (at(*i) - b'0') as f64, FUSED_INT);
        ok = true;
        *i += 1;
    }
    if at(*i) == b'.' {
        *i += 1;
        if !at(*i).is_ascii_digit() && !ok {
            return None;
        }
        let mut frac = 0;
        let mut fraction = 0.0f64;
        while at(*i) == b'0' {
            frac += 1;
            *i += 1;
        }
        let max = frac + MAX_FRAC;
        while at(*i).is_ascii_digit() && frac < max {
            fraction = step(fraction, (at(*i) - b'0') as f64, FUSED_FRAC);
            frac += 1;
            *i += 1;
        }
        fraction /= 10f64.powf(frac as f64);
        ret += fraction;
        while at(*i).is_ascii_digit() {
            *i += 1;
        }
    }
    if at(*i) == b'e' || at(*i) == b'E' {
        *i += 1;
        let mut neg = false;
        if at(*i) == b'-' {
            neg = true;
            *i += 1;
        } else if at(*i) == b'+' {
            *i += 1;
        }
        let mut exponent: i32 = 0;
        while at(*i).is_ascii_digit() {
            if exponent < 1_000_000 {
                exponent = exponent * 10 + (at(*i) - b'0') as i32;
            }
            *i += 1;
        }
        if neg {
            exponent = -exponent;
        }
        ret *= 10f64.powf(exponent as f64);
    }
    Some(ret)
}

/// `xmlXPathStringEvalNumber`.
pub(super) fn string_to_number(s: &str) -> f64 {
    let b = s.as_bytes();
    let mut i = 0;
    while i < b.len() && blank(b[i]) {
        i += 1;
    }
    let mut neg = false;
    if b.get(i) == Some(&b'-') {
        neg = true;
        i += 1;
    }
    let Some(mut ret) = scan(b, &mut i) else {
        return f64::NAN;
    };
    while i < b.len() && blank(b[i]) {
        i += 1;
    }
    if i != b.len() {
        return f64::NAN;
    }
    if neg {
        ret = -ret;
    }
    ret
}

/// `xmlXPathCastNumberToString` / `xmlXPathFormatNumber` with DBL_DIG = 15.
pub(super) fn number_to_string(v: f64) -> String {
    if v.is_nan() {
        return "NaN".into();
    }
    if v == f64::INFINITY {
        return "Infinity".into();
    }
    if v == f64::NEG_INFINITY {
        return "-Infinity".into();
    }
    if v == 0.0 {
        return "0".into();
    }
    if v > i32::MIN as f64 && v < i32::MAX as f64 && v == (v as i32) as f64 {
        return (v as i32).to_string();
    }
    let abs = v.abs();
    if abs > 1e9 || abs < 1e-5 {
        let s = format!("{:.14e}", v);
        let (mant, exp) = s.split_once('e').unwrap_or((&s, "0"));
        let e: i32 = exp.parse().unwrap_or(0);
        let mant = strip_zeros(mant);
        format!(
            "{mant}e{}{:02}",
            if e < 0 { '-' } else { '+' },
            e.unsigned_abs()
        )
    } else {
        let ip = abs.log10() as i32;
        let fp = if ip > 0 { 15 - ip - 1 } else { 15 - ip };
        let s = format!("{:.*}", fp.max(0) as usize, v);
        strip_zeros(&s).to_owned()
    }
}

fn strip_zeros(s: &str) -> &str {
    if !s.contains('.') {
        return s;
    }
    let t = s.trim_end_matches('0');
    t.strip_suffix('.').unwrap_or(t)
}
