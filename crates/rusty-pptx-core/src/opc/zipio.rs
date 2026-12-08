//! ZIP reading and writing with CPython `zipfile`'s observable behaviour: which archives open,
//! which member reads fail and with what message, member order and header fields on write.
//! Ported from CPython 3.14 `Lib/zipfile/__init__.py`.

use std::borrow::Cow;
use std::fs::File;
use std::io::{Read, Seek as IoSeek, SeekFrom, Write};
use std::sync::atomic::{AtomicUsize, Ordering};

use flate2::{Compress, Compression, Decompress, FlushCompress, FlushDecompress, Status};
use rustc_hash::FxHashMap;

use crate::error::{Error, Result};

pub mod passthrough;

const SIZE_END_CENT_DIR: usize = 22;
const SIZE_CENTRAL_DIR: usize = 46;
const SIZE_FILE_HEADER: usize = 30;
const SIZE_END_CENT_DIR64: usize = 56;
const SIZE_END_CENT_DIR64_LOCATOR: usize = 20;
const ZIP_MAX_COMMENT: usize = (1 << 16) - 1;
pub const ZIP64_LIMIT: u64 = (1 << 31) - 1;
pub const ZIP_FILECOUNT_LIMIT: u64 = (1 << 16) - 1;
const MAX_EXTRACT_VERSION: u8 = 63;

const SIG_END: &[u8; 4] = b"PK\x05\x06";
const SIG_END64: &[u8; 4] = b"PK\x06\x06";
const SIG_END64_LOCATOR: &[u8; 4] = b"PK\x06\x07";
const SIG_CENTRAL: &[u8; 4] = b"PK\x01\x02";
const SIG_FILE: &[u8; 4] = b"PK\x03\x04";

const FLAG_ENCRYPTED: u16 = 0x0001;
const FLAG_COMPRESSED_PATCH: u16 = 0x0020;
const FLAG_STRONG_ENCRYPTION: u16 = 0x0040;
const FLAG_UTF_FILENAME: u16 = 0x0800;

const STORED: u16 = 0;
const DEFLATED: u16 = 8;

const CP437_HIGH: &str = "ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜ¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}";

fn bad(msg: impl Into<String>) -> Error {
    Error::BadZip(msg.into())
}

fn u16_at(b: &[u8], at: usize) -> u16 {
    u16::from_le_bytes([b[at], b[at + 1]])
}

fn u32_at(b: &[u8], at: usize) -> u32 {
    u32::from_le_bytes(b[at..at + 4].try_into().expect("4 bytes"))
}

fn u64_at(b: &[u8], at: usize) -> u64 {
    u64::from_le_bytes(b[at..at + 8].try_into().expect("8 bytes"))
}

fn decode_cp437(b: &[u8]) -> String {
    b.iter()
        .map(|&c| {
            if c < 0x80 {
                c as char
            } else {
                CP437_HIGH
                    .chars()
                    .nth((c - 0x80) as usize)
                    .expect("128 chars")
            }
        })
        .collect()
}

fn decode_utf8(b: &[u8]) -> Result<String> {
    String::from_utf8(b.to_vec()).map_err(|e| {
        let start = e.utf8_error().valid_up_to();
        let (end, reason) = match (e.utf8_error().error_len(), b[start]) {
            (None, _) => (b.len(), "unexpected end of data"),
            (Some(n), 0xC2..=0xF4) => (start + n, "invalid continuation byte"),
            (Some(n), _) => (start + n, "invalid start byte"),
        };
        Error::UnicodeDecode {
            encoding: "utf-8".into(),
            object: b.to_vec(),
            start,
            end,
            reason: reason.into(),
        }
    })
}

fn decode_name(raw: &[u8], flags: u16) -> Result<String> {
    if flags & FLAG_UTF_FILENAME != 0 {
        decode_utf8(raw)
    } else {
        Ok(decode_cp437(raw))
    }
}

/// `zipfile._sanitize_filename`.
fn sanitize(name: &str) -> String {
    let cut = name.find('\0').map_or(name, |i| &name[..i]);
    if cfg!(windows) {
        cut.replace('\\', "/")
    } else {
        cut.to_owned()
    }
}

/// Python `repr()` of a `bytes` value.
fn repr_bytes(b: &[u8]) -> String {
    let quote = if b.contains(&b'\'') && !b.contains(&b'"') {
        '"'
    } else {
        '\''
    };
    let mut s = String::from("b");
    s.push(quote);
    for &c in b {
        match c {
            b'\\' => s.push_str("\\\\"),
            b'\t' => s.push_str("\\t"),
            b'\n' => s.push_str("\\n"),
            b'\r' => s.push_str("\\r"),
            c if c as char == quote => {
                s.push('\\');
                s.push(quote);
            }
            0x20..=0x7e => s.push(c as char),
            c => s.push_str(&format!("\\x{c:02x}")),
        }
    }
    s.push(quote);
    s
}

struct EndRec {
    disk_number: u64,
    disk_start: u64,
    entries_total: u64,
    size: u64,
    offset: u64,
    location: u64,
}

/// The end record, or the `BadZipFile` of a file without one.
fn not_a_zip(found: Result<Option<EndRec>>) -> Result<EndRec> {
    found
        .map_err(|e| match e {
            Error::Io(_) => bad("File is not a zip file"),
            other => other,
        })?
        .ok_or_else(|| bad("File is not a zip file"))
}

/// `_EndRecData`; `Ok(None)` where CPython returns `None`.
fn end_rec_data(data: &[u8]) -> Result<Option<EndRec>> {
    let filesize = data.len();
    if filesize < SIZE_END_CENT_DIR {
        return Ok(None);
    }
    let tail = &data[filesize - SIZE_END_CENT_DIR..];
    if &tail[..4] == SIG_END && tail[20..] == [0, 0] {
        let rec = unpack_end(tail, (filesize - SIZE_END_CENT_DIR) as u64);
        return end_rec_data64(data, filesize - SIZE_END_CENT_DIR, rec).map(Some);
    }
    let max_comment_start = filesize.saturating_sub(ZIP_MAX_COMMENT + SIZE_END_CENT_DIR);
    let window = &data[max_comment_start..];
    let Some(start) = memchr::memmem::rfind(window, SIG_END) else {
        return Ok(None);
    };
    let rec = &window[start..];
    if rec.len() < SIZE_END_CENT_DIR {
        return Ok(None);
    }
    let at = max_comment_start + start;
    let rec = unpack_end(rec, at as u64);
    end_rec_data64(data, at, rec).map(Some)
}

fn unpack_end(b: &[u8], location: u64) -> EndRec {
    EndRec {
        disk_number: u16_at(b, 4) as u64,
        disk_start: u16_at(b, 6) as u64,
        entries_total: u16_at(b, 10) as u64,
        size: u32_at(b, 12) as u64,
        offset: u32_at(b, 16) as u64,
        location,
    }
}

/// `_EndRecData64`.
fn end_rec_data64(data: &[u8], offset: usize, rec: EndRec) -> Result<EndRec> {
    let Some(mut offset) = offset.checked_sub(SIZE_END_CENT_DIR64_LOCATOR) else {
        return Ok(rec);
    };
    let loc = &data[offset..offset + SIZE_END_CENT_DIR64_LOCATOR];
    if &loc[..4] != SIG_END64_LOCATOR {
        return Ok(rec);
    }
    let diskno = u32_at(loc, 4);
    let reloff = u64_at(loc, 8);
    let disks = u32_at(loc, 16);
    if diskno != 0 || disks > 1 {
        return Err(bad("zipfiles that span multiple disks are not supported"));
    }
    let Some(o) = offset.checked_sub(SIZE_END_CENT_DIR64) else {
        return Err(bad("Corrupt zip64 end of central directory locator"));
    };
    offset = o;
    if reloff > offset as u64 {
        return Err(bad("Corrupt zip64 end of central directory locator"));
    }
    let reloff = reloff as usize;
    let mut extrasz = offset - reloff;
    let read = |at: usize| -> Result<&[u8]> {
        data.get(at..at + SIZE_END_CENT_DIR64)
            .ok_or_else(|| Error::Io(std::io::Error::other("Unknown I/O error")))
    };
    let mut rec64 = read(reloff)?;
    if !rec64.starts_with(SIG_END64) && reloff != offset {
        extrasz = 0;
        rec64 = read(offset)?;
    }
    if !rec64.starts_with(SIG_END64) {
        return Err(bad("Zip64 end of central directory record not found"));
    }
    let sz = u64_at(rec64, 4);
    let disk_num = u32_at(rec64, 16) as u64;
    let disk_dir = u32_at(rec64, 20) as u64;
    let dircount2 = u64_at(rec64, 32);
    let dirsize = u64_at(rec64, 40);
    let diroffset = u64_at(rec64, 48);
    if diroffset.checked_add(dirsize) != Some(reloff as u64)
        || sz.checked_add(12) != Some((SIZE_END_CENT_DIR64 + extrasz) as u64)
    {
        return Err(bad("Corrupt zip64 end of central directory record"));
    }
    Ok(EndRec {
        disk_number: disk_num,
        disk_start: disk_dir,
        entries_total: dircount2,
        size: dirsize,
        offset: diroffset,
        location: (offset - extrasz) as u64,
    })
}

/// `zipfile.is_zipfile` on in-memory bytes.
pub fn is_zipfile(data: &[u8], mode: ZipMode) -> bool {
    let Ok(Some(rec)) = end_rec_data(data) else {
        return false;
    };
    if !mode.strict_is_zipfile {
        return true;
    }
    if rec.entries_total == 0 && rec.size == 0 && rec.offset == 0 {
        return true;
    }
    if rec.disk_number != rec.disk_start {
        return false;
    }
    let concat = rec.location as i128 - rec.size as i128 - rec.offset as i128;
    let at = rec.offset as i128 + concat;
    if rec.size < SIZE_CENTRAL_DIR as u64 {
        return false;
    }
    slice_at(data, at, SIZE_CENTRAL_DIR as i128)
        .is_some_and(|cd| cd.len() == SIZE_CENTRAL_DIR && cd.starts_with(SIG_CENTRAL))
}

