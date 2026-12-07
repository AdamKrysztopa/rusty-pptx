//! The part of libpng 1.6.58 that FreeType's `Load_SBit_Png` depends on for the size of a
//! bitmap and for refusing a damaged one: `png_read_info`, the row loop of `png_read_image`
//! over `png_read_IDAT_data`, and `png_read_end`, as far as they raise an error
//! (`png_error`, `png_chunk_error`) and not a warning (`png_warning`, a benign error), which
//! FreeType's callback ignores. Pixels are not produced.

use flate2::{Decompress, FlushDecompress, Status};

const SIGNATURE: [u8; 8] = [0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];

/// `PNG_IDAT_READ_SIZE`: the most `png_read_IDAT_data` hands to zlib at a time.
const IDAT_READ_SIZE: usize = 8192;
/// `png_chunk_max`, which bounds the same.
const CHUNK_MAX: usize = 8_000_000;
/// `PNG_INFLATE_BUF_SIZE`: the scratch of the checking read in `png_read_finish_IDAT`.
const CHECK_BUF: usize = 1024;
/// `PNG_USER_WIDTH_MAX` and `PNG_USER_HEIGHT_MAX`.
const USER_MAX: u32 = 1_000_000;

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    /// libpng raised an error: FreeType reports `Invalid_File_Format`.
    Broken,
    /// A bitmap larger than FreeType keeps (`Array_Too_Large`).
    TooLarge,
}

/// What FreeType asks of the image: `Populate` for an `sbix` glyph, which takes its size from
/// the PNG and refuses one beyond 0x7FFF, or `Size` for a strike that names the size, where
/// an image of another size is left unread after its header.
#[derive(Clone, Copy)]
pub enum Want {
    Size(u32, u32),
    Populate,
}

/// Width and height of a PNG image that FreeType's use of libpng reads without error.
pub fn dimensions(data: &[u8], want: Want) -> Result<(u32, u32), Error> {
    let mut png = Png::new(data);
    png.read_info()?;
    let (width, height) = (png.width, png.height);
    match want {
        Want::Size(w, h) if (w, h) != (width, height) => return Ok((width, height)),
        Want::Populate if width > 0x7FFF || height > 0x7FFF => return Err(Error::TooLarge),
        _ => {}
    }
    png.read_image()?;
    png.read_end()?;
    Ok((width, height))
}

const IDAT: [u8; 4] = *b"IDAT";

fn critical(name: &[u8; 4]) -> bool {
    name[0] & 0x20 == 0
}

/// `check_chunk_name`: four letters, the reserved byte upper case.
fn valid_name(name: &[u8; 4]) -> bool {
    name.iter().all(u8::is_ascii_alphabetic) && name[2].is_ascii_uppercase()
}

/// The chunks `png_handle_chunk` has a handler for besides `IDAT`: it refuses them before
/// `IHDR` ("missing IHDR"); any other is read by `png_handle_unknown`, which does not.
const KNOWN: [&[u8; 4]; 22] = [
    b"IHDR", b"PLTE", b"IEND", b"bKGD", b"cHRM", b"cICP", b"cLLI", b"eXIf", b"gAMA", b"hIST",
    b"iCCP", b"iTXt", b"mDCV", b"oFFs", b"pCAL", b"pHYs", b"sBIT", b"sCAL", b"sPLT", b"sRGB",
    b"tEXt", b"tIME",
];
const KNOWN_MORE: [&[u8; 4]; 2] = [b"tRNS", b"zTXt"];

struct Png<'a> {
    data: &'a [u8],
    pos: usize,
    width: u32,
    height: u32,
    bits_per_pixel: u32,
    color_type: u8,
    interlaced: bool,
    have_ihdr: bool,
    have_plte: bool,
    have_idat: bool,
    after_idat: bool,
    zstream_ended: bool,
    /// The body of the `IDAT` chunk being read: where it starts and ends.
    idat_body: usize,
    idat_end: usize,
    z: Decompress,
    /// Declared zlib `CINFO` nibble (`window_bits = cinfo + 8`); buffered bytes when `< 7`.
    cinfo: Option<u8>,
    zbuf: Vec<u8>,
    input: &'a [u8],
}

