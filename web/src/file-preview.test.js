import {describe,it,expect} from 'vitest';
import {attachmentMime,mediaSource,previewKind,previewable} from './file-preview';

describe('layered image artifacts',()=>{
 it.each([
  ['layers.ora','image/openraster'],
  ['layers.psd','image/vnd.adobe.photoshop'],
  ['layers.tiff','image/tiff'],
 ])('keeps %s downloadable without an unsupported browser image preview',(name,mime)=>{
  expect(previewKind({name,mime})).toBe('');
  expect(previewable({name,mime})).toBe(false);
 });
 it('keeps the accompanying PNG preview available',()=>{
  expect(previewKind({name:'composite.png',mime:'image/png'})).toBe('image');
  expect(previewable({name:'composite.png',mime:'image/png'})).toBe(true);
 });
});

it('keeps media eligible for object storage after an HTTP fallback',()=>{
 const src='/app/api/artifacts/item?inline=true';
 expect(mediaSource(src)).toBe(src+'&direct=1');
 expect(mediaSource(mediaSource(src))).toBe(src+'&direct=1');
 expect(mediaSource('/app/api/project-files/item?inline=true')).toContain('direct=1');
 for(const url of ['blob:example','/app/api/artifacts/item','/other?inline=true','/file?proxy=1']){
  expect(mediaSource(url)).toBe(url);
 }
});

it('uses browser upload hints without treating an uploaded index as a published site',()=>{
 const sent=(name,mime)=>previewKind({source:'attachment',name,mime:attachmentMime({name,mime})});
 expect(sent('photo.PNG','application/octet-stream')).toBe('image');
 expect(sent('movie.mp4')).toBe('video');
 expect(sent('report.pdf')).toBe('pdf');
 expect(sent('readme.md')).toBe('text');
 expect(sent('index.html','text/html')).toBe('text');
 expect(sent('clip.wav','audio/wav')).toBe('audio');
 expect(sent('example.skill.zip','application/zip')).toBe('');
 expect(previewKind({name:'index.html',mime:'text/html'})).toBe('site');
 const path='/vela/api/threads/t/items/message_2/attachments/1?inline=true';
 expect(mediaSource(path)).toBe(path+'&direct=1');
 expect(mediaSource(path.replace('?inline=true','?preview=true'))).toBe(path.replace('?inline=true','?preview=true'));
});
