//! Tree mutation with lxml 6.1.3 / libxml2 2.14.6 semantics.
//!
//! Each move ports the lxml method that performs it: the node is relinked with its tail, then
//! `moveNodeToDocument` reconciles namespaces over the moved subtree (redundant declarations
//! are stripped, references to declarations left behind are rebound by URI or redeclared on
//! the moved node; see `reconcile.rs`). Ancestry, kind and argument checks run before either
//! tree changes. The one partial edit kept is lxml's own: `.text` and `.tail` drop the old
//! value before validating the new one. Where lxml would change the tree and then raise, or
//! corrupt it, the edit is refused up front instead (DIV-011 to DIV-014).

use rustc_hash::FxHashMap;

use super::ns::prefix_for_uri;
use super::{Atom, Attr, Document, NIL, Node, NodeId, NodeKind, NsDecl, QName, ids};
use crate::error::{Error, Result};

/// Where a moved node goes, named after the lxml method that puts it there.
#[derive(Clone, Copy, Debug)]
pub enum Place {
    /// `parent.append(node)`
    Append(NodeId),
    /// `parent.insert(index, node)`
    Insert(NodeId, isize),
    /// `target.addnext(node)`
    Next(NodeId),
    /// `target.addprevious(node)`
    Prev(NodeId),
    /// `parent[index] = node`
    SetChild(NodeId, isize),
}

/// A Python slice over an element's children.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Slice {
    pub start: Option<isize>,
    pub stop: Option<isize>,
    pub step: Option<isize>,
}

const IMMUTABLE: &str = "this element does not have children or attributes";
const CYCLE_CHILD: &str = "cannot append parent to itself";
const CYCLE_SIBLING: &str = "cannot add ancestor as sibling, please break cycle first";
const ROOT_SIBLINGS: &str =
    "Only processing instructions and comments can be siblings of the root element";
const NOT_CHILD: &str = "Element is not a child of this node.";
const BAD_STRING: &str =
    "All strings must be XML compatible: Unicode or ASCII, no NULL bytes or control characters";
const ENTITY_TEXT: &str = "attribute 'text' of 'lxml.etree._Entity' objects is not writable";

/// lxml `_utf8` validation of user strings.
pub(crate) fn check_str(s: &str) -> Result<()> {
    let bad = s.chars().any(|c| {
        matches!(c, '\u{0}'..='\u{8}' | '\u{b}' | '\u{c}' | '\u{e}'..='\u{1f}' | '\u{fffe}' | '\u{ffff}')
    });
    if bad {
        Err(Error::Value(BAD_STRING.into()))
    } else {
        Ok(())
    }
}

impl Document {
    fn new_node(kind: NodeKind, name: QName, vdoc: u32) -> Node {
        Node {
            kind,
            name,
            vdoc,
            ..Node::vacant()
        }
    }

    /// `OxmlElement(nsptag)` when `q`'s namespace has an upstream prefix (declared on the
    /// element), lxml `Element(clark)` otherwise. The node is document-level and detached.
    pub fn create(&mut self, q: QName) -> NodeId {
        let vdoc = self.new_vdoc();
        let mut node = Self::new_node(NodeKind::Element, q.clone(), vdoc);
        node.top = true;
        let known = q
            .ns()
            .and_then(|ns| prefix_for_uri(ns.uri()).map(|p| (ns, p)));
        let decl = known.as_ref().map(|(ns, p)| NsDecl {
            prefix: Some(Atom::new(p)),
            uri: ns.atom(),
        });
        node.prefix = decl.as_ref().and_then(|d| d.prefix.clone());
        let s = self.alloc(node);
        if let Some(d) = decl {
            self.push_decl(s, d);
        }
        if let (Some(ns), None) = (q.ns(), known) {
            let p = self.find_or_build(s, ns.atom(), None, false, vdoc);
            self.slots[s as usize].node.prefix = p;
        }
        self.note_detached(s);
        self.revision += 1;
        self.id(s)
    }

    /// lxml `makeelement(clark, nsmap=...)`: each mapping is declared unless already in scope
    /// on the new node, in the mapping's order.
    pub fn create_with_nsmap(
        &mut self,
        q: QName,
        nsmap: &[(Option<&str>, &str)],
    ) -> Result<NodeId> {
        for (p, u) in nsmap {
            check_ns_entry(*p, u)?;
        }
        Ok(self.create_with_valid_nsmap(q, nsmap))
    }

    /// [`Document::create_with_nsmap`] for entries the caller knows pass [`check_ns_entry`]: the
    /// namespace table the package ships, whose URIs and prefixes are fixed.
    pub fn create_with_valid_nsmap(&mut self, q: QName, nsmap: &[(Option<&str>, &str)]) -> NodeId {
        let vdoc = self.new_vdoc();
        let mut node = Self::new_node(NodeKind::Element, q.clone(), vdoc);
        node.top = true;
        let s = self.alloc(node);
        let mut pending = q.ns();
        for &(p, u) in nsmap {
            let p = p.map(Atom::new);
            let uri = Atom::new(u);
            let have = self
                .search_ns(s, p.clone())
                .map(|(o, pp)| self.decl_uri(o, pp));
            if have != Some(Some(uri.clone())) {
                self.push_decl(
                    s,
                    NsDecl {
                        prefix: p.clone(),
                        uri: uri.clone(),
                    },
                );
            }
            if pending.as_ref().is_some_and(|ns| ns.atom() == uri) {
                self.slots[s as usize].node.prefix = p;
                pending = None;
            }
        }
        if let Some(ns) = pending {
            let p = self.find_or_build(s, ns.atom(), None, false, vdoc);
            self.slots[s as usize].node.prefix = p;
        }
        self.note_detached(s);
        self.revision += 1;
        self.id(s)
    }

