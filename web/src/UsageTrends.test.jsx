import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it} from 'vitest';
import UsageTrends,{summarizeUsage,usageHints} from './UsageTrends';

it('counts primary and child once and separates cached input from output',()=>{
 const primary={turn_id:'a',type:'primary_harness',started_at:'2026-12-12',token_usage:{ordinary_input_tokens:20000,cache_read_input_tokens:70000,output_tokens:10000},
  model_rounds:[{status:'completed',ordinary_input_tokens:20000,cache_read_input_tokens:70000,output_tokens:10000}]};
 const nodes=[primary,{...primary,type:'user_turn'},{...primary,type:'job',harness_view:true,
   token_usage:{cache_read_input_tokens:900000},model_rounds:[{status:'failed'}]}];
 const [turn]=summarizeUsage(nodes);
 expect(turn).toMatchObject({main:100000,child:900000,total:1000000,peak:90000,cache:970000,input:990000,failed:1});
 expect(usageHints(turn)).toHaveLength(4);
 const html=renderToStaticMarkup(<UsageTrends turnId="a" nodes={nodes} partial/>);
 expect(html).toContain('部分数据');
 expect(html).toContain('98.0%');
 expect(html).toContain('1,000,000');
});
