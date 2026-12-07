//! Upstream's declarative element classes (`pptx.oxml.xmlchemy`): the generated schema in
//! `schema_generated.rs`, the engine that runs its members with upstream's dynamic dispatch,
//! the simple types, and the members upstream writes by hand (`overrides.rs`).

pub mod engine;
pub mod overrides;
pub mod pyval;
pub mod schema_generated;
pub mod simpletypes;

#[cfg(test)]
mod simpletype_table_tests;
#[cfg(test)]
mod tests;

pub use pyval::{EnumMember, NeedText, PyVal, Text, Which, XmlEnum};
pub use simpletypes::SimpleType;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Card {
    ZeroOrOne,
    ZeroOrMore,
    OneOrMore,
    OneAndOnlyOne,
    ZeroOrOneChoice,
}

/// What a generated member does; tags are `prefix:local`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    Get,
    GetRequired,
    List,
    New(&'static str),
    Insert(&'static str),
    Add(&'static str),
    GetOrAdd,
    Remove,
    PublicAdd,
    Group,
    RemoveGroup,
    ChoiceGet(&'static str),
    GetOrChangeTo(&'static str),
}

#[derive(Debug)]
pub struct ChildDecl {
    pub prop: &'static str,
    pub card: Card,
    /// Empty for a choice group, whose member tags are in `choices`.
    pub tag: &'static str,
    pub successors: &'static [&'static str],
    pub choices: &'static [&'static str],
    /// Members the declaration adds to its class (those the class did not already have).
    pub members: &'static [(&'static str, Op)],
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Default {
    None,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(&'static str),
    Emu(i64),
    Enum(&'static XmlEnum, &'static str),
}

#[derive(Debug)]
pub struct AttrDecl {
    pub prop: &'static str,
    /// The attribute name as declared, `prefix:local` for a namespaced one.
    pub attr: &'static str,
    pub st: SimpleType,
    pub required: bool,
    pub default: Default,
}

#[derive(Debug)]
pub struct ElementClass {
    pub name: &'static str,
    pub module: &'static str,
    /// Indexes into `CLASSES`, the class itself first, `BaseOxmlElement` last.
    pub mro: &'static [usize],
    pub tags: &'static [&'static str],
    pub children: &'static [ChildDecl],
    pub attrs: &'static [AttrDecl],
    /// Members written by hand on this class.
    pub hand: &'static [&'static str],
    /// The task that ports each `hand` member.
    pub hand_owners: &'static [&'static str],
}

pub use schema_generated::{CLASSES, TAGS};

/// The class `oxml_parser` constructs for a `prefix:local` tag.
pub fn class_for_tag(nsptag: &str) -> Option<usize> {
    TAGS.binary_search_by(|(t, _)| (*t).cmp(nsptag))
        .ok()
        .map(|i| TAGS[i].1)
}

/// [`class_for_tag`] for a name given as namespace URI and local name, without building the
/// `prefix:local` string: two hash lookups.
pub fn class_for_name(uri: &str, local: &str) -> Option<usize> {
    tag_for_name(uri, local).map(|tag| TAGS[tag].1)
}

/// The index in `TAGS` of an element name given as namespace URI and local name.
pub fn tag_for_name(uri: &str, local: &str) -> Option<usize> {
    use rustc_hash::FxHashMap;
    use std::sync::OnceLock;
    static BY_URI: OnceLock<FxHashMap<&'static str, FxHashMap<&'static str, usize>>> =
        OnceLock::new();
    let by_uri = BY_URI.get_or_init(|| {
        let mut map: FxHashMap<&'static str, FxHashMap<&'static str, usize>> = FxHashMap::default();
        for (tag, (nsptag, _)) in TAGS.iter().enumerate() {
            let Some((prefix, local)) = nsptag.split_once(':') else {
                continue;
            };
            if let Some(uri) = crate::xml::ns::NSMAP
                .iter()
                .rev()
                .find(|(p, _)| *p == prefix)
                .map(|(_, u)| *u)
            {
                map.entry(uri).or_default().insert(local, tag);
            }
        }
        map
    });
    by_uri.get(uri)?.get(local).copied()
}

/// The class of an element name, by vocabulary ids when both parts are vocabulary names (every
/// registered tag is): an array index and a short scan, no string hashing.
pub fn class_for_qname(q: &crate::xml::QName) -> Option<usize> {
    tag_for_qname(q).map(|tag| TAGS[tag].1)
}

/// The index in `TAGS` of an element name: the registered tag it is, which also tells its class
/// and the `{uri}local` string its `tag` reads as.
pub fn tag_for_qname(q: &crate::xml::QName) -> Option<usize> {
    use std::sync::OnceLock;
    /// Per vocabulary local name, the (namespace id, tag) pairs; whether any registered tag
    /// lies outside the vocabulary.
    type ByLocal = (Vec<Vec<(u32, usize)>>, bool);
    static BY_LOCAL: OnceLock<ByLocal> = OnceLock::new();
    let (Some(ns), local) = (q.ns_ref(), q.local_ref()) else {
        return None;
    };
    let (Some(ns_id), Some(local_id)) = (ns.atom_ref().static_index(), local.static_index()) else {
        return tag_for_name(ns.uri(), local.as_str());
    };
    let (table, has_dynamic) = BY_LOCAL.get_or_init(|| {
        let mut table = vec![Vec::new(); crate::xml::vocabulary_len()];
        let mut has_dynamic = false;
        for (tag, (nsptag, _)) in TAGS.iter().enumerate() {
            let Some((prefix, local)) = nsptag.split_once(':') else {
                continue;
            };
            let Some(uri) = crate::xml::ns::uri_for_prefix(prefix) else {
                continue;
            };
            let (Some(ns_id), Some(local_id)) = (
                crate::xml::Atom::new(uri).static_index(),
                crate::xml::Atom::new(local).static_index(),
            ) else {
                has_dynamic = true;
                continue;
            };
            table[local_id as usize].push((ns_id, tag));
        }
        (table, has_dynamic)
    });
    table[local_id as usize]
        .iter()
        .find(|(id, _)| *id == ns_id)
        .map(|(_, tag)| *tag)
        .or_else(|| {
            // A registered tag whose parts are not both vocabulary names is found by string.
            has_dynamic
                .then(|| tag_for_name(ns.uri(), local.as_str()))
                .flatten()
        })
}

pub fn class_by_name(name: &str) -> Option<usize> {
    CLASSES.iter().position(|c| c.name == name)
}
