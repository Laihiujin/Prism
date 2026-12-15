// Run with: node scripts/tests/test_backend_frontend.cjs [next.config.ts]
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const root = process.env.PRISM_TEST_ROOT || path.resolve(__dirname, '../..');
const ts = require(path.join(root, 'prism_frontend/node_modules/typescript'));
const source = process.argv[2] || path.join(root, 'prism_frontend/next.config.ts');
const code = ts.transpileModule(fs.readFileSync(source, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
}).outputText;
async function check(name, state, env, expected, expectedInternal=expected) {
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'prism-front-config-'));
  try {
    if (state !== null) fs.writeFileSync(path.join(data, 'runtime.json'), JSON.stringify(state));
    const variables = { PRISM_RUNTIME_DATA_DIR: data, ...env };
    const context = { exports: {}, require, __dirname: path.join(root, 'prism_frontend'), URL,
      process: {env: variables} };
    vm.runInNewContext(code, context, {filename: source});
    const config = context.exports.default;
    const rewrites = await config.rewrites();
    assert.equal(rewrites.fallback.find(x=>x.source==='/health').destination, expected+'/health');
    assert.equal(rewrites.fallback.find(x=>x.source==='/api/v1/:path*').destination, expected+'/api/v1/:path*');
    if (expectedInternal) assert.equal(variables.PRISM_INTERNAL_BACKEND_URL, expectedInternal);
    console.log('PASS '+name);
  } finally { fs.rmSync(data, {recursive: true, force: true}); }
}
(async()=> {
  const state = {backend_url:'http://127.0.0.1:7000',backend_port:7000};
  await check('stale loopback port corrected in proxy AND server handlers', state,
    {PRISM_BACKEND_URL:'http://127.0.0.1:7002',NEXT_PUBLIC_BACKEND_URL:'http://127.0.0.1:7002'}, 'http://127.0.0.1:7000');
  await check('historical auto-selected runtime port cannot move the API',
    {backend_url:'http://127.0.0.1:7002',backend_port:7002}, {}, 'http://127.0.0.1:7000');
  await check('explicit remote internal backend preserved', state,
    {PRISM_INTERNAL_BACKEND_URL:'https://api.example.test'}, 'https://api.example.test');
  await check('missing state keeps configured loopback fallback', null,
    {PRISM_BACKEND_URL:'http://127.0.0.1:7000'}, 'http://127.0.0.1:7000');
  await check('malformed endpoint ignored', {backend_url:'file:///tmp/x',backend_port:7002},
    {PRISM_BACKEND_URL:'http://127.0.0.1:7000'}, 'http://127.0.0.1:7000');
  await check('inconsistent port ignored', {...state,backend_port:7003},
    {PRISM_BACKEND_URL:'http://127.0.0.1:7000'}, 'http://127.0.0.1:7000');
  await check('explicit configured custom port is stable',
    {backend_url:'http://127.0.0.1:7444',backend_port:7444}, {PRISM_BACKEND_PORT:'7444'}, 'http://127.0.0.1:7444');
})().catch(error=>{console.error(error); process.exitCode=1});
