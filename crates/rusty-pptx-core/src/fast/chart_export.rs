//! Chart export: the chart caches of every chart frame, addressed, without building the rest of
//! the deck.

use std::collections::HashMap;
use std::rc::Rc;
use std::sync::Arc;

use super::budget::MAX_GROUP_DEPTH;
use super::ctx::{Ctx, FastError, Res, to_i64};
use super::extract::{Dangling, ListItem, SlideRef, presentation_part};
use super::model::{ChartModel, Diagnostic};
use super::source::Source;
use crate::error::Error;
use crate::py::parse_int;
use crate::qn;
use crate::xml::{Document, NodeId, NodeKind, QName};

/// The number format of one chart data source's cache or of data labels, as stored.
#[derive(Debug, PartialEq)]
pub struct ChartNumberFormatModel {
    /// The plot path for `cat`, the series path for the other caches. For `dLbls` the plot or
    /// series that owns the labels, and for `dLbl` that path plus the label's `c:idx`.
    pub path: Vec<u32>,
    /// `cat`, `val`, `yVal`, `xVal`, `bubbleSize`, `dLbls` or `dLbl`.
    pub source: &'static str,
    pub code: Arc<str>,
    /// `@sourceLinked` of a label format; `None` for a cache's.
    pub source_linked: Option<bool>,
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
            let code = self.shared_text(code);
            self.formats.push(ChartNumberFormatModel {
                path: self.path.clone(),
                source: name,
                code,
                source_linked: None,
            });
        }
        Ok(())
    }

    /// The data-label formats of a plot, whose path is current, in the order of its XML: those of
    /// its own `c:dLbls` and of each series in `series`, which keeps its position there.
    pub(super) fn collect_plot_labels(
        &mut self,
        doc: &Document,
        x_chart: NodeId,
        series: &[NodeId],
    ) -> Res<()> {
        let positions: HashMap<NodeId, u32> = series.iter().copied().zip(0u32..).collect();
        let labels = qn!("c:dLbls");
        let own = doc.first_child_named(x_chart, &labels)?;
        for child in doc.children(x_chart)? {
            if Some(child) == own {
                self.collect_label_formats(doc, child)?;
            } else if let Some(&position) = positions.get(&child)
                && let Some(of_series) = doc.first_child_named(child, &labels)?
            {
                self.path.push(position);
                let read = self.collect_label_formats(doc, of_series);
                self.path.pop();
                read?;
            }
        }
        Ok(())
    }

    /// The formats of one `c:dLbls`, which belongs to the plot or series at the current path.
    fn collect_label_formats(&mut self, doc: &Document, labels: NodeId) -> Res<()> {
        let (label, num_fmt) = (qn!("c:dLbl"), qn!("c:numFmt"));
        // As for a `c:dLbl`, a second `c:numFmt` is not read.
        let own = doc.first_child_named(labels, &num_fmt)?;
        for child in doc.children(labels)? {
            if Some(child) == own {
                self.label_format(doc, child, "dLbls", None)?;
            } else if self.is(doc, child, &label)?
                && let Some(format) = doc.first_child_named(child, &num_fmt)?
            {
                let idx = match doc.first_child_named(child, &qn!("c:idx"))? {
                    Some(idx) => doc.attr(idx, &QName::from_parts(None, "val"))?,
                    None => None,
                };
                let idx = idx
                    .and_then(|text| parse_int(text).as_ref().and_then(to_i64))
                    .and_then(|idx| u32::try_from(idx).ok());
                match idx {
                    Some(idx) => self.label_format(doc, format, "dLbl", Some(idx))?,
                    None => self.diag("chart-malformed", "data label has no usable c:idx")?,
                }
            }
        }
        Ok(())
    }

    fn label_format(
        &mut self,
        doc: &Document,
        num_fmt: NodeId,
        source: &'static str,
        idx: Option<u32>,
    ) -> Res<()> {
        let Some(code) = doc.attr(num_fmt, &QName::from_parts(None, "formatCode"))? else {
            return self.diag("chart-malformed", "data label format has no formatCode");
        };
        let code = self.shared_text(code.to_owned());
        let linked = QName::from_parts(None, "sourceLinked");
        let source_linked = self.bool_attr(doc, num_fmt, &linked)?;
        let mut path = self.path.clone();
        path.extend(idx);
        self.formats.push(ChartNumberFormatModel {
            path,
            source,
            code,
            source_linked,
        });
        Ok(())
    }
}
