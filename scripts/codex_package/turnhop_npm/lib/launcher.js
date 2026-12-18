// Modified by the Turnhop project from OpenAI Codex.
// Runs the Turnhop release that package.json names. On first use it streams
// that release archive into a per-user cache, hashing every byte while it
// extracts, and moves the result into place only if the size and SHA-256
// match and the client starts. The npm package contains no native code and no
// install scripts. run() adapts the end of Codex's codex-cli/bin/codex.js.

import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import https from "node:https";
import os from "node:os";
import path from "node:path";
import tty from "node:tty";
import { fileURLToPath } from "node:url";
import zlib from "node:zlib";

const MARKER = ".turnhop-npm.json";
const MAX_MARKER_SIZE = 65_536;
const USER_AGENT = "turnhop-npm-launcher";
const MAX_REDIRECTS = 5;
const IDLE_TIMEOUT_MS = 30_000;
const ATTEMPTS = 3;
const SMOKE_TIMEOUT_MS = 60_000;
const CHUNK_SIZE = 1 << 20;
// Extraction runs before the digest is known, so these bound the work that a
// replaced archive can cause. Release archives have a few dozen entries, each
// with one pax header of about 100 bytes.
const MAX_ENTRIES = 10_000;
const MAX_PAX_SIZE = 65_536;
// Set by package-manager shims for Codex. They would misreport this install
// and leak into the shells Turnhop starts, so they are not passed on.
const MANAGED_ENV = [
  "CODEX_MANAGED_BY_NPM",
  "CODEX_MANAGED_BY_BUN",
  "CODEX_MANAGED_BY_PNPM",
  "CODEX_MANAGED_BY_VITE_PLUS",
  "CODEX_MANAGED_PACKAGE_ROOT",
];
// Pane credentials are handed off only with execve, as in Codex's launcher.
const PANE_CREDENTIALS = ["OSC7577_TOKEN", "PROGRAM_RESUME_TOKEN"];
const SIGNALS = ["SIGINT", "SIGTERM", "SIGHUP"];
// Node.js starts its inspector on SIGUSR1 and ignores SIGPIPE and SIGXFSZ, so
// raising these again would not end the launcher the way they ended the client.
const NODE_SIGNALS = new Set(["SIGUSR1", "SIGPIPE", "SIGXFSZ"]);
// What the dynamic loader prints when a library or a symbol version is missing.
const LOADER_ERROR = /error while loading shared libraries|version `GLIBC_/;
// What creating a path that an earlier archive entry already took fails with.
const CONFLICTS = new Set(["EEXIST", "EISDIR", "ENOTDIR"]);
// What creating a path fails with when the name does not suit this file
// system. Like conflicts, these come from the archive, not from the disk.
const UNUSABLE_NAMES = new Set(["ENAMETOOLONG", "ELOOP", "EINVAL", "EILSEQ"]);
const REDIRECTS = new Set([301, 302, 303, 307, 308]);
// What a signal should affect: a partial installation, the start check or a
// running client.
const active = { work: null, check: null, child: null };

export class LauncherError extends Error {}

function say(message) {
  fs.writeSync(2, `turnhop: ${message}\n`);
}

export async function main(argv, packageRoot = defaultPackageRoot()) {
  trapSignals();
  let binary;
  try {
    const release = readRelease(packageRoot);
    const root = cacheRoot(process.env);
    const installDir = path.join(root, installName(release));
    binary = installedBinary(installDir, release);
    if (!binary) {
      checkPlatform(release, currentSystem());
      binary = await install(root, installDir, release);
    }
  } catch (error) {
    say(
      error instanceof LauncherError
        ? error.message
        : String(error?.stack ?? error),
    );
    process.exit(1);
  }
  await run(binary, argv);
}

// Signal handlers are installed before any work starts, so a signal that
// arrives before the child exists is not lost or fatal to the wrong process.
function trapSignals() {
  for (const signal of SIGNALS) {
    process.on(signal, () => {
      if (active.child) {
        try {
          active.child.kill(signal);
        } catch {
          // The child may already have exited.
        }
        return;
      }
      stop(signal);
    });
  }
}

// Ends the launcher as signal would have, after stopping the start check and
// removing a partial installation.
function stop(signal) {
  try {
    active.check?.kill("SIGKILL");
  } catch {
    // The check may already have exited.
  }
  if (active.work) {
    fs.rmSync(active.work, { recursive: true, force: true });
  }
  process.removeAllListeners(signal);
  process.kill(process.pid, signal);
  process.exit(128 + os.constants.signals[signal]);
}

// Runs the event loop until it has polled once more, so that the handler of a
// signal that arrived during synchronous work runs before the next step.
function settle() {
  return new Promise((resolve) => setImmediate(() => setImmediate(resolve)));
}

// JSON quoting escapes the C0 controls; DEL and the C1 controls are escaped
// too, so that names from an archive cannot drive the terminal.
function printable(text) {
  return text.replace(
    /[\u0000-\u001f\u007f-\u009f]/g,
    (character) =>
      `\\u${character.charCodeAt(0).toString(16).padStart(4, "0")}`,
  );
}

function quote(name) {
  return printable(JSON.stringify(name));
}

function defaultPackageRoot() {
  return fs.realpathSync(
    path.join(path.dirname(fileURLToPath(import.meta.url)), ".."),
  );
}

function matches(value, pattern) {
  return typeof value === "string" && pattern.test(value);
}

function positiveInteger(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function readRelease(packageRoot) {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(packageRoot, "package.json"), "utf8"),
  );
  const release = manifest.turnhop;
  const archive = release?.archive;
  if (
    !matches(release?.version, /^[0-9A-Za-z][0-9A-Za-z.+-]*$/) ||
    typeof release.target !== "string" ||
    !matches(release.minimumGlibc, /^[0-9]+\.[0-9]+$/) ||
    !positiveInteger(release.unpackedSize) ||
    !positiveInteger(archive?.size) ||
    !matches(archive.sha256, /^[0-9a-f]{64}$/) ||
    !matches(archive.url, /^https:\/\//)
  ) {
    throw new LauncherError(
      "package.json does not name a verifiable Turnhop release",
    );
  }
  return release;
}

// Each release has its own directory, so versions can sit side by side.
export function installName(release) {
  return `${release.version}-${release.archive.sha256.slice(0, 12)}`;
}

export function cacheRoot(env) {
  // XDG: ignore an empty or relative XDG_CACHE_HOME.
  const xdg = env.XDG_CACHE_HOME;
  const base =
    xdg && path.isAbsolute(xdg) ? xdg : path.join(os.homedir(), ".cache");
  return path.join(base, "turnhop");
}

function ensurePrivateRoot(root) {
  fs.mkdirSync(root, { recursive: true, mode: 0o700 });
  checkPrivate(root);
}

// Only the current user may be able to replace what the launcher runs.
function checkPrivate(dir) {
  const stat = fs.lstatSync(dir);
  if (
    !stat.isDirectory() ||
    stat.uid !== process.getuid() ||
    (stat.mode & 0o022) !== 0
  ) {
    throw new LauncherError(
      `${dir} must be a directory owned by you and writable only by you. Fix its permissions or set XDG_CACHE_HOME.`,
    );
  }
}

function exists(file) {
  try {
    fs.lstatSync(file);
    return true;
  } catch (error) {
    if (error.code === "ENOENT") return false;
    throw error;
  }
}

// The directory is checked before anything in it is read. It appears in one
// rename with its marker already inside, so an existing directory is complete
// unless something changed it afterwards.
function installedBinary(installDir, release) {
  const root = path.dirname(installDir);
  if (!exists(root)) return null;
  checkPrivate(root);
  if (!exists(installDir)) return null;
  checkPrivate(installDir);
  const marker = readMarker(path.join(installDir, MARKER));
  const binary = path.join(installDir, "bin", "turnhop");
  let stat;
  try {
    stat = fs.lstatSync(binary);
  } catch {
    stat = null;
  }
  if (
    marker?.archiveSha256 !== release.archive.sha256 ||
    !stat?.isFile() ||
    !(stat.mode & 0o100)
  ) {
    throw new LauncherError(
      `The cached Turnhop in ${installDir} is incomplete or changed. Remove that directory and run turnhop again.`,
    );
  }
  return binary;
}

// Returns the parsed marker, or null unless it is a small regular file. The
// flags keep a symbolic link from being followed and a FIFO from blocking.
function readMarker(file) {
  let fd;
  try {
    fd = fs.openSync(
      file,
      fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK,
    );
  } catch {
    return null;
  }
  try {
    const stat = fs.fstatSync(fd);
    if (!stat.isFile() || stat.size > MAX_MARKER_SIZE) return null;
    return JSON.parse(fs.readFileSync(fd, "utf8"));
  } catch {
    return null;
  } finally {
    fs.closeSync(fd);
  }
}

export function glibcVersion() {
  if (process.report && "excludeNetwork" in process.report) {
    process.report.excludeNetwork = true;
  }
  return process.report?.getReport?.().header?.glibcVersionRuntime;
}

function currentSystem() {
  const system = { platform: process.platform, arch: process.arch };
  if (system.platform === "linux") system.glibc = glibcVersion();
  return system;
}

export function checkPlatform(release, { platform, arch, glibc }) {
  const supported = `Turnhop ${release.version} supports only x86-64 Linux with glibc ${release.minimumGlibc} or newer.`;
  if (platform !== "linux" || arch !== "x64") {
    throw new LauncherError(`${supported} This system is ${platform} ${arch}.`);
  }
  if (!glibc) {
    throw new LauncherError(
      `${supported} This system does not use glibc (musl-based systems such as Alpine are not supported).`,
    );
  }
  const [major, minor] = glibc.split(".").map(Number);
  const [wantMajor, wantMinor] = release.minimumGlibc.split(".").map(Number);
  if (major < wantMajor || (major === wantMajor && minor < wantMinor)) {
    throw new LauncherError(`${supported} This system has glibc ${glibc}.`);
  }
}

// Installs the release into installDir, from TURNHOP_ARCHIVE or a download.
// The options exist for tests; see download() for the rest.
export async function install(root, installDir, release, options = {}) {
  const {
    archive = process.env.TURNHOP_ARCHIVE,
    env = process.env,
    log = say,
    ...downloadOptions
  } = options;
  ensurePrivateRoot(root);
  removeAbandoned(root);
  checkFreeSpace(root, release);
  const work = fs.mkdtempSync(path.join(root, ".tmp-"));
  active.work = work;
  try {
    const staging = path.join(work, "package");
    fs.mkdirSync(staging, { mode: 0o755 });
    if (archive) {
      await unpackFile(path.resolve(archive), staging, release);
    } else {
      await download(release, staging, { ...downloadOptions, env, log });
    }
    checkLayout(staging, release);
    await smokeTest(
      staging,
      release,
      withoutCredentials(cleanEnvironment(env)),
    );
    // Let a signal that arrived as the check ended stop the installation.
    await settle();
    commit(staging, installDir, release);
    const binary = installedBinary(installDir, release);
    log(`installed Turnhop ${release.version} in ${installDir}`);
    return binary;
  } finally {
    fs.rmSync(work, { recursive: true, force: true });
    active.work = null;
  }
}

function removeAbandoned(root) {
  const dayAgo = Date.now() - 24 * 60 * 60 * 1000;
  for (const name of fs.readdirSync(root)) {
    if (!name.startsWith(".tmp-")) continue;
    const entry = path.join(root, name);
    try {
      if (fs.lstatSync(entry).mtimeMs < dayAgo) {
        fs.rmSync(entry, { recursive: true, force: true });
      }
    } catch {
      // Another launcher may be removing it.
    }
  }
}

// The archive is extracted as it streams in, so only the extracted files take
// space.
function checkFreeSpace(root, release) {
  if (typeof fs.statfsSync !== "function") return;
  const needed = release.unpackedSize;
  const stat = fs.statfsSync(root);
  const available = Number(stat.bavail) * Number(stat.bsize);
  if (available < needed) {
    throw new LauncherError(
      `Turnhop's first run needs ${mb(needed)} free in ${root}; ${mb(available)} is available.`,
    );
  }
}

