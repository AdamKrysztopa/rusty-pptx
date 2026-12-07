//! `pptx.chart.xmlwriter`'s series rewriters (xmlwriter.py:56-76, 207-285, 1778-1840). Every name
//! upstream reads in them is an element member a caller may assign or a module global a caller may
//! replace, so each member is upstream's statements run through Python. The engine behind each
//! element method is the core, which also says which members, and in which order.

use crate::kit;
use pyo3::exceptions::PyNotImplementedError;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PySlice, PyTuple};
use rusty_pptx_core::chart::rewriter::{REWRITER_MEMBERS, RewriteKind, fragments};
use rusty_pptx_core::enums::PptxEnum;

use crate::chart_datalabel::below;
use crate::chart_part::wrong_count;
use crate::kit::recursion::{Hops, per_interpreter};
use crate::kit::source::resolve_global;
use crate::shared::plain_name;

fn module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.xmlwriter")
}

/// `name` as a function of the module resolves it: its global, else the builtin.
pub(crate) fn global<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    resolve_global(&module(py)?, name)
}

/// Return a |_BaseSeriesXmlRewriter| subclass appropriate to *chart_type*.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.xmlwriter.SeriesXmlRewriterFactory")]
#[pyo3(name = "SeriesXmlRewriterFactory")]
fn series_xml_rewriter_factory<'py>(
    chart_type: &Bound<'py, PyAny>,
    chart_data: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = chart_type.py();
    let module = module(py)?;
    let types = resolve_global(&module, "XL_CHART_TYPE")?;
    let entries = REWRITER_MEMBERS
        .iter()
        .map(|(member, kind)| {
            Ok((
                types.getattr(member.name())?,
                resolve_global(&module, kind.class_name())?,
            ))
        })
        .collect::<PyResult<Vec<_>>>()?;
    let table = PyDict::new(py);
    for (member, class) in entries {
        table.set_item(member, class)?;
    }
    let get = table.getattr(intern!(py, "get"))?;
    let default = resolve_global(&module, RewriteKind::Category.class_name())?;
    get.call1((chart_type, default))?.call1((chart_data,))
}

/// `clone_ser`, the function nested in `_add_cloned_sers`.
fn clone_ser<'py>(
    plot_area: &Bound<'py, PyAny>,
    ser: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = ser.py();
    below(py, 1, || {
        let new_ser = global(py, "deepcopy")?.call1((ser,))?;
        let idx = plot_area.getattr(intern!(py, "next_idx"))?;
        new_ser
            .getattr(intern!(py, "idx"))?
            .setattr(intern!(py, "val"), idx)?;
        let order = plot_area.getattr(intern!(py, "next_order"))?;
        new_ser
            .getattr(intern!(py, "order"))?
            .setattr(intern!(py, "val"), order)?;
        ser.getattr(intern!(py, "addnext"))?.call1((&new_ser,))?;
        Ok(new_ser)
    })
}

/// `parent = element.getparent(); parent.remove(element)`.
fn remove_from_parent(element: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = element.py();
    let parent = element.call_method0(intern!(py, "getparent"))?;
    parent
        .call_method1(intern!(py, "remove"), (element,))
        .map(drop)
}

/// `_rewrite_ser_data` of the subclass that rewrites `kind`: the series writer class is looked up in
/// the module as the function runs, and each fragment is the property of the writer it builds.
fn rewrite_ser_data(
    kind: RewriteKind,
    ser: &Bound<'_, PyAny>,
    series_data: &Bound<'_, PyAny>,
    date_1904: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = ser.py();
    for fragment in fragments(kind) {
        ser.call_method0(fragment.remove_method())?;
    }
    let writer_class = global(py, kind.writer_class_name())?;
    let writer = if kind.writer_takes_date_1904() {
        writer_class.call1((series_data, date_1904))?
    } else {
        writer_class.call1((series_data,))?
    };
    for &fragment in fragments(kind) {
        let insert = ser.getattr(fragment.insert_method())?;
        insert.call1((writer.getattr(fragment.property())?,))?;
    }
    Ok(())
}

/// Base class for series XML rewriters.
#[kit::pyclass(
    name = "_BaseSeriesXmlRewriter",
    module = "rusty_pptx.chart.xmlwriter",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct BaseSeriesXmlRewriter;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.xmlwriter._BaseSeriesXmlRewriter", gc)]
