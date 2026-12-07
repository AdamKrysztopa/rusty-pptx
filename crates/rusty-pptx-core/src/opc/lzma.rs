//! A raw LZMA1 decoder that stops where liblzma's does.
//!
//! `zipfile` decodes a member with `LZMADecompressor(FORMAT_RAW)` and an LZMA1 filter, so
//! the uncompressed size is unknown and the end-of-payload marker ends the stream. liblzma
//! normalizes its range coder lazily, just before the next bit; a stream cut short therefore
//! yields every symbol whose bits were all available, which a decoder that normalizes after
//! each bit (as `lzma-rs` does) misses by up to one symbol.

const TOP: u32 = 1 << 24;
const MOVE_BITS: u32 = 5;
const BIT_MODEL_TOTAL: u32 = 1 << 11;
const PROB_INIT: u16 = (BIT_MODEL_TOTAL / 2) as u16;

const STATES: usize = 12;
const POS_STATES: usize = 16;
const LIT_STATES: usize = 7;
const MATCH_LEN_MIN: u32 = 2;
const DIST_STATES: usize = 4;
const DIST_SLOTS: usize = 64;
const DIST_MODEL_START: u32 = 4;
const DIST_MODEL_END: u32 = 14;
const FULL_DISTANCES: usize = 128;
const ALIGN_BITS: u32 = 4;
const CHUNK: usize = 1 << 16;
/// The most bytes one symbol writes.
const LONGEST: usize = MATCH_LEN_MIN as usize + 16 + 256;

/// Where decoded bytes go, and where the history a match can reach gets its memory.
pub trait Output {
    fn push(&mut self, data: &[u8]);

    /// Make room for `additional` more bytes in `history`; `false` when the memory is not there
    /// (or not allowed), and the decode stops.
    fn grow(&mut self, history: &mut Vec<u8>, additional: usize) -> bool;
}

/// Why decoding failed.
#[derive(Debug, PartialEq, Eq)]
pub enum Failure {
    /// liblzma's `LZMA_DATA_ERROR`.
    Corrupt,
    /// The history could not grow.
    Memory,
}

/// Why decoding stopped early.
enum Stop {
    /// The input ended inside a symbol, which is dropped.
    NeedInput,
    /// liblzma's `LZMA_DATA_ERROR`.
    Corrupt,
}

struct Range<'a> {
    data: &'a [u8],
    pos: usize,
    range: u32,
    code: u32,
}

impl Range<'_> {
    fn normalize(&mut self) -> Result<(), Stop> {
        if self.range < TOP {
            let &b = self.data.get(self.pos).ok_or(Stop::NeedInput)?;
            self.pos += 1;
            self.range <<= 8;
            self.code = (self.code << 8) | u32::from(b);
        }
        Ok(())
    }

    fn bit(&mut self, prob: &mut u16) -> Result<u32, Stop> {
        self.normalize()?;
        let bound = (self.range >> 11) * u32::from(*prob);
        if self.code < bound {
            self.range = bound;
            *prob += ((BIT_MODEL_TOTAL - u32::from(*prob)) >> MOVE_BITS) as u16;
            Ok(0)
        } else {
            self.range -= bound;
            self.code -= bound;
            *prob -= *prob >> MOVE_BITS;
            Ok(1)
        }
    }

    fn direct(&mut self) -> Result<u32, Stop> {
        self.normalize()?;
        self.range >>= 1;
        self.code = self.code.wrapping_sub(self.range);
        let mask = 0u32.wrapping_sub(self.code >> 31);
        self.code = self.code.wrapping_add(self.range & mask);
        Ok(mask.wrapping_add(1))
    }

    fn tree(&mut self, probs: &mut [u16], bits: u32) -> Result<u32, Stop> {
        let mut symbol = 1usize;
        for _ in 0..bits {
            symbol = (symbol << 1) + self.bit(&mut probs[symbol])? as usize;
        }
        Ok(symbol as u32 - (1 << bits))
    }
}

struct LenDecoder {
    choice: u16,
    choice2: u16,
    low: [[u16; 8]; POS_STATES],
    mid: [[u16; 8]; POS_STATES],
    high: [u16; 256],
}

