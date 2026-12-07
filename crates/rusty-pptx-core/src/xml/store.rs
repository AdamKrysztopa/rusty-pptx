//! A document's side tables: text and tail strings, attributes and namespace declarations.
//! A node holds an index into `texts` and a range of `attrs` and of `decls`; a range that has
//! to grow is moved to the end of its table, and the gaps are compacted at reclamation.

use super::sstr::SStr;
use super::{Attr, Document, NIL, NsDecl};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub(crate) struct Span32 {
    pub start: u32,
    pub len: u32,
}

impl Span32 {
    fn range(self) -> std::ops::Range<usize> {
        self.start as usize..(self.start + self.len) as usize
    }
}

#[derive(Clone, Debug, Default)]
pub(crate) struct TextPair {
    pub text: Option<SStr>,
    pub tail: Option<SStr>,
}

const COMPACT_MIN: usize = 4096;

fn index(n: usize) -> u32 {
    u32::try_from(n).expect("side table larger than 4G entries")
}

/// Make room at the end of `pool` for `r` to take one more entry, moving it there if needed;
/// the answer is how many entries that left dead.
fn grow<T: Default>(pool: &mut Vec<T>, r: &mut Span32) -> usize {
    let end = (r.start + r.len) as usize;
    if r.len == 0 {
        r.start = index(pool.len());
    } else if end != pool.len() {
        let start = index(pool.len());
        for i in r.range() {
            let v = std::mem::take(&mut pool[i]);
            pool.push(v);
        }
        r.start = start;
        return r.len as usize;
    }
    0
}

impl Document {
    pub(crate) fn text_of(&self, s: u32) -> Option<&str> {
        let t = self.slots[s as usize].node.texts;
        (t != NIL)
            .then(|| self.texts[t as usize].text.as_deref())
            .flatten()
    }

    pub(crate) fn tail_of(&self, s: u32) -> Option<&str> {
        let t = self.slots[s as usize].node.texts;
        (t != NIL)
            .then(|| self.texts[t as usize].tail.as_deref())
            .flatten()
    }

    pub(crate) fn has_text(&self, s: u32) -> bool {
        self.text_of(s).is_some()
    }

    pub(crate) fn has_tail(&self, s: u32) -> bool {
        self.tail_of(s).is_some()
    }

    fn texts_mut(&mut self, s: u32) -> &mut TextPair {
        let mut t = self.slots[s as usize].node.texts;
        if t == NIL {
            t = match self.text_free.pop() {
                Some(f) => f,
                None => {
                    self.texts.push(TextPair::default());
                    index(self.texts.len() - 1)
                }
            };
            self.slots[s as usize].node.texts = t;
        }
        &mut self.texts[t as usize]
    }

    fn drop_texts_if_empty(&mut self, s: u32) {
        let t = self.slots[s as usize].node.texts;
        if t != NIL {
            let p = &self.texts[t as usize];
            if p.text.is_none() && p.tail.is_none() {
                self.slots[s as usize].node.texts = NIL;
                self.text_free.push(t);
            }
        }
    }

    pub(crate) fn set_text_of(&mut self, s: u32, v: Option<SStr>) {
        if v.is_none() && self.slots[s as usize].node.texts == NIL {
            return;
        }
        self.texts_mut(s).text = v;
        self.drop_texts_if_empty(s);
    }

    pub(crate) fn set_tail_of(&mut self, s: u32, v: Option<SStr>) {
        if v.is_none() && self.slots[s as usize].node.texts == NIL {
            return;
        }
        self.texts_mut(s).tail = v;
        self.drop_texts_if_empty(s);
    }

    fn unlink_texts(&mut self, s: u32) -> TextPair {
        let t = std::mem::replace(&mut self.slots[s as usize].node.texts, NIL);
        if t == NIL {
            return TextPair::default();
        }
        self.text_free.push(t);
        std::mem::take(&mut self.texts[t as usize])
    }

