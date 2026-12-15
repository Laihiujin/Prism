const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const os = require('os');
const { apply, plan, CODE_APPS } = require('./reload-code.cjs');

const root = path.resolve(__dirname, '..', '..');

test('reload plan names the code-bearing apps and does not start them', () => {
  const planned = plan(root);
  assert.deepEqual(planned.apps, CODE_APPS);
  assert.equal(planned.dry_run, true);
  assert.equal(planned.commands.length, 2);
  const pm2Entry = path.join(root, 'node_modules', 'pm2', 'bin', 'pm2');
  assert.equal(planned.commands[0].command, process.execPath);
  assert.deepEqual(planned.commands[0].args, [pm2Entry, 'delete', ...CODE_APPS]);
  assert.equal(planned.commands[1].command, process.execPath);
  assert.deepEqual(planned.commands[1].args.slice(0, 2), [pm2Entry, 'start']);
  assert.ok(planned.commands[1].args.includes('--update-env'));
  assert.equal(planned.pm2_home, path.join(root, 'runtime-data', 'pm2'));
  for (const name of ['prism-redis', 'prism-frontend', 'persona-api']) {
    assert.equal(CODE_APPS.includes(name), false);
  }
});

test('apply uses an isolated PM2 JS entry and never deletes with no config', (t) => {
  const fixture = fs.mkdtempSync(path.join(os.tmpdir(), 'prism-reload-fixture-'));
  const previousConfirm = process.env.PRISM_RELOAD_CONFIRM;
  t.after(() => {
    if (previousConfirm === undefined) delete process.env.PRISM_RELOAD_CONFIRM;
    else process.env.PRISM_RELOAD_CONFIRM = previousConfirm;
    fs.rmSync(fixture, { recursive: true });
  });
  process.env.PRISM_RELOAD_CONFIRM = '1';
  const pm2Entry = path.join(fixture, 'node_modules', 'pm2', 'bin', 'pm2');
  const calls = path.join(fixture, 'calls.jsonl');
  fs.mkdirSync(path.dirname(pm2Entry), { recursive: true });
  fs.writeFileSync(pm2Entry, "const fs = require('node:fs');\n" +
    `fs.appendFileSync(${JSON.stringify(calls)}, JSON.stringify({args: process.argv.slice(2), home: process.env.PM2_HOME}) + String.fromCharCode(10));`);
  assert.throws(() => apply(fixture), /required file not found/);
  assert.equal(fs.existsSync(calls), false);
  const config = path.join(fixture, 'ecosystem.config.js');
  fs.writeFileSync(config, 'module.exports = { apps: [] };');
  apply(fixture);
  const observed = fs.readFileSync(calls, 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(observed, [
    { args: ['delete', ...CODE_APPS], home: path.join(fixture, 'runtime-data', 'pm2') },
    { args: ['start', config, '--only', CODE_APPS.join(','), '--update-env'], home: path.join(fixture, 'runtime-data', 'pm2') },
  ]);
});

test('source watch covers uploader and celery stays unwatched', () => {
  const eco = fs.readFileSync(path.join(root, 'ecosystem.config.js'), 'utf8');
  const backend = eco.slice(eco.indexOf("name: 'prism-backend'"), eco.indexOf("name: 'prism-worker'"));
  const worker = eco.slice(eco.indexOf("name: 'prism-worker'"), eco.indexOf("name: 'prism-celery'"));
  const celery = eco.slice(eco.indexOf("name: 'prism-celery'"), eco.indexOf("name: 'prism-frontend'"));
  assert.match(backend, /uploader/);
  assert.match(worker, /uploader/);
  assert.match(celery, /watch:\s*false/);
});

test('desktop ecosystem pins Hermes install root to the project home', () => {
  const desk = fs.readFileSync(path.join(root, 'desktop-electron/resources/pm2/ecosystem.desktop.config.js'), 'utf8');
  assert.match(desk, /HERMES_INSTALL_ROOT:\s*DESKTOP_HERMES_HOME/);
  assert.match(desk, /const DESKTOP_HERMES_HOME = process\.env\.PRISM_HERMES_HOME/);
  assert.doesNotMatch(desk, /HERMES_INSTALL_ROOT:\s*['"]['"]/);
  const controller = fs.readFileSync(path.join(root, 'desktop-electron/resources/pm2/pm2_controller.js'), 'utf8');
  assert.match(controller, /reusing \$\{existing\.length\} existing PM2 process/);
});
