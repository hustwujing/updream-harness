import {readFileSync,readdirSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {expect,it,vi,afterEach} from 'vitest';
import {exampleMediaUrl,examplePosterUrl,loadExampleFiles} from './example-media';
import manifest from './example-assets/files.json';
import examples from './van-gogh-examples.json';

const limits={count:8,bytes:10*1024*1024};
afterEach(()=>vi.unstubAllGlobals());

it('ships exactly the referenced files and verifies the release file inventory',()=>{
 const used=new Set(examples.flatMap(row=>row.demo?[...row.files,row.demo]:row.files));
 expect(used).toEqual(new Set(Object.keys(manifest)));
 const root=new URL('./example-assets/',import.meta.url);
 expect(readdirSync(root).sort()).toEqual([...used,'files.json','posters'].sort());
 for(const name of used){
  const bytes=readFileSync(new URL(name,root));
  expect(bytes.length).toBe(manifest[name].size);
  expect(createHash('sha256').update(bytes).digest('hex')).toBe(manifest[name].sha256);
  expect(exampleMediaUrl(name)).toBeTruthy();
  if(name.endsWith('.mp4'))expect(examplePosterUrl(name)).toBeTruthy();
 }
});

it('refuses unknown, conflicting and oversized inputs before fetching anything',async()=>{
 const get=vi.fn();
 vi.stubGlobal('fetch',get);
 for(const [names,existing,cap] of [[['../config'],[],limits],[['left.png'],[{name:'left.png',size:5}],limits],
  [['left.png','right.png'],[],{count:1,bytes:1e8}],[['left.png'],[],{count:10,bytes:1}]]){
  await expect(loadExampleFiles(names,existing,cap)).rejects.toMatchObject({publicMessage:expect.any(String)});
 }
 expect(get).not.toHaveBeenCalled();
});

it('rejects corrupt bytes even at the expected size',async()=>{
 vi.stubGlobal('fetch',async()=>new Response(new Uint8Array(manifest['left.png'].size)));
 await expect(loadExampleFiles(['left.png'],[],limits)).rejects.toThrow('example_attachment_unavailable');
});
