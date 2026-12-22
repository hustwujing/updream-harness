import {describe,expect,it} from 'vitest';
import {preserveEqualRows,reuseSnapshotRows} from './polling-state';

describe('polling state',()=>{
 it('preserves the current reference for an unchanged server snapshot',()=>{
  const current=[{id:'a',latest_turn_state:'COMPLETED',updated_at:'now'}];
  expect(preserveEqualRows(current,[{...current[0]}])).toBe(current);
 });
 it('publishes a changed lifecycle snapshot',()=>{
  const current=[{id:'a',latest_turn_state:'RUNNING'}];
  const next=[{id:'a',latest_turn_state:'COMPLETED'}];
  expect(preserveEqualRows(current,next)).toBe(next);
 });
});

it('reuses unchanged transcript rows across progress updates and appends',()=>{
 const before=[{id:'old',summary:'hello'},{id:'active',payload:{response_characters:1}}];
 const next=structuredClone(before);
 expect(reuseSnapshotRows(before,next)).toBe(before);
 next[1].payload.response_characters++;
 next.push({id:'new'});
 const merged=reuseSnapshotRows(before,next);
 expect(merged).toEqual(next);
 expect(merged[0]).toBe(before[0]);
 expect(merged[1]).toBe(next[1]);
 expect(reuseSnapshotRows(merged,[])).toEqual([]);
});
