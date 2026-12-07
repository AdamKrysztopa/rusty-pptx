//! XlsxWriter 3.3.1 `url.Url` for the string-to-URL path of `Worksheet.write()`.

use super::formula::CharClass;
use crate::error::{Error, Result};

const MAX_URL_LEN: usize = 2080;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum UrlKind {
    Url,
    Internal,
    External,
}

#[derive(Debug, Clone)]
pub(crate) struct Url {
    pub kind: UrlKind,
    pub link: String,
    pub relationship_link: String,
    pub text: String,
    pub anchor: String,
    pub tip: String,
}

pub(crate) fn utf16_len(s: &str) -> usize {
    s.chars().map(char::len_utf16).sum()
}

/// `re.match` dispatch in `_write_token_as_string`.
pub(crate) fn looks_like_url(token: &str) -> bool {
    if !token.contains(':') {
        return false;
    }
    let scheme = |p: &str| {
        token
            .strip_prefix(p)
            .is_some_and(|rest| rest.starts_with("://") || rest.starts_with("s://"))
    };
    scheme("http")
        || scheme("ftp")
        || token.starts_with("mailto:")
        || token.starts_with("internal:")
        || token.starts_with("external:")
        || token.starts_with("file://")
}

fn index_error() -> Error {
    Error::Index("string index out of range".to_owned())
}

/// `Url._is_relative_path`.
fn is_relative_path(path: &str, class: &CharClass) -> Result<bool> {
    if path.starts_with("\\\\") {
        return Ok(false);
    }
    let mut chars = path.chars();
    let first = chars.next().ok_or_else(index_error)?;
    if (class.alpha)(first) {
        let second = chars.next().ok_or_else(index_error)?;
        if second == ':' {
            return Ok(false);
        }
    }
    Ok(true)
}

fn has_percent_escape(url: &str) -> bool {
    url.as_bytes()
        .windows(3)
        .any(|w| w[0] == b'%' && w[1].is_ascii_hexdigit() && w[2].is_ascii_hexdigit())
}

fn escape_url(url: &str) -> String {
    if has_percent_escape(url) {
        return url.to_owned();
    }
    let mut out = String::with_capacity(url.len() + 8);
    for c in url.chars() {
        match c {
            '%' => out.push_str("%25"),
            '"' => out.push_str("%22"),
            ' ' => out.push_str("%20"),
            '<' => out.push_str("%3c"),
            '>' => out.push_str("%3e"),
            '[' => out.push_str("%5b"),
            ']' => out.push_str("%5d"),
            '^' => out.push_str("%5e"),
            '`' => out.push_str("%60"),
            '{' => out.push_str("%7b"),
            '}' => out.push_str("%7d"),
            c => out.push(c),
        }
    }
    out
}

fn split_anchor(link: &mut String) -> String {
    match link.find('#') {
        Some(at) => {
            let anchor = link[at + 1..].to_owned();
            link.truncate(at);
            anchor
        }
        None => String::new(),
    }
}

