//! The DOCTYPE declaration and its internal subset, checked as libxml2 does without loading
//! any external subset (lxml `load_dtd=False`). Only what changes parsing is kept: entities,
//! element content types (for blank removal), non-CDATA attribute types (value normalization)
//! and defaulted namespace declarations.

use rustc_hash::{FxHashMap, FxHashSet};

use super::conform::{PResult, is_pubid_char};
use super::parse::{
    ENTITY_FIXED_COST, MAX_INPUTS, NESTING, Parser, normalize_eol, string_char_ref,
};
use super::{Doctype, NIL};

pub(crate) const DISCARD: u32 = NIL - 1;

#[derive(Clone, Debug)]
pub(crate) enum EntityKind {
    Internal(String),
    External,
    Unparsed,
}

#[derive(Clone, Debug)]
pub(crate) struct Entity {
    pub kind: EntityKind,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum ElemType {
    Empty,
    Any,
    Mixed,
    Element,
}

#[derive(Default)]
pub(crate) struct Dtd {
    pub general: FxHashMap<String, Entity>,
    params: FxHashMap<String, EntityKind>,
    pub elements: FxHashMap<String, ElemType>,
    attr_seen: FxHashSet<(String, String)>,
    special: FxHashSet<(String, String)>,
    /// Prefixed attributes with a default value, per element. libxml2 resolves their
    /// prefixes on every such element although lxml leaves them out of the tree.
    prefixed_defaults: FxHashMap<String, Vec<(String, String)>>,
    notations: FxHashSet<String>,
    /// The attributes each element declares with type ID.
    ids: FxHashMap<String, Vec<String>>,
    ns_default: FxHashMap<String, Vec<(Option<String>, String)>>,
    pub has_external_subset: bool,
    pub has_perefs: bool,
}

impl Dtd {
    /// No declaration that changes how elements are parsed.
    pub(crate) fn is_inert(&self) -> bool {
        self.elements.is_empty()
            && self.special.is_empty()
            && self.ns_default.is_empty()
            && self.prefixed_defaults.is_empty()
    }

    pub(crate) fn is_special_attr(&self, elem: &str, prefix: Option<&str>, local: &str) -> bool {
        if self.special.is_empty() {
            return false;
        }
        let attr = match prefix {
            Some(p) => format!("{p}:{local}"),
            None => local.to_owned(),
        };
        self.special.contains(&(elem.to_owned(), attr))
    }

    pub(crate) fn is_id_attr(&self, elem: &str, prefix: Option<&str>, local: &str) -> bool {
        let Some(ids) = self.ids.get(elem) else {
            return false;
        };
        ids.iter().any(|id| match prefix {
            Some(p) => id
                .strip_prefix(p)
                .and_then(|rest| rest.strip_prefix(':'))
                .is_some_and(|l| l == local),
            None => id == local,
        })
    }

    pub(crate) fn prefixed_defaults(&self, elem: &str) -> &[(String, String)] {
        self.prefixed_defaults.get(elem).map_or(&[], Vec::as_slice)
    }