/// Hard cap on raw archive bytes read from disk when opening a path.
pub const MAX_ARCHIVE_BYTES: usize = 512 << 20;

/// A small descriptor may use a snapshot if it stays unchanged during the member reads.
pub const SMALL_ARCHIVE_BYTES: u64 = 2 << 20;

fn read_exact_at<R: Read + IoSeek>(
    r: &mut R,
    offset: u64,
    buf: &mut [u8],
) -> std::io::Result<bool> {
    r.seek(SeekFrom::Start(offset))?;
    let mut filled = 0;
    while filled < buf.len() {
        let n = r.read(&mut buf[filled..])?;
        if n == 0 {
            return Ok(false);
        }
        filled += n;
    }
    Ok(true)
}

fn end_rec_data64_reader<R: Read + IoSeek>(r: &mut R, offset: u64, rec: EndRec) -> Result<EndRec> {
    let Some(mut offset) = offset.checked_sub(SIZE_END_CENT_DIR64_LOCATOR as u64) else {
        return Ok(rec);
    };
    let mut loc = [0u8; SIZE_END_CENT_DIR64_LOCATOR];
    if !read_exact_at(r, offset, &mut loc)? {
        return Ok(rec);
    }
    if &loc[..4] != SIG_END64_LOCATOR {
        return Ok(rec);
    }
    let diskno = u32_at(&loc, 4);
    let reloff = u64_at(&loc, 8);
    let disks = u32_at(&loc, 16);
    if diskno != 0 || disks > 1 {
        return Err(bad("zipfiles that span multiple disks are not supported"));
    }
    let Some(o) = offset.checked_sub(SIZE_END_CENT_DIR64 as u64) else {
        return Err(bad("Corrupt zip64 end of central directory locator"));
    };
    offset = o;
    if reloff > offset {
        return Err(bad("Corrupt zip64 end of central directory locator"));
    }
    let mut extrasz = offset - reloff;
    let mut rec64 = [0u8; SIZE_END_CENT_DIR64];
    if !read_exact_at(r, reloff, &mut rec64)? {
        return Err(Error::Io(std::io::Error::other("Unknown I/O error")));
    }
    if !rec64.starts_with(SIG_END64) && reloff != offset {
        extrasz = 0;
        if !read_exact_at(r, offset, &mut rec64)? {
            return Err(Error::Io(std::io::Error::other("Unknown I/O error")));
        }
    }
    if !rec64.starts_with(SIG_END64) {
        return Err(bad("Zip64 end of central directory record not found"));
    }
    let sz = u64_at(&rec64, 4);
    let disk_num = u32_at(&rec64, 16) as u64;
    let disk_dir = u32_at(&rec64, 20) as u64;
    let dircount2 = u64_at(&rec64, 32);
    let dirsize = u64_at(&rec64, 40);
    let diroffset = u64_at(&rec64, 48);
    if diroffset.checked_add(dirsize) != Some(reloff)
        || sz.checked_add(12) != (SIZE_END_CENT_DIR64 as u64).checked_add(extrasz)
    {
        return Err(bad("Corrupt zip64 end of central directory record"));
    }
    Ok(EndRec {
        disk_number: disk_num,
        disk_start: disk_dir,
        entries_total: dircount2,
        size: dirsize,
        offset: diroffset,
        location: offset - extrasz,
    })
}

fn end_rec_data_reader<R: Read + IoSeek>(r: &mut R) -> Result<Option<EndRec>> {
    let filesize = r.seek(SeekFrom::End(0))?;
    if filesize < SIZE_END_CENT_DIR as u64 {
        return Ok(None);
    }
    let tail_at = filesize - SIZE_END_CENT_DIR as u64;
    let mut tail = [0u8; SIZE_END_CENT_DIR];
    if !read_exact_at(r, tail_at, &mut tail)? {
        return Ok(None);
    }
    if &tail[..4] == SIG_END && tail[20..] == [0, 0] {
        let rec = unpack_end(&tail, tail_at);
        return end_rec_data64_reader(r, tail_at, rec).map(Some);
    }
    let max_comment_start = filesize.saturating_sub((ZIP_MAX_COMMENT + SIZE_END_CENT_DIR) as u64);
    let win_len = (filesize - max_comment_start) as usize;
    let mut window = Vec::new();
    window
        .try_reserve_exact(win_len)
        .map_err(|_| Error::Memory)?;
    window.resize(win_len, 0);
    r.seek(SeekFrom::Start(max_comment_start))?;
    let mut filled = 0;
    while filled < win_len {
        let n = r.read(&mut window[filled..])?;
        if n == 0 {
            break;
        }
        filled += n;
    }
    window.truncate(filled);
    let Some(start) = memchr::memmem::rfind(&window, SIG_END) else {
        return Ok(None);
    };
    let rec = &window[start..];
    if rec.len() < SIZE_END_CENT_DIR {
        return Ok(None);
    }
    let at = max_comment_start + start as u64;
    let rec = unpack_end(rec, at);
    end_rec_data64_reader(r, at, rec).map(Some)
}

/// Seek-based `zipfile.is_zipfile`: inspects only the EOCD tail (and central-directory header
/// under `strict_is_zipfile`), never reading the full stream.
pub fn is_zipfile_reader<R: Read + IoSeek>(r: &mut R, mode: ZipMode) -> bool {
    let Ok(Some(rec)) = end_rec_data_reader(r) else {
        return false;
    };
    if !mode.strict_is_zipfile {
        return true;
    }
    if rec.entries_total == 0 && rec.size == 0 && rec.offset == 0 {
        return true;
    }
    if rec.disk_number != rec.disk_start {
        return false;
    }
    if rec.size < SIZE_CENTRAL_DIR as u64 {
        return false;
    }
    let at = rec.location as i128 - rec.size as i128;
    let Ok(at) = u64::try_from(at) else {
        return false;
    };
    let mut cd = [0u8; SIZE_CENTRAL_DIR];
    read_exact_at(r, at, &mut cd).is_ok_and(|ok| ok && cd.starts_with(SIG_CENTRAL))
}

/// How the running interpreter's `zipfile` behaves where versions differ, and what kind of
/// file object it reads; the binding detects both.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ZipMode {
    pub overlap: Overlap,
    /// Which of several entries sharing a header offset is bounded by that same offset.
    pub ties: Ties,
    /// `zipfile.ZIP_ZSTANDARD` exists (3.14+): method 93 is read, else refused.
    pub zstd: bool,
    /// `is_zipfile` also checks the first central-directory signature (3.14+).
    pub strict_is_zipfile: bool,
    /// The interpreter handles the Info-ZIP Unicode path extra field (0x7075).
    pub unicode_path: bool,
    pub seek: Seek,
}

impl Default for ZipMode {
    /// CPython 3.13.11 reading a `BytesIO`.
    fn default() -> Self {
        ZipMode {
            overlap: Overlap::WarnShared,
            ties: Ties::EarlierEntry,
            zstd: false,
            strict_is_zipfile: false,
            unicode_path: true,
            seek: Seek::Memory,
        }
    }
}

/// `ZipFile.open`'s check that a member's data stops before the next local header.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Overlap {
    /// No check (older patch releases).
    Unchecked,
    /// Every overlap raises "Overlapped entries".
    Strict,
    /// An entry sharing its successor's header only warns (3.12.10+, 3.13.3+, 3.14).
    WarnShared,
}

/// `_RealGetContents` assigns each entry the next header offset as its end, walking entries
/// from the highest offset down; entries with equal offsets are walked in an order that
/// changed between releases.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ties {
    /// `reversed(sorted(...))`: the later of two equal entries comes first, so the earlier
    /// one ends at their shared offset (3.12.10+, 3.13.3+, 3.14).
    EarlierEntry,
    /// `sorted(..., reverse=True)`: the earlier comes first, so the later one ends there.
    LaterEntry,
}

/// The object `zipfile` seeks in: `io.BytesIO`, or a real file (a path or `open(...)`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Seek {
    Memory,
    File,
}

/// The error `seek(at)` raises on this kind of object, if any.
fn seek_error(seek: Seek, at: i128) -> Result<()> {
    match seek {
        _ if (0..=i64::MAX as i128).contains(&at) => Ok(()),
        Seek::Memory if at < 0 => Err(Error::Value(format!("negative seek value {at}"))),
        Seek::Memory => Err(Error::Overflow(
            "Python int too large to convert to C ssize_t".into(),
        )),
        Seek::File if at < 0 => Err(Error::Io(std::io::Error::from_raw_os_error(EINVAL))),
        Seek::File => Err(Error::Value(
            "cannot fit 'int' into an offset-sized integer".into(),
        )),
    }
}

const EINVAL: i32 = 22;

/// `data[at:at+len]` as a seek-then-read gives it: clipped at the end, `None` before 0.
fn slice_at(data: &[u8], at: i128, len: i128) -> Option<&[u8]> {
    if at < 0 {
        return None;
    }
    let end = (at + len.max(0)).min(data.len() as i128);
    let at = at.min(data.len() as i128);
    Some(&data[at as usize..end.max(at) as usize])
}

#[derive(Clone, Debug)]
pub struct Entry {
    pub name: String,
    orig_name: String,
    flag_bits: u16,
    method: u16,
    crc: u32,
    compress_size: u64,
    file_size: u64,
    /// After the prepended-data shift; i128 because hostile zip64 values reach `u64::MAX`.
    header_offset: i128,
    end_offset: i128,
    /// A size or the offset was the `0xFFFFFFFF` sentinel in the central record, before
    /// `decode_extra` resolved it from the ZIP64 extra field.
    zip64_fields: bool,
    /// Sanitising the name (the NUL cut, the Windows separator) changed it.
    name_altered: bool,
}

impl Entry {
    pub fn file_size(&self) -> u64 {
        self.file_size
    }

    pub fn compressed_size(&self) -> u64 {
        self.compress_size
    }

    /// The name as the header stores it, before any sanitising.
    pub fn original_name(&self) -> &str {
        &self.orig_name
    }

    /// Whether sanitising the name, or the Unicode path that replaced it, hid part of it.
    pub fn name_altered(&self) -> bool {
        self.name_altered
    }
}

/// Shared ceiling for the retained uncompressed member buffers in one package load.
const MAX_MEMBER_BYTES: usize = 256 << 20;

