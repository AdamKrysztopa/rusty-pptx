//! WebP: Pillow hands the bytes to libwebp's demuxer. This is a port of `WebPDemux` (src/demux/demux.c)
//! plus the bitstream-header checks of `WebPGetFeatures`; see DIV-030 for what it does not reproduce.

use super::util::opened;
use crate::image::fp::{Fail, Fp, R, bomb_check, le16};
use crate::image::{Opened, RawDpi};

const MAX_CHUNK_PAYLOAD: u64 = u32::MAX as u64 - 8 - 1;
const MAX_IMAGE_AREA: u64 = 1 << 32;

pub(crate) fn accept(prefix: &[u8]) -> bool {
    prefix.starts_with(b"RIFF")
        && prefix.get(8..12) == Some(b"WEBP")
        && matches!(prefix.get(12..16), Some(b"VP8 " | b"VP8X" | b"VP8L"))
}

fn le24(b: &[u8], off: usize) -> u64 {
    u64::from(b[off]) | u64::from(b[off + 1]) << 8 | u64::from(b[off + 2]) << 16
}

fn le32(b: &[u8], off: usize) -> u64 {
    u64::from(u32::from_le_bytes([
        b[off],
        b[off + 1],
        b[off + 2],
        b[off + 3],
    ]))
}

struct Mem<'a> {
    buf: &'a [u8],
    start: usize,
    riff_end: usize,
}

impl Mem<'_> {
    fn remaining(&self) -> usize {
        self.buf.len().saturating_sub(self.start)
    }

    fn size_invalid(&self, n: u64) -> bool {
        n > (self.riff_end - self.start) as u64
    }
}

#[derive(Default, Clone)]
struct Frame {
    x: u64,
    y: u64,
    width: u64,
    height: u64,
    has_image: bool,
    alpha_off: Option<usize>,
    image_off: usize,
}

