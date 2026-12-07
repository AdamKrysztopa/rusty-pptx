//! `pptx.parts.image` (`Image`, `ImagePart`) and the image members of `pptx.package`
//! (`Package.get_or_add_image_part`, `next_image_partname`, `_ImageParts`).
//!
//! Recognition and metadata come from the core's replay of `PIL.Image.open`; everything a
//! Python caller can see of the objects (instance attributes, lazily cached properties, which
//! calls run in which order) follows upstream's class bodies.

use crate::errors::Foreign;
use crate::kit::iter::{Body, IterCore};
use crate::kit::{self, GcRefs};
use parking_lot::Mutex;
use pyo3::exceptions::{
    PyOSError, PyOverflowError, PyTypeError, PyValueError, PyZeroDivisionError,
};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyBytes, PyCFunction, PyDict, PyFloat, PyInt, PyIterator, PyList, PySet, PyString, PyTuple,
    PyType,
};
use rusty_pptx_core::image::{self as core, DpiValue, ImageError, RawDpi};
use rusty_pptx_core::opc::constants::rt;

use crate::parts::{OpcPackage, Part, blank_package, blank_part, init_part};
use crate::values::{LengthCls, length, length_class};

const IMAGE_MODULE: &str = "rusty_pptx.parts.image";
const MAX_IMAGE_PIXELS: i128 = 89_478_485;
const EMU_PER_INCH: i128 = 914_400;

static BUILTINS: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static PACK_URI: PyOnceLock<Py<PyType>> = PyOnceLock::new();

fn builtin<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    BUILTINS
        .get_or_try_init(py, || -> PyResult<_> {
            Ok(py.import("builtins")?.into_any().unbind())
        })?
        .bind(py)
        .getattr(name)
}

fn module_attr<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

/// The bytes of `blob` as `io.BytesIO(blob).getvalue()` sees them; `BytesIO` itself raises for
/// anything that is not bytes-like.
fn blob_bytes(py: Python<'_>, blob: &Bound<'_, PyAny>) -> PyResult<Vec<u8>> {
    if let Ok(b) = blob.cast::<PyBytes>() {
        return Ok(b.as_bytes().to_vec());
    }
    let stream = py.import("io")?.getattr("BytesIO")?.call1((blob,))?;
    stream.call_method0("getvalue")?.extract()
}

fn image_error(py: Python<'_>, error: &ImageError, bytes: &[u8]) -> PyErr {
    let built = || -> PyResult<PyErr> {
        Ok(match error {
            ImageError::Unidentified => {
                let stream = py
                    .import("io")?
                    .getattr("BytesIO")?
                    .call1((PyBytes::new(py, bytes),))?;
                let message = format!("cannot identify image file {}", stream.repr()?);
                let class = Foreign::UnidentifiedImage.class(py)?;
                PyErr::from_value(class.call1((message,))?)
            }
            ImageError::Unsupported { .. } => PyValueError::new_err(error.message()),
            ImageError::Raised { exception, message } => match *exception {
                "OSError" => PyOSError::new_err(message.clone()),
                "ValueError" => PyValueError::new_err(message.clone()),
                "OverflowError" => PyOverflowError::new_err(message.clone()),
                "ZeroDivisionError" => PyZeroDivisionError::new_err(message.clone()),
                "DecompressionBombError" => PyErr::from_value(
                    Foreign::DecompressionBombError
                        .class(py)?
                        .call1((message.clone(),))?,
                ),
                other => PyErr::from_value(builtin(py, other)?.call1((message.clone(),))?),
            },
        })
    };
    built().unwrap_or_else(|e| e)
}

fn int_pair<'py>(py: Python<'py>, a: i64, b: i64) -> PyResult<Bound<'py, PyTuple>> {
    PyTuple::new(py, [a, b])
}

