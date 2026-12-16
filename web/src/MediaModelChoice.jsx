import React, {useEffect, useState} from 'react';
import {getMediaCatalog, updateMediaDraft} from './api';

const names = {'happywan':'HappyWan','pixverse-v7':'PixVerse V7','sed2':'Seedance 2.0'};
const modeNames = {text_to_video:'文生视频',first_frame:'首帧生视频',last_frame:'尾帧生视频',
  first_last_frame:'首尾帧生视频',multimodal_reference:'多模态参考',edit_video:'视频编辑',extend_video:'视频延长'};
let catalogRequest = null;
function loadModels() {
  if (!catalogRequest) catalogRequest = getMediaCatalog('video').finally(() => {catalogRequest=null;});
  return catalogRequest;
}
export const videoModelName = model => names[model.model] || model.label || model.model;

export function modelRestriction(model, draft) {
  if (model.available === false) return '当前不可用';
  const mode = draft.generation_mode || 'text_to_video';
  if (!model.supported_generation_modes?.includes(mode)) return `不支持${modeNames[mode] || '当前生成方式'}`;
  const references = draft.references || [];
  if (references.length && model.reference_inputs_available === false) return '参考素材接入暂不可用';
  const videos = references.filter(item => item.kind === 'video' || item.role === 'reference_video');
  const limits = model.parameter_schema?.limits || {};
  const max = limits.max_reference_video_duration_seconds;
  const longest = Math.max(0,...videos.map(item => Number(item.duration_seconds)||0));
  if (max > 0 && longest > max) return `单段参考视频最长 ${max} 秒，当前 ${Number(longest.toFixed(2))} 秒`;
  const total = videos.reduce((sum,item) => sum+(Number(item.duration_seconds)||0),0);
  const maxTotal = limits.max_total_reference_video_duration_seconds;
  if (maxTotal > 0 && total > maxTotal) return `参考视频总时长最多 ${maxTotal} 秒，当前 ${Number(total.toFixed(2))} 秒`;
  return '';
}

export function parametersFor(model, draft, spec) {
  const source = draft.parameters || {};
  if (model !== 'happywan' && model !== 'pixverse-v7') {
    const schema=spec?.parameter_schema || {};
    const allowed=new Set([...(schema.required||[]),...Object.keys(schema.optional||{})]);
    return {...(schema.defaults||{}),...Object.fromEntries(Object.entries(source).filter(([key])=>allowed.has(key))),
      ...(schema.generation_modes?.[draft.generation_mode]?.fixed_parameters||{})};
  }
  if (model === 'pixverse-v7') {
    const values = {duration: source.duration === -1 ? 5 : source.duration ?? 5,
      resolution: source.resolution === '2K' ? '2k' : source.resolution ?? '720p',
      ...(source.prompt !== undefined ? {prompt: source.prompt} : {}),
      ...(source.generate_audio !== undefined ? {generate_audio: source.generate_audio} : {})};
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

export default function MediaModelChoice({draft, onChanged, onError, disabled, onSavingChange}) {
  const [models, setModels] = useState([]);
  const [saving, setSaving] = useState(false);
  const [loading,setLoading]=useState(true),[loadError,setLoadError]=useState(false),[retry,setRetry]=useState(0);
  useEffect(() => {
    let mounted = true;
    setLoading(true);setLoadError(false);
    loadModels().then(value => {
      if (mounted) setModels(value.models || []);
    }).catch(() => {if(mounted)setLoadError(true);}).finally(()=>{if(mounted)setLoading(false);});
    return () => { mounted = false; };
  }, [retry]);
  if (draft.kind !== 'video') return null;
  const options=models.map(model=>({model,reason:modelRestriction(model,draft)}));
  const restricted=options.filter(option=>option.reason),compatible=options.filter(option=>!option.reason);
  const hasCurrent=options.some(option=>option.model.model===draft.model);
  async function select(event) {
    const model = event.target.value;
    if (model === draft.model) return;
    const option=options.find(option=>option.model.model===model);
    if (!option || option.reason) return;
    if(onSavingChange?.(true)===false)return;
    setSaving(true);
    onError('');
    try {
      await updateMediaDraft(draft.id, {model, parameters: parametersFor(model, draft, option.model)});
      await onChanged();
    } catch (error) {
      onError(error.message || '切换视频模型失败');
    } finally {
      setSaving(false);
      onSavingChange?.(false);
    }
  }
  return <div className="media-model-options"><label className="media-model-choice">视频模型
    <select aria-label="视频模型" value={draft.model} disabled={disabled || saving || loading || loadError} onChange={select}>
      {!hasCurrent&&<option value={draft.model}>{videoModelName({model:draft.model})}</option>}
      {options.map(({model,reason}) => <option key={model.model} value={model.model} disabled={Boolean(reason)}>{videoModelName(model)}{reason?'（当前不可选）':''}</option>)}
    </select>
  </label>
  {saving&&<small>正在保存模型选择…</small>}
  {loading&&<small>正在读取可用模型…</small>}
  {loadError&&<small>模型列表暂时无法加载 <button type="button" onClick={()=>setRetry(value=>value+1)}>重试</button></small>}
  {!loading&&!loadError&&compatible.length===1&&<small>当前生成方式和素材仅适用 {videoModelName(compatible[0].model)}</small>}
  {!loading&&restricted.length>0&&<details className="media-model-restrictions"><summary>为什么其他模型不可选</summary><ul>{restricted.map(({model,reason})=><li key={model.model}>{videoModelName(model)}：{reason}</li>)}</ul></details>}
  </div>;
}
