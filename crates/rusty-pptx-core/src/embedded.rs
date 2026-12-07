//! Embedded packages (`pptx/parts/embeddedpackage.py`): the partname template and content type
//! each kind of embedded document takes. The part operations are T26a's.

use crate::error::Result;
use crate::opc::constants::ct;
use crate::opc::package::Package;
use crate::opc::{PartBody, PartId, PartKind};

pub const DOCX_PARTNAME_TEMPLATE: &str = "/ppt/embeddings/Microsoft_Word_Document%d.docx";
pub const PPTX_PARTNAME_TEMPLATE: &str = "/ppt/embeddings/Microsoft_PowerPoint_Presentation%d.pptx";
pub const XLSX_PARTNAME_TEMPLATE: &str = "/ppt/embeddings/Microsoft_Excel_Sheet%d.xlsx";
pub const OLE_PARTNAME_TEMPLATE: &str = "/ppt/embeddings/oleObject%d.bin";

pub const DOCX_CONTENT_TYPE: &str = ct::WML_DOCUMENT;
pub const PPTX_CONTENT_TYPE: &str = ct::PML_PRESENTATION;
pub const XLSX_CONTENT_TYPE: &str = ct::SML_SHEET;

/// `PROG_ID`: the three Office applications an embedded package can come from.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProgId {
    Docx,
    Pptx,
    Xlsx,
}

/// `EmbeddedPackagePart.factory(prog_id, blob, package)`: a new part holding `blob`, named by the
/// application's template (or `oleObject%d.bin` for `None`, a prog id that is not a `PROG_ID`).
/// The part is not related to anything; `next_partname` counts reachable parts only, so an
/// unrelated part's name is free again.
pub fn new_embedded(pkg: &mut Package, prog: Option<ProgId>, blob: Vec<u8>) -> Result<PartId> {
    let (template, content_type) = match prog {
        Some(ProgId::Docx) => (DOCX_PARTNAME_TEMPLATE, DOCX_CONTENT_TYPE),
        Some(ProgId::Pptx) => (PPTX_PARTNAME_TEMPLATE, PPTX_CONTENT_TYPE),
        Some(ProgId::Xlsx) => (XLSX_PARTNAME_TEMPLATE, XLSX_CONTENT_TYPE),
        None => (OLE_PARTNAME_TEMPLATE, ct::OFC_OLE_OBJECT),
    };
    let partname = pkg.next_partname(template)?;
    Ok(pkg.add_part(
        partname,
        content_type,
        PartKind::Part,
        PartBody::opaque(blob),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    // embeddedpackage.py:35, 70, 81, 92.
    #[test]
    fn templates_and_content_types_are_upstreams() {
        assert_eq!(
            XLSX_PARTNAME_TEMPLATE,
            "/ppt/embeddings/Microsoft_Excel_Sheet%d.xlsx"
        );
        assert_eq!(
            DOCX_PARTNAME_TEMPLATE,
            "/ppt/embeddings/Microsoft_Word_Document%d.docx"
        );
        assert_eq!(
            PPTX_PARTNAME_TEMPLATE,
            "/ppt/embeddings/Microsoft_PowerPoint_Presentation%d.pptx"
        );
        assert_eq!(OLE_PARTNAME_TEMPLATE, "/ppt/embeddings/oleObject%d.bin");
        assert_eq!(
            XLSX_CONTENT_TYPE,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        );
        assert!(DOCX_CONTENT_TYPE.ends_with("wordprocessingml.document"));
        assert!(PPTX_CONTENT_TYPE.ends_with("presentationml.presentation"));
    }
}

#[cfg(test)]
mod behaviour {
    use super::*;
    use crate::chart::part::tests::package_with_slide;
    use crate::opc::constants::rt;
    use crate::opc::{Owner, PartKind};

    // Probe 2026-11-24, oracle 1.0.2 (appendix p3.py): factory on each member, then a str, 42 and
    // None; an unrelated part's name is free again; names count per template.
    #[test]
    fn partnames_follow_each_template_and_only_reachable_parts_take_a_name() {
        let (mut pkg, slide) = package_with_slide();
        let a = new_embedded(&mut pkg, Some(ProgId::Xlsx), b"a".to_vec()).unwrap();
        assert_eq!(
            pkg.partname(a).as_str(),
            "/ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"
        );
        assert_eq!(pkg.content_type(a), Some(XLSX_CONTENT_TYPE));
        assert_eq!(pkg.part(a).kind(), PartKind::Part);
        let again = new_embedded(&mut pkg, Some(ProgId::Xlsx), b"b".to_vec()).unwrap();
        assert_eq!(pkg.partname(again), pkg.partname(a));
        pkg.rels_mut(Owner::Part(slide)).get_or_add(rt::PACKAGE, a);
        let b = new_embedded(&mut pkg, Some(ProgId::Xlsx), b"c".to_vec()).unwrap();
        assert_eq!(
            pkg.partname(b).as_str(),
            "/ppt/embeddings/Microsoft_Excel_Sheet2.xlsx"
        );
        let d = new_embedded(&mut pkg, Some(ProgId::Docx), b"d".to_vec()).unwrap();
        assert_eq!(
            pkg.partname(d).as_str(),
            "/ppt/embeddings/Microsoft_Word_Document1.docx"
        );
        assert_eq!(pkg.content_type(d), Some(DOCX_CONTENT_TYPE));
        let p = new_embedded(&mut pkg, Some(ProgId::Pptx), b"p".to_vec()).unwrap();
        assert_eq!(
            pkg.partname(p).as_str(),
            "/ppt/embeddings/Microsoft_PowerPoint_Presentation1.pptx"
        );
        assert_eq!(pkg.content_type(p), Some(PPTX_CONTENT_TYPE));
        let o = new_embedded(&mut pkg, None, b"o".to_vec()).unwrap();
        assert_eq!(pkg.partname(o).as_str(), "/ppt/embeddings/oleObject1.bin");
        assert_eq!(pkg.content_type(o), Some(ct::OFC_OLE_OBJECT));
        assert_eq!(&*pkg.blob(o).unwrap(), b"o");
    }
}
