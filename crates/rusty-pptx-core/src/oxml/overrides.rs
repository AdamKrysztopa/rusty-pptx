//! Members upstream writes by hand on element classes. The list of them is not kept here: it
//! is generated from `contracts/oxml.json` into `schema_generated::CLASSES[..].hand` (with the
//! owning task in `.hand_owners`). The engine sends a call here whenever
//! dispatch reaches one, so a hand-written `_new_x` replaces the generated one inside
//! generated `_add_x` and `get_or_add_x` exactly as `getattr` does upstream.
//!
//! An unported member answers `None`, which the engine reports as `NotImplementedError`
//! naming its owner.

use super::CLASSES;
use super::engine::{Arg, Ret};
use super::pyval::PyVal;
use crate::dml;
use crate::error::{Error, Result};
use crate::shapes;
use crate::table;
use crate::text;
use crate::xml::{Document, NodeId};

fn name_of(class: usize) -> &'static str {
    CLASSES[class].name
}

fn val(r: Result<PyVal>) -> Option<Result<Ret>> {
    Some(r.map(Ret::Val))
}

fn maybe(r: Result<Option<NodeId>>) -> Option<Result<Ret>> {
    Some(r.map(Ret::MaybeNode))
}

fn node(r: Result<NodeId>) -> Option<Result<Ret>> {
    Some(r.map(Ret::Node))
}

fn boolean(r: Result<bool>) -> Option<Result<Ret>> {
    val(r.map(PyVal::Bool))
}

