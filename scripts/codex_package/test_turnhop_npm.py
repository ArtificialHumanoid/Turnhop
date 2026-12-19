#!/usr/bin/env python3
"""Tests for the builder of the turnhop npm launcher package."""

import base64
import contextlib
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from codex_package import turnhop_npm
from codex_package.archive import write_tar_archive

REPO_ROOT = Path(__file__).resolve().parents[2]


VERSION = "0.178.0-turnhop.0"
TARGET = "x86_64-unknown-linux-gnu"
ARCHIVE_NAME = f"turnhop-{VERSION}-{TARGET}.tar.gz"
NPM_VERSION = f"{VERSION}.npm.1"
FAKE_TURNHOP = b'#!/bin/sh\necho "turnhop-fake $*"\n'
PACKAGE_FILES = [
    "LICENSE",
    "NOTICE",
    "README.md",
    "bin/turnhop.js",
    "lib/launcher.js",
    "package.json",
]


def metadata(**overrides: object) -> bytes:
    return json.dumps(
        {
            "layoutVersion": 1,
            "version": VERSION,
            "target": TARGET,
            "variant": "turnhop",
            "entrypoint": "bin/turnhop",
            **overrides,
        }
    ).encode()


def write_archive(root: Path, name: str = ARCHIVE_NAME, **overrides: object) -> Path:
    """Write a small release archive the way the package builder does."""
    package = root / "package"
    (package / "bin").mkdir(parents=True)
    (package / "codex-package.json").write_bytes(metadata(**overrides))
    entrypoint = package / "bin/turnhop"
    entrypoint.write_bytes(FAKE_TURNHOP)
    entrypoint.chmod(0o755)
    (package / "README.md").write_text("fake\n")
    # Long and non-ASCII names get pax headers.
    licenses = package / "licenses" / ("long-" * 30)
    licenses.mkdir(parents=True)
    (licenses / "naïve.txt").write_text("license\n")
    archive = root / name
    write_tar_archive(package, archive, mode="w:gz")
    return archive


def member(
    name: str,
    data: bytes = b"",
    *,
    kind: bytes = tarfile.REGTYPE,
    mode: int = 0o644,
    linkname: str = "",
    pax: dict[str, str] | None = None,
) -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.mode = mode
    info.size = len(data)
    info.linkname = linkname
    info.pax_headers = pax or {}
    return info, data


def release_members(**overrides: object) -> list[tuple[tarfile.TarInfo, bytes]]:
    return [
        member("bin", kind=tarfile.DIRTYPE, mode=0o755),
        member("bin/turnhop", FAKE_TURNHOP, mode=0o755),
        member("codex-package.json", metadata(**overrides)),
    ]


def write_raw_archive(
    root: Path,
    members: list[tuple[tarfile.TarInfo, bytes]],
    *,
    tar_format: int = tarfile.PAX_FORMAT,
    pax_headers: dict[str, str] | None = None,
) -> Path:
    archive = root / ARCHIVE_NAME
    with tarfile.open(
        archive, "w:gz", format=tar_format, pax_headers=pax_headers
    ) as output:
        for info, data in members:
            output.addfile(info, io.BytesIO(data))
    return archive


def sample_release(**overrides: object) -> turnhop_npm.Release:
    fields = {
        "version": VERSION,
        "archive_name": ARCHIVE_NAME,
        "url": f"{turnhop_npm.DEFAULT_URL_BASE}/v{VERSION}/{ARCHIVE_NAME}",
        "size": 229_153_853,
        "sha256": "eaafa184764a8512b98ff625aa6841aa00aab33ba91dce78efa6c30a57ca0694",
        "unpacked_size": 595_548_599,
        **overrides,
    }
    return turnhop_npm.Release(**fields)


