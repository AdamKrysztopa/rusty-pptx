//! The hand-written members of upstream's `pptx.oxml.text` element classes. Inner lookups go
//! through the engine's dynamic dispatch, as upstream's `getattr` does, so an element that fails
//! half-way (a run whose text is rejected after its `a:r` was added) is left where upstream leaves it.

use crate::error::{Error, Result};
use crate::oxml::engine::{self, Arg, Ret};
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::BASEOXMLELEMENT;
use crate::shapes::detached;
use crate::xml::{Document, NodeId, NodeKind, QName};

const NSDECLS_A: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";
const NSDECLS_CA: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

/// `CT_TextBody._a_txBody_tmpl()`.
pub const A_TXBODY_TMPL: &str = "<a:txBody xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\">\n  <a:bodyPr/>\n  <a:p/>\n</a:txBody>\n";

/// `CT_TextBody.new_txPr`: the `c:txPr` of a chart object.
pub fn tx_pr_xml() -> String {
    format!(
        "<c:txPr {NSDECLS_CA}>\n  <a:bodyPr/>\n  <a:lstStyle/>\n  <a:p>\n    <a:pPr>\n      <a:defRPr/>\n    </a:pPr>\n  </a:p>\n</c:txPr>\n"
    )
}

fn call(doc: &mut Document, el: NodeId, member: &str, arg: Arg<'_>) -> Result<Ret> {
    engine::call(doc, el, BASEOXMLELEMENT, member, arg)
}

fn call_ref(doc: &Document, el: NodeId, member: &str) -> Result<Ret> {
    engine::call_ref(doc, el, BASEOXMLELEMENT, member)
}

fn maybe(doc: &Document, el: NodeId, member: &str) -> Result<Option<NodeId>> {
    match call_ref(doc, el, member)? {
        Ret::Node(n) | Ret::MaybeNode(Some(n)) => Ok(Some(n)),
        Ret::MaybeNode(None) => Ok(None),
        Ret::Val(PyVal::None) => Ok(None),
        other => Err(Error::Type(format!(
            "expected an element or None, got {other:?}"
        ))),
    }
}

fn nodes(doc: &Document, el: NodeId, member: &str) -> Result<Vec<NodeId>> {
    match call_ref(doc, el, member)? {
        Ret::Nodes(v) => Ok(v),
        other => Err(Error::Type(format!(
            "expected a list of elements, got {other:?}"
        ))),
    }
}

fn val_of(doc: &Document, el: NodeId, member: &str) -> Result<PyVal> {
    match call_ref(doc, el, member)? {
        Ret::Val(v) => Ok(v),
        Ret::MaybeNode(None) => Ok(PyVal::None),
        other => Err(Error::Type(format!("expected a value, got {other:?}"))),
    }
}

fn none_attribute(member: &str) -> Error {
    Error::Attribute(format!("'NoneType' object has no attribute '{member}'"))
}

pub fn not_text(value: &PyVal) -> Error {
    if matches!(value, PyVal::Other { buffer: true, .. }) {
        return Error::Type("cannot use a string pattern on a bytes-like object".into());
    }
    if crate::py::python_minor() < 11 {
        return Error::Type("expected string or bytes-like object".into());
    }
    Error::Type(format!(
        "expected string or bytes-like object, got '{}'",
        type_name(value)
    ))
}

/// The name `re` words its error with: `tp_name` of the type.
fn type_name(value: &PyVal) -> String {
    if let PyVal::Other { tp_name, .. } = value {
        return tp_name.clone();
    }
    let repr = value.type_repr();
    let inner = repr
        .trim_start_matches("<class '")
        .trim_start_matches("<enum '")
        .trim_end_matches("'>");
    inner.rsplit('.').next().unwrap_or(inner).to_owned()
}

// ------------------------------------------------------------------- direct child access

/// The element children of `el` named `q`: what a generated `x_lst` answers.
fn named_children(doc: &Document, el: NodeId, q: QName) -> Result<Vec<NodeId>> {
    let mut out = Vec::new();
    for c in doc.children(el)? {
        if doc.kind(c)? == NodeKind::Element && doc.name(c)? == q {
            out.push(c);
        }
    }
    Ok(out)
}

