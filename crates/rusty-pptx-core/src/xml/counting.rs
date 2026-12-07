//! A thread-local counting allocator for the unit tests of this module tree. Only allocations
//! that succeed are counted: a test asking for an impossible size (T12's `MemoryError` cases)
//! must not overflow the counters.

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

thread_local! {
    static LIVE: Cell<isize> = const { Cell::new(0) };
    static TOTAL: Cell<usize> = const { Cell::new(0) };
}

/// Bytes the calling thread holds.
pub(crate) fn live() -> isize {
    LIVE.with(|c| c.get())
}

/// Bytes the calling thread has asked for so far, frees not subtracted.
pub(crate) fn total() -> usize {
    TOTAL.with(|c| c.get())
}

fn add(live: isize, total: usize) {
    let _ = LIVE.try_with(|c| c.set(c.get() + live));
    let _ = TOTAL.try_with(|c| c.set(c.get() + total));
}

struct Counting;

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, l: Layout) -> *mut u8 {
        let p = unsafe { System.alloc(l) };
        if !p.is_null() {
            add(l.size() as isize, l.size());
        }
        p
    }
    unsafe fn dealloc(&self, p: *mut u8, l: Layout) {
        add(-(l.size() as isize), 0);
        unsafe { System.dealloc(p, l) }
    }
    unsafe fn alloc_zeroed(&self, l: Layout) -> *mut u8 {
        let p = unsafe { System.alloc_zeroed(l) };
        if !p.is_null() {
            add(l.size() as isize, l.size());
        }
        p
    }
    unsafe fn realloc(&self, p: *mut u8, l: Layout, n: usize) -> *mut u8 {
        let q = unsafe { System.realloc(p, l, n) };
        if !q.is_null() {
            add(n as isize - l.size() as isize, n);
        }
        q
    }
}

#[global_allocator]
static ALLOC: Counting = Counting;
