//! `pptx.shapes.picture.Movie` and the movie half of `pptx.shapes.shapetree`
//! (`SlideShapes.add_movie`, `_add_video_timing`, and `_MoviePicElementCreator`'s statements,
//! written out in `new_movie_pic`). Each statement is upstream's, in upstream's order, over
//! Python attributes; no XML or package decision is made here.

use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyTuple};

use crate::kit;
use crate::kit::args::unpack2;
use crate::kit::recursion::Hops;
use crate::shapes::{Movie, picture_chain, read_member};

/// Runs `f` with `n` frames below the running entry that upstream's creator has between
/// `add_movie` and the call and this path lacks: each is one more link for the entries `f`
/// reaches and for the limit.
pub(crate) fn under<T>(py: Python<'_>, n: usize, f: impl FnOnce() -> PyResult<T>) -> PyResult<T> {
    let mut hops = Hops::begin();
    for _ in 0..n {
        hops.hop(py)?;
    }
    f()
}

fn pic_of<'py, T>(slf: &Bound<'py, T>) -> PyResult<Bound<'py, PyAny>> {
    slf.as_any().getattr("_pic")
}

fn enum_member<'py>(py: Python<'py>, class: &str, member: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("rusty_pptx.enum.shapes")?
        .getattr(class)?
        .getattr(member)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.picture.Movie", gc)]
impl Movie {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        picture_chain().add_subclass(Movie)
    }

    /// Member of :ref:`PpMediaType` describing this shape.
    ///
    /// The return value is unconditionally `PP_MEDIA_TYPE.MOVIE` in this case.
    #[getter]
    fn media_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        enum_member(slf.py(), "PP_MEDIA_TYPE", "MOVIE")
    }

    /// Return |Image| object containing poster frame for this movie.
    ///
    /// Returns |None| if this movie has no poster frame (uncommon).
    #[getter]
    fn poster_frame<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let slide_part = slf.getattr("part")?;
        let r_id = read_member(&pic_of(slf)?, "blip_rId")?;
        if r_id.is_none() {
            return Ok(r_id);
        }
        slide_part.call_method1("get_image", (r_id,))
    }

    /// Return member of :ref:`MsoShapeType` describing this shape.
    ///
    /// The return value is unconditionally `MSO_SHAPE_TYPE.MEDIA` in this case.
    #[getter]
    fn shape_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        enum_member(slf.py(), "MSO_SHAPE_TYPE", "MEDIA")
    }
}

/// The |_MediaFormat| object for this movie.
///
/// The |_MediaFormat| object provides access to formatting properties for the movie.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.shapes.picture.Movie.media_format")]
fn movie_media_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .import("rusty_pptx.shapes.picture")?
        .getattr("_MediaFormat")?
        .call1((slf.getattr("_pic")?, slf))
}

