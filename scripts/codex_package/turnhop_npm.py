"""Build the npm package that installs Turnhop through a Node.js launcher.

The package holds the launcher in turnhop_npm/ and a package.json that pins one
release archive by URL, size and SHA-256. The builder reads those pins from the
archive itself and checks the archive against the launcher's extraction rules.
The tarball is byte-reproducible: rebuilding it from the same sources and
archive gives the same integrity that the registry reports.
"""

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re
import string
import sys
import tarfile
import tempfile
import urllib.parse
import zlib
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import BinaryIO
from typing import NoReturn

from .cli import TURNHOP_PACKAGE_TARGET
from .cli import parse_package_version


SOURCE_DIR = Path(__file__).with_name("turnhop_npm")
# LICENSE and NOTICE come from the checkout that holds this builder, not from
# CODEX_REPO_ROOT, so a rebuild from a commit reproduces its published bytes.
REPO_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "https://github.com/ArtificialHumanoid/Turnhop"
DEFAULT_URL_BASE = f"{REPOSITORY}/releases/download"
DESCRIPTION = (
    "Independent terminal client based on Codex with concurrent chat switching"
)
# docs/turnhop.md states the same requirement for the release archive.
MINIMUM_GLIBC = "2.39"
LAUNCHER_FILES = ("bin/turnhop.js", "lib/launcher.js")
EXECUTABLE = "bin/turnhop.js"
# npm's own tarballs use this time (pacote's tar-create-options.js).
NPM_MTIME = 499162500  # 1985-10-26T08:15:00Z
# The launcher marks a complete installation with this file (MARKER in
# launcher.js), so the archive may not contain it.
MARKER = ".turnhop-npm.json"
METADATA = "codex-package.json"
ENTRYPOINT = "bin/turnhop"
MAX_METADATA_SIZE = 1 << 20
# The launcher's limits on entries (files and directories) and on the size of
# one pax header (MAX_ENTRIES and MAX_PAX_SIZE in launcher.js).
MAX_ENTRIES = 10_000
MAX_PAX_SIZE = 65_536
# Sizes in package.json must be exact JavaScript numbers.
MAX_SAFE_INTEGER = 2**53 - 1
CHUNK_SIZE = 1 << 20
ARCHIVE_NAME = re.compile(
    rf"turnhop-(?P<version>.+)-{re.escape(TURNHOP_PACKAGE_TARGET)}\.tar\.gz"
)
TURNHOP_PRERELEASE = re.compile(r"(?:.+\.)?turnhop\.(?:0|[1-9][0-9]*)")
# A subset of what JavaScript's String.prototype.trim() removes.
JS_WHITESPACE = " \t\n\v\f\r"


@dataclass(frozen=True)
class Release:
    """A Turnhop release archive, described as the launcher pins it."""

    version: str
    archive_name: str
    url: str
    size: int
    sha256: str
    unpacked_size: int

    @property
    def install_name(self) -> str:
        # installName() in launcher.js: each release has its own directory.
        return f"{self.version}-{self.sha256[:12]}"


@dataclass(frozen=True)
class BuiltPackage:
    path: Path
    version: str
    release: Release
    sha256: str
    shasum: str
    integrity: str
    file_count: int
    unpacked_size: int


@dataclass(frozen=True)
class _Header:
    name: str
    mode: int
    size: int
    type: str


@dataclass
class _Contents:
    unpacked_size: int = 0
    metadata: bytes | None = None
    modes: dict[str, int] = field(default_factory=dict)


class _HashingReader:
    """Counts and hashes every byte that is read through it."""

    def __init__(self, raw: BinaryIO) -> None:
        self._raw = raw
        self.size = 0
        self.sha256 = hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        data = self._raw.read(size)
        self.size += len(data)
        self.sha256.update(data)
        return data


