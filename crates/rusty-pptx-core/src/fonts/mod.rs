//! Font measurement for `TextFrame.fit_text`.

mod bytes;
mod cff;
mod cff_interp;
mod cmap;
mod files;
mod fit;
mod metrics;
mod png;
mod psnames;
mod sbit;
mod sfnt;

pub use files::{
    FontFileError, FontKey, fallback_directories, find_by_file_name, os_x_font_directories,
    read_key, windows_font_directories,
};
pub use fit::{
    Depth, FitError, Measure, Words, best_fit, best_fit_font_size, find_max, load_font,
    load_shared_font, load_shared_fractional_font, pixel_size,
};
pub use metrics::{BBox, Font, FontError, SizedFont};
