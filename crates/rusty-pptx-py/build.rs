use std::path::Path;
use std::process::Command;

use sha2::{Digest, Sha256};

// Must match tests/oracle/harness.py::source_hash, which the differential harness compares
// with the installed wheel's `_native.__source_hash__` to refuse a stale candidate.
// Cargo reads `.cargo/config` as well, and prefers it when both exist.
const SOURCES: [&str; 13] = [
    ".cargo/config",
    ".cargo/config.toml",
    "crates",
    "python",
    "vendor",
    "Cargo.toml",
    "Cargo.lock",
    "rust-toolchain.toml",
    "pyproject.toml",
    "contracts/public.json",
    "contracts/private-signatures.json",
    "contracts/oxml.json",
    "contracts/docstrings.json",
];

fn source_hash(root: &Path) -> String {
    let listed = Command::new("git")
        .arg("-C")
        .arg(root)
        .args([
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
        ])
        .args(SOURCES)
        .output();
    let listed = match listed {
        Ok(out) if out.status.success() => out.stdout,
        _ => return "unknown: not built from a git checkout".to_string(),
    };
    let mut paths: Vec<&str> = listed
        .split(|b| *b == 0)
        .filter(|p| !p.is_empty())
        .map(|p| std::str::from_utf8(p).expect("utf-8 path"))
        .collect();
    paths.sort_unstable();
    paths.dedup();
    let mut total = Sha256::new();
    for path in paths {
        let file = root.join(path);
        let digest = match std::fs::read(&file) {
            Ok(bytes) => format!("{:x}", Sha256::digest(&bytes)),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => "deleted".to_string(),
            Err(e) => panic!("failed to read {}: {e}", file.display()),
        };
        total.update(path.as_bytes());
        total.update(b"\0");
        total.update(digest.as_bytes());
        total.update(b"\n");
    }
    format!("{:x}", total.finalize())
}

fn git_text(root: &Path, args: &[&str]) -> Option<String> {
    let output = Command::new("git")
        .arg("-C")
        .arg(root)
        .args(args)
        .output()
        .ok()?;
    if !output.status.success() {
        return None;
    }
    String::from_utf8(output.stdout).ok()
}

fn watch_git_membership(root: &Path) {
    // The fingerprint includes the Git file list. Its membership can change when source paths
    // and contents stay put, for example when staging a previously ignored file.
    let Some(metadata) = git_text(
        root,
        &[
            "rev-parse",
            "--path-format=absolute",
            "--git-path",
            "index",
            "--git-path",
            "info/exclude",
            "--git-path",
            "config",
        ],
    ) else {
        return; // A source distribution can be built without Git metadata.
    };
    for path in metadata.lines() {
        println!("cargo:rerun-if-changed={path}");
    }
    if root.join(".git").is_file() {
        println!("cargo:rerun-if-changed={}", root.join(".git").display());
    }
    println!(
        "cargo:rerun-if-changed={}",
        root.join(".gitignore").display()
    );
    println!("cargo:rerun-if-env-changed=GIT_INDEX_FILE");
    println!("cargo:rerun-if-env-changed=XDG_CONFIG_HOME");
    println!("cargo:rerun-if-env-changed=HOME");
    if let Some(excludes) = git_text(root, &["config", "--path", "--get", "core.excludesFile"]) {
        println!(
            "cargo:rerun-if-changed={}",
            root.join(excludes.trim_end_matches(['\r', '\n'])).display()
        );
        return;
    }

    let default = match std::env::var("XDG_CONFIG_HOME") {
        Ok(dir) if !dir.is_empty() => format!("{dir}/git/ignore"),
        _ => "~/.config/git/ignore".to_string(),
    };
    // Let Git expand its own home-directory spelling. An absent default file is common;
    // registering it as a Cargo input would make every following build dirty.
    if let Some(excludes) = git_text(
        root,
        &[
            "config",
            "--path",
            "--default",
            &default,
            "--get",
            "core.excludesFile",
        ],
    ) {
        let path = root.join(excludes.trim_end_matches(['\r', '\n']));
        if path.is_file() {
            println!("cargo:rerun-if-changed={}", path.display());
        }
    }
}

fn main() {
    // pip on a free-threaded CPython finds no abi3 wheel it can use and builds the sdist, where
    // PyO3 alone would drop `abi3` and build a module nobody has tested without the GIL:
    // `reclaim` counts running entries, and `registry` reads reference counts, on its strength.
    if pyo3_build_config::get().is_free_threaded() {
        println!(
            "cargo::error=free-threaded CPython is not supported; use a CPython build with the GIL, 3.9 or later."
        );
    }
    pyo3_build_config::add_extension_module_link_args();
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let root = root.canonicalize().expect("repository root");
    for source in SOURCES {
        println!("cargo:rerun-if-changed={}", root.join(source).display());
    }
    watch_git_membership(&root);
    println!(
        "cargo:rustc-env=RUSTY_PPTX_SOURCE_HASH={}",
        source_hash(&root)
    );
    // What the differential harness checks before it trusts a candidate to stand for a release.
    println!(
        "cargo:rustc-env=RUSTY_PPTX_PROFILE={}",
        std::env::var("PROFILE").unwrap_or_default()
    );
    println!(
        "cargo:rustc-env=RUSTY_PPTX_OPT_LEVEL={}",
        std::env::var("OPT_LEVEL").unwrap_or_default()
    );
    println!(
        "cargo:rustc-env=RUSTY_PPTX_DEBUG_ASSERTIONS={}",
        std::env::var_os("CARGO_CFG_DEBUG_ASSERTIONS").is_some()
    );
}
