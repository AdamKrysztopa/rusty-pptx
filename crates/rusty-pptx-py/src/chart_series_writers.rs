//! `pptx.chart.xmlwriter`'s series writers (xmlwriter.py:101-205, 1364-1775): plain Python classes
//! over `object` as upstream's are, so a rewriter that looks the class up in the module when it
//! runs, builds one and reads fragments from it works with whatever the module holds then. A
//! fragment reads its helpers on the instance in upstream's order. The default helper
//! implementations share their templates and point writers with the native chart path.

#![allow(non_snake_case)]

use crate::chart_rewriter::global;
use crate::chart_xmlwriter::{PySource, raise_stored};
use crate::kit;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyString};
use rusty_pptx_core::chart::data::{ChartSource, Text};
use rusty_pptx_core::chart::xmlwriter::series::{self, Flavor, Template};
use rusty_pptx_core::chart::xmlwriter::templates_generated as templates;
use rusty_pptx_core::error::Result as CoreResult;

/// A core `Text` as the `str` upstream's member returns.
fn text<'py>(py: Python<'py>, bytes: &[u8]) -> PyResult<Bound<'py, PyAny>> {
    PyBytes::new(py, bytes).call_method1(intern!(py, "decode"), ("utf-8", "surrogatepass"))
}

fn template_text<'py>(py: Python<'py>, which: Template) -> PyResult<Bound<'py, PyAny>> {
    text(py, &series::template(which))
}

/// A source over `self._series`.
fn series_source<'py>(slf: &Bound<'py, PyAny>) -> PyResult<PySource<'py>> {
    let series = slf.getattr(intern!(slf.py(), "_series"))?;
    PySource::rooted_in_a_frame(&series)
}

/// The text a core member wrote.
fn written<'py>(
    py: Python<'py>,
    run: impl FnOnce() -> CoreResult<Text>,
) -> PyResult<Bound<'py, PyAny>> {
    let bytes = run().map_err(|e| raise_stored(py, e))?;
    text(py, &bytes)
}

fn series_attr<'py>(slf: &Bound<'py, PyAny>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr(intern!(slf.py(), "_series"))?.getattr(name)
}

fn format_method<'py>(slf: &Bound<'py, PyAny>, template: &str) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr(template)?.getattr(intern!(slf.py(), "format"))
}

fn format_xml<'py>(
    format: &Bound<'py, PyAny>,
    fields: impl IntoIterator<Item = (&'static str, Bound<'py, PyAny>)>,
) -> PyResult<Bound<'py, PyAny>> {
    let kwargs = PyDict::new(format.py());
    for (name, value) in fields {
        kwargs.set_item(name, value)?;
    }
    format.call((), Some(&kwargs))
}

fn nsdecls(py: Python<'_>, flavor: Flavor) -> PyResult<Bound<'_, PyAny>> {
    match flavor {
        Flavor::Text => Ok(PyString::new(py, "").into_any()),
        Flavor::Parse => {
            let declarations = global(py, "nsdecls")?.call1(("c",))?;
            crate::convert::percent_format(py, " %s", declarations)
        }
    }
}

fn parse_if_needed<'py>(xml: Bound<'py, PyAny>, flavor: Flavor) -> PyResult<Bound<'py, PyAny>> {
    match flavor {
        Flavor::Text => Ok(xml),
        Flavor::Parse => global(xml.py(), "parse_xml")?.call1((xml,)),
    }
}

fn write_tx<'py>(slf: &Bound<'py, PyAny>, flavor: Flavor) -> PyResult<Bound<'py, PyAny>> {
    let format = format_method(slf, "_tx_tmpl")?;
    let xml = format_xml(
        &format,
        [
            ("wksht_ref", series_attr(slf, "name_ref")?),
            ("series_name", slf.getattr(intern!(slf.py(), "name"))?),
            ("nsdecls", nsdecls(slf.py(), flavor)?),
        ],
    )?;
    parse_if_needed(xml, flavor)
}

