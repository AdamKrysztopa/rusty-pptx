//! `#[kit::pyclass]` and `#[derive(GcRefs)]`: the reference walk of a class and of its state types,
//! generated from the fields so that no field that holds a Python object is left out.

use proc_macro2::{TokenStream, TokenTree};
use pyo3_macros_backend::{PyClassArgs, PyClassMethodsType, build_py_class};
use quote::{format_ident, quote};
use syn::{Data, DeriveInput, Fields, Index, ItemStruct};

fn is_skip(attrs: &[syn::Attribute]) -> syn::Result<bool> {
    let mut skip = false;
    for attr in attrs {
        if attr.path().is_ident("gc") {
            attr.parse_nested_meta(|meta| {
                if meta.path.is_ident("skip") {
                    skip = true;
                    Ok(())
                } else {
                    Err(meta.error("expected `skip`"))
                }
            })?;
        }
    }
    Ok(skip)
}

fn strip_gc(attrs: &mut Vec<syn::Attribute>) {
    attrs.retain(|a| !a.path().is_ident("gc"));
}

/// Statements that visit `access` fields of one struct or variant, and assertions for skipped ones.
fn field_walks(
    fields: &Fields,
    access: impl Fn(usize, &syn::Field) -> TokenStream,
) -> syn::Result<(Vec<TokenStream>, Vec<TokenStream>, Vec<TokenStream>)> {
    let mut visit = Vec::new();
    let mut clear = Vec::new();
    let mut asserts = Vec::new();
    for (i, field) in fields.iter().enumerate() {
        let place = access(i, field);
        let ty = &field.ty;
        if is_skip(&field.attrs)? {
            asserts.push(quote! {
                const _: fn() = || {
                    fn holds_no_python_object<T: crate::kit::gc::NoRefs>() {}
                    holds_no_python_object::<#ty>();
                };
            });
        } else {
            visit.push(quote!(crate::kit::gc::Refs::visit(#place, visit)?;));
            clear.push(quote!(crate::kit::gc::Refs::clear(#place, dropped);));
        }
    }
    Ok((visit, clear, asserts))
}

/// What PyO3's `#[pyclass(attr)]` makes of `st`, with one change: the generated `IntoPyObject`
/// impl carries `#[allow(clippy::disallowed_methods)]`. That impl is made of `Bound::new`, which
/// clippy refuses everywhere else (`kit::new` is the way to make an instance), so a raw
/// `#[pyclass]` is refused at its declaration and a kit class is not. The struct stays exactly where
/// and as it was written: nothing is moved into a module and no path or visibility is rewritten.
fn build_pyclass(attr: &TokenStream, st: &ItemStruct) -> syn::Result<TokenStream> {
    let fail = |e: syn3::Error| syn::Error::new(proc_macro2::Span::call_site(), e.to_string());
    let args =
        syn3::parse::Parser::parse2(PyClassArgs::parse_struct_args, attr.clone()).map_err(fail)?;
    let mut ast: syn3::ItemStruct = syn3::parse2(quote!(#st)).map_err(fail)?;
    let expanded = build_py_class(&mut ast, args, PyClassMethodsType::Specialization)
        .map_err(|e| syn::Error::new(proc_macro2::Span::call_site(), e.to_string()))?;
    let file: syn3::File = syn3::parse2(expanded).map_err(fail)?;
    let items = file.items.into_iter().map(|mut item| {
        if let syn3::Item::Impl(imp) = &mut item
            && imp
                .trait_
                .as_ref()
                .and_then(|(path, _)| path.segments.last())
                .is_some_and(|segment| segment.ident == "IntoPyObject")
        {
            imp.attrs
                .push(syn3::parse_quote!(#[allow(clippy::disallowed_methods)]));
        }
        item
    });
    Ok(quote! {
        #ast
        #(#items)*
    })
}

pub fn pyclass(attr: TokenStream, item: TokenStream) -> syn::Result<TokenStream> {
    let mut st: ItemStruct = syn::parse2(item)?;
    let name = st.ident.clone();
    let (visit, clear, asserts) = field_walks(&st.fields, |i, f| match &f.ident {
        Some(id) => quote!(&self.#id),
        None => {
            let idx = Index::from(i);
            quote!(&self.#idx)
        }
    })?;
    let counted = !visit.is_empty();
    crate::docs::strip(&mut st.attrs);
    for field in &mut st.fields {
        strip_gc(&mut field.attrs);
        crate::docs::strip(&mut field.attrs);
    }
    let tokens: Vec<TokenTree> = attr.clone().into_iter().collect();
    let base = tokens.windows(3).find_map(|w| match (&w[0], &w[1], &w[2]) {
        (TokenTree::Ident(k), TokenTree::Punct(eq), TokenTree::Ident(b))
            if k == "extends" && eq.as_char() == '=' =>
        {
            Some(b.clone())
        }
        _ => None,
    });
    let frozen = tokens
        .iter()
        .any(|t| matches!(t, TokenTree::Ident(id) if id == "frozen"));
    if counted && !frozen {
        return Err(syn::Error::new_spanned(
            &name,
            "a class that holds Python objects is `frozen`: `tp_clear` reaches a field only through `&self`, so one that a `&mut self` method sets could keep a cycle alive",
        ));
    }
    let tracked = counted
        || base.is_some()
        || tokens
            .iter()
            .any(|t| matches!(t, TokenTree::Ident(id) if id == "subclass"));
    let gets_dict = base.is_some()
        || tokens
            .iter()
            .any(|t| matches!(t, TokenTree::Ident(id) if id == "subclass" || id == "dict"));
    let written = st.fields.iter().enumerate().find_map(|(i, f)| match &f.ty {
        syn::Type::Path(p) if p.path.segments.last().is_some_and(|s| s.ident == "Written") => {
            Some(match &f.ident {
                Some(id) => quote!(self.#id),
                None => {
                    let idx = Index::from(i);
                    quote!(self.#idx)
                }
            })
        }
        _ => None,
    });
    if counted && gets_dict && written.is_none() {
        return Err(syn::Error::new_spanned(
            &name,
            "a class that holds Python objects and can have a `__dict__` carries a `#[gc(skip)] written: kit::gc::Written` field: CPython 3.11 and 3.12 can walk it before its state is written",
        ));
    }
    let written_fn = written.map(|w| {
        quote! {
            fn written(&self) -> bool {
                #w.get()
            }
        }
    });
    let base_tracked = base.map(|b| {
        quote! {
            const _: () = assert!(
                <#b as crate::kit::gc::Tracked>::TRACKED,
                "an `extends` base must be tracked: give it `subclass` or a field to walk"
            );
        }
    });
    let class = build_pyclass(&attr, &st)?;
    Ok(quote! {
        #class

        #(#asserts)*
        #base_tracked

        impl crate::kit::gc::Refs for #name {
            fn visit(&self, visit: &::pyo3::PyVisit<'_>) -> ::std::result::Result<(), ::pyo3::PyTraverseError> {
                #(#visit)*
                Ok(())
            }
            fn clear(&self, dropped: &mut crate::kit::gc::Dropped) {
                #(#clear)*
            }
            #written_fn
        }

        impl crate::kit::gc::Tracked for #name {
            const TRACKED: bool = #tracked;
        }

        impl crate::kit::register::private::Sealed for #name {}

        impl crate::kit::mixin::Base for #name {
            fn class(py: ::pyo3::Python<'_>) -> ::pyo3::PyResult<::pyo3::Bound<'_, ::pyo3::types::PyType>> {
                ::std::result::Result::Ok(py.get_type::<Self>())
            }
        }
    })
}

pub fn derive(input: DeriveInput) -> syn::Result<TokenStream> {
    let name = &input.ident;
    let (impl_g, ty_g, where_g) = input.generics.split_for_impl();
    let (visit_body, asserts) = match &input.data {
        Data::Struct(s) => {
            let (visit, _, asserts) = field_walks(&s.fields, |i, f| match &f.ident {
                Some(id) => quote!(&self.#id),
                None => {
                    let idx = Index::from(i);
                    quote!(&self.#idx)
                }
            })?;
            (quote!(#(#visit)*), asserts)
        }
        Data::Enum(e) => {
            let mut arms = Vec::new();
            let mut all_asserts = Vec::new();
            for v in &e.variants {
                let vname = &v.ident;
                let binds: Vec<_> = (0..v.fields.len()).map(|i| format_ident!("f{i}")).collect();
                let (visit, _, asserts) = field_walks(&v.fields, |i, _| {
                    let b = &binds[i];
                    quote!(#b)
                })?;
                all_asserts.extend(asserts);
                let pattern = match &v.fields {
                    Fields::Named(n) => {
                        let ids = n.named.iter().map(|f| f.ident.clone());
                        quote!({ #(#ids: #binds),* })
                    }
                    Fields::Unnamed(_) => quote!((#(#binds),*)),
                    Fields::Unit => quote!(),
                };
                arms.push(quote!(Self::#vname #pattern => { #(#visit)* }));
            }
            (quote!(match self { #(#arms)* }), all_asserts)
        }
        Data::Union(u) => {
            return Err(syn::Error::new_spanned(
                u.union_token,
                "GcRefs does not support unions",
            ));
        }
    };
    Ok(quote! {
        #(#asserts)*
        impl #impl_g crate::kit::gc::Refs for #name #ty_g #where_g {
            fn visit(&self, visit: &::pyo3::PyVisit<'_>) -> ::std::result::Result<(), ::pyo3::PyTraverseError> {
                #visit_body
                Ok(())
            }
        }
    })
}

/// `#[derive(NoRefs)]`: the type holds no Python object, and every field says so too.
pub fn derive_no_refs(input: DeriveInput) -> syn::Result<TokenStream> {
    if !input.generics.params.is_empty() {
        return Err(syn::Error::new_spanned(
            &input.generics,
            "NoRefs is derived for a type without generics",
        ));
    }
    let name = &input.ident;
    let types: Vec<&syn::Type> = match &input.data {
        Data::Struct(s) => s.fields.iter().map(|f| &f.ty).collect(),
        Data::Enum(e) => e
            .variants
            .iter()
            .flat_map(|v| v.fields.iter().map(|f| &f.ty))
            .collect(),
        Data::Union(_) => {
            return Err(syn::Error::new_spanned(
                &input.ident,
                "NoRefs is not derived for a union",
            ));
        }
    };
    Ok(quote! {
        impl crate::kit::gc::private::Sealed for #name {}
        impl crate::kit::gc::NoRefs for #name {}
        const _: fn() = || {
            fn holds_no_python_object<T: crate::kit::gc::NoRefs>() {}
            #(holds_no_python_object::<#types>();)*
        };
    })
}