impl Url {
    pub(crate) fn parse(original: &str, class: &CharClass) -> Result<Url> {
        let mut link = original.to_owned();
        let mut relationship_link = original.to_owned();
        let mut anchor = String::new();
        let text;
        let kind;
        if original.starts_with("mailto:") {
            kind = UrlKind::Url;
            text = original.replacen("mailto:", "", 1);
        } else if original.starts_with("internal:") {
            kind = UrlKind::Internal;
            relationship_link = original.replacen("internal:", "#", 1);
            link = original.replacen("internal:", "", 1);
            anchor = link.clone();
            text = anchor.clone();
        } else if original.starts_with("file://") || original.starts_with("external:") {
            kind = UrlKind::External;
            let file_url = original.replacen("external:", "file:///", 1);
            let link_path = file_url
                .replacen("file:///", "", 1)
                .replacen("file://", "", 1)
                .replace('/', "\\");
            link = if is_relative_path(&link_path, class)? {
                link_path.clone()
            } else {
                format!("file:///{link_path}")
            };
            text = link_path;
            anchor = split_anchor(&mut link);
            relationship_link = link.clone();
            if let Some(rest) = relationship_link.strip_prefix(".\\") {
                relationship_link = rest.to_owned();
            }
        } else if original.contains("://") {
            kind = UrlKind::Url;
            text = original.to_owned();
            anchor = split_anchor(&mut link);
            relationship_link = link.clone();
        } else {
            return Err(Error::Value(format!("Unknown URL type: {original}")));
        }
        if utf16_len(&link) > MAX_URL_LEN {
            return Err(Error::Value(
                "URL exceeds Excel's maximum length.".to_owned(),
            ));
        }
        if utf16_len(&anchor) > MAX_URL_LEN {
            return Err(Error::Value(
                "Anchor segment or url exceeds Excel's maximum length.".to_owned(),
            ));
        }
        if kind != UrlKind::Internal {
            link = escape_url(&link);
            relationship_link = escape_url(&relationship_link);
        }
        if kind == UrlKind::External {
            relationship_link = relationship_link.replace('#', "%23");
        }
        Ok(Url {
            kind,
            link,
            relationship_link,
            text,
            anchor,
            tip: String::new(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    type Parts<'a> = (UrlKind, &'a str, &'a str, &'a str, &'a str);

    fn parts(u: &str) -> (UrlKind, String, String, String, String) {
        let x = Url::parse(u, &CharClass::default()).unwrap();
        (x.kind, x.link, x.relationship_link, x.text, x.anchor)
    }

    fn s(v: &str) -> String {
        v.to_owned()
    }

    /// Expected values printed by XlsxWriter 3.3.1 `Url(u)` attributes.
    #[test]
    fn parse_matches_xlsxwriter() {
        use UrlKind::*;
        let cases: &[(&str, Parts)] = &[
            (
                "http://x.com/a b#c d",
                (
                    Url,
                    "http://x.com/a%20b",
                    "http://x.com/a%20b",
                    "http://x.com/a b#c d",
                    "c d",
                ),
            ),
            (
                "http://x.com/%20a",
                (
                    Url,
                    "http://x.com/%20a",
                    "http://x.com/%20a",
                    "http://x.com/%20a",
                    "",
                ),
            ),
            (
                "mailto:me@x.com#q",
                (
                    Url,
                    "mailto:me@x.com#q",
                    "mailto:me@x.com#q",
                    "me@x.com#q",
                    "",
                ),
            ),
            (
                "internal:Sheet1!A1",
                (
                    Internal,
                    "Sheet1!A1",
                    "#Sheet1!A1",
                    "Sheet1!A1",
                    "Sheet1!A1",
                ),
            ),
            (
                "external:c:/temp/foo.xlsx#Sheet2!A1",
                (
                    External,
                    "file:///c:\\temp\\foo.xlsx",
                    "file:///c:\\temp\\foo.xlsx",
                    "c:\\temp\\foo.xlsx#Sheet2!A1",
                    "Sheet2!A1",
                ),
            ),
            (
                "external:\\\\NET\\share\\a b.xls",
                (
                    External,
                    "file:///\\\\NET\\share\\a%20b.xls",
                    "file:///\\\\NET\\share\\a%20b.xls",
                    "\\\\NET\\share\\a b.xls",
                    "",
                ),
            ),
            (
                "file://server/share/a.txt",
                (
                    External,
                    "server\\share\\a.txt",
                    "server\\share\\a.txt",
                    "server\\share\\a.txt",
                    "",
                ),
            ),
            ("external:.\\a#b", (External, ".\\a", "a", ".\\a#b", "b")),
            (
                "https://e.com/{a}^`|",
                (
                    Url,
                    "https://e.com/%7ba%7d%5e%60|",
                    "https://e.com/%7ba%7d%5e%60|",
                    "https://e.com/{a}^`|",
                    "",
                ),
            ),
        ];
        for (input, (kind, link, rel, text, anchor)) in cases {
            assert_eq!(
                parts(input),
                (*kind, s(link), s(rel), s(text), s(anchor)),
                "{input}"
            );
        }
    }

    #[test]
    fn short_file_paths_raise_index_error() {
        for u in ["file://", "file://a", "external:"] {
            match Url::parse(u, &CharClass::default()) {
                Err(Error::Index(m)) => assert_eq!(m, "string index out of range"),
                other => panic!("{u}: {other:?}"),
            }
        }
    }

    #[test]
    fn dispatch_prefixes() {
        assert!(looks_like_url("http://a"));
        assert!(looks_like_url("https://a"));
        assert!(looks_like_url("ftps://a"));
        assert!(looks_like_url("mailto:x"));
        assert!(looks_like_url("internal:A1"));
        assert!(looks_like_url("external:a"));
        assert!(looks_like_url("file://a"));
        assert!(!looks_like_url("HTTP://a"));
        assert!(!looks_like_url("httpx://a"));
        assert!(!looks_like_url(" http://a"));
        assert!(!looks_like_url("gopher://a"));
    }
}
