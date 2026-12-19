# Turnhop

**Switch chats in one terminal while work continues in the background.**

Turnhop is an independent terminal client based on [OpenAI Codex 0.178.0](https://github.com/openai/codex/releases/tag/rust-v0.178.0).
It runs as `turnhop` alongside your existing `codex` command.
OpenAI does not publish or support Turnhop.

[Download the Linux x64 preview](https://github.com/ArtificialHumanoid/Turnhop/releases/tag/v0.178.0-turnhop.0) &middot; [Read the guide](docs/turnhop.md)

## Try it in one terminal

1. Ask Turnhop to run your test suite.
2. While the tests run, type `/new` to start a separate chat about the code.
   If prompted, choose **Use current Git worktree**.
3. Type `/resume` and select the first chat to check progress or read the result.
   If you know its name or ID, use `/resume <id-or-name>` to go straight there.

Keep Turnhop open while work runs in the background. Chats in the same
worktree share files. Creating a new Git worktree requires an idle chat, so
while a reply runs `/new` offers only the current worktree.

## How Turnhop compares with Codex

| In the terminal                                            | Codex 0.178.0                                                                                                                                                                                 | Turnhop 0.178.0-turnhop.0                           |
| ---------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| Open the picker while a reply is pending or streaming      | Enter `/agents`, then [press `o`](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/tui/src/app/agents_overview_tests.rs#L3278-L3291).                                              | Enter `/resume` directly.                           |
| Switch by name or ID while a reply is pending or streaming | [`/resume` is blocked](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/tui/src/chatwidget/slash_dispatch.rs#L230-L251).                                                           | Enter `/resume <id-or-name>`.                       |
| Open the picker from a side conversation                   | [`/resume` is unavailable](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/tui/src/slash_command.rs#L210-L231). Enter `/agents`, then press `o`.                                  | Enter `/resume` from the side conversation.         |
| Start a chat after sending a prompt                        | `/new` works while the prompt is pending, then [becomes unavailable](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/tui/src/slash_command.rs#L270-L294) while the reply streams. | `/new` works in both cases in the current worktree. |

Turnhop's `/resume` addresses the request in
[Codex #34279](https://github.com/openai/codex/issues/34279) to switch chats
without canceling work. It keeps the existing picker.
[Codex #6500](https://github.com/openai/codex/issues/6500) describes the
broader goal of creating and switching chats in one terminal.

The [terminal tests](codex-rs/tui/tests/suite/concurrent_resume.rs) exercise
`/resume` and `/new` before and during a reply. They check that the result
appears in the original chat and that each chat keeps its own approval policy
and sandbox.

## Run the Linux x64 preview

Requires x86-64 Linux with glibc 2.39 or newer and OpenSSL 3. Tested on
Ubuntu 24.04. Download the [standalone archive](https://github.com/ArtificialHumanoid/Turnhop/releases/download/v0.178.0-turnhop.0/turnhop-0.178.0-turnhop.0-x86_64-unknown-linux-gnu.tar.gz)
and its [SHA-256 checksum](https://github.com/ArtificialHumanoid/Turnhop/releases/download/v0.178.0-turnhop.0/turnhop-0.178.0-turnhop.0-x86_64-unknown-linux-gnu.tar.gz.sha256)
into an empty directory. Run these commands there.

```sh
sha256sum --check turnhop-0.178.0-turnhop.0-x86_64-unknown-linux-gnu.tar.gz.sha256 &&
  tar -xzf turnhop-0.178.0-turnhop.0-x86_64-unknown-linux-gnu.tar.gz &&
  ./bin/turnhop --version
```

Run `./bin/turnhop` to start. Keep the extracted files together.

**Turnhop shares settings, credentials and chat history with Codex by default.**
To try it separately, set `CODEX_HOME` to an existing empty directory before
launch. The [Turnhop guide](docs/turnhop.md) covers the local npm package,
server selection, updates, rollback and removal.

## License and credits

This README was modified by the Turnhop project from OpenAI Codex 0.178.0.
See the [Apache 2.0 license](LICENSE), [upstream credits](NOTICE) and
[third-party notices](docs/turnhop.md#third-party-software). Each package
lists its third-party components and their licenses in
`THIRD-PARTY-NOTICES.txt`.
