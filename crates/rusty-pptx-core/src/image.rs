//! Image recognition, metadata and extension mapping as python-pptx's `pptx.parts.image.Image` does with Pillow 13.0.0.
//!
//! Recognition, metadata and the extension map are separate steps, as upstream: `Image::from_blob`
//! decodes nothing, and every property replays what `PIL.Image.open` would have returned or raised.
//!
//! Formats python-pptx cannot store (anything Pillow recognises besides BMP, GIF, JPEG, PNG, TIFF and
//! WMF/EMF) come back as [`ImageError::Unsupported`] from [`Image::ext`], never from recognition.
//! Every plugin of Pillow's registry has its `_accept` and `_open` checks ported, in Pillow's order
//! after `Image.open` has loaded every plugin for a stream without a file name. WEBP, AVIF and ICO
//! depend on libwebp, libavif and a pixel decode that is not ported; DIV-030 lists how their outcomes
//! for corrupt files can differ.

mod bmp;
mod formats;
mod fp;
mod gif;
mod jpeg;
mod png;
mod scale;

pub use scale::{emu_size, native_size, sha1_hex, try_emu_size};
mod tiff;
mod tiff_tables;
mod wmf;

use std::io::{Read, Seek, SeekFrom};
use std::sync::OnceLock;

use fp::{Fail, R};

/// A DPI entry as Pillow stores it, with the Python type it has there.
#[derive(Clone, Debug, PartialEq)]
pub enum DpiValue {
    Int(i128),
    Float(f64),
    /// `PIL.TiffImagePlugin.IFDRational`; a zero denominator reads as NaN.
    Rational(i128, i128),
    Str(String),
    Bytes(Vec<u8>),
    Tuple(Vec<DpiValue>),
}

impl DpiValue {
    /// Python `float(str)` on the bytes; `None` when it raises.
    pub(crate) fn parse(s: &[u8]) -> Option<f64> {
        let text = std::str::from_utf8(s).ok()?;
        let t = text.trim_matches(|c: char| c.is_ascii_whitespace() || c == '\x0b');
        let bytes = t.as_bytes();
        let underscores_ok = !t.starts_with('_')
            && !t.ends_with('_')
            && bytes.windows(2).all(|w| {
                !(w[0] == b'_' && !w[1].is_ascii_digit() || w[1] == b'_' && !w[0].is_ascii_digit())
            });
        if !underscores_ok {
            return None;
        }
        t.replace('_', "").parse::<f64>().ok()
    }

    /// Python `float(value)`; `None` when it raises TypeError or ValueError.
    pub fn float(&self) -> Option<f64> {
        match self {
            DpiValue::Int(i) => Some(*i as f64),
            DpiValue::Float(f) => Some(*f),
            DpiValue::Rational(_, 0) => Some(f64::NAN),
            DpiValue::Rational(n, d) => Some(*n as f64 / *d as f64),
            DpiValue::Str(s) => DpiValue::parse(s.as_bytes()),
            DpiValue::Bytes(b) => DpiValue::parse(b),
            DpiValue::Tuple(_) => None,
        }
    }
}

/// `pil_image.info.get("dpi")`.
#[derive(Clone, Debug, PartialEq)]
pub enum RawDpi {
    Missing,
    /// Present but not a tuple (WMF, EMF with equal axes, a PNG text chunk named "dpi"):
    /// python-pptx falls back to 72.
    Single(DpiValue),
    Pair(DpiValue, DpiValue),
}

impl RawDpi {
    pub(crate) fn pair(a: f64, b: f64) -> RawDpi {
        RawDpi::Pair(DpiValue::Float(a), DpiValue::Float(b))
    }

    pub(crate) fn ints(a: i128, b: i128) -> RawDpi {
        RawDpi::Pair(DpiValue::Int(a), DpiValue::Int(b))
    }
}

/// One side of an image as Pillow reports it; only an IM header gives a float.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Px {
    Int(i64),
    Float(f64),
}

impl std::fmt::Display for Px {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Px::Int(v) => write!(f, "{v}"),
            Px::Float(v) => f.write_str(&crate::py::py_float_str(*v)),
        }
    }
}

