//! The edits a slide operation makes inside XML parts: link removal, the presentation's lists,
//! show settings, cached inventories and layout ids.

use rustc_hash::FxHashSet;

use super::SlideError;
use crate::qn;
use crate::xml::walk::next_node;
use crate::xml::{Document, NodeId, NodeKind, QName};

const A_NS: &str = "http://schemas.openxmlformats.org/drawingml/2006/main";
const R_NS: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const EP_NS: &str = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties";
const P_NS: &str = "http://schemas.openxmlformats.org/presentationml/2006/main";
const CUSTOM_SHOW_ACTION: &str = "ppaction://customshow";

fn parse(bytes: &[u8]) -> Result<Document, SlideError> {
    Ok(Document::parse_part(bytes)?)
}

fn elements(doc: &Document, root: NodeId) -> Result<Vec<NodeId>, SlideError> {
    let mut out = Vec::new();
    let mut cur = root;
    loop {
        if doc.kind(cur)? == NodeKind::Element {
            out.push(cur);
        }
        match next_node(doc, root, cur)? {
            Some(next) => cur = next,
            None => return Ok(out),
        }
    }
}

fn is_link_element(name: &QName) -> bool {
    name.ns_ref().is_some_and(|ns| ns.uri() == A_NS)
        && matches!(
            name.local_ref().as_str(),
            "hlinkClick" | "hlinkHover" | "hlinkMouseOver"
        )
}

/// What to change in one part.
#[derive(Default)]
pub(super) struct Edit<'a> {
    pub drop_rids: Option<&'a FxHashSet<String>>,
    pub strip_custom_show: bool,
    pub layout_ids: Option<&'a [u32]>,
}

/// The part with its links to dropped relationships removed and, for a master, its layout ids
/// replaced; `None` when nothing changes.
pub(super) fn edit_part(bytes: &[u8], edit: &Edit<'_>) -> Result<Option<Vec<u8>>, SlideError> {
    let mut doc = parse(bytes)?;
    let root = doc.root();
    let all = elements(&doc, root)?;
    let mut changed = false;
    let r_id = QName::from_parts(Some(R_NS), "id");
    let action = QName::from_parts(None, "action");
    for &n in &all {
        if !is_link_element(&doc.name(n)?) {
            continue;
        }
        let by_rel = match (edit.drop_rids, doc.attr(n, &r_id)?) {
            (Some(rids), Some(rid)) => rids.contains(rid),
            _ => false,
        };
        let by_show = edit.strip_custom_show
            && doc
                .attr(n, &action)?
                .is_some_and(|a| a.starts_with(CUSTOM_SHOW_ACTION));
        if by_rel || by_show {
            doc.remove(n)?;
            changed = true;
        }
    }
    if let Some(rids) = edit.drop_rids.filter(|r| !r.is_empty()) {
        for n in elements(&doc, root)? {
            for attr in doc.attrs(n)? {
                if attr.name.ns_ref().is_some_and(|ns| ns.uri() == R_NS)
                    && rids.contains(attr.value.as_str())
                {
                    return Err(SlideError::Value(format!(
                        "a removed relationship {} is still used by {} in the part",
                        attr.value.as_str(),
                        doc.name(n)?.clark()
                    )));
                }
            }
        }
    }
    if let Some(ids) = edit.layout_ids {
        let list = doc.first_child_named(root, &qn!("p:sldLayoutIdLst"))?;
        let entries = match list {
            Some(list) => doc
                .children(list)?
                .filter(|&c| doc.name(c).is_ok_and(|q| q == qn!("p:sldLayoutId")))
                .collect(),
            None => Vec::new(),
        };
        if entries.len() != ids.len() {
            return Err(SlideError::Parse(
                "a slide master changed its layout list while it was planned".to_owned(),
            ));
        }
        for (entry, id) in entries.into_iter().zip(ids) {
            doc.set_attr(entry, QName::from_parts(None, "id"), &id.to_string())?;
        }
        changed = true;
    }
    Ok(changed.then(|| doc.to_bytes()))
}

/// How many layouts a master lists.
pub(super) fn layout_count(bytes: &[u8]) -> Result<usize, SlideError> {
    let doc = parse(bytes)?;
    let root = doc.root();
    let Some(list) = doc.first_child_named(root, &qn!("p:sldLayoutIdLst"))? else {
        return Ok(0);
    };
    let mut count = 0;
    for c in doc.children(list)? {
        if doc.name(c)? == qn!("p:sldLayoutId") {
            count += 1;
        }
    }
    Ok(count)
}

pub(super) struct ListItem {
    pub id: Option<String>,
    pub rid: String,
}

