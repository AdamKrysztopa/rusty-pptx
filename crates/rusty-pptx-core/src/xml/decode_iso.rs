//! The iconv converters that have no `encoding_rs` decoder: the ISO-2022 family, HZ, UTF-7,
//! C99 and Java escapes, EUC-TW, JOHAB and the raw 94x94 sets. Each follows libiconv as lxml's
//! bundled build runs it: what it takes, what it rejects, and what it holds as incomplete at
//! the end of the input. The sets come from `charsets_wide.bin` (`scripts/gen_charsets.py`).

use super::charsets_wide::{BLOB, WIDTHS};
use super::decode::Decoding;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub(crate) enum Set94 {
    Jisx0208,
    Jisx0212,
    Gb2312,
    Ksc5601,
    Cp0208,
    Cp0212,
    IsoIr165,
    Cns1,
    Cns2,
    Cns3,
    Cns4,
    Cns5,
    Cns6,
    Cns7,
    Cns15,
}

const ALL: [Set94; 15] = [
    Set94::Jisx0208,
    Set94::Jisx0212,
    Set94::Gb2312,
    Set94::Ksc5601,
    Set94::Cp0208,
    Set94::Cp0212,
    Set94::IsoIr165,
    Set94::Cns1,
    Set94::Cns2,
    Set94::Cns3,
    Set94::Cns4,
    Set94::Cns5,
    Set94::Cns6,
    Set94::Cns7,
    Set94::Cns15,
];

const fn starts() -> [usize; 16] {
    let mut at = [0; 16];
    let mut i = 0;
    while i < WIDTHS.len() {
        at[i + 1] = at[i] + 94 * 94 * WIDTHS[i];
        i += 1;
    }
    at
}

/// Where each set starts in the blob; the last entry is where JOHAB's table starts.
const STARTS: [usize; 16] = starts();
/// Where JOHAB's table starts in the blob: after the 94x94 sets.
const JOHAB: usize = STARTS[15];
/// Where ISO-8859-7's upper half starts: after JOHAB's 118 leads of 206 trails.
const LATIN7: usize = JOHAB + 118 * 206 * 2;

fn cell(set: Set94, a: u8, b: u8) -> Option<char> {
    if !(0x21..=0x7E).contains(&a) || !(0x21..=0x7E).contains(&b) {
        return None;
    }
    let width = WIDTHS[set as usize];
    let i = STARTS[set as usize] + (usize::from(a - 0x21) * 94 + usize::from(b - 0x21)) * width;
    let code = if width == 2 {
        u32::from(u16::from_le_bytes([BLOB[i], BLOB[i + 1]]))
    } else {
        u32::from_le_bytes([BLOB[i], BLOB[i + 1], BLOB[i + 2], BLOB[i + 3]])
    };
    if code == 0 {
        None
    } else {
        char::from_u32(code)
    }
}

fn fail(text: String, end: usize) -> Decoding {
    Decoding::Failed { text, end }
}

/// ASCII, controls and anything else a one-byte state takes as itself.
fn latin1(c: u8) -> char {
    char::from(c)
}

pub(crate) fn hz(b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let (mut i, mut gb) = (0, false);
    while i < b.len() {
        let c = b[i];
        if c == b'~' {
            let Some(&next) = b.get(i + 1) else {
                return Decoding::Incomplete(out);
            };
            match (gb, next) {
                (false, b'~') => out.push('~'),
                (false, b'{') => gb = true,
                (false, b'\n') => {}
                (true, b'}') => gb = false,
                _ => return fail(out, i + 2),
            }
            i += 2;
        } else if !gb {
            out.push(latin1(c));
            i += 1;
        } else {
            let Some(&d) = b.get(i + 1) else {
                return Decoding::Incomplete(out);
            };
            match cell(Set94::Gb2312, c, d) {
                Some(ch) => out.push(ch),
                None => return fail(out, i + 2),
            }
            i += 2;
        }
    }
    Decoding::Done(out)
}

