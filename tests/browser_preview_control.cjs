const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');

(async()=>{let browser;try{
 browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:390,height:844}}),errors=[];page.on('pageerror',error=>errors.push(error.message));
 const now=new Date().toISOString(),thread={id:'preview-thread',title:'预览协议测试',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',updated_at:now,latest_turn_id:'preview-turn',latest_turn_state:'RUNNING'},turn={id:'preview-turn',thread_id:'preview-thread',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',state:'RUNNING',updated_at:now};
 let service={id:'preview-job',name:'site-preview',status:'running',lifecycle:'service',preview_port:4173,pid:123,log_tail:''},stopped=0,grants=0;
 const json=(route,value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
 await page.route('**/api/**',async route=>{const request=route.request(),url=new URL(request.url()),path=url.pathname;
  if(path.endsWith('/api/session'))return json(route,{ready:true,authentication_required:false,authenticated:false,user:null});
  if(path.endsWith('/api/catalog/harnesses'))return json(route,[{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/api/threads'))return json(route,[thread]);
  if(path.endsWith('/api/threads/preview-thread/turns'))return json(route,[turn]);
  if(path.endsWith('/api/threads/preview-thread/items'))return json(route,[]);
  if(path.endsWith('/api/turns/preview-turn/background-jobs'))return json(route,[service]);
  if(path.endsWith('/api/threads/preview-thread/sandbox/ports/4173/grant')){grants+=1;return json(route,{id:'grant',port:4173,preview_url:'/api/sandbox-preview/grant/'})}
  if(path.endsWith('/api/turns/preview-turn/background-jobs/preview-job/stop')){stopped+=1;service={...service,status:'stopped'};return json(route,service)}
  if(path.endsWith('/api/sandbox-preview/grant')&&request.method()==='DELETE')return json(route,{revoked:true});
  if(path.includes('/events'))return route.fulfill({status:200,contentType:'text/event-stream',body:': keepalive\n\n'});
  if(path.includes('/interactions')||path.includes('/project-files')||path.includes('/job-group-drafts')||path.includes('/job-waits')||path.includes('/media/')||path.includes('/sites')||path.endsWith('/pause'))return json(route,path.endsWith('/pause')?{thread_id:thread.id,state:'RUNNING',generation:0}:[]);
  return json(route,[]);
 });
 await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:24767/');await page.locator('.topbar .mobile-only').click();await page.locator('.thread-select').filter({hasText:'预览协议测试'}).click();
 const card=page.locator('.conversation-controls .background-job').filter({hasText:'site-preview'});await card.waitFor();
 assert.match(await card.textContent(),/预览服务/);await card.getByRole('button',{name:'获取预览地址'}).click();
 const link=card.getByRole('link',{name:'打开预览'});await link.waitFor();assert.equal(await link.getAttribute('href'),new URL('api/sandbox-preview/grant/',page.url()).toString());assert.equal(grants,1);
 const root=process.env.TEST_EVIDENCE_ROOT||'.data/evidence/browser';fs.mkdirSync(root,{recursive:true});await page.screenshot({path:`${root}/preview-control-mobile.png`,fullPage:true});
 await card.getByRole('button',{name:'停止预览'}).click();await page.waitForFunction(()=>document.querySelector('.background-job')?.innerText.includes('已停止'));assert.equal(stopped,1);
 await page.setViewportSize({width:1280,height:900});await page.screenshot({path:`${root}/preview-control-desktop.png`,fullPage:true});assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,owner_preview_url:true,out_of_band_stop:true,mobile:true,desktop:true,page_errors:0}));
}finally{await browser?.close()}})().catch(error=>{console.error(error);process.exit(1)});
