use std::io;

use flate2::{Compress, Compression, FlushCompress, Status};

use super::*;
use crate::opc::zipio::{
    SIG_CENTRAL, SIG_END, SIG_END64, SIG_END64_LOCATOR, SIZE_CENTRAL_DIR, ZIP_FILECOUNT_LIMIT,
    ZipMode, deflate_bound,
};

const LOCAL_TIME_DATE: [u8; 4] = [0, 0, 0x21, 0];

struct Member {
    name: Vec<u8>,
    flags: u16,
    method: u16,
    crc: u32,
    size: u32,
    payload: Vec<u8>,
    descriptor: Option<bool>,
    local_flags: Option<u16>,
    local_name: Option<Vec<u8>>,
    local_method: Option<u16>,
    local_crc: Option<u32>,
    local_csize: Option<u32>,
    local_size: Option<u32>,
    local_extra: Vec<u8>,
    central_csize: Option<u32>,
    central_size: Option<u32>,
    central_extra: Vec<u8>,
}

impl Member {
    fn new(name: &str, method: u16, payload: Vec<u8>, data: &[u8]) -> Member {
        Member {
            name: name.as_bytes().to_vec(),
            flags: if name.is_ascii() { 0 } else { 0x0800 },
            method,
            crc: crc32fast::hash(data),
            size: data.len() as u32,
            payload,
            descriptor: None,
            local_flags: None,
            local_name: None,
            local_method: None,
            local_crc: None,
            local_csize: None,
            local_size: None,
            local_extra: Vec::new(),
            central_csize: None,
            central_size: None,
            central_extra: Vec::new(),
        }
    }

    fn stored(name: &str, data: &[u8]) -> Member {
        Member::new(name, STORED, data.to_vec(), data)
    }

    fn deflated(name: &str, data: &[u8]) -> Member {
        Member::new(name, DEFLATED, deflate_level1(data), data)
    }
}

fn deflate_level1(data: &[u8]) -> Vec<u8> {
    let mut compress = Compress::new(Compression::new(1), false);
    let mut out = Vec::with_capacity(deflate_bound(data.len()));
    loop {
        let consumed = compress.total_in() as usize;
        let status = compress
            .compress_vec(&data[consumed..], &mut out, FlushCompress::Finish)
            .unwrap();
        if status == Status::StreamEnd {
            return out;
        }
        out.reserve(64);
    }
}

fn put16(out: &mut Vec<u8>, v: u16) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn put32(out: &mut Vec<u8>, v: u32) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn put64(out: &mut Vec<u8>, v: u64) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn zip(members: &[Member]) -> Vec<u8> {
    zip_with(members, false)
}