/// `VP8GetInfo` / `VP8LGetInfo` through `WebPGetFeatures` on a chunk slice; returns the dimensions.
fn features(chunk: &[u8]) -> Result<(u64, u64), ()> {
    if chunk.len() < 8 {
        return Err(());
    }
    let lossless = &chunk[..4] == b"VP8L";
    let size = le32(chunk, 4);
    let d = &chunk[8..];
    if lossless {
        if d.len() < 5 || d[0] != 0x2F || d[4] >> 5 != 0 {
            return Err(());
        }
        let bits = le32(d, 1);
        return Ok(((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1));
    }
    if d.len() < 10 || d[3..6] != [0x9D, 0x01, 0x2A] {
        return Err(());
    }
    let bits = u64::from(d[0]) | u64::from(d[1]) << 8 | u64::from(d[2]) << 16;
    let (w, h) = (
        (u64::from(d[7]) << 8 | u64::from(d[6])) & 0x3FFF,
        (u64::from(d[9]) << 8 | u64::from(d[8])) & 0x3FFF,
    );
    if bits & 1 != 0
        || (bits >> 1) & 7 > 3
        || (bits >> 4) & 1 == 0
        || (bits >> 5) >= size
        || w == 0
        || h == 0
    {
        return Err(());
    }
    Ok((w, h))
}

fn store_frame(mem: &mut Mem, min_size: usize, frame: &mut Frame) -> Result<(), ()> {
    let (mut alpha_chunks, mut image_chunks) = (0, 0);
    if mem.remaining() < 8 || mem.remaining() < min_size {
        return Err(());
    }
    loop {
        let chunk_start = mem.start;
        let fourcc = &mem.buf[mem.start..mem.start + 4];
        let payload = le32(mem.buf, mem.start + 4);
        mem.start += 8;
        if payload > MAX_CHUNK_PAYLOAD {
            return Err(());
        }
        let padded = payload + (payload & 1);
        let avail = (padded as usize).min(mem.remaining());
        if mem.size_invalid(padded) || padded > mem.remaining() as u64 {
            return Err(());
        }
        match fourcc {
            b"ALPH" if alpha_chunks == 0 => {
                alpha_chunks += 1;
                frame.alpha_off = Some(chunk_start);
                mem.start += avail;
            }
            b"VP8L" | b"VP8 " if !(fourcc == b"VP8L" && alpha_chunks > 0) && image_chunks == 0 => {
                let (w, h) = features(&mem.buf[chunk_start..chunk_start + 8 + avail])?;
                frame.width = w;
                frame.height = h;
                frame.image_off = chunk_start;
                frame.has_image = true;
                image_chunks += 1;
                mem.start += avail;
            }
            b"VP8L" if alpha_chunks > 0 => return Err(()),
            _ => {
                mem.start -= 8;
                break;
            }
        }
        if mem.start == mem.riff_end {
            break;
        } else if mem.remaining() < 8 {
            return Err(());
        }
    }
    Ok(())
}

fn demux(data: &[u8]) -> Result<(u64, u64), ()> {
    if data.len() < 12 {
        return Err(());
    }
    let riff_size = le32(data, 4);
    if !(8..=MAX_CHUNK_PAYLOAD).contains(&riff_size) {
        return Err(());
    }
    let riff_end = riff_size as usize + 8;
    if data.len() < riff_end {
        return Err(());
    }
    let mut mem = Mem {
        buf: &data[..riff_end],
        start: 12,
        riff_end,
    };
    let extended = &data[12..16] == b"VP8X";
    let mut frames: Vec<Frame> = Vec::new();
    let (mut canvas, mut flags) = ((0u64, 0u64), 0u8);
    if !extended {
        if mem.remaining() < 8 {
            return Err(());
        }
        let mut f = Frame::default();
        store_frame(&mut mem, 0, &mut f)?;
        canvas = (f.width, f.height);
        frames.push(f);
    } else {
        let (mut found, mut anim_chunks) = (false, 0);
        let mut animation = false;
        if mem.remaining() < 8 {
            return Err(());
        }
        loop {
            let chunk_start = mem.start;
            let fourcc: [u8; 4] = mem.buf[mem.start..mem.start + 4]
                .try_into()
                .map_err(|_| ())?;
            let size = le32(mem.buf, mem.start + 4);
            mem.start += 8;
            if size > MAX_CHUNK_PAYLOAD {
                return Err(());
            }
            let padded = size + (size & 1);
            if mem.size_invalid(padded) {
                return Err(());
            }
            let skip = |mem: &mut Mem| {
                if padded <= mem.remaining() as u64 {
                    mem.start += padded as usize;
                    Ok(())
                } else {
                    Err(())
                }
            };
            match &fourcc {
                b"VP8X" => {
                    if size != 10 || found {
                        return Err(());
                    }
                    found = true;
                    if (mem.remaining() as u64) < padded {
                        return Err(());
                    }
                    flags = mem.buf[mem.start];
                    animation = flags & 0x02 != 0;
                    canvas = (
                        1 + le24(mem.buf, mem.start + 4),
                        1 + le24(mem.buf, mem.start + 7),
                    );
                    if canvas.0 * canvas.1 >= MAX_IMAGE_AREA {
                        return Err(());
                    }
                    mem.start += padded as usize;
                }
                b"ALPH" | b"VP8 " | b"VP8L" => {
                    if anim_chunks > 0 || animation {
                        return Err(());
                    }
                    mem.start -= 8;
                    if !frames.is_empty() || mem.remaining() < 8 {
                        return Err(());
                    }
                    let mut f = Frame::default();
                    store_frame(&mut mem, 0, &mut f)?;
                    frames.push(f);
                }
                b"ANIM" => {
                    if padded < 6 || (mem.remaining() as u64) < padded {
                        return Err(());
                    }
                    if anim_chunks == 0 {
                        anim_chunks += 1;
                        le16(&mem.buf[mem.start + 4..], 0).map_err(|_: Fail| ())?;
                        mem.start += padded as usize;
                    } else {
                        skip(&mut mem)?;
                    }
                }
                b"ANMF" => {
                    if anim_chunks == 0 || padded < 16 || (mem.remaining() as u64) < 16 {
                        return Err(());
                    }
                    let b = &mem.buf[mem.start..];
                    let mut f = Frame {
                        x: 2 * le24(b, 0),
                        y: 2 * le24(b, 3),
                        width: 1 + le24(b, 6),
                        height: 1 + le24(b, 9),
                        ..Frame::default()
                    };
                    mem.start += 16;
                    if f.width * f.height >= MAX_IMAGE_AREA {
                        return Err(());
                    }
                    let begin = mem.start;
                    let payload = padded as usize - 16;
                    store_frame(&mut mem, payload, &mut f)?;
                    if mem.start - begin > payload {
                        return Err(());
                    }
                    if frames.last().is_some_and(|l| !l.has_image) {
                        return Err(());
                    }
                    if animation {
                        frames.push(f);
                    }
                }
                _ => skip(&mut mem)?,
            }
            let _ = chunk_start;
            if mem.start == mem.riff_end {
                break;
            } else if mem.remaining() < 8 {
                return Err(());
            }
        }
        if !extended || !found {
            return Err(());
        }
    }
    if canvas.0 == 0 || canvas.1 == 0 || frames.is_empty() || flags & !0x3E != 0 {
        return Err(());
    }
    let animation = flags & 0x02 != 0;
    for (n, f) in frames.iter().enumerate() {
        if !animation && n > 0 {
            return Err(());
        }
        if !f.has_image || f.width == 0 || f.height == 0 {
            return Err(());
        }
        if f.alpha_off.is_some_and(|a| a > f.image_off) {
            return Err(());
        }
        let fits = if animation {
            f.x + f.width <= canvas.0 && f.y + f.height <= canvas.1
        } else {
            f.x == 0 && f.y == 0 && f.width == canvas.0 && f.height == canvas.1
        };
        if !fits {
            return Err(());
        }
    }
    Ok(canvas)
}

pub(crate) fn open(data: &[u8]) -> R<Opened> {
    let s = Fp::new(data).read(30);
    if !accept(s) {
        return Err(Fail::Skip);
    }
    let hint = match &s[12..16] {
        b"VP8 " if s.len() >= 30 && s[23..26] == [0x9D, 0x01, 0x2A] => Some((
            i128::from(le16(s, 26)? & 0x3FFF),
            i128::from(le16(s, 28)? & 0x3FFF),
        )),
        b"VP8X" if s.len() >= 30 => {
            Some((i128::from(le24(s, 24)) + 1, i128::from(le24(s, 27)) + 1))
        }
        b"VP8L" if s.len() >= 25 && s[20] == 0x2F => {
            let bits = le32(s, 21);
            Some((
                i128::from(bits & 0x3FFF) + 1,
                i128::from((bits >> 14) & 0x3FFF) + 1,
            ))
        }
        _ => None,
    };
    if let Some(size) = hint {
        bomb_check(size, None, true)?;
    }
    let (w, h) =
        demux(data).map_err(|()| Fail::raise("OSError", "could not create decoder object"))?;
    opened("WEBP", (i128::from(w), i128::from(h)), RawDpi::Missing)
}
