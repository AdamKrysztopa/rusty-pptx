//! Vertical adjustment of diacritics, as the Latin hinter of FreeType 2.14 does it.
//!
//! The code follows `aflatin.c` and `afadjust.c` of FreeType 2.14.3 function for
//! function: tilde accents are stretched, accents are pushed away from their base
//! glyph at small sizes, and the blue zones that attached accents would disturb
//! are ignored.

use super::super::{
    metrics::{fixed_mul, ScaledBlue},
    outline::Outline,
    topo::Axis,
    topo::TopoFlags,
};
use alloc::vec::Vec;
use raw::tables::glyf::PointMarker;
use raw::types::GlyphId;

include!("../../../../generated/generated_autohint_adjust.rs");

pub(crate) const ADJUST_UP: u16 = 0x01;
pub(crate) const ADJUST_DOWN: u16 = 0x02;
pub(crate) const ADJUST_UP2: u16 = 0x04;
pub(crate) const ADJUST_DOWN2: u16 = 0x08;
pub(crate) const ADJUST_TILDE_TOP: u16 = 0x10;
pub(crate) const ADJUST_TILDE_BOTTOM: u16 = 0x20;
pub(crate) const ADJUST_TILDE_TOP2: u16 = 0x40;
pub(crate) const ADJUST_TILDE_BOTTOM2: u16 = 0x80;
pub(crate) const IGNORE_CAPITAL_TOP: u16 = 0x100;
pub(crate) const IGNORE_CAPITAL_BOTTOM: u16 = 0x200;
pub(crate) const IGNORE_SMALL_TOP: u16 = 0x400;
pub(crate) const IGNORE_SMALL_BOTTOM: u16 = 0x800;
pub(crate) const ADJUST_NO_HEIGHT_CHECK: u16 = 0x1000;

/// The adjustment flags of a code point: `af_adjustment_database_lookup`, a binary
/// search that relies on the order of the table as FreeType keeps it.
pub(crate) fn adjustment_flags(codepoint: u32) -> u16 {
    let (mut low, mut high) = (0isize, ADJUSTMENT_DATABASE.len() as isize - 1);
    while high >= low {
        let mid = (low + high) / 2;
        let (mid_codepoint, flags) = ADJUSTMENT_DATABASE[mid as usize];
        if mid_codepoint < codepoint {
            low = mid + 1;
        } else if mid_codepoint > codepoint {
            high = mid - 1;
        } else {
            return flags;
        }
    }
    0
}

/// `af_reverse_character_map_new`, cmap part: the glyph of each code point of the
/// adjustment database, as the Unicode character map gives it. A glyph reached by
/// several code points keeps the last one. The HarfBuzz part of FreeType's function
/// (afadjust.c:1356-1460), which also maps glyphs that single and alternate GSUB
/// substitutions make of those glyphs, is not ported; it only reaches glyphs without a
/// database code point of their own.
#[derive(Clone, Debug, Default)]
pub(crate) struct ReverseCharmap {
    codepoints: alloc::collections::BTreeMap<u32, u32>,
}

impl ReverseCharmap {
    pub fn new(map: impl Fn(u32) -> Option<GlyphId>) -> Self {
        let mut codepoints = alloc::collections::BTreeMap::new();
        for &(codepoint, _) in ADJUSTMENT_DATABASE {
            if let Some(glyph) = map(codepoint) {
                if glyph.to_u32() != 0 {
                    codepoints.insert(glyph.to_u32(), codepoint);
                }
            }
        }
        Self { codepoints }
    }

    /// The adjustment flags of `glyph`, zero when it has none.
    pub fn flags(&self, glyph: GlyphId) -> u16 {
        self.codepoints
            .get(&glyph.to_u32())
            .map(|&codepoint| adjustment_flags(codepoint))
            .unwrap_or(0)
    }
}

/// The lowest and highest hinted `y` of each contour, `(i64::MAX, i64::MIN)` for a
/// contour of at most two points.
#[derive(Default)]
pub(crate) struct Extrema {
    min: Vec<i64>,
    max: Vec<i64>,
}

