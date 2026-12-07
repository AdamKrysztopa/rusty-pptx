//! The state one extraction carries: diagnostics, where it is, and the readers every module uses.

use std::collections::HashMap;
use std::fmt;
use std::rc::Rc;

use super::chart_export::ChartNumberFormatModel;
use super::model::Diagnostic;
use super::names::Q;
use super::shape::PhTable;
use super::source::Source;
use crate::error::Error;
use crate::py::{PyInt, parse_int};
use crate::xml::{Document, NodeId, NodeKind, QName};

#[derive(Debug)]
pub enum FastError {
    /// `strict`: the first diagnostic.
    Strict(Diagnostic),
    /// A limit of [`super::budget`].
    Budget(String),
    /// The package or one of its parts could not be read.
    Core(Error),
}

impl fmt::Display for FastError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            FastError::Strict(d) => write!(f, "{}: {}", d.code, d.message),
            FastError::Budget(m) => f.write_str(m),
            FastError::Core(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for FastError {}

impl From<Error> for FastError {
    fn from(e: Error) -> FastError {
        FastError::Core(e)
    }
}

pub(super) type Res<T> = Result<T, FastError>;

pub(super) fn to_i64(n: &PyInt) -> Option<i64> {
    match n {
        PyInt::Small(v) => i64::try_from(*v).ok(),
        _ => None,
    }
}

pub(super) struct Ctx<'s, S: Source> {
    pub src: &'s S,
    pub strict: bool,
    pub q: Rc<Q>,
    pub diags: Vec<Diagnostic>,
    pub partname: Option<String>,
    pub slide_index: Option<i64>,
    pub path: Vec<u32>,
    pub placeholders: HashMap<S::Part, Rc<PhTable>>,
    /// Chart export: string X caches are read and number formats collected.
    pub export: bool,
    pub formats: Vec<ChartNumberFormatModel>,
    /// Run size and Latin typeface fall back to the paragraph's `a:pPr/a:defRPr`.
    pub effective: bool,
}

/// What a worker keeps from one slide to the next: the resolved names and the placeholder
/// tables of the layouts and masters it has already read.
pub(super) struct Carry<P> {
    q: Rc<Q>,
    placeholders: HashMap<P, Rc<PhTable>>,
}

impl<P> Carry<P> {
    pub fn new() -> Self {
        Carry {
            q: Rc::new(Q::new()),
            placeholders: HashMap::new(),
        }
    }
}

impl<'s, S: Source> Ctx<'s, S> {
    pub fn new(src: &'s S, strict: bool) -> Self {
        Self::starting(src, strict, Rc::new(Q::new()), HashMap::new())
    }

    fn starting(
        src: &'s S,
        strict: bool,
        q: Rc<Q>,
        placeholders: HashMap<S::Part, Rc<PhTable>>,
    ) -> Self {
        Ctx {
            src,
            strict,
            q,
            diags: Vec::new(),
            partname: None,
            slide_index: None,
            path: Vec::new(),
            placeholders,
            export: false,
            formats: Vec::new(),
            effective: false,
        }
    }

    /// A context for one slide that starts from what an earlier slide of the same worker kept.
    pub fn resume(src: &'s S, strict: bool, carry: &mut Carry<S::Part>) -> Self {
        let placeholders = std::mem::take(&mut carry.placeholders);
        Self::starting(src, strict, Rc::clone(&carry.q), placeholders)
    }

    /// Hands back what the next slide may reuse; the diagnostics are returned.
    pub fn suspend(self, carry: &mut Carry<S::Part>) -> Vec<Diagnostic> {
        carry.placeholders = self.placeholders;
        self.diags
    }

    /// Records a diagnostic at the current position; `strict` turns it into the error.
    pub fn diag(&mut self, code: &'static str, message: impl Into<String>) -> Res<()> {
        let d = Diagnostic {
            code,
            message: message.into(),
            partname: self.partname.clone(),
            slide_index: self.slide_index,
            path: (!self.path.is_empty()).then(|| self.path.clone()),
        };
        if self.strict {
            return Err(FastError::Strict(d));
        }
        self.diags.push(d);
        Ok(())
    }

    /// Raises a diagnostic recorded elsewhere, in the order the serial walk would have.
    pub fn replay(&mut self, d: Diagnostic) -> Res<()> {
        if self.strict {
            return Err(FastError::Strict(d));
        }
        self.diags.push(d);
        Ok(())
    }

    pub fn is(&self, doc: &Document, n: NodeId, name: &QName) -> Res<bool> {
        Ok(doc.kind(n)? == NodeKind::Element && doc.name(n)? == *name)
    }

    /// An integer attribute: absent is `None`; text Python's `int()` refuses is `None` with a
    /// `bad-int` diagnostic.
    pub fn int_attr(&mut self, doc: &Document, n: NodeId, name: &QName) -> Res<Option<i64>> {
        let Some(text) = doc.attr(n, name)? else {
            return Ok(None);
        };
        self.int_text(text, &name.local().to_string())
    }

    pub fn int_text(&mut self, text: &str, what: &str) -> Res<Option<i64>> {
        match parse_int(text).as_ref().and_then(to_i64) {
            Some(v) => Ok(Some(v)),
            None => {
                self.diag("bad-int", format!("{what} is not an integer: {text:?}"))?;
                Ok(None)
            }
        }
    }
}