function mb(bytes) {
  return `${Math.round(bytes / 1e6)} MB`;
}

async function unpackFile(file, staging, release) {
  const expected = release.archive;
  const refuse = (actual) =>
    new LauncherError(
      `${file} has ${actual}; expected ${expected.size} bytes with SHA-256 ${expected.sha256}. Nothing was installed.`,
    );
  let result;
  try {
    const stat = fs.statSync(file);
    if (stat.isFile() && stat.size !== expected.size) {
      throw refuse(`${stat.size} bytes`);
    }
    // Read once: the bytes that are hashed are the bytes that are extracted.
    const input = fs.createReadStream(file, { highWaterMark: CHUNK_SIZE });
    result = await unpack(input, staging, release);
  } catch (error) {
    if (error instanceof LauncherError) throw error;
    throw new LauncherError(`could not read TURNHOP_ARCHIVE: ${error.message}`);
  }
  if (isSystemError(result.failure)) throw extractionError(result.failure);
  if (result.oversize) throw refuse(`more than ${expected.size} bytes`);
  if (result.size !== expected.size || result.digest !== expected.sha256) {
    throw refuse(`${result.size} bytes with SHA-256 ${result.digest}`);
  }
  if (result.failure) throw extractionError(result.failure);
}

export function supportsProxyEnv(version) {
  const [major, minor] = version.replace(/^v/, "").split(".").map(Number);
  return (
    major >= 25 || (major === 24 && minor >= 5) || (major === 22 && minor >= 21)
  );
}

