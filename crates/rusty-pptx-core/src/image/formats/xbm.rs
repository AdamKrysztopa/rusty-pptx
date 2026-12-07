use super::util::*;
use crate::image::fp::{Fail, Fp, R};
use crate::image::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"#define") || prefix.starts_with(b"\n#define") || prefix.starts_with(b"/*")
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let (mut width, mut height, mut offset) = (None, None, None);
    let mut starting = true;
    let mut in_comment = false;
    loop {
        let line = fp.readline(Some(75));
        if line.is_empty() {
            break;
        }
        let end = line
            .iter()
            .rposition(|b| !b" \t\n\r\x0b\x0c".contains(b))
            .map_or(0, |i| i + 1);
        let line = &line[..end];
        if in_comment {
            if line.ends_with(b"*/") {
                in_comment = false;
            }
            continue;
        }
        if line.starts_with(b"/*") {
            in_comment = !line.ends_with(b"*/");
            continue;
        }
        if starting && line.is_empty() {
            starting = false;
            continue;
        }
        if !line.starts_with(b"#define ") {
            if line.ends_with(b"_bits[] = {") {
                offset = Some(fp.tell());
            }
            break;
        }
        let last = line
            .split(|b| b" \t\n\r\x0b\x0c".contains(b))
            .rfind(|t| !t.is_empty())
            .unwrap_or(&[]);
        let value = py_int_or_raise(last)?;
        let has = |needle: &[u8]| line.windows(needle.len()).any(|w| w == needle);
        if has(b"width ") {
            width = Some(value);
        } else if has(b"height ") {
            height = Some(value);
        }
    }
    match (width, height, offset) {
        (Some(w), Some(h), Some(_)) => opened_big("XBM", &w, &h, RawDpi::Missing),
        _ => Err(Fail::Skip),
    }
}
