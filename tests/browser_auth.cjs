const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{let browser;try{
 browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1280,height:800}});const errors=[];page.on('pageerror',error=>errors.push(error.message));
 let authenticated=false,ingress='wj',user={id:'user-1',username:'wj.user',disabled:false,avatar_version:0};
 const priorities=new Map();let registrations=0;
 await page.route('**/api/**',async route=>{const path=new URL(route.request().url()).pathname,json=(value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
  if(path.endsWith('/api/session'))return json({ready:true,ingress,authentication_required:ingress==='wj'&&!authenticated,authenticated,user:authenticated?user:null});
  if(path.endsWith('/api/auth/login')){const body=route.request().postDataJSON();if(body.username!=='wj.user'||body.password!=='initial account password')return json({detail:'invalid_credentials'},401);authenticated=true;return json({authenticated:true,user})}
  if(path.endsWith('/api/auth/register')){registrations++;if(registrations===1)return json({detail:'pending_media_batches_prevent_lifecycle'},409);if(ingress==='wj')return json({detail:'registration_not_available'},403);const body=route.request().postDataJSON();authenticated=true;user={id:'user-2',username:body.username,disabled:false,avatar_version:0};return json({authenticated:true,user})}
  if(path.endsWith('/api/auth/turn-priority')){
   if(!authenticated)return json({detail:'authentication_required'},401);
   if(route.request().method()==='PUT')priorities.set(user.id,route.request().postDataJSON().priority);
   return json({priority:priorities.get(user.id)||1,max_priority:3});
  }
  if(path.endsWith('/api/auth/profile')){const body=route.request().postDataJSON();if(ingress==='wj'&&body.username)return json({detail:'account_action_not_available'},403);user={...user,username:body.username||user.username};return json({authenticated:true,user})}
  if(path.endsWith('/api/auth/avatar')){if(route.request().method()==='GET')return route.fulfill({status:200,contentType:'image/png',body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')});if(ingress==='wj')return json({detail:'account_action_not_available'},403);user={...user,avatar_version:(user.avatar_version||0)+1};return json({authenticated:true,user})}
  if(path.endsWith('/api/auth/logout')){authenticated=false;return json({authenticated:false})}
  if(path.endsWith('/api/user-skills'))return json({items:[]});
  if(path.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/api/threads'))return json([]);
  return json([]);
 });
 await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:24767/');await page.getByRole('heading',{name:'登录 Vela'}).waitFor();
 assert.equal(await page.locator('.new-thread').count(),0);assert.equal(await page.getByRole('button',{name:'注册',exact:true}).count(),0);await page.screenshot({path:'/data/wujing02/sandbox-harness-platform-parallel-ali/.data/auth-login.png',fullPage:true});
 await page.getByLabel('账号').fill('wj.user');await page.getByLabel('密码').fill('wrong');await page.getByRole('button',{name:'登录'}).click();await page.getByText('账号或密码不正确。',{exact:true}).waitFor();
 await page.getByLabel('密码').fill('initial account password');await page.getByRole('button',{name:'登录'}).click();await page.waitForSelector('.new-thread');
 assert.equal(await page.locator('.topbar>div:nth-child(2)>span').evaluate(node=>getComputedStyle(node,'::after').content),'" · 公网访问"');
 await page.getByTitle('wj.user').click();await page.waitForSelector('.account-settings');const forms=page.locator('.account-settings form');assert.equal(await forms.getByLabel('用户名').count(),0);assert.equal(await page.getByLabel('当前头像').isDisabled(),true);
	 await forms.nth(0).getByLabel('当前密码').fill('initial account password');await forms.nth(0).getByLabel('新密码',{exact:true}).fill('replacement account password');await forms.nth(0).getByLabel('确认新密码').fill('replacement account password');await forms.nth(0).getByRole('button',{name:'保存更改'}).click();await page.getByText('账号资料已更新',{exact:true}).waitFor();
 await page.getByRole('button',{name:/任务调度/}).click();
 const priority=page.getByLabel('调度优先级');
 await priority.locator('option[value="3"]').waitFor({state:'attached'});
 assert.equal(await priority.inputValue(),'1');
 await priority.selectOption('3');
 await page.getByRole('button',{name:'保存优先级'}).click();
 await page.getByText('调度优先级已保存',{exact:true}).waitFor();
 await page.getByLabel('关闭账号设置').click();
 await page.getByTitle('wj.user').click();
 await page.getByRole('button',{name:/任务调度/}).click();
 await priority.locator('option[value="3"]').waitFor({state:'attached'});
 assert.equal(await priority.inputValue(),'3');
 await page.screenshot({path:'/data/wujing02/sandbox-harness-platform-parallel-ali/.data/auth-settings.png',fullPage:true});await page.getByRole('button',{name:'退出登录'}).click();await page.getByRole('heading',{name:'登录 Vela'}).waitFor();
 ingress='direct';authenticated=false;await page.reload();await page.waitForSelector('.new-thread');assert.equal(await page.locator('.topbar>div:nth-child(2)>span').evaluate(node=>getComputedStyle(node,'::after').content),'" · 网络受限"');await page.getByTitle('登录').click();await page.getByRole('button',{name:'注册',exact:true}).click();
 const account=page.getByRole('textbox',{name:'账号',exact:true});
 const password=page.getByLabel('密码',{exact:true});
 const repeat=page.getByLabel('再次输入');
 const create=page.getByRole('button',{name:'创建账号'});
 await account.fill('example@example.invalid');await password.fill('short');await repeat.fill('other');
 await create.click();
 await page.getByText('不支持邮箱地址，请填写用户名。').waitFor();
 assert.equal(await page.locator('.field-error').count(),3);
 assert.equal(await password.getAttribute('aria-invalid'),'true');
 assert.equal(await password.getAttribute('type'),'password');
 await page.waitForFunction(id=>document.activeElement.id===id,await account.getAttribute('id'),{timeout:1500});
 for(const width of [1280,320]){
  await page.setViewportSize({width,height:width===320?568:800});
  assert.ok(await page.locator('.auth-panel').evaluate(node=>node.scrollWidth<=node.clientWidth&&node.offsetWidth<=innerWidth));
  await page.screenshot({path:'.data/auth-invalid-'+width+'.png'});
 }
 await account.fill('new.direct');await password.fill('x'.repeat(257));await repeat.fill('x'.repeat(257));
 await create.click();assert.equal(await page.locator('.field-error').count(),1);
 assert.equal(registrations,0);
 await page.setViewportSize({width:1280,height:800});
 await page.getByRole('textbox',{name:'账号',exact:true}).fill('new.direct');await page.getByLabel('密码',{exact:true}).fill('new direct password');await page.getByLabel('再次输入').fill('new direct password');await page.getByRole('button',{name:'创建账号'}).click();await page.getByText(/取消待处理草稿/).waitFor();
 assert.equal(registrations,1);
 assert.equal(await page.getByLabel('账号',{exact:true}).inputValue(),'new.direct');
 await create.click();await page.getByTitle('new.direct').waitFor();assert.equal(registrations,2);assert.equal(await page.locator('.topbar>div:nth-child(2)>span').evaluate(node=>getComputedStyle(node,'::after').content),'" · 公网访问"');await page.getByTitle('new.direct').click();await page.locator('.account-settings input[type=file]').setInputFiles({name:'avatar.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')});await page.getByText('头像已更新',{exact:true}).waitFor();assert.equal(await page.evaluate(()=>document.body.dataset.hasAvatar),'true');const profile=page.locator('.profile-form');
 await profile.getByLabel('用户名').fill('bad@example.invalid');
 await profile.getByLabel('新密码',{exact:true}).fill('short');
 await profile.getByRole('button',{name:'保存更改'}).click();
 assert.equal(await profile.locator('.field-error').count(),4);
 await profile.getByLabel('新密码',{exact:true}).fill('');
 await profile.getByLabel('用户名').fill('new.renamed');await profile.getByLabel('当前密码').fill('new direct password');await profile.getByRole('button',{name:'保存更改'}).click();await page.getByText('账号资料已更新',{exact:true}).waitFor();assert.ok(await page.getByTitle('new.renamed').isVisible());await page.setViewportSize({width:390,height:844});await page.getByRole('button',{name:/任务调度/}).click();assert.equal(await priority.inputValue(),'1');await priority.selectOption('2');await page.getByRole('button',{name:'保存优先级'}).click();await page.getByText('调度优先级已保存',{exact:true}).waitFor();assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:'/data/wujing02/sandbox-harness-platform-parallel-ali/.data/auth-profile-mobile.png',fullPage:true});
 assert.deepEqual(errors,[]);console.log(JSON.stringify({passed:true,wj_login_required:true,wj_no_registration:true,wj_no_rename:true,wj_no_avatar_change:true,invalid_login_visible:true,password_change:true,logout:true,direct_registration:true,profile_combined:true,avatar_upload:true,network_mode_visible:true,mobile:true}));
}finally{await browser?.close()}})().catch(error=>{console.error(error);process.exit(1)});