impl<'a> Png<'a> {
    fn new(data: &'a [u8]) -> Png<'a> {
        Png {
            data,
            pos: 0,
            width: 0,
            height: 0,
            bits_per_pixel: 0,
            color_type: 0,
            interlaced: false,
            have_ihdr: false,
            have_plte: false,
            have_idat: false,
            after_idat: false,
            zstream_ended: false,
            idat_body: 0,
            idat_end: 0,
            z: Decompress::new(true),
            cinfo: None,
            zbuf: Vec::new(),
            input: &[],
        }
    }

    fn take(&mut self, n: usize) -> Result<&'a [u8], Error> {
        let end = self.pos.checked_add(n).ok_or(Error::Broken)?;
        let bytes = self.data.get(self.pos..end).ok_or(Error::Broken)?;
        self.pos = end;
        Ok(bytes)
    }

    /// `png_read_chunk_header`.
    fn header(&mut self) -> Result<(usize, [u8; 4]), Error> {
        let head = self.take(8)?;
        let length = u32::from_be_bytes([head[0], head[1], head[2], head[3]]);
        let name = [head[4], head[5], head[6], head[7]];
        if length >= 0x8000_0000 || !valid_name(&name) {
            return Err(Error::Broken);
        }
        Ok((length as usize, name))
    }

    /// `png_crc_finish_critical`: skip what is left of the body, read the checksum and
    /// compare it. A mismatch is an error for a critical chunk and a warning for any other
    /// and for a chunk read `as_ancillary`.
    fn finish(
        &mut self,
        name: &[u8; 4],
        body: usize,
        length: usize,
        as_ancillary: bool,
    ) -> Result<(), Error> {
        let end = body.checked_add(length).ok_or(Error::Broken)?;
        if end > self.data.len() {
            return Err(Error::Broken);
        }
        self.pos = self.pos.max(end);
        let stored = self.take(4)?;
        let mut crc = crc32fast::Hasher::new();
        crc.update(name);
        crc.update(&self.data[body..end]);
        if crc.finalize().to_be_bytes() != stored && !as_ancillary && critical(name) {
            return Err(Error::Broken);
        }
        Ok(())
    }

    /// `png_read_info`.
    fn read_info(&mut self) -> Result<(), Error> {
        if self.take(8)? != SIGNATURE {
            return Err(Error::Broken);
        }
        loop {
            let (length, name) = self.header()?;
            let body = self.pos;
            if name == IDAT {
                if !self.have_ihdr || (self.color_type == 3 && !self.have_plte) {
                    return Err(Error::Broken);
                }
                self.have_idat = true;
                self.idat_body = body;
                self.idat_end = body + length;
                return Ok(());
            }
            self.handle_chunk(name, body, length)?;
        }
    }

    /// `png_handle_chunk` and `png_handle_unknown` for every chunk but `IDAT`.
    fn handle_chunk(&mut self, name: [u8; 4], body: usize, length: usize) -> Result<(), Error> {
        let known = KNOWN.contains(&&name) || KNOWN_MORE.contains(&&name);
        if !known {
            self.finish(&name, body, length, false)?;
            return if critical(&name) {
                Err(Error::Broken)
            } else {
                Ok(())
            };
        }
        if &name != b"IHDR" && !self.have_ihdr {
            return Err(Error::Broken);
        }
        match &name {
            b"IHDR" => {
                if self.have_ihdr || length != 13 {
                    return Err(Error::Broken);
                }
                self.finish(&name, body, length, false)?;
                self.header_fields(&self.data[body..body + 13])
            }
            b"PLTE" => self.plte(body, length),
            b"IEND" => {
                // `IEND` follows the image data; its length and checksum only warn.
                if !self.after_idat {
                    return Err(Error::Broken);
                }
                self.finish(&name, body, length, true)
            }
            // The other ancillary chunks: what is wrong with them is a benign error.
            _ => self.finish(&name, body, length, false),
        }
    }

