//! A port of libxml2 2.14's XPath compiler (`xmlXPathCompileExpr` and friends): the same
//! step array, the same tolerance for unterminated calls, and the same first error.

use super::chvalid;
use super::eval::Obj;
use super::num;

pub(super) const MAX_RECURSION_DEPTH: i32 = 5000;
const MAX_STEPS: usize = 1_000_000;
const MAX_NAME_LENGTH: usize = 50_000;
const MAX_NAMELEN: usize = 100;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Code {
    UnfinishedLiteral = 2,
    StartLiteral = 3,
    VariableRef = 4,
    UndefVariable = 5,
    InvalidPredicate = 6,
    Expr = 7,
    Unclosed = 8,
    UnknownFunc = 9,
    InvalidOperand = 10,
    InvalidType = 11,
    InvalidArity = 12,
    InvalidCtxtSize = 13,
    InvalidCtxtPosition = 14,
    Memory = 15,
    UndefPrefix = 19,
    Stack = 23,
    RecursionLimit = 26,
}

impl Code {
    pub fn message(self) -> &'static str {
        match self {
            Code::UnfinishedLiteral => "Unfinished literal",
            Code::StartLiteral => "Start of literal",
            Code::VariableRef => "Expected $ for variable reference",
            Code::UndefVariable => "Undefined variable",
            Code::InvalidPredicate => "Invalid predicate",
            Code::Expr => "Invalid expression",
            Code::Unclosed => "Missing closing curly brace",
            Code::UnknownFunc => "Unregistered function",
            Code::InvalidOperand => "Invalid operand",
            Code::InvalidType => "Invalid type",
            Code::InvalidArity => "Invalid number of arguments",
            Code::InvalidCtxtSize => "Invalid context size",
            Code::InvalidCtxtPosition => "Invalid context position",
            Code::Memory => "Memory allocation error",
            Code::UndefPrefix => "Undefined namespace prefix",
            Code::Stack => "Stack usage error",
            Code::RecursionLimit => "Recursion limit exceeded",
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Kind {
    And,
    Or,
    Equal,
    Cmp,
    Plus,
    Mult,
    Union,
    Root,
    Node,
    Collect,
    Value,
    Variable,
    Function,
    Arg,
    Predicate,
    Filter,
    Sort,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Axis {
    Ancestor,
    AncestorOrSelf,
    Attribute,
    Child,
    Descendant,
    DescendantOrSelf,
    Following,
    FollowingSibling,
    Namespace,
    Parent,
    Preceding,
    PrecedingSibling,
    SelfNode,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Test {
    None,
    Type,
    Pi,
    All,
    Name,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum NType {
    Node,
    Comment,
    Text,
    Pi,
}

#[derive(Clone, Debug)]
pub(super) struct Op {
    pub kind: Kind,
    pub ch1: i32,
    pub ch2: i32,
    pub value: i32,
    pub value2: i32,
    pub axis: Axis,
    pub test: Test,
    pub ntype: NType,
    /// Collect: prefix; Function/Variable: name.
    pub s4: Option<Box<str>>,
    /// Collect: name; Function/Variable: prefix.
    pub s5: Option<Box<str>>,
    pub obj: Option<Obj>,
}

impl Op {
    fn new(kind: Kind, ch1: i32, ch2: i32, value: i32, value2: i32) -> Op {
        Op {
            kind,
            ch1,
            ch2,
            value,
            value2,
            axis: Axis::Child,
            test: Test::None,
            ntype: NType::Node,
            s4: None,
            s5: None,
            obj: None,
        }
    }
}

#[derive(Debug)]
pub(super) struct Comp {
    pub steps: Vec<Op>,
    pub last: i32,
}

pub(super) struct Parser<'a> {
    s: &'a [u8],
    cur: usize,
    pub steps: Vec<Op>,
    pub last: i32,
    pub error: Option<Code>,
    depth: i32,
}

fn is_blank(c: u8) -> bool {
    matches!(c, 0x20 | 0x09 | 0x0a | 0x0d)
}

fn in_ranges(c: u32, r: &[(u32, u32)]) -> bool {
    r.binary_search_by(|&(lo, hi)| {
        if hi < c {
            std::cmp::Ordering::Less
        } else if lo > c {
            std::cmp::Ordering::Greater
        } else {
            std::cmp::Ordering::Equal
        }
    })
    .is_ok()
}

fn is_letter(c: u32) -> bool {
    let base = if c < 0x100 {
        (0x41..=0x5a).contains(&c)
            || (0x61..=0x7a).contains(&c)
            || (0xc0..=0xd6).contains(&c)
            || (0xd8..=0xf6).contains(&c)
            || 0xf8 <= c
    } else {
        in_ranges(c, chvalid::BASECHAR)
    };
    base || (c >= 0x100
        && ((0x4e00..=0x9fa5).contains(&c) || c == 0x3007 || (0x3021..=0x3029).contains(&c)))
}

fn is_digit(c: u32) -> bool {
    if c < 0x100 {
        (0x30..=0x39).contains(&c)
    } else {
        in_ranges(c, chvalid::DIGIT)
    }
}

fn is_combining(c: u32) -> bool {
    c >= 0x100 && in_ranges(c, chvalid::COMBINING)
}

fn is_extender(c: u32) -> bool {
    if c < 0x100 {
        c == 0xb7
    } else {
        in_ranges(c, chvalid::EXTENDER)
    }
}

fn is_name_char(c: u32, qualified: bool) -> bool {
    is_letter(c)
        || is_digit(c)
        || c == '.' as u32
        || c == '-' as u32
        || c == '_' as u32
        || (qualified && c == ':' as u32)
        || is_combining(c)
        || is_extender(c)
}

pub(super) fn node_type_name(name: &str) -> bool {
    matches!(name, "node" | "text" | "comment" | "processing-instruction")
}

impl<'a> Parser<'a> {
    pub fn new(s: &'a str) -> Parser<'a> {
        Parser {
            s: s.as_bytes(),
            cur: 0,
            steps: Vec::new(),
            last: -1,
            error: None,
            depth: 0,
        }
    }

    fn at(&self, k: usize) -> u8 {
        self.s.get(k).copied().unwrap_or(0)
    }

    fn c(&self) -> u8 {
        self.at(self.cur)
    }

    fn nxt(&self, n: usize) -> u8 {
        self.at(self.cur + n)
    }

    fn next(&mut self) {
        if self.c() != 0 {
            self.cur += 1;
        }
    }

    fn skip(&mut self, n: usize) {
        self.cur += n;
    }

    fn skip_blanks(&mut self) {
        while is_blank(self.c()) {
            self.next();
        }
    }

    fn ok(&self) -> bool {
        self.error.is_none()
    }

    fn err(&mut self, code: Code) {
        if self.error.is_none() {
            self.error = Some(code);
        }
    }

    fn cur_char(&self) -> (u32, usize) {
        let rest = &self.s[self.cur.min(self.s.len())..];
        if rest.is_empty() {
            return (0, 1);
        }
        let len = match rest[0] {
            b if b < 0x80 => 1,
            b if b >= 0xf0 => 4,
            b if b >= 0xe0 => 3,
            _ => 2,
        };
        let ch = std::str::from_utf8(&rest[..len.min(rest.len())])
            .ok()
            .and_then(|s| s.chars().next())
            .map_or(0, |c| c as u32);
        (ch, len)
    }

    fn push(&mut self, op: Op) -> i32 {
        if self.steps.len() >= MAX_STEPS {
            self.err(Code::Memory);
            return -1;
        }
        self.steps.push(op);
        self.last = self.steps.len() as i32 - 1;
        self.last
    }

    fn push_collect_dos(&mut self) {
        let mut op = Op::new(Kind::Collect, self.last, -1, 0, 0);
        op.axis = Axis::DescendantOrSelf;
        op.test = Test::Type;
        op.ntype = NType::Node;
        self.push(op);
    }

    fn push_leave(&mut self, kind: Kind) -> i32 {
        self.push(Op::new(kind, -1, -1, 0, 0))
    }

    fn push_unary(&mut self, kind: Kind, ch: i32, value: i32) -> i32 {
        self.push(Op::new(kind, ch, -1, value, 0))
    }

    fn push_binary(&mut self, kind: Kind, ch1: i32, ch2: i32, value: i32, value2: i32) -> i32 {
        self.push(Op::new(kind, ch1, ch2, value, value2))
    }

    fn parse_ncname(&mut self) -> Option<String> {
        let start = self.cur;
        let a = self.c();
        if a.is_ascii_alphabetic() || a == b'_' {
            let mut i = start + 1;
            while {
                let b = self.at(i);
                b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-')
            } {
                i += 1;
            }
            if matches!(
                self.at(i),
                b' ' | b'>' | b'/' | b'[' | b']' | b':' | b'@' | b'*'
            ) {
                let name = String::from_utf8_lossy(&self.s[start..i]).into_owned();
                self.cur = i;
                return Some(name);
            }
        }
        self.parse_name_complex(false)
    }

    fn parse_name_complex(&mut self, qualified: bool) -> Option<String> {
        let (mut c, mut l) = self.cur_char();
        if matches!(c, 0x20 | 0x3e | 0x2f | 0x5b | 0x5d | 0x40 | 0x2a)
            || (!is_letter(c) && c != '_' as u32 && (!qualified || c != ':' as u32))
        {
            return None;
        }
        let start = self.cur;
        let mut len = 0usize;
        while c != 0x20 && c != 0x3e && c != 0x2f && is_name_char(c, qualified) {
            if len >= MAX_NAMELEN && len + 10 > MAX_NAME_LENGTH {
                self.err(Code::Expr);
                return None;
            }
            len += l;
            self.cur += l;
            (c, l) = self.cur_char();
        }
        if len == 0 {
            return None;
        }
        Some(String::from_utf8_lossy(&self.s[start..start + len]).into_owned())
    }

    fn parse_qname(&mut self) -> (Option<String>, Option<String>) {
        let mut prefix = None;
        let mut ret = self.parse_ncname();
        if ret.is_some() && self.c() == b':' {
            prefix = ret;
            self.next();
            ret = self.parse_ncname();
        }
        (ret, prefix)
    }

    fn scan_name(&self) -> Option<String> {
        let mut p = Parser {
            s: self.s,
            cur: self.cur,
            steps: Vec::new(),
            last: -1,
            error: None,
            depth: 0,
        };
        let (mut c, mut l) = p.cur_char();
        if c == 0x20
            || c == 0x3e
            || c == 0x2f
            || (!is_letter(c) && c != '_' as u32 && c != ':' as u32)
        {
            return None;
        }
        while c != 0x20 && c != 0x3e && c != 0x2f && is_name_char(c, true) {
            p.cur += l;
            (c, l) = p.cur_char();
        }
        Some(String::from_utf8_lossy(&self.s[self.cur..p.cur]).into_owned())
    }

    fn comp_number(&mut self) {
        if !self.ok() {
            return;
        }
        let mut i = self.cur;
        let v = num::scan(self.s, &mut i);
        match v {
            Some(v) => {
                self.cur = i;
                let mut op = Op::new(Kind::Value, self.last, -1, 0, 0);
                op.obj = Some(Obj::Num(v));
                self.push(op);
            }
            None => {
                // libxml2 stops at the first offending character before raising.
                self.cur = i;
                self.err(Code::Expr);
            }
        }
    }

    fn parse_literal(&mut self) -> Option<String> {
        let quote = match self.c() {
            b'"' => b'"',
            b'\'' => b'\'',
            _ => {
                self.err(Code::StartLiteral);
                return None;
            }
        };
        self.next();
        let q = self.cur;
        while self.c() != quote {
            if self.c() == 0 {
                self.err(Code::UnfinishedLiteral);
                return None;
            }
            let (_, l) = self.cur_char();
            self.cur += l;
        }
        let ret = String::from_utf8_lossy(&self.s[q..self.cur]).into_owned();
        self.next();
        Some(ret)
    }

    fn comp_literal(&mut self) {
        if let Some(lit) = self.parse_literal() {
            let mut op = Op::new(Kind::Value, self.last, -1, 0, 0);
            op.obj = Some(Obj::Str(lit));
            self.push(op);
        }
    }

    fn comp_variable_reference(&mut self) {
        self.skip_blanks();
        if self.c() != b'$' {
            self.err(Code::VariableRef);
            return;
        }
        self.next();
        let (name, prefix) = self.parse_qname();
        let Some(name) = name else {
            self.err(Code::VariableRef);
            return;
        };
        self.last = -1;
        let mut op = Op::new(Kind::Variable, -1, -1, 0, 0);
        op.s4 = Some(name.into());
        op.s5 = prefix.map(Into::into);
        self.push(op);
        self.skip_blanks();
    }

    fn comp_function_call(&mut self) {
        let (name, prefix) = self.parse_qname();
        let Some(name) = name else {
            self.err(Code::Expr);
            return;
        };
        self.skip_blanks();
        if self.c() != b'(' {
            self.err(Code::Expr);
            return;
        }
        self.next();
        self.skip_blanks();
        let sort = !(prefix.is_none() && name == "count");
        self.last = -1;
        let mut nbargs = 0;
        if self.c() != b')' {
            while self.c() != 0 {
                let op1 = self.last;
                self.last = -1;
                self.compile_expr(sort);
                if !self.ok() {
                    return;
                }
                let l = self.last;
                self.push_binary(Kind::Arg, op1, l, 0, 0);
                nbargs += 1;
                if self.c() == b')' {
                    break;
                }
                if self.c() != b',' {
                    self.err(Code::Expr);
                    return;
                }
                self.next();
                self.skip_blanks();
            }
        }
        let ch1 = self.last;
        let mut op = Op::new(Kind::Function, ch1, -1, nbargs, 0);
        op.s4 = Some(name.into());
        op.s5 = prefix.map(Into::into);
        self.push(op);
        self.next();
        self.skip_blanks();
    }

    fn comp_primary_expr(&mut self) {
        self.skip_blanks();
        if self.c() == b'$' {
            self.comp_variable_reference();
        } else if self.c() == b'(' {
            self.next();
            self.skip_blanks();
            self.compile_expr(true);
            if !self.ok() {
                return;
            }
            if self.c() != b')' {
                self.err(Code::Expr);
                return;
            }
            self.next();
            self.skip_blanks();
        } else if self.c().is_ascii_digit() || (self.c() == b'.' && self.nxt(1).is_ascii_digit()) {
            self.comp_number();
        } else if self.c() == b'\'' || self.c() == b'"' {
            self.comp_literal();
        } else {
            self.comp_function_call();
        }
        self.skip_blanks();
    }

    fn comp_filter_expr(&mut self) {
        self.comp_primary_expr();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        while self.c() == b'[' {
            self.comp_predicate(true);
            self.skip_blanks();
        }
    }

    fn comp_path_expr(&mut self) {
        let mut lc = true;
        self.skip_blanks();
        let c = self.c();
        if c == b'$'
            || c == b'('
            || c.is_ascii_digit()
            || c == b'\''
            || c == b'"'
            || (c == b'.' && self.nxt(1).is_ascii_digit())
        {
            lc = false;
        } else if matches!(c, b'*' | b'/' | b'@' | b'.') {
            lc = true;
        } else {
            self.skip_blanks();
            match self.scan_name() {
                Some(name) if name.contains("::") => lc = true,
                Some(name) => {
                    let mut len = name.len();
                    while self.nxt(len) != 0 {
                        let n = self.nxt(len);
                        if n == b'/' {
                            lc = true;
                            break;
                        } else if is_blank(n) {
                        } else if n == b':' {
                            lc = true;
                            break;
                        } else if n == b'(' {
                            lc = node_type_name(&name);
                            break;
                        } else {
                            lc = true;
                            break;
                        }
                        len += 1;
                    }
                    if self.nxt(len) == 0 {
                        lc = true;
                    }
                }
                None => {
                    self.err(Code::Expr);
                    return;
                }
            }
        }
        if lc {
            if self.c() == b'/' {
                self.push_leave(Kind::Root);
            } else {
                self.push_leave(Kind::Node);
            }
            self.comp_location_path();
        } else {
            self.comp_filter_expr();
            if !self.ok() {
                return;
            }
            if self.c() == b'/' && self.nxt(1) == b'/' {
                self.skip(2);
                self.skip_blanks();
                self.push_collect_dos();
                self.comp_relative_location_path();
            } else if self.c() == b'/' {
                self.comp_relative_location_path();
            }
        }
        self.skip_blanks();
    }

    fn comp_union_expr(&mut self) {
        self.comp_path_expr();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        while self.c() == b'|' {
            let op1 = self.last;
            self.push_leave(Kind::Node);
            self.next();
            self.skip_blanks();
            self.comp_path_expr();
            let l = self.last;
            self.push_binary(Kind::Union, op1, l, 0, 0);
            self.skip_blanks();
        }
    }

    fn comp_unary_expr(&mut self) {
        let mut minus = false;
        let mut found = false;
        self.skip_blanks();
        while self.c() == b'-' {
            minus = !minus;
            found = true;
            self.next();
            self.skip_blanks();
        }
        self.comp_union_expr();
        if !self.ok() {
            return;
        }
        if found {
            let l = self.last;
            self.push_unary(Kind::Plus, l, if minus { 2 } else { 3 });
        }
    }

    fn comp_multiplicative_expr(&mut self) {
        self.comp_unary_expr();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        loop {
            let op = if self.c() == b'*' {
                self.next();
                0
            } else if self.c() == b'd' && self.nxt(1) == b'i' && self.nxt(2) == b'v' {
                self.skip(3);
                1
            } else if self.c() == b'm' && self.nxt(1) == b'o' && self.nxt(2) == b'd' {
                self.skip(3);
                2
            } else {
                break;
            };
            let op1 = self.last;
            self.skip_blanks();
            self.comp_unary_expr();
            if !self.ok() {
                return;
            }
            let l = self.last;
            self.push_binary(Kind::Mult, op1, l, op, 0);
            self.skip_blanks();
        }
    }

    fn comp_additive_expr(&mut self) {
        self.comp_multiplicative_expr();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        while self.c() == b'+' || self.c() == b'-' {
            let plus = (self.c() == b'+') as i32;
            let op1 = self.last;
            self.next();
            self.skip_blanks();
            self.comp_multiplicative_expr();
            if !self.ok() {
                return;
            }
            let l = self.last;
            self.push_binary(Kind::Plus, op1, l, plus, 0);
            self.skip_blanks();
        }
    }

    fn comp_relational_expr(&mut self) {
        self.comp_additive_expr();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        while self.c() == b'<' || self.c() == b'>' {
            let inf = (self.c() == b'<') as i32;
            let strict = (self.nxt(1) != b'=') as i32;
            let op1 = self.last;
            self.next();
            if strict == 0 {
                self.next();
            }
            self.skip_blanks();
            self.comp_additive_expr();
            if !self.ok() {
                return;
            }
            let l = self.last;
            self.push_binary(Kind::Cmp, op1, l, inf, strict);
            self.skip_blanks();
        }
    }

    fn comp_equality_expr(&mut self) {
        self.comp_relational_expr();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        while self.c() == b'=' || (self.c() == b'!' && self.nxt(1) == b'=') {
            let eq = (self.c() == b'=') as i32;
            let op1 = self.last;
            self.next();
            if eq == 0 {
                self.next();
            }
            self.skip_blanks();
            self.comp_relational_expr();
            if !self.ok() {
                return;
            }
            let l = self.last;
            self.push_binary(Kind::Equal, op1, l, eq, 0);
            self.skip_blanks();
        }
    }

    fn comp_and_expr(&mut self) {
        self.comp_equality_expr();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        while self.c() == b'a' && self.nxt(1) == b'n' && self.nxt(2) == b'd' {
            let op1 = self.last;
            self.skip(3);
            self.skip_blanks();
            self.comp_equality_expr();
            if !self.ok() {
                return;
            }
            let l = self.last;
            self.push_binary(Kind::And, op1, l, 0, 0);
            self.skip_blanks();
        }
    }

    pub fn compile_expr(&mut self, sort: bool) {
        if self.depth >= MAX_RECURSION_DEPTH {
            self.err(Code::RecursionLimit);
            return;
        }
        self.depth += 10;
        self.comp_and_expr();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        while self.c() == b'o' && self.nxt(1) == b'r' {
            let op1 = self.last;
            self.skip(2);
            self.skip_blanks();
            self.comp_and_expr();
            if !self.ok() {
                return;
            }
            let l = self.last;
            self.push_binary(Kind::Or, op1, l, 0, 0);
            self.skip_blanks();
        }
        if sort && self.last >= 0 && self.steps[self.last as usize].kind != Kind::Value {
            let l = self.last;
            self.push_unary(Kind::Sort, l, 0);
        }
        self.depth -= 10;
    }

    fn comp_predicate(&mut self, filter: bool) {
        let op1 = self.last;
        self.skip_blanks();
        if self.c() != b'[' {
            self.err(Code::InvalidPredicate);
            return;
        }
        self.next();
        self.skip_blanks();
        self.last = -1;
        self.compile_expr(filter);
        if !self.ok() {
            return;
        }
        if self.c() != b']' {
            self.err(Code::InvalidPredicate);
            return;
        }
        let l = self.last;
        self.push_binary(
            if filter {
                Kind::Filter
            } else {
                Kind::Predicate
            },
            op1,
            l,
            0,
            0,
        );
        self.next();
        self.skip_blanks();
    }

    fn comp_node_test(
        &mut self,
        name: Option<String>,
    ) -> (Test, NType, Option<String>, Option<String>) {
        let mut ntype = NType::Node;
        self.skip_blanks();
        if name.is_none() && self.c() == b'*' {
            self.next();
            return (Test::All, ntype, None, None);
        }
        let name = match name {
            Some(n) => n,
            None => match self.parse_ncname() {
                Some(n) => n,
                None => {
                    self.err(Code::Expr);
                    return (Test::None, ntype, None, None);
                }
            },
        };
        let blanks = is_blank(self.c());
        self.skip_blanks();
        if self.c() == b'(' {
            self.next();
            ntype = match name.as_str() {
                "comment" => NType::Comment,
                "node" => NType::Node,
                "processing-instruction" => NType::Pi,
                "text" => NType::Text,
                _ => {
                    self.err(Code::Expr);
                    return (Test::None, ntype, None, None);
                }
            };
            let mut test = Test::Type;
            self.skip_blanks();
            let mut out_name = None;
            if ntype == NType::Pi && self.c() != b')' {
                out_name = self.parse_literal();
                test = Test::Pi;
                self.skip_blanks();
            }
            if self.c() != b')' {
                self.err(Code::Unclosed);
                return (Test::None, ntype, None, None);
            }
            self.next();
            return (test, ntype, None, out_name);
        }
        if !blanks && self.c() == b':' {
            self.next();
            let prefix = Some(name);
            if self.c() == b'*' {
                self.next();
                return (Test::All, ntype, prefix, None);
            }
            match self.parse_ncname() {
                Some(n) => return (Test::Name, ntype, prefix, Some(n)),
                None => {
                    self.err(Code::Expr);
                    return (Test::None, ntype, None, None);
                }
            }
        }
        (Test::Name, ntype, None, Some(name))
    }

    fn axis_name(name: &str) -> Option<Axis> {
        Some(match name {
            "ancestor" => Axis::Ancestor,
            "ancestor-or-self" => Axis::AncestorOrSelf,
            "attribute" => Axis::Attribute,
            "child" => Axis::Child,
            "descendant" => Axis::Descendant,
            "descendant-or-self" => Axis::DescendantOrSelf,
            "following" => Axis::Following,
            "following-sibling" => Axis::FollowingSibling,
            "namespace" => Axis::Namespace,
            "parent" => Axis::Parent,
            "preceding" => Axis::Preceding,
            "preceding-sibling" => Axis::PrecedingSibling,
            "self" => Axis::SelfNode,
            _ => return None,
        })
    }

    fn comp_step(&mut self) {
        self.skip_blanks();
        if self.c() == b'.' && self.nxt(1) == b'.' {
            self.skip(2);
            self.skip_blanks();
            let mut op = Op::new(Kind::Collect, self.last, -1, 0, 0);
            op.axis = Axis::Parent;
            op.test = Test::Type;
            op.ntype = NType::Node;
            self.push(op);
        } else if self.c() == b'.' {
            self.next();
            self.skip_blanks();
        } else {
            let mut name = None;
            let axis;
            if self.c() == b'*' {
                axis = Axis::Child;
            } else {
                name = self.parse_ncname();
                if let Some(n) = &name {
                    match Self::axis_name(n) {
                        Some(a) => {
                            self.skip_blanks();
                            if self.c() == b':' && self.nxt(1) == b':' {
                                self.skip(2);
                                name = None;
                                axis = a;
                            } else {
                                axis = Axis::Child;
                            }
                        }
                        None => axis = Axis::Child,
                    }
                } else if self.c() == b'@' {
                    self.next();
                    axis = Axis::Attribute;
                } else {
                    axis = Axis::Child;
                }
            }
            if !self.ok() {
                return;
            }
            let (test, ntype, prefix, name) = self.comp_node_test(name);
            if test == Test::None {
                return;
            }
            let op1 = self.last;
            self.last = -1;
            self.skip_blanks();
            while self.c() == b'[' {
                self.comp_predicate(false);
            }
            let mut op = Op::new(Kind::Collect, op1, self.last, 0, 0);
            op.axis = axis;
            op.test = test;
            op.ntype = ntype;
            op.s4 = prefix.map(Into::into);
            op.s5 = name.map(Into::into);
            self.push(op);
        }
    }

    fn comp_relative_location_path(&mut self) {
        self.skip_blanks();
        if self.c() == b'/' && self.nxt(1) == b'/' {
            self.skip(2);
            self.skip_blanks();
            self.push_collect_dos();
        } else if self.c() == b'/' {
            self.next();
            self.skip_blanks();
        }
        self.comp_step();
        if !self.ok() {
            return;
        }
        self.skip_blanks();
        while self.c() == b'/' {
            if self.nxt(1) == b'/' {
                self.skip(2);
                self.skip_blanks();
                self.push_collect_dos();
                self.comp_step();
            } else {
                self.next();
                self.skip_blanks();
                self.comp_step();
            }
            self.skip_blanks();
        }
    }

    fn comp_location_path(&mut self) {
        self.skip_blanks();
        if self.c() != b'/' {
            self.comp_relative_location_path();
        } else {
            while self.c() == b'/' {
                if self.nxt(1) == b'/' {
                    self.skip(2);
                    self.skip_blanks();
                    self.push_collect_dos();
                    self.comp_relative_location_path();
                } else {
                    self.next();
                    self.skip_blanks();
                    let c = self.c();
                    if c != 0
                        && ((c | 0x20).is_ascii_lowercase() && (c | 0x20) >= b'a'
                            || c >= 0x80
                            || matches!(c, b'_' | b'.' | b'@' | b'*'))
                    {
                        self.comp_relative_location_path();
                    }
                }
                if !self.ok() {
                    return;
                }
            }
        }
    }

    /// `xmlXPathOptimizeExpression`: `//x` (no predicate) becomes `descendant::x`.
    fn optimize(&mut self, i: usize, depth: &mut i32) {
        let op = &self.steps[i];
        if op.kind == Kind::Collect && op.ch1 != -1 && op.ch2 == -1 {
            let prev = &self.steps[op.ch1 as usize];
            if prev.kind == Kind::Collect
                && prev.axis == Axis::DescendantOrSelf
                && prev.ch2 == -1
                && prev.test == Test::Type
                && prev.ntype == NType::Node
            {
                let pch1 = prev.ch1;
                let axis = op.axis;
                let op = &mut self.steps[i];
                match axis {
                    Axis::Child | Axis::Descendant => {
                        op.ch1 = pch1;
                        op.axis = Axis::Descendant;
                    }
                    Axis::SelfNode | Axis::DescendantOrSelf => {
                        op.ch1 = pch1;
                        op.axis = Axis::DescendantOrSelf;
                    }
                    _ => {}
                }
            }
        }
        if self.steps[i].kind == Kind::Value {
            return;
        }
        if *depth >= MAX_RECURSION_DEPTH {
            return;
        }
        *depth += 1;
        let (c1, c2) = (self.steps[i].ch1, self.steps[i].ch2);
        if c1 != -1 {
            self.optimize(c1 as usize, depth);
        }
        if c2 != -1 {
            self.optimize(c2 as usize, depth);
        }
        *depth -= 1;
    }
}

/// `xmlXPathEvalExpr` up to evaluation: compile, require the whole string, optimize.
pub(super) fn compile(expr: &str) -> Result<Comp, Code> {
    let mut p = Parser::new(expr);
    p.compile_expr(true);
    if let Some(e) = p.error {
        return Err(e);
    }
    if p.c() != 0 {
        return Err(Code::Expr);
    }
    if p.steps.len() > 1 && p.last >= 0 {
        let mut depth = 0;
        let l = p.last as usize;
        p.optimize(l, &mut depth);
    }
    if p.last < 0 {
        return Err(Code::Stack);
    }
    Ok(Comp {
        steps: p.steps,
        last: p.last,
    })
}
