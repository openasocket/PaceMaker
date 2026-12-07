#!/usr/bin/env node
/**
 * PaceMaker — Portable, Zero-Dependency Node.js + Chrome DevTools Protocol (CDP)
 * Multi-Style 2x DPR Visual Card, Boardroom Deck, PDF & Verification Preview Exporter.
 *
 * Usage:
 *   node engine/render_exports.mjs \
 *     --report-dir <dir> [--out-dir <dir>] [--dpr 2] \
 *     [--style auto|social|corporate|personal] [--chrome <path>] [--include-slideshow]
 *
 * Styles:
 *   - social    : 2x DPR cards (2x 1200x628 + 7x 1080x1350), 7-slide linkedin-slideshow.pdf (1080x1350), report & wrapped previews
 *   - corporate : 2x DPR 16:9 boardroom slides (1920x1080), corporate-deck.pdf (16:9), corporate-report.pdf (Letter), previews (adds 7-slide light-editorial linkedin-slideshow.pdf with --include-slideshow)
 *   - personal  : desktop previews of index.html & wrapped.html (adds 7-slide personal craft linkedin-slideshow.pdf with --include-slideshow)
 *
 * Hardening guarantees:
 *   - Sibling-prefix-safe path traversal containment in the loopback HTTP server
 *   - Automatic file:// fallback when sandbox blocks loopback TCP (net::ERR_ACCESS_DENIED)
 *   - Malformed percent-encoding guarded with try/catch -> 400 Bad Request
 *   - Memoized async cleanup() safe against concurrent SIGINT/SIGTERM + finally
 *   - JSON.stringify-escaped runtime expressions in evalJS (zero selector injection)
 *   - Exits non-zero on 2x DPR mismatch, PDF header/page-count mismatch, plate/slide overflow,
 *     desktop/mobile horizontal overflow, broken images, console errors, page exceptions, or local network failures
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

const VALID_STYLES = Object.freeze(['auto', 'social', 'corporate', 'personal']);
const CONCRETE_STYLES = Object.freeze(['social', 'corporate', 'personal']);

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.png': 'image/png',
  '.webp': 'image/webp',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.ico': 'image/x-icon',
};

function parseArgs(argv) {
  const opts = {
    reportDir: null,
    outDir: null,
    dpr: 2,
    style: 'auto',
    chrome: null,
    includeSlideshow: false,
    includeVideo: false,
    forcePrivateVideo: false,
    videoFps: null,
    videoDurationScale: 1.0,
    help: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--help' || a === '-h') opts.help = true;
    else if (a === '--include-slideshow') opts.includeSlideshow = true;
    else if (a === '--include-video') opts.includeVideo = true;
    else if (a === '--force-private-video') opts.forcePrivateVideo = true;
    else if (a === '--video-fps' && argv[i + 1]) opts.videoFps = Math.max(15, Math.min(60, Number(argv[++i]) || 30));
    else if (a.startsWith('--video-fps=')) opts.videoFps = Math.max(15, Math.min(60, Number(a.slice('--video-fps='.length)) || 30));
    else if (a === '--video-duration-scale' && argv[i + 1]) opts.videoDurationScale = Math.max(0.08, Math.min(1.0, Number(argv[++i]) || 1.0));
    else if (a.startsWith('--video-duration-scale=')) opts.videoDurationScale = Math.max(0.08, Math.min(1.0, Number(a.slice('--video-duration-scale='.length)) || 1.0));
    else if (a === '--report-dir' && argv[i + 1]) opts.reportDir = path.resolve(argv[++i]);
    else if (a.startsWith('--report-dir=')) opts.reportDir = path.resolve(a.slice('--report-dir='.length));
    else if (a === '--out-dir' && argv[i + 1]) opts.outDir = path.resolve(argv[++i]);
    else if (a.startsWith('--out-dir=')) opts.outDir = path.resolve(a.slice('--out-dir='.length));
    else if (a === '--dpr' && argv[i + 1]) opts.dpr = Math.max(1, Math.min(4, Number(argv[++i]) || 2));
    else if (a.startsWith('--dpr=')) opts.dpr = Math.max(1, Math.min(4, Number(a.slice('--dpr='.length)) || 2));
    else if (a === '--style' && argv[i + 1]) opts.style = argv[++i];
    else if (a.startsWith('--style=')) opts.style = a.slice('--style='.length);
    else if (a === '--chrome' && argv[i + 1]) opts.chrome = path.resolve(argv[++i]);
    else if (a.startsWith('--chrome=')) opts.chrome = path.resolve(a.slice('--chrome='.length));
    else throw new Error(`Unknown option: ${a}`);
  }
  if (!VALID_STYLES.includes(opts.style)) {
    throw new Error(`Invalid --style "${opts.style}". Expected one of: ${VALID_STYLES.join(', ')}`);
  }
  return opts;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function sha256(buf) {
  return crypto.createHash('sha256').update(buf).digest('hex');
}

function readPngDimensions(buf) {
  if (buf.length < 24 || buf.readUInt32BE(0) !== 0x89504e47) {
    throw new Error('Invalid PNG buffer');
  }
  return {
    width: buf.readUInt32BE(16),
    height: buf.readUInt32BE(20),
  };
}

function formatBytes(bytes) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

const MAX_HTML_META_READ_BYTES = 64 * 1024 * 1024;
const MAX_VIDEO_UPLOAD_BYTES = 512 * 1024 * 1024;
const MAX_CDP_STDERR_LINES = 200;

/**
 * Strictly O(N) extractor for `<script ... id="telemetry-data" ...>...</script>`
 * (eliminates quadratic backtracking on repeated `<script ` tags).
 */
export function extractTelemetryScriptJson(html) {
  if (typeof html !== 'string' || !html) return null;
  const lower = html.toLowerCase();
  let pos = 0;
  while (pos < lower.length) {
    const openIdx = lower.indexOf('<script', pos);
    if (openIdx === -1) return null;
    const tagEnd = lower.indexOf('>', openIdx + 7);
    if (tagEnd === -1) return null;
    const openTag = lower.slice(openIdx, tagEnd + 1);
    if (openTag.includes('id="telemetry-data"') || openTag.includes("id='telemetry-data'")) {
      const closeIdx = lower.indexOf('</script>', tagEnd + 1);
      if (closeIdx === -1) return null;
      return html.slice(tagEnd + 1, closeIdx);
    }
    pos = tagEnd + 1;
  }
  return null;
}

/**
 * Strictly O(N) extractor for `<html ... data-style="social|corporate|personal" ...>`.
 */
export function extractHtmlDataStyle(html) {
  if (typeof html !== 'string' || !html) return null;
  const lower = html.toLowerCase();
  let pos = 0;
  while (pos < lower.length) {
    const openIdx = lower.indexOf('<html', pos);
    if (openIdx === -1) return null;
    const after = lower[openIdx + 5];
    if (after && !/\s|>/.test(after)) {
      pos = openIdx + 5;
      continue;
    }
    const tagEnd = lower.indexOf('>', openIdx + 5);
    if (tagEnd === -1) return null;
    const openTag = lower.slice(openIdx, tagEnd + 1);
    for (const styleName of CONCRETE_STYLES) {
      if (
        openTag.includes(`data-style="${styleName}"`) ||
        openTag.includes(`data-style='${styleName}'`)
      ) {
        return styleName;
      }
    }
    pos = tagEnd + 1;
  }
  return null;
}

/**
 * Detect report output style and public_share_safe posture from embedded #telemetry-data JSON
 * in index.html (or cards.html / corporate-deck.html), <html data-style="...">, or presence of corporate-deck.html.
 */
