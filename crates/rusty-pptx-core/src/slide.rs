//! `pptx.oxml.presentation.CT_SlideIdList`, `pptx.oxml.slide.CT_Slide` and the placeholder
//! cloning `_BaseShapes.clone_placeholder` is built from.

use crate::error::{Error, Result};
use crate::oxml::engine;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{
    ct_application_non_visual_drawing_props, ct_background, ct_common_slide_data, ct_placeholder,
    ct_slide, ct_slide_id_list,
};
use crate::py::{PyInt, int_error, parse_int};
use crate::qn;
use crate::shapes;
use crate::xml::adopt;
use crate::xml::{Document, NodeId, NodeKind, QName};

pub const MIN_SLIDE_ID: i128 = 256;
pub const MAX_SLIDE_ID: i128 = 2_147_483_647;

fn q(tag: &str) -> Result<QName> {
    QName::from_prefixed(tag)
}

fn big(i: &PyInt) -> i128 {
    i.saturated()
}

/// `CT_SlideIdList._next_id`; `None` is the `StopIteration` upstream's `next()` raises when every
/// valid id from 256 up is taken in sequence while an id above the maximum is present.
pub fn next_slide_id(doc: &Document, lst: NodeId) -> Result<Option<i128>> {
    let sld_id = q("p:sldId")?;
    let no_ns = QName::from_parts(None, "id");
    let mut used = Vec::new();
    for c in doc.children(lst)? {
        if doc.kind(c)? != NodeKind::Element || doc.name(c)? != sld_id {
            continue;
        }
        if let Some(text) = doc.attr(c, &no_ns)? {
            let n = parse_int(text).ok_or_else(|| Error::Value(int_error(text)))?;
            used.push(big(&n));
        }
    }
    let top = used
        .iter()
        .copied()
        .max()
        .unwrap_or(MIN_SLIDE_ID - 1)
        .max(MIN_SLIDE_ID - 1);
    if let Some(next) = top.checked_add(1).filter(|n| *n <= MAX_SLIDE_ID) {
        return Ok(Some(next));
    }
    let mut valid: Vec<i128> = used
        .into_iter()
        .filter(|id| (MIN_SLIDE_ID..=MAX_SLIDE_ID).contains(id))
        .collect();
    if valid.is_empty() {
        return Ok(Some(MIN_SLIDE_ID));
    }
    valid.sort_unstable();
    Ok((MIN_SLIDE_ID..)
        .zip(valid)
        .find(|(candidate, used)| candidate != used)
        .map(|(candidate, _)| candidate))
}

/// `CT_SlideIdList._add_sldId(id=id, rId=r_id)`, the id coming from `next_slide_id`.
pub fn add_sld_id(doc: &mut Document, lst: NodeId, id: i128, r_id: &str) -> Result<NodeId> {
    ct_slide_id_list::_add_sldId(
        doc,
        lst,
        &[("id", PyVal::int(id)), ("rId", PyVal::Str(r_id.to_owned()))],
    )
}

const NS_A: &str = "http://schemas.openxmlformats.org/drawingml/2006/main";
const NS_P: &str = "http://schemas.openxmlformats.org/presentationml/2006/main";
const NS_R: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";

fn descendants_named(doc: &Document, n: NodeId, q: &QName, out: &mut Vec<NodeId>) -> Result<()> {
    let mut stack: Vec<_> = doc.children(n)?.collect();
    stack.reverse();
    while let Some(c) = stack.pop() {
        if doc.kind(c)? != NodeKind::Element {
            continue;
        }
        if doc.name(c)? == *q {
            out.push(c);
        }
        let start = stack.len();
        stack.extend(doc.children(c)?);
        stack[start..].reverse();
    }
    Ok(())
}

/// `CT_Slide._childTnLst`: the first `./p:timing/p:tnLst/p:par/p:cTn/p:childTnLst`.
pub fn child_tn_lst(doc: &Document, el: NodeId) -> Result<Option<NodeId>> {
    let mut level = vec![el];
    for tag in ["p:timing", "p:tnLst", "p:par", "p:cTn", "p:childTnLst"] {
        let q = q(tag)?;
        let mut next = Vec::new();
        for n in level {
            for c in doc.children(n)? {
                if doc.kind(c)? == NodeKind::Element && doc.name(c)? == q {
                    next.push(c);
                }
            }
        }
        level = next;
    }
    Ok(level.first().copied())
}

