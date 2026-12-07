use super::util::opened;
use crate::image::RawDpi;
use crate::image::{Opened, fp::R};

pub(crate) fn bufr_accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"BUFR") || prefix.starts_with(b"ZCZC")
}

pub(crate) fn grib_accept(prefix: &[u8]) -> bool {
    prefix.len() >= 8 && prefix.starts_with(b"GRIB") && prefix[7] == 1
}

pub(crate) fn hdf5_accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"\x89HDF\r\n\x1a\n")
}

/// `StubImageFile`s keep the default size `(0, 0)`.
pub(crate) fn open_stub(format: &'static str) -> R<Opened> {
    Ok(opened(format, (0, 0), RawDpi::Missing)?.stub())
}
