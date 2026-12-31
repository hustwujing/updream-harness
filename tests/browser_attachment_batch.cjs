const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const JSZip=require('jszip');
const crypto=require('node:crypto');

async function check(browser,mode){
 const mobile=mode!=='desktop';
 const page=await browser.newPage({viewport:{width:mobile?390:1440,height:840},
  isMobile:mobile,hasTouch:mobile,...(mode==='wechat'?{userAgent:'Android Mobile MicroMessenger/8.0'}:{})});
 page.setDefaultTimeout(6000);
 const errors=[],uploads=[],sent=[];
 page.on('pageerror',error=>errors.push(error.name));
 let inFlight=0,peak=0;
 const base=process.env.TEST_BASE_URL||'http://127.0.0.1:24767/';
 const thread={id:'a'.repeat(32),title:'附件测试',harness:'codex',model:'gpt-6',reasoning_level:'standard',updated_at:new Date().toISOString()};
 await page.route('**/api/**',async route=>{
  const req=route.request(),url=new URL(req.url()),path=url.pathname;
  const json=body=>route.fulfill({json:body});
  if(path.endsWith('/session'))return json({ready:true,attachment_limits:{count:18,bytes:10485760,parallel:2}});
  if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',default_model:'gpt-6',models:[
   {id:'gpt-6',label:'GPT 6',reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/uploads')){
   const name=url.searchParams.get('name'),mime=url.searchParams.get('mime'),data=req.postDataBuffer();
   uploads.push(name);peak=Math.max(peak,++inFlight);
   await new Promise(r=>setTimeout(r,65));inFlight--;
   const sha256=crypto.createHash('sha256').update(data).digest('hex');
   return json({name,mime,size:data.length,object_ref:'sha256:'+sha256,sha256});
  }
  if(path.endsWith('/threads')&&req.method()==='POST')return json(thread);
  if(path.endsWith('/turns')&&req.method()==='POST'){
   sent.push(req.postDataJSON().attachments);return json({id:'b'.repeat(32),thread_id:thread.id,state:'COMPLETED'});
  }
  return json([]);
 });
 const types=[['txt','text/plain'],['png','image/png'],['mp4','video/mp4'],['wav','audio/wav'],['pdf','application/pdf'],['csv','text/csv']];
 const files=Array.from({length:18},(_,i)=>({name:'素材-'+(i+1)+'.'+types[i%6][0],mimeType:types[i%6][1],buffer:Buffer.from('batch'+i)}));
 const open=()=>page.locator('.attach-button').click();
 const choose=async(label,selected)=>{
  const pick=page.waitForEvent('filechooser');
  if(label)await page.locator('.batch-dialog label').filter({hasText:label}).click();
  else await open();
  const selector=await pick;
  assert.equal(selector.isMultiple(),label!=='从 ZIP');
  await selector.setFiles(selected);
 };
 await page.goto(base);
 await page.locator('.composer textarea').waitFor();
 const draft=page.locator('.composer textarea');
 await draft.fill('保留草稿');
 await page.locator('.batch-picker input').setInputFiles([
  {name:'large.jpg',mimeType:'image/jpeg',buffer:Buffer.alloc(11*1024*1024)}]);
 const warning=page.getByRole('dialog',{name:'本批附件未添加'});
 await warning.waitFor();
 assert.match(await warning.innerText(),/11 MB，超过上限 10 MB/);
 await page.keyboard.press('Escape');
 await page.locator('.batch-rejected').waitFor();
 assert.equal(await draft.inputValue(),'保留草稿');
 assert.equal(await page.locator('.composer button.send').isDisabled(),true);
 await draft.press('Enter');
 assert.equal(await draft.inputValue(),'保留草稿');
 assert.equal(uploads.length,0);
 assert.equal(sent.length,0);
 if(mobile){
  await open();
  if(mode==='wechat'){
   await choose('文件多选',[files[0]]);
   await open();await choose('相册多选',[files[1]]);
   await open();
   const zip=new JSZip();
   for(const f of files.slice(2))zip.file(f.name,f.buffer);
   await choose('从 ZIP',[{name:'素材.zip',mimeType:'application/zip',buffer:await zip.generateAsync({type:'nodebuffer',compression:'DEFLATE'})}]);
   await page.locator('.batch-confirm').waitFor();
   assert.equal(uploads.length,2);
   await page.locator('.batch-confirm').click();
  }else await choose('文件多选',files);
 }else await choose(null,files);
 await page.waitForFunction(()=>document.querySelectorAll('.attachments small').length===18);
 assert.equal(await page.locator('.attach-button').isDisabled(),true);
 await page.waitForFunction(()=>Array.from(document.querySelectorAll('.attachments small')).every(e=>e.textContent.startsWith('已上传')));
 assert.equal(await page.locator('.batch-rejected').count(),0);
 assert.equal(uploads.length,18);assert.equal(peak,2);
 const input=page.locator('.composer textarea');
 await input.fill('请检查附件');
 const send=page.locator('.composer button.send');
 const rect=await send.boundingBox();
 assert.ok(rect&&rect.y+rect.height<=840);
 if(process.env.TEST_EVIDENCE_ROOT)await page.screenshot({path:process.env.TEST_EVIDENCE_ROOT+'/'+mode+'-batch.png'});
 await send.click();
 for(let n=0;n<60&&!sent.length;n++)await page.waitForTimeout(50);
 assert.equal(sent.length,1);
 assert.deepEqual(sent[0].map(f=>f.name),files.map(f=>f.name));
 assert.deepEqual(sent[0].map(f=>f.mime),files.map(f=>f.mimeType));
 assert.deepEqual(errors,[]);
 console.log(mode,'18 attachments in order, 6 formats, peak',peak);
 await page.close();
}

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{for(const mode of ['desktop','mobile','wechat'])await check(browser,mode)}
 finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
