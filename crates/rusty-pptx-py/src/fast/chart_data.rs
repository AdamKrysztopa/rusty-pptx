//! `rusty_pptx.fast.chart_data`: the chart caches of a deck, one frozen object per chart frame,
//! and the CSV of each.

use pyo3::types::{PyDict, PyList, PyString, PyTuple};
use rusty_pptx_core::fast::{ChartDataModel, ChartNumberFormatModel};

use super::*;

fast_class!(
    ChartNumberFormat,
    "FastChartNumberFormat",
    {
        path: Vec<u32>,
        source: Py<PyString>,
        code: Py<PyString>,
        source_linked: Option<bool>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.ChartNumberFormat {} {}>",
        s.source.bind(py),
        quoted(&s.code, py)
    )
);

fast_class!(
    ChartData,
    "FastChartData",
    {
        slide_index: i64,
        slide_id: i64,
        path: Vec<u32>,
        partname: Py<PyString>,
        chart_type: Option<Py<PyString>>,
        plots: Py<PyTuple>,
        number_formats: Py<PyTuple>,
        diagnostics: Py<PyTuple>,
        title: Option<Py<PyString>>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.ChartData slide={} path={:?} {}>",
        s.slide_index,
        s.path,
        quoted(&s.partname, py)
    ),
    {
        fn to_csv(&self, py: Python<'_>) -> PyResult<Py<PyString>> {
            csv_of(self, py)
        }
    }
);

