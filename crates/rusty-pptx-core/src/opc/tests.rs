//! Expected values are pasted from probes of python-pptx 1.0.2 on CPython 3.14.2.

use std::path::PathBuf;

use super::constants::{ct, rt};
use super::packuri::PackUri;
use super::zipio::{self, Deflated, ZipArchive, ZipWriter};
use super::*;
use crate::error::Error;
use crate::xml::{Document, QName};

fn corpus(name: &str) -> Vec<u8> {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../tests/corpus/upstream")
        .join(name);
    std::fs::read(&p).unwrap_or_else(|e| panic!("{}: {e}", p.display()))
}

fn members(data: &[u8]) -> Vec<(String, Vec<u8>)> {
    let z = ZipArchive::new(data).unwrap();
    (0..z.entries().len())
        .map(|i| (z.entries()[i].name.clone(), z.read(i).unwrap()))
        .collect()
}

fn member(data: &[u8], name: &str) -> Vec<u8> {
    members(data)
        .into_iter()
        .find(|(n, _)| n == name)
        .unwrap_or_else(|| panic!("no member {name}"))
        .1
}

fn build(members: &[(&str, &[u8])]) -> Vec<u8> {
    let mut w = ZipWriter::new(Vec::new());
    for (name, data) in members {
        w.add(&Deflated::new(name, data)).unwrap();
    }
    w.finish().unwrap()
}

/// `src` with members replaced (`Some`) or dropped (`None`).
fn mutate(src: &[u8], edits: &[(&str, Option<&[u8]>)]) -> Vec<u8> {
    let owned = members(src);
    let mut out: Vec<(&str, Vec<u8>)> = Vec::new();
    for (name, data) in &owned {
        match edits.iter().find(|(n, _)| n == name) {
            Some((_, Some(new))) => out.push((name, new.to_vec())),
            Some((_, None)) => {}
            None => out.push((name, data.clone())),
        }
    }
    let refs: Vec<(&str, &[u8])> = out.iter().map(|(n, d)| (*n, d.as_slice())).collect();
    build(&refs)
}

fn save(pkg: &Package) -> Vec<u8> {
    pkg.save(Vec::new()).unwrap()
}

fn names(pkg: &Package) -> Vec<String> {
    pkg.iter_parts()
        .into_iter()
        .map(|p| pkg.partname(p).to_string())
        .collect()
}

fn opts(parallel: bool) -> OpenOptions {
    OpenOptions {
        parallel: Some(parallel),
        zip: ZipMode::default(),
    }
}

#[test]
fn packuri_properties_as_upstream() {
    type Case = (
        &'static str,
        &'static str,
        &'static str,
        &'static str,
        Option<u128>,
        &'static str,
        &'static str,
    );
    let cases: &[Case] = &[
        ("/", "/", "", "", None, "", "/_rels/.rels"),
        (
            "/ppt/slides/slide1.xml",
            "/ppt/slides",
            "xml",
            "slide1.xml",
            Some(1),
            "ppt/slides/slide1.xml",
            "/ppt/slides/_rels/slide1.xml.rels",
        ),
        (
            "/_rels/.rels",
            "/_rels",
            "",
            ".rels",
            None,
            "_rels/.rels",
            "/_rels/_rels/.rels.rels",
        ),
        (
            "/ppt/media/image01.png",
            "/ppt/media",
            "png",
            "image01.png",
            Some(1),
            "ppt/media/image01.png",
            "/ppt/media/_rels/image01.png.rels",
        ),
        (
            "/a/b.c.d",
            "/a",
            "d",
            "b.c.d",
            None,
            "a/b.c.d",
            "/a/_rels/b.c.d.rels",
        ),
        (
            "/ppt//media//image3.jpeg",
            "/ppt//media",
            "jpeg",
            "image3.jpeg",
            Some(3),
            "ppt//media//image3.jpeg",
            "/ppt//media/_rels/image3.jpeg.rels",
        ),
        (
            "/ppt/media/1image.png",
            "/ppt/media",
            "png",
            "1image.png",
            None,
            "ppt/media/1image.png",
            "/ppt/media/_rels/1image.png.rels",
        ),
        (
            "/ppt/a.",
            "/ppt",
            "",
            "a.",
            None,
            "ppt/a.",
            "/ppt/_rels/a..rels",
        ),
    ];
    for &(s, base, ext, filename, idx, member, rels) in cases {
        let p = PackUri::new(s).unwrap();
        assert_eq!(p.baseURI(), base, "{s}");
        assert_eq!(p.ext(), ext, "{s}");
        assert_eq!(p.filename(), filename, "{s}");
        assert_eq!(p.idx(), idx, "{s}");
        assert_eq!(p.membername(), member, "{s}");
        assert_eq!(p.rels_uri().as_str(), rels, "{s}");
    }
}

#[test]
fn t30b_038_index_conversion_respects_digit_limit_and_leading_zeros() {
    let zeros = PackUri::new(format!("/ppt/media/image{}.png", "0".repeat(641))).unwrap();
    let nines = PackUri::new(format!("/ppt/media/image{}.png", "9".repeat(641))).unwrap();
    crate::py::set_int_digit_limit(640);
    let limited = zeros.try_idx();
    crate::py::set_int_digit_limit(0);
    let accepted = (zeros.try_idx(), nines.try_idx());
    crate::py::set_int_digit_limit(4300);
    assert!(
        matches!(limited, Err(Error::Value(msg)) if msg.contains("640 digits") && msg.contains("641 digits"))
    );
    assert_eq!(accepted.0.unwrap(), Some(0));
    assert_eq!(accepted.1.unwrap(), Some(u128::MAX));
}

#[test]
fn packuri_refs_use_posix_rules() {
    let joins = [
        (
            "/ppt/slides",
            "../slideLayouts/slideLayout1.xml",
            "/ppt/slideLayouts/slideLayout1.xml",
        ),
        ("/", "ppt/presentation.xml", "/ppt/presentation.xml"),
        ("/ppt", "/docProps/app.xml", "/docProps/app.xml"),
        ("/ppt/slides", "../../../x.xml", "/x.xml"),
        ("/ppt", "a//b/./c.xml", "/ppt/a/b/c.xml"),
        ("/", "//net/x", "//net/x"),
        ("/ppt", "", "/ppt"),
    ];
    for (base, r, want) in joins {
        assert_eq!(PackUri::from_rel_ref(base, r).unwrap().as_str(), want);
    }
    let rels = [
        (
            "/ppt/slideLayouts/slideLayout1.xml",
            "/ppt/slides",
            "../slideLayouts/slideLayout1.xml",
        ),
        ("/docProps/core.xml", "/", "docProps/core.xml"),
        ("/ppt/slides/slide1.xml", "/ppt/slides", "slide1.xml"),
        ("/ppt", "/ppt/slides/x", "../.."),
    ];
    for (p, base, want) in rels {
        assert_eq!(PackUri::new(p).unwrap().relative_ref(base), want);
    }
    assert!(matches!(PackUri::new("ppt/x"),
        Err(Error::Value(m)) if m == "PackURI must begin with slash, got 'ppt/x'"));
    assert!(matches!(PackUri::new(""),
        Err(Error::Index(m)) if m == "string index out of range"));
}

#[test]
fn next_rid_counts_down_from_len_plus_one() {
    let mut rels = Rels::new("/ppt");
    for rid in ["rId1", "rId6"] {
        let rel = Rel::new(
            rels.base_uri.clone(),
            rid.into(),
            "t".into(),
            Target::Part(PartId::numbered(0)),
        );
        rels.insert(rel);
    }
    assert_eq!(rels.next_rId(), "rId3");
    let mut only2 = Rels::new("/");
    let rel = Rel::new(
        only2.base_uri.clone(),
        "rId2".into(),
        "t".into(),
        Target::Part(PartId::numbered(0)),
    );
    only2.insert(rel);
    assert_eq!(only2.next_rId(), "rId1");
}

#[test]
fn a_relationship_that_leaves_its_collection_is_marked_removed() {
    let mut rels = Rels::new("/ppt");
    let first = rels.get_or_add_ext_rel("t", "https://a/");
    let kept = rels.get(&first).unwrap().lazy().clone();
    assert!(!kept.is_removed());
    let popped = rels.pop(&first).unwrap();
    assert!(kept.is_removed() && popped.lazy().is_removed());
    let second = rels.get_or_add_ext_rel("t", "https://b/");
    assert_eq!(second, first);
    let fresh = rels.get(&second).unwrap().lazy().clone();
    assert!(!fresh.is_removed() && !std::sync::Arc::ptr_eq(&fresh, &kept));
    rels.reset();
    assert!(fresh.is_removed());
}

#[test]
fn a_mirror_of_relationships_leaves_the_removed_flag_to_their_owner() {
    let mut home = Rels::new("/ppt");
    use std::sync::Arc;
    let rid = home.get_or_add_ext_rel("t", "https://a/");
    let lazy = home.get(&rid).unwrap().lazy().clone();
    home.pop(&rid).unwrap();
    assert!(lazy.is_removed());
    let mut copy = Rels::mirror("/ppt");
    copy.insert_external_with(&rid, "t", "https://a/", lazy.clone());
    assert!(lazy.is_removed());
    let live = home.get_or_add_ext_rel("t", "https://b/");
    let live_lazy = home.get(&live).unwrap().lazy().clone();
    copy.insert_external_with(&live, "t", "https://b/", Arc::default());
    copy.insert_external_with(&live, "t", "https://c/", Arc::default());
    copy.pop(&live).unwrap();
    copy.reset();
    assert!(!live_lazy.is_removed());
}

#[test]
fn rels_lookup_errors_as_upstream() {
    let mut rels = Rels::new("/ppt");
    let a = rels.get_or_add(rt::SLIDE, PartId::numbered(1));
    let b = rels.get_or_add(rt::SLIDE, PartId::numbered(2));
    assert_eq!((a.as_str(), b.as_str()), ("rId1", "rId2"));
    assert_eq!(rels.get_or_add(rt::SLIDE, PartId::numbered(1)), "rId1");
    let multiple = format!(
        "multiple relationships of type '{}' in collection",
        rt::SLIDE
    );
    assert!(matches!(rels.part_with_reltype(rt::SLIDE), Err(Error::Value(m)) if m == multiple));
    let none = format!("no relationship of type '{}' in collection", rt::IMAGE);
    assert!(matches!(rels.part_with_reltype(rt::IMAGE), Err(Error::Key(m)) if m == none));
    assert!(
        matches!(rels.get("rId9"), Err(Error::Key(m)) if m == "no relationship with key 'rId9'")
    );
    assert_eq!(rels.get_or_add_ext_rel(rt::HYPERLINK, "http://x"), "rId3");
    assert_eq!(rels.get_or_add_ext_rel(rt::HYPERLINK, "http://x"), "rId3");
    assert!(rels.get("rId3").unwrap().target_part().is_err());
    assert!(matches!(rels.pop("rId7"), Err(Error::Key(m)) if m == "rId7"));
    rels.pop("rId1").unwrap();
    assert_eq!(rels.rids().collect::<Vec<_>>(), ["rId2", "rId3"]);
    assert_eq!(rels.next_rId(), "rId1");
}

fn rels_of(n: usize) -> Rels {
    let mut rels = Rels::new("/ppt");
    for i in 0..n {
        rels.get_or_add_ext_rel(rt::HYPERLINK, &format!("http://x/{i}"));
    }
    rels
}

fn walk_from(rels: &Rels, mut pos: usize) -> Vec<String> {
    let mut seen = Vec::new();
    while let Some((rel, slot)) = rels.scan_from(pos) {
        seen.push(rel.rId().to_owned());
        pos = slot + 1;
    }
    seen
}

