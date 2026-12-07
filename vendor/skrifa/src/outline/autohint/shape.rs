//! Shaping support for autohinting.

use super::{
    context::AutohintContext,
    style::{GlyphStyle, StyleClass},
};
use crate::GlyphId;
use alloc::{boxed::Box, collections::BTreeSet, vec::Vec};
use core::ops::Range;
use raw::{
    tables::{
        gpos::{Gpos, PairPos, PositionLookupList, PositionSubtables, SinglePos},
        gsub::{
            ChainedSequenceContext, Gsub, SequenceContext, SingleSubst, SubstitutionLookupList,
            SubstitutionSubtables,
        },
        layout::{store_deltas, ScriptTags},
        varc::CoverageTable,
    },
    types::{F2Dot14, Tag},
};
use smallvec::SmallVec;

// To prevent infinite recursion in contextual lookups. Matches HB
// <https://github.com/harfbuzz/harfbuzz/blob/c7ef6a2ed58ae8ec108ee0962bef46f42c73a60c/src/hb-limits.hh#L53>
const MAX_NESTING_DEPTH: usize = 64;

// Bounds the substitution records scanned and lookups gathered across all
// feature variation records, which can share one substitution table.
const MAX_FEATURE_VARIATION_WORK: usize = 1 << 16;

/// Determines the fidelity with which we apply shaping in the
/// autohinter.
///
/// Shaping only affects glyph style classification and the glyphs that
/// are chosen for metrics computations. We keep the `Nominal` mode around
/// to enable validation of internal algorithms against a configuration that
/// is known to match FreeType. The `BestEffort` mode should always be
/// used for actual rendering.
#[derive(Copy, Clone, PartialEq, Eq, Debug)]
pub(crate) enum ShaperMode {
    /// Characters are mapped to nominal glyph identifiers and layout tables
    /// are not used for style coverage.
    ///
    /// This matches FreeType when HarfBuzz support is not enabled.
    Nominal,
    /// Simple substitutions are applied according to script rules and layout
    /// tables are used to extend style coverage beyond the character map.
    #[allow(unused)]
    BestEffort,
}

#[derive(Copy, Clone, Default, Debug)]
pub(crate) struct ShapedGlyph {
    pub id: GlyphId,
    /// This may be used for computing vertical alignment zones, particularly
    /// for glyphs like super/subscripts which might have adjustments in GPOS.
    ///
    /// Note that we don't do the same in the horizontal direction which
    /// means that we don't care about the x-offset.
    pub y_offset: i32,
}

/// Arbitrarily chosen to cover our max input size plus some extra to account
/// for expansion from multiple substitution tables.
const SHAPED_CLUSTER_INLINE_SIZE: usize = 16;

/// Container for storing the result of shaping a cluster.
///
/// Some of our input "characters" for metrics computations are actually
/// multi-character [grapheme clusters](https://www.unicode.org/reports/tr29/#Grapheme_Cluster_Boundaries)
/// that may expand to multiple glyphs.
pub(crate) type ShapedCluster = SmallVec<[ShapedGlyph; SHAPED_CLUSTER_INLINE_SIZE]>;

#[derive(Copy, Clone, PartialEq, Eq, Debug)]
pub(crate) enum ShaperCoverageKind {
    /// Shaper coverage that traverses a specific script.
    Script,
    /// Shaper coverage that also includes the `Dflt` script.
    ///
    /// This is used as a catch all after all styles are processed.
    Default,
}

/// Maps characters to glyphs and handles extended style coverage beyond
/// glyphs that are available in the character map.
///
/// Roughly covers the functionality in <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c>.
pub(crate) struct Shaper<'a> {
    context: &'a dyn AutohintContext,
    #[allow(unused)]
    mode: ShaperMode,
    gsub: Option<Gsub<'a>>,
    gpos: Option<Gpos<'a>>,
    coords: &'a [F2Dot14],
    aat: bool,
    #[cfg(feature = "autohint_shaping")]
    harfbuzz: ShapingCell<'a>,
}

/// The face the shaper reads, `None` for one it cannot, made when the first cluster is shaped.
#[cfg(feature = "autohint_shaping")]
#[derive(Default)]
pub(crate) struct ShapingFont(once_cell::race::OnceBox<Option<harfrust::font::Font>>);

#[cfg(feature = "autohint_shaping")]
impl core::fmt::Debug for ShapingFont {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str("ShapingFont")
    }
}

/// A shaper's own face, or the one its glyph styles keep.
#[cfg(feature = "autohint_shaping")]
enum ShapingCell<'a> {
    Own(ShapingFont),
    Shared(&'a ShapingFont),
}

/// One mark of each script whose blue strings hold marks.
#[cfg(feature = "autohint_shaping")]
const BLUE_MARKS: [u32; 12] = [
    0x093f, 0x09bf, 0x0a3f, 0x0abf, 0x0cbe, 0x0d4d, 0x0dd4, 0x102b, 0x17b6, 0xa8ba, 0xa92c,
    0x1_1133,
];

/// The tables HarfBuzz shapes with. A face without positioning that has marks of a blue string
/// also gets its outlines, from whose extents HarfBuzz then places them.
#[cfg(feature = "autohint_shaping")]
fn shaping_font(context: &dyn AutohintContext, aat: bool) -> Option<harfrust::font::Font> {
    use alloc::sync::Arc;
    use read_fonts::model::Blob;

    const ALWAYS: &[&[u8; 4]] = &[
        b"head", b"maxp", b"cmap", b"hhea", b"hmtx", b"vhea", b"vmtx", b"VORG", b"OS/2", b"post",
        b"GDEF", b"GSUB", b"GPOS", b"BASE", b"kern", b"kerx", b"ankr", b"feat", b"trak", b"fvar",
        b"avar", b"HVAR", b"VVAR", b"MVAR",
    ];
    const SUBSTITUTIONS: &[&[u8; 4]] = &[b"morx", b"mort"];
    const OUTLINES: &[&[u8; 4]] = &[b"glyf", b"loca", b"CFF ", b"CFF2", b"gvar"];

    // A face the shaper finds no table in still shapes: every character to glyph 0.
    if !context.shapes_tables() {
        return None;
    }
    // Copied only where they can matter: a large face without these marks costs nothing.
    let outlines = context.shaping_table(Tag::new(b"GPOS")).is_none()
        && BLUE_MARKS.iter().any(|&mark| context.map(mark).is_some());
    let tables: Vec<(Tag, Blob)> = ALWAYS
        .iter()
        .chain(SUBSTITUTIONS.iter().filter(|_| aat))
        .chain(OUTLINES.iter().filter(|_| outlines))
        .filter_map(|tag| {
            let tag = Tag::new(tag);
            let data = context.shaping_table(tag)?;
            Some((tag, Blob::from(data.to_vec())))
        })
        .collect();
    let lookup: Arc<dyn Fn(Tag) -> Option<Blob> + Send + Sync> = Arc::new(move |tag| {
        tables
            .iter()
            .find(|(have, _)| *have == tag)
            .map(|(_, data)| data.clone())
    });
    harfrust::font::Font::new(lookup, 0)
}

impl<'a> Shaper<'a> {
    pub fn new(context: &'a dyn AutohintContext, mode: ShaperMode) -> Self {
        let gsub = (mode != ShaperMode::Nominal)
            .then(|| context.gsub())
            .flatten();
        let gpos = (mode != ShaperMode::Nominal)
            .then(|| context.gpos())
            .flatten();
        let aat = context.has_aat_substitution();
        Self {
            context,
            mode,
            gsub,
            gpos,
            coords: context.coords(),
            aat,
            #[cfg(feature = "autohint_shaping")]
            harfbuzz: ShapingCell::Own(ShapingFont::default()),
        }
    }

    /// Keeps the face the shaper reads in `cache`.
    #[cfg(feature = "autohint_shaping")]
    pub fn with_shaping_cache(mut self, cache: &'a ShapingFont) -> Self {
        self.harfbuzz = ShapingCell::Shared(cache);
        self
    }

    #[cfg(feature = "autohint_shaping")]
    fn harfbuzz(&self) -> Option<&harfrust::font::Font> {
        if self.mode != ShaperMode::BestEffort {
            return None;
        }
        let cell = match &self.harfbuzz {
            ShapingCell::Own(cell) => cell,
            ShapingCell::Shared(cell) => cell,
        };
        cell.0
            .get_or_init(|| Box::new(shaping_font(self.context, self.aat)))
            .as_ref()
    }

    fn lookup_indices(&self, feature_ix: u16, all_locations: bool) -> Option<Vec<u16>> {
        let gsub = self.gsub.as_ref()?;
        let feature = gsub.feature_list().ok()?.get(feature_ix).ok()?.element;
        let mut lookups: Vec<_> = feature
            .lookup_list_indices()
            .iter()
            .map(|ix| ix.get())
            .collect();
        let Some(variations) = gsub.feature_variations().transpose().ok().flatten() else {
            sort_and_dedup(&mut lookups);
            return Some(lookups);
        };
        let store = self
            .context
            .gdef()
            .and_then(|gdef| gdef.item_var_store().transpose().ok().flatten());
        let delta = store_deltas(store.as_ref(), self.coords);
        let selected = (!all_locations)
            .then(|| variations.index_for_coords_with_delta(self.coords, delta))
            .flatten();
        let mut budget = MAX_FEATURE_VARIATION_WORK;
        for (index, record) in variations.feature_variation_records().iter().enumerate() {
            if !all_locations && selected != Some(index as u32) {
                continue;
            }
            let Some(Ok(substitution)) =
                record.feature_table_substitution(variations.offset_data())
            else {
                continue;
            };
            let substitutions = substitution.substitutions();
            let Some(left) = budget.checked_sub(substitutions.len()) else {
                break;
            };
            budget = left;
            if let Some(alternate) = substitutions
                .iter()
                .find(|rec| rec.feature_index() == feature_ix)
                .filter(|rec| !rec.alternate_feature_offset().is_null())
                .and_then(|rec| rec.alternate_feature(substitution.offset_data()).ok())
            {
                let indices = alternate.lookup_list_indices();
                let Some(left) = budget.checked_sub(indices.len()) else {
                    break;
                };
                budget = left;
                if !all_locations {
                    lookups.clear();
                }
                lookups.extend(indices.iter().map(|ix| ix.get()));
            }
        }
        if let Some(lookup_variations) = variations.lookup_variations() {
            if all_locations {
                lookup_variations.add_all(feature_ix, &mut lookups);
            } else {
                lookup_variations.apply(feature_ix, self.coords, delta, &mut lookups);
            }
        }
        sort_and_dedup(&mut lookups);
        Some(lookups)
    }

