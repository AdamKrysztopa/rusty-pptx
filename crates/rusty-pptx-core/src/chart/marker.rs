//! A series marker (`c:marker`) of a `c:ser` or a `c:dPt` (`pptx/chart/marker.py`).

use super::Arg;
use super::oxml_marker::{marker_size_val, marker_symbol_val};
use crate::error::Result;
use crate::oxml::EnumMember;
use crate::oxml::engine;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{BASEOXMLELEMENT, ct_marker, ct_marker_size, ct_marker_style};
use crate::oxml::simpletypes::SimpleType;
use crate::py::PyInt;
use crate::xml::{Document, NodeId};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Marker(pub NodeId);

impl Marker {
    fn marker(self, doc: &Document) -> Result<Option<NodeId>> {
        engine::get_child(doc, self.0, BASEOXMLELEMENT, "marker")
    }

    fn get_or_add_marker(self, doc: &mut Document) -> Result<NodeId> {
        engine::get_or_add(doc, self.0, BASEOXMLELEMENT, "get_or_add_marker")
    }

    pub fn size(self, doc: &Document) -> Result<Option<PyInt>> {
        match self.marker(doc)? {
            None => Ok(None),
            Some(marker) => marker_size_val(doc, marker),
        }
    }

    pub fn style(self, doc: &Document) -> Result<Option<&'static EnumMember>> {
        match self.marker(doc)? {
            None => Ok(None),
            Some(marker) => marker_symbol_val(doc, marker),
        }
    }

    /// Upstream's order: the marker is created and the old `c:size` removed before the value is
    /// validated, so a rejected value leaves an empty `c:size` behind.
    pub fn set_size(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let add = !matches!(value, PyVal::None);
        if let Some(size) = self.begin_size(doc, add)? {
            Self::finish_size(doc, size, value)?;
        }
        Ok(())
    }

    /// The first statements of `size = value`: `get_or_add_marker()`, `_remove_size()` and, when
    /// `add` (the value is not `None`), `_add_size()`. An adapter whose value conversion runs
    /// Python code does it after this step and before `finish_size`.
    pub fn begin_size(self, doc: &mut Document, add: bool) -> Result<Option<NodeId>> {
        let marker = self.get_or_add_marker(doc)?;
        ct_marker::_remove_size(doc, marker)?;
        if add {
            return ct_marker::_add_size(doc, marker, &[]).map(Some);
        }
        Ok(None)
    }

    /// The type and range checks of `ST_MarkerSize`, which upstream runs before it takes the
    /// text of the value: an adapter calls this first and only then asks a value that passed for
    /// its text.
    pub fn check_size(value: &Arg) -> Result<()> {
        SimpleType::MarkerSize.to_xml(value).map(|_| ())
    }

    pub fn finish_size(doc: &mut Document, size: NodeId, value: &Arg) -> Result<()> {
        ct_marker_size::set_val(doc, size, value)
    }

    pub fn set_style(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let add = !matches!(value, PyVal::None);
        if let Some(symbol) = self.begin_style(doc, add)? {
            Self::finish_style(doc, symbol, value)?;
        }
        Ok(())
    }

    /// The first statements of `style = value`: `get_or_add_marker()`, `_remove_symbol()` and,
    /// when `add` (the value is not `None`), `_add_symbol()`. An adapter whose value conversion
    /// runs Python code does it after this step and before `finish_style`.
    pub fn begin_style(self, doc: &mut Document, add: bool) -> Result<Option<NodeId>> {
        let marker = self.get_or_add_marker(doc)?;
        ct_marker::_remove_symbol(doc, marker)?;
        if add {
            return ct_marker::_add_symbol(doc, marker, &[]).map(Some);
        }
        Ok(None)
    }

    pub fn finish_style(doc: &mut Document, symbol: NodeId, value: &Arg) -> Result<()> {
        ct_marker_style::set_val(doc, symbol, value)
    }

    pub fn format_target(self, doc: &mut Document) -> Result<NodeId> {
        self.get_or_add_marker(doc)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::error::Error;
    use crate::oxml::pyval::PyVal;

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"";
    const SER: &str = "<c:ser NS><c:idx val=\"0\"/><c:order val=\"0\"/><c:tx/><c:cat/><c:val/><c:smooth val=\"0\"/></c:ser>";

    fn parse(xml: &str) -> Document {
        Document::parse(xml.replace("NS", NS).as_bytes()).unwrap()
    }

    fn text(doc: &Document) -> String {
        let mut out = Vec::new();
        doc.serialize(&mut out);
        let all = String::from_utf8(out)
            .unwrap()
            .replace(&format!(" {NS}"), "");
        all.split_once('\n')
            .map_or(all.clone(), |(_, rest)| rest.to_string())
    }

    fn int(v: i128) -> PyVal {
        PyVal::Int(PyInt::Small(v))
    }

    fn message(e: Error) -> String {
        e.to_string()
    }

    #[test]
    fn marker_is_a_copy_of_its_node() {
        let doc = parse("<c:x NS/>");
        let a = Marker(doc.root());
        let b = a;
        assert_eq!(a, b);
        assert_eq!(std::mem::size_of::<Marker>(), std::mem::size_of::<NodeId>());
    }

    #[test]
    fn size_absent_marker() {
        let doc = parse(SER);
        let before = text(&doc);
        assert_eq!(Marker(doc.root()).size(&doc).unwrap(), None);
        assert!(Marker(doc.root()).style(&doc).unwrap().is_none());
        assert_eq!(text(&doc), before);
    }

    #[test]
    fn size_reads_lexical() {
        let doc = parse(
            "<c:ser NS><c:marker><c:symbol val=\"circle\"/><c:size val=\" 7 \"/></c:marker></c:ser>",
        );
        let m = Marker(doc.root());
        assert_eq!(m.size(&doc).unwrap().unwrap().digits_unchecked(), "7");
        assert_eq!(m.style(&doc).unwrap().unwrap().name, "CIRCLE");
    }

    #[test]
    fn size_without_val_is_invalid_xml() {
        let doc = parse("<c:ser NS><c:marker><c:size/></c:marker></c:ser>");
        let e = Marker(doc.root()).size(&doc).unwrap_err();
        assert!(message(e).starts_with("required 'val' attribute not present"));
    }

    #[test]
    fn set_size_writes_and_replaces() {
        let mut doc = parse(SER);
        let m = Marker(doc.root());
        m.set_size(&mut doc, &int(9)).unwrap();
        assert!(text(&doc).contains("<c:tx/><c:marker><c:size val=\"9\"/></c:marker><c:cat/>"));
        m.set_size(&mut doc, &int(72)).unwrap();
        assert!(text(&doc).contains("<c:marker><c:size val=\"72\"/></c:marker>"));
    }

    #[test]
    fn set_size_none_keeps_marker() {
        let mut doc = parse("<c:ser NS><c:marker><c:size val=\"5\"/></c:marker></c:ser>");
        Marker(doc.root()).set_size(&mut doc, &PyVal::None).unwrap();
        assert_eq!(text(&doc), "<c:ser><c:marker/></c:ser>");
        let mut bare = parse(SER);
        Marker(bare.root())
            .set_size(&mut bare, &PyVal::None)
            .unwrap();
        assert!(text(&bare).contains("<c:tx/><c:marker/><c:cat/>"));
    }

    #[test]
    fn set_size_rejected_leaves_empty_size() {
        let mut doc = parse("<c:ser NS><c:marker><c:size val=\"5\"/></c:marker></c:ser>");
        let m = Marker(doc.root());
        let e = m.set_size(&mut doc, &int(1)).unwrap_err();
        assert_eq!(
            message(e),
            "value must be in range 2 to 72 inclusive, got 1"
        );
        assert_eq!(text(&doc), "<c:ser><c:marker><c:size/></c:marker></c:ser>");
        assert!(message(m.size(&doc).unwrap_err()).starts_with("required 'val' attribute"));
    }

    #[test]
    fn set_size_rejects_a_float() {
        let mut doc = parse(SER);
        let e = Marker(doc.root())
            .set_size(&mut doc, &PyVal::Float(2.0))
            .unwrap_err();
        assert_eq!(
            message(e),
            "value must be an integral type, got <class 'float'>"
        );
        assert!(text(&doc).contains("<c:marker><c:size/></c:marker>"));
    }

    #[test]
    fn set_size_order_symbol_size_sppr() {
        let mut doc = parse("<c:ser NS><c:marker><c:spPr/></c:marker></c:ser>");
        let m = Marker(doc.root());
        m.set_size(&mut doc, &int(9)).unwrap();
        m.set_style(&mut doc, &int(1)).unwrap();
        m.set_size(&mut doc, &int(5)).unwrap();
        assert_eq!(
            text(&doc),
            "<c:ser><c:marker><c:symbol val=\"square\"/><c:size val=\"5\"/><c:spPr/></c:marker></c:ser>"
        );
    }

    #[test]
    fn begin_style_leaves_an_empty_symbol_until_finished() {
        let mut doc = parse("<c:ser NS><c:marker><c:symbol val=\"dash\"/></c:marker></c:ser>");
        let m = Marker(doc.root());
        let symbol = m.begin_style(&mut doc, true).unwrap().unwrap();
        assert_eq!(
            text(&doc),
            "<c:ser><c:marker><c:symbol/></c:marker></c:ser>"
        );
        Marker::finish_style(&mut doc, symbol, &int(1)).unwrap();
        assert_eq!(
            text(&doc),
            "<c:ser><c:marker><c:symbol val=\"square\"/></c:marker></c:ser>"
        );
        assert!(m.begin_style(&mut doc, false).unwrap().is_none());
        assert_eq!(text(&doc), "<c:ser><c:marker/></c:ser>");
    }

    #[test]
    fn begin_size_leaves_an_empty_size_until_finished() {
        let mut doc = parse("<c:ser NS><c:marker><c:size val=\"5\"/></c:marker></c:ser>");
        let m = Marker(doc.root());
        let size = m.begin_size(&mut doc, true).unwrap().unwrap();
        assert_eq!(text(&doc), "<c:ser><c:marker><c:size/></c:marker></c:ser>");
        Marker::finish_size(&mut doc, size, &int(8)).unwrap();
        assert_eq!(
            text(&doc),
            "<c:ser><c:marker><c:size val=\"8\"/></c:marker></c:ser>"
        );
        assert!(m.begin_size(&mut doc, false).unwrap().is_none());
        assert_eq!(text(&doc), "<c:ser><c:marker/></c:ser>");
    }

    #[test]
    fn check_size_runs_the_type_and_range_checks() {
        assert!(Marker::check_size(&int(72)).is_ok());
        assert_eq!(
            message(Marker::check_size(&int(73)).unwrap_err()),
            "value must be in range 2 to 72 inclusive, got 73"
        );
        assert_eq!(
            message(Marker::check_size(&PyVal::Float(2.0)).unwrap_err()),
            "value must be an integral type, got <class 'float'>"
        );
    }

    #[test]
    fn style_unknown_text_message() {
        let doc = parse("<c:ser NS><c:marker><c:symbol val=\"bogus\"/></c:marker></c:ser>");
        let e = Marker(doc.root()).style(&doc).unwrap_err();
        assert_eq!(message(e), "XL_MARKER_STYLE has no XML mapping for 'bogus'");
    }

    #[test]
    fn set_style_rejected_leaves_empty_symbol() {
        let mut doc = parse(
            "<c:ser NS><c:marker><c:symbol val=\"dash\"/><c:size val=\"9\"/></c:marker></c:ser>",
        );
        let m = Marker(doc.root());
        let e = m
            .set_style(&mut doc, &PyVal::Str("circle".into()))
            .unwrap_err();
        assert_eq!(message(e), "'circle' is not a valid XL_MARKER_STYLE");
        assert_eq!(
            text(&doc),
            "<c:ser><c:marker><c:symbol/><c:size val=\"9\"/></c:marker></c:ser>"
        );
    }

    #[test]
    fn set_style_none_removes_symbol() {
        let mut doc = parse(
            "<c:ser NS><c:marker><c:symbol val=\"dash\"/><c:size val=\"9\"/></c:marker></c:ser>",
        );
        Marker(doc.root())
            .set_style(&mut doc, &PyVal::None)
            .unwrap();
        assert_eq!(
            text(&doc),
            "<c:ser><c:marker><c:size val=\"9\"/></c:marker></c:ser>"
        );
    }

    #[test]
    fn format_target_position_in_ser() {
        let mut doc = parse(
            "<c:ser NS><c:idx val=\"0\"/><c:order val=\"0\"/><c:tx/><c:spPr/><c:invertIfNegative val=\"0\"/><c:dPt/><c:cat/></c:ser>",
        );
        let node = Marker(doc.root()).format_target(&mut doc).unwrap();
        assert_eq!(doc.name(node).unwrap().local().as_str(), "marker");
        assert!(text(&doc).contains("<c:invertIfNegative val=\"0\"/><c:marker/><c:dPt/><c:cat/>"));
        let again = Marker(doc.root()).format_target(&mut doc).unwrap();
        assert_eq!(again, node);
    }

    #[test]
    fn format_target_position_in_dpt() {
        let mut doc =
            parse("<c:dPt NS><c:idx val=\"1\"/><c:invertIfNegative val=\"0\"/><c:spPr/></c:dPt>");
        Marker(doc.root()).format_target(&mut doc).unwrap();
        assert_eq!(
            text(&doc),
            "<c:dPt><c:idx val=\"1\"/><c:invertIfNegative val=\"0\"/><c:marker/><c:spPr/></c:dPt>"
        );
    }

    #[test]
    fn a_parent_without_a_marker_member_is_an_attribute_error() {
        let mut doc = parse("<c:plotArea NS><c:layout/></c:plotArea>");
        let e = Marker(doc.root()).format_target(&mut doc).unwrap_err();
        assert!(message(e).ends_with("object has no attribute 'get_or_add_marker'"));
        assert_eq!(text(&doc), "<c:plotArea><c:layout/></c:plotArea>");
    }
}
