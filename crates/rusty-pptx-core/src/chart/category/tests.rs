use super::*;

const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"";

fn parse(cats: &[&str]) -> (Document, Categories) {
    let sers: String = cats
        .iter()
        .map(|cat| format!("<c:ser>{cat}</c:ser>"))
        .collect();
    let xml = format!("<c:barChart {NS}>{sers}</c:barChart>");
    let doc = Document::parse(xml.as_bytes()).unwrap();
    let cats = Categories(doc.root());
    (doc, cats)
}

fn pt(idx: i64, text: &str) -> String {
    format!("<c:pt idx=\"{idx}\"><c:v>{text}</c:v></c:pt>")
}

fn flat(count: &str, pts: &str) -> String {
    format!("<c:cat><c:strRef><c:strCache>{count}{pts}</c:strCache></c:strRef></c:cat>")
}

fn multi(count: usize, levels: &[String]) -> String {
    let body: String = levels
        .iter()
        .map(|level| format!("<c:lvl>{level}</c:lvl>"))
        .collect();
    format!(
        "<c:cat><c:multiLvlStrRef><c:multiLvlStrCache><c:ptCount val=\"{count}\"/>{body}\
         </c:multiLvlStrCache></c:multiLvlStrRef></c:cat>"
    )
}

fn count(n: usize) -> String {
    format!("<c:ptCount val=\"{n}\"/>")
}

fn text_at(doc: &Document, cats: Categories, index: isize) -> Option<String> {
    label(doc, cats.pt_at(doc, index).unwrap()).unwrap()
}

fn rows(flat: &Flat) -> Vec<Vec<&str>> {
    fn text(label: &Option<String>) -> &str {
        label.as_deref().unwrap_or("None")
    }
    match flat {
        Flat::Levels { rows, .. } => rows.iter().map(|r| r.iter().map(text).collect()).collect(),
        Flat::Leaves { count, labels, .. } => (0..*count)
            .map(|at| vec![labels.get(&at).map_or("", text)])
            .collect(),
    }
}

fn walked(flat: &Flat) -> usize {
    match flat {
        Flat::Levels { levels_walked, .. } => *levels_walked,
        Flat::Leaves { .. } => 0,
    }
}

#[test]
fn categories_is_a_copy_of_its_node() {
    let (_, a) = parse(&[]);
    let b = a;
    assert_eq!(a, b);
    assert_eq!(
        std::mem::size_of::<Categories>(),
        std::mem::size_of::<NodeId>()
    );
}

#[test]
fn pt_at_last_dup_wins() {
    let (doc, cats) = parse(&[&flat(&count(2), &(pt(0, "a") + &pt(0, "z")))]);
    assert_eq!(text_at(&doc, cats, 0).as_deref(), Some("z"));
}

#[test]
fn pt_at_drops_beyond_count() {
    let (doc, cats) = parse(&[&flat(&count(2), &(pt(0, "a") + &pt(7, "q")))]);
    assert_eq!(cats.len(&doc).unwrap(), PyInt::Small(2));
    assert_eq!(text_at(&doc, cats, 1).as_deref(), Some(""));
    assert!(cats.pt_at(&doc, 7).is_err());
}

#[test]
fn pt_at_first_series_only_count_any() {
    let second = flat(&count(4), &pt(0, "a"));
    let (doc, cats) = parse(&["", &second]);
    assert_eq!(cats.len(&doc).unwrap(), PyInt::Small(4));
    for i in 0..4 {
        assert_eq!(cats.pt_at(&doc, i).unwrap(), None);
    }
}

#[test]
fn pt_at_negative_and_out_of_range() {
    let (doc, cats) = parse(&[&flat(&count(3), &pt(2, "c"))]);
    assert_eq!(text_at(&doc, cats, -1).as_deref(), Some("c"));
    assert_eq!(text_at(&doc, cats, -3).as_deref(), Some(""));
    for index in [3, -4, isize::MAX, isize::MIN] {
        let err = cats.pt_at(&doc, index).unwrap_err();
        assert!(matches!(err, Error::Index(_)));
        assert_eq!(err.to_string(), "list index out of range");
    }
}

#[test]
fn level_pt_at_document_order() {
    let (doc, cats) = parse(&[&multi(4, &[pt(3, "x") + &pt(1, "y")])]);
    let level = CategoryLevel(cats.levels(&doc).unwrap()[0]);
    assert_eq!(level.len(&doc).unwrap(), 2);
    for (index, want) in [(0, "x"), (1, "y"), (-1, "y")] {
        let pt = level.pt_at(&doc, index).unwrap();
        assert_eq!(label(&doc, Some(pt)).unwrap().as_deref(), Some(want));
    }
    assert_eq!(
        level.pt_at(&doc, 2).unwrap_err().to_string(),
        "list index out of range"
    );
}

