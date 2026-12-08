//! `rusty_pptx.fast`: a full parse of a deck into frozen Python objects.
//!
//! The classes are registered here under `Fast...` names (the module already holds `Slide`,
//! `Part` and others) and take their plain names, which `python/rusty_pptx/fast.py` re-exports.

use std::collections::HashMap;
use std::ffi::OsString;
use std::io::Read;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Instant;

use pyo3::IntoPyObjectExt;
use pyo3::basic::CompareOp;
use pyo3::exceptions::{
    PyIndexError, PyKeyError, PyOSError, PyOverflowError, PyRuntimeError, PyTypeError, PyValueError,
};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyBool, PyByteArray, PyBytes, PyDict, PyFloat, PyInt, PyList, PyMemoryView, PyString, PyTuple,
    PyType,
};
use rusty_pptx_core::fast::budget::MAX_ARCHIVE_BYTES;
use rusty_pptx_core::fast::model::{
    BulletModel, CategoriesModel, CellModel, ChartModel, CorePropsModel, DeckModel, Diagnostic,
    InventoryModel, MediaItemModel, Moment, NotesModel, ParagraphModel, PartModel, PictureModel,
    PlotModel, RelModel, RowModel, RunModel, SectionModel, SeriesModel, ShapeModel, SlideModel,
    TableModel, TextFrameModel, Underline,
};
use rusty_pptx_core::fast::{
    ChartDataModel, ExtractOptions, FastError, LeanIndex, MAX_INDENT, MediaError, SCHEMA_VERSION,
    SlideTextModel, extract_charts, extract_text, extract_with_options, member_name, metadata,
    read_part, thumbnail, to_markdown,
};
use rusty_pptx_core::opc::zipio::ZipArchive;
use rusty_pptx_core::opc::{DefaultRegistry, OpenOptions, Package, Seek, ZipMode};
use rusty_pptx_core::xml::default_parse_workers;

use crate::kit;
use crate::zipmode::zip_mode;

use schema::ClassSpec;

trait Get {
    type Out;
    fn get(&self, py: Python<'_>) -> Self::Out;
}

impl<T> Get for Py<T> {
    type Out = Py<T>;
    fn get(&self, py: Python<'_>) -> Py<T> {
        self.clone_ref(py)
    }
}

impl<T> Get for Option<Py<T>> {
    type Out = Option<Py<T>>;
    fn get(&self, py: Python<'_>) -> Option<Py<T>> {
        self.as_ref().map(|p| p.clone_ref(py))
    }
}

macro_rules! by_copy {
    ($($t:ty),* $(,)?) => {$(
        impl Get for $t {
            type Out = $t;
            fn get(&self, _: Python<'_>) -> $t {
                *self
            }
        }
    )*};
}

by_copy!(i64, u64, bool, f64, Option<i64>, Option<bool>);

impl Get for String {
    type Out = String;
    fn get(&self, _: Python<'_>) -> String {
        self.clone()
    }
}

impl Get for Option<String> {
    type Out = Option<String>;
    fn get(&self, _: Python<'_>) -> Option<String> {
        self.clone()
    }
}

impl Get for Vec<i64> {
    type Out = PyResult<Py<PyTuple>>;
    fn get(&self, py: Python<'_>) -> Self::Out {
        Ok(PyTuple::new(py, self.iter().copied())?.unbind())
    }
}

impl Get for Vec<u32> {
    type Out = PyResult<Py<PyTuple>>;
    fn get(&self, py: Python<'_>) -> Self::Out {
        Ok(PyTuple::new(py, self.iter().copied())?.unbind())
    }
}

impl Get for Option<Vec<u32>> {
    type Out = PyResult<Option<Py<PyTuple>>>;
    fn get(&self, py: Python<'_>) -> Self::Out {
        self.as_deref()
            .map(|path| Ok(PyTuple::new(py, path.iter().copied())?.unbind()))
            .transpose()
    }
}

/// A field as a plain Python value: scalars as they are, tuples as lists, objects as dicts.
trait Field {
    fn plain<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>>;
}

macro_rules! scalar_fields {
    ($($t:ty),* $(,)?) => {$(
        impl Field for $t {
            fn plain<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                self.clone().into_bound_py_any(py)
            }
        }
    )*};
}

scalar_fields!(
    i64,
    u64,
    bool,
    f64,
    Option<i64>,
    Option<bool>,
    Vec<i64>,
    Vec<u32>,
    Option<Vec<u32>>,
    String,
    Option<String>
);

impl<T> Field for Py<T> {
    fn plain<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        plain_object(self.bind(py).as_any())
    }
}

impl<T> Field for Option<Py<T>> {
    fn plain<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        match self {
            Some(object) => plain_object(object.bind(py).as_any()),
            None => Ok(py.None().into_bound(py)),
        }
    }
}

/// A field as a pickle, a comparison and a mirror see it.
trait Slot: Sized {
    /// The value the getter shows, children as the objects themselves.
    fn raw<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>>;
    /// The value from `obj`, which `schema::matches` has accepted.
    fn restore(obj: &Bound<'_, PyAny>) -> PyResult<Self>;
}

macro_rules! extracted_slots {
    ($($t:ty),* $(,)?) => {$(
        impl Slot for $t {
            fn raw<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                self.clone().into_bound_py_any(py)
            }

            fn restore(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
                obj.extract()
            }
        }
    )*};
}

extracted_slots!(
    i64,
    u64,
    bool,
    f64,
    Option<i64>,
    Option<bool>,
    String,
    Option<String>
);

impl Slot for Vec<i64> {
    fn raw<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyTuple::new(py, self.iter().copied())?.into_any())
    }

    fn restore(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        obj.extract()
    }
}

impl Slot for Vec<u32> {
    fn raw<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyTuple::new(py, self.iter().copied())?.into_any())
    }

    fn restore(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        obj.extract()
    }
}

impl Slot for Option<Vec<u32>> {
    fn raw<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        match self {
            Some(path) => path.raw(py),
            None => Ok(py.None().into_bound(py)),
        }
    }

    fn restore(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        obj.extract()
    }
}

impl<T: pyo3::PyTypeInfo> Slot for Py<T> {
    fn raw<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(self.bind(py).clone().into_any())
    }

    fn restore(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        Ok(obj.cast::<T>()?.clone().unbind())
    }
}

impl<T: pyo3::PyTypeInfo> Slot for Option<Py<T>> {
    fn raw<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        match self {
            Some(object) => Ok(object.bind(py).clone().into_any()),
            None => Ok(py.None().into_bound(py)),
        }
    }

    fn restore(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        if obj.is_none() {
            return Ok(None);
        }
        Ok(Some(obj.cast::<T>()?.clone().unbind()))
    }
}

/// The one NaN every NaN compares and hashes as.
fn nan_key(py: Python<'_>) -> Bound<'_, PyAny> {
    static NAN: PyOnceLock<Py<PyFloat>> = PyOnceLock::new();
    NAN.get_or_init(py, || PyFloat::new(py, f64::NAN).unbind())
        .bind(py)
        .clone()
        .into_any()
}

/// A value as the comparison and the hash read it: a float is a 1-tuple of itself with `-0.0` as
/// `0.0` and every NaN as one object, so that it never equals an int and the tuples above it
/// compare and hash by value.
fn norm<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    if let Ok(number) = obj.cast_exact::<PyFloat>() {
        let value = number.value();
        let key = if value.is_nan() {
            nan_key(py)
        } else if value == 0.0 {
            PyFloat::new(py, 0.0).into_any()
        } else {
            obj.clone()
        };
        return Ok(PyTuple::new(py, [key])?.into_any());
    }
    if let Ok(items) = obj.cast_exact::<PyTuple>() {
        let keys = items
            .iter()
            .map(|item| norm(&item))
            .collect::<PyResult<Vec<_>>>()?;
        return Ok(PyTuple::new(py, keys)?.into_any());
    }
    Ok(obj.clone())
}

fn restore_field<T: Slot>(
    py: Python<'_>,
    state: &Bound<'_, PyDict>,
    spec: &ClassSpec,
    name: &str,
) -> PyResult<T> {
    let field = spec.fields.iter().find(|f| f.name == name).ok_or_else(|| {
        PyRuntimeError::new_err(format!(
            "{}: the schema table has no field {name}",
            spec.name
        ))
    })?;
    let value = match state.get_item(name)? {
        Some(value) => value,
        None => match &field.default {
            Some(default) => default.value(py)?,
            None => {
                return Err(PyValueError::new_err(format!(
                    "{}: the state has no field {name}",
                    spec.name
                )));
            }
        },
    };
    if !schema::matches(py, &value, &field.ty) {
        return Err(PyTypeError::new_err(format!(
            "{}.{name}: expected {}, got {}",
            spec.name,
            field.ty,
            value.get_type().name()?
        )));
    }
    T::restore(&value)
}

fn check_keys(state: &Bound<'_, PyDict>, spec: &ClassSpec) -> PyResult<()> {
    for key in state.keys() {
        let known = key.cast_exact::<PyString>().ok().and_then(|k| {
            k.to_cow()
                .ok()
                .map(|k| spec.fields.iter().any(|f| f.name == &*k))
        });
        if known != Some(true) {
            return Err(PyValueError::new_err(format!(
                "{}: the state has the unknown field {}",
                spec.name,
                key.repr()?
            )));
        }
    }
    for field in spec.fields {
        if field.default.is_none() && !state.contains(field.name)? {
            return Err(PyValueError::new_err(format!(
                "{}: the state has no field {}",
                spec.name, field.name
            )));
        }
    }
    Ok(())
}

static RESTORER: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// What `__reduce__` returns: the restorer and `(version, class, state)`.
fn pickle_form<'py>(
    py: Python<'py>,
    class: &str,
    state: Bound<'py, PyDict>,
) -> PyResult<Bound<'py, PyTuple>> {
    let restorer = RESTORER
        .get(py)
        .ok_or_else(|| PyRuntimeError::new_err("the FAST restorer is not registered"))?
        .bind(py)
        .clone();
    let args = PyTuple::new(
        py,
        [
            SCHEMA_VERSION.into_bound_py_any(py)?,
            PyString::new(py, class).into_any(),
            state.into_any(),
        ],
    )?;
    PyTuple::new(py, [restorer, args.into_any()])
}

