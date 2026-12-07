//! XA-03: after every name is dropped, the table gives its memory back, whatever the peak was.
//!
//! This file is its own test binary, so no other test holds a name while the allocator is read.

use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicIsize, Ordering};

use rusty_pptx_core::xml::Atom;

struct Counting;

static LIVE: AtomicIsize = AtomicIsize::new(0);

// SAFETY: forwards to the system allocator and only counts.
unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        LIVE.fetch_add(layout.size() as isize, Ordering::Relaxed);
        unsafe { System.alloc(layout) }
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        LIVE.fetch_sub(layout.size() as isize, Ordering::Relaxed);
        unsafe { System.dealloc(ptr, layout) }
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        LIVE.fetch_add(
            new_size as isize - layout.size() as isize,
            Ordering::Relaxed,
        );
        unsafe { System.realloc(ptr, layout, new_size) }
    }
}

#[global_allocator]
static ALLOCATOR: Counting = Counting;

fn batch(count: usize, round: usize) {
    let atoms: Vec<Atom> = (0..count)
        .map(|i| Atom::new(&format!("floor-{round}-name-{i:07}")))
        .collect();
    assert_eq!(atoms.len(), count);
}

#[test]
fn the_table_returns_to_its_floor_after_each_peak() {
    batch(64, 0);
    let floor = LIVE.load(Ordering::Relaxed);
    for (round, count) in [1_024, 4_096, 16_384, 65_536, 65_536]
        .into_iter()
        .enumerate()
    {
        batch(count, round + 1);
        let kept = LIVE.load(Ordering::Relaxed) - floor;
        assert!(
            kept < 16 * 1024,
            "{kept} bytes still allocated after dropping {count} names"
        );
    }
}
