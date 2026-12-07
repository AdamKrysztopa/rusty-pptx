//! Chart export: the chart caches of every chart frame, addressed, without building the rest of
//! the deck.

use std::rc::Rc;

use super::budget::MAX_GROUP_DEPTH;
use super::ctx::{Ctx, FastError, Res};
use super::extract::{Dangling, ListItem, SlideRef, presentation_part};
use super::model::{ChartModel, Diagnostic};
use super::source::Source;
use crate::error::Error;
use crate::xml::{Document, NodeId, NodeKind};

/// The cached number format of one chart data source, as stored.
#[derive(Debug, PartialEq)]
pub struct ChartNumberFormatModel {
    /// The plot path for `cat`, the series path otherwise.
    pub path: Vec<u32>,
    /// `cat`, `val`, `yVal`, `xVal` or `bubbleSize`.
    pub source: &'static str,
    pub code: String,
}

/// One chart frame: where it is, what its chart part holds and what was said about it.
#[derive(Debug, PartialEq)]
pub struct ChartDataModel {
    pub slide_index: i64,
    pub slide_id: i64,
    pub path: Vec<u32>,
    pub chart: ChartModel,
    pub number_formats: Vec<ChartNumberFormatModel>,
    pub diagnostics: Vec<Diagnostic>,
}

pub(super) fn unresolved(what: String) -> FastError {
    FastError::Core(Error::Value(what))
}

/// The chart frames of every slide, in slide-list order and depth-first shape order. A chart
/// that cannot be read is an error, so a missing chart never passes as a complete export.
pub fn extract_charts<S: Source>(src: &S) -> Result<Vec<ChartDataModel>, FastError> {
    let main = presentation_part(src)?;
    let mut cx = Ctx::new(src, false);
    cx.export = true;
    cx.partname = Some(src.part_name(main));
    let slides = chart_slides(&mut cx, main)?;
    let mut out = Vec::new();
    for slide in &slides {
        cx.slide_charts(slide, &mut out)?;
    }
    Ok(out)
}

/// The slides the presentation lists; one that names no slide part is an error, so a missing
/// slide never passes as a complete export.
pub(super) fn chart_slides<S: Source>(
    cx: &mut Ctx<'_, S>,
    main: S::Part,
) -> Res<Vec<SlideRef<S::Part>>> {
    let doc = cx.src.part_tree(main)?;
    let q = Rc::clone(&cx.q);
    let Some(list) = doc.first_child_named(doc.root(), &q.sld_id_lst)? else {
        return Ok(Vec::new());
    };
    let items = cx.slide_list(doc, list, main, None, Dangling::Fail, 0)?;
    Ok(items
        .into_iter()
        .filter_map(|item| match item {
            ListItem::Slide(slide) => Some(slide),
            ListItem::Diag(_) => None,
        })
        .collect())
}

impl<S: Source> Ctx<'_, S> {
    pub(super) fn slide_charts(
        &mut self,
        slide: &SlideRef<S::Part>,
        out: &mut Vec<ChartDataModel>,
    ) -> Res<()> {
        let (index, slide_id, part) = (slide.index, slide.slide_id, slide.part);
        let src = self.src;
        let outer = self.partname.replace(src.part_name(part));
        self.slide_index = Some(index);
        self.path.clear();
        let doc = src.part_tree(part)?;
        let tree = match doc.first_child_named(doc.root(), &self.q.c_sld)? {
            Some(c) => doc.first_child_named(c, &self.q.sp_tree)?,
            None => None,
        };
        if let Some(tree) = tree {
            self.chart_frames(doc, tree, part, slide_id, 0, out)?;
        }
        self.slide_index = None;
        self.partname = outer;
        Ok(())
    }

    /// The chart frames below `parent`. Every shape child takes a path step, a chart or not.
    fn chart_frames(
        &mut self,
        doc: &Document,
        parent: NodeId,
        owner: S::Part,
        slide_id: i64,
        groups: usize,
        out: &mut Vec<ChartDataModel>,
    ) -> Res<()> {
        let q = Rc::clone(&self.q);
        let mut position = 0u32;
        for child in doc.children(parent)? {
            if doc.kind(child)? != NodeKind::Element || !self.is_shape_tag(doc, child)? {
                continue;
            }
            self.path.push(position);
            position += 1;
            let name = doc.name(child)?;
            if name == q.grp_sp {
                if groups >= MAX_GROUP_DEPTH {
                    return Err(FastError::Budget(format!(
                        "more than {MAX_GROUP_DEPTH} nested groups"
                    )));
                }
                self.chart_frames(doc, child, owner, slide_id, groups + 1, out)?;
            } else if name == q.graphic_frame
                && self.graphic_child(doc, child, &q.c_chart)?.is_some()
            {
                out.push(self.chart_frame(doc, child, owner, slide_id)?);
            }
            self.path.pop();
        }
        Ok(())
    }

    fn chart_frame(
        &mut self,
        doc: &Document,
        frame: NodeId,
        owner: S::Part,
        slide_id: i64,
    ) -> Res<ChartDataModel> {
        let outer_diags = std::mem::take(&mut self.diags);
        let outer_formats = std::mem::take(&mut self.formats);
        let read = self.chart(doc, frame, owner);
        let diagnostics = std::mem::replace(&mut self.diags, outer_diags);
        let number_formats = std::mem::replace(&mut self.formats, outer_formats);
        let chart = read?.ok_or_else(|| unresolved("chart frame names no chart".to_owned()))?;
        Ok(ChartDataModel {
            slide_index: self.slide_index.unwrap_or(0),
            slide_id,
            path: self.path.clone(),
            chart,
            number_formats,
            diagnostics,
        })
    }

    /// The `c:formatCode` of a data source's numeric cache, `None` for a string cache or a cache
    /// without one; an empty code is kept.
    fn format_code(&self, doc: &Document, source: NodeId) -> Res<Option<String>> {
        let numeric = crate::qn!("c:numRef");
        let cache = crate::qn!("c:numCache");
        let literal = crate::qn!("c:numLit");
        let holder = match doc.first_child_named(source, &numeric)? {
            Some(reference) => doc.first_child_named(reference, &cache)?,
            None => doc.first_child_named(source, &literal)?,
        };
        let Some(holder) = holder else {
            return Ok(None);
        };
        let code = crate::qn!("c:formatCode");
        Ok(match doc.first_child_named(holder, &code)? {
            Some(node) => Some(doc.text(node)?.unwrap_or("").to_owned()),
            None => None,
        })
    }

    /// Records the format of `source` at the current path.
    pub(super) fn collect_format(
        &mut self,
        doc: &Document,
        source: Option<NodeId>,
        name: &'static str,
    ) -> Res<()> {
        let Some(source) = source else {
            return Ok(());
        };
        if let Some(code) = self.format_code(doc, source)? {
            self.formats.push(ChartNumberFormatModel {
                path: self.path.clone(),
                source: name,
                code,
            });
        }
        Ok(())
    }
}
