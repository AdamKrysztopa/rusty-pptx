//! Whether HarfBuzz 14.5.0 keeps a `morx` or `mort` table.
//!
//! HarfBuzz shapes horizontal text with AAT instead of GSUB when
//! `hb_aat_layout_has_substitution` holds (hb-ot-shape.cc, `_hb_apply_morx`), and that holds
//! for a table that survives its sanitizer with a non-zero version. This is that sanitizer,
//! from hb-aat-layout-morx-table.hh, hb-aat-layout-common.hh and hb-open-type.hh, with the
//! operation budget of hb-sanitize.hh. It checks acceptance and applies nothing.

/// Positions are bytes from the start of the table; the sanitizer's own pointers can lie
/// before it, so they are signed.
type Pos = i64;

const MAX_OPS_FACTOR: u64 = 64;
const MAX_OPS_MIN: u32 = 16384;
const MAX_OPS_MAX: u32 = 0x3FFF_FFFF;

/// The lengths of the tables HarfBuzz blocklists a `morx` table by.
const BLOCKLISTED_MORX: (usize, usize, usize) = (19892, 2794, 340);

/// `hb_aat_layout_has_substitution`, with the tables as the font directory holds them.
pub fn has_substitution(
    morx: Option<&[u8]>,
    mort: Option<&[u8]>,
    gsub_len: usize,
    gdef_len: usize,
    num_glyphs: u32,
) -> bool {
    let morx_kept = morx.is_some_and(|table| {
        // hb-aat-layout.cc, `morx::is_blocklisted`: AALMAGHRIBI.ttf
        (table.len(), gsub_len, gdef_len) != BLOCKLISTED_MORX && keeps(table, true, num_glyphs)
    });
    morx_kept || mort.is_some_and(|table| keeps(table, false, num_glyphs))
}

fn keeps(table: &[u8], extended: bool, num_glyphs: u32) -> bool {
    let mut s = Sanitizer::new(table, num_glyphs);
    let h = if extended { 4 } else { 2 };
    if !(s.check_struct(0, 2) && s.u16_at(0) != 0 && s.check_struct(4, 4)) {
        return false;
    }
    let version = s.u16_at(0);
    let mut chain = 8;
    for _ in 0..s.u32_at(4) {
        if !s.chain(chain, h, version) {
            return false;
        }
        chain += Pos::from(s.u32_at(chain + 4));
    }
    true
}

/// `hb_sanitize_context_t`.
struct Sanitizer<'a> {
    data: &'a [u8],
    max_ops: i32,
    num_glyphs: u32,
}

fn mul_overflows(a: u32, b: u32) -> bool {
    u64::from(a) * u64::from(b) > u64::from(u32::MAX)
}

impl<'a> Sanitizer<'a> {
    fn new(data: &'a [u8], num_glyphs: u32) -> Self {
        let wanted = data.len() as u64 * MAX_OPS_FACTOR;
        let max_ops = if wanted > u64::from(u32::MAX) {
            MAX_OPS_MAX
        } else {
            (wanted as u32).clamp(MAX_OPS_MIN, MAX_OPS_MAX)
        };
        Self {
            data,
            max_ops: max_ops as i32,
            num_glyphs,
        }
    }

    fn length(&self) -> Pos {
        self.data.len() as Pos
    }

    fn check_point(&self, at: Pos) -> bool {
        (0..=self.length()).contains(&at)
    }

    /// `check_range`: inside the table, and the budget pays for `len` bytes.
    fn check_range(&mut self, at: Pos, len: u32) -> bool {
        if !(self.check_point(at) && self.length() - at >= Pos::from(len)) {
            return false;
        }
        self.max_ops = self.max_ops.wrapping_sub(len as i32);
        self.max_ops > 0
    }

    fn check_array(&mut self, at: Pos, count: u32, size: u32) -> bool {
        !mul_overflows(count, size) && self.check_range(at, count * size)
    }

    fn check_struct(&self, at: Pos, min_size: Pos) -> bool {
        self.check_point(at + min_size)
    }

    fn byte(&self, at: Pos) -> u32 {
        usize::try_from(at)
            .ok()
            .and_then(|at| self.data.get(at))
            .map_or(0, |b| u32::from(*b))
    }

    fn u16_at(&self, at: Pos) -> u32 {
        self.byte(at) << 8 | self.byte(at + 1)
    }

