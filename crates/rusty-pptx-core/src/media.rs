//! `pptx.media`: the `Video` value object, and the package's media parts (`pptx.package._MediaParts`,
//! `Package.get_or_add_media_part`, `SlidePart.get_or_add_video_media_part`).

use crate::error::{Error, Result};
use crate::image::sha1_hex;
use crate::opc::constants::{ct, rt};
use crate::opc::{Owner, Package, PartBody, PartId, PartKind};

pub static SPEAKER_IMAGE: &[u8] = include_bytes!("../templates/speaker.png");

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Video {
    pub blob: Vec<u8>,
    pub mime_type: Option<String>,
    pub filename: Option<String>,
}

impl Video {
    /// `Video.ext`: the file name's extension when it has a (non-empty) file name, else the
    /// mime type's.
    pub fn ext(&self) -> String {
        match self.filename.as_deref() {
            Some(f) if !f.is_empty() => splitext_ext(f).to_owned(),
            _ => ext_for_mime(self.mime_type.as_deref()).to_owned(),
        }
    }

    /// `Video.filename`: the file name as given, even when empty, else `movie.<ext>`.
    pub fn filename(&self) -> String {
        match &self.filename {
            Some(f) => f.clone(),
            None => format!("movie.{}", self.ext()),
        }
    }

    pub fn sha1(&self) -> String {
        sha1_hex(&self.blob)
    }
}

pub fn ext_for_mime(mime: Option<&str>) -> &'static str {
    match mime {
        Some(ct::ASF) => "asf",
        Some(ct::AVI) => "avi",
        Some(ct::MOV) => "mov",
        Some(ct::MP4) => "mp4",
        Some(ct::MPG) => "mpg",
        Some(ct::MS_VIDEO) => "avi",
        Some(ct::SWF) => "swf",
        Some(ct::WMV) => "wmv",
        Some(ct::X_MS_VIDEO) => "avi",
        _ => "vid",
    }
}

/// `os.path.splitext(filename)[1].lstrip(".")` for a path module whose separators are `seps`
/// (`genericpath._splitext`).
pub fn splitext_ext_with<'a>(filename: &'a str, seps: &[char]) -> &'a str {
    let sep_index = filename.rfind(seps).map_or(0, |i| i + 1);
    let Some(dot) = filename.rfind('.') else {
        return "";
    };
    if dot < sep_index || !filename[sep_index..dot].bytes().any(|b| b != b'.') {
        return "";
    }
    &filename[dot + 1..]
}

pub fn splitext_ext(filename: &str) -> &str {
    if cfg!(windows) {
        splitext_ext_with(filename, &['/', '\\'])
    } else {
        splitext_ext_with(filename, &['/'])
    }
}

/// `_MediaParts.__iter__`: each part reached by a media or video relationship, once, in
/// `iter_rels` order.
pub fn media_parts(pkg: &Package) -> Result<Vec<PartId>> {
    let mut out: Vec<PartId> = Vec::new();
    for r in pkg.iter_rels() {
        let rel = pkg.rels(r.owner).get(&r.rid)?;
        if rel.is_external() || (rel.reltype() != rt::MEDIA && rel.reltype() != rt::VIDEO) {
            continue;
        }
        let part = rel.target_part()?;
        if !out.contains(&part) {
            out.push(part);
        }
    }
    Ok(out)
}

/// `_MediaParts._find_by_sha1`: compares `media_part.sha1` without a `hasattr` guard, so a
/// related part without `sha1` (anything other than `MediaPart` or `ImagePart`) is an
/// `AttributeError`.
pub fn find_media_part(pkg: &Package, sha1: &str) -> Result<Option<PartId>> {
    for part in media_parts(pkg)? {
        if !matches!(pkg.part(part).kind, PartKind::Media | PartKind::Image) {
            return Err(Error::Attribute(format!(
                "'{}' object has no attribute 'sha1'",
                pkg.part(part).kind.class_name()
            )));
        }
        if sha1_hex(&pkg.blob(part)?) == sha1 {
            return Ok(Some(part));
        }
    }
    Ok(None)
}

/// `Package.get_or_add_media_part`: the part with the same bytes, whatever its mime type, else
/// a new unrelated one (`MediaPart.new`).
pub fn get_or_add_media_part(pkg: &mut Package, v: &Video) -> Result<PartId> {
    if let Some(found) = find_media_part(pkg, &v.sha1())? {
        return Ok(found);
    }
    let partname = pkg.next_media_partname(&v.ext())?;
    Ok(pkg.add_part_with(
        partname,
        v.mime_type.as_deref(),
        PartKind::Media,
        PartBody::opaque(v.blob.clone()),
    ))
}

/// `SlidePart.get_or_add_video_media_part`: `(media_rId, video_rId)`.
pub fn get_or_add_video_media_part(
    pkg: &mut Package,
    slide: PartId,
    v: &Video,
) -> Result<(String, String)> {
    let part = get_or_add_media_part(pkg, v)?;
    let rels = pkg.rels_mut(Owner::Part(slide));
    let media = rels.get_or_add(rt::MEDIA, part);
    let video = rels.get_or_add(rt::VIDEO, part);
    Ok((media, video))
}

#[cfg(test)]
mod tests;

#[cfg(test)]
mod t30b_tests {
    use super::*;
    use crate::opc::PackUri;

    #[test]
    fn find_media_part_handles_image_part_with_media_rel() {
        let mut pkg = Package::detached();
        let img_bytes = b"\x89PNG\r\n\x1a\nfake-image".to_vec();
        let slide = pkg.add_part(
            PackUri::new("/ppt/slides/slide1.xml").unwrap(),
            ct::PML_SLIDE,
            PartKind::Part,
            PartBody::opaque(b"<p:sld/>".to_vec()),
        );
        let img = pkg.add_part(
            PackUri::new("/ppt/media/image1.png").unwrap(),
            ct::PNG,
            PartKind::Image,
            PartBody::opaque(img_bytes.clone()),
        );
        pkg.rels_mut(Owner::Package).get_or_add(rt::SLIDE, slide);
        pkg.rels_mut(Owner::Part(slide)).get_or_add(rt::MEDIA, img);

        assert_eq!(find_media_part(&pkg, &sha1_hex(b"other")).unwrap(), None);
        assert_eq!(
            find_media_part(&pkg, &sha1_hex(&img_bytes)).unwrap(),
            Some(img)
        );
    }
}
