//! The lean FAST reader on arbitrary bytes: index and extraction of whatever a ZIP directory
//! holds. It must return a model or an error, never panic or hang.
//!
//! Byte 0: bit 1 asks for `strict`, bit 2 for one worker instead of eight.
#![no_main]

use libfuzzer_sys::fuzz_target;
use rusty_pptx_core::fast::read_lean;
use rusty_pptx_core::opc::zipio::ZipArchive;

fuzz_target!(|data: &[u8]| {
    let Some((&form, rest)) = data.split_first() else {
        return;
    };
    let Ok(zip) = ZipArchive::new(rest) else {
        return;
    };
    let workers = if form & 4 != 0 { 1 } else { 8 };
    let _ = read_lean(zip, form & 2 != 0, workers);
});
