//! A port of libxml2 2.14's XPath evaluator (`xmlXPathCompOpEval` and the `First`/`Last`
//! shortcuts that decide which predicates ever run, and so which errors are raised).

use rustc_hash::FxHashSet;

use super::NsPairs;
use super::compile::{Axis, Code, Comp, Kind, MAX_RECURSION_DEPTH, NType, Op, Test};
use super::model::{Model, XNode, XType};
use super::num;
use crate::xml::{Atom, NsMap};

#[derive(Clone, Copy)]
pub(super) enum NsBindings<'c> {
    Map(&'c NsMap),
    Pairs(&'c NsPairs<'c>),
}

impl<'c> NsBindings<'c> {
    fn get(self, prefix: &str) -> Option<&'c str> {
        match self {
            NsBindings::Map(m) => m.get_ref(Some(prefix)).map(|n| n.uri()),
            NsBindings::Pairs(ps) => ps
                .iter()
                .rev()
                .find(|(p, _)| *p == Some(prefix))
                .and_then(|(_, u)| *u),
        }
    }
}

const XML_NS: &str = "http://www.w3.org/XML/1998/namespace";

#[derive(Clone, Debug)]
pub(crate) enum Obj {
    Set(Vec<XNode>),
    Bool(bool),
    Num(f64),
    Str(String),
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Ty {
    Set,
    Bool,
    Num,
    Str,
}

impl Obj {
    fn ty(&self) -> Ty {
        match self {
            Obj::Set(_) => Ty::Set,
            Obj::Bool(_) => Ty::Bool,
            Obj::Num(_) => Ty::Num,
            Obj::Str(_) => Ty::Str,
        }
    }
}

pub(super) struct Eval<'d, 'c> {
    pub m: Model<'d>,
    comp: &'c Comp,
    ns: NsBindings<'c>,
    pub stack: Vec<Obj>,
    pub error: Option<Code>,
    node: XNode,
    doc: u32,
    size: i32,
    pos: i32,
    depth: i32,
    ancestor: Option<XNode>,
    namespace_axis: Option<(u32, Vec<XNode>)>,
}

type Next<'d, 'c> = fn(&mut Eval<'d, 'c>, Option<XNode>) -> Option<XNode>;

impl<'d, 'c> Eval<'d, 'c> {
    pub fn new(m: Model<'d>, comp: &'c Comp, ns: NsBindings<'c>, node: XNode) -> Eval<'d, 'c> {
        let doc = m.vdoc(node);
        Eval {
            m,
            comp,
            ns,
            stack: Vec::new(),
            error: None,
            node,
            doc,
            size: -1,
            pos: -1,
            depth: 0,
            ancestor: None,
            namespace_axis: None,
        }
    }

    fn ok(&self) -> bool {
        self.error.is_none()
    }

    fn err(&mut self, c: Code) {
        if self.error.is_none() {
            self.error = Some(c);
        }
    }

    fn op(&self, i: i32) -> &'c Op {
        &self.comp.steps[i as usize]
    }

    fn top_ty(&self) -> Option<Ty> {
        self.stack.last().map(Obj::ty)
    }

    fn check_type(&mut self, t: Ty) -> bool {
        if self.top_ty() != Some(t) {
            self.err(Code::InvalidType);
            return false;
        }
        true
    }

    fn check_arity(&mut self, nargs: i32, x: i32) -> bool {
        if nargs != x {
            self.err(Code::InvalidArity);
            return false;
        }
        if (self.stack.len() as i32) < x {
            self.err(Code::Stack);
            return false;
        }
        true
    }

