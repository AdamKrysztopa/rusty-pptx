//! Parse the XML parts python-pptx parses at open, with retained trees, on 1..N workers;
//! report wall times, fallbacks to the exact parser and the heap the trees hold.
//!
//!     cargo run --release -p rusty-pptx-core --example xml_open -- \
//!         [--workers 1,2,4,8] [--repeat 30] [--label name] DECK.pptx
//!
//! `--only PREFIX` keeps the members whose name starts with PREFIX (`ppt/slides/slide` for the
//! slide members alone).
//!
//! Prints one JSON object per deck. `--once` reads the deck, parses its parts once
//! (`--no-parse`: does not) and exits holding them, for a peak-RSS measurement.

use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicIsize, Ordering};
use std::time::Instant;

use rusty_pptx_core::error::Result;
use rusty_pptx_core::xml::{Document, parse_many_with};

#[path = "../benches/support/deck.rs"]
mod deck;

struct Counting;

static LIVE: AtomicIsize = AtomicIsize::new(0);

// SAFETY: forwards to `System` unchanged; the counter is bookkeeping only.
unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, l: Layout) -> *mut u8 {
        LIVE.fetch_add(l.size() as isize, Ordering::Relaxed);
        unsafe { System.alloc(l) }
    }
    unsafe fn dealloc(&self, p: *mut u8, l: Layout) {
        LIVE.fetch_sub(l.size() as isize, Ordering::Relaxed);
        unsafe { System.dealloc(p, l) }
    }
    unsafe fn alloc_zeroed(&self, l: Layout) -> *mut u8 {
        LIVE.fetch_add(l.size() as isize, Ordering::Relaxed);
        unsafe { System.alloc_zeroed(l) }
    }
    unsafe fn realloc(&self, p: *mut u8, l: Layout, n: usize) -> *mut u8 {
        LIVE.fetch_add(n as isize - l.size() as isize, Ordering::Relaxed);
        unsafe { System.realloc(p, l, n) }
    }
}

#[global_allocator]
static ALLOC: Counting = Counting;

fn json_str(s: &str) -> String {
    let mut out = String::from('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn ms(samples: &mut [f64]) -> String {
    samples.sort_by(f64::total_cmp);
    let med = samples[samples.len() / 2];
    format!(
        "{{\"min\": {:.4}, \"median\": {:.4}, \"samples\": [{}]}}",
        samples[0],
        med,
        samples
            .iter()
            .map(|s| format!("{s:.4}"))
            .collect::<Vec<_>>()
            .join(", ")
    )
}

fn time(
    parts: &[&[u8]],
    workers: usize,
    repeat: usize,
    f: fn(&[u8]) -> Result<Document>,
) -> String {
    for _ in 0..3 {
        drop(parse_many_with(parts, workers, f));
    }
    let mut samples = Vec::with_capacity(repeat);
    for _ in 0..repeat {
        let t = Instant::now();
        let docs = parse_many_with(parts, workers, f);
        samples.push(t.elapsed().as_secs_f64() * 1e3);
        assert!(docs.iter().all(|d| d.is_ok()), "a part failed to parse");
        drop(docs);
    }
    ms(&mut samples)
}

fn heap(parts: &[&[u8]], f: fn(&[u8]) -> Result<Document>) -> isize {
    let before = LIVE.load(Ordering::Relaxed);
    let docs = parse_many_with(parts, 1, f);
    let after = LIVE.load(Ordering::Relaxed);
    drop(docs);
    after - before
}

fn main() {
    let mut workers = vec![1, 2, 4, 8];
    let mut repeat = 30;
    let mut label = None;
    let mut only: Option<String> = None;
    let mut once = None;
    let mut decks = Vec::new();
    let mut args = std::env::args().skip(1);
    while let Some(a) = args.next() {
        match a.as_str() {
            "--workers" => {
                workers = args
                    .next()
                    .expect("worker list")
                    .split(',')
                    .map(|w| w.parse().expect("worker count"))
                    .collect()
            }
            "--repeat" => repeat = args.next().expect("repeat").parse().expect("repeat"),
            "--label" => label = args.next(),
            "--only" => only = args.next(),
            "--once" => once = Some(true),
            "--no-parse" => once = Some(false),
            _ => decks.push(a),
        }
    }
    if let Some(parse) = once {
        let zip = std::fs::read(&decks[0]).expect("read deck");
        let owned = deck::registered_parts(&zip);
        let parts: Vec<&[u8]> = owned.iter().map(|(_, d)| d.as_slice()).collect();
        let docs = if parse {
            parse_many_with(&parts, workers[0], Document::parse)
        } else {
            Vec::new()
        };
        println!(
            "{{\"parts\": {}, \"documents\": {}}}",
            parts.len(),
            docs.len()
        );
        return;
    }
    for path in decks {
        let zip = std::fs::read(&path).expect("read deck");
        let mut open_ms = f64::MAX;
        let mut owned = Vec::new();
        for _ in 0..repeat.clamp(1, 10) {
            let t = Instant::now();
            owned = deck::registered_parts(&zip);
            if let Some(prefix) = &only {
                owned.retain(|(name, _)| {
                    name.starts_with(prefix.as_str()) && !name.ends_with(".rels")
                });
            }
            open_ms = open_ms.min(t.elapsed().as_secs_f64() * 1e3);
        }
        let parts: Vec<&[u8]> = owned.iter().map(|(_, d)| d.as_slice()).collect();
        let bytes: usize = parts.iter().map(|p| p.len()).sum();
        let fallbacks = parts
            .iter()
            .filter(|p| Document::parse_fast(p).is_none())
            .count();
        let heap_fast = heap(&parts, Document::parse);
        let heap_exact = heap(&parts, Document::parse_exact);
        let mut fast = Vec::new();
        let mut exact = Vec::new();
        for &w in &workers {
            fast.push(format!(
                "\"{w}\": {}",
                time(&parts, w, repeat, Document::parse)
            ));
            exact.push(format!(
                "\"{w}\": {}",
                time(&parts, w, repeat, Document::parse_exact)
            ));
        }
        let name = label.clone().unwrap_or_else(|| path.clone());
        println!(
            "{{\"deck\": {}, \"parts\": {}, \"xml_bytes\": {bytes}, \"fallbacks\": {fallbacks}, \
             \"read_inflate_ms\": {open_ms:.3}, \"heap_bytes\": {heap_fast}, \"heap_bytes_exact\": {heap_exact}, \
             \"fast_ms\": {{{}}}, \"exact_ms\": {{{}}}}}",
            json_str(&name),
            parts.len(),
            fast.join(", "),
            exact.join(", ")
        );
    }
}
