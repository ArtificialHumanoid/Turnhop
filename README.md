# Turnhop

**Switch chats in one terminal while work continues in the background.**

Turnhop is an independent terminal client based on [OpenAI Codex 0.179.0-alpha.3](https://github.com/openai/codex/releases/tag/rust-v0.179.0-alpha.3).
It runs as `turnhop` alongside your existing `codex` command.
OpenAI does not publish or support Turnhop.

**Opt-in alpha.** This build previews upstream changes to [how Codex
keeps background chats active](https://github.com/openai/codex/pull/66789).
For the stable Codex base, use the [regular Turnhop preview](https://github.com/ArtificialHumanoid/Turnhop/releases/tag/v0.177.4-turnhop.0).

[Download the Linux x64 alpha](https://github.com/ArtificialHumanoid/Turnhop/releases/tag/v0.179.0-alpha.3.turnhop.0) · [Read the guide](docs/turnhop.md)

## Try it in one terminal

1. Ask Turnhop to run your test suite.
2. While the tests run, type `/new` to start a separate chat about the code.
   If prompted, choose **Use current Git worktree**.
3. Type `/resume` and select the first chat to check progress or read the result.
   If you know its name or ID, use `/resume <id-or-name>` to go straight there.

Keep Turnhop open while work runs in the background. Chats in the same
worktree share files. Creating a new Git worktree requires an idle chat.

## How Turnhop compares with Codex

| In the terminal | Codex 0.179.0-alpha.3 | Turnhop 0.179.0-alpha.3.turnhop.0 |
| --- | --- | --- |
| Open the picker while a reply is pending or streaming | Enter `/agents`, then [press `o`](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.3/codex-rs/tui/src/app/agents_overview_tests.rs#L3535-L3548). | Enter `/resume` directly. |
| Switch by name or ID while a reply is pending or streaming | [`/resume` is blocked](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.3/codex-rs/tui/src/chatwidget/slash_dispatch.rs#L232-L252). | Enter `/resume <id-or-name>`. |
| Open the picker from a side conversation | [`/resume` is unavailable](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.3/codex-rs/tui/src/slash_command.rs#L211-L232). | Enter `/resume` from the side conversation. |
| Start a chat after sending a prompt | `/new` works while the prompt is pending, then [becomes unavailable](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.3/codex-rs/tui/src/slash_command.rs#L271-L294) while the reply streams. | `/new` works in both cases in the current worktree. |

Turnhop’s `/resume` addresses the request in
[Codex #34279](https://github.com/openai/codex/issues/34279) to switch chats
without canceling work. It keeps the existing picker.
[Codex #6500](https://github.com/openai/codex/issues/6500) describes the
broader goal of creating and switching chats in one terminal.

The [terminal tests](codex-rs/tui/tests/suite/concurrent_resume.rs) exercise
`/resume` and `/new` before and during a reply, then check that the result
appears in the original chat.

## Run the Linux x64 alpha

Tested on Ubuntu 24.04 x86-64 with glibc 2.39 and OpenSSL 3.
Download the [standalone archive](https://github.com/ArtificialHumanoid/Turnhop/releases/download/v0.179.0-alpha.3.turnhop.0/turnhop-0.179.0-alpha.3.turnhop.0-x86_64-unknown-linux-gnu.tar.gz)
and its [SHA-256 checksum](https://github.com/ArtificialHumanoid/Turnhop/releases/download/v0.179.0-alpha.3.turnhop.0/turnhop-0.179.0-alpha.3.turnhop.0-x86_64-unknown-linux-gnu.tar.gz.sha256)
into an empty directory. Run these commands there.

```sh
sha256sum --check turnhop-0.179.0-alpha.3.turnhop.0-x86_64-unknown-linux-gnu.tar.gz.sha256 &&
  tar -xzf turnhop-0.179.0-alpha.3.turnhop.0-x86_64-unknown-linux-gnu.tar.gz &&
  ./bin/turnhop --version
```

**Turnhop shares settings, credentials and chat history with Codex by default.**
Keep the extracted files together. To try this alpha with a separate history
and embedded server, run the following from the extracted directory.

```sh
mkdir -p -m 700 "$HOME/.turnhop-alpha" &&
  CODEX_HOME="$HOME/.turnhop-alpha" ./bin/turnhop --no-daemon
```

Run `./bin/turnhop` to use your usual Codex home instead.
The [Turnhop guide](docs/turnhop.md) covers the local npm package,
server selection, updates, rollback and removal.

## License and credits

This README was modified by the Turnhop project from OpenAI Codex 0.179.0-alpha.3.
See the [Apache 2.0 license](LICENSE), [upstream credits](NOTICE) and
[third-party notices](docs/turnhop.md#third-party-software).
