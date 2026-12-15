// Prism PM2 配置（跨平台：macOS / Windows / Linux，统一使用 prismenv，路径按项目目录相对解析）
// 启动: PM2_HOME=./runtime-data/pm2 ./node_modules/.bin/pm2 start ecosystem.config.js
//
// 说明：
// - 所有 Python 解释器统一取 <repo>/prismenv/bin/python（macOS/Linux）
//   或 <repo>/prismenv/python.exe（Windows conda），不再用 .venv。
// - npm 在 Windows 下解析为 npm.cmd，console-script 在 Windows 下解析为 Scripts/*.exe。
// - 所有绝对路径都相对本文件目录（__dirname）计算，因此整个仓库移到任意路径都能直接跑，
//   不再依赖某台机器上的 /Users/<user>/... 硬编码路径。
const path = require('path');
const fs = require('fs');
const { spawnSync } = require('child_process');

const ROOT = __dirname;                       // 本文件所在目录 = 项目根
let runtimeManifest = {};
try { runtimeManifest = JSON.parse(fs.readFileSync(path.join(ROOT, 'runtime-data', 'runtime-manifest.json'), 'utf8')); }
catch (_) { /* First-run provisioning publishes this manifest later. */ }
const manifestEnv = runtimeManifest.environment || {};
const PRISMENV = process.env.PRISM_ENV_DIR || runtimeManifest.envDir || path.join(ROOT, 'prismenv');
const IS_WIN = process.platform === 'win32';
const PY = IS_WIN
  ? path.join(PRISMENV, 'python.exe')
  : path.join(PRISMENV, 'bin', 'python');
const NPM = IS_WIN ? 'npm.cmd' : 'npm';
const COMPONENT_ENV_ROOT = process.env.PRISM_COMPONENT_ENV_DIR || runtimeManifest.componentRoot || path.join(ROOT, 'prism_components');
const BACKEND = path.join(ROOT, 'prism_backend');
// Source checkouts hot-reload by default; packaged/production installs do not.
// Only Python source globs are watched. Runtime/browser state must never restart services.
const DEPLOY_ENV = (process.env.PRISM_ENV || process.env.NODE_ENV || '').toLowerCase();
const DEV_RELOAD = !['production', 'prod'].includes(DEPLOY_ENV) &&
  (process.env.PRISM_DEV_RELOAD === '1' ||
   (process.env.PRISM_DEV_RELOAD !== '0' && fs.existsSync(path.join(ROOT, '.git'))));
const sourceGlobs = dirs => dirs.map(dir => path.join(BACKEND, dir, '**', '*.py').replace(/\\/g, '/'));
const sourceWatchOptions = { ignoreInitial: true, awaitWriteFinish: { stabilityThreshold: 400, pollInterval: 100 } };
const sourceIgnores = ['**/__pycache__/**', '**/tests/**', '**/logs/**',
  '**/browser_profiles/**', '**/cookiesFile/**', '**/fingerprints/**', '**/runtime-data/**', '**/node_modules/**'];
const RUNTIME_DATA = process.env.PRISM_RUNTIME_DATA_DIR || path.join(ROOT, 'runtime-data');
const PROJECT_TEMP = path.join(RUNTIME_DATA, 'tmp');
fs.mkdirSync(PROJECT_TEMP, { recursive: true });
const tempEnv = { TEMP: PROJECT_TEMP, TMP: PROJECT_TEMP, TMPDIR: PROJECT_TEMP };
let personaRuntime = {};
try { personaRuntime = JSON.parse(fs.readFileSync(path.join(RUNTIME_DATA, 'persona', 'runtime.json'), 'utf8')); }
catch (_) { /* Persona remains optional until its component is configured. */ }
const personaKeys = ['PERSONA_ENABLED', 'PERSONA_API_URL', 'PERSONA_DEFAULT_ENGINE',
  'PERSONA_INJECT_PROXY', 'PERSONA_LAUNCH_TIMEOUT', 'PRISM_BROWSER_BACKEND_DEFAULT', 'PLAYWRIGHT_BROWSERS_PATH'];
