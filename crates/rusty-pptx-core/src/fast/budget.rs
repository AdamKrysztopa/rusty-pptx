//! Limits of a FAST parse. Going over one is an error, never a diagnostic.

pub use crate::opc::zipio::MAX_ARCHIVE_BYTES;

use super::ctx::FastError;

/// The most one JSON export writes. A bullet or chart title shared by many paragraphs or
/// charts is written at each, so the input's own limits do not bound the output.
pub const MAX_JSON_BYTES: usize = MAX_ARCHIVE_BYTES;

/// The output of a JSON writer. Every append goes through it, so the vector never grows past
/// the budget, neither in length nor in capacity.
pub(super) struct Bounded<'a> {
    out: &'a mut Vec<u8>,
    start: usize,
    max_bytes: usize,
    over: bool,
}

impl<'a> Bounded<'a> {
    pub fn new(out: &'a mut Vec<u8>, max_bytes: usize) -> Self {
        let start = out.len();
        Bounded {
            out,
            start,
            max_bytes,
            over: false,
        }
    }

    /// Something did not fit: nothing more is written, and a walk may stop.
    pub fn over(&self) -> bool {
        self.over
    }

    fn room(&mut self, more: usize) -> bool {
        let end = self.start.saturating_add(self.max_bytes);
        if self.over || more > end - self.out.len() {
            self.over = true;
            return false;
        }
        let needed = self.out.len() + more;
        if needed > self.out.capacity() {
            let grown = self.out.capacity().saturating_mul(2).clamp(needed, end);
            self.out.reserve_exact(grown - self.out.len());
        }
        true
    }

    pub fn put(&mut self, bytes: &[u8]) {
        if self.room(bytes.len()) {
            self.out.extend_from_slice(bytes);
        }
    }

    pub fn push(&mut self, byte: u8) {
        if self.room(1) {
            self.out.push(byte);
        }
    }

    pub fn spaces(&mut self, count: usize) {
        if self.room(count) {
            self.out.resize(self.out.len() + count, b' ');
        }
    }

    pub fn last(&self) -> Option<u8> {
        self.out.last().copied()
    }

    /// Over the budget it is an error, and the vector holds what it held before.
    pub fn finish(self) -> Result<(), FastError> {
        if self.over {
            self.out.truncate(self.start);
            return Err(FastError::Budget(format!(
                "the JSON output is over {} bytes",
                self.max_bytes
            )));
        }
        Ok(())
    }
}

impl std::fmt::Write for Bounded<'_> {
    fn write_str(&mut self, text: &str) -> std::fmt::Result {
        self.put(text.as_bytes());
        Ok(())
    }
}

/// Nested `p:grpSp` levels below a slide's shape tree.
pub const MAX_GROUP_DEPTH: usize = 64;

/// `c:lvl` levels of a multi-level category axis.
pub const MAX_CATEGORY_LEVELS: usize = 64;

/// `c:ptCount` of one chart cache, checked before anything is sized by it.
pub const MAX_CHART_POINTS: usize = 1_000_000;
