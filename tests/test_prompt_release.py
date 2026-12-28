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
