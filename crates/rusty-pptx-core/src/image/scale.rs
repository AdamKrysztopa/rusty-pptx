//! SHA-1 and native size of an image blob, as `pptx.parts.image` computes them.

use super::{Image, ImageError, Px};

const EMU_PER_INCH: u128 = 914_400;

/// `hashlib.sha1(blob).hexdigest()`.
pub fn sha1_hex(blob: &[u8]) -> String {
    let mut state: [u32; 5] = [
        0x6745_2301,
        0xEFCD_AB89,
        0x98BA_DCFE,
        0x1032_5476,
        0xC3D2_E1F0,
    ];
    let (blocks, rest) = blob.as_chunks::<64>();
    for block in blocks {
        compress(&mut state, block);
    }
    let mut last = [0u8; 128];
    last[..rest.len()].copy_from_slice(rest);
    last[rest.len()] = 0x80;
    let used = if rest.len() < 56 { 64 } else { 128 };
    last[used - 8..used].copy_from_slice(&((blob.len() as u64) << 3).to_be_bytes());
    for block in last[..used].as_chunks::<64>().0 {
        compress(&mut state, block);
    }
    state.iter().map(|word| format!("{word:08x}")).collect()
}

fn compress(state: &mut [u32; 5], block: &[u8; 64]) {
    let mut w = [0u32; 80];
    for (slot, word) in w.iter_mut().zip(block.as_chunks::<4>().0) {
        *slot = u32::from_be_bytes(*word);
    }
    for i in 16..80 {
        w[i] = (w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]).rotate_left(1);
    }
    let [mut a, mut b, mut c, mut d, mut e] = *state;
    for (i, word) in w.iter().enumerate() {
        let (f, k) = match i {
            0..=19 => ((b & c) | (!b & d), 0x5A82_7999),
            20..=39 => (b ^ c ^ d, 0x6ED9_EBA1),
            40..=59 => ((b & c) | (b & d) | (c & d), 0x8F1B_BCDC),
            _ => (b ^ c ^ d, 0xCA62_C1D6),
        };
        let next = a
            .rotate_left(5)
            .wrapping_add(f)
            .wrapping_add(e)
            .wrapping_add(k)
            .wrapping_add(*word);
        e = d;
        d = c;
        c = b.rotate_left(30);
        b = a;
        a = next;
    }
    for (s, v) in state.iter_mut().zip([a, b, c, d, e]) {
        *s = s.wrapping_add(v);
    }
}

/// Python's `int / int` for non-negative operands: the correctly rounded float.
fn div_to_f64(n: u128, d: u128) -> f64 {
    if n == 0 {
        return 0.0;
    }
    let mut shift = 0u32;
    while (n << shift) / d < 1 << 55 {
        shift += 1;
    }
    let scaled = n << shift;
    let sticky = u128::from(!scaled.is_multiple_of(d));
    ((scaled / d) | sticky) as f64 / 2f64.powi(shift as i32)
}

fn narrow_emu(emu: f64) -> Option<i128> {
    let bound = 2f64.powi(127);
    (-bound..bound).contains(&emu).then_some(emu as i128)
}

fn try_emu_axis(px: i128, dpi: u32) -> Option<i128> {
    if dpi == 0 {
        return None;
    }
    let d = u128::from(dpi);
    let px_abs = px.unsigned_abs();
    let magnitude = match px_abs.checked_mul(EMU_PER_INCH) {
        Some(n) => div_to_f64(n, d),
        None => {
            // Divide first when the numerator overflows. Even at u32::MAX DPI this
            // quotient exceeds 2^95, so the low bit can carry the fractional remainder
            // through the one round-to-nearest conversion to f64.
            let remainder = (px_abs % d) * EMU_PER_INCH;
            let whole = (px_abs / d)
                .checked_mul(EMU_PER_INCH)?
                .checked_add(remainder / d)?;
            (whole | u128::from(!remainder.is_multiple_of(d))) as f64
        }
    };
    narrow_emu(if px < 0 { -magnitude } else { magnitude })
}

/// Fallible `Emu(int(914400 * px / dpi))` for both axes, returning `None` on zero DPI
/// or when the rounded result cannot fit in i128.
pub fn try_emu_size(px: (i128, i128), dpi: (u32, u32)) -> Option<(i128, i128)> {
    Some((try_emu_axis(px.0, dpi.0)?, try_emu_axis(px.1, dpi.1)?))
}

fn emu_overflow() -> ImageError {
    ImageError::Raised {
        exception: "OverflowError",
        message: "image dimensions in EMU do not fit in i128".to_owned(),
    }
}

/// `Emu(int(914400 * px / dpi))` for both axes of `ImagePart._native_size`.
pub fn emu_size(px: (i128, i128), dpi: (u32, u32)) -> Result<(i128, i128), ImageError> {
    if dpi.0 == 0 || dpi.1 == 0 {
        return Err(ImageError::Raised {
            exception: "ZeroDivisionError",
            message: "division by zero".to_owned(),
        });
    }
    try_emu_size(px, dpi).ok_or_else(emu_overflow)
}

/// `ImagePart._native_size`: the image's pixel size at its DPI, in EMU.
pub fn native_size(image: &Image) -> Result<(i128, i128), ImageError> {
    let dpi = image.dpi()?;
    let axis = |px: Px, dpi: u32| match px {
        Px::Int(v) => emu_size((v.into(), 0), (dpi, 1)).map(|(value, _)| value),
        Px::Float(v) => {
            let emu = EMU_PER_INCH as f64 * v / f64::from(dpi);
            if emu.is_nan() {
                return Err(ImageError::Raised {
                    exception: "ValueError",
                    message: "cannot convert float NaN to integer".to_owned(),
                });
            }
            if emu.is_infinite() {
                return Err(ImageError::Raised {
                    exception: "OverflowError",
                    message: "cannot convert float infinity to integer".to_owned(),
                });
            }
            narrow_emu(emu).ok_or_else(emu_overflow)
        }
    };
    let (w, h) = image.size()?;
    Ok((axis(w, dpi.0)?, axis(h, dpi.1)?))
}

