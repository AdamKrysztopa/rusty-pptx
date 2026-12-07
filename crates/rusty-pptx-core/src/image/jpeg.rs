use super::fp::{Fail, Fp, R, be16, be32, idx};
use super::tiff::{Ifd, V};
use super::{DpiValue, Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"\xff\xd8\xff")
}

struct State {
    size: (i128, i128),
    mode: bool,
    dpi: Option<RawDpi>,
    exif: Option<Vec<u8>>,
    mp: Option<Vec<u8>>,
    app1: Vec<Vec<u8>>,
    icc: Vec<Vec<u8>>,
}

fn segment<'a>(fp: &mut Fp<'a>) -> R<&'a [u8]> {
    let n = i128::from(be16(fp.read(2), 0)?) - 2;
    fp.safe_read(n)
}

fn app(st: &mut State, fp: &mut Fp, marker: u16) -> R<()> {
    let s = segment(fp)?;
    if marker == 0xFFE0 && s.starts_with(b"JFIF") {
        be16(s, 5)?;
        if let (Some(&unit), Ok(d0), Ok(d1)) = (s.get(7), be16(s, 8), be16(s, 10)) {
            match unit {
                1 => st.dpi = Some(RawDpi::ints(i128::from(d0), i128::from(d1))),
                2 => st.dpi = Some(RawDpi::pair(f64::from(d0) * 2.54, f64::from(d1) * 2.54)),
                _ => {}
            }
        }
    } else if marker == 0xFFE1 && s.starts_with(b"Exif\0\0") {
        match &mut st.exif {
            Some(e) => e.extend_from_slice(&s[6..]),
            None => st.exif = Some(s.to_vec()),
        }
    } else if marker == 0xFFE2 && s.starts_with(b"ICC_PROFILE\0") {
        st.icc.push(s.to_vec());
    } else if marker == 0xFFED && s.starts_with(b"Photoshop 3.0\x00") {
        photoshop(s)?;
    } else if marker == 0xFFEE && s.starts_with(b"Adobe") {
        be16(s, 5)?;
    } else if marker == 0xFFE2 && s.starts_with(b"MPF\0") {
        st.mp = Some(s[4..].to_vec());
    }
    if marker == 0xFFE1 {
        st.app1.push(s.to_vec());
    }
    Ok(())
}

/// The Photoshop resource-block walk: a struct.error ends it quietly, an IndexError does not.
fn photoshop(s: &[u8]) -> R<()> {
    let mut offset = 14usize;
    while s.get(offset..offset + 4) == Some(b"8BIM") {
        offset += 4;
        let Ok(code) = be16(s, offset) else {
            return Ok(());
        };
        offset += 2;
        let name_len = usize::from(idx(s, offset)?);
        offset += 1 + name_len;
        offset += offset & 1;
        let Ok(size) = be32(s, offset) else {
            return Ok(());
        };
        offset += 4;
        let size = size as usize;
        let data = s.get(offset..).unwrap_or(&[]);
        let data = &data[..size.min(data.len())];
        if code == 0x03ED
            && (be32(data, 0).is_err()
                || be16(data, 4).is_err()
                || be32(data, 8).is_err()
                || be16(data, 12).is_err())
        {
            return Ok(());
        }
        offset += size;
        offset += offset & 1;
    }
    Ok(())
}

fn sof(st: &mut State, fp: &mut Fp) -> R<()> {
    let s = segment(fp)?;
    st.size = (i128::from(be16(s, 3)?), i128::from(be16(s, 1)?));
    if idx(s, 0)? != 8 {
        return Err(Fail::Skip);
    }
    st.mode = matches!(idx(s, 5)?, 1 | 3 | 4);
    if !st.mode {
        return Err(Fail::Skip);
    }
    if !st.icc.is_empty() {
        st.icc.sort();
        idx(&st.icc[0], 13)?;
        st.icc.clear();
    }
    let mut i = 6;
    while i < s.len() {
        if s.len() - i < 3 {
            return Err(Fail::Skip);
        }
        i += 3;
    }
    Ok(())
}

fn dqt(fp: &mut Fp) -> R<()> {
    let mut s = segment(fp)?;
    while let Some(&v) = s.first() {
        let precision = if v / 16 == 0 { 1 } else { 2 };
        let len = 1 + precision * 64;
        if s.len() < len {
            return Err(Fail::Skip);
        }
        s = &s[len..];
    }
    Ok(())
}

