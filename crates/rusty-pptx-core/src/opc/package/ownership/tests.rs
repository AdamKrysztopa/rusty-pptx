use std::sync::atomic::{AtomicUsize, Ordering};

use rustc_hash::FxHashSet;

use super::super::{Census, Owner, Package, SaveMember};
use super::Hold;
use crate::opc::{PackUri, PartBody, PartId, PartKind};
use crate::xml::Document;

fn name(text: &str) -> PackUri {
    PackUri::new(text).expect("a valid partname")
}

static UNPINNED: AtomicUsize = AtomicUsize::new(0);
static PINNED_WAKE: AtomicUsize = AtomicUsize::new(0);
static CLOSED_WAKE: AtomicUsize = AtomicUsize::new(0);
static MOVING_WAKE: AtomicUsize = AtomicUsize::new(0);
static MOVING_TEST_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn pinned_wake() {
    PINNED_WAKE.fetch_add(1, Ordering::SeqCst);
}
fn closed_wake() {
    CLOSED_WAKE.fetch_add(1, Ordering::SeqCst);
}
fn moving_wake() {
    MOVING_WAKE.fetch_add(1, Ordering::SeqCst);
}

fn unpinned() {
    UNPINNED.fetch_add(1, Ordering::SeqCst);
}

fn moving_count() -> usize {
    MOVING_WAKE.load(Ordering::SeqCst)
}

#[test]
fn t30b_036_unrelated_callbacks_do_not_advance_moving_count() {
    let _lock = MOVING_TEST_LOCK.lock().unwrap();
    let before = moving_count();
    unpinned();
    assert_eq!(moving_count(), before);
}

fn add(pkg: &mut Package, partname: &str) -> PartId {
    pkg.add_part(
        name(partname),
        "application/xml",
        PartKind::Part,
        PartBody::from_document(Document::parse(b"<a><b/></a>").unwrap()),
    )
}

fn relate(pkg: &mut Package, from: Owner, to: PartId) -> String {
    pkg.rels_mut(from).get_or_add("http://example.test/r", to)
}

/// A package with one lasting part, related from the package.
fn deck() -> (Package, PartId) {
    let mut pkg = Package::detached();
    let main = add(&mut pkg, "/main.xml");
    relate(&mut pkg, Owner::Package, main);
    (pkg, main)
}

fn managed(pkg: &mut Package, partname: &str) -> (PartId, Hold) {
    let id = add(pkg, partname);
    pkg.manage(id).unwrap();
    let held = pkg.hold_part(id).unwrap().expect("managed");
    (id, held)
}

fn payloads(pkg: &Package) -> (usize, usize, usize) {
    let Census {
        parts,
        documents,
        rel_states,
        ..
    } = pkg.census();
    (parts, documents, rel_states)
}

#[test]
fn publishing_into_an_empty_package_reuses_the_loaded_slots_with_fresh_ids() {
    let (mut loaded, old_main) = deck();
    let old_child = add(&mut loaded, "/child.xml");
    relate(&mut loaded, Owner::Part(old_main), old_child);
    let slots = loaded.parts.as_ptr() as usize;

    let mut pkg = Package::detached();
    let moved = pkg.publish(loaded);
    assert_eq!(pkg.parts.as_ptr() as usize, slots);
    assert_eq!(moved[0].0, old_main);
    assert_eq!(moved[1].0, old_child);
    assert!(pkg.try_part(old_main).is_err());
    assert!(pkg.try_part(old_child).is_err());
    assert_eq!(super::part_targets(&pkg.rels).next(), Some(moved[0].1));
    assert_eq!(
        super::targets(pkg.part(moved[0].1)).next(),
        Some(moved[1].1)
    );
}

