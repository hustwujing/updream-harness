import {describe,expect,it} from 'vitest';
import {preserveEqualRows} from './polling-state';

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
