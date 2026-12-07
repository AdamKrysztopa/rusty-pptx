//! The chart's embedded workbook (`ChartWorkbook`, parts/chart.py:57-95).

use super::oxml_chart::space_xlsx_part_r_id;
use crate::embedded::{ProgId, new_embedded};
use crate::error::Result;
use crate::opc::package::Package;
use crate::opc::{Owner, PartId};
use crate::oxml::engine;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{BASEOXMLELEMENT, ct_chart_space};

pub use crate::opc::constants::rt::PACKAGE as WORKBOOK_RELATIONSHIP_TYPE;

/// `ChartWorkbook.xlsx_part`: the part at `c:externalData/@r:id`, `None` without that element.
pub fn xlsx_part(pkg: &Package, chart_part: PartId) -> Result<Option<PartId>> {
    let doc = pkg.xml(chart_part)?;
    match space_xlsx_part_r_id(doc, doc.root())? {
        None => Ok(None),
        Some(r_id) => Ok(Some(pkg.related_part(Owner::Part(chart_part), &r_id)?)),
    }
}

/// `ChartWorkbook.xlsx_part = part`: relate to it as `package`, then `get_or_add_externalData()`
/// and set its rId. Assumes none exists.
pub fn set_xlsx_part(pkg: &mut Package, chart_part: PartId, xlsx: PartId) -> Result<()> {
    let r_id = pkg
        .rels_mut(Owner::Part(chart_part))
        .get_or_add(WORKBOOK_RELATIONSHIP_TYPE, xlsx);
    let doc = pkg.xml_mut(chart_part)?;
    let space = doc.root();
    let external_data = ct_chart_space::get_or_add_externalData(doc, space)?;
    engine::set_attr(
        doc,
        external_data,
        BASEOXMLELEMENT,
        "rId",
        &PyVal::Str(r_id),
    )
}

