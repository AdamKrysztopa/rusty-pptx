use pyo3::prelude::*;

pub mod action;
mod answer;
pub mod autoshape;
pub mod chart_axis;
pub mod chart_category;
pub mod chart_chart;
pub mod chart_data;
pub mod chart_datalabel;
pub mod chart_legend;
pub mod chart_marker;
pub mod chart_part;
pub mod chart_plot;
pub mod chart_point;
pub mod chart_rewriter;
pub mod chart_series;
mod chart_series_writers;
pub mod chart_title;
pub mod chart_walk;
pub mod chart_xlsx;
pub mod chart_xmlwriter;
pub mod chtfmt;
pub mod connector;
pub mod convert;
pub mod coreprops;
pub mod dml;
#[cfg(feature = "test-hooks")]
mod edit_script;
pub mod element;
mod element_iter;
mod element_tree;
pub mod embedded_part;
pub mod errlog;
pub mod errors;
pub mod fast;
pub mod fast_write;
pub mod freeform;
pub mod handle;
pub mod ifd_rational;
pub mod image;
pub mod kit;
#[cfg(feature = "test-hooks")]
mod kit_hooks;
mod lease;
mod loc;
mod locks;
pub mod media;
pub mod movie;
pub mod notes;
pub mod ole;
#[cfg(feature = "test-hooks")]
mod opc_hooks;
pub mod oxml_chart_axis;
pub mod oxml_chart_chart;
pub mod oxml_chart_datalabel;
pub mod oxml_chart_marker;
pub mod oxml_chart_series;
pub mod oxml_chart_title;
pub mod oxml_coreprops;
pub mod oxml_hand;
pub mod oxml_paths;
#[cfg(feature = "test-hooks")]
mod oxml_script;
pub mod oxml_shapes;
pub mod oxml_slide;
pub mod oxml_table;
pub mod oxml_text;
pub mod parts;
pub mod picture;
#[cfg(feature = "test-hooks")]
mod pkg_hooks;
pub mod placeholder;
#[cfg(feature = "plant-alias-add-class")]
#[path = "../plant/alias_add_class.rs"]
mod plant_alias_add_class;
#[cfg(feature = "plant-alias-register")]
#[path = "../plant/alias_register.rs"]
mod plant_alias_register;
#[cfg(feature = "plant-captured-part-id")]
#[path = "../plant/captured_part_id.rs"]
mod plant_captured_part_id;
#[cfg(feature = "plant-control")]
#[path = "../plant/control.rs"]
mod plant_control;
#[cfg(feature = "plant-control-paths")]
#[path = "../plant/control_paths.rs"]
mod plant_control_paths;
#[cfg(feature = "plant-hand-norefs")]
#[path = "../plant/hand_norefs.rs"]
mod plant_hand_norefs;
#[cfg(feature = "plant-raw-add-attr")]
#[path = "../plant/raw_add_attr.rs"]
mod plant_raw_add_attr;
#[cfg(feature = "plant-raw-add-class")]
#[path = "../plant/raw_add_class.rs"]
mod plant_raw_add_class;
#[cfg(feature = "plant-raw-add-function")]
#[path = "../plant/raw_add_function.rs"]
mod plant_raw_add_function;
#[cfg(feature = "plant-raw-from-code")]
#[path = "../plant/raw_from_code.rs"]
mod plant_raw_from_code;
#[cfg(feature = "plant-raw-loc-part")]
#[path = "../plant/raw_loc_part.rs"]
mod plant_raw_loc_part;
#[cfg(feature = "plant-raw-part-key")]
#[path = "../plant/raw_part_key.rs"]
mod plant_raw_part_key;
#[cfg(feature = "plant-raw-pin-node")]
#[path = "../plant/raw_pin_node.rs"]
mod plant_raw_pin_node;
#[cfg(feature = "plant-raw-pin-node-and-keep")]
#[path = "../plant/raw_pin_node_and_keep.rs"]
mod plant_raw_pin_node_and_keep;
#[cfg(feature = "plant-raw-py-eval")]
#[path = "../plant/raw_py_eval.rs"]
mod plant_raw_py_eval;
#[cfg(feature = "plant-raw-py-run")]
#[path = "../plant/raw_py_run.rs"]
mod plant_raw_py_run;
#[cfg(feature = "plant-raw-pyclass-erased")]
#[path = "../plant/raw_pyclass_erased.rs"]
mod plant_raw_pyclass_erased;
#[cfg(feature = "plant-raw-pyclass-into-pyobject")]
#[path = "../plant/raw_pyclass_into_pyobject.rs"]
mod plant_raw_pyclass_into_pyobject;
#[cfg(feature = "plant-raw-pyclass-register")]
#[path = "../plant/raw_pyclass_register.rs"]
mod plant_raw_pyclass_register;
#[cfg(feature = "plant-raw-pyclass-return")]
#[path = "../plant/raw_pyclass_return.rs"]
mod plant_raw_pyclass_return;
#[cfg(feature = "plant-raw-pyclass-return-nested")]
#[path = "../plant/raw_pyclass_return_nested.rs"]
mod plant_raw_pyclass_return_nested;
#[cfg(feature = "plant-raw-pyfunction-register")]
#[path = "../plant/raw_pyfunction_register.rs"]
mod plant_raw_pyfunction_register;
#[cfg(feature = "plant-raw-recursion-unit")]
#[path = "../plant/raw_recursion_unit.rs"]
mod plant_raw_recursion_unit;
#[cfg(feature = "plant-returned-part-id")]
#[path = "../plant/returned_part_id.rs"]
mod plant_returned_part_id;
#[cfg(feature = "plant-scope-in-body")]
#[path = "../plant/scope_in_body.rs"]
mod plant_scope_in_body;
#[cfg(feature = "plant-second-pymethods")]
#[path = "../plant/second_pymethods.rs"]
mod plant_second_pymethods;
#[cfg(feature = "plant-stored-owner")]
#[path = "../plant/stored_owner.rs"]
mod plant_stored_owner;
#[cfg(feature = "plant-stored-part-id")]
#[path = "../plant/stored_part_id.rs"]
mod plant_stored_part_id;
#[cfg(feature = "plant-unregistered-export")]
#[path = "../plant/unregistered_export.rs"]
mod plant_unregistered_export;
pub mod presentation;
mod reclaim;
pub mod registry;
mod rel_gap;
pub mod serialized;
pub mod shapes;
pub mod shapetree;
pub mod shared;
pub mod slide;
pub mod slide_parts;
pub mod streams;
pub mod table;
mod tc_range;
#[cfg(feature = "test-hooks")]
mod test_hooks;
pub mod text;
pub mod text_fonts;
pub mod text_layout;
pub mod values;
pub mod zipmode;

