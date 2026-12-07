//! The shape elements' hand-written members of upstream's `pptx.oxml.shapes`: `BaseShapeElement`,
//! `CT_GroupShape`, `CT_Shape`, `CT_ShapeProperties`, `CT_Transform2D`, `CT_PresetGeometry2D` and
//! `CT_LineProperties`. Every inner lookup goes through the engine's dynamic dispatch, as upstream's
//! `getattr` does, so a class with its own override (a group's `xfrm`, a graphic frame's) is honoured.

use crate::error::{Error, Result};
use crate::oxml::engine::{self, Arg, Ret};
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{
    BASEOXMLELEMENT, CT_GROUPSHAPE, ct_geom_guide, ct_geom_guide_list, ct_preset_geometry2_d,
};
use crate::py::{PyInt, int_error, parse_int};
use crate::xml::{Document, NodeId, NodeKind, QName};

/// `nsdecls("a", "p")`.
pub const NSDECLS_AP: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"";
/// `nsdecls("a", "p", "r")`.
pub const NSDECLS_APR: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\"";

/// `CT_Shape.new_autoshape_sp`'s template, filled with `%` as (id, name, x, y, cx, cy, prst).
pub const AUTOSHAPE_SP_TMPL: &str = concat!(
    "<p:sp xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">\n",
    "  <p:nvSpPr>\n",
    "    <p:cNvPr id=\"%d\" name=\"%s\"/>\n",
    "    <p:cNvSpPr/>\n",
    "    <p:nvPr/>\n",
    "  </p:nvSpPr>\n",
    "  <p:spPr>\n",
    "    <a:xfrm>\n",
    "      <a:off x=\"%d\" y=\"%d\"/>\n",
    "      <a:ext cx=\"%d\" cy=\"%d\"/>\n",
    "    </a:xfrm>\n",
    "    <a:prstGeom prst=\"%s\">\n",
    "      <a:avLst/>\n",
    "    </a:prstGeom>\n",
    "  </p:spPr>\n",
    "  <p:style>\n",
    "    <a:lnRef idx=\"1\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:lnRef>\n",
    "    <a:fillRef idx=\"3\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:fillRef>\n",
    "    <a:effectRef idx=\"2\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:effectRef>\n",
    "    <a:fontRef idx=\"minor\">\n",
    "      <a:schemeClr val=\"lt1\"/>\n",
    "    </a:fontRef>\n",
    "  </p:style>\n",
    "  <p:txBody>\n",
    "    <a:bodyPr rtlCol=\"0\" anchor=\"ctr\"/>\n",
    "    <a:lstStyle/>\n",
    "    <a:p>\n",
    "      <a:pPr algn=\"ctr\"/>\n",
    "    </a:p>\n",
    "  </p:txBody>\n",
    "</p:sp>"
);

/// `CT_Shape._textbox_sp_tmpl()` with the namespace declarations in place, filled with `%` as
/// (id, name, x, y, cx, cy).
pub const TEXTBOX_SP_TMPL: &str = concat!(
    "<p:sp xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">\n",
    "  <p:nvSpPr>\n",
    "    <p:cNvPr id=\"%d\" name=\"%s\"/>\n",
    "    <p:cNvSpPr txBox=\"1\"/>\n",
    "    <p:nvPr/>\n",
    "  </p:nvSpPr>\n",
    "  <p:spPr>\n",
    "    <a:xfrm>\n",
    "      <a:off x=\"%d\" y=\"%d\"/>\n",
    "      <a:ext cx=\"%d\" cy=\"%d\"/>\n",
    "    </a:xfrm>\n",
    "    <a:prstGeom prst=\"rect\">\n",
    "      <a:avLst/>\n",
    "    </a:prstGeom>\n",
    "    <a:noFill/>\n",
    "  </p:spPr>\n",
    "  <p:txBody>\n",
    "    <a:bodyPr wrap=\"none\">\n",
    "      <a:spAutoFit/>\n",
    "    </a:bodyPr>\n",
    "    <a:lstStyle/>\n",
    "    <a:p/>\n",
    "  </p:txBody>\n",
    "</p:sp>"
);

/// `CT_GroupShape.new_grpSp`'s template, filled with `%` as (id, name).
pub const GRPSP_TMPL: &str = concat!(
    "<p:grpSp xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">\n",
    "  <p:nvGrpSpPr>\n",
    "    <p:cNvPr id=\"%d\" name=\"%s\"/>\n",
    "    <p:cNvGrpSpPr/>\n",
    "    <p:nvPr/>\n",
    "  </p:nvGrpSpPr>\n",
    "  <p:grpSpPr>\n",
    "    <a:xfrm>\n",
    "      <a:off x=\"0\" y=\"0\"/>\n",
    "      <a:ext cx=\"0\" cy=\"0\"/>\n",
    "      <a:chOff x=\"0\" y=\"0\"/>\n",
    "      <a:chExt cx=\"0\" cy=\"0\"/>\n",
    "    </a:xfrm>\n",
    "  </p:grpSpPr>\n",
    "</p:grpSp>"
);