// Downloads the archive into staging, retrying transient failures from an
// empty directory. request, allowHttp, nodeVersion, sleep and idleTimeoutMs
// exist for tests; the launcher always uses HTTPS.
export async function download(release, staging, options = {}) {
  const {
    env = process.env,
    log = say,
    nodeVersion = process.versions.node,
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
    ...fetchOptions
  } = options;
  const expected = release.archive;
  // Node.js versions without the agent's proxyEnv option connect directly.
  const proxyIgnored =
    Boolean(env.HTTPS_PROXY || env.https_proxy) &&
    !supportsProxyEnv(nodeVersion);
  const attempts = proxyIgnored ? 1 : ATTEMPTS;
  if (proxyIgnored) {
    log(
      `HTTPS_PROXY is set, but Node.js ${nodeVersion} ignores it; proxies need Node.js 22.21, 24.5 or newer, or TURNHOP_ARCHIVE. Trying a direct connection once.`,
    );
  }
  log(
    `downloading Turnhop ${release.version} (${mb(expected.size)}) from ${expected.url}`,
  );
  const agent = new https.Agent({ keepAlive: false, proxyEnv: env });
  for (let attempt = 1; ; attempt++) {
    try {
      await fetchInto(expected.url, staging, release, {
        agent,
        ...fetchOptions,
      });
      return;
    } catch (error) {
      fs.rmSync(staging, { recursive: true, force: true });
      fs.mkdirSync(staging, { mode: 0o755 });
      if (error instanceof LauncherError || attempt >= attempts) {
        throw new LauncherError(
          `could not download Turnhop: ${error.message}.${downloadHint(proxyIgnored)}`,
        );
      }
      log(`download failed (${error.message}); retrying`);
      await sleep(1000 * attempt * attempt);
    }
  }
}

