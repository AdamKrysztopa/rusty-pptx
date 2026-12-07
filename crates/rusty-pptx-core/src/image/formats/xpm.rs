use super::util::{PyInt, bytes_repr, py_int_hex, py_int_or_raise};
use crate::image::fp::{Fail, Fp, R};
use crate::image::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"/* XPM */")
}

/// `rb'"([0-9]*) ([0-9]*) ([0-9]*) ([0-9]*)'` matched at the start of the line.
fn head(line: &[u8]) -> Option<[&[u8]; 4]> {
    let rest = line.strip_prefix(b"\"")?;
    let mut out = [&b""[..]; 4];
    let mut pos = 0;
    for (n, slot) in out.iter_mut().enumerate() {
        let len = rest[pos..]
            .iter()
            .take_while(|b| b.is_ascii_digit())
            .count();
        *slot = &rest[pos..pos + len];
        pos += len;
        if n < 3 {
            if rest.get(pos) != Some(&b' ') {
                return None;
            }
            pos += 1;
        }
    }
    Some(out)
}

fn small(v: PyInt) -> i128 {
    v.saturating()
}

fn cannot_read() -> Fail {
    Fail::raise("ValueError", "cannot read this XPM file")
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    if !accept(fp.read(9)) {
        return Err(Fail::Skip);
    }
    let fields = loop {
        let line = fp.readline(None);
        if line.is_empty() {
            return Err(Fail::Skip);
        }
        if let Some(f) = head(line) {
            break f;
        }
    };
    let w = py_int_or_raise(fields[0])?;
    let h = py_int_or_raise(fields[1])?;
    let palette_length = small(py_int_or_raise(fields[2])?);
    let bpp = small(py_int_or_raise(fields[3])?);
    let mut n = 0;
    while n < palette_length {
        n += 1;
        let line = fp.readline(None);
        let end = line
            .iter()
            .rposition(|b| !b" \t\n\r\x0b\x0c".contains(b))
            .map_or(0, |i| i + 1);
        let line = &line[..end];
        let bpp_us = usize::try_from(bpp).unwrap_or(usize::MAX);
        let from = bpp_us.saturating_add(1).min(line.len());
        let to = line.len().saturating_sub(2).max(from);
        let tokens: Vec<&[u8]> = line[from..to]
            .split(|b| b" \t\n\r\x0b\x0c".contains(b))
            .filter(|t| !t.is_empty())
            .collect();
        let mut found = false;
        let mut i = 0;
        while i < tokens.len() {
            if tokens[i] == b"c" {
                let rgb = *tokens.get(i + 1).ok_or(Fail::Skip)?;
                if rgb == b"None" {
                } else if let Some(hex) = rgb.strip_prefix(b"#") {
                    if py_int_hex(hex).is_none() {
                        return Err(Fail::raise(
                            "ValueError",
                            format!(
                                "invalid literal for int() with base 16: {}",
                                bytes_repr(hex)
                            ),
                        ));
                    }
                } else {
                    return Err(cannot_read());
                }
                found = true;
                break;
            }
            i += 2;
        }
        if !found {
            return Err(cannot_read());
        }
    }
    let huge = (w.is_huge() || h.is_huge()).then(|| (w.digits(), h.digits()));
    Ok(Opened::new(
        "XPM",
        (w.saturating(), h.saturating()),
        true,
        RawDpi::Missing,
    )
    .with_huge(huge))
}
