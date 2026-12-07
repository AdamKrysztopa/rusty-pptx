use super::util::*;
use crate::image::fp::{Fail, Fp, R, be32, idx};
use crate::image::{Opened, RawDpi};

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    if fp.read(4) != b"qoif" {
        return Err(Fail::Skip);
    }
    let size = (
        i128::from(be32(fp.read(4), 0)?),
        i128::from(be32(fp.read(4), 0)?),
    );
    idx(fp.read(1), 0)?;
    opened("QOI", size, RawDpi::Missing)
}
