//! `#[kit::pyfunction("pptx.module.function")]`: `#[pyfunction]` whose text signature is the
//! ledger row's.

use proc_macro2::TokenStream;
use quote::quote;
use syn::{ItemFn, LitStr};

use crate::ledger;
use crate::sig::{self, Recv};

/// The marker value that `kit::register_function` takes: `<name>_kit`, a unit struct. `row` is the
/// ledger row of a function whose receiver upstream names `self`: PyO3 cannot take that as a
/// keyword, so the registration makes the Python function of the row over this one.
fn marker(f: &ItemFn, row: Option<(TokenStream, syn::Ident)>, id: Option<&LitStr>) -> TokenStream {
    let doc_id = id.map(|id| {
        quote! {
            fn doc_id() -> ::std::option::Option<&'static str> {
                ::std::option::Option::Some(#id)
            }
        }
    });
    let row_fn = row.map(|(row, forwarded)| {
        quote! {
            fn row() -> ::std::option::Option<&'static crate::kit::register::FunctionRow> {
                fn forwarded() -> &'static ::pyo3::impl_::pyfunction::PyFunctionDef {
                    &#forwarded::_PYO3_DEF
                }
                static ROW: crate::kit::register::FunctionRow = #row;
                ::std::option::Option::Some(&ROW)
            }
        }
    });
    let name = &f.sig.ident;
    let vis = &f.vis;
    let marker = quote::format_ident!("{}_kit", syn::ext::IdentExt::unraw(name));
    quote! {
        #[doc(hidden)]
        #[allow(non_camel_case_types)]
        #vis struct #marker;

        impl crate::kit::register::private::Sealed for #marker {}

        impl crate::kit::register::KitFunction for #marker {
            fn def() -> &'static ::pyo3::impl_::pyfunction::PyFunctionDef {
                &#name::_PYO3_DEF
            }

            #row_fn

            #doc_id
        }
    }
}