fn px<'py>(py: Python<'py>, side: core::Px) -> PyResult<Bound<'py, PyAny>> {
    Ok(match side {
        core::Px::Int(v) => v.into_pyobject(py)?.into_any(),
        core::Px::Float(v) => PyFloat::new(py, v).into_any(),
    })
}

fn dpi_value_object<'py>(py: Python<'py>, value: &DpiValue) -> PyResult<Bound<'py, PyAny>> {
    Ok(match value {
        DpiValue::Int(i) => i.into_pyobject(py)?.into_any(),
        DpiValue::Float(f) => PyFloat::new(py, *f).into_any(),
        DpiValue::Rational(n, d) => crate::ifd_rational::from_ratio(py, *n, *d)?,
        DpiValue::Str(s) => PyString::new(py, s).into_any(),
        DpiValue::Bytes(b) => PyBytes::new(py, b).into_any(),
        DpiValue::Tuple(items) => PyTuple::new(
            py,
            items
                .iter()
                .map(|v| dpi_value_object(py, v))
                .collect::<PyResult<Vec<_>>>()?,
        )?
        .into_any(),
    })
}

fn dpi_object<'py>(py: Python<'py>, raw: &RawDpi) -> PyResult<Bound<'py, PyAny>> {
    Ok(match raw {
        RawDpi::Missing => py.None().into_bound(py),
        RawDpi::Single(v) => dpi_value_object(py, v)?,
        RawDpi::Pair(a, b) => {
            PyTuple::new(py, [dpi_value_object(py, a)?, dpi_value_object(py, b)?])?.into_any()
        }
    })
}

/// `Emu(value)` for a value that may exceed 64 bits.
fn emu<'py>(py: Python<'py>, value: i128) -> PyResult<Bound<'py, PyAny>> {
    match i64::try_from(value) {
        Ok(v) => Ok(length(py, LengthCls::Emu, v)?.into_bound(py)),
        Err(_) => length_class(py, LengthCls::Emu)?
            .call1((py.get_type::<PyInt>().call1((value.to_string(),))?,)),
    }
}

// ----------------------------------------------------------------------------- Image

/// Immutable value object representing an image such as a JPEG, PNG, or GIF.
#[kit::pyclass(
    name = "Image",
    module = "rusty_pptx.parts.image",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Image;

fn blob_of(slf: &Bound<'_, PyAny>) -> PyResult<Vec<u8>> {
    blob_bytes(slf.py(), &slf.getattr("_blob")?)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.image.Image", gc)]
impl Image {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Image
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [blob, filename] = kit::bind!("pptx.parts.image.Image.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        slf.setattr("_blob", blob)?;
        slf.setattr("_filename", filename)
    }

    /// Return a new |Image| object loaded from the image binary in `blob`.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn from_blob<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let given = kit::bind!("pptx.parts.image.Image.from_blob", args, kwargs)?;
        let none = cls.py().None().into_bound(cls.py());
        let blob = given[0].as_ref().unwrap_or(&none);
        cls.call1((blob, given[1].as_ref().unwrap_or(&none)))
    }

    /// Return a new |Image| object loaded from `image_file`.
    ///
    /// `image_file` can be either a path (str) or a file-like object.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn from_file<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let [image_file] = kit::bind!("pptx.parts.image.Image.from_file", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        let image_file = &image_file;
        let (blob, filename) = if image_file.is_instance_of::<PyString>() {
            let file = builtin(py, "open")?.call1((image_file, "rb"))?;
            let blob = file.call_method0("read");
            let closed = file.call_method0("close");
            let blob = blob?;
            closed?;
            let base = module_attr(py, "os.path", "basename")?.call1((image_file,))?;
            (blob, base)
        } else {
            if builtin(py, "callable")?
                .call1((builtin(py, "getattr")?.call1((image_file, "seek"))?,))?
                .is_truthy()?
            {
                image_file.call_method1("seek", (0,))?;
            }
            (image_file.call_method0("read")?, py.None().into_bound(py))
        };
        cls.call_method1("from_blob", (blob, filename))
    }

    /// The binary image bytestream of this image.
    #[getter]
    fn blob<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_blob")
    }

    /// Filename from path used to load this image, if loaded from the filesystem.
    #[getter]
    fn filename<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_filename")
    }

    #[getter]
    fn _format<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_pil_props")?.get_item(0)
    }
}

