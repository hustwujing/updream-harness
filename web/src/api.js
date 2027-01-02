import {passwordHint,usernameHint} from './account-fields';
import toolContracts from './tool-contracts.json';

export function apiUrl(path){return new URL(`api/${path}`,document.baseURI).toString();}

const errorLabels={background_runtime_unavailable:'后台执行环境暂时无法连接，请稍后刷新状态。',authentication_required:'请先登录。',invalid_credentials:'账号或密码不正确。',login_rate_limited:'尝试次数过多，请稍后再试。',username_taken:'该用户名已被使用。',active_work_prevents_registration:'当前仍有任务执行，请等待结束后注册。',already_authenticated:'当前已经登录。',registration_not_available:'WJ 入口不开放注册。',account_action_not_available:'WJ 入口不允许修改用户名。',attachment_count_limit:'附件数量超过单次上限，请分批发送。',duplicate_attachment_filename:'不能同时发送两个同名文件，请先重命名其中一个文件。',input_delivery_failed:'追加消息未能确认送达，请查看消息状态后再继续。',interaction_delivery_failed:'回答暂未确认送达，请稍后重试。',interaction_delivery_unknown:'回答可能已经送达，系统不会自动重复发送；请等待任务状态更新或重新进入会话核对。',interaction_response_in_progress:'回答正在处理中，请稍后重试。',interaction_response_conflict:'上一次回答尚未确认，请先重试原回答，不能更改为不同决定。',interaction_expired:'该确认已失效，请按当前任务状态继续。',media_confirmation_expired:'确认已过期，未提交任何生成任务。发送“继续生成刚才的内容，参数不变”，Agent 会创建新的确认单。',media_confirmation_not_ready:'确认单正在准备中，请稍候；系统不会提交生成任务。',media_confirmation_state_changed:'确认状态已变化，未重复提交生成任务。请刷新后查看当前状态。',turn_not_accepting_input:'本轮已进入收尾，请发送到下一轮。',sandbox_cleanup_pending:'上一执行环境正在安全释放。请新建会话立即继续，或稍后在当前会话重试。',sandbox_takeover_active:'请先保存并释放沙箱，再修改项目文件或继续执行。',managed_project_file_read_only:'托管输入和成果不能直接覆盖，请通过版本操作更新。',managed_files_modified:'托管文件已发生变化，请重新选择释放时的处理方式。',managed_file_changed_during_release:'托管文件在保存过程中再次变化，请检查后重试。',active_turn_prevents_sandbox_takeover:'当前任务仍在执行，请使用“停止并接管”。',sandbox_takeover_waiting_for_turn_cleanup:'任务正在清理，请稍后再次接管。',sandbox_takeover_required:'请先接管沙箱。',sandbox_not_running:'沙箱当前未运行，请先恢复环境。',sandbox_checkpoint_retryable:'保存检查点暂时失败，沙箱仍保留；请重试释放。',sandbox_checkpoint_unavailable:'沙箱已不可用，无法创建新的检查点。确认后可使用上一检查点完成释放。',sandbox_release_in_progress:'沙箱正在释放，请继续当前释放流程。',sandbox_port_not_listening:'沙箱端口当前没有监听服务。',sandbox_port_not_previewable:'该端口属于系统保留端口，不能预览。',sandbox_preview_not_ready:'预览服务尚未返回可用页面，请等待服务就绪后重试。',sandbox_preview_not_html:'该端口返回的不是 HTML 页面，不能作为网站预览打开。'};

Object.assign(errorLabels,{sandbox_active_turn_unavailable:'任务仍在执行，但沙箱关联暂不可用，请刷新后重试。',sandbox_starting:'任务正在准备沙箱，预览连接尚未就绪。',sandbox_handle_invalid:'沙箱关联信息异常，请稍后重试。',sandbox_not_found:'当前任务的沙箱已不存在，无法打开预览。',sandbox_provider_unavailable:'沙箱供应商暂不可用，请稍后重试。',sandbox_provider_error:'沙箱供应商请求失败，请稍后重试。',sandbox_endpoint_unavailable:'沙箱连接暂不可用，请稍后重试。',sandbox_lookup_unavailable:'查询沙箱连接失败，请稍后重试。',sandbox_authentication_failed:'沙箱供应商认证失败，请联系管理员。',sandbox_rate_limited:'沙箱供应商请求过多，请稍后重试。',sandbox_profile_unavailable:'沙箱配置不匹配，请刷新后重试。'});
Object.assign(errorLabels,{user_skill_not_found:'这个个人 Skill 已删除或不属于当前账号。',user_skill_state_changed:'这个个人 Skill 已发生变化，请重新发起删除。'});