    pub fn context(&self) -> &'a dyn AutohintContext {
        self.context
    }

    pub fn lookup_count(&self) -> u16 {
        self.gsub
            .as_ref()
            .and_then(|gsub| gsub.lookup_list().ok())
            .map(|list| list.lookup_count())
            .unwrap_or_default()
    }

    pub fn cluster_shaper(&'a self, style: &StyleClass) -> ClusterShaper<'a> {
        #[cfg(feature = "autohint_shaping")]
        if let Some(font) = self.harfbuzz() {
            return ClusterShaper {
                shaper: self,
                lookup_list: None,
                kind: ClusterShaperKind::HarfBuzz(
                    Box::new(harfrust::ShaperFont::new(font)),
                    style.feature,
                ),
            };
        }
        // HarfBuzz shapes with the AAT tables instead of GSUB when the face has them
        // (hb-ot-shape.cc, `_hb_apply_morx`), so FreeType's shaping of a feature
        // never meets GSUB there: the feature leaves the cluster as it is, and FreeType
        // treats a cluster the feature does not change as unavailable.
        if self.mode == ShaperMode::BestEffort && self.aat && style.feature.is_some() {
            return ClusterShaper {
                shaper: self,
                lookup_list: None,
                kind: ClusterShaperKind::Unchanged,
            };
        }
        if self.mode == ShaperMode::BestEffort {
            // For now, only apply substitutions for styles with an associated
            // feature
            if let Some(feature_tag) = style.feature {
                if let Some((lookup_list, feature)) = self.gsub.as_ref().and_then(|gsub| {
                    let script_list = gsub.script_list().ok()?;
                    let selected_script =
                        script_list.select(&ScriptTags::from_unicode(style.script.tag))?;
                    let script = script_list.get(selected_script.index).ok()?;
                    let lang_sys = script.default_lang_sys()?.ok()?;
                    let feature_list = gsub.feature_list().ok()?;
                    let feature_ix = lang_sys.feature_index_for_tag(&feature_list, feature_tag)?;
                    let feature = self.lookup_indices(feature_ix, false)?;
                    let lookup_list = gsub.lookup_list().ok()?;
                    Some((lookup_list, feature))
                }) {
                    return ClusterShaper {
                        shaper: self,
                        lookup_list: Some(lookup_list),
                        kind: ClusterShaperKind::Lookups(feature),
                    };
                }
            }
        }
        ClusterShaper {
            shaper: self,
            lookup_list: None,
            kind: ClusterShaperKind::Nominal,
        }
    }

    /// Uses layout tables to compute coverage for the given style.
    ///
    /// Returns `true` if any glyph styles were updated for this style.
    ///
    /// See <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c#L99>
    pub(crate) fn compute_coverage(
        &self,
        style: &StyleClass,
        coverage_kind: ShaperCoverageKind,
        glyph_styles: &mut [GlyphStyle],
        visited_set: &mut VisitedLookupSet<'_>,
    ) -> bool {
        let Some(gsub) = self.gsub.as_ref() else {
            return false;
        };
        let (Ok(script_list), Ok(feature_list), Ok(lookup_list)) =
            (gsub.script_list(), gsub.feature_list(), gsub.lookup_list())
        else {
            return false;
        };
        let mut script_tags: [Option<Tag>; 3] = [None; 3];
        for (a, b) in script_tags
            .iter_mut()
            .zip(ScriptTags::from_unicode(style.script.tag).iter())
        {
            *a = Some(*b);
        }
        // <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c#L153>
        const DEFAULT_SCRIPT: Tag = Tag::new(b"DFLT");
        if coverage_kind == ShaperCoverageKind::Default {
            if script_tags[0].is_none() {
                script_tags[0] = Some(DEFAULT_SCRIPT);
            } else if script_tags[1].is_none() {
                script_tags[1] = Some(DEFAULT_SCRIPT);
            } else if script_tags[1] != Some(DEFAULT_SCRIPT) {
                script_tags[2] = Some(DEFAULT_SCRIPT);
            }
        } else {
            // Script classes contain some non-standard tags used for special
            // purposes. We ignore these
            // <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c#L167>
            const NON_STANDARD_TAGS: &[Option<Tag>] = &[
                // Khmer symbols
                Some(Tag::new(b"Khms")),
                // Latin subscript fallbacks
                Some(Tag::new(b"Latb")),
                // Latin superscript fallbacks
                Some(Tag::new(b"Latp")),
            ];
            if NON_STANDARD_TAGS.contains(&script_tags[0]) {
                return false;
            }
        }
        // Check each requested script that is available in GSUB
        let mut gsub_handler =
            GsubHandler::new(self.context, &lookup_list, style, glyph_styles, visited_set);
        for script in script_tags.iter().filter_map(|tag| {
            tag.and_then(|tag| script_list.index_for_tag(tag))
                .and_then(|ix| script_list.script_records().get(ix as usize))
                .and_then(|rec| rec.script(script_list.offset_data()).ok())
        }) {
            // And all language systems for each script
            for langsys in script
                .lang_sys_records()
                .iter()
                .filter_map(|rec| rec.lang_sys(script.offset_data()).ok())
                .chain(script.default_lang_sys().transpose().ok().flatten())
            {
                for feature_ix in langsys.feature_indices() {
                    let Some(lookups) = feature_list
                        .feature_records()
                        .get(feature_ix.get() as usize)
                        .and_then(|rec| {
                            // If our style has a feature tag, we only look at that specific
                            // feature; otherwise, handle all of them
                            if style.feature == Some(rec.feature_tag()) || style.feature.is_none() {
                                // Style coverage is shared by all instances, so
                                // include every possible conditional lookup.
                                self.lookup_indices(feature_ix.get(), true)
                            } else {
                                None
                            }
                        })
                    else {
                        continue;
                    };
                    // And now process associated lookups
                    for index in lookups {
                        // We only care about errors here for testing
                        let _ = gsub_handler.process_lookup(index);
                    }
                }
            }
        }
        if let Some(range) = gsub_handler.finish() {
            // FreeType does not give a feature's style to a glyph that the feature's
            // positioning lookups also cover: such glyphs are often shifted copies of
            // glyphs that have a style of their own.
            let moved = if style.feature.is_some() {
                self.gpos_input_glyphs(&script_tags, style)
            } else {
                Default::default()
            };
            // If we get a range then we captured at least some glyphs so
            // let's try to assign our current style
            let mut result = false;
            let first = range.start;
            for (offset, glyph_style) in glyph_styles[range].iter_mut().enumerate() {
                if moved.contains(&((first + offset) as u32)) {
                    glyph_style.clear_from_gsub();
                    continue;
                }
                // We only want to return true here if we actually assign the
                // style to avoid computing unnecessary metrics
                result |= glyph_style.maybe_assign_gsub_output_style(style);
            }
            result
        } else {
            false
        }
    }
}

impl Shaper<'_> {
    /// The glyphs the positioning lookups of `style`'s feature act on, in the scripts
    /// that coverage looks at (`hb_ot_layout_lookup_collect_glyphs` for GPOS).
    fn gpos_input_glyphs(
        &self,
        script_tags: &[Option<Tag>; 3],
        style: &StyleClass,
    ) -> alloc::collections::BTreeSet<u32> {
        let mut glyphs = alloc::collections::BTreeSet::new();
        let Some(gpos) = self.gpos.as_ref() else {
            return glyphs;
        };
        let (Ok(script_list), Ok(feature_list), Ok(lookup_list)) =
            (gpos.script_list(), gpos.feature_list(), gpos.lookup_list())
        else {
            return glyphs;
        };
        for script in script_tags.iter().filter_map(|tag| {
            tag.and_then(|tag| script_list.index_for_tag(tag))
                .and_then(|ix| script_list.script_records().get(ix as usize))
                .and_then(|rec| rec.script(script_list.offset_data()).ok())
        }) {
            for langsys in script
                .lang_sys_records()
                .iter()
                .filter_map(|rec| rec.lang_sys(script.offset_data()).ok())
                .chain(script.default_lang_sys().transpose().ok().flatten())
            {
                for feature_ix in langsys.feature_indices() {
                    let Some(record) = feature_list
                        .feature_records()
                        .get(feature_ix.get() as usize)
                    else {
                        continue;
                    };
                    if style.feature != Some(record.feature_tag()) {
                        continue;
                    }
                    let Ok(feature) = record.feature(feature_list.offset_data()) else {
                        continue;
                    };
                    for index in feature.lookup_list_indices() {
                        if !collect_position_input(&lookup_list, index.get(), &mut glyphs) {
                            return Default::default();
                        }
                    }
                }
            }
        }
        glyphs
    }
}

fn add_coverage(
    out: &mut alloc::collections::BTreeSet<u32>,
    coverage: Result<CoverageTable<'_>, raw::ReadError>,
) {
    if let Ok(coverage) = coverage {
        out.extend(coverage.iter().map(|gid| gid.to_u32()));
    }
}

