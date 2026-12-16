import {describe, expect, it} from 'vitest';
import {parametersFor,modelRestriction} from './MediaModelChoice';

describe('video model switch', () => {
  const seedance={model:'sed2',available:true,supported_generation_modes:['edit_video','first_frame'],parameter_schema:{
    required:['prompt'],optional:{duration:'integer',resolution:['720p','1080p'],aspect_ratio:['adaptive'],generate_audio:'boolean'},
    limits:{max_reference_video_duration_seconds:15,max_total_reference_video_duration_seconds:15},
    generation_modes:{edit_video:{fixed_parameters:{duration:-1,aspect_ratio:'adaptive'}}}}};
  it('explains why the current long video edit cannot use another model',()=>{
    const draft={generation_mode:'edit_video',references:[{role:'reference_video',duration_seconds:33.32}]};
    expect(modelRestriction(seedance,draft)).toContain('最长 15 秒，当前 33.32 秒');
    expect(modelRestriction({model:'pixverse-v7',supported_generation_modes:['text_to_video']},draft)).toBe('不支持视频编辑');
    expect(modelRestriction(seedance,{...draft,references:[{role:'reference_video',duration_seconds:10}]})).toBe('');
    expect(modelRestriction(seedance,{...draft,references:[{role:'reference_video',duration_seconds:10},{role:'reference_video',duration_seconds:10}]})).toContain('总时长最多 15 秒');
  });
  it('takes compatible registered models and their parameters from the catalog',()=>{
    expect(modelRestriction({model:'future-video-model',supported_generation_modes:['edit_video']},{generation_mode:'edit_video'})).toBe('');
    expect(parametersFor('sed2',{generation_mode:'edit_video',parameters:{prompt:'edit fixture',duration:-1,
      resolution:'1080p',aspect_ratio:'adaptive',output_format:'mp4',watermark:false}},seedance)).toEqual({
      prompt:'edit fixture',duration:-1,resolution:'1080p',aspect_ratio:'adaptive'});
  });
  it('converts HappyWan defaults before selecting PixVerse V7', () => {
    expect(parametersFor('pixverse-v7', {generation_mode: 'first_frame', parameters: {
      prompt: 'animate', duration: -1, resolution: '1080p', aspect_ratio: 'adaptive',
      output_format: 'mp4', watermark: false}})).toEqual({
      prompt: 'animate', duration: 5, resolution: '1080p'});
    expect(parametersFor('pixverse-v7', {generation_mode: 'text_to_video', parameters: {
      prompt: 'animate', duration: -1, resolution: '720p', aspect_ratio: 'adaptive'}})).toEqual({
      prompt: 'animate', duration: 5, resolution: '720p', aspect_ratio: '16:9'});
  });
  it('restores a compatible ratio and resolution for HappyWan', () => {
    expect(parametersFor('happywan', {generation_mode: 'multimodal_reference', parameters: {
      prompt: 'scene', duration: 5, resolution: '2k', aspect_ratio: 'auto', seed: 4}})).toEqual({
      prompt: 'scene', duration: 5, resolution: '1080p', aspect_ratio: 'adaptive'});
  });
});
