#!/usr/bin/env python3
"""Tests for the Turnhop third-party notices and their generator."""

from pathlib import Path
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from codex_package import third_party_notices as notices
from codex_package.targets import REPO_ROOT
from codex_package.targets import TARGET_SPECS
from codex_package.turnhop import turnhop_files

CONFIG = REPO_ROOT / "third_party/notices/components.toml"
OUTPUT = REPO_ROOT / "third_party/notices/THIRD-PARTY-NOTICES.txt"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class GeneratorTest(unittest.TestCase):
    def test_license_files_are_top_level_or_in_a_licenses_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            crate = Path(tmp)
            for name in (
                "LICENSE-MIT",
                "COPYING",
                "NOTICE",
                "README.md",
                "src/LICENSE",
            ):
                write(crate / name, name)
            write(crate / "LICENSES/Apache-2.0.txt", "apache")
            write(crate / "docs/terms.txt", "declared")
            found = notices.license_files(crate, "docs/terms.txt")
            self.assertEqual(
                [notices.text_label(path, crate) for path in found],
                [
                    "COPYING",
                    "docs/terms.txt",
                    "LICENSE-MIT",
                    "LICENSES/Apache-2.0.txt",
                    "NOTICE",
                ],
            )

    def test_standard_texts_cover_each_license_in_an_expression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spdx = Path(tmp)
            write(spdx / "MIT.txt", "mit text")
            write(spdx / "Apache-2.0.txt", "apache text")
            texts = notices.spdx_texts("MIT OR Apache-2.0", spdx)
            self.assertEqual(
                texts,
                [
                    ("Apache-2.0 (SPDX standard text)", "apache text"),
                    ("MIT (SPDX standard text)", "mit text"),
                ],
            )
            with self.assertRaisesRegex(SystemExit, "BSD-3-Clause"):
                notices.spdx_texts("BSD-3-Clause", spdx)

    def test_identical_texts_are_printed_once_for_all_their_users(self) -> None:
        first = notices.Component(
            "alpha", "1.0.0", "MIT", "a", {"bin/x"}, [("LICENSE", "same")]
        )
        second = notices.Component(
            "beta", "2.0.0", "MIT", "b", {"bin/y"}, [("COPYING", "same")]
        )
        text = notices.render([second, first], "Header")
        self.assertEqual(text.count("\nsame\n"), 1)
        self.assertIn("Used by: alpha 1.0.0, beta 2.0.0", text)
        self.assertLess(text.index("alpha 1.0.0\n"), text.index("beta 2.0.0\n"))

    def test_sources_name_the_exact_release_or_commit(self) -> None:
        registry = {
            "name": "lib",
            "version": "1.2.3",
            "source": "registry+https://github.com/rust-lang/crates.io-index",
        }
        self.assertEqual(
            notices.crate_source(registry), "https://crates.io/crates/lib/1.2.3"
        )
        self.assertEqual(
            notices.source_download(registry),
            "https://static.crates.io/crates/lib/lib-1.2.3.crate",
        )
        commit = "4253de9faabb4e5c6d81d946a5e35a90f87347ee"
        github = {
            "source": f"git+https://github.com/owner/lib.git?rev=4253de9#{commit}"
        }
        self.assertEqual(
            notices.crate_source(github), f"https://github.com/owner/lib/tree/{commit}"
        )
        self.assertEqual(notices.source_download(github), notices.crate_source(github))
        other = {"source": f"git+https://example.invalid/lib?branch=main#{commit}"}
        self.assertEqual(
            notices.crate_source(other),
            f"https://example.invalid/lib (commit {commit})",
        )

    def test_bundled_entries_can_name_a_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "texts/UPSTREAM", "upstream terms")
            old = notices.Component("port", "1.0.0", "MIT", "a")
            new = notices.Component("port", "2.0.0", "MIT", "b")
            entries = [
                {"crate": "port", "version": "1.0.0", "note": "Ports commit one."},
                {"crate": "port", "version": "2.0.0", "note": "Ports commit two."},
                {"crate": "port", "texts": ["texts/UPSTREAM"]},
            ]
            notices.add_bundled([old, new], entries, root)
            self.assertEqual(
                (old.note, new.note), ("Ports commit one.", "Ports commit two.")
            )
            self.assertEqual(old.texts, [("UPSTREAM", "upstream terms")])
            self.assertEqual(new.texts, [("UPSTREAM", "upstream terms")])
            with self.assertRaisesRegex(
                SystemExit, "port 3.0.0 matches no shipped crate"
            ):
                notices.add_bundled(
                    [old, new], [{"crate": "port", "version": "3.0.0"}], root
                )

    def test_authors_are_named_when_no_text_states_a_copyright(self) -> None:
        package = {
            "authors": ["Ada Example <ada@example.invalid>", "The lib developers"]
        }
        self.assertEqual(
            notices.authors_of(package), ["Ada Example", "The lib developers"]
        )
        bare = notices.Component(
            "bare",
            "1.0.0",
            "MIT",
            "a",
            texts=[("LICENSE-MIT", "Permission is hereby granted")],
            authors=notices.authors_of(package),
        )
        held = notices.Component(
            "held",
            "1.0.0",
            "MIT",
            "b",
            texts=[("LICENSE", "Copyright (c) 2020 Ada Example")],
            authors=["Ada Example"],
        )
        template = notices.Component(
            "template",
            "1.0.0",
            "Apache-2.0 OR GPL-2.0-only",
            "c",
            texts=[
                (
                    "LICENSE-APACHE",
                    "   (c) You must retain, in the Source form of any Derivative Works\n"
                    "   Copyright [yyyy] [name of copyright owner]",
                ),
                (
                    "LICENSE-GPL",
                    " Copyright (C) 1989, 1991 Free Software Foundation, Inc.,",
                ),
            ],
            authors=["Bo"],
        )
        dated = notices.Component(
            "dated",
            "1.0.0",
            "MIT",
            "d",
            texts=[("LICENSE", "(C) 2010 Ada Example")],
            authors=["Ada Example"],
        )
        bracketed = notices.Component(
            "bracketed",
            "1.0.0",
            "MIT",
            "e",
            texts=[("LICENSE", "MIT License\n\nCopyright (c) [2021] [Ada Example]")],
            authors=["Ada Example"],
        )
        mit_template = notices.Component(
            "mit_template",
            "1.0.0",
            "MIT",
            "f",
            texts=[("MIT.txt", "Copyright <YEAR> <COPYRIGHT HOLDER>")],
            authors=["Bo"],
        )
        notices.note_missing_copyright(
            [bare, held, template, dated, bracketed, mit_template]
        )
        self.assertEqual(
            bare.note,
            "Its own license texts name no copyright holder; its authors are Ada Example, "
            "The lib developers.",
        )
        self.assertEqual(held.note, "")
        self.assertIn("its authors are Bo.", template.note)
        self.assertEqual(dated.note, "")
        self.assertEqual(bracketed.note, "")
        self.assertIn("its authors are Bo.", mit_template.note)

    def test_listed_components_need_a_license_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "texts/LICENSE", "terms")
            entry = {
                "name": "lib",
                "version": "1",
                "license": "MIT",
                "source": "https://example.invalid/lib",
                "shipped": ["bin/x"],
                "texts": ["texts/LICENSE"],
            }
            (component,) = notices.listed_components([entry], root)
            self.assertEqual(component.texts, [("LICENSE", "terms")])
            with self.assertRaisesRegex(SystemExit, "lists no license text"):
                notices.listed_components([{**entry, "texts": []}], root)

    def test_cargo_graph_keeps_runtime_third_party_crates_only(self) -> None:
        cargo = shutil.which("cargo")
        rustc = shutil.which("rustc")
        if cargo is None or rustc is None:
            self.skipTest("cargo and rustc are required")
        host = re.search(
            r"^host: (\S+)$", subprocess.check_output([rustc, "-vV"], text=True), re.M
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "ws/Cargo.toml",
                '[workspace]\nmembers = ["app"]\nresolver = "2"\n',
            )
            write(
                root / "ws/app/Cargo.toml",
                '[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n'
                '[dependencies]\nlinked = { path = "../../linked" }\n'
                'ported = { path = "../../ported" }\n'
                '[build-dependencies]\nbuildonly = { path = "../../buildonly" }\n',
            )
            write(root / "ws/app/src/main.rs", "fn main() {}\n")
            for name, spdx_id in (
                ("linked", "MIT"),
                ("buildonly", "Apache-2.0"),
                ("ported", "MIT"),
            ):
                write(
                    root / name / "Cargo.toml",
                    f'[package]\nname = "{name}"\nversion = "1.2.3"\nedition = "2021"\n'
                    f'license = "{spdx_id}"\nauthors = ["{name} author"]\n',
                )
                write(root / name / "src/lib.rs", "")
            write(root / "linked/LICENSE-MIT", "Copyright linked authors")
            write(root / "ported/LICENSE-MIT", "Permission is hereby granted")
            write(root / "texts/port-notice.txt", "Copyright (c) 1991 Port Author")
            write(root / "spdx/Apache-2.0.txt", "apache text")
            subprocess.run(
                [cargo, "generate-lockfile", "--offline"],
                cwd=root / "ws",
                check=True,
                capture_output=True,
            )
            write(
                root / "components.toml",
                'header = "Notices"\nspdx_texts = "spdx"\n'
                f'[[cargo]]\nworkspace = "ws"\ntarget = "{host[1]}"\n'
                'binaries = [{ package = "app", file = "bin/app" }]\n'
                '[[bundled]]\ncrate = "ported"\ntexts = ["texts/port-notice.txt"]\n',
            )
            text = notices.generate(root / "components.toml", root, {})
        self.assertIn("linked 1.2.3\n  License: MIT\n", text)
        self.assertIn("  Included in: bin/app\n", text)
        self.assertIn("Copyright linked authors", text)
        self.assertNotIn("linked author.", text)
        # The notice of code that ported bundles names that code's holder, not ported's.
        self.assertIn(
            "Note: Its own license texts name no copyright holder; its authors are ported author.\n",
            text,
        )
        self.assertIn("Copyright (c) 1991 Port Author", text)
        self.assertNotIn("buildonly", text)
        self.assertNotIn("app 0.1.0", text)
        self.assertRegex(text, r"\n  ws/Cargo.lock [0-9a-f]{64}\n")

    def test_crates_without_license_files_need_a_reviewed_entry(self) -> None:
        cargo = shutil.which("cargo")
        rustc = shutil.which("rustc")
        if cargo is None or rustc is None:
            self.skipTest("cargo and rustc are required")
        host = re.search(
            r"^host: (\S+)$", subprocess.check_output([rustc, "-vV"], text=True), re.M
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "ws/Cargo.toml",
                '[workspace]\nmembers = ["app"]\nresolver = "2"\n',
            )
            write(
                root / "ws/app/Cargo.toml",
                '[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n'
                '[dependencies]\nbare = { path = "../../bare" }\nanon = { path = "../../anon" }\n',
            )
            write(root / "ws/app/src/main.rs", "fn main() {}\n")
            write(
                root / "bare/Cargo.toml",
                '[package]\nname = "bare"\nversion = "1.0.0"\nedition = "2021"\n'
                'license = "MIT"\nauthors = ["Ada Example <ada@example.invalid>"]\n',
            )
            write(root / "bare/src/lib.rs", "")
            write(
                root / "anon/Cargo.toml",
                '[package]\nname = "anon"\nversion = "2.0.0"\nedition = "2021"\nlicense = "MIT"\n',
            )
            write(root / "anon/src/lib.rs", "")
            write(root / "spdx/MIT.txt", "mit text")
            subprocess.run(
                [cargo, "generate-lockfile", "--offline"],
                cwd=root / "ws",
                check=True,
                capture_output=True,
            )
            graph = (
                'header = "Notices"\nspdx_texts = "spdx"\n'
                f'[[cargo]]\nworkspace = "ws"\ntarget = "{host[1]}"\n'
                'binaries = [{ package = "app", file = "bin/app" }]\n'
            )
            write(root / "components.toml", graph)
            with self.assertRaisesRegex(
                SystemExit, "need a crate_texts entry: anon 2.0.0, bare 1.0.0$"
            ):
                notices.generate(root / "components.toml", root, {})
            write(
                root / "components.toml",
                graph
                + '[[crate_texts]]\ncrate = "bare"\nversion = "1.0.0"\nfiles = []\n'
                'checked = "https://example.invalid/bare/tree/abc"\n'
                '[[crate_texts]]\ncrate = "anon"\nversion = "2.0.0"\nfiles = []\n'
                'checked = "https://example.invalid/anon/tree/def"\n',
            )
            text = notices.generate(root / "components.toml", root, {})
        self.assertIn(
            "its source repository has none at https://example.invalid/bare/tree/abc.",
            text,
        )
        self.assertIn("its copyright holders are its authors: Ada Example.", text)
        self.assertNotIn("ada@example.invalid", text)
        self.assertIn("\nmit text\n", text)
        self.assertIn(
            "none at https://example.invalid/anon/tree/def. The standard text of its declared "
            "license follows; its package names no authors.",
            " ".join(text.split()),
        )

    def test_binaries_built_together_share_their_crate_features(self) -> None:
        cargo = shutil.which("cargo")
        rustc = shutil.which("rustc")
        if cargo is None or rustc is None:
            self.skipTest("cargo and rustc are required")
        host = re.search(
            r"^host: (\S+)$", subprocess.check_output([rustc, "-vV"], text=True), re.M
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root / "ws/Cargo.toml",
                '[workspace]\nmembers = ["one", "two"]\nresolver = "2"\n',
            )
            # Only "one" enables the feature of "shared" that links "extra",
            # but one build compiles "shared" once, with the feature, for both.
            for name, features in (("one", ', features = ["more"]'), ("two", "")):
                write(
                    root / f"ws/{name}/Cargo.toml",
                    f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n'
                    f'[dependencies]\nshared = {{ path = "../../shared"{features} }}\n',
                )
                write(root / f"ws/{name}/src/main.rs", "fn main() {}\n")
            write(
                root / "shared/Cargo.toml",
                '[package]\nname = "shared"\nversion = "1.0.0"\nedition = "2021"\n'
                'license = "MIT"\n[dependencies]\nextra = { path = "../extra", optional = true }\n'
                '[features]\nmore = ["dep:extra"]\n',
            )
            write(
                root / "extra/Cargo.toml",
                '[package]\nname = "extra"\nversion = "2.0.0"\nedition = "2021"\nlicense = "MIT"\n',
            )
            for name in ("shared", "extra"):
                write(root / name / "src/lib.rs", "")
                write(root / name / "LICENSE", f"Copyright {name} authors")
            subprocess.run(
                [cargo, "generate-lockfile", "--offline"],
                cwd=root / "ws",
                check=True,
                capture_output=True,
            )
            write(
                root / "components.toml",
                'header = "Notices"\nspdx_texts = "spdx"\n'
                f'[[cargo]]\nworkspace = "ws"\ntarget = "{host[1]}"\n'
                'binaries = [{ package = "one", file = "bin/one" }, '
                '{ package = "two", file = "bin/two" }]\n',
            )
            text = notices.generate(root / "components.toml", root, {})
        self.assertIn("extra 2.0.0\n  License: MIT\n", text)
        self.assertIn(
            "  Included in: bin/one, bin/two\n", text.split("extra 2.0.0\n", 1)[1]
        )


