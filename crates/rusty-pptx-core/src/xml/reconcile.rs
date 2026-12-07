//! lxml `moveNodeToDocument` and libxml2's namespace lookups and copy rules, on the arena.
//!
//! lxml keeps namespace *pointers*; the arena keeps a prefix and a URI per name. A pointer is
//! modelled as the declaration identity (owner, prefix): the innermost declaration of that
//! prefix bound to that URI, which is how a pointer can outlive a shadowing redeclaration.

use super::ns::XML_NS;
use super::{Atom, Document, NIL, NodeKind, Ns, NsDecl, QName};

/// libxml2 `xmlNewReconciledNs` keeps `%.20s` of the prefix: twenty bytes, which can end inside a
/// UTF-8 sequence there. A `str` cannot hold that, so the cut falls on the last boundary at or
/// below twenty bytes.
pub(super) fn reconciled_base(prefix: Option<&str>) -> &str {
    let prefix = prefix.unwrap_or("default");
    let mut end = prefix.len().min(20);
    while !prefix.is_char_boundary(end) {
        end -= 1;
    }
    &prefix[..end]
}

/// The numeric suffix after which `xmlNewReconciledNs` gives up.
pub(super) const MAX_RECONCILED_SUFFIX: u32 = 1000;

/// lxml `_DEFAULT_NAMESPACE_PREFIXES`, less the `xml` entry handled before any lookup.
const DEFAULT_PREFIXES: &[(&str, &str)] = &[
    ("http://www.w3.org/1999/xhtml", "html"),
    ("http://www.w3.org/1999/XSL/Transform", "xsl"),
    ("http://www.w3.org/1999/02/22-rdf-syntax-ns#", "rdf"),
    ("http://schemas.xmlsoap.org/wsdl/", "wsdl"),
    ("http://www.w3.org/2001/XMLSchema", "xs"),
    ("http://www.w3.org/2001/XMLSchema-instance", "xsi"),
    ("http://purl.org/dc/elements/1.1/", "dc"),
    ("http://codespeak.net/lxml/objectify/pytype", "py"),
];

fn xml_atom() -> Atom {
    Atom::XML
}

/// A declaration identity: owner element (`NIL` for the implicit `xml` binding) and prefix.
pub(super) type Decl = (u32, Option<Atom>);

/// The pointer lxml's ns cache is keyed by: a declaration in this document, or one in a
/// document the subtree came from, which nothing here can equal.
#[derive(Clone, PartialEq, Eq)]
enum OldNs {
    Decl(u32, Option<Atom>),
    /// Stripped during this reconciliation; a declaration built later on the same element
    /// with the same prefix is a different pointer.
    Gone(u32, Option<Atom>),
    Foreign(Option<Atom>, Atom),
}