    fn u32_at(&self, at: Pos) -> u32 {
        self.u16_at(at) << 16 | self.u16_at(at + 2)
    }

    /// A `HBUINT`: 4 bytes in `morx`, 2 in `mort`.
    fn uint_at(&self, at: Pos, h: Pos) -> u32 {
        if h == 4 {
            self.u32_at(at)
        } else {
            self.u16_at(at)
        }
    }

    /// `Array16Of<T>::sanitize` of a trivial `T` of `size` bytes.
    fn array16(&mut self, at: Pos, size: u32) -> bool {
        self.check_struct(at, 2) && {
            let len = self.u16_at(at);
            self.check_range(at + 2, len * size)
        }
    }

    /// `VarSizedBinSearchArrayOf<T>::sanitize` at `at`, for units of `unit_min` bytes whose
    /// last `terminator_words` words are 0xFFFF in a terminating unit.
    fn bin_search(
        &mut self,
        at: Pos,
        unit_min: u32,
        terminator_words: Pos,
        mut unit: impl FnMut(&mut Self, Pos) -> bool,
    ) -> bool {
        if !self.check_struct(at, 10) {
            return false;
        }
        let (size, count) = (self.u16_at(at), self.u16_at(at + 2));
        if unit_min > size || !self.check_array(at + 10, count, size) {
            return false;
        }
        let first = at + 10;
        let terminated = count != 0
            && (0..terminator_words).all(|w| {
                self.u16_at(first + Pos::from(count - 1) * Pos::from(size) + 2 * w) == 0xFFFF
            });
        let count = count - u32::from(terminated);
        (0..Pos::from(count)).all(|i| unit(self, first + i * Pos::from(size)))
    }

    /// `Lookup<T>::sanitize` for a 16-bit `T`.
    fn lookup(&mut self, at: Pos) -> bool {
        if !self.check_struct(at, 2) {
            return false;
        }
        match self.u16_at(at) {
            0 => {
                let glyphs = self.num_glyphs;
                self.check_array(at + 2, glyphs, 2)
            }
            2 => self.bin_search(at + 2, 6, 2, |s, unit| {
                s.check_struct(unit, 6) && s.check_struct(unit + 4, 2)
            }),
            4 => self.bin_search(at + 2, 6, 2, |s, unit| {
                s.check_struct(unit, 6) && {
                    let (last, first) = (s.u16_at(unit), s.u16_at(unit + 2));
                    first <= last
                        && s.check_struct(unit + 4, 2)
                        && s.check_array(at + Pos::from(s.u16_at(unit + 4)), last - first + 1, 2)
                }
            }),
            6 => self.bin_search(at + 2, 4, 1, |s, unit| {
                s.check_struct(unit, 4) && s.check_struct(unit + 2, 2)
            }),
            8 => {
                self.check_struct(at, 6) && {
                    let count = self.u16_at(at + 4);
                    self.check_array(at + 6, count, 2)
                }
            }
            10 => {
                self.check_struct(at, 8) && {
                    let (size, count) = (self.u16_at(at + 2), self.u16_at(at + 6));
                    size <= 4 && self.check_array(at + 8, count * size, 1)
                }
            }
            _ => true,
        }
    }

