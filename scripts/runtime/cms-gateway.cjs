// Password boundary for the entire application, with CMS access controls at /cms.
const http = require('node:http');
const https = require('node:https');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { promisify } = require('node:util');
const scrypt = promisify(crypto.scrypt);
const SESSION_MS = 2 * 60 * 60 * 1000;
function runtimeMode(env = process.env) { return env.PRISM_RUNTIME_MODE === 'production' ? 'production' : 'development'; }
function locations(env = process.env) {
  const root = env.PRISM_APP_ROOT || path.resolve(__dirname, '../..');
  const data = env.PRISM_RUNTIME_DATA_DIR || path.join(root, 'runtime-data');
  return { root, data, cms: path.join(data, 'cms') };
}
async function passwordHash(password, salt = crypto.randomBytes(24).toString('hex')) {
  if (typeof password !== 'string' || password.length < 6 || password.length > 128) throw new Error('密码长度须为 6–128 个字符');
  return { salt, hash: (await scrypt(password, salt, 64)).toString('hex') };
}
async function passwordMatches(password, saved) {
  if (!saved?.hash || typeof password !== 'string' || password.length > 128) return false;
  const actual = await scrypt(password, saved.salt, 64);
  const expected = Buffer.from(saved.hash, 'hex');
  return actual.length === expected.length && crypto.timingSafeEqual(actual, expected);
}
function readJson(file, fallback = {}) { try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return fallback; } }
function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file + '.tmp', JSON.stringify(value, null, 2), { mode: 0o600 });
  fs.renameSync(file + '.tmp', file);
}
async function setPassword(cms, password) { writeJson(path.join(cms, 'auth.json'), await passwordHash(password)); }
function createGateway(options = {}) {
  const env = options.env || process.env;
  const dirs = locations(env);
  fs.mkdirSync(dirs.cms, { recursive: true });
  const configFile = path.join(dirs.cms, 'config.json');
  const workspaceAuthFile = path.join(dirs.cms, 'workspace-auth.json');
  let config = {
    securityReminder: true,
    publicEnabled: false,
    workspaceLoginEnabled: false,
    disabledWorkspaces: [],
    ...readJson(configFile),
  };
  const sessions = new Map(); const attempts = new Map(); let globalAttempts = [];
  const frontend = new URL(options.frontend || env.PRISM_FRONTEND_URL || `http://127.0.0.1:${env.PRISM_FRONTEND_PORT || 3000}`);
  const internalProxies = [
    { prefix: '/_vnc/shared', target: new URL(env.PRISM_VNC_SHARED_URL || 'http://desktop:6080'), strip: true },
    { prefix: '/_vnc/bot-1', target: new URL(env.PRISM_VNC_BOT1_URL || 'http://hermes-bot-1:6080'), strip: true, upstreamOrigin: 'http://127.0.0.1:16181' },
    { prefix: '/_vnc/bot-2', target: new URL(env.PRISM_VNC_BOT2_URL || 'http://hermes-bot-2:6080'), strip: true, upstreamOrigin: 'http://127.0.0.1:16182' },
    { prefix: '/_vnc/bot-3', target: new URL(env.PRISM_VNC_BOT3_URL || 'http://hermes-bot-3:6080'), strip: true, upstreamOrigin: 'http://127.0.0.1:16183' },
    { prefix: '/_vnc/bot-4', target: new URL(env.PRISM_VNC_BOT4_URL || 'http://hermes-bot-4:6080'), strip: true, upstreamOrigin: 'http://127.0.0.1:16184' },
    { prefix: '/hermes-dashboard', target: new URL(env.PRISM_HERMES_DASHBOARD_INTERNAL_URL || 'http://hermes-dashboard:9119'), strip: true, hermesDashboard: true },
    { prefix: '/_hermes-webui', target: new URL(env.PRISM_HERMES_WEBUI_INTERNAL_URL || 'http://hermes-webui:9131'), strip: true },
  ];
  const matchInternalProxy = rawUrl => {
    const qIdx = rawUrl.indexOf('?');
    const pathname = qIdx >= 0 ? rawUrl.slice(0, qIdx) : rawUrl;
    const search = qIdx >= 0 ? rawUrl.slice(qIdx) : '';
    for (const rule of internalProxies) {
      if (pathname === rule.prefix || pathname.startsWith(rule.prefix + '/')) {
        const rest = pathname.slice(rule.prefix.length) || '/';
        return { rule, upstreamPath: rest + search, restPathname: rest };
      }
    }
    return null;
  };
  // 来源校验：浏览器请求经 Next 反代到达网关时，req.headers.host 是上游地址（cms:8441），
  // 真实来源在 x-forwarded-host。两种场景都要放行：
  //  - 直连网关：Origin === host
  //  - 经 Next 反代：Origin === x-forwarded-host（无该头视为直连）
  const allowedHosts = req => {
    const hosts = new Set();
    if (req.headers.host) hosts.add(req.headers.host);
    if (req.headers['x-forwarded-host']) String(req.headers['x-forwarded-host']).split(',').forEach(v => hosts.add(v.trim()));
    let origins = [];
    try { origins = [new URL(req.headers.origin).host]; } catch {}
    return origins.some(o => hosts.has(o));
  };
  const proxyHeaders = req => {
    const headers = { ...req.headers, host: frontend.host };
    delete headers['x-cms-csrf'];
    if (headers.cookie) headers.cookie = headers.cookie.split(';').filter(value => !value.trim().startsWith('prism_cms_session=')).join(';');
    if (headers.origin) headers.origin = frontend.origin;
    if (headers.referer) { try { const url = new URL(headers.referer); headers.referer = frontend.origin + url.pathname + url.search; } catch { delete headers.referer; } }
    headers['x-forwarded-host'] = frontend.host;
    headers['x-forwarded-proto'] = frontend.protocol.slice(0, -1);
    return headers;
  };
  const proxyToTarget = (req, res, target, upstreamPath, rule) => {
    res.setHeader('X-Frame-Options', 'SAMEORIGIN');
    res.removeHeader('Content-Security-Policy');
    const headers = { ...req.headers, host: target.host };
    delete headers['x-cms-csrf'];
    if (headers.cookie) {
      headers.cookie = headers.cookie.split(';').filter(value => !value.trim().startsWith('prism_cms_session=')).join(';');
      if (!headers.cookie) delete headers.cookie;
    }
    headers['x-forwarded-host'] = req.headers['x-forwarded-host'] || req.headers.host || target.host;
    headers['x-forwarded-proto'] = req.headers['x-forwarded-proto'] || 'https';
    if (rule?.prefix) headers['x-forwarded-prefix'] = rule.prefix;
    if (headers.origin) headers.origin = rule?.upstreamOrigin || target.origin;
    if (headers.referer) headers.referer = target.origin + '/';

    // Hermes Dashboard standalone /login page has two root-relative fetch/redirect paths
    if (rule?.hermesDashboard && req.method === 'GET' && (upstreamPath === '/login' || upstreamPath.startsWith('/login?'))) {
      const upstream = (target.protocol === 'https:' ? https : http).request({
        protocol: target.protocol, hostname: target.hostname, port: target.port,
        path: upstreamPath, method: 'GET', headers,
      }, incoming => {
        const chunks = [];
        incoming.on('data', c => chunks.push(c));
        incoming.on('end', () => {
          const ct = String(incoming.headers['content-type'] || '');
          if (incoming.statusCode === 200 && ct.includes('text/html')) {
            const html = Buffer.concat(chunks).toString('utf8')
              .replace("fetch('/auth/password-login'", `fetch('${rule.prefix}/auth/password-login'`)
              .replace("window.location.assign((data && data.next) || '/');", `window.location.assign('${rule.prefix}');`);
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', 'X-Frame-Options': 'SAMEORIGIN' });
            return res.end(html);
          }
          for (const [key, value] of Object.entries(incoming.headers)) {
            if (!['connection', 'keep-alive', 'transfer-encoding', 'cache-control', 'content-length'].includes(key) && value !== undefined) res.setHeader(key, value);
          }
          res.statusCode = incoming.statusCode || 502;
          res.end(Buffer.concat(chunks));
        });
      });
      upstream.on('error', () => { if (!res.headersSent) res.writeHead(502, { 'Content-Type': 'text/plain; charset=utf-8' }); res.end('服务暂时不可用'); });
      upstream.end();
      return;
    }

    const upstream = (target.protocol === 'https:' ? https : http).request({
      protocol: target.protocol, hostname: target.hostname, port: target.port,
      path: upstreamPath, method: req.method, headers,
    }, incoming => {
      for (const [key, value] of Object.entries(incoming.headers)) {
        if (!['connection', 'keep-alive', 'transfer-encoding', 'cache-control', 'x-frame-options', 'content-security-policy'].includes(key) && value !== undefined) {
          res.setHeader(key, value);
        }
      }
      const location = incoming.headers.location;
      if (location) {
        if (location.startsWith(target.origin)) {
          res.setHeader('Location', rule.prefix + (location.slice(target.origin.length) || '/'));
        } else if (location.startsWith('/') && !location.startsWith(rule.prefix + '/') && location !== rule.prefix) {
          res.setHeader('Location', rule.prefix + location);
        }
      }
      res.statusCode = incoming.statusCode || 502;
      incoming.pipe(res);
    });
    upstream.on('error', () => { if (!res.headersSent) res.writeHead(502, { 'Content-Type': 'text/plain; charset=utf-8' }); res.end('内部桌面/服务暂时不可用'); });
    res.once('close', () => upstream.destroy());
    req.pipe(upstream);
  };
  const proxy = (req, res) => {
    res.setHeader('X-Frame-Options', 'SAMEORIGIN');
    res.removeHeader('Content-Security-Policy'); // Next renders its own scripts and styles.
    const upstream = (frontend.protocol === 'https:' ? https : http).request({ protocol: frontend.protocol,
      hostname: frontend.hostname, port: frontend.port, path: req.url, method: req.method, headers: proxyHeaders(req) }, incoming => {
      for (const [key, value] of Object.entries(incoming.headers)) {
        if (!['connection', 'keep-alive', 'transfer-encoding', 'cache-control'].includes(key) && value !== undefined) res.setHeader(key, value);
      }
      const location = incoming.headers.location;
      if (location?.startsWith(frontend.origin)) res.setHeader('Location', location.slice(frontend.origin.length) || '/');
      res.statusCode = incoming.statusCode || 502;
      incoming.pipe(res);
    });
    upstream.on('error', () => { if (!res.headersSent) res.writeHead(502, { 'Content-Type': 'text/plain; charset=utf-8' }); res.end('应用暂时不可用，请稍后重试'); });
    res.once('close', () => upstream.destroy());
    req.pipe(upstream);
  };
  // Anonymous media reads target the backend directly: those routes already
  // live on the API process, and the frontend hop only adds a rewrite.
  const backendOrigin = new URL(options.backend || env.PRISM_BACKEND_URL || 'http://127.0.0.1:7000');
  const backendRequestJson = (method, apiPath, payload) => new Promise((resolve, reject) => {
    const bodyText = payload !== undefined ? JSON.stringify(payload) : null;
    const headers = { Accept: 'application/json' };
    if (bodyText !== null) {
      headers['Content-Type'] = 'application/json';
      headers['Content-Length'] = Buffer.byteLength(bodyText);
    }
    const req = (backendOrigin.protocol === 'https:' ? https : http).request({
      protocol: backendOrigin.protocol,
      hostname: backendOrigin.hostname,
      port: backendOrigin.port,
      path: apiPath,
      method,
      headers,
      timeout: 5000,
    }, incoming => {
      let raw = '';
      incoming.on('data', chunk => { raw += chunk; });
      incoming.on('end', () => {
        try {
          resolve({ status: incoming.statusCode || 500, data: JSON.parse(raw || '{}') });
        } catch {
          resolve({ status: incoming.statusCode || 500, data: {} });
        }
      });
    });
    req.on('timeout', () => { req.destroy(new Error('backend timeout')); });
    req.on('error', reject);
    if (bodyText !== null) req.write(bodyText);
    req.end();
  });
  const fetchWorkspacesFromBackend = async () => {
    const fallback = { active: 'default', running: 'default', workspaces: [{ id: 'default', name: '默认工作区', description: '', accounts: 0 }] };
    try {
      const { status, data } = await backendRequestJson('GET', '/api/v1/workspaces');
      if (status >= 200 && status < 300 && Array.isArray(data.workspaces) && data.workspaces.length > 0) {
        return {
          active: String(data.active || data.current_process || 'default'),
          running: String(data.current_process || data.active || 'default'),
          workspaces: data.workspaces.map(w => ({
            id: String(w.id),
            name: String(w.name || w.id),
            description: String(w.description || ''),
            accounts: Number(w.accounts || 0),
            in_use: Boolean(w.in_use || w.id === data.current_process),
          })),
        };
      }
    } catch { /* fallback */ }
    return fallback;
  };
  const readWorkspaceAuth = () => {
    const raw = readJson(workspaceAuthFile, {});
    return raw && typeof raw.workspaces === 'object' && raw.workspaces ? raw : { workspaces: {} };
  };
  const verifyWorkspacePassword = async (workspaceId, password) => {
    const wsAuth = readWorkspaceAuth();
    const specific = workspaceId && wsAuth.workspaces[workspaceId];
    if (specific && specific.hash) return passwordMatches(password, specific);
    const defaultAuth = readJson(path.join(dirs.cms, 'auth.json'));
    if (defaultAuth && defaultAuth.hash) return passwordMatches(password, defaultAuth);
    return false;
  };
  const proxyToBackend = (req, res) => {
    const upstream = (backendOrigin.protocol === 'https:' ? https : http).request({
      protocol: backendOrigin.protocol, hostname: backendOrigin.hostname, port: backendOrigin.port,
      path: req.url, method: req.method,
      headers: { ...req.headers, host: backendOrigin.host }
    }, incoming => {
      for (const [key, value] of Object.entries(incoming.headers)) {
        if (!['connection', 'keep-alive', 'transfer-encoding'].includes(key) && value !== undefined) res.setHeader(key, value);
      }
      res.statusCode = incoming.statusCode || 502;
      incoming.pipe(res);
    });
    upstream.on('error', () => { if (!res.headersSent) res.writeHead(502, { 'Content-Type': 'text/plain; charset=utf-8' }); res.end('下载服务暂时不可用，请稍后重试'); });
    res.once('close', () => upstream.destroy());
    req.pipe(upstream);
  };
  const audit = event => fs.appendFileSync(path.join(dirs.cms, 'security.jsonl'), JSON.stringify({ at: new Date().toISOString(), event }) + '\n');
  // Anonymous public entry for video/image downloads only.
  // Exactly one route is exposed: the file-response download endpoint. Every
  // JSON data endpoint (detail/parse/id lookups), the account store, publishing,
  // settings and uploads still require a CMS session.
  const ANONYMOUS_MEDIA = [
    /^\/api\/v1\/douyin-tiktok\/api\/download\/?$/
  ];
  const anonymousMediaAllowed = (pathname, method) =>
    ['GET', 'HEAD'].includes(method) && ANONYMOUS_MEDIA.some(pattern => pattern.test(pathname));
  const sessionFor = req => {
    const cookie = String(req.headers.cookie || '').split(';').map(value => value.trim()).find(value => value.startsWith('prism_cms_session='));
    const token = cookie?.slice('prism_cms_session='.length);
    const session = token && sessions.get(token);
    if (session && session.expires > Date.now()) return session;
    if (token) sessions.delete(token);
    return null;
  };
  const body = async req => {
    let text = '';
    const timer = setTimeout(() => req.destroy(), 20000);
    try { for await (const chunk of req) { text += chunk; if (Buffer.byteLength(text) > 8192) throw Object.assign(new Error('请求过大'), { status: 413 }); } }
    finally { clearTimeout(timer); }
    return String(req.headers['content-type'] || '').includes('application/json') ? JSON.parse(text || '{}') : Object.fromEntries(new URLSearchParams(text));
  };
  const tunnelPidFile = path.join(dirs.cms, 'tunnel.pid');
  const spawnTunnel = () => {
    const { spawn } = require('node:child_process');
    const log = fs.openSync(path.join(dirs.cms, 'tunnel.log'), 'a');
    const child = spawn(process.execPath, [path.join(__dirname, 'cms-tunnel.cjs')],
      { detached: true, stdio: ['ignore', log, log], windowsHide: true });
    child.unref();
    fs.writeFileSync(tunnelPidFile, String(child.pid));
    return child.pid;
  };
  const stopTunnel = () => {
    try { process.kill(Number(fs.readFileSync(tunnelPidFile, 'utf8')), 'SIGTERM'); } catch { /* 已退出 */ }
    try { fs.unlinkSync(tunnelPidFile); } catch { /* 无残留 */ }
  };
  const tunnel = options.tunnel || (async enabled => {
    if (!enabled) {
      stopTunnel();
      try {
        const pm2 = require(path.join(dirs.root, 'node_modules/pm2'));
        await new Promise((resolve, reject) => pm2.connect(error => error ? reject(error) : resolve()));
        const apps = await new Promise((resolve, reject) => pm2.list((error, list) => error ? reject(error) : resolve(list)));
        const existing = apps.find(app => app.name === 'prism-cms-tunnel');
        if (existing) await new Promise((resolve, reject) => pm2.stop(existing.pm_id, error => error ? reject(error) : resolve()));
        pm2.disconnect();
      } catch { /* pm2 不可用时忽略 */ }
      return;
    }
    // PM2 在容器里常因守护进程/pid 命名空间失效而显示 online 却不拉起子进程，
    // 直接以分离子进程启动，pid 落到 cms/tunnel.pid，关闭时可精确回收。
    spawnTunnel();
  });
  const server = http.createServer(async (req, res) => {
    config = { ...config, ...readJson(configFile) };
    const nonce = crypto.randomBytes(18).toString('base64');
    res.setHeader('Cache-Control', 'no-store'); res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'no-referrer'); res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('Permissions-Policy', 'camera=(), microphone=(), geolocation=()');
    if (req.headers['x-forwarded-proto'] === 'https') res.setHeader('Strict-Transport-Security', 'max-age=31536000');
    res.setHeader('Content-Security-Policy', `default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`);
    const json = (code, value) => { res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' }); res.end(JSON.stringify(value)); };
    const redirect = target => { res.writeHead(303, { Location: target }); res.end(); };
    try {
      const reqUrl = new URL(req.url, 'http://localhost');
      const pathname = reqUrl.pathname;
      if (!['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'].includes(req.method)) return json(405, { error: 'Method not allowed' });
      let session = sessionFor(req);
      const isPublicAuthRoute = (
        pathname === '/login' ||
        pathname === '/auth/login' ||
        pathname === '/auth/logout' ||
        pathname === '/auth/setup' ||
        pathname === '/api/auth/workspaces' ||
        pathname === '/api/auth/session'
      );
      if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method)) {
        if (!allowedHosts(req)) return json(403, { error: '来源验证失败' });
        if (session && (pathname.startsWith('/api/cms/') || pathname.startsWith('/auth/')) && !isPublicAuthRoute && req.headers['x-cms-csrf'] !== session.csrf) {
          return json(403, { error: '请求验证失败，请刷新页面' });
        }
      }
      if (pathname === '/api/auth/session' && req.method === 'GET') {
        return json(200, {
          workspaceLoginEnabled: Boolean(config.workspaceLoginEnabled),
          authenticated: Boolean(session),
          workspaceId: session?.workspaceId || null,
          disabledWorkspaces: Array.isArray(config.disabledWorkspaces) ? config.disabledWorkspaces : [],
        });
      }
      if (pathname === '/api/auth/workspaces' && req.method === 'GET') {
        const wsData = await fetchWorkspacesFromBackend();
        const disabled = new Set(Array.isArray(config.disabledWorkspaces) ? config.disabledWorkspaces : []);
        const visible = wsData.workspaces.filter(w => !disabled.has(w.id));
        const wsAuth = readWorkspaceAuth();
        return json(200, {
          workspaceLoginEnabled: Boolean(config.workspaceLoginEnabled),
          active: wsData.running,
          workspaces: visible.map(w => ({
            id: w.id,
            name: w.name,
            description: w.description,
            accounts: w.accounts,
            hasPassword: Boolean(wsAuth.workspaces[w.id]?.hash),
          })),
        });
      }
      if (req.method === 'GET' && pathname === '/login') {
        if (!config.workspaceLoginEnabled && reqUrl.searchParams.get('switch') !== '1') {
          return redirect('/cms');
        }
        const modeLabel = runtimeMode(env) === 'production' ? '生产模式 · 工作区入口' : '本地工作台 · 工作区入口';
        const html = fs.readFileSync(path.join(__dirname, 'cms-login.html'), 'utf8')
          .replaceAll('__NONCE__', nonce)
          .replaceAll('__MODE__', modeLabel);
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
        return res.end(html);
      }
      // 当管理员开启「工作区登录隔离」时，未登录请求拦截到 /login（放行白名单与匿名媒体下载）
      if (config.workspaceLoginEnabled && !session && !isPublicAuthRoute && !anonymousMediaAllowed(pathname, req.method)) {
        if (pathname.startsWith('/api/')) return json(401, { error: '请先选择工作区并登录' });
        return redirect('/login');
      }
      // 未开启工作区登录隔离时，保持本地免密模式：自动发放两小时会话（写操作仍校验 CSRF）
      if (!session && !config.workspaceLoginEnabled) {
        const now2 = Date.now();
        for (const [key, value] of sessions) if (value.expires <= now2) sessions.delete(key);
        if (sessions.size >= 1000) return json(503, { error: '会话数量已达上限' });
        const token = crypto.randomBytes(32).toString('base64url');
        session = { csrf: crypto.randomBytes(24).toString('hex'), expires: now2 + SESSION_MS };
        sessions.set(token, session);
        const secure = req.headers['x-forwarded-proto'] === 'https';
        res.setHeader('Set-Cookie', `prism_cms_session=${token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=7200${secure ? '; Secure' : ''}`);
      }
      if (pathname === '/auth/setup' && req.method === 'POST') {
        const localHost = /^(localhost|127\.0\.0\.1)(:\d+)?$/.test(req.headers.host || '') && !req.headers['cf-connecting-ip'];
        // 只允许本机、且尚未设置过密码时初始化；publicEnabled 不能作为拦截条件，
        // 否则先开公网再设密码会永久卡死（隧道要求 auth.json 存在才启动）。
        if (!localHost || readJson(path.join(dirs.cms, 'auth.json')).hash) return json(403, { error: '仅允许在未初始化的本机入口设置密码' });
        await setPassword(dirs.cms, (await body(req)).password); audit('password_initialized');
        return json(200, { success: true });
      }
      if (pathname === '/auth/login' && req.method === 'POST') {
        const ip = String(req.headers['cf-connecting-ip'] || req.socket.remoteAddress || 'unknown');
        const now = Date.now(); const recent = (attempts.get(ip) || []).filter(time => now - time < 900000);
        globalAttempts = globalAttempts.filter(time => now - time < 900000);
        // 广域暴力破解防护保留（防被当成公开入口刷），但阈值放宽到 100 次；
        // 单 IP 不再累计失败次数：本地/内网自用时输错密码不锁人。
        if (globalAttempts.length >= 100) { audit('login_rate_limited'); return json(429, { error: '尝试过多，请稍后重试' }); }
        if (attempts.size >= 10000) attempts.clear();
        const data = await body(req);
        const workspaceId = typeof data.workspaceId === 'string' ? data.workspaceId.trim() : '';
        const disabled = new Set(Array.isArray(config.disabledWorkspaces) ? config.disabledWorkspaces : []);
        if (workspaceId && disabled.has(workspaceId)) {
          audit('login_workspace_disabled');
          return json(403, { error: '该工作区已在管理后台关闭，请联系管理员开启' });
        }
        if (!await verifyWorkspacePassword(workspaceId, data.password)) {
          // 仅记录，不用于拒绝：下一次仍可立即重试
          attempts.set(ip, [...recent, now]); globalAttempts.push(now);
          audit('login_failed');
          return json(401, { error: '密码错误或尚未配置访问密码' });
        }
        attempts.delete(ip);
        for (const [key, value] of sessions) if (value.expires <= now) sessions.delete(key);
        if (sessions.size >= 1000) return json(503, { error: '会话数量已达上限' });
        const token = crypto.randomBytes(32).toString('base64url');
        sessions.set(token, { csrf: crypto.randomBytes(24).toString('hex'), expires: now + SESSION_MS, workspaceId: workspaceId || null });
        const secure = req.headers['x-forwarded-proto'] === 'https';
        res.setHeader('Set-Cookie', `prism_cms_session=${token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=7200${secure ? '; Secure' : ''}`);
        let switched = false;
        if (workspaceId) {
          try {
            const wsInfo = await fetchWorkspacesFromBackend();
            if (wsInfo.running !== workspaceId && wsInfo.workspaces.some(w => w.id === workspaceId)) {
              await backendRequestJson('POST', '/api/v1/workspaces/activate', { id: workspaceId });
              switched = true;
            }
          } catch { /* ignore activation error on login */ }
        }
        audit('login_success'); return json(200, { success: true, workspaceId: workspaceId || null, switched });
      }
      if (pathname === '/auth/logout' && req.method === 'POST') {
        for (const [token, value] of sessions) if (value === session) sessions.delete(token);
        res.setHeader('Set-Cookie', 'prism_cms_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0');
        return json(200, { success: true });
      }
      if (pathname === '/cms' && req.method === 'GET') {
        const html = fs.readFileSync(path.join(__dirname, 'cms-admin.html'), 'utf8').replaceAll('__NONCE__', nonce);
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(html);
      }
      if (pathname === '/api/cms/status' && req.method === 'GET') {
        const publicState = readJson(path.join(dirs.cms, 'public.json'));
        let publicUrl = null;
        if (config.publicEnabled && typeof publicState.url === 'string') {
          try {
            const url = new URL(publicState.url);
            const pid = Number(publicState.pid);
            // The first-party connector writes its PID and clears the URL on stop.
            // A restored configuration flag alone is not a live tunnel.
            if (url.protocol === 'https:' && Number.isInteger(pid) && pid > 0) {
              process.kill(pid, 0);
              publicUrl = url.href;
            }
          } catch { /* Missing, invalid or stale connector state. */ }
        }
        return json(200, { mode: runtimeMode(env), csrf: session.csrf, securityReminder: config.securityReminder,
          publicEnabled: Boolean(publicUrl), publicConfigured: Boolean(config.publicEnabled), publicUrl,
          workspaceLoginEnabled: Boolean(config.workspaceLoginEnabled) });
      }
      if (pathname === '/api/cms/workspaces' && req.method === 'GET') {
        const wsData = await fetchWorkspacesFromBackend();
        const disabled = new Set(Array.isArray(config.disabledWorkspaces) ? config.disabledWorkspaces : []);
        const wsAuth = readWorkspaceAuth();
        return json(200, {
          workspaceLoginEnabled: Boolean(config.workspaceLoginEnabled),
          active: wsData.running,
          workspaces: wsData.workspaces.map(w => ({
            ...w,
            enabled: !disabled.has(w.id),
            hasPassword: Boolean(wsAuth.workspaces[w.id]?.hash),
          })),
        });
      }
      if (pathname === '/api/cms/workspaces/config' && req.method === 'PUT') {
        const data = await body(req);
        const next = { ...config };
        if (typeof data.workspaceLoginEnabled === 'boolean') next.workspaceLoginEnabled = data.workspaceLoginEnabled;
        if (Array.isArray(data.disabledWorkspaces)) {
          next.disabledWorkspaces = [...new Set(data.disabledWorkspaces.map(v => String(v).trim()).filter(Boolean))];
        }
        writeJson(configFile, next);
        config = next;
        audit('workspace_settings_changed');
        return json(200, { success: true, workspaceLoginEnabled: Boolean(config.workspaceLoginEnabled), disabledWorkspaces: config.disabledWorkspaces });
      }
      if (pathname === '/api/cms/workspaces/password' && req.method === 'PUT') {
        const data = await body(req);
        const workspaceId = String(data.workspaceId || '').trim();
        if (!workspaceId) return json(400, { error: '缺少 workspaceId' });
        const wsAuth = readWorkspaceAuth();
        if (data.clear === true) {
          delete wsAuth.workspaces[workspaceId];
        } else {
          wsAuth.workspaces[workspaceId] = await passwordHash(data.password);
        }
        writeJson(workspaceAuthFile, wsAuth);
        audit('workspace_password_updated');
        return json(200, { success: true, workspaceId, hasPassword: Boolean(wsAuth.workspaces[workspaceId]?.hash) });
      }
      if (pathname === '/api/cms/security' && req.method === 'PUT') {
        const data = await body(req);
        const previous = { ...config };
        const next = { ...config };
        if (typeof data.securityReminder === 'boolean') next.securityReminder = data.securityReminder;
        if (typeof data.publicEnabled === 'boolean') next.publicEnabled = data.publicEnabled;
        const changed = next.publicEnabled !== previous.publicEnabled;
        if (next.publicEnabled && data.publicEnabled === true && !options.tunnel && env.PRISM_CMS_DOCKER === '1') {
          return json(503, { error: 'Docker 未配置由 CMS 管理的公网通道；请为已启用密码的 CMS 配置独立 HTTPS 入口。' });
        }
        writeJson(configFile, next);
        try {
          if (changed && next.publicEnabled) await tunnel(true);
        } catch {
          config = previous;
          writeJson(configFile, previous);
          audit('tunnel_start_failed');
          return json(503, { error: '公网连接启动失败；已恢复原配置。' });
        }
        config = next;
        if (changed && !config.publicEnabled) res.once('finish', () => { tunnel(false).catch(() => audit('tunnel_stop_failed')); });
        audit('security_settings_changed'); return json(200, { success: true });
      }
      if (pathname === '/api/cms/password' && req.method === 'PUT') {
        const data = await body(req);
        if (!await passwordMatches(data.currentPassword, readJson(path.join(dirs.cms, 'auth.json')))) return json(403, { error: '当前密码不正确' });
        await setPassword(dirs.cms, data.newPassword); sessions.clear(); audit('password_changed');
        return json(200, { success: true, loginRequired: true });
      }
      const matchedInternal = matchInternalProxy(req.url);
      if (matchedInternal) {
        return proxyToTarget(req, res, matchedInternal.rule.target, matchedInternal.upstreamPath, matchedInternal.rule);
      }
      const api = new Map([
        ['/api/cms/login-mode', '/api/v1/system/douyin-login-mode'],
        ['/api/cms/headless', '/api/v1/system/browser-headless'],
        ['/api/cms/channels', '/api/v1/system/channels'],
        ['/api/cms/channels/visibility', '/api/v1/system/channels/visibility'],
      ]);
      if (/^\/api\/(?:v1\/)+system\/douyin-login-mode\/?$/.test(pathname)) api.set(pathname, '/api/v1/system/douyin-login-mode');
      if (!api.has(pathname)) {
        if (pathname.startsWith('/api/cms/') || pathname.startsWith('/auth/')) return json(404, { error: 'Not found' });
        return proxy(req, res);
      }
      if (!['GET', 'PUT'].includes(req.method)) return json(405, { error: 'Method not allowed' });
      const payload = req.method === 'PUT' ? await body(req) : undefined;
      if (api.get(pathname) === '/api/v1/system/douyin-login-mode' && payload && runtimeMode(env) === 'production' && payload.mode !== 'browser') return json(403, { error: '生产模式仅允许浏览器登录' });
      const backend = options.backend || env.PRISM_BACKEND_URL || 'http://127.0.0.1:7000';
      const response = await fetch(new URL(api.get(pathname), backend), { method: req.method, signal: AbortSignal.timeout(15000),
        headers: { 'Content-Type': 'application/json' }, ...(payload ? { body: JSON.stringify(payload) } : {}) });
      if (payload) audit('cms_setting_changed');
      return json(response.status, await response.json());
    } catch (error) { return json(error.status || 500, { error: error.status ? error.message : '操作失败，请查看本机 CMS 日志' }); }
  });
  server.on('upgrade', (req, socket, head) => {
    if (!sessionFor(req) || !allowedHosts(req)) { socket.end('HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n'); return; }
    const matchedInternal = matchInternalProxy(req.url || '/');
    const target = matchedInternal ? matchedInternal.rule.target : frontend;
    const upstreamPath = matchedInternal ? matchedInternal.upstreamPath : req.url;
    const upHeaders = matchedInternal ? (() => {
      const h = { ...req.headers, host: target.host };
      delete h['x-cms-csrf'];
      if (h.cookie) {
        h.cookie = h.cookie.split(';').filter(value => !value.trim().startsWith('prism_cms_session=')).join(';');
        if (!h.cookie) delete h.cookie;
      }
      if (h.origin) h.origin = matchedInternal.rule.upstreamOrigin || target.origin;
      return h;
    })() : proxyHeaders(req);
    const upstream = (target.protocol === 'https:' ? https : http).request({ protocol: target.protocol,
      hostname: target.hostname, port: target.port, path: upstreamPath, method: 'GET', headers: upHeaders });
    upstream.on('upgrade', (response, peer, upstreamHead) => {
      const rawHeaders = [];
      for (const [key, value] of Object.entries(response.headers)) {
        if (Array.isArray(value)) { for (const v of value) rawHeaders.push(`${key}: ${v}`); }
        else if (value !== undefined) rawHeaders.push(`${key}: ${value}`);
      }
      socket.write(`HTTP/1.1 ${response.statusCode} Switching Protocols\r\n` + rawHeaders.join('\r\n') + '\r\n\r\n');
      if (upstreamHead.length) socket.write(upstreamHead);
      if (head.length) peer.write(head);
      peer.pipe(socket); socket.pipe(peer);
      socket.on('end', () => peer.destroy()); peer.on('end', () => socket.destroy());
      peer.on('error', () => socket.destroy()); socket.on('error', () => peer.destroy()); socket.on('close', () => peer.destroy());
    });
    upstream.on('response', response => { response.resume(); socket.end('HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n'); });
    upstream.on('error', () => socket.destroy()); upstream.end();
  });
  server.requestTimeout = 900000; server.headersTimeout = 10000;
  // 容器/进程重启后 publicEnabled 还在，但隧道子进程已经没了；
  // 启动时按开关自动拉一次，否则公网地址会变成死链（界面仍显示已连接）。
  if (readJson(path.join(dirs.cms, 'config.json')).publicEnabled) {
    try { spawnTunnel(); } catch (error) { console.error('public tunnel autostart failed:', error.message); }
  }
  return server;
}
module.exports = { createGateway, setPassword, passwordHash, passwordMatches, runtimeMode, locations, readJson, writeJson };
if (require.main === module) {
  const dirs = locations();
  if (process.argv.includes('--set-password-stdin')) {
    let input = ''; process.stdin.setEncoding('utf8'); process.stdin.on('data', chunk => { input += chunk; });
    process.stdin.on('end', () => setPassword(dirs.cms, input.trim()).then(() => console.log('CMS password configured')).catch(() => { console.error('Password setup failed'); process.exitCode = 1; }));
  } else createGateway().listen(Number(process.env.PRISM_CMS_PORT || 8441), process.env.PRISM_CMS_HOST || '127.0.0.1', () => console.log(`CMS gateway ready (${runtimeMode()})`));
}
