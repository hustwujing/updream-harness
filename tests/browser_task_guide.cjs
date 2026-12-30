const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  const base=process.env.TEST_BASE_URL;
  for(const width of [1440,390,320]){
   const context=await browser.newContext({viewport:{width,height:820}});
   await context.addInitScript(()=>{window.__TASK_CLIENT_MODE__=true});
   await context.route('**/api/**',route=>route.fulfill({json:route.request().url().endsWith('/tasks')?{items:[],has_more:false}:route.request().url().endsWith('/session')?{ready:true}:[]}));
   const page=await context.newPage();
   const errors=[];context.on('weberror',error=>errors.push(error.error().name));
   await page.goto(base);
   const link=page.getByRole('link',{name:'接入文档'});
   await link.waitFor({timeout:5000});
   assert.ok(await page.locator('.task-header').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
   const [docs]=await Promise.all([context.waitForEvent('page'),link.click()]);
   await docs.getByRole('heading',{name:'第三方接入文档'}).waitFor({timeout:5000});
   await docs.getByRole('navigation').getByText('请求签名').click();
   assert.equal(new URL(docs.url()).hash,'#auth');
   assert.ok(await docs.locator('#auth').innerText().then(text=>text.includes('UPDREAM-TASK-V1')));
   assert.equal(await docs.locator('section').count(),8);
   assert.ok(await docs.locator('.task-guide').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
   const [file]=await Promise.all([docs.waitForEvent('download'),docs.getByRole('link',{name:'下载 Python 示例'}).click()]);
   assert.equal(file.suggestedFilename(),'vela_tasks.py');
   assert.equal(fs.readFileSync(await file.path(),'utf8'),fs.readFileSync(path.join(__dirname,'../web/src/vela_tasks.py'),'utf8'));
   assert.deepEqual(errors,[]);
   await context.close();
   console.log(width,'passed');
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