/// A member that takes no argument and changes nothing.
pub fn call_ref(doc: &Document, el: NodeId, class: usize, member: &str) -> Option<Result<Ret>> {
    match (name_of(class), member) {
        ("BaseShapeElement", "x" | "y" | "cx" | "cy") => {
            val(shapes::get_xfrm_attr(doc, el, member))
        }
        ("BaseShapeElement", "flipH" | "flipV") => val(shapes::flip(doc, el, member)),
        ("BaseShapeElement", "rot") => val(shapes::rot(doc, el)),
        ("BaseShapeElement", "xfrm") => maybe(shapes::base_xfrm(doc, el)),
        ("BaseShapeElement", "_nvXxPr") => node(shapes::nv_xx_pr(doc, el)),
        ("BaseShapeElement", "shape_id") => val(shapes::shape_id(doc, el)),
        ("BaseShapeElement", "shape_name") => val(shapes::shape_name(doc, el)),
        ("BaseShapeElement", "txBody") => maybe(shapes::tx_body(doc, el)),
        ("BaseShapeElement", "ph") => maybe(crate::slide::ph_element(doc, el)),
        ("BaseShapeElement", "has_ph_elm") => {
            boolean(crate::slide::ph_element(doc, el).map(|p| p.is_some()))
        }
        ("BaseShapeElement", "ph_idx") => val(shapes::ph_attr(doc, el, "idx")),
        ("BaseShapeElement", "ph_orient") => val(shapes::ph_attr(doc, el, "orient")),
        ("BaseShapeElement", "ph_sz") => val(shapes::ph_attr(doc, el, "sz")),
        ("BaseShapeElement", "ph_type") => val(shapes::ph_attr(doc, el, "type")),
        ("CT_Shape", "prstGeom") => maybe(shapes::prst_geom(doc, el)),
        ("CT_Shape", "prst") => val(shapes::prst(doc, el)),
        ("CT_Shape", "has_custom_geometry") => boolean(shapes::has_custom_geometry(doc, el)),
        ("CT_Shape", "is_autoshape") => boolean(shapes::is_autoshape(doc, el)),
        ("CT_Shape", "is_textbox") => boolean(shapes::is_textbox(doc, el)),
        ("CT_Shape", "ln") => maybe(shapes::ln(doc, el)),
        ("CT_Picture", "blip_rId") => val(shapes::picture::blip_r_id(doc, el)),
        ("CT_Picture", "srcRect_l" | "srcRect_t" | "srcRect_r" | "srcRect_b") => val(
            shapes::picture::src_rect_value(doc, el, &member["srcRect_".len()..]),
        ),
        ("CT_Picture", "ln") => maybe(shapes::picture::ln(doc, el)),
        ("CT_GroupShape", "xfrm") => maybe(shapes::group_xfrm(doc, el)),
        ("CT_GroupShape", "max_shape_id") => {
            Some(shapes::max_shape_id(doc, el).map(|i| Ret::Val(PyVal::Int(i))))
        }
        ("CT_GroupShape", "_next_shape_id") => val(shapes::next_shape_id(doc, el).map(PyVal::int)),
        ("CT_GroupShape", "_child_extents") => {
            Some(shapes::child_extents(doc, el).map(|e| Ret::Val(PyVal::Tuple(e.to_vec()))))
        }
        ("CT_Transform2D", "x" | "y") => val(shapes::transform_pos(doc, el, member)),
        ("CT_Transform2D", "cx" | "cy") => val(shapes::transform_size(doc, el, member)),
        ("CT_ShapeProperties", "x" | "y" | "cx" | "cy") => {
            val(shapes::shape_properties_attr(doc, el, member))
        }
        ("CT_PresetGeometry2D", "gd_lst") => Some(shapes::gd_lst(doc, el).map(Ret::Nodes)),
        ("CT_LineProperties", "eg_fillProperties") => maybe(shapes::line_fill_properties(doc, el)),
        ("CT_LineProperties", "prstDash_val") => val(shapes::prst_dash_val(doc, el)),
        ("CT_RegularTextRun", "text") => val(text::run_text(doc, el).map(PyVal::Str)),
        ("CT_TextField", "text") => val(text::field_text(doc, el).map(PyVal::Str)),
        ("CT_TextLineBreak", "text") => val(Ok(PyVal::Str("\u{b}".to_owned()))),
        ("CT_TextParagraph", "text") => val(text::paragraph_text(doc, el).map(PyVal::Str)),
        ("CT_TextParagraph", "content_children") => {
            Some(text::content_children(doc, el).map(Ret::Nodes))
        }
        ("CT_TextBody", "is_empty") => boolean(text::is_empty(doc, el)),
        ("CT_Table", "bandCol" | "bandRow" | "firstCol" | "firstRow" | "lastCol" | "lastRow") => {
            val(table::tbl_boolean(doc, el, member))
        }
        ("CT_TableCell", "anchor") => val(table::tc_anchor(doc, el)),
        ("CT_TableCell", "is_merge_origin") => boolean(table::tc_is_merge_origin(doc, el)),
        ("CT_TableCell", "is_spanned") => boolean(table::tc_is_spanned(doc, el)),
        ("CT_TableCell", "marT" | "marB") => val(table::tc_margin(doc, el, member, 45720)),
        ("CT_TableCell", "marL" | "marR") => val(table::tc_margin(doc, el, member, 91440)),
        ("CT_TableCell", "col_idx") => val(table::tc_col_idx(doc, el)),
        ("CT_TableCell", "row_idx") => val(table::tc_row_idx(doc, el)),
        ("CT_TableCell", "tbl") => node(table::tc_tbl(doc, el)),
        ("CT_TableCell", "text") => val(table::tc_text(doc, el).map(PyVal::Str)),
        ("CT_TableRow", "row_idx") => val(table::tr_row_idx(doc, el)),
        ("CT_GraphicalObject", "chart") => maybe(table::graphic_chart(doc, el)),
        ("CT_GraphicalObjectData", "_oleObj") => maybe(table::ole_obj(doc, el)),
        ("CT_GraphicalObjectData", "blob_rId") => val(table::ole_member(doc, el, "rId")),
        ("CT_GraphicalObjectData", "progId") => val(table::ole_member(doc, el, "progId")),
        ("CT_GraphicalObjectData", "showAsIcon") => val(table::ole_member(doc, el, "showAsIcon")),
        ("CT_GraphicalObjectData", "is_embedded_ole_obj") => {
            val(table::ole_member(doc, el, "is_embedded"))
        }
        ("CT_GraphicalObjectFrame", "chart") => maybe(table::frame_chart(doc, el)),
        ("CT_GraphicalObjectFrame", "chart_rId") => val(table::frame_chart_r_id(doc, el)),
        ("CT_GraphicalObjectFrame", "graphicData") => node(table::frame_graphic_data(doc, el)),
        ("CT_GraphicalObjectFrame", "graphicData_uri") => {
            val(table::frame_graphic_data_uri(doc, el))
        }
        ("CT_GraphicalObjectFrame", "has_oleobj") => boolean(table::frame_has_oleobj(doc, el)),
        ("CT_GraphicalObjectFrame", "is_embedded_ole_obj") => {
            val(table::frame_is_embedded_ole_obj(doc, el))
        }
        ("CT_OleObject", "is_embedded") => boolean(table::ole_is_embedded(doc, el)),
        ("CT_TextParagraphProperties", "line_spacing") => val(text::line_spacing(doc, el)),
        ("CT_TextParagraphProperties", "space_after" | "space_before") => {
            val(text::space(doc, el, member))
        }
        _ => crate::chart::oxml_dispatch::call_ref(doc, el, class, member),
    }
}

