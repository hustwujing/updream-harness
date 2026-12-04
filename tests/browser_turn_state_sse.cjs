const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{let browser;try{
 browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:390,height:844}}),errors=[];
 const allocationTimeout=process.argv.includes('--allocation-timeout');
 page.on('pageerror',error=>errors.push(error.message));
 const now=new Date().toISOString(),thread={id:'state-thread',title:'阶段事件测试',harness:'codex',
  model:'gpt-5.6',reasoning_level:'standard',updated_at:now,latest_turn_id:'state-turn',
  latest_turn_state:'STARTING',unread_completion:false};
 const staleTurn={id:'state-turn',thread_id:thread.id,harness:'codex',model:'gpt-5.6',
  reasoning_level:'standard',state:'STARTING',execution_stage:'environment_restore',
  environment_phase:'restoring_checkpoint',environment_bytes_total:4802560,updated_at:now,
  ...(allocationTimeout?{state:'RESTORING',execution_stage:'sandbox_wait',
   environment_phase:'allocating_sandbox'}:{})};
 let sseSent=false,finishAllocation=false;
 await page.route('**/api/**',async route=>{const path=new URL(route.request().url()).pathname,
  json=value=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(value)});
  if(path.endsWith('/api/session'))return json({ready:true,authentication_required:false,authenticated:false,user:null});
  if(path.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,
   default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,
    reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/api/threads'))return json([thread]);
  if(path.endsWith('/api/threads/state-thread/turns'))return json([finishAllocation?{
   ...staleTurn,state:'FAILED',execution_stage:'blocked',environment_phase:'',
   error_code:'sandbox_allocation_timeout',error_message:'等待沙箱超时，本轮未开始执行。请稍后重新发送消息。',
   error_action:'系统会在后台处理待确认的沙箱资源。'}:staleTurn]);
  if(path.endsWith('/api/threads/state-thread/items'))return json([
   {id:'user',thread_id:thread.id,turn_id:staleTurn.id,sequence:1,type:'user_message',
    status:'completed',summary:'继续',payload:{},created_at:now,updated_at:now},
   {id:'agent',thread_id:thread.id,turn_id:staleTurn.id,sequence:2,type:'agent_message',
    status:'in_progress',summary:'',payload:{},created_at:now,updated_at:now},
  ]);
  if(path.endsWith('/api/turns/state-turn/events')){
   if(allocationTimeout){
    if(!sseSent){
     sseSent=true;await new Promise(resolve=>setTimeout(resolve,400));
     return route.fulfill({status:200,contentType:'text/event-stream',
      body:'id: 5\nevent: state\ndata: {"environment_phase":"reconciling_sandbox"}\n\n'});
    }
    await new Promise(resolve=>setTimeout(resolve,500));
    finishAllocation=true;
    return route.fulfill({status:200,contentType:'text/event-stream',
     body:'id: 6\nevent: state\ndata: {"state":"FAILED"}\n\n'});
   }
   if(sseSent)return route.fulfill({status:200,contentType:'text/event-stream',body:''});
   sseSent=true;await new Promise(resolve=>setTimeout(resolve,600));
   return route.fulfill({status:200,contentType:'text/event-stream',body:
    `id: 5\nevent: state\ndata: ${JSON.stringify({environment_phase:'restoring_checkpoint',environment_bytes_total:4802560})}\n\n`+
    `id: 6\nevent: state\ndata: ${JSON.stringify({environment_phase:'materializing_project_files',environment_current:0,environment_total:0})}\n\n`+
    `id: 10\nevent: state\ndata: ${JSON.stringify({state:'RUNNING'})}\n\n`});
  }
  return json([]);
 });
 const base=process.env.TEST_BASE_URL||'http://127.0.0.1:24778/';
 await page.goto(`${base}?thread=state-thread`);
 const stage=page.locator('.agent-environment-progress');await stage.waitFor();
 if(allocationTimeout){
  await stage.getByText('正在确认沙箱创建结果',{exact:true}).waitFor();
  await stage.waitFor({state:'hidden'});
  const failure=page.locator('.turn-failure-tip');await failure.waitFor();
  assert.match(await failure.textContent(),/等待沙箱超时，本轮未开始执行.*后台处理/);
  await page.reload();
  await failure.waitFor();
  assert.equal(await stage.count(),0);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({passed:true,reconciliation_visible:true,failed_stopped_waiting:true,page_errors:0}));
  return;
 }
 assert.match(await stage.textContent(),/恢复 Checkpoint.*4\.6 MiB/);
 await page.waitForFunction(()=>document.querySelector('.agent-environment-progress')?.innerText
  .includes('等待模型响应'),null,{timeout:4000});
 assert.doesNotMatch(await stage.textContent(),/恢复 Checkpoint/);
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,stale_refresh_did_not_regress:true,
  running_cleared_checkpoint:true,page_errors:0}));
}finally{await browser?.close()}})().catch(error=>{console.error(error);process.exit(1)});
