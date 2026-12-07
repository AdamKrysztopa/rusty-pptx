//! A chart or axis title (`c:title`); the methods are T28's.

use super::oxml_title::{title_get_or_add_tx_rich, title_tx_rich};
use crate::error::Result;
use crate::oxml::schema_generated::{ct_title, ct_tx};
use crate::xml::{Document, NodeId};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ChartTitle(pub NodeId);

/// `ChartTitle` (`chart.py:202-249`).
impl ChartTitle {
    pub fn has_text_frame(self, doc: &Document) -> Result<bool> {
        Ok(title_tx_rich(doc, self.0)?.is_some())
    }

    /// False removes the whole `c:tx`; true adds the missing rich text.
    pub fn set_has_text_frame(self, doc: &mut Document, on: bool) -> Result<()> {
        if on {
            self.text_frame_target(doc).map(drop)
        } else {
            self.remove_tx(doc)
        }
    }

    pub fn remove_tx(self, doc: &mut Document) -> Result<()> {
        ct_title::_remove_tx(doc, self.0)
    }

    /// The `c:rich` that `text_frame` wraps, added when missing.
    pub fn text_frame_target(self, doc: &mut Document) -> Result<NodeId> {
        title_get_or_add_tx_rich(doc, self.0)
    }

    /// The first step of [`ChartTitle::text_frame_target`], for a caller whose `c:tx` may carry
    /// methods of its own.
    pub fn tx_target(self, doc: &mut Document) -> Result<NodeId> {
        ct_title::get_or_add_tx(doc, self.0)
    }

    /// The rest of [`ChartTitle::text_frame_target`], on that `c:tx`.
    pub fn rich_target_in(doc: &mut Document, tx: NodeId) -> Result<NodeId> {
        ct_tx::_remove_strRef(doc, tx)?;
        ct_tx::get_or_add_rich(doc, tx)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" \
                      xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

    fn title(inner: &str) -> (Document, ChartTitle) {
        let xml = format!("<c:title {NS}>{inner}</c:title>");
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let title = ChartTitle(doc.root());
        (doc, title)
    }

    fn text(doc: &Document) -> String {
        let mut out = Vec::new();
        doc.serialize(&mut out);
        String::from_utf8(out).unwrap()
    }

    #[test]
    fn title_set_has_text_frame_false_removes_tx() {
        let (mut doc, title) = title("<c:tx><c:rich/></c:tx><c:layout/>");
        assert!(title.has_text_frame(&doc).unwrap());
        title.set_has_text_frame(&mut doc, false).unwrap();
        assert!(!title.has_text_frame(&doc).unwrap());
        assert!(text(&doc).contains("><c:layout/></c:title>"));
    }

    #[test]
    fn title_text_frame_target_first_child() {
        let (mut doc, title) = title("<c:layout/><c:overlay val=\"0\"/>");
        assert!(!title.has_text_frame(&doc).unwrap());
        let rich = title.text_frame_target(&mut doc).unwrap();
        assert_eq!(title.text_frame_target(&mut doc).unwrap(), rich);
        assert!(text(&doc).contains(
            "><c:tx><c:rich><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr/></a:pPr></a:p>\
             </c:rich></c:tx><c:layout/>"
        ));
    }

    #[test]
    fn a_str_ref_is_removed_before_the_rich_text_is_added() {
        let (mut doc, title) = title("<c:tx><c:strRef/></c:tx>");
        assert!(!title.has_text_frame(&doc).unwrap());
        let tx = title.tx_target(&mut doc).unwrap();
        let rich = ChartTitle::rich_target_in(&mut doc, tx).unwrap();
        assert_eq!(doc.children(tx).unwrap().collect::<Vec<_>>(), vec![rich]);
    }

    #[test]
    fn charttitle_is_a_copy_of_its_node() {
        let doc = Document::parse(b"<c:x xmlns:c=\"urn:c\"/>").unwrap();
        let a = ChartTitle(doc.root());
        let b = a;
        assert_eq!(a, b);
        assert_eq!(
            std::mem::size_of::<ChartTitle>(),
            std::mem::size_of::<NodeId>()
        );
    }
}