impl Document {
    /// `xmlStaticCopyNode` / `xmlCopyPropInternal` namespace rules for copy `c` of `o`: a
    /// prefix missing in the copy is declared on the copy's root with the URI it has at the
    /// original, which in a shadowed state can move the copied name to another namespace.
    pub(super) fn copy_fix_ns(&mut self, o: u32, c: u32, root: u32) {
        let node = &self.slots[c as usize].node;
        let elem = node.name.ns().map(|ns| (node.prefix.clone(), ns.atom()));
        if let Some((p, uri)) = elem {
            match self.search_ns(c, p.clone()) {
                Some(id) => self.set_elem_ns(c, self.decl_uri(id.0, id.1)),
                None => match self.search_ns(o, p.clone()) {
                    Some(id) => {
                        let href = self.decl_uri(id.0, id.1).unwrap_or(uri);
                        self.push_decl(
                            root,
                            NsDecl {
                                prefix: p.clone(),
                                uri: href.clone(),
                            },
                        );
                        self.set_elem_ns(c, Some(href));
                    }
                    None => match self.new_reconciled_ns(c, uri, p) {
                        Some(np) => self.slots[c as usize].node.prefix = np,
                        None => {
                            let n = &mut self.slots[c as usize].node;
                            n.name = QName::new(None, n.name.local());
                            n.prefix = None;
                        }
                    },
                },
            }
        }
        for i in 0..self.attrs_of(c).len() {
            let a = &self.attrs_of(c)[i];
            let Some(ns) = a.name.ns() else { continue };
            let (p, uri, local) = (a.prefix.clone(), ns.atom(), a.name.local());
            match self.search_ns(c, p.clone()) {
                Some(id) if self.decl_uri(id.0, id.1.clone()) == Some(uri.clone()) => {}
                Some(_) => match self.new_reconciled_ns(c, uri, p) {
                    Some(np) => self.attrs_of_mut(c)[i].prefix = np,
                    None => {
                        let a = &mut self.attrs_of_mut(c)[i];
                        a.name = QName::new(None, local);
                        a.prefix = None;
                    }
                },
                None => {
                    let found = self
                        .search_ns(o, p.clone())
                        .and_then(|id| self.decl_uri(id.0, id.1));
                    match found {
                        Some(href) => {
                            self.attrs_of_mut(c)[i].name =
                                QName::new(Ns::new(href.as_str()), local);
                            self.push_decl(
                                root,
                                NsDecl {
                                    prefix: p,
                                    uri: href,
                                },
                            );
                        }
                        None => {
                            let a = &mut self.attrs_of_mut(c)[i];
                            a.name = QName::new(None, local);
                            a.prefix = None;
                        }
                    }
                }
            }
        }
    }

    fn set_elem_ns(&mut self, s: u32, uri: Option<Atom>) {
        if let Some(uri) = uri {
            let n = &mut self.slots[s as usize].node;
            n.name = QName::new(Ns::new(uri.as_str()), n.name.local());
        }
    }

    /// libxml2 `xmlNewReconciledNs(tree, ns)`: `None` is its NULL, returned once the numeric
    /// suffix passes 1000.
    fn new_reconciled_ns(
        &mut self,
        tree: u32,
        href: Atom,
        prefix: Option<Atom>,
    ) -> Option<Option<Atom>> {
        if let Some(p) = self.search_ns_by_href(tree, href.clone()) {
            return Some(p);
        }
        let base = reconciled_base(prefix.as_ref().map(Atom::as_str));
        let mut name = base.to_owned();
        let mut counter = 1;
        while self.search_ns(tree, Some(Atom::new(&name))).is_some() {
            if counter > MAX_RECONCILED_SUFFIX {
                return None;
            }
            name = format!("{base}{counter}");
            counter += 1;
        }
        let p = Some(Atom::new(&name));
        self.push_decl(
            tree,
            NsDecl {
                prefix: p.clone(),
                uri: href,
            },
        );
        Some(p)
    }

    pub(super) fn decl_uri(&self, owner: u32, prefix: Option<Atom>) -> Option<Atom> {
        if owner == NIL {
            return Some(Atom::XML_NS);
        }
        self.decls_of(owner)
            .iter()
            .find(|d| d.prefix == prefix)
            .map(|d| d.uri.clone())
    }

    /// `xmlSearchNs`: the declaration `prefix` resolves to from `s`, as (owner, prefix);
    /// the owner is `NIL` for the implicit `xml` binding. Like libxml2 it also takes an
    /// ancestor's own name binding, which differs from the declarations only once a prefix
    /// has been shadowed.
    pub(super) fn search_ns(&self, orig: u32, prefix: Option<Atom>) -> Option<(u32, Option<Atom>)> {
        if prefix == Some(xml_atom()) {
            return Some((NIL, prefix));
        }
        let mut s = orig;
        while s != NIL {
            let n = &self.slots[s as usize].node;
            if n.kind != NodeKind::Element {
                return None;
            }
            if self.decls_of(s).iter().any(|d| d.prefix == prefix) {
                return Some((s, prefix));
            }
            if s != orig
                && n.prefix == prefix
                && let Some(ns) = n.name.ns()
            {
                return self.binding(s, prefix, ns.atom());
            }
            s = n.parent;
        }
        None
    }