def check_release_version(version: str) -> str:
    """Accept only the Turnhop versions that the package builder produces."""
    try:
        parse_package_version(version)
    except argparse.ArgumentTypeError as error:
        raise RuntimeError(str(error)) from None
    if "+" in version:
        raise RuntimeError(
            f"{version!r} has build metadata, which npm drops from package versions"
        )
    prerelease = version.partition("-")[2]
    if not TURNHOP_PRERELEASE.fullmatch(prerelease):
        raise RuntimeError(
            f"{version!r} is not a Turnhop release version, such as "
            "0.178.0-turnhop.0 or 0.179.0-alpha.3.turnhop.0"
        )
    return version


def npm_version(release_version: str, revision: int) -> str:
    """Return <release>.npm.<revision>.

    In SemVer order it follows the release's own label, which the GitHub release
    may already use for another package, and precedes the next Turnhop build.
    """
    check_release_version(release_version)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise RuntimeError(f"invalid npm revision: {revision!r}")
    return f"{release_version}.npm.{revision}"


def archive_url(url_base: str, version: str, archive_name: str) -> str:
    base = url_base.rstrip("/")
    parts = urllib.parse.urlsplit(base)
    if (
        parts.scheme != "https"
        or not parts.netloc
        or parts.query
        or parts.fragment
        or any(character.isspace() for character in base)
    ):
        raise RuntimeError(f"the URL base must be an https:// URL: {url_base!r}")
    return f"{base}/v{version}/{archive_name}"


def read_release(archive: Path, *, url_base: str = DEFAULT_URL_BASE) -> Release:
    """Derive the launcher's pins from a release archive, reading it once."""
    match = ARCHIVE_NAME.fullmatch(archive.name)
    if match is None:
        raise RuntimeError(
            f"{archive.name} is not named "
            f"turnhop-<version>-{TURNHOP_PACKAGE_TARGET}.tar.gz"
        )
    version = check_release_version(match.group("version"))
    url = archive_url(url_base, version, archive.name)
    with archive.open("rb") as raw:
        source = _HashingReader(raw)
        try:
            with gzip.GzipFile(fileobj=source, mode="rb") as stream:
                contents = _walk(stream)
            # The digest covers the whole file, as in the launcher.
            while source.read(CHUNK_SIZE):
                pass
            _check_contents(contents, version)
        except (EOFError, gzip.BadGzipFile, zlib.error) as error:
            raise RuntimeError(f"{archive.name} is damaged: {error}") from None
        except RuntimeError as error:
            raise RuntimeError(
                f"the launcher cannot install {archive.name}: {error}"
            ) from None
    for name, value in (("archive", source.size), ("unpacked", contents.unpacked_size)):
        if not 0 < value <= MAX_SAFE_INTEGER:
            raise RuntimeError(f"{archive.name} has an unusable {name} size: {value}")
    return Release(
        version=version,
        archive_name=archive.name,
        url=url,
        size=source.size,
        sha256=source.sha256.hexdigest(),
        unpacked_size=contents.unpacked_size,
    )


def _walk(stream: BinaryIO) -> _Contents:
    """Apply the rules of extractEntries() in launcher.js without extracting.

    Only regular files, directories and pax extended headers are accepted, with
    relative paths that stay inside the package and do not collide.
    """
    contents = _Contents()
    is_file_by_path: dict[str, bool] = {}
    pax: dict[str, str] | None = None
    entries = 0
    while True:
        block = _read(stream, 512)
        if not any(block):
            break
        header = _parse_header(block)
        if header.type == "x":
            if pax is not None:
                raise RuntimeError("the archive has a malformed pax header")
            if header.size > MAX_PAX_SIZE:
                raise RuntimeError("the archive has an oversized pax header")
            pax = _parse_pax(_read(stream, header.size))
            _skip(stream, _padding(header.size))
            continue
        entries += 1
        if entries > MAX_ENTRIES:
            raise RuntimeError(f"the archive has more than {MAX_ENTRIES} entries")
        pax = pax or {}
        size = _pax_size(pax["size"]) if "size" in pax else header.size
        name = pax.get("path", header.name)
        pax = None
        is_file = header.type in ("0", "\0")
        if not is_file and header.type != "5":
            raise RuntimeError(
                f"the archive contains an unsupported entry {json.dumps(name)}"
            )
        path = _safe_path(name)
        if path == MARKER:
            raise RuntimeError(
                f"the archive contains an unsupported entry {json.dumps(name)}"
            )
        _claim(is_file_by_path, path, is_file, name)
        if not is_file:
            if size != 0:
                raise RuntimeError("the archive has a malformed header")
            continue
        contents.unpacked_size += size
        contents.modes[path] = header.mode
        if path == METADATA and size <= MAX_METADATA_SIZE:
            contents.metadata = _read(stream, size)
        else:
            _skip(stream, size)
        _skip(stream, _padding(size))
    # Like the launcher, ignore what follows the end of the archive.
    while stream.read(CHUNK_SIZE):
        pass
    return contents


