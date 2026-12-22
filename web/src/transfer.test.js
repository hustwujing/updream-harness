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
