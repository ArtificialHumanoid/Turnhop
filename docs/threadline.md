# Threadline

Threadline is an independent terminal client based on OpenAI Codex. OpenAI
does not publish or support this distribution. See the packaged LICENSE and
NOTICE for the upstream license and credits.

## Linux x64 preview

Verify the archive against the supplied SHA-256 checksum. Extract each
version into its own empty directory. Run `./bin/threadline --version`
from there, then `./bin/threadline`. Keep the package together so the
client can find its helpers, metadata and resources. For a short command,
link only `bin/threadline` into a directory on your PATH as `threadline`.
Leave any existing `codex` executable and symlink in place.

Threadline uses the same local configuration, credentials and session
history as Codex in `CODEX_HOME` (normally `~/.codex`). Changes to shared
settings and chats are visible to both clients. To try it separately,
set `CODEX_HOME` to an existing empty directory for that launch. Threadline
can reuse a running local Codex server, including its provider settings.
If none is available it runs an embedded server. It leaves daemon startup
and restart to Codex. Use `--no-daemon` to force the embedded server or
`--remote` to select a server explicitly.

## Working across conversations

While a reply streams, enter `/resume` to open the picker or use
`/resume <id-or-name>`. Use `/new` to begin another conversation. In a Git
repository, select **Use current Git worktree**. Creating a separate
worktree requires an idle session. Return to the first chat with `/resume`
to see its result. Keep the client open while background turns run.

To archive another conversation, select it in `/resume` and press
`Ctrl+A`. From **Filter**, press `Tab` to focus **Status**, choose
**Archived** and press `Enter` on a conversation to restore and reopen it.
Use `/archive` for the current conversation.

## Updates, rollback and removal

`threadline update` prints manual instructions. It never runs the Codex
installer. Verify and extract the next archive beside the old one. After
active conversations finish, point the `threadline` link at the new
`bin/threadline` and check `threadline --version`. Point it back to the
previous version to roll back. To uninstall, remove only your Threadline
link and extracted Threadline directories. Keep `CODEX_HOME` intact.
