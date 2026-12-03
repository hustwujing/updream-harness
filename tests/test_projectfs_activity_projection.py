from sandbox_harness.common.events.activity_projection import (
    merge_projection_payload,projection_instruction)
from sandbox_runtime.projectfs import ProjectFileEntry
from sandbox_runtime.projectfs_manager import projectfs_activity_events


def test_projectfs_sse_progress_projects_one_durable_step():
    entry=ProjectFileEntry('artifacts/video.mp4','sha256:'+'a'*64,'a'*64,16*1024*1024,
        'video/mp4','file-1',1)
    events=[]
    for state,current,chunks in (
            ('started',0,0),('progress',8*1024*1024,1),('finished',16*1024*1024,2)):
        events.extend(projectfs_activity_events(
            entry,state,current,entry.size,chunks,2))
    instructions=[projection_instruction(row['kind'],row['payload'],'',index+1)
        for index,row in enumerate(events)]
    assert {row.key for row in instructions}=={'step:project-file-fetch:file-1'}
    payload={}
    for row in instructions:payload=merge_projection_payload(payload,row)
    assert instructions[-1].status=='completed'
    assert payload['name']=='按需加载项目文件'
    assert payload['detail']['bytes_current']==entry.size
    assert payload['detail']['chunks_current']==payload['detail']['chunks_total']==2
    assert payload['detail']['cache_hit'] is False
