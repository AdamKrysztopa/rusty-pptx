//! `pptx/oxml/chart/marker.py` `CT_Marker`.

use super::oxml_dispatch::{attr_enum, attr_int};
use crate::error::Result;
use crate::oxml::EnumMember;
use crate::oxml::schema_generated::ct_marker;
use crate::py::PyInt;
use crate::xml::{Document, NodeId};

/// `CT_Marker.size_val`: `c:size/@val` (points), `None` without a `c:size`.
pub fn marker_size_val(doc: &Document, marker: NodeId) -> Result<Option<PyInt>> {
    match ct_marker::size(doc, marker)? {
        None => Ok(None),
        Some(s) => attr_int(doc, s, "val").map(Some),
    }
}

/// `CT_Marker.symbol_val`: `c:symbol/@val`, `None` without a `c:symbol`.
pub fn marker_symbol_val(doc: &Document, marker: NodeId) -> Result<Option<&'static EnumMember>> {
    match ct_marker::symbol(doc, marker)? {
        None => Ok(None),
        Some(s) => attr_enum(doc, s, "val").map(Some),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn golden() {
        crate::chart::oxml_dispatch::golden::run("marker");
    }

    fn parse(xml: &str) -> Document {
        let ns = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"";
        Document::parse(xml.replace("NS", ns).as_bytes()).unwrap()
    }

    #[test]
    fn size_and_symbol_read_the_children() {
        let doc = parse(r#"<c:marker NS><c:symbol val="circle"/><c:size val="7"/></c:marker>"#);
        assert_eq!(
            marker_size_val(&doc, doc.root())
                .unwrap()
                .unwrap()
                .digits_unchecked(),
            "7"
        );
        let m = marker_symbol_val(&doc, doc.root()).unwrap().unwrap();
        assert_eq!((m.name, m.value), ("CIRCLE", 8));
    }

    #[test]
    fn a_marker_without_children_has_neither() {
        let doc = parse("<c:marker NS/>");
        assert_eq!(marker_size_val(&doc, doc.root()).unwrap(), None);
        assert_eq!(marker_symbol_val(&doc, doc.root()).unwrap(), None);
    }

    #[test]
    fn a_size_without_val_is_an_invalid_xml_error() {
        let doc = parse("<c:marker NS><c:size/></c:marker>");
        let e = marker_size_val(&doc, doc.root()).unwrap_err();
        assert!(
            e.to_string()
                .starts_with("required 'val' attribute not present")
        );
    }
}
