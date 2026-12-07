pub mod action;
pub mod chart;
pub mod coreprops;
pub mod dml;
pub mod embedded;
pub mod enums;
pub mod error;
pub mod fast;
pub mod fonts;
pub mod image;
pub mod media;
pub mod opc;
pub mod oxml;
pub mod presentation;
pub mod py;
mod py_printable;
pub mod shapes;
pub mod slide;
pub mod table;
pub mod text;
pub mod xml;

pub use py::py_float_str;

pub const VERSION: &str = env!("CARGO_PKG_VERSION");

#[cfg(test)]
mod tests {
    use super::VERSION;

    #[test]
    fn version_is_semver_triplet() {
        let parts: Vec<&str> = VERSION.split('.').collect();
        assert_eq!(parts.len(), 3);
        assert!(parts.iter().all(|p| p.parse::<u32>().is_ok()));
    }

    #[test]
    fn version_matches_cargo_package_metadata() {
        assert_eq!(VERSION, env!("CARGO_PKG_VERSION"));
    }
}