    /// `StateTable<Types, Extra>::sanitize`; the entry count when it accepts the table.
    fn state_table(&mut self, base: Pos, h: Pos, entry_size: u32) -> Option<u32> {
        let extended = h == 4;
        if !(self.check_struct(base, 4 * h) && self.uint_at(base, h) >= 4) {
            return None;
        }
        // classTable, a no-null offset to `Lookup<HBUINT16>` or `ClassTable<HBUINT8>`
        if !self.check_struct(base + h, h) {
            return None;
        }
        let class_table = base + Pos::from(self.uint_at(base + h, h));
        let classes_ok = if extended {
            self.lookup(class_table)
        } else {
            self.check_struct(class_table, 4) && self.array16(class_table + 2, 1)
        };
        if !classes_ok {
            return None;
        }
        let state_array = self.uint_at(base + 2 * h, h);
        let states = base + Pos::from(state_array);
        let entries = base + Pos::from(self.uint_at(base + 3 * h, h));
        let num_classes = self.uint_at(base, h);
        let state_size: u32 = if extended { 2 } else { 1 };
        if mul_overflows(num_classes, state_size) {
            return None;
        }
        let row_stride = num_classes * state_size;
        let new_state = |s: &Self, at: Pos| -> i32 {
            let value = s.u16_at(at) as i32;
            if extended {
                value
            } else {
                (value - state_array as i32) / num_classes as i32
            }
        };

        let (mut min_state, mut max_state) = (0i32, 0i32);
        let mut state_pos = 0i32;
        let (mut num_entries, mut entry) = (0u32, 0u32);
        while min_state < 0 || state_pos <= max_state {
            if min_state < 0 {
                // `hb_unsigned_mul_overflows (min_state, num_classes)`: a negative state is a
                // huge unsigned number, and at least four classes always overflow it.
                return None;
            }
            if state_pos <= max_state {
                if !self.check_array(states, (max_state + 1) as u32, row_stride) {
                    return None;
                }
                self.max_ops -= max_state - state_pos + 1;
                if self.max_ops <= 0 || mul_overflows((max_state + 1) as u32, num_classes) {
                    return None;
                }
                for p in state_pos as u32 * num_classes..(max_state + 1) as u32 * num_classes {
                    let at = states + Pos::from(p) * Pos::from(state_size);
                    let value = if extended {
                        self.u16_at(at)
                    } else {
                        self.byte(at)
                    };
                    num_entries = num_entries.max(value + 1);
                }
                state_pos = max_state + 1;
            }
            if !self.check_array(entries, num_entries, entry_size) {
                return None;
            }
            self.max_ops = self.max_ops.wrapping_sub((num_entries - entry) as i32);
            if self.max_ops <= 0 {
                return None;
            }
            for e in entry..num_entries {
                let state = new_state(self, entries + Pos::from(e) * Pos::from(entry_size));
                min_state = min_state.min(state);
                max_state = max_state.max(state);
            }
            entry = num_entries;
        }
        Some(num_entries)
    }

    /// `ChainSubtable<Types>::sanitize`.
    fn chain_subtable(&mut self, at: Pos, h: Pos) -> bool {
        if !self.check_struct(at, h) {
            return false;
        }
        let length = self.uint_at(at, h);
        if !(Pos::from(length) >= 2 * h + 4 && self.check_range(at, length)) {
            return false;
        }
        let extended = h == 4;
        let base = at + 2 * h + 4;
        match self.uint_at(at + h, h) & 0xFF {
            // rearrangement
            0 => self.state_table(base, h, 4).is_some(),
            // contextual
            1 => {
                let Some(num_entries) = self.state_table(base, h, 8) else {
                    return false;
                };
                let mut lookups = 0;
                if extended {
                    let entries = base + Pos::from(self.uint_at(base + 3 * h, h));
                    for e in 0..Pos::from(num_entries) {
                        for index in [
                            self.u16_at(entries + 8 * e + 4),
                            self.u16_at(entries + 8 * e + 6),
                        ] {
                            if index != 0xFFFF {
                                lookups = lookups.max(1 + index);
                            }
                        }
                    }
                }
                let field = base + 4 * h;
                if !self.check_struct(field, h) {
                    return false;
                }
                let list = base + Pos::from(self.uint_at(field, h));
                if !self.check_array(list, lookups, h as u32) {
                    return false;
                }
                (0..Pos::from(lookups)).all(|i| {
                    let offset = list + i * h;
                    self.check_struct(offset, h) && {
                        let target = list + Pos::from(self.uint_at(offset, h));
                        self.lookup(target)
                    }
                })
            }
            // ligature
            2 => {
                self.check_struct(base, 7 * h)
                    && self
                        .state_table(base, h, if extended { 6 } else { 4 })
                        .is_some()
                    && (4..7).all(|k| self.uint_at(base + k * h, h) != 0)
            }
            // noncontextual
            4 => self.lookup(base),
            // insertion
            5 => {
                self.check_struct(base, 5 * h)
                    && self.state_table(base, h, 8).is_some()
                    && self.uint_at(base + 4 * h, h) != 0
            }
            _ => true,
        }
    }

    /// `Chain<Types>::sanitize`.
    fn chain(&mut self, at: Pos, h: Pos, version: u32) -> bool {
        if !self.check_struct(at + 4, 4) {
            return false;
        }
        let length = self.u32_at(at + 4);
        if !(Pos::from(length) >= 8 + 2 * h && self.check_range(at, length)) {
            return false;
        }
        let features = self.uint_at(at + 8, h);
        let subtables = self.uint_at(at + 8 + h, h);
        let first = at + 8 + 2 * h;
        if !self.check_array(first, features, 12) {
            return false;
        }
        let mut subtable = first + Pos::from(features) * 12;
        for _ in 0..subtables {
            if !self.chain_subtable(subtable, h) {
                return false;
            }
            subtable += Pos::from(self.uint_at(subtable, h));
        }
        version < 3 || self.glyph_coverage(subtable, subtables)
    }

