//! The libxml2 node graph seen through the arena: text and tail strings become text nodes,
//! attributes become attribute nodes, and each lxml document gets a document node.

use rustc_hash::FxHashMap;

use crate::xml::{Atom, Document, NIL, Node, NodeId, NodeKind};

/// Maximum bytes materialized for a single XPath string value.
pub(super) const MAX_CONTENT_BYTES: usize = 64 * 1024 * 1024;

struct ContentBudget {
    bytes_left: usize,
    work_left: usize,
}

impl ContentBudget {
    fn charge_work(&mut self, units: usize) -> Result<(), ()> {
        self.work_left = self.work_left.checked_sub(units).ok_or(())?;
        Ok(())
    }

    fn push_str(&mut self, out: &mut String, s: &str) -> Result<(), ()> {
        self.bytes_left = self.bytes_left.checked_sub(s.len()).ok_or(())?;
        out.try_reserve(s.len()).map_err(|_| ())?;
        out.push_str(s);
        Ok(())
    }

    fn push_char(&mut self, out: &mut String, c: char) -> Result<(), ()> {
        let n = c.len_utf8();
        self.bytes_left = self.bytes_left.checked_sub(n).ok_or(())?;
        out.try_reserve(n).map_err(|_| ())?;
        out.push(c);
        Ok(())
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub(super) enum XNode {
    /// The document node of an lxml document (`vdoc`).
    Doc(u32),
    /// Element, comment, PI or entity reference.
    Node(u32),
    /// The node's `.text` (false) or `.tail` (true) as a libxml2 text node.
    Text(u32, bool),
    /// Attribute `idx` of the element.
    Attr(u32, u32),
    /// Owner and axis position of an in-scope namespace; [`Model::namespace_decl`] names it.
    /// The document is read-only during an evaluation, so the pair identifies the binding and
    /// the node stays `Copy`.
    Namespace(u32, u32),
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum XType {
    Document,
    Element,
    Attribute,
    Namespace,
    Text,
    Comment,
    Pi,
    EntityRef,
}

pub(super) struct Model<'d> {
    pub doc: &'d Document,
    /// The in-scope namespaces of the last element asked, listed once per evaluation: every
    /// binding the axis returns is read through this list.
    ns_cache: std::cell::RefCell<Option<(u32, std::rc::Rc<NamespaceList>)>>,
}

type NamespaceList = Vec<(Option<Atom>, Atom)>;

#[cfg(test)]
thread_local! {
    /// How many times an in-scope namespace list was built on this thread.
    pub(super) static LISTS_BUILT: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

impl<'d> Model<'d> {
    pub fn new(doc: &'d Document) -> Self {
        Model {
            doc,
            ns_cache: std::cell::RefCell::new(None),
        }
    }

    pub fn nd(&self, s: u32) -> &'d Node {
        &self.doc.slots[s as usize].node
    }

    pub fn id(&self, s: u32) -> NodeId {
        self.doc.id(s)
    }

    pub fn kind(&self, x: XNode) -> XType {
        match x {
            XNode::Doc(_) => XType::Document,
            XNode::Text(..) => XType::Text,
            XNode::Attr(..) => XType::Attribute,
            XNode::Namespace(..) => XType::Namespace,
            XNode::Node(s) => match self.nd(s).kind {
                NodeKind::Element => XType::Element,
                NodeKind::Comment => XType::Comment,
                NodeKind::Pi => XType::Pi,
                NodeKind::Entity => XType::EntityRef,
            },
        }
    }

    pub fn is_element(&self, x: XNode) -> bool {
        matches!(x, XNode::Node(s) if self.nd(s).kind == NodeKind::Element)
    }

    pub fn vdoc(&self, x: XNode) -> u32 {
        match x {
            XNode::Doc(v) => v,
            XNode::Node(s) | XNode::Text(s, _) | XNode::Attr(s, _) | XNode::Namespace(s, ..) => {
                self.nd(s).vdoc
            }
        }
    }

    fn has_text(&self, s: u32) -> bool {
        self.nd(s).kind == NodeKind::Element && self.doc.has_text(s)
    }

    fn after(&self, s: u32) -> Option<XNode> {
        let n = self.nd(s);
        if self.doc.has_tail(s) {
            return Some(XNode::Text(s, true));
        }
        (n.next != NIL).then_some(XNode::Node(n.next))
    }

    fn last_of(&self, s: u32) -> XNode {
        if self.doc.has_tail(s) {
            XNode::Text(s, true)
        } else {
            XNode::Node(s)
        }
    }

    /// First node of the document's top-level chain.
    pub fn doc_children(&self, v: u32) -> Option<XNode> {
        let head = self.doc.head;
        if head != NIL && self.nd(head).vdoc == v && self.nd(head).top {
            return Some(XNode::Node(head));
        }
        self.doc.slots.iter().enumerate().find_map(|(i, slot)| {
            let n = &slot.node;
            (slot.generation % 2 == 0 && n.top && n.vdoc == v && n.prev == NIL)
                .then_some(XNode::Node(i as u32))
        })
    }

    pub fn doc_root_element(&self, v: u32) -> Option<XNode> {
        let mut cur = self.doc_children(v);
        while let Some(x) = cur {
            if self.is_element(x) {
                return Some(x);
            }
            cur = self.next(x);
        }
        None
    }

    /// libxml2 `->children`. Entity references are leaves here (see DIV entry on entities).
    pub fn first_child(&self, x: XNode) -> Option<XNode> {
        match x {
            XNode::Doc(v) => self.doc_children(v),
            XNode::Node(s) => {
                let n = self.nd(s);
                if n.kind != NodeKind::Element {
                    return None;
                }
                if self.doc.has_text(s) {
                    return Some(XNode::Text(s, false));
                }
                (n.first != NIL).then_some(XNode::Node(n.first))
            }
            _ => None,
        }
    }

    pub fn last_child(&self, x: XNode) -> Option<XNode> {
        match x {
            XNode::Doc(v) => {
                let mut cur = self.doc_children(v)?;
                while let Some(n) = self.next(cur) {
                    cur = n;
                }
                Some(cur)
            }
            XNode::Node(s) => {
                let n = self.nd(s);
                if n.kind != NodeKind::Element {
                    return None;
                }
                if n.last != NIL {
                    return Some(self.last_of(n.last));
                }
                self.doc.has_text(s).then_some(XNode::Text(s, false))
            }
            _ => None,
        }
    }

    pub fn next(&self, x: XNode) -> Option<XNode> {
        match x {
            XNode::Doc(_) | XNode::Namespace(..) => None,
            XNode::Node(s) => self.after(s),
            XNode::Text(s, false) => {
                let f = self.nd(s).first;
                (f != NIL).then_some(XNode::Node(f))
            }
            XNode::Text(s, true) => {
                let n = self.nd(s).next;
                (n != NIL).then_some(XNode::Node(n))
            }
            XNode::Attr(s, i) => {
                ((i as usize + 1) < self.doc.attrs_of(s).len()).then_some(XNode::Attr(s, i + 1))
            }
        }
    }

    pub fn prev(&self, x: XNode) -> Option<XNode> {
        match x {
            XNode::Doc(_) | XNode::Namespace(..) => None,
            XNode::Node(s) => {
                let n = self.nd(s);
                if n.prev != NIL {
                    return Some(self.last_of(n.prev));
                }
                (n.parent != NIL && self.has_text(n.parent)).then_some(XNode::Text(n.parent, false))
            }
            XNode::Text(_, false) => None,
            XNode::Text(s, true) => Some(XNode::Node(s)),
            XNode::Attr(s, i) => (i > 0).then(|| XNode::Attr(s, i - 1)),
        }
    }

    /// libxml2 `->parent`: the document node for top-level nodes, NULL for a removed subtree.
    pub fn parent(&self, x: XNode) -> Option<XNode> {
        match x {
            XNode::Doc(_) => None,
            XNode::Text(s, false) | XNode::Attr(s, _) | XNode::Namespace(s, ..) => {
                Some(XNode::Node(s))
            }
            XNode::Node(s) | XNode::Text(s, true) => {
                let n = self.nd(s);
                if n.parent != NIL {
                    Some(XNode::Node(n.parent))
                } else if n.top {
                    Some(XNode::Doc(n.vdoc))
                } else {
                    None
                }
            }
        }
    }

    pub fn first_attr(&self, x: XNode) -> Option<XNode> {
        match x {
            XNode::Node(s) if !self.doc.attrs_of(s).is_empty() => Some(XNode::Attr(s, 0)),
            _ => None,
        }
    }

    /// The in-scope namespaces of `owner` as the axis lists them: the implicit `xml` binding,
    /// then the declarations in reverse order (lxml's `nsmap` without its own `xml` entry).
    pub fn namespace_list(&self, owner: u32) -> std::rc::Rc<NamespaceList> {
        if let Some((cached, list)) = &*self.ns_cache.borrow()
            && *cached == owner
        {
            return list.clone();
        }
        let list = std::rc::Rc::new(self.build_namespace_list(owner));
        *self.ns_cache.borrow_mut() = Some((owner, list.clone()));
        list
    }

    fn build_namespace_list(&self, owner: u32) -> NamespaceList {
        #[cfg(test)]
        LISTS_BUILT.with(|n| n.set(n.get() + 1));
        let mut declarations = self.doc.nsmap_lxml(self.id(owner)).unwrap_or_default();
        declarations.retain(|(prefix, _)| *prefix != Some(Atom::XML));
        declarations.reverse();
        std::iter::once((Some(Atom::XML), Atom::XML_NS))
            .chain(declarations)
            .collect()
    }

    /// The prefix and URI of the namespace node at `pos` of `owner`'s axis.
    pub fn namespace_decl(&self, owner: u32, pos: u32) -> Option<(Option<Atom>, Atom)> {
        self.namespace_list(owner).get(pos as usize).cloned()
    }

    pub fn text_of<'a>(&'a self, x: &'a XNode) -> std::borrow::Cow<'a, str> {
        std::borrow::Cow::Borrowed(match x {
            XNode::Text(s, false) => self.doc.text_of(*s).unwrap_or(""),
            XNode::Text(s, true) => self.doc.tail_of(*s).unwrap_or(""),
            XNode::Attr(s, i) => self.doc.attrs_of(*s)[*i as usize].value.as_str(),
            XNode::Namespace(owner, pos) => {
                return std::borrow::Cow::Owned(
                    self.namespace_decl(*owner, *pos)
                        .map_or_else(String::new, |(_, uri)| uri.as_str().to_owned()),
                );
            }
            XNode::Node(s) => match self.nd(*s).kind {
                NodeKind::Comment | NodeKind::Pi => self.doc.text_of(*s).unwrap_or(""),
                _ => "",
            },
            XNode::Doc(_) => "",
        })
    }

    /// `xmlNodeGetContent`, bounded so entity expansion cannot exhaust memory.
    pub fn try_content(&self, x: XNode, max_bytes: usize) -> Result<String, ()> {
        let mut budget = ContentBudget {
            bytes_left: max_bytes,
            work_left: max_bytes.saturating_mul(2).max(1_000_000),
        };
        match self.kind(x) {
            XType::Text | XType::Attribute | XType::Namespace | XType::Comment | XType::Pi => {
                let mut out = String::new();
                budget.push_str(&mut out, &self.text_of(&x))?;
                Ok(out)
            }
            XType::EntityRef => {
                let mut out = String::new();
                if let XNode::Node(s) = x {
                    self.entity_text(self.nd(s).name.local().as_str(), &mut out, 0, &mut budget)?;
                }
                Ok(out)
            }
            XType::Element | XType::Document => {
                let mut out = String::new();
                self.child_content(x, &mut out, &mut budget)?;
                Ok(out)
            }
        }
    }

    /// `xmlBufGetChildContent`, iterative: API-built trees can be deeper than the stack.
    fn child_content(
        &self,
        x: XNode,
        out: &mut String,
        budget: &mut ContentBudget,
    ) -> Result<(), ()> {
        let mut cur = self.first_child(x);
        while let Some(c) = cur {
            match self.kind(c) {
                XType::Text => budget.push_str(out, &self.text_of(&c))?,
                XType::EntityRef => {
                    if let XNode::Node(s) = c {
                        self.entity_text(self.nd(s).name.local().as_str(), out, 0, budget)?;
                    }
                }
                _ => {}
            }
            if self.kind(c) == XType::Element
                && let Some(first) = self.first_child(c)
            {
                cur = Some(first);
                continue;
            }
            let mut n = c;
            cur = loop {
                if let Some(next) = self.next(n) {
                    break Some(next);
                }
                match self.parent(n) {
                    Some(p) if p != x => n = p,
                    _ => break None,
                }
            };
        }
        Ok(())
    }

    /// Text content of an internal entity's replacement text, nested entities expanded.
    fn entity_text(
        &self,
        name: &str,
        out: &mut String,
        depth: u32,
        budget: &mut ContentBudget,
    ) -> Result<(), ()> {
        if depth > 20 {
            return Ok(());
        }
        let Some(value) = self.doc.entities.get(name) else {
            return Ok(());
        };
        let v: &str = value;
        budget.charge_work(20 + v.len())?;
        let b = v.as_bytes();
        let mut i = 0;
        while i < b.len() {
            if v[i..].starts_with("<!--") {
                i = v[i..].find("-->").map_or(b.len(), |e| i + e + 3);
            } else if v[i..].starts_with("<?") {
                i = v[i..].find("?>").map_or(b.len(), |e| i + e + 2);
            } else if v[i..].starts_with("<![CDATA[") {
                let start = i + 9;
                let end = v[start..].find("]]>").map_or(b.len(), |e| start + e);
                budget.push_str(out, &v[start..end])?;
                i = (end + 3).min(b.len());
            } else if b[i] == b'<' {
                let mut q = 0u8;
                i += 1;
                while i < b.len() {
                    let c = b[i];
                    if q != 0 {
                        if c == q {
                            q = 0;
                        }
                    } else if c == b'"' || c == b'\'' {
                        q = c;
                    } else if c == b'>' {
                        break;
                    }
                    i += 1;
                }
                i += 1;
            } else if b[i] == b'&' {
                let Some(end) = v[i..].find(';').map(|e| i + e) else {
                    budget.push_char(out, '&')?;
                    i += 1;
                    continue;
                };
                let r = &v[i + 1..end];
                if let Some(num) = r.strip_prefix('#') {
                    let code = match num.strip_prefix('x') {
                        Some(h) => u32::from_str_radix(h, 16).ok(),
                        None => num.parse::<u32>().ok(),
                    };
                    if let Some(c) = code.and_then(char::from_u32) {
                        budget.push_char(out, c)?;
                    }
                } else {
                    match r {
                        "lt" => budget.push_char(out, '<')?,
                        "gt" => budget.push_char(out, '>')?,
                        "amp" => budget.push_char(out, '&')?,
                        "apos" => budget.push_char(out, '\'')?,
                        "quot" => budget.push_char(out, '"')?,
                        _ => self.entity_text(r, out, depth + 1, budget)?,
                    }
                }
                i = end + 1;
            } else {
                let ch = v[i..].chars().next().unwrap_or('\0');
                budget.push_char(out, ch)?;
                i += ch.len_utf8();
            }
        }
        Ok(())
    }

    /// `xmlXPathNodeValHash`: the first two bytes of the string value, as libxml2 computes it
    /// (entity references and their content are skipped).
    pub fn val_hash(&self, x: XNode) -> u32 {
        fn two(s: &[u8]) -> u32 {
            match s {
                [] => 0,
                [a] => *a as u32,
                [a, b, ..] => *a as u32 + ((*b as u32) << 8),
            }
        }
        let mut node = x;
        if let XNode::Doc(v) = x {
            match self.doc_root_element(v).or_else(|| self.doc_children(v)) {
                Some(n) => node = n,
                None => return 0,
            }
        }
        match self.kind(node) {
            XType::Comment | XType::Pi | XType::Text | XType::Namespace => {
                return two(self.text_of(&node).as_bytes());
            }
            XType::Attribute => {
                let XNode::Attr(s, i) = node else { return 0 };
                let a = &self.doc.attrs_of(s)[i as usize];
                return match &a.raw {
                    None => two(a.value.as_bytes()),
                    Some(raw) => attr_raw_hash(raw),
                };
            }
            XType::Element => {}
            _ => return 0,
        }
        let mut len = 2;
        let mut ret = 0u32;
        let mut tmp = self.first_child(node);
        while let Some(t) = tmp {
            if self.kind(t) == XType::Text {
                let text = self.text_of(&t);
                let s = text.as_bytes();
                if !s.is_empty() {
                    if len == 1 {
                        return ret + ((s[0] as u32) << 8);
                    }
                    if s.len() == 1 {
                        len = 1;
                        ret = s[0] as u32;
                    } else {
                        return two(s);
                    }
                }
            }
            if self.kind(t) == XType::Element
                && let Some(c) = self.first_child(t)
            {
                tmp = Some(c);
                continue;
            }
            if t == node {
                break;
            }
            if let Some(n) = self.next(t) {
                tmp = Some(n);
                continue;
            }
            let mut up = Some(t);
            tmp = None;
            while let Some(u) = up {
                up = self.parent(u);
                match up {
                    None => break,
                    Some(p) if p == node => break,
                    Some(p) => {
                        if let Some(n) = self.next(p) {
                            tmp = Some(n);
                            break;
                        }
                    }
                }
            }
        }
        ret
    }

    /// `xmlXPathCmpNodesExt` (elements carry no sort index under lxml): 1 if `a` comes
    /// first, -1 if `b` does, 0 if equal, -2 if the nodes share no root.
    pub fn cmp(&self, a: XNode, b: XNode) -> i32 {
        if a == b {
            return 0;
        }
        // libxml2 2.14 `xmlXPathCmpNodesExt` answers 1 for any pair with a namespace node,
        // whichever side it is on ("TODO: why do we return 1 for namespace nodes?"); the sort
        // then reads "comes first" both ways.
        if matches!(a, XNode::Namespace(..)) || matches!(b, XNode::Namespace(..)) {
            return 1;
        }
        let (mut n1, mut n2) = (a, b);
        let (mut p1, mut p2) = (0, 0);
        let mut misc = false;
        if let XNode::Attr(s, _) = a {
            p1 = 2;
            n1 = XNode::Node(s);
            misc = true;
        }
        if let XNode::Attr(s, _) = b {
            p2 = 2;
            n2 = XNode::Node(s);
            misc = true;
        }
        if misc && n1 == n2 {
            if p1 == p2 {
                let mut cur = self.prev(b);
                while let Some(c) = cur {
                    if c == a {
                        return 1;
                    }
                    cur = self.prev(c);
                }
                return -1;
            }
            return if p1 < p2 { 1 } else { -1 };
        }
        if Some(n1) == self.prev(n2) {
            return 1;
        }
        if Some(n1) == self.next(n2) {
            return -1;
        }
        let mut depth2 = 0;
        let mut cur = n2;
        while let Some(p) = self.parent(cur) {
            if p == n1 {
                return 1;
            }
            depth2 += 1;
            cur = p;
        }
        let root = cur;
        let mut depth1 = 0;
        cur = n1;
        while let Some(p) = self.parent(cur) {
            if p == n2 {
                return -1;
            }
            depth1 += 1;
            cur = p;
        }
        if root != cur {
            return -2;
        }
        while depth1 > depth2 {
            depth1 -= 1;
            n1 = self.parent(n1).unwrap_or(n1);
        }
        while depth2 > depth1 {
            depth2 -= 1;
            n2 = self.parent(n2).unwrap_or(n2);
        }
        while self.parent(n1) != self.parent(n2) {
            match (self.parent(n1), self.parent(n2)) {
                (Some(x), Some(y)) => {
                    n1 = x;
                    n2 = y;
                }
                _ => return -2,
            }
        }
        if Some(n1) == self.prev(n2) {
            return 1;
        }
        if Some(n1) == self.next(n2) {
            return -1;
        }
        let mut c = self.next(n1);
        while let Some(x) = c {
            if x == n2 {
                return 1;
            }
            c = self.next(x);
        }
        -1
    }

    fn top_of(&self, mut x: XNode) -> XNode {
        while let Some(p) = self.parent(x) {
            x = p;
        }
        x
    }

    /// `xmlXPathNodeSetSort`: libxml2's timsort with `wrap_cmp`. A large set inside one tree,
    /// where the comparator is a total order, is ranked by one walk of that tree instead,
    /// which sorts it identically without the comparator's per-pair walks.
    pub fn sort(&self, set: &mut [XNode]) {
        if set.len() < 2 {
            return;
        }
        if self.in_order(set) {
            return;
        }
        if set.len() > 32 && self.sort_by_walk(set) {
            return;
        }
        // The libxml-compatible sorter requires Copy values; sort indices so owning
        // namespace atoms stay alive and the comparator sees the identical sequence.
        let mut order: Vec<usize> = (0..set.len()).collect();
        super::timsort::tim_sort(&mut order, |x, y| {
            let r = self.cmp(set[x], set[y]);
            if r == -2 { -2 } else { -r }
        });
        let original = set.to_vec();
        for (dest, index) in set.iter_mut().zip(order) {
            *dest = original[index];
        }
    }

    /// Every pair of neighbours is in document order, so the sorter would leave the set as it is:
    /// a descendant scan answers this way. A namespace node answers 1 against anything and
    /// proves nothing.
    fn in_order(&self, set: &[XNode]) -> bool {
        set.windows(2).all(|w| self.follows(w[0], w[1]))
    }

    /// `b` follows `a` in document order, which the links of the two nodes alone show: a sibling
    /// after it, or its first child. Anything else is not decided here (the answer is then "no",
    /// and the sorter ranks the set), so the check never climbs a tree.
    fn follows(&self, a: XNode, b: XNode) -> bool {
        match (a, b) {
            (XNode::Node(x), XNode::Node(y)) => {
                let n = self.nd(x);
                n.next == y || (n.kind == NodeKind::Element && n.first == y)
            }
            _ => false,
        }
    }

    /// Ranks a large set by one walk of its tree and sorts it by rank; false when a node of the
    /// set is not in the tree of the first, which the comparator-based sort then orders.
    fn sort_by_walk(&self, set: &mut [XNode]) -> bool {
        const NONE: u32 = u32::MAX;
        const WANTED: u32 = u32::MAX - 1;
        // A namespace node is ordered by the comparator, whatever its owner's rank.
        if set.iter().any(|x| matches!(x, XNode::Namespace(..))) {
            return false;
        }
        // A result small beside its arena keeps its ranks in a map, not in a slot vector.
        let dense = self.doc.slots.len() <= 64 * set.len() + 4096;
        let mut ranks = if dense {
            vec![NONE; self.doc.slots.len()]
        } else {
            Vec::new()
        };
        let mut others: FxHashMap<XNode, u32> = FxHashMap::default();
        let mut wanted = 0usize;
        for &x in set.iter() {
            match x {
                XNode::Node(s) if dense => {
                    if ranks[s as usize] == NONE {
                        ranks[s as usize] = WANTED;
                        wanted += 1;
                    }
                }
                XNode::Node(_) => {
                    if others.insert(x, NONE).is_none() {
                        wanted += 1;
                    }
                }
                other => {
                    if others.insert(other, NONE).is_none() {
                        wanted += 1;
                    }
                }
            }
        }
        let root = self.top_of(set[0]);
        let (mut found, mut at) = (0usize, 0u32);
        self.walk(root, &mut |x| {
            match x {
                XNode::Node(s) if dense => {
                    if ranks[s as usize] == WANTED {
                        ranks[s as usize] = at;
                        found += 1;
                    }
                }
                other => {
                    if let Some(rank) = others.get_mut(&other) {
                        *rank = at;
                        found += 1;
                    }
                }
            }
            at += 1;
            found < wanted
        });
        if found != wanted {
            return false;
        }
        set.sort_by_key(|x| match x {
            XNode::Node(s) if dense => ranks[*s as usize],
            other => others[other],
        });
        true
    }

    /// Visits `root`, its attributes and everything below it in document order, as long as `f`
    /// says to go on.
    fn walk(&self, root: XNode, f: &mut dyn FnMut(XNode) -> bool) {
        let mut cur = root;
        loop {
            if !f(cur) {
                return;
            }
            let mut a = self.first_attr(cur);
            while let Some(at) = a {
                if !f(at) {
                    return;
                }
                a = self.next(at);
            }
            if let Some(child) = self.first_child(cur) {
                cur = child;
                continue;
            }
            loop {
                if cur == root {
                    return;
                }
                if let Some(next) = self.next(cur) {
                    cur = next;
                    break;
                }
                match self.parent(cur) {
                    Some(parent) if parent != root => cur = parent,
                    _ => return,
                }
            }
        }
    }
}

/// Hash of an attribute whose children are text and entity-reference nodes: only text
/// children count, as `xmlXPathNodeValHash` walks them.
fn attr_raw_hash(raw: &str) -> u32 {
    let mut len = 2;
    let mut ret = 0u32;
    for seg in raw_text_segments(raw) {
        let s = seg.as_bytes();
        if s.is_empty() {
            continue;
        }
        if len == 1 {
            return ret + ((s[0] as u32) << 8);
        }
        if s.len() == 1 {
            len = 1;
            ret = s[0] as u32;
        } else {
            return s[0] as u32 + ((s[1] as u32) << 8);
        }
    }
    ret
}

/// Text segments between general-entity references of a serialized attribute value.
fn raw_text_segments(raw: &str) -> Vec<String> {
    let mut out = vec![String::new()];
    let mut rest = raw;
    while let Some(i) = rest.find('&') {
        if let Some(s) = out.last_mut() {
            s.push_str(&rest[..i]);
        }
        let after = &rest[i + 1..];
        let end = after.find(';').unwrap_or(after.len());
        let r = &after[..end];
        let lit = match r {
            "lt" => Some('<'),
            "gt" => Some('>'),
            "amp" => Some('&'),
            "apos" => Some('\''),
            "quot" => Some('"'),
            _ => r.strip_prefix('#').and_then(|n| {
                let c = match n.strip_prefix('x') {
                    Some(h) => u32::from_str_radix(h, 16).ok(),
                    None => n.parse().ok(),
                };
                c.and_then(char::from_u32)
            }),
        };
        match lit {
            Some(c) => {
                if let Some(s) = out.last_mut() {
                    s.push(c);
                }
            }
            None => out.push(String::new()),
        }
        rest = &after[(end + 1).min(after.len())..];
    }
    if let Some(s) = out.last_mut() {
        s.push_str(rest);
    }
    out
}