fn zip_with(members: &[Member], zip64_end: bool) -> Vec<u8> {
    let mut out = Vec::new();
    let mut offsets = Vec::new();
    for m in members {
        offsets.push(out.len() as u32);
        let described = m.descriptor.is_some();
        let flags = m
            .local_flags
            .unwrap_or(m.flags | if described { 8 } else { 0 });
        out.extend_from_slice(SIG_FILE);
        out.extend_from_slice(&[20, 0]);
        put16(&mut out, flags);
        put16(&mut out, m.local_method.unwrap_or(m.method));
        out.extend_from_slice(&LOCAL_TIME_DATE);
        put32(
            &mut out,
            m.local_crc.unwrap_or(if described { 0 } else { m.crc }),
        );
        let csize = if described { 0 } else { m.payload.len() as u32 };
        put32(&mut out, m.local_csize.unwrap_or(csize));
        put32(
            &mut out,
            m.local_size.unwrap_or(if described { 0 } else { m.size }),
        );
        let local_name = m.local_name.as_ref().unwrap_or(&m.name);
        put16(&mut out, local_name.len() as u16);
        put16(&mut out, m.local_extra.len() as u16);
        out.extend_from_slice(local_name);
        out.extend_from_slice(&m.local_extra);
        out.extend_from_slice(&m.payload);
        if let Some(signed) = m.descriptor {
            if signed {
                out.extend_from_slice(b"PK\x07\x08");
            }
            put32(&mut out, m.crc);
            put32(&mut out, m.payload.len() as u32);
            put32(&mut out, m.size);
        }
    }
    let cd_start = out.len();
    for (m, offset) in members.iter().zip(&offsets) {
        out.extend_from_slice(SIG_CENTRAL);
        out.extend_from_slice(&[20, 3, 20, 0]);
        put16(
            &mut out,
            m.flags | if m.descriptor.is_some() { 8 } else { 0 },
        );
        put16(&mut out, m.method);
        out.extend_from_slice(&LOCAL_TIME_DATE);
        put32(&mut out, m.crc);
        put32(&mut out, m.central_csize.unwrap_or(m.payload.len() as u32));
        put32(&mut out, m.central_size.unwrap_or(m.size));
        put16(&mut out, m.name.len() as u16);
        put16(&mut out, m.central_extra.len() as u16);
        put16(&mut out, 0);
        put16(&mut out, 0);
        put16(&mut out, 0);
        put32(&mut out, 0);
        put32(&mut out, *offset);
        out.extend_from_slice(&m.name);
        out.extend_from_slice(&m.central_extra);
    }
    let cd_size = out.len() - cd_start;
    if zip64_end {
        let record = out.len() as u64;
        out.extend_from_slice(SIG_END64);
        put64(&mut out, 44);
        put16(&mut out, 45);
        put16(&mut out, 45);
        put32(&mut out, 0);
        put32(&mut out, 0);
        put64(&mut out, members.len() as u64);
        put64(&mut out, members.len() as u64);
        put64(&mut out, cd_size as u64);
        put64(&mut out, cd_start as u64);
        out.extend_from_slice(SIG_END64_LOCATOR);
        put32(&mut out, 0);
        put64(&mut out, record);
        put32(&mut out, 1);
    }
    out.extend_from_slice(SIG_END);
    put16(&mut out, 0);
    put16(&mut out, 0);
    if zip64_end {
        put16(&mut out, 0xFFFF);
        put16(&mut out, 0xFFFF);
        put32(&mut out, 0xFFFF_FFFF);
        put32(&mut out, 0xFFFF_FFFF);
    } else {
        put16(&mut out, members.len() as u16);
        put16(&mut out, members.len() as u16);
        put32(&mut out, cd_size as u32);
        put32(&mut out, cd_start as u32);
    }
    put16(&mut out, 0);
    out
}

fn noise(len: usize) -> Vec<u8> {
    (0..len as u32)
        .map(|i| (i.wrapping_mul(2_654_435_761) >> 24) as u8)
        .collect()
}

fn payload<'a>(bytes: &'a [u8], archive: &ZipArchive<'_>, index: usize) -> &'a [u8] {
    let entry = &archive.entries[index];
    let start = route(archive, entry)
        .unwrap()
        .expect("a member that is copied as it is") as usize;
    &bytes[start..start + entry.compress_size as usize]
}

fn copy<'a>(archive: &'a ZipArchive<'a>, index: usize, name: &'a str) -> WriteMember<'a> {
    WriteMember::Copy {
        archive,
        index,
        name,
    }
}

fn assert_bad_zip<T: std::fmt::Debug>(result: Result<T>, needle: &str) {
    match result {
        Err(Error::BadZip(message)) => {
            assert!(message.contains(needle), "{message} lacks {needle}")
        }
        other => panic!("expected BadZip containing {needle:?}, got {other:?}"),
    }
}