    /// The declaration a node's name points at: the innermost one of `prefix` bound to `uri`.
    fn binding(&self, mut s: u32, prefix: Option<Atom>, uri: Atom) -> Option<(u32, Option<Atom>)> {
        if prefix == Some(xml_atom()) {
            return Some((NIL, prefix));
        }
        while s != NIL {
            let n = &self.slots[s as usize].node;
            if self
                .decls_of(s)
                .iter()
                .any(|d| d.prefix == prefix && d.uri == uri)
            {
                return Some((s, prefix));
            }
            s = n.parent;
        }
        None
    }

    /// `xmlNsInScope`: no declaration of `prefix` between `node` and `ancestor` (exclusive).
    fn ns_in_scope(&self, mut node: u32, ancestor: u32, prefix: Option<Atom>) -> bool {
        while node != ancestor {
            if node == NIL {
                return false;
            }
            let n = &self.slots[node as usize].node;
            if self.decls_of(node).iter().any(|d| d.prefix == prefix) {
                return false;
            }
            node = n.parent;
        }
        true
    }

    /// libxml2 `xmlSearchNsByHref(doc, orig, href)` for an element (never an attribute).
    fn search_ns_by_href(&self, orig: u32, href: Atom) -> Option<Option<Atom>> {
        if href.as_str() == XML_NS {
            return Some(Some(xml_atom()));
        }
        let mut s = orig;
        while s != NIL {
            let n = &self.slots[s as usize].node;
            for d in self.decls_of(s) {
                if d.uri == href && self.ns_in_scope(orig, s, d.prefix.clone()) {
                    return Some(d.prefix.clone());
                }
            }
            if s != orig
                && n.name.ns().is_some_and(|ns| ns.atom() == href)
                && self.ns_in_scope(orig, s, n.prefix.clone())
            {
                return Some(n.prefix.clone());
            }
            s = n.parent;
        }
        None
    }

    /// lxml `_searchNsByHref(start, href, is_attribute)`, as a declaration identity.
    fn search_ns_by_href_lxml(&self, start: u32, href: Atom, is_attr: bool) -> Option<Decl> {
        let mut default_ns: Option<Decl> = None;
        let mut s = start;
        while s != NIL {
            let n = &self.slots[s as usize].node;
            for d in self.decls_of(s) {
                if d.uri != href {
                    continue;
                }
                if d.prefix.is_none() && is_attr {
                    default_ns.get_or_insert((s, None));
                } else if self.search_ns(start, d.prefix.clone()) == Some((s, d.prefix.clone())) {
                    return Some((s, d.prefix.clone()));
                }
            }
            if s != start
                && n.name.ns().is_some_and(|ns| ns.atom() == href)
                && let Some(used) = self.binding(s, n.prefix.clone(), href.clone())
            {
                if n.prefix.is_none() && is_attr {
                    default_ns.get_or_insert(used);
                } else if self.search_ns(start, n.prefix.clone()) == Some(used.clone()) {
                    return Some(used);
                }
            }
            s = n.parent;
        }
        let d = default_ns?;
        (self.search_ns(start, None) == Some(d.clone())).then_some(d)
    }

    /// lxml `_Document._findOrBuildNodeNs`: the prefix of a declaration of `href` in scope at
    /// `s`, or of a new one on `s` (`prefix` if free, else `nsN`).
    pub(super) fn find_or_build(
        &mut self,
        s: u32,
        href: Atom,
        prefix: Option<Atom>,
        is_attr: bool,
        vdoc: u32,
    ) -> Option<Atom> {
        self.find_or_build_decl(s, href, prefix, is_attr, vdoc).1
    }

