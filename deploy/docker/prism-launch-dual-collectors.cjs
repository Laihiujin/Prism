// Dual-extension Chrome launcher for Prism virtual desktops (shared desktop & Hermes bots).
// Loads BOTH extensions side-by-side in the same Google Chrome instance over DevTools pipe:
//   1. Original Prism/Miaoda collector v1.2.1 (untouched, pinned ID preserved)
//   2. Independent Prism Creator Collector v1.3.0 (syncs to Prism Official Data Hub)
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');

const argv = process.argv.slice(2);
const bin = argv[0];
const extCsv = argv[1] || '';
const browserArgs = argv.slice(2);

if (!bin) throw new Error('Chrome binary path is required');
const extDirs = extCsv
  .split(',')
  .map((s) => s.trim())
  .filter((dir) => dir && fs.existsSync(path.join(dir, 'manifest.json')));

const profile = browserArgs.find((a) => a.startsWith('--user-data-dir='))?.split('=').slice(1).join('=');
if (!profile) throw new Error('A dedicated --user-data-dir is required');

let landing = browserArgs.at(-1);
if (landing && /^(?:https?:\/\/|chrome:\/\/|chrome-extension:\/\/|about:blank$)/.test(landing)) {
  browserArgs.pop();
} else {
  landing = 'chrome://newtab/';
}

const ready = path.join(profile, '.prism-dual-collector-ready');
const pidIsLauncher = () => {
  try {
    const pid = fs.readFileSync(ready, 'utf8').trim();
    return /^\d+$/.test(pid) && fs.readFileSync('/proc/' + pid + '/cmdline', 'utf8').split('\0').includes(__filename);
  } catch {
    return false;
  }
};

if (pidIsLauncher()) {
  const reuse = spawn(bin, [...browserArgs, landing], { stdio: 'inherit' });
  reuse.once('exit', (code) => {
    process.exitCode = code ?? 1;
  });
} else {
  fs.rmSync(ready, { force: true });
  // Use loopback ephemeral DevTools WebSocket instead of --remote-debugging-pipe:
  // under Rosetta (Apple Silicon Linux containers), inherited pipe FDs 3/4 do not
  // reliably pass through to the x86_64 Chrome binary.
  const chrome = spawn(
    bin,
    [...browserArgs, '--remote-debugging-port=0', '--enable-unsafe-extension-debugging', 'about:blank'],
    { stdio: ['ignore', 'inherit', 'pipe'] },
  );

  const sendTimeoutMs = Number(process.env.PRISM_DUAL_COLLECTOR_TIMEOUT_MS || 45000);
  const pending = new Map();
  let seq = 0;
  let ws = null;
  let started = false;

  const failAll = (err) => {
    for (const { reject, timer } of pending.values()) {
      clearTimeout(timer);
      reject(err);
    }
    pending.clear();
  };

  const terminate = () => chrome.kill('SIGTERM');
  process.once('SIGTERM', terminate);
  process.once('SIGINT', terminate);
  chrome.once('exit', (code) => {
    failAll(new Error('Chrome exited'));
    try {
      ws?.close();
    } catch {}
    if (pidIsLauncher()) fs.rmSync(ready, { force: true });
    if (code) process.exitCode = code;
  });

  (async () => {
    const wsUrl = await new Promise((resolve, reject) => {
      let stderrBuf = '';
      const timer = setTimeout(() => {
        reject(new Error('Timed out waiting for DevTools WebSocket URL'));
      }, sendTimeoutMs);
      chrome.once('exit', () => {
        clearTimeout(timer);
        reject(new Error('Chrome exited before DevTools WebSocket was ready'));
      });
      chrome.stderr.on('data', (chunk) => {
        process.stderr.write(chunk);
        if (started) return;
        stderrBuf += chunk.toString();
        const m = stderrBuf.match(/DevTools listening on (ws:\/\/\S+)/);
        if (m) {
          started = true;
          clearTimeout(timer);
          resolve(m[1]);
        }
        if (stderrBuf.length > 16384) {
          stderrBuf = stderrBuf.slice(-4096);
        }
      });
    });

    ws = new WebSocket(wsUrl);
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('DevTools WebSocket open timed out')), sendTimeoutMs);
      ws.addEventListener('open', () => {
        clearTimeout(timer);
        resolve();
      }, { once: true });
      ws.addEventListener('error', (err) => {
        clearTimeout(timer);
        reject(new Error('DevTools WebSocket error: ' + (err?.message || err?.type || 'unknown')));
      }, { once: true });
    });

    ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(String(ev.data));
      const item = pending.get(msg.id);
      if (!item) return;
      pending.delete(msg.id);
      clearTimeout(item.timer);
      if (msg.error) item.reject(new Error(msg.error.message));
      else item.resolve(msg.result);
    });

    const send = (method, params = {}) =>
      new Promise((resolve, reject) => {
        const id = ++seq;
        const timer = setTimeout(() => {
          pending.delete(id);
          reject(new Error(method + ' timed out'));
        }, sendTimeoutMs);
        pending.set(id, { resolve, reject, timer });
        ws.send(JSON.stringify({ id, method, params }));
      });

    const loaded = [];
    for (const dir of extDirs) {
      const res = await send('Extensions.loadUnpacked', { path: dir });
      loaded.push(`${path.basename(dir)}=${res.id}`);
    }
    if (landing && landing !== 'about:blank') {
      await send('Target.createTarget', { url: landing });
    }
    ws.close();
    fs.writeFileSync(ready, String(process.pid), { flag: 'wx', mode: 0o600 });
    console.log('Dual extensions loaded: ' + loaded.join(', '));
  })().catch((err) => {
    console.error('Dual extension launch failed: ' + err.message);
    process.exitCode = 1;
    terminate();
  });
}
