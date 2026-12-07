"""What a wheel and the sdist must hold. Standard library only: the wheel lane's environment
holds pytest and the wheel."""

from __future__ import annotations

import email
import os
import pathlib
import platform
import re
import subprocess
import sys
import tarfile
import zipfile

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parents[2]
DIST_ENV = "RUSTY_PPTX_DIST"
PACKAGE = REPO / "python" / "rusty_pptx"
CORE_TEMPLATES = REPO / "crates" / "rusty-pptx-core" / "templates"
EXTENSIONS = ("rusty_pptx/_native.abi3.so", "rusty_pptx/_native.pyd")
PLATFORM_TAG = re.compile(
    r"^(macosx_\d+_\d+_(x86_64|arm64)"
    r"|(manylinux(_\d+_\d+|2014)|musllinux_\d+_\d+|linux)_(x86_64|aarch64)"
    r"|win_(amd64|arm64))$"
)
# What the extension may load: parts of the operating system and the C runtime, no C library
# of our own choosing (libxml2, FreeType, zlib, zstd need a decision).
SYSTEM_LIBRARIES = {
    "darwin": re.compile(r"^/usr/lib/(libSystem\.B|libiconv\.2)\.dylib$"),
    "linux": re.compile(
        r"^(lib(c|m|dl|rt|pthread|util|gcc_s)\.so\.\d+|ld-linux[\w-]*\.so\.\d+)$"
    ),
    # musl's one library, under the names it goes by. The musllinux policy lists no libgcc_s:
    # the extension carries the GCC runtime itself.
    "musllinux": re.compile(r"^(ld-musl-\w+\.so\.1|libc(\.musl-\w+)?\.so(\.1)?)$"),
    # python3.dll is the stable ABI's; VCRUNTIME140.dll ships with CPython for Windows.
    "win32": re.compile(
        r"(?i)^(python3|vcruntime140|kernel32|ntdll|advapi32|userenv|ws2_32|bcrypt"
        r"|bcryptprimitives|ole32|shell32|api-ms-win-[\w-]+)\.dll$"
    ),
}


BUNDLED_DIR = "rusty_pptx.libs/"


def dist_dir() -> pathlib.Path:
    return pathlib.Path(os.environ.get(DIST_ENV) or REPO / "dist")


def wheels(directory: pathlib.Path) -> list[pathlib.Path]:
    return sorted(directory.glob("rusty_pptx-*.whl"))


def sdists(directory: pathlib.Path) -> list[pathlib.Path]:
    return sorted(directory.glob("rusty_pptx-*.tar.gz"))


def host_wheel(candidates: list[pathlib.Path]) -> pathlib.Path:
    """The one wheel of `candidates` this interpreter's platform installs."""
    machine = platform.machine().lower()
    machine = {"amd64": "x86_64"}.get(machine, machine)
    if sys.platform == "darwin":
        wanted = rf"macosx_\d+_\d+_{machine}"
    elif sys.platform == "win32":
        wanted = "win_arm64" if machine == "arm64" else "win_amd64"
    else:
        libc = "(many|)linux" if platform.libc_ver()[0] else "musllinux"
        wanted = rf"{libc}[0-9_]*_{machine}"
    fit = [w for w in candidates if re.search(rf"[-.]{wanted}(\.|$)", w.stem)]
    if len(fit) != 1:
        raise AssertionError(
            f"{len(fit)} wheels for {sys.platform} {machine} in "
            f"{[w.name for w in candidates]}; exactly one is needed"
        )
    return fit[0]


def project() -> dict:
    return tomllib.loads((REPO / "pyproject.toml").read_text("utf-8"))["project"]


def version() -> str:
    cargo = tomllib.loads((REPO / "Cargo.toml").read_text("utf-8"))
    return cargo["workspace"]["package"]["version"]


def licence_files() -> list[str]:
    return sorted(
        {
            path.relative_to(REPO).as_posix()
            for pattern in project()["license-files"]
            for path in REPO.glob(pattern)
        }
    )


def python_files() -> dict[str, bytes]:
    """Every file of the Python package as the checkout holds it, by wheel member name."""
    return {
        path.relative_to(PACKAGE.parent).as_posix(): path.read_bytes()
        for path in sorted(PACKAGE.rglob("*"))
        if path.is_file()
        and (path.suffix in (".py", ".pyi") or path.name == "py.typed")
        or path.is_file()
        and path.is_relative_to(PACKAGE / "templates")
    }


def _dist_info(names: list[str]) -> str:
    found = {n.split("/", 1)[0] for n in names if ".dist-info/" in n}
    if len(found) != 1:
        raise AssertionError(f"one dist-info directory expected, found {sorted(found)}")
    return found.pop()


