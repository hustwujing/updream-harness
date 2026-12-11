const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{let browser;try{
 browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1280,height:800}}),errors=[];
 page.on('pageerror',error=>errors.push(error.message));
 const threadId='6'.repeat(32),oldTurn='7'.repeat(32),newTurn='8'.repeat(32),now=new Date().toISOString();
 const thread={id:threadId,title:'发送延迟测试',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',latest_turn_id:oldTurn,latest_turn_state:'COMPLETED',updated_at:now};
 let requestStarted=0,submitted=false,appendAttempts=0;
 await page.route('**/api/**',async route=>{const request=route.request(),pathname=new URL(request.url()).pathname,method=request.method(),json=(value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
  if(pathname.endsWith('/api/session'))return json({ready:true,ingress:'direct',authenticated:false,user:null});
  if(pathname.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(pathname.endsWith('/api/user-skills'))return json({items:[]});
  if(pathname.endsWith(`/api/threads/${threadId}/turns`)&&method==='POST'){
   requestStarted=Date.now();await new Promise(resolve=>setTimeout(resolve,600));submitted=true;
   return json({id:newTurn,thread_id:threadId,state:'QUEUED',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',created_at:now,updated_at:now});
  }
  if(pathname.endsWith(`/api/threads/${threadId}/turns`))return json([{id:oldTurn,thread_id:threadId,state:'COMPLETED',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',created_at:now,updated_at:now},...(submitted?[{id:newTurn,thread_id:threadId,state:'QUEUED',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',created_at:now,updated_at:now}]:[])]);
  if(pathname.endsWith(`/api/turns/${newTurn}/inputs`)&&method==='POST'){appendAttempts+=1;return json({detail:'input_delivery_failed'},409)}
  if(pathname.endsWith(`/api/threads/${threadId}/pause`))return json({state:'RUNNING'});
  if(pathname.endsWith(`/api/threads/${threadId}/read`))return json({read_turn_id:oldTurn});
  if(pathname.endsWith('/api/threads'))return json([thread]);
  if(pathname.includes(`/api/threads/${threadId}/`))return json([]);
  if(pathname.includes('/events'))return route.fulfill({status:200,contentType:'text/event-stream',body:''});
  return json([]);
 });
 await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24767/')+`?thread=${threadId}`);
 const input=page.getByPlaceholder('输入消息，描述你要完成的任务…');await input.waitFor();
 await input.fill('立即发送');const pressed=Date.now();await input.press('Enter');
 await page.waitForFunction(()=>document.querySelector('.composer textarea')?.value==='');
 const cleared=Date.now()-pressed;
 assert.ok(cleared<150,`input clear took ${cleared}ms`);
 assert.ok(requestStarted>=pressed&&requestStarted-pressed<150,`request start took ${requestStarted-pressed}ms`);
 await input.fill('下一条草稿');assert.equal(await input.inputValue(),'下一条草稿');
 await page.waitForTimeout(700);assert.equal(await input.inputValue(),'下一条草稿');
 await input.press('Enter');await page.getByRole('alert').waitFor();
 assert.equal(await input.inputValue(),'下一条草稿');assert.equal(appendAttempts,1);
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,optimistic_clear_ms:cleared,request_start_ms:requestStarted-pressed,next_draft_editable:true,failed_draft_restored:true}));
}finally{await browser?.close()}})().catch(error=>{console.error(error);process.exit(1)});