    pub(crate) fn ns_defaults(&self, elem: &str) -> Vec<(Option<String>, String)> {
        if self.ns_default.is_empty() {
            return Vec::new();
        }
        self.ns_default.get(elem).cloned().unwrap_or_default()
    }
}

const PREDEFINED: [(&str, char); 5] = [
    ("lt", '<'),
    ("gt", '>'),
    ("amp", '&'),
    ("apos", '\''),
    ("quot", '"'),
];

fn dtd_name_at(ps: &mut Parser<'_, '_>, p: usize) -> PResult<usize> {
    let n = ps.name_at(p)?;
    if n > super::conform::MAX_NAME_LEN {
        return Err(ps.fatal("Name too long: Name", p + n));
    }
    Ok(n)
}

/// `<!DOCTYPE` at `p`; returns the offset after the closing `>`.
pub(crate) fn doctype(ps: &mut Parser<'_, '_>, p: usize) -> PResult<usize> {
    let mut p = p + 9;
    let q = ps.skip_blanks(p);
    if q == p {
        return Err(ps.fatal("Space required after 'DOCTYPE'", p));
    }
    let n = dtd_name_at(ps, q)?;
    if n == 0 {
        return Err(ps.fatal("xmlParseDocTypeDecl : no DOCTYPE name !", q));
    }
    let name = ps.text()[q..q + n].to_owned();
    p = ps.skip_blanks(q + n);
    let (public_id, system_id, q) = external_id(ps, p, true)?;
    if public_id.is_some() || system_id.is_some() {
        ps.cx().dtd.has_external_subset = true;
    }
    p = ps.skip_blanks(q);
    let internal = ps.at(p) == b'[';
    ps.set_doctype(Doctype {
        name,
        public_id,
        system_id,
        internal_subset: internal,
    });
    match ps.at(p) {
        b'[' => {
            p = ps.skip_blanks(p + 1);
            p = subset(ps, p, false)?;
            p = ps.skip_blanks(p + 1);
            if ps.at(p) != b'>' {
                return Err(ps.fatal("DOCTYPE improperly terminated", p));
            }
            Ok(p + 1)
        }
        b'>' => Ok(p + 1),
        _ => Err(ps.fatal("DOCTYPE improperly terminated", p)),
    }
}

/// intSubset: markup declarations, PE references and blanks up to `]` (or the end of a PE).
fn subset(ps: &mut Parser<'_, '_>, mut p: usize, in_pe: bool) -> PResult<usize> {
    loop {
        p = ps.skip_blanks(p);
        let c = ps.at(p);
        if in_pe && p >= ps.text().len() {
            return Ok(p);
        }
        if c == b']' && !in_pe {
            return Ok(p);
        }
        if ps.starts(p, "<!") || ps.starts(p, "<?") {
            p = markup_decl(ps, p)?;
        } else if c == b'%' {
            p = pe_reference(ps, p)?;
            ps.note_pe_blanks(p);
        } else {
            return Err(ps.fatal("Content error in the internal subset", p));
        }
    }
}

fn markup_decl(ps: &mut Parser<'_, '_>, p: usize) -> PResult<usize> {
    if ps.at(p + 1) == b'?' {
        return ps.pi(p, DISCARD);
    }
    if ps.starts(p, "<!ELEMENT") {
        element_decl(ps, p)
    } else if ps.starts(p, "<!ENTITY") {
        entity_decl(ps, p)
    } else if ps.starts(p, "<!ATTLIST") {
        attlist_decl(ps, p)
    } else if ps.starts(p, "<!NOTATION") {
        notation_decl(ps, p)
    } else if ps.starts(p, "<!--") {
        ps.comment(p, DISCARD)
    } else if matches!(ps.at(p + 2), b'E' | b'A' | b'N' | b'-') {
        Err(ps.fatal("Content error in the internal subset", p + 2))
    } else {
        Err(ps.fatal("Content error in the internal subset", p))
    }
}

fn name_or<'t>(ps: &mut Parser<'t, '_>, p: usize, msg: &str) -> PResult<(&'t str, usize)> {
    let n = dtd_name_at(ps, p)?;
    if n == 0 {
        return Err(ps.fatal(msg.to_owned(), p));
    }
    Ok((&ps.text()[p..p + n], p + n))
}

/// `SKIP_BLANKS` where libxml2 uses it (external IDs): no parameter-entity boundary counts.
fn require_plain_blanks(ps: &mut Parser<'_, '_>, p: usize, msg: &str) -> PResult<usize> {
    let q = ps.skip_blanks(p);
    if q == p {
        return Err(ps.fatal(msg.to_owned(), p));
    }
    Ok(q)
}

/// `SKIP_BLANKS_PE` inside markup declarations.
fn require_blanks(ps: &mut Parser<'_, '_>, p: usize, msg: &str) -> PResult<usize> {
    let q = ps.skip_blanks(p);
    // `SKIP_BLANKS_PE` counts leaving an exhausted parameter entity as a blank
    if q == p && !(ps.in_pe() && p >= ps.text().len()) {
        return Err(ps.fatal(msg.to_owned(), p));
    }
    Ok(q)
}

