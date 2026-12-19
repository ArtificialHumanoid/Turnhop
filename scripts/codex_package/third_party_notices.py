"""Third-party notices for the Turnhop packages.

Cargo supplies the Rust part: every crate in a shipped binary's run-time
dependency graph (``cargo tree -e normal,no-proc-macro``), with the license and
notice files from that crate's own source. ``[[bundled]]`` entries add the
license and notice texts of code that a crate contains from elsewhere, such as
C code that it compiles or code that it forks or translates, and can add a
note. ``[[component]]`` entries cover what Cargo does not build here: the
prebuilt V8 archive's C++ libraries, the C libraries inside the copied helpers
and the Rust standard library. A crate whose package omits its license file
needs a ``[[crate_texts]]`` entry: either the file from its source repository,
or, when the repository has none, the location that was checked, in which case
the standard text of its declared license is used. When a crate's own license
texts name no copyright holder, its entry names the authors in its package.

Run this from the repository root on a machine whose Cargo registry already
holds the locked sources:

    PYTHONPATH=scripts python3 -m codex_package.third_party_notices \\
        --config third_party/notices/components.toml \\
        --output third_party/notices/THIRD-PARTY-NOTICES.txt \\
        [--workspace ripgrep=/path/to/ripgrep-16.0.0]

The output records the SHA-256 of each input Cargo.lock and of the
configuration, so a test can detect notices generated from other inputs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import tomllib
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

LICENSE_FILE = re.compile(
    r"^(licen[cs]e|copying|copyright|notice|unlicense|patents|third[-_ ]?party)", re.I
)
LICENSE_DIR = re.compile(r"^licen[cs]es$", re.I)
# A line that states a copyright: "Copyright ..." other than the wording of a
# license (copyright notice, copyright owner, a placeholder such as [yyyy] or
# <year>, the FSF's copyright in the GPL itself), or "(c)" or "©" followed by a
# year, unlike the "(c)" that numbers a clause of the Apache License. Brackets
# around real values, as in "Copyright (c) [2021] [Name]", still state one.
COPYRIGHT_LINE = re.compile(
    r"^\W*(?:copyright(?!\s*(?:notices?|statements?|holders?|owners?|and|licen[cs]e)\b)"
    r"(?!\s*(?:\(c\)\s*)?[\[<]\s*\D)(?![,;.])(?![^\n]*free software foundation)"
    r"|(?:\(c\)|©)(?=\s*\d))\s*\S",
    re.I | re.M,
)
TREE_LINE = re.compile(r"^(?P<name>\S+) v(?P<version>\S+)(?: \((?P<source>[^)]*)\))?$")
DEPTH = re.compile(r"^\d+")
WIDTH = 79
# Source directory of each Cargo component, for license files of bundled C code.
_SOURCE_DIRS: dict[tuple[str, str, str], Path] = {}


@dataclass
class Component:
    name: str
    version: str
    license: str
    source: str
    shipped: set[str] = field(default_factory=set)
    texts: list[tuple[str, str]] = field(default_factory=list)
    note: str = ""
    authors: list[str] = field(default_factory=list)

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.name.lower(), self.version, self.source)

    def add_note(self, note: str) -> None:
        self.note = " ".join(part for part in (self.note, note) if part)


def read_text(path: Path) -> str:
    return (
        path.read_bytes()
        .decode("utf-8", errors="replace")
        .replace("\r\n", "\n")
        .strip("\n")
    )


def license_files(directory: Path, declared: str | None) -> list[Path]:
    """Top-level license and notice files, the files of a top-level
    ``LICENSES`` directory and a declared ``license-file``."""
    found = set()
    for path in directory.iterdir():
        if path.is_file() and LICENSE_FILE.match(path.name):
            found.add(path)
        elif path.is_dir() and LICENSE_DIR.match(path.name):
            found.update(child for child in path.iterdir() if child.is_file())
    if declared:
        path = (directory / declared).resolve()
        if path.is_file():
            found.add(path)
    return sorted(found, key=lambda path: text_label(path, directory).lower())


def text_label(path: Path, directory: Path) -> str:
    """The file's path within the crate, or its name if it lies outside."""
    try:
        return path.relative_to(directory.resolve()).as_posix()
    except ValueError:
        try:
            return path.relative_to(directory).as_posix()
        except ValueError:
            return path.name


def authors_of(package: dict) -> list[str]:
    """Cargo authors without their e-mail addresses."""
    names = (
        re.sub(r"\s*<[^>]*>", "", author).strip()
        for author in package.get("authors") or []
    )
    return [name for name in names if name]