fn base64(c: u8) -> Option<u32> {
    match c {
        b'A'..=b'Z' => Some(u32::from(c - b'A')),
        b'a'..=b'z' => Some(u32::from(c - b'a') + 26),
        b'0'..=b'9' => Some(u32::from(c - b'0') + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

fn utf7_direct(c: u8) -> bool {
    matches!(c, 9 | 10 | 13) || ((0x20..=0x7D).contains(&c) && c != 0x5C)
}

pub(crate) fn utf7(b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if c != b'+' {
            if !utf7_direct(c) {
                return fail(out, i + 1);
            }
            out.push(latin1(c));
            i += 1;
            continue;
        }
        match b.get(i + 1) {
            None => return Decoding::Incomplete(out),
            Some(b'-') => {
                out.push('+');
                i += 2;
                continue;
            }
            Some(_) => i += 1,
        }
        let (mut bits, mut acc, mut high) = (0u32, 0u32, None::<u32>);
        let mut completed = false;
        loop {
            let Some(&c) = b.get(i) else {
                // libiconv has consumed the last byte once it completed a character with it
                return if completed && high.is_none() {
                    Decoding::Done(out)
                } else {
                    Decoding::Incomplete(out)
                };
            };
            let Some(v) = base64(c) else {
                if bits >= 6 || acc != 0 || high.is_some() {
                    return fail(out, i + 1);
                }
                if c == b'-' {
                    i += 1;
                } else if !utf7_direct(c) {
                    return fail(out, i + 1);
                }
                break;
            };
            acc = (acc << 6) | v;
            bits += 6;
            i += 1;
            completed = false;
            if bits < 16 {
                continue;
            }
            completed = true;
            let unit = (acc >> (bits - 16)) & 0xFFFF;
            bits -= 16;
            acc &= (1 << bits) - 1;
            match high.take() {
                Some(h) if (0xDC00..0xE000).contains(&unit) => {
                    let code = 0x10000 + ((h - 0xD800) << 10) + (unit - 0xDC00);
                    out.extend(char::from_u32(code));
                }
                Some(_) => return fail(out, i),
                None if (0xD800..0xDC00).contains(&unit) => high = Some(unit),
                None if (0xDC00..0xE000).contains(&unit) => out.push('\u{FFFD}'),
                None => out.extend(char::from_u32(unit)),
            }
        }
    }
    Decoding::Done(out)
}

enum Digits {
    Value(u32),
    /// A character that is no digit.
    Bad,
    /// The input ends among the digits.
    More,
}

/// `k` digits of `\u`/`\U`: libiconv takes every ASCII letter as a digit and ORs it in.
fn digits(b: &[u8], at: usize, k: usize) -> Digits {
    let mut value = 0u32;
    for j in 0..k {
        let Some(&c) = b.get(at + j) else {
            return Digits::More;
        };
        let digit = match c {
            b'0'..=b'9' => c - b'0',
            b'A'..=b'Z' => c - b'A' + 10,
            b'a'..=b'z' => c - b'a' + 10,
            _ => return Digits::Bad,
        };
        value = (value << 4) | u32::from(digit);
    }
    Digits::Value(value)
}

pub(crate) fn c99(b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if c == b'\\' {
            let Some(&next) = b.get(i + 1) else {
                return Decoding::Incomplete(out);
            };
            let k = match next {
                b'u' => 4,
                b'U' => 8,
                _ => 0,
            };
            if k > 0 {
                match digits(b, i + 2, k) {
                    Digits::More => return Decoding::Incomplete(out),
                    Digits::Value(code) => {
                        if (code < 0xA0 && !matches!(code, 0x24 | 0x40 | 0x60))
                            || (0xD800..0xE000).contains(&code)
                        {
                            return fail(out, i + 2 + k);
                        }
                        out.push(char::from_u32(code).unwrap_or('\u{FFFD}'));
                        i += 2 + k;
                        continue;
                    }
                    Digits::Bad => {}
                }
            }
        }
        if c >= 0xA0 {
            return fail(out, i + 1);
        }
        out.push(latin1(c));
        i += 1;
    }
    Decoding::Done(out)
}

pub(crate) fn java(b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if c == b'\\' {
            let Some(&next) = b.get(i + 1) else {
                return Decoding::Incomplete(out);
            };
            if next == b'u' {
                match digits(b, i + 2, 4) {
                    Digits::More => return Decoding::Incomplete(out),
                    Digits::Value(code) if (0xD800..0xDC00).contains(&code) => {
                        match java_low_surrogate(b, i + 6) {
                            Err(()) => return Decoding::Incomplete(out),
                            Ok(Some(low)) => {
                                let pair = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
                                out.extend(char::from_u32(pair));
                                i += 12;
                                continue;
                            }
                            Ok(None) => {}
                        }
                    }
                    Digits::Value(code) if (0xDC00..0xE000).contains(&code) => {}
                    Digits::Value(code) => {
                        out.extend(char::from_u32(code));
                        i += 6;
                        continue;
                    }
                    Digits::Bad => {}
                }
            }
        }
        out.push(latin1(c));
        i += 1;
    }
    Decoding::Done(out)
}

