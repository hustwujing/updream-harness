const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{for(const width of [1280,390]){
  const page=await browser.newPage({viewport:{width,height:900}}),errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}}});
  const now=new Date().toISOString(),thread={id:'choice-thread',title:'视频模型选择测试',harness:'codex',model:'gpt-6',reasoning_level:'standard',updated_at:now,latest_turn_id:'choice-turn',latest_turn_state:'COMPLETED'};
  const fields={prompt:'edit clip fixture',duration:-1,resolution:'1080p',aspect_ratio:'adaptive',generate_audio:false,output_format:'mp4'};
  const models=[{model:'happywan',available:true,supported_generation_modes:['edit_video']},
   {model:'pixverse-v7',available:true,supported_generation_modes:['text_to_video','first_frame','multimodal_reference']},
   {model:'sed2',available:true,supported_generation_modes:['edit_video'],parameter_schema:{required:['prompt'],optional:{duration:'integer',resolution:['1080p'],aspect_ratio:['adaptive'],generate_audio:'boolean'},generation_modes:{edit_video:{fixed_parameters:{duration:-1,aspect_ratio:'adaptive'}}},limits:{max_reference_video_duration_seconds:15,max_total_reference_video_duration_seconds:15}}}];
  let short=false,catalogCalls=0,patches=[],confirmations=0,releasePatch=null,failPatch=false;
  let drafts=Array.from({length:4},(_,index)=>({id:'choice-'+index,turn_id:'choice-turn',thread_id:thread.id,kind:'video',model:'happywan',generation_mode:'edit_video',parameters:{...fields},references:[{project_file_id:'source-file',path:'assets/source.mp4',version:1,sha256:'a'.repeat(64),usage:'edit_source',role:'reference_video',kind:'video',duration_seconds:33.32,size:1_000_000,mime:'video/mp4'}],status:'awaiting_confirmation',confirmable:true,output_role:'workspace',expires_at:new Date(Date.now()+3600000).toISOString()}));
  const reply=(route,body,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/**',async route=>{
   const request=route.request(),path=new URL(request.url()).pathname;
   if(path.endsWith('/session'))return reply(route,{ready:true,authentication_required:false,authenticated:false,user:null});
   if(path.endsWith('/catalog/harnesses'))return reply(route,[{id:'codex',label:'Codex',available:true,default_model:'gpt-6',models:[{id:'gpt-6',label:'GPT 6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
   if(path.endsWith('/catalog/media')){catalogCalls++;return reply(route,{models})}
   if(path.endsWith('/threads'))return reply(route,[thread]);
   if(path.endsWith('/turns'))return reply(route,[{id:'choice-turn',thread_id:thread.id,state:'COMPLETED',harness:'codex',model:'gpt-6',updated_at:now}]);
   if(path.endsWith('/pause'))return reply(route,{state:'RUNNING',generation:0});
   if(path.endsWith('/media/drafts'))return reply(route,drafts.map(draft=>({...draft,references:draft.references.map(ref=>({...ref,duration_seconds:short?10:33.32}))})));
   if(path.includes('/media/drafts/')&&request.method()==='PATCH'){
    const value=request.postDataJSON();patches.push(value);
    await new Promise(resolve=>{releasePatch=resolve});
    if(failPatch)return reply(route,{detail:'request_invalid'},422);
    const id=path.split('/').at(-1);drafts=drafts.map(d=>d.id===id?{...d,...value}:d);
    return reply(route,drafts.find(d=>d.id===id));
   }
   if(path.endsWith('/confirm')){confirmations++;return reply(route,{})}
   return reply(route,[]);
  });
  const open=async()=>{
   await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:24871/');
   if(width<700)await page.locator('.topbar button.mobile-only').click();
   await page.locator('.thread-select').first().click();
   await page.locator('.approval-toggle').click();await page.waitForFunction(()=>document.querySelectorAll('.media-model-choice select option').length===12);
  };
  await open();assert.equal(catalogCalls,1,'four cards share one catalog request');
  const select=page.getByLabel('视频模型',{exact:true}).first();
  assert.equal(await select.inputValue(),'happywan');
  assert.equal(await select.locator('option[value=sed2]').evaluate(option=>option.disabled),true);
  assert.equal(await select.locator('option[value=pixverse-v7]').evaluate(option=>option.disabled),true);
  await page.locator('.media-model-restrictions summary').first().click();
  assert.match(await page.locator('.media-model-restrictions').first().innerText(),/PixVerse V7：不支持视频编辑/);
  assert.match(await page.locator('.media-model-restrictions').first().innerText(),/Seedance 2.0：单段参考视频最长 15 秒，当前 33.32 秒/);
  assert.equal(patches.length,0);assert.equal(confirmations,0);
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if(process.env.TEST_SCREENSHOT_DIR)await page.screenshot({path:process.env.TEST_SCREENSHOT_DIR+'/media-model-choice-'+width+'.png'});

  short=true;await open();
  const shortSelect=page.getByLabel('视频模型',{exact:true}).first();
  assert.equal(await shortSelect.locator('option[value=sed2]').evaluate(option=>option.disabled),false);
  await shortSelect.selectOption('sed2');
  await page.waitForFunction(()=>document.body.innerText.includes('正在保存模型选择'));
  assert.equal(await page.locator('.media-confirmation-confirm').isDisabled(),true);
  assert.equal(patches.length,1);assert.equal(patches[0].parameters.output_format,undefined);
  assert.equal(patches[0].parameters.duration,-1);
  releasePatch();await page.waitForFunction(()=>document.querySelector('.media-model-choice select')?.value==='sed2'&&!document.querySelector('.media-model-choice select').disabled);
  assert.equal(await page.locator('.media-confirmation-confirm').isDisabled(),false);
  failPatch=true;await shortSelect.selectOption('happywan');
  await page.waitForFunction(()=>document.body.innerText.includes('正在保存模型选择'));releasePatch();
  await page.locator('.media-confirmations [role=alert]').waitFor();
  assert.equal(await shortSelect.inputValue(),'sed2','failed change retains last committed choice');
  assert.equal(await page.locator('.media-confirmation-confirm').isDisabled(),false);
  assert.equal(confirmations,0,'changing a model never starts generation');
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({width,passed:true,current_edit_limit_visible:true,all_catalog_models_visible:true,compatible_switch:true,confirmation_fenced:true,failed_edit_retained:true,no_automatic_generation:true,catalog_singleflight:true}));
  await page.close();
 }}finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