/// `CT_Slide._add_childTnLst()`: replaces any `p:timing` and returns the new `p:childTnLst`.
pub fn add_child_tn_lst(doc: &mut Document, el: NodeId) -> Result<NodeId> {
    let timing = ct_slide::get_or_add_timing(doc, el)?;
    doc.remove(timing)?;
    let timing = detached(doc, &child_tn_lst_timing_xml())?;
    ct_slide::_insert_timing(doc, el, timing)?;
    let mut found = Vec::new();
    descendants_named(doc, timing, &q("p:childTnLst")?, &mut found)?;
    found
        .first()
        .copied()
        .ok_or_else(|| Error::Index("list index out of range".to_owned()))
}

/// `CT_Slide.get_or_add_childTnLst()`.
pub fn get_or_add_child_tn_lst(doc: &mut Document, el: NodeId) -> Result<NodeId> {
    match child_tn_lst(doc, el)? {
        Some(n) => Ok(n),
        None => add_child_tn_lst(doc, el),
    }
}

/// `CT_CommonSlideData._change_to_noFill_bg()`: a `p:bg` with no-fill properties.
pub fn change_to_no_fill_bg(doc: &mut Document, c_sld: NodeId) -> Result<NodeId> {
    ct_common_slide_data::_remove_bg(doc, c_sld)?;
    let bg = ct_common_slide_data::get_or_add_bg(doc, c_sld)?;
    let bg_pr = detached(
        doc,
        &format!(
            "<p:bgPr xmlns:a=\"{NS_A}\" xmlns:p=\"{NS_P}\">\n\
             \x20 <a:noFill/>\n\
             \x20 <a:effectLst/>\n\
             </p:bgPr>"
        ),
    )?;
    ct_background::_insert_bgPr(doc, bg, bg_pr)?;
    Ok(bg)
}

/// `CT_CommonSlideData.get_or_add_bgPr()`.
pub fn get_or_add_bg_pr(doc: &mut Document, c_sld: NodeId) -> Result<NodeId> {
    let mut bg = ct_common_slide_data::bg(doc, c_sld)?;
    let has_pr = match bg {
        Some(b) => ct_background::bgPr(doc, b)?.is_some(),
        None => false,
    };
    if !has_pr {
        bg = Some(change_to_no_fill_bg(doc, c_sld)?);
    }
    let bg = bg.ok_or_else(not_a_placeholder)?;
    ct_background::bgPr(doc, bg)?.ok_or_else(|| Error::Attribute("bgPr".to_owned()))
}

fn empty_max_message(minor: u8) -> &'static str {
    if minor >= 12 {
        "max() iterable argument is empty"
    } else {
        "max() arg is an empty sequence"
    }
}

/// `CT_TimeNodeList._next_cTn_id`: one more than the largest `p:cTn/@id` under the slide's
/// `p:timing`.
pub fn next_c_tn_id(doc: &Document) -> Result<PyInt> {
    let root = doc.root();
    let mut ids = Vec::new();
    if doc.name(root)? == q("p:sld")? {
        let (timing, c_tn, id) = (q("p:timing")?, q("p:cTn")?, QName::from_parts(None, "id"));
        for t in doc.children(root)? {
            if doc.kind(t)? != NodeKind::Element || doc.name(t)? != timing {
                continue;
            }
            let mut found = Vec::new();
            descendants_named(doc, t, &c_tn, &mut found)?;
            for n in found {
                if let Some(text) = doc.attr(n, &id)? {
                    ids.push(parse_int(text).ok_or_else(|| Error::Value(int_error(text)))?);
                }
            }
        }
    }
    let mut max: Option<PyInt> = None;
    for i in ids {
        max = match max {
            Some(m) if pyint_cmp(&i, &m) != std::cmp::Ordering::Greater => Some(m),
            _ => Some(i),
        };
    }
    max.map(|m| pyint_succ(&m))
        .ok_or_else(|| Error::Value(empty_max_message(crate::py::python_minor()).to_owned()))
}

/// The template of `CT_TimeNodeList.add_video`, to be filled with `%` as upstream does.
pub const VIDEO_XML_TEMPLATE: &str = "<p:video %s>\n  <p:cMediaNode vol=\"80000\">\n    <p:cTn id=\"%d\" fill=\"hold\" display=\"0\">\n      <p:stCondLst>\n        <p:cond delay=\"indefinite\"/>\n      </p:stCondLst>\n    </p:cTn>\n    <p:tgtEl>\n      <p:spTgt spid=\"%d\"/>\n    </p:tgtEl>\n  </p:cMediaNode>\n</p:video>\n";

