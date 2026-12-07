//! Zstandard decoding that reports what libzstd 1.5.7 reports.
//!
//! `zipfile` hands a whole member to `compression.zstd.ZstdDecompressor.decompress`, which
//! drives `ZSTD_decompressStream` with a 32 KiB output block. Which error CPython raises for
//! a damaged frame depends on the order of libzstd's checks, on whether the one-pass shortcut
//! (`frameContentSize` known and at most the first output block, whole frame present) or the
//! streaming path decodes, and on the capacity each block is given. This module follows
//! those paths and checks in libzstd's order; the error texts are `ZSTD_getErrorName`'s.
//!
//! Not reproduced: the legacy v0.5-v0.7 frame decoders libzstd also carries, output beyond
//! the window (libzstd reads overwritten ring-buffer bytes there; this reports corruption),
//! and the prefetching sequence decoder (offsets beyond 16 MiB of history).

pub type ZResult<T> = Result<T, &'static str>;

const CORRUPT: &str = "Data corruption detected";
const SRC_SIZE: &str = "Src size is incorrect";
const DST_SIZE: &str = "Destination buffer is too small";
const PREFIX: &str = "Unknown frame descriptor";
const FRAME_PARAM: &str = "Unsupported frame parameter";
const WINDOW: &str = "Frame requires too much memory for decoding";
const CHECKSUM: &str = "Restored data doesn't match checksum";
const DICT_WRONG: &str = "Dictionary mismatch";
const DICT_CORRUPT: &str = "Dictionary is corrupted";
const LITERALS_HEADER: &str = "Header of Literals' block doesn't respect format specification";

const MAGIC: u32 = 0xFD2F_B528;
const SKIPPABLE_START: u32 = 0x184D_2A50;
const SKIPPABLE_MASK: u32 = 0xFFFF_FFF0;
const BLOCK_SIZE_MAX: usize = 1 << 17;
const WINDOWLOG_MAX: u32 = 31;
const MAX_WINDOW_SIZE: u64 = (1 << 27) + 1;
const WILDCOPY: usize = 32;
const LIT_EXTRA: usize = 1 << 16;
/// The first block of `bytes` the decompressor's output buffer offers.
const FIRST_OUTPUT_BLOCK: u64 = 32 * 1024;

const MAX_LL: usize = 35;
const MAX_ML: usize = 52;
const MAX_OFF: usize = 31;
const LL_LOG: u32 = 9;
const ML_LOG: u32 = 9;
const OFF_LOG: u32 = 8;

fn highbit32(x: u32) -> u32 {
    31 - x.leading_zeros()
}

fn le16(b: &[u8]) -> u32 {
    u32::from(u16::from_le_bytes([b[0], b[1]]))
}

fn le24(b: &[u8]) -> u32 {
    u32::from_le_bytes([b[0], b[1], b[2], 0])
}

fn le32(b: &[u8]) -> u32 {
    u32::from_le_bytes([b[0], b[1], b[2], b[3]])
}

fn le64(b: &[u8]) -> u64 {
    u64::from_le_bytes(b[..8].try_into().expect("eight bytes"))
}

// XXH64 ------------------------------------------------------------------------------------

pub(super) struct Xxh64 {
    v: [u64; 4],
    total: u64,
    buf: [u8; 32],
    filled: usize,
}

const P1: u64 = 0x9E37_79B1_85EB_CA87;
const P2: u64 = 0xC2B2_AE3D_27D4_EB4F;
const P3: u64 = 0x1656_67B1_9E37_79F9;
const P4: u64 = 0x85EB_CA77_C2B2_AE63;
const P5: u64 = 0x27D4_EB2F_1656_67C5;

fn round(acc: u64, input: u64) -> u64 {
    acc.wrapping_add(input.wrapping_mul(P2))
        .rotate_left(31)
        .wrapping_mul(P1)
}

fn merge(acc: u64, val: u64) -> u64 {
    (acc ^ round(0, val)).wrapping_mul(P1).wrapping_add(P4)
}

impl Xxh64 {
    pub(super) fn new() -> Xxh64 {
        Xxh64 {
            v: [P1.wrapping_add(P2), P2, 0, 0u64.wrapping_sub(P1)],
            total: 0,
            buf: [0; 32],
            filled: 0,
        }
    }

    fn stripe(&mut self, s: &[u8]) {
        for (i, v) in self.v.iter_mut().enumerate() {
            *v = round(*v, le64(&s[i * 8..]));
        }
    }

    pub(super) fn update(&mut self, mut data: &[u8]) {
        self.total += data.len() as u64;
        if self.filled > 0 {
            let take = (32 - self.filled).min(data.len());
            self.buf[self.filled..self.filled + take].copy_from_slice(&data[..take]);
            self.filled += take;
            data = &data[take..];
            if self.filled < 32 {
                return;
            }
            let b = self.buf;
            self.stripe(&b);
            self.filled = 0;
        }
        while data.len() >= 32 {
            self.stripe(&data[..32]);
            data = &data[32..];
        }
        self.buf[..data.len()].copy_from_slice(data);
        self.filled = data.len();
    }

    pub(super) fn digest(&self) -> u64 {
        let mut h = if self.total >= 32 {
            let [a, b, c, d] = self.v;
            let mut h = a
                .rotate_left(1)
                .wrapping_add(b.rotate_left(7))
                .wrapping_add(c.rotate_left(12))
                .wrapping_add(d.rotate_left(18));
            for v in self.v {
                h = merge(h, v);
            }
            h
        } else {
            P5
        };
        h = h.wrapping_add(self.total);
        let mut t = &self.buf[..self.filled];
        while t.len() >= 8 {
            h = (h ^ round(0, le64(t)))
                .rotate_left(27)
                .wrapping_mul(P1)
                .wrapping_add(P4);
            t = &t[8..];
        }
        if t.len() >= 4 {
            h = (h ^ u64::from(le32(t)).wrapping_mul(P1))
                .rotate_left(23)
                .wrapping_mul(P2)
                .wrapping_add(P3);
            t = &t[4..];
        }
        for &b in t {
            h = (h ^ u64::from(b).wrapping_mul(P5))
                .rotate_left(11)
                .wrapping_mul(P1);
        }
        h ^= h >> 33;
        h = h.wrapping_mul(P2);
        h ^= h >> 29;
        h = h.wrapping_mul(P3);
        h ^ (h >> 32)
    }
}

// Reverse bit stream (bitstream.h, 64-bit) ---------------------------------------------------

#[derive(PartialEq, Eq, Clone, Copy)]
enum Status {
    Unfinished,
    EndOfBuffer,
    Completed,
    Overflow,
}

struct BitD<'a> {
    data: &'a [u8],
    container: u64,
    consumed: u32,
    ptr: usize,
    zeroed: bool,
}

