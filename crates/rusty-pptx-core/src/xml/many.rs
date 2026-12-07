//! Parsing a package's XML parts on a few scoped threads (no pool outlives the call, so the
//! process stays fork-safe). Workers take parts largest first from a shared cursor.

use std::sync::OnceLock;
use std::sync::atomic::{AtomicUsize, Ordering};

use super::Document;
use crate::error::Result;

/// Fewer parts than this are parsed on the calling thread: spawning costs more than it saves.
pub const PARALLEL_MIN_PARTS: usize = 32;

/// The worker count to give [`parse_many`] when the caller has no preference: the machine's
/// performance cores (efficiency cores do not speed a parse up), else its parallelism.
pub fn default_parse_workers() -> usize {
    #[cfg(test)]
    if test_trace::current().is_some() {
        return 8;
    }
    static N: OnceLock<usize> = OnceLock::new();
    *N.get_or_init(|| {
        let available = std::thread::available_parallelism().map_or(1, |n| n.get());
        workers_for(super::cores::performance_cores(), available)
    })
}

fn workers_for(performance_cores: Option<usize>, available: usize) -> usize {
    performance_cores
        .filter(|&n| n > 0)
        .unwrap_or(available)
        .max(1)
}

/// [`Document::parse`] of every part, results in input order.
pub fn parse_many(parts: &[&[u8]], workers: usize) -> Vec<Result<Document>> {
    parse_many_with(parts, workers, Document::parse)
}

#[doc(hidden)]
pub fn parse_many_with(
    parts: &[&[u8]],
    workers: usize,
    parse: fn(&[u8]) -> Result<Document>,
) -> Vec<Result<Document>> {
    map_largest_first(
        parts,
        workers,
        PARALLEL_MIN_PARTS,
        |p| p.len(),
        |p| parse(p),
    )
}