    fn find_or_build_decl(
        &mut self,
        s: u32,
        href: Atom,
        prefix: Option<Atom>,
        is_attr: bool,
        vdoc: u32,
    ) -> Decl {
        if href.as_str() == XML_NS {
            return (NIL, Some(xml_atom()));
        }
        if let Some(d) = self.search_ns_by_href_lxml(s, href.clone(), is_attr)
            && !(is_attr && d.1.is_none())
        {
            return d;
        }
        let mut p = match prefix {
            Some(p) => p,
            None => match DEFAULT_PREFIXES.iter().find(|(u, _)| *u == href.as_str()) {
                Some((_, p)) => Atom::new(p),
                None => self.build_new_prefix(vdoc),
            },
        };
        while self.search_ns(s, Some(p.clone())).is_some() {
            p = self.build_new_prefix(vdoc);
        }
        self.push_decl(
            s,
            NsDecl {
                prefix: Some(p.clone()),
                uri: href,
            },
        );
        (s, Some(p))
    }

    /// lxml `moveNodeToDocument` after `start` was linked into its new place: strip redundant
    /// declarations, rebind references to declarations outside the subtree, and move the
    /// subtree into lxml document `vdoc`. `old_parent` is where `start` hung before, in this
    /// document (`NIL` if nowhere): names that pointed outside the subtree pointed there.
    pub(super) fn reconcile(&mut self, start: u32, vdoc: u32, old_parent: u32) {
        let mut cache: Vec<(OldNs, Option<Atom>)> = Vec::new();
        let mut scopes: Vec<(usize, u32, Vec<NsDecl>)> = Vec::new();
        let mut stack = vec![(start, 0usize)];
        while let Some((s, depth)) = stack.pop() {
            while scopes.last().is_some_and(|f| f.0 >= depth) {
                scopes.pop();
            }
            let old_vdoc = self.slots[s as usize].node.vdoc;
            if old_vdoc != vdoc {
                self.id_leaving(s, old_vdoc);
            }
            self.slots[s as usize].node.vdoc = vdoc;
            if self.slots[s as usize].node.kind != NodeKind::Element {
                continue;
            }
            if !self.decls_of(s).is_empty() {
                let decls = self.decls_of(s).to_vec();
                scopes.push((depth, s, decls));
                self.strip_redundant(s, &mut cache);
            }
            let node = &self.slots[s as usize].node;
            if let Some(ns) = node.name.ns().filter(|ns| ns.uri() != XML_NS) {
                let prefix = node.prefix.clone();
                let key = self.old_key(&scopes, &cache, old_parent, prefix.clone(), ns.clone());
                let p = self.fix_ns(start, vdoc, key, false, prefix, ns.atom(), &mut cache);
                self.slots[s as usize].node.prefix = p;
            }
            for i in 0..self.attrs_of(s).len() {
                let a = &self.attrs_of(s)[i];
                let Some(ns) = a.name.ns().filter(|ns| ns.uri() != XML_NS) else {
                    continue;
                };
                let prefix = a.prefix.clone();
                let key = self.old_key(&scopes, &cache, old_parent, prefix.clone(), ns.clone());
                let p = self.fix_ns(start, vdoc, key, true, prefix, ns.atom(), &mut cache);
                self.attrs_of_mut(s)[i].prefix = p;
            }
            let mut kids = Vec::new();
            let mut c = self.slots[s as usize].node.first;
            while c != NIL {
                kids.push(c);
                c = self.slots[c as usize].node.next;
            }
            stack.extend(kids.into_iter().rev().map(|k| (k, depth + 1)));
        }
    }

    /// The declaration a name pointed at before the move: inside the subtree by its original
    /// declarations, else the one in scope at the old parent.
    fn old_key(
        &self,
        scopes: &[(usize, u32, Vec<NsDecl>)],
        cache: &[(OldNs, Option<Atom>)],
        old_parent: u32,
        prefix: Option<Atom>,
        ns: Ns,
    ) -> OldNs {
        let inner = scopes
            .iter()
            .rev()
            .find(|f| f.2.iter().any(|d| d.prefix == prefix && d.uri == ns.atom()));
        if let Some(f) = inner {
            let gone = OldNs::Gone(f.1, prefix.clone());
            return if cache.iter().any(|(k, _)| *k == gone) {
                gone
            } else {
                OldNs::Decl(f.1, prefix)
            };
        }
        match (old_parent != NIL)
            .then(|| self.binding(old_parent, prefix.clone(), ns.atom()))
            .flatten()
        {
            Some((owner, p)) => OldNs::Decl(owner, p),
            None => OldNs::Foreign(prefix, ns.atom()),
        }
    }