export function detectReportMeta(reportDir, explicitStyle = 'auto') {
  if (explicitStyle && !VALID_STYLES.includes(explicitStyle)) {
    throw new Error(`Invalid style "${explicitStyle}". Expected one of: ${VALID_STYLES.join(', ')}`);
  }

  let detectedStyle = null;
  let publicShareSafe = true;
  let privacyMode = null;

  for (const candidate of ['index.html', 'cards.html', 'corporate-deck.html']) {
    const filePath = path.join(reportDir, candidate);
    let st;
    try {
      st = fs.lstatSync(filePath);
    } catch {
      continue;
    }
    if (st.isSymbolicLink() || !st.isFile() || st.size > MAX_HTML_META_READ_BYTES) continue;
    try {
      const html = fs.readFileSync(filePath, 'utf8');
      const jsonBody = extractTelemetryScriptJson(html);
      if (jsonBody) {
        const parsed = JSON.parse(jsonBody);
        const meta = parsed?.meta || {};
        const policy = meta.privacy_policy || parsed?.privacy_policy || {};
        const rawMode = String(meta.privacy_mode || policy.privacy_mode || policy.mode || '').trim().toLowerCase();
        if (rawMode) privacyMode = rawMode;

        if (
          meta.public_share_safe === false ||
          policy.public_share_safe === false ||
          privacyMode === 'local' ||
          privacyMode === 'internal'
        ) {
          publicShareSafe = false;
        }

        const embeddedStyle = String(meta.style || '').trim().toLowerCase();
        if (!detectedStyle && CONCRETE_STYLES.includes(embeddedStyle)) {
          detectedStyle = embeddedStyle;
        }
        break;
      }
      if (!detectedStyle) {
        const attrStyle = extractHtmlDataStyle(html);
        if (attrStyle) {
          detectedStyle = attrStyle;
        }
      }
    } catch {
      // fall through to next candidate / heuristic
    }
  }

  if (!detectedStyle) {
    detectedStyle = fs.existsSync(path.join(reportDir, 'corporate-deck.html')) ? 'corporate' : 'social';
  }

  const resolvedStyle = explicitStyle && explicitStyle !== 'auto' ? explicitStyle : detectedStyle;
  return {
    style: resolvedStyle,
    detected_style: detectedStyle,
    public_share_safe: publicShareSafe,
    privacy_mode: privacyMode,
  };
}

export function detectReportStyle(reportDir) {
  return detectReportMeta(reportDir, 'auto').style;
}

export function sanitizeManifestUrl(rawUrl, reportDir) {
  if (!rawUrl || typeof rawUrl !== 'string') return '';
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol === 'file:') {
      const filePath = decodeURIComponent(parsed.pathname);
      const rel = isPathWithinRoot(reportDir, filePath)
        ? path.relative(path.resolve(reportDir), path.resolve(filePath))
        : path.basename(filePath);
      const normalized = rel.split(path.sep).join('/');
      return `${normalized}${parsed.search || ''}`;
    }
    if (parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost') {
      const cleanPath = decodeURIComponent(parsed.pathname).replace(/^\/+/, '') || 'index.html';
      return `${cleanPath}${parsed.search || ''}`;
    }
    return rawUrl;
  } catch {
    return path.basename(rawUrl);
  }
}

function toSafeRelPath(baseRoot, targetPath) {
  const rel = isPathWithinRoot(baseRoot, targetPath)
    ? path.relative(path.resolve(baseRoot), path.resolve(targetPath))
    : path.basename(targetPath);
  return rel.split(path.sep).join('/');
}

function findPlaywrightBinaries() {
  const candidates = [];
  const homes = new Set([os.homedir()]);
  try {
    const realHome = os.userInfo().homedir;
    if (realHome) homes.add(realHome);
  } catch {
    // ignore if userInfo is unavailable
  }
  const cacheDirs = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    ...[...homes].flatMap((h) => [
      path.join(h, 'Library', 'Caches', 'ms-playwright'),
      path.join(h, '.cache', 'ms-playwright'),
    ]),
  ].filter(Boolean);

  for (const cacheDir of cacheDirs) {
    if (!fs.existsSync(cacheDir)) continue;
    let entries = [];
    try {
      entries = fs.readdirSync(cacheDir);
    } catch {
      continue;
    }

    const headlessShells = entries
      .filter((e) => e.startsWith('chromium_headless_shell-'))
      .sort((a, b) => Number(b.split('-')[1] || 0) - Number(a.split('-')[1] || 0));

    for (const dir of headlessShells) {
      for (const rel of [
        'chrome-headless-shell-mac-arm64/chrome-headless-shell',
        'chrome-headless-shell-mac-x64/chrome-headless-shell',
        'chrome-linux/headless_shell',
      ]) {
        const full = path.join(cacheDir, dir, rel);
        if (fs.existsSync(full)) candidates.push({ path: full, isHeadlessShell: true });
      }
    }

    const chromiums = entries
      .filter((e) => e.startsWith('chromium-'))
      .sort((a, b) => Number(b.split('-')[1] || 0) - Number(a.split('-')[1] || 0));

    for (const dir of chromiums) {
      for (const rel of [
        'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
        'chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
        'chrome-mac/Chromium.app/Contents/MacOS/Chromium',
        'chrome-linux/chrome',
      ]) {
        const full = path.join(cacheDir, dir, rel);
        if (fs.existsSync(full)) candidates.push({ path: full, isHeadlessShell: false });
      }
    }
  }

  return candidates;
}

export function resolveBrowserBinary(chromePath = null) {
  const explicit = chromePath || process.env.CHROME_BIN || null;
  if (explicit) {
    if (!fs.existsSync(explicit)) {
      throw new Error(`Chrome binary does not exist: ${explicit}`);
    }
    return {
      path: explicit,
      isHeadlessShell: path.basename(explicit).includes('headless-shell'),
    };
  }

  const systemCandidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
  ].map((p) => ({ path: p, isHeadlessShell: false }));

  for (const cand of [...findPlaywrightBinaries(), ...systemCandidates]) {
    if (fs.existsSync(cand.path)) return cand;
  }

  throw new Error('No Chrome/Chromium binary found. Pass --chrome <path>, set CHROME_BIN, or install Google Chrome / Playwright Chromium.');
}

/**
 * Sibling-prefix-safe path containment check (guards against /tmp/report vs /tmp/report-secret).
 */
export function isPathWithinRoot(rootDir, candidatePath) {
  const realRoot = path.resolve(rootDir);
  const resolved = path.resolve(candidatePath);
  const rel = path.relative(realRoot, resolved);
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
}

function startStaticServer(rootDir) {
  const realRoot = fs.realpathSync(rootDir);
  const uploadToken = crypto.randomBytes(16).toString('hex');
  let uploadTargetPath = null;
  let uploadBytesWritten = 0;

  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      let pathname;
      try {
        const reqUrl = new URL(req.url || '/', 'http://127.0.0.1');
        pathname = decodeURIComponent(reqUrl.pathname);
      } catch {
        res.writeHead(400, { 'Content-Type': 'text/plain' });
        res.end('Bad Request');
        return;
      }

      if (req.method === 'POST' && pathname === '/__pm_upload_video') {
        if (req.headers['x-pacemaker-token'] !== uploadToken || !uploadTargetPath) {
          res.writeHead(403, { 'Content-Type': 'text/plain' });
          res.end('Forbidden');
          return;
        }
        uploadBytesWritten = 0;
        let uploadAborted = false;
        const ws = fs.createWriteStream(uploadTargetPath);
        req.on('data', (chunk) => {
          uploadBytesWritten += chunk.length;
          if (!uploadAborted && uploadBytesWritten > MAX_VIDEO_UPLOAD_BYTES) {
            uploadAborted = true;
            req.unpipe(ws);
            ws.destroy();
            res.writeHead(413, { 'Content-Type': 'text/plain' });
            res.end('Payload Too Large');
          }
        });
        req.pipe(ws);
        ws.on('finish', () => {
          if (uploadAborted) return;
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true, bytes: uploadBytesWritten }));
        });
        ws.on('error', (err) => {
          if (uploadAborted) return;
          res.writeHead(500, { 'Content-Type': 'text/plain' });
          res.end(String(err.message || 'Write failed'));
        });
        return;
      }

      if (pathname === '/') pathname = '/index.html';
      const resolved = path.resolve(realRoot, `.${pathname}`);
      if (!isPathWithinRoot(realRoot, resolved)) {
        res.writeHead(403, { 'Content-Type': 'text/plain' });
        res.end('Forbidden');
        return;
      }

      fs.realpath(resolved, (realErr, realTarget) => {
        if (realErr || !isPathWithinRoot(realRoot, realTarget)) {
          res.writeHead(404, { 'Content-Type': 'text/plain' });
          res.end('Not Found');
          return;
        }
        fs.stat(realTarget, (statErr, stat) => {
          if (statErr || !stat.isFile()) {
            res.writeHead(404, { 'Content-Type': 'text/plain' });
            res.end('Not Found');
            return;
          }
          const ext = path.extname(realTarget).toLowerCase();
          res.writeHead(200, {
            'Content-Type': MIME_TYPES[ext] || 'application/octet-stream',
            'Content-Length': stat.size,
            'Cache-Control': 'no-store',
          });
          fs.createReadStream(realTarget).pipe(res);
        });
      });
    });

    server.once('error', (err) => reject(err));
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({
        server,
        baseUrl: `http://127.0.0.1:${addr.port}`,
        transport: 'http-loopback',
        uploadToken,
        setVideoUploadTarget: (filePath) => {
          uploadTargetPath = filePath;
        },
      });
    });
  });
}

