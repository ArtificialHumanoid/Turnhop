# Modified by the Turnhop project from OpenAI Codex.
"""Canonical Codex package directory layout."""

import json
import shutil
import stat
from pathlib import Path

from .targets import PACKAGE_VARIANTS
from .targets import PackageInputs
from .targets import PackageVariant
from .targets import TargetSpec
from .turnhop import check_bwrap_digest
from .turnhop import turnhop_files


LAYOUT_VERSION = 1


def turnhop_npm_manifest(
    variant: PackageVariant, spec: TargetSpec, version: str
) -> dict[str, object] | None:
    # The preview ships native binaries directly. Only advertise the target
    # qualified for npm, and expose the client alone on the user's PATH.
    if variant.name != "turnhop" or spec.target != "x86_64-unknown-linux-gnu":
        return None
    entrypoint = f"bin/{variant.entrypoint_name(spec)}"
    return {
        "name": variant.name,
        "version": version,
        "description": "Independent terminal client based on Codex with concurrent chat switching",
        "license": "Apache-2.0",
        "bin": {variant.executable_stem: entrypoint},
        "os": ["linux"],
        "cpu": ["x64"],
        "libc": ["glibc"],
        "files": [
            entrypoint,
            "bin/codex-code-mode-host",
            "bin/codex-exec-server",
            "codex-package.json",
            "codex-path/rg",
            "codex-resources/bwrap",
            *turnhop_files(spec),
        ],
    }


def prepare_package_dir(package_dir: Path, *, force: bool) -> None:
    if package_dir.exists():
        if not package_dir.is_dir():
            raise RuntimeError(
                f"Package output exists and is not a directory: {package_dir}"
            )
        if any(package_dir.iterdir()):
            if not force:
                raise RuntimeError(
                    f"Package output directory is not empty: {package_dir}. "
                    "Pass --force to replace it."
                )
            shutil.rmtree(package_dir)

    package_dir.mkdir(parents=True, exist_ok=True)


def build_package_dir(
    package_dir: Path,
    version: str,
    variant: PackageVariant,
    spec: TargetSpec,
    inputs: PackageInputs,
) -> None:
    bin_dir = package_dir / "bin"
    resources_dir = package_dir / "codex-resources"
    path_dir = package_dir / "codex-path"
    bin_dir.mkdir()
    resources_dir.mkdir()
    path_dir.mkdir()

    if variant.name == "turnhop":
        for name, source in turnhop_files(spec).items():
            dest = package_dir / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)

    entrypoint_name = variant.entrypoint_name(spec)
    copy_executable(
        inputs.entrypoint_bin,
        bin_dir / entrypoint_name,
        is_windows=spec.is_windows,
    )
    copy_executable(
        inputs.code_mode_host_bin,
        bin_dir / f"codex-code-mode-host{spec.exe_suffix}",
        is_windows=spec.is_windows,
    )
    copy_executable(
        inputs.exec_server_bin,
        bin_dir / f"codex-exec-server{spec.exe_suffix}",
        is_windows=spec.is_windows,
    )
    copy_executable(inputs.rg_bin, path_dir / spec.rg_name, is_windows=spec.is_windows)

    if inputs.bwrap_bin is not None:
        copy_executable(inputs.bwrap_bin, resources_dir / "bwrap", is_windows=False)

    if inputs.codex_command_runner_bin is not None:
        copy_executable(
            inputs.codex_command_runner_bin,
            resources_dir / "codex-command-runner.exe",
            is_windows=True,
        )

    if inputs.codex_windows_sandbox_setup_bin is not None:
        copy_executable(
            inputs.codex_windows_sandbox_setup_bin,
            resources_dir / "codex-windows-sandbox-setup.exe",
            is_windows=True,
        )

    metadata = {
        "layoutVersion": LAYOUT_VERSION,
        "version": version,
        "target": spec.target,
        "variant": variant.name,
        "entrypoint": f"bin/{entrypoint_name}",
        "execServer": f"bin/codex-exec-server{spec.exe_suffix}",
        "resourcesDir": "codex-resources",
        "pathDir": "codex-path",
    }
    write_json(package_dir / "codex-package.json", metadata)
    npm = turnhop_npm_manifest(variant, spec, version)
    if npm is not None:
        write_json(package_dir / "package.json", npm)


