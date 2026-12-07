//! The hand-written members of upstream's `pptx.oxml.table` and `pptx.oxml.shapes.graphfrm`. Inner lookups
//! go through the engine's dynamic dispatch, as upstream's `getattr` does, so a failure half-way (a
//! merge that stops at a row too short for the range) leaves the table where upstream leaves it.

use crate::error::{Error, Result};
use crate::oxml::engine::{self, Arg, Ret};
use crate::oxml::pyval::{Num, PyVal, percent1};
use crate::oxml::schema_generated::BASEOXMLELEMENT;
use crate::py::{PyInt, int_error, parse_int};
use crate::shapes::{detached, registered};
use crate::xml::{Document, NodeId, NodeKind, QName};

pub const GRAPHIC_DATA_URI_CHART: &str = "http://schemas.openxmlformats.org/drawingml/2006/chart";
pub const GRAPHIC_DATA_URI_OLEOBJ: &str =
    "http://schemas.openxmlformats.org/presentationml/2006/ole";
pub const GRAPHIC_DATA_URI_TABLE: &str = "http://schemas.openxmlformats.org/drawingml/2006/table";

/// `CT_Table._tbl_tmpl()`: one `%s` for the table style id.
pub const TBL_TMPL: &str = concat!(
    "<a:tbl xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\">\n",
    "  <a:tblPr firstRow=\"1\" bandRow=\"1\">\n",
    "    <a:tableStyleId>%s</a:tableStyleId>\n",
    "  </a:tblPr>\n",
    "  <a:tblGrid/>\n",
    "</a:tbl>"
);

/// The values `CT_GraphicalObjectFrame.new_ole_object_graphicFrame` writes into its f-string,
/// already as text.
pub struct OleFrameText<'a> {
    pub id: &'a str,
    pub name: &'a str,
    pub ole_r_id: &'a str,
    pub prog_id: &'a str,
    pub icon_r_id: &'a str,
    pub x: &'a str,
    pub y: &'a str,
    pub cx: &'a str,
    pub cy: &'a str,
    pub img_w: &'a str,
    pub img_h: &'a str,
}

/// The XML of an embedded OLE object's `p:graphicFrame`; nothing is escaped, as upstream.
pub fn ole_graphic_frame_xml(t: &OleFrameText<'_>) -> String {
    format!(
        concat!(
            "<p:graphicFrame {ns}>\n",
            "  <p:nvGraphicFramePr>\n",
            "    <p:cNvPr id=\"{id_}\" name=\"{name}\"/>\n",
            "    <p:cNvGraphicFramePr>\n",
            "      <a:graphicFrameLocks noGrp=\"1\"/>\n",
            "    </p:cNvGraphicFramePr>\n",
            "    <p:nvPr/>\n",
            "  </p:nvGraphicFramePr>\n",
            "  <p:xfrm>\n",
            "    <a:off x=\"{x}\" y=\"{y}\"/>\n",
            "    <a:ext cx=\"{cx}\" cy=\"{cy}\"/>\n",
            "  </p:xfrm>\n",
            "  <a:graphic>\n",
            "    <a:graphicData",
            "        uri=\"http://schemas.openxmlformats.org/presentationml/2006/ole\">\n",
            "      <p:oleObj showAsIcon=\"1\"",
            "                r:id=\"{ole}\"",
            "                imgW=\"{img_w}\"",
            "                imgH=\"{img_h}\"",
            "                progId=\"{prog}\">\n",
            "        <p:embed/>\n",
            "        <p:pic>\n",
            "          <p:nvPicPr>\n",
            "            <p:cNvPr id=\"0\" name=\"\"/>\n",
            "            <p:cNvPicPr/>\n",
            "            <p:nvPr/>\n",
            "          </p:nvPicPr>\n",
            "          <p:blipFill>\n",
            "            <a:blip r:embed=\"{icon}\"/>\n",
            "            <a:stretch>\n",
            "              <a:fillRect/>\n",
            "            </a:stretch>\n",
            "          </p:blipFill>\n",
            "          <p:spPr>\n",
            "            <a:xfrm>\n",
            "              <a:off x=\"{x}\" y=\"{y}\"/>\n",
            "              <a:ext cx=\"{cx}\" cy=\"{cy}\"/>\n",
            "            </a:xfrm>\n",
            "            <a:prstGeom prst=\"rect\">\n",
            "              <a:avLst/>\n",
            "            </a:prstGeom>\n",
            "          </p:spPr>\n",
            "        </p:pic>\n",
            "      </p:oleObj>\n",
            "    </a:graphicData>\n",
            "  </a:graphic>\n",
            "</p:graphicFrame>"
        ),
        ns = crate::shapes::NSDECLS_APR,
        id_ = t.id,
        name = t.name,
        x = t.x,
        y = t.y,
        cx = t.cx,
        cy = t.cy,
        ole = t.ole_r_id,
        img_w = t.img_w,
        img_h = t.img_h,
        prog = t.prog_id,
        icon = t.icon_r_id,
    )
}

