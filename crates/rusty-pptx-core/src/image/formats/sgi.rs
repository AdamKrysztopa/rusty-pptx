use super::util::*;
use crate::image::fp::{Fail, Fp, R, be16, idx};
use crate::image::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    be16(prefix, 0).is_ok_and(|v| v == 474)
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let s = Fp::new(data).read(512);
    if !accept(s) {
        return Err(Fail::raise("ValueError", "Not an SGI image file"));
    }
    let bpc = idx(s, 3)?;
    let dimension = be16(s, 4)?;
    let (xsize, ysize, zsize) = (be16(s, 6)?, be16(s, 8)?, be16(s, 10)?);
    let ok = matches!(
        (bpc, dimension, zsize),
        (1 | 2, 1 | 2, 1) | (1 | 2, 3, 3 | 4)
    );
    if !ok {
        return Err(Fail::raise("ValueError", "Unsupported SGI image mode"));
    }
    opened(
        "SGI",
        (i128::from(xsize), i128::from(ysize)),
        RawDpi::Missing,
    )
}
