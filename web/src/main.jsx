import ThreadSettings from './ThreadSettings';
import ModelPicker from './ModelPicker';
import AgentMarkdown,{preloadMarkdown} from './ViewportMarkdown';
import {observeConversation,frameBatch,streamTiming} from './conversation-performance';
import {failureHeading,failureText} from './failure-display';
import {createChatDrafts} from './chat-drafts';
import {pendingChatWrites,writeSignature} from './pending-writes';
import {distinctAttachments,attachmentLimits,checkAttachments} from './attachment-names';
import AttachmentPicker,{AttachmentRejection} from './AttachmentPicker';
import ToolFailure, {laterSuccessfulCommands} from './ToolFailure';
import React,{useCallback,useEffect,useLayoutEffect,useMemo,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Archive,ArchiveRestore,ArrowDown,AudioLines,Box,ChevronDown,ChevronUp,ChevronRight,CircleAlert,CircleCheck,CircleX,Clock3,Download,ExternalLink,EyeOff,File,Film,Globe2,Image as ImageIcon,KeyRound,LoaderCircle,LogIn,LogOut,Maximize2,Minimize2,Menu,MessageSquare,Paperclip,PanelRight,Pause,Pencil,Play,Plus,RotateCcw,Search,Send,Square,Trash2,Upload,UserRound,Workflow,X} from 'lucide-react';
import {coverItemTurns,activateSiteVersion,apiUrl,appendTurnInput,cancelBackgroundJob,cancelMediaBatch,cancelMediaDraft,cancelSiteDraft,compareProjectFiles,confirmJobGroupDraft,confirmMediaBatch,confirmMediaDraft,confirmSiteDraft,createPortGrant,createThread,createTurn,deleteAccountAvatar,deleteProjectFile,deleteThread,editJobGroupDraft,ensureSession,getHarnessCatalog,getMediaJob,getThreadPause,installUserSkillArtifact,interruptTurn,listBackgroundJobs,listInteractions,recentItems,threadOverview,workspaceSection,toolItem,HISTORY_PAGE,listJobGroupDrafts,listJobWaits,listMediaDrafts,listMediaJobs,listProjectFiles,listSiteDrafts,listSiteJobs,listSiteProjects,listThreads,listTurnProjectFiles,listUserSkills,loginAccount,pauseThread,registerAccount,rejectJobGroupDraft,resumeThread,retrySiteJob,revokePortGrant,logoutAccount,markThreadRead,projectFileHistory,refreshMediaJob,renameProjectFile,respondInteraction,restoreProjectFile,setThreadArchived,stopAllThread,stopBackgroundService,unpublishSite,updateAccountProfile,getAccountTurnPriority,updateAccountTurnPriority,upload,uploadAccountAvatar,uploadProjectFile,cancelMediaJob} from './api';
import {passwordError,passwordHint,repeatError,usernameError,usernameHint} from './account-fields';
import MediaPreview from './MediaPreview';
import MediaModelChoice from './MediaModelChoice';
import ChatSkillPicker from './ChatSkillPicker';
import {sourceGroups} from './research-sources';
import {displayJobWaits} from './import-waits';
import {modelHealthLabel,loadModelChoice,saveModelChoice} from './model-choice';
import brandMark from './assets/brand/vela-mark.svg?no-inline';
import codexIcon from './assets/harness/codex.png';
import claudeIcon from './assets/harness/claude.svg';
import deepseekIcon from './assets/harness/deepseek.ico';
import {activityTiming,formatDuration,timestamp} from './activity-time';
import {indexModelActivityRounds,modelActivityTitle,modelCharacterTotals,turnOutputProgress} from './harness-model-rounds';
import {attachmentMime,mediaSource,previewKind,previewable} from './file-preview';
import {visibleNetworkAccess} from './network-access';
import {attachWJ} from './wj';
import {coversTextDelta,jobWaitCounts,groupTranscriptItems,turnExchanges,runningExchangeIndex,mergeLiveTranscript,mergeModelCharacterProgress,recordLiveTranscript,recordModelCharacterProgress} from './live-transcript';
import {withoutCitationMarkers} from './public-agent-text';
import {ModelCharacterCount,TurnOutputLabel,unicodeCharacterCount} from './animated-number';
import {environmentStageLabel,preModelStageLabel,queuedStageLabel} from './environment-stage';
import {mergeTurnStateEvents,recordTurnStateEvent,shouldQueueNextTurn} from './turn-state';
import {preserveEqualRows,reuseSnapshotRows} from './polling-state';
import {useAutomaticRecovery,usePersistentFailure} from './recovery-refresh';
import './styles.css';
import './mobile.css';
import './enhancements.css';
import './vela.css';
import './studio.css';
import './sent-files.css';
import './examples.css';
import './surfaces.css';
import './workspace-layout.css';
import {Activity as ActivityIcon} from 'lucide-react';
import {StatusChip,WorkspaceTabs,WorkspaceDivider,useWorkspace} from './WorkspaceLayout';
import {ModeLink,HistorySearch,OtherHistory,Motion,Examples} from './Vela';

const terminalStates=new Set(['COMPLETED','WAITING_USER','FAILED','CANCELLED','PAUSED']);
const activityTypes=new Set(['reasoning','plan','command','tool','file_change','warning','error']);
const COMPOSITION_SEND_GUARD_MS=24;
const statusLabels={QUEUED:'已排队',RESTORING:'恢复环境',STARTING:'启动沙箱',RUNNING:'正在工作',AWAITING_USER:'等待你的操作',DRAINING_INPUTS:'处理已收到的消息',CHECKPOINTING:'保存环境',CLEANING:'正在收尾',WAITING_USER:'等待回复',COMPLETED:'已完成',FAILED:'失败',CANCELLED:'已停止',PAUSED:'已暂停'};
const stageLabels={queued:'排队中',sandbox_wait:'等待沙箱',environment_restore:'准备运行环境',harness:'Harness 执行',provider:'Provider 处理',collection:'收集成果',recovery:'恢复执行',blocked:'需要处理',completed:'已完成',cancelled:'已停止'};
const harnessLabels={claude:'Claude',codex:'Codex',deepseek:'DeepSeek'};
const harnessIcons={codex:codexIcon,claude:claudeIcon,deepseek:deepseekIcon};
const mediaModeLabels={text_to_image:'文生图',reference_image:'参考图编辑',text_to_video:'文生视频',first_frame:'首帧生视频',first_last_frame:'首尾帧生视频',multimodal_reference:'多模态参考',edit_video:'视频编辑',extend_video:'视频延长',text_to_audio:'预置音色语音',reference_voice:'参考音色语音',text_to_model:'文本生成 3D',image_to_model:'图片生成 3D',multiview_to_model:'多视图生成 3D',texture_model:'重绘 3D 贴图',decimate_model:'3D 减面',convert_model:'3D 格式转换'};
const mediaReferenceLabels={reference_image:'参考图',reference_video:'参考视频',reference_audio:'参考音频',first_frame:'首帧',last_frame:'尾帧',front_view:'正视图',left_view:'左视图',back_view:'背视图',right_view:'右视图'};
const mediaUsageLabels={subject:'主体',style:'风格',composition:'构图',action:'动作',camera:'运镜',audio:'声音',edit_source:'编辑源',extend_source:'延长源'};
const mediaErrorLabels={provider_input_invalid:'输入参数或素材规格不符合生成服务要求',provider_content_policy_rejected:'内容被生成服务策略拒绝，请修改内容后重试',provider_authentication_failed:'生成服务鉴权失败，需要管理员处理',provider_permission_denied:'当前服务账号没有所需能力',provider_rate_limited:'生成服务限流，平台将自动退避重试',provider_service_unavailable:'生成服务暂时不可用',provider_submission_outcome_unknown:'提交结果未知，平台不会重复提交',provider_processing_failed:'生成服务处理失败',provider_job_expired:'生成任务已在服务端过期',provider_result_unresolved:'生成结果暂未确认，可刷新原任务',provider_output_unavailable:'成果暂时无法下载，平台将自动重试',provider_result_invalid:'生成结果校验未通过',media_reference_policy_rejected:'参考素材被生成服务内容策略拒绝，请更换素材或改用本地处理',media_reference_unavailable:'参考素材暂时不可用',voice_clone_input_invalid:'参考音频不符合音色克隆规格',voice_clone_permission_denied:'当前服务账号没有音色克隆权限',voice_clone_failed:'参考音色提取失败'};
const mediaErrorActions={provider_input_invalid:'修改参数或素材规格后创建新任务。',provider_content_policy_rejected:'不要原样重试；更换合规内容或改用本地处理。',provider_authentication_failed:'需要管理员检查 Provider 凭据。',provider_permission_denied:'需要管理员开通对应 Provider 能力。',provider_rate_limited:'无需重复提交，平台会自动退避重试。',provider_service_unavailable:'保留当前任务，等待服务恢复后刷新。',provider_submission_outcome_unknown:'不要重复提交，等待平台核对原请求。',provider_processing_failed:'调整输入或处理方式后再创建新任务。',provider_job_expired:'检查任务规模和限制后重新创建。',provider_result_unresolved:'刷新现有任务核对结果，不要重复提交。',provider_output_unavailable:'平台会继续下载，无需重复生成。',provider_result_invalid:'该成果不能交付，请检查 Provider 输出。',media_reference_policy_rejected:'不要重试同一素材；更换素材或改用本地非生成式编辑。',media_reference_unavailable:'保留原 ProjectFile，检查素材发布状态。',voice_clone_input_invalid:'使用 10–300 秒、20 MB 内的清晰 MP3/M4A/WAV。',voice_clone_permission_denied:'需要管理员开通音色克隆权限。',voice_clone_failed:'检查参考音频清晰度和使用授权后再试。'};
const DocumentThumbnail=React.lazy(()=>import('./DocumentPreview').then(module=>({default:module.DocumentThumbnail})));
const loadModel3DPreview=()=>import('./Model3DPreview');
const SandboxWorkbench=React.lazy(()=>import('./SandboxWorkbench'));
const TaskMode=React.lazy(()=>import('./TaskMode'));
const UserSkillsPanel=React.lazy(()=>import('./UserSkillsPanel'));
const ExecutionGraphModule=React.lazy(()=>import('./ExecutionGraph'));

function ExecutionGraph(props){
 const [requested,setRequested]=useState(false);
 if(!requested)return <button ref={props.triggerRef} type="button" className={`execution-graph-trigger ${props.active?'active':''}`} title="打开运行图" aria-label="打开运行图" onClick={()=>setRequested(true)}><Workflow size={18}/></button>;
 return <React.Suspense fallback={<button type="button" disabled className="execution-graph-trigger active" aria-label="正在加载运行图"><LoaderCircle size={17}/></button>}><ExecutionGraphModule {...props} openByDefault/></React.Suspense>;
}
function HarnessIcon({harness}){return harnessIcons[harness]?<img className="harness-icon" src={harnessIcons[harness]} alt={harnessLabels[harness]} title={harnessLabels[harness]}/>:<MessageSquare size={16}/>}

function idempotencyKey(){
 const bytes=new Uint8Array(16);
 if(globalThis.crypto?.getRandomValues)globalThis.crypto.getRandomValues(bytes);
 else for(let index=0;index<bytes.length;index++)bytes[index]=Math.floor(Math.random()*256);
 bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
 return [...bytes].map(value=>value.toString(16).padStart(2,'0')).join('');
}

function relativeTime(value){const seconds=Math.max(1,(Date.now()-new Date(value).getTime())/1000);if(seconds<60)return '刚刚';if(seconds<3600)return `${Math.floor(seconds/60)} 分钟前`;if(seconds<86400)return `${Math.floor(seconds/3600)} 小时前`;return new Date(value).toLocaleDateString();}
const turnFailureTipKey=id=>`sandbox-harness:failure-tip:${id}`;
function failureTipDismissed(id){try{return Boolean(id&&localStorage.getItem(turnFailureTipKey(id))==='1')}catch{return false}}
function urlThread(){return new URLSearchParams(location.search).get('thread')||''}
function writeThreadUrl(id,mode='push'){const url=new URL(location.href);if(id)url.searchParams.set('thread',id);else url.searchParams.delete('thread');history[mode==='replace'?'replaceState':'pushState']({},'',url.pathname+url.search+url.hash)}
function defaultSettings(options){const selected=options.find(item=>item.id==='codex'&&item.available!==false)||options.find(item=>item.available!==false)||options[0],model=selected.models.find(item=>item.id===selected.default_model&&item.available!==false)||selected.models.find(item=>item.available!==false)||selected.models[0],level=model.reasoning[Math.min(1,model.reasoning.length-1)];return {harness:selected.id,model:model.id,reasoning_level:level.id}}
function availableThreadSettings(options,current){return current.model?current:defaultSettings(options)}
function groupThreads(rows){const today=[],previous=[];for(const row of rows)(Date.now()-new Date(row.updated_at).getTime()<86400000?today:previous).push(row);return {today,previous};}
function searchText(value){return String(value||'').normalize('NFKC').toLocaleLowerCase()}
function compactValue(value){if(value==null)return '';if(typeof value==='string')return value;if(typeof value==='number'||typeof value==='boolean')return String(value);if(typeof value==='object'){const selected=value.command||value.filePath||value.path||value.stdout||value.content||value.error||value.message;if(selected)return compactValue(selected);try{return JSON.stringify(value)}catch{return ''}}return ''}
function parsedToolDetail(item){const raw=item.payload?.detail||{},parse=value=>{if(typeof value!=='string')return value;try{return JSON.parse(value)}catch{return value}},detail=parse(raw),argumentsValue=parse(detail?.arguments);return typeof argumentsValue==='object'&&argumentsValue?{...detail,...argumentsValue}:detail}
function displayItem(item,turn){
 const terminal=turn&&terminalStates.has(turn.state);
 if(item.status==='in_progress'&&terminal)return {...item,status:['COMPLETED','WAITING_USER'].includes(turn.state)?'completed':'failed'};
 const nativeFailed=item.payload?.is_error||['failed','interrupted','cancelled'].includes(item.payload?.turn?.status);
 if(nativeFailed||(item.payload?.input_completed&&turn?.state==='FAILED'))return {...item,status:'failed'};
 if(item.type==='error'&&turn?.state==='FAILED'&&turn.error_message&&item.payload?.code===turn.error_code){
  return {...item,summary:failureText(turn.error_message,turn.error_action)};
 }
 return item;
}

function activityName(item,round){if(item.payload?.model_request_id)return modelActivityTitle(item,round);if(item.type==='plan')return ({'Codex response':'Codex 本轮响应','Claude response':'Claude 本轮响应','Input completed':'输入处理结果'}[item.summary]||item.summary||'执行阶段');if(item.type==='warning')return item.payload?.code||'警告';if(item.type==='error')return '执行错误';const name=String(item.summary||item.payload?.name||'').toLowerCase(),labels={bash:'执行命令',commandexecution:'执行命令',read:'读取文件',write:'写入文件',edit:'修改文件',filechange:'修改文件',read_image:'查看图片',imageview:'查看图片',job_output:'等待后台任务',todo_write:'更新任务计划'};return labels[name]||(!name||name==='tool'||name==='tool_output'?'工具调用':item.summary||item.payload?.name)}
function activityDetail(item){if(item.payload?.model_request_id){const p=item.payload;return [p.phase==='waiting'?'正在等待模型生成内容':p.first_output_ms!=null?`首输出耗时 ${formatDuration(p.first_output_ms)}`:'未收到有效输出',p.error_message||''].filter(Boolean).join(' · ')}if(item.type==='error'||item.type==='warning')return item.summary||compactValue(item.payload?.detail)||item.status;const detail=parsedToolDetail(item),command=detail?.command||detail?.cmd,description=detail?.description,resource=detail?.file_path||detail?.filePath||detail?.path,query=detail?.query;const useful=description||resource||query||(typeof command==='string'?command.split('\n').find(Boolean):'');const result=item.status==='failed'&&compactValue(item.payload?.result);return result||useful||compactValue(item.payload?.text)||({in_progress:'执行中',completed:'已完成',failed:'失败',interrupted:'已中断'}[item.status]||item.status)}
function DeferredToolDetail({item}){
 const request=useRef(null),[state,setState]=useState(null);
 useEffect(()=>()=>request.current?.abort(),[]);
 const open=async()=>{
  if(request.current)return;
  request.current=new AbortController();setState({loading:true});
  try{
   const full=await toolItem(item,request.current.signal);
   setState({detail:activityDetail(full)});
  }catch(error){if(error.name!=='AbortError')setState({error:true})}
  finally{request.current=null}
 };
 return state?.detail?<small title={state.detail}>{state.detail}</small>:<button className="load-tool-detail" disabled={state?.loading} onClick={open}>{state?.loading?<LoaderCircle className="job-wait-spinner" size={13}/>:<ChevronRight size={14}/>}{state?.loading?'加载中…':state?.error?'重试加载工具详情':'查看工具详情'}</button>;
}
function ActivityStatus({status,active}){if(status==='in_progress'&&active)return <LoaderCircle className="activity-status running" size={14} aria-label="执行中"/>;if(status==='completed')return <CircleCheck className="activity-status completed" size={14} aria-label="执行完成"/>;return <CircleX className="activity-status failed" size={14} aria-label={status==='interrupted'||status==='in_progress'?'执行中断':'执行错误'}/>}

const ThreadEntry=React.memo(function ThreadEntry({thread,selected,running,done,busy,actionBusy,archived,actions}){
 return <div className={`thread-entry ${selected?'active':''}`}><button className="thread-select" disabled={actionBusy} onClick={()=>actions.current.onSelect(thread)}><span title={running?'正在执行':done?'已完成，尚未查看':undefined} className={`thread-status ${running?'running':done?'done':''}`}>{running?'':<HarnessIcon harness={thread.harness}/>}</span><span><b title={thread.title}>{thread.title}</b><small>{harnessLabels[thread.harness]} · {running?statusLabels[thread.latest_turn_state]:relativeTime(thread.updated_at)}</small></span></button><span className="thread-actions"><button className="thread-archive" disabled={running||busy} title={running?'运行中的会话不能归档':archived?'恢复会话':'归档会话'} onClick={()=>actions.current.onArchive(thread)}>{archived?<ArchiveRestore size={13}/>:<Archive size={13}/>}</button><button className="thread-delete" disabled={running||busy} title={running?'运行中的会话不能删除':'删除会话'} onClick={()=>actions.current.onDelete(thread)}><Trash2 size={13}/></button></span></div>;
});

function Sidebar({threads,readTurns,current,onSelect,onNew,onDelete,onArchive,archived,onToggleArchive,open,onClose,busy,error}){
 const actions=useRef(null);
 useLayoutEffect(()=>{actions.current={onSelect,onDelete,onArchive}},[onSelect,onDelete,onArchive]);
 const minute=Math.floor(Date.now()/60000);
 const [query,setQuery]=useState(''),needle=searchText(query.trim()),navigationBusy=String(busy||'').startsWith('select-'),actionBusy=Boolean(busy)&&!navigationBusy;
 const filtered=useMemo(()=>needle?threads.filter(thread=>searchText([thread.title,thread.harness,harnessLabels[thread.harness],thread.model,statusLabels[thread.latest_turn_state]].join(' ')).includes(needle)):threads,[threads,needle]);
 const groups=useMemo(()=>groupThreads(filtered),[filtered,minute]);
 return <aside className={`sidebar ${open?'open':''}`}>
  <div className="sidebar-head"><button className="brand" disabled={actionBusy} onClick={onNew}><img className="brand-mark" src={brandMark} alt=""/><b>Vela</b></button><button className="icon-button mobile-only" onClick={onClose} aria-label="关闭会话列表"><X size={17}/></button></div>
  <button className="new-thread" disabled={actionBusy} onClick={onNew}><Plus size={16}/>新对话</button><ModeLink/>
  {error&&<p className="interaction-error sidebar-error" role="alert">{error}</p>}
  <HistorySearch query={query} setQuery={setQuery}/>
  <nav className="thread-list">
   <details open><summary>{archived?'归档会话':'会话列表'} <small>{filtered.length}</small></summary>
   {[['今天',groups.today],['之前',groups.previous]].map(([label,rows])=>rows.length?<section key={label}><h2>{label}</h2>{rows.map(thread=>{const running=thread.latest_turn_state&&!terminalStates.has(thread.latest_turn_state),done=thread.unread_completion===true&&readTurns.get(thread.id)!==thread.latest_turn_id;return <ThreadEntry key={thread.id} thread={thread} selected={thread.id===current?.id} running={running}
    done={done} busy={Boolean(busy)} actionBusy={actionBusy} archived={archived} actions={actions} minute={minute}/>})}</section>:null)}
   {!filtered.length&&<p className="thread-empty">{needle?'没有匹配的对话':archived?'暂无归档会话':'暂无对话'}</p>}
   </details>
   {!archived&&<OtherHistory query={query}/>}
  </nav>
  <button className={`archive-link ${archived?'active':''}`} disabled={Boolean(busy)} onClick={onToggleArchive}>{archived?<ArchiveRestore size={15}/>:<Archive size={15}/>} {archived?'返回对话':'已归档'}</button>
 </aside>;
}

function OlderSteps({items,renderRow}){
 const [expanded,setExpanded]=useState(false);
 return <details className="activity-history" onToggle={event=>setExpanded(event.currentTarget.open)}>
  <summary>较早的 {items.length} 个步骤</summary>{expanded&&items.map(renderRow)}
 </details>;
}

