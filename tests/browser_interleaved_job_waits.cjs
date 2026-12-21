const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  for(const width of [1180,390]){
   const page=await browser.newPage({viewport:{width,height:844}}),errors=[];
   page.on('pageerror',error=>errors.push(error.name));
   page.on('console',msg=>{if(/same key/.test(msg.text()))errors.push('duplicate key')});
   const now=new Date().toISOString(),thread={id:'interleaved',title:'交错任务',harness:'codex',model:'gpt-6',
    reasoning_level:'standard',updated_at:now,latest_turn_id:'b',latest_turn_state:'COMPLETED'};
   const turns=['a','b'].map(id=>({...thread,id,thread_id:thread.id,state:'COMPLETED'}));
   let reads=0,finished=false;
   await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    const json=data=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(data)});
    if(path.endsWith('/session'))return json({ready:true,authentication_required:false,authenticated:false,user:null});
    if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',default_model:'gpt-6',models:[
     {id:'gpt-6',available:true,label:'GPT 6',reasoning:[{id:'standard',label:'标准'}]}]}]);
    if(path.endsWith('/threads'))return json([thread]);
    if(path.endsWith('/turns'))return json(turns);
    if(path.endsWith('/items')){
     reads++;
     return json(Array.from({length:30+2*reads},(_,i)=>({id:'item-'+i,turn_id:i%2?'b':'a',thread_id:thread.id,
      sequence:i+1,type:i<2?'user_message':'plan',status:'completed',summary:i<2?'message-'+i:'step',
      created_at:now,updated_at:now,payload:i<2?{}:{job_id:'job-'+(i%2),model_request_id:'request-'+i,phase:'completed'}})));
    }
    if(path.endsWith('/job-waits'))return json(turns.map((turn,i)=>{
     if(i===0)return {id:'wait-0',turn_id:turn.id,state:'RUNNING',progress:{total:8,terminal:0},
      remaining_jobs:Array.from({length:8},(_,index)=>({state:index<4?'CREATED':'WAITING_EXTERNAL'}))};
     const done=finished&&i===1;
     return {id:'wait-'+i,turn_id:turn.id,state:done?'COMPLETED':'RUNNING',progress:{total:1,terminal:+done,succeeded:+done}};
    }));
    return json([]);
   });
   await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24767/')+'?thread='+thread.id);
   await page.locator('.job-wait-step').first().waitFor();
   const check=async running=>{
    assert.equal(await page.locator('.transcript .turn').count(),2);
    assert.equal(await page.locator('.job-wait-step').count(),2);
    assert.equal(await page.locator('.job-wait-step small').first().innerText(),'4 执行中 · 4 排队中');
    assert.equal(await page.locator('.job-wait-step.running').count(),running);
    assert.deepEqual(await page.locator('.user-message').allTextContents(),['message-0','message-1']);
   };
   await check(2);await page.waitForTimeout(1400);assert.ok(reads>=2);await check(2);
   finished=true;await page.locator('.job-wait-step.completed').waitFor({timeout:6000});await check(1);
   assert.deepEqual(errors,[]);await page.close();
   console.log({width,reads,turns:2,waits:2,remaining:1});
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
