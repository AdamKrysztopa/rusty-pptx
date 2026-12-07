use std::hint::black_box;
use std::path::PathBuf;

use criterion::{Criterion, criterion_group, criterion_main};
use rusty_pptx_core::opc::{DefaultRegistry, OpenOptions, Package, SaveOptions};

fn deck300() -> Vec<u8> {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../bench/fixtures/deck300.pptx");
    std::fs::read(p).expect("bench/fixtures/deck300.pptx")
}

fn open(c: &mut Criterion) {
    let data = deck300();
    let mut g = c.benchmark_group("open_deck300");
    for (label, parallel) in [("serial", false), ("parallel", true)] {
        let opts = OpenOptions {
            parallel: Some(parallel),
            ..OpenOptions::default()
        };
        g.bench_function(label, |b| {
            b.iter(|| Package::open_with(black_box(&data), &DefaultRegistry, opts).unwrap())
        });
    }
    g.finish();
}

fn save(c: &mut Criterion) {
    let data = deck300();
    let mut g = c.benchmark_group("save_deck300");
    for (label, parallel) in [("serial", false), ("parallel", true)] {
        let pkg = Package::open_with(&data, &DefaultRegistry, OpenOptions::default()).unwrap();
        let opts = SaveOptions {
            parallel: Some(parallel),
        };
        g.bench_function(label, |b| {
            b.iter(|| pkg.save_with(Vec::with_capacity(1 << 20), opts).unwrap())
        });
    }
    g.finish();
}

criterion_group!(benches, open, save);
criterion_main!(benches);
