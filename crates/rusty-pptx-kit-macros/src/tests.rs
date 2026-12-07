use serde_json::json;

use crate::ledger::{self, Param};
use crate::mixin;
use crate::pymethods;
use crate::ret;
use crate::sig::{self, Recv, default_text};

#[test]
fn gc_slot_markers_include_the_expansion_module_and_slot() {
    use quote::quote;

    let tokens = pymethods::expand(quote!(gc), quote!(impl Example {}))
        .unwrap()
        .to_string();
    for slot in ["::__traverse__", "::__clear__"] {
        let marker = quote!(::std::hint::black_box(::std::concat!(
            ::std::module_path!(), "::", ::std::stringify!(Example), #slot
        )));
        assert!(
            tokens.contains(&marker.to_string()),
            "missing {slot} marker"
        );
    }
}

#[test]
fn pymethods_rejects_repeated_or_conflicting_options() {
    use quote::quote;

    let cases = [
        (
            quote!("pptx.opc.package.Part", "pptx.opc.package.XmlPart"),
            "expected one class id",
        ),
        (quote!(gc, gc), "duplicate `gc` option"),
        (
            quote!(iterator, iterator),
            "choose one of `iterator` or `generator`",
        ),
        (
            quote!(generator, generator),
            "choose one of `iterator` or `generator`",
        ),
        (
            quote!(iterator, generator),
            "choose one of `iterator` or `generator`",
        ),
        (
            quote!(generator, iterator),
            "choose one of `iterator` or `generator`",
        ),
    ];
    let actual: Vec<_> = cases
        .iter()
        .map(|(options, _)| {
            pymethods::expand(options.clone(), quote!(impl Example {}))
                .err()
                .map(|err| err.to_string())
        })
        .collect();
    let expected: Vec<_> = cases
        .iter()
        .map(|(_, error)| Some(error.to_string()))
        .collect();
    assert_eq!(actual, expected);
}

