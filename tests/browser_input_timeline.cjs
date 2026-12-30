// The same execution streams two native messages with a steer between them.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  for(const width of [1440,390]){
   const page=await browser.newPage({viewport:{width,height:860},isMobile:width<700,hasTouch:width<700});
   page.setDefaultTimeout(7000);
   const errors=[];
   page.on('pageerror',err=>errors.push(err.name));
   await page.addInitScript(()=>{
    window.EventSource=class{
     constructor(){this.events={};window.stream=this}
     addEventListener(type,fn){this.events[type]=fn}
     close(){}
    };
   });
   const now=new Date().toISOString(),thread={id:'thread',title:'对话顺序',harness:'codex',model:'gpt-6',
    reasoning_level:'standard',updated_at:now,latest_turn_id:'turn',latest_turn_state:'RUNNING'};
   const turn={...thread,thread_id:'thread',id:'turn',state:'RUNNING',created_at:now};
   const items=[];
   function add(id,type,summary,status,payload={}){
    items.push({id,type,summary,status,payload,sequence:items.length+1,turn_id:'turn',thread_id:'thread',created_at:now,updated_at:now});
   }
   add('question','user_message','给我一段示例','completed');
   add('first','agent_message','示例开始','in_progress',{_execution_id:'exec',_runtime_sequence:1});
   await page.route('**/api/**',route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    const json=body=>route.fulfill({json:body});
    if(path.endsWith('/session'))return json({ready:true});
    if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',default_model:'gpt-6',models:[{id:'gpt-6',label:'GPT 6',reasoning:[{id:'standard',label:'标准'}]}]}]);
    if(path.endsWith('/threads'))return json([thread]);
    if(path.endsWith('/turns'))return json([turn]);
    if(path.endsWith('/items'))return json(items);
    if(path.endsWith('/inputs')&&req.method()==='POST'){
     add('steer','user_message',req.postDataJSON().message,'in_progress',
      {input_id:'steer',input_status:'delivered',attachments:[{name:'示例.txt',mime:'text/plain',size:8}]});
     return json({id:'steer',status:'delivered'});
    }
    return json([]);
   });
   await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24767/')+'?thread=thread');
   const replies=page.locator('.agent-message');
   await replies.first().filter({hasText:'示例开始'}).waitFor();
   await page.waitForFunction(()=>window.stream?.events.live_text_delta);
   const delta=(item_id,sequence,text)=>page.evaluate(value=>{
    window.stream.events.live_text_delta({data:JSON.stringify(value)});
   },{item_id,execution_id:'exec',parts:[{sequence,text}]});
   await delta('first',2,'，进行中');
   await replies.first().filter({hasText:'进行中'}).waitFor();
   await page.locator('.composer textarea').fill('再加一点说明');
   await page.locator('.composer .send:not(.stop)').click();
   await page.locator('.append-receipt').waitFor();
   await delta('first',3,'，示例结束。');
   await replies.first().filter({hasText:'示例结束'}).waitFor();
   const ordered=()=>page.locator('.turn > .user-message,.turn > .sent-files,.turn > .agent-message')
    .evaluateAll(nodes=>nodes.map(n=>n.classList[0]));
   const before=['user-message','agent-message','sent-files','user-message'];
   assert.deepEqual(await ordered(),before);
   items[1].summary='示例开始，进行中，示例结束。';
   items[1].payload._runtime_sequence=3;
   items[1].status='completed';
   add('second','agent_message','补充','in_progress',{_execution_id:'exec',_runtime_sequence:4});
   await page.evaluate(()=>stream.events['text_delta']({data:'{}'}));
   await replies.nth(1).waitFor();
   await delta('second',5,'说明。');
   await replies.nth(1).filter({hasText:'补充说明。'}).waitFor();
   const verify=async()=>{
    assert.equal(await page.locator('.turn').count(),1);
    assert.deepEqual(await ordered(),[...before,'agent-message']);
    assert.deepEqual((await replies.allTextContents()).map(t=>t.trim()),[items[1].summary,'补充说明。']);
    assert.equal(await page.locator('.agent-avatar').count(),2);
   };
   await verify();
   items[2].payload.input_status='applied';
   items[3].summary='补充说明。';
   items[3].payload._runtime_sequence=5;
   items[3].status='completed';
   thread.latest_turn_state=turn.state='COMPLETED';
   await page.reload();
   await replies.nth(1).filter({hasText:'补充说明。'}).waitFor();
   await verify();
   assert.deepEqual(errors,[]);
   console.log('steer chronology verified',width);
   await page.close();
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exit(1)});
