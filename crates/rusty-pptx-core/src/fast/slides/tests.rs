use std::path::PathBuf;

use super::*;

fn corpus(name: &str) -> Vec<u8> {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../tests/corpus/upstream")
        .join(name);
    std::fs::read(path).unwrap()
}

fn names(bytes: &[u8]) -> Vec<String> {
    ZipArchive::new(bytes)
        .unwrap()
        .names()
        .map(str::to_owned)
        .collect()
}

fn slide_ids(bytes: &[u8]) -> Vec<String> {
    let zip = ZipArchive::new(bytes).unwrap();
    let set = SlideSet::open(&zip).unwrap();
    set.info.slides.iter().map(|s| s.id.clone()).collect()
}

fn select(bytes: &[u8], indices: &[usize]) -> Result<(Vec<u8>, SelectOutcome), SlideError> {
    let zip = ZipArchive::new(bytes)?;
    let set = SlideSet::open(&zip)?;
    set.select(indices, Vec::new())
}

fn merged(decks: &[&[u8]]) -> Result<(Vec<u8>, MergeOutcome), SlideError> {
    let zips: Vec<ZipArchive<'_>> = decks.iter().map(|d| ZipArchive::new(d).unwrap()).collect();
    let inputs: Vec<MergeInput<'_>> = zips
        .iter()
        .enumerate()
        .map(|(at, zip)| MergeInput {
            zip,
            label: format!("source {}", at + 1),
        })
        .collect();
    MergeSet::open(&inputs)?.write(Vec::new())
}

#[test]
fn select_keeps_the_requested_order_and_the_slide_ids() {
    let src = corpus("cht-series.pptx");
    let all = slide_ids(&src);
    assert_eq!(all.len(), 11);
    let (out, done) = select(&src, &[3, 1]).unwrap();
    assert_eq!(slide_ids(&out), [all[3].clone(), all[1].clone()]);
    assert_eq!(
        done.slide_ids,
        [
            all[3].parse::<u64>().unwrap(),
            all[1].parse::<u64>().unwrap()
        ]
    );
    assert!(names(&out).iter().any(|n| n == "ppt/slides/slide4.xml"));
    assert!(!names(&out).iter().any(|n| n == "ppt/slides/slide5.xml"));
}

#[test]
fn select_rejects_a_repeated_and_an_out_of_range_index() {
    let src = corpus("cht-series.pptx");
    assert!(matches!(select(&src, &[1, 1]), Err(SlideError::Value(_))));
    assert!(matches!(select(&src, &[11]), Err(SlideError::Index(_))));
}

#[test]
fn select_of_nothing_makes_a_deck_without_slides() {
    let (out, done) = select(&corpus("cht-series.pptx"), &[]).unwrap();
    assert!(slide_ids(&out).is_empty());
    assert!(done.slide_ids.is_empty());
    assert!(!names(&out).iter().any(|n| n.starts_with("ppt/slides/")));
}

#[test]
fn merging_a_deck_with_itself_shares_its_masters_and_renames_collisions() {
    let src = corpus("ph-populated-placeholders.pptx");
    let count = slide_ids(&src).len();
    let (out, done) = merged(&[&src, &src]).unwrap();
    assert_eq!(done.source_slide_counts, [count, count]);
    assert_eq!(done.slide_count, 2 * count);
    assert!(done.masters_reused >= 1);
    assert!(done.layouts_reused >= 1);
    let found = names(&out);
    let lower: FxHashSet<String> = found.iter().map(|n| n.to_lowercase()).collect();
    assert_eq!(lower.len(), found.len());
    assert!(
        found
            .iter()
            .any(|n| *n == format!("ppt/slides/slide{}.xml", 2 * count))
    );
    let ids = slide_ids(&out);
    assert_eq!(ids.first().map(String::as_str), Some("256"));
    assert_eq!(ids.len(), 2 * count);
}

#[test]
fn merge_of_nothing_is_refused() {
    assert!(matches!(merged(&[]), Err(SlideError::Value(_))));
}

#[test]
fn a_macro_enabled_deck_is_refused_before_anything_is_written() {
    let src = corpus("act-props.pptm");
    let zip = ZipArchive::new(&src).unwrap();
    assert!(matches!(SlideSet::open(&zip), Err(SlideError::Parse(_))));
}
