//! The hand-written members of upstream's `pptx.oxml.dml` element classes and of the background
//! classes of `pptx.oxml.slide`. Every inner lookup goes through the engine's dynamic dispatch, as
//! upstream's `getattr` does, so a value that fails validation leaves the element where upstream
//! leaves it (an `a:lumMod` added and still without its `val`).

use crate::error::Result;
use crate::oxml::engine::{self, Arg};
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::BASEOXMLELEMENT;
use crate::shapes::{GRAD_FILL_TMPL, detached};
use crate::xml::{Document, NodeId};

const NSDECLS_A: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";
const NSDECLS_AP: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"";

fn call(doc: &mut Document, el: NodeId, member: &str, arg: Arg<'_>) -> Result<engine::Ret> {
    engine::call(doc, el, BASEOXMLELEMENT, member, arg)
}

/// `_BaseColorElement.add_lumMod` (`add_lumOff`): a newly added child whose `val` is then set.
pub fn add_lum(doc: &mut Document, el: NodeId, child: &str, value: &PyVal) -> Result<NodeId> {
    let lum = engine::node(call(doc, el, &format!("_add_{child}"), Arg::None)?)?;
    call(doc, lum, "val", Arg::Value(value))?;
    Ok(lum)
}

/// `_BaseColorElement.clear_lum`: removes both luminance children and returns the element.
pub fn clear_lum(doc: &mut Document, el: NodeId) -> Result<NodeId> {
    call(doc, el, "_remove_lumMod", Arg::None)?;
    call(doc, el, "_remove_lumOff", Arg::None)?;
    Ok(el)
}

/// `CT_GradientFillProperties.new_gradFill` and `CT_BackgroundProperties._new_gradFill`.
pub fn new_grad_fill(doc: &mut Document) -> Result<NodeId> {
    detached(doc, GRAD_FILL_TMPL)
}

/// The XML of `CT_GradientStopList.new_gsLst`: the default stops of the PowerPoint "White" template.
pub fn gs_lst_xml() -> String {
    format!(
        "<a:gsLst {NSDECLS_A}>\n\
         \x20 <a:gs pos=\"0\">\n\
         \x20   <a:schemeClr val=\"accent1\">\n\
         \x20     <a:tint val=\"100000\"/>\n\
         \x20     <a:shade val=\"100000\"/>\n\
         \x20     <a:satMod val=\"130000\"/>\n\
         \x20   </a:schemeClr>\n\
         \x20 </a:gs>\n\
         \x20 <a:gs pos=\"100000\">\n\
         \x20   <a:schemeClr val=\"accent1\">\n\
         \x20     <a:tint val=\"50000\"/>\n\
         \x20     <a:shade val=\"100000\"/>\n\
         \x20     <a:satMod val=\"350000\"/>\n\
         \x20   </a:schemeClr>\n\
         \x20 </a:gs>\n\
         </a:gsLst>\n"
    )
}

/// `CT_GradientStopList.new_gsLst` (and `CT_GradientFillProperties._new_gsLst`).
pub fn new_gs_lst(doc: &mut Document) -> Result<NodeId> {
    detached(doc, &gs_lst_xml())
}

/// `CT_PatternFillProperties._new_bgClr` (`_new_fgClr`): a colour holding `a:srgbClr` `val`.
pub fn new_pattern_color(doc: &mut Document, tag: &str, val: &str) -> Result<NodeId> {
    detached(
        doc,
        &format!("<a:{tag} {NSDECLS_A}>\n <a:srgbClr val=\"{val}\"/>\n</a:{tag}>\n"),
    )
}

/// `CT_Background.add_noFill_bgPr`: a new `p:bgPr` with no-fill properties, inserted in sequence.
pub fn add_no_fill_bg_pr(doc: &mut Document, bg: NodeId) -> Result<NodeId> {
    let bg_pr = detached(
        doc,
        &format!("<p:bgPr {NSDECLS_AP}>\n  <a:noFill/>\n  <a:effectLst/>\n</p:bgPr>"),
    )?;
    call(doc, bg, "_insert_bgPr", Arg::Child(bg_pr))?;
    Ok(bg_pr)
}

#[cfg(test)]
mod tests;
