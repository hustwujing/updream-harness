import json
from pathlib import Path

import httpx
import pytest

from sandbox_runtime import instructions as prompts, job_cli, media_cli
from sandbox_runtime.catalog_output import SUMMARY_BYTES, encode, status_summary
from sandbox_runtime.tool_guides import GUIDES
from sandbox_runtime.tool_io import ToolFailure
from run_real_prompt_budget import check

ROOT=Path(__file__).resolve().parents[1]


def test_signed_prefix_and_roles(monkeypatch,tmp_path):
    monkeypatch.setenv('SANDBOX_RUNTIME_BUNDLE_ROOT',str(tmp_path))
    policy=tmp_path/'instructions.txt'
    policy.write_text(prompts.RUNTIME_INSTRUCTIONS)
    seen=[]
    for child,reviewer,task,limit in [(0,0,0,14000),(0,0,1,15800),(1,0,0,8500),(1,1,0,8500)]:
        for key,value in [('CHILD_MODE',child),('REVIEWER_MODE',reviewer),('TASK_MODE',task)]:
            monkeypatch.setenv('HARNESS_'+key,str(value))
        base=prompts.runtime_instructions()
        assert base.startswith(prompts.RUNTIME_SECURITY_INSTRUCTIONS)
        assert len(base.encode())<=limit
        assert ('review-verdict.json' in base)==bool(reviewer)
        assert ('sandbox-task complete' in base)==bool(task)
        assert ('sandbox-job delegate --request JSON' in base)==(not child)
        for key in ('TURN_ID','THREAD_ID','JOB_ID','SANDBOX_ID'):
            monkeypatch.setenv('HARNESS_'+key,'dynamic-id')
        assert base==prompts.runtime_instructions()
        seen.append(base)
    assert len(set(seen))==4
    assert seen[1].startswith(seen[0])
    # A frozen earlier bundle remains authoritative across a code rollout.
    policy.write_text(prompts.RUNTIME_INSTRUCTIONS+'\nlegacy instructions')
    assert 'legacy instructions' in prompts.runtime_instructions()
    assert prompts.input_guidance('codex')==prompts.RUNTIME_GUIDANCE


def test_skill_entry_and_guide_budgets():
    paths=list((ROOT/'runtime/skills').glob('*/SKILL.md'))
    assert sum(p.stat().st_size for p in paths)<=340000
    for path in paths:
        assert path.stat().st_size<=37000,path.parent.name
    assert max(len(v.encode()) for v in GUIDES.values())<=6000
    assert all('Platform security rules:' not in v for v in GUIDES.values())


@pytest.mark.parametrize('module,topic',[(job_cli,k) for k in GUIDES]+[(media_cli,'audio'),(media_cli,'media')])
def test_local_guides_without_capabilities(module,topic,monkeypatch,capsys):
    monkeypatch.delenv('HARNESS_GATEWAY_URL',raising=False)
    monkeypatch.setattr(httpx,'get',lambda *a,**kw:pytest.fail('unexpected request'))
    assert module.main(['guide',topic])==0
    assert capsys.readouterr().out.strip()==GUIDES[topic].strip()


def test_summary_projection_never_exposes_payloads_and_keeps_errors():
    jobs=[{'id':str(i),'state':'FAILED','result':{'error_code':'bad_input','retryable':False,
           'retry_class':'none','error_guidance':'检查输入'*8,'side_effect_state':'unknown',
           'error_detail':'secret','child_summary':'secret'},'request':'secret'} for i in range(110)]
    raw={'group':{'id':'group','state':'FAILED'},'jobs':jobs}
    page,status=0,[]
    while page is not None:
        value=status_summary(raw,'group',page)
        assert len(encode(value).encode())<=SUMMARY_BYTES and 'secret' not in encode(value)
        assert value['jobs'][0]['retryable'] is False and value['jobs'][0]['error_guidance']
        status.extend(v['id'] for v in value['jobs'])
        page=value['next_offset']
    assert status==[str(i) for i in range(110)]
    with pytest.raises(ToolFailure):
        status_summary(raw,'group',120)
    with pytest.raises(ToolFailure):
        status_summary({'id':'bogus'},'job')


def test_prompt_gate_blocks_bloat_and_extra_calls():
    base={k:dict(first_input=21000,total_input=42500,requests=2,tool_calls=int(k=='lookup'))
          for k in ('plain','lookup')}
    after={key:dict(value,first_input=16000,total_input=32000) for key,value in base.items()}
    check(after,base)
    for field,value in [('first_input',19000),('total_input',44000),('requests',3),('tool_calls',2)]:
        with pytest.raises(ValueError):
            check(dict(after,lookup=dict(after['lookup'],**{field:value})),base)


def test_role_isolation_including_first_and_resumed_deepseek(monkeypatch):
    for key in ('SANDBOX_RUNTIME_BUNDLE_ROOT','HARNESS_COMMAND_JSON'):
        monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv('HARNESS_CHILD_MODE','1')
    monkeypatch.setenv('HARNESS_REVIEWER_MODE','1')
    monkeypatch.setenv('HARNESS_TASK_MODE','1')
    for content in (prompts.runtime_instructions(),prompts.deepseek_followup_instructions()):
        assert content.startswith(prompts.RUNTIME_SECURITY_INSTRUCTIONS)
        assert content.count(prompts.RUNTIME_SECURITY_INSTRUCTIONS)==1
        assert 'review-verdict.json' in content and len(content.encode())<3600
        for forbidden in ('sandbox-file deliver','sandbox-preview','sandbox-task complete',
                          'sandbox-job delegate','sandbox-interact','sandbox-site'):
            assert forbidden not in content
    for harness in ('codex','claude','deepseek'):
        assert prompts.input_guidance(harness)=='Frozen review request:\n'
    monkeypatch.setenv('HARNESS_REVIEWER_MODE','0')
    assert 'Child execution' in prompts.deepseek_followup_instructions()
    monkeypatch.setenv('HARNESS_CHILD_MODE','0')
    assert 'sandbox-task complete' in prompts.deepseek_followup_instructions()
    monkeypatch.setenv('HARNESS_TASK_MODE','0')
    followup=prompts.deepseek_followup_instructions()
    assert followup.startswith(prompts.RUNTIME_SECURITY_INSTRUCTIONS)
    assert len(followup.encode())<=3200
    assert len(prompts.input_guidance('deepseek').encode())<1000


