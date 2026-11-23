"""
Build the release artifacts so PyPI accepts them.

Project metadata lives in ``pyproject.toml`` (``setup.py`` is now a shim), but
two quirks on this machine still make a plain ``python -m build`` unusable:

* setuptools 84 (in the InferenceAPI env) writes ``Metadata-Version: 2.4``,
  which the installed twine/pkginfo cannot parse;
* setuptools 65 (the Microsoft Store Python) parses fine but names the
  artifacts ``humblebundle.py-<ver>``, while PyPI requires the PEP 625
  normalized ``humblebundle_py-<ver>``.

So: build with setuptools 65, then rename the artifacts (and the wheel's
``.dist-info`` directory / ``RECORD`` entries) to the normalized name.

If a modern build backend is available, ``python -m build`` produces correctly
normalized artifacts on its own and this script can be retired.

The build subprocess uses the interpreter running this script. Set the
``BUILD_PY`` environment variable to point at a different interpreter (for
example one that has setuptools 65 installed).

Usage:
    python build_release.py
"""

import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist")
# Interpreter used to run ``setup.py``. Defaults to the interpreter running
# this script; override with the ``BUILD_PY`` environment variable when a
# specific interpreter (e.g. one pinned to setuptools 65) is required.
BUILD_PY = os.environ.get("BUILD_PY") or sys.executable

RAW_NAME = "humblebundle.py"
NORMALIZED = "humblebundle_py"


def version() -> str:
    init = os.path.join(ROOT, "humblebundle", "__init__.py")
    with open(init, encoding="utf-8") as handle:
        text = handle.read()
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if match is None:
        raise SystemExit("could not find __version__ in humblebundle/__init__.py")
    return match.group(1)


def build(ver: str) -> tuple[str, str]:
    for path in ("dist", "build"):
        shutil.rmtree(os.path.join(ROOT, path), ignore_errors=True)
    for name in os.listdir(ROOT):
        if name.endswith(".egg-info") or name == "__pycache__":
            shutil.rmtree(os.path.join(ROOT, name), ignore_errors=True)

    subprocess.run(
        [BUILD_PY, "setup.py", "-q", "sdist", "bdist_wheel"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return (
        os.path.join(DIST, f"{RAW_NAME}-{ver}-py3-none-any.whl"),
        os.path.join(DIST, f"{RAW_NAME}-{ver}.tar.gz"),
    )


def fix_wheel(path: str, ver: str) -> str:
    """Rename the dist-info directory and its RECORD entries, then the file."""
    old_info = f"{RAW_NAME}-{ver}.dist-info"
    new_info = f"{NORMALIZED}-{ver}.dist-info"
    target = os.path.join(DIST, f"{NORMALIZED}-{ver}-py3-none-any.whl")

    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for item in source.infolist():
            name = item.filename.replace(old_info, new_info)
            data = source.read(item.filename)
            if name.endswith("RECORD"):
                data = data.decode("utf-8").replace(old_info, new_info).encode("utf-8")
            info = zipfile.ZipInfo(name, date_time=item.date_time)
            info.external_attr = item.external_attr
            info.compress_type = zipfile.ZIP_DEFLATED
            out.writestr(info, data)

    os.remove(path)
    return target


def fix_sdist(path: str, ver: str) -> str:
    """Rename the root directory inside the tarball, then the file itself."""
    old_root = f"{RAW_NAME}-{ver}"
    new_root = f"{NORMALIZED}-{ver}"
    target = os.path.join(DIST, f"{NORMALIZED}-{ver}.tar.gz")

    handle, temp = tempfile.mkstemp(suffix=".tar.gz", dir=DIST)
    os.close(handle)
    try:
        with tarfile.open(path, "r:gz") as source, tarfile.open(temp, "w:gz") as out:
            for member in source.getmembers():
                extracted = source.extractfile(member) if member.isfile() else None
                data = extracted.read() if extracted is not None else None
                member.name = member.name.replace(old_root, new_root, 1)
                if member.linkname:
                    member.linkname = member.linkname.replace(old_root, new_root, 1)
                out.addfile(member, io.BytesIO(data) if data is not None else None)
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.remove(temp)

    os.remove(path)
    return target


def main() -> int:
    ver = version()
    wheel, sdist = build(ver)
    print("built:", os.path.basename(wheel), os.path.basename(sdist))
    print("normalized ->", os.path.basename(fix_wheel(wheel, ver)))
    print("normalized ->", os.path.basename(fix_sdist(sdist, ver)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