    /// Make the detached document-level element `n` the document's root and the old root a
    /// detached document-level element in its place; ids and pins stay valid. This is how a
    /// parsed root is made movable (`n` a fresh placeholder) and how an element built with
    /// `create` becomes the tree of a part.
    pub fn swap_root(&mut self, n: NodeId) -> Result<NodeId> {
        let s = self.slot_of(n)?;
        let node = &self.slots[s as usize].node;
        if node.kind != NodeKind::Element
            || !node.top
            || node.parent != NIL
            || node.prev != NIL
            || node.next != NIL
        {
            return Err(Error::Value(
                "only a detached element can become a document's root".into(),
            ));
        }
        let old = self.root;
        if s == old {
            return Ok(self.id(old));
        }
        let (prev, next) = {
            let o = &self.slots[old as usize].node;
            (o.prev, o.next)
        };
        {
            let m = &mut self.slots[s as usize].node;
            m.prev = prev;
            m.next = next;
        }
        if prev != NIL {
            self.slots[prev as usize].node.next = s;
        }
        if next != NIL {
            self.slots[next as usize].node.prev = s;
        }
        if self.head == old {
            self.head = s;
        }
        {
            let o = &mut self.slots[old as usize].node;
            o.prev = NIL;
            o.next = NIL;
        }
        self.root = s;
        self.note_detached(old);
        self.revision += 1;
        Ok(self.id(old))
    }

    /// lxml `Comment(text)`.
    pub fn create_comment(&mut self, text: Option<&str>) -> Result<NodeId> {
        let text = text.unwrap_or("");
        check_str(text)?;
        if text.contains("--") || text.ends_with('-') {
            return Err(Error::Value(
                "Comment may not contain '--' or end with '-'".into(),
            ));
        }
        let vdoc = self.new_vdoc();
        let mut node = Self::new_node(NodeKind::Comment, QName::new(None, Atom::COMMENT), vdoc);
        node.top = true;
        let s = self.alloc(node);
        self.set_text_of(s, Some(text.into()));
        self.note_detached(s);
        self.revision += 1;
        Ok(self.id(s))
    }

    /// lxml `element.set(clark, value)`.
    pub fn set_attr(&mut self, n: NodeId, q: QName, value: &str) -> Result<()> {
        let s = self.slot_of(n)?;
        self.check_container(s)?;
        check_str(value)?;
        let prefix = match q.ns() {
            None => None,
            Some(ns) => {
                let vdoc = self.slots[s as usize].node.vdoc;
                self.find_or_build(s, ns.atom(), None, true, vdoc)
            }
        };
        let old_id: Option<Box<str>> = if ids::is_xml_id(&q) {
            self.attrs_of(s)
                .iter()
                .find(|a| a.name == q)
                .map(|a| a.value.as_str().into())
        } else {
            None
        };
        match self.attrs_of_mut(s).iter_mut().find(|a| a.name == q) {
            Some(a) => {
                a.value = value.into();
                a.raw = None;
                a.prefix = prefix;
            }
            None => self.push_attr(
                s,
                Attr {
                    name: q.clone(),
                    prefix,
                    value: value.into(),
                    raw: None,
                },
            ),
        }
        if ids::is_xml_id(&q) {
            match old_id {
                Some(old) => self.id_changed(s, &old, value),
                None => self.id_created(s, value),
            }
        }
        self.revision += 1;
        Ok(())
    }

    /// Store the lexical form of a QName value, declaring its prefix before the attribute's.
    pub fn set_qname_attr(&mut self, n: NodeId, key: QName, value: QName) -> Result<()> {
        let Some(ns) = value.ns() else {
            return self.set_attr(n, key, value.local().as_str());
        };
        let s = self.slot_of(n)?;
        self.check_container(s)?;
        let vdoc = self.slots[s as usize].node.vdoc;
        let prefix = self.find_or_build(s, ns.atom(), None, true, vdoc);
        let lexical = match prefix {
            Some(p) => format!("{}:{}", p.as_str(), value.local().as_str()),
            None => value.local().as_str().to_owned(),
        };
        self.set_attr(n, key, &lexical)
    }

    /// Remove an attribute; `false` when it was absent (nothing changes then).
    pub fn remove_attr(&mut self, n: NodeId, q: &QName) -> Result<bool> {
        let s = self.slot_of(n)?;
        let Some(i) = self.attrs_of(s).iter().position(|a| a.name == *q) else {
            return Ok(false);
        };
        let removed_id: Option<Box<str>> =
            ids::is_xml_id(q).then(|| self.attrs_of(s)[i].value.as_str().into());
        self.remove_attr_at(s, i);
        if let Some(v) = removed_id {
            self.id_removed(s, &v);
        }
        self.revision += 1;
        Ok(true)
    }

    /// lxml `.text = value`; comment and PI content for those kinds. An element's old text is
    /// dropped before the new value is checked, so a rejected value leaves no text, as in lxml.
    pub fn set_text(&mut self, n: NodeId, value: Option<&str>) -> Result<()> {
        let s = self.slot_of(n)?;
        match self.slots[s as usize].node.kind {
            NodeKind::Entity => return Err(Error::Attribute(ENTITY_TEXT.into())),
            NodeKind::Element => {
                if self.has_text(s) {
                    self.set_text_of(s, None);
                    self.revision += 1;
                }
            }
            NodeKind::Comment | NodeKind::Pi => {}
        }
        if let Some(v) = value {
            check_str(v)?;
        }
        self.set_text_of(s, value.map(Into::into));
        self.revision += 1;
        Ok(())
    }

    /// lxml `element.tag = value`: the name is validated before anything changes; the element
    /// then takes the prefix of a declaration of the namespace in scope, or a new declaration on
    /// itself (`_Document._setNodeNs`). Declarations the old name used stay where they are.
    pub fn rename(&mut self, n: NodeId, tag: &str) -> Result<()> {
        let s = self.slot_of(n)?;
        let kind = match self.slots[s as usize].node.kind {
            NodeKind::Element => None,
            NodeKind::Comment => Some("_Comment"),
            NodeKind::Pi => Some("_ProcessingInstruction"),
            NodeKind::Entity => Some("_Entity"),
        };
        if let Some(class) = kind {
            return Err(Error::Attribute(format!(
                "attribute 'tag' of 'lxml.etree.{class}' objects is not writable"
            )));
        }
        check_str(tag)?;
        let q = QName::try_from_clark(tag)?;
        let vdoc = self.slots[s as usize].node.vdoc;
        let prefix = match q.ns() {
            Some(ns) => self.find_or_build(s, ns.atom(), None, false, vdoc),
            None => None,
        };
        self.slots[s as usize].node.name = q;
        self.slots[s as usize].node.prefix = prefix;
        self.revision += 1;
        self.refresh_pin_class(n);
        Ok(())
    }