/// `CT_TextBody.p_lst`.
pub fn p_lst(doc: &Document, body: NodeId) -> Result<Vec<NodeId>> {
    named_children(doc, body, crate::qn!("a:p"))
}

/// `CT_TextParagraph.r_lst`.
pub fn r_lst(doc: &Document, p: NodeId) -> Result<Vec<NodeId>> {
    named_children(doc, p, crate::qn!("a:r"))
}

/// `CT_RegularTextRun.t`, a required child.
fn run_t(doc: &Document, r: NodeId) -> Result<NodeId> {
    doc.first_child_named(r, &crate::qn!("a:t"))?
        .ok_or_else(|| Error::InvalidXml("required ``<a:t>`` child element not present".into()))
}

/// `BaseShapeElement.get_or_add_txBody` when the body exists, which is the case for a shape that
/// holds text.
pub fn existing_tx_body(doc: &Document, sp: NodeId) -> Result<Option<NodeId>> {
    doc.first_child_named(sp, &crate::qn!("p:txBody"))
}

// ------------------------------------------------------------------------------ CT_RegularTextRun

/// `CT_RegularTextRun._escape_ctrl_chars`: each control character except tab and line feed
/// becomes `_xHHHH_`.
pub fn escape_ctrl_chars(s: &str) -> String {
    if !s.bytes().any(|b| matches!(b, 0x00..=0x08 | 0x0B..=0x1F)) {
        return s.to_owned();
    }
    let mut out = String::with_capacity(s.len() + 8);
    for c in s.chars() {
        match c {
            '\x00'..='\x08' | '\x0B'..='\x1F' => out.push_str(&format!("_x{:04X}_", c as u32)),
            c => out.push(c),
        }
    }
    out
}

/// `CT_RegularTextRun._escape_ctrl_chars(value)` for any Python value.
pub fn escape_value(value: &PyVal) -> Result<String> {
    match value {
        PyVal::Str(s) => Ok(escape_ctrl_chars(s)),
        other => Err(not_text(other)),
    }
}

/// `CT_RegularTextRun.text`: `self.t.text or ""`.
pub fn run_text(doc: &Document, r: NodeId) -> Result<String> {
    let t = run_t(doc, r)?;
    Ok(doc.text(t)?.unwrap_or("").to_owned())
}

/// `CT_RegularTextRun.text = value`: the value is escaped before `self.t` is looked up.
pub fn set_run_text(doc: &mut Document, r: NodeId, value: &PyVal) -> Result<()> {
    let escaped = escape_value(value)?;
    set_run_str(doc, r, &escaped)
}

/// What `CT_RegularTextRun.text = value` leaves when `value` is a string lxml refuses (a lone
/// surrogate): escaping takes it, then `self.t.text = ...` empties the text node first.
pub fn clear_run_text(doc: &mut Document, r: NodeId) -> Result<()> {
    let t = run_t(doc, r)?;
    doc.set_text(t, None)
}

fn set_run_str(doc: &mut Document, r: NodeId, escaped: &str) -> Result<()> {
    let t = run_t(doc, r)?;
    doc.set_text(t, Some(escaped))
}

// ----------------------------------------------------------------------------------- paragraph

pub(crate) fn field_text(doc: &Document, fld: NodeId) -> Result<String> {
    Ok(match doc.first_child_named(fld, &crate::qn!("a:t"))? {
        None => String::new(),
        Some(t) => doc.text(t)?.unwrap_or("").to_owned(),
    })
}

fn child_text(doc: &Document, child: NodeId, out: &mut String) -> Result<()> {
    let name = doc.name(child)?;
    if name == crate::qn!("a:r") {
        let t = run_t(doc, child)?;
        out.push_str(doc.text(t)?.unwrap_or(""));
    } else if name == crate::qn!("a:br") {
        out.push('\u{b}');
    } else if let Some(t) = doc.first_child_named(child, &crate::qn!("a:t"))? {
        out.push_str(doc.text(t)?.unwrap_or(""));
    }
    Ok(())
}

