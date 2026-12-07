//! Where python-pptx and Pillow look for font files, and what python-pptx reads from one.

use std::collections::HashMap;
use std::ffi::{OsStr, OsString};
use std::fs::File;
use std::io::{self, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

/// `FontFiles._os_x_font_directories()` with `os.environ.get("HOME")`.
pub fn os_x_font_directories(home: Option<&OsStr>) -> Vec<PathBuf> {
    let mut directories: Vec<PathBuf> = [
        "/Library/Fonts",
        "/Network/Library/Fonts",
        "/System/Library/Fonts",
    ]
    .map(PathBuf::from)
    .into();
    if let Some(home) = home {
        let home = Path::new(home);
        directories.push(home.join("Library").join("Fonts"));
        directories.push(home.join(".fonts"));
    }
    directories
}

/// `FontFiles._windows_font_directories()`.
pub fn windows_font_directories() -> Vec<PathBuf> {
    vec![PathBuf::from(r"C:\Windows\Fonts")]
}

/// The folders `ImageFont.truetype` searches for the file name of a font it cannot open.
/// `platform` is `sys.platform`, `variable` reads `os.environ` and `expand_user` is
/// `os.path.expanduser`.
pub fn fallback_directories(
    platform: &str,
    variable: impl Fn(&str) -> Option<OsString>,
    expand_user: impl Fn(&str) -> OsString,
) -> Vec<PathBuf> {
    let set = |name| variable(name).filter(|value| !value.is_empty());
    match platform {
        "win32" => set("WINDIR")
            .map(|windir| Path::new(&windir).join("fonts"))
            .into_iter()
            .collect(),
        "linux" | "linux2" => {
            let home = set("XDG_DATA_HOME").unwrap_or_else(|| expand_user("~/.local/share"));
            let shared =
                set("XDG_DATA_DIRS").unwrap_or_else(|| "/usr/local/share:/usr/share".into());
            std::iter::once(home)
                .chain(split_at_colons(&shared))
                .map(|directory| Path::new(&directory).join("fonts"))
                .collect()
        }
        "darwin" => vec![
            PathBuf::from("/Library/Fonts"),
            PathBuf::from("/System/Library/Fonts"),
            PathBuf::from(expand_user("~/Library/Fonts")),
        ],
        _ => Vec::new(),
    }
}

#[cfg(unix)]
fn split_at_colons(text: &OsStr) -> Vec<OsString> {
    use std::os::unix::ffi::{OsStrExt, OsStringExt};
    text.as_bytes()
        .split(|&b| b == b':')
        .map(|part| OsString::from_vec(part.to_vec()))
        .collect()
}

#[cfg(not(unix))]
fn split_at_colons(text: &OsStr) -> Vec<OsString> {
    text.to_string_lossy()
        .split(':')
        .map(OsString::from)
        .collect()
}

/// `os.walk(top)` without following links to directories: each directory's files before
/// its sub-directories, in the order the file system lists them; a directory that cannot
/// be read is passed over. Every file is given as its directory joined with its name.
#[derive(Debug)]
struct Walk {
    pending: Vec<Directory>,
    files: std::vec::IntoIter<(PathBuf, OsString)>,
}

#[derive(Debug)]
enum Directory {
    Top(PathBuf),
    /// A sub-directory, entered unless it has become a link by then.
    Below(PathBuf),
}

impl Walk {
    fn new(top: &Path) -> Walk {
        Walk {
            pending: vec![Directory::Top(top.to_path_buf())],
            files: Vec::new().into_iter(),
        }
    }

    fn enter(&mut self, directory: &Path) {
        let Ok(entries) = std::fs::read_dir(directory) else {
            return;
        };
        let (mut files, mut below) = (Vec::new(), Vec::new());
        for entry in entries {
            let Ok(entry) = entry else {
                return;
            };
            let name = entry.file_name();
            let path = directory.join(&name);
            if std::fs::metadata(&path).is_ok_and(|meta| meta.is_dir()) {
                below.push(Directory::Below(path));
            } else {
                files.push((path, name));
            }
        }
        self.pending.extend(below.into_iter().rev());
        self.files = files.into_iter();
    }
}

impl Iterator for Walk {
    /// `(path, file name)`.
    type Item = (PathBuf, OsString);

    fn next(&mut self) -> Option<Self::Item> {
        loop {
            if let Some(file) = self.files.next() {
                return Some(file);
            }
            match self.pending.pop()? {
                Directory::Top(directory) => self.enter(&directory),
                Directory::Below(directory) => {
                    if !directory.is_symlink() {
                        self.enter(&directory);
                    }
                }
            }
        }
    }
}

/// `os.path.splitext(name)`: the extension starts at the last dot that has a character
/// other than a dot before it.
fn split_extension(name: &OsStr) -> (&[u8], &[u8]) {
    let bytes = name.as_encoded_bytes();
    match bytes.iter().rposition(|&b| b == b'.') {
        Some(dot) if bytes[..dot].iter().any(|&b| b != b'.') => bytes.split_at(dot),
        _ => (bytes, &[]),
    }
}

/// The file `ImageFont.truetype` opens instead of `name`: the first in `directories`
/// called `name`, or, for a name without an extension, the first `.ttf` of that stem and
/// failing that the first other file of that stem.
pub fn find_by_file_name(name: &OsStr, directories: &[PathBuf]) -> Option<PathBuf> {
    let has_extension = !split_extension(name).1.is_empty();
    let mut other = None;
    for (path, file) in directories.iter().flat_map(|top| Walk::new(top)) {
        if has_extension {
            if file == name {
                return Some(path);
            }
        } else if split_extension(&file).0 == name.as_encoded_bytes() {
            if split_extension(&file).1 == b".ttf" {
                return Some(path);
            }
            other.get_or_insert(path);
        }
    }
    other
}

/// What `_Font` tells of a font file: the key of `FontFiles`' catalogue.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct FontKey {
    pub family: Option<String>,
    pub bold: bool,
    pub italic: bool,
}