// Probe, CPython 3.13.11: d = dict of a..e; it = iter(d); next(it); del d["a"]; d["f"] = 1;
// list(it) == ['c', 'd', 'e', 'f'] (the full table compacts while it grows, so 'b' is skipped).
#[test]
fn a_full_table_compacts_its_slots_as_a_dict_does() {
    let mut rels = rels_of(5);
    assert_eq!(
        rels.scan_from(0).map(|(r, s)| (r.rId().to_owned(), s)),
        Some(("rId1".into(), 0))
    );
    rels.pop("rId1").unwrap();
    assert_eq!(
        rels.get_or_add_ext_rel(rt::HYPERLINK, "http://x/new"),
        "rId1"
    );
    assert_eq!(walk_from(&rels, 1), ["rId3", "rId4", "rId5", "rId1"]);
}

// Probe, CPython 3.13.11: a..d, next, del d["a"], d["e"] = 1 keeps 'b' in reach and appends 'e'.
#[test]
fn an_insertion_after_a_removal_takes_the_next_free_slot() {
    let mut rels = rels_of(4);
    rels.pop("rId1").unwrap();
    rels.get_or_add_ext_rel(rt::HYPERLINK, "http://x/new");
    assert_eq!(walk_from(&rels, 1), ["rId2", "rId3", "rId4", "rId1"]);
    assert!(rels.scan_from(5).is_none());
}

// Probe, CPython 3.13.11: a..e, two next(), clear(), x y z u v inserted: list(it) continues at
// slot 2 of the new table.
#[test]
fn clear_starts_a_new_table() {
    let mut rels = rels_of(5);
    rels.reset();
    for i in 0..5 {
        rels.get_or_add_ext_rel(rt::HYPERLINK, &format!("http://y/{i}"));
    }
    assert_eq!(walk_from(&rels, 2), ["rId3", "rId4", "rId5"]);
}

#[test]
fn open_minimal_walks_graph_as_upstream() {
    let pkg = Package::open_with(&corpus("minimal.pptx"), &DefaultRegistry, opts(false)).unwrap();
    assert_eq!(
        names(&pkg),
        [
            "/docProps/core.xml",
            "/docProps/app.xml",
            "/ppt/presentation.xml",
            "/ppt/presProps.xml",
            "/ppt/viewProps.xml",
            "/ppt/theme/theme1.xml",
            "/ppt/tableStyles.xml",
            "/ppt/slideMasters/slideMaster1.xml",
            "/ppt/slideLayouts/slideLayout1.xml",
            "/ppt/printerSettings/printerSettings1.bin",
            "/docProps/thumbnail.jpeg",
        ]
    );
    let main = pkg.main_part().unwrap();
    assert_eq!(pkg.partname(main).as_str(), "/ppt/presentation.xml");
    assert_eq!(pkg.content_type(main), Some(ct::PML_PRESENTATION_MAIN));
    assert_eq!(pkg.part(main).kind(), PartKind::Presentation);
    assert!(!pkg.part(main).body().is_dirty());
}

#[test]
fn save_layout_and_member_order() {
    let pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let out = save(&pkg);
    let got: Vec<String> = members(&out).into_iter().map(|(n, _)| n).collect();
    assert_eq!(
        got,
        [
            "[Content_Types].xml",
            "_rels/.rels",
            "docProps/core.xml",
            "docProps/app.xml",
            "ppt/presentation.xml",
            "ppt/_rels/presentation.xml.rels",
            "ppt/presProps.xml",
            "ppt/viewProps.xml",
            "ppt/theme/theme1.xml",
            "ppt/tableStyles.xml",
            "ppt/slideMasters/slideMaster1.xml",
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            "ppt/slideLayouts/slideLayout1.xml",
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            "ppt/printerSettings/printerSettings1.bin",
            "docProps/thumbnail.jpeg",
        ]
    );
    let want = concat!(
        "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n",
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">",
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/",
        "relationships/officeDocument\" Target=\"ppt/presentation.xml\"/>",
        "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/package/2006/",
        "relationships/metadata/thumbnail\" Target=\"docProps/thumbnail.jpeg\"/>",
        "<Relationship Id=\"rId3\" Type=\"http://schemas.openxmlformats.org/package/2006/",
        "relationships/metadata/core-properties\" Target=\"docProps/core.xml\"/>",
        "<Relationship Id=\"rId4\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/",
        "relationships/extended-properties\" Target=\"docProps/app.xml\"/></Relationships>"
    );
    assert_eq!(
        String::from_utf8(member(&out, "_rels/.rels")).unwrap(),
        want
    );
}

#[test]
fn repeated_saves_are_identical_and_reopen() {
    let pkg = Package::open(&corpus("ext-rels.pptx")).unwrap();
    let a = save(&pkg);
    let b = save(&pkg);
    assert_eq!(a, b, "fixed timestamps make output reproducible");
    let again = Package::open(&a).unwrap();
    assert_eq!(
        names(&pkg),
        [
            "/docProps/core.xml",
            "/docProps/app.xml",
            "/ppt/presentation.xml",
            "/ppt/printerSettings/printerSettings1.bin",
            "/ppt/presProps.xml",
            "/ppt/viewProps.xml",
            "/ppt/theme/theme1.xml",
            "/ppt/tableStyles.xml",
            "/ppt/slideMasters/slideMaster1.xml",
            "/ppt/slideLayouts/slideLayout1.xml",
            "/ppt/slides/slide1.xml",
            "/docProps/thumbnail.jpeg",
        ]
    );
    // saved .rels list rIds numerically, so the reopened walk starts elsewhere
    assert_eq!(
        names(&again),
        [
            "/ppt/presentation.xml",
            "/ppt/slideMasters/slideMaster1.xml",
            "/ppt/slideLayouts/slideLayout1.xml",
            "/ppt/theme/theme1.xml",
            "/ppt/slides/slide1.xml",
            "/ppt/printerSettings/printerSettings1.bin",
            "/ppt/presProps.xml",
            "/ppt/viewProps.xml",
            "/ppt/tableStyles.xml",
            "/docProps/thumbnail.jpeg",
            "/docProps/core.xml",
            "/docProps/app.xml",
        ]
    );
    let ext: Vec<_> = again
        .iter_rels()
        .into_iter()
        .filter(|r| again.rels(r.owner).get(&r.rid).unwrap().is_external())
        .collect();
    assert_eq!(ext.len(), 1);
    let rel = again.rels(ext[0].owner).get(&ext[0].rid).unwrap();
    assert_eq!(
        again.target_ref(rel).unwrap(),
        "https://github.com/scanny/python-pptx"
    );
}

#[test]
fn xml_parts_are_saved_as_their_blob() {
    let src = corpus("minimal.pptx");
    let pres = "ppt/presentation.xml";
    let pkg = Package::open_with(&src, &DefaultRegistry, opts(false)).unwrap();
    let main = pkg.main_part().unwrap();
    let saved = member(&save(&pkg), pres);
    assert_eq!(saved, pkg.blob(main).unwrap().into_owned());
    assert_eq!(
        saved,
        Document::parse(&member(&src, pres)).unwrap().to_bytes()
    );
    assert_ne!(
        saved,
        member(&src, pres),
        "the source is re-serialized, as upstream"
    );
}

#[test]
fn editing_the_tree_makes_the_part_dirty() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let main = pkg.main_part().unwrap();
    pkg.xml(main).unwrap();
    pkg.xml_mut(main).unwrap();
    assert!(
        !pkg.part(main).body().is_dirty(),
        "access alone keeps it clean"
    );
    let doc = pkg.xml_mut(main).unwrap();
    let root = doc.root();
    doc.set_attr(root, QName::from_parts(None, "x"), "1")
        .unwrap();
    assert!(pkg.part(main).body().is_dirty());
    let pres = member(&save(&pkg), "ppt/presentation.xml");
    assert!(String::from_utf8_lossy(&pres).contains(" x=\"1\""));
}

#[test]
fn malformed_registered_part_raises_at_open() {
    let src = corpus("minimal.pptx");
    let bad = mutate(&src, &[("ppt/presentation.xml", Some(b"<p:presentation"))]);
    match Package::open_with(&bad, &DefaultRegistry, opts(true)) {
        Err(Error::XmlSyntax { msg, line, col, .. }) => assert_eq!(
            (msg.as_str(), line, col),
            ("Namespace prefix p on presentation is not defined", 1, 16)
        ),
        Err(e) => panic!("{e:?}"),
        Ok(_) => panic!("opened"),
    }
}

#[test]
fn malformed_theme_opens_and_round_trips_byte_exact() {
    let src = corpus("minimal.pptx");
    let theme: &[u8] = b"<a:theme><unclosed>";
    let bad = mutate(&src, &[("ppt/theme/theme1.xml", Some(theme))]);
    let pkg = Package::open(&bad).unwrap();
    assert_eq!(member(&save(&pkg), "ppt/theme/theme1.xml"), theme);
}

#[test]
fn bad_zip_and_missing_members() {
    assert!(matches!(Package::open(b"not a zip"),
        Err(Error::BadZip(m)) if m == "File is not a zip file"));
    let src = corpus("minimal.pptx");
    let no_ct = mutate(&src, &[("[Content_Types].xml", None)]);
    assert!(matches!(Package::open(&no_ct),
        Err(Error::Key(m)) if m == "no member '/[Content_Types].xml' in package"));
    let no_layout = mutate(&src, &[("ppt/slideLayouts/slideLayout1.xml", None)]);
    let pkg = Package::open(&no_layout).unwrap();
    assert!(!names(&pkg).iter().any(|n| n.contains("slideLayout1")));
    let master = pkg
        .iter_parts()
        .into_iter()
        .find(|&p| pkg.partname(p).as_str() == "/ppt/slideMasters/slideMaster1.xml")
        .unwrap();
    assert!(
        pkg.rels(Owner::Part(master))
            .iter()
            .all(|r| r.reltype() != rt::SLIDE_LAYOUT)
    );
}

#[test]
fn corrupt_crc_is_bad_zip_file() {
    let payload: &[u8] = b"hello world, hello world";
    let mut data = build(&[("a.txt", payload)]);
    assert_eq!(ZipArchive::new(&data).unwrap().read(0).unwrap(), payload);
    let central_crc = data.len() - 22 - 46 - "a.txt".len() + 16;
    data[central_crc] ^= 0xff;
    let z = ZipArchive::new(&data).unwrap();
    assert!(matches!(z.read(0), Err(Error::BadZip(m)) if m == "Bad CRC-32 for file 'a.txt'"));
}

#[test]
fn duplicate_entries_read_the_last_copy() {
    let data = build(&[("a.txt", b"first"), ("a.txt", b"second")]);
    let z = ZipArchive::new(&data).unwrap();
    assert_eq!(z.names().collect::<Vec<_>>(), ["a.txt", "a.txt"]);
    assert_eq!(z.read(z.index_of("a.txt").unwrap()).unwrap(), b"second");
}

#[test]
fn xml_part_drop_rel_counts_r_id_package_drop_is_unconditional() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let main = pkg.main_part().unwrap();
    let rid_of = |pkg: &Package, reltype: &str| {
        pkg.rels(Owner::Part(main))
            .iter()
            .find(|r| r.reltype() == reltype)
            .unwrap()
            .rId()
            .to_owned()
    };
    let master_rid = rid_of(&pkg, rt::SLIDE_MASTER);
    assert_eq!(pkg.rel_ref_count(main, &master_rid).unwrap(), 1);
    let doc = pkg.xml_mut(main).unwrap();
    let root = doc.root();
    let extra = doc.create(QName::from_parts(Some("urn:t12"), "extra"));
    let r_id = QName::from_parts(Some(super::constants::ns::OFC_RELATIONSHIPS), "id");
    doc.set_attr(extra, r_id, &master_rid).unwrap();
    doc.append(root, extra).unwrap();
    assert_eq!(pkg.rel_ref_count(main, &master_rid).unwrap(), 2);
    pkg.drop_rel(Owner::Part(main), &master_rid).unwrap();
    assert!(
        pkg.rels(Owner::Part(main)).contains(&master_rid),
        "two references keep it"
    );
    let theme_rid = rid_of(&pkg, rt::THEME);
    pkg.drop_rel(Owner::Part(main), &theme_rid).unwrap();
    assert!(
        !pkg.rels(Owner::Part(main)).contains(&theme_rid),
        "implicit rel dropped"
    );
    pkg.drop_rel(Owner::Package, "rId1").unwrap();
    assert!(!pkg.rels(Owner::Package).contains("rId1"));
    let bin = pkg
        .parts()
        .find(|(_, p)| p.partname().ends_with(".bin"))
        .unwrap()
        .0;
    assert!(matches!(pkg.drop_rel(Owner::Part(bin), "rId1"),
        Err(Error::Attribute(m)) if m == "'Part' object has no attribute 'drop_rel'"));
}

