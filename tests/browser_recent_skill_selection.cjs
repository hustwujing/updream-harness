const {chromium}=require('playwright');
const {randomBytes}=require('node:crypto');
const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');
const token=()=>randomBytes(12).toString('hex');
const data=[];
async function exercise(browser,width,dist){
 const ctx=await browser.newContext({viewport:{width,height:850},baseURL:'http://127.0.0.1:'+(width===390?24769:24767)+'/'});
 const api=ctx.request,page=await ctx.newPage();
 const start=Date.now(),threads=[];
 const row={width,web:dist?'candidate_static_live_api':'deployed',stage:'setup',passed:false,cleanup:false};
 data.push(row);
 let reads=0,skill,removed=false;
 const get=async p=>{const res=await api.get('api/'+p);assert.ok(res.ok());return res.json()};
 const post=async(p,body)=>{const res=await api.post('api/'+p,{data:body});assert.ok(res.ok());return res.json()};
 const select=async(label,id)=>{
  const menu=page.getByLabel('打开会话列表');
  if(await menu.isVisible())await menu.click();
  await page.locator('.thread-list button').filter({hasText:label}).first().click();
  await page.waitForFunction(id=>new URL(location.href).searchParams.get('thread')===id&&document.querySelector('.composer textarea:enabled'),id);
 };
 page.setDefaultTimeout(10000);
 try{
  if(dist){
   const root=fs.realpathSync(dist);
   await page.route(/^http:\/\/127\.0\.0\.1:(24767|24769)\/(?:\?.*|assets\/.*)?$/,async route=>{
    const name=decodeURIComponent(new URL(route.request().url()).pathname);
    const file=fs.realpathSync(path.join(root,name==='/'?'index.html':name));
    assert(file.startsWith(root+path.sep));await route.fulfill({path:file});
   });
  }
  await get('session');
  await post('auth/register',{username:'vela.live.'+token().slice(0,12),password:token()});
  const harness=(await get('catalog/harnesses')).find(h=>h.id==='codex');
  for(const title of ['HT A','HT B']){
   const thread=await post('threads',{title,harness:'codex',model:harness.default_model,reasoning_level:'standard'});
   threads.push(thread.id);
  }
  skill=await post('user-skills',{slug:'test-selection',name:'QA choice',description:'Temporary QA note'});
  await post('user-skills/'+skill.id+'/publish',{});
  page.on('request',req=>{if(req.method()==='GET'&&new URL(req.url()).pathname==='/api/user-skills')reads++});
  row.stage='select';
  await page.goto('?thread='+threads[0]);
  await page.locator('.composer textarea:enabled').waitFor();
  const picker=page.getByLabel('选择个人 Skill');
  const box=page.locator('.composer-skill-entry input[type=checkbox]');
  await picker.click();await box.check();await picker.click();
  row.startup=reads;
  row.stage='switch';
  await select('HT B',threads[1]);await picker.click();
  assert.equal(await box.isChecked(),false);await picker.click();
  await select('HT A',threads[0]);await picker.click();
  assert.equal(await box.isChecked(),true);
  row.switchReads=reads-row.startup;
  assert.equal(row.switchReads,0);
  row.stage='remove';
  page.once('dialog',d=>d.accept());
  const before=reads;
  await page.getByLabel('删除 QA choice').click();
  await picker.waitFor({state:'detached'});removed=true;
  await select('HT B',threads[1]);assert.equal(await picker.count(),0);
  await select('HT A',threads[0]);assert.equal(await picker.count(),0);
  row.deleteReads=reads-before;
  assert.equal((await get('user-skills')).items.filter(v=>v.id===skill.id).length,0);
  row.selectionRetained=true;
  if(dist){assert.equal(row.startup,1);assert.equal(row.deleteReads,1)}
  row.passed=true;row.stage='complete';
 }catch(e){row.error=e.name;row.line=e.stack?.match(/browser_recent_skill_selection.cjs:(\d+)/)?.[1]}
 finally{
  if(skill&&!removed)await api.delete('api/user-skills/'+skill.id);
  let cleaned=0;
  for(const tid of threads){
   const deleted=await api.delete('api/threads/'+tid);
   if(deleted.status()===204){cleaned++;continue}
   if(!deleted.ok())continue;
   let op=await deleted.json();
   for(let i=0;i<80&&op.state==='pending';i++){
    await new Promise(ok=>setTimeout(ok,250));
    op=await get('lifecycle/'+op.operation_id);
   }
   if(op.state==='completed')cleaned++;
  }
  row.cleanup=cleaned===threads.length;
  await ctx.close();row.seconds=(Date.now()-start)/1000;console.log(JSON.stringify(row));
  fs.writeFileSync(process.argv[2],JSON.stringify(data,null,2));
 }
}
(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try{
  for(const dist of [null,process.argv[3]])for(const width of [1280,390]){
   await exercise(browser,width,dist);
   if(!data.at(-1).passed||!data.at(-1).cleanup){process.exitCode=1;return}
  }
 }finally{await browser.close()}
})().catch(e=>{console.log(e.name);process.exitCode=2});
