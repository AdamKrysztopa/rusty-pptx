//! Chart replacement for `fill_template`: the category chart's caches and its embedded workbook,
//! staged together. The chart XML is rewritten by the same steps as `Chart.replace_data`; the
//! workbook is the one `CategoryChartData` writes.

use std::collections::HashMap;

use super::{Fill, Job, TemplateError, bad};
use crate::chart::chart::Chart;
use crate::chart::data::{Attr, ChartSource, Escape, Obj, Text, escape};
use crate::chart::rewriter::{RewriteKind, replace_series_data, rewrite_kind};
use crate::chart::xlsx::{
    CategoriesInput, CategoryChartInput, CategorySeriesInput, Layout, NumFormat, SeriesPos, Value,
    category_workbook, series_ranges,
};
use crate::enums::IntEnum;
use crate::error::{Error, Result};
use crate::fast::budget::MAX_CHART_POINTS;
use crate::fast::edit::{Plan, Reader};
use crate::opc::constants::{ct, rt};
use crate::opc::content_types::ContentTypeMap;
use crate::opc::packuri::PackUri;
use crate::py::py_float_str;

const CONTENT_TYPES: &str = "[Content_Types].xml";
const MAX_SHEET_ROWS: usize = 1_048_575;
const MAX_SHEET_SERIES: usize = 16_383;
const MAX_CELL_UNITS: usize = 32_767;

/// A plotted number. `Int` is an integer an `f64` holds exactly, which prints without a decimal
/// point, as Python's `str` does.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Num {
    Int(f64),
    Float(f64),
}

impl Num {
    fn text(self) -> Text {
        match self {
            // a precision makes std print every digit of the value
            Num::Int(n) => format!("{n:.0}").into_bytes(),
            Num::Float(f) => py_float_str(f).into_bytes(),
        }
    }

