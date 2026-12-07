'use strict';
/**
 * Shared zero-dependency filesystem safety helpers for PaceMaker installers.
 *
 * Enforces fail-closed `lstatSync` symlink checks (ancestor chains, leaf targets,
 * and recursive directory trees), bounded regular-file UTF-8 reads (`O_NOFOLLOW`
 * where supported), atomic `wx` sibling-temp writes (`crypto.randomBytes`) with
 * guaranteed `.tmp` cleanup on failure, and staged directory tree copies that can
 * never follow nested destination symlinks.
 */

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const DARWIN_SYSTEM_SYMLINKS = new Set(['/var', '/tmp', '/etc']);

function assertNonEmptyPath(targetPath, label = 'path') {
  if (typeof targetPath !== 'string' || !targetPath.trim() || targetPath.includes('\0')) {
    throw new Error(`Invalid ${label}: expected non-empty path without null bytes`);
  }
}

/**
 * Inspect `targetPath` via `fs.lstatSync` without following symlinks.
 * Throws if `targetPath` is a symlink (including dangling symlinks); returns `null` on `ENOENT`.
 */
function assertNotSymlinkIfExists(targetPath, label = 'path') {
  assertNonEmptyPath(targetPath, label);
  try {
    const st = fs.lstatSync(targetPath);
    if (st.isSymbolicLink()) {
      throw new Error(`Refused symlink at ${label}: ${targetPath}`);
    }
    return st;
  } catch (err) {
    if (err && err.code === 'ENOENT') return null;
    throw err;
  }
}

/**
 * Walk every path component from `stopDir` (or filesystem root) down to `targetPath`
 * and verify no component is a symlink. Skips macOS system root symlinks (`/var`,
 * `/tmp`, `/etc`) only when they are intermediate ancestors, never when they are the leaf.
 */
function assertNoAncestorSymlinks(targetPath, label = 'path', stopDir = null) {
  assertNonEmptyPath(targetPath, label);
  const resolved = path.resolve(targetPath);
  const root = path.parse(resolved).root;
  const stop = stopDir ? path.resolve(stopDir) : root;

  if (/(?:^|[\\/])\.\.(?:[\\/]|$)/.test(targetPath)) {
    const isAbs = path.isAbsolute(targetPath);
    const rawRoot = isAbs ? path.parse(targetPath).root : '';
    let cur = isAbs ? rawRoot : process.cwd();
    const rawSegments = (isAbs ? targetPath.slice(rawRoot.length) : targetPath)
      .split(/[\\/]+/)
      .filter((seg) => seg.length > 0 && seg !== '.');
    for (let i = 0; i < rawSegments.length; i += 1) {
      const seg = rawSegments[i];
      if (seg === '..') {
        cur = path.dirname(cur);
        continue;
      }
      cur = path.join(cur, seg);
      const hasRemainingSegments = i < rawSegments.length - 1 && rawSegments[i + 1] !== '..';
      if (process.platform === 'darwin' && DARWIN_SYSTEM_SYMLINKS.has(cur) && hasRemainingSegments) {
        continue;
      }
      if (stop.startsWith(cur + path.sep)) {
        continue;
      }
      assertNotSymlinkIfExists(cur, label);
    }
  }

  const chain = [];
  let current = resolved;
  while (true) {
    chain.push(current);
    if (current === stop || current === root) break;
    const parent = path.dirname(current);
    if (parent === current) break;
    current = parent;
  }
  for (const p of chain.reverse()) {
    if (process.platform === 'darwin' && p !== resolved && DARWIN_SYSTEM_SYMLINKS.has(p)) {
      continue;
    }
    assertNotSymlinkIfExists(p, label);
  }
}

const MAX_TREE_DEPTH = 64;
const MAX_TREE_ENTRIES = 100_000;

/**
 * Walk an existing directory tree iteratively with `fs.lstatSync` (never following
 * symlinks) and throw immediately if the root or any nested file/subdirectory is a symlink.
 * Guards against directory cycles via `(dev, ino)` tracking and runaway depth/entry bounds.
 * Returns `null` if `rootPath` does not exist (`ENOENT`).
 */
