//! Series (`c:ser`). The kind is decided by the parent xChart's tag, as upstream's
//! `_SeriesFactory` (series.py:237) does; the reads and writes are `pptx/chart/series.py`'s.

use super::lexical::Lexical;
use super::oxml_chart::{bool_explicit_val, xpath_nodes, xpath_strings};
use super::oxml_dispatch::attr_int;
use super::oxml_series::{num_data_source_pt_count_val, pt_value};
use crate::error::{Error, Result};
use crate::oxml::engine;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{CT_SERIESCOMPOSITE, ct_boolean, ct_series_composite};
use crate::py::PyInt;
use crate::xml::{Document, NodeId, QName};

const CHART_NS: &str = "http://schemas.openxmlformats.org/drawingml/2006/chart";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SeriesKind {
    Area,
    Bar,
    Bubble,
    Line,
    Pie,
    Radar,
    Xy,
    Unknown,
}

impl SeriesKind {
    /// `_SeriesFactory`'s dictionary (series.py:245-253), keyed by the parent xChart's tag.
    pub fn from_tag(x_chart_tag: &str) -> SeriesKind {
        match x_chart_tag {
            "c:areaChart" => SeriesKind::Area,
            "c:barChart" => SeriesKind::Bar,
            "c:bubbleChart" => SeriesKind::Bubble,
            "c:doughnutChart" | "c:pieChart" => SeriesKind::Pie,
            "c:lineChart" => SeriesKind::Line,
            "c:radarChart" => SeriesKind::Radar,
            "c:scatterChart" => SeriesKind::Xy,
            _ => SeriesKind::Unknown,
        }
    }

    /// The entries of `_SeriesFactory`'s dictionary: each xChart's Clark name and its kind.
    pub fn factory_entries() -> impl Iterator<Item = (String, SeriesKind)> {
        [
            "areaChart",
            "barChart",
            "bubbleChart",
            "doughnutChart",
            "lineChart",
            "pieChart",
            "radarChart",
            "scatterChart",
        ]
        .into_iter()
        .map(|local| {
            (
                format!("{{{CHART_NS}}}{local}"),
                SeriesKind::from_tag(&format!("c:{local}")),
            )
        })
    }

    /// `_SeriesFactory`'s lookup by the parent's Clark name, `NotImplementedError` for a tag the
    /// dictionary lacks (series.py:255-256).
    pub fn from_clark(tag: &str) -> Result<SeriesKind> {
        let kind = tag
            .strip_prefix('{')
            .and_then(|rest| rest.strip_prefix(CHART_NS))
            .and_then(|rest| rest.strip_prefix('}'))
            .map_or(SeriesKind::Unknown, |local| {
                SeriesKind::from_tag(&format!("c:{local}"))
            });
        match kind {
            SeriesKind::Unknown => Err(Error::NotImplemented(format!(
                "series class for {tag} not yet implemented"
            ))),
            known => Ok(known),
        }
    }

    /// The name of the class `_SeriesFactory` instantiates.
    pub fn class_name(self) -> &'static str {
        match self {
            SeriesKind::Area => "AreaSeries",
            SeriesKind::Bar => "BarSeries",
            SeriesKind::Bubble => "BubbleSeries",
            SeriesKind::Line => "LineSeries",
            SeriesKind::Pie => "PieSeries",
            SeriesKind::Radar => "RadarSeries",
            SeriesKind::Xy => "XySeries",
            SeriesKind::Unknown => "",
        }
    }

    /// The kind of a `c:ser`, by its parent's tag; a series with no parent fails as `ser.getparent().tag`.
    pub fn of(doc: &Document, ser: NodeId) -> Result<SeriesKind> {
        let Some(parent) = doc.parent(ser)? else {
            return Err(Error::Attribute(
                "'NoneType' object has no attribute 'tag'".into(),
            ));
        };
        Ok(engine::nsptag(doc, parent)?.map_or(SeriesKind::Unknown, |t| SeriesKind::from_tag(&t)))
    }

    /// `_SeriesFactory`'s dispatch: the kind for the parent's tag, an error for one it lacks.
    pub fn factory(doc: &Document, ser: NodeId) -> Result<SeriesKind> {
        let Some(parent) = doc.parent(ser)? else {
            return Err(Error::Attribute(
                "'NoneType' object has no attribute 'tag'".into(),
            ));
        };
        SeriesKind::from_clark(&doc.name(parent)?.clark())
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Series {
    pub node: NodeId,
    pub kind: SeriesKind,
}

/// Which of a series' value sources `values` reads: `c:val` of a category series, `c:yVal` of an XY
/// or bubble series, and the `c:xVal` and `c:bubbleSize` caches only the fast reader reads.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ValueSource {
    Val,
    YVal,
    XVal,
    BubbleSize,
}