/// tuple of image properties extracted from this image using Pillow.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_pil_props")]
fn image_pil_props<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let bytes = blob_of(slf)?;
    let probe = core::probe(&bytes).map_err(|e| image_error(py, &e, &bytes))?;
    if probe.bomb_warning {
        let pixels = probe.pixels_text();
        let message = format!(
            "Image size ({pixels} pixels) exceeds limit of {MAX_IMAGE_PIXELS} pixels, could be decompression bomb DOS attack."
        );
        let category = Foreign::DecompressionBombWarning.class(py)?;
        py.import("warnings")?
            .getattr("warn")?
            .call1((message, category))?;
    }
    Ok(PyTuple::new(
        py,
        [
            PyString::new(py, probe.format).into_any(),
            PyTuple::new(py, [px(py, probe.size.0)?, px(py, probe.size.1)?])?.into_any(),
            dpi_object(py, &probe.dpi)?,
        ],
    )?
    .into_any())
}

/// Canonical file extension for this image e.g. `'png'`.
///
/// The returned extension is all lowercase and is the canonical extension for the content type
/// of this image, regardless of what extension may have been used in its filename, if any.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "ext")]
fn image_ext<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let format = slf.getattr("_format")?;
    let map = PyDict::new(py);
    for (key, value) in [
        ("BMP", "bmp"),
        ("GIF", "gif"),
        ("JPEG", "jpg"),
        ("PNG", "png"),
        ("TIFF", "tiff"),
        ("WMF", "wmf"),
    ] {
        map.set_item(key, value)?;
    }
    if !map.contains(&format)? {
        let message = crate::convert::percent_format(
            py,
            "unsupported image format, expected one of: %s, got '%s'",
            (map.call_method0("keys")?, &format),
        )?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    map.get_item(format)?
        .ok_or_else(|| PyValueError::new_err("unreachable"))
}

/// MIME-type of this image, e.g. `"image/jpeg"`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "content_type")]
fn image_content_type<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    module_attr(slf.py(), "rusty_pptx.opc.spec", "image_content_types")?
        .get_item(slf.getattr("ext")?)
}

/// A (width, height) 2-tuple specifying the dimensions of this image in pixels.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "size")]
fn image_size<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_pil_props")?.get_item(1)
}

/// SHA1 hash digest of the image blob.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "sha1")]
fn image_sha1<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    sha1_of(&slf.getattr("_blob")?)
}

/// `hashlib.sha1(blob).hexdigest()`; anything but bytes goes through `hashlib` itself.
pub(crate) fn sha1_of<'py>(blob: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = blob.py();
    if let Ok(b) = blob.cast::<PyBytes>() {
        return Ok(PyString::new(py, &core::sha1_hex(b.as_bytes())).into_any());
    }
    py.import("hashlib")?
        .getattr("sha1")?
        .call1((blob,))?
        .call_method0("hexdigest")
}

/// `int(round(float(dpi)))`, or 72 when that is out of range or `dpi` is not a number.
fn int_dpi(py: Python<'_>, dpi: &Bound<'_, PyAny>) -> PyResult<i64> {
    let attempt = || -> PyResult<i64> {
        let rounded = builtin(py, "round")?.call1((builtin(py, "float")?.call1((dpi,))?,))?;
        let value = builtin(py, "int")?.call1((rounded,))?;
        Ok(if value.lt(1)? || value.gt(2048)? {
            72
        } else {
            value.extract::<i64>()?
        })
    };
    match attempt() {
        Err(e) if e.is_instance_of::<PyTypeError>(py) || e.is_instance_of::<PyValueError>(py) => {
            Ok(72)
        }
        other => other,
    }
}

