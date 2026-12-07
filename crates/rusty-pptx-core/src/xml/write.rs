//! Serializer matching `etree.tostring(root, encoding="UTF-8", standalone=True)`: the root
//! element only (no prolog siblings, no DOCTYPE), namespace declarations before attributes,
//! both exactly as parsed.

use super::ns::XML_NS;
use super::{Atom, Document, NIL, NodeKind, NsDecl};

pub(crate) fn serialize(doc: &Document, out: &mut Vec<u8>) {
    out.extend_from_slice(b"<?xml version='");
    out.extend_from_slice(doc.version.as_bytes());
    out.extend_from_slice(b"' encoding='UTF-8' standalone='yes'?>\n");
    write_node(doc, doc.root, out);
}

/// libxml2 stops the indent of its `format=1` output at 60 columns.
const MAX_INDENT: usize = 60;

fn indent(level: usize, out: &mut Vec<u8>) {
    out.resize(out.len() + (2 * level).min(MAX_INDENT), b' ');
}

/// libxml2's `format=1` rule: an element's content is laid out one child per line unless it
/// holds text (an element's text, a child's tail, an entity reference), which switches the
/// whole subtree back to inline. lxml keeps a text node for `""`, so an empty string is text.
fn has_text_content(doc: &Document, id: u32) -> bool {
    if doc.has_text(id) {
        return true;
    }
    let mut c = doc.slots[id as usize].node.first;
    while c != NIL {
        let k = &doc.slots[c as usize].node;
        if k.kind == NodeKind::Entity || doc.has_tail(c) {
            return true;
        }
        c = k.next;
    }
    false
}

/// `tostring(node)` with its tail. A nested element is written from `xmlCopyNode(node, 2)`
/// plus `_copyParentNamespaces`: its own name and attributes are re-resolved against the copy,
/// which is where lxml repairs a prefix that an ancestor shadows.
pub(crate) fn write_node(doc: &Document, s: u32, out: &mut Vec<u8>) {
    write_node_with(doc, s, false, out);
}

/// `tostring(node, encoding="unicode", pretty_print=True)`.
pub(crate) fn write_node_pretty(doc: &Document, s: u32, out: &mut Vec<u8>) {
    write_node_with(doc, s, true, out);
}

fn write_node_with(doc: &Document, s: u32, pretty: bool, out: &mut Vec<u8>) {
    let n = &doc.slots[s as usize].node;
    if n.kind != NodeKind::Element || n.parent == NIL {
        write_tree(doc, s, None, pretty, out);
        write_root_tail(doc.tail_of(s), pretty, out);
        return;
    }
    let mut copy = Copy {
        decls: doc.decls_of(s).to_vec(),
    };
    let elem_prefix = n.name.ns().filter(|ns| ns.uri() != XML_NS).map(|ns| {
        if copy.find(n.prefix.clone()).is_some() {
            return n.prefix.clone();
        }
        match doc
            .search_ns(s, n.prefix.clone())
            .map(|(o, p)| decl_uri(doc, o, p))
        {
            Some(Some(href)) => copy.push(n.prefix.clone(), href),
            _ => copy.reconciled(ns.atom(), n.prefix.clone()),
        }
    });
    let mut attr_prefixes = Vec::with_capacity(doc.attrs_of(s).len());
    for a in doc.attrs_of(s) {
        let p = match a.name.ns().filter(|ns| ns.uri() != XML_NS) {
            None => a.prefix.clone(),
            Some(ns) => match copy.find(a.prefix.clone()) {
                Some(href) if href == ns.atom() => a.prefix.clone(),
                Some(_) => copy.reconciled(ns.atom(), a.prefix.clone()),
                None => match doc
                    .search_ns(s, a.prefix.clone())
                    .map(|(o, p)| decl_uri(doc, o, p))
                {
                    Some(Some(href)) => copy.push(a.prefix.clone(), href),
                    _ => None,
                },
            },
        };
        attr_prefixes.push(p);
    }
    let mut p = n.parent;
    while p != NIL {
        let pn = &doc.slots[p as usize].node;
        for d in doc.decls_of(p) {
            if copy.find(d.prefix.clone()).is_none() {
                copy.decls.push(d.clone());
            }
        }
        p = pn.parent;
    }
    let top = Top {
        decls: &copy.decls,
        prefix: elem_prefix.unwrap_or_else(|| n.prefix.clone()),
        attr_prefixes: &attr_prefixes,
    };
    write_tree(doc, s, Some(&top), pretty, out);
    write_root_tail(doc.tail_of(s), pretty, out);
}

/// The tail of the written node goes before the line break pretty printing ended it with.
fn write_root_tail(tail: Option<&str>, pretty: bool, out: &mut Vec<u8>) {
    if pretty && out.last() == Some(&b'\n') && tail.is_some() {
        out.pop();
        write_tail(tail, out);
        out.push(b'\n');
    } else {
        write_tail(tail, out);
    }
}

fn decl_uri(doc: &Document, owner: u32, prefix: Option<Atom>) -> Option<Atom> {
    if owner == NIL {
        return Some(Atom::XML_NS);
    }
    doc.decls_of(owner)
        .iter()
        .find(|d| d.prefix == prefix)
        .map(|d| d.uri.clone())
}