/// `CT_Shape.new_freeform_sp`'s template, filled with `%` as (id, name, x, y, cx, cy).
pub const FREEFORM_SP_TMPL: &str = concat!(
    "<p:sp xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">\n",
    "  <p:nvSpPr>\n",
    "    <p:cNvPr id=\"%d\" name=\"%s\"/>\n",
    "    <p:cNvSpPr/>\n",
    "    <p:nvPr/>\n",
    "  </p:nvSpPr>\n",
    "  <p:spPr>\n",
    "    <a:xfrm>\n",
    "      <a:off x=\"%d\" y=\"%d\"/>\n",
    "      <a:ext cx=\"%d\" cy=\"%d\"/>\n",
    "    </a:xfrm>\n",
    "    <a:custGeom>\n",
    "      <a:avLst/>\n",
    "      <a:gdLst/>\n",
    "      <a:ahLst/>\n",
    "      <a:cxnLst/>\n",
    "      <a:rect l=\"l\" t=\"t\" r=\"r\" b=\"b\"/>\n",
    "      <a:pathLst/>\n",
    "    </a:custGeom>\n",
    "  </p:spPr>\n",
    "  <p:style>\n",
    "    <a:lnRef idx=\"1\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:lnRef>\n",
    "    <a:fillRef idx=\"3\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:fillRef>\n",
    "    <a:effectRef idx=\"2\">\n",
    "      <a:schemeClr val=\"accent1\"/>\n",
    "    </a:effectRef>\n",
    "    <a:fontRef idx=\"minor\">\n",
    "      <a:schemeClr val=\"lt1\"/>\n",
    "    </a:fontRef>\n",
    "  </p:style>\n",
    "  <p:txBody>\n",
    "    <a:bodyPr rtlCol=\"0\" anchor=\"ctr\"/>\n",
    "    <a:lstStyle/>\n",
    "    <a:p>\n",
    "      <a:pPr algn=\"ctr\"/>\n",
    "    </a:p>\n",
    "  </p:txBody>\n",
    "</p:sp>"
);

/// The values `CT_Connector.new_cxnSp` writes into its template, each already formatted as the
/// f-string does.
pub struct CxnFields<'a> {
    pub id: &'a str,
    pub name: &'a str,
    pub prst: &'a str,
    pub x: &'a str,
    pub y: &'a str,
    pub cx: &'a str,
    pub cy: &'a str,
    pub flip_h: bool,
    pub flip_v: bool,
}

/// `CT_Connector.new_cxnSp`'s element text; the values are written as given.
pub fn cxn_sp_xml(f: &CxnFields<'_>) -> String {
    let flip = format!(
        "{}{}",
        if f.flip_h { " flipH=\"1\"" } else { "" },
        if f.flip_v { " flipV=\"1\"" } else { "" }
    );
    format!(
        concat!(
            "<p:cxnSp xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">\n",
            "  <p:nvCxnSpPr>\n",
            "    <p:cNvPr id=\"{id}\" name=\"{name}\"/>\n",
            "    <p:cNvCxnSpPr/>\n",
            "    <p:nvPr/>\n",
            "  </p:nvCxnSpPr>\n",
            "  <p:spPr>\n",
            "    <a:xfrm{flip}>\n",
            "      <a:off x=\"{x}\" y=\"{y}\"/>\n",
            "      <a:ext cx=\"{cx}\" cy=\"{cy}\"/>\n",
            "    </a:xfrm>\n",
            "    <a:prstGeom prst=\"{prst}\">\n",
            "      <a:avLst/>\n",
            "    </a:prstGeom>\n",
            "  </p:spPr>\n",
            "  <p:style>\n",
            "    <a:lnRef idx=\"2\">\n",
            "      <a:schemeClr val=\"accent1\"/>\n",
            "    </a:lnRef>\n",
            "    <a:fillRef idx=\"0\">\n",
            "      <a:schemeClr val=\"accent1\"/>\n",
            "    </a:fillRef>\n",
            "    <a:effectRef idx=\"1\">\n",
            "      <a:schemeClr val=\"accent1\"/>\n",
            "    </a:effectRef>\n",
            "    <a:fontRef idx=\"minor\">\n",
            "      <a:schemeClr val=\"tx1\"/>\n",
            "    </a:fontRef>\n",
            "  </p:style>\n",
            "</p:cxnSp>"
        ),
        id = f.id,
        name = f.name,
        flip = flip,
        x = f.x,
        y = f.y,
        cx = f.cx,
        cy = f.cy,
        prst = f.prst,
    )
}

/// `CT_TextBody._txBody_tmpl()`: what `CT_TextBody.new()` parses.
pub const TXBODY_TMPL: &str = "<p:txBody xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">\n  <a:bodyPr/>\n  <a:lstStyle/>\n  <a:p/>\n</p:txBody>\n";

/// `CT_TextBody._p_txBody_tmpl()`, the body `CT_Shape._new_txBody` makes.
pub const P_TXBODY_TMPL: &str = "<p:txBody xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\">\n  <a:bodyPr/>\n  <a:p/>\n</p:txBody>\n";

fn q(tag: &str) -> Result<QName> {
    QName::from_prefixed(tag)
}

