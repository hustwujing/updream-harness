import {ModeLink,HistorySearch,OtherHistory,Examples} from './Vela';
import {Menu,PanelsTopLeft,X as CloseMenu} from 'lucide-react';
import brand from './assets/brand/vela-mark.svg?no-inline';
import {formatDuration,timestamp} from './activity-time';
import {failureText,errorPhaseLabels} from './failure-display';
import {distinctAttachments,attachmentLimits,checkAttachments} from './attachment-names';
import AttachmentPicker,{AttachmentRejection} from './AttachmentPicker';
import React,{useEffect,useRef,useState} from 'react';
import {ArrowLeft,BookOpen,CheckCircle2,Clock3,Layers,ClipboardList,Paperclip,Play} from 'lucide-react';
import {api,apiUrl,ensureSession,getHarnessCatalog,upload} from './api';
import AgentMarkdown from './AgentMarkdown';
import ExecutionGraph from './ExecutionGraph';
import MediaPreview from './MediaPreview';
import {previewKind} from './file-preview';
import {caseFiles,taskCases} from './task-cases';
import './task-mode.css';
import './task-progress.css';

const statusLabels={
 QUEUED:'排队中',RUNNING:'执行中',ACTION_REQUIRED:'等待确认',PAUSING:'正在暂停',PAUSED:'已暂停',
 RESUMING:'正在继续',CANCELLING:'正在取消',PROJECTION_PENDING:'正在同步任务状态',
 SUCCEEDED:'已完成',FAILED:'失败',CANCELLED:'已取消',
};
const stageLabels={
 sandbox_wait:'正在准备任务',environment_restore:'正在加载任务资料',provider:'正在生成内容',
 collection:'正在保存结果',recovery:'正在继续上次进度',harness:'正在处理任务',
};
const complete=new Set(['SUCCEEDED','FAILED','CANCELLED']);
const activeTaskStatuses=new Set(['QUEUED','RUNNING','PAUSING','RESUMING','CANCELLING','PROJECTION_PENDING']);
const makeKey=()=>globalThis.crypto.randomUUID?.()||globalThis.crypto.getRandomValues(new Uint32Array(4)).join('-');
const fileEntry=file=>({id:makeKey(),file,remote:null,status:'pending',error:'',loaded:0,total:file.size,percent:0});
const fallbackTaskTitle=value=>value.length>72?value.slice(0,72)+'…':value;
const jitter=(minimum,maximum)=>Math.round(minimum+Math.random()*Math.max(0,maximum-minimum));
const loadTaskGraph=(taskId,cursor='',history=false,before='',signal)=>api(
 `tasks/${taskId}/execution-graph?cursor=${encodeURIComponent(cursor)}&include_history=${history}&history_before=${encodeURIComponent(before)}`,{signal});
const loadTaskActivities=(jobId,after=0,taskId,signal)=>api(
 `tasks/${taskId}/jobs/${jobId}/activities?after=${after}&limit=500`,{signal});
const taskGraphArtifact=(artifactId,taskId)=>apiUrl(`tasks/${taskId}/artifacts/${artifactId}`);
const jobLabels={CREATED:'任务已创建',QUEUED:'等待开始',RUNNING:'正在处理',WAITING_EXTERNAL:'正在生成内容',
 CANCELLING:'正在取消',PAUSING:'正在暂停',PAUSED:'已暂停',SUCCEEDED:'执行完成',
 FAILED:'执行失败',CANCELLED:'已取消',BLOCKED:'执行受阻',UNKNOWN:'结果待确认'};
const clock=value=>new Date(value).toLocaleTimeString('zh-CN',{
 hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false,
});
const stageDetails={
 sandbox_wait:'正在准备任务所需资源。',environment_restore:'正在加载任务资料与已有进度。',
 provider:'内容生成已开始，正在等待结果。',collection:'处理已结束，正在保存结果与文件。',
 recovery:'正在从上次保存的进度继续。',harness:'正在处理任务要求。',
};
const activityLabels={
 '正在等待模型响应':'正在整理任务内容','正在读取资料':'正在读取任务资料',
 '正在处理文件':'正在处理文件','正在执行工具':'正在处理任务内容',
};
const detailLabels={
 prompt:'生成要求',duration:'时长',resolution:'清晰度',aspect_ratio:'画面比例',
 generate_audio:'生成声音',voice_id:'音色',speed:'语速',audio_format:'音频格式',
 format:'文件格式',size:'画面尺寸',extend_direction:'延展方向',
 item_count:'内容数量',image_count:'图片',video_count:'视频',audio_count:'音频',model3d_count:'三维模型',
};
const mediaActionLabels={image:'生成图片',video:'生成视频',audio:'生成配音',model3d:'生成三维模型'};
const workStateLabels={unknown:'结果待核对',preparing:'准备中',waiting_confirmation:'等待确认',queued:'排队中',
 running:'执行中',collecting:'正在收集结果',completed:'已完成',failed:'失败',cancelled:'已取消',
 cancelling:'正在取消',paused:'已暂停'};
const workItemLabels={image:'图片',video:'视频',audio:'音频',model3d:'三维模型',operation:'固定任务',
 harness:'并行任务',provider:'内容处理',site:'页面',document:'文档',subtask:'并行任务'};
