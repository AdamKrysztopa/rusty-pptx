//! `pptx/oxml/chart/shared.py` `CT_Title`: the rich text of a chart or axis title.

use super::oxml_chart::xpath_nodes;
use super::oxml_templates_generated as tmpl;
use crate::error::Result;
use crate::oxml::schema_generated::{ct_title, ct_tx};
use crate::shapes::detached;
use crate::xml::{Document, NodeId};

/// `CT_Title.new_title()`: a loose `c:title` holding `c:layout` and `c:overlay val="0"`.
pub fn new_title(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_TITLE)
}

/// `CT_Title.tx_rich`: `c:tx/c:rich`, `None` when absent.
pub fn title_tx_rich(doc: &Document, title: NodeId) -> Result<Option<NodeId>> {
    Ok(xpath_nodes(doc, title, "c:tx/c:rich")?.first().copied())
}

/// `CT_Title.get_or_add_tx_rich()`: `c:tx/c:rich`, both created when absent; a `c:strRef` in
/// the `c:tx` is removed.
pub fn title_get_or_add_tx_rich(doc: &mut Document, title: NodeId) -> Result<NodeId> {
    let tx = ct_title::get_or_add_tx(doc, title)?;
    ct_tx::_remove_strRef(doc, tx)?;
    ct_tx::get_or_add_rich(doc, tx)
}
