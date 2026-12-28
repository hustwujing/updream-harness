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

it('resets deltas between jobs and exposes growth, recovery checks and failed use',()=>{
 const round=(value,status='completed')=>({ordinary_input_tokens:value,output_tokens:1,status});
 const [t]=summarizeUsage([
  {turn_id:'t',type:'primary_harness',model_rounds:[round(20000),round(37000),round(9000,'failed')]},
  {turn_id:'t',type:'job',harness_view:true,model_rounds:[round(98000),round(98100)]},
  {turn_id:'t',type:'job',harness_view:true,model_rounds:[round(21000)]}]);
 expect(t).toMatchObject({childFirst:119000,growth:17000,growthAt:2,growthScope:'主任务',failedTokens:9001,drops:1});
 expect(usageHints(t).join(' ')).toContain('文件路径');
});
