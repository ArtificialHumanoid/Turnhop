"""Build the GitHub Actions matrices before Turnhop allocates any platform runners."""

import json
import os


def release_target(event, requested):
    if event != "workflow_dispatch" or not requested:
        return "linux"
    if requested not in ("linux", "macos", "windows"):
        raise ValueError("Unknown release target")
    return requested


def v8_rows(systems):
    for system in systems:
        target = system["target"]
        arch = "amd64" if target.startswith("x86_64") else "arm64"
        mac = "apple" in target
        for libc in ("",) if mac else ("gnu", "musl"):
            suffix = "_musl" if libc == "musl" else ""
            platform = ("macos_" if mac else "linux_") + arch + suffix
            for sandbox in (False, True):
                yield {
                    "runner": system["runner"],
                    "bazel_config": "ci-macos" if mac else "ci-v8",
                    "platform": platform,
                    "sandbox": sandbox,
                    "target": target if mac else target.removesuffix("gnu") + libc,
                    "variant": "ptrcomp-sandbox" if sandbox else "release",
                }


def plan(event, requested):
    target = release_target(event, requested)
    linux = "ubuntu-24.04"
    gnu = "x86_64-unknown-linux-gnu"
    systems = [
        {"runner": linux, "target": gnu},
        {"runner": "ubuntu-24.04-arm", "target": "aarch64-unknown-linux-gnu"},
    ]
    tests = [
        {"os": linux, "target": gnu},
        {"os": linux, "target": "x86_64-unknown-linux-musl"},
    ]
    builds = [{"os": linux, "target": gnu}]
    lint = [{"name": "Linux", "runner": linux}]
    release = []
    if target == "macos":
        intel = {"runner": "macos-15-intel", "target": "x86_64-apple-darwin"}
        arm = {"runner": "macos-15", "target": "aarch64-apple-darwin"}
        systems.extend([intel, arm])
        tests.extend(
            {"os": row["runner"], "target": row["target"]} for row in [intel, arm]
        )
        builds.append({"os": arm["runner"], "target": arm["target"]})
        lint.append({"name": "macOS", "runner": arm["runner"]})
        release.append(arm)
    elif target == "windows":
        release = [
            {"runner": "windows-2025", "target": "x86_64-pc-windows-msvc"},
            {"runner": "windows-11-arm", "target": "aarch64-pc-windows-msvc"},
        ]
        systems.extend(release)
        builds.append({"os": "windows-2025", "target": "x86_64-pc-windows-gnullvm"})
        lint.append({"name": "Windows", "runner": "windows-2025"})

    return {
        "bazel_test": tests,
        "bazel_build": builds,
        "argument_lint": lint,
        "voice": systems,
        "cargo_v8": systems
        + [
            dict(row, target=row["target"].removesuffix("gnu") + "musl")
            for row in systems
            if row["target"].endswith("-linux-gnu")
        ],
        "lint": [dict(row, profile="dev") for row in systems]
        + [dict(row, profile="release") for row in release],
        # V8 on Windows has a separate source build.
        "v8": list(v8_rows(row for row in systems if "windows" not in row["target"])),
    }


if __name__ == "__main__":
    event = os.environ["GITHUB_EVENT_NAME"]
    requested = os.environ["RELEASE_TARGET"]
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print("target=" + release_target(event, requested), file=output)
        print(
            "plan=" + json.dumps(plan(event, requested), separators=(",", ":")),
            file=output,
        )