impl<'a> BitD<'a> {
    fn new(data: &'a [u8]) -> ZResult<BitD<'a>> {
        let n = data.len();
        if n < 1 {
            return Err(SRC_SIZE);
        }
        let last = data[n - 1];
        if last == 0 {
            return Err(CORRUPT);
        }
        let (ptr, container, consumed) = if n >= 8 {
            (n - 8, le64(&data[n - 8..]), 8 - highbit32(u32::from(last)))
        } else {
            let mut c = u64::from(data[0]);
            for (i, shift) in [(1, 8), (2, 16), (3, 24), (4, 32), (5, 40), (6, 48)] {
                if n > i {
                    c += u64::from(data[i]) << shift;
                }
            }
            (0, c, 8 - highbit32(u32::from(last)) + (8 - n as u32) * 8)
        };
        Ok(BitD {
            data,
            container,
            consumed,
            ptr,
            zeroed: false,
        })
    }

    fn look(&self, n: u32) -> u64 {
        let start = 64u32.wrapping_sub(self.consumed).wrapping_sub(n);
        (self.container >> (start & 63)) & ((1u64 << n) - 1)
    }

    fn read(&mut self, n: u32) -> u64 {
        let v = self.look(n);
        self.consumed = self.consumed.wrapping_add(n);
        v
    }

    fn read_fast(&mut self, n: u32) -> u64 {
        let v = (self.container << (self.consumed & 63)) >> ((64 - n) & 63);
        self.consumed = self.consumed.wrapping_add(n);
        v
    }

    fn reload(&mut self) -> Status {
        if self.consumed > 64 {
            self.zeroed = true;
            return Status::Overflow;
        }
        if self.ptr >= 8 {
            self.ptr -= (self.consumed >> 3) as usize;
            self.consumed &= 7;
            self.container = le64(&self.data[self.ptr..]);
            return Status::Unfinished;
        }
        if self.ptr == 0 {
            return if self.consumed < 64 {
                Status::EndOfBuffer
            } else {
                Status::Completed
            };
        }
        let mut n = (self.consumed >> 3) as usize;
        let mut status = Status::Unfinished;
        if self.ptr < n {
            n = self.ptr;
            status = Status::EndOfBuffer;
        }
        self.ptr -= n;
        self.consumed -= (n * 8) as u32;
        self.container = le64(&self.data[self.ptr..]);
        status
    }

    fn at_end(&self) -> bool {
        !self.zeroed && self.ptr == 0 && self.consumed == 64
    }
}

// FSE ---------------------------------------------------------------------------------------

/// `FSE_readNCount`: bytes read, with the symbol count and table log through the out-params.
fn read_ncount(
    norm: &mut [i16],
    max_sv: &mut u32,
    table_log: &mut u32,
    src: &[u8],
) -> Result<usize, ()> {
    if src.len() < 8 {
        let mut buf = [0u8; 8];
        buf[..src.len()].copy_from_slice(src);
        let used = read_ncount(norm, max_sv, table_log, &buf)?;
        return if used > src.len() { Err(()) } else { Ok(used) };
    }
    let iend = src.len() as isize;
    let mut ip: isize = 0;
    let max_sv1 = *max_sv + 1;
    for n in norm.iter_mut().take(max_sv1 as usize) {
        *n = 0;
    }
    let read = |ip: isize| le32(&src[ip as usize..]);
    let mut bit_stream = read(ip);
    let mut nb_bits = (bit_stream & 0xF) as i32 + 5;
    if nb_bits > 15 {
        return Err(());
    }
    bit_stream >>= 4;
    let mut bit_count: i32 = 4;
    *table_log = nb_bits as u32;
    let mut remaining: i32 = (1 << nb_bits) + 1;
    let mut threshold: i32 = 1 << nb_bits;
    nb_bits += 1;
    let mut charnum: u32 = 0;
    let mut previous0 = false;
    loop {
        if previous0 {
            let mut repeats = ((!bit_stream | 0x8000_0000).trailing_zeros() >> 1) as i32;
            while repeats >= 12 {
                charnum += 36;
                if ip <= iend - 7 {
                    ip += 3;
                } else {
                    bit_count -= (8 * (iend - 7 - ip)) as i32;
                    bit_count &= 31;
                    ip = iend - 4;
                }
                bit_stream = read(ip) >> bit_count;
                repeats = ((!bit_stream | 0x8000_0000).trailing_zeros() >> 1) as i32;
            }
            charnum += 3 * repeats as u32;
            bit_stream >>= 2 * repeats;
            bit_count += 2 * repeats;
            charnum += bit_stream & 3;
            bit_count += 2;
            if charnum >= max_sv1 {
                break;
            }
            if ip <= iend - 7 || ip + (bit_count >> 3) as isize <= iend - 4 {
                ip += (bit_count >> 3) as isize;
                bit_count &= 7;
            } else {
                bit_count -= (8 * (iend - 4 - ip)) as i32;
                bit_count &= 31;
                ip = iend - 4;
            }
            bit_stream = read(ip) >> bit_count;
        }
        let max = (2 * threshold - 1) - remaining;
        let mut count;
        if (bit_stream & (threshold as u32 - 1)) < max as u32 {
            count = (bit_stream & (threshold as u32 - 1)) as i32;
            bit_count += nb_bits - 1;
        } else {
            count = (bit_stream & (2 * threshold as u32 - 1)) as i32;
            if count >= threshold {
                count -= max;
            }
            bit_count += nb_bits;
        }
        count -= 1;
        remaining -= count.abs();
        norm[charnum as usize] = count as i16;
        charnum += 1;
        previous0 = count == 0;
        if remaining < threshold {
            if remaining <= 1 {
                break;
            }
            nb_bits = highbit32(remaining as u32) as i32 + 1;
            threshold = 1 << (nb_bits - 1);
        }
        if charnum >= max_sv1 {
            break;
        }
        if ip <= iend - 7 || ip + (bit_count >> 3) as isize <= iend - 4 {
            ip += (bit_count >> 3) as isize;
            bit_count &= 7;
        } else {
            bit_count -= (8 * (iend - 4 - ip)) as i32;
            bit_count &= 31;
            ip = iend - 4;
        }
        bit_stream = read(ip) >> bit_count;
    }
    if remaining != 1 || charnum > max_sv1 || bit_count > 32 {
        return Err(());
    }
    *max_sv = charnum - 1;
    ip += ((bit_count + 7) >> 3) as isize;
    Ok(ip as usize)
}

/// Cell order of the FSE spread: `FSE_TABLESTEP`.
fn spread(norm: &[i16], max_sv: u32, table_log: u32) -> Vec<u16> {
    let size = 1usize << table_log;
    let mask = size - 1;
    let step = (size >> 1) + (size >> 3) + 3;
    let mut sym = vec![0u16; size];
    let mut high = size - 1;
    let counts = &norm[..=max_sv as usize];
    for (s, &n) in counts.iter().enumerate() {
        if n == -1 {
            sym[high] = s as u16;
            high = high.wrapping_sub(1);
        }
    }
    let mut pos = 0usize;
    for (s, &n) in counts.iter().enumerate() {
        for _ in 0..n.max(0) {
            sym[pos] = s as u16;
            pos = (pos + step) & mask;
            while pos > high && high != usize::MAX {
                pos = (pos + step) & mask;
            }
        }
    }
    sym
}

#[derive(Clone, Copy, Default)]
struct SeqCell {
    next: u16,
    add_bits: u8,
    nb_bits: u8,
    base: u32,
}

#[derive(Clone)]
struct SeqTable {
    log: u32,
    cells: Vec<SeqCell>,
}

/// `ZSTD_buildFSETable`.
fn build_seq_table(norm: &[i16], max_sv: u32, log: u32, base: &[u32], bits: &[u8]) -> SeqTable {
    let size = 1usize << log;
    let sym = spread(norm, max_sv, log);
    let mut next = vec![0u32; max_sv as usize + 1];
    for s in 0..=max_sv as usize {
        next[s] = if norm[s] == -1 { 1 } else { norm[s] as u32 };
    }
    let mut cells = vec![SeqCell::default(); size];
    for (u, cell) in cells.iter_mut().enumerate() {
        let s = sym[u] as usize;
        let n = next[s];
        next[s] += 1;
        let nb = log - highbit32(n);
        *cell = SeqCell {
            next: ((n << nb) - size as u32) as u16,
            add_bits: bits[s],
            nb_bits: nb as u8,
            base: base[s],
        };
    }
    SeqTable { log, cells }
}

fn rle_table(base: u32, bits: u8) -> SeqTable {
    SeqTable {
        log: 0,
        cells: vec![SeqCell {
            next: 0,
            add_bits: bits,
            nb_bits: 0,
            base,
        }],
    }
}

const LL_BASE: [u32; MAX_LL + 1] = [
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 18, 20, 22, 24, 28, 32, 40, 48, 64,
    0x80, 0x100, 0x200, 0x400, 0x800, 0x1000, 0x2000, 0x4000, 0x8000, 0x10000,
];
const LL_BITS: [u8; MAX_LL + 1] = [
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 3, 3, 4, 6, 7, 8, 9, 10, 11,
    12, 13, 14, 15, 16,
];
const ML_BASE: [u32; MAX_ML + 1] = [
    3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27,
    28, 29, 30, 31, 32, 33, 34, 35, 37, 39, 41, 43, 47, 51, 59, 67, 83, 99, 0x83, 0x103, 0x203,
    0x403, 0x803, 0x1003, 0x2003, 0x4003, 0x8003, 0x10003,
];
const ML_BITS: [u8; MAX_ML + 1] = [
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    1, 1, 1, 1, 2, 2, 3, 3, 4, 4, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16,
];
const OF_BASE: [u32; MAX_OFF + 1] = [
    0, 1, 1, 5, 0xD, 0x1D, 0x3D, 0x7D, 0xFD, 0x1FD, 0x3FD, 0x7FD, 0xFFD, 0x1FFD, 0x3FFD, 0x7FFD,
    0xFFFD, 0x1FFFD, 0x3FFFD, 0x7FFFD, 0xFFFFD, 0x1FFFFD, 0x3FFFFD, 0x7FFFFD, 0xFFFFFD, 0x1FFFFFD,
    0x3FFFFFD, 0x7FFFFFD, 0xFFFFFFD, 0x1FFFFFFD, 0x3FFFFFFD, 0x7FFFFFFD,
];
const OF_BITS: [u8; MAX_OFF + 1] = [
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25,
    26, 27, 28, 29, 30, 31,
];
const LL_DEFAULT: [i16; MAX_LL + 1] = [
    4, 3, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 1, 1, 1, 2, 2, 2, 2, 2, 2, 2, 2, 2, 3, 2, 1, 1, 1, 1, 1,
    -1, -1, -1, -1,
];
const ML_DEFAULT: [i16; MAX_ML + 1] = [
    1, 4, 3, 2, 2, 2, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, -1, -1, -1, -1, -1, -1, -1,
];
const OF_DEFAULT: [i16; 29] = [
    1, 1, 1, 1, 1, 1, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, -1, -1, -1, -1, -1,
];

struct FseDecoder {
    log: u32,
    symbol: Vec<u8>,
    nb_bits: Vec<u8>,
    new_state: Vec<u16>,
}

/// `FSE_decompress_wksp`, as `HUF_readStats` calls it: at most `capacity` bytes, table log at
/// most `max_log`. Any failure is "corrupt" to every caller.
fn fse_decompress(src: &[u8], capacity: usize, max_log: u32) -> Result<Vec<u8>, ()> {
    let mut norm = [0i16; 256];
    let (mut max_sv, mut log) = (255u32, 0u32);
    let used = read_ncount(&mut norm, &mut max_sv, &mut log, src)?;
    if log > max_log {
        return Err(());
    }
    let body = &src[used..];
    let size = 1usize << log;
    let sym = spread(&norm, max_sv, log);
    let mut next: Vec<u32> = (0..=max_sv as usize)
        .map(|s| if norm[s] == -1 { 1 } else { norm[s] as u32 })
        .collect();
    let mut dec = FseDecoder {
        log,
        symbol: vec![0; size],
        nb_bits: vec![0; size],
        new_state: vec![0; size],
    };
    for (u, &s) in sym.iter().enumerate() {
        let s = s as usize;
        let n = next[s];
        next[s] += 1;
        let nb = log - highbit32(n);
        dec.symbol[u] = s as u8;
        dec.nb_bits[u] = nb as u8;
        dec.new_state[u] = ((n << nb) - size as u32) as u16;
    }
    let mut bit = BitD::new(body).map_err(|_| ())?;
    let mut state1 = bit.read(dec.log) as usize;
    bit.reload();
    let mut state2 = bit.read(dec.log) as usize;
    bit.reload();
    if bit.reload() == Status::Overflow {
        return Err(());
    }
    let step = |state: &mut usize, bit: &mut BitD| -> u8 {
        let sym = dec.symbol[*state];
        let nb = u32::from(dec.nb_bits[*state]);
        *state = dec.new_state[*state] as usize + bit.read(nb) as usize;
        sym
    };
    let mut out = Vec::new();
    loop {
        if out.len() + 2 > capacity {
            return Err(());
        }
        out.push(step(&mut state1, &mut bit));
        if bit.reload() == Status::Overflow {
            out.push(step(&mut state2, &mut bit));
            break;
        }
        if out.len() + 2 > capacity {
            return Err(());
        }
        out.push(step(&mut state2, &mut bit));
        if bit.reload() == Status::Overflow {
            out.push(step(&mut state1, &mut bit));
            break;
        }
    }
    Ok(out)
}

// Huffman -----------------------------------------------------------------------------------

const HUF_FAST_LOG: u32 = 11;
const HUF_MAX_LOG: u32 = 12;
const HUF_SLACK: usize = 16;

#[derive(Clone, Copy, Default)]
struct X2 {
    seq: u16,
    nb: u8,
    len: u8,
}

#[derive(Clone)]
enum HufEntries {
    /// `HUF_DEltX1`: (symbol, bits).
    One(Vec<(u8, u8)>),
    Two(Vec<X2>),
}

#[derive(Clone)]
struct HufTable {
    log: u32,
    entries: HufEntries,
}

struct HufStats {
    weights: [u8; 256],
    rank: [u32; 14],
    symbols: usize,
    log: u32,
    used: usize,
}

/// `HUF_readStats`.
fn read_huf_stats(src: &[u8]) -> Result<HufStats, ()> {
    if src.is_empty() {
        return Err(());
    }
    let mut weights = [0u8; 256];
    let header = src[0] as usize;
    let (o_size, used) = if header >= 128 {
        let o = header - 127;
        let n = o.div_ceil(2);
        if n + 1 > src.len() {
            return Err(());
        }
        for i in (0..o).step_by(2) {
            weights[i] = src[1 + i / 2] >> 4;
            weights[i + 1] = src[1 + i / 2] & 15;
        }
        (o, n + 1)
    } else {
        if header + 1 > src.len() {
            return Err(());
        }
        let decoded = fse_decompress(&src[1..1 + header], 255, 6)?;
        weights[..decoded.len()].copy_from_slice(&decoded);
        (decoded.len(), header + 1)
    };
    let mut rank = [0u32; 14];
    let mut total = 0u32;
    for &w in &weights[..o_size] {
        if w > 12 {
            return Err(());
        }
        rank[w as usize] += 1;
        total += (1u32 << w) >> 1;
    }
    if total == 0 {
        return Err(());
    }
    let log = highbit32(total) + 1;
    if log > HUF_MAX_LOG {
        return Err(());
    }
    let rest = (1u32 << log) - total;
    if (1u32 << highbit32(rest)) != rest {
        return Err(());
    }
    let last = highbit32(rest) + 1;
    weights[o_size] = last as u8;
    rank[last as usize] += 1;
    if rank[1] < 2 || rank[1] & 1 == 1 {
        return Err(());
    }
    Ok(HufStats {
        weights,
        rank,
        symbols: o_size + 1,
        log,
        used,
    })
}

/// `HUF_readDTableX1`: tables of 11 bits or fewer are rescaled to 11, the fast loop's width.
fn build_x1(stats: &HufStats) -> HufTable {
    let log = stats.log;
    let mut base = vec![(0u8, 0u8); 1 << log];
    let mut at = 0usize;
    for w in 1..=log {
        let len = (1usize << w) >> 1;
        for (s, &sw) in stats.weights[..stats.symbols].iter().enumerate() {
            if u32::from(sw) == w {
                for e in &mut base[at..at + len] {
                    *e = (s as u8, (log + 1 - w) as u8);
                }
                at += len;
            }
        }
    }
    if log >= HUF_FAST_LOG {
        return HufTable {
            log,
            entries: HufEntries::One(base),
        };
    }
    let shift = HUF_FAST_LOG - log;
    let entries = (0..1usize << HUF_FAST_LOG)
        .map(|i| base[i >> shift])
        .collect();
    HufTable {
        log: HUF_FAST_LOG,
        entries: HufEntries::One(entries),
    }
}

fn x2_elt(symbol: u32, nb: u32, base_seq: u32, level: u32) -> X2 {
    let seq = if level == 1 {
        symbol
    } else {
        base_seq + (symbol << 8)
    };
    X2 {
        seq: seq as u16,
        nb: nb as u8,
        len: level as u8,
    }
}

fn x2_fill_weight(
    dt: &mut [X2],
    start: usize,
    symbols: &[u8],
    nb: u32,
    table_log: u32,
    base_seq: u32,
    level: u32,
) {
    let length = 1usize << (table_log.wrapping_sub(nb) & 0x1F);
    let mut at = start;
    for &sym in symbols {
        let e = x2_elt(u32::from(sym), nb, base_seq, level);
        for slot in dt.iter_mut().skip(at).take(length) {
            *slot = e;
        }
        at = at.saturating_add(length);
    }
}

struct X2Build<'a> {
    sorted: &'a [u8],
    start: &'a [usize; 15],
    baseline: u32,
    target: u32,
}

