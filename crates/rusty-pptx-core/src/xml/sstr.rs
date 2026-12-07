//! Strings of a parsed document: either a span of the document's immutable text pool or an
//! owned allocation (any value set after parsing, or moved to another document).

use std::fmt;
use std::ops::Deref;
use std::ptr::NonNull;

/// High bit marks an owned `Box<str>` allocation; the remaining bits hold the byte length
/// (up to `isize::MAX`, which is Rust's maximum allocation size, so no valid string can overflow).
const OWNED_BIT: usize = 1usize << (usize::BITS - 1);
const LEN_MASK: usize = !OWNED_BIT;

/// The tagged length word of a string of `len` bytes: the one place either constructor encodes it.
#[inline]
const fn encode_len(len: usize, owned: bool) -> usize {
    debug_assert!(len <= LEN_MASK);
    (len & LEN_MASK) | if owned { OWNED_BIT } else { 0 }
}

/// The byte length and ownership a tagged length word holds.
#[inline]
const fn decode_len(tagged: usize) -> (usize, bool) {
    (tagged & LEN_MASK, tagged & OWNED_BIT != 0)
}

/// A span borrows from the pool of the [`Document`](super::Document) that holds it. Spans are
/// only created by the parsers, never leave their document as spans (`Clone` copies; moves
/// between documents go through [`SStr::detach`]), and the pool is never written or freed
/// while its document lives.
pub struct SStr {
    ptr: NonNull<u8>,
    tagged_len: usize,
}

// SAFETY: the bytes are immutable for the value's whole life, whether owned or pooled.
unsafe impl Send for SStr {}
unsafe impl Sync for SStr {}

impl SStr {
    pub const EMPTY: SStr = SStr {
        ptr: NonNull::dangling(),
        tagged_len: 0,
    };

    #[inline]
    fn is_owned(&self) -> bool {
        decode_len(self.tagged_len).1
    }

    #[inline]
    fn byte_len(&self) -> usize {
        decode_len(self.tagged_len).0
    }

    /// # Safety
    /// `s` must stay valid and unchanged for as long as the returned value is used: it must
    /// lie in the pool of the document that will hold the value.
    pub(crate) unsafe fn span(s: &str) -> SStr {
        if s.is_empty() {
            return SStr::EMPTY;
        }
        SStr {
            ptr: NonNull::from(s.as_bytes()).cast(),
            tagged_len: encode_len(s.len(), false),
        }
    }

    pub fn as_str(&self) -> &str {
        // SAFETY: built from a `str` that is either owned here or outlives this value.
        unsafe {
            std::str::from_utf8_unchecked(std::slice::from_raw_parts(
                self.ptr.as_ptr(),
                self.byte_len(),
            ))
        }
    }

    pub(crate) fn is_span(&self) -> bool {
        !self.is_owned() && self.byte_len() > 0
    }

    /// The same string for another slot of the same document: spans stay spans.
    pub(crate) fn share(&self) -> SStr {
        if self.byte_len() == 0 {
            SStr::EMPTY
        } else if self.is_owned() {
            SStr::from(self.as_str())
        } else {
            SStr {
                ptr: self.ptr,
                tagged_len: self.tagged_len,
            }
        }
    }

    /// Own the bytes, so the value no longer depends on its document's pool.
    pub(crate) fn detach(&mut self) {
        if self.is_span() {
            *self = SStr::from(self.as_str());
        }
    }
}

impl Drop for SStr {
    fn drop(&mut self) {
        if self.is_owned() {
            let raw = std::ptr::slice_from_raw_parts_mut(self.ptr.as_ptr(), self.byte_len());
            // SAFETY: owned values come from `Box<str>::into_raw` in `From<Box<str>>`.
            drop(unsafe { Box::from_raw(raw as *mut str) });
        }
    }
}

impl From<Box<str>> for SStr {
    fn from(b: Box<str>) -> SStr {
        if b.is_empty() {
            return SStr::EMPTY;
        }
        let len = b.len();
        let raw = Box::into_raw(b) as *mut u8;
        SStr {
            // SAFETY: `Box::into_raw` never returns null.
            ptr: unsafe { NonNull::new_unchecked(raw) },
            tagged_len: encode_len(len, true),
        }
    }
}

