//! AVIF: Pillow hands the bytes to libavif. Only the ISO BMFF box structure and the primary item's
//! `ispe` are checked, so corrupt files are an approximation (DIV-030).

use super::util::opened;
use crate::image::fp::{Fail, R};
use crate::image::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.get(4..8) == Some(b"ftyp")
        && matches!(
            prefix.get(8..12),
            Some(b"avif" | b"avis" | b"mif1" | b"msf1")
        )
}

/// Walk the boxes of `data` the way libavif does: each box must fit, and nothing after the first `meta`
/// box matters (Pillow opens a file with a truncated `mdat`, a fake oversized box or junk after it).
fn boxes(data: &[u8]) -> Option<Vec<([u8; 4], &[u8])>> {
    let mut out: Vec<([u8; 4], &[u8])> = Vec::new();
    let mut pos = 0;
    while pos < data.len() {
        let Some(head) = data.get(pos..pos + 8) else {
            break;
        };
        let mut size = u64::from(u32::from_be_bytes(head[..4].try_into().ok()?));
        let kind: [u8; 4] = head[4..8].try_into().ok()?;
        let mut header = 8;
        if size == 1 {
            size = u64::from_be_bytes(data.get(pos + 8..pos + 16)?.try_into().ok()?);
            header = 16;
        } else if size == 0 {
            size = (data.len() - pos) as u64;
        }
        if size < header as u64 || size > (data.len() - pos) as u64 {
            return None;
        }
        let end = pos.checked_add(usize::try_from(size).ok()?)?;
        out.push((kind, &data[pos + header..end]));
        pos = end;
        if &kind == b"meta" {
            break;
        }
    }
    Some(out)
}

fn find<'a>(list: &[([u8; 4], &'a [u8])], kind: &[u8; 4]) -> Option<&'a [u8]> {
    list.iter().find(|(k, _)| k == kind).map(|(_, b)| *b)
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let top = boxes(data).ok_or(Fail::Skip)?;
    let meta = find(&top, b"meta").ok_or(Fail::Skip)?;
    let children = boxes(meta.get(4..).ok_or(Fail::Skip)?).ok_or(Fail::Skip)?;
    let iprp = find(&children, b"iprp").ok_or(Fail::Skip)?;
    let props = boxes(iprp).ok_or(Fail::Skip)?;
    let ipco = find(&props, b"ipco").ok_or(Fail::Skip)?;
    let ispe = find(&boxes(ipco).ok_or(Fail::Skip)?, b"ispe").ok_or(Fail::Skip)?;
    let dims = ispe.get(4..12).ok_or(Fail::Skip)?;
    let size = (
        i128::from(u32::from_be_bytes(
            dims[..4].try_into().map_err(|_| Fail::Skip)?,
        )),
        i128::from(u32::from_be_bytes(
            dims[4..].try_into().map_err(|_| Fail::Skip)?,
        )),
    );
    opened("AVIF", size, RawDpi::Missing)
}
