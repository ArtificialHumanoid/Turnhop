// Builds small Turnhop-shaped releases and staged launcher packages for the
// launcher tests.
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import zlib from "node:zlib";

// The launcher sources that the builder copies into the npm package.
export const SOURCE_DIR = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);

// A new temporary directory that is removed when the test ends.
export function tempDir(t, prefix = "turnhop-launcher-test-") {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

function header(name, { type = "0", mode = 0o644, size = 0, linkname = "" }) {
  const block = Buffer.alloc(512);
  const put = (text, offset, length) =>
    block.write(text, offset, length, "utf8");
  const octal = (value, offset, length) =>
    put(value.toString(8).padStart(length - 1, "0") + "\0", offset, length);
  put(name, 0, 100);
  octal(mode, 100, 8);
  octal(0, 108, 8);
  octal(0, 116, 8);
  octal(size, 124, 12);
  octal(0, 136, 12);
  put(type, 156, 1);
  put(linkname, 157, 100);
  put("ustar\0", 257, 6);
  put("00", 263, 2);
  block.fill(0x20, 148, 156);
  let sum = 0;
  for (const byte of block) sum += byte;
  put(sum.toString(8).padStart(6, "0") + "\0 ", 148, 8);
  return block;
}

function pad(buffer) {
  return Buffer.concat([
    buffer,
    Buffer.alloc((512 - (buffer.length % 512)) % 512),
  ]);
}

function paxRecord(key, value) {
  const body = ` ${key}=${value}\n`;
  let length = body.length + 1;
  while (`${length}${body}`.length !== length) {
    length = `${length}${body}`.length;
  }
  return `${length}${body}`;
}

// A POSIX tar with pax headers, as archive.py writes it.
// entries: { name, data?, mode?, type?, linkname?, pax?, declaredSize? }
// declaredSize replaces the data's length in the header.
export function tarGz(entries) {
  const blocks = [];
  for (const entry of entries) {
    if (entry.pax) {
      const records = Buffer.from(
        Object.entries(entry.pax)
          .map(([key, value]) => paxRecord(key, value))
          .join(""),
      );
      blocks.push(
        header("PaxHeaders/x", { type: "x", size: records.length }),
        pad(records),
      );
    }
    const data = Buffer.from(entry.data ?? "");
    const size = entry.declaredSize ?? data.length;
    blocks.push(header(entry.name, { ...entry, size }), pad(data));
  }
  blocks.push(Buffer.alloc(1024));
  return zlib.gzipSync(Buffer.concat(blocks));
}

// Stands in for bin/turnhop. The launcher's start check runs `--version`;
// FAKE_VERSION_STDERR and FAKE_VERSION_STATUS make that check fail, and
// FAKE_VERSION_READY names a file that it creates before it waits 10 s.
export const FAKE_TURNHOP = `#!/bin/sh
case "$1" in
  --version)
    if [ -n "$FAKE_VERSION_READY" ]; then
      : > "$FAKE_VERSION_READY"
      i=0; while [ $i -lt 200 ]; do sleep 0.05; i=$((i + 1)); done
    fi
    if [ -n "$FAKE_VERSION_STDERR" ]; then echo "$FAKE_VERSION_STDERR" >&2; fi
    echo "turnhop-fake --version"
    exit "\${FAKE_VERSION_STATUS:-0}" ;;
  exit) exit "$2" ;;
  kill) kill -s "$2" $$; sleep 5; exit 99 ;;
  wait)
    trap 'echo "got $2" > "$3"; exit 0' "$2"
    echo ready
    i=0; while [ $i -lt 200 ]; do sleep 0.05; i=$((i + 1)); done; exit 98 ;;
  env) env | sort ;;
  *) echo "turnhop-fake $*" ;;
esac
`;

export function turnhopEntries({
  version = "0.178.0-turnhop.0",
  binaryMode = 0o755,
  extra = [],
} = {}) {
  const metadata = JSON.stringify({
    layoutVersion: 1,
    version,
    target: "x86_64-unknown-linux-gnu",
    variant: "turnhop",
    entrypoint: "bin/turnhop",
    execServer: "bin/codex-exec-server",
    resourcesDir: "codex-resources",
    pathDir: "codex-path",
  });
  return [
    { name: "bin", type: "5", mode: 0o755 },
    {
      name: "bin/turnhop",
      data: FAKE_TURNHOP,
      mode: binaryMode,
      pax: { mtime: "1797575522.25", path: "bin/turnhop" },
    },
    { name: "codex-package.json", data: metadata },
    { name: "README.md", data: "fake\n" },
    ...extra,
  ];
}

// Copies the launcher into dir as the builder lays it out in the npm package,
// with turnhop as the package.json field that names the release.
export function stagePackage(dir, turnhop) {
  fs.mkdirSync(path.join(dir, "bin"), { recursive: true });
  fs.mkdirSync(path.join(dir, "lib"), { recursive: true });
  for (const file of ["bin/turnhop.js", "lib/launcher.js"]) {
    fs.copyFileSync(path.join(SOURCE_DIR, file), path.join(dir, file));
  }
  fs.chmodSync(path.join(dir, "bin/turnhop.js"), 0o755);
  const manifest = {
    name: "turnhop",
    version: "0.0.0-test",
    type: "module",
    bin: { turnhop: "bin/turnhop.js" },
    turnhop,
  };
  fs.writeFileSync(
    path.join(dir, "package.json"),
    `${JSON.stringify(manifest, null, 2)}\n`,
  );
  return dir;
}

// A release archive with a staged launcher package that pins it. The pins
// follow the archive unless overridden.
export function makeRelease(
  t,
  entries,
  {
    sha256,
    size,
    unpackedSize,
    url = "https://example.invalid/turnhop.tar.gz",
    version = "0.178.0-turnhop.0",
  } = {},
) {
  const dir = tempDir(t);
  const archive = path.join(dir, "turnhop.tar.gz");
  const bytes = tarGz(entries);
  fs.writeFileSync(archive, bytes);
  const turnhop = {
    version,
    target: "x86_64-unknown-linux-gnu",
    minimumGlibc: "2.39",
    unpackedSize:
      unpackedSize ??
      entries
        .filter((entry) => (entry.type ?? "0") === "0")
        .reduce(
          (total, entry) => total + Buffer.byteLength(entry.data ?? ""),
          0,
        ),
    archive: {
      url,
      size: size ?? bytes.length,
      sha256: sha256 ?? createHash("sha256").update(bytes).digest("hex"),
    },
  };
  const pkg = stagePackage(path.join(dir, "pkg"), turnhop);
  return { dir, archive, bytes, pkg, cache: path.join(dir, "cache"), turnhop };
}

// Imports a staged copy of the launcher. The source directory has no
// package.json that marks its .js files as ES modules; the npm package does.
export async function importLauncher(t) {
  const dir = tempDir(t, "turnhop-launcher-module-");
  stagePackage(dir, {});
  return import(pathToFileURL(path.join(dir, "lib/launcher.js")).href);
}
