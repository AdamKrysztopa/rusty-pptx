//! The Type 2 charstring interpreter of FreeType 2.14.3's Adobe engine
//! (`cf2_interpT2CharString`, `cf2_stack_*`, `cf2_doStems`, `cf2_doFlex`), for a CFF 1
//! table: what it accepts, what it ignores and what it refuses, with its error. The
//! path and hint events it produces go to the hinter of the vendored skrifa.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use skrifa::outline::CffSource;
use skrifa::raw::ps::charstring::CommandSink;
use skrifa::raw::types::Fixed;

use super::bytes::Bytes;
use super::cff::{FdCache, GlyphFrame, Glyphs, SubFont, Subrs};
use super::sfnt::error;

const OPERAND_STACK_SIZE: usize = 48;
const CFF2_STACK_SIZE: usize = 513;
const MAX_SUBR: usize = 16;
const STORAGE_SIZE: usize = 32;
const MAX_HINTS: usize = 96;
const INSTRUCTION_LIMIT: u32 = 20_000_000;

type Fail = ();

#[derive(Clone, Copy)]
enum Num {
    Int(i32),
    Fixed(i32),
}

impl Num {
    fn real(self) -> i32 {
        match self {
            Num::Int(i) => int_to_fixed(i),
            Num::Fixed(f) => f,
        }
    }
}

fn int_to_fixed(i: i32) -> i32 {
    ((i as u32) << 16) as i32
}

fn mul_fix(a: i32, b: i32) -> i32 {
    let ab = i64::from(a) * i64::from(b);
    ((ab + 0x8000 + (ab >> 63)) >> 16) as i32
}

fn div_fix(a: i32, b: i32) -> i32 {
    let negative = (a < 0) != (b < 0);
    let (a, b) = (u64::from(a.unsigned_abs()), u64::from(b.unsigned_abs()));
    let q = ((a << 16) + (b >> 1)).checked_div(b).unwrap_or(0x7FFF_FFFF) as i64;
    (if negative { -q } else { q }) as i32
}

fn sqrt_fixed(v: u32) -> u32 {
    if v == 0 {
        return 0;
    }
    let r = (u64::from(v) << 16) - 1;
    let msb = 31 - v.leading_zeros();
    let mut q = 1u32 << ((17 + msb) >> 1);
    loop {
        let t = q;
        q = (t + (r / u64::from(t)) as u32 + 1) >> 1;
        if q == t {
            return q;
        }
    }
}

#[derive(Clone, Copy)]
struct Buf {
    ptr: usize,
    end: usize,
}

impl Buf {
    fn is_end(&self) -> bool {
        self.ptr >= self.end
    }
}

/// A glyph of a CFF face run as FreeType's `cff` driver runs it.
pub struct Runner {
    data: Bytes,
    glyphs: Arc<Glyphs>,
    /// FreeType keeps the range cache of FDSelect with the face.
    fd_cache: Mutex<FdCache>,
    /// `FdSelect::is_stateless` of this face.
    fd_stateless: bool,
    /// `face->units_per_EM`, which `cf2_checkTransform` measures the scale against.
    face_upem: u16,
    /// The advance of the glyph last run, in font units after the font matrix: FreeType
    /// holds it in a 64-bit `FT_Pos`, wider than the 16.16 number `run` returns.
    advance: Mutex<i64>,
    /// Per-subfont `subfont->random` PRNG state, seeded from `initialRandomSeed` (default 987654321).
    random_seeds: Mutex<Vec<u32>>,
    /// Whether the most recent `run` executed the CFF `random` operator.
    used_random: AtomicBool,
}

fn initial_seeds(glyphs: &Glyphs) -> Vec<u32> {
    if glyphs.subfonts.is_empty() {
        vec![glyphs.top.initial_random_seed()]
    } else {
        glyphs
            .subfonts
            .iter()
            .map(SubFont::initial_random_seed)
            .collect()
    }
}

/// FreeType's `cff_random` (32-bit xorshift).
fn cff_random(mut r: u32) -> u32 {
    r ^= r << 13;
    r ^= r >> 17;
    r ^= r << 5;
    r
}

impl Runner {
    pub fn new(data: Bytes, glyphs: Arc<Glyphs>, face_upem: u16) -> Runner {
        let fd_stateless = glyphs.subfonts.is_empty()
            || glyphs
                .fd_select
                .as_ref()
                .is_none_or(|select| select.is_stateless(&data));
        let random_seeds = Mutex::new(initial_seeds(&glyphs));
        Runner {
            data,
            glyphs,
            fd_cache: Mutex::default(),
            fd_stateless,
            face_upem,
            advance: Mutex::default(),
            random_seeds,
            used_random: AtomicBool::new(false),
        }
    }

    /// The same face with the range cache of FDSelect as a new `FT_Face` has it.
    pub fn with_fresh_cache(&self) -> Runner {
        Runner {
            data: self.data.clone(),
            glyphs: self.glyphs.clone(),
            fd_cache: Mutex::default(),
            fd_stateless: self.fd_stateless,
            face_upem: self.face_upem,
            advance: Mutex::default(),
            random_seeds: Mutex::new(initial_seeds(&self.glyphs)),
            used_random: AtomicBool::new(false),
        }
    }

