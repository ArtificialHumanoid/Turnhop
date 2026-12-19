# Turnhop

Turnhop is an independent terminal client based on OpenAI Codex. OpenAI
does not publish or support this distribution. While a reply streams, use
`/resume` to switch to another chat or `/new` to start one. The
[Turnhop guide](https://github.com/ArtificialHumanoid/Turnhop/blob/Dev/docs/turnhop.md)
covers its features, configuration and server selection.

This package, version $package_version, runs Turnhop $release_version.

## Requirements

- x86-64 Linux with glibc $minimum_glibc or newer and OpenSSL 3
  (`libssl.so.3`). Turnhop is tested on Ubuntu 24.04.
- Node.js 18 or newer.
- About $unpacked_mb MB of free disk space for the first run.

## Install

```sh
npm install --global turnhop
turnhop --version
```

The first `turnhop` command downloads and installs the client, as
described below. Keep any existing `codex` command in place.

**Turnhop shares settings, credentials and chat history with Codex.** Both
use `CODEX_HOME` (normally `~/.codex`). To try Turnhop separately, set
`CODEX_HOME` to an existing empty directory before launch.

## What the first run does

This package contains only a small Node.js launcher, with no dependencies,
no install scripts and no native code. The first time you run `turnhop`,
the launcher:

1. downloads the Turnhop $release_version release archive ($archive_mb MB)
   from <$archive_url> and extracts it into a temporary directory as it
   arrives, accepting only regular files and directories;
2. checks the archive's size and SHA-256 against the values in this
   package's `package.json` (SHA-256 `$archive_sha256`);
3. runs the extracted `bin/turnhop --version` to check that the client can
   run on this system; and
4. moves the files to `~/.cache/turnhop/$install_name` (under
   `$$XDG_CACHE_HOME/turnhop` if you set `XDG_CACHE_HOME`) and starts
   Turnhop with your arguments.

If any step fails, nothing is installed and the next run starts again.
Later runs start the installed client directly, without network access.

## Installing without the download

If the launcher cannot download from GitHub itself, fetch the archive another
way, for example on another machine or through your proxy. Check it against
the SHA-256 pinned in this package and run `turnhop` once with
`TURNHOP_ARCHIVE` set to the archive's path:

```sh
curl -fLO $archive_url
echo "$archive_sha256  $archive_name" | sha256sum --check
TURNHOP_ARCHIVE="$$PWD/$archive_name" turnhop --version
```

The launcher checks and installs the archive as it would a download. Once
Turnhop is installed, the launcher ignores `TURNHOP_ARCHIVE`. The archive
takes another $archive_mb MB until you delete it.

## Proxies

The launcher honors `HTTPS_PROXY` and `NO_PROXY` on Node.js 22.21, 24.5
and newer. Older Node.js versions ignore proxy settings: the launcher says
so, tries a direct connection once and fails if that does not work. Use a
newer Node.js or `TURNHOP_ARCHIVE` instead.

The launcher takes proxy settings only from the environment; it does not
use npm's `proxy`, `https-proxy`, `cafile` or `strict-ssl` settings. If your
proxy re-signs TLS connections, also set `NODE_EXTRA_CA_CERTS` to the path
of its CA certificate.

## Updates and rollback

Every Turnhop version is a SemVer prerelease, so name the version you want
when you update or roll back: the `latest` tag or an exact version.

```sh
npm install --global turnhop@latest
npm install --global turnhop@$package_version
```

Each package version runs one Turnhop release, the version that
`turnhop --version` reports. The `.npm.N` suffix counts launcher changes
for the same release: package $package_version runs Turnhop
$release_version. `turnhop update` and `turnhop doctor` report updates as
manual; use the commands above. Wait for active conversations to finish
before switching versions.

Each release has its own directory under `~/.cache/turnhop`, so switching
back to a release that ran before needs no download. The launcher never
deletes old releases. Remove their directories when you no longer need
them.

## Removal

```sh
npm uninstall --global turnhop
rm -rf "$${XDG_CACHE_HOME:-$$HOME/.cache}/turnhop"
```

Keep `CODEX_HOME` intact; Codex uses it too.

## License

The launcher, like Turnhop and Codex, is licensed under the Apache License
2.0; see `LICENSE` and `NOTICE`. The release archive contains its own
license files and `THIRD-PARTY-NOTICES.txt`, which lists the third-party
software in the client.