/// `nsdecls("p")`.
pub const NSDECLS_P: &str =
    "xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"";

/// The default theme part element: `pptx/templates/theme.xml`.
pub const THEME_XML: &[u8] = include_bytes!("../templates/theme.xml");
pub const NOTES_XML: &[u8] = include_bytes!("../templates/notes.xml");
pub const NOTES_MASTER_XML: &[u8] = include_bytes!("../templates/notesMaster.xml");

/// `CT_Slide._childTnLst_timing_xml()`.
pub fn child_tn_lst_timing_xml() -> String {
    format!(
        "<p:timing xmlns:p=\"{NS_P}\">\n\
         \x20 <p:tnLst>\n\
         \x20   <p:par>\n\
         \x20     <p:cTn id=\"1\" dur=\"indefinite\" restart=\"never\" nodeType=\"tmRoot\">\n\
         \x20       <p:childTnLst/>\n\
         \x20     </p:cTn>\n\
         \x20   </p:par>\n\
         \x20 </p:tnLst>\n\
         </p:timing>"
    )
}

/// `CT_Slide._sld_xml()`.
pub fn sld_xml() -> String {
    format!(
        "<p:sld xmlns:a=\"{NS_A}\" xmlns:p=\"{NS_P}\" xmlns:r=\"{NS_R}\">\n\
         \x20 <p:cSld>\n\
         \x20   <p:spTree>\n\
         \x20     <p:nvGrpSpPr>\n\
         \x20       <p:cNvPr id=\"1\" name=\"\"/>\n\
         \x20       <p:cNvGrpSpPr/>\n\
         \x20       <p:nvPr/>\n\
         \x20     </p:nvGrpSpPr>\n\
         \x20     <p:grpSpPr/>\n\
         \x20   </p:spTree>\n\
         \x20 </p:cSld>\n\
         \x20 <p:clrMapOvr>\n\
         \x20   <a:masterClrMapping/>\n\
         \x20 </p:clrMapOvr>\n\
         </p:sld>"
    )
}

/// `_BaseSlideElement.cSld`: the required `p:cSld` child, on whichever of the slide-like classes
/// `el` is.
pub fn c_sld(doc: &Document, el: NodeId) -> Result<NodeId> {
    let class = engine::class_of(doc, el)?.ok_or_else(|| {
        Error::Attribute("'lxml.etree._Element' object has no attribute 'cSld'".to_owned())
    })?;
    engine::get_required(doc, el, class, "cSld")
}

/// `_BaseSlideElement.spTree`: `cSld.spTree`.
pub fn sp_tree(doc: &Document, el: NodeId) -> Result<NodeId> {
    ct_common_slide_data::spTree(doc, c_sld(doc, el)?)
}

/// `CT_Slide.bg`: `cSld.bg`.
pub fn slide_bg(doc: &Document, el: NodeId) -> Result<Option<NodeId>> {
    ct_common_slide_data::bg(doc, c_sld(doc, el)?)
}

/// `_BaseSlide.name`: `cSld.name`.
pub fn slide_name(doc: &Document, el: NodeId) -> Result<PyVal> {
    ct_common_slide_data::name(doc, c_sld(doc, el)?)
}

/// `cSld.name = value` for a validated value.
pub fn set_slide_name(doc: &mut Document, el: NodeId, value: &PyVal) -> Result<()> {
    let c = c_sld(doc, el)?;
    ct_common_slide_data::set_name(doc, c, value)
}

/// The tags `CT_GroupShape.iter_shape_elms` yields.
const SHAPE_TAGS: [&str; 6] = [
    "p:sp",
    "p:grpSp",
    "p:graphicFrame",
    "p:cxnSp",
    "p:pic",
    "p:contentPart",
];

/// Whether `n` has one of the tags `CT_GroupShape.iter_shape_elms` yields.
pub fn is_shape_elm(doc: &Document, n: NodeId) -> Result<bool> {
    let tags = [
        qn!("p:sp"),
        qn!("p:grpSp"),
        qn!("p:graphicFrame"),
        qn!("p:cxnSp"),
        qn!("p:pic"),
        qn!("p:contentPart"),
    ];
    Ok(tags.contains(&doc.name(n)?))
}

/// The shape factory whose classes a walk's members are asked for: `BaseShapeFactory` or
/// `SlideShapeFactory`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ShapeFactory {
    Base,
    Slide,
}

