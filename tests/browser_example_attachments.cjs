const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const examples=require('../web/src/van-gogh-examples.json');
const assets=require('../web/src/example-assets/files.json');

async function check(browser,width){
 const p=await browser.newPage({viewport:{width,height:850}});
 p.setDefaultTimeout(6500);
 const errors=[],sent=[],uploads=[];
 p.on('pageerror',e=>errors.push(e.name));
 await p.route('**/api/**',async route=>{
  const req=route.request(),url=new URL(req.url()),path=url.pathname;
  const json=value=>route.fulfill({status:200,json:value});
  if(path.endsWith('/session'))return json({ready:true,authenticated:false,reference_catalog:true});
  if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-6',
    models:[{id:'gpt-6',label:'GPT 6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/uploads/prepare'))return json({reusable:true});
  if(path.endsWith('/uploads/complete')){
   const {name,size,digest,mime}=Object.fromEntries(url.searchParams);
   uploads.push({name,size:+size,digest});
   return json({name,size:+size,sha256:digest,object_ref:'sha256:'+digest,mime});
  }
  if(req.method()==='POST')sent.push(path);
  return json([]);
 });
 await p.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:24767/');
 const field=p.locator('.composer textarea'),dialog=p.locator('.vg-gallery');
 await field.fill('原始草稿');
 const attach=name=>p.locator('.composer input[type=file]').first().setInputFiles({name,mimeType:'text/plain',buffer:Buffer.from('manual')});
 await attach('mine.txt');
 await p.locator('.attachments .succeeded').first().waitFor();
 async function select(row){
  await p.locator('.van-gogh-examples .hint-title button').click();
  await dialog.locator('select').selectOption({label:row.group});
  await dialog.getByRole('button',{name:row.title,exact:true}).click();
 }
 for(const row of examples){
  const start=uploads.length;
  await select(row);
  await dialog.locator('.vg-apply').click();
  await dialog.waitFor({state:'hidden'});
  await p.waitForFunction(n=>document.querySelectorAll('.attachments .succeeded').length===n,1+row.files.length);
  assert.equal(await field.inputValue(),row.prompt);
  assert.deepEqual(uploads.slice(start).map(x=>x.name).sort(),[...row.files].sort());
  for(const x of uploads.slice(start)){
   assert.equal(x.digest,assets[x.name].sha256);
   assert.equal(x.size,assets[x.name].size);
  }
  assert.equal(await p.locator('.attachments>span').count(),1+row.files.length);
 }
 await p.locator('.vela-undo').click();
 assert.equal(await field.inputValue(),'原始草稿');
 assert.equal(await p.locator('.attachments>span').count(),1);
 assert.match(await p.locator('.attachments').innerText(),/mine.txt/);
 const pair=examples.find(row=>row.id==='13');
 const before=uploads.length;
 let started,release;
 const fetching=new Promise(resolve=>{started=resolve});
 const pending=new Promise(resolve=>{release=resolve});
 const pattern='**/assets/left-*.png';
 await p.route(pattern,async route=>{
  if(route.request().resourceType()!=='fetch')return route.continue();
  started();
  await pending;
  await route.continue().catch(()=>{});
 });
 await select(pair);
 await dialog.locator('.vg-apply').click();
 await fetching;
 await dialog.getByRole('button',{name:'关闭梵高专区'}).click();
 release();
 await p.unroute(pattern);
 await p.route(pattern,route=>route.request().resourceType()==='fetch'?
  route.fulfill({status:503,body:'private diagnostic'}):route.continue());
 await select(pair);
 await dialog.locator('.vg-apply').click();
 await dialog.locator('[role=alert]').filter({hasText:'未能加载'}).waitFor();
 assert.doesNotMatch(await dialog.innerText(),/private diagnostic/);
 await dialog.getByRole('button',{name:'关闭梵高专区'}).click();
 await p.unroute(pattern);
 assert.equal(uploads.length,before);
 assert.equal(await field.inputValue(),'原始草稿');
 await attach('left.png');
 await p.locator('.attachments .succeeded').nth(1).waitFor();
 await select(examples.find(r=>r.id==='13'));
 await dialog.locator('.vg-apply').click();
 await dialog.locator('[role=alert]').filter({hasText:'同名附件'}).waitFor();
 assert.equal(await field.inputValue(),'原始草稿');
 assert.equal(await p.locator('.attachments>span').count(),2);
 assert.deepEqual(sent,[]);assert.deepEqual(errors,[]);
 console.log(width,examples.length,'examples, attachment digests, restore, filename conflict and no send passed');
 await p.close();
}
(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try{await Promise.all([1280,390].map(w=>check(browser,w)))}finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
