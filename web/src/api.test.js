import {afterEach,describe,expect,it,vi} from 'vitest';

import {api,apiUrl,confirmJobGroupDraft,confirmMediaDraft,confirmMediaBatch,deleteThread,registerAccount,setThreadArchived,stopBackgroundService,terminalSocketUrl,upload} from './api';
import {activityTiming,formatDuration,timestamp} from './activity-time';


afterEach(()=>{vi.restoreAllMocks();delete globalThis.document;delete globalThis.fetch;delete globalThis.XMLHttpRequest;delete globalThis.__TASK_CLIENT_MODE__;delete globalThis.__TASK_CLIENT_DEFAULT_EXTERN_USER_ID__});

describe('API boundary',()=>{
 it('explains a rejected video input without replaying the write',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  const code='media_reference_video_dimensions_invalid';
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:code}),{status:422}));
  await expect(api('media/drafts',{method:'POST'})).rejects.toMatchObject({
   code,message:'参考视频尺寸不符合所选模型要求，请调整视频副本后再试。'});
  expect(globalThis.fetch).toHaveBeenCalledTimes(1);
 });
 it.each([confirmJobGroupDraft,confirmMediaDraft,confirmMediaBatch])('binds confirmation to the displayed version',async confirm=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:'draft_digest_conflict'}),{status:409}));
  await expect(confirm('draft','a'.repeat(64))).rejects.toMatchObject({code:'draft_digest_conflict',status:409});
  expect(globalThis.fetch.mock.calls[0][1].headers['X-Draft-Version']).toBe('a'.repeat(64));
  expect(globalThis.fetch).toHaveBeenCalledTimes(1);
 });
 it.each([
  ['invalid_password','密码需为 8–256 个字符。'],
  ['current_password_incorrect','当前密码不正确，请重新输入。'],
  ['username_taken','该用户名已被使用。'],
  ['active_work_prevents_registration','当前仍有任务执行，请等待结束后注册。'],
  ['invalid_avatar_format','头像仅支持 PNG、JPEG、WebP 或 GIF 格式。'],
 ])('explains account error %s and retains its reference',async(code,message)=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:code}),{
   status:422,headers:{'x-request-id':'request-1'}}));
  await expect(api('auth/profile')).rejects.toMatchObject({code,message:message+'（排查编号：request-1）'});
 });
 it.each([false,true])('explains a blocked registration after polling=%s',async pending=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  const code='pending_media_batches_prevent_lifecycle';
  globalThis.fetch=vi.fn(async url=>new Response(JSON.stringify(!pending?{detail:code}:
   url.endsWith('auth/register')?{state:'pending',operation_id:'op'}:{state:'refused',error_code:code}),
   {status:pending?200:409}));
  await expect(registerAccount({})).rejects.toMatchObject({code,message:expect.stringContaining('取消待处理草稿')});
  expect(globalThis.fetch).toHaveBeenCalledTimes(pending?2:1);
 });
 it('finishes foreground deletion as soon as the server commits the decision',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  const committed={state:'pending',operation_id:'delete-op',deletion_committed:true};
  const json=(value,status=200)=>new Response(JSON.stringify(value),{status});
  globalThis.fetch=vi.fn()
   .mockResolvedValueOnce(json(committed,202))
   .mockResolvedValueOnce(json({state:'pending',operation_id:'delete-op'},202))
   .mockResolvedValueOnce(json(committed));
  await expect(deleteThread('thread')).resolves.toBeNull();
  expect(globalThis.fetch).toHaveBeenCalledTimes(1);
  await expect(deleteThread('thread')).resolves.toBeNull();
  expect(globalThis.fetch).toHaveBeenCalledTimes(3);
  expect(globalThis.fetch.mock.calls[2][0]).toBe('https://example.test/app/api/lifecycle/delete-op');
 });

 it('keeps every request under the deployed base path',()=>{
  globalThis.document={baseURI:'https://example.test/sandbox-harness-platform-parallel/'};
  expect(apiUrl('threads')).toBe('https://example.test/sandbox-harness-platform-parallel/api/threads');
  expect(terminalSocketUrl('thread','ticket',4)).toBe(
   'wss://example.test/sandbox-harness-platform-parallel/api/threads/thread/sandbox/terminal?ticket=ticket&since=4');
 });
 it('reports browser upload bytes and preserves task-client identity',async()=>{
  globalThis.document={baseURI:'https://example.test/task-client/'};
  globalThis.__TASK_CLIENT_MODE__=true;globalThis.__TASK_CLIENT_DEFAULT_EXTERN_USER_ID__='browser-owner';
  let current;
  class XHR{
   constructor(){this.upload={};this.headers={};current=this}
   open(method,url){this.method=method;this.url=url}
   setRequestHeader(name,value){this.headers[name]=value}
   getResponseHeader(){return null}
   send(file){this.file=file;this.upload.onprogress({lengthComputable:true,loaded:5,total:10});this.status=200;this.responseText=JSON.stringify({name:file.name,size:file.size});this.onload()}
  }
  globalThis.XMLHttpRequest=XHR;
  globalThis.fetch=vi.fn(async()=>Response.json({fallback:true}));
  const file=new Blob(['0123456789'],{type:'application/octet-stream'});
  Object.defineProperty(file,'name',{value:'large.bin'});const progress=[];
  await expect(upload(file,value=>progress.push(value))).resolves.toMatchObject({name:'large.bin',size:10});
  expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringContaining('/task-client/api/uploads/prepare?'),
   expect.objectContaining({headers:expect.objectContaining({'X-Extern-User-Id':'browser-owner'})}));
  expect(current.method).toBe('POST');expect(current.url).toContain('/api/uploads?');
  expect(current.headers['X-Extern-User-Id']).toBe('browser-owner');
  expect(progress).toEqual([{loaded:5,total:10,percent:50},{loaded:10,total:10,percent:100}]);
 });
 it('maps a stable public error and preserves the troubleshooting id',async()=>{
  globalThis.document={baseURI:'https://example.test/sandbox-harness-platform-parallel/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:'authentication_required'}),{
   status:401,headers:{'x-request-id':'request-1'}}));
 await expect(api('threads')).rejects.toMatchObject({status:401,code:'authentication_required',
   requestId:'request-1',message:'请先登录。（排查编号：request-1）'});
 });
 it('distinguishes preview sandbox lookup failures',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  const cases=[
   ['sandbox_starting','任务正在准备沙箱，预览连接尚未就绪。'],
   ['sandbox_active_turn_unavailable','任务仍在执行，但沙箱关联暂不可用，请刷新后重试。'],
   ['sandbox_not_found','当前任务的沙箱已不存在，无法打开预览。'],
   ['sandbox_provider_unavailable','沙箱供应商暂不可用，请稍后重试。'],
   ['sandbox_authentication_failed','沙箱供应商认证失败，请联系管理员。'],
   ['sandbox_rate_limited','沙箱供应商请求过多，请稍后重试。'],
   ['sandbox_profile_unavailable','沙箱配置不匹配，请刷新后重试。'],
  ];
  for(const [code,message] of cases){
   globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:code}),{status:409}));
   await expect(api('threads/t/sandbox/ports/4173/grant',{method:'POST'})).rejects.toMatchObject({code,message});
  }
 });
 it('explains a Thread blocked by safe Sandbox cleanup',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:'sandbox_cleanup_pending'}),
   {status:409}));
  await expect(api('threads/t/turns',{method:'POST'})).rejects.toMatchObject({
   code:'sandbox_cleanup_pending',
   message:'上一执行环境正在安全释放。请新建会话立即继续，或稍后在当前会话重试。'});
 });
 it('stops a declared service through its dedicated endpoint',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({id:'job',status:'stopped'}),{status:200}));
  await expect(stopBackgroundService('turn','job')).resolves.toMatchObject({status:'stopped'});
  expect(globalThis.fetch).toHaveBeenCalledWith(
   'https://example.test/app/api/turns/turn/background-jobs/job/stop',
   expect.objectContaining({method:'POST'}));
 });
 it('classifies expired and changed media confirmations clearly',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  const replies=['media_confirmation_expired','media_confirmation_state_changed',
   'media_confirmation_not_ready'];
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:replies.shift()}),{status:409}));
  await expect(api('media/drafts/expired/confirm',{method:'POST'})).rejects.toMatchObject({
   code:'media_confirmation_expired',
   message:'确认已过期，未提交任何生成任务。发送“继续生成刚才的内容，参数不变”，Agent 会创建新的确认单。'});
  await expect(api('media/drafts/cancelled/confirm',{method:'POST'})).rejects.toMatchObject({
   code:'media_confirmation_state_changed',
   message:'确认状态已变化，未重复提交生成任务。请刷新后查看当前状态。'});
  await expect(api('media/drafts/preparing/confirm',{method:'POST'})).rejects.toMatchObject({
   code:'media_confirmation_not_ready',
   message:'确认单正在准备中，请稍候；系统不会提交生成任务。'});
 });
 it('retains a recognized upstream code during a proxy outage',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:'background_runtime_unavailable'}),{
   status:502,headers:{'x-request-id':'fixture'}}));
  await expect(api('background')).rejects.toMatchObject({code:'background_runtime_unavailable',requestId:'fixture'});
 });
 it('never exposes an HTML proxy error body',async()=>{
  globalThis.document={baseURI:'https://example.test/sandbox-harness-platform-parallel/'};
  globalThis.fetch=vi.fn(async()=>new Response('<!doctype html><title>502 Bad Gateway</title>',{
   status:502,headers:{'content-type':'text/html','x-request-id':'request-502'}}));
  await expect(api('threads')).rejects.toMatchObject({status:502,code:'service_temporarily_unavailable',
   requestId:'request-502',message:'服务暂时不可用，正在恢复。（排查编号：request-502）'});
 });
 it('does not expose a plain-text upstream response',async()=>{
  globalThis.document={baseURI:'https://example.test/sandbox-harness-platform-parallel/'};
  globalThis.fetch=vi.fn(async()=>new Response('internal upstream address: secret',{
   status:503,headers:{'content-type':'text/plain'}}));
  await expect(api('threads')).rejects.toMatchObject({status:503,
   code:'service_temporarily_unavailable',message:'服务暂时不可用，正在恢复。'});
 });
 it('maps a browser network failure to a bounded public error',async()=>{
  globalThis.document={baseURI:'https://example.test/sandbox-harness-platform-parallel/'};
  globalThis.fetch=vi.fn(async()=>{throw new TypeError('Failed to fetch internal host')});
  await expect(api('threads')).rejects.toMatchObject({code:'service_connection_failed',
   message:'服务连接暂时中断，正在重试。'});
 });
 it('preserves an intentional abort without reporting a service interruption',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  globalThis.fetch=vi.fn(async()=>{throw new DOMException('aborted','AbortError')});
  await expect(api('tasks/task',{signal:new AbortController().signal})).rejects.toMatchObject({
   name:'AbortError'});
 });
 it('waits for durable lifecycle completion before reporting success',async()=>{
  globalThis.document={baseURI:'https://example.test/app/'};
  const replies=[
   new Response(JSON.stringify({operation_id:'register-op',state:'pending'}),{status:202}),
   new Response(JSON.stringify({operation_id:'register-op',state:'completed'}),{status:200}),
   new Response(JSON.stringify({authenticated:true,user:{id:'user'}}),{status:200}),
   new Response(JSON.stringify({operation_id:'archive-op',state:'pending'}),{status:202}),
   new Response(JSON.stringify({operation_id:'archive-op',state:'completed'}),{status:200}),
   new Response(JSON.stringify({id:'thread',archived_at:'2026-11-26T00:00:00Z'}),{status:200}),
   new Response(JSON.stringify({operation_id:'delete-op',state:'pending'}),{status:202}),
   new Response(JSON.stringify({operation_id:'delete-op',state:'completed'}),{status:200}),
  ];
  globalThis.fetch=vi.fn(async()=>replies.shift());
  await expect(registerAccount({username:'user',password:'password'})).resolves.toMatchObject({authenticated:true});
  await expect(setThreadArchived('thread',true)).resolves.toMatchObject({id:'thread',archived_at:'2026-11-26T00:00:00Z'});
  await expect(deleteThread('thread')).resolves.toBeNull();
  expect(globalThis.fetch.mock.calls.map(([url])=>String(url))).toEqual([
   'https://example.test/app/api/auth/register',
   'https://example.test/app/api/auth/registrations/register-op',
   'https://example.test/app/api/session',
   'https://example.test/app/api/threads/thread/archive',
   'https://example.test/app/api/lifecycle/archive-op',
   'https://example.test/app/api/threads/thread',
   'https://example.test/app/api/threads/thread',
   'https://example.test/app/api/lifecycle/delete-op',
  ]);
 });
});

