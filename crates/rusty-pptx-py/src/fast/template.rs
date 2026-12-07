//! `fast.fill_template`: a path-to-path template fill that rewrites only the members it changes.

use std::collections::HashMap;

use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};
use rusty_pptx_core::fast::template::{
    ChartData, ChartSeries, Data, Field as Slot, FillReport as Filled, Missing, Num, Record,
    TemplateError, Value, plan_fill,
};
use rusty_pptx_core::opc::Seek;

use super::edit::{Fail, destination, fast_fail, mapping_class, raise, save, with_archive};
use super::{Field, Get, Input, classify};
use crate::kit;
use crate::zipmode::zip_mode;

fast_class!(
    FillReport,
    "FastFillReport",
    {
        replacements: i64,
        row_templates_expanded: i64,
        rows_inserted: i64,
        charts_updated: i64,
        missing_keys: Py<PyTuple>,
        changed_parts: Py<PyTuple>,
    },
    |s, _py| format!(
        "<rusty_pptx.fast.FillReport replacements={} rows_inserted={} charts_updated={}>",
        s.replacements, s.rows_inserted, s.charts_updated
    )
);

fn kind_of(value: &Bound<'_, PyAny>) -> String {
    value
        .get_type()
        .name()
        .map_or_else(|_| "an object".to_owned(), |n| n.to_string())
}

fn is_mapping(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    value.is_instance(mapping_class(value.py())?)
}

fn text_of(value: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
    match value.cast::<PyString>() {
        Ok(s) => Ok(Some(s.to_cow()?.into_owned())),
        Err(_) => Ok(None),
    }
}

fn key_of(key: &Bound<'_, PyAny>, what: &str) -> PyResult<String> {
    text_of(key)?.ok_or_else(|| PyTypeError::new_err(format!("{what} keys must be str")))
}

fn items<'py>(
    mapping: &Bound<'py, PyAny>,
) -> PyResult<Vec<(Bound<'py, PyAny>, Bound<'py, PyAny>)>> {
    let mut out = Vec::new();
    for item in mapping.call_method0("items")?.try_iter()? {
        let (key, value): (Bound<'_, PyAny>, Bound<'_, PyAny>) = item?.extract()?;
        out.push((key, value));
    }
    Ok(out)
}

fn sequence<'py>(value: &Bound<'py, PyAny>) -> Option<Vec<Bound<'py, PyAny>>> {
    if let Ok(list) = value.cast::<PyList>() {
        return Some(list.iter().collect());
    }
    value
        .cast::<PyTuple>()
        .ok()
        .map(|tuple| tuple.iter().collect())
}

fn record(item: &Bound<'_, PyAny>) -> PyResult<Option<Record>> {
    if !is_mapping(item)? {
        return Ok(None);
    }
    let mut out = HashMap::new();
    for (key, value) in items(item)? {
        let field = match text_of(&value)? {
            Some(text) => Slot::Text(text),
            None => Slot::Other(kind_of(&value)),
        };
        out.insert(key_of(&key, "record")?, field);
    }
    Ok(Some(out))
}

fn number(value: &Bound<'_, PyAny>) -> PyResult<Option<Num>> {
    if value.is_none() {
        return Ok(None);
    }
    if value.is_instance_of::<PyBool>() {
        return Err(PyTypeError::new_err(
            "a chart value must be a number or None",
        ));
    }
    if value.is_instance_of::<PyInt>() {
        let inexact = || {
            PyValueError::new_err("an integer chart value must be exactly representable as a float")
        };
        let float = value.extract::<f64>().map_err(|_| inexact())?;
        // Python compares an int with a float exactly
        if !value.eq(float)? {
            return Err(inexact());
        }
        return Ok(Some(Num::Int(float)));
    }
    if value.is_instance_of::<PyFloat>() {
        return Ok(Some(Num::Float(value.extract::<f64>()?)));
    }
    Err(PyTypeError::new_err(format!(
        "a chart value must be a number or None, got {}",
        kind_of(value)
    )))
}

fn strings(value: &Bound<'_, PyAny>, what: &str) -> PyResult<Vec<String>> {
    let items = sequence(value)
        .ok_or_else(|| PyTypeError::new_err(format!("{what} must be a list of str")))?;
    items
        .iter()
        .map(|item| {
            text_of(item)?
                .ok_or_else(|| PyTypeError::new_err(format!("{what} must be a list of str")))
        })
        .collect()
}