const relativeTime=value=>{
 const seconds=Math.max(0,Math.round((Date.now()-new Date(value).getTime())/1000));
 if(seconds<10)return '刚刚';
 if(seconds<60)return seconds+' 秒前';
 const minutes=Math.floor(seconds/60);if(minutes<60)return minutes+' 分钟前';
 const hours=Math.floor(minutes/60);if(hours<24)return hours+' 小时前';
 return Math.floor(hours/24)+' 天前';
};
const formatDetailValue=(label,value)=>{
 if(value===true)return '是';if(value===false)return '否';
 if(Array.isArray(value))return value.join('、');
 if(label==='duration')return value+' 秒';
 if(label==='speed')return value+' 倍';
 return String(value);
};
const formatBytes=value=>{
 const bytes=Number(value)||0;if(bytes<1024)return bytes+' B';
 if(bytes<1024*1024)return (bytes/1024).toFixed(1)+' KB';
 return (bytes/1024/1024).toFixed(1)+' MB';
};
const artifactKind=file=>{
 const path=String(file.path||'').toLowerCase(),mime=String(file.mime||'');
 if(mime.startsWith('video/'))return '视频';
 if(mime.startsWith('audio/'))return '音频';
 if(mime.startsWith('image/'))return '图片';
 if(path.endsWith('.srt')||path.endsWith('.vtt'))return '字幕';
 if(path.endsWith('.json')||path.endsWith('.md')||path.endsWith('.pdf'))return '报告';
 return '文件';
};
const actionTitle=action=>{
 if(action.kind==='media_batch')return action.summary||'确认生成内容';
 if(action.kind==='media'){
  const mediaKind=String(action.summary||'').split('·')[0].trim();
  return mediaActionLabels[mediaKind]||'生成内容';
 }
 return action.summary;
};
const actionSource=action=>{
 if(action.kind!=='media')return '';
 const parts=String(action.summary||'').split('·').map(value=>value.trim()).filter(Boolean);
 return parts.length>1?parts.slice(1).join(' · '):'';
};

function queueText(queue){
 if(!queue)return '正在排队，稍后开始';
 if(queue.available===false||queue.position==null)return '排队中，位次暂不可用';
 return queue.scope==='operation'?'同类任务第 '+queue.position+' 位':
  '同级队列第 '+queue.position+' 位';
}

function taskHeadline(task){
 if(task.status==='RUNNING')return task.public_activity?.title||activityLabels[task.activity]||stageLabels[task.stage]||'正在处理任务';
 return {
  PROJECTION_PENDING:'正在同步任务状态',QUEUED:'任务正在等待开始',
  ACTION_REQUIRED:'需要确认 '+(task.pending_actions?.length||1)+' 项操作',
  PAUSING:'正在安全暂停任务',PAUSED:'任务已暂停',RESUMING:'正在继续任务',
  CANCELLING:'正在停止任务',FAILED:'任务执行失败',
  CANCELLED:'任务已取消',
 }[task.status]||statusLabels[task.status]||task.status;
}

function taskDetail(task){
 if(task.status==='PROJECTION_PENDING')return '正在同步最新任务状态，页面会自动重试。';
 if(task.status==='QUEUED')return queueText(task.queue);
 if(task.status==='RUNNING')return task.public_activity?.detail||stageDetails[task.stage]||'任务仍在执行，完成后会自动更新结果。';
 if(task.status==='ACTION_REQUIRED')return '任务已停在安全边界，确认后才会继续相关操作。';
 if(task.status==='PAUSING')return '正在保存当前执行位置并暂停参与任务。';
 if(task.status==='PAUSED')return task.pause_degraded?'任务已暂停，部分参与任务未能保存完整状态。':'执行位置已保存，可以继续或取消。';
 if(task.status==='RESUMING')return '正在继续上次进度并等待开始。';
 if(task.status==='CANCELLING')return '正在停止执行并回收相关资源。';
 if(task.status==='FAILED')return failureText(task.error?.message,task.error?.action);
 if(task.status==='CANCELLED')return '执行已停止，不会继续产生任务结果。';
 return '';
}

function WorkSummary({work,compact}){
 const groups=work?.groups||[];
 if(!work?.total||!groups.length)return null;
 const itemsText=group=>Object.entries(group.items||{}).map(([kind,count])=>
  (workItemLabels[kind]||'任务')+' '+count).join(' · ');
 const single=groups[0];
 if(compact&&groups.length===1&&single.state==='completed'&&work.completed===work.total&&
    !work.unknown&&!work.failed&&!work.waiting_confirmation&&!work.active){
  return <section className="task-work-compact" aria-label="任务组成">
   <Layers size={15}/><b>{single.label}</b>
   <span>{itemsText(single)}</span><strong>{work.completed}/{work.total}</strong>
  </section>;
 }
 const groupText=group=>[itemsText(group),
  group.total>1?group.completed+'/'+group.total+' 已完成':''].filter(Boolean).join(' · ');
 const renderGroup=group=><div className={'task-work-row '+group.state} key={group.id}>
  <i aria-hidden="true"/><span><b>{group.label}</b><small>{groupText(group)}</small></span>
  <em>{workStateLabels[group.state]||group.state}</em>
 </div>;
 return <section className="task-work-summary" aria-label="任务组成">
  <div className="task-work-heading"><h4>任务组成</h4><span>{work.completed}/{work.total} 已完成</span></div>
  <div className="task-work-facts">
   {work.active>0&&<span>{work.active} 项执行中</span>}
   {work.waiting_confirmation>0&&<span>{work.waiting_confirmation} 项等待确认</span>}
   {work.unknown>0&&<span>{work.unknown} 项结果待核对，请勿重复提交</span>}
   {work.failed>0&&<span className="failed">{work.failed} 项失败</span>}
  </div>
  <div className="task-work-groups">{groups.slice(0,3).map(renderGroup)}</div>
  {groups.length>3&&<details className="task-work-more"><summary>查看其余 {groups.length-3} 组</summary>
   <div>{groups.slice(3).map(renderGroup)}</div></details>}
 </section>;
}

function TaskElapsed({task}){
 const start=timestamp(task.created_at);
 const live=Number.isFinite(start)&&!complete.has(task.status);
 const [now,setNow]=useState(Date.now);
 useEffect(()=>{
  if(!live)return;
  let timer;
  const tick=()=>setNow(Date.now());
  const sync=()=>{
   clearInterval(timer);
   if(document.hidden)return;
   tick();
   timer=setInterval(tick,1000);
  };
  sync();
  document.addEventListener('visibilitychange',sync);
  return()=>{clearInterval(timer);document.removeEventListener('visibilitychange',sync)};
 },[live]);
 const end=live?Math.max(now,start):timestamp(task.completed_at||task.updated_at);
 if(!(end>=start))return null;
 return <span><Clock3 size={14}/>{live?'提交至今':'总耗时'} {formatDuration(end-start)}</span>;
}