/// A (horz_dpi, vert_dpi) 2-tuple specifying the dots-per-inch resolution of this image.
///
/// A default value of (72, 72) is used if the dpi is not specified in the image file.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "dpi")]
fn image_dpi<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let raw = slf.getattr("_pil_props")?.get_item(2)?;
    if raw.is_instance_of::<PyTuple>() {
        let first = int_dpi(py, &raw.get_item(0)?)?;
        let second = int_dpi(py, &raw.get_item(1)?)?;
        return Ok(int_pair(py, first, second)?.into_any());
    }
    Ok(int_pair(py, 72, 72)?.into_any())
}

// ----------------------------------------------------------------------------- ImagePart

/// An image part.
///
/// An image part generally has a partname matching the regex `ppt/media/image[1-9][0-9]*.*`.
#[kit::pyclass(
    name = "ImagePart",
    module = "rusty_pptx.parts.image",
    extends = Part,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ImagePart {
    filename: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

fn image_class<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    module_attr(py, IMAGE_MODULE, "Image")
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.image.ImagePart", gc)]
impl ImagePart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        blank_part().add_subclass(ImagePart {
            written: crate::kit::gc::Written::new(),
            filename: Mutex::new(None),
        })
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let given = kit::bind!("pptx.parts.image.ImagePart.__init__", args, kwargs)?;
        let [
            Some(partname),
            Some(content_type),
            Some(package),
            Some(blob),
            filename,
        ] = &given[..]
        else {
            return Err(PyTypeError::new_err("unreachable"));
        };
        let filename = filename.as_ref();
        init_part(
            slf.as_super(),
            partname,
            content_type,
            package,
            Some(blob),
            None,
        )?;
        let displaced = std::mem::replace(
            &mut *slf.get().filename.lock(),
            filename
                .filter(|f| !f.is_none())
                .map(|f| f.clone().unbind()),
        );
        drop(displaced);
        Ok(())
    }

    /// Return new |ImagePart| instance containing `image`.
    ///
    /// `image` is an |Image| object.
    #[classmethod]
    #[pyo3(name = "new", signature = (*args, **kwargs))]
    fn from_image<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [package, image] = kit::bind!("pptx.parts.image.ImagePart.new", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        let (package, image) = (&package, &image);
        let next_partname = package.getattr("next_image_partname")?;
        let partname = next_partname.call1((image.getattr("ext")?,))?;
        cls.call1((
            partname,
            image.getattr("content_type")?,
            package,
            image.getattr("blob")?,
            image.getattr("filename")?,
        ))
    }

    #[getter]
    #[frameless]
    fn _filename(slf: &Bound<'_, Self>) -> Py<PyAny> {
        let py = slf.py();
        slf.get()
            .filename
            .lock()
            .as_ref()
            .map_or_else(|| py.None(), |f| f.clone_ref(py))
    }

    #[setter(_filename)]
    #[frameless]
    fn set_private_filename(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) {
        let displaced = slf.get().filename.lock().replace(value.clone().unbind());
        drop(displaced);
    }

    /// The filename associated with this image.
    ///
    /// Either the filename of the original image or a generic name of the form `image.ext` where
    /// `ext` is appropriate to the image file format, e.g. `'jpg'`. An image created using a path
    /// will have that filename; one created with a file-like object will have a generic name.
    #[getter]
    fn desc<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let filename = slf.getattr("_filename")?;
        if filename.is_none() {
            let message =
                crate::convert::percent_format(slf.py(), "image.%s", (slf.getattr("ext")?,))?;
            return Ok(message);
        }
        Ok(filename)
    }

    /// File-name extension for this image e.g. `'png'`.
    #[getter]
    fn ext<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("partname")?.getattr("ext")
    }

    /// An |Image| object containing the image in this image part.
    ///
    /// Note this is a `pptx.image.Image` object, not a PIL Image.
    #[getter]
    fn image<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        image_class(py)?.call1((slf.getattr("_blob")?, slf.getattr("desc")?))
    }

    /// Return scaled image dimensions in EMU based on the combination of parameters supplied.
    ///
    /// If `scaled_cx` and `scaled_cy` are both |None|, the native image size is returned. If
    /// neither `scaled_cx` nor `scaled_cy` is |None|, their values are returned unchanged. If a
    /// value is provided for either `scaled_cx` or `scaled_cy` and the other is |None|, the
    /// missing value is calculated such that the image's aspect ratio is preserved.
    #[pyo3(signature = (*args, **kwargs))]
    fn scale<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let [scaled_cx, scaled_cy] = kit::bind!("pptx.parts.image.ImagePart.scale", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        let (scaled_cx, scaled_cy) = (&scaled_cx, &scaled_cy);
        let native = slf.getattr("_native_size")?;
        let image_cx = native.get_item(0)?;
        let image_cy = native.get_item(1)?;
        let pair = |a: &Bound<'py, PyAny>, b: &Bound<'py, PyAny>| PyTuple::new(py, [a, b]);
        let float = builtin(py, "float")?;
        let ratio = |known: &Bound<'py, PyAny>,
                     image_known: &Bound<'py, PyAny>,
                     image_other: &Bound<'py, PyAny>|
         -> PyResult<Bound<'py, PyAny>> {
            let factor = float.call1((known,))?.div(float.call1((image_known,))?)?;
            let other = image_other.mul(factor)?;
            builtin(py, "int")?.call1((builtin(py, "round")?.call1((other,))?,))
        };
        if scaled_cx.is_truthy()? && scaled_cy.is_truthy()? {
            return pair(scaled_cx, scaled_cy);
        }
        if scaled_cx.is_truthy()? && !scaled_cy.is_truthy()? {
            let cy = ratio(scaled_cx, &image_cx, &image_cy)?;
            return pair(scaled_cx, &cy);
        }
        if !scaled_cx.is_truthy()? && scaled_cy.is_truthy()? {
            let cx = ratio(scaled_cy, &image_cy, &image_cx)?;
            return pair(&cx, scaled_cy);
        }
        pair(&image_cx, &image_cy)
    }

    /// (horz_dpi, vert_dpi) pair representing the dots-per-inch resolution of this image.
    #[getter]
    fn _dpi<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        image_class(slf.py())?
            .call_method1("from_blob", (slf.getattr("_blob")?,))?
            .getattr("dpi")
    }

    /// A (width, height) 2-tuple representing the dimensions of this image in pixels.
    #[getter]
    fn _px_size<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        image_class(slf.py())?
            .call_method1("from_blob", (slf.getattr("_blob")?,))?
            .getattr("size")
    }

    /// A (width, height) 2-tuple representing the native dimensions of the image in EMU.
    ///
    /// Calculated based on the image DPI value, if present, assuming 72 dpi as a default.
    #[getter]
    fn _native_size<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let dpi = slf.getattr("_dpi")?;
        let (horz_dpi, vert_dpi) = (dpi.get_item(0)?, dpi.get_item(1)?);
        let px = slf.getattr("_px_size")?;
        let (width_px, height_px) = (px.get_item(0)?, px.get_item(1)?);
        let exact = |dpi: &Bound<'py, PyAny>, px: &Bound<'py, PyAny>| -> Option<(i128, u32)> {
            let dpi = dpi.cast_exact::<PyInt>().ok()?.extract::<u32>().ok()?;
            let px = px.cast_exact::<PyInt>().ok()?.extract::<u64>().ok()?;
            (dpi > 0).then_some((i128::from(px), dpi))
        };
        if let (Some(w), Some(h)) = (exact(&horz_dpi, &width_px), exact(&vert_dpi, &height_px))
            && let Some((cx, cy)) = core::try_emu_size((w.0, h.0), (w.1, h.1))
        {
            return Ok(PyTuple::new(py, [emu(py, cx)?, emu(py, cy)?])?.into_any());
        }
        let per_inch = EMU_PER_INCH.into_pyobject(py)?;
        let axis =
            |px: &Bound<'py, PyAny>, dpi: &Bound<'py, PyAny>| -> PyResult<Bound<'py, PyAny>> {
                let value = builtin(py, "int")?.call1((per_inch.mul(px)?.div(dpi)?,))?;
                length_class(py, LengthCls::Emu)?.call1((value,))
            };
        let width = axis(&width_px, &horz_dpi)?;
        let height = axis(&height_px, &vert_dpi)?;
        Ok(PyTuple::new(py, [width, height])?.into_any())
    }
}

