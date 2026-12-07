//! Runs the oracle goldens (`tests/fixtures/chart_oxml/*.json`, written by
//! `scripts/dump_chart_oxml_goldens.py`) through the Python entry: every case parses its tree,
//! runs one member through the engine's dynamic dispatch and compares the result, the error and
//! the serialized tree with what python-pptx 1.0.2 gave.

use serde_json::Value;

use crate::error::Error;
use crate::oxml::engine::{self, Arg, Ret};
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::BASEOXMLELEMENT;
use crate::xml::{Document, NodeId};

fn fixture(name: &str) -> Value {
    let path = format!(
        "{}/tests/fixtures/chart_oxml/{name}.json",
        env!("CARGO_MANIFEST_DIR")
    );
    let text = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{path}: {e}"));
    serde_json::from_str(&text).unwrap_or_else(|e| panic!("{path}: {e}"))
}

fn error_class(e: &Error) -> &'static str {
    match e {
        Error::InvalidXml(_) => "pptx.exc.InvalidXmlError",
        Error::Value(_) => "builtins.ValueError",
        Error::Type(_) => "builtins.TypeError",
        Error::Index(_) => "builtins.IndexError",
        Error::Key(_) => "builtins.KeyError",
        Error::Attribute(_) => "builtins.AttributeError",
        Error::Overflow(_) => "builtins.OverflowError",
        Error::NotImplemented(_) => "builtins.NotImplementedError",
        Error::XmlSyntax { .. } => "lxml.etree.XMLSyntaxError",
        Error::Memory => "builtins.MemoryError",
        other => panic!("no Python class for {other:?}"),
    }
}

fn arg_of(v: &Value) -> Option<PyVal> {
    if v.is_null() {
        return None;
    }
    let text = v["v"].as_str().unwrap_or_default();
    Some(match v["t"].as_str().unwrap() {
        "none" => PyVal::None,
        "bool" => PyVal::Bool(v["v"].as_bool().unwrap()),
        "int" => PyVal::Int(crate::py::parse_int(text).unwrap()),
        "float" => PyVal::Float(text.parse().unwrap()),
        "str" => PyVal::Str(text.to_owned()),
        "other" => PyVal::Other {
            type_repr: "<class 'list'>".into(),
            repr: text.into(),
            str: text.into(),
            tp_name: "list".into(),
            buffer: false,
        },
        t => panic!("argument type {t}"),
    })
}

fn path_of(doc: &Document, root: NodeId, mut n: NodeId) -> Option<Vec<usize>> {
    let mut out = Vec::new();
    while n != root {
        let parent = doc.parent(n).unwrap()?;
        out.push(doc.index_of(parent, n).unwrap().unwrap());
        n = parent;
    }
    out.reverse();
    Some(out)
}

fn at(doc: &Document, root: NodeId, path: &[Value]) -> NodeId {
    let mut n = root;
    for i in path {
        n = doc
            .child_at(n, i.as_i64().unwrap() as isize)
            .unwrap()
            .unwrap();
    }
    n
}

pub(crate) fn tostring(doc: &Document, n: NodeId) -> String {
    let mut out = Vec::new();
    doc.serialize_node(n, &mut out).unwrap();
    String::from_utf8(out).unwrap()
}

fn clip(s: &str) -> &str {
    &s[..s.len().min(400)]
}

fn node_value(doc: &Document, root: NodeId, n: NodeId) -> Value {
    match path_of(doc, root, n) {
        Some(p) => serde_json::json!({ "node": p }),
        None => serde_json::json!({ "detached": tostring(doc, n) }),
    }
}

fn encode(doc: &Document, root: NodeId, r: &crate::error::Result<Ret>) -> Value {
    match r {
        Err(e) => serde_json::json!({ "error": [error_class(e), e.to_string()] }),
        Ok(Ret::Unit | Ret::MaybeNode(None) | Ret::Val(PyVal::None)) => {
            serde_json::json!({ "none": true })
        }
        Ok(Ret::Node(n) | Ret::MaybeNode(Some(n))) => node_value(doc, root, *n),
        Ok(Ret::Nodes(v)) => {
            let items: Vec<Value> = v
                .iter()
                .map(|n| serde_json::json!(path_of(doc, root, *n)))
                .collect();
            serde_json::json!({ "nodes": items })
        }
        Ok(Ret::Val(v)) => {
            serde_json::json!({ "type": v.type_repr(), "repr": v.repr().expect("a repr") })
        }
    }
}

/// The error message upstream's `str(e)` carries, without lxml's trailing source position.
fn normalize(v: &Value) -> Value {
    if let Some([c, m]) = v["error"].as_array().map(|a| &a[..]) {
        let m = m.as_str().unwrap();
        let m = m.split(" (<string>, line").next().unwrap();
        return serde_json::json!({ "error": [c, m] });
    }
    v.clone()
}

struct Deferred(Value);

impl Deferred {
    fn load() -> Deferred {
        Deferred(fixture("deferred"))
    }

    /// A member with no Python entry in this task: the adapter of T26a provides it.
    fn member(&self, member: &str) -> bool {
        self.0["members"].get(member).is_some()
    }

