//! `pptx.media` (`Video`), `pptx.parts.media` (`MediaPart`) and the media members of
//! `pptx.package` (`_MediaParts`; `Package.get_or_add_media_part` and `next_media_partname` are
//! in `image.rs` beside the image ones). Every Python-visible lookup follows upstream's class
//! bodies in the order they are made.

use crate::image::{ImageWalk, sha1_of};
use crate::kit;
use crate::kit::iter::IterCore;
use crate::parts::{Part, blank_part};
use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyAnyMethods, PyDict, PyString, PyTuple, PyType};
use rusty_pptx_core::media as core;
use rusty_pptx_core::opc::constants::ct;

static BUILTINS: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

fn builtin<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    BUILTINS
        .get_or_try_init(py, || -> PyResult<_> {
            Ok(py.import("builtins")?.into_any().unbind())
        })?
        .bind(py)
        .getattr(name)
}

fn unreachable_count() -> PyErr {
    PyTypeError::new_err("argument binding returned the wrong count")
}

// ----------------------------------------------------------------------------- Video

/// Immutable value object representing a video such as MP4.
#[kit::pyclass(
    name = "Video",
    module = "rusty_pptx.media",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Video;

/// The text of `value` when it is exactly a `str` or `None`: the case the core can decide.
fn plain_text(value: &Bound<'_, PyAny>) -> Option<Option<String>> {
    if value.is_none() {
        return Some(None);
    }
    if !value.is_exact_instance_of::<PyString>() {
        return None;
    }
    value.extract::<String>().ok().map(Some)
}

/// `Video.ext` looks up an arbitrary MIME type in a Python dictionary.
fn ext_from_mime<'py>(mime_type: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = mime_type.py();
    if let Some(mime) = plain_text(mime_type) {
        return Ok(PyString::new(py, core::ext_for_mime(mime.as_deref())).into_any());
    }
    let table = PyDict::new(py);
    for (mime, ext) in [
        (ct::ASF, "asf"),
        (ct::AVI, "avi"),
        (ct::MOV, "mov"),
        (ct::MP4, "mp4"),
        (ct::MPG, "mpg"),
        (ct::MS_VIDEO, "avi"),
        (ct::SWF, "swf"),
        (ct::WMV, "wmv"),
        (ct::X_MS_VIDEO, "avi"),
    ] {
        table.set_item(mime, ext)?;
    }
    table.call_method1("get", (mime_type, "vid"))
}

/// The factories of `Video` as Python functions installed on the class, so their signatures
/// carry upstream's annotations.
pub struct VideoFactories;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.media.Video", onto = Video)]
impl VideoFactories {
    /// Return a new |Video| object loaded from image binary in `blob`.
    #[classmethod]
    fn from_blob<'py>(
        cls: &Bound<'py, PyAny>,
        blob: &Bound<'py, PyAny>,
        mime_type: &Bound<'py, PyAny>,
        filename: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        cls.call1((blob, mime_type, filename))
    }

    /// Return a new |Video| object containing video in `movie_file`.
    ///
    /// `movie_file` can be either a path (string) or a file-like (e.g. StringIO) object.
    #[classmethod]
    fn from_path_or_file_like<'py>(
        cls: &Bound<'py, PyAny>,
        movie_file: &Bound<'py, PyAny>,
        mime_type: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let (blob, filename) = if movie_file.is_instance_of::<PyString>() {
            let file = builtin(py, "open")?.call1((movie_file, "rb"))?;
            let blob = file.call_method0("read");
            let closed = file.call_method0("close");
            let blob = blob?;
            closed?;
            let base = py
                .import("os.path")?
                .getattr("basename")?
                .call1((movie_file,))?;
            (blob, base)
        } else {
            (movie_file.call_method0("read")?, py.None().into_bound(py))
        };
        cls.call_method1("from_blob", (blob, mime_type, filename))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.media.Video", gc)]
impl Video {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Video
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [blob, mime_type, filename] = kit::bind!("pptx.media.Video.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| unreachable_count())?;
        slf.setattr("_blob", blob)?;
        slf.setattr("_mime_type", mime_type)?;
        slf.setattr("_filename", filename)
    }

    /// The bytestream of the media "file".
    #[getter]
    fn blob<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_blob")
    }

    /// MIME-type of this media, e.g. `'video/mp4'`.
    #[getter]
    fn content_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_mime_type")
    }

    /// Return the file extension for this video, e.g. 'mp4'.
    ///
    /// The extension is that from the actual filename if known. Otherwise it is the lowercase
    /// canonical extension for the video's MIME type. 'vid' is used if the MIME type is
    /// 'video/unknown'.
    #[getter]
    fn ext<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        if slf.getattr("_filename")?.is_truthy()? {
            let filename = slf.getattr("_filename")?;
            if let Some(Some(name)) = plain_text(&filename) {
                return Ok(PyString::new(py, core::splitext_ext(&name)).into_any());
            }
            return py
                .import("os.path")?
                .getattr("splitext")?
                .call1((filename,))?
                .get_item(1)?
                .call_method1("lstrip", (".",));
        }
        ext_from_mime(&slf.getattr("_mime_type")?)
    }

    /// Return a filename.ext string appropriate to this video.
    ///
    /// The base filename from the original path is used if this image was loaded from the
    /// filesystem. If no filename is available, such as when the video object is created from
    /// an in-memory stream, the string 'movie.{ext}' is used where 'ext' is suitable to the
    /// video format, such as 'mp4'.
    #[getter]
    fn filename<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        if !slf.getattr("_filename")?.is_none() {
            return slf.getattr("_filename");
        }
        crate::convert::percent_format(slf.py(), "movie.%s", slf.getattr("ext")?)
    }
}

