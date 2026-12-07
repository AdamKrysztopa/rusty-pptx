//! Character maps as `tt_face_build_cmaps` accepts them and `FT_Get_Char_Index` reads
//! them in FreeType 2.14.3 (`sfnt/ttcmap.c`, validation level `FT_VALIDATE_DEFAULT`).

const FLAG_UNSORTED: u32 = 1;
const FLAG_OVERLAPPING: u32 = 2;

use super::psnames::NameMap;
use std::collections::HashMap;

const PLATFORM_APPLE_UNICODE: u16 = 0;
const PLATFORM_ISO: u16 = 2;
const PLATFORM_MICROSOFT: u16 = 3;

/// The format number of the map synthesized from glyph names.
const FORMAT_FROM_NAMES: u16 = u16::MAX;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Encoding {
    Unicode,
    MsSymbol,
    Other,
}

#[derive(Clone, Copy, Debug)]
struct CMap {
    platform: u16,
    encoding_id: u16,
    encoding: Encoding,
    format: u16,
    /// Start of the subtable in the `cmap` table.
    at: usize,
    flags: u32,
}

#[derive(Default)]
pub struct CharMaps {
    maps: Vec<CMap>,
    selected: Option<usize>,
    from_names: Option<NameMap>,
}

/// The bytes a validator or a lookup may read, as offsets into the `cmap` table.
struct Reader<'a> {
    t: &'a [u8],
}

impl Reader<'_> {
    fn u8(&self, at: usize) -> u32 {
        self.t.get(at).map_or(0, |&b| u32::from(b))
    }

    fn u16(&self, at: usize) -> u32 {
        match self.t.get(at..at + 2) {
            Some(b) => u32::from(u16::from_be_bytes([b[0], b[1]])),
            None => 0,
        }
    }

    fn i16(&self, at: usize) -> i32 {
        self.u16(at) as u16 as i16 as i32
    }

    fn u24(&self, at: usize) -> u32 {
        (self.u8(at) << 16) | (self.u8(at + 1) << 8) | self.u8(at + 2)
    }

    fn u32(&self, at: usize) -> u64 {
        match self.t.get(at..at + 4) {
            Some(b) => u64::from(u32::from_be_bytes([b[0], b[1], b[2], b[3]])),
            None => 0,
        }
    }

    fn limit(&self) -> usize {
        self.t.len()
    }
}

/// The result of a sub-table validator: its flags, or a refusal.
type Validated = Result<u32, ()>;

fn validate(r: &Reader<'_>, table: usize, format: u16, work: &mut u64) -> Option<Validated> {
    Some(match format {
        0 => validate0(r, table),
        2 => validate2(r, table),
        4 => validate4(r, table),
        6 => validate6(r, table),
        8 => validate8(r, table),
        10 => validate10(r, table),
        12 | 13 => validate12(r, table),
        14 => validate14(r, table, work),
        _ => return None,
    })
}

fn validate0(r: &Reader<'_>, table: usize) -> Validated {
    if table + 4 > r.limit() {
        return Err(());
    }
    let length = r.u16(table + 2) as usize;
    if table + length > r.limit() || length < 262 {
        return Err(());
    }
    Ok(0)
}

fn validate2(r: &Reader<'_>, table: usize) -> Validated {
    if table + 4 > r.limit() {
        return Err(());
    }
    let length = r.u16(table + 2) as usize;
    if table + length > r.limit() || length < 6 + 512 {
        return Err(());
    }
    let mut max_subs = 0usize;
    for n in 0..256 {
        let idx = (r.u16(table + 6 + 2 * n) >> 3) as usize;
        max_subs = max_subs.max(idx);
    }
    let subs = table + 518;
    let glyph_ids = subs + (max_subs + 1) * 8;
    if glyph_ids > r.limit() {
        return Err(());
    }
    for n in 0..=max_subs {
        let p = subs + n * 8;
        let code_count = r.u16(p + 2) as usize;
        let offset = r.u16(p + 6) as usize;
        if code_count == 0 {
            continue;
        }
        if offset != 0 {
            let ids = p + 6 + offset;
            if ids < glyph_ids || ids + code_count * 2 > table + length {
                return Err(());
            }
        }
    }
    Ok(0)
}

