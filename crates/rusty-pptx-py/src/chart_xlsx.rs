//! `pptx.chart.xlsx`: the workbook writers, which lay out a chart data object's worksheet, answer
//! for its ranges, and write it through the core's XlsxWriter model.
//!
//! A writer whose XlsxWriter-facing members are replaced runs python-pptx's own route instead:
//! XlsxWriter's `Workbook` handed to the members as upstream hands it.
//! Otherwise the writer follows python-pptx's `_populate_worksheet` step for step: it reads each public
//! attribute of the chart data where python-pptx reads it, converts each value the way
//! XlsxWriter's `Worksheet._write` dispatches it, and writes the cell into the core's workbook
//! before the next read, so the first failure is the one python-pptx raises. Errors XlsxWriter
//! raises only when the workbook is closed wait until the core has closed it.

use std::collections::BTreeMap;

use crate::kit::{self};
use crate::locks::put;
use crate::slide::with_context;
use parking_lot::Mutex;
use pyo3::exceptions::{
    PyAttributeError, PyNotImplementedError, PyRuntimeError, PyTypeError, PyValueError,
};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyBool, PyBytes, PyDict, PyFloat, PyInt, PyModule, PyString, PySuper, PyTuple, PyType,
};
use rusty_pptx_core::chart::xlsx::{
    CharClass, FormatId, NumFormat, TIMEZONE_ERROR, UrlData, Value, Workbook, column_reference,
};
use rusty_pptx_core::error::Error;

use crate::convert::{percent_format, upstream_type_str};
use crate::errors::to_py_err;

static DECIMAL: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static FRACTION: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static DATETIME: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static DATE: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static TIME: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static TIMEDELTA: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static WORKSHEET_WARNING_REGISTRY: PyOnceLock<Py<PyDict>> = PyOnceLock::new();

fn warn_worksheet(py: Python<'_>, message: String, status: i32) -> PyResult<()> {
    let module = match py.import("xlsxwriter.worksheet") {
        Ok(module) => Some(module.into_any()),
        Err(error)
            if error.is_instance_of::<pyo3::exceptions::PyModuleNotFoundError>(py)
                && error.value(py).getattr("name")?.eq("xlsxwriter")? =>
        {
            None
        }
        Err(error) => return Err(error),
    };
    let fallback = WORKSHEET_WARNING_REGISTRY
        .get_or_try_init(py, || Ok::<_, PyErr>(PyDict::new(py).unbind()))?;
    let (filename, registry) = if let Some(module) = module {
        let globals = module.getattr("__dict__")?;
        let registry =
            globals.call_method1("setdefault", ("__warningregistry__", PyDict::new(py)))?;
        (module.getattr("__file__")?, registry)
    } else {
        (
            PyString::new(py, "xlsxwriter/worksheet.py").into_any(),
            fallback.bind(py).clone().into_any(),
        )
    };
    let kwargs = PyDict::new(py);
    kwargs.set_item("module", "xlsxwriter.worksheet")?;
    kwargs.set_item("registry", registry)?;
    py.import("warnings")?.call_method(
        "warn_explicit",
        (
            message,
            py.get_type::<pyo3::exceptions::PyUserWarning>(),
            filename,
            if status == -3 { 1401 } else { 1419 },
        ),
        Some(&kwargs),
    )?;
    Ok(())
}

fn class<'py>(
    cell: &'static PyOnceLock<Py<PyType>>,
    py: Python<'py>,
    module: &str,
    name: &str,
) -> PyResult<&'py Bound<'py, PyType>> {
    cell.import(py, module, name)
}

fn fail(e: PyErr) -> Value {
    Value::Fail(Error::External(Box::new(e)))
}

enum Kind {
    Datetime,
    Date,
    Time,
    Timedelta,
}

/// `Worksheet._write`'s dispatch: the cell value XlsxWriter would store for `token`, plus whether
/// the numeric object must be formatted with `format(token, ".16G")` at workbook close time.
fn to_value(token: &Bound<'_, PyAny>, deferred: &mut Deferred) -> PyResult<(Value, bool)> {
    let py = token.py();
    if token.is_none() {
        return Ok((Value::Blank, false));
    }
    if token.is_exact_instance_of::<PyBool>() {
        return Ok((Value::Bool(token.is_truthy()?), false));
    }
    let decimal = class(&DECIMAL, py, "decimal", "Decimal")?;
    let fraction = class(&FRACTION, py, "fractions", "Fraction")?;
    if token.is_exact_instance_of::<PyFloat>()
        || token.is_exact_instance_of::<PyInt>()
        || token.is_exact_instance(decimal)
        || token.is_exact_instance(fraction)
    {
        return number(token, decimal, fraction);
    }
    if token.is_exact_instance_of::<PyString>() {
        return Ok((string(token, deferred)?, false));
    }
    if let Some(kind) = datetime_kind(token)? {
        return Ok((datetime(token, kind)?, false));
    }
    if token.is_instance_of::<PyFloat>()
        || token.is_instance_of::<PyInt>()
        || token.is_instance(decimal)?
        || token.is_instance(fraction)?
    {
        return number(token, decimal, fraction);
    }
    if token.is_instance_of::<PyString>() {
        return Ok((string(token, deferred)?, false));
    }
    if let Some(url) = try_xlsxwriter_url(token)? {
        return Ok((Value::Url(url), false));
    }
    Ok((other(token, deferred)?, false))
}

