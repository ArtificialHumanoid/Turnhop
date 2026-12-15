#!/usr/bin/env python3
# Modified by the Turnhop project from OpenAI Codex.

import argparse
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from codex_package.cli import create_parser
from codex_package.cli import parse_args
from codex_package.cli import parse_package_version
from codex_package.version import read_workspace_version


class PackageVersionTest(unittest.TestCase):
    def test_turnhop_version_has_its_own_release_sequence(self) -> None:
        for upstream, expected in (
            ("1.2.3", "1.2.3-turnhop.0"),
            ("1.2.3-alpha.3", "1.2.3-alpha.3.turnhop.0"),
            ("1.2.3-alpha.10+build.2", "1.2.3-alpha.10.turnhop.0+build.2"),
            ("1.2.3+build-2", "1.2.3-turnhop.0+build-2"),
        ):
            with (
                self.subTest(upstream=upstream),
                patch("codex_package.cli.read_workspace_version", return_value=upstream),
                patch.object(sys, "argv", ["build", "--variant", "turnhop"]),
            ):
                self.assertEqual(parse_args().package_version, expected)
        with patch.object(sys, "argv", ["build"]):
            self.assertEqual(parse_args().package_version, read_workspace_version())
        args = ["build", "--variant", "turnhop", "--package-version", "1.2.3"]
        with patch.object(sys, "argv", args):
            self.assertEqual(parse_args().package_version, "1.2.3")

    def test_turnhop_help_and_explicit_prerelease_version(self) -> None:
        help_text = create_parser().format_help()
        self.assertIn("-turnhop.0", help_text)
        self.assertIn(".turnhop.0", help_text)
        version = "1.2.3-alpha.3.turnhop.1"
        args = ["build", "--variant", "turnhop", "--package-version", version]
        with patch.object(sys, "argv", args):
            self.assertEqual(parse_args().package_version, version)

    def test_accepts_release_prerelease_and_build_versions(self) -> None:
        for version in (
            "0.0.0",
            "1.2.3",
            "0.0.0-internal.deadbeef",
            "1.2.3-alpha.1+build.01",
            "18446744073709551615.0.0",
        ):
            with self.subTest(version=version):
                self.assertEqual(parse_package_version(version), version)

    def test_rejects_versions_the_runtime_cannot_parse(self) -> None:
        for version in (
            "",
            "1",
            "1.2",
            "1.2.3.4",
            "v1.2.3",
            "01.2.3",
            "1.02.3",
            "1.2.03",
            "1.2.3-",
            "1.2.3-alpha..1",
            "1.2.3-01",
            "1.2.3+",
            "1.2.3+build..1",
            "18446744073709551616.0.0",
        ):
            with self.subTest(version=version):
                with self.assertRaises(argparse.ArgumentTypeError):
                    parse_package_version(version)


if __name__ == "__main__":
    unittest.main()