fn leaves_of(output: &str, self_ty: Option<&str>) -> Vec<String> {
    let ty: syn::Type = syn::parse_str(output).unwrap();
    let own: Option<syn::Type> = self_ty.map(|s| syn::parse_str(s).unwrap());
    let mut out = Vec::new();
    ret::leaf_types(&ty, own.as_ref(), &mut out);
    out.iter()
        .map(|t| quote::quote!(#t).to_string().replace(' ', ""))
        .collect()
}

fn param(name: &str, kind: &str, default: Option<serde_json::Value>) -> Param {
    Param {
        name: name.to_owned(),
        kind: kind.to_owned(),
        default,
        annotation: None,
    }
}

fn plain(name: &str) -> Param {
    param(name, "POSITIONAL_OR_KEYWORD", None)
}

#[test]
fn a_method_signature_marks_the_receiver_and_keeps_defaults() {
    let params = [
        plain("self"),
        plain("a"),
        param("b", "POSITIONAL_OR_KEYWORD", Some(json!(null))),
        param("c", "POSITIONAL_OR_KEYWORD", Some(json!(false))),
    ];
    assert_eq!(
        sig::text_signature(&params, Recv::Instance).unwrap(),
        "($self, a, b=None, c=False)"
    );
}

#[test]
fn a_classmethod_marks_cls_and_a_static_keeps_every_parameter() {
    let params = [plain("cls"), plain("blob")];
    assert_eq!(
        sig::text_signature(&params, Recv::Class).unwrap(),
        "($cls, blob)"
    );
    assert_eq!(
        sig::text_signature(&params, Recv::Static).unwrap(),
        "(cls, blob)"
    );
}

#[test]
fn a_constructor_drops_self_and_marks_nothing() {
    let params = [plain("self"), plain("package")];
    assert_eq!(
        sig::text_signature(&params, Recv::Constructor).unwrap(),
        "(package)"
    );
    assert_eq!(
        sig::text_signature(&[plain("package")], Recv::Constructor).unwrap(),
        "(package)"
    );
}

#[test]
fn positional_only_keyword_only_and_variadic_parameters_get_their_markers() {
    let params = [
        param("a", "POSITIONAL_ONLY", None),
        plain("b"),
        param("c", "KEYWORD_ONLY", Some(json!(1))),
        param("d", "KEYWORD_ONLY", None),
    ];
    assert_eq!(
        sig::text_signature(&params, Recv::Static).unwrap(),
        "(a, /, b, *, c=1, d)"
    );
    let variadic = [
        param("args", "VAR_POSITIONAL", None),
        param("kw", "KEYWORD_ONLY", None),
        param("kwargs", "VAR_KEYWORD", None),
    ];
    assert_eq!(
        sig::text_signature(&variadic, Recv::Static).unwrap(),
        "(*args, kw, **kwargs)"
    );
}

// Probe, CPython 3.13.11: repr('General') == "'General'", repr("it's") == '"it\'s"',
// repr('a\\b\nc') == "'a\\\\b\\nc'", repr(()) == '()', repr((1,)) == '(1,)',
// repr((1, 'x', None)) == "(1, 'x', None)", repr(-3) == '-3'.
#[test]
fn defaults_are_python_literals() {
    let cases = [
        (json!(null), "None"),
        (json!(true), "True"),
        (json!(-3), "-3"),
        (json!("General"), "'General'"),
        (json!("it's"), "\"it's\""),
        (json!("a\\b\nc"), "'a\\\\b\\nc'"),
        (json!({"float": "1.0"}), "1.0"),
        (json!({"tuple": []}), "()"),
        (json!({"tuple": [1]}), "(1,)"),
        (json!({"tuple": [1, "x", null]}), "(1, 'x', None)"),
    ];
    for (value, text) in cases {
        assert_eq!(default_text(&value).unwrap(), text, "{value}");
    }
}

#[test]
fn a_default_a_text_signature_cannot_hold_is_an_error() {
    for value in [
        json!({"int": 0, "type": "pptx.util.Emu"}),
        json!({"repr": "<object object>"}),
        json!({"enum": "pptx.enum.X", "member": "A"}),
    ] {
        assert!(default_text(&value).is_err(), "{value}");
    }
}

#[test]
fn a_parameter_spec_carries_kind_and_default() {
    let params = [
        plain("self"),
        param("a", "POSITIONAL_OR_KEYWORD", Some(json!("x"))),
        param("rest", "VAR_POSITIONAL", None),
    ];
    let specs = sig::param_specs(&params, Recv::Instance).unwrap();
    let text: Vec<String> = specs.iter().map(ToString::to_string).collect();
    assert_eq!(text.len(), 2);
    assert!(text[0].contains("name : \"a\"") && text[0].contains("Str (\"x\")"));
    assert!(text[1].contains("kind : 2u8") && text[1].contains("Required"));
}

#[test]
fn the_ledger_has_the_rows_the_binding_relies_on() {
    let ledger = ledger::get().expect("contracts/public.json and private-signatures.json load");
    let init = &ledger.rows["pptx.opc.package.Part.__init__"];
    assert_eq!(init.kind, "method");
    let names: Vec<&str> = init
        .params
        .as_ref()
        .unwrap()
        .iter()
        .map(|p| p.name.as_str())
        .collect();
    assert_eq!(
        names,
        ["self", "partname", "content_type", "package", "blob"]
    );
    assert_eq!(
        ledger.rows["pptx.opc.package.XmlPart.blob"].kind,
        "property-ro"
    );
    assert_eq!(
        ledger.rows["pptx.opc.package.Part.blob"].kind,
        "property-rw"
    );
    assert!(
        ledger
            .rows
            .contains_key("pptx.package._ImageParts.__init__")
    );
    assert!(ledger.rows.contains_key("PIL.TiffImagePlugin.IFDRational"));
}

#[test]
fn every_callable_row_renders_unless_a_default_is_out_of_reach() {
    let ledger = ledger::get().unwrap();
    let mut rendered = 0;
    for (id, row) in &ledger.rows {
        let recv = match row.kind.as_str() {
            "method" => Recv::Instance,
            "classmethod" => Recv::Class,
            "staticmethod" | "function" => Recv::Static,
            "class" => Recv::Constructor,
            _ => continue,
        };
        let Some(params) = &row.params else { continue };
        match sig::text_signature(params, recv) {
            Ok(text) => {
                assert!(text.starts_with('(') && text.ends_with(')'), "{id}: {text}");
                rendered += 1;
            }
            Err(error) => assert!(
                error.contains("cannot express") || error.contains("kit::mixin"),
                "{id} failed for another reason: {error}"
            ),
        }
    }
    assert!(rendered > 500, "only {rendered} rows rendered");
}

#[test]
fn a_class_with_fields_is_frozen_or_refused() {
    use quote::quote;
    let held = quote!(
        struct X {
            held: Py<PyAny>,
        }
    );
    let refused = crate::gc::pyclass(quote!(name = "X"), held.clone());
    assert!(refused.is_err_and(|e| e.to_string().contains("frozen")));
    assert!(crate::gc::pyclass(quote!(name = "X", frozen), held).is_ok());
    let unit = quote!(
        struct Y;
    );
    assert!(crate::gc::pyclass(quote!(name = "Y"), unit).is_ok());
}

#[test]
fn no_refs_is_derived_for_a_type_without_generics_only() {
    use quote::quote;
    let ok: syn::DeriveInput = syn::parse2(quote!(
        struct A {
            n: u8,
        }
    ))
    .unwrap();
    assert!(crate::gc::derive_no_refs(ok).is_ok());
    let generic: syn::DeriveInput = syn::parse2(quote!(
        struct B<T> {
            n: T,
        }
    ))
    .unwrap();
    assert!(crate::gc::derive_no_refs(generic).is_err());
}

#[test]
fn a_return_type_is_probed_at_every_class_position() {
    assert_eq!(
        leaves_of("PyResult<Vec<(Py<Raw>, Option<Bound<'py, Other>>)>>", None),
        ["Raw", "Other"]
    );
    assert_eq!(leaves_of("&str", None), ["str"]);
    assert_eq!(leaves_of("[Raw; 2]", None), ["Raw"]);
}

#[test]
fn self_in_a_return_type_is_the_impl_type() {
    assert_eq!(
        leaves_of("PyResult<PyRef<'_, Self>>", Some("Holder")),
        ["Holder"]
    );
    assert!(leaves_of("Self", None).is_empty());
}

#[test]
fn an_impl_trait_or_a_qualified_path_is_not_probed() {
    assert!(leaves_of("impl IntoPyObject", None).is_empty());
    assert!(leaves_of("<T as Tr>::Out", None).is_empty());
}

#[test]
fn an_inherited_member_takes_the_row_of_its_defining_class() {
    let ledger = ledger::get().unwrap();
    assert!(!ledger.rows.contains_key("pptx.slide.NotesSlide.__init__"));
    assert_eq!(
        ledger
            .member_id("pptx.slide.NotesSlide", "__init__")
            .as_deref(),
        Some("pptx.shared.PartElementProxy.__init__")
    );
    let row = ledger.member("pptx.slide.NotesSlide", "__init__").unwrap();
    let names: Vec<&str> = row
        .params
        .as_ref()
        .unwrap()
        .iter()
        .map(|p| p.name.as_str())
        .collect();
    assert_eq!(names, ["self", "element", "part"]);
    assert!(ledger.by_dotted("pptx.slide.NotesSlide.__init__").is_some());
}

#[test]
fn a_member_on_the_class_itself_wins_over_one_it_inherits() {
    let ledger = ledger::get().unwrap();
    assert_eq!(
        ledger
            .member_id("pptx.shapes.placeholder._InheritsDimensions", "left")
            .as_deref(),
        Some("pptx.shapes.placeholder._InheritsDimensions.left")
    );
}

#[test]
fn a_member_no_mro_class_defines_is_skipped_as_before() {
    let ledger = ledger::get().unwrap();
    assert!(
        ledger
            .member("pptx.slide.NotesSlide", "no_such_member")
            .is_none()
    );
    assert!(ledger.member("pptx.nothing.Class", "x").is_none());
    assert!(ledger.by_dotted("pptx.nothing.Class.x").is_none());
}

#[test]
fn a_bound_classmethod_row_still_starts_with_cls() {
    let text = sig::text_signature(&[plain("package")], Recv::Class).unwrap();
    assert_eq!(text, "($cls, package)");
}

fn expand_mixin(attr: &str, item: &str) -> Result<String, String> {
    let attr: proc_macro2::TokenStream = attr.parse().unwrap();
    let item: proc_macro2::TokenStream = item.parse().unwrap();
    mixin::expand(attr, item)
        .map(|t| t.to_string())
        .map_err(|e| e.to_string())
}

const MIXIN_ID: &str = "\"pptx.shapes.placeholder._InheritsDimensions\"";

#[test]
fn mixin_reads_the_rows_of_its_class() {
    let out = expand_mixin(
        MIXIN_ID,
        "impl Dims { #[getter] fn height(slf: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } \
         #[setter] fn set_height(slf: &Bound<'_, PyAny>, v: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } \
         #[getter] fn shape_type(slf: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } \
         fn _effective_value(slf: &Bound<'_, PyAny>, a: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap();
    assert!(out.contains("PropertyRw"), "{out}");
    assert!(out.contains("PropertyRo"), "{out}");
    assert!(out.contains("MemberKind :: Method"), "{out}");
    assert!(out.contains("name : \"_effective_value\""), "{out}");
    assert!(out.contains("name : \"_InheritsDimensions\""), "{out}");
    assert!(
        out.contains("module : \"pptx.shapes.placeholder\""),
        "{out}"
    );
}

#[test]
fn mixin_rejects_a_self_receiver() {
    let err = expand_mixin(
        MIXIN_ID,
        "impl Dims { fn _effective_value(&self, a: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap_err();
    assert!(err.contains("not a `self` receiver"), "{err}");
}

#[test]
fn mixin_rejects_a_member_without_a_row() {
    let err = expand_mixin(
        MIXIN_ID,
        "impl Dims { fn invented(slf: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap_err();
    assert!(err.contains("has no ledger row"), "{err}");
    let err = expand_mixin(
        "\"pptx.nothing.Here\"",
        "impl Dims { fn invented(slf: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap_err();
    assert!(err.contains("no ledger row for"), "{err}");
}

#[test]
fn mixin_rejects_a_setter_on_a_read_only_row() {
    let err = expand_mixin(
        MIXIN_ID,
        "impl Dims { #[getter] fn shape_type(slf: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } \
         #[setter] fn set_shape_type(slf: &Bound<'_, PyAny>, v: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap_err();
    assert!(
        err.contains("property-ro in the ledger but has a #[setter]"),
        "{err}"
    );
}

#[test]
fn mixin_rejects_a_property_that_lacks_its_setter_and_a_wrong_arity() {
    let err = expand_mixin(
        MIXIN_ID,
        "impl Dims { #[getter] fn height(slf: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap_err();
    assert!(
        err.contains("property-rw in the ledger but has no #[setter]"),
        "{err}"
    );
    let err = expand_mixin(
        MIXIN_ID,
        "impl Dims { fn _effective_value(slf: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap_err();
    assert!(err.contains("takes 2 parameter(s)"), "{err}");
}

fn emu_default() -> Param {
    param(
        "origin_x",
        "POSITIONAL_OR_KEYWORD",
        Some(json!({"int": 0, "type": "pptx.util.Emu"})),
    )
}

#[test]
fn a_typed_default_becomes_a_spec() {
    let params = [plain("self"), emu_default()];
    let specs = sig::param_specs(&params, Recv::Static).unwrap();
    let text = specs[1].to_string().replace(' ', "");
    assert!(
        text.contains("DefaultSpec::Typed{module:\"pptx.util\",name:\"Emu\",int:0i64}"),
        "{text}"
    );
}

#[test]
fn a_typed_default_on_a_pyclass_method_is_refused_with_the_mixin_hint() {
    let params = [plain("self"), emu_default()];
    let err = sig::text_signature(&params, Recv::Instance).unwrap_err();
    assert!(err.contains("make the class a kit::mixin"), "{err}");
    let big = param(
        "x",
        "POSITIONAL_OR_KEYWORD",
        Some(json!({"int": 1e30, "type": "pptx.util.Emu"})),
    );
    assert!(sig::param_specs(&[plain("self"), big], Recv::Static).is_err());
}

#[test]
fn mixin_private_classmethod_restores_cls() {
    let out = expand_mixin(
        "\"pptx.parts.coreprops.CorePropertiesPart\"",
        "impl Notes { #[classmethod] fn _new(cls: &Bound<'_, PyAny>, package: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap();
    assert!(out.contains("name : \"cls\""), "{out}");
    assert!(out.contains("name : \"package\""), "{out}");
    let err = expand_mixin(
        "\"pptx.parts.coreprops.CorePropertiesPart\"",
        "impl Notes { #[classmethod] fn _new(package: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap_err();
    assert!(err.contains("takes 2 parameter(s)"), "{err}");
}

#[test]
fn a_ledger_annotation_reaches_the_spec() {
    let params = [
        plain("self"),
        Param {
            name: "idx".to_owned(),
            kind: "POSITIONAL_OR_KEYWORD".to_owned(),
            default: None,
            annotation: Some("int".to_owned()),
        },
    ];
    let specs = sig::param_specs(&params, Recv::Static).unwrap();
    let text = specs[1].to_string().replace(' ', "");
    assert!(
        text.contains("annotation:::std::option::Option::Some(\"int\")"),
        "{text}"
    );
}

#[test]
fn a_mixin_can_be_installed_onto_an_existing_class() {
    let out = expand_mixin(
        "\"pptx.shapes.shapetree.SlidePlaceholders\", onto = Existing",
        "impl Fns { fn __getitem__(slf: &Bound<'_, PyAny>, idx: &Bound<'_, PyAny>) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap();
    assert!(out.contains("Install for Fns"), "{out}");
    assert!(!out.contains("Sealed"), "{out}");
    assert!(!out.contains("mixin :: Base"), "{out}");
}

fn expand_pymethods(attr: &str, item: &str) -> Result<String, String> {
    let attr: proc_macro2::TokenStream = attr.parse().unwrap();
    let item: proc_macro2::TokenStream = item.parse().unwrap();
    pymethods::expand(attr, item)
        .map(|t| t.to_string())
        .map_err(|e| e.to_string())
}

const PICTURE_ID: &str = "\"pptx.shapes.picture._BasePicture\"";

const GUARDED_PICTURE: &str = "impl Pic { \
    #[getter] fn crop_left(&self) -> PyResult<f64> { let _reentry = crate::kit::recursion::Reentry::enter_attached()?; Ok(0.0) } \
    #[setter] fn set_crop_left(&self, v: f64) -> PyResult<()> { let _reentry = crate::kit::recursion::Reentry::enter_attached()?; Ok(()) } \
    fn get_or_add_ln(&self) -> PyResult<()> { let _reentry = crate::kit::recursion::Reentry::enter_attached()?; Ok(()) } }";

// Probe: `inspect.signature(_BasePicture.crop_left.fget)` is `(self) -> 'float'` and the setter's is
// `(self, value: 'float')` on python-pptx 1.0.2 (src/pptx/shapes/picture.py:40).
#[test]
fn a_native_property_takes_the_python_functions_of_its_row() {
    let out = expand_pymethods(PICTURE_ID, GUARDED_PICTURE).unwrap();
    let text = out.replace(' ', "");
    assert!(text.contains("module:\"pptx.shapes.picture\""), "{out}");
    assert!(
        text.contains("qualname:\"_BasePicture.crop_left\""),
        "{out}"
    );
    assert!(
        text.contains("get_ret:::std::option::Option::Some(\"float\")"),
        "{out}"
    );
    assert!(text.contains("name:\"value\""), "{out}");
    assert!(
        text.contains("qualname:\"_BasePicture.get_or_add_ln\""),
        "{out}"
    );
}

#[test]
fn the_native_body_of_a_property_takes_the_forwarded_guard() {
    let out = expand_pymethods(PICTURE_ID, GUARDED_PICTURE).unwrap();
    let text = out.replace(' ', "");
    assert_eq!(text.matches("enter_forwarded_attached").count(), 2, "{out}");
    assert_eq!(
        text.matches("Reentry::enter_attached()").count(),
        1,
        "{out}"
    );
}

#[test]
fn a_native_property_without_a_direct_guard_is_refused() {
    let err = expand_pymethods(
        PICTURE_ID,
        "impl Pic { #[getter] fn crop_left(&self) -> PyResult<f64> { Ok(0.0) } \
         #[setter] fn set_crop_left(&self, v: f64) -> PyResult<()> { Ok(()) } }",
    )
    .unwrap_err();
    assert!(err.contains("forwarded guard"), "{err}");
}

fn expand_bind(id: &str) -> String {
    let input: proc_macro2::TokenStream = format!("\"{id}\", args, kwargs").parse().unwrap();
    crate::args::expand(input).unwrap().to_string()
}

#[test]
fn a_private_classmethod_row_without_cls_still_binds_as_a_classmethod() {
    let out = expand_bind("pptx.parts.slide.NotesMasterPart._new_theme_part");
    assert!(out.contains("bind_class"), "{out}");
    assert!(out.contains("\"package\""), "{out}");
}

#[test]
fn a_classmethod_row_with_defaults_binds_with_cls_as_its_lead() {
    let out = expand_bind("pptx.oxml.table.CT_Table.new_tbl");
    assert!(out.contains("bind_class_with_defaults"), "{out}");
    assert!(!out.contains("\"cls\""), "{out}");
    assert!(out.contains("\"tableStyleId\""), "{out}");
}

#[test]
fn a_classmethod_row_with_cls_still_drops_it_from_the_names() {
    let out = expand_bind("pptx.dml.color.ColorFormat.from_colorchoice_parent");
    assert!(out.contains("bind_class"), "{out}");
    assert!(!out.contains("\"cls\""), "{out}");
}

#[test]
fn an_unbound_receiver_only_classmethod_binds_its_cls_keyword() {
    let input = r#""pptx.oxml.slide.CT_Slide.new", args, kwargs, unbound"#
        .parse()
        .unwrap();
    let out = crate::args::expand(input).unwrap().to_string();
    assert!(out.contains("bind_static"), "{out}");
    assert!(out.contains("\"cls\""), "{out}");
    let invalid = r#""pptx.oxml.table.CT_Table.new_tbl", args, kwargs, unbound"#
        .parse()
        .unwrap();
    assert!(crate::args::expand(invalid).is_err());
}

#[test]
fn a_binding_comment_is_no_docstring_and_a_nullary_magic_method_keeps_its_slot() {
    let out = expand_pymethods(
        "\"pptx.slide.Slides\"",
        "impl Slides { #[doc = \" about the binding\"] fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> { Ok(0) } \
         #[doc = \" about the binding too\"] fn not_a_row(&self) {} }",
    )
    .unwrap();
    assert!(!out.contains("about the binding"), "{out}");
    assert!(!out.contains("__kit_len_Slides"), "{out}");
}