fn try_xlsxwriter_url(token: &Bound<'_, PyAny>) -> PyResult<Option<UrlData>> {
    let py = token.py();
    let modules = py
        .import(intern!(py, "sys"))?
        .getattr(intern!(py, "modules"))?;
    let Ok(url_mod) = modules.get_item("xlsxwriter.url") else {
        return Ok(None);
    };
    let Ok(url_cls) = url_mod.getattr("Url") else {
        return Ok(None);
    };
    if !token.is_instance(&url_cls)? {
        return Ok(None);
    }
    let kind_name: String = token.getattr("_link_type")?.getattr("name")?.extract()?;
    Ok(Some(UrlData {
        internal: kind_name == "INTERNAL",
        external: kind_name == "EXTERNAL",
        link: token.getattr("_link")?.extract()?,
        relationship_link: token.getattr("_relationship_link")?.extract()?,
        text: token.getattr("_text")?.extract()?,
        anchor: token.getattr("_anchor")?.extract()?,
        tip: token.getattr("_tip")?.extract()?,
    }))
}

fn datetime_kind(token: &Bound<'_, PyAny>) -> PyResult<Option<Kind>> {
    let py = token.py();
    if token.is_instance(class(&DATETIME, py, "datetime", "datetime")?)? {
        Ok(Some(Kind::Datetime))
    } else if token.is_instance(class(&DATE, py, "datetime", "date")?)? {
        Ok(Some(Kind::Date))
    } else if token.is_instance(class(&TIME, py, "datetime", "time")?)? {
        Ok(Some(Kind::Time))
    } else if token.is_instance(class(&TIMEDELTA, py, "datetime", "timedelta")?)? {
        Ok(Some(Kind::Timedelta))
    } else {
        Ok(None)
    }
}

/// `_write_number`: `math.isnan` and `math.isinf` convert the number with `float()`, so
/// whatever that raises is the error of the write. An `int` or an exact `Fraction` is then made a
/// float, as XlsxWriter does before storing it; finite `Decimal` values and numeric subclasses keep
/// their Python object so `format(token, ".16G")` runs at close time, matching XlsxWriter.
fn number(
    token: &Bound<'_, PyAny>,
    _decimal: &Bound<'_, PyType>,
    fraction: &Bound<'_, PyType>,
) -> PyResult<(Value, bool)> {
    let py = token.py();
    if token.is_exact_instance_of::<PyFloat>() {
        return Ok((Value::Number(token.extract()?), false));
    }
    let math = py.import("math")?;
    for name in ["isnan", "isinf"] {
        match math
            .call_method1(name, (token,))
            .and_then(|v| v.is_truthy())
        {
            Ok(true) => return Ok((Value::Number(f64::NAN), false)),
            Ok(false) => {}
            Err(e) => return Ok((fail(e), false)),
        }
    }
    if token.is_exact_instance_of::<PyInt>() || token.is_exact_instance(fraction) {
        let value = match py
            .get_type::<PyFloat>()
            .call1((token,))
            .and_then(|v| v.extract())
        {
            Ok(value) => value,
            Err(e) => return Ok((fail(e), false)),
        };
        return Ok((Value::Number(value), false));
    }
    // Formatting the original object at close avoids an extra conversion callback.
    Ok((Value::Number(0.0), true))
}

fn string(token: &Bound<'_, PyAny>, deferred: &mut Deferred) -> PyResult<Value> {
    let text = token.cast::<PyString>()?;
    match text.to_cow() {
        Ok(s) => Ok(Value::Str(s.into_owned())),
        Err(_) => match token.call_method1(intern!(token.py(), "encode"), ("utf-8",)) {
            Err(e) => {
                deferred.encoding.get_or_insert(e);
                Ok(Value::Blank)
            }
            Ok(_) => Err(PyValueError::new_err(
                "string decoding disagreed with encoding",
            )),
        },
    }
}

fn int_attr(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<i64> {
    obj.getattr(name)?.extract()
}

/// `_datetime_to_excel_datetime`'s inputs; a time zone is refused when the cell is written.
fn datetime(token: &Bound<'_, PyAny>, kind: Kind) -> PyResult<Value> {
    let py = token.py();
    let aware = |token: &Bound<'_, PyAny>| -> PyResult<bool> {
        let tz = token.getattr("tzinfo")?;
        Ok(!tz.is_none() && tz.is_truthy()?)
    };
    let tz_error = || Value::DateTimeFail(Error::Type(TIMEZONE_ERROR.to_owned()));
    let is_exact = match kind {
        Kind::Datetime => token.is_exact_instance(class(&DATETIME, py, "datetime", "datetime")?),
        Kind::Date => token.is_exact_instance(class(&DATE, py, "datetime", "date")?),
        Kind::Time => token.is_exact_instance(class(&TIME, py, "datetime", "time")?),
        Kind::Timedelta => token.is_exact_instance(class(&TIMEDELTA, py, "datetime", "timedelta")?),
    };
    if !is_exact {
        return datetime_subclass(token, kind, aware, tz_error);
    }
    Ok(match kind {
        Kind::Datetime => {
            if aware(token)? {
                return Ok(tz_error());
            }
            Value::DateTime {
                year: int_attr(token, "year")? as i32,
                month: int_attr(token, "month")? as u32,
                day: int_attr(token, "day")? as u32,
                hour: int_attr(token, "hour")? as u32,
                minute: int_attr(token, "minute")? as u32,
                second: int_attr(token, "second")? as u32,
                microsecond: int_attr(token, "microsecond")? as u32,
            }
        }
        Kind::Date => Value::Date {
            year: int_attr(token, "year")? as i32,
            month: int_attr(token, "month")? as u32,
            day: int_attr(token, "day")? as u32,
        },
        Kind::Time => {
            if aware(token)? {
                return Ok(tz_error());
            }
            Value::Time {
                hour: int_attr(token, "hour")? as u32,
                minute: int_attr(token, "minute")? as u32,
                second: int_attr(token, "second")? as u32,
                microsecond: int_attr(token, "microsecond")? as u32,
            }
        }
        Kind::Timedelta => Value::TimeDelta {
            days: int_attr(token, "days")?,
            seconds: int_attr(token, "seconds")?,
            microseconds: int_attr(token, "microseconds")?,
        },
    })
}

