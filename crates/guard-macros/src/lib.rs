//! `#[guarded]` on a `#[pyfunction]` and `#[guarded_methods]` on a `#[pymethods]` impl (written above
//! it, so that it expands first) make each entry take `crate::kit::recursion::Reentry` before its body and
//! hold it until the body, its locals and its by-value arguments are dropped. Nothing decides whether
//! an entry reaches Python: all of them take the guard. `crates/guard-check` verifies the attributes
//! are present and nothing else.
//!
//! `#[frameless]` on a function of the impl marks one that stands for a plain instance attribute
//! upstream (`_parent`, `_element`): it takes the stack check and the C units but counts as no frame.
//! The attribute is consumed here, before `#[pymethods]` sees the function.
//!
//! On the impl of a `#[kit::mixin]` every entry is frameless without being marked: the kit makes the
//! Python function behind each member (`def name(self, ..): return _target(self, ..)`), and that
//! function is the frame upstream has, so the native body behind it takes the C units alone, two
//! fewer than an entry that is called directly (`FORWARDED_UNITS`).
//!
//! `#[units(n)]` takes `n` C units instead of the default four, for an entry whose level was
//! measured to need fewer (`TableIter.__next__`: three, the most that keeps upstream's depth).
//!
//! `#[hit(path)]` names a function that is asked before the guard is taken: it gets the entry's
//! arguments by reference and answers `Some(value)` when the value is already at hand, `None` when
//! the entry has to run. A hit may read what the object holds and add a reference; it must run no
//! Python, drop no Python object and touch no package, so that nothing it does can reach user code
//! or hold an id past the call (`CPython` counts a C getter such as lxml's `tag` as no frame either).
//!
//! Two attributes say what a body stands for before CPython 3.11 or 3.12, where C calls and Python
//! frames share one counter, and change nothing from 3.12: `#[replaces(n)]`, the `n` builtin calls
//! upstream's body makes around the user code it reaches and the native body does not (`len(x)`
//! answered by the length slot), and `#[native_upstream]`, a method upstream has in C, which
//! stands for no Python frame.
//!
//! An entry that returns a plain value now returns `PyResult` of it, as the guard can fail with
//! `RecursionError`. `__traverse__`, `__clear__`, `__get__` and `#[classattr]` are left alone;
//! `unsafe fn` Python entries are rejected at compile time rather than silently left unguarded.

use proc_macro::TokenStream;
use quote::quote;
use syn::{Attribute, ImplItem, ImplItemFn, ItemFn, ReturnType, Type, parse_macro_input};

/// `__get__` is left alone as well: CPython looks special methods up through it and discards what it
/// raises (`slot_tp_iter` turns it into "object is not iterable"), and the one in this crate only
/// binds a method.
const UNGUARDED: &[&str] = &["__traverse__", "__clear__", "__get__"];

fn is_result(output: &ReturnType) -> bool {
    match output {
        ReturnType::Type(_, ty) => match &**ty {
            Type::Path(path) => path
                .path
                .segments
                .last()
                .is_some_and(|s| s.ident == "PyResult" || s.ident == "Result"),
            _ => false,
        },
        ReturnType::Default => false,
    }
}

fn has_attr(attrs: &[Attribute], name: &str) -> bool {
    attrs
        .iter()
        .any(|a| a.path().segments.last().is_some_and(|s| s.ident == name))
}

fn number_of(attrs: &[Attribute], name: &str) -> Option<usize> {
    attrs.iter().find(|a| a.path().is_ident(name)).map(|a| {
        a.parse_args::<syn::LitInt>()
            .and_then(|n| n.base10_parse())
            .unwrap_or_else(|_| panic!("#[{name}(n)] takes an integer"))
    })
}

/// Special methods the interpreter reaches through a type slot, as it does a getter.
const SLOT_METHODS: &[&str] = &[
    "__len__",
    "__eq__",
    "__ne__",
    "__lt__",
    "__le__",
    "__gt__",
    "__ge__",
    "__iter__",
    "__next__",
    "__getitem__",
    "__setitem__",
    "__delitem__",
    "__contains__",
    "__hash__",
    "__bool__",
    "__str__",
    "__repr__",
    "__getattr__",
    "__setattr__",
    "__delattr__",
];

/// The [`Form`] a function of an impl stands for, which fixes what it costs before CPython 3.12.
fn form_of(f: &ImplItemFn) -> &'static str {
    if has_attr(&f.attrs, "native_upstream") {
        "Native"
    } else if has_attr(&f.attrs, "getter")
        || has_attr(&f.attrs, "setter")
        || has_attr(&f.attrs, "deleter")
    {
        "Accessor"
    } else if has_attr(&f.attrs, "new") || SLOT_METHODS.contains(&f.sig.ident.to_string().as_str())
    {
        "Slot"
    } else {
        "Function"
    }
}