const personaEnv = Object.fromEntries(personaKeys.filter(key =>
  ['string', 'boolean', 'number'].includes(typeof personaRuntime[key])
).map(key => [key, String(personaRuntime[key])]));
const BROWSERS = personaEnv.PLAYWRIGHT_BROWSERS_PATH || path.join(RUNTIME_DATA, 'components', 'browsers', 'patchright', 'versions', 'current');
const managedSource = manifestEnv.PRISM_HERMES_SOURCE;
const managedPrefix = path.join(ROOT, 'runtime-data', 'components', 'hermes-agent', 'versions') + path.sep;
const HERMES_AGENT = (typeof managedSource === 'string' && path.resolve(managedSource).startsWith(managedPrefix)
  && fs.existsSync(path.join(managedSource, 'pyproject.toml')) ? managedSource : null)
  || process.env.PRISM_HERMES_SOURCE || manifestEnv.PRISM_HERMES_SOURCE || path.join(ROOT, 'tools', 'hermes-agent');
const HERMES_WEBUI = process.env.PRISM_HERMES_WEBUI_SOURCE || manifestEnv.PRISM_HERMES_WEBUI_SOURCE || path.join(ROOT, 'tools', 'hermes-webui');
const HERMES_HOME = path.join(ROOT, 'tools', 'hermes-home', 'webui');
// Hermes rendezvous is host-wide unless a private lock directory is supplied.
// Keep Prism independent from the user's official Hermes Desktop gateway.
const PRISM_HERMES_HOME = process.env.PRISM_HERMES_HOME || path.join(RUNTIME_DATA, 'hermes-home');
const hermesEnv = {
  ...tempEnv,
  HERMES_HOME: PRISM_HERMES_HOME,
  HERMES_RUNTIME_DIR: path.join(PRISM_HERMES_HOME, 'tools'),
  // 必须指向独立的 Prism runtime 目录：空字符串会让 hermes 回退到桌面端
  // AppData\Local\hermes（elevated 创建的 install state），非提升的 PM2 进程
  // 读它的 .install.lock 会 PermissionError，hermes-dashboard 启动即崩。
  HERMES_INSTALL_ROOT: PRISM_HERMES_HOME,
  PRISM_HERMES_HOME,
  HERMES_GATEWAY_LOCK_DIR: path.join(PRISM_HERMES_HOME, 'gateway-locks'),
  PRISM_HERMES_SOURCE: HERMES_AGENT,
};
const DASHBOARD_TOKEN_FILE = path.join(RUNTIME_DATA, 'hermes-home', 'dashboard-session-token');
const PERSONA_SOURCE = process.env.PRISM_PERSONA_SOURCE || manifestEnv.PRISM_PERSONA_SOURCE || path.join(ROOT, 'tools', 'persona-studio');
const PERSONA_PROXY = path.join(PERSONA_SOURCE, 'proxies', 'mihomo');
const DEEPSEEK_HARNESS = path.join(ROOT, 'tools', 'deepseek-harness');
const DSH_CLI = path.join(DEEPSEEK_HARNESS, 'apps', 'cli', 'lib', 'bin.js');
const runtime = JSON.parse(fs.readFileSync(path.join(ROOT, 'runtime-data', 'runtime.json'), 'utf8'));
// Celery 线程数由设置页写入 .env（PRISM_CELERY_CONCURRENCY）；每次按该文件重建 prism-celery 时生效。
function envFileValue(key) {
  try {
    const match = fs.readFileSync(path.join(ROOT, '.env'), 'utf8').match(new RegExp(`^${key}=(.*)$`, 'm'));
    return match ? match[1].trim() : undefined;
  } catch (_) { return undefined; }
}
const CELERY_CONCURRENCY = Math.max(1, parseInt(process.env.PRISM_CELERY_CONCURRENCY || envFileValue('PRISM_CELERY_CONCURRENCY') || '8', 10) || 8);
const backendEnv = {
  ...hermesEnv,
  ...personaEnv,
  PRISM_PM2_MANAGES_HERMES_UI: '1',
  PRISM_RELOAD_MODE: DEV_RELOAD ? 'pm2' : 'off',
  PATH: (IS_WIN
    ? [PRISMENV, path.join(PRISMENV, 'Library', 'bin'), path.join(PRISMENV, 'Scripts'), process.env.PATH || '']
    : [path.join(PRISMENV, 'bin'), process.env.PATH || '']).join(path.delimiter),
  PRISM_BACKEND_HOST: String(runtime.backend_host),
  PRISM_BACKEND_PORT: String(runtime.backend_port),
  PRISM_BACKEND_URL: runtime.backend_url,
  NEXT_PUBLIC_BACKEND_URL: runtime.backend_url,
};

