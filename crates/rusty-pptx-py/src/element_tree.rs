//! The tree `getroottree()` returns: lxml's `_ElementTree` over the document that holds the
//! element, with the root it had when the tree was asked for.

use pyo3::exceptions::{PyFutureWarning, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};
use rusty_pptx_core::xml::node_path::node_path;

use crate::element::{Element, element_arg, tree_xpath, wrap_opt};
use crate::kit;
use crate::kit::recursion::Reentry;

#[kit::pyclass(
    name = "_ElementTree",
    module = "rusty_pptx.oxml.xmlchemy",
    frozen,
    weakref
)]
pub struct ElementTree {
    root: Py<Element>,
}

pub(crate) fn tree_of<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, ElementTree>> {
    let py = el.py();
    let me = el.get();
    let (loc, found) = me.read_at(py, |doc, _| Ok(doc.root()))?;
    let root = match wrap_opt(py, &loc, Some(found))? {
        Some(root) => root.cast_into::<Element>()?,
        None => el.clone(),
    };
    kit::new(
        py,
        ElementTree {
            root: root.unbind(),
        },
    )
}

/// lxml's tree searches read a path that starts at `/` from the root, with a warning.
fn from_root<'py>(path: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = path.py();
    let Ok(text) = path.cast::<PyString>() else {
        return Ok(path.clone());
    };
    if !text.to_string_lossy().starts_with('/') {
        return Ok(path.clone());
    }
    let relative = PyString::new(py, ".").add(text)?;
    let message = format!(
        "This search incorrectly ignores the root element, and will be fixed in a future \
         version.  If you rely on the current behaviour, change it to {}",
        relative.repr()?
    );
    let message = std::ffi::CString::new(message)?;
    PyErr::warn(py, &py.get_type::<PyFutureWarning>(), &message, 1)?;
    Ok(relative)
}

impl ElementTree {
    fn search<'py>(
        &self,
        py: Python<'py>,
        method: &str,
        path: &Bound<'py, PyAny>,
        rest: &[(&str, Option<&Bound<'py, PyAny>>)],
    ) -> PyResult<Bound<'py, PyAny>> {
        let path = from_root(path)?;
        let given = PyDict::new(py);
        for (name, value) in rest {
            if let Some(value) = value {
                given.set_item(name, value)?;
            }
        }
        self.root
            .bind(py)
            .call_method(method, (path,), Some(&given))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl ElementTree {
    fn getroot<'py>(&self, py: Python<'py>) -> Bound<'py, Element> {
        self.root.bind(py).clone()
    }

    fn getpath(&self, py: Python<'_>, element: &Bound<'_, PyAny>) -> PyResult<String> {
        let element = element_arg(element, "element")?;
        if element.get().node_in(self.root.bind(py).get()).is_none() {
            return Err(PyValueError::new_err("Element is not in this tree."));
        }
        element.get().read(py, node_path)
    }

    #[pyo3(signature = (path, namespaces=None))]
    fn find<'py>(
        &self,
        py: Python<'py>,
        path: &Bound<'py, PyAny>,
        namespaces: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let _reentry = Reentry::enter(py)?;
        self.search(py, "find", path, &[("namespaces", namespaces)])
    }

    #[pyo3(signature = (path, namespaces=None))]
    fn findall<'py>(
        &self,
        py: Python<'py>,
        path: &Bound<'py, PyAny>,
        namespaces: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let _reentry = Reentry::enter(py)?;
        self.search(py, "findall", path, &[("namespaces", namespaces)])
    }

    #[pyo3(signature = (path, namespaces=None))]
    fn iterfind<'py>(
        &self,
        py: Python<'py>,
        path: &Bound<'py, PyAny>,
        namespaces: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let _reentry = Reentry::enter(py)?;
        self.search(py, "iterfind", path, &[("namespaces", namespaces)])
    }

    #[pyo3(signature = (path, default=None, namespaces=None))]
    fn findtext<'py>(
        &self,
        py: Python<'py>,
        path: &Bound<'py, PyAny>,
        default: Option<&Bound<'py, PyAny>>,
        namespaces: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let _reentry = Reentry::enter(py)?;
        self.search(
            py,
            "findtext",
            path,
            &[("default", default), ("namespaces", namespaces)],
        )
    }

    #[pyo3(name = "iter", signature = (*args, **kwargs))]
    fn iterate<'py>(
        &self,
        py: Python<'py>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let _reentry = Reentry::enter(py)?;
        self.root.bind(py).call_method("iter", args, kwargs)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn xpath<'py>(
        &self,
        py: Python<'py>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let _reentry = Reentry::enter(py)?;
        tree_xpath(self.root.bind(py), args, kwargs)
    }
}