pub struct MemberBudget(AtomicUsize);

impl Default for MemberBudget {
    fn default() -> Self {
        Self::new()
    }
}

impl MemberBudget {
    pub fn new() -> Self {
        Self(AtomicUsize::new(0))
    }

    pub fn remaining(&self) -> usize {
        MAX_MEMBER_BYTES - self.0.load(Ordering::Relaxed)
    }

    pub fn claim(&self, bytes: usize) -> Result<()> {
        self.0
            .fetch_update(Ordering::Relaxed, Ordering::Relaxed, |used| {
                used.checked_add(bytes)
                    .filter(|&total| total <= MAX_MEMBER_BYTES)
            })
            .map(|_| ())
            .map_err(|_| Error::Memory)
    }
    pub fn release(&self, bytes: usize) {
        self.0.fetch_sub(bytes, Ordering::Relaxed);
    }
}

pub struct MemberReservation<'a> {
    budget: &'a MemberBudget,
    charged: usize,
    /// Memory a decoder holds while it works and gives back when it is done.
    scratch: usize,
    committed: bool,
}

impl<'a> MemberReservation<'a> {
    pub fn new(budget: &'a MemberBudget) -> Self {
        Self {
            budget,
            charged: 0,
            scratch: 0,
            committed: false,
        }
    }

    /// [`MemberReservation::reserve`] for working memory, which [`MemberReservation::release_scratch`]
    /// returns to the budget.
    fn reserve_scratch(&mut self, buf: &mut Vec<u8>, additional: usize) -> Result<()> {
        let before = buf.capacity();
        let need = buf.len().checked_add(additional).ok_or(Error::Memory)?;
        if need <= before {
            return Ok(());
        }
        let extra = need - before;
        self.budget.claim(extra)?;
        self.scratch += extra;
        buf.try_reserve_exact(additional)
            .map_err(|_| Error::Memory)?;
        let actual = buf.capacity().saturating_sub(need);
        if actual > 0 {
            self.budget.claim(actual)?;
            self.scratch += actual;
        }
        Ok(())
    }

    /// The member is kept: its charge stays until the package is gone.
    pub fn commit(&mut self) {
        self.committed = true;
    }

    fn release_scratch(&mut self) {
        self.budget.0.fetch_sub(self.scratch, Ordering::Relaxed);
        self.scratch = 0;
    }

    pub fn reserve(&mut self, out: &mut Vec<u8>, additional: usize) -> Result<()> {
        let need = out.len().checked_add(additional).ok_or(Error::Memory)?;
        if need <= out.capacity() {
            return Ok(());
        }
        let extra = need - out.capacity();
        self.budget.claim(extra)?;
        self.charged += extra;
        out.try_reserve_exact(additional)
            .map_err(|_| Error::Memory)?;
        let actual_extra = out.capacity() - need;
        if actual_extra > 0 {
            self.budget.claim(actual_extra)?;
            self.charged += actual_extra;
        }
        Ok(())
    }
}

impl Drop for MemberReservation<'_> {
    fn drop(&mut self) {
        let kept = if self.committed { 0 } else { self.charged };
        self.budget
            .0
            .fetch_sub(kept + self.scratch, Ordering::Relaxed);
    }
}

/// A member compressed to this many bytes or fewer is read from a file together with its header.
const READ_AHEAD: u64 = 1 << 18;

/// Room beyond a member's name, in the first read of it, for the extra field of its local header.
const NAME_SLACK: usize = 64;

/// Fill `buf` from `file` at `at`, short only at the end of the file.
fn read_full_at(file: &File, at: u64, buf: &mut [u8]) -> std::io::Result<usize> {
    #[cfg(unix)]
    use std::os::unix::fs::FileExt;
    #[cfg(windows)]
    use std::os::windows::fs::FileExt;
    let mut filled = 0;
    while filled < buf.len() {
        #[cfg(unix)]
        let read = file.read_at(&mut buf[filled..], at + filled as u64);
        #[cfg(windows)]
        let read = file.seek_read(&mut buf[filled..], at + filled as u64);
        match read {
            Ok(0) => break,
            Ok(n) => filled += n,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}
            Err(e) => return Err(e),
        }
    }
    Ok(filled)
}

/// What an archive reads: bytes in memory, or a file read at offsets as `zipfile` seeks and
/// reads it, so that only the member being decoded is ever in memory.
enum Data<'a> {
    Mem(&'a [u8]),
    File { file: &'a File, len: u64 },
}

impl<'a> Data<'a> {
    fn len(&self) -> u64 {
        match self {
            Data::Mem(data) => data.len() as u64,
            Data::File { len, .. } => *len,
        }
    }

    /// How much of `data[at:at+len]` exists.
    fn available(&self, at: i128, len: i128) -> u64 {
        let end = (at + len.max(0)).min(self.len() as i128);
        (end - at.min(self.len() as i128)).max(0) as u64
    }

    /// `data[at:at+len]` as a seek-then-read gives it: clipped at the end, `None` before 0.
    fn slice(&self, at: i128, len: i128) -> Result<Option<Cow<'a, [u8]>>> {
        let file = match self {
            Data::Mem(data) => return Ok(slice_at(data, at, len).map(Cow::Borrowed)),
            Data::File { file, .. } => file,
        };
        if at < 0 {
            return Ok(None);
        }
        let want = usize::try_from(self.available(at, len)).map_err(|_| Error::Memory)?;
        let mut out = Vec::new();
        out.try_reserve_exact(want).map_err(|_| Error::Memory)?;
        out.resize(want, 0);
        let got = read_full_at(file, at as u64, &mut out)?;
        out.truncate(got);
        Ok(Some(Cow::Owned(out)))
    }
}

/// A member's stored or deflated bytes, handed to the decoder in pieces: all at once from
/// memory, in chunks from a file.
enum Feed<'a> {
    Mem(&'a [u8]),
    File {
        file: &'a File,
        next: u64,
        left: u64,
        chunk: Vec<u8>,
        taken: usize,
        /// The file ended before the bytes the directory promised.
        short: bool,
    },
}

impl<'a> Feed<'a> {
    const CHUNK: usize = 1 << 18;

    /// The `len` bytes at `at` that exist.
    fn new(data: &'a Data<'a>, at: i128, len: u64) -> Feed<'a> {
        match data {
            Data::Mem(bytes) => Feed::Mem(slice_at(bytes, at, len as i128).unwrap_or(&[])),
            Data::File { file, .. } => Feed::File {
                file,
                next: at.max(0) as u64,
                left: len,
                chunk: Vec::new(),
                taken: 0,
                short: false,
            },
        }
    }

    fn rest(&self) -> &[u8] {
        match self {
            Feed::Mem(bytes) => bytes,
            Feed::File { chunk, taken, .. } => &chunk[*taken..],
        }
    }

    fn advance(&mut self, n: usize) {
        match self {
            Feed::Mem(bytes) => *bytes = &bytes[n..],
            Feed::File { taken, .. } => *taken += n,
        }
    }

    /// The next chunk, once the last was taken; nothing more is an empty `rest`.
    fn refill(&mut self) -> Result<()> {
        let Feed::File {
            file,
            next,
            left,
            chunk,
            taken,
            short,
        } = self
        else {
            return Ok(());
        };
        if *taken < chunk.len() || *left == 0 {
            return Ok(());
        }
        let want = (*left).min(Feed::CHUNK as u64) as usize;
        chunk.resize(want, 0);
        *taken = 0;
        let got = read_full_at(file, *next, chunk)?;
        chunk.truncate(got);
        *next += got as u64;
        if got < want {
            *left = 0;
            *short = true;
        } else {
            *left -= got as u64;
        }
        Ok(())
    }

    fn short(&self) -> bool {
        matches!(self, Feed::File { short: true, .. })
    }

    /// Bytes not yet taken, as far as the file lasted when the feed was made.
    fn remaining(&self) -> u64 {
        match self {
            Feed::Mem(bytes) => bytes.len() as u64,
            Feed::File {
                chunk, taken, left, ..
            } => (chunk.len() - taken) as u64 + left,
        }
    }
}

/// An archive opened like `zipfile.ZipFile(f, "r")`: the whole central directory is read.
pub struct ZipArchive<'a> {
    data: Data<'a>,
    mode: ZipMode,
    entries: Vec<Entry>,
    by_name: FxHashMap<String, usize>,
}

impl<'a> ZipArchive<'a> {
    /// `ZipFile._RealGetContents`.
    pub fn new(data: &'a [u8]) -> Result<ZipArchive<'a>> {
        ZipArchive::with_mode(data, ZipMode::default())
    }

    pub fn with_mode(data: &'a [u8], mode: ZipMode) -> Result<ZipArchive<'a>> {
        ZipArchive::with_mode_hook(data, mode, &mut |_| Ok(()))
    }

    pub fn with_mode_hook(
        data: &'a [u8],
        mode: ZipMode,
        on_warn: &mut dyn FnMut(&str) -> Result<()>,
    ) -> Result<ZipArchive<'a>> {
        let rec = not_a_zip(end_rec_data(data))?;
        ZipArchive::from_end_rec(Data::Mem(data), rec, mode, on_warn)
    }

    /// An archive read from `file` at offsets, so that no member but the one being decoded is
    /// in memory.
    pub fn with_file_hook(
        file: &'a File,
        mode: ZipMode,
        on_warn: &mut dyn FnMut(&str) -> Result<()>,
    ) -> Result<ZipArchive<'a>> {
        let rec = not_a_zip(end_rec_data_reader(&mut &*file))?;
        let len = file.metadata()?.len();
        if len > MAX_ARCHIVE_BYTES as u64 {
            return Err(Error::Memory);
        }
        ZipArchive::from_end_rec(Data::File { file, len }, rec, mode, on_warn)
    }

    pub(crate) fn may_warn_members(&self) -> bool {
        self.mode.overlap == Overlap::WarnShared
            && self
                .entries
                .iter()
                .any(|entry| entry.header_offset == entry.end_offset)
    }

