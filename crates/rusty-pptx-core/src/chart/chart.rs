//! The chart (`c:chartSpace`) as `pptx/chart/chart.py`'s `Chart` reads and writes it. `Chart`
//! members of T28 are added by that task.

use super::Arg;
use super::oxml_chart::plot_area_x_charts;
use super::oxml_dispatch::attr_int;
use super::plot::{DocFacts, PlotKind, chart_type, write_val};
use crate::enums::XlChartType;
use crate::error::{Error, Result};
use crate::oxml::engine;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::BASEOXMLELEMENT;
use crate::py::PyInt;
use crate::xml::{Document, NodeId};

/// The inclusive bounds of `ST_Style` (simpletypes.py:615).
pub const STYLE_RANGE: (i128, i128) = (1, 48);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Chart(pub NodeId);

impl Chart {
    /// The chart of `el` when it is a `c:chartSpace`: any other element's members are upstream's
    /// attribute lookups on its own class.
    pub fn of_element(doc: &Document, el: NodeId) -> Result<Option<Chart>> {
        Ok((engine::nsptag(doc, el)?.as_deref() == Some("c:chartSpace")).then_some(Chart(el)))
    }

    /// `c:style/@val`, `None` without a `c:style`.
    pub fn chart_style(self, doc: &Document) -> Result<Option<PyInt>> {
        match engine::get_child(doc, self.0, BASEOXMLELEMENT, "style")? {
            None => Ok(None),
            Some(style) => attr_int(doc, style, "val").map(Some),
        }
    }

    /// `chart_style = value`: the old `c:style` goes first, and the new one is inserted only
    /// when `value` passes, so a rejected value leaves none.
    pub fn set_chart_style(self, doc: &mut Document, value: Option<&Arg>) -> Result<()> {
        self.remove_style(doc)?;
        match value {
            None | Some(PyVal::None) => Ok(()),
            Some(value) => self.add_style(doc, value),
        }
    }

    pub fn remove_style(self, doc: &mut Document) -> Result<()> {
        engine::remove(doc, self.0, BASEOXMLELEMENT, "_remove_style")
    }

    pub fn add_style(self, doc: &mut Document, value: &Arg) -> Result<()> {
        engine::add(
            doc,
            self.0,
            BASEOXMLELEMENT,
            "_add_style",
            &[("val", value.clone())],
        )
        .map(drop)
    }

    /// `_add_style` for a value already checked and made into text: the new `c:style` is
    /// inserted only once its attribute is set.
    pub fn add_style_text(self, doc: &mut Document, text: &str) -> Result<()> {
        let style = engine::new_child(doc, self.0, BASEOXMLELEMENT, "_new_style")?;
        write_val(doc, style, Some(text))?;
        engine::insert(doc, self.0, BASEOXMLELEMENT, "_insert_style", style).map(drop)
    }

    /// `c:chart/c:plotArea`, each required.
    pub fn plot_area(self, doc: &Document) -> Result<NodeId> {
        let chart = engine::get_required(doc, self.0, BASEOXMLELEMENT, "chart")?;
        engine::get_required(doc, chart, BASEOXMLELEMENT, "plotArea")
    }

    /// The xChart elements of the plot area, in document order.
    pub fn x_charts(self, doc: &Document) -> Result<Vec<NodeId>> {
        plot_area_x_charts(doc, self.plot_area(doc)?)
    }

    /// The type of the first plot.
    pub fn chart_type(self, doc: &Document) -> Result<XlChartType> {
        let Some(&x_chart) = self.x_charts(doc)?.first() else {
            return Err(Error::Index("tuple index out of range".into()));
        };
        let kind = PlotKind::supported(doc, x_chart)?;
        chart_type(kind, &mut DocFacts { doc, x_chart })
    }

    /// The `a:defRPr` `Chart.font` wraps, created as far as it is missing.
    pub fn font_target(self, doc: &mut Document) -> Result<NodeId> {
        let tx_pr = engine::get_or_add(doc, self.0, BASEOXMLELEMENT, "get_or_add_txPr")?;
        let paragraphs = engine::list(doc, tx_pr, BASEOXMLELEMENT, "p_lst")?;
        let Some(&p) = paragraphs.first() else {
            return Err(Error::Index("list index out of range".into()));
        };
        let p_pr = engine::get_or_add(doc, p, BASEOXMLELEMENT, "get_or_add_pPr")?;
        engine::get_or_add(doc, p_pr, BASEOXMLELEMENT, "get_or_add_defRPr")
    }
}

mod chart_access;
pub use chart_access::{CATEGORY_AXIS_ORDER, ChartElement, NO_CATEGORY_AXIS, NO_VALUE_AXIS};

#[cfg(test)]
mod tests {
    use super::*;

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" \
                      xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

    fn space(inner: &str) -> (Document, Chart) {
        let xml = format!("<c:chartSpace {NS}>{inner}</c:chartSpace>");
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let chart = Chart(doc.root());
        (doc, chart)
    }

