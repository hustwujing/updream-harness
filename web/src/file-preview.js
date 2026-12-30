const extension=value=>String(value?.name||'').split('.').at(-1)?.toLowerCase()||'';

// Some browsers and folder imports send an empty or generic MIME type.
const attachmentTypes={
 png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',gif:'image/gif',svg:'image/svg+xml',
 webp:'image/webp',avif:'image/avif',bmp:'image/bmp',mp4:'video/mp4',webm:'video/webm',
 mov:'video/quicktime',mp3:'audio/mpeg',wav:'audio/wav',m4a:'audio/mp4',ogg:'audio/ogg',
 flac:'audio/flac',txt:'text/plain',md:'text/markdown',csv:'text/csv',json:'text/plain',
 html:'text/plain',htm:'text/plain'
};
export function attachmentMime(file){
 const mime=String(file.mime||'').split(';')[0].trim().toLowerCase();
 if(['text/html','application/xhtml+xml','application/json'].includes(mime))return 'text/plain';
 if(mime&&mime!=='application/octet-stream')return mime;
 const ext=extension(file);
 return Object.hasOwn(attachmentTypes,ext)?attachmentTypes[ext]:'application/octet-stream';
}

export function previewKind(value){
 const mime=String(value?.mime||'').toLowerCase(),ext=extension(value);
 if(value?.source!=='attachment'&&(mime==='text/html'||ext==='html'||ext==='htm')&&String(value?.name||'').toLowerCase().endsWith('index.html'))return 'site';
 if(mime==='application/pdf'||ext==='pdf')return 'pdf';
 if(mime.includes('presentation')||mime==='application/vnd.ms-powerpoint'||['ppt','pptx'].includes(ext))return 'presentation';
 if(mime.includes('wordprocessingml')||mime==='application/msword'||['doc','docx'].includes(ext))return ext==='doc'?'unsupported':'document';
 if(mime.includes('spreadsheetml')||mime==='application/vnd.ms-excel'||['xls','xlsx'].includes(ext))return 'spreadsheet';
 if(['image/openraster','image/vnd.adobe.photoshop','image/tiff'].includes(mime))return '';
 if(mime.startsWith('image/'))return 'image';
 if(mime.startsWith('video/'))return 'video';
 if(mime.startsWith('audio/'))return 'audio';
 if(mime==='model/gltf-binary'||ext==='glb')return 'model3d';
 if(mime.startsWith('text/'))return 'text';
 return '';
}

export const previewable=value=>Boolean(previewKind(value));

// Only native media tags can follow cross-origin storage redirects without CORS.
// A Service Worker retry can lose the original Sec-Fetch-Dest header.
export function mediaSource(url){
 return /\/api\/(?:(?:artifacts|project-files)\/[a-zA-Z0-9_-]+|threads\/[a-zA-Z0-9_-]+\/items\/[a-zA-Z0-9_-]+\/attachments\/\d+)\?inline=true$/.test(url)
   ? url+'&direct=1' : url;
}
