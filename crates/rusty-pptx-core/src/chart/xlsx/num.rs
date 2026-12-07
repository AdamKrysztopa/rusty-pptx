//! Number text and Excel serial dates exactly as XlsxWriter 3.3.1 produces them.

use std::fmt::Write;

use crate::error::{Error, Result};

struct StackBuf {
    buf: [u8; 40],
    len: usize,
}

impl Write for StackBuf {
    fn write_str(&mut self, s: &str) -> std::fmt::Result {
        let end = self.len + s.len();
        self.buf
            .get_mut(self.len..end)
            .ok_or(std::fmt::Error)?
            .copy_from_slice(s.as_bytes());
        self.len = end;
        Ok(())
    }
}

/// Appends a decimal integer without going through `fmt`.
pub(crate) fn push_u64(out: &mut String, mut n: u64) {
    let mut buf = [0u8; 20];
    let mut at = buf.len();
    loop {
        at -= 1;
        buf[at] = b'0' + (n % 10) as u8;
        n /= 10;
        if n == 0 {
            break;
        }
    }
    out.push_str(std::str::from_utf8(&buf[at..]).expect("ascii digits"));
}

/// Appends Python's `f"{v:.16G}"` (XlsxWriter's `_xml_number_element`).
pub(crate) fn push_g16(out: &mut String, v: f64) {
    if v == 0.0 {
        out.push_str(if v.is_sign_negative() { "-0" } else { "0" });
        return;
    }
    if v.fract() == 0.0 && v.abs() < 1e15 {
        if v < 0.0 {
            out.push('-');
        }
        push_u64(out, v.abs() as u64);
        return;
    }
    let mut sci = StackBuf {
        buf: [0; 40],
        len: 0,
    };
    write!(sci, "{:.15e}", v.abs()).expect("40 bytes hold any {:.15e}");
    let text = &sci.buf[..sci.len];
    let e_at = text.iter().position(|&b| b == b'e').expect("exponent");
    let exp: i32 = std::str::from_utf8(&text[e_at + 1..])
        .expect("ascii")
        .parse()
        .expect("exponent digits");
    let mut digits = [0u8; 16];
    digits[0] = text[0];
    digits[1..].copy_from_slice(&text[2..17]);
    let mut sig = 16;
    while sig > 1 && digits[sig - 1] == b'0' {
        sig -= 1;
    }
    fn ascii(d: &[u8]) -> &str {
        std::str::from_utf8(d).expect("ascii digits")
    }
    if v < 0.0 {
        out.push('-');
    }
    if (-4..16).contains(&exp) {
        if exp >= 0 {
            let int_len = exp as usize + 1;
            out.push_str(ascii(&digits[..int_len]));
            if sig > int_len {
                out.push('.');
                out.push_str(ascii(&digits[int_len..sig]));
            }
        } else {
            out.push_str("0.");
            for _ in 0..(-exp - 1) {
                out.push('0');
            }
            out.push_str(ascii(&digits[..sig]));
        }
    } else {
        out.push(digits[0] as char);
        if sig > 1 {
            out.push('.');
            out.push_str(ascii(&digits[1..sig]));
        }
        out.push('E');
        out.push(if exp < 0 { '-' } else { '+' });
        let e = exp.unsigned_abs();
        if e < 10 {
            out.push('0');
        }
        push_u64(out, u64::from(e));
    }
}

/// `math.isinf(float(d))` for a finite Decimal: `float()` rounds correctly, as `parse` does.
pub(crate) fn decimal_overflows(digits: &str, exponent: i64) -> bool {
    format!("{digits}e{exponent}")
        .parse::<f64>()
        .is_ok_and(f64::is_infinite)
}

