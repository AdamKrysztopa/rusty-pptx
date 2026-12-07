//! `_oxml_script(ops)`: run generated oxml members on native elements and report what
//! `tests/xml/test_oxml_generated.py` records from python-pptx's element classes.
//!
//! Ops (lists): `["new", "p:sp"]`, `["append", parent, child]`, `["setraw", el, clark, text]`,
//! `["settext", el, text_or_None]`, `["xml", el]`, `["get", el, class, member]`, `["call", el, class, member, arg]` where `arg` is
//! `None`, `("child", h)`, `("attrs", [(name, value), ...])` or `("value", value)`.
//! Results: `("node", h)`, `("nodes", [h, ...])`, `("val", value)`, `None`, the serialized
//! element, or `"ErrorClass: message"`.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyFloat, PyInt, PyList, PyString, PyTuple};
use rusty_pptx_core::error::Error;
use rusty_pptx_core::oxml::engine::{self, Arg, Ret};
use rusty_pptx_core::oxml::pyval::{CENTIPOINTS, EMU};
use rusty_pptx_core::oxml::schema_generated::ENUMS;
use rusty_pptx_core::oxml::{PyVal, SimpleType, class_by_name};
use rusty_pptx_core::xml::{Document, NodeId, QName};

fn bad(msg: &str) -> PyErr {
    PyValueError::new_err(format!("oxml script: {msg}"))
}

fn to_val(v: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    if v.is_none() {
        return Ok(PyVal::None);
    }
    if v.is_instance_of::<PyBool>() {
        return Ok(PyVal::Bool(v.extract()?));
    }
    if v.getattr("xml_value").is_ok() && v.is_instance_of::<PyInt>() {
        let cls: String = v.get_type().name()?.extract()?;
        let name: String = v.getattr("name")?.extract()?;
        let e = ENUMS
            .iter()
            .find(|e| e.name == cls)
            .ok_or_else(|| bad("unknown enum"))?;
        let member = e
            .members
            .iter()
            .find(|m| m.name == name)
            .ok_or_else(|| bad("unknown member"))?;
        return Ok(PyVal::Enum { cls: e, member });
    }
    if v.is_exact_instance_of::<PyInt>() {
        return Ok(PyVal::Int(crate::kit::text::core_int(v)?));
    }
    if v.is_instance_of::<PyInt>() {
        let qual: String = format!(
            "{}.{}",
            v.get_type().module()?.extract::<String>()?,
            v.get_type().name()?.extract::<String>()?
        );
        let class = match qual.as_str() {
            "pptx.util.Emu" => EMU,
            "pptx.util.Centipoints" => CENTIPOINTS,
            "pptx.util.Inches" => "pptx.util.Inches",
            "pptx.util.Pt" => "pptx.util.Pt",
            "pptx.util.Length" => "pptx.util.Length",
            _ => return Err(bad("unknown int subclass")),
        };
        return Ok(PyVal::Length {
            class,
            emu: crate::kit::text::core_int(v)?,
        });
    }
    if v.is_exact_instance_of::<PyFloat>() {
        return Ok(PyVal::Float(v.extract()?));
    }
    if v.is_exact_instance_of::<PyString>() {
        return Ok(PyVal::Str(v.extract()?));
    }
    if v.is_exact_instance_of::<PyTuple>() {
        let items: Vec<Bound<'_, PyAny>> = v.extract()?;
        return Ok(PyVal::Tuple(
            items.iter().map(to_val).collect::<PyResult<_>>()?,
        ));
    }
    Ok(PyVal::Other {
        type_repr: v.get_type().repr()?.extract()?,
        repr: v.repr()?.extract::<String>()?.into(),
        str: v.str()?.extract::<String>()?.into(),
        tp_name: crate::text::tp_name(v),
        buffer: crate::text::supports_buffer(v),
    })
}

/// A value as the test compares it: `(type repr, repr)`.
fn val_out(py: Python<'_>, v: &PyVal) -> PyResult<Py<PyAny>> {
    let repr = v.repr().map_err(|e| crate::errors::to_py_err(py, e))?;
    Ok((v.type_repr(), repr).into_pyobject(py)?.into_any().unbind())
}