impl Extrema {
    /// `af_compute_vertical_extrema`.
    pub fn compute(outline: &Outline) -> Self {
        let mut extrema = Self::default();
        for contour in &outline.contours {
            let (mut min_y, mut max_y) = (i64::MAX, i64::MIN);
            if contour.range().len() > 2 {
                for point in &outline.points[contour.range()] {
                    min_y = min_y.min(i64::from(point.y));
                    max_y = max_y.max(i64::from(point.y));
                }
            }
            extrema.min.push(min_y);
            extrema.max.push(max_y);
        }
        extrema
    }

    fn len(&self) -> usize {
        self.min.len()
    }

    /// `af_find_highest_contour`.
    fn highest(&self) -> usize {
        let (mut best, mut best_min, mut best_max) = (0, i64::MAX, i64::MIN);
        for i in 0..self.len() {
            let (min_y, max_y) = (self.min[i], self.max[i]);
            if max_y > best_max || (max_y == best_max && min_y > best_min) {
                best_min = min_y;
                best_max = max_y;
                best = i;
            }
        }
        best
    }

    /// `af_find_second_highest_contour`.
    fn second_highest(&self) -> usize {
        if self.len() < 3 {
            return 0;
        }
        let highest = self.highest();
        let highest_min = self.min[highest];
        let (mut best, mut best_max) = (0, i64::MIN);
        for i in 0..self.len() {
            if i != highest && self.max[i] > best_max && self.min[i] < highest_min {
                best_max = self.max[i];
                best = i;
            }
        }
        best
    }

    /// `af_find_lowest_contour`.
    fn lowest(&self) -> usize {
        let (mut best, mut best_min, mut best_max) = (0, i64::MAX, i64::MIN);
        for i in 0..self.len() {
            let (min_y, max_y) = (self.min[i], self.max[i]);
            if min_y < best_min || (min_y == best_min && max_y < best_max) {
                best_min = min_y;
                best_max = max_y;
                best = i;
            }
        }
        best
    }

    /// `af_find_second_lowest_contour`.
    fn second_lowest(&self) -> usize {
        if self.len() < 3 {
            return 0;
        }
        let lowest = self.lowest();
        let lowest_max = self.max[lowest];
        let (mut best, mut best_min) = (0, i64::MAX);
        for i in 0..self.len() {
            if i != lowest && self.min[i] < best_min && self.max[i] > lowest_max {
                best_min = self.min[i];
                best = i;
            }
        }
        best
    }
}

fn pix_round(v: i64) -> i64 {
    (v + 32) & !63
}

/// `af_move_contour_vertically`.
fn move_contour(outline: &mut Outline, contour: usize, movement: i64) {
    let range = outline.contours[contour].range();
    for point in &mut outline.points[range] {
        point.y = point.y.wrapping_add(movement as i32);
    }
}

/// `af_move_contours_up`.
fn move_contours_up(outline: &mut Outline, extrema: &Extrema, limit: i64, delta: i64) {
    for contour in 0..extrema.len() {
        let (min_y, max_y) = (extrema.min[contour], extrema.max[contour]);
        if min_y < max_y && min_y > limit {
            move_contour(outline, contour, delta);
        }
    }
}

/// `af_move_contours_down`.
fn move_contours_down(outline: &mut Outline, extrema: &Extrema, limit: i64, delta: i64) {
    for contour in 0..extrema.len() {
        let (min_y, max_y) = (extrema.min[contour], extrema.max[contour]);
        if min_y < max_y && max_y < limit {
            move_contour(outline, contour, -delta);
        }
    }
}

/// `af_touch_contour`.
fn touch_contour(outline: &mut Outline, contour: usize) {
    let range = outline.contours[contour].range();
    for point in &mut outline.points[range] {
        point.ignore = true;
        if point.is_on_curve() {
            point.flags.set_marker(PointMarker::TOUCHED_Y);
        }
    }
}

/// `af_touch_top_contours`.
fn touch_top_contours(outline: &mut Outline, extrema: &Extrema, limit_contour: usize) {
    let limit = extrema.min[limit_contour];
    for contour in 0..extrema.len() {
        let (min_y, max_y) = (extrema.min[contour], extrema.max[contour]);
        if min_y < max_y && min_y >= limit {
            touch_contour(outline, contour);
        }
    }
}

/// `af_touch_bottom_contours`.
fn touch_bottom_contours(outline: &mut Outline, extrema: &Extrema, limit_contour: usize) {
    let limit = extrema.min[limit_contour];
    for contour in 0..extrema.len() {
        let (min_y, max_y) = (extrema.min[contour], extrema.max[contour]);
        if min_y < max_y && max_y <= limit {
            touch_contour(outline, contour);
        }
    }
}

