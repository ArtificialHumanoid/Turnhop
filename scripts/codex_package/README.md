# Codex package builder

Modified by the Turnhop project from OpenAI Codex.

This package contains the implementation behind `scripts/build_codex_package.py`.
The top-level script is the stable executable entry point; these modules keep the
package-building logic split by responsibility.

Run the builder through `just`:

```bash
just assemble-codex-package --help
just assemble-codex-package --variant codex-app-server
just assemble-codex-package --target x86_64-unknown-linux-gnu
```

The builder creates a canonical Codex package directory:

```text
.
├── codex-package.json
├── bin
│   ├── <entrypoint>[.exe]
│   ├── codex-code-mode-host[.exe]
│   └── codex-exec-server[.exe]
├── codex-resources
│   ├── bwrap                             # Linux only
│   ├── codex-command-runner.exe          # Windows only
│   └── codex-windows-sandbox-setup.exe   # Windows only
└── codex-path
    └── rg[.exe]
```

The package directory is the primary artifact. Archive formats such as
`.tar.gz`, `.tar.zst`, and `.zip` are serializations of that directory.
The `execServer` field in `codex-package.json` advertises the packaged executor.
Installers use its presence to repair a missing executor while accepting older
packages that predate the standalone binary.

If `--target` is omitted, the builder uses the release target for the current
host platform. On Linux, that default is a musl target to match Codex release
artifacts; pass a GNU Linux target explicitly for native glibc local builds. If
`--package-dir` is omitted, the builder creates a new temporary directory and
prints its path after the package is built.

The `--variant` flag selects the package entrypoint. Supported variants are
`codex`, `codex-app-server` and `turnhop`. The `--package-version` flag sets
the version in `codex-package.json`. Both Codex variants default to
`[workspace.package].version` in `codex-rs/Cargo.toml`.

### Turnhop

Use `--variant turnhop` for the independent [Turnhop package](../../docs/turnhop.md).
It builds the same Cargo target as Codex and stages it as `bin/turnhop`.
Use the client, code-mode host and executor built from the same revision of
this fork.
The default version adds `-turnhop.0` to a stable workspace version.
If the workspace already has prerelease identifiers, it appends
`.turnhop.0` to them. For example, `1.2.3-alpha.3` becomes
`1.2.3-alpha.3.turnhop.0`. Build metadata stays at the end. For a second
build on the same upstream version, increment the final Turnhop number
and pass the full version with `--package-version`.
Both Linux formats include the user guide, LICENSE, NOTICE, third-party
licenses and the bundled Bubblewrap sources. `THIRD-PARTY-NOTICES.txt` lists
every third-party component in the packaged executables with its license
texts. After changing `codex-rs/Cargo.lock`, the V8 archive or a helper, update
`third_party/notices/components.toml` and regenerate the file with
`third_party_notices.py`, as its docstring describes; `test_third_party_notices.py`
fails when the lockfile, the configuration or a vendored text has changed since
the file was generated. Check the extracted
entrypoint's version, help and completion output before distribution.

For `x86_64-unknown-linux-gnu`, the builder also writes a native npm manifest
from the same package version and entrypoint. Run `npm pack --ignore-scripts`
inside the staged package directory and test the resulting local tarball
in an empty prefix. Only `turnhop` should appear in the prefix's `bin`
directory. The two helpers, ripgrep and bubblewrap stay inside the package.

`THIRD-PARTY-NOTICES.txt` describes one package: `x86_64-unknown-linux-gnu`
with the Bubblewrap and ripgrep helpers that the Codex release of the same
version ships in `codex-package-x86_64-unknown-linux-musl.tar.gz`. The
builder therefore refuses a Turnhop package for another target or without
`--bwrap-bin`. Pass that release's `codex-resources/bwrap` after checking
that `codex-rs/bwrap` and `codex-rs/vendor` match its tag. Packaging a
helper built from source, or another target, needs notices generated for it
first. Another target also needs a change to `TURNHOP_PACKAGE_TARGET` in
`cli.py`. Without `--rg-bin`, the builder fetches the ripgrep release that
Codex ships.

