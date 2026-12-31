const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  const page=await browser.newPage();
  const errors=[];
  page.setDefaultTimeout(5000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
   window.EventSource=class{
    constructor(){window.events=this}
    addEventListener(name,fn){this[name]=fn}
    close(){}
   };
   // Pause only the chip animation so we can measure both directions without timing races.
   const animate=Element.prototype.animate;
   window.transitions=[];
   Element.prototype.animate=function(...args){
    const animation=animate.apply(this,args);
    if(this.matches('.status-chip')){
     animation.pause();
     window.transitions.push(animation);
    }
    return animation;
   };
  });
  const now=new Date().toISOString();
  const thread={id:'chip',title:'执行状态切换',harness:'deepseek',model:'deepseek-v4.1-flash',reasoning_level:'standard',
   updated_at:now,latest_turn_id:'one',latest_turn_state:'RUNNING'};
  const turn={id:'one',thread_id:'chip',state:'RUNNING',execution_stage:'harness',admitted_at:now,updated_at:now};
  const request=(id,sequence)=>({id,sequence,thread_id:thread.id,turn_id:turn.id,type:'plan',
   status:'in_progress',summary:'模型输出',created_at:now,updated_at:now,
   payload:{model_request_id:id,phase:'waiting',output_characters:0,response_characters:0}});
  let rounds=[];
  await page.route('**/api/**',route=>{
   const path=new URL(route.request().url()).pathname.split('/api/').pop();
   const routes={'session':{ready:true},threads:[thread],'threads/chip/turns':[turn],
    'catalog/harnesses':[{id:'deepseek',label:'DeepSeek',models:[{id:'deepseek-v4.1-flash',label:'DeepSeek',reasoning:[{id:'standard',label:'标准'}]}]}],
    'threads/chip/items':[{id:'m',type:'user_message',status:'completed',summary:'测试',thread_id:'chip',
     turn_id:'one',sequence:1,created_at:now,updated_at:now,payload:{}},...rounds]};
   return route.fulfill({json:routes[path]||[]});
  });
  const url=(process.env.TEST_BASE_URL||'http://127.0.0.1:24985/')+'?thread=chip';
  const chip=page.locator('.status-chip');
  async function measure(index){
   await page.waitForFunction(i=>window.transitions.length>i,index);
   return page.evaluate(i=>{
    const a=window.transitions[i];
    if(i===1){
     // Observe the interval after the finish handler runs, before React
     // necessarily detaches the node. No frame may restore the full chip.
     a.addEventListener('finish',()=>{
      const el=document.querySelector('.status-chip');
      window.exitOpacity=el?Number(getComputedStyle(el).opacity):0;
     },{once:true});
    }
    const sizes=[.02,.5,.98].map(t=>{
     a.currentTime=t*a.effect.getTiming().duration;
     return document.querySelector('.status-chip').getBoundingClientRect().width;
    });
    a.play();
    return sizes;
   },index);
  }
  for(const [width,end] of [[1440,'COMPLETED'],[390,'FAILED']]){
   await page.setViewportSize({width,height:850});
   thread.latest_turn_state=turn.state='RUNNING';
   rounds=[request('first',2)];
   await page.goto(url);
   const [a,b,c]=await measure(0);
   assert.ok(a<b&&b<c);
   await page.waitForFunction(()=>window.events?.state&&window.transitions[0].playState==='idle');
   await page.evaluate(()=>document.fonts.ready);
   const measureChip=()=>chip.evaluate(el=>{
    const elements=[el,el.querySelector('time'),el.querySelector('svg:last-child'),
     document.querySelector('.task-mode-link'),document.querySelector('.composer')];
    return elements.map(node=>{
     const {x,y,width,height}=node.getBoundingClientRect();
     return [x,y,width,height].map(Math.round);
    });
   });
   const before=await measureChip();
   const counter=chip.locator('.turn-output');
   const send=(id,count)=>page.evaluate(([id,count])=>window.events.model_character_progress({
    data:JSON.stringify({model_request_id:id,output_characters:count,response_characters:count+500})
   }),[id,count]);
   assert.equal(await counter.count(),0);
   // DeepSeek can emit response counters well before the first public delta.
   await send('first',0);
   await chip.locator('[data-response-character-count="500"]').waitFor();
   assert.equal(await counter.textContent(),'已接收 500 字符');
   await send('first',800);
   await chip.locator('[data-character-count="800"]').waitFor();
   Object.assign(rounds[0],{status:'completed',payload:{...rounds[0].payload,phase:'completed',output_characters:800,response_characters:1300}});
   rounds.push(request('second',3));
   await page.evaluate(()=>window.events['item.created']({}));
   await counter.waitFor({state:'detached'});
   await send('second',200);
   await page.waitForFunction(()=>{
    const node=document.querySelector('.turn-output');
    if(!node)return false;
    const value=Number(node.dataset.characterCount);
    return value>800&&value<1000&&[...node.querySelectorAll('i')].some(d=>d.style.transform!=='translateY(0%)');
   },null,{timeout:2500});
   await chip.locator('[data-character-count="1000"]').waitFor();
   await send('second',10);
   await page.waitForTimeout(150);
   assert.equal(await counter.textContent(),'已接收 2,000 · 正文 1,000');
   await page.evaluate(()=>window.events.model_character_progress({data:JSON.stringify({
    model_request_id:'second',response_characters:41166,output_characters:2488
   })}));
   await chip.locator('[data-response-character-count="42466"][data-character-count="3288"]').waitFor();
   assert.equal(await counter.textContent(),'已接收 42,466 · 正文 3,288');
   for(const digits of await counter.locator(".output-digits").all()){
    const boxes=await digits.locator("i").evaluateAll(nodes=>nodes.map(n=>n.getBoundingClientRect()));
    assert.ok(boxes.at(-1).left-boxes.at(-2).right>=1,"last two rolling digits need a visible gap");
   }
   assert.deepEqual(await measureChip(),before);
   assert.ok(await counter.evaluate(el=>el.scrollWidth<=el.clientWidth));

   for(const [i,phase] of ['saving_outputs','saving_checkpoint','verifying_checkpoint'].entries()){
    const data={state:'CHECKPOINTING',environment_phase:phase,
     environment_bytes_current:123456789,environment_bytes_total:2345678901};
    await page.evaluate(({i,data})=>window.events.state({lastEventId:String(i+2),data:JSON.stringify(data)}),{i,data});
    await chip.filter({hasText:['保存成果','保存工作区','校验并提交工作区'][i]}).waitFor();
    assert.deepEqual(await measureChip(),before,'a status update shifted the chip or adjacent controls');
   }
   assert.equal(await page.evaluate(()=>window.transitions.length),1);
   thread.latest_turn_state=turn.state=end;
   await page.evaluate(state=>window.events.state({lastEventId:'10',data:JSON.stringify({state})}),end);
   const [d,e,f]=await measure(1);
   assert.ok(d>e&&e>f);
   await chip.waitFor({state:'detached'});
   assert.equal(await page.evaluate(()=>window.exitOpacity),0,'chip flashed between finish and unmount');
   assert.equal(await page.evaluate(()=>window.transitions.length),2);
   await page.reload();
   await page.locator('.user-message').waitFor();
   assert.equal(await chip.count(),0);
   console.log(width,'entry/exit widths',...[a,b,c,d,e,f].map(Math.round));
  }
  await page.emulateMedia({reducedMotion:'reduce'});
  thread.latest_turn_state=turn.state='RUNNING';
  await page.goto(url);await chip.waitFor();
  await page.waitForFunction(()=>window.events?.state);
  thread.latest_turn_state=turn.state='PAUSED';
  await page.evaluate(()=>window.events.state({lastEventId:'10',data:JSON.stringify({state:'PAUSED'})}));
  await chip.waitFor({state:'detached'});
  assert.equal(await page.evaluate(()=>window.transitions.length),0);
  assert.deepEqual(errors,[]);
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
