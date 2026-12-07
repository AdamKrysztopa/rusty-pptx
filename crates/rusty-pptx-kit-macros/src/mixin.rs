//! `#[kit::mixin("pptx.module.Class")] impl Name { .. }`: a Python class with no Rust storage,
//! built from the ledger rows of the class when it is registered (`kit::register_mixin::<Name>`).
//!
//! Every function of the impl takes the instance as `slf: &Bound<'_, PyAny>` (a `self` receiver is
//! an error: there is no pyclass behind a mixin, its state is the instance's `__dict__`) and has a
//! ledger row `<class id>.<name>` of a matching kind. Each becomes a native function that the
//! registered class calls through the Python function or property the row describes
//! (`kit::mixin`); the unit struct `Name` carries the generated `Mixin` impl. A function with no
//! row is an error, so the form is total: no member is exposed that the ledger does not describe.

use proc_macro2::{Span, TokenStream};
use quote::{format_ident, quote};
use syn::parse::{Parse, ParseStream};
use syn::punctuated::Punctuated;
use syn::{ImplItem, ImplItemFn, ItemImpl, LitStr, Token, Type};

use crate::ledger;
use crate::sig::{self, Recv};

struct Args {
    class: LitStr,
    bases: Vec<syn::Path>,
    py_bases: Vec<LitStr>,
    export: Option<LitStr>,
    onto: Option<syn::Path>,
    object_repr: bool,
}

