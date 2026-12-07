//! Font bytes, read into memory or privately mapped for large files.

use std::fs::File;
use std::io::{self, Read};
use std::ops::Deref;
use std::sync::Arc;

#[cfg(any(target_os = "macos", target_os = "linux", windows))]
use memmap2::{Mmap, MmapOptions};

/// Files up to 8 MiB are read into a heap snapshot on every platform so ordinary fonts are
/// completely isolated from external truncation and in-place rewrites. Larger fonts (such as
/// 180 MB Apple Color Emoji) use a private read-only mapping on Linux, macOS and Windows.
#[cfg(any(target_os = "macos", target_os = "linux", windows))]
const MMAP_THRESHOLD: u64 = 8 * 1024 * 1024;

/// A font file. On Linux, macOS and Windows, fonts over 8 MiB are privately mapped;
/// smaller fonts and fonts on other platforms are read into memory.
#[derive(Clone)]
pub struct Bytes(Arc<Inner>);

enum Inner {
    Heap(Box<[u8]>),
    #[cfg(any(target_os = "macos", target_os = "linux", windows))]
    Map(Mmap),
}

impl Bytes {
    pub fn from_vec(data: Vec<u8>) -> Bytes {
        Bytes(Arc::new(Inner::Heap(data.into_boxed_slice())))
    }

    fn read_from_file(mut file: &File, len: u64) -> io::Result<Bytes> {
        let mut data = Vec::new();
        let hint = usize::try_from(len).unwrap_or(0).min(16 * 1024 * 1024);
        let _ = data.try_reserve(hint);
        file.read_to_end(&mut data)?;
        Ok(Bytes::from_vec(data))
    }

    /// Read files up to 8 MiB into memory; map larger files privately on Linux, macOS
    /// and Windows. On Linux, external truncation can fault a mapped file (DIV-063).
    pub fn map(file: &File) -> io::Result<Bytes> {
        let len = file.metadata()?.len();
        if len == 0 {
            return Ok(Bytes::from_vec(Vec::new()));
        }
        #[cfg(any(target_os = "macos", target_os = "linux", windows))]
        if len > MMAP_THRESHOLD {
            // SAFETY: large font files must not be modified while mapped. As in FreeType,
            // concurrent writes violate this requirement; Linux truncation can fault (DIV-063).
            let map = unsafe { MmapOptions::new().map_copy_read_only(file)? };
            return Ok(Bytes(Arc::new(Inner::Map(map))));
        }
        Self::read_from_file(file, len)
    }
}

impl Deref for Bytes {
    type Target = [u8];

    fn deref(&self) -> &[u8] {
        match &*self.0 {
            Inner::Heap(data) => data,
            #[cfg(any(target_os = "macos", target_os = "linux", windows))]
            Inner::Map(map) => map,
        }
    }
}

#[cfg(test)]
mod tests {
    use std::io::{Seek, SeekFrom, Write};

    use super::*;

    #[cfg(target_os = "linux")]
    #[test]
    fn large_font_is_mapped_and_threshold_font_is_read() {
        let path = std::env::temp_dir().join(format!("t30b-font-map-{}", std::process::id()));
        let file = File::create(&path).unwrap();
        file.set_len(8 * 1024 * 1024).unwrap();
        let input = File::open(&path).unwrap();
        let small = Bytes::map(&input).unwrap();
        assert!(
            !std::fs::read_to_string("/proc/self/maps")
                .unwrap()
                .contains(path.to_str().unwrap())
        );
        file.set_len(8 * 1024 * 1024 + 1).unwrap();
        let large = Bytes::map(&input).unwrap();
        assert!(
            std::fs::read_to_string("/proc/self/maps")
                .unwrap()
                .contains(path.to_str().unwrap())
        );
        assert_eq!(small.len(), 8 * 1024 * 1024);
        assert_eq!(large.len(), 8 * 1024 * 1024 + 1);
        std::fs::remove_file(path).unwrap();
    }

    #[test]
    fn t30b_164_opened_font_bytes_are_isolated_from_in_place_rewrite_and_truncation() {
        let dir = std::env::temp_dir().join(format!("rusty-pptx-bytes-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("sample.bin");
        let original = vec![0xAAu8; 1024 * 1024];
        std::fs::write(&path, &original).unwrap();

        let file = File::open(&path).unwrap();
        let bytes = Bytes::map(&file).unwrap();
        assert!(
            matches!(&*bytes.0, Inner::Heap(_)),
            "ordinary font file must be heap-backed, not file-mapped"
        );
        assert_eq!(bytes[0], 0xAA);

        // Overwrite an untouched page far past read-ahead in place and then truncate the file.
        {
            let mut writer = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
            writer.seek(SeekFrom::Start(512 * 1024)).unwrap();
            writer.write_all(&[0x55u8; 512 * 1024]).unwrap();
            writer.sync_all().unwrap();
        }
        assert_eq!(
            bytes[768 * 1024],
            0xAA,
            "in-place rewrite of an untouched page leaked through open font mapping"
        );
        {
            let writer = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
            writer.set_len(0).unwrap();
        }
        assert_eq!(bytes[800 * 1024], 0xAA);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
