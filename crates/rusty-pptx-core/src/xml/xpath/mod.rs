//! XPath 1.0 with lxml's result contract (`_Element.xpath`): node-sets become lists in
//! document order, attribute and text results are strings that remember where they came
//! from, numbers are floats. Compilation and evaluation port libxml2 2.14, so results,
//! laziness of errors and error messages follow it. Left out, each raising an
//! `XPathEvalError`-compatible error: `$variables` (none can be bound) and extension/EXSLT
//! functions (DIV-021, DIV-022).

mod chvalid;
mod compile;
mod eval;
mod model;
mod num;
mod timsort;

#[cfg(test)]
mod tests;

use std::cell::RefCell;
use std::rc::Rc;

use rustc_hash::FxHashMap;

use crate::error::{Error, Result};
use crate::xml::{Document, NodeId, NsMap, QName};

use compile::Code;
use eval::{Eval, NsBindings, Obj};
use model::{Model, XNode};

#[derive(Clone, Debug, PartialEq)]
pub enum XValue {
    Items(Vec<XItem>),
    Str(String),
    Num(f64),
    Bool(bool),
}

/// One entry of a node-set result. `Str` is lxml's "smart string": the value of a text node
/// (`is_tail` tells `.text` from `.tail`) or of an attribute (`is_attr`, `attr_name`), with
/// `origin` the element `getparent()` returns.
#[derive(Clone, Debug, PartialEq)]
pub enum XItem {
    Node(NodeId),
    Namespace {
        prefix: Option<String>,
        uri: String,
    },
    Str {
        value: String,
        origin: Option<NodeId>,
        is_attr: bool,
        is_tail: bool,
        attr_name: Option<QName>,
    },
}

const EMPTY_PREFIX: &str = "empty namespace prefix is not supported in XPath";
const DEFAULT_NS: &str = "setting default namespace is not supported in XPath";
const PANICKED: &str = "xpath evaluation panicked";
/// Compiled programs longer than this run on a thread with a large stack: libxml2 allows
/// 5,000 nested evaluation frames.
const DEEP_PROGRAM: usize = 256;
const DEEP_STACK: usize = 256 << 20;

/// A `namespaces=` dict as lxml receives it; `None` stands for Python's `None`.
pub type NsPairs<'a> = [(Option<&'a str>, Option<&'a str>)];

/// `_XPathContext.__init__`: each entry in order, the prefix checked before the URI and both
/// before either is encoded.
fn check_namespaces(ns: &NsPairs<'_>) -> Result<()> {
    for (prefix, uri) in ns {
        if prefix.is_none_or(str::is_empty) {
            return Err(Error::Type(EMPTY_PREFIX.into()));
        }
        if uri.is_none_or(str::is_empty) {
            return Err(Error::Type(DEFAULT_NS.into()));
        }
        super::tree::check_str(prefix.unwrap_or(""))?;
        super::tree::check_str(uri.unwrap_or(""))?;
    }
    Ok(())
}

/// The number an attribute value converts to when XPath compares it with a number (`@idx=3`).
pub fn string_to_number(s: &str) -> f64 {
    num::string_to_number(s)
}

/// `ctx.xpath(expr, namespaces=ns)` as lxml evaluates it on an element of `doc`.
pub fn xpath(doc: &Document, ctx: NodeId, expr: &str, ns: &NsMap) -> Result<XValue> {
    let slot = doc.slot_of(ctx)?;
    check_nsmap(ns)?;
    super::tree::check_str(expr)?;
    evaluate(doc, slot, expr, NsBindings::Map(ns))
}

fn check_nsmap(ns: &NsMap) -> Result<()> {
    for (prefix, uri) in ns.iter_ref() {
        let prefix = prefix.as_ref().map_or("", |p| p.as_str());
        if prefix.is_empty() {
            return Err(Error::Type(EMPTY_PREFIX.into()));
        }
        super::tree::check_str(prefix)?;
        super::tree::check_str(uri.uri())?;
    }
    Ok(())
}

/// [`xpath`] with the namespace mapping as Python passes it, including the entries lxml
/// rejects (no prefix, an empty URI). Borrows the caller's pairs without interning dynamic URIs.
pub fn xpath_ns(doc: &Document, ctx: NodeId, expr: &str, ns: &NsPairs<'_>) -> Result<XValue> {
    let slot = doc.slot_of(ctx)?;
    check_namespaces(ns)?;
    super::tree::check_str(expr)?;
    evaluate(doc, slot, expr, NsBindings::Pairs(ns))
}