#[test]
fn label_none_text() {
    let (doc, cats) = parse(&[&flat(
        &count(2),
        "<c:pt idx=\"0\"><c:v/></c:pt><c:pt idx=\"1\"/>",
    )]);
    assert_eq!(text_at(&doc, cats, 0), None);
    assert_eq!(label(&doc, None).unwrap().as_deref(), Some(""));
    let err = label(&doc, cats.pt_at(&doc, 1).unwrap()).unwrap_err();
    assert_eq!(
        err.to_string(),
        "required ``<c:v>`` child element not present"
    );
}

#[test]
fn depth_cases() {
    let (doc, cats) = parse(&[]);
    assert_eq!(cats.depth(&doc).unwrap(), 0);
    assert!(cats.levels(&doc).unwrap().is_empty());
    let (doc, cats) = parse(&[""]);
    assert_eq!(cats.depth(&doc).unwrap(), 0);
    let (doc, cats) = parse(&[&flat(&count(1), "")]);
    assert_eq!(cats.depth(&doc).unwrap(), 1);
    assert!(cats.levels(&doc).unwrap().is_empty());
    let (doc, cats) = parse(&[&multi(1, &[])]);
    assert_eq!(cats.depth(&doc).unwrap(), 0);
    let (doc, cats) = parse(&[&multi(1, &[pt(0, "a"), pt(0, "b"), pt(0, "c")])]);
    assert_eq!(cats.depth(&doc).unwrap(), 3);
}

#[test]
fn flattened_flat() {
    let (doc, cats) = parse(&[&flat(&count(3), &(pt(0, "a") + &pt(2, "c")))]);
    let got = cats.flattened_labels(&doc, usize::MAX).unwrap();
    assert_eq!(rows(&got), [["a"], [""], ["c"]]);
    assert_eq!(walked(&got), 0);
    let (doc, cats) = parse(&[""]);
    assert!(rows(&cats.flattened_labels(&doc, usize::MAX).unwrap()).is_empty());
}

#[test]
fn flattened_multi() {
    let leaves = pt(0, "SF") + &pt(1, "LA") + &pt(2, "NY") + &pt(3, "AL");
    let states = pt(0, "CA") + &pt(2, "NY");
    let (doc, cats) = parse(&[&multi(4, &[leaves, states, pt(1, "US")])]);
    let got = cats.flattened_labels(&doc, usize::MAX).unwrap();
    assert_eq!(
        rows(&got),
        [
            ["US", "CA", "SF"],
            ["US", "CA", "LA"],
            ["US", "NY", "NY"],
            ["US", "NY", "AL"]
        ]
    );
    assert_eq!(walked(&got), 2);
}

#[test]
fn flattened_empty_parent_level() {
    let leaves = pt(0, "a") + &pt(1, "b");
    let (doc, cats) = parse(&[&multi(2, &[leaves, String::new(), pt(0, "root")])]);
    let got = cats.flattened_labels(&doc, usize::MAX).unwrap();
    assert_eq!(rows(&got), [["a"], ["b"]]);
    // upstream enters one frame for the empty level and stops there
    assert_eq!(walked(&got), 1);
}

#[test]
fn flattened_document_order_levels() {
    let leaves = pt(2, "c") + &pt(0, "a");
    let parents = pt(2, "Q") + &pt(0, "P") + &pt(1, "R");
    let (doc, cats) = parse(&[&multi(3, &[leaves, parents])]);
    // the scan stops at the first parent past the leaf, whatever follows it
    assert_eq!(
        rows(&cats.flattened_labels(&doc, usize::MAX).unwrap()),
        [["R", "c"], ["Q", "a"]]
    );
}

#[test]
fn flattened_no_leaf_reads_nothing_above() {
    let (doc, cats) = parse(&[&multi(1, &[String::new(), "<c:pt/>".into()])]);
    let got = cats.flattened_labels(&doc, usize::MAX).unwrap();
    assert!(rows(&got).is_empty());
}

#[test]
fn parent_position_default_first() {
    let found = |leaf: i64, idxs: &[i64]| {
        let mut asked = 0;
        let at = parent_position(idxs.len(), |at| {
            asked += 1;
            Ok(idxs[at] > leaf)
        })
        .unwrap();
        (at, asked)
    };
    assert_eq!(found(0, &[]), (None, 0));
    assert_eq!(found(0, &[1, 2]), (Some(0), 1));
    assert_eq!(found(3, &[0, 2, 4]), (Some(1), 3));
    assert_eq!(found(3, &[0, 9, 1]), (Some(0), 2));
}