    /// `png_handle_IHDR` and `png_check_IHDR`.
    fn header_fields(&mut self, b: &[u8]) -> Result<(), Error> {
        let width = u32::from_be_bytes([b[0], b[1], b[2], b[3]]);
        let height = u32::from_be_bytes([b[4], b[5], b[6], b[7]]);
        let (depth, color_type, compression, filter, interlace) = (b[8], b[9], b[10], b[11], b[12]);
        self.have_ihdr = true;
        if width > 0x7FFF_FFFF || height > 0x7FFF_FFFF {
            return Err(Error::Broken);
        }
        let channels = match color_type {
            0 | 3 => 1,
            2 => 3,
            4 => 2,
            6 => 4,
            _ => return Err(Error::Broken),
        };
        let depth_ok = [1, 2, 4, 8, 16].contains(&depth)
            && !(color_type == 3 && depth > 8)
            && !([2, 4, 6].contains(&color_type) && depth < 8);
        if width == 0
            || height == 0
            || width > USER_MAX
            || height > USER_MAX
            || !depth_ok
            || interlace > 1
            || compression != 0
            || filter != 0
        {
            return Err(Error::Broken);
        }
        self.width = width;
        self.height = height;
        self.color_type = color_type;
        self.bits_per_pixel = channels * u32::from(depth);
        self.interlaced = interlace == 1;
        Ok(())
    }

    /// `png_handle_PLTE`: an error for a colour-mapped image, a warning for any other.
    fn plte(&mut self, body: usize, length: usize) -> Result<(), Error> {
        let palette = self.color_type == 3;
        let problem = self.have_plte
            || self.have_idat
            || self.color_type & 2 == 0
            || length > 3 * 256
            || !length.is_multiple_of(3);
        self.finish(b"PLTE", body, length, !palette)?;
        if problem {
            return if palette { Err(Error::Broken) } else { Ok(()) };
        }
        // `png_set_PLTE`: an empty palette is invalid, whatever the image.
        if length == 0 {
            return Err(Error::Broken);
        }
        self.have_plte = true;
        Ok(())
    }

    /// The passes of `png_read_image`: width and height of the rows each reads.
    fn passes(&self) -> Vec<(u32, u32)> {
        const PASSES: [(u32, u32, u32, u32); 7] = [
            (0, 0, 8, 8),
            (4, 0, 8, 8),
            (0, 4, 4, 8),
            (2, 0, 4, 4),
            (0, 2, 2, 4),
            (1, 0, 2, 2),
            (0, 1, 1, 2),
        ];
        let passes: &[(u32, u32, u32, u32)] = if self.interlaced {
            &PASSES
        } else {
            &[(0, 0, 1, 1)]
        };
        passes
            .iter()
            .filter_map(|&(x0, y0, dx, dy)| {
                let w = self.width.checked_sub(x0).map_or(0, |v| v.div_ceil(dx));
                let h = self.height.checked_sub(y0).map_or(0, |v| v.div_ceil(dy));
                (w > 0 && h > 0).then_some((w, h))
            })
            .collect()
    }

    /// `png_read_image`: every row, each with a filter byte libpng accepts, then
    /// `png_read_finish_row`'s `png_read_finish_IDAT`.
    fn read_image(&mut self) -> Result<(), Error> {
        let mut row = Vec::new();
        for (w, h) in self.passes() {
            let len = 1 + (u64::from(w) * u64::from(self.bits_per_pixel)).div_ceil(8) as usize;
            row.resize(len, 0);
            for _ in 0..h {
                self.read_idat_data(Some(&mut row))?;
                if row[0] >= 5 {
                    return Err(Error::Broken);
                }
            }
        }
        self.finish_idat()?;
        if let Some(cinfo) = self.cinfo
            && cinfo < 7
        {
            check_zlib_window(&self.zbuf, 1usize << (cinfo + 8))?;
        }
        Ok(())
    }

    /// `png_read_finish_IDAT`.
    fn finish_idat(&mut self) -> Result<(), Error> {
        if !self.zstream_ended {
            self.read_idat_data(None)?;
            self.zstream_ended = true;
            self.after_idat = true;
        }
        self.finish(&IDAT, self.idat_body, self.idat_end - self.idat_body, false)
    }