/// The smallest distance between a wiggle of a tilde and the extreme value on its
/// side, over the wiggles that are round extrema and not too near an extremum.
fn tilde_measurement(outline: &Outline, contour: usize, min_y: i64, max_y: i64) -> i64 {
    let range = outline.contours[contour].range();
    let points = &outline.points[..];
    let extremum_threshold = (max_y - min_y) / 8;
    let mut measurement: Option<i64> = None;
    for index in range.clone() {
        let point = &points[index];
        let (prev, next) = (&points[point.prev()], &points[point.next()]);
        let y = i64::from(point.y);
        if !point.is_on_curve()
            || prev.y != point.y
            || next.y != point.y
            || y == min_y
            || y == max_y
            || prev.is_on_curve()
            || next.is_on_curve()
        {
            continue;
        }
        let (mut prev_on, mut next_on) = (point.prev(), point.next());
        let mut guard = 0;
        while !points[prev_on].is_on_curve() && guard <= range.len() {
            prev_on = points[prev_on].prev();
            guard += 1;
        }
        guard = 0;
        while !points[next_on].is_on_curve() && guard <= range.len() {
            next_on = points[next_on].next();
            guard += 1;
        }
        let (prev_y, next_y) = (i64::from(points[prev_on].y), i64::from(points[next_on].y));
        let value = if next_y > y && prev_y > y {
            y - min_y
        } else if next_y < y && prev_y < y {
            max_y - y
        } else {
            continue;
        };
        if value < extremum_threshold {
            continue;
        }
        if measurement.is_none_or(|best| value < best) {
            measurement = Some(value);
        }
    }
    measurement.unwrap_or(0)
}

/// `af_latin_stretch_top_tilde`: the height the tilde gained.
fn stretch_top_tilde(outline: &mut Outline, extrema: &Extrema, tilde: usize) -> i64 {
    let (min_y, max_y) = (extrema.min[tilde], extrema.max[tilde]);
    // FreeType only tests for equality. A contour of at most two points has no extrema
    // (`min_y > max_y`) and C goes on with the wrapped difference of its sentinels, which
    // nothing can follow here: this stops instead.
    if min_y >= max_y {
        return 0;
    }
    let height = max_y - min_y;
    let min_measurement = tilde_measurement(outline, tilde, min_y, max_y);
    touch_top_contours(outline, extrema, tilde);
    let target_height = min_measurement + 64;
    if height >= target_height {
        return 0;
    }
    let range = outline.contours[tilde].range();
    for point in &mut outline.points[range] {
        point.y = ((i64::from(point.y) - min_y) * target_height / height + min_y) as i32;
    }
    target_height - height
}

/// `af_latin_stretch_bottom_tilde`.
fn stretch_bottom_tilde(outline: &mut Outline, extrema: &Extrema, tilde: usize) -> i64 {
    let (min_y, max_y) = (extrema.min[tilde], extrema.max[tilde]);
    // FreeType only tests for equality. A contour of at most two points has no extrema
    // (`min_y > max_y`) and C goes on with the wrapped difference of its sentinels, which
    // nothing can follow here: this stops instead.
    if min_y >= max_y {
        return 0;
    }
    let height = max_y - min_y;
    let min_measurement = tilde_measurement(outline, tilde, min_y, max_y);
    touch_bottom_contours(outline, extrema, tilde);
    let target_height = min_measurement + 64;
    if height >= target_height {
        return 0;
    }
    let range = outline.contours[tilde].range();
    for point in &mut outline.points[range] {
        point.y = ((i64::from(point.y) - max_y) * target_height / height + max_y) as i32;
    }
    target_height - height
}

fn contour_span(outline: &Outline, contour: usize) -> (i64, i64) {
    let range = outline.contours[contour].range();
    let mut min_y = i64::from(outline.points[range.start].y);
    let mut max_y = min_y;
    for point in &outline.points[range] {
        min_y = min_y.min(i64::from(point.y));
        max_y = max_y.max(i64::from(point.y));
    }
    (min_y, max_y)
}

