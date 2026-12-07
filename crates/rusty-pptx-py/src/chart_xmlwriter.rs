//! `pptx.chart.xmlwriter` (xmlwriter.py:13-1361): `ChartXmlWriter` and the eight chart writer
//! classes. A writer holds what upstream's `__init__` stores in its `__dict__`; `xml` runs the core
//! writer, which pulls the chart data through [`PySource`], one Python operation per read upstream
//! makes, in upstream's order.

use std::error::Error as StdError;
use std::fmt;

use crate::chart_series_writers::{
    BubbleSeriesXmlWriter, CategorySeriesXmlWriter, XySeriesXmlWriter,
};
use crate::kit::{
    self,
    mixin::registered,
    recursion::{Reentry, per_interpreter},
};
use pyo3::exceptions::{PyKeyError, PyNotImplementedError};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBytes, PyDict, PyIterator, PyList, PyString, PySuper, PyTraceback, PyTuple};
use rusty_pptx_core::chart::data::{Attr, ChartSource, Escape, Obj, SeriesWriter, Text};
use rusty_pptx_core::chart::rewriter::{Fragment, RewriteKind};
use rusty_pptx_core::chart::xmlwriter::{WriterKind, write, writer_kind};
use rusty_pptx_core::enums::{IntEnum, PptxEnum, XlChartType};
use rusty_pptx_core::error::{Error, Result as CoreResult};

use crate::convert::percent_format;
use crate::errors::to_py_err;

const MODULE: &str = "rusty_pptx.chart.xmlwriter";

/// The Python exception a source call raised, carried through the core's error type.
struct Stored(std::sync::Mutex<Option<PyErr>>);

impl fmt::Debug for Stored {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Stored")
    }
}

impl fmt::Display for Stored {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("a Python exception")
    }
}

impl StdError for Stored {}

static SERIES_XML_TRACEBACK: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// Give the callback's exception the local that upstream's `_ser_xml` traceback owns.
/// A traceback clear releases the writer, including when the exception itself stays live.
fn retain_series_writer(error: &PyErr, writer: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = writer.py();
    if let Some(make_traceback) = SERIES_XML_TRACEBACK.get(py) {
        let traceback = make_traceback.bind(py).call1((writer,))?;
        let traceback = traceback.cast_into::<PyTraceback>()?;
        traceback.setattr("tb_next", error.traceback(py))?;
        error.set_traceback(py, Some(traceback));
    }
    Ok(())
}

/// The error `err` is, as the caller of the core writer raises it: the exception a source call
/// stored, unchanged, or the core's own error.
pub(crate) fn raise_stored(py: Python<'_>, err: Error) -> PyErr {
    match err {
        Error::External(boxed) => match boxed.downcast::<Stored>() {
            Ok(stored) => stored
                .0
                .lock()
                .ok()
                .and_then(|mut slot| slot.take())
                .unwrap_or_else(|| pyo3::exceptions::PyRuntimeError::new_err("lost exception")),
            Err(other) => to_py_err(py, Error::External(other)),
        },
        other => to_py_err(py, other),
    }
}

/// Chart data (or one series' data) read through Python, a call per read the writers make.
pub(crate) struct PySource<'py> {
    py: Python<'py>,
    stash: Vec<Bound<'py, PyAny>>,
    frames: Vec<Option<Reentry>>,
    pending: Option<PyErr>,
    format: Bound<'py, PyAny>,
    module: Bound<'py, PyAny>,
    /// The receiver whose `_date_1904` the numeric category helper reads for each point.
    date_writer: Option<Bound<'py, PyAny>>,
    /// The live `xml_writer` local, separate from the per-iteration temporaries in `stash`.
    series_writer: Option<Bound<'py, PyAny>>,
    explosion: Option<(Bound<'py, PyAny>, &'static str)>,
    /// How many of the next frames the core enters are Python functions that exist already: the
    /// forwarder of the member that called it.
    skip: usize,
}