// rustfmt indents the class attribute further on every run.
#[rustfmt::skip]
macro_rules! fast_class {
    (no_gc $rust:ident, $name:literal, { $($f:ident : $t:ty),* $(,)? }, $repr:expr) => {
        #[kit::pyclass(name = $name, module = "rusty_pptx.fast", frozen)]
        pub(crate) struct $rust {
            $(#[gc(skip)] $f: $t),*
        }

        fast_class!(@methods [] $rust, $name, { $($f : $t),* }, $repr, {});
    };
    ($rust:ident, $name:literal, $fields:tt, $repr:expr) => {
        fast_class!($rust, $name, $fields, $repr, {});
    };
    ($rust:ident, $name:literal, { $($f:ident : $t:ty),* $(,)? }, $repr:expr, { $($extra:tt)* }) => {
        #[kit::pyclass(name = $name, module = "rusty_pptx.fast", frozen)]
        pub(crate) struct $rust {
            $($f: $t),*
        }

        fast_class!(@methods [gc] $rust, $name, { $($f : $t),* }, $repr, { $($extra)* });
    };
    (@methods [$($gc:ident)?] $rust:ident, $name:literal, { $($f:ident : $t:ty),* }, $repr:expr, { $($extra:tt)* }) => {
        impl $rust {
            /// The object as a dict of its public fields in schema order, led by `_`.
            pub(super) fn plain<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
                let out = PyDict::new(py);
                out.set_item("_", $name.strip_prefix("Fast").unwrap_or($name))?;
                $(out.set_item(stringify!($f).trim_start_matches("r#"), Field::plain(&self.$f, py)?)?;)*
                Ok(out)
            }
        }

        impl $rust {
            const CLASS: &'static str = match $name.as_bytes() {
                [b'F', b'a', b's', b't', rest @ ..] => match str::from_utf8(rest) {
                    Ok(public) => public,
                    Err(_) => $name,
                },
                _ => $name,
            };

            /// The public fields by name, children as the objects themselves.
            pub(super) fn state_dict<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
                let out = PyDict::new(py);
                $(out.set_item(stringify!($f).trim_start_matches("r#"), $crate::fast::Slot::raw(&self.$f, py)?)?;)*
                Ok(out)
            }

            /// The value the comparison and the hash read: the class name, then each field as
            /// `norm` sees it.
            fn value_key<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
                let keys: Vec<Bound<'py, PyAny>> = vec![
                    $crate::fast::PyString::new(py, Self::CLASS).into_any(),
                    $($crate::fast::norm(&$crate::fast::Slot::raw(&self.$f, py)?)?),*
                ];
                $crate::fast::PyTuple::new(py, keys)
            }

            /// The object restored from `state`, after every field is checked.
            pub(super) fn restore_state(
                py: Python<'_>,
                state: &Bound<'_, PyDict>,
                spec: &$crate::fast::ClassSpec,
            ) -> PyResult<Py<PyAny>> {
                $crate::fast::check_keys(state, spec)?;
                $(let $f: $t = $crate::fast::restore_field(py, state, spec, stringify!($f).trim_start_matches("r#"))?;)*
                Ok(kit::new(py, $rust { $($f),* })?.into_any().unbind())
            }
        }

        #[guard_macros::guarded_methods]
        #[kit::pymethods($($gc)?)]
        impl $rust {
            $(
                #[getter]
                fn $f(&self, py: Python<'_>) -> <$t as Get>::Out {
                    Get::get(&self.$f, py)
                }
            )*

            fn __repr__(&self, py: Python<'_>) -> String {
                let describe: fn(&Self, Python<'_>) -> String = $repr;
                describe(self, py)
            }

            fn __richcmp__(
                &self,
                py: Python<'_>,
                other: &Bound<'_, PyAny>,
                op: $crate::fast::CompareOp,
            ) -> PyResult<Py<PyAny>> {
                if !matches!(op, $crate::fast::CompareOp::Eq | $crate::fast::CompareOp::Ne) {
                    return Ok(py.NotImplemented());
                }
                let Ok(other) = other.cast_exact::<Self>() else {
                    return Ok(py.NotImplemented());
                };
                let _reentry = kit::recursion::Reentry::enter(py)?;
                let equal = std::ptr::eq(self, other.get())
                    || self.value_key(py)?.eq(other.get().value_key(py)?)?;
                Ok($crate::fast::PyBool::new(py, equal == matches!(op, $crate::fast::CompareOp::Eq))
                    .to_owned()
                    .into_any()
                    .unbind())
            }

            fn __hash__(&self, py: Python<'_>) -> PyResult<isize> {
                let _reentry = kit::recursion::Reentry::enter(py)?;
                self.value_key(py)?.hash()
            }

            fn __reduce__<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
                $crate::fast::pickle_form(py, Self::CLASS, self.state_dict(py)?)
            }

            fn __copy__(slf: Py<Self>) -> Py<Self> {
                slf
            }

            fn __deepcopy__(slf: Py<Self>, _memo: &Bound<'_, PyAny>) -> Py<Self> {
                slf
            }

            $($extra)*
        }
    };
}

fn plain_object<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    if obj.is_none()
        || obj.is_instance_of::<PyString>()
        || obj.is_instance_of::<PyBool>()
        || obj.is_instance_of::<PyInt>()
        || obj.is_instance_of::<PyFloat>()
    {
        return Ok(obj.clone());
    }
    if let Ok(items) = obj.cast::<PyTuple>() {
        let plain = items
            .iter()
            .map(|item| plain_object(&item))
            .collect::<PyResult<Vec<_>>>()?;
        return Ok(PyList::new(py, plain)?.into_any());
    }
    macro_rules! classes {
        ($($class:ident),* $(,)?) => {$(
            if let Ok(found) = obj.cast::<$class>() {
                return Ok(found.get().plain(py)?.into_any());
            }
        )*};
    }
    classes!(
        Shape,
        Paragraph,
        Run,
        Cell,
        Series,
        Plot,
        Row,
        Table,
        TextFrame,
        Slide,
        Notes,
        Placeholder,
        Section,
        Bullet,
        Picture,
        Chart,
        ChartData,
        ChartNumberFormat,
        DeckDiff,
        ReplaceReport,
        FillReport,
        SlideRef,
        SlideMove,
        ShapeChange,
        TextChange,
        TextSpan,
        Categories,
        Part,
        Relationship,
        DiagnosticObject,
        CoreProperties,
        Inventory,
        MediaItem,
        SlideText,
        Hit,
        SelectReport,
        SplitReport,
        MergeReport,
        Deck,
    );
    if obj.hasattr("isoformat")? {
        return obj.call_method0("isoformat");
    }
    Err(PyTypeError::new_err(format!(
        "cannot convert a {} to a plain value",
        obj.get_type().name()?
    )))
}

mod chart_data;

mod schema;
mod schema_table;

use chart_data::{ChartData, ChartNumberFormat};

mod diff;

use diff::{DeckDiff, ShapeChange, SlideMove, SlideRef, TextChange, TextSpan};

mod edit;

use edit::ReplaceReport;

mod template;

use template::FillReport;

mod batch;

use batch::Hit;
use slides::{MergeReport, SelectReport, SplitReport};

fn size(items: &Py<PyTuple>, py: Python<'_>) -> usize {
    items.bind(py).len()
}

/// `repr` of a string out of the file, so a line break or a control character cannot split a repr.
fn quoted(text: &Py<PyString>, py: Python<'_>) -> String {
    text.bind(py)
        .repr()
        .map_or_else(|_| String::new(), |r| r.to_string())
}

fast_class!(
    Deck,
    "FastDeck",
    {
        schema_version: i64,
        slide_width: Option<i64>,
        slide_height: Option<i64>,
        core_properties: Option<Py<CoreProperties>>,
        slides: Py<PyTuple>,
        parts: Py<PyTuple>,
        relationships: Py<PyTuple>,
        diagnostics: Py<PyTuple>,
        sections: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Deck slides={} diagnostics={}>",
        size(&s.slides, py),
        size(&s.diagnostics, py)
    ),
    {
        /// TODO(docs): the deck as dicts, lists and JSON-ready scalars.
        fn to_dict<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
            self.plain(py)
        }

        /// TODO(docs): the deck as compact UTF-8 JSON.
        fn to_json<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyBytes>> {
            let tree = self.plain(py)?;
            let options = PyDict::new(py);
            options.set_item("ensure_ascii", false)?;
            options.set_item("allow_nan", false)?;
            options.set_item("separators", (",", ":"))?;
            let text = py
                .import("json")?
                .call_method("dumps", (tree,), Some(&options))?;
            let bytes = text.call_method1("encode", ("utf-8",))?;
            Ok(bytes.cast_into::<PyBytes>()?)
        }
    }
);

fast_class!(
    CoreProperties,
    "FastCoreProperties",
    {
        title: Py<PyString>,
        subject: Py<PyString>,
        author: Py<PyString>,
        keywords: Py<PyString>,
        comments: Py<PyString>,
        category: Py<PyString>,
        last_modified_by: Py<PyString>,
        content_status: Py<PyString>,
        identifier: Py<PyString>,
        language: Py<PyString>,
        version: Py<PyString>,
        revision: Py<PyAny>,
        created: Option<Py<PyAny>>,
        modified: Option<Py<PyAny>>,
        last_printed: Option<Py<PyAny>>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.CoreProperties title={}>",
        quoted(&s.title, py)
    )
);

fast_class!(
    Inventory,
    "FastInventory",
    {
        slide_count: i64,
        slide_width: Option<i64>,
        slide_height: Option<i64>,
        layouts_used: Py<PyTuple>,
        fonts_used: Py<PyTuple>,
        shape_counts: Py<PyTuple>,
        media: Py<PyTuple>,
        external_links: Py<PyTuple>,
        has_notes_count: i64,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Inventory slides={} media={}>",
        s.slide_count,
        size(&s.media, py)
    )
);

fast_class!(
    MediaItem,
    "FastMediaItem",
    {
        partname: Py<PyString>,
        content_type: Option<Py<PyString>>,
        compressed_size: u64,
        stored_size: u64,
        output_name: Option<Py<PyString>>,
    },
    |s, py| format!("<rusty_pptx.fast.MediaItem {}>", quoted(&s.partname, py))
);

fast_class!(
    Part,
    "FastPart",
    {
        partname: Py<PyString>,
        content_type: Option<Py<PyString>>,
        relationships: Py<PyTuple>,
    },
    |s, py| format!("<rusty_pptx.fast.Part {}>", quoted(&s.partname, py))
);

fast_class!(
    Relationship,
    "FastRelationship",
    {
        r_id: Py<PyString>,
        reltype: Py<PyString>,
        target: Py<PyString>,
        is_external: bool,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Relationship {} -> {}>",
        quoted(&s.r_id, py),
        quoted(&s.target, py)
    )
);

fast_class!(
    Slide,
    "FastSlide",
    {
        index: i64,
        slide_id: i64,
        partname: Py<PyString>,
        name: Py<PyString>,
        layout_partname: Option<Py<PyString>>,
        layout_name: Option<Py<PyString>>,
        shapes: Py<PyTuple>,
        notes: Option<Py<Notes>>,
        relationships: Py<PyTuple>,
        hidden: bool,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Slide index={} shapes={}>",
        s.index,
        size(&s.shapes, py)
    )
);

fast_class!(
    Notes,
    "FastNotes",
    {
        partname: Py<PyString>,
        text_frame: Option<Py<TextFrame>>,
    },
    |s, py| format!("<rusty_pptx.fast.Notes {}>", quoted(&s.partname, py))
);

fast_class!(
    Shape,
    "FastShape",
    {
        slide_index: i64,
        slide_id: i64,
        path: Vec<u32>,
        shape_id: i64,
        name: Py<PyString>,
        kind: Py<PyString>,
        left: Option<i64>,
        top: Option<i64>,
        width: Option<i64>,
        height: Option<i64>,
        rotation: f64,
        placeholder: Option<Py<Placeholder>>,
        text_frame: Option<Py<TextFrame>>,
        table: Option<Py<Table>>,
        chart: Option<Py<Chart>>,
        picture: Option<Py<Picture>>,
        shapes: Py<PyTuple>,
        hidden: bool,
        alt_text: Option<Py<PyString>>,
        alt_title: Option<Py<PyString>>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Shape slide={} path={:?} kind={} id={}>",
        s.slide_index,
        s.path,
        s.kind.bind(py),
        s.shape_id
    )
);

