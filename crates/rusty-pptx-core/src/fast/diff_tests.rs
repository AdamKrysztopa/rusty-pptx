//! Comparison of hand-built models: matching modes, moves, shape pairing, spans and the matrix caps.

use super::diff::{
    CALL_CELL_CAP, ChangeKind, DeckDiffModel, FRAME_CELL_CAP, SlideMatch, TextChange, Value,
    compare,
};
use super::model::{
    CellModel, DeckModel, ParagraphModel, RowModel, ShapeModel, SlideModel, TableModel,
    TextFrameModel,
};

fn frame(paragraphs: &[&str]) -> TextFrameModel {
    TextFrameModel {
        paragraphs: paragraphs
            .iter()
            .map(|t| ParagraphModel {
                text: (*t).to_owned(),
                ..ParagraphModel::default()
            })
            .collect(),
    }
}

fn shape(id: i64, name: &str) -> ShapeModel {
    ShapeModel {
        shape_id: id,
        name: name.to_owned(),
        kind: "TEXT_BOX",
        left: Some(0),
        top: Some(0),
        width: Some(10),
        height: Some(10),
        rotation: 0.0,
        placeholder: None,
        text_frame: None,
        table: None,
        chart: None,
        picture: None,
        shapes: Vec::new(),
        hidden: false,
        alt_text: None,
        alt_title: None,
    }
}

fn text_shape(id: i64, text: &str) -> ShapeModel {
    ShapeModel {
        text_frame: Some(frame(&[text])),
        ..shape(id, &format!("S{id}"))
    }
}

fn slide(index: i64, slide_id: i64, shapes: Vec<ShapeModel>) -> SlideModel {
    SlideModel {
        index,
        slide_id,
        partname: format!("/ppt/slides/slide{}.xml", index + 1),
        name: String::new(),
        layout_partname: None,
        layout_name: None,
        shapes,
        notes: None,
        part_index: None,
        hidden: false,
    }
}

fn deck(slides: Vec<(i64, Vec<ShapeModel>)>) -> DeckModel {
    DeckModel {
        slides: slides
            .into_iter()
            .enumerate()
            .map(|(i, (id, shapes))| slide(i as i64, id, shapes))
            .collect(),
        ..DeckModel::default()
    }
}

fn ids(deck: &DeckModel) -> Vec<i64> {
    deck.slides.iter().map(|s| s.slide_id).collect()
}

fn diff(a: &DeckModel, b: &DeckModel) -> DeckDiffModel {
    compare(a, b, SlideMatch::SlideId)
}

fn plain(ids: &[i64]) -> DeckModel {
    deck(ids.iter().map(|&i| (i, Vec::new())).collect())
}

fn moved(a: &[i64], b: &[i64]) -> Vec<(i64, i64)> {
    diff(&plain(a), &plain(b))
        .moved_slides
        .iter()
        .map(|m| (m.before.index, m.after.index))
        .collect()
}

#[test]
fn identical_decks_have_an_empty_diff() {
    let a = deck(vec![
        (1, vec![text_shape(2, "x")]),
        (2, vec![shape(2, "y")]),
    ]);
    let b = deck(vec![
        (1, vec![text_shape(2, "x")]),
        (2, vec![shape(2, "y")]),
    ]);
    assert_eq!(diff(&a, &b), DeckDiffModel::default());
}

#[test]
fn slide_insertion_and_removal_alone_move_nothing() {
    let d = diff(&plain(&[1, 2, 3]), &plain(&[1, 9, 2, 3]));
    assert_eq!(d.added_slides.len(), 1);
    assert_eq!(
        (d.added_slides[0].index, d.added_slides[0].slide_id),
        (1, 9)
    );
    assert!(d.moved_slides.is_empty() && d.removed_slides.is_empty());
    let d = diff(&plain(&[1, 2, 3, 4]), &plain(&[1, 3, 4]));
    assert_eq!(d.removed_slides.len(), 1);
    assert_eq!(
        (d.removed_slides[0].index, d.removed_slides[0].slide_id),
        (1, 2)
    );
    assert!(d.moved_slides.is_empty() && d.added_slides.is_empty());
}

