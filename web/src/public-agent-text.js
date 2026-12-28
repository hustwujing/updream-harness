const internalPreviewPattern=String.raw`https?:\/\/(?:localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|\[?::1\]?)(?::\d+)?(?:\/[^\s)\]}>"']*)?`;
export function internalPreviewUrl(value){
 try{const url=new URL(value);return ['localhost','0.0.0.0','::1'].includes(url.hostname)||url.hostname.startsWith('127.')}catch{return false}
}
// Search references use private-use delimiters. The transcript has no URL
// lookup for these IDs. Strip only the envelope, including a split stream tail.
export function withoutCitationMarkers(value){
 const text=String(value||'');
 if(!text.includes('\ue200'))return text;
 return text.replace(/\ue200cite(?:\ue202[\w.-]+)+\ue201/g,'')
  .replace(/\ue200(?:c(?:i(?:t(?:e(?:\ue202[\w.-]*)*)?)?)?)?$/,'');
}

export function publicAgentText(value){
 return withoutCitationMarkers(value).replace(new RegExp(String.raw`!?\[([^\]]*)\]\(${internalPreviewPattern}\)`,'gi'),
  (_,label)=>`${label||'内部预览地址'}（请使用页面中的“打开预览”）`).replace(
   new RegExp(internalPreviewPattern,'gi'),'请使用页面中的“打开预览”');
}