/// `format(Decimal, ".16G")` under the default context (ROUND_HALF_EVEN), following
/// `_pydecimal.Decimal.__format__`, which libmpdec matches.
pub(crate) fn decimal_g16(negative: bool, digits: &str, exponent: i64) -> String {
    const PRECISION: usize = 16;
    let trimmed = digits.trim_start_matches('0');
    let mut coeff: Vec<u8> = if trimmed.is_empty() {
        vec![b'0']
    } else {
        trimmed.bytes().collect()
    };
    let mut exp = exponent;
    if coeff.len() > PRECISION {
        let rest = coeff.split_off(PRECISION);
        exp += rest.len() as i64;
        let up = match rest[0] {
            b'6'..=b'9' => true,
            b'5' => rest[1..].iter().any(|&d| d != b'0') || (coeff[PRECISION - 1] - b'0') % 2 == 1,
            _ => false,
        };
        if up {
            let mut i = PRECISION;
            loop {
                if i == 0 {
                    coeff = std::iter::once(b'1')
                        .chain(std::iter::repeat_n(b'0', PRECISION - 1))
                        .collect();
                    exp += 1;
                    break;
                }
                i -= 1;
                if coeff[i] == b'9' {
                    coeff[i] = b'0';
                } else {
                    coeff[i] += 1;
                    break;
                }
            }
        }
    }
    let len = coeff.len() as i64;
    let leftdigits = exp + len;
    let dotplace = if exp <= 0 && leftdigits > -6 {
        leftdigits
    } else {
        1
    };
    let text = |d: &[u8]| String::from_utf8(d.to_vec()).expect("ascii digits");
    let (intpart, fracpart) = if dotplace < 0 {
        (
            "0".to_owned(),
            "0".repeat((-dotplace) as usize) + &text(&coeff),
        )
    } else if dotplace > len {
        (
            text(&coeff) + &"0".repeat((dotplace - len) as usize),
            String::new(),
        )
    } else {
        let (a, b) = coeff.split_at(dotplace as usize);
        let a = if a.is_empty() {
            "0".to_owned()
        } else {
            text(a)
        };
        (a, text(b))
    };
    let mut out = String::with_capacity(intpart.len() + fracpart.len() + 8);
    if negative {
        out.push('-');
    }
    out.push_str(&intpart);
    if !fracpart.is_empty() {
        out.push('.');
        out.push_str(&fracpart);
    }
    let e = leftdigits - dotplace;
    if e != 0 {
        let _ = write!(out, "E{e:+}");
    }
    out
}

