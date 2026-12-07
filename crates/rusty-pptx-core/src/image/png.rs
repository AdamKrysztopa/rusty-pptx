use super::fp::{Fail, Fp, R, be32, idx};
use super::{DpiValue, Opened, RawDpi};

const MAX_TEXT_CHUNK: usize = super::fp::SAFEBLOCK;
const MAX_TEXT_MEMORY: usize = 64 * MAX_TEXT_CHUNK;

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"\x89PNG\r\n\x1a\n")
}

fn is_cid(cid: &[u8]) -> bool {
    cid.len() >= 4
        && cid[..4]
            .iter()
            .all(|b| b.is_ascii_alphanumeric() || *b == b'_')
}

fn crc32(data: &[u8], seed: u32) -> u32 {
    static TABLE: [u32; 256] = {
        let mut t = [0u32; 256];
        let mut n = 0;
        while n < 256 {
            let mut c = n as u32;
            let mut k = 0;
            while k < 8 {
                c = if c & 1 != 0 {
                    0xEDB8_8320 ^ (c >> 1)
                } else {
                    c >> 1
                };
                k += 1;
            }
            t[n] = c;
            n += 1;
        }
        t
    };
    let mut c = !seed;
    for &b in data {
        c = TABLE[((c ^ u32::from(b)) & 0xFF) as usize] ^ (c >> 8);
    }
    !c
}

fn mode_for(bits: u8, color: u8) -> Option<&'static str> {
    Some(match (bits, color) {
        (1, 0) => "1",
        (2 | 4 | 8, 0) => "L",
        (16, 0) => "I;16",
        (8 | 16, 2) => "RGB",
        (1 | 2 | 4 | 8, 3) => "P",
        (8, 4) => "LA",
        (16, 4) | (8 | 16, 6) => "RGBA",
        _ => return None,
    })
}

/// `_safe_zlib_decompress`: Err(()) means the ValueError "Decompressed data too large".
fn safe_zlib(data: &[u8]) -> Result<Option<Vec<u8>>, ()> {
    use miniz_oxide::inflate::TINFLStatus;
    use miniz_oxide::inflate::core::{DecompressorOxide, decompress, inflate_flags};
    let mut state = DecompressorOxide::new();
    let flags = inflate_flags::TINFL_FLAG_PARSE_ZLIB_HEADER
        | inflate_flags::TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF
        | inflate_flags::TINFL_FLAG_HAS_MORE_INPUT;
    let mut out = vec![0u8; data.len().saturating_mul(4).clamp(256, MAX_TEXT_CHUNK)];
    let mut in_pos = 0usize;
    let mut out_pos = 0usize;
    loop {
        let (status, consumed, written) =
            decompress(&mut state, &data[in_pos..], &mut out, out_pos, flags);
        in_pos += consumed;
        out_pos += written;
        match status {
            TINFLStatus::Done | TINFLStatus::NeedsMoreInput => {
                out.truncate(out_pos);
                return Ok(Some(out));
            }
            TINFLStatus::HasMoreOutput => {
                if out.len() >= MAX_TEXT_CHUNK {
                    return Err(());
                }
                let next_len = out.len().saturating_mul(2).min(MAX_TEXT_CHUNK);
                out.resize(next_len, 0);
            }
            _ => return Ok(None),
        }
    }
}

fn too_large() -> Fail {
    Fail::raise(
        "ValueError",
        "Decompressed data too large for PngImagePlugin.MAX_TEXT_CHUNK",
    )
}

struct State {
    size: (i128, i128),
    mode: &'static str,
    dpi: RawDpi,
    n_frames: bool,
    seq_num: Option<i128>,
    text_memory: usize,
    bbox: bool,
}

impl State {
    fn text_memory(&mut self, n: usize) -> R<()> {
        self.text_memory += n;
        if self.text_memory > MAX_TEXT_MEMORY {
            return Err(Fail::raise(
                "ValueError",
                format!(
                    "Too much memory used in text chunks: {}>MAX_TEXT_MEMORY",
                    self.text_memory
                ),
            ));
        }
        Ok(())
    }

    fn text_key(&mut self, key: &[u8], value: impl FnOnce() -> String) {
        if key == b"dpi" {
            self.dpi = RawDpi::Single(DpiValue::Str(value()));
        }
    }
}