#[test]
fn blob_writable_on_parts_read_only_on_xml_parts() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let main = pkg.main_part().unwrap();
    assert!(matches!(pkg.set_blob(main, b"x".to_vec()),
        Err(e @ Error::NoSetter { .. }) if e.to_string() == "property 'blob' of 'PresentationPart' object has no setter"));
    let thumb = pkg
        .parts()
        .find(|(_, p)| p.partname().ends_with(".jpeg"))
        .unwrap()
        .0;
    pkg.set_blob(thumb, b"new".to_vec()).unwrap();
    assert_eq!(&*pkg.blob(thumb).unwrap(), b"new");
    let blob = pkg.blob(main).unwrap().into_owned();
    assert!(blob.starts_with(b"<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n"));
}

#[test]
fn partname_allocation_algorithms_differ() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    assert_eq!(
        pkg.next_partname("/ppt/slides/slide%d.xml")
            .unwrap()
            .as_str(),
        "/ppt/slides/slide1.xml"
    );
    assert_eq!(
        pkg.next_partname("/ppt/slideLayouts/slideLayout%d.xml")
            .unwrap()
            .as_str(),
        "/ppt/slideLayouts/slideLayout2.xml"
    );
    let main = pkg.main_part().unwrap();
    for name in [
        "/ppt/media/image1.png",
        "/ppt/media/image3.png",
        "/ppt/slides/slide2.xml",
    ] {
        let id = pkg.add_part(
            PackUri::new(name).unwrap(),
            ct::PNG,
            PartKind::Image,
            PartBody::opaque(Vec::new()),
        );
        pkg.rels_mut(Owner::Part(main)).get_or_add(rt::IMAGE, id);
    }
    assert_eq!(
        pkg.next_image_partname("png").unwrap().as_str(),
        "/ppt/media/image2.png"
    );
    assert_eq!(
        pkg.next_partname("/ppt/slides/slide%d.xml")
            .unwrap()
            .as_str(),
        "/ppt/slides/slide1.xml"
    );
    assert_eq!(
        pkg.next_media_partname("mp4").unwrap().as_str(),
        "/ppt/media/media1.mp4"
    );
    let odd = pkg.add_part(
        PackUri::new("/ppt/media/media.mp4").unwrap(),
        ct::MP4,
        PartKind::Media,
        PartBody::opaque(Vec::new()),
    );
    pkg.rels_mut(Owner::Part(main)).get_or_add(rt::MEDIA, odd);
    assert!(matches!(pkg.next_media_partname("mp4"),
        Err(Error::Type(m)) if m == "'<' not supported between instances of 'int' and 'NoneType'"));
}

#[test]
fn renamed_target_keeps_cached_ref_after_first_read() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let main = pkg.main_part().unwrap();
    let rel = pkg.rels(Owner::Package).get("rId1").unwrap();
    assert_eq!(pkg.target_ref(rel).unwrap(), "ppt/presentation.xml");
    pkg.set_partname(main, PackUri::new("/ppt/renamed.xml").unwrap());
    let rel = pkg.rels(Owner::Package).get("rId1").unwrap();
    assert_eq!(pkg.target_ref(rel).unwrap(), "ppt/presentation.xml");
}

#[test]
fn unreachable_parts_are_not_written() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    pkg.add_part(
        PackUri::new("/ppt/orphan.bin").unwrap(),
        "application/octet-stream",
        PartKind::Part,
        PartBody::opaque(b"x".to_vec()),
    );
    let out = members(&save(&pkg));
    assert!(!out.iter().any(|(n, _)| n.contains("orphan")));
}

#[test]
fn extracted_directory_opens_like_the_zip() {
    let src = corpus("minimal.pptx");
    let dir = std::env::temp_dir().join(format!("rusty-pptx-t12-dir-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    for (name, data) in members(&src) {
        let path = dir.join(&name);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, data).unwrap();
    }
    let from_dir = Package::open_path(&dir).unwrap();
    let from_zip = Package::open(&src).unwrap();
    assert_eq!(names(&from_dir), names(&from_zip));
    assert_eq!(save(&from_dir), save(&from_zip));
    let missing = dir.join("nope.pptx");
    let want = format!("Package not found at '{}'", missing.display());
    assert!(matches!(Package::open_path(&missing), Err(Error::PackageNotFound(m)) if m == want));
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn oxml_hand_members_match_the_fast_writers() {
    let mut doc = oxml::relationships_new();
    let root = doc.root();
    oxml::add_rel(&mut doc, root, "rId1", "t&<>\"'", "a b&c/é\t\n", false).unwrap();
    oxml::add_rel(&mut doc, root, "rId2", "x", "http://x?a=1&b=2", true).unwrap();
    let want = concat!(
        "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n",
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">",
        "<Relationship Id=\"rId1\" Type=\"t&amp;&lt;&gt;&quot;'\" Target=\"a b&amp;c/é&#9;&#10;\"/>",
        "<Relationship Id=\"rId2\" Type=\"x\" Target=\"http://x?a=1&amp;b=2\" ",
        "TargetMode=\"External\"/></Relationships>"
    );
    assert_eq!(String::from_utf8(oxml::xml_file_bytes(&doc)).unwrap(), want);
    let fast = oxml::rels_xml([
        oxml::RelItem {
            rid: "rId1",
            reltype: "t&<>\"'",
            target: "a b&c/é\t\n",
            external: false,
        },
        oxml::RelItem {
            rid: "rId2",
            reltype: "x",
            target: "http://x?a=1&b=2",
            external: true,
        },
    ])
    .unwrap();
    assert_eq!(String::from_utf8(fast).unwrap(), want);
    assert_eq!(
        oxml::rels_xml([]).unwrap(),
        oxml::xml_file_bytes(&oxml::relationships_new())
    );

    let parts = [(
        PackUri::new("/ppt/presentation.xml").unwrap(),
        ct::PML_PRESENTATION_MAIN,
    )];
    let fast = content_types::xml_for(parts.iter().map(|(p, c)| (p, Some(*c)))).unwrap();
    let mut slow = oxml::types_new();
    let root = slow.root();
    oxml::add_default(&mut slow, root, "rels", ct::OPC_RELATIONSHIPS).unwrap();
    oxml::add_default(&mut slow, root, "xml", ct::XML).unwrap();
    oxml::add_override(
        &mut slow,
        root,
        "/ppt/presentation.xml",
        ct::PML_PRESENTATION_MAIN,
    )
    .unwrap();
    assert_eq!(fast, slow.to_bytes());
}

#[test]
fn invalid_target_strings_fail_at_save() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let main = pkg.main_part().unwrap();
    pkg.rels_mut(Owner::Part(main))
        .get_or_add_ext_rel(rt::HYPERLINK, "http://x/\u{1}");
    assert!(matches!(pkg.save_with(Vec::new(), SaveOptions::default()),
        Err(Error::Value(m)) if m.starts_with("All strings must be XML compatible")));
}

#[test]
fn parallel_and_serial_agree() {
    let data = corpus("cht-charts.pptx");
    let serial = Package::open_with(&data, &DefaultRegistry, opts(false)).unwrap();
    let parallel = Package::open_with(&data, &DefaultRegistry, opts(true)).unwrap();
    assert_eq!(names(&serial), names(&parallel));
    let save_opts = |p| SaveOptions { parallel: Some(p) };
    let a = serial.save_with(Vec::new(), save_opts(false)).unwrap();
    assert_eq!(a, parallel.save_with(Vec::new(), save_opts(true)).unwrap());
    let items: Vec<u64> = (0..100).collect();
    let mapped = zipio::par_map(&items, true, |&w| w % 7, |&x| x * 2);
    let sizes = [(1 << 18) - 1, 1 << 18, (1 << 20) - 1, 1 << 20];
    assert_eq!(
        sizes.map(|bytes| zipio::save_workers(bytes, 8)),
        [2, 4, 4, 4]
    );
    assert_eq!(sizes.map(|bytes| zipio::save_workers(bytes, 1)), [1; 4]);
    assert_eq!(mapped, (0..100).map(|x| x * 2).collect::<Vec<_>>());
}

#[test]
fn small_opens_stay_on_the_calling_thread_even_with_many_members() {
    let small = || std::iter::repeat_n(3 << 10, 64);
    let large = || std::iter::repeat_n(8 << 10, 64);
    assert!(!OpenOptions::default().parallel_open(64, small()));
    assert!(OpenOptions::default().parallel_open(64, large()));
    assert!(opts(true).parallel_open(64, small()));
    assert!(!opts(false).parallel_open(64, large()));
}

#[test]
fn a_shadowed_large_member_does_not_start_open_workers() {
    use crate::xml::test_trace::Trace;

    let mut entries = members(&corpus("minimal.pptx"));
    let name = "ppt/presentation.xml";
    let first = entries.iter_mut().find(|(path, _)| path == name).unwrap();
    let last = std::mem::replace(&mut first.1, vec![b'x'; 256 << 10]);
    entries.extend((0..32).map(|i| (format!("extra{i}.bin"), vec![0])));
    entries.push((name.into(), last));
    let refs: Vec<_> = entries
        .iter()
        .map(|(name, blob)| (name.as_str(), blob.as_slice()))
        .collect();
    let data = build(&refs);

    let (forced, workers) =
        Trace::observe(|| Package::open_with(&data, &DefaultRegistry, opts(true)));
    let forced = forced.unwrap();
    assert_eq!(workers.workers(), 8);
    let (default, workers) = Trace::observe(|| Package::open(&data));
    assert_eq!(save(&default.unwrap()), save(&forced));
    assert_eq!(workers.workers(), 0);
}

#[test]
fn a_serial_save_reuses_its_compressor_across_members() {
    let pkg = Package::default_template().unwrap();
    let (saved, trace) = crate::xml::test_trace::Trace::observe(|| {
        pkg.save_with(
            Vec::new(),
            SaveOptions {
                parallel: Some(false),
            },
        )
    });
    assert_eq!(trace.workers(), 0);
    assert_eq!(trace.compressors(), 1);
    assert!(!saved.unwrap().is_empty());
}

#[test]
fn a_parallel_save_caps_workers_and_reuses_their_compressors() {
    let mut pkg = Package::default_template().unwrap();
    let main = pkg.main_part().unwrap();
    let payload = vec![b'x'; 16 << 10];
    for i in 0..64 {
        let part = pkg.add_part(
            PackUri::new(format!("/payload{i}.bin")).unwrap(),
            "application/octet-stream",
            PartKind::Part,
            PartBody::opaque(payload.clone()),
        );
        pkg.rels_mut(Owner::Part(main)).get_or_add(rt::MEDIA, part);
    }
    let plan = pkg.save_plan();
    assert_eq!(pkg.save_window(&plan, 0), plan.members().len());
    let (saved, trace) = crate::xml::test_trace::Trace::observe(|| pkg.save(Vec::new()));
    let saved = saved.unwrap();
    assert_eq!(member(&saved, "payload63.bin"), payload);
    assert_eq!(trace.workers(), 4, "worker cap on an eight-core host");
    assert!(
        (1..=4).contains(&trace.compressors()),
        "compressor initializations: {}",
        trace.compressors()
    );
}