for(const [code,label] of Object.entries(toolContracts.errors)){
 if(code.startsWith('reference_'))errorLabels[code]=label;
}
Object.assign(errorLabels,{
 media_reference_video_dimensions_invalid:toolContracts.errors.media_reference_video_dimensions_invalid,
 rename_conflict:'文件名冲突，请核对现有文件并换一个名称。',
 transfer_temporarily_unavailable:'文件传输服务暂时不可用，请保留原文件，刷新查看上传状态后再继续。',
 provider_input_invalid:'生成参数未通过校验，请检查素材格式、尺寸和时长。',
 provider_result_unresolved:'生成结果仍在核对，请查看原任务进度，不要重复提交。',
 provider_submission_outcome_unknown:'暂时无法确认服务是否收到请求，请先查看原任务，不要重复提交。',
 draft_digest_conflict:'确认内容已变更，请刷新并核对最新内容后再确认。',
 turn_cancel_unconfirmed:'尚未确认当前执行是否停止，请刷新核对，部分后台任务可能已收到停止请求。',
 task_delivery_unconfirmed:'提交结果暂未确认，请先查看任务记录，避免重复提交。',
 invalid_username:'用户名格式不正确。'+usernameHint,invalid_password:passwordHint,
 invalid_login_password:'请输入密码，最多 256 个字符。',invalid_current_password:'请输入当前密码，最多 256 个字符。',
 current_password_incorrect:'当前密码不正确，请重新输入。',profile_change_required:'请修改用户名或填写新密码。',
 invalid_account_request:'账号信息格式不正确，请检查后提交。',invalid_avatar_format:'头像仅支持 PNG、JPEG、WebP 或 GIF 格式。',
 pending_media_batches_prevent_lifecycle:'还有媒体生成批次未结束。请查看会话中的“需要确认”，确认或取消待处理草稿，也可以等待过期。批次结束后再重试。',
 active_media_jobs_prevent_lifecycle:'媒体正在生成，请等待任务结束后重试。',
 pending_media_uploads_prevent_lifecycle:'参考素材正在上传，请等待上传结束或过期后重试。',
 active_site_jobs_prevent_lifecycle:'网站任务正在执行，请等待任务结束后重试。',
 registration_in_progress:'当前浏览器已有注册请求正在处理，请稍后刷新查看。',
 principal_already_claimed:'当前匿名数据已关联账号，请登录原账号。',
 registration_identity_conflict:'注册信息与已有请求不一致，请使用原来的账号和密码登录。',
 registration_not_found:'找不到这次注册记录，请刷新页面查看账号状态。',
 turn_priority_invalid:'请选择可用的调度优先级。',
});

function fallbackMessage(status,write){
 if(status===401)return '登录状态已失效，请重新登录后继续。';
 if(status===403)return '当前账号没有操作权限，请核对账号或联系管理员。';
 if(status===404)return '找不到所选内容，请刷新列表并确认当前账号。';
 if(status===409)return '内容状态已变化，请刷新后核对最新状态。';
 if(status===413)return '提交内容过大，请减小文件或分批提交。';
 if(status===422||status===400)return '提交内容未通过校验，请检查必填项和文件格式。';
 if(status===429)return '请求过于频繁，请稍后再试。';
 if(write)return '无法确认操作是否生效，请刷新核对原记录，避免重复提交。';
 return '读取失败，请稍后刷新。若问题持续，请联系管理员。';
}