/// The SHA1 hash digest for the binary "file" of this video.
///
/// Example: `'1be010ea47803b00e140b852765cdf84f491da47'`
#[guard_macros::guarded]
#[kit::pyfunction("pptx.media.Video.sha1")]
fn video_sha1<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    sha1_of(&slf.getattr("_blob")?)
}

// ----------------------------------------------------------------------------- MediaPart

/// A media part, containing an audio or video resource.
///
/// A media part generally has a partname matching the regex `ppt/media/media[1-9][0-9]*.*`.
#[kit::pyclass(
    name = "MediaPart",
    module = "rusty_pptx.parts.media",
    extends = Part,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct MediaPart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.media.MediaPart", gc)]
impl MediaPart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        blank_part().add_subclass(MediaPart)
    }

    /// Return new |MediaPart| instance containing `media`.
    ///
    /// `media` must be a |Media| object.
    #[classmethod]
    #[pyo3(name = "new", signature = (*args, **kwargs))]
    fn from_media<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [package, media] = kit::bind!("pptx.parts.media.MediaPart.new", args, kwargs)?
            .try_into()
            .map_err(|_| unreachable_count())?;
        let (package, media) = (&package, &media);
        let next_partname = package.getattr("next_media_partname")?;
        let partname = next_partname.call1((media.getattr("ext")?,))?;
        cls.call1((
            partname,
            media.getattr("content_type")?,
            package,
            media.getattr("blob")?,
        ))
    }
}

/// The SHA1 hash digest for the media binary of this media part.
///
/// Example: `'1be010ea47803b00e140b852765cdf84f491da47'`
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.media.MediaPart.sha1")]
fn media_part_sha1<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    sha1_of(&slf.getattr("_blob")?)
}

// ----------------------------------------------------------------------------- _MediaParts

/// Provides access to the media parts in a package.
///
/// Supports iteration and :meth:`get()` using the media object SHA1 hash as its key.
#[kit::pyclass(
    name = "_MediaParts",
    module = "rusty_pptx.package",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct MediaParts;

/// What `_MediaParts.__iter__` is, a generator.
#[kit::pyclass(name = "generator", module = "builtins", frozen)]
pub struct MediaPartsIter {
    core: IterCore,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl MediaPartsIter {}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.package._MediaParts", gc)]
impl MediaParts {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        MediaParts
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [package] = kit::bind!("pptx.package._MediaParts.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| unreachable_count())?;
        slf.setattr("_package", package)
    }

    /// Generate a reference to each |MediaPart| object in the package.
    fn __iter__(slf: &Bound<'_, Self>) -> PyResult<MediaPartsIter> {
        let py = slf.py();
        Ok(MediaPartsIter {
            core: IterCore::named(
                ImageWalk::new(py, slf.clone().into_any().unbind(), true, true)?,
                "__iter__",
                "_MediaParts.__iter__",
            ),
        })
    }

    /// Return a |MediaPart| object containing the media in `media`.
    ///
    /// If this package already contains a media part for the same bytestream, that instance is
    /// returned, otherwise a new media part is created.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_or_add_media_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [media] = kit::bind!(
            "pptx.package._MediaParts.get_or_add_media_part",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| unreachable_count())?;
        let find_by_sha1 = slf.getattr("_find_by_sha1")?;
        let found = find_by_sha1.call1((media.getattr("sha1")?,))?;
        if !found.is_none() {
            return Ok(found);
        }
        py.import("rusty_pptx.parts.media")?
            .getattr("MediaPart")?
            .call_method1("new", (slf.getattr("_package")?, media))
    }

    /// Return |MediaPart| object having `sha1` hash or None if not found.
    ///
    /// All media parts belonging to this package are considered. A media part is identified by
    /// the SHA1 hash digest of its bytestream ("file").
    #[pyo3(signature = (*args, **kwargs))]
    fn _find_by_sha1<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [sha1] = kit::bind!("pptx.package._MediaParts._find_by_sha1", args, kwargs)?
            .try_into()
            .map_err(|_| unreachable_count())?;
        for media_part in slf.try_iter()? {
            let media_part = media_part?;
            if media_part.getattr("sha1")?.eq(&sha1)? {
                return Ok(media_part);
            }
        }
        Ok(slf.py().None().into_bound(slf.py()))
    }
}

/// |_MediaParts| object providing access to the media parts in this package.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.package.Package._media_parts")]
fn package_media_parts<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .import("rusty_pptx.package")?
        .getattr("_MediaParts")?
        .call1((slf,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Video>(m)?;
    kit::install::<VideoFactories>(m)?;
    kit::register::<MediaPart>(m)?;
    kit::register::<MediaParts>(m)?;
    kit::register::<MediaPartsIter>(m)?;
    for class in [
        m.py().get_type::<Video>(),
        m.py().get_type::<MediaPart>(),
        m.py().get_type::<MediaParts>(),
    ] {
        crate::shared::plain_name(&class)?;
    }
    kit::register_function_as(m, "_video_sha1", video_sha1_kit)?;
    kit::register_function_as(m, "_media_part_sha1", media_part_sha1_kit)?;
    kit::register_function_as(m, "_package_media_parts", package_media_parts_kit)?;
    Ok(())
}