impl LenDecoder {
    fn new() -> LenDecoder {
        LenDecoder {
            choice: PROB_INIT,
            choice2: PROB_INIT,
            low: [[PROB_INIT; 8]; POS_STATES],
            mid: [[PROB_INIT; 8]; POS_STATES],
            high: [PROB_INIT; 256],
        }
    }

    fn decode(&mut self, rc: &mut Range, pos_state: usize) -> Result<u32, Stop> {
        if rc.bit(&mut self.choice)? == 0 {
            return Ok(rc.tree(&mut self.low[pos_state], 3)? + MATCH_LEN_MIN);
        }
        if rc.bit(&mut self.choice2)? == 0 {
            return Ok(rc.tree(&mut self.mid[pos_state], 3)? + MATCH_LEN_MIN + 8);
        }
        Ok(rc.tree(&mut self.high, 8)? + MATCH_LEN_MIN + 16)
    }
}

struct Decoder {
    lc: u32,
    pos_mask: usize,
    lit_mask: usize,
    literal: Vec<u16>,
    is_match: [[u16; POS_STATES]; STATES],
    is_rep: [u16; STATES],
    is_rep0: [u16; STATES],
    is_rep1: [u16; STATES],
    is_rep2: [u16; STATES],
    is_rep0_long: [[u16; POS_STATES]; STATES],
    dist_slot: [[u16; DIST_SLOTS]; DIST_STATES],
    pos_special: [u16; FULL_DISTANCES - DIST_MODEL_END as usize],
    align: [u16; 1 << ALIGN_BITS],
    match_len: LenDecoder,
    rep_len: LenDecoder,
    state: usize,
    reps: [u32; 4],
    /// The last `size` bytes a match can reach: a ring that grows as output comes, so a
    /// stream declaring a huge dictionary holds no more than it has produced.
    hist: Vec<u8>,
    /// Where the next byte goes: the end of `hist` while it grows, then the oldest byte of the
    /// full ring.
    head: usize,
    /// Bytes written since the last flush, always among the last `hist.len()`.
    pending: usize,
    /// Bytes at which the output is handed on.
    flush_at: usize,
    total: u64,
    size: u64,
    /// `size` as a length of `hist`.
    ring: usize,
}

impl Decoder {
    fn new(lc: u32, lp: u32, pb: u32, size: u64) -> Decoder {
        let size_bytes = usize::try_from(size).unwrap_or(usize::MAX);
        Decoder {
            lc,
            pos_mask: (1 << pb) - 1,
            lit_mask: (1 << lp) - 1,
            literal: vec![PROB_INIT; 0x300 << (lc + lp)],
            is_match: [[PROB_INIT; POS_STATES]; STATES],
            is_rep: [PROB_INIT; STATES],
            is_rep0: [PROB_INIT; STATES],
            is_rep1: [PROB_INIT; STATES],
            is_rep2: [PROB_INIT; STATES],
            is_rep0_long: [[PROB_INIT; POS_STATES]; STATES],
            dist_slot: [[PROB_INIT; DIST_SLOTS]; DIST_STATES],
            pos_special: [PROB_INIT; FULL_DISTANCES - DIST_MODEL_END as usize],
            align: [PROB_INIT; 1 << ALIGN_BITS],
            match_len: LenDecoder::new(),
            rep_len: LenDecoder::new(),
            state: 0,
            reps: [0; 4],
            hist: Vec::new(),
            head: 0,
            pending: 0,
            flush_at: CHUNK.min(size_bytes.saturating_sub(LONGEST)),
            total: 0,
            size,
            ring: size_bytes,
        }
    }

    fn full(&self) -> u64 {
        self.total.min(self.size)
    }

    #[inline(always)]
    fn back(&self, distance: u32) -> u8 {
        let d = distance as usize + 1;
        let n = self.hist.len();
        if d > n {
            return 0;
        }
        let at = if self.head >= d {
            self.head - d
        } else {
            self.head + n - d
        };
        self.hist[at]
    }

    #[inline(always)]
    fn put(&mut self, b: u8) {
        if self.hist.len() < self.ring {
            self.hist.push(b);
            self.head = if self.hist.len() == self.ring {
                0
            } else {
                self.hist.len()
            };
        } else {
            self.hist[self.head] = b;
            self.head += 1;
            if self.head == self.hist.len() {
                self.head = 0;
            }
        }
        self.pending += 1;
        self.total += 1;
    }