/// `%name;` between declarations: internal PEs are expanded, external ones are not loaded.
fn pe_reference(ps: &mut Parser<'_, '_>, p: usize) -> PResult<usize> {
    let n = dtd_name_at(ps, p + 1)?;
    if n == 0 {
        return Err(ps.fatal("PEReference: no name", p + 1));
    }
    if ps.at(p + 1 + n) != b';' {
        return Err(ps.fatal("PEReference: expecting ';'", p + 1 + n));
    }
    let name = ps.text()[p + 1..p + 1 + n].to_owned();
    let end = p + n + 2;
    ps.cx().dtd.has_perefs = true;
    match ps.cx().dtd.params.get(&name).cloned() {
        None => {
            let at = ps.pos(end);
            ps.cx().undeclared(&name, at)?
        }
        Some(EntityKind::Internal(text)) => {
            let key = format!("%{name}");
            if ps.pe_expanding(&key) {
                let at = ps.input_pos(end);
                return Err(ps.cx().diags.fatal("Detected an entity reference loop", at));
            }
            if ps.cx().inputs + 2 >= MAX_INPUTS {
                // raised before any input is popped: the position of the current input's parent
                let at = ps.input_pos(end);
                return Err(ps.cx().diags.fatal(NESTING, at));
            }
            ps.charge_entity(ENTITY_FIXED_COST + text.len() as u64, end)?;
            ps.set_pe_expanding(&key, true);
            let at = ps.nested_pos(end);
            let eof = ps.continuation_pos(end);
            ps.cx().inputs += 1;
            let r = ps.sub_parser(&text, at, eof, |sub| subset(sub, 0, true).map(|_| ()));
            ps.cx().inputs -= 1;
            ps.set_pe_expanding(&key, false);
            r?;
        }
        Some(_) => {}
    }
    Ok(end)
}

fn element_decl(ps: &mut Parser<'_, '_>, p: usize) -> PResult<usize> {
    let q = require_blanks(ps, p + 9, "Space required after 'ELEMENT'")?;
    let (name, mut p) = name_or(ps, q, "xmlParseElementDecl: no name for Element")?;
    let name = name.to_owned();
    let q = ps.skip_blanks(p);
    if q == p {
        return Err(ps.fatal("Space required after the element name", p));
    }
    p = q;
    let ty = if ps.starts(p, "EMPTY") {
        p += 5;
        ElemType::Empty
    } else if ps.starts(p, "ANY") {
        p += 3;
        ElemType::Any
    } else if ps.at(p) == b'(' {
        let (ty, q) = content_decl(ps, p)?;
        p = q;
        ty
    } else {
        return Err(ps.fatal("xmlParseElementDecl: 'EMPTY', 'ANY' or '(' expected", p));
    };
    p = ps.skip_blanks(p);
    if ps.at(p) != b'>' {
        return Err(ps.fatal("expected '>'", p));
    }
    p += 1;
    if let std::collections::hash_map::Entry::Vacant(e) = ps.cx().dtd.elements.entry(name.clone()) {
        e.insert(ty);
    } else {
        ps.error(format!("Redefinition of element {name}"), p);
    }
    Ok(p)
}

fn content_decl(ps: &mut Parser<'_, '_>, p: usize) -> PResult<(ElemType, usize)> {
    let mut p = ps.skip_blanks(p + 1);
    if ps.starts(p, "#PCDATA") {
        p = ps.skip_blanks(p + 7);
        if ps.at(p) == b')' {
            p += 1;
            if ps.at(p) == b'*' {
                p += 1;
            }
            return Ok((ElemType::Mixed, p));
        }
        while ps.at(p) == b'|' {
            p = ps.skip_blanks(p + 1);
            let (_, q) = name_or(ps, p, "xmlParseElementMixedContentDecl : Name expected")?;
            p = ps.skip_blanks(q);
        }
        if ps.at(p) == b')' && ps.at(p + 1) == b'*' {
            return Ok((ElemType::Mixed, p + 2));
        }
        return Err(ps.fatal("MixedContentDecl : '|' or ')*' expected", p));
    }
    let p = children(ps, p, 1)?;
    Ok((ElemType::Element, p))
}

/// `xmlParseElementChildrenContentDeclPriv`, entered just after `(`.
fn children(ps: &mut Parser<'_, '_>, p: usize, depth: usize) -> PResult<usize> {
    if depth > 256 {
        let msg = format!(
            "xmlParseElementChildrenContentDecl : depth {depth} too deep, use XML_PARSE_HUGE"
        );
        return Err(ps.fatal(msg, p));
    }
    let mut p = ps.skip_blanks(p);
    p = cp(ps, p, depth)?;
    p = ps.skip_blanks(p);
    let mut sep = 0u8;
    while ps.at(p) != b')' {
        let c = ps.at(p);
        if c == b',' || c == b'|' {
            if sep == 0 {
                sep = c;
            } else if sep != c {
                let msg = format!(
                    "xmlParseElementChildrenContentDecl : '{}' expected",
                    sep as char
                );
                return Err(ps.fatal(msg, p));
            }
            p += 1;
        } else {
            return Err(ps.fatal("ContentDecl : ',' '|' or ')' expected", p));
        }
        p = ps.skip_blanks(p);
        p = cp(ps, p, depth)?;
        p = ps.skip_blanks(p);
    }
    p += 1;
    if matches!(ps.at(p), b'?' | b'*' | b'+') {
        p += 1;
    }
    Ok(p)
}