def semver_compare(left: str, right: str) -> int:
    """SemVer 2.0.0 precedence for versions without build metadata."""

    def parse(version: str) -> tuple[list[int], list[str]]:
        core, _, prerelease = version.partition("-")
        identifiers = prerelease.split(".") if prerelease else []
        return [int(part) for part in core.split(".")], identifiers

    left_core, left_pre = parse(left)
    right_core, right_pre = parse(right)
    if left_core != right_core:
        return -1 if left_core < right_core else 1
    if not left_pre or not right_pre:
        # A version without prerelease identifiers ranks higher.
        return (not left_pre) - (not right_pre)
    for a, b in zip(left_pre, right_pre):
        if a == b:
            continue
        if a.isdigit() and b.isdigit():
            return -1 if int(a) < int(b) else 1
        if a.isdigit() != b.isdigit():
            # Numeric identifiers rank below alphanumeric ones.
            return -1 if a.isdigit() else 1
        return -1 if a < b else 1
    return (len(left_pre) > len(right_pre)) - (len(left_pre) < len(right_pre))


def raw_tar_headers(tgz: bytes) -> list[bytes]:
    """Return every 512-byte header in an uncompressed tar stream."""
    data = gzip.decompress(tgz)
    headers = []
    offset = 0
    while any(data[offset : offset + 512]):
        header = data[offset : offset + 512]
        headers.append(header)
        size = int(header[124:136].strip(b"\0 "), 8)
        offset += 512 + -(-size // 512) * 512
    if any(data[offset:]):
        raise AssertionError("data after the end of the archive")
    return headers


def launcher_node() -> str | None:
    """Return a Node.js that can run the launcher on this machine, if any."""
    node = shutil.which("node")
    if node is None or (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        return None
    libc, libc_version = platform.libc_ver()
    if libc != "glibc" or tuple(map(int, libc_version.split(".")[:2])) < (2, 39):
        return None
    result = subprocess.run([node, "--version"], capture_output=True, text=True)
    match = re.fullmatch(r"v(\d+)\..*", result.stdout.strip())
    return node if match and int(match.group(1)) >= 18 else None


class ReleaseVersionTest(unittest.TestCase):
    def test_npm_version_follows_the_release(self) -> None:
        self.assertEqual(turnhop_npm.npm_version(VERSION, 1), NPM_VERSION)
        self.assertEqual(turnhop_npm.npm_version(VERSION, 12), f"{VERSION}.npm.12")
        self.assertEqual(
            turnhop_npm.npm_version("0.179.0-alpha.3.turnhop.2", 1),
            "0.179.0-alpha.3.turnhop.2.npm.1",
        )

    def test_npm_version_refuses_other_versions(self) -> None:
        for version in (
            "0.178.0",
            "0.178.0-alpha.1",
            "0.178.0-turnhop.0+build.1",
            "0.178.0-turnhop.0-npm.1",
            "0.178.0-turnhop.0.npm.1",
            "0.178.0-turnhop.01",
            "0.178.0-turnhop",
            "v0.178.0-turnhop.0",
        ):
            with self.subTest(version=version):
                with self.assertRaises(RuntimeError):
                    turnhop_npm.npm_version(version, 1)
        for revision in (0, -1, True, "1"):
            with self.subTest(revision=revision):
                with self.assertRaises(RuntimeError):
                    turnhop_npm.npm_version(VERSION, revision)

    def test_npm_versions_sort_between_turnhop_builds(self) -> None:
        ordered = [
            "0.177.4-turnhop.0",
            VERSION,
            turnhop_npm.npm_version(VERSION, 1),
            turnhop_npm.npm_version(VERSION, 2),
            turnhop_npm.npm_version(VERSION, 10),
            "0.178.0-turnhop.1",
            "0.178.0",
            "0.179.0-alpha.3.turnhop.0",
            "0.179.0-turnhop.0",
        ]
        for lower, higher in zip(ordered, ordered[1:]):
            with self.subTest(lower=lower, higher=higher):
                self.assertLess(semver_compare(lower, higher), 0)
                self.assertGreater(semver_compare(higher, lower), 0)
        # Why the hyphenated form is refused: "0-npm" is alphanumeric.
        self.assertGreater(
            semver_compare("0.178.0-turnhop.0-npm.1", "0.178.0-turnhop.1"), 0
        )

    def test_archive_url(self) -> None:
        self.assertEqual(
            turnhop_npm.archive_url("https://example.com/dl/", VERSION, ARCHIVE_NAME),
            f"https://example.com/dl/v{VERSION}/{ARCHIVE_NAME}",
        )
        for base in (
            "http://example.com/dl",
            "https://",
            "https://example.com/dl?x=1",
            "https://example.com/dl#x",
            "https://example.com/d l",
        ):
            with self.subTest(base=base):
                with self.assertRaises(RuntimeError):
                    turnhop_npm.archive_url(base, VERSION, ARCHIVE_NAME)


class ReadReleaseTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def assert_refused(self, archive: Path, message: str) -> None:
        with self.assertRaisesRegex(RuntimeError, message):
            turnhop_npm.read_release(archive)

    def test_reads_pins_from_the_archive(self) -> None:
        archive = write_archive(self.root)
        data = archive.read_bytes()
        release = turnhop_npm.read_release(archive)
        files = [path for path in (self.root / "package").rglob("*") if path.is_file()]
        self.assertEqual(release.version, VERSION)
        self.assertEqual(release.archive_name, ARCHIVE_NAME)
        self.assertEqual(
            release.url,
            "https://github.com/ArtificialHumanoid/Turnhop/releases/download/"
            f"v{VERSION}/{ARCHIVE_NAME}",
        )
        self.assertEqual(release.size, len(data))
        self.assertEqual(release.sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(
            release.unpacked_size, sum(path.stat().st_size for path in files)
        )
        self.assertEqual(release.install_name, f"{VERSION}-{release.sha256[:12]}")

    def test_reads_ustar_prefixes(self) -> None:
        name = "/".join(["licenses", "a" * 90, "b" * 60])
        archive = write_raw_archive(
            self.root,
            [*release_members(), member(name, b"text\n")],
            tar_format=tarfile.USTAR_FORMAT,
        )
        self.assertEqual(
            turnhop_npm.read_release(archive).unpacked_size,
            len(FAKE_TURNHOP) + len(metadata()) + len(b"text\n"),
        )

    def test_counts_trailing_bytes_in_the_digest(self) -> None:
        archive = write_archive(self.root)
        with archive.open("ab") as output:
            output.write(bytes(1024))
        release = turnhop_npm.read_release(archive)
        self.assertEqual(release.size, archive.stat().st_size)
        self.assertEqual(
            release.sha256, hashlib.sha256(archive.read_bytes()).hexdigest()
        )

    def test_refuses_entries_the_launcher_refuses(self) -> None:
        cases = {
            "parent": ([member("../escape", b"x")], "unsafe path"),
            "absolute": ([member("/tmp/escape", b"x")], "unsafe path"),
            "nested parent": ([member("bin/../../escape", b"x")], "unsafe path"),
            "root": ([member("./", kind=tarfile.DIRTYPE)], "unsafe path"),
            "backslash": ([member("bin\\turnhop2", b"x")], "unsafe path"),
            "pax parent": (
                [member("safe", b"x", pax={"path": "../escape"})],
                "unsafe path",
            ),
            "symlink": (
                [member("link", kind=tarfile.SYMTYPE, linkname="/etc/passwd")],
                "unsupported entry",
            ),
            "hard link": (
                [member("link", kind=tarfile.LNKTYPE, linkname="bin/turnhop")],
                "unsupported entry",
            ),
            "device": ([member("dev", kind=tarfile.CHRTYPE)], "unsupported entry"),
            "fifo": ([member("fifo", kind=tarfile.FIFOTYPE)], "unsupported entry"),
            "marker": ([member(turnhop_npm.MARKER, b"{}")], "unsupported entry"),
            "duplicate": ([member("bin/turnhop", b"x")], "conflicting entry"),
            "below a file": ([member("bin/turnhop/x", b"x")], "conflicting entry"),
            "directory over a file": (
                [member("bin/turnhop", kind=tarfile.DIRTYPE)],
                "conflicting entry",
            ),
            "oversized pax header": (
                [
                    member(
                        "PaxHeaders/big",
                        b"x" * (turnhop_npm.MAX_PAX_SIZE + 1),
                        kind=tarfile.XHDTYPE,
                    )
                ],
                "oversized pax header",
            ),
            "two pax headers in a row": (
                [
                    member(
                        "PaxHeaders/second",
                        b"11 a=bcdef\n",
                        kind=tarfile.XHDTYPE,
                        pax={"path": "first"},
                    ),
                    member("docs.txt", b"x"),
                ],
                "malformed pax header",
            ),
        }
        for label, (extra, message) in cases.items():
            with self.subTest(label):
                root = self.root / label
                root.mkdir()
                archive = write_raw_archive(root, [*release_members(), *extra])
                self.assert_refused(archive, f"cannot install.*{message}")

    def test_refuses_more_entries_than_the_launcher(self) -> None:
        archive = write_raw_archive(self.root, release_members())
        turnhop_npm.read_release(archive)
        with mock.patch.object(turnhop_npm, "MAX_ENTRIES", 2):
            self.assert_refused(archive, "more than 2 entries")

    def test_refuses_a_directory_with_data(self) -> None:
        info, _ = member("docs", kind=tarfile.DIRTYPE)
        info.size = 512
        archive = self.root / ARCHIVE_NAME
        with tarfile.open(archive, "w:gz") as output:
            for release_info, data in release_members():
                output.addfile(release_info, io.BytesIO(data))
            output.addfile(info, io.BytesIO(bytes(512)))
        self.assert_refused(archive, "malformed header")

    def test_refuses_global_and_gnu_headers(self) -> None:
        archive = write_raw_archive(
            self.root, release_members(), pax_headers={"comment": "global"}
        )
        self.assert_refused(archive, "unsupported entry")
        archive.unlink()
        archive = write_raw_archive(
            self.root,
            [*release_members(), member("x" * 120, b"x")],
            tar_format=tarfile.GNU_FORMAT,
        )
        self.assert_refused(archive, "malformed header")

    def test_refuses_archives_for_another_release(self) -> None:
        cases = {
            "version": {"version": "0.178.0-turnhop.1"},
            "target": {"target": "x86_64-unknown-linux-musl"},
            "variant": {"variant": "codex"},
            "entrypoint": {"entrypoint": "bin/codex"},
            "constant": {"layoutVersion": float("nan")},
        }
        for label, overrides in cases.items():
            with self.subTest(label):
                root = self.root / label
                root.mkdir()
                archive = write_raw_archive(root, release_members(**overrides))
                self.assert_refused(archive, f"is not Turnhop {re.escape(VERSION)}")

    def test_refuses_archives_without_an_executable_client(self) -> None:
        members = release_members()
        self.assert_refused(
            write_raw_archive(self.root, [members[0], members[2]]),
            "no executable bin/turnhop",
        )
        members[1][0].mode = 0o644
        self.assert_refused(
            write_raw_archive(self.root, members), "no executable bin/turnhop"
        )
        self.assert_refused(
            write_raw_archive(self.root, [members[0]]),
            f"is not Turnhop {re.escape(VERSION)}",
        )

    def test_refuses_badly_named_archives(self) -> None:
        archive = write_archive(self.root)
        for name in (
            "turnhop.tar.gz",
            f"turnhop-{VERSION}-aarch64-unknown-linux-gnu.tar.gz",
            f"turnhop-{VERSION}-{TARGET}.tgz",
            f"turnhop-0.178.0-{TARGET}.tar.gz",
            f"turnhop-{VERSION}+build-{TARGET}.tar.gz",
            f"turnhop-{VERSION}-npm.1-{TARGET}.tar.gz",
        ):
            with self.subTest(name=name):
                renamed = archive.with_name(name)
                shutil.copyfile(archive, renamed)
                with self.assertRaises(RuntimeError):
                    turnhop_npm.read_release(renamed)

    def test_refuses_damaged_archives(self) -> None:
        archive = write_archive(self.root)
        data = archive.read_bytes()
        cases = {
            "truncated": data[: len(data) // 2],
            "corrupted": data[:-12] + bytes(b ^ 0xFF for b in data[-12:-8]) + data[-8:],
            "trailing data": data + b"not gzip",
            "not gzip": b"not gzip at all",
        }
        for label, damaged in cases.items():
            with self.subTest(label):
                archive.write_bytes(damaged)
                self.assert_refused(archive, "damaged|truncated")


class PackageTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_manifest(self) -> None:
        release = sample_release()
        manifest = turnhop_npm.npm_manifest(release, NPM_VERSION)
        for key in (
            "scripts",
            "dependencies",
            "devDependencies",
            "optionalDependencies",
            "peerDependencies",
            "bundleDependencies",
            "bundledDependencies",
            "gypfile",
        ):
            self.assertNotIn(key, manifest)
        self.assertEqual(manifest["name"], "turnhop")
        self.assertEqual(manifest["version"], NPM_VERSION)
        self.assertEqual(manifest["type"], "module")
        self.assertEqual(manifest["bin"], {"turnhop": "bin/turnhop.js"})
        self.assertEqual(
            manifest["files"], ["bin/turnhop.js", "lib/launcher.js", "NOTICE"]
        )
        self.assertEqual(manifest["os"], ["linux"])
        self.assertEqual(manifest["cpu"], ["x64"])
        self.assertEqual(manifest["libc"], ["glibc"])
        self.assertEqual(manifest["engines"], {"node": ">=18"})
        self.assertEqual(manifest["license"], "Apache-2.0")
        self.assertEqual(
            manifest["repository"],
            {
                "type": "git",
                "url": "git+https://github.com/ArtificialHumanoid/Turnhop.git",
                "directory": "scripts/codex_package/turnhop_npm",
            },
        )
        self.assertEqual(
            manifest["turnhop"],
            {
                "version": VERSION,
                "target": TARGET,
                "minimumGlibc": "2.39",
                "unpackedSize": release.unpacked_size,
                "archive": {
                    "url": release.url,
                    "size": release.size,
                    "sha256": release.sha256,
                },
            },
        )

    def test_readme(self) -> None:
        release = sample_release()
        template = (turnhop_npm.SOURCE_DIR / "README.template.md").read_text()
        readme = turnhop_npm.render_readme(template, release, NPM_VERSION)
        for text in (
            f"version {NPM_VERSION}, runs Turnhop {VERSION}",
            f"npm install --global turnhop@{NPM_VERSION}",
            "glibc 2.39 or newer",
            "(229 MB)",
            "About 596 MB",
            f"<{release.url}>",
            f'echo "{release.sha256}  {ARCHIVE_NAME}" | sha256sum --check',
            f'TURNHOP_ARCHIVE="$PWD/{ARCHIVE_NAME}" turnhop --version',
            f"~/.cache/turnhop/{VERSION}-eaafa184764a",
            'rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/turnhop"',
            "npm uninstall --global turnhop",
            "npm install --global turnhop@latest",
            "OpenAI\ndoes not publish or support this distribution.",
        ):
            self.assertIn(text, readme)
        # Only shell variables remain.
        self.assertEqual(
            set(re.findall(r"\$\{?\w+", readme)),
            {"$PWD", "$XDG_CACHE_HOME", "${XDG_CACHE_HOME", "$HOME"},
        )

    def test_launcher_rules_match_the_builder(self) -> None:
        launcher = (turnhop_npm.SOURCE_DIR / "lib/launcher.js").read_text()
        self.assertTrue(
            launcher.startswith("// Modified by the Turnhop project from OpenAI Codex.")
        )
        self.assertIn(f'const MARKER = "{turnhop_npm.MARKER}";', launcher)
        self.assertIn(f"const MAX_ENTRIES = {turnhop_npm.MAX_ENTRIES:_};", launcher)
        self.assertIn(f"const MAX_PAX_SIZE = {turnhop_npm.MAX_PAX_SIZE:_};", launcher)
        self.assertIn(
            "return `${release.version}-${release.archive.sha256.slice(0, 12)}`;",
            launcher,
        )

    def test_takes_license_and_notice_from_its_own_checkout(self) -> None:
        self.assertEqual(turnhop_npm.REPO_ROOT, REPO_ROOT)

    def test_refuses_carriage_returns(self) -> None:
        source = self.root / "source"
        for name in ("README.template.md", *turnhop_npm.LAUNCHER_FILES):
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(turnhop_npm.SOURCE_DIR / name, source / name)
        launcher = source / "lib/launcher.js"
        launcher.write_bytes(launcher.read_bytes().replace(b"\n", b"\r\n"))
        with self.assertRaisesRegex(
            RuntimeError, "lib/launcher.js contains a carriage"
        ):
            turnhop_npm.package_files(sample_release(), NPM_VERSION, source_dir=source)

    def test_package_files_and_tarball(self) -> None:
        release = sample_release()
        files = turnhop_npm.package_files(release, NPM_VERSION)
        self.assertEqual(sorted(files), PACKAGE_FILES)
        self.assertEqual(files["LICENSE"], (REPO_ROOT / "LICENSE").read_bytes())
        self.assertEqual(files["NOTICE"], (REPO_ROOT / "NOTICE").read_bytes())
        for name in ("bin/turnhop.js", "lib/launcher.js"):
            self.assertEqual(files[name], (turnhop_npm.SOURCE_DIR / name).read_bytes())
        self.assertEqual(
            json.loads(files["package.json"]),
            turnhop_npm.npm_manifest(release, NPM_VERSION),
        )

        data = turnhop_npm.tarball(files)
        # No file name, mtime 0, maximum compression and an unknown OS.
        self.assertEqual(data[:10], bytes.fromhex("1f8b08000000000002ff"))
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            members = tar.getmembers()
            self.assertEqual(
                [info.name for info in members],
                [f"package/{name}" for name in PACKAGE_FILES],
            )
            for info in members:
                with self.subTest(info.name):
                    self.assertTrue(info.isreg())
                    self.assertEqual(
                        info.mode,
                        0o755 if info.name == "package/bin/turnhop.js" else 0o644,
                    )
                    self.assertEqual((info.uid, info.gid), (0, 0))
                    self.assertEqual((info.uname, info.gname), ("", ""))
                    self.assertEqual(info.mtime, 499162500)
                    self.assertEqual(info.pax_headers, {})
                    name = info.name.removeprefix("package/")
                    self.assertEqual(tar.extractfile(info).read(), files[name])
        headers = raw_tar_headers(data)
        self.assertEqual(len(headers), len(PACKAGE_FILES))
        for header in headers:
            self.assertEqual(header[156:157], tarfile.REGTYPE)
            self.assertEqual(header[257:265], b"ustar\x0000")

    def test_tarball_is_reproducible(self) -> None:
        release = sample_release()
        sources = ["README.template.md", *turnhop_npm.LAUNCHER_FILES]
        outputs = []
        for index, (mode, umask) in enumerate(((0o600, 0o077), (0o755, 0o022))):
            source = self.root / f"source-{index}"
            repo = self.root / f"repo-{index}"
            copies = [
                (turnhop_npm.SOURCE_DIR / name, source / name) for name in sources
            ]
            copies += [
                (REPO_ROOT / name, repo / name) for name in ("LICENSE", "NOTICE")
            ]
            for original, copy in copies:
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(original, copy)
                copy.chmod(mode)
                os.utime(copy, (1_000_000 * (index + 1),) * 2)
            previous = os.umask(umask)
            try:
                files = turnhop_npm.package_files(
                    release, NPM_VERSION, source_dir=source, repo_root=repo
                )
                outputs.append(turnhop_npm.tarball(files))
            finally:
                os.umask(previous)
        self.assertEqual(outputs[0], outputs[1])


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = write_archive(self.root)
        self.output = self.root / "dist"

    def run_main(self, *args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                status = turnhop_npm.main(
                    [
                        "--archive",
                        str(self.archive),
                        "--output",
                        str(self.output),
                        *args,
                    ]
                )
            except SystemExit as error:
                status = error.code
        return status, stdout.getvalue(), stderr.getvalue()

    def test_writes_the_package_and_its_checksum(self) -> None:
        status, stdout, stderr = self.run_main()
        self.assertEqual(status, 0, stderr)
        package = self.output / f"turnhop-{NPM_VERSION}.tgz"
        data = package.read_bytes()
        self.assertEqual(
            (self.output / f"{package.name}.sha256").read_text(),
            f"{hashlib.sha256(data).hexdigest()}  {package.name}\n",
        )
        integrity = base64.b64encode(hashlib.sha512(data).digest()).decode()
        self.assertIn(f"integrity: sha512-{integrity}\n", stdout)
        self.assertIn(f"shasum: {hashlib.sha1(data).hexdigest()}\n", stdout)
        self.assertIn(f"version: {NPM_VERSION} (runs Turnhop {VERSION})\n", stdout)
        with tarfile.open(package) as tar:
            manifest = json.load(tar.extractfile("package/package.json"))
        self.assertEqual(
            manifest["turnhop"]["archive"]["size"], len(self.archive.read_bytes())
        )

        # The same inputs give the same bytes.
        status, _, stderr = self.run_main("--force")
        self.assertEqual(status, 0, stderr)
        self.assertEqual(package.read_bytes(), data)

    def test_refuses_to_replace_output_without_force(self) -> None:
        self.assertEqual(self.run_main()[0], 0)
        status, _, stderr = self.run_main()
        self.assertEqual(status, 1)
        self.assertRegex(stderr, r"^error: .*already exists\. Pass --force")

    def test_npm_revision_argument(self) -> None:
        for revision in ("0", "01", "1-x", "-1", "x", "1.5", "+1"):
            with self.subTest(revision=revision):
                status, _, stderr = self.run_main("--npm-revision", revision)
                self.assertEqual(status, 2)
                self.assertIn("invalid npm revision", stderr)
        status, _, stderr = self.run_main("--npm-revision", "2")
        self.assertEqual(status, 0, stderr)
        self.assertTrue((self.output / f"turnhop-{VERSION}.npm.2.tgz").is_file())

    def test_reports_errors(self) -> None:
        self.archive.write_bytes(b"not gzip")
        status, stdout, stderr = self.run_main()
        self.assertEqual((status, stdout), (1, ""))
        self.assertRegex(stderr, r"^error: .* is damaged")
        self.assertFalse(self.output.exists())

    def test_script_builds_from_its_own_checkout(self) -> None:
        script = REPO_ROOT / "scripts/build_turnhop_npm_package.py"
        env = {**os.environ, "CODEX_REPO_ROOT": str(self.root / "elsewhere")}
        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--archive",
                str(self.archive),
                "--output",
                str(self.output),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with tarfile.open(self.output / f"turnhop-{NPM_VERSION}.tgz") as tar:
            notice = tar.extractfile("package/NOTICE").read()
        self.assertEqual(notice, (REPO_ROOT / "NOTICE").read_bytes())

    def test_launcher_installs_the_archive_it_pins(self) -> None:
        node = launcher_node()
        if node is None:
            self.skipTest("needs Node.js 18 or newer on x86-64 Linux with glibc 2.39+")
        self.assertEqual(self.run_main()[0], 0)
        installed = self.root / "installed"
        with tarfile.open(self.output / f"turnhop-{NPM_VERSION}.tgz") as tar:
            for info in tar.getmembers():
                target = installed / info.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(info).read())
                target.chmod(info.mode)
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root),
            "XDG_CACHE_HOME": str(self.root / "cache"),
        }
        command = [node, str(installed / "package/bin/turnhop.js")]
        first = subprocess.run(
            [*command, "hello"],
            env={**env, "TURNHOP_ARCHIVE": str(self.archive)},
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, "turnhop-fake hello\n")
        self.assertIn(f"installed Turnhop {VERSION}", first.stderr)
        second = subprocess.run(
            [*command, "again"], env=env, capture_output=True, text=True, timeout=120
        )
        self.assertEqual((second.returncode, second.stderr), (0, ""))
        self.assertEqual(second.stdout, "turnhop-fake again\n")
        release = turnhop_npm.read_release(self.archive)
        cache = self.root / "cache/turnhop" / release.install_name
        self.assertTrue((cache / turnhop_npm.MARKER).is_file())


if __name__ == "__main__":
    unittest.main()