fn days_in_month(year: i32, month: u32) -> u32 {
    match month {
        2 if (year % 4 == 0 && year % 100 != 0) || year % 400 == 0 => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// The checks of Python's `date()` constructor, with CPython 3.14's messages.
pub(crate) fn check_date(year: i32, month: u32, day: u32) -> Result<()> {
    if !(1..=9999).contains(&year) {
        return Err(Error::Value(format!("year must be in 1..9999, not {year}")));
    }
    if !(1..=12).contains(&month) {
        return Err(Error::Value(format!("month must be in 1..12, not {month}")));
    }
    let last = days_in_month(year, month);
    if !(1..=last).contains(&day) {
        return Err(Error::Value(format!(
            "day {day} must be in range 1..{last} for month {month} in year {year}"
        )));
    }
    Ok(())
}

/// The checks of Python's `time()` constructor, with CPython 3.14's messages.
pub(crate) fn check_time(hour: u32, minute: u32, second: u32, microsecond: u32) -> Result<()> {
    for (name, value, max) in [
        ("hour", hour, 23),
        ("minute", minute, 59),
        ("second", second, 59),
        ("microsecond", microsecond, 999_999),
    ] {
        if value > max {
            return Err(Error::Value(format!(
                "{name} must be in 0..{max}, not {value}"
            )));
        }
    }
    Ok(())
}

/// Python `date.toordinal()`: 0001-01-01 is day 1.
pub(crate) fn ordinal(year: i32, month: u32, day: u32) -> i64 {
    const BEFORE: [i64; 13] = [0, 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
    let y1 = i64::from(year) - 1;
    let leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0;
    let mut days = y1 * 365 + y1.div_euclid(4) - y1.div_euclid(100) + y1.div_euclid(400);
    days += BEFORE[month as usize];
    if month > 2 && leap {
        days += 1;
    }
    days + i64::from(day)
}

pub(crate) enum DateKind {
    DateTime,
    Date,
    Time,
    TimeDelta,
}

/// `utility._datetime_to_excel_datetime` for a value already split into
/// `timedelta`-normalised `days`, `seconds`, `microseconds` from the epoch.
pub(crate) fn excel_serial(
    kind: DateKind,
    days: i64,
    seconds: i64,
    microseconds: i64,
    is_1900_01_01: bool,
    date_1904: bool,
) -> f64 {
    let mut t = days as f64 + (seconds as f64 + microseconds as f64 / 1e6) / 86400.0;
    if matches!(kind, DateKind::DateTime) && is_1900_01_01 {
        t -= 1.0;
    }
    if !date_1904 && !matches!(kind, DateKind::TimeDelta) && t > 59.0 {
        t += 1.0;
    }
    t
}

pub(crate) fn epoch_ordinal(date_1904: bool) -> i64 {
    if date_1904 {
        ordinal(1904, 1, 1)
    } else {
        ordinal(1899, 12, 31)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn g16(v: f64) -> String {
        let mut s = String::new();
        push_g16(&mut s, v);
        s
    }

    /// Bit patterns and Python 3.14 `f"{v:.16G}"` output.
    const VECTORS: &[(u64, &str)] = &[
        (0x0000000000000000, "0"),
        (0x8000000000000000, "-0"),
        (0x3ff8000000000000, "1.5"),
        (0x4000000000000000, "2"),
        (0x40e5670000000000, "43832"),
        (0x3fb999999999999a, "0.1"),
        (0x3fd5555555555555, "0.3333333333333333"),
        (0x3fe5555555555555, "0.6666666666666666"),
        (0x4341c37937e08000, "1E+16"),
        (0x430c6bf526340000, "1000000000000000"),
        (0x4341c37937e07fff, "9999999999999998"),
        (0x3ee4f8b588e368f1, "1E-05"),
        (0x3f1a36e2eb1c432d, "0.0001"),
        (0x3f202c9dedbc309d, "0.0001234"),
        (0x437b69b4ba630f35, "1.234567890123457E+17"),
        (0x7e37e43c8800759c, "1E+300"),
        (0x81a56e1fc2f8f359, "-1E-300"),
        (0x0000000000000001, "4.940656458412465E-324"),
        (0x7fefffffffffffff, "1.797693134862316E+308"),
        (0x3ff0000000000001, "1"),
        (0x40e566f0aaaaaaab, "43831.52083333334"),
        (0x4132d687e3df2180, "1234567.890123457"),
        (0xc045000000000000, "-42"),
        (0x444b1ae4d6e2ef50, "1E+21"),
        (0x3f1a36e2eb1c432c, "9.999999999999999E-05"),
        (0x4376345785d8a000, "1E+17"),
        (0x3fd3333333333334, "0.3"),
        (0x3e7ad7f29abcaf48, "1E-07"),
        (0xf2a74de452e6b438, "-1.989032661366619E+244"),
        (0xc1254f7b4de6bc41, "-698301.6521509961"),
        (0x0c5c7fd0a6a3a450, "3.980498358697587E-249"),
        (0x40cd0bbbb24d45c0, "14871.4663788405"),
        (0x3d9c172411e20b8f, "6.387016158513563E-12"),
        (0x4123f3107faa06d8, "653704.249344076"),
        (0x95e60af593bd04cf, "-3.51527970626667E-203"),
        (0x3898d190f9ebdacc, "4.66786331818121E-36"),
        (0x4101d41f0b604c58, "146051.880554768"),
        (0x3ff0000800000000, "1.000007629394531"),
        (0x3ef8000000000000, "2.288818359375E-05"),
        (0x3cb8000000000000, "3.33066907387547E-16"),
        // exact ties at the 17th digit: Python rounds half to even
        (0x3ee5000000000000, "1.001358032226562E-05"),
        (0x3ee7000000000000, "1.096725463867188E-05"),
        (0x3ee9000000000000, "1.192092895507812E-05"),
        (0x3eeb000000000000, "1.287460327148438E-05"),
        (0x3eed000000000000, "1.382827758789062E-05"),
        (0x3eef000000000000, "1.478195190429688E-05"),
        (0x3eb4000000000000, "1.192092895507812E-06"),
        (0x3ebc000000000000, "1.668930053710938E-06"),
        (0x3ec2000000000000, "2.145767211914062E-06"),
        (0x3ec6000000000000, "2.622604370117188E-06"),
    ];

    #[test]
    fn g16_matches_python() {
        for &(bits, want) in VECTORS {
            assert_eq!(g16(f64::from_bits(bits)), want, "bits {bits:#018x}");
        }
    }

    /// Python 3.14 `f"{Decimal(s):.16G}"` for each input.
    #[test]
    fn decimal_g16_matches_python() {
        let cases: &[(bool, &str, i64, &str)] = &[
            (false, "10000", -2, "100.00"),
            (false, "1", 2, "1E+2"),
            (true, "0", -1, "-0.0"),
            (false, "123456789012345678901", -20, "1.234567890123457"),
            (false, "0", -10, "0E-10"),
            (false, "110", -2, "1.10"),
            (false, "250", -2, "2.50"),
            (
                false,
                "1000000000000000055511151231257827",
                -34,
                "0.1000000000000000",
            ),
            (false, "99999999999999995", -1, "1.000000000000000E+16"),
            (false, "99999999999999985", -1, "9999999999999998"),
            (false, "1", -5, "0.00001"),
            (false, "1", -6, "0.000001"),
            (false, "123456789012345678", 0, "1.234567890123457E+17"),
            (false, "1", 400, "1E+400"),
            (true, "1", -400, "-1E-400"),
            (false, "12345678901234565", 0, "1.234567890123456E+16"),
            (false, "12345678901234575", 0, "1.234567890123458E+16"),
            (false, "12345", -10, "0.0000012345"),
            (false, "1", -7, "1E-7"),
            (false, "5", 15, "5E+15"),
            (true, "125", -4, "-0.0125"),
        ];
        for &(neg, digits, exp, want) in cases {
            assert_eq!(decimal_g16(neg, digits, exp), want, "{digits}E{exp}");
        }
        assert!(decimal_overflows("1", 400));
        assert!(!decimal_overflows("1", -400));
    }

    #[test]
    fn invalid_dates_raise_like_python() {
        let msg = |r: Result<()>| r.unwrap_err().to_string();
        assert_eq!(
            msg(check_date(2020, 13, 1)),
            "month must be in 1..12, not 13"
        );
        assert_eq!(
            msg(check_date(2020, 2, 30)),
            "day 30 must be in range 1..29 for month 2 in year 2020"
        );
        assert_eq!(msg(check_date(0, 1, 1)), "year must be in 1..9999, not 0");
        assert_eq!(
            msg(check_time(24, 0, 0, 0)),
            "hour must be in 0..23, not 24"
        );
        assert_eq!(
            msg(check_time(0, 0, 0, 1_000_000)),
            "microsecond must be in 0..999999, not 1000000"
        );
        assert!(check_date(2000, 2, 29).is_ok() && check_date(1900, 2, 28).is_ok());
        assert!(check_date(1900, 2, 29).is_err());
    }

    #[test]
    fn ordinal_matches_python() {
        assert_eq!(ordinal(1, 1, 1), 1);
        assert_eq!(ordinal(1899, 12, 31), 693_595);
        assert_eq!(ordinal(1900, 3, 1), 693_655);
        assert_eq!(ordinal(2000, 2, 29), 730_179);
        assert_eq!(ordinal(9999, 12, 31), 3_652_059);
    }
}