/// The 40-character SHA1 hash digest for the image binary of this image part.
///
/// like: `"1be010ea47803b00e140b852765cdf84f491da47"`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "sha1")]
fn image_part_sha1<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    sha1_of(&slf.getattr("_blob")?)
}

// ----------------------------------------------------------------------------- _ImageParts

/// Provides access to the image parts in a package.
#[kit::pyclass(
    name = "_ImageParts",
    module = "rusty_pptx.package",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ImageParts;

/// What `_ImageParts.__iter__` is, a generator: nothing runs until the first item is asked for,
/// and the walk over relationships resumes where it was suspended, so edits made between two
/// items are seen as in `OpcPackage.iter_rels`.
#[kit::pyclass(name = "generator", module = "builtins", frozen)]
pub struct ImagePartsIter {
    pub(crate) core: IterCore,
}

#[derive(GcRefs)]
pub(crate) struct ImageWalk {
    package: Py<PyAny>,
    #[gc(skip)]
    started: bool,
    stack: Vec<Py<PyIterator>>,
    pending: Option<Py<PyAny>>,
    visited: Py<PySet>,
    found: Py<PyAny>,
    public: Option<Py<PyIterator>>,
    #[gc(skip)]
    media: bool,
    /// `package` is the `_MediaParts` whose `_package` the generator body reads when it first
    /// runs, as upstream's does.
    #[gc(skip)]
    holder: bool,
}