impl Materialise<'_> {
    fn chart_number_format(
        &mut self,
        format: &ChartNumberFormatModel,
    ) -> PyResult<Py<ChartNumberFormat>> {
        let object = ChartNumberFormat {
            path: format.path.clone(),
            source: self.name(format.source),
            code: self.shared_text(&format.code),
            source_linked: format.source_linked,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn chart_datum(&mut self, model: &ChartDataModel) -> PyResult<Py<ChartData>> {
        self.slide_index = model.slide_index;
        self.slide_id = model.slide_id;
        self.path.clone_from(&model.path);
        let plots = self.plots(&model.chart.plots)?;
        let formats = model
            .number_formats
            .iter()
            .map(|f| self.chart_number_format(f))
            .collect::<PyResult<Items<ChartNumberFormat>>>()?;
        let diagnostics = model
            .diagnostics
            .iter()
            .map(|d| self.diagnostic(d))
            .collect::<PyResult<Items<DiagnosticObject>>>()?;
        let object = ChartData {
            slide_index: model.slide_index,
            slide_id: model.slide_id,
            path: model.path.clone(),
            partname: self.string(&model.chart.partname),
            chart_type: model.chart.chart_type.map(|t| self.name(t)),
            plots,
            number_formats: self.tuple(formats)?,
            diagnostics: self.tuple(diagnostics)?,
            title: self.title(model.chart.title.as_ref()),
        };
        Ok(kit::new(self.py, object)?.unbind())
    }
}

fn csv_header(py: Python<'_>, width: usize) -> PyResult<Bound<'_, PyList>> {
    let head = [
        "plot_index",
        "plot_kind",
        "series_position",
        "series_index",
        "series_name",
        "point_index",
    ];
    let header = PyList::new(py, head)?;
    for level in 1..=width {
        header.append(format!("category_{level}"))?;
    }
    for tail in ["x", "value", "bubble_size"] {
        header.append(tail)?;
    }
    Ok(header)
}

fn row_width(py: Python<'_>, plots: &Bound<'_, PyTuple>) -> PyResult<usize> {
    let mut width = 0;
    for plot in plots.iter() {
        let plot = plot.cast::<Plot>()?.get();
        let rows = plot.categories.bind(py).get().flattened_labels.bind(py);
        for row in rows.iter() {
            width = width.max(row.cast::<PyTuple>()?.len());
        }
    }
    Ok(width)
}

fn at<'py>(
    items: Option<&Bound<'py, PyTuple>>,
    i: usize,
    none: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    match items {
        Some(items) if i < items.len() => items.get_item(i),
        _ => Ok(none.clone()),
    }
}

/// The CSV of `data`, written row by row into a `StringIO` through `csv.writer`.
fn csv_of(data: &ChartData, py: Python<'_>) -> PyResult<Py<PyString>> {
    let kwargs = PyDict::new(py);
    kwargs.set_item("newline", "")?;
    let sink = py
        .import("io")?
        .getattr("StringIO")?
        .call((), Some(&kwargs))?;
    let writer = py.import("csv")?.call_method1("writer", (&sink,))?;
    let write_row = writer.getattr("writerow")?;
    let plots = data.plots.bind(py);
    let width = row_width(py, plots)?;
    write_row.call1((csv_header(py, width)?,))?;
    let none = py.None().into_bound(py);
    let empty = PyString::new(py, "").into_any();
    for (plot_position, plot) in plots.iter().enumerate() {
        let plot = plot.cast::<Plot>()?.get();
        let labels = plot.categories.bind(py).get().flattened_labels.bind(py);
        for (series_position, series) in plot.series.bind(py).iter().enumerate() {
            let series = series.cast::<Series>()?.get();
            let values = series.values.bind(py);
            let x = series.x_values.as_ref().map(|t| t.bind(py));
            let sizes = series.bubble_sizes.as_ref().map(|t| t.bind(py));
            let rows = labels
                .len()
                .max(values.len())
                .max(x.map_or(0, |t| t.len()))
                .max(sizes.map_or(0, |t| t.len()));
            for point in 0..rows {
                let row = PyList::new(py, [plot_position])?;
                row.append(plot.kind.bind(py))?;
                row.append(series_position)?;
                row.append(series.index)?;
                row.append(series.name.bind(py))?;
                row.append(point)?;
                let levels = if point < labels.len() {
                    Some(labels.get_item(point)?.cast_into::<PyTuple>()?)
                } else {
                    None
                };
                for level in 0..width {
                    row.append(at(levels.as_ref(), level, &empty)?)?;
                }
                row.append(at(x, point, &none)?)?;
                row.append(at(Some(values), point, &none)?)?;
                row.append(at(sizes, point, &none)?)?;
                write_row.call1((row,))?;
            }
        }
    }
    Ok(sink
        .call_method0("getvalue")?
        .cast_into::<PyString>()?
        .unbind())
}

fn chart_tuple(py: Python<'_>, models: &[ChartDataModel]) -> PyResult<Py<PyTuple>> {
    let mut materialise = Materialise::new(py);
    let mut out = Vec::with_capacity(models.len());
    for model in models {
        out.push(materialise.chart_datum(model)?);
    }
    materialise.tuple(out)
}

/// `rusty_pptx.fast.chart_data`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "chart_data", signature = (src))]
pub(crate) fn fast_chart_data(src: &Bound<'_, PyAny>) -> PyResult<Py<PyTuple>> {
    let loaded = load(src, ChartsJob, Reader::Lean, None)?;
    chart_tuple(src.py(), &loaded.model)
}

/// `chart_data` through the compat `Package`, for the equality tests.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_chart_data_via_package", signature = (src))]
pub(crate) fn fast_chart_data_via_package(src: &Bound<'_, PyAny>) -> PyResult<Py<PyTuple>> {
    let loaded = load(src, ChartsJob, Reader::Package, None)?;
    chart_tuple(src.py(), &loaded.model)
}

/// The charts of `chart_data` and how many threads read slides when `workers` were allowed.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_chart_data_threads", signature = (src, *, workers=None))]
pub(crate) fn fast_chart_data_threads<'py>(
    src: &Bound<'py, PyAny>,
    workers: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyTuple>> {
    let py = src.py();
    let workers = workers.map(|n| n.extract::<usize>()).transpose()?;
    let loaded = load(src, ChartsJob, Reader::Lean, workers)?;
    let charts = chart_tuple(py, &loaded.model)?;
    PyTuple::new(
        py,
        [
            charts.into_bound(py).into_any(),
            loaded.threads.into_pyobject(py)?.into_any(),
        ],
    )
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<ChartData>(m)?;
    plain::<ChartData>(m, "ChartData")?;
    kit::register::<ChartNumberFormat>(m)?;
    plain::<ChartNumberFormat>(m, "ChartNumberFormat")?;
    kit::register_function_as(
        m,
        "_fast_chart_data_via_package",
        fast_chart_data_via_package_kit,
    )?;
    kit::register_function_as(m, "_fast_chart_data_threads", fast_chart_data_threads_kit)?;
    kit::register_function_as(m, "_fast_chart_data", fast_chart_data_kit)
}
