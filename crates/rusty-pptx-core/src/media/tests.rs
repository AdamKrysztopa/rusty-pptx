use super::*;
use crate::error::Error;
use crate::opc::constants::{REGISTERED_PARTS, ct, rt};
use crate::opc::{Owner, PackUri, PartBody, PartKind};

fn video(mime: Option<&str>, filename: Option<&str>) -> Video {
    Video {
        blob: Vec::new(),
        mime_type: mime.map(str::to_owned),
        filename: filename.map(str::to_owned),
    }
}

// Planner probe p4.py 2026-11-22 (T24-plan §2, python-pptx 1.0.2, `ext ... =>` lines): (mime, filename) -> (ext, filename).
#[test]
fn ext_and_filename_are_upstreams() {
    let rows: &[(Option<&str>, Option<&str>, &str, &str)] = &[
        (Some("video/unknown"), None, "vid", "movie.vid"),
        (Some("video/x-msvideo"), None, "avi", "movie.avi"),
        (Some("video/quicktime"), None, "mov", "movie.mov"),
        (None, None, "vid", "movie.vid"),
        (Some("video/mp4"), Some("a.b.c"), "c", "a.b.c"),
        (Some("video/mp4"), Some("noext"), "", "noext"),
        (Some("video/mp4"), Some(".hidden"), "", ".hidden"),
        (Some("video/mp4"), Some(""), "mp4", ""),
    ];
    for (mime, filename, ext, name) in rows {
        let v = video(*mime, *filename);
        assert_eq!(
            (v.ext(), v.filename()),
            (ext.to_string(), name.to_string()),
            "{mime:?} {filename:?}"
        );
    }
}

// media.py:66-78.
#[test]
fn the_mime_table_has_nine_entries_and_a_default() {
    let rows = [
        (ct::ASF, "asf"),
        (ct::AVI, "avi"),
        (ct::MOV, "mov"),
        (ct::MP4, "mp4"),
        (ct::MPG, "mpg"),
        (ct::MS_VIDEO, "avi"),
        (ct::SWF, "swf"),
        (ct::WMV, "wmv"),
        (ct::X_MS_VIDEO, "avi"),
    ];
    for (mime, ext) in rows {
        assert_eq!(ext_for_mime(Some(mime)), ext, "{mime}");
    }
    assert_eq!(ext_for_mime(Some("audio/mpeg")), "vid");
    assert_eq!(ext_for_mime(None), "vid");
}

// Planner probe p4.py 2026-11-22 (T24-plan §2): `Video.from_blob(b'abc', 'video/mp4').sha1`.
#[test]
fn sha1_is_the_hex_digest_of_the_blob() {
    let v = Video {
        blob: b"abc".to_vec(),
        mime_type: Some("video/mp4".into()),
        filename: None,
    };
    assert_eq!(v.sha1(), "a9993e364706816aba3e25717850c26c9cd0d89d");
}

// Golden rows from `scripts/gen_splitext_golden.py`: posixpath and ntpath on 336 names.
#[test]
fn splitext_matches_cpython_on_posix_and_nt_names() {
    let rows: Vec<serde_json::Value> = serde_json::from_str(include_str!("splitext.json")).unwrap();
    assert!(rows.len() >= 200);
    for row in rows {
        let name = row["name"].as_str().unwrap();
        assert_eq!(
            splitext_ext_with(name, &['/']),
            row["posix"].as_str().unwrap(),
            "posix {name:?}"
        );
        assert_eq!(
            splitext_ext_with(name, &['/', '\\']),
            row["nt"].as_str().unwrap(),
            "nt {name:?}"
        );
    }
}

