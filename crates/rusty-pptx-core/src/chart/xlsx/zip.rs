//! The ZIP container Python's `zipfile` writes for XlsxWriter's in-memory workbooks:
//! deflated members, 1980-01-01 00:00 timestamps, Unix "made by" 2.0, mode 0o600, no
//! data descriptors, no ZIP64.

use std::cell::RefCell;

use flate2::{Compress, Compression, Crc, FlushCompress, Status};

use crate::error::{Error, Result};

/// `zipfile.ZIP64_LIMIT`; XlsxWriter opens its ZipFile with `allowZip64=False`.
const ZIP64_LIMIT: u64 = (1 << 31) - 1;

/// `xlsxwriter.exceptions.FileSizeError`, which `Workbook.close()` raises when
/// `zipfile` reports `LargeZipFile`.
#[derive(Debug)]
pub struct FileSizeError;

impl std::fmt::Display for FileSizeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Filesize would require ZIP64 extensions. Use workbook.use_zip64().")
    }
}

impl std::error::Error for FileSizeError {}

fn too_large() -> Error {
    Error::External(Box::new(FileSizeError))
}

fn fits(n: usize) -> Result<u32> {
    if n as u64 > ZIP64_LIMIT {
        return Err(too_large());
    }
    Ok(n as u32)
}

#[derive(Clone)]
pub(crate) struct Member {
    pub crc: u32,
    pub size: u32,
    pub deflated: Vec<u8>,
}

/// zlib-rs on the 4 x 12 chart workbook (2.9 KB sheet, 0.5 KB strings, 0.9 KB styles):
/// level 1 takes 18 us for the three members, levels 2-9 take 40-45 us for 25% smaller
/// output, so per-workbook members use level 1 and the cached static ones level 6.
#[derive(Clone, Copy)]
pub(crate) enum Level {
    Fast,
    Small,
}

thread_local! {
    static FAST: RefCell<Compress> = RefCell::new(Compress::new(Compression::new(1), false));
    static SMALL: RefCell<Compress> = RefCell::new(Compress::new(Compression::new(6), false));
}

pub(crate) fn deflate(data: &[u8], level: Level) -> Result<Member> {
    // zipfile.ZipFile._open_to_write: `zinfo.file_size * 1.05 > ZIP64_LIMIT`
    if data.len() as f64 * 1.05 > ZIP64_LIMIT as f64 {
        return Err(too_large());
    }
    let mut crc = Crc::new();
    crc.update(data);
    let mut out = Vec::with_capacity(data.len() / 2 + 64);
    let key = match level {
        Level::Fast => &FAST,
        Level::Small => &SMALL,
    };
    key.with(|cell| -> Result<()> {
        let mut z = cell.borrow_mut();
        z.reset();
        loop {
            let consumed = z.total_in() as usize;
            if out.len() == out.capacity() {
                out.reserve(out.capacity().max(64));
            }
            match z
                .compress_vec(&data[consumed..], &mut out, FlushCompress::Finish)
                .map_err(|e| Error::Io(std::io::Error::other(e)))?
            {
                Status::StreamEnd => return Ok(()),
                Status::Ok | Status::BufError => {}
            }
        }
    })?;
    Ok(Member {
        crc: crc.sum(),
        size: fits(data.len())?,
        deflated: out,
    })
}

const DOS_TIME: u16 = 0;
const DOS_DATE: u16 = (1 << 5) | 1;
const VERSION: u16 = 20;
const MADE_BY: u16 = (3 << 8) | VERSION;
const EXTERNAL_ATTR: u32 = 0o600 << 16;

fn u16le(out: &mut Vec<u8>, v: u16) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn u32le(out: &mut Vec<u8>, v: u32) {
    out.extend_from_slice(&v.to_le_bytes());
}

pub(crate) fn write_zip(members: &[(&str, &Member)]) -> Result<Vec<u8>> {
    let total: usize = members
        .iter()
        .map(|(n, m)| 76 + 2 * n.len() + m.deflated.len())
        .sum();
    let mut out = Vec::with_capacity(total + 22);
    let mut offsets = Vec::with_capacity(members.len());
    for (name, m) in members {
        offsets.push(fits(out.len())?);
        u32le(&mut out, 0x0403_4b50);
        u16le(&mut out, VERSION);
        u16le(&mut out, 0);
        u16le(&mut out, 8);
        u16le(&mut out, DOS_TIME);
        u16le(&mut out, DOS_DATE);
        u32le(&mut out, m.crc);
        u32le(&mut out, fits(m.deflated.len())?);
        u32le(&mut out, m.size);
        u16le(&mut out, name.len() as u16);
        u16le(&mut out, 0);
        out.extend_from_slice(name.as_bytes());
        out.extend_from_slice(&m.deflated);
    }
    let cd_start = fits(out.len())?;
    for ((name, m), offset) in members.iter().zip(&offsets) {
        u32le(&mut out, 0x0201_4b50);
        u16le(&mut out, MADE_BY);
        u16le(&mut out, VERSION);
        u16le(&mut out, 0);
        u16le(&mut out, 8);
        u16le(&mut out, DOS_TIME);
        u16le(&mut out, DOS_DATE);
        u32le(&mut out, m.crc);
        u32le(&mut out, fits(m.deflated.len())?);
        u32le(&mut out, m.size);
        u16le(&mut out, name.len() as u16);
        u16le(&mut out, 0);
        u16le(&mut out, 0);
        u16le(&mut out, 0);
        u16le(&mut out, 0);
        u32le(&mut out, EXTERNAL_ATTR);
        u32le(&mut out, *offset);
        out.extend_from_slice(name.as_bytes());
    }
    let cd_len = fits(out.len() - cd_start as usize)?;
    u32le(&mut out, 0x0605_4b50);
    u16le(&mut out, 0);
    u16le(&mut out, 0);
    u16le(&mut out, members.len() as u16);
    u16le(&mut out, members.len() as u16);
    u32le(&mut out, cd_len);
    u32le(&mut out, cd_start);
    u16le(&mut out, 0);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn past_zip64_limit_is_file_size_error() {
        assert_eq!(fits(ZIP64_LIMIT as usize).unwrap(), ZIP64_LIMIT as u32);
        match fits(ZIP64_LIMIT as usize + 1) {
            Err(Error::External(e)) => assert_eq!(
                e.to_string(),
                "Filesize would require ZIP64 extensions. Use workbook.use_zip64()."
            ),
            other => panic!("{other:?}"),
        }
    }
}
