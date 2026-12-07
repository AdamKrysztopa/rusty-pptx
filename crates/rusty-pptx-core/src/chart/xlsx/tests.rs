use super::*;

#[test]
fn rejected_urls_do_not_accumulate_warnings_in_workbook() {
    let mut workbook = Workbook::new();
    let url = format!("https://example.org/{}", "x".repeat(2200));
    for _ in 0..1000 {
        assert_eq!(
            workbook.write(0, 0, Value::Str(url.clone()), None).unwrap(),
            -3
        );
    }
    assert!(workbook.take_warnings().is_empty());
    let (status, warning) = workbook
        .write_at_with_warning(0, 0, Value::Str(url.clone()), None)
        .unwrap();
    assert_eq!(status, -3);
    assert!(warning.unwrap().contains(&url));
}

#[test]
fn retained_number_slots_update_only_the_intended_cell() {
    let mut workbook = Workbook::new();
    workbook.write(0, 0, Value::Number(1.0), None).unwrap();
    workbook.write(1, 0, Value::Number(2.0), None).unwrap();
    let other = workbook.last_cell_slot().unwrap();
    workbook.write(0, 0, Value::Number(3.0), None).unwrap();
    let latest = workbook.last_cell_slot().unwrap();
    workbook.set_number_text_at_slot(latest, "latest".to_owned());
    workbook.set_number_text_at_slot(other, "other".to_owned());
    assert!(matches!(&workbook.cells[0].data, CellData::Number(v) if *v == 1.0));
    assert!(matches!(&workbook.cells[1].data, CellData::NumberText(v) if v == "other"));
    assert!(matches!(&workbook.cells[2].data, CellData::NumberText(v) if v == "latest"));
}

fn serial(v: Value) -> f64 {
    let mut wb = Workbook::new();
    assert_eq!(wb.write(0, 0, v, None).unwrap(), 0);
    match wb.cells[0].data {
        CellData::Number(n) => n,
        ref other => panic!("{other:?}"),
    }
}

fn dt(year: i32, month: u32, day: u32, hour: u32, minute: u32, microsecond: u32) -> Value {
    Value::DateTime {
        year,
        month,
        day,
        hour,
        minute,
        second: 0,
        microsecond,
    }
}

/// Expected values from `xlsxwriter.utility._datetime_to_excel_datetime(v, False, False)`.
#[test]
fn dates_match_xlsxwriter_serials() {
    let date = |year, month, day| Value::Date { year, month, day };
    assert_eq!(serial(date(1899, 12, 31)), 0.0);
    assert_eq!(serial(date(1900, 1, 1)), 1.0);
    assert_eq!(serial(date(1900, 2, 28)), 59.0);
    assert_eq!(serial(date(1900, 3, 1)), 61.0);
    assert_eq!(serial(date(2020, 1, 2)), 43832.0);
    assert_eq!(serial(date(1, 1, 1)), -693594.0);
    assert_eq!(serial(dt(1900, 1, 1, 12, 0, 0)), 0.5);
    assert_eq!(serial(dt(1900, 1, 1, 0, 0, 0)), 0.0);
    assert_eq!(serial(dt(1899, 12, 30, 6, 0, 0)), -0.75);
    assert_eq!(serial(dt(2020, 1, 1, 12, 30, 1)), 43831.52083333334);
    let time = Value::Time {
        hour: 6,
        minute: 0,
        second: 0,
        microsecond: 500_000,
    };
    assert_eq!(serial(time), 0.250005787037037);
    let td = |days, seconds| Value::TimeDelta {
        days,
        seconds,
        microseconds: 0,
    };
    assert_eq!(serial(td(70, 3600)), 70.04166666666667);
    assert_eq!(serial(td(-1, 43200)), -0.5);
}

#[test]
fn nan_and_inf_raise_type_error() {
    for v in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
        let mut wb = Workbook::new();
        match wb.write(0, 0, Value::Number(v), None) {
            Err(Error::Type(m)) => assert_eq!(m, NAN_INF_ERROR),
            other => panic!("{other:?}"),
        }
    }
}

#[test]
fn out_of_bounds_returns_minus_one_and_stops_column() {
    let mut wb = Workbook::new();
    assert_eq!(wb.write(ROW_MAX, 0, Value::Number(1.0), None).unwrap(), -1);
    assert_eq!(wb.write(0, COL_MAX, Value::Number(1.0), None).unwrap(), -1);
    let values = vec![Value::Number(1.0), Value::Number(2.0)];
    assert_eq!(wb.write_column(ROW_MAX - 1, 0, values, None).unwrap(), -1);
    assert_eq!(wb.cells.len(), 1);
}

#[test]
fn overlong_url_stops_write_column_after_expanding_dimensions() {
    let mut wb = Workbook::new();
    let f = wb.add_format(NumFormat::default());
    let long = format!("http://x.com/{}", "a".repeat(2070));
    let values = vec![Value::Number(1.0), Value::Str(long), Value::Number(3.0)];
    assert_eq!(wb.write_column(1, 1, values, Some(f)).unwrap(), -3);
    assert_eq!(wb.cells.len(), 1);
    let d = wb.dims.unwrap();
    assert_eq!((d.row_min, d.row_max), (1, 2));
}