fn validate4(r: &Reader<'_>, table: usize) -> Validated {
    if table + 4 > r.limit() {
        return Err(());
    }
    let mut length = r.u16(table + 2) as usize;
    if table + length > r.limit() {
        length = r.limit() - table;
    }
    if length < r.limit() - table {
        length = r.limit() - table;
    }
    if length < 16 {
        return Err(());
    }
    let num_segs = (r.u16(table + 6) / 2) as usize;
    if length < 16 + num_segs * 2 * 4 {
        return Err(());
    }
    let ends = table + 14;
    let starts = table + 16 + num_segs * 2;
    let deltas = starts + num_segs * 2;
    let offsets = deltas + num_segs * 2;
    let glyph_ids = offsets + num_segs * 2;
    let mut flags = 0;
    let (mut last_start, mut last_end) = (0u32, 0u32);
    for n in 0..num_segs {
        let start = r.u16(starts + 2 * n);
        let end = r.u16(ends + 2 * n);
        let offset = r.u16(offsets + 2 * n) as usize;
        if start > end {
            return Err(());
        }
        if start <= last_end && n > 0 {
            if last_start > start || last_end > end {
                flags |= FLAG_UNSORTED;
            } else {
                flags |= FLAG_OVERLAPPING;
            }
        }
        if offset != 0 && offset != 0xFFFF {
            let p = offsets + 2 * n + offset;
            if (n != num_segs - 1 || !(start == 0xFFFF && end == 0xFFFF))
                && (p < glyph_ids || p + (end - start + 1) as usize * 2 > r.limit())
            {
                return Err(());
            }
        } else if offset == 0xFFFF && (n != num_segs - 1 || !(start == 0xFFFF && end == 0xFFFF)) {
            return Err(());
        }
        last_start = start;
        last_end = end;
    }
    Ok(flags)
}

fn validate6(r: &Reader<'_>, table: usize) -> Validated {
    if table + 10 > r.limit() {
        return Err(());
    }
    let length = r.u16(table + 2) as usize;
    let count = r.u16(table + 8) as usize;
    if table + length > r.limit() || length < 10 + count * 2 {
        return Err(());
    }
    Ok(0)
}

fn validate8(r: &Reader<'_>, table: usize) -> Validated {
    if table + 16 + 8192 > r.limit() {
        return Err(());
    }
    let length = r.u32(table + 4);
    if length > (r.limit() - table) as u64 || length < 8192 + 16 {
        return Err(());
    }
    let mut p = table + 12 + 8192;
    let num_groups = r.u32(p);
    p += 4;
    if num_groups > (r.limit() - p) as u64 / 12 {
        return Err(());
    }
    let mut last = 0u64;
    for n in 0..num_groups {
        let start = r.u32(p);
        let end = r.u32(p + 4);
        p += 12;
        if start > end || (n > 0 && start <= last) {
            return Err(());
        }
        last = end;
    }
    Ok(0)
}

fn validate10(r: &Reader<'_>, table: usize) -> Validated {
    if table + 20 > r.limit() {
        return Err(());
    }
    let length = r.u32(table + 4);
    let count = r.u32(table + 16);
    if length > (r.limit() - table) as u64 || length < 20 || (length - 20) / 2 < count {
        return Err(());
    }
    Ok(0)
}

fn validate12(r: &Reader<'_>, table: usize) -> Validated {
    if table + 16 > r.limit() {
        return Err(());
    }
    let length = r.u32(table + 4);
    let num_groups = r.u32(table + 12);
    if length > (r.limit() - table) as u64 || length < 16 || (length - 16) / 12 < num_groups {
        return Err(());
    }
    let mut p = table + 16;
    let mut last = 0u64;
    for n in 0..num_groups {
        let start = r.u32(p);
        let end = r.u32(p + 4);
        p += 12;
        if start > end || (n > 0 && start <= last) {
            return Err(());
        }
        last = end;
    }
    Ok(0)
}

/// Limit repeated or overlapping variation-sequence walks per face (proposed safety divergence).
const VARIATION_WORK_BUDGET: u64 = 4_000_000;