/// A proxy class one of the two factories answers.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ShapeClass {
    BaseShape,
    Shape,
    GroupShape,
    GraphicFrame,
    Connector,
    Picture,
    Movie,
    SlidePlaceholder,
    PicturePlaceholder,
    ChartPlaceholder,
    TablePlaceholder,
    PlaceholderGraphicFrame,
    PlaceholderPicture,
}

/// The class `factory` makes for `shape`, by the factory's reads in its order; an error is the one
/// the factory raises.
pub fn shape_class(doc: &Document, shape: NodeId, factory: ShapeFactory) -> Result<ShapeClass> {
    if factory == ShapeFactory::Slide {
        shapes::registered(doc, shape, "has_ph_elm")?;
        if ph_element(doc, shape)?.is_some() {
            let name = doc.name(shape)?;
            if name == qn!("p:sp") {
                shapes::registered(doc, shape, "ph_type")?;
                let kind = match shapes::ph_attr(doc, shape, "type")? {
                    PyVal::Enum { member, .. } => member.name,
                    _ => "",
                };
                return Ok(match kind {
                    "BITMAP" | "PICTURE" => ShapeClass::PicturePlaceholder,
                    "CHART" => ShapeClass::ChartPlaceholder,
                    "TABLE" => ShapeClass::TablePlaceholder,
                    _ => ShapeClass::SlidePlaceholder,
                });
            }
            if name == qn!("p:graphicFrame") {
                return Ok(ShapeClass::PlaceholderGraphicFrame);
            }
            if name == qn!("p:pic") {
                return Ok(ShapeClass::PlaceholderPicture);
            }
        }
    }
    let name = doc.name(shape)?;
    Ok(if name == qn!("p:pic") {
        if shapes::has_video_file(doc, shape)? {
            ShapeClass::Movie
        } else {
            ShapeClass::Picture
        }
    } else if name == qn!("p:cxnSp") {
        ShapeClass::Connector
    } else if name == qn!("p:grpSp") {
        ShapeClass::GroupShape
    } else if name == qn!("p:sp") {
        ShapeClass::Shape
    } else if name == qn!("p:graphicFrame") {
        ShapeClass::GraphicFrame
    } else {
        ShapeClass::BaseShape
    })
}

/// One member a walk of a shape tree came to.
#[derive(Debug, PartialEq, Eq)]
pub struct Step {
    pub member: NodeId,
    /// None when no factory was asked, or when the factory raises for this member.
    pub class: Option<ShapeClass>,
    /// The element after the member, which the walk takes next.
    pub next: Option<NodeId>,
}

/// [`member_step`] from `cursor` over the elements that are no members, to the next member, or
/// `None` at the end of the tree.
pub fn walk_step(
    doc: &Document,
    cursor: NodeId,
    ph_only: bool,
    factory: Option<ShapeFactory>,
) -> Result<Option<Step>> {
    let mut at = cursor;
    loop {
        let (member, next) = member_step(doc, at, ph_only)?;
        if member {
            return Ok(Some(Step {
                member: at,
                class: factory.and_then(|f| shape_class(doc, at, f).ok()),
                next,
            }));
        }
        let Some(next) = next else {
            return Ok(None);
        };
        at = next;
    }
}

/// `CT_GroupShape.iter_shape_elms`.
pub fn shape_elms(doc: &Document, sp_tree: NodeId) -> Result<Vec<NodeId>> {
    let tags: Vec<QName> = SHAPE_TAGS.iter().map(|t| q(t)).collect::<Result<_>>()?;
    let mut out = Vec::new();
    for c in doc.children(sp_tree)? {
        if doc.kind(c)? == NodeKind::Element && tags.contains(&doc.name(c)?) {
            out.push(c);
        }
    }
    Ok(out)
}

/// `BaseShapeElement.ph`: the first `./*[1]/p:nvPr/p:ph`.
pub fn ph_element(doc: &Document, shape: NodeId) -> Result<Option<NodeId>> {
    let first = doc
        .children(shape)?
        .find(|c| doc.kind(*c).is_ok_and(|k| k == NodeKind::Element));
    let Some(first) = first else {
        return Ok(None);
    };
    let (nv_pr, ph) = (q("p:nvPr")?, q("p:ph")?);
    for nv in doc.children(first)? {
        if doc.kind(nv)? == NodeKind::Element
            && doc.name(nv)? == nv_pr
            && let Some(found) = doc.first_child_named(nv, &ph)?
        {
            return Ok(Some(found));
        }
    }
    Ok(None)
}