/// `CT_TableCell.new()`'s XML.
pub const TC_TMPL: &str = concat!(
    "<a:tc xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\">\n",
    "  <a:txBody>\n",
    "    <a:bodyPr/>\n",
    "    <a:lstStyle/>\n",
    "    <a:p/>\n",
    "  </a:txBody>\n",
    "  <a:tcPr/>\n",
    "</a:tc>"
);

pub const DEFAULT_TABLE_STYLE_ID: &str = "{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}";

fn q(tag: &str) -> Result<QName> {
    QName::from_prefixed(tag)
}

fn call_ref(doc: &Document, el: NodeId, member: &str) -> Result<Ret> {
    registered(doc, el, member)?;
    engine::call_ref(doc, el, BASEOXMLELEMENT, member)
}

fn call(doc: &mut Document, el: NodeId, member: &str, arg: Arg<'_>) -> Result<Ret> {
    registered(doc, el, member)?;
    engine::call(doc, el, BASEOXMLELEMENT, member, arg)
}

fn val(doc: &Document, el: NodeId, member: &str) -> Result<PyVal> {
    match call_ref(doc, el, member)? {
        Ret::Val(v) => Ok(v),
        Ret::MaybeNode(None) => Ok(PyVal::None),
        other => Err(Error::Type(format!("expected a value, got {other:?}"))),
    }
}

fn maybe_node(doc: &Document, el: NodeId, member: &str) -> Result<Option<NodeId>> {
    match call_ref(doc, el, member)? {
        Ret::Node(n) | Ret::MaybeNode(Some(n)) => Ok(Some(n)),
        Ret::MaybeNode(None) | Ret::Val(PyVal::None) => Ok(None),
        other => Err(Error::Type(format!(
            "expected an element or None, got {other:?}"
        ))),
    }
}

fn node(doc: &Document, el: NodeId, member: &str) -> Result<NodeId> {
    engine::node(call_ref(doc, el, member)?)
}

fn nodes(doc: &Document, el: NodeId, member: &str) -> Result<Vec<NodeId>> {
    match call_ref(doc, el, member)? {
        Ret::Nodes(v) => Ok(v),
        other => Err(Error::Type(format!(
            "expected a list of elements, got {other:?}"
        ))),
    }
}

fn get_or_add(doc: &mut Document, el: NodeId, member: &str) -> Result<NodeId> {
    engine::node(call(doc, el, member, Arg::None)?)
}