async function responseError(response,write=false){
 const raw=await response.text(),contentType=(response.headers.get('content-type')||'').toLowerCase();
 let detail='';
 try{const parsed=JSON.parse(raw);detail=parsed&&typeof parsed==='object'?parsed.detail||'':''}catch{}
 const validation=Array.isArray(detail)?detail.map(item=>item?.msg||'').find(Boolean):'';
 if(validation.includes('Duplicate attachment filename'))detail='duplicate_attachment_filename';
 const unavailable=[502,503,504].includes(response.status)&&!(typeof detail==='string'&&Object.hasOwn(errorLabels,detail)),code=unavailable?'service_temporarily_unavailable':typeof detail==='string'&&detail?detail:'request_failed';
 const retryHeader=response.headers.get('retry-after')||'';
 const capacity=response.status===429&&code==='request_capacity_exhausted';
 const retrySeconds=capacity&&/^[1-9]\d?$/.test(retryHeader)&&Number(retryHeader)<=60?Number(retryHeader):null;
 const message=capacity?(retrySeconds?'当前请求过多，请在 '+retrySeconds+' 秒后重试。':'当前请求过多，请稍后重试。'):unavailable&&!write?'服务暂时不可用，正在恢复。':
  (Object.hasOwn(errorLabels,code)&&errorLabels[code])||fallbackMessage(response.status,write);
 const error=new Error(message);if(retrySeconds)error.retryAfterSeconds=retrySeconds;error.code=code;error.status=response.status;error.requestId=response.headers.get('x-request-id');error.traceId=response.headers.get('x-trace-id');if(error.requestId)error.message+=`（排查编号：${error.requestId}）`;return error;
}

export async function api(path,options={}){
  let response;
  const write=!['GET','HEAD'].includes((options.method||'GET').toUpperCase());
  const clientHeaders=globalThis.__TASK_CLIENT_MODE__?{'X-Extern-User-Id':globalThis.__TASK_CLIENT_DEFAULT_EXTERN_USER_ID__||'internal-task-demo'}:{};
  try{response=await fetch(apiUrl(path),{...options,headers:{...(options.body instanceof Blob?{}:{'Content-Type':'application/json'}),...clientHeaders,...(options.headers||{})}})}catch(cause){if(cause?.name==='AbortError')throw cause;const error=new Error(write?fallbackMessage(0,true):'服务连接暂时中断，正在重试。');error.code='service_connection_failed';throw error}
  if(response.status===304)return {__not_modified:true,poll_after_ms:Number(response.headers.get('x-task-poll-after-ms')||0)};
  if(!response.ok)throw await responseError(response,write);
  return response.status===204?null:response.json();
}

const wait=milliseconds=>new Promise(resolve=>setTimeout(resolve,milliseconds));
function operationError(code){const error=new Error((Object.hasOwn(errorLabels,code)&&errorLabels[code])||'操作未能完成，请重试。');error.code=code||'operation_refused';return error}
async function waitOperation(path,{acceptCommittedDeletion=false}={}){
 for(let attempt=0;attempt<240;attempt++){
  const value=await api(path);
  if(value.state==='completed'||(acceptCommittedDeletion&&value.deletion_committed===true))return value;
  if(value.state==='refused')throw operationError(value.error_code);
  await wait(500);
 }
 throw operationError('operation_timeout');
}

