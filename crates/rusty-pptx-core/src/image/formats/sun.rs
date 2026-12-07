use super::util::*;
use crate::image::fp::{Fail, Fp, R, be32};
use crate::image::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    be32(prefix, 0).is_ok_and(|v| v == 0x59A6_6A95)
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let s = Fp::new(data).read(32);
    if !accept(s) {
        return Err(Fail::Skip);
    }
    let size = (i128::from(be32(s, 4)?), i128::from(be32(s, 8)?));
    let (depth, file_type, palette_type, palette_length) =
        (be32(s, 12)?, be32(s, 20)?, be32(s, 24)?, be32(s, 28)?);
    if !matches!(depth, 1 | 4 | 8 | 24 | 32) {
        return Err(Fail::Skip);
    }
    if palette_length != 0 && (palette_length > 1024 || palette_type != 1) {
        return Err(Fail::Skip);
    }
    if !matches!(file_type, 0..=5) {
        return Err(Fail::Skip);
    }
    opened("SUN", size, RawDpi::Missing)
}
