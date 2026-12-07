//! `_xml_edit_script(bytes, ops_json)`: replay an lxml edit script on native documents and
//! report the same observations `tests/xml/test_tree_differential.py` takes from lxml.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyList};
use rusty_pptx_core::error::Error;
use rusty_pptx_core::py_float_str;
use rusty_pptx_core::xml::{
    Document, NodeId, NodeKind, PinGuard, Place, QName, Slice, XItem, XValue, adopt, adopt_into,
    elementpath,
};

struct Handle {
    doc: usize,
    id: NodeId,
    _pin: PinGuard,
}

struct State {
    docs: Vec<Document>,
    handles: Vec<Option<Handle>>,
    /// The JSON observation a query op leaves for its log line.
    out: Option<String>,
}

type NsPairs = Vec<(Option<String>, Option<String>)>;

fn js(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn js_opt(s: Option<String>) -> String {
    s.map_or_else(|| "null".to_owned(), |s| js(&s))
}

fn err_line(e: Error) -> String {
    let (kind, msg) = match e {
        Error::Value(m) => ("ValueError", m),
        Error::Type(m) => ("TypeError", m),
        Error::Index(m) => ("IndexError", m),
        Error::Attribute(m) => ("AttributeError", m),
        e @ Error::NoElementAttribute { .. } => ("AttributeError", e.to_string()),
        Error::Key(m) => ("KeyError", m),
        Error::XPathEval(m) => ("XPathEvalError", m),
        Error::Syntax(m) => ("SyntaxError", m),
        other => ("Error", other.to_string()),
    };
    format!("{kind}: {msg}")
}

fn bad(msg: &str) -> Error {
    Error::NotImplemented(format!("edit script: {msg}"))
}

impl State {
    fn h(&self, i: usize) -> Result<(usize, NodeId), Error> {
        match self.handles.get(i) {
            Some(Some(h)) => Ok((h.doc, h.id)),
            _ => Err(bad("dropped or unknown handle")),
        }
    }

    fn add(&mut self, doc: usize, id: NodeId) -> Result<(), Error> {
        let pin = self.docs[doc].pin(id)?;
        self.handles.push(Some(Handle { doc, id, _pin: pin }));
        Ok(())
    }

    /// append / insert / addnext / addprevious, across documents when the operands differ.
    fn place(&mut self, op: &str, target: usize, index: isize, child: usize) -> Result<(), Error> {
        let (dt, t) = self.h(target)?;
        let (dc, c) = self.h(child)?;
        if dt == dc {
            let d = &mut self.docs[dt];
            return match op {
                "append" => d.append(t, c),
                "insert" => d.insert(t, index, c),
                "addnext" => d.add_next(t, c),
                _ => d.add_prev(t, c),
            };
        }
        let place = match op {
            "append" => Place::Append(t),
            "insert" => Place::Insert(t, index),
            "addnext" => Place::Next(t),
            _ => Place::Prev(t),
        };
        self.transfer(dt, dc, c, Some(place)).map(drop)
    }

    fn adopt_for(&mut self, dst: usize, handle: usize) -> Result<NodeId, Error> {
        let (src, node) = self.h(handle)?;
        if dst == src {
            return Ok(node);
        }
        self.transfer(dst, src, node, None)
    }

    fn transfer(
        &mut self,
        dt: usize,
        dc: usize,
        node: NodeId,
        place: Option<Place>,
    ) -> Result<NodeId, Error> {
        let (dst, src) = if dt < dc {
            let (a, b) = self.docs.split_at_mut(dc);
            (&mut a[dt], &mut b[0])
        } else {
            let (a, b) = self.docs.split_at_mut(dt);
            (&mut b[0], &mut a[dc])
        };
        let mut moved = Vec::new();
        let mut relocate = |old, new| moved.push((old, new));
        let new = match place {
            Some(place) => adopt_into(dst, place, src, node, &mut relocate)?,
            None => adopt(dst, src, node, &mut relocate)?,
        };
        for (old, new) in moved {
            for h in self.handles.iter_mut().flatten() {
                if h.doc == dc && h.id == old {
                    h.doc = dt;
                    h.id = new;
                }
            }
        }
        Ok(new)
    }

    fn run(&mut self, op: &[Bound<'_, PyAny>]) -> Result<(), Error> {
        let name: String = op
            .first()
            .and_then(|v| v.extract().ok())
            .ok_or_else(|| bad("op name"))?;
        let int = |i: usize| -> Result<isize, Error> {
            op.get(i)
                .and_then(|v| v.extract().ok())
                .ok_or_else(|| bad("int"))
        };
        let idx = |i: usize| -> Result<usize, Error> { int(i).map(|v| v as usize) };
        let opt_int = |i: usize| -> Result<Option<isize>, Error> {
            op.get(i)
                .ok_or_else(|| bad("arg"))?
                .extract()
                .map_err(|_| bad("int"))
        };
        let opt_str = |i: usize| -> Result<Option<String>, Error> {
            op.get(i)
                .ok_or_else(|| bad("arg"))?
                .extract()
                .map_err(|_| bad("str"))
        };
        let clark = |i: usize| -> Result<QName, Error> {
            QName::try_from_clark(&opt_str(i)?.ok_or_else(|| bad("tag"))?)
        };
        let clarks = |i: usize| -> Result<Vec<QName>, Error> {
            let v: Vec<String> = op
                .get(i)
                .ok_or_else(|| bad("arg"))?
                .extract()
                .map_err(|_| bad("tags"))?;
            v.iter().map(|s| QName::try_from_clark(s)).collect()
        };
        let ns_pairs = |i: usize| -> Result<Option<NsPairs>, Error> {
            let raw: Option<Vec<Vec<Option<String>>>> = op
                .get(i)
                .ok_or_else(|| bad("arg"))?
                .extract()
                .map_err(|_| bad("namespaces"))?;
            Ok(raw.map(|v| {
                v.into_iter()
                    .map(|mut p| {
                        let u = p.pop().flatten();
                        (p.pop().flatten(), u)
                    })
                    .collect()
            }))
        };
        let slice = |i: usize| -> Result<Slice, Error> {
            Ok(Slice {
                start: opt_int(i)?,
                stop: opt_int(i + 1)?,
                step: opt_int(i + 2)?,
            })
        };
        match name.as_str() {
            "append" | "addnext" | "addprevious" => self.place(&name, idx(1)?, 0, idx(2)?),
            "insert" => self.place("insert", idx(1)?, int(2)?, idx(3)?),
            "remove" => {
                let (dp, p) = self.h(idx(1)?)?;
                let (dc, c) = self.h(idx(2)?)?;
                if dp != dc || self.docs[dc].parent(c)? != Some(p) {
                    return Err(Error::Value("Element is not a child of this node.".into()));
                }
                self.docs[dc].remove(c)
            }
            "replace" => {
                let (d, p) = self.h(idx(1)?)?;
                let (old_doc, old) = self.h(idx(2)?)?;
                let (src, node) = self.h(idx(3)?)?;
                if old_doc != d || self.docs[d].parent(old)? != Some(p) {
                    return Err(Error::Value("Element is not a child of this node.".into()));
                }
                if src == d {
                    self.docs[d].replace(p, old, node)
                } else {
                    self.transfer(d, src, node, Some(Place::Prev(old)))?;
                    self.docs[d].remove(old)
                }
            }
            "setitem" => {
                let (d, p) = self.h(idx(1)?)?;
                let index = int(2)?;
                let (src, child) = self.h(idx(3)?)?;
                if src == d {
                    self.docs[d].set_child(p, index, child)
                } else {
                    self.transfer(d, src, child, Some(Place::SetChild(p, index)))
                        .map(drop)
                }
            }
            "delitem" => {
                let (d, p) = self.h(idx(1)?)?;
                self.docs[d].delete_child(p, int(2)?)
            }
            "delslice" => {
                let (d, p) = self.h(idx(1)?)?;
                self.docs[d].delete_slice(p, slice(2)?)
            }
            "setslice" => {
                let (d, p) = self.h(idx(1)?)?;
                let hs: Vec<usize> = op
                    .get(5)
                    .ok_or_else(|| bad("arg"))?
                    .extract()
                    .map_err(|_| bad("list"))?;
                let slice = slice(2)?;
                self.docs[d].check_slice_assign(p, slice, hs.len())?;
                let children = hs
                    .into_iter()
                    .map(|child| self.adopt_for(d, child))
                    .collect::<Result<Vec<_>, _>>()?;
                self.docs[d].replace_slice(p, slice, &children)
            }
            "clear" => {
                let (d, n) = self.h(idx(1)?)?;
                let keep: bool = op
                    .get(2)
                    .and_then(|v| v.extract().ok())
                    .ok_or_else(|| bad("bool"))?;
                self.docs[d].clear(n, keep)
            }
            "set" => {
                let (d, n) = self.h(idx(1)?)?;
                let v = opt_str(3)?.ok_or_else(|| bad("value"))?;
                self.docs[d].set_attr(n, clark(2)?, &v)
            }
            "unset" => {
                let (d, n) = self.h(idx(1)?)?;
                self.docs[d].remove_attr(n, &clark(2)?).map(|_| ())
            }
            "text" => {
                let (d, n) = self.h(idx(1)?)?;
                self.docs[d].set_text(n, opt_str(2)?.as_deref())
            }
            "tail" => {
                let (d, n) = self.h(idx(1)?)?;
                self.docs[d].set_tail(n, opt_str(2)?.as_deref())
            }
            "rename" => {
                let (d, n) = self.h(idx(1)?)?;
                if self.docs[d].kind(n)? != NodeKind::Element {
                    return self.docs[d].rename(n, "x");
                }
                let tag = opt_str(2)?.ok_or_else(|| bad("tag"))?;
                self.docs[d].rename(n, &tag)
            }
            "deepcopy" => {
                let (d, n) = self.h(idx(1)?)?;
                let c = self.docs[d].deep_copy(n)?;
                self.add(d, c)
            }
            "create" => {
                let d = idx(1)?;
                if d >= self.docs.len() {
                    return Err(bad("document index"));
                }
                let q = clark(2)?;
                let nsmap: Option<Vec<Vec<Option<String>>>> = op
                    .get(3)
                    .ok_or_else(|| bad("arg"))?
                    .extract()
                    .map_err(|_| bad("nsmap"))?;
                let c = match nsmap {
                    None => self.docs[d].create(q),
                    Some(m) => {
                        let pairs = m
                            .iter()
                            .map(|kv| match kv.as_slice() {
                                [p, Some(u)] => Ok((p.as_deref(), u.as_str())),
                                _ => Err(bad("nsmap pair")),
                            })
                            .collect::<Result<Vec<(Option<&str>, &str)>, Error>>()?;
                        self.docs[d].create_with_nsmap(q, &pairs)?
                    }
                };
                self.add(d, c)
            }
            "comment" => {
                let d = idx(1)?;
                if d >= self.docs.len() {
                    return Err(bad("document index"));
                }
                let c = self.docs[d].create_comment(opt_str(2)?.as_deref())?;
                self.add(d, c)
            }
            "parse" => {
                let xml = opt_str(1)?.ok_or_else(|| bad("xml"))?;
                let doc = Document::parse(xml.as_bytes())?;
                let root = doc.root();
                self.docs.push(doc);
                self.add(self.docs.len() - 1, root)
            }
            "drop" => {
                let i = idx(1)?;
                match self.handles.get_mut(i) {
                    Some(h @ Some(_)) => *h = None,
                    _ => return Err(bad("drop")),
                }
                Ok(())
            }
            "reclaim" => {
                for d in &mut self.docs {
                    d.reclaim();
                }
                Ok(())
            }
            "insert_in_sequence" => {
                let (d, p) = self.h(idx(1)?)?;
                let (src, child) = self.h(idx(2)?)?;
                let tags = clarks(3)?;
                if src == d {
                    return self.docs[d].insert_in_sequence(p, child, &tags);
                }
                let mut place = Place::Append(p);
                for tag in tags {
                    if let Some(successor) = self.docs[d].first_child_named(p, &tag)? {
                        place = Place::Prev(successor);
                        break;
                    }
                }
                self.transfer(d, src, child, Some(place)).map(drop)
            }
            "get_or_add" => {
                let (d, p) = self.h(idx(1)?)?;
                let q = clark(2)?;
                if self.docs[d].first_child_named(p, &q)?.is_some() {
                    return Ok(());
                }
                let c = self.docs[d].create(q);
                self.add(d, c)?;
                self.docs[d].insert_in_sequence(p, c, &clarks(3)?)
            }
            "xpath" => {
                let (d, n) = self.h(idx(1)?)?;
                let expr = opt_str(2)?.ok_or_else(|| bad("expr"))?;
                let pairs = ns_pairs(3)?.unwrap_or_default();
                let ns: Vec<(Option<&str>, Option<&str>)> = pairs
                    .iter()
                    .map(|(p, u)| (p.as_deref(), u.as_deref()))
                    .collect();
                let v = self.docs[d].xpath_ns(n, &expr, &ns)?;
                self.out = Some(self.encode_xvalue(d, v));
                Ok(())
            }
            "ep" => {
                let method = opt_str(1)?.ok_or_else(|| bad("method"))?;
                let (d, n) = self.h(idx(2)?)?;
                let path = opt_str(3)?.ok_or_else(|| bad("path"))?;
                let pairs = ns_pairs(4)?;
                let refs: Option<Vec<(Option<&str>, &str)>> = pairs.as_ref().map(|v| {
                    v.iter()
                        .map(|(p, u)| (p.as_deref(), u.as_deref().unwrap_or("None")))
                        .collect()
                });
                let ns = refs.as_deref();
                let doc = &self.docs[d];
                let enc = match method.as_str() {
                    "find" => match elementpath::find(doc, n, &path, ns)? {
                        None => "null".to_owned(),
                        Some(e) => format!("[\"node\",{}]", js_opt(self.marker(d, Some(e)))),
                    },
                    "findtext" => match elementpath::findtext(doc, n, &path, ns)? {
                        None => "null".to_owned(),
                        Some(t) => format!("[\"s\",{}]", js(&t)),
                    },
                    "findall" | "iterfind" => {
                        let items: Vec<String> = elementpath::findall(doc, n, &path, ns)?
                            .into_iter()
                            .map(|e| format!("[\"node\",{}]", js_opt(self.marker(d, Some(e)))))
                            .collect();
                        format!("[\"list\",[{}]]", items.join(","))
                    }
                    _ => return Err(bad("ep method")),
                };
                self.out = Some(enc);
                Ok(())
            }
            _ => Err(bad("unknown op")),
        }
    }

    fn encode_xvalue(&self, d: usize, v: XValue) -> String {
        match v {
            XValue::Bool(b) => format!("[\"bool\",{b}]"),
            XValue::Num(n) => format!("[\"num\",{}]", js(&py_float_str(n))),
            XValue::Str(s) => format!("[\"s\",{}]", js(&s)),
            XValue::Items(items) => {
                let parts: Vec<String> = items
                    .into_iter()
                    .map(|it| match it {
                        XItem::Node(n) => format!("[\"node\",{}]", js_opt(self.marker(d, Some(n)))),
                        XItem::Namespace { prefix, uri } => {
                            format!("[\"ns\",[{},{}]]", js_opt(prefix), js(&uri))
                        }
                        XItem::Str {
                            value,
                            origin,
                            is_attr,
                            is_tail,
                            attr_name,
                        } => format!(
                            "[\"str\",{},{is_attr},{is_tail},{},{}]",
                            js(&value),
                            js_opt(attr_name.map(|q| q.clark())),
                            js_opt(self.marker(d, origin)),
                        ),
                    })
                    .collect();
                format!("[\"list\",[{}]]", parts.join(","))
            }
        }
    }

    fn marker(&self, doc: usize, n: Option<NodeId>) -> Option<String> {
        let n = n?;
        Some(
            self.handles
                .iter()
                .position(|h| h.as_ref().is_some_and(|h| h.doc == doc && h.id == n))
                .map_or_else(|| "x".to_owned(), |i| i.to_string()),
        )
    }

    fn observe(&self, i: usize, h: &Handle) -> Result<Vec<Option<String>>, Error> {
        let d = &self.docs[h.doc];
        let mut out = Vec::new();
        d.serialize_node(h.id, &mut out)?;
        let mut path = Vec::new();
        let mut cur = h.id;
        while let Some(p) = d.parent(cur)? {
            path.push(d.index_of(p, cur)?.unwrap_or(usize::MAX).to_string());
            cur = p;
        }
        path.reverse();
        let nsmap = if d.kind(h.id)? == NodeKind::Element {
            let m: Vec<String> = d
                .nsmap_lxml(h.id)?
                .iter()
                .map(|(p, u)| format!("{}={}", p.as_ref().map_or("", |a| a.as_str()), u.as_str()))
                .collect();
            Some(m.join(" "))
        } else {
            None
        };
        Ok(vec![
            Some(i.to_string()),
            Some(String::from_utf8_lossy(&out).into_owned()),
            self.marker(h.doc, d.parent(h.id)?),
            self.marker(h.doc, d.prev_sibling(h.id)?),
            self.marker(h.doc, d.next_sibling(h.id)?),
            Some(path.join("/")),
            nsmap,
            if d.kind(h.id)? == NodeKind::Element {
                let name = d.name(h.id)?;
                let uri = name.ns().map(|ns| ns.uri().to_owned()).unwrap_or_default();
                Some(format!("{{{uri}}}{}", name.local().as_str()))
            } else {
                None
            },
        ])
    }
}

#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _xml_edit_script<'py>(
    py: Python<'py>,
    data: &[u8],
    ops_json: &str,
) -> PyResult<Bound<'py, PyBytes>> {
    let json = py.import("json")?;
    let ops = json.call_method1("loads", (ops_json,))?;
    let ops = ops.cast::<PyList>()?;
    let doc = Document::parse(data).map_err(|e| PyValueError::new_err(e.to_string()))?;
    let mut st = State {
        docs: vec![doc],
        handles: Vec::new(),
        out: None,
    };
    let mut stack = vec![st.docs[0].root()];
    let mut order = Vec::new();
    while let Some(n) = stack.pop() {
        order.push(n);
        let kids: Vec<NodeId> = st.docs[0]
            .children(n)
            .map_err(|e| PyValueError::new_err(e.to_string()))?
            .collect();
        stack.extend(kids.into_iter().rev());
    }
    for n in order {
        st.add(0, n)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
    }
    let mut log = Vec::new();
    for op in ops.iter() {
        let op: Vec<Bound<'_, PyAny>> = op.extract()?;
        let line = match st.run(&op) {
            Ok(()) => st.out.take().unwrap_or_else(|| "ok".to_owned()),
            Err(Error::NotImplemented(m)) => return Err(PyValueError::new_err(m)),
            Err(e) => err_line(e),
        };
        log.push(line);
        for d in &mut st.docs {
            d.maybe_reclaim();
        }
    }
    let docs: Vec<String> = st
        .docs
        .iter()
        .map(|d| String::from_utf8_lossy(&d.to_bytes()).into_owned())
        .collect();
    let mut handles = Vec::new();
    for (i, h) in st.handles.iter().enumerate() {
        if let Some(h) = h {
            handles.push(
                st.observe(i, h)
                    .map_err(|e| PyValueError::new_err(e.to_string()))?,
            );
        }
    }
    let report = PyList::empty(py);
    report.append(log)?;
    report.append(docs)?;
    report.append(handles)?;
    let text: String = json.call_method1("dumps", (report,))?.extract()?;
    Ok(PyBytes::new(py, text.as_bytes()))
}
