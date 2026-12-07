//! Argument binding for a method whose arguments are all required, worded as CPython words the
//! errors of a Python `def`: the name counts `self`, and from 3.10 it is qualified.

use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyTuple};

pub(crate) fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

pub(crate) fn shown(py: Python<'_>, qualified: &str) -> String {
    if py.version_info() >= (3, 10) {
        qualified.to_owned()
    } else {
        qualified.rsplit('.').next().unwrap_or(qualified).to_owned()
    }
}

fn list(names: &[&str]) -> String {
    let quoted: Vec<String> = names.iter().map(|n| format!("'{n}'")).collect();
    match quoted.as_slice() {
        [one] => one.clone(),
        [a, b] => format!("{a} and {b}"),
        [init @ .., last] => format!("{}, and {last}", init.join(", ")),
        [] => String::new(),
    }
}

/// `names` are the parameters after `self`; the result holds one argument for each.
pub(crate) fn bind_required<'py>(
    qualified: &str,
    names: &[&str],
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Vec<Bound<'py, PyAny>>> {
    Ok(
        bind_with_defaults(qualified, names, names.len(), args, kwargs)?
            .into_iter()
            .flatten()
            .collect(),
    )
}

/// `bind_required` for a staticmethod: no parameter comes before `names`.
pub(crate) fn bind_static<'py>(
    qualified: &str,
    names: &[&str],
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Vec<Bound<'py, PyAny>>> {
    Ok(
        bind_with(None, qualified, names, names.len(), args, kwargs)?
            .into_iter()
            .flatten()
            .collect(),
    )
}

/// `bind_required` for a classmethod: `cls` comes before `names`.
pub(crate) fn bind_class<'py>(
    qualified: &str,
    names: &[&str],
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Vec<Bound<'py, PyAny>>> {
    Ok(
        bind_with(Some("cls"), qualified, names, names.len(), args, kwargs)?
            .into_iter()
            .flatten()
            .collect(),
    )
}

/// `bind_with_defaults` for a classmethod: `cls` comes before `names`.
pub(crate) fn bind_class_with_defaults<'py>(
    qualified: &str,
    names: &[&str],
    required: usize,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Vec<Option<Bound<'py, PyAny>>>> {
    bind_with(Some("cls"), qualified, names, required, args, kwargs)
}

/// `names` are the parameters after `self` (or `cls`), the first `required` of them without a
/// default; the result holds each argument that was given.
pub(crate) fn bind_with_defaults<'py>(
    qualified: &str,
    names: &[&str],
    required: usize,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Vec<Option<Bound<'py, PyAny>>>> {
    bind_with(Some("self"), qualified, names, required, args, kwargs)
}

