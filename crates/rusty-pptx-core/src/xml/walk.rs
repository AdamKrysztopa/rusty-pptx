//! lxml's live walks: each step reads the tree as it is now, so an edit between two steps is
//! seen, as with libxml2's node pointers (`BEGIN_FOR_EACH_ELEMENT_FROM` in `etree_defs.h`).

use super::{Document, NodeId, NodeKind};
use crate::error::Result;

/// The node after `from` in the depth-first walk of the subtree under `stop`. A node that was
/// moved out of that subtree walks on in its new place and ends at the root there.
pub fn next_node(doc: &Document, stop: NodeId, from: NodeId) -> Result<Option<NodeId>> {
    if doc.kind(from)? != NodeKind::Entity
        && let Some(first) = doc.children(from)?.next()
    {
        return Ok(Some(first));
    }
    if from == stop {
        return Ok(None);
    }
    let mut cur = from;
    loop {
        if let Some(next) = doc.next_sibling(cur)? {
            return Ok(Some(next));
        }
        match doc.parent(cur)? {
            Some(p) if p != stop => cur = p,
            _ => return Ok(None),
        }
    }
}

/// The first node after `from` in that walk for which `hit` holds.
pub fn next_match(
    doc: &Document,
    stop: NodeId,
    from: NodeId,
    mut hit: impl FnMut(NodeId) -> Result<bool>,
) -> Result<Option<NodeId>> {
    let mut cur = from;
    while let Some(n) = next_node(doc, stop, cur)? {
        if hit(n)? {
            return Ok(Some(n));
        }
        cur = n;
    }
    Ok(None)
}

/// `from` itself when `hit` holds, else the sibling after it that does.
pub fn sibling_match(
    doc: &Document,
    from: Option<NodeId>,
    mut hit: impl FnMut(NodeId) -> Result<bool>,
) -> Result<Option<NodeId>> {
    let mut cur = from;
    while let Some(n) = cur {
        if hit(n)? {
            return Ok(Some(n));
        }
        cur = doc.next_sibling(n)?;
    }
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tags(doc: &Document, ids: &[NodeId]) -> Vec<String> {
        ids.iter()
            .map(|&n| doc.name(n).unwrap().local().as_str().to_owned())
            .collect()
    }

    fn walk(doc: &Document, stop: NodeId, start: NodeId) -> Vec<NodeId> {
        let mut out = vec![start];
        let mut cur = start;
        while let Some(n) = next_node(doc, stop, cur).unwrap() {
            out.push(n);
            cur = n;
        }
        out
    }

    fn by_local(doc: &Document, name: &str) -> NodeId {
        let mut cur = doc.root();
        loop {
            if doc.name(cur).unwrap().local().as_str() == name {
                return cur;
            }
            cur = next_node(doc, doc.root(), cur)
                .unwrap()
                .unwrap_or_else(|| panic!("no {name}"));
        }
    }

    #[test]
    fn walks_depth_first_and_stops_at_the_top() {
        let doc = Document::parse(b"<r><a><b/><c/></a><d><e/></d></r>").unwrap();
        let all = walk(&doc, doc.root(), doc.root());
        assert_eq!(tags(&doc, &all), ["r", "a", "b", "c", "d", "e"]);
        let a = by_local(&doc, "a");
        assert_eq!(tags(&doc, &walk(&doc, a, a)), ["a", "b", "c"]);
        let c = by_local(&doc, "c");
        assert_eq!(next_node(&doc, a, c).unwrap(), None);
        assert_eq!(
            tags(&doc, &[next_node(&doc, doc.root(), c).unwrap().unwrap()]),
            ["d"]
        );
    }

    #[test]
    fn a_top_without_children_does_not_walk_its_siblings() {
        let doc = Document::parse(b"<r><a/><b/></r>").unwrap();
        let a = by_local(&doc, "a");
        assert_eq!(next_node(&doc, a, a).unwrap(), None);
    }

    #[test]
    fn a_node_outside_the_top_walks_to_the_end_of_its_own_tree() {
        let doc = Document::parse(b"<r><a><b/></a><c/><d/></r>").unwrap();
        let (a, b, c) = (
            by_local(&doc, "a"),
            by_local(&doc, "b"),
            by_local(&doc, "c"),
        );
        assert_eq!(next_node(&doc, c, b).unwrap(), Some(c));
        assert_eq!(next_node(&doc, a, b).unwrap(), None);
    }

    #[test]
    fn sibling_match_starts_at_from() {
        let doc = Document::parse(b"<r><a/><b/><c/></r>").unwrap();
        let (a, c) = (by_local(&doc, "a"), by_local(&doc, "c"));
        let hit = |n| Ok(doc.name(n)?.local().as_str() != "a");
        assert_eq!(
            tags(&doc, &[sibling_match(&doc, Some(a), hit).unwrap().unwrap()]),
            ["b"]
        );
        assert_eq!(sibling_match(&doc, Some(c), |_| Ok(false)).unwrap(), None);
    }
}
