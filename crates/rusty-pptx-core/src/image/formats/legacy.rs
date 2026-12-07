//! Plugins without a signature (`register_open` without `accept`): Pillow tries them on every file.

use std::collections::HashMap;

use super::util::{Number, PyInt, opened, opened_big, py_float, py_int, py_int_or_raise, str_repr};
use crate::image::fp::{Fail, Fp, R, be16, idx};
use crate::image::{Opened, RawDpi};

fn latin(b: &[u8]) -> String {
    b.iter().map(|&c| c as char).collect()
}

/// IM's `number`: `int(s)`, else `float(s)`.
fn im_number(s: &str) -> R<Number> {
    if let Some(v) = py_int(s.as_bytes()) {
        return Ok(Number::Int(v));
    }
    py_float(s.as_bytes()).map(Number::Float).ok_or_else(|| {
        Fail::raise(
            "ValueError",
            format!("could not convert string to float: {}", str_repr(s)),
        )
    })
}

pub(crate) fn im_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    if !fp.read(100).contains(&b'\n') {
        return Err(Fail::Skip);
    }
    fp.seek(0);
    let mut n = 0;
    let mut size = vec![
        Number::Int(PyInt::Small(512)),
        Number::Int(PyInt::Small(512)),
    ];
    let mut mode = "L".to_owned();
    let mut lut = false;
    let mut s: Vec<u8>;
    loop {
        s = fp.read(1).to_vec();
        if s == b"\r" {
            continue;
        }
        if s.is_empty() || s == b"\0" || s == b"\x1a" {
            break;
        }
        s.extend_from_slice(fp.readline(None));
        if s.len() > 100 {
            return Err(Fail::Skip);
        }
        if s.ends_with(b"\r\n") {
            s.truncate(s.len() - 2);
        } else if s.ends_with(b"\n") {
            s.truncate(s.len() - 1);
        }
        if s.first().is_none_or(|c| !c.is_ascii_alphabetic()) {
            return Err(Fail::Skip);
        }
        let Some(colon) = s.iter().position(|&b| b == b':') else {
            return Err(Fail::Skip);
        };
        let key = latin(&s[..colon]);
        let value = latin(&s[colon + 1..]);
        let value = value.trim_start_matches([' ', '\t']).to_owned();
        match key.as_str() {
            "File size (no of images)" | "Scale (x,y)" | "Image size (x*y)" => {
                let v = value.replace('*', ",");
                let nums: Vec<Number> = v.split(',').map(im_number).collect::<R<_>>()?;
                if key == "Image size (x*y)" {
                    size = nums;
                }
            }
            "Image type" => mode = value.clone(),
            "Lut" => lut = true,
            _ => {}
        }
        if matches!(
            key.as_str(),
            "Comment"
                | "Date"
                | "Digitalization equipment"
                | "File size (no of images)"
                | "Lut"
                | "Name"
                | "Scale (x,y)"
                | "Image size (x*y)"
                | "Image type"
        ) {
            n += 1;
        }
    }
    if n == 0 {
        return Err(Fail::Skip);
    }
    while !s.is_empty() && !s.starts_with(b"\x1a") {
        s = fp.read(1).to_vec();
    }
    if s.is_empty() {
        return Err(Fail::Skip);
    }
    if lut {
        let palette = fp.read(768);
        for i in 0..256 {
            if idx(palette, i)? == idx(palette, i + 256)? {
                idx(palette, i + 512)?;
            }
        }
    }
    if size.len() == 1 {
        return Err(Fail::Skip);
    }
    let (w, h) = (&size[0], &size[1]);
    if size.len() > 2 {
        if mode.is_empty() || Number::smallest_at_most_zero(&size) {
            return Err(Fail::Skip);
        }
        crate::image::fp::bomb_check_numbers(w, h)?;
        return Err(Fail::raise(
            "ValueError",
            "too many values to unpack (expected 2)",
        ));
    }
    let mut image = match (w, h) {
        (Number::Int(w), Number::Int(h)) => opened_big("IM", w, h, RawDpi::Missing)?,
        _ => Opened::new("IM", (0, 0), true, RawDpi::Missing).with_numbers(w.clone(), h.clone()),
    };
    image.set_mode_ok(!mode.is_empty());
    Ok(image)
}

