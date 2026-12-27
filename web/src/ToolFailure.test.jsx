import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect, it} from 'vitest';
import ToolFailure, {failureDetail, laterSuccessfulCommands} from './ToolFailure';

const failure = {id:'a', turn_id:'t', type:'tool', status:'failed', payload:{result:{
  command:'python - <<PY\nprint(123)\nPY',exitCode:1,
  aggregatedOutput:'{"detail":"request_invalid"}\nTraceback (most recent call last):\nprivate'}}};

it('shows the structured rejection before the wrapper traceback and collapses the command',()=>{
  const html=renderToStaticMarkup(<ToolFailure item={failure}/>);
  expect(html).toMatch(/参数校验未通过.*<details>.*request_invalid.*退出码 1.*<pre>python/s);
  expect(html).not.toContain('private');
});

it('uses only known diagnostic codes and masks sensitive command arguments',()=>{
  for(const [code,label] of [['job_child_network_denied','访问'],['job_incompatible_runtime_requirements','依赖']]){
    const item={payload:{result:{aggregatedOutput:JSON.stringify({detail:code,hint:'private'}),command:'curl -H "Authorization: private"'}}};
    expect(failureDetail(item).reason).toContain(label);
    expect(renderToStaticMarkup(<ToolFailure item={item}/>)).not.toContain('private');
  }
  expect(failureDetail({payload:{result:{exitCode:35,command:'curl',aggregatedOutput:'private'}}}).reason).toBe('命令执行失败');
});

it('requires a later successful exit of the same command in the same turn',()=>{
  const success={...failure,id:'b',status:'completed',payload:{result:{command:failure.payload.result.command,exitCode:0}}};
  expect(laterSuccessfulCommands([failure,success]).has('a')).toBe(true);
  for(const rows of [[success,failure],[failure,{...success,turn_id:'other'}],
    [failure,{...success,payload:{result:{command:'other',exitCode:0}}}],[failure,{...success,payload:failure.payload}]]){
    expect(laterSuccessfulCommands(rows).size).toBe(0);
  }
});

it('never renders sensitive command data or output from a truncated failure',()=>{
 const item={...failure,payload:{result:{
  command:'curl -H "Authorization: Bearer private-marker" https://example.invalid',
  exitCode:1,aggregatedOutput:'{"detail":"request_invalid"}\n'+'x'.repeat(70000)+' token=private-marker'}}};
 const html=renderToStaticMarkup(<ToolFailure item={item}/>);
 expect(html).not.toContain('private-marker');
 expect(html.length).toBeLessThan(2048);
 expect(html).toContain('退出码 1');
});

it('keeps uncertainty and the request reference without echoing arbitrary tool text',()=>{
 const payload={error_code:'tool_receipt_invalid',tool_outcome_unknown:true,tool_request_id:'c'.repeat(32),
   result:{exit_code:1,stderr:'secret marker'}};
 const html=renderToStaticMarkup(<ToolFailure item={{payload}}/>);
 expect(html).toContain('请勿重复提交');
 expect(html).toContain('c'.repeat(32));
 expect(html).not.toContain('secret marker');
 expect(failureDetail({payload:{result:{stderr:'{"error":{"code":"file_source_missing"}}'}}}).reason).toContain('源文件');
});
