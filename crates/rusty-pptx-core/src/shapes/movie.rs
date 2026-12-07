//! `SlideShapes.add_movie` and its helper `_add_video_timing` (`pptx/shapes/shapetree.py:547-587,
//! 642-644, 929-941`); the `p:pic` template is `picture::PIC_VIDEO_TMPL`, the `p:video` one
//! `slide::VIDEO_XML_TEMPLATE`.

use crate::error::{Error, Result};
use crate::image::{Image, ImageError, sha1_hex};
use crate::media::{self, SPEAKER_IMAGE, Video};
use crate::opc::constants::rt;
use crate::opc::{Owner, Package, PartBody, PartId, PartKind};
use crate::py::int_to_str;
use crate::shapes::picture::PIC_VIDEO_TMPL;
use crate::slide::{self, NSDECLS_P, VIDEO_XML_TEMPLATE};
use crate::xml::{Document, NodeId, QName};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Geometry {
    pub x: i64,
    pub y: i64,
    pub cx: i64,
    pub cy: i64,
}

/// `template % args` for the two fixed templates here, which hold only `%d` and `%s`.
fn fill(template: &str, args: &[&str]) -> String {
    let mut out = String::with_capacity(template.len() + 64);
    let mut args = args.iter();
    let mut chars = template.chars();
    while let Some(c) = chars.next() {
        if c == '%' {
            chars.next();
            out.push_str(args.next().copied().unwrap_or_default());
        } else {
            out.push(c);
        }
    }
    out
}

fn q(tag: &str) -> Result<QName> {
    QName::from_prefixed(tag)
}

/// `SlideShapes._add_video_timing(pic)`: `self._spTree.xpath("/p:sld")[0]`, then
/// `childTnLst.add_video(pic.shape_id)`.
pub fn add_video_timing(doc: &mut Document, _sp_tree: NodeId, shape_id: &str) -> Result<()> {
    let root = doc.root();
    if doc.name(root)? != q("p:sld")? {
        return Err(Error::Index("list index out of range".to_owned()));
    }
    let child_tn_lst = slide::get_or_add_child_tn_lst(doc, root)?;
    let next = int_to_str(&slide::next_c_tn_id(doc)?).map_err(Error::IntText)?;
    let video = crate::shapes::detached(
        doc,
        &fill(VIDEO_XML_TEMPLATE, &[NSDECLS_P, &next, shape_id]),
    )?;
    doc.append(child_tn_lst, video)
}

/// `_ImageParts.get_or_add_image_part` for a blob, related to `slide` as `rt::IMAGE`.
pub(crate) fn image_rid(pkg: &mut Package, slide: PartId, blob: &[u8]) -> Result<String> {
    let sha1 = sha1_hex(blob);
    let mut found = None;
    for r in pkg.iter_rels() {
        let rel = pkg.rels(r.owner).get(&r.rid)?;
        if rel.is_external() || rel.reltype() != rt::IMAGE {
            continue;
        }
        let part = rel.target_part()?;
        if pkg.part(part).kind == PartKind::Image && sha1_hex(&pkg.blob(part)?) == sha1 {
            found = Some(part);
            break;
        }
    }
    let part = match found {
        Some(part) => part,
        None => {
            let image = Image::from_blob(blob.to_vec(), None);
            let image_error = |e: ImageError| Error::UnidentifiedImage(e.message());
            let partname = pkg.next_image_partname(image.ext().map_err(image_error)?)?;
            let content_type = image.content_type().map_err(image_error)?;
            pkg.add_part(
                partname,
                content_type,
                PartKind::Image,
                PartBody::opaque(blob.to_vec()),
            )
        }
    };
    Ok(pkg.rels_mut(Owner::Part(slide)).get_or_add(rt::IMAGE, part))
}