    /// lxml `.tail = value`; like `.text`, the old tail is gone even if the value is rejected.
    pub fn set_tail(&mut self, n: NodeId, value: Option<&str>) -> Result<()> {
        let s = self.slot_of(n)?;
        if self.has_tail(s) {
            self.set_tail_of(s, None);
            self.revision += 1;
        }
        if let Some(v) = value {
            check_str(v)?;
        }
        self.set_tail_of(s, value.map(Into::into));
        self.revision += 1;
        Ok(())
    }

    /// lxml `parent.append(child)`.
    pub fn append(&mut self, parent: NodeId, child: NodeId) -> Result<()> {
        let p = self.slot_of(parent)?;
        let c = self.slot_of(child)?;
        self.check_container(p)?;
        self.append_slot(p, c)?;
        self.revision += 1;
        Ok(())
    }

    /// lxml `parent.insert(index, child)`: an index past either end appends.
    pub fn insert(&mut self, parent: NodeId, index: isize, child: NodeId) -> Result<()> {
        let p = self.slot_of(parent)?;
        let c = self.slot_of(child)?;
        self.check_container(p)?;
        match self.find_child(p, index) {
            None => self.append_slot(p, c)?,
            Some(t) => {
                if self.is_ancestor_or_self(c, p) {
                    return Err(Error::Value(CYCLE_CHILD.into()));
                }
                let old = self.slots[c as usize].node.parent;
                self.move_before(t, c);
                let vdoc = self.slots[p as usize].node.vdoc;
                self.reconcile(c, vdoc, old);
            }
        }
        self.revision += 1;
        Ok(())
    }

    /// lxml `target.addnext(node)`.
    pub fn add_next(&mut self, target: NodeId, node: NodeId) -> Result<()> {
        self.add_sibling(target, node, true)
    }

    /// lxml `target.addprevious(node)`.
    pub fn add_prev(&mut self, target: NodeId, node: NodeId) -> Result<()> {
        self.add_sibling(target, node, false)
    }

    fn add_sibling(&mut self, target: NodeId, node: NodeId, after: bool) -> Result<()> {
        let t = self.slot_of(target)?;
        let s = self.slot_of(node)?;
        if self.slots[t as usize].node.top {
            if !matches!(
                self.slots[s as usize].node.kind,
                NodeKind::Comment | NodeKind::Pi
            ) {
                return Err(Error::Type(ROOT_SIBLINGS.into()));
            }
            self.set_tail_of(s, None);
        } else if self.is_ancestor_or_self(s, t) && s != t {
            return Err(Error::Value(CYCLE_SIBLING.into()));
        }
        self.revision += 1;
        if s == t {
            return Ok(());
        }
        let old = self.slots[s as usize].node.parent;
        if after {
            match self.slots[t as usize].node.next {
                NIL => self.move_after(t, s),
                next => self.move_before(next, s),
            }
        } else {
            self.move_before(t, s);
        }
        let vdoc = self.slots[t as usize].node.vdoc;
        self.reconcile(s, vdoc, old);
        Ok(())
    }

    /// lxml `node.getparent().remove(node)`: the node keeps its tail and becomes a detached
    /// component, valid until reclaimed (see [`Document::pin`]).
    pub fn remove(&mut self, n: NodeId) -> Result<()> {
        let s = self.slot_of(n)?;
        if self.slots[s as usize].node.parent == NIL {
            return Err(Error::Value(NOT_CHILD.into()));
        }
        let old = self.slots[s as usize].node.parent;
        self.unlink(s);
        self.note_detached(s);
        let vdoc = self.slots[s as usize].node.vdoc;
        self.reconcile(s, vdoc, old);
        self.revision += 1;
        Ok(())
    }

    /// lxml `parent.replace(old, new)`.
    pub fn replace(&mut self, parent: NodeId, old: NodeId, new: NodeId) -> Result<()> {
        let p = self.slot_of(parent)?;
        let o = self.slot_of(old)?;
        let c = self.slot_of(new)?;
        if self.slots[o as usize].node.parent != p {
            return Err(Error::Value(NOT_CHILD.into()));
        }
        if self.is_ancestor_or_self(c, p) {
            return Err(Error::Value(CYCLE_CHILD.into()));
        }
        let old = self.slots[c as usize].node.parent;
        if o != c {
            self.move_before(o, c);
            self.unlink(o);
            self.note_detached(o);
        }
        let vdoc = self.slots[p as usize].node.vdoc;
        self.reconcile(c, vdoc, old);
        let vdoc = self.slots[o as usize].node.vdoc;
        self.reconcile(o, vdoc, p);
        self.revision += 1;
        Ok(())
    }

    /// lxml `parent[index] = child`: the replaced node loses its tail; the new one keeps its own.
    pub fn set_child(&mut self, parent: NodeId, index: isize, child: NodeId) -> Result<()> {
        let p = self.slot_of(parent)?;
        let c = self.slot_of(child)?;
        self.check_container(p)?;
        let o = self
            .find_child(p, index)
            .ok_or_else(|| Error::Index("list index out of range".into()))?;
        // DIV-012: lxml links the cycle and corrupts the tree.
        if self.is_ancestor_or_self(c, p) {
            return Err(Error::Value(CYCLE_CHILD.into()));
        }
        self.set_tail_of(o, None);
        if o != c {
            let old = self.slots[c as usize].node.parent;
            self.move_before(o, c);
            self.unlink(o);
            self.note_detached(o);
            let vdoc = self.slots[p as usize].node.vdoc;
            self.reconcile(c, vdoc, old);
            self.reconcile_detached(o, p);
        }
        self.revision += 1;
        Ok(())
    }

    /// lxml `del parent[index]`.
    pub fn delete_child(&mut self, parent: NodeId, index: isize) -> Result<()> {
        let p = self.slot_of(parent)?;
        let o = self
            .find_child(p, index)
            .ok_or_else(|| Error::Index(format!("index out of range: {index}")))?;
        self.remove_slot(o);
        self.revision += 1;
        Ok(())
    }

