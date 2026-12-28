import {describe,expect,it} from 'vitest';
import {mergeTurnStateEvents,recordTurnStateEvent,shouldQueueNextTurn} from './turn-state';
import {environmentStageLabel} from './environment-stage';

describe('durable Turn state overlay',()=>{
 it('shows create reconciliation and clears the waiting label on terminal failure',()=>{
  const base=[{id:'turn',state:'RESTORING',execution_stage:'sandbox_wait'}];
  const reconciling=recordTurnStateEvent(new Map(),{turn_id:'turn',sequence:5,payload:{
   environment_phase:'reconciling_sandbox'}});
  expect(environmentStageLabel(mergeTurnStateEvents(base,reconciling)[0]))
   .toBe('正在确认沙箱创建结果');
  const failed=recordTurnStateEvent(reconciling,{turn_id:'turn',sequence:8,payload:{state:'FAILED'}});
  const turn=mergeTurnStateEvents(base,failed)[0];
  expect(turn.state).toBe('FAILED');
  expect(environmentStageLabel(turn)).toBe('');
 });

 it('advances preparation immediately and clears checkpoint state at RUNNING',()=>{
  const base=[{id:'turn',state:'STARTING',execution_stage:'environment_restore'}];
  let events=recordTurnStateEvent(new Map(),{turn_id:'turn',sequence:5,payload:{
   environment_phase:'restoring_checkpoint',environment_bytes_total:4802560}});
  expect(mergeTurnStateEvents(base,events)[0]).toMatchObject({
   environment_phase:'restoring_checkpoint',environment_bytes_total:4802560,
   execution_stage:'environment_restore'});
  events=recordTurnStateEvent(events,{turn_id:'turn',sequence:6,payload:{
   environment_phase:'materializing_project_files',environment_current:0,environment_total:0}});
  expect(mergeTurnStateEvents(base,events)[0].environment_phase)
   .toBe('materializing_project_files');
  events=recordTurnStateEvent(events,{turn_id:'turn',sequence:10,payload:{state:'RUNNING'}});
  const running=mergeTurnStateEvents(base,events)[0];
  expect(running).toMatchObject({state:'RUNNING',execution_stage:'harness'});
  expect(running).not.toHaveProperty('environment_phase');
  expect(running).not.toHaveProperty('environment_bytes_total');
 });

 it('ignores stale and duplicate event sequences',()=>{
  let events=recordTurnStateEvent(new Map(),{turn_id:'turn',sequence:10,
   payload:{state:'RUNNING'}});
  const unchanged=recordTurnStateEvent(events,{turn_id:'turn',sequence:5,
   payload:{environment_phase:'restoring_checkpoint'}});
  expect(unchanged).toBe(events);
  expect(mergeTurnStateEvents([{id:'turn',state:'STARTING'}],unchanged)[0].state)
   .toBe('RUNNING');
 });

 it('changes only the matching Turn and preserves unrelated fields',()=>{
  const turns=[{id:'first',state:'STARTING',model:'gpt'},{id:'second',state:'COMPLETED',
   title:'done'}];
  const events=recordTurnStateEvent(new Map(),{turn_id:'first',sequence:2,
   payload:{environment_phase:'configuring_runtime'}});
  const merged=mergeTurnStateEvents(turns,events);
  expect(merged[0]).toMatchObject({id:'first',model:'gpt',state:'STARTING',
   environment_phase:'configuring_runtime'});
  expect(merged[1]).toBe(turns[1]);
 });
});


describe('chat delivery while finishing a Turn',()=>{
 it.each(['DRAINING_INPUTS','CHECKPOINTING','CLEANING'])('queues during %s',state=>{
  expect(shouldQueueNextTurn({state})).toBe(true);
 });
 it.each(['QUEUED','RESTORING','STARTING','RUNNING','AWAITING_USER'])('still appends during %s',state=>{
  expect(shouldQueueNextTurn({state})).toBe(false);
 });
 it('preserves a terminal snapshot after losing the last SSE event',()=>{
  const events=recordTurnStateEvent(new Map(),{turn_id:'turn',sequence:4,payload:{state:'CHECKPOINTING'}});
  const turn={id:'turn',state:'COMPLETED'};
  expect(mergeTurnStateEvents([turn],events)[0]).toBe(turn);
 });
});

it('shows committed collection progress and never reopens a closing or terminal turn',()=>{
 const base={id:'turn',state:'RUNNING',execution_stage:'harness'};
 function apply(turn,payload){
  const events=recordTurnStateEvent(new Map(),{turn_id:'turn',sequence:12,payload});
  return mergeTurnStateEvents([turn],events)[0];
 }
 const saving=apply(base,{environment_phase:'saving_outputs',environment_current:4,environment_total:8});
 expect(shouldQueueNextTurn(saving)).toBe(true);
 expect(environmentStageLabel(saving)).toContain('保存成果 4/8');
 const snapshot={environment_phase:'saving_checkpoint',environment_bytes_current:1048576,environment_bytes_total:2097152};
 expect(environmentStageLabel(apply(saving,snapshot))).toMatch(/保存工作区.*1.*2/);
 const cleanup=apply(saving,{state:'CLEANING'});
 expect(environmentStageLabel(apply(cleanup,snapshot))).toBe('');
 expect(apply({...base,state:'COMPLETED'},snapshot).state).toBe('COMPLETED');
});
