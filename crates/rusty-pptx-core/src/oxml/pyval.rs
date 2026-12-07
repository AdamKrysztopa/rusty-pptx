//! Python values as upstream's simple types see them: `isinstance` checks, `==`, `str()`,
//! `repr()`, `type()` and `%`-formatting all follow Python, because upstream's validation
//! messages and XML text are built from them.

use crate::error::{Error, Result};
use crate::py::{PyInt, py_float_str, repr_str};

/// One member of a `BaseXmlEnum` subclass.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct EnumMember {
    pub name: &'static str,
    pub value: i64,
    pub xml: Option<&'static str>,
}

/// A `BaseXmlEnum` subclass with its members in definition order.
#[derive(Debug, PartialEq, Eq)]
pub struct XmlEnum {
    pub name: &'static str,
    pub members: &'static [EnumMember],
}

/// Which text of a value a site asks for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Which {
    Repr,
    Str,
}

/// What the binding gets back (as `Error::External`) when a site asks for the text of a value it
/// has not taken: the binding takes it, outside the package lock, and runs the operation again. An
/// operation asks before it changes anything, so the second run starts from the same document.
#[derive(Debug)]
pub struct NeedText(pub Which);

impl std::fmt::Display for NeedText {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "the {:?} of a value is not at hand", self.0)
    }
}

impl std::error::Error for NeedText {}

/// `repr()` or `str()` of a value that is not a built-in: taken when the value is converted, or
/// left to be asked for by the site that prints it, as upstream calls them only there.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Text {
    Ready(String),
    Deferred,
}

impl Text {
    fn get(&self, which: Which) -> Result<String> {
        match self {
            Text::Ready(text) => Ok(text.clone()),
            Text::Deferred => Err(Error::External(Box::new(NeedText(which)))),
        }
    }
}

impl From<String> for Text {
    fn from(text: String) -> Text {
        Text::Ready(text)
    }
}

impl From<&str> for Text {
    fn from(text: &str) -> Text {
        Text::Ready(text.to_owned())
    }
}

#[derive(Clone, Debug)]
pub enum PyVal {
    None,
    Bool(bool),
    Int(PyInt),
    Float(f64),
    Str(String),
    Tuple(Vec<PyVal>),
    /// An instance of an `int` subclass from `pptx.util` (`class` is its qualified name).
    Length {
        class: &'static str,
        emu: PyInt,
    },
    Enum {
        cls: &'static XmlEnum,
        member: &'static EnumMember,
    },
    /// An instance of an `int` subclass the oxml layer has no type for (an enum member of another
    /// class, a user subclass), kept with the text Python prints for it.
    IntSub {
        value: PyInt,
        type_repr: String,
        repr: Text,
        str: Text,
    },
    /// Anything else, described by what Python would print for it.
    Other {
        type_repr: String,
        repr: Text,
        str: Text,
        /// The name CPython words an error with for the type (`tp_name`: `array.array` for a
        /// static type of a module, the bare name for a class).
        tp_name: String,
        /// Whether the object supports the buffer protocol, so `re` takes it for bytes.
        buffer: bool,
    },
}

#[derive(Clone, Debug, PartialEq)]
pub enum Num {
    Int(PyInt),
    Float(f64),
}

impl Num {
    /// The value for an ordering test against a float bound (Python compares int and float
    /// exactly; a huge int only needs to land on the right side).
    pub fn as_f64(&self) -> f64 {
        match self {
            Num::Int(i) => i.to_f64().unwrap_or(if i.is_neg() {
                f64::NEG_INFINITY
            } else {
                f64::INFINITY
            }),
            Num::Float(f) => *f,
        }
    }

    /// `float(v)`.
    pub fn to_float(&self) -> Result<f64> {
        match self {
            Num::Int(i) => i
                .to_f64()
                .ok_or_else(|| Error::Overflow("int too large to convert to float".into())),
            Num::Float(f) => Ok(*f),
        }
    }
}

pub const EMU: &str = "pptx.util.Emu";
pub const CENTIPOINTS: &str = "pptx.util.Centipoints";

impl PyVal {
    pub fn emu(v: PyInt) -> PyVal {
        PyVal::Length { class: EMU, emu: v }
    }

    pub fn int(v: i128) -> PyVal {
        PyVal::Int(PyInt::Small(v))
    }

    /// `isinstance(v, (int, float))`.
    pub fn number(&self) -> Option<Num> {
        match self {
            PyVal::Float(f) => Some(Num::Float(*f)),
            _ => self.integral().map(Num::Int),
        }
    }

    /// `isinstance(v, numbers.Integral)`.
    pub fn integral(&self) -> Option<PyInt> {
        match self {
            PyVal::Bool(b) => Some(PyInt::Small(*b as i128)),
            PyVal::Int(i) => Some(i.clone()),
            PyVal::Length { emu, .. } => Some(emu.clone()),
            PyVal::Enum { member, .. } => Some(PyInt::Small(member.value as i128)),
            PyVal::IntSub { value, .. } => Some(value.clone()),
            _ => None,
        }
    }

    pub fn type_repr(&self) -> String {
        let builtin = match self {
            PyVal::None => "NoneType",
            PyVal::Bool(_) => "bool",
            PyVal::Int(_) => "int",
            PyVal::Float(_) => "float",
            PyVal::Str(_) => "str",
            PyVal::Tuple(_) => "tuple",
            PyVal::Length { class, .. } => return format!("<class '{class}'>"),
            PyVal::Enum { cls, .. } => return format!("<enum '{}'>", cls.name),
            PyVal::IntSub { type_repr, .. } | PyVal::Other { type_repr, .. } => {
                return type_repr.clone();
            }
        };
        format!("<class '{builtin}'>")
    }