#[allow(clippy::too_many_arguments)]
fn guard(
    sig: &mut syn::Signature,
    block: &mut syn::Block,
    frameless: bool,
    forwarded: bool,
    units: Option<usize>,
    form: &str,
    replaces: usize,
    hit: Option<syn::Path>,
) {
    let result = is_result(&sig.output);
    let hit = hit.map(|path| {
        let args = sig.inputs.iter().map(|input| match input {
            syn::FnArg::Receiver(_) => quote!(self),
            syn::FnArg::Typed(typed) => match &*typed.pat {
                syn::Pat::Ident(ident) => {
                    let ident = &ident.ident;
                    quote!(&#ident)
                }
                _ => panic!("#[hit] needs every parameter named"),
            },
        });
        quote! {
            if let ::core::option::Option::Some(__hit) = #path(#(#args),*) {
                return ::core::result::Result::Ok(__hit);
            }
        }
    });
    let form = syn::Ident::new(form, proc_macro2::Span::call_site());
    let enter = match (frameless, units) {
        (true, None) if forwarded && replaces > 0 => {
            quote!(crate::kit::recursion::Reentry::enter_replacing_attached(crate::kit::recursion::Form::Forwarded, #replaces))
        }
        (true, None) if forwarded => {
            quote!(crate::kit::recursion::Reentry::enter_forwarded_attached())
        }
        (true, None) => quote!(crate::kit::recursion::Reentry::enter_frameless_attached()),
        (false, None) if replaces > 0 => {
            quote!(crate::kit::recursion::Reentry::enter_replacing_attached(crate::kit::recursion::Form::#form, #replaces))
        }
        (false, None) => {
            quote!(crate::kit::recursion::Reentry::enter_form_attached(crate::kit::recursion::Form::#form))
        }
        (frameless, Some(units)) => {
            quote!(crate::kit::recursion::Reentry::enter_attached_units(#units, !#frameless))
        }
    };
    let ret: Type = match &sig.output {
        ReturnType::Type(_, ty) => (**ty).clone(),
        ReturnType::Default => syn::parse_quote!(()),
    };
    let body = &*block;
    let stmts = if result {
        quote!({
            let _reentry = {
                #hit
                #enter?
            };
            crate::kit::recursion::run::<#ret, _>(move || #body)
        })
    } else {
        quote!({
            let _reentry = {
                #hit
                #enter?
            };
            ::core::result::Result::Ok(crate::kit::recursion::run::<#ret, _>(move || #body))
        })
    };
    if !result {
        sig.output = syn::parse_quote!(-> ::pyo3::PyResult<#ret>);
    }
    *block = syn::parse2(stmts).expect("a block");
}

fn eligible(f: &ImplItemFn) -> bool {
    f.sig.unsafety.is_none()
        && !has_attr(&f.attrs, "classattr")
        && !UNGUARDED.contains(&f.sig.ident.to_string().as_str())
        && f.sig.asyncness.is_none()
}

#[proc_macro_attribute]
pub fn guarded_methods(_args: TokenStream, item: TokenStream) -> TokenStream {
    let mut imp = parse_macro_input!(item as syn::ItemImpl);
    let mixin = has_attr(&imp.attrs, "mixin");
    for it in &mut imp.items {
        if let ImplItem::Fn(f) = it {
            if f.sig.unsafety.is_some()
                && !has_attr(&f.attrs, "classattr")
                && !UNGUARDED.contains(&f.sig.ident.to_string().as_str())
            {
                return syn::Error::new_spanned(
                    f.sig.unsafety,
                    "#[guarded_methods] does not allow unsafe Python entry methods",
                )
                .to_compile_error()
                .into();
            }
            if eligible(f) {
                let frameless = mixin || has_attr(&f.attrs, "frameless");
                let forwarded = mixin;
                let units = number_of(&f.attrs, "units");
                let replaces = number_of(&f.attrs, "replaces").unwrap_or(0);
                let form = form_of(f);
                let hit = f.attrs.iter().find(|a| a.path().is_ident("hit")).map(|a| {
                    a.parse_args::<syn::Path>()
                        .unwrap_or_else(|_| panic!("#[hit(path)] takes a function path"))
                });
                f.attrs.retain(|a| {
                    !["frameless", "units", "replaces", "native_upstream", "hit"]
                        .iter()
                        .any(|name| a.path().is_ident(name))
                });
                guard(
                    &mut f.sig,
                    &mut f.block,
                    frameless,
                    forwarded,
                    units,
                    form,
                    replaces,
                    hit,
                );
            }
        }
    }
    quote!(#imp).into()
}

#[proc_macro_attribute]
pub fn guarded(_args: TokenStream, item: TokenStream) -> TokenStream {
    let mut f = parse_macro_input!(item as ItemFn);
    if let Some(unsafety) = f.sig.unsafety {
        return syn::Error::new_spanned(
            unsafety,
            "#[guarded] does not allow unsafe Python entry functions",
        )
        .to_compile_error()
        .into();
    }
    guard(
        &mut f.sig,
        &mut f.block,
        false,
        false,
        None,
        "Function",
        0,
        None,
    );
    quote!(#f).into()
}
