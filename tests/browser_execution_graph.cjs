const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');

(async()=>{let browser;try{
 const resolver=process.env.TEST_HOST_RESOLVER,browserArgs=['--no-sandbox',...(resolver?[`--host-resolver-rules=${resolver}`]:[])];
 browser=await chromium.launch({headless:true,args:browserArgs,ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1280,height:900}}),errors=[];page.on('pageerror',error=>errors.push(error.message));
 const evidenceRoot=process.env.TEST_EVIDENCE_ROOT||'/data/wujing02/sandbox-harness-platform-parallel-ali/.data/evidence/browser';fs.mkdirSync(evidenceRoot,{recursive:true});
 const now=new Date().toISOString(),started=new Date(Date.now()-5000).toISOString();
 const thread={id:'graph-thread',title:'执行图测试',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',updated_at:now,latest_turn_id:'turn',latest_turn_state:'COMPLETED',unread_completion:false};
 const turns=[{id:'turn',thread_id:thread.id,harness:'codex',model:'gpt-5.6',reasoning_level:'standard',state:'COMPLETED',updated_at:now}];
 const visualRoles={user_turn:'user',continuation:'continuation',primary_harness:'primary_harness',job_group_draft:'job_confirmation',job_group:'job_group',wait_barrier:'wait_barrier',media_batch:'media_group',media_draft:'media_confirmation',media_job:'media_generation',review_gate:'review_gate',interaction:'user_decision'};
 const base=(id,type,role,title,state='SUCCEEDED',location_label='控制面')=>({id,type,role,title,state,visual_role:visualRoles[type]||'worker',location:'test',location_label,started_at:started,ended_at:state==='RUNNING'?null:now,duration_ms:5000,retries:0,activity_count:0,turn_id:'turn'});
 const jobs=Array.from({length:7},(_,index)=>({...base(index===0?'job:child':`job:${index}`,'job',index===0?'子 Harness':'任务执行员',index===0?'分析输入素材':`并行任务 ${index+1}`,index===0?'RUNNING':index===1?'FAILED':'SUCCEEDED',index===0?'OpenSandbox':'宿主 Worker'),visual_role:index===0?'child_harness':'worker',job_id:index===0?'child':`job-${index}`,retries:index===0?1:0,...(index===0?{harness_view:true,objective:'分析输入素材并生成可交付结果',harness:'codex',model:'gpt-5.6',artifacts:[{artifact_id:'artifact-1',filename:'result.svg',artifact_role:'delivery',output_disposition:'delivery',mime:'image/svg+xml'}]}:{}),...(index===1?{error_code:'audio_stream_missing',error_summary:'输入媒体没有可转写的音轨',error_guidance:'请提供含音轨的视频或独立音频文件后重新创建任务。',failed_phase:'input_validation',retryable:false,retry_class:'none',side_effect_state:'none'}:{})}));
 const wait={...base('wait_barrier:main','wait_barrier','子任务等待','正在等待全部子任务返回 · 1/7','RUNNING','协调器'),group_id:'main',progress:{terminal:1,total:7,succeeded:1,failed:0,cancelled:0,blocked:0,unknown:0},remaining_jobs:[{job_id:'child',local_job_id:'生成可视化',descriptor_id:'delegate.harness',state:'RUNNING',started_at:started}]};
 const initialUsage={ordinary_input_tokens:100,cache_read_input_tokens:200,cache_write_input_tokens:300,output_tokens:400},updatedUsage={ordinary_input_tokens:1100,cache_read_input_tokens:1200,cache_write_input_tokens:1300,output_tokens:1400};
 const nodes=[base('turn:input','user_turn','用户输入','制作两份素材'),{...base('turn:primary','primary_harness','主任务执行员','Codex · GPT-5.6','SUCCEEDED','OpenSandbox'),harness_view:true,stage_ms:{queue:41,allocation:641,runtime:70,restore:482,skills:35,files:62,attachments:20,startup:452,execution:91000,user_wait:32100,drain:40,outputs:61,checkpoint:1203,commit:33,save_other:55,cleanup:1310},objective:'制作两份素材',harness:'codex',model:'gpt-5.6',token_usage:initialUsage},{...base('group:main','job_group','并行任务组','7 个并行任务','RUNNING','协调器')},...jobs.map(job=>job.id==='job:child'?{...job,token_usage:{ordinary_input_tokens:10,cache_read_input_tokens:20,cache_write_input_tokens:30,output_tokens:40}}:job),wait,{...base('job:review','job','质量审查员','审查并行任务 2'),visual_role:'reviewer',job_id:'review',harness_view:true,token_usage:{ordinary_input_tokens:5,cache_read_input_tokens:6,cache_write_input_tokens:7,output_tokens:8}},base('gate:review','review_gate','审查发布门','最终成果'),base('interaction:choice','interaction','用户决策','确认交付方式','responded')];
 const edges=[{from:'turn:input',to:'turn:primary',kind:'submitted_by'},{from:'turn:primary',to:'group:main',kind:'submitted_by'},...jobs.map(job=>({from:'group:main',to:job.id,kind:'contains'})),{from:'group:main',to:wait.id,kind:'waits_on'},...jobs.map(job=>({from:job.id,to:wait.id,kind:'reported_to'})),{from:'job:1',to:'job:review',kind:'reviewed_by'},{from:'job:review',to:'gate:review',kind:'review_verdict'},{from:'turn:primary',to:'interaction:choice',kind:'requested_interaction'}];
 const continuationNodes=[...nodes.map(node=>['group:main','job:child'].includes(node.id)?{...node,state:'SUCCEEDED',ended_at:now,duration_ms:6000}:node.id===wait.id?{...node,state:'COMPLETED',title:'全部子任务已返回 · 7/7',ended_at:now,progress:{terminal:7,total:7,succeeded:6,failed:1,cancelled:0,blocked:0,unknown:0}}:node),base('turn:continue:input','continuation','任务续接','并行任务结果已返回','COMPLETED'),base('turn:continue:primary','primary_harness','主任务执行员','Codex · GPT-5.6','RUNNING','OpenSandbox')].map(node=>node.id.startsWith('turn:continue')?{...node,turn_id:'turn-continue'}:node);
 const continuationEdges=[...edges,{from:wait.id,to:'turn:continue:input',kind:'continued_by'},{from:'turn:continue:input',to:'turn:continue:primary',kind:'submitted_by'}];
 let graphCalls=0,activityCalls=0,rawActivityCalls=0,waitCalls=0,terminalSent=false,emitContinuation=false,usageBump=false;
 await page.route('**/api/**',async route=>{const url=new URL(route.request().url()),path=url.pathname,json=value=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(value)});
  if(path.endsWith('/api/session'))return json({ready:true,authentication_required:false,authenticated:false,user:null});
  if(path.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/api/threads'))return json([thread]);if(path.endsWith('/api/threads/graph-thread/turns'))return json(turns);
  if(path.endsWith('/api/threads/graph-thread/items'))return json([{id:'user-1',thread_id:thread.id,turn_id:'turn',sequence:1,type:'user_message',status:'completed',summary:'制作两份素材',payload:{},created_at:started,updated_at:started}]);
  if(path.endsWith('/api/threads/graph-thread/job-waits')){waitCalls++;const terminal=waitCalls>=3,progress=terminal?{terminal:3,total:3,succeeded:2,failed:1,cancelled:0,blocked:0,unknown:0}:waitCalls===2?{terminal:1,total:3,succeeded:1,failed:0,cancelled:0,blocked:0,unknown:0}:{terminal:0,total:3,succeeded:0,failed:0,cancelled:0,blocked:0,unknown:0};return json([{...wait,id:'wait_barrier:chat',turn_id:'turn',state:terminal?'COMPLETED':'RUNNING',progress}])}
  if(path.includes('/api/threads/graph-thread/execution-graph')){graphCalls++;const before=url.searchParams.get('history_before');
   if(before==='page-1')return json({cursor:'older-1',reset:true,nodes:[{...nodes[0],id:'old:input',turn_id:'old'},{...nodes[1],id:'old:primary',turn_id:'old',state:'COMPLETED'}],edges:[{from:'old:input',to:'old:primary',kind:'submitted_by'}],metadata:{next_history_before:'page-2'},historical_available:false});
   if(before==='page-2')return json({cursor:'older-2',reset:true,nodes:[{...nodes[0],id:'oldest:input',turn_id:'oldest'},{...nodes[1],id:'oldest:primary',turn_id:'oldest',state:'COMPLETED'}],edges:[{from:'oldest:input',to:'oldest:primary',kind:'submitted_by'}],metadata:{next_history_before:null},historical_available:false});
   if(graphCalls===1)return json({cursor:'cursor-1',reset:true,nodes,edges,metadata:{},historical_available:true});
   if(usageBump&&!emitContinuation)return json({cursor:'cursor-usage',reset:true,nodes:nodes.map(node=>node.id==='turn:primary'?{...node,token_usage:updatedUsage}:node),edges,metadata:{},historical_available:true});
   if(emitContinuation&&['cursor-1','cursor-usage'].includes(url.searchParams.get('cursor')))return json({cursor:'cursor-live',reset:true,nodes:continuationNodes,edges:continuationEdges,metadata:{},historical_available:true});
   if(url.searchParams.get('include_history')==='true'&&!terminalSent){terminalSent=true;return json({cursor:'cursor-2',reset:true,nodes:continuationNodes.map(node=>node.state==='RUNNING'?{...node,state:'SUCCEEDED',ended_at:now,duration_ms:6000}:node),edges:continuationEdges,metadata:{next_history_before:'page-1'},historical_available:true})}
   return json({cursor:terminalSent?'cursor-2':emitContinuation?'cursor-live':'cursor-1',reset:false,nodes:[],edges:[]});
  }
  if(path.endsWith('/api/jobs/child/activities')){activityCalls++;if(url.searchParams.get('view')==='raw'){rawActivityCalls++;return json([{id:'raw-1',job_id:'child',sequence:1,kind:'text_delta',status:'in_progress',summary:'正在检查输入',payload:{text:'正在检查输入'},created_at:now,updated_at:now}])}return json([{id:'display-1',job_id:'child',sequence:2,cursor_sequence:3,kind:'tool',status:'completed',summary:'commandExecution',raw_count:2,payload:{tool_operation:'artifact',tool_duration_ms:55,detail:{command:'cat /workspace/project/source.png',cwd:'/workspace/project',commandActions:[{type:'read',path:'/workspace/project/source.png'}]},result:{exitCode:0}},created_at:started,updated_at:now},{id:'display-2',job_id:'child',sequence:4,cursor_sequence:5,kind:'tool',status:'completed',summary:'commandExecution',raw_count:2,payload:{detail:{command:'cat /workspace/project/reference.png',cwd:'/workspace/project',commandActions:[{type:'read',path:'/workspace/project/reference.png'}]},result:{exitCode:0}},created_at:started,updated_at:now},{id:'display-3',job_id:'child',sequence:6,cursor_sequence:7,kind:'tool',status:'in_progress',summary:'commandExecution',raw_count:2,payload:{detail:{command:'python /workspace/project/render.py',cwd:'/workspace/project',commandActions:[{type:'unknown'}]}},created_at:now,updated_at:now},{id:'display-4',job_id:'child',sequence:8,cursor_sequence:9,kind:'tool',status:'failed',summary:'工具',raw_count:2,payload:{tool_operation:'media',tool_duration_ms:120,tool_failure_streak:2,tool_outcome_unknown:true,error_code:'media_batch_delivery_pending'},created_at:now,updated_at:now}])}
  if(path.includes('/events'))return route.fulfill({status:200,contentType:'text/event-stream',body:''});return json([]);
 });
 await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:24767/');await page.waitForSelector('.new-thread');await page.getByText('执行图测试',{exact:true}).click();
 await page.waitForSelector('.job-wait-step.running');
 const trigger=page.locator('.execution-graph-trigger');await page.waitForSelector('.execution-graph-trigger.active');const triggerBox=await trigger.boundingBox(),topbarBox=await page.locator('.topbar').boundingBox();assert.ok(triggerBox.x>topbarBox.width*.65);assert.notEqual(await trigger.evaluate(node=>getComputedStyle(node).animationName),'none');
 assert.match(await page.locator('.job-wait-step').textContent(),/0\/3/);assert.notEqual(await page.locator('.job-wait-spinner').evaluate(node=>getComputedStyle(node).animationName),'none');await page.waitForFunction(()=>document.querySelector('.job-wait-step')?.textContent.includes('1/3'));await page.waitForFunction(()=>document.querySelector('.job-wait-step')?.textContent.includes('3/3'));assert.match(await page.locator('.job-wait-step').textContent(),/2 成功 · 1 失败/);assert.equal(await page.locator('.job-wait-spinner').count(),0);await page.screenshot({path:`${evidenceRoot}/job-wait-chat.png`,fullPage:true});const terminalWaitCalls=waitCalls;await page.waitForTimeout(1200);assert.equal(waitCalls,terminalWaitCalls);
 assert.equal(graphCalls,0,'closed graph must not poll');
 assert.equal(await page.locator('.execution-graph-trigger.active').count(),0,'the wait completed');
 await trigger.click();
 const desktopModal=await page.locator('.execution-graph-modal').boundingBox();assert.ok(desktopModal.width>=1250&&desktopModal.height>=870,JSON.stringify(desktopModal));
 await page.waitForSelector('.execution-graph-canvas');
 await page.waitForTimeout(300);
 assert.equal(graphCalls,1,'a cursor change must not initiate a second read');
 assert.ok(await trigger.locator('span').count(),'an open graph displays its live count');
 assert.equal(await page.locator('.execution-node').count(),5);assert.equal(await page.locator('.execution-edge').count(),4);assert.match(await page.locator('[data-node-id="group:main"]').textContent(),/7 个任务/);assert.match(await page.locator('[data-node-id="wait_barrier:main"]').textContent(),/1\/7/);
 const checkGraphBounds=async()=>{
  const bounds=await page.evaluate(()=>{
   const rect=selector=>document.querySelector(selector).getBoundingClientRect();
   const stage=rect('.graph-stage'),detail=rect('.execution-details');
   return {width:innerWidth,stageRight:stage.right,detailLeft:detail.left,
    viewportRight:rect('.execution-graph-viewport').right,controlsRight:rect('.graph-zoom button:last-child').right,
    detailTop:detail.top,stageBottom:stage.bottom};
  });
  assert.ok(bounds.viewportRight<=bounds.stageRight+1&&bounds.controlsRight<=bounds.stageRight+1,JSON.stringify(bounds));
  assert.ok(bounds.stageRight<=bounds.detailLeft+1||bounds.stageBottom<=bounds.detailTop+1,JSON.stringify(bounds));
 };
 await page.locator('.graph-stages').waitFor();
 await checkGraphBounds();
 await page.locator('.graph-stages').evaluate(el=>{el.scrollLeft=el.scrollWidth});
 await checkGraphBounds();
 await page.getByRole('button',{name:'展开 7 个任务',exact:true}).click();await page.waitForFunction(()=>document.querySelectorAll('.execution-node').length===14);assert.equal(await page.locator('.execution-edge').count(),20);
 for(const [id,role] of [['turn:input','user'],['turn:primary','primary_harness'],['group:main','job_group'],['job:child','child_harness'],['job:review','reviewer'],['gate:review','review_gate'],['interaction:choice','user_decision']]){const node=page.locator(`[data-node-id="${id}"]`);assert.equal(await node.getAttribute('data-visual-role'),role);assert.equal(await node.locator('.execution-role-icon').count(),1);assert.equal(await node.locator('.execution-status-icon').count(),1)}
 const roleTitleGeometry=await page.locator('[data-node-id="turn:input"]').evaluate(node=>{const icon=node.querySelector('.execution-role-icon').getBoundingClientRect(),name=node.querySelector('strong').getBoundingClientRect();return {centerDelta:Math.abs((icon.top+icon.height/2)-(name.top+name.height/2)),gap:name.left-icon.right}});assert.ok(roleTitleGeometry.centerDelta<=1,JSON.stringify(roleTitleGeometry));assert.ok(roleTitleGeometry.gap>=8,JSON.stringify(roleTitleGeometry));
 const groupNode=page.locator('[data-node-id="group:main"]'),childNode=page.locator('[data-node-id="job:child"]'),reviewNode=page.locator('[data-node-id="job:review"]');const bands=await Promise.all([groupNode,childNode,reviewNode].map(node=>node.getAttribute('data-band').then(Number)));assert.ok(bands[0]<=bands[1]&&bands[1]<=bands[2]);assert.notEqual(await childNode.evaluate(node=>getComputedStyle(node).animationName),'none');
 const compactBox=await childNode.boundingBox();assert.ok(Math.abs(compactBox.width-170)<1&&Math.abs(compactBox.height-82)<1,JSON.stringify(compactBox));const nodeBoxes=await page.locator('.execution-node').evaluateAll(nodes=>nodes.map(node=>{const box=node.getBoundingClientRect();return {id:node.dataset.nodeId,band:Number(node.dataset.band),left:box.left,right:box.right,top:box.top,bottom:box.bottom}}));for(let i=0;i<nodeBoxes.length;i++)for(let j=i+1;j<nodeBoxes.length;j++)if(nodeBoxes[i].band===nodeBoxes[j].band){const overlap=nodeBoxes[i].left<nodeBoxes[j].right&&nodeBoxes[j].left<nodeBoxes[i].right&&nodeBoxes[i].top<nodeBoxes[j].bottom&&nodeBoxes[j].top<nodeBoxes[i].bottom;assert.equal(overlap,false,JSON.stringify([nodeBoxes[i],nodeBoxes[j]]))}
 await page.getByRole('button',{name:'收起 7 个任务',exact:true}).click();
 await page.getByRole('button',{name:'定位受阻'}).click();
 await page.locator('[data-node-id="job:1"].selected').waitFor();
 await page.getByLabel('筛选节点状态').selectOption('');
 await page.getByLabel('定位节点',{exact:true}).fill('分析输入素材');
 await page.locator('[data-node-id="job:child"].selected').waitFor();
 await page.getByLabel('定位节点',{exact:true}).fill('');
 await page.getByTitle('适应画布',{exact:true}).click();
 await page.waitForFunction(()=>{const el=document.querySelector('.execution-graph-viewport');return el.scrollHeight<=el.clientHeight+1});
 await page.getByTitle('原始大小',{exact:true}).click();
 const originalUrl=page.url();for(const [id,label] of [['turn:input','用户输入'],['group:main','并行任务组'],['gate:review','审查发布门'],['interaction:choice','用户决策']]){await page.locator(`[data-node-id="${id}"]`).click();assert.match(await page.locator('.execution-node-facts').textContent(),new RegExp(label));assert.equal(page.url(),originalUrl)}
 const primaryNode=page.locator('[data-node-id="turn:primary"]');assert.match(await primaryNode.textContent(),/1k tokens/);await primaryNode.click();assert.match(await page.locator('.harness-run-details').textContent(),/制作两份素材/);assert.equal(await page.locator('.execution-node-facts').count(),0);assert.equal(await page.getByRole('button',{name:'查看诊断事件'}).count(),0);assert.equal(await page.locator('.harness-token-metric').count(),4);assert.match(await page.locator('.harness-token-usage').textContent(),/普通输入/);const usageLabels=await page.locator('.harness-token-metric small').evaluateAll(labels=>labels.map(label=>({text:label.textContent,clientWidth:label.clientWidth,scrollWidth:label.scrollWidth})));assert.deepEqual(usageLabels.map(label=>label.text),['普通输入','缓存读取','缓存写入','输出']);for(const label of usageLabels)assert.ok(label.scrollWidth<=label.clientWidth,JSON.stringify(label));const ordinary=page.locator('[data-token-kind="ordinary"]');assert.equal(Number(await ordinary.getAttribute('data-token-value')),100);usageBump=true;await page.waitForFunction(()=>{const value=Number(document.querySelector('[data-token-kind="ordinary"]')?.dataset.tokenValue);return value>100&&value<1100});await page.waitForFunction(()=>Number(document.querySelector('[data-token-kind="ordinary"]')?.dataset.tokenValue)===1100);
 const trends=page.locator('.usage-trends').filter({hasText:'轮次用量趋势'});
 await trends.locator('summary').click();
 assert.match(await trends.innerText(),/累计|主执行/);
 assert.match(await trends.innerText(),/缓存读取占输入/);
 assert.ok(await trends.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
 await trends.locator('summary').click();
 await page.locator('[data-node-id="job:1"]').click();const failureText=await page.locator('.execution-details').textContent();assert.match(failureText,/输入媒体没有可转写的音轨/);assert.match(failureText,/请提供含音轨的视频/);assert.match(failureText,/输入校验/);assert.match(failureText,/未发生外部副作用/);
 const viewport=page.locator('.execution-graph-viewport');
 const start=await viewport.evaluate(node=>{
  node.scrollTop=120;
  const box=node.getBoundingClientRect();
  for(let y=box.top+10;y<box.bottom-90;y+=10){
   for(let x=box.left+10;x<box.right-10;x+=10){
    const hit=document.elementFromPoint(x,y);
    if(node.contains(hit)&&!hit.closest('.execution-node'))return {x,y,scroll:node.scrollTop};
   }
  }
 });
 assert.ok(start?.scroll>0,'graph must be scrollable and have a free pan surface');
 await page.mouse.move(start.x,start.y);await page.mouse.down();
 await page.mouse.move(start.x,start.y+80,{steps:5});await page.mouse.up();
 assert.ok(await viewport.evaluate(node=>node.scrollTop)<start.scroll);

 const draggable=page.locator('[data-node-id="job:child"]');await draggable.scrollIntoViewIfNeeded();const beforeDrag=await draggable.boundingBox();await page.mouse.move(beforeDrag.x+80,beforeDrag.y+35);await page.mouse.down();await page.mouse.move(beforeDrag.x+115,beforeDrag.y+55);await page.mouse.up();const afterDrag=await draggable.boundingBox();assert.ok(afterDrag.x-beforeDrag.x>20&&afterDrag.y-beforeDrag.y>10,JSON.stringify({beforeDrag,afterDrag}));
 await draggable.click();await draggable.click();await page.waitForTimeout(500);const harnessPanel=page.locator('.harness-run-details'),detailText=await harnessPanel.textContent();assert.ok(activityCalls>0&&detailText.includes('分析输入素材并生成可交付结果'),JSON.stringify({activityCalls,detailText}));assert.match(detailText,/执行处理命令/);assert.match(detailText,/python \/workspace\/project\/render\.py/);assert.match(detailText,/读取资料/);assert.match(detailText,/2 项操作/);assert.match(detailText,/result\.svg/);assert.equal(await page.locator('.execution-node-facts').count(),0);assert.equal(await page.getByRole('button',{name:'查看诊断事件'}).count(),0);assert.equal(rawActivityCalls,0);assert.ok(!detailText.includes('commandExecution')&&!detailText.includes('原始事件'));
 const chain=harnessPanel.locator('.tool-chain');
 await checkGraphBounds();
 await chain.locator('summary').click();
 await chain.getByText('sandbox-media',{exact:true}).waitFor({timeout:5000});
 assert.match(await chain.innerText(),/连续失败 2 次/);
 assert.match(await chain.innerText(),/请勿重复提交/);
 assert.match(await chain.innerText(),/175 ms/);
 await chain.getByRole('checkbox').check();
 assert.equal(await chain.locator('li').count(),1);
 await chain.locator('summary').click();
 await page.getByRole('button',{name:'关闭运行图'}).click();
 const closedReads=[graphCalls,activityCalls];
 await page.waitForTimeout(6200);
 assert.deepEqual([graphCalls,activityCalls],closedReads,'closing the panel must stop both loops');
 await trigger.click();
 await harnessPanel.waitFor();
 await page.waitForTimeout(300);
 assert.equal(graphCalls,closedReads[0]+1);
 const visibility=state=>page.evaluate(value=>{
   Object.defineProperty(document,'visibilityState',{configurable:true,value});
   document.dispatchEvent(new Event('visibilitychange'));
 },state);
 await visibility('hidden');
 await page.waitForTimeout(100);
 const backgroundReads=[graphCalls,activityCalls];
 await page.waitForTimeout(6200);
 assert.deepEqual([graphCalls,activityCalls],backgroundReads,'hidden graph must not poll');
 await visibility('visible');
 await page.waitForTimeout(500);
 assert.equal(graphCalls,backgroundReads[0]+1);
 assert.equal(activityCalls,backgroundReads[1]+1);
 await page.screenshot({path:`${evidenceRoot}/harness-run-details.png`,fullPage:true});const commandPhase=page.locator('.harness-timeline-group').filter({hasText:'执行处理命令'});assert.match(await commandPhase.locator('summary').textContent(),/python \/workspace\/project\/render\.py/);await commandPhase.locator('summary').click();assert.match(await commandPhase.locator('.harness-timeline-children').textContent(),/python \/workspace\/project\/render\.py/);const readPhase=page.locator('.harness-timeline-group').filter({hasText:'读取资料'});assert.equal(await readPhase.locator('.harness-timeline-children').isVisible(),false);await readPhase.locator('summary').click();assert.equal(await readPhase.locator('.harness-timeline-children').isVisible(),true);assert.match(await readPhase.textContent(),/cat \/workspace\/project\/source.png/);assert.match(await readPhase.textContent(),/cat \/workspace\/project\/reference.png/);
 await page.locator('[data-node-id="wait_barrier:main"]').click();await page.waitForSelector('.execution-remaining-jobs');assert.match(await page.locator('.execution-remaining-jobs').textContent(),/生成可视化/);
 emitContinuation=true;await page.waitForFunction(()=>document.querySelector('.execution-turn-select')?.value==='turn-continue');assert.ok(await page.locator('[data-node-id="turn:continue:primary"]').count());await page.locator('.execution-turn-select').selectOption('turn');await page.waitForSelector('.execution-follow-current');await page.getByRole('button',{name:'返回当前执行'}).click();await page.waitForFunction(()=>document.querySelector('.execution-turn-select')?.value==='turn-continue');
 await page.getByRole('button',{name:'展开历史'}).click();await page.waitForFunction(()=>!document.querySelector('.execution-graph-trigger')?.classList.contains('active'));assert.equal(await trigger.locator('span').count(),0);const terminalActivityCalls=activityCalls;await page.waitForTimeout(1200);assert.equal(activityCalls,terminalActivityCalls);
 await page.getByRole('button',{name:'加载更早'}).click();await page.waitForFunction(()=>document.querySelector('.execution-turn-select')?.options.length===3);await page.getByRole('button',{name:'加载更早'}).click();await page.waitForFunction(()=>document.querySelector('.execution-turn-select')?.options.length===4);assert.equal(await page.getByRole('button',{name:'加载更早'}).count(),0);
 await page.locator('.execution-turn-select').selectOption('turn-continue');await page.getByRole('button',{name:'恢复自动布局'}).click();await viewport.evaluate(node=>{node.scrollLeft=0;node.scrollTop=0});await page.screenshot({path:`${evidenceRoot}/execution-graph-desktop.png`,fullPage:true});await page.setViewportSize({width:390,height:844});await page.waitForTimeout(300);await viewport.evaluate(node=>{node.scrollLeft=0;node.scrollTop=0});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));const modal=await page.locator('.execution-graph-modal').boundingBox();assert.ok(modal.x<1&&modal.width<=390&&modal.height<=844);const mobileNode=await page.locator('.execution-node').first().boundingBox();assert.ok(mobileNode.height>=92,JSON.stringify(mobileNode));await page.screenshot({path:`${evidenceRoot}/execution-graph-mobile.png`,fullPage:true});
 await checkGraphBounds();
 for(const width of [320,768,1024,1440]){
  await page.setViewportSize({width,height:800});
  await page.waitForTimeout(160);
  await checkGraphBounds();
 }
 assert.deepEqual(errors,[]);console.log(JSON.stringify({passed:true,topology:true,branch_join:true,group_collapse:true,canvas_pan:true,node_drag:true,breathing_closed_loop:true,history_pages:true,mobile:true,page_errors:0}));
}finally{await browser?.close()}})().catch(error=>{console.error(error);process.exit(1)});
