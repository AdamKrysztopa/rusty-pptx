use super::*;

// xmlwriter.py:295.
#[test]
fn the_declaration_is_upstreams_single_quoted_form() {
    assert!(XML_DECLARATION.starts_with("<?xml version='1.0'"));
    assert!(XML_DECLARATION.ends_with("?>\n"));
}

// Each template function renders what Python's `str.format` / `%` renders for the same markers
// (tests/fixtures/chart_writer/templates.json, written by scripts/gen_chart_templates.py, the generator
// that reads the upstream source).
#[test]
fn templates_render_like_python_with_markers() {
    use super::templates_generated::{SLOT_TEMPLATES, render_markers};
    let expected: serde_json::Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/chart_writer/templates.json"
    ))
    .unwrap();
    let expected = expected.as_object().unwrap();
    assert_eq!(expected.len(), SLOT_TEMPLATES.len());
    for id in SLOT_TEMPLATES {
        let got = String::from_utf8(render_markers(id).unwrap()).unwrap();
        assert_eq!(got, expected[*id].as_str().unwrap(), "{id}");
    }
}

use crate::chart::data::{Attr, ChartSource, Escape, Obj, Text};
use crate::enums::{IntEnum, PptxEnum, XlChartType};
use crate::error::{Error, Result};
use serde_json::Value;
use std::collections::HashMap;

pub(crate) const FIXTURES: &str =
    concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/chart_writer");

pub(crate) fn fixture(path: &str) -> Vec<u8> {
    std::fs::read(format!("{FIXTURES}/{path}")).unwrap_or_else(|e| panic!("{path}: {e}"))
}

pub(crate) fn fixture_json(path: &str) -> Value {
    serde_json::from_slice(&fixture(path)).unwrap()
}

/// `"ValueError: msg"` as the oracle's exception text, back to the error a Python source raises.
pub(crate) fn error_from(text: &str) -> Error {
    let (ty, msg) = text.split_once(": ").unwrap_or((text, ""));
    let msg = msg.to_owned();
    match ty {
        "ValueError" => Error::Value(msg),
        "IndexError" => Error::Index(msg),
        "TypeError" => Error::Type(msg),
        "AttributeError" => Error::Attribute(msg),
        other => panic!("an oracle error of type {other}"),
    }
}

pub(crate) fn error_text(e: &Error) -> String {
    let ty = match e {
        Error::Value(_) => "ValueError",
        Error::Index(_) => "IndexError",
        Error::Type(_) => "TypeError",
        Error::Attribute(_) => "AttributeError",
        Error::NotImplemented(_) => "NotImplementedError",
        other => panic!("unexpected error {other:?}"),
    };
    format!("{ty}: {e}")
}

#[derive(Clone, Debug)]
enum Node {
    Root,
    Series(usize),
    Cats,
    Category(usize),
    Str(Text),
    Int(i64),
    Bool(bool),
    Values(Vec<Option<Text>>),
    Levels(Vec<Vec<(i64, Text)>>),
    Level(Vec<(i64, Text)>),
    Pair(i64, Text),
    Value(Text),
    NoneValue,
    Iter(Vec<Node>, usize),
}

/// A chart-data model rebuilt from `input/*.json`: what the oracle's objects returned for each
/// attribute the writers read, so a golden run needs no Python.
pub(crate) struct NativeData {
    input: Value,
    nodes: Vec<Node>,
}

impl NativeData {
    pub(crate) fn new(input: Value) -> NativeData {
        NativeData {
            input,
            nodes: vec![Node::Root],
        }
    }

    fn push(&mut self, n: Node) -> Obj {
        self.nodes.push(n);
        Obj(self.nodes.len() as u32 - 1)
    }

    fn series(&self, i: usize) -> &Value {
        &self.input["series"][i]
    }

    fn cats(&self) -> &Value {
        &self.input["categories"]
    }