/// XlsxWriter's `_datetime_to_excel_datetime` for `datetime`/`date`/`time`/`timedelta` subclasses
/// that may override `toordinal()`, `__sub__()`, `isocalendar()`, or `days`/`seconds`/`microseconds`.
fn datetime_subclass(
    token: &Bound<'_, PyAny>,
    kind: Kind,
    aware: impl Fn(&Bound<'_, PyAny>) -> PyResult<bool>,
    tz_error: impl Fn() -> Value,
) -> PyResult<Value> {
    let py = token.py();
    let dt_cls = class(&DATETIME, py, "datetime", "datetime")?;
    let epoch = dt_cls.call1((1899, 12, 31))?;
    let is_timedelta = matches!(kind, Kind::Timedelta);
    let (dt_obj, delta) = match kind {
        Kind::Datetime => {
            if aware(token)? {
                return Ok(tz_error());
            }
            let delta = token.sub(&epoch)?;
            (token.clone(), delta)
        }
        Kind::Date => {
            let ord = token.call_method0(intern!(py, "toordinal"))?;
            let dt = dt_cls.call_method1(intern!(py, "fromordinal"), (ord,))?;
            let delta = dt.sub(&epoch)?;
            (dt, delta)
        }
        Kind::Time => {
            if aware(token)? {
                return Ok(tz_error());
            }
            let dt = dt_cls.call_method1(intern!(py, "combine"), (&epoch, token))?;
            let delta = dt.sub(&epoch)?;
            (dt, delta)
        }
        Kind::Timedelta => (token.clone(), token.clone()),
    };
    let days = delta.getattr(intern!(py, "days"))?;
    let seconds = py
        .get_type::<PyFloat>()
        .call1((delta.getattr(intern!(py, "seconds"))?,))?;
    let microseconds = py
        .get_type::<PyFloat>()
        .call1((delta.getattr(intern!(py, "microseconds"))?,))?;
    let fraction = seconds.add(microseconds.div(1e6)?)?.div(86_400)?;
    let mut excel_time = days.add(fraction)?;
    if matches!(kind, Kind::Datetime)
        && !dt_obj.is_instance(class(&TIMEDELTA, py, "datetime", "timedelta")?)?
        && dt_obj
            .call_method0(intern!(py, "isocalendar"))?
            .eq((1900, 1, 1))?
    {
        excel_time = excel_time.sub(1)?;
    }
    if !is_timedelta && excel_time.gt(59)? {
        excel_time = excel_time.add(1)?;
    }
    Ok(Value::Number(excel_time.extract()?))
}

/// A type XlsxWriter does not know: `float()`, then `str()`, then the unsupported-type error.
fn other(token: &Bound<'_, PyAny>, deferred: &mut Deferred) -> PyResult<Value> {
    let py = token.py();
    let unsupported = || -> PyErr {
        let shown = upstream_type_str(token).map_or_else(|e| e.to_string(), |s| s.to_string());
        PyTypeError::new_err(format!("Unsupported type {shown} in write()"))
    };
    match py.get_type::<PyFloat>().call1((token,)) {
        Ok(f) => {
            let f: f64 = f.extract()?;
            return Ok(if f.is_finite() {
                Value::Number(f)
            } else {
                fail(unsupported())
            });
        }
        Err(e) if e.is_instance_of::<PyValueError>(py) => {}
        Err(e) if e.is_instance_of::<PyTypeError>(py) => return Ok(fail(unsupported())),
        Err(e) => return Ok(fail(e)),
    }
    let text = match token.str() {
        Ok(t) => t,
        Err(e) if e.is_instance_of::<PyValueError>(py) => return Ok(fail(unsupported())),
        Err(e) => return Ok(fail(e)),
    };
    let _ = text;
    let size = match token.len() {
        Ok(n) => n,
        Err(e) => return Ok(fail(e)),
    };
    let name = token.get_type().name()?;
    if size > STRING_PROBE {
        return Ok(fail(PyAttributeError::new_err(format!(
            "'{name}' object has no attribute 'encode'"
        ))));
    }
    // The shared string table hashes the value now; escaping its text fails when the workbook is
    // closed.
    if let Err(e) = token.hash() {
        return Ok(fail(e));
    }
    deferred
        .escaping
        .get_or_insert(if token.is_instance_of::<PyBytes>() {
            PyTypeError::new_err("cannot use a string pattern on a bytes-like object")
        } else if py.version_info() < (3, 11) {
            PyTypeError::new_err("expected string or bytes-like object")
        } else {
            PyTypeError::new_err(format!(
                "expected string or bytes-like object, got '{name}'"
            ))
        });
    Ok(Value::Blank)
}

/// `Worksheet.xls_strmax // 2`: a longer string is measured in UTF-16 units with `encode`.
const STRING_PROBE: usize = 16_383;

/// The `num_format` of `add_format({"num_format": value})`.
pub(crate) fn to_num_format(value: &Bound<'_, PyAny>) -> PyResult<NumFormat> {
    if let Ok(text) = value.cast::<PyString>() {
        return match text.to_cow() {
            Ok(s) => Ok(NumFormat::Text(s.into_owned())),
            Err(_) => Err(value
                .call_method1(intern!(value.py(), "encode"), ("utf-8",))
                .err()
                .unwrap_or_else(|| {
                    PyValueError::new_err("string decoding disagreed with encoding")
                })),
        };
    }
    let py = value.py();
    let key = value.str()?.to_cow()?.into_owned();
    match py
        .get_type::<PyInt>()
        .call1((value,))
        .and_then(|i| i.str()?.extract::<String>())
    {
        Ok(index) => Ok(NumFormat::Index { key, index }),
        Err(e) => Ok(NumFormat::Invalid {
            key,
            error: Error::External(Box::new(e)),
        }),
    }
}

/// \`str.isalnum()\` and \`str.isalpha()\` of one character, asked of the interpreter.
fn py_char_test(c: char, method: &'static str) -> bool {
    Python::attach(|py| {
        PyString::new(py, c.encode_utf8(&mut [0; 4]))
            .call_method0(method)
            .and_then(|r| r.is_truthy())
            .unwrap_or(false)
    })
}

const PY_CHARS: CharClass = CharClass {
    alnum: |c| py_char_test(c, "isalnum"),
    alpha: |c| py_char_test(c, "isalpha"),
};

/// What XlsxWriter raises only when it closes the workbook: first escaping the shared strings
/// (a value that is not text), later encoding the members (text with a lone surrogate).
#[derive(Default)]
struct Deferred {
    escaping: Option<PyErr>,
    encoding: Option<PyErr>,
}

/// The worksheet python-pptx writes into, and the error XlsxWriter would raise at close.
struct Sheet {
    workbook: Workbook,
    deferred: Deferred,
    deferred_numbers: BTreeMap<(u32, u32), (Py<PyAny>, usize)>,
}

impl Sheet {
    fn new() -> Sheet {
        let mut workbook = Workbook::new();
        workbook.set_char_class(PY_CHARS);
        Sheet {
            workbook,
            deferred: Deferred::default(),
            deferred_numbers: BTreeMap::new(),
        }
    }

    /// \`workbook.add_format({"num_format": value})\`.
    fn add_format(&mut self, value: &Bound<'_, PyAny>) -> PyResult<FormatId> {
        Ok(self.workbook.add_format(to_num_format(value)?))
    }

    /// \`worksheet.write(row, col, token, format)\`; the status code is not used by the writers.
    fn write(
        &mut self,
        row: i64,
        col: i64,
        token: &Bound<'_, PyAny>,
        format: Option<FormatId>,
    ) -> PyResult<i32> {
        let (value, defer_format) = to_value(token, &mut self.deferred)?;
        let (status, warning) = self
            .workbook
            .write_at_with_warning(row, col, value, format)
            .map_err(|e| to_py_err(token.py(), e))?;
        if let Some(msg) = warning {
            warn_worksheet(token.py(), msg, status)?;
        }
        if status == 0 && row >= 0 && col >= 0 {
            let pos = (row as u32, col as u32);
            if defer_format {
                let slot = self.workbook.last_cell_slot().ok_or_else(|| {
                    pyo3::exceptions::PyRuntimeError::new_err("numeric write did not store a cell")
                })?;
                self.deferred_numbers
                    .insert(pos, (token.clone().unbind(), slot));
            } else {
                self.deferred_numbers.remove(&pos);
            }
        }
        Ok(status)
    }

    /// \`worksheet.write_column(row, col, values, format)\`: stops at the first non-zero status.
    fn write_column(
        &mut self,
        row: i64,
        col: i64,
        values: &Bound<'_, PyAny>,
        format: Option<FormatId>,
    ) -> PyResult<()> {
        for (i, value) in crate::kit::iter::interruptible(values)?.enumerate() {
            let r = row.saturating_add(i64::try_from(i).unwrap_or(i64::MAX));
            if self.write(r, col, &value?, format)? != 0 {
                break;
            }
        }
        Ok(())
    }

    /// \`workbook.close()\` and the bytes of the file.
    fn close<'py>(self, py: Python<'py>) -> PyResult<Bound<'py, PyBytes>> {
        let Sheet {
            mut workbook,
            deferred,
            deferred_numbers,
        } = self;
        if !deferred_numbers.is_empty() {
            let format_fn = py
                .import(intern!(py, "builtins"))?
                .getattr(intern!(py, "format"))?;
            for (num, slot) in deferred_numbers.into_values() {
                let text: String = format_fn.call1((num.bind(py), ".16G"))?.extract()?;
                workbook.set_number_text_at_slot(slot, text);
            }
        }
        let blob = py
            .detach(move || workbook.into_xlsx())
            .map_err(|e| to_py_err(py, e))?;
        match deferred.escaping.or(deferred.encoding) {
            Some(e) => Err(e),
            None => Ok(PyBytes::new(py, &blob)),
        }
    }
}