#[test]
fn copies_raw_payloads_and_deflates_changed_members() {
    let big = noise(5000);
    let src = zip(&[
        Member::stored("a.txt", b"hello"),
        Member::stored("empty.bin", b""),
        Member::deflated("d.xml", &big),
        Member::stored("é/ü.txt", b"unicode"),
        Member::deflated("tail.xml", b"<a/>"),
    ]);
    let archive = ZipArchive::new(&src).unwrap();
    let new_bytes = b"<replacement/>".repeat(40);
    let members = [
        copy(&archive, 0, "a.txt"),
        WriteMember::Deflate {
            name: "mid.xml",
            bytes: &new_bytes,
        },
        copy(&archive, 2, "renamed/d.xml"),
        copy(&archive, 3, "plain.txt"),
        copy(&archive, 1, "empty.bin"),
        copy(&archive, 3, "ü/é.txt"),
    ];
    let out = write(Vec::new(), &members).unwrap();
    assert_eq!(out, write(Vec::new(), &members).unwrap());

    let result = ZipArchive::new(&out).unwrap();
    let names: Vec<_> = result.names().collect();
    assert_eq!(
        names,
        [
            "a.txt",
            "mid.xml",
            "renamed/d.xml",
            "plain.txt",
            "empty.bin",
            "ü/é.txt"
        ]
    );
    for (new, old) in [(0, 0), (2, 2), (3, 3), (4, 1), (5, 3)] {
        let (src_entry, out_entry) = (&archive.entries[old], &result.entries[new]);
        assert_eq!(out_entry.method, src_entry.method);
        assert_eq!(out_entry.crc, src_entry.crc);
        assert_eq!(out_entry.file_size, src_entry.file_size);
        assert_eq!(
            payload(&out, &result, new),
            payload(&src, &archive, old),
            "raw payload of {}",
            out_entry.name
        );
        assert_eq!(result.read(new).unwrap(), archive.read(old).unwrap());
    }
    let changed = &result.entries[1];
    assert_eq!(changed.method, DEFLATED);
    assert_eq!(changed.crc, crc32fast::hash(&new_bytes));
    assert_eq!(changed.file_size, new_bytes.len() as u64);
    assert!(changed.compress_size < changed.file_size);
    assert_eq!(result.read(1).unwrap(), new_bytes);
    assert_eq!(result.entries[0].flag_bits & FLAG_UTF_FILENAME, 0);
    assert_eq!(result.entries[3].flag_bits & FLAG_UTF_FILENAME, 0);
    assert_ne!(result.entries[5].flag_bits & FLAG_UTF_FILENAME, 0);
    assert_eq!(result.entries[4].file_size, 0);

    for entry in &result.entries {
        let local = entry.header_offset as usize;
        assert_eq!(&out[local + 10..local + 14], &LOCAL_TIME_DATE);
        assert_eq!(u16_at(&out, local + 6) & FLAG_DATA_DESCRIPTOR, 0);
    }
}

#[test]
fn copies_from_two_archives_in_the_order_given() {
    let first = zip(&[Member::stored("x", b"1"), Member::deflated("y", b"22")]);
    let second = zip(&[
        Member::deflated("z", &noise(900)),
        Member::stored("w", b"3"),
    ]);
    let (a, b) = (
        ZipArchive::new(&first).unwrap(),
        ZipArchive::new(&second).unwrap(),
    );
    let out = write(
        Vec::new(),
        &[copy(&b, 1, "w"), copy(&a, 1, "y"), copy(&b, 0, "z")],
    )
    .unwrap();
    let result = ZipArchive::new(&out).unwrap();
    assert_eq!(result.names().collect::<Vec<_>>(), ["w", "y", "z"]);
    assert_eq!(result.read(0).unwrap(), b"3");
    assert_eq!(result.read(1).unwrap(), b"22");
    assert_eq!(result.read(2).unwrap(), noise(900));
}

#[test]
fn local_and_central_crc_must_agree() {
    let mut m = Member::stored("a", b"hello");
    m.local_crc = Some(m.crc ^ 1);
    let src = zip(&[m]);
    let archive = ZipArchive::new(&src).unwrap();
    assert_bad_zip(write(Vec::new(), &[copy(&archive, 0, "a")]), "CRC or sizes");
}

#[test]
fn local_and_central_sizes_must_agree() {
    let mut m = Member::deflated("a", &noise(300));
    m.local_size = Some(m.size + 1);
    let src = zip(&[m]);
    let archive = ZipArchive::new(&src).unwrap();
    assert_bad_zip(write(Vec::new(), &[copy(&archive, 0, "a")]), "CRC or sizes");
}