impl<'py> PySource<'py> {
    /// A source whose root is `chart_data` (`self._chart_data` of a writer, `chart_data` of a
    /// rewriter).
    pub(crate) fn for_chart_data(
        py: Python<'py>,
        chart_data: &Bound<'py, PyAny>,
    ) -> PyResult<PySource<'py>> {
        Ok(PySource {
            py,
            stash: vec![chart_data.clone()],
            frames: Vec::new(),
            pending: None,
            format: py
                .import(intern!(py, "builtins"))?
                .getattr(intern!(py, "format"))?,
            module: py.import(MODULE)?.into_any(),
            date_writer: None,
            series_writer: None,
            explosion: None,
            skip: 0,
        })
    }

    /// A source whose root is `root`, with the call that made it already a Python frame.
    pub(crate) fn rooted_in_a_frame(root: &Bound<'py, PyAny>) -> PyResult<PySource<'py>> {
        let mut source = PySource::for_chart_data(root.py(), root)?;
        source.skip = 1;
        Ok(source)
    }

    pub(crate) fn with_date_writer(mut self, writer: &Bound<'py, PyAny>) -> PySource<'py> {
        self.date_writer = Some(writer.clone());
        self
    }

    pub(crate) fn put(&mut self, value: Bound<'py, PyAny>) -> Obj {
        self.stash.push(value);
        Obj(self.stash.len() as u32 - 1)
    }

    pub(crate) fn get(&self, obj: Obj) -> &Bound<'py, PyAny> {
        &self.stash[obj.0 as usize]
    }

    fn push_frame(&mut self, units: usize) {
        if self.skip > 0 {
            self.skip -= 1;
            self.frames.push(None);
            return;
        }
        match Reentry::enter_attached_units(units, true) {
            Ok(frame) => self.frames.push(Some(frame)),
            Err(error) => {
                self.pending.get_or_insert(error);
                self.frames.push(None);
            }
        }
    }

    /// `f`, its exception stored for the caller. A frame the core entered that the interpreter
    /// would not take (`RecursionError`) is raised first.
    fn run<T>(&mut self, f: impl FnOnce(&Self) -> PyResult<T>) -> CoreResult<T> {
        let result = match self.pending.take() {
            Some(error) => Err(error),
            None => f(self),
        };
        result.map_err(|e| Error::External(Box::new(Stored(std::sync::Mutex::new(Some(e))))))
    }

    /// The characters of a `str` as the core's bytes: `str.encode` itself, so a subclass's own
    /// `encode`, which upstream never calls on a formatted value, is not asked.
    fn text(value: &Bound<'py, PyAny>) -> PyResult<Text> {
        let py = value.py();
        let bytes = py
            .get_type::<PyString>()
            .call_method1(intern!(py, "encode"), (value, "utf-8", "surrogatepass"))?;
        Ok(bytes.cast_into::<PyBytes>()?.as_bytes().to_vec())
    }
}

impl Drop for PySource<'_> {
    fn drop(&mut self) {
        while self.frames.pop().is_some() {}
    }
}

impl<'py> ChartSource for PySource<'py> {
    fn root(&self) -> Obj {
        Obj(0)
    }

    fn mark(&mut self) -> usize {
        self.stash.len()
    }

    fn release(&mut self, mark: usize) {
        self.stash.truncate(mark);
    }

    fn attr(&mut self, owner: Obj, attr: Attr) -> CoreResult<Obj> {
        let name = attr.expr().rsplit('.').next().unwrap_or_default();
        let value = self.run(|me| me.get(owner).getattr(name))?;
        Ok(self.put(value))
    }

    fn item0(&mut self, seq: Obj) -> CoreResult<Obj> {
        let value = self.run(|me| me.get(seq).get_item(0))?;
        Ok(self.put(value))
    }

    fn iter(&mut self, obj: Obj) -> CoreResult<Obj> {
        let it = self.run(|me| me.get(obj).try_iter())?;
        Ok(self.put(it.into_any()))
    }