export const listThreads=(archived=false)=>api(`threads?archived=${archived}`);
export const markThreadRead=(id,turnId)=>api(`threads/${id}/read`,{method:'POST',body:JSON.stringify({turn_id:turnId})});
export const ensureSession=()=>api('session');
export const loginAccount=value=>api('auth/login',{method:'POST',body:JSON.stringify(value)});
export const registerAccount=async value=>{const result=await api('auth/register',{method:'POST',body:JSON.stringify(value)});if(result?.state!=='pending')return result;await waitOperation(`auth/registrations/${result.operation_id}`);return ensureSession()};
export const logoutAccount=()=>api('auth/logout',{method:'POST'});
export const changeAccountUsername=value=>api('auth/change-username',{method:'POST',body:JSON.stringify(value)});
export const changeAccountPassword=value=>api('auth/change-password',{method:'POST',body:JSON.stringify(value)});
export const updateAccountProfile=value=>api('auth/profile',{method:'POST',body:JSON.stringify(value)});
export const getAccountTurnPriority=()=>api('auth/turn-priority');
export const updateAccountTurnPriority=priority=>api('auth/turn-priority',{
 method:'PUT',body:JSON.stringify({priority}),
});
export const uploadAccountAvatar=file=>api('auth/avatar',{method:'POST',body:file,headers:{'Content-Type':file.type||'application/octet-stream'}});
export const deleteAccountAvatar=()=>api('auth/avatar',{method:'DELETE'});
export const listUserSkills=(includeDeleted=false)=>api(`user-skills?include_deleted=${includeDeleted}`);
export const createUserSkill=value=>api('user-skills',{method:'POST',body:JSON.stringify(value)});
export const updateUserSkill=(id,value)=>api(`user-skills/${id}`,{method:'PATCH',body:JSON.stringify(value)});
export const editUserSkill=id=>api(`user-skills/${id}/draft`,{method:'POST'});
export const listUserSkillFiles=id=>api(`user-skills/${id}/draft/files`);
export async function readUserSkillFile(id,path){const response=await fetch(apiUrl(`user-skills/${id}/draft/files/${path.split('/').map(encodeURIComponent).join('/')}`));if(!response.ok)throw await responseError(response);return {text:await response.text(),mime:response.headers.get('content-type')||'text/plain'};}
export const putUserSkillFile=(id,path,file)=>api(`user-skills/${id}/draft/files/${path.split('/').map(encodeURIComponent).join('/')}?mime=${encodeURIComponent(file.type||'application/octet-stream')}`,{method:'PUT',body:file,headers:{'Content-Type':file.type||'application/octet-stream'}});
export const deleteUserSkillFile=(id,path)=>api(`user-skills/${id}/draft/files/${path.split('/').map(encodeURIComponent).join('/')}`,{method:'DELETE'});
export const importUserSkillArchive=(id,file)=>api(`user-skills/${id}/draft/import?filename=${encodeURIComponent(file.name)}`,{method:'POST',body:file,headers:{'Content-Type':file.type||'application/zip'}});
export const importUserSkillUrl=(id,url)=>api(`user-skills/${id}/draft/import-url`,{method:'POST',body:JSON.stringify({url})});
export const getUserSkillOperation=id=>api(`user-skill-operations/${id}`);
export const publishUserSkill=id=>api(`user-skills/${id}/publish`,{method:'POST'});
export const listUserSkillVersions=id=>api(`user-skills/${id}/versions`);
export const activateUserSkillVersion=(id,version)=>api(`user-skills/${id}/versions/${version}/activate`,{method:'POST'});
export const deleteUserSkill=id=>api(`user-skills/${id}`,{method:'DELETE'});
export const disableUserSkill=id=>api(`user-skills/${id}/disable`,{method:'POST'});
export const enableUserSkill=id=>api(`user-skills/${id}/enable`,{method:'POST'});
export const restoreUserSkill=id=>api(`user-skills/${id}/restore`,{method:'POST'});
export const installUserSkillArtifact=id=>api(`artifacts/${id}/install-user-skill`,{method:'POST'});
export const getHarnessCatalog=(force=false)=>api('catalog/harnesses'+(force?'?refresh='+Date.now():'?view=picker'),{cache:'no-store'});
export const getMediaCatalog=(kind='')=>api(`catalog/media${kind?`?kind=${encodeURIComponent(kind)}`:''}`);
export const listJobGroupDrafts=(threadId,signal)=>api(`threads/${threadId}/job-group-drafts`,{signal});
export const editJobGroupDraft=(draftId,value)=>api(`job-group-drafts/${draftId}`,{method:'PATCH',body:JSON.stringify(value)});
export const confirmJobGroupDraft=(draftId,version)=>api(`job-group-drafts/${draftId}/confirm`,{method:'POST',headers:{'X-Draft-Version':version}});
export const rejectJobGroupDraft=draftId=>api(`job-group-drafts/${draftId}/reject`,{method:'POST'});
export const listMediaJobs=(threadId,signal)=>api(`threads/${threadId}/media/jobs`,{signal});
export const listMediaDrafts=(threadId,signal)=>api(`threads/${threadId}/media/drafts`,{signal});
export const getMediaJob=jobId=>api(`media/jobs/${jobId}`);
export const cancelMediaJob=jobId=>api(`media/jobs/${jobId}/cancel`,{method:'POST'});
export const refreshMediaJob=jobId=>api(`media/jobs/${jobId}/refresh`,{method:'POST'});
export const createMediaDraft=(threadId,value)=>api(`threads/${threadId}/media/drafts`,{method:'POST',body:JSON.stringify(value)});
export const updateMediaDraft=(draftId,value)=>api(`media/drafts/${draftId}`,{method:'PATCH',body:JSON.stringify(value)});
export const confirmMediaDraft=(draftId,version)=>api(`media/drafts/${draftId}/confirm`,{method:'POST',headers:{'X-Draft-Version':version}});
export const cancelMediaDraft=draftId=>api(`media/drafts/${draftId}/cancel`,{method:'POST'});
export const confirmMediaBatch=(turnId,version)=>api(`turns/${turnId}/media/drafts/confirm`,{method:'POST',headers:{'X-Draft-Version':version}});
export const cancelMediaBatch=turnId=>api(`turns/${turnId}/media/drafts/cancel`,{method:'POST'});
export const listSiteDrafts=(threadId,signal)=>api(`threads/${threadId}/sites/drafts`,{signal});
export const confirmSiteDraft=draftId=>api(`sites/drafts/${draftId}/confirm`,{method:'POST'});
export const cancelSiteDraft=draftId=>api(`sites/drafts/${draftId}/cancel`,{method:'POST'});
export const listSiteJobs=(threadId,signal)=>api(`threads/${threadId}/sites/jobs`,{signal});
export const retrySiteJob=jobId=>api(`sites/jobs/${jobId}/retry`,{method:'POST'});
export const listSiteProjects=(threadId,signal)=>api(`threads/${threadId}/sites`,{signal});
export const activateSiteVersion=(projectId,versionId)=>api(`sites/${projectId}/versions/${versionId}/activate`,{method:'POST'});
export const unpublishSite=projectId=>api(`sites/${projectId}/unpublish`,{method:'POST'});
export const createThread=value=>api('threads',{method:'POST',body:JSON.stringify(value)});
export const setThreadArchived=async(id,archived)=>{const result=await api(`threads/${id}/${archived?'archive':'unarchive'}`,{method:'POST'});if(result?.state!=='pending')return result;await waitOperation(`lifecycle/${result.operation_id}`);return api(`threads/${id}`)};
export async function deleteThread(id){
 const result=await api(`threads/${id}`,{method:'DELETE'});
 if(result?.state==='pending'&&result.deletion_committed!==true){
  await waitOperation(`lifecycle/${result.operation_id}`,{acceptCommittedDeletion:true});
 }
 return null;
}
export const listTurns=(id,signal)=>api(`threads/${id}/turns`,{signal});
export async function listItems(id,after=0){const items=[];let cursor=after;while(true){const page=await api(`threads/${id}/items?after=${cursor}&limit=500`);items.push(...page);if(page.length<500)return items;const next=page.at(-1).sequence;if(next<=cursor)throw new Error('会话记录分页未能继续');cursor=next;}}
export const listProjectFiles=(id,signal)=>api(`threads/${id}/project-files`,{signal});
export const listInteractions=(id,signal)=>api(`threads/${id}/interactions`,{signal});
export const getExecutionGraph=(id,cursor='',history=false,before='',signal)=>api(`threads/${id}/execution-graph?cursor=${encodeURIComponent(cursor)}&include_history=${history}&history_before=${encodeURIComponent(before)}`,{signal});
export const listJobWaits=(id,signal)=>api(`threads/${id}/job-waits`,{signal});
export const listJobActivities=(id,after=0,view='display',signal)=>api(`jobs/${id}/activities?after=${after}&limit=500&view=${encodeURIComponent(view)}`,{signal});
export const respondInteraction=(id,value)=>api(`interactions/${id}/respond`,{method:'POST',body:JSON.stringify(value)});
export const projectFileHistory=(id,path)=>api(`threads/${id}/project-files/history?path=${encodeURIComponent(path)}`);
export const restoreProjectFile=id=>api(`project-files/${id}/restore`,{method:'POST'});
export const compareProjectFiles=(leftId,rightId)=>api(`project-file-versions/compare?left_id=${encodeURIComponent(leftId)}&right_id=${encodeURIComponent(rightId)}`);
export const listTurnProjectFiles=turnId=>api(`turns/${turnId}/project-files`);
export const renameProjectFile=(id,path)=>api(`project-files/${id}/rename`,{method:'POST',body:JSON.stringify({path})});
export const deleteProjectFile=id=>api(`project-files/${id}`,{method:'DELETE'});
export const uploadProjectFile=(threadId,file,onProgress=()=>{})=>transferFile(file,onProgress,threadId,()=>api(`threads/${threadId}/project-files?path=${encodeURIComponent(`assets/${file.name}`)}&mime=${encodeURIComponent(file.type||'application/octet-stream')}`,{method:'POST',body:file,headers:{'Content-Type':file.type||'application/octet-stream'}}));
export const listBackgroundJobs=(turnId,signal)=>api(`turns/${turnId}/background-jobs`,{signal});
export const cancelBackgroundJob=(turnId,jobId)=>api(`turns/${turnId}/background-jobs/${jobId}/cancel`,{method:'POST'});
export const stopBackgroundService=(turnId,jobId)=>api(`turns/${turnId}/background-jobs/${jobId}/stop`,{method:'POST'});
export const getTurn=id=>api(`turns/${id}`);
export const createTurn=(id,value)=>api(`threads/${id}/turns`,{method:'POST',body:JSON.stringify(value)});
export const appendTurnInput=(id,value)=>api(`turns/${id}/inputs`,{method:'POST',body:JSON.stringify(value)});
export const interruptTurn=id=>api(`turns/${id}/cancel`,{method:'POST'});
export const getThreadPause=(id,signal)=>api(`threads/${id}/pause`,{signal});
export const pauseThread=id=>api(`threads/${id}/pause`,{method:'POST'});
export const resumeThread=id=>api(`threads/${id}/resume`,{method:'POST'});
export const stopAllThread=id=>api(`threads/${id}/stop-all`,{method:'POST'});
export const getSandbox=id=>api(`threads/${id}/sandbox`);
export const restoreSandbox=id=>api(`threads/${id}/sandbox/restore`,{method:'POST'});
export const listSandboxFiles=(id,path='project',depth=2)=>api(`threads/${id}/sandbox/files?path=${encodeURIComponent(path)}&depth=${depth}`);
export const readSandboxFile=async(id,path)=>{let response;try{response=await fetch(apiUrl(`threads/${id}/sandbox/file?path=${encodeURIComponent(path)}`))}catch{const error=new Error('读取文件时连接中断，请稍后刷新。');error.code='service_connection_failed';throw error}if(!response.ok)throw await responseError(response);return {text:await response.text(),mime:response.headers.get('content-type')||'text/plain'}};
export const writeSandboxFile=(id,path,text,mime='text/plain')=>api(`threads/${id}/sandbox/file?path=${encodeURIComponent(path)}`,{method:'PUT',body:new Blob([text],{type:mime}),headers:{'Content-Type':mime}});
export const listSandboxProcesses=id=>api(`threads/${id}/sandbox/processes`);
export const stopSandboxProcess=(id,pid)=>api(`threads/${id}/sandbox/processes/${pid}/stop`,{method:'POST'});
export const listSandboxPorts=id=>api(`threads/${id}/sandbox/ports`);
export const listSandboxAudit=id=>api(`threads/${id}/sandbox/audit`);
export const getSandboxManagedChanges=id=>api(`threads/${id}/sandbox/managed-changes`);
export const takeoverSandbox=(id,interrupt=false)=>api(`threads/${id}/sandbox/takeover?interrupt=${interrupt}`,{method:'POST'});
export const releaseSandbox=(id,managedAction='',allowCheckpointLoss=false)=>api(`threads/${id}/sandbox/release`,{method:'POST',body:JSON.stringify({managed_action:managedAction,allow_checkpoint_loss:allowCheckpointLoss})});
export const createTerminalTicket=id=>api(`threads/${id}/sandbox/terminal-ticket`,{method:'POST'});
export const createPortGrant=(id,port,requireHtml=false)=>api(`threads/${id}/sandbox/ports/${port}/grant?require_html=${requireHtml}`,{method:'POST'});
export const revokePortGrant=id=>api(`sandbox-preview/${id}`,{method:'DELETE'});
export function terminalSocketUrl(id,ticket,since=0){const url=new URL(apiUrl(`threads/${id}/sandbox/terminal`));url.protocol=url.protocol==='https:'?'wss:':'ws:';url.searchParams.set('ticket',ticket);url.searchParams.set('since',String(since));return url.toString()}
function transferFile(file,onProgress,threadId,fallback){
 if(!file.size || typeof file.arrayBuffer!=='function')return fallback();
 return import('./transfer').then(({transfer})=>transfer(file,onProgress,threadId,api,fallback,apiUrl));
}
export function upload(file,onProgress=()=>{}){
 return transferFile(file,onProgress,'',()=>uploadBody(file,onProgress));
}
function uploadBody(file,onProgress){
 return new Promise((resolve,reject)=>{
  const xhr=new XMLHttpRequest(),total=Number(file.size)||0;
  xhr.open('POST',apiUrl(`uploads?name=${encodeURIComponent(file.name)}&mime=${encodeURIComponent(file.type||'application/octet-stream')}`));
  xhr.setRequestHeader('Content-Type',file.type||'application/octet-stream');
  if(globalThis.__TASK_CLIENT_MODE__)xhr.setRequestHeader('X-Extern-User-Id',
   globalThis.__TASK_CLIENT_DEFAULT_EXTERN_USER_ID__||'internal-task-demo');
  xhr.upload.onprogress=event=>{const size=event.lengthComputable?event.total:total,loaded=Math.min(event.loaded,size||event.loaded);onProgress({loaded,total:size,percent:size?Math.min(100,Math.round(loaded/size*100)):0})};
  xhr.onerror=()=>{const error=new Error('上传连接中断，请先确认文件是否已上传。');error.code='service_connection_failed';reject(error)};
  xhr.onabort=()=>reject(new DOMException('aborted','AbortError'));
  xhr.onload=async()=>{
   if(xhr.status<200||xhr.status>=300){
    const headers={'content-type':xhr.getResponseHeader('content-type')||'',
     'x-request-id':xhr.getResponseHeader('x-request-id')||''};
    reject(await responseError(new Response(xhr.responseText,{status:xhr.status,headers}),true));return;
   }
   try{onProgress({loaded:total,total,percent:100});resolve(JSON.parse(xhr.responseText))}
   catch{reject(new Error('上传响应无法解析，请重试。'))}
  };
  xhr.send(file);
 });
}