pub(crate) fn imt_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let mut buffer = fp.read(100).to_vec();
    if !buffer.contains(&b'\n') {
        return Err(Fail::Skip);
    }
    let (mut xsize, mut ysize) = (PyInt::Small(0), PyInt::Small(0));
    let mut mode = false;
    loop {
        let mut s: Vec<u8>;
        if buffer.is_empty() {
            s = fp.read(1).to_vec();
        } else {
            s = vec![buffer.remove(0)];
        }
        if s.is_empty() || s == b"\x0c" {
            break;
        }
        if !buffer.contains(&b'\n') {
            buffer.extend_from_slice(fp.read(100));
        }
        let (line, rest) = match buffer.iter().position(|&b| b == b'\n') {
            Some(p) => (buffer[..p].to_vec(), buffer[p + 1..].to_vec()),
            None => (buffer.clone(), Vec::new()),
        };
        s.extend_from_slice(&line);
        buffer = rest;
        if s.len() == 1 || s.len() > 100 {
            break;
        }
        if s[0] == b'*' {
            continue;
        }
        let lower = s.iter().take_while(|b| b.is_ascii_lowercase()).count();
        if s.get(lower) != Some(&b' ') {
            break;
        }
        let k = &s[..lower];
        let v_all = &s[lower + 1..];
        let v_end = v_all
            .iter()
            .position(|&b| b == b' ' || b == b'\r' || b == b'\n')
            .unwrap_or(v_all.len());
        let v = &v_all[..v_end];
        if k == b"width" {
            xsize = py_int_or_raise(v)?;
        } else if k == b"height" {
            ysize = py_int_or_raise(v)?;
        } else if k == b"pixel" && v == b"n8" {
            mode = true;
        }
    }
    let mut o = opened_big("IMT", &xsize, &ysize, RawDpi::Missing)?;
    o.set_mode_ok(mode);
    Ok(o)
}

struct Iptc {
    info: HashMap<(u8, u8), Option<Vec<u8>>>,
    dup: std::collections::HashSet<(u8, u8)>,
}

fn field(fp: &mut Fp) -> R<(Option<(u8, u8)>, usize)> {
    let s = fp.read(5);
    if s.iter().all(|&b| b == 0) {
        return Ok((None, 0));
    }
    let tag = (idx(s, 1)?, idx(s, 2)?);
    if s[0] != 0x1C || ![1, 2, 3, 4, 5, 6, 7, 8, 9, 240].contains(&tag.0) {
        return Err(Fail::Skip);
    }
    let size = usize::from(idx(s, 3)?);
    let size = match size {
        133.. => {
            return Err(Fail::raise(
                "OSError",
                "illegal field length in IPTC/NAA file",
            ));
        }
        128 => 0,
        129..=132 => {
            let c = fp.read(size - 128);
            let mut padded = [0u8; 4];
            let tail = &c[c.len().saturating_sub(4)..];
            padded[4 - tail.len()..].copy_from_slice(tail);
            u32::from_be_bytes(padded) as usize
        }
        _ => usize::from(be16(s, 3)?),
    };
    Ok((Some(tag), size))
}

pub(crate) fn iptc_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let mut st = Iptc {
        info: HashMap::new(),
        dup: std::collections::HashSet::new(),
    };
    loop {
        let (tag, size) = field(&mut fp)?;
        let Some(tag) = tag else { break };
        if tag == (8, 10) {
            break;
        }
        let tagdata = (size != 0).then(|| fp.read(size).to_vec());
        match st.info.entry(tag) {
            std::collections::hash_map::Entry::Occupied(_) => {
                st.dup.insert(tag);
            }
            std::collections::hash_map::Entry::Vacant(v) => {
                v.insert(tagdata);
            }
        }
    }
    let get = |k: (u8, u8)| -> R<&Option<Vec<u8>>> {
        if st.dup.contains(&k) {
            return Err(Fail::Skip);
        }
        st.info.get(&k).ok_or(Fail::Skip)
    };
    let mut mode = false;
    let mut simple = false;
    if st.dup.contains(&(3, 60)) {
        st.info.get(&(3, 60)).ok_or(Fail::Skip)?;
    } else {
        let entry = get((3, 60))?.as_ref().ok_or(Fail::Skip)?;
        let (layers, component) = (idx(entry, 0)?, idx(entry, 1)?);
        if layers == 1 && component == 0 {
            mode = true;
            simple = true;
        } else if (layers == 3 || layers == 4) && component != 0 {
            mode = true;
        }
    }
    if !simple && st.info.contains_key(&(3, 65)) {
        idx(get((3, 65))?.as_ref().ok_or(Fail::Skip)?, 0)?;
    }
    let getint = |k: (u8, u8)| -> R<i128> {
        let b = get(k)?.as_ref().ok_or(Fail::Skip)?;
        let mut padded = [0u8; 4];
        let tail = &b[b.len().saturating_sub(4)..];
        padded[4 - tail.len()..].copy_from_slice(tail);
        Ok(i128::from(u32::from_be_bytes(padded)))
    };
    let size = (getint((3, 20))?, getint((3, 30))?);
    let compression = if st.info.contains_key(&(3, 120)) {
        Some(getint((3, 120))?)
    } else {
        None
    };
    if !matches!(compression, Some(1 | 5)) {
        return Err(Fail::raise("OSError", "Unknown IPTC image compression"));
    }
    let mut o = opened("IPTC", size, RawDpi::Missing)?;
    o.set_mode_ok(mode);
    Ok(o)
}