fn cp(ps: &mut Parser<'_, '_>, p: usize, depth: usize) -> PResult<usize> {
    if ps.at(p) == b'(' {
        let q = ps.skip_blanks(p + 1);
        return children(ps, q, depth + 1);
    }
    let (_, mut q) = name_or(ps, p, "ContentDecl : Name or '(' expected")?;
    if matches!(ps.at(q), b'?' | b'*' | b'+') {
        q += 1;
    }
    Ok(q)
}

fn attlist_decl(ps: &mut Parser<'_, '_>, p: usize) -> PResult<usize> {
    let q = require_blanks(ps, p + 9, "Space required after '<!ATTLIST'")?;
    let (elem, p) = name_or(ps, q, "ATTLIST: no name for Element")?;
    let elem = elem.to_owned();
    let mut p = ps.skip_blanks(p);
    while ps.at(p) != b'>' {
        let (attr, q) = name_or(ps, p, "ATTLIST: no name for Attribute")?;
        let attr = attr.to_owned();
        p = require_blanks(ps, q, "Space required after the attribute name")?;
        let (ty, q) = att_type(ps, p)?;
        p = require_blanks(ps, q, "Space required after the attribute type")?;
        let (default, q) = default_decl(ps, p, ty != AttType::Cdata)?;
        p = q;
        if ps.at(p) != b'>' {
            p = require_blanks(ps, p, "Space required after the attribute default value")?;
        }
        // the checks of `xmlAddAttributeDecl`, in its order
        if attr == "xml:id" && ty != AttType::Id {
            ps.error("xml:id : attribute type should be ID", p);
        }
        let local = attr.split_once(':').map_or(attr.as_str(), |(_, l)| l);
        if default.as_ref().is_some_and(|d| !ty.allows(d)) {
            ps.error(
                format!("Attribute {elem} of {local}: invalid default value"),
                p,
            );
        }
        let key = (elem.clone(), attr.clone());
        if !ps.cx().dtd.attr_seen.insert(key.clone()) {
            ps.cx().diags.warning();
            continue;
        }
        if let (Some(_), Some((prefix, name))) = (&default, attr.split_once(':'))
            && prefix != "xmlns"
        {
            let known = ps
                .cx()
                .dtd
                .prefixed_defaults
                .entry(elem.clone())
                .or_default();
            known.push((prefix.to_owned(), name.to_owned()));
        }
        if ty == AttType::Id {
            let ids = ps.cx().dtd.ids.entry(elem.clone()).or_default();
            ids.push(attr.clone());
            if ids.len() > 1 {
                let msg = format!("Element {elem} has too may ID attributes defined : {local}");
                ps.error(msg, p);
            }
        }
        let dtd = &mut ps.cx().dtd;
        if ty != AttType::Cdata {
            dtd.special.insert(key);
        }
        if let Some(Default { value, .. }) = default {
            let ns = if attr == "xmlns" {
                Some(None)
            } else {
                attr.strip_prefix("xmlns:").map(|p| Some(p.to_owned()))
            };
            if let Some(prefix) = ns {
                dtd.ns_default
                    .entry(elem.clone())
                    .or_default()
                    .push((prefix, value));
            }
        }
    }
    Ok(p + 1)
}

/// What a declared attribute type lets a default value be.
#[derive(Clone, Copy, PartialEq, Eq)]
enum AttType {
    Cdata,
    Id,
    Name,
    Names,
    Nmtoken,
    Nmtokens,
}

struct Default {
    /// As lxml shows it: character references expanded, entity references not.
    value: String,
    /// Normalized for a tokenized type; `None` if an entity reference is left in it.
    checked: Option<String>,
}