#[test]
fn a_survivor_moved_past_two_others_is_the_only_move() {
    assert_eq!(moved(&[1, 2, 3, 4], &[2, 3, 1, 4]), vec![(0, 2)]);
    assert_eq!(moved(&[1, 2, 3, 4], &[4, 1, 2, 3]), vec![(3, 0)]);
}

#[test]
fn moves_among_survivors_ignore_unmatched_slides() {
    assert_eq!(moved(&[1, 2, 3, 4], &[3, 9, 1, 2, 4]), vec![(2, 0)]);
}

#[test]
fn a_swap_has_one_deterministic_move() {
    assert_eq!(moved(&[1, 2], &[2, 1]), vec![(1, 0)]);
    assert_eq!(moved(&[1, 2, 3], &[3, 2, 1]), vec![(2, 0), (1, 1)]);
}

type Where = (i64, i64, Vec<u32>);

/// Each shape entry as `(kind, before address, after address)`.
fn entries(d: &DeckDiffModel) -> Vec<(ChangeKind, Option<Where>, Option<Where>)> {
    let of = |a: &Option<super::diff::Addr>| {
        a.as_ref()
            .map(|a| (a.slide_index, a.slide_id, a.path.clone()))
    };
    d.shape_changes
        .iter()
        .map(|(k, c)| (c.kind, of(&k.before), of(&k.after)))
        .collect()
}

#[test]
fn repeated_slide_ids_pair_first_with_first_and_leave_the_surplus_added() {
    let a = deck(vec![
        (0, vec![text_shape(2, "first")]),
        (0, vec![text_shape(2, "second")]),
        (5, vec![]),
    ]);
    let b = deck(vec![
        (0, vec![text_shape(2, "first!")]),
        (5, vec![]),
        (0, vec![text_shape(2, "second!")]),
        (0, vec![text_shape(2, "third")]),
    ]);
    let d = diff(&a, &b);
    assert_eq!(
        d.added_slides
            .iter()
            .map(|s| (s.index, s.slide_id))
            .collect::<Vec<_>>(),
        [(3, 0)]
    );
    assert!(d.removed_slides.is_empty());
    assert_eq!(
        d.moved_slides
            .iter()
            .map(|m| (m.before.index, m.after.index))
            .collect::<Vec<_>>(),
        [(2, 1)]
    );
    assert_eq!(
        entries(&d),
        [
            (
                ChangeKind::Modified,
                Some((0, 0, vec![0])),
                Some((0, 0, vec![0]))
            ),
            (
                ChangeKind::Modified,
                Some((1, 0, vec![0])),
                Some((2, 0, vec![0]))
            ),
        ]
    );
    let texts: Vec<_> = d
        .shape_changes
        .iter()
        .map(|(_, c)| spans(&c.text_changes[0]))
        .collect();
    assert_eq!(texts[0], [(5, 5, 5, 6, "", "!")]);
    assert_eq!(texts[1], [(6, 6, 6, 7, "", "!")]);
}

#[test]
fn index_mode_pairs_by_position_and_never_moves() {
    let (a, b) = (plain(&[1, 2, 3]), plain(&[3, 2]));
    let d = compare(&a, &b, SlideMatch::Index);
    assert!(d.moved_slides.is_empty() && d.added_slides.is_empty());
    assert_eq!(
        d.removed_slides.iter().map(|s| s.index).collect::<Vec<_>>(),
        [2]
    );
    let d = compare(&b, &a, SlideMatch::Index);
    assert_eq!(
        d.added_slides.iter().map(|s| s.index).collect::<Vec<_>>(),
        [2]
    );
}

