//! lxml-shaped XML documents: an arena of element, comment, PI and entity-reference nodes
//! with lxml's text/tail model, parsed and serialized the way python-pptx's lxml setup does.

#[rustfmt::skip]
mod atoms;
#[rustfmt::skip]
mod charsets;
mod charsets_wide;
#[rustfmt::skip]
mod ncname4;
pub mod conform;
mod cores;
#[cfg(test)]
pub(crate) mod counting;
mod decode;
mod decode_iso;
pub mod diaglog;
#[cfg(feature = "test-hooks")]
pub use decode::cjk_base_decode;
mod dtd;
pub mod elementpath;
mod fast;
#[cfg(any(test, feature = "test-hooks"))]
mod fastcheck;
mod handle;
mod ids;
mod many;
pub mod name;
pub mod node_path;
pub mod ns;
mod parse;
mod reconcile;
mod sstr;
mod store;
mod tree;
pub mod walk;
mod write;
pub mod xpath;

#[cfg(test)]
mod fast_tests;
#[cfg(test)]
mod tests;
#[cfg(test)]
mod tree_tests;

#[cfg(any(test, feature = "test-hooks"))]
pub use fastcheck::{FastCheck, fast_vs_exact};
#[cfg(feature = "test-hooks")]
pub use handle::pins_created;
#[cfg(feature = "test-hooks")]
pub use handle::seed_document_identity;
pub use handle::{KeepProvider, PinGuard, take_reclaim_due};
pub(crate) use many::map_largest_first_with_state;
#[cfg(test)]
pub(crate) use many::test_trace;
pub use many::{
    PARALLEL_MIN_PARTS, default_parse_workers, map_largest_first, parse_many, parse_many_with,
};
pub use name::{Atom, Ns, QName, VocabKey};

/// How many names the static vocabulary holds.
pub fn vocabulary_len() -> usize {
    atoms::N
}
pub use ns::NsMap;
use sstr::Pool;
pub use sstr::SStr;
pub(crate) use tree::check_str;
pub use tree::{Place, Slice, adopt, adopt_into, check_ns_entry, check_ns_prefix, check_ns_uri};
pub(crate) use write::escape_attr;
pub use xpath::{NsPairs, XItem, XValue, xpath, xpath_ns};

use std::sync::Arc;

use rustc_hash::{FxHashMap, FxHashSet};

use crate::error::{Error, Result};
use store::{Span32, TextPair};

const NIL: u32 = u32::MAX;

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub struct NodeId {
    slot: u32,
    /// The low 32 bits of the document that issued the id; using the id on another document is
    /// an error. The document identity is 48 bits wide, which keeps an id at 12 bytes.
    doc_low: u32,
    /// Moves on each time the slot is reused; a slot that reaches `u16::MAX` is retired.
    generation: u16,
    doc_high: u16,
}

impl NodeId {
    /// The document that issued the id; unique across every document of the process.
    pub fn doc(self) -> u64 {
        u64::from(self.doc_low) | u64::from(self.doc_high) << 32
    }

    /// The id as three words, for storage that cannot hold the type itself.
    pub fn to_parts(self) -> [u32; 3] {
        [
            self.slot,
            self.doc_low,
            u32::from(self.generation) | u32::from(self.doc_high) << 16,
        ]
    }

