use super::util::*;
use crate::image::fp::{Fail, Fp, R, le16};
use crate::image::{Opened, RawDpi};

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let s = Fp::new(data).read(32);
    if !(s.starts_with(b"DanM") || s.starts_with(b"LinS")) {
        return Err(Fail::Skip);
    }
    let mut checksum = 0u16;
    for i in (0..32).step_by(2) {
        checksum ^= le16(s, i)?;
    }
    if checksum != 0 {
        return Err(Fail::Skip);
    }
    opened(
        "MSP",
        (i128::from(le16(s, 4)?), i128::from(le16(s, 6)?)),
        RawDpi::Missing,
    )
}
