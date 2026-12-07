//! Checks, syntactically and by denial, that every Python entry of `rusty-pptx-py` takes the
//! recursion guard first. It never asks whether an entry reaches Python.
//!
//! `guard-check SRC_DIR [ALLOW_FILE]` walks `SRC_DIR` and its subdirectories and prints one line per
//! violation (`path:line<TAB>code<TAB>name<TAB>what`). It exits 1 when there is a violation the allow
//! list does not name, or when the allow list names something that no longer is one.
//!
//! Rules:
//! - G001 a function of a `#[pymethods]` or `#[kit::mixin]` impl (the kit forms `#[kit::pymethods]` and
//!   `#[kit::pyfunction]` count as `pymethods` and `pyfunction`) whose impl is not preceded by
//!   `#[guarded_methods]`;
//! - G002 a `#[pyfunction]` not preceded by `#[guarded]`;
//! - G003 `cfg_attr` naming `pymethods`, `pyfunction`, `guarded` or `guarded_methods`, which would
//!   hide the attribute from this check;
//! - G004 `pymethods` or `pyfunction` in a `macro_rules!` body or a macro call that is not directly
//!   preceded by its guard attribute;
//! - G005 `PyCFunction::new_closure` whose last argument is not `guarded_closure(..)`, and other
//!   `PyCFunction` constructors, which take no guard;
//! - G006 an entry parameter of a type PyO3 fills by calling Python before the guard runs (numbers
//!   through `__index__`/`__float__`, `Vec` and maps through iteration, paths through `__fspath__`);
//! - G007 an item macro that is neither defined in the tree by `macro_rules!` nor a known harmless one,
//!   and `include!`: either could generate entries this check cannot see.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use proc_macro2::{TokenStream, TokenTree};
use syn::spanned::Spanned;
use syn::visit::Visit;
use syn::{Attribute, Expr, ImplItem, Item, ItemFn, ItemImpl, ItemMacro, Pat, Type};

/// Types PyO3 extracts by running Python code (`__index__`, `__float__`, iteration, `__fspath__`).
const PYTHON_FILLED: &[&str] = &[
    "i8",
    "i16",
    "i32",
    "i64",
    "i128",
    "isize",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
    "usize",
    "f32",
    "f64",
    "Vec",
    "VecDeque",
    "HashMap",
    "BTreeMap",
    "HashSet",
    "BTreeSet",
    "PathBuf",
    "OsString",
    "Duration",
    "SystemTime",
    "BigInt",
    "BigUint",
    "Decimal",
];

/// Item macros that generate no Python entry.
const HARMLESS_MACROS: &[&str] = &["thread_local", "static_assertions", "cfg_if"];

/// Functions of a `#[pymethods]` impl that the macro leaves alone (see `guard-macros`).
const MACRO_SKIPS: &[&str] = &["__traverse__", "__clear__", "__get__"];

struct Violation {
    file: String,
    line: usize,
    code: &'static str,
    name: String,
    what: String,
}

fn last_ident(path: &syn::Path) -> String {
    path.segments
        .last()
        .map(|s| s.ident.to_string())
        .unwrap_or_default()
}

fn attr_names(attrs: &[Attribute]) -> Vec<String> {
    attrs.iter().map(|a| last_ident(a.path())).collect()
}

/// Whether `guard` appears among the attributes before `entry`.
fn guarded_before(attrs: &[Attribute], entry: &str, guard: &str) -> bool {
    let names = attr_names(attrs);
    match (
        names.iter().position(|n| n == guard),
        names.iter().position(|n| n == entry),
    ) {
        (Some(g), Some(e)) => g < e,
        _ => false,
    }
}

fn idents_of(tokens: TokenStream, out: &mut Vec<String>) {
    for tree in tokens {
        match tree {
            TokenTree::Ident(i) => out.push(i.to_string()),
            TokenTree::Group(g) => idents_of(g.stream(), out),
            _ => {}
        }
    }
}

/// Counts, in a token stream, the guarded and the unguarded attributes: `# [ .. pymethods ]` needs
/// `# [ .. guarded_methods ]` just before it, `# [ .. pyfunction ]` needs `# [ .. guarded ]`.
fn unguarded_in_tokens(tokens: TokenStream) -> Vec<&'static str> {
    let flat: Vec<TokenTree> = tokens.into_iter().collect();
    let mut found = Vec::new();
    let mut previous_attr: Vec<String> = Vec::new();
    let mut index = 0;
    while index < flat.len() {
        match &flat[index] {
            TokenTree::Punct(p) if p.as_char() == '#' => {
                if let Some(TokenTree::Group(g)) = flat.get(index + 1) {
                    let mut names = Vec::new();
                    idents_of(g.stream(), &mut names);
                    let entry = names.iter().find_map(|n| match n.as_str() {
                        "pymethods" | "mixin" => Some(("pymethods", "guarded_methods")),
                        "pyfunction" => Some(("pyfunction", "guarded")),
                        _ => None,
                    });
                    if let Some((kind, guard)) = entry
                        && !previous_attr.iter().any(|n| n == guard)
                    {
                        found.push(if kind == "pymethods" {
                            "pymethods"
                        } else {
                            "pyfunction"
                        });
                    }
                    previous_attr = names;
                    index += 2;
                    continue;
                }
            }
            TokenTree::Group(g) => {
                found.extend(unguarded_in_tokens(g.stream()));
                previous_attr.clear();
            }
            _ => previous_attr.clear(),
        }
        index += 1;
    }
    found
}