/// The `p:sldId`, `p:sldMasterId` or `p:notesMasterId` children of `list`.
fn list_items(
    doc: &Document,
    list: Option<NodeId>,
    child: &QName,
) -> Result<Vec<ListItem>, SlideError> {
    let Some(list) = list else {
        return Ok(Vec::new());
    };
    let mut out = Vec::new();
    for c in doc.children(list)? {
        if doc.kind(c)? != NodeKind::Element || doc.name(c)? != *child {
            continue;
        }
        let rid = doc
            .attr(c, &qn!("r:id"))?
            .ok_or_else(|| {
                SlideError::Parse(format!("{} has no r:id", child.local_ref().as_str()))
            })?
            .to_owned();
        let id = doc
            .attr(c, &QName::from_parts(None, "id"))?
            .map(str::to_owned);
        out.push(ListItem { id, rid });
    }
    Ok(out)
}

pub(super) struct PresentationLists {
    pub slides: Vec<ListItem>,
    pub masters: Vec<ListItem>,
    pub slide_size: Option<(String, String)>,
    pub notes_size: Option<(String, String)>,
    pub has_custom_shows: bool,
    pub has_extensions: bool,
}

fn size_of(
    doc: &Document,
    root: NodeId,
    q: &QName,
) -> Result<Option<(String, String)>, SlideError> {
    let Some(el) = doc.first_child_named(root, q)? else {
        return Ok(None);
    };
    let get = |name: &str| -> Result<String, SlideError> {
        let text = doc
            .attr(el, &QName::from_parts(None, name))?
            .unwrap_or_default();
        // one form per number, as python-pptx's `int()` reads them
        Ok(text
            .trim()
            .parse::<i64>()
            .map_or_else(|_| text.to_owned(), |n| n.to_string()))
    };
    Ok(Some((get("cx")?, get("cy")?)))
}

pub(super) fn read_presentation(bytes: &[u8]) -> Result<PresentationLists, SlideError> {
    let doc = parse(bytes)?;
    let root = doc.root();
    if doc.name(root)? != qn!("p:presentation") {
        return Err(SlideError::Parse(
            "the presentation part is not a p:presentation".to_owned(),
        ));
    }
    let list = |q: QName| doc.first_child_named(root, &q);
    Ok(PresentationLists {
        slides: list_items(&doc, list(qn!("p:sldIdLst"))?, &qn!("p:sldId"))?,
        masters: list_items(&doc, list(qn!("p:sldMasterIdLst"))?, &qn!("p:sldMasterId"))?,
        slide_size: size_of(&doc, root, &qn!("p:sldSz"))?,
        notes_size: size_of(&doc, root, &qn!("p:notesSz"))?,
        has_custom_shows: list(qn!("p:custShowLst"))?.is_some(),
        has_extensions: list(qn!("p:extLst"))?.is_some(),
    })
}

/// What the output presentation lists.
pub(super) struct PresentationEdit<'a> {
    pub masters: &'a [(String, String)],
    pub notes_master: Option<&'a str>,
    pub slides: &'a [(String, String)],
}

const AFTER_MASTERS: &[&str] = &[
    "notesMasterIdLst",
    "handoutMasterIdLst",
    "sldIdLst",
    "sldSz",
    "notesSz",
];
const AFTER_NOTES: &[&str] = &["handoutMasterIdLst", "sldIdLst", "sldSz", "notesSz"];
const AFTER_SLIDES: &[&str] = &["sldSz", "notesSz"];

fn p_names(names: &[&str]) -> Vec<QName> {
    names
        .iter()
        .map(|n| QName::from_parts(Some(P_NS), n))
        .collect()
}

fn set_list(
    doc: &mut Document,
    root: NodeId,
    list: &str,
    child: &str,
    entries: &[(String, String)],
    successors: &[&str],
) -> Result<(), SlideError> {
    let list_q = QName::from_parts(Some(P_NS), list);
    if entries.is_empty() {
        if let Some(old) = doc.first_child_named(root, &list_q)? {
            doc.remove(old)?;
        }
        return Ok(());
    }
    let node = doc.get_or_add(root, list_q, &p_names(successors))?;
    doc.clear(node, true)?;
    for (id, rid) in entries {
        let item = doc.create(QName::from_parts(Some(P_NS), child));
        if !id.is_empty() {
            doc.set_attr(item, QName::from_parts(None, "id"), id)?;
        }
        doc.set_attr(item, qn!("r:id"), rid)?;
        doc.append(node, item)?;
    }
    Ok(())
}