#[test]
fn a_save_weighs_the_bytes_it_has_to_deflate() {
    let mut pkg = Package::open(&corpus("cht-charts.pptx")).unwrap();
    let weighed = |pkg: &Package| pkg.save_weight(&pkg.save_plan());
    let written = |pkg: &Package| -> u64 {
        let saved = pkg.save(Vec::new()).unwrap();
        members(&saved)
            .iter()
            .map(|(_, data)| data.len() as u64)
            .sum()
    };
    let close = |pkg: &Package| {
        let (weight, bytes) = (weighed(pkg), written(pkg));
        assert!(
            weight > bytes / 2 && weight < bytes * 2,
            "{weight} for {bytes} bytes"
        );
        weight
    };
    let small = close(&pkg);
    assert_eq!(zipio::save_workers(small, 8), 2, "{small}");
    let main = pkg.main_part().unwrap();
    let tree = pkg.xml_mut(main).unwrap();
    let root = tree.root();
    let text = "x".repeat(3 << 20);
    let child = tree.create(crate::xml::QName::from_parts(None, "big"));
    tree.append(root, child).unwrap();
    tree.set_text(child, Some(&text)).unwrap();
    assert!(close(&pkg) > 3 << 20);
    assert_eq!(zipio::save_workers(weighed(&pkg), 8), 4);
}

#[test]
fn first_error_in_upstream_order_wins_under_parallel_reads() {
    let src = corpus("cht-charts.pptx");
    let mut ms = members(&src);
    let slide = ms
        .iter()
        .position(|(n, _)| n.starts_with("ppt/slides/slide") && n.ends_with(".xml"))
        .unwrap();
    ms[slide].1 = b"<later".to_vec();
    let pres = ms
        .iter()
        .position(|(n, _)| n == "ppt/presentation.xml")
        .unwrap();
    ms[pres].1 = b"<first".to_vec();
    let refs: Vec<(&str, &[u8])> = ms.iter().map(|(n, d)| (n.as_str(), d.as_slice())).collect();
    let data = build(&refs);
    for parallel in [false, true] {
        let got = Package::open_with(&data, &DefaultRegistry, opts(parallel));
        assert!(
            matches!(&got, Err(Error::XmlSyntax { msg, .. }) if msg.contains("first")),
            "{:?}",
            got.err()
        );
    }
}

struct Recorder(Vec<String>);

impl LoadHook for Recorder {
    fn warn(&mut self, message: &str) {
        self.0.push(format!("warn {message}"));
    }

    fn load(&mut self, partname: &PackUri, _ct: &str, kind: PartKind, _blob: &[u8]) -> Result<()> {
        self.0.push(format!("load {partname} {kind:?}"));
        if partname.ends_with("slideLayout1.xml") {
            return Err(Error::Value("layout refused".into()));
        }
        Ok(())
    }
}