/// Any member: `Arg::None` is a call without arguments (or a read of a property), `Arg::Value` an
/// assignment to a property.
pub fn call(
    doc: &mut Document,
    el: NodeId,
    class: usize,
    member: &str,
    arg: Arg<'_>,
) -> Option<Result<Ret>> {
    if let Arg::Value(v) = arg
        && let Some(done) = set(doc, el, class, member, v)
    {
        return Some(done);
    }
    match (name_of(class), member) {
        ("_BaseColorElement", "add_lumMod" | "add_lumOff") => {
            let Arg::Value(v) = arg else {
                return None;
            };
            node(dml::add_lum(doc, el, &member["add_".len()..], v))
        }
        ("_BaseColorElement", "clear_lum") => node(dml::clear_lum(doc, el)),
        ("CT_GradientFillProperties", "new_gradFill") => node(dml::new_grad_fill(doc)),
        ("CT_GradientFillProperties", "_new_gsLst") | ("CT_GradientStopList", "new_gsLst") => {
            node(dml::new_gs_lst(doc))
        }
        ("CT_PatternFillProperties", "_new_bgClr") => {
            node(dml::new_pattern_color(doc, "bgClr", "FFFFFF"))
        }
        ("CT_PatternFillProperties", "_new_fgClr") => {
            node(dml::new_pattern_color(doc, "fgClr", "000000"))
        }
        ("CT_BackgroundProperties", "_new_gradFill") => node(dml::new_grad_fill(doc)),
        ("CT_Background", "add_noFill_bgPr") => node(dml::add_no_fill_bg_pr(doc, el)),
        ("BaseShapeElement", "get_or_add_xfrm") => node(shapes::base_get_or_add_xfrm(doc, el)),
        ("CT_GraphicalObjectFrame", "get_or_add_xfrm") => {
            node(shapes::graphic_frame_get_or_add_xfrm(doc, el))
        }
        ("CT_Shape", "get_or_add_ln") => node(shapes::get_or_add_ln(doc, el)),
        ("CT_Picture", "get_or_add_ln") => node(shapes::picture::get_or_add_ln(doc, el)),
        ("CT_Shape", "_new_txBody") => node(shapes::new_tx_body(doc)),
        ("CT_GroupShape", "get_or_add_xfrm") => node(shapes::group_get_or_add_xfrm(doc, el)),
        ("CT_GroupShape", "chOff" | "chExt") => node(shapes::group_child_xfrm(doc, el, member)),
        ("CT_GroupShape", "recalculate_extents") => {
            Some(shapes::recalculate_extents(doc, el).map(|()| Ret::Unit))
        }
        ("CT_Transform2D", "_new_off") => node(shapes::new_off(doc)),
        ("CT_Transform2D", "_new_ext") => node(shapes::new_ext(doc)),
        ("CT_ShapeProperties", "_new_gradFill") => node(shapes::new_grad_fill(doc)),
        ("CT_TextCharacterProperties", "_new_gradFill") => node(text::new_grad_fill(doc)),
        ("CT_TextParagraph", "_new_r") => node(text::new_r(doc)),
        ("CT_TextParagraph", "add_br") => node(text::add_br(doc, el)),
        ("CT_TextBody", "clear_content") => Some(text::clear_content(doc, el).map(|()| Ret::Unit)),
        ("CT_TextBody", "unclear_content") => {
            Some(text::unclear_content(doc, el).map(|()| Ret::Unit))
        }
        ("CT_TextBody", "defRPr") => node(text::def_rpr(doc, el)),
        ("CT_TableCell", "_new_txBody") => node(table::new_tc_tx_body(doc)),
        ("CT_TableCellProperties", "_new_gradFill") => node(dml::new_grad_fill(doc)),
        ("CT_TableRow", "_new_tc") => node(table::new_tc(doc)),
        ("CT_TableRow", "add_tc") => node(table::add_tc(doc, el)),
        ("CT_Table", "add_tr") => {
            let Arg::Value(v) = arg else {
                return None;
            };
            node(table::add_tr(doc, el, v))
        }
        ("CT_TableGrid", "add_gridCol") => {
            let Arg::Value(v) = arg else {
                return None;
            };
            node(table::add_grid_col(doc, el, v))
        }
        ("CT_TextSpacing", "set_spcPts" | "set_spcPct") => {
            let Arg::Value(v) = arg else {
                return None;
            };
            let done = if member == "set_spcPts" {
                text::set_spc_pts(doc, el, v)
            } else {
                text::set_spc_pct(doc, el, v)
            };
            Some(done.map(|()| Ret::Unit))
        }
        _ => match crate::chart::oxml_dispatch::call(doc, el, class, member, arg) {
            Some(done) => Some(done),
            None if matches!(arg, Arg::None) => call_ref(doc, el, class, member),
            None => None,
        },
    }
}