#[test]
fn overlong_string_is_truncated_and_stops_write_column() {
    let mut wb = Workbook::new();
    let values = vec![Value::Str("é".repeat(STR_MAX + 1)), Value::Number(2.0)];
    assert_eq!(wb.write_column(0, 0, values, None).unwrap(), -2);
    assert_eq!(utf16_len(&wb.sst.strings[0]), STR_MAX);
    assert_eq!(wb.cells.len(), 1);
}

#[test]
fn deferred_failure_surfaces_in_write_order() {
    let mut wb = Workbook::new();
    let values = vec![
        Value::Number(1.0),
        Value::Fail(Error::Type(TIMEZONE_ERROR.to_owned())),
        Value::Number(f64::NAN),
    ];
    match wb.write_column(0, 0, values, None) {
        Err(Error::Type(m)) => assert_eq!(m, TIMEZONE_ERROR),
        other => panic!("{other:?}"),
    }
}

#[test]
fn blank_needs_a_format_and_empty_string_is_blank() {
    let mut wb = Workbook::new();
    assert_eq!(wb.write(0, 0, Value::Blank, None).unwrap(), 0);
    assert_eq!(wb.write(0, 1, Value::Str(String::new()), None).unwrap(), 0);
    assert!(wb.cells.is_empty() && wb.dims.is_none());
    let f = wb.add_format(NumFormat::default());
    wb.write(0, 0, Value::Str(String::new()), Some(f)).unwrap();
    assert!(matches!(wb.cells[0].data, CellData::Blank));
}

#[test]
fn string_dispatch() {
    let mut wb = Workbook::new();
    for (i, s) in [
        "=SUM(A1)",
        "{=SUM(A1)}",
        "=SORT(A1:A2)",
        "{SUM(A1)}",
        "plain",
        "mailto:a@b",
    ]
    .into_iter()
    .enumerate()
    {
        wb.write(i, 0, Value::Str(s.to_owned()), None).unwrap();
    }
    let kinds: Vec<_> = wb
        .cells
        .iter()
        .map(|c| match &c.data {
            CellData::Formula(f) => format!("f:{f}"),
            CellData::ArrayFormula { formula, dynamic } => format!("a{dynamic}:{formula}"),
            CellData::String(i) => format!("s:{}", wb.sst.strings[*i as usize]),
            other => format!("{other:?}"),
        })
        .collect();
    assert_eq!(
        kinds,
        [
            "f:SUM(A1)",
            "afalse:SUM(A1)",
            "atrue:_xlfn._xlws.SORT(A1:A2)",
            "s:{SUM(A1)}",
            "s:plain",
            "s:a@b",
        ]
    );
    assert!(wb.has_dynamic_arrays);
    assert_eq!(wb.hyperlinks.len(), 1);
    assert_eq!(wb.cells[5].format, Some(URL_FORMAT));
}

#[test]
fn column_reference_past_z() {
    let refs: Vec<_> = [1, 26, 27, 52, 53, 702, 703, 16384]
        .into_iter()
        .map(|n| column_reference(n).unwrap())
        .collect();
    assert_eq!(refs, ["A", "Z", "AA", "AZ", "BA", "ZZ", "AAA", "XFD"]);
    for n in [0, 16385, -1] {
        match column_reference(n) {
            Err(Error::Value(m)) => assert_eq!(m, "column_number must be in range 1-16384"),
            other => panic!("{other:?}"),
        }
    }
}

#[test]
fn categories_ref_uses_chr_arithmetic() {
    assert_eq!(categories_ref(1, 12).unwrap(), "Sheet1!$A$2:$A$13");
    assert_eq!(categories_ref(3, 0).unwrap(), "Sheet1!$A$2:$C$1");
    assert_eq!(categories_ref(27, 2).unwrap(), "Sheet1!$A$2:$[$3");
    match categories_ref(0, 0) {
        Err(Error::Value(m)) => assert_eq!(m, "chart data contains no categories"),
        other => panic!("{other:?}"),
    }
}

#[test]
fn series_ranges_per_layout() {
    let pos = |index, len, data_point_offset| SeriesPos {
        index,
        len,
        data_point_offset,
    };
    let r = series_ranges(
        Layout::Category {
            depth: 2,
            leaf_count: 6,
        },
        pos(25, 6, 0),
    )
    .unwrap();
    assert_eq!(r.name_ref, "Sheet1!$AB$1");
    assert_eq!(r.values_ref, "Sheet1!$AB$2:$AB$7");
    assert_eq!(r.categories_ref.as_deref(), Some("Sheet1!$A$2:$B$7"));
    let r = series_ranges(
        Layout::Category {
            depth: 0,
            leaf_count: 0,
        },
        pos(0, 0, 0),
    )
    .unwrap();
    assert_eq!(
        (r.name_ref.as_str(), r.values_ref.as_str()),
        ("Sheet1!$A$1", "Sheet1!$A$2:$A$1")
    );
    assert_eq!(r.categories_ref, None);
    let r = series_ranges(Layout::Bubble, pos(1, 3, 4)).unwrap();
    assert_eq!(r.name_ref, "Sheet1!$B$7");
    assert_eq!(r.categories_ref.as_deref(), Some("Sheet1!$A$8:$A$10"));
    assert_eq!(r.values_ref, "Sheet1!$B$8:$B$10");
    assert_eq!(r.bubble_sizes_ref.as_deref(), Some("Sheet1!$C$8:$C$10"));
    let r = series_ranges(Layout::Xy, pos(0, 0, 0)).unwrap();
    assert_eq!(r.values_ref, "Sheet1!$B$2:$B$1");
    assert_eq!(r.bubble_sizes_ref, None);
}

