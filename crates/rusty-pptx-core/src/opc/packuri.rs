//! `pptx.opc.packuri.PackURI` over a port of CPython's `posixpath`, so partnames follow POSIX
//! path rules on every platform, Windows included.

use std::fmt;

use crate::error::{Error, Result};

#[derive(Clone, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct PackUri(String);

pub const PACKAGE_URI: &str = "/";
pub const CONTENT_TYPES_URI: &str = "/[Content_Types].xml";

impl Default for PackUri {
    fn default() -> Self {
        Self::package()
    }
}

impl PackUri {
    /// `PackURI(s)`: `ValueError` unless `s` starts with a slash (an empty `s` is `IndexError`).
    pub fn new(s: impl Into<String>) -> Result<PackUri> {
        let s = s.into();
        match s.chars().next() {
            None => Err(Error::Index("string index out of range".into())),
            Some('/') => Ok(PackUri(s)),
            Some(_) => Err(Error::Value(format!(
                "PackURI must begin with slash, got {}",
                crate::py::repr_str(&s)
            ))),
        }
    }

    pub fn package() -> PackUri {
        PackUri(PACKAGE_URI.into())
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }

    pub fn into_string(self) -> String {
        self.0
    }

    /// `PackURI.from_rel_ref(baseURI, relative_ref)`.
    pub fn from_rel_ref(base_uri: &str, relative_ref: &str) -> Result<PackUri> {
        PackUri::new(abspath(&join(base_uri, relative_ref)))
    }

    #[allow(non_snake_case)]
    pub fn baseURI(&self) -> &str {
        split(&self.0).0
    }

    pub fn ext(&self) -> &str {
        let raw = splitext(&self.0).1;
        raw.strip_prefix('.').unwrap_or(raw)
    }

    pub fn filename(&self) -> &str {
        split(&self.0).1
    }

    /// `PackURI.idx`: the digits after a leading run of ASCII letters in the stem.
    pub fn idx(&self) -> Option<u128> {
        let text = self.idx_text()?;
        let significant = text.trim_start_matches('0');
        if significant.is_empty() {
            return Some(0);
        }
        significant.parse().ok().or(Some(u128::MAX))
    }

    /// Convert the index with the calling interpreter's integer-string limit.
    pub fn try_idx(&self) -> Result<Option<u128>> {
        if let Some(text) = self.idx_text() {
            let limit = crate::py::int_digit_limit();
            if limit > 0 && text.len() > limit {
                return Err(Error::Value(crate::py::int_error(text)));
            }
        }
        Ok(self.idx())
    }

    fn idx_text(&self) -> Option<&str> {
        let filename = self.filename();
        if filename.is_empty() {
            return None;
        }
        let stem = splitext(filename).0.as_bytes();
        let letters = stem.iter().take_while(|b| b.is_ascii_alphabetic()).count();
        if letters == 0 {
            return None;
        }
        let digits = stem[letters..]
            .iter()
            .take_while(|b| b.is_ascii_digit())
            .count();
        if digits == 0 {
            return None;
        }
        std::str::from_utf8(&stem[letters..letters + digits]).ok()
    }

    pub fn membername(&self) -> &str {
        &self.0[1..]
    }

    pub fn relative_ref(&self, base_uri: &str) -> String {
        if base_uri == "/" {
            self.0[1..].to_owned()
        } else {
            relpath(&self.0, base_uri)
        }
    }

    pub fn rels_uri(&self) -> PackUri {
        let rels_filename = format!("{}.rels", self.filename());
        PackUri(join(&join(self.baseURI(), "_rels"), &rels_filename))
    }
}

impl std::ops::Deref for PackUri {
    type Target = str;
    fn deref(&self) -> &str {
        &self.0
    }
}

impl fmt::Display for PackUri {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl fmt::Debug for PackUri {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "PackUri({:?})", self.0)
    }
}

impl PartialEq<str> for PackUri {
    fn eq(&self, other: &str) -> bool {
        self.0 == other
    }
}

impl PartialEq<&str> for PackUri {
    fn eq(&self, other: &&str) -> bool {
        self.0 == *other
    }
}

/// `posixpath.split`.
pub fn split(p: &str) -> (&str, &str) {
    let i = p.rfind('/').map_or(0, |i| i + 1);
    let (head, tail) = (&p[..i], &p[i..]);
    if !head.is_empty() && head.bytes().any(|b| b != b'/') {
        (head.trim_end_matches('/'), tail)
    } else {
        (head, tail)
    }
}

/// `posixpath.splitext` (`genericpath._splitext` with `sep='/'`, `extsep='.'`).
pub fn splitext(p: &str) -> (&str, &str) {
    let sep = p.rfind('/').map_or(-1, |i| i as isize);
    let Some(dot) = p.rfind('.') else {
        return (p, "");
    };
    if dot as isize > sep {
        let start = (sep + 1) as usize;
        if p.as_bytes()[start..dot].iter().any(|&b| b != b'.') {
            return (&p[..dot], &p[dot..]);
        }
    }
    (p, "")
}

/// `posixpath.join(a, b)`.
pub fn join(a: &str, b: &str) -> String {
    if b.starts_with('/') {
        b.to_owned()
    } else if a.is_empty() || a.ends_with('/') {
        format!("{a}{b}")
    } else {
        format!("{a}/{b}")
    }
}

/// `posixpath.normpath`.
pub fn normpath(path: &str) -> String {
    if path.is_empty() {
        return ".".into();
    }
    let initial = if path.starts_with("//") && !path.starts_with("///") {
        2
    } else if path.starts_with('/') {
        1
    } else {
        0
    };
    let mut comps: Vec<&str> = Vec::new();
    for comp in path.split('/') {
        if comp.is_empty() || comp == "." {
            continue;
        }
        if comp != ".." || (initial == 0 && comps.is_empty()) || comps.last() == Some(&"..") {
            comps.push(comp);
        } else if !comps.is_empty() {
            comps.pop();
        }
    }
    let joined = comps.join("/");
    let out = format!("{}{joined}", "/".repeat(initial));
    if out.is_empty() { ".".into() } else { out }
}

/// `posixpath.abspath` for an absolute path (every partname is one).
pub fn abspath(p: &str) -> String {
    if p.starts_with('/') {
        normpath(p)
    } else {
        let cwd = std::env::current_dir()
            .map(|d| d.to_string_lossy().into_owned())
            .unwrap_or_else(|_| "/".into());
        normpath(&join(&cwd, p))
    }
}

/// `posixpath.relpath(path, start)`.
pub fn relpath(path: &str, start: &str) -> String {
    let start_abs = abspath(start);
    let path_abs = abspath(path);
    let start_list: Vec<&str> = start_abs.split('/').filter(|s| !s.is_empty()).collect();
    let path_list: Vec<&str> = path_abs.split('/').filter(|s| !s.is_empty()).collect();
    let common = start_list
        .iter()
        .zip(&path_list)
        .take_while(|(a, b)| a == b)
        .count();
    let mut rel: Vec<&str> = vec![".."; start_list.len() - common];
    rel.extend_from_slice(&path_list[common..]);
    if rel.is_empty() {
        return ".".into();
    }
    rel.iter()
        .skip(1)
        .fold(rel[0].to_owned(), |acc, c| join(&acc, c))
}

#[cfg(test)]
mod t30b_tests {
    use super::PackUri;

    #[test]
    fn t30b_035_default_is_valid() {
        let uri = PackUri::default();
        assert_eq!(uri.membername(), "");
        assert_eq!(uri.relative_ref("/"), "");
        assert_eq!(uri.as_str(), "/");
    }
}