    /// A recorded `{"v": ..}` or `{"e": ..}` outcome, or a bare value, or a bare `{"e": ..}`.
    fn outcome<'a>(&self, v: &'a Value) -> Result<&'a Value> {
        match v.get("e") {
            Some(e) => Err(error_from(e.as_str().unwrap())),
            None => Ok(v.get("v").unwrap_or(v)),
        }
    }

    fn text(v: &Value) -> Text {
        v.as_str().unwrap().as_bytes().to_vec()
    }

    fn list(&self, v: &Value) -> Result<Node> {
        let v = self.outcome(v)?;
        Ok(Node::Values(
            v.as_array()
                .unwrap()
                .iter()
                .map(|x| x.as_str().map(|s| s.as_bytes().to_vec()))
                .collect(),
        ))
    }

    fn scalar(&self, v: &Value) -> Result<Node> {
        let v = self.outcome(v)?;
        Ok(match v {
            Value::String(s) => Node::Str(s.as_bytes().to_vec()),
            Value::Bool(b) => Node::Bool(*b),
            Value::Number(n) => Node::Int(n.as_i64().unwrap()),
            other => panic!("scalar {other}"),
        })
    }
}

impl ChartSource for NativeData {
    fn root(&self) -> Obj {
        Obj(0)
    }

    fn attr(&mut self, owner: Obj, attr: Attr) -> Result<Obj> {
        let node = self.nodes[owner.0 as usize].clone();
        let n = match (&node, attr) {
            (Node::Root, Attr::ChartDataCategories) | (Node::Series(_), Attr::SeriesCategories) => {
                Node::Cats
            }
            (Node::Series(i), a) => {
                let s = self.series(*i);
                let key = a.expr().strip_prefix("series.").unwrap();
                match a {
                    Attr::SeriesValues
                    | Attr::SeriesXValues
                    | Attr::SeriesYValues
                    | Attr::SeriesBubbleSizes => self.list(&s[key])?,
                    _ => self.scalar(&s[key])?,
                }
            }
            (Node::Cats, Attr::CategoriesLevels) => {
                let levels = self.cats()["levels"].as_array().unwrap();
                Node::Levels(
                    levels
                        .iter()
                        .map(|l| {
                            l.as_array()
                                .unwrap()
                                .iter()
                                .map(|p| (p[0].as_i64().unwrap(), Self::text(&p[1])))
                                .collect()
                        })
                        .collect(),
                )
            }
            (Node::Cats, a) => {
                let key = a.expr().strip_prefix("categories.").unwrap();
                self.scalar(&self.cats()[key])?
            }
            (Node::Category(i), Attr::CategoryLabel) => {
                Node::Str(Self::text(&self.cats()["items"][*i]["label"]))
            }
            (n, a) => panic!("{n:?} has no {a:?}"),
        };
        Ok(self.push(n))
    }

    fn item0(&mut self, seq: Obj) -> Result<Obj> {
        match self.nodes[seq.0 as usize] {
            Node::Root => {
                if self.input["series"].as_array().unwrap().is_empty() {
                    return Err(Error::Index("list index out of range".into()));
                }
                Ok(self.push(Node::Series(0)))
            }
            ref n => panic!("{n:?}[0]"),
        }
    }

    fn iter(&mut self, obj: Obj) -> Result<Obj> {
        let items = match self.nodes[obj.0 as usize].clone() {
            Node::Root => (0..self.input["series"].as_array().unwrap().len())
                .map(Node::Series)
                .collect(),
            Node::Cats => (0..self.cats()["items"].as_array().unwrap().len())
                .map(Node::Category)
                .collect(),
            Node::Values(v) => v
                .into_iter()
                .map(|t| t.map_or(Node::NoneValue, Node::Value))
                .collect(),
            Node::Levels(l) => l.into_iter().map(Node::Level).collect(),
            Node::Level(l) => l.into_iter().map(|(i, t)| Node::Pair(i, t)).collect(),
            n => panic!("iter({n:?})"),
        };
        Ok(self.push(Node::Iter(items, 0)))
    }

    fn next(&mut self, it: Obj) -> Result<Option<Obj>> {
        let item = match &mut self.nodes[it.0 as usize] {
            Node::Iter(items, pos) => {
                let n = items.get(*pos).cloned();
                *pos += 1;
                n
            }
            n => panic!("next({n:?})"),
        };
        Ok(item.map(|n| self.push(n)))
    }

