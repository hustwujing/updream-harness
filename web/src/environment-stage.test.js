import {describe,expect,it} from 'vitest';
import {environmentStageLabel,preModelStageLabel,queuedStageLabel} from './environment-stage';

describe('environment stage detail',()=>{
 it('shows checkpoint bytes and managed file progress',()=>{
  expect(environmentStageLabel({execution_stage:'environment_restore',
   environment_phase:'restoring_checkpoint',environment_bytes_total:957818880}))
   .toBe('恢复 Checkpoint · 913.4 MiB');
  expect(environmentStageLabel({execution_stage:'environment_restore',
   environment_phase:'materializing_project_files',environment_current:12,
   environment_total:32,environment_bytes_current:128*1024*1024,
   environment_bytes_total:438*1024*1024}))
   .toBe('准备项目文件 12/32 · 128.0 MiB/438.0 MiB');
  expect(environmentStageLabel({execution_stage:'environment_restore',
   environment_phase:'updating_project_files',environment_current:1,
   environment_total:1,environment_bytes_current:8*1024*1024,
   environment_bytes_total:8*1024*1024}))
   .toBe('更新项目文件 1/1 · 8.0 MiB/8.0 MiB');
  expect(environmentStageLabel({execution_stage:'environment_restore',
   environment_phase:'mounting_project_files',environment_current:1,
   environment_total:3,environment_bytes_current:1024,
   environment_bytes_total:4096}))
   .toBe('挂载按需项目文件 1/3 · 1.0 KiB/4.0 KiB');
  expect(environmentStageLabel({execution_stage:'environment_restore',
   environment_phase:'restoring_user_skills',environment_current:3,
   environment_total:5,environment_bytes_current:1024,
   environment_bytes_total:2048}))
   .toBe('恢复个人 Skill 3/5 · 1.0 KiB/2.0 KiB');
 });
 it('does not override non-environment stages',()=>{
  expect(environmentStageLabel({execution_stage:'harness',
   environment_phase:'starting_harness'})).toBe('');
 });
 it('distinguishes thread serialization from ordinary queueing',()=>{
  expect(queuedStageLabel({id:'next',execution_stage:'queued'},
   {id:'active',execution_stage:'harness'})).toBe('等待前一轮完成');
  expect(queuedStageLabel({id:'only',execution_stage:'queued'},
   {id:'only',execution_stage:'queued'})).toBe('等待调度');
  expect(queuedStageLabel({id:'run',execution_stage:'harness'},null)).toBe('');
 });
 it('uses factual preparation before the first model characters',()=>{
  expect(preModelStageLabel({state:'RESTORING',execution_stage:'sandbox_wait',
   environment_phase:'retiring_sandbox'})).toBe('等待旧沙箱回收');
  expect(preModelStageLabel({state:'RESTORING',execution_stage:'sandbox_wait',
   environment_phase:'allocating_sandbox'})).toBe('领取并启动沙箱');
  expect(preModelStageLabel({state:'STARTING',execution_stage:'environment_restore',
   environment_phase:'configuring_runtime'})).toBe('准备 Runtime');
  expect(preModelStageLabel({state:'RUNNING',execution_stage:'harness'}))
   .toBe('等待模型响应');
 });
});

it('distinguishes queue constraints without guessing from elapsed time',()=>{
 const turn={id:'active',state:'QUEUED',execution_stage:'queued',queue_owner_limit:3};
 for(const [queue_reason,label] of Object.entries({
  owner_limit:'等待其他会话完成（并发上限 3）',global_limit:'平台繁忙，等待执行名额',
  sandbox_capacity:'等待沙箱资源',previous_turn:'等待前一轮完成',dispatch:'等待调度',
  cleanup:'等待旧沙箱回收',paused:'等待会话恢复'
 }))expect(preModelStageLabel({...turn,queue_reason},turn)).toBe(label);
 expect(queuedStageLabel({...turn,queue_reason:'owner_limit',admitted_at:'2026-12-29T00:01:00Z'})).toBe('已调度，准备启动');
 expect(queuedStageLabel({...turn,state:'RUNNING',execution_stage:'harness',queue_reason:'owner_limit'})).toBe('');
});