/// How reading a font file's names fails, with what the failing Python call was given.
#[derive(Debug)]
pub enum FontFileError {
    Io(io::Error),
    /// `struct.unpack_from(format, data, offset)` has too few bytes.
    Unpack {
        format: String,
        data: Vec<u8>,
        offset: usize,
    },
    /// `data.decode(encoding)` fails.
    Decode {
        data: Vec<u8>,
        encoding: &'static str,
    },
    /// The file has no `name` table: `KeyError('name')`.
    MissingName,
}

impl std::fmt::Display for FontFileError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            FontFileError::Io(e) => e.fmt(f),
            FontFileError::Unpack { format, offset, .. } => {
                write!(f, "too few bytes for {format} at offset {offset}")
            }
            FontFileError::Decode { encoding, .. } => write!(f, "invalid {encoding} text"),
            FontFileError::MissingName => f.write_str("no name table"),
        }
    }
}

impl std::error::Error for FontFileError {}

impl From<io::Error> for FontFileError {
    fn from(e: io::Error) -> Self {
        FontFileError::Io(e)
    }
}

/// `data[offset..offset + size]`, or the error of `struct.unpack_from(format, ..)`.
fn fields<'a>(
    data: &'a [u8],
    format: &str,
    offset: usize,
    size: usize,
) -> Result<&'a [u8], FontFileError> {
    data.get(offset..)
        .and_then(|rest| rest.get(..size))
        .ok_or_else(|| FontFileError::Unpack {
            format: format.to_owned(),
            data: data.to_vec(),
            offset,
        })
}

fn short(bytes: &[u8], at: usize) -> u16 {
    u16::from_be_bytes([bytes[at], bytes[at + 1]])
}

fn long(bytes: &[u8], at: usize) -> u32 {
    u32::from_be_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]])
}

/// `_Stream.read(offset, length)`: what the file has of those bytes.
fn read_at(file: &mut File, offset: u64, length: u64) -> io::Result<Vec<u8>> {
    file.seek(SeekFrom::Start(offset))?;
    let mut data = Vec::new();
    file.take(length).read_to_end(&mut data)?;
    Ok(data)
}

