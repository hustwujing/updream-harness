import {describe, expect, it} from 'vitest';
import {parametersFor} from './MediaModelChoice';

describe('video model switch', () => {
  it('converts HappyWan defaults before selecting PixVerse V7', () => {
    expect(parametersFor('pixverse-v7', {generation_mode: 'first_frame', parameters: {
      prompt: 'animate', duration: -1, resolution: '1080p', aspect_ratio: 'adaptive',
      output_format: 'mp4', watermark: false}})).toEqual({
      prompt: 'animate', duration: 5, resolution: '1080p', watermark: false});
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
