const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=path.resolve(__dirname,'../..');const ts=require(path.join(root,'prism_frontend/node_modules/typescript'));
const page='prism_frontend/src/app/analytics/videos/[platform]/page.tsx';
const source=fs.readFileSync(path.join(root,page),'utf8');
const transpile=(src,name)=>ts.transpileModule(src,{fileName:name,reportDiagnostics:true,compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}});
let state=[],cursor=0,query={data:{data:[],summary:null},error:null,isLoading:false},fetchResult,refetches=0;
const jsx=(type,props)=>({type:typeof type==='string'?type:'Component',props});
const react={useState:v=>{let n=cursor++;if(!(n in state))state[n]=v;return[state[n],v=>state[n]=typeof v==='function'?v(state[n]):v]},useMemo:f=>f(),useCallback:f=>f,useEffect:()=>{},useRef:()=>({current:null}),Fragment:'Fragment'};
const context={exports:{},require:name=>{
 if(name==='react')return react;if(name==='react/jsx-runtime')return{jsx,jsxs:jsx,Fragment:'Fragment'};
 if(name==='@tanstack/react-query')return{useQuery:()=>({...query,refetch:async()=>{refetches++}}),useQueryClient:()=>({})};
 if(name==='next/navigation')return{useParams:()=>({platform:'douyin'}),useRouter:()=>({})};
 if(name==='@/components/ui/use-toast')return{useToast:()=>({toast:()=>{}})};
 if(name==='@/lib/utils')return{cn:(...s)=>s.filter(Boolean).join(' ')};
 return new Proxy({},{get:(_,key)=>key});},console,URLSearchParams,AbortController,Date,Number,fetch:async()=>fetchResult};
vm.runInNewContext(transpile(source+'\n;globalThis.testAPI={metricValue,formatMetric,parseCollectionResult};',page).outputText,context);
const{metricValue,formatMetric,parseCollectionResult}=context.testAPI;
function check(name,fn){fn();console.log('PASS '+name)}
check('legacy 200 all-failed is failure, not cache success',()=>assert.equal(parseCollectionResult({success:true,data:{success:0,failed:2,total:2,errors:[{error:'HTTP 403 then ERR_CONNECTION_CLOSED'}]}},true).status,'failed'));
check('new backend failure keeps underlying reason',()=>assert.match(parseCollectionResult({success:false,error:'collect failed',data:{success:0,failed:2,errors:[{detail:'ERR_CONNECTION_CLOSED'}]}},true).errors.join(' '),/ERR_CONNECTION_CLOSED/));
check('partial success remains partial even explicit top-level false',()=>assert.equal(parseCollectionResult({success:false,data:{success:1,failed:1,total:2,errors:[{error:'account denied'}]}},true).status,'partial'));
check('no accounts distinguished from failure',()=>assert.equal(parseCollectionResult({success:true,data:{success:0,failed:0,total:0}},true).status,'empty'));
check('explicit no_accounts failure is actionable empty state, not claimed success',()=>assert.equal(parseCollectionResult({success:false,code:'no_accounts',error:'no configured accounts',data:{success:0,failed:0,total:0}},true).status,'empty'));
check('HTTP failure cannot claim success',()=>assert.equal(parseCollectionResult({success:true,data:{success:1}},false).status,'failed'));
check('malformed success without confirmed account not accepted',()=>assert.equal(parseCollectionResult({},true).status,'failed'));
check('unknown metrics not coerced to zero',()=>{for(const value of [null,undefined,'',false,{},[],NaN,' '])assert.equal(metricValue(value),null);assert.equal(formatMetric(null),'未取得');assert.equal(formatMetric(0),'0')});
async function exercise(payload,expectRefetch){state=[];cursor=0;refetches=0;query={data:{data:[{title:'cached 2024 title',playCount:1148,lastUpdated:'2026-10-11 17:58:40'}]},error:null,isLoading:false};fetchResult={ok:true,status:200,json:async()=>payload};const tree=context.exports.default();
 let click;function scan(n){if(!n||typeof n!=='object')return;if(n.props?.onClick&&JSON.stringify(n.props.children).includes('刷新数据'))click=n.props.onClick;Object.values(n).forEach(v=>Array.isArray(v)?v.forEach(scan):typeof v==='object'&&scan(v))}scan(tree);assert.equal(typeof click,'function');await click();assert.equal(refetches,expectRefetch);cursor=0;const markup=JSON.stringify(context.exports.default());return markup;}
async function route(file,res,mode='POST'){
 const c={exports:{},console,fetch:async()=>res,AbortController,Response,request:{},require:n=>n==='next/server'?{NextResponse:{json:(body,init)=>({body,status:init?.status||200})}}:{backendBaseUrl:'http://127.0.0.1:7000'}};
 vm.runInNewContext(transpile(fs.readFileSync(path.join(root,file),'utf8'),file).outputText,c);
 return mode==='POST'?c.exports.POST({json:async()=>({}),signal:new AbortController().signal},{params:Promise.resolve({platform:'douyin'})}):c.exports.GET({nextUrl:{searchParams:new URLSearchParams('platform=douyin')},signal:new AbortController().signal});}
(async()=>{
 const fail={success:true,data:{success:0,failed:2,total:2,errors:[{error:'HTTP403 fallback ERR_CONNECTION_CLOSED'}]}};
 const markup=await exercise(fail,0);assert.match(markup,/本次采集失败/);assert.match(markup,/ERR_CONNECTION_CLOSED/);assert.match(markup,/最近缓存时间/);assert.match(markup,/重试采集/);assert.match(markup,/未取得/);console.log('PASS actual page handler retains visible error and cache timestamp, no failed refetch');
 await exercise({success:true,data:{success:1,failed:1,total:2,errors:[{error:'denied'}]}},1);console.log('PASS partial success refreshes only after confirmed account success');
 let r=await route('prism_frontend/src/app/api/analytics/collect/[platform]/route.ts',{ok:true,status:200,json:async()=>fail});assert.equal(r.body.success,false);assert.equal(r.body.data.failed,2);console.log('PASS POST proxy rejects legacy all-failed200 and preserves structured errors');
 r=await route('prism_frontend/src/app/api/analytics/collect/[platform]/route.ts',{ok:false,status:403,json:async()=>({detail:'upstream denied'})});assert.equal(r.status,403);assert.equal(r.body.error,'upstream denied');console.log('PASS POST proxy preserves non200 backend reason');
 r=await route('prism_frontend/src/app/api/analytics/collect/[platform]/route.ts',{ok:true,status:200,json:async()=>{throw Error('html')}});assert.equal(r.body.success,false);assert.match(r.body.error,/非 JSON/);console.log('PASS POST proxy fails closed on nonJSON');
 r=await route('prism_frontend/src/app/api/analytics/videos/route.ts',{ok:false,status:500,json:async()=>({detail:'database unavailable'})},'GET');assert.equal(r.status,500);assert.equal(r.body.success,false);assert.equal(r.body.error,'database unavailable');console.log('PASS GET proxy no longer disguises backend500 as success');
 for(const f of [page,'prism_frontend/src/app/api/analytics/collect/[platform]/route.ts','prism_frontend/src/app/api/analytics/videos/route.ts'])assert.equal(transpile(fs.readFileSync(path.join(root,f),'utf8'),f).diagnostics.length,0);
 console.log('PASS all three TypeScript/TSX files transpile without diagnostics');
})().catch(e=>{console.error(e);process.exitCode=1});
