//! JPEG 2000: Pillow's own codestream and JP2 box parsing (`Jpeg2KImagePlugin`).

use super::util::opened;
use crate::image::fp::{Fail, Fp, R, be16, be32, idx};
use crate::image::{Opened, RawDpi};

const JP2_SIG: &[u8] = b"\x00\x00\x00\x0cjP  \x0d\x0a\x87\x0a";
const SOC: &[u8] = b"\xff\x4f\xff\x51";

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(SOC) || prefix.starts_with(JP2_SIG)
}

fn syntax() -> Fail {
    Fail::Skip
}

fn parse_codestream(fp: &mut Fp) -> R<((i128, i128), bool)> {
    let hdr = fp.read(2);
    let lsiz = be16(hdr, 0)?;
    if lsiz < 38 {
        return Err(Fail::raise(
            "ValueError",
            "SIZ marker length must be at least 38",
        ));
    }
    let mut siz = hdr.to_vec();
    siz.extend_from_slice(fp.read(usize::from(lsiz) - 2));
    if siz.len() < 38 {
        return Err(Fail::Skip);
    }
    let (xsiz, ysiz) = (i128::from(be32(&siz, 4)?), i128::from(be32(&siz, 8)?));
    let (xosiz, yosiz) = (i128::from(be32(&siz, 12)?), i128::from(be32(&siz, 16)?));
    let csiz = be16(&siz, 36)?;
    if csiz == 1 {
        idx(&siz, 38)?;
    }
    if !(1..=4).contains(&csiz) {
        return Err(Fail::Skip);
    }
    Ok(((xsiz - xosiz, ysiz - yosiz), true))
}

fn parse_comment(fp: &mut Fp) -> R<()> {
    loop {
        let marker = fp.read(2);
        if marker.is_empty() {
            return Ok(());
        }
        let typ = idx(marker, 1)?;
        if typ == 0x90 || typ == 0xD9 {
            return Ok(());
        }
        let length = be16(fp.read(2), 0)?;
        if length < 2 {
            return Err(Fail::raise("ValueError", "Marker length too small"));
        }
        if typ == 0x64 {
            fp.read(usize::from(length) - 2);
            return Ok(());
        }
        fp.seek_cur(i128::from(length) - 2);
    }
}

struct BoxReader<'a> {
    fp: Fp<'a>,
    length: Option<i128>,
    remaining: i128,
}

impl<'a> BoxReader<'a> {
    fn new(fp: Fp<'a>, length: Option<i128>) -> Self {
        BoxReader {
            fp,
            length,
            remaining: -1,
        }
    }

    fn can_read(&self, n: i128) -> bool {
        if self.length.is_some_and(|l| self.fp.tell() as i128 + n > l) {
            return false;
        }
        if self.remaining >= 0 {
            return n <= self.remaining;
        }
        true
    }

    fn read_bytes(&mut self, n: i128) -> R<&'a [u8]> {
        if !self.can_read(n) {
            return Err(syntax());
        }
        if self.fp.tell() as i128 + n >= 1 << 63 {
            return Err(syntax());
        }
        let data = self.fp.read(usize::try_from(n).unwrap_or(usize::MAX));
        if (data.len() as i128) < n {
            return Err(Fail::raise(
                "OSError",
                format!("Expected to read {n} bytes but only got {}.", data.len()),
            ));
        }
        if self.remaining > 0 {
            self.remaining -= n;
        }
        Ok(data)
    }

    fn read_boxes(&mut self) -> R<BoxReader<'a>> {
        let size = self.remaining;
        let data = self.read_bytes(size)?;
        Ok(BoxReader::new(Fp::new(data), Some(size)))
    }

    fn has_next_box(&self) -> bool {
        match self.length {
            Some(l) => self.fp.tell() as i128 + self.remaining < l,
            None => true,
        }
    }

    fn next_box_type(&mut self) -> R<[u8; 4]> {
        if self.remaining > 0 {
            if self.fp.tell() as i128 + self.remaining >= 1 << 63 {
                return Err(syntax());
            }
            self.fp.seek_cur(self.remaining);
        }
        self.remaining = -1;
        let head = self.read_bytes(8)?;
        let mut lbox = i128::from(be32(head, 0)?);
        let tbox = [head[4], head[5], head[6], head[7]];
        let hlen = if lbox == 1 {
            let q = self.read_bytes(8)?;
            lbox = i128::from(u64::from_be_bytes(q.try_into().map_err(|_| Fail::Skip)?));
            16
        } else {
            8
        };
        if lbox < hlen || !self.can_read(lbox - hlen) {
            return Err(syntax());
        }
        self.remaining = lbox - hlen;
        Ok(tbox)
    }
}

