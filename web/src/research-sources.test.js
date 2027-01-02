import {describe,it,expect} from 'vitest';
import {createChatDrafts} from './chat-drafts';
import {sourceGroups,readSourceResult,appendReference} from './research-sources';

const id='a'.repeat(32),draft={state:'CONFIRMED',thread_id:'A',origin_turn_id:'T',confirmed_group_id:id,
 jobs:[{adapter:'reference.discover',parameters:{source:'web'}}]};
const group=source=>({...sourceGroups([draft],'A').get('T')?.[0],source});
const reply=(source,sources)=>({group:{id,thread_id:'A',origin_turn_id:'T'},jobs:[{
 group_id:id,thread_id:'A',origin_turn_id:'T',adapter:'reference.discover',state:'SUCCEEDED',result:{source,sources}}]});
const link={title:'公开网页',url:'https://example.org/work'};

describe('research citations',()=>{
 it('binds only confirmed discovery groups to the original thread and turn',()=>{
  for(const alt of [{state:'REJECTED'},{state:'AWAITING_CONFIRMATION'},{thread_id:'B'},
   {confirmed_group_id:'../other'},{jobs:[{adapter:'reference.import'}]}]){
   expect(sourceGroups([{...draft,...alt}],'A').size).toBe(0);
  }
  expect(sourceGroups([draft,draft],'A').get('T')).toHaveLength(1);
 });
 it('rejects stale or mismatched public receipts',()=>{
  for(const alt of [{state:'FAILED'},{thread_id:'B'},{origin_turn_id:'X'},{adapter:'provider'},
   {group_id:'X'},{result:{source:'images',sources:[link]}}]){
   const body=reply('web',[link]);Object.assign(body.jobs[0],alt);
   expect(readSourceResult(group('web'),body).items).toEqual([]);
  }
  const body=reply('web',[link]);body.group.thread_id='B';
  expect(readSourceResult(group('web'),body).items).toEqual([]);
 });
 it('rejects private or unprojected links and never exposes extra fields',()=>{
  const invalid=['http://example.org/','javascript:1','https://127.0.0.1/test','https://[::1]/',
   'https://10.0.1.1/','https://localhost/','https://example.local/','https://else.internal/',
   'https://www.example.org:8080/','https://someone@example.org/a','https://example.org/x?a=secret','https://example.org/x#secret',
   'https://example.org/../x','https://example.org/\\target','https://localhost./','https://internal/'];
  const body=reply('web',[...invalid.map(url=>({url,title:'hidden'})),{...link,secret:'hidden'},link]);
  const {items}=readSourceResult(group('web'),body);
  expect(items).toHaveLength(1);
  expect(JSON.stringify(items)).not.toContain('hidden');
 });
 it('preserves projected Unicode titles and URL paths',()=>{
  const value={title:'纸船',url:'https://zh.moegirl.org.cn/纸船'};
  const {items}=readSourceResult(group('moegirl'),reply('moegirl',[value]));
  expect(items[0].url).toBe(new URL(value.url).href);
  expect(items[0].title).toBe(value.title);
 });
 it('distinguishes page, note, video, article and unverified image URL',()=>{
  for(const [source,url,kind,label] of [
   ['douyin','https://www.douyin.com/video/7253434543767998321',null,'视频页'],
   ['bilibili_web','https://www.bilibili.com/video/BV1ab411a7Mi',null,'视频页'],
   ['bilibili_opus','https://www.bilibili.com/read/cv34',null,'图文页'],
   ['xiaohongshu','https://www.xiaohongshu.com/explore/68afab12000000001aa19ced','page','笔记页'],
   ['images','https://example.org/example.png','image_link','图片线索'],
   ['images','https://example.org/post','page','来源页']]){
   const {items}=readSourceResult(group(source),reply(source,[{url,kind,title:'example'}]));
   expect(items[0].label).toBe(label);
  }
  for(const url of ['https://www.douyin.com/user/123','https://example.org/video/123']){
   expect(readSourceResult(group('douyin'),reply('douyin',[{url}])).items).toEqual([]);
  }
 });
 it('appends only the chosen URL and known label, preserving the draft',()=>{
  const drafts=createChatDrafts(),a=drafts.get('A'),b=drafts.get('B');
  a.setText('保留草稿 ');a.setFiles([{id:1}]);a.setSelectedSkills(['s']);
  b.setText('B');
  const item={...link,label:'网页',title:'untrusted title'};
  appendReference(a,item);appendReference(a,item);
  expect(a.read()).toMatchObject({text:'保留草稿 \n参考网页：https://example.org/work',files:[{id:1}],selectedSkills:['s']});
  expect(b.read().text).toBe('B');
 });
});

it('separates note pages from official share links and rejects other paths',()=>{
 const key='ae'.repeat(12);
 const urls=['https://www.rednote.com/en/discovery/item/'+key,'https://xhslink.cn/o/Abcde123456',
  'https://xhslink.com/a/Abcde123456','https://xhslink.cn/user/Abcde123456',
  'https://xhslink.cn.user.org/o/Abcde123456','https://www.rednote.com/en/profile/'+key,
  'https://xhslink.cn/o/Abcde123456?private=1'];
 const value=readSourceResult(group('xiaohongshu'),reply('xiaohongshu',urls.map(url=>({url,title:'图文',kind:'page'}))));
 expect(value.items.map(item=>item.url)).toEqual(urls.slice(0,3));
 expect(value.items.map(item=>item.label)).toEqual(['笔记页','分享短链','分享短链']);
});

it('keeps a rejected search, unknown acceptance and a successful empty response distinct',()=>{
 const body=reply('web',[]);
 const job=body.jobs[0];
 expect(readSourceResult(group('web'),body)).toEqual({state:'ready',items:[]});
 job.state='FAILED';
 job.result={error_code:'reference_source_rejected',error_detail:'private',error_message:'private',troubleshooting_id:'a'.repeat(32)};
 const failed=readSourceResult(group('web'),body);
 expect(failed.state).toBe('failed');
 expect(failed.message).toContain('拒绝');
 expect(failed.reference).toBe('a'.repeat(32));
 expect(JSON.stringify(failed)).not.toContain('private');
 job.state='UNKNOWN';
 job.result.troubleshooting_id='private';
 expect(readSourceResult(group('web'),body).message).toContain('不要重复提交');
 expect(JSON.stringify(readSourceResult(group('web'),body))).not.toContain('private');
 job.state='CANCELLED';
 expect(readSourceResult(group('web'),body).state).toBe('cancelled');
});
