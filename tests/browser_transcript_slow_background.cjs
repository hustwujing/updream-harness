const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function verify(browser, viewport) {
 const page = await browser.newPage({ viewport });
 const errors = [];
 page.on('pageerror', error => errors.push(error.message));
 await page.addInitScript(() => {
  window.streams = [];
  window.EventSource = class {
   constructor() {
    this.listeners = {};
    this.closed = false;
    window.streams.push(this);
   }
   addEventListener(name, listener) { this.listeners[name] = listener; }
   close() { this.closed = true; }
  };
 });

 const now = new Date().toISOString();
 const thread = {id:'chat',title:'会话刷新回归',harness:'codex',model:'model',reasoning_level:'standard',updated_at:now};
 const turn = {id:'turn',thread_id:thread.id,harness:thread.harness,model:thread.model,reasoning_level:'standard',updated_at:now};
 let state = '';
 let items = [];
 let backgroundCalls = 0;
 let releaseBackground;
 const backgroundGate = new Promise(resolve => { releaseBackground = resolve; });
 await page.route('**/api/**', async route => {
  const path = new URL(route.request().url()).pathname;
  const json = value => route.fulfill({status:200,contentType:'application/json',json:value});
  if (path.endsWith('/session')) return json({ready:true,authentication_required:false});
  if (path.endsWith('/catalog/harnesses')) return json([{id:'codex',label:'Codex',default_model:'model',
   models:[{id:'model',label:'Model',reasoning:[{id:'standard',label:'标准'}]}]}]);
  if (path.endsWith('/api/threads')) {
   return json([{...thread,latest_turn_id:state?turn.id:null,latest_turn_state:state}]);
  }
  if (path.endsWith('/chat/turns')) {
   if (route.request().method() === 'POST') {
    state = 'RUNNING';
    items = [{id:'user',turn_id:turn.id,type:'user_message',status:'completed',summary:'发送测试消息',sequence:1,payload:{}}];
    return json({...turn,state});
   }
   return json(state?[{...turn,state}]:[]);
  }
  if (path.endsWith('/chat/items')) return json(items);
  if (path.endsWith('/chat/pause')) return json({state:'RUNNING'});
  if (path.endsWith('/turn/background-jobs')) {
   backgroundCalls++;
   await backgroundGate;
   return json([{id:'old-job',name:'过期的后台任务',status:'running'}]);
  }
  return json([]);
 });

 try {
  const base = process.env.TEST_BASE_URL || 'http://127.0.0.1:24767/';
  await page.goto(new URL('?thread=chat',base).toString());
  await page.locator('.composer textarea').fill('发送测试消息');
  await Promise.all([
   page.waitForRequest('**/api/turns/turn/background-jobs'),
   page.locator('.composer button.send').last().click(),
  ]);
  await page.locator('.user-message').getByText('发送测试消息',{exact:true}).waitFor({timeout:4000});

  items.push({id:'agent',turn_id:turn.id,type:'agent_message',status:'in_progress',summary:'回复正在更新',sequence:2,payload:{}});
  await page.evaluate(() => window.streams[0].listeners.text_delta({}));
  await page.locator('.agent-message').getByText('回复正在更新',{exact:true}).waitFor({timeout:4000});

  state = 'COMPLETED';
  items[1] = {...items[1],status:'completed',summary:'回复已完成'};
  await page.evaluate(() => window.streams[0].listeners.state({
   lastEventId:'10',data:JSON.stringify({state:'COMPLETED'}),
  }));
  await page.locator('.agent-message').getByText('回复已完成',{exact:true}).waitFor({timeout:4000});
  await page.waitForFunction(() => window.streams.length === 1 && window.streams[0].closed);
  assert.equal(backgroundCalls,1);

  const response = page.waitForResponse('**/api/turns/turn/background-jobs');
  releaseBackground();
  await response;
  assert.equal(await page.getByText('过期的后台任务').count(),0);
  assert.deepEqual(errors,[]);
 } finally {
  releaseBackground();
  await page.close();
 }
}

(async () => {
 const browser = await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try {
  await verify(browser,{width:1280,height:850});
  await verify(browser,{width:390,height:844});
  console.log('Desktop and mobile render sent, streaming and completed messages while the background request is pending.');
 } finally {
  await browser.close();
 }
})().catch(error => { console.error(error); process.exit(1); });
