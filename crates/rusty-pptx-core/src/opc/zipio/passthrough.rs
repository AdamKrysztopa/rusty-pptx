//! An ordered ZIP writer that copies the compressed payload of unchanged stored and deflated
//! members and deflates the rest.
//!
//! The caller lists the complete output. Nothing here edits the OPC graph: a changed part
//! name or membership needs the caller to update `[Content_Types].xml` and the `.rels` parts.

use std::io::Write;

use rustc_hash::FxHashSet;

use super::{
    DEFLATED, Data, Deflated, Deflater, Entry, FLAG_COMPRESSED_PATCH, FLAG_DATA_DESCRIPTOR,
    FLAG_ENCRYPTED, FLAG_STRONG_ENCRYPTION, FLAG_UTF_FILENAME, MemberBudget, MemberInfo,
    NAME_SLACK, SIG_FILE, SIZE_FILE_HEADER, STORED, ZIP64_LIMIT, ZipArchive, bad, decode_name,
    end_records, read_full_at, repr_bytes, sanitize, try_central_entry_method,
    try_local_header_method, u16_at, u32_at,
};
use crate::error::{Error, Result};

/// Flag bits 1 and 2 qualify a deflate stream, so a copied member keeps them.
const DEFLATE_OPTION_BITS: u16 = 0x0006;

/// Header flags that must agree between a member's local and central records before its
/// payload is copied: encryption, the deflate options, patching, strong encryption and the
/// name encoding.
const SEMANTIC_FLAGS: u16 = FLAG_ENCRYPTED
    | DEFLATE_OPTION_BITS
    | FLAG_COMPRESSED_PATCH
    | FLAG_STRONG_ENCRYPTION
    | FLAG_UTF_FILENAME;

/// Flags a raw copy cannot carry over: a descriptor after the data, encryption and patching.
const NOT_COPIED_FLAGS: u16 =
    FLAG_DATA_DESCRIPTOR | FLAG_ENCRYPTED | FLAG_COMPRESSED_PATCH | FLAG_STRONG_ENCRYPTION;

const SENTINEL32: u32 = 0xFFFF_FFFF;

/// Bytes read from a file source at a time while copying a payload.
const COPY_CHUNK: usize = 1 << 18;

/// One member of the output, in local-header and central-directory order.
pub enum WriteMember<'a> {
    /// The member at `index` of `archive.entries()`, written under `name`.
    Copy {
        archive: &'a ZipArchive<'a>,
        index: usize,
        name: &'a str,
    },
    /// A member with these final uncompressed bytes.
    Deflate { name: &'a str, bytes: &'a [u8] },
}

impl WriteMember<'_> {
    fn name(&self) -> &str {
        match self {
            WriteMember::Copy { name, .. } | WriteMember::Deflate { name, .. } => name,
        }
    }
}

enum Step<'a> {
    Raw {
        archive: &'a ZipArchive<'a>,
        entry: &'a Entry,
        start: u64,
    },
    Decode {
        archive: &'a ZipArchive<'a>,
        index: usize,
    },
    Deflate {
        bytes: &'a [u8],
    },
}

fn check_name(name: &str) -> Result<()> {
    if sanitize(name) != name {
        return Err(Error::Value(format!(
            "ZIP member name {} would be changed by sanitising",
            crate::py::repr_str(name)
        )));
    }
    if name.len() > usize::from(u16::MAX) {
        return Err(Error::Value(format!(
            "ZIP member name of {} bytes is longer than {}",
            name.len(),
            u16::MAX
        )));
    }
    Ok(())
}

