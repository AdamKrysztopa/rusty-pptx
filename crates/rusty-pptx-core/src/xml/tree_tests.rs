//! Expected values come from lxml 6.1.3 / libxml2 2.14.6 running the same edits.

use proptest::prelude::*;

use super::*;
use crate::error::Error;

const DECL: &str = "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n";

fn doc(xml: &str) -> Document {
    Document::parse(xml.as_bytes()).unwrap()
}

fn ser(d: &Document) -> String {
    let out = String::from_utf8(d.to_bytes()).unwrap();
    out.strip_prefix(DECL).unwrap().to_owned()
}

fn node_xml(d: &Document, n: NodeId) -> String {
    let mut out = Vec::new();
    d.serialize_node(n, &mut out).unwrap();
    String::from_utf8(out).unwrap()
}

fn kid(d: &Document, p: NodeId, i: isize) -> NodeId {
    d.child_at(p, i).unwrap().unwrap()
}

fn local(name: &str) -> QName {
    QName::from_parts(None, name)
}

fn is_stale(r: Result<NodeKind>) -> bool {
    matches!(r, Err(Error::Value(m)) if m == "stale node")
}

fn err_msg<T: std::fmt::Debug>(r: Result<T>) -> (String, String) {
    match r {
        Err(Error::Value(m)) => ("ValueError".into(), m),
        Err(Error::Type(m)) => ("TypeError".into(), m),
        Err(Error::Index(m)) => ("IndexError".into(), m),
        Err(e) => panic!("unexpected error {e:?}"),
        Ok(v) => panic!("unexpected success {v:?}"),
    }
}