impl AttType {
    /// `xmlValidateAttributeValueInternal` on the normalized default value.
    fn allows(self, default: &Default) -> bool {
        let Some(v) = default.checked.as_deref() else {
            return self == AttType::Cdata;
        };
        match self {
            AttType::Cdata => true,
            AttType::Id | AttType::Name => tokens(v, true, false, false),
            AttType::Names => tokens(v, true, true, false),
            AttType::Nmtoken => tokens(v, false, false, false),
            AttType::Nmtokens => tokens(v, false, true, true),
        }
    }
}

/// libxml2's four value checks in one: `xmlValidateNameValueInternal` (`names`),
/// `...NamesValue...` (`names`, `many`), `...NmtokenValue...` and `...NmtokensValue...`
/// (`many`, `lenient`). Only the last skips leading blanks and allows trailing spaces.
fn tokens(v: &str, names: bool, many: bool, lenient: bool) -> bool {
    use super::conform::{is_name_char, is_name_start};
    let mut rest = v;
    if lenient {
        rest = rest.trim_start_matches([' ', '\t', '\n', '\r']);
    }
    loop {
        let first = rest.chars().next();
        let starts = if names {
            first.is_some_and(is_name_start)
        } else {
            first.is_some_and(is_name_char)
        };
        if !starts {
            return false;
        }
        rest = rest.trim_start_matches(is_name_char);
        if rest.is_empty() {
            return true;
        }
        if !many || !rest.starts_with(' ') {
            return false;
        }
        rest = rest.trim_start_matches(' ');
        if lenient && rest.is_empty() {
            return true;
        }
    }
}

fn att_type(ps: &mut Parser<'_, '_>, p: usize) -> PResult<(AttType, usize)> {
    for (kw, ty) in [
        ("CDATA", AttType::Cdata),
        ("IDREFS", AttType::Names),
        ("IDREF", AttType::Name),
        ("ID", AttType::Id),
        ("ENTITY", AttType::Name),
        ("ENTITIES", AttType::Names),
        ("NMTOKENS", AttType::Nmtokens),
        ("NMTOKEN", AttType::Nmtoken),
    ] {
        if ps.starts(p, kw) {
            return Ok((ty, p + kw.len()));
        }
    }
    let notation = ps.starts(p, "NOTATION");
    let mut p = p;
    if notation {
        let q = ps.skip_blanks(p + 8);
        if q == p + 8 {
            return Err(ps.fatal("Space required after 'NOTATION'", p + 8));
        }
        p = q;
        if ps.at(p) != b'(' {
            return Err(ps.fatal("NOTATION: Name expected here", p));
        }
    } else if ps.at(p) != b'(' {
        return Err(ps.fatal("'(' required to start ATTLIST enumeration", p));
    }
    loop {
        p = ps.skip_blanks(p + 1);
        let n = if notation {
            dtd_name_at(ps, p)?
        } else {
            let n = super::conform::nmtoken_len(&ps.text()[p..]);
            if n > super::conform::MAX_NAME_LEN - 9 {
                let boundary = ps.text()[p..p + n]
                    .char_indices()
                    .map(|(i, c)| i + c.len_utf8())
                    .find(|&i| i > super::conform::MAX_NAME_LEN - 10)
                    .unwrap_or(n);
                if boundary < n {
                    return Err(ps.fatal("Name too long: NmToken", p + boundary));
                }
            }
            ps.name_end(p + n)?;
            n
        };
        if n == 0 {
            let msg = if notation {
                "Name expected in NOTATION declaration"
            } else {
                "NmToken expected in ATTLIST enumeration"
            };
            return Err(ps.fatal(msg, p));
        }
        p = ps.skip_blanks(p + n);
        if ps.at(p) != b'|' {
            break;
        }
    }
    if ps.at(p) != b')' {
        let msg = if notation {
            "'>' required to close NOTATION declaration"
        } else {
            "')' required to finish ATTLIST enumeration"
        };
        return Err(ps.fatal(msg, p));
    }
    let ty = if notation {
        AttType::Name
    } else {
        AttType::Nmtokens
    };
    Ok((ty, p + 1))
}

