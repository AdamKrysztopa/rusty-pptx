//! `pptx.opc.oxml`: the hand-written members of `CT_Relationship(s)` and `CT_Types`, plus the
//! byte writers the package writer uses for `.rels` and `[Content_Types].xml`. The writers
//! produce exactly what the hand members serialize to (pinned by tests), without building
//! a tree per item.

use super::constants::{ns, rtm};
use crate::error::{Error, Result};
use crate::oxml::PyVal;
use crate::oxml::engine::{self, Arg};
use crate::oxml::schema_generated::CLASSES;
use crate::xml::{Document, NodeId, NodeKind, QName};

pub const CT_NS: &str = ns::OPC_CONTENT_TYPES;
pub const PR_NS: &str = ns::OPC_RELATIONSHIPS;
pub const XML_DECL: &[u8] = b"<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n";

pub(crate) fn child_elements(doc: &Document, el: NodeId, q: &QName) -> Result<Vec<NodeId>> {
    let mut out = Vec::new();
    for c in doc.children(el)? {
        if doc.kind(c)? == NodeKind::Element && doc.name(c)? == *q {
            out.push(c);
        }
    }
    Ok(out)
}

/// `RequiredAttribute.__get__`: the value, or `InvalidXmlError` naming the element's tag.
pub(crate) fn required_attr<'d>(doc: &'d Document, el: NodeId, name: &str) -> Result<&'d str> {
    doc.attr(el, &QName::from_parts(None, name))?
        .ok_or_else(|| {
            let tag = doc.name(el).map(|q| q.clark()).unwrap_or_default();
            Error::InvalidXml(format!(
                "required '{name}' attribute not present on element {tag}"
            ))
        })
}

/// `OptionalAttribute.__get__` for `TargetMode`.
pub(crate) fn target_mode(doc: &Document, el: NodeId) -> Result<&str> {
    Ok(doc
        .attr(el, &QName::from_parts(None, "TargetMode"))?
        .unwrap_or(rtm::INTERNAL))
}

/// The `AttributeError` for reading `member` from an element that is not of the class that
/// declares it: the oxml class the parser built, or lxml's plain element.
pub(crate) fn missing_member(doc: &Document, el: NodeId, member: &str) -> Error {
    let class = engine::class_of(doc, el)
        .ok()
        .flatten()
        .map_or("lxml.etree._Element", |c| CLASSES[c].name);
    Error::Attribute(format!("'{class}' object has no attribute '{member}'"))
}

/// Attribute text as lxml writes it, after lxml's check that the string is XML-compatible.
pub(crate) fn escape_attr(s: &str, out: &mut Vec<u8>) -> Result<()> {
    crate::xml::check_str(s)?;
    crate::xml::escape_attr(s, out);
    Ok(())
}

/// One `<Relationship>` as `_Relationships.xml` adds it.
pub(crate) struct RelItem<'a> {
    pub rid: &'a str,
    pub reltype: &'a str,
    pub target: &'a str,
    pub external: bool,
}

/// `CT_Relationships.new()` + `add_rel` per item + `xml_file_bytes`, written directly.
pub(crate) fn rels_xml<'a>(items: impl IntoIterator<Item = RelItem<'a>>) -> Result<Vec<u8>> {
    let mut out = Vec::with_capacity(512);
    out.extend_from_slice(XML_DECL);
    out.extend_from_slice(b"<Relationships xmlns=\"");
    out.extend_from_slice(PR_NS.as_bytes());
    out.push(b'"');
    let mut any = false;
    for r in items {
        if !any {
            out.push(b'>');
            any = true;
        }
        out.extend_from_slice(b"<Relationship Id=\"");
        escape_attr(r.rid, &mut out)?;
        out.extend_from_slice(b"\" Type=\"");
        escape_attr(r.reltype, &mut out)?;
        out.extend_from_slice(b"\" Target=\"");
        escape_attr(r.target, &mut out)?;
        if r.external {
            out.extend_from_slice(b"\" TargetMode=\"External");
        }
        out.extend_from_slice(b"\"/>");
    }
    if any {
        out.extend_from_slice(b"</Relationships>");
    } else {
        out.extend_from_slice(b"/>");
    }
    Ok(out)
}

