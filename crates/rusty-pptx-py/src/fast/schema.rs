//! The types a restored FAST object's fields are checked against: the ledger's, as constants.
//! `schema_table.rs` is generated from `contracts/fast.json`.

use std::fmt;

use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyFloat, PyInt, PyString, PyTuple};

#[derive(Clone, Copy)]
pub(crate) enum Ty {
    Int,
    Bool,
    Float,
    Str,
    Datetime,
    None,
    Opt(&'static Ty),
    Tuple(&'static Ty),
    Fixed(&'static [Ty]),
    Union(&'static [Ty]),
    Choice(&'static [&'static str]),
    Class(&'static str),
}

// No field has a restore default at version 1; the first additive one uses these.
#[allow(dead_code)]
#[derive(Clone, Copy)]
pub(crate) enum Default {
    None,
    Empty,
    False,
    Zero,
}

impl Default {
    pub(super) fn value<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(match self {
            Default::None => py.None().into_bound(py),
            Default::Empty => PyTuple::empty(py).into_any(),
            Default::False => PyBool::new(py, false).to_owned().into_any(),
            Default::Zero => 0_i64.into_pyobject(py)?.into_any(),
        })
    }
}

pub(crate) struct FieldSpec {
    pub(crate) name: &'static str,
    pub ty: Ty,
    pub default: Option<Default>,
}

pub(crate) struct ClassSpec {
    pub(crate) name: &'static str,
    pub fields: &'static [FieldSpec],
}

impl fmt::Display for Ty {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let list = |f: &mut fmt::Formatter<'_>, items: &[Ty], sep: &str| {
            for (at, item) in items.iter().enumerate() {
                if at > 0 {
                    f.write_str(sep)?;
                }
                write!(f, "{item}")?;
            }
            Ok(())
        };
        match self {
            Ty::Int => f.write_str("int"),
            Ty::Bool => f.write_str("bool"),
            Ty::Float => f.write_str("float"),
            Ty::Str => f.write_str("str"),
            Ty::Datetime => f.write_str("naive datetime"),
            Ty::None => f.write_str("None"),
            Ty::Opt(inner) => write!(f, "{inner} | None"),
            Ty::Tuple(item) => write!(f, "tuple[{item}, ...]"),
            Ty::Fixed(items) => {
                f.write_str("tuple[")?;
                list(f, items, ", ")?;
                f.write_str("]")
            }
            Ty::Union(items) => list(f, items, " | "),
            Ty::Choice(values) => write!(f, "one of {values:?}"),
            Ty::Class(name) => f.write_str(name),
        }
    }
}

fn datetime_type(py: Python<'_>) -> PyResult<&Bound<'_, PyAny>> {
    static TYPE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
    Ok(TYPE
        .get_or_try_init(py, || {
            Ok::<_, PyErr>(py.import("datetime")?.getattr("datetime")?.unbind())
        })?
        .bind(py))
}

/// Whether `obj` is exactly a value of `ty`: exact builtin types (never a subclass, never a `bool`
/// for an `int`), a naive datetime, and exactly the class of a FAST class.
pub(super) fn matches(py: Python<'_>, obj: &Bound<'_, PyAny>, ty: &Ty) -> bool {
    match ty {
        Ty::Int => obj.is_exact_instance_of::<PyInt>(),
        Ty::Bool => obj.is_exact_instance_of::<PyBool>(),
        Ty::Float => obj.is_exact_instance_of::<PyFloat>(),
        Ty::Str => obj.is_exact_instance_of::<PyString>(),
        // Naive only, as the parse makes them: a `tzinfo` is shared and may be mutable.
        Ty::Datetime => {
            datetime_type(py).is_ok_and(|t| obj.get_type().is(t))
                && obj.getattr("tzinfo").is_ok_and(|zone| zone.is_none())
        }
        Ty::None => obj.is_none(),
        Ty::Opt(inner) => obj.is_none() || matches(py, obj, inner),
        Ty::Tuple(item) => obj
            .cast_exact::<PyTuple>()
            .is_ok_and(|items| items.iter().all(|i| matches(py, &i, item))),
        Ty::Fixed(slots) => obj.cast_exact::<PyTuple>().is_ok_and(|items| {
            items.len() == slots.len()
                && items
                    .iter()
                    .zip(slots.iter())
                    .all(|(i, slot)| matches(py, &i, slot))
        }),
        Ty::Union(members) => members.iter().any(|m| matches(py, obj, m)),
        Ty::Choice(values) => obj
            .cast_exact::<PyString>()
            .is_ok_and(|s| s.to_cow().is_ok_and(|s| values.iter().any(|v| *v == &*s))),
        Ty::Class(name) => super::native_class(py, name).is_some_and(|c| obj.get_type().is(&c)),
    }
}