    pub(crate) fn follow_file(&mut self, file: &'a File) -> Result<()> {
        let len = file.metadata()?.len();
        if len > MAX_ARCHIVE_BYTES as u64 {
            return Err(Error::Memory);
        }
        self.data = Data::File { file, len };
        Ok(())
    }

    pub(crate) fn is_file(&self) -> bool {
        matches!(self.data, Data::File { .. })
    }

    fn from_end_rec(
        data: Data<'a>,
        rec: EndRec,
        mode: ZipMode,
        on_warn: &mut dyn FnMut(&str) -> Result<()>,
    ) -> Result<ZipArchive<'a>> {
        let concat = rec.location as i128 - rec.size as i128 - rec.offset as i128;
        let start_dir = rec.offset as i128 + concat;
        if start_dir < 0 {
            return Err(bad("Bad offset for central directory"));
        }
        seek_error(mode.seek, start_dir)?;
        let cd = data
            .slice(start_dir, rec.size as i128)?
            .unwrap_or(Cow::Borrowed(&[]));
        let mut entries = Vec::new();
        let mut by_name = FxHashMap::default();
        let mut pos = 0usize;
        let mut total = 0u64;
        while total < rec.size {
            let Some(c) = cd.get(pos..pos + SIZE_CENTRAL_DIR) else {
                return Err(bad("Truncated central directory"));
            };
            if &c[..4] != SIG_CENTRAL {
                return Err(bad("Bad magic number for central directory"));
            }
            let extract_version = c[6];
            let flag_bits = u16_at(c, 8);
            let method = u16_at(c, 10);
            let crc = u32_at(c, 16);
            let mut compress_size = u32_at(c, 20) as u64;
            let mut file_size = u32_at(c, 24) as u64;
            let name_len = u16_at(c, 28) as usize;
            let extra_len = u16_at(c, 30) as usize;
            let comment_len = u16_at(c, 32) as usize;
            let mut header_offset = u32_at(c, 42) as u64;
            let zip64_fields = [compress_size, file_size, header_offset].contains(&0xFFFF_FFFF);
            pos += SIZE_CENTRAL_DIR;
            let take = |pos: &mut usize, n: usize| -> &[u8] {
                let s = &cd[(*pos).min(cd.len())..(*pos + n).min(cd.len())];
                *pos += n;
                s
            };
            let raw_name = take(&mut pos, name_len);
            let orig = decode_name(raw_name, flag_bits)?;
            let mut name = sanitize(&orig);
            let mut name_altered = name != orig;
            let extra = take(&mut pos, extra_len).to_vec();
            take(&mut pos, comment_len);
            if extract_version > MAX_EXTRACT_VERSION {
                return Err(Error::NotImplemented(format!(
                    "zip file version {:.1}",
                    extract_version as f64 / 10.0
                )));
            }
            name_altered |= decode_extra(
                &extra,
                crc32fast::hash(raw_name),
                &mut file_size,
                &mut compress_size,
                &mut header_offset,
                &mut name,
                mode.unicode_path.then_some(&mut *on_warn),
            )?;
            by_name.insert(name.clone(), entries.len());
            entries.push(Entry {
                name,
                orig_name: orig,
                flag_bits,
                method,
                crc,
                compress_size,
                file_size,
                header_offset: header_offset as i128 + concat,
                end_offset: 0,
                zip64_fields,
                name_altered,
            });
            total += (SIZE_CENTRAL_DIR + name_len + extra_len + comment_len) as u64;
        }
        let mut order: Vec<usize> = (0..entries.len()).collect();
        match mode.ties {
            Ties::EarlierEntry => {
                order.sort_by_key(|&i| entries[i].header_offset);
                order.reverse();
            }
            Ties::LaterEntry => order.sort_by_key(|&i| std::cmp::Reverse(entries[i].header_offset)),
        }
        let mut end = start_dir;
        for &i in &order {
            entries[i].end_offset = end;
            end = entries[i].header_offset;
        }
        Ok(ZipArchive {
            data,
            mode,
            entries,
            by_name,
        })
    }

    /// `namelist()`, in central-directory order, duplicates included.
    pub fn names(&self) -> impl Iterator<Item = &str> {
        self.entries.iter().map(|e| e.name.as_str())
    }

    pub fn entries(&self) -> &[Entry] {
        &self.entries
    }

    /// The entry `getinfo(name)` returns: the last one of that name.
    pub fn index_of(&self, name: &str) -> Option<usize> {
        self.by_name.get(name).copied()
    }

    /// `ZipFile.read(name)` for the entry at `index`.
    pub fn read(&self, index: usize) -> Result<Vec<u8>> {
        self.read_warn(index, &mut Vec::new())
    }

    /// `read`, collecting the `UserWarning` texts `zipfile` would emit.
    pub fn read_warn(&self, index: usize, warnings: &mut Vec<String>) -> Result<Vec<u8>> {
        self.read_warn_budgeted(index, warnings, &MemberBudget::new())
    }

    pub(crate) fn read_warn_budgeted(
        &self,
        index: usize,
        warnings: &mut Vec<String>,
        budget: &MemberBudget,
    ) -> Result<Vec<u8>> {
        self.read_budgeted(index, budget, &mut |message| {
            warnings.push(message.to_owned());
            Ok(())
        })
    }

    /// What the local header at the start of `window` says of the entry `e`, checked against its
    /// directory record: where the member's data starts, and whether it runs into the next one.
    fn check_header(
        &self,
        e: &Entry,
        window: &[u8],
        wanted: i128,
        on_warn: &mut dyn FnMut(&str) -> Result<()>,
    ) -> Result<(i128, bool)> {
        let data = &self.data;
        let at = e.header_offset;
        if window.len() < SIZE_FILE_HEADER {
            return Err(bad("Truncated file header"));
        }
        let header = &window[..SIZE_FILE_HEADER];
        if &header[..4] != SIG_FILE {
            return Err(bad("Bad magic number for file header"));
        }
        let local_flags = u16_at(header, 6);
        let name_len = u16_at(header, 26) as i128;
        let extra_len = u16_at(header, 28) as i128;
        let name_at = at + SIZE_FILE_HEADER as i128;
        let name_end = SIZE_FILE_HEADER as i128 + name_len;
        let fname = if name_end <= window.len() as i128 || (window.len() as i128) < wanted {
            let end = name_end.min(window.len() as i128) as usize;
            Cow::Borrowed(&window[SIZE_FILE_HEADER..end])
        } else {
            data.slice(name_at, name_len)?.unwrap_or(Cow::Borrowed(&[]))
        };
        if e.flag_bits & FLAG_COMPRESSED_PATCH != 0 {
            return Err(Error::NotImplemented(
                "compressed patched data (flag bit 5)".into(),
            ));
        }
        if e.flag_bits & FLAG_STRONG_ENCRYPTION != 0 {
            return Err(Error::NotImplemented(
                "strong encryption (flag bit 6)".into(),
            ));
        }
        if decode_name(&fname, local_flags)? != e.orig_name {
            return Err(bad(format!(
                "File name in directory {} and header {} differ.",
                crate::py::repr_str(&e.orig_name),
                repr_bytes(&fname)
            )));
        }
        let start = name_at + fname.len() as i128 + extra_len;
        let warned = self.mode.overlap != Overlap::Unchecked
            && start + e.compress_size as i128 > e.end_offset;
        if warned {
            let msg = format!(
                "Overlapped entries: {} (possible zip bomb)",
                crate::py::repr_str(&e.orig_name)
            );
            if self.mode.overlap == Overlap::Strict || e.end_offset != e.header_offset {
                return Err(bad(msg));
            }
            on_warn(&msg)?;
        }
        if e.flag_bits & FLAG_ENCRYPTED != 0 {
            return Err(Error::Runtime(format!(
                "File {} is encrypted, password required for extraction",
                crate::py::repr_str(&e.name)
            )));
        }
        Ok((start, warned))
    }

    pub(crate) fn read_budgeted(
        &self,
        index: usize,
        budget: &MemberBudget,
        on_warn: &mut dyn FnMut(&str) -> Result<()>,
    ) -> Result<Vec<u8>> {
        self.read_member(index, budget, on_warn, false)
    }

    /// `read_budgeted` that refuses a member whose content is not as long as its record
    /// declares, or whose compressed stream lacks its end, where `ZipFile.read` returns what is
    /// there. An LZMA stream need not mark its end.
    pub(crate) fn read_declared(&self, index: usize, budget: &MemberBudget) -> Result<Vec<u8>> {
        self.read_member(index, budget, &mut |_| Ok(()), true)
    }

    fn read_member(
        &self,
        index: usize,
        budget: &MemberBudget,
        on_warn: &mut dyn FnMut(&str) -> Result<()>,
        declared: bool,
    ) -> Result<Vec<u8>> {
        let mut reservation = MemberReservation::new(budget);
        let e = &self.entries[index];
        let data = &self.data;
        let at = e.header_offset;
        seek_error(self.mode.seek, at)?;
        // One read from a file takes the header, the name and, for a small member, the member:
        // a deck of many small parts would otherwise pay three system calls for each.
        let ahead = match data {
            Data::File { .. }
                if e.compress_size <= READ_AHEAD && e.header_offset != e.end_offset =>
            {
                e.compress_size
            }
            _ => 0,
        };
        let wanted = (SIZE_FILE_HEADER + e.orig_name.len() + NAME_SLACK) as i128 + ahead as i128;
        let window = data.slice(at, wanted)?.unwrap_or(Cow::Borrowed(&[]));
        let (start, warned) = self.check_header(e, &window, wanted, on_warn)?;
        let decode: Decoder = match e.method {
            STORED => stored,
            DEFLATED => inflate,
            BZIP2 => bunzip,
            LZMA => unlzma,
            ZSTANDARD if self.mode.zstd => unzstd,
            _ => {
                return Err(Error::NotImplemented(
                    "That compression method is not supported".into(),
                ));
            }
        };
        let available = data.available(start, e.compress_size as i128);
        if e.compress_size > 0 && available == 0 {
            return Err(Error::Eof(String::new()));
        }
        let payload_end = start + available as i128;
        let mut feed = if matches!(data, Data::File { .. })
            && !warned
            && start >= at
            && payload_end <= at + window.len() as i128
        {
            Feed::Mem(&window[(start - at) as usize..(payload_end - at) as usize])
        } else {
            Feed::new(data, start, available)
        };
        feed.refill()?;
        if e.compress_size > 0 && feed.rest().is_empty() {
            return Err(Error::Eof(String::new()));
        }
        let (mut out, stream_end, decoded) = decode(&mut feed, e.file_size, &mut reservation)?;
        let truncated = available < e.compress_size || feed.short();
        out.truncate(usize::try_from(e.file_size).unwrap_or(usize::MAX));
        if !stream_end && truncated && (out.len() as u64) < e.file_size {
            return Err(Error::Eof(String::new()));
        }
        let unended = !stream_end && !matches!(e.method, STORED | LZMA);
        if declared && decoded > e.file_size && e.file_size >= MAX_MEMBER_BYTES as u64 {
            return Err(Error::Memory);
        }
        if declared && (decoded != e.file_size || unended) {
            return Err(bad(format!(
                "Member {} does not hold the {} bytes its record declares",
                crate::py::repr_str(&e.name),
                e.file_size
            )));
        }
        if crc32fast::hash(&out) != e.crc {
            return Err(bad(format!(
                "Bad CRC-32 for file {}",
                crate::py::repr_str(&e.name)
            )));
        }
        reservation.committed = true;
        Ok(out)
    }
}

