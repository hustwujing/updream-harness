import {useState} from 'react';
import {Box,Trash2} from 'lucide-react';
import {deleteUserSkill} from './api';
import './chat-skill-picker.css';

export default function ChatSkillPicker({skills=[],selectedSkills=[],running,onToggle,onDeleted}){
 const [deleting,setDeleting]=useState('');
 const [error,setError]=useState('');

 const remove=async skill=>{
  if(deleting||!confirm(`删除你的个人 Skill“${skill.name}”？已开始的任务仍会使用当时冻结的版本。`))return;
  setDeleting(skill.id);
  setError('');
  try{
   await deleteUserSkill(skill.id);
   onDeleted(skill.id);
  }catch(value){
   setError(value.message||'删除 Skill 失败，请重试');
  }finally{
   setDeleting('');
  }
 };

 return <details className={`composer-skill-picker ${selectedSkills.length?'selected':''}`}>
  <summary aria-label="选择个人 Skill"><Box size={15}/><span>{selectedSkills.length?`已选 ${selectedSkills.length} 个 Skill`:'选择 Skill'}</span></summary>
  <div>
   {error&&<p className="composer-skill-error" role="alert">{error}</p>}
   {skills.map(skill=><div className="composer-skill-entry" key={skill.id}>
    <label><input type="checkbox" disabled={running||Boolean(deleting)||!skill.active_version||skill.state==='DISABLED'} checked={selectedSkills.includes(skill.id)}
     onChange={event=>onToggle(skill.id,event.target.checked)}/>
     <span><b>{skill.name}</b><small>{skill.state==='DISABLED'?'已禁用':skill.active_version?`v${skill.active_version} · ${skill.default_enabled?'默认启用':'按需'}`:'草稿 · 尚未发布'}</small></span>
    </label>
    <button type="button" disabled={Boolean(deleting)} aria-label={`删除 ${skill.name}`}
     title={`删除 ${skill.name}`} onClick={()=>remove(skill)}><Trash2 size={13}/></button>
   </div>)}
  </div>
 </details>;
}