/// `af_latin_align_top_tilde`: the shift.
fn align_top_tilde(outline: &mut Outline, tilde: usize) -> i64 {
    let (min_y, max_y) = contour_span(outline, tilde);
    let mut delta = pix_round(min_y) - min_y;
    let height = max_y - min_y;
    if height < 64 * 3 {
        delta += (pix_round(height) - height) / 2;
    }
    move_contour(outline, tilde, delta);
    delta
}

/// `af_latin_align_bottom_tilde`.
fn align_bottom_tilde(outline: &mut Outline, tilde: usize) -> i64 {
    let (min_y, max_y) = contour_span(outline, tilde);
    let mut delta = pix_round(max_y) - max_y;
    let height = max_y - min_y;
    if height < 64 * 3 {
        delta -= (pix_round(height) - height) / 2;
    }
    move_contour(outline, tilde, delta);
    delta
}

/// The base glyph blues the diacritics code measures against:
/// `af_latin_get_base_glyph_blues`.
#[derive(Copy, Clone, Default)]
pub(crate) struct BaseBlues<'a> {
    top: Option<&'a ScaledBlue>,
    bottom: Option<&'a ScaledBlue>,
}

impl<'a> BaseBlues<'a> {
    pub fn new(blues: &'a [ScaledBlue], is_capital: bool) -> Self {
        use super::super::metrics::BlueZones;
        let top_zone = if is_capital {
            BlueZones::TOP
        } else {
            BlueZones::ADJUSTMENT
        };
        let bottom_zone = if is_capital {
            BlueZones::CAPITAL_BOTTOM
        } else {
            BlueZones::SMALL_BOTTOM
        };
        let find = |zone: BlueZones| {
            blues
                .iter()
                .find(|blue| blue.is_active && blue.zones.contains(zone))
        };
        Self {
            top: find(top_zone),
            bottom: find(bottom_zone),
        }
    }

    fn both(&self) -> Option<(&'a ScaledBlue, &'a ScaledBlue)> {
        self.top.zip(self.bottom)
    }

    /// The accent height limit for `do_height_check`: two thirds of the lowercase
    /// zone height, or half of the uppercase one.
    pub fn height(&self) -> i64 {
        let (top, bottom) = self.both().unwrap();
        i64::from(top.overshoot.scaled) - i64::from(bottom.overshoot.scaled)
    }
}

/// What the vertical block of `af_latin_hints_apply` decides about one glyph before the
/// edges are found.
#[derive(Copy, Clone, Default)]
pub(crate) struct Plan {
    pub flags: u16,
}

impl Plan {
    pub fn is_tilde(self) -> bool {
        self.flags
            & (ADJUST_TILDE_TOP | ADJUST_TILDE_BOTTOM | ADJUST_TILDE_TOP2 | ADJUST_TILDE_BOTTOM2)
            != 0
    }

    /// The tilde steps that run before the vertical edges are detected. They read
    /// the extrema of the outline as it is then and keep them for the whole glyph.
    pub fn stretch_tildes(self, outline: &mut Outline) -> Extrema {
        let extrema = Extrema::compute(outline);
        if self.flags & ADJUST_TILDE_TOP2 != 0 {
            let tilde = extrema.second_highest();
            let mut offset = stretch_top_tilde(outline, &extrema, tilde);
            offset += align_top_tilde(outline, tilde);
            move_contours_up(outline, &extrema, extrema.min[tilde], offset);
        }
        if self.flags & ADJUST_TILDE_BOTTOM2 != 0 {
            let tilde = extrema.second_lowest();
            let mut offset = stretch_bottom_tilde(outline, &extrema, tilde);
            offset -= align_bottom_tilde(outline, tilde);
            move_contours_down(outline, &extrema, extrema.max[tilde], offset);
        }
        if self.flags & ADJUST_TILDE_TOP != 0 {
            let tilde = extrema.highest();
            stretch_top_tilde(outline, &extrema, tilde);
            align_top_tilde(outline, tilde);
        }
        if self.flags & ADJUST_TILDE_BOTTOM != 0 {
            let tilde = extrema.lowest();
            stretch_bottom_tilde(outline, &extrema, tilde);
            align_bottom_tilde(outline, tilde);
        }
        extrema
    }

