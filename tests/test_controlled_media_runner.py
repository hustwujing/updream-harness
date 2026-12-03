import asyncio
import json
from pathlib import Path
import sys
import threading

import psutil

import pytest

from sandbox_harness.services.controlled_worker.controlled_media_runner import (CONDA_ENV_PREFIXES, RUNTIME_MOUNT, ControlledOperationError, THREAD_ENVIRONMENT, _base_args, _gpu_identity, _require_audio_stream, _thread_environment_args, _run, probe_controlled_gpu, _transcribe)


async def test_cancelling_controlled_process_stops_detached_child_before_return(tmp_path):
    pidfile=tmp_path/'processes.json'
    code=("import json,os,subprocess,sys,time; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],"
        "start_new_session=True); "
        "open(sys.argv[1],'w').write(json.dumps({'parent':os.getpid(),'child':child.pid})); "
        "time.sleep(30)")
    cancelled=threading.Event()
    task=asyncio.create_task(asyncio.to_thread(_run,
        [sys.executable,'-c',code,str(pidfile)],tmp_path,30,cancelled))
    try:
        for _ in range(100):
            if pidfile.exists():break
            await asyncio.sleep(.02)
        else:raise AssertionError('controlled_child_did_not_start')
        identities=json.loads(pidfile.read_text())
        cancelled.set()
        with pytest.raises(RuntimeError,match='controlled_execution_cancelled'):
            await asyncio.wait_for(task,5)
        assert not psutil.pid_exists(identities['parent'])
        try:child_status=psutil.Process(identities['child']).status()
        except psutil.NoSuchProcess:child_status=None
        assert child_status in {None,psutil.STATUS_ZOMBIE}
    finally:
        cancelled.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


def test_controlled_bwrap_exposes_read_only_gpu_system_topology(tmp_path):
    runtime=tmp_path/'platform'/'.data'/'provider-runtime'
    work=tmp_path/'work'
    args=_base_args(work,runtime)

    assert args[args.index('/sys')-1]=='--ro-bind'
    assert args[args.index('/sys')+1]=='/sys'
    assert '--unshare-net' in args
    position=next(index for index in range(len(args)-2)
        if args[index:index+3]==['--ro-bind',str(runtime),str(RUNTIME_MOUNT)])
    assert position>args.index('/sys')
    for name,prefix in CONDA_ENV_PREFIXES.items():
        source=str(runtime/'envs'/name);target=str(prefix)
        position=next(index for index in range(len(args)-2)
            if args[index:index+3]==['--ro-bind',source,target])
        assert position>args.index('--dir')


def test_reserved_gpu_index_resolves_to_host_uuid(monkeypatch):
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner.subprocess.check_output',
        lambda *args,**kwargs:'0, GPU-aaaa-bbbb\n7, GPU-cccc-dddd\n')

    assert _gpu_identity('7')==('7','GPU-cccc-dddd')
    assert _gpu_identity('GPU-cccc-dddd')==('7','GPU-cccc-dddd')
    with pytest.raises(RuntimeError,match='segment_gpu_id_invalid'):_gpu_identity('../7')
    with pytest.raises(RuntimeError,match='segment_gpu_uuid_missing'):_gpu_identity('2')


def test_controlled_scientific_runtimes_have_bounded_thread_pools():
    args=_thread_environment_args()
    configured={args[index+1]:args[index+2] for index,value in enumerate(args) if value=='--setenv'}
    assert configured==THREAD_ENVIRONMENT
    assert all(int(value)<=4 for value in configured.values())


def test_controlled_gpu_probe_uses_exact_sam3_python_and_returns_health(tmp_path,monkeypatch):
    runtime=tmp_path/'runtime';(runtime/'envs/sam3/bin').mkdir(parents=True)
    observed=[]
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner.pwd.getpwnam',
        lambda name:type('Account',(),{'pw_uid':10001,'pw_gid':10001})())
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner.os.chown',lambda *args:None)
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner._gpu_isolation_args',
        lambda work,runtime,index:['bwrap',index])
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner._run',
        lambda args,work,timeout:observed.append((args,work,timeout)))
    assert probe_controlled_gpu('3',runtime,tmp_path/'probes')
    assert observed[0][0][:2]==['bwrap','3']
    assert str(RUNTIME_MOUNT/'envs/sam3/bin/python') in observed[0][0]
    assert observed[0][2]==90


def test_transcribe_rejects_media_without_audio_before_model_execution(tmp_path,monkeypatch):
    source=tmp_path/'silent.mp4';source.write_bytes(b'video')
    result=type('Result',(),{'returncode':0,'stdout':'{"streams": []}','stderr':''})()
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner.subprocess.run',
        lambda *args,**kwargs:result)

    with pytest.raises(ControlledOperationError) as raised:_require_audio_stream(source)

    assert raised.value.error_code=='audio_stream_missing'
    assert raised.value.failed_phase=='input_validation'
    assert not raised.value.infrastructure
    assert not raised.value.retryable


def test_transcribe_uses_runtime_mount_model_path_inside_bwrap(tmp_path,monkeypatch):
    runtime=tmp_path/'runtime';work=tmp_path/'work';work.mkdir()
    source=work/'speech.wav';source.write_bytes(b'audio')
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner._require_audio_stream',lambda path:None)
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner._base_args',
        lambda work,runtime:['bwrap'])
    def run(args,work,timeout):
        request=json.loads((work/'request.json').read_text())
        assert request['model']=='/runtime/models/media-foundation/faster-whisper-small'
        (work/'transcript.json').write_text(json.dumps({'language':'zh','segments':[{'text':'ok'}]}))
        (work/'transcript.txt').write_text('ok\n');(work/'transcript.srt').write_text('1\nok\n')
    monkeypatch.setattr('sandbox_harness.services.controlled_worker.controlled_media_runner._run',run)
    result=_transcribe(work,source,{'language':'zh','beam_size':3},runtime)
    assert {row['role'] for row in result['outputs']}=={
        'transcript_json','transcript_text','transcript_srt'}