function downloadHint(proxyIgnored) {
  return proxyIgnored
    ? " This Node.js version ignores HTTPS_PROXY. Use Node.js 22.21, 24.5 or newer, or download the archive yourself and set TURNHOP_ARCHIVE to its path."
    : " To install without network access, download the archive yourself and set TURNHOP_ARCHIVE to its path.";
}

// Streams url into staging. Plain Errors are worth retrying; LauncherErrors
// are not.
export async function fetchInto(url, staging, release, options = {}) {
  const {
    agent,
    request = https.get,
    allowHttp = false,
    idleTimeoutMs = IDLE_TIMEOUT_MS,
  } = options;
  const expected = release.archive;
  const response = await openDownload(url, expected, {
    agent,
    request,
    allowHttp,
  });
  const progress = progressReporter(expected.size);
  const result = await unpack(response, staging, release, {
    progress,
    idleTimeoutMs,
  });
  progress(result.size, true);
  if (isSystemError(result.failure)) throw extractionError(result.failure);
  if (result.oversize) {
    throw new LauncherError(`the download exceeded ${expected.size} bytes`);
  }
  if (result.size !== expected.size || result.digest !== expected.sha256) {
    const message = `received ${result.size} bytes with SHA-256 ${result.digest}; expected ${expected.size} bytes with ${expected.sha256}`;
    // A short transfer is usually transient and worth retrying. TLS rules out
    // corruption in transit, so a complete transfer of other bytes means that
    // the server has another file, and a retry would fetch it again.
    throw result.size === expected.size
      ? new LauncherError(message)
      : new Error(message);
  }
  // The bytes are the pinned archive, so retrying cannot help.
  if (result.failure) throw extractionError(result.failure);
}

function get(url, agent, request) {
  return new Promise((resolve, reject) => {
    const req = request(
      url,
      { agent, headers: { "user-agent": USER_AGENT } },
      (res) => resolve({ req, res }),
    );
    // Covers connecting and waiting for the response headers.
    req.setTimeout(IDLE_TIMEOUT_MS, () =>
      req.destroy(new Error(`no response for ${IDLE_TIMEOUT_MS / 1000} s`)),
    );
    req.on("error", reject);
  });
}