/// Upstream's element of a tag with no registered class is a plain `lxml` element, which has none
/// of the members.
pub fn registered(doc: &Document, el: NodeId, member: &str) -> Result<()> {
    if engine::class_of(doc, el)?.is_none() {
        return Err(Error::Attribute(format!(
            "'lxml.etree._Element' object has no attribute '{member}'"
        )));
    }
    Ok(())
}

fn val(doc: &Document, el: NodeId, member: &str) -> Result<PyVal> {
    registered(doc, el, member)?;
    match engine::call_ref(doc, el, BASEOXMLELEMENT, member)? {
        Ret::Val(v) => Ok(v),
        Ret::MaybeNode(None) => Ok(PyVal::None),
        other => Err(Error::Type(format!("expected a value, got {other:?}"))),
    }
}

fn node(doc: &Document, el: NodeId, member: &str) -> Result<NodeId> {
    registered(doc, el, member)?;
    engine::node(engine::call_ref(doc, el, BASEOXMLELEMENT, member)?)
}

fn maybe_node(doc: &Document, el: NodeId, member: &str) -> Result<Option<NodeId>> {
    registered(doc, el, member)?;
    match engine::call_ref(doc, el, BASEOXMLELEMENT, member)? {
        Ret::Node(n) | Ret::MaybeNode(Some(n)) => Ok(Some(n)),
        Ret::MaybeNode(None) | Ret::Val(PyVal::None) => Ok(None),
        other => Err(Error::Type(format!(
            "expected an element or None, got {other:?}"
        ))),
    }
}

fn get_or_add(doc: &mut Document, el: NodeId, member: &str) -> Result<NodeId> {
    registered(doc, el, member)?;
    engine::node(engine::call(doc, el, BASEOXMLELEMENT, member, Arg::None)?)
}

fn set(doc: &mut Document, el: NodeId, member: &str, value: &PyVal) -> Result<()> {
    registered(doc, el, member)?;
    engine::call(doc, el, BASEOXMLELEMENT, member, Arg::Value(value)).map(drop)
}

fn truthy(v: &PyVal) -> bool {
    match v {
        PyVal::None => false,
        PyVal::Bool(b) => *b,
        PyVal::Int(i) => *i != PyInt::Small(0),
        PyVal::Float(f) => *f != 0.0,
        PyVal::Str(s) => !s.is_empty(),
        PyVal::Length { emu, .. } => *emu != PyInt::Small(0),
        _ => true,
    }
}

// ----------------------------------------------------------------------------- BaseShapeElement

/// `BaseShapeElement._nvXxPr`: `self.xpath("./*[1]")[0]`.
pub fn nv_xx_pr(doc: &Document, el: NodeId) -> Result<NodeId> {
    for c in doc.children(el)? {
        if doc.kind(c)? == NodeKind::Element {
            return Ok(c);
        }
    }
    Err(Error::Index("list index out of range".to_owned()))
}

/// `BaseShapeElement.xfrm` as the base class has it: `self.spPr.xfrm`.
pub fn base_xfrm(doc: &Document, el: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, sp_pr(doc, el)?, "xfrm")
}

/// `self.xfrm`: a class with its own `xfrm` answers first.
pub fn xfrm(doc: &Document, el: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, el, "xfrm")
}

/// `BaseShapeElement.get_or_add_xfrm()`.
pub fn get_or_add_xfrm(doc: &mut Document, el: NodeId) -> Result<NodeId> {
    get_or_add(doc, el, "get_or_add_xfrm")
}

/// `BaseShapeElement.get_or_add_xfrm()` as the base class has it: `self.spPr.get_or_add_xfrm()`.
pub fn base_get_or_add_xfrm(doc: &mut Document, el: NodeId) -> Result<NodeId> {
    let sp = sp_pr(doc, el)?;
    get_or_add(doc, sp, "get_or_add_xfrm")
}

/// `CT_GraphicalObjectFrame.get_or_add_xfrm()`: the required `p:xfrm` child.
pub fn graphic_frame_get_or_add_xfrm(doc: &Document, el: NodeId) -> Result<NodeId> {
    node(doc, el, "xfrm")
}

/// `setattr`'s `TypeError` for a name that is not a str: the same text from 3.9 on.
pub fn setattr_name_type_error(type_name: &str) -> Error {
    Error::Type(format!("attribute name must be string, not '{type_name}'"))
}

/// `getattr`'s `TypeError` for a name that is not a str; `name` below is Ok with the str or Err with the
/// type name of what was passed, raised only where upstream's `getattr` runs.
pub fn name_type_error(type_name: &str) -> Error {
    if crate::py::python_minor() < 11 {
        return Error::Type("getattr(): attribute name must be string".into());
    }
    Error::Type(format!("attribute name must be string, not '{type_name}'"))
}

/// `BaseShapeElement._get_xfrm_attr(name)`.
pub fn get_xfrm_attr(doc: &Document, el: NodeId, name: &str) -> Result<PyVal> {
    match xfrm(doc, el)? {
        None => Ok(PyVal::None),
        Some(x) => val(doc, x, name),
    }
}

/// `BaseShapeElement._set_xfrm_attr(name, value)`.
pub fn set_xfrm_attr(doc: &mut Document, el: NodeId, name: &str, value: &PyVal) -> Result<()> {
    set_xfrm_attr_checked(doc, el, Ok(name), value)
}

