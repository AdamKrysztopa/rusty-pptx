//! The Unicode map FreeType synthesizes from PostScript glyph names when a font has no
//! usable Unicode `cmap` (`tt_cmap_unicode_class_rec`, `ps_unicodes_init` and
//! `tt_face_get_ps_name` in 2.14.3).

use std::sync::LazyLock;

static ADOBE_GLYPH_LIST: &[u8] = include_bytes!("data/ft_adobe_glyph_list.bin");

static MAC_NAMES: LazyLock<Vec<&'static str>> =
    LazyLock::new(|| include_str!("data/mac_glyph_names.txt").lines().collect());

const VARIANT_BIT: u32 = 0x8000_0000;

/// `ft_get_adobe_glyph_index` on `name`.
fn adobe_glyph_index(name: &[u8]) -> u32 {
    let list = ADOBE_GLYPH_LIST;
    let mut chars = name.iter().copied();
    let Some(c) = chars.next() else {
        return 0;
    };
    let c = i32::from(c);
    let count = usize::from(list[1]);
    let (mut min, mut max) = (0usize, count);
    let mut p;
    loop {
        if min >= max {
            return 0;
        }
        let mid = (min + max) >> 1;
        let q = 2 + mid * 2;
        let q = (usize::from(list[q]) << 8) | usize::from(list[q + 1]);
        let c2 = i32::from(list[q] & 127);
        if c2 == c {
            p = q;
            break;
        }
        if c2 < c {
            min = mid + 1;
        } else {
            max = mid;
        }
    }
    let mut rest = chars;
    loop {
        let Some(c) = rest.next() else {
            return if list[p] & 128 == 0 && list[p + 1] & 128 != 0 {
                (u32::from(list[p + 2]) << 8) | u32::from(list[p + 3])
            } else {
                0
            };
        };
        let c = i32::from(c);
        if list[p] & 128 != 0 {
            p += 1;
            if c != i32::from(list[p] & 127) {
                return 0;
            }
            continue;
        }
        p += 1;
        let mut count = usize::from(list[p] & 127);
        if list[p] & 128 != 0 {
            p += 2;
        }
        p += 1;
        let mut found = None;
        while count > 0 {
            let offset = (usize::from(list[p]) << 8) | usize::from(list[p + 1]);
            if c == i32::from(list[offset] & 127) {
                found = Some(offset);
                break;
            }
            count -= 1;
            p += 2;
        }
        match found {
            Some(offset) => p = offset,
            None => return 0,
        }
    }
}

fn hex_digit(c: u8) -> Option<u32> {
    match c {
        b'0'..=b'9' => Some(u32::from(c - b'0')),
        b'A'..=b'F' => Some(u32::from(c - b'A') + 10),
        _ => None,
    }
}

/// `ps_unicode_value`: the code point a glyph name stands for, with the variant bit set
/// when the name has a suffix after a dot.
fn unicode_value(name: &[u8]) -> u32 {
    let at = |i: usize| name.get(i).copied().unwrap_or(0);
    if name.starts_with(b"uni") {
        let mut value = 0u32;
        let mut count = 4;
        let mut p = 3;
        while count > 0 {
            let Some(d) = hex_digit(at(p)) else {
                break;
            };
            value = (value << 4) + d;
            count -= 1;
            p += 1;
        }
        if count == 0 {
            match at(p) {
                0 => return value,
                b'.' => return value | VARIANT_BIT,
                _ => {}
            }
        }
    }
    if at(0) == b'u' {
        let mut value = 0u32;
        let mut count = 6;
        let mut p = 1;
        while count > 0 {
            let Some(d) = hex_digit(at(p)) else {
                break;
            };
            value = (value << 4) + d;
            count -= 1;
            p += 1;
        }
        if count <= 2 {
            match at(p) {
                0 => return value,
                b'.' => return value | VARIANT_BIT,
                _ => {}
            }
        }
    }
    let end = name.iter().position(|&b| b == b'.').unwrap_or(name.len());
    if end > 0 {
        let mut value = adobe_glyph_index(&name[..end]);
        if end < name.len() {
            value |= VARIANT_BIT;
        }
        value
    } else {
        0
    }
}

const EXTRA_UNICODES: [u32; 10] = [
    0x0394, 0x03A9, 0x2215, 0x00AD, 0x02C9, 0x03BC, 0x2219, 0x00A0, 0x021A, 0x021B,
];
const EXTRA_NAMES: [&[u8]; 10] = [
    b"Delta",
    b"Omega",
    b"fraction",
    b"hyphen",
    b"macron",
    b"mu",
    b"periodcentered",
    b"space",
    b"Tcommaaccent",
    b"tcommaaccent",
];

/// The glyph names of a font's `post` table, as `tt_face_get_ps_name` serves them.
struct PostNames {
    format: u32,
    max_glyphs: u32,
    indices: Vec<u16>,
    strings: Vec<Vec<u8>>,
}