pub(crate) fn open(buf: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(buf);
    if !accept(fp.read(3)) {
        return Err(Fail::Skip);
    }
    let mut st = State {
        size: (0, 0),
        mode: false,
        dpi: None,
        exif: None,
        mp: None,
        app1: Vec::new(),
        icc: Vec::new(),
    };
    let mut s: Vec<u8> = vec![0xFF];
    while !s.is_empty() {
        if s[0] != 0xFF {
            s = fp.read(1).to_vec();
            continue;
        }
        s.extend_from_slice(fp.read(1));
        if s.len() < 2 {
            break;
        }
        let i = u16::from_be_bytes([s[0], s[1]]);
        if (0xFFC0..=0xFFFE).contains(&i) {
            match i {
                0xFFC0 | 0xFFC1 | 0xFFC2 | 0xFFC3 | 0xFFC5 | 0xFFC6 | 0xFFC7 | 0xFFC9 | 0xFFCA
                | 0xFFCB | 0xFFCD | 0xFFCE | 0xFFCF | 0xFFDE => sof(&mut st, &mut fp)?,
                0xFFC4 | 0xFFCC | 0xFFDA | 0xFFDC | 0xFFDD | 0xFFDF => {
                    segment(&mut fp)?;
                }
                0xFFDB => dqt(&mut fp)?,
                0xFFE0..=0xFFEF => app(&mut st, &mut fp, i)?,
                0xFFFE => {
                    segment(&mut fp)?;
                }
                _ => {}
            }
            if i == 0xFFDA {
                break;
            }
            s = fp.read(1).to_vec();
        } else if i == 0xFFFF {
            s = vec![0xFF];
        } else if i == 0xFF00 {
            s = fp.read(1).to_vec();
        } else {
            return Err(Fail::Skip);
        }
    }
    let dpi = match st.dpi.take() {
        Some(d) => Some(d),
        None => match &st.exif {
            Some(exif) => Some(exif_dpi(exif)?),
            None => None,
        },
    };
    let format = if is_mpo(&st) { "MPO" } else { "JPEG" };
    Ok(Opened::new(
        format,
        st.size,
        st.mode,
        dpi.unwrap_or(RawDpi::Missing),
    ))
}

fn fallback() -> RawDpi {
    RawDpi::ints(72, 72)
}

/// `JpegImageFile._read_dpi_from_exif`; Err only for exceptions it does not catch.
fn exif_dpi(exif: &[u8]) -> R<RawDpi> {
    let mut data = exif;
    for _ in 0..2 {
        if let Some(rest) = data.strip_prefix(b"Exif\0\0") {
            data = rest;
        }
    }
    if data.is_empty() {
        return Ok(fallback());
    }
    let Ok(mut ifd) = Ifd::new(&data[..data.len().min(8)]) else {
        return Ok(fallback());
    };
    ifd.load(data, usize::try_from(ifd.next).unwrap_or(usize::MAX), None);
    let fix = |v: V| match v {
        V::Tuple(mut t) if t.len() == 1 => t.remove(0),
        other => other,
    };
    let (Some(unit), Some(x)) = (ifd.get(0x0128).map(fix), ifd.get(0x011A).map(fix)) else {
        return Ok(fallback());
    };
    let dpi: DpiValue = match x {
        V::Str(s) => {
            let mut chars = s.chars();
            return match chars.next() {
                None => Err(Fail::Skip),
                Some(c) if c.is_ascii_digit() && chars.next().is_none() => Err(Fail::Skip),
                Some(_) => Ok(fallback()),
            };
        }
        V::Bytes(b) => {
            if b.len() < 2 {
                return Err(Fail::Skip);
            }
            if b[1] == 0 {
                return Ok(fallback());
            }
            DpiValue::Float(f64::from(b[0]) / f64::from(b[1]))
        }
        V::Tuple(_) => return Ok(fallback()),
        scalar => scalar.dpi_value(),
    };
    if dpi.float().is_none_or(f64::is_nan) {
        return Ok(fallback());
    }
    let dpi = match dpi.float() {
        Some(f) if unit.eq_int(3) => DpiValue::Float(f * 2.54),
        _ => dpi,
    };
    Ok(RawDpi::Pair(dpi.clone(), dpi))
}

/// `jpeg_factory`'s MPO detection.
fn is_mpo(st: &State) -> bool {
    let Some(mp) = &st.mp else {
        return false;
    };
    let head = &mp[..mp.len().min(8)];
    let big = head.starts_with(b"\x4d\x4d\x00\x2a");
    let Ok(mut ifd) = Ifd::new(head) else {
        return false;
    };
    ifd.load(mp, usize::try_from(ifd.next).unwrap_or(usize::MAX), None);
    let Some(V::Int(quant)) = ifd.get(0xB001) else {
        return false;
    };
    let Some(V::Bytes(raw)) = ifd.get(0xB002) else {
        return false;
    };
    if quant <= 1 {
        return false;
    }
    for n in 0..usize::try_from(quant).unwrap_or(usize::MAX) {
        let Some(e) = raw.get(n * 16..n * 16 + 16) else {
            return false;
        };
        let attr = if big {
            u32::from_be_bytes([e[0], e[1], e[2], e[3]])
        } else {
            u32::from_le_bytes([e[0], e[1], e[2], e[3]])
        };
        if (attr & (7 << 24)) >> 24 != 0 {
            return false;
        }
    }
    !st.app1
        .iter()
        .any(|c| c.windows(16).any(|w| w == b" hdrgm:Version=\""))
}