    fn len(&mut self, obj: Obj) -> Result<usize> {
        match &self.nodes[obj.0 as usize] {
            Node::Root => Ok(self.input["series"].as_array().unwrap().len()),
            Node::Values(v) => Ok(v.len()),
            Node::Series(i) => {
                let n = self.outcome(&self.series(*i)["len"])?;
                Ok(n.as_u64().unwrap() as usize)
            }
            n => panic!("len({n:?})"),
        }
    }

    fn truth(&mut self, obj: Obj) -> Result<bool> {
        match &self.nodes[obj.0 as usize] {
            Node::Bool(b) => Ok(*b),
            n => panic!("truth({n:?})"),
        }
    }

    fn eq_int(&mut self, obj: Obj, n: i64) -> Result<bool> {
        match &self.nodes[obj.0 as usize] {
            Node::Int(i) => Ok(*i == n),
            other => panic!("{other:?} == {n}"),
        }
    }

    fn is_none(&mut self, obj: Obj) -> Result<bool> {
        Ok(matches!(self.nodes[obj.0 as usize], Node::NoneValue))
    }

    fn format(&mut self, obj: Obj) -> Result<Text> {
        match &self.nodes[obj.0 as usize] {
            Node::Str(t) | Node::Value(t) => Ok(t.clone()),
            Node::Int(i) => Ok(i.to_string().into_bytes()),
            n => panic!("format({n:?})"),
        }
    }

    fn escape(&mut self, obj: Obj, _how: Escape) -> Result<Obj> {
        let escaped = match &self.nodes[obj.0 as usize] {
            Node::Str(t) => crate::chart::data::escape(t),
            n => panic!("escape({n:?})"),
        };
        Ok(self.push(Node::Str(escaped)))
    }

    fn numeric_str_val(&mut self, category: Obj, date_1904: bool) -> Result<Obj> {
        let Node::Category(i) = self.nodes[category.0 as usize] else {
            panic!("numeric_str_val of a non-category");
        };
        let key = if date_1904 { "true" } else { "false" };
        let v = self.outcome(&self.cats()["items"][i]["nsv"][key])?;
        let t = Self::text(v);
        Ok(self.push(Node::Str(t)))
    }

    fn level_pt(&mut self, pair: Obj) -> Result<(Text, Text)> {
        match &self.nodes[pair.0 as usize] {
            Node::Pair(i, name) => {
                Ok((i.to_string().into_bytes(), crate::chart::data::escape(name)))
            }
            n => panic!("level_pt({n:?})"),
        }
    }
}

const ESCAPED: &str = "escaped";

/// Logs the reads and operators a writer applies, as the oracle's tracing proxy does.
pub(crate) struct Recording<S> {
    pub(crate) inner: S,
    pub(crate) log: Vec<String>,
    origin: HashMap<u32, &'static str>,
    item_origin: HashMap<u32, &'static str>,
}

impl<S: ChartSource> Recording<S> {
    pub(crate) fn new(inner: S) -> Recording<S> {
        let mut origin = HashMap::new();
        origin.insert(inner.root().0, "chart_data");
        Recording {
            inner,
            log: Vec::new(),
            origin,
            item_origin: HashMap::new(),
        }
    }

    fn origin(&self, o: Obj) -> &'static str {
        self.origin.get(&o.0).copied().unwrap_or("?")
    }
}

impl<S: ChartSource> ChartSource for Recording<S> {
    fn root(&self) -> Obj {
        self.inner.root()
    }

    fn attr(&mut self, owner: Obj, attr: Attr) -> Result<Obj> {
        self.log.push(attr.expr().to_owned());
        let o = self.inner.attr(owner, attr)?;
        self.origin.insert(o.0, attr.expr());
        Ok(o)
    }

    fn item0(&mut self, seq: Obj) -> Result<Obj> {
        self.log.push("getitem:chart_data[0]".into());
        let o = self.inner.item0(seq)?;
        self.origin.insert(o.0, "series");
        Ok(o)
    }

