//! The fast path's correctness oracle: parse with both parsers and compare the trees field by
//! field, then the serialized bytes.

use std::fmt::Write;

use super::{Document, NodeId, fast, parse};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FastCheck {
    /// The fast path gave up; the exact parser's result stands.
    Bailed,
    /// Both accepted and built the same tree.
    Equal,
    Mismatch(String),
}

pub fn fast_vs_exact(bytes: &[u8]) -> FastCheck {
    let Some(fast) = fast::parse(bytes) else {
        return FastCheck::Bailed;
    };
    let exact = match parse::parse(bytes) {
        Ok(d) => d,
        Err(e) => return FastCheck::Mismatch(format!("fast path accepted, exact parser: {e}")),
    };
    match compare(&exact, &fast) {
        Ok(()) => FastCheck::Equal,
        Err(m) => FastCheck::Mismatch(m),
    }
}

fn compare(x: &Document, f: &Document) -> Result<(), String> {
    let mut diff = String::new();
    let d = &mut diff;
    if x.xml_version() != f.xml_version() {
        note(d, "version", &x.xml_version(), &f.xml_version());
    }
    if x.declared_encoding() != f.declared_encoding() {
        note(
            d,
            "encoding",
            &x.declared_encoding(),
            &f.declared_encoding(),
        );
    }
    if x.standalone() != f.standalone() {
        note(d, "standalone", &x.standalone(), &f.standalone());
    }
    if x.doctype() != f.doctype() {
        note(d, "doctype", &x.doctype(), &f.doctype());
    }
    let xt: Vec<NodeId> = x.top_level().collect();
    let ft: Vec<NodeId> = f.top_level().collect();
    if xt.len() != ft.len() {
        note(d, "top-level nodes", &xt.len(), &ft.len());
    }
    let xr = xt.iter().position(|&n| n == x.root());
    let fr = ft.iter().position(|&n| n == f.root());
    if xr != fr {
        note(d, "root position", &xr, &fr);
    }
    for (doc, kids) in [(x, &xt), (f, &ft)] {
        links(doc, None, kids, "/", d);
    }
    let mut stack: Vec<(NodeId, NodeId, String)> = xt
        .iter()
        .zip(&ft)
        .enumerate()
        .map(|(i, (&a, &b))| (a, b, format!("/{i}")))
        .collect();
    while let Some((a, b, path)) = stack.pop() {
        if !d.is_empty() {
            break;
        }
        node(x, f, a, b, &path, d);
        let xc: Vec<NodeId> = x.children(a).unwrap().collect();
        let fc: Vec<NodeId> = f.children(b).unwrap().collect();
        links(x, Some(a), &xc, &format!("exact {path}"), d);
        links(f, Some(b), &fc, &format!("fast {path}"), d);
        if xc.len() != fc.len() {
            note(d, &format!("{path} children"), &xc.len(), &fc.len());
            continue;
        }
        for (i, (&c, &e)) in xc.iter().zip(&fc).enumerate() {
            if x.parent(c).unwrap() != Some(a) || f.parent(e).unwrap() != Some(b) {
                note(d, &format!("{path}/{i} parent link"), &(), &());
            }
            stack.push((c, e, format!("{path}/{i}")));
        }
    }
    if d.is_empty() && x.to_bytes() != f.to_bytes() {
        let (xb, fb) = (x.to_bytes(), f.to_bytes());
        let at = xb
            .iter()
            .zip(&fb)
            .position(|(p, q)| p != q)
            .unwrap_or(xb.len().min(fb.len()));
        note(
            d,
            &format!("serialization at byte {at}"),
            &String::from_utf8_lossy(&xb[at.saturating_sub(20)..(at + 40).min(xb.len())]),
            &String::from_utf8_lossy(&fb[at.saturating_sub(20)..(at + 40).min(fb.len())]),
        );
    }
    if diff.is_empty() { Ok(()) } else { Err(diff) }
}

/// The prev, next and last links of `kids` (a document's children in `next` order) agree
/// with that order, so a link the walk does not follow cannot be wrong unnoticed.
fn links(doc: &Document, parent: Option<NodeId>, kids: &[NodeId], at: &str, d: &mut String) {
    for (i, &k) in kids.iter().enumerate() {
        let prev = (i > 0).then(|| kids[i - 1]);
        let next = kids.get(i + 1).copied();
        if doc.prev_sibling(k).unwrap() != prev || doc.next_sibling(k).unwrap() != next {
            note(d, &format!("{at}/{i} sibling links"), &(), &());
        }
    }
    if let Some(p) = parent
        && doc.child_at(p, -1).unwrap() != kids.last().copied()
    {
        note(d, &format!("{at} last child"), &(), &());
    }
}

fn node(x: &Document, f: &Document, a: NodeId, b: NodeId, path: &str, d: &mut String) {
    macro_rules! same {
        ($what:literal, $e:ident) => {{
            let (p, q) = (x.$e(a).unwrap(), f.$e(b).unwrap());
            if p != q {
                note(d, &format!("{path} {}", $what), &p, &q);
            }
        }};
    }
    same!("kind", kind);
    same!("name", name);
    same!("prefix", prefix);
    same!("ns_decls", ns_decls);
    same!("text", text);
    same!("tail", tail);
    same!("document level", is_document_level);
    // `Attr` equality covers name, prefix, value and the raw serialized form
    let (p, q) = (x.attrs(a).unwrap(), f.attrs(b).unwrap());
    if p != q {
        note(d, &format!("{path} attrs"), &p, &q);
    }
    let (p, q) = (x.nsmap_lxml(a).unwrap(), f.nsmap_lxml(b).unwrap());
    if p != q {
        note(d, &format!("{path} nsmap"), &p, &q);
    }
}

fn note(d: &mut String, what: &str, a: &dyn std::fmt::Debug, b: &dyn std::fmt::Debug) {
    let _ = writeln!(d, "{what}: exact {a:?}, fast {b:?}");
}

#[cfg(test)]
mod tests {
    use super::*;

    const XML: &[u8] = b"<r><a/><b/><c/></r>";

    #[test]
    fn broken_sibling_and_last_links_are_reported() {
        let x = parse::parse(XML).unwrap();
        let ok = fast::parse(XML).unwrap();
        assert_eq!(compare(&x, &ok), Ok(()));
        for what in ["prev", "last"] {
            let mut f = fast::parse(XML).unwrap();
            let root = f.root();
            let kids: Vec<NodeId> = f.children(root).unwrap().collect();
            match what {
                "prev" => {
                    let s = f.slot_of(kids[2]).unwrap();
                    f.slots[s as usize].node.prev = f.slot_of(kids[0]).unwrap();
                }
                _ => {
                    let s = f.slot_of(root).unwrap();
                    f.slots[s as usize].node.last = f.slot_of(kids[1]).unwrap();
                }
            }
            assert!(compare(&x, &f).is_err(), "{what} link went unnoticed");
        }
    }
}