/// The glyphs a positioning lookup acts on (`hb_ot_layout_lookup_collect_glyphs`). HarfBuzz
/// collects the input of a contextual subtable and does not follow the lookups it applies:
/// the call has no recursion function for GPOS (hb-ot-layout-gsubgpos.hh, `recurse_func`).
///
/// Returns `false` when a class definition table of the lookup is one HarfBuzz's sanitizer
/// refuses; HarfBuzz then drops the whole positioning table. The other tables of the
/// lookup are not checked, so a refusal HarfBuzz makes elsewhere is not seen.
fn collect_position_input(
    lookups: &PositionLookupList<'_>,
    index: u16,
    out: &mut alloc::collections::BTreeSet<u32>,
) -> bool {
    let mut accepted = true;
    let Ok(subtables) = lookups
        .lookups()
        .get(index as usize)
        .and_then(|lookup| lookup.subtables())
    else {
        return true;
    };
    match subtables {
        PositionSubtables::Single(tables) => {
            for table in tables.iter().filter_map(|table| table.ok()) {
                match table {
                    SinglePos::Format1(t) => add_coverage(out, t.coverage()),
                    SinglePos::Format2(t) => add_coverage(out, t.coverage()),
                    SinglePos::Format3(t) => add_coverage(out, t.coverage()),
                    SinglePos::Format4(t) => add_coverage(out, t.coverage()),
                }
            }
        }
        PositionSubtables::Pair(tables) => {
            for table in tables.iter().filter_map(|table| table.ok()) {
                match table {
                    PairPos::Format1(t) => {
                        add_coverage(out, t.coverage());
                        for set in t.pair_sets().iter().filter_map(|set| set.ok()) {
                            for record in set.pair_value_records().iter().filter_map(|r| r.ok()) {
                                out.insert(record.second_glyph().to_u32());
                            }
                        }
                    }
                    PairPos::Format2(t) => {
                        add_coverage(out, t.coverage());
                        let first = t.class_def1_offset().to_u32();
                        ClassDefView::read_noting(t.offset_data(), first, &mut accepted);
                        ClassDefView::read_noting(
                            t.offset_data(),
                            t.class_def2_offset().to_u32(),
                            &mut accepted,
                        )
                        .collect_coverage(out);
                    }
                    PairPos::Format3(t) => add_coverage(out, t.coverage()),
                    PairPos::Format4(t) => add_coverage(out, t.coverage()),
                }
            }
        }
        PositionSubtables::Cursive(tables) => {
            for table in tables.iter().filter_map(|table| table.ok()) {
                match table {
                    read_fonts::tables::gpos::CursivePos::Format1(t) => {
                        add_coverage(out, t.coverage())
                    }
                    read_fonts::tables::gpos::CursivePos::Format2(t) => {
                        add_coverage(out, t.coverage())
                    }
                }
            }
        }
        PositionSubtables::MarkToBase(tables) => {
            for table in tables.iter().filter_map(|table| table.ok()) {
                match table {
                    read_fonts::tables::gpos::MarkBasePos::Format1(t) => {
                        add_coverage(out, t.mark_coverage());
                        add_coverage(out, t.base_coverage());
                    }
                    read_fonts::tables::gpos::MarkBasePos::Format2(t) => {
                        add_coverage(out, t.mark_coverage());
                        add_coverage(out, t.base_coverage());
                    }
                }
            }
        }
        PositionSubtables::MarkToLig(tables) => {
            for table in tables.iter().filter_map(|table| table.ok()) {
                match table {
                    read_fonts::tables::gpos::MarkLigPos::Format1(t) => {
                        add_coverage(out, t.mark_coverage());
                        add_coverage(out, t.ligature_coverage());
                    }
                    read_fonts::tables::gpos::MarkLigPos::Format2(t) => {
                        add_coverage(out, t.mark_coverage());
                        add_coverage(out, t.ligature_coverage());
                    }
                }
            }
        }
        PositionSubtables::MarkToMark(tables) => {
            for table in tables.iter().filter_map(|table| table.ok()) {
                match table {
                    read_fonts::tables::gpos::MarkMarkPos::Format1(t) => {
                        add_coverage(out, t.mark1_coverage());
                        add_coverage(out, t.mark2_coverage());
                    }
                    read_fonts::tables::gpos::MarkMarkPos::Format2(t) => {
                        add_coverage(out, t.mark1_coverage());
                        add_coverage(out, t.mark2_coverage());
                    }
                }
            }
        }
        PositionSubtables::Contextual(tables) => {
            for table in tables.iter().filter_map(|table| table.ok()) {
                collect_sequence_context_input(&table, out, &mut accepted);
            }
        }
        PositionSubtables::ChainContextual(tables) => {
            for table in tables.iter().filter_map(|table| table.ok()) {
                collect_chained_context_input(&table, out, &mut accepted);
            }
        }
        PositionSubtables::EmptyExtension => {}
    }
    accepted
}

/// A class definition table as HarfBuzz 14.5 reads it: format 1 and its 24-bit twin format 3
/// (a start glyph and an array of classes), format 2 and its twin format 4 (ranges). The
/// 24-bit formats keep their classes in 16 bits; `read-fonts` models format 3 differently.
enum ClassDefView {
    Array { start: u32, classes: Vec<u16> },
    Ranges(Vec<(u32, u32, u16)>),
}

impl ClassDefView {
    /// The table at `offset` of `data`, as HarfBuzz's sanitizer takes it: a null offset is an
    /// empty table and an unknown format is accepted as one, but a table that starts outside
    /// the data or declares more elements than the data holds is refused (`None`), and
    /// HarfBuzz then refuses the whole positioning table.
    fn read(data: raw::FontData<'_>, offset: u32) -> Option<Self> {
        if offset == 0 {
            return Some(Self::Ranges(Vec::new()));
        }
        let bytes = data.split_off(offset as usize)?.as_bytes();
        let u16_at = |pos: usize| {
            bytes
                .get(pos..pos + 2)
                .map(|b| u32::from(u16::from_be_bytes([b[0], b[1]])))
        };
        let u24_at = |pos: usize| {
            bytes
                .get(pos..pos + 3)
                .map(|b| u32::from_be_bytes([0, b[0], b[1], b[2]]))
        };
        let classes = |at: usize, count: usize| -> Option<Vec<u16>> {
            (0..count)
                .map(|i| u16_at(at + 2 * i).map(|c| c as u16))
                .collect()
        };
        match u16_at(0)? {
            1 => Some(Self::Array {
                start: u16_at(2)?,
                classes: classes(6, u16_at(4)? as usize)?,
            }),
            2 => {
                let count = u16_at(2)? as usize;
                let ranges = (0..count)
                    .map(|i| {
                        let pos = 4 + 6 * i;
                        Some((u16_at(pos)?, u16_at(pos + 2)?, u16_at(pos + 4)? as u16))
                    })
                    .collect::<Option<_>>()?;
                Some(Self::Ranges(ranges))
            }
            3 => Some(Self::Array {
                start: u24_at(2)?,
                classes: classes(8, u24_at(5)? as usize)?,
            }),
            4 => {
                let count = u24_at(2)? as usize;
                let ranges = (0..count)
                    .map(|i| {
                        let pos = 5 + 8 * i;
                        Some((u24_at(pos)?, u24_at(pos + 3)?, u16_at(pos + 6)? as u16))
                    })
                    .collect::<Option<_>>()?;
                Some(Self::Ranges(ranges))
            }
            _ => Some(Self::Ranges(Vec::new())),
        }
    }

    /// `read`, noting a refused table in `accepted`.
    fn read_noting(data: raw::FontData<'_>, offset: u32, accepted: &mut bool) -> Self {
        Self::read(data, offset).unwrap_or_else(|| {
            *accepted = false;
            Self::Ranges(Vec::new())
        })
    }

    /// `ClassDef::collect_coverage`: the glyphs of non-zero classes. For the array formats it
    /// adds each run of such glyphs with its end glyph included, so the glyph after every
    /// run, and the one after the array, join the set; the range formats add the ranges of
    /// non-zero classes.
    fn collect_coverage(&self, out: &mut BTreeSet<u32>) {
        match self {
            Self::Array { start, classes } => {
                let count = classes.len() as u32;
                let mut run = 0u32;
                for (i, class) in classes.iter().enumerate() {
                    if *class != 0 {
                        continue;
                    }
                    let i = i as u32;
                    if run != i {
                        out.extend(start + run..=start + i);
                    }
                    run = i + 1;
                }
                if run != count {
                    out.extend(start + run..=start + count);
                }
            }
            Self::Ranges(ranges) => {
                for (first, last, class) in ranges {
                    if *class != 0 {
                        out.extend(*first..=*last);
                    }
                }
            }
        }
    }

    /// `ClassDef::collect_class`: the glyphs assigned `class`.
    fn collect_class(&self, out: &mut BTreeSet<u32>, class: u16) {
        match self {
            Self::Array { start, classes } => {
                for (i, value) in classes.iter().enumerate() {
                    if *value == class {
                        out.insert(start + i as u32);
                    }
                }
            }
            Self::Ranges(ranges) => {
                for (first, last, value) in ranges {
                    if *value == class {
                        out.extend(*first..=*last);
                    }
                }
            }
        }
    }
}

fn collect_sequence_context_input(
    table: &SequenceContext<'_>,
    out: &mut BTreeSet<u32>,
    accepted: &mut bool,
) {
    match table {
        SequenceContext::Format1(t) => {
            add_coverage(out, t.coverage());
            for set in t
                .seq_rule_sets()
                .iter()
                .filter_map(|set| set.transpose().ok().flatten())
            {
                for rule in set.seq_rules().iter().filter_map(|rule| rule.ok()) {
                    out.extend(rule.input_sequence().iter().map(|gid| gid.get().to_u32()));
                }
            }
        }
        SequenceContext::Format2(t) => {
            add_coverage(out, t.coverage());
            let class_def =
                ClassDefView::read_noting(t.offset_data(), t.class_def_offset().to_u32(), accepted);
            for set in t
                .class_seq_rule_sets()
                .iter()
                .filter_map(|set| set.transpose().ok().flatten())
            {
                for rule in set.class_seq_rules().iter().filter_map(|rule| rule.ok()) {
                    for class in rule.input_sequence() {
                        class_def.collect_class(out, class.get());
                    }
                }
            }
        }
        SequenceContext::Format3(t) => {
            for coverage in t.coverages().iter() {
                add_coverage(out, coverage);
            }
        }
        _ => {}
    }
}

fn collect_chained_context_input(
    table: &ChainedSequenceContext<'_>,
    out: &mut BTreeSet<u32>,
    accepted: &mut bool,
) {
    match table {
        ChainedSequenceContext::Format1(t) => {
            add_coverage(out, t.coverage());
            for set in t
                .chained_seq_rule_sets()
                .iter()
                .filter_map(|set| set.transpose().ok().flatten())
            {
                for rule in set.chained_seq_rules().iter().filter_map(|rule| rule.ok()) {
                    out.extend(rule.input_sequence().iter().map(|gid| gid.get().to_u32()));
                }
            }
        }
        ChainedSequenceContext::Format2(t) => {
            add_coverage(out, t.coverage());
            for offset in [
                t.backtrack_class_def_offset(),
                t.lookahead_class_def_offset(),
            ] {
                ClassDefView::read_noting(t.offset_data(), offset.to_u32(), accepted);
            }
            let class_def = ClassDefView::read_noting(
                t.offset_data(),
                t.input_class_def_offset().to_u32(),
                accepted,
            );
            for set in t
                .chained_class_seq_rule_sets()
                .iter()
                .filter_map(|set| set.transpose().ok().flatten())
            {
                for rule in set
                    .chained_class_seq_rules()
                    .iter()
                    .filter_map(|rule| rule.ok())
                {
                    for class in rule.input_sequence() {
                        class_def.collect_class(out, class.get());
                    }
                }
            }
        }
        ChainedSequenceContext::Format3(t) => {
            for coverage in t.input_coverages().iter() {
                add_coverage(out, coverage);
            }
        }
        _ => {}
    }
}