pub(super) fn set(
    doc: &mut Document,
    el: NodeId,
    class: usize,
    member: &str,
    v: &PyVal,
) -> Option<Result<Ret>> {
    let done = |r: Result<()>| Some(r.map(|()| Ret::Unit));
    match (name_of(class), member) {
        ("BaseShapeElement", "x" | "y" | "cx" | "cy" | "flipH" | "flipV") => {
            done(shapes::set_xfrm_attr(doc, el, member, v))
        }
        ("BaseShapeElement", "rot") => done(shapes::set_rot(doc, el, v)),
        ("CT_Transform2D", "x" | "y") => done(shapes::set_transform_pos(doc, el, member, v)),
        ("CT_Transform2D", "cx" | "cy") => done(shapes::set_transform_size(doc, el, member, v)),
        ("CT_LineProperties", "prstDash_val") => done(shapes::set_prst_dash_val(doc, el, v)),
        ("CT_RegularTextRun", "text") => done(text::set_run_text(doc, el, v)),
        ("CT_TextParagraphProperties", "space_after" | "space_before") => {
            done(text::set_space(doc, el, member, v))
        }
        ("CT_Table", "bandCol" | "bandRow" | "firstCol" | "firstRow" | "lastCol" | "lastRow") => {
            done(table::set_tbl_boolean(doc, el, member, v))
        }
        ("CT_TableCell", "anchor") => done(table::set_tc_anchor(doc, el, v)),
        ("CT_TableCell", "marL" | "marR" | "marT" | "marB") => {
            done(table::set_tc_margin(doc, el, member, v))
        }
        ("CT_Picture", "srcRect_l" | "srcRect_t" | "srcRect_r" | "srcRect_b") => done(
            shapes::picture::set_src_rect(doc, el, &member["srcRect_".len()..], v),
        ),
        _ => crate::chart::oxml_dispatch::set(doc, el, class, member, v),
    }
}

#[allow(dead_code)]
fn unsupported(member: &str) -> Error {
    Error::Attribute(member.to_owned())
}