/// What `pt_v(idx)` answers for one index that has a `c:pt`: the text of its `c:v`, or the error
/// reading a point without one raises.
#[derive(Debug)]
pub enum PtValue {
    Text(Lexical),
    MissingV(Error),
}

/// What `CT_Boolean.val`'s setter does to `target` once the value has been compared
/// (xmlchemy.py `OptionalAttribute`, default `True`): `None` for a value equal to the default, which
/// removes the attribute; else the text `convert_to_xml` gave.
pub fn write_boolean(doc: &mut Document, target: NodeId, spelled: Option<&str>) -> Result<()> {
    let val = QName::from_parts(None, "val");
    match spelled {
        Some(text) => doc.set_attr(target, val, text),
        None => doc.remove_attr(target, &val).map(drop),
    }
}

/// A value source's cache, sparse: `count` is its `c:ptCount` (0 without one) and `pts` the
/// indexes below it that have a `c:pt`, ascending, with the first match of each in document order.
#[derive(Debug)]
pub struct Values {
    pub count: PyInt,
    pub pts: Vec<(u64, PtValue)>,
}

/// `range(count)` as an upper bound on `u64` indexes: 0 for a count that is not positive, and
/// `u64::MAX` for one past it (no cache holds that many points).
pub fn index_limit(count: &PyInt) -> u64 {
    match count {
        PyInt::Small(n) if *n <= 0 => 0,
        PyInt::Small(n) => u64::try_from(*n).unwrap_or(u64::MAX),
        PyInt::Big(text) if text.starts_with('-') => 0,
        PyInt::Huge { neg: true, .. } => 0,
        PyInt::Big(_) | PyInt::Huge { .. } => u64::MAX,
    }
}

impl Series {
    /// A series over `node`; the kind a collection decides is not needed by the reads.
    pub fn new(node: NodeId) -> Series {
        Series {
            node,
            kind: SeriesKind::Unknown,
        }
    }

    /// The series over `node` when its element class is `CT_SeriesComposite`, whose members the
    /// reads and writes below stand for. Upstream reaches a member by name, so any other element
    /// answers with its own class's member or raises `AttributeError`.
    pub fn of_element(doc: &Document, node: NodeId) -> Result<Option<Series>> {
        let is_series = engine::class_of(doc, node)? == Some(CT_SERIESCOMPOSITE);
        Ok(is_series.then(|| Series::new(node)))
    }

    /// `_BaseSeries.name`: the first text of `./c:tx//c:pt/c:v`, `""` without one.
    pub fn name(self, doc: &Document) -> Result<String> {
        let names = xpath_strings(doc, self.node, "./c:tx//c:pt/c:v/text()")?;
        Ok(names.into_iter().next().unwrap_or_default())
    }

    /// `_BaseSeries.index`: `c:idx/@val`, read without a range check.
    pub fn index(self, doc: &Document) -> Result<PyInt> {
        let idx = ct_series_composite::idx(doc, self.node)?;
        attr_int(doc, idx, "val")
    }

