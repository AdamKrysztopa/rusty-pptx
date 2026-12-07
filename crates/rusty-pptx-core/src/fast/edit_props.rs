//! `set_core_properties`: the core properties part changes in one save, and is created when the
//! package has none.

use std::time::{SystemTime, UNIX_EPOCH};

use super::budget::MAX_ARCHIVE_BYTES;
use super::ctx::FastError;
use super::edit::{Plan, Reader, RelRow, invalid, main_part};
use crate::coreprops::{
    self, Stamp, Text, add_revision_element, add_stamp_element, new_core_properties,
    set_revision_text, set_stamp_text,
};
use crate::opc::constants::{ct, rt};
use crate::opc::oxml::{add_override, add_rel};
use crate::opc::packuri::PackUri;
use crate::opc::zipio::ZipArchive;
use crate::qn;
use crate::xml::{Document, NodeKind, QName};

const CORE_PART: &str = "/docProps/core.xml";
const CORE_MEMBER: &str = "docProps/core.xml";
const CONTENT_TYPES: &str = "[Content_Types].xml";

fn package_rels(reader: &Reader<'_, '_>) -> Result<Vec<RelRow>, FastError> {
    reader.rels(&PackUri::package())
}

/// One property to set, its value already in the form the part stores.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Prop {
    Text(Text, String),
    Revision(String),
    /// `%Y-%m-%dT%H:%M:%SZ`.
    Stamp(Stamp, String),
}

fn apply(doc: &mut Document, props: &[Prop]) -> Result<(), FastError> {
    let root = doc.root();
    if doc.name(root)? != qn!("cp:coreProperties") {
        return Err(invalid(
            "the core properties part does not hold cp:coreProperties",
        ));
    }
    for prop in props {
        match prop {
            Prop::Text(which, value) => coreprops::set_text(doc, root, *which, value)?,
            Prop::Revision(text) => {
                let el = add_revision_element(doc, root)?;
                set_revision_text(doc, el, text)?;
            }
            Prop::Stamp(which, text) => {
                let el = add_stamp_element(doc, root, *which)?;
                set_stamp_text(doc, root, el, *which, Some(text))?;
            }
        }
    }
    Ok(())
}

/// The current UTC time as the part stores it.
pub fn utc_now() -> String {
    let seconds = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs());
    let days = i64::try_from(seconds / 86_400).unwrap_or(0);
    let rest = seconds % 86_400;
    let (year, month, day) = civil(days);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        rest / 3600,
        rest % 3600 / 60,
        rest % 60
    )
}

/// The proleptic Gregorian date `days` after 1970-01-01.
fn civil(days: i64) -> (i64, i64, i64) {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(month <= 2), month, day)
}

/// Plan the edit of the core properties. `now` is the stamp a created part gets as `modified`.
pub fn plan_props(archive: &ZipArchive<'_>, props: &[Prop], now: &str) -> Result<Plan, FastError> {
    let mut plan = Plan::default();
    if props.is_empty() {
        return Ok(plan);
    }
    let reader = Reader { archive };
    main_part(&reader)?;
    let package = PackUri::package();
    let rows = package_rels(&reader)?;
    let mut cores = rows.iter().filter(|r| r.reltype == rt::CORE_PROPERTIES);
    let existing = cores.next();
    if cores.next().is_some() {
        return Err(invalid(
            "the package holds several core properties relationships",
        ));
    }
    if let Some(row) = existing {
        let partname = reader.resolve(&package, row)?;
        let member = reader
            .index(&partname)
            .ok_or_else(|| invalid(format!("{} is missing", partname.as_str())))?;
        let mut doc = reader.tree(member)?;
        let before = doc.to_bytes();
        apply(&mut doc, props)?;
        let after = doc.to_bytes();
        if after != before {
            plan.replaced.push((member, after));
        }
        return Ok(plan);
    }

    if archive.index_of(CORE_MEMBER).is_some() {
        return Err(invalid(format!(
            "{CORE_PART} exists but no relationship names it"
        )));
    }
    let mut doc = new_core_properties()?;
    let defaults = [
        Prop::Text(Text::Title, "PowerPoint Presentation".to_owned()),
        Prop::Text(Text::LastModifiedBy, "python-pptx".to_owned()),
        Prop::Revision("1".to_owned()),
        Prop::Stamp(Stamp::Modified, now.to_owned()),
    ];
    apply(&mut doc, &defaults)?;
    apply(&mut doc, props)?;
    let core = doc.to_bytes();

    let types = reader.member(CONTENT_TYPES)?;
    let mut types_doc = reader.tree(types)?;
    let types_root = types_doc.root();
    let override_name = QName::from_parts(Some(crate::opc::oxml::CT_NS), "Override");
    for el in types_doc.children(types_root)? {
        if types_doc.kind(el)? == NodeKind::Element
            && types_doc.name(el)? == override_name
            && types_doc
                .attr(el, &QName::from_parts(None, "PartName"))?
                .is_some_and(|name| name.eq_ignore_ascii_case(CORE_PART))
        {
            return Err(invalid(format!(
                "[Content_Types].xml already has an override for {CORE_PART}"
            )));
        }
    }
    add_override(
        &mut types_doc,
        types_root,
        CORE_PART,
        ct::OPC_CORE_PROPERTIES,
    )?;

    let rels = reader.member("_rels/.rels")?;
    let mut rels_doc = reader.tree(rels)?;
    let rels_root = rels_doc.root();
    let rid = (1..)
        .map(|n| format!("rId{n}"))
        .find(|rid| rows.iter().all(|r| r.rid != *rid))
        .expect("a finite set leaves an unused id");
    add_rel(
        &mut rels_doc,
        rels_root,
        &rid,
        rt::CORE_PROPERTIES,
        CORE_MEMBER,
        false,
    )?;

    let added = core.len();
    if added > MAX_ARCHIVE_BYTES {
        return Err(FastError::Budget(format!(
            "the new part is over the {MAX_ARCHIVE_BYTES} byte limit"
        )));
    }
    plan.replaced.push((rels, rels_doc.to_bytes()));
    plan.replaced.push((types, types_doc.to_bytes()));
    plan.replaced.sort_by_key(|r| r.0);
    plan.appended.push((CORE_MEMBER.to_owned(), core));
    Ok(plan)
}