fn is_content_child(doc: &Document, c: NodeId) -> Result<bool> {
    if doc.kind(c)? != NodeKind::Element {
        return Ok(false);
    }
    let name = doc.name(c)?;
    Ok(name == crate::qn!("a:r") || name == crate::qn!("a:br") || name == crate::qn!("a:fld"))
}

/// `CT_TextParagraph.content_children`: the `a:r`, `a:br` and `a:fld` children.
pub fn content_children(doc: &Document, p: NodeId) -> Result<Vec<NodeId>> {
    let mut out = Vec::new();
    for c in doc.children(p)? {
        if is_content_child(doc, c)? {
            out.push(c);
        }
    }
    Ok(out)
}

/// `CT_TextParagraph.text`.
pub fn paragraph_text(doc: &Document, p: NodeId) -> Result<String> {
    let mut out = String::new();
    for c in doc.children(p)? {
        if is_content_child(doc, c)? {
            child_text(doc, c, &mut out)?;
        }
    }
    Ok(out)
}

/// `CT_TextParagraph._new_r`.
pub fn new_r(doc: &mut Document) -> Result<NodeId> {
    detached(doc, &format!("<a:r {NSDECLS_A}><a:t/></a:r>"))
}

/// `CT_TextParagraph.add_br`: `self._add_br()`.
pub fn add_br(doc: &mut Document, p: NodeId) -> Result<NodeId> {
    engine::node(call(doc, p, "_add_br", Arg::None)?)
}

/// `CT_TextParagraph.add_r`: `self._add_r()`.
pub fn add_r(doc: &mut Document, p: NodeId) -> Result<NodeId> {
    engine::node(call(doc, p, "_add_r", Arg::None)?)
}

/// `CT_TextParagraph.append_text` for a `str`: runs between line breaks, a break for each
/// `\n` or `\v`.
pub fn append_text(doc: &mut Document, p: NodeId, text: &str) -> Result<()> {
    for (idx, piece) in text.split(['\n', '\u{b}']).enumerate() {
        if idx > 0 {
            add_br(doc, p)?;
        }
        if !piece.is_empty() {
            let r = add_r(doc, p)?;
            set_run_str(doc, r, &escape_ctrl_chars(piece))?;
        }
    }
    Ok(())
}

// ------------------------------------------------------------------------------------- text body

/// `CT_TextBody.clear_content`.
pub fn clear_content(doc: &mut Document, body: NodeId) -> Result<()> {
    for p in nodes(doc, body, "p_lst")? {
        doc.remove(p)?;
    }
    Ok(())
}

/// `CT_TextBody.unclear_content`.
pub fn unclear_content(doc: &mut Document, body: NodeId) -> Result<()> {
    if !nodes(doc, body, "p_lst")?.is_empty() {
        return Ok(());
    }
    engine::node(call(doc, body, "add_p", Arg::None)?).map(drop)
}

/// `CT_TextBody.defRPr`: the `a:defRPr` of the first paragraph, added with its parent.
pub fn def_rpr(doc: &mut Document, body: NodeId) -> Result<NodeId> {
    let p = *nodes(doc, body, "p_lst")?
        .first()
        .ok_or_else(|| Error::Index("list index out of range".into()))?;
    let p_pr = engine::node(call(doc, p, "get_or_add_pPr", Arg::None)?)?;
    engine::node(call(doc, p_pr, "get_or_add_defRPr", Arg::None)?)
}

/// `CT_TextBody.is_empty`.
pub fn is_empty(doc: &Document, body: NodeId) -> Result<bool> {
    let ps = nodes(doc, body, "p_lst")?;
    if ps.len() > 1 {
        return Ok(false);
    }
    let Some(&first) = ps.first() else {
        return Err(Error::InvalidXml(
            "p:txBody must have at least one a:p".into(),
        ));
    };
    Ok(paragraph_text(doc, first)?.is_empty())
}

