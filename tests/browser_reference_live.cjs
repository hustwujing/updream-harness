const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const readline=require('node:readline');
const lines=readline.createInterface({input:process.stdin})[Symbol.asyncIterator]();
let stage='startup',observed={};
async function sync(data){
  console.log(JSON.stringify(data));
  assert.equal((await lines.next()).value,'ok');
}
(async()=>{
  const browser=await chromium.launch({args:['--no-sandbox']});
  try {
    const url=process.env.TEST_BASE_URL;
    for(const width of [1280,390]){
      stage='session';
      const page=await browser.newPage({viewport:{width,height:844}});
      page.setDefaultTimeout(8000);
      const errors=[],calls=[]; observed={width,errors,calls,unexpectedSends:0,uploads:[]};
      page.on('request',req=>{
        if(req.method()==='POST' && /\/(turns|inputs)$/.test(new URL(req.url()).pathname))observed.unexpectedSends++;
      });
      page.on('pageerror',e=>errors.push(e.name));
      page.on('response',r=>{
        if(r.url().includes('/uploads'))observed.uploads.push(r.status());
        if(r.url().includes('/references/'))calls.push(r.status());
      });
      const session=await page.request.get(url+'api/session');
      assert.equal((await session.json()).reference_catalog,undefined);
      const created=await page.request.post(url+'api/threads',{data:{
        title:'RB',harness:'codex',model:'gpt-5.6',reasoning_level:'standard'}});
      assert.ok(created.ok());
      const {id}=await created.json();
      await page.goto(url+'?thread='+id);
      const button=name=>page.getByRole('button',{name,exact:true});
      const draft=page.locator('.composer textarea');
      await draft.waitFor();
      assert.equal(await button('素材库').count(),0);
      await sync({action:'enable',id,width});
      stage='open';
      await page.reload();
      await button('素材库').waitFor();
      stage='attachment';
      observed.initiallyDisabled=await draft.isDisabled();
      await page.locator('.composer textarea:enabled').waitFor();
      await page.locator('.composer input[type=file]:enabled').setInputFiles(require('node:path').join(__dirname,'real_cases/assets/clip_a.mp4'));
      stage='upload';
      await page.locator('.attachments > span').first().waitFor({state:'attached'});
      try{await page.locator('.attachments .succeeded').waitFor({state:'attached',timeout:15000});}
      catch(e){observed.failed=await page.locator('.attachments .failed').count();throw e;}
      stage='visible_attachment';
      observed.attachmentVisible=await page.locator('.attachments .succeeded').isVisible();
      assert.ok(observed.attachmentVisible);
      const editor=await draft.elementHandle();
      await draft.fill('未发出的短片草稿');
      observed.sameEditorAtOpen=await editor.evaluate(el=>el.isConnected);
      observed.beforeOpen=(await draft.inputValue()).length;
      observed.readyAtFill=await button('素材库').isVisible();
      await button('素材库').click();
      observed.afterOpen=(await draft.inputValue()).length;
      observed.switched=!(await editor.evaluate(el=>el.isConnected));
      stage='paging';
      await button('下一页').click();
      await button('查看详情').first().waitFor();
      stage='search';
      await page.getByLabel('素材分类').selectOption('character');
      await page.getByLabel('搜索素材').fill(process.env.TEST_REFERENCE_NAME);
      if(width===1280)await button('搜索').click();
      else await page.getByLabel('搜索素材').press('Enter');
      await page.locator('.reference-catalog b').filter({hasText:process.env.TEST_REFERENCE_NAME}).first().waitFor();
      await button('查看详情').first().click();
      stage='preview';
      observed.afterSearch=(await draft.inputValue()).length;
      await button('预览图片').first().click();
      await page.waitForFunction(()=>document.querySelector('.reference-catalog img')?.naturalWidth>0);
      const fits=await page.locator('.reference-catalog').evaluate(el=>el.scrollWidth<=el.clientWidth+1);
      assert.ok(fits);
      await sync({action:'disable',width});
      stage='close';
      await button('返回目录').click();
      await page.locator('.reference-catalog').waitFor({state:'detached'});
      await button('素材库').waitFor({state:'detached'});
      stage='draft';
      observed.afterClose=(await draft.inputValue()).length;
      assert.equal(observed.unexpectedSends,0);
      assert.equal(await page.locator('.attachments .succeeded').count(),1);
      assert.equal(await draft.inputValue(),'未发出的短片草稿');
      stage='errors';
      assert.equal(errors.length,0);
      stage='statuses';
      assert.equal(calls.at(-1),404);
      assert.ok(calls.slice(0,-1).every(status=>status===200));
      await sync({action:'done',width,calls,errors:errors.length,fits,unexpectedSends:observed.unexpectedSends,
        uploads:observed.uploads,initiallyDisabled:observed.initiallyDisabled,attachmentVisible:observed.attachmentVisible,afterSearch:observed.afterSearch,afterClose:observed.afterClose});
      await page.close();
    }
  } finally {await browser.close();}
})().catch(e=>{console.log(JSON.stringify({action:'failed',stage,reason:e.name,observed}));process.exitCode=1;});