    /// lxml `element.clear(keep_tail)`.
    pub fn clear(&mut self, n: NodeId, keep_tail: bool) -> Result<()> {
        let s = self.slot_of(n)?;
        if self.slots[s as usize].node.kind == NodeKind::Element {
            self.set_text_of(s, None);
        }
        if !keep_tail {
            self.set_tail_of(s, None);
        }
        let dropped: Vec<Box<str>> = self
            .attrs_of(s)
            .iter()
            .filter(|a| ids::is_xml_id(&a.name))
            .map(|a| a.value.as_str().into())
            .collect();
        self.clear_attrs(s);
        for v in dropped {
            self.id_removed(s, &v);
        }
        while self.slots[s as usize].node.first != NIL {
            let c = self.slots[s as usize].node.first;
            self.remove_slot(c);
        }
        self.revision += 1;
        Ok(())
    }

    /// Reset an element for a direct Python element-class constructor, preserving its node id.
    /// The namespace map is validated before the old contents are changed.
    pub fn reset_for_constructor(
        &mut self,
        n: NodeId,
        name: QName,
        nsmap: &[(Option<&str>, &str)],
        parent_pin: &super::PinGuard,
    ) -> Result<()> {
        let slot = self.slot_of(n)?;
        let template = self.create_with_nsmap(name.clone(), nsmap)?;
        let template_slot = self.slot_of(template)?;
        let prefix = self.slots[template_slot as usize].node.prefix.clone();
        let decls = self.take_decls(template_slot);
        let old = self.slots[slot as usize].node.clone();
        let typed_unregistered = self.id_typed_unregistered(slot);
        let old_ids: Vec<String> = self
            .attrs_of(slot)
            .iter()
            .filter(|attr| ids::is_xml_id(&attr.name))
            .map(|attr| attr.value.as_str().to_owned())
            .collect();
        let shell = if old.first != NIL {
            let mut shell = Self::new_node(NodeKind::Element, old.name, old.vdoc);
            // A retained old tree is not another document root: only pins in that old
            // component should keep it alive after the current parent is reinitialized.
            shell.prefix = old.prefix;
            shell.first = old.first;
            shell.last = old.last;
            let shell_slot = self.alloc(shell);
            self.copy_store(slot, shell_slot);
            let mut child = old.first;
            while child != NIL {
                self.slots[child as usize].node.parent = shell_slot;
                child = self.slots[child as usize].node.next;
            }
            self.slots[slot as usize].node.first = NIL;
            self.slots[slot as usize].node.last = NIL;
            self.note_detached(shell_slot);
            let shell_id = self.id(shell_slot);
            let _ = self
                .arena
                .constructor_aliases
                .0
                .insert(shell_id, parent_pin.downgrade());
            Some(shell_slot)
        } else {
            None
        };
        self.clear(n, false)?;
        if let Some(shell) = shell {
            if typed_unregistered {
                self.id_mark_typed(shell);
            } else {
                for value in old_ids {
                    self.id_created(shell, &value);
                }
            }
        }
        drop(self.take_decls(slot));
        self.slots[slot as usize].node.name = name;
        self.slots[slot as usize].node.prefix = prefix;
        for decl in decls {
            self.push_decl(slot, decl);
        }
        self.refresh_pin_class(n);
        Ok(())
    }

    /// Upstream `insert_element_before(child, *successors)`: before the first child matching
    /// the earliest-listed successor tag, else appended.
    pub fn insert_in_sequence(
        &mut self,
        parent: NodeId,
        child: NodeId,
        successors: &[QName],
    ) -> Result<()> {
        self.slot_of(child)?;
        for q in successors {
            if let Some(succ) = self.first_child_named(parent, q)? {
                return self.add_prev(succ, child);
            }
        }
        self.append(parent, child)
    }

    /// Upstream `get_or_add_x()`: the first child named `q`, or a new one put in sequence.
    pub fn get_or_add(&mut self, parent: NodeId, q: QName, successors: &[QName]) -> Result<NodeId> {
        if let Some(c) = self.first_child_named(parent, &q)? {
            return Ok(c);
        }
        self.check_child_container(parent)?;
        let c = self.create(q);
        self.insert_in_sequence(parent, c, successors)?;
        Ok(c)
    }

    /// `copy.deepcopy(node)` with its tail: fresh ids in this arena, a new lxml document,
    /// namespaces used from outside declared on the copy.
    pub fn deep_copy(&mut self, n: NodeId) -> Result<NodeId> {
        let s = self.slot_of(n)?;
        let vdoc = self.new_vdoc();
        let mut map: Vec<(u32, u32)> = Vec::new();
        let mut stack = vec![(s, NIL)];
        while let Some((o, parent)) = stack.pop() {
            let src = &self.slots[o as usize].node;
            let mut node = Node {
                kind: src.kind,
                name: src.name.clone(),
                prefix: src.prefix.clone(),
                vdoc,
                ..Node::vacant()
            };
            node.top = parent == NIL;
            let mut kids = Vec::new();
            let mut c = src.first;
            while c != NIL {
                kids.push(c);
                c = self.slots[c as usize].node.next;
            }
            let new = self.alloc(node);
            self.copy_store(o, new);
            if parent != NIL {
                self.link_last_child(parent, new);
            }
            map.push((o, new));
            stack.extend(kids.into_iter().rev().map(|k| (k, new)));
        }
        let root = map[0].1;
        for &(o, c) in &map {
            if self.slots[c as usize].node.kind == NodeKind::Element {
                self.copy_fix_ns(o, c, root);
            }
        }
        for &(_, c) in &map {
            let ids: Vec<Box<str>> = self
                .attrs_of(c)
                .iter()
                .filter(|a| ids::is_xml_id(&a.name))
                .map(|a| a.value.as_str().into())
                .collect();
            for v in ids {
                self.id_copied(c, &v, root);
            }
        }
        self.note_detached(root);
        self.revision += 1;
        Ok(self.id(root))
    }

    /// lxml `parent[slice]`.
    pub fn slice_children(&self, parent: NodeId, slice: Slice) -> Result<Vec<NodeId>> {
        let kids: Vec<NodeId> = self.children(parent)?.collect();
        if kids.is_empty() {
            return Ok(kids);
        }
        let (start, _, step, len) = slice.indices(kids.len())?;
        Ok((0..len as isize)
            .map(|i| kids[(start + i * step) as usize])
            .collect())
    }

