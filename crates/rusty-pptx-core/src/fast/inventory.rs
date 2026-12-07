//! What a deck contains, summarised: each slide is folded into a few counts and sets in the
//! worker that reads it, and its trees are dropped with its scope.

use std::collections::BTreeSet;
use std::rc::Rc;
use std::sync::atomic::{AtomicUsize, Ordering};

use rustc_hash::{FxHashMap, FxHashSet};

use super::budget::MAX_GROUP_DEPTH;
use super::ctx::{Carry, Ctx, FastError, Res};
use super::extract::{ListItem, SlideRef, slide_header};
use super::lean::{LeanIndex, Scope, Shared};
use super::model::InventoryModel;
use super::source::{RelTarget, Source};
use super::text::latin_typeface;
use crate::opc::constants::rt;
use crate::opc::zipio::PARALLEL_MEMBERS;
use crate::xml::{Document, NodeId, NodeKind, map_largest_first_with_state};

/// What one slide adds to the inventory.
#[derive(Default)]
struct SlideSummary {
    kinds: FxHashMap<&'static str, i64>,
    fonts: FxHashSet<String>,
    layout: Option<(String, String)>,
    has_notes: bool,
}

impl<S: Source> Ctx<'_, S> {
    fn slide_summary(&mut self, slide: S::Part) -> Res<SlideSummary> {
        let src = self.src;
        let q = Rc::clone(&self.q);
        let mut summary = SlideSummary::default();
        let doc = src.part_tree(slide)?;
        let tree = match doc.first_child_named(doc.root(), &q.c_sld)? {
            Some(c) => doc.first_child_named(c, &q.sp_tree)?,
            None => None,
        };
        if let Some(tree) = tree {
            self.summarise_shapes(doc, tree, 0, &mut summary)?;
        }
        if let Ok(layout) = src.related_by_type(Some(slide), rt::SLIDE_LAYOUT) {
            let name = self.c_sld_name(src.part_tree(layout)?)?;
            summary.layout = Some((src.part_name(layout), name));
        }
        summary.has_notes = src.related_by_type(Some(slide), rt::NOTES_SLIDE).is_ok();
        Ok(summary)
    }

    fn summarise_shapes(
        &mut self,
        doc: &Document,
        parent: NodeId,
        groups: usize,
        summary: &mut SlideSummary,
    ) -> Res<()> {
        let q = Rc::clone(&self.q);
        for el in doc.children(parent)? {
            if doc.kind(el)? != NodeKind::Element || !self.is_shape_tag(doc, el)? {
                continue;
            }
            let name = doc.name(el)?;
            let has_ph = self.ph_element(doc, el)?.is_some();
            let kind = self.kind(doc, el, &name, has_ph, groups > 0)?;
            *summary.kinds.entry(kind).or_insert(0) += 1;
            if name == q.sp {
                if let Some(body) = doc.first_child_named(el, &q.tx_body)? {
                    self.frame_fonts(doc, body, summary)?;
                }
            } else if name == q.graphic_frame {
                if let Some(tbl) = self.graphic_child(doc, el, &q.tbl)? {
                    for tr in doc.children(tbl)? {
                        if !self.is(doc, tr, &q.tr)? {
                            continue;
                        }
                        for tc in doc.children(tr)? {
                            if !self.is(doc, tc, &q.tc)? {
                                continue;
                            }
                            if let Some(body) = doc.first_child_named(tc, &q.a_tx_body)? {
                                self.frame_fonts(doc, body, summary)?;
                            }
                        }
                    }
                }
            } else if name == q.grp_sp {
                if groups >= MAX_GROUP_DEPTH {
                    return Err(FastError::Budget(format!(
                        "more than {MAX_GROUP_DEPTH} nested groups"
                    )));
                }
                self.summarise_shapes(doc, el, groups + 1, summary)?;
            }
        }
        Ok(())
    }

    /// The explicit Latin typeface of every run in a text body.
    fn frame_fonts(&self, doc: &Document, body: NodeId, summary: &mut SlideSummary) -> Res<()> {
        let q = &self.q;
        for p in doc.children(body)? {
            if !self.is(doc, p, &q.a_p)? {
                continue;
            }
            for r in doc.children(p)? {
                if !self.is(doc, r, &q.a_r)? {
                    continue;
                }
                let Some(r_pr) = doc.first_child_named(r, &q.r_pr)? else {
                    continue;
                };
                if let Some(face) = latin_typeface(doc, r_pr, q)?.flatten()
                    && !face.is_empty()
                    && !summary.fonts.contains(face)
                {
                    summary.fonts.insert(face.to_owned());
                }
            }
        }
        Ok(())
    }
}

