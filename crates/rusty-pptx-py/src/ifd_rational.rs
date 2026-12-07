//! `PIL.TiffImagePlugin.IFDRational`: a rational where 0/0 is legal. A zero denominator is stored
//! as NaN, anything else as a `fractions.Fraction`; the numeric protocol is delegated to that
//! value, as Pillow's class does.

use crate::kit::{self, GcRefs};
use parking_lot::Mutex;
use pyo3::exceptions::PyAttributeError;
use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::pyclass::CompareOp;
use pyo3::types::{PyFloat, PyTuple};

#[derive(GcRefs)]
struct Parts {
    numerator: Py<PyAny>,
    denominator: Py<PyAny>,
    val: Py<PyAny>,
}

/// Implements a rational class where 0/0 is a legal value to match the in the wild use of exif
/// rationals.
#[kit::pyclass(name = "_IFDRational", module = "rusty_pptx._native", subclass, frozen)]
pub struct IfdRational {
    parts: Mutex<Option<Parts>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

fn builtin<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("builtins")?.getattr(name)
}

fn fraction_class(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    py.import("fractions")?.getattr("Fraction")
}

impl IfdRational {
    fn get(&self, py: Python<'_>) -> PyResult<(Py<PyAny>, Py<PyAny>, Py<PyAny>)> {
        match &*self.parts.lock() {
            Some(p) => Ok((
                p.numerator.clone_ref(py),
                p.denominator.clone_ref(py),
                p.val.clone_ref(py),
            )),
            None => Err(PyAttributeError::new_err("IFDRational is cleared")),
        }
    }

    fn val<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(self.get(py)?.2.into_bound(py))
    }

    fn delegate<'py>(
        &self,
        py: Python<'py>,
        name: &str,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        self.val(py)?.getattr(name)?.call1(args)
    }
}

/// The `TypeError` CPython raises for a Python function `qualname(self, *params)` called with
/// the wrong number of positional arguments.
fn arity(qualname: &str, params: &[&str], args: &Bound<'_, PyTuple>) -> PyResult<()> {
    let qualname = if args.py().version_info() >= (3, 10) {
        qualname
    } else {
        qualname.rsplit('.').next().unwrap_or(qualname)
    };
    let given = args.len();
    let wanted = params.len();
    if given < wanted {
        let missing: Vec<String> = params[given..].iter().map(|p| format!("'{p}'")).collect();
        let list = match missing.as_slice() {
            [one] => one.clone(),
            [first, last] => format!("{first} and {last}"),
            [head @ .., last] => format!("{}, and {last}", head.join(", ")),
            [] => unreachable!(),
        };
        let noun = if missing.len() == 1 {
            "argument"
        } else {
            "arguments"
        };
        return Err(PyTypeError::new_err(format!(
            "{qualname}() missing {} required positional {noun}: {list}",
            missing.len()
        )));
    }
    if given > wanted {
        let takes = wanted + 1;
        let noun = if takes == 1 { "argument" } else { "arguments" };
        let verb = if given + 1 == 1 { "was" } else { "were" };
        return Err(PyTypeError::new_err(format!(
            "{qualname}() takes {takes} positional {noun} but {} {verb} given",
            given + 1
        )));
    }
    Ok(())
}

#[guard_macros::guarded_methods]
#[kit::pymethods("PIL.TiffImagePlugin.IFDRational", gc)]
impl IfdRational {
    #[new]
    #[pyo3(signature = (value, denominator=None))]
    fn new(
        py: Python<'_>,
        value: &Bound<'_, PyAny>,
        denominator: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        let one = 1i64.into_pyobject(py)?.into_any();
        let denominator = denominator.unwrap_or(&one);
        if let Ok(other) = value.cast::<IfdRational>() {
            let (n, d, v) = other.get().get(py)?;
            return Ok(IfdRational {
                written: crate::kit::gc::Written::new(),
                parts: Mutex::new(Some(Parts {
                    numerator: other.getattr("numerator").map_or(n, Bound::unbind),
                    denominator: other.getattr("denominator").map_or(d, Bound::unbind),
                    val: v,
                })),
            });
        }
        let fraction = fraction_class(py)?;
        let (numerator, stored) = if value.is_instance(&fraction)? {
            (value.getattr("numerator")?, value.getattr("denominator")?)
        } else {
            (value.clone(), denominator.clone())
        };
        let val = if denominator.eq(0)? {
            PyFloat::new(py, f64::NAN).into_any()
        } else if denominator.eq(1)? {
            fraction.call1((value,))?
        } else {
            let as_int = builtin(py, "int")?.call1((value,))?;
            if as_int.eq(value)? {
                fraction.call1((as_int, denominator))?
            } else {
                fraction.call1((value.div(denominator)?,))?
            }
        };
        Ok(IfdRational {
            written: crate::kit::gc::Written::new(),
            parts: Mutex::new(Some(Parts {
                numerator: numerator.unbind(),
                denominator: stored.unbind(),
                val: val.unbind(),
            })),
        })
    }