/// The `\uDC00`..`\uDFFF` that follows a high surrogate escape at `at`; `Err` when the input
/// ends before that is known.
fn java_low_surrogate(b: &[u8], at: usize) -> Result<Option<u32>, ()> {
    let Some(&first) = b.get(at) else {
        return Err(());
    };
    if first != b'\\' {
        return Ok(None);
    }
    let Some(&second) = b.get(at + 1) else {
        return Err(());
    };
    if second != b'u' {
        return Ok(None);
    }
    match digits(b, at + 2, 4) {
        Digits::More => Err(()),
        Digits::Value(low) if (0xDC00..0xE000).contains(&low) => Ok(Some(low)),
        _ => Ok(None),
    }
}

pub(crate) fn iso2022kr(b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let (mut i, mut designated, mut two_byte) = (0, false, false);
    while i < b.len() {
        let c = b[i];
        match c {
            0x1B => {
                if i + 4 > b.len() {
                    return Decoding::Incomplete(out);
                }
                if &b[i + 1..i + 4] != b"$)C" {
                    return fail(out, i + 4);
                }
                designated = true;
                i += 4;
            }
            0x0E => {
                if !designated {
                    return fail(out, i + 1);
                }
                two_byte = true;
                i += 1;
            }
            0x0F => {
                two_byte = false;
                i += 1;
            }
            _ if !two_byte => {
                if c >= 0x80 {
                    return fail(out, i + 1);
                }
                out.push(latin1(c));
                i += 1;
            }
            _ => {
                let Some(&d) = b.get(i + 1) else {
                    return Decoding::Incomplete(out);
                };
                match cell(Set94::Ksc5601, c, d) {
                    Some(ch) => out.push(ch),
                    None => return fail(out, i + 2),
                }
                i += 2;
            }
        }
    }
    Decoding::Done(out)
}