    /// Remove and return `s`'s text and tail, owning their bytes.
    pub(crate) fn take_texts(&mut self, s: u32) -> TextPair {
        let mut p = self.unlink_texts(s);
        for v in [&mut p.text, &mut p.tail].into_iter().flatten() {
            v.detach();
        }
        p
    }

    pub(crate) fn attrs_of(&self, s: u32) -> &[Attr] {
        &self.attrs[self.slots[s as usize].node.attrs.range()]
    }

    pub(crate) fn attrs_of_mut(&mut self, s: u32) -> &mut [Attr] {
        let r = self.slots[s as usize].node.attrs.range();
        &mut self.attrs[r]
    }

    pub(crate) fn push_attr(&mut self, s: u32, a: Attr) {
        let mut r = self.slots[s as usize].node.attrs;
        let dead = grow(&mut self.attrs, &mut r);
        self.attrs.push(a);
        r.len += 1;
        self.slots[s as usize].node.attrs = r;
        self.waste(dead);
    }

    pub(crate) fn remove_attr_at(&mut self, s: u32, i: usize) {
        let mut r = self.slots[s as usize].node.attrs;
        let range = r.range();
        self.attrs[range.start + i..range.end].rotate_left(1);
        self.attrs[range.end - 1] = Attr::default();
        r.len -= 1;
        self.slots[s as usize].node.attrs = r;
        self.waste(1);
    }

    pub(crate) fn clear_attrs(&mut self, s: u32) {
        let r = std::mem::take(&mut self.slots[s as usize].node.attrs);
        for i in r.range() {
            self.attrs[i] = Attr::default();
        }
        self.waste(r.len as usize);
    }

    /// Remove and return `s`'s attributes, owning their values.
    pub(crate) fn take_attrs(&mut self, s: u32) -> Vec<Attr> {
        let r = std::mem::take(&mut self.slots[s as usize].node.attrs);
        let taken = r
            .range()
            .map(|i| {
                let mut a = std::mem::take(&mut self.attrs[i]);
                a.value.detach();
                a
            })
            .collect();
        self.waste(r.len as usize);
        taken
    }

    pub(crate) fn decls_of(&self, s: u32) -> &[NsDecl] {
        &self.decls[self.slots[s as usize].node.ns_decls.range()]
    }

    pub(crate) fn push_decl(&mut self, s: u32, d: NsDecl) {
        let mut r = self.slots[s as usize].node.ns_decls;
        let dead = grow(&mut self.decls, &mut r);
        self.decls.push(d);
        r.len += 1;
        self.slots[s as usize].node.ns_decls = r;
        self.waste(dead);
    }

    pub(crate) fn remove_decl_at(&mut self, s: u32, i: usize) {
        let mut r = self.slots[s as usize].node.ns_decls;
        let range = r.range();
        self.decls[range.start + i..range.end].rotate_left(1);
        self.decls[range.end - 1] = NsDecl::default();
        r.len -= 1;
        self.slots[s as usize].node.ns_decls = r;
        self.waste(1);
    }

    /// Remove and return `s`'s namespace declarations.
    pub(crate) fn take_decls(&mut self, s: u32) -> Vec<NsDecl> {
        let r = std::mem::take(&mut self.slots[s as usize].node.ns_decls);
        let taken = r
            .range()
            .map(|i| std::mem::take(&mut self.decls[i]))
            .collect();
        self.waste(r.len as usize);
        taken
    }