// redis-server 从 PATH 解析，便于换机器/换安装位置也能用
function which(command, fallback) {
  try {
    const res = spawnSync(IS_WIN ? 'where' : 'which', [command], { encoding: 'utf8', windowsHide: true });
    if (res.status === 0 && res.stdout.trim()) return res.stdout.trim().split(/\r?\n/)[0];
  } catch (_) { /* ignore */ }
  return fallback || command;
}
const bundledRedis = path.join(ROOT, 'desktop-electron', 'resources', 'redis', 'redis-server.exe');
const nativeRedis = IS_WIN ? path.join(PRISMENV, 'Library', 'bin', 'redis-server.exe') : path.join(PRISMENV, 'bin', 'redis-server');
const REDIS = process.env.PRISM_REDIS_SERVER || (IS_WIN && fs.existsSync(bundledRedis) ? bundledRedis
  : fs.existsSync(nativeRedis) ? nativeRedis : which('redis-server', 'redis-server'));

function pyCliIn(envDir, name) {
  // 优先 <envDir>/bin/<console-script>（macOS，带 shebang，PM2 可直接跑）
  // 或 <envDir>/Scripts/<name>.exe（Windows）；不存在则退回 解释器 -m <name>。
  const binDir = IS_WIN ? 'Scripts' : 'bin';
  const exeName = IS_WIN ? (name + '.exe') : name;
  const exe = path.join(envDir, binDir, exeName);
  if (fs.existsSync(exe)) return { script: exe, preArgs: [] };
  return { script: path.join(envDir, IS_WIN ? 'python.exe' : 'bin/python'), preArgs: ['-m', name] };
}
function pyCli(name) { return pyCliIn(PRISMENV, name); }
function pyCliArgs(name, extraArgs) {
  const c = pyCli(name);
  return { script: c.script, args: c.preArgs.concat(extraArgs) };
}
// 隔离组件：每个组件有自己的 prism_components/<component> 环境，入口在其 bin/ 下。
function compPyCliArgs(component, name, extraArgs) {
  const c = pyCliIn(path.join(COMPONENT_ENV_ROOT, component), name);
  return { script: c.script, args: c.preArgs.concat(extraArgs) };
}

