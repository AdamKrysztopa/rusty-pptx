//! Expected values are pasted from lxml 6.1.3 / libxml2 2.14.6 probes of the same documents.

use super::{XItem, XValue};
use crate::error::Error;
use crate::xml::{Document, NsMap};

const DOC: &str = r#"<?xml version="1.0"?><!--c0--><a xmlns:p="urn:p"><b id="1"/><p:c id="2">t</p:c><!--x--><?pi d?></a><!--c1-->"#;

fn eval(expr: &str) -> Result<XValue, Error> {
    let d = Document::parse(DOC.as_bytes()).unwrap();
    let ns = NsMap::from_pairs([(Some("p"), "urn:p")]);
    d.xpath(d.root(), expr, &ns)
}

fn s(expr: &str) -> String {
    match eval(expr).unwrap() {
        XValue::Str(s) => s,
        other => panic!("{expr}: {other:?}"),
    }
}

fn n(expr: &str) -> f64 {
    match eval(expr).unwrap() {
        XValue::Num(v) => v,
        other => panic!("{expr}: {other:?}"),
    }
}

fn b(expr: &str) -> bool {
    match eval(expr).unwrap() {
        XValue::Bool(v) => v,
        other => panic!("{expr}: {other:?}"),
    }
}

fn len(expr: &str) -> usize {
    match eval(expr).unwrap() {
        XValue::Items(v) => v.len(),
        other => panic!("{expr}: {other:?}"),
    }
}

fn err(expr: &str) -> String {
    match eval(expr) {
        Err(Error::XPathEval(m)) => m,
        other => panic!("{expr}: {other:?}"),
    }
}

#[test]
fn number_to_string_like_libxml2() {
    assert_eq!(s("string(1 div 3)"), "0.333333333333333");
    assert_eq!(s("string(123456789012)"), "1.23456789012e+11");
    assert_eq!(s("string(0.000001)"), "1e-06");
    assert_eq!(s("string(1e20)"), "1e+20");
    assert_eq!(s("string(-0)"), "0");
    assert_eq!(s("string(12345678901234567890)"), "1.23456789012346e+19");
    assert_eq!(s("string(3.0000000000000004)"), "3");
    assert_eq!(s("string(0.1+0.2)"), "0.3");
    assert_eq!(s("string(round(-0.4))"), "0");
}

#[test]
fn string_to_number_like_libxml2() {
    assert_eq!(n("number('  12 ')"), 12.0);
    assert_eq!(n("number('1e3')"), 1000.0);
    assert_eq!(n("number('-.5')"), -0.5);
    assert!(n("number('.')").is_nan());
    assert!(n("number('+1')").is_nan());
}

#[test]
fn core_functions() {
    assert_eq!(s("translate('abc','ab','A')"), "Ac");
    assert_eq!(s("substring('12345',1.5,2.6)"), "234");
    assert_eq!(s("substring('12345',0,3)"), "12");
    assert_eq!(s("substring('12345', 0 div 0, 3)"), "");
    assert_eq!(s("substring('12345',-42, 1 div 0)"), "12345");
    assert_eq!(n("round(2.5)"), 3.0);
    assert_eq!(n("round(-2.5)"), -2.0);
    assert!(n("round(-0.4)").is_sign_negative());
    assert_eq!(n("floor(-1.5)"), -2.0);
    assert_eq!(n("sum(//@id)"), 3.0);
    assert_eq!(s("concat('a','b',1)"), "ab1");
    assert_eq!(s("normalize-space('  a  b \n c ')"), "a b c");
    assert_eq!(s("name(//p:c)"), "p:c");
    assert_eq!(s("local-name(//p:c)"), "c");
    assert_eq!(s("namespace-uri(//p:c)"), "urn:p");
    assert_eq!(s("name(//processing-instruction())"), "pi");
    assert_eq!(s("name(/)"), "");
    assert_eq!(s("string(/)"), "t");
    assert_eq!(s("string("), "t");
}

#[test]
fn comparisons() {
    assert!(b("//p:c/@id = 2"));
    assert!(!b("'a' < 'b'"));
    assert!(b("'2' < '3'"));
    assert!(b("1 = 1 = 1"));
    assert!(!b("'x' = //nothing"));
    assert!(!b("//nothing != 'x'"));
    assert!(!b("0 div 0 = 0 div 0"));
    assert!(b("0 div 0 != 0 div 0"));
    assert!(!b("//b/@id = //p:c/@id"));
    assert!(b("//b/@id != //p:c/@id"));
    assert!(b("//b >= true()"));
    assert!(b("1 = '1.0'"));
}