// pptx/__init__.py:55-64.
#[test]
fn registered_parts_hold_upstreams_ten_media_types() {
    let upstream = [
        ct::ASF,
        ct::AVI,
        ct::MOV,
        ct::MP4,
        ct::MPG,
        ct::MS_VIDEO,
        ct::SWF,
        ct::VIDEO,
        ct::WMV,
        ct::X_MS_VIDEO,
    ];
    let ours: Vec<&str> = REGISTERED_PARTS
        .iter()
        .filter(|(_, k)| *k == PartKind::Media)
        .map(|(c, _)| *c)
        .collect();
    assert_eq!(ours.len(), 10);
    for ct in upstream {
        assert!(ours.contains(&ct), "{ct}");
    }
}

fn deck() -> (Package, PartId) {
    let mut pkg = Package::detached();
    let slide = pkg.add_part(
        PackUri::new("/ppt/slides/slide1.xml").unwrap(),
        ct::PML_SLIDE,
        PartKind::Part,
        PartBody::opaque(Vec::new()),
    );
    pkg.rels_mut(Owner::Package).get_or_add(rt::SLIDE, slide);
    (pkg, slide)
}

fn movie(blob: &[u8], mime: &str) -> Video {
    Video {
        blob: blob.to_vec(),
        mime_type: Some(mime.into()),
        filename: None,
    }
}

// Planner probe p4.py 2026-11-22 (T24-plan §2) `get_or_add_video_media_part => ('rId2', 'rId3')`, on a fresh slide with a
// layout related as rId1; then the same pair again.
#[test]
fn a_video_is_related_as_media_then_video_and_found_again() {
    let (mut pkg, slide) = deck();
    pkg.rels_mut(Owner::Part(slide))
        .get_or_add(rt::SLIDE_LAYOUT, slide);
    let v = movie(b"MOVIEBYTES", "video/unknown");
    let pair = get_or_add_video_media_part(&mut pkg, slide, &v).unwrap();
    assert_eq!(pair, ("rId2".to_owned(), "rId3".to_owned()));
    let again =
        get_or_add_video_media_part(&mut pkg, slide, &movie(b"MOVIEBYTES", "video/mp4")).unwrap();
    assert_eq!(again, pair);
    let parts = media_parts(&pkg).unwrap();
    assert_eq!(parts.len(), 1);
    assert_eq!(pkg.partname(parts[0]).as_str(), "/ppt/media/media1.vid");
    assert_eq!(pkg.content_type(parts[0]), Some("video/unknown"));
}

// Probe `second media => … media2.mp4`: other bytes, a new part named from its own mime.
#[test]
fn other_bytes_make_another_part_and_the_mime_is_ignored_when_finding() {
    let (mut pkg, slide) = deck();
    let first = get_or_add_media_part(&mut pkg, &movie(b"A", "video/mp4")).unwrap();
    pkg.rels_mut(Owner::Part(slide))
        .get_or_add(rt::MEDIA, first);
    assert_eq!(
        get_or_add_media_part(&mut pkg, &movie(b"A", "x/y")).unwrap(),
        first
    );
    let second = get_or_add_media_part(&mut pkg, &movie(b"B", "video/mp4")).unwrap();
    assert_ne!(second, first);
    assert_eq!(pkg.partname(second).as_str(), "/ppt/media/media2.mp4");
}

// Probe `get_or_add_media_part new unrelated twice => ('/ppt/media/media7.mp4', '/ppt/media/media7.mp4')`.
#[test]
fn a_new_unrelated_part_is_not_found_again_and_its_name_is_free_again() {
    let (mut pkg, _slide) = deck();
    let a = get_or_add_media_part(&mut pkg, &movie(b"NEW1", "video/mp4")).unwrap();
    let b = get_or_add_media_part(&mut pkg, &movie(b"NEW1", "video/mp4")).unwrap();
    assert_ne!(a, b);
    assert_eq!(pkg.partname(a).as_str(), "/ppt/media/media1.mp4");
    assert_eq!(pkg.partname(b).as_str(), "/ppt/media/media1.mp4");
}