#[test]
fn index_mode_compares_shapes_of_the_slides_at_one_position() {
    let a = deck(vec![(1, vec![text_shape(2, "a")])]);
    let b = deck(vec![(7, vec![text_shape(2, "b")])]);
    let d = compare(&a, &b, SlideMatch::Index);
    assert_eq!(d.shape_changes.len(), 1);
    let (key, change) = &d.shape_changes[0];
    assert_eq!(key.before.as_ref().map(|k| k.slide_id), Some(1));
    assert_eq!(key.after.as_ref().map(|k| k.slide_id), Some(7));
    assert_eq!(change.text_changes.len(), 1);
}

#[test]
fn added_and_removed_slides_carry_no_shape_entries() {
    let a = deck(vec![(1, vec![shape(2, "x")])]);
    let b = deck(vec![(9, vec![shape(2, "x")])]);
    let d = diff(&a, &b);
    assert!(d.shape_changes.is_empty());
    assert_eq!((d.added_slides.len(), d.removed_slides.len()), (1, 1));
}

#[test]
fn geometry_and_name_changes_list_only_changed_fields_in_order() {
    let mut moved = shape(2, "Renamed");
    moved.left = Some(5);
    moved.width = None;
    moved.rotation = 90.0;
    moved.kind = "PICTURE";
    let d = diff(
        &deck(vec![(1, vec![shape(2, "Old")])]),
        &deck(vec![(1, vec![moved])]),
    );
    let (key, change) = &d.shape_changes[0];
    assert_eq!(change.kind, ChangeKind::Modified);
    let names: Vec<_> = change.fields.iter().map(|f| f.name).collect();
    assert_eq!(names, ["name", "kind", "left", "width", "rotation"]);
    assert_eq!(change.fields[2].before, Value::Int(0));
    assert_eq!(change.fields[2].after, Value::Int(5));
    assert_eq!(change.fields[3].after, Value::None);
    assert_eq!(change.fields[4].after, Value::Float(90.0));
    assert_eq!(key.before, key.after);
    assert_eq!(change.before_name.as_deref(), Some("Old"));
    assert_eq!(change.after_name.as_deref(), Some("Renamed"));
}

#[test]
fn a_sibling_deleted_before_a_shape_shifts_its_path_without_a_change() {
    let a = deck(vec![(1, vec![shape(2, "a"), shape(3, "b"), shape(4, "c")])]);
    let b = deck(vec![(1, vec![shape(3, "b"), shape(4, "c")])]);
    let d = diff(&a, &b);
    assert_eq!(d.shape_changes.len(), 1);
    let (key, change) = &d.shape_changes[0];
    assert_eq!(change.kind, ChangeKind::Removed);
    assert_eq!(key.before.as_ref().unwrap().path, [0]);
    assert!(key.after.is_none());
}

#[test]
fn a_modified_shape_after_a_deletion_keeps_both_addresses() {
    let mut edited = shape(4, "c");
    edited.top = Some(99);
    let a = deck(vec![(1, vec![shape(2, "a"), shape(3, "b"), shape(4, "c")])]);
    let b = deck(vec![(1, vec![shape(3, "b"), edited])]);
    let d = diff(&a, &b);
    assert_eq!(d.shape_changes.len(), 2);
    let (key, change) = &d.shape_changes[0];
    assert_eq!(change.kind, ChangeKind::Modified);
    assert_eq!(key.before.as_ref().unwrap().path, [2]);
    assert_eq!(key.after.as_ref().unwrap().path, [1]);
    assert_eq!(d.shape_changes[1].1.kind, ChangeKind::Removed);
    let keys: Vec<_> = d.shape_changes.iter().map(|(k, _)| k).collect();
    assert_ne!(keys[0], keys[1]);
}

