//! `[Content_Types].xml`: `_ContentTypeMap` for reading, `_ContentTypesItem` for writing.

use rustc_hash::FxHashMap;

use super::constants::{DEFAULT_CONTENT_TYPES, ct};
use super::oxml::{CT_NS, child_elements, missing_member, required_attr};
use super::packuri::PackUri;
use crate::error::{Error, Result};
use crate::xml::{Document, QName};

/// Key and content type pairs, in key order.
pub type Pairs = Vec<(String, String)>;

pub struct ContentTypeMap {
    overrides: FxHashMap<String, String>,
    defaults: FxHashMap<String, String>,
}

impl ContentTypeMap {
    /// `_ContentTypeMap.from_xml`; keys are lowercased like `CaseInsensitiveDict`.
    pub fn from_xml(xml: &[u8]) -> Result<ContentTypeMap> {
        let doc = Document::parse_part(xml)?;
        let root = doc.root();
        if !is_types(&doc)? {
            return Err(missing_member(&doc, root, "override_lst"));
        }
        let override_q = QName::from_parts(Some(CT_NS), "Override");
        let default_q = QName::from_parts(Some(CT_NS), "Default");
        let mut overrides = FxHashMap::default();
        for o in child_elements(&doc, root, &override_q)? {
            let partname = required_attr(&doc, o, "PartName")?.to_lowercase();
            let content_type = required_attr(&doc, o, "ContentType")?.to_owned();
            overrides.insert(partname, content_type);
        }
        let mut defaults = FxHashMap::default();
        for d in child_elements(&doc, root, &default_q)? {
            let ext = required_attr(&doc, d, "Extension")?.to_lowercase();
            let content_type = required_attr(&doc, d, "ContentType")?.to_owned();
            defaults.insert(ext, content_type);
        }
        Ok(ContentTypeMap {
            overrides,
            defaults,
        })
    }

    /// The lowercased `(partname, content type)` overrides and `(extension, content type)`
    /// defaults, each sorted.
    pub fn into_pairs(self) -> (Pairs, Pairs) {
        let sorted = |m: FxHashMap<String, String>| {
            let mut v: Vec<(String, String)> = m.into_iter().collect();
            v.sort();
            v
        };
        (sorted(self.overrides), sorted(self.defaults))
    }

    /// `content_types[partname]`.
    pub fn get(&self, partname: &PackUri) -> Result<&str> {
        if let Some(c) = self.overrides.get(&partname.to_lowercase()) {
            return Ok(c);
        }
        if let Some(c) = self.defaults.get(&partname.ext().to_lowercase()) {
            return Ok(c);
        }
        Err(Error::Key(format!(
            "no content-type for partname '{partname}' in [Content_Types].xml"
        )))
    }
}

fn is_types(doc: &Document) -> Result<bool> {
    Ok(doc.name(doc.root())? == QName::from_parts(Some(CT_NS), "Types"))
}

/// `_ContentTypesItem._xml` serialized: Defaults sorted by extension, then Overrides sorted
/// by partname.
pub fn xml_for<'a>(
    parts: impl IntoIterator<Item = (&'a PackUri, Option<&'a str>)>,
) -> Result<Vec<u8>> {
    let mut defaults: Vec<(String, &str)> = vec![
        ("rels".into(), ct::OPC_RELATIONSHIPS),
        ("xml".into(), ct::XML),
    ];
    let mut overrides: Vec<(&str, &str)> = Vec::new();
    let mut override_at: FxHashMap<&str, usize> = FxHashMap::default();
    for (partname, content_type) in parts {
        let content_type = content_type.ok_or_else(|| {
            Error::Type("value must be a string, got <class 'NoneType'>".to_owned())
        })?;
        let ext = partname.ext();
        let lower = ext.to_lowercase();
        if DEFAULT_CONTENT_TYPES
            .iter()
            .any(|(e, c)| *e == lower && *c == content_type)
        {
            match defaults.iter_mut().find(|(e, _)| *e == lower) {
                Some(slot) => slot.1 = content_type,
                None => defaults.push((lower, content_type)),
            }
        } else {
            match override_at.get(partname.as_str()) {
                Some(&i) => overrides[i].1 = content_type,
                None => {
                    override_at.insert(partname.as_str(), overrides.len());
                    overrides.push((partname.as_str(), content_type));
                }
            }
        }
    }
    defaults.sort();
    overrides.sort();
    let mut out = Vec::with_capacity(256 + 160 * overrides.len());
    out.extend_from_slice(super::oxml::XML_DECL);
    out.extend_from_slice(b"<Types xmlns=\"");
    out.extend_from_slice(CT_NS.as_bytes());
    out.extend_from_slice(b"\">");
    for (ext, content_type) in &defaults {
        out.extend_from_slice(b"<Default Extension=\"");
        super::oxml::escape_attr(ext, &mut out)?;
        out.extend_from_slice(b"\" ContentType=\"");
        super::oxml::escape_attr(content_type, &mut out)?;
        out.extend_from_slice(b"\"/>");
    }
    for (partname, content_type) in &overrides {
        out.extend_from_slice(b"<Override PartName=\"");
        super::oxml::escape_attr(partname, &mut out)?;
        out.extend_from_slice(b"\" ContentType=\"");
        super::oxml::escape_attr(content_type, &mut out)?;
        out.extend_from_slice(b"\"/>");
    }
    out.extend_from_slice(b"</Types>");
    Ok(out)
}