/// The characters of Mac Roman from 0x80, as Python's `mac-roman` codec decodes them.
const MAC_ROMAN: [char; 128] = [
    '\u{00c4}', '\u{00c5}', '\u{00c7}', '\u{00c9}', '\u{00d1}', '\u{00d6}', '\u{00dc}', '\u{00e1}',
    '\u{00e0}', '\u{00e2}', '\u{00e4}', '\u{00e3}', '\u{00e5}', '\u{00e7}', '\u{00e9}', '\u{00e8}',
    '\u{00ea}', '\u{00eb}', '\u{00ed}', '\u{00ec}', '\u{00ee}', '\u{00ef}', '\u{00f1}', '\u{00f3}',
    '\u{00f2}', '\u{00f4}', '\u{00f6}', '\u{00f5}', '\u{00fa}', '\u{00f9}', '\u{00fb}', '\u{00fc}',
    '\u{2020}', '\u{00b0}', '\u{00a2}', '\u{00a3}', '\u{00a7}', '\u{2022}', '\u{00b6}', '\u{00df}',
    '\u{00ae}', '\u{00a9}', '\u{2122}', '\u{00b4}', '\u{00a8}', '\u{2260}', '\u{00c6}', '\u{00d8}',
    '\u{221e}', '\u{00b1}', '\u{2264}', '\u{2265}', '\u{00a5}', '\u{00b5}', '\u{2202}', '\u{2211}',
    '\u{220f}', '\u{03c0}', '\u{222b}', '\u{00aa}', '\u{00ba}', '\u{03a9}', '\u{00e6}', '\u{00f8}',
    '\u{00bf}', '\u{00a1}', '\u{00ac}', '\u{221a}', '\u{0192}', '\u{2248}', '\u{2206}', '\u{00ab}',
    '\u{00bb}', '\u{2026}', '\u{00a0}', '\u{00c0}', '\u{00c3}', '\u{00d5}', '\u{0152}', '\u{0153}',
    '\u{2013}', '\u{2014}', '\u{201c}', '\u{201d}', '\u{2018}', '\u{2019}', '\u{00f7}', '\u{25ca}',
    '\u{00ff}', '\u{0178}', '\u{2044}', '\u{20ac}', '\u{2039}', '\u{203a}', '\u{fb01}', '\u{fb02}',
    '\u{2021}', '\u{00b7}', '\u{201a}', '\u{201e}', '\u{2030}', '\u{00c2}', '\u{00ca}', '\u{00c1}',
    '\u{00cb}', '\u{00c8}', '\u{00cd}', '\u{00ce}', '\u{00cf}', '\u{00cc}', '\u{00d3}', '\u{00d4}',
    '\u{f8ff}', '\u{00d2}', '\u{00da}', '\u{00db}', '\u{00d9}', '\u{0131}', '\u{02c6}', '\u{02dc}',
    '\u{00af}', '\u{02d8}', '\u{02d9}', '\u{02da}', '\u{00b8}', '\u{02dd}', '\u{02db}', '\u{02c7}',
];

/// `_NameTable._decode_name`; `None` for an encoding python-pptx skips.
fn decode_name(raw: &[u8], platform: u16, encoding: u16) -> Result<Option<String>, FontFileError> {
    match platform {
        1 if encoding == 0 => Ok(Some(
            raw.iter()
                .map(|&b| match b.checked_sub(0x80) {
                    Some(high) => MAC_ROMAN[usize::from(high)],
                    None => char::from(b),
                })
                .collect(),
        )),
        0 | 3 => {
            let (pairs, odd) = raw.as_chunks::<2>();
            let units = pairs.iter().map(|&pair| u16::from_be_bytes(pair));
            char::decode_utf16(units)
                .collect::<Result<String, _>>()
                .ok()
                .filter(|_| odd.is_empty())
                .map(Some)
                .ok_or_else(|| FontFileError::Decode {
                    data: raw.to_vec(),
                    encoding: "utf-16-be",
                })
        }
        _ => Ok(None),
    }
}

/// `_NameTable.family_name` of the table's bytes.
fn family_name(table: &[u8]) -> Result<Option<String>, FontFileError> {
    let header = fields(table, ">HHH", 0, 6)?;
    let (count, strings) = (short(header, 2), usize::from(short(header, 4)));
    let mut names = HashMap::new();
    for index in 0..usize::from(count) {
        let record = fields(table, ">HHHHHH", 6 + index * 12, 12)?;
        let [platform, encoding, name_id, length, offset] =
            [0, 2, 6, 8, 10].map(|at| short(record, at));
        let length = usize::from(length);
        let raw = fields(
            table,
            &format!("{length}s"),
            strings + usize::from(offset),
            length,
        )?;
        if let Some(name) = decode_name(raw, platform, encoding)? {
            names.insert((platform, name_id), name);
        }
    }
    Ok([(0, 1), (1, 1), (3, 1)]
        .iter()
        .find_map(|key| names.remove(key)))
}

const HEAD_FORMAT: &str = ">4s4sLLHHqqhhhhHHHHH";

