//! A full FAST parse of whatever package opens.
//!
//! Byte 0 selects the input form (bit 0: members without a ZIP, as in `package_open`) and bit 1
//! asks for `strict`. The extraction must return a model or an error, never panic or hang.
#![no_main]

use std::collections::HashSet;

use libfuzzer_sys::fuzz_target;
use rusty_pptx_core::fast::extract;
use rusty_pptx_core::opc::{DefaultRegistry, OpenOptions, Package, Warnings};

const SEPARATOR: &[u8] = b"\x00PK\x00";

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
    let opened = if form & 1 == 0 {
        Package::open_with(rest, &DefaultRegistry, OpenOptions::default())
    } else {
        Package::open_blobs(
            members(rest),
            &DefaultRegistry,
            OpenOptions::default(),
            &mut Warnings::default(),
        )
    };
    let Ok(package) = opened else {
        return;
    };
    let _ = extract(&package, form & 2 != 0);
});
