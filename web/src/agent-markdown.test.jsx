import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {describe,expect,it} from 'vitest';

import AgentMarkdown,{publicAgentText} from './AgentMarkdown';

describe('agent markdown public URL boundary',()=>{
 it('replaces raw and markdown localhost preview links',()=>{
  const text='打开 http://127.0.0.1:4173/ 或 [本地预览](http://localhost:4173/app)';
  const sanitized=publicAgentText(text);
  expect(sanitized).not.toMatch(/127\.0\.0\.1|localhost/);
  const html=renderToStaticMarkup(<AgentMarkdown text={text} artifacts={[]} files={[]} onPreview={()=>{}}/>);
  expect(html).not.toMatch(/127\.0\.0\.1|localhost|href=/);
  expect(html).toContain('请使用页面中的“打开预览”');
 });
});

describe('unresolved search references',()=>{
 const marker='\ue200cite\ue202turn632061search3\ue202turn396290search10\ue201';
 it('hides all partial stream prefixes and restores subsequent prose',()=>{
  for(let end=1;end<=marker.length;end++){
   expect(publicAgentText('正文。'+marker.slice(0,end))).toBe('正文。');
  }
  expect(publicAgentText('正文。'+marker+marker+'下一段。')).toBe('正文。下一段。');
 });
 it('preserves literal words, links, code, and unrelated private-use text',()=>{
  const text='cite `turn632061search3` [官网](https://example.org/turn1view0) \ue200custom\ue201';
  expect(publicAgentText(text)).toBe(text);
  const html=renderToStaticMarkup(<AgentMarkdown text={'说明'+marker+'。[来源](https://example.org/)'} artifacts={[]} files={[]}/>);
  expect(html).not.toMatch(/cite|turn632061search3|turn396290search10/);
  expect(html).toContain('说明。');
  expect(html).toContain('href="https://example.org/"');
 });
});
