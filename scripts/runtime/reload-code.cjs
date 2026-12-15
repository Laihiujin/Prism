#!/usr/bin/env node
/**
 * Recreate the code-bearing PM2 apps from ecosystem.config.js.
 *
 * Default is a dry run. It does not talk to PM2.
 * Applying stops backend, worker, celery, Hermes dashboard/webui, and the
 * project Feishu gateway, then starts them again from the ecosystem file.
 * That needs operator approval. In-flight publishes are interrupted.
 *
 *   node scripts/runtime/reload-code.cjs
 *   PRISM_RELOAD_CONFIRM=1 node scripts/runtime/reload-code.cjs --apply
 *
 * This only targets the repo daemon (PM2_HOME=runtime-data/pm2), the one
 * start.bat / bootstrap.py uses. The desktop app keeps a separate daemon
 * under its userData pm2 home; this script does not touch it.
 */
'use strict';

const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const CODE_APPS = [
  'prism-backend',
  'prism-worker',
  'prism-celery',
  'hermes-dashboard',
  'hermes-webui',
];

function plan(root = path.resolve(__dirname, '..', '..')) {
  // Windows cannot execute a .cmd shim using spawnSync without a shell.
  const pm2 = path.join(root, 'node_modules', 'pm2', 'bin', 'pm2');
  const home = path.join(root, 'runtime-data', 'pm2');
  const eco = path.join(root, 'ecosystem.config.js');
  return {
    dry_run: true,
    pm2_home: home,
    apps: CODE_APPS.slice(),
    note: 'pm2 restart re-executes the old command and keeps the old env, watch list, and HERMES_INSTALL_ROOT. Delete and start is what reloads ecosystem.config.js. Celery, Hermes, and Feishu are not file-watched.',
    commands: [
      { command: process.execPath, args: [pm2, 'delete', ...CODE_APPS] },
      { command: process.execPath, args: [pm2, 'start', eco, '--only', CODE_APPS.join(','), '--update-env'] },
    ],
  };
}

function apply(root) {
  if (process.env.PRISM_RELOAD_CONFIRM !== '1') {
    throw new Error('Refusing to restart services. Set PRISM_RELOAD_CONFIRM=1 after operator approves.');
  }
  const planned = plan(root);
  for (const target of [planned.commands[0].args[0], planned.commands[1].args[2]]) {
    if (!fs.statSync(target, { throwIfNoEntry: false })?.isFile()) {
      throw new Error(`Refusing to reload: required file not found: ${target}`);
    }
  }
  for (const step of planned.commands) {
    const result = spawnSync(step.command, step.args, {
      cwd: root,
      env: { ...process.env, PM2_HOME: planned.pm2_home },
      encoding: 'utf8',
      windowsHide: true,
    });
    const output = `${result.stdout || ''}${result.stderr || ''}`.trim();
    if (output) console.log(output);
    if (result.error) throw result.error;
    // delete is best-effort: a missing app is not a reason to leave the rest stale.
    if (step.args[1] !== 'delete' && result.status !== 0) {
      throw new Error(`${path.basename(step.command)} ${step.args.join(' ')} exited ${result.status}`);
    }
  }
  return planned;
}

module.exports = { CODE_APPS, plan, apply };

if (require.main === module) {
  const root = path.resolve(__dirname, '..', '..');
  if (process.argv.includes('--apply')) {
    try {
      const planned = apply(root);
      console.log(JSON.stringify({ applied: true, apps: planned.apps, pm2_home: planned.pm2_home }));
    } catch (error) {
      console.error(error.message || error);
      process.exitCode = 1;
    }
  } else {
    const planned = plan(root);
    console.log(JSON.stringify({ ...planned, apply: 'PRISM_RELOAD_CONFIRM=1 node scripts/runtime/reload-code.cjs --apply' }, null, 2));
  }
}
