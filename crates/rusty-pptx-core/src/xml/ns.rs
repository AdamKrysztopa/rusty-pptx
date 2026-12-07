use super::name::{Atom, Ns};

pub const XML_NS: &str = "http://www.w3.org/XML/1998/namespace";
pub const XMLNS_NS: &str = "http://www.w3.org/2000/xmlns/";

/// `pptx.oxml.ns._nsmap`, in upstream order.
pub const NSMAP: &[(&str, &str)] = &[
    ("a", "http://schemas.openxmlformats.org/drawingml/2006/main"),
    (
        "c",
        "http://schemas.openxmlformats.org/drawingml/2006/chart",
    ),
    (
        "cp",
        "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    ),
    (
        "ct",
        "http://schemas.openxmlformats.org/package/2006/content-types",
    ),
    ("dc", "http://purl.org/dc/elements/1.1/"),
    ("dcmitype", "http://purl.org/dc/dcmitype/"),
    ("dcterms", "http://purl.org/dc/terms/"),
    (
        "ep",
        "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
    ),
    (
        "i",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
    ),
    (
        "m",
        "http://schemas.openxmlformats.org/officeDocument/2006/math",
    ),
    (
        "mo",
        "http://schemas.microsoft.com/office/mac/office/2008/main",
    ),
    ("mv", "urn:schemas-microsoft-com:mac:vml"),
    ("o", "urn:schemas-microsoft-com:office:office"),
    (
        "p",
        "http://schemas.openxmlformats.org/presentationml/2006/main",
    ),
    (
        "pd",
        "http://schemas.openxmlformats.org/drawingml/2006/presentationDrawing",
    ),
    (
        "pic",
        "http://schemas.openxmlformats.org/drawingml/2006/picture",
    ),
    (
        "pr",
        "http://schemas.openxmlformats.org/package/2006/relationships",
    ),
    (
        "r",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    ),
    (
        "sl",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout",
    ),
    ("v", "urn:schemas-microsoft-com:vml"),
    (
        "ve",
        "http://schemas.openxmlformats.org/markup-compatibility/2006",
    ),
    (
        "w",
        "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    ),
    ("w10", "urn:schemas-microsoft-com:office:word"),
    (
        "wne",
        "http://schemas.microsoft.com/office/word/2006/wordml",
    ),
    (
        "wp",
        "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    ),
    ("xsi", "http://www.w3.org/2001/XMLSchema-instance"),
];

pub fn uri_for_prefix(prefix: &str) -> Option<&'static str> {
    NSMAP.iter().find(|(p, _)| *p == prefix).map(|(_, u)| *u)
}

/// `pptx.oxml.ns.pfxmap`: the last prefix listed for a URI wins, as in the upstream dict.
pub fn prefix_for_uri(uri: &str) -> Option<&'static str> {
    NSMAP.iter().rev().find(|(_, u)| *u == uri).map(|(p, _)| *p)
}

/// A prefix -> namespace mapping in lxml `nsmap` order; `None` is the default namespace.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct NsMap(Vec<(Option<Atom>, Ns)>);

impl NsMap {
    pub fn new() -> NsMap {
        NsMap(Vec::new())
    }

    pub fn from_pairs<'a>(pairs: impl IntoIterator<Item = (Option<&'a str>, &'a str)>) -> NsMap {
        let mut m = NsMap::new();
        for (p, u) in pairs {
            if let Some(ns) = Ns::new(u) {
                m.insert(p.map(Atom::new), ns);
            }
        }
        m
    }

    /// Insert or replace the binding for `prefix`, keeping its original position.
    pub fn insert(&mut self, prefix: Option<Atom>, ns: Ns) {
        match self.0.iter_mut().find(|(p, _)| *p == prefix) {
            Some(slot) => slot.1 = ns,
            None => self.0.push((prefix, ns)),
        }
    }

    pub fn get(&self, prefix: Option<&str>) -> Option<Ns> {
        self.get_ref(prefix).cloned()
    }

    pub(crate) fn get_ref(&self, prefix: Option<&str>) -> Option<&Ns> {
        self.0
            .iter()
            .find(|(p, _)| p.as_ref().map(Atom::as_str) == prefix)
            .map(|(_, n)| n)
    }

    pub fn iter(&self) -> impl Iterator<Item = (Option<Atom>, Ns)> + '_ {
        self.0.iter().cloned()
    }

    pub(crate) fn iter_ref(&self) -> impl Iterator<Item = (&Option<Atom>, &Ns)> + '_ {
        self.0.iter().map(|(prefix, uri)| (prefix, uri))
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }
}
