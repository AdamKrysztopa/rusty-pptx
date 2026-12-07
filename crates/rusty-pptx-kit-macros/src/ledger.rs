//! `contracts/public.json` as the macros read it: the signature of each callable row.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::OnceLock;

use serde_json::Value;

pub struct Param {
    pub name: String,
    pub kind: String,
    pub default: Option<Value>,
    /// upstream's annotation, as the text it has under `from __future__ import annotations`.
    pub annotation: Option<String>,
}

pub struct Row {
    pub kind: String,
    pub params: Option<Vec<Param>>,
    /// The parameters of the setter of a `property-rw` row.
    pub setter: Option<Vec<Param>>,
    /// The method resolution order of a class row, as qualified names.
    pub mro: Vec<String>,
    /// upstream's return annotation, as text.
    pub ret: Option<String>,
}

/// `__doc__` of a row before CPython 3.13 and from it.
pub struct Doc {
    pub raw: String,
    pub compiled: String,
}

pub struct Ledger {
    pub rows: HashMap<String, Row>,
    /// `contracts/docstrings.json`: `None` for a row python-pptx gives no docstring.
    pub docs: HashMap<String, Option<Doc>>,
}

impl Ledger {
    /// The row of `name` on `class_id`: its own, else the first class of the row's `mro` that has
    /// one, which is the row a member the class inherits is described by. The kit names the hidden
    /// method after the Rust struct that re-binds it, not after the class that defines it.
    pub fn member(&self, class_id: &str, name: &str) -> Option<&Row> {
        self.member_id(class_id, name)
            .and_then(|id| self.rows.get(&id))
    }

    /// The id of the row `member` resolves to.
    pub fn member_id(&self, class_id: &str, name: &str) -> Option<String> {
        let own = format!("{class_id}.{name}");
        if self.rows.contains_key(&own) {
            return Some(own);
        }
        let class = self.rows.get(class_id)?;
        class
            .mro
            .iter()
            .skip(1)
            .map(|base| format!("{base}.{name}"))
            .find(|id| self.rows.contains_key(id))
    }

    /// `member` of a dotted row id (`pptx.slide.NotesSlide.__init__`).
    pub fn by_dotted(&self, dotted: &str) -> Option<&Row> {
        if let Some(row) = self.rows.get(dotted) {
            return Some(row);
        }
        let (class_id, name) = dotted.rsplit_once('.')?;
        self.member(class_id, name)
    }
}

static LEDGER: OnceLock<Result<Ledger, String>> = OnceLock::new();

/// The public API of python-pptx, the private members the binding exposes, and the hand-written
/// members of the oxml classes.
const FILES: [&str; 3] = ["public.json", "private-signatures.json", "oxml.json"];

fn load() -> Result<Ledger, String> {
    let manifest = std::env::var("CARGO_MANIFEST_DIR").map_err(|e| e.to_string())?;
    let contract = |file: &str| -> Result<Value, String> {
        let path = PathBuf::from(&manifest)
            .join("../../contracts")
            .join(file)
            .canonicalize()
            .map_err(|e| format!("contracts/{file}: {e}"))?;
        let text =
            std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
        serde_json::from_str(&text).map_err(|e| format!("{file}: {e}"))
    };
    let mut table = HashMap::new();
    for file in FILES {
        read_rows(&contract(file)?, file, &mut table)?;
    }
    Ok(Ledger {
        rows: table,
        docs: read_docs(&contract("docstrings.json")?)?,
    })
}

fn read_docs(doc: &Value) -> Result<HashMap<String, Option<Doc>>, String> {
    let rows = doc
        .get("docs")
        .and_then(Value::as_object)
        .ok_or("docstrings.json has no docs")?;
    rows.iter()
        .map(|(id, entry)| {
            let both = |raw: &str, compiled: &str| Doc {
                raw: raw.to_owned(),
                compiled: compiled.to_owned(),
            };
            let read = match entry {
                Value::Null => None,
                Value::String(text) => Some(both(text, text)),
                Value::Array(pair) => match pair.as_slice() {
                    [Value::String(raw), Value::String(compiled)] => Some(both(raw, compiled)),
                    _ => return Err(format!("docstrings.json: {id} is no pair of texts")),
                },
                _ => return Err(format!("docstrings.json: {id} is no docstring")),
            };
            Ok((id.clone(), read))
        })
        .collect()
}

fn read_params(signature: Option<&Value>) -> Option<Vec<Param>> {
    signature
        .and_then(|s| s.get("params"))
        .and_then(Value::as_array)
        .map(|ps| {
            ps.iter()
                .map(|p| Param {
                    name: p["name"].as_str().unwrap_or_default().to_owned(),
                    kind: p["kind"].as_str().unwrap_or_default().to_owned(),
                    default: p.get("default").cloned(),
                    annotation: p
                        .get("annotation")
                        .and_then(Value::as_str)
                        .map(str::to_owned),
                })
                .collect()
        })
}

fn read_rows(doc: &Value, file: &str, table: &mut HashMap<String, Row>) -> Result<(), String> {
    let rows = doc
        .get("rows")
        .and_then(Value::as_array)
        .ok_or_else(|| format!("{file} has no rows"))?;
    for row in rows {
        let (Some(id), Some(mut kind)) = (
            row.get("id").and_then(Value::as_str),
            row.get("kind").and_then(Value::as_str),
        ) else {
            continue;
        };
        if kind == "hand" {
            let Some(member) = row.get("member_kind").and_then(Value::as_str) else {
                continue;
            };
            kind = member;
        }
        let params = read_params(row.get("signature"));
        let setter = read_params(row.get("setter"));
        let mro = row
            .get("mro")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(|item| item.as_str().map(str::to_owned))
                    .collect()
            })
            .unwrap_or_default();
        table.insert(
            id.to_owned(),
            Row {
                kind: kind.to_owned(),
                params,
                setter,
                mro,
                ret: row
                    .get("signature")
                    .and_then(|s| s.get("return"))
                    .and_then(Value::as_str)
                    .map(str::to_owned),
            },
        );
    }
    Ok(())
}

pub fn get() -> Result<&'static Ledger, String> {
    LEDGER.get_or_init(load).as_ref().map_err(Clone::clone)
}