pub(crate) struct ClusterShaper<'a> {
    shaper: &'a Shaper<'a>,
    lookup_list: Option<SubstitutionLookupList<'a>>,
    kind: ClusterShaperKind<'a>,
}

impl ClusterShaper<'_> {
    pub(crate) fn shape(&mut self, input: &str, output: &mut ShapedCluster) {
        output.clear();
        #[cfg(feature = "autohint_shaping")]
        if let ClusterShaperKind::HarfBuzz(font, feature) = &self.kind {
            shape_as_harfbuzz(font, *feature, input, output);
            return;
        }
        // First fill the output cluster with the nominal character
        // to glyph id mapping
        for ch in input.chars() {
            output.push(ShapedGlyph {
                id: self.shaper.context.map(ch as u32).unwrap_or_default(),
                y_offset: 0,
            });
        }
        match &self.kind {
            #[cfg(feature = "autohint_shaping")]
            ClusterShaperKind::HarfBuzz(..) => {}
            ClusterShaperKind::Nominal => {
                // In nominal mode, reject clusters with multiple glyphs
                // See <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c#L639>
                if self.shaper.mode == ShaperMode::Nominal && output.len() > 1 {
                    output.clear();
                }
            }
            ClusterShaperKind::Unchanged => output.clear(),
            ClusterShaperKind::Lookups(lookups) => {
                let nominal: ShapedCluster = output.clone();
                let mut did_subst = false;
                for lookup_ix in lookups {
                    let mut glyph_ix = 0;
                    while glyph_ix < output.len() {
                        did_subst |= self.apply_lookup(*lookup_ix, output, glyph_ix, 0);
                        glyph_ix += 1;
                    }
                }
                // Reject clusters that the feature leaves as the nominal glyphs.
                // FreeType shapes twice and compares the glyph indices, so a
                // substitution to the glyph the character map gives anyway counts as
                // no change.
                // <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c#L528>
                let unchanged = output.len() == nominal.len()
                    && output.iter().zip(&nominal).all(|(a, b)| a.id == b.id);
                if !did_subst || unchanged {
                    output.clear();
                }
            }
        }
    }

    fn apply_lookup(
        &self,
        lookup_index: u16,
        cluster: &mut ShapedCluster,
        glyph_ix: usize,
        nesting_depth: usize,
    ) -> bool {
        if nesting_depth > MAX_NESTING_DEPTH {
            return false;
        }
        let Some(glyph) = cluster.get_mut(glyph_ix) else {
            return false;
        };
        let Some(subtables) = self
            .lookup_list
            .as_ref()
            .and_then(|list| list.lookups().get(lookup_index as usize).ok())
            .and_then(|lookup| lookup.subtables().ok())
        else {
            return false;
        };
        match subtables {
            // For now, just applying single substitutions because we're
            // currently only handling shaping for "feature" styles like
            // c2sc (caps to small caps) which are (almost?) always
            // single substs
            SubstitutionSubtables::Single(tables) => {
                for table in tables.iter().filter_map(|table| table.ok()) {
                    match table {
                        SingleSubst::Format1(table) => {
                            let Some(_) = table.coverage().ok().and_then(|cov| cov.get(glyph.id))
                            else {
                                continue;
                            };
                            let delta = table.delta_glyph_id() as i32;
                            glyph.id = GlyphId::new(single_subst1(glyph.id.to_u32(), delta));
                            return true;
                        }
                        SingleSubst::Format3(table) => {
                            let Some(_) = table.coverage().ok().and_then(|cov| cov.get(glyph.id))
                            else {
                                continue;
                            };
                            let delta = table.delta_glyph_id().to_i32();
                            glyph.id = GlyphId::from(
                                (glyph.id.to_u32() as i32 + delta) as u32 & 0x00FF_FFFF,
                            );
                            return true;
                        }
                        SingleSubst::Format2(table) => {
                            let Some(cov_ix) =
                                table.coverage().ok().and_then(|cov| cov.get(glyph.id))
                            else {
                                continue;
                            };
                            let Some(subst) = table.substitute_glyph_ids().get(cov_ix as usize)
                            else {
                                continue;
                            };
                            glyph.id = subst.get().into();
                            return true;
                        }
                        SingleSubst::Format4(table) => {
                            let Some(cov_ix) =
                                table.coverage().ok().and_then(|cov| cov.get(glyph.id))
                            else {
                                continue;
                            };
                            let Some(subst) = table.substitute_glyph_ids().get(cov_ix as usize)
                            else {
                                continue;
                            };
                            glyph.id = subst.get().into();
                            return true;
                        }
                    }
                }
            }
            SubstitutionSubtables::Multiple(_tables) => {}
            SubstitutionSubtables::Ligature(_tables) => {}
            SubstitutionSubtables::Alternate(_tables) => {}
            SubstitutionSubtables::Contextual(_tables) => {}
            SubstitutionSubtables::ChainContextual(_tables) => {}
            SubstitutionSubtables::Reverse(_tables) => {}
            SubstitutionSubtables::EmptyExtension => {}
        }
        false
    }
}

enum ClusterShaperKind<'a> {
    /// `af_shaper_get_cluster_hb`, with the style's feature.
    #[cfg(feature = "autohint_shaping")]
    HarfBuzz(Box<harfrust::ShaperFont<'a, 'a>>, Option<Tag>),
    Nominal,
    /// The style's feature leaves every cluster as the character map has it.
    Unchanged,
    Lookups(Vec<u16>),
}

/// FreeType's `af_shaper_get_cluster_hb`: the cluster shaped in font units, with the feature of
/// the style; a cluster the feature leaves with the same glyphs is unavailable.
#[cfg(feature = "autohint_shaping")]
fn shape_as_harfbuzz(
    font: &harfrust::ShaperFont<'_, '_>,
    feature: Option<Tag>,
    input: &str,
    output: &mut ShapedCluster,
) {
    let shaped = |features: &[harfrust::Feature]| {
        let mut buffer = harfrust::Buffer::new();
        buffer.push_str(input);
        buffer.guess_segment_properties();
        let options = harfrust::ShapeOptions::new().features(features);
        harfrust::shape(font, &mut buffer, options).ok()?;
        Some(buffer)
    };
    let features: SmallVec<[harfrust::Feature; 1]> = feature
        .map(|tag| harfrust::Feature::new(tag, 1, ..))
        .into_iter()
        .collect();
    let Some(buffer) = shaped(&features) else {
        return;
    };
    if feature.is_some() {
        let unchanged = shaped(&[]).is_some_and(|plain| {
            plain.glyph_infos().len() == buffer.glyph_infos().len()
                && plain
                    .glyph_infos()
                    .iter()
                    .zip(buffer.glyph_infos())
                    .all(|(a, b)| a.glyph_id == b.glyph_id)
        });
        if unchanged {
            return;
        }
    }
    output.extend(
        buffer
            .glyph_infos()
            .iter()
            .zip(buffer.glyph_positions())
            .map(|(info, position)| ShapedGlyph {
                id: GlyphId::new(info.glyph_id),
                y_offset: position.y_offset,
            }),
    );
}

/// Captures glyphs from the GSUB table that aren't present in cmap.
///
/// FreeType does this in a few phases:
/// 1. Collect all lookups for a given set of scripts and features.
///    <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c#L174>
/// 2. For each lookup, collect all _output_ glyphs.
///    <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c#L201>
/// 3. If the style represents a specific feature, make sure at least one of
///    the characters in the associated blue string would be substituted by
///    those lookups. If none would be substituted, then we don't assign the
///    style to any glyphs because we don't have any modified alignment
///    zones.
///    <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afshaper.c#L264>
///
/// We roll these into one pass over the lookups below so that we don't have
/// to allocate a lookup set or iterate them twice. Note that since
/// substitutions are checked for individual characters, we ignore ligatures
/// and contextual lookups (and alternates since they aren't applicable).
struct GsubHandler<'a, 'b> {
    context: &'a dyn AutohintContext,
    lookup_list: &'a SubstitutionLookupList<'a>,
    style: &'a StyleClass,
    glyph_styles: &'a mut [GlyphStyle],
    // Set to true when we need to check if any substitutions are available
    // for our blue strings. This is the case when style.feature != None
    need_blue_substs: bool,
    // Keep track of our range of touched gids in the style list
    min_gid: usize,
    max_gid: usize,
    lookup_depth: usize,
    visited_set: &'a mut VisitedLookupSet<'b>,
}

impl<'a, 'b> GsubHandler<'a, 'b> {
    fn new(
        context: &'a dyn AutohintContext,
        lookup_list: &'a SubstitutionLookupList,
        style: &'a StyleClass,
        glyph_styles: &'a mut [GlyphStyle],
        visited_set: &'a mut VisitedLookupSet<'b>,
    ) -> Self {
        let min_gid = glyph_styles.len();
        // If we have a feature, then we need to check the blue string to see
        // if any substitutions are available. If not, we don't enable this
        // style because it won't have any affect on alignment zones
        let need_blue_substs = style.feature.is_some();
        Self {
            context,
            lookup_list,
            style,
            glyph_styles,
            need_blue_substs,
            min_gid,
            max_gid: 0,
            lookup_depth: 0,
            visited_set,
        }
    }

    fn process_lookup(&mut self, lookup_index: u16) -> Result<(), ProcessLookupError> {
        // General protection against stack overflows
        if self.lookup_depth == MAX_NESTING_DEPTH {
            return Err(ProcessLookupError::ExceededMaxDepth);
        }
        // Skip lookups that have already been processed
        if !self.visited_set.insert(lookup_index) {
            return Ok(());
        }
        self.lookup_depth += 1;
        // Actually process the lookup
        let result = self.process_lookup_inner(lookup_index);
        // Out we go again
        self.lookup_depth -= 1;
        result
    }