/// The guard `#[guarded]` put first in the body is the one of a direct entry. A function with a
/// `self` row is also called through the Python function the registration makes, which is the
/// frame, so the copy of the function that function calls has the forwarded guard (the same as a
/// `kit::mixin` member's); the function itself keeps the direct one, for `function_object` and any
/// other way in.
///
/// Returns whether the first statement was a direct guard that is now the forwarded one.
pub(crate) fn forward_guard(block: &mut syn::Block) -> bool {
    let Some(first) = block.stmts.first_mut() else {
        return false;
    };
    let (tokens, swapped) = swap_entry(quote!(#first));
    if !swapped {
        return false;
    }
    match syn::parse2::<syn::Stmt>(tokens) {
        Ok(stmt) => {
            *first = stmt;
            true
        }
        Err(_) => false,
    }
}

/// `Reentry::enter_attached` (or `Reentry::enter_form_attached(Form::..)`) named in `tokens` as
/// `Reentry::enter_forwarded_attached`.
fn swap_entry(tokens: TokenStream) -> (TokenStream, bool) {
    use proc_macro2::TokenTree;
    let mut swapped = false;
    let mut drop_arguments = false;
    let mut out: Vec<TokenTree> = Vec::new();
    for tree in tokens {
        if drop_arguments {
            drop_arguments = false;
            if let TokenTree::Group(group) = &tree
                && group.delimiter() == proc_macro2::Delimiter::Parenthesis
            {
                let mut empty = proc_macro2::Group::new(
                    proc_macro2::Delimiter::Parenthesis,
                    TokenStream::new(),
                );
                empty.set_span(group.span());
                out.push(TokenTree::Group(empty));
                continue;
            }
        }
        match tree {
            TokenTree::Group(group) => {
                let (inner, did) = swap_entry(group.stream());
                swapped |= did;
                let mut rebuilt = proc_macro2::Group::new(group.delimiter(), inner);
                rebuilt.set_span(group.span());
                out.push(TokenTree::Group(rebuilt));
            }
            TokenTree::Ident(ident)
                if ident == "enter_attached" || ident == "enter_form_attached" =>
            {
                let after_reentry = matches!(
                    out.as_slice(),
                    [.., TokenTree::Ident(r), TokenTree::Punct(a), TokenTree::Punct(b)]
                        if r == "Reentry" && a.as_char() == ':' && b.as_char() == ':'
                );
                if after_reentry {
                    swapped = true;
                    drop_arguments = ident == "enter_form_attached";
                    out.push(TokenTree::Ident(proc_macro2::Ident::new(
                        "enter_forwarded_attached",
                        ident.span(),
                    )));
                } else {
                    out.push(TokenTree::Ident(ident));
                }
            }
            other => out.push(other),
        }
    }
    (out.into_iter().collect(), swapped)
}

pub fn expand(attr: TokenStream, item: TokenStream) -> syn::Result<TokenStream> {
    let mut f: ItemFn = syn::parse2(item)?;
    let returns = if f.sig.generics.params.is_empty() {
        crate::ret::probes(&f.sig.output, None)
    } else {
        TokenStream::new()
    };
    crate::docs::strip(&mut f.attrs);
    if attr.is_empty() {
        let marker = marker(&f, None, None);
        return Ok(quote! {
            #[::pyo3::pyfunction]
            #f

            #marker
            #returns
        });
    }
    let id: LitStr = syn::parse2(attr)?;
    let ledger = ledger::get().map_err(|e| syn::Error::new(id.span(), e))?;
    let key = id.value();
    let row = ledger
        .rows
        .get(&key)
        .ok_or_else(|| syn::Error::new(id.span(), format!("no ledger row `{key}`")))?;
    let params = row
        .params
        .as_ref()
        .ok_or_else(|| syn::Error::new(id.span(), format!("`{key}` has no signature")))?;
    let recv = match row.kind.as_str() {
        "method" => Recv::Instance,
        _ => Recv::Static,
    };
    let text = sig::text_signature(params, recv).map_err(|e| syn::Error::new(id.span(), e))?;
    f.attrs
        .push(syn::parse_quote!(#[pyo3(text_signature = #text)]));
    crate::docs::push(&mut f.attrs, ledger, &key);
    let receiver_is_self = params.first().is_some_and(|p| p.name == "self")
        && matches!(row.kind.as_str(), "method" | "lazyproperty");
    let row_literal = if receiver_is_self {
        let specs =
            sig::param_specs(params, Recv::Static).map_err(|e| syn::Error::new(id.span(), e))?;
        let segments: Vec<&str> = key.rsplitn(3, '.').collect();
        let (name, class, module) = match segments.as_slice() {
            [name, class, module] => (*name, *class, *module),
            _ => {
                return Err(syn::Error::new(
                    id.span(),
                    format!("`{key}` is no member row"),
                ));
            }
        };
        let qualname = format!("{class}.{name}");
        let ret = match &row.ret {
            Some(text) => quote!(::std::option::Option::Some(#text)),
            None => quote!(::std::option::Option::None),
        };
        Some(quote! {
            crate::kit::register::FunctionRow {
                module: #module,
                qualname: #qualname,
                name: #name,
                params: &[#(#specs),*],
                ret: #ret,
                forwarded,
            }
        })
    } else {
        None
    };
    let mut forwarded_copy: Option<ItemFn> = None;
    if receiver_is_self {
        let mut copy = f.clone();
        copy.sig.ident = quote::format_ident!(
            "__kit_forwarded_{}",
            syn::ext::IdentExt::unraw(&f.sig.ident)
                .to_string()
                .trim_start_matches('_')
        );
        forward_guard(&mut copy.block);
        forwarded_copy = Some(copy);
    }
    let row_literal = row_literal.zip(forwarded_copy.as_ref().map(|c| c.sig.ident.clone()));
    let marker = marker(&f, row_literal, Some(&id));
    let forwarded_item = forwarded_copy.map(|copy| quote! { #[::pyo3::pyfunction] #copy });
    Ok(quote! {
        #[::pyo3::pyfunction]
        #f

        #forwarded_item

        #marker
        #returns
    })
}
