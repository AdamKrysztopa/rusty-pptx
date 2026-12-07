//! `Chart`'s title, legend and axes (`chart.py`), over `c:chartSpace` and its `c:chart`.

use super::Chart;
use crate::chart::axis::AxisKind;
use crate::chart::oxml_chart::{
    chart_has_legend, set_bool_explicit_val, set_chart_has_legend, space_cat_ax_lst,
    space_date_ax_lst, space_val_ax_lst,
};
use crate::error::{Error, Result};
use crate::oxml::schema_generated::{ct_chart, ct_chart_space};
use crate::xml::{Document, NodeId};

pub const NO_CATEGORY_AXIS: &str = "chart has no category axis";
pub const NO_VALUE_AXIS: &str = "chart has no value axis";
/// The lists `category_axis` looks in, in order.
pub const CATEGORY_AXIS_ORDER: [AxisKind; 3] =
    [AxisKind::Category, AxisKind::Date, AxisKind::Value];

/// `c:chart`: the element whose methods the title and legend members call by name, so each is a
/// step the caller can replace with the element's own.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ChartElement(pub NodeId);

impl ChartElement {
    /// `get_or_add_title()`.
    pub fn title_target(self, doc: &mut Document) -> Result<NodeId> {
        ct_chart::get_or_add_title(doc, self.0)
    }

    /// `_remove_title()`, then the `c:autoTitleDeleted` still to be set.
    pub fn delete_title(self, doc: &mut Document) -> Result<NodeId> {
        ct_chart::_remove_title(doc, self.0)?;
        ct_chart::get_or_add_autoTitleDeleted(doc, self.0)
    }

    /// `autoTitleDeleted.val = True`.
    pub fn mark_title_deleted(doc: &mut Document, auto_title_deleted: NodeId) -> Result<()> {
        set_bool_explicit_val(doc, auto_title_deleted, true)
    }

    pub fn set_has_legend(self, doc: &mut Document, on: bool) -> Result<()> {
        set_chart_has_legend(doc, self.0, on)
    }
}

impl Chart {
    /// `c:chart`, required.
    pub fn chart_element(self, doc: &Document) -> Result<ChartElement> {
        ct_chart_space::chart(doc, self.0).map(ChartElement)
    }

    pub fn has_title(self, doc: &Document) -> Result<bool> {
        Ok(ct_chart::title(doc, self.chart_element(doc)?.0)?.is_some())
    }

    /// False removes the title and sets `c:autoTitleDeleted`; true adds a missing title and
    /// leaves `c:autoTitleDeleted` as it is.
    pub fn set_has_title(self, doc: &mut Document, on: bool) -> Result<()> {
        let chart = self.chart_element(doc)?;
        if on {
            return chart.title_target(doc).map(drop);
        }
        let deleted = chart.delete_title(doc)?;
        ChartElement::mark_title_deleted(doc, deleted)
    }

    /// The `c:title` that `chart_title` wraps, added when missing.
    pub fn title_target(self, doc: &mut Document) -> Result<NodeId> {
        self.chart_element(doc)?.title_target(doc)
    }

    pub fn has_legend(self, doc: &Document) -> Result<bool> {
        chart_has_legend(doc, self.chart_element(doc)?.0)
    }

    pub fn set_has_legend(self, doc: &mut Document, on: bool) -> Result<()> {
        self.chart_element(doc)?.set_has_legend(doc, on)
    }

    pub fn legend(self, doc: &Document) -> Result<Option<NodeId>> {
        ct_chart::legend(doc, self.chart_element(doc)?.0)
    }

    /// The axes of `kind` under the plot area, in document order.
    pub fn axes(self, doc: &Document, kind: AxisKind) -> Result<Vec<NodeId>> {
        match kind {
            AxisKind::Category => space_cat_ax_lst(doc, self.0),
            AxisKind::Date => space_date_ax_lst(doc, self.0),
            AxisKind::Value => space_val_ax_lst(doc, self.0),
        }
    }

    /// The first category axis, else the first date axis, else the first value axis (the X axis
    /// of an XY or bubble chart).
    pub fn category_axis(self, doc: &Document) -> Result<(AxisKind, NodeId)> {
        for kind in CATEGORY_AXIS_ORDER {
            if let Some(&axis) = self.axes(doc, kind)?.first() {
                return Ok((kind, axis));
            }
        }
        Err(Error::Value(NO_CATEGORY_AXIS.into()))
    }

