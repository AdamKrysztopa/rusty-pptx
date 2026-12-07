//! `pptx.oxml.shapes.picture.CT_Picture`: the element templates, the cropping a placeholder
//! picture needs and the `a:srcRect` side accessors. Inner lookups go through the engine, as
//! upstream's `getattr` does.

use super::{get_or_add, maybe_node, set, val};
use crate::error::Result;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{ct_blip, ct_blip_fill_properties, ct_picture};
use crate::xml::{Document, NodeId};

/// `CT_Picture._pic_ph_tmpl()`, filled with `%` as (id, name, desc, rId).
pub const PIC_PH_TMPL: &str = "<p:pic xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">\n  <p:nvPicPr>\n    <p:cNvPr id=\"%d\" name=\"%s\" descr=\"%s\"/>\n    <p:cNvPicPr>\n      <a:picLocks noGrp=\"1\" noChangeAspect=\"1\"/>\n    </p:cNvPicPr>\n    <p:nvPr/>\n  </p:nvPicPr>\n  <p:blipFill>\n    <a:blip r:embed=\"%s\"/>\n    <a:stretch>\n      <a:fillRect/>\n    </a:stretch>\n  </p:blipFill>\n  <p:spPr/>\n</p:pic>";

/// `CT_Picture._pic_tmpl()`, filled with `%` as (id, name, escaped desc, rId, x, y, cx, cy).
pub const PIC_TMPL: &str = "<p:pic xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">\n  <p:nvPicPr>\n    <p:cNvPr id=\"%d\" name=\"%s\" descr=\"%s\"/>\n    <p:cNvPicPr>\n      <a:picLocks noChangeAspect=\"1\"/>\n    </p:cNvPicPr>\n    <p:nvPr/>\n  </p:nvPicPr>\n  <p:blipFill>\n    <a:blip r:embed=\"%s\"/>\n    <a:stretch>\n      <a:fillRect/>\n    </a:stretch>\n  </p:blipFill>\n  <p:spPr>\n    <a:xfrm>\n      <a:off x=\"%d\" y=\"%d\"/>\n      <a:ext cx=\"%d\" cy=\"%d\"/>\n    </a:xfrm>\n    <a:prstGeom prst=\"rect\">\n      <a:avLst/>\n    </a:prstGeom>\n  </p:spPr>\n</p:pic>";

/// `CT_Picture._pic_video_tmpl()`, filled with `%` as (id, name, video rId, media rId, poster
/// rId, x, y, cx, cy).
pub const PIC_VIDEO_TMPL: &str = "<p:pic xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">\n  <p:nvPicPr>\n    <p:cNvPr id=\"%d\" name=\"%s\">\n      <a:hlinkClick r:id=\"\" action=\"ppaction://media\"/>\n    </p:cNvPr>\n    <p:cNvPicPr>\n      <a:picLocks noChangeAspect=\"1\"/>\n    </p:cNvPicPr>\n    <p:nvPr>\n      <a:videoFile r:link=\"%s\"/>\n      <p:extLst>\n        <p:ext uri=\"{DAA4B4D4-6D71-4841-9C94-3DE7FCFB9230}\">\n          <p14:media xmlns:p14=\"http://schemas.microsoft.com/office/powerpoint/2010/main\" r:embed=\"%s\"/>\n        </p:ext>\n      </p:extLst>\n    </p:nvPr>\n  </p:nvPicPr>\n  <p:blipFill>\n    <a:blip r:embed=\"%s\"/>\n    <a:stretch>\n      <a:fillRect/>\n    </a:stretch>\n  </p:blipFill>\n  <p:spPr>\n    <a:xfrm>\n      <a:off x=\"%d\" y=\"%d\"/>\n      <a:ext cx=\"%d\" cy=\"%d\"/>\n    </a:xfrm>\n    <a:prstGeom prst=\"rect\">\n      <a:avLst/>\n    </a:prstGeom>\n  </p:spPr>\n</p:pic>";

/// `CT_Picture._fill_cropping` after the two aspect ratios are computed: the (left, top, right,
/// bottom) fractions that make an image of ratio `ar_image` fill a view of ratio `ar_view`.
///
/// `None` when the division python-pptx makes has a zero divisor, where Python raises
/// `ZeroDivisionError` and IEEE division would answer an infinity.
pub fn fill_cropping(ar_view: f64, ar_image: f64) -> Option<[f64; 4]> {
    if ar_view < ar_image {
        if ar_image == 0.0 {
            return None;
        }
        let crop = (1.0 - (ar_view / ar_image)) / 2.0;
        return Some([crop, 0.0, crop, 0.0]);
    }
    if ar_view > ar_image {
        if ar_view == 0.0 {
            return None;
        }
        let crop = (1.0 - (ar_image / ar_view)) / 2.0;
        return Some([0.0, crop, 0.0, crop]);
    }
    Some([0.0, 0.0, 0.0, 0.0])
}

/// `CT_Picture.blip_rId`: `p:blipFill/a:blip/@r:embed`, `None` when not present.
pub fn blip_r_id(doc: &Document, pic: NodeId) -> Result<PyVal> {
    let blip_fill = ct_picture::blipFill(doc, pic)?;
    let Some(blip) = ct_blip_fill_properties::blip(doc, blip_fill)? else {
        return Ok(PyVal::None);
    };
    ct_blip::rEmbed(doc, blip)
}

/// `CT_Picture._srcRect_x(side)`: `p:blipFill/a:srcRect/@<side>`, 0.0 when there is no `a:srcRect`.
pub fn src_rect_value(doc: &Document, pic: NodeId, side: &str) -> Result<PyVal> {
    let blip_fill = ct_picture::blipFill(doc, pic)?;
    match ct_blip_fill_properties::srcRect(doc, blip_fill)? {
        None => Ok(PyVal::Float(0.0)),
        Some(src_rect) => val(doc, src_rect, side),
    }
}

/// `CT_Picture.srcRect_<side> = value`: `self.blipFill.get_or_add_srcRect().<side> = value`.
pub fn set_src_rect(doc: &mut Document, pic: NodeId, side: &str, value: &PyVal) -> Result<()> {
    let blip_fill = ct_picture::blipFill(doc, pic)?;
    let src_rect = ct_blip_fill_properties::get_or_add_srcRect(doc, blip_fill)?;
    set(doc, src_rect, side, value)
}

/// `CT_Picture.ln`: `self.spPr.ln`.
pub fn ln(doc: &Document, pic: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, ct_picture::spPr(doc, pic)?, "ln")
}

/// `CT_Picture.get_or_add_ln()`: `self.spPr.get_or_add_ln()`.
pub fn get_or_add_ln(doc: &mut Document, pic: NodeId) -> Result<NodeId> {
    let sp_pr = ct_picture::spPr(doc, pic)?;
    get_or_add(doc, sp_pr, "get_or_add_ln")
}

#[cfg(test)]
mod tests;