export const HISTORY_PAGE=120;
export const workspaceSection=(id,section,signal)=>api(`threads/${id}/workspace/${section}`,{signal,cache:'no-store'});

// Turn metadata follows the visible transcript window. Finished prefixes can
// be reused only when they share a known boundary with the fresh page.
export async function coverItemTurns(id,turns,before,items,signal){
 const missing=new Set(items.map(item=>item.turn_id).filter(Boolean));
 for(const row of turns)missing.delete(row.id);
 const cursors=new Set();
 while(before&&missing.size){
  if(cursors.has(before))throw new Error('轮次分页未能继续');
  cursors.add(before);
  const result=await api(`threads/${id}/turns?window=120&before_turn=${encodeURIComponent(before)}`,
   {signal,cache:'no-store'});
  if(Array.isArray(result))return {turns:result,before:null};
  if(!Array.isArray(result?.turns)||result.turns.some(r=>!r.id||r.thread_id!==id))
   throw new Error('轮次分页响应无效');
  const rows=result.turns;
  const ids=new Set(rows.map(r=>r.id));
  for(const item of ids)missing.delete(item);
  turns=[...rows,...turns.filter(t=>!ids.has(t.id))];
  before=result.next_before;
 }
 return {turns,before};
}

export async function threadOverview(id,count,signal,previous,progressOnly=false){
 const incremental=progressOnly&&count>HISTORY_PAGE&&previous?.id===id&&previous.items?.length>HISTORY_PAGE;
 const limit=incremental?HISTORY_PAGE+1:Math.min(240,count+1);
 const base=previous?.id===id?previous.pages[0]:null;
 const headers={};
 if(base?.revisions.length)headers['X-Transcript-Base']=base.revisions.join(',');
 const result=await api(`threads/${id}/turns?overview=true&limit=${limit}&window=32`,{signal,headers,cache:'no-store'});
 // During rolling upgrades an older replica can still return the legacy Turn array.
 const legacy=Array.isArray(result);
 let turns=legacy?result:result?.turns;
 let before=result?.next_before;
 if(!Array.isArray(turns))throw new Error('会话响应无效');
 if(before&&previous?.id===id&&previous.turns?.length){
  const overlap=previous.turns.findIndex(t=>t.id===before);
  const prefix=previous.turns.slice(0,overlap);
  if(overlap>0&&prefix.every(t=>['COMPLETED','FAILED','CANCELLED'].includes(t.state))){
   turns=[...prefix,...turns];
   before=previous.beforeTurn;
  }
 }
 const read=async()=>{
  const page=legacy?null:result.page;
  if(incremental&&page&&result.resume&&result.resume.turn_id===previous.active&&
     turns.length===previous.turns?.length&&turns.every((turn,i)=>
       turn.id===previous.turns[i].id&&turn.state===previous.turns[i].state)){
   const tail=await recentItems(id,HISTORY_PAGE,signal,previous,page);
   const first=tail.items[0];
   const join=previous.items.findIndex(row=>row.sequence===first?.sequence&&row.id===first?.id);
   // Only reuse a contiguous prefix of finished Turns. A running Turn may
   // still change earlier tool rows, even when the latest event is text.
   if(join>0&&tail.hasOlder){
    const finished=new Set(turns.filter(turn=>['COMPLETED','FAILED','CANCELLED'].includes(turn.state)).map(turn=>turn.id));
    const prefix=previous.items.slice(0,join);
    const boundary=tail.base.pages[0].rows[0];
    if(prefix.at(-1).id===boundary.id&&prefix.every(row=>finished.has(row.turn_id))){
     const items=[...prefix.slice(0,-1),boundary,...tail.items];
     return {...tail,items:items.slice(-count),hasOlder:previous.hasOlder||items.length>count};
    }
   }
  }
  return recentItems(id,count,signal,previous,page,null,limit);
 };
 const [messages]=await Promise.allSettled([read()]);
 if(messages.status==='fulfilled'){
  const {base,items,hasOlder}=messages.value;
  const covered=await coverItemTurns(id,turns,before,items,signal);
  turns=covered.turns;
  base.beforeTurn=covered.before;
  base.active=result.resume?.turn_id;
  base.turns=turns;
  base.items=items;
  base.hasOlder=hasOlder;
 }
 return {turns,messages,batched:!legacy,resume:legacy?null:result.resume};
}