// package.py:186-200: a part related twice is yielded once; external rels and other reltypes are skipped.
#[test]
fn media_parts_are_in_walk_order_once_each_and_only_by_media_and_video_rels() {
    let (mut pkg, slide) = deck();
    let a = get_or_add_media_part(&mut pkg, &movie(b"A", "video/mp4")).unwrap();
    pkg.rels_mut(Owner::Part(slide)).get_or_add(rt::MEDIA, a);
    pkg.rels_mut(Owner::Part(slide)).get_or_add(rt::VIDEO, a);
    let b = get_or_add_media_part(&mut pkg, &movie(b"B", "video/mp4")).unwrap();
    pkg.rels_mut(Owner::Part(slide)).get_or_add(rt::IMAGE, b);
    pkg.rels_mut(Owner::Part(slide))
        .get_or_add_ext_rel(rt::VIDEO, "http://x.test/v.mp4");
    assert_eq!(media_parts(&pkg).unwrap(), vec![a]);
    assert_eq!(
        find_media_part(&pkg, &movie(b"B", "x").sha1()).unwrap(),
        None
    );
}

// package.py:210-211 has no `hasattr` guard: a plain part under a media rel is an AttributeError.
#[test]
fn a_related_part_that_is_not_a_media_part_fails_the_search() {
    let (mut pkg, slide) = deck();
    let odd = pkg.add_part(
        PackUri::new("/ppt/media/media1.mp3").unwrap(),
        "audio/mpeg",
        PartKind::Part,
        PartBody::opaque(b"A".to_vec()),
    );
    pkg.rels_mut(Owner::Part(slide)).get_or_add(rt::MEDIA, odd);
    let err = find_media_part(&pkg, "0000").unwrap_err();
    assert!(matches!(err, Error::Attribute(m) if m == "'Part' object has no attribute 'sha1'"));
}

// Probe `gap`: media1 and media3 present, media2 free; `no idx`: an index-less name is a TypeError.
#[test]
fn partnames_fill_gaps_and_an_index_less_name_is_a_type_error() {
    let (mut pkg, slide) = deck();
    for (n, blob) in [("1", b"A"), ("3", b"C")] {
        let p = pkg.add_part(
            PackUri::new(format!("/ppt/media/media{n}.vid")).unwrap(),
            "video/unknown",
            PartKind::Media,
            PartBody::opaque(blob.to_vec()),
        );
        pkg.rels_mut(Owner::Part(slide)).get_or_add(rt::MEDIA, p);
    }
    let fresh = get_or_add_media_part(&mut pkg, &movie(b"B", "video/x-x")).unwrap();
    assert_eq!(pkg.partname(fresh).as_str(), "/ppt/media/media2.vid");
    let nameless = pkg.add_part(
        PackUri::new("/ppt/media/media.vid").unwrap(),
        "video/unknown",
        PartKind::Media,
        PartBody::opaque(b"Z".to_vec()),
    );
    pkg.rels_mut(Owner::Part(slide))
        .get_or_add(rt::VIDEO, nameless);
    assert!(matches!(
        get_or_add_media_part(&mut pkg, &movie(b"Q", "video/mp4")),
        Err(Error::Type(_))
    ));
}

// Planner probe p4.py `mime None` and review T24-I4 (python-pptx 1.0.2): `add_movie(.., mime_type=None)`
// succeeds with `part.content_type is None`; saving fails with
// `TypeError: value must be a string, got <class 'NoneType'>`.
#[test]
fn a_video_without_a_mime_type_makes_a_part_that_cannot_be_saved() {
    let (mut pkg, slide) = deck();
    let (media_rid, video_rid) =
        get_or_add_video_media_part(&mut pkg, slide, &video(None, None)).unwrap();
    assert_eq!((media_rid.as_str(), video_rid.as_str()), ("rId1", "rId2"));
    let part = media_parts(&pkg).unwrap()[0];
    assert_eq!(pkg.content_type(part), None);
    assert_eq!(pkg.partname(part).as_str(), "/ppt/media/media1.vid");
    assert!(matches!(
        pkg.save(Vec::new()),
        Err(Error::Type(m)) if m == "value must be a string, got <class 'NoneType'>"
    ));
}