def test_skill_and_delegation_guides_match_primary():
    for text in [prompts.RUNTIME_INSTRUCTIONS,GUIDES['jobs']]:
        assert 'before any Bash' not in text
        assert 'read-only' in text
    for text in [prompts.RUNTIME_INSTRUCTIONS,GUIDES['skills']]:
        assert 'catalog --section skills --summary' in text
        assert 'sandbox-skill list' in text
    assert 'only for frozen private' in prompts.RUNTIME_INSTRUCTIONS


@pytest.mark.parametrize('status,detail,writing,unknown,retryable',[
    (503,{},False,False,True),
    (503,{'retryable':False},False,False,False),
    (503,{'code':'tool_access_denied','retryable':True},False,False,False),
    (429,{},True,True,False),
    (409,{'code':'tool_state_conflict','side_effect_state':'unknown'},True,True,False),
    (422,{'code':'request_invalid'},True,False,False),
    (409,{'code':'media_draft_delivery_pending'},True,True,False),
])
def test_receipt_can_only_narrow_recovery(status,detail,writing,unknown,retryable,monkeypatch):
    from sandbox_runtime import tool_io
    token=tool_io._write.set(writing)
    try:
        with pytest.raises(ToolFailure) as caught:
            tool_io.reject(status,{},json.dumps({'detail':dict(detail,action='untrusted')}))
        receipt=caught.value.receipt
        assert receipt['retryable'] is retryable
        assert (receipt['side_effect_state']=='unknown')==unknown
        assert 'untrusted' not in receipt['action']
        if unknown:
            assert 'Do not resubmit automatically' in receipt['action']
    finally:
        tool_io._write.reset(token)


def test_all_cli_errors_have_local_recovery_guidance():
    from sandbox_runtime.tool_io import _GUIDANCE
    from sandbox_harness.common.contracts.tool_registry import ERRORS
    assert set(_GUIDANCE)==set(ERRORS)
    for code in ERRORS:
        failure=ToolFailure(code,unknown=True,retryable=True).receipt
        assert failure['retryable'] is False
        assert 'Retry only' not in failure['action']
        assert len(failure['action'])<400


@pytest.mark.parametrize("task", ["0", "1"])
def test_general_role_and_on_demand_guides(monkeypatch, tmp_path, task):
    monkeypatch.setenv("SANDBOX_RUNTIME_BUNDLE_ROOT", str(tmp_path))
    monkeypatch.delenv("HARNESS_COMMAND_JSON", raising=False)
    monkeypatch.setenv("HARNESS_TASK_MODE", task)
    monkeypatch.setenv("HARNESS_CHILD_MODE", "0")
    (tmp_path / "instructions.txt").write_text(prompts.RUNTIME_INSTRUCTIONS)
    primary = prompts.runtime_instructions()
    assert primary.startswith(prompts.RUNTIME_SECURITY_INSTRUCTIONS + prompts._GENERAL_ROLE)
    assert "These are examples, not limits" in primary
    assert "If an answer suffices" in primary
    for content in (primary, prompts.deepseek_followup_instructions()):
        assert content.count(prompts._GENERAL_ROLE) == 1
        assert ("sandbox-task complete" in content) == (task == "1")
    for harness in ("codex", "claude", "deepseek"):
        for content in (primary, prompts.input_guidance(harness), prompts.RUNTIME_GUIDANCE):
            for recipe in ("FFmpeg", "fc-match", "sandbox-transcribe", "fade=d=", "Python/Pillow"):
                assert recipe not in content
    assert "sandbox-media guide" in primary and "sandbox-job guide video" in primary
    assert "sandbox-media commit" in GUIDES["media"]
    assert "web-artifacts-builder" in GUIDES["jobs"]
    for reviewer in ("0", "1"):
        monkeypatch.setenv("HARNESS_CHILD_MODE", "1")
        monkeypatch.setenv("HARNESS_REVIEWER_MODE", reviewer)
        for content in (prompts.runtime_instructions(), prompts.deepseek_followup_instructions()):
            assert prompts._GENERAL_ROLE not in content
            assert "sandbox-task complete" not in content


def test_live_question_wait_survives_native_guidance_compaction(monkeypatch):
    for key in ('SANDBOX_RUNTIME_BUNDLE_ROOT', 'HARNESS_COMMAND_JSON', 'HARNESS_CHILD_MODE', 'HARNESS_TASK_MODE'):
        monkeypatch.delenv(key, raising=False)
    policy = prompts.runtime_instructions()
    assert 'Never finish the turn' in policy
    assert 'This does not apply to sandbox-interact' in policy
    for harness in ('codex', 'claude', 'deepseek'):
        reminder = prompts.input_guidance(harness)
        assert 'wait on the same session until it returns JSON' in reminder
        assert 'Never end the turn' in reminder
