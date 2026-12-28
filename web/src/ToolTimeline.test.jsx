import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it} from 'vitest';
import ToolTimeline,{toolSummary} from './ToolTimeline';
import {failureDetail} from './ToolFailure';

it('separates measured time from missing timing and counts only repeat failures',()=>{
 const activities=[
  {type:'tool',status:'completed',payload:{tool_duration_ms:200,tool_operation:'media'}},
  {type:'plan',status:'completed',payload:{tool_duration_ms:200}},
  {kind:'tool',status:'failed',payload:{tool_duration_ms:50,tool_operation:'not-public',tool_failure_streak:2}},
  {kind:'tool',status:'failed',payload:{tool_duration_ms:-1}},
 ];
 const result=toolSummary(activities);
 expect(result).toMatchObject({total:250,failed:2,failedTime:50,repeats:1,timed:2});
 expect(result.rows.map(x=>x.name)).toEqual(['sandbox-media','原生工具','原生工具']);
 expect(failureDetail(activities[2]).reason).toContain('连续失败 2 次');
 expect(renderToStaticMarkup(<ToolTimeline activities={activities}/>)).toContain('3 次');
});

it('does not discard uncertainty and request ID for a pending batch',()=>{
 const payload={error_code:'media_batch_delivery_pending',tool_request_id:'a'.repeat(32),tool_outcome_unknown:true};
 expect(failureDetail({payload})).toMatchObject({requestId:'a'.repeat(32),reason:expect.stringContaining('请勿重复提交')});
});

it('treats repeated identical output as a hint, not an execution failure',()=>{
 const a=[{type:'tool',status:'completed',payload:{tool_repeated:true,tool_unchanged_repeats:2}}];
 expect(toolSummary(a)).toMatchObject({same:1,unchanged:1,failed:0});
 expect(renderToStaticMarkup(<ToolTimeline activities={a}/>)).toContain('建议检查进展');
});
