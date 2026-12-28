"""The installable plugin package, built locally and reproducibly (P4-AC6).

The package is a zip of exactly the files the plugin needs at run time:
the manifest, the skills, the agents, the control module, the launcher, the
wake-up template, the README and the licence. Tests, caches, the Git
directory, local run state and the development documents stay out.

Two builds of the same commit are byte for byte the same: the entries are
sorted, every entry has the same fixed time and a fixed mode, nothing is
compressed (a deflate stream may differ between zlib versions), and no
comment or extra field is written. In a Git checkout the files are read
from the commit ``HEAD`` names, so uncommitted changes never slip in; they
are named in the report instead. Outside Git (an unpacked package) the
files on disk are used.

Nothing is uploaded, tagged or released: the zip is a file on this machine.
"""

from __future__ import annotations

import hashlib
import io
import os
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gvidanto import __version__, paths, proc
from gvidanto.errors import ProjectError, UsageError
from gvidanto.gitio import Git

#: Directories that belong to the package, relative to the plugin root.
INCLUDED_DIRECTORIES = (".claude-plugin", "agents", "gvidanto", "hooks", "scripts", "skills", "templates")
#: Single files that belong to the package.
INCLUDED_FILES = ("LICENSE", "README.md")
#: Names that never belong to it, wherever they appear.
EXCLUDED_PARTS = frozenset({"__pycache__", ".git", ".gvidanto", "tests", ".pytest_cache", ".mypy_cache"})
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".tmp", ".orig", ".rej")

#: The time of every entry: the earliest a zip can hold.
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
#: Regular files; the launcher may be run directly.
FILE_MODE = 0o644
SCRIPT_MODE = 0o755


@dataclass
class Package:
    """What one build wrote."""

    path: Path
    sha256: str
    files: list[str]
    source: str
    commit: str | None = None
    #: Packaged paths that differ in the work tree from the commit (not included).
    uncommitted: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "path": str(self.path),
            "sha256": self.sha256,
            "size": self.path.stat().st_size,
            "source": self.source,
            "commit": self.commit,
            "files": list(self.files),
            "uncommitted": list(self.uncommitted),
        }


def wanted(name: str) -> bool:
    """Whether a path relative to the plugin root (with ``/``) belongs to the package."""
    parts = name.split("/")
    if any(part in EXCLUDED_PARTS for part in parts) or name.endswith(EXCLUDED_SUFFIXES):
        return False
    return name in INCLUDED_FILES or (len(parts) > 1 and parts[0] in INCLUDED_DIRECTORIES)


def _mode(name: str) -> int:
    return SCRIPT_MODE if name.startswith("scripts/") and name.endswith(".py") else FILE_MODE


def _from_git(root: Path, runner: proc.Runner) -> tuple[dict[str, bytes], str, list[str]] | None:
    """The packaged files of ``HEAD`` with their bytes, the commit, and the paths changed since; ``None`` without Git."""
    git = Git(str(root), runner=runner)
    top = git.toplevel()
    if top is None or not paths.same_path(top, root):
        return None
    commit = git.read_raw(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"]).stdout.strip()
    if not commit:
        return None
    listing = git.read(["ls-tree", "-r", "-z", "--full-tree", "HEAD"])
    files: dict[str, bytes] = {}
    for entry in listing.split("\0"):
        if not entry:
            continue
        meta, _, name = entry.partition("\t")
        kind, blob = meta.split()[1:3]
        if kind == "blob" and wanted(name):
            files[name] = git.read_bytes(["cat-file", "-p", blob])
    status = git.read(["status", "--porcelain", "-z", "--no-renames", "--untracked-files=all"])
    changed = sorted({item[3:] for item in status.split("\0") if len(item) > 3 and wanted(item[3:])})
    return files, commit, changed


def _from_disk(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for name in INCLUDED_FILES:
        if (root / name).is_file():
            files[name] = (root / name).read_bytes()
    for directory in INCLUDED_DIRECTORIES:
        for folder, subfolders, names in os.walk(root / directory):
            subfolders[:] = sorted(item for item in subfolders if item not in EXCLUDED_PARTS)
            for item in names:
                relative = Path(folder, item).relative_to(root).as_posix()
                if wanted(relative):
                    files[relative] = Path(folder, item).read_bytes()
    return files


def archive_bytes(files: dict[str, bytes]) -> bytes:
    """The zip of ``files``: sorted, fixed time and mode, stored, no comment."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(f"gvidanto/{name}", date_time=FIXED_TIME)
            info.create_system = 3  # the same on every machine
            info.external_attr = (0o100000 | _mode(name)) << 16
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, files[name])
    return buffer.getvalue()


def build(out: os.PathLike[str] | str | None = None, *, root: Path | None = None,
          runner: proc.Runner = proc.run) -> Package:
    """Build the package into ``out`` (default ``dist`` in the current directory) and describe it."""
    source_root = Path(root) if root is not None else paths.plugin_root()
    manifest = paths.read_manifest(source_root)
    version = str(manifest.get("version") or __version__)
    target = Path(os.path.abspath(str(out))) if out is not None else Path.cwd() / "dist"
    # Every packaged folder, not only the module and the skills (review round 4 of P4, F2): a zip
    # written there would be packaged by the next build.
    inside = [name for name in INCLUDED_DIRECTORIES if paths.is_inside(target, source_root / name)]
    if inside:
        raise UsageError(f"the package is not written into a packaged directory ({inside[0]}/); nothing was built")
    found = _from_git(source_root, runner)
    if found is not None:
        files, commit, changed = found
        source = f"commit {commit}"
    else:
        files, commit, changed = _from_disk(source_root), None, []
        source = "files on disk (no Git checkout)"
    for needed in (paths.MANIFEST_RELATIVE.as_posix(), "scripts/gvidanto.py", "gvidanto/cli.py"):
        if needed not in files:
            raise ProjectError(f"the plugin is incomplete: {needed} is missing; nothing was built")
    target.mkdir(parents=True, exist_ok=True)
    data = archive_bytes(files)
    path = target / f"gvidanto-{version}.zip"
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    with open(temporary, "wb") as handle:
        handle.write(data)
    os.replace(temporary, path)
    return Package(path=path, sha256=hashlib.sha256(data).hexdigest(), files=sorted(files), source=source,
                   commit=commit, uncommitted=changed)


def render(package: Package) -> str:
    lines = [
        f"Package: {package.path}",
        f"SHA-256: {package.sha256}",
        f"Built from: {package.source}",
        f"Files ({len(package.files)}):",
        *(f"  {name}" for name in package.files),
    ]
    if package.uncommitted:
        lines.append("Not included (changed or new in the work tree, not committed):")
        lines.extend(f"  {name}" for name in package.uncommitted)
    lines.append("Nothing was uploaded, tagged or released.")
    return "\n".join(lines)


__all__ = ["Package", "archive_bytes", "build", "render", "wanted"]
