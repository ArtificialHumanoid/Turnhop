"""Regression tests for runner selection in Turnhop's GitHub workflows."""

import unittest
from pathlib import Path

import yaml
from turnhop_ci import plan

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"
SUITES = ("bazel", "rust-ci", "rust-ci-full", "v8-canary")


def workflow(name):
    path = WORKFLOWS / f"{name}.yml"
    if not path.exists():
        path = path.with_suffix(".yaml")
    with path.open() as stream:
        return yaml.load(stream, Loader=yaml.BaseLoader)


class RunnerSelection(unittest.TestCase):
    def test_automatic_events_always_use_linux(self):
        linux = plan("workflow_dispatch", "linux")
        for event in ("pull_request", "pull_request_target", "push", "workflow_call"):
            for target in ("", "macos", "windows"):
                with self.subTest(event=event, target=target):
                    self.assertEqual(plan(event, target), linux)
        self.assertEqual(plan("workflow_dispatch", ""), linux)
        self.assertEqual(
            {key: len(rows) for key, rows in linux.items()},
            {
                "bazel_test": 2,
                "bazel_build": 1,
                "argument_lint": 1,
                "voice": 2,
                "cargo_v8": 4,
                "lint": 2,
                "v8": 8,
            },
        )
        for rows in linux.values():
            for row in rows:
                self.assertIn(
                    row.get("runner", row.get("os")),
                    {"ubuntu-24.04", "ubuntu-24.04-arm"},
                )

    def test_release_adds_only_the_requested_platform(self):
        baseline = plan("pull_request", "")
        for target, expected in (
            ("macos", [2, 1, 1, 2, 3, 4, 2]),
            ("windows", [0, 1, 1, 2, 4, 0, 2]),
        ):
            with self.subTest(target=target):
                selected = plan("workflow_dispatch", target)
                for name, count in zip(
                    (
                        "bazel_test",
                        "bazel_build",
                        "argument_lint",
                        "voice",
                        "lint",
                        "v8",
                        "cargo_v8",
                    ),
                    expected,
                ):
                    extra = [row for row in selected[name] if row not in baseline[name]]
                    self.assertEqual(len(selected[name]), len(baseline[name]) + count)
                    self.assertEqual(len(extra), count)
                    for row in extra:
                        runner = row.get("runner", row.get("os"))
                        self.assertTrue(runner.startswith(target + "-"))
                        self.assertNotIn("large", runner)

    def test_bad_dispatch_fails_closed(self):
        with self.assertRaises(ValueError):
            plan("workflow_dispatch", "all")

    def test_dispatch_and_matrix_wiring(self):
        for name in SUITES:
            suite = workflow(name)
            choice = suite["on"]["workflow_dispatch"]["inputs"]["release_target"]
            self.assertEqual(choice["default"], "linux")
            self.assertEqual(choice["options"], ["linux", "macos", "windows"])
            jobs = suite["jobs"]
            self.assertEqual(
                jobs["platforms"]["uses"], "./.github/workflows/turnhop-platforms.yml"
            )
            for job in jobs.values():
                matrix = job.get("strategy", {}).get("matrix", {})
                if "include" in matrix and isinstance(matrix["include"], str):
                    self.assertIn("platforms", job["needs"])
                    fields = plan("pull_request", "")
                    self.assertIn(
                        matrix["include"],
                        {
                            "${{ fromJSON(needs.platforms.outputs.plan)." + key + " }}"
                            for key in fields
                        },
                    )

    def test_upstream_tags_cannot_select_mac_runners(self):
        for name, first in (
            ("rust-release", "tag-check"),
            ("rusty-v8-release", "metadata"),
        ):
            self.assertEqual(
                workflow(name)["jobs"][first]["if"],
                "github.repository == 'openai/codex'",
            )

    def test_v8_variants_match_the_build_target(self):
        rows = plan("workflow_dispatch", "macos")["v8"]
        for arch, alias in (("x86_64", "amd64"), ("aarch64", "arm64")):
            for system, platform in (
                ("apple-darwin", f"macos_{alias}"),
                ("unknown-linux-gnu", f"linux_{alias}"),
                ("unknown-linux-musl", f"linux_{alias}_musl"),
            ):
                variants = {
                    (row["sandbox"], row["variant"])
                    for row in rows
                    if row["target"] == f"{arch}-{system}"
                    and row["platform"] == platform
                }
                self.assertEqual(
                    variants, {(False, "release"), (True, "ptrcomp-sandbox")}
                )

    def test_standalone_jobs_are_gated_before_allocation(self):
        for name, job, target in (
            ("bazel", "test-windows-shard", "windows"),
            ("bazel", "test-windows", "windows"),
            ("bazel", "test-windows-native-main", "windows"),
            ("rust-ci-full", "tests_windows_x64", "windows"),
            ("rust-ci-full", "tests_windows_arm64", "windows"),
            ("rust-ci-full", "tests_macos_aarch64", "macos"),
            ("v8-canary", "build-windows-source", "windows"),
        ):
            config = workflow(name)["jobs"][job]
            self.assertIn("platforms", config["needs"])
            self.assertIn(f"needs.platforms.outputs.target == '{target}'", config["if"])

    def test_no_unconditional_non_linux_pr_jobs(self):
        # Walk the local workflow calls as well as the PR entry points.
        pending = [
            path.stem
            for path in WORKFLOWS.glob("*.y*ml")
            if {"pull_request", "pull_request_target"}.intersection(
                workflow(path.stem).get("on", {})
            )
        ]
        self.assertTrue({"blocking-ci", "v8-canary"}.issubset(pending))
        seen = set()
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            for job_id, job in workflow(name)["jobs"].items():
                with self.subTest(workflow=name, job=job_id):
                    if "uses" in job:
                        pending.append(Path(job["uses"]).stem)
                    elif name == "cargo-v8-tests":
                        caller = workflow("v8-canary")["jobs"][name]
                        self.assertIn("platforms", caller["needs"])
                        self.assertEqual(
                            caller["with"]["plan"],
                            "${{ needs.platforms.outputs.plan }}",
                        )
                        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
                        self.assertEqual(
                            job["strategy"]["matrix"]["include"],
                            "${{ fromJSON(inputs.plan).cargo_v8 }}",
                        )
                    elif "needs.platforms.outputs.target ==" not in job.get("if", ""):
                        runner = job["runs-on"]
                        if runner in ("${{ matrix.os }}", "${{ matrix.runner }}"):
                            self.assertIn(
                                "fromJSON(needs.platforms.outputs.plan)",
                                job["strategy"]["matrix"]["include"],
                            )
                        else:
                            self.assertIn(runner, ("ubuntu-24.04", "ubuntu-latest"))


if __name__ == "__main__":
    unittest.main()