    /// `_stripRedundantNamespaceDeclarations`.
    fn strip_redundant(&mut self, s: u32, cache: &mut Vec<(OldNs, Option<Atom>)>) {
        let parent = self.slots[s as usize].node.parent;
        let mut i = 0;
        while i < self.decls_of(s).len() {
            let d = self.decls_of(s)[i].clone();
            let found = if parent == NIL {
                None
            } else {
                self.search_ns_by_href(parent, d.uri.clone())
            };
            match found {
                Some(p) => {
                    self.remove_decl_at(s, i);
                    cache.push((OldNs::Gone(s, d.prefix), p));
                }
                None => {
                    cache.push((OldNs::Decl(s, d.prefix.clone()), d.prefix));
                    i += 1;
                }
            }
        }
    }

    /// `_fixCNs`. A miss is cached under the declaration it resolved to, not the old one:
    /// lxml assigns `c_node.ns = c_ns` before `_appendToNsCache(c_node.ns, c_ns)`.
    #[allow(clippy::too_many_arguments)]
    fn fix_ns(
        &mut self,
        start: u32,
        vdoc: u32,
        key: OldNs,
        is_attr: bool,
        prefix: Option<Atom>,
        href: Atom,
        cache: &mut Vec<(OldNs, Option<Atom>)>,
    ) -> Option<Atom> {
        for (k, p) in cache.iter() {
            if *k == key {
                if is_attr && p.is_none() {
                    continue;
                }
                return p.clone();
            }
        }
        let (owner, p) = self.find_or_build_decl(start, href, prefix, is_attr, vdoc);
        cache.push((OldNs::Decl(owner, p.clone()), p.clone()));
        p
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The prefix `xmlNewReconciledNs` declares on `root`, `None` where libxml2 returns NULL.
    fn reconciled(d: &mut Document, root: u32, prefix: &str) -> Option<String> {
        d.new_reconciled_ns(root, Atom::new("urn:new"), Some(Atom::new(prefix)))
            .map(|made| made.map_or_else(String::new, |p| p.as_str().to_owned()))
    }

    fn taking(d: &mut Document, root: u32, prefixes: impl Iterator<Item = String>) {
        for taken in prefixes {
            d.push_decl(
                root,
                NsDecl {
                    prefix: Some(Atom::new(&taken)),
                    uri: Atom::new(&format!("urn:taken:{taken}")),
                },
            );
        }
    }

    #[test]
    fn t30b_020_reconciled_prefix_is_cut_at_twenty_bytes() {
        let mut d = Document::parse(b"<r/>").unwrap();
        let root = d.slot_of(d.root()).unwrap();
        let made = reconciled(&mut d, root, &"\u{e9}".repeat(11)).expect("a free prefix");
        assert_eq!(made, "\u{e9}".repeat(10));
        assert_eq!(made.len(), 20);
    }

    #[test]
    fn t30b_020_reconciled_prefix_gives_up_past_1000_collisions() {
        let numbered = |to: u32| (1..=to).map(|i| format!("p{i}"));
        let mut d = Document::parse(b"<r/>").unwrap();
        let root = d.slot_of(d.root()).unwrap();
        taking(
            &mut d,
            root,
            std::iter::once("p".to_owned()).chain(numbered(999)),
        );
        assert_eq!(reconciled(&mut d, root, "p").as_deref(), Some("p1000"));
        let mut d = Document::parse(b"<r/>").unwrap();
        let root = d.slot_of(d.root()).unwrap();
        taking(
            &mut d,
            root,
            std::iter::once("p".to_owned()).chain(numbered(1000)),
        );
        assert_eq!(
            reconciled(&mut d, root, "p"),
            None,
            "libxml2 returns NULL past 1000"
        );
    }
}
