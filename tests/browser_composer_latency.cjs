const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{let browser;try{
 browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1280,height:800}}),errors=[];
 page.on('pageerror',error=>errors.push(error.message));
 const threadId='6'.repeat(32),oldTurn='7'.repeat(32),newTurn='8'.repeat(32),now=new Date().toISOString();
 const thread={id:threadId,title:'发送延迟测试',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',latest_turn_id:oldTurn,latest_turn_state:'COMPLETED',updated_at:now};
 const uploaded=new Map(),sent=[],appended=[];
 let requestStarted=0,submitted=false,appendAttempts=0,closing=false,queued=[],refused=0,fallback=0,readFailures=0;
 await page.route('**/api/**',async route=>{const request=route.request(),pathname=new URL(request.url()).pathname,method=request.method(),json=(value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
  if(pathname.endsWith('/api/uploads')){
   const name=new URL(request.url()).searchParams.get('name'),body=request.postDataBuffer();
   const sha256=require('node:crypto').createHash('sha256').update(body).digest('hex');
   uploaded.set(name,body.toString());
   return json({name,sha256,object_ref:'sha256:'+sha256,size:body.length,mime:'image/png'});
  }
  if(pathname.endsWith('/api/session'))return json({ready:true,ingress:'direct',authenticated:false,user:null});
  if(pathname.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(pathname.endsWith('/api/user-skills'))return json({items:[]});
  if(pathname.endsWith(`/api/threads/${threadId}/turns`)&&method==='POST'){
   if(request.postDataJSON().message==='拒收后排队'){
    fallback++;
    return json({id:'a'.repeat(32),thread_id:threadId,state:'QUEUED',created_at:now,updated_at:now});
   }
   if(request.postDataJSON().message==='入口容量测试'){
    return route.fulfill({status:429,headers:{'Retry-After':'7','X-Request-Id':'probe'},
     json:{detail:'request_capacity_exhausted'}});
   }
   if(closing){
    queued.push(request.postDataJSON());
    if(queued.length===1)return route.abort('failed');
    return json({id:'9'.repeat(32),thread_id:threadId,state:'QUEUED',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',created_at:now,updated_at:now});
   }
   requestStarted=Date.now();await new Promise(resolve=>setTimeout(resolve,600));submitted=true;
   return json({id:newTurn,thread_id:threadId,state:'QUEUED',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',created_at:now,updated_at:now});
  }
  if(pathname.endsWith(`/api/threads/${threadId}/turns`)&&queued.length===2){
   readFailures++;
   return json({detail:'service_temporarily_unavailable'},503);
  }
  if(pathname.endsWith(`/api/threads/${threadId}/turns`))return json([{id:oldTurn,thread_id:threadId,state:'COMPLETED',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',created_at:now,updated_at:now},...(submitted?[{id:newTurn,thread_id:threadId,state:closing?'CHECKPOINTING':'QUEUED',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',created_at:now,updated_at:now}]:[])]);
  if(pathname.endsWith(`/api/turns/${newTurn}/inputs`)&&method==='POST'){
   if(request.postDataJSON().message==='拒收后排队'){
    refused++;
    return json({detail:'turn_not_accepting_input'},409);
   }
   if(request.postDataJSON().message==='追加回执丢失'){
    appended.push(request.postDataJSON());
    if(appended.length===1)return route.abort('failed');
    return json({id:'input-id',status:'delivered'});
   }
   appendAttempts+=1;sent.push(request.postDataJSON().attachments);await page.waitForTimeout(300);return json({detail:'input_delivery_failed'},409)}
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
 await page.setViewportSize({width:390,height:844});
 const paste=values=>input.evaluate((element,values)=>{
  const transfer=new DataTransfer();
  for(const value of values)transfer.items.add(new File([value],'image.png',{type:'image/png'}));
  element.dispatchEvent(new ClipboardEvent('paste',{clipboardData:transfer,bubbles:true,cancelable:true}));
 },values);
 const uploadedCount=count=>page.waitForFunction(n=>document.querySelectorAll('.attachments .succeeded').length===n,count);
 await paste(['a','b']);await paste(['c']);
 await page.locator('.composer input[type=file]').setInputFiles({name:'image.png',mimeType:'image/png',buffer:Buffer.from('d')});
 await uploadedCount(4);
 await input.press('Enter');await paste(['e']);await page.getByRole('alert').waitFor();
 await uploadedCount(5);
 const names=['image.png','image (2).png','image (3).png','image (4).png','image (5).png'];
 assert.deepEqual(sent[0].map(file=>file.name),names.slice(0,4));
 assert.deepEqual(names.map(name=>uploaded.get(name)),['a','b','c','d','e']);
 assert.deepEqual(await page.locator('.attachments button').evaluateAll(nodes=>nodes.map(n=>n.ariaLabel)),names.map(n=>'移除 '+n));
 await page.getByLabel('移除 image (2).png',{exact:true}).click();
 await paste(['f']);await uploadedCount(5);assert.equal(uploaded.get(names[1]),'f');
 assert.equal(await input.inputValue(),'下一条草稿');assert.equal(appendAttempts,1);
 await page.reload();await input.waitFor();
 const fallbackQueued=page.waitForResponse(response=>response.request().method()==='POST'&&response.url().endsWith('/turns'));
 await input.fill('拒收后排队');await input.press('Enter');await fallbackQueued;
 assert.equal(refused,1);assert.equal(fallback,1);
 await page.reload();await input.waitFor();
 await input.fill('追加回执丢失');await input.press('Enter');
 await page.waitForFunction(()=>document.querySelector('.composer textarea')?.value==='追加回执丢失');
 const saveddelivered=await page.evaluate(()=>sessionStorage.getItem('sandbox-harness:pending-chat:v1'));
 assert.ok(saveddelivered&&!saveddelivered.includes('追加回执丢失'));
 submitted=false; // no active turn after reload, retry must still use the original endpoint
 await page.reload();await input.waitFor();
 await input.fill('追加回执丢失');
 const delivered=page.waitForResponse(response=>response.request().method()==='POST'&&response.url().endsWith('/inputs'));
 await input.press('Enter');await delivered;
 assert.equal(appended.length,2);
 assert.ok(appended[0].idempotency_key);
 assert.deepEqual(appended[0],appended[1]);
 submitted=true;closing=true;
 await page.reload();
 const next=page.getByRole('button',{name:'发送到下一轮',exact:true});await next.waitFor();
 await input.fill('入口容量测试');await next.click();
 await page.getByText('当前请求过多，请在 7 秒后重试。（排查编号：probe）',{exact:true}).waitFor();
 assert.equal(await input.inputValue(),'入口容量测试');
 await input.fill('保存期间发送');
 await next.click();
 await page.waitForFunction(()=>document.querySelector('.composer textarea')?.value==='保存期间发送');
 const savedaccepted=await page.evaluate(()=>sessionStorage.getItem('sandbox-harness:pending-chat:v1'));
 assert.ok(savedaccepted&&!savedaccepted.includes('保存期间发送'));
 await page.reload();await next.waitFor();
 await input.fill('保存期间发送');
 const accepted=page.waitForResponse(response=>response.request().method()==='POST'&&response.url().endsWith('/turns'));
 await next.click();await accepted;
 for(let i=0;i<40&&!readFailures;i++)await page.waitForTimeout(50);
 assert.ok(readFailures>0);
 await page.waitForTimeout(350);
 assert.equal(await input.inputValue(),'');
 assert.equal(await page.evaluate(()=>sessionStorage.getItem('sandbox-harness:pending-chat:v1')),null);
 assert.equal(queued.length,2);
 assert.ok(queued[0].idempotency_key);
 assert.deepEqual(queued[0],queued[1]);
 assert.equal(queued[0].delivery_mode,'queue');
 assert.equal(queued[0].message,'保存期间发送');
 assert.equal(appendAttempts,1);
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,optimistic_clear_ms:cleared,request_start_ms:requestStarted-pressed,next_draft_editable:true,failed_draft_restored:true,duplicate_attachments:true,queue_during_checkpoint:true}));
}finally{await browser?.close()}})().catch(error=>{console.error(error);process.exit(1)});
