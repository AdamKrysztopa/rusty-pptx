use super::fp::{Fail, Fp, R, le16, sle16, sle32};
use super::{DpiValue, Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"\xd7\xcd\xc6\x9a\x00\x00") || prefix.starts_with(b"\x01\x00\x00\x00")
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    open_with_handler(data, cfg!(windows))
}

fn open_with_handler(data: &[u8], has_handler: bool) -> R<Opened> {
    let s = Fp::new(data).read(44);
    let (size, dpi);
    if s.starts_with(b"\xd7\xcd\xc6\x9a\x00\x00") {
        let inch = i128::from(le16(s, 14)?);
        if inch == 0 {
            return Err(Fail::raise("ValueError", "Invalid inch"));
        }
        let (x0, y0) = (i128::from(sle16(s, 6)?), i128::from(sle16(s, 8)?));
        let (x1, y1) = (i128::from(sle16(s, 10)?), i128::from(sle16(s, 12)?));
        size = (
            ((x1 - x0) * 72).div_euclid(inch),
            ((y1 - y0) * 72).div_euclid(inch),
        );
        if s.get(22..26) != Some(b"\x01\x00\t\x00") {
            return Err(Fail::Skip);
        }
        dpi = RawDpi::Single(DpiValue::Int(72));
    } else if s.starts_with(b"\x01\x00\x00\x00") && s.get(40..44) == Some(b" EMF") {
        let (x0, y0) = (i128::from(sle32(s, 8)?), i128::from(sle32(s, 12)?));
        let (x1, y1) = (i128::from(sle32(s, 16)?), i128::from(sle32(s, 20)?));
        let frame = [sle32(s, 24)?, sle32(s, 28)?, sle32(s, 32)?, sle32(s, 36)?];
        size = (x1 - x0, y1 - y0);
        let (fw, fh) = (
            i128::from(frame[2]) - i128::from(frame[0]),
            i128::from(frame[3]) - i128::from(frame[1]),
        );
        if fw == 0 || fh == 0 {
            return Err(Fail::raise("ZeroDivisionError", "float division by zero"));
        }
        let xdpi = 2540.0 * (x1 - x0) as f64 / fw as f64;
        let ydpi = 2540.0 * (y1 - y0) as f64 / fh as f64;
        dpi = if xdpi == ydpi {
            RawDpi::Single(DpiValue::Float(xdpi))
        } else {
            RawDpi::pair(xdpi, ydpi)
        };
    } else {
        return Err(Fail::Skip);
    }
    let opened = Opened::new("WMF", size, true, dpi);
    Ok(if has_handler { opened } else { opened.stub() })
}

#[cfg(test)]
mod tests {
    use super::open_with_handler;

    #[test]
    fn metafile_handler_controls_stub_dimension_rules() {
        let mut header = [0u8; 44];
        header[..6].copy_from_slice(b"\xd7\xcd\xc6\x9a\0\0");
        header[14..16].copy_from_slice(&72u16.to_le_bytes());
        header[22..26].copy_from_slice(b"\x01\0\x09\0");
        assert!(open_with_handler(&header, false).unwrap().stub);
        assert!(!open_with_handler(&header, true).unwrap().stub);
    }
}
