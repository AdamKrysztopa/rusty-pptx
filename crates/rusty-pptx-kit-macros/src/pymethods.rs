//! `#[kit::pymethods("pptx.module.Class", gc)]`: `#[pymethods]` whose members take their signature and
//! descriptor kind from the ledger row `<class id>.<member>`.
//!
//! * a method, classmethod or staticmethod with a row gets the row's `text_signature`;
//! * a rowless Cython compatibility method with custom argument binding may supply its display
//!   signature with `#[cython_signature("...")]`;
//! * `#[new]` gets the class row's;
//! * a getter or setter of a `property-ro` / `property-rw` row becomes a hidden method that the
//!   class's `property` wraps when the class is added to the module;
//! * a magic method with a row (`__init__`, `__getitem__`, ...) becomes a hidden method that a
//!   descriptor named as upstream names it forwards to, since PyO3 refuses a text signature on a
//!   magic method and its slot wrapper cannot report the upstream parameters;
//! * `gc` adds `__traverse__` and `__clear__` over the fields `kit::pyclass` collected.

use proc_macro2::{TokenStream, TokenTree};
use quote::{format_ident, quote};
use syn::parse::{Parse, ParseStream};
use syn::{Attribute, ImplItem, ImplItemFn, ItemImpl, LitStr, Token, Type};

use crate::ledger;
use crate::sig::{self, Recv};

struct Args {
    class: Option<LitStr>,
    gc: bool,
    iterator: bool,
    generator: bool,
}