#[test]
fn local_method_flags_and_name_must_agree() {
    let mut method = Member::deflated("a", b"xx");
    method.local_method = Some(STORED);
    let mut flags = Member::deflated("a", b"xx");
    flags.local_flags = Some(0x0002);
    let mut name = Member::stored("a", b"xx");
    name.local_name = Some(b"b".to_vec());
    for member in [method, flags, name] {
        let src = zip(&[member]);
        let archive = ZipArchive::new(&src).unwrap();
        assert!(write(Vec::new(), &[copy(&archive, 0, "a")]).is_err());
    }
}

#[test]
fn damaged_stored_payload_keeps_the_advertised_crc() {
    let mut src = zip(&[Member::stored("a", b"hello world")]);
    let at = src.windows(11).position(|w| w == b"hello world").unwrap();
    src[at] ^= 0xFF;
    let archive = ZipArchive::new(&src).unwrap();
    assert_bad_zip(archive.read(0), "Bad CRC-32");
    let out = write(Vec::new(), &[copy(&archive, 0, "a")]).unwrap();
    let result = ZipArchive::new(&out).unwrap();
    assert_eq!(result.entries[0].crc, crc32fast::hash(b"hello world"));
    assert_bad_zip(result.read(0), "Bad CRC-32");
}

fn described(signed: bool, data: &[u8]) -> Member {
    let mut m = Member::deflated("d.xml", data);
    m.descriptor = Some(signed);
    m
}

#[test]
fn descriptor_members_are_decoded_and_rewritten_with_complete_headers() {
    for signed in [true, false] {
        let data = b"<descriptor/>".repeat(30);
        let src = zip(&[described(signed, &data), Member::stored("after", b"x")]);
        let archive = ZipArchive::new(&src).unwrap();
        assert!(route(&archive, &archive.entries[0]).unwrap().is_none());
        let out = write(
            Vec::new(),
            &[copy(&archive, 0, "d.xml"), copy(&archive, 1, "after")],
        )
        .unwrap();
        let result = ZipArchive::new(&out).unwrap();
        assert_eq!(result.read(0).unwrap(), data);
        let entry = &result.entries[0];
        let local = entry.header_offset as usize;
        assert_eq!(u16_at(&out, local + 6) & FLAG_DATA_DESCRIPTOR, 0);
        assert_eq!(u32_at(&out, local + 14), crc32fast::hash(&data));
        assert_eq!(u32_at(&out, local + 18) as u64, entry.compress_size);
        assert_eq!(u32_at(&out, local + 22) as usize, data.len());
        assert_eq!(entry.flag_bits & FLAG_DATA_DESCRIPTOR, 0);
        assert_eq!(result.entries.len(), 2);
    }
}

#[test]
fn a_descriptor_flag_only_in_the_local_header_sends_the_member_through_the_fallback() {
    let mut m = Member::deflated("a", b"<local-flag/>");
    m.local_flags = Some(FLAG_DATA_DESCRIPTOR);
    let src = zip(&[m]);
    let archive = ZipArchive::new(&src).unwrap();
    assert!(route(&archive, &archive.entries[0]).unwrap().is_none());
    let out = write(Vec::new(), &[copy(&archive, 0, "a")]).unwrap();
    assert_eq!(
        ZipArchive::new(&out).unwrap().read(0).unwrap(),
        b"<local-flag/>"
    );
}

#[test]
fn a_descriptor_member_that_decodes_to_the_wrong_length_is_an_error() {
    let data = b"<short/>".repeat(10);
    let mut m = described(false, &data);
    m.size += 7;
    let src = zip(&[m]);
    let archive = ZipArchive::new(&src).unwrap();
    assert_eq!(
        archive.read(0).unwrap(),
        data,
        "the reader itself accepts it"
    );
    assert_bad_zip(write(Vec::new(), &[copy(&archive, 0, "a")]), "decoded to");
}

#[test]
fn a_bad_crc_in_a_descriptor_member_fails_the_fallback() {
    let mut m = described(true, b"<descriptor/>");
    m.crc ^= 1;
    let src = zip(&[m]);
    let archive = ZipArchive::new(&src).unwrap();
    assert_bad_zip(
        write(Vec::new(), &[copy(&archive, 0, "d.xml")]),
        "Bad CRC-32",
    );
}

