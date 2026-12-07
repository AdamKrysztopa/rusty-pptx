use super::util::opened;
use crate::image::Opened;
use crate::image::RawDpi;
use crate::image::fp::{Fail, Fp, R, be32};

type Entry = ((i128, i128, i128), &'static [&'static [u8; 4]]);

const SIZES: &[Entry] = &[
    ((512, 512, 2), &[b"ic10"]),
    ((512, 512, 1), &[b"ic09"]),
    ((256, 256, 2), &[b"ic14"]),
    ((256, 256, 1), &[b"ic08"]),
    ((128, 128, 2), &[b"ic13"]),
    ((128, 128, 1), &[b"ic07", b"it32", b"t8mk"]),
    ((64, 64, 1), &[b"icp6"]),
    ((32, 32, 2), &[b"ic12"]),
    ((48, 48, 1), &[b"ih32", b"h8mk"]),
    ((32, 32, 1), &[b"icp5", b"il32", b"l8mk"]),
    ((16, 16, 2), &[b"ic11"]),
    ((16, 16, 1), &[b"icp4", b"is32", b"s8mk"]),
];

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"icns")
}

fn next_header<'a>(fp: &mut Fp<'a>) -> R<(&'a [u8], u32)> {
    let h = fp.read(8);
    Ok((h.get(..4).ok_or(Fail::Skip)?, be32(h, 4)?))
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let (sig, filesize) = next_header(&mut fp)?;
    if !accept(sig) {
        return Err(Fail::Skip);
    }
    let mut blocks: Vec<[u8; 4]> = Vec::new();
    let mut i = 8i128;
    while i < i128::from(filesize) {
        let (sig, blocksize) = next_header(&mut fp)?;
        if blocksize == 0 {
            return Err(Fail::Skip);
        }
        i += 8;
        let blocksize = i128::from(blocksize) - 8;
        blocks.push([sig[0], sig[1], sig[2], sig[3]]);
        fp.seek_cur(blocksize);
        i += blocksize;
    }
    let best = SIZES
        .iter()
        .filter(|(_, codes)| codes.iter().any(|c| blocks.contains(c)))
        .map(|(s, _)| *s)
        .max()
        .ok_or(Fail::Skip)?;
    opened("ICNS", (best.0 * best.2, best.1 * best.2), RawDpi::Missing)
}
