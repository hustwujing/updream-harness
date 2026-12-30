// Run against the loopback fixture with model scheduling disabled.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');

async function journey(browser,width){
 const baseURL='http://127.0.0.1:'+Number(process.argv[2])+'/';
 const context=await browser.newContext({baseURL,viewport:{width,height:850},isMobile:width<700,hasTouch:width<700});
 try{
  assert.ok(process.env.APPROVAL_FIXTURE_ID);
  assert.equal((await (await context.request.get('approval-test-instance')).json()).id,process.env.APPROVAL_FIXTURE_ID);
  const page=await context.newPage(),errors=[];
  page.setDefaultTimeout(9000);
  page.on('pageerror',err=>errors.push(err.name));
  const sends=[];
  page.on('request',request=>{
   if(request.method()==='POST'&&/\/(inputs|turns)$/.test(request.url()))sends.push(request);
  });
  await page.goto('/');
  const text=page.locator('.composer textarea'),mode=page.getByLabel('发送方式',{exact:true});
  await text.fill('先写第一份说明');
  assert.equal(await mode.count(),0);
  const submitted=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/turns'));
  await page.getByRole('button',{name:'发送',exact:true}).click();
  const first=await (await submitted).json();
  await mode.waitFor();
  assert.equal(await mode.inputValue(),'append');
  await text.fill('写完再总结');
  await page.locator('.composer-shell input[type=file]').setInputFiles({
   name:'提纲.txt',mimeType:'text/plain',buffer:Buffer.from('outline')});
  await page.locator('.attachments .succeeded').waitFor();
  await mode.selectOption({label:'等待当前回复完成后发送'});
  const button=page.getByRole('button',{name:'发送到下一轮',exact:true});
  await button.waitFor();
  assert.ok(await page.locator('.composer-bar').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  const queued=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/turns'));
  if(width<700)await button.tap();else await text.press('Enter');
  const response=await queued;
  assert.ok(response.ok());
  const next=await response.json();
  assert.equal(next.state,'QUEUED');
  assert.notEqual(first.id,next.id);
  assert.equal(first.thread_id,next.thread_id);
  assert.equal(sends.length,2);
  const body=sends[1].postDataJSON();
  assert.equal(body.message,'写完再总结');
  assert.equal(body.delivery_mode,'queue');
  assert.equal(body.attachments[0].name,'提纲.txt');
  const waiting=page.getByText('已排队，等待前一轮完成',{exact:true});
  await waiting.waitFor();
  assert.equal(await mode.inputValue(),'append');
  await page.reload();
  await waiting.waitFor();
  await page.getByLabel('预览 提纲.txt').waitFor();
  assert.doesNotMatch(await page.locator('.topbar').innerText(),/等待前一轮完成/);
  await text.fill('这条可以立即处理');
  await mode.selectOption('queue');
  if(process.env.TEST_EVIDENCE_ROOT){
   fs.mkdirSync(process.env.TEST_EVIDENCE_ROOT,{recursive:true});
   await page.screenshot({path:path.join(process.env.TEST_EVIDENCE_ROOT,'wait-'+width+'.png')});
  }
  await mode.selectOption('append');
  const appended=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/inputs'));
  await page.getByRole('button',{name:'追加消息',exact:true}).click();
  assert.ok((await appended).ok());
  assert.equal(sends.length,3);
  assert.ok(sends[2].url().endsWith('/turns/'+first.id+'/inputs'));
  assert.deepEqual(errors,[]);
  console.log('wait for next turn',width,'queue, attachment, reload, immediate append passed');
 }finally{await context.close()}
}

(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{for(const width of [1440,390,320])await journey(browser,width)}
 finally{await browser.close()}
})().catch(error=>{console.error(error);process.exit(1)});
