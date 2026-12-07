use super::util::*;
use crate::image::fp::{Fail, Fp, R, idx, le16, le32};
use crate::image::{Opened, RawDpi};

pub(crate) fn cur_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let s = fp.read(6);
    if !s.starts_with(b"\0\0\x02\0") {
        return Err(Fail::Skip);
    }
    let mut best: &[u8] = &[];
    for _ in 0..le16(s, 4)? {
        let e = fp.read(16);
        if best.is_empty() || (idx(e, 0)? > best[0] && idx(e, 1)? > idx(best, 1)?) {
            best = e;
        }
    }
    if best.is_empty() {
        return Err(Fail::Skip);
    }
    let header = usize::try_from(le32(best, 12)?).unwrap_or(usize::MAX);
    let bmp = crate::image::bmp::bitmap(&mut fp, "CUR", header)?;
    Ok(Opened::new(
        "CUR",
        (bmp.size.0, bmp.size.1 / 2),
        true,
        bmp.dpi,
    ))
}

pub(crate) fn ico_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let s = fp.read(6);
    if !s.starts_with(b"\0\0\x01\0") {
        return Err(Fail::Skip);
    }
    let mut entries = Vec::new();
    for _ in 0..le16(s, 4)? {
        let e = fp.read(16);
        let width = if idx(e, 0)? == 0 {
            256
        } else {
            i128::from(e[0])
        };
        let height = if idx(e, 1)? == 0 {
            256
        } else {
            i128::from(e[1])
        };
        let nb_color = idx(e, 2)?;
        let bpp = le16(e, 6)?;
        le16(e, 4)?;
        le32(e, 8)?;
        let offset = le32(e, 12)?;
        let depth = if bpp != 0 {
            u32::from(bpp)
        } else if nb_color > 1 {
            f64::from(nb_color).log2().ceil() as u32
        } else {
            256
        };
        let depth = if depth == 0 { 256 } else { depth };
        entries.push((width * height, depth, (width, height), offset));
    }
    entries.sort_by_key(|e| e.1);
    entries.sort_by_key(|e| std::cmp::Reverse(e.0));
    let (_, _, _, offset) = *entries.first().ok_or(Fail::Skip)?;
    let offset = usize::try_from(offset).unwrap_or(usize::MAX);
    let rest = data.get(offset..).unwrap_or(&[]);
    let (size, dib_warn) = if rest.starts_with(b"\x89PNG\r\n\x1a\n") {
        let png = crate::image::png::open(rest)?;
        (png.size, false)
    } else {
        let bmp = crate::image::bmp::bitmap(&mut Fp::new(rest), "DIB", 0)?;
        let warn = crate::image::fp::bomb_check(bmp.size, None, false)?;
        ((bmp.size.0, bmp.size.1 / 2), warn)
    };
    Ok(opened("ICO", size, RawDpi::Missing)?.with_warning(dib_warn))
}
