//! `pptx.parts.coreprops.CorePropertiesPart` and `Package.core_properties`.

use crate::kit;
use pyo3::exceptions::{PyKeyError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyInt, PyString, PyTuple, PyType};
use rusty_pptx_core::coreprops::{self as core, Stamp, Text};
use rusty_pptx_core::opc::constants::rt;

use crate::convert::upstream_type_str;
use crate::element::{self, Element};
use crate::kit::text::int_to_py;
use crate::parts::{XmlPart, blank_xml_part};
use crate::slide::with_handled_exception;
use crate::values::pack_uri;

static DATETIME: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static SPACE_HOUR: std::sync::OnceLock<bool> = std::sync::OnceLock::new();

fn datetime_class(py: Python<'_>) -> PyResult<&Bound<'_, PyType>> {
    DATETIME.import(py, "datetime", "datetime")
}

fn strptime_accepts_space_hour(py: Python<'_>) -> PyResult<bool> {
    if let Some(&accepted) = SPACE_HOUR.get() {
        return Ok(accepted);
    }
    let accepted = datetime_class(py)?
        .call_method1("strptime", (" 1", "%H"))
        .is_ok();
    let _ = SPACE_HOUR.set(accepted);
    Ok(accepted)
}

const STRFTIME: &str = "%Y-%m-%dT%H:%M:%SZ";
const REVISION_FORMAT: &str = "revision property requires positive int, got '%s'";
const LIMIT_FORMAT: &str = "exceeded 255 char limit for property, got:\n\n'%s'";

/// The part's root element, when it is one of ours; anything else is read through its own
/// `name` attribute, as upstream reads `self._element.<name>`.
enum Root<'py> {
    Ours(Bound<'py, Element>),
    Other(Bound<'py, PyAny>),
}

fn root<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Root<'py>> {
    let element = slf.getattr("_element")?;
    Ok(match element.clone().cast_into::<Element>() {
        Ok(el) => {
            // The wrapper's class follows its tag and a tag cannot be reassigned, so the Python
            // type answers without a second lock entry per read.
            let py = slf.py();
            let is_core = match rusty_pptx_core::oxml::class_for_tag("cp:coreProperties") {
                Some(class) => match crate::element::registered_class(py, class)? {
                    Some(core) => el.is_instance(&core)?,
                    None => false,
                },
                None => false,
            };
            if is_core {
                Root::Ours(el)
            } else {
                Root::Other(element)
            }
        }
        Err(_) => Root::Other(element),
    })
}

fn text_get(slf: &Bound<'_, PyAny>, which: Text, name: &str) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    match root(slf)? {
        Root::Ours(el) => {
            let text = el
                .get()
                .read(py, move |doc, n| core::text_of(doc, n, which))?;
            Ok(PyString::new(py, &text).into_any().unbind())
        }
        Root::Other(other) => Ok(other.getattr(name)?.unbind()),
    }
}

fn text_set(
    slf: &Bound<'_, PyAny>,
    value: &Bound<'_, PyAny>,
    which: Text,
    name: &str,
) -> PyResult<()> {
    let py = slf.py();
    let el = match root(slf)? {
        Root::Ours(el) => el,
        Root::Other(other) => return other.setattr(name, value),
    };
    let text = value.str()?;
    if text.len()? > core::TEXT_LIMIT {
        let message = PyString::new(py, LIMIT_FORMAT).rem(&text)?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    let node = el
        .get()
        .write(py, move |doc, n| core::add_text_element(doc, n, which))?;
    match text.to_cow() {
        Ok(text) => {
            let text = text.into_owned();
            element::write_answered(py, node, move |doc, node| doc.set_text(node, Some(&text)))
        }
        Err(e) => {
            element::write_answered(py, node, |doc, node| doc.set_text(node, None))?;
            Err(e)
        }
    }
}

fn stamp_get(slf: &Bound<'_, PyAny>, which: Stamp, name: &str) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    match root(slf)? {
        Root::Ours(el) => {
            let space_hour = strptime_accepts_space_hour(py)?;
            let found = el.get().read(py, move |doc, n| {
                core::stamp_of_with_hour(doc, n, which, space_hour)
            })?;
            match found {
                None => Ok(py.None()),
                Some(m) => Ok(datetime_class(py)?
                    .call1((m.year, m.month, m.day, m.hour, m.minute, m.second))?
                    .unbind()),
            }
        }
        Root::Other(other) => Ok(other.getattr(name)?.unbind()),
    }
}

