const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const cases=require('../web/src/van-gogh-examples.json');
const base=process.env.TEST_BASE_URL||'http://127.0.0.1:24989/';
const evidence=process.env.VELA_EVIDENCE;
const shot=(page,name)=>evidence&&page.screenshot({path:evidence+'/'+name+'.png'});
const fits=locator=>locator.evaluate(node=>node.scrollWidth<=node.clientWidth+1);

async function run(browser,enabled,task=false){
 const page=await browser.newPage({viewport:{width:1440,height:900},reducedMotion:'reduce'});
 const errors=[],writes=[],loads=[];
 page.setDefaultTimeout(6000);
 page.on('pageerror',err=>errors.push(err.name));
 await page.route('**/vela/**',async route=>{
  const request=route.request(),path=new URL(request.url()).pathname;
  if(request.method()!=='GET')writes.push(path);
  const json=value=>route.fulfill({json:value});
  if(path.endsWith('/api/session'))return json({ready:true,authenticated:false,reference_catalog:enabled});
  if(path.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-6',
   models:[{id:'gpt-6',label:'GPT-6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/task-client/api/tasks'))return json({items:[]});
  if(path.includes('/api/'))return json([]);
  const asset=path.replace(/^\/vela\/(task-client\/)?/,'');
  if(/(VanGoghExamples|example-media|\.(jpg|mp3|mp4)$)/.test(asset))loads.push(asset);
  const response=await route.fetch({url:base+asset});
  if(path.endsWith('/task-client/'))return route.fulfill({response,body:(await response.text())
   .replace('<head>','<head><script>window.__TASK_CLIENT_MODE__=true</script>')});
  return route.fulfill({response});
 });
 await page.goto(base+'vela/'+(task?'task-client/':''));
 await page.locator('#samples').waitFor();
 const section=page.locator('.van-gogh-examples');
 if(!enabled||task){
  assert.equal(await section.count(),0);
  assert.deepEqual(loads,[]);
 }else{
  const modal=page.getByRole('dialog',{name:'梵高专区'});
  const dropdown=modal.getByRole('combobox',{name:'创作方向'});
  const open=title=>section.getByRole('button',{name:title}).click();
  const close=()=>modal.getByRole('button',{name:'关闭梵高专区'}).click();
  await section.waitFor();
  await page.evaluate(()=>document.fonts.ready);
  await page.waitForFunction(()=>Array.from(document.querySelectorAll('.vg-cover img')).every(im=>im.naturalWidth>0));
  assert.equal(await section.locator('.vg-cards button').count(),3);
  assert.equal(loads.filter(path=>/\.(mp3|mp4)$/.test(path)).length,0);
  const input=page.locator('.composer textarea');
  await input.fill('原有草稿');
  await open('全部 42 个示例');
  const groups=[...new Set(cases.map(c=>c.group))];
  assert.equal(await dropdown.locator('option').count(),7);
  assert.equal(cases.length,42);
  for(const group of groups){
   await dropdown.selectOption({label:group});
   const rows=cases.filter(c=>c.group===group);
   assert.equal(rows.length,6);
   for(const row of rows){
    await modal.locator('.vg-list').getByRole('button',{name:row.title,exact:true}).click();
    assert.equal(await modal.locator('h2').innerText(),row.title);
    assert.equal(await modal.locator('p').innerText(),row.prompt);
    assert.equal(await modal.locator('.vg-tabs button').count(),row.files.length+Number(!!row.demo));
   }
  }
  await close();
  assert.equal(await input.inputValue(),'原有草稿');
  await input.fill('');
  for(const width of [1440,1024,390,320]){
   await page.setViewportSize({width,height:width>700?880:780});
   await page.evaluate(()=>document.querySelector('main').scrollTop=0);
   assert.ok(await fits(page.locator('main')));
   assert.ok(await fits(section));
   await shot(page,'home-'+width);
   await open('双人模板换角');
   await modal.getByRole('button',{name:'right.png'}).click();
   await modal.getByRole('img',{name:'right.png'}).evaluate(im=>im.decode());
   assert.ok(await fits(modal)&&await fits(modal.locator('.vg-body')));
   await shot(page,'gallery-'+width);
   await close();
   await open('搜图做科普短片');
   await modal.getByText('NASA/JPL · PIA00123').waitFor();
   await modal.getByRole('button',{name:'效果参考'}).click();
   assert.equal(await modal.locator('video').count(),1);
   await dropdown.selectOption({label:'声音字幕与剪辑'});
   await modal.getByRole('button',{name:'两句对白合片'}).click();
   await modal.getByRole('button',{name:'answer.mp3'}).click();
   assert.equal(await modal.locator('audio').count(),1);
   assert.ok(await fits(modal)&&await fits(modal.locator('.vg-body')));
   await page.keyboard.press('Escape');
   await modal.waitFor({state:'hidden'});
  }
 }
 assert.deepEqual(errors,[]);
 assert.deepEqual(writes,[]);
 await page.close();
 console.log({enabled,task,passed:true});
}

(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try{await run(browser,true);await run(browser,false);await run(browser,true,true)}
 finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