    pub fn used_random(&self) -> bool {
        self.used_random.load(Ordering::Relaxed)
    }

    pub fn glyphs(&self) -> &Glyphs {
        &self.glyphs
    }

    /// The advance of the glyph last run.
    pub fn advance(&self) -> i64 {
        *self.advance.lock().unwrap_or_else(|p| p.into_inner())
    }

    /// `cff_fd_select_get`, for a face with subfonts.
    fn fd(&self, glyph: u32) -> u8 {
        let mut cache = self
            .fd_cache
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        self.glyphs
            .fd_select
            .as_ref()
            .map_or(0, |select| select.get(&self.data, glyph, &mut cache))
    }

    /// Whether a glyph load changes what a later load computes: `cff_fd_select_get` keeps
    /// the last range it found, and a face whose ranges overlap answers from it.
    pub fn has_fd_cache(&self) -> bool {
        !self.fd_stateless
    }

    /// The subfont a glyph is drawn with.
    pub fn fd_index(&self, glyph: u32) -> u8 {
        if self.glyphs.subfonts.is_empty() {
            0
        } else {
            self.fd(glyph)
        }
    }

    /// `cf2_checkTransform`: a scale of zero or less is refused, one past the largest the
    /// engine's 16.16 numbers hold makes `cff_slot_load` draw the glyph again unhinted.
    fn check_transform(&self, scale: i32) -> Result<(), &'static str> {
        if scale <= 0 {
            return Err(error::INVALID_SIZE_HANDLE);
        }
        let upem = i64::from(self.face_upem);
        if upem > 0x7FFF {
            return Err(error::GLYPH_TOO_BIG);
        }
        let max_scale = if upem == 0 {
            0x7FFF_FFFF
        } else {
            ((2000_i64 << 32) + (upem << 15)) / (upem << 16)
        };
        if i64::from(scale) > max_scale {
            return Err(error::GLYPH_TOO_BIG);
        }
        Ok(())
    }

    /// The matrix, offset and units per em `cff_slot_load` uses for `glyph`.
    pub fn frame(&self, glyph: u32) -> GlyphFrame {
        self.glyphs.frame(if self.glyphs.subfonts.is_empty() {
            0
        } else {
            self.fd(glyph)
        })
    }
}

fn mul_fix_long(a: i64, b: i64) -> i64 {
    let ab = a.wrapping_mul(b);
    ab.wrapping_add(0x8000).wrapping_add(ab >> 63) >> 16
}

impl CffSource for Runner {
    fn subfont_index(&self, glyph: u32) -> u32 {
        match self.glyphs.subfonts.len() {
            0 => 0,
            n => u32::from(self.fd(glyph)).min(n as u32 - 1),
        }
    }

    fn scale_adjust(&self, subfont: u32) -> Option<(i64, i64)> {
        if subfont as usize >= self.glyphs.subfonts.len() {
            return None;
        }
        let frame = self.glyphs.frame(subfont as u8);
        Some((frame.top_upm, frame.sub_upm))
    }

    fn run(
        &self,
        glyph: u32,
        hinted_scale: Option<i32>,
        sink: &mut dyn CommandSink,
    ) -> Result<Option<Fixed>, &'static str> {
        let glyphs = &*self.glyphs;
        if glyph >= glyphs.num_glyphs {
            return Err(error::INVALID_ARGUMENT);
        }
        let (sub_idx, sub) = if glyphs.subfonts.is_empty() {
            (0usize, &glyphs.top)
        } else {
            let idx = usize::from(self.fd(glyph));
            (idx, glyphs.subfonts.get(idx).ok_or(error::BROKEN_FILE)?)
        };
        let (start, len) = glyphs.charstring(&self.data, glyph)?;
        if let Some(scale) = hinted_scale {
            self.check_transform(scale)?;
        }
        let seed = {
            let seeds = self.random_seeds.lock().unwrap_or_else(|p| p.into_inner());
            seeds.get(sub_idx).copied().unwrap_or(987_654_321)
        };
        let mut interp = Interp {
            data: &self.data,
            glyphs,
            sub,
            sink,
            stack: Vec::with_capacity(OPERAND_STACK_SIZE),
            stack_size: if glyphs.cff2 {
                CFF2_STACK_SIZE
            } else {
                OPERAND_STACK_SIZE
            },
            vsindex: sub.vsindex(),
            used_blend: false,
            storage: [0; STORAGE_SIZE],
            instructions: INSTRUCTION_LIMIT,
            h_stems: 0,
            v_stems: 0,
            mask_valid: false,
            open: false,
            started: false,
            cs: (0, 0),
            start_cs: (0, 0),
            new_mask: false,
            hint_origin: 0,
            random: seed,
            used_random: false,
        };
        let mut width = int_to_fixed(sub.default_width as i32);
        let run_result = interp.interp(
            Buf {
                ptr: start,
                end: start + len,
            },
            false,
            0,
            0,
            &mut width,
        );
        let used_random = interp.used_random;
        let next_seed = interp.random;
        if used_random {
            let mut seeds = self.random_seeds.lock().unwrap_or_else(|p| p.into_inner());
            if let Some(slot) = seeds.get_mut(sub_idx) {
                *slot = next_seed;
            }
        }
        self.used_random.store(used_random, Ordering::Relaxed);
        run_result.map_err(|()| error::BROKEN_FILE)?;
        interp.finish();
        let advance = i64::from(((width as u32).wrapping_add(0x8000) >> 16) as i16);
        let frame = self.frame(glyph);
        let advance = mul_fix_long(advance, frame.matrix[0]).wrapping_add(frame.offset[0]);
        *self.advance.lock().unwrap_or_else(|p| p.into_inner()) = advance;
        Ok(Some(Fixed::from_i32(advance as i32)))
    }
}

