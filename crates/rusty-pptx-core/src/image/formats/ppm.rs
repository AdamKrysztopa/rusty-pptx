use super::util::*;
use crate::image::fp::{Fail, Fp, R};
use crate::image::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.len() >= 2 && prefix[0] == b'P' && b"0123456fy".contains(&prefix[1])
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let mut magic = Vec::new();
    for _ in 0..6 {
        let c = fp.read(1);
        if c.is_empty() || WS.contains(&c[0]) {
            break;
        }
        magic.push(c[0]);
    }
    let mode = match &magic[..] {
        b"P1" | b"P4" => "1",
        b"P2" | b"P5" => "L",
        b"P3" | b"P6" => "RGB",
        b"P0CMYK" | b"PyCMYK" => "CMYK",
        b"Pf" => "F",
        b"PyP" => "P",
        b"PyRGBA" => "RGBA",
        _ => return Err(Fail::Skip),
    };
    let size = (ppm_int(&mut fp)?, ppm_int(&mut fp)?);
    if mode == "F" {
        let t = ppm_token(&mut fp)?;
        let f = py_float(&t).ok_or_else(|| {
            Fail::raise(
                "ValueError",
                format!("could not convert string to float: {}", bytes_repr(&t)),
            )
        })?;
        if f == 0.0 || !f.is_finite() {
            return Err(Fail::raise(
                "ValueError",
                "scale must be finite and non-zero",
            ));
        }
    } else if mode != "1" {
        let maxval = ppm_int(&mut fp)?;
        if !(0 < maxval && maxval < 65536) {
            return Err(Fail::raise(
                "ValueError",
                "maxval must be greater than 0 and less than 65536",
            ));
        }
    }
    opened("PPM", size, RawDpi::Missing)
}

fn ppm_token(fp: &mut Fp) -> R<Vec<u8>> {
    let mut token = Vec::new();
    while token.len() <= 10 {
        let c = fp.read(1);
        let Some(&c) = c.first() else { break };
        if WS.contains(&c) {
            if token.is_empty() {
                continue;
            }
            break;
        } else if c == b'#' {
            loop {
                let n = fp.read(1);
                if n.is_empty() || n == b"\r" || n == b"\n" {
                    break;
                }
            }
            continue;
        }
        token.push(c);
    }
    if token.is_empty() {
        return Err(Fail::raise(
            "ValueError",
            "Reached EOF while reading header",
        ));
    }
    if token.len() > 10 {
        return Err(Fail::raise(
            "ValueError",
            bytes_repr(
                [b"Token too long in file header: ", &token[..]]
                    .concat()
                    .as_slice(),
            ),
        ));
    }
    Ok(token)
}

fn ppm_int(fp: &mut Fp) -> R<i128> {
    let t = ppm_token(fp)?;
    py_int_or_raise(&t).map(|v| v.saturating())
}