/// Converts a Python worksheet coordinate to `i64`; an integer outside `i64` is outside Excel's
/// sheet bounds, so `-1` lets `check_dimensions` return `-1` without raising `OverflowError`.
fn py_coord(val: &Bound<'_, PyAny>) -> PyResult<i64> {
    if let Ok(v) = val.extract::<i64>() {
        return Ok(v);
    }
    if val.is_instance_of::<PyInt>() {
        return Ok(-1);
    }
    let idx = val.call_method0(intern!(val.py(), "__index__"))?;
    Ok(idx.extract::<i64>().unwrap_or(-1))
}

/// \`CategoryWorkbookWriter._populate_worksheet\`.
fn write_categories_layout(chart_data: &Bound<'_, PyAny>) -> PyResult<Sheet> {
    let py = chart_data.py();
    let mut sheet = Sheet::new();
    let categories = chart_data.getattr(intern!(py, "categories"))?;
    let cat_format = sheet.add_format(&categories.getattr(intern!(py, "number_format"))?)?;
    let depth = categories.getattr(intern!(py, "depth"))?;
    let levels = categories.getattr(intern!(py, "levels"))?;
    for (idx, level) in crate::kit::iter::interruptible(&levels)?.enumerate() {
        let col = py_coord(&depth.sub(idx)?.sub(1)?)?;
        if let Ok(c) = usize::try_from(col) {
            sheet.workbook.set_column(c, c, 10.0);
        }
        for item in crate::kit::iter::interruptible(&level?)? {
            let (offset, name) = crate::kit::args::unpack2(&item?)?;
            let row = py_coord(&offset.add(1)?)?;
            sheet.write(row, col, &name, Some(cat_format))?;
        }
    }
    let col_offset = chart_data
        .getattr(intern!(py, "categories"))?
        .getattr(intern!(py, "depth"))?;
    for (idx, series) in crate::kit::iter::interruptible(chart_data)?.enumerate() {
        let series = series?;
        let format = sheet.add_format(&series.getattr(intern!(py, "number_format"))?)?;
        let col = py_coord(&idx.into_pyobject(py)?.into_any().add(&col_offset)?)?;
        sheet.write(0, col, &series.getattr(intern!(py, "name"))?, None)?;
        sheet.write_column(
            1,
            col,
            &series.getattr(intern!(py, "values"))?,
            Some(format),
        )?;
    }
    Ok(sheet)
}

