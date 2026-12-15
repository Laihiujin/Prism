// Apply source-checkout configuration to the existing owned PM2 processes.
// Never auto-spawn another daemon or kill a process selected only by port/name.
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const {spawnSync} = require('node:child_process');
const root = path.resolve(__dirname, '../..');
const samePath = (a,b) => path.resolve(a).toLowerCase() === path.resolve(b).toLowerCase();
async function canBind(port) {
  return new Promise(resolve => {
    const s=net.createServer();s.once('error',()=>resolve(false));
    s.listen({host:'127.0.0.1',port,exclusive:true},()=>s.close(()=>resolve(true)));
  });
}
async function ready(url, timeout=60000) {
  const deadline=Date.now()+timeout;
  while(Date.now()<deadline) {
    try { const r=await fetch(url,{signal:AbortSignal.timeout(2000)});if(r.ok)return; } catch {}
    await new Promise(r=>setTimeout(r,500));
  }
  throw Error('Service did not become ready: '+url);
}
async function main(argv=process.argv.slice(2)) {
  const names=(argv.find(a=>a.startsWith('--names='))?.split('=')[1] ||
    'prism-backend,prism-worker,prism-celery,prism-frontend').split(',');
  const port=Number(argv.find(a=>a.startsWith('--backend-port='))?.split('=')[1] ||
    process.env.PRISM_BACKEND_PORT || process.env.BACKEND_PORT || 7000);
  if(!Number.isInteger(port)||port<1||port>65535)throw Error('Invalid configured backend port');
  const data=path.join(root,'runtime-data');fs.mkdirSync(data,{recursive:true});
  const lock=path.join(data,'.service-apply.lock');
  try { fs.writeFileSync(lock,String(process.pid),{flag:'wx'}); }
  catch { throw Error('Another service configuration transaction is active; inspect '+lock); }
  let pm2;
  const stateFile=path.join(data,'runtime.json');
  const oldState=fs.existsSync(stateFile)?fs.readFileSync(stateFile):null;
  const changed=[];
  let before=[];
  try {
    process.env.PM2_HOME=path.join(data,'pm2');
    pm2=require(path.join(root,'node_modules/pm2'));
    const connect=new Promise((resolve,reject)=>pm2.Client.launchRPC(e=>e?reject(e):resolve()));
    await Promise.race([connect,new Promise((_,reject)=>setTimeout(()=>reject(Error('Existing PM2 RPC unavailable; no daemon spawned')),5000).unref())]);
    const call=(method,arg)=>new Promise((resolve,reject)=>pm2.Client.executeRemote(method,arg,(e,r)=>e?reject(e):resolve(r)));
    before=await call('getMonitorData',{});
    for(const name of names) {
      const rows=before.filter(row=>row.name===name);
      if(rows.length!==1)throw Error('Expected exactly one existing '+name);
      const row=rows[0];
      const cwd=row.pm2_env.pm_cwd;
      if(!samePath(cwd,path.join(root,name==='prism-frontend'?'prism_frontend':'prism_backend')))
        throw Error('Refusing to modify another workspace process: '+name);
    }
    if(names.includes('prism-backend') && !(await canBind(port))) {
      const backend=before.find(row=>row.name==='prism-backend');
      if(process.platform!=='win32')throw Error('Configured port is busy; verify ownership before applying');
      const result=spawnSync('powershell.exe',['-NoProfile','-Command',
        `Get-NetTCPConnection -State Listen -LocalPort ${port} -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ConvertTo-Json -Compress`],{encoding:'utf8',windowsHide:true});
      const owners=JSON.parse(result.stdout.trim()||'[]');
      if(result.status!==0 || ![owners].flat().every(pid=>pid===backend.pid) || ![owners].flat().length)
        throw Error(`Configured port ${port} is owned by another process; refusing to change port or stop it`);
    }
    const state={backend_host:'127.0.0.1',backend_port:port,backend_url:`http://127.0.0.1:${port}`,source:'configured'};
    fs.writeFileSync(stateFile+'.apply',JSON.stringify(state,null,2)+'\n');fs.renameSync(stateFile+'.apply',stateFile);
    const configFile=path.join(root,'ecosystem.config.js');delete require.cache[configFile];
    const apps=require(configFile).apps;
    for(const name of names) {
      const row=before.find(row=>row.name===name),app=apps.find(app=>app.name===name);
      if(!app)throw Error('Missing ecosystem entry: '+name);
      if(!samePath(row.pm2_env.pm_exec_path,app.script))throw Error('Unexpected owned process executable: '+name);
      const watch=argv.includes('--watch=off')?false:app.watch;
      await new Promise((resolve,reject)=>pm2.Client.stopWatch('stopProcessId',row.pm_id,e=>e?reject(e):resolve()));
      changed.push(row);
      // PM2 only installs a scoped watch list when registering an app, not when
      // merging env into an existing process. Re-register ONLY this verified
      // owned service, so hot reload is actually enabled (never delete all).
      await call('deleteProcessId',row.pm_id);
      await new Promise((resolve,reject)=>pm2.start({...app,watch,
        env:{...app.env,PYTHONUTF8:'1',PYTHONIOENCODING:'utf-8'}},(e,r)=>e?reject(e):resolve(r)));
      if(name==='prism-backend')await ready(state.backend_url+'/health');
      if(name==='prism-worker')await ready('http://127.0.0.1:7001/health');
      if(name==='prism-frontend')await ready('http://127.0.0.1:3000/health');
      console.log(JSON.stringify({applied:name,previous_pid:row.pid,backend_url:state.backend_url,watch:Boolean(watch)}));
    }
    const after=await call('getMonitorData',{});
    for(const row of after.filter(row=>names.includes(row.name)))console.log(JSON.stringify({name:row.name,pid:row.pid,
      status:row.pm2_env.status,watch:row.pm2_env.watch,TEMP:row.pm2_env.TEMP}));
  } catch(error) {
    if(oldState)fs.writeFileSync(stateFile,oldState);
    if(pm2)for(const row of changed.reverse()) {
      // Remove only the replacement belonging to the same verified workspace;
      // pm2.start alone would otherwise silently retain its changed env/watch.
      const live=await new Promise(resolve=>pm2.Client.executeRemote('getMonitorData',{},(_,rs)=>resolve(rs||[])));
      const replacement=live.find(item=>item.name===row.name && samePath(item.pm2_env.pm_cwd,row.pm2_env.pm_cwd));
      if(replacement) {
        await new Promise(resolve=>pm2.Client.stopWatch('stopProcessId',replacement.pm_id,()=>resolve()));
        await new Promise(resolve=>pm2.Client.executeRemote('deleteProcessId',replacement.pm_id,()=>resolve()));
      }
      await new Promise(resolve=>pm2.start({name:row.name,cwd:row.pm2_env.pm_cwd,
        script:row.pm2_env.pm_exec_path,args:row.pm2_env.args,interpreter:row.pm2_env.exec_interpreter,
        env:row.pm2_env.env,watch:row.pm2_env.watch,watch_options:row.pm2_env.watch_options,
        ignore_watch:row.pm2_env.ignore_watch,autorestart:true},()=>resolve()));
    }
    throw error;
  } finally {
    if(pm2)await new Promise(resolve=>pm2.Client.disconnectRPC(()=>resolve()));
    fs.unlinkSync(lock);
  }
}
module.exports={main,canBind,ready};
if(require.main===module) {
  const timeout=setTimeout(()=>{console.error('Bounded service apply timed out');process.exit(2)},180000);
  main().then(()=>{clearTimeout(timeout)}).catch(error=>{clearTimeout(timeout);console.error(error.stack||error);process.exitCode=1});
}