    #[inline(always)]
    fn process_lookup_inner(&mut self, lookup_index: u16) -> Result<(), ProcessLookupError> {
        let Ok(subtables) = self
            .lookup_list
            .lookups()
            .get(lookup_index as usize)
            .and_then(|lookup| lookup.subtables())
        else {
            return Ok(());
        };
        match subtables {
            SubstitutionSubtables::Single(tables) => {
                for table in tables.iter().filter_map(|table| table.ok()) {
                    match table {
                        SingleSubst::Format1(table) => {
                            let Ok(coverage) = table.coverage() else {
                                continue;
                            };
                            let delta = table.delta_glyph_id() as i32;
                            for gid in coverage.iter() {
                                self.capture_glyph(single_subst1(gid.to_u32(), delta));
                            }
                            // Check input coverage for blue strings if
                            // required and if we're not under a contextual
                            // lookup
                            if self.need_blue_substs && self.lookup_depth == 1 {
                                self.check_blue_coverage(Some(coverage));
                            }
                        }
                        SingleSubst::Format3(table) => {
                            let Ok(coverage) = table.coverage() else {
                                continue;
                            };
                            let delta = table.delta_glyph_id().to_i32();
                            for gid in coverage.iter() {
                                self.capture_glyph(
                                    (gid.to_u32() as i32 + delta) as u32 & 0x00FF_FFFF,
                                );
                            }
                            // Check input coverage for blue strings if
                            // required and if we're not under a contextual
                            // lookup
                            if self.need_blue_substs && self.lookup_depth == 1 {
                                self.check_blue_coverage(Some(coverage));
                            }
                        }
                        SingleSubst::Format2(table) => {
                            for gid in table.substitute_glyph_ids() {
                                self.capture_glyph(gid.get().to_u32());
                            }
                            // See above
                            if self.need_blue_substs && self.lookup_depth == 1 {
                                self.check_blue_coverage(table.coverage().ok());
                            }
                        }
                        SingleSubst::Format4(table) => {
                            for gid in table.substitute_glyph_ids() {
                                self.capture_glyph(gid.get().to_u32());
                            }
                            // See above
                            if self.need_blue_substs && self.lookup_depth == 1 {
                                self.check_blue_coverage(table.coverage().ok());
                            }
                        }
                    }
                }
            }
            SubstitutionSubtables::Multiple(tables) => {
                for table in tables.iter().filter_map(|table| table.ok()) {
                    match &table {
                        read_fonts::tables::gsub::MultipleSubst::Format1(table) => {
                            for seq in table.sequences().iter().filter_map(|seq| seq.ok()) {
                                for gid in seq.substitute_glyph_ids() {
                                    self.capture_glyph(gid.get().to_u32());
                                }
                            }
                        }
                        read_fonts::tables::gsub::MultipleSubst::Format2(table) => {
                            for seq in table.sequences().iter().filter_map(|seq| seq.ok()) {
                                for gid in seq.substitute_glyph_ids() {
                                    self.capture_glyph(gid.get().to_u32());
                                }
                            }
                        }
                    }
                    // See above
                    if self.need_blue_substs && self.lookup_depth == 1 {
                        self.check_blue_coverage(table.coverage().ok());
                    }
                }
            }
            SubstitutionSubtables::Ligature(tables) => {
                for table in tables.iter().filter_map(|table| table.ok()) {
                    match &table {
                        read_fonts::tables::gsub::LigatureSubst::Format1(table) => {
                            for set in table.ligature_sets().iter().filter_map(|set| set.ok()) {
                                for lig in set.ligatures().iter().filter_map(|lig| lig.ok()) {
                                    self.capture_glyph(lig.ligature_glyph().to_u32());
                                }
                            }
                        }
                        read_fonts::tables::gsub::LigatureSubst::Format2(table) => {
                            for set in table.ligature_sets().iter().filter_map(|set| set.ok()) {
                                for lig in set.ligatures().iter().filter_map(|lig| lig.ok()) {
                                    self.capture_glyph(lig.ligature_glyph().to_u32());
                                }
                            }
                        }
                    }
                }
            }
            SubstitutionSubtables::Alternate(tables) => {
                for table in tables.iter().filter_map(|table| table.ok()) {
                    match &table {
                        read_fonts::tables::gsub::AlternateSubst::Format1(table) => {
                            for set in table.alternate_sets().iter().filter_map(|set| set.ok()) {
                                for gid in set.alternate_glyph_ids() {
                                    self.capture_glyph(gid.get().to_u32());
                                }
                            }
                        }
                        read_fonts::tables::gsub::AlternateSubst::Format2(table) => {
                            for set in table.alternate_sets().iter().filter_map(|set| set.ok()) {
                                for gid in set.alternate_glyph_ids() {
                                    self.capture_glyph(gid.get().to_u32());
                                }
                            }
                        }
                    }
                }
            }
            SubstitutionSubtables::Contextual(tables) => {
                for table in tables.iter().filter_map(|table| table.ok()) {
                    match table {
                        SequenceContext::Format1(table) => {
                            for set in table
                                .seq_rule_sets()
                                .iter()
                                .filter_map(|set| set.transpose().ok().flatten())
                            {
                                for rule in set.seq_rules().iter().filter_map(|rule| rule.ok()) {
                                    for rec in rule.seq_lookup_records() {
                                        self.process_lookup(rec.lookup_list_index())?;
                                    }
                                }
                            }
                        }
                        SequenceContext::Format4(table) => {
                            for set in table
                                .seq_rule_sets()
                                .iter()
                                .filter_map(|set| set.transpose().ok().flatten())
                            {
                                for rule in set.seq_rules().iter().filter_map(|rule| rule.ok()) {
                                    for rec in rule.seq_lookup_records() {
                                        self.process_lookup(rec.lookup_list_index())?;
                                    }
                                }
                            }
                        }
                        SequenceContext::Format2(table) => {
                            for set in table
                                .class_seq_rule_sets()
                                .iter()
                                .filter_map(|set| set.transpose().ok().flatten())
                            {
                                for rule in
                                    set.class_seq_rules().iter().filter_map(|rule| rule.ok())
                                {
                                    for rec in rule.seq_lookup_records() {
                                        self.process_lookup(rec.lookup_list_index())?;
                                    }
                                }
                            }
                        }
                        SequenceContext::Format5(table) => {
                            for set in table
                                .class_seq_rule_sets()
                                .iter()
                                .filter_map(|set| set.transpose().ok().flatten())
                            {
                                for rule in
                                    set.class_seq_rules().iter().filter_map(|rule| rule.ok())
                                {
                                    for rec in rule.seq_lookup_records() {
                                        self.process_lookup(rec.lookup_list_index())?;
                                    }
                                }
                            }
                        }
                        SequenceContext::Format3(table) => {
                            for rec in table.seq_lookup_records() {
                                self.process_lookup(rec.lookup_list_index())?;
                            }
                        }
                        SequenceContext::Format6(table) => {
                            for rec in table.seq_lookup_records() {
                                self.process_lookup(rec.lookup_list_index())?;
                            }
                        }
                    }
                }
            }
            SubstitutionSubtables::ChainContextual(tables) => {
                for table in tables.iter().filter_map(|table| table.ok()) {
                    match table {
                        ChainedSequenceContext::Format1(table) => {
                            for set in table
                                .chained_seq_rule_sets()
                                .iter()
                                .filter_map(|set| set.transpose().ok().flatten())
                            {
                                for rule in
                                    set.chained_seq_rules().iter().filter_map(|rule| rule.ok())
                                {
                                    for rec in rule.seq_lookup_records() {
                                        self.process_lookup(rec.lookup_list_index())?;
                                    }
                                }
                            }
                        }
                        ChainedSequenceContext::Format4(table) => {
                            for set in table
                                .chained_seq_rule_sets()
                                .iter()
                                .filter_map(|set| set.transpose().ok().flatten())
                            {
                                for rule in
                                    set.chained_seq_rules().iter().filter_map(|rule| rule.ok())
                                {
                                    for rec in rule.seq_lookup_records() {
                                        self.process_lookup(rec.lookup_list_index())?;
                                    }
                                }
                            }
                        }
                        ChainedSequenceContext::Format2(table) => {
                            for set in table
                                .chained_class_seq_rule_sets()
                                .iter()
                                .filter_map(|set| set.transpose().ok().flatten())
                            {
                                for rule in set
                                    .chained_class_seq_rules()
                                    .iter()
                                    .filter_map(|rule| rule.ok())
                                {
                                    for rec in rule.seq_lookup_records() {
                                        self.process_lookup(rec.lookup_list_index())?;
                                    }
                                }
                            }
                        }
                        ChainedSequenceContext::Format5(table) => {
                            for set in table
                                .chained_class_seq_rule_sets()
                                .iter()
                                .filter_map(|set| set.transpose().ok().flatten())
                            {
                                for rule in set
                                    .chained_class_seq_rules()
                                    .iter()
                                    .filter_map(|rule| rule.ok())
                                {
                                    for rec in rule.seq_lookup_records() {
                                        self.process_lookup(rec.lookup_list_index())?;
                                    }
                                }
                            }
                        }
                        ChainedSequenceContext::Format3(table) => {
                            for rec in table.seq_lookup_records() {
                                self.process_lookup(rec.lookup_list_index())?;
                            }
                        }
                    }
                }
            }
            SubstitutionSubtables::Reverse(tables) => {
                for table in tables.iter().filter_map(|table| table.ok()) {
                    match &table {
                        read_fonts::tables::gsub::ReverseChainSingleSubst::Format1(table) => {
                            for gid in table.substitute_glyph_ids() {
                                self.capture_glyph(gid.get().to_u32());
                            }
                        }
                        read_fonts::tables::gsub::ReverseChainSingleSubst::Format2(table) => {
                            for gid in table.substitute_glyph_ids() {
                                self.capture_glyph(gid.get().to_u32());
                            }
                        }
                    }
                }
            }
            SubstitutionSubtables::EmptyExtension => (),
        }
        Ok(())
    }

    /// Finishes processing for this set of GSUB lookups and
    /// returns the range of touched glyphs.
    fn finish(self) -> Option<Range<usize>> {
        self.visited_set.clear();
        if self.min_gid > self.max_gid || self.glyph_styles.is_empty() {
            // We didn't touch any glyphs
            return None;
        }
        let range = self.min_gid..self.max_gid + 1;
        if self.need_blue_substs {
            // We didn't find any substitutions for our blue strings so
            // we ignore the style. Clear the GSUB marker for any touched
            // glyphs
            for glyph in self.glyph_styles.get_mut(range)? {
                glyph.clear_from_gsub();
            }
            None
        } else {
            Some(range)
        }
    }