    fn ns_lookup(&self, prefix: &str) -> Option<&'c str> {
        if prefix == "xml" {
            return Some(XML_NS);
        }
        self.ns.get(prefix)
    }

    pub fn run(&mut self) {
        let last = self.comp.last;
        self.eval(last);
    }

    // ------------------------------------------------------------------ casts

    fn node_content(&mut self, x: XNode) -> String {
        match self.m.try_content(x, super::model::MAX_CONTENT_BYTES) {
            Ok(s) => s,
            Err(()) => {
                self.err(Code::Memory);
                String::new()
            }
        }
    }

    fn set_to_string(&mut self, set: &mut [XNode]) -> String {
        if set.is_empty() {
            return String::new();
        }
        if set.len() > 1 {
            self.m.sort(set);
        }
        self.node_content(set[0])
    }

    fn obj_string(&mut self, o: Obj) -> String {
        match o {
            Obj::Set(mut s) => self.set_to_string(&mut s),
            Obj::Str(s) => s,
            Obj::Bool(b) => if b { "true" } else { "false" }.into(),
            Obj::Num(n) => num::number_to_string(n),
        }
    }

    fn obj_number(&mut self, o: Obj) -> f64 {
        match o {
            Obj::Set(mut s) => num::string_to_number(&self.set_to_string(&mut s)),
            Obj::Str(s) => num::string_to_number(&s),
            Obj::Bool(b) => b as i32 as f64,
            Obj::Num(n) => n,
        }
    }

    fn to_bool(o: &Obj) -> bool {
        match o {
            Obj::Set(s) => !s.is_empty(),
            Obj::Str(s) => !s.is_empty(),
            Obj::Bool(b) => *b,
            Obj::Num(n) => !(n.is_nan() || *n == 0.0),
        }
    }

    fn cast_to_string(&mut self) {
        if self.top_ty().is_some_and(|t| t != Ty::Str) {
            self.string_fn(1);
        }
    }

    fn cast_to_number(&mut self) {
        if self.top_ty().is_some_and(|t| t != Ty::Num) {
            self.number_fn(1);
        }
    }

    fn cast_to_bool(&mut self) {
        if self.top_ty().is_some_and(|t| t != Ty::Bool) {
            self.boolean_fn(1);
        }
    }

    fn top_num(&mut self) -> Option<&mut f64> {
        match self.stack.last_mut() {
            Some(Obj::Num(n)) => Some(n),
            _ => None,
        }
    }

    // ------------------------------------------------------------------ evaluation

    fn eval(&mut self, i: i32) {
        if !self.ok() {
            return;
        }
        if self.depth >= MAX_RECURSION_DEPTH {
            self.err(Code::RecursionLimit);
            return;
        }
        self.depth += 1;
        let op = self.op(i);
        match op.kind {
            Kind::And | Kind::Or => {
                let is_and = op.kind == Kind::And;
                self.eval(op.ch1);
                if !self.ok() {
                    return;
                }
                self.boolean_fn(1);
                match self.stack.last() {
                    Some(Obj::Bool(b)) if *b != is_and => {}
                    None => {}
                    _ => {
                        let arg2 = self.stack.pop();
                        self.eval(op.ch2);
                        if self.ok() {
                            self.boolean_fn(1);
                            if let (Some(Obj::Bool(top)), Some(Obj::Bool(a2))) =
                                (self.stack.last_mut(), arg2)
                            {
                                if is_and {
                                    *top &= a2;
                                } else {
                                    *top |= a2;
                                }
                            }
                        }
                    }
                }
            }
            Kind::Equal => {
                self.eval(op.ch1);
                if !self.ok() {
                    return;
                }
                self.eval(op.ch2);
                if !self.ok() {
                    return;
                }
                let r = if op.value != 0 {
                    self.equal_values(false)
                } else {
                    self.equal_values(true)
                };
                self.stack.push(Obj::Bool(r));
            }
            Kind::Cmp => {
                self.eval(op.ch1);
                if !self.ok() {
                    return;
                }
                self.eval(op.ch2);
                if !self.ok() {
                    return;
                }
                let r = self.compare_values(op.value != 0, op.value2 != 0);
                self.stack.push(Obj::Bool(r));
            }
            Kind::Plus => {
                self.eval(op.ch1);
                if !self.ok() {
                    return;
                }
                if op.ch2 != -1 {
                    self.eval(op.ch2);
                }
                if !self.ok() {
                    return;
                }
                match op.value {
                    0 => self.arith(|a, b| a - b),
                    1 => self.arith(|a, b| a + b),
                    2 => {
                        self.cast_to_number();
                        if self.check_type(Ty::Num)
                            && let Some(n) = self.top_num()
                        {
                            *n = -*n;
                        }
                    }
                    _ => {
                        self.cast_to_number();
                        if !self.check_type(Ty::Num) {
                            return;
                        }
                    }
                }
            }
            Kind::Mult => {
                self.eval(op.ch1);
                if !self.ok() {
                    return;
                }
                self.eval(op.ch2);
                if !self.ok() {
                    return;
                }
                match op.value {
                    0 => self.arith(|a, b| a * b),
                    1 => self.arith(|a, b| a / b),
                    _ => self.arith(|a, b| if b == 0.0 { f64::NAN } else { a % b }),
                }
            }
            Kind::Union => {
                self.eval(op.ch1);
                if !self.ok() {
                    return;
                }
                self.eval(op.ch2);
                if !self.ok() {
                    return;
                }
                self.union_top();
                if !self.ok() {
                    return;
                }
            }
            Kind::Root => self.stack.push(Obj::Set(vec![XNode::Doc(self.doc)])),
            Kind::Node => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                }
                if !self.ok() {
                    return;
                }
                if op.ch2 != -1 {
                    self.eval(op.ch2);
                }
                if !self.ok() {
                    return;
                }
                self.stack.push(Obj::Set(vec![self.node]));
            }
            Kind::Collect => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                    if !self.ok() {
                        return;
                    }
                    self.collect(op, None, None, false);
                }
            }
            Kind::Value => {
                if let Some(o) = &op.obj {
                    self.stack.push(o.clone());
                }
            }
            Kind::Variable => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                }
                match &op.s5 {
                    None => self.err(Code::UndefVariable),
                    Some(p) => {
                        if self.ns_lookup(p).is_none() {
                            self.err(Code::UndefPrefix);
                        } else {
                            self.err(Code::UndefVariable);
                        }
                    }
                }
                return;
            }
            Kind::Function => {
                let frame = self.stack.len() as i32;
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                    if !self.ok() {
                        self.depth -= 1;
                        return;
                    }
                }
                if (self.stack.len() as i32) < frame + op.value {
                    self.err(Code::InvalidOperand);
                    return;
                }
                if let Some(p) = &op.s5 {
                    if self.ns_lookup(p).is_none() {
                        self.err(Code::UndefPrefix);
                    } else {
                        self.err(Code::UnknownFunc);
                    }
                    return;
                }
                let name = op.s4.as_deref().unwrap_or("");
                if !self.call(name, op.value) {
                    self.err(Code::UnknownFunc);
                    return;
                }
                if self.ok() && self.stack.len() as i32 != frame + 1 {
                    self.err(Code::Stack);
                    return;
                }
            }
            Kind::Arg => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                    if !self.ok() {
                        return;
                    }
                }
                if op.ch2 != -1 {
                    self.eval(op.ch2);
                    if !self.ok() {
                        return;
                    }
                }
            }
            Kind::Predicate | Kind::Filter => {
                if op.ch1 != -1 && op.ch2 != -1 {
                    let c1 = self.op(op.ch1);
                    let c2 = self.op(op.ch2);
                    if matches!(c1.kind, Kind::Sort | Kind::Filter)
                        && c2.kind == Kind::Value
                        && matches!(c2.obj, Some(Obj::Num(v)) if v == 1.0)
                    {
                        let mut first = None;
                        self.eval_first(op.ch1, &mut first);
                        if !self.ok() {
                            return;
                        }
                        if let Some(Obj::Set(s)) = self.stack.last_mut() {
                            s.truncate(1);
                        }
                        self.depth -= 1;
                        return;
                    }
                    if c1.kind == Kind::Sort && c2.kind == Kind::Sort && self.is_last_call(c2.ch1) {
                        let mut last = None;
                        self.eval_last(op.ch1, &mut last);
                        if !self.ok() {
                            return;
                        }
                        if let Some(Obj::Set(s)) = self.stack.last_mut()
                            && s.len() > 1
                        {
                            let l = s[s.len() - 1];
                            s.clear();
                            s.push(l);
                        }
                        self.depth -= 1;
                        return;
                    }
                }
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                }
                if !self.ok() {
                    return;
                }
                if op.ch2 == -1 || self.stack.is_empty() {
                    self.depth -= 1;
                    return;
                }
                if !self.check_type(Ty::Set) {
                    return;
                }
                if let Some(Obj::Set(mut set)) = self.stack.pop() {
                    let n = set.len() as i32;
                    self.filter(&mut set, op.ch2, 1, n);
                    self.stack.push(Obj::Set(set));
                }
            }
            Kind::Sort => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                }
                if !self.ok() {
                    return;
                }
                self.sort_top();
            }
        }
        self.depth -= 1;
    }

    fn is_last_call(&self, f: i32) -> bool {
        if f == -1 {
            return false;
        }
        let o = self.op(f);
        o.kind == Kind::Function
            && o.s5.is_none()
            && o.value == 0
            && o.s4.as_deref() == Some("last")
    }

    fn sort_top(&mut self) {
        if let Some(Obj::Set(s)) = self.stack.last_mut()
            && s.len() > 1
        {
            let m = Model::new(self.m.doc);
            m.sort(s);
        }
    }

    fn union_top(&mut self) {
        let arg2 = self.stack.pop();
        let arg1 = self.stack.pop();
        match (arg1, arg2) {
            (Some(Obj::Set(mut a)), Some(Obj::Set(b))) => {
                merge(&mut a, b);
                self.stack.push(Obj::Set(a));
            }
            _ => self.err(Code::InvalidType),
        }
    }

    fn arith(&mut self, f: impl Fn(f64, f64) -> f64) {
        let Some(arg) = self.stack.pop() else {
            self.err(Code::InvalidOperand);
            return;
        };
        let val = self.obj_number(arg);
        self.cast_to_number();
        if !self.check_type(Ty::Num) {
            return;
        }
        if let Some(n) = self.top_num() {
            *n = f(*n, val);
        }
    }

    fn eval_first(&mut self, i: i32, first: &mut Option<XNode>) {
        if !self.ok() {
            return;
        }
        if self.depth >= MAX_RECURSION_DEPTH {
            self.err(Code::RecursionLimit);
            return;
        }
        self.depth += 1;
        let op = self.op(i);
        match op.kind {
            Kind::Union => {
                self.eval_first(op.ch1, first);
                if !self.ok() {
                    return;
                }
                if let Some(Obj::Set(s)) = self.stack.last_mut()
                    && !s.is_empty()
                {
                    if s.len() > 1 {
                        let m = Model::new(self.m.doc);
                        m.sort(s);
                    }
                    *first = Some(s[0]);
                }
                self.eval_first(op.ch2, first);
                if !self.ok() {
                    return;
                }
                self.union_top();
                if !self.ok() {
                    return;
                }
            }
            Kind::Root => self.stack.push(Obj::Set(vec![XNode::Doc(self.doc)])),
            Kind::Node => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                }
                if !self.ok() {
                    return;
                }
                if op.ch2 != -1 {
                    self.eval(op.ch2);
                }
                if !self.ok() {
                    return;
                }
                self.stack.push(Obj::Set(vec![self.node]));
            }
            Kind::Collect => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                    if !self.ok() {
                        return;
                    }
                    self.collect(op, *first, None, false);
                }
            }
            Kind::Value => {
                if let Some(o) = &op.obj {
                    self.stack.push(o.clone());
                }
            }
            Kind::Sort => {
                if op.ch1 != -1 {
                    self.eval_first(op.ch1, first);
                }
                if !self.ok() {
                    return;
                }
                self.sort_top();
            }
            Kind::Filter => self.filter_first(op, first),
            _ => self.eval(i),
        }
        self.depth -= 1;
    }

    fn eval_last(&mut self, i: i32, last: &mut Option<XNode>) {
        if !self.ok() {
            return;
        }
        if self.depth >= MAX_RECURSION_DEPTH {
            self.err(Code::RecursionLimit);
            return;
        }
        self.depth += 1;
        let op = self.op(i);
        match op.kind {
            Kind::Union => {
                self.eval_last(op.ch1, last);
                if !self.ok() {
                    return;
                }
                if let Some(Obj::Set(s)) = self.stack.last_mut()
                    && !s.is_empty()
                {
                    if s.len() > 1 {
                        let m = Model::new(self.m.doc);
                        m.sort(s);
                    }
                    *last = Some(s[s.len() - 1]);
                }
                self.eval_last(op.ch2, last);
                if !self.ok() {
                    return;
                }
                self.union_top();
                if !self.ok() {
                    return;
                }
            }
            Kind::Root => self.stack.push(Obj::Set(vec![XNode::Doc(self.doc)])),
            Kind::Node => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                }
                if !self.ok() {
                    return;
                }
                if op.ch2 != -1 {
                    self.eval(op.ch2);
                }
                if !self.ok() {
                    return;
                }
                self.stack.push(Obj::Set(vec![self.node]));
            }
            Kind::Collect => {
                if op.ch1 != -1 {
                    self.eval(op.ch1);
                    if !self.ok() {
                        return;
                    }
                    self.collect(op, None, *last, false);
                }
            }
            Kind::Value => {
                if let Some(o) = &op.obj {
                    self.stack.push(o.clone());
                }
            }
            Kind::Sort => {
                if op.ch1 != -1 {
                    self.eval_last(op.ch1, last);
                }
                if !self.ok() {
                    return;
                }
                self.sort_top();
            }
            _ => self.eval(i),
        }
        self.depth -= 1;
    }

    fn filter_first(&mut self, op: &'c Op, first: &mut Option<XNode>) {
        if !self.ok() {
            return;
        }
        if op.ch1 != -1 && op.ch2 != -1 {
            let c1 = self.op(op.ch1);
            let c2 = self.op(op.ch2);
            if c1.kind == Kind::Sort && c2.kind == Kind::Sort && self.is_last_call(c2.ch1) {
                let mut last = None;
                self.eval_last(op.ch1, &mut last);
                if !self.ok() {
                    return;
                }
                if let Some(Obj::Set(s)) = self.stack.last_mut()
                    && s.len() > 1
                {
                    let l = s[s.len() - 1];
                    s.clear();
                    s.push(l);
                    *first = Some(l);
                }
                return;
            }
        }
        if op.ch1 != -1 {
            self.eval(op.ch1);
        }
        if !self.ok() || op.ch2 == -1 || self.stack.is_empty() {
            return;
        }
        if !self.check_type(Ty::Set) {
            return;
        }
        if let Some(Obj::Set(mut set)) = self.stack.pop() {
            self.filter(&mut set, op.ch2, 1, 1);
            if let Some(f) = set.first().cloned() {
                *first = Some(f);
            }
            self.stack.push(Obj::Set(set));
        }
    }

    /// `xmlXPathCompOpEvalToBoolean`; -1 on error.
    fn eval_to_bool(&mut self, mut i: i32, is_predicate: bool) -> i32 {
        let res = loop {
            let op = self.op(i);
            match op.kind {
                Kind::Value => {
                    let o = op.obj.as_ref().expect("value op");
                    return self.predicate_result(o, is_predicate) as i32;
                }
                Kind::Sort => {
                    if op.ch1 == -1 {
                        return 0;
                    }
                    i = op.ch1;
                }
                Kind::Collect => {
                    if op.ch1 == -1 {
                        return 0;
                    }
                    self.eval(op.ch1);
                    if !self.ok() {
                        return -1;
                    }
                    self.collect(op, None, None, true);
                    if !self.ok() {
                        return -1;
                    }
                    match self.stack.pop() {
                        Some(o) => break o,
                        None => return -1,
                    }
                }
                _ => {
                    self.eval(i);
                    if !self.ok() {
                        return -1;
                    }
                    match self.stack.pop() {
                        Some(o) => break o,
                        None => return -1,
                    }
                }
            }
        };
        if let Obj::Bool(b) = res {
            return b as i32;
        }
        self.predicate_result(&res, is_predicate) as i32
    }

    fn predicate_result(&self, o: &Obj, is_predicate: bool) -> bool {
        match (o, is_predicate) {
            (Obj::Num(n), true) => *n == self.pos as f64,
            _ => Self::to_bool(o),
        }
    }

    /// `xmlXPathNodeSetFilter`.
    fn filter(&mut self, set: &mut Vec<XNode>, filter_op: i32, min_pos: i32, max_pos: i32) {
        if set.is_empty() {
            return;
        }
        if (set.len() as i32) < min_pos {
            set.clear();
            return;
        }
        let (old_node, old_size, old_pos) = (self.node, self.size, self.pos);
        self.size = set.len() as i32;
        let mut kept = Vec::new();
        let mut pos = 1;
        for (i, node) in set.iter().cloned().enumerate() {
            self.node = node;
            self.pos = i as i32 + 1;
            let res = self.eval_to_bool(filter_op, true);
            if !self.ok() {
                break;
            }
            if res < 0 {
                self.err(Code::Expr);
                break;
            }
            if res != 0 && pos >= min_pos && pos <= max_pos {
                kept.push(node);
            }
            if res != 0 {
                if pos == max_pos {
                    break;
                }
                pos += 1;
            }
        }
        *set = kept;
        self.node = old_node;
        self.size = old_size;
        self.pos = old_pos;
    }

    /// `xmlXPathCompOpEvalPredicate`.
    fn eval_predicate(&mut self, op: &'c Op, set: &mut Vec<XNode>, min_pos: i32, max_pos: i32) {
        if op.ch1 != -1 {
            let inner = self.op(op.ch1);
            if inner.kind != Kind::Predicate {
                self.err(Code::InvalidOperand);
                return;
            }
            if self.depth >= MAX_RECURSION_DEPTH {
                self.err(Code::RecursionLimit);
                return;
            }
            self.depth += 1;
            let n = set.len() as i32;
            self.eval_predicate(inner, set, 1, n);
            self.depth -= 1;
            if !self.ok() {
                return;
            }
        }
        if op.ch2 != -1 {
            self.filter(set, op.ch2, min_pos, max_pos);
        }
    }

    fn positional(&self, op: &Op) -> Option<i32> {
        if !matches!(op.kind, Kind::Predicate | Kind::Filter) || op.ch2 == -1 {
            return None;
        }
        let e = self.op(op.ch2);
        if e.kind != Kind::Value {
            return None;
        }
        if let Some(Obj::Num(f)) = e.obj
            && f > i32::MIN as f64
            && f < i32::MAX as f64
        {
            let p = f as i32;
            if f == p as f64 {
                return Some(p);
            }
        }
        None
    }

    fn uri_match(&self, uri: Option<&str>, ns: Option<crate::xml::Ns>) -> bool {
        matches!((uri, ns), (Some(u), Some(n)) if n.uri() == u)
    }

    /// `xmlXPathNodeCollectAndTest`.
    fn collect(
        &mut self,
        op: &'c Op,
        mut first: Option<XNode>,
        mut last: Option<XNode>,
        to_bool: bool,
    ) {
        if !self.check_type(Ty::Set) {
            return;
        }
        let Some(Obj::Set(context_seq)) = self.stack.pop() else {
            return;
        };
        let prefix = op.s4.as_deref();
        let name = op.s5.as_deref();
        let mut uri = None;
        if let Some(p) = prefix {
            match self.ns_lookup(p) {
                Some(u) => uri = Some(u),
                None => {
                    self.err(Code::UndefPrefix);
                    return;
                }
            }
        }
        let axis = op.axis;
        let (test, ntype) = (op.test, op.ntype);
        let next: Next<'d, 'c> = match axis {
            Axis::Ancestor => {
                first = None;
                Eval::next_ancestor
            }
            Axis::AncestorOrSelf => {
                first = None;
                Eval::next_ancestor_or_self
            }
            Axis::Attribute => {
                first = None;
                last = None;
                Eval::next_attribute
            }
            Axis::Child => {
                last = None;
                if matches!(test, Test::Name | Test::All) && ntype == NType::Node {
                    Eval::next_child_element
                } else {
                    Eval::next_child
                }
            }
            Axis::Descendant => {
                last = None;
                Eval::next_descendant
            }
            Axis::DescendantOrSelf => {
                last = None;
                Eval::next_descendant_or_self
            }
            Axis::Following => {
                last = None;
                Eval::next_following
            }
            Axis::FollowingSibling => {
                last = None;
                Eval::next_following_sibling
            }
            Axis::Namespace => {
                first = None;
                last = None;
                Eval::next_namespace
            }
            Axis::Parent => {
                first = None;
                Eval::next_parent
            }
            Axis::Preceding => {
                first = None;
                Eval::next_preceding
            }
            Axis::PrecedingSibling => {
                first = None;
                Eval::next_preceding_sibling
            }
            Axis::SelfNode => {
                first = None;
                last = None;
                Eval::next_self
            }
        };
        if context_seq.is_empty() {
            self.stack.push(Obj::Set(context_seq));
            return;
        }
        let mut max_pos = 0;
        let mut pred_op: Option<&'c Op> = None;
        let mut has_predicate_range = false;
        let mut has_axis_range = false;
        if op.ch2 != -1 {
            let p = self.op(op.ch2);
            pred_op = Some(p);
            if let Some(mp) = self.positional(p) {
                max_pos = mp;
                if p.ch1 != -1 {
                    pred_op = Some(self.op(p.ch1));
                    has_predicate_range = true;
                } else {
                    pred_op = None;
                    has_axis_range = true;
                }
            }
        }
        let break_on_first_hit = to_bool && pred_op.is_none();
        let old_node = self.node;
        let mut out: Vec<XNode> = Vec::new();
        let mut out_set: Option<FxHashSet<XNode>> = None;
        let mut total: u64 = 0;
        let mut ctx_idx = 0;
        // `Some(None)`: a name no document holds, which nothing matches.
        let named_descendants = (axis == Axis::Descendant
            && test == Test::Name
            && first.is_none()
            && last.is_none()
            && !has_axis_range)
            .then(|| Self::resolve_name(prefix, uri, name.unwrap_or("")));
        while ctx_idx < context_seq.len() && self.ok() {
            self.node = context_seq[ctx_idx];
            ctx_idx += 1;
            let mut seq: Vec<XNode> = Vec::new();
            let mut pos = 0;
            let mut cur = None;
            let mut range_end = false;
            let mut first_hit = false;
            if let Some(wanted) = &named_descendants {
                if let Some((local, ns)) = wanted {
                    self.descendants_named(self.node, local, ns, break_on_first_hit, &mut seq);
                }
                first_hit = break_on_first_hit && !seq.is_empty();
            }
            while named_descendants.is_none() {
                cur = next(self, cur.take());
                let Some(c) = cur.as_ref() else { break };
                if let Some(f) = first.as_ref() {
                    if f == c {
                        break;
                    }
                    if total.is_multiple_of(256) && self.m.cmp(*f, *c) >= 0 {
                        break;
                    }
                }
                if let Some(l) = last.as_ref() {
                    if l == c {
                        break;
                    }
                    if total.is_multiple_of(256) && self.m.cmp(*c, *l) >= 0 {
                        break;
                    }
                }
                total += 1;
                if self.node_test(*c, axis, test, ntype, prefix, uri, name) {
                    if has_axis_range {
                        pos += 1;
                        if pos == max_pos {
                            seq.push(*c);
                            range_end = true;
                            break;
                        }
                    } else {
                        seq.push(*c);
                        if break_on_first_hit {
                            first_hit = true;
                            break;
                        }
                    }
                }
                if !self.ok() {
                    break;
                }
            }
            if range_end || first_hit {
                merge_into(&mut out, &mut out_set, seq);
                if first_hit || to_bool {
                    break;
                }
                continue;
            }
            if !self.ok() {
                break;
            }
            if let Some(p) = pred_op
                && !seq.is_empty()
            {
                if has_predicate_range {
                    self.eval_predicate(p, &mut seq, max_pos, max_pos);
                } else {
                    let n = seq.len() as i32;
                    self.eval_predicate(p, &mut seq, 1, n);
                }
                if !self.ok() {
                    break;
                }
            }
            if !seq.is_empty() {
                merge_into(&mut out, &mut out_set, seq);
                if to_bool {
                    break;
                }
            }
        }
        self.node = old_node;
        self.stack.push(Obj::Set(out));
    }

    /// The atoms an element test names (the local name, the namespace when it has a prefix), or
    /// `None` when one is no vocabulary name and no document holds it.
    fn resolve_name(
        prefix: Option<&str>,
        uri: Option<&str>,
        name: &str,
    ) -> Option<(Atom, Option<Atom>)> {
        let local = Atom::lookup(name)?;
        let ns = match (prefix, uri) {
            (None, _) => None,
            (Some(_), Some(uri)) => Some(Atom::lookup(uri)?),
            (Some(_), None) => return None,
        };
        Some((local, ns))
    }

    /// `descendant::name` of `ctx` into `seq`, one walk of the node links: a text node never has a
    /// name, so the walk neither makes nor tests one, and a name no document holds finds nothing.
    fn descendants_named(
        &self,
        ctx: XNode,
        local: &Atom,
        ns: &Option<Atom>,
        first_only: bool,
        seq: &mut Vec<XNode>,
    ) {
        use crate::xml::{NIL, NodeKind};
        let (start, stop) = match ctx {
            XNode::Doc(v) => match self.m.doc_children(v) {
                Some(XNode::Node(head)) => (head, None),
                _ => return,
            },
            XNode::Node(s) => {
                let n = self.m.nd(s);
                if n.kind != NodeKind::Element || n.first == NIL {
                    return;
                }
                (n.first, Some(s))
            }
            _ => return,
        };
        let mut cur = start;
        loop {
            let n = self.m.nd(cur);
            if n.kind == NodeKind::Element
                && n.name.local_ref() == local
                && match (ns, n.name.ns_ref()) {
                    (None, None) => true,
                    (Some(want), Some(have)) => have.atom_ref() == want,
                    _ => false,
                }
            {
                seq.push(XNode::Node(cur));
                if first_only {
                    return;
                }
            }
            if n.kind == NodeKind::Element && n.first != NIL {
                cur = n.first;
                continue;
            }
            loop {
                let n = self.m.nd(cur);
                if n.next != NIL {
                    cur = n.next;
                    break;
                }
                if n.parent == NIL || Some(n.parent) == stop {
                    return;
                }
                cur = n.parent;
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn node_test(
        &self,
        c: XNode,
        axis: Axis,
        test: Test,
        ntype: NType,
        prefix: Option<&str>,
        uri: Option<&str>,
        name: Option<&str>,
    ) -> bool {
        let k = self.m.kind(c);
        match test {
            Test::None => false,
            Test::Type => match ntype {
                NType::Node => k != XType::EntityRef,
                NType::Comment => k == XType::Comment,
                NType::Text => k == XType::Text,
                NType::Pi => k == XType::Pi,
            },
            Test::Pi => {
                k == XType::Pi
                    && match (name, c) {
                        (None, _) => true,
                        (Some(n), XNode::Node(s)) => self.m.nd(s).name.local().as_str() == n,
                        _ => false,
                    }
            }
            Test::All => {
                if axis == Axis::Namespace {
                    k == XType::Namespace
                } else if axis == Axis::Attribute {
                    if let XNode::Attr(s, i) = c {
                        prefix.is_none()
                            || self.uri_match(uri, self.m.doc.attrs_of(s)[i as usize].name.ns())
                    } else {
                        false
                    }
                } else if k == XType::Element {
                    let XNode::Node(s) = c else { return false };
                    prefix.is_none() || self.uri_match(uri, self.m.nd(s).name.ns())
                } else {
                    false
                }
            }
            Test::Name => {
                let name = name.unwrap_or("");
                if axis == Axis::Namespace {
                    // libxml2 compares the local name with the prefix of the namespace node and
                    // reads no prefix from the test (`namespace::xml:xml` finds `xml`).
                    matches!(c, XNode::Namespace(owner, pos)
                        if self.m.namespace_decl(owner, pos)
                            .is_some_and(|(p, _)| p.is_some_and(|p| p.as_str() == name)))
                } else if axis == Axis::Attribute {
                    let XNode::Attr(s, i) = c else { return false };
                    let a = &self.m.doc.attrs_of(s)[i as usize];
                    if a.name.local().as_str() != name {
                        return false;
                    }
                    match prefix {
                        None => a.name.ns().is_none() || a.prefix.is_none(),
                        Some(_) => self.uri_match(uri, a.name.ns()),
                    }
                } else {
                    if k != XType::Element {
                        return false;
                    }
                    let XNode::Node(s) = c else { return false };
                    let n = self.m.nd(s);
                    if n.name.local().as_str() != name {
                        return false;
                    }
                    match prefix {
                        None => n.name.ns().is_none(),
                        Some(_) => self.uri_match(uri, n.name.ns()),
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------ axes

    fn next_self(&mut self, cur: Option<XNode>) -> Option<XNode> {
        if cur.is_none() { Some(self.node) } else { None }
    }

    fn next_child(&mut self, cur: Option<XNode>) -> Option<XNode> {
        match cur {
            None => match self.m.kind(self.node) {
                XType::Attribute | XType::Namespace => None,
                _ => self.m.first_child(self.node),
            },
            Some(XNode::Doc(_)) => None,
            Some(c) => self.m.next(c),
        }
    }

    fn next_child_element(&mut self, cur: Option<XNode>) -> Option<XNode> {
        match cur {
            None => match self.m.kind(self.node) {
                XType::Element | XType::EntityRef => {
                    let mut c = self.m.first_child(self.node);
                    while let Some(x) = c {
                        if self.m.is_element(x) {
                            return Some(x);
                        }
                        c = self.m.next(x);
                    }
                    None
                }
                XType::Document => self.m.doc_root_element(self.m.vdoc(self.node)),
                _ => None,
            },
            Some(c) => {
                if matches!(self.m.kind(c), XType::Document | XType::Attribute) {
                    return None;
                }
                let mut n = self.m.next(c);
                while let Some(x) = n {
                    if self.m.is_element(x) {
                        return Some(x);
                    }
                    n = self.m.next(x);
                }
                None
            }
        }
    }

    fn next_descendant(&mut self, cur: Option<XNode>) -> Option<XNode> {
        let ctx = self.node;
        let Some(mut c) = cur else {
            if matches!(self.m.kind(ctx), XType::Attribute | XType::Namespace) {
                return None;
            }
            return self.m.first_child(ctx);
        };
        if let Some(ch) = self.m.first_child(c) {
            return Some(ch);
        }
        if c == ctx {
            return None;
        }
        if let Some(n) = self.m.next(c) {
            return Some(n);
        }
        loop {
            c = self.m.parent(c)?;
            if c == ctx {
                return None;
            }
            if let Some(n) = self.m.next(c) {
                return Some(n);
            }
        }
    }

    fn next_descendant_or_self(&mut self, cur: Option<XNode>) -> Option<XNode> {
        if cur.is_none() {
            return Some(self.node);
        }
        if matches!(self.m.kind(self.node), XType::Attribute | XType::Namespace) {
            return None;
        }
        self.next_descendant(cur)
    }

    fn parent_of_context(&self, x: XNode) -> Option<XNode> {
        match self.m.kind(x) {
            XType::Document => None,
            XType::Attribute | XType::Namespace => self.m.parent(x),
            _ => Some(self.m.parent(x).unwrap_or(XNode::Doc(self.doc))),
        }
    }

    fn next_parent(&mut self, cur: Option<XNode>) -> Option<XNode> {
        if cur.is_none() {
            self.parent_of_context(self.node)
        } else {
            None
        }
    }

    fn next_ancestor(&mut self, cur: Option<XNode>) -> Option<XNode> {
        let Some(c) = cur else {
            return self.parent_of_context(self.node);
        };
        if Some(c) == self.m.doc_children(self.doc) {
            return Some(XNode::Doc(self.doc));
        }
        if c == XNode::Doc(self.doc) {
            return None;
        }
        match self.m.kind(c) {
            XType::Document => None,
            _ => self.m.parent(c),
        }
    }

    fn next_ancestor_or_self(&mut self, cur: Option<XNode>) -> Option<XNode> {
        if cur.is_none() {
            return Some(self.node);
        }
        self.next_ancestor(cur)
    }

    fn next_following_sibling(&mut self, cur: Option<XNode>) -> Option<XNode> {
        if matches!(self.m.kind(self.node), XType::Attribute | XType::Namespace) {
            return None;
        }
        match cur {
            Some(XNode::Doc(v)) if v == self.doc => None,
            None => self.m.next(self.node),
            Some(c) => self.m.next(c),
        }
    }

    fn next_preceding_sibling(&mut self, cur: Option<XNode>) -> Option<XNode> {
        if matches!(self.m.kind(self.node), XType::Attribute | XType::Namespace) {
            return None;
        }
        match cur {
            Some(XNode::Doc(v)) if v == self.doc => None,
            None => self.m.prev(self.node),
            Some(c) => self.m.prev(c),
        }
    }

    fn next_following(&mut self, cur: Option<XNode>) -> Option<XNode> {
        if let Some(c) = cur.as_ref()
            && self.m.kind(*c) != XType::Attribute
            && let Some(ch) = self.m.first_child(*c)
        {
            return Some(ch);
        }
        let mut c = match cur {
            Some(c) => c,
            None => match self.node {
                XNode::Attr(s, _) | XNode::Namespace(s, ..) => XNode::Node(s),
                n => n,
            },
        };
        if let Some(n) = self.m.next(c) {
            return Some(n);
        }
        loop {
            c = self.m.parent(c)?;
            if c == XNode::Doc(self.doc) {
                return None;
            }
            if let Some(n) = self.m.next(c) {
                return Some(n);
            }
        }
    }

    fn next_preceding(&mut self, cur: Option<XNode>) -> Option<XNode> {
        let mut c = match cur {
            Some(c) => c,
            None => {
                let c = match self.node {
                    XNode::Attr(s, _) | XNode::Namespace(s, ..) => XNode::Node(s),
                    n => n,
                };
                self.ancestor = self.m.parent(c);
                c
            }
        };
        let doc_first = self.m.doc_children(self.doc);
        while self.m.prev(c).is_none() {
            c = self.m.parent(c)?;
            if Some(c) == doc_first {
                return None;
            }
            if Some(c) != self.ancestor {
                return Some(c);
            }
            self.ancestor = self.m.parent(c);
        }
        c = self.m.prev(c)?;
        while let Some(l) = self.m.last_child(c) {
            c = l;
        }
        Some(c)
    }

    fn next_namespace(&mut self, cur: Option<XNode>) -> Option<XNode> {
        let XNode::Node(owner) = self.node else {
            return None;
        };
        if !self.m.is_element(self.node) {
            return None;
        }
        if cur.is_none() {
            let nodes = (0..self.m.namespace_list(owner).len())
                .map(|i| XNode::Namespace(owner, i as u32))
                .collect();
            self.namespace_axis = Some((owner, nodes));
        }
        let next = match cur {
            None => 0,
            Some(XNode::Namespace(_, i)) => i as usize + 1,
            _ => return None,
        };
        let (cached_owner, nodes) = self.namespace_axis.as_ref()?;
        (*cached_owner == owner)
            .then(|| nodes.get(next).cloned())
            .flatten()
    }

    fn next_attribute(&mut self, cur: Option<XNode>) -> Option<XNode> {
        if !self.m.is_element(self.node) {
            return None;
        }
        match cur {
            None => self.m.first_attr(self.node),
            Some(c) => self.m.next(c),
        }
    }

    // ------------------------------------------------------------------ comparisons

    fn node_number(&mut self, x: XNode) -> f64 {
        let s = self.node_content(x);
        num::string_to_number(&s)
    }

    /// `xmlXPathEqualValues` (`neq` false) and `xmlXPathNotEqualValues` (`neq` true).
    fn equal_values(&mut self, neq: bool) -> bool {
        let (Some(a2), Some(a1)) = (self.stack.pop(), self.stack.pop()) else {
            self.err(Code::InvalidOperand);
            return false;
        };
        let (a1, a2) = if a1.ty() != Ty::Set && a2.ty() == Ty::Set {
            (a2, a1)
        } else {
            (a1, a2)
        };
        if let Obj::Set(s1) = &a1 {
            return match &a2 {
                Obj::Set(s2) => self.equal_node_sets(s1, s2, neq),
                Obj::Bool(b) => (!s1.is_empty() == *b) != neq,
                Obj::Num(f) => self.equal_node_set_float(s1, *f, neq),
                Obj::Str(s) => self.equal_node_set_string(s1, s, neq),
            };
        }
        let r = self.equal_common(a1, a2);
        r != neq
    }

    fn equal_common(&mut self, a1: Obj, a2: Obj) -> bool {
        match (a1, a2) {
            (Obj::Bool(a), Obj::Bool(b)) => a == b,
            (Obj::Bool(a), Obj::Num(n)) | (Obj::Num(n), Obj::Bool(a)) => {
                a == !(n.is_nan() || n == 0.0)
            }
            (Obj::Bool(a), Obj::Str(s)) | (Obj::Str(s), Obj::Bool(a)) => a == !s.is_empty(),
            (Obj::Num(a), Obj::Num(b)) => a == b,
            (Obj::Num(a), Obj::Str(s)) | (Obj::Str(s), Obj::Num(a)) => {
                a == num::string_to_number(&s)
            }
            (Obj::Str(a), Obj::Str(b)) => a == b,
            _ => false,
        }
    }

    fn equal_node_set_string(&mut self, set: &[XNode], s: &str, neq: bool) -> bool {
        let hash = hash2(s.as_bytes());
        for n in set.iter().cloned() {
            if self.m.val_hash(n) == hash {
                let c = self.node_content(n);
                if self.error.is_some() {
                    return false;
                }
                if c == s {
                    if neq {
                        continue;
                    }
                    return true;
                } else if neq {
                    return true;
                }
            } else if neq {
                return true;
            }
        }
        false
    }

    fn equal_node_set_float(&mut self, set: &[XNode], f: f64, neq: bool) -> bool {
        let mut ret = false;
        for n in set.iter().cloned() {
            let v = self.node_number(n);
            if self.error.is_some() {
                return false;
            }
            if !v.is_nan() {
                if (!neq && v == f) || (neq && v != f) {
                    return true;
                }
            } else if neq {
                ret = true;
            }
        }
        ret
    }

    fn equal_node_sets(&mut self, s1: &[XNode], s2: &[XNode], neq: bool) -> bool {
        if s1.is_empty() || s2.is_empty() {
            return false;
        }
        if !neq {
            let set: FxHashSet<XNode> = s1.iter().cloned().collect();
            if s2.iter().any(|n| set.contains(n)) {
                return true;
            }
        }
        let h2: Vec<u32> = s2.iter().map(|n| self.m.val_hash(*n)).collect();
        let mut v2: Vec<Option<String>> = vec![None; s2.len()];
        for n1 in s1.iter() {
            let h1 = self.m.val_hash(*n1);
            let mut v1: Option<String> = None;
            for (j, n2) in s2.iter().cloned().enumerate() {
                if h1 != h2[j] {
                    if neq {
                        return true;
                    }
                } else {
                    if v1.is_none() {
                        v1 = Some(self.node_content(*n1));
                        if self.error.is_some() {
                            return false;
                        }
                    }
                    if v2[j].is_none() {
                        v2[j] = Some(self.node_content(n2));
                        if self.error.is_some() {
                            return false;
                        }
                    }
                    if (v1.as_deref() == v2[j].as_deref()) != neq {
                        return true;
                    }
                }
            }
        }
        false
    }

    /// `xmlXPathCompareValues`.
    fn compare_values(&mut self, inf: bool, strict: bool) -> bool {
        let (Some(a2), Some(a1)) = (self.stack.pop(), self.stack.pop()) else {
            self.err(Code::InvalidOperand);
            return false;
        };
        match (&a1, &a2) {
            (Obj::Set(s1), Obj::Set(s2)) => return self.compare_node_sets(inf, strict, s1, s2),
            (Obj::Set(s1), _) => return self.compare_node_set_value(inf, strict, s1, a2),
            (_, Obj::Set(s2)) => return self.compare_node_set_value(!inf, strict, s2, a1),
            _ => {}
        }
        let x = self.obj_number(a1);
        let y = self.obj_number(a2);
        cmp_num(x, y, inf, strict)
    }

    fn compare_node_set_value(&mut self, inf: bool, strict: bool, set: &[XNode], val: Obj) -> bool {
        match val {
            Obj::Num(f) => set
                .iter()
                .any(|n| cmp_num(self.node_number(*n), f, inf, strict)),
            Obj::Str(s) => {
                let f = num::string_to_number(&s);
                set.iter()
                    .any(|n| cmp_num(self.node_number(*n), f, inf, strict))
            }
            Obj::Bool(b) => cmp_num(!set.is_empty() as i32 as f64, b as i32 as f64, inf, strict),
            Obj::Set(_) => false,
        }
    }

    fn compare_node_sets(&mut self, inf: bool, strict: bool, s1: &[XNode], s2: &[XNode]) -> bool {
        if s1.is_empty() || s2.is_empty() {
            return false;
        }
        let mut v2 = Vec::with_capacity(s2.len());
        for n in s2.iter().cloned() {
            v2.push(self.node_number(n));
            if self.error.is_some() {
                return false;
            }
        }
        for n in s1.iter().cloned() {
            let v1 = self.node_number(n);
            if self.error.is_some() {
                return false;
            }
            if v1.is_nan() {
                continue;
            }
            if v2
                .iter()
                .any(|&b| !b.is_nan() && cmp_num(v1, b, inf, strict))
            {
                return true;
            }
        }
        false
    }

    // ------------------------------------------------------------------ functions

    fn call(&mut self, name: &str, n: i32) -> bool {
        match name {
            "boolean" => self.boolean_fn(n),
            "ceiling" => self.round_fn(n, f64::ceil),
            "count" => {
                if self.check_arity(n, 1)
                    && self.check_type(Ty::Set)
                    && let Some(Obj::Set(s)) = self.stack.pop()
                {
                    self.stack.push(Obj::Num(s.len() as f64));
                }
            }
            "concat" => self.concat_fn(n),
            "contains" => self.str2_fn(n, |h, k| h.contains(k)),
            "id" => self.id_fn(n),
            "false" => {
                if self.check_arity(n, 0) {
                    self.stack.push(Obj::Bool(false));
                }
            }
            "floor" => self.round_fn(n, f64::floor),
            "last" => {
                if self.check_arity(n, 0) {
                    if self.size >= 0 {
                        self.stack.push(Obj::Num(self.size as f64));
                    } else {
                        self.err(Code::InvalidCtxtSize);
                    }
                }
            }
            "lang" => self.lang_fn(n),
            "local-name" => self.name_fn(n, 0),
            "not" => {
                if self.check_arity(n, 1) {
                    self.cast_to_bool();
                    if self.check_type(Ty::Bool)
                        && let Some(Obj::Bool(b)) = self.stack.last_mut()
                    {
                        *b = !*b;
                    }
                }
            }
            "name" => self.name_fn(n, 2),
            "namespace-uri" => self.name_fn(n, 1),
            "normalize-space" => self.normalize_fn(n),
            "number" => self.number_fn(n),
            "position" => {
                if self.check_arity(n, 0) {
                    if self.pos >= 0 {
                        self.stack.push(Obj::Num(self.pos as f64));
                    } else {
                        self.err(Code::InvalidCtxtPosition);
                    }
                }
            }
            "round" => self.round_fn(n, |f| {
                if (-0.5..0.5).contains(&f) {
                    f * 0.0
                } else {
                    let r = f.floor();
                    if f - r >= 0.5 { r + 1.0 } else { r }
                }
            }),
            "string" => self.string_fn(n),
            "string-length" => self.string_length_fn(n),
            "starts-with" => self.str2_fn(n, |h, k| h.as_bytes().starts_with(k.as_bytes())),
            "substring" => self.substring_fn(n),
            "substring-before" => self.substr_ba(n, true),
            "substring-after" => self.substr_ba(n, false),
            "sum" => {
                if self.check_arity(n, 1)
                    && self.check_type(Ty::Set)
                    && let Some(Obj::Set(s)) = self.stack.pop()
                {
                    let mut res = 0.0;
                    for x in s.iter().cloned() {
                        res += self.node_number(x);
                    }
                    self.stack.push(Obj::Num(res));
                }
            }
            "true" => {
                if self.check_arity(n, 0) {
                    self.stack.push(Obj::Bool(true));
                }
            }
            "translate" => self.translate_fn(n),
            _ => return false,
        }
        true
    }

    fn boolean_fn(&mut self, n: i32) {
        if !self.check_arity(n, 1) {
            return;
        }
        let Some(cur) = self.stack.pop() else {
            self.err(Code::InvalidOperand);
            return;
        };
        let b = match cur {
            Obj::Bool(b) => b,
            o => Self::to_bool(&o),
        };
        self.stack.push(Obj::Bool(b));
    }

    fn string_fn(&mut self, n: i32) {
        if n == 0 {
            let s = self.node_content(self.node);
            self.stack.push(Obj::Str(s));
            return;
        }
        if !self.check_arity(n, 1) {
            return;
        }
        let Some(cur) = self.stack.pop() else {
            self.err(Code::InvalidOperand);
            return;
        };
        let s = self.obj_string(cur);
        self.stack.push(Obj::Str(s));
    }

    fn number_fn(&mut self, n: i32) {
        if n == 0 {
            let v = self.node_number(self.node);
            self.stack.push(Obj::Num(v));
            return;
        }
        if !self.check_arity(n, 1) {
            return;
        }
        let Some(cur) = self.stack.pop() else { return };
        let v = self.obj_number(cur);
        self.stack.push(Obj::Num(v));
    }

    fn pop_str(&mut self) -> Option<String> {
        match self.stack.pop() {
            Some(Obj::Str(s)) => Some(s),
            _ => None,
        }
    }

    fn string_length_fn(&mut self, n: i32) {
        if n == 0 {
            let c = self.node_content(self.node).chars().count();
            self.stack.push(Obj::Num(c as f64));
            return;
        }
        if !self.check_arity(n, 1) {
            return;
        }
        self.cast_to_string();
        if !self.check_type(Ty::Str) {
            return;
        }
        let s = self.pop_str().unwrap_or_default();
        self.stack.push(Obj::Num(s.chars().count() as f64));
    }

    fn concat_fn(&mut self, mut n: i32) {
        if n < 2 && !self.check_arity(n, 2) {
            return;
        }
        self.cast_to_string();
        let Some(mut cur) = self.pop_str() else {
            return;
        };
        n -= 1;
        while n > 0 {
            self.cast_to_string();
            let Some(mut s) = self.pop_str() else {
                self.err(Code::InvalidType);
                return;
            };
            s.push_str(&cur);
            cur = s;
            n -= 1;
        }
        self.stack.push(Obj::Str(cur));
    }

    fn str2_fn(&mut self, n: i32, f: impl Fn(&str, &str) -> bool) {
        if !self.check_arity(n, 2) {
            return;
        }
        self.cast_to_string();
        if !self.check_type(Ty::Str) {
            return;
        }
        let needle = self.pop_str().unwrap_or_default();
        self.cast_to_string();
        let Some(hay) = self.pop_str() else {
            self.err(Code::InvalidType);
            return;
        };
        self.stack.push(Obj::Bool(f(&hay, &needle)));
    }

    fn substr_ba(&mut self, n: i32, before: bool) {
        if !self.check_arity(n, 2) {
            return;
        }
        self.cast_to_string();
        let find = self.pop_str();
        self.cast_to_string();
        let s = self.pop_str();
        if !self.ok() {
            return;
        }
        let (Some(find), Some(s)) = (find, s) else {
            return;
        };
        let r = match s.find(find.as_str()) {
            None => String::new(),
            Some(p) if before => s[..p].to_owned(),
            Some(p) => s[p + find.len()..].to_owned(),
        };
        self.stack.push(Obj::Str(r));
    }

    fn substring_fn(&mut self, n: i32) {
        if n < 2 && !self.check_arity(n, 2) {
            return;
        }
        if n > 3 && !self.check_arity(n, 3) {
            return;
        }
        let mut le = 0.0;
        if n == 3 {
            self.cast_to_number();
            if !self.check_type(Ty::Num) {
                return;
            }
            if let Some(Obj::Num(v)) = self.stack.pop() {
                le = v;
            }
        }
        self.cast_to_number();
        if !self.check_type(Ty::Num) {
            return;
        }
        let Some(Obj::Num(start)) = self.stack.pop() else {
            return;
        };
        self.cast_to_string();
        if !self.check_type(Ty::Str) {
            return;
        }
        let s = self.pop_str().unwrap_or_default();
        let mut i: i64 = 1;
        let mut j: i64 = i32::MAX as i64;
        if start.is_nan() || start >= i32::MAX as f64 {
            i = i32::MAX as i64;
        } else if start >= 1.0 {
            i = start as i32 as i64;
            if start - start.floor() >= 0.5 {
                i += 1;
            }
        }
        if n == 3 {
            let mut rin = start.floor();
            if start - rin >= 0.5 {
                rin += 1.0;
            }
            let mut rle = le.floor();
            if le - rle >= 0.5 {
                rle += 1.0;
            }
            let end = rin + rle;
            if end.is_nan() || end < 1.0 {
                j = 1;
            } else if end < i32::MAX as f64 {
                j = end as i32 as i64;
            }
        }
        i -= 1;
        j -= 1;
        let len = s.chars().count() as i64;
        let r = if i < j && i < len {
            s.chars().skip(i as usize).take((j - i) as usize).collect()
        } else {
            String::new()
        };
        self.stack.push(Obj::Str(r));
    }

    fn normalize_fn(&mut self, mut n: i32) {
        if n == 0 {
            let s = self.node_content(self.node);
            self.stack.push(Obj::Str(s));
            n = 1;
        }
        if !self.check_arity(n, 1) {
            return;
        }
        self.cast_to_string();
        if !self.check_type(Ty::Str) {
            return;
        }
        if let Some(Obj::Str(s)) = self.stack.last_mut() {
            let blank = |c: char| matches!(c, ' ' | '\t' | '\n' | '\r');
            let mut out = String::with_capacity(s.len());
            let mut pending = false;
            for c in s.trim_start_matches(blank).chars() {
                if blank(c) {
                    pending = true;
                } else {
                    if pending {
                        out.push(' ');
                        pending = false;
                    }
                    out.push(c);
                }
            }
            *s = out;
        }
    }

    fn translate_fn(&mut self, n: i32) {
        if !self.check_arity(n, 3) {
            return;
        }
        self.cast_to_string();
        let to = self.pop_str();
        self.cast_to_string();
        let from = self.pop_str();
        self.cast_to_string();
        let s = self.pop_str();
        if !self.ok() {
            return;
        }
        let (Some(to), Some(from), Some(s)) = (to, from, s) else {
            return;
        };
        let to: Vec<char> = to.chars().collect();
        let from: Vec<char> = from.chars().collect();
        let mut out = String::new();
        for c in s.chars() {
            match from.iter().position(|&f| f == c) {
                Some(off) => {
                    if let Some(&t) = to.get(off) {
                        out.push(t);
                    }
                }
                None => out.push(c),
            }
        }
        self.stack.push(Obj::Str(out));
    }

    fn round_fn(&mut self, n: i32, f: impl Fn(f64) -> f64) {
        if !self.check_arity(n, 1) {
            return;
        }
        self.cast_to_number();
        if !self.check_type(Ty::Num) {
            return;
        }
        if let Some(v) = self.top_num() {
            *v = f(*v);
        }
    }

    /// local-name (`which` 0), namespace-uri (1), name (2).
    fn name_fn(&mut self, mut n: i32, which: u8) {
        if n == 0 {
            self.stack.push(Obj::Set(vec![self.node]));
            n = 1;
        }
        if !self.check_arity(n, 1) {
            return;
        }
        if self.top_ty() != Some(Ty::Set) {
            self.err(Code::InvalidType);
            return;
        }
        let Some(Obj::Set(set)) = self.stack.pop() else {
            return;
        };
        let Some(x) = set.first().cloned() else {
            self.stack.push(Obj::Str(String::new()));
            return;
        };
        let (local, ns, prefix) = match x {
            XNode::Node(s) => {
                let nd = self.m.nd(s);
                (
                    nd.name.local().as_str().to_owned(),
                    nd.name.ns(),
                    nd.prefix.clone(),
                )
            }
            XNode::Attr(s, i) => {
                let a = &self.m.doc.attrs_of(s)[i as usize];
                (
                    a.name.local().as_str().to_owned(),
                    a.name.ns(),
                    a.prefix.clone(),
                )
            }
            XNode::Namespace(owner, pos) => (
                self.m
                    .namespace_decl(owner, pos)
                    .and_then(|(prefix, _)| prefix)
                    .map_or_else(String::new, |p| p.as_str().to_owned()),
                None,
                None,
            ),
            _ => (String::new(), None, None),
        };
        let k = self.m.kind(x);
        let named = matches!(k, XType::Element | XType::Attribute | XType::Namespace);
        let r = match which {
            0 => {
                if named || k == XType::Pi {
                    local.to_owned()
                } else {
                    String::new()
                }
            }
            1 => match (named, ns) {
                (true, Some(ns)) => ns.uri().to_owned(),
                _ => String::new(),
            },
            _ => {
                if named {
                    match (ns, prefix) {
                        (Some(_), Some(p)) => format!("{}:{local}", p.as_str()),
                        _ => local.to_owned(),
                    }
                } else if k == XType::Pi {
                    local.to_owned()
                } else {
                    String::new()
                }
            }
        };
        self.stack.push(Obj::Str(r));
    }

    fn lang_fn(&mut self, n: i32) {
        if !self.check_arity(n, 1) {
            return;
        }
        self.cast_to_string();
        if !self.check_type(Ty::Str) {
            return;
        }
        let lang = self.pop_str().unwrap_or_default();
        // `xmlNodeGetLang` answers nothing for a namespace node.
        let mut cur = Some(self.node).filter(|c| !matches!(c, XNode::Namespace(..)));
        let mut the_lang: Option<&str> = None;
        while let Some(c) = cur {
            if let XNode::Node(s) = c {
                let nd = self.m.nd(s);
                if nd.kind == crate::xml::NodeKind::Element
                    && let Some(a) = self.m.doc.attrs_of(s).iter().find(|a| {
                        a.name.local().as_str() == "lang"
                            && a.name.ns().is_some_and(|n| n.uri() == XML_NS)
                    })
                {
                    the_lang = Some(&a.value);
                    break;
                }
            }
            cur = self.m.parent(c);
        }
        let mut ret = false;
        if let Some(t) = the_lang {
            let t = t.as_bytes();
            let l = lang.as_bytes();
            let mut eq = true;
            for (i, &c) in l.iter().enumerate() {
                if !c.eq_ignore_ascii_case(&t.get(i).copied().unwrap_or(0)) {
                    eq = false;
                    break;
                }
            }
            if eq {
                let at = t.get(l.len()).copied().unwrap_or(0);
                ret = at == 0 || at == b'-';
            }
        }
        self.stack.push(Obj::Bool(ret));
    }

    fn id_fn(&mut self, n: i32) {
        if !self.check_arity(n, 1) {
            return;
        }
        let Some(obj) = self.stack.pop() else {
            self.err(Code::InvalidOperand);
            return;
        };
        let mut ret = Vec::new();
        match obj {
            Obj::Set(s) => {
                for x in s.iter().cloned() {
                    let tokens = self.node_content(x);
                    if self.error.is_some() {
                        return;
                    }
                    let found = self.elements_by_ids(&tokens);
                    merge(&mut ret, found);
                }
            }
            o => {
                let tokens = self.obj_string(o);
                ret = self.elements_by_ids(&tokens);
            }
        }
        self.stack.push(Obj::Set(ret));
    }

    /// `xmlXPathGetElementsByIds` over the document's ID table (`xml/ids.rs`), which keeps
    /// libxml2's registration order: the first element given a value holds it until its
    /// attribute changes or is removed, whether or not the element is still in the tree.
    fn elements_by_ids(&mut self, ids: &str) -> Vec<XNode> {
        let mut out = Vec::new();
        let blank = |c: char| matches!(c, ' ' | '\t' | '\n' | '\r');
        for id in ids.split(blank).filter(|t| !t.is_empty()) {
            if let Some(s) = self.m.doc.id_lookup(self.doc, id) {
                let e = XNode::Node(s);
                if !out.contains(&e) {
                    out.push(e);
                }
            }
        }
        out
    }
}

fn hash2(s: &[u8]) -> u32 {
    match s {
        [] => 0,
        [a] => *a as u32,
        [a, b, ..] => *a as u32 + ((*b as u32) << 8),
    }
}

fn cmp_num(a: f64, b: f64, inf: bool, strict: bool) -> bool {
    match (inf, strict) {
        (true, true) => a < b,
        (true, false) => a <= b,
        (false, true) => a > b,
        (false, false) => a >= b,
    }
}

fn merge(a: &mut Vec<XNode>, b: Vec<XNode>) {
    if b.is_empty() {
        return;
    }
    if a.len() * b.len() <= 1024 {
        let init = a.len();
        for n in b {
            if !a[..init].contains(&n) {
                a.push(n);
            }
        }
        return;
    }
    let set: FxHashSet<XNode> = a.iter().cloned().collect();
    a.extend(b.into_iter().filter(|n| !set.contains(n)));
}

/// Appends the nodes of `seq` that `out` lacks. The set that answers "lacks" is built when a
/// second sequence arrives: a step with one context node, the usual one, never needs it.
fn merge_into(out: &mut Vec<XNode>, set: &mut Option<FxHashSet<XNode>>, seq: Vec<XNode>) {
    if out.is_empty() {
        *out = seq;
        return;
    }
    let set = set.get_or_insert_with(|| out.iter().cloned().collect());
    for n in seq {
        if set.insert(n) {
            out.push(n);
        }
    }
}
