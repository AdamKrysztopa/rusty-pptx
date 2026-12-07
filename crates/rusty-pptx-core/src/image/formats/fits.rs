use std::collections::HashMap;

use super::util::{PyInt, opened_big, py_int_or_raise};
use crate::image::fp::{Fail, Fp, R};
use crate::image::{Opened, RawDpi};

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"SIMPLE")
}

fn strip(b: &[u8]) -> &[u8] {
    let ws = |c: &u8| b" \t\n\r\x0b\x0c".contains(c);
    let start = b.iter().position(|c| !ws(c)).unwrap_or(b.len());
    let end = b.iter().rposition(|c| !ws(c)).map_or(start, |i| i + 1);
    &b[start..end]
}

type Headers = HashMap<Vec<u8>, Vec<u8>>;

fn int(headers: &Headers, key: &[u8]) -> R<PyInt> {
    py_int_or_raise(headers.get(key).ok_or(Fail::Skip)?)
}

fn get_size(headers: &Headers, prefix: &[u8]) -> R<Option<(PyInt, PyInt)>> {
    let key = |name: &[u8]| [prefix, name].concat();
    let naxis = int(headers, &key(b"NAXIS"))?;
    Ok(match naxis {
        PyInt::Small(0) => None,
        PyInt::Small(1) => Some((PyInt::Small(1), int(headers, &key(b"NAXIS1"))?)),
        _ => Some((
            int(headers, &key(b"NAXIS1"))?,
            int(headers, &key(b"NAXIS2"))?,
        )),
    })
}

/// `_parse_headers`: the image size, or None when the unit holds no image.
fn parse_headers(headers: &Headers) -> R<Option<(PyInt, PyInt)>> {
    let mut prefix: &[u8] = b"";
    let gzip = headers.get(&b"XTENSION"[..]).map(Vec::as_slice) == Some(b"'BINTABLE'")
        && headers.get(&b"ZIMAGE"[..]).map(Vec::as_slice) == Some(b"T")
        && headers.get(&b"ZCMPTYPE"[..]).ok_or(Fail::Skip)?.as_slice() == b"'GZIP_1  '";
    if gzip {
        get_size(headers, b"")?;
        int(headers, b"BITPIX")?;
        prefix = b"Z";
    }
    let Some(size) = get_size(headers, prefix)? else {
        return Ok(None);
    };
    let bits = int(headers, &[prefix, b"BITPIX"].concat())?;
    let raw_ok = !gzip && bits == PyInt::Small(-64);
    if !matches!(bits, PyInt::Small(8 | 16 | 32 | -32)) && !raw_ok {
        return Err(Fail::raise("OSError", "Unsupported number of bits"));
    }
    Ok(Some(size))
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let mut headers: Headers = HashMap::new();
    let mut in_progress = false;
    let mut size: Option<(PyInt, PyInt)> = None;
    let mut decoded = false;
    loop {
        let header = fp.read(80);
        if header.is_empty() {
            return Err(Fail::raise("OSError", "Truncated FITS file"));
        }
        let keyword = strip(&header[..header.len().min(8)]).to_vec();
        if keyword == b"SIMPLE" || keyword == b"XTENSION" {
            in_progress = true;
        } else if !headers.is_empty() && !in_progress {
            break;
        } else if keyword == b"END" {
            let pos = fp.tell();
            fp.seek(pos.div_ceil(2880) * 2880);
            if !decoded {
                size = parse_headers(&headers)?;
                decoded = size.is_some();
            }
            in_progress = false;
            continue;
        }
        if decoded {
            continue;
        }
        let rest = header.get(8..).unwrap_or(&[]);
        let mut value = strip(rest.split(|&b| b == b'/').next().unwrap_or(&[]));
        if let Some(v) = value.strip_prefix(b"=") {
            value = strip(v);
        }
        if headers.is_empty() && (!accept(&keyword) || value != b"T") {
            return Err(Fail::Skip);
        }
        headers.insert(keyword, value.to_vec());
    }
    let Some((w, h)) = size else {
        return Err(Fail::raise("ValueError", "No image data"));
    };
    opened_big("FITS", &w, &h, RawDpi::Missing)
}