fn type_is_python_filled(ty: &Type) -> Option<String> {
    match ty {
        Type::Path(p) => {
            for seg in &p.path.segments {
                if PYTHON_FILLED.contains(&seg.ident.to_string().as_str()) {
                    return Some(seg.ident.to_string());
                }
                if let syn::PathArguments::AngleBracketed(args) = &seg.arguments {
                    for arg in &args.args {
                        if let syn::GenericArgument::Type(inner) = arg
                            && let Some(found) = type_is_python_filled(inner)
                        {
                            return Some(found);
                        }
                    }
                }
            }
            None
        }
        Type::Reference(r) => type_is_python_filled(&r.elem),
        Type::Tuple(t) => t.elems.iter().find_map(type_is_python_filled),
        Type::Paren(p) => type_is_python_filled(&p.elem),
        Type::Group(g) => type_is_python_filled(&g.elem),
        _ => None,
    }
}

struct Scan {
    file: String,
    violations: Vec<Violation>,
    macros_defined: BTreeSet<String>,
    /// Inside code compiled only with the `test-hooks` feature, which no release wheel contains.
    test_hooks: usize,
}

/// Whether the attributes gate the item on the `test-hooks` feature.
fn gated_on_test_hooks(attrs: &[Attribute]) -> bool {
    attrs.iter().any(|a| {
        last_ident(a.path()) == "cfg" && {
            let mut names = Vec::new();
            if let syn::Meta::List(list) = &a.meta {
                idents_of(list.tokens.clone(), &mut names);
                let text = list.tokens.to_string();
                return text.contains("\"test-hooks\"") && !names.iter().any(|n| n == "not");
            }
            false
        }
    })
}

impl Scan {
    fn add(&mut self, line: usize, code: &'static str, name: &str, what: &str) {
        self.violations.push(Violation {
            file: self.file.clone(),
            line,
            code,
            name: name.to_owned(),
            what: what.to_owned(),
        });
    }

    fn check_params<'a>(
        &mut self,
        name: &str,
        inputs: impl Iterator<Item = &'a syn::FnArg>,
        line: usize,
    ) {
        if self.test_hooks > 0 {
            return;
        }
        for arg in inputs {
            if let syn::FnArg::Typed(t) = arg
                && let Some(found) = type_is_python_filled(&t.ty)
            {
                let which = match &*t.pat {
                    Pat::Ident(i) => i.ident.to_string(),
                    _ => "_".to_owned(),
                };
                self.add(
                    line,
                    "G006",
                    name,
                    &format!("parameter `{which}` of type `{found}` is filled by Python code before the guard"),
                );
            }
        }
    }

    fn check_cfg_attr(&mut self, attrs: &[Attribute], name: &str) {
        for attr in attrs {
            if last_ident(attr.path()) == "cfg_attr" {
                let mut names = Vec::new();
                if let syn::Meta::List(list) = &attr.meta {
                    idents_of(list.tokens.clone(), &mut names);
                }
                if names.iter().any(|n| {
                    [
                        "pymethods",
                        "mixin",
                        "pyfunction",
                        "guarded",
                        "guarded_methods",
                    ]
                    .contains(&n.as_str())
                }) {
                    self.add(
                        attr.span().start().line,
                        "G003",
                        name,
                        "`cfg_attr` hides an entry attribute from the check",
                    );
                }
            }
        }
    }
}

impl<'ast> Visit<'ast> for Scan {
    fn visit_item_mod(&mut self, module: &'ast syn::ItemMod) {
        let gated = usize::from(gated_on_test_hooks(&module.attrs));
        self.test_hooks += gated;
        syn::visit::visit_item_mod(self, module);
        self.test_hooks -= gated;
    }