impl ImageWalk {
    pub(crate) fn new(
        py: Python<'_>,
        package: Py<PyAny>,
        media: bool,
        holder: bool,
    ) -> PyResult<ImageWalk> {
        Ok(ImageWalk {
            package,
            started: false,
            stack: Vec::new(),
            pending: None,
            visited: PySet::empty(py)?.unbind(),
            found: PyList::empty(py).into_any().unbind(),
            public: None,
            media,
            holder,
        })
    }
}

impl Body for ImageWalk {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        Ok(ImageWalk::advance(self, py)?.map(Bound::unbind))
    }
}

impl ImageWalk {
    fn advance<'py>(walk: &mut ImageWalk, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        if !walk.started {
            walk.started = true;
            if walk.holder {
                let package = walk.package.bind(py).getattr("_package")?.unbind();
                walk.package = package;
            }
            let package = walk.package.bind(py);
            let method = package.getattr("iter_rels")?;
            let ours = package.is_instance_of::<OpcPackage>()
                && method.cast::<PyCFunction>().is_ok()
                && method.eq(py
                    .get_type::<OpcPackage>()
                    .getattr("iter_rels")?
                    .call_method1("__get__", (package,))?)?;
            if ours {
                let rels = package.getattr("_rels")?;
                walk.stack
                    .push(rels.call_method0("values")?.try_iter()?.unbind());
            } else {
                walk.public = Some(method.call0()?.try_iter()?.unbind());
            }
        }
        loop {
            if let Some(public) = &walk.public {
                let Some(rel) = public.bind(py).clone().next() else {
                    return Ok(None);
                };
                if let Some(part) = image_part_of(&rel?, walk, py)? {
                    return Ok(Some(part));
                }
                continue;
            }
            if let Some(rel) = walk.pending.take() {
                let rel = rel.into_bound(py);
                if !rel.getattr("is_external")?.is_truthy()? {
                    let part = rel.getattr("target_part")?;
                    let visited = walk.visited.bind(py);
                    if !visited.contains(&part)? {
                        visited.add(&part)?;
                        let rels = part.getattr("rels")?;
                        walk.stack
                            .push(rels.call_method0("values")?.try_iter()?.unbind());
                    }
                }
            }
            let Some(top) = walk.stack.last() else {
                return Ok(None);
            };
            let Some(rel) = top.bind(py).clone().next() else {
                walk.stack.pop();
                continue;
            };
            let rel = rel?;
            walk.pending = Some(rel.clone().unbind());
            if let Some(part) = image_part_of(&rel, walk, py)? {
                return Ok(Some(part));
            }
        }
    }
}