function RunClock({start,label,compact=false}){
 const [now,setNow]=useState(Date.now);
 useEffect(()=>{const timer=setInterval(()=>setNow(Date.now()),1000);return()=>clearInterval(timer)},[]);
 const seconds=Math.max(0,Math.floor((now-start)/1000));
 const text=String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');
 return compact?<time>{text}</time>:<span>{label}<strong>{text}</strong></span>
}

function StatusSignal({active}){
 return active?<i className="workspace-signal" aria-hidden="true"><i/><i/><i/><i/><i/></i>:<Clock3 size={15}/>;
}

function WorkspaceProgress({turn,items,graphButton,preparation,waits,files,onFiles}){
 const active=!terminalStates.has(turn.state);
 const rows=items.filter(item=>item.turn_id===turn.id);
 const activity=rows.filter(item=>activityTypes.has(item.type)).map(item=>displayItem(item,turn));
 const generated=rows.reduce((sum,item)=>sum+(item.type==='agent_message'?unicodeCharacterCount(withoutCitationMarkers(item.summary)):0),0);
 const counts=modelCharacterTotals(rows),received=Math.max(generated,counts.response);
 const rounds=indexModelActivityRounds(activity);
 const running=activity.filter(item=>item.status==='in_progress');
 const step=running.at(-1);
 const queued=turn.state==='QUEUED'&&!turn.admitted_at;
 const start=timestamp(queued?turn.created_at:turn.admitted_at);
 const elapsed=timestamp(turn.updated_at)-start;
 const stage=preModelStageLabel(turn,preparation);
 const phase=environmentStageLabel(turn)||queuedStageLabel(turn,preparation);
 const label=phase||(turn.state==='RUNNING'&&turn.public_activity?.title)||
  (running.length>1?`正在执行 ${running.length} 个步骤`:step?activityName(step,rounds.get(step.id)):received?'':stage);
 return <div className={'workspace-progress run-panel'+(active?' is-running':'')}>
  <div className="progress-intro">
   <div className="run-label"><StatusSignal active={active}/><span>{statusLabels[turn.state]||turn.state}</span></div>
   {active&&label&&<h3 className={!received?'agent-environment-progress':''}>{label}</h3>}
   <div className="run-stats">
    {Number.isFinite(start)&&(active?<RunClock start={start} label={queued?'已排队':'已运行'}/>:elapsed>=0&&<span>本轮耗时<strong>{formatDuration(elapsed)}</strong></span>)}
    {rounds.size>0&&<span>模型调用<strong>{rounds.size}<em>轮</em></strong></span>}
    {received>0&&<ModelCharacterCount identity={turn.id} responseCount={counts.response} outputCount={generated}
      className="agent-character-progress" animateFromZero={active} metrics/>}
   </div>
   <button type="button" className="run-graph" onClick={()=>graphButton.current?.click()}><Workflow size={15}/>查看运行图<ChevronRight size={14}/></button>
  </div>
  <Activity items={activity} active={active} endedAt={turn.updated_at} docked/>
  <JobWaitSteps waits={waits.filter(item=>item.turn_id===turn.id)}/>
  {files.length>0&&<button className="workspace-files-link" onClick={onFiles}><File size={15}/>查看项目文件 · {files.length}<ChevronRight size={14}/></button>}
 </div>;
}

function Activity({items,active,endedAt,completed,docked=false}){
 const [now,setNow]=useState(Date.now());
 const successfulRetries=useMemo(()=>laterSuccessfulCommands(items),[items]);
 const timing=active&&items.some(item=>item.status==='in_progress');
 useEffect(()=>{if(!timing)return;setNow(Date.now());const timer=setInterval(()=>setNow(Date.now()),1000);return()=>clearInterval(timer)},[timing]);
 if(!items.length)return null;
 const running=items.filter(item=>item.status==='in_progress'),history=items.filter(item=>item.status!=='in_progress'),modelRounds=indexModelActivityRounds(items);
 const progress=active?`正在执行 ${running.length} · 已记录 ${history.length}`:`${history.length} 个执行步骤`;
 const summary=`${modelRounds.size?`模型 ${modelRounds.size} 轮 · `:''}${progress}`;

 const row=item=>{const failed=item.type==="tool"&&item.status==="failed",elapsed=activityTiming(item,active,now,endedAt),detail=failed?"":activityDetail(item),modelStreaming=item.payload?.model_request_id&&item.payload?.phase==='streaming';return <div className={`activity-row ${item.status}`} key={item.id}><ActivityStatus status={item.status} active={active}/><span><b>{activityName(item,modelRounds.get(item.id))}</b>{item.payload?._detail_deferred?<DeferredToolDetail item={item}/>:failed?<ToolFailure item={item} laterSuccess={successfulRetries.has(item.id)}/>:modelStreaming?<ModelCharacterCount identity={item.payload.model_request_id} responseCount={item.payload.response_characters} outputCount={item.payload.output_characters} label={detail} className="activity-model-progress"/>:<small title={detail}>{detail}</small>}</span><time className={`activity-duration ${elapsed.running?'running':''}`} aria-label={elapsed.label}>{elapsed.label}</time></div>};
 const runningMiddle=running.length>5?running.slice(2,-3):[],runningStart=runningMiddle.length?running.slice(0,2):running,runningEnd=runningMiddle.length?running.slice(-3):[];
 const olderHistory=history.length>8?history.slice(0,-8):[],recentHistory=olderHistory.length?history.slice(-8):history;
 return <details className="activity" open={docked}><summary><span className={running.length?'activity-pulse':''}></span>{completed&&<span className="run-finished"><CircleCheck size={14}/>已完成</span>}<b>{summary}</b><ChevronDown size={14}/></summary><div>
  {running.length>0&&<section className="activity-group running"><h3>执行中</h3>{runningStart.map(row)}{runningMiddle.length>0&&<details className="activity-history"><summary>另有 {runningMiddle.length} 个正在执行</summary>{runningMiddle.map(row)}</details>}{runningEnd.map(row)}</section>}
  {history.length>0&&<section className="activity-group history"><h3>执行记录</h3>{olderHistory.length>0&&<OlderSteps items={olderHistory} renderRow={row}/>}{recentHistory.map(row)}</section>}
 </div></details>;
}

function waitDetail(wait,{capacity,queued,executing}=jobWaitCounts(wait)){
 const progress=wait.progress||{};
 const counts=[[progress.succeeded,'成功'],[progress.failed,'失败'],[progress.cancelled,'已取消'],
  [progress.blocked,'受阻'],[progress.unknown,'待对账'],[progress.paused,'已暂停'],
  [executing,'执行中'],[queued,'排队中'],[capacity,'等待执行环境']];
 return counts.filter(([n])=>n>0).map(([n,label])=>`${n} ${label}`).join(' · ');
}

function importIssue({progress:p}){
 return Boolean(p.failed||p.unknown||p.cancelled||p.blocked);
}

function ImportWait({wait,detail}){
 const {state,progress:p,duration_ms:duration}=wait;
 const issue=importIssue(wait);
 const running=state==='RUNNING',paused=state==='PAUSED';
 const label=running?'正在导入素材':paused?'素材导入已暂停':issue?'素材导入已结束':'素材导入完成';
 return <details className={`import-wait${issue?' has-issue':''}`}>
  <summary className={`job-wait-step ${state.toLowerCase()}`}>
   {issue?<CircleAlert size={14}/>:running?<LoaderCircle className="job-wait-spinner" size={14}/>:
    paused?<Pause size={14}/>:<CircleCheck size={14}/>}
   <span className="import-wait-line">
    <b>{label} · {p.terminal}/{p.total}</b>
    {duration!=null&&<small>耗时 {formatDuration(duration<1000?duration:Math.round(duration/1000)*1000)}</small>}
    <span className="import-toggle"><span>展开<span>详情</span></span><span>收起<span>详情</span></span><ChevronDown size={13}/></span>
    {(issue||running||paused)&&<small className="import-counts">{detail}</small>}
   </span>
  </summary>
  <ol>{wait.imports.map((item,index)=><li key={item.id} className={importIssue(item)?'has-issue':''}>
   <span>{item.title||`素材 ${index+1}`}</span><span>{waitDetail(item)}</span>
  </li>)}</ol>
 </details>;
}

function JobWaitSteps({waits}){
 if(!waits.length)return null;
 return <div className="job-wait-steps" aria-label="子任务等待进度">{waits.map(wait=>{
  const running=wait.state==='RUNNING',paused=wait.state==='PAUSED';
  const progress=wait.progress||{terminal:0,total:0};
  const counts=jobWaitCounts(wait);
  const {capacity,queued,executing}=counts;
  const detail=waitDetail(wait,counts);
  if(wait.imports)return <ImportWait key={wait.id} wait={wait} detail={detail}/>;
  const title=paused?'子任务已暂停':!running?'全部子任务已返回':
   !executing&&queued&&!capacity?'子任务排队中':!executing&&capacity&&!queued?'等待可用执行环境':'正在等待全部子任务返回';
  return <div className={`job-wait-step ${running?'running':paused?'paused':'completed'}`} key={wait.id}>
   {running?<LoaderCircle className="job-wait-spinner" size={14} aria-label="正在等待"/>:
    paused?<Pause size={14} aria-label="等待已暂停"/>:<CircleCheck size={14} aria-label="等待完成"/>}
   <span><b>{title} · {progress.terminal}/{progress.total}</b><small>{detail||'等待子任务开始'}</small></span>
  </div>;
 })}</div>;
}

function mediaArtifact(item){const value={name:item.summary,mime:item.payload?.mime||'',source:item.attachmentUrl?'attachment':'artifact'},kind=previewKind(value);return ['image','video','model3d','site','pdf','presentation','document','spreadsheet'].includes(kind)}
function artifactSize(item){const size=item.payload?.size||0;return item.attachmentUrl?uploadBytes(size):size>=1048576?`${(size/1048576).toFixed(1)} MB`:size?`${Math.max(1,Math.ceil(size/1024))} KB`:''}
const uploadBytes=value=>{const size=Number(value)||0;return size>=1073741824?`${(size/1073741824).toFixed(2)} GB`:size>=1048576?`${(size/1048576).toFixed(1)} MB`:size>=1024?`${(size/1024).toFixed(1)} KB`:`${size} B`};
function artifactDisplayName(item){const name=item.summary||'artifact',stem=name.replace(/\.[^.]+$/,'').toLowerCase(),generic=['artifact','candidate','foreground','mask','output','result'].includes(stem),job=item.payload?.local_job_id;return generic&&job?`${job}-${name}`:name}
function VideoThumbnail({src,name}){return <video src={src} aria-label={name} preload="metadata" muted playsInline onLoadedMetadata={event=>{const video=event.currentTarget;if(Number.isFinite(video.duration)&&video.duration>0)video.currentTime=Math.min(.12,video.duration/10)}}/>}
function ArtifactRow({item,onOpen}){
 const attachment=item.attachmentUrl;
 const id=attachment?item.id:item.payload?.artifact_id;
 const url=attachment||apiUrl(`artifacts/${id}`),inline=`${url}?inline=true`;
 const displayName=artifactDisplayName(item),mime=item.payload?.mime||'application/octet-stream';
 const name=displayName+(item.payload?.partial?'（未完成任务的文件）':'');
 const base={id,source:attachment?'attachment':'artifact',name:displayName,mime,url:inline,download:url,
  previewUrl:attachment?`${url}?preview=true`:apiUrl(`previews/artifact/${id}`)};
 const kind=previewKind(base),value=kind==='site'?{...base,url:apiUrl(`artifacts/${id}/site-preview/`)}:base;
 const image=kind==='image',video=kind==='video',model3d=kind==='model3d',site=kind==='site';
 const document=['pdf','presentation','document','spreadsheet'].includes(kind);
 const skillPackage=!attachment&&displayName.toLowerCase().endsWith('.skill.zip');
 const labels={pdf:'PDF',presentation:'演示文稿',document:'Word',spreadsheet:'Excel',model3d:'3D 模型',site:'互动站点'};
 const [thumbnailFailed,setThumbnailFailed]=useState(false);
 const [skillInstall,setSkillInstall]=useState({state:'idle',message:''});
 useEffect(()=>{if(!model3d)return;const start=()=>loadModel3DPreview(),idle=globalThis.requestIdleCallback?.(start,{timeout:1500}),timer=idle==null?setTimeout(start,250):null;return()=>{if(idle!=null)globalThis.cancelIdleCallback?.(idle);if(timer)clearTimeout(timer)}},[model3d]);
 if(skillPackage)return <article className="skill-artifact"><span className="skill-artifact-icon"><Box size={18}/></span><span><b>{name}</b><small>{skillInstall.state==='installed'?skillInstall.message:'Agent 创建的个人 Skill 包 · '+artifactSize(item)}</small>{skillInstall.state==='error'&&<em role="alert">{skillInstall.message}</em>}</span><a href={url} download title="下载 Skill 包"><Download size={13}/></a><button disabled={['installing','installed'].includes(skillInstall.state)} onClick={async()=>{setSkillInstall({state:'installing',message:''});try{const installed=await installUserSkillArtifact(id);setSkillInstall({state:'installed',message:`已保存 ${installed.name} · v${installed.active_version}${installed.default_enabled?' · 默认启用':''}`});dispatchEvent(new CustomEvent('user-skill-installed'))}catch(error){setSkillInstall({state:'error',message:error.message||'保存失败，请重试'})}}}>{skillInstall.state==='installing'?<><LoaderCircle size={13}/>保存中</>:skillInstall.state==='installed'?<><CircleCheck size={13}/>已保存</>:skillInstall.state==='error'?'重试保存':'保存到我的 Skill'}</button></article>;
 if(image||video||model3d||site||document)return <article className={`artifact-media ${document?'artifact-document-media':''} ${model3d?'artifact-model3d-media':''} ${site?'artifact-site-media':''}`}><button className="artifact-preview" aria-label={`预览 ${item.summary}`} onPointerEnter={()=>model3d&&loadModel3DPreview()} onFocus={()=>model3d&&loadModel3DPreview()} onClick={()=>onOpen(value)}><span className="artifact-thumbnail" onErrorCapture={()=>setThumbnailFailed(true)}>{thumbnailFailed?<span className="thumbnail-failed"><File size={23}/>暂无缩略图</span>:image?<img src={mediaSource(inline)} alt={item.summary} loading="lazy"/>:video?<VideoThumbnail src={mediaSource(inline)} name={item.summary}/>:model3d?<span className="model3d-thumbnail"><Box size={32}/><small>GLB</small></span>:site?<span className="site-thumbnail"><Globe2 size={30}/><small>HTML</small></span>:<React.Suspense fallback={<span className="document-thumbnail-loading">正在生成预览</span>}><DocumentThumbnail value={value} kind={kind}/></React.Suspense>}<span className="artifact-open"><Maximize2 size={13}/></span>{video&&<span className="artifact-play"><Play size={17} fill="currentColor"/></span>}</span><span className="artifact-caption"><b title={name}>{name}</b><small>{video?'视频':image?'图片':labels[kind]}{artifactSize(item)?` · ${artifactSize(item)}`:''}</small></span></button><a className="artifact-download" href={url} download title={`下载 ${item.summary}`} aria-label={`下载 ${item.summary}`}><Download size={13}/></a></article>;
 if(attachment){
  const type=kind==='audio'?'音频':kind==='text'?'文本':name.includes('.')?name.split('.').pop().toUpperCase():'文件';
  const caption=<>{kind==='audio'?<AudioLines size={17}/>:<File size={17}/>}<span><b title={name}>{name}</b><small>{type} · {artifactSize(item)}</small></span></>;
  const download=<a href={url} download aria-label={`下载 ${name}`} title={`下载 ${name}`}><Download size={15}/></a>;
  return previewable(value)?<article className="artifact-row sent-file">
   <button onClick={()=>onOpen(value)} aria-label={`预览 ${name}`}>{caption}</button>{download}
  </article>:<a className="artifact-row" href={url} download aria-label={`下载 ${name}`}>{caption}<Download size={15}/></a>;
 }
 return previewable(value)?<button className="artifact-row artifact-document" onClick={()=>onOpen(value)}><File size={16}/><span><b>{name}</b><small>{mime} · {artifactSize(item)}</small></span><Maximize2 size={14}/></button>:<a className="artifact-row" href={url} download><File size={16}/><span><b>{name}</b><small>{mime} · {artifactSize(item)}</small></span><Download size={14}/></a>
}
function ArtifactCollection({items,onOpen}){const media=items.filter(mediaArtifact),files=items.filter(item=>!mediaArtifact(item));return <>{media.length>0&&<div className="artifact-gallery">{media.map(item=><ArtifactRow key={item.id} item={item} onOpen={onOpen}/>)}</div>}{files.map(item=><ArtifactRow key={item.id} item={item} onOpen={onOpen}/>)}</>}

function InteractionCard({interaction,onRespond}){
 const [answers,setAnswers]=useState(interaction.response?.answers||{}),[submission,setSubmission]=useState(null),[error,setError]=useState(''),submissionRef=useRef(null);
 const request=interaction.request||{},pending=['pending','responding'].includes(interaction.status),editable=interaction.status==='pending'&&!submission,expired=interaction.status==='expired';
 const response=editable||expired?null:submission||interaction.response;
 const confirming=interaction.status==='responding'||(pending&&!!submission);
 const ApprovalIcon=interaction.kind==='approval'?CircleAlert:MessageSquare;
 const skillAction=['enable','disable','delete'].includes(request.skill_action)?request.skill_action:'';
 const skillSlug=typeof request.skill_slug==='string'?request.skill_slug:'';
 const skillActionLabel={enable:'启用',disable:'禁用',delete:'删除'}[skillAction]||'';
 useEffect(()=>{if(interaction.status!=='pending'){submissionRef.current=null;setSubmission(null)}},[interaction.status]);
 const submit=async action=>{if(submissionRef.current||interaction.status!=='pending')return;const value={idempotency_key:idempotencyKey(),action,answers:{...answers}};submissionRef.current=value;setSubmission(value);setError('');try{await onRespond(interaction,value)}catch(cause){submissionRef.current=null;setSubmission(null);setError(cause.message||'提交失败')}};
 const questions=(request.questions||[]).length?request.questions:[{id:'answer',question:request.prompt||'请补充信息',options:request.options||[]}];
 const responseSummary=response?.action?(interaction.kind==='approval'?(response.action==='approve'?(skillAction?(pending?`正在确认${skillActionLabel}`:`已${skillActionLabel}`):'允许'):'拒绝'):Object.values(response.answers||{}).filter(Boolean).join(' · ')):'';
 return <section className={`interaction-card ${pending?'pending':'resolved'}`}>
  <header><span className="interaction-icon"><ApprovalIcon size={18}/></span>
   <b>{interaction.kind==='approval'?'需要确认':'需要你的回答'}</b>
   <small>{expired?'已失效':confirming?'等待确认送达':editable?'等待操作':'已响应'}</small>
  </header>
  <p>{skillAction?`${skillActionLabel}你的个人 Skill「${skillSlug}」？${skillAction==='disable'?'禁用后不会用于新的对话，但可以重新启用。':skillAction==='delete'?'删除后将从列表中移除，已开始的任务仍保留冻结版本。':'启用后可用于新的对话。'}`:request.prompt||'Harness 正在等待用户输入'}</p>
  {editable&&interaction.kind==='question'&&<div className="interaction-fields">{questions.map((question,index)=>{
   const id=String(question.id||question.name||index),options=question.options||[];
   return <label key={id}><span>{question.question||question.header||question.label||`问题 ${index+1}`}</span>{options.length?
    <select value={answers[id]||''} onChange={event=>setAnswers({...answers,[id]:event.target.value})}><option value="">请选择</option>{options.map(option=>{const value=typeof option==='string'?option:option.value||option.label;return <option value={value} key={value}>{typeof option==='string'?option:option.label||option.value}</option>})}</select>:
    <input value={answers[id]||''} onChange={event=>setAnswers({...answers,[id]:event.target.value})}/>}</label>;
  })}</div>}
  {editable&&<div className="interaction-actions">{interaction.kind==='approval'?<><button onClick={()=>submit('reject')}>拒绝</button><button className="primary" onClick={()=>submit('approve')}>允许</button></>:<button className="primary" disabled={!Object.values(answers).some(Boolean)} onClick={()=>submit('answer')}>提交回答</button>}</div>}
  {expired&&<div className="interaction-expired">本轮已结束。{interaction.kind==='question'?'可在下方输入框继续回复。':'如需继续，请重新发起确认。'}</div>}
  {(confirming||interaction.status==='responded')&&<div className="interaction-receipt" role="status">{pending?<LoaderCircle className="job-wait-spinner" size={14}/>:<CircleCheck size={14}/>}<span><b>{pending?'正在确认送达':'已记录'}</b>{responseSummary&&<small>{responseSummary}</small>}</span></div>}
  {editable&&error&&<div className="interaction-error" role="alert">{error}</div>}
 </section>;
}

function SentFiles({message,onOpen}){
 const [expanded,setExpanded]=useState(false);
 const files=message.payload?.attachments;
 if(!Array.isArray(files)||!files.length)return null;
 const path=`threads/${encodeURIComponent(message.thread_id)}/items/${encodeURIComponent(message.id)}/attachments`;
 const visible=expanded?files:files.slice(0,8);
 const items=visible.map((file,index)=>({
  id:`${message.id}-${index}`,summary:file.name,attachmentUrl:apiUrl(`${path}/${index}`),
  payload:{mime:attachmentMime(file),size:file.size}
 }));
 return <section className="sent-files" aria-label={`已发送的附件，共 ${files.length} 个`}>
  <ArtifactCollection items={items} onOpen={onOpen}/>
  {files.length>8&&<div className="sent-files-more">
   <button aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
    {expanded?'收起附件':`查看其余 ${files.length-8} 个附件`}{expanded?<ChevronUp size={14}/>:<ChevronDown size={14}/>}
   </button>
  </div>}
 </section>;
}