async function openDownload(url, expected, { agent, request, allowHttp }) {
  let current = url;
  for (let redirects = 0; ; redirects++) {
    const { req, res } = await get(current, agent, request);
    if (REDIRECTS.has(res.statusCode)) {
      res.resume();
      if (!res.headers.location) {
        throw new Error(
          `redirect without a location from ${new URL(current).host}`,
        );
      }
      const next = new URL(res.headers.location, current);
      if (next.protocol !== "https:" && !allowHttp) {
        throw new LauncherError(
          `refusing a redirect to ${next.protocol} from ${new URL(current).host}`,
        );
      }
      if (redirects >= MAX_REDIRECTS) {
        throw new LauncherError(`too many redirects from ${url}`);
      }
      current = next.href;
      continue;
    }
    if (res.statusCode !== 200) {
      res.resume();
      const message = `HTTP ${res.statusCode} from ${new URL(current).host}`;
      throw res.statusCode >= 500
        ? new Error(message)
        : new LauncherError(message);
    }
    const offered = res.headers["content-length"];
    if (offered !== undefined && Number(offered) !== expected.size) {
      res.resume();
      throw new LauncherError(
        `the server offered ${offered} bytes; expected ${expected.size}`,
      );
    }
    // Writing and syncing large files can block for a while. The body watch
    // in unpack() counts that as activity, so the socket timer stops here.
    req.setTimeout(0);
    return res;
  }
}

function progressReporter(total) {
  if (!tty.isatty(2)) return () => {};
  let last = 0;
  return (size, done = false) => {
    const now = Date.now();
    if (!done && now - last < 250) return;
    last = now;
    fs.writeSync(
      2,
      `\rturnhop: ${Math.floor((size * 100) / total)}% of ${mb(total)}${done ? "\n" : ""}`,
    );
  };
}

// Extracts the gzip-compressed tar that source yields into staging while
// hashing and counting every byte read from source. Reading stops early only
// when source exceeds the expected size or the file system fails. An archive
// that cannot be extracted is still read to its end so that its digest shows
// whether the bytes were the pinned archive; so is whatever follows the end of
// the archive, which is hashed but not decompressed. Errors reading source
// are thrown; extraction errors are returned as failure. maxEntries exists for
// tests.
export async function unpack(source, staging, release, options = {}) {
  const {
    progress = () => {},
    idleTimeoutMs = 0,
    maxEntries = MAX_ENTRIES,
  } = options;
  const expected = release.archive;
  const hash = createHash("sha256");
  let size = 0;
  let oversize = false;
  let failure = null;
  let lastActivity = Date.now();
  const touch = () => {
    lastActivity = Date.now();
  };
  const gunzip = zlib.createGunzip({ chunkSize: CHUNK_SIZE });
  gunzip.on("error", (error) => {
    failure ??= error;
  });
  const reader = pullReader(gunzip);
  // Either way gunzip stops, and later chunks are only hashed.
  const extraction = extractEntries(reader, staging, {
    unpackedSize: release.unpackedSize,
    maxEntries,
    touch,
  })
    .catch((error) => {
      failure ??= error;
    })
    .finally(() => gunzip.destroy());
  // A stalled connection fails the attempt. Disk work refreshes the clock, so
  // a slow fsync is not mistaken for a stall.
  const watchdog =
    idleTimeoutMs > 0
      ? setInterval(
          () => {
            if (Date.now() - lastActivity > idleTimeoutMs) {
              source.destroy(
                new Error(`no data for ${idleTimeoutMs / 1000} s`),
              );
            }
          },
          Math.min(1000, idleTimeoutMs),
        )
      : null;
  let ended = false;
  try {
    for await (const chunk of source) {
      touch();
      size += chunk.length;
      if (size > expected.size) {
        oversize = true;
        break;
      }
      hash.update(chunk);
      progress(size);
      if (failure === null) {
        await feed(gunzip, chunk);
        touch();
      } else if (isSystemError(failure)) {
        break;
      }
    }
    if (!oversize && failure === null && !gunzip.destroyed) {
      gunzip.end();
      ended = true;
    }
  } finally {
    clearInterval(watchdog);
    if (!ended) gunzip.destroy();
    await extraction;
  }
  return { size, digest: hash.digest("hex"), oversize, failure };
}

function feed(stream, chunk) {
  if (stream.destroyed || stream.write(chunk)) return undefined;
  return new Promise((resolve) => {
    const done = () => {
      stream.off("drain", done);
      stream.off("close", done);
      resolve();
    };
    stream.on("drain", done);
    stream.on("close", done);
  });
}

function isSystemError(error) {
  return typeof error?.syscall === "string";
}

function extractionError(error) {
  if (error instanceof LauncherError) return error;
  if (isSystemError(error)) {
    return new LauncherError(
      `could not extract the archive: ${printable(error.message)}`,
    );
  }
  return new LauncherError(`the archive is damaged: ${error.message}`);
}