impl LeanIndex<'_> {
    /// The inventory of this index; `workers` is the most threads slides are read on.
    pub fn inventory(&self, workers: usize) -> Res<InventoryModel> {
        let shared = Shared::new(self);
        let header = Scope::new(self, &shared, Vec::new());
        let mut cx = Ctx::new(&header, false);
        let (slide_width, slide_height, list) = slide_header(&mut cx)?;
        let refs: Vec<(usize, &SlideRef<u32>)> = list
            .iter()
            .filter_map(|item| match item {
                ListItem::Slide(r) => Some(r),
                ListItem::Diag(_) => None,
            })
            .enumerate()
            .collect();
        let failed = AtomicUsize::new(usize::MAX);
        let done = map_largest_first_with_state(
            &refs,
            workers,
            PARALLEL_MEMBERS,
            |(_, r)| self.parts[r.part as usize].stored as usize,
            Carry::new,
            |carry, &(at, r)| -> Option<Res<SlideSummary>> {
                if at > failed.load(Ordering::Relaxed) {
                    return None;
                }
                let scope = Scope::new(self, &shared, vec![r.part]);
                let mut slide_cx = Ctx::resume(&scope, false, carry);
                let summary = slide_cx.slide_summary(r.part);
                slide_cx.suspend(carry);
                if summary.is_err() {
                    failed.fetch_min(at, Ordering::Relaxed);
                }
                Some(summary)
            },
        );

        let mut model = InventoryModel {
            slide_width,
            slide_height,
            ..InventoryModel::default()
        };
        let mut kinds: FxHashMap<&'static str, i64> = FxHashMap::default();
        let mut fonts: BTreeSet<String> = BTreeSet::new();
        let mut layouts: BTreeSet<(String, String)> = BTreeSet::new();
        for summary in done {
            let summary = summary.expect("slides before the first error")?;
            model.slide_count += 1;
            for (kind, n) in summary.kinds {
                *kinds.entry(kind).or_insert(0) += n;
            }
            fonts.extend(summary.fonts);
            layouts.extend(summary.layout);
            model.has_notes_count += i64::from(summary.has_notes);
        }
        let mut kinds: Vec<_> = kinds.into_iter().collect();
        kinds.sort_unstable();
        model.shape_counts = kinds;
        model.fonts_used = fonts.into_iter().collect();
        model.layouts_used = layouts.into_iter().collect();
        model.media = self
            .select_media()?
            .into_iter()
            .map(|selected| selected.item)
            .collect();
        model.external_links = self.external_links();
        Ok(model)
    }

    /// Every external relationship target of the package and its reachable parts, sorted, once.
    fn external_links(&self) -> Vec<String> {
        let all = std::iter::once(&self.root).chain(self.parts.iter().map(|p| &p.rels));
        let links: BTreeSet<&str> = all
            .flat_map(|rels| &rels.list)
            .filter_map(|rel| match &rel.target {
                RelTarget::External(url) => Some(url.as_str()),
                RelTarget::Part(_) => None,
            })
            .collect();
        links.into_iter().map(str::to_owned).collect()
    }
}