def validate_package_dir(
    package_dir: Path,
    variant: PackageVariant,
    spec: TargetSpec,
) -> None:
    required_dirs = [
        Path("bin"),
        Path("codex-resources"),
        Path("codex-path"),
    ]
    for relative_dir in required_dirs:
        path = package_dir / relative_dir
        if not path.is_dir():
            raise RuntimeError(f"Missing package directory: {relative_dir}")

    metadata_path = package_dir / "codex-package.json"
    if not metadata_path.is_file():
        raise RuntimeError("Missing package metadata: codex-package.json")

    with open(metadata_path, encoding="utf-8") as fh:
        metadata = json.load(fh)

    expected_metadata = {
        "layoutVersion": LAYOUT_VERSION,
        "target": spec.target,
        "variant": variant.name,
        "entrypoint": f"bin/{variant.entrypoint_name(spec)}",
        "execServer": f"bin/codex-exec-server{spec.exe_suffix}",
        "resourcesDir": "codex-resources",
        "pathDir": "codex-path",
    }
    for key, expected in expected_metadata.items():
        actual = metadata.get(key)
        if actual != expected:
            raise RuntimeError(
                f"Invalid package metadata field {key!r}: expected {expected!r}, got {actual!r}"
            )

    required_files = [
        Path("bin") / variant.entrypoint_name(spec),
        Path("bin") / f"codex-code-mode-host{spec.exe_suffix}",
        Path("bin") / f"codex-exec-server{spec.exe_suffix}",
        Path("codex-path") / spec.rg_name,
    ]
    executable_files = list(required_files)

    if variant.name == "turnhop":
        for name, source in turnhop_files(spec).items():
            staged = package_dir / name
            if not staged.is_file() or staged.read_bytes() != source.read_bytes():
                raise RuntimeError(f"Missing or inconsistent Turnhop file: {name}")
        npm = turnhop_npm_manifest(variant, spec, metadata["version"])
        if npm is not None:
            manifest = package_dir / "package.json"
            if not manifest.is_file() or json.loads(manifest.read_text()) != npm:
                raise RuntimeError("Missing or inconsistent Turnhop package.json")
        stock = Path("bin") / PACKAGE_VARIANTS["codex"].entrypoint_name(spec)
        if (package_dir / stock).exists() or (package_dir / stock).is_symlink():
            raise RuntimeError(
                f"Unexpected stock executable in Turnhop package: {stock}"
            )

    if spec.is_linux:
        required_files.append(Path("codex-resources") / "bwrap")
        executable_files.append(Path("codex-resources") / "bwrap")

    if spec.is_windows:
        required_files.extend(
            [
                Path("codex-resources") / "codex-command-runner.exe",
                Path("codex-resources") / "codex-windows-sandbox-setup.exe",
            ]
        )

    for relative_file in required_files:
        path = package_dir / relative_file
        if not path.is_file():
            raise RuntimeError(f"Missing package file: {relative_file}")

    if not spec.is_windows:
        for relative_file in executable_files:
            path = package_dir / relative_file
            if not is_executable(path):
                raise RuntimeError(f"Package file is not executable: {relative_file}")

    if variant.name == "turnhop" and spec.is_linux:
        check_bwrap_digest(package_dir, variant.entrypoint_name(spec))


def copy_executable(src: Path, dest: Path, *, is_windows: bool) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    if not is_windows:
        mode = dest.stat().st_mode
        dest.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def write_json(path: Path, value: object) -> None:
    with open(path, "w", encoding="utf-8") as out:
        json.dump(value, out, indent=2)
        out.write("\n")


def is_executable(path: Path) -> bool:
    return bool(path.stat().st_mode & stat.S_IXUSR)