    fn inner(doc: &Document) -> String {
        let mut out = Vec::new();
        doc.serialize(&mut out);
        let all = String::from_utf8(out).unwrap();
        let start = all.find("<c:chartSpace").unwrap();
        let body = &all[start..];
        match body.split_once('>') {
            Some((head, _)) if head.ends_with('/') => String::new(),
            Some((_, rest)) => rest
                .trim_end()
                .trim_end_matches("</c:chartSpace>")
                .to_owned(),
            None => String::new(),
        }
    }

    fn int(v: i128) -> PyVal {
        PyVal::Int(PyInt::Small(v))
    }

    #[test]
    fn chart_is_a_copy_of_its_node() {
        let (_, a) = space("");
        let b = a;
        assert_eq!(a, b);
        assert_eq!(std::mem::size_of::<Chart>(), std::mem::size_of::<NodeId>());
    }

    #[test]
    fn chart_style_reads_val_or_none() {
        let (doc, chart) = space("<c:chart/>");
        assert_eq!(chart.chart_style(&doc).unwrap(), None);
        let (doc, chart) = space("<c:style val=\"26\"/>");
        assert_eq!(chart.chart_style(&doc).unwrap(), Some(PyInt::Small(26)));
    }

    #[test]
    fn chart_style_position() {
        let (mut doc, chart) = space("<c:date1904/><c:chart/><c:externalData/>");
        chart.set_chart_style(&mut doc, Some(&int(5))).unwrap();
        assert_eq!(
            inner(&doc),
            "<c:date1904/><c:style val=\"5\"/><c:chart/><c:externalData/>"
        );
        chart.set_chart_style(&mut doc, None).unwrap();
        assert_eq!(inner(&doc), "<c:date1904/><c:chart/><c:externalData/>");
    }

    #[test]
    fn chart_style_remove_then_reject_leaves_none() {
        let (mut doc, chart) = space("<c:style val=\"3\"/><c:chart/>");
        let err = chart.set_chart_style(&mut doc, Some(&int(0))).unwrap_err();
        assert_eq!(
            err.to_string(),
            "value must be in range 1 to 48 inclusive, got 0"
        );
        assert_eq!(inner(&doc), "<c:chart/>");
        assert_eq!(chart.chart_style(&doc).unwrap(), None);
    }

    #[test]
    fn add_style_text_inserts_the_given_text_in_place() {
        let (mut doc, chart) = space("<c:date1904/><c:chart/>");
        chart.add_style_text(&mut doc, "True").unwrap();
        assert_eq!(
            inner(&doc),
            "<c:date1904/><c:style val=\"True\"/><c:chart/>"
        );
        let (mut doc, chart) = space("<c:chart/>");
        assert!(chart.add_style_text(&mut doc, "a\u{0}b").is_err());
        assert_eq!(inner(&doc), "<c:chart/>");
        assert_eq!(STYLE_RANGE, (1, 48));
        chart
            .set_chart_style(&mut doc, Some(&int(STYLE_RANGE.1)))
            .unwrap();
        assert!(
            chart
                .set_chart_style(&mut doc, Some(&int(STYLE_RANGE.1 + 1)))
                .is_err()
        );
    }

    #[test]
    fn plot_area_missing_chart_message() {
        let (doc, chart) = space("");
        assert_eq!(
            chart.plot_area(&doc).unwrap_err().to_string(),
            "required ``<c:chart>`` child element not present"
        );
        let (doc, chart) = space("<c:chart/>");
        assert_eq!(
            chart.plot_area(&doc).unwrap_err().to_string(),
            "required ``<c:plotArea>`` child element not present"
        );
    }

    #[test]
    fn chart_type_is_the_first_plot() {
        let (doc, chart) =
            space("<c:chart><c:plotArea><c:pieChart/><c:areaChart/></c:plotArea></c:chart>");
        assert_eq!(chart.chart_type(&doc).unwrap(), XlChartType::Pie);
        assert_eq!(chart.x_charts(&doc).unwrap().len(), 2);
        let (doc, chart) = space("<c:chart><c:plotArea/></c:chart>");
        assert_eq!(
            chart.chart_type(&doc).unwrap_err().to_string(),
            "tuple index out of range"
        );
        let (doc, chart) = space("<c:chart><c:plotArea><c:surfaceChart/></c:plotArea></c:chart>");
        assert!(matches!(chart.chart_type(&doc), Err(Error::Value(_))));
    }

    #[test]
    fn font_target_creates_default_txpr() {
        let (mut doc, chart) = space("<c:chart/><c:externalData/>");
        let first = chart.font_target(&mut doc).unwrap();
        assert_eq!(
            inner(&doc),
            "<c:chart/><c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr/></a:pPr></a:p>\
             </c:txPr><c:externalData/>"
        );
        assert_eq!(chart.font_target(&mut doc).unwrap(), first);
    }

    #[test]
    fn font_target_no_paragraph() {
        let (mut doc, chart) = space("<c:txPr><a:bodyPr/></c:txPr>");
        let err = chart.font_target(&mut doc).unwrap_err();
        assert!(matches!(err, Error::Index(_)));
        assert_eq!(err.to_string(), "list index out of range");
        assert_eq!(inner(&doc), "<c:txPr><a:bodyPr/></c:txPr>");
    }
}
