const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{
  const page=await browser.newPage();
  page.setDefaultTimeout(6000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.name));
  await page.addInitScript(()=>{
   window.EventSource=class extends EventTarget{
    constructor(){super();window.connection=this}
    close(){}
   }
  });
  const thread={id:'chat',title:'SSE',harness:'codex',model:'gpt-6',reasoning_level:'standard',
   updated_at:new Date().toISOString(),latest_turn_id:'t',latest_turn_state:'RUNNING'};
  const turn={...thread,id:'t',thread_id:'chat',state:'RUNNING'};
  const message={id:'m',type:'agent_message',turn_id:'t',thread_id:'chat',status:'in_progress',
   sequence:1,summary:'正文',payload:{_execution_id:'exec',_runtime_sequence:1}};
  let reads=0;
  await page.route('**/api/**',route=>{
   const path=new URL(route.request().url()).pathname;
   const json=data=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(data)});
   if(path.endsWith('/session'))return json({ready:true});
   if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',default_model:'gpt-6',
    models:[{id:'gpt-6',label:'GPT 6',reasoning:[{id:'standard',label:'标准'}]}]}]);
   if(path.endsWith('/threads'))return json([thread]);
   if(path.endsWith('/turns'))return json([turn]);
   if(path.endsWith('/items')){reads++;return json([message])}
   return json([]);
  });
  await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24767/')+'?thread=chat');
  await page.waitForFunction(()=>window.connection&&document.querySelector('.agent-copy p'));
  const text=Array.from({length:40},(_,i)=>'段'+i+'。').join('');
  await page.evaluate(()=>{
   window.emit=(type,obj)=>connection.dispatchEvent(new MessageEvent(type,{data:JSON.stringify(obj)}));
   for(let i=0;i<40;i++){
    emit('live_text_delta',{execution_id:'exec',item_id:'m',parts:[{sequence:i+2,text:'段'+i+'。'}]});
    emit('model_character_progress',{model_request_id:'r',output_characters:i,response_characters:i});
   }
  });
  const body=page.locator('.agent-copy');
  await page.waitForFunction(t=>document.querySelector('.agent-copy').textContent===t,'正文'+text);
  const before=reads;
  await page.evaluate(text=>emit('text_delta',{item_id:'m',sequence_start:2,sequence_end:41,text}),text);
  await page.waitForTimeout(220);
  assert.equal(reads,before);
  assert.equal(await page.evaluate(()=>performance.getEntriesByName('conversation.sse.commit').length),1);
  message.summary+=text;message.payload._runtime_sequence=41;
  await page.evaluate(()=>{connection.onerror();connection.onopen()});
  await page.waitForTimeout(350);
  assert.equal(reads,before+1);
  await page.evaluate(()=>emit('live_text_delta',{execution_id:'exec',item_id:'m',parts:[{sequence:41,text:'段39。'}]}));
  await page.waitForTimeout(100);
  assert.equal(await body.textContent(),message.summary);
  message.summary+='补齐';message.payload._runtime_sequence=43;
  await page.evaluate(()=>emit('text_delta',{item_id:'m',sequence_start:42,sequence_end:43,text:'补齐'}));
  await page.waitForFunction(()=>document.querySelector('.agent-copy').textContent.endsWith('补齐'));
  assert.equal(reads,before+2);
  for(const key of ['first-text','text-gap','max-gap','reconnect','commit']){
   assert.ok(await page.evaluate(key=>performance.getEntriesByName('conversation.sse.'+key).length,key));
  }
  assert.deepEqual(errors,[]);
  console.log('Burst, covered commit, reconnect, replay, missing text and timing verified');
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