    fn iter(&mut self, obj: Obj) -> Result<Obj> {
        let from = self.origin(obj);
        self.log.push(format!("iter:{from}"));
        let it = self.inner.iter(obj)?;
        let item = match from {
            "chart_data" => "series",
            "series.categories" => "category",
            "series.values" | "series.x_values" | "series.y_values" | "series.bubble_sizes" => {
                "value"
            }
            "categories.levels" => "level",
            "level" => "pair",
            other => panic!("iteration of {other}"),
        };
        self.item_origin.insert(it.0, item);
        Ok(it)
    }

    fn next(&mut self, it: Obj) -> Result<Option<Obj>> {
        let item = self.inner.next(it)?;
        if let Some(o) = item {
            self.origin.insert(o.0, self.item_origin[&it.0]);
        }
        Ok(item)
    }

    fn len(&mut self, obj: Obj) -> Result<usize> {
        self.log.push(format!("len:{}", self.origin(obj)));
        self.inner.len(obj)
    }

    fn truth(&mut self, obj: Obj) -> Result<bool> {
        self.inner.truth(obj)
    }

    fn eq_int(&mut self, obj: Obj, n: i64) -> Result<bool> {
        self.inner.eq_int(obj, n)
    }

    fn is_none(&mut self, obj: Obj) -> Result<bool> {
        self.inner.is_none(obj)
    }

    fn format(&mut self, obj: Obj) -> Result<Text> {
        // the oracle's `escape` returns a plain str, whose formatting its proxy cannot see
        if self.origin(obj) != ESCAPED {
            self.log.push(format!("fmt:{}:", self.origin(obj)));
        }
        self.inner.format(obj)
    }

    fn escape(&mut self, obj: Obj, how: Escape) -> Result<Obj> {
        if how == Escape::Str {
            self.log.push(format!("str:{}", self.origin(obj)));
        }
        let escaped = self.inner.escape(obj, how)?;
        self.origin.insert(escaped.0, ESCAPED);
        Ok(escaped)
    }

    fn numeric_str_val(&mut self, category: Obj, date_1904: bool) -> Result<Obj> {
        self.log.push("category.numeric_str_val".into());
        let o = self.inner.numeric_str_val(category, date_1904)?;
        self.origin.insert(o.0, "category.numeric_str_val");
        Ok(o)
    }

    fn level_pt(&mut self, pair: Obj) -> Result<(Text, Text)> {
        self.log.push("str:level.name".into());
        self.inner.level_pt(pair)
    }
}

/// Counts the handles a source has out, as one that honours `release` holds them, and notes the
/// count at every `next` of each iterator.
pub(crate) struct Holding<S> {
    inner: S,
    out: usize,
    at_next: HashMap<u32, Vec<usize>>,
}

impl<S: ChartSource> Holding<S> {
    pub(crate) fn new(inner: S) -> Holding<S> {
        Holding {
            inner,
            out: 0,
            at_next: HashMap::new(),
        }
    }

    /// Every pass of every loop begins with as many handles out as its first pass did.
    pub(crate) fn assert_each_pass_let_go(&self, case: &str) {
        for counts in self.at_next.values() {
            assert!(counts.iter().all(|n| *n == counts[0]), "{case}: {counts:?}");
        }
    }

    pub(crate) fn longest_loop(&self) -> usize {
        self.at_next.values().map(Vec::len).max().unwrap_or(0)
    }

    fn handed(&mut self, made: Result<Obj>) -> Result<Obj> {
        self.out += usize::from(made.is_ok());
        made
    }
}

impl<S: ChartSource> ChartSource for Holding<S> {
    fn root(&self) -> Obj {
        self.inner.root()
    }

    fn attr(&mut self, owner: Obj, attr: Attr) -> Result<Obj> {
        let made = self.inner.attr(owner, attr);
        self.handed(made)
    }

    fn item0(&mut self, seq: Obj) -> Result<Obj> {
        let made = self.inner.item0(seq);
        self.handed(made)
    }

    fn iter(&mut self, obj: Obj) -> Result<Obj> {
        let made = self.inner.iter(obj);
        self.handed(made)
    }

    fn next(&mut self, it: Obj) -> Result<Option<Obj>> {
        self.at_next.entry(it.0).or_default().push(self.out);
        let item = self.inner.next(it)?;
        self.out += usize::from(item.is_some());
        Ok(item)
    }

