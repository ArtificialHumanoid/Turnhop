import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { EventEmitter } from "node:events";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { Readable } from "node:stream";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  FAKE_TURNHOP,
  importLauncher,
  makeRelease,
  tarGz,
  tempDir,
  turnhopEntries,
} from "./fixtures.mjs";

const NO_EXECVE = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "no-execve.mjs",
);
const [NODE_MAJOR, NODE_MINOR] = process.versions.node.split(".").map(Number);
// Node.js has process.execve from 22.15 and 23.11. Preloading no-execve.mjs
// hides it, both here and in the launchers these tests start.
const NATIVE_EXECVE =
  NODE_MAJOR > 23 ||
  (NODE_MAJOR === 23 && NODE_MINOR >= 11) ||
  (NODE_MAJOR === 22 && NODE_MINOR >= 15);
const MODES =
  typeof process.execve === "function" ? ["execve", "spawn"] : ["spawn"];
// From Node.js 26.1 a failed execve throws instead of aborting the process.
const EXECVE_THROWS = NODE_MAJOR > 26 || (NODE_MAJOR === 26 && NODE_MINOR >= 1);
const TIMEOUT = { timeout: 60_000 };
const FIXTURE_FILES = [
  ".turnhop-npm.json",
  "README.md",
  "bin",
  "bin/turnhop",
  "codex-package.json",
];

function launcherArgs(release, mode, args) {
  const preload =
    mode === "spawn" && NATIVE_EXECVE ? ["--import", NO_EXECVE] : [];
  return [...preload, path.join(release.pkg, "bin/turnhop.js"), ...args];
}

function launcherEnv(release, extra = {}) {
  return {
    PATH: process.env.PATH,
    HOME: release.dir,
    XDG_CACHE_HOME: release.cache,
    ...extra,
  };
}

function runLauncher(release, args, { mode = MODES[0], env = {} } = {}) {
  return spawnSync(process.execPath, launcherArgs(release, mode, args), {
    env: launcherEnv(release, env),
    encoding: "utf8",
    timeout: 60_000,
    // A launcher stuck in a system call never handles SIGTERM.
    killSignal: "SIGKILL",
  });
}

// detached makes the launcher lead its own process group, as a terminal's
// foreground job does.
function startLauncher(
  t,
  release,
  args,
  { mode = MODES[0], env = {}, detached = false } = {},
) {
  const child = spawn(process.execPath, launcherArgs(release, mode, args), {
    env: launcherEnv(release, env),
    stdio: ["ignore", "pipe", "pipe"],
    detached,
  });
  t.after(() => {
    if (child.exitCode === null && child.signalCode === null) {
      child.kill("SIGKILL");
    }
  });
  const output = { stdout: "", stderr: "" };
  child.stdout.on("data", (data) => (output.stdout += data));
  child.stderr.on("data", (data) => (output.stderr += data));
  const exit = new Promise((resolve) =>
    child.on("close", (code, signal) => resolve({ code, signal, ...output })),
  );
  return { child, output, exit };
}

function startProcess(t, command, args) {
  const child = spawn(command, args, { stdio: "ignore" });
  t.after(() => child.kill("SIGKILL"));
  return child;
}

async function waitFor(condition, timeoutMs = 20_000) {
  const deadline = Date.now() + timeoutMs;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error("timed out waiting");
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
}

function cacheRootOf(release) {
  return path.join(release.cache, "turnhop");
}

// Everything in the cache root, including abandoned temporary directories.
function installDirs(release) {
  const root = cacheRootOf(release);
  return fs.existsSync(root) ? fs.readdirSync(root).sort() : [];
}

function listTree(dir, prefix = "") {
  return fs
    .readdirSync(dir, { withFileTypes: true })
    .flatMap((entry) => {
      const name = `${prefix}${entry.name}`;
      return entry.isDirectory()
        ? [name, ...listTree(path.join(dir, entry.name), `${name}/`)]
        : [name];
    })
    .sort();
}

function makeFifo(file) {
  return spawnSync("mkfifo", [file]).status === 0;
}

test("installs from TURNHOP_ARCHIVE once, then runs from the cache", (t) => {
  const release = makeRelease(t, turnhopEntries());
  const first = runLauncher(release, ["hello", "a b"], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(first.status, 0, first.stderr);
  assert.equal(first.stdout, "turnhop-fake hello a b\n");
  assert.match(
    first.stderr,
    /^turnhop: installed Turnhop 0\.178\.0-turnhop\.0 in \S+\n$/,
  );

  const second = runLauncher(release, ["again"]);
  assert.equal(second.status, 0, second.stderr);
  assert.equal(second.stdout, "turnhop-fake again\n");
  // Cached runs print nothing, not even Node.js's warning about execve.
  assert.equal(second.stderr, "");

  const root = cacheRootOf(release);
  const dir = `0.178.0-turnhop.0-${release.turnhop.archive.sha256.slice(0, 12)}`;
  assert.deepEqual(installDirs(release), [dir]);
  assert.equal(fs.statSync(root).mode & 0o777, 0o700);
  assert.deepEqual(listTree(path.join(root, dir)), FIXTURE_FILES);
  const binary = path.join(root, dir, "bin/turnhop");
  assert.equal(fs.statSync(binary).mode & 0o777, 0o755);
  assert.equal(fs.readFileSync(binary, "utf8"), FAKE_TURNHOP);
  assert.equal(
    fs.statSync(path.join(root, dir, "README.md")).mode & 0o777,
    0o644,
  );
  const marker = JSON.parse(
    fs.readFileSync(path.join(root, dir, ".turnhop-npm.json"), "utf8"),
  );
  assert.deepEqual(marker, {
    archiveSha256: release.turnhop.archive.sha256,
    version: "0.178.0-turnhop.0",
    url: release.turnhop.archive.url,
  });
});

test("refuses an archive whose digest does not match and installs nothing", (t) => {
  const release = makeRelease(t, turnhopEntries(), { sha256: "0".repeat(64) });
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /^turnhop: \S+ has \d+ bytes with SHA-256 [0-9a-f]{64}; expected \d+ bytes with SHA-256 0{64}\. Nothing was installed\.\n$/,
  );
  assert.deepEqual(installDirs(release), []);
});