    fn next(&mut self, it: Obj) -> CoreResult<Option<Obj>> {
        let item = self.run(|me| {
            // An iterator written in C runs no bytecode that would handle a signal.
            me.py.check_signals()?;
            let it = me.get(it).cast::<PyIterator>()?;
            it.clone().next().transpose()
        })?;
        Ok(item.map(|v| self.put(v)))
    }

    fn len(&mut self, obj: Obj) -> CoreResult<usize> {
        self.run(|me| me.get(obj).len())
    }

    fn truth(&mut self, obj: Obj) -> CoreResult<bool> {
        self.run(|me| me.get(obj).is_truthy())
    }

    fn eq_int(&mut self, obj: Obj, n: i64) -> CoreResult<bool> {
        self.run(|me| me.get(obj).eq(n))
    }

    fn exploded(&mut self, default: bool) -> CoreResult<bool> {
        self.run(|me| match &me.explosion {
            Some((writer, member)) => {
                let chart_type = writer.getattr("_chart_type")?;
                let expected = me
                    .py
                    .import("rusty_pptx.enum.chart")?
                    .getattr("XL_CHART_TYPE")?
                    .getattr(*member)?;
                chart_type.eq(expected)
            }
            None => Ok(default),
        })
    }

    fn series_writer(
        &mut self,
        kind: RewriteKind,
        series: Option<Obj>,
    ) -> CoreResult<SeriesWriter> {
        let replacement = self.run(|me| {
            let class = me.module.getattr(kind.writer_class_name())?;
            let original = match kind {
                RewriteKind::Category => registered::<CategorySeriesXmlWriter>(me.py)?,
                RewriteKind::Xy => registered::<XySeriesXmlWriter>(me.py)?,
                RewriteKind::Bubble => registered::<BubbleSeriesXmlWriter>(me.py)?,
            };
            Ok((!class.is(&original)).then_some(class))
        })?;
        let series = match series {
            Some(series) => series,
            None => self.item0(self.root())?,
        };
        let next = match replacement {
            Some(class) => {
                let writer = self.run(|me| class.call1((me.get(series),)))?;
                Some(writer)
            }
            None => None,
        };
        // The previous writer is still live during the next constructor.
        self.series_writer = next;
        if self.series_writer.is_some() {
            Ok(SeriesWriter::Custom)
        } else {
            Ok(SeriesWriter::Native(series))
        }
    }

    fn series_xml_frame(&mut self, enter: bool) {
        if enter {
            // On 3.9 and 3.11 this Python property frame occupies one unit of the shared counter.
            self.push_frame(per_interpreter(0, 1, 1));
        } else {
            self.frames.pop();
        }
    }

    fn leave_series_xml(&mut self, error: Option<&mut Error>) {
        self.series_xml_frame(false);
        if let Some(writer) = self.series_writer.take()
            && let Some(Error::External(boxed)) = error
            && let Some(stored) = boxed.downcast_mut::<Stored>()
            && let Ok(Some(error)) = stored.0.get_mut()
        {
            // Preserve the original callback exception even if creating the frame fails.
            let _ = retain_series_writer(error, &writer);
        }
    }

    fn custom_series_fragment(&mut self, fragment: Fragment) -> CoreResult<Obj> {
        let value = self.run(|me| {
            let writer = me.series_writer.as_ref().ok_or_else(|| {
                pyo3::exceptions::PyRuntimeError::new_err("missing custom series writer")
            })?;
            writer.getattr(fragment.xml_property())
        })?;
        Ok(self.put(value))
    }

    fn is_none(&mut self, obj: Obj) -> CoreResult<bool> {
        Ok(self.get(obj).is_none())
    }

    fn format(&mut self, obj: Obj) -> CoreResult<Text> {
        self.run(|me| {
            let text = me.format.call1((me.get(obj), ""))?;
            Self::text(&text)
        })
    }

    fn escape(&mut self, obj: Obj, how: Escape) -> CoreResult<Obj> {
        let escaped = self.run(|me| {
            let escape = me.module.getattr(intern!(me.py, "escape"))?;
            let arg = match how {
                Escape::Plain => me.get(obj).clone(),
                Escape::Str => me.get(obj).str()?.into_any(),
            };
            escape.call1((arg,))
        })?;
        Ok(self.put(escaped))
    }