module.exports = {
  apps: [
    {
      name: 'prism-redis',
      cwd: '.',
      script: REDIS,
      interpreter: 'none',
      args: [path.join(ROOT, 'scripts', 'prism-redis.conf')],
      autorestart: true,
      watch: false,
      restart_delay: 2000,
      error_file: './logs/redis-error.log',
      out_file: './logs/redis-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      name: 'prism-backend',
      cwd: './prism_backend',
      script: PY,
      args: 'fastapi_app/run.py',
      autorestart: true,
      watch: DEV_RELOAD ? sourceGlobs(['fastapi_app', 'app_new', 'douyin_tiktok_api', 'platforms', 'uploader', 'utils', 'myUtils', 'automation', 'ai_service', 'config', 'automation_worker']) : false,
      watch_delay: 1000,
      watch_options: sourceWatchOptions,
      ignore_watch: [
        'db', 'logs', 'data', 'storage', 'uploads', 'videoFile',
        'cookies', 'cookiesFile', 'browser_profiles', 'fingerprints',
        '**/__pycache__', '**/*.pyc', '.git', ...sourceIgnores,
      ],
      max_memory_restart: '2G',
      env: {
        ...backendEnv,
        PYTHONUNBUFFERED: '1',
        PYTHONPATH: BACKEND,
        PLAYWRIGHT_BROWSERS_PATH: BROWSERS,
        PRISM_BROWSER_BACKEND_DEFAULT: process.env.PRISM_BROWSER_BACKEND_DEFAULT || personaEnv.PRISM_BROWSER_BACKEND_DEFAULT || 'patchright',
        PRISM_HERMES_DASHBOARD_PORT: '9119',
        PRISM_HERMES_WEBUI_PORT: '9131',
      },
      error_file: './logs/backend-error.log',
      out_file: './logs/backend-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      name: 'prism-worker',
      cwd: './prism_backend',
      script: PY,
      args: 'automation_worker/worker.py',
      autorestart: true,
      watch: DEV_RELOAD ? sourceGlobs(['automation_worker', 'app_new', 'platforms', 'uploader', 'utils', 'myUtils', 'automation', 'config', 'fastapi_app/services', 'fastapi_app/core', 'fastapi_app/api/v1/auth']) : false,
      watch_delay: 1000,
      watch_options: sourceWatchOptions,
      ignore_watch: sourceIgnores,
      max_memory_restart: '2G',
      env: {
        ...backendEnv,
          PYTHONUTF8: '1',
          PYTHONIOENCODING: 'utf-8',
        PYTHONUNBUFFERED: '1',
        PYTHONPATH: BACKEND,
        PLAYWRIGHT_BROWSERS_PATH: BROWSERS,
      },
      error_file: './logs/worker-error.log',
      out_file: './logs/worker-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      name: 'prism-celery',
      cwd: './prism_backend',
      script: PY,
      args: `-m celery -A fastapi_app.tasks.celery_app worker -l info -P threads --concurrency=${CELERY_CONCURRENCY}`,
      autorestart: true,
      // 发布任务跑在这里。故意不 watch：保存源码不能杀掉正在执行的发布。
      // main 前进后要按 docs/agent/runtime-reload.md 显式重建，且须 操作者 批准。
      watch: false,
      env: {
        ...backendEnv,
          PYTHONUTF8: '1',
          PYTHONIOENCODING: 'utf-8',
        PYTHONUNBUFFERED: '1',
        PYTHONPATH: BACKEND,
      },
      error_file: './logs/celery-error.log',
      out_file: './logs/celery-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      name: 'prism-frontend',
      cwd: path.join(ROOT, 'prism_frontend'),
      script: path.join(ROOT, 'prism_frontend', 'node_modules', 'next', 'dist', 'bin', 'next'),
      interpreter: process.execPath,
      args: 'dev --hostname 0.0.0.0 --port 3000',
      autorestart: true,
      watch: false,
      env: {
        PORT: '3000',
        ...backendEnv,
      },
      error_file: './logs/frontend-error.log',
      out_file: './logs/frontend-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      name: 'persona-api',
      cwd: '.',
      script: compPyCliArgs('persona', 'persona', ['--data-dir', 'tools/persona-studio/data', 'serve']).script,
      interpreter: 'none', // 按 shebang 直接运行 Python CLI
      args: compPyCliArgs('persona', 'persona', ['--data-dir', 'tools/persona-studio/data', 'serve']).args,
      autorestart: true,
      watch: false,
      env: { ...tempEnv, ...personaEnv, PLAYWRIGHT_BROWSERS_PATH: BROWSERS,
        PRISM_APP_ROOT: ROOT, PRISM_PERSONA_COMPAT: '1',
        PYTHONPATH: path.join(ROOT, 'scripts/runtime/persona_site') + path.delimiter + (process.env.PYTHONPATH || '') },
      error_file: './logs/persona-error.log',
      out_file: './logs/persona-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      // Persona per-country 代理网关：独立官方 mihomo，提供 7771-7776
      // 绑定各国家节点(见 tools/persona-studio/proxies/config.yaml)
      name: 'persona-proxy',
      cwd: '.',
      script: PERSONA_PROXY,
      interpreter: 'none', // 原生二进制
      args: '-d tools/persona-studio/proxies -f tools/persona-studio/proxies/config.yaml',
      autorestart: true,
      watch: false,
      error_file: './logs/persona-proxy-error.log',
      out_file: './logs/persona-proxy-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      name: 'persona-dashboard',
      cwd: path.join(PERSONA_SOURCE, 'dashboard'),
      script: NPM,
      // server.open=true 会让 Vite 自动弹浏览器到 5173；用 --no-open 覆盖，
      // 避免启动时浏览器抢走焦点（应停留/打开到主前端 http://localhost:3000）。
      args: 'run dev -- --host 127.0.0.1 --port 5173 --no-open',
      autorestart: true,
      watch: false,
      restart_delay: 2000,
      error_file: './logs/persona-dashboard-error.log',
      out_file: './logs/persona-dashboard-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      name: 'hermes-dashboard',
      cwd: '.',
      script: compPyCliArgs('hermes', 'hermes', ['dashboard', '--host', '127.0.0.1', '--port', '9119', '--no-open', '--skip-build', '--isolated']).script,
      interpreter: 'none',
      args: compPyCliArgs('hermes', 'hermes', ['dashboard', '--host', '127.0.0.1', '--port', '9119', '--no-open', '--skip-build', '--isolated']).args,
      autorestart: true,
      watch: false,
      restart_delay: 2000,
      max_restarts: 20,
      env: {
        ...hermesEnv,
        PYTHONUNBUFFERED: '1',
        PYTHONPATH: HERMES_AGENT,
        // 仅供 Prism 内嵌 UI 的会话 token；桌面端使用独立身份握手，不复用网关。
        ...(fs.existsSync(DASHBOARD_TOKEN_FILE) ? { HERMES_DASHBOARD_SESSION_TOKEN: 'file:' + DASHBOARD_TOKEN_FILE } : {}),
      },
      error_file: './logs/hermes-dashboard-error.log',
      out_file: './logs/hermes-dashboard-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      name: 'hermes-webui',
      cwd: HERMES_WEBUI,
      script: path.join(COMPONENT_ENV_ROOT, 'hermes', IS_WIN ? 'python.exe' : 'bin/python'),
      interpreter: 'none',
      args: 'server.py',
      autorestart: true,
      watch: false,
      restart_delay: 2000,
      env: {
        ...hermesEnv,
        PYTHONUNBUFFERED: '1',
        HERMES_WEBUI_HOST: '127.0.0.1',
        HERMES_WEBUI_PORT: '9131',
        HERMES_WEBUI_AGENT_DIR: HERMES_AGENT,
        HERMES_WEBUI_STATE_DIR: HERMES_HOME,
      },
      error_file: './logs/hermes-webui-error.log',
      out_file: './logs/hermes-webui-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    {
      // DeepSeek Harness：CLI 启动器会挂载 API 与 3080 Web UI，三者共享同一进程/配置。
      name: 'deepseek-harness',
      cwd: DEEPSEEK_HARNESS,
      script: DSH_CLI,
      interpreter: process.execPath,
      args: 'web --host 127.0.0.1 --port 3080 --no-open',
      autorestart: true,
      watch: false,
      restart_delay: 3000,
      max_restarts: 5,
      env: {
        NODE_ENV: process.env.NODE_ENV || 'production',
        DSH_HOST: '127.0.0.1',
        DSH_PORT: '3080',
        PRISM_DEEPSEEK_HARNESS_ROOT: DEEPSEEK_HARNESS,
      },
      error_file: './logs/deepseek-harness-error.log',
      out_file: './logs/deepseek-harness-out.log',
      log_date_format: 'YYYY-MM-DD HH:mm:ss Z'
    },
    { name: 'prism-cms', script: process.execPath, args: [path.join(ROOT, 'scripts/runtime/cms-gateway.cjs')],
      env: { ...process.env, PRISM_APP_ROOT: ROOT, PRISM_RUNTIME_DATA_DIR: RUNTIME_DATA,
        PRISM_RUNTIME_MODE: 'development', PRISM_BACKEND_URL: runtime.backend_url },
      error_file: './logs/cms-error.log', out_file: './logs/cms-out.log' },
    { name: 'prism-recovery', script: process.execPath, args: [path.join(ROOT, 'scripts/runtime/pm2-recovery.cjs')],
      env: { ...process.env, PRISM_APP_ROOT: ROOT }, max_restarts: 2 }
  ].map(app => ({
    interpreter: 'none',
    windowsHide: true,
    min_uptime: '30s',
    max_restarts: 5,
    restart_delay: 3000,
    ...app,
    max_restarts: Math.min(app.max_restarts || 5, 5),
    ...(IS_WIN && app.script === NPM ? {
      script: process.execPath,
      interpreter: 'none',
      args: app.name === 'prism-frontend'
        ? [path.join(ROOT, 'prism_frontend', 'node_modules', 'next', 'dist', 'bin', 'next'), 'dev']
        : [path.join(PERSONA_SOURCE, 'dashboard', 'node_modules', 'vite', 'bin', 'vite.js'), '--host', '127.0.0.1', '--port', '5173', '--no-open'],
    } : {}),
  }))
};