test("refuses an archive of the wrong size before reading it", (t) => {
  const release = makeRelease(t, turnhopEntries(), { size: 7 });
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /^turnhop: \S+ has \d+ bytes; expected 7 bytes with SHA-256 [0-9a-f]{64}\. Nothing was installed\.\n$/,
  );
  assert.deepEqual(installDirs(release), []);
});

test("reports a damaged archive by its digest, not by where extraction failed", (t) => {
  const release = makeRelease(t, turnhopEntries());
  const damaged = Buffer.from(release.bytes);
  damaged[Math.floor(damaged.length / 2)] ^= 0xff;
  fs.writeFileSync(release.archive, damaged);
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /has \d+ bytes with SHA-256 [0-9a-f]{64}; expected/,
  );
  assert.deepEqual(installDirs(release), []);
});

test("reports a TURNHOP_ARCHIVE that cannot be read", (t) => {
  const release = makeRelease(t, turnhopEntries());
  const missing = path.join(release.dir, "missing.tar.gz");
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: missing },
  });
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /^turnhop: could not read TURNHOP_ARCHIVE: ENOENT: no such file or directory/,
  );
});

for (const [label, entry, pattern] of [
  [
    "a parent path",
    { name: "../escape", data: "x" },
    /unsafe path "\.\.\/escape"/,
  ],
  ["an absolute path", { name: "/tmp/escape", data: "x" }, /unsafe path/],
  [
    "a nested parent path",
    { name: "bin/../../escape", data: "x" },
    /unsafe path/,
  ],
  [
    "a pax parent path",
    { name: "safe", data: "x", pax: { path: "../escape" } },
    /unsafe path "\.\.\/escape"/,
  ],
  [
    "a symbolic link",
    { name: "codex-path/rg", type: "2", linkname: "/etc/passwd" },
    /unsupported entry "codex-path\/rg"/,
  ],
  [
    "a hard link",
    { name: "codex-path/rg", type: "1", linkname: "README.md" },
    /unsupported entry/,
  ],
  ["a device", { name: "dev", type: "3" }, /unsupported entry/],
  ["a FIFO", { name: "fifo", type: "6" }, /unsupported entry/],
  [
    "a GNU long name",
    { name: "././@LongLink", type: "L", data: "long/name" },
    /unsupported entry/,
  ],
  [
    "a global pax header",
    { name: "pax_global_header", type: "g", data: "11 a=b\n" },
    /unsupported entry/,
  ],
  [
    "the launcher's marker",
    { name: ".turnhop-npm.json", data: "{}" },
    /unsupported entry "\.turnhop-npm\.json"/,
  ],
  [
    "a second copy of a file",
    { name: "README.md", data: "again\n" },
    /conflicting entry "README\.md"/,
  ],
  [
    "a file below a file",
    { name: "README.md/x", data: "x" },
    /conflicting entry "README\.md\/x"/,
  ],
]) {
  test(`rejects an archive containing ${label}`, (t) => {
    const release = makeRelease(t, turnhopEntries({ extra: [entry] }));
    const result = runLauncher(release, [], {
      env: { TURNHOP_ARCHIVE: release.archive },
    });
    assert.equal(result.status, 1, result.stdout);
    assert.match(
      result.stderr,
      /^turnhop: the archive contains an? (unsafe path|unsupported entry|conflicting entry) /,
    );
    assert.match(result.stderr, pattern);
    assert.deepEqual(installDirs(release), []);
    assert.equal(fs.existsSync(path.join(release.cache, "escape")), false);
  });
}

test("rejects an archive that unpacks to more than its pinned size", (t) => {
  const release = makeRelease(t, turnhopEntries(), { unpackedSize: 10 });
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /^turnhop: the archive unpacks to more than 10 bytes\n$/,
  );
  assert.deepEqual(installDirs(release), []);
});

test("refuses an oversized pax header before reading it", (t) => {
  // The header claims 100 MB but carries far less, so reading it would fail
  // as a truncated archive instead.
  const release = makeRelease(
    t,
    turnhopEntries({
      extra: [
        {
          name: "PaxHeaders/big",
          type: "x",
          declaredSize: 100_000_000,
          data: "x".repeat(70_000),
        },
      ],
    }),
  );
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.equal(
    result.stderr,
    "turnhop: the archive has an oversized pax header\n",
  );
  assert.deepEqual(installDirs(release), []);
});

test("refuses two pax headers in a row", (t) => {
  const release = makeRelease(
    t,
    turnhopEntries({
      extra: [
        // Both headers are valid on their own.
        {
          name: "PaxHeaders/second",
          type: "x",
          data: "11 a=bcdef\n",
          pax: { path: "first" },
        },
        { name: "docs.txt", data: "x" },
      ],
    }),
  );
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.equal(
    result.stderr,
    "turnhop: the archive has a malformed pax header\n",
  );
  assert.deepEqual(installDirs(release), []);
});

