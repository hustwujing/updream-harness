import React, {useEffect, useState} from 'react';
import {getMediaCatalog, updateMediaDraft} from './api';

const choices = new Set(['happywan', 'pixverse-v7']);

export function parametersFor(model, draft) {
  const source = draft.parameters || {};
  if (model === 'pixverse-v7') {
    const values = {duration: source.duration === -1 ? 5 : source.duration ?? 5,
      resolution: source.resolution === '2K' ? '2k' : source.resolution ?? '720p',
      ...(source.prompt !== undefined ? {prompt: source.prompt} : {}),
      ...(source.generate_audio !== undefined ? {generate_audio: source.generate_audio} : {}),
      ...(source.watermark !== undefined ? {watermark: source.watermark} : {})};
    if (draft.generation_mode !== 'first_frame')
      values.aspect_ratio = ['adaptive', 'auto'].includes(source.aspect_ratio) ? '16:9' : source.aspect_ratio ?? '16:9';
    return values;
  }
  const {seed, ...rest} = source;
  const ratio = rest.aspect_ratio === 'auto' ? 'adaptive' : rest.aspect_ratio;
  return {...rest, duration: rest.duration ?? 5,
    resolution: rest.resolution === '2k' ? '1080p' : rest.resolution ?? '1080p',
    aspect_ratio: ratio ?? 'adaptive'};
}

export default function MediaModelChoice({draft, onChanged, onError, disabled}) {
  const [models, setModels] = useState([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let mounted = true;
    getMediaCatalog('video').then(value => {
      if (mounted) setModels((value.models || []).filter(model => model.available !== false &&
        choices.has(model.model) && model.supported_generation_modes?.includes(draft.generation_mode || 'text_to_video')));
    }).catch(() => {});
    return () => { mounted = false; };
  }, [draft.generation_mode]);
  if (draft.kind !== 'video' || models.length < 2 || !models.some(model => model.model === draft.model)) return null;
  async function select(event) {
    const model = event.target.value;
    if (model === draft.model) return;
    setSaving(true);
    onError('');
    try {
      await updateMediaDraft(draft.id, {model, parameters: parametersFor(model, draft)});
      await onChanged();
    } catch (error) {
      onError(error.message || '切换视频模型失败');
    } finally {
      setSaving(false);
    }
  }
  return <label className="media-model-choice">视频模型
    <select aria-label="视频模型" value={draft.model} disabled={disabled || saving} onChange={select}>
      {models.map(model => <option key={model.model} value={model.model}>{model.model === 'pixverse-v7' ? 'PixVerse V7' : 'HappyWan'}</option>)}
    </select>
  </label>;
}