fn charge(work: &mut u64, amount: u64) -> Result<(), ()> {
    *work = work.checked_sub(amount).ok_or(())?;
    Ok(())
}

fn validate14(r: &Reader<'_>, table: usize, work: &mut u64) -> Validated {
    if table + 10 > r.limit() {
        return Err(());
    }
    let length = r.u32(table + 2);
    let num_selectors = r.u32(table + 6);
    if length > (r.limit() - table) as u64 || length < 10 || (length - 10) / 11 < num_selectors {
        return Err(());
    }
    charge(work, num_selectors)?;
    let mut p = table + 10;
    let mut last_var_sel = 1u32;
    for _ in 0..num_selectors {
        let var_sel = r.u24(p);
        let def_off = r.u32(p + 3);
        let nondef_off = r.u32(p + 7);
        p += 11;
        if def_off >= length || nondef_off >= length {
            return Err(());
        }
        if var_sel < last_var_sel {
            return Err(());
        }
        last_var_sel = var_sel + 1;
        if def_off != 0 {
            let mut defp = table + def_off as usize;
            if defp + 4 > r.limit() {
                return Err(());
            }
            let num_ranges = r.u32(defp);
            defp += 4;
            if num_ranges > (r.limit() - defp) as u64 / 4 {
                return Err(());
            }
            charge(work, num_ranges)?;
            let mut last_base = 0u32;
            for _ in 0..num_ranges {
                let base = r.u24(defp);
                let cnt = r.u8(defp + 3);
                defp += 4;
                if u64::from(base) + u64::from(cnt) >= 0x11_0000 || base < last_base {
                    return Err(());
                }
                last_base = base + cnt + 1;
            }
        }
        if nondef_off != 0 {
            let mut ndp = table + nondef_off as usize;
            if ndp + 4 > r.limit() {
                return Err(());
            }
            let num_mappings = r.u32(ndp);
            ndp += 4;
            if num_mappings > (r.limit() - ndp) as u64 / 5 {
                return Err(());
            }
            charge(work, num_mappings)?;
            let mut last_uni = 0u32;
            for _ in 0..num_mappings {
                let uni = r.u24(ndp);
                ndp += 5;
                if uni >= 0x11_0000 || uni < last_uni {
                    return Err(());
                }
                last_uni = uni + 1;
            }
        }
    }
    Ok(0)
}

fn find_encoding(platform: u16, encoding: u16) -> Encoding {
    match (platform, encoding) {
        (PLATFORM_ISO | PLATFORM_APPLE_UNICODE, _) => Encoding::Unicode,
        (PLATFORM_MICROSOFT, 0) => Encoding::MsSymbol,
        (PLATFORM_MICROSOFT, 1 | 10) => Encoding::Unicode,
        _ => Encoding::Other,
    }
}

impl CharMaps {
    /// `tt_face_build_cmaps` on the `cmap` table of `table`; sub-tables that fail
    /// their validator are dropped.
    pub fn build(table: &[u8], _num_glyphs: u32) -> CharMaps {
        let mut out = CharMaps::default();
        if table.len() < 4 {
            return out;
        }
        let r = Reader { t: table };
        let mut work = VARIATION_WORK_BUDGET;
        let mut validated_offsets = HashMap::new();
        let mut num_cmaps = r.u16(2);
        let mut p = 4usize;
        while num_cmaps > 0 && p + 8 <= table.len() {
            let platform = r.u16(p) as u16;
            let encoding_id = r.u16(p + 2) as u16;
            let offset = r.u32(p + 4) as usize;
            p += 8;
            num_cmaps -= 1;
            if offset == 0 || offset > table.len() - 2 {
                continue;
            }
            let format = r.u16(offset) as u16;
            let Some(validated) = *validated_offsets
                .entry(offset)
                .or_insert_with(|| validate(&r, offset, format, &mut work))
            else {
                continue;
            };
            let Ok(flags) = validated else {
                continue;
            };
            out.maps.push(CMap {
                platform,
                encoding_id,
                encoding: find_encoding(platform, encoding_id),
                format,
                at: offset,
                flags,
            });
        }
        out
    }