    fn truthiness(&self, member: &str, arg: &Value) -> bool {
        self.0["truthiness"].get(member).is_some() && arg["t"] == "other"
    }
}

/// Run the cases of one golden file; returns how many ran against the Python entry.
pub(crate) fn run(file: &str) -> usize {
    let fx = fixture(file);
    let docs = &fx["docs"];
    let cases = fx["cases"].as_array().unwrap();
    assert!(
        cases.len() >= fx["header"]["min_cases"].as_u64().unwrap() as usize,
        "{file}: the golden file lost cases"
    );
    let deferred = Deferred::load();
    let (mut ran, mut bad) = (0, Vec::new());
    for case in cases {
        let id = case["id"].as_str().unwrap();
        let member = case["member"].as_str().unwrap();
        let kind = case["kind"].as_str().unwrap();
        let expect = normalize(&case["result"]);
        let arg = arg_of(&case["arg"]);
        if kind == "static" {
            match super::golden_static::run(case["class"].as_str().unwrap(), member, &arg) {
                None => bad.push(format!("{id}: no typed factory for {member}")),
                Some(got) => {
                    ran += 1;
                    if normalize(&got) != expect {
                        bad.push(format!("{id}: expected {expect}, got {got}"));
                    }
                }
            }
            continue;
        }
        let base = docs[case["doc"].as_str().unwrap()].as_str().unwrap();
        let mut doc = Document::parse(base.as_bytes()).unwrap();
        let root = doc.root();
        let el = at(&doc, root, case["path"].as_array().unwrap());
        let class_hint = BASEOXMLELEMENT;
        let outcome = match (kind, &arg) {
            ("set", Some(v)) => engine::call(&mut doc, el, class_hint, member, Arg::Value(v)),
            ("call", Some(v)) => engine::call(&mut doc, el, class_hint, member, Arg::Value(v)),
            _ => engine::call(&mut doc, el, class_hint, member, Arg::None),
        };
        let handed_off = deferred.member(member) || deferred.truthiness(member, &case["arg"]);
        if let Err(Error::NotImplemented(m)) = &outcome
            && m.contains(" is written by hand upstream and is ported by")
        {
            if handed_off {
                ran += 1;
            } else {
                bad.push(format!("{id}: unported: {m}"));
            }
            continue;
        }
        if handed_off {
            bad.push(format!("{id}: {member} is deferred to T26a but answers"));
            continue;
        }
        ran += 1;
        let got = encode(&doc, root, &outcome);
        let expect_after = case["xml_after"]
            .as_str()
            .map_or(base, |k| docs[k].as_str().unwrap());
        let after = tostring(&doc, root);
        if normalize(&got) != expect || after != expect_after {
            bad.push(format!(
                "{id}: expected {expect}, got {got}\n  tree expected {}\n  tree got      {}",
                clip(expect_after),
                clip(&after)
            ));
        }
    }
    assert!(
        bad.is_empty(),
        "{file}: {} of {} cases differ:\n{}",
        bad.len(),
        cases.len(),
        bad.iter().take(12).cloned().collect::<Vec<_>>().join("\n")
    );
    ran
}

/// The members the Python entry hands to T26a (generators, `cat_pts`' list with holes): their
/// typed functions against the same goldens.
pub(crate) fn run_typed(file: &str) -> usize {
    use crate::chart::oxml_chart as oc;
    let fx = fixture(file);
    let docs = &fx["docs"];
    let mut ran = 0;
    for case in fx["cases"].as_array().unwrap() {
        let id = case["id"].as_str().unwrap();
        let member = case["member"].as_str().unwrap();
        if !matches!(member, "cat_pts" | "iter_sers" | "iter_xCharts") {
            continue;
        }
        let base = docs[case["doc"].as_str().unwrap()].as_str().unwrap();
        let doc = Document::parse(base.as_bytes()).unwrap();
        let root = doc.root();
        let el = at(&doc, root, case["path"].as_array().unwrap());
        let got: Value = match (member, case["class"].as_str().unwrap()) {
            ("cat_pts", _) => match oc::x_chart_cat_pts(&doc, el) {
                Ok(v) => serde_json::json!({
                    "nodes": (0..v.len().expect("a golden count fits a list"))
                        .map(|at| v.present.get(&at).map(|&n| path_of(&doc, root, n)))
                        .collect::<Vec<_>>()
                }),
                Err(e) => serde_json::json!({ "error": [error_class(&e), e.to_string()] }),
            },
            ("iter_xCharts", _) => encode(
                &doc,
                root,
                &oc::plot_area_x_charts(&doc, el).map(Ret::Nodes),
            ),
            ("iter_sers", "CT_PlotArea") => {
                encode(&doc, root, &oc::plot_area_sers(&doc, el).map(Ret::Nodes))
            }
            ("iter_sers", _) => encode(&doc, root, &oc::x_chart_sers(&doc, el).map(Ret::Nodes)),
            _ => unreachable!(),
        };
        assert_eq!(normalize(&got), normalize(&case["result"]), "{id}");
        ran += 1;
    }
    assert!(ran > 0, "{file}: no typed-only cases");
    ran
}
