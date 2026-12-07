//! Runs generated members the way xmlchemy's closures do: every inner call goes through
//! `getattr(obj, name)`, so a member defined by hand on the element's class (or a base) is
//! used in place of the generated one, and the class is the one `oxml_parser` constructs for
//! the element's tag.

use super::pyval::PyVal;
use super::{AttrDecl, CLASSES, ChildDecl, Default, Op, class_for_tag, overrides};
use crate::error::{Error, Result};
use crate::xml::ns::prefix_for_uri;
use crate::xml::{Document, NodeId, NodeKind, QName};

#[derive(Clone, Debug)]
pub enum Ret {
    Node(NodeId),
    MaybeNode(Option<NodeId>),
    Nodes(Vec<NodeId>),
    Unit,
    Val(PyVal),
}

#[derive(Clone, Copy, Debug)]
pub enum Arg<'a> {
    None,
    Child(NodeId),
    Attrs(&'a [(&'a str, PyVal)]),
    Value(&'a PyVal),
}

#[derive(Clone, Copy)]
pub enum Target {
    Child(&'static ChildDecl, Op),
    Attr(&'static AttrDecl),
    Hand { class: usize, owner: &'static str },
}

/// The `prefix:local` name of `el`'s tag with upstream's prefix for its namespace.
pub fn nsptag(doc: &Document, el: NodeId) -> Result<Option<String>> {
    if doc.kind(el)? != NodeKind::Element {
        return Ok(None);
    }
    let q = doc.name(el)?;
    Ok(q.ns()
        .and_then(|n| prefix_for_uri(n.uri()))
        .map(|p| format!("{p}:{}", q.local().as_str())))
}

/// The element class of `el`, as the parser would construct it.
pub fn class_of(doc: &Document, el: NodeId) -> Result<Option<usize>> {
    Ok(nsptag(doc, el)?.and_then(|t| class_for_tag(&t)))
}

/// The class whose members apply is determined by the element's actual tag.
fn dispatch_class(doc: &Document, el: NodeId, member: &str) -> Result<usize> {
    class_of(doc, el)?.ok_or_else(|| {
        Error::Attribute(format!(
            "'lxml.etree._Element' object has no attribute '{member}'"
        ))
    })
}

/// `getattr(type(obj), member)` over the MRO.
pub fn resolve(class: usize, member: &str) -> Option<Target> {
    for &k in CLASSES[class].mro {
        let c = &CLASSES[k];
        if let Some(i) = c.hand.iter().position(|h| *h == member) {
            return Some(Target::Hand {
                class: k,
                owner: c.hand_owners[i],
            });
        }
        for d in c.children {
            if let Some((_, op)) = d.members.iter().find(|(m, _)| *m == member) {
                return Some(Target::Child(d, *op));
            }
        }
        if let Some(a) = c.attrs.iter().find(|a| a.prop == member) {
            return Some(Target::Attr(a));
        }
    }
    None
}

fn missing(class: usize, member: &str) -> Error {
    Error::Attribute(format!(
        "'{}' object has no attribute '{member}'",
        CLASSES[class].name
    ))
}

fn hand_missing(class: usize, member: &str, owner: &str) -> Error {
    let c = &CLASSES[class];
    Error::NotImplemented(format!(
        "{}.{}.{member} is written by hand upstream and is ported by {owner}",
        c.module, c.name
    ))
}

fn qn(tag: &str) -> Result<QName> {
    QName::from_prefixed(tag)
}

fn children_named(doc: &Document, el: NodeId, q: &QName) -> Result<Vec<NodeId>> {
    Ok(doc
        .children(el)?
        .filter(|&c| {
            doc.kind(c).is_ok_and(|k| k == NodeKind::Element) && doc.name(c).is_ok_and(|n| n == *q)
        })
        .collect())
}

fn first_found_in(doc: &Document, el: NodeId, tags: &[&str]) -> Result<Option<NodeId>> {
    for t in tags {
        if let Some(c) = doc.first_child_named(el, &qn(t)?)? {
            return Ok(Some(c));
        }
    }
    Ok(None)
}

fn suffix<'m>(member: &'m str, prefix: &str) -> &'m str {
    member.strip_prefix(prefix).unwrap_or(member)
}

/// A read-only member of `el` (getter, list, attribute value).
pub fn call_ref(doc: &Document, el: NodeId, _hint: usize, member: &str) -> Result<Ret> {
    let class = dispatch_class(doc, el, member)?;
    call_ref_in(doc, el, class, member)
}

fn call_ref_in(doc: &Document, el: NodeId, class: usize, member: &str) -> Result<Ret> {
    match resolve(class, member).ok_or_else(|| missing(class, member))? {
        Target::Hand { class: k, owner } => overrides::call_ref(doc, el, k, member)
            .unwrap_or_else(|| Err(hand_missing(k, member, owner))),
        Target::Attr(a) => get_attr_value(doc, el, a).map(Ret::Val),
        Target::Child(d, op) => match op {
            Op::Get => Ok(Ret::MaybeNode(doc.first_child_named(el, &qn(d.tag)?)?)),
            Op::ChoiceGet(tag) => Ok(Ret::MaybeNode(doc.first_child_named(el, &qn(tag)?)?)),
            Op::Group => Ok(Ret::MaybeNode(first_found_in(doc, el, d.choices)?)),
            Op::GetRequired => match doc.first_child_named(el, &qn(d.tag)?)? {
                Some(c) => Ok(Ret::Node(c)),
                None => Err(Error::InvalidXml(format!(
                    "required ``<{}>`` child element not present",
                    d.tag
                ))),
            },
            Op::List => Ok(Ret::Nodes(children_named(doc, el, &qn(d.tag)?)?)),
            _ => Err(Error::Type(format!("{member} needs a mutable document"))),
        },
    }
}

/// Any member of `el`, with upstream's argument shape.
pub fn call(
    doc: &mut Document,
    el: NodeId,
    _hint: usize,
    member: &str,
    arg: Arg<'_>,
) -> Result<Ret> {
    let class = dispatch_class(doc, el, member)?;
    call_in(doc, el, class, member, arg)
}

/// [`call`] with the members of `class`, as the Python class of the object has them: an element
/// keeps its Python class when its tag changes, and one made by calling a registered class has a
/// name of no class at all.
pub fn call_in(
    doc: &mut Document,
    el: NodeId,
    class: usize,
    member: &str,
    arg: Arg<'_>,
) -> Result<Ret> {
    let target = resolve(class, member).ok_or_else(|| missing(class, member))?;
    let op = match target {
        Target::Hand { class: k, owner } => {
            return overrides::call(doc, el, k, member, arg)
                .unwrap_or_else(|| Err(hand_missing(k, member, owner)));
        }
        Target::Attr(a) => {
            return match arg {
                Arg::Value(v) => set_attr_value(doc, el, a, v).map(|_| Ret::Unit),
                _ => get_attr_value(doc, el, a).map(Ret::Val),
            };
        }
        Target::Child(_, op) => op,
    };
    let Target::Child(d, _) = target else {
        unreachable!()
    };
    match op {
        Op::Get | Op::ChoiceGet(_) | Op::Group | Op::GetRequired | Op::List => {
            call_ref_in(doc, el, class, member)
        }
        Op::New(tag) => Ok(Ret::Node(doc.create(qn(tag)?))),
        Op::Insert(_) => {
            let Arg::Child(child) = arg else {
                return Err(Error::Type(format!(
                    "{member}() missing 1 required positional argument: 'child'"
                )));
            };
            let succ: Vec<QName> = d.successors.iter().map(|t| qn(t)).collect::<Result<_>>()?;
            doc.insert_in_sequence(el, child, &succ)?;
            Ok(Ret::Node(child))
        }
        Op::Add(_) => {
            doc.check_child_container(el)?;
            let prop = suffix(member, "_add_");
            let child = node(call_in(doc, el, class, &format!("_new_{prop}"), Arg::None)?)?;
            if let Arg::Attrs(attrs) = arg {
                for (k, v) in attrs {
                    set_property(doc, child, k, v)?;
                }
            }
            let inserted = call_in(
                doc,
                el,
                class,
                &format!("_insert_{prop}"),
                Arg::Child(child),
            )?;
            Ok(Ret::Node(node(inserted)?))
        }
        Op::GetOrAdd => {
            let prop = suffix(member, "get_or_add_");
            if let Some(c) = maybe_node(call_ref_in(doc, el, class, prop)?)? {
                return Ok(Ret::Node(c));
            }
            call_in(doc, el, class, &format!("_add_{prop}"), Arg::Attrs(&[]))
        }
        Op::GetOrChangeTo(_) => {
            let prop = suffix(member, "get_or_change_to_");
            if let Some(c) = maybe_node(call_ref_in(doc, el, class, prop)?)? {
                return Ok(Ret::Node(c));
            }
            call_in(doc, el, class, &format!("_remove_{}", d.prop), Arg::None)?;
            call_in(doc, el, class, &format!("_add_{prop}"), Arg::Attrs(&[]))
        }
        Op::PublicAdd => {
            let prop = suffix(member, "add_");
            call_in(doc, el, class, &format!("_add_{prop}"), Arg::Attrs(&[]))
        }
        Op::Remove => {
            remove_all(doc, el, &[d.tag])?;
            Ok(Ret::Unit)
        }
        Op::RemoveGroup => {
            remove_all(doc, el, d.choices)?;
            Ok(Ret::Unit)
        }
    }
}

fn remove_all(doc: &mut Document, el: NodeId, tags: &[&str]) -> Result<()> {
    for t in tags {
        for c in children_named(doc, el, &qn(t)?)? {
            doc.remove(c)?;
        }
    }
    Ok(())
}

pub fn node(r: Ret) -> Result<NodeId> {
    match r {
        Ret::Node(n) | Ret::MaybeNode(Some(n)) => Ok(n),
        other => Err(Error::Type(format!("expected an element, got {other:?}"))),
    }
}

fn maybe_node(r: Ret) -> Result<Option<NodeId>> {
    match r {
        Ret::Node(n) => Ok(Some(n)),
        Ret::MaybeNode(n) => Ok(n),
        Ret::Val(PyVal::None) => Ok(None),
        other => Err(Error::Type(format!(
            "expected an element or None, got {other:?}"
        ))),
    }
}

/// `setattr(child, name, value)` on the class the parser gives the child.
fn set_property(doc: &mut Document, el: NodeId, name: &str, v: &PyVal) -> Result<()> {
    let Some(class) = class_of(doc, el)? else {
        return Err(Error::NoElementAttribute {
            attr: name.into(),
            node: Some(el),
        });
    };
    let read_only = || {
        Error::Attribute(format!(
            "property '{name}' of '{}' object has no setter",
            CLASSES[class].name
        ))
    };
    match resolve(class, name) {
        Some(Target::Attr(attr)) => set_attr_value(doc, el, attr, v),
        Some(Target::Hand { class: owner, .. }) => overrides::set(doc, el, owner, name, v)
            .unwrap_or_else(|| Err(read_only()))
            .map(drop),
        Some(Target::Child(
            _,
            Op::Get | Op::ChoiceGet(_) | Op::Group | Op::GetRequired | Op::List,
        )) => Err(read_only()),
        // Upstream puts other names on the Python proxy.
        _ => Ok(()),
    }
}

pub fn attr_qname(a: &AttrDecl) -> Result<QName> {
    if a.attr.contains(':') {
        qn(a.attr)
    } else {
        Ok(QName::from_parts(None, a.attr))
    }
}

pub fn default_value(d: Default) -> PyVal {
    match d {
        Default::None => PyVal::None,
        Default::Bool(b) => PyVal::Bool(b),
        Default::Int(i) => PyVal::int(i as i128),
        Default::Float(f) => PyVal::Float(f),
        Default::Str(s) => PyVal::Str(s.to_owned()),
        Default::Emu(e) => PyVal::emu(crate::py::PyInt::Small(e as i128)),
        Default::Enum(cls, name) => match cls.members.iter().find(|m| m.name == name) {
            Some(member) => PyVal::Enum { cls, member },
            None => PyVal::None,
        },
    }
}

fn get_attr_value(doc: &Document, el: NodeId, a: &AttrDecl) -> Result<PyVal> {
    match doc.attr(el, &attr_qname(a)?)? {
        Some(s) => a.st.from_xml(s),
        None if a.required => Err(Error::InvalidXml(format!(
            "required '{}' attribute not present on element {}",
            a.attr,
            doc.name(el)?.clark()
        ))),
        None => Ok(default_value(a.default)),
    }
}

fn set_attr_value(doc: &mut Document, el: NodeId, a: &AttrDecl, v: &PyVal) -> Result<()> {
    let q = attr_qname(a)?;
    if !a.required && v.py_eq(&default_value(a.default)) {
        doc.remove_attr(el, &q)?;
        return Ok(());
    }
    let s = a.st.to_xml(v)?;
    doc.set_attr(el, q, &s)
}

macro_rules! typed {
    ($name:ident, $doc:ty, $ret:ty, $conv:ident) => {
        pub fn $name(doc: $doc, el: NodeId, cls: usize, member: &str) -> Result<$ret> {
            $conv(call_ref(doc, el, cls, member)?)
        }
    };
}

fn as_maybe(r: Ret) -> Result<Option<NodeId>> {
    maybe_node(r)
}

fn as_nodes(r: Ret) -> Result<Vec<NodeId>> {
    match r {
        Ret::Nodes(v) => Ok(v),
        other => Err(Error::Type(format!(
            "expected a list of elements, got {other:?}"
        ))),
    }
}

fn as_val(r: Ret) -> Result<PyVal> {
    match r {
        Ret::Val(v) => Ok(v),
        Ret::MaybeNode(None) => Ok(PyVal::None),
        other => Err(Error::Type(format!("expected a value, got {other:?}"))),
    }
}

typed!(get_child, &Document, Option<NodeId>, as_maybe);
typed!(get_required, &Document, NodeId, node);
typed!(list, &Document, Vec<NodeId>, as_nodes);
typed!(get_attr, &Document, PyVal, as_val);

pub fn new_child(doc: &mut Document, el: NodeId, cls: usize, member: &str) -> Result<NodeId> {
    node(call(doc, el, cls, member, Arg::None)?)
}

pub fn insert(
    doc: &mut Document,
    el: NodeId,
    cls: usize,
    member: &str,
    child: NodeId,
) -> Result<NodeId> {
    node(call(doc, el, cls, member, Arg::Child(child))?)
}

pub fn add(
    doc: &mut Document,
    el: NodeId,
    cls: usize,
    member: &str,
    attrs: &[(&str, PyVal)],
) -> Result<NodeId> {
    node(call(doc, el, cls, member, Arg::Attrs(attrs))?)
}

pub fn get_or_add(doc: &mut Document, el: NodeId, cls: usize, member: &str) -> Result<NodeId> {
    node(call(doc, el, cls, member, Arg::None)?)
}

pub fn get_or_change_to(
    doc: &mut Document,
    el: NodeId,
    cls: usize,
    member: &str,
) -> Result<NodeId> {
    node(call(doc, el, cls, member, Arg::None)?)
}

pub fn public_add(doc: &mut Document, el: NodeId, cls: usize, member: &str) -> Result<NodeId> {
    node(call(doc, el, cls, member, Arg::None)?)
}

pub fn remove(doc: &mut Document, el: NodeId, cls: usize, member: &str) -> Result<()> {
    call(doc, el, cls, member, Arg::None).map(|_| ())
}

pub fn set_attr(
    doc: &mut Document,
    el: NodeId,
    cls: usize,
    member: &str,
    value: &PyVal,
) -> Result<()> {
    call(doc, el, cls, member, Arg::Value(value)).map(|_| ())
}
