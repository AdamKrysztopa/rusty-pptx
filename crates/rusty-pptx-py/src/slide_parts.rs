//! `pptx.parts.slide` and `pptx.parts.presentation.PresentationPart`: the slide, layout and master
//! parts, and the slide-list helpers `PresentationPart` is built from.

use crate::kit;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple, PyType};
use rusty_pptx_core::opc::constants::{ct, rt};
use rusty_pptx_core::oxml::schema_generated::{ct_presentation, ct_slide_id};
use rusty_pptx_core::slide as core;

use crate::convert::percent_format;
use crate::element::{self, val_to_py, wrap};
use crate::kit::args::wrong_count;
use crate::parts::{XmlPart, blank_xml_part};
use crate::shared::plain_name;
use crate::slide::{Slide, SlideLayout, SlideMaster, element_attr, ours, rid_of};
use crate::values::pack_uri;

/// A |Slide| object for this part's slide element.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.slide.SlidePart.slide")]
fn part_slide<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .get_type::<Slide>()
        .call1((slf.getattr("_element")?, slf))
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.slide.SlideLayoutPart.slide_layout")]
fn part_slide_layout<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .get_type::<SlideLayout>()
        .call1((slf.getattr("_element")?, slf))
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.slide.SlideMasterPart.slide_master")]
fn part_slide_master<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .get_type::<SlideMaster>()
        .call1((slf.getattr("_element")?, slf))
}

// ----------------------------------------------------------------------------- parts

/// Base class for slide parts, including masters, layouts and notes slides.
#[kit::pyclass(
    name = "BaseSlidePart",
    module = "rusty_pptx.parts.slide",
    extends = XmlPart,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct BaseSlidePart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.slide.BaseSlidePart", gc)]
impl BaseSlidePart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        blank_xml_part().add_subclass(BaseSlidePart)
    }

    /// Return an |Image| object containing the image related to this slide by *rId*.
    ///
    /// Raises |KeyError| if no image is related by that id, which would generally indicate a
    /// corrupted .pptx file.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_image<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [r_id] = kit::bind!("pptx.parts.slide.BaseSlidePart.get_image", args, kwargs)?
            .try_into()
            .map_err(|_| PyValueError::new_err("argument binding returned the wrong count"))?;
        slf.call_method1("related_part", (r_id,))?.getattr("image")
    }

    /// Return `(image_part, rId)` pair corresponding to `image_file`.
    ///
    /// The returned |ImagePart| object contains the image in `image_file` and is related to this
    /// slide with the key `rId`. If either the image part or relationship already exists, they are
    /// reused, otherwise they are newly created.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_or_add_image_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [image_file] = kit::bind!(
            "pptx.parts.slide.BaseSlidePart.get_or_add_image_part",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyValueError::new_err("argument binding returned the wrong count"))?;
        let image_part = slf
            .getattr("_package")?
            .call_method1("get_or_add_image_part", (image_file,))?;
        let r_id = slf.call_method1("relate_to", (&image_part, rt::IMAGE))?;
        Ok(PyTuple::new(py, [image_part, r_id])?.into_any())
    }

    /// Name of the slide.
    #[getter]
    fn name<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        match ours(&element) {
            Some(el) => val_to_py(py, el.get().read(py, core::slide_name)?),
            None => element.getattr("cSld")?.getattr("name"),
        }
    }
}

macro_rules! slide_part {
    ($rust:ident, $name:literal, $n:literal, $doc:literal) => {
        #[doc = $doc]
        #[kit::pyclass(
                                                            name = $name,
                                                            module = "rusty_pptx.parts.slide",
                                                            extends = BaseSlidePart,
                                                            subclass,
                                                            frozen,
                                                            weakref
                                                        )]
        pub struct $rust;
    };
}

slide_part!(
    SlidePart,
    "SlidePart",
    29,
    "Slide part. Corresponds to package part `ppt/slides/slide[1-9][0-9]*.xml`."
);
slide_part!(
    SlideLayoutPart,
    "SlideLayoutPart",
    30,
    "Slide layout part. Corresponds to package part `ppt/slideLayouts/slideLayout[1-9][0-9]*.xml`."
);
slide_part!(
    SlideMasterPart,
    "SlideMasterPart",
    31,
    "Slide master part. Corresponds to package part `ppt/slideMasters/slideMaster[1-9][0-9]*.xml`."
);