fn write_cat<'py>(slf: &Bound<'py, PyAny>, flavor: Flavor) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let categories = series_attr(slf, "categories")?;
    let numeric = categories
        .getattr(intern!(py, "are_numeric"))?
        .is_truthy()?;
    let multi = !numeric && !categories.getattr(intern!(py, "depth"))?.eq(1)?;
    // The parsed variant resolves parse_xml before the selected template and its arguments.
    let parse = if flavor == Flavor::Parse {
        Some(global(py, "parse_xml")?)
    } else {
        None
    };
    let xml = if numeric {
        let format = format_method(slf, "_numRef_cat_tmpl")?;
        format_xml(
            &format,
            [
                ("wksht_ref", series_attr(slf, "categories_ref")?),
                (
                    "number_format",
                    categories.getattr(intern!(py, "number_format"))?,
                ),
                ("cat_count", categories.getattr(intern!(py, "leaf_count"))?),
                ("cat_pt_xml", slf.getattr(intern!(py, "_cat_num_pt_xml"))?),
                ("nsdecls", nsdecls(py, flavor)?),
            ],
        )?
    } else if multi {
        let format = format_method(slf, "_multiLvl_cat_tmpl")?;
        format_xml(
            &format,
            [
                ("wksht_ref", series_attr(slf, "categories_ref")?),
                ("cat_count", categories.getattr(intern!(py, "leaf_count"))?),
                (
                    "lvl_xml",
                    slf.call_method1(intern!(py, "_lvl_xml"), (&categories,))?,
                ),
                ("nsdecls", nsdecls(py, flavor)?),
            ],
        )?
    } else {
        let format = format_method(slf, "_cat_tmpl")?;
        format_xml(
            &format,
            [
                ("wksht_ref", series_attr(slf, "categories_ref")?),
                ("cat_count", categories.getattr(intern!(py, "leaf_count"))?),
                ("cat_pt_xml", slf.getattr(intern!(py, "_cat_pt_xml"))?),
                ("nsdecls", nsdecls(py, flavor)?),
            ],
        )?
    };
    match parse {
        Some(parse) => parse.call1((xml,)),
        None => Ok(xml),
    }
}

fn write_val<'py>(slf: &Bound<'py, PyAny>, flavor: Flavor) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let format = format_method(slf, "_val_tmpl")?;
    let xml = format_xml(
        &format,
        [
            ("nsdecls", nsdecls(py, flavor)?),
            ("values_ref", series_attr(slf, "values_ref")?),
            ("number_format", series_attr(slf, "number_format")?),
            (
                "val_count",
                slf.getattr(intern!(py, "_series"))?
                    .len()?
                    .into_pyobject(py)?
                    .into_any(),
            ),
            ("val_pt_xml", slf.getattr(intern!(py, "_val_pt_xml"))?),
        ],
    )?;
    parse_if_needed(xml, flavor)
}

fn write_numeric_fragment<'py>(
    slf: &Bound<'py, PyAny>,
    flavor: Flavor,
    template: &str,
    reference: &str,
    values: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let format = format_method(slf, template)?;
    let ns = nsdecls(py, flavor)?;
    let num_ref = slf.getattr(intern!(py, "numRef_xml"))?.call1((
        series_attr(slf, reference)?,
        series_attr(slf, "number_format")?,
        series_attr(slf, values)?,
    ))?;
    let xml = format_xml(&format, [("nsdecls", ns), ("numRef_xml", num_ref)])?;
    parse_if_needed(xml, flavor)
}

/// `super(Class, slf).__init__()`.
fn init_next<M: crate::kit::mixin::Mixin>(slf: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = slf.py();
    let class = crate::kit::mixin::registered::<M>(py)?;
    py.import(intern!(py, "builtins"))?
        .getattr(intern!(py, "super"))?
        .call1((class, slf))?
        .call_method0(intern!(py, "__init__"))
        .map(drop)
}