    /// The limit on the height of an accent, from the base glyph blues.
    pub fn accent_height_limit(
        self,
        capital: &BaseBlues<'_>,
        small: &BaseBlues<'_>,
        units_per_em: i32,
        y_scale: i32,
    ) -> i64 {
        if self.flags & ADJUST_NO_HEIGHT_CHECK != 0 {
            return 0;
        }
        if small.both().is_some() {
            2 * small.height() / 3
        } else if capital.both().is_some() {
            capital.height() / 2
        } else {
            i64::from(fixed_mul(units_per_em * 4 / 10, y_scale))
        }
    }

    /// `af_latin_ignore_top` and `af_latin_ignore_bottom` for the glyph's flags: the
    /// edges that must not align to a blue zone.
    pub fn ignore_blues(self, axis: &mut Axis, capital: &BaseBlues<'_>, small: &BaseBlues<'_>) {
        if let Some((top, bottom)) = capital.both() {
            if self.flags & IGNORE_CAPITAL_TOP != 0 {
                ignore_top(axis, top, bottom);
            }
            if self.flags & IGNORE_CAPITAL_BOTTOM != 0 {
                ignore_bottom(axis, top, bottom);
            }
        }
        if let Some((top, bottom)) = small.both() {
            if self.flags & IGNORE_SMALL_TOP != 0 {
                ignore_top(axis, top, bottom);
            }
            if self.flags & IGNORE_SMALL_BOTTOM != 0 {
                ignore_bottom(axis, top, bottom);
            }
        }
    }
}

fn ignore_top(axis: &mut Axis, top: &ScaledBlue, bottom: &ScaledBlue) {
    let height = i64::from(top.overshoot.scaled) - i64::from(bottom.overshoot.scaled);
    let limit = i64::from(top.overshoot.scaled) + height / 7 + 16;
    for edge in &mut axis.edges {
        if i64::from(edge.pos) > limit {
            edge.flags |= TopoFlags::NO_BLUE;
        }
    }
}

fn ignore_bottom(axis: &mut Axis, top: &ScaledBlue, bottom: &ScaledBlue) {
    let height = i64::from(top.overshoot.scaled) - i64::from(bottom.overshoot.scaled);
    let limit = i64::from(bottom.overshoot.scaled) - height / 7 - 16;
    for edge in &mut axis.edges {
        if i64::from(edge.pos) < limit {
            edge.flags |= TopoFlags::NO_BLUE;
        }
    }
}

/// `af_check_contour_horizontal_overlap`.
fn horizontal_overlap(outline: &Outline, contour_index: usize) -> bool {
    let (mut contour_max, mut contour_min) = (i64::MIN, i64::MAX);
    let (mut others_max, mut others_min) = (i64::MIN, i64::MAX);
    for (index, contour) in outline.contours.iter().enumerate() {
        if contour.range().len() <= 2 {
            continue;
        }
        for point in &outline.points[contour.range()] {
            let x = i64::from(point.x);
            if index == contour_index {
                contour_min = contour_min.min(x);
                contour_max = contour_max.max(x);
            } else {
                others_min = others_min.min(x);
                others_max = others_max.max(x);
            }
        }
    }
    (others_min <= contour_max && contour_max <= others_max)
        || (others_min <= contour_min && contour_min <= others_max)
        || (contour_max >= others_max && contour_min <= others_min)
}