export async function recentItems(id,count=HISTORY_PAGE,signal,previous=null,firstPage=null,before=null,firstLimit=240){
 const rows=[],pages=[];
 while(rows.length<=count){
  const limit=Math.min(pages.length?240:firstLimit,count+1-rows.length);
  const path=`threads/${id}/items?after=0&limit=${limit}&latest=true&compact=true${before==null?'':'&before='+before}`;
  const base=previous?.id===id?previous.pages[pages.length]:null;
  const headers={'X-Transcript-Delta':'1'};
  if(base?.revisions.length)headers['X-Transcript-Base']=base.revisions.join(',');
  const response=(!pages.length&&firstPage)||await api(path,{signal,headers,cache:'no-store'});
  let page=response,revisions=[];
  if(!Array.isArray(response)){
   revisions=response?.revisions;
   if(!Array.isArray(response?.rows)||!Array.isArray(revisions)||response.rows.length!==revisions.length||
      revisions.length>limit||!revisions.every(v=>typeof v==='string'&&/^[a-zA-Z0-9_-]{22}$/.test(v))){
    throw new Error('消息列表响应无效');
   }
   page=response.rows.map((value,index)=>{
    if(!Number.isInteger(value))return value;
    if(!base||base.revisions[value]!==revisions[index])throw new Error('会话缓存已过期');
    return base.rows[value];
   });
  }
  if((before!=null||!Array.isArray(response))&&page.some((row,index)=>
     row?.thread_id!==id||!Number.isInteger(row.sequence)||(before!=null&&row.sequence>=before)||
     (index>0&&row.sequence<=page[index-1].sequence)))throw new Error('会话记录顺序无效');
  pages.push({rows:page,revisions});
  const cursor=page[0]?.sequence;
  if(before!=null&&page.length&&!(cursor<before))throw new Error('会话记录分页未能继续');
  rows.unshift(...page);
  if(page.length<limit)break;
  before=cursor;
 }
 return {items:rows.slice(-count),hasOlder:rows.length>count,base:{id,pages}};
}

export async function toolItem(item,signal){
 const [row]=await api(`threads/${item.thread_id}/items?after=${item.sequence-1}&limit=1`,{signal});
 if(row?.id!==item.id||row.thread_id!==item.thread_id||row.sequence!==item.sequence)throw new Error('工具记录已变化，请刷新。');
 return row;
}