impl X2Build<'_> {
    #[allow(clippy::too_many_arguments, clippy::needless_range_loop)]
    fn level2(
        &self,
        dt: &mut [X2],
        at: usize,
        consumed: u32,
        rank_val: &[u32; 13],
        min_weight: i32,
        max_weight1: usize,
        base_seq: u8,
    ) {
        if min_weight > 1 {
            let length = 1usize << (self.target.wrapping_sub(consumed) & 0x1F);
            let e = x2_elt(u32::from(base_seq), consumed, 0, 1);
            let skip = rank_val.get(min_weight as usize).copied().unwrap_or(0) as usize;
            let count = match length {
                2 | 4 => length,
                _ => skip.div_ceil(8) * 8,
            };
            for slot in dt.iter_mut().skip(at).take(count) {
                *slot = e;
            }
        }
        for w in (min_weight.max(1) as usize)..max_weight1 {
            let nb = self.baseline - w as u32;
            let (begin, end) = (self.start[w], self.start[w + 1]);
            x2_fill_weight(
                dt,
                at + rank_val.get(w).copied().unwrap_or(0) as usize,
                &self.sorted[begin..end],
                nb + consumed,
                self.target,
                u32::from(base_seq),
                2,
            );
        }
    }
}

/// `HUF_readDTableX2`: double-symbol table for the dictionary's `maxTableLog` of 12,
/// lowered to 11 when the stream's table fits it.
#[allow(clippy::needless_range_loop)]
fn build_x2(stats: &HufStats) -> HufTable {
    let table_log = stats.log;
    let target = if table_log <= HUF_FAST_LOG {
        HUF_FAST_LOG
    } else {
        HUF_MAX_LOG
    };
    let mut max_w = table_log as usize;
    while max_w > 1 && stats.rank[max_w] == 0 {
        max_w -= 1;
    }
    let mut start = [0usize; 15];
    for w in 1..=max_w {
        start[w + 1] = start[w] + stats.rank[w] as usize;
    }
    let mut next = start;
    let mut sorted = vec![0u8; 256];
    for (s, &w) in stats.weights[..stats.symbols].iter().enumerate() {
        if w > 0 {
            let r = &mut next[w as usize];
            sorted[*r] = s as u8;
            *r += 1;
        }
    }
    let rescale = target as i32 - table_log as i32 - 1;
    let mut rank_val0 = [0u32; 13];
    let mut next_rank_val = 0u32;
    for w in 1..=max_w {
        rank_val0[w] = next_rank_val;
        next_rank_val = next_rank_val
            .wrapping_add(stats.rank[w].wrapping_shl((w as i32 + rescale) as u32 & 0x1F));
    }
    let min_bits = table_log + 1 - max_w as u32;
    let mut rank_val = [[0u32; 13]; 12];
    for consumed in min_bits..(target - min_bits + 1) {
        for w in 1..=max_w {
            rank_val[consumed as usize][w] = rank_val0[w] >> consumed;
        }
    }
    let build = X2Build {
        sorted: &sorted,
        start: &start,
        baseline: table_log + 1,
        target,
    };
    let scale_log = build.baseline as i32 - target as i32;
    let mut dt = vec![X2::default(); 1 << target];
    for w in 1..=max_w {
        let (begin, end) = (start[w], start[w + 1]);
        let nb = build.baseline - w as u32;
        if target - nb >= min_bits {
            let length = 1usize << (target - nb);
            let min_weight = (nb as i32 + scale_log).max(1);
            let mut at = rank_val0[w] as usize;
            for s in begin..end {
                let row = rank_val.get(nb as usize).copied().unwrap_or([0; 13]);
                build.level2(&mut dt, at, nb, &row, min_weight, max_w + 1, sorted[s]);
                at += length;
            }
        } else {
            x2_fill_weight(
                &mut dt,
                rank_val0[w] as usize,
                &sorted[begin..end],
                nb,
                target,
                0,
                1,
            );
        }
    }
    HufTable {
        log: target,
        entries: HufEntries::Two(dt),
    }
}