    /// `len` bytes from `rep0 + 1` back, as `len` single-byte copies would give them: in one
    /// piece when the source lies wholly behind the bytes it feeds.
    fn copy_match(&mut self, rep0: u32, len: u32) {
        let (len, d, n) = (len as usize, rep0 as usize + 1, self.hist.len());
        if d <= n && d >= len {
            if n < self.ring && n + len <= self.ring {
                self.hist.extend_from_within(n - d..n - d + len);
                self.head = if self.hist.len() == self.ring {
                    0
                } else {
                    self.hist.len()
                };
                self.pending += len;
                self.total += len as u64;
                return;
            }
            if n == self.ring {
                let head = self.head;
                let src = if head >= d { head - d } else { head + n - d };
                if src + len <= n && head + len <= n && (src + len <= head || head + len <= src) {
                    self.hist.copy_within(src..src + len, head);
                    self.head = if head + len == n { 0 } else { head + len };
                    self.pending += len;
                    self.total += len as u64;
                    return;
                }
            }
        }
        for _ in 0..len {
            let b = self.back(rep0);
            self.put(b);
        }
    }

    /// Room for the longest symbol, asked for before it is decoded so that `put` never grows
    /// the history by itself. Capacity doubles, as a `Vec` would, up to the dictionary size.
    fn room(&mut self, out: &mut dyn Output) -> bool {
        let size = self.ring;
        let (len, cap) = (self.hist.len(), self.hist.capacity());
        if len >= size || cap >= size || cap - len >= LONGEST {
            return true;
        }
        let target = cap.saturating_mul(2).max(1 << 16).min(size);
        out.grow(&mut self.hist, target - len)
    }

    /// Hand the finished bytes on: the last `pending` bytes of the ring, in at most two pieces.
    fn flush(&mut self, out: &mut dyn Output) {
        let n = self.hist.len();
        let k = self.pending;
        if self.head >= k {
            out.push(&self.hist[self.head - k..self.head]);
        } else {
            out.push(&self.hist[n - (k - self.head)..]);
            out.push(&self.hist[..self.head]);
        }
        self.pending = 0;
    }

