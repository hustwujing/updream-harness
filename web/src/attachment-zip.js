import JSZip from 'jszip';

const types={
 txt:'text/plain',md:'text/markdown',pdf:'application/pdf',json:'application/json',csv:'text/csv',
 docx:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
 xlsx:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
 pptx:'application/vnd.openxmlformats-officedocument.presentationml.presentation',
 jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',webp:'image/webp',gif:'image/gif',
 wav:'audio/wav',mp3:'audio/mpeg',m4a:'audio/mp4',mp4:'video/mp4',mov:'video/quicktime',webm:'video/webm'
};
const limit=64*1024*1024;
const oversized='本机 ZIP 导入仅支持压缩前后均不超过 64 MB 的文件，请分批导入。';

function unpack(entry,remaining){
 return new Promise((resolve,reject)=>{
  const stream=entry.internalStream('uint8array'),chunks=[];
  let bytes=0;
  stream.on('data',chunk=>{
   bytes+=chunk.length;
   if(bytes>remaining){stream.pause();reject(new Error(oversized));return}
   chunks.push(chunk);
  });
  stream.on('error',()=>reject(new Error('无法读取 ZIP，请检查压缩包是否完整。')));
  stream.on('end',()=>resolve(chunks));
  stream.resume();
 });
}

export async function readBundle(file,available,bytes){
 if(file.size>limit)throw new Error(oversized);
 const data=await file.arrayBuffer();
 // Reject oversized central directories and ZIP64 before expanding the file list.
 const view=new DataView(data);
 let pos=data.byteLength-22;
 while(pos>=Math.max(0,data.byteLength-65557)&&view.getUint32(pos,true)!==0x06054b50)pos--;
 if(pos<Math.max(0,data.byteLength-65557)||view.getUint16(pos+10,true)>512||
    view.getUint32(pos+12,true)>2*1024*1024)throw new Error('请选择普通 ZIP 压缩包，最多包含 512 个条目。');
 let zip;
 try{zip=await JSZip.loadAsync(data,{createFolders:false})}
 catch{throw new Error('无法打开 ZIP，请选择未加密的普通压缩包。')}
 const entries=Object.values(zip.files).filter(entry=>!entry.dir&&!entry.name.split('/').some(p=>p.startsWith('.')||p==='__MACOSX'));
 if(!entries.length)throw new Error('压缩包内没有可添加的文件。');
 if(entries.length>available)throw new Error(`压缩包内有 ${entries.length} 个文件，当前还可添加 ${available} 个。`);
 const files=[];
 let remaining=Math.min(limit,bytes);
 for(const entry of entries){
  const name=entry.name.split('/').pop();
  if(entry.unsafeOriginalName!==entry.name||!name||/[\\/"\x00-\x1f\x7f]/.test(name)||
     new TextEncoder().encode(name).length>255)throw new Error('ZIP 内有不安全或过长的文件名。');
  const chunks=await unpack(entry,remaining);
  const type=types[name.split('.').pop().toLowerCase()]||'application/octet-stream';
  const result=new File(chunks,name,{type});
  files.push(result);remaining-=result.size;
 }
 return files;
}