    fn numeric_str_val(&mut self, category: Obj, date_1904: bool) -> CoreResult<Obj> {
        let value = self.run(|me| {
            let method = me
                .get(category)
                .getattr(intern!(me.py, "numeric_str_val"))?;
            match &me.date_writer {
                Some(writer) => method.call1((writer.getattr(intern!(me.py, "_date_1904"))?,)),
                None => method.call1((date_1904,)),
            }
        })?;
        Ok(self.put(value))
    }

    fn frames(&mut self, delta: isize) {
        for _ in 0..delta.max(0) {
            self.push_frame(0);
        }
        for _ in 0..(-delta).max(0) {
            self.frames.pop();
        }
    }

    fn level_pt(&mut self, pair: Obj) -> CoreResult<(Text, Text)> {
        self.run(|me| {
            let py = me.py;
            let (idx, name) = kit::args::unpack2(me.get(pair))?;
            let shown = percent_format(py, "%s", &name)?;
            let escape = me.module.getattr(intern!(py, "escape"))?;
            let escaped = escape.call1((shown,))?;
            let idx_text = percent_format(py, "%d", (&idx,))?;
            let name_text = percent_format(py, "%s", (&escaped,))?;
            Ok((Self::text(&idx_text)?, Self::text(&name_text)?))
        })
    }
}

fn class_name(kind: WriterKind) -> &'static str {
    match kind {
        WriterKind::Area => "_AreaChartXmlWriter",
        WriterKind::Bar => "_BarChartXmlWriter",
        WriterKind::Bubble => "_BubbleChartXmlWriter",
        WriterKind::Doughnut => "_DoughnutChartXmlWriter",
        WriterKind::Line => "_LineChartXmlWriter",
        WriterKind::Pie => "_PieChartXmlWriter",
        WriterKind::Radar => "_RadarChartXmlWriter",
        WriterKind::Xy => "_XyChartXmlWriter",
    }
}

/// `XL_CHART_TYPE.<member>` for each of the 29 members with a writer, with `value` of each.
fn members_with_writers<'py, T>(
    py: Python<'py>,
    mut value: impl FnMut(WriterKind, i64) -> PyResult<T>,
) -> PyResult<Vec<(Bound<'py, PyAny>, T)>> {
    let xl = py
        .import("rusty_pptx.enum.chart")?
        .getattr(intern!(py, "XL_CHART_TYPE"))?;
    let mut out = Vec::new();
    for member in XlChartType::MEMBERS {
        let number = i64::from(member.value());
        if let Some(kind) = writer_kind(number) {
            out.push((xl.getattr(member.name())?, value(kind, number)?));
        }
    }
    Ok(out)
}

/// Factory function returning appropriate XML writer object for *chart_type*, loaded with
/// *chart_type* and *chart_data*.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.xmlwriter.ChartXmlWriter")]
#[pyo3(name = "ChartXmlWriter")]
fn chart_xml_writer<'py>(
    chart_type: &Bound<'py, PyAny>,
    chart_data: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = chart_type.py();
    let module = py.import(MODULE)?;
    // xmlwriter.py:19-52: the `try` covers building the table and indexing it, not the call
    let found = (|| {
        let table = PyDict::new(py);
        for (member, class) in members_with_writers(py, |kind, _| module.getattr(class_name(kind)))?
        {
            table.set_item(member, class)?;
        }
        table.as_any().get_item(chart_type)
    })();
    match found {
        Ok(class) => class.call1((chart_type, chart_data)),
        Err(error) if error.is_instance_of::<PyKeyError>(py) => {
            let unsupported = percent_format(
                py,
                "XML writer for chart type %s not yet implemented",
                chart_type,
            );
            let raised = match unsupported {
                Ok(message) => PyNotImplementedError::new_err(message.unbind()),
                Err(from_the_message) => from_the_message,
            };
            raised
                .value(py)
                .setattr(intern!(py, "__context__"), error.value(py))?;
            Err(raised)
        }
        Err(error) => Err(error),
    }
}