/// What `PIL.Image.open(BytesIO(blob))` reports.
#[derive(Clone, Debug, PartialEq)]
pub struct Probe {
    /// Pillow's `format`, e.g. `"PNG"`; an MPO JPEG is `"MPO"`.
    pub format: &'static str,
    pub size: (Px, Px),
    pub dpi: RawDpi,
    /// Pillow would emit a `DecompressionBombWarning`.
    pub bomb_warning: bool,
}

impl Probe {
    /// `max(1, width) * max(1, height)` as the bomb warning's message prints it.
    pub fn pixels_text(&self) -> String {
        fp::pixels(&self.size.0.into(), &self.size.1.into())
            .map(|pixels| pixels.text())
            .unwrap_or_default()
    }
}

/// An exception python-pptx lets through, or the unsupported-format `ValueError`.
#[derive(Clone, Debug, PartialEq)]
pub enum ImageError {
    /// `PIL.UnidentifiedImageError` (an `OSError`).
    Unidentified,
    /// `ValueError` from `Image.ext`.
    Unsupported { format: String },
    /// Any other exception `Image.open` raised, by Python class name.
    Raised {
        exception: &'static str,
        message: String,
    },
}

impl ImageError {
    pub fn exception(&self) -> &str {
        match self {
            ImageError::Unidentified => "UnidentifiedImageError",
            ImageError::Unsupported { .. } => "ValueError",
            ImageError::Raised { exception, .. } => exception,
        }
    }

    /// The exception message; Pillow's own `cannot identify image file <...>` carries an object address.
    pub fn message(&self) -> String {
        match self {
            ImageError::Unidentified => "cannot identify image file".to_owned(),
            ImageError::Unsupported { format } => format!(
                "unsupported image format, expected one of: dict_keys(['BMP', 'GIF', 'JPEG', 'PNG', 'TIFF', 'WMF']), got '{format}'"
            ),
            ImageError::Raised { message, .. } => message.clone(),
        }
    }
}

impl std::fmt::Display for ImageError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message())
    }
}

impl std::error::Error for ImageError {}

pub(crate) struct Opened {
    format: &'static str,
    size: (i128, i128),
    /// Decimal digits of dimensions beyond `i128` (a saturated `size` stands in for sign checks).
    huge: Option<(String, String)>,
    /// An IM size with a float in it; `size` is then unused.
    numbers: Option<(Number, Number)>,
    mode_ok: bool,
    dpi: RawDpi,
    stub: bool,
    bomb_warning: bool,
}

impl Opened {
    pub(crate) fn new(
        format: &'static str,
        size: (i128, i128),
        mode_ok: bool,
        dpi: RawDpi,
    ) -> Self {
        Opened {
            format,
            size,
            huge: None,
            numbers: None,
            mode_ok,
            dpi,
            stub: false,
            bomb_warning: false,
        }
    }

    pub(crate) fn with_huge(mut self, digits: Option<(String, String)>) -> Self {
        self.huge = digits;
        self
    }

    pub(crate) fn with_numbers(mut self, width: Number, height: Number) -> Self {
        self.numbers = Some((width, height));
        self
    }

    pub(crate) fn set_mode_ok(&mut self, ok: bool) {
        self.mode_ok = ok;
    }

    pub(crate) fn named(mut self, format: &'static str) -> Self {
        self.format = format;
        self
    }

    pub(crate) fn stub(mut self) -> Self {
        self.stub = true;
        self
    }

    pub(crate) fn with_warning(mut self, warn: bool) -> Self {
        self.bomb_warning = warn;
        self
    }
}

struct Plugin {
    accept: Option<fn(&[u8]) -> bool>,
    open: fn(&[u8]) -> R<Opened>,
}

use formats::util::Number;
use formats::{
    avif, blp, dds, eps, fits, icns, ico, j2k, legacy, misc, msp, pcx, ppm, psd, qoi, sgi, stubs,
    sun, tga, webp, xbm, xpm,
};