    fn len(&mut self, obj: Obj) -> Result<usize> {
        self.inner.len(obj)
    }

    fn truth(&mut self, obj: Obj) -> Result<bool> {
        self.inner.truth(obj)
    }

    fn eq_int(&mut self, obj: Obj, n: i64) -> Result<bool> {
        self.inner.eq_int(obj, n)
    }

    fn is_none(&mut self, obj: Obj) -> Result<bool> {
        self.inner.is_none(obj)
    }

    fn format(&mut self, obj: Obj) -> Result<Text> {
        self.inner.format(obj)
    }

    fn escape(&mut self, obj: Obj, how: Escape) -> Result<Obj> {
        let made = self.inner.escape(obj, how);
        self.handed(made)
    }

    fn numeric_str_val(&mut self, category: Obj, date_1904: bool) -> Result<Obj> {
        let made = self.inner.numeric_str_val(category, date_1904);
        self.handed(made)
    }

    fn mark(&mut self) -> usize {
        self.out
    }

    fn release(&mut self, mark: usize) {
        self.out = mark;
    }

    fn level_pt(&mut self, pair: Obj) -> Result<(Text, Text)> {
        self.inner.level_pt(pair)
    }
}

// The binding keeps what a handle names alive, so a loop that does not let go grows with its data.
#[test]
fn every_pass_of_a_writers_loops_lets_go_of_what_it_read() {
    use WriterKind as K;
    let mut longest = 0;
    for kind in [
        K::Area,
        K::Bar,
        K::Bubble,
        K::Doughnut,
        K::Line,
        K::Pie,
        K::Radar,
        K::Xy,
    ] {
        for (name, m, shape, data_kind) in cases(kind) {
            let input = fixture_json(&format!("input/{data_kind}__{shape}.json"));
            let mut src = Holding::new(NativeData::new(input));
            let _ = super::write(kind, m.value() as i64, &mut src);
            src.assert_each_pass_let_go(&format!("{name} {shape}"));
            longest = longest.max(src.longest_loop());
        }
    }
    assert!(longest > 3, "{longest}");
}

fn member(name_lower: &str) -> XlChartType {
    let want = name_lower.to_uppercase();
    *XlChartType::MEMBERS
        .iter()
        .find(|m| m.name() == want)
        .unwrap_or_else(|| panic!("{want}"))
}

fn kind_name(kind: WriterKind) -> &'static str {
    match kind {
        WriterKind::Area => "_AreaChartXmlWriter",
        WriterKind::Bar => "_BarChartXmlWriter",
        WriterKind::Bubble => "_BubbleChartXmlWriter",
        WriterKind::Doughnut => "_DoughnutChartXmlWriter",
        WriterKind::Line => "_LineChartXmlWriter",
        WriterKind::Pie => "_PieChartXmlWriter",
        WriterKind::Radar => "_RadarChartXmlWriter",
        WriterKind::Xy => "_XyChartXmlWriter",
    }
}

/// Each golden case of one writer kind: the type's name, its member, its shape, the data kind.
fn cases(kind: WriterKind) -> Vec<(String, XlChartType, String, String)> {
    let mut out = Vec::new();
    let mut dirs: Vec<_> = std::fs::read_dir(format!("{FIXTURES}/trace"))
        .unwrap()
        .map(|e| e.unwrap().path())
        .collect();
    dirs.sort();
    for p in dirs {
        let t: Value = serde_json::from_slice(&std::fs::read(&p).unwrap()).unwrap();
        if t["writer"] != kind_name(kind) {
            continue;
        }
        let name = p.file_stem().unwrap().to_str().unwrap().to_owned();
        let m = member(&name);
        for shape in t["shapes"].as_object().unwrap().keys() {
            out.push((
                name.clone(),
                m,
                shape.clone(),
                t["kind"].as_str().unwrap().into(),
            ));
        }
    }
    out
}

fn run(
    kind: WriterKind,
    m: XlChartType,
    data_kind: &str,
    shape: &str,
) -> (Result<Vec<u8>>, Vec<String>) {
    let input = fixture_json(&format!("input/{data_kind}__{shape}.json"));
    let mut src = Recording::new(NativeData::new(input));
    let r = super::write(kind, m.value() as i64, &mut src);
    (r, src.log)
}