    fn visit_item_impl(&mut self, imp: &'ast ItemImpl) {
        let gated = usize::from(gated_on_test_hooks(&imp.attrs));
        self.test_hooks += gated;
        let ty = match &*imp.self_ty {
            Type::Path(p) => last_ident(&p.path),
            _ => "?".to_owned(),
        };
        self.check_cfg_attr(&imp.attrs, &ty);
        if let Some(entry) = attr_names(&imp.attrs)
            .into_iter()
            .find(|n| n == "pymethods" || n == "mixin")
        {
            let guarded = guarded_before(&imp.attrs, &entry, "guarded_methods");
            for item in &imp.items {
                if let ImplItem::Fn(f) = item {
                    let name = format!("{ty}::{}", f.sig.ident);
                    let line = f.sig.ident.span().start().line;
                    self.check_cfg_attr(&f.attrs, &name);
                    let skipped = attr_names(&f.attrs).iter().any(|n| n == "classattr")
                        || MACRO_SKIPS.contains(&f.sig.ident.to_string().as_str());
                    if !skipped && f.sig.unsafety.is_some() {
                        self.add(
                            line,
                            "G008",
                            &name,
                            "unsafe Python entry method cannot be left unguarded",
                        );
                    }
                    if !guarded && !skipped {
                        self.add(
                            line,
                            "G001",
                            &name,
                            "a #[pymethods] or #[kit::mixin] impl without #[guarded_methods]",
                        );
                    }
                    if !skipped {
                        self.check_params(&name, f.sig.inputs.iter(), line);
                    }
                }
            }
        }
        syn::visit::visit_item_impl(self, imp);
        self.test_hooks -= gated;
    }

    fn visit_item_fn(&mut self, f: &'ast ItemFn) {
        let gated = usize::from(gated_on_test_hooks(&f.attrs));
        self.test_hooks += gated;
        let name = f.sig.ident.to_string();
        self.check_cfg_attr(&f.attrs, &name);
        if attr_names(&f.attrs).iter().any(|n| n == "pyfunction") {
            let line = f.sig.ident.span().start().line;
            if f.sig.unsafety.is_some() {
                self.add(
                    line,
                    "G008",
                    &name,
                    "unsafe #[pyfunction] cannot be left unguarded",
                );
            }
            if !guarded_before(&f.attrs, "pyfunction", "guarded") {
                self.add(line, "G002", &name, "a #[pyfunction] without #[guarded]");
            }
            self.check_params(&name, f.sig.inputs.iter(), line);
        }
        syn::visit::visit_item_fn(self, f);
        self.test_hooks -= gated;
    }

    fn visit_item_macro(&mut self, mac: &'ast ItemMacro) {
        let name = last_ident(&mac.mac.path);
        let line = mac.mac.path.span().start().line;
        if name == "macro_rules" {
            if let Some(ident) = &mac.ident {
                self.macros_defined.insert(ident.to_string());
            }
        } else if name == "include" {
            self.add(
                line,
                "G007",
                &name,
                "include! can hide entries from the check",
            );
        } else if !self.macros_defined.contains(&name) && !HARMLESS_MACROS.contains(&name.as_str())
        {
            self.add(
                line,
                "G007",
                &name,
                "an item macro that is not defined by macro_rules! in this tree may generate entries",
            );
        }
        for kind in unguarded_in_tokens(mac.mac.tokens.clone()) {
            self.add(
                line,
                "G004",
                &name,
                &format!("`{kind}` in a macro without its guard attribute just before it"),
            );
        }
        let mut idents = Vec::new();
        idents_of(mac.mac.tokens.clone(), &mut idents);
        if idents.iter().any(|i| i == "new_closure") {
            self.add(
                line,
                "G005",
                &name,
                "`new_closure` inside a macro: the guard cannot be checked",
            );
        }
    }

    fn visit_expr_call(&mut self, call: &'ast syn::ExprCall) {
        if let Expr::Path(path) = &*call.func {
            let segments: Vec<String> = path
                .path
                .segments
                .iter()
                .map(|s| s.ident.to_string())
                .collect();
            let line = path.span().start().line;
            if segments.iter().any(|s| s == "PyCFunction") {
                let last = segments.last().map(String::as_str).unwrap_or_default();
                if last == "new_closure" {
                    let guarded = call.args.last().is_some_and(|a| match a {
                        Expr::Call(c) => matches!(&*c.func, Expr::Path(p) if last_ident(&p.path) == "guarded_closure"),
                        _ => false,
                    });
                    if !guarded {
                        self.add(
                            line,
                            "G005",
                            "new_closure",
                            "a closure handed to Python without `guarded_closure`",
                        );
                    }
                } else if last.starts_with("new") || last.starts_with("internal") {
                    self.add(
                        line,
                        "G005",
                        last,
                        "a PyCFunction constructor that takes no guard",
                    );
                }
            }
        }
        syn::visit::visit_expr_call(self, call);
    }

    fn visit_expr_macro(&mut self, mac: &'ast syn::ExprMacro) {
        self.scan_macro_tokens(&mac.mac);
        syn::visit::visit_expr_macro(self, mac);
    }