def cargo_lines(args: list[str], cwd: Path) -> list[str]:
    result = subprocess.run(
        ["cargo", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.splitlines()


def tree_packages(
    workspace: Path, target: str, packages: list[str], features: list[str]
) -> dict[str, set[tuple[str, str]]]:
    """Crates in the run-time dependency graph of each of ``packages``.

    One build compiles the packages together, so Cargo unifies their
    features: a feature that one package enables in a shared crate also
    applies where another package uses that crate. Build dependencies and
    procedural macros run only while compiling, so they and their own
    dependencies are left out. A crate in the graph may still contribute no
    code to a binary, for example when its code is for another platform.
    """
    args = ["tree", "--locked", "--offline", "-e", "normal,no-proc-macro"]
    args += ["--target", target, "--prefix", "depth", "-f", "{p}"]
    for package in packages:
        args += ["-p", package]
    if features:
        args += ["--features", ",".join(features)]
    # Cargo prints each crate's dependencies only where the crate first
    # appears in the whole output, so the edges are collected from every root
    # before each root's crates are found by walking them.
    edges: dict[str, set[str]] = {}
    keys: dict[str, tuple[str, str]] = {}
    roots: list[tuple[str, str]] = []
    stack: list[str] = []
    for line in cargo_lines(args, workspace):
        depth = DEPTH.match(line)
        if not depth:
            continue
        match = TREE_LINE.match(line[depth.end() :].strip().removesuffix(" (*)"))
        if not match:
            continue
        node = f"{match['name']} {match['version']} {match['source'] or ''}"
        keys[node] = (match["name"], match["version"])
        level = int(depth[0])
        del stack[level:]
        if level == 0:
            roots.append((match["name"], node))
        else:
            edges.setdefault(stack[-1], set()).add(node)
        stack.append(node)
    by_root: dict[str, set[tuple[str, str]]] = {}
    for name, root in roots:
        seen, queue = {root}, [root]
        while queue:
            for child in edges.get(queue.pop(), ()):
                if child not in seen:
                    seen.add(child)
                    queue.append(child)
        by_root[name] = {keys[node] for node in seen}
    return by_root


def cargo_components(
    config: dict,
    workspace: Path,
    spdx: Path,
    root: Path,
    overrides: dict[tuple[str, str], dict],
    used_overrides: set[tuple[str, str]],
    unreviewed: list[str],
) -> list[Component]:
    metadata = json.loads(
        "\n".join(
            cargo_lines(
                ["metadata", "--format-version", "1", "--locked", "--offline"],
                workspace,
            )
        )
    )
    # Turnhop's own workspace is covered by its license. Another project's
    # workspace (ripgrep's) is third-party code like its dependencies.
    members = (
        set() if config.get("members_source") else set(metadata["workspace_members"])
    )
    by_key = {}
    for package in metadata["packages"]:
        if package["id"] in members:
            continue
        if package["id"] in metadata["workspace_members"]:
            package = {
                **package,
                "source": None,
                "repository": config["members_source"],
            }
        by_key.setdefault((package["name"], package["version"]), package)
    shipped: dict[tuple[str, str], set[str]] = {}
    binaries = config["binaries"]
    by_root = tree_packages(
        workspace,
        config["target"],
        [b["package"] for b in binaries],
        config.get("features", []),
    )
    for binary in binaries:
        if binary["package"] not in by_root:
            raise SystemExit(f"cargo tree printed no tree for {binary['package']}")
        for key in by_root[binary["package"]]:
            shipped.setdefault(key, set()).add(binary["file"])
    components = []
    for key in sorted(shipped):
        package = by_key.get(key)
        if package is None:
            continue  # A workspace member, covered by Turnhop's own license.
        directory = Path(package["manifest_path"]).parent
        component = Component(
            name=package["name"],
            version=package["version"],
            license=package.get("license") or "see license files",
            source=crate_source(package),
            shipped=shipped[key],
            authors=authors_of(package),
        )
        _SOURCE_DIRS[component.key] = directory
        for path in license_files(directory, package.get("license_file")):
            component.texts.append((text_label(path, directory), read_text(path)))
        override = overrides.get(key)
        if override is not None:
            used_overrides.add(key)
            if component.texts:
                raise SystemExit(
                    f"{key[0]} {key[1]} ships license files; remove its crate_texts entry"
                )
            if override["files"]:
                component.texts = [
                    (Path(f).name, read_text(root / f)) for f in override["files"]
                ]
                component.add_note(
                    "The crate's package omits its license file. The text below is from its "
                    f"source repository: {override['origin']}."
                )
            else:
                component.texts = spdx_texts(component.license, spdx)
                holders = (
                    "its copyright holders are its authors: "
                    + ", ".join(component.authors)
                    if component.authors
                    else "its package names no authors"
                )
                component.add_note(
                    "The crate's package has no license file, and its source repository has "
                    f"none at {override['checked']}. The standard text of its declared license "
                    f"follows; {holders}."
                )
        elif not component.texts:
            unreviewed.append(f"{key[0]} {key[1]}")
        if "MPL-2.0" in component.license:
            component.add_note(
                f"Its unmodified source code is available at {source_download(package)}."
            )
        components.append(component)
    return components


def crate_source(package: dict) -> str:
    source = package.get("source") or ""
    if source.startswith("registry+"):
        return f"https://crates.io/crates/{package['name']}/{package['version']}"
    if source.startswith("git+"):
        # git+URL?rev=REV#COMMIT: the fragment is the exact commit Cargo locked.
        url, _, commit = source.removeprefix("git+").partition("#")
        url = url.split("?")[0].removesuffix(".git")
        if not commit:
            return url
        if url.startswith("https://github.com/"):
            return f"{url}/tree/{commit}"
        return f"{url} (commit {commit})"
    return package.get("repository") or source


def source_download(package: dict) -> str:
    """Where the crate's exact source can be downloaded."""
    if (package.get("source") or "").startswith("registry+"):
        name, version = package["name"], package["version"]
        return f"https://static.crates.io/crates/{name}/{name}-{version}.crate"
    return crate_source(package)


def spdx_texts(expression: str, directory: Path) -> list[tuple[str, str]]:
    texts = []
    for identifier in sorted(set(re.findall(r"[A-Za-z0-9.+-]+", expression))):
        if identifier in {"OR", "AND", "WITH"}:
            continue
        path = directory / f"{identifier}.txt"
        if not path.is_file():
            raise SystemExit(
                f"no standard license text for {identifier} in {directory}"
            )
        texts.append((f"{identifier} (SPDX standard text)", read_text(path)))
    return texts


def vendored_text(root: Path, relative: str, spdx: Path | None) -> tuple[str, str]:
    """A text vendored in this repository, labelled like spdx_texts() when it
    is one of the standard texts."""
    path = root / relative
    if spdx is not None and path.parent.resolve() == spdx.resolve():
        return (f"{path.stem} (SPDX standard text)", read_text(path))
    return (path.name, read_text(path))


def add_bundled(
    components: list[Component],
    bundled: list[dict],
    root: Path,
    spdx: Path | None = None,
) -> None:
    """Add the license files of code that a crate bundles: ``files`` inside the
    crate's source, ``texts`` vendored in this repository. An entry with a
    ``version`` applies to that version of the crate only."""
    by_name = {}
    for component in components:
        by_name.setdefault(component.name, []).append(component)
    for entry in bundled:
        matches = by_name.get(entry["crate"], [])
        if "version" in entry:
            matches = [c for c in matches if c.version == entry["version"]]
        if not matches and entry.get("required", True):
            raise SystemExit(
                f"bundled entry for {entry['crate']} {entry.get('version', '')} matches no shipped crate"
            )
        for component in matches:
            component.add_note(entry.get("note", ""))
            for relative in entry.get("files", []):
                path = cargo_source_dir(component) / relative
                if not path.is_file():
                    raise SystemExit(
                        f"{component.name} {component.version} lacks {relative}"
                    )
                component.texts.append((f"{relative}", read_text(path)))
            for relative in entry.get("texts", []):
                component.texts.append(vendored_text(root, relative, spdx))


def note_missing_copyright(components: list[Component]) -> None:
    """Name the authors of crates whose own license texts state no copyright.

    Call it before ``add_bundled``: the notices of code that a crate bundles
    name the holders of that code, not of the crate."""
    for component in components:
        if not component.authors or "its authors:" in component.note:
            continue
        if not any(COPYRIGHT_LINE.search(text) for _, text in component.texts):
            component.add_note(
                "Its own license texts name no copyright holder; its authors are "
                + ", ".join(component.authors)
                + "."
            )


def cargo_source_dir(component: Component) -> Path:
    return _SOURCE_DIRS[component.key]


def listed_components(
    entries: list[dict], root: Path, spdx: Path | None = None
) -> list[Component]:
    components = []
    for entry in entries:
        component = Component(
            name=entry["name"],
            version=entry["version"],
            license=entry["license"],
            source=entry["source"],
            shipped=set(entry["shipped"]),
            note=entry.get("note", ""),
        )
        for relative in entry.get("texts", []):
            component.texts.append(vendored_text(root, relative, spdx))
        if not component.texts:
            raise SystemExit(f"{component.name} lists no license text")
        components.append(component)
    return components


def render(components: list[Component], header: str) -> str:
    out = [header.strip(), ""]
    out += ["=" * WIDTH, "COMPONENTS", "=" * WIDTH, ""]
    groups: dict[str, list[tuple[str, str]]] = {}
    text_of: dict[str, tuple[str, str]] = {}
    for component in sorted(components, key=lambda c: (c.name.lower(), c.version)):
        out.append(f"{component.name} {component.version}")
        out.append(f"  License: {component.license}")
        out.append(f"  Source: {component.source}")
        out.append(f"  Included in: {', '.join(sorted(component.shipped))}")
        if component.note:
            out.append(f"  Note: {component.note}")
        for name, text in component.texts:
            digest = hashlib.sha256(text.encode()).hexdigest()[:16]
            groups.setdefault(digest, []).append((component.name, component.version))
            text_of[digest] = (name, text)
            out.append(f"  Text [{digest}]: {name}")
        out.append("")
    out += ["=" * WIDTH, "LICENSE AND NOTICE TEXTS", "=" * WIDTH, ""]
    for digest in sorted(groups, key=lambda d: (text_of[d][0].lower(), d)):
        users = sorted(set(groups[digest]), key=lambda item: (item[0].lower(), item[1]))
        out.append("-" * WIDTH)
        out.append(f"[{digest}] {text_of[digest][0]}")
        out.append(
            "Used by: " + ", ".join(f"{name} {version}" for name, version in users)
        )
        out.append("-" * WIDTH)
        out.append(text_of[digest][1])
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate(config_path: Path, root: Path, workspaces: dict[str, Path]) -> str:
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    spdx = root / config["spdx_texts"]
    overrides = {(e["crate"], e["version"]): e for e in config.get("crate_texts", [])}
    used: set[tuple[str, str]] = set()
    unreviewed: list[str] = []
    inputs = [
        f"{config_path.resolve().relative_to(root.resolve()).as_posix()} {sha256_file(config_path)}"
    ]
    components: list[Component] = []
    for graph in config["cargo"]:
        workspace = workspaces.get(graph["workspace"]) or root / graph["workspace"]
        lockfile = workspace / "Cargo.lock"
        label = (
            graph.get("label")
            or lockfile.resolve().relative_to(root.resolve()).as_posix()
        )
        inputs.append(f"{label} {sha256_file(lockfile)}")
        components += cargo_components(
            graph, workspace, spdx, root, overrides, used, unreviewed
        )
    if unreviewed:
        raise SystemExit(
            "crates without a license file need a crate_texts entry: "
            + ", ".join(sorted(set(unreviewed)))
        )
    if unused := sorted(set(overrides) - used):
        raise SystemExit(f"crate_texts entries match no shipped crate: {unused}")
    merged: dict[tuple[str, str, str], Component] = {}
    for component in components:
        existing = merged.setdefault(component.key, component)
        if existing is not component:
            existing.shipped |= component.shipped
    components = list(merged.values())
    note_missing_copyright(components)
    add_bundled(components, config.get("bundled", []), root, spdx)
    # A listed component that Cargo also found, such as a Rust standard-library
    # dependency that a helper's graph contains, keeps one entry.
    by_version = {(c.name.lower(), c.version): c for c in components}
    for listed in listed_components(config.get("component", []), root, spdx):
        existing = by_version.get((listed.name.lower(), listed.version))
        if existing is None:
            components.append(listed)
            by_version[(listed.name.lower(), listed.version)] = listed
        else:
            existing.shipped |= listed.shipped
    header = (
        config["header"].strip()
        + "\n\nGenerated from (SHA-256):\n"
        + "\n".join(f"  {line}" for line in dict.fromkeys(inputs))
    )
    return render(components, header)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--workspace",
        action="append",
        default=[],
        help="NAME=PATH for a Cargo workspace outside this repository",
    )
    args = parser.parse_args()
    workspaces = dict(item.split("=", 1) for item in args.workspace)
    text = generate(args.config, args.root, {k: Path(v) for k, v in workspaces.items()})
    args.output.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
