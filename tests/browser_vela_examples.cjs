const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{
  const page=await browser.newPage({reducedMotion:'reduce'});
  const errors=[],writes=[];
  page.on('pageerror',error=>errors.push(error.message));
  page.setDefaultTimeout(5000);
  const base=process.env.TEST_BASE_URL||'http://127.0.0.1:24989/';
  await page.route('**/vela/**',async route=>{
   const request=route.request(),url=new URL(request.url()),path=url.pathname;
   if(request.method()!=='GET')writes.push(path);
   const json=value=>route.fulfill({json:value});
   if(path.endsWith('/api/session'))return json({ready:true});
   if(path.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-6',models:[{id:'gpt-6',label:'GPT-6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
   if(path.endsWith('/api/threads'))return json([{id:'thread1',title:'客户调研',harness:'codex',updated_at:new Date().toISOString()}]);
   if(path.endsWith('/task-client/api/tasks'))return json({items:[{task_id:'task1',title:'季度报告',status:'RUNNING'}]});
   if(path.includes('/api/'))return json([]);
   const asset=path.replace(/^\/vela\/(task-client\/)?/,'');
   const response=await route.fetch({url:base+asset});
   if(path.endsWith('/task-client/'))return route.fulfill({response,body:(await response.text()).replace('<head>','<head><script>window.__TASK_CLIENT_MODE__=true</script>')});
   return route.fulfill({response});
  });
  for(const task of [false,true]){
   await page.setViewportSize({width:1440,height:900});
   await page.goto(base+'vela/'+(task?'task-client/':''));
   await page.locator('.sidebar').getByText('客户调研',{exact:true}).waitFor();
   await page.locator('.sidebar').getByText('季度报告',{exact:true}).waitFor();
   const input=page.locator(task?'.task-sidebar textarea':'.composer textarea');
   await input.waitFor();
   if(!task)assert.equal(await page.locator('.top-actions .execution-graph-trigger').count(),0);
   await page.evaluate(()=>document.fonts.ready);
   if(process.env.VELA_EVIDENCE)await page.screenshot({path:process.env.VELA_EVIDENCE+'/'+(task?'task':'home')+'.png'});
   await input.fill('保留这份草稿');
   if(task)await page.getByText('全部示例').click();
   else{
    await page.locator('#expand').click();
    assert.equal(await page.locator('#chips button:not(#expand),#more button').count(),12);
    await page.locator('#more button').last().click();
   }
   assert.equal(await page.locator('#category option').count(),12);
   for(let i=0;i<12;i++){
    await page.locator('#category').selectOption(String(i));
    assert.equal(await page.locator('#pick button').count(),6);
    for(let j=0;j<6;j++){
     await page.locator('#pick button').nth(j).click();
     assert.ok((await page.locator('#prompt').textContent()).length>40);
    }
   }
   for(const width of [390,320]){
    await page.setViewportSize({width,height:820});
    assert.ok(await page.getByRole('dialog',{name:'示例库'}).evaluate(el=>el.scrollWidth<=el.clientWidth+1));
   }
   const example=await page.locator('#prompt').textContent();
   await page.locator('#apply').click();
   assert.equal(await input.inputValue(),example);
   await page.getByText('恢复原草稿').click();
   assert.equal(await input.inputValue(),'保留这份草稿');
   await input.fill('');
   await page.evaluate(()=>document.querySelector('main').scrollTop=0);
   assert.ok(await page.locator('main').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
   if(process.env.VELA_EVIDENCE)await page.screenshot({path:process.env.VELA_EVIDENCE+'/'+(task?'task':'home')+'320.png'});
  }
  assert.deepEqual(errors,[]);
  assert.deepEqual(writes,[]);
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