impl Parse for Args {
    fn parse(input: ParseStream<'_>) -> syn::Result<Self> {
        let mut args = Args {
            class: None,
            gc: false,
            iterator: false,
            generator: false,
        };
        while !input.is_empty() {
            if input.peek(LitStr) {
                let class: LitStr = input.parse()?;
                if args.class.is_some() {
                    return Err(syn::Error::new(class.span(), "expected one class id"));
                }
                args.class = Some(class);
            } else {
                let id: syn::Ident = input.parse()?;
                match id.to_string().as_str() {
                    "gc" if args.gc => {
                        return Err(syn::Error::new(id.span(), "duplicate `gc` option"));
                    }
                    "gc" => args.gc = true,
                    "iterator" | "generator" if args.iterator => {
                        return Err(syn::Error::new(
                            id.span(),
                            "choose one of `iterator` or `generator`",
                        ));
                    }
                    "iterator" => args.iterator = true,
                    "generator" => {
                        args.iterator = true;
                        args.generator = true;
                    }
                    _ => {
                        return Err(syn::Error::new(
                            id.span(),
                            "expected a class id, `gc`, `iterator` or `generator`",
                        ));
                    }
                }
            }
            if !input.is_empty() {
                input.parse::<Token![,]>()?;
            }
        }
        Ok(args)
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Role {
    Method,
    Class,
    Static,
    New,
    Getter,
    Setter,
    Other,
}

struct Pyo3Items {
    items: Vec<(String, TokenStream)>,
}

fn split_pyo3(attr: &Attribute) -> syn::Result<Pyo3Items> {
    let list = attr.meta.require_list()?;
    let mut items = Vec::new();
    let mut current: Vec<TokenTree> = Vec::new();
    let flush = |current: &mut Vec<TokenTree>, items: &mut Vec<(String, TokenStream)>| {
        if let Some(TokenTree::Ident(id)) = current.first() {
            items.push((id.to_string(), current.drain(..).collect()));
        } else {
            current.clear();
        }
    };
    for tt in list.tokens.clone() {
        match &tt {
            TokenTree::Punct(p) if p.as_char() == ',' => flush(&mut current, &mut items),
            _ => current.push(tt),
        }
    }
    flush(&mut current, &mut items);
    Ok(Pyo3Items { items })
}

fn literal_of(tokens: &TokenStream) -> Option<String> {
    let lit: Option<LitStr> = syn::parse2::<NameValue>(tokens.clone())
        .ok()
        .map(|n| n.value);
    lit.map(|l| l.value())
}

struct NameValue {
    value: LitStr,
}

impl Parse for NameValue {
    fn parse(input: ParseStream<'_>) -> syn::Result<Self> {
        input.parse::<syn::Ident>()?;
        input.parse::<Token![=]>()?;
        Ok(NameValue {
            value: input.parse()?,
        })
    }
}

struct Analysis {
    role: Role,
    pyname: String,
    has_text_signature: bool,
}

fn analyse(f: &ImplItemFn) -> syn::Result<Analysis> {
    let mut role = Role::Method;
    let mut explicit: Option<String> = None;
    let mut getter_name = None;
    let mut has_text_signature = false;
    let mut other = false;
    for attr in &f.attrs {
        let path = attr.path();
        if path.is_ident("getter") || path.is_ident("setter") {
            role = if path.is_ident("getter") {
                Role::Getter
            } else {
                Role::Setter
            };
            if let Ok(id) = attr.parse_args::<syn::Ident>() {
                getter_name = Some(id.to_string());
            }
        } else if path.is_ident("classmethod") {
            role = Role::Class;
        } else if path.is_ident("staticmethod") {
            role = Role::Static;
        } else if path.is_ident("new") {
            role = Role::New;
        } else if path.is_ident("classattr") || path.is_ident("deleter") {
            other = true;
        } else if path.is_ident("pyo3") {
            for (key, tokens) in split_pyo3(attr)?.items {
                match key.as_str() {
                    "name" => explicit = literal_of(&tokens),
                    "text_signature" => has_text_signature = true,
                    _ => {}
                }
            }
        }
    }
    if other {
        role = Role::Other;
    }
    let ident = syn::ext::IdentExt::unraw(&f.sig.ident).to_string();
    let pyname = match role {
        Role::New => "__new__".to_owned(),
        Role::Getter => explicit
            .or(getter_name.clone())
            .unwrap_or_else(|| ident.strip_prefix("get_").unwrap_or(&ident).to_owned()),
        Role::Setter => explicit
            .or(getter_name.clone())
            .unwrap_or_else(|| ident.strip_prefix("set_").unwrap_or(&ident).to_owned()),
        _ => explicit.unwrap_or(ident),
    };
    Ok(Analysis {
        role,
        pyname,
        has_text_signature,
    })
}

fn rename(f: &mut ImplItemFn, hidden: &str, drop_roles: bool) -> syn::Result<()> {
    let mut kept = Vec::new();
    for attr in std::mem::take(&mut f.attrs) {
        let path = attr.path();
        if drop_roles && (path.is_ident("getter") || path.is_ident("setter")) {
            continue;
        }
        if path.is_ident("pyo3") {
            let items = split_pyo3(&attr)?.items;
            if items.iter().any(|(k, _)| k == "name") {
                let rest: Vec<TokenStream> = items
                    .into_iter()
                    .filter(|(k, _)| k != "name")
                    .map(|(_, t)| t)
                    .collect();
                if !rest.is_empty() {
                    kept.push(syn::parse_quote!(#[pyo3(#(#rest),*)]));
                }
                continue;
            }
        }
        kept.push(attr);
    }
    kept.push(syn::parse_quote!(#[pyo3(name = #hidden)]));
    f.attrs = kept;
    Ok(())
}

/// Dunder names the interpreter calls by lookup, not through a type slot: an ordinary method
/// descriptor carries their signature.
const NOT_A_SLOT: &[&str] = &["__enter__", "__copy__", "__fspath__", "__sizeof__"];

/// What the class's `property` needs of one native property: the Python functions of its row that
/// wrap the native getter and setter.
struct Prop {
    name: String,
    has_get: bool,
    has_set: bool,
    module: String,
    qualname: String,
    get_params: Vec<TokenStream>,
    get_ret: TokenStream,
    set_params: Vec<TokenStream>,
}

/// What a native `classmethod` or `staticmethod` needs to be wrapped in a Python forwarder.
struct CallableSpec {
    name: String,
    hidden: String,
    is_classmethod: bool,
    module: String,
    qualname: String,
    params: Vec<TokenStream>,
    ret: TokenStream,
    has_doc: bool,
}

fn sig_flags(f: &ImplItemFn) -> (bool, bool) {
    let mut has_varargs = false;
    let mut has_default = false;
    for attr in &f.attrs {
        if !attr.path().is_ident("pyo3") {
            continue;
        }
        let Ok(items) = split_pyo3(attr) else {
            continue;
        };
        for (key, tokens) in items.items {
            if key == "signature" {
                let text = tokens.to_string();
                if text.contains('*') {
                    has_varargs = true;
                }
                // `signature = (...)` always has one `=` before `(`, so check inside `(...)`.
                if let Some(inner) = text.split_once('(').map(|(_, rest)| rest)
                    && inner.contains('=')
                {
                    has_default = true;
                }
            }
        }
    }
    (has_varargs, has_default)
}

fn is_python_type(ty: &Type) -> bool {
    let Type::Path(p) = ty else { return false };
    p.path.segments.last().is_some_and(|s| s.ident == "Python")
}

fn is_option_type(ty: &Type) -> bool {
    let Type::Path(p) = ty else { return false };
    p.path.segments.last().is_some_and(|s| s.ident == "Option")
}

fn simple_rust_params(f: &ImplItemFn, is_classmethod: bool) -> Option<Vec<TokenStream>> {
    let mut out = Vec::new();
    let mut first = true;
    for arg in &f.sig.inputs {
        let syn::FnArg::Typed(pat_ty) = arg else {
            return None;
        };
        if is_python_type(&pat_ty.ty) {
            continue;
        }
        if is_option_type(&pat_ty.ty) {
            return None;
        }
        let syn::Pat::Ident(pat_ident) = &*pat_ty.pat else {
            return None;
        };
        let raw = syn::ext::IdentExt::unraw(&pat_ident.ident).to_string();
        let name = if first && is_classmethod {
            raw.trim_start_matches('_').to_owned()
        } else {
            raw
        };
        if name.is_empty() {
            return None;
        }
        first = false;
        out.push(quote! {
            crate::kit::surface::ParamSpec {
                name: #name,
                kind: 1u8,
                default: crate::kit::surface::DefaultSpec::Required,
                annotation: ::std::option::Option::None,
            }
        });
    }
    Some(out)
}

fn rename_as_hidden_static(f: &mut ImplItemFn, hidden: &str) -> syn::Result<()> {
    let mut kept = Vec::new();
    for attr in std::mem::take(&mut f.attrs) {
        let path = attr.path();
        if path.is_ident("classmethod") || path.is_ident("staticmethod") {
            continue;
        }
        if path.is_ident("pyo3") {
            let items = split_pyo3(&attr)?.items;
            let rest: Vec<TokenStream> = items
                .into_iter()
                .filter(|(k, _)| k != "name" && k != "signature" && k != "text_signature")
                .map(|(_, t)| t)
                .collect();
            if !rest.is_empty() {
                kept.push(syn::parse_quote!(#[pyo3(#(#rest),*)]));
            }
            continue;
        }
        kept.push(attr);
    }
    kept.push(syn::parse_quote!(#[staticmethod]));
    kept.push(syn::parse_quote!(#[pyo3(name = #hidden)]));
    f.attrs = kept;
    Ok(())
}

pub fn expand(attr: TokenStream, item: TokenStream) -> syn::Result<TokenStream> {
    let args: Args = syn::parse2(attr)?;
    let mut imp: ItemImpl = syn::parse2(item)?;
    let self_ident = match &*imp.self_ty {
        Type::Path(p) => p.path.segments.last().map(|s| s.ident.clone()),
        _ => None,
    }
    .ok_or_else(|| syn::Error::new_spanned(&imp.self_ty, "kit::pymethods needs a named type"))?;
    let ledger = match &args.class {
        Some(_) => {
            Some(ledger::get().map_err(|e| syn::Error::new(proc_macro2::Span::call_site(), e))?)
        }
        None => None,
    };
    let class_id = args.class.as_ref().map(LitStr::value);
    if let (Some(ledger), Some(id), Some(lit)) = (ledger, class_id.as_deref(), args.class.as_ref())
    {
        let prefix = format!("{id}.");
        if !ledger
            .rows
            .keys()
            .any(|k| k == id || k.starts_with(&prefix))
        {
            return Err(syn::Error::new(
                lit.span(),
                format!("no ledger row for `{id}` or its members: fix the id or leave it out"),
            ));
        }
    }

    let returns: Vec<TokenStream> = if imp.generics.params.is_empty() {
        imp.items
            .iter()
            .filter_map(|item| match item {
                ImplItem::Fn(f) if f.sig.generics.params.is_empty() => {
                    Some(crate::ret::probes(&f.sig.output, Some(&imp.self_ty)))
                }
                _ => None,
            })
            .collect()
    } else {
        Vec::new()
    };

    let mut renamed: Vec<TokenStream> = Vec::new();
    let mut methods: Vec<TokenStream> = Vec::new();
    let mut sig_fns: Vec<TokenStream> = Vec::new();
    let mut tramps: Vec<TokenStream> = Vec::new();
    let mut properties: Vec<Prop> = Vec::new();
    let mut callables: Vec<CallableSpec> = Vec::new();
    let mut init_params: Option<Vec<TokenStream>> = None;
    let mut has_new = false;

    for item in &mut imp.items {
        let ImplItem::Fn(f) = item else { continue };
        let info = analyse(f)?;
        if let Some(index) = f
            .attrs
            .iter()
            .position(|attr| attr.path().is_ident("cython_signature"))
        {
            let attr = f.attrs.remove(index);
            if class_id.is_some() || info.role != Role::Method || info.has_text_signature {
                return Err(syn::Error::new_spanned(
                    attr,
                    "cython_signature applies only to rowless methods with custom binding",
                ));
            }
            let signature = attr.parse_args::<LitStr>()?;
            f.attrs
                .push(syn::parse_quote!(#[pyo3(text_signature = #signature)]));
        }
        crate::docs::strip(&mut f.attrs);
        let (Some(ledger), Some(class_id)) = (ledger, class_id.as_deref()) else {
            if matches!(info.role, Role::Class | Role::Static) {
                let (has_varargs, has_default) = sig_flags(f);
                let is_classmethod = info.role == Role::Class;
                if !has_varargs
                    && !has_default
                    && let Some(specs) = simple_rust_params(f, is_classmethod)
                    && crate::pyfunction::forward_guard(&mut f.block)
                {
                    let hidden = format!(
                        "__kit_{}_{}",
                        if is_classmethod { "cm" } else { "sm" },
                        info.pyname
                    );
                    rename_as_hidden_static(f, &hidden)?;
                    callables.push(CallableSpec {
                        name: info.pyname.clone(),
                        hidden,
                        is_classmethod,
                        // The installed class supplies its actual module and name.
                        module: String::new(),
                        qualname: format!("{self_ident}.{}", info.pyname),
                        params: specs,
                        ret: quote!(::std::option::Option::None),
                        has_doc: false,
                    });
                }
            }
            continue;
        };
        let row_id = format!("{class_id}.{}", info.pyname);
        if matches!(
            info.role,
            Role::Getter | Role::Method | Role::Class | Role::Static
        ) && let Some(id) = ledger.member_id(class_id, &info.pyname)
        {
            crate::docs::push(&mut f.attrs, ledger, &id);
        }
        let ident = f.sig.ident.clone();
        let err = |msg: String| syn::Error::new_spanned(&ident, msg);
        match info.role {
            Role::Getter | Role::Setter => {
                let Some(row) = ledger.member(class_id, &info.pyname) else {
                    continue;
                };
                if row.kind != "property-ro" && row.kind != "property-rw" {
                    continue;
                }
                let getter = info.role == Role::Getter;
                // The getter keeps the property's name: `property` words its errors from it.
                let hidden = if getter {
                    info.pyname.clone()
                } else {
                    format!("__kit_set_{}", info.pyname)
                };
                let id = ledger
                    .member_id(class_id, &info.pyname)
                    .ok_or_else(|| err(format!("no ledger row for `{row_id}`")))?;
                let segments: Vec<&str> = id.rsplitn(3, '.').collect();
                let [_, class, module] = segments.as_slice() else {
                    return Err(err(format!("`{id}` is no member row")));
                };
                let (class, module) = ((*class).to_owned(), (*module).to_owned());
                // The Python function of the row calls this one and is the frame upstream has.
                if !crate::pyfunction::forward_guard(&mut f.block) {
                    return Err(err(format!(
                        "`{row_id}`: a native property takes the forwarded guard behind its generated Python function; \
                         put #[guard_macros::guarded_methods] above #[kit::pymethods] and leave `#[frameless]` and `#[units]` off it"
                    )));
                }
                let prop = match properties.iter().position(|p| p.name == info.pyname) {
                    Some(at) => &mut properties[at],
                    None => {
                        properties.push(Prop {
                            name: info.pyname.clone(),
                            has_get: false,
                            has_set: false,
                            module,
                            qualname: format!("{class}.{}", info.pyname),
                            get_params: Vec::new(),
                            get_ret: quote!(::std::option::Option::None),
                            set_params: Vec::new(),
                        });
                        properties.last_mut().expect("just pushed")
                    }
                };
                if getter {
                    let params = row
                        .params
                        .as_ref()
                        .ok_or_else(|| err(format!("`{row_id}` has no signature")))?;
                    prop.has_get = true;
                    prop.get_params = sig::param_specs(params, Recv::Static).map_err(err)?;
                    prop.get_ret = match &row.ret {
                        Some(text) => quote!(::std::option::Option::Some(#text)),
                        None => quote!(::std::option::Option::None),
                    };
                } else {
                    let params = row
                        .setter
                        .as_ref()
                        .ok_or_else(|| err(format!("`{row_id}` has no setter signature")))?;
                    prop.has_set = true;
                    prop.set_params = sig::param_specs(params, Recv::Static).map_err(err)?;
                }
                rename(f, &hidden, true)?;
            }
            Role::New => {
                has_new = true;
                let Some(row) = ledger.rows.get(class_id) else {
                    continue;
                };
                let Some(params) = &row.params else { continue };
                if info.has_text_signature {
                    return Err(err(format!(
                        "text_signature is generated from contracts/public.json; remove it from `{row_id}`"
                    )));
                }
                let text = sig::text_signature(params, Recv::Constructor).map_err(err)?;
                f.attrs
                    .push(syn::parse_quote!(#[pyo3(text_signature = #text)]));
            }
            Role::Method | Role::Class | Role::Static => {
                if matches!(info.role, Role::Class | Role::Static) {
                    let (has_varargs, has_default) = sig_flags(f);
                    if !has_varargs {
                        let is_classmethod = info.role == Role::Class;
                        let hidden = format!(
                            "__kit_{}_{}",
                            if is_classmethod { "cm" } else { "sm" },
                            info.pyname
                        );
                        if let Some(row) = ledger.member(class_id, &info.pyname)
                            && let Some(params) = &row.params
                            && matches!(row.kind.as_str(), "classmethod" | "staticmethod")
                        {
                            if info.has_text_signature {
                                return Err(err(format!(
                                    "text_signature is generated from contracts/public.json; remove it from `{row_id}`"
                                )));
                            }
                            if crate::pyfunction::forward_guard(&mut f.block) {
                                let id = ledger
                                    .member_id(class_id, &info.pyname)
                                    .ok_or_else(|| err(format!("no ledger row for `{row_id}`")))?;
                                let segments: Vec<&str> = id.rsplitn(3, '.').collect();
                                let [_, class, module] = segments.as_slice() else {
                                    return Err(err(format!("`{id}` is no member row")));
                                };
                                let mut specs =
                                    sig::param_specs(params, Recv::Static).map_err(err)?;
                                // Private ledger signatures describe the bound method and omit cls.
                                if is_classmethod && params.first().is_none_or(|p| p.name != "cls")
                                {
                                    specs.insert(
                                        0,
                                        quote! {
                                            crate::kit::surface::ParamSpec {
                                                name: "cls",
                                                kind: 1u8,
                                                default: crate::kit::surface::DefaultSpec::Required,
                                                annotation: ::std::option::Option::None,
                                            }
                                        },
                                    );
                                }
                                let ret = match &row.ret {
                                    Some(text) => quote!(::std::option::Option::Some(#text)),
                                    None => quote!(::std::option::Option::None),
                                };
                                rename_as_hidden_static(f, &hidden)?;
                                callables.push(CallableSpec {
                                    name: info.pyname.clone(),
                                    hidden,
                                    is_classmethod,
                                    module: (*module).to_owned(),
                                    qualname: format!("{class}.{}", info.pyname),
                                    params: specs,
                                    ret,
                                    has_doc: true,
                                });
                                continue;
                            }
                        } else if !has_default
                            && let Some(specs) = simple_rust_params(f, is_classmethod)
                            && let Some((module, class)) = class_id.rsplit_once('.')
                            && crate::pyfunction::forward_guard(&mut f.block)
                        {
                            rename_as_hidden_static(f, &hidden)?;
                            callables.push(CallableSpec {
                                name: info.pyname.clone(),
                                hidden,
                                is_classmethod,
                                module: module.to_owned(),
                                qualname: format!("{class}.{}", info.pyname),
                                params: specs,
                                ret: quote!(::std::option::Option::None),
                                has_doc: false,
                            });
                            continue;
                        }
                    }
                }
                let Some(row) = ledger.member(class_id, &info.pyname) else {
                    continue;
                };
                let (Some(params), true) = (
                    &row.params,
                    matches!(
                        row.kind.as_str(),
                        "method" | "classmethod" | "staticmethod" | "function"
                    ),
                ) else {
                    continue;
                };
                if info.has_text_signature {
                    return Err(err(format!(
                        "text_signature is generated from contracts/public.json; remove it from `{row_id}`"
                    )));
                }
                let recv = match info.role {
                    Role::Class => Recv::Class,
                    Role::Static => Recv::Static,
                    _ => Recv::Instance,
                };
                let magic = info.pyname.starts_with("__")
                    && info.pyname.ends_with("__")
                    && !NOT_A_SLOT.contains(&info.pyname.as_str());
                // A magic method that takes nothing but `self` keeps its slot: a descriptor in its
                // place costs a lookup and a recursion level on every `len()` and `iter()`. The
                // slot wrapper's `__doc__` is CPython's (DIV-221).
                let takes_nothing = params.len() <= 1 && info.pyname != "__init__";
                if magic && takes_nothing {
                    continue;
                }
                let text = sig::text_signature(params, recv).map_err(err)?;
                if info.role == Role::Method && params.first().is_some_and(|p| p.name == "self") {
                    let specs = sig::param_specs(params, Recv::Instance).map_err(err)?;
                    let name = &info.pyname;
                    let id = ledger
                        .member_id(class_id, &info.pyname)
                        .ok_or_else(|| err(format!("no ledger row for `{row_id}`")))?;
                    let segments: Vec<&str> = id.rsplitn(3, '.').collect();
                    let [_, class, module] = segments.as_slice() else {
                        return Err(err(format!("`{id}` is no member row")));
                    };
                    let qualname = format!("{class}.{name}");
                    let ret = match &row.ret {
                        Some(text) => quote!(::std::option::Option::Some(#text)),
                        None => quote!(::std::option::Option::None),
                    };
                    let at = methods.len();
                    let sig_static = format_ident!("__KIT_SIG_{}", at);
                    // A member a magic descriptor forwards has the descriptor's own bound method;
                    // any other has the bound method the kit makes.
                    let bound = if magic {
                        quote!(::std::option::Option::None)
                    } else {
                        let bound_fn = format_ident!("__kit_bound_{}", at);
                        sig_fns.push(quote! {
                            unsafe extern "C" fn #bound_fn(
                                slf: *mut ::pyo3::ffi::PyObject,
                                args: *mut ::pyo3::ffi::PyObject,
                                kwargs: *mut ::pyo3::ffi::PyObject,
                            ) -> *mut ::pyo3::ffi::PyObject {
                                // SAFETY: wrap_method installs this private trampoline with
                                // METH_VARARGS | METH_KEYWORDS and CPython lends it the arguments.
                                unsafe { crate::kit::surface::bound_call(slf, args, kwargs, &#sig_static) }
                            }
                        });
                        quote!(::std::option::Option::Some(#bound_fn))
                    };
                    sig_fns.push(quote! {
                        static #sig_static: crate::kit::surface::MethodSig = crate::kit::surface::MethodSig {
                            name: #name,
                            module: #module,
                            qualname: #qualname,
                            params: &[#(#specs),*],
                            ret: #ret,
                            text: #text,
                            bound: #bound,
                            state: crate::kit::surface::MethodState::new(),
                        };
                    });
                    methods.push(quote!(&#sig_static));
                }
                if magic {
                    if recv != Recv::Instance {
                        return Err(err(format!(
                            "`{row_id}`: a magic classmethod or staticmethod is not supported"
                        )));
                    }
                    let bare = info.pyname.trim_matches('_');
                    // Named for the class too: `super().__init__()` of a subclass reaches the base's
                    // descriptor, which must find the base's method, not the subclass's.
                    let hidden = format!("__kit_{bare}_{self_ident}");
                    rename(f, &hidden, false)?;
                    let tramp = format_ident!("__kit_tramp_{}", renamed.len());
                    let name_c = syn::LitCStr::new(
                        &std::ffi::CString::new(info.pyname.clone()).unwrap_or_default(),
                        proc_macro2::Span::call_site(),
                    );
                    let hidden_c = syn::LitCStr::new(
                        &std::ffi::CString::new(hidden.clone()).unwrap_or_default(),
                        proc_macro2::Span::call_site(),
                    );
                    let doc = format!("{}{}\n--\n\n", info.pyname, text);
                    let doc_c = syn::LitCStr::new(
                        &std::ffi::CString::new(doc).unwrap_or_default(),
                        proc_macro2::Span::call_site(),
                    );
                    let state = format_ident!("__KIT_HIDDEN_{}", renamed.len());
                    tramps.push(quote! {
                        static #state: crate::kit::surface::HiddenName =
                            crate::kit::surface::HiddenName::new(#hidden_c);

                        unsafe extern "C" fn #tramp(
                            slf: *mut ::pyo3::ffi::PyObject,
                            args: *mut ::pyo3::ffi::PyObject,
                            kwargs: *mut ::pyo3::ffi::PyObject,
                        ) -> *mut ::pyo3::ffi::PyObject {
                            // SAFETY: apply installs this private trampoline with
                            // METH_VARARGS | METH_KEYWORDS and CPython lends it the arguments.
                            unsafe { crate::kit::surface::forward(slf, args, kwargs, &#state, #name_c) }
                        }
                    });
                    renamed.push(quote! {
                        crate::kit::surface::Renamed {
                            name: #name_c,
                            hidden: #hidden_c,
                            signature: #doc_c,
                            forward: #tramp,
                            state: &#state,
                        }
                    });
                    if info.pyname == "__init__" {
                        init_params = Some(sig::param_specs(params, Recv::Instance).map_err(err)?);
                    }
                } else {
                    f.attrs
                        .push(syn::parse_quote!(#[pyo3(text_signature = #text)]));
                }
            }
            Role::Other => {}
        }
    }

    if let (Some(ledger), Some(class_id)) = (ledger, class_id.as_deref()) {
        for Prop {
            name,
            has_get,
            has_set,
            ..
        } in &properties
        {
            let row_id = format!("{class_id}.{name}");
            let kind = ledger
                .member(class_id, name)
                .map_or("", |row| row.kind.as_str());
            let span = proc_macro2::Span::call_site();
            if !has_get {
                return Err(syn::Error::new(
                    span,
                    format!("`{row_id}` is a property in the ledger but has no #[getter]"),
                ));
            }
            if kind == "property-rw" && !has_set {
                return Err(syn::Error::new(
                    span,
                    format!("`{row_id}` is property-rw in the ledger but has no #[setter]"),
                ));
            }
            if kind == "property-ro" && *has_set {
                return Err(syn::Error::new(
                    span,
                    format!("`{row_id}` is property-ro in the ledger but has a #[setter]"),
                ));
            }
        }
        let _ = has_new;
    }

    let guard = quote! { let _reentry = crate::kit::recursion::Reentry::enter_attached()?; };
    let next_guard =
        quote! { let _reentry = crate::kit::recursion::Reentry::enter_iterator_attached()?; };
    if args.iterator {
        imp.items.push(syn::parse_quote! {
            fn __iter__(slf: ::pyo3::PyRef<'_, Self>) -> ::pyo3::PyResult<::pyo3::PyRef<'_, Self>> {
                #guard
                ::std::result::Result::Ok(slf)
            }
        });
        imp.items.push(syn::parse_quote! {
            fn __next__(
                &self,
                py: ::pyo3::Python<'_>,
            ) -> ::pyo3::PyResult<::std::option::Option<::pyo3::Py<::pyo3::PyAny>>> {
                #next_guard
                self.core.next(py)
            }
        });
    }
    if args.generator {
        imp.items.push(syn::parse_quote! {
            #[getter(__name__)]
            fn __kit_get_name(slf: &::pyo3::Bound<'_, Self>) -> ::pyo3::PyResult<::pyo3::Py<::pyo3::PyAny>> {
                #guard
                let owner = slf.get_type().name()?.to_string();
                slf.get().core.name(slf.py(), crate::kit::iter::Which::Name, &owner)
            }
        });
        imp.items.push(syn::parse_quote! {
            #[setter(__name__)]
            fn __kit_set_name(&self, value: ::std::option::Option<&::pyo3::Bound<'_, ::pyo3::PyAny>>) -> ::pyo3::PyResult<()> {
                #guard
                self.core.set_name(crate::kit::iter::Which::Name, value)
            }
        });
        imp.items.push(syn::parse_quote! {
            #[deleter(__name__)]
            fn __kit_del_name(&self) -> ::pyo3::PyResult<()> {
                #guard
                self.core.set_name(crate::kit::iter::Which::Name, ::std::option::Option::None)
            }
        });
        imp.items.push(syn::parse_quote! {
            #[deleter(__qualname__)]
            fn __kit_del_qualname(&self) -> ::pyo3::PyResult<()> {
                #guard
                self.core.set_name(crate::kit::iter::Which::Qualname, ::std::option::Option::None)
            }
        });
        imp.items.push(syn::parse_quote! {
            #[getter(__qualname__)]
            fn __kit_get_qualname(slf: &::pyo3::Bound<'_, Self>) -> ::pyo3::PyResult<::pyo3::Py<::pyo3::PyAny>> {
                #guard
                let owner = slf.get_type().name()?.to_string();
                slf.get().core.name(slf.py(), crate::kit::iter::Which::Qualname, &owner)
            }
        });
        imp.items.push(syn::parse_quote! {
            #[setter(__qualname__)]
            fn __kit_set_qualname(&self, value: ::std::option::Option<&::pyo3::Bound<'_, ::pyo3::PyAny>>) -> ::pyo3::PyResult<()> {
                #guard
                self.core.set_name(crate::kit::iter::Which::Qualname, value)
            }
        });
        imp.items.push(syn::parse_quote! {
            #[pyo3(signature = (*args, **kwargs))]
            fn close(
                &self,
                py: ::pyo3::Python<'_>,
                args: &::pyo3::Bound<'_, ::pyo3::types::PyTuple>,
                kwargs: ::std::option::Option<&::pyo3::Bound<'_, ::pyo3::types::PyDict>>,
            ) -> ::pyo3::PyResult<()> {
                #guard
                crate::kit::iter::check_call(py, crate::kit::iter::Call::Close, args, kwargs)?;
                self.core.close()
            }
        });
        imp.items.push(syn::parse_quote! {
            #[pyo3(signature = (*args, **kwargs))]
            fn send(
                &self,
                py: ::pyo3::Python<'_>,
                args: &::pyo3::Bound<'_, ::pyo3::types::PyTuple>,
                kwargs: ::std::option::Option<&::pyo3::Bound<'_, ::pyo3::types::PyDict>>,
            ) -> ::pyo3::PyResult<::pyo3::Py<::pyo3::PyAny>> {
                #guard
                crate::kit::iter::check_call(py, crate::kit::iter::Call::Send, args, kwargs)?;
                self.core.send(py, &args.get_item(0)?)
            }
        });
        imp.items.push(syn::parse_quote! {
            #[pyo3(signature = (*args, **kwargs))]
            fn throw(
                &self,
                py: ::pyo3::Python<'_>,
                args: &::pyo3::Bound<'_, ::pyo3::types::PyTuple>,
                kwargs: ::std::option::Option<&::pyo3::Bound<'_, ::pyo3::types::PyDict>>,
            ) -> ::pyo3::PyResult<::pyo3::Py<::pyo3::PyAny>> {
                #guard
                crate::kit::iter::check_call(py, crate::kit::iter::Call::Throw, args, kwargs)?;
                let val = if args.len() > 1 && !args.get_item(1)?.is_none() { ::std::option::Option::Some(args.get_item(1)?) } else { ::std::option::Option::None };
                let tb = if args.len() > 2 { ::std::option::Option::Some(args.get_item(2)?) } else { ::std::option::Option::None };
                self.core.throw(py, &args.get_item(0)?, val.as_ref(), tb.as_ref())
            }
        });
    }

    let tracked = args.gc;
    if args.gc {
        // PyO3's super-traverse walk compares slot pointers. Keep machine code distinct even
        // when two classes with the same Rust name have identical implementations.
        imp.items.push(syn::parse_quote! {
            fn __traverse__(
                &self,
                visit: ::pyo3::PyVisit<'_>,
            ) -> ::std::result::Result<(), ::pyo3::PyTraverseError> {
                ::std::hint::black_box(::std::concat!(
                    ::std::module_path!(), "::", ::std::stringify!(#self_ident), "::__traverse__"
                ));
                if !<Self as crate::kit::gc::Refs>::written(self) {
                    return ::std::result::Result::Ok(());
                }
                <Self as crate::kit::gc::Refs>::visit(self, &visit)
            }
        });
        imp.items.push(syn::parse_quote! {
            fn __clear__(&self) {
                ::std::hint::black_box(::std::concat!(
                    ::std::module_path!(), "::", ::std::stringify!(#self_ident), "::__clear__"
                ));
                if !<Self as crate::kit::gc::Refs>::written(self) {
                    return;
                }
                let mut dropped = crate::kit::gc::Dropped::default();
                <Self as crate::kit::gc::Refs>::clear(self, &mut dropped);
                drop(dropped);
            }
        });
    }

    let prop_specs = properties.iter().map(|p| {
        let name = &p.name;
        let get = name.clone();
        let set = if p.has_set {
            let s = format!("__kit_set_{name}");
            quote!(Some(#s))
        } else {
            quote!(None)
        };
        let (module, qualname) = (&p.module, &p.qualname);
        let (get_params, set_params) = (&p.get_params, &p.set_params);
        let get_ret = &p.get_ret;
        quote!(crate::kit::surface::Property {
            name: #name,
            get: #get,
            set: #set,
            module: #module,
            qualname: #qualname,
            get_params: &[#(#get_params),*],
            get_ret: #get_ret,
            set_params: &[#(#set_params),*],
        })
    });
    let callable_specs = callables.iter().map(|c| {
        let (name, hidden, is_classmethod) = (&c.name, &c.hidden, c.is_classmethod);
        let (module, qualname) = (&c.module, &c.qualname);
        let (params, ret, has_doc) = (&c.params, &c.ret, c.has_doc);
        quote!(crate::kit::surface::ClassCallable {
            name: #name,
            hidden: #hidden,
            is_classmethod: #is_classmethod,
            module: #module,
            qualname: #qualname,
            params: &[#(#params),*],
            ret: #ret,
            has_doc: #has_doc,
        })
    });
    let init_sig = match &init_params {
        Some(ps) => quote!(Some(&[#(#ps),*])),
        None => quote!(None),
    };
    // The call signature the ledger gives the class: `__text_signature__` of a class is read from
    // 3.10 only, and a `__new__` that takes `*args` words nothing.
    let class_sig = match (ledger, class_id.as_deref()) {
        (Some(ledger), Some(id)) => ledger
            .rows
            .get(id)
            .filter(|row| row.kind == "class")
            .and_then(|row| Some((row.params.as_ref()?, row.ret.as_ref())))
            .map(|(params, ret)| -> syn::Result<TokenStream> {
                let specs = sig::param_specs(params, Recv::Static)
                    .map_err(|e| syn::Error::new(proc_macro2::Span::call_site(), e))?;
                let ret = match ret {
                    Some(text) => quote!(::std::option::Option::Some(#text)),
                    None => quote!(::std::option::Option::None),
                };
                Ok(quote!(Some((&[#(#specs),*], #ret))))
            })
            .transpose()?
            .unwrap_or_else(|| quote!(None)),
        _ => quote!(None),
    };
    let ty = &imp.self_ty;
    let id_lit = class_id.clone().unwrap_or_default();
    Ok(quote! {
        #[::pyo3::pymethods]
        #imp

        #(#returns)*

        const _: () = {
            assert!(
                <#ty as crate::kit::gc::Tracked>::TRACKED == #tracked,
                "kit::pymethods: the struct's kit::pyclass fields need `gc` here, or `gc` has nothing to walk"
            );
            #(#tramps)*
            #(#sig_fns)*
            impl crate::kit::surface::Surface for #ty {
                fn members() -> &'static crate::kit::surface::Members {
                    static MEMBERS: crate::kit::surface::Members = crate::kit::surface::Members {
                        class_id: #id_lit,
                        renamed: &[#(#renamed),*],
                        methods: &[#(#methods),*],
                        properties: &[#(#prop_specs),*],
                        callables: &[#(#callable_specs),*],
                        init_signature: #init_sig,
                        class_signature: #class_sig,
                    };
                    &MEMBERS
                }
            }
        };
    })
}