impl PostNames {
    /// `load_post_names`; whatever goes wrong leaves every glyph named `.notdef`.
    fn new(post: &[u8], format: u32, max_glyphs: u32) -> Self {
        let mut out = PostNames {
            format,
            max_glyphs,
            indices: Vec::new(),
            strings: Vec::new(),
        };
        if post.len() < 34 {
            return out;
        }
        let num_glyphs = usize::from(u16::from_be_bytes([post[32], post[33]]));
        if num_glyphs as u32 > max_glyphs || num_glyphs == 0 {
            return out;
        }
        let body = &post[34..];
        if format == 0x0002_0000 {
            if num_glyphs * 2 > body.len() {
                return out;
            }
            out.indices = (0..num_glyphs)
                .map(|n| u16::from_be_bytes([body[2 * n], body[2 * n + 1]]))
                .collect();
            let top = usize::from(out.indices.iter().copied().max().unwrap_or(0));
            let count = top.saturating_sub(257);
            let data = &body[num_glyphs * 2..];
            let mut pos = 0usize;
            for i in 0..count {
                if pos >= data.len() {
                    out.strings.push(Vec::new());
                    continue;
                }
                let start = pos + 1;
                pos = start + usize::from(data[pos]);
                let raw = if i + 1 == count {
                    data.get(start..).unwrap_or(&[])
                } else {
                    let end = pos.min(data.len());
                    &data[start.min(end)..end]
                };
                let upto = raw.iter().position(|&b| b == 0).unwrap_or(raw.len());
                out.strings.push(raw[..upto].to_vec());
            }
        } else if format == 0x0002_5000 {
            if num_glyphs > body.len() || num_glyphs > 258 + 128 {
                return out;
            }
            out.indices = (0..num_glyphs)
                .map(|n| {
                    let idx = n as i32 + i32::from(body[n] as i8);
                    if (0..=257).contains(&idx) {
                        idx as u16
                    } else {
                        0
                    }
                })
                .collect();
        }
        out
    }

    fn name(&self, glyph: u32) -> Option<Vec<u8>> {
        if glyph >= self.max_glyphs {
            return None;
        }
        let mac = |i: usize| MAC_NAMES[i].as_bytes().to_vec();
        if self.format == 0x0002_0000 || self.format == 0x0002_5000 {
            return Some(match self.indices.get(glyph as usize) {
                Some(&index) if index < 258 => mac(usize::from(index)),
                Some(&index) => self.strings[usize::from(index) - 258].clone(),
                None => mac(0),
            });
        }
        if self.format == 0x0001_0000 && self.max_glyphs == 258 {
            return Some(mac(glyph as usize));
        }
        Some(mac(0))
    }
}

/// `PS_Unicodes`: glyphs by the code point their names stand for.
pub struct NameMap {
    maps: Vec<(u32, u32)>,
}

impl NameMap {
    /// `ps_unicodes_init` for `num_glyphs` glyphs named by `post`; `None` where no
    /// glyph has a name that stands for a code point.
    pub fn build(post: &[u8], format: u32, max_glyphs: u32, num_glyphs: u32) -> Option<NameMap> {
        let names = PostNames::new(post, format, max_glyphs);
        NameMap::from_names(num_glyphs, |glyph| names.name(glyph))
    }

    /// `ps_unicodes_init` with `name` giving the glyph names.
    pub fn from_names(num_glyphs: u32, name: impl Fn(u32) -> Option<Vec<u8>>) -> Option<NameMap> {
        let mut states = [0u8; 10];
        let mut extra_glyphs = [0u32; 10];
        let mut maps: Vec<(u32, u32)> = Vec::new();
        for n in 0..num_glyphs {
            let Some(name) = name(n) else {
                continue;
            };
            if name.is_empty() {
                continue;
            }
            if let Some(i) = EXTRA_NAMES.iter().position(|e| *e == name.as_slice())
                && states[i] == 0
            {
                states[i] = 1;
                extra_glyphs[i] = n;
            }
            let uni = unicode_value(&name);
            if uni & !VARIANT_BIT != 0 {
                if let Some(i) = EXTRA_UNICODES.iter().position(|&u| u == uni) {
                    states[i] = 2;
                }
                maps.push((uni, n));
            }
        }
        for i in 0..10 {
            if states[i] == 1 {
                maps.push((EXTRA_UNICODES[i], extra_glyphs[i]));
            }
        }
        if maps.is_empty() {
            return None;
        }
        maps.sort_by_key(|&(unicode, _)| (unicode & !VARIANT_BIT, unicode));
        Some(NameMap { maps })
    }

    /// `ps_unicodes_char_index`.
    pub fn char_index(&self, unicode: u32) -> u32 {
        let (mut min, mut max) = (0i64, self.maps.len() as i64);
        let mut mid = min + ((max - min) >> 1);
        let mut result = None;
        while min < max {
            let (uni, glyph) = self.maps[mid as usize];
            if uni == unicode {
                result = Some(glyph);
                break;
            }
            let base = uni & !VARIANT_BIT;
            if base == unicode {
                result = Some(glyph);
            }
            if base < unicode {
                min = mid + 1;
            } else {
                max = mid;
            }
            mid += i64::from(unicode.wrapping_sub(base));
            if mid >= max || mid < min {
                mid = min + ((max - min) >> 1);
            }
        }
        result.unwrap_or(0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn glyph_names_stand_for_code_points() {
        assert_eq!(MAC_NAMES.len(), 258);
        assert_eq!(unicode_value(b"A"), 0x41);
        assert_eq!(unicode_value(b"Adieresis"), 0xC4);
        assert_eq!(unicode_value(b"uni20AC"), 0x20AC);
        assert_eq!(unicode_value(b"u1F600"), 0x1F600);
        assert_eq!(unicode_value(b"A.swash"), 0x41 | VARIANT_BIT);
        assert_eq!(unicode_value(b"uni20ac"), 0);
        assert_eq!(unicode_value(b".notdef"), 0);
        assert_eq!(unicode_value(b"nosuchglyph"), 0);
    }

    #[test]
    fn variants_sort_after_their_base_glyph() {
        let map = NameMap {
            maps: vec![(0x41, 5), (0x41 | VARIANT_BIT, 9), (0x42, 6)],
        };
        assert_eq!(map.char_index(0x41), 5);
        assert_eq!(map.char_index(0x42), 6);
        assert_eq!(map.char_index(0x43), 0);
    }
}