thread_local! {
    static IN_WORKER: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// Marks the current thread as a scheduler worker until dropped, also when `f` unwinds.
struct WorkerMark;

impl WorkerMark {
    fn enter() -> Self {
        IN_WORKER.with(|c| c.set(true));
        WorkerMark
    }
}

impl Drop for WorkerMark {
    fn drop(&mut self) {
        IN_WORKER.with(|c| c.set(false));
    }
}

/// The one scheduler: `f` over `items` on up to `workers` scoped threads, heaviest item first
/// from a shared cursor, results in input order. Fewer than `min_items` items, or one worker,
/// run on the calling thread, and so does a call made from inside a worker, so nested calls
/// never run more than the policy's workers in all. A panic in `f` resumes on the caller.
pub fn map_largest_first<T: Sync, R: Send>(
    items: &[T],
    workers: usize,
    min_items: usize,
    weight: impl Fn(&T) -> usize,
    f: impl Fn(&T) -> R + Sync,
) -> Vec<R> {
    map_largest_first_with_state(items, workers, min_items, weight, || (), |_, item| f(item))
}

/// The same scheduler with scratch state owned by each worker, including a serial caller.
pub(crate) fn map_largest_first_with_state<T: Sync, S, R: Send>(
    items: &[T],
    workers: usize,
    min_items: usize,
    weight: impl Fn(&T) -> usize,
    init: impl Fn() -> S + Sync,
    f: impl Fn(&mut S, &T) -> R + Sync,
) -> Vec<R> {
    let workers = workers.clamp(1, items.len().max(1));
    if workers == 1 || items.len() < min_items.max(2) || IN_WORKER.with(|c| c.get()) {
        let mut state = init();
        return items.iter().map(|item| f(&mut state, item)).collect();
    }
    let mut order: Vec<usize> = (0..items.len()).collect();
    order.sort_by_key(|&i| std::cmp::Reverse(weight(&items[i])));
    let next = AtomicUsize::new(0);
    let (order, init, f) = (&order, &init, &f);
    #[cfg(test)]
    let trace = test_trace::current();
    let done: Vec<Vec<(usize, R)>> = std::thread::scope(|s| {
        let handles: Vec<_> = (0..workers)
            .map(|_| {
                s.spawn(|| {
                    #[cfg(test)]
                    test_trace::start_worker(trace.clone());
                    let _mark = WorkerMark::enter();
                    let mut state = init();
                    let mut out = Vec::new();
                    loop {
                        let k = next.fetch_add(1, Ordering::Relaxed);
                        let Some(&i) = order.get(k) else { break };
                        out.push((i, f(&mut state, &items[i])));
                    }
                    out
                })
            })
            .collect();
        handles
            .into_iter()
            .map(|h| h.join().unwrap_or_else(|e| std::panic::resume_unwind(e)))
            .collect()
    });
    let mut slots: Vec<Option<R>> = (0..items.len()).map(|_| None).collect();
    for (i, r) in done.into_iter().flatten() {
        slots[i] = Some(r);
    }
    slots
        .into_iter()
        .map(|r| r.expect("every item was mapped"))
        .collect()
}

#[cfg(test)]
pub(crate) mod test_trace;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn results_keep_input_order_on_every_worker_count() {
        let owned: Vec<Vec<u8>> = (0..100)
            .map(|i| {
                if i % 17 == 3 {
                    b"<bad>".to_vec()
                } else {
                    format!("<r n='{i}'>{}</r>", "x".repeat(i * 7 % 300)).into_bytes()
                }
            })
            .collect();
        let parts: Vec<&[u8]> = owned.iter().map(Vec::as_slice).collect();
        let serial: Vec<String> = parse_many(&parts, 1)
            .into_iter()
            .map(|r| format!("{:?}", r.map(|d| d.to_bytes())))
            .collect();
        for w in [2, 3, 4, 8, 64] {
            let got: Vec<String> = parse_many(&parts, w)
                .into_iter()
                .map(|r| format!("{:?}", r.map(|d| d.to_bytes())))
                .collect();
            assert_eq!(got, serial, "{w} workers");
        }
        assert!(serial[3].starts_with("Err"));
    }

    #[test]
    fn the_generic_scheduler_keeps_order_and_never_exceeds_its_workers() {
        let items: Vec<usize> = (0..200).collect();
        for workers in [1, 2, 3, 8] {
            let seen = std::sync::Mutex::new(std::collections::HashSet::new());
            let got = map_largest_first(
                &items,
                workers,
                2,
                |&i| i % 11,
                |&i| {
                    seen.lock().unwrap().insert(std::thread::current().id());
                    i * 3
                },
            );
            assert_eq!(got, items.iter().map(|i| i * 3).collect::<Vec<_>>());
            assert!(seen.lock().unwrap().len() <= workers, "{workers} workers");
        }
        let main = std::thread::current().id();
        let below = map_largest_first(&items[..5], 8, 6, |_| 1, |_| std::thread::current().id());
        assert!(
            below.iter().all(|&t| t == main),
            "below min_items runs inline"
        );
    }

    static ACTIVE: AtomicUsize = AtomicUsize::new(0);
    static PEAK: AtomicUsize = AtomicUsize::new(0);

    fn slow_parse(bytes: &[u8]) -> Result<Document> {
        let now = ACTIVE.fetch_add(1, Ordering::SeqCst) + 1;
        PEAK.fetch_max(now, Ordering::SeqCst);
        std::thread::sleep(std::time::Duration::from_millis(3));
        let doc = Document::parse(bytes);
        ACTIVE.fetch_sub(1, Ordering::SeqCst);
        doc
    }

    #[test]
    #[cfg_attr(miri, ignore = "sleeps")]
    fn nested_parse_many_respects_worker_budget() {
        const BUDGET: usize = 4;
        let parts: Vec<&[u8]> = vec![b"<r/>"; 2 * PARALLEL_MIN_PARTS];
        let start = std::sync::Barrier::new(BUDGET);
        let outer: Vec<usize> = (0..BUDGET).collect();
        let results = map_largest_first(
            &outer,
            BUDGET,
            2,
            |_| 1,
            |_| {
                start.wait();
                parse_many_with(&parts, BUDGET, slow_parse)
            },
        );
        assert!(results.iter().flatten().all(|r| r.is_ok()));
        let peak = PEAK.load(Ordering::SeqCst);
        assert!(
            peak <= BUDGET,
            "{peak} parsers at once for a budget of {BUDGET}"
        );
    }

    #[test]
    fn worker_defaults_fall_back_when_the_query_gives_nothing() {
        assert_eq!(workers_for(Some(8), 12), 8);
        assert_eq!(workers_for(Some(0), 12), 12);
        assert_eq!(workers_for(None, 6), 6);
        assert_eq!(workers_for(None, 0), 1);
        assert_eq!(count_from_sysctl("8\n"), Some(8));
        assert_eq!(count_from_sysctl(""), None);
        assert_eq!(count_from_sysctl("sysctl: unknown oid"), None);
    }

    fn count_from_sysctl(stdout: &str) -> Option<usize> {
        stdout.trim().parse().ok()
    }

    #[test]
    #[cfg_attr(miri, ignore = "spawns a process")]
    fn default_workers_follow_performance_cores() {
        let available = std::thread::available_parallelism().map_or(1, |n| n.get());
        let workers = default_parse_workers();
        assert!((1..=available.max(workers)).contains(&workers));
        #[cfg(not(target_os = "macos"))]
        assert_eq!(workers, available);
        #[cfg(target_os = "macos")]
        {
            let perf = std::process::Command::new("sysctl")
                .args(["-n", "hw.perflevel0.physicalcpu"])
                .output()
                .ok()
                .and_then(|o| count_from_sysctl(&String::from_utf8_lossy(&o.stdout)));
            match perf {
                Some(n) if n > 0 => assert_eq!(workers, n),
                _ => eprintln!("sysctl unavailable: native probe not compared"),
            }
        }
    }
}
