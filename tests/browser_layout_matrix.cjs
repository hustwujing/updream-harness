// Layout-only fixtures. Never submit a confirmation or load a real thread.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  const page=await browser.newPage({reducedMotion:'reduce'});
  const errors=[],writes=[],now=new Date().toISOString();
  const thread={id:'demo',harness:'codex',model:'gpt-6',reasoning_level:'standard',updated_at:now,
   title:'城市夜跑海报设计'.repeat(17),latest_turn_id:'turn',latest_turn_state:'COMPLETED'};
  const turn={id:'turn',thread_id:'demo',harness:'codex',model:'gpt-6',state:'COMPLETED',updated_at:now};
  const media={id:'image',turn_id:turn.id,thread_id:thread.id,status:'awaiting_confirmation',batch_digest:'d'.repeat(64),
   generation_mode:'text_to_image',kind:'image',model:'seedream-5.0',references:[],output_role:'workspace',
   parameters:{size:'1728x2304',prompt:'设计一张城市夜跑海报，深蓝夜色下，荧光绿跑道穿过河岸和桥梁。下方是一名背向镜头的跑者，标题放在左上方，右下方留白。'.repeat(3)}};
  const sites=[{...media,id:'site',project_id:'site',slug:'night-run',name:'城市夜跑活动页',file_count:12,total_size:400000}];
  const group={id:'group',thread_id:thread.id,origin_turn_id:turn.id,state:'AWAITING_CONFIRMATION',
   request_digest:'a'.repeat(64),jobs:[{local_job_id:'poster',kind:'operation',descriptor_id:'image.create'}]};
  let mode;
  page.setDefaultTimeout(5000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/api/**',route=>{
   const req=route.request(),url=new URL(req.url()).pathname;
   if(req.method()!=='GET'&&!url.endsWith('/api/threads/demo/read'))writes.push(url);
   const both=mode==='stack';
   const routes={
    session:{ready:true},'catalog/harnesses':[{id:'codex',label:'Codex',default_model:'gpt-6',
     models:[{id:'gpt-6',label:'GPT-6',reasoning:[{id:'standard',label:'标准'}]}]}],
    threads:[thread],'threads/demo/turns':[turn],
    'threads/demo/items':[{type:'user_message',turn_id:turn.id,id:'one',sequence:1,status:'completed',
     summary:'设计一张城市夜跑海报。',payload:{},created_at:now,updated_at:now}],
    'threads/demo/media/drafts':both?[media,{...media,id:'second',turn_id:'second'}]:mode==='media'?[media]:[],
    'threads/demo/sites/drafts':both||mode==='site'?sites:[],
    'threads/demo/job-group-drafts':both||mode==='job'?[group]:[]
   };
   return route.fulfill({json:routes[url.split('/api/').pop()]||[]});
  });
  const sizes=[[320,700],[390,844],[520,760],[701,720],[768,900],[844,390],[1024,768],[1280,820],[1440,900]];
  for(const [state,selector] of Object.entries({media:'.media-confirmations',site:'.site-confirmations',job:'.job-group-confirmations',stack:'.media-confirmations'})){
   mode=state;
   await page.goto(new URL('?thread=demo',process.env.TEST_BASE_URL||'http://127.0.0.1:24995/').href);
   await page.locator('.approval-toggle').click();await page.locator(selector).waitFor();
   if(state==='stack')await page.locator('.site-confirmations').waitFor();
   await page.evaluate(()=>document.fonts.ready);
   for(const [width,height] of sizes){
    await page.setViewportSize({width,height});
    await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
    const violations=await page.evaluate(()=>{
     const problems=[];
     for(const el of document.querySelectorAll('main,.topbar,.conversation-controls,.composer,.media-confirmations,.media-confirmation,.site-confirmations,.job-group-confirmations')){
      if(el.clientWidth&&el.scrollWidth>el.clientWidth+1)problems.push(el.className+' overflow '+(el.scrollWidth-el.clientWidth));
     }
     const title=document.querySelector('.topbar h1').getBoundingClientRect();
     const actions=document.querySelector('.top-actions').getBoundingClientRect();
     if(title.right>actions.left+1&&title.bottom>actions.top&&title.top<actions.bottom)problems.push('title collides with actions');
     if(document.querySelector('.composer').getBoundingClientRect().bottom>innerHeight+1)problems.push('composer clipped');
     return problems;
    });
    assert.deepEqual(violations,[],JSON.stringify({state,width,violations}));
    if(process.env.TEST_EVIDENCE_ROOT&&[320,390,1280].includes(width)){
     fs.mkdirSync(process.env.TEST_EVIDENCE_ROOT,{recursive:true});
     await page.screenshot({path:path.join(process.env.TEST_EVIDENCE_ROOT,state+width+'.png')});
    }
   }
  }
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
  console.log('36 layout combinations passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