    /// The id [`NodeId::to_parts`] gave: no check, a stale id fails at its next use as always.
    pub fn from_parts(parts: [u32; 3]) -> NodeId {
        NodeId {
            slot: parts[0],
            doc_low: parts[1],
            generation: parts[2] as u16,
            doc_high: (parts[2] >> 16) as u16,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum NodeKind {
    Element,
    Comment,
    Pi,
    /// An entity reference kept unexpanded (`resolve_entities=False`), lxml's `_Entity`.
    Entity,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Attr {
    pub name: QName,
    /// The prefix written in the source; `None` for unprefixed attributes.
    pub prefix: Option<Atom>,
    pub value: SStr,
    /// Serialized form when the value still holds entity references (lxml keeps them).
    pub(crate) raw: Option<Box<str>>,
}

/// One namespace declaration as written on an element; `uri` is empty for `xmlns=""`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct NsDecl {
    pub prefix: Option<Atom>,
    pub uri: Atom,
}

/// Text, tail, attributes and declarations live in the document's side tables, which keeps
/// the node small (most nodes have none of them).
#[derive(Clone, Debug)]
struct Node {
    kind: NodeKind,
    /// The parent is a document node (lxml: root element and its comment/PI siblings, or the
    /// node a factory such as `Element()`/`deepcopy` created); `parent` is then `NIL`.
    top: bool,
    /// Element tag, PI target, or entity name.
    name: QName,
    prefix: Option<Atom>,
    parent: u32,
    first: u32,
    last: u32,
    prev: u32,
    next: u32,
    /// The lxml document the node belongs to; keys the `nsN` prefix counter.
    vdoc: u32,
    /// Index into `Document::texts`, or `NIL`: element text / comment content / PI data /
    /// `&name;` of an entity reference, and the tail.
    texts: u32,
    attrs: Span32,
    ns_decls: Span32,
}

#[derive(Clone, Debug)]
pub(crate) struct Slot {
    /// Even while the slot holds a live node, odd while it is free.
    generation: u16,
    node: Node,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Doctype {
    pub name: String,
    pub public_id: Option<String>,
    pub system_id: Option<String>,
    pub internal_subset: bool,
}

#[derive(Clone, Debug)]
pub struct Document {
    slots: Vec<Slot>,
    /// First document-level node; the chain runs through prolog, root and trailing nodes.
    head: u32,
    /// The element parsed as the document root. It stays the part's element when moved,
    /// as upstream's `part._element` does.
    root: u32,
    revision: u64,
    version: Box<str>,
    encoding: Option<Box<str>>,
    standalone: Option<bool>,
    doctype: Option<Doctype>,
    /// Replacement text of internal general entities, for XPath string values.
    entities: Arc<FxHashMap<Box<str>, Box<str>>>,
    /// `xml:id` registrations per lxml document (see `ids.rs`).
    ids: FxHashMap<(u32, Box<str>), (u32, u16)>,
    /// Elements whose `xml:id` attribute libxml2 types as an ID (`prop->atype`).
    id_types: FxHashSet<(u32, u16)>,
    arena: handle::Arena,
    /// Text the parser kept: spans in `texts` and `attrs` point into it, so it is never
    /// written or replaced. Only those raw pointers read it.
    #[allow(dead_code)]
    pool: Pool,
    texts: Vec<TextPair>,
    text_free: Vec<u32>,
    attrs: Vec<Attr>,
    decls: Vec<NsDecl>,
    /// Pool entries no node's range covers any more.
    garbage: usize,
    /// What the parse reported that did not reject it (warnings), until it is published to the
    /// thread's log by whoever consumes the document.
    log: Vec<diaglog::LogEntry>,
}

/// What a parser hands over besides the nodes.
#[derive(Default)]
pub(crate) struct Store {
    pub pool: Pool,
    pub texts: Vec<TextPair>,
    pub attrs: Vec<Attr>,
    pub decls: Vec<NsDecl>,
}

impl Document {
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn from_parts(
        slots: Vec<Slot>,
        head: u32,
        root: u32,
        version: Box<str>,
        encoding: Option<Box<str>>,
        standalone: Option<bool>,
        doctype: Option<Doctype>,
        entities: Arc<FxHashMap<Box<str>, Box<str>>>,
        store: Store,
    ) -> Document {
        Document {
            slots,
            head,
            root,
            revision: 0,
            version,
            encoding,
            standalone,
            doctype,
            entities,
            ids: FxHashMap::default(),
            id_types: FxHashSet::default(),
            arena: handle::Arena::default(),
            pool: store.pool,
            texts: store.texts,
            text_free: Vec::new(),
            attrs: store.attrs,
            decls: store.decls,
            garbage: 0,
            log: Vec::new(),
        }
    }

    /// Parse like python-pptx's `oxml_parser` (`remove_blank_text=True, resolve_entities=False`).
    /// Common OOXML takes a single-pass fast path; anything it does not handle, and every
    /// input that is rejected, goes through the exact parser.
    pub fn parse(bytes: &[u8]) -> Result<Document> {
        match fast::parse(bytes) {
            Some(d) => Ok(d),
            None => parse::parse(bytes),
        }
    }

    /// Adds the warnings of this document's parse to the calling thread's error log, once: a
    /// parse may run on a worker or be discarded, so it is the consumer that publishes.
    pub fn publish_log(&mut self) {
        diaglog::record(std::mem::take(&mut self.log));
    }

    /// [`Document::parse`] of a part of a package, whose bytes the error keeps if they do not
    /// parse: nobody else holds them by the time the error is raised.
    pub fn parse_part(bytes: &[u8]) -> Result<Document> {
        Document::parse(bytes).map_err(|mut error| {
            if let Error::XmlSyntax { input, .. } = &mut error {
                *input = Some(bytes.into());
            }
            error
        })
    }

    /// Accept or reject `bytes` exactly as [`Document::parse`] would.
    pub fn check(bytes: &[u8]) -> Result<()> {
        Self::parse(bytes).map(|_| ())
    }

    /// The exact parser alone, for benchmarks and differential tests.
    #[doc(hidden)]
    pub fn parse_exact(bytes: &[u8]) -> Result<Document> {
        parse::parse(bytes)
    }

    /// The fast path alone: `None` where [`Document::parse`] falls back.
    #[doc(hidden)]
    pub fn parse_fast(bytes: &[u8]) -> Option<Document> {
        fast::parse(bytes)
    }

    #[cfg(test)]
    pub(crate) fn pool_len(&self) -> usize {
        self.pool.len()
    }

    /// Serialize like `etree.tostring(root, encoding="UTF-8", standalone=True)`.
    pub fn serialize(&self, out: &mut Vec<u8>) {
        write::serialize(self, out)
    }

    pub fn to_bytes(&self) -> Vec<u8> {
        let mut out = Vec::new();
        self.serialize(&mut out);
        out
    }

    pub fn revision(&self) -> u64 {
        self.revision
    }

    pub fn root(&self) -> NodeId {
        self.id(self.root)
    }

    /// Document-level nodes in order: prolog comments/PIs, the root, trailing comments/PIs.
    pub fn top_level(&self) -> impl Iterator<Item = NodeId> + '_ {
        let mut cur = self.head;
        std::iter::from_fn(move || {
            if cur == NIL {
                return None;
            }
            let id = self.id(cur);
            cur = self.slots[cur as usize].node.next;
            Some(id)
        })
    }

    pub fn xml_version(&self) -> &str {
        &self.version
    }

    pub fn declared_encoding(&self) -> Option<&str> {
        self.encoding.as_deref()
    }

    pub fn standalone(&self) -> Option<bool> {
        self.standalone
    }

    pub fn doctype(&self) -> Option<&Doctype> {
        self.doctype.as_ref()
    }

    pub fn kind(&self, n: NodeId) -> Result<NodeKind> {
        Ok(self.node(n)?.kind)
    }

    /// Element tag, PI target, or entity name.
    pub fn name(&self, n: NodeId) -> Result<QName> {
        Ok(self.node(n)?.name.clone())
    }

    pub fn prefix(&self, n: NodeId) -> Result<Option<Atom>> {
        Ok(self.node(n)?.prefix.clone())
    }

    pub fn attr(&self, n: NodeId, name: &QName) -> Result<Option<&str>> {
        let s = self.slot_of(n)?;
        Ok(self
            .attrs_of(s)
            .iter()
            .find(|a| a.name == *name)
            .map(|a| &*a.value))
    }

    pub fn attrs(&self, n: NodeId) -> Result<&[Attr]> {
        Ok(self.attrs_of(self.slot_of(n)?))
    }

    pub fn ns_decls(&self, n: NodeId) -> Result<&[NsDecl]> {
        Ok(self.decls_of(self.slot_of(n)?))
    }

    pub fn text(&self, n: NodeId) -> Result<Option<&str>> {
        Ok(self.text_of(self.slot_of(n)?))
    }

    pub fn tail(&self, n: NodeId) -> Result<Option<&str>> {
        Ok(self.tail_of(self.slot_of(n)?))
    }

    pub fn parent(&self, n: NodeId) -> Result<Option<NodeId>> {
        let p = self.node(n)?.parent;
        Ok((p != NIL).then(|| self.id(p)))
    }

    /// The live pin aliased by a constructor's retained old-tree parent, if still alive.
    pub fn constructor_parent_alias(&self, parent: NodeId) -> Option<PinGuard> {
        let alias = self.arena.constructor_aliases.0.get(&parent)?;
        alias.upgrade()
    }

    pub fn children(&self, n: NodeId) -> Result<Children<'_>> {
        Ok(Children {
            doc: self,
            cur: self.node(n)?.first,
        })
    }

    pub fn next_sibling(&self, n: NodeId) -> Result<Option<NodeId>> {
        let s = self.node(n)?.next;
        Ok((s != NIL).then(|| self.id(s)))
    }

    pub fn prev_sibling(&self, n: NodeId) -> Result<Option<NodeId>> {
        let s = self.node(n)?.prev;
        Ok((s != NIL).then(|| self.id(s)))
    }

    /// The parent is a document node: lxml's root-level siblings rule applies.
    pub fn is_document_level(&self, n: NodeId) -> Result<bool> {
        Ok(self.node(n)?.top)
    }

    /// lxml `len(element)`: element, comment, PI and entity children.
    pub fn child_count(&self, n: NodeId) -> Result<usize> {
        Ok(self.children(n)?.count())
    }

    /// lxml `parent.index(child)` for a direct child.
    pub fn index_of(&self, parent: NodeId, child: NodeId) -> Result<Option<usize>> {
        let p = self.slot_of(parent)?;
        let c = self.slot_of(child)?;
        if self.slots[c as usize].node.parent != p {
            return Ok(None);
        }
        let mut i = 0;
        let mut cur = self.slots[p as usize].node.first;
        while cur != c {
            i += 1;
            cur = self.slots[cur as usize].node.next;
        }
        Ok(Some(i))
    }

    /// lxml `element[index]` (`_findChild`): negative indices count from the end.
    pub fn child_at(&self, parent: NodeId, index: isize) -> Result<Option<NodeId>> {
        let p = self.slot_of(parent)?;
        Ok(self.find_child(p, index).map(|s| self.id(s)))
    }

    /// First child element named `q`, like lxml `find(clark)`.
    pub fn first_child_named(&self, parent: NodeId, q: &QName) -> Result<Option<NodeId>> {
        Ok(self.children(parent)?.find(|&c| {
            let n = &self.slots[c.slot as usize].node;
            n.kind == NodeKind::Element && n.name == *q
        }))
    }

    /// The bindings in scope at `n`, innermost declaration of each prefix first; `xmlns=""`
    /// hides an outer default namespace.
    pub fn nsmap_in_scope(&self, n: NodeId) -> Result<NsMap> {
        let mut map = NsMap::new();
        let mut seen: Vec<Option<Atom>> = Vec::new();
        let mut s = self.slot_of(n)?;
        loop {
            let cur = &self.slots[s as usize].node;
            for d in self.decls_of(s) {
                if !seen.contains(&d.prefix) {
                    seen.push(d.prefix.clone());
                    if let Some(ns) = Ns::new(d.uri.as_str()) {
                        map.insert(d.prefix.clone(), ns);
                    }
                }
            }
            if cur.parent == NIL {
                return Ok(map);
            }
            s = cur.parent;
        }
    }

    /// lxml `element.nsmap` items in order; `xmlns=""` shows as `(None, "")`, as in lxml.
    pub fn nsmap_lxml(&self, n: NodeId) -> Result<Vec<(Option<Atom>, Atom)>> {
        let mut out: Vec<(Option<Atom>, Atom)> = Vec::new();
        let mut seen: rustc_hash::FxHashSet<Option<Atom>> = rustc_hash::FxHashSet::default();
        let mut cur = self.slot_of(n)?;
        while cur != NIL {
            let node = &self.slots[cur as usize].node;
            if node.kind != NodeKind::Element {
                break;
            }
            for d in self.decls_of(cur) {
                if seen.insert(d.prefix.clone()) {
                    out.push((d.prefix.clone(), d.uri.clone()));
                }
            }
            cur = node.parent;
        }
        Ok(out)
    }

    pub(crate) fn find_child(&self, p: u32, index: isize) -> Option<u32> {
        let n = &self.slots[p as usize].node;
        let (mut cur, mut left, forward) = if index < 0 {
            (n.last, -(index + 1), false)
        } else {
            (n.first, index, true)
        };
        while cur != NIL {
            if left == 0 {
                return Some(cur);
            }
            left -= 1;
            let c = &self.slots[cur as usize].node;
            cur = if forward { c.next } else { c.prev };
        }
        None
    }

    fn id(&self, slot: u32) -> NodeId {
        let doc = self.arena.doc_tag();
        NodeId {
            slot,
            doc_low: doc as u32,
            generation: self.slots[slot as usize].generation,
            doc_high: (doc >> 32) as u16,
        }
    }

    fn node(&self, n: NodeId) -> Result<&Node> {
        self.slot_of(n).map(|s| &self.slots[s as usize].node)
    }

    pub(crate) fn slot_of(&self, n: NodeId) -> Result<u32> {
        if n.doc() != self.arena.doc_tag() {
            return Err(Error::Value("node belongs to another document".into()));
        }
        match self.slots.get(n.slot as usize) {
            Some(s) if s.generation == n.generation => Ok(n.slot),
            _ => Err(Error::Value("stale node".into())),
        }
    }
}

pub struct Children<'d> {
    doc: &'d Document,
    cur: u32,
}

impl Iterator for Children<'_> {
    type Item = NodeId;
    fn next(&mut self) -> Option<NodeId> {
        if self.cur == NIL {
            return None;
        }
        let id = self.doc.id(self.cur);
        self.cur = self.doc.slots[self.cur as usize].node.next;
        Some(id)
    }
}
