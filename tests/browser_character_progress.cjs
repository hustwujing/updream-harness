const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');

(async()=>{let browser;try{
 browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:390,height:844}}),errors=[];
 page.on('pageerror',error=>errors.push(error.message));
 // A frame's timestamp can predate the effect that scheduled its callback.
 await page.addInitScript(()=>{
  const frame=window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame=callback=>frame(time=>callback(time-32));
  window.counterSamples=[];
  const Source=window.EventSource;
  window.EventSource=class extends Source{
   constructor(...args){super(...args);window.characterSource=this}
  };
  const observer=new MutationObserver(()=>{
   const node=document.querySelector('.agent-character-progress[data-response-character-count]');
   if(node)window.counterSamples.push([Number(node.dataset.responseCharacterCount),Number(node.dataset.characterCount)]);
  });
  observer.observe(document,{subtree:true,childList:true,attributes:true,attributeFilter:['data-response-character-count','data-character-count']});
 });
 const now=new Date().toISOString(),started=new Date(Date.now()-10000).toISOString();
 const thread={id:'character-thread',title:'字符进度测试',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',
  updated_at:now,latest_turn_id:'turn',latest_turn_state:'RUNNING',unread_completion:false};
 const turn={id:'turn',thread_id:thread.id,harness:'codex',model:'gpt-5.6',reasoning_level:'standard',
  admitted_at:started,state:'STARTING',execution_stage:'environment_restore',environment_phase:'configuring_runtime',updated_at:now};
 const initialText='',liveText='模型正在持续返回可见文字，用于验证主聊天框的累计字符数字会平滑增长。';
 const evidenceRoot=process.env.TEST_EVIDENCE_ROOT||'/data/wujing02/sandbox-harness-platform-parallel-ali/.data/evidence/browser';
 fs.mkdirSync(evidenceRoot,{recursive:true});
 let graphCharacters=0,graphResponseCharacters=0,sseSent=false;
 await page.route('**/api/**',async route=>{const url=new URL(route.request().url()),path=url.pathname,
  json=value=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(value)});
  if(path.endsWith('/api/session'))return json({ready:true,authentication_required:false,authenticated:false,user:null});
  if(path.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/api/threads'))return json([thread]);
  if(path.endsWith('/api/threads/character-thread/turns'))return json([turn]);
  if(path.endsWith('/api/threads/character-thread/items'))return json([
   {id:'user',thread_id:thread.id,turn_id:turn.id,sequence:1,type:'user_message',status:'completed',summary:'继续生成',payload:{},created_at:started,updated_at:started},
   {id:'agent',thread_id:thread.id,turn_id:turn.id,sequence:2,type:'agent_message',status:'in_progress',summary:initialText,payload:{_execution_id:'execution',_runtime_sequence:1},created_at:started,updated_at:now},
   {id:'model',thread_id:thread.id,turn_id:turn.id,sequence:3,type:'plan',status:'in_progress',summary:'等待 gpt-5.6 响应',payload:{model_request_id:'request',job_id:'',model:'gpt-5.6',phase:'waiting',first_output_ms:null,output_characters:0,response_characters:0},created_at:started,updated_at:now},
  ]);
  if(path.endsWith('/api/turns/turn/events')){
   if(!sseSent){sseSent=true;await new Promise(resolve=>setTimeout(resolve,700));
    const finalVisible=[...(initialText+liveText)].length;
    const body=`event: model_character_progress\ndata: ${JSON.stringify({model_request_id:'request',output_characters:finalVisible,response_characters:200})}\n\nevent: live_text_delta\ndata: ${JSON.stringify({execution_id:'execution',item_id:'agent',parts:[{sequence:2,text:liveText}]})}\n\n`;
    return route.fulfill({status:200,contentType:'text/event-stream',body});}
   return route.fulfill({status:200,contentType:'text/event-stream',body:''});
  }
  if(path.endsWith('/api/threads/character-thread/execution-graph')){
   const node={id:'turn:primary',type:'primary_harness',role:'主任务执行员',title:'codex · gpt-5.6',state:'RUNNING',
    visual_role:'primary_harness',location:'sandbox',location_label:'Cloud Sandbox',started_at:started,ended_at:null,
    duration_ms:0,retries:0,recovery_count:0,activity_count:0,turn_id:'turn',harness_view:true,objective:'继续生成',
    harness:'codex',model:'gpt-5.6',token_usage:{ordinary_input_tokens:0,cache_read_input_tokens:0,cache_write_input_tokens:0,output_tokens:0},
    model_rounds:[{index:1,request_id:'request',model:'gpt-5.6',phase:'streaming',status:'in_progress',started_at:started,
     ended_at:null,duration_ms:0,first_output_ms:400,ordinary_input_tokens:0,cache_read_input_tokens:0,
     cache_write_input_tokens:0,output_tokens:0,output_characters:graphCharacters,
     response_characters:graphResponseCharacters,error_code:''}]};
   const cursor=`characters-${graphCharacters}-${graphResponseCharacters}`;
   if(url.searchParams.get('cursor')===cursor)return json({cursor,reset:false,nodes:[],edges:[]});
   return json({cursor,reset:true,nodes:[node],edges:[],metadata:{},historical_available:false});
  }
  return json([]);
 });
 const base=process.env.TEST_BASE_URL||'http://127.0.0.1:24777/';
 await page.goto(`${base}?thread=character-thread`);
 await page.locator('.topbar h1').filter({hasText:'字符进度测试'}).waitFor();
 await page.getByLabel('查看执行进度',{exact:true}).click();
 const stage=page.locator('.agent-environment-progress');await stage.waitFor();
 assert.match(await stage.textContent(),/准备 Runtime/);
 await page.screenshot({path:`${evidenceRoot}/pre-model-stage-mobile.png`,fullPage:true});
 const chat=page.locator('.agent-character-progress');
 assert.match(await page.locator('.run-stats').textContent(),/已运行\d+:\d{2}/);
 const finalChat=[...(initialText+liveText)].length;
 await page.waitForFunction(end=>{const node=document.querySelector('.agent-character-progress:not(.agent-environment-progress)'),output=Number(node?.dataset.characterCount),response=Number(node?.dataset.responseCharacterCount);return output>0&&output<end&&response>0&&response<200},finalChat);
 await stage.waitFor({state:'detached'});
 await page.waitForFunction(end=>Number(document.querySelector('.agent-character-progress')?.dataset.characterCount)===end,finalChat);
 await page.waitForFunction(()=>Number(document.querySelector('.agent-character-progress')?.dataset.responseCharacterCount)===200);
 assert.match(await chat.textContent(),new RegExp(`已接收.*200.*字符.*正文.*${finalChat}.*字符`));
 await page.screenshot({path:`${evidenceRoot}/character-progress-chat-mobile.png`,fullPage:true});
 // Burst of live events during an unfinished animation, then a stale count.
 await page.evaluate(async()=>{
  const send=n=>window.characterSource.dispatchEvent(new MessageEvent('model_character_progress',{data:
   JSON.stringify({model_request_id:'request',output_characters:34,response_characters:n})}));
  for(let n=210;n<=800;n+=10){send(n);await new Promise(resolve=>setTimeout(resolve,5))}
  send(400);
 });
 const mid=Number(await chat.getAttribute('data-response-character-count'));
 assert.ok(mid>200&&mid<800,'progress must animate while events keep arriving');
 const session=await page.context().newCDPSession(page);
 await session.send('Page.setWebLifecycleState',{state:'frozen'});
 await new Promise(resolve=>setTimeout(resolve,150));
 await session.send('Page.setWebLifecycleState',{state:'active'});
 await page.waitForFunction(()=>Number(document.querySelector('.agent-character-progress')?.dataset.responseCharacterCount)===800);
 const samples=await page.evaluate(()=>window.counterSamples);
 assert.ok(new Set(samples.map(([n])=>n)).size>=4,'expected intermediate frames');
 for(const [i,[received,output]] of samples.entries()){
  const [previousReceived,previousOutput]=samples[i-1]||[0,0];
  assert.ok(received>=previousReceived&&output>=previousOutput&&received>=output&&received<=800,
   'counters must stay non-negative, ordered and within observed totals');
 }
 await page.emulateMedia({reducedMotion:"reduce"});
 await page.evaluate(()=>window.characterSource.dispatchEvent(new MessageEvent("model_character_progress",{data:JSON.stringify({model_request_id:"request",output_characters:34,response_characters:900})})));
 await page.waitForFunction(()=>Number(document.querySelector(".agent-character-progress")?.dataset.responseCharacterCount)===900);
 assert.equal(await page.evaluate(()=>window.counterSamples.some(([n])=>n>800&&n<900)),false);
 await page.emulateMedia({reducedMotion:"no-preference"});

 await page.locator('.run-graph').click();
 await page.locator('[data-node-id="turn:primary"]').click();
 await page.locator('.harness-model-rounds > summary').click();
 const graphCount=page.locator('[data-token-kind="characters"]'),graphResponse=page.locator('[data-token-kind="response-characters"]');
 await graphCount.waitFor();assert.equal(Number(await graphCount.getAttribute('data-token-value')),0);
 await graphResponse.waitFor();assert.equal(Number(await graphResponse.getAttribute('data-token-value')),0);
 graphCharacters=160;graphResponseCharacters=260;
 await page.waitForFunction(()=>{const output=Number(document.querySelector('[data-token-kind="characters"]')?.dataset.tokenValue),response=Number(document.querySelector('[data-token-kind="response-characters"]')?.dataset.tokenValue);return output>0&&output<160&&response>0&&response<260});
 await page.waitForFunction(()=>Number(document.querySelector('[data-token-kind="characters"]')?.dataset.tokenValue)===160);
 await page.waitForFunction(()=>Number(document.querySelector('[data-token-kind="response-characters"]')?.dataset.tokenValue)===260);
 await page.locator('.execution-details').evaluate(node=>{node.scrollTop=node.scrollHeight});
 await page.screenshot({path:`${evidenceRoot}/character-progress-mobile.png`,fullPage:true});
 await page.getByRole('button',{name:'关闭运行图'}).click();
 await page.setViewportSize({width:1280,height:900});
 await page.evaluate(()=>document.fonts.ready);
 const offsets=await page.locator('.run-stats span').evaluateAll(nodes=>nodes.map(node=>{
  const rect=element=>{const range=document.createRange();range.selectNodeContents(element.firstChild);return range.getBoundingClientRect()};
  const label=rect(node),number=rect(node.querySelector('strong'));
  return {offset:number.x-label.x,top:number.top,heading:label.top};
 }));
 assert.equal(offsets.length,4);
 assert.ok(offsets.every((v,i)=>Math.abs(v.offset)<1&&Math.abs(v.top-offsets[i-i%2].top)<1&&Math.abs(v.heading-offsets[i-i%2].heading)<1),JSON.stringify(offsets));
 await page.screenshot({path:`${evidenceRoot}/character-progress-chat-desktop.png`,fullPage:true});
 await page.locator('.execution-graph-trigger').click();
 await page.locator('[data-node-id="turn:primary"]').click();
 await page.locator('.harness-model-rounds > summary').click();
 await page.locator('.execution-details').evaluate(node=>{node.scrollTop=node.scrollHeight});
 await page.screenshot({path:`${evidenceRoot}/character-progress-desktop.png`,fullPage:true});
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,chat_start:[...initialText].length,chat_final:finalChat,
  chat_response_final:900,burst_intermediate:mid,minimum:Math.min(...samples.map(([n])=>n)),resume_verified:true,graph_start:0,graph_final:160,graph_response_final:260,
  animated_intermediate:true,page_errors:0}));
}finally{await browser?.close()}})().catch(error=>{console.error(error);process.exit(1)});