    /// The Unicode map `sfnt_load_face` makes from glyph names when no map is for
    /// Unicode or symbols and the names give at least one code point.
    pub fn synthesize(&mut self, names: impl FnOnce() -> Option<NameMap>) {
        if self
            .maps
            .iter()
            .any(|m| matches!(m.encoding, Encoding::Unicode | Encoding::MsSymbol))
        {
            return;
        }
        let Some(names) = names() else {
            return;
        };
        self.from_names = Some(names);
        self.maps.push(CMap {
            platform: PLATFORM_MICROSOFT,
            encoding_id: 1,
            encoding: Encoding::Unicode,
            format: FORMAT_FROM_NAMES,
            at: 0,
            flags: 0,
        });
    }

    /// The Unicode map `cff_face_init` makes from the glyph names of the CFF table
    /// unless a map is for Windows Unicode or the Apple Unicode platform.
    pub fn synthesize_for_cff(&mut self, names: Option<NameMap>) {
        if self.maps.iter().any(|m| {
            (m.platform == PLATFORM_MICROSOFT && m.encoding_id == 1)
                || m.platform == PLATFORM_APPLE_UNICODE
        }) {
            return;
        }
        let Some(names) = names else {
            return;
        };
        self.from_names = Some(names);
        self.maps.push(CMap {
            platform: PLATFORM_MICROSOFT,
            encoding_id: 1,
            encoding: Encoding::Unicode,
            format: FORMAT_FROM_NAMES,
            at: 0,
            flags: 0,
        });
    }

    /// `find_unicode_charmap`: a UCS-4 map when there is one, else the last
    /// Unicode map.
    pub fn select_unicode(&mut self) {
        let ucs4 = self.maps.iter().rposition(|m| {
            m.encoding == Encoding::Unicode
                && ((m.platform == PLATFORM_MICROSOFT && m.encoding_id == 10)
                    || (m.platform == PLATFORM_APPLE_UNICODE && m.encoding_id == 4)
                    || (m.platform == PLATFORM_APPLE_UNICODE
                        && m.encoding_id == 6
                        && m.format == 13))
        });
        self.selected = ucs4.or_else(|| {
            self.maps
                .iter()
                .rposition(|m| m.encoding == Encoding::Unicode)
        });
    }

    pub fn char_index(&self, table: &[u8], c: u32, num_glyphs: u32) -> u32 {
        let Some(map) = self.selected.map(|i| self.maps[i]) else {
            return 0;
        };
        let r = Reader { t: table };
        let t = map.at;
        match map.format {
            FORMAT_FROM_NAMES => self
                .from_names
                .as_ref()
                .map_or(0, |names| names.char_index(c)),
            0 => {
                if c < 256 {
                    r.u8(t + 6 + c as usize)
                } else {
                    0
                }
            }
            2 => char_index2(&r, t, c),
            4 => {
                if c >= 0x1_0000 {
                    0
                } else if map.flags & FLAG_UNSORTED != 0 {
                    char_index4_linear(&r, t, c, num_glyphs)
                } else {
                    char_index4_binary(&r, t, c, num_glyphs, map.flags)
                }
            }
            6 => {
                let start = r.u16(t + 6);
                let count = r.u16(t + 8);
                let idx = c.wrapping_sub(start);
                if idx < count {
                    r.u16(t + 10 + 2 * idx as usize)
                } else {
                    0
                }
            }
            8 => char_index8(&r, t, c),
            10 => {
                let start = r.u32(t + 12) as u32;
                let count = r.u32(t + 16) as u32;
                if c < start {
                    return 0;
                }
                let idx = c - start;
                if idx < count {
                    r.u16(t + 20 + 2 * idx as usize)
                } else {
                    0
                }
            }
            12 => char_index12(&r, t, c, true),
            13 => char_index12(&r, t, c, false),
            _ => 0,
        }
    }
}

