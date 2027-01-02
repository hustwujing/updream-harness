const assert=require('node:assert/strict');
const {createHash}=require('node:crypto');
const {chromium}=require('playwright');

async function test(browser,width,authenticated){
 const page=await browser.newPage({viewport:{width,height:850}});
 page.setDefaultTimeout(8000);
 const a='a'.repeat(32),b='b'.repeat(32),group='c'.repeat(32),late='d'.repeat(32);
 const now=new Date().toISOString();
 const model={harness:'codex',model:'gpt-5.6',reasoning_level:'standard',updated_at:now};
 const threads=[a,b].map((id,i)=>({...model,id,title:i?'其他会话':'素材研究',latest_turn_id:id,latest_turn_state:'COMPLETED'}));
 const scope={thread_id:a,origin_turn_id:a};
 const founder=(id,source)=>({...scope,id:(id===group?'e':'f').repeat(32),confirmed_group_id:id,state:'CONFIRMED',
   jobs:[{adapter:'reference.discover',parameters:{source}}]});
 const url='https://www.douyin.com/video/7123456789012345678';
 let outcome="SUCCEEDED",loaded=0,submitted=0,external=0,failed=0,enabled=true;
 let notify,release;
 const requested=new Promise(ok=>notify=ok),resume=new Promise(ok=>release=ok);
 page.on('pageerror',()=>failed++);
 await page.route('**/*',async route=>{
  const req=route.request(),u=new URL(req.url()),path=u.pathname;
  if(u.origin!==new URL(process.env.TEST_BASE_URL).origin){external++;return route.abort()}
  if(!path.includes('/api/'))return route.continue();
  const json=value=>route.fulfill({status:200,json:value});
  if(path.endsWith('/session'))return json({ready:true,authenticated,user:authenticated?{id:'qa',username:'qa'}:null,reference_catalog:enabled});
  if(path.endsWith('/user-skills'))return json({items:[]});
  if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:model.model,
    models:[{id:model.model,label:'GPT',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/threads'))return json(u.searchParams.get('archived')==='true'?[]:threads);
  if(path.endsWith('/turns')){
   if(req.method()==='POST')submitted++;
   const id=path.split('/').at(-2);
   return json([{...model,id,thread_id:id,state:'COMPLETED'}]);
  }
  if(path.endsWith('/items')){
   const id=path.split('/').at(-2);
   return json([{id:'msg-'+id,thread_id:id,turn_id:id,type:'agent_message',sequence:1,summary:'已完成本轮。',payload:{},status:'completed'}]);
  }
  if(path.endsWith('/job-group-drafts'))return json(path.includes(a)?[founder(group,'douyin'),founder(late,'images')]:[]);
  if(path.includes('/job-groups/')){
   loaded++;
   const id=path.split('/').at(-1);
   if(id===late){notify();await resume}
   if(outcome!=='SUCCEEDED')return json({group:{id,...scope},jobs:[{group_id:id,...scope,
    adapter:'reference.discover',state:outcome,result:{error_code:'reference_source_rejected',
     troubleshooting_id:'b'.repeat(32),error_detail:'PRIVATE_FIELD'}}]});
   const result=id===group?{source:'douyin',sources:[
    {url,title:'长标题'.repeat(40),hidden:'PRIVATE_FIELD'},
    {url:'https://localhost/secret',title:'PRIVATE_HOST'},
    {url:url+'?token=PRIVATE_TOKEN',title:'PRIVATE_QUERY'},
    {url:'https://www.douyin.com/user/abc',title:'PRIVATE_WRONG_TYPE'}]}:
    {source:'images',sources:[{url:'https://example.org/image.png',kind:'image_link',title:'迟到图片'}]};
   return json({group:{id,...scope},jobs:[{group_id:id,...scope,adapter:'reference.discover',state:'SUCCEEDED',result}]});
  }
  if(path.endsWith('/uploads/prepare'))return json({fallback:true});
  if(path.endsWith('/uploads')){
   const data=req.postDataBuffer(),sha256=createHash('sha256').update(data).digest('hex');
   return json({name:'qa.mp4',size:data.length,sha256,mime:'video/mp4',object_ref:'sha256:'+sha256});
  }
  if(path.includes('/events'))return route.fulfill({contentType:'text/event-stream',body:''});
  return json([]);
 });
 async function switchTo(label,id){
  const menu=page.getByLabel('打开会话列表');
  if(await menu.isVisible())await menu.click();
  await page.locator('.thread-list button').filter({hasText:label}).first().click();
  await page.waitForFunction(id=>new URL(location.href).searchParams.get('thread')===id&&document.querySelector('.composer textarea:enabled'),id);
 }
 await page.goto(process.env.TEST_BASE_URL+'?thread='+a);
 const draft=page.locator('.composer textarea:enabled');
 await draft.fill('保留文字');
 await page.locator('.composer input[type=file]:enabled').setInputFiles({name:'qa.mp4',mimeType:'video/mp4',buffer:Buffer.from('video')});
 await page.locator('.attachments .succeeded').waitFor();
 const cards=page.locator('.research-sources');
 await cards.first().waitFor();
 assert.equal(await cards.count(),2);assert.equal(loaded,0);
 await cards.first().locator('summary').click();
 const button=cards.first().getByRole('button',{name:'加入草稿'});
 await button.waitFor();
 assert.equal(loaded,1);
 assert.equal(await cards.locator('a').count(),1);
 assert.equal(await cards.locator('a').getAttribute('href'),url);
 assert.ok(!(await cards.first().innerText()).includes('PRIVATE'));
 assert.ok(await cards.first().evaluate(el=>el.scrollWidth<=el.clientWidth+1));
 await button.click();
 await cards.getByRole('button',{name:'已加入草稿',disabled:true}).waitFor();
 const text='保留文字\n参考视频页：'+url;
 assert.equal(await draft.inputValue(),text);
 assert.equal(await page.locator('.attachments .succeeded').count(),1);
 await cards.last().locator('summary').click();
 await requested;
 await switchTo('其他会话',b);release();
 assert.equal(await draft.inputValue(),'');
 assert.equal(await cards.count(),0);
 await draft.fill('B的草稿');
 await switchTo('素材研究',a);
 assert.equal(await draft.inputValue(),text);
 assert.equal(await page.locator('.attachments .succeeded').count(),1);
 assert.equal(await page.getByText('迟到图片').count(),0);
 outcome='FAILED';await page.reload();await cards.first().locator('summary').click();
 await cards.first().getByText(/检索来源拒绝/).waitFor();
 assert.ok((await cards.first().innerText()).includes('b'.repeat(32)));
 assert.ok(!(await cards.first().innerText()).includes('PRIVATE_FIELD'));
 outcome='UNKNOWN';await page.reload();await cards.first().locator('summary').click();
 await cards.first().getByText(/不要重复提交/).waitFor();
 assert.equal(await cards.locator('a').count(),0);
 enabled=false;await page.reload();await draft.waitFor();
 assert.equal(await cards.count(),0);
 assert.equal(submitted,0);assert.equal(external,0);assert.equal(failed,0);
 console.log('candidate cards passed',width,authenticated);
 await page.close();
}
(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try{for(const authenticated of [false,true])for(const width of [1280,390])await test(browser,width,authenticated)}
 finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