fast_class!(
    Section,
    "FastSection",
    {
        section_id: Option<Py<PyString>>,
        name: Option<Py<PyString>>,
        slide_ids: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Section {} slides={}>",
        s.name
            .as_ref()
            .map_or_else(|| "None".to_owned(), |name| quoted(name, py)),
        size(&s.slide_ids, py)
    )
);

fast_class!(
    Placeholder,
    "FastPlaceholder",
    {
        r#type: Py<PyString>,
        idx: i64,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Placeholder {} idx={}>",
        s.r#type.bind(py),
        s.idx
    )
);

fast_class!(
    TextFrame,
    "FastTextFrame",
    {
        paragraphs: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.TextFrame paragraphs={}>",
        size(&s.paragraphs, py)
    )
);

fast_class!(
    Paragraph,
    "FastParagraph",
    {
        slide_index: i64,
        slide_id: i64,
        path: Vec<u32>,
        level: i64,
        text: Py<PyString>,
        runs: Py<PyTuple>,
        bullet: Option<Py<Bullet>>,
    },
    |s, _| format!(
        "<rusty_pptx.fast.Paragraph slide={} path={:?}>",
        s.slide_index, s.path
    )
);

fast_class!(
    Bullet,
    "FastBullet",
    {
        kind: Py<PyString>,
        char: Option<Py<PyString>>,
        scheme: Option<Py<PyString>>,
        start_at: Option<i64>,
    },
    |s, py| {
        let detail = s.char.as_ref().or(s.scheme.as_ref());
        format!(
            "<rusty_pptx.fast.Bullet {}{}>",
            s.kind.bind(py),
            detail.map_or_else(String::new, |text| format!(" {}", quoted(text, py)))
        )
    }
);

fast_class!(
    Run,
    "FastRun",
    {
        slide_index: i64,
        slide_id: i64,
        path: Vec<u32>,
        text: Py<PyString>,
        bold: Option<bool>,
        italic: Option<bool>,
        underline: Py<PyAny>,
        size: Option<i64>,
        font_name: Option<Py<PyString>>,
        hyperlink: Option<Py<PyString>>,
    },
    |s, _| format!(
        "<rusty_pptx.fast.Run slide={} path={:?}>",
        s.slide_index, s.path
    )
);

fast_class!(
    Table,
    "FastTable",
    {
        column_widths: Py<PyTuple>,
        rows: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Table rows={} columns={}>",
        size(&s.rows, py),
        size(&s.column_widths, py)
    )
);

fast_class!(
    Row,
    "FastRow",
    {
        height: i64,
        cells: Py<PyTuple>,
    },
    |s, py| format!("<rusty_pptx.fast.Row cells={}>", size(&s.cells, py))
);

fast_class!(
    Cell,
    "FastCell",
    {
        slide_index: i64,
        slide_id: i64,
        path: Vec<u32>,
        text_frame: Option<Py<TextFrame>>,
        is_merge_origin: bool,
        is_spanned: bool,
        span_height: i64,
        span_width: i64,
    },
    |s, _| format!(
        "<rusty_pptx.fast.Cell slide={} path={:?}>",
        s.slide_index, s.path
    )
);

fast_class!(
    Picture,
    "FastPicture",
    {
        r_id: Option<Py<PyString>>,
        partname: Option<Py<PyString>>,
        content_type: Option<Py<PyString>>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Picture {}>",
        s.partname
            .as_ref()
            .map_or_else(|| "unresolved".to_owned(), |p| quoted(p, py))
    )
);

fast_class!(
    Chart,
    "FastChart",
    {
        partname: Py<PyString>,
        chart_type: Option<Py<PyString>>,
        plots: Py<PyTuple>,
        title: Option<Py<PyString>>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Chart {} plots={}>",
        quoted(&s.partname, py),
        size(&s.plots, py)
    )
);

fast_class!(
    Plot,
    "FastPlot",
    {
        slide_index: i64,
        slide_id: i64,
        path: Vec<u32>,
        kind: Py<PyString>,
        categories: Py<Categories>,
        series: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Plot {} series={}>",
        s.kind.bind(py),
        size(&s.series, py)
    )
);

fast_class!(
    Categories,
    "FastCategories",
    {
        labels: Py<PyTuple>,
        depth: i64,
        flattened_labels: Py<PyTuple>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Categories labels={} depth={}>",
        size(&s.labels, py),
        s.depth
    )
);

fast_class!(
    Series,
    "FastSeries",
    {
        slide_index: i64,
        slide_id: i64,
        path: Vec<u32>,
        name: Py<PyString>,
        index: i64,
        values: Py<PyTuple>,
        x_values: Option<Py<PyTuple>>,
        bubble_sizes: Option<Py<PyTuple>>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Series {} index={}>",
        quoted(&s.name, py),
        s.index
    )
);

fast_class!(
    DiagnosticObject,
    "FastDiagnostic",
    {
        code: Py<PyString>,
        message: Py<PyString>,
        partname: Option<Py<PyString>>,
        slide_index: Option<i64>,
        path: Option<Vec<u32>>,
    },
    |s, py| format!(
        "<rusty_pptx.fast.Diagnostic {}: {}>",
        s.code.bind(py),
        quoted(&s.message, py)
    )
);

struct Materialise<'py> {
    py: Python<'py>,
    statics: HashMap<&'static str, Py<PyString>>,
    shared: HashMap<String, Py<PyString>>,
    /// Chart titles by allocation; the `Arc` keeps its address from being used again.
    texts: HashMap<usize, (Arc<str>, Py<PyString>)>,
    datetime: Option<Bound<'py, PyAny>>,
    bullets: HashMap<Arc<BulletModel>, Py<Bullet>>,
    bullets_at: HashMap<usize, (Arc<BulletModel>, Py<Bullet>)>,
    slide_index: i64,
    slide_id: i64,
    path: Vec<u32>,
}

type Items<T> = Vec<Py<T>>;

/// The deck-level objects a deck and a lazy handle's header both carry.
struct Header {
    parts: Items<Part>,
    part_relationships: Vec<Py<PyTuple>>,
    core_properties: Option<Py<CoreProperties>>,
    relationships: Py<PyTuple>,
    diagnostics: Py<PyTuple>,
    sections: Py<PyTuple>,
}

impl<'py> Materialise<'py> {
    fn new(py: Python<'py>) -> Self {
        Materialise {
            py,
            statics: HashMap::new(),
            shared: HashMap::new(),
            texts: HashMap::new(),
            datetime: None,
            bullets: HashMap::new(),
            bullets_at: HashMap::new(),
            slide_index: 0,
            slide_id: 0,
            path: Vec::new(),
        }
    }

    fn string(&self, text: &str) -> Py<PyString> {
        PyString::new(self.py, text).unbind()
    }

    fn ostring(&self, text: Option<&str>) -> Option<Py<PyString>> {
        text.map(|t| self.string(t))
    }

    fn title(&mut self, text: Option<&Arc<str>>) -> Option<Py<PyString>> {
        text.map(|text| self.shared_text(text))
    }

    /// One object for each allocation the core shares, found by address.
    fn shared_text(&mut self, text: &Arc<str>) -> Py<PyString> {
        let key = Arc::as_ptr(text).cast::<u8>() as usize;
        let py = self.py;
        let (_, made) = self
            .texts
            .entry(key)
            .or_insert_with(|| (Arc::clone(text), PyString::new(py, text).unbind()));
        made.clone_ref(py)
    }

    /// A string that repeats across the deck, made once per parse.
    fn repeated(&mut self, text: &str) -> Py<PyString> {
        if let Some(found) = self.shared.get(text) {
            return found.clone_ref(self.py);
        }
        let made = self.string(text);
        self.shared.insert(text.to_owned(), made.clone_ref(self.py));
        made
    }

    fn orepeated(&mut self, text: Option<&str>) -> Option<Py<PyString>> {
        text.map(|t| self.repeated(t))
    }

    fn name(&mut self, text: &'static str) -> Py<PyString> {
        if let Some(found) = self.statics.get(text) {
            return found.clone_ref(self.py);
        }
        let made = self.string(text);
        self.statics.insert(text, made.clone_ref(self.py));
        made
    }

    fn tuple<T: pyo3::PyTypeInfo>(&self, items: Items<T>) -> PyResult<Py<PyTuple>> {
        Ok(PyTuple::new(self.py, items)?.unbind())
    }

    fn numbers(&self, values: &[Option<f64>]) -> PyResult<Py<PyTuple>> {
        Ok(PyTuple::new(self.py, values.iter().copied())?.unbind())
    }

    fn at<R>(&mut self, step: u32, build: impl FnOnce(&mut Self) -> R) -> R {
        self.path.push(step);
        let out = build(self);
        self.path.pop();
        out
    }

    fn header(&mut self, model: &DeckModel) -> PyResult<Header> {
        let mut parts = Vec::with_capacity(model.parts.len());
        let mut part_relationships = Vec::with_capacity(model.parts.len());
        for part in &model.parts {
            let (object, relationships) = self.part(part)?;
            parts.push(object);
            part_relationships.push(relationships);
        }
        let core_properties = model
            .core_properties
            .as_ref()
            .map(|props| self.core_properties(props))
            .transpose()?;
        let relationships = self.relationships(&model.relationships)?;
        let diagnostics = model
            .diagnostics
            .iter()
            .map(|d| self.diagnostic(d))
            .collect::<PyResult<Items<DiagnosticObject>>>()?;
        let diagnostics = self.tuple(diagnostics)?;
        let sections = model
            .sections
            .iter()
            .map(|s| self.section(s))
            .collect::<PyResult<Items<Section>>>()?;
        let sections = self.tuple(sections)?;
        Ok(Header {
            parts,
            part_relationships,
            core_properties,
            relationships,
            diagnostics,
            sections,
        })
    }

    fn assemble(
        &mut self,
        model: &DeckModel,
        header: Header,
        slides: Items<Slide>,
    ) -> PyResult<Py<Deck>> {
        let deck = Deck {
            schema_version: SCHEMA_VERSION,
            slide_width: model.slide_width,
            slide_height: model.slide_height,
            core_properties: header.core_properties,
            slides: self.tuple(slides)?,
            parts: self.tuple(header.parts)?,
            relationships: header.relationships,
            diagnostics: header.diagnostics,
            sections: header.sections,
        };
        Ok(kit::new(self.py, deck)?.unbind())
    }

    /// The whole deck. Each slide's model is dropped as soon as its objects exist.
    fn deck(&mut self, mut model: DeckModel) -> PyResult<Py<Deck>> {
        let py = self.py;
        let source = std::mem::take(&mut model.slides);
        let header = self.header(&model)?;
        let empty = PyTuple::empty(py).unbind();
        let mut slides = Vec::with_capacity(source.len());
        for slide in source {
            let shared = slide
                .part_index
                .and_then(|i| header.part_relationships.get(i))
                .map_or_else(|| empty.clone_ref(py), |t| t.clone_ref(py));
            slides.push(self.slide(&slide, shared)?);
        }
        self.assemble(&model, header, slides)
    }

    /// The deck-level fields of a lazy handle, with no slides.
    fn deck_header(&mut self, model: &DeckModel) -> PyResult<Py<Deck>> {
        let header = self.header(model)?;
        self.assemble(model, header, Vec::new())
    }