    /// lxml `del parent[slice]`.
    pub fn delete_slice(&mut self, parent: NodeId, slice: Slice) -> Result<()> {
        let p = self.slot_of(parent)?;
        let (node, step, len) = self.find_child_slice(p, slice)?;
        if let Some(mut cur) = node {
            let forward = step > 0;
            let step = step.unsigned_abs();
            let mut next = Some(cur);
            let mut c = 0;
            loop {
                if c >= len {
                    break;
                }
                for _ in 0..step {
                    next = next.and_then(|x| self.step_sibling(x, forward));
                    if next.is_none() {
                        break;
                    }
                }
                self.remove_slot(cur);
                c += 1;
                match next {
                    Some(x) => cur = x,
                    None => break,
                }
            }
        }
        self.revision += 1;
        Ok(())
    }

    /// lxml `parent[slice] = elements` (`_replaceSlice`), including its partial state when an
    /// element turns out to be an ancestor midway.
    pub fn replace_slice(
        &mut self,
        parent: NodeId,
        slice: Slice,
        elements: &[NodeId],
    ) -> Result<()> {
        self.replace_slice_partial(parent, slice, elements, elements.len())
    }

    /// Apply the valid prefix of a replacement after its total length has been validated.
    #[doc(hidden)]
    pub fn replace_slice_partial(
        &mut self,
        parent: NodeId,
        slice: Slice,
        elements: &[NodeId],
        count: usize,
    ) -> Result<()> {
        let p = self.slot_of(parent)?;
        self.check_container(p)?;
        let els = elements
            .iter()
            .map(|&e| self.slot_of(e))
            .collect::<Result<Vec<u32>>>()?;
        let (node, step, slicelength) = self.check_slice_assignment(p, slice, count)?;
        let ltr = step > 0;
        let step = step.unsigned_abs();
        // lxml finds an ancestor only when it reaches it: the append path has already removed
        // the slice (DIV-011), the insertion path links a cycle.
        if els.iter().any(|&e| self.is_ancestor_or_self(e, p)) {
            return Err(Error::Value(CYCLE_CHILD.into()));
        }
        let result = self.replace_slice_inner(p, node, slicelength, step, ltr, &els);
        self.revision += 1;
        result
    }

    /// The errors `parent[slice] = <count items>` raises before it touches the tree, for a caller
    /// that must know them before it takes the items from their owners.
    pub fn check_slice_assign(&self, parent: NodeId, slice: Slice, count: usize) -> Result<()> {
        let p = self.slot_of(parent)?;
        self.check_container(p)?;
        self.check_slice_assignment(p, slice, count).map(drop)
    }

    fn check_slice_assignment(
        &self,
        p: u32,
        slice: Slice,
        count: usize,
    ) -> Result<(Option<u32>, isize, usize)> {
        let (node, step, slicelength) = self.find_child_slice(p, slice)?;
        if step == 0 {
            return Err(Error::Value("slice step cannot be zero".into()));
        }
        if step != 1 && count != slicelength {
            return Err(Error::Value(format!(
                "attempt to assign sequence of size {count} to extended slice of size {slicelength}"
            )));
        }
        Ok((node, step, slicelength))
    }

    fn replace_slice_inner(
        &mut self,
        p: u32,
        node: Option<u32>,
        mut slicelength: usize,
        mut step: usize,
        ltr: bool,
        els: &[u32],
    ) -> Result<()> {
        let Some(start) = node else {
            for &e in els {
                if ltr {
                    self.append_slot(p, e)?;
                } else {
                    self.prepend_slot(p, e)?;
                }
            }
            return Ok(());
        };
        let orig_neighbour = self.step_sibling(start, !ltr);
        let mut cur = Some(start);
        let mut next = cur;
        let mut c = 0;
        while let Some(x) = cur {
            if c >= slicelength {
                break;
            }
            for _ in 0..step {
                next = next.and_then(|n| self.step_sibling(n, ltr));
                if next.is_none() {
                    break;
                }
            }
            self.remove_slot(x);
            c += 1;
            cur = next;
        }
        let mut it = els.iter().copied();
        let mut at: Option<u32> = cur;
        if ltr {
            at = match orig_neighbour {
                Some(nb) => self.step_sibling(nb, true),
                None => self.slots[p as usize].node.first.into_opt(),
            };
        } else if orig_neighbour.is_none() {
            if let Some(e) = it.next() {
                self.append_slot(p, e)?;
                at = Some(e);
                if slicelength > 0 {
                    slicelength -= 1;
                    for _ in 1..step {
                        at = at.and_then(|n| self.step_sibling(n, false));
                        if at.is_none() {
                            break;
                        }
                    }
                }
            }
        } else {
            at = orig_neighbour;
        }
        if ltr {
            step -= 1;
        }
        if let Some(mut at_node) = at {
            let mut exhausted = true;
            for e in it.by_ref() {
                let old = self.slots[e as usize].node.parent;
                self.move_before(at_node, e);
                let vdoc = self.slots[p as usize].node.vdoc;
                self.reconcile(e, vdoc, old);
                if slicelength > 0 {
                    slicelength -= 1;
                    let mut nx = Some(at_node);
                    for _ in 0..step {
                        nx = nx.and_then(|n| self.step_sibling(n, ltr));
                        if nx.is_none() {
                            break;
                        }
                    }
                    match nx {
                        Some(n) => at_node = n,
                        None => {
                            exhausted = false;
                            break;
                        }
                    }
                }
            }
            if exhausted {
                return Ok(());
            }
        }
        for e in it {
            if ltr {
                self.append_slot(p, e)?;
            } else {
                self.prepend_slot(p, e)?;
            }
        }
        Ok(())
    }

    /// lxml `etree.tostring(node, encoding="unicode")`: with tail, and a nested element
    /// carries the declarations of its ancestors.
    pub fn serialize_node(&self, n: NodeId, out: &mut Vec<u8>) -> Result<()> {
        let s = self.slot_of(n)?;
        super::write::write_node(self, s, out);
        Ok(())
    }

    /// `etree.tostring(node, encoding="unicode", pretty_print=True)`.
    pub fn serialize_node_pretty(&self, n: NodeId, out: &mut Vec<u8>) -> Result<()> {
        let s = self.slot_of(n)?;
        super::write::write_node_pretty(self, s, out);
        Ok(())
    }

    pub(crate) fn check_child_container(&self, parent: NodeId) -> Result<()> {
        self.check_container(self.slot_of(parent)?)
    }