/// Why streaming a member failed: the archive, or the place its bytes were going.
#[derive(Debug)]
pub enum StreamError {
    Zip(Error),
    Sink(std::io::Error),
}

impl From<Error> for StreamError {
    fn from(e: Error) -> StreamError {
        StreamError::Zip(e)
    }
}

type ByteSink<'a> = dyn FnMut(&[u8]) -> std::io::Result<()> + 'a;

impl ZipArchive<'_> {
    /// Hands the content of member `index` to `sink` in pieces, never holding more than one
    /// input chunk and one 64 KiB output buffer. The member must be stored or deflated, lie within
    /// its slot of the archive, hold exactly the compressed and uncompressed lengths its record
    /// declares and match its CRC; nothing beyond the declared length is ever passed on.
    pub fn stream_member(
        &self,
        index: usize,
        sink: &mut ByteSink<'_>,
    ) -> std::result::Result<(), StreamError> {
        let e = &self.entries[index];
        let data = &self.data;
        let at = e.header_offset;
        seek_error(self.mode.seek, at)?;
        let wanted = (SIZE_FILE_HEADER + e.orig_name.len() + NAME_SLACK) as i128;
        let window = data.slice(at, wanted)?.unwrap_or(Cow::Borrowed(&[]));
        let overlap = |message: &str| Err(bad(message.to_owned()));
        let (start, _) = self.check_header(e, &window, wanted, &mut |m| overlap(m))?;
        if start + e.compress_size as i128 > e.end_offset {
            return Err(bad(format!(
                "Overlapped entries: {} (possible zip bomb)",
                crate::py::repr_str(&e.orig_name)
            ))
            .into());
        }
        if e.method != STORED && e.method != DEFLATED {
            return Err(
                Error::NotImplemented("That compression method is not supported".into()).into(),
            );
        }
        if e.method == STORED && e.compress_size != e.file_size {
            return Err(bad(format!(
                "Stored member {} declares different compressed and uncompressed sizes",
                crate::py::repr_str(&e.name)
            ))
            .into());
        }
        let available = data.available(start, e.compress_size as i128);
        if available < e.compress_size {
            return Err(Error::Eof(String::new()).into());
        }
        let mut feed = Feed::new(data, start, available);
        let mut crc = crc32fast::Hasher::new();
        let mut written = 0u64;
        let mut emit = |chunk: &[u8], written: &mut u64| -> std::result::Result<(), StreamError> {
            let next = *written + chunk.len() as u64;
            if next > e.file_size {
                return Err(bad(format!(
                    "Member {} is longer than its record declares",
                    crate::py::repr_str(&e.name)
                ))
                .into());
            }
            sink(chunk).map_err(StreamError::Sink)?;
            crc.update(chunk);
            *written = next;
            Ok(())
        };
        if e.method == STORED {
            loop {
                feed.refill()?;
                let rest = feed.rest();
                if rest.is_empty() {
                    break;
                }
                for piece in rest.chunks(1 << 16) {
                    emit(piece, &mut written)?;
                }
                let n = rest.len();
                feed.advance(n);
            }
        } else if e.compress_size > 0 {
            let mut d = Decompress::new(false);
            let mut out = vec![0u8; 1 << 16];
            loop {
                feed.refill()?;
                let (before_in, before_out) = (d.total_in(), d.total_out());
                let status = d
                    .decompress(feed.rest(), &mut out, FlushDecompress::None)
                    .map_err(|e| {
                        Error::Zlib(match e.message() {
                            Some(m) => format!("Error -3 while decompressing data: {m}"),
                            None => "Error -3 while decompressing data".into(),
                        })
                    })?;
                let produced = (d.total_out() - before_out) as usize;
                if produced > 0 {
                    emit(&out[..produced], &mut written)?;
                }
                feed.advance((d.total_in() - before_in) as usize);
                if status == Status::StreamEnd {
                    break;
                }
                if d.total_in() == before_in && produced == 0 {
                    return Err(Error::Eof(String::new()).into());
                }
            }
            feed.refill()?;
            if !feed.rest().is_empty() || feed.remaining() > 0 {
                return Err(bad(format!(
                    "Member {} has data after the end of its compressed stream",
                    crate::py::repr_str(&e.name)
                ))
                .into());
            }
        }
        if feed.short() || written != e.file_size {
            return Err(Error::Eof(String::new()).into());
        }
        if crc.finalize() != e.crc {
            return Err(bad(format!(
                "Bad CRC-32 for file {}",
                crate::py::repr_str(&e.name)
            ))
            .into());
        }
        Ok(())
    }
}

/// Decompressed bytes and whether the stream's end marker was reached.
/// The output kept, whether the compressed stream ended, and how many bytes it decoded to.
type Decoded = (Vec<u8>, bool, u64);

type Decoder = fn(&mut Feed<'_>, u64, &mut MemberReservation<'_>) -> Result<Decoded>;

/// What a decoder that needs its whole input at once is given: the rest of the member.
fn whole<'f>(feed: &'f mut Feed<'_>) -> Result<Cow<'f, [u8]>> {
    if matches!(feed, Feed::Mem(_)) {
        return Ok(Cow::Borrowed(feed.rest()));
    }
    let mut input = Vec::new();
    input
        .try_reserve_exact(usize::try_from(feed.remaining()).map_err(|_| Error::Memory)?)
        .map_err(|_| Error::Memory)?;
    loop {
        feed.refill()?;
        let rest = feed.rest();
        if rest.is_empty() {
            return Ok(Cow::Owned(input));
        }
        input.extend_from_slice(rest);
        let n = rest.len();
        feed.advance(n);
    }
}

fn stored(feed: &mut Feed<'_>, _: u64, reservation: &mut MemberReservation<'_>) -> Result<Decoded> {
    let mut out = Vec::new();
    reservation.reserve(
        &mut out,
        usize::try_from(feed.remaining()).map_err(|_| Error::Memory)?,
    )?;
    loop {
        feed.refill()?;
        let rest = feed.rest();
        if rest.is_empty() {
            let decoded = out.len() as u64;
            return Ok((out, false, decoded));
        }
        out.extend_from_slice(rest);
        let n = rest.len();
        feed.advance(n);
    }
}

const BZIP2: u16 = 12;
const LZMA: u16 = 14;

const ZSTANDARD: u16 = 93;

/// Decoded output kept up to the member's `file_size`; the rest is counted and dropped, so
/// a forged size cannot make it grow while the whole stream is still decoded for errors.
struct Sink<'a, 'b> {
    out: Vec<u8>,
    keep: usize,
    decoded: u64,
    reservation: &'a mut MemberReservation<'b>,
    failed: bool,
}

impl<'a, 'b> Sink<'a, 'b> {
    fn new(
        compressed: usize,
        file_size: u64,
        reservation: &'a mut MemberReservation<'b>,
    ) -> Result<Self> {
        let mut out = Vec::new();
        reservation.reserve(&mut out, initial_capacity(compressed, file_size, 64))?;
        Ok(Self {
            out,
            keep: usize::try_from(file_size).unwrap_or(usize::MAX),
            decoded: 0,
            reservation,
            failed: false,
        })
    }

    fn push(&mut self, data: &[u8]) {
        self.decoded += data.len() as u64;
        let room = self.keep.saturating_sub(self.out.len());
        let data = &data[..data.len().min(room)];
        if self.failed || data.is_empty() {
            return;
        }
        let need = self.out.len() + data.len();
        if need <= self.out.capacity() {
            self.out.extend_from_slice(data);
            return;
        }
        let target = need.max(self.out.capacity().saturating_mul(2).min(self.keep));
        let additional = target - self.out.len();
        if self.reservation.reserve(&mut self.out, additional).is_err() {
            self.failed = true;
        } else {
            self.out.extend_from_slice(data);
        }
    }

    fn finish(self, eof: bool) -> Result<Decoded> {
        if self.failed {
            Err(Error::Memory)
        } else {
            Ok((self.out, eof, self.decoded))
        }
    }
}

const SCRATCH: usize = 1 << 16;

/// `bz2.BZ2Decompressor().decompress(data)`: one stream, bytes after its end ignored.
fn bunzip(
    feed: &mut Feed<'_>,
    file_size: u64,
    reservation: &mut MemberReservation<'_>,
) -> Result<Decoded> {
    let input = whole(feed)?;
    let input: &[u8] = &input;
    let mut d = bzip2::Decompress::new(false);
    let mut sink = Sink::new(input.len(), file_size, reservation)?;
    let mut scratch = vec![0u8; SCRATCH];
    loop {
        let (before_in, before_out) = (d.total_in(), d.total_out());
        let status = d
            .decompress(&input[before_in as usize..], &mut scratch)
            .map_err(|_| Error::Io(std::io::Error::other("Invalid data stream")))?;
        sink.push(&scratch[..(d.total_out() - before_out) as usize]);
        if sink.failed {
            return Err(Error::Memory);
        }
        if status == bzip2::Status::StreamEnd {
            return sink.finish(true);
        }
        if d.total_in() == before_in && d.total_out() == before_out {
            return sink.finish(false);
        }
    }
}