/// \`XyWorkbookWriter._populate_worksheet\` and, with \`bubble\`, \`BubbleWorkbookWriter\`'s.
fn write_xy_layout(
    writer: &Bound<'_, PyAny>,
    chart_data: &Bound<'_, PyAny>,
    bubble: bool,
) -> PyResult<Sheet> {
    let py = chart_data.py();
    let mut sheet = Sheet::new();
    let chart_format = sheet.add_format(&chart_data.getattr(intern!(py, "number_format"))?)?;
    for series in crate::kit::iter::interruptible(chart_data)? {
        let series = series?;
        let series_format = sheet.add_format(&series.getattr(intern!(py, "number_format"))?)?;
        let offset_obj = writer.call_method1(intern!(py, "series_table_row_offset"), (&series,))?;
        let offset = py_coord(&offset_obj)?;
        let data_row = py_coord(&offset_obj.add(1)?)?;
        sheet.write_column(
            data_row,
            0,
            &series.getattr(intern!(py, "x_values"))?,
            Some(chart_format),
        )?;
        sheet.write(offset, 1, &series.getattr(intern!(py, "name"))?, None)?;
        sheet.write_column(
            data_row,
            1,
            &series.getattr(intern!(py, "y_values"))?,
            Some(series_format),
        )?;
        if bubble {
            sheet.write(offset, 2, &PyString::new(py, "Size"), None)?;
            sheet.write_column(
                data_row,
                2,
                &series.getattr(intern!(py, "bubble_sizes"))?,
                Some(chart_format),
            )?;
        }
    }
    Ok(sheet)
}

/// Bytes for Excel file containing chart_data.
fn base_xlsx_blob<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let module = py.import(MODULE)?;
    let bytes_io = kit::source::resolve_global(&module, "io")?.getattr("BytesIO")?;
    let chart_data = |slf: &Bound<'py, PyAny>| slf.getattr(intern!(py, "_chart_data"));
    let bubble = crate::kit::mixin::registered::<BubbleWorkbookWriter>(py)?;
    let xy = crate::kit::mixin::registered::<XyWorkbookWriter>(py)?;
    let category = crate::kit::mixin::registered::<CategoryWorkbookWriter>(py)?;
    let base = crate::kit::mixin::registered::<BaseWorkbookWriter>(py)?;
    let kind = slf.get_type();
    let own = if kind.is_subclass(&bubble)? {
        &bubble
    } else if kind.is_subclass(&xy)? {
        &xy
    } else if kind.is_subclass(&category)? {
        &category
    } else {
        &base
    };
    if !bytes_io.is(module.getattr("_ORIGINAL_BYTES_IO")?) || replaced(slf, own)? {
        return through_xlsxwriter(slf, &bytes_io);
    }
    let sheet = if own.is(&bubble) {
        write_xy_layout(slf, &chart_data(slf)?, true)?
    } else if own.is(&xy) {
        write_xy_layout(slf, &chart_data(slf)?, false)?
    } else if own.is(&category) {
        write_categories_layout(&chart_data(slf)?)?
    } else {
        return Err(PyNotImplementedError::new_err(
            "must be provided by each subclass",
        ));
    };
    Ok(sheet.close(py)?.into_any())
}

/// The members python-pptx calls to write a workbook with XlsxWriter.
const HOOKS: [&str; 5] = [
    "_open_worksheet",
    "_populate_worksheet",
    "_write_categories",
    "_write_cat_column",
    "_write_series",
];