/// The first child element of `n` (what lxml's `iterchildren()` starts at, comments aside).
pub fn first_element_child(doc: &Document, n: NodeId) -> Result<Option<NodeId>> {
    next_element(doc, doc.children(n)?)
}

fn next_element(doc: &Document, mut nodes: impl Iterator<Item = NodeId>) -> Result<Option<NodeId>> {
    for c in nodes.by_ref() {
        if doc.kind(c)? == NodeKind::Element {
            return Ok(Some(c));
        }
    }
    Ok(None)
}

/// One step of `CT_GroupShape.iter_shape_elms` (`iter_ph_elms` when `ph_only`) over a live tree:
/// whether `n` is yielded, and the next child node after it (comments and PIs included, matching
/// lxml's `iterchildren()` resume point).
pub fn member_step(doc: &Document, n: NodeId, ph_only: bool) -> Result<(bool, Option<NodeId>)> {
    let mut member = doc.kind(n)? == NodeKind::Element && is_shape_elm(doc, n)?;
    if member && ph_only {
        if engine::class_of(doc, n)?.is_none() {
            return Err(Error::Attribute(
                "'lxml.etree._Element' object has no attribute 'has_ph_elm'".to_owned(),
            ));
        }
        member = ph_element(doc, n)?.is_some();
    }
    Ok((member, next_sibling_child(doc, n)?))
}

/// One step of `CT_GroupShape.iter_ph_elms` over a live tree: whether `n` is a placeholder
/// shape element, and the child node after it.
pub fn placeholder_step(doc: &Document, n: NodeId) -> Result<(bool, Option<NodeId>)> {
    member_step(doc, n, true)
}

fn next_sibling_child(doc: &Document, n: NodeId) -> Result<Option<NodeId>> {
    if doc.parent(n)?.is_none() {
        return Ok(None);
    }
    doc.next_sibling(n)
}

/// `CT_GroupShape.iter_ph_elms`.
pub fn ph_elms(doc: &Document, sp_tree: NodeId) -> Result<Vec<NodeId>> {
    let mut out = Vec::new();
    for c in doc.children(sp_tree)? {
        let (member, _) = member_step(doc, c, true)?;
        if member {
            out.push(c);
        }
    }
    Ok(out)
}

/// `(ph_type, ph_orient, ph_sz, ph_idx)` of a placeholder shape element.
#[derive(Clone, Debug)]
pub struct PhSpec {
    pub ty: PyVal,
    pub orient: PyVal,
    pub sz: PyVal,
    pub idx: PyVal,
}

fn not_a_placeholder() -> Error {
    Error::Value("not a placeholder shape".to_owned())
}

/// The four placeholder properties, read in upstream's order (`ValueError` if `shape` is not a
/// placeholder).
pub fn ph_spec(doc: &Document, shape: NodeId) -> Result<PhSpec> {
    let ph = ph_element(doc, shape)?.ok_or_else(not_a_placeholder)?;
    Ok(PhSpec {
        ty: ct_placeholder::r#type(doc, ph)?,
        orient: ct_placeholder::orient(doc, ph)?,
        sz: ct_placeholder::sz(doc, ph)?,
        idx: ct_placeholder::idx(doc, ph)?,
    })
}

pub(crate) fn walk_elements(doc: &Document, n: NodeId, out: &mut Vec<NodeId>) -> Result<()> {
    let mut stack = vec![n];
    while let Some(cur) = stack.pop() {
        if doc.kind(cur)? != NodeKind::Element {
            continue;
        }
        out.push(cur);
        let from = stack.len();
        stack.extend(doc.children(cur)?);
        stack[from..].reverse();
    }
    Ok(())
}

/// `str.isdigit()` for the characters a shape id can hold.
pub(crate) fn is_digit_text(s: &str) -> bool {
    !s.is_empty() && s.chars().all(crate::py::isdigit)
}

/// `CT_GroupShape.max_shape_id`: the largest digit-only `@id` anywhere in the document, with
/// Python's arbitrary-size integers.
pub fn max_shape_id(doc: &Document) -> Result<PyInt> {
    let mut all = Vec::new();
    walk_elements(doc, doc.root(), &mut all)?;
    let id = QName::from_parts(None, "id");
    let mut max = PyInt::Small(0);
    for e in all {
        if let Some(text) = doc.attr(e, &id)?.filter(|t| is_digit_text(t)) {
            let n = parse_int(text).ok_or_else(|| Error::Value(int_error(text)))?;
            if pyint_cmp(&n, &max) == std::cmp::Ordering::Greater {
                max = n;
            }
        }
    }
    Ok(max)
}