// Only regular files, directories and pax extended headers are accepted;
// links, devices and paths that leave the directory are refused.
async function extractEntries(
  read,
  destination,
  { unpackedSize, maxEntries, touch },
) {
  let pax = null;
  let unpacked = 0;
  for (let entries = 0; ; ) {
    const block = await read.exactly(512);
    if (block.every((byte) => byte === 0)) return;
    const header = parseHeader(block);
    if (header.type === "x") {
      // One pax header describes the next entry, so a second one in a row is
      // malformed. The size is checked before the header is read into memory.
      if (pax !== null) {
        throw new LauncherError("the archive has a malformed pax header");
      }
      if (header.size > MAX_PAX_SIZE) {
        throw new LauncherError("the archive has an oversized pax header");
      }
      pax = parsePax(await read.exactly(header.size));
      await read.exactly(padding(header.size));
      continue;
    }
    if (++entries > maxEntries) {
      throw new LauncherError(
        `the archive has more than ${maxEntries} entries`,
      );
    }
    const size = pax?.size !== undefined ? paxSize(pax.size) : header.size;
    const name = pax?.path ?? header.name;
    pax = null;
    const isFile = header.type === "0" || header.type === "\0";
    if (!isFile && header.type !== "5") {
      throw new LauncherError(
        `the archive contains an unsupported entry ${quote(name)}`,
      );
    }
    const target = safeTarget(destination, name);
    if (path.relative(destination, target) === MARKER) {
      throw new LauncherError(
        `the archive contains an unsupported entry ${quote(name)}`,
      );
    }
    if (!isFile) {
      if (size !== 0) {
        throw new LauncherError("the archive has a malformed header");
      }
      createDirectory(target, header.mode, name);
      continue;
    }
    unpacked += size;
    if (unpacked > unpackedSize) {
      throw new LauncherError(
        `the archive unpacks to more than ${unpackedSize} bytes`,
      );
    }
    await extractFile(read, target, { size, mode: header.mode, name, touch });
    await read.exactly(padding(size));
  }
}

// Errors caused by an entry's name are reported as archive content, so that
// reading continues and the digest decides whether the archive was pinned.
function entryError(error, name) {
  if (CONFLICTS.has(error.code)) {
    return new LauncherError(
      `the archive contains a conflicting entry ${quote(name)}`,
    );
  }
  if (UNUSABLE_NAMES.has(error.code)) {
    return new LauncherError(
      `the archive contains an unusable path ${quote(name)} (${error.code})`,
    );
  }
  return error;
}

function createDirectory(target, mode, name) {
  try {
    fs.mkdirSync(target, { recursive: true, mode: 0o755 });
    fs.chmodSync(target, (mode & 0o755) | 0o700);
  } catch (error) {
    throw entryError(error, name);
  }
}

async function extractFile(read, target, { size, mode, name, touch }) {
  let fd;
  try {
    fs.mkdirSync(path.dirname(target), { recursive: true, mode: 0o755 });
    fd = fs.openSync(target, "wx", 0o600);
  } catch (error) {
    throw entryError(error, name);
  }
  try {
    for (let remaining = size; remaining > 0; ) {
      const chunk = await read.upTo(remaining);
      writeAll(fd, chunk);
      remaining -= chunk.length;
      touch();
    }
    fs.fchmodSync(fd, mode & 0o755);
    // A crash must not leave a short file in an installation marked complete.
    fs.fsyncSync(fd);
    touch();
  } finally {
    fs.closeSync(fd);
  }
}

// fs.writeSync may write less than it was given, for example on a full disk.
export function writeAll(fd, buffer, write = fs.writeSync) {
  for (let offset = 0; offset < buffer.length; ) {
    const written = write(fd, buffer, offset, buffer.length - offset);
    if (!(written > 0)) {
      throw Object.assign(new Error("write made no progress"), {
        code: "EIO",
        syscall: "write",
      });
    }
    offset += written;
  }
}

function padding(size) {
  return (512 - (size % 512)) % 512;
}

function pullReader(stream) {
  const chunks = stream[Symbol.asyncIterator]();
  let buffer = Buffer.alloc(0);
  const upTo = async (count) => {
    while (buffer.length === 0) {
      const { value, done } = await chunks.next();
      if (done) throw new LauncherError("the archive is truncated");
      buffer = value;
    }
    const chunk = buffer.subarray(0, Math.min(count, buffer.length));
    buffer = buffer.subarray(chunk.length);
    return chunk;
  };
  const exactly = async (count) => {
    const parts = [];
    for (let got = 0; got < count; ) {
      const chunk = await upTo(count - got);
      parts.push(chunk);
      got += chunk.length;
    }
    return Buffer.concat(parts, count);
  };
  return { upTo, exactly };
}