/// `zipfile.LZMADecompressor`: a 4-byte header (version, properties size), LZMA1
/// properties, then a raw LZMA1 stream read like liblzma's raw decoder (see `lzma`).
fn unlzma(
    feed: &mut Feed<'_>,
    file_size: u64,
    reservation: &mut MemberReservation<'_>,
) -> Result<Decoded> {
    let input = whole(feed)?;
    let input: &[u8] = &input;
    if input.len() <= 4 {
        return Ok((Vec::new(), false, 0));
    }
    let psize = u16_at(input, 2) as usize;
    if input.len() <= 4 + psize {
        return Ok((Vec::new(), false, 0));
    }
    let props = &input[4..4 + psize];
    let options_error = || Error::Lzma("Invalid or unsupported options".into());
    if psize != 5 {
        return Err(options_error());
    }
    let byte = props[0] as u32;
    if byte > (4 * 5 + 4) * 9 + 8 {
        return Err(options_error());
    }
    let rest = byte % (9 * 5);
    if rest % 9 + rest / 9 > 4 {
        return Err(options_error());
    }
    let mut sink = Sink::new(input.len(), file_size, reservation)?;
    let eof = super::lzma::decompress(props, &input[4 + psize..], &mut sink);
    sink.reservation.release_scratch();
    let eof = eof.map_err(|failure| match failure {
        super::lzma::Failure::Corrupt => Error::Lzma("Corrupt input data".into()),
        super::lzma::Failure::Memory => Error::Memory,
    })?;
    sink.finish(eof)
}

impl super::lzma::Output for Sink<'_, '_> {
    fn push(&mut self, data: &[u8]) {
        Sink::push(self, data);
    }

    fn grow(&mut self, history: &mut Vec<u8>, additional: usize) -> bool {
        self.reservation
            .reserve_scratch(history, additional)
            .is_ok()
    }
}

/// `compression.zstd.ZstdDecompressor().decompress(data)`: the first frame only, bytes after
/// it unused, a frame cut short no error. The error texts are libzstd's.
fn unzstd(
    feed: &mut Feed<'_>,
    file_size: u64,
    reservation: &mut MemberReservation<'_>,
) -> Result<Decoded> {
    let input = whole(feed)?;
    let input: &[u8] = &input;
    let mut sink = Sink::new(input.len(), file_size, reservation)?;
    let eof = super::zstd::decompress(input, &mut |data| sink.push(data))
        .map_err(|name| Error::Zstd(format!("Unable to decompress Zstandard data: {name}")))?;
    sink.finish(eof)
}

/// A first allocation for decompressed output that a forged `file_size` cannot inflate.
fn initial_capacity(compressed: usize, file_size: u64, ratio: usize) -> usize {
    let claimed = usize::try_from(file_size).unwrap_or(usize::MAX);
    claimed
        .min(compressed.saturating_mul(ratio))
        .clamp(64, 1 << 26)
}

type ZipWarning<'a> = dyn FnMut(&str) -> Result<()> + 'a;

/// `ZipInfo._decodeExtra`: zip64 sizes and offsets, and the Info-ZIP Unicode path.
fn decode_extra(
    mut extra: &[u8],
    name_crc: u32,
    file_size: &mut u64,
    compress_size: &mut u64,
    header_offset: &mut u64,
    name: &mut String,
    mut unicode_warn: Option<&mut ZipWarning<'_>>,
) -> Result<bool> {
    let mut altered = false;
    while extra.len() >= 4 {
        let tp = u16_at(extra, 0);
        let ln = u16_at(extra, 2) as usize;
        if ln + 4 > extra.len() {
            return Err(bad(format!("Corrupt extra field {tp:04x} (size={ln})")));
        }
        let body = &extra[4..ln + 4];
        if tp == 0x0001 {
            let mut d = body;
            let mut field = |label: &str, v: &mut u64| -> Result<()> {
                if d.len() < 8 {
                    return Err(bad(format!(
                        "Corrupt zip64 extra field. {label} not found."
                    )));
                }
                *v = u64_at(d, 0);
                d = &d[8..];
                Ok(())
            };
            if *file_size == 0xFFFF_FFFF || *file_size == u64::MAX {
                field("File size", file_size)?;
            }
            if *compress_size == 0xFFFF_FFFF {
                field("Compress size", compress_size)?;
            }
            if *header_offset == 0xFFFF_FFFF {
                field("Header offset", header_offset)?;
            }
        } else if tp == 0x7075
            && let Some(on_warn) = unicode_warn.as_deref_mut()
        {
            if body.len() < 5 {
                return Err(bad("Corrupt unicode path extra field (0x7075)"));
            }
            if body[0] == 1 && u32_at(body, 1) == name_crc {
                let unicode = std::str::from_utf8(&body[5..]).map_err(|_| {
                    bad("Corrupt unicode path extra field (0x7075): invalid utf-8 bytes")
                })?;
                if unicode.is_empty() {
                    on_warn("Empty unicode path extra field (0x7075)")?;
                } else {
                    *name = sanitize(unicode);
                    altered |= name.as_str() != unicode;
                }
            }
        }
        extra = &extra[ln + 4..];
    }
    Ok(altered)
}

/// Raw inflate as `ZipExtFile.read()` drives `zlib.decompressobj(-15)`: output is kept up to
/// `file_size`, and input keeps being decoded (so its errors surface) until the stream ends,
/// the input runs out, or the output reaches the 1 GiB read window that covers `file_size`.
fn inflate(
    feed: &mut Feed<'_>,
    file_size: u64,
    reservation: &mut MemberReservation<'_>,
) -> Result<Decoded> {
    const WINDOW: u128 = 1 << 30;
    let limit = (file_size as u128).div_ceil(WINDOW).max(1) * WINDOW;
    let keep = usize::try_from(file_size).unwrap_or(usize::MAX);
    let mut d = Decompress::new(false);
    let mut out: Vec<u8> = Vec::new();
    let compressed = usize::try_from(feed.remaining()).unwrap_or(usize::MAX);
    reservation.reserve(&mut out, initial_capacity(compressed, file_size, 1032))?;
    let mut scratch = vec![0u8; 1 << 16];
    loop {
        let (before_in, before_out) = (d.total_in(), d.total_out());
        if before_out as u128 >= limit {
            return Ok((out, false, before_out));
        }
        feed.refill()?;
        let rest = feed.rest();
        let status = if out.len() < keep {
            if out.len() == out.capacity() {
                let additional = out.capacity().max(4096).min(keep - out.len());
                reservation.reserve(&mut out, additional)?;
            }
            d.decompress_vec(rest, &mut out, FlushDecompress::None)
        } else {
            let room = (limit - before_out as u128).min(scratch.len() as u128) as usize;
            d.decompress(rest, &mut scratch[..room], FlushDecompress::None)
        }
        .map_err(|e| {
            Error::Zlib(match e.message() {
                Some(m) => format!("Error -3 while decompressing data: {m}"),
                None => "Error -3 while decompressing data".into(),
            })
        })?;
        feed.advance((d.total_in() - before_in) as usize);
        if status == Status::StreamEnd {
            return Ok((out, true, d.total_out()));
        }
        if d.total_in() == before_in && d.total_out() == before_out {
            return Ok((out, false, before_out));
        }
    }
}

/// zlib's default level, as `zipfile` deflates (`Z_DEFAULT_COMPRESSION`).
pub fn deflate(data: &[u8]) -> Vec<u8> {
    deflate_split(data).0
}

/// zlib's `deflateBound` for a raw stream: no input deflates to more than this.
pub(crate) fn deflate_bound(len: usize) -> usize {
    len + (len >> 12) + (len >> 14) + (len >> 25) + 13
}

fn new_zip_compressor() -> Compress {
    #[cfg(test)]
    crate::xml::test_trace::initialize_compressor();
    Compress::new(Compression::new(6), false)
}

/// The deflated stream and the length of its first piece: what `compressobj.compress(data)`
/// returns before `flush()` returns the rest, the two writes `zipfile` makes per member.
pub fn deflate_split(data: &[u8]) -> (Vec<u8>, usize) {
    Deflater::default().split(data)
}

/// The workspace of one save worker. Resetting it starts an independent ZIP member.
#[derive(Default)]
pub(crate) struct Deflater(Option<Compress>);

impl Deflater {
    fn split(&mut self, data: &[u8]) -> (Vec<u8>, usize) {
        if let Some(compressor) = &mut self.0 {
            compressor.reset();
        }
        let c = self.0.get_or_insert_with(new_zip_compressor);
        let mut out = Vec::with_capacity(deflate_bound(data.len()));
        let mut run = |out: &mut Vec<u8>, flush: FlushCompress| loop {
            if out.len() == out.capacity() {
                out.reserve(out.capacity().max(4096));
            }
            let consumed = c.total_in() as usize;
            let status = c
                .compress_vec(&data[consumed..], out, flush)
                .expect("deflate into a growable buffer cannot fail");
            let done = match flush {
                FlushCompress::Finish => status == Status::StreamEnd,
                _ => c.total_in() as usize == data.len() && out.len() < out.capacity(),
            };
            if done {
                return;
            }
        };
        run(&mut out, FlushCompress::None);
        let split = out.len();
        run(&mut out, FlushCompress::Finish);
        out.shrink_to_fit();
        (out, split)
    }
}

/// A member ready to write: its name, CRC and sizes, and deflated bytes.
pub struct Deflated {
    pub name: String,
    pub crc: u32,
    pub file_size: u64,
    pub data: Vec<u8>,
    /// `data[..split]` is `compress()`'s output, `data[split..]` is `flush()`'s.
    pub split: usize,
    /// Relationship values this member's serialization computed, kept when it is written.
    pub seeds: Vec<super::rels::RelSeed>,
}

impl Deflated {
    pub fn new(name: &str, payload: &[u8]) -> Deflated {
        Self::with_deflater(name, payload, &mut Deflater::default())
    }

