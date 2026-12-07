//! A data point: the series element and its index, and the point sequences over a series
//! (`pptx/chart/point.py`).

use super::oxml_series::{PtCount, ser_get_or_add_d_pt_for_point, ser_pt_count_val};
use super::series::Series;
use crate::error::Result;
use crate::py::PyInt;
use crate::xml::{Document, NodeId};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Point {
    pub ser: NodeId,
    pub idx: u32,
}

/// Which source a point sequence takes its length from: the categories, the X and Y values, or
/// those and the bubble sizes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PointsKind {
    Category,
    Xy,
    Bubble,
}

impl PointsKind {
    /// The sources whose counts upstream takes the `min` of, in the order it reads them.
    pub fn sources(self) -> &'static [PtCount] {
        match self {
            PointsKind::Category => &[PtCount::Cat],
            PointsKind::Xy => &[PtCount::XVal, PtCount::YVal],
            PointsKind::Bubble => &[PtCount::XVal, PtCount::YVal, PtCount::BubbleSize],
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Points {
    pub ser: NodeId,
}

impl Points {
    /// One of the point counts, `None` when the element is not a series (see
    /// [`Series::of_element`]).
    pub fn count(self, doc: &Document, which: PtCount) -> Result<Option<PyInt>> {
        if Series::of_element(doc, self.ser)?.is_none() {
            return Ok(None);
        }
        ser_pt_count_val(doc, self.ser, which).map(Some)
    }

    /// `ser.get_or_add_dPt_for_point(idx)` for an index that is an exact `int` of `0..=u32::MAX`:
    /// the `c:dPt` whose `c:idx/@val` is the text of the index, or a new one after the last.
    pub fn dpt_target(self, doc: &mut Document, idx: u32) -> Result<NodeId> {
        ser_get_or_add_d_pt_for_point(doc, self.ser, idx)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::xml::Document;

    #[test]
    fn points_of_one_series_differ_by_index() {
        let doc = Document::parse(b"<c:ser xmlns:c=\"urn:c\"/>").unwrap();
        let a = Point {
            ser: doc.root(),
            idx: 0,
        };
        assert_ne!(
            a,
            Point {
                ser: doc.root(),
                idx: 1
            }
        );
        assert_eq!(
            a,
            Point {
                ser: doc.root(),
                idx: 0
            }
        );
    }

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"";

    fn ser_doc(inner: &str) -> Document {
        Document::parse(
            format!("<c:ser {NS}><c:idx val=\"0\"/><c:order val=\"0\"/>{inner}</c:ser>").as_bytes(),
        )
        .unwrap()
    }

    fn cache(tag: &str, count: &str) -> String {
        format!(
            "<c:{tag}><c:numRef><c:numCache><c:ptCount val=\"{count}\"/></c:numCache></c:numRef></c:{tag}>"
        )
    }

    fn counts(points: Points, doc: &Document, kind: PointsKind) -> Result<Vec<PyInt>> {
        kind.sources()
            .iter()
            .map(|&which| Ok(points.count(doc, which)?.expect("a series")))
            .collect()
    }

    fn small(counts: Vec<PyInt>) -> Vec<i128> {
        counts
            .into_iter()
            .map(|c| match c {
                PyInt::Small(n) => n,
                other => panic!("{other:?}"),
            })
            .collect()
    }

    fn dpt_idx_order(doc: &Document) -> Vec<String> {
        crate::chart::oxml_chart::xpath_strings(doc, doc.root(), "c:dPt/c:idx/@val").unwrap()
    }

    #[test]
    fn count_category() {
        let doc = ser_doc(&cache("cat", "3"));
        let points = Points { ser: doc.root() };
        assert_eq!(
            small(counts(points, &doc, PointsKind::Category).unwrap()),
            [3]
        );
        let doc = ser_doc("");
        let points = Points { ser: doc.root() };
        assert_eq!(
            small(counts(points, &doc, PointsKind::Category).unwrap()),
            [0]
        );
    }

    #[test]
    fn count_xy_order() {
        let doc = ser_doc(&(cache("xVal", "3") + &cache("yVal", "2")));
        let points = Points { ser: doc.root() };
        assert_eq!(small(counts(points, &doc, PointsKind::Xy).unwrap()), [3, 2]);
        let doc = ser_doc(&cache("xVal", "3"));
        let points = Points { ser: doc.root() };
        assert_eq!(small(counts(points, &doc, PointsKind::Xy).unwrap()), [3, 0]);
        // x is read first: its failure wins over y's
        let doc = ser_doc(&(cache("xVal", "x") + &cache("yVal", "y")));
        let points = Points { ser: doc.root() };
        let e = counts(points, &doc, PointsKind::Xy).unwrap_err();
        assert_eq!(e.to_string(), "invalid literal for int() with base 10: 'x'");
    }

    #[test]
    fn count_bubble_order() {
        let doc = ser_doc(&(cache("xVal", "5") + &cache("yVal", "3") + &cache("bubbleSize", "4")));
        let points = Points { ser: doc.root() };
        assert_eq!(
            small(counts(points, &doc, PointsKind::Bubble).unwrap()),
            [5, 3, 4]
        );
        let doc = ser_doc(&(cache("xVal", "5") + &cache("yVal", "3") + &cache("bubbleSize", "z")));
        let points = Points { ser: doc.root() };
        let e = counts(points, &doc, PointsKind::Bubble).unwrap_err();
        assert_eq!(e.to_string(), "invalid literal for int() with base 10: 'z'");
    }

    #[test]
    fn count_of_one_source() {
        let doc = ser_doc(&(cache("xVal", "3") + &cache("yVal", "2")));
        let points = Points { ser: doc.root() };
        let y = points.count(&doc, PtCount::YVal).unwrap();
        assert_eq!(y.map(|c| small(vec![c])), Some(vec![2]));
    }

    #[test]
    fn count_of_an_element_that_is_not_a_series_is_none() {
        for tag in ["c:dPt", "c:barChart"] {
            let doc = Document::parse(format!("<{tag} {NS}/>").as_bytes()).unwrap();
            let points = Points { ser: doc.root() };
            assert_eq!(points.count(&doc, PtCount::Cat).unwrap(), None, "{tag}");
        }
    }

    #[test]
    fn sources_of_each_sequence_in_upstreams_order() {
        // point.py:36-40 (bubble), point.py:51 (category), point.py:101 (xy)
        assert_eq!(PointsKind::Category.sources(), [PtCount::Cat]);
        assert_eq!(PointsKind::Xy.sources(), [PtCount::XVal, PtCount::YVal]);
        assert_eq!(
            PointsKind::Bubble.sources(),
            [PtCount::XVal, PtCount::YVal, PtCount::BubbleSize]
        );
    }

    #[test]
    fn dpt_target_insertion_order() {
        let mut doc = ser_doc("<c:tx/><c:cat/><c:val/>");
        let points = Points { ser: doc.root() };
        for idx in [2, 0, 1] {
            points.dpt_target(&mut doc, idx).unwrap();
        }
        assert_eq!(dpt_idx_order(&doc), ["2", "0", "1"]);
        let mut out = Vec::new();
        doc.serialize(&mut out);
        let text = String::from_utf8(out).unwrap();
        assert!(text.contains("<c:tx/><c:dPt><c:idx val=\"2\"/></c:dPt>"));
        assert!(text.contains("</c:dPt><c:cat/><c:val/>"));
    }

    #[test]
    fn dpt_target_finds_existing() {
        let mut doc =
            ser_doc("<c:dPt><c:idx val=\"1\"/></c:dPt><c:dPt><c:idx val=\"01\"/></c:dPt>");
        let points = Points { ser: doc.root() };
        let first = doc.child_at(doc.root(), 2).unwrap().unwrap();
        assert_eq!(points.dpt_target(&mut doc, 1).unwrap(), first);
        assert_eq!(dpt_idx_order(&doc), ["1", "01"]);
        points.dpt_target(&mut doc, 4).unwrap();
        assert_eq!(dpt_idx_order(&doc), ["1", "01", "4"]);
    }
}
