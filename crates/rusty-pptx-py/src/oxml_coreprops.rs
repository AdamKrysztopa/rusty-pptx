//! The members upstream writes by hand on `CT_CoreProperties`, as the element answers for them:
//! the `*_text` and `*_datetime` properties, `revision_number`, the helpers they run through
//! (`_text_of_element`, `_set_element_text`, `_datetime_of_element`, `_set_element_datetime`,
//! `_get_or_add`) and the class-level `new_coreProperties`, `_offset_dt` and
//! `_parse_W3CDTF_to_datetime`. Each one does what upstream's statement does through the same
//! interpreter operations (`getattr`, `str`, `strptime`, `%`), so a wrong argument fails with the
//! error CPython words, and a helper a caller overrides is the one the properties run.
//! `CorePropertiesPart` reads and writes the same element natively and does not go through these.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};

use crate::convert::percent_format;
use crate::element::{self, Element};
use crate::kit;
use crate::kit::args::bind_required;
use crate::kit::typename::upstream_type_str;
use crate::oxml_hand::Hand;

const TEXT_LIMIT: usize = 255;

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn module_attr<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

fn datetime_class<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    module_attr(py, "datetime", "datetime")
}

/// `getattr(obj, name)` with the interpreter's own check of the name.
fn getattr_any<'py>(
    obj: &Bound<'py, PyAny>,
    name: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    module_attr(obj.py(), "builtins", "getattr")?.call1((obj, name))
}

macro_rules! text_property {
    ($get:ident, $set:ident, $member:literal) => {
        fn $get<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
            el.call_method1("_text_of_element", ($member,))
        }

        fn $set(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
            el.call_method1("_set_element_text", ($member, value))
                .map(drop)
        }
    };
}

macro_rules! datetime_property {
    ($get:ident, $set:ident, $member:literal) => {
        fn $get<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
            el.call_method1("_datetime_of_element", ($member,))
        }

        fn $set(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
            el.call_method1("_set_element_datetime", ($member, value))
                .map(drop)
        }
    };
}

text_property!(author_text, set_author_text, "creator");
text_property!(category_text, set_category_text, "category");
text_property!(comments_text, set_comments_text, "description");
text_property!(
    content_status_text,
    set_content_status_text,
    "contentStatus"
);
text_property!(identifier_text, set_identifier_text, "identifier");
text_property!(keywords_text, set_keywords_text, "keywords");
text_property!(language_text, set_language_text, "language");
text_property!(
    last_modified_by_text,
    set_last_modified_by_text,
    "lastModifiedBy"
);
text_property!(subject_text, set_subject_text, "subject");
text_property!(title_text, set_title_text, "title");
text_property!(version_text, set_version_text, "version");
datetime_property!(created_datetime, set_created_datetime, "created");
datetime_property!(
    last_printed_datetime,
    set_last_printed_datetime,
    "lastPrinted"
);
datetime_property!(modified_datetime, set_modified_datetime, "modified");

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    if class != "CT_CoreProperties" {
        return None;
    }
    Some(match name {
        "author_text" => Hand::Settable(author_text, set_author_text),
        "category_text" => Hand::Settable(category_text, set_category_text),
        "comments_text" => Hand::Settable(comments_text, set_comments_text),
        "contentStatus_text" => Hand::Settable(content_status_text, set_content_status_text),
        "identifier_text" => Hand::Settable(identifier_text, set_identifier_text),
        "keywords_text" => Hand::Settable(keywords_text, set_keywords_text),
        "language_text" => Hand::Settable(language_text, set_language_text),
        "lastModifiedBy_text" => Hand::Settable(last_modified_by_text, set_last_modified_by_text),
        "subject_text" => Hand::Settable(subject_text, set_subject_text),
        "title_text" => Hand::Settable(title_text, set_title_text),
        "version_text" => Hand::Settable(version_text, set_version_text),
        "created_datetime" => Hand::Settable(created_datetime, set_created_datetime),
        "lastPrinted_datetime" => Hand::Settable(last_printed_datetime, set_last_printed_datetime),
        "modified_datetime" => Hand::Settable(modified_datetime, set_modified_datetime),
        "revision_number" => Hand::Settable(revision_number, set_revision_number),
        "_text_of_element" => Hand::Method("CT_CoreProperties._text_of_element", text_of_element),
        "_set_element_text" => {
            Hand::Method("CT_CoreProperties._set_element_text", set_element_text)
        }
        "_datetime_of_element" => Hand::Method(
            "CT_CoreProperties._datetime_of_element",
            datetime_of_element,
        ),
        "_set_element_datetime" => Hand::Method(
            "CT_CoreProperties._set_element_datetime",
            set_element_datetime,
        ),
        "_get_or_add" => Hand::Method("CT_CoreProperties._get_or_add", get_or_add),
        _ => return None,
    })
}