fn char_index2(r: &Reader<'_>, table: usize, c: u32) -> u32 {
    if c >= 0x1_0000 {
        return 0;
    }
    let lo = (c & 0xFF) as usize;
    let hi = (c >> 8) as usize;
    let keys = table + 6;
    let subs = table + 518;
    let sub;
    if hi == 0 {
        sub = subs;
        if r.u16(keys + lo * 2) != 0 {
            return 0;
        }
    } else {
        sub = subs + (r.u16(keys + hi * 2) as usize & !7);
        if sub == subs {
            return 0;
        }
    }
    let start = r.u16(sub);
    let count = r.u16(sub + 2);
    let delta = r.i16(sub + 4);
    let offset = r.u16(sub + 6) as usize;
    let idx = (lo as u32).wrapping_sub(start);
    if idx < count && offset != 0 {
        let id = r.u16(sub + 6 + offset + 2 * idx as usize);
        if id != 0 {
            return ((id as i32 + delta) & 0xFFFF) as u32;
        }
    }
    0
}

fn char_index4_linear(r: &Reader<'_>, data: usize, charcode: u32, num_glyphs: u32) -> u32 {
    let limit = r.limit();
    let num_segs = (r.u16(data + 6) >> 1) as usize;
    if num_segs == 0 {
        return 0;
    }
    let num_segs2 = num_segs << 1;
    let (mut p, mut q) = (data + 14, data + 16 + num_segs2);
    for i in 0..num_segs {
        let end = r.u16(p);
        let start = r.u16(q);
        p += 2;
        q += 2;
        if charcode < start {
            break;
        }
        if charcode <= end {
            let mut rr = q - 2 + num_segs2;
            let mut delta = r.i16(rr);
            rr += num_segs2;
            let mut offset = r.u16(rr) as usize;
            if i >= num_segs - 1
                && start == 0xFFFF
                && end == 0xFFFF
                && offset != 0
                && rr + offset + 2 > limit
            {
                delta = 1;
                offset = 0;
            }
            if offset == 0xFFFF {
                continue;
            }
            return if offset != 0 {
                rr += offset + (charcode - start) as usize * 2;
                let gindex = r.u16(rr);
                if gindex != 0 {
                    let g = ((gindex as i32 + delta) & 0xFFFF) as u32;
                    if g >= num_glyphs { 0 } else { g }
                } else {
                    0
                }
            } else {
                ((charcode as i32 + delta) & 0xFFFF) as u32
            };
        }
    }
    0
}

fn char_index4_binary(
    r: &Reader<'_>,
    data: usize,
    charcode: u32,
    num_glyphs: u32,
    flags: u32,
) -> u32 {
    let limit = r.limit();
    let num_segs = (r.u16(data + 6) >> 1) as usize;
    if num_segs == 0 {
        return 0;
    }
    let num_segs2 = num_segs << 1;
    let (mut min, mut max) = (0usize, num_segs);
    let mut gindex = 0u32;
    loop {
        let mut mid = (min + max) >> 1;
        let mut p = data + 14 + mid * 2;
        let mut end = r.u16(p);
        p += 2 + num_segs2;
        let mut start = r.u16(p);
        if charcode < start {
            max = mid;
        } else if charcode > end {
            min = mid + 1;
        } else {
            p += num_segs2;
            let mut delta = r.i16(p);
            p += num_segs2;
            let mut offset = r.u16(p) as usize;
            if mid >= num_segs - 1
                && start == 0xFFFF
                && end == 0xFFFF
                && offset != 0
                && p + offset + 2 > limit
            {
                delta = 1;
                offset = 0;
            }
            if flags & FLAG_OVERLAPPING != 0 {
                max = mid;
                if offset == 0xFFFF {
                    mid = max + 1;
                }
                let mut i = max;
                while i > 0 {
                    let old_p = p;
                    p = data + 14 + (i - 1) * 2;
                    let prev_end = r.u16(p);
                    if charcode > prev_end {
                        p = old_p;
                        break;
                    }
                    end = prev_end;
                    p += 2 + num_segs2;
                    start = r.u16(p);
                    p += num_segs2;
                    delta = r.i16(p);
                    p += num_segs2;
                    offset = r.u16(p) as usize;
                    if offset != 0xFFFF {
                        mid = i - 1;
                    }
                    i -= 1;
                }
                if mid == max + 1 {
                    if i != max {
                        p = data + 14 + max * 2;
                        end = r.u16(p);
                        p += 2 + num_segs2;
                        start = r.u16(p);
                        p += num_segs2;
                        delta = r.i16(p);
                        p += num_segs2;
                        offset = r.u16(p) as usize;
                    }
                    mid = max;
                    i = max + 1;
                    while i < num_segs {
                        p = data + 14 + i * 2;
                        let next_end = r.u16(p);
                        p += 2 + num_segs2;
                        let next_start = r.u16(p);
                        if charcode < next_start {
                            break;
                        }
                        end = next_end;
                        start = next_start;
                        p += num_segs2;
                        delta = r.i16(p);
                        p += num_segs2;
                        offset = r.u16(p) as usize;
                        if offset != 0xFFFF {
                            mid = i;
                        }
                        i += 1;
                    }
                    i -= 1;
                    if mid == max {
                        break;
                    }
                }
                if mid != i {
                    p = data + 14 + mid * 2;
                    end = r.u16(p);
                    p += 2 + num_segs2;
                    start = r.u16(p);
                    p += num_segs2;
                    delta = r.i16(p);
                    p += num_segs2;
                    offset = r.u16(p) as usize;
                }
            } else if offset == 0xFFFF {
                break;
            }
            let _ = end;
            if offset != 0 {
                p += offset + (charcode - start) as usize * 2;
                let g = r.u16(p);
                if g != 0 {
                    let g = ((g as i32 + delta) & 0xFFFF) as u32;
                    gindex = if g >= num_glyphs { 0 } else { g };
                }
            } else {
                gindex = ((charcode as i32 + delta) & 0xFFFF) as u32;
            }
            break;
        }
        if min >= max {
            break;
        }
    }
    gindex
}