/// Whether python-pptx's route would run anything but what the class `own` defines: a hook of a
/// subclass or an instance, or a `Workbook` put into the module.
fn replaced(slf: &Bound<'_, PyAny>, own: &Bound<'_, PyType>) -> PyResult<bool> {
    let py = slf.py();
    let module = py.import(MODULE)?;
    if let Some(workbook) = module.getattr_opt(intern!(py, "Workbook"))? {
        let original = module.getattr_opt(intern!(py, "_ORIGINAL_WORKBOOK"))?;
        if original.is_none_or(|original| !workbook.is(&original)) {
            return Ok(true);
        }
    }
    for name in HOOKS {
        let Some(defined) = own.getattr_opt(name)? else {
            continue;
        };
        let found = slf.getattr(name)?;
        let bound_here = found
            .getattr_opt(intern!(py, "__self__"))?
            .is_some_and(|object| object.is(slf));
        if !bound_here || !found.getattr(intern!(py, "__func__"))?.is(&defined) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `with self._open_worksheet(stream) as (workbook, worksheet): self._populate_worksheet(..)`.
fn through_xlsxwriter<'py>(
    slf: &Bound<'py, PyAny>,
    bytes_io: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let stream = bytes_io.call0()?;
    let manager = slf.call_method1(intern!(py, "_open_worksheet"), (&stream,))?;
    let enter = manager.get_type().getattr(intern!(py, "__enter__"))?;
    let exit = manager.get_type().getattr(intern!(py, "__exit__"))?;
    let entered = enter.call1((&manager,))?;
    let body = crate::kit::args::unpack2(&entered).and_then(|(workbook, worksheet)| {
        slf.call_method1(intern!(py, "_populate_worksheet"), (workbook, worksheet))
    });
    match body {
        Ok(_) => {
            exit.call1((&manager, py.None(), py.None(), py.None()))?;
        }
        Err(error) => {
            let raised = (error.get_type(py), error.value(py), error.traceback(py));
            let handled = exit
                .call1((&manager, raised.0, raised.1, raised.2))
                .and_then(|answer| answer.is_truthy());
            match handled {
                Ok(true) => {}
                Ok(false) => return Err(error),
                Err(second) => return Err(with_context(py, second, error)),
            }
        }
    }
    stream.call_method0(intern!(py, "getvalue"))
}

const MODULE: &str = "rusty_pptx.chart.xlsx";

/// What `_open_worksheet` returns: upstream's `contextmanager` generator.
#[kit::pyclass(name = "_OpenWorksheet", module = "rusty_pptx.chart.xlsx", frozen)]
pub struct OpenWorksheet {
    file: Mutex<Option<Py<PyAny>>>,
    workbook: Mutex<Option<Py<PyAny>>>,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl OpenWorksheet {
    fn __enter__<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        let file = put(&self.file, None)
            .ok_or_else(|| PyRuntimeError::new_err("generator didn't yield"))?;
        let module = py.import(MODULE)?;
        let class = match module.getattr_opt(intern!(py, "Workbook"))? {
            Some(class) => class,
            None => py.import("xlsxwriter")?.getattr(intern!(py, "Workbook"))?,
        };
        let options = PyDict::new(py);
        options.set_item(intern!(py, "in_memory"), true)?;
        let workbook = class.call1((file, options))?;
        let worksheet = workbook.call_method0(intern!(py, "add_worksheet"))?;
        let pair = PyTuple::new(py, [&workbook, &worksheet])?;
        drop(put(&self.workbook, Some(workbook.unbind())));
        Ok(pair)
    }

    /// Closes the workbook after a block that raised nothing; an exception passes through.
    fn __exit__(
        &self,
        py: Python<'_>,
        kind: &Bound<'_, PyAny>,
        _value: &Bound<'_, PyAny>,
        _traceback: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let workbook = put(&self.workbook, None);
        if kind.is_none()
            && let Some(workbook) = workbook
        {
            workbook.call_method0(py, intern!(py, "close"))?;
        }
        Ok(false)
    }
}

/// `workbook.add_format({"num_format": number_format})`.
fn num_format<'py>(
    workbook: &Bound<'py, PyAny>,
    number_format: Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = workbook.py();
    let add_format = workbook.getattr(intern!(py, "add_format"))?;
    let properties = PyDict::new(py);
    properties.set_item(intern!(py, "num_format"), number_format)?;
    add_format.call1((properties,))
}

/// `XyWorkbookWriter._populate_worksheet` and, with `bubble`, `BubbleWorkbookWriter`'s, through
/// the workbook and worksheet given.
fn populate_xy(
    writer: &Bound<'_, PyAny>,
    workbook: &Bound<'_, PyAny>,
    worksheet: &Bound<'_, PyAny>,
    bubble: bool,
) -> PyResult<()> {
    let py = writer.py();
    let chart_data = || writer.getattr(intern!(py, "_chart_data"));
    let chart_format = num_format(
        workbook,
        chart_data()?.getattr(intern!(py, "number_format"))?,
    )?;
    for series in crate::kit::iter::interruptible(&chart_data()?)? {
        let series = series?;
        let series_format = num_format(workbook, series.getattr(intern!(py, "number_format"))?)?;
        let offset = writer.call_method1(intern!(py, "series_table_row_offset"), (&series,))?;
        let column = |col: u8, name: &Bound<'_, PyString>, format| {
            let write_column = worksheet.getattr(intern!(py, "write_column"))?;
            let row = offset.add(1)?;
            write_column
                .call1((row, col, series.getattr(name)?, format))
                .map(drop)
        };
        column(0, intern!(py, "x_values"), &chart_format)?;
        let write = worksheet.getattr(intern!(py, "write"))?;
        write.call1((&offset, 1, series.getattr(intern!(py, "name"))?))?;
        column(1, intern!(py, "y_values"), &series_format)?;
        if bubble {
            worksheet.call_method1(intern!(py, "write"), (&offset, 2, "Size"))?;
            column(2, intern!(py, "bubble_sizes"), &chart_format)?;
        }
    }
    Ok(())
}

/// Base class for workbook writers, providing shared members.
pub struct BaseWorkbookWriter;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.xlsx._BaseWorkbookWriter")]
impl BaseWorkbookWriter {
    #[getter]
    fn xlsx_blob<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        base_xlsx_blob(slf)
    }

    /// Enable XlsxWriter Worksheet object to be opened, operated on, and then automatically
    /// closed within a `with` statement. A filename or stream object (such as an `io.BytesIO`
    /// instance) is expected as *xlsx_file*.
    fn _open_worksheet(
        slf: &Bound<'_, PyAny>,
        xlsx_file: &Bound<'_, PyAny>,
    ) -> PyResult<Py<OpenWorksheet>> {
        let context = OpenWorksheet {
            file: Mutex::new(Some(xlsx_file.clone().unbind())),
            workbook: Mutex::new(None),
        };
        Ok(kit::new(slf.py(), context)?.unbind())
    }

    fn __init__(slf: &Bound<'_, PyAny>, chart_data: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        PySuper::new(
            &crate::kit::mixin::registered::<BaseWorkbookWriter>(py)?,
            slf,
        )?
        .call_method0(intern!(py, "__init__"))?;
        slf.setattr(intern!(py, "_chart_data"), chart_data)
    }

    /// Must be overridden by each subclass to provide the particulars of writing the
    /// spreadsheet data.
    fn _populate_worksheet(
        _slf: &Bound<'_, PyAny>,
        _workbook: &Bound<'_, PyAny>,
        _worksheet: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        Err(PyNotImplementedError::new_err(
            "must be provided by each subclass",
        ))
    }
}