impl Parse for Args {
    fn parse(input: ParseStream<'_>) -> syn::Result<Self> {
        let class: LitStr = input.parse()?;
        let mut args = Args {
            class,
            bases: Vec::new(),
            py_bases: Vec::new(),
            export: None,
            onto: None,
            object_repr: false,
        };
        while !input.is_empty() {
            input.parse::<Token![,]>()?;
            if input.is_empty() {
                break;
            }
            let key: syn::Ident = input.parse()?;
            input.parse::<Token![=]>()?;
            match key.to_string().as_str() {
                "bases" => {
                    let content;
                    syn::bracketed!(content in input);
                    args.bases = Punctuated::<syn::Path, Token![,]>::parse_terminated(&content)?
                        .into_iter()
                        .collect();
                }
                "py_bases" => {
                    let content;
                    syn::bracketed!(content in input);
                    args.py_bases = Punctuated::<LitStr, Token![,]>::parse_terminated(&content)?
                        .into_iter()
                        .collect();
                }
                "export" => args.export = Some(input.parse()?),
                "onto" => args.onto = Some(input.parse()?),
                "repr" => {
                    let value: syn::Ident = input.parse()?;
                    if value != "object" {
                        return Err(syn::Error::new(
                            value.span(),
                            "`repr` takes `object`: the repr `object` has, under python-pptx's module name",
                        ));
                    }
                    args.object_repr = true;
                }
                _ => {
                    return Err(syn::Error::new(
                        key.span(),
                        "expected `bases`, `py_bases`, `export`, `onto` or `repr`",
                    ));
                }
            }
        }
        Ok(args)
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Role {
    Method,
    Class,
    Static,
    Getter,
    Setter,
}

fn role_of(f: &ImplItemFn) -> Role {
    for attr in &f.attrs {
        let path = attr.path();
        if path.is_ident("getter") {
            return Role::Getter;
        }
        if path.is_ident("setter") {
            return Role::Setter;
        }
        if path.is_ident("classmethod") {
            return Role::Class;
        }
        if path.is_ident("staticmethod") {
            return Role::Static;
        }
    }
    Role::Method
}

fn python_name(f: &ImplItemFn, role: Role) -> String {
    let ident = syn::ext::IdentExt::unraw(&f.sig.ident).to_string();
    match role {
        Role::Getter => ident.strip_prefix("get_").unwrap_or(&ident).to_owned(),
        Role::Setter => ident.strip_prefix("set_").unwrap_or(&ident).to_owned(),
        _ => ident,
    }
}

fn snake_case(name: &str) -> String {
    let mut out = String::new();
    for (at, c) in name.chars().enumerate() {
        if c.is_uppercase() {
            if at > 0 {
                out.push('_');
            }
            out.extend(c.to_lowercase());
        } else {
            out.push(c);
        }
    }
    out
}

struct Member {
    name: String,
    kind: &'static str,
    getter: syn::Ident,
    setter: Option<syn::Ident>,
    params: Vec<TokenStream>,
    setter_params: Vec<TokenStream>,
    ret: Option<String>,
}

pub fn expand(attr: TokenStream, item: TokenStream) -> syn::Result<TokenStream> {
    let args: Args = syn::parse2(attr)?;
    let imp: ItemImpl = syn::parse2(item)?;
    if imp.trait_.is_some() || !imp.generics.params.is_empty() {
        return Err(syn::Error::new_spanned(
            &imp,
            "kit::mixin takes a plain `impl Name { .. }`",
        ));
    }
    let ty: Type = (*imp.self_ty).clone();
    let Type::Path(ty_path) = &ty else {
        return Err(syn::Error::new_spanned(
            &ty,
            "kit::mixin needs a named type",
        ));
    };
    let ty_name = ty_path
        .path
        .segments
        .last()
        .map(|s| s.ident.to_string())
        .unwrap_or_default();
    let ledger = ledger::get().map_err(|e| syn::Error::new(Span::call_site(), e))?;
    let class_id = args.class.value();
    let (module_id, class_name) = class_id
        .rsplit_once('.')
        .ok_or_else(|| syn::Error::new(args.class.span(), "a class id has a module and a name"))?;
    let prefix = format!("{class_id}.");
    if !ledger
        .rows
        .keys()
        .any(|k| *k == class_id || k.starts_with(&prefix))
    {
        return Err(syn::Error::new(
            args.class.span(),
            format!("no ledger row for `{class_id}` or its members"),
        ));
    }

    let mut functions: Vec<TokenStream> = Vec::new();
    let mut members: Vec<Member> = Vec::new();
    let public: Vec<String> = imp
        .items
        .iter()
        .filter_map(|item| match item {
            ImplItem::Fn(f) => Some(syn::ext::IdentExt::unraw(&f.sig.ident).to_string()),
            _ => None,
        })
        .collect();
    for item in &imp.items {
        let ImplItem::Fn(f) = item else {
            return Err(syn::Error::new_spanned(item, "a mixin has functions only"));
        };
        if f.sig.receiver().is_some() {
            return Err(syn::Error::new_spanned(
                &f.sig,
                "a mixin function takes `slf: &Bound<'_, PyAny>`, not a `self` receiver: there is no pyclass behind a mixin",
            ));
        }
        let role = role_of(f);
        let name = python_name(f, role);
        let row_id = format!("{class_id}.{name}");
        let Some(row) = ledger.rows.get(&row_id) else {
            return Err(syn::Error::new_spanned(
                &f.sig.ident,
                format!("`{row_id}` has no ledger row: a mixin exposes what the ledger describes"),
            ));
        };
        let expected = match role {
            Role::Method => "method",
            Role::Class => "classmethod",
            Role::Static => "staticmethod",
            Role::Getter | Role::Setter => "property",
        };
        let kind_ok = match role {
            Role::Getter => row.kind == "property-ro" || row.kind == "property-rw",
            Role::Setter => row.kind == "property-rw",
            _ => row.kind == expected,
        };
        if !kind_ok {
            let said = if role == Role::Setter && row.kind == "property-ro" {
                format!("`{row_id}` is property-ro in the ledger but has a #[setter]")
            } else {
                format!("`{row_id}` is {} in the ledger, not a {expected}", row.kind)
            };
            return Err(syn::Error::new_spanned(&f.sig.ident, said));
        }
        let params = row.params.as_ref().ok_or_else(|| {
            syn::Error::new_spanned(&f.sig.ident, format!("`{row_id}` has no signature"))
        })?;
        // A private classmethod row has no `cls` (the discovery records the bound method); the
        // function takes it, so the receiver is put back before arity and parameters are read.
        let restore_cls = role == Role::Class && params.first().is_none_or(|p| p.name != "cls");
        let wanted = if role == Role::Setter {
            2
        } else {
            params.len() + usize::from(restore_cls)
        };
        if f.sig.inputs.len() != wanted {
            return Err(syn::Error::new_spanned(
                &f.sig.inputs,
                format!(
                    "`{row_id}` takes {wanted} parameter(s) counting the receiver, the function has {}",
                    f.sig.inputs.len()
                ),
            ));
        }
        // `_name` beside a `name` keeps its underscore; the two would be one function.
        let written = syn::ext::IdentExt::unraw(&f.sig.ident).to_string();
        let short = written.trim_start_matches('_');
        let short = if short != written && public.iter().any(|other| other == short) {
            written.as_str()
        } else {
            short
        };
        let native = format_ident!("__kit_mixin_{}_{}", snake_case(&ty_name), short);
        let mut function = f.clone();
        crate::docs::strip(&mut function.attrs);
        function.sig.ident = native.clone();
        function.vis = syn::parse_quote!(pub(crate));
        function.attrs.retain(|a| {
            let p = a.path();
            !(p.is_ident("getter")
                || p.is_ident("setter")
                || p.is_ident("classmethod")
                || p.is_ident("staticmethod"))
        });
        let returns = crate::ret::probes(&function.sig.output, None);
        functions.push(quote! {
            #[::pyo3::pyfunction]
            #function
            #returns
        });
        if role == Role::Setter {
            let given = row.setter.as_deref().unwrap_or(&[]);
            let setter_params = if given.is_empty() {
                vec![
                    quote!(crate::kit::surface::ParamSpec {
                        name: "self",
                        kind: 1u8,
                        default: crate::kit::surface::DefaultSpec::Required,
                        annotation: ::std::option::Option::None,
                    }),
                    quote!(crate::kit::surface::ParamSpec {
                        name: "value",
                        kind: 1u8,
                        default: crate::kit::surface::DefaultSpec::Required,
                        annotation: ::std::option::Option::None,
                    }),
                ]
            } else {
                sig::param_specs(given, Recv::Static)
                    .map_err(|e| syn::Error::new_spanned(&f.sig.ident, e))?
            };
            match members.iter_mut().find(|m| m.name == name) {
                Some(member) => {
                    member.setter = Some(native);
                    member.setter_params = setter_params;
                }
                None => {
                    return Err(syn::Error::new_spanned(
                        &f.sig.ident,
                        format!("the #[setter] of `{row_id}` comes after its #[getter]"),
                    ));
                }
            }
            continue;
        }
        let kind = match role {
            Role::Method => "Method",
            Role::Class => "ClassMethod",
            Role::Static => "StaticMethod",
            Role::Getter if row.kind == "property-rw" => "PropertyRw",
            Role::Getter => "PropertyRo",
            Role::Setter => unreachable!(),
        };
        let mut specs = sig::param_specs(params, Recv::Static)
            .map_err(|e| syn::Error::new_spanned(&f.sig.ident, e))?;
        if restore_cls {
            specs.insert(
                0,
                quote!(crate::kit::surface::ParamSpec {
                    name: "cls",
                    kind: 1u8,
                    default: crate::kit::surface::DefaultSpec::Required,
                    annotation: ::std::option::Option::None,
                }),
            );
        }
        members.push(Member {
            name,
            kind,
            getter: native,
            setter: None,
            params: specs,
            setter_params: Vec::new(),
            ret: row.ret.clone(),
        });
    }
    if args.object_repr {
        if args.onto.is_some() {
            return Err(syn::Error::new_spanned(
                &ty,
                "`repr = object` is for a class the mixin builds, not for `onto`",
            ));
        }
        let native = format_ident!("__kit_mixin_{}___repr__", snake_case(&ty_name));
        functions.push(quote! {
            #[::pyo3::pyfunction]
            #[allow(non_snake_case)]
            pub(crate) fn #native<'py>(
                slf: &::pyo3::Bound<'py, ::pyo3::PyAny>,
            ) -> ::pyo3::PyResult<::pyo3::Bound<'py, ::pyo3::types::PyString>> {
                let _reentry = crate::kit::recursion::Reentry::enter_forwarded_attached()?;
                crate::kit::recursion::run::<
                    ::pyo3::PyResult<::pyo3::Bound<'py, ::pyo3::types::PyString>>,
                    _,
                >(move || crate::kit::typename::default_object_repr(slf))
            }
        });
        members.push(Member {
            name: "__repr__".to_owned(),
            kind: "Method",
            getter: native,
            setter: None,
            params: vec![quote!(crate::kit::surface::ParamSpec {
                name: "self",
                kind: 1u8,
                default: crate::kit::surface::DefaultSpec::Required,
                annotation: ::std::option::Option::None,
            })],
            setter_params: Vec::new(),
            ret: None,
        });
    }
    for member in &members {
        if member.kind == "PropertyRw" && member.setter.is_none() {
            return Err(syn::Error::new(
                Span::call_site(),
                format!(
                    "`{class_id}.{}` is property-rw in the ledger but has no #[setter]",
                    member.name
                ),
            ));
        }
    }