/// `_MoviePicElementCreator.new_movie_pic(...)`: the statements of its `_pic` in order. The
/// slide part is read from `shapes.part` once for the video and once for the poster frame, as
/// upstream's `_slide_part` property is. Each call that can reach user code runs under the
/// frames upstream's creator has between `add_movie` and that call and this path lacks
/// (`new_movie_pic`, the `lazyproperty.__get__` and getter of `_pic` and of the property
/// asked for, `_shape_name`, `_video_rId`, `_slide_part`), counted from `shapetree.py`.
#[allow(clippy::too_many_arguments)]
fn new_movie_pic<'py>(
    shapes: &Bound<'py, PyAny>,
    shape_id: &Bound<'py, PyAny>,
    movie_file: &Bound<'py, PyAny>,
    x: &Bound<'py, PyAny>,
    y: &Bound<'py, PyAny>,
    cx: &Bound<'py, PyAny>,
    cy: &Bound<'py, PyAny>,
    poster_frame_file: &Bound<'py, PyAny>,
    mime_type: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = shapes.py();
    let new_video_pic = py
        .import("rusty_pptx.oxml.shapes.picture")?
        .getattr("CT_Picture")?
        .getattr("new_video_pic")?;
    let video_class = py.import("rusty_pptx.media")?.getattr("Video")?;
    let video = under(py, 6, || {
        video_class.call_method1("from_path_or_file_like", (movie_file, mime_type))
    })?;
    let shape_name = under(py, 4, || video.getattr("filename"))?;
    let slide_part = under(py, 7, || shapes.getattr("part"))?;
    let (media_r_id, video_r_id) = unpack2(&under(py, 6, || {
        slide_part.call_method1("get_or_add_video_media_part", (&video,))
    })?)?;
    let slide_part = under(py, 6, || shapes.getattr("part"))?;
    let add_image = under(py, 5, || slide_part.getattr("get_or_add_image_part"))?;
    let poster_image_file = if poster_frame_file.is_none() {
        let speaker = py
            .import("rusty_pptx.media")?
            .getattr("SPEAKER_IMAGE_BYTES")?;
        py.import("io")?.getattr("BytesIO")?.call1((speaker,))?
    } else {
        poster_frame_file.clone()
    };
    let (_, poster_frame_r_id) = unpack2(&under(py, 5, || add_image.call1((poster_image_file,)))?)?;
    under(py, 3, || {
        new_video_pic.call1((
            shape_id,
            shape_name,
            video_r_id,
            media_r_id,
            poster_frame_r_id,
            x,
            y,
            cx,
            cy,
        ))
    })
}

/// `SlideShapes.add_movie` after its arguments are bound: `poster_frame_image` and
/// `mime_type` are `None` when the caller gave none.
pub(crate) fn add_movie<'py>(
    slf: &Bound<'py, PyAny>,
    given: &[Option<Bound<'py, PyAny>>],
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let [
        Some(movie_file),
        Some(left),
        Some(top),
        Some(width),
        Some(height),
        poster_frame_image,
        mime_type,
    ] = given
    else {
        return Err(PyTypeError::new_err(
            "argument binding returned the wrong count",
        ));
    };
    let none = py.None().into_bound(py);
    let shape_id = slf.getattr("_next_shape_id")?;
    let default_mime = pyo3::types::PyString::new(py, "video/unknown").into_any();
    let movie_pic = new_movie_pic(
        slf,
        &shape_id,
        movie_file,
        left,
        top,
        width,
        height,
        poster_frame_image.as_ref().unwrap_or(&none),
        mime_type.as_ref().unwrap_or(&default_mime),
    )?;
    slf.getattr("_spTree")?
        .call_method1("append", (&movie_pic,))?;
    slf.call_method1("_add_video_timing", (&movie_pic,))?;
    slf.call_method1("_shape_factory", (movie_pic,))
}

/// `SlideShapes._add_video_timing(pic)`: add a `p:video` element under `p:sld/p:timing`.
///
/// The element will refer to the specified `pic` element by its shape id, and cause the video
/// play controls to appear for that video.
pub(crate) fn add_video_timing<'py>(
    slf: &Bound<'py, PyAny>,
    pic: &Bound<'py, PyAny>,
) -> PyResult<()> {
    let sld = slf
        .getattr("_spTree")?
        .call_method1("xpath", ("/p:sld",))?
        .get_item(0)?;
    let child_tn_lst = sld.call_method0("get_or_add_childTnLst")?;
    let add_video = child_tn_lst.getattr("add_video")?;
    add_video.call1((pic.getattr("shape_id")?,))?;
    Ok(())
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Movie>(m)?;
    crate::shared::plain_name(&m.py().get_type::<Movie>())?;
    kit::constant(
        m,
        "SPEAKER_IMAGE_BYTES",
        PyBytes::new(m.py(), rusty_pptx_core::media::SPEAKER_IMAGE),
    )?;
    kit::register_function_as(m, "_movie_media_format", movie_media_format_kit)
}