def metadata_problems(wheel: pathlib.Path) -> list[str]:
    found = []
    expected = project()
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        info = _dist_info(names)
        meta = email.message_from_bytes(archive.read(f"{info}/METADATA"))
        tags = email.message_from_bytes(archive.read(f"{info}/WHEEL"))

        def same(field: str, got, want) -> None:
            if got != want:
                found.append(f"{field} is {got!r}, expected {want!r}")

        same("Name", meta["Name"], "rusty-pptx")
        same("Version", meta["Version"], version())
        extras = expected.get("optional-dependencies", {})
        required = meta.get_all("Requires-Dist", [])
        runtime = [r for r in required if "extra ==" not in r]
        same("Requires-Dist", runtime, [])
        same(
            "Requires-Dist of the extras",
            sorted(r for r in required if r not in runtime),
            sorted(
                f"{requirement} ; extra == '{extra}'"
                for extra, requirements in extras.items()
                for requirement in requirements
            ),
        )
        same(
            "Provides-Extra",
            sorted(meta.get_all("Provides-Extra", [])),
            sorted(extras),
        )
        same("Requires-Python", meta["Requires-Python"], ">=3.9")
        same("License-Expression", meta["License-Expression"], "MIT")
        same("Summary", meta["Summary"], expected.get("description"))
        same(
            "Project-URL",
            sorted(meta.get_all("Project-URL", [])),
            sorted(f"{k}, {v}" for k, v in expected.get("urls", {}).items()),
        )
        same(
            "Classifier",
            sorted(meta.get_all("Classifier", [])),
            sorted(expected["classifiers"]),
        )
        listed = sorted(meta.get_all("License-File", []))
        same("License-File", listed, licence_files())
        for name in listed:
            member = f"{info}/licenses/{name}"
            if member not in names:
                found.append(f"{member} is missing")
            elif archive.read(member) != (REPO / name).read_bytes():
                found.append(f"{member} differs from the checkout")

    *_, python, abi, platforms = wheel.stem.split("-")
    if (python, abi) != ("cp39", "abi3"):
        found.append(f"{wheel.name} is tagged {python}-{abi}, expected cp39-abi3")
    for tag in platforms.split("."):
        if not PLATFORM_TAG.match(tag):
            found.append(f"unknown platform tag {tag}")
    same_tags = sorted(f"{python}-{abi}-{tag}" for tag in platforms.split("."))
    if sorted(tags.get_all("Tag", [])) != same_tags:
        found.append(f"WHEEL tags {tags.get_all('Tag')} differ from the file name")
    if tags["Root-Is-Purelib"] != "false":
        found.append("Root-Is-Purelib is not false")
    return found


def content_problems(wheel: pathlib.Path) -> list[str]:
    found = []
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if not n.endswith("/")]
        info = _dist_info(names)
        extensions = [n for n in names if n in EXTENSIONS]
        if len(extensions) != 1:
            found.append(f"one abi3 extension expected, found {extensions}")
        allowed = re.compile(
            rf"^{re.escape(info)}/(METADATA|WHEEL|RECORD|licenses/.+|sboms/.+)$"
        )
        expected = python_files()
        packaged = {n for n in names if not allowed.match(n)} - set(extensions)
        packaged = {n for n in packaged if not n.startswith(BUNDLED_DIR)}
        found += [
            f"missing from the wheel: {n}" for n in sorted(set(expected) - packaged)
        ]
        found += [
            f"not part of the package: {n}" for n in sorted(packaged - set(expected))
        ]
        found += [
            f"{n} differs from the checkout"
            for n in sorted(packaged & set(expected))
            if archive.read(n) != expected[n]
        ]
        found += [
            f"{n} must not be redistributed"
            for n in names
            if n.rsplit("/", 1)[-1].lower() == "calibriz.ttf"
        ]
        found += bundle_problems([n for n in names if n.startswith(BUNDLED_DIR)])
        if extensions:
            binary = archive.read(extensions[0])
            for path in sorted(CORE_TEMPLATES.rglob("*")):
                if not path.is_file():
                    continue
                name = path.relative_to(CORE_TEMPLATES).as_posix()
                data, member = path.read_bytes(), f"rusty_pptx/templates/{name}"
                if member in names:
                    if archive.read(member) != data:
                        found.append(f"{member} differs from the core's template")
                elif data not in binary:
                    found.append(f"template {name} is neither shipped nor compiled in")
    return found