    /// `str(value)`; an int over the interpreter's digit limit is the `ValueError` CPython raises.
    pub fn str(&self) -> Result<String> {
        Ok(match self {
            PyVal::Str(s) => s.clone(),
            PyVal::Enum { member, .. } => format!("{} ({})", member.name, member.value),
            PyVal::IntSub { str, .. } | PyVal::Other { str, .. } => str.get(Which::Str)?,
            _ => self.repr()?,
        })
    }

    /// `repr(value)`, with the same refusal.
    pub fn repr(&self) -> Result<String> {
        Ok(match self {
            PyVal::None => "None".into(),
            PyVal::Bool(b) => if *b { "True" } else { "False" }.into(),
            PyVal::Int(i) => int_text(i)?,
            PyVal::Float(f) => py_float_str(*f),
            PyVal::Str(s) => repr_str(s),
            PyVal::Tuple(items) => match &items[..] {
                [one] => format!("({},)", one.repr()?),
                _ => format!(
                    "({})",
                    items
                        .iter()
                        .map(PyVal::repr)
                        .collect::<Result<Vec<_>>>()?
                        .join(", ")
                ),
            },
            PyVal::Length { emu, .. } => int_text(emu)?,
            PyVal::Enum { cls, member } => {
                format!("<{}.{}: {}>", cls.name, member.name, member.value)
            }
            PyVal::IntSub { repr, .. } | PyVal::Other { repr, .. } => repr.get(Which::Repr)?,
        })
    }

    /// Python `==`.
    pub fn py_eq(&self, other: &PyVal) -> bool {
        if let (Some(a), Some(b)) = (self.number(), other.number()) {
            return match (a, b) {
                (Num::Int(x), Num::Int(y)) => x == y,
                (Num::Float(x), Num::Float(y)) => x == y,
                (Num::Int(i), Num::Float(f)) | (Num::Float(f), Num::Int(i)) => {
                    f.is_finite() && f.fract() == 0.0 && PyInt::from_f64_trunc(f) == i
                }
            };
        }
        match (self, other) {
            (PyVal::None, PyVal::None) => true,
            (PyVal::Str(a), PyVal::Str(b)) => a == b,
            (PyVal::Tuple(a), PyVal::Tuple(b)) => {
                a.len() == b.len() && a.iter().zip(b).all(|(x, y)| x.py_eq(y))
            }
            _ => false,
        }
    }
}

/// `template % value` for a template with exactly one `%s` or `%d`: a tuple supplies the
/// arguments, as in Python.
pub fn percent1(template: &str, value: &PyVal) -> Result<String> {
    let arg = match value {
        PyVal::Tuple(items) => match &items[..] {
            [] => return Err(Error::Type("not enough arguments for format string".into())),
            [one] => one,
            _ => {
                return Err(Error::Type(
                    "not all arguments converted during string formatting".into(),
                ));
            }
        },
        v => v,
    };
    let (i, conv) = template
        .match_indices('%')
        .find_map(|(i, _)| template[i + 1..].chars().next().map(|c| (i, c)))
        .ok_or_else(|| Error::Value("format template without a conversion".into()))?;
    let text = match conv {
        'd' => percent_d(arg)?,
        _ => arg.str()?,
    };
    Ok(format!("{}{}{}", &template[..i], text, &template[i + 2..]))
}

/// The text of an int in a message: CPython's own refusal when it has too many digits.
pub fn int_text(i: &PyInt) -> Result<String> {
    crate::py::int_to_str(i).map_err(Error::IntText)
}

/// `"%d" % v`.
pub fn percent_d(v: &PyVal) -> Result<String> {
    match v.number() {
        Some(Num::Int(i)) => int_text(&i),
        Some(Num::Float(f)) => int_text(&float_to_int(f)?),
        None => Err(Error::Type(format!(
            "%d format: a {}number is required, not {}",
            if crate::py::python_minor() >= 10 {
                "real "
            } else {
                ""
            },
            type_name(v)
        ))),
    }
}

fn type_name(v: &PyVal) -> String {
    if let PyVal::Other { tp_name, .. } = v {
        return tp_name.clone();
    }
    let r = v.type_repr();
    let inner = r
        .trim_start_matches("<class '")
        .trim_start_matches("<enum '")
        .trim_end_matches("'>");
    inner.rsplit('.').next().unwrap_or(inner).to_owned()
}

/// `int(f)` for a float.
pub fn float_to_int(f: f64) -> Result<PyInt> {
    if f.is_nan() {
        return Err(Error::Value("cannot convert float NaN to integer".into()));
    }
    if f.is_infinite() {
        return Err(Error::Overflow(
            "cannot convert float infinity to integer".into(),
        ));
    }
    Ok(PyInt::from_f64_trunc(f))
}

/// `int(round(f))` with Python's round-half-to-even.
pub fn round_to_int(f: f64) -> Result<PyInt> {
    float_to_int(f.round_ties_even())
}

/// Python `a % b` for floats: the result takes the sign of the divisor.
pub fn py_fmod(a: f64, b: f64) -> f64 {
    let r = a % b;
    if r != 0.0 && ((r < 0.0) != (b < 0.0)) {
        r + b
    } else if r == 0.0 {
        0.0f64.copysign(b)
    } else {
        r
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn t30b_212_percent_d_uses_tp_name_for_other_values() {
        let val = PyVal::Other {
            type_repr: "<class 'datetime.date'>".into(),
            repr: "datetime.date(2026, 1, 1)".into(),
            str: "2026-01-01".into(),
            tp_name: "datetime.date".into(),
            buffer: false,
        };
        let err = percent_d(&val).unwrap_err();
        assert!(
            err.to_string().ends_with("not datetime.date"),
            "unexpected error: {err}"
        );
    }
}