function parseHeader(block) {
  const field = (offset, length) => {
    const bytes = block.subarray(offset, offset + length);
    const end = bytes.indexOf(0);
    return bytes.subarray(0, end < 0 ? length : end).toString("utf8");
  };
  const octal = (offset, length) => {
    const text = field(offset, length).trim();
    if (!/^[0-7]+$/.test(text)) {
      throw new LauncherError("the archive has a malformed header");
    }
    return parseInt(text, 8);
  };
  let sum = 0;
  for (let i = 0; i < 512; i++) sum += i >= 148 && i < 156 ? 32 : block[i];
  if (sum !== octal(148, 8) || field(257, 6) !== "ustar") {
    throw new LauncherError("the archive has a malformed header");
  }
  const prefix = field(345, 155);
  const name = field(0, 100);
  return {
    name: prefix ? `${prefix}/${name}` : name,
    mode: octal(100, 8),
    size: octal(124, 12),
    type: String.fromCharCode(block[156]),
  };
}

function parsePax(buffer) {
  const attributes = {};
  for (let offset = 0; offset < buffer.length; ) {
    const space = buffer.indexOf(0x20, offset);
    const digits = space < 0 ? "" : buffer.subarray(offset, space).toString();
    const end = offset + Number(digits);
    const record = buffer.subarray(space + 1, end - 1).toString("utf8");
    const equals = record.indexOf("=");
    if (
      !/^[0-9]+$/.test(digits) ||
      end <= space ||
      end > buffer.length ||
      buffer[end - 1] !== 0x0a ||
      equals < 1
    ) {
      throw new LauncherError("the archive has a malformed pax header");
    }
    attributes[record.slice(0, equals)] = record.slice(equals + 1);
    offset = end;
  }
  return attributes;
}

function paxSize(value) {
  if (!/^[0-9]+$/.test(value)) {
    throw new LauncherError("the archive has a malformed pax header");
  }
  return Number(value);
}

function safeTarget(destination, name) {
  const parts = name.replace(/\/+$/, "").split("/");
  if (parts[0] === ".") parts.shift();
  if (
    parts.length === 0 ||
    name.startsWith("/") ||
    name.includes("\0") ||
    name.includes("\\") ||
    parts.some((part) => part === "" || part === "." || part === "..")
  ) {
    throw new LauncherError(
      `the archive contains an unsafe path ${quote(name)}`,
    );
  }
  return path.join(destination, ...parts);
}

function checkLayout(staging, release) {
  let metadata = null;
  try {
    metadata = JSON.parse(
      fs.readFileSync(path.join(staging, "codex-package.json"), "utf8"),
    );
  } catch {
    // Reported below.
  }
  if (
    metadata?.version !== release.version ||
    metadata.target !== release.target ||
    metadata.variant !== "turnhop" ||
    metadata.entrypoint !== "bin/turnhop"
  ) {
    throw new LauncherError(
      `the archive is not Turnhop ${release.version} for ${release.target}`,
    );
  }
}

// The archive matched its pin, but the client also needs a recent glibc and
// OpenSSL 3. Without them the dynamic loader fails, so catch that before the
// installation is marked complete.
export async function smokeTest(directory, release, env) {
  const result = await checkVersion(
    path.join(directory, "bin", "turnhop"),
    env,
  );
  // Ctrl-C reaches the check as well as the launcher. Either way the user
  // stopped the installation, so nothing is installed and nothing runs.
  if (SIGNALS.includes(result.signal) && !result.timedOut) {
    stop(result.signal);
  }
  // A timeout means that the client did start.
  const notStarted = Boolean(result.error);
  if (
    !notStarted &&
    result.status !== 127 &&
    !LOADER_ERROR.test(result.stderr)
  ) {
    return;
  }
  const firstLine = result.stderr.split("\n").find((line) => line.trim());
  const detail = notStarted
    ? `could not start bin/turnhop (${result.error.code ?? result.error.message})`
    : printable(
        firstLine?.trim().slice(0, 500) ?? `exit status ${result.status}`,
      );
  const noexec =
    notStarted && result.error.code === "EACCES"
      ? ` If ${path.dirname(path.dirname(directory))} is on a file system mounted noexec, set XDG_CACHE_HOME to a directory on another file system.`
      : "";
  throw new LauncherError(
    `Turnhop ${release.version} cannot run on this system: ${detail}. It needs glibc ${release.minimumGlibc} or newer and OpenSSL 3 (libssl.so.3).${noexec} Nothing was installed.`,
  );
}