function assertNoSymlinksInTree(
  rootPath,
  label = 'directory tree',
  { maxDepth = MAX_TREE_DEPTH, maxEntries = MAX_TREE_ENTRIES } = {}
) {
  const rootStat = assertNotSymlinkIfExists(rootPath, label);
  if (!rootStat || !rootStat.isDirectory()) return rootStat;

  const seenDirs = new Set();
  if (typeof rootStat.dev === 'number' && typeof rootStat.ino === 'number' && rootStat.ino !== 0) {
    seenDirs.add(`${rootStat.dev}:${rootStat.ino}`);
  }
  const stack = [{ dir: path.resolve(rootPath), depth: 0 }];
  let inspected = 0;

  while (stack.length > 0) {
    const { dir: currentDir, depth } = stack.pop();
    if (depth > maxDepth) {
      throw new Error(`Exceeded maximum directory depth (${maxDepth}) while checking ${label}: ${currentDir}`);
    }
    const entries = fs.readdirSync(currentDir).sort().reverse();
    for (const entryName of entries) {
      inspected += 1;
      if (inspected > maxEntries) {
        throw new Error(`Exceeded maximum entry limit (${maxEntries}) while checking ${label}: ${rootPath}`);
      }
      const entryPath = path.join(currentDir, entryName);
      const st = fs.lstatSync(entryPath);
      if (st.isSymbolicLink()) {
        throw new Error(`Refused nested symlink in ${label}: ${entryPath}`);
      }
      if (st.isDirectory()) {
        if (typeof st.dev === 'number' && typeof st.ino === 'number' && st.ino !== 0) {
          const dirKey = `${st.dev}:${st.ino}`;
          if (seenDirs.has(dirKey)) continue;
          seenDirs.add(dirKey);
        }
        stack.push({ dir: entryPath, depth: depth + 1 });
      }
    }
  }
  return rootStat;
}

/**
 * Check if `targetPath` exists (even as a dangling symlink) via `fs.lstatSync`.
 */
function lstatExists(targetPath) {
  try {
    fs.lstatSync(targetPath);
    return true;
  } catch (err) {
    if (err && err.code === 'ENOENT') return false;
    throw err;
  }
}

/**
 * Compute stop directory for ancestor symlink checks (stay inside `home` when applicable).
 */
function resolveStopDir(targetRoot, home) {
  if (!home) return null;
  const resolvedHome = path.resolve(home);
  const resolvedTarget = path.resolve(targetRoot);
  const insideHome =
    resolvedTarget === resolvedHome || resolvedTarget.startsWith(`${resolvedHome}${path.sep}`);
  return insideHome ? resolvedHome : path.dirname(resolvedTarget);
}

/**
 * Read a UTF-8 regular file after verifying no ancestor or leaf symlinks exist,
 * `st.isFile()` holds, and byte size does not exceed `maxBytes`.
 */
function readRegularFileBounded(filePath, maxBytes, label = 'file', stopDir = null) {
  if (!Number.isInteger(maxBytes) || maxBytes < 0) {
    throw new Error(`Invalid maxBytes for ${label}: ${maxBytes}`);
  }
  assertNoAncestorSymlinks(filePath, label, stopDir);
  const resolved = path.resolve(filePath);
  const st = fs.lstatSync(resolved);
  if (st.isSymbolicLink()) {
    throw new Error(`Refused symlink at ${label}: ${filePath}`);
  }
  if (!st.isFile()) {
    throw new Error(`Invalid ${label}: must be a regular file (${filePath})`);
  }
  if (st.size > maxBytes) {
    throw new Error(`Invalid ${label}: size ${st.size} bytes exceeds ${maxBytes} byte limit (${filePath})`);
  }

  const openFlags = fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0);
  const fd = fs.openSync(resolved, openFlags);
  try {
    const fdSt = fs.fstatSync(fd);
    if (!fdSt.isFile()) {
      throw new Error(`Invalid ${label}: must be a regular file (${filePath})`);
    }
    if (fdSt.size > maxBytes) {
      throw new Error(`Invalid ${label}: size ${fdSt.size} bytes exceeds ${maxBytes} byte limit (${filePath})`);
    }
    if (maxBytes === 0) {
      const probe = Buffer.alloc(1);
      if (fs.readSync(fd, probe, 0, 1, 0) > 0) {
        throw new Error(`Invalid ${label}: content exceeds 0 byte limit (${filePath})`);
      }
      return '';
    }
    const chunks = [];
    let total = 0;
    const buf = Buffer.allocUnsafe(Math.min(65536, maxBytes + 1));
    while (true) {
      const n = fs.readSync(fd, buf, 0, buf.length, null);
      if (n === 0) break;
      total += n;
      if (total > maxBytes) {
        throw new Error(`Invalid ${label}: content exceeds ${maxBytes} byte limit (${filePath})`);
      }
      chunks.push(Buffer.from(buf.subarray(0, n)));
    }
    return Buffer.concat(chunks, total).toString('utf8');
  } finally {
    fs.closeSync(fd);
  }
}

