//! Limits of a FAST parse. Going over one is an error, never a diagnostic.

pub use crate::opc::zipio::MAX_ARCHIVE_BYTES;

/// Nested `p:grpSp` levels below a slide's shape tree.
pub const MAX_GROUP_DEPTH: usize = 64;

/// `c:lvl` levels of a multi-level category axis.
pub const MAX_CATEGORY_LEVELS: usize = 64;

/// `c:ptCount` of one chart cache, checked before anything is sized by it.
pub const MAX_CHART_POINTS: usize = 1_000_000;
