//! Media selection, output names and the streaming extraction, on archives written by hand.

use std::fs::File;
use std::io;
use std::path::{Path, PathBuf};

use super::lean::LeanIndex;
use super::media::{Created, check_name, first_taken, natural_name, output_names};
use super::tests::{Builder, builder, slide};
use super::{FastError, MAX_EXTRACT_BYTES, MediaError};
use crate::opc::zipio::{StreamError, ZipArchive, deflate};

const STORED: u16 = 0;
const DEFLATED: u16 = 8;

/// A member exactly as the test wants it written: what is declared may differ from the data.
#[derive(Clone)]
struct Raw {
    name: Vec<u8>,
    flags: u16,
    method: u16,
    crc: u32,
    size: u64,
    comp_size: u64,
    data: Vec<u8>,
    zip64: bool,
    descriptor: bool,
    central_extra: Vec<u8>,
}

impl Raw {
    fn stored(name: &str, data: &[u8]) -> Raw {
        Raw {
            name: name.as_bytes().to_vec(),
            flags: 0,
            method: STORED,
            crc: crc32fast::hash(data),
            size: data.len() as u64,
            comp_size: data.len() as u64,
            data: data.to_vec(),
            zip64: false,
            descriptor: false,
            central_extra: Vec::new(),
        }
    }

    fn deflated(name: &str, data: &[u8]) -> Raw {
        let packed = deflate(data);
        Raw {
            method: DEFLATED,
            comp_size: packed.len() as u64,
            data: packed,
            ..Raw::stored(name, data)
        }
    }
}