#[test]
fn an_unowned_part_is_released_and_a_stale_id_stays_a_failing_lookup() {
    let (mut pkg, main) = deck();
    let (slide, held) = managed(&mut pkg, "/slide.xml");
    let rid = relate(&mut pkg, Owner::Part(main), slide);
    drop(held);
    assert!(!pkg.release_unowned(unpinned));
    assert_eq!(payloads(&pkg), (2, 2, 1), "a relationship still reaches it");
    pkg.drop_rel(Owner::Part(main), &rid).unwrap();
    pkg.release_unowned(unpinned);
    assert_eq!(payloads(&pkg), (1, 1, 1));
    assert!(pkg.xml(slide).is_err() && pkg.try_part(slide).is_err());

    let again = add(&mut pkg, "/slide.xml");
    assert_eq!(
        (again.index(), pkg.census().slots),
        (slide.index(), 2),
        "the vacant slot is taken"
    );
    assert_ne!(again, slide);
    assert!(
        pkg.xml(slide).is_err(),
        "the old id never names the new part"
    );
    assert!(pkg.blob(slide).is_err());
    assert!(pkg.set_blob(slide, Vec::new()).is_err());
    assert!(pkg.manage(slide).is_err());
    assert!(pkg.hold_part(slide).is_err());
}

#[test]
fn a_save_planned_over_a_released_part_fails_and_writes_nothing_for_it() {
    let (mut pkg, main) = deck();
    let (slide, held) = managed(&mut pkg, "/slide.xml");
    let rid = relate(&mut pkg, Owner::Part(main), slide);
    let plan = pkg.save_plan();
    pkg.drop_rel(Owner::Part(main), &rid).unwrap();
    drop(held);
    pkg.release_unowned(unpinned);
    for member in [SaveMember::Blob(slide), SaveMember::Rels(slide)] {
        assert!(pkg.save_member(&plan, member).is_err(), "{member:?}");
    }
    assert!(pkg.save_member(&plan, SaveMember::ContentTypes).is_err());
}

#[test]
fn parts_that_only_reach_each_other_go_together() {
    let (mut pkg, _) = deck();
    let (a, held_a) = managed(&mut pkg, "/a.xml");
    let (b, held_b) = managed(&mut pkg, "/b.xml");
    relate(&mut pkg, Owner::Part(a), b);
    relate(&mut pkg, Owner::Part(b), a);
    drop(held_a);
    pkg.release_unowned(unpinned);
    assert_eq!(payloads(&pkg), (3, 3, 2), "the held one keeps both");
    drop(held_b);
    pkg.release_unowned(unpinned);
    assert_eq!(payloads(&pkg), (1, 1, 0));
}

#[test]
fn a_held_collection_keeps_its_targets_and_not_its_own_tree() {
    let (mut pkg, _) = deck();
    let (source, held_source) = managed(&mut pkg, "/source.xml");
    let (target, held_target) = managed(&mut pkg, "/target.xml");
    relate(&mut pkg, Owner::Part(source), target);
    let rels = pkg.hold_rels(source).unwrap().expect("managed");
    drop((held_source, held_target));
    pkg.release_unowned(unpinned);
    assert_eq!(payloads(&pkg), (3, 2, 1));
    assert!(pkg.xml(source).is_err() && pkg.xml(target).is_ok());
    assert_eq!(pkg.rels(Owner::Part(source)).len(), 1);
    drop(rels);
    pkg.release_unowned(unpinned);
    assert_eq!(payloads(&pkg), (1, 1, 0));
}

#[test]
fn a_pinned_node_keeps_the_tree_alone_until_the_pin_goes() {
    let (mut pkg, _) = deck();
    let (slide, held) = managed(&mut pkg, "/slide.xml");
    relate(&mut pkg, Owner::Part(slide), slide);
    let pkg_xml = pkg.xml(slide).unwrap();
    let pin = pkg_xml.pin(pkg_xml.root()).unwrap();
    let second = pin.clone();
    drop(held);
    assert!(pkg.release_unowned(pinned_wake), "waits for the pin");
    assert_eq!(payloads(&pkg), (2, 2, 0));
    assert_eq!(pkg.partname(slide).as_str(), "/slide.xml");
    let before = PINNED_WAKE.load(Ordering::SeqCst);
    drop(pin);
    assert_eq!(PINNED_WAKE.load(Ordering::SeqCst), before);
    drop(second);
    assert_eq!(PINNED_WAKE.load(Ordering::SeqCst), before + 1);
    assert!(!pkg.release_unowned(pinned_wake));
    assert_eq!(payloads(&pkg), (1, 1, 0));
}