#[test]
fn axes_and_document_node() {
    assert_eq!(len("/"), 0);
    assert_eq!(len("/.."), 0);
    assert_eq!(len("/node()"), 3);
    assert_eq!(len("/comment()"), 2);
    assert_eq!(len("preceding::node()"), 1);
    assert_eq!(len("//p:c/preceding::node()"), 2);
    assert_eq!(len("//p:c/following::node()"), 3);
    assert_eq!(len("/descendant::node()"), 8);
    assert_eq!(len("(//node())[position() > 2]"), 6);
    assert_eq!(len("ancestor-or-self::node()"), 1);
}

#[test]
fn attribute_and_text_results_are_smart_strings() {
    let d = Document::parse(DOC.as_bytes()).unwrap();
    let ns = NsMap::from_pairs([(Some("p"), "urn:p")]);
    let XValue::Items(items) = d.xpath(d.root(), "//p:c/@id | //p:c/text()", &ns).unwrap() else {
        panic!()
    };
    let c = d.children(d.root()).unwrap().nth(1).unwrap();
    match &items[..] {
        [
            XItem::Str {
                value: a,
                origin: oa,
                is_attr: true,
                is_tail: false,
                attr_name: Some(q),
            },
            XItem::Str {
                value: t,
                origin: ot,
                is_attr: false,
                is_tail: false,
                attr_name: None,
            },
        ] => {
            assert_eq!((a.as_str(), t.as_str()), ("2", "t"));
            assert_eq!((*oa, *ot), (Some(c), Some(c)));
            assert_eq!(q.clark(), "id");
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn errors_carry_libxml2_messages_and_stay_lazy() {
    assert_eq!(err("$x"), "Undefined variable");
    assert_eq!(err("foo()"), "Unregistered function");
    assert_eq!(err("q:c"), "Undefined namespace prefix");
    assert_eq!(err("///"), "Invalid expression");
    assert_eq!(err("\"abc"), "Unfinished literal");
    assert_eq!(err("b[1"), "Invalid predicate");
    assert_eq!(err("concat('a')"), "Invalid number of arguments");
    assert_eq!(err("count(1)"), "Invalid type");
    assert_eq!(err("last()"), "Invalid context size");
    assert_eq!(err("position()"), "Invalid context position");
    assert_eq!(err("processing-instruction(pi)"), "Start of literal");
    assert!(!b("false() and q:x"));
    assert_eq!(len("//nothing[q:x]"), 0);
    assert_eq!(err("//c | //b[q:x]"), "Undefined namespace prefix");
}

#[test]
fn entity_references_are_invisible_but_expand() {
    let xml =
        r#"<!DOCTYPE a [<!ENTITY e "xyz"><!ENTITY f "q&e;r">]><a x="1&e;2">1&e;2<b/>&f;t</a>"#;
    let d = Document::parse(xml.as_bytes()).unwrap();
    let ns = NsMap::new();
    let get = |e: &str| d.xpath(d.root(), e, &ns).unwrap();
    assert_eq!(get("string(.)"), XValue::Str("1xyz2qxyzrt".into()));
    assert_eq!(get("string(@x)"), XValue::Str("1xyz2".into()));
    assert_eq!(get("count(node())"), XValue::Num(4.0));
    assert_eq!(get("node()[2] = 'xyz'"), XValue::Bool(false));
}

/// Probe, lxml 6.1.3 / libxml2 2.14.6, on `DOC`: `root.xpath("namespace::*", namespaces={"p": "urn:p"})`
/// answers `[("xml", "http://www.w3.org/XML/1998/namespace"), ("p", "urn:p")]`.
#[test]
fn namespace_axis_lists_the_in_scope_bindings_like_lxml() {
    let XValue::Items(items) = eval("namespace::*").unwrap() else {
        panic!("namespace::* is a node set");
    };
    let bindings: Vec<_> = items
        .iter()
        .map(|item| match item {
            XItem::Namespace { prefix, uri } => (prefix.as_deref(), uri.as_str()),
            other => panic!("{other:?}"),
        })
        .collect();
    assert_eq!(
        bindings,
        [
            (Some("xml"), "http://www.w3.org/XML/1998/namespace"),
            (Some("p"), "urn:p")
        ]
    );
    assert_eq!(s("string(namespace::p)"), "urn:p");
    assert_eq!(n("count(namespace::*)"), 2.0);
}

#[test]
fn deep_programs_hit_libxml2_limits() {
    let deep = format!("{}1{}", "(".repeat(600), ")".repeat(600));
    assert_eq!(err(&deep), "Recursion limit exceeded");
    let ok = format!("{}1{}", "(".repeat(499), ")".repeat(499));
    assert_eq!(n(&ok), 1.0);
    let long = format!("1{}", "+1".repeat(5000));
    assert_eq!(err(&long), "Recursion limit exceeded");
}

/// lxml probes: macOS arm64 fuses only the fraction loop, Linux aarch64 both loops, x86_64
/// neither.
#[test]
fn digit_loops_round_like_the_platform_libxml2() {
    let frac = n("number('0.55471067243295025')");
    let int = n("354814542124720198");
    if cfg!(target_arch = "aarch64") && !cfg!(target_os = "windows") {
        assert_eq!(frac, 0.5547106724329502);
        assert_eq!(n("round(0.49999999999999994)"), 0.0);
        assert!(b("0.49999999999999994 < 0.5"));
    }
    if cfg!(target_arch = "x86_64") {
        assert_eq!(frac, 0.5547106724329504);
    }
    if cfg!(all(target_arch = "aarch64", target_os = "linux")) {
        assert_eq!(int, 3.548145421247202e17);
    } else {
        assert_eq!(int, 3.548145421247201e17);
    }
}

#[test]
fn unions_across_trees_keep_libxml2_merge_order() {
    let mut d = Document::parse(DOC.as_bytes()).unwrap();
    let b = d.children(d.root()).unwrap().next().unwrap();
    d.remove(b).unwrap();
    let ns = NsMap::new();
    let XValue::Items(items) = d.xpath(b, ". | /*", &ns).unwrap() else {
        panic!()
    };
    assert_eq!(items, vec![XItem::Node(b), XItem::Node(d.root())]);
}

/// Timing probe for per-call overhead (`cargo test --release -- --ignored --nocapture`).
#[test]
#[ignore]
fn xpath_call_overhead() {
    let xml = r#"<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:spPr><a:xfrm><a:off x="1" y="2"/></a:xfrm></p:spPr></p:sp>"#;
    let d = Document::parse(xml.as_bytes()).unwrap();
    let ns = NsMap::from_pairs(crate::xml::ns::NSMAP.iter().map(|(p, u)| (Some(*p), *u)));
    let sp_pr = d.children(d.root()).unwrap().next().unwrap();
    let t = std::time::Instant::now();
    for _ in 0..100_000 {
        let _ = d.xpath(sp_pr, "./a:xfrm/a:off/@x", &ns).unwrap();
    }
    eprintln!("100k xpath calls: {:?}", t.elapsed());
}

#[test]
fn compiled_cache_is_bounded_by_entries_and_bytes() {
    let compile = |e: &str| super::compiled(e).unwrap_or_else(|c| panic!("{e}: {c:?}"));

    for i in 0..600 {
        compile(&format!("{i} + 1"));
    }
    let (n, bytes) = super::compiled_cache_size();
    assert_eq!(
        n,
        600 - super::COMPILED_MAX,
        "cleared once at the entry limit"
    );
    assert!(bytes > 0 && bytes <= super::COMPILED_MAX_BYTES);

    let long = |i: usize| format!("{i}{}", " + 1".repeat(25_000));
    for i in 0..15 {
        compile(&long(i));
    }
    let (n, bytes) = super::compiled_cache_size();
    assert!(
        n < 15,
        "{n} entries: the byte limit never cleared the cache"
    );
    assert!(bytes <= super::COMPILED_MAX_BYTES, "{bytes} bytes");

    let before = super::compiled_cache_size();
    compile(&format!(
        "1{}",
        " + 1".repeat(super::COMPILED_MAX_BYTES / 4)
    ));
    assert_eq!(
        super::compiled_cache_size(),
        before,
        "oversize expression cached"
    );
}

#[test]
fn compiled_expression_lives_until_cache_eviction_and_last_owner() {
    super::COMPILED.with(|cache| *cache.borrow_mut() = super::Compiled::default());
    let compiled = super::compiled("//t30b001_owned_xpath_name_6e12")
        .unwrap_or_else(|c| panic!("compile: {c:?}"));
    let weak = std::rc::Rc::downgrade(&compiled);
    let reused = super::compiled("//t30b001_owned_xpath_name_6e12")
        .unwrap_or_else(|c| panic!("compile: {c:?}"));
    assert!(std::rc::Rc::ptr_eq(&compiled, &reused));
    drop(reused);
    drop(compiled);
    assert!(weak.upgrade().is_some(), "cache must own its entry");
    for i in 0..super::COMPILED_MAX {
        let expression = format!("{i} + 1");
        super::compiled(&expression).unwrap_or_else(|c| panic!("{c:?}"));
    }
    assert!(
        weak.upgrade().is_none(),
        "eviction must release an unheld entry"
    );
    let held = super::compiled("//t30b001_held_xpath_name_6e12")
        .unwrap_or_else(|c| panic!("compile: {c:?}"));
    let held_weak = std::rc::Rc::downgrade(&held);
    super::COMPILED.with(|cache| *cache.borrow_mut() = super::Compiled::default());
    assert!(
        held_weak.upgrade().is_some(),
        "a caller still owns the program"
    );
    drop(held);
    assert!(
        held_weak.upgrade().is_none(),
        "last owner must release the program"
    );
}

/// T30b-xa-16: the ordered bindings of an element are built once, not once per returned binding.
#[test]
fn namespace_axis_builds_the_binding_list_once_per_element() {
    let declarations: String = (0..300)
        .map(|i| format!(" xmlns:p{i}='urn:p{i}'"))
        .collect();
    let d = Document::parse(format!("<r{declarations}/>").as_bytes()).unwrap();
    let ns = NsMap::from_pairs([]);
    super::model::LISTS_BUILT.with(|n| n.set(0));
    let XValue::Items(items) = d.xpath(d.root(), "namespace::*", &ns).unwrap() else {
        panic!("a node set");
    };
    assert_eq!(items.len(), 301);
    let built = super::model::LISTS_BUILT.with(|n| n.get());
    assert!(built <= 2, "{built} lists for 301 bindings");
}

/// ELEMSPEED: the walk of the node links that answers `descendant::name` finds what the general
/// axis finds, in the same order, from the document and from an element, with and without a
/// namespace, and finds nothing for a name no document holds.
#[test]
fn named_descendants_match_the_general_axis() {
    let body: String = (0..40)
        .map(|i| {
            format!(
                "<g id='{i}'>t<p:s a='1'><s>x</s><p:s><s/>tail</p:s></p:s>tail<!--c--><s/><?pi d?></g>"
            )
        })
        .collect();
    let xml = format!("<!--top--><r xmlns:p='urn:p'><s/>{body}</r><!--end-->");
    let d = Document::parse(xml.as_bytes()).unwrap();
    let ns = NsMap::from_pairs([(Some("p"), "urn:p"), (Some("q"), "urn:never")]);
    let items = |ctx, expr: &str| match d.xpath(ctx, expr, &ns).unwrap() {
        XValue::Items(items) => format!("{items:?}"),
        other => panic!("{expr}: {other:?}"),
    };
    let r = d.root();
    for (fast, general) in [
        ("//s", "//*[local-name()='s' and not(namespace-uri())]"),
        ("//p:s", "//*[local-name()='s' and namespace-uri()='urn:p']"),
        (
            "/descendant::p:s",
            "/descendant::*[local-name()='s' and namespace-uri()='urn:p']",
        ),
        (".//s", ".//*[local-name()='s' and not(namespace-uri())]"),
        ("descendant::g", "descendant::*[local-name()='g']"),
        (
            "//g/descendant::s",
            "//g/descendant::*[local-name()='s' and not(namespace-uri())]",
        ),
        ("//q:s", "//*[false()]"),
        ("//nothing", "//*[false()]"),
    ] {
        assert_eq!(items(r, fast), items(r, general), "{fast}");
    }
    let flag = |expr: &str| match d.xpath(r, expr, &ns).unwrap() {
        XValue::Bool(v) => v,
        other => panic!("{expr}: {other:?}"),
    };
    assert!(flag("boolean(//p:s)"));
    assert!(!flag("boolean(//p:none)"));
    assert!(!flag("boolean(//q:s)"));
}

/// ELEMSPEED review: nested contexts, positional predicates that see the axis order, and an
/// unsorted result of more than 32 mixed nodes all come out as the general path and the comparator
/// give them.
#[test]
fn named_descendants_of_nested_contexts_and_unsorted_mixed_sets() {
    let mut xml = String::from("<r xmlns:p='urn:p'>");
    for i in 0..40 {
        xml.push_str(&format!(
            "<g n='{i}'><s a='{i}'>t<g><s/>tail<s><s/></s></g></s><p:s/>tail</g>"
        ));
    }
    xml.push_str("</r>");
    let d = Document::parse(xml.as_bytes()).unwrap();
    let ns = NsMap::from_pairs([(Some("p"), "urn:p")]);
    let items = |expr: &str| match d.xpath(d.root(), expr, &ns).unwrap() {
        XValue::Items(items) => format!("{items:?}"),
        other => panic!("{expr}: {other:?}"),
    };
    for (fast, general) in [
        (
            "//g//s",
            "//g//*[local-name()='s' and not(namespace-uri())]",
        ),
        (
            "//g/descendant::s[2]",
            "//g/descendant::*[local-name()='s' and not(namespace-uri())][2]",
        ),
        (
            "//g/descendant::s[last()]",
            "//g/descendant::*[local-name()='s' and not(namespace-uri())][last()]",
        ),
        (
            "//g[descendant::s]",
            "//g[descendant::*[local-name()='s' and not(namespace-uri())]]",
        ),
        (
            "(//s | //p:s | //@a | //g/@n)",
            "(//*[local-name()='s'] | //@a | //g/@n)",
        ),
        (
            "(//@n | //s | //text())",
            "(//text() | //@n | //*[local-name()='s' and not(namespace-uri())])",
        ),
    ] {
        assert_eq!(items(fast), items(general), "{fast}");
    }
}