pub struct BaseSeriesXmlWriter;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.xmlwriter._BaseSeriesXmlWriter",
    export = "_BaseSeriesXmlWriter"
)]
impl BaseSeriesXmlWriter {
    fn __init__(
        slf: &Bound<'_, PyAny>,
        series: &Bound<'_, PyAny>,
        date_1904: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        init_next::<BaseSeriesXmlWriter>(slf)?;
        slf.setattr("_series", series)?;
        slf.setattr("_date_1904", date_1904)
    }

    /// The XML-escaped name for this series.
    #[getter]
    fn name<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let mut source = series_source(slf)?;
        let root = source.root();
        let name = series::name(&mut source, root).map_err(|e| raise_stored(slf.py(), e))?;
        Ok(source.get(name).clone())
    }

    /// Return the ``<c:numRef>`` element specified by the parameters as unicode text.
    fn numRef_xml<'py>(
        slf: &Bound<'py, PyAny>,
        wksht_ref: &Bound<'py, PyAny>,
        number_format: &Bound<'py, PyAny>,
        values: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let pts = slf.call_method1(intern!(py, "pt_xml"), (values,))?;
        let mut template = Vec::new();
        templates::base_series_num_ref_xml(
            &mut template,
            b"{wksht_ref}",
            b"{number_format}",
            b"{pt_xml}",
        );
        let format = text(py, &template)?.getattr(intern!(py, "format"))?;
        format_xml(
            &format,
            [
                ("wksht_ref", wksht_ref.clone()),
                ("number_format", number_format.clone()),
                ("pt_xml", pts),
            ],
        )
    }

    /// Return the ``<c:ptCount>`` and sequence of ``<c:pt>`` elements corresponding to *values*.
    fn pt_xml<'py>(
        slf: &Bound<'py, PyAny>,
        values: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let mut source = PySource::rooted_in_a_frame(values)?;
        let root = source.root();
        written(slf.py(), || series::pt_xml(&mut source, root))
    }

    /// Return a ``<c:tx>`` oxml element for this series, containing the series name.
    #[getter]
    fn tx<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_tx(slf, Flavor::Parse)
    }

    /// Return the ``<c:tx>`` element for this series as unicode text.
    #[getter]
    fn tx_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_tx(slf, Flavor::Text)
    }

    /// The string formatting template for the ``<c:tx>`` element for this series.
    #[getter]
    fn _tx_tmpl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        template_text(slf.py(), Template::Tx)
    }
}

pub struct CategorySeriesXmlWriter;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.xmlwriter._CategorySeriesXmlWriter",
    export = "_CategorySeriesXmlWriter",
    bases = [BaseSeriesXmlWriter]
)]
impl CategorySeriesXmlWriter {
    /// Return the ``<c:cat>`` element XML for this series, as an oxml element.
    #[getter]
    fn cat<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_cat(slf, Flavor::Parse)
    }

    /// The unicode XML snippet for the ``<c:cat>`` element for this series.
    #[getter]
    fn cat_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_cat(slf, Flavor::Text)
    }

    /// The ``<c:val>`` XML for this series, as an oxml element.
    #[getter]
    fn val<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_val(slf, Flavor::Parse)
    }

    /// The unicode XML snippet for the ``<c:val>`` element describing this series.
    #[getter]
    fn val_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_val(slf, Flavor::Text)
    }

    /// The unicode XML snippet for the ``<c:pt>`` elements when category labels are numeric.
    #[getter]
    fn _cat_num_pt_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let mut source = series_source(slf)?.with_date_writer(slf);
        let root = source.root();
        written(slf.py(), || {
            series::cat_num_pt_xml(&mut source, root, false)
        })
    }

    /// The unicode XML snippet for the ``<c:pt>`` elements when category labels are text.
    #[getter]
    fn _cat_pt_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let mut source = series_source(slf)?;
        let root = source.root();
        written(slf.py(), || series::cat_pt_xml(&mut source, root))
    }

    /// The template for a ``<c:cat>`` element with text labels.
    #[getter]
    fn _cat_tmpl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        template_text(slf.py(), Template::Cat)
    }

    /// The unicode XML snippet for the ``<c:lvl>`` elements of *categories*.
    fn _lvl_xml<'py>(
        slf: &Bound<'py, PyAny>,
        categories: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let mut source = PySource::rooted_in_a_frame(categories)?;
        let root = source.root();
        written(slf.py(), || series::lvl_xml(&mut source, root))
    }

    /// The template for a multi-level ``<c:cat>`` element.
    #[getter]
    fn _multiLvl_cat_tmpl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        template_text(slf.py(), Template::MultiLvlCat)
    }

    /// The template for a ``<c:cat>`` element with numeric labels.
    #[getter]
    fn _numRef_cat_tmpl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        template_text(slf.py(), Template::NumRefCat)
    }

    /// The unicode XML snippet for the ``<c:pt>`` elements of the values.
    #[getter]
    fn _val_pt_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let mut source = series_source(slf)?;
        let root = source.root();
        written(slf.py(), || series::val_pt_xml(&mut source, root))
    }

    /// The template for a ``<c:val>`` element.
    #[getter]
    fn _val_tmpl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        template_text(slf.py(), Template::Val)
    }
}

