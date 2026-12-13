#!/usr/bin/env python3

import argparse
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from codex_package.cli import parse_args
from codex_package.cli import parse_package_version
from codex_package.version import read_workspace_version


class PackageVersionTest(unittest.TestCase):
    def test_threadline_version_has_its_own_release_sequence(self) -> None:
        with patch.object(sys, "argv", ["build", "--variant", "threadline"]):
            self.assertEqual(
                parse_args().package_version, read_workspace_version() + "-threadline.1"
            )
        with patch.object(sys, "argv", ["build"]):
            self.assertEqual(parse_args().package_version, read_workspace_version())
        args = ["build", "--variant", "threadline", "--package-version", "1.2.3"]
        with patch.object(sys, "argv", args):
            self.assertEqual(parse_args().package_version, "1.2.3")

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
