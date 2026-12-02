import {describe,expect,it} from 'vitest';
import {mergeTurnStateEvents,recordTurnStateEvent} from './turn-state';

describe('durable Turn state overlay',()=>{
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
