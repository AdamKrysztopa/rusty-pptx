use super::util::opened;
use crate::image::Opened;
use crate::image::RawDpi;
use crate::image::fp::{Fail, Fp, R, idx, le32};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"BLP1") || prefix.starts_with(b"BLP2")
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let magic = fp.read(4);
    if !accept(magic) {
        return Err(Fail::Skip);
    }
    le32(fp.read(4), 0)?;
    if magic == b"BLP1" {
        le32(fp.read(4), 0)?;
    } else {
        for _ in 0..3 {
            idx(fp.read(1), 0)?;
        }
        fp.seek_cur(1);
    }
    let dims = fp.read(8);
    let size = (i128::from(le32(dims, 0)?), i128::from(le32(dims, 4)?));
    if magic == b"BLP1" {
        le32(fp.read(4), 0)?;
    }
    opened("BLP", size, RawDpi::Missing)
}
