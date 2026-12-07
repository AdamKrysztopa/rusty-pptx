//! Opening a package, reading every part, saving it and opening the saved bytes.
//!
//! Byte 0 selects the input form. Even: the rest is a ZIP file. Odd: the rest is a list of
//! members (`name\ncontent`, separated by `SEPARATOR`) handed to the loader without a ZIP, so
//! mutation reaches content types and relationships instead of failing a checksum.
//!
//! A ZIP that every member of reads is first rewritten member for member by the passthrough
//! writer, and the output must read back to the same names and bytes.
#![no_main]

use std::collections::HashSet;

use libfuzzer_sys::fuzz_target;
use rusty_pptx_core::opc::zipio::ZipArchive;
use rusty_pptx_core::opc::zipio::passthrough::{WriteMember, write};
use rusty_pptx_core::opc::{DefaultRegistry, OpenOptions, Package, Warnings, ZipMode};

const SEPARATOR: &[u8] = b"\x00PK\x00";

const REWRITE_MAX_INPUT: usize = 1 << 20;
const REWRITE_MAX_MEMBERS: usize = 256;
const REWRITE_MAX_DECODED: u64 = 8 << 20;

fn rewrite(data: &[u8], zip: ZipMode) {
    if data.len() > REWRITE_MAX_INPUT {
        return;
    }
    let Ok(archive) = ZipArchive::with_mode(data, zip) else {
        return;
    };
    let entries = archive.entries();
    let declared = entries
        .iter()
        .fold(0u64, |sum, entry| sum.saturating_add(entry.file_size()));
    if entries.len() > REWRITE_MAX_MEMBERS || declared > REWRITE_MAX_DECODED {
        return;
    }
    let mut contents = Vec::with_capacity(entries.len());
    for index in 0..entries.len() {
        match archive.read(index) {
            Ok(bytes) => contents.push(bytes),
            Err(_) => return,
        }
    }
    let members: Vec<_> = entries
        .iter()
        .enumerate()
        .map(|(index, entry)| WriteMember::Copy {
            archive: &archive,
            index,
            name: &entry.name,
        })
        .collect();
    let Ok(out) = write(Vec::new(), &members) else {
        return;
    };
    let written = ZipArchive::with_mode(&out, zip).expect("a rewritten archive opens");
    assert_eq!(written.entries().len(), entries.len());
    for (index, (entry, bytes)) in entries.iter().zip(&contents).enumerate() {
        assert_eq!(written.entries()[index].name, entry.name);
        assert_eq!(
            &written.read(index).expect("a rewritten member reads"),
            bytes
        );
    }
}

fn members(mut data: &[u8]) -> Vec<(String, Vec<u8>)> {
    let mut found = Vec::new();
    let mut seen = HashSet::new();
    while !data.is_empty() && found.len() < 64 {
        let end = data
            .windows(SEPARATOR.len())
            .position(|w| w == SEPARATOR)
            .unwrap_or(data.len());
        let member = &data[..end];
        data = data.get(end + SEPARATOR.len()..).unwrap_or_default();
        let split = member
            .iter()
            .position(|&b| b == b'\n')
            .unwrap_or(member.len());
        let name = String::from_utf8_lossy(&member[..split]).into_owned();
        let content = member.get(split + 1..).unwrap_or_default().to_vec();
        // `open_blobs` takes one entry per name, as `zipfile.namelist()` gives them.
        if seen.insert(name.clone()) {
            found.push((name, content));
        }
    }
    found
}

fuzz_target!(|data: &[u8]| {
    let Some((&form, rest)) = data.split_first() else {
        return;
    };
    let options = OpenOptions {
        parallel: Some(form & 2 != 0),
        zip: ZipMode {
            zstd: form & 4 != 0,
            strict_is_zipfile: form & 8 != 0,
            ..ZipMode::default()
        },
    };
    let opened = if form & 1 == 0 {
        rewrite(rest, options.zip);
        Package::open_with(rest, &DefaultRegistry, options)
    } else {
        Package::open_blobs(
            members(rest),
            &DefaultRegistry,
            options,
            &mut Warnings::default(),
        )
    };
    let Ok(package) = opened else {
        return;
    };
    for part in package.iter_parts() {
        let _ = package.blob(part);
        let _ = package.xml(part);
    }
    let _ = package.main_part();
    if let Ok(saved) = package.save(Vec::new()) {
        let _ = Package::open(&saved);
    }
});
