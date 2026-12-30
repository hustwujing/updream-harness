import {sha256} from 'js-sha256';

const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));

async function retry(call){
  for(let attempt=0;;attempt++){
    try{return await call()}
    catch(error){
      if(attempt>=3 || (error.status && error.status<500 && error.status!==429))throw error;
      await delay(500*2**attempt+Math.random()*300);
    }
  }
}

function put(url,body,progress,proxy=false){
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();
    xhr.open(proxy?'POST':'PUT',url);
    xhr.timeout=180000;
    xhr.upload.onprogress=e=>progress(Math.min(body.size,e.loaded));
    xhr.onload=()=>xhr.status>=200&&xhr.status<300?resolve():reject(Object.assign(new Error('分片上传失败，请重新选择同一文件续传。'),{status:xhr.status}));
    xhr.onerror=xhr.ontimeout=()=>reject(new Error('连接中断，请重新选择同一文件续传。'));
    xhr.send(body);
  });
}

export async function transfer(file,onProgress,threadId,api,fallback,apiUrl){
  const hash=sha256.create();
  for(let offset=0;offset<file.size;offset+=1024*1024){
    hash.update(await file.slice(offset,offset+1024*1024).arrayBuffer());
  }
  const params=new URLSearchParams({digest:hash.hex(),name:file.name,size:String(file.size),
    mime:file.type||'application/octet-stream',thread_id:threadId||'',direct:'1'});
  const send=(action,body)=>api('uploads/'+action+'?'+params,{method:'POST',body});
  async function prepare(){
    try{return await retry(()=>send('prepare'))}
    catch(error){
      if([404,405,503].includes(error.status))return {fallback:true};
      throw error;
    }
  }
  params.set('reuse','1');
  let session=await prepare();
  if(session?.reusable===true){
    const receipt=await send('complete');
    if(receipt.reusable!==false){
      onProgress({loaded:file.size,total:file.size,percent:100,reused:true});
      return receipt;
    }
    // The source disappeared between prepare and complete.
    if(file.size<1024*1024)return fallback();
    params.delete('reuse');
    session=await prepare();
  }
  params.delete('reuse');
  if(session?.fallback||(!session?.part_size&&file.size<1024*1024))return fallback();
  const {part_size:partSize,urls,done}=session;
  const count=Math.ceil(file.size/partSize);
  let loaded=0;
  let direct=true;
  const report=bytes=>onProgress({loaded:bytes,total:file.size,percent:Math.min(99,Math.round(100*bytes/file.size))});
  for(let n=1;n<=count;n++){
    const part=file.slice((n-1)*partSize,n*partSize,'application/octet-stream');
    if(!done.includes(n)){
      params.set('number',String(n));
      if(direct && urls[n]){
        try{
          await put(urls[n],part,bytes=>report(loaded+bytes));
        }catch{direct=false}
      }else direct=false;
      if(!direct)await retry(()=>put(apiUrl('uploads/part?'+params),part,bytes=>report(loaded+bytes),true));
    }
    loaded+=part.size;
    report(loaded);
  }
  const result=await send('complete');
  onProgress({loaded:file.size,total:file.size,percent:100});
  return result;
}