pub(crate) fn init_base_slide_part() -> PyClassInitializer<BaseSlidePart> {
    blank_xml_part().add_subclass(BaseSlidePart)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.slide.SlidePart", gc)]
impl SlidePart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        init_base_slide_part().add_subclass(SlidePart)
    }

    /// Return a |SlidePart| instance newly created from `slide_layout_part`.
    #[classmethod]
    #[allow(clippy::new_ret_no_self)]
    #[pyo3(signature = (*args, **kwargs))]
    fn new<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let [partname, package, slide_layout_part] =
            kit::bind!("pptx.parts.slide.SlidePart.new", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        let xml = PyString::new(py, &core::sld_xml());
        let element = element::parse_xml(py, xml.as_any())?;
        let slide_part = cls.call1((partname, ct::PML_SLIDE, package, element))?;
        slide_part.call_method1("relate_to", (slide_layout_part, rt::SLIDE_LAYOUT))?;
        Ok(slide_part)
    }

    /// Return rId of newly-added OLE-object part formed from `ole_object_file`.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_embedded_ole_object_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [prog_id, ole_object_file] = kit::bind!(
            "pptx.parts.slide.SlidePart.add_embedded_ole_object_part",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyValueError::new_err("argument binding returned the wrong count"))?;
        let member = py.import("rusty_pptx.enum.shapes")?.getattr("PROG_ID")?;
        let relationship_type = if prog_id.is_instance(&member)? {
            rt::PACKAGE
        } else {
            rt::OLE_OBJECT
        };
        let relate_to = slf.getattr("relate_to")?;
        let factory = py
            .import("rusty_pptx.parts.embeddedpackage")?
            .getattr("EmbeddedPackagePart")?
            .getattr("factory")?;
        let blob = slf.call_method1("_blob_from_file", (ole_object_file,))?;
        let part = factory.call1((prog_id, blob, slf.getattr("_package")?))?;
        relate_to.call1((part, relationship_type))
    }

    /// Return rIds for media and video relationships to media part.
    ///
    /// A new |MediaPart| object is created if it does not already exist (such as would occur if
    /// the same video appeared more than once in a presentation). Two relationships to the media
    /// part are created, one each with MEDIA and VIDEO relationship types. The need for two
    /// appears to be for legacy support for an earlier (pre-Office 2010) PowerPoint media
    /// embedding strategy.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_or_add_video_media_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [video] = kit::bind!(
            "pptx.parts.slide.SlidePart.get_or_add_video_media_part",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyValueError::new_err("argument binding returned the wrong count"))?;
        let media_part = slf
            .getattr("_package")?
            .call_method1("get_or_add_media_part", (video,))?;
        let media_r_id = slf.call_method1("relate_to", (&media_part, rt::MEDIA))?;
        let video_r_id = slf.call_method1("relate_to", (&media_part, rt::VIDEO))?;
        Ok(PyTuple::new(py, [media_r_id, video_r_id])?.into_any())
    }

    /// Return str rId of new |ChartPart| object containing chart of `chart_type`.
    ///
    /// The chart depicts `chart_data` and is related to the slide contained in this part by `rId`.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_chart_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [chart_type, chart_data] =
            kit::bind!("pptx.parts.slide.SlidePart.add_chart_part", args, kwargs)?
                .try_into()
                .map_err(|_| crate::chart_part::wrong_count())?;
        let relate_to = slf.getattr("relate_to")?;
        let new_chart_part = py
            .import("rusty_pptx.parts.slide")?
            .getattr("ChartPart")?
            .getattr("new")?;
        let chart_part =
            new_chart_part.call1((&chart_type, &chart_data, slf.getattr("_package")?))?;
        relate_to.call1((chart_part, rt::CHART))
    }

    /// Integer value that uniquely identifies this slide within this presentation.
    #[getter]
    fn slide_id<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let presentation_part = slf.getattr("package")?.getattr("presentation_part")?;
        presentation_part.call_method1("slide_id", (slf,))
    }

    /// |SlideLayout| object this slide inherits appearance from.
    #[getter]
    fn slide_layout<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.call_method1("part_related_by", (rt::SLIDE_LAYOUT,))?
            .getattr("slide_layout")
    }

    /// `True` if this slide has a notes slide, `False` otherwise.
    ///
    /// A notes slide is created by the :attr:`notes_slide` property when one doesn't exist; use
    /// this property to test for a notes slide without the possible side-effect of creating one.
    #[getter]
    fn has_notes_slide(slf: &Bound<'_, Self>) -> PyResult<bool> {
        crate::notes::slide_part_has_notes_slide(slf.as_any())
    }

    /// Return a newly created |NotesSlidePart| object related to this slide part.
    ///
    /// Caller is responsible for ensuring this slide doesn't already have a notes slide part.
    fn _add_notes_slide_part<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::notes::slide_part_add_notes_slide_part(slf.as_any())
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.slide.SlideLayoutPart", gc)]
impl SlideLayoutPart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        init_base_slide_part().add_subclass(SlideLayoutPart)
    }

    /// Slide master from which this slide layout inherits properties.
    #[getter]
    fn slide_master<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.call_method1("part_related_by", (rt::SLIDE_MASTER,))?
            .getattr("slide_master")
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.slide.SlideMasterPart", gc)]
impl SlideMasterPart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        init_base_slide_part().add_subclass(SlideMasterPart)
    }

    /// Return |SlideLayout| related to this package by `rId`.
    #[pyo3(signature = (*args, **kwargs))]
    fn related_slide_layout<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [r_id] = kit::bind!(
            "pptx.parts.slide.SlideMasterPart.related_slide_layout",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        slf.call_method1("related_part", (r_id,))?
            .getattr("slide_layout")
    }
}