/// Python's ordering of two `int`s.
pub fn pyint_cmp(a: &PyInt, b: &PyInt) -> std::cmp::Ordering {
    use std::cmp::Ordering::{Equal, Greater, Less};
    match (a, b) {
        (PyInt::Huge { .. }, _) | (_, PyInt::Huge { .. }) => a.cmp_with_huge(b),
        (PyInt::Small(x), PyInt::Small(y)) => x.cmp(y),
        (PyInt::Big(_), PyInt::Small(_)) => {
            if a.is_neg() {
                Less
            } else {
                Greater
            }
        }
        (PyInt::Small(_), PyInt::Big(_)) => pyint_cmp(b, a).reverse(),
        (PyInt::Big(x), PyInt::Big(y)) => match (a.is_neg(), b.is_neg()) {
            (true, false) => Less,
            (false, true) => Greater,
            (neg, _) => {
                let (mx, my) = (x.trim_start_matches('-'), y.trim_start_matches('-'));
                let order = mx.len().cmp(&my.len()).then_with(|| mx.cmp(my));
                match (order, neg) {
                    (Equal, _) => Equal,
                    (o, true) => o.reverse(),
                    (o, false) => o,
                }
            }
        },
    }
}

fn decimal_step(digits: &str, up: bool) -> String {
    let mut out: Vec<u8> = digits.bytes().collect();
    let mut i = out.len();
    loop {
        if i == 0 {
            if up {
                out.insert(0, b'1');
            }
            break;
        }
        i -= 1;
        if up {
            if out[i] == b'9' {
                out[i] = b'0';
            } else {
                out[i] += 1;
                break;
            }
        } else if out[i] == b'0' {
            out[i] = b'9';
        } else {
            out[i] -= 1;
            break;
        }
    }
    String::from_utf8(out).unwrap_or_default()
}

/// `i + 1` for a Python `int`.
pub fn pyint_succ(i: &PyInt) -> PyInt {
    match i {
        PyInt::Small(v) => match v.checked_add(1) {
            Some(n) => PyInt::Small(n),
            None => PyInt::from_decimal(false, &decimal_step(&v.to_string(), true)),
        },
        PyInt::Big(s) => match s.strip_prefix('-') {
            None => PyInt::from_decimal(false, &decimal_step(s, true)),
            Some(mag) => PyInt::from_decimal(true, &decimal_step(mag, false)),
        },
        PyInt::Huge { .. } => i.plus(&PyInt::Small(1)),
    }
}

/// `BaseShapeElement.ph_type` of a shape element (`ValueError` if it is not a placeholder).
pub fn ph_type(doc: &Document, shape: NodeId) -> Result<PyVal> {
    let ph = ph_element(doc, shape)?.ok_or_else(not_a_placeholder)?;
    ct_placeholder::r#type(doc, ph)
}

/// `//p:cNvPr/@name`: every shape name in the document, in document order.
pub fn shape_names(doc: &Document) -> Result<Vec<String>> {
    let mut all = Vec::new();
    walk_elements(doc, doc.root(), &mut all)?;
    let (c_nv_pr, name) = (q("p:cNvPr")?, QName::from_parts(None, "name"));
    let mut out = Vec::new();
    for e in all {
        if doc.name(e)? == c_nv_pr
            && let Some(n) = doc.attr(e, &name)?
        {
            out.push(n.to_owned());
        }
    }
    Ok(out)
}

fn detached(doc: &mut Document, xml: &str) -> Result<NodeId> {
    let mut scratch = Document::parse(xml.as_bytes())?;
    let root = scratch.root();
    let placeholder = scratch.create(QName::from_parts(None, "_"));
    scratch.swap_root(placeholder)?;
    adopt(doc, &mut scratch, root, &mut |_, _| {})
}

/// The placeholder types whose new shape carries a text body.
const TEXT_PLACEHOLDERS: [&str; 5] = ["TITLE", "CENTER_TITLE", "SUBTITLE", "BODY", "OBJECT"];