/// `ChartWorkbook.update_from_xlsx_blob`: replace the related workbook's blob, or add a new one.
pub fn update_from_xlsx_blob(pkg: &mut Package, chart_part: PartId, blob: Vec<u8>) -> Result<()> {
    match xlsx_part(pkg, chart_part)? {
        None => {
            let xlsx = new_embedded(pkg, Some(ProgId::Xlsx), blob)?;
            set_xlsx_part(pkg, chart_part, xlsx)
        }
        Some(xlsx) => pkg.set_blob(xlsx, blob),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chart::part::tests::{chart_xml, package_with_slide};
    use crate::chart::part::{add_chart_part, new_chart_part};
    use crate::error::Error;
    use crate::opc::constants::rt;

    fn external_data(pkg: &Package, chart: PartId) -> String {
        let xml = String::from_utf8(pkg.blob(chart).unwrap().into_owned()).unwrap();
        let at = xml.find("<c:externalData").expect("a c:externalData");
        xml[at..xml.find("</c:externalData>").unwrap() + 17].to_owned()
    }

    #[test]
    fn the_workbook_relationship_is_a_package_relationship() {
        assert!(WORKBOOK_RELATIONSHIP_TYPE.ends_with("/relationships/package"));
    }

    // Probe 2026-11-24, oracle 1.0.2: the chart's only relationship is rId1 -> the workbook, and
    // `c:externalData r:id="rId1"` holds `c:autoUpdate val="0"`.
    #[test]
    fn a_new_chart_part_has_its_workbook_at_rid1_and_an_external_data_naming_it() {
        let (mut pkg, slide) = package_with_slide();
        add_chart_part(&mut pkg, slide, &chart_xml(), b"book".to_vec()).unwrap();
        let chart = pkg.related_part(Owner::Part(slide), "rId2").unwrap();
        let sheet = xlsx_part(&pkg, chart).unwrap().unwrap();
        assert_eq!(
            pkg.partname(sheet).as_str(),
            "/ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"
        );
        let rel = pkg.rels(Owner::Part(chart)).get("rId1").unwrap();
        assert_eq!(rel.reltype(), rt::PACKAGE);
        assert_eq!(pkg.rels(Owner::Part(chart)).len(), 1);
        assert_eq!(
            external_data(&pkg, chart),
            "<c:externalData r:id=\"rId1\"><c:autoUpdate val=\"0\"/></c:externalData>"
        );
    }

    #[test]
    fn a_chart_without_external_data_has_no_workbook() {
        let (mut pkg, _) = package_with_slide();
        let chart = new_chart_part_without_workbook(&mut pkg, &chart_xml());
        assert_eq!(xlsx_part(&pkg, chart).unwrap(), None);
    }

    /// A chart part as `ChartPart.load` makes it, before any workbook.
    fn new_chart_part_without_workbook(pkg: &mut Package, xml: &[u8]) -> PartId {
        use crate::opc::{PackUri, PartBody, PartKind, constants::ct};
        let name = pkg
            .next_partname(crate::chart::part::PARTNAME_TEMPLATE)
            .unwrap();
        let doc = crate::xml::Document::parse(xml).unwrap();
        pkg.add_part(
            PackUri::new(name.as_str()).unwrap(),
            ct::DML_CHART,
            PartKind::Chart,
            PartBody::from_document(doc),
        )
    }

    // parts/chart.py:90-95: an existing part keeps its partname and its rId; only the blob changes.
    #[test]
    fn updating_an_existing_workbook_replaces_the_blob_in_the_same_part() {
        let (mut pkg, slide) = package_with_slide();
        add_chart_part(&mut pkg, slide, &chart_xml(), b"OLD".to_vec()).unwrap();
        let chart = pkg.related_part(Owner::Part(slide), "rId2").unwrap();
        let before = xlsx_part(&pkg, chart).unwrap().unwrap();
        update_from_xlsx_blob(&mut pkg, chart, b"NEW".to_vec()).unwrap();
        let after = xlsx_part(&pkg, chart).unwrap().unwrap();
        assert_eq!(before, after);
        assert_eq!(&*pkg.blob(after).unwrap(), b"NEW");
        assert_eq!(
            pkg.partname(after).as_str(),
            "/ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"
        );
        assert_eq!(pkg.rels(Owner::Part(chart)).len(), 1);
        assert_eq!(external_data(&pkg, chart).matches("rId1").count(), 1);
    }

    // parts/chart.py:90-93: without a workbook one is created while the chart part is not yet
    // related to the slide, then related as `package` and named in a new `c:externalData`.
    #[test]
    fn updating_a_chart_without_a_workbook_adds_one() {
        let (mut pkg, _) = package_with_slide();
        let chart = new_chart_part_without_workbook(&mut pkg, &chart_xml());
        update_from_xlsx_blob(&mut pkg, chart, b"B".to_vec()).unwrap();
        let sheet = xlsx_part(&pkg, chart).unwrap().unwrap();
        assert_eq!(&*pkg.blob(sheet).unwrap(), b"B");
        assert_eq!(
            pkg.rels(Owner::Part(chart)).get("rId1").unwrap().reltype(),
            rt::PACKAGE
        );
        assert!(external_data(&pkg, chart).contains("r:id=\"rId1\""));
    }

    #[test]
    fn set_xlsx_part_relates_first_and_names_the_rid_in_external_data() {
        let (mut pkg, _) = package_with_slide();
        let chart = new_chart_part_without_workbook(&mut pkg, &chart_xml());
        // a relationship already on the chart: the workbook's rId is the next free one
        let other = new_chart_part(&mut pkg, &chart_xml(), b"o".to_vec()).unwrap();
        pkg.rels_mut(Owner::Part(chart))
            .get_or_add(rt::CHART, other);
        let book = new_embedded(&mut pkg, Some(ProgId::Xlsx), b"B".to_vec()).unwrap();
        set_xlsx_part(&mut pkg, chart, book).unwrap();
        assert_eq!(
            external_data(&pkg, chart),
            "<c:externalData r:id=\"rId2\"><c:autoUpdate val=\"0\"/></c:externalData>"
        );
        assert_eq!(xlsx_part(&pkg, chart).unwrap(), Some(book));
    }

    // parts/chart.py:77: `related_part(rId)` of an rId the part does not have is a KeyError.
    #[test]
    fn a_dangling_external_data_rid_is_a_key_error() {
        let (mut pkg, _) = package_with_slide();
        let xml = String::from_utf8(chart_xml()).unwrap().replace(
            "</c:chartSpace>",
            "<c:externalData r:id=\"rId9\"><c:autoUpdate val=\"0\"/></c:externalData></c:chartSpace>",
        );
        let chart = new_chart_part_without_workbook(&mut pkg, xml.as_bytes());
        assert!(matches!(xlsx_part(&pkg, chart), Err(Error::Key(_))));
    }
}
