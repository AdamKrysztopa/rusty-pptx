//! Which parts of a package are media, and how they are stored.

use std::fmt;
use std::fs::{File, OpenOptions};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};

use rustc_hash::FxHashSet;

use super::ctx::{FastError, Res};
use super::extract::presentation_part;
use super::lean::{LeanIndex, Rels, Scope, Shared};
use super::model::MediaItemModel;
use super::root::is_thumbnail_member;
use super::source::RelTarget;
use crate::error::Error;
use crate::opc::constants::rt;
use crate::opc::zipio::{StreamError, ZipArchive};
use crate::xml::map_largest_first_with_state;

/// The most uncompressed bytes one extraction may write, by the sizes the directory declares.
pub const MAX_EXTRACT_BYTES: u64 = 512 << 20;

/// The longest output file name, in bytes, before a collision suffix.
const MAX_NAME_BYTES: usize = 240;

const MEDIA_TYPES: [&str; 3] = ["image/", "audio/", "video/"];
const MEDIA_RELATIONSHIPS: [&str; 4] = [rt::IMAGE, rt::AUDIO, rt::VIDEO, rt::MEDIA];

fn is_media_type(content_type: &str) -> bool {
    MEDIA_TYPES.iter().any(|prefix| {
        content_type
            .get(..prefix.len())
            .is_some_and(|head| head.eq_ignore_ascii_case(prefix))
    })
}

/// A media part with its place in the ZIP directory.
pub(super) struct Selected {
    pub entry: usize,
    pub item: MediaItemModel,
}

impl LeanIndex<'_> {
    /// The reachable internal file parts that are media, by partname. A part counts when its
    /// content type is an image, audio or video type or an image, audio, video or media
    /// relationship names it; thumbnails never count.
    pub(super) fn select_media(&self) -> Res<Vec<Selected>> {
        let mut by_relationship: FxHashSet<u32> = FxHashSet::default();
        let mut thumbnails: FxHashSet<u32> = FxHashSet::default();
        let mut note = |rels: &Rels| {
            for rel in &rels.list {
                let RelTarget::Part(part) = rel.target else {
                    continue;
                };
                if MEDIA_RELATIONSHIPS.contains(&rel.reltype.as_str()) {
                    by_relationship.insert(part);
                } else if rel.reltype == rt::THUMBNAIL {
                    thumbnails.insert(part);
                }
            }
        };
        note(&self.root);
        for part in &self.parts {
            note(&part.rels);
        }

        let mut chosen: Vec<Selected> = Vec::new();
        for (id, part) in self.parts.iter().enumerate() {
            let id = id as u32;
            if thumbnails.contains(&id)
                || is_thumbnail_member(part.partname.trim_start_matches('/'))
            {
                continue;
            }
            if !by_relationship.contains(&id) && !is_media_type(&part.content_type) {
                continue;
            }
            let entry = &self.zip.entries()[part.entry];
            chosen.push(Selected {
                entry: part.entry,
                item: MediaItemModel {
                    partname: part.partname.clone(),
                    content_type: Some(part.content_type.to_string()),
                    compressed_size: entry.compressed_size(),
                    stored_size: entry.file_size(),
                    output_name: None,
                },
            });
        }
        chosen.sort_by(|a, b| a.item.partname.cmp(&b.item.partname));

        let wanted: FxHashSet<&str> = chosen
            .iter()
            .map(|s| s.item.partname.trim_start_matches('/'))
            .collect();
        let mut seen: FxHashSet<&str> = FxHashSet::default();
        for name in self.zip.names() {
            if wanted.contains(name) && !seen.insert(name) {
                return Err(FastError::Core(crate::error::Error::BadZip(format!(
                    "the archive holds more than one member named {name:?}"
                ))));
            }
        }
        Ok(chosen)
    }
}