#[cfg(test)]
mod tests {
    use std::path::Path;

    use serde_json::Value;

    use super::*;

    fn expected() -> Value {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/corpus/image_scale_expected.json");
        let text = std::fs::read_to_string(path).expect(
            "tests/corpus/image_scale_expected.json (run scripts/gen_image_scale_expected.py)",
        );
        serde_json::from_str(&text).unwrap()
    }

    fn pattern(length: usize, seed: usize) -> Vec<u8> {
        (0..length).map(|i| ((i * 31 + seed) & 255) as u8).collect()
    }

    // Expected digests come from scripts/gen_image_scale_expected.py (hashlib.sha1 through
    // pptx.parts.image.Image.sha1, python-pptx 1.0.2).
    #[test]
    fn sha1_matches_hashlib_through_upstream_image() {
        let cases = expected();
        let cases = cases["sha1"].as_array().unwrap();
        assert!(cases.len() >= 16);
        for case in cases {
            let blob = pattern(
                case["length"].as_u64().unwrap() as usize,
                case["seed"].as_u64().unwrap() as usize,
            );
            assert_eq!(
                sha1_hex(&blob),
                case["sha1"].as_str().unwrap(),
                "length {}",
                blob.len()
            );
        }
    }

    #[test]
    fn sha1_of_a_known_text_is_the_upstream_test_value() {
        // tests/upstream_unit/src/parts/test_image.py:138
        assert_eq!(
            sha1_hex(b"foobar"),
            "8843d7f92416211de9ebb963ff4ce28125932878"
        );
    }

    // Expected sizes come from scripts/gen_image_scale_expected.py (ImagePart._native_size with
    // its _px_size and _dpi stubbed).
    #[test]
    fn native_emu_size_matches_upstream_arithmetic() {
        let cases = expected();
        let cases = cases["native_size"].as_array().unwrap();
        assert!(cases.len() >= 90);
        for case in cases {
            let px: Vec<i128> = case["px"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_str().unwrap().parse().unwrap())
                .collect();
            let dpi: Vec<u32> = case["dpi"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_u64().unwrap() as u32)
                .collect();
            let want: Vec<i128> = case["emu"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_str().unwrap().parse().unwrap())
                .collect();
            let got = emu_size((px[0], px[1]), (dpi[0], dpi[1])).unwrap();
            assert_eq!([got.0, got.1].to_vec(), want, "px {px:?} dpi {dpi:?}");
        }
    }

    #[test]
    fn native_size_of_an_unidentified_blob_is_the_image_error() {
        let image = Image::from_blob(b"not an image".to_vec(), None);
        assert!(matches!(native_size(&image), Err(ImageError::Unidentified)));
    }

    #[test]
    fn emu_size_handles_zero_dpi_without_panicking() {
        for dpi in [(0, 72), (72, 0)] {
            let result = std::panic::catch_unwind(|| emu_size((1, 2), dpi));
            assert!(result.is_ok(), "EMU scaling panicked for {dpi:?}");
            let error = result.unwrap().unwrap_err();
            assert_eq!(error.exception(), "ZeroDivisionError");
            assert_eq!(error.message(), "division by zero");
        }
    }

    #[test]
    fn checked_emu_size_scales_signed_and_wide_dimensions() {
        // ImagePart._native_size with supplied pixel and DPI pairs in python-pptx 1.0.2.
        assert_eq!(try_emu_size((-1, 2), (72, 72)), Some((-12700, 25400)));
        let wide = 1i128 << 126;
        assert_eq!(
            try_emu_size((wide, -wide), (914_400, 914_400)),
            Some((wide, -wide))
        );
        assert_eq!(
            try_emu_size((i128::MIN, 0), (914_400, 72)),
            Some((i128::MIN, 0))
        );
        assert_eq!(try_emu_size((i128::MAX, 0), (914_400, 72)), None);
    }

    #[test]
    fn native_size_rejects_float_overflow_instead_of_saturating() {
        // Metadata after decoding, independent of the image parser's own size checks.
        for width in [-3.4e38, f64::NEG_INFINITY] {
            let image = Image::from_blob(Vec::new(), None);
            image
                .props
                .set(Ok(super::super::Probe {
                    format: "IM",
                    size: (Px::Float(width), Px::Int(2)),
                    dpi: super::super::RawDpi::Missing,
                    bomb_warning: false,
                }))
                .unwrap();
            assert!(matches!(
                native_size(&image),
                Err(ImageError::Raised {
                    exception: "OverflowError",
                    ..
                })
            ));
        }
    }

    #[test]
    fn native_size_reads_pixel_size_and_dpi_of_a_jpeg() {
        // Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0 on features/steps/test_files/python-icon.jpeg):
        // size=(204, 204), dpi=(72, 72), _native_size=(2590800, 2590800).
        let jpeg = std::fs::read(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../features/steps/test_files/python-icon.jpeg"),
        )
        .unwrap();
        let image = Image::from_blob(jpeg, None);
        assert_eq!(image.size().unwrap(), (Px::Int(204), Px::Int(204)));
        assert_eq!(image.dpi().unwrap(), (72, 72));
        assert_eq!(native_size(&image).unwrap(), (2_590_800, 2_590_800));
    }
}
