use super::util::*;
use crate::image::fp::{Fail, Fp, R, idx, le16, le32};
use crate::image::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.len() >= 2 && prefix[0] == 10 && [0, 2, 3, 5].contains(&prefix[1])
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let s = Fp::new(data).read(68);
    if !accept(s) {
        return Err(Fail::Skip);
    }
    let bbox = (
        i128::from(le16(s, 4)?),
        i128::from(le16(s, 6)?),
        i128::from(le16(s, 8)?) + 1,
        i128::from(le16(s, 10)?) + 1,
    );
    if bbox.2 <= bbox.0 || bbox.3 <= bbox.1 {
        return Err(Fail::Skip);
    }
    let (version, bits, planes) = (s[1], idx(s, 3)?, idx(s, 65)?);
    le16(s, 66)?;
    let dpi = RawDpi::ints(i128::from(le16(s, 12)?), i128::from(le16(s, 14)?));
    let known = (bits == 1 && matches!(planes, 1 | 2 | 4))
        || (version == 5 && bits == 8 && matches!(planes, 1 | 3));
    if !known {
        return Err(Fail::raise("OSError", "unknown PCX mode"));
    }
    opened("PCX", (bbox.2 - bbox.0, bbox.3 - bbox.1), dpi)
}

pub(crate) fn dcx_accept(prefix: &[u8]) -> bool {
    prefix.len() >= 4 && le32(prefix, 0).is_ok_and(|v| v == 0x3ADE_68B1)
}

pub(crate) fn dcx_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    if !dcx_accept(fp.read(4)) {
        return Err(Fail::Skip);
    }
    let mut first = None;
    for _ in 0..1024 {
        let offset = le32(fp.read(4), 0)?;
        if offset == 0 {
            break;
        }
        first.get_or_insert(offset);
    }
    let offset = usize::try_from(first.ok_or(Fail::Skip)?).unwrap_or(usize::MAX);
    let rest = data.get(offset..).unwrap_or(&[]);
    let pcx = open(rest)?.named("DCX");
    let warn = crate::image::fp::bomb_check(pcx.size, None, false)?;
    Ok(pcx.with_warning(warn))
}
