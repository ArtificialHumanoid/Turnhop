# Turnhop

Turnhop is an independent terminal client based on OpenAI Codex. OpenAI
does not publish or support this distribution. See the packaged LICENSE and
NOTICE for the upstream license and credits.

## Linux x64 preview

This preview requires x86-64 Linux with glibc 2.39 or newer and OpenSSL 3.
It is tested on Ubuntu 24.04. Choose one of the two installation methods below. Keep any existing
`codex` command in place and check for an unrelated `turnhop` on your PATH
before creating a link.

### Standalone archive

Verify the archive against the supplied SHA-256 checksum. Extract each
version into its own empty directory. Run `./bin/turnhop --version`
from there, then `./bin/turnhop`. Keep the package together so the
client can find its helpers, metadata and resources. For a short command,
link only `bin/turnhop` into a directory on your PATH as `turnhop`.

### Local npm package

Verify the supplied `.tgz` checksum. Install the local file in a separate
prefix, replacing the example filename with the one you downloaded.

```sh
npm install --global --prefix "$HOME/.local/turnhop" --offline --ignore-scripts ./turnhop-0.178.0-turnhop.0.tgz
"$HOME/.local/turnhop/bin/turnhop" --version
```

This package includes the native client and helpers. It requires no
install scripts or additional downloads.

## Configuration and session history

Turnhop uses the same local configuration, credentials and session
history as Codex in `CODEX_HOME` (normally `~/.codex`). Changes to shared
settings and chats are visible to both clients. To try it separately,
set `CODEX_HOME` to an existing empty directory for that launch, for
example `mkdir -p -m 700 "$HOME/.turnhop-trial" && CODEX_HOME="$HOME/.turnhop-trial" turnhop`.

Turnhop can reuse a running local Codex server, including its provider
settings. If none is available it runs an embedded server. Turnhop never
starts, stops, restarts or updates the shared background server. Its
`/daemon` menu shows the server and leaves those actions to Codex, and
`turnhop app-server daemon` and `turnhop remote-control` refuse them with
the matching `codex` command. Use `--no-daemon` to force the embedded
server or `--remote` to select a server explicitly.

## Working across conversations

While a reply streams, enter `/resume` to open the picker or use
`/resume <id-or-name>`. `/resume` also works in a side conversation. Use
`/new` to begin another conversation. In a Git repository, select
**Use current Git worktree**. Creating a separate worktree requires an idle
chat, so `/new` offers only the current worktree while a reply runs.
Return to the first chat with `/resume` to see its result. Keep the client
open while background turns run.

To archive another conversation, select it in `/resume` and press
`Ctrl+A`. From **Filter**, press `Tab` to focus **Status**, choose
**Archived** and press `Enter` on a conversation to restore and reopen it.
Use `/archive` for the current conversation.

## Updates, rollback and removal

`turnhop update` prints manual instructions. It never runs the Codex
installer, and `turnhop doctor` reports updates as manual. Wait for active
conversations to finish before switching versions.

- For an archive, verify and extract the next version beside the old one.
  Point your `turnhop` link at the new `bin/turnhop`. Switch back to roll
  back. To uninstall, remove only your Turnhop link and extracted directories.
- For npm, repeat the install command with the new or previous tarball.
  To remove that installation, run
  `npm uninstall --global --prefix "$HOME/.local/turnhop" turnhop`.

Check the version after each switch. Keep `CODEX_HOME` intact.

## Third-party software

Both Linux packages include the Ratatui 0.30.2 and Rusty V8 152.2.0 MIT
licenses in `licenses/ratatui` and `licenses/rusty_v8`. The V8 license and
accompanying notices are in `licenses/v8`.

The bundled Bubblewrap helper uses the GNU Library General Public License
version 2 or later. See `source/vendor/bubblewrap/COPYING` for the terms.
The package includes Bubblewrap's C sources and the Codex Rust wrapper
from [Codex 0.178.0](https://github.com/openai/codex/tree/rust-v0.178.0/codex-rs)
with a standalone Cargo workspace. Copy `source` into a writable directory.
On Linux with Rust (edition 2024), a C compiler, pkg-config and the libcap
development files installed, run `cargo build --release -p codex-bwrap`
there. Cargo may download dependencies. The result is `target/release/bwrap`.
The client and executor check the bundled helper's SHA-256 digest. To use
a rebuilt helper, rebuild both consumers with its digest.
