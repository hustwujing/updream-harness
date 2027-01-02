import toolContracts from './tool-contracts.json';
// Candidate links are evidence from a completed, owner-scoped discovery job.
// They are never fetched or promoted to project files by the browser.
const sources={
 web:{name:'网页检索',label:'网页'},
 images:{name:'图片检索'},
 moegirl:{name:'萌娘百科',label:'网页',host:'zh.moegirl.org.cn'},
 bwiki:{name:'BWiki',label:'网页',host:'wiki.biligame.com'},
 bilibili:{name:'B 站站内视频',label:'视频页',host:'www.bilibili.com',path:/^\/video\/av[1-9]\d{0,18}$/},
 bilibili_opus:{name:'B 站站内图文',label:'图文页',host:'www.bilibili.com',path:/^\/read\/cv[1-9]\d{0,18}$/},
 bilibili_web:{name:'B 站视频 · 网页索引',label:'视频页',host:'www.bilibili.com',path:/^\/video\/(?:BV[a-zA-Z0-9]{10}|av[1-9]\d{0,18})$/},
 bilibili_opus_web:{name:'B 站图文 · 网页索引',label:'图文页',host:'www.bilibili.com',path:/^\/(?:read\/cv|opus\/)[1-9]\d{0,18}$/},
 douyin:{name:'抖音 · 网页索引',label:'视频页',host:'www.douyin.com',path:/^\/video\/[1-9]\d{0,18}$/},
 xiaohongshu:{name:'小红书 · 网页索引',label:'笔记页'},
};

export function sourceGroups(drafts,threadId){
 const index=new Map(),seen=new Set();
 for(const row of drafts||[]){
  const id=row.confirmed_group_id,turn=row.origin_turn_id;
  if(row.state!=='CONFIRMED'||row.thread_id!==threadId||!turn||!(/^[0-9a-f]{32}$/.test(id))||seen.has(id))continue;
  const job=row.jobs?.find(item=>item.adapter==='reference.discover');
  const source=job?.parameters?.source;
  if(typeof source!=='string'||!Object.hasOwn(sources,source))continue;
  seen.add(id);
  if(!index.has(turn))index.set(turn,[]);
  index.get(turn).push({id,turn,threadId,source,name:sources[source].name});
 }
 return index;
}

function projection(source,entry){
 const spec=sources[source],raw=entry?.url;
 if(!Object.hasOwn(sources,source)||typeof raw!=='string'||raw.length>2048||/[\s\\?#\x00-\x1f\x7f]/.test(raw))return null;
 let url;
 try{url=new URL(raw)}catch{return null}
 const host=url.hostname;
 // A projected Unicode path is serialized to UTF-8 escapes by the browser.
 // Reject path rewrites, explicit ports and userinfo rather than silently repairing them.
 let encoded;
 try{encoded=raw.replace(/[^\x00-\x7f]+/gu,part=>encodeURIComponent(part))}catch{return null}
 if(url.protocol!=='https:'||url.username||url.password||url.port||host.length>253||
    !/^[a-z]{2,63}$/.test(host.split('.').at(-1))||!host.includes('.')||
    host.split('.').some(label=>!(/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)))||
    /(?:^|\.)(?:local|internal|localhost|lan|home|intranet|invalid|test|onion)(?:\.|$)/.test(host)||
    /(?:^|\.)bilibili\.co$/.test(host)||
    ![url.origin,url.href].includes(encoded)||spec.host&&host!==spec.host||spec.path&&!spec.path.test(url.pathname))return null;
 let label=spec.label;
 if(source==='images'){
  const file=/\.(?:png|jpe?g|webp)$/i.test(url.pathname);
  if(entry.kind!==(file?'image_link':'page'))return null;
  label=file?'图片线索':'来源页';
 }
 if(source==='xiaohongshu'){
  if(entry.kind!=='page')return null;
  if(host==='xhslink.cn'||host==='xhslink.com'){
   if(!/^\/[ao]\/[A-Za-z0-9_-]{6,32}$/.test(url.pathname))return null;
   label='分享短链';
  }else if(host==='www.rednote.com'){
   if(!/^\/(?:[a-z]{2}\/)?(?:explore|discovery\/item)\/[a-f0-9A-F]{24}$/.test(url.pathname))return null;
  }else if(host!=='www.xiaohongshu.com'||!/^\/(?:explore|discovery\/item)\/[a-f0-9A-F]{24}$/.test(url.pathname))return null;
 }
 const title=typeof entry.title==='string'?entry.title.replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g,' ').trim().slice(0,160):'';
 return {url:url.href,host,label,title:title&&!/:\/\/|[<>]/.test(title)?title:host};
}

export function readSourceResult(binding,receipt){
 const empty={state:'unavailable',items:[]};
 const {id,threadId,turn,source}=binding;
 const belongs=v=>v?.thread_id===threadId&&v.origin_turn_id===turn;
 if(receipt?.group?.id!==id||!belongs(receipt.group)||!Array.isArray(receipt.jobs))return empty;
 const jobs=receipt.jobs.filter(job=>job?.group_id===id&&belongs(job)&&job.adapter==='reference.discover');
 if(jobs.length!==1)return empty;
 const [job]=jobs;
 if(job.state!=='SUCCEEDED'){
  if(['CREATED','QUEUED','RUNNING','WAITING_EXTERNAL','CANCELLING','PAUSING','PAUSED'].includes(job.state))return {state:'pending',items:[]};
  if(job.state==='CANCELLED')return {state:'cancelled',items:[]};
  if(['FAILED','BLOCKED','UNKNOWN'].includes(job.state)){
   const code=job.result?.error_code;
   const ref=job.result?.troubleshooting_id;
   const uncertain=job.state==='UNKNOWN'||job.result?.side_effect_state==='unknown';
   const description=typeof code==='string'&&code.startsWith('reference_')&&Object.hasOwn(toolContracts.errors,code)
    ?toolContracts.errors[code]:'检索未完成，请查看原任务的错误信息。';
   return {state:uncertain?'unknown':'failed',items:[],
    message:uncertain?'检索是否已执行尚未确认，请核对原任务，不要重复提交。':description,
    reference:typeof ref==='string'&&/^[0-9a-f]{32}$/.test(ref)?ref:''};
  }
  return empty;
 }
 const rows=job.result?.sources;
 if(job.result?.source!==source||!Array.isArray(rows)||rows.length>20)return empty;
 const items=new Map();
 for(const row of rows){
  const item=projection(source,row);
  if(item&&!items.has(item.url))items.set(item.url,item);
 }
 if(rows.length&&!items.size)return empty;
 return {state:'ready',items:[...items.values()]};
}

export function referenceLine(item){
 return '参考'+item.label+'：'+item.url;
}

export function appendReference(draft,item){
 const line=referenceLine(item);
 draft.setText(text=>text.split('\n').includes(line)?text:text+(text&&!text.endsWith('\n')?'\n':'')+line);
}
