// Use Chrome's local DevTools pipe (no debug port) to load the fixed internal extension
// on each launch. Unpacked installs over CDP are not retained by branded Chrome.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { spawn } = require('node:child_process');
const [bin, dir, ...browserArgs] = process.argv.slice(2);
const manifest = JSON.parse(fs.readFileSync(path.join(dir, 'manifest.json'), 'utf8').replace(/^﻿/, ''));
if (manifest.version !== '1.2.1' || manifest.action?.default_popup !== 'popup.html')
  throw Error('Invalid original collector package');
const id = createHash('sha256').update(Buffer.from(manifest.key, 'base64')).digest('hex')
  .slice(0, 32).replace(/[0-9a-f]/g, c => 'abcdefghijklmnop'[parseInt(c, 16)]);
const profile = browserArgs.find(a => a.startsWith('--user-data-dir='))?.split('=').slice(1).join('=');
if (!profile) throw Error('A dedicated browser profile is required');
let landing = browserArgs.at(-1);
if (/^(?:https?:\/\/|chrome-extension:\/\/|about:blank$)/.test(landing)) browserArgs.pop();
else landing = 'about:blank';
if (landing.startsWith('chrome-extension://') && !landing.startsWith('chrome-extension://' + id + '/'))
  throw Error('Unexpected extension');
const ready = path.join(profile, '.prism-collector-ready');
const pidIsLauncher = () => {
  try {
    const pid = fs.readFileSync(ready, 'utf8').trim();
    return /^\d+$/.test(pid) && fs.readFileSync('/proc/' + pid + '/cmdline', 'utf8')
      .split('\0').includes(__filename);
  } catch { return false; }
};
if (pidIsLauncher()) {
  // Chrome's profile singleton forwards the new tab to our already prepared browser.
  const reuse = spawn(bin, [...browserArgs, landing], { stdio: 'inherit' });
  reuse.once('exit', code => { process.exitCode = code ?? 1; });
} else {
  fs.rmSync(ready, { force: true });
  const chrome = spawn(bin, [...browserArgs, '--remote-debugging-pipe', '--enable-unsafe-extension-debugging', 'about:blank'],
    { stdio: ['ignore', 'inherit', 'inherit', 'pipe', 'pipe'] });
  let buf = '', seq = 0;
  const pending = new Map();
  const failure = error => {
    for (const { reject, timer } of pending.values()) { clearTimeout(timer); reject(error); }
    pending.clear();
  };
  chrome.stdio[3].on('error', failure);
  chrome.stdio[4].on('data', chunk => {
    buf += chunk.toString();
    let i;
    while ((i = buf.indexOf('\0')) !== -1) {
      const message = JSON.parse(buf.slice(0, i)); buf = buf.slice(i + 1);
      const p = pending.get(message.id);
      if (!p) continue;
      pending.delete(message.id); clearTimeout(p.timer);
      if (message.error) p.reject(Error(message.error.message)); else p.resolve(message.result);
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    const timer = setTimeout(() => { pending.delete(id); reject(Error(method + ' timed out')); }, 8000);
    pending.set(id, { resolve, reject, timer });
    chrome.stdio[3].write(JSON.stringify({ id, method, params }) + '\0');
  });
  const terminate = () => chrome.kill('SIGTERM');
  process.once('SIGTERM', terminate);
  process.once('SIGINT', terminate);
  chrome.once('exit', code => {
    failure(Error('Chrome exited before collector initialization'));
    if (pidIsLauncher()) fs.rmSync(ready, { force: true });
    if (code) process.exitCode = code;
  });
  (async () => {
    const result = await send('Extensions.loadUnpacked', { path: dir });
    if (result.id !== id) throw Error('The loaded extension does not match its pinned ID');
    if (landing !== 'about:blank') await send('Target.createTarget', { url: landing });
    fs.writeFileSync(ready, String(process.pid), { flag: 'wx', mode: 0o600 });
    console.log('Original collector v1.2.1 loaded');
  })().catch(error => {
    console.error('Collector initialization failed: ' + error.message);
    process.exitCode = 1;
    terminate();
  });
}