fn class_index(name: &str) -> usize {
    CLASSES
        .iter()
        .position(|c| c.name == name)
        .unwrap_or_else(|| panic!("{name} is in the generated schema"))
}

fn set(doc: &mut Document, el: NodeId, class: &str, member: &str, v: &str) -> Result<()> {
    let v = PyVal::Str(v.to_owned());
    engine::call(doc, el, class_index(class), member, Arg::Value(&v)).map(|_| ())
}

/// `CT_Relationships.new()`.
pub fn relationships_new() -> Document {
    Document::parse(format!("<Relationships xmlns=\"{PR_NS}\"/>").as_bytes())
        .expect("well-formed literal")
}

/// `CT_Relationship.new(rId, reltype, target_ref, target_mode)`.
pub fn relationship_new(
    rid: &str,
    reltype: &str,
    target_ref: &str,
    target_mode: &str,
) -> Result<Document> {
    let mut doc = Document::parse(format!("<Relationship xmlns=\"{PR_NS}\"/>").as_bytes())
        .expect("well-formed literal");
    let el = doc.root();
    set(&mut doc, el, "CT_Relationship", "rId", rid)?;
    set(&mut doc, el, "CT_Relationship", "reltype", reltype)?;
    set(&mut doc, el, "CT_Relationship", "target_ref", target_ref)?;
    set(&mut doc, el, "CT_Relationship", "targetMode", target_mode)?;
    Ok(doc)
}

/// `CT_Relationships.add_rel`: the new element is built in `doc` with the same default
/// namespace declaration `CT_Relationship.new` parses, then inserted.
pub fn add_rel(
    doc: &mut Document,
    rels: NodeId,
    rid: &str,
    reltype: &str,
    target: &str,
    is_external: bool,
) -> Result<NodeId> {
    let mode = if is_external {
        rtm::EXTERNAL
    } else {
        rtm::INTERNAL
    };
    let q = QName::from_parts(Some(PR_NS), "Relationship");
    let el = doc.create_with_nsmap(q, &[(None, PR_NS)])?;
    set(doc, el, "CT_Relationship", "rId", rid)?;
    set(doc, el, "CT_Relationship", "reltype", reltype)?;
    set(doc, el, "CT_Relationship", "target_ref", target)?;
    set(doc, el, "CT_Relationship", "targetMode", mode)?;
    engine::call(
        doc,
        rels,
        class_index("CT_Relationships"),
        "_insert_relationship",
        Arg::Child(el),
    )?;
    Ok(el)
}

/// `CT_Relationships.xml_file_bytes`.
pub fn xml_file_bytes(doc: &Document) -> Vec<u8> {
    doc.to_bytes()
}

/// `CT_Types.new()`.
pub fn types_new() -> Document {
    Document::parse(format!("<Types xmlns=\"{CT_NS}\"/>").as_bytes()).expect("well-formed literal")
}

fn add_typed(
    doc: &mut Document,
    el: NodeId,
    member: &str,
    attrs: &[(&str, &str)],
) -> Result<NodeId> {
    let vals: Vec<(&str, PyVal)> = attrs
        .iter()
        .map(|(k, v)| (*k, PyVal::Str((*v).to_owned())))
        .collect();
    engine::node(engine::call(
        doc,
        el,
        class_index("CT_Types"),
        member,
        Arg::Attrs(&vals),
    )?)
}

/// `CT_Types.add_default(ext, content_type)`.
pub fn add_default(
    doc: &mut Document,
    types: NodeId,
    ext: &str,
    content_type: &str,
) -> Result<NodeId> {
    add_typed(
        doc,
        types,
        "_add_default",
        &[("extension", ext), ("contentType", content_type)],
    )
}

/// `CT_Types.add_override(partname, content_type)`.
pub fn add_override(
    doc: &mut Document,
    types: NodeId,
    partname: &str,
    content_type: &str,
) -> Result<NodeId> {
    add_typed(
        doc,
        types,
        "_add_override",
        &[("partName", partname), ("contentType", content_type)],
    )
}