/// `HUF_selectDecoder`: whether libzstd decodes this section with the double-symbol tables.
fn huf_selects_double(size: usize, csize: usize) -> bool {
    const TIME: [[(u32, u32); 2]; 16] = [
        [(0, 0), (1, 1)],
        [(0, 0), (1, 1)],
        [(150, 216), (381, 119)],
        [(170, 205), (514, 112)],
        [(177, 199), (539, 110)],
        [(197, 194), (644, 107)],
        [(221, 192), (735, 107)],
        [(256, 189), (881, 106)],
        [(359, 188), (1167, 109)],
        [(582, 187), (1570, 114)],
        [(688, 187), (1712, 122)],
        [(825, 186), (1965, 136)],
        [(976, 185), (2131, 150)],
        [(1180, 186), (2070, 175)],
        [(1377, 185), (1731, 202)],
        [(1412, 185), (1695, 202)],
    ];
    let q = if csize >= size { 15 } else { csize * 16 / size };
    let d256 = (size >> 8) as u32;
    let time0 = TIME[q][0].0 + TIME[q][0].1 * d256;
    let mut time1 = TIME[q][1].0 + TIME[q][1].1 * d256;
    time1 += time1 >> 5;
    time1 < time0
}

/// The table `ZSTD_decodeLiteralsBlock` builds for a new section: single-stream sections
/// always get the single-symbol decoder, four-stream ones the one `HUF_selectDecoder` picks.
fn read_huf_table(
    src: &[u8],
    lit_size: usize,
    lit_csize: usize,
    single: bool,
) -> Result<(HufTable, usize), ()> {
    let stats = read_huf_stats(src)?;
    if stats.used >= src.len() {
        return Err(());
    }
    let table = if !single && huf_selects_double(lit_size, lit_csize) {
        build_x2(&stats)
    } else {
        build_x1(&stats)
    };
    Ok((table, stats.used))
}

fn rd64(b: &[u8], at: usize) -> u64 {
    b.get(at..)
        .and_then(|s| s.get(..8))
        .map_or(0, |s| u64::from_le_bytes(s.try_into().unwrap_or([0; 8])))
}

fn put(out: &mut [u8], at: usize, byte: u8) {
    if let Some(slot) = out.get_mut(at) {
        *slot = byte;
    }
}

impl<'a> BitD<'a> {
    /// `BIT_reloadDStreamFast`.
    fn reload_fast(&mut self) -> Status {
        if self.ptr < 8 {
            return Status::Overflow;
        }
        self.ptr = self.ptr.saturating_sub((self.consumed >> 3) as usize);
        self.consumed &= 7;
        self.container = rd64(self.data, self.ptr);
        Status::Unfinished
    }