fn zip64_extra(values: &[u64]) -> Vec<u8> {
    let mut extra = Vec::new();
    put16(&mut extra, 1);
    put16(&mut extra, 8 * values.len() as u16);
    for v in values {
        put64(&mut extra, *v);
    }
    extra
}

#[test]
fn zip64_member_fields_fall_back_even_when_small() {
    let data = b"<zip64/>".repeat(20);
    let mut forced = Member::deflated("forced.xml", &data);
    forced.local_csize = Some(SENTINEL32);
    forced.local_size = Some(SENTINEL32);
    forced.local_extra = zip64_extra(&[data.len() as u64, forced.payload.len() as u64]);

    let mut central = Member::deflated("central.xml", &data);
    central.central_csize = Some(SENTINEL32);
    central.central_size = Some(SENTINEL32);
    central.central_extra = zip64_extra(&[data.len() as u64, central.payload.len() as u64]);
    central.local_csize = Some(SENTINEL32);
    central.local_size = Some(SENTINEL32);
    central.local_extra = central.central_extra.clone();

    let mut central_only = Member::deflated("central-only.xml", &data);
    central_only.central_csize = Some(SENTINEL32);
    central_only.central_size = Some(SENTINEL32);
    central_only.central_extra =
        zip64_extra(&[data.len() as u64, central_only.payload.len() as u64]);

    let src = zip_with(
        &[forced, central, Member::stored("plain", b"p"), central_only],
        true,
    );
    let archive = ZipArchive::new(&src).unwrap();
    assert!(route(&archive, &archive.entries[0]).unwrap().is_none());
    assert!(route(&archive, &archive.entries[1]).unwrap().is_none());
    assert!(
        route(&archive, &archive.entries[2]).unwrap().is_some(),
        "an archive-level ZIP64 record alone keeps the raw copy"
    );
    assert!(
        route(&archive, &archive.entries[3]).unwrap().is_none(),
        "ZIP64 sentinels in the central record send the member through the fallback"
    );
    let out = write(
        Vec::new(),
        &[
            copy(&archive, 0, "forced.xml"),
            copy(&archive, 1, "central.xml"),
            copy(&archive, 2, "plain"),
            copy(&archive, 3, "central-only.xml"),
        ],
    )
    .unwrap();
    let result = ZipArchive::new(&out).unwrap();
    for i in [0, 1, 3] {
        assert_eq!(result.read(i).unwrap(), data);
        let entry = &result.entries[i];
        let local = entry.header_offset as usize;
        assert_eq!(u32_at(&out, local + 18) as u64, entry.compress_size);
        assert_eq!(u32_at(&out, local + 22) as usize, data.len());
        assert_eq!(
            u16_at(&out, local + 28),
            0,
            "no ZIP64 extra on a small member"
        );
    }
    assert_eq!(result.read(2).unwrap(), b"p");
}

fn zstd_frame(data: &[u8]) -> Vec<u8> {
    assert!(data.len() < 256);
    let mut frame = vec![0x28, 0xB5, 0x2F, 0xFD, 0x20, data.len() as u8];
    let header = ((data.len() as u32) << 3) | 1;
    frame.extend_from_slice(&header.to_le_bytes()[..3]);
    frame.extend_from_slice(data);
    frame
}

#[test]
fn a_readable_method_other_than_stored_and_deflate_is_decoded() {
    let data = b"zstandard raw block";
    let m = Member::new("z.txt", 93, zstd_frame(data), data);
    let src = zip(&[m]);
    let mode = ZipMode {
        zstd: true,
        ..ZipMode::default()
    };
    let archive = ZipArchive::with_mode(&src, mode).unwrap();
    assert_eq!(archive.read(0).unwrap(), data);
    let out = write(Vec::new(), &[copy(&archive, 0, "z.txt")]).unwrap();
    let result = ZipArchive::new(&out).unwrap();
    assert_eq!(result.entries[0].method, DEFLATED);
    assert_eq!(result.read(0).unwrap(), data);

    let without = ZipArchive::new(&src).unwrap();
    assert!(matches!(
        write(Vec::new(), &[copy(&without, 0, "z.txt")]),
        Err(Error::NotImplemented(_))
    ));
}