    fn check_container(&self, s: u32) -> Result<()> {
        if self.slots[s as usize].node.kind == NodeKind::Element {
            Ok(())
        } else {
            Err(Error::Type(IMMUTABLE.into()))
        }
    }

    fn is_ancestor_or_self(&self, a: u32, mut n: u32) -> bool {
        while n != NIL {
            if n == a {
                return true;
            }
            n = self.slots[n as usize].node.parent;
        }
        false
    }

    fn step_sibling(&self, s: u32, forward: bool) -> Option<u32> {
        let n = &self.slots[s as usize].node;
        if forward { n.next } else { n.prev }.into_opt()
    }

    /// lxml `_appendChild`.
    fn append_slot(&mut self, p: u32, c: u32) -> Result<()> {
        if self.is_ancestor_or_self(c, p) {
            return Err(Error::Value(CYCLE_CHILD.into()));
        }
        let old = self.slots[c as usize].node.parent;
        if self.slots[p as usize].node.last != c {
            self.unlink(c);
            self.link_last_child(p, c);
        }
        let vdoc = self.slots[p as usize].node.vdoc;
        self.id_relinked(c, self.slots[c as usize].node.vdoc);
        self.reconcile(c, vdoc, old);
        Ok(())
    }

    /// lxml `_prependChild`.
    fn prepend_slot(&mut self, p: u32, c: u32) -> Result<()> {
        if self.is_ancestor_or_self(c, p) {
            return Err(Error::Value(CYCLE_CHILD.into()));
        }
        let old = self.slots[c as usize].node.parent;
        match self.slots[p as usize].node.first {
            NIL => {
                self.unlink(c);
                self.link_last_child(p, c);
            }
            first => self.move_before(first, c),
        }
        let vdoc = self.slots[p as usize].node.vdoc;
        self.id_relinked(c, self.slots[c as usize].node.vdoc);
        self.reconcile(c, vdoc, old);
        Ok(())
    }

    /// lxml `_removeNode`.
    fn remove_slot(&mut self, s: u32) {
        let old = self.slots[s as usize].node.parent;
        self.unlink(s);
        self.note_detached(s);
        self.reconcile_detached(s, old);
    }

    /// lxml reconciles a detached subtree only when a proxy refers into it (otherwise it frees
    /// it), so without a pin the reconciliation must not use up `nsN` prefixes.
    fn reconcile_detached(&mut self, s: u32, old_parent: u32) {
        let vdoc = self.slots[s as usize].node.vdoc;
        if self.subtree_pinned(s) {
            self.reconcile(s, vdoc, old_parent);
        } else {
            let counter = self.ns_counter(vdoc);
            self.reconcile(s, vdoc, old_parent);
            self.restore_ns_counter(vdoc, counter);
        }
    }

    /// `_findChildSlice`: the first node of the slice (found as lxml finds it), step, length.
    fn find_child_slice(&self, p: u32, slice: Slice) -> Result<(Option<u32>, isize, usize)> {
        let count = self.child_count(self.id(p))?;
        if count == 0 {
            return Ok((None, slice.step.unwrap_or(1), 0));
        }
        let (start, _, step, len) = slice.indices(count)?;
        let count = count as isize;
        let node = if start > count / 2 {
            let back = count - start - 1;
            if back < 0 {
                None
            } else {
                self.find_child(p, -back - 1)
            }
        } else {
            self.find_child(p, start)
        };
        Ok((node, step, len))
    }

    pub(super) fn unlink(&mut self, s: u32) {
        let (parent, prev, next) = {
            let n = &self.slots[s as usize].node;
            (n.parent, n.prev, n.next)
        };
        if parent != NIL {
            let p = &mut self.slots[parent as usize].node;
            if p.first == s {
                p.first = next;
            }
            if p.last == s {
                p.last = prev;
            }
        } else if prev == NIL && next != NIL {
            self.note_detached(next);
        }
        if prev != NIL {
            self.slots[prev as usize].node.next = next;
        }
        if next != NIL {
            self.slots[next as usize].node.prev = prev;
        }
        if self.head == s {
            self.head = next;
        }
        let n = &mut self.slots[s as usize].node;
        n.parent = NIL;
        n.prev = NIL;
        n.next = NIL;
        n.top = false;
    }

    pub(super) fn link_last_child(&mut self, p: u32, s: u32) {
        let last = self.slots[p as usize].node.last;
        {
            let n = &mut self.slots[s as usize].node;
            n.parent = p;
            n.prev = last;
            n.next = NIL;
            n.top = false;
        }
        if last == NIL {
            self.slots[p as usize].node.first = s;
        } else {
            self.slots[last as usize].node.next = s;
        }
        self.slots[p as usize].node.last = s;
    }

    fn link_before(&mut self, t: u32, s: u32) {
        let (parent, prev, top) = {
            let n = &self.slots[t as usize].node;
            (n.parent, n.prev, n.top)
        };
        {
            let n = &mut self.slots[s as usize].node;
            n.parent = parent;
            n.prev = prev;
            n.next = t;
            n.top = top;
        }
        self.slots[t as usize].node.prev = s;
        if prev != NIL {
            self.slots[prev as usize].node.next = s;
        } else if parent != NIL {
            self.slots[parent as usize].node.first = s;
        }
        if self.head == t {
            self.head = s;
        }
    }

    fn link_after(&mut self, t: u32, s: u32) {
        let (parent, next, top) = {
            let n = &self.slots[t as usize].node;
            (n.parent, n.next, n.top)
        };
        {
            let n = &mut self.slots[s as usize].node;
            n.parent = parent;
            n.prev = t;
            n.next = next;
            n.top = top;
        }
        self.slots[t as usize].node.next = s;
        if next != NIL {
            self.slots[next as usize].node.prev = s;
        } else if parent != NIL {
            self.slots[parent as usize].node.last = s;
        }
    }

    /// `xmlAddPrevSibling(t, s)`: nothing happens when `s` already sits there.
    fn move_before(&mut self, t: u32, s: u32) {
        if s == t || self.slots[t as usize].node.prev == s {
            return;
        }
        self.unlink(s);
        self.link_before(t, s);
    }

    fn move_after(&mut self, t: u32, s: u32) {
        if s == t || self.slots[t as usize].node.next == s {
            return;
        }
        self.unlink(s);
        self.link_after(t, s);
    }
}