fn err_line(e: &Error) -> String {
    let name = match e {
        Error::Value(_) => "ValueError",
        Error::Type(_) => "TypeError",
        Error::Key(_) => "KeyError",
        Error::Attribute(_) | Error::NoElementAttribute { .. } => "AttributeError",
        Error::InvalidXml(_) => "InvalidXmlError",
        Error::Overflow(_) => "OverflowError",
        Error::NotImplemented(_) => "NotImplementedError",
        Error::Index(_) => "IndexError",
        _ => "Error",
    };
    match e {
        Error::Key(key) => format!("{name}: {}", rusty_pptx_core::py::repr_str(key)),
        _ => format!("{name}: {e}"),
    }
}

struct St {
    doc: Document,
    handles: Vec<NodeId>,
}

impl St {
    fn handle(&mut self, n: NodeId) -> usize {
        match self.handles.iter().position(|&h| h == n) {
            Some(i) => i,
            None => {
                self.handles.push(n);
                self.handles.len() - 1
            }
        }
    }

    fn h(&self, v: &Bound<'_, PyAny>) -> PyResult<NodeId> {
        let i: usize = v.extract()?;
        self.handles.get(i).copied().ok_or_else(|| bad("handle"))
    }

    fn ret(&mut self, py: Python<'_>, r: Ret) -> PyResult<Py<PyAny>> {
        Ok(match r {
            Ret::Node(n) | Ret::MaybeNode(Some(n)) => ("node", self.handle(n))
                .into_pyobject(py)?
                .into_any()
                .unbind(),
            Ret::MaybeNode(None) | Ret::Unit | Ret::Val(PyVal::None) => py.None(),
            Ret::Nodes(v) => {
                let ids: Vec<usize> = v.into_iter().map(|n| self.handle(n)).collect();
                ("nodes", ids).into_pyobject(py)?.into_any().unbind()
            }
            Ret::Val(v) => ("val", val_out(py, &v)?)
                .into_pyobject(py)?
                .into_any()
                .unbind(),
        })
    }