#[test]
fn a_closed_package_keeps_the_pinned_trees_only() {
    let (mut pkg, main) = deck();
    pkg.add_part(
        name("/blob.bin"),
        "application/octet-stream",
        PartKind::Part,
        PartBody::opaque(vec![0; 100]),
    );
    let (slide, _held) = managed(&mut pkg, "/slide.xml");
    relate(&mut pkg, Owner::Part(main), slide);
    let tree = pkg.xml(slide).unwrap();
    let _pin = tree.pin(tree.root()).unwrap();
    pkg.close();
    assert_eq!(
        pkg.census(),
        Census {
            slots: 3,
            parts: 1,
            documents: 1,
            rel_states: 0,
            blob_bytes: 0
        }
    );
    assert!(pkg.xml(slide).is_ok() && pkg.xml(main).is_err());
    assert_eq!(pkg.rels(Owner::Package).len(), 0);
}

#[test]
fn a_closed_package_releases_each_tree_as_its_last_pin_goes() {
    let (mut pkg, main) = deck();
    let (a, held_a) = managed(&mut pkg, "/a.xml");
    let (b, held_b) = managed(&mut pkg, "/b.xml");
    relate(&mut pkg, Owner::Part(main), a);
    relate(&mut pkg, Owner::Part(main), b);
    let pin = |pkg: &Package, id| {
        let tree = pkg.xml(id).unwrap();
        tree.pin(tree.root()).unwrap()
    };
    let (pin_a, pin_b) = (pin(&pkg, a), pin(&pkg, b));
    let pin_main = pin(&pkg, main);
    drop((held_a, held_b));
    pkg.close();
    assert!(pkg.release_unowned(closed_wake), "waits for the pins");
    assert_eq!(payloads(&pkg), (3, 3, 0));
    for (gone, left) in [(pin_a, 2), (pin_main, 1)] {
        let before = CLOSED_WAKE.load(Ordering::SeqCst);
        drop(gone);
        assert!(CLOSED_WAKE.load(Ordering::SeqCst) > before);
        pkg.release_unowned(closed_wake);
        assert_eq!(payloads(&pkg), (left, left, 0));
    }
    assert!(pkg.xml(b).is_ok());
    drop(pin_b);
    assert!(!pkg.release_unowned(closed_wake));
    assert_eq!(payloads(&pkg), (0, 0, 0));
}

#[test]
fn moving_the_last_pin_away_wakes_the_waiting_release() {
    let _lock = MOVING_TEST_LOCK.lock().unwrap();
    let (mut pkg, _) = deck();
    let (slide, held) = managed(&mut pkg, "/slide.xml");
    let tree = pkg.xml(slide).unwrap();
    let leaf = tree.children(tree.root()).unwrap().next().expect("<b/>");
    let pin = tree.pin(leaf).unwrap();
    drop(held);
    assert!(pkg.release_unowned(moving_wake), "waits for the pin");
    let before = moving_count();
    let mut other = Document::parse(b"<r/>").unwrap();
    let root = other.root();
    crate::xml::adopt_into(
        &mut other,
        crate::xml::Place::Append(root),
        pkg.xml_mut(slide).unwrap(),
        leaf,
        &mut |_, _| {},
    )
    .unwrap();
    assert!(moving_count() > before, "the source's last pin left");
    assert!(!pkg.release_unowned(moving_wake));
    assert_eq!(payloads(&pkg), (1, 1, 0));
    drop(pin);
}