#[test]
fn flattened_20000_levels_no_recursion() {
    let levels: Vec<String> = (0..20_000).map(|i| pt(0, &format!("L{i}"))).collect();
    let (doc, cats) = parse(&[&multi(1, &levels)]);
    let got = cats.flattened_labels(&doc, usize::MAX).unwrap();
    assert_eq!(rows(&got)[0].len(), 20_000);
    assert_eq!(rows(&got)[0][0], "L19999");
    assert_eq!(walked(&got), 19_999);
}

#[test]
fn flattened_stops_past_the_budget() {
    let leaves = pt(0, "a") + &pt(1, "b");
    let levels = [leaves, pt(0, "p"), pt(0, "q"), "<c:pt/>".to_owned()];
    let (doc, cats) = parse(&[&multi(2, &levels)]);
    let got = cats.flattened_labels(&doc, 2).unwrap();
    assert_eq!(walked(&got), 3);
    assert!(rows(&got).is_empty());
    assert!(cats.flattened_labels(&doc, 3).is_err());
}

#[test]
fn flattened_bad_parent_label_fails_before_its_idx() {
    let (doc, cats) = parse(&[&multi(1, &[pt(0, "a"), "<c:pt idx=\"x\"/>".into()])]);
    assert_eq!(
        cats.flattened_labels(&doc, usize::MAX)
            .unwrap_err()
            .to_string(),
        "required ``<c:v>`` child element not present"
    );
}

#[test]
fn a_declared_count_is_indexed_and_flattened_without_its_slots() {
    let (doc, cats) = parse(&[&flat("<c:ptCount val=\"1000000000000\"/>", &pt(5, "f"))]);
    assert_eq!(text_at(&doc, cats, 5).as_deref(), Some("f"));
    assert_eq!(text_at(&doc, cats, -1).as_deref(), Some(""));
    let Flat::Leaves {
        count,
        labels,
        error,
    } = cats.flattened_labels(&doc, usize::MAX).unwrap()
    else {
        panic!("flat categories");
    };
    assert_eq!(count, 1_000_000_000_000);
    assert_eq!(labels.len(), 1);
    assert!(error.is_none());
    let (doc, cats) = parse(&[&flat("<c:ptCount val=\"99999999999999999999999\"/>", "")]);
    assert!(matches!(cats.pt_at(&doc, 0), Err(Error::Memory)));
    assert!(matches!(
        cats.flattened_labels(&doc, usize::MAX),
        Err(Error::Memory)
    ));
}

#[test]
fn a_flat_label_error_is_answered_beside_the_count() {
    let pts = pt(0, "a") + "<c:pt idx=\"1\"/>" + &pt(2, "c");
    let (doc, cats) = parse(&[&flat(&count(3), &pts)]);
    let Flat::Leaves { labels, error, .. } = cats.flattened_labels(&doc, usize::MAX).unwrap()
    else {
        panic!("flat categories");
    };
    assert_eq!(labels.len(), 1);
    assert_eq!(
        error.map(|e| e.to_string()).as_deref(),
        Some("required ``<c:v>`` child element not present")
    );
}

#[test]
fn of_element_takes_only_the_elements_the_views_are_for() {
    for (tag, plot, level) in [
        ("barChart", true, false),
        ("areaChart", true, false),
        ("bar3DChart", false, false),
        ("lvl", false, true),
        ("ser", false, false),
    ] {
        let doc = Document::parse(format!("<c:{tag} {NS}/>").as_bytes()).unwrap();
        let root = doc.root();
        assert_eq!(
            Categories::of_element(&doc, root).unwrap().is_some(),
            plot,
            "{tag}"
        );
        assert_eq!(
            CategoryLevel::of_element(&doc, root).unwrap().is_some(),
            level,
            "{tag}"
        );
        assert!(
            crate::chart::chart::Chart::of_element(&doc, root)
                .unwrap()
                .is_none(),
            "{tag}"
        );
    }
    let doc = Document::parse(format!("<c:chartSpace {NS}/>").as_bytes()).unwrap();
    assert!(
        crate::chart::chart::Chart::of_element(&doc, doc.root())
            .unwrap()
            .is_some()
    );
}

#[test]
fn levels_are_every_lvl_below_the_cat() {
    let stray = format!(
        "<c:cat><c:strRef><c:strCache>{}<c:lvl>{}</c:lvl></c:strCache></c:strRef></c:cat>",
        count(1),
        pt(0, "in")
    );
    let (doc, cats) = parse(&[&stray]);
    assert_eq!(cats.levels(&doc).unwrap().len(), 1);
    assert_eq!(cats.depth(&doc).unwrap(), 1);
}
