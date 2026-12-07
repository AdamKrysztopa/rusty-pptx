//! Text signatures and parameter specs from a ledger row.

use proc_macro2::TokenStream;
use quote::quote;
use serde_json::Value;

use crate::ledger::Param;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Recv {
    Instance,
    Class,
    Static,
    Constructor,
}

fn py_str(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 || c as u32 == 0x7f => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

pub fn default_text(v: &Value) -> Result<String, String> {
    Ok(match v {
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        Value::Number(n) => n.to_string(),
        Value::String(s) => py_str(s),
        Value::Object(o) if o.contains_key("tuple") => {
            let items = o["tuple"].as_array().ok_or("bad tuple default")?;
            let parts: Result<Vec<_>, _> = items.iter().map(default_text).collect();
            let parts = parts?;
            match parts.len() {
                0 => "()".into(),
                1 => format!("({},)", parts[0]),
                _ => format!("({})", parts.join(", ")),
            }
        }
        Value::Object(o) if o.contains_key("float") => {
            o["float"].as_str().ok_or("bad float default")?.to_owned()
        }
        Value::Object(o) if o.contains_key("type") => {
            return Err(
                "a typed default needs a Python function: make the class a kit::mixin".to_owned(),
            );
        }
        other => {
            return Err(format!(
                "a default the text signature cannot express: {other}"
            ));
        }
    })
}

fn declared(params: &[Param], recv: Recv) -> (&[Param], &'static str) {
    match (recv, params.first()) {
        (Recv::Instance, Some(p)) if p.name == "self" => (&params[1..], "$self"),
        (Recv::Class, Some(p)) if p.name == "cls" => (&params[1..], "$cls"),
        (Recv::Class, _) => (params, "$cls"),
        (Recv::Constructor, Some(p)) if p.name == "self" => (&params[1..], ""),
        _ => (params, ""),
    }
}

pub fn text_signature(params: &[Param], recv: Recv) -> Result<String, String> {
    let (rest, lead) = declared(params, recv);
    let mut parts: Vec<String> = Vec::new();
    if !lead.is_empty() {
        parts.push(lead.to_owned());
    }
    let mut star_done = rest.iter().any(|p| p.kind == "VAR_POSITIONAL");
    let positional_only = rest.iter().rposition(|p| p.kind == "POSITIONAL_ONLY");
    for (i, p) in rest.iter().enumerate() {
        if p.kind == "KEYWORD_ONLY" && !star_done {
            parts.push("*".into());
            star_done = true;
        }
        let name = match p.kind.as_str() {
            "VAR_POSITIONAL" => format!("*{}", p.name),
            "VAR_KEYWORD" => format!("**{}", p.name),
            _ => p.name.clone(),
        };
        match &p.default {
            Some(d) => parts.push(format!("{name}={}", default_text(d)?)),
            None => parts.push(name),
        }
        if positional_only == Some(i) {
            parts.push("/".into());
        }
    }
    Ok(format!("({})", parts.join(", ")))
}

/// `crate::kit::surface::ParamSpec` literals for the parameters after `self`.
pub fn param_specs(params: &[Param], recv: Recv) -> Result<Vec<TokenStream>, String> {
    let (rest, _) = declared(params, recv);
    rest.iter()
        .map(|p| {
            let name = &p.name;
            let kind: u8 = match p.kind.as_str() {
                "POSITIONAL_ONLY" => 0,
                "POSITIONAL_OR_KEYWORD" => 1,
                "VAR_POSITIONAL" => 2,
                "KEYWORD_ONLY" => 3,
                "VAR_KEYWORD" => 4,
                other => return Err(format!("unknown parameter kind {other}")),
            };
            let default = match &p.default {
                None => quote!(Required),
                Some(Value::Null) => quote!(None),
                Some(Value::Bool(true)) => quote!(True),
                Some(Value::Bool(false)) => quote!(False),
                Some(Value::Number(n)) if n.is_i64() => {
                    let n = n.as_i64().unwrap_or_default();
                    quote!(Int(#n))
                }
                Some(Value::String(s)) => quote!(Str(#s)),
                Some(Value::Object(o))
                    if o.get("tuple")
                        .and_then(Value::as_array)
                        .is_some_and(Vec::is_empty) =>
                {
                    quote!(EmptyTuple)
                }
                Some(Value::Object(o)) if o.contains_key("type") => {
                    let n = o
                        .get("int")
                        .and_then(Value::as_i64)
                        .ok_or("a typed default holds an int that fits in 64 bits")?;
                    let path = o["type"].as_str().ok_or("a typed default names its type")?;
                    let (module, name) = path
                        .rsplit_once('.')
                        .ok_or("a typed default names its type with a module")?;
                    quote!(Typed {
                        module: #module,
                        name: #name,
                        int: #n
                    })
                }
                Some(Value::Object(o)) if o.contains_key("float") => {
                    let f: f64 = o["float"]
                        .as_str()
                        .and_then(|s| s.parse().ok())
                        .ok_or("bad float default")?;
                    quote!(Float(#f))
                }
                Some(other) => {
                    return Err(format!(
                        "a default the class signature cannot hold: {other}"
                    ));
                }
            };
            let annotation = match &p.annotation {
                Some(text) => quote!(::std::option::Option::Some(#text)),
                None => quote!(::std::option::Option::None),
            };
            Ok(quote!(crate::kit::surface::ParamSpec {
                name: #name,
                kind: #kind,
                default: crate::kit::surface::DefaultSpec::#default,
                annotation: #annotation,
            }))
        })
        .collect()
}
