// Disposable API only. Upload via the composer and read the immutable message after reload.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const entry='http://127.0.0.1:'+Number(process.argv[2])+'/';

async function journey(browser,width){
 const context=await browser.newContext({baseURL:entry,viewport:{width,height:920},isMobile:width<700,hasTouch:width<700});
 assert.ok(process.env.APPROVAL_FIXTURE_ID);
 assert.equal((await (await context.request.get('approval-test-instance')).json()).id,process.env.APPROVAL_FIXTURE_ID);
 const page=await context.newPage(),errors=[];
 page.on('pageerror',e=>errors.push(e.name));
 page.setDefaultTimeout(10000);
 try{
  const file=(name,mimeType,data)=>({name,mimeType,buffer:Buffer.from(data)});
  const photo=(name,color)=>file(name,'image/svg+xml',
   `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240"><rect width="320" height="240" fill="${color}"/><circle cx="160" cy="120" r="50" fill="#fff"/></svg>`);
  await page.setContent('<h1>Vela</h1><p>File preview</p>');
  const pdf=await page.pdf();
  await page.goto('/');
  const files=[photo('样张.svg','#09938e'),photo('样张.svg','#165884'),
   photo('超长名称示例'.repeat(7)+'.svg','#7d67ad'),file('计划.pdf','application/pdf',pdf),
   file('备注.txt','text/plain','初稿内容'),file('原始数据.zip','application/zip','archive'),
   file('index.html','text/html','<script>throw new Error()</script>'),
   file('sample.skill.zip','application/zip','package'),file('录音.wav','audio/wav','audio')];
  await page.locator('.composer textarea').fill('整理这批参考文件');
  await page.locator('.composer-shell input[type=file]').setInputFiles(files);
  await page.waitForFunction(n=>document.querySelectorAll('.attachments .succeeded').length===n,files.length);
  const sent=page.waitForResponse(res=>res.request().method()==='POST'&&res.url().endsWith('/turns'));
  await page.locator('button.send:not(.stop)').click();
  const receipt=await sent;
  assert.ok(receipt.ok(),'turn '+receipt.status());
  const turn=await receipt.json();
  const group=page.locator('.sent-files').first();
  const check=async()=>{
   await group.getByLabel('预览 样张 (2).svg',{exact:true}).waitFor();
   await page.waitForFunction(()=>Array.from(document.querySelectorAll('.sent-files img')).every(i=>i.naturalWidth>0));
   await group.locator('canvas').first().waitFor();
   assert.equal(await group.locator('.artifact-media').count(),4);
   assert.equal(await group.locator('.skill-artifact,.artifact-site-media').count(),0);
   const boxes=await group.locator('.artifact-media').evaluateAll(els=>els.map(el=>el.getBoundingClientRect().toJSON()));
   assert.equal(boxes.filter(b=>b.top===boxes[0].top).length,width<700?2:4);
   assert.ok(boxes.every(b=>b.left>=0&&b.right<=width+1&&Math.abs(b.width-boxes[0].width)<1));
   assert.ok(await group.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  };
  await check();
  await page.reload();
  await check();
  await group.getByLabel('预览 样张 (2).svg',{exact:true}).click();
  await page.locator('.media-preview img').waitFor();
  await page.getByLabel('关闭预览').click();
  await group.getByLabel('预览 备注.txt').click();
  await page.locator('.media-preview pre').filter({hasText:'初稿内容'}).waitFor();
  await page.getByLabel('关闭预览').click();
  await group.getByLabel('预览 index.html').click();
  await page.locator('.media-preview pre').filter({hasText:'<script>'}).waitFor();
  assert.equal(await page.locator('.media-preview iframe').count(),0);
  await page.getByLabel('关闭预览').click();
  await group.getByRole('button',{name:'查看其余 1 个附件'}).click();
  await group.getByLabel('预览 录音.wav').waitFor();
  const link=await group.getByLabel('下载 原始数据.zip').getAttribute('href');
  assert.equal(await (await context.request.get(link)).text(),'archive');
  const upload=await context.request.post('/api/uploads?name='+encodeURIComponent('备注.txt')+'&mime=text/plain',{data:Buffer.from('第二条')});
  const append=await context.request.post('/api/turns/'+turn.id+'/inputs',{data:{
   message:'继续补充',attachments:[await upload.json()],idempotency_key:'next-chat-upload'}});
  assert.ok(append.ok(),'append '+append.status());
  await page.reload();
  const newer=page.locator('.sent-files').nth(1);
  await newer.getByLabel('预览 备注.txt').click();
  await page.locator('.media-preview pre').filter({hasText:'第二条'}).waitFor();
  await page.getByLabel('关闭预览').click();
  if(process.env.TEST_EVIDENCE_ROOT){
   fs.mkdirSync(process.env.TEST_EVIDENCE_ROOT,{recursive:true});
   await page.screenshot({path:path.join(process.env.TEST_EVIDENCE_ROOT,'sent-'+width+'.png')});
  }
  assert.deepEqual(errors,[]);
  console.log('sent files',width,'send, reload, grid, preview, download, append passed');
 }finally{await context.close()}
}

(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{for(const width of [1440,390,320])await journey(browser,width)}
 finally{await browser.close()}
})().catch(error=>{console.error(error);process.exit(1)});