/// Pillow's `Image.ID` once every plugin is loaded, in registration order.
static PLUGINS: &[Plugin] = &[
    Plugin {
        accept: Some(bmp::accept),
        open: bmp::open_bmp,
    },
    Plugin {
        accept: Some(bmp::dib_accept),
        open: bmp::open_dib,
    },
    Plugin {
        accept: Some(gif::accept),
        open: gif::open,
    },
    Plugin {
        accept: Some(jpeg::accept),
        open: jpeg::open,
    },
    Plugin {
        accept: Some(ppm::accept),
        open: ppm::open,
    },
    Plugin {
        accept: Some(png::accept),
        open: png::open,
    },
    Plugin {
        accept: Some(avif::accept),
        open: avif::open,
    },
    Plugin {
        accept: Some(blp::accept),
        open: blp::open,
    },
    Plugin {
        accept: Some(stubs::bufr_accept),
        open: |_| stubs::open_stub("BUFR"),
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"\0\0\x02\0")),
        open: ico::cur_open,
    },
    Plugin {
        accept: Some(pcx::accept),
        open: pcx::open,
    },
    Plugin {
        accept: Some(pcx::dcx_accept),
        open: pcx::dcx_open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"DDS ")),
        open: dds::open,
    },
    Plugin {
        accept: Some(eps::accept),
        open: eps::open,
    },
    Plugin {
        accept: Some(fits::accept),
        open: fits::open,
    },
    Plugin {
        accept: Some(misc::fli_accept),
        open: misc::fli_open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"FTEX")),
        open: misc::ftex_open,
    },
    Plugin {
        accept: Some(misc::gbr_accept),
        open: misc::gbr_open,
    },
    Plugin {
        accept: Some(stubs::grib_accept),
        open: |_| stubs::open_stub("GRIB"),
    },
    Plugin {
        accept: Some(stubs::hdf5_accept),
        open: |_| stubs::open_stub("HDF5"),
    },
    Plugin {
        accept: Some(j2k::accept),
        open: j2k::open,
    },
    Plugin {
        accept: Some(icns::accept),
        open: icns::open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"\0\0\x01\0")),
        open: ico::ico_open,
    },
    Plugin {
        accept: None,
        open: legacy::im_open,
    },
    Plugin {
        accept: None,
        open: legacy::imt_open,
    },
    Plugin {
        accept: None,
        open: legacy::iptc_open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"\0\0\0\0\0\0\0\x04")),
        open: misc::mcidas_open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"\0\0\x01\xb3")),
        open: misc::mpeg_open,
    },
    Plugin {
        accept: Some(tiff::accept),
        open: tiff::open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"DanM") || p.starts_with(b"LinS")),
        open: msp::open,
    },
    Plugin {
        accept: None,
        open: legacy::pcd_open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"\x80\xe8\0\0")),
        open: misc::pixar_open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"8BPS")),
        open: psd::open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"qoif")),
        open: qoi::open,
    },
    Plugin {
        accept: Some(sgi::accept),
        open: sgi::open,
    },
    Plugin {
        accept: None,
        open: legacy::spider_open,
    },
    Plugin {
        accept: Some(sun::accept),
        open: sun::open,
    },
    Plugin {
        accept: None,
        open: tga::open,
    },
    Plugin {
        accept: Some(webp::accept),
        open: webp::open,
    },
    Plugin {
        accept: Some(wmf::accept),
        open: wmf::open,
    },
    Plugin {
        accept: Some(xbm::accept),
        open: xbm::open,
    },
    Plugin {
        accept: Some(xpm::accept),
        open: xpm::open,
    },
    Plugin {
        accept: Some(|p| p.starts_with(b"P7 332")),
        open: misc::xvthumb_open,
    },
];

/// `PIL.Image.open(BytesIO(blob))` followed by reading `format`, `size` and `info["dpi"]`.
pub fn probe(blob: &[u8]) -> Result<Probe, ImageError> {
    let prefix = &blob[..blob.len().min(16)];
    for plugin in PLUGINS {
        if plugin.accept.is_some_and(|accept| !accept(prefix)) {
            continue;
        }
        let opened = match (plugin.open)(blob) {
            Ok(o) => o,
            Err(Fail::Skip) => continue,
            Err(Fail::Raise { exc, msg }) => {
                return Err(ImageError::Raised {
                    exception: exc,
                    message: msg,
                });
            }
        };
        let (w, h) = opened.size;
        let smallest = w.min(h);
        let rejected = match &opened.numbers {
            Some((w, h)) => Number::smallest_at_most_zero(&[w.clone(), h.clone()]),
            None if opened.stub && crate::py::python_minor() >= 10 => smallest < 0,
            None => smallest <= 0,
        };
        if !opened.mode_ok || rejected {
            continue;
        }
        let bomb = match &opened.numbers {
            Some((w, h)) => fp::bomb_check_numbers(w, h),
            None => fp::bomb_check(opened.size, opened.huge.as_ref(), false),
        }
        .map_err(|f| match f {
            Fail::Raise { exc, msg } => ImageError::Raised {
                exception: exc,
                message: msg,
            },
            Fail::Skip => ImageError::Unidentified,
        })?;
        let int = |v: i128| Px::Int(i64::try_from(v).unwrap_or(i64::MAX));
        return Ok(Probe {
            format: opened.format,
            size: match &opened.numbers {
                Some((w, h)) => (w.px(), h.px()),
                None => (int(w), int(h)),
            },
            dpi: opened.dpi,
            bomb_warning: opened.bomb_warning || bomb,
        });
    }
    Err(ImageError::Unidentified)
}