describe('activity timing',()=>{
 it('formats fixed and running durations without negative time',()=>{
  expect(formatDuration(0)).toBe('不足 1 秒');expect(formatDuration(65_000)).toBe('1 分 5 秒');
  expect(timestamp('2026-11-16T00:00:00')).toBe(Date.parse('2026-11-16T00:00:00Z'));
  expect(activityTiming({status:'in_progress',created_at:'2026-11-16T00:00:00Z',payload:{}},true,
   Date.parse('2026-11-16T00:00:03Z'),'')).toEqual({running:true,label:'执行中 3 秒'});
 });
});

describe('admission rejection',()=>{
 it.each(['7','60','0','61','bad',null])('bounds Retry-After %s and never resends',async header=>{
  globalThis.document={baseURI:'https://example.test/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:'request_capacity_exhausted'}),
   {status:429,headers:{'x-request-id':'probe',...(header?{'retry-after':header}:{})}}));
  const valid=['7','60'].includes(header);
  await expect(api('tasks',{method:'POST',body:'{}'})).rejects.toMatchObject({
   code:'request_capacity_exhausted',status:429,requestId:'probe',
   message:(valid?'当前请求过多，请在 '+header+' 秒后重试。':'当前请求过多，请稍后重试。')+'（排查编号：probe）',
   ...(valid?{retryAfterSeconds:Number(header)}:{})
  });
  expect(fetch).toHaveBeenCalledTimes(1);
 });
 it('keeps login throttling separate',async()=>{
  globalThis.document={baseURI:'https://example.test/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:'login_rate_limited'}),
   {status:429,headers:{'retry-after':'7'}}));
  await expect(api('auth/login')).rejects.toMatchObject({message:'尝试次数过多，请稍后再试。'});
 });
});