    #[pyo3(signature = (*args))]
    fn _delegate_add<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__add__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_radd<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__radd__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_sub<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__sub__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_rsub<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__rsub__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_mul<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__mul__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_rmul<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__rmul__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_truediv<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__truediv__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_rtruediv<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__rtruediv__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_floordiv<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__floordiv__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_rfloordiv<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__rfloordiv__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_mod<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__mod__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_rmod<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__rmod__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_pow<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__pow__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_rpow<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__rpow__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_pos<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__pos__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_neg<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__neg__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_abs<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__abs__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_trunc<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__trunc__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_lt<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__lt__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_gt<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__gt__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_le<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__le__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_ge<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__ge__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_bool<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__bool__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_ceil<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__ceil__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_floor<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__floor__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_round<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__round__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_float<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__float__", args)
    }

    #[pyo3(signature = (*args))]
    fn _delegate_int<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.get().delegate(slf.py(), "__int__", args)
    }

    #[getter]
    fn numerator(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self.get(py)?.0)
    }

    #[getter]
    fn denominator(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self.get(py)?.1)
    }

    fn limit_rational<'py>(
        slf: &Bound<'py, Self>,
        max_denominator: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let (numerator, denominator, val) = slf.get().get(py)?;
        let (numerator, denominator) = (numerator.into_bound(py), denominator.into_bound(py));
        if denominator.eq(0)? {
            return PyTuple::new(py, [numerator, denominator]);
        }
        let val = val.into_bound(py);
        if !val.is_instance(&fraction_class(py)?)? {
            return Err(pyo3::exceptions::PyAssertionError::new_err(()));
        }
        let limited = val.call_method1("limit_denominator", (max_denominator,))?;
        PyTuple::new(
            py,
            [
                limited.getattr("numerator")?,
                limited.getattr("denominator")?,
            ],
        )
    }

    #[pyo3(signature = (*args))]
    fn _repr<'py>(slf: &Bound<'py, Self>, args: &Bound<'py, PyTuple>) -> PyResult<String> {
        arity("IFDRational.__repr__", &[], args)?;
        let py = slf.py();
        let float = builtin(py, "float")?.call1((slf.get().val(py)?,))?;
        builtin(py, "str")?.call1((float,))?.extract()
    }

    #[pyo3(signature = (*args))]
    fn _hash<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
    ) -> PyResult<Bound<'py, PyAny>> {
        arity("IFDRational.__hash__", &[], args)?;
        slf.get().val(slf.py())?.call_method0("__hash__")
    }

    #[pyo3(signature = (*args))]
    fn _eq<'py>(slf: &Bound<'py, Self>, args: &Bound<'py, PyTuple>) -> PyResult<Bound<'py, PyAny>> {
        arity("IFDRational.__eq__", &["other"], args)?;
        let py = slf.py();
        let mut val = slf.get().val(py)?;
        let mut other = args.get_item(0)?;
        if let Ok(rational) = other.cast::<IfdRational>() {
            other = rational.get().val(py)?;
        }
        if other.is_instance_of::<PyFloat>() {
            val = builtin(py, "float")?.call1((val,))?;
        }
        val.rich_compare(other, CompareOp::Eq)
    }

    fn __reduce__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let (numerator, denominator, _) = slf.get().get(py)?;
        PyTuple::new(
            py,
            [
                slf.get_type().into_any(),
                PyTuple::new(py, [numerator, denominator])?.into_any(),
            ],
        )
    }
}

/// Pillow's `IFDRational(n, d)`. Without Pillow, a value of
/// `rusty_pptx._foreign.IFDRational` (this class plus `numbers.Rational`, whose mixin methods
/// are then its own).
pub(crate) fn from_ratio<'py>(py: Python<'py>, n: i128, d: i128) -> PyResult<Bound<'py, PyAny>> {
    crate::errors::Foreign::IfdRational.class(py)?.call1((n, d))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<IfdRational>(m)
}