    /// `ser.val` or `ser.yVal`, the element `values` walks.
    pub fn value_source(self, doc: &Document, src: ValueSource) -> Result<Option<NodeId>> {
        match src {
            ValueSource::Val => ct_series_composite::val(doc, self.node),
            ValueSource::YVal => ct_series_composite::yVal(doc, self.node),
            ValueSource::XVal => ct_series_composite::xVal(doc, self.node),
            ValueSource::BubbleSize => ct_series_composite::bubbleSize(doc, self.node),
        }
    }

    /// `values` / `iter_values` read in one pass over the cache (`ptCount_val` and `pt_v(idx)` for
    /// every index below it, upstream, one search per index). The index of a `c:pt` is the number
    /// the XPath engine makes of `@idx`, so `"01"` and `" 1 "` are 1, as in `.//c:pt[@idx=1]`.
    pub fn values(self, doc: &Document, src: ValueSource) -> Result<Values> {
        let Some(source) = self.value_source(doc, src)? else {
            return Ok(Values {
                count: PyInt::Small(0),
                pts: Vec::new(),
            });
        };
        let count = num_data_source_pt_count_val(doc, source)?;
        let limit = index_limit(&count);
        if limit == 0 {
            return Ok(Values {
                count,
                pts: Vec::new(),
            });
        }
        let idx_name = QName::from_parts(None, "idx");
        let mut found: Vec<(u64, NodeId)> = Vec::new();
        for pt in xpath_nodes(doc, source, ".//c:pt")? {
            let Some(text) = doc.attr(pt, &idx_name)? else {
                continue;
            };
            let n = crate::xml::xpath::string_to_number(text);
            if n.is_finite() && n >= 0.0 && n.fract() == 0.0 && n < limit as f64 {
                found.push((n as u64, pt));
            }
        }
        found.sort_by_key(|(i, _)| *i);
        found.dedup_by_key(|(i, _)| *i);
        let pts = found
            .into_iter()
            .map(|(i, pt)| {
                let value = match pt_value(doc, pt) {
                    Ok(lexical) => PtValue::Text(lexical),
                    Err(e) => PtValue::MissingV(e),
                };
                (i, value)
            })
            .collect();
        Ok(Values { count, pts })
    }

    /// `_BarSeries.invert_if_negative`: `True` without a `c:invertIfNegative`.
    pub fn invert_if_negative(self, doc: &Document) -> Result<bool> {
        match ct_series_composite::invertIfNegative(doc, self.node)? {
            None => Ok(true),
            Some(el) => bool_explicit_val(doc, el),
        }
    }

    /// `get_or_add_invertIfNegative()`: the element an assignment writes to, added before the
    /// truth of the assigned value is taken.
    pub fn invert_if_negative_target(self, doc: &mut Document) -> Result<NodeId> {
        ct_series_composite::get_or_add_invertIfNegative(doc, self.node)
    }

    /// `LineSeries.smooth`: `True` without a `c:smooth`, else its `val` (default `True`).
    pub fn smooth(self, doc: &Document) -> Result<bool> {
        match ct_series_composite::smooth(doc, self.node)? {
            None => Ok(true),
            Some(el) => match ct_boolean::val(doc, el)? {
                PyVal::Bool(b) => Ok(b),
                other => Err(Error::Runtime(format!("c:smooth/@val read as {other:?}"))),
            },
        }
    }

    /// `get_or_add_smooth()`: the element an assignment writes to, added before the assigned value
    /// is compared.
    pub fn smooth_target(self, doc: &mut Document) -> Result<NodeId> {
        ct_series_composite::get_or_add_smooth(doc, self.node)
    }