fn golden_bytes(kind: WriterKind) {
    let all = cases(kind);
    assert!(!all.is_empty());
    for (name, m, shape, data_kind) in all {
        let (got, _) = run(kind, m, &data_kind, &shape);
        let case = format!("{name}__{shape}");
        let err = std::fs::read_to_string(format!("{FIXTURES}/xml/{case}.err")).ok();
        match (got, err) {
            (Ok(bytes), None) => {
                assert!(
                    bytes == fixture(&format!("xml/{case}.xml")),
                    "{case}: bytes differ"
                )
            }
            (Err(e), Some(text)) => assert_eq!(error_text(&e), text.trim_end(), "{case}"),
            (Ok(_), Some(text)) => panic!("{case}: wrote a chart where upstream raised {text}"),
            (Err(e), None) => panic!("{case}: {e:?}"),
        }
    }
}

fn read_trace(kind: WriterKind) {
    for (name, m, shape, data_kind) in cases(kind) {
        let (_, log) = run(kind, m, &data_kind, &shape);
        let t = fixture_json(&format!("trace/{name}.json"));
        let want: Vec<String> = t["shapes"][&shape]["tokens"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x.as_str().unwrap().to_owned())
            .collect();
        assert_eq!(log, want, "{name}__{shape}");
    }
}

macro_rules! golden_tests {
    ($($kind:ident $bytes:ident $trace:ident),*) => {$(
        #[test]
        fn $bytes() {
            golden_bytes(WriterKind::$kind);
        }

        #[test]
        fn $trace() {
            read_trace(WriterKind::$kind);
        }
    )*};
}

golden_tests!(
    Area golden_bytes_area read_trace_area,
    Bar golden_bytes_bar read_trace_bar,
    Bubble golden_bytes_bubble read_trace_bubble,
    Doughnut golden_bytes_doughnut read_trace_doughnut,
    Line golden_bytes_line read_trace_line,
    Pie golden_bytes_pie read_trace_pie,
    Radar golden_bytes_radar read_trace_radar,
    Xy golden_bytes_xy read_trace_xy
);

// xmlwriter.py:20-50: 29 of the 73 chart types have a writer; the others raise NotImplementedError.
#[test]
fn writer_kind_covers_29_of_73_types() {
    let with: Vec<_> = XlChartType::MEMBERS
        .iter()
        .filter(|m| super::writer_kind(m.value() as i64).is_some())
        .collect();
    assert_eq!(XlChartType::MEMBERS.len(), 73);
    assert_eq!(with.len(), 29);
    let supported: std::collections::BTreeSet<String> =
        std::fs::read_dir(format!("{FIXTURES}/trace"))
            .unwrap()
            .map(|e| {
                e.unwrap()
                    .path()
                    .file_stem()
                    .unwrap()
                    .to_str()
                    .unwrap()
                    .to_uppercase()
            })
            .collect();
    let ours: std::collections::BTreeSet<String> =
        with.iter().map(|m| m.name().to_owned()).collect();
    assert_eq!(ours, supported);
    assert_eq!(super::writer_kind(-1), None);
    assert_eq!(super::writer_kind(51), Some(WriterKind::Bar));
}

// Every attribute the sites table lists is read by at least one golden run, so each `Attr` has
// evidence of its place in the read order.
#[test]
fn every_attribute_is_read_in_some_golden_trace() {
    let mut seen = std::collections::BTreeSet::new();
    for e in std::fs::read_dir(format!("{FIXTURES}/trace")).unwrap() {
        let t: Value = serde_json::from_slice(&std::fs::read(e.unwrap().path()).unwrap()).unwrap();
        for shape in t["shapes"].as_object().unwrap().values() {
            for tok in shape["tokens"].as_array().unwrap() {
                seen.insert(tok.as_str().unwrap().to_owned());
            }
        }
    }
    for a in Attr::ALL {
        assert!(seen.contains(a.expr()), "{} is never read", a.expr());
    }
}