    pub(crate) fn with_deflater(name: &str, payload: &[u8], deflater: &mut Deflater) -> Deflated {
        let (data, split) = deflater.split(payload);
        Deflated {
            name: sanitize(name),
            crc: crc32fast::hash(payload),
            file_size: payload.len() as u64,
            data,
            split,
            seeds: Vec::new(),
        }
    }

    /// The member is being written: its relationships keep the values it was built from.
    pub fn commit(&mut self) {
        for seed in self.seeds.drain(..) {
            seed.commit();
        }
    }

    pub fn info(&self) -> MemberInfo {
        MemberInfo {
            name: self.name.clone(),
            crc: self.crc,
            file_size: self.file_size,
            csize: self.data.len() as u64,
        }
    }
}

/// What the central directory needs of a written member.
#[derive(Clone, Debug)]
pub struct MemberInfo {
    pub name: String,
    pub crc: u32,
    pub file_size: u64,
    pub csize: u64,
}

impl MemberInfo {
    pub fn new(name: &str, file_size: u64) -> Self {
        Self {
            name: sanitize(name),
            crc: 0,
            file_size,
            csize: 0,
        }
    }

    /// `ZipInfo._encodeFilenameFlags`: ASCII, else UTF-8 with the UTF-8 flag.
    pub fn name_and_flags(&self) -> (&[u8], u16) {
        let flags = if self.name.is_ascii() {
            0
        } else {
            FLAG_UTF_FILENAME
        };
        (self.name.as_bytes(), flags)
    }

    /// `_open_to_write`'s `zip64` (compressed data may exceed the uncompressed size).
    pub fn local_zip64(&self) -> bool {
        self.file_size as f64 * 1.05 > ZIP64_LIMIT as f64
    }
}

pub const FLAG_DATA_DESCRIPTOR: u16 = 0x0008;
const SIG_DATA_DESCRIPTOR: &[u8; 4] = b"PK\x07\x08";
const DOS_DATE: u16 = 1 << 5 | 1;
const DOS_TIME: u16 = 0;
const CREATE_SYSTEM: u8 = if cfg!(windows) { 0 } else { 3 };
const EXTERNAL_ATTR: u32 = 0o600 << 16;

fn header_u16(len: usize) -> Result<u16> {
    u16::try_from(len).map_err(|_| Error::Value("'H' format requires 0 <= number <= 65535".into()))
}

/// `ZipInfo.FileHeader(zip64)` with the fixed timestamp; `flags` carries the data-descriptor
/// bit, under which CRC and sizes are written as zero.
pub fn local_header(
    m: &MemberInfo,
    flags: u16,
    crc: u32,
    csize: u64,
    file_size: u64,
    zip64: bool,
) -> Vec<u8> {
    try_local_header(m, flags, crc, csize, file_size, zip64)
        .expect("ZIP header field exceeds u16::MAX")
}

/// Fallible [`local_header`]: rejects member names or extra fields longer than `u16::MAX`.
pub fn try_local_header(
    m: &MemberInfo,
    flags: u16,
    crc: u32,
    csize: u64,
    file_size: u64,
    zip64: bool,
) -> Result<Vec<u8>> {
    try_local_header_method(m, flags, DEFLATED, crc, csize, file_size, zip64)
}

/// [`try_local_header`] for a member stored with `method`.
fn try_local_header_method(
    m: &MemberInfo,
    flags: u16,
    method: u16,
    crc: u32,
    csize: u64,
    file_size: u64,
    zip64: bool,
) -> Result<Vec<u8>> {
    let (name, name_flags) = m.name_and_flags();
    let name_len = header_u16(name.len())?;
    let flags = flags | name_flags;
    let (crc, mut csize, mut file_size) = if flags & FLAG_DATA_DESCRIPTOR != 0 {
        (0, 0, 0)
    } else {
        (crc, csize, file_size)
    };
    let mut extra = Vec::new();
    if zip64 {
        extra.extend_from_slice(&1u16.to_le_bytes());
        extra.extend_from_slice(&16u16.to_le_bytes());
        extra.extend_from_slice(&file_size.to_le_bytes());
        extra.extend_from_slice(&csize.to_le_bytes());
        file_size = u32::MAX as u64;
        csize = u32::MAX as u64;
    }
    let extra_len = header_u16(extra.len())?;
    let version: u8 = if zip64 { 45 } else { 20 };
    let mut h = Vec::with_capacity(SIZE_FILE_HEADER + name.len() + extra.len());
    h.extend_from_slice(SIG_FILE);
    h.extend_from_slice(&[version, 0]);
    h.extend_from_slice(&flags.to_le_bytes());
    h.extend_from_slice(&method.to_le_bytes());
    h.extend_from_slice(&DOS_TIME.to_le_bytes());
    h.extend_from_slice(&DOS_DATE.to_le_bytes());
    h.extend_from_slice(&crc.to_le_bytes());
    h.extend_from_slice(&(csize as u32).to_le_bytes());
    h.extend_from_slice(&(file_size as u32).to_le_bytes());
    h.extend_from_slice(&name_len.to_le_bytes());
    h.extend_from_slice(&extra_len.to_le_bytes());
    h.extend_from_slice(name);
    h.extend_from_slice(&extra);
    Ok(h)
}

/// The data descriptor `_ZipWriteFile.close` writes after the data on an unseekable stream.
pub fn data_descriptor(m: &MemberInfo, zip64: bool) -> Vec<u8> {
    let mut d = Vec::with_capacity(24);
    d.extend_from_slice(SIG_DATA_DESCRIPTOR);
    d.extend_from_slice(&m.crc.to_le_bytes());
    if zip64 {
        d.extend_from_slice(&m.csize.to_le_bytes());
        d.extend_from_slice(&m.file_size.to_le_bytes());
    } else {
        d.extend_from_slice(&(m.csize as u32).to_le_bytes());
        d.extend_from_slice(&(m.file_size as u32).to_le_bytes());
    }
    d
}

/// A member's header offset as `_write_end_record` stores it: in the structure when it is at
/// most the ZIP64 limit, otherwise in the ZIP64 extra field.
#[derive(Clone, Copy, Debug)]
pub enum Offset {
    Plain(u32),
    Zip64(u64),
}

pub fn central_entry(m: &MemberInfo, flags: u16, header_offset: u64) -> (Vec<u8>, Vec<u8>) {
    try_central_entry(m, flags, header_offset)
        .expect("ZIP central-directory field exceeds u16::MAX")
}

/// Fallible [`central_entry`].
pub fn try_central_entry(
    m: &MemberInfo,
    flags: u16,
    header_offset: u64,
) -> Result<(Vec<u8>, Vec<u8>)> {
    try_central_entry_method(m, flags, DEFLATED, header_offset)
}

/// [`try_central_entry`] for a member stored with `method`.
fn try_central_entry_method(
    m: &MemberInfo,
    flags: u16,
    method: u16,
    header_offset: u64,
) -> Result<(Vec<u8>, Vec<u8>)> {
    let offset = if header_offset > ZIP64_LIMIT {
        Offset::Zip64(header_offset)
    } else {
        Offset::Plain(header_offset as u32)
    };
    try_central_entry_at_method(m, flags, method, offset)
}

/// One central-directory record of `_write_end_record`: the fixed-size structure and the
/// extra field (the file name and an empty comment are written between and after them).
pub fn central_entry_at(m: &MemberInfo, flags: u16, offset: Offset) -> (Vec<u8>, Vec<u8>) {
    try_central_entry_at(m, flags, offset).expect("ZIP central-directory field exceeds u16::MAX")
}

/// Fallible [`central_entry_at`]: rejects member names or extra fields longer than `u16::MAX`.
pub fn try_central_entry_at(
    m: &MemberInfo,
    flags: u16,
    offset: Offset,
) -> Result<(Vec<u8>, Vec<u8>)> {
    try_central_entry_at_method(m, flags, DEFLATED, offset)
}

fn try_central_entry_at_method(
    m: &MemberInfo,
    flags: u16,
    method: u16,
    offset: Offset,
) -> Result<(Vec<u8>, Vec<u8>)> {
    let (name, name_flags) = m.name_and_flags();
    let name_len = header_u16(name.len())?;
    let flags = flags | name_flags;
    let csize = m.csize;
    let mut values: Vec<u64> = Vec::new();
    let (cd_csize, cd_size) = if m.file_size > ZIP64_LIMIT || csize > ZIP64_LIMIT {
        values.extend([m.file_size, csize]);
        (u32::MAX, u32::MAX)
    } else {
        (csize as u32, m.file_size as u32)
    };
    let cd_offset = match offset {
        Offset::Zip64(v) => {
            values.push(v);
            u32::MAX
        }
        Offset::Plain(v) => v,
    };
    let mut extra = Vec::new();
    if !values.is_empty() {
        extra.extend_from_slice(&1u16.to_le_bytes());
        extra.extend_from_slice(&((8 * values.len()) as u16).to_le_bytes());
        for v in &values {
            extra.extend_from_slice(&v.to_le_bytes());
        }
    }
    let extra_len = header_u16(extra.len())?;
    let version: u8 = if m.local_zip64() || !values.is_empty() {
        45
    } else {
        20
    };
    let mut c = Vec::with_capacity(SIZE_CENTRAL_DIR);
    c.extend_from_slice(SIG_CENTRAL);
    c.extend_from_slice(&[version, CREATE_SYSTEM, version, 0]);
    c.extend_from_slice(&flags.to_le_bytes());
    c.extend_from_slice(&method.to_le_bytes());
    c.extend_from_slice(&DOS_TIME.to_le_bytes());
    c.extend_from_slice(&DOS_DATE.to_le_bytes());
    c.extend_from_slice(&m.crc.to_le_bytes());
    c.extend_from_slice(&cd_csize.to_le_bytes());
    c.extend_from_slice(&cd_size.to_le_bytes());
    c.extend_from_slice(&name_len.to_le_bytes());
    c.extend_from_slice(&extra_len.to_le_bytes());
    c.extend_from_slice(&0u16.to_le_bytes());
    c.extend_from_slice(&0u16.to_le_bytes());
    c.extend_from_slice(&0u16.to_le_bytes());
    c.extend_from_slice(&EXTERNAL_ATTR.to_le_bytes());
    c.extend_from_slice(&cd_offset.to_le_bytes());
    Ok((c, extra))
}

