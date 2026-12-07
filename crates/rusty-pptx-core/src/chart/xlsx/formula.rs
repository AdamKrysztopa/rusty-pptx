//! XlsxWriter 3.3.1 `re_dynamic_function` and `Worksheet._prepare_formula`.

const DYNAMIC: &[&str] = &[
    "ANCHORARRAY",
    "BYCOL",
    "BYROW",
    "CHOOSECOLS",
    "CHOOSEROWS",
    "DROP",
    "EXPAND",
    "FILTER",
    "HSTACK",
    "LAMBDA",
    "MAKEARRAY",
    "MAP",
    "RANDARRAY",
    "REDUCE",
    "SCAN",
    "SEQUENCE",
    "SINGLE",
    "SORT",
    "SORTBY",
    "SWITCH",
    "TAKE",
    "TEXTSPLIT",
    "TOCOL",
    "TOROW",
    "UNIQUE",
    "VSTACK",
    "WRAPCOLS",
    "WRAPROWS",
    "XLOOKUP",
];

/// `(name, replacement)` in `_prepare_formula` order; `None` marks the upstream
/// `r"\SINGLE\("` pattern, which matches any non-space character before `INGLE(`.
const EXPANSIONS: &[(&str, &str)] = &[
    ("ANCHORARRAY", "_xlfn.ANCHORARRAY("),
    ("BYCOL", "_xlfn.BYCOL("),
    ("BYROW", "_xlfn.BYROW("),
    ("CHOOSECOLS", "_xlfn.CHOOSECOLS("),
    ("CHOOSEROWS", "_xlfn.CHOOSEROWS("),
    ("DROP", "_xlfn.DROP("),
    ("EXPAND", "_xlfn.EXPAND("),
    ("FILTER", "_xlfn._xlws.FILTER("),
    ("HSTACK", "_xlfn.HSTACK("),
    ("LAMBDA", "_xlfn.LAMBDA("),
    ("MAKEARRAY", "_xlfn.MAKEARRAY("),
    ("MAP", "_xlfn.MAP("),
    ("RANDARRAY", "_xlfn.RANDARRAY("),
    ("REDUCE", "_xlfn.REDUCE("),
    ("SCAN", "_xlfn.SCAN("),
    ("", "_xlfn.SINGLE("),
    ("SEQUENCE", "_xlfn.SEQUENCE("),
    ("SORT", "_xlfn._xlws.SORT("),
    ("SORTBY", "_xlfn.SORTBY("),
    ("SWITCH", "_xlfn.SWITCH("),
    ("TAKE", "_xlfn.TAKE("),
    ("TEXTSPLIT", "_xlfn.TEXTSPLIT("),
    ("TOCOL", "_xlfn.TOCOL("),
    ("TOROW", "_xlfn.TOROW("),
    ("UNIQUE", "_xlfn.UNIQUE("),
    ("VSTACK", "_xlfn.VSTACK("),
    ("WRAPCOLS", "_xlfn.WRAPCOLS("),
    ("WRAPROWS", "_xlfn.WRAPROWS("),
    ("XLOOKUP", "_xlfn.XLOOKUP("),
];

/// The character predicates the writer asks of Python text: `str.isalnum()` (the `re` word
/// class is that plus underscore) and `str.isalpha()`. The defaults approximate them with the
/// Unicode properties of Rust's standard library; a host that has the interpreter installs its own.
#[derive(Clone, Copy, Debug)]
pub struct CharClass {
    pub alnum: fn(char) -> bool,
    pub alpha: fn(char) -> bool,
}

impl Default for CharClass {
    fn default() -> Self {
        CharClass {
            alnum: char::is_alphanumeric,
            alpha: |c| c.is_alphabetic() && !c.is_numeric(),
        }
    }
}

impl CharClass {
    fn is_word(&self, c: char) -> bool {
        c == '_' || (self.alnum)(c)
    }
}

/// Python `str.isspace()`, which adds U+001C..U+001F to Unicode `White_Space`.
pub(crate) fn is_py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

fn boundary_before(s: &str, at: usize, class: &CharClass) -> bool {
    s[..at]
        .chars()
        .next_back()
        .is_none_or(|c| !class.is_word(c))
}

/// Byte offsets of `\bNAME\(` matches, left to right, non-overlapping.
fn word_matches<'a>(
    s: &'a str,
    name: &'a str,
    class: &'a CharClass,
) -> impl Iterator<Item = usize> + 'a {
    let needle_len = name.len() + 1;
    let mut from = 0;
    std::iter::from_fn(move || {
        while let Some(pos) = s[from..].find(name) {
            let at = from + pos;
            from = at + 1;
            if s[at + name.len()..].starts_with('(') && boundary_before(s, at, class) {
                from = at + needle_len;
                return Some(at);
            }
        }
        None
    })
}

pub(crate) fn is_dynamic(formula: &str, class: &CharClass) -> bool {
    DYNAMIC
        .iter()
        .any(|name| word_matches(formula, name, class).next().is_some())
}