/// `af_glyph_hints_apply_vertical_separation_adjustments`, run after the vertical
/// dimension is fitted.
pub(crate) fn apply_vertical_separation(
    outline: &mut Outline,
    flags: u16,
    accent_height_limit: i64,
) {
    let adjust_top = flags & ADJUST_UP != 0;
    let adjust_below_top = flags & ADJUST_UP2 != 0;
    let adjust_bottom = flags & ADJUST_DOWN != 0;
    let adjust_above_bottom = flags & ADJUST_DOWN2 != 0;
    let contours = outline.contours.len();
    let extrema = if ((adjust_top || adjust_bottom) && contours >= 2)
        || ((adjust_below_top || adjust_above_bottom) && contours >= 3)
    {
        Extrema::compute(outline)
    } else {
        Extrema::default()
    };

    if (adjust_top && contours >= 2) || (adjust_below_top && contours >= 3) {
        let high = if adjust_below_top {
            extrema.second_highest()
        } else {
            extrema.highest()
        };
        if !horizontal_overlap(outline, high) {
            return;
        }
        let (high_min, high_max) = (extrema.min[high], extrema.max[high]);
        // With only contours of at most two points C works with wrapped 64-bit sentinels and
        // changes nothing; 32-bit points cannot follow that arithmetic, so stop here.
        if high_min > high_max {
            return;
        }
        let high_height = high_max - high_min;
        if high_height > accent_height_limit {
            return;
        }
        let mut min_distance = 64;
        for contour in 0..contours {
            if contour == high {
                continue;
            }
            let (min_y, max_y) = (extrema.min[contour], extrema.max[contour]);
            let distance = high_min.wrapping_sub(max_y);
            if distance < 64 && distance < min_distance && min_y < high_min {
                min_distance = distance;
            }
        }
        let adjustment = 64 - min_distance;
        let is_top_tilde = flags & ADJUST_TILDE_TOP != 0;
        let is_below_top_tilde = flags & ADJUST_TILDE_TOP2 != 0;
        let mut centering = 0;
        if is_top_tilde || is_below_top_tilde {
            let tilde = if adjust_top {
                high
            } else if is_below_top_tilde {
                high
            } else {
                extrema.highest()
            };
            let tilde_height = extrema.max[tilde] - extrema.min[tilde];
            let mut pos = high_min + adjustment;
            if adjust_below_top && is_top_tilde {
                pos += high_height;
            }
            if pos % 64 == 0 && tilde_height < 3 * 64 {
                centering = (pix_round(tilde_height) - tilde_height) / 2;
            }
        }
        let calculated = if (adjust_top && is_top_tilde) || (adjust_below_top && is_below_top_tilde)
        {
            adjustment + centering
        } else {
            adjustment
        };
        if calculated != 0 && calculated >= -2 && (calculated <= 66 || adjustment <= 66) {
            let min_y_limit = high_min - high_height / 8;
            move_contours_up(outline, &extrema, min_y_limit, adjustment);
            if adjust_below_top && is_top_tilde {
                move_contours_up(outline, &extrema, min_y_limit + high_height, centering);
            }
        }
    }

    if (adjust_bottom && contours >= 2) || (adjust_above_bottom && contours >= 3) {
        let low = if adjust_above_bottom {
            extrema.second_lowest()
        } else {
            extrema.lowest()
        };
        if !horizontal_overlap(outline, low) {
            return;
        }
        let (low_min, low_max) = (extrema.min[low], extrema.max[low]);
        // As for the high contour above.
        if low_min > low_max {
            return;
        }
        let low_height = low_max - low_min;
        if low_height > accent_height_limit {
            return;
        }
        let mut min_distance = 64;
        for contour in 0..contours {
            if contour == low {
                continue;
            }
            let (min_y, max_y) = (extrema.min[contour], extrema.max[contour]);
            let distance = min_y.wrapping_sub(low_max);
            if distance < 64 && distance < min_distance && max_y > low_max {
                min_distance = distance;
            }
        }
        let adjustment = 64 - min_distance;
        let is_bottom_tilde = flags & ADJUST_TILDE_BOTTOM != 0;
        let is_above_bottom_tilde = flags & ADJUST_TILDE_BOTTOM2 != 0;
        let mut centering = 0;
        if is_bottom_tilde || is_above_bottom_tilde {
            let tilde = if adjust_bottom {
                low
            } else if is_above_bottom_tilde {
                low
            } else {
                extrema.lowest()
            };
            let tilde_height = extrema.max[tilde] - extrema.min[tilde];
            let mut pos = low_max - adjustment;
            if adjust_above_bottom && is_bottom_tilde {
                pos -= low_height;
            }
            if pos % 64 == 0 && tilde_height < 3 * 64 {
                centering = (pix_round(tilde_height) - tilde_height) / 2;
            }
        }
        let calculated = if (adjust_bottom && is_bottom_tilde)
            || (adjust_above_bottom && is_above_bottom_tilde)
        {
            adjustment + centering
        } else {
            adjustment
        };
        if calculated != 0 && calculated >= -2 && (calculated <= 66 || adjustment <= 66) {
            let max_y_limit = low_max + low_height / 8;
            move_contours_down(outline, &extrema, max_y_limit, adjustment);
            if adjust_above_bottom && is_bottom_tilde {
                move_contours_down(outline, &extrema, max_y_limit - low_height, centering);
            }
        }
    }
}