function TaskOverview({task}){
 const subtasks=task.subtasks||{},hasWork=task.work_summary?.total>0;
 const hasProgress=!hasWork&&subtasks.total>0;
 const progress=hasProgress?Math.min(100,Math.round(subtasks.finished/subtasks.total*100)):0;
 const success=task.status==='SUCCEEDED';
 const updated=(success&&task.completed_at)||task.updated_at||task.progress?.last_activity_at;
 return <section className="task-overview" aria-label="当前任务状态">
  <div className="task-facts">
   <TaskElapsed key={task.task_id} task={task}/>
   {updated&&<time dateTime={updated} title={new Date(updated).toLocaleString()}>
    {success&&task.completed_at?'完成于 '+new Date(updated).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):'更新于 '+relativeTime(updated)}
   </time>}
   {task.pending_actions?.length>0&&<span>{task.pending_actions.length} 项待确认</span>}
   {hasProgress&&<span>{subtasks.finished}/{subtasks.total} 项处理已返回</span>}
   {hasProgress&&subtasks.succeeded>0&&<span>{subtasks.succeeded} 项成功</span>}
  </div>
  {!success&&<><h3>{taskHeadline(task)}</h3><p>{taskDetail(task)}</p></>}
  {hasProgress&&<div className="task-subtask-progress"
   aria-label={'处理进度 '+subtasks.finished+'/'+subtasks.total}>
   <span style={{width:progress+'%'}}/>
  </div>}
  <WorkSummary work={task.work_summary} compact={success}/>
 </section>;
}

function TaskProgress({progress,terminal}){
 const steps=progress?.recent_steps||[],message=progress?.latest_message;
 if(!steps.length&&(!message||terminal))return null;
 const stepText=step=>{
  if(step.kind==='job')return jobLabels[step.status]||'任务状态更新';
  if(step.kind==='tool')return step.status==='in_progress'?'正在处理任务内容':step.status==='failed'?'处理步骤失败':'处理步骤已完成';
  return step.status==='in_progress'?'正在生成回复':step.status==='failed'?'内容生成失败':'回复生成完成';
 };
 const milestones=steps.reduce((rows,step)=>{
  const key=step.kind+':'+step.status;
  if(rows.at(-1)?.key===key)rows[rows.length-1]={key,step};
  else rows.push({key,step});
  return rows;
 },[]);
 return <section className="task-progress" aria-label="任务动态">
  {milestones.length>0&&<details className="task-progress-history">
   <summary><h3>{terminal?'执行记录':'最新进展'}</h3>{progress.last_activity_at&&<time dateTime={progress.last_activity_at}
    title={new Date(progress.last_activity_at).toLocaleString()}>最近活动 {relativeTime(progress.last_activity_at)}</time>}</summary>
   <ol className="task-progress-steps">{milestones.map(({key,step})=><li
   className={String(step.status).toLowerCase()} key={step.id||key}>
   <i aria-hidden="true"/><span>{stepText(step)}{step.kind==='model'&&step.output_characters>0&&
    <small>已生成公开回复 {step.output_characters} 字</small>}</span>
   <time dateTime={step.updated_at}>{clock(step.updated_at)}</time>
  </li>)}</ol></details>}
  {!terminal&&message&&<details className="task-agent-update" open>
   <summary><span>处理说明</span><time dateTime={message.updated_at}>{clock(message.updated_at)}</time></summary>
   <div className="markdown-copy"><AgentMarkdown text={message.text} artifacts={[]} files={[]}/></div>
  </details>}
 </section>;
}

function TaskDeliverables({task,onPreview}){
 const files=task.result?.artifacts||[];
 if(!files.length)return null;
 return <section className="task-deliverables" aria-label="交付成果">
  <h3>交付成果 <small>{files.length} 个文件</small></h3>
  <div>{files.map(file=>{
   const name=String(file.path||'文件').split('/').at(-1),url=apiUrl(
    `tasks/${task.task_id}/artifacts/${file.id}`),value={id:file.id,name,mime:file.mime||'',
     url,download:url,previewUrl:apiUrl(`tasks/${task.task_id}/artifacts/${file.id}/preview`)},
    kind=previewKind(value),canPreview=Boolean(kind&&kind!=='site');
   return <article key={file.id} className="task-artifact-card">
    <span>{artifactKind(file)}</span><b>{name}</b>
    <small>{formatBytes(file.size)}{file.mime?' · '+file.mime:''}</small>
    <em>{canPreview&&<button type="button" onClick={()=>onPreview(value)}>预览</button>}
     <a href={url} download>下载</a></em>
   </article>;
  })}</div>
 </section>;
}

function actionKey(action){return action.action_id+':'+action.version}

const actionDetailValue=value=>{
 if(value==null)return '—';
 if(typeof value==='boolean')return value?'是':'否';
 if(typeof value==='object')return JSON.stringify(value,null,2);
 return String(value);
};