/// The presentation with its master, notes master and slide lists replaced, and without custom
/// shows and extensions.
pub(super) fn rewrite_presentation(
    bytes: &[u8],
    edit: &PresentationEdit<'_>,
) -> Result<Vec<u8>, SlideError> {
    let mut doc = parse(bytes)?;
    let root = doc.root();
    set_list(
        &mut doc,
        root,
        "sldMasterIdLst",
        "sldMasterId",
        edit.masters,
        AFTER_MASTERS,
    )?;
    let notes: Vec<(String, String)> = edit
        .notes_master
        .map(|rid| (String::new(), rid.to_owned()))
        .into_iter()
        .collect();
    set_list(
        &mut doc,
        root,
        "notesMasterIdLst",
        "notesMasterId",
        &notes,
        AFTER_NOTES,
    )?;
    set_list(
        &mut doc,
        root,
        "sldIdLst",
        "sldId",
        edit.slides,
        AFTER_SLIDES,
    )?;
    for name in ["custShowLst", "extLst"] {
        if let Some(old) = doc.first_child_named(root, &QName::from_parts(Some(P_NS), name))? {
            doc.remove(old)?;
        }
    }
    Ok(doc.to_bytes())
}

/// The show settings without a slide range or custom show; `None` when it holds neither.
pub(super) fn clear_show_range(bytes: &[u8]) -> Result<Option<Vec<u8>>, SlideError> {
    let mut doc = parse(bytes)?;
    let root = doc.root();
    let Some(show) = doc.first_child_named(root, &qn!("p:showPr"))? else {
        return Ok(None);
    };
    let mut changed = false;
    for name in ["sldRg", "custShow"] {
        if let Some(old) = doc.first_child_named(show, &QName::from_parts(Some(P_NS), name))? {
            doc.remove(old)?;
            changed = true;
        }
    }
    Ok(changed.then(|| doc.to_bytes()))
}

/// The extended properties without the cached slide inventory; `None` when it holds none.
pub(super) fn clear_inventory(bytes: &[u8]) -> Result<Option<Vec<u8>>, SlideError> {
    let mut doc = parse(bytes)?;
    let root = doc.root();
    let mut changed = false;
    for name in [
        "Slides",
        "Notes",
        "HiddenSlides",
        "TitlesOfParts",
        "HeadingPairs",
    ] {
        if let Some(old) = doc.first_child_named(root, &QName::from_parts(Some(EP_NS), name))? {
            doc.remove(old)?;
            changed = true;
        }
    }
    Ok(changed.then(|| doc.to_bytes()))
}

/// Each `a:tblStyle` of a table style list: its id and its serialised bytes.
pub(super) fn table_styles(bytes: &[u8]) -> Result<Vec<(String, Vec<u8>)>, SlideError> {
    let doc = parse(bytes)?;
    let root = doc.root();
    let mut out = Vec::new();
    for c in doc.children(root)? {
        if doc.kind(c)? != NodeKind::Element
            || doc.name(c)? != QName::from_parts(Some(A_NS), "tblStyle")
        {
            continue;
        }
        let id = doc
            .attr(c, &QName::from_parts(None, "styleId"))?
            .unwrap_or_default()
            .to_owned();
        let mut buf = Vec::new();
        doc.serialize_node(c, &mut buf)?;
        out.push((id, buf));
    }
    Ok(out)
}

/// The embedded fonts of a presentation: each typeface with the relationship ids of its faces,
/// by face name.
pub(super) type Faces<T> = Vec<(String, Vec<(String, T)>)>;

pub(super) fn embedded_fonts(bytes: &[u8]) -> Result<Faces<String>, SlideError> {
    let doc = parse(bytes)?;
    let root = doc.root();
    let Some(list) = doc.first_child_named(root, &qn!("p:embeddedFontLst"))? else {
        return Ok(Vec::new());
    };
    let mut out = Vec::new();
    for font in doc.children(list)? {
        if doc.kind(font)? != NodeKind::Element {
            continue;
        }
        let mut typeface = String::new();
        let mut faces = Vec::new();
        for c in doc.children(font)? {
            if doc.kind(c)? != NodeKind::Element {
                continue;
            }
            let name = doc.name(c)?;
            if name == qn!("p:font") {
                typeface = doc
                    .attr(c, &QName::from_parts(None, "typeface"))?
                    .unwrap_or_default()
                    .to_owned();
            } else if let Some(rid) = doc.attr(c, &qn!("r:id"))? {
                faces.push((name.local_ref().as_str().to_owned(), rid.to_owned()));
            }
        }
        out.push((typeface, faces));
    }
    Ok(out)
}

/// The `ds:itemID` of a custom XML properties part.
pub(super) fn item_id(bytes: &[u8]) -> Result<Option<String>, SlideError> {
    let doc = parse(bytes)?;
    let root = doc.root();
    Ok(doc
        .attrs(root)?
        .iter()
        .find(|a| a.name.local_ref().as_str() == "itemID")
        .map(|a| a.value.as_str().to_owned()))
}