/// `SlideShapes.add_movie` with `movie_file` already read into `v`: the shape id, then the
/// media part and its two relationships, the poster frame and its relationship, the `p:pic`
/// appended to `sp_tree`, and the video timing. A failure leaves what was added before it.
pub fn add_movie(
    pkg: &mut Package,
    slide: PartId,
    sp_tree: NodeId,
    v: &Video,
    poster: Option<&[u8]>,
    g: Geometry,
) -> Result<NodeId> {
    let shape_id = crate::shapes::next_shape_id(pkg.xml(slide)?, sp_tree)?.to_string();
    let (media_rid, video_rid) = media::get_or_add_video_media_part(pkg, slide, v)?;
    let poster_rid = image_rid(pkg, slide, poster.unwrap_or(SPEAKER_IMAGE))?;
    let xml = fill(
        PIC_VIDEO_TMPL,
        &[
            &shape_id,
            &v.filename(),
            &video_rid,
            &media_rid,
            &poster_rid,
            &g.x.to_string(),
            &g.y.to_string(),
            &g.cx.to_string(),
            &g.cy.to_string(),
        ],
    );
    let doc = pkg.xml_mut(slide)?;
    let pic = crate::shapes::detached(doc, &xml)?;
    doc.append(sp_tree, pic)?;
    add_video_timing(doc, sp_tree, &shape_id)?;
    Ok(pic)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::error::Error;
    use crate::opc::constants::{ct, rt};
    use crate::opc::{Owner, PackUri, PartBody, PartKind};
    use crate::slide::sld_xml;

    fn deck() -> (Package, PartId, NodeId) {
        let mut pkg = Package::detached();
        let layout = pkg.add_part(
            PackUri::new("/ppt/slideLayouts/slideLayout7.xml").unwrap(),
            ct::PML_SLIDE_LAYOUT,
            PartKind::Part,
            PartBody::opaque(Vec::new()),
        );
        let doc = Document::parse(sld_xml().as_bytes()).unwrap();
        let slide = pkg.add_part(
            PackUri::new("/ppt/slides/slide1.xml").unwrap(),
            ct::PML_SLIDE,
            PartKind::Slide,
            PartBody::from_document(doc),
        );
        pkg.rels_mut(Owner::Package).get_or_add(rt::SLIDE, slide);
        pkg.rels_mut(Owner::Part(slide))
            .get_or_add(rt::SLIDE_LAYOUT, layout);
        let sp_tree = {
            let doc = pkg.xml(slide).unwrap();
            crate::slide::sp_tree(doc, doc.root()).unwrap()
        };
        (pkg, slide, sp_tree)
    }

    fn movie(blob: &[u8], mime: &str) -> Video {
        Video {
            blob: blob.to_vec(),
            mime_type: Some(mime.into()),
            filename: None,
        }
    }

    const G: Geometry = Geometry {
        x: 0,
        y: 0,
        cx: 914_400,
        cy: 914_400,
    };

    fn rels(pkg: &Package, slide: PartId) -> Vec<(String, String, String)> {
        pkg.rels(Owner::Part(slide))
            .iter()
            .map(|r| {
                (
                    r.rId().to_owned(),
                    r.reltype().rsplit('/').next().unwrap().to_owned(),
                    pkg.partname(r.target_part().unwrap()).as_str().to_owned(),
                )
            })
            .collect()
    }

    fn xml_of(pkg: &Package, slide: PartId) -> String {
        String::from_utf8(pkg.blob(slide).unwrap().into_owned()).unwrap()
    }

    // Planner probe p4.py 2026-11-22 (T24-plan §2): `rels =>`, `pic xml =>`, `timing xml =>`.
    #[test]
    fn a_first_movie_on_a_blank_slide_gets_four_rels_a_pic_and_a_timing() {
        let (mut pkg, slide, sp_tree) = deck();
        let pic = add_movie(
            &mut pkg,
            slide,
            sp_tree,
            &movie(b"MOVIEBYTES", "video/unknown"),
            None,
            G,
        )
        .unwrap();
        let (r1, r2, r3, r4) = {
            let r = rels(&pkg, slide);
            (r[0].clone(), r[1].clone(), r[2].clone(), r[3].clone())
        };
        assert_eq!(r1.0, "rId1");
        assert_eq!(
            (r2.0.as_str(), r2.1.as_str(), r2.2.as_str()),
            ("rId2", "media", "/ppt/media/media1.vid")
        );
        assert_eq!(
            (r3.0.as_str(), r3.1.as_str(), r3.2.as_str()),
            ("rId3", "video", "/ppt/media/media1.vid")
        );
        assert_eq!(
            (r4.0.as_str(), r4.1.as_str(), r4.2.as_str()),
            ("rId4", "image", "/ppt/media/image1.png")
        );
        let doc = pkg.xml(slide).unwrap();
        assert_eq!(
            doc.name(pic).unwrap(),
            crate::xml::QName::from_prefixed("p:pic").unwrap()
        );
        let xml = xml_of(&pkg, slide);
        assert!(
            xml.contains(r#"<p:cNvPr id="2" name="movie.vid">"#),
            "{xml}"
        );
        assert!(xml.contains(r#"<a:videoFile r:link="rId3"/>"#));
        assert!(xml.contains(r#"r:embed="rId2"/>"#));
        assert!(xml.contains(r#"<a:blip r:embed="rId4"/>"#));
        assert!(xml.contains(r#"<a:ext cx="914400" cy="914400"/>"#));
        assert!(
            xml.contains(r#"<p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot">"#)
        );
        assert!(xml.contains(r#"<p:cTn id="2" fill="hold" display="0">"#));
        assert!(xml.contains(r#"<p:spTgt spid="2"/>"#));
    }

    // `dedupe rels`: same bytes, mime video/x-ms-wmv: no new part or rel, the name follows the new
    // mime, a second p:video; `second media`: other bytes reuse the default poster (rId4).
    #[test]
    fn a_second_movie_appends_a_video_and_shares_what_it_can() {
        let (mut pkg, slide, sp_tree) = deck();
        add_movie(
            &mut pkg,
            slide,
            sp_tree,
            &movie(b"MOVIEBYTES", "video/unknown"),
            None,
            G,
        )
        .unwrap();
        add_movie(
            &mut pkg,
            slide,
            sp_tree,
            &movie(b"MOVIEBYTES", "video/x-ms-wmv"),
            None,
            G,
        )
        .unwrap();
        assert_eq!(rels(&pkg, slide).len(), 4);
        let xml = xml_of(&pkg, slide);
        assert!(
            xml.contains(r#"<p:cNvPr id="3" name="movie.wmv">"#),
            "{xml}"
        );
        assert_eq!(xml.matches("<p:video").count(), 2);
        assert!(xml.contains(r#"<p:cTn id="3" fill="hold" display="0">"#));
        add_movie(
            &mut pkg,
            slide,
            sp_tree,
            &movie(b"OTHER", "video/mp4"),
            None,
            G,
        )
        .unwrap();
        let r = rels(&pkg, slide);
        assert_eq!(r.len(), 6);
        assert_eq!(
            (r[4].0.as_str(), r[4].2.as_str()),
            ("rId5", "/ppt/media/media2.mp4")
        );
    }

    // `bad poster`: UnidentifiedImageError, no shape, but the media part and both rels stay.
    #[test]
    fn a_poster_that_is_no_image_leaves_the_media_part_and_rels() {
        let (mut pkg, slide, sp_tree) = deck();
        let err = add_movie(
            &mut pkg,
            slide,
            sp_tree,
            &movie(b"ZZZ", "video/unknown"),
            Some(b"notimage"),
            G,
        )
        .unwrap_err();
        assert!(matches!(err, Error::UnidentifiedImage(_)), "{err:?}");
        assert_eq!(rels(&pkg, slide).len(), 3);
        assert!(!xml_of(&pkg, slide).contains("<p:pic"));
    }

    // Probe 2026-11-22 `sld.get_or_add_childTnLst()`: a slide whose p:timing exists keeps its tree.
    #[test]
    fn timing_outside_a_slide_tree_is_an_index_error() {
        let mut doc = Document::parse(
            b"<p:spTree xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>",
        )
        .unwrap();
        let root = doc.root();
        let err = add_video_timing(&mut doc, root, "2").unwrap_err();
        assert!(matches!(err, Error::Index(m) if m == "list index out of range"));
    }

    #[test]
    fn add_video_timing_finds_slide_root_for_detached_sp_tree() {
        let mut doc = Document::parse(sld_xml().as_bytes()).unwrap();
        let detached_sp_tree = crate::shapes::detached(
            &mut doc,
            "<p:spTree xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>",
        )
        .unwrap();
        add_video_timing(&mut doc, detached_sp_tree, "2").unwrap();
        let xml = String::from_utf8(crate::opc::oxml::xml_file_bytes(&doc)).unwrap();
        assert!(xml.contains("<p:video"));
    }
}