pub(crate) fn iso2022cn(b: &[u8], ext: bool) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    let (mut so, mut ss2, mut ss3, mut shifted) = (None::<Set94>, false, None::<Set94>, false);
    while i < b.len() {
        let c = b[i];
        match c {
            0x1B => {
                if i + 4 > b.len() {
                    return Decoding::Incomplete(out);
                }
                let (k, t, f) = (b[i + 1], b[i + 2], b[i + 3]);
                match (k, t, f) {
                    (b'$', b')', b'A') => so = Some(Set94::Gb2312),
                    (b'$', b')', b'G') => so = Some(Set94::Cns1),
                    (b'$', b')', b'E') if ext => so = Some(Set94::IsoIr165),
                    (b'$', b'*', b'H') => ss2 = true,
                    (b'$', b'+', b'I'..=b'M') if ext => {
                        ss3 = Some(ALL[Set94::Cns3 as usize + usize::from(f - b'I')]);
                    }
                    (b'N', ..) | (b'O', ..) if k == b'N' || ext => {
                        let set = if k == b'N' {
                            ss2.then_some(Set94::Cns2)
                        } else {
                            ss3
                        };
                        match set.and_then(|s| cell(s, t, f)) {
                            Some(ch) => out.push(ch),
                            None => return fail(out, i + 4),
                        }
                    }
                    _ => return fail(out, i + 4),
                }
                i += 4;
            }
            0x0E => {
                if so.is_none() {
                    return fail(out, i + 1);
                }
                shifted = true;
                i += 1;
            }
            0x0F => {
                shifted = false;
                i += 1;
            }
            _ if !shifted => {
                if c >= 0x80 {
                    return fail(out, i + 1);
                }
                out.push(latin1(c));
                if matches!(c, b'\n' | b'\r') {
                    (so, ss2, ss3) = (None, false, None);
                }
                i += 1;
            }
            _ => {
                let Some(&d) = b.get(i + 1) else {
                    return Decoding::Incomplete(out);
                };
                match so.and_then(|s| cell(s, c, d)) {
                    Some(ch) => out.push(ch),
                    None => return fail(out, i + 2),
                }
                i += 2;
            }
        }
    }
    Decoding::Done(out)
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Jp {
    Jp1,
    Jp2,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    Ascii,
    Roman,
    Katakana,
    Jisx0208,
    Jisx0212,
    Gb2312,
    Ksc5601,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Latin {
    One,
    Seven,
}

fn roman(c: u8) -> char {
    match c {
        0x5C => '\u{A5}',
        0x7E => '\u{203E}',
        _ => latin1(c),
    }
}

fn katakana(c: u8) -> Option<char> {
    (0x21..=0x5F)
        .contains(&c)
        .then(|| char::from_u32(0xFF61 + u32::from(c - 0x21)))
        .flatten()
}

fn latin7(c: u8) -> Option<char> {
    let i = LATIN7 + usize::from(c) * 2;
    match u16::from_le_bytes([BLOB[i], BLOB[i + 1]]) {
        0 => None,
        code => char::from_u32(u32::from(code)),
    }
}

/// ISO-2022-JP and its extensions: `plain` is the original four designations only.
pub(crate) fn iso2022jp(b: &[u8], variant: Option<Jp>) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    let (mut mode, mut g2) = (Mode::Ascii, None::<Latin>);
    let jp1 = variant.is_some();
    let jp2 = variant == Some(Jp::Jp2);
    while i < b.len() {
        let c = b[i];
        if c == 0x1B {
            if i + 3 > b.len() {
                return Decoding::Incomplete(out);
            }
            let (k, f) = (b[i + 1], b[i + 2]);
            if k == b'N' && jp2 {
                let ch = match g2 {
                    _ if f >= 0x80 => None,
                    None => None,
                    Some(Latin::One) => Some(latin1(f | 0x80)),
                    Some(Latin::Seven) => latin7(f),
                };
                let Some(ch) = ch else {
                    return fail(out, i + 3);
                };
                out.push(ch);
                i += 3;
                continue;
            }
            match (k, f) {
                (b'(', b'B') => mode = Mode::Ascii,
                (b'(', b'J') => mode = Mode::Roman,
                (b'$', b'@' | b'B') => mode = Mode::Jisx0208,
                (b'(', b'I') if jp2 => mode = Mode::Katakana,
                (b'$', b'A') if jp2 => mode = Mode::Gb2312,
                (b'.', b'A') if jp2 => g2 = Some(Latin::One),
                (b'.', b'F') if jp2 => g2 = Some(Latin::Seven),
                (b'$', b'(') if jp1 => {
                    if i + 4 > b.len() {
                        return Decoding::Incomplete(out);
                    }
                    match b[i + 3] {
                        b'D' => mode = Mode::Jisx0212,
                        b'C' if jp2 => mode = Mode::Ksc5601,
                        _ => return fail(out, i + 4),
                    }
                    i += 1;
                }
                _ => return fail(out, i + 3),
            }
            i += 3;
            continue;
        }
        let set = match mode {
            Mode::Jisx0208 => Some(Set94::Jisx0208),
            Mode::Jisx0212 => Some(Set94::Jisx0212),
            Mode::Gb2312 => Some(Set94::Gb2312),
            Mode::Ksc5601 => Some(Set94::Ksc5601),
            _ => None,
        };
        if let Some(set) = set {
            let Some(&d) = b.get(i + 1) else {
                return Decoding::Incomplete(out);
            };
            match cell(set, c, d) {
                Some(ch) => out.push(ch),
                None => return fail(out, i + 2),
            }
            i += 2;
            continue;
        }
        if c >= 0x80 {
            return fail(out, i + 1);
        }
        match mode {
            Mode::Roman => out.push(roman(c)),
            Mode::Katakana => match katakana(c) {
                Some(ch) => out.push(ch),
                None => return fail(out, i + 1),
            },
            _ => out.push(latin1(c)),
        }
        if matches!(c, b'\n' | b'\r') {
            g2 = None;
        }
        i += 1;
    }
    Decoding::Done(out)
}

