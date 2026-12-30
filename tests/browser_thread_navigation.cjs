const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{let browser;try{
 browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1280,height:800}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
 const now=new Date().toISOString(),catalog=[{id:'claude',label:'Claude',available:true,default_model:'claude-opus-5-5',models:[{id:'claude-opus-5-5',label:'Claude Opus 5.5',available:true,latency_ms:3500,reasoning:[{id:'standard',label:'标准'},{id:'deep',label:'深入'}]},{id:'claude-4.6-sonnet',label:'Claude 4.6 Sonnet',available:false,error_code:'http_502',reasoning:[{id:'standard',label:'标准'},{id:'deep',label:'深入'}]}]},{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,latency_ms:2500,reasoning:[{id:'standard',label:'标准'}]}]},{id:'deepseek',label:'DeepSeek',available:true,default_model:'deepseek-v4.1-flash',models:[{id:'deepseek-v4.1-flash',label:'DeepSeek 4.1 Flash',available:true,latency_ms:420,reasoning:[{id:'standard',label:'标准'}]},{id:'deepseek-r1',label:'DeepSeek R1',available:false,error_code:'http_500',reasoning:[{id:'standard',label:'标准'}]}]}];
 let threads=[{id:'running',title:'Running thread',harness:'deepseek',model:'deepseek-v4.1-flash',reasoning_level:'standard',updated_at:now,latest_turn_state:'RUNNING'},{id:'done',title:'Done thread',harness:'claude',model:'claude-4.6-sonnet',reasoning_level:'standard',updated_at:now,latest_turn_state:'COMPLETED'},{id:'tools',title:'Tool presentation',harness:'deepseek',model:'deepseek-v4.1-flash',reasoning_level:'standard',updated_at:now,latest_turn_state:'COMPLETED'}],archivedThreads=[];
 threads=threads.map(row=>({...row,latest_turn_id:'turn-'+row.id,unread_completion:row.latest_turn_state==='COMPLETED'}));
 await page.route('**/api/**',async route=>{const url=new URL(route.request().url()),path=url.pathname;
  const json=value=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(value)});
  if(path.endsWith('/api/artifacts/image-one'))return route.fulfill({status:200,contentType:'image/png',body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')});
  if(path.endsWith('/api/project-files/text-one'))return route.fulfill({status:200,contentType:'text/plain',body:'workspace preview text'});
  if(route.request().method()==='DELETE'&&path.endsWith('/api/threads/tools')){
   const id=path.split('/').at(-1);
   setTimeout(()=>{threads=threads.filter(item=>item.id!==id)},4000);
   return route.fulfill({status:202,contentType:'application/json',
    body:JSON.stringify({state:'pending',operation_id:'tool-delete',deletion_committed:true})});
  }
  if(route.request().method()==='POST'&&path.endsWith('/archive')){const id=path.split('/').at(-2),item=threads.find(value=>value.id===id);threads=threads.filter(value=>value.id!==id);const archived={...item,archived_at:now,updated_at:now};archivedThreads=[archived,...archivedThreads];return json(archived)}
  if(route.request().method()==='POST'&&path.endsWith('/unarchive')){const id=path.split('/').at(-2),item=archivedThreads.find(value=>value.id===id);archivedThreads=archivedThreads.filter(value=>value.id!==id);const restored={...item,archived_at:null,updated_at:now};threads=[restored,...threads];return json(restored)}
  if(path.endsWith('/read')){const id=path.split('/').at(-2),turnId=route.request().postDataJSON().turn_id;threads=threads.map(row=>row.id===id&&row.latest_turn_id===turnId?{...row,unread_completion:false}:row);return json({read_turn_id:turnId})}
  if(path.endsWith('/api/session'))return json({ready:true});if(path.endsWith('/api/catalog/harnesses'))return json(catalog);if(path.endsWith('/api/threads'))return json(url.searchParams.get('archived')==='true'?archivedThreads:threads);
  if(path.endsWith('/api/threads/running/turns'))return json([{id:'turn-running',thread_id:'running',harness:'deepseek',model:'deepseek-v4.1-flash',reasoning_level:'standard',state:'RUNNING'}]);
  if(path.endsWith('/api/threads/done/turns'))return json([{id:'turn-done',thread_id:'done',harness:'claude',model:'claude-4.6-sonnet',reasoning_level:'standard',state:'COMPLETED'}]);
  if(path.endsWith('/api/threads/tools/turns'))return json([{id:'turn-tools',thread_id:'tools',harness:'deepseek',model:'deepseek-v4.1-flash',reasoning_level:'standard',state:'COMPLETED'}]);
  if(path.includes('/api/threads/running/items')){await new Promise(r=>setTimeout(r,300));return json([{id:'old-item',thread_id:'running',turn_id:'turn-running',sequence:1,type:'user_message',status:'completed',summary:'OLD CONTENT',payload:{},created_at:now,updated_at:now}])}
  if(path.includes('/api/threads/done/items'))return json([{id:'artifact-one',thread_id:'done',turn_id:'turn-done',sequence:1,type:'artifact',status:'completed',summary:'preview.png',payload:{artifact_id:'image-one',mime:'image/png',size:68},created_at:now,updated_at:now}]);
  if(path.endsWith('/api/threads/done/project-files'))return json([{id:'text-one',thread_id:'done',path:'artifacts/report.txt',version:1,source_type:'artifact',source_turn_id:'turn-done',sha256:'1'.repeat(64),size:22,mime:'text/plain',object_ref:'sha256:one',deleted:false,created_at:now}]);
  if(path.includes('/api/threads/tools/items'))return json(Array.from({length:10},(_,index)=>({id:`tool-${index}`,thread_id:'tools',turn_id:'turn-tools',sequence:index+1,type:'tool',status:'completed',summary:'bash',payload:{name:'bash',detail:{arguments:JSON.stringify({command:`echo ${index}`,description:`Inspect workspace ${index}`})}},created_at:now,updated_at:now})));
  if(path.includes('/items')||path.includes('/interactions')||path.includes('/project-files')||path.includes('/background-jobs')||path.includes('/media/'))return json([]);
  if(path.includes('/events'))return route.fulfill({status:200,contentType:'text/event-stream',body:''});return json({});
 });
 await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:24767/');await page.waitForSelector('.new-thread');
 assert.equal(await page.locator('.thread-status.running').count(),1);assert.equal(await page.locator('.thread-status.done').count(),2);
 assert.equal(await page.locator('.thread-entry').filter({hasText:'Running thread'}).getByTitle('运行中的会话不能归档').isDisabled(),true);
 const search=page.getByLabel('搜索对话');await search.fill('DONE');assert.equal(await page.locator('.thread-entry').count(),1);assert.ok(await page.getByText('Done thread',{exact:true}).isVisible());await search.fill('deepseek');assert.equal(await page.locator('.thread-entry').count(),2);await search.fill('不存在');assert.equal(await page.locator('.thread-entry').count(),0);assert.ok(await page.getByText('没有匹配的对话',{exact:true}).isVisible());await search.fill('');assert.equal(await page.locator('.thread-entry').count(),3);
 await page.locator('.thread-list button').filter({hasText:'Running thread'}).click();await page.waitForTimeout(25);await page.locator('.thread-list button').filter({hasText:'Done thread'}).click();await page.waitForFunction(()=>document.querySelector('.topbar h1')?.textContent==='Done thread');await page.waitForTimeout(350);assert.equal(await page.getByText('OLD CONTENT',{exact:true}).count(),0);
 await page.locator('.thread-list button').filter({hasText:'Running thread'}).click();await page.waitForTimeout(25);await page.goBack();await page.waitForTimeout(400);assert.ok(await page.getByLabel('Harness').isVisible());assert.equal(await page.getByText('OLD CONTENT',{exact:true}).count(),0);
 await page.locator('.thread-list button').filter({hasText:'Running thread'}).click();await page.waitForFunction(()=>document.querySelector('.topbar h1')?.textContent==='Running thread');await page.getByLabel('追加消息').waitFor();await page.locator('.composer textarea').fill('追加输入');assert.equal(await page.getByLabel('追加消息').isEnabled(),true);await page.locator('.new-thread').click();await page.waitForTimeout(500);
 assert.ok(await page.getByLabel('Harness').isVisible());assert.equal(await page.getByText('OLD CONTENT',{exact:true}).count(),0);assert.ok(await page.getByText('今天想做什么？',{exact:true}).isVisible());
 assert.equal(await page.getByLabel('Harness').inputValue(),'codex');assert.equal(await page.getByLabel('模型',{exact:true}).getAttribute('data-model'),'gpt-5.6');await page.getByLabel('Harness').selectOption('deepseek');assert.equal(await page.locator('.mp-list [role=option][data-model="deepseek-r1"]').evaluate(option=>option.disabled),true);
 await page.locator('.thread-list button').filter({hasText:'Done thread'}).click();await page.waitForTimeout(100);
 assert.equal(await page.getByLabel('Harness').count(),0);assert.ok(await page.getByLabel('模型',{exact:true}).isHidden());assert.equal(await page.getByLabel('模型',{exact:true}).getAttribute('data-model'),'claude-4.6-sonnet');assert.ok(await page.getByLabel('推理强度').isHidden());assert.deepEqual(errors,[]);
 assert.equal(await page.locator('.composer .composer-config').count(),0);
 for(const width of [390,1280]){
  await page.setViewportSize({width,height:800});
  const gear=page.getByRole('button',{name:'会话配置'});
  const input=page.locator('.composer textarea');
  const before=await input.boundingBox();
  await gear.click();
  const panel=page.getByRole('dialog',{name:'会话配置'});
  const box=await panel.boundingBox();
  assert.ok(width===390?Math.abs(box.y+box.height-800)<2:box.width<400&&box.y<120);
  assert.ok(await panel.getByText('Claude',{exact:true}).isVisible());
  await panel.locator('.model-trigger').click({timeout:3000});
  await page.getByLabel('搜索模型').waitFor({timeout:3000});
  await page.keyboard.press('Escape');
  await page.getByLabel('推理强度').selectOption(width===390?'deep':'standard');
  await page.getByRole('button',{name:'关闭会话配置'}).click();
  assert.deepEqual(await input.boundingBox(),before);
  const lines=await page.locator('.composer textarea').evaluate(el=>{
   const style=getComputedStyle(el);
   return (el.clientHeight-parseFloat(style.paddingTop)-parseFloat(style.paddingBottom))/parseFloat(style.lineHeight);
  });
  assert.ok(lines>=4);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 }
 assert.equal(await page.locator('.thread-status.done').count(),1);
 assert.ok(await page.locator('.artifact-media img').isVisible());await page.locator('.artifact-media > button').click();assert.ok(await page.locator('.media-preview img').isVisible());await page.getByLabel('关闭预览').click();await page.getByTitle('Workspace 与 Sandbox').click();await page.getByRole('button',{name:/report.txt/}).click();await page.waitForFunction(()=>document.querySelector('.media-preview pre')?.textContent==='workspace preview text');assert.equal(await page.locator('.media-preview pre').textContent(),'workspace preview text');await page.getByLabel('关闭预览').click();assert.equal(await page.locator('.inspector').getByTitle('下载').count(),1);await page.locator('.inspector header .icon-button').click();
 await page.locator('.thread-list button').filter({hasText:'Tool presentation'}).click();await page.waitForTimeout(100);await page.locator('.activity > summary').click();assert.ok(await page.locator('.activity-group.history > .activity-row b').filter({hasText:'执行命令'}).first().isVisible());assert.ok(await page.getByText('Inspect workspace 9',{exact:true}).isVisible());assert.ok(await page.getByText('较早的 2 个步骤',{exact:true}).isVisible());assert.ok(await page.getByText('10 个执行步骤',{exact:true}).isVisible());
 page.once('dialog',dialog=>dialog.accept());await page.locator('.thread-entry').filter({hasText:'Tool presentation'}).locator('.thread-delete').click();await page.waitForFunction(()=>![...document.querySelectorAll('.thread-entry,.topbar h1')].some(node=>node.textContent.includes('Tool presentation')));
 await page.waitForTimeout(2200);
 assert.equal(await page.locator('.thread-entry').filter({hasText:'Tool presentation'}).count(),0);
 await page.locator('.thread-list button').filter({hasText:'Done thread'}).click();await page.waitForFunction(()=>location.search.includes('thread=done'));assert.ok(page.url().includes('thread=done'));await page.reload();await page.waitForSelector('.topbar h1');assert.equal(await page.locator('.topbar h1').textContent(),'Done thread');assert.ok(page.url().includes('thread=done'));
 const doneEntry=page.locator('.thread-entry').filter({hasText:'Done thread'});await doneEntry.getByTitle('归档会话').click();await doneEntry.waitFor({state:'detached'});assert.equal(await page.locator('.topbar h1').textContent(),'新对话');await page.getByRole('button',{name:'已归档'}).click();await page.getByText('Done thread',{exact:true}).waitFor();const archiveSearch=page.getByLabel('搜索对话');await archiveSearch.fill('CLAUDE');assert.equal(await page.locator('.thread-entry').count(),1);await page.locator('.thread-entry').filter({hasText:'Done thread'}).locator('.thread-select').click();await page.locator('.artifact-media').waitFor();assert.equal(await page.locator('.composer textarea').isDisabled(),true);await page.screenshot({path:'/data/wujing02/sandbox-harness-platform-parallel-ali/.data/thread-archive-desktop.png',fullPage:true});await page.setViewportSize({width:390,height:844});await page.locator('.topbar .mobile-only').click();await page.waitForSelector('.sidebar.open');await page.waitForTimeout(220);assert.ok(await page.locator('.thread-entry').filter({hasText:'Done thread'}).getByTitle('恢复会话').isVisible());await page.screenshot({path:'/data/wujing02/sandbox-harness-platform-parallel-ali/.data/thread-archive-mobile.png',fullPage:true});await page.setViewportSize({width:1280,height:800});await page.locator('.thread-entry').filter({hasText:'Done thread'}).getByTitle('恢复会话').click();await page.getByText('没有匹配的对话',{exact:true}).waitFor();await archiveSearch.fill('');await page.getByText('暂无归档会话',{exact:true}).waitFor();await page.getByRole('button',{name:'返回对话'}).click();await page.getByText('Done thread',{exact:true}).waitFor();
 console.log(JSON.stringify({passed:true,thread_search:true,thread_archive_restore:true,archived_read_only:true,late_refresh_isolated:true,new_thread_harness:true,thread_model_reasoning_only:true,status_indicators:true,unavailable_models_disabled:true,unavailable_thread_model_preserved:true,running_deepseek_accepts_input:true,semantic_tool_presentation:true,url_thread_restore:true,thread_delete:true,media_preview:true,workspace_text_preview:true}));
}finally{if(browser)await browser.close()}})().catch(e=>{console.error(e);process.exit(1)});