    /// `SubtableGlyphCoverage::sanitize`.
    fn glyph_coverage(&mut self, at: Pos, count: u32) -> bool {
        if !self.check_array(at, count, 4) {
            return false;
        }
        let bytes = self.num_glyphs.div_ceil(8);
        (0..Pos::from(count)).all(|i| {
            let field = at + 4 * i;
            let offset = self.u32_at(field);
            // SFNSDisplay.ttf has 0xFFFFFFFF here, which HarfBuzz ignores
            offset == 0
                || offset == 0xFFFF_FFFF
                || (self.check_struct(field, 4)
                    && self.check_array(at + Pos::from(offset), bytes, 1))
        })
    }
}

#[cfg(test)]
mod aat_tests {
    use super::*;

    fn words(values: &[u16]) -> Vec<u8> {
        values.iter().flat_map(|v| v.to_be_bytes()).collect()
    }

    fn morx(chains: &[Vec<u8>]) -> Vec<u8> {
        let mut table = words(&[2, 0]);
        table.extend((chains.len() as u32).to_be_bytes());
        for chain in chains {
            table.extend(chain);
        }
        table
    }

    /// A `morx` chain of the given subtables, each already with its own header.
    fn chain(subtables: &[Vec<u8>]) -> Vec<u8> {
        let length = 16 + subtables.iter().map(Vec::len).sum::<usize>();
        let mut out = Vec::new();
        out.extend(1u32.to_be_bytes());
        out.extend((length as u32).to_be_bytes());
        out.extend(0u32.to_be_bytes());
        out.extend((subtables.len() as u32).to_be_bytes());
        for subtable in subtables {
            out.extend(subtable);
        }
        out
    }

    fn subtable(kind: u32, body: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        out.extend(((12 + body.len()) as u32).to_be_bytes());
        out.extend(kind.to_be_bytes());
        out.extend(1u32.to_be_bytes());
        out.extend(body);
        out
    }

    /// A `morx` state table of one state, four classes and one entry, with a class lookup
    /// of format 8 and `extra` bytes after the header.
    fn state_table(extra: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        out.extend(4u32.to_be_bytes());
        let base = 16 + extra.len() as u32;
        out.extend(base.to_be_bytes());
        out.extend((base + 8).to_be_bytes());
        out.extend((base + 16).to_be_bytes());
        out.extend(extra);
        out.extend(words(&[8, 0, 1, 0]));
        out.extend(words(&[0, 0, 0, 0]));
        out.extend(words(&[0, 0]));
        out
    }

    fn accepts(table: &[u8], num_glyphs: u32) -> bool {
        has_substitution(Some(table), None, 0, 0, num_glyphs)
    }

    #[test]
    fn a_table_without_chains_or_with_chains_that_end_early() {
        assert!(accepts(&morx(&[]), 10));
        assert!(!accepts(&words(&[2, 0, 0, 1]), 10));
        let missing_chain = {
            let mut t = words(&[2, 0]);
            t.extend(1u32.to_be_bytes());
            t
        };
        assert!(!accepts(&missing_chain, 10));
        // a chain that declares a subtable it does not hold
        let mut chain = chain(&[]);
        chain[15] = 1;
        assert!(!accepts(&morx(&[chain]), 10));
        assert!(!has_substitution(None, None, 0, 0, 10));
        assert!(!accepts(&[], 10));
    }

    #[test]
    fn version_zero_is_no_table() {
        let mut table = morx(&[]);
        table[1] = 0;
        assert!(!accepts(&table, 10));
    }