#[test]
fn append_moves_node() {
    let mut d = doc("<r><a><x/></a><b/></r>");
    let r = d.root();
    let (a, b) = (kid(&d, r, 0), kid(&d, r, 1));
    let x = kid(&d, a, 0);
    d.append(b, x).unwrap();
    assert_eq!(ser(&d), "<r><a/><b><x/></b></r>");
    assert_eq!(d.parent(x).unwrap(), Some(b));
    assert_eq!(d.child_count(a).unwrap(), 0);
    d.append(r, a).unwrap();
    assert_eq!(ser(&d), "<r><b><x/></b><a/></r>");

    let mut d = doc(r#"<r xmlns:a="u"><s><a:t xmlns:a="u"/></s><z/></r>"#);
    let r = d.root();
    let (s, z) = (kid(&d, r, 0), kid(&d, r, 1));
    d.append(z, s).unwrap();
    assert_eq!(ser(&d), r#"<r xmlns:a="u"><z><s><a:t/></s></z></r>"#);
}

#[test]
fn remove_detaches_node_stays_valid_while_pinned() {
    let mut d = doc("<r><a><b/></a>t<c/></r>");
    let r = d.root();
    let a = kid(&d, r, 0);
    let b = kid(&d, a, 0);
    let rev = d.revision();
    d.remove(a).unwrap();
    assert!(d.revision() > rev);
    assert_eq!(ser(&d), "<r><c/></r>");
    assert_eq!(d.parent(a).unwrap(), None);
    assert_eq!(node_xml(&d, a), "<a><b/></a>t");

    let pin = d.pin(b).unwrap();
    d.reclaim();
    assert_eq!(d.parent(b).unwrap(), Some(a));
    assert_eq!(node_xml(&d, a), "<a><b/></a>t");
    drop(pin);
    assert!(d.reclaim() >= 2);
    assert!(is_stale(d.kind(a)));
    assert!(is_stale(d.kind(b)));
    assert_eq!(ser(&d), "<r><c/></r>");

    let mut d = doc(r#"<r xmlns="u"><a/></r>"#);
    let a = kid(&d, d.root(), 0);
    d.remove(a).unwrap();
    assert_eq!(node_xml(&d, a), r#"<ns0:a xmlns:ns0="u"/>"#);
    assert!(
        matches!(d.remove(a), Err(Error::Value(m)) if m == "Element is not a child of this node.")
    );
}

#[test]
fn stale_id_after_reclaim_errors_not_aliases() {
    let mut d = doc("<r/>");
    let r = d.root();
    let old = d.create(local("old"));
    d.append(r, old).unwrap();
    d.remove(old).unwrap();
    d.reclaim();
    assert!(is_stale(d.kind(old)));
    let new = d.create(local("new"));
    assert_eq!(new.slot, old.slot, "the freed slot is reused");
    assert_ne!(new.generation, old.generation);
    assert!(is_stale(d.kind(old)));
    assert!(d.append(r, old).is_err());
    assert!(d.set_attr(old, local("k"), "v").is_err());
    assert!(d.pin(old).is_err());
    assert_eq!(d.name(new).unwrap(), local("new"));
    assert_eq!(ser(&d), "<r/>");
}

#[test]
fn get_or_add_rejects_non_elements_without_allocating_a_child() {
    let mut d = doc("<r><!--comment--><?target value?></r>");
    let root = d.root();
    let count = d.live_node_count();
    for parent in [kid(&d, root, 0), kid(&d, root, 1)] {
        assert!(matches!(
            d.get_or_add(parent, local("x"), &[]),
            Err(Error::Type(_))
        ));
        assert_eq!(d.live_node_count(), count);
    }
}

#[test]
fn generated_get_or_add_rejects_non_elements_without_allocating_a_child() {
    use crate::oxml::{class_for_tag, engine};

    let mut d = doc("<r><!--comment--><?target value?></r>");
    let root = d.root();
    let class = class_for_tag("c:catAx").unwrap();
    let count = d.live_node_count();
    for parent in [kid(&d, root, 0), kid(&d, root, 1)] {
        assert!(matches!(
            engine::call_in(
                &mut d,
                parent,
                class,
                "get_or_add_crosses",
                engine::Arg::None
            ),
            Err(Error::Type(_))
        ));
        assert_eq!(d.live_node_count(), count);
    }
}

#[test]
fn insert_in_sequence_upstream_order() {
    let mut d = doc("<r><c/><b/></r>");
    let r = d.root();
    let x = d.create(local("x"));
    d.insert_in_sequence(r, x, &[local("b"), local("c")])
        .unwrap();
    assert_eq!(ser(&d), "<r><c/><x/><b/></r>");
    let y = d.create(local("y"));
    d.insert_in_sequence(r, y, &[local("zz")]).unwrap();
    assert_eq!(ser(&d), "<r><c/><x/><b/><y/></r>");
    let got = d.get_or_add(r, local("b"), &[]).unwrap();
    assert_eq!(Some(got), d.child_at(r, 2).unwrap());
    let added = d.get_or_add(r, local("w"), &[local("x")]).unwrap();
    assert_eq!(ser(&d), "<r><c/><w/><x/><b/><y/></r>");
    assert_eq!(d.parent(added).unwrap(), Some(r));
}

#[test]
fn deep_copy_fresh_ids() {
    let mut d = doc(r#"<r xmlns:a="u"><a:x k="1" a:m="2"><y/></a:x>tail</r>"#);
    let r = d.root();
    let x = kid(&d, r, 0);
    let y = kid(&d, x, 0);
    let c = d.deep_copy(x).unwrap();
    let cy = kid(&d, c, 0);
    assert_ne!(c, x);
    assert_ne!(cy, y);
    assert_eq!(d.parent(c).unwrap(), None);
    assert!(d.is_document_level(c).unwrap());
    assert_eq!(
        node_xml(&d, c),
        r#"<a:x xmlns:a="u" k="1" a:m="2"><y/></a:x>tail"#
    );
    d.set_attr(c, local("k"), "changed").unwrap();
    d.remove(cy).unwrap();
    assert_eq!(
        ser(&d),
        r#"<r xmlns:a="u"><a:x k="1" a:m="2"><y/></a:x>tail</r>"#
    );
}

#[test]
fn adopt_across_documents_relocates_escaped_handles() {
    let mut a = doc(r#"<a xmlns:p="u"><p:x><y p:k="1"/></p:x></a>"#);
    let mut b = doc(r#"<b xmlns:q="u"/>"#);
    let x = kid(&a, a.root(), 0);
    let y = kid(&a, x, 0);
    let held = a.pin(y).unwrap();
    let mut moves = Vec::new();
    let broot = b.root();
    let nx = adopt_into(&mut b, Place::Append(broot), &mut a, x, &mut |o, n| {
        moves.push((o, n))
    })
    .unwrap();
    assert_eq!(ser(&a), r#"<a xmlns:p="u"/>"#);
    assert_eq!(ser(&b), r#"<b xmlns:q="u"><q:x><y q:k="1"/></q:x></b>"#);
    assert_eq!(moves.len(), 1);
    assert_eq!(moves[0].0, y);
    assert_eq!(b.parent(moves[0].1).unwrap(), Some(nx));
    assert!(is_stale(a.kind(x)));
    assert!(is_stale(a.kind(y)));
    drop(held);

    let mut a = doc(r#"<a xmlns:p="u"><p:x/></a>"#);
    let mut b = doc(r#"<b xmlns:p="v"/>"#);
    let x = kid(&a, a.root(), 0);
    let broot = b.root();
    adopt_into(&mut b, Place::Append(broot), &mut a, x, &mut |_, _| {}).unwrap();
    assert_eq!(ser(&b), r#"<b xmlns:p="v"><ns0:x xmlns:ns0="u"/></b>"#);

    let mut a = doc(r#"<a xmlns:p="u"><p:x/></a>"#);
    let mut b = doc("<b/>");
    let x = kid(&a, a.root(), 0);
    let nx = adopt(&mut b, &mut a, x, &mut |_, _| {}).unwrap();
    assert_eq!(node_xml(&b, nx), r#"<p:x xmlns:p="u"/>"#);
    assert_eq!(b.parent(nx).unwrap(), None);
}

#[test]
fn a_pin_that_moved_does_not_keep_the_table_of_its_first_document() {
    let mut a = doc("<a><x><y/></x></a>");
    let mut b = doc("<b/>");
    let x = kid(&a, a.root(), 0);
    let y = kid(&a, x, 0);
    let held = a.pin(y).unwrap();
    let table = a.pin_table_alive();
    let broot = b.root();
    adopt_into(&mut b, Place::Append(broot), &mut a, x, &mut |_, _| {}).unwrap();
    drop(a);
    assert!(!table());
    assert_eq!(b.name(held.node()).unwrap().clark(), "y");
    drop(held);
}

#[test]
fn reject_append_ancestor_into_descendant_before_mutation() {
    let mut d = doc("<r><a><b/></a><!--c--></r>");
    let r = d.root();
    let a = kid(&d, r, 0);
    let b = kid(&d, a, 0);
    let c = kid(&d, r, 1);
    let rev = d.revision();
    let before = ser(&d);
    let cycle = (
        "ValueError".to_owned(),
        "cannot append parent to itself".to_owned(),
    );
    assert_eq!(err_msg(d.append(b, a)), cycle);
    assert_eq!(err_msg(d.append(a, a)), cycle);
    assert_eq!(err_msg(d.insert(b, 0, r)), cycle);
    assert_eq!(
        err_msg(d.add_next(b, a)),
        (
            "ValueError".into(),
            "cannot add ancestor as sibling, please break cycle first".into()
        )
    );
    let e = d.create(local("e"));
    let rev_after_create = d.revision();
    assert!(rev_after_create >= rev);
    assert_eq!(
        err_msg(d.add_next(r, e)),
        (
            "TypeError".into(),
            "Only processing instructions and comments can be siblings of the root element".into()
        )
    );
    assert_eq!(
        err_msg(d.append(c, e)),
        (
            "TypeError".into(),
            "this element does not have children or attributes".into()
        )
    );
    assert_eq!(d.revision(), rev_after_create);
    assert_eq!(ser(&d), before);

    let mut src = doc("<s><t/></s>");
    let mut dst = doc("<d/>");
    let t = kid(&src, src.root(), 0);
    let (srev, drev) = (src.revision(), dst.revision());
    let droot = dst.root();
    let r = adopt_into(&mut dst, Place::Next(droot), &mut src, t, &mut |_, _| {});
    assert_eq!(err_msg(r).0, "TypeError");
    let sroot = src.root();
    assert!(
        adopt_into(
            &mut dst,
            Place::Append(droot),
            &mut src,
            sroot,
            &mut |_, _| {}
        )
        .is_err()
    );
    assert_eq!((src.revision(), dst.revision()), (srev, drev));
    assert_eq!(
        (ser(&src), ser(&dst)),
        ("<s><t/></s>".into(), "<d/>".into())
    );
    assert_eq!(src.parent(t).unwrap(), Some(src.root()));
}

#[test]
fn tail_moves_with_node() {
    let mut d = doc("<r><a/>ta<b/>tb<c/>tc</r>");
    let r = d.root();
    let (a, b, c) = (kid(&d, r, 0), kid(&d, r, 1), kid(&d, r, 2));
    d.append(r, a).unwrap();
    assert_eq!(ser(&d), "<r><b/>tb<c/>tc<a/>ta</r>");
    d.add_prev(b, c).unwrap();
    assert_eq!(ser(&d), "<r><c/>tc<b/>tb<a/>ta</r>");
    d.insert(r, 1, b).unwrap();
    assert_eq!(ser(&d), "<r><c/>tc<b/>tb<a/>ta</r>");
    d.add_next(b, a).unwrap();
    assert_eq!(ser(&d), "<r><c/>tc<b/>tb<a/>ta</r>");
    d.remove(c).unwrap();
    assert_eq!(ser(&d), "<r><b/>tb<a/>ta</r>");
    assert_eq!(node_xml(&d, c), "<c/>tc");
    assert_eq!(d.tail(c).unwrap(), Some("tc"));

    let mut d = doc("<r><a/></r>");
    let r = d.root();
    let cm = d.create_comment(Some("c")).unwrap();
    d.set_tail(cm, Some("ct")).unwrap();
    d.add_next(r, cm).unwrap();
    assert_eq!(d.tail(cm).unwrap(), None);
    assert_eq!(d.next_sibling(r).unwrap(), Some(cm));
    assert_eq!(ser(&d), "<r><a/></r>");
}

#[test]
fn negative_index_and_slices() {
    fn mk() -> Document {
        doc("<r><a/><b/><c/><d/><e/></r>")
    }
    fn tags(d: &Document, v: &[NodeId]) -> Vec<String> {
        v.iter()
            .map(|&n| d.name(n).unwrap().local().to_string())
            .collect()
    }
    let sl = |start, stop, step| Slice { start, stop, step };

    let mut d = mk();
    let r = d.root();
    let n = d.create(local("n"));
    d.insert(r, -1, n).unwrap();
    assert_eq!(ser(&d), "<r><a/><b/><c/><d/><n/><e/></r>");
    let mut d = mk();
    let r = d.root();
    let n = d.create(local("n"));
    d.insert(r, -100, n).unwrap();
    assert_eq!(ser(&d), "<r><a/><b/><c/><d/><e/><n/></r>");

    let d = mk();
    let r = d.root();
    assert_eq!(
        tags(&d, &d.slice_children(r, sl(None, None, Some(-1))).unwrap()),
        ["e", "d", "c", "b", "a"]
    );
    assert_eq!(
        tags(&d, &d.slice_children(r, sl(Some(-2), None, None)).unwrap()),
        ["d", "e"]
    );
    assert_eq!(
        tags(
            &d,
            &d.slice_children(r, sl(Some(1), None, Some(2))).unwrap()
        ),
        ["b", "d"]
    );
    assert_eq!(d.name(kid(&d, r, -1)).unwrap(), local("e"));
    assert_eq!(d.child_at(r, -6).unwrap(), None);

    let mut d = mk();
    let r = d.root();
    d.delete_slice(r, sl(Some(1), None, Some(2))).unwrap();
    assert_eq!(ser(&d), "<r><a/><c/><e/></r>");
    let mut d = mk();
    let r = d.root();
    d.delete_slice(r, sl(None, None, Some(-2))).unwrap();
    assert_eq!(ser(&d), "<r><b/><d/></r>");

    let mut d = mk();
    let r = d.root();
    let x = d.create(local("x"));
    assert_eq!(
        err_msg(d.replace_slice(r, sl(None, None, Some(2)), &[x])),
        (
            "ValueError".into(),
            "attempt to assign sequence of size 1 to extended slice of size 3".into()
        )
    );
    assert_eq!(ser(&d), "<r><a/><b/><c/><d/><e/></r>");
    assert_eq!(
        err_msg(d.check_slice_assign(r, sl(None, None, Some(2)), 1)),
        (
            "ValueError".into(),
            "attempt to assign sequence of size 1 to extended slice of size 3".into()
        )
    );
    assert!(d.check_slice_assign(r, sl(None, None, Some(2)), 3).is_ok());
    assert!(
        d.check_slice_assign(r, sl(Some(1), Some(2), None), 5)
            .is_ok()
    );
    let y = d.create(local("y"));
    d.replace_slice(r, sl(Some(1), Some(2), None), &[x, y])
        .unwrap();
    assert_eq!(ser(&d), "<r><a/><x/><y/><c/><d/><e/></r>");

    let mut d = mk();
    let r = d.root();
    let new: Vec<NodeId> = ["x", "y", "z"].iter().map(|t| d.create(local(t))).collect();
    d.replace_slice(r, sl(None, None, Some(-2)), &new).unwrap();
    assert_eq!(ser(&d), "<r><z/><b/><y/><d/><x/></r>");

    let mut d = mk();
    let r = d.root();
    let a = kid(&d, r, 0);
    let y = d.create(local("y"));
    let z = d.create(local("z"));
    d.replace_slice(r, sl(Some(4), Some(1), Some(-1)), &[a, y, z])
        .unwrap();
    assert_eq!(ser(&d), "<r><b/><z/><y/><a/></r>");

    let mut d = mk();
    let r = d.root();
    let dd = kid(&d, r, 3);
    d.replace_slice(r, sl(None, Some(0), None), &[dd]).unwrap();
    assert_eq!(ser(&d), "<r><d/><a/><b/><c/><e/></r>");
}

#[test]
fn opposing_cross_package_moves() {
    let mut a = doc("<a><x><x1/></x></a>");
    let mut b = doc("<b><y/></b>");
    let (ar, br) = (a.root(), b.root());
    let x = kid(&a, ar, 0);
    let y = kid(&b, br, 0);
    let hx = a.pin(x).unwrap();
    let hy = b.pin(y).unwrap();
    let mut seen = Vec::new();
    let nx = adopt_into(&mut b, Place::Append(br), &mut a, x, &mut |o, n| {
        seen.push((o, n))
    })
    .unwrap();
    let ny = adopt_into(&mut a, Place::Append(ar), &mut b, y, &mut |o, n| {
        seen.push((o, n))
    })
    .unwrap();
    assert_eq!(seen, [(x, nx), (y, ny)]);
    assert_eq!((hx.node(), hy.node()), (nx, ny));
    assert_eq!(ser(&a), "<a><y/></a>");
    assert_eq!(ser(&b), "<b><x><x1/></x></b>");
    assert!(is_stale(a.kind(x)));
    assert!(is_stale(b.kind(y)));

    let back = adopt_into(&mut a, Place::Insert(ar, 0), &mut b, nx, &mut |_, _| {}).unwrap();
    assert_eq!(ser(&a), "<a><x><x1/></x><y/></a>");
    assert_eq!(ser(&b), "<b/>");
    assert!(is_stale(b.kind(nx)));
    assert_eq!(hx.node(), back);
    assert_eq!(a.parent(back).unwrap(), Some(ar));
    assert_eq!(a.kind(ny).unwrap(), NodeKind::Element);
    drop((hx, hy));
    a.reclaim();
    b.reclaim();
    assert_eq!(ser(&a), "<a><x><x1/></x><y/></a>");
}

#[test]
fn churn_100k_bounded_slots() {
    let mut d = doc("<r><keep/></r>");
    let r = d.root();
    let h = d.create(local("h"));
    let held = d.create(local("held"));
    d.append(h, held).unwrap();
    d.append(r, h).unwrap();
    d.remove(h).unwrap();
    let pin = d.pin(held).unwrap();
    for i in 0..100_000 {
        let n = d.create(local("n"));
        let c = d.create(local("c"));
        d.append(n, c).unwrap();
        d.append(r, n).unwrap();
        d.set_attr(n, local("i"), &i.to_string()).unwrap();
        d.remove(n).unwrap();
        d.maybe_reclaim();
    }
    assert!(d.slot_count() < 8192, "{} slots", d.slot_count());
    assert_eq!(d.parent(held).unwrap(), Some(h));
    assert_eq!(node_xml(&d, h), "<h><held/></h>");
    assert_eq!(ser(&d), "<r><keep/></r>");
    drop(pin);
    d.reclaim();
    assert!(is_stale(d.kind(held)));
    assert!(d.live_node_count() <= 2);
}

/// Every link has its mirror, every node reaches a parentless head, and the output re-parses.
/// Names may legitimately change on re-parse: lxml writes a no-namespace child bare under a
/// default namespace, and can rebind a prefix that an inner element redeclares.
fn check_invariants(d: &Document) {
    let n = d.slots.len();
    for (i, slot) in d.slots.iter().enumerate() {
        if slot.generation % 2 == 1 {
            continue;
        }
        let node = &slot.node;
        let me = i as u32;
        if node.next != NIL {
            assert_eq!(d.slots[node.next as usize].node.prev, me);
            assert_eq!(d.slots[node.next as usize].node.parent, node.parent);
        }
        if node.prev != NIL {
            assert_eq!(d.slots[node.prev as usize].node.next, me);
        }
        if node.parent != NIL {
            let p = &d.slots[node.parent as usize];
            assert_eq!(p.generation % 2, 0, "parent is live");
            assert!(!node.top);
            if node.prev == NIL {
                assert_eq!(p.node.first, me);
            }
            if node.next == NIL {
                assert_eq!(p.node.last, me);
            }
        }
        let mut c = node.first;
        let mut steps = 0;
        while c != NIL {
            assert_eq!(d.slots[c as usize].node.parent, me);
            c = d.slots[c as usize].node.next;
            steps += 1;
            assert!(steps <= n);
        }
        let mut up = me;
        let mut steps = 0;
        while d.slots[up as usize].node.parent != NIL {
            up = d.slots[up as usize].node.parent;
            steps += 1;
            assert!(steps <= n, "cycle through {i}");
        }
    }
    let body = ser(d);
    let bytes = format!("<!DOCTYPE r [<!ENTITY e \"v\">]>{body}").into_bytes();
    Document::parse(&bytes).unwrap_or_else(|e| panic!("{e}: {body}"));
}

#[derive(Clone, Debug)]
enum Op {
    Append(usize, usize),
    Insert(usize, isize, usize),
    AddNext(usize, usize),
    AddPrev(usize, usize),
    Remove(usize),
    Copy(usize),
    Create(usize),
    SetAttr(usize, usize),
    Text(usize, bool),
    Tail(usize, bool),
    DelSlice(usize, isize, isize),
    Drop(usize),
    Reclaim,
}

const TAGS: &[(&str, &str)] = &[
    ("", "e"),
    ("u", "e"),
    ("v", "f"),
    ("http://schemas.openxmlformats.org/drawingml/2006/main", "t"),
];

fn op() -> impl Strategy<Value = Op> {
    let h = 0..64usize;
    prop_oneof![
        (h.clone(), h.clone()).prop_map(|(a, b)| Op::Append(a, b)),
        (h.clone(), -4..4isize, h.clone()).prop_map(|(a, i, b)| Op::Insert(a, i, b)),
        (h.clone(), h.clone()).prop_map(|(a, b)| Op::AddNext(a, b)),
        (h.clone(), h.clone()).prop_map(|(a, b)| Op::AddPrev(a, b)),
        h.clone().prop_map(Op::Remove),
        h.clone().prop_map(Op::Copy),
        (0..TAGS.len()).prop_map(Op::Create),
        (h.clone(), 0..TAGS.len()).prop_map(|(a, t)| Op::SetAttr(a, t)),
        (h.clone(), any::<bool>()).prop_map(|(a, b)| Op::Text(a, b)),
        (h.clone(), any::<bool>()).prop_map(|(a, b)| Op::Tail(a, b)),
        (h.clone(), -3..3isize, -2..3isize).prop_map(|(a, s, t)| Op::DelSlice(a, s, t)),
        h.prop_map(Op::Drop),
        Just(Op::Reclaim),
    ]
}

const SEED: &str = r#"<!DOCTYPE r [<!ENTITY e "v">]><r xmlns="u" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:b="v"><a:x b:k="1">t<y/>&e;<!--c--><?p d?></a:x>tail<b:z xmlns:b="v"><w xmlns=""/></b:z></r>"#;

proptest! {
    #![proptest_config(ProptestConfig { cases: 256, ..ProptestConfig::default() })]
    #[test]
    fn random_edit_scripts_preserve_invariants(ops in prop::collection::vec(op(), 1..60)) {
        let mut d = doc(SEED);
        let mut handles: Vec<(NodeId, PinGuard)> = Vec::new();
        let mut stack = vec![d.root()];
        while let Some(n) = stack.pop() {
            handles.push((n, d.pin(n).unwrap()));
            let kids: Vec<NodeId> = d.children(n).unwrap().collect();
            stack.extend(kids.into_iter().rev());
        }
        let pick = |hs: &Vec<(NodeId, PinGuard)>, i: usize| hs[i % hs.len()].0;
        let mut rev = d.revision();
        for op in ops {
            let before = d.revision();
            let res: Result<()> = match op {
                Op::Append(a, b) => d.append(pick(&handles, a), pick(&handles, b)),
                Op::Insert(a, i, b) => d.insert(pick(&handles, a), i, pick(&handles, b)),
                Op::AddNext(a, b) => d.add_next(pick(&handles, a), pick(&handles, b)),
                Op::AddPrev(a, b) => d.add_prev(pick(&handles, a), pick(&handles, b)),
                Op::Remove(a) => d.remove(pick(&handles, a)),
                Op::Copy(a) => d.deep_copy(pick(&handles, a)).map(|c| {
                    handles.push((c, d.pin(c).unwrap()));
                }),
                Op::Create(t) => {
                    let c = d.create(QName::from_parts(Some(TAGS[t].0), TAGS[t].1));
                    handles.push((c, d.pin(c).unwrap()));
                    Ok(())
                }
                Op::SetAttr(a, t) => d.set_attr(
                    pick(&handles, a),
                    QName::from_parts(Some(TAGS[t].0), TAGS[t].1),
                    "v&<\"",
                ),
                Op::Text(a, some) => d.set_text(pick(&handles, a), some.then_some("x")),
                Op::Tail(a, some) => d.set_tail(pick(&handles, a), some.then_some(" ")),
                Op::DelSlice(a, s, t) => d.delete_slice(
                    pick(&handles, a),
                    Slice { start: Some(s), stop: None, step: (t != 0).then_some(t) },
                ),
                Op::Drop(a) => {
                    if handles.len() > 1 {
                        handles.remove(a % handles.len());
                    }
                    Ok(())
                }
                Op::Reclaim => {
                    d.reclaim();
                    Ok(())
                }
            };
            if res.is_ok() && !matches!(op, Op::Drop(_) | Op::Reclaim) {
                prop_assert!(d.revision() > before);
            } else {
                prop_assert_eq!(d.revision(), before);
            }
            prop_assert!(d.revision() >= rev);
            rev = d.revision();
            for (h, _) in &handles {
                prop_assert!(d.kind(*h).is_ok(), "pinned handle went stale");
            }
            check_invariants(&d);
        }
    }
}

#[test]
fn shadowed_prefix_rebinding_matches_lxml() {
    let mut d =
        doc(r#"<b:z xmlns:b="v"><a:x xmlns:a="A" xmlns:ns0="u" b:k="1"><ns0:y/></a:x></b:z>"#);
    let z = d.root();
    let x = kid(&d, z, 0);
    let mut src = doc("<s/>");
    let f = src.create(QName::from_parts(Some("v"), "f"));
    assert_eq!(node_xml(&src, f), r#"<ns0:f xmlns:ns0="v"/>"#);
    let mut f_doc = doc(r#"<ns0:f xmlns:ns0="v"/>"#);
    let fr = f_doc.root();
    let nz = d.create(QName::from_parts(Some("v"), "z2"));
    d.remove(x).unwrap();
    d.append(nz, x).unwrap();
    let nx = adopt_into(&mut f_doc, Place::Append(fr), &mut d, nz, &mut |_, _| {}).unwrap();
    assert_eq!(
        ser(&f_doc),
        r#"<ns0:f xmlns:ns0="v"><ns0:z2><a:x xmlns:a="A" xmlns:ns0="u" ns0:k="1"><ns0:y/></a:x></ns0:z2></ns0:f>"#
    );
    let ax = kid(&f_doc, nx, 0);
    assert_eq!(
        f_doc.attrs(ax).unwrap()[0].name,
        QName::from_parts(Some("v"), "k")
    );
}

#[test]
fn undeclared_default_namespace_in_nsmap() {
    let d = doc(r#"<r xmlns="u" xmlns:a="v"><w xmlns=""/></r>"#);
    let w = kid(&d, d.root(), 0);
    let pairs = d.nsmap_lxml(w).unwrap();
    let lxml: Vec<(Option<&str>, &str)> = pairs
        .iter()
        .map(|(p, u)| (p.as_ref().map(|a| a.as_str()), u.as_str()))
        .collect();
    assert_eq!(lxml, [(None, ""), (Some("a"), "v")]);
    let scope = d.nsmap_in_scope(w).unwrap();
    assert_eq!(scope.get(None), None);
    assert_eq!(scope.get_ref(Some("a")).map(|n| n.uri()), Some("v"));
}

#[test]
fn rejected_text_still_drops_old_text_like_lxml() {
    let mut d = doc("<r><a>t</a>tail<!--c--></r>");
    let a = kid(&d, d.root(), 0);
    let c = kid(&d, d.root(), 1);
    let bad = "x\u{1}";
    assert_eq!(err_msg(d.set_text(a, Some(bad))).0, "ValueError");
    assert_eq!(err_msg(d.set_tail(a, Some(bad))).0, "ValueError");
    assert_eq!(err_msg(d.set_text(c, Some(bad))).0, "ValueError");
    assert_eq!(ser(&d), "<r><a/><!--c--></r>");
}

#[test]
fn ids_from_another_document_error() {
    let a = doc("<a><x/></a>");
    let b = doc("<b><y/></b>");
    let ax = kid(&a, a.root(), 0);
    assert!(matches!(b.kind(ax), Err(Error::Value(m)) if m == "node belongs to another document"));
    let c = a.clone();
    assert!(c.kind(ax).is_err());
    assert_eq!(c.name(kid(&c, c.root(), 0)).unwrap(), local("x"));
}

#[test]
fn pins_follow_adopted_nodes() {
    let mut a = doc("<a><x><y/></x></a>");
    let mut b = doc("<b/>");
    let x = kid(&a, a.root(), 0);
    let y = kid(&a, x, 0);
    let held = a.pin(y).unwrap();
    let twin = held.clone();
    let nx = adopt(&mut b, &mut a, x, &mut |_, _| {}).unwrap();
    let ny = kid(&b, nx, 0);
    assert_eq!(held.node(), ny);
    for _ in 0..3 {
        b.reclaim();
        a.reclaim();
    }
    assert_eq!(b.parent(ny).unwrap(), Some(nx));
    drop(held);
    b.reclaim();
    assert_eq!(b.kind(ny).unwrap(), NodeKind::Element);
    drop(twin);
    assert!(b.reclaim() >= 2);
    assert!(is_stale(b.kind(ny)));
}

#[test]
fn independent_pins_on_one_node_hold_it_until_the_last_is_dropped() {
    let mut d = doc("<r><a><b/></a><c/></r>");
    let a = kid(&d, d.root(), 0);
    d.remove(a).unwrap();
    let mut pins: Vec<_> = (0..4).map(|_| d.pin(a).unwrap()).collect();
    while let Some(pin) = pins.pop() {
        d.reclaim();
        assert_eq!(
            d.kind(a).unwrap(),
            NodeKind::Element,
            "{} pins left",
            pins.len() + 1
        );
        drop(pin);
    }
    assert!(d.reclaim() >= 2);
    assert!(is_stale(d.kind(a)));
}

#[test]
fn a_node_pinned_again_after_its_only_pin_went_is_held_by_the_new_pin() {
    let mut d = doc("<r><a/></r>");
    let a = kid(&d, d.root(), 0);
    d.remove(a).unwrap();
    drop(d.pin(a).unwrap());
    let again = d.pin(a).unwrap();
    d.reclaim();
    assert_eq!(d.kind(a).unwrap(), NodeKind::Element);
    drop(again);
    assert!(d.reclaim() >= 1);
    assert!(is_stale(d.kind(a)));
}

#[test]
fn every_independent_pin_follows_an_adopted_node() {
    let mut a = doc("<a><x><y/></x></a>");
    let mut b = doc("<b/>");
    let x = kid(&a, a.root(), 0);
    let y = kid(&a, x, 0);
    let mut pins: Vec<_> = (0..3).map(|_| a.pin(y).unwrap()).collect();
    let nx = adopt(&mut b, &mut a, x, &mut |_, _| {}).unwrap();
    let ny = kid(&b, nx, 0);
    assert!(pins.iter().all(|p| p.node() == ny));
    while let Some(pin) = pins.pop() {
        b.reclaim();
        assert_eq!(
            b.kind(ny).unwrap(),
            NodeKind::Element,
            "{} pins left",
            pins.len() + 1
        );
        drop(pin);
    }
    assert!(b.reclaim() >= 2);
    assert!(is_stale(b.kind(ny)));
}

#[test]
fn replace_slice_rejects_ancestor_before_touching_tree() {
    let mut d = doc("<r><a><b/><c/></a></r>");
    let r = d.root();
    let a = kid(&d, r, 0);
    let rev = d.revision();
    let one = Slice {
        start: Some(0),
        stop: Some(1),
        step: None,
    };
    assert_eq!(
        err_msg(d.replace_slice(a, one, &[r])),
        ("ValueError".into(), "cannot append parent to itself".into())
    );
    let end = Slice {
        start: Some(5),
        stop: None,
        step: None,
    };
    let x = d.create(local("x"));
    let rev_x = d.revision();
    assert!(rev_x > rev);
    assert!(d.replace_slice(a, end, &[x, r]).is_err());
    assert_eq!(ser(&d), "<r><a><b/><c/></a></r>");
    assert_eq!(d.revision(), rev_x);
    assert_eq!(d.parent(x).unwrap(), None);
}

#[test]
fn cross_document_entity_moves_refused() {
    let mut src = doc(r#"<!DOCTYPE r [<!ENTITY e "v">]><r><a>&e;</a><b k="&e;"/><c/></r>"#);
    let mut dst = doc("<d/>");
    let droot = dst.root();
    let r = src.root();
    let (a, b, c) = (kid(&src, r, 0), kid(&src, r, 1), kid(&src, r, 2));
    let (srev, drev) = (src.revision(), dst.revision());
    for n in [a, b] {
        let e = err_msg(adopt_into(
            &mut dst,
            Place::Append(droot),
            &mut src,
            n,
            &mut |_, _| {},
        ));
        assert_eq!(
            e,
            (
                "ValueError".into(),
                "cannot move entity references into another document".into()
            )
        );
        assert!(adopt(&mut dst, &mut src, n, &mut |_, _| {}).is_err());
    }
    assert_eq!((src.revision(), dst.revision()), (srev, drev));
    adopt_into(&mut dst, Place::Append(droot), &mut src, c, &mut |_, _| {}).unwrap();
    assert_eq!(ser(&dst), "<d><c/></d>");
}

#[test]
fn adopted_xml_id_frees_its_value_in_the_source() {
    let xid = QName::from_parts(Some(super::ns::XML_NS), "id");
    let mut a = doc(r#"<a><x xml:id="i1"/><y/></a>"#);
    let mut b = doc("<b/>");
    let x = kid(&a, a.root(), 0);
    let y = kid(&a, a.root(), 1);
    let broot = b.root();
    let nx = adopt_into(&mut b, Place::Append(broot), &mut a, x, &mut |_, _| {}).unwrap();
    a.set_attr(y, xid.clone(), "i1").unwrap();
    let vdoc = |d: &Document, n: NodeId| d.slots[d.slot_of(n).unwrap() as usize].node.vdoc;
    let ys = a.slot_of(y).unwrap();
    assert_eq!(a.id_lookup(vdoc(&a, y), "i1"), Some(ys));
    assert_eq!(b.id_lookup(vdoc(&b, nx), "i1"), None);
    b.set_attr(nx, xid, "i2").unwrap();
    assert_eq!(b.id_lookup(vdoc(&b, nx), "i2"), None);
}

#[test]
fn cloned_document_keeps_its_id_table() {
    let xid = QName::from_parts(Some(super::ns::XML_NS), "id");
    let a = doc(r#"<a><x xml:id="i1"/><y/></a>"#);
    let mut c = a.clone();
    let vdoc = c.slots[c.root as usize].node.vdoc;
    let x = kid(&c, c.root(), 0);
    let y = kid(&c, c.root(), 1);
    assert_eq!(c.id_lookup(vdoc, "i1"), Some(c.slot_of(x).unwrap()));
    c.set_attr(y, xid, "i1").unwrap();
    assert_eq!(c.id_lookup(vdoc, "i1"), Some(c.slot_of(x).unwrap()));
}

fn xml_id() -> QName {
    QName::from_parts(Some(super::ns::XML_NS), "id")
}

fn id_holder(d: &Document, n: NodeId, value: &str) -> Option<u32> {
    let vdoc = d.slots[d.slot_of(n).unwrap() as usize].node.vdoc;
    d.id_lookup(vdoc, value)
}

#[test]
fn deep_copy_keeps_the_first_duplicate_xml_id() {
    let mut d = doc(r#"<r><a xml:id="i1"/></r>"#);
    let root = d.root();
    d.set_attr(root, xml_id(), "i1").unwrap();
    let copy = d.deep_copy(root).unwrap();
    let _pin = d.pin(copy).unwrap();
    let copy_root = d.slot_of(copy).unwrap();
    assert_eq!(id_holder(&d, copy, "i1"), Some(copy_root));
}

#[test]
fn moving_an_element_under_a_parent_drops_its_xml_ids() {
    let xml = r#"<r><a/><g><f xml:id="i1"><h xml:id="i2"/></f></g><k/></r>"#;
    let at = |d: &Document, p: &[isize]| p.iter().fold(d.root(), |n, &i| kid(d, n, i));
    let moved = |f: fn(&mut Document, NodeId, NodeId)| {
        let mut d = doc(xml);
        let (a, f_el) = (at(&d, &[0]), at(&d, &[1, 0]));
        f(&mut d, a, f_el);
        d
    };

    let d = moved(|d, a, f| d.append(a, f).unwrap());
    let k = at(&d, &[2]);
    assert_eq!(id_holder(&d, k, "i1"), None);
    assert_eq!(id_holder(&d, k, "i2"), None);

    let mut d = moved(|d, a, f| d.append(a, f).unwrap());
    let (f, k) = (at(&d, &[0, 0]), at(&d, &[2]));
    d.set_attr(f, xml_id(), "i3").unwrap();
    assert_eq!(id_holder(&d, k, "i3"), None);
    d.set_attr(k, xml_id(), "i2").unwrap();
    assert_eq!(id_holder(&d, k, "i2"), d.slot_of(k).ok());

    let mut d = doc(xml);
    let (a, f, k) = (at(&d, &[0]), at(&d, &[1, 0]), at(&d, &[2]));
    d.set_attr(f, xml_id(), "").unwrap();
    d.append(a, f).unwrap();
    d.set_attr(f, xml_id(), "i1").unwrap();
    assert_eq!(id_holder(&d, k, "i1"), d.slot_of(f).ok());

    let d = moved(|d, a, f| d.insert(a, 5, f).unwrap());
    assert_eq!(id_holder(&d, d.root(), "i1"), None);

    let d = moved(|d, a, f| d.add_next(a, f).unwrap());
    let f = at(&d, &[1]);
    assert_eq!(id_holder(&d, d.root(), "i1"), d.slot_of(f).ok());

    let d = moved(|d, _, f| {
        let r = d.root();
        d.insert(r, 0, f).unwrap();
    });
    let f = at(&d, &[0]);
    assert_eq!(id_holder(&d, d.root(), "i1"), d.slot_of(f).ok());
}

#[test]
fn adopted_unregistered_xml_id_attribute_keeps_its_id_type() {
    let mut a = doc(r#"<a><x xml:id="i1"/></a>"#);
    let mut b = doc("<b/>");
    let x = kid(&a, a.root(), 0);
    a.set_attr(x, xml_id(), "").unwrap();
    let broot = b.root();
    let nx = adopt_into(&mut b, Place::Append(broot), &mut a, x, &mut |_, _| {}).unwrap();
    b.set_attr(nx, xml_id(), "i2").unwrap();
    assert_eq!(id_holder(&b, nx, "i2"), b.slot_of(nx).ok());
}

#[test]
fn copied_document_root_stays_reachable_through_a_live_node_of_its_document() {
    let mut d = doc("<r><a/></r>");
    let a = kid(&d, d.root(), 0);
    let copy = d.deep_copy(a).unwrap();
    d.set_attr(copy, xml_id(), "i1").unwrap();
    d.append(copy, a).unwrap();
    d.remove(a).unwrap();
    let pin = d.pin(a).unwrap();
    let copy_slot = d.slot_of(copy).unwrap();
    d.reclaim();
    assert_eq!(id_holder(&d, a, "i1"), Some(copy_slot));
    drop(pin);
    d.reclaim();
    assert!(d.slot_of(copy).is_err());
}

#[test]
fn xml_id_edits_on_a_fast_parsed_document() {
    let xml = br#"<r a="span value"><x/><y k="v"/></r>"#;
    let mut d = Document::parse_fast(xml).expect("fast path takes it");
    let (x, y) = (kid(&d, d.root(), 0), kid(&d, d.root(), 1));
    d.set_attr(x, xml_id(), "i1").unwrap();
    assert_eq!(id_holder(&d, x, "i1"), d.slot_of(x).ok());
    d.set_attr(x, xml_id(), "i2").unwrap();
    assert_eq!(id_holder(&d, x, "i1"), None);
    assert_eq!(id_holder(&d, x, "i2"), d.slot_of(x).ok());
    d.set_attr(y, xml_id(), "i2").unwrap();
    assert_eq!(id_holder(&d, y, "i2"), d.slot_of(x).ok());
    assert!(d.remove_attr(x, &xml_id()).unwrap());
    assert_eq!(id_holder(&d, x, "i2"), None);
    d.set_attr(y, xml_id(), "i3").unwrap();
    d.clear(y, true).unwrap();
    assert_eq!(id_holder(&d, y, "i3"), None);
    assert_eq!(
        d.attr(d.root(), &QName::from_parts(None, "a")).unwrap(),
        Some("span value")
    );
}

#[test]
fn fast_path_leaves_xml_id_and_dtd_documents_to_the_exact_parser() {
    for xml in [
        &br#"<r xml:id="a"/>"#[..],
        br#"<!DOCTYPE r [<!ATTLIST r xml:id ID #IMPLIED>]><r/>"#,
        br#"<!DOCTYPE r [<!ENTITY e "v">]><r>&e;</r>"#,
        br#"<!DOCTYPE r [<!ATTLIST r p:x CDATA "v">]><r xmlns:p="u"/>"#,
        b"<r xmlns:p=\"\"/>",
        br#"<r xmlns:p="u" xmlns:q="u" p:k="1" q:k="2"/>"#,
    ] {
        assert!(Document::parse_fast(xml).is_none(), "{:?}", xml);
    }
}

#[test]
fn swap_root_makes_the_parsed_root_movable_and_a_created_element_the_root() {
    let mut d = doc("<r><a/></r>");
    let r = d.root();
    let placeholder = d.create(local("p"));
    assert_eq!(d.swap_root(placeholder).unwrap(), r);
    assert_eq!(d.root(), placeholder);
    let mut other = doc("<o/>");
    let mut moved = Vec::new();
    let o = other.root();
    let got = adopt_into(&mut other, Place::Append(o), &mut d, r, &mut |a, b| {
        moved.push((a, b))
    });
    assert!(got.is_ok(), "{got:?}");
    assert_eq!(ser(&other), "<o><r><a/></r></o>");
    let mut e = doc("<x/>");
    let fresh = e.create(local("y"));
    let old = e.swap_root(fresh).unwrap();
    assert_eq!(e.root(), fresh);
    assert_eq!(node_xml(&e, old), "<x/>");
    assert!(e.swap_root(old).is_ok());
    let child = e.create(local("k"));
    let top = e.root();
    e.append(top, child).unwrap();
    assert!(e.swap_root(child).is_err());
}

fn pretty(d: &Document, n: NodeId) -> String {
    let mut out = Vec::new();
    d.serialize_node_pretty(n, &mut out).unwrap();
    String::from_utf8(out).unwrap()
}

#[test]
fn pretty_print_follows_libxml2_format_one() {
    let d = doc("<s><c><t/></c></s>");
    assert_eq!(pretty(&d, d.root()), "<s>\n  <c>\n    <t/>\n  </c>\n</s>\n");
    let d = doc("<s><p><r><t>x</t></r><r/></p></s>");
    assert_eq!(
        pretty(&d, d.root()),
        "<s>\n  <p>\n    <r>\n      <t>x</t>\n    </r>\n    <r/>\n  </p>\n</s>\n"
    );
    let d = doc("<s><p>a<r><t/></r></p><q/></s>");
    assert_eq!(
        pretty(&d, d.root()),
        "<s>\n  <p>a<r><t/></r></p>\n  <q/>\n</s>\n"
    );
    let d = doc("<s><!--c--><q/></s>");
    assert_eq!(pretty(&d, d.root()), "<s>\n  <!--c-->\n  <q/>\n</s>\n");
    let d = doc("<s/>");
    assert_eq!(pretty(&d, d.root()), "<s/>\n");
}