class CheckedInNoticesTest(unittest.TestCase):
    def test_notices_were_generated_from_the_current_lockfile_and_config(self) -> None:
        header = OUTPUT.read_text(encoding="utf-8").split("COMPONENTS", 1)[0]
        recorded = dict(re.findall(r"^  (\S+) ([0-9a-f]{64})$", header, re.M))
        for name in ("third_party/notices/components.toml", "codex-rs/Cargo.lock"):
            digest = hashlib.sha256((REPO_ROOT / name).read_bytes()).hexdigest()
            self.assertEqual(
                recorded.get(name),
                digest,
                f"{name} changed; regenerate {OUTPUT.relative_to(REPO_ROOT)}",
            )

    def test_listed_components_and_texts_are_present(self) -> None:
        config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
        text = OUTPUT.read_text(encoding="utf-8")
        for entry in config.get("component", []):
            self.assertIn(f"\n{entry['name']} {entry['version']}\n", text)
            for relative in entry["texts"]:
                self.assertTrue((REPO_ROOT / relative).is_file(), relative)
        for entry in config.get("crate_texts", []):
            for relative in entry["files"]:
                self.assertTrue((REPO_ROOT / relative).is_file(), relative)

    def test_every_vendored_text_is_printed_in_its_current_form(self) -> None:
        # The header digests cover only the config and the lockfile, so an edit
        # to a vendored text must show up here instead.
        config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
        text = OUTPUT.read_text(encoding="utf-8")
        vendored = [r for e in config.get("component", []) for r in e["texts"]]
        vendored += [r for e in config.get("bundled", []) for r in e.get("texts", [])]
        vendored += [r for e in config.get("crate_texts", []) for r in e["files"]]
        self.assertTrue(vendored)
        for relative in sorted(set(vendored)):
            body = notices.read_text(REPO_ROOT / relative)
            digest = hashlib.sha256(body.encode()).hexdigest()[:16]
            self.assertIn(
                f"\n[{digest}] ",
                text,
                f"{relative} changed; regenerate {OUTPUT.relative_to(REPO_ROOT)}",
            )

    def test_packages_ship_the_notices(self) -> None:
        for target in ("x86_64-unknown-linux-gnu", "x86_64-unknown-linux-musl"):
            files = turnhop_files(TARGET_SPECS[target])
            self.assertEqual(files["THIRD-PARTY-NOTICES.txt"], OUTPUT)


if __name__ == "__main__":
    unittest.main()