    /// `HUF_initRemainingDStream`: a stream resumed where the fast loop left it, free to
    /// reload from the whole section.
    fn resume(data: &'a [u8], ptr: usize, consumed: u32) -> BitD<'a> {
        BitD {
            data,
            container: rd64(data, ptr),
            consumed,
            ptr,
            zeroed: false,
        }
    }

    /// `BIT_lookBitsFast`, for `n >= 1`.
    fn look_fast(&self, n: u32) -> u64 {
        (self.container << (self.consumed & 63)) >> ((64 - n) & 63)
    }
}

fn x1_symbol(bit: &mut BitD, dt: &[(u8, u8)], log: u32) -> u8 {
    let (byte, nb) = dt
        .get(bit.look_fast(log) as usize)
        .copied()
        .unwrap_or((0, 0));
    bit.consumed = bit.consumed.wrapping_add(u32::from(nb));
    byte
}

/// `HUF_decodeStreamX1`: fills `out[p..end]`.
fn x1_stream(bit: &mut BitD, out: &mut [u8], mut p: usize, end: usize, dt: &[(u8, u8)], log: u32) {
    if end.saturating_sub(p) > 3 {
        loop {
            let more = bit.reload() == Status::Unfinished;
            if !(more & (p + 3 < end)) {
                break;
            }
            for _ in 0..4 {
                put(out, p, x1_symbol(bit, dt, log));
                p += 1;
            }
        }
    } else {
        bit.reload();
    }
    while p < end {
        put(out, p, x1_symbol(bit, dt, log));
        p += 1;
    }
}

fn x2_symbol(bit: &mut BitD, out: &mut [u8], p: usize, dt: &[X2], log: u32) -> usize {
    let e = dt
        .get(bit.look_fast(log) as usize)
        .copied()
        .unwrap_or_default();
    put(out, p, e.seq as u8);
    put(out, p + 1, (e.seq >> 8) as u8);
    bit.consumed = bit.consumed.wrapping_add(u32::from(e.nb));
    usize::from(e.len)
}

fn x2_last_symbol(bit: &mut BitD, out: &mut [u8], p: usize, dt: &[X2], log: u32) {
    let e = dt
        .get(bit.look_fast(log) as usize)
        .copied()
        .unwrap_or_default();
    put(out, p, e.seq as u8);
    if e.len == 1 {
        bit.consumed = bit.consumed.wrapping_add(u32::from(e.nb));
    } else if bit.consumed < 64 {
        bit.consumed = bit.consumed.wrapping_add(u32::from(e.nb));
        if bit.consumed > 64 {
            bit.consumed = 64;
        }
    }
}

/// `HUF_decodeStreamX2`: fills `out[p..end]`.
fn x2_stream(bit: &mut BitD, out: &mut [u8], mut p: usize, end: usize, dt: &[X2], log: u32) {
    let end_i = end as isize;
    if end.saturating_sub(p) >= 8 {
        let (reach, per_reload) = if log <= HUF_FAST_LOG { (9, 5) } else { (7, 4) };
        loop {
            let more = bit.reload() == Status::Unfinished;
            if !(more & ((p as isize) < end_i - reach)) {
                break;
            }
            for _ in 0..per_reload {
                p += x2_symbol(bit, out, p, dt, log);
            }
        }
    } else {
        bit.reload();
    }
    if end.saturating_sub(p) >= 2 {
        loop {
            let more = bit.reload() == Status::Unfinished;
            if !(more & ((p as isize) <= end_i - 2)) {
                break;
            }
            p += x2_symbol(bit, out, p, dt, log);
        }
        while (p as isize) <= end_i - 2 {
            p += x2_symbol(bit, out, p, dt, log);
        }
    }
    if p < end {
        x2_last_symbol(bit, out, p, dt, log);
    }
}

/// `HUF_decompress1X{1,2}_usingDTable_internal_body`.
fn huf_one_stream(table: &HufTable, src: &[u8], out: &mut [u8], size: usize) -> Result<(), ()> {
    let mut bit = BitD::new(src).map_err(|_| ())?;
    match &table.entries {
        HufEntries::One(dt) => x1_stream(&mut bit, out, 0, size, dt, table.log),
        HufEntries::Two(dt) => x2_stream(&mut bit, out, 0, size, dt, table.log),
    }
    if bit.at_end() { Ok(()) } else { Err(()) }
}

struct Jump {
    start: [usize; 4],
    len: [usize; 4],
}

/// The jump table both four-stream paths read; `Err` where libzstd reports an overflow.
fn jump_table(src: &[u8]) -> Result<Jump, ()> {
    let l1 = le16(src) as usize;
    let l2 = le16(&src[2..]) as usize;
    let l3 = le16(&src[4..]) as usize;
    let l4 = src.len().wrapping_sub(l1 + l2 + l3 + 6);
    if l4 > src.len() {
        return Err(());
    }
    Ok(Jump {
        start: [6, 6 + l1, 6 + l1 + l2, 6 + l1 + l2 + l3],
        len: [l1, l2, l3, l4],
    })
}

/// `HUF_decompress4X{1,2}_usingDTable_internal_body`: the four streams in lock step while
/// all have bytes to reload, then each to its end.
fn huf_four_strict(table: &HufTable, src: &[u8], size: usize, out: &mut [u8]) -> Result<(), ()> {
    if src.len() < 10 || size < 6 {
        return Err(());
    }
    let jump = jump_table(src)?;
    let seg = size.div_ceil(4);
    if 3 * seg > size {
        return Err(());
    }
    let ends = [seg, 2 * seg, 3 * seg, size];
    let mut op = [0, seg, 2 * seg, 3 * seg];
    let slice = |i: usize| &src[jump.start[i]..jump.start[i] + jump.len[i]];
    let mut bits = [
        BitD::new(slice(0)).map_err(|_| ())?,
        BitD::new(slice(1)).map_err(|_| ())?,
        BitD::new(slice(2)).map_err(|_| ())?,
        BitD::new(slice(3)).map_err(|_| ())?,
    ];
    let log = table.log;
    if size - op[3] >= 8 {
        let mut go = true;
        match &table.entries {
            HufEntries::One(dt) => {
                while go && op[3] < size - 3 {
                    for _ in 0..4 {
                        for s in 0..4 {
                            put(out, op[s], x1_symbol(&mut bits[s], dt, log));
                            op[s] += 1;
                        }
                    }
                    for b in &mut bits {
                        go &= b.reload_fast() == Status::Unfinished;
                    }
                }
            }
            HufEntries::Two(dt) => {
                while go && op[3] < size - 7 {
                    for _ in 0..4 {
                        for s in 0..4 {
                            op[s] += x2_symbol(&mut bits[s], out, op[s], dt, log);
                        }
                    }
                    for b in &mut bits {
                        go &= b.reload_fast() == Status::Unfinished;
                    }
                }
            }
        }
    }
    if op[0] > ends[0] || op[1] > ends[1] || op[2] > ends[2] {
        return Err(());
    }
    let mut finished = true;
    for s in 0..4 {
        match &table.entries {
            HufEntries::One(dt) => x1_stream(&mut bits[s], out, op[s], ends[s], dt, log),
            HufEntries::Two(dt) => x2_stream(&mut bits[s], out, op[s], ends[s], dt, log),
        }
        finished &= bits[s].at_end();
    }
    if finished { Ok(()) } else { Err(()) }
}

/// `HUF_decompress4X{1,2}_usingDTable_internal_fast`: `Ok(false)` where libzstd hands the
/// section to the strict decoder. The loop never checks that a stream's bits were used up
/// exactly, only that none ran past its start, so a damaged stream can decode to other
/// bytes without an error.
#[allow(clippy::needless_range_loop)]
fn huf_four_fast(table: &HufTable, src: &[u8], size: usize, out: &mut [u8]) -> Result<bool, ()> {
    if size == 0 {
        return Ok(false);
    }
    if src.len() < 10 {
        return Err(());
    }
    if table.log != HUF_FAST_LOG {
        return Ok(false);
    }
    let jump = jump_table_raw(src);
    let [l1, l2, l3, l4] = jump.len;
    if l1 < 8 || l2 < 8 || l3 < 8 || l4 < 8 {
        return Ok(false);
    }
    if l4 > src.len() {
        return Err(());
    }
    let iend = jump.start;
    let mut ip = [iend[1] - 8, iend[2] - 8, iend[3] - 8, src.len() - 8];
    let seg = size.div_ceil(4);
    let mut op = [0, seg, 2 * seg, 3 * seg];
    if op[3] >= size {
        return Ok(false);
    }
    let init = |ip: usize| {
        let last = src[ip + 7];
        let consumed = if last == 0 {
            0
        } else {
            8 - highbit32(u32::from(last))
        };
        (rd64(src, ip) | 1) << consumed
    };
    let mut bits = [init(ip[0]), init(ip[1]), init(ip[2]), init(ip[3])];
    let ends = [seg, 2 * seg, 3 * seg, size];
    let reload = |s: usize, bits: &mut [u64; 4], ip: &mut [usize; 4]| {
        let ctz = bits[s].trailing_zeros();
        ip[s] = ip[s].saturating_sub((ctz >> 3) as usize);
        bits[s] = rd64(src, ip[s]) | 1;
        bits[s] <<= ctz & 7;
    };
    loop {
        let olimit = match &table.entries {
            HufEntries::One(_) => {
                let iters = (size.saturating_sub(op[3]) / 5).min(ip[0] / 7);
                op[3] + iters * 5
            }
            HufEntries::Two(_) => {
                let mut iters = ip[0] / 7;
                for s in 0..4 {
                    iters = iters.min(ends[s].saturating_sub(op[s]) / 10);
                }
                op[3] + iters * 5
            }
        };
        if op[3] == olimit {
            break;
        }
        if (1..4).any(|s| ip[s] < ip[s - 1]) {
            break;
        }
        match &table.entries {
            HufEntries::One(dt) => loop {
                for k in 0..5 {
                    for s in 0..4 {
                        let (sym, nb) = dt.get((bits[s] >> 53) as usize).copied().unwrap_or((0, 0));
                        bits[s] <<= nb & 0x3F;
                        put(out, op[s] + k, sym);
                    }
                }
                for s in 0..4 {
                    op[s] += 5;
                    reload(s, &mut bits, &mut ip);
                }
                if op[3] >= olimit {
                    break;
                }
            },
            HufEntries::Two(dt) => {
                let decode =
                    |s: usize, bits: &mut [u64; 4], op: &mut [usize; 4], out: &mut [u8]| {
                        let e = dt
                            .get((bits[s] >> 53) as usize)
                            .copied()
                            .unwrap_or_default();
                        put(out, op[s], e.seq as u8);
                        put(out, op[s] + 1, (e.seq >> 8) as u8);
                        bits[s] <<= e.nb & 0x3F;
                        op[s] += usize::from(e.len);
                    };
                loop {
                    for _ in 0..5 {
                        for s in 0..3 {
                            decode(s, &mut bits, &mut op, out);
                        }
                    }
                    decode(3, &mut bits, &mut op, out);
                    for s in 0..4 {
                        decode(3, &mut bits, &mut op, out);
                        reload(s, &mut bits, &mut ip);
                    }
                    if op[3] >= olimit {
                        break;
                    }
                }
            }
        }
    }
    let mut seg_end = 0usize;
    for i in 0..4 {
        seg_end = if seg <= size - seg_end {
            seg_end + seg
        } else {
            size
        };
        if op[i] > seg_end || (ip[i] as isize) < iend[i] as isize - 8 {
            return Err(());
        }
        let mut bit = BitD::resume(src, ip[i], bits[i].trailing_zeros());
        match &table.entries {
            HufEntries::One(dt) => x1_stream(&mut bit, out, op[i], seg_end, dt, HUF_FAST_LOG),
            HufEntries::Two(dt) => x2_stream(&mut bit, out, op[i], seg_end, dt, HUF_FAST_LOG),
        }
    }
    Ok(true)
}

/// The jump table with its fourth length wrapped, as the fast loop's argument setup reads it.
fn jump_table_raw(src: &[u8]) -> Jump {
    let l1 = le16(src) as usize;
    let l2 = le16(&src[2..]) as usize;
    let l3 = le16(&src[4..]) as usize;
    Jump {
        start: [6, 6 + l1, 6 + l1 + l2, 6 + l1 + l2 + l3],
        len: [l1, l2, l3, src.len().wrapping_sub(l1 + l2 + l3 + 6)],
    }
}

/// Whether libzstd's four-stream fast loop runs on this machine. Its dynamic dispatch
/// (`DYNAMIC_BMI2` in huf_decompress.c) uses the loop only on x86-64 CPUs with BMI2; it is
/// always on elsewhere on 64-bit little-endian targets.
fn native_fast_loop() -> bool {
    #[cfg(target_arch = "x86_64")]
    {
        std::is_x86_feature_detected!("bmi2")
    }
    #[cfg(all(
        not(target_arch = "x86_64"),
        target_pointer_width = "64",
        target_endian = "little"
    ))]
    {
        true
    }
    #[cfg(not(any(
        target_arch = "x86_64",
        all(target_pointer_width = "64", target_endian = "little")
    )))]
    {
        false
    }
}

#[cfg(feature = "test-hooks")]
static FORCED_DISPATCH: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);

/// Forces the Huffman dispatch for the whole process: `Some(true)` the fast loop,
/// `Some(false)` the strict decoder, `None` what the machine does.
#[cfg(feature = "test-hooks")]
pub fn force_huffman_dispatch(mode: Option<bool>) {
    let v = match mode {
        None => 0,
        Some(true) => 1,
        Some(false) => 2,
    };
    FORCED_DISPATCH.store(v, std::sync::atomic::Ordering::SeqCst);
}

#[cfg(test)]
thread_local! {
    static FORCED_HERE: std::cell::Cell<Option<bool>> = const { std::cell::Cell::new(None) };
}

/// Runs `f` with this thread's Huffman dispatch forced.
#[cfg(test)]
pub(super) fn with_dispatch<T>(fast: bool, f: impl FnOnce() -> T) -> T {
    FORCED_HERE.with(|c| c.set(Some(fast)));
    let out = f();
    FORCED_HERE.with(|c| c.set(None));
    out
}

fn fast_loop_enabled() -> bool {
    #[cfg(test)]
    if let Some(forced) = FORCED_HERE.with(std::cell::Cell::get) {
        return forced;
    }
    #[cfg(feature = "test-hooks")]
    match FORCED_DISPATCH.load(std::sync::atomic::Ordering::SeqCst) {
        1 => return true,
        2 => return false,
        _ => {}
    }
    native_fast_loop()
}

/// The literals of a Huffman section, or `Err` where libzstd reports corruption.
fn huf_decode(
    table: &HufTable,
    src: &[u8],
    size: usize,
    four: bool,
    fast: bool,
) -> Result<Vec<u8>, ()> {
    let mut out = vec![0u8; size + HUF_SLACK];
    if !four {
        huf_one_stream(table, src, &mut out, size)?;
    } else if !(fast && huf_four_fast(table, src, size, &mut out)?) {
        huf_four_strict(table, src, size, &mut out)?;
    }
    out.truncate(size);
    Ok(out)
}

// Frame header ------------------------------------------------------------------------------

struct FrameHeader {
    header_size: usize,
    window_size: u64,
    content_size: Option<u64>,
    block_size_max: usize,
    dict_id: u32,
    checksum: bool,
}