    /// Checks the given coverage table for any characters in the blue
    /// strings associated with our current style.
    fn check_blue_coverage(&mut self, coverage: Option<CoverageTable<'a>>) {
        let Some(coverage) = coverage else {
            return;
        };
        for (blue_str, _) in self.style.script.blues {
            if blue_str
                .chars()
                .filter_map(|ch| self.context.map(ch as u32))
                .filter_map(|gid| coverage.get(gid))
                .next()
                .is_some()
            {
                // Condition satisfied, so don't check any further subtables
                self.need_blue_substs = false;
                return;
            }
        }
    }

    fn capture_glyph(&mut self, gid: u32) {
        let gid = gid as usize;
        if let Some(style) = self.glyph_styles.get_mut(gid) {
            style.set_from_gsub_output();
            self.min_gid = gid.min(self.min_gid);
            self.max_gid = gid.max(self.max_gid);
        }
    }
}

pub(crate) struct VisitedLookupSet<'a>(&'a mut [u8]);

impl<'a> VisitedLookupSet<'a> {
    pub fn new(storage: &'a mut [u8]) -> Self {
        Self(storage)
    }

    /// If the given lookup index is not already in the set, adds it and
    /// returns `true`. Returns `false` otherwise.
    ///
    /// This follows the behavior of `HashSet::insert`.
    fn insert(&mut self, lookup_index: u16) -> bool {
        let byte_ix = lookup_index as usize / 8;
        let bit_mask = 1 << (lookup_index % 8) as u8;
        if let Some(byte) = self.0.get_mut(byte_ix) {
            if *byte & bit_mask == 0 {
                *byte |= bit_mask;
                true
            } else {
                false
            }
        } else {
            false
        }
    }

    fn clear(&mut self) {
        self.0.fill(0);
    }
}

#[derive(PartialEq, Debug)]
enum ProcessLookupError {
    ExceededMaxDepth,
}

/// Applies a format 1 single substitution delta, which changes only the low
/// 16 bits of the glyph ID.
fn single_subst1(gid: u32, delta: i32) -> u32 {
    (gid & !0xFFFF) | ((gid as i32).wrapping_add(delta) as u32 & 0xFFFF)
}

/// Sorts lookup indices and removes duplicates, in time linear in the list
/// and the largest index.
///
/// Lists merged from several features are short, but they come from font
/// data, so a quadratic sort is not safe, and a bitset is smaller than the
/// generic sort.
fn sort_and_dedup(lookups: &mut Vec<u16>) {
    let Some(&max) = lookups.iter().max() else {
        return;
    };
    let mut seen = vec![0u64; usize::from(max) / 64 + 1];
    for &index in lookups.iter() {
        seen[usize::from(index) / 64] |= 1 << (index % 64);
    }
    lookups.clear();
    for (word_index, &word) in seen.iter().enumerate() {
        let mut word = word;
        while word != 0 {
            lookups.push((word_index * 64) as u16 + word.trailing_zeros() as u16);
            word &= word - 1;
        }
    }
}

#[cfg(test)]
mod coverage_tests {
    use super::super::context::has_aat_substitution;
    use super::{super::style, *};
    use crate::{
        attribute::Style,
        outline::{
            autohint::{metrics::BlueOutlineBuf, outline::Outline, QuirksMode},
            DrawError,
        },
    };
    use raw::{
        tables::gpos::{OriginalPositionLookupList, PositionLookupList},
        FontData, FontRead,
    };

    fn words(values: &[u16]) -> Vec<u8> {
        values.iter().flat_map(|v| v.to_be_bytes()).collect()
    }

    fn u24(value: u32) -> [u8; 3] {
        let b = value.to_be_bytes();
        [b[1], b[2], b[3]]
    }

    fn class_def(table: &[u8]) -> ClassDefView {
        let mut data = vec![0, 0];
        data.extend_from_slice(table);
        ClassDefView::read(FontData::new(&data), 2).unwrap()
    }

    fn coverage(view: &ClassDefView) -> Vec<u32> {
        let mut out = BTreeSet::new();
        view.collect_coverage(&mut out);
        out.into_iter().collect()
    }

    fn glyphs_of(view: &ClassDefView, class: u16) -> Vec<u32> {
        let mut out = BTreeSet::new();
        view.collect_class(&mut out, class);
        out.into_iter().collect()
    }

    #[test]
    fn class_def_format1_adds_the_glyph_after_each_run() {
        // glyphs 10..=14 with classes 1 0 2 0 0
        let table = words(&[1, 10, 5, 1, 0, 2, 0, 0]);
        let view = class_def(&table);
        assert_eq!(coverage(&view), [10, 11, 12, 13]);
        assert_eq!(glyphs_of(&view, 2), [12]);
        assert_eq!(glyphs_of(&view, 0), [11, 13, 14]);
    }

    #[test]
    fn class_def_format2_takes_ranges_of_non_zero_classes() {
        let table = words(&[2, 2, 5, 7, 1, 20, 22, 0]);
        let view = class_def(&table);
        assert_eq!(coverage(&view), [5, 6, 7]);
        assert_eq!(glyphs_of(&view, 0), [20, 21, 22]);
    }

    #[test]
    fn class_def_format3_has_24_bit_glyphs_and_16_bit_classes() {
        let mut table = words(&[3]);
        table.extend(u24(70_000));
        table.extend(u24(3));
        table.extend(words(&[4, 0, 4]));
        let view = class_def(&table);
        // the glyph after each run of classes joins the coverage, as in HarfBuzz
        assert_eq!(coverage(&view), [70_000, 70_001, 70_002, 70_003]);
        assert_eq!(glyphs_of(&view, 4), [70_000, 70_002]);
    }

    #[test]
    fn class_def_format4_has_24_bit_ranges() {
        let mut table = words(&[4]);
        table.extend(u24(2));
        for (first, last, class) in [(70_000u32, 70_002u32, 3u16), (80_000, 80_001, 0)] {
            table.extend(u24(first));
            table.extend(u24(last));
            table.extend(class.to_be_bytes());
        }
        let view = class_def(&table);
        assert_eq!(coverage(&view), [70_000, 70_001, 70_002]);
        assert_eq!(glyphs_of(&view, 0), [80_000, 80_001]);
    }

    #[test]
    fn class_def_null_or_damaged_is_empty() {
        let data = words(&[1, 10, 5]);
        assert!(coverage(&ClassDefView::read(FontData::new(&data), 0).unwrap()).is_empty());
        assert!(ClassDefView::read(FontData::new(&data), 99).is_none());
        assert!(coverage(&class_def(&words(&[9, 1, 2]))).is_empty());
    }

    #[test]
    fn class_defs_with_missing_elements_are_refused() {
        for (what, table) in [
            ("format 1", words(&[1, 10, 3, 1, 2])),
            ("format 2", words(&[2, 2, 5, 7, 1])),
            ("format 3", {
                let mut t = words(&[3]);
                t.extend(u24(70_000));
                t.extend(u24(3));
                t.extend(words(&[4, 0]));
                t
            }),
            ("format 4", {
                let mut t = words(&[4]);
                t.extend(u24(2));
                t.extend(u24(70_000));
                t.extend(u24(70_002));
                t.extend(3u16.to_be_bytes());
                t
            }),
            ("a header cut short", words(&[1, 10])),
        ] {
            let mut data = vec![0, 0];
            data.extend_from_slice(&table);
            assert!(
                ClassDefView::read(FontData::new(&data), 2).is_none(),
                "{what}"
            );
        }
    }

    /// A lookup list of one pair-positioning lookup (format 2) over glyph 5, whose second
    /// class definition is `classdef2`, at the end of the data.
    fn pair_lookup(classdef2: &[u16]) -> Vec<u8> {
        let mut out = words(&[1, 4, 2, 0, 1, 8]);
        out.extend(words(&[2, 16, 0, 0, 22, 28, 1, 2]));
        out.extend(words(&[1, 1, 5]));
        out.extend(words(&[1, 5, 0]));
        out.extend(words(classdef2));
        out
    }

    #[test]
    fn a_refused_class_def_refuses_the_lookup() {
        let collect = |classdef2: &[u16]| {
            let bytes = pair_lookup(classdef2);
            let lookups = PositionLookupList::from(
                OriginalPositionLookupList::read(FontData::new(&bytes)).unwrap(),
            );
            let mut out = BTreeSet::new();
            let accepted = collect_position_input(&lookups, 0, &mut out);
            (accepted, out.into_iter().collect::<Vec<_>>())
        };
        // two ranges declared and one held
        assert_eq!(collect(&[2, 2, 1, 5000, 1]).0, false);
        assert_eq!(collect(&[2, 1, 1, 7, 1]), (true, vec![1, 2, 3, 4, 5, 6, 7]));
    }

    /// Two lookups: 0 is a context lookup (format 3) over glyph 5 that applies lookup 1, a
    /// single positioning of glyph 9.
    fn nested_gpos_lookups() -> Vec<u8> {
        let mut lookup_list = words(&[2, 6, 32]);
        // lookup 0: type 7 (context positioning), one subtable at 8
        lookup_list.extend(words(&[7, 0, 1, 8]));
        // its subtable: format 3, one glyph, one record (sequence 0, lookup 1), coverage at 12
        lookup_list.extend(words(&[3, 1, 1, 12, 0, 1]));
        // coverage format 1 of glyph 5
        lookup_list.extend(words(&[1, 1, 5]));
        // lookup 1 at 32: type 1 (single positioning), one subtable at 8
        lookup_list.extend(words(&[1, 0, 1, 8]));
        // format 1, coverage at 6, no value
        lookup_list.extend(words(&[1, 6, 0]));
        lookup_list.extend(words(&[1, 1, 9]));
        lookup_list
    }

    #[test]
    fn gpos_context_input_does_not_follow_applied_lookups() {
        let bytes = nested_gpos_lookups();
        let lookups = PositionLookupList::from(
            OriginalPositionLookupList::read(FontData::new(&bytes)).unwrap(),
        );
        let mut out = BTreeSet::new();
        collect_position_input(&lookups, 0, &mut out);
        assert_eq!(out.into_iter().collect::<Vec<_>>(), [5]);
        let mut out = BTreeSet::new();
        collect_position_input(&lookups, 1, &mut out);
        assert_eq!(out.into_iter().collect::<Vec<_>>(), [9]);
    }

