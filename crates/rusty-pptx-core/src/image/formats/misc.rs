use super::util::*;
use crate::image::fp::{Fail, Fp, R, be32, idx, le16, le32};
use crate::image::{Opened, RawDpi};

pub(crate) fn fli_accept(prefix: &[u8]) -> bool {
    prefix.len() >= 16
        && le16(prefix, 4).is_ok_and(|v| v == 0xAF11 || v == 0xAF12)
        && le16(prefix, 14).is_ok_and(|v| v == 0 || v == 3)
}

fn fli_palette(fp: &mut Fp, shift: u32) -> R<()> {
    let mut i = 0usize;
    for _ in 0..le16(fp.read(2), 0)? {
        let s = fp.read(2);
        i += usize::from(idx(s, 0)?);
        let mut n = usize::from(idx(s, 1)?);
        if n == 0 {
            n = 256;
        }
        if i + n > 256 {
            return Err(Fail::raise("ValueError", "too much palette data"));
        }
        let s = fp.read(n * 3);
        for c in (0..s.len()).step_by(3) {
            let r = u32::from(s[c]) << shift;
            let g = u32::from(idx(s, c + 1)?) << shift;
            let b = u32::from(idx(s, c + 2)?) << shift;
            if r > 255 || g > 255 || b > 255 {
                return Err(Fail::raise("ValueError", "palette data out of range"));
            }
            i += 1;
        }
    }
    Ok(())
}

pub(crate) fn fli_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let s = fp.read(128);
    if !(fli_accept(s)
        && s.get(20..22) == Some(b"\0\0")
        && s.get(42..80).is_some_and(|b| b.iter().all(|&x| x == 0))
        && s.get(88..)
            .is_some_and(|b| b.len() == 40 && b.iter().all(|&x| x == 0)))
    {
        return Err(Fail::Skip);
    }
    if le16(s, 6)? == 0 {
        return Err(Fail::Skip);
    }
    let size = (i128::from(le16(s, 8)?), i128::from(le16(s, 10)?));
    le32(s, 16)?;
    let mut s = fp.read(16);
    if le16(s, 4)? == 0xF100 {
        fp.seek(128 + le32(s, 0)? as usize);
        s = fp.read(16);
    }
    if le16(s, 4)? == 0xF1FA {
        let mut chunk_size: Option<u32> = None;
        for _ in 0..le16(s, 6)? {
            if let Some(c) = chunk_size {
                fp.seek_cur(i128::from(c) - 6);
            }
            let h = fp.read(6);
            let chunk_type = le16(h, 4)?;
            if chunk_type == 4 || chunk_type == 11 {
                fli_palette(&mut fp, if chunk_type == 11 { 2 } else { 0 })?;
                break;
            }
            let c = le32(h, 0)?;
            chunk_size = Some(c);
            if c == 0 {
                break;
            }
        }
    }
    opened("FLI", size, RawDpi::Missing)
}

pub(crate) fn mcidas_open(data: &[u8]) -> R<Opened> {
    let s = Fp::new(data).read(256);
    if !s.starts_with(b"\0\0\0\0\0\0\0\x04") || s.len() != 256 {
        return Err(Fail::Skip);
    }
    let word = |i: usize| be32(s, i * 4).map(|v| v as i32);
    if !matches!(word(10)?, 1 | 2 | 4) {
        return Err(Fail::Skip);
    }
    opened(
        "MCIDAS",
        (i128::from(word(9)?), i128::from(word(8)?)),
        RawDpi::Missing,
    )
}

pub(crate) fn pixar_open(data: &[u8]) -> R<Opened> {
    let s = Fp::new(data).read(512);
    if !s.starts_with(b"\x80\xe8\0\0") {
        return Err(Fail::Skip);
    }
    let size = (i128::from(le16(s, 418)?), i128::from(le16(s, 416)?));
    if (le16(s, 424)?, le16(s, 426)?) != (14, 2) {
        return Err(Fail::Skip);
    }
    opened("PIXAR", size, RawDpi::Missing)
}

