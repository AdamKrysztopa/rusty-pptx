use std::cell::RefCell;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

#[derive(Default)]
pub(crate) struct Trace {
    workers: AtomicUsize,
    compressors: AtomicUsize,
}

thread_local! {
    static ACTIVE: RefCell<Option<Arc<Trace>>> = const { RefCell::new(None) };
}

pub(crate) fn current() -> Option<Arc<Trace>> {
    ACTIVE.with(|active| active.borrow().clone())
}

pub(crate) fn start_worker(trace: Option<Arc<Trace>>) {
    if let Some(trace) = &trace {
        trace.workers.fetch_add(1, Ordering::Relaxed);
    }
    ACTIVE.set(trace);
}

pub(crate) fn initialize_compressor() {
    if let Some(trace) = current() {
        trace.compressors.fetch_add(1, Ordering::Relaxed);
    }
}

impl Trace {
    /// Observe only the caller and its workers, with eight available workers on any host.
    pub(crate) fn observe<T>(run: impl FnOnce() -> T) -> (T, Arc<Self>) {
        struct Restore(Option<Arc<Trace>>);
        impl Drop for Restore {
            fn drop(&mut self) {
                ACTIVE.set(self.0.take());
            }
        }

        let trace = Arc::new(Self::default());
        let _restore = Restore(ACTIVE.replace(Some(Arc::clone(&trace))));
        (run(), trace)
    }

    pub(crate) fn workers(&self) -> usize {
        self.workers.load(Ordering::Relaxed)
    }

    pub(crate) fn compressors(&self) -> usize {
        self.compressors.load(Ordering::Relaxed)
    }
}