it('distinguishes an ambiguous task write from a gateway outage',async()=>{
 globalThis.document={baseURI:'https://example.test/'};
 globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:'task_delivery_unconfirmed'}),
  {status:502,headers:{'x-request-id':'probe'}}));
 await expect(api('tasks',{method:'POST',body:'{}'})).rejects.toMatchObject({
  code:'task_delivery_unconfirmed',message:'提交结果暂未确认，请先查看任务记录，避免重复提交。（排查编号：probe）'
 });
 expect(fetch).toHaveBeenCalledTimes(1);
});

describe('transcript revision reuse',()=>{
 it('reuses exact immutable rows while replacing updates, dropping evictions and isolating threads',async()=>{
  const {recentItems}=await import('./api');
  globalThis.document={baseURI:'https://example.test/'};
  const a='a'.repeat(22),b='b'.repeat(22),c='c'.repeat(22);
  const row=(sequence,summary)=>({thread_id:'t',sequence,summary});
  const results=[
   {rows:[row(1,'one'),row(2,'partial')],revisions:[a,b]},
   {rows:[0,row(2,'finished')],revisions:[a,c]},
   {rows:[1],revisions:[c]},
   {rows:[0],revisions:[c]},
  ];
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify(results.shift())));
  const first=await recentItems('t'),second=await recentItems('t',120,null,first.base);
  expect(second.items[0]).toBe(first.items[0]);
  expect(second.items[1].summary).toBe('finished');
  const third=await recentItems('t',120,null,second.base);
  expect(third.items).toEqual([row(2,'finished')]);
  await expect(recentItems('other',120,null,third.base)).rejects.toThrow('缓存');
  expect(fetch.mock.calls[3][1].headers['X-Transcript-Base']).toBeUndefined();
 });
});

