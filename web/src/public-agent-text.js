const internalPreviewPattern=String.raw`https?:\/\/(?:localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|\[?::1\]?)(?::\d+)?(?:\/[^\s)\]}>"']*)?`;
export function internalPreviewUrl(value){
 try{const url=new URL(value);return ['localhost','0.0.0.0','::1'].includes(url.hostname)||url.hostname.startsWith('127.')}catch{return false}
}
export function publicAgentText(value){
 return String(value||'').replace(new RegExp(String.raw`!?\[([^\]]*)\]\(${internalPreviewPattern}\)`,'gi'),
  (_,label)=>`${label||'内部预览地址'}（请使用页面中的“打开预览”）`).replace(
   new RegExp(internalPreviewPattern,'gi'),'请使用页面中的“打开预览”');
}
