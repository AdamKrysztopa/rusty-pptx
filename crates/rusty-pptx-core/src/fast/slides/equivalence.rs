//! Whether two master families, or two notes masters with what they reach, are the same package
//! structure: the same content types, the same bytes and the same relationships, the same parts
//! shared in the same places. Package paths are ignored.

use rustc_hash::FxHashMap;

use super::SlideError;
use super::index::{Index, Rel, Target};
use crate::opc::constants::ct;

/// The content types that carry state of one deck: a family that reaches one is never reused.
fn deck_specific(ctype: &str) -> bool {
    matches!(
        ctype,
        ct::PML_SLIDE
            | ct::PML_NOTES_SLIDE
            | ct::PML_PRESENTATION_MAIN
            | ct::PML_TEMPLATE_MAIN
            | ct::PML_SLIDESHOW_MAIN
            | ct::PML_PRES_MACRO_MAIN
            | ct::PML_COMMENTS
            | ct::PML_COMMENT_AUTHORS
            | ct::PML_VIEW_PROPS
            | ct::PML_PRES_PROPS
            | ct::PML_TABLE_STYLES
    )
}

fn same_edge(a: &Rel, b: &Rel) -> bool {
    a.rid == b.rid
        && a.reltype == b.reltype
        && match (&a.target, &b.target) {
            (Target::External(x), Target::External(y)) => x == y,
            (Target::Part(_), Target::Part(_)) => true,
            _ => false,
        }
}

/// The parts of `b` that correspond to the parts of `a`, starting at the roots, or `None`
/// when the two are not the same structure. Nothing is decided by a part's name.
pub(super) fn correspondence(
    a: &Index<'_>,
    root_a: usize,
    b: &Index<'_>,
    root_b: usize,
) -> Result<Option<Vec<(usize, usize)>>, SlideError> {
    let mut forward: FxHashMap<usize, usize> = FxHashMap::default();
    let mut backward: FxHashMap<usize, usize> = FxHashMap::default();
    let mut order: Vec<(usize, usize)> = Vec::new();
    forward.insert(root_a, root_b);
    backward.insert(root_b, root_a);
    order.push((root_a, root_b));
    let mut next = 0;
    while next < order.len() {
        let (pa, pb) = order[next];
        next += 1;
        let (xa, xb) = (&a.parts[pa], &b.parts[pb]);
        if xa.ctype != xb.ctype
            || deck_specific(&xa.ctype)
            || xa.rels.len() != xb.rels.len()
            || a.zip.entries()[xa.member].file_size() != b.zip.entries()[xb.member].file_size()
        {
            return Ok(None);
        }
        for (ra, rb) in xa.rels.iter().zip(&xb.rels) {
            if !same_edge(ra, rb) {
                return Ok(None);
            }
            if let (Target::Part(ta), Target::Part(tb)) = (&ra.target, &rb.target) {
                match (forward.get(ta), backward.get(tb)) {
                    (None, None) => {
                        forward.insert(*ta, *tb);
                        backward.insert(*tb, *ta);
                        order.push((*ta, *tb));
                    }
                    (Some(x), Some(y)) if x == tb && y == ta => {}
                    _ => return Ok(None),
                }
            }
        }
        if a.inflate(pa)?.bytes != b.inflate(pb)?.bytes {
            return Ok(None);
        }
    }
    Ok(Some(order))
}