fn char_index8(r: &Reader<'_>, table: usize, c: u32) -> u32 {
    let mut p = table + 8204;
    let mut groups = r.u32(p);
    p += 4;
    while groups > 0 {
        let start = r.u32(p);
        let end = r.u32(p + 4);
        let start_id = r.u32(p + 8);
        p += 12;
        let c = u64::from(c);
        if c < start {
            break;
        }
        if c <= end {
            if start_id > 0xFFFF_FFFF - (c - start) {
                return 0;
            }
            return (start_id + (c - start)) as u32;
        }
        groups -= 1;
    }
    0
}

fn char_index12(r: &Reader<'_>, table: usize, c: u32, sequential: bool) -> u32 {
    let num_groups = r.u32(table + 12);
    if num_groups == 0 {
        return 0;
    }
    let c = u64::from(c);
    let (mut min, mut max) = (0u64, num_groups);
    let mut gindex = 0u32;
    loop {
        let mid = (min + max) >> 1;
        let p = table + 16 + 12 * mid as usize;
        let start = r.u32(p);
        let end = r.u32(p + 4);
        if c < start {
            max = mid;
        } else if c > end {
            min = mid + 1;
        } else {
            let start_id = r.u32(p + 8);
            if sequential {
                gindex = if start_id > 0xFFFF_FFFF - (c - start) {
                    0
                } else {
                    (start_id + (c - start)) as u32
                };
            } else {
                gindex = start_id as u32;
            }
            break;
        }
        if min >= max {
            break;
        }
    }
    gindex
}

#[cfg(test)]
mod work_budget_tests {
    use super::{Reader, validate14};

    #[test]
    fn variation_ranges_are_charged_before_their_walk() {
        let mut data = vec![0; 33];
        data[0..2].copy_from_slice(&14u16.to_be_bytes());
        data[2..6].copy_from_slice(&33u32.to_be_bytes());
        data[6..10].copy_from_slice(&1u32.to_be_bytes());
        data[12] = 1;
        data[13..17].copy_from_slice(&21u32.to_be_bytes());
        data[21..25].copy_from_slice(&2u32.to_be_bytes());
        data[31] = 1;
        let reader = Reader { t: &data };
        assert!(validate14(&reader, 0, &mut 2).is_err());
        assert!(validate14(&reader, 0, &mut 3).is_ok());
    }
}