/// `BaseShapeElement._set_xfrm_attr(name, value)` for a name not yet known to be a str.
pub fn set_xfrm_attr_checked(
    doc: &mut Document,
    el: NodeId,
    name: std::result::Result<&str, &str>,
    value: &PyVal,
) -> Result<()> {
    let x = get_or_add_xfrm(doc, el)?;
    let name = name.map_err(setattr_name_type_error)?;
    let known = engine::class_of(doc, x)?.is_some_and(|c| engine::resolve(c, name).is_some());
    if !known {
        // Upstream's `setattr` of a name the class lacks sets an attribute on the proxy only.
        return Ok(());
    }
    set(doc, x, name, value)
}

/// `BaseShapeElement.flipH` / `flipV`: `bool(self._get_xfrm_attr(name))`.
pub fn flip(doc: &Document, el: NodeId, name: &str) -> Result<PyVal> {
    Ok(PyVal::Bool(truthy(&get_xfrm_attr(doc, el, name)?)))
}

/// `BaseShapeElement.rot`.
pub fn rot(doc: &Document, el: NodeId) -> Result<PyVal> {
    match xfrm(doc, el)? {
        None => Ok(PyVal::Float(0.0)),
        Some(x) => match val(doc, x, "rot")? {
            PyVal::None => Ok(PyVal::Float(0.0)),
            _ => val(doc, x, "rot"),
        },
    }
}

/// `BaseShapeElement.rot = value`.
pub fn set_rot(doc: &mut Document, el: NodeId, value: &PyVal) -> Result<()> {
    let x = get_or_add_xfrm(doc, el)?;
    set(doc, x, "rot", value)
}

/// `self._nvXxPr.cNvPr`, the element a shape's click action lives on.
pub fn c_nv_pr(doc: &Document, el: NodeId) -> Result<NodeId> {
    node(doc, nv_xx_pr(doc, el)?, "cNvPr")
}

/// `BaseShapeElement.shape_id`: `self._nvXxPr.cNvPr.id`.
pub fn shape_id(doc: &Document, el: NodeId) -> Result<PyVal> {
    let c_nv_pr = node(doc, nv_xx_pr(doc, el)?, "cNvPr")?;
    val(doc, c_nv_pr, "id")
}

/// `BaseShapeElement.shape_name`: `self._nvXxPr.cNvPr.name`.
pub fn shape_name(doc: &Document, el: NodeId) -> Result<PyVal> {
    let c_nv_pr = node(doc, nv_xx_pr(doc, el)?, "cNvPr")?;
    val(doc, c_nv_pr, "name")
}

/// `self._nvXxPr.cNvPr.name = value`.
pub fn set_shape_name(doc: &mut Document, el: NodeId, value: &PyVal) -> Result<()> {
    let c_nv_pr = node(doc, nv_xx_pr(doc, el)?, "cNvPr")?;
    set(doc, c_nv_pr, "name", value)
}

/// `BaseShapeElement.txBody`: `self.find(qn("p:txBody"))`.
pub fn tx_body(doc: &Document, el: NodeId) -> Result<Option<NodeId>> {
    doc.first_child_named(el, &q("p:txBody")?)
}

fn not_a_placeholder() -> Error {
    Error::Value("not a placeholder shape".to_owned())
}

/// `BaseShapeElement.ph_idx` (`orient`, `sz` and `type` likewise): `ValueError` if there is no `p:ph`.
pub fn ph_attr(doc: &Document, el: NodeId, name: &str) -> Result<PyVal> {
    let ph = crate::slide::ph_element(doc, el)?.ok_or_else(not_a_placeholder)?;
    val(doc, ph, name)
}

// ------------------------------------------------------------------ CT_Transform2D, CT_ShapeProperties

/// `CT_Transform2D.x` (`y`): `off.x`, `None` when there is no `a:off`.
pub fn transform_pos(doc: &Document, xfrm: NodeId, name: &str) -> Result<PyVal> {
    match maybe_node(doc, xfrm, "off")? {
        None => Ok(PyVal::None),
        Some(off) => val(doc, off, name),
    }
}

/// `CT_Transform2D.cx` (`cy`): `ext.cx`, `None` when there is no `a:ext`.
pub fn transform_size(doc: &Document, xfrm: NodeId, name: &str) -> Result<PyVal> {
    match maybe_node(doc, xfrm, "ext")? {
        None => Ok(PyVal::None),
        Some(ext) => val(doc, ext, name),
    }
}

/// `CT_Transform2D.x = value` (`y`): `self.get_or_add_off().x = value`.
pub fn set_transform_pos(
    doc: &mut Document,
    xfrm: NodeId,
    name: &str,
    value: &PyVal,
) -> Result<()> {
    let off = get_or_add(doc, xfrm, "get_or_add_off")?;
    set(doc, off, name, value)
}

/// `CT_Transform2D.cx = value` (`cy`).
pub fn set_transform_size(
    doc: &mut Document,
    xfrm: NodeId,
    name: &str,
    value: &PyVal,
) -> Result<()> {
    let ext = get_or_add(doc, xfrm, "get_or_add_ext")?;
    set(doc, ext, name, value)
}