/// CP50221: JIS X 0208 with the NEC and IBM extensions, half-width katakana by `ESC ( I` or
/// SO from JIS X 0201 Roman, and SI back from katakana.
pub(crate) fn cp50221(b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    let mut mode = Mode::Ascii;
    while i < b.len() {
        let c = b[i];
        match c {
            0x1B => {
                if i + 3 > b.len() {
                    return Decoding::Incomplete(out);
                }
                match (b[i + 1], b[i + 2]) {
                    (b'(', b'B') => mode = Mode::Ascii,
                    (b'(', b'J') => mode = Mode::Roman,
                    (b'(', b'I') => mode = Mode::Katakana,
                    (b'$', b'@' | b'B') => mode = Mode::Jisx0208,
                    (b'$', b'(') => {
                        if i + 4 > b.len() {
                            return Decoding::Incomplete(out);
                        }
                        if b[i + 3] != b'D' {
                            return fail(out, i + 4);
                        }
                        mode = Mode::Jisx0212;
                        i += 1;
                    }
                    _ => return fail(out, i + 3),
                }
                i += 3;
            }
            0x0E => {
                if mode == Mode::Roman {
                    mode = Mode::Katakana;
                }
                i += 1;
            }
            0x0F => {
                if mode == Mode::Katakana {
                    mode = Mode::Roman;
                }
                i += 1;
            }
            _ if matches!(mode, Mode::Jisx0208 | Mode::Jisx0212) => {
                let Some(&d) = b.get(i + 1) else {
                    return Decoding::Incomplete(out);
                };
                let set = if mode == Mode::Jisx0208 {
                    Set94::Cp0208
                } else {
                    Set94::Cp0212
                };
                match cell(set, c, d) {
                    Some(ch) => out.push(ch),
                    None => return fail(out, i + 2),
                }
                i += 2;
            }
            _ if c >= 0x80 => return fail(out, i + 1),
            _ => {
                match mode {
                    Mode::Roman => out.push(roman(c)),
                    Mode::Katakana => match katakana(c) {
                        Some(ch) => out.push(ch),
                        None => return fail(out, i + 1),
                    },
                    _ => out.push(latin1(c)),
                }
                i += 1;
            }
        }
    }
    Decoding::Done(out)
}

pub(crate) fn euc_tw(b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if c < 0x80 {
            out.push(latin1(c));
            i += 1;
            continue;
        }
        if !((0xA1..=0xFE).contains(&c) || c == 0x8E) {
            return fail(out, i + 1);
        }
        if i + 1 >= b.len() || (c == 0x8E && i + 3 >= b.len()) {
            return Decoding::Incomplete(out);
        }
        let d = b[i + 1];
        let width = if c == 0x8E { 4 } else { 2 };
        if !(0xA1..=0xFE).contains(&d) {
            return fail(out, i + width);
        }
        let ch = if c == 0x8E {
            let set = match d {
                0xA1..=0xA7 => Some(ALL[Set94::Cns1 as usize + usize::from(d - 0xA1)]),
                0xAF => Some(Set94::Cns15),
                _ => None,
            };
            let (e, f) = (b[i + 2], b[i + 3]);
            match set.filter(|_| e >= 0xA1 && f >= 0xA1) {
                Some(set) => cell(set, e - 0x80, f - 0x80),
                None => None,
            }
        } else {
            cell(Set94::Cns1, c - 0x80, d - 0x80)
        };
        match ch {
            Some(ch) => out.push(ch),
            None => return fail(out, i + width),
        }
        i += width;
    }
    Decoding::Done(out)
}

pub(crate) fn johab(b: &[u8]) -> Decoding {
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if c < 0x80 {
            out.push(if c == 0x5C { '\u{20A9}' } else { latin1(c) });
            i += 1;
            continue;
        }
        if !((0x84..=0xD3).contains(&c) || (0xD9..=0xDE).contains(&c) || (0xE0..=0xF9).contains(&c))
        {
            return fail(out, i + 1);
        }
        let Some(&d) = b.get(i + 1) else {
            return Decoding::Incomplete(out);
        };
        let code = (0x31..=0xFE).contains(&d).then(|| {
            let at = JOHAB + (usize::from(c - 0x84) * 206 + usize::from(d - 0x31)) * 2;
            u32::from(u16::from_le_bytes([BLOB[at], BLOB[at + 1]]))
        });
        match code.filter(|&code| code != 0).and_then(char::from_u32) {
            Some(ch) => out.push(ch),
            None => return fail(out, i + 2),
        }
        i += 2;
    }
    Decoding::Done(out)
}

/// Whether libiconv reads `lead` as the first byte of a pair of the set: its row has data.
fn raw_lead(set: Set94, lead: u8) -> bool {
    (0x21..=0x7E).contains(&lead) && (0x21..=0x7E).any(|d| cell(set, lead, d).is_some())
}

pub(crate) fn raw94(index: u8, b: &[u8]) -> Decoding {
    let set = ALL[usize::from(index)];
    let mut out = String::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if !raw_lead(set, c) {
            return fail(out, i + 1);
        }
        let Some(&d) = b.get(i + 1) else {
            return Decoding::Incomplete(out);
        };
        match cell(set, c, d) {
            Some(ch) => out.push(ch),
            None => return fail(out, i + 2),
        }
        i += 2;
    }
    Decoding::Done(out)
}
