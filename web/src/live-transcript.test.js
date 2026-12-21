import {describe,expect,it} from 'vitest';

import {jobWaitCounts,groupTranscriptItems,applyModelCharacterProgress,mergeLiveTranscript,mergeModelCharacterProgress,
 recordLiveTranscript,recordModelCharacterProgress} from './live-transcript';


describe('live transcript overlay',()=>{
 it('deduplicates Runtime sequences and reconciles a newer durable snapshot',()=>{
  const durable={id:'message',type:'agent_message',status:'in_progress',summary:'A',
   payload:{_execution_id:'execution',_runtime_sequence:1}};
  let overlays=recordLiveTranscript(new Map(),{execution_id:'execution',item_id:'message',parts:[
   {sequence:2,text:'B'},{sequence:3,text:'C'}]});
  let merged=mergeLiveTranscript([durable],overlays);overlays=merged.overlays;
  expect(merged.items[0].summary).toBe('ABC');

  overlays=recordLiveTranscript(overlays,{execution_id:'execution',item_id:'message',parts:[
   {sequence:3,text:'C'},{sequence:4,text:'D'}]});
  merged=mergeLiveTranscript(merged.items,overlays);overlays=merged.overlays;
  expect(merged.items[0].summary).toBe('ABCD');

  merged=mergeLiveTranscript([{...durable,summary:'ABC',
   payload:{...durable.payload,_runtime_sequence:3}}],overlays);
  expect(merged.items[0].summary).toBe('ABCD');
  expect([...merged.overlays.get('item:message').keys()]).toEqual([4]);
 });

 it('never appends a later agent segment to an earlier item in the same execution',()=>{
  const items=[
   {id:'before-tool',type:'agent_message',summary:'before',payload:{
    _execution_id:'execution',_runtime_sequence:5}},
   {id:'after-tool',type:'agent_message',summary:'after',payload:{
    _execution_id:'execution',_runtime_sequence:8}},
  ];
  const overlays=recordLiveTranscript(new Map(),{execution_id:'execution',
   item_id:'after-tool',parts:[{sequence:9,text:'-nine'},{sequence:10,text:'-ten'}]});
  const merged=mergeLiveTranscript(items,overlays).items;
  expect(merged[0].summary).toBe('before');
  expect(merged[1].summary).toBe('after-nine-ten');
 });

 it('monotonically overlays content-free model character progress',()=>{
  const items=[{id:'model',payload:{model_request_id:'request',output_characters:3,
   response_characters:9}},{id:'other',payload:{}}];
  const advanced=applyModelCharacterProgress(items,{model_request_id:'request',
   output_characters:5,response_characters:22});
  expect(advanced[0].payload).toMatchObject({output_characters:5,response_characters:22});
  const stale=applyModelCharacterProgress(advanced,{model_request_id:'request',
   output_characters:4,response_characters:18});
  expect(stale[0].payload).toMatchObject({output_characters:5,response_characters:22});
  expect(stale[1]).toBe(items[1]);
 });

 it('keeps live model totals across an older durable refresh',()=>{
  let overlays=recordModelCharacterProgress(new Map(),{model_request_id:'request',
   output_characters:8,response_characters:30});
  let merged=mergeModelCharacterProgress([{id:'model',payload:{model_request_id:'request',
   output_characters:4,response_characters:12}}],overlays);overlays=merged.overlays;
  expect(merged.items[0].payload.response_characters).toBe(30);
  expect(overlays.has('request')).toBe(true);
  merged=mergeModelCharacterProgress([{id:'model',payload:{model_request_id:'request',
   output_characters:8,response_characters:30}}],overlays);
  expect(merged.overlays.has('request')).toBe(false);
 });
});


describe('parallel child steps in chat',()=>{
 it('keeps one section per origin Turn across 30 alternating segments',()=>{
  const items=Array.from({length:30},(_,i)=>({turn_id:i%2?'b':'a',sequence:i+1,type:'plan'}));
  const groups=groupTranscriptItems(items);
  expect(groups.map(g=>g.turnId)).toEqual(['a','b']);
  for(const group of groups)expect(group.items).toEqual(items.filter(i=>i.turn_id===group.turnId));
  expect(groupTranscriptItems([...items,{turn_id:'c',sequence:31},{turn_id:'a',sequence:32}])
   .map(g=>g.items.length)).toEqual([16,15,1]);
  expect(groupTranscriptItems([])).toEqual([]);
 });
});


describe('job wait counts',()=>{
 it('separates unclaimed work from dispatched video generation',()=>{
  const remaining_jobs=Array.from({length:8},(_,i)=>({state:i<4?'CREATED':'WAITING_EXTERNAL'}));
  expect(jobWaitCounts({progress:{total:8,terminal:0},remaining_jobs}))
   .toEqual({executing:4,queued:4,capacity:0});
 });
 it('does not double count paused, terminal or capacity waits',()=>{
  const progress={total:8,terminal:3,paused:1,capacity_waiting:1};
  expect(jobWaitCounts({progress,remaining_jobs:[{state:'QUEUED'},{state:'CREATED'}]}))
   .toEqual({executing:1,queued:2,capacity:1});
  expect(jobWaitCounts({progress:{total:1,terminal:1},remaining_jobs:[{state:'QUEUED'}]}))
   .toEqual({executing:0,queued:0,capacity:0});
 });
});