/// The body of `_ImageParts.__iter__`'s loop: the target part of an internal image relationship
/// that has not been yielded yet.
fn image_part_of<'py>(
    rel: &Bound<'py, PyAny>,
    walk: &ImageWalk,
    py: Python<'py>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    if rel.getattr("is_external")?.is_truthy()? {
        return Ok(None);
    }
    let reltype = rel.getattr("reltype")?;
    let mut wanted = false;
    let reltypes: &[&str] = if walk.media {
        &[rt::MEDIA, rt::VIDEO]
    } else {
        &[rt::IMAGE]
    };
    for candidate in reltypes {
        if reltype.eq(candidate)? {
            wanted = true;
            break;
        }
    }
    if !wanted {
        return Ok(None);
    }
    let part = rel.getattr("target_part")?;
    let found = walk.found.bind(py);
    if found.contains(&part)? {
        return Ok(None);
    }
    found.call_method1("append", (&part,))?;
    Ok(Some(part))
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl ImagePartsIter {}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.package._ImageParts", gc)]
impl ImageParts {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        ImageParts
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [package] = kit::bind!("pptx.package._ImageParts.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        slf.setattr("_package", package)
    }

    /// Generate a reference to each |ImagePart| object in the package.
    fn __iter__(slf: &Bound<'_, Self>) -> PyResult<ImagePartsIter> {
        let py = slf.py();
        Ok(ImagePartsIter {
            core: IterCore::new(ImageWalk::new(
                py,
                slf.getattr("_package")?.unbind(),
                false,
                false,
            )?),
        })
    }

    /// Return |ImagePart| object containing the image in `image_file`.
    ///
    /// `image_file` can be either a path to an image file or a file-like object
    /// containing an image. If an image part containing this same image already exists,
    /// that instance is returned, otherwise a new image part is created.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_or_add_image_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [image_file] = kit::bind!(
            "pptx.package._ImageParts.get_or_add_image_part",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("unreachable"))?;
        let image = image_class(py)?.call_method1("from_file", (image_file,))?;
        let found = slf.call_method1("_find_by_sha1", (image.getattr("sha1")?,))?;
        if found.is_truthy()? {
            return Ok(found);
        }
        module_attr(py, IMAGE_MODULE, "ImagePart")?
            .call_method1("new", (slf.getattr("_package")?, image))
    }

    /// Return an |ImagePart| object belonging to this package or |None| if
    /// no matching image part is found. The image part is identified by the
    /// SHA1 hash digest of the image binary it contains.
    #[pyo3(signature = (*args, **kwargs))]
    fn _find_by_sha1<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [sha1] = kit::bind!("pptx.package._ImageParts._find_by_sha1", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        let sha1 = &sha1;
        for image_part in slf.try_iter()? {
            let image_part = image_part?;
            if !image_part.hasattr("sha1")? {
                continue;
            }
            if image_part.getattr("sha1")?.eq(sha1)? {
                return Ok(image_part);
            }
        }
        Ok(slf.py().None().into_bound(slf.py()))
    }
}

// ----------------------------------------------------------------------------- Package

/// An overall .pptx package.
#[kit::pyclass(
    name = "Package",
    module = "rusty_pptx.package",
    extends = OpcPackage,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Package;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.package.Package", gc)]
