//! Procedural macros of the binding kit (`crate::kit` in rusty-pptx-py).

use proc_macro::TokenStream;

mod args;
mod docs;
mod gc;
mod ledger;
mod mixin;
mod pyfunction;
mod pymethods;
mod ret;
mod sig;
#[cfg(test)]
mod tests;

fn fail(result: syn::Result<proc_macro2::TokenStream>) -> TokenStream {
    result.unwrap_or_else(|e| e.to_compile_error()).into()
}

/// `#[pymethods]` with the signatures and descriptor kinds of the ledger row of each member.
#[proc_macro_attribute]
pub fn pymethods(attr: TokenStream, item: TokenStream) -> TokenStream {
    fail(pymethods::expand(attr.into(), item.into()))
}

/// `#[mixin("pptx.m.C")] impl Name { .. }`: a class with no Rust storage, built from the ledger rows.
#[proc_macro_attribute]
pub fn mixin(attr: TokenStream, item: TokenStream) -> TokenStream {
    fail(mixin::expand(attr.into(), item.into()))
}

/// `#[pyclass]` that also generates the class's reference walk from its fields.
#[proc_macro_attribute]
pub fn pyclass(attr: TokenStream, item: TokenStream) -> TokenStream {
    fail(gc::pyclass(attr.into(), item.into()))
}

/// `#[pyfunction]` with the text signature of the ledger row.
#[proc_macro_attribute]
pub fn pyfunction(attr: TokenStream, item: TokenStream) -> TokenStream {
    fail(pyfunction::expand(attr.into(), item.into()))
}

/// The reference walk of a state type held by a class: every field visited unless `#[gc(skip)]`.
#[proc_macro_derive(GcRefs, attributes(gc))]
pub fn derive_gc_refs(input: TokenStream) -> TokenStream {
    fail(gc::derive(syn::parse_macro_input!(
        input as syn::DeriveInput
    )))
}

/// The marker of a type that holds no Python object: its fields have to be markers too.
#[proc_macro_derive(NoRefs)]
pub fn derive_no_refs(input: TokenStream) -> TokenStream {
    fail(gc::derive_no_refs(syn::parse_macro_input!(
        input as syn::DeriveInput
    )))
}

/// The docstrings of `contracts/docstrings.json` as a static table.
#[proc_macro]
pub fn docstring_table(input: TokenStream) -> TokenStream {
    fail(docs::table(input.into()))
}

/// `bind!("pptx.m.C.f", args, kwargs)`: bind the arguments of the ledger row `pptx.m.C.f`.
#[proc_macro]
pub fn bind(input: TokenStream) -> TokenStream {
    fail(args::expand(input.into()))
}
