//! `kit::bind!("pptx.module.Class.method", args, kwargs)`: the CPython-ordered argument binder, with
//! the parameter names and the count of required ones read from the ledger row.

use proc_macro2::TokenStream;
use quote::quote;
use syn::parse::{Parse, ParseStream};
use syn::{Expr, LitStr, Token};

use crate::ledger;

struct Input {
    id: LitStr,
    args: Expr,
    kwargs: Expr,
    unbound: bool,
}

impl Parse for Input {
    fn parse(input: ParseStream<'_>) -> syn::Result<Self> {
        let id = input.parse()?;
        input.parse::<Token![,]>()?;
        let args = input.parse()?;
        input.parse::<Token![,]>()?;
        let kwargs = input.parse()?;
        let comma = input.parse::<Option<Token![,]>>()?;
        let unbound = if comma.is_some() && !input.is_empty() {
            let mode: syn::Ident = input.parse()?;
            if mode != "unbound" {
                return Err(syn::Error::new(mode.span(), "expected `unbound`"));
            }
            let _ = input.parse::<Option<Token![,]>>()?;
            true
        } else {
            false
        };
        Ok(Input {
            id,
            args,
            kwargs,
            unbound,
        })
    }
}

pub fn expand(input: TokenStream) -> syn::Result<TokenStream> {
    let Input {
        id,
        args,
        kwargs,
        unbound,
    } = syn::parse2(input)?;
    let ledger = ledger::get().map_err(|e| syn::Error::new(id.span(), e))?;
    let key = id.value();
    let row = ledger
        .by_dotted(&key)
        .ok_or_else(|| syn::Error::new(id.span(), format!("no ledger row `{key}`")))?;
    let params = row
        .params
        .as_ref()
        .ok_or_else(|| syn::Error::new(id.span(), format!("`{key}` has no signature")))?;
    let named_receiver = matches!(row.kind.as_str(), "method" | "classmethod")
        && matches!(params.first(), Some(p) if p.name == "self" || p.name == "cls");
    // A private classmethod row has no `cls` (the discovery records the bound method), but its
    // call still has the receiver.
    let implicit = named_receiver || row.kind == "classmethod";
    let rest: Vec<_> = if named_receiver {
        &params[1..]
    } else {
        &params[..]
    }
    .iter()
    .collect();
    if let Some(p) = rest.iter().find(|p| p.kind != "POSITIONAL_OR_KEYWORD") {
        return Err(syn::Error::new(
            id.span(),
            format!(
                "`{key}`: parameter `{}` is {}; the binder takes plain parameters",
                p.name, p.kind
            ),
        ));
    }
    let names: Vec<&str> = rest.iter().map(|p| p.name.as_str()).collect();
    let required = rest.iter().take_while(|p| p.default.is_none()).count();
    if rest.iter().skip(required).any(|p| p.default.is_none()) {
        return Err(syn::Error::new(
            id.span(),
            format!("`{key}`: a required parameter follows a default"),
        ));
    }
    let qualified: String = {
        let parts: Vec<&str> = key.rsplitn(3, '.').collect();
        if row.kind == "function" {
            parts[0].to_owned()
        } else {
            format!("{}.{}", parts[1], parts[0])
        }
    };
    let all = required == names.len();
    if unbound {
        if row.kind != "classmethod" || !names.is_empty() {
            return Err(syn::Error::new(
                id.span(),
                "unbound mode requires a receiver-only classmethod",
            ));
        }
        return Ok(quote!(crate::kit::args::bind_static(#qualified, &["cls"], #args, #kwargs)));
    }
    let binder = match (implicit, all) {
        (true, true) if row.kind == "classmethod" => {
            quote!(bind_class(#qualified, &[#(#names),*], #args, #kwargs))
        }
        (true, true) => quote!(bind_required(#qualified, &[#(#names),*], #args, #kwargs)),
        (true, false) if row.kind == "classmethod" => {
            quote!(bind_class_with_defaults(#qualified, &[#(#names),*], #required, #args, #kwargs))
        }
        (true, false) => {
            quote!(bind_with_defaults(#qualified, &[#(#names),*], #required, #args, #kwargs))
        }
        (false, true) => quote!(bind_static(#qualified, &[#(#names),*], #args, #kwargs)),
        (false, false) => {
            return Err(syn::Error::new(
                id.span(),
                format!("`{key}`: a static method with defaults has no binder in kit::args yet"),
            ));
        }
    };
    Ok(quote!(crate::kit::args::#binder))
}