/// `CT_ShapeProperties._new_gradFill()`: the default gradient `CT_GradientFillProperties.new_gradFill` makes.
pub fn new_grad_fill(doc: &mut Document) -> Result<NodeId> {
    detached(doc, GRAD_FILL_TMPL)
}

/// The default gradient subtree of `CT_GradientFillProperties.new_gradFill`.
pub const GRAD_FILL_TMPL: &str = concat!(
    "<a:gradFill xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" rotWithShape=\"1\">\n",
    "  <a:gsLst>\n",
    "    <a:gs pos=\"0\">\n",
    "      <a:schemeClr val=\"accent1\">\n",
    "        <a:tint val=\"100000\"/>\n",
    "        <a:shade val=\"100000\"/>\n",
    "        <a:satMod val=\"130000\"/>\n",
    "      </a:schemeClr>\n",
    "    </a:gs>\n",
    "    <a:gs pos=\"100000\">\n",
    "      <a:schemeClr val=\"accent1\">\n",
    "        <a:tint val=\"50000\"/>\n",
    "        <a:shade val=\"100000\"/>\n",
    "        <a:satMod val=\"350000\"/>\n",
    "      </a:schemeClr>\n",
    "    </a:gs>\n",
    "  </a:gsLst>\n",
    "  <a:lin scaled=\"0\"/>\n",
    "</a:gradFill>\n"
);

/// `CT_Transform2D._new_off()`: `<a:off x="0" y="0"/>`.
pub fn new_off(doc: &mut Document) -> Result<NodeId> {
    let off = doc.create(q("a:off")?);
    set(doc, off, "x", &PyVal::int(0))?;
    set(doc, off, "y", &PyVal::int(0))?;
    Ok(off)
}

/// `CT_Transform2D._new_ext()`: `<a:ext cx="0" cy="0"/>`.
pub fn new_ext(doc: &mut Document) -> Result<NodeId> {
    let ext = doc.create(q("a:ext")?);
    set(doc, ext, "cx", &PyVal::int(0))?;
    set(doc, ext, "cy", &PyVal::int(0))?;
    Ok(ext)
}

fn children_named(doc: &Document, parent: NodeId, name: &QName) -> Result<Vec<NodeId>> {
    let mut found = Vec::new();
    for c in doc.children(parent)? {
        if doc.kind(c)? == NodeKind::Element && doc.name(c)? == *name {
            found.push(c);
        }
    }
    Ok(found)
}

/// `CT_ShapeProperties.x` (`y`, `cx`, `cy`): the `Emu` of the first `@x` that `./a:xfrm/a:off/@x`
/// (`a:ext/@cx`) finds across every `a:xfrm`, or `None`.
pub fn shape_properties_attr(doc: &Document, sp_pr: NodeId, name: &str) -> Result<PyVal> {
    let (child, attr) = match name {
        "x" | "y" => ("a:off", name),
        _ => ("a:ext", name),
    };
    let attr = QName::from_parts(None, attr);
    let child = q(child)?;
    for xfrm in children_named(doc, sp_pr, &q("a:xfrm")?)? {
        for c in children_named(doc, xfrm, &child)? {
            if let Some(text) = doc.attr(c, &attr)? {
                return match parse_int(text) {
                    Some(i) => Ok(PyVal::emu(i)),
                    None => Err(Error::Value(int_error(text))),
                };
            }
        }
    }
    Ok(PyVal::None)
}

/// `CT_LineProperties.eg_fillProperties`: `self.eg_lineFillProperties`.
pub fn line_fill_properties(doc: &Document, ln: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, ln, "eg_lineFillProperties")
}

/// `CT_LineProperties.prstDash_val`.
pub fn prst_dash_val(doc: &Document, ln: NodeId) -> Result<PyVal> {
    match maybe_node(doc, ln, "prstDash")? {
        None => Ok(PyVal::None),
        Some(d) => val(doc, d, "val"),
    }
}

/// `CT_LineProperties.prstDash_val = value`.
pub fn set_prst_dash_val(doc: &mut Document, ln: NodeId, value: &PyVal) -> Result<()> {
    engine::call(doc, ln, BASEOXMLELEMENT, "_remove_custDash", Arg::None)?;
    let d = get_or_add(doc, ln, "get_or_add_prstDash")?;
    set(doc, d, "val", value)
}

// ------------------------------------------------------------------------------------- CT_Shape

fn sp_pr(doc: &Document, el: NodeId) -> Result<NodeId> {
    node(doc, el, "spPr")
}

/// `CT_Shape.prstGeom`: `self.spPr.prstGeom`.
pub fn prst_geom(doc: &Document, el: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, sp_pr(doc, el)?, "prstGeom")
}

/// `CT_Shape.prst`.
pub fn prst(doc: &Document, el: NodeId) -> Result<PyVal> {
    match maybe_node(doc, el, "prstGeom")? {
        None => Ok(PyVal::None),
        Some(g) => val(doc, g, "prst"),
    }
}

/// `CT_Shape.has_custom_geometry`.
pub fn has_custom_geometry(doc: &Document, el: NodeId) -> Result<bool> {
    Ok(maybe_node(doc, sp_pr(doc, el)?, "custGeom")?.is_some())
}