/// Outcome of one chunk handler.
enum Chunk {
    Data(Vec<u8>),
    /// A handler raised EOFError (IDAT, IEND, fdAT): header parsing is over.
    End,
    /// No `chunk_<cid>` method exists.
    Unknown,
}

fn call(st: &mut State, fp: &mut Fp, cid: &[u8], length: u32) -> R<Chunk> {
    let length = i128::from(length);
    let data = |fp: &mut Fp| fp.safe_read(length).map(<[u8]>::to_vec);
    Ok(match cid {
        b"iCCP" => {
            let s = data(fp)?;
            let i = s.iter().position(|&b| b == 0).map_or(-1_i64, |p| p as i64);
            let comp = if i < 0 {
                idx(&s, 0)?
            } else {
                idx(&s, usize::try_from(i + 1).unwrap_or(usize::MAX))?
            };
            if comp != 0 {
                return Err(Fail::Skip);
            }
            let from = usize::try_from(i + 2).unwrap_or(0);
            if safe_zlib(s.get(from..).unwrap_or(&[])).is_err() {
                return Err(too_large());
            }
            Chunk::Data(s)
        }
        b"IHDR" => {
            let s = data(fp)?;
            if length < 13 {
                return Err(Fail::raise("ValueError", "Truncated IHDR chunk"));
            }
            st.size = (i128::from(be32(&s, 0)?), i128::from(be32(&s, 4)?));
            if let Some(m) = mode_for(s[8], s[9]) {
                st.mode = m;
            }
            if s[11] != 0 {
                return Err(Fail::Skip);
            }
            Chunk::Data(s)
        }
        b"IDAT" | b"IEND" => Chunk::End,
        b"PLTE" => Chunk::Data(data(fp)?),
        b"tRNS" => {
            let s = data(fp)?;
            if matches!(st.mode, "1" | "L" | "I;16" | "RGB")
                && length < if st.mode == "RGB" { 6 } else { 2 }
            {
                return Err(Fail::raise("ValueError", "Truncated tRNS chunk"));
            }
            Chunk::Data(s)
        }
        b"gAMA" => {
            let s = data(fp)?;
            if length < 4 {
                return Err(Fail::raise("ValueError", "Truncated gAMA chunk"));
            }
            Chunk::Data(s)
        }
        b"cHRM" => {
            let s = data(fp)?;
            if length < 32 {
                return Err(Fail::raise("ValueError", "Truncated cHRM chunk"));
            }
            Chunk::Data(s)
        }
        b"sRGB" => {
            let s = data(fp)?;
            if length < 1 {
                return Err(Fail::raise("ValueError", "Truncated sRGB chunk"));
            }
            Chunk::Data(s)
        }
        b"pHYs" => {
            let s = data(fp)?;
            if length < 9 {
                return Err(Fail::raise("ValueError", "Truncated pHYs chunk"));
            }
            let (px, py, unit) = (be32(&s, 0)?, be32(&s, 4)?, s[8]);
            if unit == 1 {
                st.dpi = RawDpi::pair(f64::from(px) * 0.0254, f64::from(py) * 0.0254);
            }
            Chunk::Data(s)
        }
        b"tEXt" => {
            let s = data(fp)?;
            let (k, v) = match s.iter().position(|&b| b == 0) {
                Some(p) => (&s[..p], &s[p + 1..]),
                None => (&s[..], &[][..]),
            };
            if !k.is_empty() {
                st.text_key(k, || v.iter().map(|&b| char::from(b)).collect());
                st.text_memory(v.len())?;
            }
            Chunk::Data(s)
        }
        b"zTXt" => {
            let s = data(fp)?;
            let (k, v) = match s.iter().position(|&b| b == 0) {
                Some(p) => (&s[..p], &s[p + 1..]),
                None => (&s[..], &[][..]),
            };
            let comp = v.first().copied().unwrap_or(0);
            if comp != 0 {
                return Err(Fail::Skip);
            }
            let text = match safe_zlib(v.get(1..).unwrap_or(&[])) {
                Ok(Some(t)) => t,
                Ok(None) => Vec::new(),
                Err(()) => return Err(too_large()),
            };
            if !k.is_empty() {
                st.text_key(k, || text.iter().map(|&b| char::from(b)).collect());
                st.text_memory(text.len())?;
            }
            Chunk::Data(s)
        }
        b"iTXt" => {
            let s = data(fp)?;
            itxt(st, &s)?;
            Chunk::Data(s)
        }
        b"eXIf" => Chunk::Data(data(fp)?),
        b"acTL" => {
            let s = data(fp)?;
            if length < 8 {
                return Err(Fail::raise(
                    "ValueError",
                    "APNG contains truncated acTL chunk",
                ));
            }
            if st.n_frames {
                st.n_frames = false;
                return Ok(Chunk::Data(s));
            }
            let n = be32(&s, 0)?;
            if n == 0 || n > 0x8000_0000 {
                return Ok(Chunk::Data(s));
            }
            st.n_frames = true;
            Chunk::Data(s)
        }
        b"fcTL" => {
            let s = data(fp)?;
            if length < 26 {
                return Err(Fail::raise(
                    "ValueError",
                    "APNG contains truncated fcTL chunk",
                ));
            }
            let seq = i128::from(be32(&s, 0)?);
            if (st.seq_num.is_none() && seq != 0) || st.seq_num.is_some_and(|n| n != seq - 1) {
                return Err(Fail::Skip);
            }
            st.seq_num = Some(seq);
            let (w, h) = (i128::from(be32(&s, 4)?), i128::from(be32(&s, 8)?));
            let (px, py) = (i128::from(be32(&s, 12)?), i128::from(be32(&s, 16)?));
            if px + w > st.size.0 || py + h > st.size.1 {
                return Err(Fail::Skip);
            }
            st.bbox = true;
            Chunk::Data(s)
        }
        b"fdAT" => {
            if length < 4 {
                return Err(Fail::raise(
                    "ValueError",
                    "APNG contains truncated fDAT chunk",
                ));
            }
            let s = fp.safe_read(4)?;
            let seq = i128::from(be32(s, 0)?);
            if st.seq_num != Some(seq - 1) {
                return Err(Fail::Skip);
            }
            st.seq_num = Some(seq);
            Chunk::End
        }
        _ => Chunk::Unknown,
    })
}

