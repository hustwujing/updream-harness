import {describe,expect,it} from 'vitest';
import {checkAttachments,distinctAttachments} from './attachment-names';

const files=names=>names.map((name,index)=>new File([String(index)],name,{type:'image/png',lastModified:123}));
const names=files=>files.map(file=>file.name);

describe('attachment filenames',()=>{
 it('keeps the selected order, original bytes and metadata',async()=>{
  const original=files(Array(4).fill('image.png'));
  const result=distinctAttachments(original);
  expect(names(result)).toEqual(['image.png','image (2).png','image (3).png','image (4).png']);
  expect(result[0]).toBe(original[0]);
  expect(await Promise.all(result.map(f=>f.text()))).toEqual(['0','1','2','3']);
  expect(result.every(f=>f.type==='image/png'&&f.lastModified===123)).toBe(true);
 });
 it('reserves later explicit names and previously selected files',()=>{
  expect(names(distinctAttachments(files(['a.b.jpg','a.b (2).jpg','a.b.jpg']),['a.b.jpg'])))
   .toEqual(['a.b (3).jpg','a.b (2).jpg','a.b (4).jpg']);
 });
 it('matches server NFC handling and supports extensionless files',()=>{
  expect(names(distinctAttachments(files(['é.png','e\u0301.png','.env','.env','README','README']))))
   .toEqual(['é.png','e\u0301 (2).png','.env','.env (2)','README','README (2)']);
 });
 it('leaves room for the suffix within the filesystem byte limit',()=>{
  const name='图'.repeat(83)+'.png';
  const result=distinctAttachments(files([name,name]));
  expect(new TextEncoder().encode(result[1].name).length).toBeLessThanOrEqual(255);
  expect(result[1].name.endsWith(' (2).png')).toBe(true);
 });
});

it('accepts the exact batch limit and reports total size on overflow',()=>{
 const limits={count:64,bytes:512*1048576};
 const images=Array.from({length:60},()=>({size:8*1048576}));
 expect(checkAttachments([...images,{size:32*1048576}],limits)).toBe('');
 expect(checkAttachments([...images,{size:33*1048576}],limits)).toContain('513 MB，超过上限 512 MB');
 expect(checkAttachments([...images,{size:32*1048576+1}],limits)).toContain('字节');
});