/// Determines Excel worksheet layout and can write an Excel workbook from a CategoryChartData
/// object. Serves as the authority for Excel worksheet ranges.
pub struct CategoryWorkbookWriter;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.xlsx.CategoryWorkbookWriter", bases = [BaseWorkbookWriter])]
impl CategoryWorkbookWriter {
    #[getter]
    fn categories_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        category_categories_ref(slf)
    }

    /// Write the chart data contents to *worksheet* in category chart layout. Write categories
    /// starting in the first column starting in the second row, and proceeding one column per
    /// category level (for charts having multi-level categories). Write series as columns
    /// starting in the next following column, placing the series title in the first cell.
    fn _populate_worksheet(
        slf: &Bound<'_, PyAny>,
        workbook: &Bound<'_, PyAny>,
        worksheet: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        slf.call_method1(intern!(py, "_write_categories"), (workbook, worksheet))?;
        slf.call_method1(intern!(py, "_write_series"), (workbook, worksheet))?;
        Ok(())
    }

    /// Write the categories column(s) to *worksheet*. Categories start in the first column
    /// starting in the second row, and proceeding one column per category level (for charts
    /// having multi-level categories). A date category is formatted as a date. All others are
    /// formatted `General`.
    fn _write_categories(
        slf: &Bound<'_, PyAny>,
        workbook: &Bound<'_, PyAny>,
        worksheet: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let categories = slf
            .getattr(intern!(py, "_chart_data"))?
            .getattr(intern!(py, "categories"))?;
        let format = num_format(workbook, categories.getattr(intern!(py, "number_format"))?)?;
        let depth = categories.getattr(intern!(py, "depth"))?;
        let levels = categories.getattr(intern!(py, "levels"))?;
        for (idx, level) in crate::kit::iter::interruptible(&levels)?.enumerate() {
            let level = level?;
            let col = depth.sub(idx)?.sub(1)?;
            slf.call_method1(
                intern!(py, "_write_cat_column"),
                (worksheet, col, level, &format),
            )?;
        }
        Ok(())
    }

    /// Write a category column defined by *level* to *worksheet* at offset *col* and formatted
    /// with *num_format*.
    fn _write_cat_column(
        slf: &Bound<'_, PyAny>,
        worksheet: &Bound<'_, PyAny>,
        col: &Bound<'_, PyAny>,
        level: &Bound<'_, PyAny>,
        num_format: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        // Wide enough for a date.
        worksheet.call_method1(intern!(py, "set_column"), (col, col, 10))?;
        for item in crate::kit::iter::interruptible(level)? {
            let (offset, name) = crate::kit::args::unpack2(&item?)?;
            let row = offset.add(1)?;
            worksheet.call_method1(intern!(py, "write"), (row, col, name, num_format))?;
        }
        Ok(())
    }

    /// Write the series column(s) to *worksheet*. Series start in the column following the last
    /// categories column, placing the series title in the first cell.
    fn _write_series(
        slf: &Bound<'_, PyAny>,
        workbook: &Bound<'_, PyAny>,
        worksheet: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let chart_data = || slf.getattr(intern!(py, "_chart_data"));
        let col_offset = chart_data()?
            .getattr(intern!(py, "categories"))?
            .getattr(intern!(py, "depth"))?;
        for (idx, series) in crate::kit::iter::interruptible(&chart_data()?)?.enumerate() {
            let series = series?;
            let format = num_format(workbook, series.getattr(intern!(py, "number_format"))?)?;
            let series_col = idx.into_pyobject(py)?.into_any().add(&col_offset)?;
            let write = worksheet.getattr(intern!(py, "write"))?;
            write.call1((0, &series_col, series.getattr(intern!(py, "name"))?))?;
            let write_column = worksheet.getattr(intern!(py, "write_column"))?;
            write_column.call1((
                1,
                &series_col,
                series.getattr(intern!(py, "values"))?,
                format,
            ))?;
        }
        Ok(())
    }

    /// Return the Excel worksheet reference to the cell containing the name for *series*. This
    /// also serves as the column heading for the series values.
    fn series_name_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let letter = slf.call_method1(intern!(py, "_series_col_letter"), (series,))?;
        percent_format(py, "Sheet1!$%s$1", letter)
    }

    /// The Excel worksheet reference to the values for this series (not including the column
    /// heading).
    fn values_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let col_letter = slf.call_method1(intern!(py, "_series_col_letter"), (&series,))?;
        let bottom_row = series.len()? + 1;
        let kwargs = pyo3::types::PyDict::new(py);
        kwargs.set_item(intern!(py, "col_letter"), col_letter)?;
        kwargs.set_item(intern!(py, "bottom_row"), bottom_row)?;
        PyString::new(py, "Sheet1!${col_letter}$2:${col_letter}${bottom_row}").call_method(
            intern!(py, "format"),
            (),
            Some(&kwargs),
        )
    }

    /// Return str Excel column reference like 'BQ' for *column_number*, an int in the range
    /// 1-16384 inclusive, where 1 maps to column 'A'.
    #[staticmethod]
    fn _column_reference(column_number: &Bound<'_, PyAny>) -> PyResult<String> {
        let py = column_number.py();
        if column_number.lt(1)? || column_number.gt(16384)? {
            return Err(PyValueError::new_err(
                "column_number must be in range 1-16384",
            ));
        }
        if column_number.is_instance_of::<PyInt>() {
            return column_reference(column_number.extract()?).map_err(|e| to_py_err(py, e));
        }
        letters_of(column_number)
    }

    /// The letter of the Excel worksheet column in which the data for a series appears.
    fn _series_col_letter<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let column_number = 1usize
            .into_pyobject(py)?
            .into_any()
            .add(
                series
                    .getattr(intern!(py, "categories"))?
                    .getattr(intern!(py, "depth"))?,
            )?
            .add(series.getattr(intern!(py, "index"))?)?;
        slf.call_method1(intern!(py, "_column_reference"), (column_number,))
    }
}

