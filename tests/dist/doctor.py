"""A copy of a wheel or sdist with planted faults, to prove a check catches them."""

from __future__ import annotations

import io
import pathlib
import tarfile
import zipfile


def wheel_with(
    source: pathlib.Path,
    into: pathlib.Path,
    *,
    add: dict[str, bytes] | None = None,
    remove: tuple[str, ...] = (),
    replace: dict[str, object] | None = None,
) -> pathlib.Path:
    target = into / source.name
    replace = replace or {}
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as dst:
        names = src.namelist()
        for wanted in (*remove, *replace):
            if not any(n.endswith(wanted) for n in names):
                raise AssertionError(f"the wheel holds no {wanted}")
        for name in names:
            if name.endswith(remove) if remove else False:
                continue
            data = src.read(name)
            for suffix, change in replace.items():
                if name.endswith(suffix):
                    data = change(data)
            dst.writestr(name, data)
        for name, data in (add or {}).items():
            dst.writestr(name, data)
    return target


def sdist_with(
    source: pathlib.Path,
    into: pathlib.Path,
    *,
    add: dict[str, bytes] | None = None,
    remove: tuple[str, ...] = (),
) -> pathlib.Path:
    target = into / source.name
    root = source.name[: -len(".tar.gz")]
    with tarfile.open(source) as src, tarfile.open(target, "w:gz") as dst:
        for member in src.getmembers():
            if remove and member.name.endswith(remove):
                continue
            body = src.extractfile(member) if member.isfile() else None
            dst.addfile(member, body)
        for name, data in (add or {}).items():
            info = tarfile.TarInfo(f"{root}/{name}")
            info.size = len(data)
            dst.addfile(info, io.BytesIO(data))
    return target