    /// `png_read_IDAT_data`: fill `out` from the `IDAT` chunks, or, with `None`, swallow what
    /// is left of the stream.
    fn read_idat_data(&mut self, mut out: Option<&mut [u8]>) -> Result<(), Error> {
        let mut filled = 0;
        let mut extra = 0usize;
        let mut scratch = [0u8; CHECK_BUF];
        loop {
            if self.input.is_empty() {
                while self.pos == self.idat_end {
                    self.finish(&IDAT, self.idat_body, self.idat_end - self.idat_body, false)?;
                    let (length, name) = self.header()?;
                    if name != IDAT {
                        return Err(Error::Broken);
                    }
                    self.idat_body = self.pos;
                    self.idat_end = self.pos + length;
                }
                let n = IDAT_READ_SIZE.min(CHUNK_MAX).min(self.idat_end - self.pos);
                self.input = self.take(n)?;
            }
            if self.cinfo.is_none()
                && let Some(&cmf) = self.input.first()
            {
                self.cinfo = Some(cmf >> 4);
            }
            let dest: &mut [u8] = match out.as_deref_mut() {
                Some(row) => &mut row[filled..],
                None => &mut scratch,
            };
            let (before_in, before_out) = (self.z.total_in(), self.z.total_out());
            let status = self.z.decompress(self.input, dest, FlushDecompress::None);
            let consumed = (self.z.total_in() - before_in) as usize;
            let produced = (self.z.total_out() - before_out) as usize;
            if self.cinfo.is_some_and(|c| c < 7) && consumed > 0 {
                self.zbuf.extend_from_slice(&self.input[..consumed]);
            }
            self.input = &self.input[consumed..];
            match out {
                Some(_) => filled += produced,
                None => extra += produced,
            }
            match status {
                Ok(Status::StreamEnd) => {
                    self.zstream_ended = true;
                    self.after_idat = true;
                    break;
                }
                Ok(Status::Ok) => {}
                _ if out.is_none() => return Ok(()),
                _ => return Err(Error::Broken),
            }
            let more = match &out {
                Some(row) => filled < row.len(),
                None => extra > 0,
            };
            if !more {
                break;
            }
        }
        match &out {
            Some(row) if filled < row.len() => Err(Error::Broken),
            _ => Ok(()),
        }
    }

    /// `png_read_end`: the chunks after the image, up to `IEND`.
    fn read_end(&mut self) -> Result<(), Error> {
        loop {
            let (length, name) = self.header()?;
            let body = self.pos;
            if name != IDAT {
                self.after_idat = true;
            }
            if name == IDAT {
                self.finish(&name, body, length, false)?;
            } else {
                self.handle_chunk(name, body, length)?;
            }
            if &name == b"IEND" {
                return Ok(());
            }
        }
    }
}

struct BitReader<'a> {
    data: &'a [u8],
    pos: usize,
    buf: u64,
    bits: u32,
}

impl<'a> BitReader<'a> {
    fn new(data: &'a [u8]) -> Self {
        Self {
            data,
            pos: 0,
            buf: 0,
            bits: 0,
        }
    }

    fn fill(&mut self, n: u32) -> Result<(), Error> {
        while self.bits < n {
            let b = *self.data.get(self.pos).ok_or(Error::Broken)?;
            self.pos += 1;
            self.buf |= u64::from(b) << self.bits;
            self.bits += 8;
        }
        Ok(())
    }

    fn take(&mut self, n: u32) -> Result<u32, Error> {
        if n == 0 {
            return Ok(0);
        }
        self.fill(n)?;
        let v = (self.buf & ((1u64 << n) - 1)) as u32;
        self.buf >>= n;
        self.bits -= n;
        Ok(v)
    }

    fn align_byte(&mut self) {
        let drop = self.bits & 7;
        self.buf >>= drop;
        self.bits -= drop;
    }

    fn take_u16_aligned(&mut self) -> Result<u16, Error> {
        let lo = self.take(8)? as u16;
        let hi = self.take(8)? as u16;
        Ok(lo | (hi << 8))
    }

    fn skip_bytes_aligned(&mut self, mut n: usize) -> Result<(), Error> {
        while n > 0 && self.bits >= 8 {
            self.buf >>= 8;
            self.bits -= 8;
            n -= 1;
        }
        let end = self.pos.checked_add(n).ok_or(Error::Broken)?;
        if end > self.data.len() {
            return Err(Error::Broken);
        }
        self.pos = end;
        Ok(())
    }
}

struct Huff {
    counts: [u16; 16],
    symbols: Vec<u16>,
}