struct Interp<'a> {
    data: &'a [u8],
    glyphs: &'a Glyphs,
    sub: &'a SubFont,
    sink: &'a mut dyn CommandSink,
    stack: Vec<Num>,
    stack_size: usize,
    vsindex: u32,
    used_blend: bool,
    storage: [i32; STORAGE_SIZE],
    instructions: u32,
    h_stems: usize,
    v_stems: usize,
    mask_valid: bool,
    open: bool,
    started: bool,
    /// `currentCS` and the start of the open subpath, as `cf2_glyphpath` keeps them.
    cs: (i32, i32),
    start_cs: (i32, i32),
    /// `cf2_hintmask_isNew`: a hint mask was read and no hint map has been built since.
    new_mask: bool,
    hint_origin: i32,
    random: u32,
    used_random: bool,
}

fn fixed(bits: i32) -> Fixed {
    Fixed::from_bits(bits)
}

impl Interp<'_> {
    fn push_int(&mut self, v: i32) -> Result<(), Fail> {
        if self.stack.len() == self.stack_size {
            return Err(());
        }
        self.stack.push(Num::Int(v));
        Ok(())
    }

    fn push_fixed(&mut self, v: i32) -> Result<(), Fail> {
        if self.stack.len() == self.stack_size {
            return Err(());
        }
        self.stack.push(Num::Fixed(v));
        Ok(())
    }

    fn pop_int(&mut self) -> Result<i32, Fail> {
        match self.stack.last() {
            None => Err(()),
            Some(Num::Int(i)) => {
                let i = *i;
                self.stack.pop();
                Ok(i)
            }
            Some(_) => Err(()),
        }
    }

    fn pop_fixed(&mut self) -> Result<i32, Fail> {
        self.stack.pop().map(Num::real).ok_or(())
    }

    fn real(&self, idx: usize) -> Result<i32, Fail> {
        self.stack.get(idx).map(|n| n.real()).ok_or(())
    }

    fn roll(&mut self, count: i32, shift: i32) -> Result<(), Fail> {
        if count < 2 {
            return Ok(());
        }
        if count as usize > self.stack.len() {
            return Err(());
        }
        let shift = if shift < 0 {
            -((-i64::from(shift)) % i64::from(count)) as i32
        } else {
            shift % count
        };
        if shift == 0 {
            return Ok(());
        }
        let count = count as usize;
        let (mut start_idx, mut idx) = (-1i32, -1i32);
        let mut last = Num::Int(0);
        for _ in 0..count {
            if start_idx == idx {
                start_idx += 1;
                idx = start_idx;
                last = self.stack[idx as usize];
            }
            idx += shift;
            if idx >= count as i32 {
                idx -= count as i32;
            } else if idx < 0 {
                idx += count as i32;
            }
            std::mem::swap(&mut self.stack[idx as usize], &mut last);
        }
        Ok(())
    }

    /// `cf2_cmdBLEND` for the default instance, whose blend vector is (1, 0, ...).
    fn blend(&mut self) -> Result<(), Fail> {
        if !self.glyphs.vstore.has_data() {
            return Err(());
        }
        let masters = self.glyphs.vstore.masters(self.vsindex).map_err(|_| ())?;
        let blends = self.pop_int()? as u32 as usize;
        if blends > self.stack_size {
            return Err(());
        }
        let operands = blends * masters;
        let count = self.stack.len();
        if operands > count {
            return Err(());
        }
        let base = count - operands;
        for i in 0..blends {
            let sum = self.real(base + i)?;
            self.stack[base + i] = Num::Fixed(sum);
        }
        self.stack.truncate(base + blends);
        self.used_blend = true;
        Ok(())
    }

    fn read_byte(&self, buf: &mut Buf) -> i32 {
        if buf.ptr < buf.end {
            let v = self.data.get(buf.ptr).copied().unwrap_or(0);
            buf.ptr += 1;
            i32::from(v)
        } else {
            0
        }
    }

    // The path layer: `cf2_glyphpath_*` as the events the hinter takes. A drawing
    // without a move before it starts at the origin.

    /// The first move builds FreeType's hint map, which makes the hint mask valid for
    /// every stem so far: from then on hint operators that carry stems are skipped.
    fn validate_mask(&mut self) -> Result<(), Fail> {
        if !self.mask_valid {
            if self.h_stems + self.v_stems > MAX_HINTS {
                return Err(());
            }
            self.mask_valid = true;
        }
        Ok(())
    }

    fn start(&mut self) -> Result<(), Fail> {
        if !self.started {
            self.validate_mask()?;
            self.sink.move_to(fixed(0), fixed(0));
            self.open = true;
            self.started = true;
        }
        Ok(())
    }

    fn move_to(&mut self, x: i32, y: i32) -> Result<(), Fail> {
        self.validate_mask()?;
        if self.open {
            self.sink.close();
        }
        self.sink.move_to(fixed(x), fixed(y));
        self.open = true;
        self.started = true;
        self.cs = (x, y);
        self.start_cs = (x, y);
        self.new_mask = false;
        Ok(())
    }

    fn line_to(&mut self, x: i32, y: i32) -> Result<(), Fail> {
        // A zero-length line returns before FreeType starts the path or builds a hint map.
        if self.cs == (x, y) && !self.new_mask {
            return Ok(());
        }
        self.start()?;
        self.sink.line_to(fixed(x), fixed(y));
        self.cs = (x, y);
        self.new_mask = false;
        Ok(())
    }

    fn curve_to(
        &mut self,
        x1: i32,
        y1: i32,
        x2: i32,
        y2: i32,
        x3: i32,
        y3: i32,
    ) -> Result<(), Fail> {
        self.start()?;
        self.sink.curve_to(
            fixed(x1),
            fixed(y1),
            fixed(x2),
            fixed(y2),
            fixed(x3),
            fixed(y3),
        );
        self.cs = (x3, y3);
        self.new_mask = false;
        Ok(())
    }

    fn finish(&mut self) {
        if self.open {
            self.sink.close();
        }
        self.sink.finish();
    }

    fn do_stems(
        &mut self,
        horizontal: bool,
        width: &mut i32,
        have_width: &mut bool,
    ) -> Result<(), Fail> {
        let count = self.stack.len();
        let has_width_arg = count & 1 == 1;
        if has_width_arg && !*have_width {
            *width = self
                .real(0)?
                .wrapping_add(int_to_fixed(self.sub.nominal_width as i32));
        }
        let mut position = 0i32;
        let mut i = usize::from(has_width_arg);
        while i < count {
            let min = position.wrapping_add(self.real(i)?);
            position = min.wrapping_add(self.real(i + 1)?);
            if horizontal {
                // The stems stand relative to the origin of the glyph being run, as the
                // path does: a seac accent starts at its offset.
                self.sink.hstem(
                    fixed(min.wrapping_add(self.hint_origin)),
                    fixed(position.wrapping_add(self.hint_origin)),
                );
                self.h_stems += 1;
            } else {
                self.sink.vstem(fixed(min), fixed(position));
                self.v_stems += 1;
            }
            i += 2;
        }
        self.stack.clear();
        *have_width = true;
        Ok(())
    }

    fn do_flex(
        &mut self,
        cur: &mut (i32, i32),
        read_from_stack: &[bool; 12],
        conditional_last_read: bool,
    ) -> Result<(), Fail> {
        let mut vals = [0i32; 14];
        vals[0] = cur.0;
        vals[1] = cur.1;
        let mut idx = 0usize;
        let is_hflex = !read_from_stack[9];
        let top = if is_hflex { 9 } else { 10 };
        for i in 0..top {
            vals[i + 2] = vals[i];
            if read_from_stack[i] {
                vals[i + 2] = vals[i + 2].wrapping_add(self.real(idx)?);
                idx += 1;
            }
        }
        if is_hflex {
            vals[9 + 2] = cur.1;
        }
        if conditional_last_read {
            let abs = |v: i32| if v < 0 { v.wrapping_neg() } else { v };
            let last_is_x = abs(vals[10].wrapping_sub(cur.0)) > abs(vals[11].wrapping_sub(cur.1));
            let last = self.real(idx)?;
            if last_is_x {
                vals[12] = vals[10].wrapping_add(last);
                vals[13] = cur.1;
            } else {
                vals[12] = cur.0;
                vals[13] = vals[11].wrapping_add(last);
            }
        } else {
            if read_from_stack[10] {
                vals[12] = vals[10].wrapping_add(self.real(idx)?);
                idx += 1;
            } else {
                vals[12] = cur.0;
            }
            if read_from_stack[11] {
                vals[13] = vals[11].wrapping_add(self.real(idx)?);
            } else {
                vals[13] = cur.1;
            }
        }
        for j in 0..2 {
            self.curve_to(
                vals[j * 6 + 2],
                vals[j * 6 + 3],
                vals[j * 6 + 4],
                vals[j * 6 + 5],
                vals[j * 6 + 6],
                vals[j * 6 + 7],
            )?;
        }
        self.stack.clear();
        *cur = (vals[12], vals[13]);
        Ok(())
    }

    fn region(&self, subrs: &Subrs, num: i32, bias: i32) -> Result<Buf, Fail> {
        let idx = (num.wrapping_add(bias)) as u32 as usize;
        if idx >= subrs.count() {
            return Err(());
        }
        let (a, b) = (subrs.pointers[idx], subrs.pointers[idx + 1]);
        Ok(Buf {
            ptr: subrs.bytes + a,
            end: subrs.bytes + b,
        })
    }

    /// `cf2_interpT2CharString`; the hint origin of a glyph is where it starts.
    fn interp(
        &mut self,
        buf: Buf,
        doing_seac: bool,
        cur_x: i32,
        cur_y: i32,
        width: &mut i32,
    ) -> Result<(), Fail> {
        let outer = std::mem::replace(&mut self.hint_origin, cur_y);
        let result = self.run(buf, doing_seac, cur_x, cur_y, width);
        self.hint_origin = outer;
        result
    }

    fn run(
        &mut self,
        buf: Buf,
        doing_seac: bool,
        cur_x: i32,
        cur_y: i32,
        width: &mut i32,
    ) -> Result<(), Fail> {
        let mut cur = (cur_x, cur_y);
        let nominal = int_to_fixed(self.sub.nominal_width as i32);
        let mut have_width = self.glyphs.cff2;
        let mut subrs: Vec<Buf> = Vec::with_capacity(MAX_SUBR + 1);
        subrs.push(buf);
        let mut index = 0usize;
        loop {
            let charstring = subrs[index];
            let mut cs = charstring;
            let op1 = if cs.is_end() {
                if index > 0 { 11 } else { 14 }
            } else {
                let op = self.read_byte(&mut cs);
                if self.glyphs.cff2 && (op == 11 || op == 14) {
                    0
                } else {
                    op
                }
            };
            subrs[index] = cs;
            self.instructions -= 1;
            if self.instructions == 0 {
                return Err(());
            }
            let mut cs = subrs[index];
            match op1 {
                0 | 2 | 13 | 17 => {}
                15 => {
                    if self.glyphs.cff2 {
                        if self.used_blend {
                            return Err(());
                        }
                        let v = self.pop_int()?;
                        if v >= 0 {
                            self.vsindex = v as u32;
                        }
                    }
                }
                16 => {
                    if self.glyphs.cff2 {
                        self.blend()?;
                        continue;
                    }
                }
                1 | 18 => {
                    if !self.mask_valid {
                        self.do_stems(true, width, &mut have_width)?;
                    }
                }
                3 | 23 => {
                    if !self.mask_valid {
                        self.do_stems(false, width, &mut have_width)?;
                    }
                }
                4 => {
                    if self.stack.len() > 1 && !have_width {
                        *width = self.real(0)?.wrapping_add(nominal);
                    }
                    have_width = true;
                    cur.1 = cur.1.wrapping_add(self.pop_fixed()?);
                    self.move_to(cur.0, cur.1)?;
                }
                21 => {
                    if self.stack.len() > 2 && !have_width {
                        *width = self.real(0)?.wrapping_add(nominal);
                    }
                    have_width = true;
                    cur.1 = cur.1.wrapping_add(self.pop_fixed()?);
                    cur.0 = cur.0.wrapping_add(self.pop_fixed()?);
                    self.move_to(cur.0, cur.1)?;
                }
                22 => {
                    if self.stack.len() > 1 && !have_width {
                        *width = self.real(0)?.wrapping_add(nominal);
                    }
                    have_width = true;
                    cur.0 = cur.0.wrapping_add(self.pop_fixed()?);
                    self.move_to(cur.0, cur.1)?;
                }
                5 => {
                    let count = self.stack.len();
                    let mut idx = 0;
                    while idx < count {
                        cur.0 = cur.0.wrapping_add(self.real(idx)?);
                        cur.1 = cur.1.wrapping_add(self.real(idx + 1)?);
                        self.line_to(cur.0, cur.1)?;
                        idx += 2;
                    }
                    self.stack.clear();
                    subrs[index] = cs;
                    continue;
                }
                6 | 7 => {
                    let count = self.stack.len();
                    let mut is_x = op1 == 6;
                    for idx in 0..count {
                        let v = self.real(idx)?;
                        if is_x {
                            cur.0 = cur.0.wrapping_add(v);
                        } else {
                            cur.1 = cur.1.wrapping_add(v);
                        }
                        is_x = !is_x;
                        self.line_to(cur.0, cur.1)?;
                    }
                    self.stack.clear();
                    subrs[index] = cs;
                    continue;
                }
                24 | 8 => {
                    let count = self.stack.len();
                    let mut idx = 0;
                    while idx + 6 <= count {
                        let x1 = self.real(idx)?.wrapping_add(cur.0);
                        let y1 = self.real(idx + 1)?.wrapping_add(cur.1);
                        let x2 = self.real(idx + 2)?.wrapping_add(x1);
                        let y2 = self.real(idx + 3)?.wrapping_add(y1);
                        let x3 = self.real(idx + 4)?.wrapping_add(x2);
                        let y3 = self.real(idx + 5)?.wrapping_add(y2);
                        self.curve_to(x1, y1, x2, y2, x3, y3)?;
                        cur = (x3, y3);
                        idx += 6;
                    }
                    if op1 == 24 {
                        cur.0 = cur.0.wrapping_add(self.real(idx)?);
                        cur.1 = cur.1.wrapping_add(self.real(idx + 1)?);
                        self.line_to(cur.0, cur.1)?;
                    }
                    self.stack.clear();
                    subrs[index] = cs;
                    continue;
                }
                25 => {
                    let count = self.stack.len();
                    let mut idx = 0;
                    while idx + 6 < count {
                        cur.0 = cur.0.wrapping_add(self.real(idx)?);
                        cur.1 = cur.1.wrapping_add(self.real(idx + 1)?);
                        self.line_to(cur.0, cur.1)?;
                        idx += 2;
                    }
                    while idx < count {
                        let x1 = self.real(idx)?.wrapping_add(cur.0);
                        let y1 = self.real(idx + 1)?.wrapping_add(cur.1);
                        let x2 = self.real(idx + 2)?.wrapping_add(x1);
                        let y2 = self.real(idx + 3)?.wrapping_add(y1);
                        let x3 = self.real(idx + 4)?.wrapping_add(x2);
                        let y3 = self.real(idx + 5)?.wrapping_add(y2);
                        self.curve_to(x1, y1, x2, y2, x3, y3)?;
                        cur = (x3, y3);
                        idx += 6;
                    }
                    self.stack.clear();
                    subrs[index] = cs;
                    continue;
                }
                26 => {
                    let count1 = self.stack.len();
                    let count = count1 & !2;
                    let mut idx = count1 - count;
                    while idx < count {
                        let x1 = if (count - idx) & 1 == 1 {
                            let v = self.real(idx)?.wrapping_add(cur.0);
                            idx += 1;
                            v
                        } else {
                            cur.0
                        };
                        let y1 = self.real(idx)?.wrapping_add(cur.1);
                        let x2 = self.real(idx + 1)?.wrapping_add(x1);
                        let y2 = self.real(idx + 2)?.wrapping_add(y1);
                        let (x3, y3) = (x2, self.real(idx + 3)?.wrapping_add(y2));
                        self.curve_to(x1, y1, x2, y2, x3, y3)?;
                        cur = (x3, y3);
                        idx += 4;
                    }
                    self.stack.clear();
                    subrs[index] = cs;
                    continue;
                }
                27 => {
                    let count1 = self.stack.len();
                    let count = count1 & !2;
                    let mut idx = count1 - count;
                    while idx < count {
                        let y1 = if (count - idx) & 1 == 1 {
                            let v = self.real(idx)?.wrapping_add(cur.1);
                            idx += 1;
                            v
                        } else {
                            cur.1
                        };
                        let x1 = self.real(idx)?.wrapping_add(cur.0);
                        let x2 = self.real(idx + 1)?.wrapping_add(x1);
                        let y2 = self.real(idx + 2)?.wrapping_add(y1);
                        let (x3, y3) = (self.real(idx + 3)?.wrapping_add(x2), y2);
                        self.curve_to(x1, y1, x2, y2, x3, y3)?;
                        cur = (x3, y3);
                        idx += 4;
                    }
                    self.stack.clear();
                    subrs[index] = cs;
                    continue;
                }
                30 | 31 => {
                    let count1 = self.stack.len();
                    let count = count1 & !2;
                    let mut idx = count1 - count;
                    let mut alternate = op1 == 31;
                    while idx < count {
                        let (x1, y1, x2, y2, x3, y3);
                        if alternate {
                            x1 = self.real(idx)?.wrapping_add(cur.0);
                            y1 = cur.1;
                            x2 = self.real(idx + 1)?.wrapping_add(x1);
                            y2 = self.real(idx + 2)?.wrapping_add(y1);
                            y3 = self.real(idx + 3)?.wrapping_add(y2);
                            if count - idx == 5 {
                                x3 = self.real(idx + 4)?.wrapping_add(x2);
                                idx += 1;
                            } else {
                                x3 = x2;
                            }
                            alternate = false;
                        } else {
                            x1 = cur.0;
                            y1 = self.real(idx)?.wrapping_add(cur.1);
                            x2 = self.real(idx + 1)?.wrapping_add(x1);
                            y2 = self.real(idx + 2)?.wrapping_add(y1);
                            x3 = self.real(idx + 3)?.wrapping_add(x2);
                            if count - idx == 5 {
                                y3 = self.real(idx + 4)?.wrapping_add(y2);
                                idx += 1;
                            } else {
                                y3 = y2;
                            }
                            alternate = true;
                        }
                        self.curve_to(x1, y1, x2, y2, x3, y3)?;
                        cur = (x3, y3);
                        idx += 4;
                    }
                    self.stack.clear();
                    subrs[index] = cs;
                    continue;
                }
                9 => {}
                10 | 29 => {
                    if index > MAX_SUBR {
                        return Err(());
                    }
                    if index + 1 > MAX_SUBR {
                        return Err(());
                    }
                    let num = self.pop_int()?;
                    let region = if op1 == 29 {
                        self.region(&self.glyphs.globals, num, bias(self.glyphs.globals.count()))?
                    } else {
                        self.region(&self.sub.locals, num, bias(self.sub.locals.count()))?
                    };
                    subrs[index] = cs;
                    index += 1;
                    if subrs.len() > index {
                        subrs[index] = region;
                    } else {
                        subrs.push(region);
                    }
                    continue;
                }
                11 => {
                    if index < 1 {
                        return Err(());
                    }
                    subrs[index] = cs;
                    subrs.truncate(index);
                    index -= 1;
                    continue;
                }
                12 => {
                    let op2 = self.read_byte(&mut cs);
                    subrs[index] = cs;
                    match op2 {
                        34 => {
                            const R: [bool; 12] = [
                                true, false, true, true, true, false, true, false, true, false,
                                true, false,
                            ];
                            self.do_flex(&mut cur, &R, false)?;
                            continue;
                        }
                        35 => {
                            const R: [bool; 12] = [true; 12];
                            self.do_flex(&mut cur, &R, false)?;
                            continue;
                        }
                        36 => {
                            const R: [bool; 12] = [
                                true, true, true, true, true, false, true, false, true, true, true,
                                false,
                            ];
                            self.do_flex(&mut cur, &R, false)?;
                            continue;
                        }
                        37 => {
                            const R: [bool; 12] = [
                                true, true, true, true, true, true, true, true, true, true, false,
                                false,
                            ];
                            self.do_flex(&mut cur, &R, true)?;
                            continue;
                        }
                        _ if self.glyphs.cff2 => {}
                        8 | 13 | 19 | 25 | 31 | 32 => {}
                        op if op >= 38 => {}
                        0 | 1 | 2 | 6 | 7 | 33 => {}
                        3 => {
                            let b = self.pop_fixed()?;
                            let a = self.pop_fixed()?;
                            self.push_int(i32::from(a != 0 && b != 0))?;
                            continue;
                        }
                        4 => {
                            let b = self.pop_fixed()?;
                            let a = self.pop_fixed()?;
                            self.push_int(i32::from(a != 0 || b != 0))?;
                            continue;
                        }
                        5 => {
                            let a = self.pop_fixed()?;
                            self.push_int(i32::from(a == 0))?;
                            continue;
                        }
                        9 => {
                            let a = self.pop_fixed()?;
                            if a < -0x7FFF_FFFF {
                                self.push_fixed(0x7FFF_FFFF)?;
                            } else {
                                self.push_fixed(a.abs())?;
                            }
                            continue;
                        }
                        10 => {
                            let b = self.pop_fixed()?;
                            let a = self.pop_fixed()?;
                            self.push_fixed(a.wrapping_add(b))?;
                            continue;
                        }
                        11 => {
                            let b = self.pop_fixed()?;
                            let a = self.pop_fixed()?;
                            self.push_fixed(a.wrapping_sub(b))?;
                            continue;
                        }
                        12 => {
                            let divisor = self.pop_fixed()?;
                            let dividend = self.pop_fixed()?;
                            self.push_fixed(div_fix(dividend, divisor))?;
                            continue;
                        }
                        14 => {
                            let a = self.pop_fixed()?;
                            if a < -0x7FFF_FFFF {
                                self.push_fixed(0x7FFF_FFFF)?;
                            } else {
                                self.push_fixed(-a)?;
                            }
                            continue;
                        }
                        15 => {
                            let b = self.pop_fixed()?;
                            let a = self.pop_fixed()?;
                            self.push_int(i32::from(a == b))?;
                            continue;
                        }
                        18 => {
                            self.pop_fixed()?;
                            continue;
                        }
                        16 | 17 => continue,
                        20 => {
                            let idx = self.pop_int()? as u32 as usize;
                            let val = self.pop_fixed()?;
                            if idx < STORAGE_SIZE {
                                self.storage[idx] = val;
                            }
                            continue;
                        }
                        21 => {
                            let idx = self.pop_int()? as u32 as usize;
                            if idx < STORAGE_SIZE {
                                self.push_fixed(self.storage[idx])?;
                            }
                            continue;
                        }
                        22 => {
                            let cond2 = self.pop_fixed()?;
                            let cond1 = self.pop_fixed()?;
                            let arg2 = self.pop_fixed()?;
                            let arg1 = self.pop_fixed()?;
                            self.push_fixed(if cond1 <= cond2 { arg1 } else { arg2 })?;
                            continue;
                        }
                        23 => {
                            let r = self.random;
                            self.random = cff_random(r);
                            self.used_random = true;
                            self.push_fixed(((r & 0xFFFF) + 1) as i32)?;
                            continue;
                        }
                        24 => {
                            let b = self.pop_fixed()?;
                            let a = self.pop_fixed()?;
                            self.push_fixed(mul_fix(a, b))?;
                            continue;
                        }
                        26 => {
                            let a = self.pop_fixed()?;
                            self.push_fixed(if a > 0 {
                                sqrt_fixed(a as u32) as i32
                            } else {
                                0
                            })?;
                            continue;
                        }
                        27 => {
                            let a = self.pop_fixed()?;
                            self.push_fixed(a)?;
                            self.push_fixed(a)?;
                            continue;
                        }
                        28 => {
                            let b = self.pop_fixed()?;
                            let a = self.pop_fixed()?;
                            self.push_fixed(b)?;
                            self.push_fixed(a)?;
                            continue;
                        }
                        29 => {
                            let idx = self.pop_int()?;
                            let size = self.stack.len();
                            if size > 0 {
                                let gr = if idx < 0 {
                                    size - 1
                                } else if idx as usize >= size {
                                    0
                                } else {
                                    size - 1 - idx as usize
                                };
                                let v = self.real(gr)?;
                                self.push_fixed(v)?;
                            }
                            continue;
                        }
                        30 => {
                            let shift = self.pop_int()?;
                            let count = self.pop_int()?;
                            self.roll(count, shift)?;
                            continue;
                        }
                        _ => {}
                    }
                }
                14 => {
                    let count = self.stack.len();
                    if (count == 1 || count == 5) && !have_width {
                        *width = self.real(0)?.wrapping_add(nominal);
                    }
                    if count > 1 && !self.glyphs.cff2 {
                        if doing_seac {
                            return Err(());
                        }
                        let achar = self.pop_int()?;
                        let bchar = self.pop_int()?;
                        let y = self.pop_fixed()?;
                        let x = self.pop_fixed()?;
                        subrs[index] = cs;
                        self.seac(achar, x, y)?;
                        self.seac(bchar, 0, 0)?;
                    }
                    return Ok(());
                }
                20 | 19 => {
                    if self.stack.len() > 1 && self.mask_valid {
                    } else {
                        self.do_stems(false, width, &mut have_width)?;
                        let bits = self.h_stems + self.v_stems;
                        if bits > MAX_HINTS {
                            return Err(());
                        }
                        let bytes = bits.div_ceil(8);
                        let mut mask = [0u8; MAX_HINTS / 8];
                        if bits > 0 {
                            for slot in mask.iter_mut().take(bytes) {
                                *slot = self.read_byte(&mut cs) as u8;
                            }
                        }
                        subrs[index] = cs;
                        if op1 == 19 {
                            self.mask_valid = true;
                            self.new_mask = true;
                            self.sink.hint_mask(&mask[..bytes]);
                        } else {
                            self.sink.counter_mask(&mask[..bytes]);
                        }
                    }
                }
                28 => {
                    let b1 = self.read_byte(&mut cs);
                    let b2 = self.read_byte(&mut cs);
                    subrs[index] = cs;
                    self.push_int(i32::from(((b1 << 8) | b2) as i16))?;
                    continue;
                }
                _ => {
                    if op1 <= 246 {
                        self.push_int(op1 - 139)?;
                    } else if op1 <= 250 {
                        let v = ((op1 - 247) << 8) + self.read_byte(&mut cs) + 108;
                        self.push_int(v)?;
                    } else if op1 <= 254 {
                        let v = ((op1 - 251) << 8) + self.read_byte(&mut cs);
                        self.push_int(-v - 108)?;
                    } else {
                        let b1 = self.read_byte(&mut cs) as u32;
                        let b2 = self.read_byte(&mut cs) as u32;
                        let b3 = self.read_byte(&mut cs) as u32;
                        let b4 = self.read_byte(&mut cs) as u32;
                        self.push_fixed(((b1 << 24) | (b2 << 16) | (b3 << 8) | b4) as i32)?;
                    }
                    subrs[index] = cs;
                    continue;
                }
            }
            subrs[index] = cs;
            self.stack.clear();
        }
    }

    /// One component of a `seac` endchar: a fresh interpretation of the glyph the
    /// standard character code names, started at (`x`, `y`).
    fn seac(&mut self, code: i32, x: i32, y: i32) -> Result<(), Fail> {
        let sids = self.glyphs.sids.as_ref().ok_or(())?;
        if !(0..=255).contains(&code) {
            return Err(());
        }
        let sid = super::cff::standard_encoding(code as usize);
        let gid = sids.iter().position(|&s| s == sid).ok_or(())? as u32;
        let (start, len) = self.glyphs.charstring(self.data, gid).map_err(|_| ())?;
        let saved = (
            std::mem::take(&mut self.stack),
            self.h_stems,
            self.v_stems,
            self.mask_valid,
            self.instructions,
            self.storage,
        );
        self.stack = Vec::with_capacity(self.stack_size);
        self.h_stems = 0;
        self.v_stems = 0;
        self.mask_valid = false;
        self.instructions = INSTRUCTION_LIMIT;
        self.storage = [0; STORAGE_SIZE];
        self.sink.clear_hints();
        self.new_mask = true;
        if self.open {
            self.sink.close();
            self.cs = self.start_cs;
        }
        self.open = false;
        self.started = false;
        let mut dummy = 0;
        let result = self.interp(
            Buf {
                ptr: start,
                end: start + len,
            },
            true,
            x,
            y,
            &mut dummy,
        );
        if self.open {
            self.sink.close();
        }
        self.open = false;
        (
            self.stack,
            self.h_stems,
            self.v_stems,
            self.mask_valid,
            self.instructions,
            self.storage,
        ) = saved;
        result
    }
}

