// Assign names before upload. A successful receipt binds the owner to that exact name.
const key=name=>name.normalize('NFC');
const encoder=new TextEncoder();
function prefixWithin(text,bytes){
 let result='';
 for(const character of text){
  bytes-=encoder.encode(character).length;
  if(bytes<0)break;
  result+=character;
 }
 return result;
}

export function distinctAttachments(selected,existing=[]){
 const used=new Set(existing.map(key));
 // Preserve explicit names later in the same selection, e.g. image (2).png.
 const reserved=new Set(selected.map(file=>key(file.name)));
 return selected.map(file=>{
  const original=key(file.name);
  if(!used.has(original)){used.add(original);return file;}
  const dot=file.name.lastIndexOf('.');
  const stem=dot>0?file.name.slice(0,dot):file.name;
  const extension=dot>0?file.name.slice(dot):'';
  for(let index=2;;index++){
   const suffix=' ('+index+')';
   const ext=prefixWithin(extension,255-suffix.length-4);
   const name=prefixWithin(stem,255-suffix.length-encoder.encode(ext).length)+suffix+ext;
   if(used.has(key(name))||reserved.has(key(name)))continue;
   used.add(key(name));
   return new File([file],name,{type:file.type,lastModified:file.lastModified});
  }
 });
}

export function attachmentLimits(policy){
 const count=Number(policy?.count),bytes=Number(policy?.bytes),parallel=Number(policy?.parallel);
 return {
  count:Number.isInteger(count)&&count>0?Math.min(64,count):64,
  bytes:Number.isSafeInteger(bytes)&&bytes>0?bytes:512*1024*1024,
  parallel:Number.isInteger(parallel)&&parallel>0?Math.min(3,parallel):2
 };
}

export function checkAttachments(files,limits){
 if(files.length>limits.count)return `每条消息最多添加 ${limits.count} 个附件，合计 ${files.length} 个，请分批发送。`;
 const bytes=files.reduce((total,f)=>total+f.size,0);
 if(bytes>limits.bytes){
  const mb=value=>Number((value/1048576).toFixed(2));
  const size=mb(bytes)===mb(limits.bytes)?`${bytes.toLocaleString()} 字节，超过上限 ${limits.bytes.toLocaleString()} 字节`
   :`${mb(bytes)} MB，超过上限 ${mb(limits.bytes)} MB`;
  return `附件合计 ${size}。请减少文件或分批发送。`;
 }
 return '';
}

// Share the cap across successive selections, drops, paste and retries.
export function uploadQueue(){
 const pending=[],ids=new Set();
 let busy=0;
 function pump(){
  while(pending.length&&busy<pending[0].width){
   const {item,run,valid}=pending.shift();
   if(!valid(item)){ids.delete(item.id);continue}
   busy++;
   Promise.resolve().then(()=>run(item)).finally(()=>{busy--;ids.delete(item.id);pump()});
  }
 }
 return (item,width,valid,run)=>{
  if(ids.has(item.id))return;
  ids.add(item.id);pending.push({item,width,valid,run});pump();
 };
}