/// Resolves `chart_type` according to the exact comparisons each concrete writer performs upstream.
fn resolve_chart_type(kind: WriterKind, chart_type: &Bound<'_, PyAny>) -> PyResult<i64> {
    let py = chart_type.py();
    let xl = py
        .import("rusty_pptx.enum.chart")?
        .getattr(intern!(py, "XL_CHART_TYPE"))?;
    let is_member = |name: &str| -> PyResult<bool> { chart_type.eq(xl.getattr(name)?) };
    match kind {
        WriterKind::Area => {
            let table = PyDict::new(py);
            for (name, val) in [
                ("AREA", i64::from(XlChartType::Area.value())),
                ("AREA_STACKED", i64::from(XlChartType::AreaStacked.value())),
                (
                    "AREA_STACKED_100",
                    i64::from(XlChartType::AreaStacked100.value()),
                ),
            ] {
                table.set_item(xl.getattr(name)?, val)?;
            }
            match table.get_item(chart_type)? {
                Some(n) => n.extract(),
                None => Err(PyKeyError::new_err((chart_type.clone().unbind(),))),
            }
        }
        WriterKind::Bar => {
            for (name, val) in [
                ("BAR_CLUSTERED", XlChartType::BarClustered),
                ("BAR_STACKED", XlChartType::BarStacked),
                ("BAR_STACKED_100", XlChartType::BarStacked100),
                ("COLUMN_CLUSTERED", XlChartType::ColumnClustered),
                ("COLUMN_STACKED", XlChartType::ColumnStacked),
                ("COLUMN_STACKED_100", XlChartType::ColumnStacked100),
            ] {
                if is_member(name)? {
                    return Ok(i64::from(val.value()));
                }
            }
            let msg = percent_format(py, "no _barDir_xml() for chart type %s", chart_type)?;
            Err(PyNotImplementedError::new_err((msg.unbind(),)))
        }
        WriterKind::Line => {
            for (name, val) in [
                ("LINE", XlChartType::Line),
                ("LINE_MARKERS", XlChartType::LineMarkers),
                ("LINE_STACKED", XlChartType::LineStacked),
                ("LINE_MARKERS_STACKED", XlChartType::LineMarkersStacked),
                ("LINE_STACKED_100", XlChartType::LineStacked100),
                (
                    "LINE_MARKERS_STACKED_100",
                    XlChartType::LineMarkersStacked100,
                ),
            ] {
                if is_member(name)? {
                    return Ok(i64::from(val.value()));
                }
            }
            let msg = percent_format(py, "no _grouping_xml() for chart type %s", chart_type)?;
            Err(PyNotImplementedError::new_err((msg.unbind(),)))
        }
        WriterKind::Doughnut => Ok(i64::from(if is_member("DOUGHNUT_EXPLODED")? {
            XlChartType::DoughnutExploded.value()
        } else {
            XlChartType::Doughnut.value()
        })),
        WriterKind::Pie => Ok(i64::from(if is_member("PIE_EXPLODED")? {
            XlChartType::PieExploded.value()
        } else {
            XlChartType::Pie.value()
        })),
        WriterKind::Radar => Ok(i64::from(if is_member("RADAR_FILLED")? {
            XlChartType::RadarFilled.value()
        } else if is_member("RADAR")? {
            XlChartType::Radar.value()
        } else {
            XlChartType::RadarMarkers.value()
        })),
        WriterKind::Xy => {
            for (name, val) in [
                ("XY_SCATTER", XlChartType::XyScatter),
                ("XY_SCATTER_SMOOTH", XlChartType::XyScatterSmooth),
                (
                    "XY_SCATTER_SMOOTH_NO_MARKERS",
                    XlChartType::XyScatterSmoothNoMarkers,
                ),
                (
                    "XY_SCATTER_LINES_NO_MARKERS",
                    XlChartType::XyScatterLinesNoMarkers,
                ),
            ] {
                if is_member(name)? {
                    return Ok(i64::from(val.value()));
                }
            }
            Ok(i64::from(XlChartType::XyScatterLines.value()))
        }
        WriterKind::Bubble => Ok(i64::from(if is_member("BUBBLE_THREE_D_EFFECT")? {
            XlChartType::BubbleThreeDEffect.value()
        } else {
            XlChartType::Bubble.value()
        })),
    }
}