fn set(doc: &mut Document, el: NodeId, member: &str, v: &PyVal) -> Result<()> {
    call(doc, el, member, Arg::Value(v)).map(drop)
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

fn greater_than_one(v: &PyVal) -> bool {
    match v.number() {
        Some(Num::Int(i)) => i.saturated() > 1,
        Some(Num::Float(f)) => f > 1.0,
        None => false,
    }
}

fn small(n: usize) -> PyVal {
    PyVal::int(n as i128)
}

fn as_index(v: &PyVal) -> usize {
    match v {
        PyVal::Int(PyInt::Small(i)) => usize::try_from(*i).unwrap_or(0),
        _ => 0,
    }
}

// ----------------------------------------------------------------------------------- CT_Table

/// `CT_Table._get_boolean_property`: false without an `a:tblPr` or the attribute.
pub fn tbl_boolean(doc: &Document, tbl: NodeId, prop: &str) -> Result<PyVal> {
    let Some(tbl_pr) = maybe_node(doc, tbl, "tblPr")? else {
        return Ok(PyVal::Bool(false));
    };
    Ok(PyVal::Bool(matches!(
        val(doc, tbl_pr, prop)?,
        PyVal::Bool(true)
    )))
}

/// `CT_Table._set_boolean_property`.
pub fn set_tbl_boolean(doc: &mut Document, tbl: NodeId, prop: &str, v: &PyVal) -> Result<()> {
    if !(v.py_eq(&PyVal::Bool(true)) || v.py_eq(&PyVal::Bool(false))) {
        return Err(Error::Value(percent1(
            "assigned value must be either True or False, got %s",
            v,
        )?));
    }
    let tbl_pr = get_or_add(doc, tbl, "get_or_add_tblPr")?;
    set(doc, tbl_pr, prop, v)
}

/// `CT_Table.add_tr(height)`: `self._add_tr(h=height)`.
pub fn add_tr(doc: &mut Document, tbl: NodeId, height: &PyVal) -> Result<NodeId> {
    let attrs = [("h", height.clone())];
    engine::node(call(doc, tbl, "_add_tr", Arg::Attrs(&attrs))?)
}

/// `CT_TableGrid.add_gridCol(width)`: `self._add_gridCol(w=width)`.
pub fn add_grid_col(doc: &mut Document, grid: NodeId, width: &PyVal) -> Result<NodeId> {
    let attrs = [("w", width.clone())];
    engine::node(call(doc, grid, "_add_gridCol", Arg::Attrs(&attrs))?)
}

/// `CT_TableRow.add_tc()`: `self._add_tc()`.
pub fn add_tc(doc: &mut Document, tr: NodeId) -> Result<NodeId> {
    engine::node(call(doc, tr, "_add_tc", Arg::None)?)
}

/// `CT_TableRow._new_tc`: `CT_TableCell.new()`.
pub fn new_tc(doc: &mut Document) -> Result<NodeId> {
    detached(doc, TC_TMPL)
}

/// `CT_TableCell._new_txBody`: `CT_TextBody.new_a_txBody()`.
pub fn new_tc_tx_body(doc: &mut Document) -> Result<NodeId> {
    detached(doc, crate::text::A_TXBODY_TMPL)
}

// ------------------------------------------------------------------------------ CT_TableCell

/// `CT_TableCell.anchor`.
pub fn tc_anchor(doc: &Document, tc: NodeId) -> Result<PyVal> {
    match maybe_node(doc, tc, "tcPr")? {
        None => Ok(PyVal::None),
        Some(pr) => val(doc, pr, "anchor"),
    }
}

/// `CT_TableCell.anchor = value`.
pub fn set_tc_anchor(doc: &mut Document, tc: NodeId, v: &PyVal) -> Result<()> {
    if matches!(v, PyVal::None) && maybe_node(doc, tc, "tcPr")?.is_none() {
        return Ok(());
    }
    let pr = get_or_add(doc, tc, "get_or_add_tcPr")?;
    set(doc, pr, "anchor", v)
}

/// `CT_TableCell.is_merge_origin`.
pub fn tc_is_merge_origin(doc: &Document, tc: NodeId) -> Result<bool> {
    if greater_than_one(&val(doc, tc, "gridSpan")?) && !truthy(&val(doc, tc, "vMerge")?) {
        return Ok(true);
    }
    Ok(greater_than_one(&val(doc, tc, "rowSpan")?) && !truthy(&val(doc, tc, "hMerge")?))
}

/// `CT_TableCell.is_spanned`.
pub fn tc_is_spanned(doc: &Document, tc: NodeId) -> Result<bool> {
    Ok(truthy(&val(doc, tc, "hMerge")?) || truthy(&val(doc, tc, "vMerge")?))
}

/// `CT_TableCell._get_marX(attr_name, Emu(default))`.
pub fn tc_margin(doc: &Document, tc: NodeId, attr: &str, default: i128) -> Result<PyVal> {
    let Some(pr) = maybe_node(doc, tc, "tcPr")? else {
        return Ok(PyVal::emu(PyInt::Small(default)));
    };
    match doc.attr(pr, &QName::from_parts(None, attr))? {
        None => Ok(PyVal::emu(PyInt::Small(default))),
        Some(s) => parse_int(s)
            .map(PyVal::emu)
            .ok_or_else(|| Error::Value(int_error(s))),
    }
}

/// `CT_TableCell._set_marX(attr, value)`.
pub fn set_tc_margin(doc: &mut Document, tc: NodeId, attr: &str, v: &PyVal) -> Result<()> {
    if matches!(v, PyVal::None) && maybe_node(doc, tc, "tcPr")?.is_none() {
        return Ok(());
    }
    let pr = get_or_add(doc, tc, "get_or_add_tcPr")?;
    set(doc, pr, attr, v)
}

/// `CT_TableCell.col_idx`: `self.getparent().index(self)`.
pub fn tc_col_idx(doc: &Document, tc: NodeId) -> Result<PyVal> {
    let Some(parent) = doc.parent(tc)? else {
        return Err(Error::Attribute(
            "'NoneType' object has no attribute 'index'".into(),
        ));
    };
    let i = doc
        .index_of(parent, tc)?
        .ok_or_else(|| Error::Value("Element is not a child of this node.".into()))?;
    Ok(small(i))
}

/// `CT_TableCell.row_idx`: `self.getparent().row_idx`.
pub fn tc_row_idx(doc: &Document, tc: NodeId) -> Result<PyVal> {
    let Some(parent) = doc.parent(tc)? else {
        return Err(Error::Attribute(
            "'NoneType' object has no attribute 'row_idx'".into(),
        ));
    };
    val(doc, parent, "row_idx")
}

/// `CT_TableRow.row_idx`: `self.getparent().tr_lst.index(self)`.
pub fn tr_row_idx(doc: &Document, tr: NodeId) -> Result<PyVal> {
    let Some(parent) = doc.parent(tr)? else {
        return Err(Error::Attribute(
            "'NoneType' object has no attribute 'tr_lst'".into(),
        ));
    };
    nodes(doc, parent, "tr_lst")?
        .iter()
        .position(|&n| n == tr)
        .map(small)
        .ok_or_else(|| Error::Value("element is not in list".into()))
}

/// `CT_TableCell.tbl`: `self.xpath("ancestor::a:tbl")[0]`, the outermost one.
pub fn tc_tbl(doc: &Document, tc: NodeId) -> Result<NodeId> {
    let tbl = q("a:tbl")?;
    let mut found = None;
    let mut cur = doc.parent(tc)?;
    while let Some(p) = cur {
        if doc.kind(p)? == NodeKind::Element && doc.name(p)? == tbl {
            found = Some(p);
        }
        cur = doc.parent(p)?;
    }
    found.ok_or_else(|| Error::Index("list index out of range".into()))
}

/// `CT_TableCell.text`: the paragraphs' text joined by newlines.
pub fn tc_text(doc: &Document, tc: NodeId) -> Result<String> {
    let Some(body) = maybe_node(doc, tc, "txBody")? else {
        return Ok(String::new());
    };
    let mut lines = Vec::new();
    for p in nodes(doc, body, "p_lst")? {
        match val(doc, p, "text")? {
            PyVal::Str(s) => lines.push(s),
            other => return Err(Error::Type(format!("expected a str, got {other:?}"))),
        }
    }
    Ok(lines.join("\n"))
}

/// `CT_TableCell.append_ps_from(spanned_tc)`.
pub fn append_ps_from(doc: &mut Document, tc: NodeId, spanned: NodeId) -> Result<()> {
    let source = get_or_add(doc, spanned, "get_or_add_txBody")?;
    let target = get_or_add(doc, tc, "get_or_add_txBody")?;
    if crate::text::is_empty(doc, source)? {
        return Ok(());
    }
    if crate::text::is_empty(doc, target)? {
        crate::text::clear_content(doc, target)?;
    }
    for p in nodes(doc, source, "p_lst")? {
        doc.append(target, p)?;
    }
    crate::text::unclear_content(doc, source)?;
    crate::text::unclear_content(doc, target)
}

// ------------------------------------------------------------------------------- TcRange

struct Extents {
    left: usize,
    top: usize,
    width: usize,
    height: usize,
}

fn extents(doc: &Document, tc: NodeId, other: NodeId) -> Result<Extents> {
    let start_and_size = |a: usize, b: usize| (a.min(b), a.abs_diff(b) + 1);
    let (left, width) = start_and_size(
        as_index(&tc_col_idx(doc, tc)?),
        as_index(&tc_col_idx(doc, other)?),
    );
    let (top, height) = start_and_size(
        as_index(&tc_row_idx(doc, tc)?),
        as_index(&tc_row_idx(doc, other)?),
    );
    Ok(Extents {
        left,
        top,
        width,
        height,
    })
}

fn slice<T: Copy>(items: &[T], from: usize, to: usize) -> Vec<T> {
    let to = to.min(items.len());
    items.get(from..to).map(<[T]>::to_vec).unwrap_or_default()
}

/// `self._tbl.tr_lst[from:to]`.
fn rows_between(doc: &Document, tbl: NodeId, from: usize, to: usize) -> Result<Vec<NodeId>> {
    Ok(slice(&nodes(doc, tbl, "tr_lst")?, from, to))
}

fn range_tcs(doc: &Document, tbl: NodeId, e: &Extents) -> Result<Vec<NodeId>> {
    let mut out = Vec::new();
    for tr in rows_between(doc, tbl, e.top, e.top + e.height)? {
        out.extend(slice(&nodes(doc, tr, "tc_lst")?, e.left, e.left + e.width));
    }
    Ok(out)
}

/// `TcRange.contains_merged_cell`.
fn contains_merged_cell(doc: &Document, tcs: &[NodeId]) -> Result<bool> {
    for &tc in tcs {
        if greater_than_one(&val(doc, tc, "gridSpan")?)
            || greater_than_one(&val(doc, tc, "rowSpan")?)
            || truthy(&val(doc, tc, "hMerge")?)
            || truthy(&val(doc, tc, "vMerge")?)
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `_Cell.merge` over two cells of one document.
pub fn merge(doc: &mut Document, tc: NodeId, other: NodeId) -> Result<()> {
    let tbl = tc_tbl(doc, tc)?;
    if tbl != tc_tbl(doc, other)? {
        return Err(Error::Value("other_cell from different table".into()));
    }
    let e = extents(doc, tc, other)?;
    let tcs = range_tcs(doc, tbl, &e)?;
    if contains_merged_cell(doc, &tcs)? {
        return Err(Error::Value(
            "range contains one or more merged cells".into(),
        ));
    }
    let origin = *tcs
        .first()
        .ok_or_else(|| Error::Index("list index out of range".into()))?;
    for &spanned in &tcs[1..] {
        append_ps_from(doc, origin, spanned)?;
    }
    let rows = nodes(doc, tbl, "tr_lst")?;
    let top_row = *rows
        .get(e.top)
        .ok_or_else(|| Error::Index("list index out of range".into()))?;
    let right = e.left + e.width;
    let bottom = e.top + e.height;
    for t in slice(&nodes(doc, top_row, "tc_lst")?, e.left, right) {
        set(doc, t, "rowSpan", &small(e.height))?;
    }
    for tr in slice(&rows, e.top, bottom) {
        let cells = nodes(doc, tr, "tc_lst")?;
        let t = *cells
            .get(e.left)
            .ok_or_else(|| Error::Index("list index out of range".into()))?;
        set(doc, t, "gridSpan", &small(e.width))?;
    }
    for tr in slice(&rows, e.top, bottom) {
        for t in slice(&nodes(doc, tr, "tc_lst")?, e.left + 1, right) {
            set(doc, t, "hMerge", &PyVal::Bool(true))?;
        }
    }
    for tr in slice(&rows, e.top + 1, bottom) {
        for t in slice(&nodes(doc, tr, "tc_lst")?, e.left, right) {
            set(doc, t, "vMerge", &PyVal::Bool(true))?;
        }
    }
    Ok(())
}

/// Python's `lst[idx]` position for an int index.
fn list_index(len: usize, idx: &PyInt) -> Result<usize> {
    let i = idx.saturated();
    if i > isize::MAX as i128 || i < isize::MIN as i128 {
        return Err(Error::Index(
            "cannot fit 'int' into an index-sized integer".into(),
        ));
    }
    let adjusted = if i < 0 { i + len as i128 } else { i };
    if adjusted < 0 || adjusted >= len as i128 {
        return Err(Error::Index("list index out of range".into()));
    }
    Ok(adjusted as usize)
}

fn int_of(v: &PyVal) -> Result<PyInt> {
    match v.number() {
        Some(Num::Int(i)) => Ok(i),
        _ => Err(Error::Type(format!("expected an int, got {v:?}"))),
    }
}

/// `_Cell.split`.
pub fn split(doc: &mut Document, tc: NodeId) -> Result<()> {
    if !tc_is_merge_origin(doc, tc)? {
        return Err(Error::Value(
            "not a merge-origin cell; only a merge-origin cell can be split".into(),
        ));
    }
    let tbl = tc_tbl(doc, tc)?;
    let one = PyInt::Small(1);
    let row = int_of(&tc_row_idx(doc, tc)?)?
        .plus(&int_of(&val(doc, tc, "rowSpan")?)?)
        .minus(&one);
    let col = int_of(&tc_col_idx(doc, tc)?)?
        .plus(&int_of(&val(doc, tc, "gridSpan")?)?)
        .minus(&one);
    let rows = nodes(doc, tbl, "tr_lst")?;
    let tr = rows[list_index(rows.len(), &row)?];
    let cells = nodes(doc, tr, "tc_lst")?;
    let other = cells[list_index(cells.len(), &col)?];
    let e = extents(doc, tc, other)?;
    for t in range_tcs(doc, tbl, &e)? {
        set(doc, t, "rowSpan", &PyVal::int(1))?;
        set(doc, t, "gridSpan", &PyVal::int(1))?;
        set(doc, t, "hMerge", &PyVal::Bool(false))?;
        set(doc, t, "vMerge", &PyVal::Bool(false))?;
    }
    Ok(())
}

// --------------------------------------------------------------------------- graphic frames

/// `CT_GraphicalObjectFrame.graphicData`: `self.graphic.graphicData`.
pub fn frame_graphic_data(doc: &Document, frame: NodeId) -> Result<NodeId> {
    node(doc, node(doc, frame, "graphic")?, "graphicData")
}

/// `CT_GraphicalObjectFrame.graphicData_uri`.
pub fn frame_graphic_data_uri(doc: &Document, frame: NodeId) -> Result<PyVal> {
    val(doc, frame_graphic_data(doc, frame)?, "uri")
}

/// `CT_GraphicalObject.chart`: `self.graphicData.chart`.
pub fn graphic_chart(doc: &Document, graphic: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, node(doc, graphic, "graphicData")?, "chart")
}

/// `CT_GraphicalObjectFrame.chart`: `self.graphic.chart`.
pub fn frame_chart(doc: &Document, frame: NodeId) -> Result<Option<NodeId>> {
    maybe_node(doc, node(doc, frame, "graphic")?, "chart")
}

/// `CT_GraphicalObjectFrame.chart_rId`.
pub fn frame_chart_r_id(doc: &Document, frame: NodeId) -> Result<PyVal> {
    match frame_chart(doc, frame)? {
        None => Ok(PyVal::None),
        Some(chart) => val(doc, chart, "rId"),
    }
}

/// `CT_GraphicalObjectFrame.has_oleobj`.
pub fn frame_has_oleobj(doc: &Document, frame: NodeId) -> Result<bool> {
    let uri = val(doc, frame_graphic_data(doc, frame)?, "uri")?;
    Ok(uri.py_eq(&PyVal::Str(GRAPHIC_DATA_URI_OLEOBJ.to_owned())))
}

/// `CT_GraphicalObjectFrame.is_embedded_ole_obj`.
pub fn frame_is_embedded_ole_obj(doc: &Document, frame: NodeId) -> Result<PyVal> {
    val(doc, frame_graphic_data(doc, frame)?, "is_embedded_ole_obj")
}

/// `CT_GraphicalObjectData._oleObj`: the last `p:oleObj` below, in document order.
pub fn ole_obj(doc: &Document, data: NodeId) -> Result<Option<NodeId>> {
    let tag = q("p:oleObj")?;
    let mut stack: Vec<NodeId> = doc.children(data)?.collect::<Vec<_>>();
    stack.reverse();
    let mut found = None;
    while let Some(n) = stack.pop() {
        if doc.kind(n)? != NodeKind::Element {
            continue;
        }
        if doc.name(n)? == tag {
            found = Some(n);
        }
        let mut kids: Vec<NodeId> = doc.children(n)?.collect();
        kids.reverse();
        stack.extend(kids);
    }
    Ok(found)
}

/// `None if self._oleObj is None else self._oleObj.<member>`.
pub fn ole_member(doc: &Document, data: NodeId, member: &str) -> Result<PyVal> {
    match maybe_node(doc, data, "_oleObj")? {
        None => Ok(PyVal::None),
        Some(ole) => val(doc, ole, member),
    }
}

/// `CT_OleObject.is_embedded`: `len(self.xpath("./p:embed")) > 0`.
pub fn ole_is_embedded(doc: &Document, ole: NodeId) -> Result<bool> {
    let tag = q("p:embed")?;
    for c in doc.children(ole)? {
        if doc.kind(c)? == NodeKind::Element && doc.name(c)? == tag {
            return Ok(true);
        }
    }
    Ok(false)
}

#[cfg(test)]
mod tests;