it('reads only the preceding page and rejects overlapping history',async()=>{
 const {recentItems}=await import('./api');
 globalThis.document={baseURI:'https://example.test/'};
 const rows=[1,2,3].map(sequence=>({sequence,thread_id:'t'}));
 globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify(rows)));
 const page=await recentItems('t',2,null,null,null,4);
 expect(page.items).toEqual(rows.slice(1));
 expect(page.hasOlder).toBe(true);
 expect(fetch).toHaveBeenCalledTimes(1);
 expect(String(fetch.mock.calls[0][0])).toContain('before=4');
 await expect(recentItems('t',2,null,null,null,3)).rejects.toThrow('顺序');
});

describe('progress after expanding conversation history',()=>{
 it.each(['finished','running','changed','gap'])('guards the cached prefix for %s',async mode=>{
  const {threadOverview}=await import('./api');
  globalThis.document={baseURI:'https://example.test/'};
  const turns=[{id:'old',state:'COMPLETED'},{id:'live',state:'RUNNING'}];
  const rows=Array.from({length:241},(_,i)=>({sequence:i+1,id:'r'+i,thread_id:'t',
   turn_id:mode==='running'||i>120?'live':'old'}));
  const previous={id:'t',pages:[],active:'live',turns,items:rows.slice(1),hasOlder:true};
  const updated=rows.map(row=>({...row,summary:'updated'}));
  if(mode==='gap')updated[120].id='different';
  const page=list=>({rows:list,revisions:list.map(row=>String(row.sequence).padStart(22,'a'))});
  const overview={resume:{turn_id:'live'},turns:mode==='changed'?[turns[0],{...turns[1],state:'PAUSED'}]:turns,
   page:page(updated.slice(-121))};
  globalThis.fetch=vi.fn(async url=>new Response(JSON.stringify(
   String(url).includes('/turns')?overview:page(updated.slice(0,120)))));
  const {messages}=await threadOverview('t',240,null,previous,true);
  expect(messages.status).toBe('fulfilled');
  expect(messages.value.items.map(row=>row.id)).toEqual(updated.slice(1).map(row=>row.id));
  expect(messages.value.items.at(-1).summary).toBe('updated');
  expect(fetch).toHaveBeenCalledTimes(mode==='finished'?1:2);
  if(mode==='finished')expect(messages.value.items[0]).toBe(previous.items[0]);
  else expect(messages.value.items[0].summary).toBe('updated');
 });
});

