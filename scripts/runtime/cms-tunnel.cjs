// The public connector is a separate PM2 process; it forwards the password-protected application gateway.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { download, run } = require('./ensure-runtime.cjs');
const { locations, readJson, writeJson, runtimeMode } = require('./cms-gateway.cjs');
async function main() {
  const dirs = locations(); const config = readJson(path.join(dirs.cms, 'config.json'));
  if (!config.publicEnabled) return;
  // 网关是免密模式（无 auth.json 也自动发放会话），不再用密码存在与否阻断隧道；
  // 只有显式要求密码（config.passwordRequired）时才强制先设密码。
  if (config.passwordRequired && !readJson(path.join(dirs.cms, 'auth.json')).hash) {
    throw new Error('Configure a CMS password before enabling public access');
  }
  const binary = path.join(dirs.data, 'bin', process.platform === 'win32' ? 'cloudflared.exe' : 'cloudflared');
  if (!fs.existsSync(binary)) {
    const assetName = { 'win32-x64': 'cloudflared-windows-amd64.exe', 'darwin-x64': 'cloudflared-darwin-amd64.tgz',
      'darwin-arm64': 'cloudflared-darwin-arm64.tgz', 'linux-x64': 'cloudflared-linux-amd64', 'linux-arm64': 'cloudflared-linux-arm64' }[`${process.platform}-${process.arch}`];
    if (!assetName) throw new Error('Unsupported Cloudflare connector platform');
    const response = await fetch('https://api.github.com/repos/cloudflare/cloudflared/releases/latest', { signal: AbortSignal.timeout(30000) });
    if (!response.ok) throw new Error(`Connector release lookup failed: ${response.status}`);
    const asset = (await response.json()).assets.find(asset => asset.name === assetName);
    if (!asset?.digest?.startsWith('sha256:')) throw new Error('Connector release has no verified SHA256 digest');
    const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'prism-cms-tunnel-'));
    try {
      const file = path.join(temp, assetName);
      const mirrors = (process.env.PRISM_GITHUB_MIRRORS || '').split('|').filter(Boolean).map(prefix => prefix + asset.browser_download_url);
      await download([...mirrors, asset.browser_download_url, asset.url], file, asset.digest.slice(7));
      let executable = file;
      if (assetName.endsWith('.tgz')) { await run('tar', ['-xzf', file, '-C', temp, 'cloudflared']); executable = path.join(temp, 'cloudflared'); }
      fs.mkdirSync(path.dirname(binary), { recursive: true }); fs.copyFileSync(executable, binary); fs.chmodSync(binary, 0o755);
    } finally { fs.rmSync(temp, { recursive: true, force: true }); }
  }
  const stateFile = path.join(dirs.cms, 'public.json');
  writeJson(stateFile, { url: null, mode: runtimeMode(), pid: process.pid });
  // An empty dedicated config prevents an unrelated user's Cloudflare config from taking over.
  const emptyConfig = path.join(dirs.cms, 'cloudflared.yml'); fs.writeFileSync(emptyConfig, '{}\n');
  // Cloudflare 的 quick tunnel 分配对同一出口 IP 有速率限制，失败时返回 429 直接退出；
  // 这里按退避重试，避免 UI 永远停在「隧道启动中」。
  const startOnce = () => new Promise(resolve => {
    const child = spawn(binary, ['tunnel', '--config', emptyConfig, '--no-autoupdate', '--url', `http://127.0.0.1:${process.env.PRISM_CMS_PORT || 8441}`, '--protocol', 'http2'],
      { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
    let url = null;
    const report = chunk => {
      const text = chunk.toString(); const match = text.match(/https:\/\/[a-z0-9-]+\.trycloudflare\.com\b/);
      if (match && !url) {
        url = match[0];
        writeJson(stateFile, { url, mode: runtimeMode(), pid: process.pid, temporary: true, updatedAt: new Date().toISOString() });
      }
      process.stdout.write(text);
    };
    child.stdout.on('data', report); child.stderr.on('data', report);
    const stop = () => { child.kill(); resolve({ url, stopped: true }); };
    for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, stop);
    child.once('error', error => { console.error(error.message); resolve({ url, code: 1 }); });
    child.once('exit', code => resolve({ url, code: code ?? 1 }));
  });
  const clear = () => { if (readJson(stateFile).pid === process.pid) writeJson(stateFile, { url: null, mode: runtimeMode() }); };
  for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => { clear(); setTimeout(() => process.exit(0), 500); });
  const attempts = Math.max(1, Number(process.env.PRISM_TUNNEL_ATTEMPTS || 8));
  for (let attempt = 1; attempt <= attempts; attempt++) {
    const result = await startOnce();
    if (result.stopped) return;
    if (result.url) { process.exitCode = 0; return; }
    if (attempt === attempts) { clear(); console.error(`public tunnel gave up after ${attempts} attempts`); process.exitCode = 1; return; }
    const wait = Math.min(30000, 5000 * attempt);
    console.error(`public tunnel attempt ${attempt} failed (exit ${result.code}), retrying in ${Math.round(wait / 1000)}s`);
    await new Promise(done => setTimeout(done, wait));
  }
}
if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1; });
