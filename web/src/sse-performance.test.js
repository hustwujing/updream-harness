import {afterEach,expect,it,vi} from 'vitest';
import {frameBatch,streamTiming} from './conversation-performance';
import {coversTextDelta} from './live-transcript';

afterEach(()=>{
 vi.unstubAllGlobals();
 vi.useRealTimers();
 performance.clearMeasures();
});

it('only skips a durable read for the exact rendered item, range and content',()=>{
 const items=[{id:'m',turn_id:'t',type:'agent_message',payload:{_runtime_sequence:4,_live_sequence:6}}];
 const overlays=new Map([['item:m',new Map([[5,'甲'],[6,'乙']])]]);
 const value={item_id:'m',sequence_start:5,sequence_end:6,text:'甲乙'};
 expect(coversTextDelta(items,overlays,'t',value)).toBe(true);
 expect(coversTextDelta(items,overlays,'other',value)).toBe(false);
 for(const delta of [{item_id:'x'},{sequence_start:6},{sequence_end:8},{text:'甲'}])
  expect(coversTextDelta(items,overlays,'t',{...value,...delta})).toBe(false);
 expect(coversTextDelta(items,new Map(),'t',value)).toBe(false);
 expect(coversTextDelta([],overlays,'t',value)).toBe(false);
});

it('coalesces a burst and cancels work on conversation change even with suspended frames',()=>{
 vi.useFakeTimers();
 let run;
 vi.stubGlobal('requestAnimationFrame',fn=>{run=fn;return 1});
 vi.stubGlobal('cancelAnimationFrame',vi.fn());
 const flush=vi.fn(),batch=frameBatch(flush);
 for(let i=0;i<100;i++)batch.schedule();
 run();vi.advanceTimersByTime(125);
 expect(flush).toHaveBeenCalledTimes(1);
 batch.schedule();vi.advanceTimersByTime(125);
 expect(flush).toHaveBeenCalledTimes(2);
 batch.schedule();batch.cancel();run();vi.advanceTimersByTime(125);
 expect(flush).toHaveBeenCalledTimes(2);
});

it('keeps timing data bounded and counts a recovered disconnection only once',()=>{
 const meter=streamTiming();
 meter.open();meter.text();meter.error();meter.error();meter.open();
 for(let i=0;i<250;i++)meter.text();
 expect(meter.summary().reconnections).toBe(1);
 expect(performance.getEntriesByName('conversation.sse.text-gap').length).toBeLessThanOrEqual(100);
 expect(performance.getEntriesByName('conversation.sse.first-text')).toHaveLength(1);
});