fn tx_box(doc: &Document, el: NodeId) -> Result<PyVal> {
    let nv = node(doc, el, "nvSpPr")?;
    let c_nv_sp_pr = node(doc, nv, "cNvSpPr")?;
    val(doc, c_nv_sp_pr, "txBox")
}

/// `CT_Shape.is_autoshape`.
pub fn is_autoshape(doc: &Document, el: NodeId) -> Result<bool> {
    if maybe_node(doc, el, "prstGeom")?.is_none() {
        return Ok(false);
    }
    Ok(!matches!(tx_box(doc, el)?, PyVal::Bool(true)))
}

/// `CT_Shape.is_textbox`.
pub fn is_textbox(doc: &Document, el: NodeId) -> Result<bool> {
    Ok(matches!(tx_box(doc, el)?, PyVal::Bool(true)))
}

/// `CT_Shape.ln`: `self.spPr.ln`.
pub fn ln(doc: &Document, el: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, sp_pr(doc, el)?, "ln")
}

/// `CT_Shape.get_or_add_ln()`: `self.spPr.get_or_add_ln()`.
pub fn get_or_add_ln(doc: &mut Document, el: NodeId) -> Result<NodeId> {
    let sp = sp_pr(doc, el)?;
    get_or_add(doc, sp, "get_or_add_ln")
}

/// `CT_Shape._new_txBody()`: a `p:txBody` with an empty paragraph.
pub fn new_tx_body(doc: &mut Document) -> Result<NodeId> {
    detached(doc, P_TXBODY_TMPL)
}

/// Parse `xml` into a new detached element of `doc`.
pub fn detached(doc: &mut Document, xml: &str) -> Result<NodeId> {
    let mut scratch = Document::parse(xml.as_bytes())?;
    let root = scratch.root();
    let placeholder = scratch.create(QName::from_parts(None, "_"));
    scratch.swap_root(placeholder)?;
    crate::xml::adopt(doc, &mut scratch, root, &mut |_, _| {})
}

/// `xpath("./p:nvPicPr/p:nvPr/a:videoFile")` finds something under a picture element.
pub fn has_video_file(doc: &Document, pic: NodeId) -> Result<bool> {
    let Some(nv_pic_pr) = doc.first_child_named(pic, &q("p:nvPicPr")?)? else {
        return Ok(false);
    };
    let Some(nv_pr) = doc.first_child_named(nv_pic_pr, &q("p:nvPr")?)? else {
        return Ok(false);
    };
    Ok(doc.first_child_named(nv_pr, &q("a:videoFile")?)?.is_some())
}

/// `CT_Shape.new_placeholder_sp` after the element is parsed: add the `p:ph` and set its type,
/// index, orientation and size, in that order.
pub fn init_placeholder(
    doc: &mut Document,
    sp: NodeId,
    ph_type: &PyVal,
    idx: &PyVal,
    orient: &PyVal,
    sz: &PyVal,
) -> Result<()> {
    use crate::oxml::schema_generated::{ct_application_non_visual_drawing_props, ct_placeholder};
    let nv_sp_pr = doc.first_child_named(sp, &q("p:nvSpPr")?)?.ok_or_else(|| {
        Error::Attribute("'CT_Shape' object has no attribute 'nvSpPr'".to_owned())
    })?;
    let nv_pr = doc
        .first_child_named(nv_sp_pr, &q("p:nvPr")?)?
        .ok_or_else(|| {
            Error::Attribute("'CT_ShapeNonVisual' object has no attribute 'nvPr'".to_owned())
        })?;
    let ph = ct_application_non_visual_drawing_props::get_or_add_ph(doc, nv_pr)?;
    ct_placeholder::set_type(doc, ph, ph_type)?;
    ct_placeholder::set_idx(doc, ph, idx)?;
    ct_placeholder::set_orient(doc, ph, orient)?;
    ct_placeholder::set_sz(doc, ph, sz)
}

// --------------------------------------------------------------------------------- CT_GroupShape

/// `CT_GroupShape.xfrm`: `self.grpSpPr.xfrm`.
pub fn group_xfrm(doc: &Document, el: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, node(doc, el, "grpSpPr")?, "xfrm")
}

/// `CT_GroupShape.get_or_add_xfrm()`.
pub fn group_get_or_add_xfrm(doc: &mut Document, el: NodeId) -> Result<NodeId> {
    let g = node(doc, el, "grpSpPr")?;
    get_or_add(doc, g, "get_or_add_xfrm")
}

/// `CT_GroupShape.chOff` (`chExt` for `"chExt"`): the group transform's child offset, added if absent.
pub fn group_child_xfrm(doc: &mut Document, el: NodeId, name: &str) -> Result<NodeId> {
    let g = node(doc, el, "grpSpPr")?;
    let x = get_or_add(doc, g, "get_or_add_xfrm")?;
    get_or_add(doc, x, &format!("get_or_add_{name}"))
}

/// The tags `CT_GroupShape.iter_shape_elms` yields.
pub fn is_shape_tag(doc: &Document, n: NodeId) -> Result<bool> {
    crate::slide::is_shape_elm(doc, n)
}

