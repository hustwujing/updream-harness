// Run against an isolated API with real HTTP and an empty browser profile.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{
  for(const width of [390,1280]){
   const page=await browser.newPage({viewport:{width,height:844},isMobile:width<700,hasTouch:width<700});
   page.setDefaultTimeout(8000);
   const requests=[];
   page.on('request',req=>{
    const path=new URL(req.url()).pathname;
    if(path.includes('/uploads'))requests.push([path,req.postDataBuffer()?.length||0]);
   });
   await page.goto(process.env.TEST_BASE_URL);
   await page.locator('.composer textarea').waitFor();
   const attach=async(name,buffer)=>{
    const picker=page.waitForEvent('filechooser');
    await page.locator('.attach-button').click();
    if(width<700)await page.locator('.batch-dialog label').filter({hasText:'文件多选'}).click();
    await (await picker).setFiles({name,mimeType:'application/octet-stream',buffer});
   };
   for(const size of [37,1048577]){
    const data=require('node:crypto').randomBytes(size);
    await attach('original-'+size+'.bin',data);
    await page.locator('.attachments i').filter({hasText:'original-'+size}).getByText(/已上传/).waitFor();
    requests.length=0;
    await attach('renamed-'+size+'.bin',data);
    await page.locator('.attachments i').filter({hasText:'renamed-'+size}).getByText(/已秒传/).waitFor();
    assert.deepEqual(requests,[['/api/uploads/prepare',0],['/api/uploads/complete',0]]);
    console.log({width,size,repeatedBodyBytes:0});
   }
   await page.close();
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