fn default_decl(
    ps: &mut Parser<'_, '_>,
    p: usize,
    tokenized: bool,
) -> PResult<(Option<Default>, usize)> {
    if ps.starts(p, "#REQUIRED") {
        return Ok((None, p + 9));
    }
    if ps.starts(p, "#IMPLIED") {
        return Ok((None, p + 8));
    }
    let mut p = p;
    if ps.starts(p, "#FIXED") {
        p += 6;
        let q = ps.skip_blanks(p);
        if q == p {
            return Err(ps.fatal("Space required after '#FIXED'", p));
        }
        p = q;
    }
    let (value, raw, q) = ps.att_value_in_dtd(p, false)?;
    let checked = match (&raw, tokenized) {
        (Some(_), _) => None,
        (None, false) => Some(value.clone()),
        (None, true) => Some(ps.att_value_in_dtd(p, true)?.0),
    };
    // the value libxml2 stores: the text of an entity reference stays, `&` becomes `&#38;`
    let value = match (&raw, &checked) {
        (Some(r), _) => {
            let text = stored_text(r);
            if tokenized {
                text.split(' ')
                    .filter(|t| !t.is_empty())
                    .collect::<Vec<_>>()
                    .join(" ")
            } else {
                text
            }
        }
        (None, Some(c)) => c.replace('&', "&#38;"),
        (None, None) => value,
    };
    Ok((Some(Default { value, checked }), q))
}

/// Undo the escaping of a serialized attribute value the way libxml2 stores a default.
fn stored_text(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut rest = raw;
    while let Some(i) = rest.find('&') {
        out.push_str(&rest[..i]);
        rest = &rest[i..];
        let known = PREDEFINED
            .iter()
            .find_map(|(n, c)| Some((*c, rest[1..].strip_prefix(n)?.strip_prefix(';')?)));
        let push = |out: &mut String, c: char| match c {
            '&' => out.push_str("&#38;"),
            c => out.push(c),
        };
        if let Some((c, after)) = known {
            push(&mut out, c);
            rest = after;
        } else if let Some((c, end)) = string_char_ref(rest, 0) {
            push(&mut out, c);
            rest = &rest[end..];
        } else {
            out.push('&');
            rest = &rest[1..];
        }
    }
    out.push_str(rest);
    out
}

fn notation_decl(ps: &mut Parser<'_, '_>, p: usize) -> PResult<usize> {
    let q = require_blanks(ps, p + 10, "Space required after '<!NOTATION'")?;
    let (name, p) = name_or(ps, q, "NOTATION: Name expected here")?;
    if name.contains(':') {
        let msg = format!("colons are forbidden from notation names '{name}'");
        ps.error(msg, p);
    }
    let q = require_blanks(ps, p, "Space required after the NOTATION name'")?;
    let name = name.to_owned();
    let (public_id, system_id, q) = external_id(ps, q, false)?;
    let p = ps.skip_blanks(q);
    if ps.at(p) != b'>' {
        return Err(ps.fatal("'>' required to close NOTATION declaration", p));
    }
    if public_id.is_none() && system_id.is_none() {
        let msg = format!("SAX.xmlSAX2NotationDecl({name}) externalID or PublicID missing");
        return Err(ps.fatal(msg, p + 1));
    }
    if !ps.cx().dtd.notations.insert(name.clone()) {
        ps.error(format!("xmlAddNotationDecl: {name} already defined"), p + 1);
    }
    Ok(p + 1)
}

fn entity_decl(ps: &mut Parser<'_, '_>, p: usize) -> PResult<usize> {
    let mut p = require_blanks(ps, p + 8, "Space required after '<!ENTITY'")?;
    let param = ps.at(p) == b'%';
    if param {
        p = require_blanks(ps, p + 1, "Space required after '%%'")?;
    }
    let (name, q) = name_or(ps, p, "xmlParseEntityDecl: no name")?;
    let name = name.to_owned();
    if name.contains(':') {
        ps.error(
            format!("colons are forbidden from entities names '{name}'"),
            q,
        );
    }
    p = require_blanks(ps, q, "Space required after the entity name")?;
    let kind;
    if matches!(ps.at(p), b'"' | b'\'') {
        let (value, q) = entity_value(ps, p, param)?;
        p = q;
        kind = EntityKind::Internal(value);
    } else {
        let (public_id, system_id, q) = external_id(ps, p, true)?;
        p = q;
        if public_id.is_none() && system_id.is_none() {
            return Err(ps.fatal("Entity value required", p));
        }
        if system_id.as_deref().is_some_and(|s| s.contains('#')) {
            return Err(ps.fatal("Fragment not allowed", p));
        }
        let mut unparsed = false;
        if !param {
            if ps.at(p) != b'>' {
                let q = ps.skip_blanks(p);
                if q == p {
                    return Err(ps.fatal("Space required before 'NDATA'", p));
                }
                p = q;
            }
            if ps.starts(p, "NDATA") {
                p = require_blanks(ps, p + 5, "Space required after 'NDATA'")?;
                let n = dtd_name_at(ps, p)?;
                p += n;
                unparsed = true;
            }
        }
        kind = if unparsed {
            EntityKind::Unparsed
        } else {
            EntityKind::External
        };
    }
    p = ps.skip_blanks(p);
    if ps.at(p) != b'>' {
        return Err(ps.fatal(
            format!("xmlParseEntityDecl: entity {name} not terminated"),
            p,
        ));
    }
    let end = p + 1;
    let dtd = &mut ps.cx().dtd;
    if param {
        dtd.params.entry(name).or_insert(kind);
        return Ok(end);
    }
    if let Some(&(_, ch)) = PREDEFINED.iter().find(|(n, _)| *n == name) {
        // a redeclaration must keep the predefined meaning; it is ignored either way
        let same = match &kind {
            EntityKind::Internal(v) => {
                v.chars().eq([ch])
                    || string_char_ref(v, 0).is_some_and(|(c, end)| c == ch && end == v.len())
            }
            _ => false,
        };
        if !same {
            ps.cx().diags.warning();
        }
        return Ok(end);
    }
    // a second declaration is ignored; libxml2 warns about it only when pedantic
    ps.cx().dtd.general.entry(name).or_insert(Entity { kind });
    Ok(end)
}