function TaskActionDetail({value}){
 return <div className="task-action-detail-body">
  {value.truncated&&<p className="task-muted">部分过长内容已截断。</p>}
  {value.items.map((item,index)=><article key={item.id||index} className="task-action-detail-item">
   <h4>{workItemLabels[item.kind]||mediaActionLabels[item.kind]||'任务'} {value.items.length>1?index+1:''}</h4>
   {(item.model||item.adapter||item.descriptor_id)&&<p>{[item.model,item.adapter,item.descriptor_id]
    .filter(Boolean).join(' · ')}</p>}
   {item.name&&<p>{item.name}{item.slug?' · /'+item.slug:''}</p>}
   {item.file_count!=null&&<p>{item.file_count} 个文件 · {formatBytes(item.total_size)}</p>}
   {item.parameters&&<dl>{Object.entries(item.parameters).map(([label,field])=><div key={label}>
    <dt>{detailLabels[label]||label}</dt><dd className={typeof field==='string'&&field.length>120?'long':''}>
     {actionDetailValue(field)}</dd></div>)}</dl>}
   {item.references?.length>0&&<div className="task-action-references"><b>引用文件</b><ul>
    {item.references.map((reference,position)=><li key={(reference.name||'reference')+position}>
     {reference.name||'文件'}{reference.role?' · '+reference.role:''}{reference.usage?' · '+reference.usage:''}
    </li>)}</ul></div>}
   {item.expected_outputs?.length>0&&<div className="task-action-references"><b>预期成果</b><ul>
    {item.expected_outputs.map((output,position)=><li key={output.role+position}>
     {output.role} · {output.minimum}–{output.maximum} 项
    </li>)}</ul></div>}
  </article>)}
  {!value.items.length&&value.questions?.length>0&&<p>{value.summary}</p>}
 </div>;
}

function TaskAction({taskId,action,onRespond,busy,position,total,submission}){
 const [answers,setAnswers]=useState({});
 const [detail,setDetail]=useState(null),[detailLoading,setDetailLoading]=useState(false);
 const [detailError,setDetailError]=useState('');
 const responding=action.status==='responding'||Boolean(submission);
 async function toggleDetail(event){
  if(!event.currentTarget.open||detail||detailLoading)return;
  setDetailLoading(true);setDetailError('');
  try{setDetail(await api(`tasks/${taskId}/actions/${action.action_id}?version=${encodeURIComponent(action.version)}`));}
  catch(error){setDetailError(error.message)}finally{setDetailLoading(false)}
 }
 return <section className="task-action">
  <small className="task-action-eyebrow">需要你的确认{total>1?' · '+position+'/'+total:''}</small>
  <h3>{actionTitle(action)}</h3>
  {actionSource(action)&&<p className="task-action-source">{actionSource(action)}</p>}
  {responding&&<p className="task-action-receipt">已提交{{approve:'确认',reject:'拒绝',answer:'回答'}[
   submission?.decision]||'确认'}，正在等待任务继续。</p>}
  {action.expires_at&&<p>截止 {new Date(action.expires_at).toLocaleString()}</p>}
  {action.details&&<dl>{Object.entries(action.details).map(([label,value])=><div key={label}>
   <dt>{detailLabels[label]||label}</dt><dd>{formatDetailValue(label,value)}</dd>
  </div>)}</dl>}
  <details className="task-action-detail" onToggle={toggleDetail}>
   <summary>查看详细内容</summary>
   {detailLoading&&<p role="status">正在加载详细内容</p>}
   {detailError&&<p className="task-error" role="alert">{detailError}</p>}
   {detail&&<TaskActionDetail value={detail}/>}
  </details>
  {action.questions.map(question=><label key={question.id}>{question.label}
   {question.options.length>0?<select value={answers[question.id]||''}
    onChange={event=>setAnswers({...answers,[question.id]:event.target.value})}>
    <option value="">请选择</option>{question.options.map(option=><option key={option}>{option}</option>)}
   </select>:<input value={answers[question.id]||''}
    onChange={event=>setAnswers({...answers,[question.id]:event.target.value})}/>}</label>)}
  {!responding&&<div className="task-buttons">
   {action.decisions.map(decision=><button type="button" className={'decision-'+decision}
    key={decision} disabled={busy||
    (decision==='answer'&&action.questions.some(question=>!answers[question.id]?.trim()))}
    onClick={()=>onRespond(action,decision,answers)}>
    {{approve:'确认',reject:'拒绝',answer:'提交回答'}[decision]}
   </button>)}
  </div>}
 </section>;
}

const TaskGuide=React.lazy(()=>import('./TaskGuide'));
export default function TaskMode(){
 if(new URLSearchParams(location.search).get('docs')==='api')return <TaskGuide/>;
 return <TaskWorkspace/>;
}

