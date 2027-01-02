import {sha256} from 'js-sha256';
import files from './example-assets/files.json';
import {checkAttachments} from './attachment-names';

const media=import.meta.glob('./example-assets/*.{jpg,png,mp4,mp3}',{eager:true,query:'?url&no-inline',import:'default'});
const posters=import.meta.glob('./example-assets/posters/*.jpg',{eager:true,query:'?url&no-inline',import:'default'});
const mime={jpg:'image/jpeg',png:'image/png',mp4:'video/mp4',mp3:'audio/mpeg'};
export const exampleMediaUrl=name=>media['./example-assets/'+name];
export const examplePosterUrl=name=>posters['./example-assets/posters/'+name+'.jpg'];

function reject(publicMessage){
 throw Object.assign(new Error('example_attachment_unavailable'),{publicMessage});
}

export async function loadExampleFiles(names,existing,limits,signal){
 const selected=names.map(name=>{
  if(!Object.hasOwn(files,name)||!exampleMediaUrl(name))reject('示例素材不可用，请刷新页面。');
  if(existing.some(file=>file.name.normalize('NFC')===name)){
   reject('草稿中已有同名附件，请先移除或重命名该附件。');
  }
  return files[name];
 });
 const error=checkAttachments([...existing,...selected],limits);
 if(error)reject(error);
 return Promise.all(names.map(async(name,i)=>{
  const response=await fetch(exampleMediaUrl(name),{signal});
  if(!response.ok)reject('示例素材未能加载，请重试。');
  const data=await response.arrayBuffer();
  if(data.byteLength!==selected[i].size||sha256(data)!==selected[i].sha256){
   reject('示例文件不完整，请刷新页面后重试。');
  }
  return new File([data],name,{type:mime[name.split('.').pop()]});
 }));
}
