//! Where a binding's `__doc__` comes from: `contracts/docstrings.json`, python-pptx's own text
//! (`scripts/gen_docstrings.py`). The macros drop every Rust doc comment of a binding and put the
//! row's text in its place where CPython fixes `__doc__` when the extension is built; the table
//! the kit embeds ([`table`]) serves the objects whose `__doc__` it sets at registration.

use proc_macro2::{Span, TokenStream};
use quote::quote;
use syn::Attribute;

use crate::ledger;

/// Removes the doc attributes: a comment about a binding is no docstring.
pub fn strip(attrs: &mut Vec<Attribute>) {
    attrs.retain(|a| !a.path().is_ident("doc"));
}

/// Gives the item the docstring of row `id`, when upstream has one, as CPython 3.13 stores it.
pub fn push(attrs: &mut Vec<Attribute>, ledger: &ledger::Ledger, id: &str) {
    if let Some(Some(doc)) = ledger.docs.get(id) {
        let text = &doc.compiled;
        attrs.push(syn::parse_quote!(#[doc = #text]));
    }
}

/// `docstring_table!()`: a slice of the rows sorted by id, each with `__doc__` as CPython shows it
/// before 3.13 and from 3.13, or `None` when upstream has no docstring.
pub fn table(input: TokenStream) -> syn::Result<TokenStream> {
    if !input.is_empty() {
        return Err(syn::Error::new_spanned(
            input,
            "docstring_table takes nothing",
        ));
    }
    let ledger = ledger::get().map_err(|e| syn::Error::new(Span::call_site(), e))?;
    let mut rows: Vec<(&String, &Option<ledger::Doc>)> = ledger.docs.iter().collect();
    rows.sort_by(|a, b| a.0.cmp(b.0));
    let rows = rows.iter().map(|(id, doc)| match doc {
        Some(ledger::Doc { raw, compiled }) => {
            quote!((#id, ::std::option::Option::Some((#raw, #compiled))))
        }
        None => quote!((#id, ::std::option::Option::None)),
    });
    Ok(quote!(&[#(#rows),*]))
}
