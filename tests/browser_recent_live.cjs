// Production HTTP with test-owned conversations. Pause individual packets, never synthesize a response.
const {chromium}=require('playwright');
const {randomBytes,createHash}=require('node:crypto');
const {execFileSync}=require('node:child_process');
const fs=require('node:fs');
const path=require('node:path');
const out=process.argv[2];
const width=Number(process.argv[3]);
const base='http://127.0.0.1:'+(width===390?24769:24767)+'/';
const hash=buffer=>createHash('sha256').update(buffer).digest('hex');
const sleep=ms=>new Promise(ok=>setTimeout(ok,ms));
const check=(value,code)=>{if(!value)throw Error(code)};
const token=()=>randomBytes(8).toString('hex');
const r={width,passed:false,cleanup:false,stage:'start',errors:0,skillReads:0,requests:[],turns:[]};
const start=Date.now();
function stage(name){
 r.stage=name;
 fs.writeFileSync(out,JSON.stringify(r,null,2));
 console.log(width,name);
}
function video(color,seconds){
 return execFileSync('ffmpeg',['-v','error','-nostdin','-f','lavfi','-i',
   'color='+color+':s=320x180:d='+seconds,'-c:v','libx264','-threads','1','-an',
   '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1']);
}
async function run(browser){
 const ctx=await browser.newContext({viewport:{width,height:850},baseURL:base});
 const page=await ctx.newPage(),api=ctx.request,owned=new Set();
 const cdp=await ctx.newCDPSession(page);
 let paused=null,rule=null;
 const json=async response=>{check(response.ok(),'http_'+response.status());return response.json()};
 const get=async p=>json(await api.get('api/'+p));
 const post=async(p,data={})=>json(await api.post('api/'+p,{data}));
 const input=page.locator('.composer textarea');
 const enabled=()=>page.locator('.composer textarea:enabled').waitFor();
 const menu=async()=>{const button=page.getByLabel('打开会话列表');if(await button.isVisible())await button.click()};
 const select=async(label,id)=>{
  await menu();
  await page.locator('.thread-list button').filter({hasText:label}).first().click();
  await page.waitForFunction(id=>new URL(location.href).searchParams.get('thread')===id&&
   document.querySelector('.composer textarea:enabled'),id);
 };
 const lifecycle=async value=>{
  for(let count=0;value.state==='pending'&&count<80;count++){
   await sleep(250);value=await get('lifecycle/'+value.operation_id);
  }
  check(value.state!=='pending'&&value.state!=='refused','lifecycle');
 };
 const attach=buffer=>page.locator('.composer input[type=file]:enabled').setInputFiles({
   name:'sample.mp4',mimeType:'video/mp4',buffer});
 const done=()=>page.locator('.attachments .succeeded').waitFor({state:'attached'});
 const hold=(regex,stage)=>{
  let notify;
  const ready=new Promise(ok=>notify=ok);
  rule={regex,stage,notify};
  return async()=>{
   for(let i=0;i<200&&!paused;i++)await sleep(70);
   check(paused,'request_not_observed');
   await ready;
  };
 };
 const release=async()=>{
  if(!paused)return;
  const event=paused;paused=null;
  await cdp.send(event.responseStatusCode?'Fetch.continueResponse':'Fetch.continueRequest',{requestId:event.requestId});
 };
 page.setDefaultTimeout(15000);
 page.on('pageerror',()=>r.errors++);
 page.on('request',req=>{
  const url=new URL(req.url());
  if(url.pathname==='/api/user-skills'&&req.method()==='GET')r.skillReads++;
  if(req.method()==='POST'&&url.pathname.endsWith('/turns')){
   const data=req.postDataJSON();
   r.requests.push({id:url.pathname.split('/').at(-2),digest:hash(data.message),files:data.attachments.map(v=>v.sha256)});
  }
 });
 cdp.on('Fetch.requestPaused',async e=>{
  const kind=e.responseStatusCode?'Response':'Request';
  if(rule&&rule.stage===kind&&e.request.method==='POST'&&rule.regex.test(new URL(e.request.url).pathname)){
   paused=e;const prev=rule;rule=null;prev.notify();return;
  }
  try{await cdp.send(kind==='Response'?'Fetch.continueResponse':'Fetch.continueRequest',{requestId:e.requestId})}catch{r.errors++}
 });
 try{
  stage('prepare');
  const dist=process.env.VELA_ACCEPTANCE_WEB_DIST;
  r.web=dist?'candidate_static_live_api':'deployed';
  if(dist){
   const root=fs.realpathSync(dist);
   const serve=async route=>{
    const relative=decodeURIComponent(new URL(route.request().url()).pathname);
    const file=fs.realpathSync(path.join(root,relative==='/'?'index.html':relative));
    check(file.startsWith(root+path.sep),'static_path');
    await route.fulfill({path:file});
   };
   await page.route(/^http:\/\/127\.0\.0\.1:(24767|24769)\/(?:\?.*|assets\/.*)?$/,serve);
  }
  await get('session');
  await post('auth/register',{username:'vela.live.'+token().slice(0,12),password:token()+token()});
  const harness=(await get('catalog/harnesses')).find(x=>x.id==='codex');
  const make=async title=>{
   const v=await post('threads',{title,harness:'codex',model:harness.default_model,reasoning_level:'standard'});
   owned.add(v.id);return v.id;
  };
  const a=await make('HD A'),b=await make('HD B');
  const first=video('red',1),second=video('blue',2);
  const labelA='A 保留未发草稿',labelB='请用 ffprobe 实测我上传的视频，回复宽高和秒数，禁止联网或生成媒体。';
  await cdp.send('Fetch.enable',{patterns:[
   {urlPattern:base+'api/uploads*',requestStage:'Response'},
   {urlPattern:base+'api/threads/*/turns',requestStage:'Request'},
   {urlPattern:base+'api/threads',requestStage:'Response'}]});
  await page.goto('?thread='+a);
  await enabled();
  r.initialReads=r.skillReads;
  stage('hold_upload');
  await input.fill(labelA);
  const uploadStarted=hold(/\/api\/uploads(?:\/complete)?$/,'Response');
  await attach(first);await uploadStarted();
  await select('HD B',b);
  check(await input.inputValue()===''&&await page.locator('.attachments').count()===0,'leaked_from_a');
  await input.fill(labelB);await attach(second);await done();
  await release();await select('HD A',a);await done();
  check(await input.inputValue()===labelA,'lost_a');
  r.uploadIsolation=true;
  stage('reject_send');
  const request=hold(new RegExp('/'+a+'/turns$'),'Request');
  await input.press('Enter');await request();
  await select('HD B',b);
  check(await input.inputValue()===labelB,'lost_b');
  await lifecycle(await post('threads/'+a+'/archive'));
  const rejected=page.waitForResponse(res=>res.request().method()==='POST'&&new URL(res.url()).pathname.endsWith('/'+a+'/turns'));
  await release();
  r.rejection=(await rejected).status();
  await lifecycle(await post('threads/'+a+'/unarchive'));
  check([404,409,422].includes(r.rejection),'send_not_rejected');
  check(await input.inputValue()===labelB,'rejection_crossed');
  const sentB=page.waitForResponse(res=>res.request().method()==='POST'&&new URL(res.url()).pathname.endsWith('/'+b+'/turns'));
  await input.press('Enter');
  const turnB=await json(await sentB);r.turns.push(turnB.id);
  await select('HD A',a);
  await page.locator('.composer-shell .interaction-error').waitFor();
  await done();
  check(await input.inputValue()===labelA,'not_restored');
  check(r.requests.length===2&&r.requests[0].id===a&&r.requests[1].id===b&&
    r.requests[0].digest===hash(labelA)&&r.requests[1].digest===hash(labelB)&&
    r.requests[0].files.join()===hash(first)&&r.requests[1].files.join()===hash(second),'payload_mismatch');
  r.rejectionIsolation=true;
  stage('hold_create');
  await menu();await page.locator('.new-thread').click();await enabled();
  check(await input.inputValue()===''&&await page.locator('.attachments').count()===0,'new_inherited');
  const creation=hold(/^\/api\/threads$/,'Response');
  const labelD='请用 Python 计算 123 乘以 45，只简短回复结果，不联网。';
  await input.fill(labelD);await input.press('Enter');await creation();
  await input.fill('D second');
  await select('HD B',b);await input.fill('B next');
  const sentD=page.waitForResponse(res=>res.request().method()==='POST'&&new URL(res.url()).pathname.endsWith('/turns'));
  await release();
  const turnD=await json(await sentD);const d=turnD.thread_id;
  owned.add(d);r.turns.push(turnD.id);
  check(d!==a&&d!==b&&r.requests.length===3&&r.requests[2].id===d&&r.requests[2].digest===hash(labelD),'new_wrong_target');
  check(new URL(page.url()).searchParams.get('thread')===b && await input.inputValue()==='B next','focus_hijacked');
  await menu();
  const buttons=page.locator('.thread-list button');
  const third=buttons.filter({hasNotText:/HD A|HD B/}).first();
  await third.click();
  await page.waitForFunction(id=>new URL(location.href).searchParams.get('thread')===id&&document.querySelector('.composer textarea:enabled'),d);
  check(await input.inputValue()==='D second','lost_followup');
  r.creationIsolation=true;
  r.initialSingleRead=r.initialReads===1;
  r.navigationReads=r.skillReads-r.initialReads;
  check(r.navigationReads===0,'navigation_skill_reads');
  if(dist)check(r.initialSingleRead,'startup_skill_reads');
  stage('real_turns');
  for(const id of r.turns){
   for(let i=0;i<180;i++){
    const t=await get('turns/'+id);
    if(t.state==='COMPLETED')break;
    check(!['FAILED','CANCELLED','WAITING_USER'].includes(t.state)&&i<179,'turn_not_completed');
    await sleep(1000);
   }
  }
  check((await get('threads/'+a+'/turns')).length===0,'a_accepted');
  check((await get('threads/'+b+'/turns')).length===1&&(await get('threads/'+d+'/turns')).length===1,'turn_counts');
  check(r.errors===0,'page_errors');
  execFileSync('.venv/bin/python',['tests/observe_recent_turns.py',out],{stdio:'pipe'});
  r.observation=JSON.parse(fs.readFileSync(out+'.observed','utf8'));
  check(r.observation.every(x=>x.ok),'observation_failed');
  r.passed=true;
  stage('complete');
 }catch(e){
  r.failure=/^[a-z0-9_]+$/.test(e.message)?e.message:e.name;
  r.line=Number(e.stack?.match(/browser_recent_live.cjs:(\d+)/)?.[1]);
 }finally{
  rule=null;
  try{await release()}catch{}
  await page.close();
  const failures=[];
  for(const tid of owned){
   try{
    const turns=await get('threads/'+tid+'/turns');
    if(turns.some(t=>!['FAILED','COMPLETED','CANCELLED'].includes(t.state)))await post('threads/'+tid+'/stop-all');
    for(let i=0;i<90;i++){
     const deleted=await api.delete('api/threads/'+tid);
     if(deleted.status()===409){await sleep(400);continue}
     if(deleted.status()!==204)await lifecycle(await json(deleted));
     owned.delete(tid);break;
    }
   }catch(e){failures.push(e.name)}
  }
  r.cleanup=failures.length===0&&owned.size===0;
  r.elapsed=(Date.now()-start)/1000;
  await ctx.close();
  fs.writeFileSync(out,JSON.stringify(r,null,2));
  console.log(JSON.stringify({...r,turns:r.turns.length,requests:r.requests.length}));
 }
}
(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try{await run(browser)}finally{await browser.close()}
 if(!r.passed||!r.cleanup)process.exitCode=1;
})().catch(error=>{console.log(error.name);process.exitCode=2});