/// The binding of a call to a function whose first parameter is `lead` (none for a
/// staticmethod) followed by `names`.
pub(crate) fn bind_with<'py>(
    lead: Option<&str>,
    qualified: &str,
    names: &[&str],
    required: usize,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Vec<Option<Bound<'py, PyAny>>>> {
    let py = args.py();
    let first = usize::from(lead.is_some());
    let name = shown(py, qualified);
    let mut given: Vec<Option<Bound<'py, PyAny>>> = vec![None; names.len()];
    for (slot, v) in given.iter_mut().zip(args.iter()) {
        *slot = Some(v);
    }
    if let Some(kw) = kwargs {
        for (k, v) in kw.iter() {
            let s = k
                .cast::<pyo3::types::PyString>()
                .map_err(|_| PyTypeError::new_err("keywords must be strings"))?;
            if let Some(lead) = lead
                && k.eq(pyo3::types::PyString::new(py, lead))?
            {
                return Err(PyTypeError::new_err(format!(
                    "{name}() got multiple values for argument '{lead}'"
                )));
            }
            let mut matched = None;
            for (i, parameter) in names.iter().enumerate() {
                if k.eq(pyo3::types::PyString::new(py, parameter))? {
                    matched = Some(i);
                    break;
                }
            }
            if let Some(i) = matched {
                if i >= args.len() {
                    given[i] = Some(v);
                } else {
                    return Err(PyTypeError::new_err(format!(
                        "{name}() got multiple values for argument '{}'",
                        names[i]
                    )));
                }
                continue;
            }
            let key = match s.to_cow() {
                Ok(cow) => cow,
                Err(_) => {
                    let prefix = pyo3::types::PyString::new(
                        py,
                        &format!("{name}() got an unexpected keyword argument '"),
                    );
                    let parts = PyTuple::new(
                        py,
                        [
                            prefix.as_any(),
                            s.as_any(),
                            pyo3::types::PyString::new(py, "'").as_any(),
                        ],
                    )?;
                    let msg = pyo3::types::PyString::new(py, "").call_method1("join", (parts,))?;
                    return Err(PyTypeError::new_err((msg.unbind(),)));
                }
            };
            let hint = match suggestion(lead, names, key.as_ref()) {
                Some(s) if py.version_info() >= (3, 13) => {
                    format!(". Did you mean '{s}'?")
                }
                _ => String::new(),
            };
            return Err(PyTypeError::new_err(format!(
                "{name}() got an unexpected keyword argument '{key}'{hint}"
            )));
        }
    }
    if args.len() > names.len() {
        let takes = if required < names.len() {
            format!(
                "from {} to {} positional arguments",
                required + first,
                names.len() + first
            )
        } else if names.len() + first == 1 {
            "1 positional argument".to_owned()
        } else {
            format!("{} positional arguments", names.len() + first)
        };
        let given_count = args.len() + first;
        let were = if given_count == 1 { "was" } else { "were" };
        return Err(PyTypeError::new_err(format!(
            "{name}() takes {takes} but {given_count} {were} given"
        )));
    }
    let missing: Vec<&str> = names
        .iter()
        .zip(&given)
        .take(required)
        .filter(|(_, g)| g.is_none())
        .map(|(n, _)| *n)
        .collect();
    if !missing.is_empty() {
        let noun = if missing.len() == 1 {
            "argument"
        } else {
            "arguments"
        };
        return Err(PyTypeError::new_err(format!(
            "{name}() missing {} required positional {noun}: {}",
            missing.len(),
            list(&missing)
        )));
    }
    Ok(given)
}

const MOVE_COST: usize = 2;
const CASE_COST: usize = 1;
const MAX_STRING_SIZE: usize = 40;

fn substitution_cost(a: u8, b: u8) -> usize {
    if a == b {
        0
    } else if a.eq_ignore_ascii_case(&b) {
        CASE_COST
    } else {
        MOVE_COST
    }
}

/// CPython's `levenshtein_distance` of `Python/suggestions.c`.
fn levenshtein(a: &[u8], b: &[u8], max_cost: usize) -> usize {
    if a == b {
        return 0;
    }
    let (mut a, mut b) = (a, b);
    while let (Some(x), Some(y)) = (a.first(), b.first()) {
        if x != y {
            break;
        }
        a = &a[1..];
        b = &b[1..];
    }
    while let (Some(x), Some(y)) = (a.last(), b.last()) {
        if x != y {
            break;
        }
        a = &a[..a.len() - 1];
        b = &b[..b.len() - 1];
    }
    if a.is_empty() || b.is_empty() {
        return (a.len() + b.len()) * MOVE_COST;
    }
    if a.len() > MAX_STRING_SIZE || b.len() > MAX_STRING_SIZE {
        return max_cost + 1;
    }
    if b.len() < a.len() {
        std::mem::swap(&mut a, &mut b);
    }
    if (b.len() - a.len()) * MOVE_COST > max_cost {
        return max_cost + 1;
    }
    let mut buffer: Vec<usize> = (0..a.len()).map(|i| (i + 1) * MOVE_COST).collect();
    let mut result = 0;
    for (b_index, &code) in b.iter().enumerate() {
        let mut distance = b_index * MOVE_COST;
        result = distance;
        let mut minimum = usize::MAX;
        for (index, &ch) in a.iter().enumerate() {
            let substitute = distance + substitution_cost(code, ch);
            distance = buffer[index];
            let insert_delete = result.min(distance) + MOVE_COST;
            result = insert_delete.min(substitute);
            buffer[index] = result;
            minimum = minimum.min(result);
        }
        if minimum > max_cost {
            return max_cost + 1;
        }
    }
    result
}

