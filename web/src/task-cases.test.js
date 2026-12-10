import {describe,expect,it} from 'vitest';
import cases from './task-cases.json';

const complexIds=[
 'vertical-product-film','first-last-frame-story','video-edit-extend-chain',
 'multimodal-brand-film','bilingual-video-localization','podcast-to-social-video',
 'technical-explainer-video','social-campaign-variants',
];

describe('task media examples',()=>{
 it('keeps unique valid cases and exposes every complex media workflow',()=>{
  expect(new Set(cases.map(value=>value.id)).size).toBe(cases.length);
  expect(complexIds.every(id=>cases.some(value=>value.id===id))).toBe(true);
  for(const value of cases){
   expect(value.title.trim()).not.toBe('');
   expect(value.input.trim().length).toBeGreaterThan(20);
   expect(Array.isArray(value.files)).toBe(true);
  }
  const completion=cases.find(value=>value.id==='completion-contract-drill');
  expect(completion.deliverables).toEqual(['completion-proof.json']);
  expect(completion.input).toContain('sandbox-task continue');
  expect(completion.input).toContain('sandbox-task complete');
 });
});
