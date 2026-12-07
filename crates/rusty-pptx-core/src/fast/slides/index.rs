//! A source deck read as a graph: its reachable parts, their relationships and where their
//! members sit in the ZIP directory. Nothing but `[Content_Types].xml` and the `.rels` members is
//! inflated.

use std::collections::VecDeque;

use rustc_hash::{FxHashMap, FxHashSet};

use super::SlideError;
use crate::opc::constants::{ct, rt, rtm};
use crate::opc::content_types::ContentTypeMap;
use crate::opc::oxml::{PR_NS, child_elements, target_mode};
use crate::opc::packuri::{CONTENT_TYPES_URI, PACKAGE_URI, PackUri};
use crate::opc::zipio::{MemberBudget, ZIP_FILECOUNT_LIMIT, ZipArchive};
use crate::xml::{Document, QName};

pub(super) enum Target {
    Part(usize),
    External(String),
    Missing(String),
}

pub(super) struct Rel {
    pub rid: String,
    pub reltype: String,
    pub target: Target,
}

pub(super) struct Part {
    pub uri: PackUri,
    pub member: usize,
    pub ctype: String,
    pub rels: Vec<Rel>,
    pub rels_member: Option<usize>,
}

pub(super) struct Index<'a> {
    pub zip: &'a ZipArchive<'a>,
    pub budget: MemberBudget,
    pub parts: Vec<Part>,
    pub root: Vec<Rel>,
    pub root_rels_member: Option<usize>,
}

/// An inflated member; its charge on the budget ends with it.
pub(super) struct Member<'b> {
    pub bytes: Vec<u8>,
    budget: &'b MemberBudget,
}

impl Drop for Member<'_> {
    fn drop(&mut self) {
        self.budget.release(self.bytes.capacity());
    }
}

const SIGNATURE_PREFIX: &str = "application/vnd.openxmlformats-package.digital-signature";
const VBA_PROJECT: &str = "application/vnd.ms-office.vbaProject";

struct RawRel {
    id: String,
    reltype: String,
    target: String,
    external: bool,
}

fn parse_rels(bytes: &[u8], owner: &str) -> Result<Vec<RawRel>, SlideError> {
    let doc = Document::parse_part(bytes)?;
    let root = doc.root();
    if doc.name(root)? != QName::from_parts(Some(PR_NS), "Relationships") {
        return Err(SlideError::Parse(format!(
            "the relationships of {owner} are not a Relationships element"
        )));
    }
    let q = QName::from_parts(Some(PR_NS), "Relationship");
    let mut out = Vec::new();
    for el in child_elements(&doc, root, &q)? {
        let attr = |name: &str| -> Result<String, SlideError> {
            doc.attr(el, &QName::from_parts(None, name))?
                .map(str::to_owned)
                .ok_or_else(|| {
                    SlideError::Parse(format!("a relationship of {owner} has no {name} attribute"))
                })
        };
        out.push(RawRel {
            id: attr("Id")?,
            reltype: attr("Type")?,
            target: attr("Target")?,
            external: target_mode(&doc, el)? == rtm::EXTERNAL,
        });
    }
    Ok(out)
}

impl<'a> Index<'a> {
    pub fn new(zip: &'a ZipArchive<'a>) -> Result<Index<'a>, SlideError> {
        let mut seen = FxHashSet::default();
        for entry in zip.entries() {
            if !seen.insert(entry.name.to_lowercase()) {
                return Err(SlideError::Parse(format!(
                    "the package holds the member {} twice",
                    entry.name
                )));
            }
        }
        let budget = MemberBudget::new();
        let types_at = member_of(zip, CONTENT_TYPES_URI)
            .ok_or_else(|| SlideError::Parse("the package has no [Content_Types].xml".into()))?;
        let types = ContentTypeMap::from_xml(&inflate(zip, &budget, types_at)?.bytes)?;

        let rels_of = |owner: &PackUri| -> Result<(Vec<RawRel>, Option<usize>), SlideError> {
            let rels_uri = if owner.as_str() == PACKAGE_URI {
                PackUri::new("/_rels/.rels")?
            } else {
                owner.rels_uri()
            };
            match member_of(zip, rels_uri.as_str()) {
                None => Ok((Vec::new(), None)),
                Some(at) => {
                    let member = inflate(zip, &budget, at)?;
                    let rels = parse_rels(&member.bytes, owner.as_str())?;
                    let mut ids = FxHashSet::default();
                    for rel in &rels {
                        if !ids.insert(rel.id.as_str()) {
                            return Err(SlideError::Parse(format!(
                                "{} lists the relationship {} twice",
                                owner.as_str(),
                                rel.id
                            )));
                        }
                    }
                    Ok((rels, Some(at)))
                }
            }
        };