/// The ZIP64 end-of-central-directory record.
pub fn end_record64(count: u64, cd_size: u64, cd_offset: u64) -> Vec<u8> {
    let mut r = Vec::with_capacity(SIZE_END_CENT_DIR64);
    r.extend_from_slice(SIG_END64);
    r.extend_from_slice(&44u64.to_le_bytes());
    r.extend_from_slice(&45u16.to_le_bytes());
    r.extend_from_slice(&45u16.to_le_bytes());
    r.extend_from_slice(&0u32.to_le_bytes());
    r.extend_from_slice(&0u32.to_le_bytes());
    r.extend_from_slice(&count.to_le_bytes());
    r.extend_from_slice(&count.to_le_bytes());
    r.extend_from_slice(&cd_size.to_le_bytes());
    r.extend_from_slice(&cd_offset.to_le_bytes());
    r
}

/// The ZIP64 end-of-central-directory locator.
pub fn end_locator64(pos2: u64) -> Vec<u8> {
    let mut l = Vec::with_capacity(SIZE_END_CENT_DIR64_LOCATOR);
    l.extend_from_slice(SIG_END64_LOCATOR);
    l.extend_from_slice(&0u32.to_le_bytes());
    l.extend_from_slice(&pos2.to_le_bytes());
    l.extend_from_slice(&1u32.to_le_bytes());
    l
}

/// The end-of-central-directory record with an empty comment.
pub fn end_record(count: u16, cd_size: u32, cd_offset: u32) -> Vec<u8> {
    let mut e = Vec::with_capacity(SIZE_END_CENT_DIR);
    e.extend_from_slice(SIG_END);
    e.extend_from_slice(&0u16.to_le_bytes());
    e.extend_from_slice(&0u16.to_le_bytes());
    e.extend_from_slice(&count.to_le_bytes());
    e.extend_from_slice(&count.to_le_bytes());
    e.extend_from_slice(&cd_size.to_le_bytes());
    e.extend_from_slice(&cd_offset.to_le_bytes());
    e.extend_from_slice(&0u16.to_le_bytes());
    e
}

/// The end records `_write_end_record` writes after the central directory: the ZIP64 end
/// record and locator when needed, then the end record.
pub fn end_records(
    count: u64,
    cd_size: u64,
    cd_offset: u64,
    pos2: u64,
) -> (Option<[Vec<u8>; 2]>, Vec<u8>) {
    let zip64 = (count > ZIP_FILECOUNT_LIMIT || cd_offset > ZIP64_LIMIT || cd_size > ZIP64_LIMIT)
        .then(|| [end_record64(count, cd_size, cd_offset), end_locator64(pos2)]);
    let end = if zip64.is_some() {
        end_record(
            count.min(0xFFFF) as u16,
            cd_size.min(0xFFFF_FFFF) as u32,
            cd_offset.min(0xFFFF_FFFF) as u32,
        )
    } else {
        end_record(count as u16, cd_size as u32, cd_offset as u32)
    };
    (zip64, end)
}

/// `ZipFile(w, "w", ZIP_DEFLATED)` + `writestr` per member + `close` on a seekable file,
/// written front to back (the bytes the header rewrite leaves), with a fixed timestamp of
/// 1980-01-01 00:00:00.
pub struct ZipWriter<W: Write> {
    w: W,
    offset: u64,
    central: Vec<u8>,
    count: u64,
    names: rustc_hash::FxHashSet<String>,
    /// `UserWarning`s `writestr` emits (a name written twice).
    pub warnings: Vec<String>,
}

impl<W: Write> ZipWriter<W> {
    pub fn new(w: W) -> ZipWriter<W> {
        ZipWriter {
            w,
            offset: 0,
            central: Vec::new(),
            count: 0,
            names: rustc_hash::FxHashSet::default(),
            warnings: Vec::new(),
        }
    }

    pub fn add(&mut self, d: &Deflated) -> Result<()> {
        if !self.names.insert(d.name.clone()) {
            self.warnings
                .push(format!("Duplicate name: {}", crate::py::repr_str(&d.name)));
        }
        let m = &d.info();
        let h = try_local_header(m, 0, m.crc, m.csize, m.file_size, m.local_zip64())?;
        let (c, extra) = try_central_entry(m, 0, self.offset)?;
        self.w.write_all(&h)?;
        self.w.write_all(&d.data)?;
        self.central.extend_from_slice(&c);
        self.central.extend_from_slice(m.name.as_bytes());
        self.central.extend_from_slice(&extra);
        self.offset += (h.len() + d.data.len()) as u64;
        self.count += 1;
        Ok(())
    }

    /// `ZipFile._write_end_record`.
    pub fn finish(mut self) -> Result<W> {
        let start = self.offset;
        self.w.write_all(&self.central)?;
        let size = self.central.len() as u64;
        let (zip64, end) = end_records(self.count, size, start, start + size);
        for r in zip64.iter().flatten() {
            self.w.write_all(r)?;
        }
        self.w.write_all(&end)?;
        self.w.flush()?;
        Ok(self.w)
    }
}

/// `f` over `items` on the shared scheduler ([`crate::xml::map_largest_first`]) with the
/// shared worker policy ([`crate::xml::default_parse_workers`]); `parallel = false` is serial.
pub fn par_map<T: Sync, R: Send>(
    items: &[T],
    parallel: bool,
    weight: impl Fn(&T) -> u64,
    f: impl Fn(&T) -> R + Sync,
) -> Vec<R> {
    let workers = if parallel {
        crate::xml::default_parse_workers()
    } else {
        1
    };
    par_map_on(items, workers, weight, f)
}

/// [`par_map`] on a given number of threads.
pub fn par_map_on<T: Sync, R: Send>(
    items: &[T],
    workers: usize,
    weight: impl Fn(&T) -> u64,
    f: impl Fn(&T) -> R + Sync,
) -> Vec<R> {
    crate::xml::map_largest_first(
        items,
        workers,
        2,
        |t| usize::try_from(weight(t)).unwrap_or(usize::MAX),
        f,
    )
}

/// Give back to the system the memory pages that lie wholly inside `bytes`, which the caller
/// does not read again. Linux only: elsewhere the pages stay with the process until the
/// allocator returns them.
pub fn release_pages(bytes: &mut [u8]) {
    #[cfg(target_os = "linux")]
    {
        // SAFETY: sysconf and madvise take no pointers the caller has not been given. The range
        // is private memory of this process wholly inside `bytes`, so no other allocation
        // loses its contents, and `&mut` says nothing reads these bytes meanwhile.
        unsafe {
            let page = libc::sysconf(libc::_SC_PAGESIZE).max(1) as usize;
            let start = (bytes.as_ptr() as usize).next_multiple_of(page);
            let end = (bytes.as_ptr() as usize + bytes.len()) / page * page;
            if end > start {
                libc::madvise(start as *mut libc::c_void, end - start, libc::MADV_DONTNEED);
            }
        }
    }
    #[cfg(not(target_os = "linux"))]
    let _ = bytes;
}

/// Ask that the pages wholly inside `len` bytes from `ptr` be backed by small pages, so that
/// filling them one step at a time takes memory one step at a time, and not two megabytes at the
/// first byte of each. Linux only; the contents of the memory are not touched.
pub fn small_pages(ptr: *mut u8, len: usize) {
    #[cfg(target_os = "linux")]
    {
        // SAFETY: sysconf takes no pointer and MADV_NOHUGEPAGE changes a flag of the mapping,
        // never the bytes in it; an address that is not mapped makes madvise fail, harmlessly.
        unsafe {
            let page = libc::sysconf(libc::_SC_PAGESIZE).max(1) as usize;
            let start = (ptr as usize).next_multiple_of(page);
            let end = (ptr as usize + len) / page * page;
            if end > start {
                libc::madvise(
                    start as *mut libc::c_void,
                    end - start,
                    libc::MADV_NOHUGEPAGE,
                );
            }
        }
    }
    #[cfg(not(target_os = "linux"))]
    let _ = (ptr, len);
}

/// R15: archives of at least this many members are inflated and deflated in parallel.
pub const PARALLEL_MEMBERS: usize = crate::xml::PARALLEL_MIN_PARTS;

/// What a save deflates ahead of its writes, in bytes of input: the deflated members wait in
/// memory until the stream has taken them, so this is what a save holds above the package.
pub const SAVE_WINDOW_BYTES: u64 = 16 << 20;

/// The threads a save with `bytes` to deflate uses, of `cores`. Each active worker owns a
/// compressor and serialization buffers, so cap the number even on machines with many cores.
pub fn save_workers(bytes: u64, cores: usize) -> usize {
    let limit = if bytes < 256 << 10 { 2 } else { 4 };
    cores.min(limit)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reused_compressor_matches_fresh_streams() {
        let mut deflater = Deflater::default();
        let noise: Vec<_> = (0u32..40_000)
            .flat_map(|i| i.wrapping_mul(2_654_435_761).to_le_bytes())
            .collect();
        for data in [noise.as_slice(), b"", b"ZIP member", noise.as_slice()] {
            assert_eq!(deflater.split(data), deflate_split(data));
        }
    }

    #[test]
    fn large_saves_bound_parallel_compressors() {
        assert_eq!(save_workers((256 << 10) - 1, 8), 2);
        assert_eq!(save_workers(512 << 10, 8), 4);
        assert_eq!(save_workers(16 << 20, 32), 4);
    }

    #[test]
    fn overlong_member_name_is_rejected_before_writing() {
        let ok = Deflated::new(&"x".repeat(usize::from(u16::MAX)), b"a");
        assert!(try_local_header(&ok.info(), 0, 0, 0, 1, false).is_ok());
        assert!(try_central_entry(&ok.info(), 0, 0).is_ok());

        let over = Deflated::new(&"x".repeat(usize::from(u16::MAX) + 1), b"a");
        assert!(try_local_header(&over.info(), 0, 0, 0, 1, false).is_err());
        assert!(try_central_entry(&over.info(), 0, 0).is_err());

        let mut writer = ZipWriter::new(Vec::new());
        assert!(writer.add(&over).is_err());
    }
}