    fn sfnt(tables: &[(&[u8; 4], Vec<u8>)]) -> Vec<u8> {
        let mut out = Vec::new();
        out.extend(0x0001_0000u32.to_be_bytes());
        out.extend((tables.len() as u16).to_be_bytes());
        out.extend([0u8; 6]);
        let mut offset = 12 + 16 * tables.len();
        for (tag, data) in tables {
            out.extend(*tag);
            out.extend([0u8; 4]);
            out.extend((offset as u32).to_be_bytes());
            out.extend((data.len() as u32).to_be_bytes());
            offset += data.len();
        }
        for (_, data) in tables {
            out.extend(data);
        }
        out
    }

    fn chainless(version: u16) -> Vec<u8> {
        let mut table = version.to_be_bytes().to_vec();
        table.extend([0, 0, 0, 0, 0, 0]);
        table
    }

    fn aat(tables: &[(&[u8; 4], Vec<u8>)]) -> bool {
        let data = sfnt(tables);
        has_aat_substitution(&crate::FontRef::new(&data).unwrap())
    }

    #[test]
    fn aat_substitution_is_a_morx_or_mort_table_with_a_version() {
        assert!(aat(&[(b"morx", chainless(2))]));
        assert!(aat(&[(b"mort", chainless(1))]));
        assert!(!aat(&[(b"morx", chainless(0))]));
        assert!(!aat(&[(b"GSUB", vec![0; 10])]));
        assert!(!aat(&[]));
    }

    struct Face {
        aat: bool,
    }

    impl AutohintContext for Face {
        fn coords(&self) -> &[F2Dot14] {
            &[]
        }
        fn glyph_count(&self) -> u32 {
            200
        }
        fn units_per_em(&self) -> i32 {
            1000
        }
        fn style(&self) -> Style {
            Style::Normal
        }
        fn is_fixed_pitch(&self) -> bool {
            false
        }
        fn is_symbol(&self) -> bool {
            false
        }
        fn map(&self, ch: u32) -> Option<GlyphId> {
            Some(GlyphId::new(ch))
        }
        fn for_each_mapping(&self, _f: &mut dyn FnMut(u32, GlyphId)) {}
        fn gsub(&self) -> Option<raw::tables::gsub::Gsub<'_>> {
            None
        }
        fn has_aat_substitution(&self) -> bool {
            self.aat
        }
        fn gdef(&self) -> Option<raw::tables::gdef::Gdef<'_>> {
            None
        }
        fn gpos(&self) -> Option<raw::tables::gpos::Gpos<'_>> {
            None
        }
        fn advance_width(&self, _glyph: GlyphId) -> Option<f32> {
            None
        }
        fn fill_outline(
            &self,
            _glyph: GlyphId,
            _outline: &mut Outline,
            _quirks: QuirksMode,
        ) -> Option<Result<bool, DrawError>> {
            None
        }
        fn draw_unscaled(
            &self,
            _glyph: GlyphId,
            _buf: &mut BlueOutlineBuf,
        ) -> Option<Result<i32, DrawError>> {
            None
        }
    }

    fn shaped(face: &Face, style: &StyleClass, text: &str) -> Vec<u32> {
        let shaper = Shaper::new(face, ShaperMode::BestEffort);
        let mut cluster = ShapedCluster::new();
        shaper.cluster_shaper(style).shape(text, &mut cluster);
        cluster.iter().map(|g| g.id.to_u32()).collect()
    }

    #[test]
    fn a_feature_leaves_the_clusters_of_a_morx_face_unavailable() {
        let small_caps = &style::STYLE_CLASSES[style::StyleClass::LATN_C2SC];
        let default = &style::STYLE_CLASSES[style::StyleClass::LATN];
        assert!(small_caps.feature.is_some() && default.feature.is_none());
        let morx = Face { aat: true };
        let gsub = Face { aat: false };
        assert!(shaped(&morx, small_caps, "T").is_empty());
        assert_eq!(shaped(&gsub, small_caps, "T"), [0x54]);
        assert_eq!(shaped(&morx, default, "T"), [0x54]);
    }
}

#[cfg(test)]
mod tests {
    use super::{super::style, *};
    use crate::outline::autohint::context::FontRefContext;
    use crate::FontRef;
    use font_test_data::bebuffer::BeBuffer;
    use raw::{tables::gsub::OriginalSubstitutionLookupList, FontData, FontRead};

    #[test]
    fn single_subst1_keeps_high_bits() {
        assert_eq!(single_subst1(0x10005, 1), 0x10006);
        assert_eq!(single_subst1(0x1FFFF, 1), 0x10000);
        assert_eq!(single_subst1(5, -6), 0xFFFF);
    }

    #[test]
    fn feature_lookups_follow_lookup_list_order() {
        // GSUB 1.0 with one feature listing lookups 1, 0 and 1.
        let words: [u16; 13] = [1, 0, 0, 10, 0, 1, 0x6332, 0x7363, 8, 0, 3, 1, 0];
        let mut bytes: Vec<u8> = words.iter().flat_map(|word| word.to_be_bytes()).collect();
        bytes.extend(1u16.to_be_bytes());
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let context = FontRefContext::new(&font, &[]);
        let mut shaper = Shaper::new(&context, ShaperMode::BestEffort);
        shaper.gsub = Some(Gsub::read(FontData::new(&bytes)).unwrap());
        assert_eq!(shaper.lookup_indices(0, false).unwrap(), [0, 1]);
        assert_eq!(shaper.lookup_indices(0, true).unwrap(), [0, 1]);
    }

    #[test]
    fn sort_and_dedup_lookups() {
        let mut lookups = vec![300, 2, 65535, 2, 0, 300, 64, 63];
        sort_and_dedup(&mut lookups);
        assert_eq!(lookups, [0, 2, 63, 64, 300, 65535]);
        let mut empty = vec![];
        sort_and_dedup(&mut empty);
        assert!(empty.is_empty());
    }

    #[test]
    fn small_caps_subst() {
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let context = FontRefContext::new(&font, &[]);
        let shaper = Shaper::new(&context, ShaperMode::BestEffort);
        let style = &style::STYLE_CLASSES[style::StyleClass::LATN_C2SC];
        let mut cluster_shaper = shaper.cluster_shaper(style);
        let mut cluster = ShapedCluster::new();
        cluster_shaper.shape("H", &mut cluster);
        assert_eq!(cluster.len(), 1);
        // from ttx, gid 8 is small caps "H"
        assert_eq!(cluster[0].id, GlyphId::new(8));
    }

    #[test]
    fn small_caps_nominal() {
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let context = FontRefContext::new(&font, &[]);
        let shaper = Shaper::new(&context, ShaperMode::Nominal);
        let style = &style::STYLE_CLASSES[style::StyleClass::LATN_C2SC];
        let mut cluster_shaper = shaper.cluster_shaper(style);
        let mut cluster = ShapedCluster::new();
        cluster_shaper.shape("H", &mut cluster);
        assert_eq!(cluster.len(), 1);
        // from ttx, gid 1 is "H"
        assert_eq!(cluster[0].id, GlyphId::new(1));
    }

    fn conditional_gsub(add_defaults: bool, alternate: bool, conditional: bool) -> Vec<u8> {
        fn words(values: &[u16]) -> Vec<u8> {
            values
                .iter()
                .flat_map(|value| value.to_be_bytes())
                .collect()
        }
        fn offset16(bytes: &mut [u8], pos: usize, value: usize) {
            bytes[pos..pos + 2].copy_from_slice(&(value as u16).to_be_bytes());
        }
        fn offset32(bytes: &mut [u8], pos: usize, value: usize) {
            bytes[pos..pos + 4].copy_from_slice(&(value as u32).to_be_bytes());
        }
        let mut bytes = words(&[1, 1, 14, 0, 0, 0, 0]);
        // Latin default language system with one c2sc feature.
        bytes.extend(words(&[1, 0x6c61, 0x746e, 8, 4, 0, 0, 0xffff, 1, 0]));
        let start = bytes.len();
        offset16(&mut bytes, 6, start);
        bytes.extend(words(&[1, 0x6332, 0x7363, 8, 0, 1, 0]));
        let start = bytes.len();
        offset16(&mut bytes, 8, start);
        // Lookup 0: H -> gid 8; lookup 1: H -> gid 9.
        bytes.extend(words(&[2, 6, 28]));
        for output in [8, 9] {
            bytes.extend(words(&[1, 0, 1, 8, 2, 8, 1, output, 1, 1, 1]));
        }
        let fv = bytes.len();
        offset32(&mut bytes, 10, fv);
        bytes.extend(words(&[1, 1, 0, u16::from(alternate)]));
        if alternate {
            // Universal feature variation; substitute lookup 1 for lookup 0.
            bytes.extend(words(&[0, 0, 0, 0]));
        }
        bytes.extend(words(&[0, 1, 0, 0, 0]));
        let record = bytes.len() - 6;
        let fl = bytes.len();
        offset32(&mut bytes, record + 2, fl - fv);
        bytes.extend(words(&[1, 0, u16::from(add_defaults), 0, 1, 0, 0, 0, 0]));
        let list = bytes.len();
        offset32(&mut bytes, fl + 14, list - fl);
        bytes.extend(words(&[2, 1, 1])); // Duplicate indices must be deduplicated.
        if conditional {
            let condition = bytes.len();
            offset32(&mut bytes, fl + 10, condition - fl);
            bytes.extend(words(&[1, 0, 0x1000, 0x4000])); // Axis 0 in [0.25, 1].
        }
        if alternate {
            let substitution = bytes.len();
            offset32(&mut bytes, fv + 12, substitution - fv);
            bytes.extend(words(&[1, 0, 1, 0, 0, 12, 0, 1, 1]));
        }
        bytes
    }