const sameRows=(a,b)=>a===b||(a.length===b.length&&a.every((row,index)=>row===b[index]));
const TranscriptMarkdown=React.memo(AgentMarkdown,(a,b)=>a.streaming===b.streaming&&a.text===b.text&&a.files===b.files&&
 a.onPreview===b.onPreview&&sameRows(a.artifacts,b.artifacts));

function UserMessage({item,turn,onArtifact}){
 const status=item.payload?.input_status||(item.status==='failed'?'failed':item.status==='completed'?'applied':'pending');
 const appended=Boolean(item.payload?.input_id);
 const laterFailure=status==='applied'&&appended&&turn?.state==='FAILED';
 const label=status==='failed'?'未能确认处理，请核对后重试':
  status==='unknown'?'送达状态待确认，请稍后检查':
  status==='pending'?'消息已记录，等待处理':
  laterFailure?(turn.error_code==='model_rate_limited'?'消息已处理，但本轮后续执行因限流失败':'消息已处理，但本轮后续执行失败'):'';
 const waiting=!appended&&turn?.state==='QUEUED'&&turn.queue_reason==='previous_turn';
 const delivered=appended&&status==='delivered'&&turn&&!terminalStates.has(turn.state);
 return <>
  <SentFiles message={item} onOpen={onArtifact}/>
  <div className="user-message">{item.summary}
   {label&&<small className={`input-status ${laterFailure?'applied-warning':status}`}>{label}</small>}
   {waiting&&<small className="append-receipt" role="status"><Clock3 size={12}/>已排队，等待前一轮完成</small>}
   {delivered&&<small className="append-receipt"><CircleCheck size={12}/>已追加到本轮</small>}
  </div>
 </>;
}

// Live counts change a single request. Keep all other turns and markdown trees mounted.
const ResearchSources=React.lazy(()=>import('./ResearchSources'));
const TranscriptTurn=React.memo(function TranscriptTurn({group,turn,inDock,projectFiles,readingHistory,
 turnWaits,turnInteractions,onInteraction,onArtifact,bindings,draft}){
 const activity=group.items.filter(item=>activityTypes.has(item.type)).map(item=>displayItem(item,turn));
 const active=turn&&!terminalStates.has(turn.state);
 const artifacts=group.items.filter(item=>item.type==='artifact');
 const exchanges=turnExchanges(group.items);
 const runningReply=runningExchangeIndex(exchanges,turn);
 return <section className="turn">
  {exchanges.map(({id,user,replies,artifacts:files},position)=><React.Fragment key={id}>
   {user&&<UserMessage item={user} turn={turn} onArtifact={onArtifact}/>}
   {(position===runningReply&&!replies.length?[null]:replies).map((item,index)=>
    <div className={`agent-message ${item?.status==='in_progress'?'streaming':''}`} key={index===0?'first':item.id}>
    {index===0?<div className="agent-avatar" data-running={position===runningReply||undefined}><HarnessIcon harness={turn?.harness}/></div>:<div className="agent-avatar-spacer" aria-hidden="true"/>}
    {item&&<TranscriptMarkdown streaming={Boolean(!readingHistory&&active&&item.status==='in_progress')}
     text={item.summary} artifacts={artifacts} files={projectFiles||[]} onPreview={onArtifact}/>}
   </div>)}
   {position<exchanges.length-1&&<ArtifactCollection items={files} onOpen={onArtifact}/>}
  </React.Fragment>)}
  {bindings.length>0&&<React.Suspense fallback={null}>
   {bindings.map(binding=><ResearchSources key={binding.id} binding={binding} draft={draft}/>)}
  </React.Suspense>}
  {!inDock&&<JobWaitSteps waits={turnWaits}/>}
  {turnInteractions.map(interaction=><InteractionCard key={interaction.id} interaction={interaction} onRespond={onInteraction}/>)}
  <ArtifactCollection items={exchanges.at(-1)?.artifacts||[]} onOpen={onArtifact}/>
  {!inDock&&!active&&activity.length>0&&<div className="run-panel history-record">
   <Activity items={activity} active={false} endedAt={turn?.updated_at} completed={turn?.state==='COMPLETED'}/>
  </div>}
 </section>;
},(a,b)=>a.turn===b.turn&&a.readingHistory===b.readingHistory&&a.inDock===b.inDock&&a.projectFiles===b.projectFiles&&
 a.onInteraction===b.onInteraction&&a.onArtifact===b.onArtifact&&sameRows(a.group.items,b.group.items)&&
 sameRows(a.turnWaits,b.turnWaits)&&sameRows(a.turnInteractions,b.turnInteractions)&&
 a.draft===b.draft&&a.bindings.length===b.bindings.length&&
 a.bindings.every((v,i)=>v.id===b.bindings[i].id&&v.source===b.bindings[i].source));

function indexByTurn(rows){
 const index=new Map();
 for(const row of rows){
  if(!index.has(row.turn_id))index.set(row.turn_id,[]);
  index.get(row.turn_id).push(row);
 }
 return index;
}

const Transcript=React.memo(function Transcript({referenceThread,jobGroupDrafts,draft,dockedTurn,clicked,hasOlder,loadOlder,loadingOlder,items,turns,interactions,projectFiles,jobWaits,onInteraction,onArtifact}){
 const root=useRef(null),[readingHistory,setReadingHistory]=useState(false);
 useLayoutEffect(()=>observeConversation(root.current,clicked),[clicked]);
 useEffect(()=>{
  const node=root.current;
  function revealMatch(){
   const selection=window.getSelection();
   if(!selection||selection.isCollapsed||selection.anchorNode!==selection.focusNode)return;
   const preview=selection.anchorNode?.parentElement?.closest('.message-text-preview');
   if(!preview||!node.contains(preview))return;
   const bounds=node.getBoundingClientRect(),match=selection.getRangeAt(0).getBoundingClientRect();
   if(match.bottom<bounds.top||match.top>bounds.bottom){
    node.scrollTop+=match.top-bounds.top-node.clientHeight/3;
   }
  }
  document.addEventListener('selectionchange',revealMatch);
  return()=>document.removeEventListener('selectionchange',revealMatch);
 },[]);
 const turnById=useMemo(()=>new Map(turns.map(turn=>[turn.id,turn])),[turns]);
 // The single content block stays in chronological DOM order. A reversed
 // scroll container has its origin at the newest edge, even before first paint.
 const onScroll=event=>setReadingHistory(event.currentTarget.scrollTop < -1);
 const latest=()=>{root.current.scrollTop=0;setReadingHistory(false)};
 // On engines without scroll anchoring, preserve the distance from the
 // start of history when content below the reader grows or the viewport resizes.
 useLayoutEffect(()=>{
  if(!readingHistory||globalThis.CSS?.supports?.('overflow-anchor','auto'))return;
  const node=root.current,content=node.querySelector('.transcript-inner');
  let extent=node.scrollHeight-node.clientHeight;
  const observer=new ResizeObserver(()=>{
   if(!node.clientHeight)return;
   const next=node.scrollHeight-node.clientHeight;
   if(next!==extent&&node.scrollTop < -1)node.scrollTop+=extent-next;
   extent=next;
  });
  observer.observe(node);observer.observe(content);
  return()=>observer.disconnect();
 },[readingHistory]);
 const groups=useMemo(()=>groupTranscriptItems(items),[items]);
 const research=useMemo(()=>referenceThread?sourceGroups(jobGroupDrafts,referenceThread):new Map(),[jobGroupDrafts,referenceThread]);
 const interactionsByTurn=useMemo(()=>indexByTurn(interactions),[interactions]);
 const waitsByTurn=useMemo(()=>indexByTurn(jobWaits),[jobWaits]);
 return <><div className="transcript" data-reading-history={readingHistory} ref={root} onScroll={onScroll}>
  <div className="transcript-inner">{hasOlder&&<button type="button" className="older-messages" disabled={loadingOlder==='loading'} onClick={loadOlder}>{loadingOlder==='loading'?'正在加载…':loadingOlder==='failed'?'历史消息加载失败，点击重试':'加载更早的消息'}</button>}{!items.length?<div className="welcome"><div className="welcome-mark"><img src={brandMark} alt=""/></div><h1>今天想做什么？</h1></div>:groups.map(group=>{
   const turn=turnById.get(group.turnId);
   return <TranscriptTurn key={group.turnId} group={group} turn={turn} readingHistory={Boolean(readingHistory&&turn&&!terminalStates.has(turn.state))}
    inDock={group.turnId===dockedTurn} projectFiles={projectFiles}
    turnInteractions={interactionsByTurn.get(group.turnId)||[]}
    turnWaits={waitsByTurn.get(group.turnId)||[]} bindings={research.get(group.turnId)||[]} draft={draft}
    onInteraction={onInteraction} onArtifact={onArtifact}/>;
  })}</div></div>
  {readingHistory&&<div className="latest-anchor"><button className="latest" onClick={latest}><ArrowDown size={14}/>回到最新</button></div>}
 </>;
});

function SendMode({wait,onChange,disabled}){
 return <label className={`send-mode ${wait?'is-waiting':''}`} title={wait?'等待当前回复完成后发送':'立即追加到当前回复'}>
  {wait?<Clock3 size={14}/>:<Plus size={14}/>}
  <span aria-hidden="true">{wait?'回复后发送':'立即追加'}</span>
  <ChevronDown size={13}/>
  <select aria-label="发送方式" disabled={disabled} value={wait?'queue':'append'}
   onChange={event=>onChange(event.target.value==='queue')}>
   <option value="append">立即追加</option>
   <option value="queue">等待当前回复完成后发送</option>
  </select>
 </label>;
}

// The skill catalog belongs to the account. Only the editor and its local
// controls need a new identity when the user switches conversations.
const ReferenceCatalog=React.lazy(()=>import('./ReferenceCatalog'));

function DraftEditor({draft,referenceEnabled,referenceThread,referenceTurn,skills,setSkills,attachmentPolicy,modelControls,modelWarning,selectedModel,home,disabled,running,activeTurnId,queueNext,harnessLocked,onSend,onStop,stopping}){
 const [library,setLibrary]=useState('closed');
 const unavailable=useCallback(()=>setLibrary('unavailable'),[]);
 const {text,files,selectedSkills,submitting,error,rejection,waitFor}=React.useSyncExternalStore(draft.subscribe,draft.read);
 const {setText,setFiles,setSelectedSkills,setSubmitting,setError,setRejection,setWaitFor,reservedNames,schedule}=draft;
 const wait=Boolean(activeTurnId&&waitFor===activeTurnId);
 useEffect(()=>{if(waitFor&&waitFor!==activeTurnId)setWaitFor(null)},[activeTurnId,waitFor,setWaitFor]);
 const draftInput=useRef(null),[previous,setPrevious]=useState(null);
 useEffect(()=>{if(!home)setPrevious(null)},[home]);
 function fill(value){
  setText(value);
  requestAnimationFrame(()=>draftInput.current?.focus());
 }
 const [composing,setComposing]=useState(false);const composition=useRef(false),compositionEndedAt=useRef(-Infinity),pointerStartedDuringComposition=useRef(false),uploading=files.some(item=>item.status==='uploading'||item.status==='pending');
 useEffect(()=>setSelectedSkills(current=>current.filter(id=>skills.some(skill=>skill.id===id&&skill.active_version))),[skills]);
 const skillDeleted=skillId=>{
  setSkills(current=>current.filter(skill=>skill.id!==skillId));
  setSelectedSkills(current=>current.filter(id=>id!==skillId));
  dispatchEvent(new CustomEvent('user-skill-installed'));
 };
 const uploadOne=async item=>{setFiles(current=>current.map(value=>value.id===item.id?{...value,status:'uploading',error:'',loaded:0,total:item.file.size,percent:0}:value));try{const remote=await upload(item.file,progress=>setFiles(current=>current.map(value=>value.id===item.id?{...value,...progress}:value)));setFiles(current=>current.map(value=>value.id===item.id?{...value,remote,status:'succeeded',loaded:item.file.size,total:item.file.size,percent:100}:value))}catch(value){setFiles(current=>current.map(entry=>entry.id===item.id?{...entry,status:'failed',error:value.message||'上传失败'}:entry))}};
 // Reserve names synchronously across paste events, including a pending send
 // whose files may return to the draft if submission fails.
 const limits=attachmentLimits(attachmentPolicy);
 const queue=item=>schedule(item,limits.parallel,entry=>reservedNames.has(entry.id),uploadOne);
 function attach(selected,fromExample=false){
  if(disabled||!selected.length)return;
  const existing=[...reservedNames.values()];
  const failure=checkAttachments([...existing,...selected],limits);
  if(failure){setRejection({reason:failure,count:selected.length});return}
  setRejection(null);setError('');
  const entries=distinctAttachments(selected,existing.map(file=>file.name)).map(file=>({
   id:idempotencyKey(),file,fromExample,remote:null,status:'pending',error:'',loaded:0,total:file.size,percent:0
  }));
  for(const entry of entries)reservedNames.set(entry.id,entry.file);
  setFiles(current=>[...current,...entries]);
  entries.forEach(queue);
 }
 function clearExampleFiles(){
  const current=draft.read().files;
  if(!current.some(entry=>entry.fromExample))return;
  for(const entry of current)if(entry.fromExample)reservedNames.delete(entry.id);
  setFiles(current.filter(entry=>!entry.fromExample));
 }
 function usePrompt(prompt){
  clearExampleFiles();
  setPrevious(previous??text);
  fill(prompt);
 }
 async function applyReference(example,signal){
  if(disabled||!home||!referenceEnabled||draft.read().submitting)return;
  const before=draft.read();
  const manual=before.files.filter(entry=>!entry.fromExample);
  const {loadExampleFiles}=await import('./example-media');
  const selected=await loadExampleFiles(example.files,manual.map(entry=>entry.file),limits,signal);
  if(signal.aborted)return;
  const current=draft.read();
  // Async upload progress can replace entries. Compare attachment identities, not row objects.
  if(current.submitting||current.text!==before.text||current.files.length!==before.files.length||
     current.files.some((item,i)=>item.id!==before.files[i].id)){
   throw Object.assign(new Error('draft_changed'),{publicMessage:'草稿已变化，请检查后再填入。'});
  }
  usePrompt(example.prompt);
  attach(selected,true);
 }
 function drop(event){
  if(!event.dataTransfer.files.length)return;
  event.preventDefault();
  attach(Array.from(event.dataTransfer.files));
 }
 const submit=async event=>{
  event.preventDefault();
  const blocked=composition.current||pointerStartedDuringComposition.current||performance.now()-compositionEndedAt.current<COMPOSITION_SEND_GUARD_MS;
  pointerStartedDuringComposition.current=false;
  if(disabled||rejection||blocked||!text.trim()||uploading||draft.read().submitting||files.some(item=>item.status!=='succeeded'))return;
  const draftText=text.trim(),draftFiles=files,draftSkills=selectedSkills;
  setPrevious(null);setSubmitting(true);setError('');setText('');setFiles([]);setSelectedSkills([]);setWaitFor(null);
  try{
   await onSend(draftText,draftFiles.map(item=>item.remote).filter(Boolean),draftSkills,wait);
   for(const entry of draftFiles)reservedNames.delete(entry.id);
  }catch(value){
   if(wait)setWaitFor(activeTurnId);
   setText(current=>current.trim()?`${draftText}\n${current}`:draftText);
   setFiles(current=>[...draftFiles,...current]);
   setSelectedSkills(current=>[...new Set([...draftSkills,...current])]);
   setError(value.message||'消息未发送成功');
  }finally{setSubmitting(false)}
 };
 const completed=files.filter(item=>item.status==='succeeded').length;
 const failed=files.filter(item=>item.status==='failed').length;
 const hint=failed?`${failed} 个上传失败，请重试或移除`:uploading?'上传完成后可发送':!text.trim()?'请输入消息后发送':'';
 return <div className="composer-shell" onDrop={drop} onDragOver={e=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault()}}>{error&&<div className="interaction-error" role="alert">{error}</div>}
 <AttachmentRejection failure={rejection} onDiscard={()=>setRejection(null)}/>
 {files.length>0&&<div className="batch-count" role="status">
  <b>附件 {files.length} / {limits.count}</b>
  <span>已上传 {completed}/{files.length} · {uploadBytes(files.reduce((n,f)=>n+f.file.size,0))}</span>
  {hint&&<span>{hint}</span>}
 </div>}
 {files.length>0&&<div className="attachments">{files.map(item=><span className={item.status} key={item.id}><File size={13}/><i>{item.file.name}<small title={item.error||''}>{item.status==='succeeded'?`${item.reused?'已秒传':'已上传'} · ${uploadBytes(item.total)}`:item.status==='failed'?'上传失败':item.status==='pending'?'等待上传':`上传中 ${item.percent||0}% · ${uploadBytes(item.loaded)}/${uploadBytes(item.total)}`}</small>{item.status==='uploading'&&<em aria-hidden="true"><b style={{width:(item.percent||0)+'%'}}/></em>}</i>{item.status==='failed'&&<button type="button" onClick={()=>queue(item)}>重试</button>}<button type="button" aria-label={`移除 ${item.file.name}`} onClick={()=>{reservedNames.delete(item.id);setError('');setFiles(current=>current.filter(entry=>entry.id!==item.id))}}><X size={12}/></button></span>)}</div>}<form className="composer" onSubmit={submit}>{!harnessLocked&&modelWarning}<textarea autoFocus ref={draftInput} value={text} onChange={event=>setText(event.target.value)} onPaste={event=>{const pasted=[...(event.clipboardData?.files||[])];if(pasted.length){event.preventDefault();attach(pasted)}}} onCompositionStart={()=>{composition.current=true;setComposing(true)}} onCompositionEnd={()=>{composition.current=false;compositionEndedAt.current=performance.now();setComposing(false)}} onKeyDown={event=>{if(event.key==='Enter'&&!event.shiftKey){if(event.nativeEvent.isComposing||composition.current||event.keyCode===229)return;if(performance.now()-compositionEndedAt.current<COMPOSITION_SEND_GUARD_MS){event.preventDefault();return}event.preventDefault();event.currentTarget.form.requestSubmit()}}} placeholder="输入消息，描述你要完成的任务…" disabled={disabled}/><div className="composer-bar"><AttachmentPicker disabled={disabled} limits={limits} files={files} onFiles={attach}/>
  {referenceThread&&library!=='unavailable'&&<button type="button" className="attach-button" disabled={disabled} onClick={()=>setLibrary('open')}>素材库</button>}
  {skills.length>0&&<ChatSkillPicker skills={skills} selectedSkills={selectedSkills} running={running}
  onToggle={(id,checked)=>setSelectedSkills(current=>checked?[...current,id]:current.filter(value=>value!==id))}
  onDeleted={skillDeleted}/>}{!harnessLocked&&<div className="composer-config">{modelControls}</div>}<span className="composer-spacer"/>
  <div className="send-controls">
   {activeTurnId&&!queueNext&&<SendMode wait={wait} disabled={disabled||submitting}
    onChange={enabled=>setWaitFor(enabled?activeTurnId:null)}/>}
   {running&&<button type="button" className="send stop" disabled={stopping} onClick={async()=>{try{await onStop()}catch(err){setError(err.message||'暂停失败，请重试')}}} aria-label={stopping?'正在暂停':'暂停任务'}><Pause size={14}/></button>}<button className="send" onPointerDown={()=>{pointerStartedDuringComposition.current=composition.current}} disabled={!!rejection||disabled||composing||!text.trim()||uploading||submitting||files.some(item=>item.status!=='succeeded')||(!running&&selectedModel?.available===false)} aria-label={submitting?'正在发送':queueNext||wait?'发送到下一轮':activeTurnId?'追加消息':'发送'}>{submitting?<LoaderCircle className="job-wait-spinner" size={15}/>:<Send size={16}/>}</button>
  </div></div></form>
  {/* Portal events follow the React tree. Keep catalog searches outside the chat form. */}
  {referenceThread&&library==='open'&&<React.Suspense fallback={null}>
   <ReferenceCatalog threadId={referenceThread} turnId={referenceTurn} close={()=>setLibrary('closed')} unavailable={unavailable}/>
  </React.Suspense>}
 {home&&<>
  {previous!==null&&<button className="vela-undo" type="button" onClick={()=>{clearExampleFiles();fill(previous);setPrevious(null)}}>恢复原草稿</button>}
  <Examples disabled={disabled||submitting} apply={({prompt})=>usePrompt(prompt)}
   referenceEnabled={referenceEnabled} onUseReference={applyReference}/>
 </>}</div>;
}