// ----------------------------------------------------------------------------- presentation part

/// `sldId.id` of a child of `p:sldIdLst`.
pub(crate) fn sld_id_value<'py>(item: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = item.py();
    if let Some(el) = ours(item)
        && let Some(val) = el.get().read(py, |doc, n| {
            if rusty_pptx_core::oxml::engine::class_of(doc, n)?.is_some_and(|c| {
                rusty_pptx_core::oxml::schema_generated::CLASSES[c].name == "CT_SlideId"
            }) {
                ct_slide_id::id(doc, n).map(Some)
            } else {
                Ok(None)
            }
        })?
    {
        return val_to_py(py, val);
    }
    item.getattr("id")
}

pub(crate) fn sld_id_rid<'py>(item: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    rid_of(item, ct_slide_id::rId)
}

/// `self._element.sldIdLst`, which upstream iterates without a `None` check.
pub(crate) fn sld_id_lst_items<'py>(
    part: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, pyo3::types::PyIterator>> {
    let py = part.py();
    let element = element_attr(part)?;
    let lst = match ours(&element) {
        Some(el) => {
            let found = el.get().read(py, ct_presentation::sldIdLst)?;
            match found {
                Some(node) => wrap(py, &el.get().loc(), node)?,
                None => py.None().into_bound(py),
            }
        }
        None => element.getattr("sldIdLst")?,
    };
    lst.try_iter()
}

pub(crate) fn next_slide_partname<'py>(part: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = part.py();
    let element = element_attr(part)?;
    let lst = match ours(&element) {
        Some(el) => {
            let node = el.get().write(py, ct_presentation::get_or_add_sldIdLst)?;
            wrap(py, &el.get().loc(), node)?
        }
        None => element.call_method0("get_or_add_sldIdLst")?,
    };
    let name = percent_format(py, "/ppt/slides/slide%d.xml", lst.len()? + 1)?;
    pack_uri(py, &name.extract::<String>()?).map(|u| u.into_bound(py))
}

pub(crate) fn rename_slide_parts(
    part: &Bound<'_, PyAny>,
    r_ids: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = part.py();
    for (idx, r_id) in r_ids.try_iter()?.enumerate() {
        let slide_part = part.call_method1("related_part", (r_id?,))?;
        let name = format!("/ppt/slides/slide{}.xml", idx + 1);
        slide_part.setattr("partname", pack_uri(py, &name)?)?;
    }
    Ok(())
}

pub(crate) fn presentation_part_slide_id<'py>(
    part: &Bound<'py, PyAny>,
    slide_part: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    for sld_id in sld_id_lst_items(part)? {
        let sld_id = sld_id?;
        let related = part.call_method1("related_part", (sld_id_rid(&sld_id)?,))?;
        if related.is(slide_part) {
            return sld_id_value(&sld_id);
        }
    }
    Err(PyValueError::new_err("matching slide_part not found"))
}

pub(crate) fn presentation_part_get_slide<'py>(
    part: &Bound<'py, PyAny>,
    slide_id: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = part.py();
    for sld_id in sld_id_lst_items(part)? {
        let sld_id = sld_id?;
        if sld_id_value(&sld_id)?.eq(slide_id)? {
            return part
                .call_method1("related_part", (sld_id_rid(&sld_id)?,))?
                .getattr("slide");
        }
    }
    Ok(py.None().into_bound(py))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    macro_rules! classes {
        ($($c:ident),* $(,)?) => {$(
            kit::register::<$c>(m)?;
            plain_name(&py.get_type::<$c>())?;
        )*};
    }
    classes!(BaseSlidePart, SlidePart, SlideLayoutPart, SlideMasterPart);
    kit::register_function_as(m, "_part_slide", part_slide_kit)?;
    kit::register_function_as(m, "_part_slide_layout", part_slide_layout_kit)?;
    kit::register_function_as(m, "_part_slide_master", part_slide_master_kit)?;
    Ok(())
}