#[test]
fn the_emitted_order_is_b_order_depth_first_then_removals() {
    let group = |id, kids: Vec<ShapeModel>| ShapeModel {
        kind: "GROUP",
        shapes: kids,
        ..shape(id, "g")
    };
    let a = deck(vec![(
        1,
        vec![
            shape(10, "gone"),
            group(11, vec![shape(12, "in"), shape(13, "inside-gone")]),
        ],
    )]);
    let b = deck(vec![(
        1,
        vec![shape(20, "new"), group(11, vec![shape(12, "in-renamed")])],
    )]);
    let d = diff(&a, &b);
    let order: Vec<_> = d
        .shape_changes
        .iter()
        .map(|(_, c)| (c.kind, c.before_shape_id.or(c.after_shape_id)))
        .collect();
    assert_eq!(
        order,
        [
            (ChangeKind::Added, Some(20)),
            (ChangeKind::Modified, Some(12)),
            (ChangeKind::Removed, Some(13)),
            (ChangeKind::Removed, Some(10)),
        ]
    );
}

#[test]
fn an_added_group_covers_its_subtree_with_one_entry() {
    let group = ShapeModel {
        kind: "GROUP",
        shapes: vec![shape(3, "kid")],
        ..shape(2, "g")
    };
    let d = diff(&deck(vec![(1, vec![])]), &deck(vec![(1, vec![group])]));
    assert_eq!(d.shape_changes.len(), 1);
    let (key, change) = &d.shape_changes[0];
    assert!(key.before.is_none());
    assert!(change.fields.is_empty() && change.text_changes.is_empty());
    assert_eq!(change.before_name, None);
}

#[test]
fn a_reused_id_with_the_same_triple_at_the_same_index_pairs() {
    let a = deck(vec![(1, vec![shape(0, "x"), shape(0, "x")])]);
    let b = deck(vec![(1, vec![shape(0, "x"), shape(0, "y")])]);
    let d = diff(&a, &b);
    let kinds: Vec<_> = d.shape_changes.iter().map(|(_, c)| c.kind).collect();
    assert_eq!(kinds, [ChangeKind::Added, ChangeKind::Removed]);
}

#[test]
fn a_positive_id_reused_for_another_shape_pairs_by_id_across_indexes() {
    let a = deck(vec![(1, vec![shape(7, "x"), shape(5, "old")])]);
    let b = deck(vec![(1, vec![shape(5, "new"), shape(7, "x")])]);
    let d = diff(&a, &b);
    assert_eq!(
        entries(&d),
        [(
            ChangeKind::Modified,
            Some((0, 1, vec![1])),
            Some((0, 1, vec![0]))
        )]
    );
    let fields: Vec<_> = d.shape_changes[0]
        .1
        .fields
        .iter()
        .map(|f| (f.name, f.before.clone(), f.after.clone()))
        .collect();
    assert_eq!(
        fields,
        [(
            "name",
            Value::Str("old".to_owned()),
            Value::Str("new".to_owned())
        )]
    );
}

#[test]
fn an_id_repeated_only_in_the_first_deck_pairs_nothing_by_id() {
    let a = deck(vec![(1, vec![shape(5, "q"), shape(5, "p")])]);
    let b = deck(vec![(1, vec![shape(5, "p")])]);
    assert_eq!(
        entries(&diff(&a, &b)),
        [
            (ChangeKind::Added, None, Some((0, 1, vec![0]))),
            (ChangeKind::Removed, Some((0, 1, vec![0])), None),
            (ChangeKind::Removed, Some((0, 1, vec![1])), None),
        ]
    );
}

#[test]
fn an_id_repeated_only_in_the_second_deck_pairs_nothing_by_id() {
    let a = deck(vec![(1, vec![shape(5, "p")])]);
    let b = deck(vec![(1, vec![shape(5, "q"), shape(5, "p")])]);
    assert_eq!(
        entries(&diff(&a, &b)),
        [
            (ChangeKind::Added, None, Some((0, 1, vec![0]))),
            (ChangeKind::Added, None, Some((0, 1, vec![1]))),
            (ChangeKind::Removed, Some((0, 1, vec![0])), None),
        ]
    );
}

