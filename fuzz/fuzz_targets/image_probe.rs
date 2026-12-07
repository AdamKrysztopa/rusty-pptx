//! Image recognition and the metadata a picture shape reads.
#![no_main]

use libfuzzer_sys::fuzz_target;
use rusty_pptx_core::image::{Image, probe};

fuzz_target!(|data: &[u8]| {
    let _ = probe(data);
    let image = Image::from_blob(data.to_vec(), None);
    let _ = image.ext();
    let _ = image.content_type();
    let _ = image.size();
    let _ = image.dpi();
});