#[test]
fn unsupported_encrypted_and_patched_members_are_errors() {
    let mut unknown = Member::stored("a", b"x");
    unknown.method = 99;
    let mut encrypted = Member::deflated("a", b"xx");
    encrypted.flags |= FLAG_ENCRYPTED;
    let mut patched = Member::deflated("a", b"xx");
    patched.flags |= FLAG_COMPRESSED_PATCH;
    for member in [unknown, encrypted, patched] {
        let src = zip(&[member]);
        let archive = ZipArchive::new(&src).unwrap();
        assert!(write(Vec::new(), &[copy(&archive, 0, "a")]).is_err());
    }
}

#[test]
fn payloads_outside_their_slot_are_rejected() {
    let mut truncated = Member::stored("a", b"hello");
    truncated.local_csize = Some(1000);
    truncated.local_size = Some(1000);
    truncated.central_csize = Some(1000);
    truncated.central_size = Some(1000);
    let src = zip(&[truncated]);
    let archive = ZipArchive::new(&src).unwrap();
    assert!(write(Vec::new(), &[copy(&archive, 0, "a")]).is_err());

    let mut overlapping = Member::stored("a", b"hello");
    overlapping.local_csize = Some(40);
    overlapping.local_size = Some(40);
    overlapping.central_csize = Some(40);
    overlapping.central_size = Some(40);
    let src = zip(&[overlapping, Member::stored("b", &noise(100))]);
    let archive = ZipArchive::new(&src).unwrap();
    assert_bad_zip(write(Vec::new(), &[copy(&archive, 0, "a")]), "Overlapped");
}

#[test]
fn stored_members_need_equal_sizes() {
    let mut m = Member::stored("a", b"hello");
    m.central_size = Some(9);
    m.local_size = Some(9);
    let src = zip(&[m]);
    let archive = ZipArchive::new(&src).unwrap();
    assert_bad_zip(
        write(Vec::new(), &[copy(&archive, 0, "a")]),
        "Stored member",
    );
}

#[test]
fn invalid_member_lists_write_nothing() {
    let src = zip(&[Member::stored("a", b"1")]);
    let archive = ZipArchive::new(&src).unwrap();
    let long = "n".repeat(usize::from(u16::MAX) + 1);
    let cases: Vec<Vec<WriteMember<'_>>> = vec![
        vec![copy(&archive, 0, "dup"), copy(&archive, 0, "dup")],
        vec![
            copy(&archive, 0, "dup"),
            WriteMember::Deflate {
                name: "dup",
                bytes: b"",
            },
        ],
        vec![copy(&archive, 1, "a")],
        vec![copy(&archive, 0, "nul\0name")],
        vec![copy(&archive, 0, &long)],
    ];
    for members in &cases {
        let mut sink = Vec::new();
        assert!(write(&mut sink, members).is_err());
        assert!(sink.is_empty(), "bytes written before the check failed");
    }
    let longest = "n".repeat(usize::from(u16::MAX));
    assert!(write(Vec::new(), &[copy(&archive, 0, &longest)]).is_ok());
}

/// A sink whose writes fail after `0` bytes; its flush always succeeds.
#[derive(Debug)]
struct FailWrites(usize);