#[test]
fn a_duplicate_id_on_both_sides_falls_back_to_the_position_rule() {
    let a = deck(vec![(1, vec![shape(5, "p"), shape(5, "q")])]);
    let b = deck(vec![(1, vec![shape(5, "p"), shape(5, "q")])]);
    assert!(diff(&a, &b).shape_changes.is_empty());
    let b = deck(vec![(1, vec![shape(5, "q"), shape(5, "p")])]);
    assert_eq!(diff(&a, &b).shape_changes.len(), 4);
}

#[test]
fn a_renamed_unique_id_is_one_modification_and_a_reparent_is_remove_plus_add() {
    let group = |kids: Vec<ShapeModel>| ShapeModel {
        kind: "GROUP",
        shapes: kids,
        ..shape(9, "g")
    };
    let a = deck(vec![(1, vec![group(vec![shape(3, "k")]), shape(4, "t")])]);
    let b = deck(vec![(1, vec![group(vec![]), shape(4, "t")])]);
    let kinds: Vec<_> = diff(&a, &b)
        .shape_changes
        .iter()
        .map(|(_, c)| c.kind)
        .collect();
    assert_eq!(kinds, [ChangeKind::Removed]);
    let b = deck(vec![(1, vec![group(vec![shape(3, "k2")]), shape(4, "t")])]);
    let d = diff(&a, &b);
    assert_eq!(d.shape_changes.len(), 1);
    assert_eq!(d.shape_changes[0].1.fields[0].name, "name");
}

#[test]
fn a_child_moved_between_two_surviving_groups_is_one_removal_and_one_addition() {
    let group = |id, kids: Vec<ShapeModel>| ShapeModel {
        kind: "GROUP",
        shapes: kids,
        ..shape(id, "g")
    };
    let a = deck(vec![(
        1,
        vec![group(9, vec![shape(3, "k")]), group(10, vec![])],
    )]);
    let b = deck(vec![(
        1,
        vec![group(9, vec![]), group(10, vec![shape(3, "k")])],
    )]);
    assert_eq!(
        entries(&diff(&a, &b)),
        [
            (ChangeKind::Removed, Some((0, 1, vec![0, 0])), None),
            (ChangeKind::Added, None, Some((0, 1, vec![1, 0]))),
        ]
    );
}

fn only_text(a: &str, b: &str) -> TextChange {
    let d = diff(
        &deck(vec![(1, vec![text_shape(2, a)])]),
        &deck(vec![(1, vec![text_shape(2, b)])]),
    );
    assert_eq!(d.shape_changes.len(), 1);
    let mut changes = d.shape_changes[0].1.text_changes.clone();
    assert_eq!(changes.len(), 1);
    changes.remove(0)
}

fn spans(change: &TextChange) -> Vec<(usize, usize, usize, usize, &str, &str)> {
    change
        .spans
        .iter()
        .map(|s| {
            (
                s.before_start,
                s.before_end,
                s.after_start,
                s.after_end,
                s.before_text.as_str(),
                s.after_text.as_str(),
            )
        })
        .collect()
}

fn rebuild(before: &str, change: &TextChange, after: &str) -> String {
    let chars: Vec<char> = before.chars().collect();
    let after_chars: Vec<char> = after.chars().collect();
    let (mut out, mut at, mut to) = (String::new(), 0, 0);
    for s in &change.spans {
        assert_eq!(s.before_start - at, s.after_start - to, "gap lengths agree");
        out.extend(&chars[at..s.before_start]);
        assert_eq!(
            chars[s.before_start..s.before_end]
                .iter()
                .collect::<String>(),
            s.before_text
        );
        assert_eq!(
            after_chars[s.after_start..s.after_end]
                .iter()
                .collect::<String>(),
            s.after_text
        );
        out.push_str(&s.after_text);
        (at, to) = (s.before_end, s.after_end);
    }
    out.extend(&chars[at..]);
    out
}

#[test]
fn a_pure_insertion_and_a_pure_deletion_are_one_span() {
    let c = only_text("hello world", "hello brave world");
    assert_eq!(spans(&c), [(6, 6, 6, 12, "", "brave ")]);
    let c = only_text("hello brave world", "hello world");
    assert_eq!(spans(&c), [(6, 12, 6, 6, "brave ", "")]);
    assert!(!c.coarse);
}