/// `CT_GroupShape.iter_shape_elms` as a list.
pub fn shape_elms(doc: &Document, el: NodeId) -> Result<Vec<NodeId>> {
    crate::slide::shape_elms(doc, el)
}

/// Every `@id` value of the document `el` belongs to, as `//@id` finds them (a removed element
/// still belongs to the document it left), that is a digit string, as Python ints.
fn used_ids(doc: &Document, _el: NodeId) -> Result<Vec<PyInt>> {
    let mut all = Vec::new();
    crate::slide::walk_elements(doc, doc.root(), &mut all)?;
    let id = QName::from_parts(None, "id");
    let mut out = Vec::new();
    for e in all {
        if let Some(text) = doc.attr(e, &id)?.filter(|t| crate::slide::is_digit_text(t)) {
            out.push(parse_int(text).ok_or_else(|| Error::Value(int_error(text)))?);
        }
    }
    Ok(out)
}

/// `CT_GroupShape.max_shape_id`.
pub fn max_shape_id(doc: &Document, el: NodeId) -> Result<PyInt> {
    let mut max = PyInt::Small(0);
    for n in used_ids(doc, el)? {
        if crate::slide::pyint_cmp(&n, &max) == std::cmp::Ordering::Greater {
            max = n;
        }
    }
    Ok(max)
}

/// `CT_GroupShape._next_shape_id`: the first positive integer not used as an `@id`.
pub fn next_shape_id(doc: &Document, el: NodeId) -> Result<i128> {
    let used = used_ids(doc, el)?;
    let mut n: i128 = 1;
    loop {
        if !used.contains(&PyInt::Small(n)) {
            return Ok(n);
        }
        n += 1;
    }
}

fn type_name(v: &PyVal) -> &'static str {
    match v {
        PyVal::None => "NoneType",
        PyVal::Length { .. } => "Emu",
        _ => "int",
    }
}

fn as_int(v: &PyVal) -> Option<PyInt> {
    match v {
        PyVal::Int(i) => Some(i.clone()),
        PyVal::Length { emu, .. } => Some(emu.clone()),
        _ => None,
    }
}

fn extreme(values: &[PyVal], want_min: bool) -> Result<PyVal> {
    let mut best = values[0].clone();
    for item in &values[1..] {
        let (a, b) = (as_int(item), as_int(&best));
        let (Some(a), Some(b)) = (a, b) else {
            return Err(Error::Type(format!(
                "'{}' not supported between instances of '{}' and '{}'",
                if want_min { "<" } else { ">" },
                type_name(item),
                type_name(&best)
            )));
        };
        let order = crate::slide::pyint_cmp(&a, &b);
        if (want_min && order.is_lt()) || (!want_min && order.is_gt()) {
            best = item.clone();
        }
    }
    Ok(best)
}

fn add(a: &PyVal, b: &PyVal) -> Result<PyVal> {
    match (as_int(a), as_int(b)) {
        (Some(x), Some(y)) => Ok(PyVal::Int(x.plus(&y))),
        _ => Err(Error::Type(format!(
            "unsupported operand type(s) for +: '{}' and '{}'",
            type_name(a),
            type_name(b)
        ))),
    }
}

/// `CT_GroupShape._child_extents`: (x, y, cx, cy) of the contained shapes.
pub fn child_extents(doc: &Document, el: NodeId) -> Result<[PyVal; 4]> {
    let kids = shape_elms(doc, el)?;
    if kids.is_empty() {
        let zero = || PyVal::emu(PyInt::Small(0));
        return Ok([zero(), zero(), zero(), zero()]);
    }
    let mut xs = Vec::new();
    let mut ys = Vec::new();
    let mut cxs = Vec::new();
    let mut cys = Vec::new();
    for k in &kids {
        xs.push(val(doc, *k, "x")?);
    }
    let min_x = extreme(&xs, true)?;
    for k in &kids {
        ys.push(val(doc, *k, "y")?);
    }
    let min_y = extreme(&ys, true)?;
    let mut max_xs = Vec::new();
    for (i, k) in kids.iter().enumerate() {
        cxs.push(val(doc, *k, "cx")?);
        max_xs.push(add(&xs[i], &cxs[i])?);
    }
    let max_x = extreme(&max_xs, false)?;
    let mut max_ys = Vec::new();
    for (i, k) in kids.iter().enumerate() {
        cys.push(val(doc, *k, "cy")?);
        max_ys.push(add(&ys[i], &cys[i])?);
    }
    let max_y = extreme(&max_ys, false)?;
    let diff = |a: &PyVal, b: &PyVal| {
        let zero = PyInt::Small(0);
        PyVal::Int(
            as_int(a)
                .unwrap_or(zero.clone())
                .minus(&as_int(b).unwrap_or(zero)),
        )
    };
    Ok([
        min_x.clone(),
        min_y.clone(),
        diff(&max_x, &min_x),
        diff(&max_y, &min_y),
    ])
}

fn group_attr_error(doc: &Document, parent: Option<NodeId>) -> Result<Error> {
    let name = match parent {
        None => "NoneType".to_owned(),
        Some(p) => match engine::class_of(doc, p)? {
            Some(c) => crate::oxml::CLASSES[c].name.to_owned(),
            None => "lxml.etree._Element".to_owned(),
        },
    };
    Ok(Error::Attribute(format!(
        "'{name}' object has no attribute 'recalculate_extents'"
    )))
}