    /// One slide of a lazy handle, with relationships of its own.
    fn lazy_slide(&mut self, model: &DeckModel, index: usize) -> PyResult<Py<Slide>> {
        let slide = &model.slides[index];
        let shared = match slide.part_index.and_then(|i| model.parts.get(i)) {
            Some(part) => self.relationships(&part.relationships)?,
            None => PyTuple::empty(self.py).unbind(),
        };
        self.slide(slide, shared)
    }

    fn section(&mut self, section: &SectionModel) -> PyResult<Py<Section>> {
        let object = Section {
            section_id: self.ostring(section.section_id.as_deref()),
            name: self.ostring(section.name.as_deref()),
            slide_ids: PyTuple::new(self.py, &section.slide_ids)?.unbind(),
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn part(&mut self, part: &PartModel) -> PyResult<(Py<Part>, Py<PyTuple>)> {
        let relationships = self.relationships(&part.relationships)?;
        let object = Part {
            partname: self.string(&part.partname),
            content_type: self.orepeated(part.content_type.as_deref()),
            relationships: relationships.clone_ref(self.py),
        };
        Ok((kit::new(self.py, object)?.unbind(), relationships))
    }

    fn relationships(&mut self, rels: &[RelModel]) -> PyResult<Py<PyTuple>> {
        let mut out = Vec::with_capacity(rels.len());
        for rel in rels {
            let object = Relationship {
                r_id: self.string(&rel.r_id),
                reltype: self.repeated(&rel.reltype),
                target: self.string(&rel.target),
                is_external: rel.is_external,
            };
            out.push(kit::new(self.py, object)?.unbind());
        }
        self.tuple::<Relationship>(out)
    }

    fn moment(&mut self, moment: Option<Moment>) -> PyResult<Option<Py<PyAny>>> {
        let Some(m) = moment else {
            return Ok(None);
        };
        if self.datetime.is_none() {
            self.datetime = Some(self.py.import("datetime")?.getattr("datetime")?);
        }
        let class = self.datetime.as_ref().expect("set above");
        let made = class.call1((m.year, m.month, m.day, m.hour, m.minute, m.second))?;
        Ok(Some(made.unbind()))
    }

    fn core_properties(&mut self, props: &CorePropsModel) -> PyResult<Py<CoreProperties>> {
        let object = CoreProperties {
            title: self.string(&props.title),
            subject: self.string(&props.subject),
            author: self.string(&props.author),
            keywords: self.string(&props.keywords),
            comments: self.string(&props.comments),
            category: self.string(&props.category),
            last_modified_by: self.string(&props.last_modified_by),
            content_status: self.string(&props.content_status),
            identifier: self.string(&props.identifier),
            language: self.string(&props.language),
            version: self.string(&props.version),
            revision: kit::text::int_to_py(self.py, props.revision.clone())?.unbind(),
            created: self.moment(props.created)?,
            modified: self.moment(props.modified)?,
            last_printed: self.moment(props.last_printed)?,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn media_item(&mut self, item: &MediaItemModel) -> PyResult<Py<MediaItem>> {
        let object = MediaItem {
            partname: self.string(&item.partname),
            content_type: item.content_type.as_deref().map(|t| self.repeated(t)),
            compressed_size: item.compressed_size,
            stored_size: item.stored_size,
            output_name: self.ostring(item.output_name.as_deref()),
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn media_items(&mut self, items: &[MediaItemModel]) -> PyResult<Py<PyTuple>> {
        let items = items
            .iter()
            .map(|item| self.media_item(item))
            .collect::<PyResult<Items<MediaItem>>>()?;
        self.tuple(items)
    }

    fn inventory(&mut self, model: &InventoryModel) -> PyResult<Py<Inventory>> {
        let py = self.py;
        let strings = |items: &[String]| -> PyResult<Py<PyTuple>> {
            Ok(PyTuple::new(py, items.iter().map(|s| PyString::new(py, s)))?.unbind())
        };
        let layouts = model
            .layouts_used
            .iter()
            .map(|(partname, name)| PyTuple::new(py, [partname, name]))
            .collect::<PyResult<Vec<_>>>()?;
        let counts = model
            .shape_counts
            .iter()
            .map(|(kind, n)| (*kind, *n).into_pyobject(py))
            .collect::<PyResult<Vec<_>>>()?;
        let object = Inventory {
            slide_count: model.slide_count,
            slide_width: model.slide_width,
            slide_height: model.slide_height,
            layouts_used: PyTuple::new(py, layouts)?.unbind(),
            fonts_used: strings(&model.fonts_used)?,
            shape_counts: PyTuple::new(py, counts)?.unbind(),
            media: self.media_items(&model.media)?,
            external_links: strings(&model.external_links)?,
            has_notes_count: model.has_notes_count,
        };
        Ok(kit::new(py, object)?.unbind())
    }

    fn diagnostic(&mut self, d: &Diagnostic) -> PyResult<Py<DiagnosticObject>> {
        let object = DiagnosticObject {
            code: self.name(d.code),
            message: self.string(&d.message),
            partname: self.ostring(d.partname.as_deref()),
            slide_index: d.slide_index,
            path: d.path.clone(),
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn slide(&mut self, slide: &SlideModel, relationships: Py<PyTuple>) -> PyResult<Py<Slide>> {
        self.slide_index = slide.index;
        self.slide_id = slide.slide_id;
        self.path.clear();
        let shapes = self.shapes(&slide.shapes)?;
        let notes = slide.notes.as_ref().map(|n| self.notes(n)).transpose()?;
        let object = Slide {
            index: slide.index,
            slide_id: slide.slide_id,
            partname: self.string(&slide.partname),
            name: self.string(&slide.name),
            layout_partname: self.ostring(slide.layout_partname.as_deref()),
            layout_name: self.orepeated(slide.layout_name.as_deref()),
            shapes,
            notes,
            relationships,
            hidden: slide.hidden,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn notes(&mut self, notes: &NotesModel) -> PyResult<Py<Notes>> {
        self.path.clear();
        let text_frame = match &notes.text_frame {
            Some(frame) => {
                let index = notes.placeholder_index;
                Some(self.at(index, |m| m.text_frame(frame))?)
            }
            None => None,
        };
        let object = Notes {
            partname: self.string(&notes.partname),
            text_frame,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn shapes(&mut self, shapes: &[ShapeModel]) -> PyResult<Py<PyTuple>> {
        let mut out = Vec::with_capacity(shapes.len());
        for (i, shape) in shapes.iter().enumerate() {
            out.push(self.at(i as u32, |m| m.shape(shape))?);
        }
        self.tuple(out)
    }

    fn shape(&mut self, shape: &ShapeModel) -> PyResult<Py<Shape>> {
        let children = self.shapes(&shape.shapes)?;
        let text_frame = shape
            .text_frame
            .as_ref()
            .map(|f| self.text_frame(f))
            .transpose()?;
        let table = shape.table.as_ref().map(|t| self.table(t)).transpose()?;
        let chart = shape.chart.as_ref().map(|c| self.chart(c)).transpose()?;
        let picture = shape
            .picture
            .as_ref()
            .map(|p| self.picture(p))
            .transpose()?;
        let placeholder = match &shape.placeholder {
            Some(ph) => {
                let object = Placeholder {
                    r#type: self.name(ph.ty),
                    idx: ph.idx,
                };
                Some(kit::new(self.py, object)?.unbind())
            }
            None => None,
        };
        let object = Shape {
            slide_index: self.slide_index,
            slide_id: self.slide_id,
            path: self.path.clone(),
            shape_id: shape.shape_id,
            name: self.string(&shape.name),
            kind: self.name(shape.kind),
            left: shape.left,
            top: shape.top,
            width: shape.width,
            height: shape.height,
            rotation: shape.rotation,
            placeholder,
            text_frame,
            table,
            chart,
            picture,
            shapes: children,
            hidden: shape.hidden,
            alt_text: self.ostring(shape.alt_text.as_deref()),
            alt_title: self.ostring(shape.alt_title.as_deref()),
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn text_frame(&mut self, frame: &TextFrameModel) -> PyResult<Py<TextFrame>> {
        let mut paragraphs = Vec::with_capacity(frame.paragraphs.len());
        for (i, paragraph) in frame.paragraphs.iter().enumerate() {
            paragraphs.push(self.at(i as u32, |m| m.paragraph(paragraph))?);
        }
        let object = TextFrame {
            paragraphs: self.tuple(paragraphs)?,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn paragraph(&mut self, paragraph: &ParagraphModel) -> PyResult<Py<Paragraph>> {
        let mut runs = Vec::with_capacity(paragraph.runs.len());
        for (i, run) in paragraph.runs.iter().enumerate() {
            runs.push(self.at(i as u32, |m| m.run(run))?);
        }
        let object = Paragraph {
            slide_index: self.slide_index,
            slide_id: self.slide_id,
            path: self.path.clone(),
            level: paragraph.level,
            text: self.string(&paragraph.text),
            runs: self.tuple(runs)?,
            bullet: paragraph
                .bullet
                .as_ref()
                .map(|b| self.bullet(b))
                .transpose()?,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    /// Equal markers of a parse are one object. A style source's marker is found by address,
    /// so that a long one is hashed once and not at every paragraph.
    fn bullet(&mut self, bullet: &Arc<BulletModel>) -> PyResult<Py<Bullet>> {
        let address = Arc::as_ptr(bullet) as usize;
        if let Some((_, found)) = self.bullets_at.get(&address) {
            return Ok(found.clone_ref(self.py));
        }
        if let Some(found) = self.bullets.get(bullet) {
            let found = found.clone_ref(self.py);
            self.bullets_at
                .insert(address, (Arc::clone(bullet), found.clone_ref(self.py)));
            return Ok(found);
        }
        let object = Bullet {
            kind: self.name(bullet.kind),
            char: self.orepeated(bullet.char.as_deref()),
            scheme: self.orepeated(bullet.scheme.as_deref()),
            start_at: bullet.start_at,
        };
        let made = kit::new(self.py, object)?.unbind();
        self.bullets
            .insert(Arc::clone(bullet), made.clone_ref(self.py));
        self.bullets_at
            .insert(address, (Arc::clone(bullet), made.clone_ref(self.py)));
        Ok(made)
    }

    fn run(&mut self, run: &RunModel) -> PyResult<Py<Run>> {
        let py = self.py;
        let underline = match &run.underline {
            Underline::Absent => py.None(),
            Underline::None => PyBool::new(py, false).to_owned().into_any().unbind(),
            Underline::Single => PyBool::new(py, true).to_owned().into_any().unbind(),
            Underline::Other(token) => self.string(token).into_any(),
        };
        let object = Run {
            slide_index: self.slide_index,
            slide_id: self.slide_id,
            path: self.path.clone(),
            text: self.string(&run.text),
            bold: run.bold,
            italic: run.italic,
            underline,
            size: run.size,
            font_name: self.orepeated(run.font_name.as_deref()),
            hyperlink: self.ostring(run.hyperlink.as_deref()),
        };
        Ok(kit::new(py, object)?.unbind())
    }

    fn table(&mut self, table: &TableModel) -> PyResult<Py<Table>> {
        let widths = PyTuple::new(self.py, table.column_widths.iter().copied())?.unbind();
        let mut rows = Vec::with_capacity(table.rows.len());
        for (i, row) in table.rows.iter().enumerate() {
            rows.push(self.at(i as u32, |m| m.row(row))?);
        }
        let object = Table {
            column_widths: widths,
            rows: self.tuple(rows)?,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn row(&mut self, row: &RowModel) -> PyResult<Py<Row>> {
        let mut cells = Vec::with_capacity(row.cells.len());
        for (i, cell) in row.cells.iter().enumerate() {
            cells.push(self.at(i as u32, |m| m.cell(cell))?);
        }
        let object = Row {
            height: row.height,
            cells: self.tuple(cells)?,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn cell(&mut self, cell: &CellModel) -> PyResult<Py<Cell>> {
        let text_frame = cell
            .text_frame
            .as_ref()
            .map(|f| self.text_frame(f))
            .transpose()?;
        let object = Cell {
            slide_index: self.slide_index,
            slide_id: self.slide_id,
            path: self.path.clone(),
            text_frame,
            is_merge_origin: cell.is_merge_origin,
            is_spanned: cell.is_spanned,
            span_height: cell.span_height,
            span_width: cell.span_width,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn picture(&mut self, picture: &PictureModel) -> PyResult<Py<Picture>> {
        let object = Picture {
            r_id: self.ostring(picture.r_id.as_deref()),
            partname: self.ostring(picture.partname.as_deref()),
            content_type: self.orepeated(picture.content_type.as_deref()),
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn plots(&mut self, plots: &[PlotModel]) -> PyResult<Py<PyTuple>> {
        let mut out = Vec::with_capacity(plots.len());
        for (i, plot) in plots.iter().enumerate() {
            out.push(self.at(i as u32, |m| m.plot(plot))?);
        }
        self.tuple(out)
    }

    fn chart(&mut self, chart: &ChartModel) -> PyResult<Py<Chart>> {
        let object = Chart {
            partname: self.string(&chart.partname),
            chart_type: chart.chart_type.map(|t| self.name(t)),
            plots: self.plots(&chart.plots)?,
            title: self.title(chart.title.as_ref()),
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn plot(&mut self, plot: &PlotModel) -> PyResult<Py<Plot>> {
        let categories = self.categories(&plot.categories)?;
        let mut series = Vec::with_capacity(plot.series.len());
        for (i, one) in plot.series.iter().enumerate() {
            series.push(self.at(i as u32, |m| m.series(one))?);
        }
        let object = Plot {
            slide_index: self.slide_index,
            slide_id: self.slide_id,
            path: self.path.clone(),
            kind: self.name(plot.kind),
            categories,
            series: self.tuple(series)?,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }

    fn categories(&mut self, categories: &CategoriesModel) -> PyResult<Py<Categories>> {
        let py = self.py;
        let labels = PyTuple::new(py, categories.labels.iter().map(|l| self.string(l)))?.unbind();
        let mut rows = Vec::with_capacity(categories.flattened_labels.len());
        for row in &categories.flattened_labels {
            rows.push(PyTuple::new(py, row.iter().map(|l| self.string(l)))?);
        }
        let object = Categories {
            labels,
            depth: categories.depth,
            flattened_labels: PyTuple::new(py, rows)?.unbind(),
        };
        Ok(kit::new(py, object)?.unbind())
    }

    fn series(&mut self, series: &SeriesModel) -> PyResult<Py<Series>> {
        let object = Series {
            slide_index: self.slide_index,
            slide_id: self.slide_id,
            path: self.path.clone(),
            name: self.string(&series.name),
            index: series.index,
            values: self.numbers(&series.values)?,
            x_values: series
                .x_values
                .as_deref()
                .map(|v| self.numbers(v))
                .transpose()?,
            bubble_sizes: series
                .bubble_sizes
                .as_deref()
                .map(|v| self.numbers(v))
                .transpose()?,
        };
        Ok(kit::new(self.py, object)?.unbind())
    }
}

enum Input<'a> {
    Path(PathBuf),
    Borrowed(&'a [u8]),
    Owned(Vec<u8>),
}

enum Failure {
    Os {
        error: std::io::Error,
        path: PathBuf,
    },
    Directory(String),
    Parse(String),
    Media(MediaError),
}

impl From<rusty_pptx_core::error::Error> for Failure {
    fn from(e: rusty_pptx_core::error::Error) -> Failure {
        Failure::Parse(e.to_string())
    }
}

impl From<FastError> for Failure {
    fn from(e: FastError) -> Failure {
        Failure::Parse(e.to_string())
    }
}

static PARSE_ERROR: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

fn parse_error(py: Python<'_>, message: String) -> PyErr {
    let class = PARSE_ERROR.get_or_try_init(py, || {
        py.import("rusty_pptx.fast")?
            .getattr("ParseError")
            .map(Bound::unbind)
    });
    match class.and_then(|c| c.bind(py).call1((message,))) {
        Ok(instance) => PyErr::from_value(instance),
        Err(e) => e,
    }
}

fn over_limit(what: &str) -> String {
    format!("{what} is over the {MAX_ARCHIVE_BYTES} byte limit")
}

fn classify<'a>(src: &'a Bound<'_, PyAny>) -> PyResult<Input<'a>> {
    let py = src.py();
    if let Ok(bytes) = src.cast::<PyBytes>() {
        let data = bytes.as_bytes();
        if data.len() > MAX_ARCHIVE_BYTES {
            return Err(parse_error(py, over_limit("the input")));
        }
        return Ok(Input::Borrowed(data));
    }
    if let Ok(array) = src.cast::<PyByteArray>() {
        if array.len() > MAX_ARCHIVE_BYTES {
            return Err(parse_error(py, over_limit("the input")));
        }
        return Ok(Input::Owned(array.to_vec()));
    }
    if src.is_instance_of::<PyMemoryView>() {
        if src.getattr("itemsize")?.extract::<usize>()? != 1
            || !src.getattr("c_contiguous")?.is_truthy()?
        {
            return Err(PyTypeError::new_err(
                "the memoryview must be C-contiguous with one byte per item",
            ));
        }
        if src.getattr("nbytes")?.extract::<usize>()? > MAX_ARCHIVE_BYTES {
            return Err(parse_error(py, over_limit("the input")));
        }
        let copy = src.call_method0("tobytes")?;
        return Ok(Input::Owned(copy.cast::<PyBytes>()?.as_bytes().to_vec()));
    }
    if src.is_instance_of::<PyString>() || src.hasattr("__fspath__")? {
        let path: PathBuf = src.extract()?;
        if path.as_os_str().as_encoded_bytes().contains(&0) {
            return Err(PyValueError::new_err("embedded null byte"));
        }
        return Ok(Input::Path(path));
    }
    if src.hasattr("read")? {
        return read_stream(src).map(Input::Owned);
    }
    Err(PyTypeError::new_err(
        "the source must be a path, bytes, a bytes-like object or a binary file object",
    ))
}

fn read_stream(src: &Bound<'_, PyAny>) -> PyResult<Vec<u8>> {
    let py = src.py();
    let mut data = Vec::new();
    loop {
        let chunk = src.call_method1("read", (64 * 1024,))?;
        let Ok(chunk) = chunk.cast::<PyBytes>() else {
            return Err(parse_error(py, "read() did not return bytes".to_owned()));
        };
        let chunk = chunk.as_bytes();
        if chunk.is_empty() {
            return Ok(data);
        }
        if data.len() + chunk.len() > MAX_ARCHIVE_BYTES {
            return Err(parse_error(py, over_limit("the input")));
        }
        data.extend_from_slice(chunk);
    }
}

/// The file at `path`, once it is known to be a file within the size limit.
fn open_file(path: &std::path::Path) -> Result<std::fs::File, Failure> {
    let shown = || path.to_string_lossy().into_owned();
    let os = |error| Failure::Os {
        error,
        path: path.to_path_buf(),
    };
    let meta = std::fs::metadata(path).map_err(os)?;
    if meta.is_dir() {
        return Err(Failure::Directory(shown()));
    }
    if meta.len() > MAX_ARCHIVE_BYTES as u64 {
        return Err(Failure::Parse(over_limit("the file")));
    }
    std::fs::File::open(path).map_err(os)
}

fn read_file(path: &std::path::Path) -> Result<Vec<u8>, Failure> {
    let file = open_file(path)?;
    let os = |error| Failure::Os {
        error,
        path: path.to_path_buf(),
    };
    let size = file.metadata().map_err(os)?.len();
    let mut data = Vec::with_capacity(usize::try_from(size).unwrap_or(0));
    file.take(MAX_ARCHIVE_BYTES as u64 + 1)
        .read_to_end(&mut data)
        .map_err(os)?;
    if data.len() > MAX_ARCHIVE_BYTES {
        return Err(Failure::Parse(over_limit("the file")));
    }
    Ok(data)
}

/// Which reader a parse goes through.
#[derive(Clone, Copy)]
enum Reader {
    /// The ZIP directory and the members the parse needs; no `Package`.
    Lean,
    /// The whole package in memory, as the compat open builds it.
    Package,
}

/// What a reader returns: the deck, the nanoseconds of its open and extract phases, and the
/// number of threads that extracted slides.
struct Extracted<T> {
    model: T,
    open_ns: u64,
    extract_ns: u64,
    threads: usize,
}

/// What a reader computes: the deck, or the chart caches of every chart frame.
trait Job: Send {
    type Out: Send;
    fn lean(self, index: &LeanIndex<'_>, workers: usize) -> Result<(Self::Out, usize), FastError>;
    fn package(self, package: &Package) -> Result<Self::Out, FastError>;
}

struct DeckJob(ExtractOptions);

impl DeckJob {
    fn plain(strict: bool) -> Self {
        DeckJob(ExtractOptions {
            strict,
            effective: false,
        })
    }
}

impl Job for DeckJob {
    type Out = DeckModel;

    fn lean(self, index: &LeanIndex<'_>, workers: usize) -> Result<(DeckModel, usize), FastError> {
        index.extract_counting_with(self.0, workers)
    }

    fn package(self, package: &Package) -> Result<DeckModel, FastError> {
        extract_with_options(package, self.0)
    }
}

struct ChartsJob;

impl Job for ChartsJob {
    type Out = Vec<ChartDataModel>;

    fn lean(
        self,
        index: &LeanIndex<'_>,
        workers: usize,
    ) -> Result<(Vec<ChartDataModel>, usize), FastError> {
        index.extract_charts_counting(workers)
    }

    fn package(self, package: &Package) -> Result<Vec<ChartDataModel>, FastError> {
        extract_charts(package)
    }
}

fn lean_extract<J: Job>(
    archive: Result<ZipArchive<'_>, rusty_pptx_core::error::Error>,
    job: J,
    workers: Option<usize>,
    opened: Instant,
) -> Result<Extracted<J::Out>, Failure> {
    let archive = archive.map_err(|e| Failure::Parse(e.to_string()))?;
    let index = LeanIndex::new(archive)?;
    let open_ns = u64::try_from(opened.elapsed().as_nanos()).unwrap_or(u64::MAX);
    let started = Instant::now();
    let (model, threads) = job.lean(&index, workers.unwrap_or_else(default_parse_workers))?;
    drop(index);
    let extract_ns = u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX);
    Ok(Extracted {
        model,
        open_ns,
        extract_ns,
        threads,
    })
}

fn open_and_extract<J: Job>(
    input: &Input<'_>,
    job: J,
    zip: ZipMode,
    reader: Reader,
    workers: Option<usize>,
) -> Result<Extracted<J::Out>, Failure> {
    let opened = Instant::now();
    if let Reader::Lean = reader {
        let ignore_warnings = &mut |_: &str| Ok(());
        return match input {
            Input::Path(path) => {
                let file = open_file(path)?;
                lean_extract(
                    ZipArchive::with_file_hook(&file, zip, ignore_warnings),
                    job,
                    workers,
                    opened,
                )
            }
            Input::Borrowed(data) => lean_extract(
                ZipArchive::with_mode_hook(data, zip, ignore_warnings),
                job,
                workers,
                opened,
            ),
            Input::Owned(data) => lean_extract(
                ZipArchive::with_mode_hook(data, zip, ignore_warnings),
                job,
                workers,
                opened,
            ),
        };
    }
    let owned;
    let data: &[u8] = match input {
        Input::Path(path) => {
            owned = read_file(path)?;
            &owned
        }
        Input::Borrowed(data) => data,
        Input::Owned(data) => data,
    };
    let options = OpenOptions {
        parallel: None,
        zip,
    };
    let package = Package::open_with(data, &DefaultRegistry, options)
        .map_err(|e| Failure::Parse(e.to_string()))?;
    let open_ns = u64::try_from(opened.elapsed().as_nanos()).unwrap_or(u64::MAX);
    let started = Instant::now();
    let model = job.package(&package)?;
    drop(package);
    let extract_ns = u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX);
    Ok(Extracted {
        model,
        open_ns,
        extract_ns,
        threads: 1,
    })
}

/// An `OSError` for `error`, naming `path` when it is given.
pub(crate) fn os_error_for(error: &std::io::Error, path: Option<&str>) -> PyErr {
    os_error_at(error, path.map(OsString::from))
}

/// `os_error_for` for a path that may hold surrogate escapes. An `OsString` reaches Python as a
/// `str`; a `PathBuf` would reach it as a `pathlib.Path`.
pub(crate) fn os_error_at(error: &std::io::Error, path: Option<OsString>) -> PyErr {
    os_error_named(error, path, None)
}

/// As [`os_error_for`] for a path that may not be text: `.filename` is the path decoded as Python
/// decodes file names, and `note` is appended to the message.
fn os_error_named(error: &std::io::Error, path: Option<OsString>, note: Option<String>) -> PyErr {
    let describe = |reason: String| match &note {
        Some(note) => format!("{reason}; {note}"),
        None => reason,
    };
    match error.raw_os_error() {
        Some(code) => {
            let text = error.to_string();
            let reason = describe(
                text.rsplit_once(" (os error")
                    .map_or(text.as_str(), |(head, _)| head)
                    .to_owned(),
            );
            if cfg!(windows) {
                // The code is a Win32 one; with `winerror` given, Python derives `errno` and with it
                // the `FileNotFoundError` or `PermissionError` subclass.
                PyOSError::new_err((0, reason, path, code))
            } else {
                match path {
                    Some(path) => PyOSError::new_err((code, reason, path)),
                    None => PyOSError::new_err((code, reason)),
                }
            }
        }
        None => {
            let reason = describe(error.to_string());
            match path {
                Some(path) => PyOSError::new_err((reason, path)),
                None => PyOSError::new_err(reason),
            }
        }
    }
}

struct Loaded<T> {
    model: T,
    open_ns: u64,
    extract_ns: u64,
    classify_ns: u64,
    threads: usize,
}

fn failure(py: Python<'_>, failure: Failure) -> PyErr {
    match failure {
        Failure::Os { error, path } => os_error_named(&error, Some(path.into_os_string()), None),
        Failure::Directory(path) => directory_error(path),
        Failure::Parse(message) => parse_error(py, message),
        Failure::Media(error) => media_failure(py, error),
    }
}

/// `FileExistsError` for `path`: errno 17, or `ERROR_FILE_EXISTS` on Windows.
fn exists_error(path: PathBuf) -> PyErr {
    let code = if cfg!(windows) { 80 } else { 17 };
    os_error_named(
        &std::io::Error::from_raw_os_error(code),
        Some(path.into_os_string()),
        None,
    )
}

fn media_failure(py: Python<'_>, error: MediaError) -> PyErr {
    match error {
        MediaError::Fast(e) => parse_error(py, e.to_string()),
        MediaError::Os { error, path } => os_error_named(&error, Some(path.into_os_string()), None),
        MediaError::Exists(path) => exists_error(path),
        MediaError::Moved(path) => PyOSError::new_err((
            "the destination directory changed while media was extracted",
            path.into_os_string(),
        )),
        MediaError::Cleanup { path, error, cause } => os_error_named(
            &error,
            Some(path.into_os_string()),
            Some(format!("extraction had stopped first: {cause}")),
        ),
    }
}

pub(crate) fn directory_error(path: impl Into<OsString>) -> PyErr {
    PyOSError::new_err((21, "Is a directory".to_owned(), path.into()))
}

fn zip_mode_of(py: Python<'_>, input: &Input<'_>) -> PyResult<ZipMode> {
    zip_mode(
        py,
        if matches!(input, Input::Path(_)) {
            Seek::File
        } else {
            Seek::Memory
        },
    )
}

fn load<J: Job>(
    src: &Bound<'_, PyAny>,
    job: J,
    reader: Reader,
    workers: Option<usize>,
) -> PyResult<Loaded<J::Out>> {
    let py = src.py();
    let started = Instant::now();
    let input = classify(src)?;
    let zip = zip_mode_of(py, &input)?;
    let classify_ns = u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX);
    let outcome = py.detach(|| open_and_extract(&input, job, zip, reader, workers));
    let Extracted {
        model,
        open_ns,
        extract_ns,
        threads,
    } = outcome.map_err(|e| failure(py, e))?;
    Ok(Loaded {
        model,
        open_ns,
        extract_ns,
        classify_ns,
        threads,
    })
}

fn run(
    src: &Bound<'_, PyAny>,
    options: ExtractOptions,
    reader: Reader,
    workers: Option<usize>,
) -> PyResult<(Py<Deck>, u64, u64, u64, usize)> {
    let py = src.py();
    let loaded = load(src, DeckJob(options), reader, workers)?;
    let began = Instant::now();
    let deck = Materialise::new(py).deck(loaded.model)?;
    let materialise_ns = u64::try_from(began.elapsed().as_nanos()).unwrap_or(u64::MAX);
    Ok((
        deck,
        loaded.classify_ns + loaded.open_ns,
        loaded.extract_ns,
        materialise_ns,
        loaded.threads,
    ))
}

/// `rusty_pptx.fast.parse`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "parse", signature = (src, *, strict=false, effective=false))]
pub(crate) fn fast_parse(
    src: &Bound<'_, PyAny>,
    strict: bool,
    effective: bool,
) -> PyResult<Py<Deck>> {
    run(
        src,
        ExtractOptions { strict, effective },
        Reader::Lean,
        None,
    )
    .map(|(deck, ..)| deck)
}

/// `parse` and the nanoseconds its open, extract and materialise phases took.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_parse_timed", signature = (src, *, strict=false, effective=false, workers=None))]
pub(crate) fn fast_parse_timed<'py>(
    src: &Bound<'py, PyAny>,
    strict: bool,
    effective: bool,
    workers: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyTuple>> {
    let py = src.py();
    let workers = workers.map(|n| n.extract::<usize>()).transpose()?;
    let options = ExtractOptions { strict, effective };
    let (deck, open, extract, materialise, _) = run(src, options, Reader::Lean, workers)?;
    let phases = PyTuple::new(py, [open, extract, materialise])?;
    PyTuple::new(py, [deck.into_bound(py).into_any(), phases.into_any()])
}

/// How many threads extracted slides in a `parse` asked to use `workers`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_parse_threads", signature = (src, *, strict=false, effective=false, workers=None))]
pub(crate) fn fast_parse_threads<'py>(
    src: &Bound<'py, PyAny>,
    strict: bool,
    effective: bool,
    workers: Option<&Bound<'py, PyAny>>,
) -> PyResult<usize> {
    let workers = workers.map(|n| n.extract::<usize>()).transpose()?;
    run(
        src,
        ExtractOptions { strict, effective },
        Reader::Lean,
        workers,
    )
    .map(|(.., threads)| threads)
}

/// `parse` through the compat `Package`, for the equality tests and the comparison numbers.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_parse_via_package", signature = (src, *, strict=false, effective=false))]
pub(crate) fn fast_parse_via_package(
    src: &Bound<'_, PyAny>,
    strict: bool,
    effective: bool,
) -> PyResult<Py<Deck>> {
    run(
        src,
        ExtractOptions { strict, effective },
        Reader::Package,
        None,
    )
    .map(|(deck, ..)| deck)
}

/// `_fast_parse_via_package` and the nanoseconds its open, extract and materialise phases took.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_parse_via_package_timed", signature = (src, *, strict=false, effective=false))]
pub(crate) fn fast_parse_via_package_timed<'py>(
    src: &Bound<'py, PyAny>,
    strict: bool,
    effective: bool,
) -> PyResult<Bound<'py, PyTuple>> {
    let py = src.py();
    let options = ExtractOptions { strict, effective };
    let (deck, open, extract, materialise, _) = run(src, options, Reader::Package, None)?;
    let phases = PyTuple::new(py, [open, extract, materialise])?;
    PyTuple::new(py, [deck.into_bound(py).into_any(), phases.into_any()])
}

/// `_FastHandle`: a parsed deck kept in Rust, whose slides are built one call at a time.
#[kit::pyclass(name = "_FastHandle", module = "rusty_pptx.fast", frozen)]
pub(crate) struct FastHandle {
    #[gc(skip)]
    model: DeckModel,
}

/// Opens `src` like `parse` (not strict), formats the model while detached and drops it there, so
/// only the finished value reaches the Python side.
fn export<R: Send>(
    src: &Bound<'_, PyAny>,
    format: impl FnOnce(&DeckModel) -> R + Send,
) -> PyResult<R> {
    let py = src.py();
    let input = classify(src)?;
    let zip = zip_mode_of(py, &input)?;
    py.detach(|| {
        let Extracted { model, .. } =
            open_and_extract(&input, DeckJob::plain(false), zip, Reader::Lean, None)?;
        Ok(format(&model))
    })
    .map_err(|e| failure(py, e))
}

/// `indent` as a space count; a wrong type or range is rejected before the source is read.
fn indent_of(indent: Option<&Bound<'_, PyAny>>) -> PyResult<Option<usize>> {
    let Some(indent) = indent.filter(|i| !i.is_none()) else {
        return Ok(None);
    };
    if indent.is_instance_of::<PyBool>() || !indent.is_instance_of::<PyInt>() {
        return Err(PyTypeError::new_err("indent must be an int or None"));
    }
    match indent.extract::<i64>() {
        Ok(n) if (0..=MAX_INDENT as i64).contains(&n) => Ok(Some(n as usize)),
        _ => Err(PyValueError::new_err(format!(
            "indent must be between 0 and {MAX_INDENT}"
        ))),
    }
}

/// `rusty_pptx.fast.to_json`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "to_json", signature = (src, *, indent=None))]
pub(crate) fn fast_to_json<'py>(
    src: &Bound<'py, PyAny>,
    indent: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyBytes>> {
    let indent = indent_of(indent)?;
    let out = export(src, |model| {
        let mut out = Vec::new();
        model.write_json_indented(&mut out, indent).map(|()| out)
    })?
    .map_err(|e| failure(src.py(), e.into()))?;
    Ok(PyBytes::new(src.py(), &out))
}

/// `rusty_pptx.fast.to_markdown`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "to_markdown", signature = (src, *, notes=true, tables=true, include_hidden=true))]
pub(crate) fn fast_to_markdown(
    src: &Bound<'_, PyAny>,
    notes: bool,
    tables: bool,
    include_hidden: bool,
) -> PyResult<String> {
    export(src, |model| {
        to_markdown(model, notes, tables, include_hidden)
    })
}

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl FastHandle {
    fn __len__(&self) -> usize {
        self.model.slides.len()
    }

    fn slide(&self, py: Python<'_>, index: &Bound<'_, PyAny>) -> PyResult<Py<Slide>> {
        let out_of_range = || PyIndexError::new_err("slide index out of range");
        let index = match index.extract::<i64>() {
            Ok(index) => index,
            Err(e) if e.is_instance_of::<PyOverflowError>(py) => return Err(out_of_range()),
            Err(e) => return Err(e),
        };
        let at = usize::try_from(index)
            .ok()
            .filter(|i| *i < self.model.slides.len())
            .ok_or_else(out_of_range)?;
        Materialise::new(py).lazy_slide(&self.model, at)
    }

    fn header(&self, py: Python<'_>) -> PyResult<Py<Deck>> {
        Materialise::new(py).deck_header(&self.model)
    }
}

/// Opens and extracts a deck and keeps it in Rust; no slide object exists until `slide(i)`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_open", signature = (src, *, strict=false))]
pub(crate) fn fast_open(src: &Bound<'_, PyAny>, strict: bool) -> PyResult<Py<FastHandle>> {
    let py = src.py();
    let loaded = load(src, DeckJob::plain(strict), Reader::Lean, None)?;
    Ok(kit::new(
        py,
        FastHandle {
            model: loaded.model,
        },
    )?
    .unbind())
}

/// The deck as compact JSON, written with the GIL released.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_parse_json", signature = (src, *, strict=false))]
pub(crate) fn fast_parse_json<'py>(
    src: &Bound<'py, PyAny>,
    strict: bool,
) -> PyResult<Bound<'py, PyBytes>> {
    let py = src.py();
    let model = load(src, DeckJob::plain(strict), Reader::Lean, None)?.model;
    let out = py
        .detach(move || {
            let mut out = Vec::new();
            model.write_mirror_json(&mut out).map(|()| out)
        })
        .map_err(|e| failure(py, e.into()))?;
    Ok(PyBytes::new(py, &out))
}

fast_class!(
    no_gc SlideText,
    "FastSlideText",
    {
        index: i64,
        slide_id: i64,
        title: Option<String>,
        text: String,
        notes: Option<String>,
        hidden: bool,
    },
    |s, _| format!(
        "<rusty_pptx.fast.SlideText index={} slide_id={}>",
        s.index, s.slide_id
    )
);

/// `rusty_pptx.fast.extract_text`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "extract_text", signature = (src, *, notes=false, tables=true, include_hidden=true))]
pub(crate) fn fast_extract_text<'py>(
    src: &Bound<'py, PyAny>,
    notes: bool,
    tables: bool,
    include_hidden: bool,
) -> PyResult<Bound<'py, PyTuple>> {
    let py = src.py();
    let records = export(src, |model| {
        extract_text(model, notes, tables, include_hidden)
    })?;
    slide_texts(py, records)
}

fn slide_texts(py: Python<'_>, records: Vec<SlideTextModel>) -> PyResult<Bound<'_, PyTuple>> {
    let mut out = Vec::with_capacity(records.len());
    for r in records {
        let object = SlideText {
            index: r.index,
            slide_id: r.slide_id,
            title: r.title,
            text: r.text,
            notes: r.notes,
            hidden: r.hidden,
        };
        out.push(kit::new(py, object)?);
    }
    PyTuple::new(py, out)
}

/// Opens `input` as an archive and hands it to `read`; nothing is parsed beyond the ZIP directory.
fn with_archive<R>(
    input: &Input<'_>,
    zip: ZipMode,
    read: impl FnOnce(ZipArchive<'_>) -> Result<R, Failure>,
) -> Result<R, Failure> {
    let ignore_warnings = &mut |_: &str| Ok(());
    let parse = |e: rusty_pptx_core::error::Error| Failure::Parse(e.to_string());
    match input {
        Input::Path(path) => {
            let file = open_file(path)?;
            read(ZipArchive::with_file_hook(&file, zip, ignore_warnings).map_err(parse)?)
        }
        Input::Borrowed(data) => {
            read(ZipArchive::with_mode_hook(data, zip, ignore_warnings).map_err(parse)?)
        }
        Input::Owned(data) => {
            read(ZipArchive::with_mode_hook(data, zip, ignore_warnings).map_err(parse)?)
        }
    }
}

/// Classifies `src`, then runs `read` on its archive with the GIL released.
fn on_archive<R: Send>(
    src: &Bound<'_, PyAny>,
    read: impl FnOnce(ZipArchive<'_>) -> Result<R, Failure> + Send,
) -> PyResult<R> {
    let py = src.py();
    let input = classify(src)?;
    let zip = zip_mode_of(py, &input)?;
    py.detach(|| with_archive(&input, zip, read))
        .map_err(|e| failure(py, e))
}

/// `rusty_pptx.fast.inventory`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "inventory", signature = (src))]
pub(crate) fn fast_inventory(src: &Bound<'_, PyAny>) -> PyResult<Py<Inventory>> {
    let py = src.py();
    let model = on_archive(src, |archive| {
        let index = LeanIndex::new(archive)?;
        Ok(index.inventory(default_parse_workers())?)
    })?;
    Materialise::new(py).inventory(&model)
}

/// `rusty_pptx.fast.metadata`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "metadata", signature = (src))]
pub(crate) fn fast_metadata(src: &Bound<'_, PyAny>) -> PyResult<Py<CoreProperties>> {
    let py = src.py();
    let model = on_archive(src, |archive| Ok(metadata(&archive)?))?;
    Materialise::new(py).core_properties(&model)
}

/// `rusty_pptx.fast.thumbnail`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "thumbnail", signature = (src))]
pub(crate) fn fast_thumbnail<'py>(
    src: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyBytes>>> {
    let bytes = on_archive(src, |archive| Ok(thumbnail(&archive)?))?;
    Ok(bytes.map(|bytes| PyBytes::new(src.py(), &bytes)))
}

/// `rusty_pptx.fast.read_part`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "read_part", signature = (src, partname))]
pub(crate) fn fast_read_part<'py>(
    src: &Bound<'py, PyAny>,
    partname: &str,
) -> PyResult<Bound<'py, PyBytes>> {
    let Some(name) = member_name(partname) else {
        return Err(PyValueError::new_err(
            "partname must not be empty or hold a NUL or a '..' segment",
        ));
    };
    match on_archive(src, |archive| Ok(read_part(&archive, name)?))? {
        Some(bytes) => Ok(PyBytes::new(src.py(), &bytes)),
        None => Err(PyKeyError::new_err(partname.to_owned())),
    }
}

/// The worker count `extract_media` runs on: the default, or `workers` when that is lower.
fn media_workers(workers: Option<&Bound<'_, PyAny>>) -> PyResult<usize> {
    let default = default_parse_workers();
    let Some(workers) = workers.filter(|w| !w.is_none()) else {
        return Ok(default);
    };
    if workers.is_instance_of::<PyBool>() || !workers.is_instance_of::<PyInt>() {
        return Err(PyTypeError::new_err("workers must be an int or None"));
    }
    if workers.le(0)? {
        return Err(PyValueError::new_err("workers must be positive"));
    }
    Ok(workers
        .extract::<usize>()
        .unwrap_or(usize::MAX)
        .min(default))
}

/// `rusty_pptx.fast.extract_media`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "extract_media", signature = (src, dest_dir, *, workers=None))]
pub(crate) fn fast_extract_media<'py>(
    src: &Bound<'py, PyAny>,
    dest_dir: &Bound<'py, PyAny>,
    workers: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyTuple>> {
    let py = src.py();
    let workers = media_workers(workers)?;
    let dest: PathBuf = dest_dir.extract()?;
    if dest.as_os_str().as_encoded_bytes().contains(&0) {
        return Err(PyValueError::new_err("embedded null byte"));
    }
    let items = on_archive(src, |archive| {
        let index = LeanIndex::new(archive)?;
        index.extract_media(&dest, workers).map_err(Failure::Media)
    })?;
    let mut materialise = Materialise::new(py);
    let objects = items
        .iter()
        .map(|item| materialise.media_item(item))
        .collect::<PyResult<Items<MediaItem>>>()?;
    PyTuple::new(py, objects)
}

/// Every public FAST class: its Rust type and the name it has in the module.
macro_rules! every_class {
    ($callback:ident) => {
        $callback! {
            Deck => "Deck",
            SlideText => "SlideText",
            CoreProperties => "CoreProperties",
            Part => "Part",
            Relationship => "Relationship",
            Slide => "Slide",
            Notes => "Notes",
            Shape => "Shape",
            Placeholder => "Placeholder",
            Section => "Section",
            Bullet => "Bullet",
            TextFrame => "TextFrame",
            Paragraph => "Paragraph",
            Run => "Run",
            Table => "Table",
            Row => "Row",
            Cell => "Cell",
            Picture => "Picture",
            Chart => "Chart",
            ChartData => "ChartData",
            ChartNumberFormat => "ChartNumberFormat",
            Plot => "Plot",
            Categories => "Categories",
            Series => "Series",
            DiagnosticObject => "Diagnostic",
            DeckDiff => "DeckDiff",
            SlideRef => "SlideRef",
            SlideMove => "SlideMove",
            ShapeChange => "ShapeChange",
            TextChange => "TextChange",
            TextSpan => "TextSpan",
            Inventory => "Inventory",
            MediaItem => "MediaItem",
            Hit => "Hit",
            ReplaceReport => "ReplaceReport",
            FillReport => "FillReport",
            SelectReport => "SelectReport",
            SplitReport => "SplitReport",
            MergeReport => "MergeReport",
        }
    };
}

/// The class of the public name `name`.
fn native_class<'py>(py: Python<'py>, name: &str) -> Option<Bound<'py, PyType>> {
    macro_rules! lookup {
        ($($rust:ident => $public:literal),* $(,)?) => {
            match name {
                $($public => Some(py.get_type::<$rust>()),)*
                _ => None,
            }
        };
    }
    every_class!(lookup)
}

/// `rusty_pptx._native._fast_restore`: the pickle's callable. `(version, class, state)` restores
/// an object after each field is checked against the ledger's type.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_restore", signature = (version, class_name, state))]
pub(crate) fn fast_restore(
    version: &Bound<'_, PyAny>,
    class_name: &Bound<'_, PyAny>,
    state: &Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    let py = version.py();
    let Ok(wanted) = version.cast_exact::<PyInt>() else {
        return Err(PyTypeError::new_err(format!(
            "the FAST pickle version must be an int, not {}",
            version.get_type().name()?
        )));
    };
    if wanted.extract::<i64>().ok() != Some(SCHEMA_VERSION) {
        return Err(PyValueError::new_err(format!(
            "unsupported FAST pickle version {}; this build reads version {SCHEMA_VERSION}",
            wanted.repr()?
        )));
    }
    let Ok(name) = class_name.cast_exact::<PyString>() else {
        return Err(PyTypeError::new_err(format!(
            "the FAST class name must be a str, not {}",
            class_name.get_type().name()?
        )));
    };
    let Ok(state) = state.cast_exact::<PyDict>() else {
        return Err(PyTypeError::new_err(format!(
            "the FAST state must be a dict, not {}",
            state.get_type().name()?
        )));
    };
    let name = name.to_cow()?;
    let spec = schema_table::CLASSES
        .iter()
        .find(|c| c.name == &*name)
        .ok_or_else(|| PyValueError::new_err(format!("{name} is not a FAST class")))?;
    if spec.name == "Deck"
        && let Some(stored) = state.get_item("schema_version")?
        && stored.cast_exact::<PyInt>().is_ok()
        && stored.extract::<i64>().ok() != Some(SCHEMA_VERSION)
    {
        return Err(PyValueError::new_err(format!(
            "Deck.schema_version {} is not the pickle's version {SCHEMA_VERSION}",
            stored.repr()?
        )));
    }
    restore_object(py, spec, state)
}

fn restore_object(
    py: Python<'_>,
    spec: &ClassSpec,
    state: &Bound<'_, PyDict>,
) -> PyResult<Py<PyAny>> {
    macro_rules! build {
        ($($rust:ident => $public:literal),* $(,)?) => {
            match spec.name {
                $($public => $rust::restore_state(py, state, spec),)*
                other => Err(PyValueError::new_err(format!("{other} is not a FAST class"))),
            }
        };
    }
    every_class!(build)
}

#[cfg(feature = "test-hooks")]
pub(crate) mod hooks {
    use super::*;

    /// A restore against the table a later build of this schema version would have, where `field`
    /// declares the restore default `kind`.
    #[guard_macros::guarded]
    #[kit::pyfunction]
    pub(crate) fn _fast_restore_defaulting_for_test(
        class_name: &str,
        field: &str,
        kind: &str,
        state: &Bound<'_, PyDict>,
    ) -> PyResult<Py<PyAny>> {
        let default = match kind {
            "None" => schema::Default::None,
            "()" => schema::Default::Empty,
            "False" => schema::Default::False,
            "0" => schema::Default::Zero,
            other => return Err(PyValueError::new_err(format!("no default {other}"))),
        };
        let spec = schema_table::CLASSES
            .iter()
            .find(|c| c.name == class_name)
            .ok_or_else(|| PyValueError::new_err(format!("{class_name} is not a FAST class")))?;
        let fields: Vec<_> = spec
            .fields
            .iter()
            .map(|f| schema::FieldSpec {
                name: f.name,
                ty: f.ty,
                default: if f.name == field {
                    Some(default)
                } else {
                    f.default
                },
            })
            .collect();
        let spec = ClassSpec {
            name: spec.name,
            fields: fields.leak(),
        };
        restore_object(state.py(), &spec, state)
    }
}

/// The public name and the fields of `obj`, when it is a FAST object.
fn state_of_object<'py>(
    obj: &Bound<'py, PyAny>,
) -> PyResult<Option<(&'static str, Bound<'py, PyDict>)>> {
    macro_rules! states {
        ($($rust:ident => $public:literal),* $(,)?) => {{
            $(
                if let Ok(found) = obj.cast_exact::<$rust>() {
                    return Ok(Some(($public, found.get().state_dict(obj.py())?)));
                }
            )*
            Ok(None)
        }};
    }
    every_class!(states)
}

#[derive(Clone, Copy)]
enum Mirror {
    Pydantic,
    Msgspec,
}

enum Step<'py> {
    Visit(Bound<'py, PyAny>),
    Tuple(usize),
    Make(&'static str, Vec<Bound<'py, PyAny>>),
}

fn schedule<'py>(work: &mut Vec<Step<'py>>, name: &'static str, state: &Bound<'py, PyDict>) {
    let (keys, values): (Vec<_>, Vec<_>) = state.iter().unzip();
    work.push(Step::Make(name, keys));
    work.extend(values.into_iter().rev().map(Step::Visit));
}

/// The mirror of a native FAST object, built bottom-up on an explicit stack so a tree of any depth
/// takes no native stack.
fn mirror_of<'py>(value: &Bound<'py, PyAny>, kind: Mirror) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let Some((name, state)) = state_of_object(value)? else {
        return Err(PyTypeError::new_err(format!(
            "from_native expects a rusty_pptx.fast object, not {}",
            value.get_type().name()?
        )));
    };
    let module = py.import(match kind {
        Mirror::Pydantic => "rusty_pptx.fast.pydantic",
        Mirror::Msgspec => "rusty_pptx.fast.msgspec",
    })?;
    let mut classes: HashMap<&'static str, Bound<'py, PyAny>> = HashMap::new();
    let mut work = Vec::new();
    let mut done: Vec<Bound<'py, PyAny>> = Vec::new();
    schedule(&mut work, name, &state);
    while let Some(step) = work.pop() {
        match step {
            Step::Visit(obj) => {
                if let Ok(items) = obj.cast_exact::<PyTuple>() {
                    work.push(Step::Tuple(items.len()));
                    work.extend(items.iter().rev().map(Step::Visit));
                } else if let Some((name, state)) = state_of_object(&obj)? {
                    schedule(&mut work, name, &state);
                } else {
                    done.push(obj);
                }
            }
            Step::Tuple(count) => {
                let items = done.split_off(done.len() - count);
                done.push(PyTuple::new(py, items)?.into_any());
            }
            Step::Make(name, keys) => {
                let values = done.split_off(done.len() - keys.len());
                let fields = PyDict::new(py);
                for (key, value) in keys.iter().zip(values) {
                    fields.set_item(key, value)?;
                }
                if !classes.contains_key(name) {
                    classes.insert(name, module.getattr(name)?);
                }
                let class = &classes[name];
                done.push(match kind {
                    Mirror::Pydantic => class.call_method("model_construct", (), Some(&fields))?,
                    Mirror::Msgspec => class.call((), Some(&fields))?,
                });
            }
        }
    }
    done.pop()
        .ok_or_else(|| PyRuntimeError::new_err("from_native built nothing"))
}

/// `rusty_pptx.fast.pydantic.from_native`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "from_native", signature = (value,))]
pub(crate) fn fast_from_native_pydantic<'py>(
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    mirror_of(value, Mirror::Pydantic)
}

/// `rusty_pptx.fast.msgspec.from_native`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "from_native", signature = (value,))]
pub(crate) fn fast_from_native_msgspec<'py>(
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    mirror_of(value, Mirror::Msgspec)
}

/// `__setstate__` of the pydantic mirrors: a pickle written before a field existed gets the
/// field's default, which `BaseModel` does not add on restore.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_fast_pydantic_setstate", signature = (model, state))]
pub(crate) fn fast_pydantic_setstate(
    model: &Bound<'_, PyAny>,
    state: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = model.py();
    let values = state.get_item("__dict__")?;
    let fields = model.get_type().getattr("model_fields")?;
    for item in fields.call_method0("items")?.try_iter()? {
        let (name, field): (Bound<'_, PyAny>, Bound<'_, PyAny>) = item?.extract()?;
        if !values.contains(&name)? && !field.call_method0("is_required")?.is_truthy()? {
            values.set_item(&name, field.call_method0("get_default")?)?;
        }
    }
    py.import("pydantic")?
        .getattr("BaseModel")?
        .call_method1("__setstate__", (model, state))?;
    Ok(())
}

mod slides;

fn plain<T: pyo3::PyTypeInfo>(m: &Bound<'_, PyModule>, name: &str) -> PyResult<()> {
    let class: Bound<'_, PyType> = m.py().get_type::<T>();
    class.setattr("__name__", name)?;
    class.setattr("__qualname__", name)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    macro_rules! classes {
        ($($rust:ident => $name:literal),* $(,)?) => {$(
            kit::register::<$rust>(m)?;
            plain::<$rust>(m, $name)?;
        )*};
    }
    classes!(
        Deck => "Deck",
        CoreProperties => "CoreProperties",
        Part => "Part",
        Relationship => "Relationship",
        Slide => "Slide",
        Notes => "Notes",
        Shape => "Shape",
        Placeholder => "Placeholder",
        Section => "Section",
        Bullet => "Bullet",
        TextFrame => "TextFrame",
        Paragraph => "Paragraph",
        Run => "Run",
        Table => "Table",
        Row => "Row",
        Cell => "Cell",
        Picture => "Picture",
        Chart => "Chart",
        Plot => "Plot",
        Categories => "Categories",
        Series => "Series",
        DiagnosticObject => "Diagnostic",
        SlideText => "SlideText",
        Inventory => "Inventory",
        MediaItem => "MediaItem",
    );
    kit::constant(m, "_FAST_SCHEMA_VERSION", SCHEMA_VERSION)?;
    kit::register_function_as(m, "_fast_restore", fast_restore_kit)?;
    let py = m.py();
    RESTORER
        .set(py, m.getattr("_fast_restore")?.unbind())
        .map_err(|_| PyRuntimeError::new_err("the FAST restorer is registered twice"))?;
    kit::register_function_as(
        m,
        "_fast_from_native_pydantic",
        fast_from_native_pydantic_kit,
    )?;
    kit::register_function_as(m, "_fast_from_native_msgspec", fast_from_native_msgspec_kit)?;
    kit::register_function_as(m, "_fast_pydantic_setstate", fast_pydantic_setstate_kit)?;
    kit::register_function_as(m, "_fast_to_json", fast_to_json_kit)?;
    kit::register_function_as(m, "_fast_to_markdown", fast_to_markdown_kit)?;
    kit::register_function_as(m, "_fast_extract_text", fast_extract_text_kit)?;
    kit::register_function_as(m, "_fast_inventory", fast_inventory_kit)?;
    kit::register_function_as(m, "_fast_metadata", fast_metadata_kit)?;
    kit::register_function_as(m, "_fast_thumbnail", fast_thumbnail_kit)?;
    kit::register_function_as(m, "_fast_read_part", fast_read_part_kit)?;
    kit::register_function_as(m, "_fast_extract_media", fast_extract_media_kit)?;
    kit::register_function_as(m, "_fast_parse", fast_parse_kit)?;
    kit::register_function_as(m, "_fast_parse_timed", fast_parse_timed_kit)?;
    kit::register_function_as(m, "_fast_open", fast_open_kit)?;
    kit::register_function_as(m, "_fast_parse_json", fast_parse_json_kit)?;
    kit::register::<FastHandle>(m)?;
    chart_data::register(m)?;
    diff::register(m)?;
    batch::register(m)?;
    slides::register(m)?;
    kit::register_function_as(m, "_fast_parse_threads", fast_parse_threads_kit)?;
    kit::register_function_as(m, "_fast_parse_via_package", fast_parse_via_package_kit)?;
    kit::register_function_as(
        m,
        "_fast_parse_via_package_timed",
        fast_parse_via_package_timed_kit,
    )?;
    edit::register(m)?;
    template::register(m)?;
    Ok(())
}