fn unpack<'py, const N: usize>(
    qualified: &str,
    names: &[&str; N],
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<[Bound<'py, PyAny>; N]> {
    bind_required(qualified, names, args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())
}

fn text_of_element<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [property_name] = unpack(
        "CT_CoreProperties._text_of_element",
        &["property_name"],
        args,
        kwargs,
    )?;
    let element = getattr_any(el.as_any(), &property_name)?;
    if element.is_none() || element.getattr("text")?.is_none() {
        return Ok(PyString::new(py, "").into_any());
    }
    element.getattr("text")
}

fn datetime_of_element<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [property_name] = unpack(
        "CT_CoreProperties._datetime_of_element",
        &["property_name"],
        args,
        kwargs,
    )?;
    let element = getattr_any(el.as_any(), &property_name)?;
    if element.is_none() {
        return Ok(py.None().into_bound(py));
    }
    let datetime_str = element.getattr("text")?;
    if datetime_str.is_none() {
        return Ok(py.None().into_bound(py));
    }
    match el.call_method1("_parse_W3CDTF_to_datetime", (datetime_str,)) {
        Ok(stamp) => Ok(stamp),
        Err(e) if e.is_instance_of::<PyValueError>(py) => Ok(py.None().into_bound(py)),
        Err(e) => Err(e),
    }
}

fn get_or_add<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [prop_name] = unpack(
        "CT_CoreProperties._get_or_add",
        &["prop_name"],
        args,
        kwargs,
    )?;
    let method_name = percent_format(py, "get_or_add_%s", &prop_name)?;
    getattr_any(el.as_any(), &method_name)?.call0()
}

fn set_element_text<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [prop_name, value] = unpack(
        "CT_CoreProperties._set_element_text",
        &["prop_name", "value"],
        args,
        kwargs,
    )?;
    let value = value.str()?;
    if value.as_any().len()? > TEXT_LIMIT {
        let message = percent_format(
            py,
            "exceeded 255 char limit for property, got:\n\n'%s'",
            &value,
        )?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    let element = el.call_method1("_get_or_add", (prop_name,))?;
    element.setattr("text", value)?;
    Ok(py.None().into_bound(py))
}

fn set_element_datetime<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [prop_name, value] = unpack(
        "CT_CoreProperties._set_element_datetime",
        &["prop_name", "value"],
        args,
        kwargs,
    )?;
    if !value.is_instance(&datetime_class(py)?)? {
        let message = percent_format(
            py,
            "property requires <type 'datetime.datetime'> object, got %s",
            upstream_type_str(&value)?,
        )?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    let element = el.call_method1("_get_or_add", (&prop_name,))?;
    let dt_str = value.call_method1("strftime", ("%Y-%m-%dT%H:%M:%SZ",))?;
    element.setattr("text", dt_str)?;
    let (created, modified) = (PyString::new(py, "created"), PyString::new(py, "modified"));
    if prop_name.eq(&created)? || prop_name.eq(&modified)? {
        let qn = module_attr(py, "rusty_pptx.oxml.ns", "qn")?;
        let scratch = qn.call1(("xsi:foo",))?;
        el.call_method1("set", (&scratch, "bar"))?;
        element.call_method1("set", (qn.call1(("xsi:type",))?, "dcterms:W3CDTF"))?;
        el.getattr("attrib")?.del_item(&qn.call1(("xsi:foo",))?)?;
    }
    Ok(py.None().into_bound(py))
}

fn revision_number<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let zero = || -> PyResult<Bound<'py, PyAny>> { Ok(0_i32.into_pyobject(py)?.into_any()) };
    let revision = el.getattr("revision")?;
    if revision.is_none() {
        return zero();
    }
    let revision_str = revision.getattr("text")?;
    if revision_str.is_none() {
        return zero();
    }
    let number = match module_attr(py, "builtins", "int")?.call1((revision_str,)) {
        Ok(number) => number,
        Err(e) if e.is_instance_of::<PyValueError>(py) => return zero(),
        Err(e) => return Err(e),
    };
    if number.lt(0)? {
        return zero();
    }
    Ok(number)
}