class PipeCDPClient {
  constructor(child, writeStream, readStream) {
    this.child = child;
    this.writeStream = writeStream;
    this.readStream = readStream;
    this.nextId = 1;
    this.pending = new Map();
    this.eventListeners = new Map();
    this.onceCleanups = new Set();
    this.bufferChunks = [];
    this.closed = false;
    this.stderrLines = [];

    child.stderr?.on('data', (chunk) => {
      const text = chunk.toString('utf8').trim();
      if (text) {
        this.stderrLines.push(text);
        if (this.stderrLines.length > MAX_CDP_STDERR_LINES) {
          this.stderrLines.splice(0, this.stderrLines.length - MAX_CDP_STDERR_LINES);
        }
      }
    });

    readStream.on('data', (chunk) => this._onData(chunk));
    readStream.on('error', (err) => this._rejectAll(err));
    writeStream.on('error', (err) => this._rejectAll(err));
    child.on('exit', (code, signal) => {
      this.closed = true;
      this._rejectAll(
        new Error(`Chrome exited prematurely (code=${code}, signal=${signal}). Stderr:\n${this.stderrLines.slice(-10).join('\n')}`)
      );
    });
  }

  _onData(chunk) {
    let start = 0;
    for (let i = 0; i < chunk.length; i += 1) {
      if (chunk[i] === 0) {
        if (i > start) this.bufferChunks.push(chunk.subarray(start, i));
        const raw = Buffer.concat(this.bufferChunks).toString('utf8');
        this.bufferChunks = [];
        start = i + 1;
        if (raw) this._handleMessage(raw);
      }
    }
    if (start < chunk.length) this.bufferChunks.push(chunk.subarray(start));
  }

  _handleMessage(raw) {
    let msg;
    try {
      msg = JSON.parse(raw);
    } catch {
      return;
    }
    if (typeof msg.id === 'number') {
      const entry = this.pending.get(msg.id);
      if (entry) {
        this.pending.delete(msg.id);
        clearTimeout(entry.timer);
        if (msg.error) {
          entry.reject(new Error(`CDP error (${entry.method}): ${msg.error.message} [${msg.error.code}]`));
        } else {
          entry.resolve(msg.result || {});
        }
      }
      return;
    }
    if (msg.method) {
      const key = `${msg.sessionId || ''}:${msg.method}`;
      const listeners = this.eventListeners.get(key);
      if (listeners) {
        for (const fn of [...listeners]) {
          try {
            fn(msg.params || {});
          } catch {
            // ignore
          }
        }
      }
    }
  }

  _rejectAll(err) {
    for (const fn of [...this.onceCleanups]) fn();
    for (const [id, entry] of this.pending.entries()) {
      clearTimeout(entry.timer);
      entry.reject(err);
      this.pending.delete(id);
    }
  }

  on(sessionId, method, handler) {
    const key = `${sessionId || ''}:${method}`;
    if (!this.eventListeners.has(key)) this.eventListeners.set(key, new Set());
    this.eventListeners.get(key).add(handler);
    return () => this.eventListeners.get(key)?.delete(handler);
  }

  waitForEvent(sessionId, method, timeoutMs = 20000) {
    let off = () => {};
    let timer = null;
    let settled = false;
    const cleanup = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      off();
      this.onceCleanups.delete(cleanup);
    };
    let resolveFn;
    let rejectFn;
    const promise = new Promise((resolve, reject) => {
      resolveFn = resolve;
      rejectFn = reject;
    });
    timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      cleanup();
      rejectFn(new Error(`Timed out waiting for CDP event ${method}`));
    }, timeoutMs);
    off = this.on(sessionId, method, (params) => {
      if (settled) return;
      settled = true;
      cleanup();
      resolveFn(params);
    });
    this.onceCleanups.add(cleanup);
    return {
      promise,
      cancel: () => {
        if (settled) return;
        settled = true;
        cleanup();
      },
    };
  }

  send(method, params = {}, sessionId = undefined, timeoutMs = 30000) {
    if (this.closed) return Promise.reject(new Error(`Cannot send ${method}: Chrome pipe is closed`));
    const id = this.nextId++;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP call timed out (${timeoutMs}ms): ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer, method });
      this.writeStream.write(`${JSON.stringify(payload)}\0`, 'utf8');
    });
  }

  async close() {
    for (const fn of [...this.onceCleanups]) fn();
    if (!this.closed) {
      try {
        await Promise.race([this.send('Browser.close', {}, undefined, 3000), sleep(3000)]);
      } catch {
        // ignore
      }
    }
    try {
      this.writeStream.end();
    } catch {
      // ignore
    }
    if (this.child.exitCode === null && !this.child.killed) {
      this.child.kill('SIGTERM');
      await sleep(300);
      if (this.child.exitCode === null) this.child.kill('SIGKILL');
    }
  }
}

export function buildBrowserArgs(browserInfo, userDataDir) {
  return [
    ...(browserInfo.isHeadlessShell ? [] : ['--headless=new']),
    '--remote-debugging-pipe',
    `--user-data-dir=${userDataDir}`,
    '--no-sandbox',
    '--disable-setuid-sandbox',
    '--disable-dev-shm-usage',
    '--disable-gpu',
    '--hide-scrollbars',
    '--mute-audio',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-extensions',
    '--disable-breakpad',
    '--disable-crash-reporter',
    '--password-store=basic',
    '--use-mock-keychain',
    '--metrics-recording-only',
    '--force-color-profile=srgb',
    '--font-render-hinting=none',
    '--window-size=1440,900',
    'about:blank',
  ];
}

export function launchBrowser(browserInfo, userDataDir, spawnFn = spawn) {
  const args = buildBrowserArgs(browserInfo, userDataDir);
  const child = spawnFn(browserInfo.path, args, {
    stdio: ['ignore', 'pipe', 'pipe', 'pipe', 'pipe'],
    env: { ...process.env, HOME: userDataDir },
  });
  return new PipeCDPClient(child, child.stdio[3], child.stdio[4]);
}

async function setViewport(cdp, sessionId, { width, height, deviceScaleFactor, mobile = false }) {
  await cdp.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor, mobile }, sessionId);
}

async function evalJS(cdp, sessionId, expression, timeoutMs = 30000) {
  const res = await cdp.send(
    'Runtime.evaluate',
    { expression, awaitPromise: true, returnByValue: true },
    sessionId,
    timeoutMs
  );
  if (res.exceptionDetails) {
    throw new Error(res.exceptionDetails.exception?.description || res.exceptionDetails.text || 'Runtime.evaluate exception');
  }
  return res.result?.value;
}

async function waitForAssetsAndFonts(cdp, sessionId) {
  return evalJS(
    cdp,
    sessionId,
    `(async () => {
      if (document.fonts && document.fonts.ready) {
        await Promise.race([document.fonts.ready, new Promise((r) => setTimeout(r, 4000))]);
      }
      const imgs = Array.from(document.querySelectorAll('img'));
      for (const img of imgs) {
        if (img.loading === 'lazy') img.loading = 'eager';
      }
      await Promise.all(imgs.map((img) => {
        if (img.complete && img.naturalWidth > 0) return Promise.resolve();
        return new Promise((resolve) => {
          const t = setTimeout(resolve, 4000);
          const done = () => { clearTimeout(t); resolve(); };
          img.addEventListener('load', done, { once: true });
          img.addEventListener('error', done, { once: true });
        });
      }));
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      return true;
    })()`
  );
}