enum Header {
    Need,
    Skippable(u32),
    Frame(FrameHeader),
}

/// `ZSTD_getFrameHeader_advanced` for the zstd1 format.
fn frame_header(src: &[u8]) -> ZResult<Header> {
    const MIN_INPUT: usize = 5;
    if src.len() < MIN_INPUT {
        if !src.is_empty() {
            let mut magic = MAGIC.to_le_bytes();
            magic[..src.len().min(4)].copy_from_slice(&src[..src.len().min(4)]);
            if u32::from_le_bytes(magic) != MAGIC {
                let mut skip = SKIPPABLE_START.to_le_bytes();
                skip[..src.len().min(4)].copy_from_slice(&src[..src.len().min(4)]);
                if u32::from_le_bytes(skip) & SKIPPABLE_MASK != SKIPPABLE_START {
                    return Err(PREFIX);
                }
            }
        }
        return Ok(Header::Need);
    }
    if le32(src) != MAGIC {
        if le32(src) & SKIPPABLE_MASK == SKIPPABLE_START {
            if src.len() < 8 {
                return Ok(Header::Need);
            }
            return Ok(Header::Skippable(le32(&src[4..])));
        }
        return Err(PREFIX);
    }
    const DID: [usize; 4] = [0, 1, 2, 4];
    const FCS: [usize; 4] = [0, 2, 4, 8];
    let fhd = src[4];
    let did_code = (fhd & 3) as usize;
    let single = (fhd >> 5) & 1 == 1;
    let fcs_code = (fhd >> 6) as usize;
    let size = MIN_INPUT
        + usize::from(!single)
        + DID[did_code]
        + FCS[fcs_code]
        + usize::from(single && fcs_code == 0);
    if src.len() < size {
        return Ok(Header::Need);
    }
    if fhd & 0x08 != 0 {
        return Err(FRAME_PARAM);
    }
    let mut pos = MIN_INPUT;
    let mut window = 0u64;
    if !single {
        let wl = src[pos];
        pos += 1;
        let log = u32::from(wl >> 3) + 10;
        if log > WINDOWLOG_MAX {
            return Err(WINDOW);
        }
        window = 1u64 << log;
        window += (window >> 3) * u64::from(wl & 7);
    }
    let dict_id = match did_code {
        0 => 0,
        1 => u32::from(src[pos]),
        2 => le16(&src[pos..]),
        _ => le32(&src[pos..]),
    };
    pos += DID[did_code];
    let content = match fcs_code {
        0 if single => Some(u64::from(src[pos])),
        0 => None,
        1 => Some(u64::from(le16(&src[pos..])) + 256),
        2 => Some(u64::from(le32(&src[pos..]))),
        _ => Some(le64(&src[pos..])),
    };
    if single {
        window = content.unwrap_or(0);
    }
    let content = content.filter(|&c| c != u64::MAX);
    Ok(Header::Frame(FrameHeader {
        header_size: size,
        window_size: window,
        content_size: content,
        block_size_max: window.min(BLOCK_SIZE_MAX as u64) as usize,
        dict_id,
        checksum: (fhd >> 2) & 1 == 1,
    }))
}

// Blocks ------------------------------------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Eq)]
enum BlockType {
    Raw,
    Rle,
    Compressed,
    Reserved,
}

struct BlockHeader {
    last: bool,
    kind: BlockType,
    size: usize,
    rle_size: usize,
}

/// `ZSTD_getcBlockSize`, on the three header bytes.
fn block_header(src: &[u8]) -> ZResult<BlockHeader> {
    let h = le24(src);
    let kind = match (h >> 1) & 3 {
        0 => BlockType::Raw,
        1 => BlockType::Rle,
        2 => BlockType::Compressed,
        _ => BlockType::Reserved,
    };
    let cs = (h >> 3) as usize;
    if kind == BlockType::Rle {
        return Ok(BlockHeader {
            last: h & 1 == 1,
            kind,
            size: 1,
            rle_size: cs,
        });
    }
    if kind == BlockType::Reserved {
        return Err(CORRUPT);
    }
    Ok(BlockHeader {
        last: h & 1 == 1,
        kind,
        size: cs,
        rle_size: cs,
    })
}

/// The frame's output so far, as far as matches can reach it.
struct History {
    buf: Vec<u8>,
    total: u64,
    keep: usize,
}