/// `writer.xml` of `kind`: the attribute reads upstream's members make on `self`, then the core
/// writer over the chart data.
fn render<'py>(slf: &Bound<'py, PyAny>, kind: WriterKind) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    if matches!(kind, WriterKind::Pie | WriterKind::Doughnut) {
        let chart_data = slf.getattr(intern!(py, "_chart_data"))?;
        let mut source = PySource::for_chart_data(py, &chart_data)?;
        let (number, member) = match kind {
            WriterKind::Pie => (XlChartType::Pie.value(), "PIE_EXPLODED"),
            _ => (XlChartType::Doughnut.value(), "DOUGHNUT_EXPLODED"),
        };
        source.explosion = Some((slf.clone(), member));
        return match write(kind, i64::from(number), &mut source) {
            Ok(bytes) => PyBytes::new(py, &bytes)
                .call_method1(intern!(py, "decode"), ("utf-8", "surrogatepass")),
            Err(e) => Err(raise_stored(py, e)),
        };
    }
    let type_first = !matches!(
        kind,
        WriterKind::Pie | WriterKind::Doughnut | WriterKind::Bubble
    );
    let (chart_type, chart_data) = if type_first {
        let chart_type = slf.getattr(intern!(py, "_chart_type"))?;
        (chart_type, slf.getattr(intern!(py, "_chart_data"))?)
    } else {
        let chart_data = slf.getattr(intern!(py, "_chart_data"))?;
        (slf.getattr(intern!(py, "_chart_type"))?, chart_data)
    };
    let number = resolve_chart_type(kind, &chart_type)?;
    let mut source = PySource::for_chart_data(py, &chart_data)?;
    match write(kind, number, &mut source) {
        Ok(bytes) => {
            PyBytes::new(py, &bytes).call_method1(intern!(py, "decode"), ("utf-8", "surrogatepass"))
        }
        Err(e) => Err(raise_stored(py, e)),
    }
}

/// Generates XML text (unicode) for a default chart, like the one added by PowerPoint when you
/// click the *Add Column Chart* button on the ribbon. Differentiated XML for different chart
/// types is provided by subclasses.
#[kit::pyclass(
    name = "_BaseChartXmlWriter",
    module = "rusty_pptx.chart.xmlwriter",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct BaseChartXmlWriter;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.xmlwriter._BaseChartXmlWriter", gc)]
impl BaseChartXmlWriter {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        BaseChartXmlWriter
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [chart_type, series_seq] = kit::bind!(
            "pptx.chart.xmlwriter._BaseChartXmlWriter.__init__",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| crate::chart_part::wrong_count())?;
        PySuper::new(&py.get_type::<Self>(), slf.as_any())?
            .call_method0(intern!(py, "__init__"))?;
        slf.setattr(intern!(py, "_chart_type"), &chart_type)?;
        slf.setattr(intern!(py, "_chart_data"), &series_seq)?;
        let as_list = py.get_type::<PyList>().call1((&series_seq,))?;
        slf.setattr(intern!(py, "_series_seq"), as_list)
    }

    /// The full XML stream for the chart specified by this chart builder, as unicode text. This
    /// method must be overridden by each subclass.
    #[getter]
    fn xml(_slf: &Bound<'_, Self>) -> PyResult<()> {
        Err(PyNotImplementedError::new_err(
            "must be implemented by all subclasses",
        ))
    }
}