/// The catalogue key of the font file at `path`: its family from the `name` table and its
/// style from `head.macStyle`.
pub fn read_key(path: &Path) -> Result<FontKey, FontFileError> {
    let mut file = File::open(path)?;
    let header = read_at(&mut file, 0, 12)?;
    let count = usize::from(short(fields(&header, ">4sHHHH", 0, 12)?, 4));
    let records = read_at(&mut file, 12, count as u64 * 16)?;
    let mut tables = HashMap::new();
    for index in 0..count {
        let record = fields(&records, ">4sLLL", index * 16, 16)?;
        let tag = &record[..4];
        if std::str::from_utf8(tag).is_err() {
            return Err(FontFileError::Decode {
                data: tag.to_vec(),
                encoding: "utf-8",
            });
        }
        tables.insert(
            [tag[0], tag[1], tag[2], tag[3]],
            (long(record, 8), long(record, 12)),
        );
    }
    let &(offset, length) = tables.get(b"name").ok_or(FontFileError::MissingName)?;
    let family = family_name(&read_at(&mut file, offset.into(), length.into())?)?;
    let style = match tables.get(b"head") {
        Some(&(offset, _)) => {
            let head = read_at(&mut file, offset.into(), 54)?;
            short(fields(&head, HEAD_FORMAT, 0, 54)?, 44)
        }
        None => 0,
    };
    Ok(FontKey {
        family,
        bold: style & 1 != 0,
        italic: style & 2 != 0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Scratch(PathBuf);

    impl Scratch {
        fn new(name: &str) -> Scratch {
            static MADE: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
            let path = std::env::temp_dir().join(format!(
                "rusty-pptx-font-files-{}-{}-{name}",
                std::process::id(),
                MADE.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
            ));
            let _ = std::fs::remove_dir_all(&path);
            std::fs::create_dir_all(&path).unwrap();
            Scratch(path)
        }

        fn write(&self, relative: &str, data: &[u8]) -> PathBuf {
            let path = self.0.join(relative);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, data).unwrap();
            path
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn sfnt(tables: &[(&[u8; 4], Vec<u8>)]) -> Vec<u8> {
        let mut records = vec![0, 1, 0, 0];
        records.extend((tables.len() as u16).to_be_bytes());
        records.extend([0; 6]);
        let mut body = Vec::<u8>::new();
        let start = 12 + 16 * tables.len();
        for (tag, data) in tables {
            records.extend(*tag);
            records.extend([0; 4]);
            records.extend(((start + body.len()) as u32).to_be_bytes());
            records.extend((data.len() as u32).to_be_bytes());
            body.extend(data);
        }
        records.extend(body);
        records
    }

    fn names(records: &[(u16, u16, u16, &[u8])]) -> Vec<u8> {
        let mut table = vec![0, 0];
        table.extend((records.len() as u16).to_be_bytes());
        table.extend((6 + 12 * records.len() as u16).to_be_bytes());
        let mut strings = Vec::<u8>::new();
        for &(platform, encoding, name_id, raw) in records {
            for field in [
                platform,
                encoding,
                0,
                name_id,
                raw.len() as u16,
                strings.len() as u16,
            ] {
                table.extend(field.to_be_bytes());
            }
            strings.extend(raw);
        }
        table.extend(strings);
        table
    }

    fn head(style: u16) -> Vec<u8> {
        let mut table = vec![0; 44];
        table.extend(style.to_be_bytes());
        table.extend([0; 8]);
        table
    }

    fn key_of(data: &[u8]) -> Result<FontKey, FontFileError> {
        let scratch = Scratch::new("key");
        read_key(&scratch.write("a.ttf", data))
    }

    fn corpus(name: &str) -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/corpus/fonts")
            .join(name)
    }

    /// Probe: python-pptx 1.0.2 `_Font.open(path)` on the corpus fonts.
    #[test]
    fn corpus_fonts_give_their_family_and_style() {
        for (file, family, bold, italic) in [
            ("DejaVuSans.ttf", "DejaVu Sans", false, false),
            ("DejaVuSans-BoldOblique.ttf", "DejaVu Sans", true, true),
            ("Carlito-Italic.ttf", "Carlito", false, true),
        ] {
            let key = read_key(&corpus(file)).unwrap();
            assert_eq!(
                key,
                FontKey {
                    family: Some(family.into()),
                    bold,
                    italic
                }
            );
        }
    }

    /// Probe: python-pptx 1.0.2 `FontFiles._iter_font_files_in` on a file with these
    /// records (`tests/oracle/scenarios/test_text_fonts.py::scn_font_file_keys`).
    #[test]
    fn name_records_are_chosen_by_platform_and_the_later_one_wins() {
        let w: &[u8] = b"\0W";
        let table = names(&[
            (3, 1, 1, w),
            (1, 0, 1, b"M"),
            (0, 3, 1, b"\0U\x001"),
            (0, 3, 1, b"\0U\x002"),
        ]);
        let key = key_of(&sfnt(&[(b"name", table)])).unwrap();
        assert_eq!(key.family.as_deref(), Some("U2"));
        let table = names(&[(3, 1, 1, w), (1, 0, 1, b"M")]);
        let key = key_of(&sfnt(&[(b"name", table)])).unwrap();
        assert_eq!(key.family.as_deref(), Some("M"));
        let table = names(&[(1, 1, 1, b"\x8aX"), (2, 0, 1, b"zz"), (3, 1, 2, w)]);
        let key = key_of(&sfnt(&[(b"name", table)])).unwrap();
        assert_eq!(key.family, None);
    }

    /// Probe: `b"\x8a\xf0\xdb".decode("mac-roman")` and the ends of the upper half.
    #[test]
    fn mac_roman_names_are_decoded() {
        let table = names(&[(1, 0, 1, b"A\x80\x8a\xdb\xf0\xff")]);
        let key = key_of(&sfnt(&[(b"name", table)])).unwrap();
        assert_eq!(
            key.family.as_deref(),
            Some("A\u{c4}\u{e4}\u{20ac}\u{f8ff}\u{2c7}")
        );
    }

    #[test]
    fn a_file_without_a_head_table_is_regular() {
        let table = names(&[(3, 1, 1, b"\0F")]);
        let key = key_of(&sfnt(&[(b"name", table.clone())])).unwrap();
        assert_eq!((key.bold, key.italic), (false, false));
        let styled = sfnt(&[(b"name", table), (b"head", head(2))]);
        let key = key_of(&styled).unwrap();
        assert_eq!((key.bold, key.italic), (false, true));
    }

    /// Probe: the `struct.error`, `UnicodeDecodeError` and `KeyError` python-pptx raises
    /// for these files (`scn_font_file_keys`).
    #[test]
    fn damaged_files_name_the_call_that_fails() {
        let table = names(&[(3, 1, 1, b"\0F")]);
        let unpack = |data: &[u8]| match key_of(data) {
            Err(FontFileError::Unpack {
                format,
                data,
                offset,
            }) => (format, data.len(), offset),
            other => panic!("{other:?}"),
        };
        assert_eq!(unpack(b"abc"), (">4sHHHH".into(), 3, 0));
        let mut truncated = b"\0\x01\0\0\0\x05".to_vec();
        truncated.extend([0; 26]);
        assert_eq!(unpack(&truncated), (">4sLLL".into(), 20, 16));
        assert_eq!(
            unpack(&sfnt(&[(b"name", vec![0, 0])])),
            (">HHH".into(), 2, 0)
        );
        assert_eq!(
            unpack(&sfnt(&[(b"name", table.clone()), (b"head", vec![0; 20])])),
            (HEAD_FORMAT.into(), 20, 0)
        );
        let mut beyond = names(&[(3, 1, 1, b"")]);
        beyond[4..6].copy_from_slice(&500u16.to_be_bytes());
        assert_eq!(unpack(&sfnt(&[(b"name", beyond)])), ("0s".into(), 18, 500));
        assert!(matches!(
            key_of(&sfnt(&[(b"head", head(3))])),
            Err(FontFileError::MissingName)
        ));
        for raw in [&b"\0F\0"[..], b"\xd8\0"] {
            let data = sfnt(&[(b"name", names(&[(0, 3, 9, raw)]))]);
            assert!(matches!(
                key_of(&data),
                Err(FontFileError::Decode {
                    encoding: "utf-16-be",
                    ..
                })
            ));
        }
        assert!(matches!(
            key_of(&sfnt(&[(b"\xff\xfe\xfd\xfc", Vec::new())])),
            Err(FontFileError::Decode {
                encoding: "utf-8",
                ..
            })
        ));
    }

    /// The order `os.walk` gives on the same tree: files of a directory, then its
    /// sub-directories one after another, each as `read_dir` lists it.
    #[test]
    fn walk_gives_files_before_sub_directories_and_enters_no_link() {
        let scratch = Scratch::new("walk");
        for file in [
            "top/z",
            "top/a",
            "top/sub/s",
            "top/sub/deeper/t",
            "top/dir/in",
            "real/r",
        ] {
            scratch.write(file, b"");
        }
        let top = scratch.0.join("top");
        #[cfg(unix)]
        std::os::unix::fs::symlink("../../real", top.join("sub/link")).unwrap();

        fn expected(directory: &Path, into: &mut Vec<PathBuf>) {
            let entries: Vec<_> = std::fs::read_dir(directory)
                .unwrap()
                .map(|e| e.unwrap().path())
                .collect();
            into.extend(entries.iter().filter(|p| !p.is_dir()).cloned());
            for below in entries.iter().filter(|p| p.is_dir() && !p.is_symlink()) {
                expected(below, into);
            }
        }
        let mut order = Vec::new();
        expected(&top, &mut order);
        let walked: Vec<PathBuf> = Walk::new(&top).map(|(path, _)| path).collect();
        assert_eq!(walked, order);
        assert_eq!(walked.len(), 5);
        assert_eq!(Walk::new(&scratch.0.join("absent")).count(), 0);
        assert_eq!(Walk::new(&top.join("a")).count(), 0);
    }

    /// python-pptx 1.0.2 `pptx/text/fonts.py:70` `_os_x_font_directories` and `:88`
    /// `_windows_font_directories`.
    #[test]
    fn upstream_directories_end_with_the_ones_under_home() {
        let system = [
            "/Library/Fonts",
            "/Network/Library/Fonts",
            "/System/Library/Fonts",
        ]
        .map(PathBuf::from);
        assert_eq!(os_x_font_directories(None), system);
        let with = os_x_font_directories(Some(OsStr::new("/h/")));
        assert_eq!(with[..3], system);
        assert_eq!(
            with[3..],
            ["/h/Library/Fonts", "/h/.fonts"].map(PathBuf::from)
        );
        let empty = os_x_font_directories(Some(OsStr::new("")));
        assert_eq!(empty[3..], ["Library/Fonts", ".fonts"].map(PathBuf::from));
        assert_eq!(
            windows_font_directories(),
            [PathBuf::from(r"C:\Windows\Fonts")]
        );
    }

    #[test]
    fn fallback_directories_follow_the_platform() {
        let expand = |path: &str| OsString::from(path.replace('~', "/u"));
        let of = |platform: &str, set: &[(&str, &str)]| {
            fallback_directories(
                platform,
                |name| {
                    set.iter()
                        .find(|(n, _)| *n == name)
                        .map(|(_, v)| OsString::from(v))
                },
                expand,
            )
        };
        let paths = |list: &[&str]| list.iter().map(PathBuf::from).collect::<Vec<_>>();
        assert_eq!(
            of("darwin", &[]),
            paths(&[
                "/Library/Fonts",
                "/System/Library/Fonts",
                "/u/Library/Fonts"
            ])
        );
        assert_eq!(of("win32", &[]), paths(&[]));
        assert_eq!(of("win32", &[("WINDIR", "")]), paths(&[]));
        assert_eq!(
            of("win32", &[("WINDIR", "w")]),
            [Path::new("w").join("fonts")]
        );
        for platform in ["linux", "linux2"] {
            assert_eq!(
                of(platform, &[("XDG_DATA_HOME", ""), ("XDG_DATA_DIRS", "")]),
                paths(&[
                    "/u/.local/share/fonts",
                    "/usr/local/share/fonts",
                    "/usr/share/fonts"
                ])
            );
        }
        assert_eq!(
            of(
                "linux",
                &[("XDG_DATA_HOME", "/d"), ("XDG_DATA_DIRS", "/a::/b")]
            ),
            paths(&["/d/fonts", "/a/fonts", "fonts", "/b/fonts"])
        );
        assert_eq!(of("cygwin", &[]), paths(&[]));
    }

    #[test]
    fn a_file_name_is_searched_exactly_and_a_stem_prefers_ttf() {
        let scratch = Scratch::new("search");
        let first = scratch.0.join("first");
        let second = scratch.0.join("second");
        let only = scratch.write("first/only.otf", b"");
        let other = scratch.write("first/both.otf", b"");
        let ttf = scratch.write("second/deep/both.ttf", b"");
        let directories = [first, second];
        let find = |name: &str| find_by_file_name(OsStr::new(name), &directories);
        assert_eq!(find("both.ttf"), Some(ttf.clone()));
        assert_eq!(find("both.otf"), Some(other));
        assert_eq!(find("both"), Some(ttf));
        assert_eq!(find("only"), Some(only));
        assert_eq!(find("only.ttf"), None);
        assert_eq!(find("ONLY.otf"), None);
        assert_eq!(find(""), None);
    }
}