/// `xmlParseEntityValue` + `xmlExpandPEsInEntityValue` for the internal subset. Errors are
/// reported where the scan for the closing quote stopped. libxml2 skips the opening quote
/// and counts value bytes without its column counter, so later columns on that line shift.
fn entity_value(ps: &mut Parser<'_, '_>, p: usize, param: bool) -> PResult<(String, usize)> {
    let quote = ps.at(p);
    let body = p + 1;
    let text = ps.text();
    let found = memchr::memchr(quote, &text.as_bytes()[body..]);
    let scanned = found.map_or(text.len(), |len| body + len);
    // the scan for the closing quote stops at a NUL before anything else is checked
    let nul = memchr::memchr(0, &text.as_bytes()[body..scanned]).map(|i| body + i);
    let stop = nul.unwrap_or(scanned);
    // text cut at undecodable bytes has no end for the scan to reach
    if ps.in_main() && (nul.is_some() || found.is_some() || !ps.cx().cut) {
        let seen = &text[body..stop];
        let (last, quote_skip) = match seen.rfind('\n') {
            Some(nl) => (&seen[nl + 1..], 0),
            None => (seen, 1),
        };
        let delta = last.len() as i64 - last.chars().count() as i64 - quote_skip;
        ps.cx().drift.push((stop, delta));
    }
    if let Some(nul) = nul {
        return Err(ps.fatal("invalid character in entity value", nul));
    }
    let Some(len) = found else {
        return Err(ps.fatal("(null)", text.len()));
    };
    let raw = &text[body..body + len];
    let close = body + len;
    let mut out = String::with_capacity(raw.len());
    let b = raw.as_bytes();
    let mut i = 0;
    while i < b.len() {
        match b[i] {
            b'&' if b.get(i + 1) == Some(&b'#') => match string_char_ref(raw, i) {
                Some((c, q)) => {
                    out.push(c);
                    i = q;
                }
                None => return Err(ps.fatal(char_ref_error(raw, i), close)),
            },
            b'&' => {
                let n = super::conform::name_len(&raw[i + 1..]);
                if n == 0 || b.get(i + 1 + n) != Some(&b';') {
                    return Err(ps.fatal(
                        "EntityValue: '&' forbidden except for entities references",
                        close,
                    ));
                }
                out.push_str(&raw[i..i + n + 2]);
                i += n + 2;
            }
            b'%' => {
                let n = super::conform::name_len(&raw[i + 1..]);
                if n == 0 {
                    return Err(ps.fatal("xmlParseStringPEReference: no name", close));
                }
                if b.get(i + 1 + n) != Some(&b';') {
                    return Err(ps.fatal("EntityRef: expecting ';'", close));
                }
                let pe = &raw[i + 1..i + 1 + n];
                ps.cx().dtd.has_perefs = true;
                if !ps.cx().dtd.params.contains_key(pe) {
                    let at = ps.pos(close);
                    ps.cx().undeclared(pe, at)?;
                    break;
                }
                return Err(ps.fatal("PEReferences forbidden in internal subset", close));
            }
            _ => {
                let ch = raw[i..].chars().next().unwrap_or('\0');
                if !super::conform::is_char(ch) {
                    return Err(ps.fatal("invalid character in entity value", close));
                }
                out.push(ch);
                i += ch.len_utf8();
            }
        }
    }
    // The text of a general entity keeps its carriage returns, written or from a character
    // reference: libxml2 does not count lines by them when it reads the entity. Parameter
    // entity text is read as part of the DTD, where they are line ends.
    Ok((if param { normalize_eol(&out) } else { out }, close + 1))
}

