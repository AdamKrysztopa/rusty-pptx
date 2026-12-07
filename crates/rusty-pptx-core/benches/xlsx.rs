use std::hint::black_box;

use criterion::{Criterion, criterion_group, criterion_main};
use rusty_pptx_core::chart::xlsx::{
    CategoriesInput, CategoryChartInput, CategorySeriesInput, NumFormat, Value, category_workbook,
};

const MONTHS: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

/// The W4 chart workbook: 12 string categories, 4 series of 12 numbers, `General`.
fn w4_input() -> CategoryChartInput {
    w4_with_format("General")
}

fn w4_with_format(series_format: &str) -> CategoryChartInput {
    CategoryChartInput {
        categories: CategoriesInput {
            depth: 1,
            number_format: NumFormat::default(),
            levels: vec![
                MONTHS
                    .iter()
                    .enumerate()
                    .map(|(i, m)| (i, Value::Str((*m).to_owned())))
                    .collect(),
            ],
        },
        series: (0..4)
            .map(|i| CategorySeriesInput {
                name: Value::Str(format!("Series {}", i + 1)),
                number_format: NumFormat::text(series_format),
                values: (0..12)
                    .map(|j| Value::Number(f64::from((i + 1) * 10) + f64::from(j) * 1.5))
                    .collect(),
            })
            .collect(),
    }
}

fn bench(c: &mut Criterion) {
    c.bench_function("xlsx_w4_4x12_blob", |b| {
        b.iter(|| {
            let wb = category_workbook(black_box(w4_input())).unwrap();
            black_box(wb.into_xlsx().unwrap())
        })
    });
}

/// Alternating series number formats defeat the per-thread styles.xml cache.
fn bench_styles_miss(c: &mut Criterion) {
    let formats = ["General", "0.0"];
    let mut i = 0;
    c.bench_function("xlsx_w4_4x12_blob_styles_miss", |b| {
        b.iter(|| {
            i += 1;
            let input = w4_with_format(formats[i % 2]);
            let wb = category_workbook(black_box(input)).unwrap();
            black_box(wb.into_xlsx().unwrap())
        })
    });
}

criterion_group!(benches, bench, bench_styles_miss);
criterion_main!(benches);