#[test]
fn two_disjoint_edits_are_two_spans() {
    let before = "alpha beta gamma";
    let after = "alphX beta gammY";
    let c = only_text(before, after);
    assert_eq!(
        spans(&c),
        [(4, 5, 4, 5, "a", "X"), (15, 16, 15, 16, "a", "Y")]
    );
    assert_eq!(rebuild(before, &c, after), after);
}

#[test]
fn offsets_count_code_points_not_bytes() {
    let before = "żółw 🐢 x";
    let after = "żółw 🐢 y";
    let c = only_text(before, after);
    assert_eq!(spans(&c), [(7, 8, 7, 8, "x", "y")]);
    let c = only_text("日本語", "日本人語");
    assert_eq!(spans(&c), [(2, 2, 2, 3, "", "人")]);
}

#[test]
fn ties_consume_the_before_side_first() {
    let c = only_text("ab", "ba");
    assert_eq!(spans(&c), [(0, 1, 0, 0, "a", ""), (2, 2, 1, 2, "", "a")]);
    assert_eq!(rebuild("ab", &c, "ba"), "ba");
}

#[test]
fn paragraph_breaks_and_soft_breaks_are_part_of_the_flattened_text() {
    let a = ShapeModel {
        text_frame: Some(frame(&["one\u{b}", "two"])),
        ..shape(2, "S")
    };
    let b = ShapeModel {
        text_frame: Some(frame(&["one\u{b}two"])),
        ..shape(2, "S")
    };
    let d = diff(&deck(vec![(1, vec![a])]), &deck(vec![(1, vec![b])]));
    let c = &d.shape_changes[0].1.text_changes[0];
    assert_eq!(spans(c), [(4, 5, 4, 4, "\n", "")]);
}

#[test]
fn a_frame_appearing_or_disappearing_is_reported_even_with_no_text() {
    let none = shape(2, "S");
    let empty = ShapeModel {
        text_frame: Some(frame(&[])),
        ..shape(2, "S")
    };
    let d = diff(&deck(vec![(1, vec![none])]), &deck(vec![(1, vec![empty])]));
    let c = &d.shape_changes[0].1.text_changes[0];
    assert!(!c.before_present && c.after_present && c.spans.is_empty() && !c.coarse);
    let texty = text_shape(2, "x");
    let d = diff(
        &deck(vec![(1, vec![shape(2, "S2")])]),
        &deck(vec![(1, vec![texty])]),
    );
    let c = &d.shape_changes[0].1.text_changes[0];
    assert_eq!(spans(c), [(0, 0, 0, 1, "", "x")]);
}

fn grid(rows: Vec<Vec<Option<&str>>>) -> ShapeModel {
    ShapeModel {
        kind: "TABLE",
        table: Some(TableModel {
            column_widths: Vec::new(),
            rows: rows
                .into_iter()
                .map(|cells| RowModel {
                    height: 0,
                    cells: cells
                        .into_iter()
                        .map(|t| CellModel {
                            text_frame: t.map(|t| frame(&[t])),
                            ..CellModel::default()
                        })
                        .collect(),
                })
                .collect(),
        }),
        ..shape(2, "T")
    }
}

#[test]
fn table_cells_compare_by_row_and_column_over_the_union() {
    let a = grid(vec![vec![Some("a"), Some("b")], vec![Some("c"), None]]);
    let b = grid(vec![
        vec![Some("a"), Some("B")],
        vec![Some("c"), None],
        vec![Some("n")],
    ]);
    let d = diff(&deck(vec![(1, vec![a])]), &deck(vec![(1, vec![b])]));
    let changes = &d.shape_changes[0].1.text_changes;
    let cells: Vec<_> = changes.iter().map(|c| c.cell).collect();
    assert_eq!(cells, [Some((0, 1)), Some((2, 0))]);
    assert_eq!(spans(&changes[0]), [(0, 1, 0, 1, "b", "B")]);
    assert!(!changes[1].before_present && changes[1].after_present);
}