async function openPageSession(cdp, url, viewport, reportDir) {
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  await cdp.send('Page.enable', {}, sessionId);
  await cdp.send('Runtime.enable', {}, sessionId);
  await cdp.send('Log.enable', {}, sessionId);
  await cdp.send('Network.enable', {}, sessionId);
  await setViewport(cdp, sessionId, viewport);

  const health = {
    url: sanitizeManifestUrl(url, reportDir),
    console_errors: [],
    page_exceptions: [],
    local_network_failures: [],
    external_network_warnings: [],
  };

  const reqUrls = new Map();
  cdp.on(sessionId, 'Network.requestWillBeSent', (p) => {
    if (p.requestId && p.request?.url) reqUrls.set(p.requestId, p.request.url);
  });
  cdp.on(sessionId, 'Network.loadingFailed', (p) => {
    if (p.canceled) return;
    const reqUrl = reqUrls.get(p.requestId) || '(unknown)';
    const isLocal = reqUrl.startsWith('http://127.0.0.1') || reqUrl.startsWith('file://');
    const entry = {
      url: isLocal ? sanitizeManifestUrl(reqUrl, reportDir) : reqUrl,
      type: p.type || 'unknown',
      errorText: p.errorText || 'loadingFailed',
    };
    if (isLocal) health.local_network_failures.push(entry);
    else health.external_network_warnings.push(entry);
  });
  cdp.on(sessionId, 'Runtime.exceptionThrown', (p) => {
    const d = p.exceptionDetails || {};
    health.page_exceptions.push(d.exception?.description || d.text || 'exception');
  });
  cdp.on(sessionId, 'Runtime.consoleAPICalled', (p) => {
    if (p.type === 'error') {
      health.console_errors.push((p.args || []).map((a) => a.value ?? a.description ?? a.type).join(' '));
    }
  });

  const loadWait = cdp.waitForEvent(sessionId, 'Page.loadEventFired', 25000);
  const navResult = await cdp.send('Page.navigate', { url }, sessionId);
  if (navResult.errorText) {
    loadWait.cancel();
    await closePageSession(cdp, targetId);
    const err = new Error(`Navigation failed for ${sanitizeManifestUrl(url, reportDir)}: ${navResult.errorText}`);
    err.cdpErrorText = navResult.errorText;
    throw err;
  }
  await loadWait.promise;
  await waitForAssetsAndFonts(cdp, sessionId);
  return { targetId, sessionId, health };
}

async function openPageWithTransportFallback(cdp, transportState, reportDir, relUrlPath, viewport) {
  const url = `${transportState.baseUrl}/${relUrlPath.replace(/^\/+/, '')}`;
  try {
    return await openPageSession(cdp, url, viewport, reportDir);
  } catch (err) {
    if (
      transportState.transport === 'http-loopback' &&
      (err.cdpErrorText === 'net::ERR_ACCESS_DENIED' ||
        err.cdpErrorText === 'net::ERR_CONNECTION_REFUSED' ||
        err.cdpErrorText === 'net::ERR_ADDRESS_UNREACHABLE')
    ) {
      transportState.baseUrl = pathToFileURL(reportDir).href.replace(/\/$/, '');
      transportState.transport = 'file-url-fallback';
      const fallbackUrl = `${transportState.baseUrl}/${relUrlPath.replace(/^\/+/, '')}`;
      return await openPageSession(cdp, fallbackUrl, viewport, reportDir);
    }
    throw err;
  }
}

async function closePageSession(cdp, targetId) {
  try {
    await cdp.send('Target.closeTarget', { targetId });
  } catch {
    // ignore
  }
}

async function auditImages(cdp, sessionId) {
  return evalJS(
    cdp,
    sessionId,
    `(() => {
      const imgs = Array.from(document.querySelectorAll('img')).map((img) => ({
        src: img.getAttribute('src') || '',
        ok: Boolean(img.complete && img.naturalWidth > 0),
      }));
      return { total: imgs.length, broken: imgs.filter((i) => !i.ok) };
    })()`
  );
}

async function capturePng(cdp, sessionId, outPath, baseRoot, options = {}) {
  const params = { format: 'png', fromSurface: true };
  if (options.clip) params.clip = options.clip;
  if (options.captureBeyondViewport) params.captureBeyondViewport = true;
  const { data } = await cdp.send('Page.captureScreenshot', params, sessionId, 45000);
  const buf = Buffer.from(data, 'base64');
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, buf);
  return {
    path: outPath,
    relPath: toSafeRelPath(baseRoot, outPath),
    actual_px: readPngDimensions(buf),
    file_size_bytes: buf.length,
    file_size_fmt: formatBytes(buf.length),
    sha256: sha256(buf),
  };
}

function extractPdfUris(rawLatin) {
  const uris = new Set();
  const n = rawLatin.length;
  let pos = 0;
  while (pos < n) {
    const idx = rawLatin.indexOf('/URI', pos);
    if (idx === -1) break;
    let i = idx + 4;
    let ws = 0;
    while (i < n && ws < 32 && (rawLatin[i] === ' ' || rawLatin[i] === '\t' || rawLatin[i] === '\r' || rawLatin[i] === '\n')) {
      i += 1;
      ws += 1;
    }
    if (i < n && rawLatin[i] === '(') {
      const start = i + 1;
      const closeIdx = rawLatin.indexOf(')', start);
      if (closeIdx === -1) {
        break;
      }
      if (closeIdx > start && closeIdx - start <= 2048) {
        uris.add(rawLatin.slice(start, closeIdx));
      }
      pos = closeIdx + 1;
    } else {
      pos = i;
    }
  }
  return [...uris];
}

export function inspectPdfBuffer(buf) {
  const headerOk = buf.length >= 8 && buf.subarray(0, 5).toString('ascii') === '%PDF-';
  const rawLatin = buf.toString('latin1');
  // Count PDF leaf page objects (/Type /Page but NOT /Type /Pages)
  const pageMatches = rawLatin.match(/\/Type\s{0,32}\/Page\b(?!s)/g) || [];
  const pagesCountMatches = [...rawLatin.matchAll(/\/Type\s{0,32}\/Pages\b[\s\S]{0,200}?\/Count\s{1,32}(\d+)/g)].map(
    (m) => Number(m[1])
  );
  const maxCatalogCount = pagesCountMatches.length > 0 ? Math.max(...pagesCountMatches) : null;
  const pageCount = pageMatches.length > 0 ? pageMatches.length : (maxCatalogCount ?? 0);
  const uris = extractPdfUris(rawLatin);
  return {
    pdf_header_verified: headerOk,
    page_count: pageCount,
    uris,
  };
}

async function captureExportPlates(cdp, sessionId, reportDir, exportsDir, dpr, sourceLabel) {
  const plates = await evalJS(
    cdp,
    sessionId,
    `Array.from(document.querySelectorAll('[data-export-name]')).map((el) => {
      const rect = el.getBoundingClientRect();
      return {
        name: el.getAttribute('data-export-name'),
        expectedWidth: Number(el.getAttribute('data-width')) || Math.round(rect.width),
        expectedHeight: Number(el.getAttribute('data-height')) || Math.round(rect.height),
        overflow: {
          hasHorizontalOverflow: el.scrollWidth > el.clientWidth + 1,
          hasVerticalOverflow: el.scrollHeight > el.clientHeight + 1,
        },
      };
    })`
  );

  if (!plates || plates.length === 0) {
    throw new Error(`No [data-export-name] elements found on ${sourceLabel}`);
  }

  const results = [];
  for (const plate of plates) {
    const box = await evalJS(
      cdp,
      sessionId,
      `((targetName) => {
        const el = Array.from(document.querySelectorAll('[data-export-name]')).find(
          (n) => n.getAttribute('data-export-name') === targetName
        );
        if (!el) throw new Error('Plate not found: ' + targetName);
        el.scrollIntoView({ behavior: 'instant', block: 'start', inline: 'start' });
        const r = el.getBoundingClientRect();
        return { x: r.left + window.scrollX, y: r.top + window.scrollY };
      })(${JSON.stringify(plate.name)})`
    );
    await sleep(60);

    const safeName = String(plate.name).replace(/[^a-zA-Z0-9._-]/g, '_');
    const shot = await capturePng(cdp, sessionId, path.join(exportsDir, `${safeName}.png`), reportDir, {
      captureBeyondViewport: true,
      clip: { x: box.x, y: box.y, width: plate.expectedWidth, height: plate.expectedHeight, scale: 1 },
    });

    const expectedPxW = plate.expectedWidth * dpr;
    const expectedPxH = plate.expectedHeight * dpr;
    results.push({
      name: plate.name,
      file: shot.relPath,
      expected_css_px: { width: plate.expectedWidth, height: plate.expectedHeight },
      expected_dpr_px: { width: expectedPxW, height: expectedPxH },
      actual_px: shot.actual_px,
      dpr_verified: shot.actual_px.width === expectedPxW && shot.actual_px.height === expectedPxH,
      file_size_bytes: shot.file_size_bytes,
      file_size_fmt: shot.file_size_fmt,
      sha256: shot.sha256,
      overflow_check: plate.overflow,
    });
  }
  return results;
}

async function renderCards(cdp, transportState, reportDir, exportsDir, dpr) {
  const { targetId, sessionId, health } = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'cards.html',
    { width: 1500, height: 1500, deviceScaleFactor: dpr, mobile: false }
  );

  try {
    const imgAudit = await auditImages(cdp, sessionId);
    health.images_checked = imgAudit.total;
    health.images_broken = imgAudit.broken;

    const cards = await captureExportPlates(cdp, sessionId, reportDir, exportsDir, dpr, 'cards.html');
    return { cards, health };
  } finally {
    await closePageSession(cdp, targetId);
  }
}