/// `CT_GroupShape.add_placeholder` (through `CT_Shape.new_placeholder_sp`).
pub fn add_placeholder(
    doc: &mut Document,
    sp_tree: NodeId,
    id: &str,
    name: &str,
    spec: &PhSpec,
) -> Result<NodeId> {
    let sp = detached(
        doc,
        &format!(
            "<p:sp xmlns:a=\"{NS_A}\" xmlns:p=\"{NS_P}\">\n\
             \x20 <p:nvSpPr>\n\
             \x20   <p:cNvPr id=\"{id}\" name=\"{name}\"/>\n\
             \x20   <p:cNvSpPr>\n\
             \x20     <a:spLocks noGrp=\"1\"/>\n\
             \x20   </p:cNvSpPr>\n\
             \x20   <p:nvPr/>\n\
             \x20 </p:nvSpPr>\n\
             \x20 <p:spPr/>\n\
             </p:sp>"
        ),
    )?;
    let nv_sp_pr = doc
        .first_child_named(sp, &q("p:nvSpPr")?)?
        .ok_or_else(not_a_placeholder)?;
    let nv_pr = doc
        .first_child_named(nv_sp_pr, &q("p:nvPr")?)?
        .ok_or_else(not_a_placeholder)?;
    let ph = ct_application_non_visual_drawing_props::get_or_add_ph(doc, nv_pr)?;
    ct_placeholder::set_type(doc, ph, &spec.ty)?;
    ct_placeholder::set_idx(doc, ph, &spec.idx)?;
    ct_placeholder::set_orient(doc, ph, &spec.orient)?;
    ct_placeholder::set_sz(doc, ph, &spec.sz)?;
    let has_text =
        matches!(&spec.ty, PyVal::Enum { member, .. } if TEXT_PLACEHOLDERS.contains(&member.name));
    if has_text {
        let tx = detached(
            doc,
            &format!(
                "<p:txBody xmlns:a=\"{NS_A}\" xmlns:p=\"{NS_P}\">\n\
                 \x20 <a:bodyPr/>\n\
                 \x20 <a:lstStyle/>\n\
                 \x20 <a:p/>\n\
                 </p:txBody>\n"
            ),
        )?;
        doc.append(sp, tx)?;
    }
    doc.insert_in_sequence(sp_tree, sp, &[q("p:extLst")?])?;
    Ok(sp)
}

#[cfg(test)]
mod walk_step_tests {
    use super::*;

    const TREE: &str = concat!(
        r#"<p:spTree xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" "#,
        r#"xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">"#,
        r#"<p:nvGrpSpPr/><p:grpSpPr/>"#,
        r#"<p:sp><p:nvSpPr><p:nvPr/></p:nvSpPr></p:sp>"#,
        r#"<!-- c --><p:extLst/>"#,
        r#"<p:pic><p:nvPicPr><p:nvPr><a:videoFile/></p:nvPr></p:nvPicPr></p:pic>"#,
        r#"<p:pic><p:nvPicPr><p:nvPr/></p:nvPicPr></p:pic>"#,
        r#"<p:cxnSp/><p:grpSp/><p:graphicFrame/><p:contentPart/>"#,
        r#"<p:sp><p:nvSpPr><p:nvPr><p:ph type="pic"/></p:nvPr></p:nvSpPr></p:sp>"#,
        r#"<p:sp><p:nvSpPr><p:nvPr><p:ph type="clipArt"/></p:nvPr></p:nvSpPr></p:sp>"#,
        r#"<p:sp><p:nvSpPr><p:nvPr><p:ph type="chart"/></p:nvPr></p:nvSpPr></p:sp>"#,
        r#"<p:sp><p:nvSpPr><p:nvPr><p:ph type="tbl"/></p:nvPr></p:nvSpPr></p:sp>"#,
        r#"<p:sp><p:nvSpPr><p:nvPr><p:ph/></p:nvPr></p:nvSpPr></p:sp>"#,
        r#"<p:sp><p:nvSpPr><p:nvPr><p:ph type="bogus"/></p:nvPr></p:nvSpPr></p:sp>"#,
        r#"<p:graphicFrame><p:nvGraphicFramePr><p:nvPr><p:ph/></p:nvPr></p:nvGraphicFramePr></p:graphicFrame>"#,
        r#"<p:pic><p:nvPicPr><p:nvPr><p:ph/></p:nvPr></p:nvPicPr></p:pic>"#,
        r#"<p:cxnSp><p:nvCxnSpPr><p:nvPr><p:ph/></p:nvPr></p:nvCxnSpPr></p:cxnSp>"#,
        r#"<p:extLst/></p:spTree>"#,
    );

