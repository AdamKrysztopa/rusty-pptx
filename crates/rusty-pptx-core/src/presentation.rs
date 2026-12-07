//! `pptx.presentation.Presentation` and `pptx.api`: slide size on the presentation element and
//! the content types `Presentation()` accepts as a main part.

use crate::error::Result;
use crate::opc::constants::ct;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{ct_presentation, ct_slide_size};
use crate::xml::{Document, NodeId, QName};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Dim {
    Width,
    Height,
}

impl Dim {
    fn attr(self) -> &'static str {
        match self {
            Dim::Width => "cx",
            Dim::Height => "cy",
        }
    }
}

/// `sldSz.cx` or `sldSz.cy`; `None` when the presentation has no `p:sldSz`.
pub fn slide_size(doc: &Document, prs: NodeId, dim: Dim) -> Result<Option<PyVal>> {
    let Some(sld_sz) = ct_presentation::sldSz(doc, prs)? else {
        return Ok(None);
    };
    match dim {
        Dim::Width => ct_slide_size::cx(doc, sld_sz),
        Dim::Height => ct_slide_size::cy(doc, sld_sz),
    }
    .map(Some)
}

/// `get_or_add_sldSz()`, the first step of both setters.
pub fn add_slide_size(doc: &mut Document, prs: NodeId) -> Result<NodeId> {
    ct_presentation::get_or_add_sldSz(doc, prs)
}

/// `sldSz.cx = value` once the value is validated: `text` is `str(value)`.
pub fn set_slide_size_text(doc: &mut Document, sld_sz: NodeId, dim: Dim, text: &str) -> Result<()> {
    doc.set_attr(sld_sz, QName::from_parts(None, dim.attr()), text)
}

/// `pptx.api._is_pptx_package`: the two main content types `Presentation()` opens.
pub fn is_pptx_main(content_type: &str) -> bool {
    content_type == ct::PML_PRESENTATION_MAIN || content_type == ct::PML_PRES_MACRO_MAIN
}

#[cfg(test)]
mod tests;