The builder passes the helper's SHA-256 digest to Cargo when it builds the
client and executor. If building them separately, export
`CODEX_BWRAP_SHA256="$(sha256sum "$bwrap" | cut -d' ' -f1)"` before their
Cargo build, where `$bwrap` points to that exact helper. The builder checks
both packaged binaries for the digest. For example, from the repository root,
with those binaries in `$bin` and that Codex archive extracted in `$codex`:

```sh
just assemble-codex-package --variant turnhop --target x86_64-unknown-linux-gnu \
  --entrypoint-bin "$bin/codex" --code-mode-host-bin "$bin/codex-code-mode-host" \
  --exec-server-bin "$bin/codex-exec-server" --strip all \
  --bwrap-bin "$codex/codex-resources/bwrap" --rg-bin "$codex/codex-path/rg" \
  --package-dir dist/turnhop --archive-output dist/turnhop.tar.gz
```

On the target Linux host, test each extracted package from the repository
root. This exercises both sandbox entrypoints with an intact helper and
with a modified copy in a temporary directory.

```sh
TURNHOP_TEST_PACKAGE=/path/to/extracted python3 -m unittest scripts/codex_package/smoke_tests/test_turnhop_bwrap.py
```

## Source-built artifacts

The builder groups missing binaries in one `cargo build` command per package.

- all targets: the selected entrypoint, unless `--entrypoint-bin` is provided
- all targets: `codex-code-mode-host`, unless `--code-mode-host-bin` is provided
- all targets: `codex-exec-server`, unless `--exec-server-bin` is provided
- Linux targets: `bwrap`, unless `--bwrap-bin` is provided
- Windows targets: `codex-command-runner` and `codex-windows-sandbox-setup`,
  unless the corresponding prebuilt helper flags are provided

The default cargo profile is `dev-small` because local iteration should favor
fast, small builds. Release jobs should pass `--cargo-profile release` and an
explicit target. Release jobs that already built and signed/notarized the
entrypoint should pass `--entrypoint-bin` so the package contains that exact
binary instead of rebuilding it.

Release jobs should likewise pass `--code-mode-host-bin` and `--exec-server-bin`
so the package preserves the signed host and executor beside the entrypoint.

On Linux and macOS, the builder strips symbols from the **package copies** of
source-built release-profile entrypoint, code-mode host, and executor binaries. Cargo outputs
retain their symbols for debugging. The default `--strip auto` also preserves
development/profiling builds and prebuilt inputs
byte-for-byte, including signatures. Use `--strip all` to also strip prebuilt
first-party executable copies, or `--strip none` to keep symbols in every package copy.
Strip before production signing; `--strip all` is not appropriate for inputs
whose release signatures must be preserved. Windows MSVC symbols are separate
PDB files and are not included in the package.

macOS uses `xcrun strip -S -x`, matching the release pipeline and preserving
executable ad-hoc signatures. Linux uses `llvm-strip`, a target-prefixed GNU
strip, or native GNU strip when the host architecture matches. For cross builds,
install `llvm-strip` or pass `--strip-tool /path/to/target-strip`. Missing tools
or strip failures fail the build; use `--strip none` to deliberately opt out.
Third-party resources are copied unchanged. In particular, never strip `bwrap`
after its integrity digest has been embedded in Codex.

Release jobs that already built package resource binaries should also pass the
corresponding resource flags: `--bwrap-bin` for Linux packages, and
`--codex-command-runner-bin` plus `--codex-windows-sandbox-setup-bin` for
Windows packages. This keeps package archive creation as a pure staging step
after signing instead of rebuilding resources.

When the builder compiles `codex-code-mode-host`, it uses Bazel to build the
target's sandboxed V8 archive and generated Rust bindings, then passes both to
Cargo. Supplying `--code-mode-host-bin` skips this step even when Cargo needs to
build other binaries. To build without Bazel, set `V8_FROM_SOURCE=1` or supply
both `RUSTY_V8_ARCHIVE` and `RUSTY_V8_SRC_BINDING_PATH`.

`rg` is not built from this repository, so the builder fetches it from the
DotSlash manifest at `scripts/codex_package/rg`. Downloaded archives are cached
under `$TMPDIR/codex-package/<target>-rg` and are reused only after the recorded
size and SHA-256 digest have been verified. Pass `--rg-bin` to use a local
ripgrep executable instead.
