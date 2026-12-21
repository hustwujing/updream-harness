const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  for(const width of [390,320,1280]){
   const page=await browser.newPage({viewport:{width,height:844},isMobile:width<700,hasTouch:width<700});
   const errors=[];page.on('pageerror',error=>errors.push(error.name));
   await page.addInitScript(()=>{
    window.hiddenForTest=false;
    Object.defineProperty(document,'hidden',{configurable:true,get:()=>window.hiddenForTest});
    Object.defineProperty(document,'visibilityState',{configurable:true,get:()=>window.hiddenForTest?'hidden':'visible'});
    window.background=hidden=>{
     window.hiddenForTest=hidden;
     document.dispatchEvent(new Event('visibilitychange'));
     if(!hidden)window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));
    };
    window.EventSource=class{
     constructor(){this.events={};window.stream=this}
     addEventListener(name,fn){this.events[name]=fn}
     close(){}
    };
   });
   const now=new Date().toISOString(),thread={id:'follow',title:'长会话',harness:'codex',model:'gpt-6',
    reasoning_level:'standard',updated_at:now,latest_turn_id:'t29',latest_turn_state:'RUNNING'};
   const turns=Array.from({length:30},(_,i)=>({...thread,id:'t'+i,thread_id:thread.id,state:i===29?'RUNNING':'COMPLETED'}));
   const items=turns.map((t,i)=>({id:'m'+i,turn_id:t.id,thread_id:thread.id,sequence:i+1,type:'agent_message',
    status:i===29?'in_progress':'completed',summary:'第'+i+'轮。'+'长会话的历史内容。'.repeat(22),
    payload:{_execution_id:'e'+i,_runtime_sequence:1},created_at:now,updated_at:now}));
   await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    const json=data=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(data)});
    if(path.endsWith('/session'))return json({ready:true,authentication_required:false,authenticated:false,user:null});
    if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',default_model:'gpt-6',models:[
     {id:'gpt-6',available:true,label:'GPT 6',reasoning:[{id:'standard',label:'标准'}]}]}]);
    if(path.endsWith('/threads'))return json([thread]);
    if(path.endsWith('/turns'))return json(turns);
    if(path.endsWith('/items'))return json(items);
    return json([]);
   });
   if(width===320)await page.addInitScript(()=>{
    const supports=CSS.supports.bind(CSS);
    CSS.supports=(...args)=>args[0]==='overflow-anchor'?false:supports(...args);
   });
   await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24767/')+'?thread=follow');
   const node=page.locator('.transcript');
   if(width===320)await page.addStyleTag({content:'.transcript{overflow-anchor:none!important}'});
   const gap=()=>node.evaluate(n=>Math.round(n.querySelector('.transcript-inner').getBoundingClientRect().bottom-n.getBoundingClientRect().bottom));
   const pin=async label=>{
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>resolve())));
    const distance=await gap();
    console.log({width,label,distance});
    assert.ok(Math.abs(distance)<=2,label+' bottom gap '+distance);
    assert.equal(await page.locator('.latest').count(),0);
   };
   await page.waitForFunction(()=>window.stream?.events.live_text_delta);
   await page.locator('.turn').last().waitFor();
   await pin('initial paint');
   const append=sequence=>page.evaluate(sequence=>window.stream.events.live_text_delta({data:JSON.stringify({
    execution_id:'e29',item_id:'m29',parts:[{sequence,text:'新增内容'.repeat(220)+'结束'+sequence}]})}),sequence);
   await page.evaluate(()=>window.background(true));
   await append(2);
   await page.setViewportSize({width,height:548});
   await page.waitForTimeout(80);
   await pin('still pinned while hidden');
   const session=await page.context().newCDPSession(page);
   await session.send('Page.setWebLifecycleState',{state:'frozen'});
   await session.send('Page.setWebLifecycleState',{state:'active'});
   await page.evaluate(()=>window.background(false));
   await pin('foreground');
   await page.setViewportSize({width,height:844});
   await append(3);
   await page.getByText(/结束3/).waitFor();
   await pin('same message grows');
   await page.locator('.transcript-inner').evaluate(n=>n.style.paddingBottom='360px');
   await pin('late layout');
   if(width<700){
    const box=await node.boundingBox(),touch=async(type,delta)=>session.send('Input.dispatchTouchEvent',{
     type,touchPoints:type==='touchEnd'?[]:[{x:Math.round(width/2),y:Math.round(box.y+45+delta)}]
    });
    await touch('touchStart',0);
    for(let step=1;step<=14;step++){await touch('touchMove',step*25);await page.waitForTimeout(20)}
    await page.waitForTimeout(140);await touch('touchEnd',0);
   }else{await node.hover();await page.mouse.wheel(0,-480)}
   await page.locator('.latest').waitFor({timeout:3000});
   await page.waitForTimeout(180);
   const readOffset=()=>node.evaluate(n=>n.getBoundingClientRect().top-n.querySelector('.transcript-inner').getBoundingClientRect().top);
   const previousOffset=await readOffset();
   await page.evaluate(()=>window.background(true));await append(4);
   await page.setViewportSize({width,height:618});
   await page.waitForTimeout(100);
   await page.setViewportSize({width,height:844});
   await page.evaluate(()=>window.background(false));await page.waitForTimeout(250);
   assert.ok(await gap()>300,'preserve history');
   console.log({width,previousOffset,currentOffset:await readOffset()});
   assert.ok(Math.abs((await readOffset())-previousOffset)<5,'reading position moved');
   await page.locator('.latest').click();await pin('return to latest');
   await append(5);await pin('follow after button');
   assert.deepEqual(errors,[]);await page.close();
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
