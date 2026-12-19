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

### npm launcher

The npm registry refuses packages as large as the native Turnhop package. The
`turnhop` npm package therefore holds only the Node.js launcher in
[`turnhop_npm/`](turnhop_npm), its README rendered from
`turnhop_npm/README.template.md`, `LICENSE`, `NOTICE` and a `package.json`.
The `turnhop` field in `package.json` pins one release archive by URL, size,
unpacked size and SHA-256. On first use the launcher streams that archive into
the user's cache, hashing it while it extracts, and keeps the result only if
the digest matches and the client starts. The package has no dependencies and
no install scripts.

Build the package from the release archive exactly as the GitHub release
serves it. Download the archive, check it with its `.sha256` file, then run:

```sh
python3 scripts/build_turnhop_npm_package.py \
  --archive dist/turnhop-0.178.0-turnhop.0-x86_64-unknown-linux-gnu.tar.gz \
  --output dist/npm
```

The builder reads the archive once and refuses it unless the launcher would
install it: no more than 10,000 regular files and directories with safe
paths, a `codex-package.json` for the same version and target, and an
executable `bin/turnhop`. It derives the pins from the archive's bytes, writes
`turnhop-<version>.tgz` and a `.sha256` file, and prints the tarball's
`shasum` and `integrity`. The package version is `<release>.npm.<N>`, where
`N` comes from `--npm-revision` (default 1). That sorts after the release's
own version, which the GitHub release uses for the native package, and before
the next Turnhop build. Increase `N` for launcher changes to the same
release. The builder refuses release versions with build metadata, which npm
drops.

The tarball is byte-reproducible: sorted regular files under `package/` with
fixed modes, owners and times, compressed without a file name or time. The
gzip bytes depend on the zlib build, which the builder prints.

Run the launcher and builder tests from the repository root:

```sh
node --test scripts/codex_package/turnhop_npm/tests/launcher.test.mjs
CODEX_REPO_ROOT="$PWD" python3 -m unittest discover -s scripts/codex_package -p 'test_turnhop_npm.py'
```

The launcher supports Node.js 18 and newer; run its tests with the oldest
supported version too. From Node.js 22.15, the launcher replaces itself with
the client through `process.execve`, and the tests cover both that path and
the child-process fallback. Add
`--import ./scripts/codex_package/turnhop_npm/tests/no-execve.mjs` before
`--test` to run every test with the fallback.

Before publishing, install the tarball in an empty prefix and run it with the
real archive. Use a new `CODEX_HOME` outside `/tmp` and a new cache directory:

```sh
archive="$PWD/dist/turnhop-0.178.0-turnhop.0-x86_64-unknown-linux-gnu.tar.gz"
prefix="$(mktemp -d)"
npm install --global --prefix "$prefix" --offline --ignore-scripts \
  ./dist/npm/turnhop-0.178.0-turnhop.0.npm.1.tgz
codex_home="$(mktemp -d "$HOME/turnhop-check.XXXXXX")"
cache="$(mktemp -d)"
TURNHOP_ARCHIVE="$archive" \
  CODEX_HOME="$codex_home" XDG_CACHE_HOME="$cache" "$prefix/bin/turnhop" --version
CODEX_HOME="$codex_home" XDG_CACHE_HOME="$cache" "$prefix/bin/turnhop" update
```

The `--version` run should install the release and print its version, and
`update` should print the manual update instructions. Compare the installed
files with the archive. The first `diff` should report only the launcher's
`.turnhop-npm.json`, and the second, which compares modes, nothing:

```bash
installed="$(echo "$cache"/turnhop/0.178.0-turnhop.0-*)"
expected="$(mktemp -d)"
(umask 022 && tar -xzf "$archive" -C "$expected")
diff -r "$expected" "$installed"
diff <(cd "$expected" && find . -mindepth 1 -printf '%m %p\n' | sort) \
  <(cd "$installed" && find . -mindepth 1 ! -name .turnhop-npm.json -printf '%m %p\n' | sort)
```

Repeat the `--version` run with another new cache directory and without
`TURNHOP_ARCHIVE` to check that the pinned URL serves the archive. Then
check an upgrade and a rollback with a throwaway build of the next revision.
Both revisions pin the same archive, so neither `--version` run below should
download or install anything:

```sh
next="$(mktemp -d)"
python3 scripts/build_turnhop_npm_package.py --archive "$archive" \
  --output "$next" --npm-revision 2
npm install --global --prefix "$prefix" --offline --ignore-scripts \
  "$next/turnhop-0.178.0-turnhop.0.npm.2.tgz"
CODEX_HOME="$codex_home" XDG_CACHE_HOME="$cache" "$prefix/bin/turnhop" --version
npm install --global --prefix "$prefix" --offline --ignore-scripts \
  ./dist/npm/turnhop-0.178.0-turnhop.0.npm.1.tgz
CODEX_HOME="$codex_home" XDG_CACHE_HOME="$cache" "$prefix/bin/turnhop" --version
```

Finally, remove the package as its README describes. The prefix's `bin`
directory should then be empty:

```sh
npm uninstall --global --prefix "$prefix" turnhop
rm -rf "$cache/turnhop"
```

Delete the temporary directories afterwards. Record the commit that the
tarball was built from, with the SHA-256, `shasum` and `integrity` that the
builder printed, so that the published version can be checked as described
below.

Only the package owner publishes, from an interactive terminal, because npm
asks for two-factor authentication on each publish. Publish after this
directory is on `Dev`, where the package's repository link points. The
registry shows the publishing account's email address in the package
metadata.

```sh
npm login
npm publish ./dist/npm/turnhop-0.178.0-turnhop.0.npm.1.tgz --tag latest
npm logout
```

Publish the builder's tarball, not `npm pack` output. Every Turnhop version
is a SemVer prerelease, which npm 11 and later refuse to publish without
`--tag`; always pass `--tag latest`. A version can never be published again,
even after it is unpublished. Do not use `npm stage publish` for a new
package: it publishes a permanent `0.0.0-stage` placeholder.

To verify a published version, rebuild it from the same commit and archive
and compare the builder's `shasum` and `integrity` with the registry's:

```sh
npm view turnhop@0.178.0-turnhop.0.npm.1 dist.shasum dist.integrity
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