fn set_revision_number(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = el.py();
    if !value.is_instance(&module_attr(py, "builtins", "int")?)? || value.lt(1)? {
        let message = percent_format(
            py,
            "revision property requires positive int, got '%s'",
            value,
        )?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    let revision = el.call_method0("get_or_add_revision")?;
    revision.setattr("text", value.str()?)
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.coreprops.CT_CoreProperties.new_coreProperties")]
#[pyo3(name = "new_coreProperties", signature = (*args, **kwargs))]
fn ct_core_properties_new<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    kit::bind!(
        "pptx.oxml.coreprops.CT_CoreProperties.new_coreProperties",
        args,
        kwargs
    )?;
    let class = module_attr(py, "rusty_pptx.oxml.coreprops", "CT_CoreProperties")?;
    element::parse_xml(py, &class.getattr("_coreProperties_tmpl")?)
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.coreprops.CT_CoreProperties._offset_dt")]
#[pyo3(name = "_offset_dt", signature = (cls, *args, **kwargs))]
fn ct_core_properties_offset_dt<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let [datetime, offset_str] = kit::bind!(
        "pptx.oxml.coreprops.CT_CoreProperties._offset_dt",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let matched = cls
        .getattr("_offset_pattern")?
        .call_method1("match", (&offset_str,))?;
    if matched.is_none() {
        let message = format!("{} is not a valid offset string", offset_str.repr()?);
        return Err(PyValueError::new_err(message));
    }
    let [sign, hours_str, minutes_str]: [Bound<'py, PyAny>; 3] = matched
        .call_method0("groups")?
        .extract::<Vec<Bound<'py, PyAny>>>()?
        .try_into()
        .map_err(|_| wrong_count())?;
    let sign_factor: i32 = if sign.eq("+")? { -1 } else { 1 };
    let int = module_attr(py, "builtins", "int")?;
    let hours = int.call1((hours_str,))?.mul(sign_factor)?;
    let minutes = int.call1((minutes_str,))?.mul(sign_factor)?;
    let kwargs = PyDict::new(py);
    kwargs.set_item("hours", hours)?;
    kwargs.set_item("minutes", minutes)?;
    let td = module_attr(py, "datetime", "timedelta")?.call((), Some(&kwargs))?;
    datetime.add(td)
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.coreprops.CT_CoreProperties._parse_W3CDTF_to_datetime")]
#[pyo3(name = "_parse_W3CDTF_to_datetime", signature = (cls, *args, **kwargs))]
fn ct_core_properties_parse_w3cdtf<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let [w3cdtf_str] = kit::bind!(
        "pptx.oxml.coreprops.CT_CoreProperties._parse_W3CDTF_to_datetime",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let templates = ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y-%m", "%Y"];
    let none = py.None().into_bound(py);
    let slice = module_attr(py, "builtins", "slice")?;
    let parseable_part = w3cdtf_str.get_item(slice.call1((py.None(), 19))?)?;
    let offset_str = w3cdtf_str.get_item(slice.call1((19, py.None()))?)?;
    let datetime = datetime_class(py)?;
    let mut timestamp = none;
    for template in templates {
        match datetime.call_method1("strptime", (&parseable_part, template)) {
            Ok(parsed) => timestamp = parsed,
            Err(e) if e.is_instance_of::<PyValueError>(py) => continue,
            Err(e) => return Err(e),
        }
    }
    if timestamp.is_none() {
        let message = percent_format(
            py,
            "could not parse W3CDTF datetime string '%s'",
            &w3cdtf_str,
        )?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    if offset_str.len()? == 6 {
        return cls.call_method1("_offset_dt", (timestamp, offset_str));
    }
    Ok(timestamp)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function_as(m, "_ct_core_properties_new", ct_core_properties_new_kit)?;
    kit::register_function_as(
        m,
        "_ct_core_properties_offset_dt",
        ct_core_properties_offset_dt_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_core_properties_parse_w3cdtf",
        ct_core_properties_parse_w3cdtf_kit,
    )?;
    Ok(())
}
