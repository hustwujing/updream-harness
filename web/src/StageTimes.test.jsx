import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it} from 'vitest';
import {StageTimes,elapsedUnion} from './HarnessRunDetails';

it('does not count overlapping models or jobs twice',()=>{
 expect(elapsedUnion([[5,12],[6,8],[8,15],[0,5],[20,25],[NaN,8]])).toBe(20);
 const html=renderToStaticMarkup(<StageTimes node={{type:'primary_harness',stage_ms:{queue:14,
  allocation:1200,checkpoint:3000,untrusted_phase:9000},stage_times_partial:true}}/>);
 expect(html).toContain('组装检查点');
 expect(html).not.toContain('untrusted_phase');
 expect(html).toContain('部分数据');
});
