const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 let browser;
 try{
  browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
  const page=await browser.newPage({viewport:{width:1180,height:860}});
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  const id='saved-task';
  const olderRunning='1'.repeat(32),olderDone='2'.repeat(32);
  let progressCaptured=false;
  let rejected=0,stage=0, submits=0, actionResponses=0, actionReads=0, staleAfterResponseReads=0;
  let responseAccepted=false,failedRead=false,failForegroundRead=false,streamRequests=0,listReads=0,statusReads=0,graphReads=0,detailReads=0;
  const catalog=[{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}];
  const media=[{id:'uncertain',kind:'video',status:'unknown',error_code:'provider_result_unresolved',
   error_message:'生成结果待核对',error_reason:'示例原因',error_guidance:'请核对原订单',troubleshooting_id:'test-ref'}];
  const workSummary={total:5,completed:2,active:2,waiting_confirmation:0,failed:0,cancelled:1,groups:[
   {id:'media',type:'media',label:'内容生成',state:'running',total:3,completed:1,active:2,failed:0,cancelled:0,waiting_confirmation:0,items:{video:1,audio:2}},
   {id:'operation',type:'harness',label:'脚本事实核验',state:'completed',total:1,completed:1,active:0,failed:0,cancelled:0,waiting_confirmation:0,items:{harness:1}},
   {id:'site',type:'site',label:'页面发布',state:'cancelled',total:1,completed:0,active:0,failed:0,cancelled:1,waiting_confirmation:0,items:{site:1}}]};
  await page.route('**/api/**',async route=>{
   const request=route.request(),url=new URL(request.url()),path=url.pathname;
   const respond=(value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
   if(path.endsWith('/session'))return respond({ready:true});
   if(path.endsWith('/catalog/harnesses'))return respond(catalog);
  if(path.endsWith('/tasks/catalog'))return respond({max_priority:3,operations:[{descriptor_id:'audio.process',descriptor_version:'1',descriptor_digest:'d'.repeat(64)}]});
   if(path.endsWith('/uploads')){await new Promise(resolve=>setTimeout(resolve,200));return respond({name:url.searchParams.get('name'),size:12,mime:'text/csv',sha256:'a'.repeat(64),object_ref:'sha256:'+'a'.repeat(64)});}
   if(path.endsWith('/artifacts/report'))return route.fulfill({status:200,
    contentType:'text/markdown',body:'# 审计报告\n\n全部检查完成。'});
   if(path.endsWith('/execution-graph')){graphReads++;return respond({reset:true,cursor:'graph-1',nodes:[
    {id:'turn-node',type:'user_turn',visual_role:'user',role:'用户任务',title:'提交任务',state:'SUCCEEDED',location_label:'用户',turn_id:'turn-1',started_at:new Date().toISOString()},
    {id:'primary-node',type:'primary_harness',visual_role:'primary_harness',role:'主 Agent',title:'正在处理',state:'RUNNING',location_label:'执行环境',turn_id:'turn-1',started_at:new Date().toISOString()}],
    edges:[{id:'edge-1',from:'turn-node',to:'primary-node',kind:'submitted_by'}],
    metadata:{has_older_turns:false,next_history_before:''}});}
   if(path.endsWith('/tasks')&&request.method()==='POST'){
    if(!rejected){
     rejected++;
     return route.fulfill({status:429,headers:{'Retry-After':'7','X-Request-Id':'probe'},
      json:{detail:'request_capacity_exhausted'}});
    }
    submits++;
    const value=request.postDataJSON();
    if(submits===1){assert.equal(value.attachments[0].name,'orders.csv');assert.equal(value.title,'经营数据审计');assert.equal(value.priority,3);}
    else{
     assert.equal(value.operation.descriptor_id,'audio.process');
     assert.equal(value.operation.descriptor_version,'1');
     assert.equal(value.input_roles['tone.wav'],'source');
    }
    return respond({task_id:submits===1?id:'audio-task'},202);
   }
   if(path.endsWith('/tasks/statuses')){statusReads++;return respond({statuses:{
    [olderRunning]:{status:'SUCCEEDED',generation:3,updated_at:new Date().toISOString()}}});}
   if(path.endsWith('/tasks')){
    listReads++;
    if(url.searchParams.get('cursor')==='page-2')return respond({items:[{
     task_id:olderDone,title:'更早已完成任务',status:'SUCCEEDED',created_at:new Date(Date.now()-60000).toISOString()}],
     next_cursor:'',has_more:false});
    return respond({items:[{task_id:olderRunning,title:'较早执行中任务',status:'RUNNING',
     created_at:new Date().toISOString()}],next_cursor:'page-2',has_more:true});
   }
   if(path.endsWith('/respond')){
    actionResponses++;
    assert.equal(request.postDataJSON().action,'approve');
    responseAccepted=true;
    return respond({accepted:true},202);
   }
   if(path.endsWith('/actions/action-1')&&request.method()==='GET'){
    detailReads++;assert.equal(url.searchParams.get('version'),'b'.repeat(64));
    return respond({task_id:id,action_id:'action-1',version:'b'.repeat(64),kind:'media_batch',
     status:'awaiting_confirmation',summary:'确认生成 3 项内容',truncated:false,questions:[],details:{},items:[
      {id:'video-draft',kind:'video',model:'sed2',generation_mode:'text_to_video',output_role:'workspace',
       status:'awaiting_confirmation',parameters:{prompt:'城市夜景品牌短片',duration:12,resolution:'1080p',aspect_ratio:'16:9'},references:[]},
      {id:'audio-zh',kind:'audio',model:'speech-2.8-turbo',generation_mode:'text_to_audio',output_role:'workspace',
       status:'awaiting_confirmation',parameters:{text:'中文配音内容',voice_id:'male-qn-qingse'},references:[]}]});
   }
   if(path.endsWith('/tasks/'+id)){
    if(failForegroundRead){failForegroundRead=false;return route.abort('internetdisconnected');}
    if(!failedRead){failedRead=true;return respond({detail:'service_temporarily_unavailable'},503);}
    if(stage===0){stage++;return respond({task_id:id,status:'PROJECTION_PENDING',generation:1,retry_after_ms:2000},202);}
    if(stage===1){stage++;return respond({task_id:id,status:'QUEUED',generation:2,poll_after_ms:2000,queue:{position:3,priority:2},pending_actions:[]});}
    if(stage===2){stage++;return respond({task_id:id,status:'RUNNING',generation:3,poll_after_ms:250,stage:'harness',activity:'正在执行工具',pending_actions:[],work_summary:workSummary,
     public_activity:{code:'coordinating_subtasks',title:'正在协调并行任务',detail:'脚本核验和内容生成正在并行处理'},
     progress:{last_activity_at:new Date().toISOString(),latest_message:{id:'public',text:'正在核对数据',updated_at:new Date().toISOString()},
      recent_steps:[{id:'model',kind:'model',status:'in_progress',response_characters:120,output_characters:18,updated_at:new Date().toISOString()}]}});}
    // Keep the running fixture stable during desktop and mobile geometry checks.
    if(stage===3){if(progressCaptured)stage++;return respond({task_id:id,status:'RUNNING',generation:4,poll_after_ms:250,stage:'harness',activity:'正在执行工具',pending_actions:[],work_summary:workSummary,
     public_activity:{code:'coordinating_subtasks',title:'正在协调并行任务',detail:'脚本核验和内容生成正在并行处理'},
     progress:{last_activity_at:new Date().toISOString(),latest_message:{id:'public',text:'正在汇总结果',updated_at:new Date().toISOString()},
      recent_steps:[{id:'model',kind:'model',status:'in_progress',response_characters:240,output_characters:35,updated_at:new Date().toISOString()}]}});}
    if(stage===4){
     if(responseAccepted&&++staleAfterResponseReads>1){stage=5;return respond({task_id:id,status:'SUCCEEDED',
      pending_actions:[],result:{text:'审计完成',media,artifacts:[
       {id:'report',path:'outputs/audit-report.md',mime:'text/markdown',size:1536}]}});}
     actionReads++;if(actionReads>1)await new Promise(resolve=>setTimeout(resolve,200));
     return respond({task_id:id,status:'ACTION_REQUIRED',generation:5,poll_after_ms:10,
      work_summary:{total:3,completed:0,active:0,waiting_confirmation:3,failed:0,cancelled:0,groups:[
       {id:'media',type:'media',label:'内容生成',state:'waiting_confirmation',total:3,completed:0,active:0,failed:0,cancelled:0,waiting_confirmation:3,items:{video:1,audio:2}}]},pending_actions:[
      {action_id:'action-1',version:'b'.repeat(64),kind:'media_batch',summary:'确认生成 3 项内容',
       details:{item_count:3,video_count:1,audio_count:2},
       decisions:['approve','reject'],questions:[]}]});}
    return respond({task_id:id,status:'SUCCEEDED',pending_actions:[],result:{text:'审计完成',media,artifacts:[
     {id:'report',path:'outputs/audit-report.md',mime:'text/markdown',size:1536}]}});
   }
   if(path.endsWith('/events'))streamRequests++;
   return respond([]);
  });
  const base=process.env.TEST_BASE_URL||'http://127.0.0.1:24783/';
  await page.goto(base);
  assert.match(await page.getByRole('link',{name:'任务模式'}).getAttribute('href'),/task-client\/$/);
  await page.addInitScript(()=>{globalThis.__TASK_CLIENT_MODE__=true;globalThis.__ALI_CHAT_URL__='../';
   globalThis.__TEST_DOCUMENT_HIDDEN__=false;
   Object.defineProperty(document,'hidden',{configurable:true,get:()=>globalThis.__TEST_DOCUMENT_HIDDEN__});});
  await page.reload();
  await page.getByRole('heading',{name:'提交任务'}).waitFor();
  const fileInput=page.locator('.task-file input');
  await fileInput.setInputFiles([{name:'duplicate.png',mimeType:'image/png',buffer:Buffer.from('a')},
   {name:'duplicate.png',mimeType:'image/png',buffer:Buffer.from('b')}]);
  await page.locator('.task-attachment',{hasText:'duplicate (2).png'}).waitFor();
  await page.getByLabel('任务要求',{exact:true}).fill('保留草稿');
  await fileInput.setInputFiles(Array.from({length:65},(_,i)=>({
   name:i+'.jpg',mimeType:'image/jpeg',buffer:Buffer.from('a')})));
  await page.getByRole('button',{name:'返回草稿'}).click();
  const submitTask=page.getByRole('button',{name:'提交任务'});
  assert.equal(await submitTask.isDisabled(),true);
  await submitTask.evaluate(button=>button.form.requestSubmit());
  assert.equal(submits,0);
  await page.getByRole('button',{name:'忽略本批'}).click();
  assert.equal(await submitTask.isEnabled(),true);
  assert.equal(await page.locator('.task-attachment').count(),2);
  await page.locator('.task-attachment button').first().click();
  await page.locator('.task-attachment button').first().click();
  await fileInput.setInputFiles(Array.from({length:10},(_,index)=>({name:`image-${index}.png`,
   mimeType:'image/png',buffer:Buffer.from(String(index))})));
  assert.equal(await page.locator('.task-attachment').count(),10);
  await page.getByText('较早执行中任务',{exact:true}).waitFor();
  await page.getByText('更早已完成任务',{exact:true}).waitFor();
  assert.equal(listReads,2);
  await page.getByLabel('加载案例').selectOption('data-audit');
  await page.getByLabel('任务优先级').selectOption('3');
  await page.getByText('数字越大，优先级越高；仅影响本次任务。',{exact:true}).waitFor();
  await page.locator('.task-attachment',{hasText:'orders.csv'}).waitFor();
  assert.equal(submits,0);
  await page.getByRole('button',{name:'提交任务'}).click();
  await page.getByText(/上传中 \d+%/).waitFor();
  await page.getByText('当前请求过多，请在 7 秒后重试。（排查编号：probe）',{exact:true}).waitFor();
  assert.equal(submits,0);
  await page.getByRole('button',{name:'提交任务'}).click();
  await page.getByText('服务暂时不可用，正在恢复。',{exact:true}).waitFor();
  await page.getByText('同级队列第 3 位',{exact:true}).first().waitFor();
  assert.equal(await page.getByText('服务暂时不可用，正在恢复。',{exact:true}).count(),0);
  failForegroundRead=true;
  await page.evaluate(()=>{globalThis.__TEST_DOCUMENT_HIDDEN__=true;document.dispatchEvent(new Event('visibilitychange'))});
  await page.waitForTimeout(50);
  await page.evaluate(()=>{globalThis.__TEST_DOCUMENT_HIDDEN__=false;document.dispatchEvent(new Event('visibilitychange'))});
  await page.waitForTimeout(300);
  assert.equal(await page.getByText('服务连接暂时中断，正在重试。',{exact:true}).count(),0);
  const running=page.locator('.task-status.running',{hasText:'执行中'});
  await running.waitFor();
  assert.match(await running.evaluate(node=>getComputedStyle(node).animationName),/task-breathe/);
  await page.getByRole('heading',{name:'正在协调并行任务'}).waitFor();
  await page.getByText('脚本核验和内容生成正在并行处理',{exact:true}).waitFor();
  await page.getByRole('heading',{name:'任务组成'}).waitFor();
  await page.getByText('2/5 已完成',{exact:true}).waitFor();
  await page.getByText('2 项执行中',{exact:true}).waitFor();
  await page.getByText('内容生成',{exact:true}).waitFor();
  await page.getByText('脚本事实核验',{exact:true}).waitFor();
  await page.getByText('视频 1 · 音频 2 · 1/3 已完成',{exact:true}).waitFor();
  assert.equal(graphReads,0);
  await page.getByRole('button',{name:'打开运行图'}).click();
  await page.getByRole('dialog',{name:'运行图'}).waitFor();
  await page.locator('.execution-node').first().waitFor();
  assert.ok(graphReads>=1);
  await page.getByRole('button',{name:'关闭运行图'}).click();
  assert.equal(await page.locator('.task-progress-history').evaluate(node=>node.open),false);
  assert.equal(await page.locator('.task-agent-update').evaluate(node=>node.open),true);
  await page.getByText('正在核对数据',{exact:true}).waitFor();
  await page.getByText('最新进展',{exact:true}).click();
  await page.getByText('已生成公开回复 18 字',{exact:true}).waitFor();
  await page.getByText('最新进展',{exact:true}).click();
  await page.getByText('正在汇总结果',{exact:true}).waitFor();
  await page.getByText('最新进展',{exact:true}).click();
  await page.getByText('已生成公开回复 35 字',{exact:true}).waitFor();
  await page.getByText('最新进展',{exact:true}).click();
  await page.screenshot({path:'.data/evidence/task-progress-desktop.png'});
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.querySelector('.task-progress').getBoundingClientRect().top<innerHeight),true);
  await page.screenshot({path:'.data/evidence/task-progress-mobile.png'});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await page.getByRole('button',{name:'打开运行图'}).click();
  const graphViewport=page.locator('.execution-graph-viewport'),touchNode=page.locator('.execution-node').first();
  await graphViewport.waitFor();
  // A short vertical graph fits at native scale. Zoom in before testing touch panning.
  for(let k=0;k<4;k++)await page.getByTitle('放大',{exact:true}).click();
  await graphViewport.evaluate(node=>{node.scrollLeft=0;node.scrollTop=0});
  assert.equal(await graphViewport.evaluate(node=>node.scrollWidth>node.clientWidth),true);
  const box=await touchNode.boundingBox(),cdp=await page.context().newCDPSession(page);
  const startX=box.x+Math.min(box.width-8,120),startY=box.y+box.height/2;
  await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:startX,y:startY,id:1}]});
  await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:Math.max(12,startX-160),y:startY,id:1}]});
  await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  assert.equal(await graphViewport.evaluate(node=>node.scrollLeft>40),true);
  await page.screenshot({path:'.data/evidence/task-graph-mobile.png'});
  progressCaptured=true;
  await page.getByRole('button',{name:'关闭运行图'}).click();
  await page.setViewportSize({width:1180,height:860});
  await page.getByRole('heading',{name:'确认生成 3 项内容'}).waitFor();
  await page.getByText('查看详细内容',{exact:true}).click();
  await page.getByText('城市夜景品牌短片',{exact:true}).waitFor();
  await page.getByText('中文配音内容',{exact:true}).waitFor();
  assert.equal(detailReads,1);
  await page.getByText('3 项等待确认',{exact:true}).waitFor();
  await page.getByText('内容数量',{exact:true}).waitFor();
  await page.getByText('视频',{exact:true}).waitFor();
  await page.getByText('音频',{exact:true}).waitFor();
  await page.screenshot({path:'.data/evidence/task-confirmation-desktop.png'});
  await page.getByRole('button',{name:'确认',exact:true}).click();
  await page.getByText('已提交确认，正在等待任务继续。',{exact:true}).waitFor();
  assert.equal(await page.getByRole('button',{name:'确认',exact:true}).count(),0);
  await page.getByText('审计完成',{exact:true}).waitFor();
  await page.getByText('媒体结果待核对，请勿重复提交 · video',{exact:true}).click();
  await page.getByText('示例原因',{exact:true}).waitFor();
  await page.getByText('请核对原订单',{exact:true}).waitFor();
  await page.getByText(/排查编号 test-ref/).waitFor();
  const artifact=page.locator('.task-artifact-card',{hasText:'audit-report.md'});
  await artifact.getByRole('button',{name:'预览'}).click();
  await page.getByRole('dialog').waitFor();
  const previewText=page.locator('.media-preview pre');await previewText.waitFor();
  await page.waitForFunction(()=>document.querySelector('.media-preview pre')?.textContent.includes('全部检查完成。'));
  await page.getByRole('button',{name:'关闭预览'}).click();
  await artifact.getByRole('link',{name:'下载'}).waitFor();
  await page.screenshot({path:'.data/evidence/task-completed-desktop.png'});
  assert.equal(await page.getByRole('heading',{name:'提交任务'}).count(),0);
  await page.getByRole('button',{name:'新建任务'}).click();
  await page.getByLabel('加载案例').selectOption('audio-pipeline');
  await page.locator('.task-attachment',{hasText:'tone.wav'}).waitFor();
  await page.getByRole('button',{name:'提交任务'}).click();
  await page.waitForFunction(()=>new URL(location.href).searchParams.get('task')==='audio-task');
  assert.equal(submits,2);
  await page.getByRole('button',{name:'新建任务'}).click();
  await page.getByLabel('加载案例').selectOption('video-edit-extend-chain');
  await page.locator('.task-attachment',{hasText:'edit-direction.md'}).waitFor();
  assert.match(await page.getByLabel('任务要求').inputValue(),/edit_video.*extend_video/);
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.equal(actionResponses,1);
  await page.getByLabel('打开任务列表').click();
  await page.locator('.task-history button',{hasText:'较早执行中任务'}).locator('.task-history-status.succeeded').waitFor();
  assert.ok(statusReads>=1);
  assert.equal(streamRequests,0);
  assert.deepEqual(errors,[]);
  console.log('Task mode browser flow passed');
 }finally{await browser?.close()}
})().catch(error=>{console.error(error);process.exit(1)});