/// The namespace list of the serialization copy (it has no parent).
struct Copy {
    decls: Vec<NsDecl>,
}

impl Copy {
    fn find(&self, prefix: Option<Atom>) -> Option<Atom> {
        if prefix.as_ref().is_some_and(|p| p.as_str() == "xml") {
            return Some(Atom::XML_NS);
        }
        self.decls
            .iter()
            .find(|d| d.prefix == prefix)
            .map(|d| d.uri.clone())
    }

    fn push(&mut self, prefix: Option<Atom>, uri: Atom) -> Option<Atom> {
        self.decls.push(NsDecl {
            prefix: prefix.clone(),
            uri,
        });
        prefix
    }

    /// libxml2 `xmlNewReconciledNs` on the copy: a declaration of `href` already there, else
    /// the prefix (or `default`) with the first free numeric suffix.
    fn reconciled(&mut self, href: Atom, prefix: Option<Atom>) -> Option<Atom> {
        if let Some(d) = self.decls.iter().find(|d| d.uri == href) {
            return d.prefix.clone();
        }
        let base = super::reconcile::reconciled_base(prefix.as_ref().map(Atom::as_str));
        let mut name = base.to_owned();
        let mut counter = 1;
        while self.find(Some(Atom::new(&name))).is_some() {
            if counter > super::reconcile::MAX_RECONCILED_SUFFIX {
                return None;
            }
            name = format!("{base}{counter}");
            counter += 1;
        }
        self.push(Some(Atom::new(&name)), href)
    }
}

/// Overrides for the top element of a written subtree.
struct Top<'a> {
    decls: &'a [NsDecl],
    prefix: Option<Atom>,
    attr_prefixes: &'a [Option<Atom>],
}

fn write_tree(doc: &Document, root: u32, top: Option<&Top<'_>>, pretty: bool, out: &mut Vec<u8>) {
    // (node, closing): an explicit stack keeps deep trees off the call stack
    let mut stack: Vec<(u32, bool)> = vec![(root, false)];
    // per open element: whether its children are laid out one per line, and their depth
    let mut layout: Vec<(bool, usize)> = Vec::new();
    while let Some((id, closing)) = stack.pop() {
        let n = &doc.slots[id as usize].node;
        let over = top.filter(|_| id == root);
        let prefix = over.map_or(n.prefix.as_ref(), |t| t.prefix.as_ref());
        if closing {
            let (laid, depth) = layout.pop().unwrap_or((false, 0));
            if laid {
                indent(depth - 1, out);
            }
            out.extend_from_slice(b"</");
            write_qname(prefix.map(Atom::as_str), n.name.local().as_str(), out);
            out.push(b'>');
            if id != root {
                write_tail(doc.tail_of(id), out);
            }
            if pretty && (id == root || layout.last().is_some_and(|l| l.0)) {
                out.push(b'\n');
            }
            continue;
        }
        let parent_laid = pretty && layout.last().is_some_and(|l| l.0);
        if parent_laid {
            indent(layout.last().map_or(0, |l| l.1), out);
        }
        let end_line = |out: &mut Vec<u8>| {
            if pretty && (id == root || parent_laid) {
                out.push(b'\n');
            }
        };
        match n.kind {
            NodeKind::Element => {
                out.push(b'<');
                write_qname(prefix.map(Atom::as_str), n.name.local().as_str(), out);
                let decls = over.map_or(doc.decls_of(id), |t| t.decls);
                for d in decls {
                    // The `xml` prefix is reserved: libxml2 never writes a declaration of it, so
                    // the output reparses whatever the in-memory map holds.
                    if d.prefix.as_ref().is_some_and(|p| p.as_str() == "xml") {
                        continue;
                    }
                    out.extend_from_slice(b" xmlns");
                    if let Some(p) = &d.prefix {
                        out.push(b':');
                        out.extend_from_slice(p.as_bytes());
                    }
                    out.extend_from_slice(b"=\"");
                    escape_attr(d.uri.as_str(), out);
                    out.push(b'"');
                }
                for (i, a) in doc.attrs_of(id).iter().enumerate() {
                    let ap = over.map_or(a.prefix.as_ref(), |t| t.attr_prefixes[i].as_ref());
                    out.push(b' ');
                    write_qname(ap.map(Atom::as_str), a.name.local().as_str(), out);
                    out.extend_from_slice(b"=\"");
                    match &a.raw {
                        Some(raw) => out.extend_from_slice(raw.as_bytes()),
                        None => escape_attr(&a.value, out),
                    }
                    out.push(b'"');
                }
                if n.first == NIL && !doc.has_text(id) {
                    out.extend_from_slice(b"/>");
                    if id != root {
                        write_tail(doc.tail_of(id), out);
                    }
                    end_line(out);
                    continue;
                }
                out.push(b'>');
                let laid = pretty
                    && (id == root || parent_laid)
                    && !has_text_content(doc, id)
                    && n.first != NIL;
                if laid {
                    out.push(b'\n');
                }
                let depth = layout.last().map_or(1, |l| l.1 + 1);
                layout.push((laid, if id == root { 1 } else { depth }));
                if let Some(t) = doc.text_of(id) {
                    escape_text(t, out);
                }
                stack.push((id, true));
                let mut kids = Vec::new();
                let mut c = n.first;
                while c != NIL {
                    kids.push(c);
                    c = doc.slots[c as usize].node.next;
                }
                stack.extend(kids.into_iter().rev().map(|k| (k, false)));
            }
            NodeKind::Comment => {
                // libxml2 writes nothing for a comment whose content was set to NULL
                if let Some(t) = doc.text_of(id) {
                    out.extend_from_slice(b"<!--");
                    out.extend_from_slice(t.as_bytes());
                    out.extend_from_slice(b"-->");
                }
                if id != root {
                    write_tail(doc.tail_of(id), out);
                }
                end_line(out);
            }
            NodeKind::Pi => {
                out.extend_from_slice(b"<?");
                out.extend_from_slice(n.name.local().as_bytes());
                if let Some(d) = doc.text_of(id) {
                    out.push(b' ');
                    out.extend_from_slice(d.as_bytes());
                }
                out.extend_from_slice(b"?>");
                if id != root {
                    write_tail(doc.tail_of(id), out);
                }
                end_line(out);
            }
            NodeKind::Entity => {
                out.extend_from_slice(doc.text_of(id).unwrap_or("").as_bytes());
                if id != root {
                    write_tail(doc.tail_of(id), out);
                }
            }
        }
    }
}