fn chart(mapping: &Bound<'_, PyAny>) -> PyResult<Option<ChartData>> {
    let (mut categories, mut series) = (None, None);
    for (key, value) in items(mapping)? {
        match text_of(&key)?.as_deref() {
            Some("categories") => categories = Some(value),
            Some("series") => series = Some(value),
            _ => {}
        }
    }
    let (Some(categories), Some(series)) = (categories, series) else {
        return Ok(None);
    };
    let categories = strings(&categories, "chart categories")?;
    let list = sequence(&series)
        .ok_or_else(|| PyTypeError::new_err("chart series must be a list of mappings"))?;
    let mut out = Vec::with_capacity(list.len());
    for entry in &list {
        if !is_mapping(entry)? {
            return Err(PyTypeError::new_err(
                "chart series must be a list of mappings",
            ));
        }
        let (mut name, mut values) = (None, None);
        for (key, value) in items(entry)? {
            match text_of(&key)?.as_deref() {
                Some("name") => name = Some(value),
                Some("values") => values = Some(value),
                _ => {}
            }
        }
        let name = name
            .and_then(|n| text_of(&n).transpose())
            .transpose()?
            .ok_or_else(|| PyTypeError::new_err("a chart series needs a str name"))?;
        let values = values
            .as_ref()
            .and_then(sequence)
            .ok_or_else(|| PyTypeError::new_err("a chart series needs a list of values"))?;
        out.push(ChartSeries {
            name,
            values: values.iter().map(number).collect::<PyResult<Vec<_>>>()?,
        });
    }
    ChartData::new(categories, out)
        .map(Some)
        .map_err(PyValueError::new_err)
}

fn value_of(value: &Bound<'_, PyAny>) -> PyResult<Value> {
    if let Some(text) = text_of(value)? {
        return Ok(Value::Text(text));
    }
    if let Some(list) = sequence(value) {
        let mut rows = Vec::with_capacity(list.len());
        for item in &list {
            match record(item)? {
                Some(row) => rows.push(row),
                None => return Ok(Value::Other(format!("a list holding {}", kind_of(item)))),
            }
        }
        return Ok(Value::Rows(rows));
    }
    if is_mapping(value)? {
        return Ok(match chart(value)? {
            Some(chart) => Value::Chart(chart),
            None => Value::Other("a mapping that is not chart data".to_owned()),
        });
    }
    Ok(Value::Other(kind_of(value)))
}

fn convert(data: &Bound<'_, PyAny>) -> PyResult<Data> {
    if !is_mapping(data)? {
        return Err(PyTypeError::new_err("data must be a Mapping with str keys"));
    }
    let mut out = HashMap::new();
    for (key, value) in items(data)? {
        out.insert(key_of(&key, "data")?, value_of(&value)?);
    }
    Ok(out)
}

fn missing_of(mode: &str) -> PyResult<Missing> {
    match mode {
        "error" => Ok(Missing::Error),
        "keep" => Ok(Missing::Keep),
        "empty" => Ok(Missing::Empty),
        other => Err(PyValueError::new_err(format!(
            "missing must be 'error', 'keep' or 'empty', got {other:?}"
        ))),
    }
}

fn template_fail(error: TemplateError, path: &str) -> Fail {
    match error {
        TemplateError::Missing { key, location } => Fail::Key { key, location },
        TemplateError::Type(message) => Fail::Type(message),
        TemplateError::Value(message) => Fail::Value(message),
        TemplateError::Fast(error) => fast_fail(error, path),
    }
}

fn report_object(py: Python<'_>, report: Filled) -> PyResult<Py<FillReport>> {
    let object = FillReport {
        replacements: report.replacements as i64,
        row_templates_expanded: report.row_templates_expanded as i64,
        rows_inserted: report.rows_inserted as i64,
        charts_updated: report.charts_updated as i64,
        missing_keys: PyTuple::new(py, &report.missing_keys)?.unbind(),
        changed_parts: PyTuple::new(py, &report.changed_parts)?.unbind(),
    };
    Ok(kit::new(py, object)?.unbind())
}

/// `rusty_pptx.fast.fill_template`. TODO(docs): docstring. A prototype row with an extension
/// identity (`a16:rowId`) takes at most one record; more raise `ParseError`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "fill_template", signature = (template, dst, data, *, missing="error"))]
pub(crate) fn fast_fill_template(
    template: &Bound<'_, PyAny>,
    dst: &Bound<'_, PyAny>,
    data: &Bound<'_, PyAny>,
    missing: &str,
) -> PyResult<Py<FillReport>> {
    let py = template.py();
    let missing = missing_of(missing)?;
    let data = convert(data)?;
    let dst = destination(dst)?;
    let input: Input<'_> = classify(template)?;
    let (seek, src_path) = match &input {
        Input::Path(path) => (Seek::File, path.to_string_lossy().into_owned()),
        _ => (Seek::Memory, String::new()),
    };
    let zip = zip_mode(py, seek)?;
    let report = py
        .detach(|| {
            with_archive(input, zip, |archive| {
                let (plan, report) =
                    plan_fill(archive, &data, missing).map_err(|e| template_fail(e, &src_path))?;
                save(archive, &plan, &dst)?;
                Ok(report)
            })
        })
        .map_err(|fail| raise(py, fail))?;
    report_object(py, report)
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<FillReport>(m)?;
    super::plain::<FillReport>(m, "FillReport")?;
    kit::register_function_as(m, "_fast_fill_template", fast_fill_template_kit)
}
