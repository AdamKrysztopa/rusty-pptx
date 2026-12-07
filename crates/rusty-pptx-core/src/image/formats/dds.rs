use super::util::*;
use crate::image::fp::{Fail, Fp, R, le32};
use crate::image::{Opened, RawDpi};

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    if fp.read(4) != b"DDS " {
        return Err(Fail::Skip);
    }
    let header_size = le32(fp.read(4), 0)?;
    if header_size != 124 {
        return Err(Fail::raise(
            "OSError",
            format!("Unsupported header size {header_size}"),
        ));
    }
    let header = fp.read(120);
    if header.len() != 120 {
        return Err(Fail::raise(
            "OSError",
            format!("Incomplete header: {} bytes", header.len()),
        ));
    }
    let (height, width) = (le32(header, 4)?, le32(header, 8)?);
    let (pfflags, fourcc, bitcount) = (le32(header, 72)?, le32(header, 76)?, le32(header, 80)?);
    let fourcc_bytes = fourcc.to_le_bytes();
    if pfflags & 0x40 != 0 {
    } else if pfflags & 0x20000 != 0 {
        if !(bitcount == 8 || (bitcount == 16 && pfflags & 1 != 0)) {
            return Err(Fail::raise(
                "OSError",
                format!("Unsupported bitcount {bitcount} for {pfflags}"),
            ));
        }
    } else if pfflags & 0x20 != 0 {
    } else if pfflags & 4 != 0 {
        match &fourcc_bytes {
            b"DXT1" | b"DXT3" | b"DXT5" | b"BC4U" | b"ATI1" | b"BC5S" | b"BC5U" | b"ATI2" => {}
            b"DX10" => {
                let dxgi = le32(fp.read(4), 0)?;
                if ![
                    70, 71, 73, 74, 76, 77, 79, 80, 82, 83, 84, 95, 96, 97, 98, 99, 27, 28, 29,
                ]
                .contains(&dxgi)
                {
                    return Err(Fail::raise(
                        "NotImplementedError",
                        format!("Unimplemented DXGI format {dxgi}"),
                    ));
                }
            }
            _ => {
                return Err(Fail::raise(
                    "NotImplementedError",
                    format!("Unimplemented pixel format {fourcc}"),
                ));
            }
        }
    } else {
        return Err(Fail::raise(
            "NotImplementedError",
            format!("Unknown pixel format flags {pfflags}"),
        ));
    }
    opened(
        "DDS",
        (i128::from(width), i128::from(height)),
        RawDpi::Missing,
    )
}