    #[test]
    fn noncontextual_lookups_of_every_format() {
        let formats: [(&str, Vec<u8>, bool); 8] = [
            ("format 0 for ten glyphs", words(&[0; 11]), true),
            ("format 0 one value short", words(&[0; 10]), false),
            ("format 8", words(&[8, 1, 2, 5, 6]), true),
            ("format 8 one value short", words(&[8, 1, 2, 5]), false),
            ("format 10", words(&[10, 2, 1, 2, 0, 0]), true),
            (
                "format 10 with a wide value",
                words(&[10, 5, 1, 2, 0, 0]),
                false,
            ),
            (
                "format 2: one segment and the terminator",
                words(&[2, 6, 2, 12, 1, 0, 3, 5, 9, 0xFFFF, 0xFFFF, 0]),
                true,
            ),
            (
                "format 2: units declared, bytes missing",
                words(&[2, 6, 4, 12, 2, 0, 3, 5, 9, 0xFFFF, 0xFFFF, 0]),
                false,
            ),
        ];
        for (what, lookup, want) in formats {
            let table = morx(&[chain(&[subtable(4, &lookup)])]);
            assert_eq!(accepts(&table, 10), want, "{what}");
        }
    }

    #[test]
    fn format4_segments_point_at_their_values() {
        // one segment of glyphs 3 to 4 whose two values follow the segment array
        let body = |first_value_at: u16| {
            words(&[
                4,
                6,
                2,
                12,
                1,
                0,
                4,
                3,
                first_value_at,
                0xFFFF,
                0xFFFF,
                0,
                7,
                8,
            ])
        };
        let good = morx(&[chain(&[subtable(4, &body(24))])]);
        assert!(accepts(&good, 10));
        let past_the_end = morx(&[chain(&[subtable(4, &body(60))])]);
        assert!(!accepts(&past_the_end, 10));
    }

    #[test]
    fn state_tables_of_the_other_subtables() {
        let rearrangement = morx(&[chain(&[subtable(0, &state_table(&[]))])]);
        assert!(accepts(&rearrangement, 10));
        let mut truncated = state_table(&[]);
        truncated.truncate(truncated.len() - 2);
        assert!(!accepts(&morx(&[chain(&[subtable(0, &truncated)])]), 10));
        let mut few_classes = state_table(&[]);
        few_classes[3] = 3;
        assert!(!accepts(&morx(&[chain(&[subtable(0, &few_classes)])]), 10));
        // insertion and ligature need their extra offsets, which must not be zero
        let insertion = |offset: u32| {
            let mut body = state_table(&offset.to_be_bytes());
            body.extend([0; 4]);
            morx(&[chain(&[subtable(5, &body)])])
        };
        assert!(accepts(&insertion(40), 10));
        assert!(!accepts(&insertion(0), 10));
    }

    #[test]
    fn unknown_subtable_types_are_not_looked_into() {
        assert!(accepts(&morx(&[chain(&[subtable(3, &[1, 2, 3])])]), 10));
    }

    #[test]
    fn a_subtable_longer_than_its_chain_is_rejected() {
        let mut sub = subtable(4, &words(&[8, 1, 1, 5]));
        sub[3] = 200;
        assert!(!accepts(&morx(&[chain(&[sub])]), 10));
    }

    #[test]
    fn mort_has_16_bit_fields() {
        let lookup = words(&[8, 1, 1, 5]);
        let mut sub = Vec::new();
        sub.extend(((8 + lookup.len()) as u16).to_be_bytes());
        sub.extend(4u16.to_be_bytes());
        sub.extend(1u32.to_be_bytes());
        sub.extend(&lookup);
        let mut chain = Vec::new();
        chain.extend(1u32.to_be_bytes());
        chain.extend(((12 + sub.len()) as u32).to_be_bytes());
        chain.extend(words(&[0, 1]));
        chain.extend(&sub);
        let mut table = words(&[1, 0]);
        table.extend(1u32.to_be_bytes());
        table.extend(&chain);
        assert!(has_substitution(None, Some(&table), 0, 0, 10));
        assert!(!has_substitution(
            None,
            Some(&table[..table.len() - 2]),
            0,
            0,
            10
        ));
    }

    #[test]
    fn the_blocklisted_morx_is_ignored() {
        let mut table = morx(&[]);
        table.resize(BLOCKLISTED_MORX.0, 0);
        assert!(has_substitution(Some(&table), None, 0, 0, 10));
        assert!(!has_substitution(
            Some(&table),
            None,
            BLOCKLISTED_MORX.1,
            BLOCKLISTED_MORX.2,
            10
        ));
    }

    #[test]
    fn the_budget_stops_an_endless_chain_count() {
        let mut table = words(&[2, 0]);
        table.extend(u32::MAX.to_be_bytes());
        table.extend(chain(&[]));
        assert!(!accepts(&table, 10));
    }
}