    /// One symbol; `true` once the end-of-payload marker was read.
    fn symbol(&mut self, rc: &mut Range) -> Result<bool, Stop> {
        let pos_state = self.total as usize & self.pos_mask;
        let state = self.state;
        if rc.bit(&mut self.is_match[state][pos_state])? == 0 {
            let prev = usize::from(self.back(0));
            let base = 0x300
                * (((self.total as usize & self.lit_mask) << self.lc) + (prev >> (8 - self.lc)));
            let mut sym = 1usize;
            if state < LIT_STATES {
                for _ in 0..8 {
                    sym = (sym << 1) + rc.bit(&mut self.literal[base + sym])? as usize;
                }
            } else {
                let mut matched = u32::from(self.back(self.reps[0])) << 1;
                let mut offset = 0x100u32;
                for _ in 0..8 {
                    let match_bit = matched & offset;
                    let index = base + (offset + match_bit) as usize + sym;
                    let bit = rc.bit(&mut self.literal[index])?;
                    sym = (sym << 1) + bit as usize;
                    offset &= if bit == 0 { !match_bit } else { match_bit };
                    matched <<= 1;
                }
            }
            self.state = [0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 4, 5][state];
            self.put(sym as u8);
            return Ok(false);
        }
        let len;
        if rc.bit(&mut self.is_rep[state])? == 0 {
            self.state = if state < LIT_STATES { 7 } else { 10 };
            self.reps[3] = self.reps[2];
            self.reps[2] = self.reps[1];
            self.reps[1] = self.reps[0];
            len = self.match_len.decode(rc, pos_state)?;
            let dist_state = if len < DIST_STATES as u32 + MATCH_LEN_MIN {
                (len - MATCH_LEN_MIN) as usize
            } else {
                DIST_STATES - 1
            };
            let slot = rc.tree(&mut self.dist_slot[dist_state], 6)?;
            if slot < DIST_MODEL_START {
                self.reps[0] = slot;
            } else {
                let mut limit = (slot >> 1) - 1;
                let mut rep0 = 2 + (slot & 1);
                if slot < DIST_MODEL_END {
                    rep0 <<= limit;
                    let base = rep0 as isize - slot as isize - 1;
                    let mut sym = 1usize;
                    for offset in 0..limit {
                        let bit = rc.bit(&mut self.pos_special[(base + sym as isize) as usize])?;
                        sym = (sym << 1) + bit as usize;
                        rep0 += bit << offset;
                    }
                } else {
                    limit -= ALIGN_BITS;
                    for _ in 0..limit {
                        rep0 = (rep0 << 1).wrapping_add(rc.direct()?);
                    }
                    rep0 <<= ALIGN_BITS;
                    let mut sym = 1usize;
                    for offset in 0..ALIGN_BITS {
                        let bit = rc.bit(&mut self.align[sym])?;
                        sym = (sym << 1) + bit as usize;
                        rep0 = rep0.wrapping_add(bit << offset);
                    }
                    if rep0 == u32::MAX {
                        rc.normalize()?;
                        return if rc.code == 0 {
                            Ok(true)
                        } else {
                            Err(Stop::Corrupt)
                        };
                    }
                }
                self.reps[0] = rep0;
            }
            if self.full() <= u64::from(self.reps[0]) {
                return Err(Stop::Corrupt);
            }
        } else {
            if self.full() == 0 {
                return Err(Stop::Corrupt);
            }
            if rc.bit(&mut self.is_rep0[state])? == 0 {
                if rc.bit(&mut self.is_rep0_long[state][pos_state])? == 0 {
                    self.state = if state < LIT_STATES { 9 } else { 11 };
                    let b = self.back(self.reps[0]);
                    self.put(b);
                    return Ok(false);
                }
            } else if rc.bit(&mut self.is_rep1[state])? == 0 {
                self.reps.swap(0, 1);
            } else if rc.bit(&mut self.is_rep2[state])? == 0 {
                let d = self.reps[2];
                self.reps[2] = self.reps[1];
                self.reps[1] = self.reps[0];
                self.reps[0] = d;
            } else {
                let d = self.reps[3];
                self.reps[3] = self.reps[2];
                self.reps[2] = self.reps[1];
                self.reps[1] = self.reps[0];
                self.reps[0] = d;
            }
            self.state = if state < LIT_STATES { 8 } else { 11 };
            len = self.rep_len.decode(rc, pos_state)?;
        }
        self.copy_match(self.reps[0], len);
        Ok(false)
    }
}

/// Decode `stream` (the range coder's bytes) with the 5-byte filter properties `props`,
/// already checked as `lzma._decode_filter_properties` does. `Err(Failure::Corrupt)` is
/// liblzma's `LZMA_DATA_ERROR`; `Ok(true)` means the end marker was reached.
pub fn decompress(props: &[u8], stream: &[u8], out: &mut dyn Output) -> Result<bool, Failure> {
    let byte = u32::from(props[0]);
    let (lc, lp, pb) = (byte % 9, (byte / 9) % 5, byte / 45);
    let dict = u32::from_le_bytes([props[1], props[2], props[3], props[4]]);
    let size = (u64::from(dict.max(4096)) + 15) & !15;
    if stream.first().is_some_and(|&b| b != 0) {
        return Err(Failure::Corrupt);
    }
    if stream.len() < 5 {
        return Ok(false);
    }
    let mut rc = Range {
        data: stream,
        pos: 5,
        range: u32::MAX,
        code: u32::from_be_bytes([stream[1], stream[2], stream[3], stream[4]]),
    };
    let mut d = Decoder::new(lc, lp, pb, size);
    loop {
        if d.pending >= d.flush_at {
            d.flush(out);
        }
        if !d.room(out) {
            return Err(Failure::Memory);
        }
        match d.symbol(&mut rc) {
            Ok(false) => {}
            Ok(true) => {
                d.flush(out);
                return Ok(true);
            }
            Err(Stop::NeedInput) => {
                d.flush(out);
                return Ok(false);
            }
            Err(Stop::Corrupt) => return Err(Failure::Corrupt),
        }
    }
}