fn res_to_dpi(num: u16, denom: u16, exp: u8) -> Option<f64> {
    (denom != 0)
        .then(|| 254.0 * f64::from(num) * 10f64.powi(i32::from(exp)) / (10000.0 * f64::from(denom)))
}

fn parse_jp2_header(fp: Fp) -> R<((i128, i128), RawDpi, usize)> {
    let mut reader = BoxReader::new(fp, None);
    let mut header = loop {
        let tbox = reader.next_box_type()?;
        if &tbox == b"jp2h" {
            break reader.read_boxes()?;
        } else if &tbox == b"ftyp" {
            reader.read_bytes(4)?;
        }
    };
    let (mut size, mut mode, mut nc) = (None, None::<&'static str>, 0u16);
    let mut colr = "";
    let mut dpi = RawDpi::Missing;
    while header.has_next_box() {
        let tbox = header.next_box_type()?;
        match &tbox {
            b"ihdr" => {
                let f = header.read_bytes(11)?;
                let (height, width) = (be32(f, 0)?, be32(f, 4)?);
                nc = be16(f, 8)?;
                let bpc = f[10];
                size = Some((i128::from(width), i128::from(height)));
                mode = match nc {
                    1 if bpc & 0x7F > 8 => Some("I;16"),
                    1 => Some("L"),
                    2 => Some("LA"),
                    3 => Some("RGB"),
                    4 => Some("RGBA"),
                    _ => mode,
                };
            }
            b"colr" => {
                let f = header.read_bytes(7)?;
                if f[0] == 1 {
                    match be32(f, 3)? {
                        0 | 15 => colr = "1",
                        12 => {
                            colr = "CMYK";
                            if nc == 4 {
                                mode = Some("CMYK");
                            }
                        }
                        17 => colr = "L",
                        _ => {}
                    }
                }
            }
            b"pclr" if matches!(mode, Some("L" | "LA")) && !matches!(colr, "1" | "L") => {
                let f = header.read_bytes(3)?;
                let (ne, npc) = (be16(f, 0)?, usize::from(f[2]));
                let depths = header.read_bytes(npc as i128)?;
                if depths.iter().max().copied().unwrap_or(0) <= 8 {
                    let mut colours: std::collections::HashSet<&[u8]> =
                        std::collections::HashSet::new();
                    let mut pal_len = 0usize;
                    for _ in 0..ne {
                        let c = header.read_bytes(npc as i128)?;
                        if colours.insert(c) {
                            let index = pal_len / 3;
                            if index >= 256 {
                                return Err(Fail::raise(
                                    "ValueError",
                                    "cannot allocate more than 256 colors",
                                ));
                            }
                            if index * 3 < pal_len {
                                pal_len = index * 3 + npc + pal_len.saturating_sub(index * 3 + 3);
                            } else {
                                pal_len += npc;
                            }
                        }
                    }
                    mode = Some(if mode == Some("L") { "P" } else { "PA" });
                }
            }
            b"res " => {
                let mut res = header.read_boxes()?;
                while res.has_next_box() {
                    if &res.next_box_type()? == b"resc" {
                        let f = res.read_bytes(10)?;
                        let (vn, vd, hn, hd) = (be16(f, 0)?, be16(f, 2)?, be16(f, 4)?, be16(f, 6)?);
                        let (hres, vres) = (res_to_dpi(hn, hd, f[9]), res_to_dpi(vn, vd, f[8]));
                        if let (Some(h), Some(v)) = (hres, vres) {
                            dpi = RawDpi::pair(h, v);
                        }
                        break;
                    }
                }
            }
            _ => {}
        }
    }
    match (size, mode) {
        (Some(s), Some(_)) => Ok((s, dpi, reader.fp.tell())),
        _ => Err(syntax()),
    }
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    let sig = fp.read(4);
    if sig == SOC {
        let ((w, h), _) = parse_codestream(&mut fp)?;
        parse_comment(&mut fp)?;
        return opened("JPEG2000", (w, h), RawDpi::Missing);
    }
    let mut full = sig.to_vec();
    full.extend_from_slice(fp.read(8));
    if full != JP2_SIG {
        return Err(Fail::Skip);
    }
    let (size, dpi, end) = parse_jp2_header(Fp {
        data,
        pos: fp.tell(),
    })?;
    let mut fp = Fp { data, pos: end };
    if fp.read(12).ends_with(b"jp2c\xff\x4f\xff\x51") {
        parse_codestream(&mut fp)?;
        parse_comment(&mut fp)?;
    }
    opened("JPEG2000", size, dpi)
}