async function renderSlideshowPdf(cdp, transportState, reportDir, exportsDir, expectedPageCount) {
  const session = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'cards.html?mode=slideshow',
    { width: 1080, height: 1350, deviceScaleFactor: 2, mobile: false }
  );

  try {
    const imgAudit = await auditImages(cdp, session.sessionId);
    session.health.images_checked = imgAudit.total;
    session.health.images_broken = imgAudit.broken;

    const slideCount = await evalJS(
      cdp,
      session.sessionId,
      `document.querySelectorAll('[data-export-name^="carousel-"]').length || document.querySelectorAll('.plate-wrap--carousel [data-export-name]').length`
    );
    const targetPages = expectedPageCount || slideCount || 1;
    const { data } = await cdp.send(
      'Page.printToPDF',
      {
        paperWidth: 1080 / 96,
        paperHeight: 1350 / 96,
        marginTop: 0,
        marginBottom: 0,
        marginLeft: 0,
        marginRight: 0,
        printBackground: true,
        preferCSSPageSize: true,
        scale: 1,
      },
      session.sessionId,
      45000
    );
    const buf = Buffer.from(data, 'base64');
    const outPath = path.join(exportsDir, 'linkedin-slideshow.pdf');
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, buf);
    const pdfCheck = inspectPdfBuffer(buf);
    return {
      pdf: {
        file: toSafeRelPath(reportDir, outPath),
        file_size_bytes: buf.length,
        file_size_fmt: formatBytes(buf.length),
        sha256: sha256(buf),
        expected_page_count: targetPages,
        page_count: pdfCheck.page_count,
        pdf_header_verified: pdfCheck.pdf_header_verified,
        exact_page_count_verified: pdfCheck.page_count === targetPages,
        uris: pdfCheck.uris,
      },
      health: session.health,
    };
  } finally {
    await closePageSession(cdp, session.targetId);
  }
}

async function renderCorporateDeck(cdp, transportState, reportDir, exportsDir, dpr) {
  const session = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'corporate-deck.html?mode=slideshow',
    { width: 1920, height: 1080, deviceScaleFactor: dpr, mobile: false }
  );

  try {
    const imgAudit = await auditImages(cdp, session.sessionId);
    session.health.images_checked = imgAudit.total;
    session.health.images_broken = imgAudit.broken;

    const slides = await captureExportPlates(
      cdp,
      session.sessionId,
      reportDir,
      exportsDir,
      dpr,
      'corporate-deck.html'
    );

    const { data } = await cdp.send(
      'Page.printToPDF',
      {
        paperWidth: 1920 / 96,
        paperHeight: 1080 / 96,
        marginTop: 0,
        marginBottom: 0,
        marginLeft: 0,
        marginRight: 0,
        printBackground: true,
        preferCSSPageSize: true,
        scale: 1,
      },
      session.sessionId,
      45000
    );

    const buf = Buffer.from(data, 'base64');
    const outPath = path.join(exportsDir, 'corporate-deck.pdf');
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, buf);
    const pdfCheck = inspectPdfBuffer(buf);
    const targetPages = slides.length;

    return {
      slides,
      pdf: {
        file: toSafeRelPath(reportDir, outPath),
        file_size_bytes: buf.length,
        file_size_fmt: formatBytes(buf.length),
        sha256: sha256(buf),
        expected_page_count: targetPages,
        page_count: pdfCheck.page_count,
        pdf_header_verified: pdfCheck.pdf_header_verified,
        exact_page_count_verified: pdfCheck.page_count === targetPages,
        uris: pdfCheck.uris,
      },
      health: session.health,
    };
  } finally {
    await closePageSession(cdp, session.targetId);
  }
}

async function renderCorporateReportPdf(cdp, transportState, reportDir, exportsDir) {
  const session = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'index.html',
    { width: 1280, height: 900, deviceScaleFactor: 2, mobile: false }
  );

  try {
    const imgAudit = await auditImages(cdp, session.sessionId);
    session.health.images_checked = imgAudit.total;
    session.health.images_broken = imgAudit.broken;

    const { data } = await cdp.send(
      'Page.printToPDF',
      {
        paperWidth: 8.5,
        paperHeight: 11,
        marginTop: 0.45,
        marginBottom: 0.45,
        marginLeft: 0.45,
        marginRight: 0.45,
        printBackground: true,
        preferCSSPageSize: false,
      },
      session.sessionId,
      45000
    );

    const buf = Buffer.from(data, 'base64');
    const outPath = path.join(exportsDir, 'corporate-report.pdf');
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, buf);
    const pdfCheck = inspectPdfBuffer(buf);

    return {
      pdf: {
        file: toSafeRelPath(reportDir, outPath),
        file_size_bytes: buf.length,
        file_size_fmt: formatBytes(buf.length),
        sha256: sha256(buf),
        page_count: pdfCheck.page_count,
        pdf_header_verified: pdfCheck.pdf_header_verified,
        min_pages_verified: pdfCheck.page_count >= 1,
      },
      health: session.health,
    };
  } finally {
    await closePageSession(cdp, session.targetId);
  }
}

async function renderReportPreviews(cdp, transportState, reportDir, previewsDir, dpr) {
  const previews = [];

  const desktop = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'index.html',
    { width: 1440, height: 900, deviceScaleFactor: dpr, mobile: false }
  );
  try {
    const metrics = await evalJS(
      cdp,
      desktop.sessionId,
      `({
        theme: document.documentElement.dataset.theme || 'dark',
        scrollWidth: document.documentElement.scrollWidth,
        scrollHeight: document.documentElement.scrollHeight,
      })`
    );
    const imgAudit = await auditImages(cdp, desktop.sessionId);
    desktop.health.images_checked = imgAudit.total;
    desktop.health.images_broken = imgAudit.broken;
    desktop.health.desktop_1440_horizontal_overflow = metrics.scrollWidth > 1440;

    const firstTheme = metrics.theme === 'light' ? 'light' : 'dark';
    const secondTheme = firstTheme === 'light' ? 'dark' : 'light';

    const firstShot = await capturePng(
      cdp,
      desktop.sessionId,
      path.join(previewsDir, `report-${firstTheme}-1440.png`),
      reportDir
    );
    previews.push({
      name: `report-${firstTheme}-1440`,
      file: firstShot.relPath,
      actual_px: firstShot.actual_px,
      sha256: firstShot.sha256,
    });

    await evalJS(
      cdp,
      desktop.sessionId,
      `(async (targetTheme) => {
        const btn = document.getElementById('theme-toggle');
        if (btn && document.documentElement.dataset.theme !== targetTheme) btn.click();
        await new Promise((r) => setTimeout(r, 200));
      })(${JSON.stringify(secondTheme)})`
    );
    const secondShot = await capturePng(
      cdp,
      desktop.sessionId,
      path.join(previewsDir, `report-${secondTheme}-1440.png`),
      reportDir
    );
    previews.push({
      name: `report-${secondTheme}-1440`,
      file: secondShot.relPath,
      actual_px: secondShot.actual_px,
      sha256: secondShot.sha256,
    });
  } finally {
    await closePageSession(cdp, desktop.targetId);
  }

  const mobile = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'index.html',
    { width: 390, height: 844, deviceScaleFactor: dpr, mobile: true }
  );
  try {
    const mState = await evalJS(
      cdp,
      mobile.sessionId,
      `({
        theme: document.documentElement.dataset.theme || 'dark',
        scrollWidth: document.documentElement.scrollWidth,
        horizontal_overflow: document.documentElement.scrollWidth > 390,
      })`
    );
    const mImg = await auditImages(cdp, mobile.sessionId);
    mobile.health.images_checked = mImg.total;
    mobile.health.images_broken = mImg.broken;
    mobile.health.mobile_390_horizontal_overflow = mState.horizontal_overflow;
    const mobShot = await capturePng(
      cdp,
      mobile.sessionId,
      path.join(previewsDir, `report-${mState.theme === 'light' ? 'light' : 'dark'}-390.png`),
      reportDir
    );
    previews.push({
      name: `report-${mState.theme === 'light' ? 'light' : 'dark'}-390`,
      file: mobShot.relPath,
      actual_px: mobShot.actual_px,
      sha256: mobShot.sha256,
    });
  } finally {
    await closePageSession(cdp, mobile.targetId);
  }

  return { previews, health: { index_desktop: desktop.health, index_mobile: mobile.health } };
}

