//! `pptx.parts.embeddedpackage`: a distinct OPC package (a workbook, a document, a presentation)
//! embedded in this one, and the three kinds of it python-pptx knows. A part is built the way
//! upstream builds it, by calling the class with its partname, content type, package and blob.

use crate::kit;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple, PyType};
use rusty_pptx_core::embedded::{
    DOCX_CONTENT_TYPE, DOCX_PARTNAME_TEMPLATE, OLE_PARTNAME_TEMPLATE, PPTX_CONTENT_TYPE,
    PPTX_PARTNAME_TEMPLATE, XLSX_CONTENT_TYPE, XLSX_PARTNAME_TEMPLATE,
};
use rusty_pptx_core::opc::constants::ct;

use crate::parts::{Part, blank_part};

const MODULE: &str = "rusty_pptx.parts.embeddedpackage";

/// A distinct OPC package, e.g. an Excel file, embedded in this PPTX package.
///
/// Has a partname like: `ppt/embeddings/Microsoft_Excel_Sheet1.xlsx`.
#[kit::pyclass(
    name = "EmbeddedPackagePart",
    module = "rusty_pptx.parts.embeddedpackage",
    extends = Part,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct EmbeddedPackagePart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.embeddedpackage.EmbeddedPackagePart", gc)]
impl EmbeddedPackagePart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        blank_part().add_subclass(EmbeddedPackagePart)
    }

    /// Return a new |EmbeddedPackagePart| subclass instance added to `package`.
    ///
    /// The subclass is determined by `prog_id` which corresponds to the "application" used to
    /// open the "file-type" of `object_blob`. The returned part contains the bytes of
    /// `object_blob` and has the content-type also determined by `prog_id`.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn factory<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [prog_id, object_blob, package] = kit::bind!(
            "pptx.parts.embeddedpackage.EmbeddedPackagePart.factory",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| crate::chart_part::wrong_count())?;
        let (prog_id, object_blob, package) = (&prog_id, &object_blob, &package);
        let py = cls.py();
        let module = py.import(MODULE)?;
        if !prog_id.is_instance(&module.getattr(intern!(py, "PROG_ID"))?)? {
            let partname = package
                .getattr(intern!(py, "next_partname"))?
                .call1((OLE_PARTNAME_TEMPLATE,))?;
            return cls.call1((partname, ct::OFC_OLE_OBJECT, package, object_blob));
        }
        let table = PyDict::new(py);
        let prog_ids = py
            .import("rusty_pptx.enum.shapes")?
            .getattr(intern!(py, "PROG_ID"))?;
        for (member, class) in [
            ("DOCX", "EmbeddedDocxPart"),
            ("PPTX", "EmbeddedPptxPart"),
            ("XLSX", "EmbeddedXlsxPart"),
        ] {
            table.set_item(prog_ids.getattr(member)?, module.getattr(class)?)?;
        }
        let Some(part_class) = table.get_item(prog_id)? else {
            return Err(pyo3::exceptions::PyKeyError::new_err((prog_id
                .clone()
                .unbind(),)));
        };
        part_class.call_method1(intern!(py, "new"), (object_blob, package))
    }

    /// Return new |EmbeddedPackagePart| subclass object.
    ///
    /// The returned part object contains `blob` and is added to `package`.
    #[classmethod]
    #[allow(clippy::new_ret_no_self)]
    #[pyo3(signature = (*args, **kwargs))]
    fn new<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [blob, package] = kit::bind!(
            "pptx.parts.embeddedpackage.EmbeddedPackagePart.new",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| crate::chart_part::wrong_count())?;
        let py = cls.py();
        let next_partname = package.getattr(intern!(py, "next_partname"))?;
        let template = cls.getattr(intern!(py, "partname_template"))?;
        let partname = next_partname.call1((template,))?;
        let content_type = cls.getattr(intern!(py, "content_type"))?;
        cls.call1((partname, content_type, &package, &blob))
    }
}

#[rustfmt::skip]
macro_rules! embedded_kind {
    ($rust:ident, $py:literal, $ledger:literal) => {
        #[kit::pyclass(
                                    name = $py,
                                    module = "rusty_pptx.parts.embeddedpackage",
                                    extends = EmbeddedPackagePart,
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
                blank_part()
                    .add_subclass(EmbeddedPackagePart)
                    .add_subclass($rust)
            }
        }
    };
}

embedded_kind!(
    EmbeddedDocxPart,
    "EmbeddedDocxPart",
    "pptx.parts.embeddedpackage.EmbeddedDocxPart"
);
embedded_kind!(
    EmbeddedPptxPart,
    "EmbeddedPptxPart",
    "pptx.parts.embeddedpackage.EmbeddedPptxPart"
);
embedded_kind!(
    EmbeddedXlsxPart,
    "EmbeddedXlsxPart",
    "pptx.parts.embeddedpackage.EmbeddedXlsxPart"
);

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<EmbeddedPackagePart>(m)?;
    kit::register::<EmbeddedDocxPart>(m)?;
    kit::register::<EmbeddedPptxPart>(m)?;
    kit::register::<EmbeddedXlsxPart>(m)?;
    kit::constant(
        m,
        "_EMBEDDED_DOCX_PARTNAME_TEMPLATE",
        DOCX_PARTNAME_TEMPLATE,
    )?;
    kit::constant(
        m,
        "_EMBEDDED_PPTX_PARTNAME_TEMPLATE",
        PPTX_PARTNAME_TEMPLATE,
    )?;
    kit::constant(
        m,
        "_EMBEDDED_XLSX_PARTNAME_TEMPLATE",
        XLSX_PARTNAME_TEMPLATE,
    )?;
    kit::constant(m, "_EMBEDDED_DOCX_CONTENT_TYPE", DOCX_CONTENT_TYPE)?;
    kit::constant(m, "_EMBEDDED_PPTX_CONTENT_TYPE", PPTX_CONTENT_TYPE)?;
    kit::constant(m, "_EMBEDDED_XLSX_CONTENT_TYPE", XLSX_CONTENT_TYPE)
}