/// `cff_compute_bias` for a Type 2 charstring.
fn bias(count: usize) -> i32 {
    if count < 1240 {
        107
    } else if count < 33900 {
        1131
    } else {
        32768
    }
}

#[cfg(test)]
mod tests {
    use super::cff_random;

    #[test]
    fn cff_random_sequence_matches_freetype_probe() {
        // Probed against Pillow 13.0.0's bundled FreeType 2.14.3 via FT_Property_Set("cff", "random-seed")
        // with charstring `random 1024 mul 0 rmoveto ...`: xMin in 26.6 = (((r & 0xFFFF) + 1) * 1024 >> 16) * 64.
        let cases: &[(u32, [i32; 5])] = &[
            (1, [0, 8192, 1536, 43200, 39232]),
            (2, [0, 16448, 35840, 55424, 47360]),
            (3, [0, 24640, 35328, 28736, 8256]),
            (12_345, [12288, 29760, 2432, 36736, 16832]),
            (987_654_321, [26752, 22976, 64128, 17920, 62976]),
        ];
        for &(seed, want) in cases {
            let mut r = seed;
            let mut got = [0i32; 5];
            for slot in &mut got {
                let val = ((r & 0xFFFF) + 1) as i32;
                *slot = ((val * 1024) >> 16) * 64;
                r = cff_random(r);
            }
            assert_eq!(got, want, "seed {seed}");
        }
    }
}