/// Python `int(round(float(dpi)))` bounded to `1..=2048`, else 72.
fn int_dpi(v: &DpiValue) -> Result<u32, ImageError> {
    let Some(f) = v.float() else { return Ok(72) };
    if f.is_nan() {
        return Ok(72);
    }
    if f.is_infinite() {
        return Err(ImageError::Raised {
            exception: "OverflowError",
            message: "cannot convert float infinity to integer".to_owned(),
        });
    }
    let r = f.round_ties_even();
    Ok(if (1.0..=2048.0).contains(&r) {
        r as u32
    } else {
        72
    })
}

/// `pptx.parts.image.Image`: an immutable blob whose properties are decoded on first use.
#[derive(Debug)]
pub struct Image {
    blob: Vec<u8>,
    filename: Option<String>,
    props: OnceLock<Result<Probe, ImageError>>,
}

impl Image {
    pub fn from_blob(blob: Vec<u8>, filename: Option<String>) -> Image {
        Image {
            blob,
            filename,
            props: OnceLock::new(),
        }
    }

    /// `Image.from_file(str)`: the file name is the path's basename.
    pub fn from_path(path: &str) -> std::io::Result<Image> {
        let blob = std::fs::read(path)?;
        let base = path
            .rsplit(['/', if cfg!(windows) { '\\' } else { '/' }])
            .next()
            .unwrap_or(path);
        Ok(Image::from_blob(blob, Some(base.to_owned())))
    }

    /// `Image.from_file(file_like)`: rewinds, reads everything, keeps no file name.
    pub fn from_reader(mut reader: impl Read + Seek) -> std::io::Result<Image> {
        reader.seek(SeekFrom::Start(0))?;
        let mut blob = Vec::new();
        reader.read_to_end(&mut blob)?;
        Ok(Image::from_blob(blob, None))
    }

    pub fn blob(&self) -> &[u8] {
        &self.blob
    }

    pub fn filename(&self) -> Option<&str> {
        self.filename.as_deref()
    }

    pub fn probe(&self) -> Result<&Probe, &ImageError> {
        self.props.get_or_init(|| probe(&self.blob)).as_ref()
    }

    /// Canonical extension; `WMF` covers EMF too.
    pub fn ext(&self) -> Result<&'static str, ImageError> {
        let probe = self.probe().map_err(Clone::clone)?;
        Ok(match probe.format {
            "BMP" => "bmp",
            "GIF" => "gif",
            "JPEG" => "jpg",
            "PNG" => "png",
            "TIFF" => "tiff",
            "WMF" => "wmf",
            other => {
                return Err(ImageError::Unsupported {
                    format: other.to_owned(),
                });
            }
        })
    }

    pub fn content_type(&self) -> Result<&'static str, ImageError> {
        Ok(match self.ext()? {
            "bmp" => "image/bmp",
            "gif" => "image/gif",
            "jpg" => "image/jpeg",
            "png" => "image/png",
            "tiff" => "image/tiff",
            _ => "image/x-wmf",
        })
    }

    /// `(width, height)` in pixels.
    pub fn size(&self) -> Result<(Px, Px), ImageError> {
        self.probe().map(|p| p.size).map_err(Clone::clone)
    }

    /// `(horz_dpi, vert_dpi)`, defaulting to 72 per upstream's `int_dpi` rules.
    pub fn dpi(&self) -> Result<(u32, u32), ImageError> {
        match &self.probe().map_err(Clone::clone)?.dpi {
            RawDpi::Pair(h, v) => Ok((int_dpi(h)?, int_dpi(v)?)),
            RawDpi::Missing | RawDpi::Single(_) => Ok((72, 72)),
        }
    }
}

#[cfg(test)]
mod tests;
