# Workflow Strategy

Modified by the Turnhop project from OpenAI Codex.

## Turnhop runner policy

Pull requests, including Dependabot updates, use standard GitHub-hosted Linux
runners. Pushes and manual runs default to Linux too. The platform selector
builds the matrices before GitHub allocates runners. A change to V8 can trigger
extra Linux builds without requesting a Mac.

To check a release candidate on another platform, open **Actions**, choose
the Bazel, Rust CI, full Rust CI or V8 canary workflow, and select **Run workflow**.
Select the candidate revision containing these workflows and choose `macos`
or `windows` under `release_target`. The selection adds that platform to
Linux for that run only. The full Rust CI summary requires tests on each
selected platform. These checks do not publish a release. The upstream
Codex and V8 tag publishers are restricted to the upstream repository.

Run the runner policy tests locally with

```sh
uv run --no-project --with PyYAML==6.0.3 python -B .github/scripts/test_turnhop_ci.py
```

## Pull Requests

- Required checks run against GitHub's synthetic merge commit, not the pull
  request head alone. This includes changes already on the target branch.
- `bazel.yml` is the main pre-merge verification path for Rust code.
  It runs Bazel `test` and Bazel `clippy` on the supported Bazel targets,
  including the generated Rust test binaries needed to lint inline `#[cfg(test)]`
  code.
- `rust-ci.yml` keeps the Cargo-native PR checks intentionally small:
  - `cargo fmt --check`
  - `cargo shear`
  - `argument-comment-lint` on Linux when relevant files change
  - `tools/argument-comment-lint` package tests when the lint or its workflow wiring changes

## Additional checks on `main` and manual runs

- `bazel.yml` also runs on pushes to `main`.
  This re-verifies the merged Bazel path and populates the public GCS cache.
- `rust-ci-full.yml` is the full Cargo-native verification workflow.
  Its jobs cover the following checks on the selected platforms.
  - Cargo `clippy`
  - Cargo `nextest` via per-platform archive-backed shards
  - Windows ARM64 nextest archives cross-compiled on Windows x64, then replayed on native Windows ARM64 shards
  - release-profile Cargo builds
  - `argument-comment-lint`
  - Linux remote-env tests

## Rule Of Thumb

- If a build/test/clippy check can be expressed in Bazel, prefer putting the PR-time version in `bazel.yml`.
- Keep `rust-ci.yml` fast enough that it usually does not dominate PR latency.
- Reserve `rust-ci-full.yml` for heavyweight Cargo-native coverage that Bazel does not replace yet.

### Public Bazel action cache

Set `CODEX_BAZEL_GCS_BUCKET` and `CODEX_BAZEL_GCS_WORKLOAD_IDENTITY_PROVIDER`
as GitHub Actions secrets in `openai/codex`. They identify the bucket and its
GitHub OIDC provider. The job exchanges its identity for temporary Google
credentials. Protected main pushes populate the cache. Protected main
dispatches and Rust release tags can read it. Pull requests build without
GCS credentials.

After a main push populates the cache and a separate runner reports a remote
cache hit, set the repository variable `CODEX_BAZEL_RELEASES` to `true` to
build the additional Bazel artifacts on Rust release tags. The release
workflow selects one build-system matrix for the build, signing, and
packaging jobs. Cargo artifacts remain the default.

Once public Bazel CI passes, require the `Bazel result` check in the main
branch ruleset. It reports the result of the full Bazel workflow.