#[test]
fn a_published_graph_leaves_the_old_one_to_its_holders() {
    let (mut pkg, main) = deck();
    let (slide, held) = managed(&mut pkg, "/slide.xml");
    relate(&mut pkg, Owner::Part(main), slide);
    let old_rel = pkg.rels(Owner::Package).at(0).unwrap().lazy().clone();
    let (loaded, loaded_main) = deck();
    assert_eq!(pkg.lasting_parts(), [main]);
    let moved = pkg.publish(loaded);
    assert_eq!(moved.len(), 1);
    assert_eq!(moved[0].0, loaded_main);
    let new_main = moved[0].1;
    assert!(old_rel.is_removed());
    assert_eq!(pkg.iter_parts(), [new_main]);
    for id in [main, slide] {
        assert!(pkg.xml(id).is_ok(), "an old id still names its part");
    }
    assert_eq!(pkg.rels(Owner::Part(main)).len(), 1);
    pkg.manage(main).unwrap();
    let old_main = pkg.hold_part(main).unwrap().expect("managed");
    drop(held);
    pkg.release_unowned(unpinned);
    assert_eq!(payloads(&pkg).0, 3, "the old main part keeps its slide");
    drop(old_main);
    pkg.release_unowned(unpinned);
    // The walk above made the new main part's collection.
    assert_eq!(payloads(&pkg), (1, 1, 1));
    assert!(pkg.xml(main).is_err() && pkg.xml(new_main).is_ok());
    assert!(pkg.try_rels(Owner::Part(main)).is_err());
    assert!(pkg.try_rels_mut(Owner::Part(slide)).is_err());
}

#[test]
fn removing_a_relationship_cuts_off_what_the_package_no_longer_reaches() {
    let (mut pkg, main) = deck();
    let [slide, notes, image, layout] =
        ["/s.xml", "/n.xml", "/i.xml", "/l.xml"].map(|partname| add(&mut pkg, partname));
    let to_slide = relate(&mut pkg, Owner::Part(main), slide);
    let to_layout = relate(&mut pkg, Owner::Part(main), layout);
    let back = relate(&mut pkg, Owner::Part(notes), slide);
    relate(&mut pkg, Owner::Part(slide), notes);
    relate(&mut pkg, Owner::Part(slide), image);
    relate(&mut pkg, Owner::Part(slide), layout);
    assert_eq!(pkg.cut_off(&[slide]), [], "still related");
    pkg.drop_rel(Owner::Part(main), &to_slide).unwrap();
    let mut cut = pkg.cut_off(&[slide]);
    cut.sort_by_key(|id| pkg.partname(*id).to_string());
    assert_eq!(cut, [image, notes, slide]);
    pkg.drop_rel(Owner::Part(main), &to_layout).unwrap();
    pkg.manage(slide).unwrap();
    let mut cut = pkg.cut_off(&[layout]);
    assert_eq!(
        cut.pop(),
        Some(layout),
        "a managed part is not cut off again"
    );
    assert_eq!(cut, []);
    let into = pkg.relationships_into(&FxHashSet::from_iter([slide]));
    assert_eq!(into, [(Owner::Part(notes), back)]);
    let root = relate(&mut pkg, Owner::Package, image);
    let into = pkg.relationships_into(&FxHashSet::from_iter([image]));
    assert_eq!(into[0], (Owner::Package, root));
    assert_eq!(into.len(), 2);
}

#[test]
fn attributes_set_and_deleted_over_and_over_stay_bounded() {
    let mut doc = Document::parse(b"<r><a/><b/></r>").unwrap();
    let nodes: Vec<_> = doc.children(doc.root()).unwrap().collect();
    let name = |n: usize| crate::xml::QName::from_parts(None, &format!("a{n}"));
    for &node in &nodes {
        for n in 0..8 {
            doc.set_attr(node, name(n), "v").unwrap();
        }
    }
    crate::xml::take_reclaim_due();
    let mut most = 0;
    for round in 0..10_000 {
        let node = nodes[round % 2];
        doc.set_attr(node, name(99), "v").unwrap();
        doc.remove_attr(node, &name(99)).unwrap();
        if crate::xml::take_reclaim_due() {
            doc.maybe_reclaim();
        }
        most = most.max(doc.side_table_len());
    }
    assert!(most < 12_000, "{most} attribute slots");
    assert_eq!(doc.attr(nodes[0], &name(7)).unwrap(), Some("v"));
}