trait IntoOpt {
    fn into_opt(self) -> Option<u32>;
}

impl IntoOpt for u32 {
    fn into_opt(self) -> Option<u32> {
        (self != NIL).then_some(self)
    }
}

impl Slice {
    /// `PySlice_GetIndicesEx`: (start, stop, step, length) over `len` items.
    pub fn indices(&self, len: usize) -> Result<(isize, isize, isize, usize)> {
        let step = self.step.unwrap_or(1);
        if step == 0 {
            return Err(Error::Value("slice step cannot be zero".into()));
        }
        let step = step.max(-isize::MAX);
        let len = len as i128;
        let adjust = |v: Option<isize>, default: i128| -> i128 {
            let mut v = v.map_or(default, |v| v as i128);
            if v < 0 {
                v += len;
                if v < 0 {
                    v = if step < 0 { -1 } else { 0 };
                }
            } else if v >= len {
                v = if step < 0 { len - 1 } else { len };
            }
            v
        };
        let (start, stop) = if step < 0 {
            (adjust(self.start, len - 1), adjust(self.stop, -len - 1))
        } else {
            (adjust(self.start, 0), adjust(self.stop, len))
        };
        let step_w = step as i128;
        let n = if step < 0 {
            if stop < start {
                (start - stop - 1) / (-step_w) + 1
            } else {
                0
            }
        } else if start < stop {
            (stop - start - 1) / step_w + 1
        } else {
            0
        };
        Ok((start as isize, stop as isize, step, n as usize))
    }
}

/// Move `n`'s subtree from `src` into `dst` as a detached node; lxml has no direct equivalent,
/// so this is `remove` followed by adoption, with namespaces made self-contained.
pub fn adopt(
    dst: &mut Document,
    src: &mut Document,
    n: NodeId,
    relocate: &mut dyn FnMut(NodeId, NodeId),
) -> Result<NodeId> {
    let s = src.slot_of(n)?;
    check_movable(src, s)?;
    let new = transfer(dst, src, s, relocate);
    dst.note_detached(new);
    dst.reconcile(new, 0, NIL);
    dst.revision += 1;
    src.revision += 1;
    Ok(dst.id(new))
}

/// `place` a node of another document, the way lxml moves an element between trees: the tail
/// goes with it, pins move with their nodes, `relocate(old, new)` reports every pinned node of
/// the subtree so holders can update their ids, and the old ids become stale in `src`.
pub fn adopt_into(
    dst: &mut Document,
    place: Place,
    src: &mut Document,
    n: NodeId,
    relocate: &mut dyn FnMut(NodeId, NodeId),
) -> Result<NodeId> {
    let s = src.slot_of(n)?;
    let kind = src.slots[s as usize].node.kind;
    let target = match place {
        Place::Append(p) | Place::Insert(p, _) => {
            let p = dst.slot_of(p)?;
            dst.check_container(p)?;
            p
        }
        Place::SetChild(p, i) => {
            let p = dst.slot_of(p)?;
            dst.check_container(p)?;
            dst.find_child(p, i)
                .ok_or_else(|| Error::Index("list index out of range".into()))?
        }
        Place::Next(t) | Place::Prev(t) => {
            let t = dst.slot_of(t)?;
            if dst.slots[t as usize].node.top && !matches!(kind, NodeKind::Comment | NodeKind::Pi) {
                return Err(Error::Type(ROOT_SIBLINGS.into()));
            }
            t
        }
    };
    check_movable(src, s)?;
    let new = transfer(dst, src, s, relocate);
    match place {
        Place::Append(_) => dst.link_last_child(target, new),
        Place::Insert(_, i) => match dst.find_child(target, i) {
            None => dst.link_last_child(target, new),
            Some(t) => dst.link_before(t, new),
        },
        Place::SetChild(_, _) => {
            dst.link_before(target, new);
            dst.set_tail_of(target, None);
        }
        Place::Next(_) | Place::Prev(_) => {
            if dst.slots[target as usize].node.top {
                dst.set_tail_of(new, None);
            }
            if matches!(place, Place::Prev(_)) {
                dst.link_before(target, new);
            } else {
                dst.link_after(target, new);
            }
        }
    }
    let vdoc = dst.slots[target as usize].node.vdoc;
    dst.reconcile(new, vdoc, NIL);
    if matches!(place, Place::SetChild(_, _)) {
        dst.remove_slot(target);
    }
    dst.revision += 1;
    src.revision += 1;
    Ok(dst.id(new))
}

/// What a cross-document move refuses: the source's parsed root (DIV-013), and entity
/// references, which lxml leaves pointing into the source DTD (DIV-014).
fn check_movable(src: &Document, s: u32) -> Result<()> {
    if src.is_ancestor_or_self(s, src.root) {
        return Err(Error::Value(
            "cannot move a document's root element into another document".into(),
        ));
    }
    let mut stack = vec![s];
    while let Some(cur) = stack.pop() {
        let n = &src.slots[cur as usize].node;
        if n.kind == NodeKind::Entity || src.attrs_of(cur).iter().any(|a| a.raw.is_some()) {
            return Err(Error::Value(
                "cannot move entity references into another document".into(),
            ));
        }
        let mut c = n.first;
        while c != NIL {
            stack.push(c);
            c = src.slots[c as usize].node.next;
        }
    }
    Ok(())
}