/// Why an extraction failed.
#[derive(Debug)]
pub enum MediaError {
    /// The package, or a limit of [`super::budget`].
    Fast(FastError),
    /// The destination refused something; `path` is the destination or the file concerned.
    Os { error: io::Error, path: PathBuf },
    /// A file of a planned name is already there.
    Exists(PathBuf),
    /// The destination directory is no longer the one the call started with.
    Moved(PathBuf),
    /// `cause` ended the extraction and a file it had created could not be removed.
    Cleanup {
        path: PathBuf,
        error: io::Error,
        cause: Box<MediaError>,
    },
}

impl fmt::Display for MediaError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            MediaError::Fast(e) => write!(f, "{e}"),
            MediaError::Os { error, path } => write!(f, "{}: {error}", path.display()),
            MediaError::Exists(path) => write!(f, "{} exists", path.display()),
            MediaError::Moved(path) => {
                write!(f, "{} changed while media was extracted", path.display())
            }
            MediaError::Cleanup { path, error, cause } => write!(
                f,
                "{cause}; the file {} it had written could not be removed: {error}",
                path.display()
            ),
        }
    }
}

impl std::error::Error for MediaError {}

impl From<FastError> for MediaError {
    fn from(e: FastError) -> MediaError {
        MediaError::Fast(e)
    }
}

impl From<Error> for MediaError {
    fn from(e: Error) -> MediaError {
        MediaError::Fast(e.into())
    }
}

fn unsafe_name(name: &str, why: &str) -> FastError {
    FastError::Core(Error::BadZip(format!("unsafe member name {name:?}: {why}")))
}

fn percent_decoded(component: &str) -> Vec<u8> {
    let bytes = component.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut at = 0;
    while at < bytes.len() {
        let hex = |b: u8| (b as char).to_digit(16).map(|d| d as u8);
        if bytes[at] == b'%'
            && let (Some(high), Some(low)) = (
                bytes.get(at + 1).copied().and_then(hex),
                bytes.get(at + 2).copied().and_then(hex),
            )
        {
            out.push(high * 16 + low);
            at += 3;
            continue;
        }
        out.push(bytes[at]);
        at += 1;
    }
    out
}

pub(super) fn check_name(name: &str) -> Result<(), FastError> {
    if name.starts_with('/') {
        return Err(unsafe_name(name, "absolute"));
    }
    if name.contains(':') {
        return Err(unsafe_name(name, "drive or colon syntax"));
    }
    if name.contains('\\') {
        return Err(unsafe_name(name, "backslash"));
    }
    if name.chars().any(char::is_control) {
        return Err(unsafe_name(name, "control character"));
    }
    let trimmed = name.strip_suffix('/').unwrap_or(name);
    for component in trimmed.split('/') {
        if component.is_empty() {
            return Err(unsafe_name(name, "empty component"));
        }
        if component == "." || component == ".." {
            return Err(unsafe_name(name, "dot component"));
        }
        let decoded = percent_decoded(component);
        if decoded
            .iter()
            .any(|&b| b == b'/' || b == b'\\' || b < 0x20 || b == 0x7f)
        {
            return Err(unsafe_name(name, "encoded separator or control character"));
        }
        if decoded == b"." || decoded == b".." {
            return Err(unsafe_name(name, "encoded dot component"));
        }
    }
    Ok(())
}

/// Every member name of the archive, as stored and as read, is a plain relative path.
fn check_member_names(zip: &ZipArchive<'_>) -> Result<(), FastError> {
    for entry in zip.entries() {
        check_name(entry.original_name())?;
        check_name(&entry.name)?;
        if entry.name_altered() {
            return Err(unsafe_name(
                entry.original_name(),
                "sanitising changed the name",
            ));
        }
    }
    Ok(())
}

const DEVICES: [&str; 4] = ["CON", "PRN", "AUX", "NUL"];

fn is_device(base: &str) -> bool {
    let stem = base.split('.').next().unwrap_or(base).to_ascii_uppercase();
    DEVICES.contains(&stem.as_str())
        || (stem.len() == 4
            && (stem.starts_with("COM") || stem.starts_with("LPT"))
            && stem.as_bytes()[3].is_ascii_digit()
            && stem.as_bytes()[3] != b'0')
}