fn raw_zip(members: &[Raw]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut central = Vec::new();
    for m in members {
        let at = out.len() as u32;
        let flags = m.flags | if m.descriptor { 0x08 } else { 0 };
        out.extend_from_slice(b"PK\x03\x04");
        out.extend_from_slice(&20u16.to_le_bytes());
        out.extend_from_slice(&flags.to_le_bytes());
        out.extend_from_slice(&m.method.to_le_bytes());
        out.extend_from_slice(&[0, 0, 0x21, 0]);
        let (crc, comp, size) = if m.descriptor {
            (0, 0, 0)
        } else {
            (m.crc, m.comp_size as u32, m.size as u32)
        };
        out.extend_from_slice(&crc.to_le_bytes());
        out.extend_from_slice(&comp.to_le_bytes());
        out.extend_from_slice(&size.to_le_bytes());
        out.extend_from_slice(&(m.name.len() as u16).to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(&m.name);
        out.extend_from_slice(&m.data);
        if m.descriptor {
            out.extend_from_slice(b"PK\x07\x08");
            out.extend_from_slice(&m.crc.to_le_bytes());
            out.extend_from_slice(&(m.comp_size as u32).to_le_bytes());
            out.extend_from_slice(&(m.size as u32).to_le_bytes());
        }
        let mut extra: Vec<u8> = if m.zip64 {
            let mut e = vec![1, 0, 16, 0];
            e.extend_from_slice(&m.size.to_le_bytes());
            e.extend_from_slice(&m.comp_size.to_le_bytes());
            e
        } else {
            Vec::new()
        };
        extra.extend_from_slice(&m.central_extra);
        let (comp, size) = if m.zip64 {
            (0xFFFF_FFFF, 0xFFFF_FFFF)
        } else {
            (m.comp_size as u32, m.size as u32)
        };
        central.extend_from_slice(b"PK\x01\x02");
        central.extend_from_slice(&20u16.to_le_bytes());
        central.extend_from_slice(&20u16.to_le_bytes());
        central.extend_from_slice(&flags.to_le_bytes());
        central.extend_from_slice(&m.method.to_le_bytes());
        central.extend_from_slice(&[0, 0, 0x21, 0]);
        central.extend_from_slice(&m.crc.to_le_bytes());
        central.extend_from_slice(&comp.to_le_bytes());
        central.extend_from_slice(&size.to_le_bytes());
        central.extend_from_slice(&(m.name.len() as u16).to_le_bytes());
        central.extend_from_slice(&(extra.len() as u16).to_le_bytes());
        central.extend_from_slice(&[0; 2 + 2 + 2 + 4]);
        central.extend_from_slice(&at.to_le_bytes());
        central.extend_from_slice(&m.name);
        central.extend_from_slice(&extra);
    }
    let start = out.len() as u32;
    out.extend_from_slice(&central);
    out.extend_from_slice(b"PK\x05\x06\0\0\0\0");
    out.extend_from_slice(&(members.len() as u16).to_le_bytes());
    out.extend_from_slice(&(members.len() as u16).to_le_bytes());
    out.extend_from_slice(&(central.len() as u32).to_le_bytes());
    out.extend_from_slice(&start.to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes());
    out
}

fn payload(n: usize) -> Vec<u8> {
    let mut state = 0x2545_f491u32;
    (0..n)
        .map(|_| {
            state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            (state >> 24) as u8
        })
        .collect()
}

/// Streams member `at` of `bytes` and returns the bytes the sink saw and the outcome.
fn stream(bytes: &[u8], at: usize) -> (Vec<u8>, Result<(), StreamError>) {
    let zip = ZipArchive::new(bytes).unwrap();
    let mut seen = Vec::new();
    let outcome = zip.stream_member(at, &mut |chunk| {
        seen.extend_from_slice(chunk);
        Ok(())
    });
    (seen, outcome)
}

fn is_zip_error(outcome: &Result<(), StreamError>) -> bool {
    matches!(outcome, Err(StreamError::Zip(_)))
}

#[test]
fn stored_and_deflated_members_stream_as_they_read() {
    let data = payload(300_000);
    let text = "frame ".repeat(50_000).into_bytes();
    let zip = raw_zip(&[
        Raw::stored("a.bin", &data),
        Raw::deflated("b.bin", &data),
        Raw::deflated("c.txt", &text),
        Raw::deflated("empty", b""),
        Raw::stored("empty2", b""),
    ]);
    let archive = ZipArchive::new(&zip).unwrap();
    for at in 0..5 {
        let (seen, outcome) = stream(&zip, at);
        outcome.unwrap();
        assert_eq!(seen, archive.read(at).unwrap(), "member {at}");
    }
}

#[test]
fn a_data_descriptor_and_zip64_sizes_are_read_from_the_directory() {
    let data = payload(70_000);
    let mut described = Raw::deflated("d.bin", &data);
    described.descriptor = true;
    let mut big = Raw::deflated("e.bin", &data);
    big.zip64 = true;
    let zip = raw_zip(&[described, big]);
    for at in 0..2 {
        let (seen, outcome) = stream(&zip, at);
        outcome.unwrap();
        assert_eq!(seen, data);
    }
}

#[test]
fn a_member_longer_than_declared_stops_before_the_extra_bytes_are_written() {
    let data = payload(100_000);
    for (method, make) in [
        (STORED, Raw::stored as fn(&str, &[u8]) -> Raw),
        (DEFLATED, Raw::deflated),
    ] {
        let mut m = make("x.bin", &data);
        m.size = 70_000;
        if method == STORED {
            m.comp_size = 70_000;
        }
        let (seen, outcome) = stream(&raw_zip(&[m]), 0);
        assert!(is_zip_error(&outcome), "{method}: {outcome:?}");
        assert!(seen.len() <= 70_000, "{method}: {} bytes", seen.len());
        assert_eq!(seen, data[..seen.len()]);
    }
}

#[test]
fn a_member_shorter_than_declared_is_an_error() {
    let data = payload(10_000);
    let mut deflated = Raw::deflated("x.bin", &data);
    deflated.size += 1;
    assert!(is_zip_error(&stream(&raw_zip(&[deflated]), 0).1));

    let mut stored = Raw::stored("x.bin", &data);
    stored.size += 1;
    stored.comp_size += 1;
    assert!(is_zip_error(
        &stream(&raw_zip(&[stored, Raw::stored("y", b"y")]), 0).1
    ));
}

#[test]
fn a_bad_checksum_is_an_error_after_the_bytes_are_passed_on() {
    let data = payload(1_000);
    for make in [Raw::stored as fn(&str, &[u8]) -> Raw, Raw::deflated] {
        let mut m = make("x.bin", &data);
        m.crc ^= 1;
        let (_, outcome) = stream(&raw_zip(&[m]), 0);
        assert!(is_zip_error(&outcome), "{outcome:?}");
    }
}

#[test]
fn compressed_lengths_that_do_not_match_the_data_are_errors() {
    let data = payload(5_000);
    let mut long = Raw::deflated("x.bin", &data);
    let real = long.comp_size;
    long.comp_size += 4;
    let next = Raw::stored("next", b"next");
    assert!(
        is_zip_error(&stream(&raw_zip(&[long, next.clone()]), 0).1),
        "a length that runs into the next member"
    );

    let mut short = Raw::deflated("x.bin", &data);
    short.comp_size = real - 3;
    assert!(is_zip_error(&stream(&raw_zip(&[short, next.clone()]), 0).1));

    let mut trailing = Raw::deflated("x.bin", &data);
    trailing.data.extend_from_slice(b"junk");
    trailing.comp_size += 4;
    assert!(
        is_zip_error(&stream(&raw_zip(&[trailing, next]), 0).1),
        "data after the end of the stream"
    );
}

#[test]
fn other_methods_and_encrypted_members_are_errors() {
    let mut bzip = Raw::stored("x.bin", b"abc");
    bzip.method = 12;
    assert!(is_zip_error(&stream(&raw_zip(&[bzip]), 0).1));
    let mut locked = Raw::stored("x.bin", b"abc");
    locked.flags = 0x0001;
    assert!(is_zip_error(&stream(&raw_zip(&[locked]), 0).1));
}

#[test]
fn a_failing_sink_stops_the_stream_at_its_first_error() {
    let data = payload(300_000);
    let zip = raw_zip(&[Raw::deflated("x.bin", &data)]);
    let archive = ZipArchive::new(&zip).unwrap();
    let mut calls = 0;
    let outcome = archive.stream_member(0, &mut |_| {
        calls += 1;
        Err(io::Error::from(io::ErrorKind::StorageFull))
    });
    assert!(matches!(outcome, Err(StreamError::Sink(_))));
    assert_eq!(calls, 1);
}

#[test]
fn no_chunk_is_larger_than_the_buffers() {
    let data = payload(400_000);
    for m in [Raw::stored("a", &data), Raw::deflated("b", &data)] {
        let zip = raw_zip(&[m]);
        let archive = ZipArchive::new(&zip).unwrap();
        let mut largest = 0;
        archive
            .stream_member(0, &mut |chunk| {
                largest = largest.max(chunk.len());
                Ok(())
            })
            .unwrap();
        assert!(largest <= 1 << 16, "{largest}");
    }
}

#[test]
fn unsafe_member_names_are_refused() {
    for name in [
        "/abs.bin",
        "C:/x.bin",
        "a:b",
        "..\\x.bin",
        "a\\b",
        "../x.bin",
        "a/../x.bin",
        "./x.bin",
        "a/./x",
        "a//b",
        "a/%2e%2e/x",
        "%2E%2e/x",
        "a%2fb",
        "a%5Cb",
        "a%00b",
        "x\u{1}y",
        "tab\tname",
        "a/\u{7f}",
        "",
        "/",
    ] {
        assert!(check_name(name).is_err(), "{name:?}");
    }
    for name in [
        "ppt/media/a.png",
        "ppt/",
        "a b/c d.png",
        "[Content_Types].xml",
        "%41%zz",
        "100%",
    ] {
        assert!(check_name(name).is_ok(), "{name:?}");
    }
}

#[test]
fn flattened_names_escape_and_refuse() {
    assert_eq!(
        natural_name("/ppt/media/image 1é.png").unwrap(),
        "image%201%C3%A9.png"
    );
    assert_eq!(natural_name("/a/b/.hidden").unwrap(), ".hidden");
    for bad in [
        "/ppt/media/CON",
        "/ppt/media/con.png",
        "/ppt/media/Aux.tar.gz",
        "/ppt/media/NUL",
        "/ppt/media/com1.png",
        "/ppt/media/LPT9",
        "/ppt/media/x.",
        "/ppt/media/",
    ] {
        assert!(natural_name(bad).is_err(), "{bad}");
    }
    assert!(natural_name("/ppt/media/com0.png").is_ok());
    assert!(natural_name("/ppt/media/console.png").is_ok());
    assert!(natural_name(&format!("/m/{}", "a".repeat(240))).is_ok());
    assert!(natural_name(&format!("/m/{}", "a".repeat(241))).is_err());
    assert!(natural_name(&format!("/m/{}", "é".repeat(81))).is_err());
}

#[test]
fn colliding_names_take_the_first_free_suffix_in_partname_order() {
    let names = output_names(&[
        "/a/Img.PNG",
        "/b/img.png",
        "/c/img.png",
        "/d/img~2.png",
        "/e/x",
        "/f/X",
        "/g/.png",
        "/h/.png",
        "/i/a.tar.gz",
        "/j/A.tar.gz",
    ])
    .unwrap();
    assert_eq!(
        names,
        [
            "Img.PNG",
            "img~2.png",
            "img~3.png",
            "img%7E2.png",
            "x",
            "X~2",
            ".png",
            ".png~2",
            "a.tar.gz",
            "A.tar~2.gz",
        ]
    );
}

fn media_deck(count: usize) -> Builder {
    let mut b = builder();
    let mut s = slide("");
    for n in 0..count {
        s = s.rel(
            &format!("rIdV{n}"),
            "video",
            &format!("../media/movie{n}.mp4"),
        );
    }
    b = b.slide(s);
    for n in 0..count {
        b = b.part(
            &format!("ppt/media/movie{n}.mp4"),
            "video/mp4",
            &format!("movie {n} {}", "frame ".repeat(300 + n * 200)),
        );
    }
    b
}

fn scratch(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("rusty-pptx-fp6-{tag}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn listing(dir: &Path) -> Vec<String> {
    let mut names: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    names.sort();
    names
}

fn index(bytes: &[u8]) -> LeanIndex<'_> {
    LeanIndex::new(ZipArchive::new(bytes).unwrap()).unwrap()
}

#[test]
fn extraction_writes_each_part_once_under_its_name_for_every_worker_count() {
    let bytes = media_deck(6).bytes();
    let zip = ZipArchive::new(&bytes).unwrap();
    let mut layouts = Vec::new();
    for workers in [1, 4] {
        let dir = scratch(&format!("ok{workers}"));
        let items = index(&bytes).extract_media(&dir, workers).unwrap();
        assert_eq!(items.len(), 6);
        for item in &items {
            let name = item.output_name.as_deref().unwrap();
            let member = zip.index_of(item.partname.trim_start_matches('/')).unwrap();
            assert_eq!(
                std::fs::read(dir.join(name)).unwrap(),
                zip.read(member).unwrap()
            );
            assert_eq!(item.stored_size, zip.entries()[member].file_size());
        }
        layouts.push((listing(&dir), items));
        std::fs::remove_dir_all(&dir).unwrap();
    }
    assert_eq!(layouts[0], layouts[1]);
}

#[test]
fn unsafe_names_stop_extraction_before_anything_is_written() {
    for name in [
        "../escape.bin",
        "a/%2e%2e/escape.bin",
        "sub\\escape.bin",
        "C:/escape.bin",
    ] {
        let base = builder().slide(slide("").rel("rIdV", "video", "../media/movie1.mp4"));
        let good = base
            .part("ppt/media/movie1.mp4", "video/mp4", "payload")
            .bytes();
        let zip = ZipArchive::new(&good).unwrap();
        let mut members: Vec<Raw> = (0..zip.entries().len())
            .map(|i| Raw::deflated(&zip.entries()[i].name, &zip.read(i).unwrap()))
            .collect();
        members.push(Raw::stored(name, b"x"));
        let bytes = raw_zip(&members);

        let outer = scratch("traversal");
        let dir = outer.join("dest");
        std::fs::create_dir(&dir).unwrap();
        std::fs::write(outer.join("sentinel"), b"keep").unwrap();
        let err = index(&bytes).extract_media(&dir, 1).unwrap_err();
        assert!(matches!(err, MediaError::Fast(_)), "{name}: {err}");
        assert!(listing(&dir).is_empty(), "{name}");
        assert_eq!(listing(&outer), ["dest", "sentinel"], "{name}");
        assert_eq!(std::fs::read(outer.join("sentinel")).unwrap(), b"keep");
        std::fs::remove_dir_all(&outer).unwrap();
    }
}

#[test]
fn a_name_sanitising_hides_a_nul_from_is_refused() {
    let good = media_deck(1).bytes();
    let zip = ZipArchive::new(&good).unwrap();
    let mut members: Vec<Raw> = (0..zip.entries().len())
        .map(|i| Raw::deflated(&zip.entries()[i].name, &zip.read(i).unwrap()))
        .collect();
    members.push(Raw::stored("harmless.txt\0../../x", b"x"));
    let dir = scratch("nul");
    let err = index(&raw_zip(&members))
        .extract_media(&dir, 1)
        .unwrap_err();
    assert!(matches!(err, MediaError::Fast(_)), "{err}");
    assert!(listing(&dir).is_empty());
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn an_existing_file_of_a_planned_name_fails_whatever_its_case() {
    let bytes = media_deck(3).bytes();
    for existing in ["movie1.mp4", "MOVIE1.MP4"] {
        let dir = scratch("exists");
        std::fs::write(dir.join(existing), b"mine").unwrap();
        let err = index(&bytes).extract_media(&dir, 2).unwrap_err();
        assert!(matches!(err, MediaError::Exists(_)), "{err}");
        assert_eq!(listing(&dir), [existing]);
        assert_eq!(std::fs::read(dir.join(existing)).unwrap(), b"mine");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}

#[cfg(unix)]
#[test]
fn a_dangling_symlink_of_a_planned_name_is_never_followed() {
    let bytes = media_deck(2).bytes();
    let outer = scratch("symlink");
    let dir = outer.join("dest");
    std::fs::create_dir(&dir).unwrap();
    std::os::unix::fs::symlink(outer.join("target"), dir.join("movie0.mp4")).unwrap();
    let err = index(&bytes).extract_media(&dir, 1).unwrap_err();
    assert!(matches!(err, MediaError::Exists(_)), "{err}");
    assert!(!outer.join("target").exists());
    assert_eq!(listing(&dir), ["movie0.mp4"]);
    std::fs::remove_dir_all(&outer).unwrap();
}

#[test]
fn a_destination_that_is_not_a_directory_is_an_os_error() {
    let bytes = media_deck(1).bytes();
    let dir = scratch("notadir");
    let file = dir.join("file");
    std::fs::write(&file, b"x").unwrap();
    for target in [file, dir.join("missing")] {
        let err = index(&bytes).extract_media(&target, 1).unwrap_err();
        assert!(
            matches!(&err, MediaError::Os { path, .. } if *path == target),
            "{err}"
        );
    }
    std::fs::remove_dir_all(&dir).unwrap();
}

/// The deck of `media_deck(count)` with the CRC of one movie's member declared wrongly.
fn deck_with_a_bad_member(count: usize, bad: usize) -> Vec<u8> {
    let good = media_deck(count).bytes();
    let zip = ZipArchive::new(&good).unwrap();
    let members: Vec<Raw> = (0..zip.entries().len())
        .map(|i| {
            let name = zip.entries()[i].name.clone();
            let mut raw = Raw::deflated(&name, &zip.read(i).unwrap());
            if name == format!("ppt/media/movie{bad}.mp4") {
                raw.crc ^= 0xdead_beef;
            }
            raw
        })
        .collect();
    raw_zip(&members)
}

#[test]
fn a_failure_removes_every_file_the_call_wrote_and_nothing_else() {
    for workers in [1, 4] {
        for bad in [0, 4] {
            let bytes = deck_with_a_bad_member(5, bad);
            let dir = scratch("rollback");
            std::fs::write(dir.join("mine.txt"), b"mine").unwrap();
            let err = index(&bytes).extract_media(&dir, workers).unwrap_err();
            assert!(matches!(err, MediaError::Fast(_)), "{err}");
            assert_eq!(listing(&dir), ["mine.txt"], "workers {workers}, bad {bad}");
            std::fs::remove_dir_all(&dir).unwrap();
        }
    }
}

#[test]
fn the_error_of_the_first_part_in_partname_order_is_the_one_raised() {
    let good = media_deck(5).bytes();
    let zip = ZipArchive::new(&good).unwrap();
    let members: Vec<Raw> = (0..zip.entries().len())
        .map(|i| {
            let name = zip.entries()[i].name.clone();
            let mut raw = Raw::deflated(&name, &zip.read(i).unwrap());
            if name == "ppt/media/movie1.mp4" || name == "ppt/media/movie3.mp4" {
                raw.crc ^= 1;
            }
            raw
        })
        .collect();
    let bytes = raw_zip(&members);
    for workers in [1, 4] {
        let dir = scratch("first");
        let err = index(&bytes).extract_media(&dir, workers).unwrap_err();
        assert!(err.to_string().contains("movie1.mp4"), "{workers}: {err}");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}

#[cfg(unix)]
#[test]
fn a_write_failure_after_a_finished_file_removes_that_file_too() {
    let bytes = media_deck(3).bytes();
    let dir = scratch("full");
    let calls = std::sync::atomic::AtomicUsize::new(0);
    let opener = |path: &Path| -> io::Result<File> {
        if calls.fetch_add(1, std::sync::atomic::Ordering::SeqCst) == 1 {
            std::fs::OpenOptions::new().write(true).open("/dev/full")
        } else {
            std::fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(path)
        }
    };
    let err = index(&bytes)
        .extract_media_with(&dir, 1, &opener)
        .unwrap_err();
    assert!(
        matches!(&err, MediaError::Os { path, .. } if path.starts_with(&dir)),
        "{err}"
    );
    assert!(listing(&dir).is_empty());
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_file_that_cannot_be_removed_is_reported_with_its_path() {
    let dir = scratch("cleanup");
    let blocked = dir.join("blocked");
    std::fs::create_dir(&blocked).unwrap();
    let list = std::sync::Mutex::new(vec![blocked.clone(), dir.join("never-existed")]);
    let (path, _) = Created(&list).remove_all().expect("a directory is no file");
    assert_eq!(path, blocked);
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn more_declared_bytes_than_the_cap_is_a_budget_error() {
    let good = media_deck(2).bytes();
    let zip = ZipArchive::new(&good).unwrap();
    let members: Vec<Raw> = (0..zip.entries().len())
        .map(|i| {
            let name = zip.entries()[i].name.clone();
            let mut raw = Raw::deflated(&name, &zip.read(i).unwrap());
            if name.starts_with("ppt/media/") {
                raw.size = MAX_EXTRACT_BYTES / 2 + 1;
                raw.zip64 = true;
            }
            raw
        })
        .collect();
    let dir = scratch("cap");
    let err = index(&raw_zip(&members))
        .extract_media(&dir, 1)
        .unwrap_err();
    assert!(
        matches!(err, MediaError::Fast(FastError::Budget(_))),
        "{err}"
    );
    assert!(listing(&dir).is_empty());
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn collisions_across_directories_and_case_variants_are_all_written() {
    let b = builder()
        .slide(
            slide("")
                .rel("rId1", "image", "../media/a.png")
                .rel("rId2", "image", "../other/A.PNG")
                .rel("rId3", "image", "../third/a.png"),
        )
        .part("ppt/media/a.png", "image/png", "one")
        .part("ppt/other/A.PNG", "image/png", "two")
        .part("ppt/third/a.png", "image/png", "three");
    let bytes = b.bytes();
    let dir = scratch("collide");
    let items = index(&bytes).extract_media(&dir, 2).unwrap();
    let written: Vec<(&str, &str)> = items
        .iter()
        .map(|i| (i.partname.as_str(), i.output_name.as_deref().unwrap()))
        .collect();
    assert_eq!(
        written,
        [
            ("/ppt/media/a.png", "a.png"),
            ("/ppt/other/A.PNG", "A~2.PNG"),
            ("/ppt/third/a.png", "a~3.png"),
        ]
    );
    assert_eq!(std::fs::read(dir.join("A~2.PNG")).unwrap(), b"two");
    std::fs::remove_dir_all(&dir).unwrap();
}

/// An Info-ZIP Unicode path extra field naming `path` for a member stored as `stored`.
fn unicode_path(stored: &str, path: &str) -> Vec<u8> {
    let mut body = vec![1];
    body.extend_from_slice(&crc32fast::hash(stored.as_bytes()).to_le_bytes());
    body.extend_from_slice(path.as_bytes());
    let mut field = vec![0x75, 0x70];
    field.extend_from_slice(&(body.len() as u16).to_le_bytes());
    field.extend_from_slice(&body);
    field
}

#[test]
fn a_unicode_path_field_is_checked_as_the_name_it_replaces_and_for_what_sanitising_hides() {
    for path in ["../escape.bin", "harmless.bin\0../../escape.bin"] {
        let good = media_deck(1).bytes();
        let zip = ZipArchive::new(&good).unwrap();
        let mut members: Vec<Raw> = (0..zip.entries().len())
            .map(|i| Raw::deflated(&zip.entries()[i].name, &zip.read(i).unwrap()))
            .collect();
        let mut extra = Raw::stored("plain.bin", b"x");
        extra.central_extra = unicode_path("plain.bin", path);
        members.push(extra);
        let bytes = raw_zip(&members);
        let archive = ZipArchive::new(&bytes).unwrap();
        assert_ne!(
            archive.entries().last().unwrap().name,
            "plain.bin",
            "{path:?}"
        );
        let dir = scratch("unicode");
        let err = index(&bytes).extract_media(&dir, 1).unwrap_err();
        assert!(matches!(err, MediaError::Fast(_)), "{path:?}: {err}");
        assert!(listing(&dir).is_empty());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}

#[test]
fn a_listing_clashes_with_a_planned_name_whatever_the_case_of_either() {
    let present: rustc_hash::FxHashSet<String> = ["image.png".to_owned(), "other.bin".to_owned()]
        .into_iter()
        .collect();
    let names = ["a.png".to_owned(), "IMAGE.PNG".to_owned()];
    assert_eq!(first_taken(&names, &present), Some(&names[1]));
    assert_eq!(first_taken(&names[..1], &present), None);
}