impl From<String> for SStr {
    fn from(s: String) -> SStr {
        SStr::from(s.into_boxed_str())
    }
}

impl From<&str> for SStr {
    fn from(s: &str) -> SStr {
        SStr::from(Box::<str>::from(s))
    }
}

/// The text a parser kept: spans of the document's strings point into it. A clone of the
/// document owns its strings, so it needs no pool.
#[derive(Default)]
pub(crate) struct Pool(SStr);

impl Pool {
    pub(crate) fn as_str(&self) -> &str {
        self.0.as_str()
    }

    pub(crate) fn len(&self) -> usize {
        self.0.len()
    }
}

impl From<String> for Pool {
    fn from(s: String) -> Pool {
        Pool(SStr::from(s))
    }
}

impl Clone for Pool {
    fn clone(&self) -> Pool {
        Pool::default()
    }
}

impl fmt::Debug for Pool {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Pool({} bytes)", self.len())
    }
}

/// A clone may leave the document, so it owns its bytes.
impl Clone for SStr {
    fn clone(&self) -> SStr {
        SStr::from(self.as_str())
    }
}

impl Default for SStr {
    fn default() -> SStr {
        SStr::EMPTY
    }
}

impl Deref for SStr {
    type Target = str;
    fn deref(&self) -> &str {
        self.as_str()
    }
}

impl AsRef<str> for SStr {
    fn as_ref(&self) -> &str {
        self.as_str()
    }
}

impl PartialEq for SStr {
    fn eq(&self, other: &SStr) -> bool {
        self.as_str() == other.as_str()
    }
}

impl Eq for SStr {}

impl PartialEq<str> for SStr {
    fn eq(&self, other: &str) -> bool {
        self.as_str() == other
    }
}

impl PartialEq<&str> for SStr {
    fn eq(&self, other: &&str) -> bool {
        self.as_str() == *other
    }
}

impl fmt::Debug for SStr {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Debug::fmt(self.as_str(), f)
    }
}

impl fmt::Display for SStr {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

#[cfg(test)]
mod tests {
    use super::{Pool, SStr};

    #[test]
    fn spans_share_and_clones_own() {
        let pool: Box<str> = "hello world".into();
        // SAFETY: `pool` outlives every span below.
        let s = unsafe { SStr::span(&pool[6..]) };
        assert!(s.is_span());
        let shared = s.share();
        assert!(shared.is_span());
        let c = s.clone();
        assert!(!c.is_span());
        let mut d = s.share();
        d.detach();
        drop(pool);
        assert_eq!((&*c, &*d), ("world", "world"));
    }

    #[test]
    fn pool_keeps_the_buffer_it_is_given() {
        let mut s = String::with_capacity(11);
        s.push_str("hello world");
        let at = s.as_ptr();
        let pool = Pool::from(s);
        assert_eq!(pool.as_str().as_ptr(), at);
        assert_eq!(pool.clone().len(), 0);
    }

    #[test]
    fn empty_span_is_the_canonical_empty() {
        let pool: Box<str> = "ab".into();
        // SAFETY: `pool` outlives the span.
        let s = unsafe { SStr::span(&pool[1..1]) };
        assert_eq!(s.ptr, SStr::EMPTY.ptr);
        assert!(!s.is_span() && s.is_empty());
    }

    #[test]
    fn length_representation_covers_rust_allocation_limit_without_panic() {
        assert_eq!(
            std::mem::size_of::<SStr>(),
            2 * std::mem::size_of::<usize>()
        );
        for len in [
            u32::MAX as usize,
            u32::MAX as usize + 1,
            isize::MAX as usize,
        ] {
            for owned in [false, true] {
                assert_eq!(
                    super::decode_len(super::encode_len(len, owned)),
                    (len, owned),
                    "{len} {owned}"
                );
            }
        }
    }
}
