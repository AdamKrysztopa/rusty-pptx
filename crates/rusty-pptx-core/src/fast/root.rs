//! Reads that need one or two members of the archive, never the part graph: core properties, the
//! thumbnail and one member by name.

use super::ctx::{FastError, Res};
use super::lean::{inflate, member_of};
use super::model::CorePropsModel;
use super::props::core_properties_of;
use crate::error::Error;
use crate::opc::constants::rt;
use crate::opc::package::{Resolved, relationship_lst, resolve_rels};
use crate::opc::packuri::{CONTENT_TYPES_URI, PACKAGE_URI};
use crate::opc::zipio::{MemberBudget, ZipArchive};
use crate::py::PyInt;
use crate::xml::Document;

const ROOT_RELS: &str = "/_rels/.rels";
const THUMBNAIL_DIR: &str = "docProps/thumbnail.";

/// A root relationship: its type and what it names in this archive.
struct RootRel {
    reltype: String,
    target: Target,
}

enum Target {
    Member(usize),
    Missing,
    External,
}

/// The root relationships of an archive that has `[Content_Types].xml` and a single internal
/// `officeDocument` relationship to a member.
fn open_root(zip: &ZipArchive<'_>, budget: &MemberBudget) -> Res<Vec<RootRel>> {
    if member_of(zip, CONTENT_TYPES_URI).is_none() {
        return Err(Error::Key(format!("no member '{CONTENT_TYPES_URI}' in package")).into());
    }
    let rels = match member_of(zip, ROOT_RELS) {
        Some(entry) => {
            let member = inflate(zip, budget, entry)?;
            let xml = relationship_lst(&Document::parse_part(&member.bytes)?)?;
            resolve_rels(PACKAGE_URI, &xml, |name| {
                Some(member_of(zip, name.as_str()))
            })?
        }
        None => Vec::new(),
    };
    let rels: Vec<RootRel> = rels
        .into_iter()
        .map(|(_, reltype, target)| RootRel {
            reltype,
            target: match target {
                Resolved::Part(Some(entry)) => Target::Member(entry),
                Resolved::Part(None) => Target::Missing,
                Resolved::External(_) => Target::External,
            },
        })
        .collect();
    let mut main = rels.iter().filter(|r| r.reltype == rt::OFFICE_DOCUMENT);
    match (main.next(), main.next()) {
        (
            Some(RootRel {
                target: Target::Member(_),
                ..
            }),
            None,
        ) => Ok(rels),
        (None, _) => Err(Error::Key(format!(
            "no relationship of type '{}' in collection",
            rt::OFFICE_DOCUMENT
        ))
        .into()),
        (Some(_), Some(_)) => Err(Error::Value(format!(
            "multiple relationships of type '{}' in collection",
            rt::OFFICE_DOCUMENT
        ))
        .into()),
        (Some(_), None) => Err(FastError::Core(Error::Value(
            "the office document relationship does not name a member of the package".into(),
        ))),
    }
}

/// The core properties named by the package's own relationships. A package without the
/// relationship has none: empty strings, revision 0 and no timestamps. A relationship that is
/// external, repeated or without a member is an error.
pub fn metadata(zip: &ZipArchive<'_>) -> Res<CorePropsModel> {
    let budget = MemberBudget::new();
    let rels = open_root(zip, &budget)?;
    let mut found = rels.iter().filter(|r| r.reltype == rt::CORE_PROPERTIES);
    let rel = match (found.next(), found.next()) {
        (None, _) => return Ok(empty_properties()),
        (Some(_), Some(_)) => {
            return Err(Error::Value(format!(
                "multiple relationships of type '{}' in collection",
                rt::CORE_PROPERTIES
            ))
            .into());
        }
        (Some(rel), None) => rel,
    };
    let entry = match &rel.target {
        Target::Member(entry) => *entry,
        Target::External => {
            return Err(Error::Value("the core properties relationship is external".into()).into());
        }
        Target::Missing => {
            return Err(Error::Key(
                "the core properties relationship names a missing member".into(),
            )
            .into());
        }
    };
    let member = inflate(zip, &budget, entry)?;
    core_properties_of(&Document::parse_part(&member.bytes)?)
}

fn empty_properties() -> CorePropsModel {
    CorePropsModel {
        title: String::new(),
        subject: String::new(),
        author: String::new(),
        keywords: String::new(),
        comments: String::new(),
        category: String::new(),
        last_modified_by: String::new(),
        content_status: String::new(),
        identifier: String::new(),
        language: String::new(),
        version: String::new(),
        revision: PyInt::Small(0),
        created: None,
        modified: None,
        last_printed: None,
    }
}

/// The member `partname` names: one leading `/` is dropped, and what is left is not empty and
/// holds no NUL and no `..` segment.
pub fn member_name(partname: &str) -> Option<&str> {
    let name = partname.strip_prefix('/').unwrap_or(partname);
    let bad = name.is_empty() || name.contains('\0') || name.split('/').any(|s| s == "..");
    (!bad).then_some(name)
}

/// The bytes of the member `name`, `None` without one. The archive need not be a presentation.
pub fn read_part(zip: &ZipArchive<'_>, name: &str) -> Res<Option<Vec<u8>>> {
    let Some(entry) = zip.index_of(name) else {
        return Ok(None);
    };
    let budget = MemberBudget::new();
    let limit = budget.remaining();
    let over = || {
        FastError::Budget(format!(
            "the member {name:?} is over the {limit} byte limit"
        ))
    };
    if zip.entries()[entry].file_size() > limit as u64 {
        return Err(over());
    }
    match zip.read_declared(entry, &budget) {
        Ok(bytes) => Ok(Some(bytes)),
        Err(Error::Memory) => Err(over()),
        Err(e) => Err(e.into()),
    }
}

/// Whether the archive member `name` is `docProps/thumbnail.<extension>`, a direct child of
/// `docProps`: a part under `docProps/thumbnail.assets/` is not a thumbnail.
pub(super) fn is_thumbnail_member(name: &str) -> bool {
    name.strip_prefix(THUMBNAIL_DIR)
        .is_some_and(|ext| !ext.is_empty() && !ext.contains('/'))
}

/// The bytes of the one member named `docProps/thumbnail.<extension>`, `None` without one.
pub fn thumbnail(zip: &ZipArchive<'_>) -> Res<Option<Vec<u8>>> {
    let budget = MemberBudget::new();
    open_root(zip, &budget)?;
    let mut found = zip
        .names()
        .enumerate()
        .filter(|(_, name)| is_thumbnail_member(name));
    let Some((entry, _)) = found.next() else {
        return Ok(None);
    };
    if found.next().is_some() {
        return Err(Error::Value("the package holds more than one thumbnail".into()).into());
    }
    Ok(Some(zip.read_budgeted(entry, &budget, &mut |_| Ok(()))?))
}

#[cfg(test)]
mod tests {
    use super::member_name;

    #[test]
    fn member_name_drops_one_slash_and_refuses_what_is_no_member_name() {
        for (given, name) in [
            ("a/b", "a/b"),
            ("/a/b", "a/b"),
            ("//a", "/a"),
            ("..a/b..", "..a/b.."),
        ] {
            assert_eq!(member_name(given), Some(name), "{given:?}");
        }
        for given in ["", "/", "..", "/..", "../a", "a/..", "a/../b", "a\0b"] {
            assert_eq!(member_name(given), None, "{given:?}");
        }
    }
}