    fn visit_stmt_macro(&mut self, mac: &'ast syn::StmtMacro) {
        self.scan_macro_tokens(&mac.mac);
        syn::visit::visit_stmt_macro(self, mac);
    }
}

impl Scan {
    fn scan_macro_tokens(&mut self, mac: &syn::Macro) {
        let mut idents = Vec::new();
        idents_of(mac.tokens.clone(), &mut idents);
        let line = mac.path.span().start().line;
        if idents.iter().any(|i| i == "new_closure") {
            self.add(
                line,
                "G005",
                &last_ident(&mac.path),
                "`new_closure` inside a macro: the guard cannot be checked",
            );
        }
        for kind in unguarded_in_tokens(mac.tokens.clone()) {
            self.add(
                line,
                "G004",
                &last_ident(&mac.path),
                &format!("`{kind}` in a macro without its guard attribute"),
            );
        }
    }
}

fn rust_files(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(read) = fs::read_dir(dir) else {
        return;
    };
    let mut entries: Vec<PathBuf> = read.filter_map(Result::ok).map(|e| e.path()).collect();
    entries.sort();
    for path in entries {
        if path.is_dir() {
            rust_files(&path, out);
        } else if path.extension().is_some_and(|e| e == "rs") {
            out.push(path);
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let Some(dir) = args.first() else {
        eprintln!("usage: guard-check SRC_DIR [ALLOW_FILE]");
        return ExitCode::from(2);
    };
    let root = PathBuf::from(dir);
    let mut files = Vec::new();
    rust_files(&root, &mut files);
    if files.is_empty() {
        eprintln!("guard-check: no .rs files under {dir}");
        return ExitCode::from(2);
    }
    let mut parsed = Vec::new();
    let mut macros_defined = BTreeSet::new();
    let mut gated_files: BTreeSet<String> = BTreeSet::new();
    for path in &files {
        let Ok(src) = fs::read_to_string(path) else {
            eprintln!("cannot read {}", path.display());
            return ExitCode::from(2);
        };
        let file = match syn::parse_file(&src) {
            Ok(f) => f,
            Err(e) => {
                eprintln!("{}: {e}", path.display());
                return ExitCode::from(2);
            }
        };
        struct Defs<'a>(&'a mut BTreeSet<String>);
        impl<'ast> Visit<'ast> for Defs<'_> {
            fn visit_item_macro(&mut self, mac: &'ast ItemMacro) {
                if last_ident(&mac.mac.path) == "macro_rules"
                    && let Some(ident) = &mac.ident
                {
                    self.0.insert(ident.to_string());
                }
            }
        }
        Defs(&mut macros_defined).visit_file(&file);
        for item in &file.items {
            if let Item::Mod(m) = item
                && m.content.is_none()
                && gated_on_test_hooks(&m.attrs)
            {
                gated_files.insert(m.ident.to_string());
            }
        }
        let _ = Item::Verbatim(TokenStream::new());
        parsed.push((path.clone(), file));
    }
    let allow: BTreeMap<String, String> = args
        .get(1)
        .and_then(|p| fs::read_to_string(p).ok())
        .map(|text| {
            text.lines()
                .filter(|l| !l.trim().is_empty() && !l.trim_start().starts_with('#'))
                .filter_map(|l| {
                    let (key, reason) = l.split_once('#')?;
                    (!reason.trim().is_empty())
                        .then(|| (key.trim().to_owned(), reason.trim().to_owned()))
                })
                .collect()
        })
        .unwrap_or_default();
    let mut used: BTreeSet<String> = BTreeSet::new();
    let mut failures = 0;
    let mut checked = 0;
    for (path, file) in &parsed {
        let rel = path
            .strip_prefix(&root)
            .unwrap_or(path)
            .to_string_lossy()
            .into_owned();
        let mut scan = Scan {
            file: rel.clone(),
            violations: Vec::new(),
            macros_defined: macros_defined.clone(),
            test_hooks: usize::from(
                path.file_stem()
                    .is_some_and(|s| gated_files.contains(s.to_string_lossy().as_ref())),
            ),
        };
        scan.visit_file(file);
        checked += 1;
        for v in scan.violations {
            let key = format!("{}::{}", v.file, v.name);
            if allow.contains_key(&key) {
                used.insert(key);
                continue;
            }
            failures += 1;
            println!("{}:{}\t{}\t{}\t{}", v.file, v.line, v.code, v.name, v.what);
        }
    }
    for key in allow.keys() {
        if !used.contains(key) {
            failures += 1;
            println!("stale allow-list entry\t{key}");
        }
    }
    eprintln!("guard-check: {checked} files, {failures} violations or stale allow-list entries");
    if failures == 0 {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}