def _read(stream: BinaryIO, count: int) -> bytes:
    data = stream.read(count)
    while len(data) < count:
        more = stream.read(count - len(data))
        if not more:
            raise RuntimeError("the archive is truncated")
        data += more
    return data


def _skip(stream: BinaryIO, count: int) -> None:
    while count > 0:
        data = stream.read(min(count, CHUNK_SIZE))
        if not data:
            raise RuntimeError("the archive is truncated")
        count -= len(data)


def _padding(size: int) -> int:
    return -size % 512


def _field(block: bytes, offset: int, length: int) -> str:
    raw = block[offset : offset + length].split(b"\0", 1)[0]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise RuntimeError("the archive has a header that is not UTF-8") from None


def _octal(block: bytes, offset: int, length: int) -> int:
    text = _field(block, offset, length).strip(JS_WHITESPACE)
    if not re.fullmatch(r"[0-7]+", text):
        raise RuntimeError("the archive has a malformed header")
    return int(text, 8)


def _parse_header(block: bytes) -> _Header:
    checksum = sum(block[:148]) + 8 * 0x20 + sum(block[156:])
    if checksum != _octal(block, 148, 8) or _field(block, 257, 6) != "ustar":
        raise RuntimeError("the archive has a malformed header")
    prefix = _field(block, 345, 155)
    name = _field(block, 0, 100)
    return _Header(
        name=f"{prefix}/{name}" if prefix else name,
        mode=_octal(block, 100, 8),
        size=_octal(block, 124, 12),
        type=chr(block[156]),
    )


def _parse_pax(data: bytes) -> dict[str, str]:
    attributes = {}
    offset = 0
    while offset < len(data):
        space = data.find(b" ", offset)
        digits = data[offset:space] if space >= 0 else b""
        end = offset + int(digits) if re.fullmatch(rb"[0-9]+", digits) else -1
        if end <= space or end > len(data) or data[end - 1] != 0x0A:
            raise RuntimeError("the archive has a malformed pax header")
        try:
            record = data[space + 1 : end - 1].decode("utf-8")
        except UnicodeDecodeError:
            raise RuntimeError(
                "the archive has a pax header that is not UTF-8"
            ) from None
        key, equals, value = record.partition("=")
        if not equals or not key:
            raise RuntimeError("the archive has a malformed pax header")
        attributes[key] = value
        offset = end
    return attributes


def _pax_size(value: str) -> int:
    if not re.fullmatch(r"[0-9]+", value):
        raise RuntimeError("the archive has a malformed pax header")
    return int(value)