impl Huff {
    fn build(lengths: &[u8]) -> Result<Self, Error> {
        let mut counts = [0u16; 16];
        for &len in lengths {
            if len > 15 {
                return Err(Error::Broken);
            }
            if len > 0 {
                counts[usize::from(len)] += 1;
            }
        }
        let mut offsets = [0u16; 16];
        let mut total = 0u16;
        for bits in 1..=15 {
            offsets[bits] = total;
            total += counts[bits];
        }
        let mut symbols = vec![0u16; usize::from(total)];
        for (sym, &len) in lengths.iter().enumerate() {
            if len > 0 {
                let slot = usize::from(offsets[usize::from(len)]);
                symbols[slot] = sym as u16;
                offsets[usize::from(len)] += 1;
            }
        }
        Ok(Self { counts, symbols })
    }

    fn decode(&self, r: &mut BitReader<'_>) -> Result<u16, Error> {
        let mut code = 0i32;
        let mut first = 0i32;
        let mut index = 0usize;
        for len in 1..=15 {
            code |= r.take(1)? as i32;
            let count = i32::from(self.counts[len]);
            if code - count < first {
                return self
                    .symbols
                    .get(index + (code - first) as usize)
                    .copied()
                    .ok_or(Error::Broken);
            }
            index += count as usize;
            first = (first + count) << 1;
            code <<= 1;
        }
        Err(Error::Broken)
    }
}