/**
 * Atomically write `content` to `filePath` via an exclusive (`flag: 'wx'`) sibling
 * `.tmp` file named with `crypto.randomBytes`, after verifying `assertNoAncestorSymlinks`.
 * Guarantees `.tmp` cleanup if write, chmod, symlink re-check, or rename fails.
 */
function writeFileAtomic(filePath, content, mode = 0o600, label = 'target file', stopDir = null) {
  if (typeof content !== 'string' && !Buffer.isBuffer(content)) {
    throw new TypeError(`Invalid content for ${label}: expected string or Buffer`);
  }
  assertNoAncestorSymlinks(filePath, label, stopDir);
  const resolved = path.resolve(filePath);
  const dir = path.dirname(resolved);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });

  const tmpPath = `${resolved}.${process.pid}.${crypto.randomBytes(6).toString('hex')}.tmp`;
  let createdTmp = false;
  try {
    fs.writeFileSync(tmpPath, content, { encoding: 'utf8', mode, flag: 'wx' });
    createdTmp = true;
    if (process.platform !== 'win32') {
      fs.chmodSync(tmpPath, mode);
    }
    assertNotSymlinkIfExists(resolved, label);
    fs.renameSync(tmpPath, resolved);
  } catch (err) {
    if (createdTmp || (err && err.code !== 'EEXIST')) {
      try {
        const st = fs.lstatSync(tmpPath);
        if (!st.isSymbolicLink() && st.isFile()) {
          fs.unlinkSync(tmpPath);
        }
      } catch {
        // Best-effort cleanup if tmpPath was never created or already removed
      }
    }
    throw err;
  }
}

/**
 * Copy a single file or selected `items` from `srcDir` into `destDir` safely:
 *   1. Rejects any ancestor symlink or any existing nested symlink in `destDir`.
 *   2. Copies into a fresh sibling `.tmp` staging directory with `dereference: false`
 *      so `fs.cpSync` can never follow a destination symlink to overwrite external files.
 *   3. Verifies zero symlinks in `stageDir` and re-verifies `destDir` before swapping.
 *   4. Atomically swaps `stageDir` into `destDir` and guarantees staging cleanup on error.
 */
function copyTreeStaged(srcDir, destDir, { items = null, filter = null, label = 'destination directory', stopDir = null } = {}) {
  const resolvedSrc = path.resolve(srcDir);
  const resolvedDest = path.resolve(destDir);
  assertNoAncestorSymlinks(resolvedDest, label, stopDir);
  const existingStat = assertNoSymlinksInTree(resolvedDest, label);
  if (existingStat && !existingStat.isDirectory()) {
    throw new Error(`Invalid ${label}: expected directory (${resolvedDest})`);
  }

  const parentDir = path.dirname(resolvedDest);
  assertNoAncestorSymlinks(parentDir, `${label} parent`, stopDir);
  fs.mkdirSync(parentDir, { recursive: true });

  const stageDir = `${resolvedDest}.${process.pid}.${crypto.randomBytes(6).toString('hex')}.tmp`;
  assertNotSymlinkIfExists(stageDir, `${label} staging dir`);

  try {
    fs.mkdirSync(stageDir, { recursive: false, mode: 0o700 });
    const cpOpts = { recursive: true, force: true, dereference: false };
    if (typeof filter === 'function') cpOpts.filter = filter;

    if (Array.isArray(items)) {
      for (const item of items) {
        const srcPath = path.join(resolvedSrc, item);
        if (!lstatExists(srcPath)) continue;
        fs.cpSync(srcPath, path.join(stageDir, item), cpOpts);
      }
    } else {
      fs.cpSync(resolvedSrc, stageDir, cpOpts);
    }

    assertNoSymlinksInTree(stageDir, `${label} staging dir`);
    const latestDestStat = assertNoSymlinksInTree(resolvedDest, label);
    if (latestDestStat && !latestDestStat.isDirectory()) {
      throw new Error(`Invalid ${label}: expected directory (${resolvedDest})`);
    }
    if (latestDestStat) {
      fs.rmSync(resolvedDest, { recursive: true, force: true });
    }
    fs.renameSync(stageDir, resolvedDest);
  } catch (err) {
    try {
      const st = assertNotSymlinkIfExists(stageDir, `${label} staging cleanup`);
      if (st) fs.rmSync(stageDir, { recursive: true, force: true });
    } catch {
      // Best-effort cleanup
    }
    throw err;
  }
}

module.exports = {
  DARWIN_SYSTEM_SYMLINKS,
  assertNotSymlinkIfExists,
  assertNoAncestorSymlinks,
  assertNoSymlinksInTree,
  lstatExists,
  resolveStopDir,
  readRegularFileBounded,
  writeFileAtomic,
  copyTreeStaged,
};