impl BaseSeriesXmlRewriter {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        BaseSeriesXmlRewriter
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [chart_data] = kit::bind!(
            "pptx.chart.xmlwriter._BaseSeriesXmlRewriter.__init__",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        // Upstream's `__init__` frame, under `super().__init__` and a `_chart_data` setter.
        let mut frame = Hops::begin();
        frame.hop(py)?;
        let class = global(py, "_BaseSeriesXmlRewriter")?;
        // Under `object` upstream's lookup ends at `super`'s own `__init__`, which without
        // arguments reads its caller's frame and changes nothing.
        if !class.is(py.get_type::<PyAny>()) {
            py.import(intern!(py, "builtins"))?
                .getattr(intern!(py, "super"))?
                .call1((class, slf))?
                .call_method0(intern!(py, "__init__"))?;
        }
        slf.setattr(intern!(py, "_chart_data"), chart_data)
    }

    /// Rewrite the series data under *chartSpace* using the chart data contents. All series-level
    /// formatting is left undisturbed. If the chart data contains fewer series than
    /// *chartSpace*, the extra series in *chartSpace* are deleted. If *chart_data* contains more
    /// series than the *chartSpace* element, new series are added to the last plot in the chart
    /// and series formatting is "cloned" from the last series in that plot.
    #[pyo3(signature = (*args, **kwargs))]
    fn replace_series_data(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [chart_space] = kit::bind!(
            "pptx.chart.xmlwriter._BaseSeriesXmlRewriter.replace_series_data",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let plot_area = chart_space.getattr(intern!(py, "plotArea"))?;
        let date_1904 = chart_space.getattr(intern!(py, "date_1904"))?;
        let chart_data = slf.getattr(intern!(py, "_chart_data"))?;
        let adjust = slf.getattr(intern!(py, "_adjust_ser_count"))?;
        let count = global(py, "len")?.call1((&chart_data,))?;
        adjust.call1((&plot_area, count))?;
        let zip = global(py, "zip")?;
        let sers = plot_area.getattr(intern!(py, "sers"))?;
        for pair in zip.call1((sers, &chart_data))?.try_iter()? {
            let (ser, series_data) = kit::args::unpack2(&pair?)?;
            py.check_signals()?;
            slf.getattr(intern!(py, "_rewrite_ser_data"))?
                .call1((ser, series_data, &date_1904))?;
        }
        Ok(())
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn _add_cloned_sers(
        _slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [plot_area, count] = kit::bind!(
            "pptx.chart.xmlwriter._BaseSeriesXmlRewriter._add_cloned_sers",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let py = plot_area.py();
        let mut last_ser = plot_area.getattr(intern!(py, "last_ser"))?;
        for step in global(py, "range")?.call1((count,))?.try_iter()? {
            step?;
            py.check_signals()?;
            last_ser = clone_ser(&plot_area, &last_ser)?;
        }
        Ok(())
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn _adjust_ser_count(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [plot_area, new_ser_count] = kit::bind!(
            "pptx.chart.xmlwriter._BaseSeriesXmlRewriter._adjust_ser_count",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let len = global(py, "len")?;
        let have = len.call1((plot_area.getattr(intern!(py, "sers"))?,))?;
        let diff = new_ser_count.sub(have)?;
        if diff.gt(0)? {
            let add = slf.getattr(intern!(py, "_add_cloned_sers"))?;
            add.call1((plot_area, diff))?;
        } else if diff.lt(0)? {
            let trim = slf.getattr(intern!(py, "_trim_ser_count_by"))?;
            let count = global(py, "abs")?.call1((diff,))?;
            trim.call1((plot_area, count))?;
        }
        Ok(())
    }

    /// Rewrite selected child elements of *ser* based on the values in *series_data*.
    #[pyo3(signature = (*args, **kwargs))]
    fn _rewrite_ser_data(
        _slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        kit::bind!(
            "pptx.chart.xmlwriter._BaseSeriesXmlRewriter._rewrite_ser_data",
            args,
            kwargs
        )?;
        Err(PyNotImplementedError::new_err(
            "must be implemented by each subclass",
        ))
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn _trim_ser_count_by(
        _slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [plot_area, count] = kit::bind!(
            "pptx.chart.xmlwriter._BaseSeriesXmlRewriter._trim_ser_count_by",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let py = plot_area.py();
        let sers = plot_area.getattr(intern!(py, "sers"))?;
        let tail = py.get_type::<PySlice>().call1((count.neg()?, py.None()))?;
        for ser in crate::kit::iter::interruptible(&sers.get_item(tail)?)? {
            remove_from_parent(&ser?)?;
        }
        let x_charts =
            crate::kit::iter::interruptible(&plot_area.call_method0(intern!(py, "iter_xCharts"))?)?;
        // The comprehension, a function of its own before CPython 3.12.
        let empty = below(py, per_interpreter(0, 1, 1), || {
            let empty = PyList::empty(py);
            for x_chart in x_charts {
                let x_chart = x_chart?;
                let len = global(py, "len")?;
                let found = len.call1((x_chart.getattr(intern!(py, "sers"))?,))?;
                if found.eq(0)? {
                    empty.append(x_chart)?;
                }
            }
            Ok(empty)
        })?;
        for x_chart in empty {
            remove_from_parent(&x_chart)?;
        }
        Ok(())
    }
}

// rustfmt indents this attribute further on every run.
#[rustfmt::skip]
macro_rules! rewriter_class {
    ($rust:ident, $py:literal, $ledger:literal, $row:literal, $kind:expr, $doc:literal) => {
        #[doc = $doc]
        #[kit::pyclass(
            name = $py,
            module = "rusty_pptx.chart.xmlwriter",
            extends = BaseSeriesXmlRewriter,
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
                PyClassInitializer::from(BaseSeriesXmlRewriter).add_subclass($rust)
            }

            /// Rewrite the series' child elements based on the values in *series_data*.
            #[pyo3(signature = (*args, **kwargs))]
            fn _rewrite_ser_data(
                _slf: &Bound<'_, Self>,
                args: &Bound<'_, PyTuple>,
                kwargs: Option<&Bound<'_, PyDict>>,
            ) -> PyResult<()> {
                let [ser, series_data, date_1904] = kit::bind!($row, args, kwargs)?
                    .try_into()
                    .map_err(|_| wrong_count())?;
                rewrite_ser_data($kind, &ser, &series_data, &date_1904)
            }
        }
    };
}

rewriter_class!(
    BubbleSeriesXmlRewriter,
    "_BubbleSeriesXmlRewriter",
    "pptx.chart.xmlwriter._BubbleSeriesXmlRewriter",
    "pptx.chart.xmlwriter._BubbleSeriesXmlRewriter._rewrite_ser_data",
    RewriteKind::Bubble,
    "A series rewriter suitable for bubble charts."
);
rewriter_class!(
    CategorySeriesXmlRewriter,
    "_CategorySeriesXmlRewriter",
    "pptx.chart.xmlwriter._CategorySeriesXmlRewriter",
    "pptx.chart.xmlwriter._CategorySeriesXmlRewriter._rewrite_ser_data",
    RewriteKind::Category,
    "A series rewriter suitable for category charts."
);
rewriter_class!(
    XySeriesXmlRewriter,
    "_XySeriesXmlRewriter",
    "pptx.chart.xmlwriter._XySeriesXmlRewriter",
    "pptx.chart.xmlwriter._XySeriesXmlRewriter._rewrite_ser_data",
    RewriteKind::Xy,
    "A series rewriter suitable for XY (aka. scatter) charts."
);

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<BaseSeriesXmlRewriter>(m)?;
    kit::register::<BubbleSeriesXmlRewriter>(m)?;
    kit::register::<CategorySeriesXmlRewriter>(m)?;
    kit::register::<XySeriesXmlRewriter>(m)?;
    let py = m.py();
    for class in [
        py.get_type::<BaseSeriesXmlRewriter>(),
        py.get_type::<BubbleSeriesXmlRewriter>(),
        py.get_type::<CategorySeriesXmlRewriter>(),
        py.get_type::<XySeriesXmlRewriter>(),
    ] {
        plain_name(&class)?;
    }
    kit::register_function_as(
        m,
        "_series_xml_rewriter_factory",
        series_xml_rewriter_factory_kit,
    )
}
