use super::fp::{Fail, Fp, R, le16, le32};
use super::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"BM")
}

pub(crate) fn dib_accept(prefix: &[u8]) -> bool {
    le32(prefix, 0).is_ok_and(|n| matches!(n, 12 | 40 | 52 | 56 | 64 | 108 | 124))
}

fn oserror<T>(msg: impl Into<String>) -> R<T> {
    Err(Fail::raise("OSError", msg))
}

pub(crate) fn open_bmp(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let head = fp.read(14);
    if !accept(head) {
        return Err(Fail::Skip);
    }
    le32(head, 10)?;
    bitmap(&mut fp, "BMP", 0)
}

pub(crate) fn open_dib(data: &[u8]) -> R<Opened> {
    bitmap(&mut Fp::new(data), "DIB", 0)
}

pub(crate) fn bitmap(fp: &mut Fp, format: &'static str, header: usize) -> R<Opened> {
    if header != 0 {
        fp.seek(header);
    }
    let header_size = le32(fp.read(4), 0)?;
    let hd = fp.safe_read(i128::from(header_size) - 4)?;
    let (width, height, bits, compression, colors_hdr, mut dpi);
    dpi = RawDpi::Missing;
    let mut masks = [0u32; 4];
    let padding: u64;
    match header_size {
        12 => {
            width = i128::from(le16(hd, 0)?);
            height = i128::from(le16(hd, 2)?);
            le16(hd, 4)?;
            bits = u32::from(le16(hd, 6)?);
            compression = 0;
            colors_hdr = 0;
            padding = 3;
        }
        40 | 52 | 56 | 64 | 108 | 124 => {
            let y_flip = *hd.get(7).ok_or(Fail::Skip)? == 0xFF;
            width = i128::from(le32(hd, 0)?);
            let h = i128::from(le32(hd, 4)?);
            height = if y_flip { (1_i128 << 32) - h } else { h };
            le16(hd, 8)?;
            bits = u32::from(le16(hd, 10)?);
            compression = le32(hd, 12)?;
            le32(hd, 16)?;
            let ppm = (le32(hd, 20)?, le32(hd, 24)?);
            colors_hdr = le32(hd, 28)?;
            padding = 4;
            let d = (f64::from(ppm.0) / 39.3701, f64::from(ppm.1) / 39.3701);
            if d != (0.0, 0.0) || crate::py::python_minor() < 10 {
                dpi = RawDpi::pair(d.0, d.1);
            }
            if compression == 3 {
                let mut names = 3;
                if hd.len() >= 48 {
                    if hd.len() >= 52 {
                        names = 4;
                    }
                    for (i, m) in masks.iter_mut().enumerate().take(names) {
                        *m = le32(hd, 36 + i * 4)?;
                    }
                } else {
                    for m in masks.iter_mut().take(3) {
                        *m = le32(fp.read(4), 0)?;
                    }
                }
            }
        }
        n => return oserror(format!("Unsupported BMP header type ({n})")),
    }
    let colors = if colors_hdr == 0 {
        1u64 << bits.min(63)
    } else {
        u64::from(colors_hdr)
    };
    let mode_p = matches!(bits, 1 | 4 | 8);
    if !matches!(bits, 1 | 4 | 8 | 16 | 24 | 32) {
        return oserror(format!("Unsupported BMP pixel depth ({bits})"));
    }
    match compression {
        3 => {
            let rgba = (masks[0], masks[1], masks[2], masks[3]);
            let ok = match bits {
                32 => matches!(
                    rgba,
                    (0xFF0000, 0xFF00, 0xFF, 0)
                        | (0xFF000000, 0xFF0000, 0xFF00, 0)
                        | (0xFF000000, 0xFF00, 0xFF, 0)
                        | (0xFF000000, 0xFF0000, 0xFF00, 0xFF)
                        | (0xFF, 0xFF00, 0xFF0000, 0xFF000000)
                        | (0xFF0000, 0xFF00, 0xFF, 0xFF000000)
                        | (0xFF000000, 0xFF00, 0xFF, 0xFF0000)
                        | (0, 0, 0, 0)
                ),
                24 => (masks[0], masks[1], masks[2]) == (0xFF0000, 0xFF00, 0xFF),
                16 => matches!(
                    (masks[0], masks[1], masks[2]),
                    (0xF800, 0x7E0, 0x1F) | (0x7C00, 0x3E0, 0x1F)
                ),
                _ => false,
            };
            if !ok {
                return oserror("Unsupported BMP bitfields layout");
            }
        }
        0..=2 => {}
        n => return oserror(format!("Unsupported BMP compression ({n})")),
    }
    if mode_p {
        if !(0 < colors && colors <= 65536) {
            return oserror(format!("Unsupported BMP Palette size ({colors})"));
        }
        fp.read(usize::try_from(padding * colors).unwrap_or(usize::MAX));
    }
    Ok(Opened::new(format, (width, height), true, dpi))
}