/// The file name a part's basename flattens to: ASCII letters, digits and `._-` stay, every other
/// byte of the UTF-8 name is written `%HH`.
pub(super) fn natural_name(partname: &str) -> Result<String, FastError> {
    let base = partname.rsplit('/').next().unwrap_or(partname);
    let mut out = String::with_capacity(base.len());
    for &b in base.as_bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-') {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    let why = if out.is_empty() {
        Some("it has no file name")
    } else if out.ends_with('.') {
        Some("its file name ends with a dot")
    } else if is_device(&out) {
        Some("its file name is a Windows device name")
    } else if out.len() > MAX_NAME_BYTES {
        Some("its file name is too long")
    } else {
        None
    };
    match why {
        Some(why) => Err(unsafe_name(partname, why)),
        None => Ok(out),
    }
}

fn with_suffix(name: &str, n: usize) -> String {
    match name.rfind('.').filter(|&dot| dot > 0) {
        Some(dot) => format!("{}~{n}{}", &name[..dot], &name[dot..]),
        None => format!("{name}~{n}"),
    }
}

/// One output name per part, in order: the first part of a name, ignoring ASCII case, keeps it
/// and every later one takes the first `~2`, `~3`, ... that no part's own name uses.
pub(super) fn output_names(partnames: &[&str]) -> Result<Vec<String>, FastError> {
    let natural = partnames
        .iter()
        .map(|p| natural_name(p))
        .collect::<Result<Vec<_>, _>>()?;
    let mut taken: FxHashSet<String> = natural.iter().map(|n| n.to_ascii_lowercase()).collect();
    let mut claimed: FxHashSet<String> = FxHashSet::default();
    let mut out = Vec::with_capacity(natural.len());
    for name in natural {
        if claimed.insert(name.to_ascii_lowercase()) {
            out.push(name);
            continue;
        }
        let chosen = (2..)
            .map(|n| with_suffix(&name, n))
            .find(|candidate| !taken.contains(&candidate.to_ascii_lowercase()))
            .expect("an unbounded range");
        taken.insert(chosen.to_ascii_lowercase());
        claimed.insert(chosen.to_ascii_lowercase());
        out.push(chosen);
    }
    Ok(out)
}

/// The first planned name a directory listing already holds, ignoring ASCII case; `present` is
/// lower case.
pub(super) fn first_taken<'n>(
    names: &'n [String],
    present: &FxHashSet<String>,
) -> Option<&'n String> {
    names
        .iter()
        .find(|n| present.contains(&n.to_ascii_lowercase()))
}

fn open_new(path: &Path) -> io::Result<File> {
    OpenOptions::new().write(true).create_new(true).open(path)
}

type Opener<'o> = dyn Fn(&Path) -> io::Result<File> + Sync + 'o;

/// The files an extraction has created, removed again unless the extraction finished.
pub(super) struct Created<'a>(pub(super) &'a Mutex<Vec<PathBuf>>);

impl Created<'_> {
    /// Removes every file; the first one that cannot be removed is returned.
    pub(super) fn remove_all(&self) -> Option<(PathBuf, io::Error)> {
        let paths = std::mem::take(&mut *self.0.lock().unwrap_or_else(|e| e.into_inner()));
        let mut first = None;
        for path in paths {
            match std::fs::remove_file(&path) {
                Ok(()) => {}
                Err(e) if e.kind() == io::ErrorKind::NotFound => {}
                Err(e) => {
                    first.get_or_insert((path, e));
                }
            }
        }
        first
    }
}

impl Created<'_> {
    /// The extraction finished: the files stay.
    fn keep(&self) {
        self.0.lock().unwrap_or_else(|e| e.into_inner()).clear();
    }
}

impl Drop for Created<'_> {
    fn drop(&mut self) {
        self.remove_all();
    }
}

