use super::util::*;
use crate::image::fp::{Fail, Fp, R, be16, be32, idx};
use crate::image::{Opened, RawDpi};

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let s = fp.read(26);
    if !s.starts_with(b"8BPS") || be16(s, 4)? != 1 {
        return Err(Fail::Skip);
    }
    let (bits, psd_channels, mode) = (be16(s, 22)?, be16(s, 12)?, be16(s, 24)?);
    let (name, mut channels) = match (mode, bits) {
        (0, 1) => ("1", 1),
        (0, 8) | (1, 8) | (7, 8) | (8, 8) => ("L", 1),
        (2, 8) => ("P", 1),
        (3, 8) => ("RGB", 3),
        (4, 8) => ("CMYK", 4),
        (9, 8) => ("LAB", 3),
        _ => return Err(Fail::Skip),
    };
    if channels > psd_channels {
        return Err(Fail::raise("OSError", "not enough channels"));
    }
    if name == "RGB" && psd_channels == 4 {
        channels = 4;
    }
    let size = (i128::from(be32(s, 18)?), i128::from(be32(s, 14)?));
    let n = be32(fp.read(4), 0)?;
    fp.read(n as usize);
    let n = be32(fp.read(4), 0)?;
    if n != 0 {
        let end = fp.tell() + n as usize;
        while fp.tell() < end {
            fp.read(4);
            be16(fp.read(2), 0)?;
            let name_len = idx(fp.read(1), 0)?;
            let name = fp.read(usize::from(name_len));
            if name.len() & 1 == 0 {
                fp.read(1);
            }
            let len = be32(fp.read(4), 0)?;
            if fp.read(len as usize).len() & 1 != 0 {
                fp.read(1);
            }
        }
    }
    let n = be32(fp.read(4), 0)?;
    if n != 0 {
        let end = fp.tell() + n as usize;
        be32(fp.read(4), 0)?;
        fp.seek(end);
    }
    let compression = be16(fp.read(2), 0)?;
    if compression == 1 {
        fp.safe_read(i128::from(channels) * size.1 * 2)?;
    }
    opened("PSD", size, RawDpi::Missing)
}