fn write_qname(prefix: Option<&str>, local: &str, out: &mut Vec<u8>) {
    if let Some(p) = prefix {
        out.extend_from_slice(p.as_bytes());
        out.push(b':');
    }
    out.extend_from_slice(local.as_bytes());
}

fn write_tail(tail: Option<&str>, out: &mut Vec<u8>) {
    if let Some(t) = tail {
        escape_text(t, out);
    }
}

fn escape_text(s: &str, out: &mut Vec<u8>) {
    let b = s.as_bytes();
    let mut start = 0;
    for (i, &c) in b.iter().enumerate() {
        let rep: &[u8] = match c {
            b'&' => b"&amp;",
            b'<' => b"&lt;",
            b'>' => b"&gt;",
            b'\r' => b"&#13;",
            _ => continue,
        };
        out.extend_from_slice(&b[start..i]);
        out.extend_from_slice(rep);
        start = i + 1;
    }
    out.extend_from_slice(&b[start..]);
}

pub(crate) fn escape_attr(s: &str, out: &mut Vec<u8>) {
    let b = s.as_bytes();
    let mut start = 0;
    for (i, &c) in b.iter().enumerate() {
        let rep: &[u8] = match c {
            b'&' => b"&amp;",
            b'<' => b"&lt;",
            b'>' => b"&gt;",
            b'"' => b"&quot;",
            b'\n' => b"&#10;",
            b'\r' => b"&#13;",
            b'\t' => b"&#9;",
            _ => continue,
        };
        out.extend_from_slice(&b[start..i]);
        out.extend_from_slice(rep);
        start = i + 1;
    }
    out.extend_from_slice(&b[start..]);
}

pub(crate) fn escape_attr_into(out: &mut String, s: &str) {
    let mut buf = Vec::with_capacity(s.len());
    escape_attr(s, &mut buf);
    out.push_str(std::str::from_utf8(&buf).expect("escaping keeps UTF-8"));
}

pub(crate) fn escape_attr_owned(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    escape_attr_into(&mut out, s);
    out
}

#[cfg(test)]
mod reconcile_tests {
    use super::*;

    fn copy_with(prefixes: impl Iterator<Item = String>) -> Copy {
        Copy {
            decls: prefixes
                .map(|p| NsDecl {
                    prefix: Some(Atom::new(&p)),
                    uri: Atom::new(&format!("urn:taken:{p}")),
                })
                .collect(),
        }
    }

    #[test]
    fn t30b_020_serialization_copy_cuts_at_twenty_bytes() {
        let mut copy = copy_with(std::iter::empty());
        let made = copy
            .reconciled(Atom::new("urn:new"), Some(Atom::new(&"\u{e9}".repeat(11))))
            .expect("named");
        assert_eq!(made.as_str(), "\u{e9}".repeat(10));
    }

    #[test]
    fn t30b_020_serialization_copy_gives_up_past_1000_collisions() {
        let taken = std::iter::once("p".to_owned()).chain((1..=1000).map(|i| format!("p{i}")));
        let mut copy = copy_with(taken);
        assert_eq!(
            copy.reconciled(Atom::new("urn:new"), Some(Atom::new("p"))),
            None
        );
        let taken = std::iter::once("p".to_owned()).chain((1..=999).map(|i| format!("p{i}")));
        let mut copy = copy_with(taken);
        assert_eq!(
            copy.reconciled(Atom::new("urn:new"), Some(Atom::new("p")))
                .map(|a| a.as_str().to_owned())
                .as_deref(),
            Some("p1000")
        );
    }
}