/// The loop of `_column_reference` on a number that is not an `int`, with Python's arithmetic.
fn letters_of(column_number: &Bound<'_, PyAny>) -> PyResult<String> {
    let py = column_number.py();
    let chr = py.import("builtins")?.getattr("chr")?;
    let mut number = column_number.clone();
    let mut col_ref = String::new();
    while number.is_truthy()? {
        let mut remainder = number.rem(26)?;
        if remainder.eq(0)? {
            remainder = 26usize.into_pyobject(py)?.into_any();
        }
        let code = 65usize
            .into_pyobject(py)?
            .into_any()
            .add(remainder)?
            .sub(1)?;
        col_ref.insert_str(0, &chr.call1((code,))?.extract::<String>()?);
        number = number.sub(1)?.floor_div(26)?;
    }
    Ok(col_ref)
}

/// `CategoryWorkbookWriter.categories_ref`.
fn category_categories_ref<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let categories = slf
        .getattr(intern!(py, "_chart_data"))?
        .getattr(intern!(py, "categories"))?;
    let depth = categories.getattr(intern!(py, "depth"))?;
    if depth.eq(0)? {
        return Err(PyValueError::new_err("chart data contains no categories"));
    }
    let code = 65usize
        .into_pyobject(py)?
        .into_any()
        .add(categories.getattr(intern!(py, "depth"))?)?
        .sub(1)?;
    let right_col = py
        .import(intern!(py, "builtins"))?
        .getattr(intern!(py, "chr"))?
        .call1((code,))?;
    let bottom_row = categories.getattr(intern!(py, "leaf_count"))?.add(1)?;
    percent_format(py, "Sheet1!$A$2:$%s$%d", (right_col, bottom_row))
}

/// Determines Excel worksheet layout and can write an Excel workbook from XY chart data.
pub struct XyWorkbookWriter;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.xlsx.XyWorkbookWriter", bases = [BaseWorkbookWriter])]
impl XyWorkbookWriter {
    /// Write chart data contents to *worksheet* in the standard XY chart layout. Write the data
    /// for each series to a separate two-column table, X values in column A and Y values in
    /// column B. Place the series label in the first (heading) cell of the column.
    fn _populate_worksheet(
        slf: &Bound<'_, PyAny>,
        workbook: &Bound<'_, PyAny>,
        worksheet: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        populate_xy(slf, workbook, worksheet, false)
    }

    /// Return the Excel worksheet reference to the cell containing the name for *series*.
    fn series_name_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let row = slf
            .call_method1(intern!(py, "series_table_row_offset"), (series,))?
            .add(1)?;
        percent_format(py, "Sheet1!$B$%d", row)
    }

    /// Return the number of rows preceding the data table for *series* in the Excel worksheet.
    fn series_table_row_offset<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let title_and_spacer_rows = series.getattr(intern!(py, "index"))?.mul(2)?;
        let data_point_rows = series.getattr(intern!(py, "data_point_offset"))?;
        title_and_spacer_rows.add(data_point_rows)
    }

    /// The Excel worksheet reference to the X values for this chart (not including the column
    /// label).
    fn x_values_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        column_ref(slf, series, "Sheet1!$A$%d:$A$%d")
    }

    /// The Excel worksheet reference to the Y values for this chart (not including the column
    /// label).
    fn y_values_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        column_ref(slf, series, "Sheet1!$B$%d:$B$%d")
    }
}

fn column_ref<'py>(
    slf: &Bound<'py, PyAny>,
    series: &Bound<'py, PyAny>,
    format: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let top_row = slf
        .call_method1(intern!(py, "series_table_row_offset"), (series,))?
        .add(2)?;
    let bottom_row = top_row.add(series.len()?)?.sub(1)?;
    percent_format(py, format, (top_row, bottom_row))
}

/// Service object that knows how to write an Excel workbook from bubble chart data.
pub struct BubbleWorkbookWriter;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.xlsx.BubbleWorkbookWriter", bases = [XyWorkbookWriter])]
impl BubbleWorkbookWriter {
    /// Write chart data contents to *worksheet* in the bubble chart layout. Write the data for
    /// each series to a separate three-column table with X values in column A, Y values in
    /// column B, and bubble sizes in column C. Place the series label in the first (heading)
    /// cell of the values column.
    fn _populate_worksheet(
        slf: &Bound<'_, PyAny>,
        workbook: &Bound<'_, PyAny>,
        worksheet: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        populate_xy(slf, workbook, worksheet, true)
    }

    /// The Excel worksheet reference to the range containing the bubble sizes for *series* (not
    /// including the column heading cell).
    fn bubble_sizes_ref<'py>(
        slf: &Bound<'py, PyAny>,
        series: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        column_ref(slf, series, "Sheet1!$C$%d:$C$%d")
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<OpenWorksheet>(m)?;
    kit::register_mixin::<BaseWorkbookWriter>(m)?;
    kit::register_mixin::<CategoryWorkbookWriter>(m)?;
    kit::register_mixin::<XyWorkbookWriter>(m)?;
    kit::register_mixin::<BubbleWorkbookWriter>(m)?;
    Ok(())
}