// Runs `binary --version` without blocking the event loop, so that a signal
// handler can stop it. It resolves with error set if the process never
// started.
function checkVersion(binary, env) {
  return new Promise((resolve) => {
    const result = { stderr: "", timedOut: false };
    let timer;
    let child;
    const finish = (outcome) => {
      if (active.check !== child) return;
      clearTimeout(timer);
      active.check = null;
      resolve(Object.assign(result, outcome));
    };
    try {
      child = spawn(binary, ["--version"], {
        env,
        stdio: ["ignore", "ignore", "pipe"],
      });
    } catch (error) {
      // Some failures to start, such as ENOEXEC, are thrown.
      resolve(Object.assign(result, { error }));
      return;
    }
    active.check = child;
    timer = setTimeout(() => {
      result.timedOut = true;
      child.kill("SIGKILL");
      // A process that the client started might still hold the pipe open.
      child.stderr.destroy();
    }, SMOKE_TIMEOUT_MS);
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", (text) => {
      if (result.stderr.length < 65_536) result.stderr += text;
    });
    // Only a failure to start ends the check here; "close" follows any other
    // error.
    child.on("error", (error) => {
      if (child.pid === undefined) finish({ error });
    });
    child.on("close", (status, signal) => finish({ status, signal }));
  });
}

// Marks the staged release complete and moves it into place. Files are
// already synced; the directories are synced before the rename, and the cache
// root after it, so a crash leaves either nothing or a complete installation.
function commit(staging, installDir, release) {
  const marker = {
    archiveSha256: release.archive.sha256,
    version: release.version,
    url: release.archive.url,
  };
  writeNewFile(
    path.join(staging, MARKER),
    `${JSON.stringify(marker, null, 2)}\n`,
  );
  syncTree(staging);
  try {
    fs.renameSync(staging, installDir);
  } catch (error) {
    // Another first run won the race. Use its complete installation.
    if (error.code !== "ENOTEMPTY" && error.code !== "EEXIST") throw error;
    return;
  }
  syncDirectory(path.dirname(installDir));
}

function writeNewFile(file, text) {
  const fd = fs.openSync(file, "wx", 0o644);
  try {
    writeAll(fd, Buffer.from(text));
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
}

function syncTree(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) syncTree(path.join(dir, entry.name));
  }
  syncDirectory(dir);
}

function syncDirectory(dir) {
  const fd = fs.openSync(dir, "r");
  try {
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
}

function cleanEnvironment(env) {
  const result = { ...env };
  for (const name of MANAGED_ENV) delete result[name];
  return result;
}

function withoutCredentials(env) {
  const result = { ...env };
  for (const name of PANE_CREDENTIALS) delete result[name];
  return result;
}

function cannotStart(binary, error) {
  let hint = "";
  if (error.code === "EACCES") {
    hint =
      " If its file system is mounted noexec, set XDG_CACHE_HOME to a directory on another file system.";
  } else if (error.code === "ENOEXEC") {
    hint = ` Remove ${path.dirname(path.dirname(binary))} and run turnhop again.`;
  }
  say(`could not start ${binary}: ${error.message}.${hint}`);
  process.exit(1);
}

async function run(binary, argv) {
  // A signal that arrived while the launcher was busy ends it here, before the
  // client starts with the user's arguments.
  await settle();
  const env = cleanEnvironment(process.env);

  // Replace Node so the native binary receives signals and exits directly.
  if (typeof process.execve === "function") {
    // Node ignores SIGXFSZ, and ignored signals survive execve. A handler
    // lets execve restore the default disposition in the native binary.
    process.on("SIGXFSZ", () => {});
    try {
      // A failed execve throws from Node.js 26.1 but aborts the process in
      // earlier versions, so check for the common cause, a noexec mount, first.
      fs.accessSync(binary, fs.constants.X_OK);
      process.execve(binary, [binary, ...argv], env);
    } catch (error) {
      cannotStart(binary, error);
    }
  }

  // Older Node versions need a child process that receives forwarded signals.
  let child;
  try {
    child = spawn(binary, argv, {
      stdio: "inherit",
      env: withoutCredentials(env),
    });
  } catch (error) {
    // Some failures to start, such as ENOEXEC, are thrown.
    cannotStart(binary, error);
  }
  active.child = child;
  child.on("error", (error) => cannotStart(binary, error));
  const [code, signal] = await new Promise((resolve) => {
    child.on("exit", (exitCode, exitSignal) => resolve([exitCode, exitSignal]));
  });
  if (signal) {
    const status = 128 + os.constants.signals[signal];
    if (NODE_SIGNALS.has(signal)) process.exit(status);
    // Preserve a failure exit code even if Node ignores the re-raised signal.
    process.exitCode = status;
    process.removeAllListeners(signal);
    process.kill(process.pid, signal);
  } else {
    process.exit(code ?? 1);
  }
}