/// The name `_Py_CalculateSuggestions` offers for the keyword `name` among the parameters of a
/// method (`self` counts as one).
pub(crate) fn suggestion(lead: Option<&str>, names: &[&str], name: &str) -> Option<String> {
    let mut best: Option<(&str, usize)> = None;
    for item in lead.into_iter().chain(names.iter().copied()) {
        if item == name {
            continue;
        }
        let mut max_distance = (name.len() + item.len() + 3) * MOVE_COST / 6;
        if let Some((_, d)) = best {
            max_distance = max_distance.min(d.saturating_sub(1));
        }
        let current = levenshtein(name.as_bytes(), item.as_bytes(), max_distance);
        if current > max_distance {
            continue;
        }
        if best.is_none_or(|(_, d)| current < d) {
            best = Some((item, current));
        }
    }
    best.map(|(s, _)| s.to_owned())
}

static UNPACKERS: PyOnceLock<[Py<PyAny>; 3]> = PyOnceLock::new();

fn unpackers(py: Python<'_>) -> PyResult<&'static [Py<PyAny>; 3]> {
    if let Some(cached) = UNPACKERS.get(py) {
        return Ok(cached);
    }
    let module = crate::kit::source::module(
        py,
        c"def unpack2(item):\n    x, y = item\n    return x, y\n\n\ndef unpack3(item):\n    x, y, z = item\n    return x, y, z\n\n\ndef unpack4(item):\n    w, x, y, z = item\n    return w, x, y, z\n",
        c"rusty_pptx/args.rs",
        c"_unpack",
    )?;
    let built = [
        module.getattr("unpack2")?.unbind(),
        module.getattr("unpack3")?.unbind(),
        module.getattr("unpack4")?.unbind(),
    ];
    let _ = UNPACKERS.set(py, built);
    UNPACKERS
        .get(py)
        .ok_or_else(|| pyo3::exceptions::PyRuntimeError::new_err("unpackers not initialized"))
}

/// `x, y = item`, run by the interpreter itself: it reads at most three items and words every
/// failure as the running CPython does.
pub(crate) fn unpack2<'py>(
    item: &Bound<'py, PyAny>,
) -> PyResult<(Bound<'py, PyAny>, Bound<'py, PyAny>)> {
    let py = item.py();
    let got = unpackers(py)?[0]
        .bind(py)
        .call1((item,))?
        .cast_into::<PyTuple>()?;
    Ok((got.get_item(0)?, got.get_item(1)?))
}

/// `x, y, z = item`, run by the interpreter itself: it reads at most four items.
pub(crate) fn unpack3<'py>(
    item: &Bound<'py, PyAny>,
) -> PyResult<(Bound<'py, PyAny>, Bound<'py, PyAny>, Bound<'py, PyAny>)> {
    let py = item.py();
    let got = unpackers(py)?[1]
        .bind(py)
        .call1((item,))?
        .cast_into::<PyTuple>()?;
    Ok((got.get_item(0)?, got.get_item(1)?, got.get_item(2)?))
}

/// `w, x, y, z = item`, run by the interpreter itself.
pub(crate) fn unpack4<'py>(item: &Bound<'py, PyAny>) -> PyResult<[Bound<'py, PyAny>; 4]> {
    let py = item.py();
    let got = unpackers(py)?[2]
        .bind(py)
        .call1((item,))?
        .cast_into::<PyTuple>()?;
    Ok([
        got.get_item(0)?,
        got.get_item(1)?,
        got.get_item(2)?,
        got.get_item(3)?,
    ])
}
