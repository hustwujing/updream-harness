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
  const thread={id:'chip',title:'执行状态切换',harness:'codex',model:'gpt-6',reasoning_level:'standard',
   updated_at:now,latest_turn_id:'one',latest_turn_state:'RUNNING'};
  const turn={id:'one',thread_id:'chip',state:'RUNNING',execution_stage:'harness',admitted_at:now,updated_at:now};
  await page.route('**/api/**',route=>{
   const path=new URL(route.request().url()).pathname.split('/api/').pop();
   const routes={'session':{ready:true},threads:[thread],'threads/chip/turns':[turn],
    'catalog/harnesses':[{id:'codex',label:'Codex',models:[{id:'gpt-6',label:'GPT-6',reasoning:[{id:'standard',label:'标准'}]}]}],
    'threads/chip/items':[{id:'m',type:'user_message',status:'completed',summary:'测试',thread_id:'chip',
     turn_id:'one',sequence:1,created_at:now,updated_at:now,payload:{}}]};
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
