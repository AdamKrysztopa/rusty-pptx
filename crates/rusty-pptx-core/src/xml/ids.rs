//! libxml2's per-document ID table for `xml:id` (`valid.c`), with each attribute's state as
//! libxml2 keeps it in `prop->id` and `prop->atype`:
//!
//! - a new attribute (parsed, set, or copied) registers its value if no other attribute holds
//!   it; otherwise it stays unregistered and is never an ID attribute;
//! - changing a registered attribute drops its entry and registers the new value if free; an
//!   ID attribute whose registration failed keeps trying on later changes;
//! - removing or freeing a registered attribute drops its entry, and moving the element to
//!   another lxml document drops it without registering it there;
//! - `append` and `prepend` (lxml's `_appendChild` and `_prependChild`) drop the entries of the
//!   whole moved subtree even within one document (`xmlRemoveID` clears the ID type only of
//!   an attribute that held its entry); sibling insertion, `replace` and item assignment
//!   leave the table alone.
//!
//! XPath's `id()` reads the table.

use super::ns::XML_NS;
use super::{Document, NIL, NodeKind, QName};

pub(crate) fn is_xml_id(q: &QName) -> bool {
    q.local().as_str() == "id" && q.ns().is_some_and(|n| n.uri() == XML_NS)
}

impl Document {
    fn id_key(&self, s: u32, value: &str) -> (u32, Box<str>) {
        (self.slots[s as usize].node.vdoc, value.into())
    }

    /// A table entry: slot and generation, without the document tag, so a clone keeps it.
    fn id_holder(&self, s: u32) -> (u32, u16) {
        (s, self.slots[s as usize].generation)
    }

    fn id_live(&self, (s, generation): (u32, u16)) -> Option<u32> {
        (self.slots.get(s as usize)?.generation == generation).then_some(s)
    }

    fn id_is_registered(&self, s: u32, value: &str) -> bool {
        self.ids.get(&self.id_key(s, value)) == Some(&self.id_holder(s))
    }

    /// `xmlAddIDSafe`: true when the value was free and is now held by `s`. A holder in the
    /// component of `building` (`NIL` for none) is never taken as freed: that component has no
    /// proxy yet because it is still being built.
    fn id_add(&mut self, s: u32, value: &str, building: u32) -> bool {
        if value.is_empty() {
            return false;
        }
        let key = self.id_key(s, value);
        if let Some(&holder) = self.ids.get(&key) {
            let freed = self.id_live(holder).is_none_or(|h| {
                let under_construction =
                    building != NIL && self.component_head(h) == self.component_head(building);
                !under_construction && self.reclaimable(h)
            });
            if !freed {
                return false;
            }
        }
        let id = self.id_holder(s);
        self.ids.insert(key, id);
        self.id_types.insert(id);
        true
    }

    fn id_drop(&mut self, s: u32, value: &str) {
        if self.id_is_registered(s, value) {
            let key = self.id_key(s, value);
            self.ids.remove(&key);
        }
        let id = self.id_holder(s);
        self.id_types.remove(&id);
    }

    /// A new `xml:id` attribute on `s`.
    pub(crate) fn id_created(&mut self, s: u32, value: &str) {
        self.id_add(s, value, NIL);
    }

    /// A new `xml:id` attribute on `s`, a node of the copy rooted at `root`.
    pub(crate) fn id_copied(&mut self, s: u32, value: &str, root: u32) {
        self.id_add(s, value, root);
    }

    /// `xmlSetNsProp` on the existing `xml:id` attribute of `s`, `old` → `new`.
    pub(crate) fn id_changed(&mut self, s: u32, old: &str, new: &str) {
        let id = self.id_holder(s);
        if self.id_is_registered(s, old) {
            let key = self.id_key(s, old);
            self.ids.remove(&key);
            self.id_types.insert(id);
        }
        if self.id_types.contains(&id) {
            self.id_add(s, new, NIL);
        }
    }

    /// The `xml:id` attribute of `s` is removed or freed.
    pub(crate) fn id_removed(&mut self, s: u32, value: &str) {
        self.id_drop(s, value);
    }

    /// `xmlNodeSetDoc`: the element leaves lxml document `old_vdoc`.
    pub(crate) fn id_leaving(&mut self, s: u32, old_vdoc: u32) {
        let id = self.id_holder(s);
        let values: Vec<Box<str>> = self.xml_id_values(s);
        for v in values {
            let key = (old_vdoc, v);
            if self.ids.get(&key) == Some(&id) {
                self.ids.remove(&key);
                self.id_types.remove(&id);
            }
        }
    }

    /// `_appendChild` / `_prependChild` relinked the subtree at `root` inside lxml document
    /// `vdoc`.
    pub(crate) fn id_relinked(&mut self, root: u32, vdoc: u32) {
        let mut stack = vec![root];
        while let Some(s) = stack.pop() {
            self.id_leaving(s, vdoc);
            let mut c = self.slots[s as usize].node.first;
            while c != NIL {
                stack.push(c);
                c = self.slots[c as usize].node.next;
            }
        }
    }

    /// `s` carries an ID attribute whose value is not registered (a lost duplicate, or emptied):
    /// it keeps its ID type, and so registers a later value.
    pub(crate) fn id_typed_unregistered(&self, s: u32) -> bool {
        self.id_types.contains(&self.id_holder(s))
            && !self
                .xml_id_values(s)
                .iter()
                .any(|v| self.id_is_registered(s, v))
    }

    pub(crate) fn id_mark_typed(&mut self, s: u32) {
        let id = self.id_holder(s);
        self.id_types.insert(id);
    }

    /// The slot is about to be freed.
    pub(crate) fn id_freeing(&mut self, s: u32) {
        for v in self.xml_id_values(s) {
            self.id_drop(s, &v);
        }
    }

    fn xml_id_values(&self, s: u32) -> Vec<Box<str>> {
        let node = &self.slots[s as usize].node;
        if node.kind != NodeKind::Element {
            return Vec::new();
        }
        self.attrs_of(s)
            .iter()
            .filter(|a| is_xml_id(&a.name))
            .map(|a| a.value.as_str().into())
            .collect()
    }

    /// Registers the `xml:id` attributes of a parsed tree in document order.
    pub(crate) fn register_parsed_ids(&mut self) {
        for s in 0..self.slots.len() as u32 {
            if !self.slots[s as usize].generation.is_multiple_of(2) {
                continue;
            }
            for v in self.xml_id_values(s) {
                self.id_created(s, &v);
            }
        }
    }

    /// The element registered for `value` in lxml document `vdoc`, unless reclamation would free
    /// it (lxml would already have dropped its entry).
    pub(crate) fn id_lookup(&self, vdoc: u32, value: &str) -> Option<u32> {
        let n = *self.ids.get(&(vdoc, Box::<str>::from(value)))?;
        let s = self.id_live(n)?;
        (!self.reclaimable(s)).then_some(s)
    }
}
