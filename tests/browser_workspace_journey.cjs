/* Real loopback API and storage. No route mocking or page injection. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{
  for(const width of [1280,390]){
   const baseURL='http://127.0.0.1:'+Number(process.argv[2])+'/';
   const context=await browser.newContext({baseURL,viewport:{width,height:850},isMobile:width<700,hasTouch:width<700});
   assert.ok(process.env.APPROVAL_FIXTURE_ID);
   const check=await context.request.get('approval-test-instance');
   assert.equal((await check.json()).id,process.env.APPROVAL_FIXTURE_ID);
   const page=await context.newPage(),errors=[];
   page.setDefaultTimeout(8000);
   page.on('pageerror',e=>errors.push(e.name));
   await page.goto('/');
   if(width===1280){
    const username='review.user',pass=require('node:crypto').randomUUID();
    await page.getByTitle('登录',{exact:true}).click();
    await page.getByRole('button',{name:'注册',exact:true}).click();
    await page.getByLabel('账号',{exact:true}).fill(username);
    await page.getByLabel('密码',{exact:true}).fill(pass);
    await page.getByLabel('再次输入').fill(pass);
    await page.getByRole('button',{name:'创建账号'}).click();
    await page.getByTitle(username,{exact:true}).click();
    await page.getByRole('button',{name:'退出登录'}).click();
    await page.getByTitle('登录',{exact:true}).click();
    await page.getByLabel('账号',{exact:true}).fill(username);
    await page.getByLabel('密码',{exact:true}).fill(pass);
    await page.locator('.auth-primary').click();
    await page.getByTitle(username,{exact:true}).waitFor();
    console.log('registration, logout and login passed');
   }
   const text='Workspace journey '+width;
   await page.locator('.composer textarea').fill(text);
   await page.locator('.composer-shell input[type=file]').setInputFiles({
    name:'evidence.txt',mimeType:'text/plain',buffer:Buffer.from('local fixture')});
   await page.locator('.attachments .succeeded').waitFor();
   const sent=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/turns'));
   await page.locator('button.send:not(.stop)').click();
   const receipt=await sent;
   assert.ok(receipt.ok(),'create turn '+receipt.status());
   const turn=await receipt.json();
   assert.equal(turn.attachments.length,1);
   const visible=page.locator('.user-message').filter({hasText:text});
   await visible.waitFor();
   await page.reload();
   await visible.waitFor();
   const id=turn.thread_id;
   const outsider=await browser.newContext({baseURL});
   await outsider.request.get('/api/session');
   const denied=await outsider.request.get('/api/threads/'+id+'/items?latest=true&compact=true',
    {headers:{'X-Transcript-Delta':'1'}});
   assert.ok([403,404].includes(denied.status()));
   await outsider.close();
   const openSidebar=async()=>{if(width<700)await page.getByLabel('打开会话列表').click()};
   await openSidebar();
   await page.locator('.new-thread').click();
   await page.locator('.welcome').waitFor();
   await openSidebar();
   const entry=page.locator('.thread-select').filter({hasText:text});
   await entry.waitFor();
   await context.setOffline(true);
   await entry.click();
   await page.getByRole('alert').filter({hasText:'无法打开'}).waitFor();
   assert.equal(await visible.count(),0);
   await context.setOffline(false);
   const start=Date.now();
   await entry.click();
   await visible.waitFor();
   const switchMs=Date.now()-start;
   assert.equal(await visible.count(),1);
   if(width===1280){
    await page.getByTitle('Workspace 与 Sandbox').click();
    const file=page.locator('.inspector input[type=file]').first();
    await file.setInputFiles({name:'roundtrip.txt',mimeType:'text/plain',buffer:Buffer.from('byte-exact')});
    const row=page.locator('.project-file-wrap').filter({hasText:'roundtrip.txt'}).first();
    const [download]=await Promise.all([page.waitForEvent('download'),row.getByTitle('下载').click()]);
    assert.equal(require('node:fs').readFileSync(await download.path(),'utf8'),'byte-exact');
    console.log('workspace upload and byte-exact download passed');
   }
   assert.deepEqual(errors,[]);
   console.log(JSON.stringify({width,switchMs,upload:true,reload:true,offlineRecovery:true,ownerIsolation:true}));
   await context.close();
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e.message.slice(0,250));process.exitCode=1});
