"""Resources and build-time integrity checks for the Turnhop distribution."""

import hashlib
import mmap
from pathlib import Path

from .targets import REPO_ROOT
from .targets import TargetSpec


def turnhop_files(spec: TargetSpec) -> dict[str, Path]:
    files = {
        "LICENSE": REPO_ROOT / "LICENSE",
        "NOTICE": REPO_ROOT / "NOTICE",
        "README.md": REPO_ROOT / "docs/turnhop.md",
        "THIRD-PARTY-NOTICES.txt": REPO_ROOT
        / "third_party/notices/THIRD-PARTY-NOTICES.txt",
        "licenses/ratatui/LICENSE": REPO_ROOT / "third_party/ratatui/LICENSE",
        "licenses/rusty_v8/LICENSE": REPO_ROOT
        / "third_party/v8/licenses/rusty_v8/LICENSE",
    }
    for name in ("LICENSE", "LICENSE.v8", "LICENSE.fdlibm", "LICENSE.strongtalk"):
        files[f"licenses/v8/{name}"] = REPO_ROOT / "third_party/v8/licenses" / name
    if spec.is_linux:
        # Keep the relative layout used by bwrap/build.rs. Only ship its inputs.
        files["source/Cargo.toml"] = Path(__file__).with_name("bwrap-workspace.toml")
        for name in (
            "bwrap/Cargo.toml",
            "bwrap/build.rs",
            "bwrap/config.h",
            "bwrap/src/main.rs",
            "vendor/bubblewrap/COPYING",
            "vendor/bubblewrap/bind-mount.c",
            "vendor/bubblewrap/bind-mount.h",
            "vendor/bubblewrap/bubblewrap.c",
            "vendor/bubblewrap/network.c",
            "vendor/bubblewrap/network.h",
            "vendor/bubblewrap/utils.c",
            "vendor/bubblewrap/utils.h",
        ):
            files[f"source/{name}"] = REPO_ROOT / "codex-rs" / name
    return files


def bwrap_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_bwrap_digest(package_dir: Path, entrypoint: str) -> None:
    # Cross-builds cannot run the packaged binaries. Check for the compiled
    # constant here and exercise both sandbox entrypoints on the target host.
    digest = bwrap_sha256(package_dir / "codex-resources/bwrap").encode("ascii")
    for name in (entrypoint, "codex-exec-server"):
        path = package_dir / "bin" / name
        if path.stat().st_size:
            with path.open("rb") as handle:
                with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as binary:
                    if binary.find(digest) >= 0:
                        continue
        raise RuntimeError(f"{name} is missing the packaged CODEX_BWRAP_SHA256")