    #[test]
    fn conditional_lookups_shape_metrics_at_current_location() {
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let style = &style::STYLE_CLASSES[style::StyleClass::LATN_C2SC];
        for add_defaults in [false, true] {
            for alternate in [false, true] {
                for conditional in [false, true] {
                    let bytes = conditional_gsub(add_defaults, alternate, conditional);
                    for coord in [0.0, 0.5] {
                        let coords = [F2Dot14::from_f32(coord)];
                        // Empty and explicitly zero coordinates select the same lookups.
                        for coords in [coords.as_slice(), if coord == 0.0 { &[] } else { &coords }]
                        {
                            let context = FontRefContext::new(&font, coords);
                            let mut shaper = Shaper::new(&context, ShaperMode::BestEffort);
                            shaper.gsub = Some(Gsub::read(FontData::new(&bytes)).unwrap());
                            let mut expected = Vec::new();
                            if add_defaults {
                                expected.push(u16::from(alternate));
                            }
                            if !conditional || coord >= 0.25 {
                                expected.push(1);
                            }
                            expected.sort_unstable();
                            expected.dedup();
                            assert_eq!(shaper.lookup_indices(0, false), Some(expected.clone()));
                            assert_eq!(shaper.lookup_indices(0, true), Some(vec![0, 1]));
                            let mut cluster = ShapedCluster::new();
                            shaper.cluster_shaper(style).shape("H", &mut cluster);
                            let output = expected
                                .first()
                                .map(|index| GlyphId::new(8 + u32::from(*index)));
                            assert_eq!(cluster.first().map(|glyph| glyph.id), output);
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn feature_variation_work_is_bounded() {
        fn words(values: &[u16]) -> Vec<u8> {
            values
                .iter()
                .flat_map(|value| value.to_be_bytes())
                .collect()
        }
        const RECORDS: u16 = 100;
        const LOOKUPS: u16 = 1000;
        // Header, then a feature list with one empty feature.
        let mut bytes = words(&[1, 1, 0, 14, 0, 0, 30]);
        bytes.extend(words(&[1, 0x6332, 0x7363, 8, 0, 0]));
        assert_eq!(bytes.len(), 26);
        bytes.extend(words(&[0, 0]));
        // Feature variations: each record has its own substitution table,
        // whose alternate feature repeats the record's index.
        let fv = bytes.len();
        bytes.extend(words(&[1, 0, 0, RECORDS]));
        let tables = 8 + RECORDS as usize * 8;
        let table_len = 16 + LOOKUPS as usize * 2;
        for i in 0..RECORDS as usize {
            let offset = (tables + i * table_len) as u32;
            bytes.extend([0; 4]);
            bytes.extend(offset.to_be_bytes());
        }
        for i in 0..RECORDS {
            bytes.extend(words(&[1, 0, 1, 0, 0, 12, 0, LOOKUPS]));
            bytes.extend(words(&vec![i; LOOKUPS as usize]));
        }
        assert_eq!(bytes.len(), fv + tables + RECORDS as usize * table_len);
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let context = FontRefContext::new(&font, &[]);
        let mut shaper = Shaper::new(&context, ShaperMode::BestEffort);
        shaper.gsub = Some(Gsub::read(FontData::new(&bytes)).unwrap());
        let lookups = shaper.lookup_indices(0, true).unwrap();
        let per_record = 1 + LOOKUPS as usize;
        let expected = MAX_FEATURE_VARIATION_WORK / per_record;
        assert!(expected < RECORDS as usize);
        assert_eq!(lookups, (0..expected as u16).collect::<Vec<_>>());
    }

    #[test]
    fn conditional_coverage_includes_outputs_from_all_locations() {
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let bytes = conditional_gsub(false, false, true);
        let context = FontRefContext::new(&font, &[]);
        let mut shaper = Shaper::new(&context, ShaperMode::BestEffort);
        shaper.gsub = Some(Gsub::read(FontData::new(&bytes)).unwrap());
        let style = &style::STYLE_CLASSES[style::StyleClass::LATN_C2SC];
        let mut styles = [GlyphStyle::default(); 10];
        let mut visited = [0; 1];
        assert!(shaper.compute_coverage(
            style,
            ShaperCoverageKind::Script,
            &mut styles,
            &mut VisitedLookupSet::new(&mut visited)
        ));
        assert_eq!(styles[8].style_index(), Some(style.index as u16));
        assert_eq!(styles[9].style_index(), Some(style.index as u16));
    }

    #[test]
    fn extended_single_substitutions_preserve_and_wrap_24bit_ids() {
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let context = FontRefContext::new(&font, &[]);
        let shaper = Shaper::new(&context, ShaperMode::BestEffort);
        let style = &style::STYLE_CLASSES[style::StyleClass::LATN_C2SC];
        for (subtable, expected) in [
            // SingleSubst3: gid 65536 plus -65537 wraps to 0xFFFFFF.
            (vec![0, 3, 0, 0, 0, 9, 0xFE, 0xFF, 0xFF], 0xFFFFFF),
            // SingleSubst4: one explicit 24-bit replacement.
            (vec![0, 4, 0, 0, 0, 12, 0, 0, 1, 0x12, 0x34, 0x56], 0x123456),
        ] {
            // LookupList with a single type-1 lookup and one subtable.
            let mut bytes = vec![0, 1, 0, 4, 0, 1, 0, 0, 0, 1, 0, 8];
            bytes.extend(subtable);
            bytes.extend([0, 3, 0, 0, 1, 1, 0, 0]); // Coverage3: gid 65536
            let mut cluster_shaper = shaper.cluster_shaper(style);
            cluster_shaper.lookup_list = Some(SubstitutionLookupList::from(
                OriginalSubstitutionLookupList::read(FontData::new(&bytes)).unwrap(),
            ));
            let mut cluster = ShapedCluster::new();
            cluster.push(ShapedGlyph {
                id: GlyphId::new(65536),
                y_offset: 0,
            });
            assert!(cluster_shaper.apply_lookup(0, &mut cluster, 0, 0));
            assert_eq!(cluster[0].id, GlyphId::new(expected));
        }
    }

    #[test]
    fn exceed_max_depth() {
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let context = FontRefContext::new(&font, &[]);
        let shaper = Shaper::new(&context, ShaperMode::BestEffort);
        let style = &style::STYLE_CLASSES[style::StyleClass::LATN];
        // Build a lookup chain exceeding our max depth
        let mut bad_lookup_builder = BadLookupBuilder::default();
        for i in 0..MAX_NESTING_DEPTH {
            // each lookup calls the next
            bad_lookup_builder.lookups.push(i as u16 + 1);
        }
        let lookup_list_buf = bad_lookup_builder.build();
        let lookup_list = SubstitutionLookupList::from(
            OriginalSubstitutionLookupList::read(FontData::new(&lookup_list_buf)).unwrap(),
        );
        let mut set_buf = [0u8; 8192];
        let mut visited_set = VisitedLookupSet(&mut set_buf);
        let mut gsub_handler = GsubHandler::new(
            shaper.context,
            &lookup_list,
            style,
            &mut [],
            &mut visited_set,
        );
        assert_eq!(
            gsub_handler.process_lookup(0),
            Err(ProcessLookupError::ExceededMaxDepth)
        );
    }

    #[test]
    fn dont_cycle_forever() {
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let context = FontRefContext::new(&font, &[]);
        let shaper = Shaper::new(&context, ShaperMode::BestEffort);
        let style = &style::STYLE_CLASSES[style::StyleClass::LATN];
        // Build a lookup chain that cycles; 0 calls 1 which calls 0
        let mut bad_lookup_builder = BadLookupBuilder::default();
        bad_lookup_builder.lookups.push(1);
        bad_lookup_builder.lookups.push(0);
        let lookup_list_buf = bad_lookup_builder.build();
        let lookup_list = SubstitutionLookupList::from(
            OriginalSubstitutionLookupList::read(FontData::new(&lookup_list_buf)).unwrap(),
        );
        let mut set_buf = [0u8; 8192];
        let mut visited_set = VisitedLookupSet(&mut set_buf);
        let mut gsub_handler = GsubHandler::new(
            shaper.context,
            &lookup_list,
            style,
            &mut [],
            &mut visited_set,
        );
        gsub_handler.process_lookup(0).unwrap();
    }

    #[test]
    fn finish_with_empty_glyph_styles() {
        let font = FontRef::new(font_test_data::NOTOSERIF_AUTOHINT_SHAPING).unwrap();
        let context = FontRefContext::new(&font, &[]);
        let shaper = Shaper::new(&context, ShaperMode::BestEffort);
        let style = &style::STYLE_CLASSES[style::StyleClass::LATN];
        let lookup_list_buf = BadLookupBuilder::default().build();
        let lookup_list = SubstitutionLookupList::from(
            OriginalSubstitutionLookupList::read(FontData::new(&lookup_list_buf)).unwrap(),
        );
        let mut set_buf = [0u8; 8192];
        let mut visited_set = VisitedLookupSet(&mut set_buf);
        let gsub_handler = GsubHandler::new(
            shaper.context,
            &lookup_list,
            style,
            &mut [],
            &mut visited_set,
        );
        assert_eq!(gsub_handler.finish(), None);
    }

    #[test]
    fn visited_set() {
        let count = 2341u16;
        let n_bytes = (count as usize).div_ceil(8);
        let mut set_buf = vec![0u8; n_bytes];
        let mut set = VisitedLookupSet::new(&mut set_buf);
        for i in 0..count {
            assert!(set.insert(i));
            assert!(!set.insert(i));
        }
        for byte in &set_buf[0..set_buf.len() - 1] {
            assert_eq!(*byte, 0xFF);
        }
        assert_eq!(*set_buf.last().unwrap(), 0b00011111);
    }

    #[derive(Default)]
    struct BadLookupBuilder {
        /// Just a list of nested lookup indices for each generated lookup
        lookups: Vec<u16>,
    }

    impl BadLookupBuilder {
        fn build(&self) -> Vec<u8> {
            // Full byte size of a contextual format 3 lookup with one
            // subtable and one nested lookup
            const CONTEXT3_FULL_SIZE: usize = 18;
            let mut buf = BeBuffer::default();
            // LookupList table
            // count
            buf = buf.push(self.lookups.len() as u16);
            // offsets for each lookup
            let base_offset = 2 + 2 * self.lookups.len();
            for i in 0..self.lookups.len() {
                buf = buf.push((base_offset + i * CONTEXT3_FULL_SIZE) as u16);
            }
            // now the actual lookups
            for nested_ix in &self.lookups {
                // lookup type: GSUB contextual substitution
                buf = buf.push(5u16);
                // lookup flag
                buf = buf.push(0u16);
                // subtable count
                buf = buf.push(1u16);
                // offset to single subtable (always 8 bytes from start of lookup)
                buf = buf.push(8u16);
                // start of subtable, format == 3
                buf = buf.push(3u16);
                // number of glyphs in sequence
                buf = buf.push(0u16);
                // sequence lookup count
                buf = buf.push(1u16);
                // (no coverage offsets)
                // sequence lookup (sequence index, lookup index)
                buf = buf.push(0u16).push(*nested_ix);
            }
            buf.to_vec()
        }
    }
}