/// `CT_GroupShape.recalculate_extents()`: fit a `p:grpSp` to its children, then its parent group.
pub fn recalculate_extents(doc: &mut Document, el: NodeId) -> Result<()> {
    recalculate_extents_within(doc, el, usize::MAX).map(drop)
}

/// Frames upstream's `recalculate_extents` of a group needs below the group's own caller frame
/// to write everything: `_child_extents` and the property setters are Python frames. Measured on
/// CPython 3.13 with python-pptx 1.0.2 by sweeping the recursion limit over nested groups.
const FRAMES_TO_FIT: usize = 11;

/// Writes of one group's `recalculate_extents`: four on the child extents and four on its own.
const WRITES: usize = 8;

/// How many of the writes of a group with `left` frames left upstream makes before the error. From
/// CPython 3.11 a group with a frame fewer than `FRAMES_TO_FIT` makes the first and none with
/// fewer. On 3.9 and 3.10 the builtin calls of the setters count in the same counter, so the writes
/// stop at three depths: the first from four frames fewer, the first five from one fewer (measured
/// on CPython 3.9 with python-pptx 1.0.2 by sweeping the limit over nested groups).
fn writes_within(left: usize) -> usize {
    if left >= FRAMES_TO_FIT {
        WRITES
    } else if crate::py::python_minor() >= 11 {
        usize::from(left.saturating_add(1) >= FRAMES_TO_FIT)
    } else if left.saturating_add(1) == FRAMES_TO_FIT {
        5
    } else {
        usize::from(left.saturating_add(4) >= FRAMES_TO_FIT)
    }
}

/// `recalculate_extents`, where `room` is the number of Python frames upstream has left below the
/// first group's caller before `RecursionError`. Each ancestor group is one frame deeper than the
/// one below it. A group with `FRAMES_TO_FIT` frames left is fitted; one with a frame fewer
/// reads its children and writes `chOff.x`, the first of its eight writes, before the error; with
/// fewer it writes nothing. Returns whether the climb ended in that error.
pub fn recalculate_extents_within(doc: &mut Document, el: NodeId, room: usize) -> Result<bool> {
    let grp_sp = q("p:grpSp")?;
    let mut cur = el;
    let mut left = room;
    loop {
        if doc.name(cur)? != grp_sp {
            return Ok(false);
        }
        let writes = writes_within(left);
        if writes == 0 {
            return Ok(true);
        }
        let [x, y, cx, cy] = child_extents(doc, cur)?;
        let mut done = 0;
        for (child, attr, value, own) in [
            ("chOff", "x", &x, "x"),
            ("chOff", "y", &y, "y"),
            ("chExt", "cx", &cx, "cx"),
            ("chExt", "cy", &cy, "cy"),
        ] {
            let c = group_child_xfrm(doc, cur, child)?;
            set(doc, c, attr, value)?;
            done += 1;
            if done == writes && writes < WRITES {
                return Ok(true);
            }
            set(doc, cur, own, value)?;
            done += 1;
            if done == writes && writes < WRITES {
                return Ok(true);
            }
        }
        let parent = doc.parent(cur)?;
        match parent {
            Some(p)
                if engine::class_of(doc, p)?
                    .is_some_and(|c| crate::oxml::CLASSES[c].mro.contains(&CT_GROUPSHAPE)) =>
            {
                cur = p;
                left = left.saturating_sub(1);
            }
            other => return Err(group_attr_error(doc, other)?),
        }
    }
}

// ----------------------------------------------------------------------------- CT_PresetGeometry2D

/// `CT_PresetGeometry2D.gd_lst`.
pub fn gd_lst(doc: &Document, prst_geom: NodeId) -> Result<Vec<NodeId>> {
    match ct_preset_geometry2_d::avLst(doc, prst_geom)? {
        None => Ok(Vec::new()),
        Some(av) => ct_geom_guide_list::gd_lst(doc, av),
    }
}

/// `CT_PresetGeometry2D` `self._remove_avLst(); avLst = self._add_avLst()`: an empty guide list.
pub fn reset_av_lst(doc: &mut Document, prst_geom: NodeId) -> Result<NodeId> {
    ct_preset_geometry2_d::_remove_avLst(doc, prst_geom)?;
    ct_preset_geometry2_d::_add_avLst(doc, prst_geom, &[])
}

/// `avLst._add_gd()` then `gd.name = name`.
pub fn add_gd(doc: &mut Document, av_lst: NodeId, name: &PyVal) -> Result<NodeId> {
    let gd = ct_geom_guide_list::_add_gd(doc, av_lst, &[])?;
    ct_geom_guide::set_name(doc, gd, name)?;
    Ok(gd)
}

/// `gd.fmla = fmla`.
pub fn set_fmla(doc: &mut Document, gd: NodeId, fmla: &PyVal) -> Result<()> {
    ct_geom_guide::set_fmla(doc, gd, fmla)
}

pub mod movie;
pub mod ole;
pub mod picture;

#[cfg(test)]
mod tests;