pub(crate) fn mpeg_open(data: &[u8]) -> R<Opened> {
    let s = Fp::new(data).read(7);
    if s.len() < 7 || !s.starts_with(b"\0\0\x01\xb3") {
        return Err(Fail::Skip);
    }
    let width = (i128::from(s[4]) << 4) | i128::from(s[5] >> 4);
    let height = (i128::from(s[5] & 0xF) << 8) | i128::from(s[6]);
    opened("MPEG", (width, height), RawDpi::Missing)
}

pub(crate) fn ftex_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    if fp.read(4) != b"FTEX" {
        return Err(Fail::Skip);
    }
    let int = |fp: &mut Fp| le32(fp.read(4), 0).map(|v| v as i32);
    int(&mut fp)?;
    let size = (i128::from(int(&mut fp)?), i128::from(int(&mut fp)?));
    int(&mut fp)?;
    let format_count = int(&mut fp)?;
    if format_count != 1 {
        return Err(Fail::raise(
            "ValueError",
            format!("Unsupported number of texture formats: {format_count}"),
        ));
    }
    let format = int(&mut fp)?;
    let where_ = int(&mut fp)?;
    if where_ < 0 {
        return Err(Fail::raise(
            "ValueError",
            format!("negative seek value {where_}"),
        ));
    }
    fp.seek(usize::try_from(where_).unwrap_or(usize::MAX));
    int(&mut fp)?;
    if format != 0 && format != 1 {
        return Err(Fail::raise(
            "ValueError",
            format!("Invalid texture compression format: {format}"),
        ));
    }
    if size.0.min(size.1) <= 0 {
        return Err(Fail::raise("ValueError", "I/O operation on closed file."));
    }
    opened("FTEX", size, RawDpi::Missing)
}

pub(crate) fn xvthumb_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    if fp.read(6) != b"P7 332" {
        return Err(Fail::Skip);
    }
    fp.readline(None);
    let line = loop {
        let l = fp.readline(None);
        if l.is_empty() {
            return Err(Fail::Skip);
        }
        if l[0] != b'#' {
            break l;
        }
    };
    let parts: Vec<&[u8]> = line
        .split(|b| b" \t\n\r\x0b\x0c".contains(b))
        .filter(|t| !t.is_empty())
        .take(3)
        .collect();
    if parts.len() < 2 {
        return Err(Fail::raise(
            "ValueError",
            format!(
                "not enough values to unpack (expected 2, got {})",
                parts.len()
            ),
        ));
    }
    let w = py_int_or_raise(parts[0])?;
    let h = py_int_or_raise(parts[1])?;
    opened_big("XVThumb", &w, &h, RawDpi::Missing)
}

pub(crate) fn gbr_accept(prefix: &[u8]) -> bool {
    prefix.len() >= 8
        && be32(prefix, 0).is_ok_and(|v| v >= 20)
        && be32(prefix, 4).is_ok_and(|v| v == 1 || v == 2)
}

pub(crate) fn gbr_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let header_size = be32(fp.read(4), 0)?;
    if header_size < 20 {
        return Err(Fail::Skip);
    }
    let version = be32(fp.read(4), 0)?;
    if version != 1 && version != 2 {
        return Err(Fail::Skip);
    }
    let (width, height) = (be32(fp.read(4), 0)?, be32(fp.read(4), 0)?);
    if width == 0 || height == 0 {
        return Err(Fail::Skip);
    }
    let depth = be32(fp.read(4), 0)?;
    if depth != 1 && depth != 4 {
        return Err(Fail::Skip);
    }
    if version == 2 {
        if fp.read(4) != b"GIMP" {
            return Err(Fail::Skip);
        }
        be32(fp.read(4), 0)?;
    }
    let size = (i128::from(width), i128::from(height));
    crate::image::fp::bomb_check(size, None, false)?;
    opened("GBR", size, RawDpi::Missing)
}