#[rustfmt::skip]
macro_rules! writer_class {
    ($rust:ident, $py:literal, $ledger:literal, $base:ty, $kind:expr, $init:expr) => {
        #[kit::pyclass(
                                    name = $py,
                                    module = "rusty_pptx.chart.xmlwriter",
                                    extends = $base,
                                    subclass,
                                    frozen,
                                    weakref,
                                    dict
                                )]
        pub struct $rust;

        #[guard_macros::guarded_methods]
        #[kit::pymethods($ledger, gc)]
        impl $rust {
            #[new]
            #[pyo3(signature = (*_args, **_kwargs))]
            fn __new__(
                _args: &Bound<'_, PyTuple>,
                _kwargs: Option<&Bound<'_, PyDict>>,
            ) -> PyClassInitializer<Self> {
                $init.add_subclass($rust)
            }

            #[getter]
            fn xml<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
                render(slf.as_any(), $kind)
            }
        }
    };
}

macro_rules! direct_writer {
    ($rust:ident, $py:literal, $ledger:literal, $kind:expr) => {
        writer_class!(
            $rust,
            $py,
            $ledger,
            BaseChartXmlWriter,
            $kind,
            PyClassInitializer::from(BaseChartXmlWriter)
        );
    };
}

direct_writer!(
    AreaChartXmlWriter,
    "_AreaChartXmlWriter",
    "pptx.chart.xmlwriter._AreaChartXmlWriter",
    WriterKind::Area
);
direct_writer!(
    BarChartXmlWriter,
    "_BarChartXmlWriter",
    "pptx.chart.xmlwriter._BarChartXmlWriter",
    WriterKind::Bar
);
direct_writer!(
    DoughnutChartXmlWriter,
    "_DoughnutChartXmlWriter",
    "pptx.chart.xmlwriter._DoughnutChartXmlWriter",
    WriterKind::Doughnut
);
direct_writer!(
    LineChartXmlWriter,
    "_LineChartXmlWriter",
    "pptx.chart.xmlwriter._LineChartXmlWriter",
    WriterKind::Line
);
direct_writer!(
    PieChartXmlWriter,
    "_PieChartXmlWriter",
    "pptx.chart.xmlwriter._PieChartXmlWriter",
    WriterKind::Pie
);
direct_writer!(
    RadarChartXmlWriter,
    "_RadarChartXmlWriter",
    "pptx.chart.xmlwriter._RadarChartXmlWriter",
    WriterKind::Radar
);
direct_writer!(
    XyChartXmlWriter,
    "_XyChartXmlWriter",
    "pptx.chart.xmlwriter._XyChartXmlWriter",
    WriterKind::Xy
);
writer_class!(
    BubbleChartXmlWriter,
    "_BubbleChartXmlWriter",
    "pptx.chart.xmlwriter._BubbleChartXmlWriter",
    XyChartXmlWriter,
    WriterKind::Bubble,
    PyClassInitializer::from(BaseChartXmlWriter).add_subclass(XyChartXmlWriter)
);

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    // Compile while registering the module so error handling never initializes a cell
    // that an audit or trace callback could try to initialize again.
    let adapter = kit::source::module(
        m.py(),
        c"def _ser_xml(xml_writer):\n    try:\n        raise RuntimeError\n    except RuntimeError as marker:\n        return marker.__traceback__\n",
        c"rusty_pptx_chart_series_xml.py",
        c"rusty_pptx_chart_series_xml",
    )?;
    let _ = SERIES_XML_TRACEBACK.set(m.py(), adapter.getattr("_ser_xml")?.unbind());
    kit::register::<BaseChartXmlWriter>(m)?;
    kit::register::<AreaChartXmlWriter>(m)?;
    kit::register::<BarChartXmlWriter>(m)?;
    kit::register::<DoughnutChartXmlWriter>(m)?;
    kit::register::<LineChartXmlWriter>(m)?;
    kit::register::<PieChartXmlWriter>(m)?;
    kit::register::<RadarChartXmlWriter>(m)?;
    kit::register::<XyChartXmlWriter>(m)?;
    kit::register::<BubbleChartXmlWriter>(m)?;
    kit::register_function_as(m, "_chart_xml_writer", chart_xml_writer_kit)?;
    Ok(())
}