impl History {
    fn append(&mut self, data: &[u8]) {
        self.buf.extend_from_slice(data);
        self.total += data.len() as u64;
        if self.buf.len() > self.keep + (1 << 20) {
            let cut = self.buf.len() - self.keep;
            self.buf.drain(..cut);
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum LitLocation {
    InDst,
    NotInDst,
    Split,
}

struct State {
    lit_entropy: bool,
    fse_entropy: bool,
    rep: [u32; 3],
    huf: Option<HufTable>,
    fast: bool,
    ll: SeqTable,
    of: SeqTable,
    ml: SeqTable,
}

impl State {
    fn new() -> State {
        State {
            lit_entropy: false,
            fse_entropy: false,
            rep: [1, 4, 8],
            huf: None,
            fast: fast_loop_enabled(),
            ll: defaults()[0].clone(),
            of: defaults()[1].clone(),
            ml: defaults()[2].clone(),
        }
    }
}

/// The predefined literal-length, offset and match-length tables.
fn defaults() -> &'static [SeqTable; 3] {
    static TABLES: std::sync::OnceLock<[SeqTable; 3]> = std::sync::OnceLock::new();
    TABLES.get_or_init(|| {
        let build = |norm: &[i16], log, base: &[u32], bits: &[u8]| {
            build_seq_table(norm, norm.len() as u32 - 1, log, base, bits)
        };
        [
            build(&LL_DEFAULT, 6, &LL_BASE, &LL_BITS),
            build(&OF_DEFAULT, 5, &OF_BASE, &OF_BITS),
            build(&ML_DEFAULT, 6, &ML_BASE, &ML_BITS),
        ]
    })
}

struct Literals {
    bytes: Vec<u8>,
    consumed: usize,
    location: LitLocation,
}

fn alloc_location(streaming: bool, dst_cap: usize, bsm: usize, lit_size: usize) -> LitLocation {
    if !streaming && dst_cap > bsm + WILDCOPY + lit_size + WILDCOPY {
        LitLocation::InDst
    } else if lit_size <= LIT_EXTRA {
        LitLocation::NotInDst
    } else {
        LitLocation::Split
    }
}

/// `ZSTD_decodeLiteralsBlock`.
fn decode_literals(
    st: &mut State,
    src: &[u8],
    dst_cap: usize,
    bsm: usize,
    streaming: bool,
) -> ZResult<Literals> {
    if src.len() < 2 {
        return Err(CORRUPT);
    }
    let enc = src[0] & 3;
    let expected_write = bsm.min(dst_cap);
    match enc {
        2 | 3 => {
            if enc == 3 && !st.lit_entropy {
                return Err(DICT_CORRUPT);
            }
            if src.len() < 5 {
                return Err(CORRUPT);
            }
            let code = (src[0] >> 2) & 3;
            let lhc = le32(src);
            let (single, lh, lit_size, lit_csize) = match code {
                0 | 1 => (
                    code == 0,
                    3,
                    ((lhc >> 4) & 0x3FF) as usize,
                    ((lhc >> 14) & 0x3FF) as usize,
                ),
                2 => (
                    false,
                    4,
                    ((lhc >> 4) & 0x3FFF) as usize,
                    (lhc >> 18) as usize,
                ),
                _ => (
                    false,
                    5,
                    ((lhc >> 4) & 0x3FFFF) as usize,
                    (lhc >> 22) as usize + ((src[4] as usize) << 10),
                ),
            };
            if lit_size > bsm {
                return Err(CORRUPT);
            }
            if !single && lit_size < 6 {
                return Err(LITERALS_HEADER);
            }
            if lit_csize + lh > src.len() {
                return Err(CORRUPT);
            }
            if expected_write < lit_size {
                return Err(DST_SIZE);
            }
            let location = alloc_location(streaming, dst_cap, bsm, lit_size);
            let body = &src[lh..lh + lit_csize];
            let decoded = if enc == 3 {
                let table = st.huf.as_ref().ok_or(CORRUPT)?;
                huf_decode(table, body, lit_size, !single, st.fast)
            } else {
                read_huf_table(body, lit_size, lit_csize, single).and_then(|(table, used)| {
                    let r = huf_decode(&table, &body[used..], lit_size, !single, st.fast);
                    st.huf = Some(table);
                    r
                })
            };
            let bytes = decoded.map_err(|()| CORRUPT)?;
            st.lit_entropy = true;
            Ok(Literals {
                bytes,
                consumed: lit_csize + lh,
                location,
            })
        }
        0 => {
            let code = (src[0] >> 2) & 3;
            let (lh, lit_size) = match code {
                0 | 2 => (1, (src[0] >> 3) as usize),
                1 => (2, (le16(src) >> 4) as usize),
                _ => {
                    if src.len() < 3 {
                        return Err(CORRUPT);
                    }
                    (3, (le24(src) >> 4) as usize)
                }
            };
            if lit_size > bsm {
                return Err(CORRUPT);
            }
            if expected_write < lit_size {
                return Err(DST_SIZE);
            }
            let allocated = alloc_location(streaming, dst_cap, bsm, lit_size);
            if lh + lit_size + WILDCOPY > src.len() {
                if lit_size + lh > src.len() {
                    return Err(CORRUPT);
                }
                return Ok(Literals {
                    bytes: src[lh..lh + lit_size].to_vec(),
                    consumed: lh + lit_size,
                    location: allocated,
                });
            }
            Ok(Literals {
                bytes: src[lh..lh + lit_size].to_vec(),
                consumed: lh + lit_size,
                location: LitLocation::NotInDst,
            })
        }
        _ => {
            let code = (src[0] >> 2) & 3;
            let (lh, lit_size) = match code {
                0 | 2 => (1, (src[0] >> 3) as usize),
                1 => {
                    if src.len() < 3 {
                        return Err(CORRUPT);
                    }
                    (2, (le16(src) >> 4) as usize)
                }
                _ => {
                    if src.len() < 4 {
                        return Err(CORRUPT);
                    }
                    (3, (le24(src) >> 4) as usize)
                }
            };
            if lit_size > bsm {
                return Err(CORRUPT);
            }
            if expected_write < lit_size {
                return Err(DST_SIZE);
            }
            Ok(Literals {
                bytes: vec![src[lh]; lit_size],
                consumed: lh + 1,
                location: alloc_location(streaming, dst_cap, bsm, lit_size),
            })
        }
    }
}

enum Kind {
    Basic,
    Rle,
    Repeat,
    Compressed,
}

fn kind_of(v: u8) -> Kind {
    match v & 3 {
        0 => Kind::Basic,
        1 => Kind::Rle,
        2 => Kind::Compressed,
        _ => Kind::Repeat,
    }
}

/// `ZSTD_buildSeqTable`; every failure is "corrupt" to `ZSTD_decodeSeqHeaders`.
#[allow(clippy::too_many_arguments)]
fn build_table(
    slot: &mut SeqTable,
    kind: Kind,
    max: u32,
    max_log: u32,
    src: &[u8],
    base: &[u32],
    bits: &[u8],
    default: &SeqTable,
    repeat_ok: bool,
) -> ZResult<usize> {
    match kind {
        Kind::Rle => {
            let &sym = src.first().ok_or(CORRUPT)?;
            if u32::from(sym) > max {
                return Err(CORRUPT);
            }
            *slot = rle_table(base[sym as usize], bits[sym as usize]);
            Ok(1)
        }
        Kind::Basic => {
            *slot = default.clone();
            Ok(0)
        }
        Kind::Repeat => {
            if repeat_ok {
                Ok(0)
            } else {
                Err(CORRUPT)
            }
        }
        Kind::Compressed => {
            let mut norm = [0i16; MAX_ML + 1];
            let (mut max_sv, mut log) = (max, 0u32);
            let used = read_ncount(&mut norm, &mut max_sv, &mut log, src).map_err(|()| CORRUPT)?;
            if log > max_log {
                return Err(CORRUPT);
            }
            *slot = build_seq_table(&norm, max_sv, log, base, bits);
            Ok(used)
        }
    }
}

/// `ZSTD_decodeSeqHeaders`: the sequence count and the bytes the headers take.
fn decode_seq_headers(st: &mut State, src: &[u8]) -> ZResult<(usize, usize)> {
    if src.is_empty() {
        return Err(SRC_SIZE);
    }
    let mut ip = 0usize;
    let mut n = src[ip] as usize;
    ip += 1;
    if n > 0x7F {
        if n == 0xFF {
            if ip + 2 > src.len() {
                return Err(SRC_SIZE);
            }
            n = le16(&src[ip..]) as usize + 0x7F00;
            ip += 2;
        } else {
            if ip >= src.len() {
                return Err(SRC_SIZE);
            }
            n = ((n - 0x80) << 8) + src[ip] as usize;
            ip += 1;
        }
    }
    if n == 0 {
        return if ip != src.len() {
            Err(CORRUPT)
        } else {
            Ok((0, ip))
        };
    }
    if ip + 1 > src.len() {
        return Err(SRC_SIZE);
    }
    let types = src[ip];
    if types & 3 != 0 {
        return Err(CORRUPT);
    }
    ip += 1;
    let repeat_ok = st.fse_entropy;
    let [default_ll, default_of, default_ml] = defaults();
    ip += build_table(
        &mut st.ll,
        kind_of(types >> 6),
        MAX_LL as u32,
        LL_LOG,
        &src[ip..],
        &LL_BASE,
        &LL_BITS,
        default_ll,
        repeat_ok,
    )?;
    ip += build_table(
        &mut st.of,
        kind_of(types >> 4),
        MAX_OFF as u32,
        OFF_LOG,
        &src[ip..],
        &OF_BASE,
        &OF_BITS,
        default_of,
        repeat_ok,
    )?;
    ip += build_table(
        &mut st.ml,
        kind_of(types >> 2),
        MAX_ML as u32,
        ML_LOG,
        &src[ip..],
        &ML_BASE,
        &ML_BITS,
        default_ml,
        repeat_ok,
    )?;
    Ok((n, ip))
}

/// Where a block's literals sit when libzstd splits them between the end of the output
/// block and its spare buffer: `in_dst` bytes from offset `start`, the rest elsewhere.
#[derive(Clone, Copy)]
struct SplitLiterals {
    start: usize,
    in_dst: usize,
}

struct Seq {
    lit: usize,
    ml: usize,
    offset: usize,
}

/// Sequences, then the literals left over; `cap` is libzstd's `oend`.
#[allow(clippy::too_many_arguments)]
fn run_sequences(
    st: &mut State,
    n_seq: usize,
    stream: &[u8],
    lits: &[u8],
    cap: usize,
    split: Option<SplitLiterals>,
    hist: &History,
    out: &mut Vec<u8>,
) -> ZResult<()> {
    let mut lit_pos = 0usize;
    if n_seq > 0 {
        st.fse_entropy = true;
        let mut prev = [st.rep[0] as usize, st.rep[1] as usize, st.rep[2] as usize];
        let mut bit = BitD::new(stream).map_err(|_| CORRUPT)?;
        let mut s_ll = bit.read(st.ll.log) as usize;
        bit.reload();
        let mut s_of = bit.read(st.of.log) as usize;
        bit.reload();
        let mut s_ml = bit.read(st.ml.log) as usize;
        bit.reload();
        for left in (1..=n_seq).rev() {
            let ll = st.ll.cells[s_ll];
            let ml = st.ml.cells[s_ml];
            let of = st.of.cells[s_of];
            let mut seq = Seq {
                lit: ll.base as usize,
                ml: ml.base as usize,
                offset: 0,
            };
            let total_bits =
                u32::from(ll.add_bits) + u32::from(ml.add_bits) + u32::from(of.add_bits);
            if of.add_bits > 1 {
                let offset = of.base as usize + bit.read_fast(u32::from(of.add_bits)) as usize;
                prev[2] = prev[1];
                prev[1] = prev[0];
                prev[0] = offset;
                seq.offset = offset;
            } else {
                let ll0 = usize::from(ll.base == 0);
                if of.add_bits == 0 {
                    let offset = prev[ll0];
                    prev[1] = prev[usize::from(ll0 == 0)];
                    prev[0] = offset;
                    seq.offset = offset;
                } else {
                    let offset = of.base as usize + ll0 + bit.read_fast(1) as usize;
                    let mut temp = if offset == 3 {
                        prev[0].wrapping_sub(1)
                    } else {
                        prev[offset]
                    };
                    if temp == 0 {
                        temp = temp.wrapping_sub(1);
                    }
                    if offset != 1 {
                        prev[2] = prev[1];
                    }
                    prev[1] = prev[0];
                    prev[0] = temp;
                    seq.offset = temp;
                }
            }
            if ml.add_bits > 0 {
                seq.ml += bit.read_fast(u32::from(ml.add_bits)) as usize;
            }
            if total_bits >= 57 - (LL_LOG + ML_LOG + OFF_LOG) {
                bit.reload();
            }
            if ll.add_bits > 0 {
                seq.lit += bit.read_fast(u32::from(ll.add_bits)) as usize;
            }
            if left > 1 {
                s_ll = ll.next as usize + bit.read(u32::from(ll.nb_bits)) as usize;
                s_ml = ml.next as usize + bit.read(u32::from(ml.nb_bits)) as usize;
                s_of = of.next as usize + bit.read(u32::from(of.nb_bits)) as usize;
                bit.reload();
            }
            if let Some(split) = split
                && lit_pos + seq.lit <= split.in_dst
            {
                // `ZSTD_execSequenceEndSplitLitBuffer`: output must not catch up with the
                // literals still waiting at the end of the destination
                let read = split.start + lit_pos;
                let at = out.len();
                if at > read && at < read + seq.lit {
                    return Err(DST_SIZE);
                }
            }
            exec_sequence(&seq, lits, &mut lit_pos, cap, hist, out)?;
        }
        if !bit.at_end() {
            return Err(CORRUPT);
        }
        st.rep = [prev[0] as u32, prev[1] as u32, prev[2] as u32];
    }
    let rest = lits.len() - lit_pos;
    if rest > cap - out.len() {
        return Err(DST_SIZE);
    }
    out.extend_from_slice(&lits[lit_pos..]);
    Ok(())
}

/// `ZSTD_execSequence`, with its checks in order.
fn exec_sequence(
    seq: &Seq,
    lits: &[u8],
    lit_pos: &mut usize,
    cap: usize,
    hist: &History,
    out: &mut Vec<u8>,
) -> ZResult<()> {
    let length = seq.lit.saturating_add(seq.ml);
    if length > cap - out.len() {
        return Err(DST_SIZE);
    }
    if seq.lit > lits.len() - *lit_pos {
        return Err(CORRUPT);
    }
    out.extend_from_slice(&lits[*lit_pos..*lit_pos + seq.lit]);
    *lit_pos += seq.lit;
    let reach = hist.total + out.len() as u64;
    if seq.offset as u64 > reach {
        return Err(CORRUPT);
    }
    let in_block = out.len();
    if seq.offset <= in_block {
        let from = in_block - seq.offset;
        if seq.offset >= seq.ml {
            out.extend_from_within(from..from + seq.ml);
        } else {
            for i in 0..seq.ml {
                let b = out[from + i];
                out.push(b);
            }
        }
        return Ok(());
    }
    let back = seq.offset - in_block;
    if back > hist.buf.len() {
        return Err(CORRUPT);
    }
    let start = hist.buf.len() - back;
    for i in 0..seq.ml {
        let k = start + i;
        let b = if k < hist.buf.len() {
            hist.buf[k]
        } else {
            out[k - hist.buf.len()]
        };
        out.push(b);
    }
    Ok(())
}

/// `ZSTD_decompressBlock_internal`.
fn decode_compressed(
    st: &mut State,
    src: &[u8],
    dst_cap: usize,
    bsm: usize,
    streaming: bool,
    hist: &History,
) -> ZResult<Vec<u8>> {
    if src.len() > bsm {
        return Err(SRC_SIZE);
    }
    let lits = decode_literals(st, src, dst_cap, bsm, streaming)?;
    let rest = &src[lits.consumed..];
    let (n_seq, used) = decode_seq_headers(st, rest)?;
    if dst_cap == 0 && n_seq > 0 {
        return Err(DST_SIZE);
    }
    let cap = if lits.location == LitLocation::InDst {
        bsm + WILDCOPY
    } else {
        dst_cap
    };
    let split = (lits.location == LitLocation::Split).then(|| {
        let size = lits.bytes.len();
        SplitLiterals {
            start: bsm.min(dst_cap) + LIT_EXTRA - size - WILDCOPY,
            in_dst: size - LIT_EXTRA,
        }
    });
    let mut out = Vec::new();
    run_sequences(
        st,
        n_seq,
        &rest[used..],
        &lits.bytes,
        cap,
        split,
        hist,
        &mut out,
    )?;
    Ok(out)
}

fn decode_block(
    st: &mut State,
    h: &BlockHeader,
    body: &[u8],
    dst_cap: usize,
    bsm: usize,
    streaming: bool,
    hist: &History,
) -> ZResult<Vec<u8>> {
    match h.kind {
        BlockType::Raw => {
            if body.len() > dst_cap {
                Err(DST_SIZE)
            } else {
                Ok(body.to_vec())
            }
        }
        BlockType::Rle => {
            if h.rle_size > dst_cap {
                Err(DST_SIZE)
            } else {
                Ok(vec![body[0]; h.rle_size])
            }
        }
        BlockType::Compressed => decode_compressed(st, body, dst_cap, bsm, streaming, hist),
        BlockType::Reserved => Err(CORRUPT),
    }
}

// Frames ------------------------------------------------------------------------------------

/// `ZSTD_findFrameSizeInfo`: the frame's compressed size, when its blocks can be walked.
fn find_frame_size(src: &[u8], h: &FrameHeader) -> Option<usize> {
    let mut ip = h.header_size;
    loop {
        if src.len() < ip + 3 {
            return None;
        }
        let b = block_header(&src[ip..]).ok()?;
        if 3 + b.size > src.len() - ip {
            return None;
        }
        ip += 3 + b.size;
        if b.last {
            break;
        }
    }
    if h.checksum {
        if src.len() - ip < 4 {
            return None;
        }
        ip += 4;
    }
    Some(ip)
}

fn check_dictionary(h: &FrameHeader) -> ZResult<()> {
    if h.dict_id != 0 {
        return Err(DICT_WRONG);
    }
    Ok(())
}

/// The one-pass path (`ZSTD_decompressFrame`) into a buffer of `FIRST_OUTPUT_BLOCK` bytes.
fn decompress_one_pass(src: &[u8], h: &FrameHeader, push: &mut dyn FnMut(&[u8])) -> ZResult<()> {
    check_dictionary(h)?;
    let mut st = State::new();
    let mut hist = History {
        buf: Vec::new(),
        total: 0,
        keep: h.window_size.max(1024) as usize,
    };
    let mut xx = Xxh64::new();
    let cap_total = FIRST_OUTPUT_BLOCK as usize;
    let mut ip = h.header_size;
    let mut produced = 0usize;
    loop {
        let b = block_header(&src[ip..])?;
        ip += 3;
        let body = &src[ip..ip + b.size];
        let cap = cap_total - produced;
        let block = decode_block(&mut st, &b, body, cap, h.block_size_max, false, &hist)?;
        xx.update(&block);
        push(&block);
        hist.append(&block);
        produced += block.len();
        ip += b.size;
        if b.last {
            break;
        }
    }
    if let Some(want) = h.content_size
        && produced as u64 != want
    {
        return Err(CORRUPT);
    }
    if h.checksum {
        if src.len() - ip < 4 {
            return Err(CHECKSUM);
        }
        if le32(&src[ip..]) != xx.digest() as u32 {
            return Err(CHECKSUM);
        }
    }
    Ok(())
}

/// `compression.zstd.ZstdDecompressor().decompress(input)`: output goes to `push`; the
/// result is whether the first frame ended (`.eof`).
pub fn decompress(input: &[u8], push: &mut dyn FnMut(&[u8])) -> ZResult<bool> {
    let h = match frame_header(input)? {
        Header::Need => return Ok(false),
        Header::Skippable(len) => {
            let have = input.len() - 8;
            return Ok(have as u64 >= u64::from(len));
        }
        Header::Frame(h) => h,
    };
    if let Some(want) = h.content_size
        && want <= FIRST_OUTPUT_BLOCK
        && let Some(size) = find_frame_size(input, &h)
    {
        decompress_one_pass(&input[..size], &h, push)?;
        return Ok(true);
    }
    check_dictionary(&h)?;
    let window = h.window_size.max(1024);
    if window > MAX_WINDOW_SIZE {
        return Err(WINDOW);
    }
    let bs = window
        .min(BLOCK_SIZE_MAX as u64)
        .min(h.block_size_max as u64);
    let needed = window + bs * 2 + (WILDCOPY as u64) * 2;
    let out_buff = h.content_size.map_or(needed, |c| c.min(needed)) as usize;
    let bsm = h.block_size_max;
    let mut st = State::new();
    let mut hist = History {
        buf: Vec::new(),
        total: 0,
        keep: window as usize,
    };
    let mut xx = Xxh64::new();
    let mut produced = 0u64;
    let mut out_start = 0usize;
    let mut ip = h.header_size;
    let ring_restarts = |out_start: &mut usize, wrote: usize| {
        *out_start += wrote;
        if wrote > 0
            && h.content_size.is_none_or(|c| (out_buff as u64) < c)
            && *out_start + bsm > out_buff
        {
            *out_start = 0;
        }
    };
    loop {
        if input.len() - ip < 3 {
            return Ok(false);
        }
        let b = block_header(&input[ip..])?;
        if b.size > bsm {
            return Err(CORRUPT);
        }
        ip += 3;
        let last_block;
        if b.size == 0 {
            last_block = b.last;
            if !b.last {
                continue;
            }
            if !h.checksum {
                return Ok(true);
            }
        } else {
            let avail = input.len() - ip;
            let take = if b.kind == BlockType::Raw {
                if avail == 0 {
                    return Ok(false);
                }
                avail.min(b.size)
            } else {
                if avail < b.size {
                    return Ok(false);
                }
                b.size
            };
            let cap = out_buff - out_start;
            let block = decode_block(&mut st, &b, &input[ip..ip + take], cap, bsm, true, &hist)?;
            if block.len() > bsm {
                return Err(CORRUPT);
            }
            produced += block.len() as u64;
            xx.update(&block);
            push(&block);
            hist.append(&block);
            ring_restarts(&mut out_start, block.len());
            if take < b.size {
                return Ok(false);
            }
            ip += b.size;
            last_block = b.last;
            if last_block {
                if let Some(want) = h.content_size
                    && produced != want
                {
                    return Err(CORRUPT);
                }
                if !h.checksum {
                    return Ok(true);
                }
            }
        }
        if last_block {
            if input.len() - ip < 4 {
                return Ok(false);
            }
            if le32(&input[ip..]) != xx.digest() as u32 {
                return Err(CHECKSUM);
            }
            return Ok(true);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // Probed on CPython 3.14.10 (libzstd 1.5.7): returns (b"hello", eof=True).
    #[test]
    fn all_ones_content_size_is_unknown_sentinel() {
        let frame = [
            0x28, 0xb5, 0x2f, 0xfd, 0xc0, 0x00, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
            0x29, 0x00, 0x00, b'h', b'e', b'l', b'l', b'o',
        ];
        let mut out = Vec::new();
        let eof = decompress(&frame, &mut |chunk| out.extend_from_slice(chunk)).unwrap();
        assert_eq!(out, b"hello");
        assert!(eof);
    }
}