    /// `get_or_add_dLbls()`: the `c:dLbls` `data_labels` wraps, created on first read.
    pub fn data_labels_target(self, doc: &mut Document) -> Result<NodeId> {
        ct_series_composite::get_or_add_dLbls(doc, self.node)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chart::oxml_chart::set_bool_explicit_val;

    fn kind_under(tag: &str) -> SeriesKind {
        let xml = format!(
            "<{tag} xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"><c:ser/></{tag}>"
        );
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let ser = doc.child_at(doc.root(), 0).unwrap().unwrap();
        SeriesKind::of(&doc, ser).unwrap()
    }

    #[test]
    fn every_tag_of_the_factory_dictionary_maps() {
        // series.py:246-253
        for (tag, kind) in [
            ("c:areaChart", SeriesKind::Area),
            ("c:barChart", SeriesKind::Bar),
            ("c:bubbleChart", SeriesKind::Bubble),
            ("c:doughnutChart", SeriesKind::Pie),
            ("c:lineChart", SeriesKind::Line),
            ("c:pieChart", SeriesKind::Pie),
            ("c:radarChart", SeriesKind::Radar),
            ("c:scatterChart", SeriesKind::Xy),
        ] {
            assert_eq!(kind_under(tag), kind, "{tag}");
        }
    }

    #[test]
    fn plots_without_a_series_class_are_unknown() {
        for tag in [
            "c:area3DChart",
            "c:bar3DChart",
            "c:stockChart",
            "c:fooChart",
        ] {
            assert_eq!(kind_under(tag), SeriesKind::Unknown, "{tag}");
        }
    }

    #[test]
    fn a_series_without_a_parent_fails_like_getparent_tag() {
        let mut doc = Document::parse(b"<x/>").unwrap();
        let ser = doc.create(crate::xml::QName::from_prefixed("c:ser").unwrap());
        assert_eq!(
            SeriesKind::of(&doc, ser).unwrap_err().to_string(),
            "'NoneType' object has no attribute 'tag'"
        );
    }

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"";

    fn ser_doc(parent: &str, inner: &str) -> Document {
        let xml = format!(
            "<{parent} {NS}><c:ser><c:idx val=\"0\"/><c:order val=\"0\"/>{inner}</c:ser></{parent}>"
        );
        Document::parse(xml.as_bytes()).unwrap()
    }

    fn ser_of(doc: &Document) -> Series {
        Series::new(doc.child_at(doc.root(), 0).unwrap().unwrap())
    }

    fn num_val(cnt: &str, pts: &str, tag: &str) -> String {
        format!("<c:{tag}><c:numRef><c:numCache>{cnt}{pts}</c:numCache></c:numRef></c:{tag}>")
    }

    fn pt(idx: &str, text: &str) -> String {
        format!("<c:pt idx=\"{idx}\"><c:v>{text}</c:v></c:pt>")
    }

    fn rendered(doc: &Document) -> String {
        let mut out = Vec::new();
        doc.serialize(&mut out);
        let all = String::from_utf8(out)
            .unwrap()
            .replace(&format!(" {NS}"), "");
        all.split_once('\n')
            .map_or(all.clone(), |(_, rest)| rest.to_string())
    }

    fn floats(v: &Values) -> Vec<(u64, Option<String>)> {
        v.pts
            .iter()
            .map(|(i, p)| match p {
                PtValue::Text(l) => (*i, l.text.clone()),
                PtValue::MissingV(_) => (*i, Some("<missing c:v>".into())),
            })
            .collect()
    }

    fn count_text(v: &Values) -> String {
        match &v.count {
            PyInt::Small(n) => n.to_string(),
            other => format!("{other:?}"),
        }
    }

    #[test]
    fn kind_of_each_tag() {
        // series.py:246-253, through the parent's Clark name as `_SeriesFactory` reads it
        for (tag, class) in [
            ("areaChart", "AreaSeries"),
            ("barChart", "BarSeries"),
            ("bubbleChart", "BubbleSeries"),
            ("doughnutChart", "PieSeries"),
            ("lineChart", "LineSeries"),
            ("pieChart", "PieSeries"),
            ("radarChart", "RadarSeries"),
            ("scatterChart", "XySeries"),
        ] {
            let kind = SeriesKind::from_clark(&format!("{{{CHART_NS}}}{tag}")).unwrap();
            assert_eq!(kind.class_name(), class, "{tag}");
            let doc = ser_doc(&format!("c:{tag}"), "");
            assert_eq!(SeriesKind::factory(&doc, ser_of(&doc).node).unwrap(), kind);
        }
    }

    #[test]
    fn factory_entries_are_the_dictionary() {
        // series.py:246-253
        let entries: Vec<_> = SeriesKind::factory_entries().collect();
        assert_eq!(entries.len(), 8);
        for (clark, kind) in entries {
            assert_eq!(SeriesKind::from_clark(&clark).unwrap(), kind, "{clark}");
        }
    }

    #[test]
    fn kind_unknown_tag_message() {
        // series.py:255-256 words the Clark name of the parent
        for tag in ["area3DChart", "bar3DChart", "stockChart", "plotArea"] {
            let doc = ser_doc(&format!("c:{tag}"), "");
            let e = SeriesKind::factory(&doc, ser_of(&doc).node).unwrap_err();
            assert_eq!(
                e.to_string(),
                format!("series class for {{{CHART_NS}}}{tag} not yet implemented")
            );
            assert!(matches!(e, Error::NotImplemented(_)));
        }
        assert!(SeriesKind::from_clark("c:barChart").is_err());
        assert!(SeriesKind::from_clark("{urn:other}barChart").is_err());
    }

    #[test]
    fn kind_of_a_detached_series_fails_like_getparent_tag() {
        let mut doc = Document::parse(b"<x/>").unwrap();
        let ser = doc.create(crate::xml::QName::from_prefixed("c:ser").unwrap());
        assert_eq!(
            SeriesKind::factory(&doc, ser).unwrap_err().to_string(),
            "'NoneType' object has no attribute 'tag'"
        );
    }

    #[test]
    fn name_absent() {
        let doc = ser_doc("c:barChart", "");
        assert_eq!(ser_of(&doc).name(&doc).unwrap(), "");
    }

    #[test]
    fn name_literal_needs_a_pt() {
        let doc = ser_doc("c:barChart", "<c:tx><c:v>lit</c:v></c:tx>");
        assert_eq!(ser_of(&doc).name(&doc).unwrap(), "");
    }

    #[test]
    fn name_strref_first_pt() {
        let doc = ser_doc(
            "c:barChart",
            &format!(
                "<c:tx><c:strRef><c:strCache>{}{}</c:strCache></c:strRef></c:tx>",
                pt("0", "A"),
                pt("1", "B")
            ),
        );
        assert_eq!(ser_of(&doc).name(&doc).unwrap(), "A");
    }

    #[test]
    fn name_empty_v_has_no_text_node() {
        let doc = ser_doc(
            "c:barChart",
            &format!(
                "<c:tx><c:strRef><c:strCache><c:pt idx=\"0\"><c:v/></c:pt>{}</c:strCache></c:strRef></c:tx>",
                pt("1", "B")
            ),
        );
        assert_eq!(ser_of(&doc).name(&doc).unwrap(), "B");
    }

    #[test]
    fn index_huge_text() {
        let doc = Document::parse(
            format!("<c:ser {NS}><c:idx val=\"99999999999999999999\"/></c:ser>").as_bytes(),
        )
        .unwrap();
        assert_eq!(
            Series::new(doc.root()).index(&doc).unwrap(),
            PyInt::Small(99_999_999_999_999_999_999)
        );
    }

    #[test]
    fn index_missing_child_message() {
        let doc = Document::parse(format!("<c:ser {NS}/>").as_bytes()).unwrap();
        assert_eq!(
            Series::new(doc.root()).index(&doc).unwrap_err().to_string(),
            "required ``<c:idx>`` child element not present"
        );
    }

    #[test]
    fn values_gaps() {
        // ptCount 4, pt idx 2 then idx 0 -> (1.0, None, 2.5, None)
        let doc = ser_doc(
            "c:barChart",
            &num_val(
                "<c:ptCount val=\"4\"/>",
                &(pt("2", "2.5") + &pt("0", "1")),
                "val",
            ),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!(count_text(&v), "4");
        assert_eq!(
            floats(&v),
            vec![(0, Some("1".into())), (2, Some("2.5".into()))]
        );
    }

    #[test]
    fn values_dup_idx_first() {
        let doc = ser_doc(
            "c:barChart",
            &num_val(
                "<c:ptCount val=\"4\"/>",
                &(pt("0", "1") + &pt("0", "9")),
                "val",
            ),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!(floats(&v), vec![(0, Some("1".into()))]);
    }

    #[test]
    fn values_idx_numeric_compare() {
        // `.//c:pt[@idx=1]` compares as numbers: "01", " 1 " and "1.0" are 1; "+1" and "1e0" are not
        let pts = pt("01", "5") + &pt("+1", "6") + &pt("x", "7") + &pt("-1", "8") + &pt("3", "9");
        let doc = ser_doc(
            "c:barChart",
            &num_val("<c:ptCount val=\"4\"/>", &pts, "val"),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!(
            floats(&v),
            vec![(1, Some("5".into())), (3, Some("9".into()))]
        );
    }

    #[test]
    fn values_two_ptcounts_first() {
        let doc = ser_doc(
            "c:barChart",
            &num_val("<c:ptCount val=\"2\"/><c:ptCount val=\"5\"/>", "", "val"),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!(count_text(&v), "2");
    }

    #[test]
    fn values_numlit() {
        let doc = ser_doc(
            "c:barChart",
            "<c:val><c:numLit><c:ptCount val=\"1\"/><c:pt idx=\"0\"><c:v>3</c:v></c:pt></c:numLit></c:val>",
        );
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!(
            (count_text(&v), floats(&v)),
            ("1".into(), vec![(0, Some("3".into()))])
        );
    }

    #[test]
    fn values_missing_sources_are_empty() {
        for inner in ["", "<c:val/>", "<c:val><c:numRef/></c:val>"] {
            let doc = ser_doc("c:barChart", inner);
            let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
            assert_eq!((count_text(&v), v.pts.len()), ("0".into(), 0), "{inner}");
        }
        let doc = ser_doc(
            "c:scatterChart",
            &num_val("<c:ptCount val=\"2\"/>", "", "xVal"),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::YVal).unwrap();
        assert_eq!(count_text(&v), "0");
    }

    #[test]
    fn values_yval_reads_the_y_source() {
        let doc = ser_doc(
            "c:scatterChart",
            &(num_val("<c:ptCount val=\"1\"/>", &pt("0", "1"), "xVal")
                + &num_val("<c:ptCount val=\"2\"/>", &pt("1", "6"), "yVal")),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::YVal).unwrap();
        assert_eq!(
            (count_text(&v), floats(&v)),
            ("2".into(), vec![(1, Some("6".into()))])
        );
    }

    #[test]
    fn values_negative_count_empty() {
        let doc = ser_doc(
            "c:barChart",
            &num_val("<c:ptCount val=\"-1\"/>", &pt("0", "1"), "val"),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!((count_text(&v), v.pts.len()), ("-1".into(), 0));
    }

    #[test]
    fn values_count_text_errors_are_ints() {
        for (text, message) in [
            ("2.0", "invalid literal for int() with base 10: '2.0'"),
            ("x", "invalid literal for int() with base 10: 'x'"),
        ] {
            let doc = ser_doc(
                "c:barChart",
                &num_val(&format!("<c:ptCount val=\"{text}\"/>"), "", "val"),
            );
            let e = ser_of(&doc).values(&doc, ValueSource::Val).unwrap_err();
            assert_eq!(e.to_string(), message);
        }
    }

    #[test]
    fn values_no_text_and_missing_v_kept_in_order() {
        let pts = "<c:pt idx=\"2\"/><c:pt idx=\"0\"><c:v/></c:pt>";
        let doc = ser_doc("c:barChart", &num_val("<c:ptCount val=\"3\"/>", pts, "val"));
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!(v.pts.len(), 2);
        assert_eq!(v.pts[0].0, 0);
        assert!(matches!(&v.pts[0].1, PtValue::Text(l) if l.text.is_none()));
        assert_eq!(v.pts[1].0, 2);
        let PtValue::MissingV(e) = &v.pts[1].1 else {
            panic!("a point without c:v keeps its error");
        };
        assert_eq!(
            e.to_string(),
            "required ``<c:v>`` child element not present"
        );
    }

    #[test]
    fn values_single_pass_equals_pt_v() {
        let pts = pt("3", "3")
            + &pt("0", "0")
            + &pt("01", "x")
            + &pt(" 2 ", "2")
            + &pt("1.0", "y")
            + &pt("5", "5")
            + &pt("0", "dup");
        let doc = ser_doc(
            "c:barChart",
            &num_val("<c:ptCount val=\"6\"/>", &pts, "val"),
        );
        let ser = ser_of(&doc);
        let v = ser.values(&doc, ValueSource::Val).unwrap();
        let source = ser.value_source(&doc, ValueSource::Val).unwrap().unwrap();
        let mut sparse = v.pts.iter().peekable();
        for idx in 0..6u32 {
            let one = crate::chart::oxml_series::num_data_source_pt_v(&doc, source, idx)
                .unwrap()
                .map(|l| l.text);
            let pass = match sparse.peek() {
                Some((i, PtValue::Text(l))) if *i == u64::from(idx) => {
                    let text = l.text.clone();
                    sparse.next();
                    Some(text)
                }
                _ => None,
            };
            assert_eq!(pass, one, "index {idx}");
        }
        assert!(sparse.next().is_none());
    }

    #[test]
    fn values_count_1e9_allocates_only_points() {
        let doc = ser_doc(
            "c:barChart",
            &num_val(
                "<c:ptCount val=\"1000000000\"/>",
                &(pt("0", "1") + &pt("999999999", "2") + &pt("1000000000", "3")),
                "val",
            ),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!(
            floats(&v),
            vec![(0, Some("1".into())), (999_999_999, Some("2".into()))]
        );
    }

    #[test]
    fn values_count_past_u64_still_sparse() {
        let doc = ser_doc(
            "c:barChart",
            &num_val(
                &format!("<c:ptCount val=\"1{}\"/>", "0".repeat(30)),
                &pt("7", "1"),
                "val",
            ),
        );
        let v = ser_of(&doc).values(&doc, ValueSource::Val).unwrap();
        assert_eq!(floats(&v), vec![(7, Some("1".into()))]);
    }

    #[test]
    fn invert_absent_true() {
        let doc = ser_doc("c:barChart", "");
        assert!(ser_of(&doc).invert_if_negative(&doc).unwrap());
    }

    #[test]
    fn invert_reads_the_attribute() {
        let doc = ser_doc("c:barChart", "<c:invertIfNegative val=\"0\"/>");
        assert!(!ser_of(&doc).invert_if_negative(&doc).unwrap());
    }

    #[test]
    fn set_invert_position() {
        let mut doc = ser_doc("c:barChart", "<c:tx/><c:cat/><c:val/>");
        let ser = ser_of(&doc);
        let target = ser.invert_if_negative_target(&mut doc).unwrap();
        set_bool_explicit_val(&mut doc, target, false).unwrap();
        assert!(rendered(&doc).contains("<c:tx/><c:invertIfNegative val=\"0\"/><c:cat/>"));
        assert_eq!(ser.invert_if_negative_target(&mut doc).unwrap(), target);
        set_bool_explicit_val(&mut doc, target, true).unwrap();
        assert!(rendered(&doc).contains("<c:invertIfNegative val=\"1\"/>"));
    }

    #[test]
    fn invert_target_is_added_without_a_value() {
        let mut doc = ser_doc("c:barChart", "<c:cat/>");
        ser_of(&doc).invert_if_negative_target(&mut doc).unwrap();
        assert!(rendered(&doc).contains("<c:invertIfNegative"));
    }

    #[test]
    fn smooth_absent_true() {
        let doc = ser_doc("c:lineChart", "");
        assert!(ser_of(&doc).smooth(&doc).unwrap());
    }

    #[test]
    fn smooth_reads_the_attribute_with_default_true() {
        let doc = ser_doc("c:lineChart", "<c:smooth val=\"0\"/>");
        assert!(!ser_of(&doc).smooth(&doc).unwrap());
        let doc = ser_doc("c:lineChart", "<c:smooth/>");
        assert!(ser_of(&doc).smooth(&doc).unwrap());
    }

    #[test]
    fn smooth_target_is_added_without_a_value() {
        let mut doc = ser_doc("c:lineChart", "<c:marker/><c:cat/><c:val/>");
        let ser = ser_of(&doc);
        let target = ser.smooth_target(&mut doc).unwrap();
        assert!(rendered(&doc).contains("<c:val/><c:smooth/>"));
        assert_eq!(ser.smooth_target(&mut doc).unwrap(), target);
        assert!(ser.smooth(&doc).unwrap());
    }

    #[test]
    fn write_boolean_spells_the_value_and_removes_it_for_the_default() {
        let mut doc = ser_doc("c:lineChart", "<c:cat/><c:val/>");
        let ser = ser_of(&doc);
        let target = ser.smooth_target(&mut doc).unwrap();
        write_boolean(&mut doc, target, Some("0")).unwrap();
        assert!(rendered(&doc).contains("<c:smooth val=\"0\"/>"));
        assert!(!ser.smooth(&doc).unwrap());
        // a value that is not equal to True yet spells "1" is written, not removed
        write_boolean(&mut doc, target, Some("1")).unwrap();
        assert!(rendered(&doc).contains("<c:smooth val=\"1\"/>"));
        write_boolean(&mut doc, target, None).unwrap();
        assert!(rendered(&doc).contains("<c:smooth/>"));
        write_boolean(&mut doc, target, None).unwrap();
        assert!(rendered(&doc).contains("<c:smooth/>"));
    }

    #[test]
    fn of_element_is_a_ser_only() {
        let doc = ser_doc("c:barChart", "");
        let ser = ser_of(&doc).node;
        assert_eq!(
            Series::of_element(&doc, ser).unwrap(),
            Some(Series::new(ser))
        );
        for xml in [
            "<a:tc xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"/>".to_string(),
            format!("<c:dPt {NS}><c:idx val=\"0\"/></c:dPt>"),
            format!("<c:barChart {NS}/>"),
            "<ser/>".to_string(),
        ] {
            let doc = Document::parse(xml.as_bytes()).unwrap();
            assert_eq!(Series::of_element(&doc, doc.root()).unwrap(), None, "{xml}");
        }
    }

    #[test]
    fn data_labels_target_xml() {
        let mut doc = ser_doc("c:barChart", "<c:tx/><c:marker/><c:cat/><c:val/>");
        let ser = ser_of(&doc);
        let first = ser.data_labels_target(&mut doc).unwrap();
        assert!(rendered(&doc).contains(
            "<c:marker/><c:dLbls><c:showLegendKey val=\"0\"/><c:showVal val=\"0\"/>\
             <c:showCatName val=\"0\"/><c:showSerName val=\"0\"/><c:showPercent val=\"0\"/>\
             <c:showBubbleSize val=\"0\"/><c:showLeaderLines val=\"1\"/></c:dLbls><c:cat/>"
        ));
        assert_eq!(ser.data_labels_target(&mut doc).unwrap(), first);
    }
}
