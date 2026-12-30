const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const dist=process.env.TEST_WEB_DIST||path.resolve(__dirname,'../web/dist');

async function check(browser,width,mode){
 const page=await browser.newPage({viewport:{width,height:840}});
 const id='a'.repeat(32),errors=[];
 let reads=0,posts=0,statusReads=0;
 const start=Date.now()-426000;
 let done=false;
 const other='b'.repeat(32);
 let release,started,finish;
 const held=new Promise(resolve=>{release=resolve});
 const requested=new Promise(resolve=>{started=resolve});
 const finished=new Promise(resolve=>{finish=resolve});
 page.on('pageerror',err=>errors.push(err.message));
 await page.addInitScript(()=>{globalThis.__TASK_CLIENT_MODE__=true;globalThis.__ALI_CHAT_URL__='../'});
 await page.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());
  if(!url.pathname.startsWith('/api/')){
   const file=path.resolve(dist,url.pathname==='/'?'index.html':'.'+url.pathname);
   if(!file.startsWith(dist+path.sep))return route.abort();
   return route.fulfill({path:file});
  }
  if(request.method()==='POST')posts++;
  const send=(json,status=200)=>route.fulfill({json,status});
  if(url.pathname.endsWith('/session'))return send({ready:true});
  if(url.pathname.endsWith('/catalog/harnesses'))return send([{id:'codex',available:true,models:[]}]);
  if(url.pathname.endsWith('/tasks/catalog'))return send({max_priority:3,operations:[]});
  if(url.pathname.endsWith('/tasks'))return send({items:[
   {task_id:other,title:'Second task',status:'SUCCEEDED',created_at:new Date().toISOString()}]});
  if(url.pathname.endsWith('/'+other))return send({task_id:other,status:'SUCCEEDED',
    pending_actions:[],result:{text:'SECOND_RESULT',artifacts:[]}});
  if(mode==='switch'&&url.pathname.endsWith('/result')||
     mode==='delete'&&request.method()==='DELETE'){
   started();await held;
   try{await send(mode==='delete'?{state:'pending'}:{text:'STALE_RESULT',artifacts:[]})}
   finally{finish()}
   return;
  }
  if(mode==='delete'&&url.pathname.endsWith('/'+id))return send({task_id:id,status:'SUCCEEDED',
   pending_actions:[],result:{text:'INITIAL_RESULT',artifacts:[]}});
  if(url.pathname.endsWith('/result')){
   reads++;
   if(reads<=(mode==='bounded'?4:1))return send({detail:'service_temporarily_unavailable'},503);
   return send({text:'PROBE_RECOVERED',artifacts:[]});
  }
  if(url.pathname.endsWith('/'+id)){
   if(mode==='elapsed'){
    const times={task_id:id,created_at:new Date(start).toISOString(),updated_at:new Date(start+5000).toISOString()};
    if(done)return send({...times,status:'SUCCEEDED',completed_at:new Date(start+430000).toISOString(),work_summary:{
     completed:2,total:2,groups:[{id:'media',label:'内容生成',state:'completed',items:{audio:1,video:1},total:2,completed:2}]},
     result:{text:'OK',artifacts:[{id:'file',path:'sample.mp4',mime:'video/mp4',size:1024}]}});
    if(statusReads++)return route.fulfill({status:304});
    return send({...times,status:'RUNNING',generation:1,poll_after_ms:300,poll_after_max_ms:400});
   }
   if(++statusReads===1)return send({task_id:id,status:'PROJECTION_PENDING',generation:4,retry_after_ms:100},202);
   // The projection may become ready without changing its generation.
   if(request.headers()['if-none-match'])return route.fulfill({status:304});
   return send({task_id:id,status:'SUCCEEDED',generation:4,poll_after_ms:mode==='bounded'?600:2000,pending_actions:[]});
  }
  return send({items:[]});
 });
 await page.goto('http://127.0.0.1:24986/?mode=tasks&task='+id);
 if(mode==='elapsed'){
  const clock=page.locator('.task-facts span').first();
  const initial=await clock.innerText({timeout:5000});
  assert.match(initial,/提交至今 7 分/);
  await page.waitForFunction(text=>document.querySelector('.task-facts span')?.innerText!==text,initial,{timeout:3500});
  assert.ok(statusReads>1);
  done=true;
  await page.getByText('总耗时 7 分 10 秒',{exact:true}).waitFor({timeout:5000});
  await page.waitForTimeout(1100);
  assert.equal(await clock.innerText(),'总耗时 7 分 10 秒');
  const overview=page.locator('.vela-console');
  assert.equal(await overview.locator('canvas').count(),0);
  assert.equal(await overview.getByText('已完成',{exact:true}).count(),1);
  assert.match(await overview.locator('.task-work-compact').innerText(),/音频 1 · 视频 1/);
  assert.ok(await overview.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  assert.ok(await page.locator('.task-deliverables + .task-result').isVisible());
  assert.deepEqual(errors,[]);
  console.log(width,mode,'passed');
  await page.close();return;
 }
 if(mode==='switch'||mode==='delete'){
  if(mode==='delete')await page.getByRole('button',{name:'删除任务'}).click();
  await requested;
  await page.getByText('Second task',{exact:true}).click();
  await page.getByText('SECOND_RESULT').waitFor();
  release();await finished;await page.waitForTimeout(200);
  assert.equal(new URL(page.url()).searchParams.get('task'),other);
  assert.equal(await page.getByText('SECOND_RESULT').count(),1);
  assert.equal(await page.getByText('STALE_RESULT').count(),0);
  assert.deepEqual(errors,[]);
  console.log(width,mode,'passed');
  await page.close();return;
 }
 await page.getByRole('alert').filter({hasText:'任务结果读取失败'}).waitFor({timeout:5000});
 if(mode==='bounded'){
  await page.waitForFunction(()=>{
   const alert=document.querySelector('[role=alert]')?.textContent;
   return alert?.includes('任务结果读取失败')&&!alert.includes('自动重试读取');
  });
  await page.waitForTimeout(750);
  assert.equal(reads,4);
  await page.getByRole('button',{name:'重新读取结果'}).click();
 }
 await page.getByText('PROBE_RECOVERED').waitFor({timeout:8000});
 assert.equal(reads,mode==='bounded'?5:2);
 assert.equal(posts,0);
 assert.equal(await page.getByRole('alert').count(),0);
 assert.deepEqual(errors,[]);
 console.log(width,mode,'passed');
 await page.close();
}
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{await Promise.all([check(browser,390,'elapsed'),check(browser,1280,'elapsed'),check(browser,1280,'automatic'),check(browser,390,'bounded'),check(browser,1280,'switch'),check(browser,1280,'delete')]);}
 finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
