use super::util::*;
use crate::image::fp::{Fail, Fp, R, idx, le16};
use crate::image::{Opened, RawDpi};

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let s = fp.read(18);
    let (colormaptype, imagetype, depth, flags) =
        (idx(s, 1)?, idx(s, 2)?, idx(s, 16)?, idx(s, 17)?);
    idx(s, 0)?;
    let size = (i128::from(le16(s, 12)?), i128::from(le16(s, 14)?));
    if colormaptype > 1 || size.0 <= 0 || size.1 <= 0 || ![1, 8, 16, 24, 32].contains(&depth) {
        return Err(Fail::Skip);
    }
    if !matches!(imagetype, 1 | 2 | 3 | 9 | 10 | 11) {
        return Err(Fail::Skip);
    }
    if !matches!(flags & 0x30, 0 | 0x10 | 0x20 | 0x30) {
        return Err(Fail::Skip);
    }
    if colormaptype != 0 {
        idx(s, 7)?;
        if !matches!(s[7], 16 | 24 | 32) {
            return Err(Fail::Skip);
        }
    }
    opened("TGA", size, RawDpi::Missing)
}