pub(crate) fn pcd_open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    fp.seek(2048);
    let s = fp.read(1539);
    if !s.starts_with(b"PCD_") {
        return Err(Fail::Skip);
    }
    let orientation = idx(s, 1538)? & 3;
    let size = if orientation == 1 || orientation == 3 {
        (512, 768)
    } else {
        (768, 512)
    };
    opened("PCD", size, RawDpi::Missing)
}

fn f32s(bytes: &[u8], big: bool) -> Vec<f64> {
    bytes
        .as_chunks::<4>()
        .0
        .iter()
        .map(|c| {
            let a = [c[0], c[1], c[2], c[3]];
            f64::from(if big {
                f32::from_be_bytes(a)
            } else {
                f32::from_le_bytes(a)
            })
        })
        .collect()
}

fn is_int(f: f64) -> bool {
    f.is_finite() && f.fract() == 0.0
}

/// `isSpiderHeader`: the header length, or 0.
fn spider_header(t: &[f64]) -> i128 {
    let h = |i: usize| t[i - 1];
    if ![1, 2, 5, 12, 13, 22, 23].iter().all(|&i| is_int(h(i))) {
        return 0;
    }
    if ![1.0, 3.0, -11.0, -12.0, -21.0, -22.0].contains(&h(5)) {
        return 0;
    }
    // Each operand came from f32, so their product is exact in f64.
    if h(22) != h(13) * h(23) {
        return 0;
    }
    h(22) as i128
}

fn py_int_float(f: f64) -> R<PyInt> {
    if f.is_nan() {
        return Err(Fail::raise(
            "ValueError",
            "cannot convert float NaN to integer",
        ));
    }
    if f.is_infinite() {
        return Err(Fail::raise(
            "OverflowError",
            "cannot convert float infinity to integer",
        ));
    }
    let t = f.trunc();
    Ok(if t.abs() < 1.0e38 {
        PyInt::Small(t as i128)
    } else {
        PyInt::Huge {
            neg: t < 0.0,
            digits: (t.abs() as u128).to_string(),
        }
    })
}

pub(crate) fn spider_open(data: &[u8]) -> R<Opened> {
    let f = Fp::new(data).read(108);
    if f.len() != 108 {
        return Err(Fail::Skip);
    }
    let mut t = f32s(f, true);
    let mut hdrlen = spider_header(&t);
    if hdrlen == 0 {
        t = f32s(f, false);
        hdrlen = spider_header(&t);
    }
    if hdrlen == 0 {
        return Err(Fail::Skip);
    }
    let h = |i: usize| t[i - 1];
    if py_int_float(h(5))? != PyInt::Small(1) {
        return Err(Fail::Skip);
    }
    let size = (py_int_float(h(12))?, py_int_float(h(2))?);
    let istack = py_int_float(h(24))?.saturating();
    let imgnumber = py_int_float(h(27))?.saturating();
    if istack == 0 && imgnumber == 0 {
    } else if istack > 0 && imgnumber == 0 {
        py_int_float(h(26))?;
    } else if istack == 0 && imgnumber > 0 {
        return Err(Fail::raise(
            "AttributeError",
            "'SpiderImageFile' object has no attribute 'stkoffset'",
        ));
    } else {
        return Err(Fail::Skip);
    }
    opened_big("SPIDER", &size.0, &size.1, RawDpi::Missing)
}
