//! The placeholder grammar of `fill_template`, and nothing else: the edit code is handed token
//! kinds, keys and byte ranges. `{{name}}` is text, `{{#name}}` a row prototype and `{{@name}}` a
//! chart binding; `\{{` and `\\` are escapes.

/// What a structural placeholder binds.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Marker {
    Repeat,
    Chart,
}

/// One token of a text, as a byte range of it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Piece<'t> {
    Scalar {
        start: usize,
        end: usize,
        key: &'t str,
    },
    /// An escape and what it stands for.
    Escape {
        start: usize,
        end: usize,
        text: &'static str,
    },
}

impl Piece<'_> {
    pub fn range(&self) -> (usize, usize) {
        match *self {
            Piece::Scalar { start, end, .. } | Piece::Escape { start, end, .. } => (start, end),
        }
    }
}

fn is_key(key: &str) -> bool {
    let mut bytes = key.bytes();
    bytes
        .next()
        .is_some_and(|b| b.is_ascii_alphabetic() || b == b'_')
        && bytes.all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

/// The key of a `{{ ... }}` that opens at the start of `rest`, and the bytes it takes.
fn braced<'t>(rest: &'t str, prefix: &str) -> Option<(usize, &'t str)> {
    let inner = rest.strip_prefix("{{")?.strip_prefix(prefix)?;
    let close = inner.find("}}")?;
    let key = &inner[..close];
    is_key(key).then(|| (2 + prefix.len() + close + 2, key))
}

/// Whether `text` can hold a token or an escape at all.
pub fn has_token(text: &str) -> bool {
    text.contains('\\') || text.contains("{{")
}

/// The tokens of `text` left to right, each once. Unmatched delimiters and other backslashes
/// stay literal.
pub fn scan<'t>(text: &'t str, out: &mut Vec<Piece<'t>>) {
    let bytes = text.as_bytes();
    let mut at = 0;
    while at < bytes.len() {
        let rest = &text[at..];
        if rest.starts_with("\\{{") {
            out.push(Piece::Escape {
                start: at,
                end: at + 3,
                text: "{{",
            });
            at += 3;
        } else if rest.starts_with("\\\\") {
            out.push(Piece::Escape {
                start: at,
                end: at + 2,
                text: "\\",
            });
            at += 2;
        } else if let Some((width, key)) = braced(rest, "") {
            out.push(Piece::Scalar {
                start: at,
                end: at + width,
                key,
            });
            at += width;
        } else {
            at += 1;
            while at < bytes.len() && !text.is_char_boundary(at) {
                at += 1;
            }
        }
    }
}

/// The marker a whole text is, and its key.
pub fn marker(text: &str) -> Option<(Marker, &str)> {
    for (prefix, kind) in [("#", Marker::Repeat), ("@", Marker::Chart)] {
        if let Some((width, key)) = braced(text, prefix)
            && width == text.len()
        {
            return Some((kind, key));
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pieces(text: &str) -> Vec<Piece<'_>> {
        let mut out = Vec::new();
        scan(text, &mut out);
        out
    }

    #[test]
    fn a_scalar_is_a_braced_identifier() {
        assert_eq!(
            pieces("a {{name}} b"),
            [Piece::Scalar {
                start: 2,
                end: 10,
                key: "name"
            }]
        );
        assert_eq!(
            pieces("{{_a1}}"),
            [Piece::Scalar {
                start: 0,
                end: 7,
                key: "_a1"
            }]
        );
    }

    #[test]
    fn what_is_not_an_identifier_stays_literal() {
        for text in [
            "{{ name }}",
            "{{1a}}",
            "{{a.b}}",
            "{{}}",
            "{{name}",
            "{name}}",
            "{{#items}}",
            "{{@sales}}",
            "{{é}}",
        ] {
            assert!(pieces(text).is_empty(), "{text}");
        }
    }

    #[test]
    fn escapes_are_scanned_with_the_text() {
        assert_eq!(
            pieces(r"\{{x}} \\{{x}} \n"),
            [
                Piece::Escape {
                    start: 0,
                    end: 3,
                    text: "{{"
                },
                Piece::Escape {
                    start: 7,
                    end: 9,
                    text: "\\"
                },
                Piece::Scalar {
                    start: 9,
                    end: 14,
                    key: "x"
                },
            ]
        );
    }

    #[test]
    fn a_lone_backslash_and_unicode_are_literal() {
        assert!(pieces("a\\b é \\").is_empty());
        assert_eq!(pieces("é{{k}}é").len(), 1);
    }

    #[test]
    fn markers_are_whole_texts() {
        assert_eq!(marker("{{#rows}}"), Some((Marker::Repeat, "rows")));
        assert_eq!(marker("{{@sales}}"), Some((Marker::Chart, "sales")));
        for text in [
            "{{#rows}} ",
            " {{#rows}}",
            "{{rows}}",
            "{{#1}}",
            "{{# rows}}",
            "",
        ] {
            assert_eq!(marker(text), None, "{text:?}");
        }
    }
}
