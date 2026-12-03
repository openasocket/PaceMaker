#!/usr/bin/env node
/**
 * PaceMaker — Portable, Zero-Dependency Node.js + Chrome DevTools Protocol (CDP)
 * 2x DPR Visual Card & Verification Preview Exporter.
 *
 * Usage:
 *   node engine/render_exports.mjs --report-dir <dir> --out-dir <dir> [--dpr 2]
 *
 * Hardening guarantees:
 *   - Sibling-prefix-safe path traversal containment in the loopback HTTP server
 *   - Malformed percent-encoding guarded with try/catch -> 400 Bad Request
 *   - Memoized async cleanup() safe against concurrent SIGINT/SIGTERM + finally
 *   - JSON.stringify-escaped runtime expressions in evalJS (zero selector injection)
 *   - Exits non-zero on 2x DPR mismatch, card overflow, desktop/mobile horizontal overflow,
 *     broken images, console errors, page exceptions, or local network failures
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { pathToFileURL } from 'node:url';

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
  const opts = { reportDir: null, outDir: null, dpr: 2, help: false };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--help' || a === '-h') opts.help = true;
    else if (a === '--report-dir' && argv[i + 1]) opts.reportDir = path.resolve(argv[++i]);
    else if (a.startsWith('--report-dir=')) opts.reportDir = path.resolve(a.slice('--report-dir='.length));
    else if (a === '--out-dir' && argv[i + 1]) opts.outDir = path.resolve(argv[++i]);
    else if (a.startsWith('--out-dir=')) opts.outDir = path.resolve(a.slice('--out-dir='.length));
    else if (a === '--dpr' && argv[i + 1]) opts.dpr = Math.max(1, Math.min(4, Number(argv[++i]) || 2));
    else if (a.startsWith('--dpr=')) opts.dpr = Math.max(1, Math.min(4, Number(a.slice('--dpr='.length)) || 2));
    else throw new Error(`Unknown option: ${a}`);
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

function findPlaywrightBinaries() {
  const candidates = [];
  const cacheDirs = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    path.join(os.homedir(), 'Library', 'Caches', 'ms-playwright'),
    path.join(os.homedir(), '.cache', 'ms-playwright'),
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

function resolveBrowserBinary() {
  if (process.env.CHROME_BIN) {
    if (!fs.existsSync(process.env.CHROME_BIN)) {
      throw new Error(`CHROME_BIN does not exist: ${process.env.CHROME_BIN}`);
    }
    return {
      path: process.env.CHROME_BIN,
      isHeadlessShell: path.basename(process.env.CHROME_BIN).includes('headless-shell'),
    };
  }

  const systemCandidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
  ].map((p) => ({ path: p, isHeadlessShell: false }));

  for (const cand of [...systemCandidates, ...findPlaywrightBinaries()]) {
    if (fs.existsSync(cand.path)) return cand;
  }

  throw new Error('No Chrome/Chromium binary found. Set CHROME_BIN or install Google Chrome / Playwright Chromium.');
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
      if (text) this.stderrLines.push(text);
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

function launchBrowser(browserInfo, userDataDir) {
  const args = [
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
    '--force-color-profile=srgb',
    '--font-render-hinting=none',
    '--window-size=1440,900',
    'about:blank',
  ];
  const child = spawn(browserInfo.path, args, {
    stdio: ['ignore', 'pipe', 'pipe', 'pipe', 'pipe'],
    env: { ...process.env, HOME: userDataDir },
  });
  return new PipeCDPClient(child, child.stdio[3], child.stdio[4]);
}

async function setViewport(cdp, sessionId, { width, height, deviceScaleFactor, mobile = false }) {
  await cdp.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor, mobile }, sessionId);
}

async function evalJS(cdp, sessionId, expression) {
  const res = await cdp.send(
    'Runtime.evaluate',
    { expression, awaitPromise: true, returnByValue: true },
    sessionId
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

async function openPageSession(cdp, url, viewport) {
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  await cdp.send('Page.enable', {}, sessionId);
  await cdp.send('Runtime.enable', {}, sessionId);
  await cdp.send('Log.enable', {}, sessionId);
  await cdp.send('Network.enable', {}, sessionId);
  await setViewport(cdp, sessionId, viewport);

  const health = {
    url,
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
    const entry = { url: reqUrl, type: p.type || 'unknown', errorText: p.errorText || 'loadingFailed' };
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
    const err = new Error(`Navigation failed for ${url}: ${navResult.errorText}`);
    err.cdpErrorText = navResult.errorText;
    throw err;
  }
  await loadWait.promise;
  await waitForAssetsAndFonts(cdp, sessionId);
  return { targetId, sessionId, health };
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
    relPath: path.relative(baseRoot, outPath),
    actual_px: readPngDimensions(buf),
    file_size_bytes: buf.length,
    file_size_fmt: formatBytes(buf.length),
    sha256: sha256(buf),
  };
}

async function renderCards(cdp, baseUrl, reportDir, exportsDir, dpr) {
  const url = `${baseUrl}/cards.html`;
  const { targetId, sessionId, health } = await openPageSession(cdp, url, {
    width: 1500,
    height: 1500,
    deviceScaleFactor: dpr,
    mobile: false,
  });

  try {
    const imgAudit = await auditImages(cdp, sessionId);
    health.images_checked = imgAudit.total;
    health.images_broken = imgAudit.broken;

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
      throw new Error(`No [data-export-name] elements found on ${url}`);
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
    return { cards: results, health };
  } finally {
    await closePageSession(cdp, targetId);
  }
}

async function renderReportPreviews(cdp, baseUrl, reportDir, previewsDir, dpr) {
  const url = `${baseUrl}/index.html`;
  const previews = [];

  const desktop = await openPageSession(cdp, url, { width: 1440, height: 900, deviceScaleFactor: dpr, mobile: false });
  try {
    const metrics = await evalJS(
      cdp,
      desktop.sessionId,
      `({
        theme: document.documentElement.dataset.theme || '',
        scrollWidth: document.documentElement.scrollWidth,
        scrollHeight: document.documentElement.scrollHeight,
      })`
    );
    const imgAudit = await auditImages(cdp, desktop.sessionId);
    desktop.health.images_checked = imgAudit.total;
    desktop.health.images_broken = imgAudit.broken;
    desktop.health.desktop_1440_horizontal_overflow = metrics.scrollWidth > 1440;

    const darkShot = await capturePng(cdp, desktop.sessionId, path.join(previewsDir, 'report-dark-1440.png'), reportDir);
    previews.push({ name: 'report-dark-1440', file: darkShot.relPath, actual_px: darkShot.actual_px, sha256: darkShot.sha256 });

    await evalJS(
      cdp,
      desktop.sessionId,
      `(async () => {
        const btn = document.getElementById('theme-toggle');
        if (btn && document.documentElement.dataset.theme !== 'light') btn.click();
        await new Promise((r) => setTimeout(r, 200));
      })()`
    );
    const lightShot = await capturePng(cdp, desktop.sessionId, path.join(previewsDir, 'report-light-1440.png'), reportDir);
    previews.push({ name: 'report-light-1440', file: lightShot.relPath, actual_px: lightShot.actual_px, sha256: lightShot.sha256 });
  } finally {
    await closePageSession(cdp, desktop.targetId);
  }

  const mobile = await openPageSession(cdp, url, { width: 390, height: 844, deviceScaleFactor: dpr, mobile: true });
  try {
    const mState = await evalJS(
      cdp,
      mobile.sessionId,
      `({
        scrollWidth: document.documentElement.scrollWidth,
        horizontal_overflow: document.documentElement.scrollWidth > 390,
      })`
    );
    const mImg = await auditImages(cdp, mobile.sessionId);
    mobile.health.images_checked = mImg.total;
    mobile.health.images_broken = mImg.broken;
    mobile.health.mobile_390_horizontal_overflow = mState.horizontal_overflow;
    const mobShot = await capturePng(cdp, mobile.sessionId, path.join(previewsDir, 'report-dark-390.png'), reportDir);
    previews.push({ name: 'report-dark-390', file: mobShot.relPath, actual_px: mobShot.actual_px, sha256: mobShot.sha256 });
  } finally {
    await closePageSession(cdp, mobile.targetId);
  }

  return { previews, health: { index_desktop: desktop.health, index_mobile: mobile.health } };
}

async function renderWrappedPreviews(cdp, baseUrl, reportDir, previewsDir, dpr) {
  const url = `${baseUrl}/wrapped.html`;
  const session = await openPageSession(cdp, url, { width: 1440, height: 900, deviceScaleFactor: dpr, mobile: false });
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

export function inspectPdfBuffer(buf) {
  const headerOk = buf.length >= 8 && buf.subarray(0, 5).toString('ascii') === '%PDF-';
  const rawLatin = buf.toString('latin1');
  // Count PDF page objects (/Type /Page but NOT /Type /Pages)
  const pageMatches = rawLatin.match(/\/Type\s*\/Page\b(?!s)/g) || [];
  return {
    pdf_header_verified: headerOk,
    page_count: pageMatches.length,
  };
}

async function renderSlideshowPdf(cdp, baseUrl, reportDir, exportsDir, expectedPageCount) {
  const url = `${baseUrl}/cards.html?mode=slideshow`;
  const session = await openPageSession(cdp, url, {
    width: 1080,
    height: 1350,
    deviceScaleFactor: 2,
    mobile: false,
  });

  try {
    const slideCount = await evalJS(
      cdp,
      session.sessionId,
      `document.querySelectorAll('.plate-wrap--carousel [data-export-name]').length`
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
        file: path.relative(reportDir, outPath),
        file_size_bytes: buf.length,
        file_size_fmt: formatBytes(buf.length),
        sha256: sha256(buf),
        expected_page_count: targetPages,
        page_count: pdfCheck.page_count,
        pdf_header_verified: pdfCheck.pdf_header_verified,
        exact_page_count_verified: pdfCheck.page_count === targetPages,
      },
      health: session.health,
    };
  } finally {
    await closePageSession(cdp, session.targetId);
  }
}

export async function runExports({ reportDir, outDir, dpr = 2 }) {
  const exportsDir = outDir || path.join(reportDir, 'exports');
  const previewsDir = path.join(exportsDir, 'previews');
  const manifestPath = path.join(exportsDir, 'export_manifest.json');
  fs.mkdirSync(exportsDir, { recursive: true });
  fs.mkdirSync(previewsDir, { recursive: true });

  const browserInfo = resolveBrowserBinary();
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
    let baseUrl = '';
    let transport = '';
    try {
      serverObj = await startStaticServer(reportDir);
      baseUrl = serverObj.baseUrl;
      transport = serverObj.transport;
    } catch (err) {
      if (err && (err.code === 'EPERM' || err.code === 'EACCES')) {
        baseUrl = pathToFileURL(reportDir).href.replace(/\/$/, '');
        transport = 'file-url-fallback';
      } else {
        throw err;
      }
    }

    cdp = launchBrowser(browserInfo, userDataDir);
    const versionInfo = await cdp.send('Browser.getVersion');

    let cardRun;
    try {
      cardRun = await renderCards(cdp, baseUrl, reportDir, exportsDir, dpr);
    } catch (err) {
      if (
        transport === 'http-loopback' &&
        (err.cdpErrorText === 'net::ERR_ACCESS_DENIED' ||
          err.cdpErrorText === 'net::ERR_CONNECTION_REFUSED' ||
          err.cdpErrorText === 'net::ERR_ADDRESS_UNREACHABLE')
      ) {
        baseUrl = pathToFileURL(reportDir).href.replace(/\/$/, '');
        transport = 'file-url-fallback';
        cardRun = await renderCards(cdp, baseUrl, reportDir, exportsDir, dpr);
      } else {
        throw err;
      }
    }

    const portraitCount = cardRun.cards.filter(
      (c) => c.expected_css_px?.width === 1080 && c.expected_css_px?.height === 1350
    ).length;
    const pdfRun = await renderSlideshowPdf(cdp, baseUrl, reportDir, exportsDir, portraitCount);
    const reportRun = await renderReportPreviews(cdp, baseUrl, reportDir, previewsDir, dpr);
    const wrappedRun = await renderWrappedPreviews(cdp, baseUrl, reportDir, previewsDir, dpr);

    const allHealth = {
      cards: cardRun.health,
      slideshow_pdf: pdfRun.health,
      index_desktop: reportRun.health.index_desktop,
      index_mobile: reportRun.health.index_mobile,
      wrapped: wrappedRun.health,
    };

    const totalConsoleErrors = Object.values(allHealth).reduce(
      (sum, h) => sum + h.console_errors.length + h.page_exceptions.length,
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
    const allCardsDprValid = cardRun.cards.every((c) => c.dpr_verified);
    const cardOverflows = cardRun.cards.filter(
      (c) => c.overflow_check.hasHorizontalOverflow || c.overflow_check.hasVerticalOverflow
    );
    const hasDesktopOverflow = Boolean(allHealth.index_desktop.desktop_1440_horizontal_overflow);
    const hasMobileOverflow = Boolean(allHealth.index_mobile.mobile_390_horizontal_overflow);
    const pdfValid = Boolean(pdfRun.pdf.pdf_header_verified && pdfRun.pdf.exact_page_count_verified);

    const status =
      allCardsDprValid &&
      pdfValid &&
      cardOverflows.length === 0 &&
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
      transport,
      dpr,
      cards: cardRun.cards,
      linkedin_slideshow_pdf: pdfRun.pdf,
      previews: [...reportRun.previews, ...wrappedRun.previews],
      health: allHealth,
      summary: {
        cards_count: cardRun.cards.length,
        previews_count: reportRun.previews.length + wrappedRun.previews.length,
        all_cards_2x_dpr_verified: allCardsDprValid,
        linkedin_slideshow_pdf_verified: pdfValid,
        linkedin_slideshow_pdf_pages: pdfRun.pdf.page_count,
        card_overflow_count: cardOverflows.length,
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
    console.log('Usage: node engine/render_exports.mjs --report-dir <dir> [--out-dir <dir>] [--dpr 2]');
    process.exit(opts.help ? 0 : 2);
  }
  runExports(opts)
    .then(({ manifest, manifestPath }) => {
      console.log(`PaceMaker Export Pipeline: ${manifest.summary.status} (${manifest.summary.cards_count} cards, ${manifest.summary.previews_count} previews) -> ${manifestPath}`);
      if (manifest.summary.status !== 'PASS') process.exitCode = 1;
    })
    .catch((err) => {
      console.error(`[render_exports] FATAL: ${err.stack || err.message}`);
      process.exit(1);
    });
}