/// `PartFactory.part_type_for[ct] = cls` from Python, modelled without Python.
struct Overrides(Vec<(&'static str, PartKind)>);

impl PartRegistry for Overrides {
    fn class_for(&self, content_type: &str) -> PartKind {
        self.0
            .iter()
            .find(|(c, _)| *c == content_type)
            .map_or_else(|| DefaultRegistry.class_for(content_type), |(_, k)| *k)
    }
}

use super::package::LoadHook;
use crate::error::Result;

#[test]
fn registry_mapping_a_registered_type_to_part_skips_its_parse() {
    let src = corpus("minimal.pptx");
    let bad = mutate(
        &src,
        &[("ppt/slideMasters/slideMaster1.xml", Some(b"<broken"))],
    );
    assert!(matches!(Package::open(&bad), Err(Error::XmlSyntax { .. })));
    let plain = Overrides(vec![(ct::PML_SLIDE_MASTER, PartKind::Part)]);
    let pkg = Package::open_with(&bad, &plain, opts(true)).unwrap();
    let master = pkg
        .parts()
        .find(|(_, p)| p.partname().ends_with("slideMaster1.xml"))
        .unwrap()
        .0;
    assert_eq!(pkg.part(master).kind(), PartKind::Part);
    assert_eq!(&*pkg.blob(master).unwrap(), b"<broken");
}

#[test]
fn custom_xml_classes_parse_then_load_in_upstream_order() {
    let src = corpus("minimal.pptx");
    let custom = PartKind::Custom { id: 7, xml: true };
    let registry = Overrides(vec![
        (ct::PML_SLIDE_MASTER, custom),
        (ct::PML_SLIDE_LAYOUT, PartKind::Custom { id: 8, xml: false }),
    ]);
    let mut hook = Recorder(Vec::new());
    let got = Package::open_hooked(&src, &registry, opts(true), &mut hook);
    assert!(matches!(got, Err(Error::Value(m)) if m == "layout refused"));
    assert_eq!(
        hook.0,
        [
            "load /ppt/slideMasters/slideMaster1.xml Custom { id: 7, xml: true }",
            "load /ppt/slideLayouts/slideLayout1.xml Custom { id: 8, xml: false }",
        ]
    );
    let bad = mutate(
        &src,
        &[("ppt/slideMasters/slideMaster1.xml", Some(b"<broken"))],
    );
    let mut hook = Recorder(Vec::new());
    let got = Package::open_hooked(&bad, &registry, opts(true), &mut hook);
    assert!(
        matches!(got, Err(Error::XmlSyntax { .. })),
        "the parse comes before load"
    );
    assert!(hook.0.is_empty());
    let only_xml = Overrides(vec![(ct::PML_SLIDE_MASTER, custom)]);
    let pkg =
        Package::open_hooked(&src, &only_xml, opts(false), &mut Recorder(Vec::new())).unwrap();
    let master = pkg
        .parts()
        .find(|(_, p)| p.partname().ends_with("slideMaster1.xml"))
        .unwrap()
        .0;
    assert!(pkg.part(master).body().is_xml());
}

struct Failing;

impl PartRegistry for Failing {
    fn class_for(&self, _content_type: &str) -> PartKind {
        PartKind::Part
    }

    fn try_class_for(&self, content_type: &str) -> Result<PartKind> {
        if content_type == ct::PML_SLIDE_LAYOUT {
            return Err(Error::Value("registry refused".into()));
        }
        Ok(DefaultRegistry.class_for(content_type))
    }
}

#[test]
fn a_registry_error_comes_where_the_part_is_constructed() {
    let src = corpus("minimal.pptx");
    let got = Package::open_with(&src, &Failing, opts(true));
    assert!(matches!(got, Err(Error::Value(m)) if m == "registry refused"));
    let bad = mutate(
        &src,
        &[("ppt/slideMasters/slideMaster1.xml", Some(b"<broken"))],
    );
    let got = Package::open_with(&bad, &Failing, opts(true));
    assert!(
        matches!(got, Err(Error::XmlSyntax { .. })),
        "an earlier part's parse error comes before the registry error"
    );
}

struct Replacing;

impl LoadHook for Replacing {
    fn load_part(
        &mut self,
        _partname: &PackUri,
        _ct: &str,
        _kind: PartKind,
        _blob: Blob,
        tree: Option<Document>,
    ) -> Result<PartBody> {
        assert!(tree.is_none(), "an xml:false class gets the bytes only");
        Ok(PartBody::from_document(Document::parse(b"<a/>")?))
    }
}

#[test]
fn a_hook_decides_the_body_of_a_custom_part() {
    let src = corpus("minimal.pptx");
    let registry = Overrides(vec![(
        ct::PML_SLIDE_MASTER,
        PartKind::Custom { id: 1, xml: false },
    )]);
    let pkg = Package::open_hooked(&src, &registry, opts(true), &mut Replacing).unwrap();
    let master = pkg
        .parts()
        .find(|(_, p)| p.partname().ends_with("slideMaster1.xml"))
        .unwrap()
        .0;
    assert!(
        pkg.blob(master).unwrap().ends_with(b"<a/>\n")
            || pkg.blob(master).unwrap().ends_with(b"<a/>")
    );
}

#[test]
fn a_detached_package_takes_parts_and_swaps_trees_whole() {
    let mut pkg = Package::detached();
    assert!(pkg.parts().next().is_none());
    assert_eq!(pkg.rels(Owner::Package).len(), 0);
    let a = pkg.add_part(
        PackUri::new("/a.xml").unwrap(),
        "application/xml",
        PartKind::Part,
        PartBody::from_document(Document::parse(b"<a/>").unwrap()),
    );
    let b = pkg.add_part(
        PackUri::new("/b.xml").unwrap(),
        "application/xml",
        PartKind::Part,
        PartBody::from_document(Document::parse(b"<b/>").unwrap()),
    );
    let (da, db) = pkg.xml_pair_mut(b, a).unwrap();
    assert!(da.to_bytes().ends_with(b"<b/>"));
    assert!(db.to_bytes().ends_with(b"<a/>"));
    assert!(pkg.xml_pair_mut(a, a).is_err());
    let old = pkg.replace_body(a, PartBody::opaque(b"x".to_vec()));
    assert!(old.tree().unwrap().to_bytes().ends_with(b"<a/>"));
    assert_eq!(&*pkg.blob(a).unwrap(), b"x");
}

fn zip64_member(
    name: &str,
    payload: &[u8],
    file_size: u64,
    compress_size: u64,
    offset: u64,
) -> Vec<u8> {
    let data = deflate_raw(payload);
    let mut out = Vec::new();
    out.extend_from_slice(b"PK\x03\x04");
    out.extend_from_slice(&[45, 0, 0, 0, 8, 0, 0, 0, 33, 0]);
    out.extend_from_slice(&crc32fast::hash(payload).to_le_bytes());
    out.extend_from_slice(&(data.len() as u32).to_le_bytes());
    out.extend_from_slice(&(payload.len() as u32).to_le_bytes());
    out.extend_from_slice(&(name.len() as u16).to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(name.as_bytes());
    out.extend_from_slice(&data);
    let cd_at = out.len();
    let mut cd = Vec::new();
    cd.extend_from_slice(b"PK\x01\x02");
    cd.extend_from_slice(&[45, 3, 45, 0, 0, 0, 8, 0, 0, 0, 33, 0]);
    cd.extend_from_slice(&crc32fast::hash(payload).to_le_bytes());
    cd.extend_from_slice(&u32::MAX.to_le_bytes());
    cd.extend_from_slice(&u32::MAX.to_le_bytes());
    cd.extend_from_slice(&(name.len() as u16).to_le_bytes());
    cd.extend_from_slice(&28u16.to_le_bytes());
    cd.extend_from_slice(&[0; 10]);
    cd.extend_from_slice(&u32::MAX.to_le_bytes());
    cd.extend_from_slice(name.as_bytes());
    cd.extend_from_slice(&1u16.to_le_bytes());
    cd.extend_from_slice(&24u16.to_le_bytes());
    cd.extend_from_slice(&file_size.to_le_bytes());
    cd.extend_from_slice(&compress_size.to_le_bytes());
    cd.extend_from_slice(&offset.to_le_bytes());
    out.extend_from_slice(&cd);
    out.extend_from_slice(b"PK\x05\x06");
    out.extend_from_slice(&[0, 0, 0, 0, 1, 0, 1, 0]);
    out.extend_from_slice(&(cd.len() as u32).to_le_bytes());
    out.extend_from_slice(&(cd_at as u32).to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes());
    out
}

fn deflate_raw(data: &[u8]) -> Vec<u8> {
    zipio::deflate(data)
}

#[test]
/// Expected outcomes from CPython 3.13.11 `zipfile` on the same bytes.
fn hostile_zip64_sizes_and_offsets_do_not_overflow() {
    let payload: &[u8] = b"hello";
    let ok = zip64_member("a", payload, 5, 7, 0);
    assert_eq!(ZipArchive::new(&ok).unwrap().read(0).unwrap(), payload);
    let huge_size = zip64_member("a", payload, u64::MAX, 7, 0);
    assert_eq!(
        ZipArchive::new(&huge_size).unwrap().read(0).unwrap(),
        payload
    );
    let huge_compressed = zip64_member("a", payload, 5, u64::MAX - 3, 0);
    assert!(matches!(ZipArchive::new(&huge_compressed).unwrap().read(0),
        Err(Error::BadZip(m)) if m == "Overlapped entries: 'a' (possible zip bomb)"));
    let huge_offset = zip64_member("a", payload, 5, 7, u64::MAX - 1);
    assert!(matches!(ZipArchive::new(&huge_offset).unwrap().read(0),
        Err(Error::Overflow(m)) if m == "Python int too large to convert to C ssize_t"));
    let past_end = zip64_member("a", payload, 5, 7, 1 << 40);
    assert!(matches!(ZipArchive::new(&past_end).unwrap().read(0),
        Err(Error::BadZip(m)) if m == "Truncated file header"));
}

#[test]
fn undecodable_utf8_names_raise_unicode_decode_error() {
    let mut data = build(&[("a\u{e9}", b"x")]);
    let at = data
        .windows(3)
        .rposition(|w| w == "a\u{e9}".as_bytes())
        .unwrap();
    data[at + 1] = 0xff;
    data[at + 2] = b'b';
    match ZipArchive::new(&data) {
        Err(e @ Error::UnicodeDecode { .. }) => assert_eq!(
            e.to_string(),
            "'utf-8' codec can't decode byte 0xff in position 1: invalid start byte"
        ),
        other => panic!("{:?}", other.err()),
    }
}

#[test]
fn bzip2_members_are_read() {
    use std::io::Write as _;
    let payload = b"<p:sld/>".repeat(50);
    let mut enc = bzip2::write::BzEncoder::new(Vec::new(), bzip2::Compression::default());
    enc.write_all(&payload).unwrap();
    let compressed = enc.finish().unwrap();
    let mut zip = build(&[("x", &payload)]);
    let deflated = zipio::deflate(&payload);
    let start = 30 + 1;
    let mut out = zip[..start].to_vec();
    out[8] = 12;
    out[18..22].copy_from_slice(&(compressed.len() as u32).to_le_bytes());
    out.extend_from_slice(&compressed);
    let cd = zip.split_off(start + deflated.len());
    let cd_at = out.len();
    let mut cd = cd;
    cd[10] = 12;
    cd[20..24].copy_from_slice(&(compressed.len() as u32).to_le_bytes());
    let n = cd.len();
    cd[n - 6..n - 2].copy_from_slice(&(cd_at as u32).to_le_bytes());
    out.extend_from_slice(&cd);
    assert_eq!(ZipArchive::new(&out).unwrap().read(0).unwrap(), payload);
}

#[test]
fn media_sort_errors_name_the_compared_types() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let main = pkg.main_part().unwrap();
    for name in ["/ppt/media/media.mp4", "/ppt/media/media.mov"] {
        let id = pkg.add_part(
            PackUri::new(name).unwrap(),
            ct::MP4,
            PartKind::Media,
            PartBody::opaque(Vec::new()),
        );
        pkg.rels_mut(Owner::Part(main)).get_or_add(rt::MEDIA, id);
    }
    assert!(matches!(pkg.next_media_partname("mp4"),
        Err(Error::Type(m)) if m == "'<' not supported between instances of 'NoneType' and 'NoneType'"));
}

#[test]
fn partname_templates_format_like_python() {
    let pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let err = |t: &str| match pkg.next_partname(t) {
        Err(e) => e.to_string(),
        Ok(p) => p.to_string(),
    };
    assert_eq!(
        err("/a%q%d"),
        "unsupported format character 'q' (0x71) at index 3"
    );
    assert_eq!(err("/a%d%d"), "not enough arguments for format string");
    assert_eq!(
        err("/a"),
        "not all arguments converted during string formatting"
    );
    assert_eq!(err("/a%"), "incomplete format");
    assert_eq!(err("/a%03d.xml"), "/a001.xml");
}

fn inflate(data: &[u8]) -> Vec<u8> {
    use std::io::Read;
    let mut out = Vec::new();
    flate2::read::DeflateDecoder::new(data)
        .read_to_end(&mut out)
        .unwrap();
    out
}

#[test]
fn deflate_split_pieces_form_one_stream() {
    // probe of zlib.compressobj(-1, DEFLATED, -15) on act-props.pptm's [Content_Types].xml:
    // compress() returned b"" and flush() all 507 bytes; a 1 MB payload makes compress() emit.
    let small = member(&corpus("act-props.pptm"), "[Content_Types].xml");
    let d = Deflated::new("[Content_Types].xml", &small);
    assert_eq!(d.split, 0);
    assert_eq!(inflate(&d.data), small);
    let big: Vec<u8> = (0..1_000_000u32)
        .flat_map(|i| i.wrapping_mul(2_654_435_761).to_le_bytes())
        .collect();
    let d = Deflated::new("big.bin", &big);
    assert!(d.split > 0 && d.split < d.data.len());
    assert_eq!(inflate(&d.data), big);
}

#[test]
fn save_plan_lists_members_in_package_writer_order() {
    let pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let plan = pkg.save_plan();
    let mut written = Vec::new();
    for &m in plan.members() {
        if let Some(d) = pkg.save_member(&plan, m).unwrap() {
            written.push(d.name);
        }
    }
    let saved = pkg.save(Vec::new()).unwrap();
    let names: Vec<String> = members(&saved).into_iter().map(|(n, _)| n).collect();
    assert_eq!(written, names);
    assert_eq!(
        &plan.members()[..2],
        &[SaveMember::ContentTypes, SaveMember::PackageRels]
    );
}

#[test]
fn save_member_fails_where_upstream_serialization_fails() {
    let mut pkg = Package::open(&corpus("act-props.pptm")).unwrap();
    let main = pkg.main_part().unwrap();
    pkg.rels_mut(Owner::Part(main))
        .get_or_add_ext_rel(rt::HYPERLINK, "http://x/\u{1}");
    let plan = pkg.save_plan();
    let results = pkg.save_members(&plan, Some(true));
    let first_err = results.iter().position(Result::is_err).unwrap();
    assert_eq!(plan.members()[first_err], SaveMember::Rels(main));
    let before: Vec<_> = results[..first_err]
        .iter()
        .filter_map(|r| r.as_ref().unwrap().as_ref().map(|d| d.name.clone()))
        .collect();
    // probe: python-pptx's partial save of this deck holds these five members
    assert_eq!(
        before,
        [
            "[Content_Types].xml",
            "_rels/.rels",
            "docProps/core.xml",
            "docProps/thumbnail.jpeg",
            "ppt/presentation.xml"
        ]
    );
}

#[test]
fn open_blobs_equals_open() {
    let data = corpus("cht-charts.pptx");
    let blobs = members(&data)
        .into_iter()
        .map(|(n, b)| (format!("/{n}"), b))
        .collect();
    let from_blobs = Package::open_blobs(
        blobs,
        &DefaultRegistry,
        OpenOptions::default(),
        &mut Warnings::default(),
    )
    .unwrap();
    let direct = Package::open(&data).unwrap();
    assert_eq!(names(&from_blobs), names(&direct));
    assert_eq!(
        from_blobs.save(Vec::new()).unwrap(),
        direct.save(Vec::new()).unwrap()
    );
}

#[test]
fn frame_records_follow_zipinfo() {
    let d = Deflated::new("a.xml", b"<a/>");
    let info = d.info();
    let dd = zipio::local_header(&info, zipio::FLAG_DATA_DESCRIPTOR, info.crc, 9, 4, false);
    assert_eq!(&dd[6..8], &0x0008u16.to_le_bytes());
    assert_eq!(
        &dd[14..26],
        &[0u8; 12],
        "CRC and sizes are zero under a data descriptor"
    );
    let first = zipio::local_header(&info, 0, 0, 0, info.file_size, false);
    assert_eq!(&first[14..22], &[0u8; 8]);
    assert_eq!(
        &first[22..26],
        &4u32.to_le_bytes(),
        "file_size is known before writing"
    );
    assert_eq!(zipio::data_descriptor(&info, false).len(), 16);
    assert_eq!(zipio::data_descriptor(&info, true).len(), 24);
    let (central, extra) = zipio::central_entry(&info, 0, 1 << 32);
    assert_eq!(central[4], 45);
    assert_eq!(extra.len(), 12);
}

#[test]
fn deflate_output_stays_within_the_bound_and_non_zip64_members_stay_below_the_limit() {
    let mut x = 0x9e37_79b9_7f4a_7c15u64;
    let noise: Vec<u8> = (0..1 << 20)
        .map(|_| {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            x as u8
        })
        .collect();
    let (deflated, split) = zipio::deflate_split(&noise);
    assert!(deflated.len() <= zipio::deflate_bound(noise.len()));
    assert!(split <= deflated.len());
    let largest_non_zip64 = (((1u64 << 31) - 1) as f64 / 1.05) as usize;
    assert!(
        (zipio::deflate_bound(largest_non_zip64) as u64) < (1 << 31) - 1,
        "a member written without ZIP64 headers cannot deflate past the limit"
    );
}

use super::zipio::{Overlap, Seek, Ties, ZipMode};

fn shared_header_zip() -> Vec<u8> {
    let mut data = build(&[("a", b"x")]);
    let end = data.len() - 22;
    let cd_size = u32::from_le_bytes(data[end + 12..end + 16].try_into().unwrap()) as usize;
    let cd_at = end - cd_size;
    let entry = data[cd_at..end].to_vec();
    data.splice(end..end, entry.iter().copied());
    let end = end + entry.len();
    data[end + 8..end + 10].copy_from_slice(&2u16.to_le_bytes());
    data[end + 10..end + 12].copy_from_slice(&2u16.to_le_bytes());
    data[end + 12..end + 16].copy_from_slice(&((2 * cd_size) as u32).to_le_bytes());
    data
}

/// Expected outcomes from CPython 3.12.3 / 3.13.0 (`Strict`, `LaterEntry`) and 3.13.11
/// (`WarnShared`, `EarlierEntry`) on the same archive.
#[test]
fn shared_headers_follow_the_interpreters_zipfile() {
    let data = shared_header_zip();
    let mode = |overlap, ties| ZipMode {
        overlap,
        ties,
        ..ZipMode::default()
    };
    let read_last = |m: ZipMode| {
        let z = ZipArchive::with_mode(&data, m).unwrap();
        z.read(z.index_of("a").unwrap())
    };
    assert_eq!(
        read_last(mode(Overlap::WarnShared, Ties::EarlierEntry)).unwrap(),
        b"x"
    );
    assert!(matches!(read_last(mode(Overlap::Strict, Ties::LaterEntry)),
        Err(Error::BadZip(m)) if m == "Overlapped entries: 'a' (possible zip bomb)"));
    assert_eq!(
        read_last(mode(Overlap::Unchecked, Ties::LaterEntry)).unwrap(),
        b"x"
    );
    let z = ZipArchive::with_mode(&data, mode(Overlap::WarnShared, Ties::EarlierEntry)).unwrap();
    let mut warnings = Vec::new();
    z.read_warn(0, &mut warnings).unwrap();
    assert_eq!(warnings, ["Overlapped entries: 'a' (possible zip bomb)"]);
}

/// Probed through `pptx.package.Package.open` on CPython 3.13.11.
#[test]
fn seek_errors_depend_on_the_source_kind() {
    let mut data = corpus("minimal.pptx");
    let end = data.len() - 22;
    let off = u32::from_le_bytes(data[end + 16..end + 20].try_into().unwrap()) + 983;
    data[end + 16..end + 20].copy_from_slice(&off.to_le_bytes());
    let open = |seek| {
        let opts = OpenOptions {
            zip: ZipMode {
                seek,
                ..ZipMode::default()
            },
            ..OpenOptions::default()
        };
        Package::open_with(&data, &DefaultRegistry, opts)
            .err()
            .unwrap()
    };
    assert_eq!(open(Seek::Memory).to_string(), "negative seek value -983");
    assert!(matches!(open(Seek::File), Error::Io(e) if e.raw_os_error() == Some(22)));
    let huge = zip64_member("a", b"hello", 5, 7, u64::MAX - 1);
    let file = ZipMode {
        seek: Seek::File,
        ..ZipMode::default()
    };
    assert!(
        matches!(ZipArchive::with_mode(&huge, file).unwrap().read(0),
        Err(Error::Value(m)) if m == "cannot fit 'int' into an offset-sized integer")
    );
}

#[test]
fn content_types_member_can_also_be_a_part() {
    let src = corpus("minimal.pptx");
    let rels = String::from_utf8(member(&src, "_rels/.rels"))
        .unwrap()
        .replace(
            "Target=\"docProps/app.xml\"",
            "Target=\"[Content_Types].xml\"",
        );
    let data = mutate(&src, &[("_rels/.rels", Some(rels.as_bytes()))]);
    let pkg = Package::open(&data).unwrap();
    assert!(names(&pkg).contains(&"/[Content_Types].xml".to_string()));
    let saved = members(&save(&pkg));
    assert_eq!(
        saved
            .iter()
            .filter(|(n, _)| n == "[Content_Types].xml")
            .count(),
        2
    );
}

/// One member with method `method`, compressed bytes `compressed`, and the declared
/// `file_size` / CRC of `declared`.
fn member_with(method: u16, compressed: &[u8], declared: &[u8]) -> Vec<u8> {
    let crc = crc32fast::hash(declared).to_le_bytes();
    let (csize, usize_) = (
        (compressed.len() as u32).to_le_bytes(),
        (declared.len() as u32).to_le_bytes(),
    );
    let mut out = b"PK\x03\x04".to_vec();
    out.extend_from_slice(&[20, 0, 0, 0]);
    out.extend_from_slice(&method.to_le_bytes());
    out.extend_from_slice(&[0, 0, 33, 0]);
    out.extend_from_slice(&crc);
    out.extend_from_slice(&csize);
    out.extend_from_slice(&usize_);
    out.extend_from_slice(&[1, 0, 0, 0, b'x']);
    out.extend_from_slice(compressed);
    let cd_at = out.len();
    let mut cd = b"PK\x01\x02".to_vec();
    cd.extend_from_slice(&[20, 3, 20, 0, 0, 0]);
    cd.extend_from_slice(&method.to_le_bytes());
    cd.extend_from_slice(&[0, 0, 33, 0]);
    cd.extend_from_slice(&crc);
    cd.extend_from_slice(&csize);
    cd.extend_from_slice(&usize_);
    cd.extend_from_slice(&[1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
    cd.push(b'x');
    out.extend_from_slice(&cd);
    out.extend_from_slice(b"PK\x05\x06\0\0\0\0\x01\0\x01\0");
    out.extend_from_slice(&(cd.len() as u32).to_le_bytes());
    out.extend_from_slice(&(cd_at as u32).to_le_bytes());
    out.extend_from_slice(&[0, 0]);
    out
}

/// zipfile keeps a member's output up to its declared `file_size` (then checks the CRC of
/// that), so a stream decoding to more is no error and no memory spent past the size.
#[test]
fn bzip2_and_lzma_output_stops_at_the_declared_size() {
    use std::io::Write as _;
    let big = vec![0u8; 4 << 20];
    let mut enc = bzip2::write::BzEncoder::new(Vec::new(), bzip2::Compression::best());
    enc.write_all(&big).unwrap();
    let bz = enc.finish().unwrap();
    let mut lz = Vec::new();
    lzma_rs::lzma_compress(&mut std::io::Cursor::new(&big[..1 << 20]), &mut lz).unwrap();
    let mut framed = vec![9, 4, 5, 0];
    framed.extend_from_slice(&lz[..5]);
    framed.extend_from_slice(&lz[13..]);
    for (method, compressed) in [(12u16, &bz), (14, &framed)] {
        let zip = member_with(method, compressed, &[0; 5]);
        let z = ZipArchive::new(&zip).unwrap();
        assert_eq!(z.read(0).unwrap(), [0; 5], "method {method}");
        let wrong = member_with(method, compressed, &[1; 5]);
        let z = ZipArchive::new(&wrong).unwrap();
        assert!(
            matches!(z.read(0),
            Err(Error::BadZip(m)) if m == "Bad CRC-32 for file 'x'"),
            "method {method}"
        );
    }
}

fn fmt_err(template: &str, n: i64) -> (&'static str, String) {
    match pyformat::format_int(template, n) {
        Err(Error::Value(m)) => ("ValueError", m),
        Err(Error::Overflow(m)) => ("OverflowError", m),
        Err(Error::Memory) => ("MemoryError", String::new()),
        Err(Error::Type(m)) => ("TypeError", m),
        other => panic!("{template:?} gave {other:?}"),
    }
}

#[test]
fn float_precision_within_1024_of_int_max_is_too_big_where_the_interpreter_caps_it() {
    for conv in ["e", "E", "f", "F", "g", "G"] {
        for alt in ["", "#"] {
            let template = format!("%{alt}.2147482625{conv}");
            assert_eq!(
                pyformat::format_int_capped(&template, 1, true)
                    .unwrap_err()
                    .to_string(),
                "precision too big",
                "{template}"
            );
        }
    }
    assert!(matches!(
        pyformat::format_int_capped("%.2147483647e", 1, true),
        Err(Error::Value(_))
    ));
    assert_eq!(
        pyformat::format_int_capped("%.2147482625s", 7, true).unwrap(),
        "7"
    );
    assert_eq!(
        pyformat::format_int_capped("%.2147483647c", 65, true).unwrap(),
        "A"
    );
    assert!(matches!(
        pyformat::format_int_capped("%.2147483645d", 1, true),
        Err(Error::Overflow(_))
    ));
}

#[test]
fn cpython_315_reports_the_directive_position_for_field_overflow() {
    // CPython 3.15.2 probe through python-pptx 1.0.2: the native differential in
    // tests/opc/test_round3.py uses these same templates, including escaped percent signs.
    for (template, expected) in [
        ("/ppt/x%.2147483648g.xml", "precision too big at position 6"),
        (
            "/ppt/é%%%%%.2147483648s.xml",
            "precision too big at position 10",
        ),
        (
            "/ppt/x%9223372036854775808s.xml",
            "width too big at position 6",
        ),
        ("/ppt/x%.2147482624g.xml", "precision too big"),
    ] {
        assert_eq!(
            pyformat::format_int_with(template, 42, true, true)
                .unwrap_err()
                .to_string(),
            expected,
            "{template}"
        );
    }
}

#[test]
fn format_field_sizes_are_limited_like_cpython() {
    let want = |t: &str, n: i64, e: &str, m: &str| assert_eq!(fmt_err(t, n), (e, m.into()), "{t}");
    want("%.2147483648s", 1, "ValueError", "precision too big");
    want("%.2147483648d", 1, "ValueError", "precision too big");
    want(
        "%.99999999999999999999s",
        1,
        "ValueError",
        "precision too big",
    );
    want("%9223372036854775808s", 1, "ValueError", "width too big");
    want("%99999999999999999999d", 1, "ValueError", "width too big");
    want("%9223372036854775807s", 1, "MemoryError", "");
    want("%.2147483645d", 1, "OverflowError", "precision too large");
    want("%.2147483645x", 1, "OverflowError", "precision too large");
    want("%#.2147483647o", 1, "OverflowError", "precision too large");
    want(
        "%.*s",
        1 << 31,
        "OverflowError",
        "Python int too large to convert to C int",
    );
    assert_eq!(pyformat::format_int("%.2147483647s", 7).unwrap(), "7");
    assert_eq!(pyformat::format_int("%.2147483647c", 65).unwrap(), "A");
    want(
        "%.*s",
        5,
        "TypeError",
        "not enough arguments for format string",
    );
}

#[test]
fn format_floats_with_huge_precision_pad_instead_of_panicking() {
    let f = |t: &str, n: i64| pyformat::format_int(t, n).unwrap();
    let long = f("%.70000f", 5);
    assert_eq!(long.len(), 70002);
    assert!(long.starts_with("5.000") && long.ends_with("000"));
    let e = f("%.70000e", 5);
    assert_eq!(e.len(), 70006);
    assert!(e.starts_with("5.000") && e.ends_with("0e+00"));
    assert_eq!(f("%#.70000g", 5).len(), 70001);
    assert_eq!(f("%.70000g", 5), "5");
    assert_eq!(f("%.2147483647e", 5), "5e+00");
    assert_eq!(f("%#.2147483647e", 5), "5.e+00");
}

const ZSTD_OK: &str = "28b52ffd60db1185010074023c703a736c6420786d6c6e733a703d2778273e68656c6c6f20776f726c64203c2f703a736c643e0100c7cafbe204";

fn hex(s: &str) -> Vec<u8> {
    (0..s.len() / 2)
        .map(|i| u8::from_str_radix(&s[2 * i..2 * i + 2], 16).unwrap())
        .collect()
}

fn unzstd(frame: &[u8]) -> std::result::Result<(Vec<u8>, bool), &'static str> {
    let mut out = Vec::new();
    let eof = zstd::decompress(frame, &mut |d| out.extend_from_slice(d))?;
    Ok((out, eof))
}

#[test]
fn zstd_frames_decode_and_fail_with_libzstd_texts() {
    let frame = hex(ZSTD_OK);
    let (out, eof) = unzstd(&frame).unwrap();
    assert!(eof && out.len() == 4827 && out.starts_with(b"<p:sld xmlns:p='x'>hello world"));

    let mut bad_size = frame.clone();
    bad_size[5] = 0xdb;
    bad_size[6] = 0xf7;
    assert_eq!(unzstd(&bad_size), Err("Data corruption detected"));
    let mut bad_magic = frame.clone();
    bad_magic[0] ^= 1;
    assert_eq!(unzstd(&bad_magic), Err("Unknown frame descriptor"));
    let mut reserved = frame.clone();
    reserved[4] |= 0x08;
    assert_eq!(unzstd(&reserved), Err("Unsupported frame parameter"));
    let mut dict = frame.clone();
    dict.splice(4..5, [0x61, 7]);
    assert_eq!(unzstd(&dict), Err("Dictionary mismatch"));
    assert_eq!(unzstd(&frame[..7]), Ok((Vec::new(), false)));
    assert_eq!(unzstd(&frame[..2]), Ok((Vec::new(), false)));
    assert_eq!(unzstd(&[0x29]), Err("Unknown frame descriptor"));
    let skippable = hex("502a4d1803000000aabbcc");
    assert_eq!(unzstd(&skippable), Ok((Vec::new(), true)));
    assert_eq!(unzstd(&skippable[..10]), Ok((Vec::new(), false)));
}

fn json_frame(name: &str) -> Vec<u8> {
    let json = include_str!("../../../../tests/opc/data/zstd_frames.json");
    let from = json.find(&format!("\"{name}\"")).unwrap();
    let key = json[from..].find("\"frame\": \"").unwrap() + from + 10;
    hex(&json[key..key + json[key..].find('"').unwrap()])
}

#[test]
fn huffman_fast_loop_keeps_what_it_decoded_from_a_damaged_stream() {
    let mut frame = json_frame("level19_no_checksum");
    let good = unzstd(&frame).unwrap().0;
    assert_eq!(crc32fast::hash(&good), 0xc50e_bc6e);
    frame[15] ^= 0x20;
    let fast = zstd::with_dispatch(true, || unzstd(&frame)).unwrap().0;
    assert_eq!(fast.len(), 2766);
    assert_eq!(crc32fast::hash(&fast), 0xbf42_a1b6);
    assert_ne!(fast, good);
    let strict = zstd::with_dispatch(false, || unzstd(&frame));
    assert_eq!(strict, Err("Data corruption detected"));
}

#[test]
fn twelve_bit_double_symbol_table_reloads_after_four_symbols() {
    let frame = include_bytes!("../../../../tests/opc/data/log12-32.zst");
    for fast in [true, false] {
        let out = zstd::with_dispatch(fast, || unzstd(frame)).unwrap().0;
        let mut want = vec![12u8; 1024];
        want.extend([0u8; 16]);
        want.push(12);
        want.extend([0u8; 15]);
        assert_eq!(out, want, "fast={fast}");
    }
}

#[test]
fn huffman_dispatches_agree_on_undamaged_frames() {
    for (name, crc) in [
        ("checksum_huffman_4stream", 0xf210_53ddu32),
        ("level19_no_checksum", 0xc50e_bc6e),
        ("no_content_size", 0x9791_340f),
    ] {
        let frame = json_frame(name);
        for fast in [true, false] {
            let out = zstd::with_dispatch(fast, || unzstd(&frame)).unwrap().0;
            assert_eq!(crc32fast::hash(&out), crc, "{name} fast={fast}");
        }
    }
}

#[test]
fn xxh64_known_answers() {
    for (text, want) in [
        ("", 0xEF46_DB37_51D8_E999u64),
        ("a", 0xD24E_C4F1_A98C_6E5B),
        ("abc", 0x44BC_2CF5_AD77_0999),
        (
            "Nobody inspects the spammish repetition",
            0xFBCE_A83C_8A37_8BF1,
        ),
    ] {
        let mut x = zstd::Xxh64::new();
        x.update(text.as_bytes());
        assert_eq!(x.digest(), want, "{text:?}");
    }
}

/// Decoded bytes collected, with room for the history up to `limit` bytes.
struct Collect {
    out: Vec<u8>,
    limit: usize,
}

impl super::lzma::Output for Collect {
    fn push(&mut self, data: &[u8]) {
        self.out.extend_from_slice(data);
    }

    fn grow(&mut self, history: &mut Vec<u8>, additional: usize) -> bool {
        history.len() + additional <= self.limit && history.try_reserve_exact(additional).is_ok()
    }
}

#[test]
fn lzma_stops_where_liblzma_does() {
    use super::lzma::{Failure, decompress};
    let props = [0x5d, 0x00, 0x00, 0x80, 0x00];
    let run = |stream: &[u8]| {
        let mut out = Collect {
            out: Vec::new(),
            limit: usize::MAX,
        };
        let r = decompress(&props, stream, &mut out);
        (r, out.out)
    };
    assert_eq!(run(&[]), (Ok(false), vec![]));
    assert_eq!(run(&[0, 0x1e, 0x1c]), (Ok(false), vec![]));
    assert_eq!(run(&[0, 0, 0, 0]), (Ok(false), vec![]));
    assert_eq!(run(&[1]), (Err(Failure::Corrupt), vec![]));
}

// Generated 2026-11-30 with `lzma.LZMACompressor(FORMAT_RAW, [{"id": FILTER_LZMA1, "dict_size":
// 4096, "lc": 3, "lp": 0, "pb": 2}])` over 300000 zero bytes.
const ZEROS_300K: &str = "00006ffdffffa3b7ff473e481572396151b89228e6a38607f9eee41e82d32fc53a3c014bb17ec98a8a4d2fa30dd97fa6e38c231153e05918c5758ae277f8b6947f0c6ac0de744964e2e95c53b204d8f7440cab5f0d6d46e9e5c37688b79657acb64de1691d6ffb4b88106c358c4f0023fffff2c88000";

#[test]
fn lzma_history_grows_only_where_the_output_allows() {
    use super::lzma::{Failure, decompress};
    let stream: Vec<u8> = (0..ZEROS_300K.len() / 2)
        .map(|i| u8::from_str_radix(&ZEROS_300K[2 * i..2 * i + 2], 16).unwrap())
        .collect();
    let props = [0x5d, 0x00, 0x10, 0x00, 0x00];
    let mut roomy = Collect {
        out: Vec::new(),
        limit: usize::MAX,
    };
    assert_eq!(decompress(&props, &stream, &mut roomy), Ok(true));
    assert_eq!(roomy.out, vec![0u8; 300_000]);
    let mut tight = Collect {
        out: Vec::new(),
        limit: 2_000,
    };
    assert_eq!(
        decompress(&props, &stream, &mut tight),
        Err(Failure::Memory)
    );
}

#[test]
fn a_relationship_keeps_its_lazy_values_when_it_moves_between_collections() {
    use std::sync::Arc;
    let lazy = Arc::new(RelLazy::default());
    lazy.seed_target_ref("b.bin".into());
    let mut before = Rels::new("/");
    before.insert_internal_with("rId1", "t", PartId::numbered(3), lazy.clone());
    let moved = before.pop("rId1").unwrap();
    assert!(Arc::ptr_eq(moved.lazy(), &lazy));
    let mut after = Rels::new("/");
    after.insert_internal_with("rId7", "t", PartId::numbered(4), moved.lazy().clone());
    assert_eq!(
        after.get("rId7").unwrap().lazy().target_ref(),
        Some("b.bin")
    );
    assert_eq!(lazy.seed_target_ref("other".into()), "b.bin");
}

// Probe 2026-11-22 (python-pptx 1.0.2, relate_to(a, SLIDE_LAYOUT) then relate_to(b, SLIDE_LAYOUT)
// for objects that are not parts): the first gives rId7, every later call raises AssertionError.
#[test]
fn a_second_relationship_of_a_type_after_an_object_target_asserts() {
    let mut rels = Rels::new("/ppt");
    assert_eq!(
        rels.try_get_or_add(rt::SLIDE, Target::Object(0)).unwrap(),
        "rId1"
    );
    assert!(matches!(
        rels.try_get_or_add(rt::SLIDE, Target::Object(1)),
        Err(Error::Assertion)
    ));
    assert!(matches!(
        rels.try_get_or_add(rt::SLIDE, Target::Object(0)),
        Err(Error::Assertion)
    ));
    assert!(matches!(
        rels.try_get_or_add(rt::SLIDE, Target::Part(PartId::numbered(3))),
        Err(Error::Assertion)
    ));
    assert_eq!(
        rels.try_get_or_add(rt::IMAGE, Target::Part(PartId::numbered(3)))
            .unwrap(),
        "rId2"
    );
    assert_eq!(rels.len(), 2);
}

// Probe 2026-11-22: the same walk skips external relationships of the type before it compares.
#[test]
fn the_matching_walk_skips_external_relationships() {
    let mut rels = Rels::new("/ppt");
    rels.get_or_add_ext_rel(rt::HYPERLINK, "https://example.test");
    assert_eq!(
        rels.try_get_or_add(rt::HYPERLINK, Target::Object(0))
            .unwrap(),
        "rId2"
    );
    assert!(
        rels.try_get_or_add(rt::HYPERLINK, Target::Part(PartId::numbered(1)))
            .is_err()
    );
}

// review T24-I4: a part may have no content type (python-pptx stores what it is given); only
// serializing `[Content_Types].xml` needs a string. Probe 2026-11-25 (python-pptx 1.0.2): a deck
// holding such a part saves once the part is no longer reachable, and raises
// `TypeError: value must be a string, got <class 'NoneType'>` while it is.
#[test]
fn a_part_without_a_content_type_saves_only_while_unreachable() {
    let mut pkg = Package::default_template().unwrap();
    let before = pkg.save(Vec::new()).unwrap();
    let main = pkg.main_part().unwrap();
    let bare = pkg.add_part_with(
        PackUri::new("/ppt/media/media1.vid").unwrap(),
        None,
        PartKind::Part,
        PartBody::opaque(b"N".to_vec()),
    );
    assert_eq!(pkg.content_type(bare), None);
    assert_eq!(pkg.content_type(main), Some(ct::PML_PRESENTATION_MAIN));
    assert_eq!(pkg.save(Vec::new()).unwrap(), before);
    let rid = pkg.rels_mut(Owner::Part(main)).get_or_add(rt::VIDEO, bare);
    assert!(matches!(
        pkg.save(Vec::new()),
        Err(Error::Type(m)) if m == "value must be a string, got <class 'NoneType'>"
    ));
    pkg.drop_rel(Owner::Part(main), &rid).unwrap();
    assert_eq!(pkg.save(Vec::new()).unwrap(), before);
    assert_eq!(pkg.part_view(bare).unwrap().content_type, None);
}

// T30b-037: python-pptx reads a relationship's `target_ref` when it serializes that member, so a
// member built ahead keeps the names only once it is written (probe_037: a first write that
// failed left the names unread).
#[test]
fn a_member_built_ahead_keeps_relationship_names_only_when_committed() {
    let mut pkg = Package::detached();
    let part = pkg.add_part(
        PackUri::new("/orig.bin").unwrap(),
        "application/octet-stream",
        PartKind::Part,
        PartBody::opaque(Vec::new()),
    );
    pkg.rels_mut(Owner::Package).get_or_add("urn:test", part);
    let plan = pkg.save_plan();
    let mut member = pkg
        .save_member_pending(&plan, SaveMember::PackageRels)
        .unwrap()
        .unwrap();
    let lazy = pkg
        .rels(Owner::Package)
        .iter()
        .next()
        .unwrap()
        .lazy()
        .clone();
    assert_eq!(lazy.target_ref(), None);
    assert_eq!(lazy.partname(), None);
    member.commit();
    assert_eq!(lazy.target_ref(), Some("orig.bin"));
    assert_eq!(lazy.partname().map(PackUri::as_str), Some("/orig.bin"));
}

/// T33b mutation survivors of `opc/packuri.rs`.
#[test]
fn t33b_packuri_text_forms_and_comparisons() {
    let p = PackUri::new("/ppt/slides/slide1.xml").unwrap();
    assert_eq!(p.clone().into_string(), "/ppt/slides/slide1.xml");
    assert_eq!(format!("{p:?}"), "PackUri(\"/ppt/slides/slide1.xml\")");
    assert!(p == *"/ppt/slides/slide1.xml");
    assert!(p != *"/ppt/slides/slide2.xml");
    assert!(p == "/ppt/slides/slide1.xml");
    assert!(p != "/ppt/slides/slide2.xml");
}

#[test]
fn t33b_the_digit_limit_admits_exactly_its_own_length() {
    let at_limit = PackUri::new(format!("/ppt/media/image{}.png", "7".repeat(40))).unwrap();
    crate::py::set_int_digit_limit(40);
    let admitted = at_limit.try_idx();
    crate::py::set_int_digit_limit(39);
    let refused = at_limit.try_idx();
    crate::py::set_int_digit_limit(4300);
    assert_eq!(admitted.unwrap(), Some(u128::MAX));
    assert!(matches!(refused, Err(Error::Value(_))));
}

#[test]
fn t33b_posix_splitext_and_normpath_edges() {
    use super::packuri::{normpath, splitext};
    assert_eq!(splitext("a.b"), ("a", ".b"));
    assert_eq!(splitext("a/b.c"), ("a/b", ".c"));
    assert_eq!(splitext("a.b/c"), ("a.b/c", ""));
    assert_eq!(splitext(".hidden"), (".hidden", ""));
    assert_eq!(splitext("x/..y"), ("x/..y", ""));
    assert_eq!(splitext("x/.a.b"), ("x/.a", ".b"));
    assert_eq!(normpath("../.."), "../..");
    assert_eq!(normpath("a/../.."), "..");
    assert_eq!(normpath("/.."), "/");
}

#[test]
fn t33b_a_relationship_to_an_object_is_found_whoever_owns_it() {
    use std::sync::Arc;

    use super::rels::RelLazy;
    let lazy = || Arc::new(RelLazy::default());
    let mut pkg = Package::default_template().unwrap();
    assert!(!pkg.has_object_target());
    pkg.rels_mut(Owner::Package).insert_object_with(
        "rId99",
        "http://example.com/object",
        7,
        lazy(),
    );
    assert!(pkg.has_object_target());
    pkg.drop_rel(Owner::Package, "rId99").unwrap();
    assert!(!pkg.has_object_target());
    let part = pkg.iter_parts()[0];
    pkg.rels_mut(Owner::Part(part)).insert_object_with(
        "rId99",
        "http://example.com/object",
        8,
        lazy(),
    );
    assert!(pkg.has_object_target());
}

/// A file holding `data`, removed when dropped.
struct TempFile(PathBuf, std::fs::File);

impl TempFile {
    fn new(data: &[u8]) -> TempFile {
        use std::sync::atomic::{AtomicUsize, Ordering};
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let path = std::env::temp_dir().join(format!(
            "rusty-pptx-zipio-{}-{}.zip",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::write(&path, data).unwrap();
        let file = std::fs::File::open(&path).unwrap();
        TempFile(path, file)
    }
}

impl Drop for TempFile {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

/// Every entry's outcome, read as `read_warn` gives it.
fn outcomes(opened: crate::error::Result<ZipArchive<'_>>) -> Vec<String> {
    match opened {
        Err(e) => vec![format!("open: {e:?}")],
        Ok(zip) => (0..zip.entries().len())
            .map(|i| {
                let mut warnings = Vec::new();
                let read = zip.read_warn(i, &mut warnings);
                format!("{read:?} {warnings:?}")
            })
            .collect(),
    }
}

/// `payload` stored, as `ZipFile` writes `ZIP_STORED`.
fn stored_zip(name: &str, payload: &[u8]) -> Vec<u8> {
    let crc = crc32fast::hash(payload).to_le_bytes();
    let size = (payload.len() as u32).to_le_bytes();
    let mut out = b"PK\x03\x04".to_vec();
    out.extend_from_slice(&[20, 0, 0, 0, 0, 0, 0, 0, 33, 0]);
    out.extend_from_slice(&crc);
    out.extend_from_slice(&size);
    out.extend_from_slice(&size);
    out.extend_from_slice(&(name.len() as u16).to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(name.as_bytes());
    out.extend_from_slice(payload);
    let cd_at = out.len();
    let mut cd = b"PK\x01\x02".to_vec();
    cd.extend_from_slice(&[20, 3, 20, 0, 0, 0, 0, 0, 0, 0, 33, 0]);
    cd.extend_from_slice(&crc);
    cd.extend_from_slice(&size);
    cd.extend_from_slice(&size);
    cd.extend_from_slice(&(name.len() as u16).to_le_bytes());
    cd.extend_from_slice(&[0; 14]);
    cd.extend_from_slice(&0u32.to_le_bytes());
    cd.extend_from_slice(name.as_bytes());
    out.extend_from_slice(&cd);
    out.extend_from_slice(b"PK\x05\x06");
    out.extend_from_slice(&[0, 0, 0, 0, 1, 0, 1, 0]);
    out.extend_from_slice(&(cd.len() as u32).to_le_bytes());
    out.extend_from_slice(&(cd_at as u32).to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes());
    out
}

fn noise(len: usize, mut seed: u64) -> Vec<u8> {
    (0..len)
        .map(|_| {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 24) as u8
        })
        .collect()
}

/// Reading from a file at offsets gives what reading from memory does, for every outcome:
/// the members that decode, the ones that fail and the messages they fail with.
#[test]
fn a_file_source_reads_what_a_memory_source_does() {
    let payload = noise(700_000, 7);
    let mut archives: Vec<Vec<u8>> = vec![
        corpus("minimal.pptx"),
        corpus("cht-axis-props.pptx"),
        build(&[
            ("noise", &payload),
            ("text", &b"0123456789abcdef".repeat(100_000)),
            ("empty", b""),
        ]),
        stored_zip("stored", &payload),
        shared_header_zip(),
        zip64_member("a", b"hello", 5, 7, 0),
        zip64_member("a", b"hello", u64::MAX, 7, 0),
        zip64_member("a", b"hello", 5, u64::MAX - 3, 0),
        zip64_member("a", b"hello", 5, 7, u64::MAX - 1),
        zip64_member("a", b"hello", 5, 7, 1 << 40),
        b"not a zip".to_vec(),
        Vec::new(),
    ];
    let mut cut = build(&[("noise", &payload)]);
    let cd = cut.len() - 22 - 46 - "noise".len();
    let size = u32::from_le_bytes(cut[cd + 20..cd + 24].try_into().unwrap());
    cut[cd + 20..cd + 24].copy_from_slice(&(size - 70_000).to_le_bytes());
    archives.push(cut);
    let mut longer = stored_zip("stored", &payload);
    let cd = longer.len() - 22 - 46 - 6;
    longer[cd + 20..cd + 24].copy_from_slice(&900_000u32.to_le_bytes());
    longer[cd + 24..cd + 28].copy_from_slice(&900_000u32.to_le_bytes());
    archives.push(longer);
    for data in &archives {
        let file = TempFile::new(data);
        for overlap in [Overlap::Unchecked, Overlap::Strict, Overlap::WarnShared] {
            for seek in [Seek::File, Seek::Memory] {
                let mode = ZipMode {
                    overlap,
                    seek,
                    ..ZipMode::default()
                };
                assert_eq!(
                    outcomes(ZipArchive::with_file_hook(&file.1, mode, &mut |_| Ok(()))),
                    outcomes(ZipArchive::with_mode(data, mode)),
                    "{} bytes, {overlap:?}, {seek:?}",
                    data.len()
                );
            }
        }
    }
}

/// A save deflates a window of members at a time, so that what waits to be written stays
/// bounded, and writes the bytes one pass over the whole plan would.
#[test]
fn a_save_in_windows_writes_what_one_pass_writes() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let main = pkg.main_part().unwrap();
    let media: Vec<PartId> = (0..5)
        .map(|i| {
            let id = pkg.add_part(
                PackUri::new(format!("/ppt/media/media{}.mp4", i + 1)).unwrap(),
                ct::MP4,
                PartKind::Media,
                PartBody::opaque(noise(9 << 20, i + 1)),
            );
            pkg.rels_mut(Owner::Part(main)).get_or_add(rt::MEDIA, id);
            id
        })
        .collect();
    let plan = pkg.save_plan();
    let mut windows = Vec::new();
    let mut from = 0;
    while from < plan.members().len() {
        let to = pkg.save_window(&plan, from);
        assert!(to > from);
        windows.push(from..to);
        from = to;
    }
    let holding: Vec<usize> = windows
        .iter()
        .map(|window| {
            plan.members()[window.clone()]
                .iter()
                .filter(|m| matches!(m, SaveMember::Blob(id) if media.contains(id)))
                .count()
        })
        .filter(|&held| held > 0)
        .collect();
    assert_eq!(holding, [1; 5]);

    let opts = SaveOptions {
        parallel: Some(true),
    };
    let windowed = pkg.save_with(Vec::new(), opts).unwrap();
    let mut one_pass = ZipWriter::new(Vec::new());
    for d in pkg.save_members(&plan, Some(true)) {
        if let Some(mut d) = d.unwrap() {
            d.commit();
            one_pass.add(&d).unwrap();
        }
    }
    assert!(windowed == one_pass.finish().unwrap());
}

/// A path past the small-archive limit is read member by member, and gives the package that
/// the same bytes in memory give.
#[test]
fn a_large_path_opens_to_the_package_its_bytes_open_to() {
    let mut all = members(&corpus("minimal.pptx"));
    all.push(("ppt/media/unused.bin".into(), noise(3 << 20, 9)));
    let refs: Vec<(&str, &[u8])> = all
        .iter()
        .map(|(n, d)| (n.as_str(), d.as_slice()))
        .collect();
    let data = build(&refs);
    assert!(data.len() as u64 > (2 << 20));
    let file = TempFile::new(&data);
    let from_memory = Package::open(&data).unwrap();
    let from_path = Package::open_path(&file.0).unwrap();
    assert!(save(&from_path) == save(&from_memory));
}

#[test]
fn a_small_file_member_is_read_after_a_truncate() {
    let data = corpus("minimal.pptx");
    let file = TempFile::new(&data);
    let stamp = file.1.metadata().unwrap();
    std::fs::OpenOptions::new()
        .write(true)
        .open(&file.0)
        .unwrap()
        .set_len(10)
        .unwrap();
    let result = Package::open_path_snapshot(
        &file.1,
        &stamp,
        &data,
        &DefaultRegistry,
        OpenOptions::default(),
        &mut Warnings::default(),
    );
    assert!(matches!(result, Err(Error::BadZip(s)) if s == "Truncated file header"));
}

#[cfg(unix)]
#[test]
fn a_missing_package_after_the_zip_probe_keeps_its_filename() {
    let file = TempFile::new(&corpus("minimal.pptx"));
    assert!(zipio::is_zipfile_reader(&mut &file.1, ZipMode::default()));
    std::fs::remove_file(&file.0).unwrap();
    let result = super::package::reopen_archive(&file.0);
    assert!(matches!(result, Err(Error::FileNotFound(path)) if path == file.0.to_string_lossy()));
}

#[test]
fn save_windows_account_for_long_external_targets() {
    let mut pkg = Package::open(&corpus("minimal.pptx")).unwrap();
    let main = pkg.main_part().unwrap();
    let ids: Vec<_> = (0..3)
        .map(|i| {
            let id = pkg.add_part(
                PackUri::new(format!("/media{i}.bin")).unwrap(),
                "application/octet-stream",
                PartKind::Part,
                PartBody::opaque(Vec::new()),
            );
            pkg.rels_mut(Owner::Part(main)).get_or_add(rt::MEDIA, id);
            pkg.rels_mut(Owner::Part(id))
                .get_or_add_ext_rel(rt::HYPERLINK, &"x".repeat(10 << 20));
            id
        })
        .collect();
    let plan = pkg.save_plan();
    let mut start = 0;
    while start < plan.members().len() {
        let end = pkg.save_window(&plan, start);
        assert!(
            plan.members()[start..end]
                .iter()
                .filter(|m| matches!(m, SaveMember::Rels(id) if ids.contains(id)))
                .count()
                <= 1
        );
        start = end;
    }
}

fn streamed(z: &ZipArchive<'_>, index: usize) -> (Vec<u8>, usize) {
    let mut out = Vec::new();
    let mut largest = 0;
    z.stream_member(index, &mut |chunk: &[u8]| {
        largest = largest.max(chunk.len());
        out.extend_from_slice(chunk);
        Ok(())
    })
    .unwrap();
    (out, largest)
}

#[test]
fn a_streamed_member_is_the_member_in_chunks_of_at_most_64_kib() {
    let payload: Vec<u8> = (0..400_000u32).map(|i| (i % 251) as u8).collect();
    let data = build(&[("a.bin", &payload), ("b.bin", b"tiny")]);
    let z = ZipArchive::new(&data).unwrap();
    let (got, largest) = streamed(&z, 0);
    assert_eq!(got, payload);
    assert!(largest <= 1 << 16, "chunk of {largest} bytes");
    assert_eq!(streamed(&z, 1).0, b"tiny");
    assert!(z.entries()[0].compressed_size() < payload.len() as u64);
}

#[test]
fn a_streamed_member_with_a_wrong_checksum_fails_after_its_bytes_were_offered() {
    let data = build(&[("a.bin", &[7u8; 5000])]);
    let at = data.windows(4).position(|w| w == b"PK\x01\x02").unwrap();
    let mut forged = data.clone();
    forged[at + 16] ^= 0xFF;
    let z = ZipArchive::new(&forged).unwrap();
    let mut offered = 0;
    let outcome = z.stream_member(0, &mut |chunk: &[u8]| {
        offered += chunk.len();
        Ok(())
    });
    assert!(matches!(outcome, Err(zipio::StreamError::Zip(_))));
    assert!(offered <= 5000);
}

#[test]
fn a_streamed_member_stops_at_the_first_sink_error() {
    let data = build(&[("a.bin", &[9u8; 300_000])]);
    let z = ZipArchive::new(&data).unwrap();
    let mut calls = 0;
    let outcome = z.stream_member(0, &mut |_: &[u8]| {
        calls += 1;
        Err(std::io::Error::other("full"))
    });
    assert!(matches!(outcome, Err(zipio::StreamError::Sink(_))));
    assert_eq!(calls, 1);
}

#[test]
fn a_member_name_reports_whether_a_unicode_path_field_replaced_it() {
    let data = build(&[("plain.bin", b"x")]);
    let z = ZipArchive::new(&data).unwrap();
    assert!(!z.entries()[0].name_altered());
    assert_eq!(z.entries()[0].original_name(), "plain.bin");
}