function ProjectFiles({title,files,onRename,onDelete,onHistory,onRestore,onCompare,onOpen}){
 const [query,setQuery]=useState(''),[limit,setLimit]=useState(60);
 const matches=useMemo(()=>{
  const term=query.trim().toLowerCase();
  return term?files.filter(file=>file.path.toLowerCase().includes(term)):files;
 },[files,query]);
 const [editing,setEditing]=useState(''),[name,setName]=useState(''),[histories,setHistories]=useState({}),[comparison,setComparison]=useState(null),[busy,setBusy]=useState(''),[error,setError]=useState('');
 const run=async(id,action,success)=>{if(busy)return;setBusy(id);setError('');try{const value=await action();success?.(value)}catch(value){setError(value.message||'文件操作失败，请重试')}finally{setBusy('')}};
 const history=async item=>{if(histories[item.id]){setHistories(current=>({...current,[item.id]:null}));return}await run(`history-${item.id}`,()=>onHistory(item),value=>setHistories(current=>({...current,[item.id]:value})))};
 return <section><h2>{title}</h2>{error&&<p className="interaction-error" role="alert">{error}</p>}{(files.length>60||query)&&<label className="project-filter">
  <input type="search" aria-label={`筛选${title}`} placeholder="按路径或文件名筛选" value={query} onChange={e=>{setQuery(e.target.value);setLimit(60)}}/>
  <small>{matches.length} / {files.length}</small>
 </label>}{matches.length?matches.slice(0,limit).map(item=>{const url=apiUrl(`project-files/${item.id}`),filename=item.path.split('/').at(-1),value={id:item.id,source:'project-file',name:filename,mime:item.mime,url:`${url}?inline=true`,download:url,previewUrl:apiUrl(`previews/project-file/${item.id}`)},canPreview=previewable(value),kind=item.source_type==='upload'?'托管输入':'托管成果',label=<><b title={filename}>{filename}</b><small title={item.path}>{kind} · v{item.version} · {item.size>=1048576?`${(item.size/1048576).toFixed(1)} MB`:`${Math.max(1,Math.ceil(item.size/1024))} KB`}</small></>;return <div className="project-file-wrap" key={item.id}><div className="project-file"><File size={15}/>{canPreview?<button className="project-file-name" onClick={()=>onOpen(value)}>{label}</button>:<a href={url} download>{label}</a>}<a className="project-file-action" title="下载" href={url} download><Download size={13}/></a><button title="版本记录" disabled={Boolean(busy)} onClick={()=>history(item)}><Clock3 size={13}/></button><button title="重命名" onClick={()=>{setEditing(item.id);setName(filename)}}><Pencil size={13}/></button><button title="删除" disabled={Boolean(busy)} onClick={()=>run(`delete-${item.id}`,()=>onDelete(item))}><Trash2 size={13}/></button></div>{editing===item.id&&<form className="project-file-rename" onSubmit={event=>{event.preventDefault();run(`rename-${item.id}`,()=>onRename(item,item.path.split('/').slice(0,-1).concat(name).join('/')),()=>setEditing(''))}}><input value={name} onChange={event=>setName(event.target.value)}/><button>保存</button><button type="button" onClick={()=>setEditing('')}>取消</button></form>}{histories[item.id]&&<div className="project-file-history">{histories[item.id].map(version=><div key={version.id}><span><b>v{version.version}</b><small>{version.deleted?'已删除':new Date(version.created_at).toLocaleString()} · {version.sha256.slice(0,8)}</small></span><button disabled={Boolean(busy)} onClick={()=>run(`compare-${version.id}`,()=>onCompare(version,item),setComparison)}>对比</button>{version.id!==item.id&&!version.deleted&&<button disabled={Boolean(busy)} onClick={()=>run(`restore-${version.id}`,()=>onRestore(version),()=>setHistories(current=>({...current,[item.id]:null})))}><RotateCcw size={11}/>恢复</button>}</div>)}{comparison?.left?.path===item.path&&<pre>{comparison.diff_available?(comparison.diff||'两个版本内容相同'):'二进制或大文件仅支持哈希、大小和版本比较'}</pre>}</div>}</div>}):<p>{query?'没有匹配的文件':'暂无文件'}</p>}
 {matches.length>limit&&<button className="project-more" onClick={()=>setLimit(n=>n+60)}>显示更多（剩余 {matches.length-limit}）</button>}
 </section>;
}

const backgroundStatusLabels={starting:'启动中',running:'运行中',cancelling:'正在停止',completed:'已完成',stopped:'已停止',cancelled:'已取消',failed:'失败',timed_out:'超时',interrupted:'已中断'};
function BackgroundJobs({jobs,onCancel,threadId=urlThread()}){const [busy,setBusy]=useState(''),[error,setError]=useState(''),[previews,setPreviews]=useState({}),lock=useRef('');const stop=async job=>{if(lock.current)return;lock.current=job.id;setBusy(job.id);setError('');try{await onCancel(job);const grant=previews[job.id];if(grant){await revokePortGrant(grant.id).catch(()=>{});setPreviews(current=>{const next={...current};delete next[job.id];return next})}}catch(value){setError(value.message||'停止后台任务失败，请重试')}finally{lock.current='';setBusy('')}};const open=async job=>{if(!threadId||!job.preview_port||lock.current)return;lock.current=job.id;setBusy(`preview:${job.id}`);setError('');try{const value=await createPortGrant(threadId,job.preview_port,true);setPreviews(current=>({...current,[job.id]:{...value,url:apiUrl(`sandbox-preview/${value.id}/`)}}))}catch(value){setError(value.message||'预览地址创建失败，请重试')}finally{lock.current='';setBusy('')}};return <section className="background-jobs"><h2>后台任务</h2>{error&&<p className="interaction-error" role="alert">{error}</p>}{jobs.length?jobs.map(job=>{const preview=previews[job.id],service=job.lifecycle==='service';return <div className="background-job" key={job.id}><span className={job.status==='running'?'activity-pulse':''}/><div><b>{job.name}</b><small>{backgroundStatusLabels[job.status]||job.status} · {service?'预览服务':'后台任务'} · PID {job.pid||'—'}</small>{preview&&<a href={preview.url} target="_blank" rel="noreferrer"><ExternalLink size={11}/>打开预览</a>}</div><span className="background-job-actions">{job.status==='running'&&job.preview_port&&!preview&&<button disabled={Boolean(busy)} onClick={()=>open(job)}><Globe2 size={11}/>{busy===`preview:${job.id}`?'正在创建':'获取预览地址'}</button>}{job.status==='running'&&<button disabled={Boolean(busy)} title={service?'正常停止预览服务':'终止普通任务会使本轮失败'} onClick={()=>stop(job)}><Square size={11}/>{busy===job.id?'正在停止':service?'停止预览':'终止任务'}</button>}</span></div>}):<p>没有后台任务</p>}</section>}

