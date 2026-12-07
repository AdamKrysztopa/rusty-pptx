//! `pptx.oxml.slide` and `pptx.oxml.theme`: the class-level factories of the slide XML classes.

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};

use rusty_pptx_core::slide as core;

use crate::element::{self};

use crate::kit;

/// `CT_Slide.new()`: a new `p:sld` element configured as a base slide.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.slide.CT_Slide.new")]
#[pyo3(name = "new", signature = (*args, **kwargs))]
fn ct_slide_new<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    kit::bind!("pptx.oxml.slide.CT_Slide.new", args, kwargs, unbound)?;
    element::parse_xml(py, PyString::new(py, &core::sld_xml()).as_any())
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.slide.CT_Slide._sld_xml")]
#[pyo3(name = "_sld_xml", signature = (*args, **kwargs))]
fn ct_slide_sld_xml(
    args: &Bound<'_, PyTuple>,
    kwargs: Option<&Bound<'_, PyDict>>,
) -> PyResult<String> {
    kit::bind!("pptx.oxml.slide.CT_Slide._sld_xml", args, kwargs)?;
    Ok(core::sld_xml())
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.slide.CT_Slide._childTnLst_timing_xml")]
#[pyo3(name = "_childTnLst_timing_xml", signature = (*args, **kwargs))]
fn ct_slide_child_tn_lst_timing_xml(
    args: &Bound<'_, PyTuple>,
    kwargs: Option<&Bound<'_, PyDict>>,
) -> PyResult<String> {
    kit::bind!(
        "pptx.oxml.slide.CT_Slide._childTnLst_timing_xml",
        args,
        kwargs
    )?;
    Ok(core::child_tn_lst_timing_xml())
}

/// `CT_NotesSlide.new()`: a new `p:notes` element from the built-in template, without placeholders.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.slide.CT_NotesSlide.new")]
#[pyo3(name = "new", signature = (cls, *args, **kwargs))]
pub(crate) fn ct_notes_slide_new<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    kit::bind!("pptx.oxml.slide.CT_NotesSlide.new", args, kwargs)?;
    element::parse_xml(py, pyo3::types::PyBytes::new(py, core::NOTES_XML).as_any())
}

/// `CT_NotesMaster.new_default()`: a new `p:notesMaster` element from the built-in template.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.slide.CT_NotesMaster.new_default")]
#[pyo3(name = "new_default", signature = (cls, *args, **kwargs))]
pub(crate) fn ct_notes_master_new_default<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    kit::bind!("pptx.oxml.slide.CT_NotesMaster.new_default", args, kwargs)?;
    element::parse_xml(
        py,
        pyo3::types::PyBytes::new(py, core::NOTES_MASTER_XML).as_any(),
    )
}

/// `CT_OfficeStyleSheet.new_default()`: a new theme element from the built-in template.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.theme.CT_OfficeStyleSheet.new_default")]
#[pyo3(name = "new_default", signature = (*args, **kwargs))]
fn ct_office_style_sheet_new_default<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    kit::bind!(
        "pptx.oxml.theme.CT_OfficeStyleSheet.new_default",
        args,
        kwargs,
        unbound
    )?;
    element::parse_xml(py, pyo3::types::PyBytes::new(py, core::THEME_XML).as_any())
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function_as(m, "_ct_slide_new", ct_slide_new_kit)?;
    kit::register_function_as(m, "_ct_slide_sld_xml", ct_slide_sld_xml_kit)?;
    kit::register_function_as(m, "_ct_notes_slide_new", ct_notes_slide_new_kit)?;
    kit::register_function_as(
        m,
        "_ct_notes_master_new_default",
        ct_notes_master_new_default_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_slide_child_tn_lst_timing_xml",
        ct_slide_child_tn_lst_timing_xml_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_office_style_sheet_new_default",
        ct_office_style_sheet_new_default_kit,
    )?;
    Ok(())
}