    /// The second value axis when there is more than one, else the only one.
    pub fn value_axis(self, doc: &Document) -> Result<NodeId> {
        let axes = self.axes(doc, AxisKind::Value)?;
        axes.get(1)
            .or_else(|| axes.first())
            .copied()
            .ok_or_else(|| Error::Value(NO_VALUE_AXIS.into()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::xml::QName;

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" \
                      xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

    fn space(chart: &str) -> (Document, Chart) {
        let xml = format!("<c:chartSpace {NS}><c:chart>{chart}</c:chart></c:chartSpace>");
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let chart = Chart(doc.root());
        (doc, chart)
    }

    fn body(doc: &Document) -> String {
        let mut out = Vec::new();
        doc.serialize(&mut out);
        let all = String::from_utf8(out).unwrap();
        let (_, rest) = all.split_once("<c:chart>").unwrap_or((&all, ""));
        rest.split("</c:chart>").next().unwrap_or("").to_owned()
    }

    fn axes(tags: &[(&str, u32)]) -> (Document, Chart) {
        let inner: String = tags
            .iter()
            .map(|(tag, id)| format!("<c:{tag}><c:axId val=\"{id}\"/></c:{tag}>"))
            .collect();
        space(&format!("<c:plotArea>{inner}</c:plotArea>"))
    }

    fn id(doc: &Document, axis: NodeId) -> String {
        let first = doc.children(axis).unwrap().next().unwrap();
        doc.attr(first, &QName::from_parts(None, "val"))
            .unwrap()
            .unwrap()
            .to_owned()
    }

    #[test]
    fn has_title_false_on_fresh_chart() {
        let (doc, chart) = space("<c:autoTitleDeleted val=\"0\"/><c:plotArea/>");
        assert!(!chart.has_title(&doc).unwrap());
        let (doc, chart) = space("<c:title/><c:plotArea/>");
        assert!(chart.has_title(&doc).unwrap());
    }

    #[test]
    fn set_has_title_false_sets_auto_title_deleted() {
        let (mut doc, chart) = space("<c:title/><c:plotArea/>");
        chart.set_has_title(&mut doc, false).unwrap();
        assert_eq!(body(&doc), "<c:autoTitleDeleted val=\"1\"/><c:plotArea/>");
        let (mut doc, chart) = space("<c:autoTitleDeleted val=\"0\"/><c:plotArea/>");
        chart.set_has_title(&mut doc, false).unwrap();
        assert_eq!(body(&doc), "<c:autoTitleDeleted val=\"1\"/><c:plotArea/>");
    }

    #[test]
    fn set_has_title_true_keeps_auto_title_deleted() {
        let (mut doc, chart) = space("<c:autoTitleDeleted val=\"1\"/><c:plotArea/>");
        chart.set_has_title(&mut doc, true).unwrap();
        assert_eq!(
            body(&doc),
            "<c:title><c:layout/><c:overlay val=\"0\"/></c:title>\
             <c:autoTitleDeleted val=\"1\"/><c:plotArea/>"
        );
    }

    #[test]
    fn title_target_inserts_before_auto_title_deleted() {
        let (mut doc, chart) = space("<c:autoTitleDeleted val=\"0\"/><c:plotArea/>");
        let title = chart.title_target(&mut doc).unwrap();
        assert_eq!(chart.title_target(&mut doc).unwrap(), title);
        assert!(body(&doc).starts_with("<c:title>"));
    }

    #[test]
    fn legend_none_then_some() {
        let (mut doc, chart) = space("<c:plotArea/><c:dispBlanksAs val=\"gap\"/>");
        assert!(!chart.has_legend(&doc).unwrap());
        assert_eq!(chart.legend(&doc).unwrap(), None);
        chart.set_has_legend(&mut doc, true).unwrap();
        assert!(chart.has_legend(&doc).unwrap());
        assert!(chart.legend(&doc).unwrap().is_some());
        assert_eq!(
            body(&doc),
            "<c:plotArea/><c:legend/><c:dispBlanksAs val=\"gap\"/>"
        );
        chart.set_has_legend(&mut doc, false).unwrap();
        assert_eq!(body(&doc), "<c:plotArea/><c:dispBlanksAs val=\"gap\"/>");
    }

    #[test]
    fn category_axis_prefers_cat_then_date_then_val() {
        for (tags, kind, want) in [
            (
                &[("valAx", 1), ("dateAx", 2), ("catAx", 3), ("catAx", 4)][..],
                AxisKind::Category,
                "3",
            ),
            (&[("valAx", 1), ("dateAx", 2)][..], AxisKind::Date, "2"),
            (&[("valAx", 1), ("valAx", 2)][..], AxisKind::Value, "1"),
        ] {
            let (doc, chart) = axes(tags);
            let (found, node) = chart.category_axis(&doc).unwrap();
            assert_eq!((found, id(&doc, node).as_str()), (kind, want));
        }
    }

    #[test]
    fn category_axis_none_is_value_error() {
        let (doc, chart) = axes(&[("serAx", 1)]);
        let err = chart.category_axis(&doc).unwrap_err();
        assert!(matches!(err, Error::Value(m) if m == "chart has no category axis"));
    }

    #[test]
    fn value_axis_takes_second_when_two() {
        for (tags, want) in [
            (&[("valAx", 1)][..], "1"),
            (&[("valAx", 1), ("valAx", 2)][..], "2"),
            (&[("valAx", 1), ("valAx", 2), ("valAx", 3)][..], "2"),
        ] {
            let (doc, chart) = axes(tags);
            assert_eq!(id(&doc, chart.value_axis(&doc).unwrap()), want);
        }
    }

    #[test]
    fn value_axis_none_is_value_error() {
        let (doc, chart) = axes(&[("catAx", 1)]);
        let err = chart.value_axis(&doc).unwrap_err();
        assert!(matches!(err, Error::Value(m) if m == "chart has no value axis"));
    }

    #[test]
    fn a_chart_space_without_its_required_children_is_invalid() {
        let xml = format!("<c:chartSpace {NS}/>");
        let mut doc = Document::parse(xml.as_bytes()).unwrap();
        let chart = Chart(doc.root());
        for result in [
            chart.has_title(&doc).map(drop),
            chart.has_legend(&doc).map(drop),
            chart.category_axis(&doc).map(drop),
            chart.value_axis(&doc).map(drop),
            chart.title_target(&mut doc).map(drop),
        ] {
            assert!(matches!(result, Err(Error::InvalidXml(_))));
        }
    }
}