impl LeanIndex<'_> {
    /// Writes every media part to its own file in the existing directory `dest` and returns the
    /// parts, by partname, with the name each was written under. A failure removes the files
    /// written so far.
    pub fn extract_media(
        &self,
        dest: &Path,
        workers: usize,
    ) -> Result<Vec<MediaItemModel>, MediaError> {
        self.extract_media_with(dest, workers, &open_new)
    }

    pub(super) fn extract_media_with(
        &self,
        dest: &Path,
        workers: usize,
        opener: &Opener<'_>,
    ) -> Result<Vec<MediaItemModel>, MediaError> {
        let shared = Shared::new(self);
        presentation_part(&Scope::new(self, &shared, Vec::new()))?;
        check_member_names(&self.zip)?;
        let selected = self.select_media()?;
        let mut declared = 0u64;
        for s in &selected {
            declared = declared
                .checked_add(s.item.stored_size)
                .filter(|&total| total <= MAX_EXTRACT_BYTES)
                .ok_or_else(|| {
                    FastError::Budget(format!(
                        "the media would take more than {MAX_EXTRACT_BYTES} bytes"
                    ))
                })?;
        }
        let partnames: Vec<&str> = selected.iter().map(|s| s.item.partname.as_str()).collect();
        let names = output_names(&partnames)?;

        let os = |error| MediaError::Os {
            error,
            path: dest.to_owned(),
        };
        let canonical = std::fs::canonicalize(dest).map_err(os)?;
        let present: FxHashSet<String> = std::fs::read_dir(&canonical)
            .map_err(os)?
            .map(|entry| entry.map(|e| e.file_name().to_string_lossy().to_ascii_lowercase()))
            .collect::<io::Result<_>>()
            .map_err(os)?;
        if let Some(name) = first_taken(&names, &present) {
            return Err(MediaError::Exists(dest.join(name)));
        }

        let created = Mutex::new(Vec::new());
        let rollback = Created(&created);
        let failed = AtomicUsize::new(usize::MAX);
        let jobs: Vec<(usize, &super::media::Selected, &String)> = selected
            .iter()
            .zip(&names)
            .enumerate()
            .map(|(at, (s, n))| (at, s, n))
            .collect();
        let done = map_largest_first_with_state(
            &jobs,
            workers,
            2,
            |(_, s, _)| s.item.stored_size as usize,
            || (),
            |_, &(at, selected, name)| -> Option<Result<(), MediaError>> {
                if at > failed.load(Ordering::Relaxed) {
                    return None;
                }
                let outcome =
                    self.write_one(selected.entry, &canonical, dest, name, opener, &created);
                if outcome.is_err() {
                    failed.fetch_min(at, Ordering::Relaxed);
                }
                Some(outcome)
            },
        );

        let mut error = done.into_iter().flatten().find_map(Result::err);
        if error.is_none() && std::fs::canonicalize(dest).ok().as_deref() != Some(&canonical) {
            error = Some(MediaError::Moved(dest.to_owned()));
        }
        if let Some(cause) = error {
            return Err(match rollback.remove_all() {
                Some((path, error)) => MediaError::Cleanup {
                    path,
                    error,
                    cause: Box::new(cause),
                },
                None => cause,
            });
        }
        rollback.keep();
        Ok(selected
            .into_iter()
            .zip(names)
            .map(|(s, name)| MediaItemModel {
                output_name: Some(name),
                ..s.item
            })
            .collect())
    }

    fn write_one(
        &self,
        entry: usize,
        canonical: &Path,
        dest: &Path,
        name: &str,
        opener: &Opener<'_>,
        created: &Mutex<Vec<PathBuf>>,
    ) -> Result<(), MediaError> {
        let path = canonical.join(name);
        let shown = dest.join(name);
        let mut file = opener(&path).map_err(|error| {
            if error.kind() == io::ErrorKind::AlreadyExists {
                MediaError::Exists(shown.clone())
            } else {
                MediaError::Os {
                    error,
                    path: shown.clone(),
                }
            }
        })?;
        created.lock().unwrap_or_else(|e| e.into_inner()).push(path);
        self.zip
            .stream_member(entry, &mut |chunk| io::Write::write_all(&mut file, chunk))
            .map_err(|e| match e {
                StreamError::Zip(e) => MediaError::from(e),
                StreamError::Sink(error) => MediaError::Os { error, path: shown },
            })
    }
}