        let mut index = Index {
            zip,
            budget: MemberBudget::new(),
            parts: Vec::new(),
            root: Vec::new(),
            root_rels_member: None,
        };
        let mut by_uri: FxHashMap<String, usize> = FxHashMap::default();
        let mut raw: Vec<Vec<RawRel>> = Vec::new();
        let mut queue: VecDeque<usize> = VecDeque::new();

        let (root_raw, root_at) = rels_of(&PackUri::package())?;
        index.root_rels_member = root_at;
        let resolve = |base: &str,
                       rel: &RawRel,
                       index: &mut Index<'a>,
                       raw: &mut Vec<Vec<RawRel>>,
                       queue: &mut VecDeque<usize>,
                       by_uri: &mut FxHashMap<String, usize>|
         -> Result<Target, SlideError> {
            if rel.external {
                return Ok(Target::External(rel.target.clone()));
            }
            let uri = PackUri::from_rel_ref(base, &rel.target)?;
            if let Some(&at) = by_uri.get(uri.as_str()) {
                return Ok(Target::Part(at));
            }
            let Some(member) = member_of(zip, uri.as_str()) else {
                return Ok(Target::Missing(uri.as_str().to_owned()));
            };
            if index.parts.len() as u64 >= ZIP_FILECOUNT_LIMIT {
                return Err(SlideError::Parse(format!(
                    "the package names more than {ZIP_FILECOUNT_LIMIT} parts"
                )));
            }
            let ctype = types.get(&uri)?.to_owned();
            if ctype.starts_with(SIGNATURE_PREFIX) {
                return Err(SlideError::Parse(
                    "a signed package is not supported".to_owned(),
                ));
            }
            if ctype == VBA_PROJECT || ctype == ct::PML_PRES_MACRO_MAIN {
                return Err(SlideError::Parse(
                    "a macro-enabled package is not supported".to_owned(),
                ));
            }
            let (rels, rels_member) = rels_of(&uri)?;
            let at = index.parts.len();
            by_uri.insert(uri.as_str().to_owned(), at);
            index.parts.push(Part {
                uri,
                member,
                ctype,
                rels: Vec::new(),
                rels_member,
            });
            raw.push(rels);
            queue.push_back(at);
            Ok(Target::Part(at))
        };

        for rel in &root_raw {
            if rel.reltype == rt::SIGNATURE || rel.reltype == rt::ORIGIN {
                return Err(SlideError::Parse(
                    "a signed package is not supported".to_owned(),
                ));
            }
            let target = resolve(
                PACKAGE_URI,
                rel,
                &mut index,
                &mut raw,
                &mut queue,
                &mut by_uri,
            )?;
            index.root.push(Rel {
                rid: rel.id.clone(),
                reltype: rel.reltype.clone(),
                target,
            });
        }
        while let Some(at) = queue.pop_front() {
            let base = index.parts[at].uri.baseURI().to_owned();
            let rels = std::mem::take(&mut raw[at]);
            let mut done = Vec::with_capacity(rels.len());
            for rel in &rels {
                let target = resolve(&base, rel, &mut index, &mut raw, &mut queue, &mut by_uri)?;
                done.push(Rel {
                    rid: rel.id.clone(),
                    reltype: rel.reltype.clone(),
                    target,
                });
            }
            index.parts[at].rels = done;
        }
        Ok(index)
    }

    pub fn inflate(&self, part: usize) -> Result<Member<'_>, SlideError> {
        inflate(self.zip, &self.budget, self.parts[part].member)
    }

    pub fn name(&self, part: usize) -> &str {
        self.parts[part].uri.as_str()
    }

    pub fn rel_target(&self, owner: usize, rid: &str) -> Option<usize> {
        self.parts[owner].rels.iter().find_map(|r| match &r.target {
            Target::Part(p) if r.rid == rid => Some(*p),
            _ => None,
        })
    }

    /// The part the package's only relationship of `reltype` names.
    pub fn root_part(&self, reltype: &str) -> Result<usize, SlideError> {
        let mut found = self.root.iter().filter(|r| r.reltype == reltype);
        match (found.next(), found.next()) {
            (
                Some(Rel {
                    target: Target::Part(p),
                    ..
                }),
                None,
            ) => Ok(*p),
            (None, _) => Err(SlideError::Parse(
                "the package has no presentation part".to_owned(),
            )),
            _ => Err(SlideError::Parse(
                "the package names its presentation part ambiguously".to_owned(),
            )),
        }
    }
}

fn member_of(zip: &ZipArchive<'_>, uri: &str) -> Option<usize> {
    zip.index_of(uri.strip_prefix('/')?)
}

fn inflate<'b>(
    zip: &ZipArchive<'_>,
    budget: &'b MemberBudget,
    member: usize,
) -> Result<Member<'b>, SlideError> {
    let bytes = zip.read_budgeted(member, budget, &mut |_| Ok(()))?;
    Ok(Member { bytes, budget })
}