fn char_ref_error(s: &str, i: usize) -> String {
    let hex = s.as_bytes().get(i + 2) == Some(&b'x');
    let rest = &s[i + if hex { 3 } else { 2 }..];
    let digits = rest.bytes().take_while(|&c| {
        if hex {
            c.is_ascii_hexdigit()
        } else {
            c.is_ascii_digit()
        }
    });
    let n = digits.clone().count();
    if rest.as_bytes().get(n) != Some(&b';') {
        return if hex {
            "CharRef: invalid hexadecimal value".into()
        } else {
            "CharRef: invalid decimal value".into()
        };
    }
    let val = rest[..n].bytes().fold(0u32, |v, c| {
        let d = (c as char).to_digit(16).unwrap_or(0);
        (v.saturating_mul(if hex { 16 } else { 10 }) + d).min(0x110000)
    });
    if val >= 0x110000 {
        return "xmlParseStringCharRef: character reference out of bounds".into();
    }
    format!("xmlParseStringCharRef: invalid xmlChar value {val}")
}

/// ExternalID (strict) or the NOTATION form where the system literal is optional.
fn external_id(
    ps: &mut Parser<'_, '_>,
    p: usize,
    strict: bool,
) -> PResult<(Option<String>, Option<String>, usize)> {
    if ps.starts(p, "SYSTEM") {
        let q = require_plain_blanks(ps, p + 6, "Space required after 'SYSTEM'")?;
        let (sys, q) = system_literal(ps, q)?;
        return Ok((None, Some(sys), q));
    }
    if !ps.starts(p, "PUBLIC") {
        return Ok((None, None, p));
    }
    let q = require_plain_blanks(ps, p + 6, "Space required after 'PUBLIC'")?;
    let (public, q) = pubid_literal(ps, q)?;
    if strict {
        let r = require_plain_blanks(ps, q, "Space required after the Public Identifier")?;
        let (sys, r) = system_literal(ps, r)?;
        return Ok((Some(public), Some(sys), r));
    }
    let r = ps.skip_blanks(q);
    if r == q || !matches!(ps.at(r), b'"' | b'\'') {
        return Ok((Some(public), None, q));
    }
    let (sys, r) = system_literal(ps, r)?;
    Ok((Some(public), Some(sys), r))
}

fn system_literal(ps: &mut Parser<'_, '_>, p: usize) -> PResult<(String, usize)> {
    let quote = ps.at(p);
    if quote != b'"' && quote != b'\'' {
        return Err(ps.fatal("SystemLiteral \" or ' expected", p));
    }
    let text = ps.text();
    let body = p + 1;
    for (i, c) in text[body..].char_indices() {
        if c == quote as char {
            return Ok((text[body..body + i].to_owned(), body + i + 1));
        }
        if c == '\0' {
            return Err(ps.fatal(super::parse::CHAR_0, body + i));
        }
        if !super::conform::is_char(c) {
            return Err(ps.fatal(UNFINISHED_ID, body + i));
        }
    }
    Err(ps.fatal(UNFINISHED_ID, text.len()))
}

const UNFINISHED_ID: &str = "Unfinished System or Public ID \" or ' expected";

fn pubid_literal(ps: &mut Parser<'_, '_>, p: usize) -> PResult<(String, usize)> {
    let quote = ps.at(p);
    if quote != b'"' && quote != b'\'' {
        return Err(ps.fatal("SystemLiteral \" or ' expected", p));
    }
    let mut q = p + 1;
    while ps.at(q) != quote && is_pubid_char(ps.at(q)) {
        q += 1;
    }
    if ps.at(q) != quote {
        return Err(ps.fatal("Unfinished System or Public ID \" or ' expected", q));
    }
    Ok((ps.text()[p + 1..q].to_owned(), q + 1))
}
