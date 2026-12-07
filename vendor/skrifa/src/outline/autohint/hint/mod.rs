//! Entry point to hinting algorithm.

pub(crate) mod diacritics;
mod edges;
mod outline;

use super::{
    metrics::{scale_style_metrics, Scale, UnscaledStyleMetrics},
    outline::Outline,
    recorder::HintsRecorder,
    style::{GlyphStyle, ScriptGroup},
    topo::{self, Axis, Dimension},
    QuirksMode, ScaleFlags,
};

/// Captures adjusted horizontal scale and outer edge positions to be used
/// for horizontal metrics adjustments.
#[derive(Copy, Clone, PartialEq, Default, Debug)]
pub(crate) struct EdgeMetrics {
    pub left_opos: i32,
    pub left_pos: i32,
    pub right_opos: i32,
    pub right_pos: i32,
}

#[derive(Copy, Clone, PartialEq, Default, Debug)]
pub(crate) struct HintedMetrics {
    pub x_scale: i32,
    /// This will be `None` when we've identified fewer than two horizontal
    /// edges in the outline. This will occur for empty outlines and outlines
    /// that are degenerate (all x coordinates have the same value, within
    /// a threshold). In these cases, horizontal metrics will not be adjusted.
    pub edge_metrics: Option<EdgeMetrics>,
}

/// Applies the complete hinting process to a latin outline.
///
/// See <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/aflatin.c#L3554>
///
/// `adjustment` is what FreeType 2.14 knows about the glyph's code point as a diacritic
/// or a base glyph for one: the flags of `diacritics::adjustment_flags`.
pub(crate) fn hint_outline(
    outline: &mut Outline,
    metrics: &UnscaledStyleMetrics,
    scale: &Scale,
    glyph_style: Option<GlyphStyle>,
    adjustment: u16,
) -> HintedMetrics {
    hint_outline_impl(outline, metrics, scale, glyph_style, adjustment, None).hinted_metrics
}

pub(crate) struct HintedPlan {
    pub hinted_metrics: HintedMetrics,
    pub axes: [Option<Axis>; 2],
}

pub(crate) fn hint_outline_with_recorder(
    outline: &mut Outline,
    metrics: &UnscaledStyleMetrics,
    scale: &Scale,
    glyph_style: Option<GlyphStyle>,
    recorder: &mut HintsRecorder,
) -> HintedPlan {
    hint_outline_impl(outline, metrics, scale, glyph_style, 0, Some(recorder))
}

fn hint_outline_impl(
    outline: &mut Outline,
    metrics: &UnscaledStyleMetrics,
    scale: &Scale,
    glyph_style: Option<GlyphStyle>,
    adjustment: u16,
    mut recorder: Option<&mut HintsRecorder>,
) -> HintedPlan {
    let quirks = if recorder.is_some() {
        QuirksMode::Aot
    } else {
        QuirksMode::Jit
    };
    // FreeType does not hint an outline without points.
    let jit_latin = quirks == QuirksMode::Jit
        && metrics.style_class().script.group == ScriptGroup::Default
        && !outline.points.is_empty();
    let diacritics = diacritics::Plan { flags: adjustment };
    let mut accent_height_limit = 0;
    let scaled_metrics = scale_style_metrics(metrics, *scale, quirks);
    let scale = &scaled_metrics.scale;
    let mut axis = Axis::default();
    let hint_top_to_bottom = metrics.style_class().script.hint_top_to_bottom;
    outline.scale(&scaled_metrics.scale);
    let mut hinted_metrics = HintedMetrics {
        x_scale: scale.x_scale,
        ..Default::default()
    };
    let group = metrics.style_class().script.group;
    let mut axes = [const { None }; 2];
    // For default script group, we don't proceed with hinting if we're
    // missing alignment zones. FreeType swaps in a "dummy" hinter here
    // See <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/autofit/afglobal.c#L475>
    if group == ScriptGroup::Default && scaled_metrics.axes[1].blues.is_empty() {
        return HintedPlan {
            hinted_metrics,
            axes,
        };
    }
    for dim in [Dimension::Horizontal, Dimension::Vertical] {
        if (dim == Dimension::Horizontal && scale.flags.contains(ScaleFlags::NO_HORIZONTAL))
            || (dim == Dimension::Vertical && scale.flags.contains(ScaleFlags::NO_VERTICAL))
        {
            continue;
        }
        axis.reset(dim, outline.orientation);
        if jit_latin && dim == Dimension::Vertical && diacritics.is_tilde() {
            diacritics.stretch_tildes(outline);
        }
        topo::compute_segments(outline, &mut axis, group);
        topo::link_segments(
            outline,
            &mut axis,
            scaled_metrics.axes[dim].scale,
            group,
            metrics.axes[dim].max_width(),
        );
        topo::compute_edges(
            &mut axis,
            &scaled_metrics.axes[dim],
            hint_top_to_bottom,
            scaled_metrics.scale.y_scale,
            group,
        );
        if dim == Dimension::Vertical {
            if jit_latin && adjustment != 0 {
                let blues = &scaled_metrics.axes[dim].blues;
                let capital = diacritics::BaseBlues::new(blues, true);
                let small = diacritics::BaseBlues::new(blues, false);
                accent_height_limit = diacritics.accent_height_limit(
                    &capital,
                    &small,
                    scale.units_per_em,
                    scale.y_scale,
                );
                diacritics.ignore_blues(&mut axis, &capital, &small);
            }
            if group != ScriptGroup::Default
                || glyph_style
                    .map(|style| !style.is_non_base())
                    .unwrap_or(true)
            {
                topo::compute_blue_edges(
                    &mut axis,
                    scale,
                    &metrics.axes[dim].blues,
                    &scaled_metrics.axes[dim].blues,
                    group,
                );
            }
        } else {
            hinted_metrics.x_scale = scaled_metrics.axes[0].scale;
        }
        let hint_horizontal = !scale.flags.contains(ScaleFlags::NO_HORIZONTAL);
        let hint_vertical = !scale.flags.contains(ScaleFlags::NO_VERTICAL);
        let serif_check = jit_latin.then(|| edges::SerifCheck {
            points: outline.points.as_slice(),
            coordinate: match (dim, hint_horizontal, hint_vertical) {
                (Dimension::Horizontal, _, true) => |point| point.fx,
                (Dimension::Horizontal, _, false) => |point| point.fy,
                (Dimension::Vertical, true, _) => |point| point.ox,
                (Dimension::Vertical, false, _) => |point| point.fx,
            },
        });
        edges::hint_edges(
            &mut axis,
            &scaled_metrics.axes[dim],
            group,
            scale,
            hint_top_to_bottom,
            serif_check,
            recorder.as_deref_mut(),
        );
        outline::align_edge_points(outline, &axis, group, scale);
        outline::align_strong_points(outline, &mut axis, recorder.as_deref_mut());
        outline::align_weak_points(outline, dim);
        if jit_latin && dim == Dimension::Vertical && adjustment != 0 {
            diacritics::apply_vertical_separation(outline, adjustment, accent_height_limit);
        }
        if dim == Dimension::Horizontal && axis.edges.len() > 1 {
            let left = axis.edges.first().unwrap();
            let right = axis.edges.last().unwrap();
            hinted_metrics.edge_metrics = Some(EdgeMetrics {
                left_pos: left.pos,
                left_opos: left.opos,
                right_pos: right.pos,
                right_opos: right.opos,
            });
        }
        if recorder.is_some() {
            axes[dim as usize] = Some(axis.clone());
        }
    }
    HintedPlan {
        hinted_metrics,
        axes,
    }
}
