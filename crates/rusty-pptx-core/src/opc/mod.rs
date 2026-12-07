//! The OPC package layer: reading a package (ZIP or extracted directory) into parts and
//! relationships, the part graph, part states, and writing the reachable graph back.

pub mod constants;
pub mod content_types;
mod lzma;
pub mod oxml;
pub mod package;
pub mod packuri;
pub mod part;
pub mod pyformat;
pub mod rels;
pub mod zipio;
mod zstd;

#[cfg(test)]
mod tests;

pub use package::{
    Census, Hold, LoadHook, OpenOptions, Owner, Package, RelRef, SaveMember, SaveOptions, SavePlan,
    Warnings,
};
pub use packuri::PackUri;
pub use part::{Blob, DefaultRegistry, Part, PartBody, PartId, PartKind, PartRegistry};
pub use rels::{DictSlots, Rel, RelLazy, Rels, Target};
pub use zipio::{Overlap, Seek, Ties, ZipMode};
#[cfg(feature = "test-hooks")]
pub use zstd::force_huffman_dispatch;