impl Package {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        blank_package().add_subclass(Package)
    }

    /// Reference to the |Presentation| instance contained in this package.
    #[getter]
    fn presentation_part<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("main_document_part")
    }

    /// Return an |ImagePart| object containing the image in *image_file*. If
    /// the image part already exists in this package, it is reused,
    /// otherwise a new one is created.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_or_add_image_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [image_file] = kit::bind!("pptx.package.Package.get_or_add_image_part", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        slf.getattr("_image_parts")?
            .call_method1("get_or_add_image_part", (image_file,))
    }

    /// Return a |PackURI| instance representing the next available image partname.
    ///
    /// Partname uses the next available sequence number. *ext* is used as the extention on the
    /// returned partname.
    #[pyo3(signature = (*args, **kwargs))]
    fn next_image_partname<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [ext] = kit::bind!("pptx.package.Package.next_image_partname", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        let ext = &ext;
        let package: &Bound<'py, OpcPackage> = slf.as_super();
        let idx = package
            .get()
            .handle()?
            .read(py, |pkg| pkg.next_image_idx())?;
        let name = crate::convert::percent_format(py, "/ppt/media/image%d.%s", (idx, ext))?;
        PACK_URI
            .import(py, "rusty_pptx.opc.packuri", "PackURI")?
            .call1((name,))
    }

    /// Return a |MediaPart| object containing the media in *media*.
    ///
    /// If a media part for this media bytestream ("file") is already present in this package,
    /// it is reused, otherwise a new one is created.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_or_add_media_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [media] = kit::bind!("pptx.package.Package.get_or_add_media_part", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        slf.getattr("_media_parts")?
            .call_method1("get_or_add_media_part", (media,))
    }

    /// Return |PackURI| instance for next available media partname.
    ///
    /// Partname is first available, starting at sequence number 1. Empty sequence numbers are
    /// reused. *ext* is used as the extension on the returned partname.
    #[pyo3(signature = (*args, **kwargs))]
    fn next_media_partname<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [ext] = kit::bind!("pptx.package.Package.next_media_partname", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("unreachable"))?;
        let package: &Bound<'py, OpcPackage> = slf.as_super();
        let idx = package
            .get()
            .handle()?
            .read(py, |pkg| pkg.next_media_idx())?;
        let name = crate::convert::percent_format(py, "/ppt/media/media%d.%s", (idx, &ext))?;
        PACK_URI
            .import(py, "rusty_pptx.opc.packuri", "PackURI")?
            .call1((name,))
    }
}

/// |_ImageParts| object providing access to the image parts in this package.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "_image_parts")]
fn package_image_parts<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    module_attr(slf.py(), "rusty_pptx.package", "_ImageParts")?.call1((slf,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Image>(m)?;
    kit::register::<ImagePart>(m)?;
    kit::register::<ImageParts>(m)?;
    kit::register::<ImagePartsIter>(m)?;
    crate::ifd_rational::register(m)?;
    kit::register::<Package>(m)?;
    for class in [
        m.py().get_type::<Image>(),
        m.py().get_type::<ImagePart>(),
        m.py().get_type::<ImageParts>(),
        m.py().get_type::<Package>(),
    ] {
        crate::shared::plain_name(&class)?;
    }
    kit::register_function_as(m, "_image_pil_props", image_pil_props_kit)?;
    kit::register_function_as(m, "_image_ext", image_ext_kit)?;
    kit::register_function_as(m, "_image_content_type", image_content_type_kit)?;
    kit::register_function_as(m, "_image_size", image_size_kit)?;
    kit::register_function_as(m, "_image_sha1", image_sha1_kit)?;
    kit::register_function_as(m, "_image_dpi", image_dpi_kit)?;
    kit::register_function_as(m, "_image_part_sha1", image_part_sha1_kit)?;
    kit::register_function_as(m, "_package_image_parts", package_image_parts_kit)?;
    Ok(())
}