impl Write for FailWrites {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        if self.0 == 0 {
            return Err(io::Error::other("write failed"));
        }
        let n = buf.len().min(self.0);
        self.0 -= n;
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// A sink that takes every write and fails the flush.
#[derive(Debug)]
struct FailFlush;

impl Write for FailFlush {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        Ok(buf.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Err(io::Error::other("flush failed"))
    }
}

fn io_message(outcome: Result<impl std::fmt::Debug>) -> String {
    match outcome {
        Err(Error::Io(e)) => e.to_string(),
        other => panic!("not an I/O error: {other:?}"),
    }
}

#[test]
fn a_failing_sink_fails_the_write_at_every_byte_with_its_own_error() {
    let src = zip(&[
        Member::stored("a", b"hello"),
        Member::deflated("b", &noise(700)),
    ]);
    let archive = ZipArchive::new(&src).unwrap();
    let members = [
        copy(&archive, 0, "a"),
        WriteMember::Deflate {
            name: "c",
            bytes: b"changed",
        },
        copy(&archive, 1, "b"),
    ];
    let total = write(Vec::new(), &members).unwrap().len();
    for limit in 0..total {
        let message = io_message(write(FailWrites(limit), &members));
        assert_eq!(message, "write failed", "limit {limit}");
    }
    assert!(write(FailWrites(total), &members).is_ok());
}

#[test]
fn a_failing_flush_is_the_error_of_the_write() {
    let src = zip(&[Member::stored("a", b"hello")]);
    let archive = ZipArchive::new(&src).unwrap();
    let message = io_message(write(FailFlush, &[copy(&archive, 0, "a")]));
    assert_eq!(message, "flush failed");
}

#[test]
fn output_zip64_thresholds_follow_the_member_metadata() {
    let small = MemberInfo {
        name: "small".into(),
        crc: 1,
        file_size: 10,
        csize: 8,
    };
    let mut out = Out::new(Vec::new());
    out.offset = ZIP64_LIMIT + 1;
    out.begin(&small, 0, STORED, false).unwrap();
    assert_eq!(
        u32_at(&out.central, 42),
        SENTINEL32,
        "the offset moves to the extra field"
    );
    let extra = &out.central[SIZE_CENTRAL_DIR + 5..];
    assert_eq!(u16_at(extra, 0), 1);
    assert_eq!(u64_at_test(extra, 4), ZIP64_LIMIT + 1);

    let huge = MemberInfo {
        name: "huge".into(),
        crc: 1,
        file_size: 3 << 30,
        csize: 3 << 30,
    };
    let mut out = Out::new(Vec::new());
    out.begin(&huge, 0, DEFLATED, huge.local_zip64()).unwrap();
    let local = &out.w;
    assert_eq!(u32_at(local, 18), SENTINEL32);
    assert_eq!(u32_at(local, 22), SENTINEL32);
    assert_eq!(u32_at(&out.central, 20), SENTINEL32);
    assert_eq!(u32_at(&out.central, 24), SENTINEL32);

    let mut out = Out::new(Vec::new());
    for i in 0..=ZIP_FILECOUNT_LIMIT {
        let info = MemberInfo::new(&i.to_string(), 0);
        out.begin(&info, 0, STORED, false).unwrap();
    }
    let bytes = out.finish().unwrap();
    assert!(bytes.windows(4).any(|w| w == SIG_END64));
    assert!(ZipArchive::new(&bytes).is_ok());
}

fn u64_at_test(b: &[u8], at: usize) -> u64 {
    u64::from_le_bytes(b[at..at + 8].try_into().unwrap())
}

#[test]
fn a_file_source_copies_the_same_bytes_in_chunks() {
    let big = noise(3 * COPY_CHUNK / 2 + 123);
    let src = zip(&[
        Member::stored("big.bin", &big),
        Member::deflated("x.xml", &noise(2000)),
        Member::stored("small", b"s"),
    ]);
    let path = std::env::temp_dir().join(format!("fp8-passthrough-{}.zip", std::process::id()));
    std::fs::write(&path, &src).unwrap();
    let file = std::fs::File::open(&path).unwrap();
    let from_file = ZipArchive::with_file_hook(&file, ZipMode::default(), &mut |_| Ok(())).unwrap();
    let from_memory = ZipArchive::new(&src).unwrap();
    let names = ["big.bin", "x.xml", "small"];
    let members = |archive| {
        (0..3)
            .map(|i| copy(archive, i, names[i]))
            .collect::<Vec<_>>()
    };
    let a = write(Vec::new(), &members(&from_file)).unwrap();
    let b = write(Vec::new(), &members(&from_memory)).unwrap();
    assert_eq!(a, b);
    let result = ZipArchive::new(&a).unwrap();
    assert_eq!(result.read(0).unwrap(), big);

    let shortened = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
    let last_payload_end = from_file.entries[2].end_offset as u64;
    shortened.set_len(last_payload_end - 1).unwrap();
    let outcome = write(Vec::new(), &members(&from_file));
    std::fs::remove_file(&path).unwrap();
    assert!(matches!(outcome, Err(Error::Eof(_))), "{outcome:?}");
}
