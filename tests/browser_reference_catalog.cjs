const assert=require('node:assert/strict');
const {chromium}=require('playwright');
(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try{
  for(const width of [390,1280]){
   const page=await browser.newPage({viewport:{width,height:850}});
   page.setDefaultTimeout(6000);
   const id='a'.repeat(32),common={harness:'codex',model:'gpt-5.6',reasoning_level:'standard',updated_at:new Date().toISOString()};
   const errors=[];page.on('pageerror',e=>errors.push(e.message));
   let enabled=false,requests=0,sends=0;
   await page.route('**/api/**',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname;
    if(req.method()==='POST' && /\/(turns|inputs)$/.test(path))sends++;
    const json=(json,status=200)=>route.fulfill({status,json});
    if(path.endsWith('/session'))return json({ready:true,authenticated:false,reference_catalog:enabled});
    if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:common.model,
     models:[{id:common.model,label:'GPT',available:true,reasoning:[{id:'standard',label:'standard'}]}]}]);
    if(path.endsWith('/threads'))return json(url.searchParams.get('archived')==='true'?[]:[{...common,id,title:'Test'}]);
    if(path.endsWith('/turns'))return json([{...common,id,thread_id:id,state:'COMPLETED'}]);
    if(path.endsWith('/references/preview')){
     return route.fulfill({contentType:'image/jpeg',body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')});
    }
    if(path.endsWith('/references/import')){
     assert.deepEqual(req.postDataJSON(),{snapshot_id:'f'.repeat(64),item_id:id,version:1,member_id:'2'.repeat(64),turn_id:id});
     return json({draft:{id:'sample',state:'AWAITING_CONFIRMATION',request_digest:'a'.repeat(64)}});
    }
    if(path.endsWith('/job-group-drafts/sample/confirm')){
     assert.equal(req.headers()['x-draft-version'],'a'.repeat(64));
     return json({jobs:[{id:'job'}]});
    }
    if(path.endsWith('/user-skills'))return json({items:[]});
    if(path.endsWith('/references/resolve')){
     assert.deepEqual(req.postDataJSON(),{snapshot_id:'f'.repeat(64),item_id:id,version:1});
     return json({...req.postDataJSON(),title:'第一页角色',kind:'character',media_count:1,
      media:[{id:'2'.repeat(64),preview:true,format:'png',size:303}],slots:[],variants:[],appearances:['春装']});
    }
    if(path.endsWith('/references/search')){
     requests++;assert.ok(path.endsWith('/'+id+'/references/search'));
     if(!enabled)return json({detail:'reference_unavailable'},404);
     const data=req.postDataJSON();
     if(data.query==='error')return json({detail:'reference_unavailable'},503);
     return json({snapshot_id:'f'.repeat(64),items:[{kind:'character',version:1,item_id:id,title:data.cursor?'第二页角色':'第一页角色',missing_members:1}],next_cursor:data.cursor?null:'next'});
    }
    return json([]);
   });
   await page.goto(process.env.TEST_BASE_URL+'?thread='+id);
   const draft=page.locator('.composer textarea');
   await draft.waitFor();
   assert.equal(await page.getByRole('button',{name:'素材库'}).count(),0);
   enabled=true;await page.reload();await draft.fill('用户草稿');
   await page.getByRole('button',{name:'素材库'}).click();
   await page.getByText('第一页角色').waitFor();
   await page.getByRole('button',{name:'查看详情'}).click();
   await page.getByText('春装',{exact:false}).waitFor();
   await page.getByRole('button',{name:'预览图片'}).click();
   await page.locator('.reference-catalog img').waitFor();
   await page.getByRole('button',{name:'导入项目'}).click();
   await page.getByRole('button',{name:'确认导入'}).click();
   await page.getByText('导入任务已提交。').waitFor();
   await page.getByRole('button',{name:'返回目录'}).click();
   await page.getByRole('button',{name:'下一页'}).click();
   await page.getByText('第二页角色').waitFor();
   const search=page.getByLabel('搜索素材');
   await search.fill('error');await search.press('Enter');
   await page.getByText('素材服务暂不可用。先检查原任务状态，保留已有选择。').waitFor();
   assert.equal(await page.getByText('第二页角色').count(),0);
   enabled=false;await search.fill('test');await search.press('Enter');
   await page.getByRole('button',{name:'素材库'}).waitFor({state:'detached'});
   assert.equal(sends,0);assert.equal(await draft.inputValue(),'用户草稿');assert.equal(requests,5); // Returning from detail revalidates the snapshot.
   assert.deepEqual(errors,[]);await page.close();console.log('catalog passed',width);
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
