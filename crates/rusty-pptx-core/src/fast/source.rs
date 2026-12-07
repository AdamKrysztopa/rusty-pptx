//! What extraction needs of a package: parts, their relationships and their XML trees. A reader
//! that never builds a [`Package`] implements this and shares the extraction code.

use std::hash::Hash;

use crate::error::Result;
use crate::opc::{Owner, Package, PartId, Rel, Target};
use crate::xml::Document;

#[derive(Clone)]
pub enum RelTarget<P> {
    Part(P),
    External(String),
}

/// What a relationship id names in a part's relationships.
pub enum Lookup<P> {
    Missing,
    External(String),
    Part(P),
}

#[derive(Clone)]
pub struct RelInfo<P> {
    pub rid: String,
    pub reltype: String,
    pub target: RelTarget<P>,
}

pub trait Source {
    type Part: Copy + Eq + Hash;

    /// Every reachable part, each once, in order of first reference.
    fn part_ids(&self) -> Vec<Self::Part>;

    /// The relationships of a part, or of the package for `None`, in document order.
    fn rel_infos(&self, owner: Option<Self::Part>) -> Vec<RelInfo<Self::Part>>;

    /// The target of the only relationship of `reltype`; an error for none or several.
    fn related_by_type(&self, owner: Option<Self::Part>, reltype: &str) -> Result<Self::Part>;

    /// What relationship `rid` of `owner` names.
    fn lookup(&self, owner: Self::Part, rid: &str) -> Lookup<Self::Part>;

    /// Whether the part holds a relationship of `reltype`.
    fn has_rel_type(&self, owner: Self::Part, reltype: &str) -> bool;

    fn part_name(&self, part: Self::Part) -> String;

    fn part_content_type(&self, part: Self::Part) -> Option<String>;

    fn part_tree(&self, part: Self::Part) -> Result<&Document>;
}

fn owner_of(owner: Option<PartId>) -> Owner {
    owner.map_or(Owner::Package, Owner::Part)
}

impl Source for Package {
    type Part = PartId;

    fn part_ids(&self) -> Vec<PartId> {
        self.iter_parts()
    }

    fn rel_infos(&self, owner: Option<PartId>) -> Vec<RelInfo<PartId>> {
        Package::rels(self, owner_of(owner))
            .iter()
            .filter_map(|rel| {
                let target = match rel.target() {
                    Target::Part(p) => RelTarget::Part(*p),
                    Target::External(url) => RelTarget::External(url.clone()),
                    Target::Object(_) => return None,
                };
                Some(RelInfo {
                    rid: rel.rId().to_owned(),
                    reltype: rel.reltype().to_owned(),
                    target,
                })
            })
            .collect()
    }

    fn related_by_type(&self, owner: Option<PartId>, reltype: &str) -> Result<PartId> {
        self.part_related_by(owner_of(owner), reltype)
    }

    fn lookup(&self, owner: PartId, rid: &str) -> Lookup<PartId> {
        match Package::rels(self, Owner::Part(owner))
            .get(rid)
            .map(Rel::target)
        {
            Ok(Target::Part(p)) => Lookup::Part(*p),
            Ok(Target::External(url)) => Lookup::External(url.clone()),
            Ok(Target::Object(_)) | Err(_) => Lookup::Missing,
        }
    }

    fn has_rel_type(&self, owner: PartId, reltype: &str) -> bool {
        Package::rels(self, Owner::Part(owner))
            .iter()
            .any(|rel| rel.reltype() == reltype)
    }

    fn part_name(&self, part: PartId) -> String {
        self.partname(part).as_str().to_owned()
    }

    fn part_content_type(&self, part: PartId) -> Option<String> {
        self.content_type(part).map(str::to_owned)
    }

    fn part_tree(&self, part: PartId) -> Result<&Document> {
        self.xml(part)
    }
}