    fn walk(
        doc: &Document,
        mut cursor: Option<NodeId>,
        ph_only: bool,
        factory: Option<ShapeFactory>,
    ) -> Vec<Step> {
        let mut steps = Vec::new();
        while let Some(at) = cursor {
            let Some(step) = walk_step(doc, at, ph_only, factory).unwrap() else {
                break;
            };
            cursor = step.next;
            steps.push(step);
        }
        steps
    }

    fn tree() -> (Document, Option<NodeId>) {
        let doc = Document::parse(TREE.as_bytes()).unwrap();
        let first = first_element_child(&doc, doc.root()).unwrap();
        (doc, first)
    }

    #[test]
    fn a_step_skips_what_is_no_shape_and_holds_the_next_element() {
        let (doc, first) = tree();
        let steps = walk(&doc, first, false, None);
        let members = shape_elms(&doc, doc.root()).unwrap();
        assert_eq!(steps.iter().map(|s| s.member).collect::<Vec<_>>(), members);
        assert!(steps.iter().all(|s| s.class.is_none()));
        let after_first = doc.kind(steps[0].next.unwrap()).unwrap();
        assert_eq!(after_first, NodeKind::Comment);
        let tail = steps.last().unwrap().next.unwrap();
        assert_eq!(doc.name(tail).unwrap(), q("p:extLst").unwrap());
        assert_eq!(walk_step(&doc, tail, false, None).unwrap(), None);
    }

    // pptx/shapes/shapetree.py:803 (BaseShapeFactory), :844 (_SlidePlaceholderFactory), :863
    // (SlideShapeFactory); probed per class by scn_iter_each_placeholder_kind.
    #[test]
    fn each_factory_classes_each_member_as_python_pptx_does() {
        use ShapeClass::*;
        let (doc, first) = tree();
        let classes = |factory| {
            walk(&doc, first, false, Some(factory))
                .iter()
                .map(|s| s.class)
                .collect::<Vec<_>>()
        };
        let plain = [Shape, Movie, Picture, Connector, GroupShape, GraphicFrame];
        let mut base = plain.map(Some).to_vec();
        base.push(Some(BaseShape));
        base.extend([Some(Shape); 6]);
        base.extend([Some(GraphicFrame), Some(Picture), Some(Connector)]);
        assert_eq!(classes(ShapeFactory::Base), base);
        let mut slide = plain.map(Some).to_vec();
        // `p:contentPart` has no element class: the factory raises, so no class is answered.
        slide.push(None);
        slide.extend([
            Some(PicturePlaceholder),
            Some(PicturePlaceholder),
            Some(ChartPlaceholder),
            Some(TablePlaceholder),
            Some(SlidePlaceholder),
            None,
            Some(PlaceholderGraphicFrame),
            Some(PlaceholderPicture),
            Some(Connector),
        ]);
        assert_eq!(classes(ShapeFactory::Slide), slide);
    }

    #[test]
    fn a_placeholder_walk_raises_for_an_element_without_a_class() {
        let (doc, _) = tree();
        let members = shape_elms(&doc, doc.root()).unwrap();
        let error = walk_step(&doc, members[6], true, None).unwrap_err();
        assert_eq!(
            error.to_string(),
            member_step(&doc, members[6], true).unwrap_err().to_string()
        );
        assert!(error.to_string().contains("has no attribute 'has_ph_elm'"));
        assert_eq!(walk(&doc, Some(members[7]), true, None).len(), 9);
    }

    #[test]
    fn t30b_116_empty_max_message_tracks_python_minor() {
        // Probe max([]): 3.9.25 and 3.11.18 say "arg is an empty sequence";
        // 3.12.16 and 3.13.18 say "iterable argument is empty".
        assert_eq!(empty_max_message(9), "max() arg is an empty sequence");
        assert_eq!(empty_max_message(11), "max() arg is an empty sequence");
        assert_eq!(empty_max_message(12), "max() iterable argument is empty");
        assert_eq!(empty_max_message(13), "max() iterable argument is empty");
    }

    #[test]
    fn t30b_216_placeholder_step_and_ph_elms_raise_on_content_part() {
        let (doc, _) = tree();
        let members = shape_elms(&doc, doc.root()).unwrap();
        let err = placeholder_step(&doc, members[6]).unwrap_err();
        assert!(err.to_string().contains("has no attribute 'has_ph_elm'"));
        let err2 = ph_elms(&doc, doc.root()).unwrap_err();
        assert!(err2.to_string().contains("has no attribute 'has_ph_elm'"));
    }
}

#[cfg(test)]
mod tests;