const mediaLabels={image:'图片',video:'视频',audio:'音频',model3d:'3D 模型'};
const mediaStatuses={created:'等待执行',running:'生成中',submitted:'排队中',succeeded:'已完成',failed:'失败',unknown:'结果待确认',cancel_requested:'正在取消',cancelled:'已取消'};
const mediaPhases={prepared:'已确认',preparing_voice_clone:'准备参考音色',waiting_voice_clone:'等待共享音色克隆',uploading_voice_reference:'上传参考音频',cloning_voice:'正在克隆音色',requesting:'正在提交',provider_polling:'生成服务处理中',provider_rate_limited:'生成服务限流，正在退避',provider_output_retry:'成果下载暂时不可用，正在重试',downloading:'正在下载',committed:'成果已保存',terminal:'已结束',recovery_required:'等待恢复'};
Object.assign(mediaPhases,{provider_capacity_wait:'排队等待生成名额',reconciling_provider:'正在核对生成结果'});
const activeMediaStatuses=new Set(['submitted','running','cancel_requested']);
const terminalMediaStatuses=new Set(['succeeded','failed','unknown','cancelled']);
function ProviderPollState({job}){if(!job.provider_job_short_id)return null;const checked=job.provider_last_checked_at?new Date(job.provider_last_checked_at).toLocaleTimeString():'';return <small>{job.provider_recovered?'已接管原任务 · ':''}Provider {job.provider_job_short_id}{activeMediaStatuses.has(job.status)&&checked?` · 上次查询 ${checked}`:''}</small>}
const hiddenMediaStorageKey=threadId=>`sandbox-harness:hidden-media-jobs:${threadId}`;
function loadHiddenMediaJobs(threadId){if(!threadId)return new Set();try{return new Set(JSON.parse(localStorage.getItem(hiddenMediaStorageKey(threadId))||'[]'))}catch{return new Set()}}
function saveHiddenMediaJobs(threadId,ids){if(!threadId)return;try{localStorage.setItem(hiddenMediaStorageKey(threadId),JSON.stringify([...ids]))}catch{}}
function estimatedAudioSeconds(text='',speed=1){const intervals=[...text.matchAll(/<#([0-9]+(?:\.[0-9]{1,2})?)#>/g)].reduce((total,item)=>total+Number(item[1]),0),spoken=text.replace(/<#[0-9]+(?:\.[0-9]{1,2})?#>/g,''),cjk=(spoken.match(/[\u3400-\u9fff]/g)||[]).length,words=(spoken.match(/[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*/g)||[]).length,punctuation=(spoken.match(/[，。！？；：,.!?;:]/g)||[]).length;return Math.max(1,Math.round((cjk/4.5+words/2.5+punctuation*.08)/speed+intervals))}
function MediaKindIcon({kind,size=15}){return kind==='image'?<ImageIcon size={size}/>:kind==='video'?<Film size={size}/>:kind==='model3d'?<Box size={size}/>:<AudioLines size={size}/>}
function mediaJobPreview(job){
 const primary=job.outputs?.find(item=>item.role==='primary'),artifactId=job.status==='succeeded'&&(primary?.artifact_id||job.artifact_ids?.[0]);if(!artifactId)return null;
 const mime=primary?.mime||{image:'image/jpeg',video:'video/mp4',audio:'audio/mpeg',model3d:'model/gltf-binary'}[job.kind],extension={image:'jpg',video:'mp4',audio:'mp3',model3d:'glb'}[job.kind],url=apiUrl(`artifacts/${artifactId}`);
 return {id:artifactId,source:'artifact',name:primary?.filename||`${mediaLabels[job.kind]}-${job.id.slice(0,8)}.${extension}`,mime,url:`${url}?inline=true`,download:url};
}
function MediaElapsed({job,terminalStatuses=terminalMediaStatuses}){
 const running=!terminalStatuses.has(job.status),[current,setCurrent]=useState(Date.now());
 useEffect(()=>{if(!running)return;setCurrent(Date.now());const timer=setInterval(()=>setCurrent(Date.now()),1000);return()=>clearInterval(timer)},[running,job.id]);
 const start=Date.parse(job.created_at||''),finish=running?current:Date.parse(job.finished_at||job.updated_at||'');
 return <time className={`media-elapsed ${running?'running':''}`}>{running?'已用时':'耗时'} {formatDuration(finish-start)}</time>;
}
// The conversation owns the poller. Workspace tabs may unmount independently.
function useMediaRefresh(threadId,enabled,selectedThread,viewEpoch,mediaRead,setMediaJobs){
 const [failure,setFailure]=useState(null);
 const refresh=useCallback(async(manual=true)=>{
  if(!threadId||selectedThread.current!==threadId)return;
  const epoch=viewEpoch.current;
  if(mediaRead.current?.controller){
   if(!manual)return;
   mediaRead.current.controller.abort();
  }
  const controller=new AbortController(),request={controller};
  mediaRead.current=request;
  const current=()=>mediaRead.current===request&&epoch===viewEpoch.current&&selectedThread.current===threadId;
  const timeout=setTimeout(()=>controller.abort(),20000);
  try{
   const rows=await listMediaJobs(threadId,controller.signal);
   if(!current())return;
   setMediaJobs(prev=>reuseSnapshotRows(prev,rows));
   setFailure(null);
  }catch(error){
   if(!current())return;
   const message=controller.signal.aborted?'媒体任务刷新超时，请重试':error.message||'媒体任务刷新失败';
   setFailure({threadId,message});
  }finally{
   clearTimeout(timeout);
   if(mediaRead.current===request)request.controller=null;
  }
 },[threadId,selectedThread,viewEpoch,mediaRead,setMediaJobs]);
 useEffect(()=>()=>{
  mediaRead.current?.controller?.abort();
  mediaRead.current=null;
 },[threadId,mediaRead]);
 useEffect(()=>{
  if(!threadId||!enabled)return;
  let stopped=false,timer,pending=false;
  const poll=async()=>{
   clearTimeout(timer);
   if(stopped||pending||document.visibilityState!=='visible')return;
   pending=true;
   try{await refresh(false)}
   finally{
    pending=false;
    if(!stopped&&document.visibilityState==='visible')timer=setTimeout(poll,2000);
   }
  };
  if(document.visibilityState==='visible')timer=setTimeout(poll,2000);
  document.addEventListener('visibilitychange',poll);
  return()=>{stopped=true;clearTimeout(timer);document.removeEventListener('visibilitychange',poll)};
 },[threadId,enabled,refresh]);
 return {refresh,error:failure&&failure.threadId===threadId?failure.message:''};
}
function MediaJobs({jobs,onRefresh}){
 const [detailId,setDetailId]=useState(''),[preview,setPreview]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const detail=jobs.find(job=>job.id===detailId)||null;
 const cancel=async()=>{setBusy(true);setError('');try{await cancelMediaJob(detail.id);await onRefresh();setDetailId('')}catch(value){setError(value.message||'取消失败，请重试')}finally{setBusy(false)}};
 return <section className="media-jobs"><h2>媒体生成</h2>{error&&<p className="interaction-error" role="alert">{error}</p>}{jobs.length?<div className="workspace-media-list">{jobs.map(job=>{const result=mediaJobPreview(job),failure=job.error_message||mediaErrorLabels[job.error_code]||job.error_reason;return <div className={`workspace-media-job ${result?'previewable':''}`} key={job.id}><button className="workspace-media-main" onClick={()=>result?setPreview(result):setDetailId(job.id)} aria-label={result?`预览${mediaLabels[job.kind]}成果`:`查看${mediaLabels[job.kind]}任务详情`}><span className="workspace-media-icon">{activeMediaStatuses.has(job.status)?<LoaderCircle className="media-card-spinner" size={15}/>:result&&job.kind!=='image'?<Play size={14} fill="currentColor"/>:<MediaKindIcon kind={job.kind}/>}</span><span><b>{mediaLabels[job.kind]} · {job.model}</b><small title={failure||''}><i className={`media-status-dot status-${job.status}`}/>{mediaStatuses[job.status]||job.status}{job.progress!=null?` · ${job.progress}%`:''}{failure?` · ${failure}`:''} · <MediaElapsed job={job}/></small></span></button><button className="workspace-media-detail" onClick={()=>setDetailId(job.id)} aria-label={`查看${mediaLabels[job.kind]}任务详情`}><ChevronRight size={14}/></button></div>})}</div>:<p>暂无媒体任务</p>}
 {detail&&<div className="media-job-modal" role="dialog" aria-modal="true" onClick={()=>setDetailId('')}><div onClick={event=>event.stopPropagation()}><header><div><MediaKindIcon kind={detail.kind}/><b>{mediaLabels[detail.kind]}任务</b></div><button className="icon-button" aria-label="关闭详情" onClick={()=>setDetailId('')}><X size={16}/></button></header><dl><dt>模型</dt><dd>{detail.model}</dd><dt>生成方式</dt><dd>{mediaModeLabels[detail.generation_mode]||detail.generation_mode||'基础生成'}</dd><dt>参考素材</dt><dd>{detail.references?.length||0} 个</dd><dt>成果用途</dt><dd>{{candidate:'候选素材',workspace:'后续加工',delivery:'最终交付'}[detail.output_role]||detail.output_role}</dd><dt>状态</dt><dd>{mediaStatuses[detail.status]||detail.status}</dd><dt>当前阶段</dt><dd>{mediaPhases[detail.phase]||detail.phase||'—'}</dd>{detail.provider_job_short_id&&<><dt>外部任务</dt><dd>{detail.provider_job_short_id}{detail.provider_recovered?' · 已接管原任务':''}</dd>{detail.provider_last_checked_at&&<><dt>上次查询</dt><dd>{new Date(detail.provider_last_checked_at).toLocaleString()}</dd></>}</>}{detail.error_code&&<><dt>失败原因</dt><dd>{detail.error_message||mediaErrorLabels[detail.error_code]||"媒体任务未完成"}</dd>{detail.error_reason&&<><dt>具体原因</dt><dd>{detail.error_reason}</dd></>}<dt>处理建议</dt><dd>{detail.error_guidance||mediaErrorActions[detail.error_code]||"请先核对原任务状态，避免重复提交。"}</dd>{detail.troubleshooting_id&&<><dt>排查编号</dt><dd>{detail.troubleshooting_id}</dd></>}</>}<dt>Provider</dt><dd>{detail.provider}</dd>{detail.credits_consumed!=null&&<><dt>消耗额度</dt><dd>{detail.credits_consumed}</dd></>}<dt>取消能力</dt><dd>{detail.cancellation_mode==='supported'?'支持':'生成后不可取消'}</dd><dt>任务耗时</dt><dd><MediaElapsed job={detail}/></dd></dl>{detail.cancelable&&<button className="media-job-cancel" disabled={busy} onClick={cancel}>{busy?'正在取消':'取消任务'}</button>}</div></div>}
 {preview&&<MediaPreview value={preview} onClose={()=>setPreview(null)}/>}
 </section>
}

function MediaProgress({jobs,turnId,onRefresh}){
 const threadId=jobs[0]?.thread_id||'', [hiddenByThread,setHiddenByThread]=useState({}),hiddenJobIds=hiddenByThread[threadId]||loadHiddenMediaJobs(threadId);
 const [preview,setPreview]=useState(null),[dismissedFailures,setDismissedFailures]=useState(''),[expanded,setExpanded]=useState(false),[openedOrigin,setOpenedOrigin]=useState(''),[refreshing,setRefreshing]=useState(false),[refreshError,setRefreshError]=useState(''),turnIds=[...new Set(jobs.map(job=>job.turn_id))];
 let origin='',group=[];const activeOrigin=turnIds.find(id=>jobs.some(job=>job.turn_id===id&&!terminalMediaStatuses.has(job.status)));
 if(activeOrigin){origin=activeOrigin;group=jobs.filter(job=>job.turn_id===origin).slice().reverse()}
 if(!group.length&&dismissedFailures!==turnId){const current=jobs.filter(job=>job.turn_id===turnId&&['succeeded','failed','unknown'].includes(job.status)).slice().reverse();if(current.some(job=>['failed','unknown'].includes(job.status))){origin=turnId;group=current}}
 if(!group.length){for(const id of turnIds){const succeeded=jobs.filter(job=>job.turn_id===id&&job.status==='succeeded').slice().reverse();if(succeeded.length){origin=id;group=succeeded;break}}}
 group=group.filter(job=>!hiddenJobIds.has(job.id));
 const active=group.some(job=>!terminalMediaStatuses.has(job.status)),failed=group.some(job=>['failed','unknown'].includes(job.status));
 useEffect(()=>{if(active&&origin&&origin!==openedOrigin){setOpenedOrigin(origin);setExpanded(true)}},[active,origin,openedOrigin]);
 const refreshGroup=async()=>{if(refreshing||!group.length)return;setRefreshing(true);setRefreshError('');try{const results=await Promise.allSettled(group.map(job=>refreshMediaJob(job.id)));await onRefresh();const failed=results.find(result=>result.status==='rejected');if(failed)throw failed.reason}catch(value){setRefreshError(value.message||'刷新媒体任务失败，请重试')}finally{setRefreshing(false)}};
 const hideJob=job=>{if(!terminalMediaStatuses.has(job.status))return;const next=new Set(hiddenJobIds);next.add(job.id);saveHiddenMediaJobs(threadId,next);setHiddenByThread(current=>({...current,[threadId]:next}))};
 if(!group.length)return null;
 return <>{refreshError&&<p className="interaction-error" role="alert">{refreshError}</p>}<details className={`media-progress ${active?'active':''}`} aria-label="媒体生成进度" open={expanded} onToggle={event=>{const opened=event.currentTarget.open;if(opened&&!expanded)refreshGroup();setExpanded(opened)}}><summary>{active?<LoaderCircle className="media-progress-spinner" size={16}/>:failed?<CircleAlert size={16}/>:<CircleCheck size={16}/>}<div><b>{active?'媒体任务执行中':failed?'媒体任务需要处理':'媒体成果'}</b><small>{group.length} 个任务 · 点击{expanded?'收起':'展开'}</small></div><span className="media-progress-actions"><button className="media-progress-refresh" disabled={refreshing} onClick={event=>{event.preventDefault();event.stopPropagation();refreshGroup()}} aria-label="刷新媒体任务"><RotateCcw size={13}/></button>{failed&&!active&&<button className="media-progress-dismiss" onClick={event=>{event.preventDefault();event.stopPropagation();setDismissedFailures(origin)}} aria-label="关闭媒体任务提示"><X size={14}/></button>}<ChevronDown className="media-progress-chevron" size={14}/></span></summary><div>{group.map(job=>{const result=mediaJobPreview(job);return <article className={result?'previewable':''} key={job.id} onClick={()=>result&&setPreview(result)} onKeyDown={event=>{if(result&&['Enter',' '].includes(event.key)){event.preventDefault();setPreview(result)}}} role={result?'button':undefined} tabIndex={result?0:undefined}><span>{activeMediaStatuses.has(job.status)?<LoaderCircle className="media-card-spinner" size={15}/>:result&&job.kind!=='image'?<Play size={14} fill="currentColor"/>:<MediaKindIcon kind={job.kind}/>}</span><div><b>{mediaLabels[job.kind]} · {job.model}</b><small>{mediaStatuses[job.status]||job.status} · {mediaPhases[job.phase]||job.phase||'等待更新'} · <MediaElapsed job={job}/></small><ProviderPollState job={job}/>{job.progress!=null&&<i><em style={{width:`${Math.max(0,Math.min(100,job.progress))}%`}}/></i>}</div>{terminalMediaStatuses.has(job.status)&&<button className="media-progress-hide" type="button" title="从会话中隐藏（不会删除成果）" aria-label={`隐藏${mediaLabels[job.kind]}任务`} onClick={event=>{event.preventDefault();event.stopPropagation();hideJob(job)}}><EyeOff size={13}/></button>}</article>})}</div></details>{preview&&<MediaPreview value={preview} onClose={()=>setPreview(null)}/>}</>;
}

function MediaReferenceStrip({references=[]}){if(!references.length)return null;return <div className="media-reference-strip">{references.map((reference,index)=>{const url=apiUrl(`project-files/${reference.project_file_id}`)+'?inline=true',image=reference.mime?.startsWith('image/'),video=reference.mime?.startsWith('video/'),model=reference.mime==='model/gltf-binary';return <article key={`${reference.project_file_id}-${reference.role}-${index}`} title={reference.path}>{image?<img src={mediaSource(url)} alt=""/>:video?<Film size={16}/>:model?<Box size={16}/>:<AudioLines size={16}/>}<span><b>{mediaReferenceLabels[reference.role]||reference.role}</b><small>{mediaUsageLabels[reference.usage]||reference.usage} · {reference.path.split('/').at(-1)}</small></span></article>})}</div>}

function ApprovalToggle({media,groups,sites}){
 const [expanded,setExpanded]=useState(false);
 const label=[media&&`${media} 项媒体生成`,groups&&`${groups} 个任务组`,sites&&`${sites} 个站点`].filter(Boolean).join('、');
 return <button type="button" className="approval-toggle" aria-expanded={expanded} onClick={()=>setExpanded(value=>!value)}>
  <CircleAlert size={16}/><span>等待确认 · {label}</span><b>{expanded?'收起详情':'查看并确认'}</b><ChevronDown size={14}/>
 </button>
}

function JobGroupConfirmations({drafts,onRefresh}){
 const pending=drafts.filter(value=>['DRAFT','AWAITING_CONFIRMATION'].includes(value.state)),[busy,setBusy]=useState(''),[error,setError]=useState('');if(!pending.length)return null;
 const remove=async(draft,job)=>{if(draft.jobs.length<=1)return;setBusy(job.local_job_id);setError('');try{await editJobGroupDraft(draft.id,{expected_digest:draft.request_digest,jobs:draft.jobs.filter(value=>value.local_job_id!==job.local_job_id)});await onRefresh()}catch(value){setError(value.message||'修改失败')}finally{setBusy('')}};
 const decide=async(draft,confirm)=>{setBusy(draft.id);setError('');try{await(confirm?confirmJobGroupDraft(draft.id,draft.request_digest):rejectJobGroupDraft(draft.id));await onRefresh()}catch(value){setError(value.message||'操作失败')}finally{setBusy('')}};
 return <section className="job-group-confirmations" aria-label="并行任务确认"><header><CircleAlert size={17}/><div><b>并行任务等待确认</b><small>整组确认后同时启动</small></div></header>{pending.map(draft=><article key={draft.id}>{draft.public_title&&<strong>{draft.public_title}</strong>}<div className="job-group-members">{draft.jobs.map(job=><div className="job-group-member" key={job.local_job_id}><span><b>{job.local_job_id}</b><small>{job.kind} · {job.descriptor_id}</small></span><button type="button" title={`移除 ${job.local_job_id}`} disabled={Boolean(busy)||draft.jobs.length<=1} onClick={()=>remove(draft,job)}><Trash2 size={13}/></button></div>)}</div><footer><button type="button" disabled={Boolean(busy)} onClick={()=>decide(draft,false)}>拒绝整组</button><button type="button" className="job-group-confirm" disabled={Boolean(busy)} onClick={()=>decide(draft,true)}>{busy===draft.id?<><LoaderCircle size={14}/>提交中</>:<>确认 {draft.jobs.length} 项并启动</>}</button></footer></article>)}{error&&<p className="interaction-error" role="alert">{error}</p>}</section>;
}

function MediaConfirmations({drafts,onRefresh}){
 const [busy,setBusy]=useState(''),[error,setError]=useState(''),busyRef=useRef('');const pending=drafts.filter(item=>item.status==='awaiting_confirmation'&&item.confirmable!==false),batches=[];
 if(!pending.length)return null;
 for(const draft of pending){const id=draft.turn_id||draft.id;let batch=batches.find(value=>value.id===id);if(!batch){batch={id,turnId:draft.turn_id||'',drafts:[]};batches.push(batch)}batch.drafts.push(draft)}
 const labels={image:'图片',video:'视频',audio:'音频',model3d:'3D 模型'},roles={candidate:'候选素材',workspace:'后续加工',delivery:'最终交付'},icons={image:<ImageIcon size={17}/>,video:<Film size={17}/>,audio:<AudioLines size={17}/>,model3d:<Box size={17}/>},summary=draft=>draft.kind==='image'?`${mediaModeLabels[draft.generation_mode]||'图片生成'} · ${draft.parameters.size||'默认尺寸'}`:draft.kind==='video'?`${mediaModeLabels[draft.generation_mode]||'视频生成'} · ${draft.parameters.duration===-1?'按源视频（受模型上限约束）':`${draft.parameters.duration||5} 秒`} · ${draft.parameters.resolution||(draft.model==='sed2'?'480p':'1080p')} · ${draft.model==='pixverse-v7'&&draft.generation_mode==='first_frame'?'原图比例':draft.parameters.aspect_ratio||'16:9'}${draft.parameters.generate_audio?' · 含声音':''}`:draft.kind==='audio'?`预计约 ${estimatedAudioSeconds(draft.parameters.text,draft.parameters.speed||1)} 秒 · ${draft.references?.length?'参考音色':draft.parameters.voice_id||'默认音色'} · ${draft.parameters.audio_format||'mp3'}`:`${mediaModeLabels[draft.generation_mode]||'3D 生成'}${draft.parameters.face_limit?` · 最多 ${draft.parameters.face_limit.toLocaleString()} 面`:''}${draft.parameters.texture===false?' · 无贴图':' · 含贴图'}`;
 const act=async(batch,action)=>{if(busyRef.current)return;busyRef.current=batch.id;setBusy(batch.id);setError('');try{if(batch.turnId)await(action==='confirm'?confirmMediaBatch(batch.turnId,batch.drafts[0].batch_digest):cancelMediaBatch(batch.turnId));else{const draft=batch.drafts[0];await(action==='confirm'?confirmMediaDraft(draft.id,draft.request_digest):cancelMediaDraft(draft.id))}await onRefresh()}catch(value){setError(value.message||'操作失败')}finally{busyRef.current='';setBusy('')}};
 return <section className="media-confirmations" aria-label="媒体生成确认">
  <header>
   <CircleAlert size={17} aria-hidden="true"/>
   <div><b>需要确认</b><small>{pending.length} 项媒体生成</small></div>
   <p>确认后才会提交生成服务</p>
  </header>
  {batches.map(batch=>{
   const single=batch.drafts.length===1?batch.drafts[0]:null;
   const voiceClone=single?.kind==='audio'&&single.references?.some(reference=>reference.role==='reference_audio');
   return <section className="media-confirmation-batch" key={batch.id}>
    <div className="media-confirmation-list">
     {batch.drafts.map(draft=>{
      const prompt=draft.parameters.prompt||draft.parameters.text||'未填写生成内容';
      const hasPortraitRisk=draft.kind==='video'&&draft.references?.length>0;
      const hasVoiceClone=draft.kind==='audio'&&draft.references?.some(reference=>reference.role==='reference_audio');
      return <article className={`media-confirmation media-confirmation-${draft.kind}`} key={draft.id}>
       <span className="media-confirmation-icon" aria-hidden="true">{icons[draft.kind]}</span>
       <div className="media-confirmation-copy">
        <div className="media-confirmation-title">
         <b>{labels[draft.kind]} · {draft.model}</b><span>{roles[draft.output_role]||draft.output_role}</span>
        </div>
        <small>{summary(draft)}</small>
        <MediaPrompt key={draft.request_digest} text={prompt}/>
        <MediaReferenceStrip references={draft.references}/>
        {draft.kind==='video'&&<MediaModelChoice draft={draft} onChanged={onRefresh} onError={setError} disabled={Boolean(busy)}
         onSavingChange={saving=>{
          const key='model:'+draft.id;
          if(saving){if(busyRef.current)return false;busyRef.current=key;setBusy(key)}
          else if(busyRef.current===key){busyRef.current='';setBusy('')}
          return true;
         }}/>}
        {hasPortraitRisk&&<em className="media-reference-warning">含真人肖像的参考素材可能被生成服务拒绝</em>}
        {hasVoiceClone&&<em className="media-reference-warning">确认即表示你有权使用该参考音频中的音色进行合成</em>}
       </div>
      </article>
     })}
    </div>
    <footer className="media-confirmation-actions">
     <button type="button" disabled={Boolean(busy)} onClick={()=>act(batch,'cancel')}>{single?'暂不生成':'取消整组'}</button>
     <button type="button" className="media-confirmation-confirm" disabled={Boolean(busy)} onClick={()=>act(batch,'confirm')}>
      {busy===batch.id?<><LoaderCircle size={14}/>提交中</>:!single?<>确认 {batch.drafts.length} 项并启动</>:voiceClone?'克隆音色并生成语音':<>生成{labels[single.kind]}</>}
     </button>
    </footer>
   </section>
  })}
  {error&&<p className="interaction-error" role="alert">{error}</p>}
 </section>;
}

function MediaPrompt({text}){
 const ref=useRef(null);
 const [expanded,setExpanded]=useState(false);
 const [clipped,setClipped]=useState(false);
 useLayoutEffect(()=>{
  if(expanded)return;
  const node=ref.current;
  const measure=()=>setClipped(node.scrollHeight>node.clientHeight+1);
  measure();
  const observer=new ResizeObserver(measure);
  observer.observe(node);
  return()=>observer.disconnect();
 },[expanded,text]);
 return <div className="media-prompt">
  <p ref={ref} className={expanded?'expanded':''}>{text}</p>
  {(expanded||clipped)&&<button type="button" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
   {expanded?'收起内容':'查看完整内容'}<ChevronDown size={14}/>
  </button>}
 </div>;

}

const terminalSiteStatuses=new Set(['succeeded','failed','retry_exhausted']);
const siteStatusLabels={created:'等待发布',running:'正在发布',retry_wait:'等待自动重试',retry_exhausted:'自动重试已耗尽',succeeded:'已发布',failed:'发布失败'};
const sitePhaseLabels={queued:'等待 Worker',validating:'校验站点包',uploading:'上传站点文件',verifying_files:'校验公开文件',retry_wait:'等待依赖恢复',retry_exhausted:'可以手动继续',activating:'切换站点版本',activated:'发布完成',terminal:'已结束'};
function SiteConfirmations({drafts,onRefresh}){
 const [busy,setBusy]=useState(''),[error,setError]=useState('');const pending=drafts.filter(value=>value.status==='awaiting_confirmation');if(!pending.length)return null;
 const act=async(draft,confirm)=>{setBusy(draft.id);setError('');try{await(confirm?confirmSiteDraft(draft.id):cancelSiteDraft(draft.id));await onRefresh()}catch(value){setError(value.message||'操作失败')}finally{setBusy('')}};
 return <section className="site-confirmations" aria-label="站点部署确认"><header><Globe2 size={17}/><div><b>互动站点等待部署</b><small>确认后由独立发布服务处理</small></div></header>{pending.map(draft=><article key={draft.id}><span><Globe2 size={18}/></span><div><b>{draft.name}</b><small>{draft.file_count} 个文件 · {(draft.total_size/1048576).toFixed(1)} MB</small><code>{draft.slug}</code></div><div><a href={apiUrl(`sites/drafts/${draft.id}/preview/`)} target="_blank" rel="noreferrer">预览</a><button disabled={Boolean(busy)} onClick={()=>act(draft,false)}>暂不部署</button><button className="site-deploy-confirm" disabled={Boolean(busy)} onClick={()=>act(draft,true)}>{busy===draft.id?<><LoaderCircle size={14}/>提交中</>:<>部署站点</>}</button></div></article>)}{error&&<p className="interaction-error" role="alert">{error}</p>}</section>;
}

function SiteProgress({jobs,onRefresh}){
 const [expanded,setExpanded]=useState(false),[busy,setBusy]=useState(''),[retryErrors,setRetryErrors]=useState({}),active=jobs.some(job=>!terminalSiteStatuses.has(job.status)),attention=jobs.some(job=>job.status==='failed'||job.status==='retry_exhausted');
 useEffect(()=>{if(active||attention)setExpanded(true)},[active,attention]);if(!jobs.length)return null;
 const visible=jobs.slice(0,5);
 const retry=async job=>{setBusy(job.id);setRetryErrors(value=>({...value,[job.id]:''}));try{await retrySiteJob(job.id);await onRefresh()}catch(value){const message=value?.code==='site_job_not_retryable'?'任务状态可能已经变化，请重试；若仍失败再刷新查看最新进展。':value?.message==='Failed to fetch'?'网络暂时不可用，请检查连接后重试。':value?.message||'继续发布失败，请稍后重试。';setRetryErrors(current=>({...current,[job.id]:message}))}finally{setBusy('')}};
 return <details className={`site-progress ${active?'active':''}`} open={expanded} onToggle={event=>setExpanded(event.currentTarget.open)}><summary>{active?<LoaderCircle className="media-card-spinner" size={16}/>:<Globe2 size={16}/>}<div><b>{active?'站点正在发布':'互动站点'}</b><small>{visible.length} 条部署记录 · 点击{expanded?'收起':'展开'}</small></div><ChevronDown size={14}/></summary><div>{visible.map(job=><article key={job.id}><span>{!terminalSiteStatuses.has(job.status)?<LoaderCircle className="media-card-spinner" size={15}/>:job.status==='succeeded'?<CircleCheck size={15}/>:<CircleAlert size={15}/>}</span><div><b>{job.name}</b><small>{siteStatusLabels[job.status]||job.status} · {sitePhaseLabels[job.phase]||job.phase} · <MediaElapsed job={job} terminalStatuses={terminalSiteStatuses}/></small>{job.error_reason&&<small>{job.error_reason}</small>}{retryErrors[job.id]&&<small role="alert">{retryErrors[job.id]}</small>}{job.progress!=null&&<i><em style={{width:`${job.progress}%`}}/></i>}</div>{job.retryable&&<button disabled={busy===job.id} onClick={()=>retry(job)}>继续发布</button>}{job.status==='succeeded'&&<a href={job.public_url} target="_blank" rel="noreferrer" aria-label={`打开 ${job.name}`}><ExternalLink size={14}/></a>}</article>)}</div></details>;
}

function SiteProjects({projects,onRefresh}){
 const [busy,setBusy]=useState(''),[error,setError]=useState('');if(!projects.length)return null;
 const act=async(id,action)=>{setBusy(id);setError('');try{await action();await onRefresh()}catch(value){setError(value.message||'站点操作失败，请重试')}finally{setBusy('')}};
 return <section className="site-projects"><h2>已部署站点</h2>{error&&<p className="interaction-error" role="alert">{error}</p>}{projects.map(project=><article key={project.id}><div><Globe2 size={15}/><span><b>{project.name}</b><small>{project.status==='active'?'在线':'已下线'} · {project.versions.length} 个版本</small></span></div><div>{project.status==='active'&&<a href={project.public_url} target="_blank" rel="noreferrer"><ExternalLink size={13}/></a>}{project.status==='active'&&<button disabled={Boolean(busy)} onClick={()=>act(`unpublish-${project.id}`,()=>unpublishSite(project.id))}>下线</button>}</div>{project.versions.length>1&&<details><summary>历史版本</summary>{project.versions.map(version=><button key={version.id} disabled={version.active||Boolean(busy)} onClick={()=>act(`activate-${version.id}`,()=>activateSiteVersion(project.id,version.id))}>v{version.version}{version.active?' · 当前':' · 回滚到此版本'}</button>)}</details>}</article>)}</section>;
}

function accountAvatarUrl(user){return user?.avatar_version?`${apiUrl('auth/avatar')}?v=${user.avatar_version}`:''}
function AccountAvatar({user,size=52}){const url=accountAvatarUrl(user);return <span className={`account-avatar ${url?'has-image':''}`} style={{width:size,height:size,backgroundImage:url?`url(${JSON.stringify(url)})`:undefined}}>{!url&&<UserRound size={Math.round(size*.45)}/>}</span>}

function AccountTurnPriority(){
 const [setting,setSetting]=useState(null),[priority,setPriority]=useState(1);
 const [saving,setSaving]=useState(false),[error,setError]=useState(''),[saved,setSaved]=useState(false);
 useEffect(()=>{
  let active=true;
  getAccountTurnPriority().then(value=>{
   if(!active)return;
   setSetting(value);
   setPriority(value.priority);
  }).catch(error=>{if(active)setError(error.message||'调度优先级加载失败')});
  return()=>{active=false};
 },[]);
 async function save(event){
  event.preventDefault();
  setSaving(true);
  setSaved(false);
  setError('');
  try{
   const value=await updateAccountTurnPriority(priority);
   setSetting(value);
   setPriority(value.priority);
   setSaved(true);
  }catch(error){setError(error.message||'调度优先级保存失败')}
  finally{setSaving(false)}
 }
 return <form className="schedule-priority-form" onSubmit={save}>
  <h2>任务调度</h2>
  <label><span>调度优先级</span>
   <select value={priority} disabled={!setting||saving} onChange={event=>{
    setPriority(Number(event.target.value));setSaved(false);
   }}>
    {setting?Array.from({length:setting.max_priority},(_,index)=>
     <option key={index+1} value={index+1}>{index+1} 档</option>):
     <option value={priority}>{priority} 档</option>}
   </select>
  </label>
  <p className="schedule-priority-help">档位越高，排队任务越容易先被选中。</p>
  {error&&<p className="auth-error" role="alert">{error}</p>}
  {saved&&<p className="auth-notice" role="status">调度优先级已保存</p>}
  <button disabled={!setting||saving||setting.priority===priority}>
   {saving?'正在保存':'保存优先级'}
  </button>
 </form>;
}

function AccountField({label,autoComplete,value,onChange,problem,hint,submitted,...props}){
 const id=React.useId();
 const error=(submitted||value)?problem:'';
 return <div className="account-field">
  <label htmlFor={id}><span>{label}</span></label>
  <input id={id} autoComplete={autoComplete} type={autoComplete==='username'?'text':'password'}
   value={value} onChange={event=>onChange(event.target.value)}
   aria-invalid={Boolean(error)} aria-describedby={error||hint?id+'-help':undefined} {...props}/>
  {(error||hint)&&<p id={id+'-help'} className={error?'field-error':'field-hint'} aria-live="polite">{error||hint}</p>}
 </div>;
}

function AccountPanel({session,required=false,onClose,onSession}){
 const [mode,setMode]=useState('login'),[section,setSection]=useState('profile'),[username,setUsername]=useState(session?.user?.username||''),[loginPassword,setLoginPassword]=useState(''),[registerPassword,setRegisterPassword]=useState(''),[registerRepeat,setRegisterRepeat]=useState(''),[nextUsername,setNextUsername]=useState(session?.user?.username||''),[currentPassword,setCurrentPassword]=useState(''),[newPassword,setNewPassword]=useState(''),[repeatPassword,setRepeatPassword]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const avatarInput=useRef(null),authenticated=Boolean(session?.authenticated),direct=session?.ingress==='direct';
 const submit=async action=>{setBusy(true);setError('');setNotice('');try{await action()}catch(value){setError(value.message||'操作失败')}finally{setBusy(false)}};
 const [submitted,setSubmitted]=useState(false);
 const registering=mode==='register';
 const usernameChanged=authenticated&&direct&&nextUsername!==session.user.username;
 const changingPassword=Boolean(newPassword||repeatPassword);
 const problems=authenticated?{
  username:usernameChanged?usernameError(nextUsername):'',
  current:currentPassword?passwordError(currentPassword,{existing:true}):'请输入当前密码。',
  password:changingPassword?passwordError(newPassword):'',
  repeat:changingPassword?repeatError(newPassword,repeatPassword):'',
 }:{
  username:usernameError(username),
  password:registering?passwordError(registerPassword):passwordError(loginPassword,{existing:true}),
  repeat:registering?repeatError(registerPassword,registerRepeat):'',
 };
 const edited=()=>{setError('');setNotice('')};
 const switchMode=next=>{setMode(next);setSubmitted(false);edited()};
 const validate=event=>{
  event.preventDefault();
  if(busy)return false;
  edited();setSubmitted(true);
  if(!Object.values(problems).some(Boolean))return true;
  const form=event.currentTarget;
  requestAnimationFrame(()=>form.querySelector('[aria-invalid=true]')?.focus());
  return false;
 };
 const authenticate=event=>{
  if(!validate(event))return;
  submit(async()=>{
   if(registering)await registerAccount({username,password:registerPassword});
   else await loginAccount({username,password:loginPassword});
   location.reload();
  });
 };
 const saveProfile=event=>{
  if(!validate(event))return;
  if(!usernameChanged&&!changingPassword){setError('请修改用户名或填写新密码');return}
  submit(async()=>{
   const result=await updateAccountProfile({current_password:currentPassword,
    ...(usernameChanged?{username:nextUsername}:{}),...(changingPassword?{new_password:newPassword}:{})});
   onSession({...session,user:result.user});setNextUsername(result.user.username);
   setCurrentPassword('');setNewPassword('');setRepeatPassword('');setSubmitted(false);setNotice('账号资料已更新');
  });
 };
 const setAvatar=file=>{if(!file)return;if(file.size>5*1024*1024){setError('头像不能超过 5 MB');return}submit(async()=>{const result=await uploadAccountAvatar(file);onSession({...session,user:result.user});setNotice('头像已更新')})};
 const anonymous=<div className="auth-form">
  <div className="auth-title"><img src={brandMark} alt=""/><div><h1>{registering?'注册':'登录'} Vela</h1><p>{registering?'创建账号并保存当前匿名数据':'登录后访问你的会话与工作区'}</p></div></div>
  {direct&&<div className="auth-switch">
   <button type="button" disabled={busy} className={!registering?'active':''} onClick={()=>switchMode('login')}>登录</button>
   <button type="button" disabled={busy} className={registering?'active':''} onClick={()=>switchMode('register')}>注册</button>
  </div>}
  <form key={mode} onSubmit={authenticate} onChange={edited}>
   <AccountField label="账号" autoFocus autoComplete="username" value={username} onChange={setUsername}
    submitted={submitted} problem={problems.username} hint={registering?usernameHint:''}/>
   <AccountField label="密码" autoComplete={registering?'new-password':'current-password'}
    value={registering?registerPassword:loginPassword} onChange={registering?setRegisterPassword:setLoginPassword}
    submitted={submitted} problem={problems.password} hint={registering?passwordHint:''}/>
   {registering&&<AccountField label="再次输入" autoComplete="new-password" value={registerRepeat}
    onChange={setRegisterRepeat} submitted={submitted} problem={problems.repeat}/>}
   {error&&<p className="auth-error" role="alert">{error}</p>}
   <button className="auth-primary" disabled={busy}>{registering?<UserRound size={15}/>:<LogIn size={15}/>} {busy?'正在处理':registering?'创建账号':'登录'}</button>
  </form>
 </div>;
 const settings=authenticated?<div className="account-settings account-workspace">
  <header className="account-workspace-header">
   <button type="button" className="avatar-control" disabled={!direct||busy} onClick={()=>direct&&avatarInput.current?.click()} aria-label={direct?'更换头像':'当前头像'}><AccountAvatar user={session.user}/>{direct&&<span className="avatar-edit-badge"><Upload size={12}/></span>}</button>
   <input ref={avatarInput} hidden type="file" accept="image/png,image/jpeg,image/webp,image/gif" onChange={event=>{setAvatar(event.target.files?.[0]);event.target.value=''}}/>
   <div><h1>{session.user.username}</h1><p>{session.ingress==='wj'?'企业接入账号':'浏览器账号'} · 个人工作区</p></div>
  </header>
  <div className="account-workspace-body">
   <nav className="account-nav" aria-label="个人中心导航">
    <button className={section==='profile'?'active':''} onClick={()=>setSection('profile')}><UserRound size={15}/><span><b>账号资料</b><small>头像、名称与密码</small></span><ChevronRight size={14}/></button>
    <button className={section==='priority'?'active':''} onClick={()=>setSection('priority')}><Clock3 size={15}/><span><b>任务调度</b><small>默认排队优先级</small></span><ChevronRight size={14}/></button>
    <button aria-label="我的 Skill" className={section==='skills'?'active':''} onClick={()=>setSection('skills')}><Box size={15}/><span><b>我的 Skill</b><small>个人方法与工具</small></span><ChevronRight size={14}/></button>
   </nav>
   <main className="account-content">
    {section==='profile'&&<section className="account-section">
     <header><div><h2>账号资料</h2><p>管理你的公开名称、头像和登录凭据。</p></div>{direct&&session.user.avatar_version>0&&<button className="avatar-remove" type="button" onClick={()=>submit(async()=>{const result=await deleteAccountAvatar();onSession({...session,user:result.user});setNotice('已移除头像')})}>移除头像</button>}</header>
     <form className="profile-form" onSubmit={saveProfile} onChange={edited}>
      {direct&&<AccountField label="用户名" autoComplete="username" value={nextUsername} onChange={setNextUsername}
       submitted={submitted} problem={problems.username} hint={usernameHint}/>}
      <AccountField label="当前密码" autoComplete="current-password" value={currentPassword}
       onChange={setCurrentPassword} submitted={submitted} problem={problems.current}/>
      <div className="profile-passwords">
       <AccountField label="新密码" autoComplete="new-password" placeholder="不修改可留空" value={newPassword}
        onChange={setNewPassword} submitted={submitted} problem={problems.password} hint={passwordHint}/>
       <AccountField label="确认新密码" autoComplete="new-password" value={repeatPassword}
        onChange={setRepeatPassword} submitted={submitted} problem={problems.repeat}/>
      </div>
      <button className="profile-save" disabled={busy}><KeyRound size={14}/>保存更改</button>
     </form>
     {notice&&<p className="auth-notice" role="status">{notice}</p>}{error&&<p className="auth-error" role="alert">{error}</p>}
    </section>}
    {section==='priority'&&<section className="account-section"><header><div><h2>任务调度</h2><p>资源繁忙时，高档位任务有更高概率被优先选中，但不会抢占已经运行的任务。</p></div></header><AccountTurnPriority key={session.user.id}/></section>}
    {section==='skills'&&<React.Suspense fallback={<div className="account-section account-loading">正在加载 Skill…</div>}><UserSkillsPanel/></React.Suspense>}
   </main>
  </div>
  <footer className="profile-footer"><span>账号内容仅当前用户可见</span><button className="auth-logout" onClick={()=>submit(async()=>{await logoutAccount();location.reload()})}><LogOut size={14}/>退出登录</button></footer>
 </div>:null;
 return <div className={`auth-overlay ${required?'required':''}`} role="dialog" aria-modal="true"><div className="auth-panel">{!required&&<button className="auth-close" aria-label="关闭账号设置" onClick={onClose}><X size={17}/></button>}{authenticated?settings:anonymous}</div></div>;
}

function Inspector({open,onClose,view,setView,progress,thread,turn,projectFiles,jobs,mediaJobs,siteProjects,onCancelJob,onRefresh,onMediaRefresh,onPreview,onSandboxControl}){
 const input=useRef(null),[turnFiles,setTurnFiles]=useState([]),[uploadBusy,setUploadBusy]=useState(false),[uploadError,setUploadError]=useState(''),assets=projectFiles.filter(item=>item.path.startsWith('assets/')),artifacts=projectFiles.filter(item=>item.path.startsWith('artifacts/'));
 useEffect(()=>{let active=true;if(!open||view!=='workspace'||!turn?.id||!turn.project_files_frozen){setTurnFiles([]);return()=>{active=false}}listTurnProjectFiles(turn.id).then(value=>{if(active)setTurnFiles(value)}).catch(()=>{if(active)setTurnFiles([])});return()=>{active=false}},[open,view,turn?.id,turn?.project_files_frozen]);
 const rename=async(item,path)=>{await renameProjectFile(item.id,path);await onRefresh()};
 const remove=async item=>{await deleteProjectFile(item.id);await onRefresh()};
 const history=item=>projectFileHistory(thread.id,item.path);
 const restore=async item=>{await restoreProjectFile(item.id);await onRefresh()};
 const compare=(left,right)=>compareProjectFiles(left.id,right.id);
 const [reuseNotice,setReuseNotice]=useState(null);
 const add=async files=>{
  setUploadBusy(true);setUploadError('');setReuseNotice(null);
  let committed=0,reused=0;
  const failures=[];
  try{
   for(const file of files){
    try{
     await uploadProjectFile(thread.id,file,progress=>{if(progress.reused)reused++});
     committed++;
    }catch(value){failures.push(`${file.name}：${value.message||'上传失败'}`)}
   }
   if(reused)setReuseNotice({threadId:thread.id,count:reused});
   if(committed)await onRefresh();
   if(failures.length)setUploadError(failures.join('；'));
  }finally{setUploadBusy(false)}
 };
 return <aside id="workspace" aria-label="工作区" className={`inspector ${open?'open':''}`}>
 <WorkspaceTabs view={view} onChange={setView} onClose={onClose}/>
 {view==='progress'?progress:view==='sandbox'?<SandboxWorkbench thread={thread} turn={turn} onControlChange={onSandboxControl}/>:<><section><h2>运行配置</h2><dl><dt>Harness</dt><dd>{harnessLabels[turn?.harness||thread?.harness]||'—'}</dd><dt>Model</dt><dd>{turn?.model||thread?.model||'—'}</dd><dt>Status</dt><dd>{turn?statusLabels[turn.state]||turn.state:'Idle'}</dd></dl>{turn?.project_files_frozen&&<div className="turn-file-snapshot"><b>本轮实际输入</b>{turnFiles.length?turnFiles.map(item=><span key={item.id} title={item.path}>{item.path} · v{item.version} · {item.sha256.slice(0,8)}</span>):<span>本轮启动时没有项目文件</span>}</div>}</section><MediaJobs jobs={mediaJobs} onRefresh={onMediaRefresh}/><SiteProjects projects={siteProjects} onRefresh={onRefresh}/><BackgroundJobs jobs={jobs} onCancel={onCancelJob}/>{reuseNotice&&reuseNotice.threadId===thread?.id&&<p role="status">已秒传 {reuseNotice.count} 个文件</p>}{uploadError&&<p className="interaction-error" role="alert">{uploadError}</p>}{thread&&<button className="workspace-upload" disabled={uploadBusy} onClick={()=>input.current.click()}><Upload size={14}/>{uploadBusy?'正在上传':'上传为项目输入新版本'}</button>}<input hidden multiple type="file" ref={input} onChange={event=>{add([...event.target.files]);event.target.value=''}}/><ProjectFiles title="项目素材" files={assets} onRename={rename} onDelete={remove} onHistory={history} onRestore={restore} onCompare={compare} onOpen={onPreview}/><ProjectFiles title="项目成果" files={artifacts} onRename={rename} onDelete={remove} onHistory={history} onRestore={restore} onCompare={compare} onOpen={onPreview}/></>}</aside>;
}

function App(){
 const graphButton=useRef(null);
 const [session,setSession]=useState(null),[startup,setStartup]=useState({state:'loading',stage:'session',error:''}),[startupRetry,setStartupRetry]=useState(0),[authOpen,setAuthOpen]=useState(false),[threads,setThreads]=useState([]),[catalog,setCatalog]=useState([]),[thread,setThread]=useState(null),[threadControl,setThreadControl]=useState(null),[turns,setTurns]=useState([]),[items,setItems]=useState([]),[interactions,setInteractions]=useState([]),[projectFiles,setProjectFiles]=useState([]),[jobGroupDrafts,setJobGroupDrafts]=useState([]),[jobWaits,setJobWaits]=useState([]),[mediaDrafts,setMediaDrafts]=useState([]),[mediaJobs,setMediaJobs]=useState([]),[siteDrafts,setSiteDrafts]=useState([]),[siteJobs,setSiteJobs]=useState([]),[siteProjects,setSiteProjects]=useState([]),[sandboxControlled,setSandboxControlled]=useState(false),[archiveMode,setArchiveMode]=useState(false),[sidebar,setSidebar]=useState(false),[preview,setPreview]=useState(null),[settings,setSettings]=useState({harness:'claude',model:'',reasoning_level:''}),[refreshState,setRefreshState]=useState({stale:false,blocking:false,error:'',slices:[],lastSuccess:null}),[sidebarAction,setSidebarAction]=useState({busy:'',error:''});const source=useRef(null),refreshTimer=useRef(null),selectedThread=useRef(null),selectedRevision=useRef(''),viewEpoch=useRef(0),streamTurn=useRef(null),refreshing=useRef(false),refreshPending=useRef(false),readTurns=useRef(new Map()),reading=useRef(new Set()),sidebarBusy=useRef(''),liveTranscript=useRef(new Map()),modelProgress=useRef(new Map()),turnStateEvents=useRef(new Map());
 const [availableSkills,setAvailableSkills]=useState([]);
 const deletedThreadIds=useRef(new Set());
 const [drafts]=useState(createChatDrafts);
 const draft=drafts.get(thread?.id);
 const [opening,setOpening]=useState(null),[hasOlder,setHasOlder]=useState(false),[loadingOlder,setLoadingOlder]=useState(false);
 const [openedAt,setOpenedAt]=useState(null);
 const lastSelection=useRef(-Infinity),deferPanelsUntil=useRef(0);
 const historyRequest=useRef(null),firstSequence=useRef(null);
 const lastFullRefresh=useRef(-Infinity);
 const historyCount=useRef(HISTORY_PAGE),readController=useRef(null),transcriptBase=useRef(null);
 useEffect(()=>()=>readController.current?.abort(),[]);
 const [controlAction,setControlAction]=useState({busy:false,error:''}),controlBusy=useRef('');
 const [dismissedFailureTurn,setDismissedFailureTurn]=useState('');
 const [catalogRefresh,setCatalogRefresh]=useState({stale:false,error:'',lastSuccess:null});
 const [sidebarRefresh,setSidebarRefresh]=useState({stale:false,error:''}),catalogRequest=useRef(null);
 const [backgroundSnapshot,setBackgroundSnapshot]=useState(null);
 const backgroundRequest=useRef(null),backgroundRetry=useRef(null);
 const activeTurn=turns.find(turn=>!terminalStates.has(turn.state));
 const currentBackground=activeTurn&&backgroundSnapshot?.turnId===activeTurn.id?backgroundSnapshot:null;
 const backgroundJobs=currentBackground?.jobs||[];
 const backgroundStale=Boolean(currentBackground?.stale);
 const showWorkspaceWarning=usePersistentFailure(refreshState.stale||backgroundStale||sidebarRefresh.stale);
 const showCatalogWarning=usePersistentFailure(catalogRefresh.stale);
 const refreshFailureRef=useRef(refreshState.stale);refreshFailureRef.current=refreshState.stale;
 const staleSlices=backgroundStale?[...refreshState.slices,'后台任务']:refreshState.slices;
 const workspaceRefreshError=backgroundStale&&!refreshState.blocking
  ?`部分数据暂时无法刷新：${staleSlices.join('、')}`
  :refreshState.error||sidebarRefresh.error;
 const currentNetworkAccess=visibleNetworkAccess(activeTurn,session);
 useEffect(()=>attachWJ(session),[session?.ingress,session?.authenticated,session?.authentication_required,session?.user?.id]);
 useEffect(()=>setSandboxControlled(false),[thread?.id]);
 useEffect(()=>{modelProgress.current=new Map()},[thread?.id]);
 useEffect(()=>{document.body.dataset.networkAccess=currentNetworkAccess;return()=>{delete document.body.dataset.networkAccess}},[currentNetworkAccess]);
 useEffect(()=>{const url=accountAvatarUrl(session?.user);document.body.dataset.hasAvatar=url?'true':'false';if(url)document.body.style.setProperty('--account-avatar',`url(${JSON.stringify(url)})`);else document.body.style.removeProperty('--account-avatar');return()=>{delete document.body.dataset.hasAvatar;document.body.style.removeProperty('--account-avatar')}},[session?.user?.avatar_version]);
 const displayedItems=useRef(items),liveBatch=useRef(null),pendingCommit=useRef(null);
 useLayoutEffect(()=>{
  displayedItems.current=items;
  if(pendingCommit.current){
   const {received,timing}=pendingCommit.current;
   pendingCommit.current=null;
   timing.committed(received);
  }
 },[items]);
 const closeStream=()=>{liveBatch.current?.cancel();liveBatch.current=null;pendingCommit.current=null;clearTimeout(refreshTimer.current);refreshTimer.current=null;source.current?.close();source.current=null;streamTurn.current=null};
 useEffect(()=>()=>closeStream(),[]);
 const connect=(turn,selected,resume)=>{
  if(selectedThread.current!==selected.id||streamTurn.current===turn.id)return;
  const covered=resume?.turn_id===turn.id&&Number.isSafeInteger(resume.after)&&resume.after>=0;
  closeStream();streamTurn.current=turn.id;
  const stream=new EventSource(apiUrl(`turns/${turn.id}/events`+(covered?`?after=${resume.after}`:'')));
  source.current=stream;
  const epoch=viewEpoch.current;
  const timing=streamTiming();
  const current=()=>epoch===viewEpoch.current&&source.current===stream&&selectedThread.current===selected.id;
  const batch=frameBatch(received=>{
   if(!current())return;
   const text=liveTranscript.current,counts=modelProgress.current;
   pendingCommit.current={timing,received};
   setItems(rows=>{
    const withText=text.size?mergeLiveTranscript(rows,text).items:rows;
    return counts.size?mergeModelCharacterProgress(withText,counts).items:withText;
   });
  });
  liveBatch.current=batch;
  let progressOnly=true,lastSkipped=-Infinity,waitingForText=true;
  const update=(event,immediate=false)=>{
   if(epoch!==viewEpoch.current||source.current!==stream||selectedThread.current!==selected.id)return;
   progressOnly=progressOnly&&['item.delta','text_delta','tool_output','step_progress'].includes(event?.type);
   if(refreshTimer.current&&!immediate)return;
   if(immediate)clearTimeout(refreshTimer.current);
   refreshTimer.current=setTimeout(()=>{
    refreshTimer.current=null;
    const partial=progressOnly;progressOnly=true;
    if(source.current===stream)refresh(selected,epoch,false,null,partial).catch(()=>{});
   },immediate?0:100);
  };
  stream.addEventListener('text_delta',event=>{
   if(!current())return;
   try{
    const value=JSON.parse(event.data);
    const now=performance.now();
    if(now-lastSkipped>=8000&&coversTextDelta(displayedItems.current,liveTranscript.current,turn.id,value)){
     lastSkipped=now;
     return;
    }
   }catch{/* Fall back to the durable snapshot. */}
   timing.text();
   update(event,waitingForText);
   waitingForText=false;
  });
  for(const event of ['item.created','item.updated','item.delta','tool_started','tool_output','tool_finished','step_started','step_progress','step_finished','artifact_created','waiting_user','warning','error'])stream.addEventListener(event,update);
  stream.addEventListener('item.updated',event=>{
   if(epoch!==viewEpoch.current||source.current!==stream||selectedThread.current!==selected.id)return;
   try{
    const {thread_title:title}=JSON.parse(event.data);
    if(typeof title==='string'&&title)setThreads(rows=>rows.map(row=>row.id===selected.id?{...row,title}:row));
   }catch{} // Owner-scoped list refresh reconciles missing or malformed events.
  });
  stream.addEventListener('state',event=>{if(source.current!==stream||epoch!==viewEpoch.current)return;try{const sequence=Number(event.lastEventId),payload=JSON.parse(event.data),next=recordTurnStateEvent(turnStateEvents.current,{turn_id:turn.id,sequence,payload});if(next!==turnStateEvents.current){turnStateEvents.current=next;setTurns(current=>mergeTurnStateEvents(current,next))}}catch{update();return}update()});
  stream.addEventListener('live_text_delta',event=>{
   if(!current())return;
   try{
    const value=JSON.parse(event.data);
    if(!value.parts?.length)return;
    timing.text();
    liveTranscript.current=recordLiveTranscript(liveTranscript.current,value);
    batch.schedule();
   }catch{update()}
  });
  stream.addEventListener('model_character_progress',event=>{
   if(!current())return;
   try{
    modelProgress.current=recordModelCharacterProgress(modelProgress.current,JSON.parse(event.data));
    batch.schedule();
   }catch{update()}
  });
  let skipInitial=covered;
  stream.onerror=()=>{if(!current())return;timing.error();skipInitial=false;update()};
  stream.onopen=()=>{
   if(!current())return;
   timing.open();
   if(!skipInitial)update();
   skipInitial=false;
  };
 };
 // Background jobs query the sandbox Runtime and can outlive the transcript refresh.
 const refreshBackgroundJobs=async(turn,selected,epoch,retry=false,signal)=>{
  if(epoch!==viewEpoch.current||selectedThread.current!==selected.id)return false;
  if(!turn){backgroundRequest.current=null;backgroundRetry.current=null;return true}
  // Only the recovery timer or an explicit retry may repeat a failed read.
  const failed=backgroundRetry.current;
  if(failed?.turnId===turn.id&&failed.epoch===epoch&&!retry)return false;
  const previous=backgroundRequest.current;
  if(previous?.turnId===turn.id&&previous.epoch===epoch)return;
  const request={turnId:turn.id,epoch};
  backgroundRequest.current=request;
  const isCurrent=()=>backgroundRequest.current===request&&viewEpoch.current===epoch&&selectedThread.current===selected.id;
  try{
   const jobs=await listBackgroundJobs(turn.id,signal);
   if(!Array.isArray(jobs))throw new Error('后台任务响应无效');
   if(!isCurrent())return false;
   backgroundRetry.current=null;
   setBackgroundSnapshot({...request,jobs,stale:false});
   return true;
  }catch{
   if(isCurrent()){
    backgroundRetry.current=request;
    setBackgroundSnapshot(current=>({...request,
     jobs:current?.turnId===turn.id?current.jobs:[],stale:true}));
   }
   return false;
  }finally{
   if(backgroundRequest.current===request)backgroundRequest.current=null;
  }
 };
 const mediaRead=useRef(null);
 const refresh=useCallback(async(selected,epoch=viewEpoch.current,healthCheck=false,onOpen=null,progressOnly=false)=>{
  const current=()=>epoch===viewEpoch.current&&selectedThread.current===selected?.id;
  if(!selected||!current())return;
  if(refreshing.current===epoch){
   const pending=refreshPending.current;
   refreshPending.current={epoch,progressOnly:progressOnly&&(pending?.epoch!==epoch||pending.progressOnly)};
   return;
  }
  refreshing.current=epoch;
  const controller=new AbortController(),{signal}=controller;
  readController.current=controller;
  const timer=setTimeout(()=>controller.abort(),20000);
  try{
   const id=selected.id,requestedCount=onOpen?HISTORY_PAGE:historyCount.current;
   const {turns:nextTurns,messages,batched,resume}=await threadOverview(
    id,requestedCount,signal,onOpen?null:transcriptBase.current,progressOnly);
   if(!current())return;
   // An independent history read won the race. Reconcile at the wider
   // window so a late snapshot cannot discard the newly prepended rows.
   if(!onOpen&&requestedCount!==historyCount.current){
    refreshPending.current={epoch,progressOnly:false};
    return;
   }
   const projectedTurns=mergeTurnStateEvents(nextTurns,turnStateEvents.current);
   const active=projectedTurns.find(turn=>!terminalStates.has(turn.state)),latest=projectedTurns.at(-1);
   if(onOpen){
    historyCount.current=HISTORY_PAGE;
    firstSequence.current=null;
    setItems([]);setHasOlder(false);setThreadControl(null);setBackgroundSnapshot(null);
    setInteractions([]);setProjectFiles([]);setJobGroupDrafts([]);setJobWaits([]);
    setMediaDrafts([]);setMediaJobs([]);setSiteDrafts([]);setSiteJobs([]);setSiteProjects([]);
    setRefreshState({stale:false,blocking:true,error:'',slices:[],lastSuccess:null});
    onOpen();
   }
   const unchanged=selectedRevision.current===(latest?`${latest.id}:${latest.state}`:'');
   selectedRevision.current=latest?`${latest.id}:${latest.state}`:'';
   setTurns(prev=>reuseSnapshotRows(prev,projectedTurns));
   const failed=[];
   transcriptBase.current=messages.status==='fulfilled'?messages.value.base:null;
   if(messages.status==='fulfilled'){
    const transcript=mergeLiveTranscript(messages.value.items,liveTranscript.current);
    liveTranscript.current=transcript.overlays;
    const model=mergeModelCharacterProgress(transcript.items,modelProgress.current);
    modelProgress.current=model.overlays;
    setItems(prev=>reuseSnapshotRows(prev,model.items));
    firstSequence.current=model.items[0]?.sequence;
    setHasOlder(messages.value.hasOlder);
   }else failed.push('消息');
   if(active)connect(active,selected,messages.status==='fulfilled'?resume:null);else closeStream();
   if(progressOnly&&active&&unchanged&&!failed.length&&!refreshFailureRef.current)return true;
   const load=async(section,entries)=>{
    // A late panel snapshot must not replace a newer media-only read.
    const mediaSnapshot=mediaRead.current;
    let results;
    if(batched){
     let snapshot;
     try{snapshot=await workspaceSection(id,section,signal)}catch{snapshot=null}
     results=entries.map(([, , ,key])=>({status:'fulfilled',value:snapshot?.[key]}));
    }else{
     results=await Promise.allSettled(entries.map(([,read])=>read(id,signal)));
    }
    if(!current())return;
    results.forEach((result,index)=>{
     const [label,,write]=entries[index],value=result.value;
     if(result.status!=='fulfilled'||(write===setThreadControl?(!value||typeof value!=='object'):!Array.isArray(value))){
      failed.push(label);return;
     }
     if(write===setMediaJobs){
      if(mediaRead.current!==mediaSnapshot)return;
      mediaSnapshot?.controller?.abort();
      mediaRead.current=null;
     }
     if(write===setThreadControl)write(value);
     else write(prev=>reuseSnapshotRows(prev,value));
    });
   };
   const publish=blocking=>setRefreshState({stale:!!failed.length,blocking,
    error:failed.length?`部分数据暂时无法刷新：${failed.join('、')}`:'',slices:[...failed],lastSuccess:Date.now()});
   await load('controls',[['用户确认',listInteractions,setInteractions,'interactions'],['暂停状态',getThreadPause,setThreadControl,'pause'],
    ['项目文件',listProjectFiles,setProjectFiles,'files']]);
   if(!current())return;
   const blocking=!!failed.length;
   if(!blocking)lastFullRefresh.current=performance.now();
   if(onOpen){
    publish(blocking);
    const remaining=deferPanelsUntil.current-performance.now();
    if(remaining>0){
     await new Promise(resolve=>setTimeout(resolve,remaining));
     if(!current())return;
    }
   }
   void refreshBackgroundJobs(active,selected,epoch,false,signal);
   await load('panels',[['任务组确认',listJobGroupDrafts,setJobGroupDrafts,'groups'],['子任务进度',listJobWaits,setJobWaits,'waits'],
    ['媒体确认',listMediaDrafts,setMediaDrafts,'mediaDrafts'],['媒体任务',listMediaJobs,setMediaJobs,'mediaJobs'],
    ['站点确认',listSiteDrafts,setSiteDrafts,'siteDrafts'],['站点任务',listSiteJobs,setSiteJobs,'siteJobs'],['已部署站点',listSiteProjects,setSiteProjects,'sites']]);
   if(!current())return;
   publish(blocking);
   return healthCheck?!failed.length:true;
  }catch(value){
   if(!current())return;
   if(!onOpen)setRefreshState(prev=>({...prev,stale:true,blocking:true,error:value.message||'工作区连接暂时中断'}));
   throw value;
  }finally{
   clearTimeout(timer);
   if(refreshing.current===epoch)refreshing.current=false;
   const pending=refreshPending.current;
   if(pending?.epoch===epoch){
    refreshPending.current=false;
    if(current())setTimeout(()=>refresh(selected,epoch,false,null,pending.progressOnly).catch(()=>{}),0);
   }
  }
 },[]);
 const loadOlder=useCallback(async()=>{
  const before=firstSequence.current,epoch=viewEpoch.current;
  if(!thread||selectedThread.current!==thread.id||historyRequest.current||!Number.isInteger(before))return;
  const controller=new AbortController();
  historyRequest.current=controller;
  setLoadingOlder('loading');
  const timeout=setTimeout(()=>controller.abort(),20000);
  try{
   const page=await recentItems(thread.id,HISTORY_PAGE,controller.signal,null,null,before);
   if(epoch!==viewEpoch.current)return;
   if(before!==firstSequence.current)throw new Error('消息列表已更新');
   const base=transcriptBase.current;
   if(base?.id===thread.id&&base.items){
    if(base.beforeTurn){
     const covered=await coverItemTurns(thread.id,base.turns,base.beforeTurn,page.items,controller.signal);
     if(epoch!==viewEpoch.current)return;
     if(base!==transcriptBase.current||before!==firstSequence.current)throw new Error('会话已更新，请重试');
     base.beforeTurn=covered.before;
     base.turns=covered.turns;
     setTurns(prev=>reuseSnapshotRows(prev,mergeTurnStateEvents(covered.turns,turnStateEvents.current)));
    }
    base.items=[...page.items,...base.items];
    base.hasOlder=page.hasOlder;
   }
   historyCount.current+=page.items.length;
   firstSequence.current=page.items[0]?.sequence??before;
   setItems(current=>[...page.items,...current]);
   setHasOlder(page.hasOlder);
   setLoadingOlder(false);
  }catch{
   if(epoch===viewEpoch.current)setLoadingOlder('failed');
  }finally{
   clearTimeout(timeout);
   if(historyRequest.current===controller)historyRequest.current=null;
  }
 },[thread]);
 const canRecover=startup.state==='ready'&&!session?.authentication_required&&Boolean(thread);
 useAutomaticRecovery({enabled:canRecover&&refreshState.stale,retrying:true,
  request:()=>refresh(thread,viewEpoch.current,true)});
 const retryBackground=()=>refreshBackgroundJobs(activeTurn,thread,viewEpoch.current,true);
 useAutomaticRecovery({enabled:canRecover&&backgroundStale,retrying:true,request:retryBackground});
 const retryWorkspace=()=>{
  if(!thread)return;
  if(backgroundStale)void retryBackground();
  if(!backgroundStale||refreshState.stale)void refresh(thread).catch(()=>{});
 };
 useEffect(()=>{
  const latest=turns.at(-1),selectedId=thread?.id,summary=threads.find(row=>row.id===selectedId);
  const mark=async()=>{
   if(!latest||(summary?.latest_turn_id&&summary.latest_turn_id!==latest.id)||latest.thread_id!==selectedId||latest.state!=='COMPLETED'||document.visibilityState!=='visible'||!document.hasFocus()||selectedThread.current!==selectedId||readTurns.current.get(selectedId)===latest.id||reading.current.has(latest.id))return;
   reading.current.add(latest.id);
   try{const result=await markThreadRead(selectedId,latest.id);if(result.read_turn_id===latest.id){readTurns.current.set(selectedId,latest.id);setThreads(rows=>rows.map(row=>row.id===selectedId&&row.latest_turn_id===latest.id?{...row,last_read_turn_id:latest.id,unread_completion:false}:row))}}catch{}finally{reading.current.delete(latest.id)}
  };
  mark();window.addEventListener('focus',mark);document.addEventListener('visibilitychange',mark);
  return()=>{window.removeEventListener('focus',mark);document.removeEventListener('visibilitychange',mark)};
 },[thread?.id,turns,items,threads]);
 const applyCatalog=useCallback(options=>{setCatalog(options);const stale=options.filter(item=>item.inventory?.stale),timestamps=stale.map(item=>Date.parse(item.inventory?.last_success_at||'')).filter(Number.isFinite),freshTimes=options.map(item=>Date.parse(item.inventory?.last_success_at||'')).filter(Number.isFinite),backendSuccess=(timestamps.length?Math.min(...timestamps):freshTimes.length?Math.min(...freshTimes):null);setCatalogRefresh(current=>({stale:Boolean(stale.length),error:stale.length?`模型目录信息已过期：${stale.map(item=>item.label).join('、')}`:'',lastSuccess:backendSuccess??(stale.length?current.lastSuccess:Date.now())}));if(!options.length)return;setSettings(current=>current.model?current:loadModelChoice('draft')||defaultSettings(options))},[]);
 const refreshCatalogNow=useCallback(async(force=false)=>{if(catalogRequest.current)return catalogRequest.current;const request=(async()=>{try{const options=await getHarnessCatalog(force===true);applyCatalog(options);return !options.some(item=>item.inventory?.stale)}catch(value){setCatalogRefresh(current=>({...current,stale:true,error:value.message||'模型目录刷新失败'}));return false}})();catalogRequest.current=request;try{return await request}finally{if(catalogRequest.current===request)catalogRequest.current=null}},[applyCatalog]);
 useEffect(()=>{saveModelChoice(thread?.id||'draft',settings)},[settings,thread?.id]);
 useEffect(()=>{
  if(!session||session.authentication_required)return;
  let cancelled=false,timer=null,running=false,failures=0;
  const schedule=delay=>{if(!cancelled)timer=setTimeout(poll,Math.min(30000,Math.round(delay*(.8+Math.random()*.4))))};
  const poll=async()=>{
   if(cancelled)return;
   if(document.visibilityState!=='visible'){schedule(5000);return}
   if(running){schedule(1000);return}
   running=true;let delay=5000;
   try{
    const rows=(await listThreads(archiveMode)).filter(value=>!deletedThreadIds.current.has(value.id));
    setThreads(current=>preserveEqualRows(current,rows));
    failures=0;setSidebarRefresh({stale:false,error:''});
    delay=rows.some(value=>value.latest_turn_state&&!terminalStates.has(value.latest_turn_state))?2000:5000;
    const current=rows.find(value=>value.id===selectedThread.current);
    if(current&&!refreshFailureRef.current){
     const changed=`${current.latest_turn_id||''}:${current.latest_turn_state||''}`!==selectedRevision.current;
     // Capacity can change without a state event on this Turn. Reuse the
     // existing sidebar tick and the incremental overview, not a new timer.
     if(changed||current.latest_turn_state==='QUEUED'){
      await refresh(current,viewEpoch.current,false,null,!changed).catch(()=>{});
     }
    }
   }catch(value){failures+=1;delay=Math.min(30000,5000*2**Math.min(failures-1,3));setSidebarRefresh({stale:true,error:value.message||'会话状态刷新失败'})}
   finally{running=false;schedule(delay)}
  };
  const visible=()=>{if(document.visibilityState==='visible'){clearTimeout(timer);poll()}};
  schedule(5000);document.addEventListener('visibilitychange',visible);
  return()=>{cancelled=true;clearTimeout(timer);document.removeEventListener('visibilitychange',visible)};
 },[archiveMode,session?.authentication_required,refresh]);
 const needsWorkRefresh=siteJobs.some(job=>!terminalSiteStatuses.has(job.status))||jobWaits.some(wait=>wait.state==='RUNNING');
 useEffect(()=>{
  if(!thread||refreshState.stale||!needsWorkRefresh)return;
  let timer;
  const poll=()=>{
   if(document.visibilityState==='visible'&&refreshing.current!==viewEpoch.current&&
       !refreshTimer.current&&performance.now()-lastFullRefresh.current>=900)void refresh(thread).catch(()=>{});
  };
  const visibility=()=>{
   clearInterval(timer);
   if(document.visibilityState==='visible'){
    poll();
    timer=setInterval(poll,1000);
   }
  };
  if(document.visibilityState==='visible')timer=setInterval(poll,1000);
  document.addEventListener('visibilitychange',visibility);
  return()=>{clearInterval(timer);document.removeEventListener('visibilitychange',visibility)};
 },[thread?.id,refreshState.stale,needsWorkRefresh,refresh]);
 const sidebarMessage=value=>{const code=value?.code||value?.message||'';if(/active_|prevents_|cannot_be|published_site/.test(code))return '该会话仍有后台任务、清理或已发布站点，请等待完成或先处理相关资源。';return value?.message||'会话操作失败，请重试'};
 const runSidebar=async(id,action)=>{if(sidebarBusy.current)return false;sidebarBusy.current=id;setSidebarAction({busy:id,error:''});try{await action();return true}catch(value){setSidebarAction({busy:'',error:sidebarMessage(value)});try{setThreads(await listThreads(archiveMode));if(thread)await refresh(thread)}catch{}return false}finally{sidebarBusy.current='';setSidebarAction(current=>({...current,busy:''}))}};
 const select=async(value,historyMode='push')=>{
  if(sidebarBusy.current&&!String(sidebarBusy.current).startsWith('select-'))return;
  const clicked=performance.now();
  // Only coalesce auxiliary reads during a burst. Messages, input safety
  // checks and event streams never wait for this window.
  deferPanelsUntil.current=clicked-lastSelection.current<350?clicked+160:0;
  lastSelection.current=clicked;
  void preloadMarkdown();
  const previous=thread,epoch=++viewEpoch.current,busyId=`select-${value.id}-${epoch}`;
  historyRequest.current?.abort();historyRequest.current=null;setLoadingOlder(false);
  readController.current?.abort();closeStream();clearTimeout(refreshTimer.current);refreshTimer.current=null;
  sidebarBusy.current=busyId;setSidebarAction({busy:busyId,error:''});setOpening(value);setPreview(null);
  liveTranscript.current=new Map();turnStateEvents.current=new Map();modelProgress.current=new Map();
  selectedThread.current=value.id;selectedRevision.current=`${value.latest_turn_id||''}:${value.latest_turn_state||''}`;
  const finish=()=>{if(sidebarBusy.current===busyId){sidebarBusy.current='';setOpening(null);setSidebarAction(prev=>({...prev,busy:''}))}};
  try{
   await refresh(value,epoch,false,()=>{
    setOpenedAt(clicked);setThread(value);
    setSettings(loadModelChoice(value.id,value.harness)||availableThreadSettings(catalog,{harness:value.harness,model:value.model,reasoning_level:value.reasoning_level}));
    setSidebar(false);if(historyMode!=='none')writeThreadUrl(value.id,historyMode);
    finish();
   });
  }catch(error){
   if(epoch!==viewEpoch.current||sidebarBusy.current!==busyId)return;
   viewEpoch.current+=1;selectedThread.current=previous?.id||null;selectedRevision.current='';
   setSidebarAction({busy:'',error:`无法打开“${value.title}”：${error.message||'加载失败'}`});
   if(previous)void refresh(previous).catch(()=>{});
  }finally{finish()}
 };
 useEffect(()=>{let cancelled=false;(async()=>{setStartup({state:'loading',stage:'session',error:''});try{const value=await ensureSession();if(cancelled)return;setSession(value);if(value.authentication_required){setStartup({state:'ready',stage:'session',error:''});return}setStartup({state:'loading',stage:'workspace',error:''});const [rows,archivedRows,options,skillPage]=await Promise.all([listThreads(),listThreads(true),getHarnessCatalog(),value.authenticated?listUserSkills():Promise.resolve({items:[]})]);if(cancelled)return;setAvailableSkills(skillPage.items||[]);applyCatalog(options);const requested=[...rows,...archivedRows].find(item=>item.id===urlThread()),requestedArchived=Boolean(requested?.archived_at);setArchiveMode(requestedArchived);setThreads(requestedArchived?archivedRows:rows);if(requested){viewEpoch.current+=1;const epoch=viewEpoch.current;selectedThread.current=requested.id;selectedRevision.current=`${requested.latest_turn_id||''}:${requested.latest_turn_state||''}`;void refresh(requested,epoch,false,()=>{if(cancelled)return;setThread(requested);setSettings(loadModelChoice(requested.id,requested.harness)||availableThreadSettings(options,{harness:requested.harness,model:requested.model,reasoning_level:requested.reasoning_level}));writeThreadUrl(requested.id,'replace');setStartup({state:'ready',stage:'workspace',error:''})}).catch(error=>{if(!cancelled&&epoch===viewEpoch.current)setStartup({state:'failed',stage:'workspace',error:error.message||'初始化失败'})});return;}else if(urlThread())writeThreadUrl('','replace');if(!cancelled)setStartup({state:'ready',stage:'workspace',error:''})}catch(value){if(!cancelled)setStartup(current=>({state:'failed',stage:current.stage,error:value.message||'初始化失败'}))}})();return()=>{cancelled=true}},[startupRetry,applyCatalog,refresh]);
 useEffect(()=>{
  if(!session?.authenticated)return;
  let latest=0;
  const reload=()=>{
   const request=++latest;
   listUserSkills().then(value=>{
    if(request===latest&&Array.isArray(value?.items))setAvailableSkills(value.items);
   }).catch(()=>{});
  };
  addEventListener('user-skill-installed',reload);
  return()=>{latest++;removeEventListener('user-skill-installed',reload)};
 },[session?.authenticated,session?.user?.id]);
 useAutomaticRecovery({enabled:startup.state==='ready'&&!session?.authentication_required,retrying:catalogRefresh.stale,request:refreshCatalogNow});
 const newThread=(historyMode='push')=>{historyRequest.current?.abort();historyRequest.current=null;readController.current?.abort();transcriptBase.current=null;setOpening(null);setHasOlder(false);setLoadingOlder(false);historyCount.current=HISTORY_PAGE;viewEpoch.current+=1;liveTranscript.current=new Map();turnStateEvents.current=new Map();selectedThread.current=null;selectedRevision.current='';clearTimeout(refreshTimer.current);refreshTimer.current=null;closeStream();setOpenedAt(null);setThread(null);setThreadControl(null);setTurns([]);setItems([]);setInteractions([]);setProjectFiles([]);setBackgroundSnapshot(null);setJobGroupDrafts([]);setJobWaits([]);setMediaDrafts([]);setMediaJobs([]);setSiteDrafts([]);setSiteJobs([]);setSiteProjects([]);setRefreshState({stale:false,blocking:false,error:'',slices:[],lastSuccess:null});setSidebar(false);if(historyMode!=='none')writeThreadUrl('',historyMode);if(catalog.length)setSettings(loadModelChoice('draft')||defaultSettings(catalog))};
 useEffect(()=>{const navigate=()=>{const target=threads.find(value=>value.id===urlThread());if(target&&target.id!==selectedThread.current)select(target,'none');else if(!target&&selectedThread.current)newThread('none')};addEventListener('popstate',navigate);return()=>removeEventListener('popstate',navigate)},[threads,catalog]);
 const removeThread=async value=>{if(!confirm(`删除会话“${value.title}”？`))return;await runSidebar(`delete-${value.id}`,async()=>{await deleteThread(value.id);deletedThreadIds.current.add(value.id);drafts.remove(value.id);setThreads(current=>current.filter(item=>item.id!==value.id));if(value.id===selectedThread.current)newThread('replace')})};
 const toggleArchive=async()=>{await runSidebar('toggle-archive',async()=>{const next=!archiveMode,rows=await listThreads(next);newThread('replace');setArchiveMode(next);setThreads(rows);setSidebar(true)})};
 const beginNew=async()=>{const pending=String(sidebarBusy.current||'');if(pending&&!pending.startsWith('select-'))return;const fromArchive=archiveMode;sidebarBusy.current='';setSidebarAction({busy:'',error:''});drafts.newConversation();newThread();if(!fromArchive)return;const busyId='new-thread';sidebarBusy.current=busyId;setSidebarAction({busy:busyId,error:''});setArchiveMode(false);setThreads([]);try{const rows=await listThreads(false);if(sidebarBusy.current===busyId)setThreads(rows)}catch(value){if(sidebarBusy.current===busyId)setSidebarAction({busy:'',error:sidebarMessage(value)})}finally{if(sidebarBusy.current===busyId){sidebarBusy.current='';setSidebarAction(current=>({...current,busy:''}))}}};
 const changeArchive=async value=>{await runSidebar(`archive-${value.id}`,async()=>{await setThreadArchived(value.id,!archiveMode);setThreads(current=>current.filter(item=>item.id!==value.id));if(value.id===selectedThread.current)newThread('replace')})};
 const [pendingWrites]=useState(pendingChatWrites);
 const send=async(message,attachments,userSkillIds=[],wait=false)=>{
  if(opening||selectedThread.current!==(thread?.id??null)||drafts.get(thread?.id)!==draft||
     (activeTurn?.thread_id&&activeTurn.thread_id!==thread?.id))throw new Error('会话正在切换，请核对后重试');
  let selected=thread;
  const epoch=viewEpoch.current;
  if(!selected){
   // A short fallback remains usable offline or when the assistant omits metadata.
   selected=await createThread({...settings,title:Array.from(message).slice(0,24).join('')});
   drafts.bind(draft,selected.id);
   setThreads(current=>[selected,...current.filter(item=>item.id!==selected.id)]);
   if(viewEpoch.current===epoch&&selectedThread.current===null){
    viewEpoch.current+=1;selectedThread.current=selected.id;
    setThread(selected);writeThreadUrl(selected.id);
   }
  }
  if(threadControl?.state==='PAUSING'||threadControl?.state==='RESUMING')throw new Error('暂停状态正在切换，请稍后发送');
  if(threadControl?.state==='PAUSED'){
   const control=await resumeThread(selected.id);
   if(selectedThread.current===selected.id)setThreadControl(control);
  }
  const signature=writeSignature(selected.id,message,attachments,userSkillIds,settings);
  const pending=pendingWrites;
  const previous=pending.get(signature);
  // One draft has one retry identity. Never turn an uncertain append into a
  // second, independently queued submission just because the selector changed.
  if(wait&&previous?.turnId)throw new Error('这条消息的追加结果尚未确认，请先核对聊天记录。');
  let attempt=previous??{
   turnId:activeTurn&&!wait&&!shouldQueueNextTurn(activeTurn)?activeTurn.id:null,key:idempotencyKey()
  };
  // Commit the key before dispatch so a reload during the request is safe.
  pending.set(signature,attempt);
  const refreshAfterWrite=()=>refresh(selected).catch(()=>{}); // refresh publishes its own stale state
  let turn;
  try{
   if(attempt.turnId){
    try{
     const receipt=await appendTurnInput(attempt.turnId,{message,attachments,idempotency_key:attempt.key});
     if(!receipt?.id)throw new Error('追加消息的回执不完整，请刷新核对。');
     if(receipt.status==='unknown')throw new Error('追加消息送达情况待核对，请勿重复提交。');
     if(receipt.status==='failed')throw Object.assign(new Error('追加消息未送达。'),{status:409});
     pending.delete(signature);
     await refreshAfterWrite();
     return;
    }catch(error){
     if(error.code!=='turn_not_accepting_input')throw error;
     attempt={turnId:null,key:idempotencyKey()};
     pending.set(signature,attempt);
    }
   }
   turn=await createTurn(selected.id,{message,attachments,idempotency_key:attempt.key,...settings,
    delivery_mode:'queue',...(userSkillIds.length?{user_skill_ids:userSkillIds}:{})});
   if(!turn?.id||turn.thread_id!==selected.id)throw new Error('发送回执不完整，请刷新核对。');
   pending.delete(signature);
   if(selectedThread.current!==selected.id)return;
   setTurns(current=>current.some(item=>item.id===turn.id)?current:[...current,turn]);
  }catch(error){
   if(error.status>=400&&error.status<500&&error.status!==408)pending.delete(signature);
   void refreshAfterWrite();
   throw error;
  }
  if(!activeTurn&&!terminalStates.has(turn.state)){
   try{connect(turn,selected)}catch{/* Refresh also reconciles the active stream. */}
  }
  await refreshAfterWrite();
 };
 const stop=async()=>{if(thread){setThreadControl(await pauseThread(thread.id));await refresh(thread)}};
 const togglePause=async()=>{if(!thread||controlBusy.current)return;controlBusy.current=thread.id;setControlAction({busy:true,error:''});try{if(threadControl?.state==='PAUSED')setThreadControl(await resumeThread(thread.id));else setThreadControl(await pauseThread(thread.id));await refresh(thread)}catch(value){setControlAction({busy:false,error:value.message||'暂停状态切换失败，请重试'})}finally{controlBusy.current='';setControlAction(current=>({...current,busy:false}))}};
 const answerInteraction=useCallback(async(interaction,value)=>{
  const result=await respondInteraction(interaction.id,value);
  if(interaction.request?.skill_action&&value.action==='approve')
   dispatchEvent(new CustomEvent('user-skill-installed'));
  refresh(thread).catch(()=>{});
  return result;
 },[thread,refresh]);
 const cancelJob=async job=>{if(activeTurn){await (job.lifecycle==='service'?stopBackgroundService:cancelBackgroundJob)(activeTurn.id,job.id);await refresh(thread)}};
 const latest=turns.at(-1);
 const currentTurn=activeTurn||latest;
 const visibleWaits=useMemo(()=>displayJobWaits(jobWaits,jobGroupDrafts,thread?.id),
  [jobWaits,jobGroupDrafts,thread?.id]);
 const workspace=useWorkspace(thread);
 const inspector=workspace.open;
 const needsMediaRefresh=(inspector&&workspace.view==='workspace')||
  mediaJobs.some(job=>!terminalMediaStatuses.has(job.status)||job.status==='unknown');
 const mediaRefresh=useMediaRefresh(opening?null:thread?.id,needsMediaRefresh,selectedThread,viewEpoch,mediaRead,setMediaJobs);
 useEffect(()=>{setDismissedFailureTurn(latest?.state==='FAILED'&&failureTipDismissed(latest.id)?latest.id:'')},[latest?.id,latest?.state]);
 const selectedHarness=catalog.find(item=>item.id===settings.harness),catalogModels=selectedHarness?.models||[],fallbackModel=catalogModels.find(item=>item.available!==false)||catalogModels[0],models=useMemo(()=>catalogModels.some(item=>item.id===settings.model)||!settings.model?catalogModels:[...catalogModels,{id:settings.model,label:`${settings.model}（当前选择）`,reasoning:fallbackModel?.reasoning||[],available:false,error_code:'catalog_removed'}],[catalogModels,settings.model]),selectedModel=models.find(item=>item.id===settings.model)||fallbackModel,levels=selectedModel?.reasoning||[];
 const chooseHarness=id=>{const next=catalog.find(item=>item.id===id),model=next?.models.find(item=>item.id===next.default_model&&item.available!==false)||next?.models.find(item=>item.available!==false),level=model?.reasoning[Math.min(1,model.reasoning.length-1)];setSettings({harness:id,model:model?.id||'',reasoning_level:level?.id||''})};
 const chooseModel=useCallback(id=>{const model=models.find(item=>item.id===id),level=model?.reasoning[Math.min(1,model.reasoning.length-1)];setSettings(current=>({...current,model:id,reasoning_level:level?.id||''}))},[models,setSettings]);
 if(startup.state==='failed')return <div className="auth-loading startup-failed"><img src={brandMark} alt=""/><b>{startup.stage==='session'?'无法连接账号服务':'无法加载工作区'}</b><p>{startup.error}</p><button onClick={()=>setStartupRetry(value=>value+1)}><RotateCcw size={15}/>重试</button></div>;
 if(startup.state==='loading'||!session)return <div className="auth-loading"><img src={brandMark} alt=""/><span>{startup.stage==='session'?'正在连接':'正在加载工作区'}</span></div>;
 if(session.authentication_required)return <AccountPanel session={session} required onSession={setSession}/>;
 const controlLabel={PAUSING:'正在暂停',PAUSED:'已暂停',RESUMING:'正在恢复'}[threadControl?.state];
 const waitingForJobs=jobWaits.some(wait=>wait.state==='RUNNING'),waitingForCapacity=jobWaits.some(wait=>{const progress=wait.progress||{},remaining=Math.max(0,(progress.total||0)-(progress.terminal||0)-(progress.paused||0));return remaining>0&&(progress.capacity_waiting||0)>=remaining}),pendingMediaCount=mediaDrafts.filter(value=>value.status==='awaiting_confirmation').length,workRunning=Boolean(activeTurn||waitingForJobs),workLabel=controlLabel||(pendingMediaCount?`等待确认 ${pendingMediaCount} 项媒体生成`:waitingForJobs&&!activeTurn?(waitingForCapacity?'等待子任务执行环境':'等待子任务返回'):environmentStageLabel(currentTurn)||queuedStageLabel(currentTurn,activeTurn)||stageLabels[currentTurn?.execution_stage]||statusLabels[currentTurn?.state]||currentTurn?.state),failureItem=latest?.state==='FAILED'?[...items].reverse().find(item=>item.turn_id===latest.id&&item.type==='error'):null,failureMessage=latest?.error_message||failureItem?.summary||'本轮未能完成。请先查看运行图和已有成果，避免重复提交。',failureAction=latest?.error_action||'',failureReference=latest?.troubleshooting_id||'',showFailureTip=latest?.state==='FAILED'&&dismissedFailureTurn!==latest.id;
 const modelWarning=modelHealthLabel(selectedModel||{})&&<div className="model-health-note" role="status">{settings.model}：{modelHealthLabel(selectedModel||{})}。{selectedModel?.available===false?'已保留你的选择，请手动选择其他模型。':'你的模型选择已保留。'}</div>;
 const modelControls=<>{!thread&&<label><span>Harness</span><select aria-label="Harness" value={settings.harness} onChange={event=>chooseHarness(event.target.value)}>{catalog.map(item=><option value={item.id} key={item.id} disabled={item.available===false}>{item.label}{item.available===false?'（暂无可用模型）':''}</option>)}</select></label>}
  {thread&&<span className="thread-model-label">模型</span>}<ModelPicker harness={selectedHarness} models={models} value={settings.model} disabled={workRunning} onChoose={chooseModel} refresh={refreshCatalogNow}/>
  <label title="推理强度"><span>推理强度</span><select aria-label="推理强度" value={settings.reasoning_level} disabled={workRunning} onChange={event=>setSettings({...settings,reasoning_level:event.target.value})}>{levels.map(item=><option value={item.id} key={item.id}>{item.label}</option>)}</select></label></>;
 const home=!thread&&!opening&&!archiveMode;
 const approvalCounts={
  groups:jobGroupDrafts.filter(d=>['DRAFT','AWAITING_CONFIRMATION'].includes(d.state)).length,
  media:mediaDrafts.filter(d=>d.status==='awaiting_confirmation'&&d.confirmable!==false).length,
  sites:siteDrafts.filter(d=>d.status==='awaiting_confirmation').length,
 };
 const needsApproval=Object.values(approvalCounts).some(Boolean);
 const progressOpen=inspector&&workspace.view==='progress';
 const openTab=tab=>{setSidebar(false);workspace.switchTo(tab)};
 const startTime=timestamp(currentTurn?.admitted_at);
 const preparationLabel=activeTurn&&(environmentStageLabel(activeTurn)||queuedStageLabel(activeTurn,activeTurn));
 const output=activeTurn&&turnOutputProgress(items,activeTurn.id);
 const progressLabel=activeTurn?(preparationLabel||
  activeTurn.public_activity?.title||(activeTurn.state==='RUNNING'?
   (items.some(item=>item.turn_id===activeTurn.id&&item.type==='agent_message'&&item.summary)?'正在执行':'等待模型响应'):
   workLabel)):workLabel;
 const statusChip=thread&&currentTurn&&!opening&&<StatusChip key={'status-'+thread.id} running={workRunning} skipEntry={openedAt!=null&&deferPanelsUntil.current>openedAt}
   mobile={workspace.mobile} expanded={progressOpen} onToggle={()=>progressOpen?workspace.close():openTab('progress')}>
  <StatusSignal active={workRunning}/>
  <TurnOutputLabel identity={currentTurn.id} count={output?.count} response={output?.response}
   streaming={activeTurn?.state==='RUNNING'&&!activeTurn.cancel_requested&&!preparationLabel&&output?.streaming}>
   <span className={activeTurn&&!progressOpen?'agent-environment-progress':''} title={progressLabel}>{progressLabel}</span>
  </TurnOutputLabel>
  {activeTurn&&Number.isFinite(startTime)&&<RunClock start={startTime} compact/>}
  <ChevronDown size={13}/>
 </StatusChip>;
 return <div className={`app ${inspector?'with-inspector':''} ${workspace.collapsed?'nav-folded':''} ${workspace.focus?'focus-mode':''}`}><Sidebar threads={threads} busy={sidebarAction.busy} error={sidebarAction.error} readTurns={readTurns.current} current={opening||thread} onSelect={select} onNew={beginNew} onDelete={removeThread} onArchive={changeArchive} archived={archiveMode} onToggleArchive={toggleArchive} open={sidebar} onClose={()=>setSidebar(false)}/><main className={opening?'thread-opening':home?'vela-home':undefined} aria-busy={!!opening}><header className="topbar"><button className="icon-button mobile-only" aria-label="打开会话列表" onClick={()=>{workspace.close();setSidebar(true)}}><Menu size={18}/></button><div className="thread-heading"><h1>{opening?.title||threads.find(row=>row.id===thread?.id)?.title||thread?.title||(archiveMode?'已归档':'新对话')}</h1><span>{opening?'正在加载对话…':sandboxControlled?'用户正在接管沙箱':thread?workLabel:archiveMode?'选择一个归档会话查看':'在下方选择 Harness、模型与推理强度'}</span></div><button className="icon-button nav-trigger" title={workspace.collapsed?'展开会话列表':'收起会话列表'} onClick={workspace.toggleNavigation}><PanelRight size={17}/></button><div className="top-actions">{!workspace.mobile&&statusChip}<a className="task-mode-link" href="task-client/">任务模式</a>
 {thread&&!opening&&<ThreadSettings key={`settings-${thread.id}`} harness={harnessLabels[thread.harness]||thread.harness} running={workRunning}>
  {modelControls}
 </ThreadSettings>}
 {thread&&latest&&!opening&&<ExecutionGraph triggerRef={graphButton} key={thread.id} thread={thread} items={items} active={workRunning||mediaJobs.some(job=>!terminalMediaStatuses.has(job.status))||siteJobs.some(job=>!terminalSiteStatuses.has(job.status))}/>}{thread&&<button className="icon-button" disabled={controlAction.busy||refreshState.blocking||threadControl?.state==='PAUSING'||threadControl?.state==='RESUMING'} onClick={togglePause} title={threadControl?.state==='PAUSED'?'继续任务':'暂停任务'}>{threadControl?.state==='PAUSED'?<Play size={15}/>:<Pause size={15}/>}</button>}<button className="icon-button account-button" onClick={()=>setAuthOpen(true)} title={session.authenticated?session.user.username:'登录'}><UserRound size={17}/></button>{thread&&<button className="icon-button focus-trigger" onClick={workspace.toggleFocus} title={workspace.focus?'退出专注':'专注阅读'}>{workspace.focus?<Minimize2 size={16}/>:<Maximize2 size={16}/>}</button>}
 <button className="icon-button" aria-controls="workspace" aria-expanded={inspector} onClick={()=>inspector&&workspace.view==='workspace'?workspace.close():openTab('workspace')} title="Workspace 与 Sandbox"><PanelRight size={18}/></button></div></header>{controlAction.error&&<div className="workspace-stale" role="alert"><span>{controlAction.error}</span></div>}{showWorkspaceWarning&&<div className="workspace-stale" role="alert"><span><b>数据连接不稳定</b><small>{workspaceRefreshError}{refreshState.lastSuccess?` · 上次更新 ${new Date(refreshState.lastSuccess).toLocaleTimeString()}`:''}</small></span><button onClick={retryWorkspace}><RotateCcw size={13}/>重试</button></div>}{showCatalogWarning&&<div className="workspace-stale catalog-stale" role="status"><span><b>模型目录使用缓存</b><small>{catalogRefresh.error}{catalogRefresh.lastSuccess?` · 上次成功 ${new Date(catalogRefresh.lastSuccess).toLocaleTimeString()}`:''}</small></span><button onClick={()=>void refreshCatalogNow()}><RotateCcw size={13}/>重试</button></div>}{showFailureTip&&<div className="turn-failure-tip" role="alert"><CircleAlert size={16}/><span><b>{failureHeading(latest?.error_phase)}</b><small>{failureText(failureMessage,failureAction)}{failureReference?`（排查编号：${failureReference}）`:''}</small></span><button type="button" aria-label="关闭失败提示" onClick={()=>{try{localStorage.setItem(turnFailureTipKey(latest.id),'1')}catch{}setDismissedFailureTurn(latest.id)}}><X size={15}/></button></div>}{!home&&<Transcript referenceThread={session?.reference_catalog&&!opening?thread?.id:null} jobGroupDrafts={jobGroupDrafts} draft={draft} dockedTurn={progressOpen?currentTurn?.id:null} clicked={thread?openedAt:null} hasOlder={hasOlder} loadOlder={loadOlder} loadingOlder={loadingOlder} key={thread?.id||"draft"} items={items} turns={turns} interactions={interactions} projectFiles={projectFiles} jobWaits={visibleWaits} onInteraction={answerInteraction} onArtifact={setPreview}/>}<div className="conversation-controls">{home&&<div className="welcome"><Motion/></div>}<div className="control-stack">{thread&&modelWarning}{needsApproval&&<ApprovalToggle key={thread?.id} {...approvalCounts}/>}<JobGroupConfirmations drafts={jobGroupDrafts} onRefresh={()=>refresh(thread)}/><MediaConfirmations drafts={mediaDrafts} onRefresh={()=>refresh(thread)}/><SiteConfirmations drafts={siteDrafts} onRefresh={()=>refresh(thread)}/>{mediaRefresh.error&&<p className="interaction-error" role="alert">{mediaRefresh.error}</p>}<MediaProgress key={"media-"+thread?.id} jobs={mediaJobs} turnId={latest?.id} onRefresh={mediaRefresh.refresh}/><SiteProgress jobs={siteJobs} onRefresh={()=>refresh(thread)}/>{backgroundJobs.length>0&&<BackgroundJobs jobs={backgroundJobs} onCancel={cancelJob} threadId={thread?.id}/>}</div>{workspace.mobile&&statusChip}<DraftEditor key={draft.key} skills={availableSkills} setSkills={setAvailableSkills} draft={draft} referenceEnabled={Boolean(session?.reference_catalog&&!opening)} referenceTurn={latest?.id} referenceThread={session?.reference_catalog&&!opening?thread?.id:null} attachmentPolicy={session?.attachment_limits} modelControls={modelControls} modelWarning={modelWarning} selectedModel={selectedModel} home={home} activeTurnId={activeTurn?.id} queueNext={shouldQueueNextTurn(activeTurn)} stopping={threadControl?.state==='PAUSING'} disabled={!!opening||refreshState.blocking||archiveMode||sandboxControlled||!catalog.length||threadControl?.state==='PAUSING'||threadControl?.state==='RESUMING'} running={workRunning} harnessLocked={Boolean(thread)} onSend={send} onStop={stop}/></div></main>{inspector&&<WorkspaceDivider key={workspace.mobile?"sheet":"panel"} mobile={workspace.mobile}/>}
 {inspector&&workspace.mobile&&<button type="button" aria-label="关闭工作区遮罩" className="workspace-scrim" onClick={workspace.close}/>}
 <Inspector key={thread?.id||"draft"} open={inspector} onClose={workspace.close} view={opening?'progress':workspace.view} setView={openTab}
  progress={progressOpen&&currentTurn&&!opening?<WorkspaceProgress key={currentTurn.id} turn={currentTurn} items={items} waits={visibleWaits}
    files={projectFiles} preparation={activeTurn} graphButton={graphButton} onFiles={()=>openTab('workspace')}/>:<div className="workspace-empty">
     <ActivityIcon size={22}/><b>{opening?'正在加载对话…':'暂无执行记录'}</b>
     {!opening&&<span>发送消息后，这里会显示执行进度和耗时。</span>}
    </div>}
  thread={thread} turn={latest} projectFiles={projectFiles} jobs={backgroundJobs} mediaJobs={mediaJobs} siteProjects={siteProjects} onCancelJob={cancelJob} onRefresh={()=>refresh(thread)} onMediaRefresh={mediaRefresh.refresh} onPreview={setPreview} onSandboxControl={setSandboxControlled}/>{sidebar&&<button className="scrim mobile-only" onClick={()=>setSidebar(false)}/>}<MediaPreview value={preview} onClose={()=>setPreview(null)}/>{authOpen&&<AccountPanel session={session} onClose={()=>setAuthOpen(false)} onSession={setSession}/>}</div>;
}

createRoot(document.getElementById('root')).render(<React.Suspense fallback={<div className="auth-loading"><img src={brandMark} alt=""/></div>}>{globalThis.__TASK_CLIENT_MODE__?<TaskMode/>:<App/>}</React.Suspense>);