/// Write `members` as a ZIP archive to `output` and return it, flushed.
pub fn write<W: Write>(output: W, members: &[WriteMember<'_>]) -> Result<W> {
    let mut names = FxHashSet::default();
    for member in members {
        let name = member.name();
        check_name(name)?;
        if !names.insert(name) {
            return Err(Error::Value(format!(
                "duplicate ZIP member name {}",
                crate::py::repr_str(name)
            )));
        }
    }
    let mut steps = Vec::with_capacity(members.len());
    for member in members {
        steps.push(match member {
            WriteMember::Copy { archive, index, .. } => {
                let entry = archive.entries.get(*index).ok_or_else(|| {
                    Error::Index(format!(
                        "member index {index} out of range for {} entries",
                        archive.entries.len()
                    ))
                })?;
                match route(archive, entry)? {
                    Some(start) => Step::Raw {
                        archive,
                        entry,
                        start,
                    },
                    None => Step::Decode {
                        archive,
                        index: *index,
                    },
                }
            }
            WriteMember::Deflate { bytes, .. } => Step::Deflate { bytes },
        });
    }

    let mut out = Out::new(output);
    let mut deflater = Deflater::default();
    let mut scratch = Vec::new();
    for (member, step) in members.iter().zip(&steps) {
        let name = member.name();
        match step {
            Step::Raw {
                archive,
                entry,
                start,
            } => {
                let info = MemberInfo {
                    name: name.to_owned(),
                    crc: entry.crc,
                    file_size: entry.file_size,
                    csize: entry.compress_size,
                };
                let flags = if entry.method == DEFLATED {
                    entry.flag_bits & DEFLATE_OPTION_BITS
                } else {
                    0
                };
                let zip64 = info.local_zip64() || entry.compress_size > ZIP64_LIMIT;
                out.begin(&info, flags, entry.method, zip64)?;
                copy_payload(
                    &archive.data,
                    *start,
                    entry.compress_size,
                    &mut out.w,
                    &mut scratch,
                )?;
            }
            Step::Decode { archive, index } => {
                let budget = MemberBudget::new();
                let bytes = archive.read_budgeted(*index, &budget, &mut |_| Ok(()))?;
                let entry = &archive.entries[*index];
                if bytes.len() as u64 != entry.file_size {
                    return Err(bad(format!(
                        "Member {} decoded to {} bytes, the directory says {}",
                        crate::py::repr_str(&entry.name),
                        bytes.len(),
                        entry.file_size
                    )));
                }
                out.deflated(name, &bytes, &mut deflater)?;
            }
            Step::Deflate { bytes } => out.deflated(name, bytes, &mut deflater)?,
        }
    }
    out.finish()
}

/// Where the payload of the member starts if it can be copied as it is, `None` if it has to be
/// decoded and deflated again: a data descriptor, ZIP64 member fields, or a method other than
/// stored and deflated. Local and central records that disagree, and payloads that run past
/// their slot, are errors.
fn route(archive: &ZipArchive<'_>, e: &Entry) -> Result<Option<u64>> {
    if !matches!(e.method, STORED | DEFLATED)
        || e.flag_bits & NOT_COPIED_FLAGS != 0
        || e.zip64_fields
    {
        return Ok(None);
    }
    let data = &archive.data;
    let at = e.header_offset;
    let first = (SIZE_FILE_HEADER + e.orig_name.len() + NAME_SLACK) as i128;
    let window = data
        .slice(at, first)?
        .ok_or_else(|| bad("Truncated file header"))?;
    if window.len() < SIZE_FILE_HEADER {
        return Err(bad("Truncated file header"));
    }
    let h = &window[..SIZE_FILE_HEADER];
    if &h[..4] != SIG_FILE {
        return Err(bad("Bad magic number for file header"));
    }
    let local_flags = u16_at(h, 6);
    let local_method = u16_at(h, 8);
    let local_crc = u32_at(h, 14);
    let local_csize = u32_at(h, 18);
    let local_size = u32_at(h, 22);
    if local_flags & FLAG_DATA_DESCRIPTOR != 0
        || local_csize == SENTINEL32
        || local_size == SENTINEL32
    {
        return Ok(None);
    }
    let name_len = usize::from(u16_at(h, 26));
    let tail = SIZE_FILE_HEADER + name_len + usize::from(u16_at(h, 28));
    let full = if window.len() >= tail {
        window
    } else {
        data.slice(at, tail as i128)?
            .filter(|full| full.len() >= tail)
            .ok_or_else(|| bad("Truncated file header"))?
    };
    let local_name = &full[SIZE_FILE_HEADER..SIZE_FILE_HEADER + name_len];
    if decode_name(local_name, local_flags)? != e.orig_name {
        return Err(bad(format!(
            "File name in directory {} and header {} differ.",
            crate::py::repr_str(&e.orig_name),
            repr_bytes(local_name)
        )));
    }
    if local_method != e.method || (local_flags ^ e.flag_bits) & SEMANTIC_FLAGS != 0 {
        return Err(bad(format!(
            "Local header of {} disagrees with the directory in method or flags",
            crate::py::repr_str(&e.orig_name)
        )));
    }
    if local_crc != e.crc
        || u64::from(local_csize) != e.compress_size
        || u64::from(local_size) != e.file_size
    {
        return Err(bad(format!(
            "Local header of {} disagrees with the directory in CRC or sizes",
            crate::py::repr_str(&e.orig_name)
        )));
    }
    if e.method == STORED && e.compress_size != e.file_size {
        return Err(bad(format!(
            "Stored member {} has different compressed and uncompressed sizes",
            crate::py::repr_str(&e.orig_name)
        )));
    }
    let start = at
        .checked_add(tail as i128)
        .ok_or_else(|| bad("Truncated file header"))?;
    let end = start
        .checked_add(i128::from(e.compress_size))
        .ok_or_else(|| bad("Truncated member data"))?;
    if end > e.end_offset {
        return Err(bad(format!(
            "Overlapped entries: {} (possible zip bomb)",
            crate::py::repr_str(&e.orig_name)
        )));
    }
    Ok(Some(start as u64))
}

fn copy_payload<W: Write>(
    data: &Data<'_>,
    start: u64,
    len: u64,
    out: &mut W,
    scratch: &mut Vec<u8>,
) -> Result<()> {
    match data {
        Data::Mem(bytes) => {
            let range = usize::try_from(start)
                .ok()
                .zip(usize::try_from(start + len).ok())
                .and_then(|(from, to)| bytes.get(from..to))
                .ok_or_else(|| Error::Eof(String::new()))?;
            out.write_all(range)?;
        }
        Data::File { file, .. } => {
            let mut at = start;
            let mut left = len;
            while left > 0 {
                let n = usize::try_from(left).map_or(COPY_CHUNK, |l| l.min(COPY_CHUNK));
                scratch.resize(n, 0);
                if read_full_at(file, at, scratch)? < n {
                    return Err(Error::Eof(String::new()));
                }
                out.write_all(scratch)?;
                at += n as u64;
                left -= n as u64;
            }
        }
    }
    Ok(())
}

/// The output so far: bytes written, the central directory being collected.
struct Out<W: Write> {
    w: W,
    offset: u64,
    central: Vec<u8>,
    count: u64,
}

impl<W: Write> Out<W> {
    fn new(w: W) -> Self {
        Out {
            w,
            offset: 0,
            central: Vec::new(),
            count: 0,
        }
    }

    /// Write the local header of `info`, whose `csize` bytes of payload follow it, and
    /// record its central entry.
    fn begin(&mut self, info: &MemberInfo, flags: u16, method: u16, zip64: bool) -> Result<()> {
        let header = try_local_header_method(
            info,
            flags,
            method,
            info.crc,
            info.csize,
            info.file_size,
            zip64,
        )?;
        let (fixed, extra) = try_central_entry_method(info, flags, method, self.offset)?;
        self.w.write_all(&header)?;
        self.central.extend_from_slice(&fixed);
        self.central.extend_from_slice(info.name.as_bytes());
        self.central.extend_from_slice(&extra);
        self.offset += header.len() as u64 + info.csize;
        self.count += 1;
        Ok(())
    }

    fn deflated(&mut self, name: &str, bytes: &[u8], deflater: &mut Deflater) -> Result<()> {
        let member = Deflated::with_deflater(name, bytes, deflater);
        let info = member.info();
        self.begin(&info, 0, DEFLATED, info.local_zip64())?;
        self.w.write_all(&member.data)?;
        Ok(())
    }

    fn finish(mut self) -> Result<W> {
        let start = self.offset;
        self.w.write_all(&self.central)?;
        let size = self.central.len() as u64;
        let (zip64, end) = end_records(self.count, size, start, start + size);
        for record in zip64.iter().flatten() {
            self.w.write_all(record)?;
        }
        self.w.write_all(&end)?;
        self.w.flush()?;
        Ok(self.w)
    }
}

#[cfg(test)]
mod tests;