#[test]
fn category_workbook_omits_out_of_sheet_offsets_without_overflow() {
    let workbook = category_workbook(CategoryChartInput {
        categories: CategoriesInput {
            depth: 1,
            number_format: NumFormat::default(),
            levels: vec![vec![
                (0, Value::Number(7.0)),
                (i64::MAX as usize, Value::Number(99.0)),
            ]],
        },
        series: vec![],
    })
    .unwrap();
    let blob = workbook.into_xlsx().unwrap();
    let zip = crate::opc::zipio::ZipArchive::new(&blob).unwrap();
    let index = zip
        .entries()
        .iter()
        .position(|e| e.name == "xl/worksheets/sheet1.xml")
        .unwrap();
    let sheet = String::from_utf8(zip.read(index).unwrap()).unwrap();
    assert!(sheet.contains("<v>7</v>"), "{sheet}");
    assert!(!sheet.contains("<v>99</v>"), "{sheet}");
}

#[test]
fn series_ranges_widen_extreme_positions() {
    let maximum = usize::MAX as u128;
    let position = SeriesPos {
        index: 0,
        len: usize::MAX,
        data_point_offset: usize::MAX,
    };
    let xy = series_ranges(Layout::Xy, position).unwrap();
    assert_eq!(xy.name_ref, format!("Sheet1!$B${}", maximum + 1));
    assert_eq!(
        xy.values_ref,
        format!("Sheet1!$B${}:$B${}", maximum + 2, maximum * 2 + 1)
    );
    let category = series_ranges(
        Layout::Category {
            depth: 1,
            leaf_count: usize::MAX,
        },
        position,
    )
    .unwrap();
    assert_eq!(
        category.values_ref,
        format!("Sheet1!$B$2:$B${}", maximum + 1)
    );
}

#[test]
fn invalid_number_format_raises_only_when_used() {
    let mut wb = Workbook::new();
    let bad = || NumFormat::Invalid {
        key: "None".to_owned(),
        error: Error::Type("int() argument".to_owned()),
    };
    wb.add_format(bad());
    wb.write(0, 0, Value::Number(1.0), None).unwrap();
    assert!(wb.into_xlsx().is_ok());

    let mut wb = Workbook::new();
    let f = wb.add_format(bad());
    wb.write(0, 0, Value::Number(1.0), Some(f)).unwrap();
    assert!(matches!(wb.into_xlsx(), Err(Error::Type(_))));
}

#[test]
fn rewritten_hyperlink_keeps_one_entry() {
    let mut wb = Workbook::new();
    for _ in 0..3 {
        wb.write(0, 0, Value::Str("http://x.com".to_owned()), None)
            .unwrap();
    }
    assert_eq!(wb.hyperlinks.len(), 1);
}

#[test]
fn package_member_order() {
    let mut wb = Workbook::new();
    wb.write(0, 0, Value::Str("http://x.com".to_owned()), None)
        .unwrap();
    wb.write(1, 0, Value::Str("=SEQUENCE(2)".to_owned()), None)
        .unwrap();
    let blob = wb.into_xlsx().unwrap();
    let names = zip_names(&blob);
    assert_eq!(
        names,
        [
            "[Content_Types].xml",
            "_rels/.rels",
            "xl/_rels/workbook.xml.rels",
            "xl/worksheets/sheet1.xml",
            "xl/workbook.xml",
            "xl/sharedStrings.xml",
            "xl/styles.xml",
            "xl/theme/theme1.xml",
            "xl/worksheets/_rels/sheet1.xml.rels",
            "docProps/core.xml",
            "docProps/app.xml",
            "xl/metadata.xml",
        ]
    );
}

fn zip_names(blob: &[u8]) -> Vec<String> {
    let eocd = blob.len() - 22;
    let count = u16::from_le_bytes([blob[eocd + 10], blob[eocd + 11]]) as usize;
    let mut at = u32::from_le_bytes(blob[eocd + 16..eocd + 20].try_into().unwrap()) as usize;
    let mut names = Vec::new();
    for _ in 0..count {
        let n = u16::from_le_bytes([blob[at + 28], blob[at + 29]]) as usize;
        names.push(String::from_utf8(blob[at + 46..at + 46 + n].to_vec()).unwrap());
        at += 46 + n;
    }
    names
}