def _safe_path(name: str) -> str:
    parts = name.rstrip("/").split("/")
    if parts[0] == ".":
        parts.pop(0)
    if (
        not parts
        or name.startswith("/")
        or "\0" in name
        or "\\" in name
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise RuntimeError(f"the archive contains an unsafe path {json.dumps(name)}")
    return "/".join(parts)


def _claim(
    is_file_by_path: dict[str, bool], path: str, is_file: bool, name: str
) -> None:
    """Refuse an entry that an earlier one blocks, as extraction would."""
    parts = path.split("/")
    parents = ("/".join(parts[:depth]) for depth in range(1, len(parts)))
    if any(is_file_by_path.setdefault(parent, False) for parent in parents) or (
        path in is_file_by_path and (is_file or is_file_by_path[path])
    ):
        raise RuntimeError(
            f"the archive contains a conflicting entry {json.dumps(name)}"
        )
    is_file_by_path[path] = is_file


def _reject_constant(name: str) -> NoReturn:
    # JSON.parse() refuses NaN and Infinity, which json.loads() accepts.
    raise ValueError(f"{name} is not valid JSON")


def _check_contents(contents: _Contents, version: str) -> None:
    """Apply checkLayout() and the checks on the installed entrypoint."""
    metadata = None
    if contents.metadata is not None:
        try:
            metadata = json.loads(
                contents.metadata.decode("utf-8"), parse_constant=_reject_constant
            )
        except (UnicodeDecodeError, ValueError):
            pass
    expected = {
        "version": version,
        "target": TURNHOP_PACKAGE_TARGET,
        "variant": "turnhop",
        "entrypoint": ENTRYPOINT,
    }
    if (
        not isinstance(metadata, dict)
        or any(metadata.get(key) != value for key, value in expected.items())
        or not contents.modes[METADATA] & 0o400
    ):
        raise RuntimeError(
            f"the archive is not Turnhop {version} for {TURNHOP_PACKAGE_TARGET}"
        )
    if not contents.modes.get(ENTRYPOINT, 0) & 0o100:
        raise RuntimeError(f"the archive has no executable {ENTRYPOINT}")


def _megabytes(size: int) -> str:
    # Rounds like the launcher's mb().
    return str((size + 500_000) // 1_000_000)


def npm_manifest(release: Release, version: str) -> dict[str, object]:
    return {
        "name": "turnhop",
        "version": version,
        "description": DESCRIPTION,
        "keywords": ["codex", "terminal", "tui", "cli"],
        "license": "Apache-2.0",
        "homepage": f"{REPOSITORY}/blob/Dev/docs/turnhop.md",
        "bugs": {"url": f"{REPOSITORY}/issues"},
        "repository": {
            "type": "git",
            "url": f"git+{REPOSITORY}.git",
            "directory": "scripts/codex_package/turnhop_npm",
        },
        "type": "module",
        "bin": {"turnhop": EXECUTABLE},
        "files": [*LAUNCHER_FILES, "NOTICE"],
        "os": ["linux"],
        "cpu": ["x64"],
        "libc": ["glibc"],
        "engines": {"node": ">=18"},
        "turnhop": {
            "version": release.version,
            "target": TURNHOP_PACKAGE_TARGET,
            "minimumGlibc": MINIMUM_GLIBC,
            "unpackedSize": release.unpacked_size,
            "archive": {
                "url": release.url,
                "size": release.size,
                "sha256": release.sha256,
            },
        },
    }


def render_readme(template: str, release: Release, version: str) -> str:
    return string.Template(template).substitute(
        package_version=version,
        release_version=release.version,
        minimum_glibc=MINIMUM_GLIBC,
        archive_name=release.archive_name,
        archive_url=release.url,
        archive_sha256=release.sha256,
        archive_mb=_megabytes(release.size),
        unpacked_mb=_megabytes(release.unpacked_size),
        install_name=release.install_name,
    )


def package_files(
    release: Release,
    version: str,
    *,
    source_dir: Path = SOURCE_DIR,
    repo_root: Path = REPO_ROOT,
) -> dict[str, bytes]:
    """Return the package's files by their paths inside the package."""
    manifest = npm_manifest(release, version)
    # npm runs lifecycle scripts on install, and this package has none.
    if "scripts" in manifest:
        raise AssertionError("the launcher package must not have scripts")
    template = (source_dir / "README.template.md").read_text(encoding="utf-8")
    files = {name: (source_dir / name).read_bytes() for name in LAUNCHER_FILES}
    files["LICENSE"] = (repo_root / "LICENSE").read_bytes()
    files["NOTICE"] = (repo_root / "NOTICE").read_bytes()
    files["README.md"] = render_readme(template, release, version).encode("utf-8")
    files["package.json"] = f"{json.dumps(manifest, indent=2)}\n".encode("utf-8")
    # A checkout with CRLF line endings would change the integrity and break
    # the launcher's #! line.
    for name, data in files.items():
        if b"\r" in data:
            raise RuntimeError(
                f"{name} contains a carriage return; check the repository out "
                "with LF line endings"
            )
    return files


def tarball(files: dict[str, bytes]) -> bytes:
    """Serialize files as an npm package tarball, the same bytes every time."""
    output = io.BytesIO()
    with gzip.GzipFile(
        filename="", mode="wb", fileobj=output, compresslevel=9, mtime=0
    ) as compressed:
        with tarfile.open(
            fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT
        ) as tar:
            for name in sorted(files):
                data = files[name]
                info = tarfile.TarInfo(f"package/{name}")
                info.size = len(data)
                info.mtime = NPM_MTIME
                info.mode = 0o755 if name == EXECUTABLE else 0o644
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                tar.addfile(info, io.BytesIO(data))
    return output.getvalue()


def _write_file(path: Path, data: bytes) -> None:
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            os.fchmod(handle.fileno(), 0o644)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def build(
    archive: Path,
    output_dir: Path,
    *,
    revision: int = 1,
    url_base: str = DEFAULT_URL_BASE,
    force: bool = False,
    source_dir: Path = SOURCE_DIR,
    repo_root: Path = REPO_ROOT,
) -> BuiltPackage:
    """Write turnhop-<version>.tgz and its .sha256 file into output_dir."""
    release = read_release(archive, url_base=url_base)
    version = npm_version(release.version, revision)
    files = package_files(release, version, source_dir=source_dir, repo_root=repo_root)
    data = tarball(files)
    path = output_dir / f"turnhop-{version}.tgz"
    checksum_path = path.with_name(f"{path.name}.sha256")
    for target in (path, checksum_path):
        if target.exists() and not force:
            raise RuntimeError(f"{target} already exists. Pass --force to replace it.")
    output_dir.mkdir(parents=True, exist_ok=True)
    sha256 = hashlib.sha256(data).hexdigest()
    _write_file(path, data)
    _write_file(checksum_path, f"{sha256}  {path.name}\n".encode("ascii"))
    return BuiltPackage(
        path=path,
        version=version,
        release=release,
        sha256=sha256,
        shasum=hashlib.sha1(data).hexdigest(),
        integrity="sha512-"
        + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii"),
        file_count=len(files),
        unpacked_size=sum(len(content) for content in files.values()),
    )


def _revision(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]*", value):
        raise argparse.ArgumentTypeError(
            f"invalid npm revision: {value!r} (expected a positive integer)"
        )
    return int(value)


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Build the turnhop npm package: a launcher that installs one "
            "Turnhop release archive on first use."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--archive",
        type=Path,
        required=True,
        help=(
            f"Release archive turnhop-<version>-{TURNHOP_PACKAGE_TARGET}.tar.gz, "
            "byte for byte as published on the GitHub release."
        ),
    )
    parser.add_argument(
        "--npm-revision",
        type=_revision,
        default=1,
        help="N in the package version <release>.npm.N.",
    )
    parser.add_argument(
        "--url-base",
        default=DEFAULT_URL_BASE,
        help="Release download URL; the archive URL is <base>/v<release>/<archive>.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Directory for the package tarball and its .sha256 file.",
    )
    parser.add_argument(
        "--force", action="store_true", help="Replace existing output files."
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = create_parser().parse_args(argv)
    try:
        built = build(
            args.archive,
            args.output,
            revision=args.npm_revision,
            url_base=args.url_base,
            force=args.force,
        )
    except (OSError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    release = built.release
    print(f"wrote {built.path}")
    print(f"version: {built.version} (runs Turnhop {release.version})")
    print(f"archive: {release.url}")
    print(f"archive size: {release.size} bytes, {release.unpacked_size} unpacked")
    print(f"archive sha256: {release.sha256}")
    print(f"sha256: {built.sha256}")
    # Compare these with `npm view turnhop@<version> dist.shasum dist.integrity`.
    print(f"shasum: {built.shasum}")
    print(f"integrity: {built.integrity}")
    print(f"files: {built.file_count}, {built.unpacked_size} bytes unpacked")
    # The gzip bytes depend on the deflate implementation.
    print(f"zlib: {zlib.ZLIB_RUNTIME_VERSION}")
    return 0