#[cfg(feature = "test-hooks")]
#[global_allocator]
static ALLOCATOR: pkg_hooks::Counting = pkg_hooks::Counting;

#[cfg(feature = "plant-detached-stream-owners")]
#[path = "../plant/detached_stream_owners.rs"]
mod detached_stream_owners;

pub(crate) fn missing(class: &str, name: &str) -> pyo3::PyErr {
    pyo3::exceptions::PyAttributeError::new_err(format!(
        "'{class}' object has no attribute '{name}'"
    ))
}

/// `KeyError(key)` with the key itself as its argument, whatever the key is.
pub(crate) fn key_error(key: &pyo3::Bound<'_, pyo3::PyAny>) -> pyo3::PyErr {
    pyo3::exceptions::PyKeyError::new_err((key.clone().unbind(),))
}

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    rusty_pptx_core::xml::name::try_ensure_fork_safe().map_err(|error| {
        pyo3::exceptions::PyRuntimeError::new_err(format!(
            "cannot register the XML name table fork handlers: {error}"
        ))
    })?;
    handle::watch_forks().map_err(|error| {
        pyo3::exceptions::PyRuntimeError::new_err(format!(
            "cannot register the package lock fork handler: {error}"
        ))
    })?;
    reclaim::watch_forks().map_err(|error| {
        pyo3::exceptions::PyRuntimeError::new_err(format!(
            "cannot register the package reclamation fork handler: {error}"
        ))
    })?;
    kit::constant(m, "__version__", env!("CARGO_PKG_VERSION"))?;
    let minor: u8 = m.py().version_info().minor;
    rusty_pptx_core::py::set_python_minor(minor);
    rusty_pptx_core::opc::pyformat::set_py315_errors(minor >= 15);
    rusty_pptx_core::opc::pyformat::set_float_precision_cap(convert::float_precision_is_capped(
        m.py(),
    ));
    let sys = convert::interpreter_sys(m.py())?;
    kit::recursion::bind_getframe(m.py(), &sys)?;
    kit::constant(m, "__source_hash__", env!("RUSTY_PPTX_SOURCE_HASH"))?;
    kit::constant(m, "__test_hooks__", cfg!(feature = "test-hooks"))?;
    kit::constant(m, "__build_profile__", env!("RUSTY_PPTX_PROFILE"))?;
    kit::constant(m, "__build_opt_level__", env!("RUSTY_PPTX_OPT_LEVEL"))?;
    kit::constant(
        m,
        "__debug_assertions__",
        env!("RUSTY_PPTX_DEBUG_ASSERTIONS") == "true",
    )?;
    kit::recursion::calibrate(m.py());
    kit::register_function(m, kit::recursion::_recursion_counter_offset_kit)?;
    kit::register_function(m, kit::docs::_apply_docstrings_kit)?;
    kit::source::init_starred_call(m.py())?;
    zipmode::detect(m.py())?;
    convert::capture_limit_getter(m.py(), &sys)?;
    element::register(m)?;
    errlog::register(m)?;
    fast::register(m)?;
    fast_write::register(m)?;
    element_iter::register(m)?;
    parts::register(m)?;
    shared::register(m)?;
    presentation::register(m)?;
    slide::register(m)?;
    shapes::register(m)?;
    connector::register(m)?;
    action::register(m)?;
    picture::register(m)?;
    movie::register(m)?;
    ole::register(m)?;
    placeholder::register(m)?;
    autoshape::register(m)?;
    dml::register(m)?;
    shapetree::register(m)?;
    slide_parts::register(m)?;
    notes::register(m)?;
    oxml_slide::register(m)?;
    oxml_coreprops::register(m)?;
    oxml_shapes::register(m)?;
    oxml_paths::register(m)?;
    freeform::register(m)?;
    oxml_text::register(m)?;
    oxml_table::register(m)?;
    tc_range::register(m)?;
    table::register(m)?;
    text::register(m)?;
    text_fonts::register(m)?;
    text_layout::register(m)?;
    coreprops::register(m)?;
    image::register(m)?;
    media::register(m)?;
    chart_data::register(m)?;
    chart_xlsx::register(m)?;
    chart_axis::register(m)?;
    chart_category::register(m)?;
    chart_chart::register(m)?;
    chart_datalabel::register(m)?;
    chart_legend::register(m)?;
    chart_marker::register(m)?;
    chart_part::register(m)?;
    chart_plot::register(m)?;
    chart_point::register(m)?;
    chart_rewriter::register(m)?;
    chart_series_writers::register(m)?;
    chart_series::register(m)?;
    chart_title::register(m)?;
    chart_xmlwriter::register(m)?;
    oxml_chart_chart::register(m)?;
    oxml_chart_datalabel::register(m)?;
    oxml_chart_series::register(m)?;
    oxml_chart_title::register(m)?;
    chtfmt::register(m)?;
    embedded_part::register(m)?;
    serialized::register(m)?;
    #[cfg(feature = "test-hooks")]
    register_test_hooks(m)?;
    #[cfg(feature = "plant-unregistered-export")]
    plant_unregistered_export::expose(m)?;
    #[cfg(feature = "plant-control-paths")]
    plant_control_paths::expose(m)?;
    #[cfg(feature = "plant-raw-pyclass-return")]
    plant_raw_pyclass_return::expose(m)?;
    #[cfg(feature = "plant-raw-pyclass-return-nested")]
    plant_raw_pyclass_return_nested::expose(m)?;
    #[cfg(feature = "plant-raw-pyclass-erased")]
    plant_raw_pyclass_erased::expose(m)?;
    #[cfg(feature = "plant-raw-pyclass-into-pyobject")]
    plant_raw_pyclass_into_pyobject::expose(m)?;
    Ok(())
}