/// Verify that every LZ77 back-reference distance in a zlib stream fits within `max_dist`,
/// matching libpng's enforcement of the declared zlib header window size.
fn check_zlib_window(zdata: &[u8], max_dist: usize) -> Result<(), Error> {
    const LEN_EXTRA: [u32; 29] = [
        0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0,
    ];
    const DIST_BASE: [usize; 30] = [
        1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537,
        2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577,
    ];
    const DIST_EXTRA: [u32; 30] = [
        0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12,
        13, 13,
    ];
    const CL_ORDER: [usize; 19] = [
        16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15,
    ];

    if zdata.len() < 2 {
        return Err(Error::Broken);
    }
    let start = if zdata[1] & 0x20 != 0 { 6 } else { 2 };
    let deflate = zdata.get(start..).ok_or(Error::Broken)?;
    let mut r = BitReader::new(deflate);

    loop {
        let bfinal = r.take(1)?;
        let btype = r.take(2)?;
        match btype {
            0 => {
                r.align_byte();
                let len = r.take_u16_aligned()?;
                let _nlen = r.take_u16_aligned()?;
                r.skip_bytes_aligned(usize::from(len))?;
            }
            1 | 2 => {
                let (litlen, dist) = if btype == 1 {
                    let mut ll = [0u8; 288];
                    ll[..144].fill(8);
                    ll[144..256].fill(9);
                    ll[256..280].fill(7);
                    ll[280..288].fill(8);
                    let dl = [5u8; 32];
                    (Huff::build(&ll)?, Huff::build(&dl)?)
                } else {
                    let hlit = r.take(5)? as usize + 257;
                    let hdist = r.take(5)? as usize + 1;
                    let hclen = r.take(4)? as usize + 4;
                    let mut cl_lens = [0u8; 19];
                    for &idx in &CL_ORDER[..hclen] {
                        cl_lens[idx] = r.take(3)? as u8;
                    }
                    let cl = Huff::build(&cl_lens)?;
                    let total = hlit + hdist;
                    let mut lens = Vec::with_capacity(total);
                    while lens.len() < total {
                        match cl.decode(&mut r)? {
                            s @ 0..=15 => lens.push(s as u8),
                            16 => {
                                let prev = *lens.last().ok_or(Error::Broken)?;
                                let rep = r.take(2)? as usize + 3;
                                lens.resize(lens.len() + rep, prev);
                            }
                            17 => {
                                let rep = r.take(3)? as usize + 3;
                                lens.resize(lens.len() + rep, 0);
                            }
                            18 => {
                                let rep = r.take(7)? as usize + 11;
                                lens.resize(lens.len() + rep, 0);
                            }
                            _ => return Err(Error::Broken),
                        }
                    }
                    if lens.len() != total {
                        return Err(Error::Broken);
                    }
                    (Huff::build(&lens[..hlit])?, Huff::build(&lens[hlit..])?)
                };
                loop {
                    let sym = litlen.decode(&mut r)?;
                    if sym < 256 {
                        continue;
                    }
                    if sym == 256 {
                        break;
                    }
                    let li = usize::from(sym) - 257;
                    let &lextra = LEN_EXTRA.get(li).ok_or(Error::Broken)?;
                    let _ = r.take(lextra)?;
                    let dsym = usize::from(dist.decode(&mut r)?);
                    let &dbase = DIST_BASE.get(dsym).ok_or(Error::Broken)?;
                    let dextra = r.take(DIST_EXTRA[dsym])? as usize;
                    if dbase + dextra > max_dist {
                        return Err(Error::Broken);
                    }
                }
            }
            _ => return Err(Error::Broken),
        }
        if bfinal != 0 {
            break;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use flate2::Compress;
    use flate2::Compression;

    fn chunk(tag: &[u8; 4], body: &[u8]) -> Vec<u8> {
        let mut out = (body.len() as u32).to_be_bytes().to_vec();
        out.extend(tag);
        out.extend(body);
        let mut crc = crc32fast::Hasher::new();
        crc.update(tag);
        crc.update(body);
        out.extend(crc.finalize().to_be_bytes());
        out
    }

    fn ihdr(width: u32, height: u32, depth: u8, color: u8, interlace: u8) -> Vec<u8> {
        let mut body = width.to_be_bytes().to_vec();
        body.extend(height.to_be_bytes());
        body.extend([depth, color, 0, 0, interlace]);
        chunk(b"IHDR", &body)
    }

    fn rows(width: usize, height: usize, bytes_per_pixel: usize, filter: u8) -> Vec<u8> {
        let mut raw = Vec::new();
        for y in 0..height {
            raw.push(filter);
            raw.extend((0..width * bytes_per_pixel).map(|x| (x * 7 + y) as u8));
        }
        raw
    }

    fn deflate(raw: &[u8]) -> Vec<u8> {
        let mut z = Compress::new(Compression::default(), true);
        let mut packed = Vec::with_capacity(raw.len() + 64);
        z.compress_vec(raw, &mut packed, flate2::FlushCompress::Finish)
            .unwrap();
        packed
    }

    fn png(parts: &[Vec<u8>]) -> Vec<u8> {
        let mut out = SIGNATURE.to_vec();
        for part in parts {
            out.extend(part);
        }
        out
    }

    const W: usize = 5;
    const H: usize = 7;

    fn stream() -> Vec<u8> {
        deflate(&rows(W, H, 4, 0))
    }

    fn sound(idat: &[u8]) -> Vec<u8> {
        png(&[
            ihdr(W as u32, H as u32, 8, 6, 0),
            chunk(b"IDAT", idat),
            chunk(b"IEND", &[]),
        ])
    }

    fn size(data: &[u8]) -> Result<(u32, u32), Error> {
        dimensions(data, Want::Populate)
    }

    #[test]
    fn a_sound_image_gives_its_size() {
        assert_eq!(size(&sound(&stream())), Ok((5, 7)));
    }

    #[test]
    fn the_checksum_of_iend_is_not_compared() {
        let mut data = sound(&stream());
        let n = data.len();
        data[n - 1] ^= 1;
        assert_eq!(size(&data), Ok((5, 7)));
    }

    #[test]
    fn a_critical_checksum_is_compared() {
        let mut data = sound(&stream());
        let at = 8 + 8 + 13 + 2;
        data[at] ^= 1;
        assert_eq!(size(&data), Err(Error::Broken));
    }

    #[test]
    fn a_filter_byte_of_5_is_refused() {
        let z = deflate(&rows(W, H, 4, 5));
        assert_eq!(size(&sound(&z)), Err(Error::Broken));
    }

    fn idat(body: &[u8]) -> Vec<u8> {
        chunk(b"IDAT", body)
    }

    fn header() -> Vec<u8> {
        ihdr(W as u32, H as u32, 8, 6, 0)
    }

    fn end() -> Vec<u8> {
        chunk(b"IEND", &[])
    }

    fn bad_adler() -> Vec<u8> {
        let mut z = stream();
        let n = z.len();
        for b in &mut z[n - 4..] {
            *b ^= 0xFF;
        }
        z
    }

    /// Pillow 13.0.0 (libpng 1.6.58) on the same image as the glyph `name` of Mini-png.
    macro_rules! case {
        ($name:ident, $png:expr, $want:expr) => {
            #[test]
            fn $name() {
                let data: Vec<u8> = $png;
                assert_eq!(size(&data), $want);
            }
        };
    }

    case!(
        a_bad_adler_in_the_chunk_of_the_last_row_is_an_error,
        png(&[header(), idat(&bad_adler()), end()]),
        Err(Error::Broken)
    );
    case!(
        a_bad_adler_in_a_later_chunk_is_a_warning,
        {
            let z = bad_adler();
            png(&[
                header(),
                idat(&z[..z.len() - 4]),
                idat(&z[z.len() - 4..]),
                end(),
            ])
        },
        Ok((5, 7))
    );
    case!(
        a_stream_without_its_adler_is_not_enough_image_data,
        {
            let z = stream();
            png(&[header(), idat(&z[..z.len() - 4]), end()])
        },
        Err(Error::Broken)
    );
    case!(
        an_unknown_ancillary_chunk_may_come_before_ihdr,
        png(&[chunk(b"abCd", b"xyz"), header(), idat(&stream()), end()]),
        Ok((5, 7))
    );
    case!(
        a_known_chunk_before_ihdr_is_missing_ihdr,
        png(&[chunk(b"tEXt", b""), header(), idat(&stream()), end()]),
        Err(Error::Broken)
    );
    case!(
        a_chunk_name_with_a_lower_case_reserved_byte_is_invalid,
        png(&[header(), chunk(b"abcd", b""), idat(&stream()), end()]),
        Err(Error::Broken)
    );
    case!(
        an_ancillary_chunk_between_idats_is_not_an_error,
        png(&[
            header(),
            idat(&stream()),
            chunk(b"tEXt", b"a\0b"),
            idat(b""),
            end()
        ]),
        Ok((5, 7))
    );
    case!(
        junk_in_an_idat_after_the_stream_is_a_warning,
        png(&[
            header(),
            idat(&stream()),
            chunk(b"tEXt", b"a\0b"),
            idat(b"junkjunk"),
            end()
        ]),
        Ok((5, 7))
    );
    case!(
        plte_in_a_grayscale_image_is_ignored,
        png(&[
            ihdr(W as u32, H as u32, 8, 0, 0),
            chunk(b"PLTE", &[0; 6]),
            idat(&deflate(&rows(W, H, 1, 0))),
            end(),
        ]),
        Ok((5, 7))
    );
    case!(
        plte_after_idat_in_an_rgba_image_is_a_warning,
        png(&[header(), idat(&stream()), chunk(b"PLTE", &[0; 6]), end()]),
        Ok((5, 7))
    );
    case!(
        plte_of_a_length_that_is_not_a_multiple_of_3_is_a_warning_in_an_rgba_image,
        png(&[header(), chunk(b"PLTE", &[0; 4]), idat(&stream()), end()]),
        Ok((5, 7))
    );
    case!(
        an_empty_plte_is_an_invalid_palette,
        png(&[header(), chunk(b"PLTE", &[]), idat(&stream()), end()]),
        Err(Error::Broken)
    );
    case!(
        iend_before_the_image_is_out_of_place,
        png(&[header(), end(), idat(&stream()), end()]),
        Err(Error::Broken)
    );
    case!(
        an_unknown_critical_chunk_after_the_image_is_an_error,
        png(&[header(), idat(&stream()), chunk(b"ABCD", b""), end()]),
        Err(Error::Broken)
    );
    case!(
        a_missing_iend_is_a_read_error,
        png(&[header(), idat(&stream())]),
        Err(Error::Broken)
    );
    case!(
        a_zero_length_idat_before_the_stream_is_read_through,
        png(&[header(), idat(b""), idat(&stream()), end()]),
        Ok((5, 7))
    );
    case!(
        a_wide_image_with_short_data_is_too_large_before_its_data_is_read,
        png(&[ihdr(40000, 1, 8, 6, 0), idat(&deflate(&[0; 10])), end()]),
        Err(Error::TooLarge)
    );

    #[test]
    fn beyond_7fff_is_too_large_at_the_header() {
        let data = png(&[
            ihdr(40000, 1, 8, 6, 0),
            chunk(b"IDAT", b"notzlib"),
            chunk(b"IEND", &[]),
        ]);
        assert_eq!(size(&data), Err(Error::TooLarge));
        assert_eq!(
            dimensions(&data, Want::Size(1, 1)),
            Ok((40000, 1)),
            "a strike of another size is not read past its header"
        );
    }
}