describe('write failures',()=>{
 it.each([0,502,503,504])('does not advise resubmission when acceptance is uncertain (%s)',async status=>{
  globalThis.document={baseURI:'https://example.test/'};
  globalThis.fetch=vi.fn(async()=>{
   if(!status)throw new TypeError('private');
   return new Response('private',{status});
  });
  await expect(api('media/confirm',{method:'POST'})).rejects.toThrow('避免重复提交');
  expect(fetch).toHaveBeenCalledTimes(1);
 });
 it('preserves a recognized transfer failure through HTTP 503',async()=>{
  globalThis.document={baseURI:'https://example.test/'};
  globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({detail:'transfer_temporarily_unavailable'}),{status:503}));
  await expect(api('uploads',{method:'POST'})).rejects.toMatchObject({
   code:'transfer_temporarily_unavailable',message:expect.stringContaining('保留原文件')});
 });
});

it('only pages for missing turn metadata and rejects stalled cursors',async()=>{
 const {coverItemTurns}=await import('./api');
 globalThis.document={baseURI:'https://local.test/'};
 const existing=[{id:'c',thread_id:'t'}];
 const older={id:'a',thread_id:'t'};
 globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({turns:[older],next_before:null})));
 expect((await coverItemTurns('t',existing,'c',[{turn_id:'c'}])).turns).toBe(existing);
 expect(fetch).not.toHaveBeenCalled();
 const page=await coverItemTurns('t',existing,'c',[{turn_id:'a'}]);
 expect(page.turns.map(t=>t.id)).toEqual(['a','c']);
 expect(fetch.mock.calls[0][0].toString()).toContain('before_turn=c');
 globalThis.fetch=vi.fn(async()=>new Response(JSON.stringify({turns:[],next_before:'c'})));
 await expect(coverItemTurns('t',existing,'c',[{turn_id:'a'}])).rejects.toThrow('分页');
});