#[cfg(feature = "test-hooks")]
fn register_test_hooks(m: &Bound<'_, PyModule>) -> PyResult<()> {
    test_hooks::register(m)?;
    kit::register_function(m, handle::_t30b_hold_unmarked_kit)?;
    kit::register_function(m, handle::_t30b_unmarked_active_kit)?;
    kit::register_function(m, handle::_t30b_reclaim_status_kit)?;
    opc_hooks::register(m)?;
    pkg_hooks::register(m)?;
    kit_hooks::register(m)?;
    kit::register_function(m, rel_gap::_rels_gap_for_test_kit)?;
    kit::register_function(m, fast::hooks::_fast_restore_defaulting_for_test_kit)?;
    kit::register_function(m, errors::hooks::_raise_for_test_kit)?;
    kit::register_function(m, errors::hooks::_error_variants_for_test_kit)?;
    kit::register_function(m, errors::hooks::_panic_for_test_kit)?;
    kit::register_function(m, convert::hooks::_str_text_for_test_kit)?;
    kit::register_function(m, convert::hooks::_read_for_test_kit)?;
    kit::register_function(m, values::hooks::_length_for_test_kit)?;
    kit::register_function(m, values::hooks::_rgb_for_test_kit)?;
    kit::register_function(m, values::hooks::_pack_uri_for_test_kit)?;
    kit::register_function(m, values::hooks::_enum_tables_for_test_kit)?;
    kit::register_function(m, values::hooks::_enum_member_for_test_kit)?;
    kit::register_function(m, values::hooks::_enum_from_py_for_test_kit)?;
    kit::register_function(m, values::hooks::_enum_from_xml_for_test_kit)?;
    Ok(())
}
