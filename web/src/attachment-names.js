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