async function renderWrappedPreviews(cdp, transportState, reportDir, previewsDir, dpr) {
  const session = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'wrapped.html',
    { width: 1440, height: 900, deviceScaleFactor: dpr, mobile: false }
  );
  const previews = [];
  try {
    const imgAudit = await auditImages(cdp, session.sessionId);
    session.health.images_checked = imgAudit.total;
    session.health.images_broken = imgAudit.broken;

    for (const target of [
      { name: 'wrapped-slide-01', idx: 0 },
      { name: 'wrapped-slide-03-inflection', idx: 2 },
      { name: 'wrapped-slide-10-receipt', idx: 9 },
    ]) {
      await evalJS(
        cdp,
        session.sessionId,
        `(async (targetIdx) => {
          const btn = document.querySelector('button.seg-bar[data-idx="' + targetIdx + '"]');
          if (btn) btn.click();
          await new Promise((r) => setTimeout(r, 250));
        })(${JSON.stringify(target.idx)})`
      );
      const shot = await capturePng(cdp, session.sessionId, path.join(previewsDir, `${target.name}.png`), reportDir);
      previews.push({ name: target.name, file: shot.relPath, actual_px: shot.actual_px, sha256: shot.sha256 });
    }
    return { previews, health: session.health };
  } finally {
    await closePageSession(cdp, session.targetId);
  }
}

async function renderPersonalPreviews(cdp, transportState, reportDir, previewsDir, dpr) {
  const previews = [];
  const health = {};

  const journal = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'index.html',
    { width: 1440, height: 900, deviceScaleFactor: dpr, mobile: false }
  );
  try {
    const metrics = await evalJS(
      cdp,
      journal.sessionId,
      `({
        scrollWidth: document.documentElement.scrollWidth,
        bannerVisible: Boolean(document.getElementById('local-only-banner') && !document.getElementById('local-only-banner').hidden),
      })`
    );
    const imgAudit = await auditImages(cdp, journal.sessionId);
    journal.health.images_checked = imgAudit.total;
    journal.health.images_broken = imgAudit.broken;
    journal.health.desktop_1440_horizontal_overflow = metrics.scrollWidth > 1440;
    journal.health.local_only_banner_visible = metrics.bannerVisible;

    const shot = await capturePng(
      cdp,
      journal.sessionId,
      path.join(previewsDir, 'personal-journal-preview.png'),
      reportDir
    );
    previews.push({
      name: 'personal-journal-preview',
      file: shot.relPath,
      actual_px: shot.actual_px,
      file_size_bytes: shot.file_size_bytes,
      file_size_fmt: shot.file_size_fmt,
      sha256: shot.sha256,
    });
    health.personal_journal = journal.health;
  } finally {
    await closePageSession(cdp, journal.targetId);
  }

  if (fs.existsSync(path.join(reportDir, 'wrapped.html'))) {
    const wrapped = await openPageWithTransportFallback(
      cdp,
      transportState,
      reportDir,
      'wrapped.html',
      { width: 1440, height: 900, deviceScaleFactor: dpr, mobile: false }
    );
    try {
      await evalJS(
        cdp,
        wrapped.sessionId,
        `(() => {
          const pauseBtn = document.getElementById('play-pause-btn');
          if (pauseBtn && pauseBtn.textContent.trim().toLowerCase().includes('pause')) pauseBtn.click();
        })()`
      );
      const metrics = await evalJS(
        cdp,
        wrapped.sessionId,
        `({ scrollWidth: document.documentElement.scrollWidth })`
      );
      const imgAudit = await auditImages(cdp, wrapped.sessionId);
      wrapped.health.images_checked = imgAudit.total;
      wrapped.health.images_broken = imgAudit.broken;
      wrapped.health.desktop_1440_horizontal_overflow = metrics.scrollWidth > 1440;

      const shot = await capturePng(
        cdp,
        wrapped.sessionId,
        path.join(previewsDir, 'personal-wrapped-preview.png'),
        reportDir
      );
      previews.push({
        name: 'personal-wrapped-preview',
        file: shot.relPath,
        actual_px: shot.actual_px,
        file_size_bytes: shot.file_size_bytes,
        file_size_fmt: shot.file_size_fmt,
        sha256: shot.sha256,
      });
      health.personal_wrapped = wrapped.health;
    } finally {
      await closePageSession(cdp, wrapped.targetId);
    }
  }

  return { previews, health };
}

export function inspectVideoBuffer(buf) {
  if (!Buffer.isBuffer(buf) || buf.length < 16) {
    return { valid: false, container: 'unknown', size_bytes: buf?.length || 0 };
  }
  const hasFtyp = buf.subarray(4, 8).toString('ascii') === 'ftyp';
  const hasEbml = buf[0] === 0x1a && buf[1] === 0x45 && buf[2] === 0xdf && buf[3] === 0xa3;
  if (hasFtyp) return { valid: true, container: 'mp4', size_bytes: buf.length };
  if (hasEbml) return { valid: true, container: 'webm', size_bytes: buf.length };
  return { valid: false, container: 'unknown', size_bytes: buf.length };
}

function detectFfmpegBinary() {
  try {
    const res = spawnSync('ffmpeg', ['-version'], { stdio: 'ignore', timeout: 3000 });
    if (res.status === 0) return 'ffmpeg';
  } catch {
    // ignore
  }
  return null;
}

async function renderAnimatedVideo(
  cdp,
  transportState,
  serverObj,
  reportDir,
  exportsDir,
  { videoFps = null, videoDurationScale = 1.0 } = {}
) {
  const page = await openPageWithTransportFallback(
    cdp,
    transportState,
    reportDir,
    'video.html?mode=record',
    { width: 1920, height: 1080, deviceScaleFactor: 1, mobile: false }
  );

  try {
    const info = await evalJS(cdp, page.sessionId, 'window.__PACEMAKER_VIDEO_INFO__ && window.__PACEMAKER_VIDEO_INFO__()');
    if (!info || !info.width || !info.height) {
      throw new Error('video.html did not expose __PACEMAKER_VIDEO_INFO__()');
    }
    await setViewport(cdp, page.sessionId, {
      width: info.width,
      height: info.height,
      deviceScaleFactor: 1,
      mobile: false,
    });

    const fps = videoFps || info.fps || 30;
    const scale = Math.max(0.08, Math.min(1.0, Number(videoDurationScale) || 1.0));
    const posterTimeMs = Math.min(info.totalDurationMs - 100, Math.round(info.totalDurationMs * 0.22));
    await evalJS(cdp, page.sessionId, `window.__PACEMAKER_RENDER_AT__(${posterTimeMs})`);
    const posterPath = path.join(exportsDir, 'video-poster.png');
    const posterShot = await capturePng(cdp, page.sessionId, posterPath, reportDir);

    const ffmpegBin = detectFfmpegBinary();
    let videoPath;
    let encoderUsed;
    let mimeType;
    let framesRendered = 0;

    if (ffmpegBin && scale >= 0.99) {
      // Deterministic frame-by-frame stepping piped directly into ffmpeg (H.264 yuv420p +faststart)
      encoderUsed = 'ffmpeg-h264';
      mimeType = 'video/mp4';
      videoPath = path.join(exportsDir, 'linkedin-video.mp4');
      const totalFrames = Math.max(10, Math.round((info.totalDurationMs / 1000) * fps));
      const ff = spawn(ffmpegBin, [
        '-y',
        '-f', 'image2pipe',
        '-vcodec', 'mjpeg',
        '-r', String(fps),
        '-i', '-',
        '-c:v', 'libx264',
        '-preset', 'medium',
        '-crf', '20',
        '-pix_fmt', 'yuv420p',
        '-movflags', '+faststart',
        videoPath,
      ], { stdio: ['pipe', 'ignore', 'pipe'] });
      let ffErr = '';
      ff.stderr.on('data', (d) => { ffErr += d.toString(); });
      const ffDone = new Promise((resolve, reject) => {
        ff.on('error', reject);
        ff.on('exit', (code) => {
          if (code === 0) resolve();
          else reject(new Error(`ffmpeg exited ${code}: ${ffErr.slice(-300)}`));
        });
      });

      for (let f = 0; f < totalFrames; f += 1) {
        const tMs = Math.min(info.totalDurationMs - 1, (f / fps) * 1000);
        const dataUrl = await evalJS(
          cdp,
          page.sessionId,
          `(() => { window.__PACEMAKER_RENDER_AT__(${tMs}); return document.getElementById('pacemaker-video-canvas').toDataURL('image/jpeg', 0.94); })()`,
          30000
        );
        const jpgBuf = Buffer.from(dataUrl.slice(dataUrl.indexOf(',') + 1), 'base64');
        if (!ff.stdin.write(jpgBuf)) {
          await new Promise((r) => ff.stdin.once('drain', r));
        }
        framesRendered += 1;
      }
      ff.stdin.end();
      await ffDone;
    } else {
      // Zero-dependency native Chromium MediaRecorder path (MP4 H.264 / WebM VP9)
      encoderUsed = 'chromium-mediarecorder';
      const tempUploadPath = path.join(exportsDir, '.linkedin-video-upload.tmp');
      const canUpload = Boolean(serverObj && transportState.transport === 'http-loopback' && serverObj.setVideoUploadTarget);
      if (canUpload) {
        serverObj.setVideoUploadTarget(tempUploadPath);
      }
      const recordOpts = {
        fps,
        durationScale: scale,
        uploadUrl: canUpload ? `${transportState.baseUrl}/__pm_upload_video` : null,
        uploadToken: canUpload ? serverObj.uploadToken : null,
      };
      const recTimeout = Math.max(45000, Math.round(info.totalDurationMs * scale) + 35000);
      const rec = await evalJS(
        cdp,
        page.sessionId,
        `window.__PACEMAKER_RECORD_VIDEO__(${JSON.stringify(recordOpts)})`,
        recTimeout
      );
      mimeType = rec.mimeType || 'video/mp4';
      framesRendered = Number(rec.framesRendered || 0);
      const ext = rec.ext === 'webm' ? 'webm' : 'mp4';
      videoPath = path.join(exportsDir, `linkedin-video.${ext}`);

      if (canUpload && rec.uploaded) {
        fs.renameSync(tempUploadPath, videoPath);
      } else if (rec.base64) {
        fs.writeFileSync(videoPath, Buffer.from(rec.base64, 'base64'));
      } else {
        throw new Error('Video recorder returned neither upload confirmation nor base64 payload');
      }
    }

    const buf = fs.readFileSync(videoPath);
    const check = inspectVideoBuffer(buf);
    return {
      video: {
        file: toSafeRelPath(reportDir, videoPath),
        poster: posterShot.relPath,
        container: check.container,
        container_verified: check.valid,
        mime_type: mimeType,
        encoder: encoderUsed,
        width: info.width,
        height: info.height,
        fps,
        duration_ms: info.totalDurationMs,
        frames_rendered: framesRendered,
        source: info.source,
        seed: info.seed,
        palette_id: info.paletteId,
        backdrop: info.backdrop,
        choreography: info.choreography,
        file_size_bytes: buf.length,
        file_size_fmt: formatBytes(buf.length),
        sha256: sha256(buf),
      },
      health: page.health,
    };
  } finally {
    await closePageSession(cdp, page.targetId);
  }
}

