//! libxml2 `xmlGetNodePath` for the node kinds an element tree holds, which lxml
//! `_ElementTree.getpath` returns.

use super::{Document, NodeId, NodeKind};
use crate::error::Result;

/// The step naming `n`, without its position.
fn step(doc: &Document, n: NodeId) -> Result<String> {
    Ok(match doc.kind(n)? {
        NodeKind::Comment => "comment()".to_owned(),
        NodeKind::Pi => format!(
            "processing-instruction('{}')",
            doc.name(n)?.local().as_str()
        ),
        NodeKind::Entity => doc.name(n)?.local().as_str().to_owned(),
        NodeKind::Element => {
            let name = doc.name(n)?;
            let local_atom = name.local();
            let local = local_atom.as_str();
            match (name.ns(), doc.prefix(n)?) {
                (None, _) => local.to_owned(),
                (Some(_), Some(prefix)) => format!("{}:{local}", prefix.as_str()),
                (Some(_), None) => "*".to_owned(),
            }
        }
    })
}

/// A default-namespace element is `*`, counted among all element siblings; any other node is
/// counted among those of its kind and name, elements also of its prefix.
fn same_step(doc: &Document, n: NodeId, generic: bool, other: NodeId) -> Result<bool> {
    let kind = doc.kind(n)?;
    if doc.kind(other)? != kind {
        return Ok(false);
    }
    Ok(match kind {
        NodeKind::Comment => true,
        NodeKind::Pi | NodeKind::Entity => doc.name(other)?.local() == doc.name(n)?.local(),
        NodeKind::Element => {
            let (a, b) = (doc.name(n)?, doc.name(other)?);
            generic
                || (a.local() == b.local()
                    && a.ns().is_some() == b.ns().is_some()
                    && (a.ns().is_none() || doc.prefix(n)? == doc.prefix(other)?))
        }
    })
}

fn counted(
    doc: &Document,
    n: NodeId,
    generic: bool,
    next: impl Fn(&Document, NodeId) -> Result<Option<NodeId>>,
    first_only: bool,
) -> Result<usize> {
    let mut found = 0;
    let mut cur = next(doc, n)?;
    while let Some(other) = cur {
        if same_step(doc, n, generic, other)? {
            found += 1;
            if first_only {
                break;
            }
        }
        cur = next(doc, other)?;
    }
    Ok(found)
}

/// The absolute path of `n` from the top of the tree that holds it.
pub fn node_path(doc: &Document, n: NodeId) -> Result<String> {
    let mut steps = Vec::new();
    let mut cur = Some(n);
    while let Some(node) = cur {
        let mut text = step(doc, node)?;
        let generic = text == "*";
        let before = counted(doc, node, generic, Document::prev_sibling, false)?;
        if before > 0 || counted(doc, node, generic, Document::next_sibling, true)? > 0 {
            text.push_str(&format!("[{}]", before + 1));
        }
        steps.push(text);
        cur = doc.parent(node)?;
    }
    steps.reverse();
    Ok(format!("/{}", steps.join("/")))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Probe: expected paths printed by lxml 6.1.3 (libxml2 2.14.6) through python-pptx 1.0.2
    /// `parse_xml(ODD).getroottree().getpath(e)`; the same document is `ODD` of
    /// tests/oracle/scenarios/test_parity_roottree.py.
    #[test]
    fn node_paths_match_lxml() {
        let xml = concat!(
            r#"<a:x xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" "#,
            r#"xmlns:b="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns="urn:d">"#,
            r#"<!--c--><y/><y/><a:p/><!--d--><?pi a?><?pj b?><?pi c?>"#,
            r#"<z xmlns="urn:e"/><b:p/><a:q/><a:p/><n xmlns=""/><n xmlns=""><n/></n>"#,
            r#"<y><!--e--><y/></y></a:x>"#,
        );
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let mut paths = Vec::new();
        let mut stack = vec![doc.root()];
        while let Some(n) = stack.pop() {
            paths.push(node_path(&doc, n).unwrap());
            let mut children: Vec<NodeId> = doc.children(n).unwrap().collect();
            children.reverse();
            stack.extend(children);
        }
        assert_eq!(paths, EXPECTED);
    }

    const EXPECTED: &[&str] = &[
        "/a:x",
        "/a:x/comment()[1]",
        "/a:x/*[1]",
        "/a:x/*[2]",
        "/a:x/a:p[1]",
        "/a:x/comment()[2]",
        "/a:x/processing-instruction('pi')[1]",
        "/a:x/processing-instruction('pj')",
        "/a:x/processing-instruction('pi')[2]",
        "/a:x/*[4]",
        "/a:x/b:p",
        "/a:x/a:q",
        "/a:x/a:p[2]",
        "/a:x/n[1]",
        "/a:x/n[2]",
        "/a:x/n[2]/n",
        "/a:x/*[10]",
        "/a:x/*[10]/comment()",
        "/a:x/*[10]/*",
    ];
}
