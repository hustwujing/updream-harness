import {test,expect,vi} from 'vitest';
import {transfer} from './transfer';

test('resume skips committed parts and falls back when direct PUT is refused',async()=>{
 const urls=[];
 vi.stubGlobal('XMLHttpRequest',class {
   upload={};
   open(method,url){this.method=method;urls.push(url)}
   send(){this.status=this.method==='PUT'?403:200;this.onload()}
 });
 try{
   const file=new Blob(['abcdef']);file.name='test.txt';
   const api=async path=>path.includes('prepare')?{done:[1],urls:{2:'https://test.invalid'},part_size:2}:{ok:true};
   expect(await transfer(file,()=>{},'',api,null,x=>x)).toEqual({ok:true});
   expect(urls).toHaveLength(3);
   expect(urls[1]).toContain('number=2');
   expect(urls[2]).toContain('number=3');
 }finally{vi.unstubAllGlobals()}
});


function file(size){
 return Object.assign(new Blob([new Uint8Array(size)]),{name:'renamed.bin'});
}

test.each([24,1048576])('reuses %i bytes without sending a payload or mutating the receipt',async size=>{
 const result={name:'renamed.bin',size};
 const progress=vi.fn(),fallback=vi.fn();
 const api=vi.fn().mockResolvedValueOnce({reusable:true}).mockResolvedValueOnce(result);
 expect(await transfer(file(size),progress,'thread',api,fallback)).toBe(result);
 expect(api.mock.calls.map(([url])=>url.split('?')[0])).toEqual(['uploads/prepare','uploads/complete']);
 for(const [url,options] of api.mock.calls){
  const params=new URLSearchParams(url.split('?')[1]);
  expect(params.get('thread_id')).toBe('thread');
  expect(params.get('reuse')).toBe('1');
  expect(params.get('size')).toBe(String(size));
  expect(options.body).toBeUndefined();
 }
 expect(progress).toHaveBeenCalledWith({loaded:size,total:size,percent:100,reused:true});
 expect(fallback).not.toHaveBeenCalled();
 expect(result).not.toHaveProperty('reused');
});

test('resumes ordinary multipart without the reuse flag after an expired hit',async()=>{
 const session={part_size:1048576,done:[1],urls:{}};
 const api=vi.fn().mockResolvedValueOnce({reusable:true}).mockResolvedValueOnce({reusable:false})
  .mockResolvedValueOnce(session).mockResolvedValueOnce({name:'renamed.bin'});
 await transfer(file(1048576),vi.fn(),'',api,vi.fn());
 expect(api.mock.calls).toHaveLength(4);
 for(const [url] of api.mock.calls.slice(2))expect(url).not.toContain('reuse=');
});

test('uses the regular body upload for a small miss',async()=>{
 const fallback=vi.fn().mockResolvedValue('uploaded');
 expect(await transfer(file(20),vi.fn(),'',async()=>({fallback:true}),fallback)).toBe('uploaded');
 expect(fallback).toHaveBeenCalledTimes(1);
});