export async function runExports({
  reportDir,
  outDir,
  dpr = 2,
  style = 'auto',
  chrome = null,
  includeSlideshow = false,
  includeVideo = false,
  forcePrivateVideo = false,
  videoFps = null,
  videoDurationScale = 1.0,
}) {
  if (!VALID_STYLES.includes(style)) {
    throw new Error(`Invalid style "${style}". Expected one of: ${VALID_STYLES.join(', ')}`);
  }

  const reportMeta = detectReportMeta(reportDir, style);
  const resolvedStyle = reportMeta.style;
  const exportsDir = outDir || path.join(reportDir, 'exports');
  const previewsDir = path.join(exportsDir, 'previews');
  const manifestPath = path.join(exportsDir, 'export_manifest.json');
  fs.mkdirSync(exportsDir, { recursive: true });
  fs.mkdirSync(previewsDir, { recursive: true });

  const browserInfo = resolveBrowserBinary(chrome);
  const tmpBase = process.env.CREW_TMP_DIR || os.tmpdir();
  fs.mkdirSync(tmpBase, { recursive: true });
  const userDataDir = fs.mkdtempSync(path.join(tmpBase, 'pacemaker-export-chrome-'));

  let serverObj = null;
  let cdp = null;
  let cleanupPromise = null;

  // Memoized cleanup safe against concurrent SIGINT/SIGTERM + finally
  const cleanup = () => {
    if (!cleanupPromise) {
      cleanupPromise = (async () => {
        if (cdp) {
          await cdp.close();
          cdp = null;
        }
        if (serverObj?.server) {
          await new Promise((resolve) => serverObj.server.close(resolve));
          serverObj = null;
        }
        try {
          fs.rmSync(userDataDir, { recursive: true, force: true });
        } catch {
          // ignore
        }
      })();
    }
    return cleanupPromise;
  };

  const onSignal = async (sig) => {
    console.error(`[render_exports] Caught ${sig}, cleaning up...`);
    await cleanup();
    process.exit(130);
  };
  process.once('SIGINT', () => onSignal('SIGINT'));
  process.once('SIGTERM', () => onSignal('SIGTERM'));

  try {
    const transportState = { baseUrl: '', transport: '' };
    try {
      serverObj = await startStaticServer(reportDir);
      transportState.baseUrl = serverObj.baseUrl;
      transportState.transport = serverObj.transport;
    } catch (err) {
      if (err && (err.code === 'EPERM' || err.code === 'EACCES')) {
        transportState.baseUrl = pathToFileURL(reportDir).href.replace(/\/$/, '');
        transportState.transport = 'file-url-fallback';
      } else {
        throw err;
      }
    }

    cdp = launchBrowser(browserInfo, userDataDir);
    const versionInfo = await cdp.send('Browser.getVersion');

    let cards = [];
    let corporateSlides = [];
    let previews = [];
    let linkedinSlideshowPdf = null;
    let linkedinSlideshowSkippedReason = null;
    let linkedinVideo = null;
    let linkedinVideoSkippedReason = null;
    let corporateDeckPdf = null;
    let corporateReportPdf = null;
    const allHealth = {};

    const slideshowBlockedByPrivacy =
      (resolvedStyle === 'personal' || reportMeta.public_share_safe === false) && !includeSlideshow;

    if (resolvedStyle === 'social') {
      const cardRun = await renderCards(cdp, transportState, reportDir, exportsDir, dpr);
      cards = cardRun.cards;
      allHealth.cards = cardRun.health;

      if (slideshowBlockedByPrivacy) {
        linkedinSlideshowSkippedReason =
          'skipped: report is marked public_share_safe=false (re-run with --style social --privacy strict or pass --include-slideshow)';
        console.warn(`[render_exports] ${linkedinSlideshowSkippedReason}`);
      } else {
        const carouselCount = cards.filter((c) => String(c.name || '').startsWith('carousel-')).length;
        const portraitCount = carouselCount > 0
          ? carouselCount
          : cards.filter((c) => c.expected_css_px?.width === 1080 && c.expected_css_px?.height === 1350).length;

        const pdfRun = await renderSlideshowPdf(cdp, transportState, reportDir, exportsDir, portraitCount);
        linkedinSlideshowPdf = pdfRun.pdf;
        allHealth.slideshow_pdf = pdfRun.health;
      }

      if (fs.existsSync(path.join(reportDir, 'index.html'))) {
        const reportRun = await renderReportPreviews(cdp, transportState, reportDir, previewsDir, dpr);
        previews.push(...reportRun.previews);
        allHealth.index_desktop = reportRun.health.index_desktop;
        allHealth.index_mobile = reportRun.health.index_mobile;
      }
      if (fs.existsSync(path.join(reportDir, 'wrapped.html'))) {
        const wrappedRun = await renderWrappedPreviews(cdp, transportState, reportDir, previewsDir, dpr);
        previews.push(...wrappedRun.previews);
        allHealth.wrapped = wrappedRun.health;
      }
    } else if (resolvedStyle === 'corporate') {
      if (fs.existsSync(path.join(reportDir, 'corporate-deck.html'))) {
        const deckRun = await renderCorporateDeck(cdp, transportState, reportDir, exportsDir, dpr);
        corporateSlides = deckRun.slides;
        corporateDeckPdf = deckRun.pdf;
        allHealth.corporate_deck = deckRun.health;
      }
      if (fs.existsSync(path.join(reportDir, 'index.html'))) {
        const corpReportRun = await renderCorporateReportPdf(cdp, transportState, reportDir, exportsDir);
        corporateReportPdf = corpReportRun.pdf;
        allHealth.corporate_report_pdf = corpReportRun.health;

        const reportRun = await renderReportPreviews(cdp, transportState, reportDir, previewsDir, dpr);
        previews.push(...reportRun.previews);
        allHealth.index_desktop = reportRun.health.index_desktop;
        allHealth.index_mobile = reportRun.health.index_mobile;
      }
      if (includeSlideshow && fs.existsSync(path.join(reportDir, 'cards.html'))) {
        const cardRun = await renderCards(cdp, transportState, reportDir, exportsDir, dpr);
        cards = cardRun.cards;
        allHealth.cards = cardRun.health;
        const carouselCount = cards.filter((c) => String(c.name || '').startsWith('carousel-')).length;
        const portraitCount = carouselCount > 0
          ? carouselCount
          : cards.filter((c) => c.expected_css_px?.width === 1080 && c.expected_css_px?.height === 1350).length;
        const pdfRun = await renderSlideshowPdf(cdp, transportState, reportDir, exportsDir, portraitCount);
        linkedinSlideshowPdf = pdfRun.pdf;
        allHealth.slideshow_pdf = pdfRun.health;
      }
    } else if (resolvedStyle === 'personal') {
      const personalRun = await renderPersonalPreviews(cdp, transportState, reportDir, previewsDir, dpr);
      previews.push(...personalRun.previews);
      Object.assign(allHealth, personalRun.health);

      if (slideshowBlockedByPrivacy) {
        linkedinSlideshowSkippedReason =
          reportMeta.public_share_safe === false
            ? 'skipped: report is marked public_share_safe=false (re-run with --style social --privacy strict or pass --include-slideshow)'
            : 'skipped: personal style omits linkedin-slideshow.pdf by default (pass --include-slideshow to force)';
        console.warn(`[render_exports] ${linkedinSlideshowSkippedReason}`);
      } else if (includeSlideshow && fs.existsSync(path.join(reportDir, 'cards.html'))) {
        const cardRun = await renderCards(cdp, transportState, reportDir, exportsDir, dpr);
        cards = cardRun.cards;
        allHealth.cards = cardRun.health;
        const carouselCount = cards.filter((c) => String(c.name || '').startsWith('carousel-')).length;
        const portraitCount = carouselCount > 0
          ? carouselCount
          : cards.filter((c) => c.expected_css_px?.width === 1080 && c.expected_css_px?.height === 1350).length;
        const pdfRun = await renderSlideshowPdf(cdp, transportState, reportDir, exportsDir, portraitCount);
        linkedinSlideshowPdf = pdfRun.pdf;
        allHealth.slideshow_pdf = pdfRun.health;
      }
    }

    if (includeVideo) {
      const videoBlockedByPrivacy = reportMeta.public_share_safe === false && !forcePrivateVideo;
      if (videoBlockedByPrivacy) {
        linkedinVideoSkippedReason =
          'skipped: report is marked public_share_safe=false (re-run with --privacy strict or pass --force-private-video)';
        console.warn(`[render_exports] ${linkedinVideoSkippedReason}`);
      } else if (fs.existsSync(path.join(reportDir, 'video.html'))) {
        const videoRun = await renderAnimatedVideo(
          cdp,
          transportState,
          serverObj,
          reportDir,
          exportsDir,
          { videoFps, videoDurationScale }
        );
        linkedinVideo = videoRun.video;
        allHealth.linkedin_video = videoRun.health;
      } else {
        linkedinVideoSkippedReason = 'skipped: video.html not found in report directory';
      }
    }

    const totalConsoleErrors = Object.values(allHealth).reduce(
      (sum, h) => sum + (h.console_errors?.length || 0) + (h.page_exceptions?.length || 0),
      0
    );
    const totalBrokenImages = Object.values(allHealth).reduce(
      (sum, h) => sum + (h.images_broken?.length || 0),
      0
    );
    const totalLocalNetFailures = Object.values(allHealth).reduce(
      (sum, h) => sum + (h.local_network_failures?.length || 0),
      0
    );

    const allExportedPlates = [...cards, ...corporateSlides];
    const allPlatesDprValid = allExportedPlates.every((c) => c.dpr_verified);
    const plateOverflows = allExportedPlates.filter(
      (c) => c.overflow_check.hasHorizontalOverflow || c.overflow_check.hasVerticalOverflow
    );

    const hasDesktopOverflow = Object.values(allHealth).some((h) => Boolean(h.desktop_1440_horizontal_overflow));
    const hasMobileOverflow = Object.values(allHealth).some((h) => Boolean(h.mobile_390_horizontal_overflow));

    const linkedinPdfValid = linkedinSlideshowPdf
      ? Boolean(linkedinSlideshowPdf.pdf_header_verified && linkedinSlideshowPdf.exact_page_count_verified)
      : true;
    const linkedinVideoValid = linkedinVideo
      ? Boolean(linkedinVideo.container_verified && linkedinVideo.file_size_bytes > 1024)
      : true;
    const corporateDeckPdfValid = corporateDeckPdf
      ? Boolean(corporateDeckPdf.pdf_header_verified && corporateDeckPdf.exact_page_count_verified)
      : true;
    const corporateReportPdfValid = corporateReportPdf
      ? Boolean(corporateReportPdf.pdf_header_verified && corporateReportPdf.min_pages_verified)
      : true;

    const status =
      allPlatesDprValid &&
      linkedinPdfValid &&
      linkedinVideoValid &&
      corporateDeckPdfValid &&
      corporateReportPdfValid &&
      plateOverflows.length === 0 &&
      !hasDesktopOverflow &&
      !hasMobileOverflow &&
      totalConsoleErrors === 0 &&
      totalBrokenImages === 0 &&
      totalLocalNetFailures === 0
        ? 'PASS'
        : 'FAIL';

    const manifest = {
      generated_at_utc: new Date().toISOString(),
      node_version: process.version,
      browser_product: versionInfo.product || 'unknown',
      transport: transportState.transport,
      style: resolvedStyle,
      public_share_safe: reportMeta.public_share_safe,
      dpr,
      cards,
      corporate_slides: corporateSlides,
      linkedin_slideshow_pdf: linkedinSlideshowPdf,
      linkedin_video: linkedinVideo,
      corporate_deck_pdf: corporateDeckPdf,
      corporate_report_pdf: corporateReportPdf,
      previews,
      health: allHealth,
      summary: {
        style: resolvedStyle,
        public_share_safe: reportMeta.public_share_safe,
        cards_count: cards.length,
        corporate_slides_count: corporateSlides.length,
        previews_count: previews.length,
        all_cards_2x_dpr_verified: allPlatesDprValid,
        linkedin_slideshow_pdf_verified: linkedinSlideshowPdf ? linkedinPdfValid : null,
        linkedin_slideshow_pdf_pages: linkedinSlideshowPdf ? linkedinSlideshowPdf.page_count : 0,
        linkedin_slideshow_pdf_skipped_reason: linkedinSlideshowSkippedReason,
        linkedin_video_verified: linkedinVideo ? linkedinVideoValid : null,
        linkedin_video_file: linkedinVideo ? linkedinVideo.file : null,
        linkedin_video_container: linkedinVideo ? linkedinVideo.container : null,
        linkedin_video_skipped_reason: linkedinVideoSkippedReason,
        corporate_deck_pdf_verified: corporateDeckPdf ? corporateDeckPdfValid : null,
        corporate_deck_pdf_pages: corporateDeckPdf ? corporateDeckPdf.page_count : 0,
        corporate_report_pdf_verified: corporateReportPdf ? corporateReportPdfValid : null,
        corporate_report_pdf_pages: corporateReportPdf ? corporateReportPdf.page_count : 0,
        card_overflow_count: plateOverflows.length,
        desktop_horizontal_overflow: hasDesktopOverflow,
        mobile_390_horizontal_overflow: hasMobileOverflow,
        console_errors_and_exceptions: totalConsoleErrors,
        broken_images: totalBrokenImages,
        local_network_failures: totalLocalNetFailures,
        status,
      },
    };

    fs.writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
    return { manifest, manifestPath };
  } finally {
    await cleanup();
  }
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === path.resolve(new URL(import.meta.url).pathname);
if (isMain) {
  let opts;
  try {
    opts = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(err.message);
    process.exit(2);
  }
  if (opts.help || !opts.reportDir) {
    console.log(
      'Usage: node engine/render_exports.mjs --report-dir <dir> [--out-dir <dir>] [--dpr 2] [--style auto|social|corporate|personal] [--chrome <path>] [--include-slideshow] [--include-video] [--force-private-video] [--video-fps 30] [--video-duration-scale 1.0]'
    );
    process.exit(opts.help ? 0 : 2);
  }
  runExports(opts)
    .then(({ manifest, manifestPath }) => {
      console.log(
        JSON.stringify(
          {
            status: manifest.summary.status,
            style: manifest.style,
            public_share_safe: manifest.public_share_safe,
            transport: manifest.transport,
            manifestPath: toSafeRelPath(opts.reportDir, manifestPath),
            ...manifest.summary,
          },
          null,
          2
        )
      );
      if (manifest.summary.status !== 'PASS') process.exitCode = 1;
    })
    .catch((err) => {
      console.error(`[render_exports] FATAL: ${err.stack || err.message}`);
      process.exit(1);
    });
}
