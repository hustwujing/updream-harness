const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{
 const b=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{
 const baseURL='http://127.0.0.1:'+Number(process.argv[2])+'/';
 const c=await b.newContext({baseURL}),p=await c.newPage();
 assert.ok(process.env.APPROVAL_FIXTURE_ID);
 assert.equal((await (await c.request.get('approval-test-instance')).json()).id,process.env.APPROVAL_FIXTURE_ID);
 const session=await c.newCDPSession(p);
 await session.send('Performance.enable');
 let errors=0,requests=0,failed=0;const counts={};
 p.on('pageerror',()=>errors++);
 p.on('request',r=>{if(r.url().includes('/api/')){requests++;const path=new URL(r.url()).pathname.split('/').at(-1);const k=/^[a-z-]+$/.test(path)?path:'other';counts[k]=(counts[k]??0)+1}});
 p.on('response',r=>{if(r.status()>=500)failed++});
 await c.request.get('/api/session');
 async function post(path,data){const r=await c.request.post('api/'+path,{data});assert.equal(r.status(),200);return r.json()}
 const threads=[];
 for(const i of [0,1]){
  const t=await post('threads',{harness:'codex',model:'gpt-5.6',reasoning_level:'standard',title:'Review'+i});
  threads.push(t.id);
  await post('threads/'+t.id+'/turns',{message:'Message'+i,idempotency_key:'isolated-journey-'+i});
 }
 const hours=Number(process.env.BROWSER_VIRTUAL_HOURS||0);
 if(hours)await p.clock.install();
 const samples=[],apiTimes=[];
 p.on('requestfinished',r=>{
  const url=new URL(r.url()),t=r.timing();
  if(url.pathname.includes('/api/')&&!url.pathname.endsWith('/events')&&t.responseEnd>0)
   apiTimes.push(t.responseEnd);
 });
 await p.goto('/');
 const ms=[];
 let lastPanel;
 p.on('response',r=>{
  if(new URL(r.url()).pathname.endsWith('/workspace/panels')&&r.ok())lastPanel=r.url();
 });
 for(let i=0;i<180;i++){
  const which=i%2,button=p.locator('.thread-select').filter({hasText:'Review'+which});
  await button.waitFor({timeout:5000});
  lastPanel=null;
  const start=Date.now();
  await button.click();
  await p.locator('.user-message').filter({hasText:'Message'+which}).first().waitFor({timeout:5000});
  ms.push(Date.now()-start);
  assert.equal(await p.locator('.user-message').filter({hasText:'Message'+(1-which)}).count(),0);
  if([9,29,59,119,179].includes(i)){
   await p.waitForTimeout(450);
   assert.ok(lastPanel?.includes(threads[which]),"the settled thread must receive its panels");
   await session.send('HeapProfiler.collectGarbage');
   let m=Object.fromEntries((await session.send('Performance.getMetrics')).metrics.map(v=>[v.name,v.value]));
   samples.push(m);
   console.log(JSON.stringify({switches:i+1,requests,errors,failed,heap:m.JSHeapUsedSize,nodes:m.Nodes,listeners:m.JSEventListeners}));
  }
 }
 ms.sort((a,b)=>a-b);console.log(JSON.stringify({median:ms[89],p95:ms[170],max:ms[179],counts}));
 assert.equal(errors+failed,0);
 assert.equal(counts['execution-graph']||0,0);
 assert.equal(counts.items||0,0,'initial page must arrive with the Turn snapshot');
 assert.ok(counts.turns>=180&&counts.turns<220,'opening a stream must not double the reads');
 assert.ok(counts.controls>=180&&counts.panels>0);
 await p.getByRole('button',{name:'打开运行图'}).click();
 await p.locator('.execution-graph-canvas').waitFor({timeout:6000});
 assert.equal(counts['execution-graph'],1);
 await p.getByRole('button',{name:'关闭运行图'}).click();
 const afterClose=counts['execution-graph'];
 await p.waitForTimeout(6200);
 assert.equal(counts['execution-graph'],afterClose);
 console.log('first open and closed polling verified');
 if(process.env.PERFORMANCE_GATE==='1'){
  assert.ok(ms[170]<100,'switch P95 exceeded 100 ms');
  assert.ok(apiTimes.length>=180,'insufficient API coverage');
  apiTimes.sort((a,b)=>a-b);
  const apiP95=apiTimes[Math.ceil(apiTimes.length*.95)-1];
  console.log(JSON.stringify({apiP95,observed:apiTimes.length}));
  assert.ok(apiP95<300,'local API P95 exceeded 300 ms');
  assert.ok(samples.at(-1).JSHeapUsedSize-samples[1].JSHeapUsedSize<8*1024*1024,'retained heap grew');
  assert.ok(samples.at(-1).JSEventListeners-samples[1].JSEventListeners<100,'listener leak');
 }
 if(hours){
  const baseline=samples.at(-1);
  for(let i=0;i<hours*60;i++){
   await p.clock.fastForward(60000);
   await p.waitForTimeout(35);
  }
  await session.send('HeapProfiler.collectGarbage');
  const m=Object.fromEntries((await session.send('Performance.getMetrics')).metrics.map(v=>[v.name,v.value]));
  console.log(JSON.stringify({virtualHours:hours,errors,failed,heap:m.JSHeapUsedSize,nodes:m.Nodes,listeners:m.JSEventListeners}));
  assert.equal(errors+failed,0);
  assert.equal(counts['execution-graph'],afterClose);
  assert.ok(m.JSHeapUsedSize-baseline.JSHeapUsedSize<8*1024*1024);
  assert.ok(m.JSEventListeners-baseline.JSEventListeners<100);
 }
 }finally{await b.close()}
})().catch(e=>{console.error(e.message.slice(0,120));process.exitCode=1});