    /// Give `to` (fresh, in this document) copies of `from`'s text, tail, attributes and
    /// declarations; spans stay spans.
    pub(crate) fn copy_store(&mut self, from: u32, to: u32) {
        let t = self.slots[from as usize].node.texts;
        if t != NIL {
            let p = &self.texts[t as usize];
            let (text, tail) = (
                p.text.as_ref().map(SStr::share),
                p.tail.as_ref().map(SStr::share),
            );
            *self.texts_mut(to) = TextPair { text, tail };
        }
        let r = self.slots[from as usize].node.attrs;
        let start = index(self.attrs.len());
        for i in r.range() {
            let a = &self.attrs[i];
            let copy = Attr {
                name: a.name.clone(),
                prefix: a.prefix.clone(),
                value: a.value.share(),
                raw: a.raw.clone(),
            };
            self.attrs.push(copy);
        }
        self.slots[to as usize].node.attrs = Span32 { start, len: r.len };
        let r = self.slots[from as usize].node.ns_decls;
        let start = index(self.decls.len());
        self.decls.extend_from_within(r.range());
        self.slots[to as usize].node.ns_decls = Span32 { start, len: r.len };
    }

    /// Give `to` (fresh) strings and names taken from another document by `take_*`.
    pub(crate) fn put_store(
        &mut self,
        to: u32,
        texts: TextPair,
        attrs: Vec<Attr>,
        decls: Vec<NsDecl>,
    ) {
        if texts.text.is_some() || texts.tail.is_some() {
            *self.texts_mut(to) = texts;
        }
        let start = index(self.attrs.len());
        let len = index(attrs.len());
        self.attrs.extend(attrs);
        self.slots[to as usize].node.attrs = Span32 { start, len };
        let start = index(self.decls.len());
        let len = index(decls.len());
        self.decls.extend(decls);
        self.slots[to as usize].node.ns_decls = Span32 { start, len };
    }

    /// Forget a freed slot's side-table entries.
    pub(crate) fn release_store(&mut self, s: u32) {
        drop(self.unlink_texts(s));
        self.clear_attrs(s);
        let r = std::mem::take(&mut self.slots[s as usize].node.ns_decls);
        for i in r.range() {
            self.decls[i] = NsDecl::default();
        }
        self.waste(r.len as usize);
    }

    /// About how many bytes the tree serializes to: its text and attribute values, and a
    /// tag's worth for each node. No walk of the tree, so it costs little beside writing it.
    pub fn written_size_estimate(&self) -> usize {
        let text = |t: &Option<SStr>| t.as_deref().map_or(0, str::len);
        let texts = self.texts.iter().map(|p| text(&p.text) + text(&p.tail));
        let attrs = self.attrs.iter().map(|a| a.value.len());
        self.live_node_count() * 32 + texts.sum::<usize>() + attrs.sum::<usize>()
    }

    fn waste(&mut self, dead: usize) {
        if dead > 0 {
            self.garbage += dead;
            self.note_waste();
        }
    }

    /// Enough of the side tables is dead to be worth rewriting them.
    pub(super) fn store_compaction_due(&self) -> bool {
        self.garbage >= COMPACT_MIN
            && self.garbage >= self.attrs.len() + self.decls.len() - self.garbage
    }

    /// Rewrite the attribute and declaration tables without the entries no node uses.
    pub(crate) fn maybe_compact_store(&mut self) {
        if !self.store_compaction_due() {
            return;
        }
        let mut attrs = Vec::with_capacity(self.attrs.len() + self.decls.len() - self.garbage);
        let mut decls = Vec::new();
        for slot in &mut self.slots {
            let n = &mut slot.node;
            let r = n.attrs;
            n.attrs.start = index(attrs.len());
            attrs.extend(r.range().map(|i| std::mem::take(&mut self.attrs[i])));
            let r = n.ns_decls;
            n.ns_decls.start = index(decls.len());
            decls.extend_from_slice(&self.decls[r.range()]);
        }
        attrs.shrink_to_fit();
        decls.shrink_to_fit();
        self.attrs = attrs;
        self.decls = decls;
        self.garbage = 0;
    }

    #[cfg(test)]
    pub(crate) fn side_table_len(&self) -> usize {
        self.attrs.len() + self.decls.len()
    }

    #[cfg(test)]
    pub(crate) fn attr_pool_len(&self) -> usize {
        self.attrs.len()
    }
}