fn stamp_set(
    slf: &Bound<'_, PyAny>,
    value: &Bound<'_, PyAny>,
    which: Stamp,
    name: &str,
) -> PyResult<()> {
    let py = slf.py();
    let el = match root(slf)? {
        Root::Ours(el) => el,
        Root::Other(other) => return other.setattr(name, value),
    };
    if !value.is_instance(datetime_class(py)?)? {
        let message = PyString::new(
            py,
            "property requires <type 'datetime.datetime'> object, got %s",
        )
        .rem(upstream_type_str(value)?)?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    let node = el
        .get()
        .write(py, move |doc, n| core::add_stamp_element(doc, n, which))?;
    let formatted = value.call_method1("strftime", (STRFTIME,))?;
    let text = if formatted.is_none() {
        None
    } else {
        match element::utf8(&formatted) {
            Ok(text) => Some(text),
            Err(e) => {
                element::write_answered(py, node, |doc, node| doc.set_text(node, None))?;
                return Err(e);
            }
        }
    };
    // The root and its child: a move of the root takes the child with it.
    let (_, stamp) = element::answered(node)?;
    el.get().write(py, move |doc, n| {
        let node = crate::kit::pins::locked(&stamp);
        core::set_stamp_text(doc, n, node, which, text.as_deref())
    })
}

/// Corresponds to part named `/docProps/core.xml`.
///
/// Contains the core document properties for this document package.
#[kit::pyclass(
    name = "CorePropertiesPart",
    module = "rusty_pptx.parts.coreprops",
    extends = XmlPart,
    subclass,
    frozen,
    weakref
)]
pub struct CorePropertiesPart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.coreprops.CorePropertiesPart", gc)]
impl CorePropertiesPart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        blank_xml_part().add_subclass(CorePropertiesPart)
    }

    /// Return default new |CorePropertiesPart| instance suitable as starting point.
    ///
    /// This provides a base for adding core-properties to a package that doesn't yet
    /// have any.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn default<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let [package] = kit::bind!(
            "pptx.parts.coreprops.CorePropertiesPart.default",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyRuntimeError::new_err("argument binding returned the wrong count"))?;
        let core_props = cls.call_method1("_new", (package,))?;
        core_props.setattr("title", "PowerPoint Presentation")?;
        core_props.setattr("last_modified_by", "python-pptx")?;
        core_props.setattr("revision", 1)?;
        let dt = py.import("datetime")?;
        let now = dt
            .getattr("datetime")?
            .call_method1("now", (dt.getattr("timezone")?.getattr("utc")?,))?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("tzinfo", py.None())?;
        core_props.setattr("modified", now.call_method("replace", (), Some(&kwargs))?)?;
        Ok(core_props)
    }

    /// Return new empty |CorePropertiesPart| instance.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _new<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let [package] = kit::bind!("pptx.parts.coreprops.CorePropertiesPart._new", args, kwargs)?
            .try_into()
            .map_err(|_| PyRuntimeError::new_err("argument binding returned the wrong count"))?;
        let xml = core::new_core_properties_xml();
        let content_type = py
            .import("rusty_pptx.opc.constants")?
            .getattr("CONTENT_TYPE")?
            .getattr("OPC_CORE_PROPERTIES")?;
        py.get_type::<CorePropertiesPart>().call1((
            pack_uri(py, "/docProps/core.xml")?,
            content_type,
            package,
            element::parse_xml(py, &PyString::new(py, &xml))?,
        ))
    }

    #[getter]
    fn author(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Author, "author_text")
    }

    #[setter]
    fn set_author(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Author, "author_text")
    }

    #[getter]
    fn category(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Category, "category_text")
    }

    #[setter]
    fn set_category(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Category, "category_text")
    }

    #[getter]
    fn comments(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Comments, "comments_text")
    }

    #[setter]
    fn set_comments(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Comments, "comments_text")
    }

    #[getter]
    fn content_status(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::ContentStatus, "contentStatus_text")
    }

    #[setter]
    fn set_content_status(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::ContentStatus, "contentStatus_text")
    }

    #[getter]
    fn created(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        stamp_get(slf, Stamp::Created, "created_datetime")
    }

    #[setter]
    fn set_created(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        stamp_set(slf, value, Stamp::Created, "created_datetime")
    }

    #[getter]
    fn identifier(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Identifier, "identifier_text")
    }

    #[setter]
    fn set_identifier(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Identifier, "identifier_text")
    }

    #[getter]
    fn keywords(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Keywords, "keywords_text")
    }

    #[setter]
    fn set_keywords(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Keywords, "keywords_text")
    }

    #[getter]
    fn language(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Language, "language_text")
    }

    #[setter]
    fn set_language(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Language, "language_text")
    }

    #[getter]
    fn last_modified_by(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::LastModifiedBy, "lastModifiedBy_text")
    }

    #[setter]
    fn set_last_modified_by(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::LastModifiedBy, "lastModifiedBy_text")
    }

    #[getter]
    fn last_printed(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        stamp_get(slf, Stamp::LastPrinted, "lastPrinted_datetime")
    }

    #[setter]
    fn set_last_printed(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        stamp_set(slf, value, Stamp::LastPrinted, "lastPrinted_datetime")
    }

    #[getter]
    fn modified(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        stamp_get(slf, Stamp::Modified, "modified_datetime")
    }

    #[setter]
    fn set_modified(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        stamp_set(slf, value, Stamp::Modified, "modified_datetime")
    }

    #[getter]
    fn revision(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        match root(slf)? {
            Root::Ours(el) => {
                let n = el.get().read(py, core::revision_of)?;
                Ok(int_to_py(py, n)?.unbind())
            }
            Root::Other(other) => Ok(other.getattr("revision_number")?.unbind()),
        }
    }

    #[setter]
    fn set_revision(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let el = match root(slf)? {
            Root::Ours(el) => el,
            Root::Other(other) => return other.setattr("revision_number", value),
        };
        if !value.is_instance_of::<PyInt>() || value.lt(1)? {
            let message = PyString::new(py, REVISION_FORMAT).rem(value)?;
            return Err(PyValueError::new_err((message.unbind(),)));
        }
        let node = el.get().write(py, core::add_revision_element)?;
        let text = value.str()?;
        match text.to_cow() {
            Ok(text) => {
                let text = text.into_owned();
                element::write_answered(py, node, move |doc, node| {
                    core::set_revision_text(doc, node, &text)
                })
            }
            Err(e) => {
                element::write_answered(py, node, |doc, node| doc.set_text(node, None))?;
                Err(e)
            }
        }
    }

    #[getter]
    fn subject(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Subject, "subject_text")
    }

    #[setter]
    fn set_subject(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Subject, "subject_text")
    }

    #[getter]
    fn title(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Title, "title_text")
    }

    #[setter]
    fn set_title(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Title, "title_text")
    }

    #[getter]
    fn version(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        text_get(slf, Text::Version, "version_text")
    }

    #[setter]
    fn set_version(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        text_set(slf, value, Text::Version, "version_text")
    }
}

/// Instance of |CoreProperties| holding read/write Dublin Core doc properties.
///
/// Creates a default core properties part if one is not present (not common).
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "core_properties")]
pub(crate) fn package_core_properties<'py>(
    package: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = package.py();
    match package.call_method1("part_related_by", (rt::CORE_PROPERTIES,)) {
        Ok(part) => Ok(part),
        Err(e) if e.is_instance_of::<PyKeyError>(py) => {
            // CPython 3.9 can leave the fetched traceback on PyErr until it is converted.
            let missing = e.into_value(py);
            with_handled_exception(missing.bind(py), || {
                let core_props = py
                    .get_type::<CorePropertiesPart>()
                    .call_method1("default", (package,))?;
                package.call_method1("relate_to", (&core_props, rt::CORE_PROPERTIES))?;
                Ok(core_props)
            })
        }
        Err(e) => Err(e),
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<CorePropertiesPart>(m)?;
    kit::register_function_as(m, "_package_core_properties", package_core_properties_kit)?;
    Ok(())
}
