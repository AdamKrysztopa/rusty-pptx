//! Chart formatting: the `c:spPr` of the element a `ChartFormat` wraps (`pptx/dml/chtfmt.py`).

use crate::error::Result;
use crate::oxml::engine;
use crate::oxml::schema_generated::BASEOXMLELEMENT;
use crate::xml::{Document, NodeId};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ChartFormat(pub NodeId);

impl ChartFormat {
    pub fn sp_pr_target(self, doc: &mut Document) -> Result<NodeId> {
        engine::get_or_add(doc, self.0, BASEOXMLELEMENT, "get_or_add_spPr")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"";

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

    fn target(xml: &str) -> (Document, String) {
        let mut doc = parse(xml);
        let node = ChartFormat(doc.root()).sp_pr_target(&mut doc).unwrap();
        assert_eq!(doc.name(node).unwrap().local().as_str(), "spPr");
        let first = text(&doc);
        let again = ChartFormat(doc.root()).sp_pr_target(&mut doc).unwrap();
        assert_eq!(again, node);
        assert_eq!(text(&doc), first);
        (doc, first)
    }

    #[test]
    fn chartformat_is_a_copy_of_its_node() {
        let doc = parse("<c:x NS/>");
        let a = ChartFormat(doc.root());
        let b = a;
        assert_eq!(a, b);
        assert_eq!(
            std::mem::size_of::<ChartFormat>(),
            std::mem::size_of::<NodeId>()
        );
    }

    #[test]
    fn sp_pr_target_position_ser() {
        let (_, got) = target(
            "<c:ser NS><c:idx val=\"0\"/><c:order val=\"0\"/><c:tx/><c:marker/><c:cat/><c:val/></c:ser>",
        );
        assert_eq!(
            got,
            "<c:ser><c:idx val=\"0\"/><c:order val=\"0\"/><c:tx/><c:spPr/><c:marker/><c:cat/><c:val/></c:ser>"
        );
    }

    #[test]
    fn sp_pr_target_position_dpt() {
        let (_, got) = target("<c:dPt NS><c:idx val=\"1\"/></c:dPt>");
        assert_eq!(got, "<c:dPt><c:idx val=\"1\"/><c:spPr/></c:dPt>");
    }

    #[test]
    fn sp_pr_target_position_marker() {
        let (_, got) =
            target("<c:marker NS><c:symbol val=\"circle\"/><c:size val=\"9\"/></c:marker>");
        assert_eq!(
            got,
            "<c:marker><c:symbol val=\"circle\"/><c:size val=\"9\"/><c:spPr/></c:marker>"
        );
    }

    #[test]
    fn sp_pr_target_position_val_ax() {
        let (_, got) = target(
            "<c:valAx NS><c:axId val=\"1\"/><c:scaling/><c:delete val=\"0\"/><c:axPos val=\"l\"/><c:tickLblPos val=\"nextTo\"/><c:crossAx val=\"2\"/><c:crosses val=\"autoZero\"/></c:valAx>",
        );
        assert!(got.contains("<c:tickLblPos val=\"nextTo\"/><c:spPr/><c:crossAx val=\"2\"/>"));
    }

    #[test]
    fn sp_pr_target_position_major_gridlines() {
        let (_, got) = target("<c:majorGridlines NS/>");
        assert_eq!(got, "<c:majorGridlines><c:spPr/></c:majorGridlines>");
    }

    #[test]
    fn sp_pr_target_position_title() {
        let (_, got) = target("<c:title NS><c:layout/><c:overlay val=\"0\"/></c:title>");
        assert_eq!(
            got,
            "<c:title><c:layout/><c:overlay val=\"0\"/><c:spPr/></c:title>"
        );
    }

    #[test]
    fn sp_pr_target_idempotent_with_existing() {
        let (_, got) = target(
            "<c:ser NS><c:idx val=\"0\"/><c:order val=\"0\"/><c:spPr><a:ln xmlns:a=\"urn:a\"/></c:spPr></c:ser>",
        );
        assert_eq!(got.matches("<c:spPr>").count(), 1);
    }

    #[test]
    fn a_parent_without_sp_pr_is_an_attribute_error() {
        let mut doc = parse("<c:plotArea NS><c:layout/></c:plotArea>");
        let e = ChartFormat(doc.root()).sp_pr_target(&mut doc).unwrap_err();
        assert!(
            e.to_string()
                .ends_with("object has no attribute 'get_or_add_spPr'")
        );
        assert_eq!(text(&doc), "<c:plotArea><c:layout/></c:plotArea>");
    }
}