function TaskWorkspace(){
 const [casesKey,setCasesKey]=useState(''),[title,setTitle]=useState(''),[message,setMessage]=useState(''),[files,setFiles]=useState([]);
 const [rejection,setRejection]=useState(null);
 const [limits,setLimits]=useState(()=>attachmentLimits());
 const [catalog,setCatalog]=useState([]),[harness,setHarness]=useState(''),[operations,setOperations]=useState([]);
 const [priority,setPriority]=useState(1),[maxPriority,setMaxPriority]=useState(1);
 const [polling,setPolling]=useState({list_min_ms:10000,list_max_ms:30000,
  hidden_min_ms:60000,hidden_max_ms:120000,debug_min_ms:3000,debug_max_ms:6000});
 const [tasks,setTasks]=useState([]),[selected,setSelected]=useState(new URLSearchParams(location.search).get('task')||'');
 const [taskCursor,setTaskCursor]=useState(''),[tasksHasMore,setTasksHasMore]=useState(false),[tasksLoading,setTasksLoading]=useState(false);
 const [task,setTask]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [formError,setFormError]=useState('');
 const [preview,setPreview]=useState(null);
 const [drawer,setDrawer]=useState(false),[query,setQuery]=useState('');
 const [previous,setPrevious]=useState(null),input=useRef(null);
 function fillDraft(draft){
  setCasesKey(draft.casesKey);setTitle(draft.title);setMessage(draft.message);
  request.current=null;setFormError('');
  requestAnimationFrame(()=>input.current?.focus());
 }
 const [creating,setCreating]=useState(!selected);
 const [submissions,setSubmissions]=useState({});
 const [refresh,setRefresh]=useState(0),request=useRef(null),decisions=useRef(new Map()),taskRef=useRef(null),mutationEpoch=useRef(0),historyMore=useRef(null),historyLoading=useRef(false);
 useEffect(()=>{
  (async()=>{
   const session=await ensureSession();
   if(session.authentication_required)throw new Error('请先登录');
   const [rows,history,taskCatalog]=await Promise.all([
    getHarnessCatalog(),api('tasks'),api('tasks/catalog')]);
   const active=rows.filter(row=>row.available!==false);
   setLimits(attachmentLimits(taskCatalog.attachment_limits));
   setCatalog(active);setTasks(history.items);setTaskCursor(history.next_cursor||'');
   setTasksHasMore(Boolean(history.has_more));setOperations(taskCatalog.operations||[]);
   if(taskCatalog.polling)setPolling(current=>({...current,...taskCatalog.polling}));
   setMaxPriority(taskCatalog.max_priority||1);setPriority(value=>Math.min(value,taskCatalog.max_priority||1));
   setHarness((active.find(row=>row.id==='codex')||active[0])?.id||'');
  })().catch(value=>setError(value.message));
 },[]);
 async function loadMoreTasks(){
  if(historyLoading.current||!tasksHasMore||!taskCursor)return;
  historyLoading.current=true;setTasksLoading(true);
  try{
   const page=await api(`tasks?limit=20&cursor=${encodeURIComponent(taskCursor)}`);
   setTasks(current=>[...current,...page.items.filter(item=>
    !current.some(row=>row.task_id===item.task_id))]);
   setTaskCursor(page.next_cursor||'');setTasksHasMore(Boolean(page.has_more));setError('');
  }catch(error){setError(error.message)}finally{
   historyLoading.current=false;setTasksLoading(false);
  }
 }
 useEffect(()=>{
  const node=historyMore.current;
  if(!node||!tasksHasMore||!taskCursor)return;
  const observer=new IntersectionObserver(entries=>{
   if(entries.some(entry=>entry.isIntersecting))loadMoreTasks();
  },{root:null,rootMargin:'120px'});
  observer.observe(node);return()=>observer.disconnect();
 },[taskCursor,tasksHasMore]);
 useEffect(()=>{
  const identities=tasks.filter(row=>row.task_id!==selected&&activeTaskStatuses.has(row.status))
   .slice(0,50).map(row=>row.task_id);
  if(!identities.length)return;
  let active=true,timer,controller;
  const schedule=()=>{clearTimeout(timer);if(active)timer=setTimeout(load,document.hidden?
   jitter(polling.hidden_min_ms,polling.hidden_max_ms):jitter(polling.list_min_ms,polling.list_max_ms))};
  async function load(){
   controller?.abort();controller=new AbortController();
   try{
    const value=await api(`tasks/statuses?ids=${encodeURIComponent(identities.join(','))}`,
     {signal:controller.signal});
    if(!active)return;
    setTasks(current=>current.map(row=>value.statuses[row.task_id]?.status?{
     ...row,status:value.statuses[row.task_id].status}:row));
   }catch(error){if(error.name!=='AbortError'&&!active)return}
   schedule();
  }
  const visibility=()=>{clearTimeout(timer);if(document.hidden)schedule();else load()};
  document.addEventListener('visibilitychange',visibility);schedule();
  return()=>{active=false;clearTimeout(timer);controller?.abort();
   document.removeEventListener('visibilitychange',visibility)};
 },[selected,tasks.map(row=>row.task_id+':'+row.status).join('|'),polling]);
 useEffect(()=>{
  if(!selected)return;
  let active=true,timer,controller,loadVersion=0,failures=0,resultFailures=0;
  const schedule=(minimum,maximum=minimum)=>{clearTimeout(timer);if(active)timer=setTimeout(load,
   document.hidden?jitter(polling.hidden_min_ms,polling.hidden_max_ms):jitter(minimum,maximum))};
  async function load(){
   const version=++loadVersion;
   controller?.abort();controller=new AbortController();
   const epoch=mutationEpoch.current;
   try{
    // A 202 is a generation reservation, not a cached response usable with 304.
    const snapshot=taskRef.current;
    const incomplete=snapshot?.status==='PROJECTION_PENDING'||(complete.has(snapshot?.status)&&!snapshot.result);
    const generation=incomplete?null:snapshot?.generation;
    const value=await api(`tasks/${selected}`,{signal:controller.signal,
     headers:generation!=null?{'If-None-Match':`"task-generation-${generation}"`}:{}});
    if(!active||version!==loadVersion)return;
    if(epoch!==mutationEpoch.current){schedule(250);return;}
    failures=0;
    setError('');
    if(value.__not_modified){schedule(value.poll_after_ms||taskRef.current?.poll_after_ms||5000,
     taskRef.current?.poll_after_max_ms||value.poll_after_ms||10000);return;}
    if(value.status==='PROJECTION_PENDING'){
     const pending={...value,created_at:value.created_at||(snapshot?.task_id===selected?snapshot.created_at:undefined),status:'PROJECTION_PENDING'};taskRef.current=pending;setTask(pending);
     schedule(value.retry_after_ms||1000);return;
    }
    let next=value;
    if(complete.has(value.status)&&!value.result){
     try{
      const result=await api(`tasks/${selected}/result`,{signal:controller.signal});
      if(!active||version!==loadVersion||epoch!==mutationEpoch.current)return;
      next={...value,result};
     }catch(err){
      if(!active||version!==loadVersion||epoch!==mutationEpoch.current||err.name==='AbortError')return;
      taskRef.current=value;setTask(value);
      const retryable=!err.status||err.status>=500||err.status===429||err.code==='task_not_terminal';
      const retry=retryable&&++resultFailures<=3;
      setError('任务结果读取失败。'+err.message+(retry?' 将自动重试读取。':''));
      if(retry)schedule(err.retryAfterSeconds*1000||value.poll_after_ms||5000);
      return;
     }
    }
    resultFailures=0;taskRef.current=next;setTask(next);
    if(!complete.has(next.status))schedule(next.poll_after_ms||5000,next.poll_after_max_ms||10000);
   }catch(error){
    if(!active||version!==loadVersion||error.name==='AbortError')return;
    const recoverable=['service_connection_failed','service_temporarily_unavailable'].includes(error.code);
    failures+=1;
    if(!taskRef.current||!recoverable)setError(error.message);
    else if(failures>=3)setError('状态更新稍有延迟，页面会自动重试。');
    else setError('');
    schedule(recoverable?1500:5000);
   }
  }
  const visibility=()=>{
   clearTimeout(timer);
   if(document.hidden){controller?.abort();schedule(polling.hidden_min_ms,polling.hidden_max_ms)}else load();
  };
  document.addEventListener('visibilitychange',visibility);
  load();
  return()=>{active=false;loadVersion+=1;clearTimeout(timer);controller?.abort();
   document.removeEventListener('visibilitychange',visibility)};
 },[selected,refresh,polling]);
 useEffect(()=>{
  const pending=new Set((task?.pending_actions||[]).map(actionKey));
  setSubmissions(current=>{
   const next=Object.fromEntries(Object.entries(current).filter(([key])=>pending.has(key)));
   return Object.keys(next).length===Object.keys(current).length?current:next;
  });
 },[task]);
 useEffect(()=>{
  if(!task?.task_id||!task.status)return;
  setTasks(current=>current.map(row=>row.task_id===task.task_id?{
   ...row,status:task.status}:row));
 },[task?.task_id,task?.status]);
 function selectTask(id){
  setDrawer(false);
  if(id===selected&&!creating){setRefresh(value=>value+1);return;}
  mutationEpoch.current+=1;
  setError('');
  taskRef.current=null;
  setTask(null);
  setSubmissions({});
  setSelected(id);
  setCreating(false);
  const url=new URL(location.href);
  url.searchParams.set('task',id);
  history.replaceState(null,'',url);
 }
 function beginCreate(){
  setDrawer(false);
  mutationEpoch.current+=1;
  taskRef.current=null;setTask(null);setSubmissions({});setSelected('');setCreating(true);setError('');
  const url=new URL(location.href);url.searchParams.delete('task');history.replaceState(null,'',url);
 }
 function loadCase(id){
  setPrevious(null);
  const entry=taskCases.find(value=>value.id===id);
  setRejection(null);setCasesKey(id);
  if(entry){setTitle(entry.title);setMessage(entry.input);setFiles(distinctAttachments(caseFiles(entry)).map(fileEntry));request.current=null;}
  else{setTitle('');setFiles([]);request.current=null;}
  setFormError('');
 }
 async function uploadAttachments(entries){
  const failure=checkAttachments(entries.map(item=>item.file),limits);
  if(failure)throw new Error(failure);
  const results=new Map(entries.filter(entry=>entry.remote).map(entry=>[entry.id,entry.remote]));
  const pending=entries.filter(entry=>!entry.remote);let cursor=0;const failures=[];
  const update=(id,values)=>setFiles(current=>current.map(entry=>entry.id===id?{...entry,...values}:entry));
  async function worker(){
   while(cursor<pending.length){
    const entry=pending[cursor++];update(entry.id,{status:'uploading',error:''});
    try{const remote=await upload(entry.file,progress=>update(entry.id,progress));results.set(entry.id,remote);
     update(entry.id,{remote,status:'succeeded',error:'',loaded:entry.file.size,total:entry.file.size,percent:100});
    }catch(error){failures.push(entry.file.name);update(entry.id,{status:'failed',error:error.message||'上传失败'});}
   }
  }
  await Promise.all(Array.from({length:Math.min(limits.parallel,pending.length)},worker));
  if(failures.length)throw new Error(`${failures.length} 个附件上传失败，请再次提交重试。`);
  return entries.map(entry=>results.get(entry.id));
 }
 async function submit(event){
  event.preventDefault();
  if(rejection)return;
  setBusy(true);setError('');setFormError('');
  try{
   if(!request.current){
    const entry=taskCases.find(value=>value.id===casesKey);
    const descriptor=entry?.operation&&operations.find(value=>value.descriptor_id===entry.operation.descriptor_id);
    if(entry?.operation&&!descriptor)throw new Error('当前执行目录没有该固定操作');
    const key=makeKey();
    request.current={message:message.trim(),...(title.trim()?{title:title.trim()}:{}),priority,harness,idempotency_key:key,
     ...(entry?.operation?{operation:{...entry.operation,...descriptor,idempotency_key:key},input_roles:entry.inputRoles}:{}),
     ...(entry?.deliverables?.length?{deliverables:entry.deliverables}:{}),
     attachments:await uploadAttachments(files)};
   }
   const {task_id}=await api('tasks',{method:'POST',body:JSON.stringify(request.current)});
   request.current=null;
   selectTask(task_id);
   setTasks(rows=>[{task_id,title:title.trim()||fallbackTaskTitle(message.trim()),status:'QUEUED',created_at:new Date().toISOString()},
    ...rows.filter(row=>row.task_id!==task_id)]);
  }catch(error){setFormError(error.message)}
  finally{setBusy(false)}
 }
 async function act(path,payload){
  const epoch=++mutationEpoch.current;
  setBusy(true);setError('');
  try{
   await api(`tasks/${selected}/${path}`,{method:'POST',
    ...(payload?{body:JSON.stringify(payload)}:{})});
   if(epoch!==mutationEpoch.current)return true;
   if(taskRef.current){
    let next=taskRef.current;
    if(path==='pause')next={...next,status:'PAUSING',controls:{}};
    else if(path==='resume')next={...next,status:'RESUMING',controls:{can_cancel:true}};
    else if(path==='cancel')next={...next,status:'CANCELLING',pending_actions:[],controls:{}};
    else if(path.includes('/respond'))next={...next,pending_actions:(next.pending_actions||[]).map(
     action=>path.includes(`/actions/${action.action_id}/`)?{...action,status:'responding'}:action)};
    taskRef.current=next;setTask(next);
   }
   setRefresh(value=>value+1);
   return true;
  }catch(error){
   if(epoch!==mutationEpoch.current)return true;
   setError(error.message);return false
  }
  finally{setBusy(false)}
 }
 async function respond(action,decision,answers){
  const identity=JSON.stringify([action.action_id,action.version,decision,answers]);
  if(!decisions.current.has(identity))decisions.current.set(identity,makeKey());
  const key=actionKey(action),submission={decision,answers:decision==='answer'?answers:{}};
  setSubmissions(current=>({...current,[key]:submission}));
  const accepted=await act(`actions/${action.action_id}/respond`,{
   version:action.version,action:decision,answers:decision==='answer'?answers:{},
   idempotency_key:decisions.current.get(identity),
  });
  if(!accepted)setSubmissions(current=>{
   const next={...current};delete next[key];return next;
  });
 }
 const selectedTitle=tasks.find(row=>row.task_id===selected)?.title||'任务详情';
 const matches=tasks.filter(row=>row.title?.toLowerCase().includes(query.trim().toLowerCase()));
 return <div className="vela-tasks">
  <aside className={'sidebar '+(drawer?'open':'')}>
   <div className="sidebar-head"><a href="../" className="brand"><img className="brand-mark" src={brand} alt=""/><b>Vela</b></a>
    <button className="icon-button mobile-only" aria-label="关闭任务列表" onClick={()=>setDrawer(false)}><CloseMenu size={17}/></button></div>
   <ModeLink task/>
   <button className="new-thread" disabled={busy} onClick={beginCreate}><PanelsTopLeft size={17}/>任务中心</button>
   <HistorySearch query={query} setQuery={setQuery}/>
   <nav className="thread-list">
    <details open><summary>任务列表 <small>{matches.length}{tasksHasMore?'+':''}</small></summary>
    {!matches.length&&<p>{query?'没有匹配的任务':'暂无任务'}</p>}
    {(tasks.length>0||tasksHasMore)&&<section className="task-history">

     {matches.map(row=><button key={row.task_id} type="button" aria-pressed={selected===row.task_id}
      onClick={()=>selectTask(row.task_id)}><span><b>{row.title}</b><small>
       {row.created_at?relativeTime(row.created_at):'查看任务'}
      </small></span><em className={'task-history-status '+String(row.status||'').toLowerCase()+
       (activeTaskStatuses.has(row.status)?' active':'')}><i aria-hidden="true"/>
       {statusLabels[row.status]||'查看'}</em></button>)}
     {(tasksHasMore||tasksLoading)&&<button type="button" className="task-history-more" ref={historyMore}
      disabled={tasksLoading} onClick={loadMoreTasks}>{tasksLoading?'正在加载更多':'继续下拉加载更多'}</button>}
    </section>}
    </details>
    <OtherHistory task query={query}/>
   </nav>
  </aside>
  <main className="task-mode">
  <header className="task-header">
   <button className="icon-button mobile-only" aria-label="打开任务列表" onClick={()=>setDrawer(true)}><Menu size={18}/></button>
   <a href={globalThis.__ALI_CHAT_URL__||'../'}><ArrowLeft size={16}/>返回聊天</a>
   <span><ClipboardList size={17}/>Vela 任务中心</span>
   <a href="?docs=api" className="task-guide-link" target="_blank" rel="noopener"><BookOpen size={16}/>接入文档</a>
   {!creating&&<button className="vela-new" onClick={beginCreate}>新建任务</button>}
  </header>
  <div className={`task-grid ${selected?'has-selected':''}`}>
   {creating&&<section className="task-card task-sidebar">
    <div className="task-card-heading">
     <h1>{creating?'提交任务':'任务列表'}</h1>

    </div>
    {creating&&<form onSubmit={submit}>
     <label>加载案例<select value={casesKey} disabled={busy} onChange={event=>loadCase(event.target.value)}>
      <option value="">自定义任务</option>
      {taskCases.map(item=><option key={item.id} value={item.id}>{item.title}</option>)}
     </select></label>
     {casesKey&&<p className="task-muted">{taskCases.find(entry=>entry.id===casesKey)?.description}</p>}
     {!taskCases.find(value=>value.id===casesKey)?.operation&&<label>执行方式<select value={harness} disabled={busy} onChange={event=>{setHarness(event.target.value);request.current=null}}>
      {catalog.map(item=><option key={item.id} value={item.id}>{item.label}</option>)}
     </select></label>}
     <label>任务优先级<select value={priority} disabled={busy} onChange={event=>{
      setPriority(Number(event.target.value));request.current=null;
     }}>{Array.from({length:maxPriority},(_,index)=>index+1).map(value=><option key={value} value={value}>
      {value===1?'1（普通）':value+(value===maxPriority?'（最高）':'')}
     </option>)}</select><small className="task-field-hint">数字越大，优先级越高；仅影响本次任务。</small></label>
     <label>任务标题（可选）<input maxLength={80} value={title} disabled={busy}
      placeholder="未填写时从任务要求生成" onChange={event=>{setTitle(event.target.value);request.current=null}}/></label>
     <label>任务要求<textarea ref={input} rows={7} required value={message} disabled={busy}
      onChange={event=>{setMessage(event.target.value);request.current=null}}/></label>
     {previous&&<button type="button" className="vela-undo" disabled={busy} onClick={()=>{fillDraft(previous);setPrevious(null)}}>恢复原草稿</button>}
     <AttachmentRejection failure={rejection} onDiscard={()=>setRejection(null)}/>
     <AttachmentPicker task limits={limits} disabled={busy} files={files} onFiles={selection=>{
       const failure=checkAttachments([...files.map(e=>e.file),...selection],limits);
       if(failure){setRejection({reason:failure,count:selection.length});return}
       setRejection(null);
       const selected=distinctAttachments(selection,files.map(entry=>entry.file.name));
       setFiles([...files,...selected.map(fileEntry)]);setFormError('');request.current=null;
     }}/>
     {files.length>0&&<div className="batch-count">附件 {files.length} / {limits.count}{busy&&<span>已上传 {files.filter(f=>f.status==='succeeded').length}/{files.length}</span>}</div>}
     {files.map((entry,index)=><div className={'task-attachment '+entry.status} key={entry.id}>
      <span>{entry.file.name}<small title={entry.error}>{entry.status==='uploading'?
       `上传中 ${entry.percent||0}% · ${formatBytes(entry.loaded)}/${formatBytes(entry.total)}`:
       {pending:'等待上传',succeeded:`${entry.reused?'已秒传':'已上传'} · ${formatBytes(entry.total)}`,failed:'上传失败'}[entry.status]}</small>
       {entry.status==='uploading'&&<i aria-hidden="true"><b style={{width:(entry.percent||0)+'%'}}/></i>}</span>
      <button type="button" disabled={busy} onClick={()=>{
       setFiles(files.filter((_,position)=>position!==index));setFormError('');request.current=null;
      }}>移除</button>
     </div>)}
     {formError&&<p className="task-form-error" role="alert">{formError}</p>}
     <button className="task-primary" disabled={!!rejection||busy||!message.trim()||!harness}>
      <Play size={15}/>{busy?(files.some(entry=>entry.status==='uploading')?'正在上传附件':'正在提交'):'提交任务'}
     </button>
    </form>}

   </section>}
   <section className="task-card vela-progress" aria-label="任务进度">
    <div className="vela-console">
    <div className="task-detail-heading"><div className="task-title-line">
     <h2>{selected?selectedTitle:'任务进度'}</h2>
     {task&&<div className={'task-status '+String(task.status).toLowerCase()} role="status">
      {task.status==='SUCCEEDED'&&<CheckCircle2 size={14}/>}{statusLabels[task.status]||task.status}
     </div>}
    </div>
     {selected&&<ExecutionGraph key={selected} thread={{id:selected}} loadGraph={loadTaskGraph}
      loadActivities={loadTaskActivities} artifactHref={taskGraphArtifact} active={task?.task_id===selected&&task.status==="RUNNING"}
      pollMinMs={polling.debug_min_ms} pollMaxMs={polling.debug_max_ms}
      maxOpenSeconds={polling.debug_session_seconds}/>}</div>
    {task&&<TaskOverview task={task}/>}
    {!selected&&<p>提交或选择一条任务查看进度。</p>}
    </div>
    {creating&&<Examples task disabled={busy} apply={({title:sample,prompt})=>{
     setPrevious(previous??{casesKey,title,message});fillDraft({casesKey:'',title:sample,message:prompt});
    }}/>}
    {error&&<p className="task-error" role="alert">{error}</p>}

    {selected&&!task&&<p role="status">正在读取任务状态</p>}
    {task&&<>

     {task.pending_actions?.length>0&&<section className="task-actions" aria-label="待确认事项">
      {task.pending_actions.map((action,index)=><TaskAction key={action.action_id+action.version}
       taskId={task.task_id} action={action} onRespond={respond} busy={busy} position={index+1}
       total={task.pending_actions.length} submission={submissions[actionKey(action)]}/>)}</section>}
     {!complete.has(task.status)&&<TaskProgress progress={task.progress}/>}
     {task.error&&<details className="task-diagnostic">
      <summary>查看排查信息</summary>
      <p>{task.error.message||'任务未能完成。'}</p>
      {task.error.reason&&<p>{task.error.reason}</p>}
      {task.error.action&&<p>{task.error.action}</p>}
      {errorPhaseLabels[task.error.phase]&&<small>出错环节 {errorPhaseLabels[task.error.phase]}</small>}
      {task.error.troubleshooting_id&&<small>排查编号 {task.error.troubleshooting_id}</small>}
     </details>}
     {task.result?.media?.filter(item=>item.error_code&&['failed','unknown'].includes(item.status)).map(item=>
      <details className="task-diagnostic" key={item.id}>
       <summary>{item.status==='unknown'?'媒体结果待核对，请勿重复提交':'媒体生成失败'} · {item.kind}</summary>
       <p>{item.error_message}</p>
       {item.error_reason&&<p>{item.error_reason}</p>}
       {item.error_guidance&&<p>{item.error_guidance}</p>}
       {item.troubleshooting_id&&<small>排查编号 {item.troubleshooting_id}</small>}
      </details>)}
     <TaskDeliverables task={task} onPreview={setPreview}/>
     {task.result?.text&&<section className="task-result"><h3>任务结果</h3>
      <AgentMarkdown text={task.result.text} artifacts={[]} files={[]}/></section>}
     {complete.has(task.status)&&<TaskProgress progress={task.progress} terminal/>}
     {!complete.has(task.status)&&<div className="task-buttons task-control-bar">
      {task.controls?.can_pause&&<button disabled={busy} onClick={()=>act('pause')}>暂停任务</button>}
      {task.controls?.can_resume&&<button disabled={busy}
       onClick={()=>act('resume',{pause_generation:task.pause_generation})}>继续任务</button>}
      {task.controls?.can_cancel&&<button disabled={busy} onClick={()=>act('cancel')}>取消任务</button>}
     </div>}
     {complete.has(task.status)&&!task.result&&error&&<button type="button" disabled={busy}
      onClick={()=>setRefresh(value=>value+1)}>重新读取结果</button>}
     {complete.has(task.status)&&<div className="task-control-bar"><button disabled={busy} onClick={async()=>{
      const epoch=++mutationEpoch.current;
      setBusy(true);setError('');
      try{
       await api(`tasks/${selected}`,{method:'DELETE'});
       setTasks(rows=>rows.filter(row=>row.task_id!==selected));
       if(epoch===mutationEpoch.current)beginCreate();
      }catch(error){if(epoch===mutationEpoch.current)setError(error.message)}finally{setBusy(false)}
     }}>删除任务</button></div>}
    </>}
   </section>
  </div>
  <MediaPreview value={preview} onClose={()=>setPreview(null)}/>
 </main></div>;
}