    fn cell(self) -> f64 {
        match self {
            Num::Int(f) | Num::Float(f) => f,
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct ChartSeries {
    pub name: String,
    pub values: Vec<Option<Num>>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct ChartData {
    categories: Vec<String>,
    series: Vec<ChartSeries>,
}

fn xml_char(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\r' | '\u{20}'..='\u{D7FF}' | '\u{E000}'..='\u{FFFD}' | '\u{10000}'..)
}

fn check_text(what: &str, text: &str) -> std::result::Result<(), String> {
    if !text.chars().all(xml_char) {
        return Err(format!("{what} holds a character XML cannot carry"));
    }
    if text.encode_utf16().count() > MAX_CELL_UNITS {
        return Err(format!("{what} is over {MAX_CELL_UNITS} characters"));
    }
    Ok(())
}

impl ChartData {
    /// Chart data a category chart and its worksheet can hold; the message names what does not
    /// fit.
    pub fn new(
        categories: Vec<String>,
        series: Vec<ChartSeries>,
    ) -> std::result::Result<ChartData, String> {
        if categories.is_empty() {
            return Err("a chart needs at least one category".to_owned());
        }
        if series.is_empty() {
            return Err("a chart needs at least one series".to_owned());
        }
        if categories.len() > MAX_SHEET_ROWS || series.len() > MAX_SHEET_SERIES {
            return Err("the chart does not fit a worksheet".to_owned());
        }
        if categories.len().saturating_mul(series.len()) > MAX_CHART_POINTS {
            return Err(format!("the chart has over {MAX_CHART_POINTS} points"));
        }
        for label in &categories {
            check_text("a category", label)?;
        }
        for s in &series {
            check_text("a series name", &s.name)?;
            if s.values.len() != categories.len() {
                return Err(format!(
                    "series {:?} has {} values for {} categories",
                    s.name,
                    s.values.len(),
                    categories.len()
                ));
            }
            for value in s.values.iter().flatten() {
                match *value {
                    Num::Float(f) if !f.is_finite() => {
                        return Err(format!(
                            "series {:?} holds a value that is not finite",
                            s.name
                        ));
                    }
                    Num::Int(f) if !f.is_finite() || f.fract() != 0.0 => {
                        return Err(format!(
                            "series {:?} holds an integer value that is not one",
                            s.name
                        ));
                    }
                    _ => {}
                }
            }
        }
        Ok(ChartData { categories, series })
    }

    pub fn categories(&self) -> &[String] {
        &self.categories
    }

    pub fn series(&self) -> &[ChartSeries] {
        &self.series
    }
}

// ------------------------------------------------------------------------------ the source

#[derive(Clone, Copy)]
enum Walk {
    Series,
    Categories,
    Values(usize),
}

enum Node {
    Root,
    Series(usize),
    Cats,
    Category(usize),
    Text(Text),
    Int(i64),
    Bool(bool),
    Values(usize),
    Number(Num),
    Nothing,
    Iter(Walk, usize),
}

struct Source<'a> {
    data: &'a ChartData,
    nodes: Vec<Node>,
}

fn unread(what: &str) -> Error {
    Error::Attribute(format!("a category chart has no {what}"))
}

impl Source<'_> {
    fn push(&mut self, node: Node) -> Obj {
        self.nodes.push(node);
        Obj(self.nodes.len() as u32 - 1)
    }

    fn ranges(&self, index: usize) -> Result<crate::chart::xlsx::SeriesRanges> {
        series_ranges(
            Layout::Category {
                depth: 1,
                leaf_count: self.data.categories.len(),
            },
            SeriesPos {
                index,
                len: self.data.categories.len(),
                data_point_offset: 0,
            },
        )
    }
}

impl ChartSource for Source<'_> {
    fn root(&self) -> Obj {
        Obj(0)
    }

    fn attr(&mut self, owner: Obj, attr: Attr) -> Result<Obj> {
        let data = self.data;
        let node = match (&self.nodes[owner.0 as usize], attr) {
            (Node::Root, Attr::ChartDataCategories) | (Node::Series(_), Attr::SeriesCategories) => {
                Node::Cats
            }
            (Node::Cats, Attr::CategoriesAreNumeric | Attr::CategoriesAreDates) => {
                Node::Bool(false)
            }
            (Node::Cats, Attr::CategoriesDepth) => Node::Int(1),
            (Node::Cats, Attr::CategoriesLeafCount) => Node::Int(data.categories.len() as i64),
            (Node::Cats, Attr::CategoriesNumberFormat) => Node::Text(b"General".to_vec()),
            (Node::Category(i), Attr::CategoryLabel) => {
                Node::Text(data.categories[*i].as_bytes().to_vec())
            }
            (&Node::Series(i), Attr::SeriesName) => {
                Node::Text(data.series[i].name.as_bytes().to_vec())
            }
            (&Node::Series(i), Attr::SeriesIndex) => Node::Int(i as i64),
            (Node::Series(_), Attr::SeriesNumberFormat) => Node::Text(b"General".to_vec()),
            (&Node::Series(i), Attr::SeriesValues) => Node::Values(i),
            (&Node::Series(i), Attr::SeriesNameRef) => {
                Node::Text(self.ranges(i)?.name_ref.into_bytes())
            }
            (&Node::Series(i), Attr::SeriesValuesRef) => {
                Node::Text(self.ranges(i)?.values_ref.into_bytes())
            }
            (&Node::Series(i), Attr::SeriesCategoriesRef) => {
                let ranges = self.ranges(i)?;
                Node::Text(
                    ranges
                        .categories_ref
                        .ok_or_else(|| unread("category reference"))?
                        .into_bytes(),
                )
            }
            _ => return Err(unread(attr.expr())),
        };
        Ok(self.push(node))
    }

    fn item0(&mut self, seq: Obj) -> Result<Obj> {
        match self.nodes[seq.0 as usize] {
            Node::Root => Ok(self.push(Node::Series(0))),
            _ => Err(unread("first item")),
        }
    }

    fn iter(&mut self, obj: Obj) -> Result<Obj> {
        let walk = match self.nodes[obj.0 as usize] {
            Node::Root => Walk::Series,
            Node::Cats => Walk::Categories,
            Node::Values(i) => Walk::Values(i),
            _ => return Err(unread("iterator")),
        };
        Ok(self.push(Node::Iter(walk, 0)))
    }

    fn next(&mut self, it: Obj) -> Result<Option<Obj>> {
        let data = self.data;
        let Node::Iter(walk, pos) = &mut self.nodes[it.0 as usize] else {
            return Err(unread("iterator"));
        };
        let at = *pos;
        *pos += 1;
        let node = match *walk {
            Walk::Series => (at < data.series.len()).then_some(Node::Series(at)),
            Walk::Categories => (at < data.categories.len()).then_some(Node::Category(at)),
            Walk::Values(i) => data.series[i].values.get(at).map(|v| match v {
                Some(n) => Node::Number(*n),
                None => Node::Nothing,
            }),
        };
        Ok(node.map(|n| self.push(n)))
    }

    fn len(&mut self, obj: Obj) -> Result<usize> {
        match self.nodes[obj.0 as usize] {
            Node::Root => Ok(self.data.series.len()),
            Node::Series(i) | Node::Values(i) => Ok(self.data.series[i].values.len()),
            _ => Err(unread("length")),
        }
    }

    fn truth(&mut self, obj: Obj) -> Result<bool> {
        match self.nodes[obj.0 as usize] {
            Node::Bool(b) => Ok(b),
            _ => Err(unread("truth value")),
        }
    }

    fn eq_int(&mut self, obj: Obj, n: i64) -> Result<bool> {
        match self.nodes[obj.0 as usize] {
            Node::Int(i) => Ok(i == n),
            _ => Err(unread("integer")),
        }
    }

    fn is_none(&mut self, obj: Obj) -> Result<bool> {
        Ok(matches!(self.nodes[obj.0 as usize], Node::Nothing))
    }

    fn format(&mut self, obj: Obj) -> Result<Text> {
        match &self.nodes[obj.0 as usize] {
            Node::Text(t) => Ok(t.clone()),
            Node::Int(i) => Ok(i.to_string().into_bytes()),
            Node::Number(n) => Ok(n.text()),
            _ => Err(unread("text")),
        }
    }

    fn escape(&mut self, obj: Obj, _how: Escape) -> Result<Obj> {
        let escaped = match &self.nodes[obj.0 as usize] {
            Node::Text(t) => escape(t),
            _ => return Err(unread("text to escape")),
        };
        Ok(self.push(Node::Text(escaped)))
    }

    fn numeric_str_val(&mut self, _category: Obj, _date_1904: bool) -> Result<Obj> {
        Err(unread("numeric category"))
    }

    fn mark(&mut self) -> usize {
        self.nodes.len()
    }

    fn release(&mut self, mark: usize) {
        self.nodes.truncate(mark);
    }

    fn level_pt(&mut self, _pair: Obj) -> Result<(Text, Text)> {
        Err(unread("category level"))
    }
}

// ------------------------------------------------------------------------------ the workbook

fn workbook(data: &ChartData) -> Result<Vec<u8>> {
    let level = data
        .categories
        .iter()
        .enumerate()
        .map(|(i, label)| (i, Value::Str(label.clone())))
        .collect();
    let series = data
        .series
        .iter()
        .map(|s| CategorySeriesInput {
            name: Value::Str(s.name.clone()),
            number_format: NumFormat::default(),
            values: s
                .values
                .iter()
                .map(|v| v.map_or(Value::Blank, |n| Value::Number(n.cell())))
                .collect(),
        })
        .collect();
    category_workbook(CategoryChartInput {
        categories: CategoriesInput {
            depth: 1,
            number_format: NumFormat::default(),
            levels: vec![level],
        },
        series,
    })?
    .into_xlsx()
}

// ------------------------------------------------------------------------------ the parts

/// How many relationships point at each part, over the parts reachable from the package root,
/// which are the ones python-pptx loads. Targets are compared parsed and resolved: a raw search
/// misses `chart&#49;.xml`.
fn referrers(
    reader: &Reader<'_, '_>,
) -> std::result::Result<HashMap<String, usize>, TemplateError> {
    let mut counts = HashMap::new();
    let mut queue = vec![PackUri::new("/".to_owned())?];
    while let Some(owner) = queue.pop() {
        for row in reader.rels(&owner)? {
            // an external row does not resolve
            let Ok(target) = reader.resolve(&owner, &row) else {
                continue;
            };
            let count = counts.entry(target.as_str().to_owned()).or_insert(0);
            if *count == 0 {
                queue.push(target);
            }
            *count += 1;
        }
    }
    Ok(counts)
}

/// What every chart job asks of the package, read once.
struct Facts {
    types: ContentTypeMap,
    referrers: HashMap<String, usize>,
}

pub(super) fn apply(
    fill: &mut Fill<'_>,
    reader: &Reader<'_, '_>,
    plan: &mut Plan,
    changed: &mut Vec<(usize, String)>,
) -> std::result::Result<(), TemplateError> {
    if fill.jobs.is_empty() {
        return Ok(());
    }
    let types = reader.member(CONTENT_TYPES)?;
    let facts = Facts {
        types: ContentTypeMap::from_xml(&reader.archive.read(types)?)?,
        referrers: referrers(reader)?,
    };
    let mut seen: Vec<PackUri> = Vec::new();
    let jobs = std::mem::take(&mut fill.jobs);
    for job in &jobs {
        stage(fill, reader, &facts, job, &mut seen, plan, changed)?;
    }
    Ok(())
}

fn related(
    reader: &Reader<'_, '_>,
    owner: &PackUri,
    rid: &str,
    reltype: &str,
    what: &str,
    at: &str,
) -> std::result::Result<PackUri, TemplateError> {
    let rows = reader.rels(owner)?;
    let row = rows.iter().find(|r| r.rid == rid).ok_or_else(|| {
        bad(format!(
            "{what} relationship {rid:?} of {} is missing ({at})",
            owner.as_str()
        ))
    })?;
    if row.reltype != reltype {
        return Err(bad(format!(
            "relationship {rid:?} of {} is not a {what} ({at})",
            owner.as_str()
        )));
    }
    Ok(reader.resolve(owner, row)?)
}

fn stage(
    fill: &mut Fill<'_>,
    reader: &Reader<'_, '_>,
    facts: &Facts,
    job: &Job<'_>,
    seen: &mut Vec<PackUri>,
    plan: &mut Plan,
    changed: &mut Vec<(usize, String)>,
) -> std::result::Result<(), TemplateError> {
    let at = job.location.as_str();
    let chart_uri = related(reader, &job.slide, &job.rid, rt::CHART, "chart", at)?;
    let member = reader.index(&chart_uri).ok_or_else(|| {
        bad(format!(
            "the chart part {} is missing ({at})",
            chart_uri.as_str()
        ))
    })?;
    if facts.types.get(&chart_uri)? != ct::DML_CHART {
        return Err(bad(format!(
            "{} is not a chart part ({at})",
            chart_uri.as_str()
        )));
    }
    let mut doc = reader.tree(member)?;
    let space = doc.root();
    let chart = Chart::of_element(&doc, space)?
        .ok_or_else(|| bad(format!("{} is not a chart ({at})", chart_uri.as_str())))?;
    if chart.x_charts(&doc)?.len() != 1 {
        return Err(bad(format!(
            "only a chart with one plot can be filled ({at})"
        )));
    }
    let kind = chart.chart_type(&doc)?;
    if rewrite_kind(i64::from(kind.value())) != RewriteKind::Category {
        return Err(bad(format!("only a category chart can be filled ({at})")));
    }
    let xlsx_rid = crate::chart::oxml_chart::space_xlsx_part_r_id(&doc, space)?
        .ok_or_else(|| bad(format!("the chart has no embedded workbook ({at})")))?;
    let xlsx_uri = related(reader, &chart_uri, &xlsx_rid, rt::PACKAGE, "workbook", at)?;
    let xlsx_member = reader.index(&xlsx_uri).ok_or_else(|| {
        bad(format!(
            "the workbook part {} is missing ({at})",
            xlsx_uri.as_str()
        ))
    })?;
    if facts.types.get(&xlsx_uri)? != ct::SML_SHEET {
        return Err(bad(format!(
            "{} is not a workbook ({at})",
            xlsx_uri.as_str()
        )));
    }
    let consumers = |uri: &PackUri| facts.referrers.get(uri.as_str()).copied().unwrap_or(0);
    let frames = fill
        .frames
        .get(&(job.slide.as_str().to_owned(), job.rid.clone()))
        .copied()
        .unwrap_or(0);
    if consumers(&chart_uri) != 1
        || consumers(&xlsx_uri) != 1
        || frames != 1
        || seen.contains(&chart_uri)
    {
        return Err(bad(format!(
            "the chart or workbook at {at} is shared with another part"
        )));
    }
    seen.push(chart_uri.clone());

    let before = doc.to_bytes();
    let mut source = Source {
        data: job.data,
        nodes: vec![Node::Root],
    };
    replace_series_data(&mut doc, space, i64::from(kind.value()), &mut source)?;
    let after = doc.to_bytes();
    let book = workbook(job.data)?;
    let old_book = reader.archive.read(xlsx_member)?;
    let mut touched = false;
    if after != before {
        plan.replaced.push((member, after));
        changed.push((member, chart_uri.as_str().to_owned()));
        touched = true;
    }
    if book != old_book {
        plan.replaced.push((xlsx_member, book));
        changed.push((xlsx_member, xlsx_uri.as_str().to_owned()));
        touched = true;
    }
    if touched {
        fill.report.charts_updated += 1;
    }
    Ok(())
}