fn evaluate(doc: &Document, slot: u32, expr: &str, map: NsBindings<'_>) -> Result<XValue> {
    let guarded = || {
        std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| run(doc, slot, expr, map)))
            .unwrap_or_else(|_| Err(Error::Value(PANICKED.into())))
    };
    if expr.len() <= DEEP_PROGRAM {
        return guarded();
    }
    std::thread::scope(|s| {
        std::thread::Builder::new()
            .stack_size(DEEP_STACK)
            .spawn_scoped(s, guarded)
            .map_err(Error::Io)?
            .join()
            .unwrap_or_else(|_| Err(Error::Value(PANICKED.into())))
    })
}

/// Compiled programs by expression text; entries and source text are bounded separately.
#[derive(Default)]
struct Compiled {
    map: FxHashMap<Box<str>, Rc<compile::Comp>>,
    bytes: usize,
}

thread_local! {
    static COMPILED: RefCell<Compiled> = RefCell::default();
}
const COMPILED_MAX: usize = 512;
const COMPILED_MAX_BYTES: usize = 1 << 20;

fn compiled(expr: &str) -> std::result::Result<Rc<compile::Comp>, Code> {
    if let Some(c) = COMPILED.with(|m| m.borrow().map.get(expr).cloned()) {
        return Ok(c);
    }
    let comp = Rc::new(compile::compile(expr)?);
    if expr.len() <= COMPILED_MAX_BYTES {
        COMPILED.with(|m| {
            let c = &mut *m.borrow_mut();
            if c.map.len() >= COMPILED_MAX || c.bytes + expr.len() > COMPILED_MAX_BYTES {
                c.map.clear();
                c.bytes = 0;
            }
            c.map.insert(expr.into(), comp.clone());
            c.bytes += expr.len();
        });
    }
    Ok(comp)
}

#[cfg(test)]
pub(super) fn compiled_cache_size() -> (usize, usize) {
    COMPILED.with(|m| {
        let m = m.borrow();
        (m.map.len(), m.bytes)
    })
}

fn eval_error(code: Code) -> Error {
    Error::XPathEval(code.message().into())
}

fn run(doc: &Document, slot: u32, expr: &str, ns: NsBindings<'_>) -> Result<XValue> {
    let comp = compiled(expr).map_err(eval_error)?;
    let m = Model::new(doc);
    let start = XNode::Node(slot);
    let mut ev = Eval::new(m, &comp, ns, start);
    ev.run();
    if let Some(e) = ev.error {
        return Err(eval_error(e));
    }
    if ev.stack.len() != 1 {
        return Err(eval_error(Code::Stack));
    }
    let m = Model::new(doc);
    Ok(match ev.stack.pop() {
        Some(Obj::Set(set)) => XValue::Items(set.into_iter().filter_map(|x| item(&m, x)).collect()),
        Some(Obj::Bool(b)) => XValue::Bool(b),
        Some(Obj::Num(n)) => XValue::Num(n),
        Some(Obj::Str(s)) => XValue::Str(s),
        None => return Err(eval_error(Code::Stack)),
    })
}

fn item(m: &Model<'_>, x: XNode) -> Option<XItem> {
    Some(match x {
        XNode::Doc(_) => return None,
        XNode::Node(s) => XItem::Node(m.id(s)),
        XNode::Namespace(owner, pos) => {
            let (prefix, uri) = m.namespace_decl(owner, pos)?;
            XItem::Namespace {
                prefix: prefix.map(|p| p.as_str().to_owned()),
                uri: uri.as_str().to_owned(),
            }
        }
        XNode::Text(s, tail) => XItem::Str {
            value: m.text_of(&x).into_owned(),
            origin: Some(m.id(s)),
            is_attr: false,
            is_tail: tail,
            attr_name: None,
        },
        XNode::Attr(s, i) => XItem::Str {
            value: m.text_of(&x).into_owned(),
            origin: Some(m.id(s)),
            is_attr: true,
            is_tail: false,
            attr_name: Some(m.doc.attrs_of(s)[i as usize].name.clone()),
        },
    })
}

impl Document {
    pub fn xpath_ns(&self, ctx: NodeId, expr: &str, ns: &NsPairs<'_>) -> Result<XValue> {
        xpath_ns(self, ctx, expr, ns)
    }

    pub fn xpath(&self, ctx: NodeId, expr: &str, ns: &NsMap) -> Result<XValue> {
        xpath(self, ctx, expr, ns)
    }
}