def system_of(wheel: pathlib.Path) -> str:
    """The `sys.platform` a wheel's tag installs on."""
    tag = wheel.stem.rsplit("-", 1)[-1]
    if tag.startswith("macosx_"):
        return "darwin"
    if tag.startswith("win_"):
        return "win32"
    return "musllinux" if tag.startswith("musllinux_") else "linux"


def bundle_problems(members: list[str]) -> list[str]:
    """No wheel carries a library of its own, whatever the library is called."""
    return [
        f"{member} is a bundled library: no wheel carries one" for member in members
    ]


def wheel_bundled(wheel: pathlib.Path) -> list[str]:
    """The file names under `rusty_pptx.libs/`, which the extension may load by name."""
    with zipfile.ZipFile(wheel) as archive:
        return [
            n[len(BUNDLED_DIR) :]
            for n in archive.namelist()
            if n.startswith(BUNDLED_DIR) and not n.endswith("/")
        ]


def loaded_libraries(extension: pathlib.Path, system: str) -> list[str]:
    """The shared libraries the extension names: `otool` for a Mach-O file (macOS only),
    `readelf` for ELF of any architecture, pefile for a DLL."""
    if system == "win32":
        import pefile

        image = pefile.PE(str(extension))
        entries = getattr(image, "DIRECTORY_ENTRY_IMPORT", [])
        entries += getattr(image, "DIRECTORY_ENTRY_DELAY_IMPORT", [])
        names = [entry.dll.decode("ascii") for entry in entries]
        image.close()
        return names
    if system == "darwin":
        lines = _output(["otool", "-L", str(extension)]).splitlines()[1:]
        named = [line.split(" (compatibility")[0].strip() for line in lines]
        return [n for n in named if not n.startswith("@rpath/rusty_pptx.")]
    text = _output(["readelf", "-d", str(extension)])
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", text)


def wheel_libraries(wheel: pathlib.Path, into: pathlib.Path) -> list[str]:
    with zipfile.ZipFile(wheel) as archive:
        (member,) = [n for n in archive.namelist() if n in EXTENSIONS]
        extension = archive.extract(member, into)
    return loaded_libraries(pathlib.Path(extension), system_of(wheel))


def _output(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout


def library_problems(
    libraries: list[str], system: str, bundled: list[str] = ()
) -> list[str]:
    """What the extension loads: the platform's own libraries. A library the wheel carries fails
    even when it is named like one of them: the loader would take ours, not the system's."""
    if not libraries:
        return ["no linked library was read: the reader is broken"]
    allowed = SYSTEM_LIBRARIES[system]
    found = [f"links {name}" for name in libraries if not allowed.match(name)]
    return found + [f"carries {name}" for name in bundled]


def sdist_problems(sdist: pathlib.Path) -> list[str]:
    found = []
    root = sdist.name[: -len(".tar.gz")]
    with tarfile.open(sdist) as archive:
        members = [m.name for m in archive.getmembers() if m.isfile()]
    outside = [m for m in members if not m.startswith(root + "/")]
    found += [f"outside {root}/: {m}" for m in outside]
    names = {m[len(root) + 1 :] for m in members}
    required = {
        "PKG-INFO",
        "pyproject.toml",
        "Cargo.toml",
        "Cargo.lock",
        # compiled into the binding and read by its macros (crates/rusty-pptx-py/src/kit/mod.rs)
        "contracts/public.json",
        "contracts/private-signatures.json",
        "contracts/oxml.json",
        "crates/rusty-pptx-py/Cargo.toml",
        "crates/rusty-pptx-core/Cargo.toml",
        "vendor/skrifa/Cargo.toml",
        "vendor/skrifa-freetype-2.14.3.patch",
        *licence_files(),
    }
    for tree in ("vendor/skrifa/src", "crates/rusty-pptx-core/templates"):
        required |= {
            p.relative_to(REPO).as_posix()
            for p in (REPO / tree).rglob("*")
            if p.is_file()
        }
    required |= {f"python/{n}" for n in python_files()}
    found += [f"missing from the sdist: {n}" for n in sorted(required - names)]
    for name in sorted(names):
        lower = name.lower()
        if lower.rsplit("/", 1)[-1] == "calibriz.ttf":
            found.append(f"{name} must not be redistributed")
        elif lower.endswith((".ttf", ".otf", ".ttc")):
            found.append(f"{name}: the sdist carries no font")
        elif lower.endswith((".pptx", ".potx", ".pptm")) and not name.endswith(
            "templates/default.pptx"
        ):
            found.append(f"{name}: the sdist carries no corpus deck")
        elif "tests" in name.split("/")[:-1] or name.split("/", 1)[0] in (
            "features",
            "bench",
            "fuzz",
        ):
            found.append(f"{name}: the sdist carries no test tree")
    return found