fn itxt(st: &mut State, s: &[u8]) -> R<()> {
    let Some(p) = s.iter().position(|&b| b == 0) else {
        return Ok(());
    };
    let (k, r) = (&s[..p], &s[p + 1..]);
    if r.len() < 2 {
        return Ok(());
    }
    let (cf, cm, r) = (r[0], r[1], &r[2..]);
    let mut parts = r.splitn(3, |&b| b == 0);
    let (Some(lang), Some(tk), Some(v)) = (parts.next(), parts.next(), parts.next()) else {
        return Ok(());
    };
    let value: Vec<u8>;
    let v = if cf != 0 {
        if cm == 0 {
            match safe_zlib(v) {
                Ok(Some(t)) => {
                    value = t;
                    &value[..]
                }
                Ok(None) => return Ok(()),
                Err(()) => return Err(too_large()),
            }
        } else {
            return Ok(());
        }
    } else {
        v
    };
    let (Ok(_), Ok(_), Ok(v_str)) = (
        std::str::from_utf8(lang),
        std::str::from_utf8(tk),
        std::str::from_utf8(v),
    ) else {
        return Ok(());
    };
    st.text_key(k, || v_str.to_owned());
    st.text_memory(v_str.chars().count())
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let mut fp = Fp::new(data);
    if !accept(fp.read(8)) {
        return Err(Fail::Skip);
    }
    let mut st = State {
        size: (0, 0),
        mode: "",
        dpi: RawDpi::Missing,
        n_frames: false,
        seq_num: None,
        text_memory: 0,
        bbox: false,
    };
    loop {
        let head = fp.read(8);
        let cid = head.get(4..).unwrap_or(&[]);
        let length = be32(head, 0)?;
        if !is_cid(cid) {
            return Err(Fail::Skip);
        }
        let cid = cid[..4].to_vec();
        let s = match call(&mut st, &mut fp, &cid, length)? {
            Chunk::End => break,
            Chunk::Data(s) => s,
            Chunk::Unknown => fp.safe_read(i128::from(length))?.to_vec(),
        };
        let crc = be32(fp.read(4), 0)?;
        if crc32(&s, crc32(&cid, 0)) != crc {
            return Err(Fail::Skip);
        }
    }
    Ok(Opened::new("PNG", st.size, !st.mode.is_empty(), st.dpi))
}