pub struct XySeriesXmlWriter;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.xmlwriter._XySeriesXmlWriter",
    export = "_XySeriesXmlWriter",
    bases = [BaseSeriesXmlWriter]
)]
impl XySeriesXmlWriter {
    /// Return the ``<c:xVal>`` element for this series as an oxml element.
    #[getter]
    fn xVal<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_numeric_fragment(slf, Flavor::Parse, "_xVal_tmpl", "x_values_ref", "x_values")
    }

    /// Return the ``<c:xVal>`` element for this series as unicode text.
    #[getter]
    fn xVal_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_numeric_fragment(slf, Flavor::Text, "_xVal_tmpl", "x_values_ref", "x_values")
    }

    /// Return the ``<c:yVal>`` element for this series as an oxml element.
    #[getter]
    fn yVal<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_numeric_fragment(slf, Flavor::Parse, "_yVal_tmpl", "y_values_ref", "y_values")
    }

    /// Return the ``<c:yVal>`` element for this series as unicode text.
    #[getter]
    fn yVal_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_numeric_fragment(slf, Flavor::Text, "_yVal_tmpl", "y_values_ref", "y_values")
    }

    /// The string formatting template for the ``<c:xVal>`` element.
    #[getter]
    fn _xVal_tmpl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        template_text(slf.py(), Template::XVal)
    }

    /// The string formatting template for the ``<c:yVal>`` element.
    #[getter]
    fn _yVal_tmpl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        template_text(slf.py(), Template::YVal)
    }
}

pub struct BubbleSeriesXmlWriter;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.xmlwriter._BubbleSeriesXmlWriter",
    export = "_BubbleSeriesXmlWriter",
    bases = [XySeriesXmlWriter]
)]
impl BubbleSeriesXmlWriter {
    /// Return the ``<c:bubbleSize>`` element for this series as an oxml element.
    #[getter]
    fn bubbleSize<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_numeric_fragment(
            slf,
            Flavor::Parse,
            "_bubbleSize_tmpl",
            "bubble_sizes_ref",
            "bubble_sizes",
        )
    }

    /// Return the ``<c:bubbleSize>`` element for this series as unicode text.
    #[getter]
    fn bubbleSize_xml<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        write_numeric_fragment(
            slf,
            Flavor::Text,
            "_bubbleSize_tmpl",
            "bubble_sizes_ref",
            "bubble_sizes",
        )
    }

    /// The string formatting template for the ``<c:bubbleSize>`` element.
    #[getter]
    fn _bubbleSize_tmpl<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        template_text(slf.py(), Template::BubbleSize)
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<BaseSeriesXmlWriter>(m)?;
    kit::register_mixin::<CategorySeriesXmlWriter>(m)?;
    kit::register_mixin::<XySeriesXmlWriter>(m)?;
    kit::register_mixin::<BubbleSeriesXmlWriter>(m)?;
    Ok(())
}
