//! A full parse of a deck into plain Rust values: slides, shapes, text, tables, charts, notes,
//! core properties, parts and relationships. No Python lives here; a binding turns the
//! [`model::DeckModel`] into objects.

mod bullet;
mod chart;
mod chart_export;
mod ctx;
mod export;
mod extract;
mod inventory;
mod json;
mod lean;
mod media;
mod mirror_json;
mod props;
mod root;
mod search;
mod sections;
mod shape;
mod table;
mod text;

pub mod budget;
pub mod diff;
pub mod edit;
pub mod edit_props;
pub mod model;
mod names;
pub mod slides;
pub mod source;
pub mod template;

#[cfg(test)]
mod diff_tests;
#[cfg(test)]
mod edit_tests;
#[cfg(test)]
mod export_tests;
#[cfg(test)]
mod inventory_tests;
#[cfg(test)]
mod media_tests;
#[cfg(test)]
mod tests;

pub use chart_export::{ChartDataModel, ChartNumberFormatModel, extract_charts};
pub use ctx::FastError;
pub use export::{SlideTextModel, extract_text, to_markdown};
pub use extract::{ExtractOptions, extract, extract_with_options};
pub use json::{MAX_INDENT, SCHEMA_VERSION};
pub use lean::{LeanIndex, read as read_lean};
pub use media::{MAX_EXTRACT_BYTES, MediaError};
pub use root::{member_name, metadata, read_part, thumbnail};
pub use search::{HitModel, Matcher, PatternError, REGEX_BUILT, search};
pub use source::{Lookup, RelInfo, RelTarget, Source};