/// Copy `s`'s subtree into `dst` (detached), free it in `src`, report pinned ids moved.
fn transfer(
    dst: &mut Document,
    src: &mut Document,
    s: u32,
    relocate: &mut dyn FnMut(NodeId, NodeId),
) -> u32 {
    src.unlink(s);
    let mut order: Vec<u32> = Vec::new();
    let mut stack = vec![s];
    while let Some(o) = stack.pop() {
        order.push(o);
        let mut kids = Vec::new();
        let mut c = src.slots[o as usize].node.first;
        while c != NIL {
            kids.push(c);
            c = src.slots[c as usize].node.next;
        }
        stack.extend(kids.into_iter().rev());
    }
    let mut map: FxHashMap<u32, u32> = FxHashMap::default();
    let mut moved = Vec::with_capacity(order.len());
    for &o in &order {
        let old = src.id(o);
        let alias = src.arena.constructor_aliases.0.remove(&old);
        let typed = src.id_typed_unregistered(o);
        src.id_freeing(o);
        let texts = src.take_texts(o);
        let attrs = src.take_attrs(o);
        let decls = src.take_decls(o);
        let node = std::mem::replace(&mut src.slots[o as usize].node, Node::vacant());
        let new = dst.alloc(node);
        if let Some(alias) = alias {
            let new_id = dst.id(new);
            let _ = dst.arena.constructor_aliases.0.insert(new_id, alias);
        }
        dst.put_store(new, texts, attrs, decls);
        if typed {
            dst.id_mark_typed(new);
        }
        map.insert(o, new);
        moved.push((old, new));
    }
    let remap = |m: &FxHashMap<u32, u32>, x: u32| if x == NIL { NIL } else { m[&x] };
    for &(old, new) in &moved {
        let n = &mut dst.slots[new as usize].node;
        if old.slot == s {
            n.parent = NIL;
            n.prev = NIL;
            n.next = NIL;
        } else {
            n.parent = remap(&map, n.parent);
            n.prev = remap(&map, n.prev);
            n.next = remap(&map, n.next);
        }
        n.first = remap(&map, n.first);
        n.last = remap(&map, n.last);
        n.top = false;
    }
    let ids: Vec<(NodeId, NodeId)> = moved.iter().map(|&(o, n)| (o, dst.id(n))).collect();
    let relocations = src.move_pins(dst, &ids);
    for &(old, _) in &moved {
        src.release(old.slot);
    }
    for (old, new) in relocations {
        relocate(old, new);
    }
    map[&s]
}

/// lxml's check of one `nsmap` entry, in its order: the URI, then the prefix.
pub fn check_ns_entry(prefix: Option<&str>, uri: &str) -> Result<()> {
    check_ns_uri(uri)?;
    check_ns_prefix(prefix)
}

pub fn check_ns_uri(uri: &str) -> Result<()> {
    check_str(uri)?;
    if !uri.is_empty() && super::conform::is_uri_reference(uri).is_none() {
        return Err(Error::Value(format!(
            "Invalid namespace URI {}",
            crate::py::repr_str(uri)
        )));
    }
    Ok(())
}

pub fn check_ns_prefix(prefix: Option<&str>) -> Result<()> {
    if let Some(p) = prefix {
        check_str(p)?;
        if !super::conform::is_ncname(p) {
            return Err(Error::Value(format!(
                "Invalid namespace prefix {}",
                super::name::py_repr(p)
            )));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::Slice;

    #[test]
    fn constructor_old_tree_alias_is_weak_and_reclaimed_with_its_children() {
        let mut doc = super::Document::parse(b"<r><child/></r>").unwrap();
        let root = doc.root();
        let child = doc.children(root).unwrap().next().unwrap();
        let parent_pin = doc.pin(root).unwrap();
        let child_pin = doc.pin(child).unwrap();
        doc.reset_for_constructor(root, super::QName::from_parts(None, "r"), &[], &parent_pin)
            .unwrap();
        let shell = doc.parent(child).unwrap().unwrap();
        assert_ne!(shell, root);
        assert_eq!(doc.children(root).unwrap().count(), 0);
        assert!(
            doc.constructor_parent_alias(shell)
                .unwrap()
                .same_pin(&parent_pin)
        );
        doc.reclaim();
        assert!(doc.kind(shell).is_ok());
        drop(parent_pin);
        assert!(doc.constructor_parent_alias(shell).is_none());
        drop(child_pin);
        doc.reclaim();
        assert!(doc.kind(shell).is_err());
        assert!(doc.arena.constructor_aliases.0.is_empty());
    }

    #[test]
    fn constructor_old_tree_alias_follows_adoption_and_is_reclaimed() {
        let mut src = super::Document::parse(b"<r><child/></r>").unwrap();
        let mut dst = super::Document::parse(b"<dest/>").unwrap();
        let root = src.root();
        let child = src.children(root).unwrap().next().unwrap();
        let parent_pin = src.pin(root).unwrap();
        let child_pin = src.pin(child).unwrap();
        src.reset_for_constructor(root, super::QName::from_parts(None, "r"), &[], &parent_pin)
            .unwrap();
        let shell = src.parent(child).unwrap().unwrap();
        let moved_shell = super::adopt(&mut dst, &mut src, shell, &mut |_, _| {}).unwrap();
        assert!(src.arena.constructor_aliases.0.is_empty());
        assert!(
            dst.constructor_parent_alias(moved_shell)
                .unwrap()
                .same_pin(&parent_pin)
        );
        assert_eq!(dst.parent(child_pin.node()).unwrap(), Some(moved_shell));
        drop(child_pin);
        dst.reclaim();
        assert!(dst.kind(moved_shell).is_err());
        assert!(dst.arena.constructor_aliases.0.is_empty());
    }

    #[test]
    fn slice_indices_match_python() {
        let s = |a, b, c| Slice {
            start: a,
            stop: b,
            step: c,
        };
        assert_eq!(s(None, None, None).indices(5).unwrap(), (0, 5, 1, 5));
        assert_eq!(s(None, None, Some(-1)).indices(5).unwrap(), (4, -1, -1, 5));
        assert_eq!(
            s(Some(-100), None, Some(-1)).indices(5).unwrap(),
            (-1, -1, -1, 0)
        );
        assert_eq!(s(Some(10), None, None).indices(5).unwrap(), (5, 5, 1, 0));
        assert_eq!(s(Some(1), None, Some(2)).indices(5).unwrap(), (1, 5, 2, 2));
        assert_eq!(
            s(Some(4), Some(1), Some(-1)).indices(5).unwrap(),
            (4, 1, -1, 3)
        );
        assert_eq!(
            s(None, None, Some(isize::MIN)).indices(3).unwrap(),
            (2, -1, -isize::MAX, 1)
        );
        assert!(s(None, None, Some(0)).indices(3).is_err());
    }

    #[test]
    fn swap_root_rejects_element_with_next_sibling() {
        let mut doc = super::Document::parse(b"<r/>").unwrap();
        let el = doc.create(super::QName::from_parts(None, "n"));
        let comment = doc.create_comment(Some("after")).unwrap();
        doc.add_next(el, comment).unwrap();
        assert!(doc.swap_root(el).is_err());
    }
}
