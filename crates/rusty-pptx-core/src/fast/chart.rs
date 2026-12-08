//! A chart frame: the chart part's plots, categories and series caches.

use std::rc::Rc;

use super::budget::{MAX_CATEGORY_LEVELS, MAX_CHART_POINTS};
use super::chart_export::unresolved;
use super::ctx::{Ctx, FastError, Res, to_i64};
use super::model::{CategoriesModel, ChartModel, PlotModel, SeriesModel};
use super::source::{Lookup, Source};
use super::text::child_text;
use crate::chart::category::{Categories, Flat};
use crate::chart::chart::Chart;
use crate::chart::lexical::Num;
use crate::chart::oxml_chart::{plot_area_x_charts, x_chart_sers};
use crate::chart::plot::PlotKind;
use crate::chart::series::{PtValue, Series, SeriesKind, ValueSource, index_limit};
use crate::enums::PptxEnum;
use crate::error::Error;
use crate::qn;
use crate::xml::{Document, NodeId};

impl<S: Source> Ctx<'_, S> {
    /// The chart a `p:graphicFrame` holds, `None` when it names no readable chart part.
    pub(super) fn chart(
        &mut self,
        doc: &Document,
        frame: NodeId,
        owner: S::Part,
    ) -> Res<Option<ChartModel>> {
        let q = Rc::clone(&self.q);
        let Some(chart_el) = self.graphic_child(doc, frame, &q.c_chart)? else {
            return Ok(None);
        };
        let Some(r_id) = doc.attr(chart_el, &q.r_id)? else {
            if self.export {
                return Err(unresolved("chart frame has no relationship id".to_owned()));
            }
            return Ok(None);
        };
        let part = match self.src.lookup(owner, r_id) {
            Lookup::Part(part) => part,
            Lookup::External(_) if self.export => {
                return Err(unresolved(format!(
                    "chart relationship {r_id:?} is external"
                )));
            }
            Lookup::External(_) => return Ok(None),
            Lookup::Missing if self.export => {
                return Err(unresolved(format!(
                    "chart relationship {r_id:?} is not in the part"
                )));
            }
            Lookup::Missing => {
                self.diag(
                    "dangling-rel",
                    format!("chart relationship {r_id:?} is not in the part"),
                )?;
                return Ok(None);
            }
        };
        let src = self.src;
        let partname = src.part_name(part);
        let saved = self.partname.replace(partname.clone());
        let model = self.chart_part(src.part_tree(part)?, partname);
        self.partname = saved;
        model
    }

    fn chart_part(&mut self, doc: &Document, partname: String) -> Res<Option<ChartModel>> {
        let Some(chart) = Chart::of_element(doc, doc.root())? else {
            if self.export {
                return Err(unresolved(format!("{partname} is not a chart part")));
            }
            self.diag("missing-part", "chart part is not a chart space")?;
            return Ok(None);
        };
        let x_charts = match chart
            .plot_area(doc)
            .and_then(|area| plot_area_x_charts(doc, area))
        {
            Ok(list) => list,
            Err(e) => {
                self.diag("chart-malformed", format!("no plot area: {e}"))?;
                Vec::new()
            }
        };
        let chart_type = match chart.chart_type(doc) {
            Ok(ty) => Some(ty.name()),
            Err(_) => None,
        };
        let mut plots = Vec::new();
        for x_chart in x_charts {
            let kind = PlotKind::of(doc, x_chart)?;
            let Some(class) = kind.class_name() else {
                let tag = doc.name(x_chart)?.clark();
                self.diag("chart-unknown-plot", format!("unsupported plot {tag}"))?;
                continue;
            };
            self.path
                .push(u32::try_from(plots.len()).unwrap_or(u32::MAX));
            let plot = self.plot(doc, x_chart, kind, class);
            self.path.pop();
            plots.push(plot?);
        }
        let title = self.chart_title(doc)?.map(|t| self.shared_text(t));
        Ok(Some(ChartModel {
            partname,
            chart_type,
            plots,
            title,
        }))
    }

    /// What `chart.chart_title.text_frame.text` answers, without the `c:tx` that read adds:
    /// `None` without `c:title`, `""` without `c:tx/c:rich`.
    fn chart_title(&mut self, doc: &Document) -> Res<Option<String>> {
        let Some(chart) = doc.first_child_named(doc.root(), &qn!("c:chart"))? else {
            return Ok(None);
        };
        let Some(title) = doc.first_child_named(chart, &qn!("c:title"))? else {
            return Ok(None);
        };
        let rich = match doc.first_child_named(title, &qn!("c:tx"))? {
            Some(tx) => doc.first_child_named(tx, &qn!("c:rich"))?,
            None => None,
        };
        let mut out = String::new();
        let Some(rich) = rich else {
            return Ok(Some(out));
        };
        let q = Rc::clone(&self.q);
        let mut paragraphs = 0usize;
        for p in doc.children(rich)? {
            if !self.is(doc, p, &q.a_p)? {
                continue;
            }
            if paragraphs > 0 {
                out.push('\n');
            }
            paragraphs += 1;
            for child in doc.children(p)? {
                if self.is(doc, child, &q.a_br)? {
                    out.push('\u{b}');
                } else if self.is(doc, child, &q.a_r)? {
                    if doc.first_child_named(child, &q.a_t)?.is_none() {
                        self.diag("chart-malformed", "chart title run has no a:t")?;
                    }
                    out.push_str(&child_text(doc, child, &q.a_t)?);
                } else if self.is(doc, child, &q.a_fld)? {
                    out.push_str(&child_text(doc, child, &q.a_t)?);
                }
            }
        }
        Ok(Some(out))
    }

    fn plot(
        &mut self,
        doc: &Document,
        x_chart: NodeId,
        kind: PlotKind,
        class: &'static str,
    ) -> Res<PlotModel> {
        let categories = self.categories(doc, x_chart)?;
        if self.export {
            let source = crate::chart::oxml_chart::x_chart_cat(doc, x_chart)?;
            self.collect_format(doc, source, "cat")?;
        }
        let sers = match x_chart_sers(doc, x_chart) {
            Ok(sers) => sers,
            Err(e) => {
                self.diag("chart-malformed", format!("series cannot be ordered: {e}"))?;
                Vec::new()
            }
        };
        let mut series = Vec::new();
        if !sers.is_empty() && SeriesKind::of(doc, sers[0])? == SeriesKind::Unknown {
            self.diag(
                "chart-unknown-plot",
                format!("{class} has no series reader"),
            )?;
        } else {
            let value_source = match kind {
                PlotKind::Xy | PlotKind::Bubble => ValueSource::YVal,
                _ => ValueSource::Val,
            };
            for &node in &sers {
                self.path
                    .push(u32::try_from(series.len()).unwrap_or(u32::MAX));
                let model = self.series(doc, Series::new(node), value_source);
                self.path.pop();
                series.push(model?);
            }
        }
        if self.export {
            self.collect_plot_labels(doc, x_chart, &sers)?;
        }
        Ok(PlotModel {
            kind: class,
            categories,
            series,
        })
    }

    fn categories(&mut self, doc: &Document, x_chart: NodeId) -> Res<CategoriesModel> {
        let cats = Categories(x_chart);
        let depth = cats.depth(doc)?;
        let depth = i64::try_from(depth).unwrap_or(i64::MAX);
        let flat = match cats.flattened_labels(doc, MAX_CATEGORY_LEVELS) {
            Ok(flat) => flat,
            Err(Error::Memory) => return Err(over_cap("category", usize::MAX)),
            Err(e) => {
                self.diag("chart-malformed", format!("categories: {e}"))?;
                return Ok(CategoriesModel {
                    depth,
                    ..CategoriesModel::default()
                });
            }
        };
        match flat {
            Flat::Leaves {
                count,
                labels,
                error,
            } => {
                if count > MAX_CHART_POINTS {
                    return Err(over_cap("category", count));
                }
                if let Some(e) = error {
                    self.diag("chart-malformed", format!("category label: {e}"))?;
                }
                let labels: Vec<String> = (0..count)
                    .map(|slot| match labels.get(&slot) {
                        None => String::new(),
                        Some(label) => text_of(label),
                    })
                    .collect();
                let flattened_labels = labels.iter().map(|l| vec![l.clone()]).collect();
                Ok(CategoriesModel {
                    labels,
                    depth,
                    flattened_labels,
                })
            }
            Flat::Levels {
                rows,
                levels_walked,
            } => {
                if levels_walked > MAX_CATEGORY_LEVELS {
                    return Err(FastError::Budget(format!(
                        "more than {MAX_CATEGORY_LEVELS} category levels"
                    )));
                }
                let pts = cats.cat_pts(doc)?;
                let Some(count) = pts.len().filter(|&n| n <= MAX_CHART_POINTS) else {
                    return Err(over_cap("category", pts.len().unwrap_or(usize::MAX)));
                };
                let mut labels = Vec::with_capacity(count);
                for slot in 0..count {
                    labels.push(match pts.present.get(&slot) {
                        None => String::new(),
                        Some(&pt) => match crate::chart::category::label(doc, Some(pt)) {
                            Ok(label) => text_of(&label),
                            Err(e) => {
                                self.diag("chart-malformed", format!("category label: {e}"))?;
                                String::new()
                            }
                        },
                    });
                }
                let flattened_labels = rows
                    .iter()
                    .map(|row| row.iter().map(text_of).collect())
                    .collect();
                Ok(CategoriesModel {
                    labels,
                    depth,
                    flattened_labels,
                })
            }
        }
    }

    fn series(
        &mut self,
        doc: &Document,
        series: Series,
        value_source: ValueSource,
    ) -> Res<SeriesModel> {
        let name = series.name(doc)?;
        let index = match series.index(doc) {
            Ok(n) => match to_i64(&n) {
                Some(v) => v,
                None => {
                    self.diag("bad-int", "series index is not a 64-bit integer")?;
                    0
                }
            },
            Err(e) => {
                self.diag("chart-malformed", format!("series index: {e}"))?;
                0
            }
        };
        let values = self.cache(doc, series, value_source)?.unwrap_or_default();
        let x_values = self.cache(doc, series, ValueSource::XVal)?;
        let bubble_sizes = self.cache(doc, series, ValueSource::BubbleSize)?;
        if self.export {
            let own = if value_source == ValueSource::YVal {
                "yVal"
            } else {
                "val"
            };
            for (which, name) in [
                (value_source, own),
                (ValueSource::XVal, "xVal"),
                (ValueSource::BubbleSize, "bubbleSize"),
            ] {
                let source = series.value_source(doc, which)?;
                self.collect_format(doc, source, name)?;
            }
        }
        Ok(SeriesModel {
            name,
            index,
            values,
            x_values,
            bubble_sizes,
        })
    }

    /// One value cache as `ptCount` slots, `None` where there is no point or no number; `None`
    /// when the series has no such source. The count is checked before the slots are made.
    fn cache(
        &mut self,
        doc: &Document,
        series: Series,
        which: ValueSource,
    ) -> Res<Option<Vec<Option<f64>>>> {
        let string_x = which == ValueSource::XVal
            && match series.value_source(doc, which)? {
                Some(source) => has_string_cache(doc, source)?,
                None => false,
            };
        if string_x && !self.export {
            self.diag(
                "chart-x-not-numeric",
                "c:xVal holds a string cache, so the X values are not read",
            )?;
            return Ok(None);
        }
        let read = match series.values(doc, which) {
            Ok(read) => read,
            Err(e) => {
                self.diag("chart-malformed", format!("value cache: {e}"))?;
                return Ok(None);
            }
        };
        let limit = index_limit(&read.count);
        if limit > MAX_CHART_POINTS as u64 {
            return Err(over_cap(
                "value",
                usize::try_from(limit).unwrap_or(usize::MAX),
            ));
        }
        if limit == 0 && series.value_source(doc, which)?.is_none() {
            return Ok(None);
        }
        let mut out = vec![None; limit as usize];
        let mut bad = 0usize;
        let mut first_bad = String::new();
        for (at, point) in read.pts {
            let number = match &point {
                PtValue::Text(lexical) => match lexical.to_num() {
                    Ok(Num::Float(f)) if f.is_finite() => Some(f),
                    Ok(Num::Float(_) | Num::Int(_)) | Err(_) => None,
                },
                PtValue::MissingV(_) => None,
            };
            if number.is_none() {
                if bad == 0 {
                    first_bad = match &point {
                        PtValue::Text(l) => format!("{:?}", l.text),
                        PtValue::MissingV(_) => "a point without c:v".to_owned(),
                    };
                }
                bad += 1;
            }
            out[at as usize] = number;
        }
        if bad > 0 {
            let code = if string_x {
                "chart-x-not-numeric"
            } else {
                "chart-bad-number"
            };
            self.diag(
                code,
                format!("{bad} value(s) are not numbers, the first is {first_bad}"),
            )?;
        }
        Ok(Some(out))
    }
}

/// A `c:xVal` or `c:cat` source holding a string reference, literal or multi-level reference.
fn has_string_cache(doc: &Document, source: NodeId) -> Res<bool> {
    for tag in [
        crate::qn!("c:strRef"),
        crate::qn!("c:strLit"),
        crate::qn!("c:multiLvlStrRef"),
    ] {
        if doc.first_child_named(source, &tag)?.is_some() {
            return Ok(true);
        }
    }
    Ok(false)
}

fn text_of(label: &Option<String>) -> String {
    label.clone().unwrap_or_else(|| "None".to_owned())
}

fn over_cap(what: &str, count: usize) -> FastError {
    FastError::Budget(format!(
        "{what} cache of {count} points is over the {MAX_CHART_POINTS} limit"
    ))
}