test("escapes control characters in archive names and reports unusable names as archive content", (t) => {
  // One path component longer than file systems allow, with a sequence that
  // would set the terminal's title.
  const name = `\x1b]0;title\x07${"A".repeat(300)}`;
  const release = makeRelease(
    t,
    turnhopEntries({
      extra: [{ name: "placeholder", data: "x", pax: { path: name } }],
    }),
  );
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  // The pinned archive was read to its end, so the digest matched and the
  // archive's content is reported, without the raw control characters.
  assert.match(
    result.stderr,
    /^turnhop: the archive contains an unusable path "\\u001b\]0;title\\u0007A{300}" \(ENAMETOOLONG\)\n$/,
  );
  assert.deepEqual(installDirs(release), []);
});

test("rejects an archive for another release", (t) => {
  const release = makeRelease(
    t,
    turnhopEntries({ version: "0.177.4-turnhop.0" }),
  );
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /the archive is not Turnhop 0\.178\.0-turnhop\.0 for x86_64-unknown-linux-gnu/,
  );
  assert.deepEqual(installDirs(release), []);
});

for (const [label, env, detail] of [
  [
    "a missing library",
    {
      FAKE_VERSION_STDERR:
        "bin/turnhop: error while loading shared libraries: libssl.so.3: cannot open shared object file: No such file or directory",
      FAKE_VERSION_STATUS: "127",
    },
    /: bin\/turnhop: error while loading shared libraries: libssl\.so\.3: cannot open shared object file: No such file or directory\. /,
  ],
  [
    "an older glibc",
    {
      FAKE_VERSION_STDERR:
        "bin/turnhop: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.39' not found (required by bin/turnhop)",
      FAKE_VERSION_STATUS: "1",
    },
    /version `GLIBC_2\.39' not found/,
  ],
  ["exit status 127", { FAKE_VERSION_STATUS: "127" }, /: exit status 127\. /],
]) {
  test(`does not install a client that fails to start: ${label}`, (t) => {
    const release = makeRelease(t, turnhopEntries());
    const result = runLauncher(release, ["hello"], {
      env: { TURNHOP_ARCHIVE: release.archive, ...env },
    });
    assert.equal(result.status, 1);
    assert.equal(result.stdout, "");
    assert.match(
      result.stderr,
      /^turnhop: Turnhop 0\.178\.0-turnhop\.0 cannot run on this system: .+\. It needs glibc 2\.39 or newer and OpenSSL 3 \(libssl\.so\.3\)\. Nothing was installed\.\n$/,
    );
    assert.match(result.stderr, detail);
    assert.deepEqual(installDirs(release), []);
  });
}

test("does not install a client that cannot be started", (t) => {
  const release = makeRelease(t, turnhopEntries({ binaryMode: 0o644 }));
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /cannot run on this system: could not start bin\/turnhop \(EACCES\)\. It needs glibc 2\.39 .* mounted noexec, set XDG_CACHE_HOME to a directory on another file system\. Nothing was installed\.\n$/,
  );
  assert.deepEqual(installDirs(release), []);
});

test("installs a client whose version check fails for another reason", (t) => {
  const release = makeRelease(t, turnhopEntries());
  const result = runLauncher(release, ["hello"], {
    env: {
      TURNHOP_ARCHIVE: release.archive,
      FAKE_VERSION_STDERR: "warning: something unrelated",
      FAKE_VERSION_STATUS: "3",
    },
  });
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.stdout, "turnhop-fake hello\n");
  assert.equal(installDirs(release).length, 1);
});

test("reports a damaged cache instead of running it", (t) => {
  const release = makeRelease(t, turnhopEntries());
  assert.equal(
    runLauncher(release, [], { env: { TURNHOP_ARCHIVE: release.archive } })
      .status,
    0,
  );
  const [dir] = installDirs(release);
  fs.rmSync(path.join(cacheRootOf(release), dir, "bin/turnhop"));
  const result = runLauncher(release, []);
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /is incomplete or changed\. Remove that directory and run turnhop again\./,
  );
});

test("refuses a cache directory that others can write", (t) => {
  const release = makeRelease(t, turnhopEntries());
  fs.mkdirSync(cacheRootOf(release), { recursive: true });
  fs.chmodSync(cacheRootOf(release), 0o777);
  const result = runLauncher(release, [], {
    env: { TURNHOP_ARCHIVE: release.archive },
  });
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /must be a directory owned by you and writable only by you/,
  );
});

test("refuses a cached installation that others can write", (t) => {
  const release = makeRelease(t, turnhopEntries());
  assert.equal(
    runLauncher(release, [], { env: { TURNHOP_ARCHIVE: release.archive } })
      .status,
    0,
  );
  const [dir] = installDirs(release);
  fs.chmodSync(path.join(cacheRootOf(release), dir), 0o777);
  const result = runLauncher(release, []);
  assert.equal(result.status, 1);
  assert.match(
    result.stderr,
    /must be a directory owned by you and writable only by you/,
  );
});

// Each replaces the marker and returns false if it cannot.
for (const [label, replace] of [
  [
    "a FIFO",
    (marker) => {
      fs.rmSync(marker);
      return makeFifo(marker);
    },
  ],
  [
    "a symbolic link",
    (marker) => {
      fs.renameSync(marker, `${marker}.moved`);
      fs.symlinkSync(`${marker}.moved`, marker);
      return true;
    },
  ],
]) {
  test(
    `reports a cached marker that is ${label} without reading it`,
    TIMEOUT,
    (t) => {
      const release = makeRelease(t, turnhopEntries());
      assert.equal(
        runLauncher(release, [], { env: { TURNHOP_ARCHIVE: release.archive } })
          .status,
        0,
      );
      const [dir] = installDirs(release);
      const marker = path.join(cacheRootOf(release), dir, ".turnhop-npm.json");
      if (!replace(marker)) return t.skip("mkfifo is unavailable");
      const result = runLauncher(release, []);
      assert.equal(result.status, 1, result.stdout);
      assert.match(
        result.stderr,
        /is incomplete or changed\. Remove that directory and run turnhop again\./,
      );
    },
  );
}

test(
  "checks the cache's permissions before it reads the marker",
  TIMEOUT,
  (t) => {
    const release = makeRelease(t, turnhopEntries());
    assert.equal(
      runLauncher(release, [], { env: { TURNHOP_ARCHIVE: release.archive } })
        .status,
      0,
    );
    const [dir] = installDirs(release);
    const marker = path.join(cacheRootOf(release), dir, ".turnhop-npm.json");
    fs.rmSync(marker);
    if (!makeFifo(marker)) return t.skip("mkfifo is unavailable");
    fs.chmodSync(cacheRootOf(release), 0o777);
    const result = runLauncher(release, []);
    assert.equal(result.status, 1, result.stdout);
    assert.match(
      result.stderr,
      /must be a directory owned by you and writable only by you/,
    );
  },
);

test("concurrent first runs share one installation", TIMEOUT, async (t) => {
  const release = makeRelease(t, turnhopEntries());
  const runs = Array.from(
    { length: 6 },
    (_, index) =>
      startLauncher(t, release, [`run${index}`], {
        env: { TURNHOP_ARCHIVE: release.archive },
      }).exit,
  );
  for (const [index, { code, stdout, stderr }] of (
    await Promise.all(runs)
  ).entries()) {
    assert.equal(code, 0, stderr);
    assert.equal(stdout, `turnhop-fake run${index}\n`);
  }
  assert.equal(installDirs(release).length, 1);
});

test("reads TURNHOP_ARCHIVE once, so it can be a pipe", TIMEOUT, async (t) => {
  const release = makeRelease(t, turnhopEntries());
  const fifo = path.join(release.dir, "archive.fifo");
  if (!makeFifo(fifo)) return t.skip("mkfifo is unavailable");
  startProcess(t, "sh", [
    "-c",
    'exec cat "$1" > "$2"',
    "sh",
    release.archive,
    fifo,
  ]);
  const { code, stdout, stderr } = await startLauncher(t, release, ["hello"], {
    env: { TURNHOP_ARCHIVE: fifo },
  }).exit;
  assert.equal(code, 0, stderr);
  assert.equal(stdout, "turnhop-fake hello\n");
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  test(
    `${signal} during installation removes the partial installation`,
    TIMEOUT,
    async (t) => {
      const release = makeRelease(t, turnhopEntries());
      const fifo = path.join(release.dir, "archive.fifo");
      if (!makeFifo(fifo)) return t.skip("mkfifo is unavailable");
      // Send half of the archive, then keep the pipe open.
      startProcess(t, "sh", [
        "-c",
        'exec 3>"$2"; head -c "$3" "$1" >&3; exec sleep 60',
        "sh",
        release.archive,
        fifo,
        String(Math.floor(release.bytes.length / 2)),
      ]);
      const run = startLauncher(t, release, ["hello"], {
        env: { TURNHOP_ARCHIVE: fifo },
      });
      const root = cacheRootOf(release);
      await waitFor(() =>
        installDirs(release).some(
          (name) =>
            name.startsWith(".tmp-") &&
            fs.existsSync(path.join(root, name, "package/bin")),
        ),
      );
      run.child.kill(signal);
      const result = await run.exit;
      assert.equal(result.signal, signal, result.stderr);
      assert.deepEqual(installDirs(release), []);
    },
  );
}

for (const [label, signal, group] of [
  ["SIGTERM sent to the launcher", "SIGTERM", false],
  ["Ctrl-C, SIGINT to the process group,", "SIGINT", true],
]) {
  test(
    `${label} during the start check installs and runs nothing`,
    TIMEOUT,
    async (t) => {
      const release = makeRelease(t, turnhopEntries());
      const ready = path.join(release.dir, "version.ready");
      const run = startLauncher(t, release, ["hello"], {
        env: { TURNHOP_ARCHIVE: release.archive, FAKE_VERSION_READY: ready },
        detached: group,
      });
      await waitFor(() => fs.existsSync(ready));
      if (group) {
        process.kill(-run.child.pid, signal);
      } else {
        run.child.kill(signal);
      }
      const result = await run.exit;
      assert.equal(result.signal, signal, result.stderr);
      assert.equal(result.stdout, "");
      assert.deepEqual(installDirs(release), []);
    },
  );
}

for (const mode of MODES) {
  test(`${mode}: removes Codex package-manager variables`, (t) => {
    const release = makeRelease(t, turnhopEntries());
    const result = runLauncher(release, ["env"], {
      mode,
      env: {
        TURNHOP_ARCHIVE: release.archive,
        CODEX_MANAGED_BY_NPM: "1",
        CODEX_MANAGED_BY_PNPM: "1",
        CODEX_MANAGED_PACKAGE_ROOT: "/elsewhere",
        OSC7577_TOKEN: "pane-secret",
        KEEP_ME: "yes",
      },
    });
    assert.equal(result.status, 0, result.stderr);
    assert.doesNotMatch(result.stdout, /CODEX_MANAGED_/);
    assert.match(result.stdout, /^KEEP_ME=yes$/m);
    // As in Codex's launcher, only execve hands pane credentials to the binary.
    if (mode === "execve") {
      assert.match(result.stdout, /^OSC7577_TOKEN=pane-secret$/m);
    } else {
      assert.doesNotMatch(result.stdout, /OSC7577_TOKEN/);
    }
  });

  test(`${mode}: mirrors exit codes and fatal signals`, (t) => {
    const release = makeRelease(t, turnhopEntries());
    const env = { TURNHOP_ARCHIVE: release.archive };
    assert.equal(runLauncher(release, ["exit", "7"], { mode, env }).status, 7);
    const killed = runLauncher(release, ["kill", "TERM"], { mode, env });
    assert.equal(
      killed.signal,
      "SIGTERM",
      `status ${killed.status}: ${killed.stderr}`,
    );
    // Node.js would start its inspector on SIGUSR1, so the launcher exits with
    // the status a shell reports instead of raising the signal again.
    const usr1 = runLauncher(release, ["kill", "USR1"], { mode, env });
    if (mode === "execve") {
      assert.equal(usr1.signal, "SIGUSR1", usr1.stderr);
    } else {
      assert.equal(usr1.status, 138, `signal ${usr1.signal}: ${usr1.stderr}`);
    }
  });

  for (const signal of ["SIGTERM", "SIGHUP", "SIGINT"]) {
    test(
      `${mode}: delivers ${signal} sent to the launcher`,
      TIMEOUT,
      async (t) => {
        const release = makeRelease(t, turnhopEntries());
        const out = path.join(release.dir, "signal.txt");
        const name = signal.slice(3);
        const run = startLauncher(t, release, ["wait", name, out], {
          mode,
          env: { TURNHOP_ARCHIVE: release.archive },
        });
        await waitFor(() => run.output.stdout.includes("ready"));
        run.child.kill(signal);
        const { code, stderr } = await run.exit;
        assert.equal(code, 0, stderr);
        assert.equal(fs.readFileSync(out, "utf8"), `got ${name}\n`);
      },
    );
  }
}

test(
  "execve: reports a cached client that cannot be executed",
  {
    skip: !MODES.includes("execve")
      ? "this Node.js has no process.execve"
      : !EXECVE_THROWS && "a failed execve aborts Node.js before 26.1",
  },
  (t) => {
    const release = makeRelease(t, turnhopEntries());
    assert.equal(
      runLauncher(release, [], { env: { TURNHOP_ARCHIVE: release.archive } })
        .status,
      0,
    );
    const [dir] = installDirs(release);
    // Keeps the execute bit, so the access check passes and execve fails.
    fs.writeFileSync(
      path.join(cacheRootOf(release), dir, "bin/turnhop"),
      "not an executable\n",
    );
    const result = runLauncher(release, ["hello"], { mode: "execve" });
    assert.equal(result.status, 1);
    assert.match(
      result.stderr,
      /^turnhop: could not start \S+\/bin\/turnhop: ENOEXEC.*\. Remove \S+ and run turnhop again\.\n$/,
    );
  },
);

test("syncs extracted files and directories before the rename, and the cache root after it", async (t) => {
  const launcher = await importLauncher(t);
  const release = makeRelease(t, turnhopEntries());
  const root = cacheRootOf(release);
  const installDir = path.join(root, launcher.installName(release.turnhop));
  const events = [];
  const real = {
    fsyncSync: fs.fsyncSync,
    openSync: fs.openSync,
    renameSync: fs.renameSync,
  };
  const restore = () => Object.assign(fs, real);
  t.after(restore);
  fs.fsyncSync = (fd) => {
    events.push(["fsync", fs.readlinkSync(`/proc/self/fd/${fd}`)]);
    return real.fsyncSync(fd);
  };
  fs.openSync = (file, flags, mode) => {
    if (/[wa]/.test(String(flags))) events.push(["create", String(file)]);
    return real.openSync(file, flags, mode);
  };
  fs.renameSync = (from, to) => {
    events.push(["rename", from, to]);
    return real.renameSync(from, to);
  };
  await launcher.install(root, installDir, release.turnhop, {
    archive: release.archive,
    env: launcherEnv(release),
    log: () => {},
  });
  restore();

  const realRoot = fs.realpathSync(root);
  const renameAt = events.findIndex(([kind]) => kind === "rename");
  const [, staging, target] = events[renameAt];
  assert.equal(target, installDir);
  const inStaging = (file) => path.relative(staging, file) || ".";
  // Only archive members and the marker are written: no copy of the archive.
  const created = events
    .filter(([kind]) => kind === "create")
    .map(([, file]) => inStaging(file))
    .sort();
  assert.deepEqual(created, [
    ".turnhop-npm.json",
    "README.md",
    "bin/turnhop",
    "codex-package.json",
  ]);
  const stagingInRoot = path.join(realRoot, path.relative(root, staging));
  const synced = events
    .slice(0, renameAt)
    .filter(([kind]) => kind === "fsync")
    .map(([, file]) => path.relative(stagingInRoot, file) || ".");
  for (const entry of [...created, ".", "bin"]) {
    assert.ok(synced.includes(entry), `${entry} was not synced`);
  }
  const syncedAfter = events
    .slice(renameAt + 1)
    .filter(([kind]) => kind === "fsync")
    .map(([, file]) => file);
  assert.deepEqual(syncedAfter, [realRoot]);
  assert.deepEqual(listTree(installDir), FIXTURE_FILES);
});

test("writeAll finishes short writes and stops when a write makes no progress", async (t) => {
  const launcher = await importLauncher(t);
  const written = [];
  launcher.writeAll(
    7,
    Buffer.from("abcdefghij"),
    (fd, buffer, offset, length) => {
      assert.equal(fd, 7);
      const count = Math.min(3, length);
      written.push(buffer.subarray(offset, offset + count).toString());
      return count;
    },
  );
  assert.deepEqual(written, ["abc", "def", "ghi", "j"]);
  assert.throws(
    () => launcher.writeAll(7, Buffer.from("x"), () => 0),
    /write made no progress/,
  );
});

test("checkPlatform explains unsupported systems", async (t) => {
  const { checkPlatform } = await importLauncher(t);
  const release = { version: "0.178.0-turnhop.0", minimumGlibc: "2.39" };
  const reject = (system, pattern) =>
    assert.throws(() => checkPlatform(release, system), pattern);
  reject(
    { platform: "darwin", arch: "arm64" },
    /supports only x86-64 Linux with glibc 2\.39 or newer\. This system is darwin arm64\./,
  );
  reject(
    { platform: "linux", arch: "arm64", glibc: "2.39" },
    /This system is linux arm64/,
  );
  reject(
    { platform: "linux", arch: "x64" },
    /musl-based systems such as Alpine are not supported/,
  );
  reject(
    { platform: "linux", arch: "x64", glibc: "2.35" },
    /This system has glibc 2\.35\./,
  );
  for (const glibc of ["2.39", "2.41", "3.0"]) {
    checkPlatform(release, { platform: "linux", arch: "x64", glibc });
  }
});

test("cacheRoot follows the XDG base directory rules", async (t) => {
  const { cacheRoot } = await importLauncher(t);
  assert.equal(cacheRoot({ XDG_CACHE_HOME: "/x/cache" }), "/x/cache/turnhop");
  const fallback = path.join(os.homedir(), ".cache/turnhop");
  assert.equal(cacheRoot({ XDG_CACHE_HOME: "relative" }), fallback);
  assert.equal(cacheRoot({ XDG_CACHE_HOME: "" }), fallback);
  assert.equal(cacheRoot({}), fallback);
});

test("supportsProxyEnv matches the Node.js releases with the agent option", async (t) => {
  const { supportsProxyEnv } = await importLauncher(t);
  for (const [version, expected] of [
    ["18.19.1", false],
    ["20.19.5", false],
    ["22.20.0", false],
    ["22.21.0", true],
    ["23.11.1", false],
    ["24.4.1", false],
    ["24.5.0", true],
    ["v24.24.0", true],
    ["25.0.0", true],
    ["26.15.1", true],
  ]) {
    assert.equal(supportsProxyEnv(version), expected, version);
  }
});

// A stand-in for https.get that serves canned responses. routes maps URLs to
// responses, or is a function of the URL and the request count.
function fakeRequest(routes, seen = []) {
  return (url, _options, callback) => {
    const href = String(url);
    seen.push(href);
    const req = new EventEmitter();
    req.setTimeout = () => req;
    req.destroy = (error) => req.emit("error", error);
    const route =
      typeof routes === "function" ? routes(href, seen.length) : routes[href];
    setImmediate(() => {
      if (!route) return req.emit("error", new Error(`no route for ${href}`));
      if (route.error) return req.emit("error", route.error);
      let res = route.stream;
      if (!res) {
        const body = route.body ?? Buffer.alloc(0);
        const third = Math.ceil(body.length / 3);
        res = Readable.from(
          [0, 1, 2]
            .map((part) => body.subarray(part * third, (part + 1) * third))
            .filter((part) => part.length > 0),
        );
      }
      res.statusCode = route.status ?? 200;
      res.headers = route.headers ?? {};
      callback(res);
    });
    return req;
  };
}

test(
  "fetchInto follows redirects and extracts while it checks the size and digest",
  TIMEOUT,
  async (t) => {
    const launcher = await importLauncher(t);
    const release = makeRelease(t, turnhopEntries());
    const body = release.bytes;
    const dir = tempDir(t);
    const start = "https://github.example/releases/download/v1/a.tar.gz";
    const moved = "https://github.example/elsewhere";
    const signed = "https://assets.example/signed?token=1";
    const routes = {
      [start]: { status: 302, headers: { location: "/elsewhere" } },
      [moved]: { status: 307, headers: { location: signed } },
      [signed]: { headers: { "content-length": String(body.length) }, body },
    };
    const seen = [];
    const staging = fs.mkdtempSync(path.join(dir, "staging-"));
    await launcher.fetchInto(start, staging, release.turnhop, {
      request: fakeRequest(routes, seen),
    });
    assert.deepEqual(seen, [start, moved, signed]);
    assert.deepEqual(listTree(staging), FIXTURE_FILES.slice(1));
    assert.equal(
      fs.readFileSync(path.join(staging, "bin/turnhop"), "utf8"),
      FAKE_TURNHOP,
    );

    const attempt = (override, options = {}) =>
      launcher.fetchInto(
        start,
        fs.mkdtempSync(path.join(dir, "staging-")),
        release.turnhop,
        { request: fakeRequest({ ...routes, ...override }), ...options },
      );
    const notRetried = (pattern) => (error) =>
      error instanceof launcher.LauncherError && pattern.test(error.message);
    const retried = (pattern) => (error) =>
      !(error instanceof launcher.LauncherError) && pattern.test(error.message);
    const damaged = Buffer.from(body);
    damaged[Math.floor(damaged.length / 2)] ^= 0xff;
    const stalled = new Readable({ read() {} });
    stalled.push(body.subarray(0, 50));
    const reset = new Readable({
      read() {
        this.destroy(
          Object.assign(new Error("socket hang up"), { code: "ECONNRESET" }),
        );
      },
    });

    await assert.rejects(
      attempt({
        [start]: {
          status: 302,
          headers: { location: "http://plain.example/a" },
        },
      }),
      notRetried(/refusing a redirect to http: from github\.example/),
    );
    await assert.rejects(
      attempt({ [start]: { status: 302, headers: { location: start } } }),
      notRetried(/too many redirects/),
    );
    await assert.rejects(
      attempt({ [start]: { status: 404 } }),
      notRetried(/^HTTP 404 from github\.example$/),
    );
    await assert.rejects(
      attempt({ [start]: { status: 503 } }),
      retried(/^HTTP 503 from github\.example$/),
    );
    await assert.rejects(
      attempt({ [signed]: { headers: { "content-length": "999" }, body } }),
      notRetried(/offered 999 bytes/),
    );
    await assert.rejects(
      attempt({ [signed]: { body: Buffer.concat([body, body]) } }),
      notRetried(new RegExp(`^the download exceeded ${body.length} bytes$`)),
    );
    await assert.rejects(
      attempt({ [signed]: { body: body.subarray(0, body.length - 9) } }),
      retried(/^received \d+ bytes with SHA-256 [0-9a-f]{64}; expected/),
    );
    // TLS rules out corruption in transit, so other bytes of the right size
    // mean a replaced file.
    await assert.rejects(
      attempt({ [signed]: { body: damaged } }),
      notRetried(/^received \d+ bytes with SHA-256 [0-9a-f]{64}; expected/),
    );
    await assert.rejects(
      attempt({ [signed]: { stream: stalled } }, { idleTimeoutMs: 100 }),
      retried(/^no data for 0\.1 s$/),
    );
    await assert.rejects(
      attempt({ [signed]: { stream: reset } }),
      retried(/^socket hang up$/),
    );
  },
);

test("fetchInto does not retry the pinned archive when it cannot be extracted", async (t) => {
  const launcher = await importLauncher(t);
  const release = makeRelease(
    t,
    turnhopEntries({
      extra: [{ name: "codex-path/rg", type: "2", linkname: "/etc/passwd" }],
    }),
  );
  const url = release.turnhop.archive.url;
  await assert.rejects(
    launcher.fetchInto(url, tempDir(t), release.turnhop, {
      request: fakeRequest({ [url]: { body: release.bytes } }),
    }),
    (error) =>
      error instanceof launcher.LauncherError &&
      /^the archive contains an unsupported entry "codex-path\/rg"$/.test(
        error.message,
      ),
  );
});

test("unpack refuses more entries than its limit and still reads to the end", async (t) => {
  const launcher = await importLauncher(t);
  const release = makeRelease(t, turnhopEntries());
  const result = await launcher.unpack(
    Readable.from([release.bytes]),
    tempDir(t),
    release.turnhop,
    { maxEntries: 3 },
  );
  assert.ok(result.failure instanceof launcher.LauncherError);
  assert.equal(result.failure.message, "the archive has more than 3 entries");
  assert.equal(result.digest, release.turnhop.archive.sha256);
});

test(
  "unpack hashes what follows the end of the archive without decompressing it",
  TIMEOUT,
  async (t) => {
    const launcher = await importLauncher(t);
    const release = makeRelease(t, turnhopEntries());
    const staging = tempDir(t);
    // Not gzip data: decompressing it would fail the extraction.
    const trailing = Buffer.from(
      "trailing bytes that are not gzip\n".repeat(64),
    );
    async function* source() {
      yield release.bytes;
      // Hold the trailing bytes back until the extraction has finished.
      await waitFor(() => fs.existsSync(path.join(staging, "README.md")));
      await new Promise((resolve) => setTimeout(resolve, 200));
      yield trailing;
    }
    const bytes = Buffer.concat([release.bytes, trailing]);
    const result = await launcher.unpack(Readable.from(source()), staging, {
      ...release.turnhop,
      archive: { ...release.turnhop.archive, size: bytes.length },
    });
    assert.equal(result.failure, null);
    assert.equal(result.size, bytes.length);
    assert.equal(
      result.digest,
      createHash("sha256").update(bytes).digest("hex"),
    );
    assert.deepEqual(listTree(staging), FIXTURE_FILES.slice(1));
  },
);

test("download does not retry a complete download of other bytes", async (t) => {
  const launcher = await importLauncher(t);
  const release = makeRelease(t, turnhopEntries());
  const replaced = Buffer.from(release.bytes);
  replaced[Math.floor(replaced.length / 2)] ^= 0xff;
  const seen = [];
  const staging = tempDir(t);
  await assert.rejects(
    launcher.download(release.turnhop, staging, {
      env: {},
      request: fakeRequest(() => ({ body: replaced }), seen),
      log: () => {},
      sleep: async () => {},
    }),
    (error) =>
      error instanceof launcher.LauncherError &&
      /^could not download Turnhop: received \d+ bytes with SHA-256 [0-9a-f]{64}; expected/.test(
        error.message,
      ),
  );
  assert.equal(seen.length, 1);
  assert.deepEqual(listTree(staging), []);
});

test("download retries from an empty staging directory", async (t) => {
  const launcher = await importLauncher(t);
  const release = makeRelease(t, turnhopEntries());
  // A smaller archive with a file that the pinned one does not have.
  const other = tarGz([{ name: "leftover", data: "from the first attempt\n" }]);
  assert.ok(other.length < release.bytes.length);
  const responses = [other, release.bytes];
  const logs = [];
  const sleeps = [];
  const staging = tempDir(t);
  await launcher.download(release.turnhop, staging, {
    env: {},
    request: fakeRequest(() => ({ body: responses.shift() })),
    log: (message) => logs.push(message),
    sleep: async (ms) => sleeps.push(ms),
  });
  assert.deepEqual(listTree(staging), FIXTURE_FILES.slice(1));
  assert.deepEqual(sleeps, [1000]);
  assert.equal(logs.length, 2);
  assert.match(
    logs[0],
    /^downloading Turnhop 0\.178\.0-turnhop\.0 \(0 MB\) from https:\/\/example\.invalid\/turnhop\.tar\.gz$/,
  );
  assert.match(
    logs[1],
    /^download failed \(received \d+ bytes with SHA-256 [0-9a-f]{64}; expected \d+ bytes with [0-9a-f]{64}\); retrying$/,
  );
});

function refusingRequest(counter) {
  const refused = Object.assign(
    new Error("connect ECONNREFUSED 192.0.2.1:443"),
    { code: "ECONNREFUSED" },
  );
  return fakeRequest(() => {
    counter.requests += 1;
    return { error: refused };
  });
}

for (const name of ["HTTPS_PROXY", "https_proxy"]) {
  test(`download tries once when ${name} is set and Node.js cannot use it`, async (t) => {
    const launcher = await importLauncher(t);
    const release = makeRelease(t, turnhopEntries());
    const counter = { requests: 0 };
    const logs = [];
    const sleeps = [];
    await assert.rejects(
      launcher.download(release.turnhop, tempDir(t), {
        env: { [name]: "http://proxy.example:3128" },
        nodeVersion: "22.20.0",
        request: refusingRequest(counter),
        log: (message) => logs.push(message),
        sleep: async (ms) => sleeps.push(ms),
      }),
      (error) =>
        error instanceof launcher.LauncherError &&
        error.message ===
          "could not download Turnhop: connect ECONNREFUSED 192.0.2.1:443. This Node.js version ignores HTTPS_PROXY. Use Node.js 22.21, 24.5 or newer, or download the archive yourself and set TURNHOP_ARCHIVE to its path.",
    );
    assert.equal(counter.requests, 1);
    assert.deepEqual(sleeps, []);
    assert.equal(logs.length, 2);
    assert.equal(
      logs[0],
      "HTTPS_PROXY is set, but Node.js 22.20.0 ignores it; proxies need Node.js 22.21, 24.5 or newer, or TURNHOP_ARCHIVE. Trying a direct connection once.",
    );
    assert.match(logs[1], /^downloading Turnhop /);
  });
}

for (const [label, env, nodeVersion] of [
  ["a usable proxy", { HTTPS_PROXY: "http://proxy.example:3128" }, "24.5.0"],
  ["no proxy", {}, "18.19.1"],
]) {
  test(`download retries network failures with ${label}`, async (t) => {
    const launcher = await importLauncher(t);
    const release = makeRelease(t, turnhopEntries());
    const counter = { requests: 0 };
    const logs = [];
    const sleeps = [];
    await assert.rejects(
      launcher.download(release.turnhop, tempDir(t), {
        env,
        nodeVersion,
        request: refusingRequest(counter),
        log: (message) => logs.push(message),
        sleep: async (ms) => sleeps.push(ms),
      }),
      (error) =>
        error instanceof launcher.LauncherError &&
        error.message ===
          "could not download Turnhop: connect ECONNREFUSED 192.0.2.1:443. To install without network access, download the archive yourself and set TURNHOP_ARCHIVE to its path.",
    );
    assert.equal(counter.requests, 3);
    assert.deepEqual(sleeps, [1000, 4000]);
    assert.equal(logs.filter((line) => /retrying$/.test(line)).length, 2);
    assert.ok(!logs.some((line) => line.includes("HTTPS_PROXY")));
  });
}

test("download does not retry a missing release", async (t) => {
  const launcher = await importLauncher(t);
  const release = makeRelease(t, turnhopEntries());
  const seen = [];
  await assert.rejects(
    launcher.download(release.turnhop, tempDir(t), {
      env: {},
      request: fakeRequest(() => ({ status: 404 }), seen),
      log: () => {},
      sleep: async () => {},
    }),
    (error) =>
      error instanceof launcher.LauncherError &&
      /^could not download Turnhop: HTTP 404 from example\.invalid\./.test(
        error.message,
      ),
  );
  assert.equal(seen.length, 1);
});

test(
  "the launcher tries a direct download once when this Node.js ignores HTTPS_PROXY",
  {
    skip:
      NODE_MAJOR >= 25 ||
      (NODE_MAJOR === 24 && NODE_MINOR >= 5) ||
      (NODE_MAJOR === 22 && NODE_MINOR >= 21)
        ? "this Node.js uses HTTPS_PROXY"
        : false,
  },
  (t) => {
    // Port 9 (discard) refuses connections, so nothing leaves this machine.
    const release = makeRelease(t, turnhopEntries(), {
      url: "https://127.0.0.1:9/turnhop.tar.gz",
    });
    const result = runLauncher(release, ["hello"], {
      env: { HTTPS_PROXY: "http://127.0.0.1:9" },
    });
    assert.equal(result.status, 1);
    const lines = result.stderr.trimEnd().split("\n");
    assert.equal(lines.length, 3, result.stderr);
    assert.match(
      lines[0],
      /^turnhop: HTTPS_PROXY is set, but Node\.js \S+ ignores it;/,
    );
    assert.match(lines[1], /^turnhop: downloading Turnhop /);
    assert.match(
      lines[2],
      /^turnhop: could not download Turnhop: .*ECONNREFUSED.*\. This Node\.js version ignores HTTPS_PROXY\./,
    );
    assert.deepEqual(installDirs(release), []);
  },
);