    fn run(&mut self, py: Python<'_>, op: &[Bound<'_, PyAny>]) -> PyResult<Py<PyAny>> {
        let operand = |index| op.get(index).ok_or_else(|| bad("missing operand"));
        let name: String = operand(0)?.extract()?;
        let out: Result<Py<PyAny>, Error> = match name.as_str() {
            "new" => {
                let tag: String = operand(1)?.extract()?;
                match QName::from_prefixed(&tag) {
                    Ok(q) => {
                        let e = self.doc.create(q);
                        Ok(("node", self.handle(e))
                            .into_pyobject(py)?
                            .into_any()
                            .unbind())
                    }
                    // QName currently represents missing prefixes for its Rust callers.
                    // Normalize at this boundary so the hook renders the raw key once.
                    Err(Error::Key(_)) => Err(Error::Key(
                        tag.split_once(':')
                            .map_or(tag.as_str(), |(prefix, _)| prefix)
                            .to_owned(),
                    )),
                    Err(e) => Err(e),
                }
            }
            "st_from" | "st_to" => {
                let st_name: String = operand(1)?.extract()?;
                let st = SimpleType::by_name(&st_name)
                    .or_else(|| {
                        ENUMS
                            .iter()
                            .find(|e| e.name == st_name)
                            .map(|e| SimpleType::Enum(e))
                    })
                    .ok_or_else(|| bad("simple type"))?;
                if name == "st_from" {
                    let text: String = operand(2)?.extract()?;
                    match st.from_xml(&text) {
                        Ok(v) => self
                            .ret(py, Ret::Val(v))
                            .map_err(|e| Error::Value(e.to_string())),
                        Err(e) => Err(e),
                    }
                } else {
                    let v = to_val(operand(2)?)?;
                    st.to_xml(&v)
                        .map(|s| PyString::new(py, &s).into_any().unbind())
                }
            }
            "class_for" => {
                let tag: String = operand(1)?.extract()?;
                Ok(rusty_pptx_core::oxml::class_for_tag(&tag)
                    .map(|c| rusty_pptx_core::oxml::CLASSES[c].name)
                    .into_pyobject(py)?
                    .into_any()
                    .unbind())
            }
            "append" => {
                let (p, c) = (self.h(operand(1)?)?, self.h(operand(2)?)?);
                self.doc.append(p, c).map(|_| py.None())
            }
            "setraw" => {
                let el = self.h(operand(1)?)?;
                let clark: String = operand(2)?.extract()?;
                let text: String = operand(3)?.extract()?;
                QName::try_from_clark(&clark)
                    .and_then(|q| self.doc.set_attr(el, q, &text))
                    .map(|_| py.None())
            }
            "settext" => {
                let el = self.h(operand(1)?)?;
                let text: Option<String> = operand(2)?.extract()?;
                self.doc.set_text(el, text.as_deref()).map(|_| py.None())
            }
            "xml" => {
                let el = self.h(operand(1)?)?;
                let mut buf = Vec::new();
                self.doc.serialize_node(el, &mut buf).map(|_| {
                    PyString::new(py, &String::from_utf8_lossy(&buf))
                        .into_any()
                        .unbind()
                })
            }
            "call" | "get" => {
                let el = self.h(operand(1)?)?;
                let cls: String = operand(2)?.extract()?;
                let class = class_by_name(&cls).ok_or_else(|| bad("class"))?;
                let member: String = operand(3)?.extract()?;
                let raw = op.get(4).filter(|a| !a.is_none());
                let mut value = PyVal::None;
                let mut attrs: Vec<(String, PyVal)> = Vec::new();
                let mut child = None;
                let mut kind = String::new();
                if let Some(a) = raw {
                    let (k, payload): (String, Bound<'_, PyAny>) = a.extract()?;
                    match k.as_str() {
                        "child" => child = Some(self.h(&payload)?),
                        "value"
                            if name == "call" && cls == "CT_NumDataSource" && member == "pt_v" =>
                        {
                            // The hook must run `%d` on the live object before converting it
                            // into a core value; Decimal and Fraction are not PyVal numbers.
                            match PyString::new(py, "%d").rem(&payload) {
                                Ok(text) => {
                                    let integer = py.get_type::<PyInt>().call1((text,))?;
                                    value = PyVal::Int(crate::kit::text::core_int(&integer)?);
                                }
                                Err(error) => {
                                    let line = PyString::new(py, "%s: %s")
                                        .rem((error.get_type(py).name()?, error.value(py)))?;
                                    return Ok(line.unbind());
                                }
                            }
                        }
                        "value" => value = to_val(&payload)?,
                        "attrs" => {
                            let pairs: Vec<(String, Bound<'_, PyAny>)> = payload.extract()?;
                            for (n, v) in pairs {
                                attrs.push((n, to_val(&v)?));
                            }
                        }
                        _ => return Err(bad("arg kind")),
                    }
                    kind = k;
                }
                let refs: Vec<(&str, PyVal)> =
                    attrs.iter().map(|(n, v)| (n.as_str(), v.clone())).collect();
                let arg = match kind.as_str() {
                    "child" => Arg::Child(child.ok_or_else(|| bad("child"))?),
                    "value" => Arg::Value(&value),
                    "attrs" => Arg::Attrs(&refs),
                    _ => Arg::None,
                };
                let r = if name == "get" {
                    engine::call_ref(&self.doc, el, class, &member)
                } else {
                    engine::call(&mut self.doc, el, class, &member, arg)
                };
                match r {
                    Ok(r) => Ok(self.ret(py, r)?),
                    Err(e) => Err(e),
                }
            }
            _ => return Err(bad("unknown op")),
        };
        Ok(match out {
            Ok(v) => v,
            Err(e) => PyString::new(py, &err_line(&e)).into_any().unbind(),
        })
    }
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _oxml_script(py: Python<'_>, ops: &Bound<'_, PyList>) -> PyResult<Py<PyList>> {
    let mut st = St {
        doc: Document::parse(b"<scratch/>").map_err(|e| bad(&e.to_string()))?,
        handles: Vec::new(),
    };
    let out = PyList::empty(py);
    for op in ops.iter() {
        let op: Vec<Bound<'_, PyAny>> = op.extract()?;
        out.append(st.run(py, &op)?)?;
    }
    Ok(out.unbind())
}

/// `py_float_str` for the 100k-float comparison with `str(float)`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _py_float_str(values: Vec<f64>) -> Vec<String> {
    values
        .into_iter()
        .map(rusty_pptx_core::py_float_str)
        .collect()
}

/// Build `<r><x><x>…` `depth` levels deep through the tree API (the parser caps depth at 256)
/// with text in the innermost element, and evaluate `exprs` from the root: XPath results as
/// `(kind, value)`, ElementPath (`"ep:" + path`) as the number of matches.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _xpath_deep_chain(
    depth: usize,
    exprs: Vec<String>,
) -> PyResult<Vec<(String, String)>> {
    // Appending one element at a time costs a walk over the parent's ancestors, so the
    // chain grows by deep copies of a 200-level block.
    const BLOCK: usize = 200;
    let first = depth.min(BLOCK);
    let block_xml = format!("<r>{}{}</r>", "<x>".repeat(first), "</x>".repeat(first));
    let mut doc = Document::parse(block_xml.as_bytes()).map_err(|e| bad(&e.to_string()))?;
    let root = doc.root();
    let deepest = |doc: &Document, mut n: NodeId| -> NodeId {
        while let Some(c) = doc.children(n).ok().and_then(|mut c| c.next()) {
            n = c;
        }
        n
    };
    let mut cur = deepest(&doc, root);
    let mut levels = first;
    if depth - levels >= BLOCK {
        let template = doc
            .children(root)
            .map_err(|e| bad(&e.to_string()))?
            .next()
            .ok_or_else(|| bad("block"))?;
        let pristine = doc.deep_copy(template).map_err(|e| bad(&e.to_string()))?;
        let _pin = doc.pin(pristine).map_err(|e| bad(&e.to_string()))?;
        while depth - levels >= BLOCK {
            let copy = doc.deep_copy(pristine).map_err(|e| bad(&e.to_string()))?;
            doc.append(cur, copy).map_err(|e| bad(&e.to_string()))?;
            cur = deepest(&doc, copy);
            levels += BLOCK;
        }
    }
    while levels < depth {
        let x = doc.create(QName::from_parts(None, "x"));
        doc.append(cur, x).map_err(|e| bad(&e.to_string()))?;
        cur = x;
        levels += 1;
    }
    doc.set_text(cur, Some("deep"))
        .map_err(|e| bad(&e.to_string()))?;
    let ns = rusty_pptx_core::xml::NsMap::new();
    let mut out = Vec::new();
    for e in exprs {
        if let Some(path) = e.strip_prefix("ep:") {
            let r = rusty_pptx_core::xml::elementpath::findall(&doc, root, path, None);
            out.push(match r {
                Ok(v) => ("count".into(), v.len().to_string()),
                Err(err) => ("error".into(), err.to_string()),
            });
            continue;
        }
        out.push(match doc.xpath(root, &e, &ns) {
            Ok(rusty_pptx_core::xml::XValue::Str(s)) => ("str".into(), s),
            Ok(rusty_pptx_core::xml::XValue::Num(n)) => {
                ("num".into(), rusty_pptx_core::py_float_str(n))
            }
            Ok(rusty_pptx_core::xml::XValue::Bool(b)) => ("bool".into(), b.to_string()),
            Ok(rusty_pptx_core::xml::XValue::Items(v)) => ("items".into(), v.len().to_string()),
            Err(err) => ("error".into(), err.to_string()),
        });
    }
    Ok(out)
}

/// `repr(s)` as `rusty_pptx_core::py::repr_str` writes it, for comparison with the interpreter.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _py_repr(values: Vec<String>) -> Vec<String> {
    values
        .iter()
        .map(|s| rusty_pptx_core::py::repr_str(s))
        .collect()
}
