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
