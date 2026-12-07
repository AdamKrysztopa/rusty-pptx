use super::fp::{Fail, Fp, R, bomb_check, idx, le16};
use super::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"GIF87a") || prefix.starts_with(b"GIF89a")
}

/// `GifImageFile._is_palette_needed`, including the IndexError of its chained comparison.
fn palette_needed(p: &[u8]) -> R<bool> {
    let mut i = 0;
    while i < p.len() {
        let identity = (i / 3) as u32 == u32::from(p[i]) && {
            let g = idx(p, i + 1)?;
            u32::from(p[i]) == u32::from(g) && g == idx(p, i + 2)?
        };
        if !identity {
            return Ok(true);
        }
        i += 3;
    }
    Ok(false)
}

fn data<'a>(fp: &mut Fp<'a>) -> Option<&'a [u8]> {
    let s = fp.read(1);
    match s.first() {
        Some(&n) if n != 0 => Some(fp.read(usize::from(n))),
        _ => None,
    }
}

pub(crate) fn open(buf: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(buf);
    let s = fp.read(13);
    if !accept(s) {
        return Err(Fail::Skip);
    }
    let mut size = (i128::from(le16(s, 6)?), i128::from(le16(s, 8)?));
    let flags = idx(s, 10)?;
    let bits = (flags & 7) + 1;
    if flags & 128 != 0 {
        idx(s, 11)?;
        let p = fp.read(3 << bits);
        palette_needed(p)?;
    }

    let mut disposal_method = 0u8;
    let mut frame_transparency: Option<u8> = None;
    let mut interlace: Option<bool> = None;
    let mut extent = None;

    let mut s: Vec<u8> = fp.read(1).to_vec();
    if s.is_empty() || s == b";" {
        return Err(Fail::Skip);
    }
    let mut bomb = false;
    loop {
        if s.is_empty() {
            s = fp.read(1).to_vec();
        }
        if s.is_empty() || s == b";" {
            break;
        }
        if s == b"!" {
            let label = fp.read(1).to_vec();
            let mut block = data(&mut fp);
            let l = idx(&label, 0)?;
            if l == 249 && block.is_some() {
                let b = block.unwrap_or(&[]);
                let f = idx(b, 0)?;
                if f & 1 != 0 {
                    frame_transparency = Some(idx(b, 3)?);
                }
                le16(b, 1)?;
                let d = (0b0001_1100 & f) >> 2;
                if d != 0 {
                    disposal_method = d;
                }
            } else if l == 254 {
                while block.is_some_and(|b| !b.is_empty()) {
                    block = data(&mut fp);
                }
                s.clear();
                continue;
            } else if l == 255 && block.is_some() {
                let b = block.unwrap_or(&[]);
                if b.starts_with(b"NETSCAPE2.0") {
                    data(&mut fp);
                }
            }
            while data(&mut fp).is_some_and(|b| !b.is_empty()) {}
        } else if s == b"," {
            let d = fp.read(9);
            let (x0, y0) = (i128::from(le16(d, 0)?), i128::from(le16(d, 2)?));
            let (x1, y1) = (x0 + i128::from(le16(d, 4)?), y0 + i128::from(le16(d, 6)?));
            if x1 > size.0 || y1 > size.1 {
                let grown = (x1.max(size.0), y1.max(size.1));
                bomb |= bomb_check(grown, None, false)?;
                size = grown;
            }
            extent = Some((x0, y0, x1, y1));
            let flags = idx(d, 8)?;
            interlace = Some(flags & 64 != 0);
            if flags & 128 != 0 {
                let bits = (flags & 7) + 1;
                let p = fp.read(3 << bits);
                palette_needed(p)?;
            }
            idx(fp.read(1), 0)?;
            break;
        }
        s.clear();
    }
    if interlace.is_none() {
        return Err(Fail::Skip);
    }
    if let Some((x0, y0, x1, y1)) = extent
        && disposal_method >= 2
        && (disposal_method == 2 || frame_transparency.is_some())
    {
        bomb |= bomb_check((x1 - x0, y1 - y0), None, false)?;
    }
    Ok(Opened::new("GIF", size, true, RawDpi::Missing).with_warning(bomb))
}