    let spec_members = members.iter().map(|m| {
        let Member {
            name,
            kind,
            getter,
            setter,
            params,
            setter_params,
            ret,
        } = m;
        let ret = match ret {
            Some(text) => quote!(::std::option::Option::Some(#text)),
            None => quote!(::std::option::Option::None),
        };
        let kind = format_ident!("{}", kind);
        let setter = match setter {
            Some(s) => quote!(::std::option::Option::Some(&#s::_PYO3_DEF)),
            None => quote!(::std::option::Option::None),
        };
        quote! {
            crate::kit::mixin::MixinMember {
                name: #name,
                kind: crate::kit::mixin::MemberKind::#kind,
                def: &#getter::_PYO3_DEF,
                setter: #setter,
                params: &[#(#params),*],
                setter_params: &[#(#setter_params),*],
                ret: #ret,
            }
        }
    });
    let module = module_id.to_owned();
    let class_name = class_name.to_owned();
    let export = args
        .export
        .as_ref()
        .map_or_else(|| class_name.clone(), LitStr::value);
    let bases = &args.bases;
    let py_bases = &args.py_bases;
    if let Some(onto) = &args.onto {
        if !args.bases.is_empty() || !args.py_bases.is_empty() || args.export.is_some() {
            return Err(syn::Error::new_spanned(
                onto,
                "`onto` installs functions on an existing class: it takes no `bases`, `py_bases` or `export`",
            ));
        }
        return Ok(quote! {
            #(#functions)*

            impl crate::kit::mixin::Install for #ty {
                type Target = #onto;

                fn spec() -> &'static crate::kit::mixin::MixinSpec {
                    static SPEC: crate::kit::mixin::MixinSpec = crate::kit::mixin::MixinSpec {
                        module: #module,
                        name: #class_name,
                        export: #export,
                        bases: &[],
                        py_bases: &[],
                        members: &[#(#spec_members),*],
                    };
                    &SPEC
                }
            }
        });
    }
    Ok(quote! {
        #(#functions)*

        impl crate::kit::register::private::Sealed for #ty {}

        impl crate::kit::mixin::Mixin for #ty {
            fn spec() -> &'static crate::kit::mixin::MixinSpec {
                static SPEC: crate::kit::mixin::MixinSpec = crate::kit::mixin::MixinSpec {
                    module: #module,
                    name: #class_name,
                    export: #export,
                    bases: &[#(<#bases as crate::kit::mixin::Base>::class),*],
                    py_bases: &[#(#py_bases),*],
                    members: &[#(#spec_members),*],
                };
                &SPEC
            }

            fn slot() -> &'static ::pyo3::sync::PyOnceLock<::pyo3::Py<::pyo3::types::PyType>> {
                static SLOT: ::pyo3::sync::PyOnceLock<::pyo3::Py<::pyo3::types::PyType>> =
                    ::pyo3::sync::PyOnceLock::new();
                &SLOT
            }
        }

        impl crate::kit::mixin::Base for #ty {
            fn class(py: ::pyo3::Python<'_>) -> ::pyo3::PyResult<::pyo3::Bound<'_, ::pyo3::types::PyType>> {
                crate::kit::mixin::registered::<Self>(py)
            }
        }
    })
}