#[test]
fn the_shape_frame_comes_before_its_cells() {
    let mut a = grid(vec![vec![Some("a")]]);
    let mut b = grid(vec![vec![Some("b")]]);
    a.text_frame = Some(frame(&["s"]));
    b.text_frame = Some(frame(&["t"]));
    let d = diff(&deck(vec![(1, vec![a])]), &deck(vec![(1, vec![b])]));
    let cells: Vec<_> = d.shape_changes[0]
        .1
        .text_changes
        .iter()
        .map(|c| c.cell)
        .collect();
    assert_eq!(cells, [None, Some((0, 0))]);
}

fn letters(n: usize, offset: usize) -> String {
    (0..n)
        .map(|i| char::from(b'a' + ((i * 7 + offset) % 26) as u8))
        .collect()
}

#[test]
fn a_frame_over_the_matrix_cap_is_one_coarse_replacement_of_the_trimmed_middle() {
    let n = 300;
    assert!((n + 1) * (n + 1) > FRAME_CELL_CAP);
    let (x, y) = (letters(n, 0), letters(n, 3));
    let before = format!("<{x}>");
    let after = format!("<{y}>");
    let c = only_text(&before, &after);
    assert!(c.coarse);
    assert_eq!(c.spans.len(), 1);
    assert_eq!(spans(&c)[0].0, 1);
    assert_eq!(c.spans[0].before_text, x);
    assert_eq!(c.spans[0].after_text, y);
}

#[test]
fn a_frame_just_inside_the_cap_is_aligned() {
    let n = 255;
    assert!((n + 1) * (n + 1) <= FRAME_CELL_CAP);
    let c = only_text(&letters(n, 0), &letters(n, 3));
    assert!(!c.coarse);
}

#[test]
fn the_per_call_budget_turns_later_frames_coarse() {
    let per = 256 * 256;
    let frames = CALL_CELL_CAP / per;
    let make = |offset| -> DeckModel {
        deck(vec![(
            1,
            (0..frames + 1)
                .map(|i| text_shape(i as i64 + 2, &letters(255, offset + i % 2)))
                .collect(),
        )])
    };
    let d = diff(&make(0), &make(3));
    let flags: Vec<_> = d
        .shape_changes
        .iter()
        .map(|(_, c)| c.text_changes[0].coarse)
        .collect();
    assert_eq!(flags.len(), frames + 1);
    assert!(flags[..frames].iter().all(|c| !c), "{flags:?}");
    assert!(flags[frames]);
}

#[test]
fn large_texts_that_differ_at_one_point_stay_linear() {
    let big = "x".repeat(2_000_000);
    let a = format!("{big}A{big}");
    let b = format!("{big}B{big}");
    let c = only_text(&a, &b);
    assert!(!c.coarse);
    assert_eq!(
        spans(&c),
        [(2_000_000, 2_000_001, 2_000_000, 2_000_001, "A", "B")]
    );
}

#[test]
fn spans_rebuild_the_after_text_for_assorted_pairs() {
    let pairs = [
        ("", "abc"),
        ("abc", ""),
        ("kitten", "sitting"),
        ("the quick brown fox", "a quick brown dog"),
        ("aaaa", "aa"),
        ("abcabc", "bcabca"),
        ("ąęś ćź", "ęś ąćżź"),
    ];
    for (a, b) in pairs {
        let c = only_text(a, b);
        assert_eq!(rebuild(a, &c, b), b, "{a:?} -> {b:?}");
    }
}

#[test]
fn comparing_is_deterministic() {
    let a = deck(vec![(1, vec![text_shape(2, "kitten sat"), shape(3, "z")])]);
    let b = deck(vec![(1, vec![text_shape(2, "sitting sat"), shape(4, "w")])]);
    assert_eq!(diff(&a, &b), diff(&a, &b));
    assert_eq!(ids(&a), [1]);
}
