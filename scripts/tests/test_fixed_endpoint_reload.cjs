const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '../..');
const config = path.join(root, 'ecosystem.config.js');
const saved = {...process.env};
const {decision} = require(path.join(root,'scripts/runtime/pm2-recovery.cjs'));
assert.equal(decision({}, {name:'prism-backend',pm2_env:{status:'online',restart_time:100,watch:['**/*.py']}}),null);
assert.equal(decision({}, {name:'prism-backend',pm2_env:{status:'online',restart_time:100,PRISM_RELOAD_MODE:'pm2'}}),null);
assert.equal(decision({}, {name:'prism-backend',pm2_env:{status:'errored',restart_time:100,PRISM_RELOAD_MODE:'pm2'}},1000).action,'restart');
console.log('PASS recovery preserves intentional hot reload, still handles real errored processes');
try {
  for (const [name, env, enabled] of [
    ['development', {PRISM_ENV:'development'}, true],
    ['production', {PRISM_ENV:'production'}, false],
    ['explicit development opt-out', {PRISM_ENV:'development', PRISM_DEV_RELOAD:'0'}, false],
  ]) {
    delete process.env.PRISM_DEV_RELOAD;
    Object.assign(process.env, env);
    delete require.cache[config];
    const apps = require(config).apps;
    for (const name of ['prism-backend', 'prism-worker']) {
      const app = apps.find(app => app.name === name);
      assert.equal(Boolean(app.watch), enabled);
      assert.equal(app.env.PRISM_RELOAD_MODE, enabled ? 'pm2' : 'off');
      if (enabled) {
        assert.ok(app.watch.every(pattern => pattern.endsWith('/**/*.py')));
        assert.ok(app.ignore_watch.includes('**/browser_profiles/**'));
        assert.ok(app.ignore_watch.includes('**/runtime-data/**'));
        assert.ok(app.watch_delay >= 500);
        assert.ok(app.watch.some(pattern => pattern.includes('/app_new/')));
        assert.ok(app.watch.some(pattern => pattern.includes('/platforms/')));
        if (app.name === 'prism-backend') assert.ok(app.watch.some(pattern => pattern.includes('/douyin_tiktok_api/')));
        if (app.name === 'prism-worker') assert.ok(app.watch.some(pattern => pattern.includes('/fastapi_app/api/v1/auth/')));
      }
    }
    console.log('PASS source-only hot reload: '+name);
  }
  const src = fs.readFileSync(path.join(root, 'desktop-electron/src/main/index.js'), 'utf8');
  const body = src.slice(src.indexOf('  async resolveManagedPort('), src.indexOf('  getRuntimeSettingsPath()'));
  const method = new Function('return ({'+body+'})')().resolveManagedPort;
  (async () => {
    const occupied = {isPortInUse:async()=>true, canBindPort:async()=>true};
    await assert.rejects(method.call(occupied,7000,async()=>false,new Set(),1),/Unable to resolve managed port/);
    assert.equal(await method.call(occupied,7000,async()=>true,new Set(),1),7000);
    const section=src.slice(src.indexOf('  async prepareManagedServicePorts()'),src.indexOf('  listListeningPidsByPort('));
    assert.match(section,/reservedPorts,\s*1/);
    assert.match(src,/return 7000;/);
    console.log('PASS desktop port ownership reuse and conflict fail-closed');
  })().catch(e=>{console.error(e);process.exitCode=1});
} finally { process.env = saved; }