/// `TextFrame.text = text` after the string is known: clear, then a paragraph per line.
pub fn set_frame_text(doc: &mut Document, body: NodeId, text: &str) -> Result<()> {
    clear_content(doc, body)?;
    for line in text.split('\n') {
        let p = engine::node(call(doc, body, "add_p", Arg::None)?)?;
        append_text(doc, p, line)?;
    }
    Ok(())
}

/// `TextFrame.text`: the paragraphs' text joined with a line feed.
pub fn frame_text(doc: &Document, body: NodeId) -> Result<String> {
    let mut out = String::new();
    for (i, p) in p_lst(doc, body)?.into_iter().enumerate() {
        if i > 0 {
            out.push('\n');
        }
        out.push_str(&paragraph_text(doc, p)?);
    }
    Ok(out)
}

// ----------------------------------------------------------------------------------- properties

/// `CT_TextCharacterProperties._new_gradFill`.
pub fn new_grad_fill(doc: &mut Document) -> Result<NodeId> {
    crate::dml::new_grad_fill(doc)
}

fn spacing_points(doc: &Document, pr: NodeId, member: &str) -> Result<PyVal> {
    let Some(spacing) = maybe(doc, pr, member)? else {
        return Ok(PyVal::None);
    };
    match maybe(doc, spacing, "spcPts")? {
        None => Ok(PyVal::None),
        Some(pts) => val_of(doc, pts, "val"),
    }
}

/// `CT_TextParagraphProperties.line_spacing`.
pub fn line_spacing(doc: &Document, pr: NodeId) -> Result<PyVal> {
    let Some(ln_spc) = maybe(doc, pr, "lnSpc")? else {
        return Ok(PyVal::None);
    };
    if let Some(pts) = maybe(doc, ln_spc, "spcPts")? {
        return val_of(doc, pts, "val");
    }
    match maybe(doc, ln_spc, "spcPct")? {
        Some(pct) => val_of(doc, pct, "val"),
        None => Err(none_attribute("val")),
    }
}

/// `CT_TextParagraphProperties.space_after` (`space_before`): the points spacing of `spcAft`
/// (`spcBef`).
pub fn space(doc: &Document, pr: NodeId, member: &str) -> Result<PyVal> {
    spacing_points(
        doc,
        pr,
        if member == "space_after" {
            "spcAft"
        } else {
            "spcBef"
        },
    )
}

/// `CT_TextParagraphProperties.space_after = value` (`space_before`).
pub fn set_space(doc: &mut Document, pr: NodeId, member: &str, value: &PyVal) -> Result<()> {
    let child = if member == "space_after" {
        "spcAft"
    } else {
        "spcBef"
    };
    call(doc, pr, &format!("_remove_{child}"), Arg::None)?;
    if !matches!(value, PyVal::None) {
        let spacing = engine::node(call(doc, pr, &format!("_add_{child}"), Arg::None)?)?;
        set_spc_pts(doc, spacing, value)?;
    }
    Ok(())
}

/// Remove the other spacing form and return the child whose value will be assigned.
pub fn spacing_value_child(doc: &mut Document, spacing: NodeId, points: bool) -> Result<NodeId> {
    let (remove, get_or_add) = if points {
        ("_remove_spcPct", "get_or_add_spcPts")
    } else {
        ("_remove_spcPts", "get_or_add_spcPct")
    };
    call(doc, spacing, remove, Arg::None)?;
    engine::node(call(doc, spacing, get_or_add, Arg::None)?)
}

/// `CT_TextSpacing.set_spcPts`.
pub fn set_spc_pts(doc: &mut Document, spacing: NodeId, value: &PyVal) -> Result<()> {
    let pts = spacing_value_child(doc, spacing, true)?;
    call(doc, pts, "val", Arg::Value(value)).map(drop)
}

/// `CT_TextSpacing.set_spcPct`.
pub fn set_spc_pct(doc: &mut Document, spacing: NodeId, value: &PyVal) -> Result<()> {
    let pct = spacing_value_child(doc, spacing, false)?;
    call(doc, pct, "val", Arg::Value(value)).map(drop)
}

#[cfg(test)]
mod tests;
