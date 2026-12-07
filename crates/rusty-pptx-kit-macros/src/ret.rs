//! What a kit function or method may return: every class named in its return type has to be a
//! `KitClass`, so an instance of a raw `#[pyclass]` that was never registered cannot reach Python
//! through a function (its type object would exist without `kit::register` having seen it).
//!
//! The check is autoref specialization (`crate::kit::ret`) on each type the return type names, so
//! it holds for `Py<T>`, `Bound<T>`, `PyRef<T>`, `Vec<T>`, `Option<T>`, tuples, `PyResult<T>` and
//! `Self`. A type alias that hides the class, or an `impl Trait`, is not looked through.

use proc_macro2::TokenStream;
use quote::quote;
use syn::{GenericArgument, PathArguments, ReturnType, Type};

/// The class-position types a return type names: terminal paths, found through every generic
/// argument, tuple, reference, slice and array. `Self` becomes `self_ty`.
pub fn leaf_types(ty: &Type, self_ty: Option<&Type>, out: &mut Vec<Type>) {
    match ty {
        Type::Path(path) if path.qself.is_none() => {
            let mut nested = false;
            for segment in &path.path.segments {
                if let PathArguments::AngleBracketed(args) = &segment.arguments {
                    for arg in &args.args {
                        if let GenericArgument::Type(inner) = arg {
                            nested = true;
                            leaf_types(inner, self_ty, out);
                        }
                    }
                }
            }
            if nested {
                return;
            }
            if path.path.is_ident("Self") {
                if let Some(own) = self_ty {
                    out.push(own.clone());
                }
            } else {
                out.push(ty.clone());
            }
        }
        Type::Tuple(tuple) => tuple
            .elems
            .iter()
            .for_each(|elem| leaf_types(elem, self_ty, out)),
        Type::Reference(r) => leaf_types(&r.elem, self_ty, out),
        Type::Slice(s) => leaf_types(&s.elem, self_ty, out),
        Type::Array(a) => leaf_types(&a.elem, self_ty, out),
        Type::Paren(p) => leaf_types(&p.elem, self_ty, out),
        Type::Group(g) => leaf_types(&g.elem, self_ty, out),
        _ => {}
    }
}

/// A probe per leaf of `output`, to be emitted next to the function.
pub fn probes(output: &ReturnType, self_ty: Option<&Type>) -> TokenStream {
    let ReturnType::Type(_, ty) = output else {
        return TokenStream::new();
    };
    let mut leaves = Vec::new();
    leaf_types(ty, self_ty, &mut leaves);
    if leaves.is_empty() {
        return TokenStream::new();
    }
    quote! {
        const _: () = {
            #[allow(dead_code, unused_imports)]
            fn __kit_returns() {
                use crate::kit::ret::{Fine as _, KitClassReturn as _, RawPyclass as _};
                #(
                    let _: () = (&&&crate::kit::ret::Probe::<#leaves>::new()).kit_check();
                )*
            }
        };
    }
}
