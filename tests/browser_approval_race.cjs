const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{const b=await chromium.launch({headless:true,args:['--no-sandbox']});try{
 const base='http://127.0.0.1:'+Number(process.argv[2])+'/',c=await b.newContext({baseURL:base}),a=await c.newPage(),other=await c.newPage();
 c.setDefaultTimeout(6000);
 async function create(path,data){const r=await c.request.post('api/'+path,{data});assert.equal(r.status(),200,path);return r.json()}
 assert.ok(process.env.APPROVAL_FIXTURE_ID);
 const fixture=await c.request.get('approval-test-instance');
 assert.equal((await fixture.json()).id,process.env.APPROVAL_FIXTURE_ID);
 await c.request.get('api/session');
 const t=await create('threads',{harness:'codex',model:'gpt-5.6',reasoning_level:'standard',title:'Approval'});
 const turn=await create('threads/'+t.id+'/turns',{message:'test',idempotency_key:'job-api-origin-turn'});
 const job=(id,kind,d,sha,parameters,role)=>({local_job_id:id,kind,adapter:d,descriptor_id:d,descriptor_version:'1',descriptor_digest:sha.repeat(64),idempotency_key:'job-'+id+'-key',parameters,expected_outputs:[{artifact_role:role,min_items:1}]});
 const jobs=[job('generate','provider','image.generate','c',{kind:'image',model:'seedream-5.0',generation_mode:'text_to_image',parameters:{prompt:'one image'}},'generated_images'),job('render','operation','media.render','b',{recipe:{operation:'image.resize',input_role:'source',width:64,height:64,output_filename:'rendered.png'}},'rendered_media')];
 const {draft}=await create('job-group-drafts',{thread_id:t.id,origin_turn_id:turn.id,idempotency_key:'job-api-group-key',jobs});
 for(const p of [a,other]){await p.goto('?thread='+t.id);await p.locator('.approval-toggle').click();await p.locator('.job-group-confirm').waitFor()}
 const delta=other.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/turns')&&r.request().headers()['x-transcript-base']);
 await other.getByTitle('移除 render').click();await other.getByTitle('移除 render').waitFor({state:'detached'});
 const {page}=await (await delta).json();
 assert.ok(page.rows.length>0&&page.rows.every(Number.isInteger));
 assert.equal(await a.locator('.job-group-member').count(),2);
 const [r]=await Promise.all([a.waitForResponse(r=>r.url().endsWith('/confirm')),a.locator('.job-group-confirm').click()]);
 assert.equal(r.status(),409);assert.equal((await r.json()).detail,'draft_digest_conflict');
 await a.getByText(/确认内容已变更/).waitFor();
 const status=await (await c.request.get('api/job-group-drafts/'+draft.id)).json();assert.equal(status.confirmed_group_id,'');
 console.log('two-page stale approval blocked, no group created');
}finally{await b.close()}})().catch(e=>{console.error(e.message.slice(0,280));process.exitCode=1});