fn sub_word(s: &str, name: &str, repl: &str, class: &CharClass) -> Option<String> {
    let hits: Vec<usize> = word_matches(s, name, class).collect();
    if hits.is_empty() {
        return None;
    }
    let mut out = String::with_capacity(s.len() + hits.len() * 12);
    let mut last = 0;
    for at in hits {
        out.push_str(&s[last..at]);
        out.push_str(repl);
        last = at + name.len() + 1;
    }
    out.push_str(&s[last..]);
    Some(out)
}

/// `re.sub(r"\SINGLE\(", "_xlfn.SINGLE(", s)`.
fn sub_single(s: &str, repl: &str) -> Option<String> {
    let mut out = String::new();
    let mut last = 0;
    let mut from = 0;
    let mut changed = false;
    while let Some(pos) = s[from..].find("INGLE(") {
        let at = from + pos;
        let prev = s[..at].chars().next_back();
        match prev {
            Some(c) if !is_py_space(c) && at - c.len_utf8() >= last => {
                let start = at - c.len_utf8();
                out.push_str(&s[last..start]);
                out.push_str(repl);
                last = at + "INGLE(".len();
                changed = true;
            }
            _ => {}
        }
        from = at + "INGLE(".len();
    }
    if !changed {
        return None;
    }
    out.push_str(&s[last..]);
    Some(out)
}

pub(crate) fn prepare(formula: &str, class: &CharClass) -> String {
    let mut f = formula;
    if let Some(rest) = f.strip_prefix('{') {
        f = rest;
    }
    if let Some(rest) = f.strip_prefix('=') {
        f = rest;
    }
    if let Some(rest) = f.strip_suffix('}') {
        f = rest;
    }
    if f.contains("_xlfn.") {
        return f.to_owned();
    }
    let mut out = f.to_owned();
    for &(name, repl) in EXPANSIONS {
        let next = if name.is_empty() {
            sub_single(&out, repl)
        } else {
            sub_word(&out, name, repl, class)
        };
        if let Some(next) = next {
            out = next;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dynamic_detection_needs_word_boundary() {
        assert!(is_dynamic("=FILTER(A1:A2,A1:A2>0)", &CharClass::default()));
        assert!(is_dynamic("=1+SORT(A1:A3)", &CharClass::default()));
        assert!(is_dynamic("=_xlfn._xlws.FILTER(A1)", &CharClass::default()));
        assert!(!is_dynamic("=XFILTER(A1)", &CharClass::default()));
        assert!(!is_dynamic("=FILTER (A1)", &CharClass::default()));
        assert!(!is_dynamic("=SUM(A1)", &CharClass::default()));
    }

    #[test]
    fn prepare_strips_and_expands() {
        assert_eq!(prepare("=SUM(A1)", &CharClass::default()), "SUM(A1)");
        assert_eq!(
            prepare("{=SUM(A1:A2)}", &CharClass::default()),
            "SUM(A1:A2)"
        );
        assert_eq!(prepare("={1,2}", &CharClass::default()), "{1,2");
        assert_eq!(prepare("=", &CharClass::default()), "");
        assert_eq!(
            prepare("=FILTER(A1)+SORT(B1)", &CharClass::default()),
            "_xlfn._xlws.FILTER(A1)+_xlfn._xlws.SORT(B1)"
        );
        assert_eq!(
            prepare("=SORTBY(A1)", &CharClass::default()),
            "_xlfn.SORTBY(A1)"
        );
        assert_eq!(
            prepare("=_xlfn.FOO(SORT(A1))", &CharClass::default()),
            "_xlfn.FOO(SORT(A1))"
        );
        assert_eq!(
            prepare("=XINGLE(A1)", &CharClass::default()),
            "_xlfn.SINGLE(A1)"
        );
        assert_eq!(prepare("= INGLE(A1)", &CharClass::default()), " INGLE(A1)");
        assert_eq!(
            prepare("=SINGLE(A1)", &CharClass::default()),
            "_xlfn.SINGLE(A1)"
        );
        assert_eq!(
            prepare("=SSINGLE(A1)", &CharClass::default()),
            "S_xlfn.SINGLE(A1)"
        );
        assert_eq!(
            prepare("=aSINGLE(SINGLE(1))", &CharClass::default()),
            "a_xlfn.SINGLE(_xlfn.SINGLE(1))"
        );
    }

    #[test]
    fn word_class_comes_from_the_host() {
        let formula = "=\u{345}FILTER(A1:A2)";
        assert!(!is_dynamic(formula, &CharClass::default()));
        let host = CharClass {
            alnum: |c| c.is_ascii_alphanumeric(),
            alpha: |c| c.is_ascii_alphabetic(),
        };
        assert!(is_dynamic(formula, &host));
        assert_eq!(prepare(formula, &host), "\u{345}_xlfn._xlws.FILTER(A1:A2)");
    }
}
