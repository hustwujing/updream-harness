import ast
import json
from pathlib import Path

import pytest

from engineering_audit import Scan, inventory
from sandbox_runtime import instructions, job_cli
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.services.sandbox_gateway.gateway import model_token_reservation

ROOT = Path(__file__).resolve().parents[1]


def budget(name, value, baseline, ceiling):
    size = len(value.encode('utf-8'))
    print(name, 'bytes', size, 'delta', size-baseline, 'remaining', ceiling-size)
    assert 0 < size <= ceiling, name


def test_prompt_components(monkeypatch):
    monkeypatch.delenv('HARNESS_CHILD_MODE', raising=False)
    monkeypatch.delenv('SANDBOX_RUNTIME_BUNDLE_ROOT', raising=False)
    monkeypatch.delenv('HARNESS_TASK_MODE', raising=False)
    base = instructions.runtime_instructions()
    security = instructions.runtime_security_instructions()
    assert base.startswith(security)
    budget('security', security, 2392, 2560)
    budget('instructions', base, 32052, 14000)
    budget('guidance', instructions.runtime_guidance(), 7254, 7680)
    monkeypatch.setenv('HARNESS_TASK_MODE', '1')
    task = instructions.runtime_instructions()
    assert task == base + instructions.TASK_MODE_INSTRUCTIONS
    budget('task instructions', task, 33658, 15800)


@pytest.mark.parametrize('command,baseline,ceiling', [('prepare',5217,4864),('delegate',1899,1792)])
def test_job_schema_budget(capsys, command, baseline, ceiling):
    assert job_cli.main([command, '--schema']) == 0
    output = capsys.readouterr().out
    model=job_cli.JobGroupCreate if command=='prepare' else job_cli.DelegationGroupSpec
    assert json.loads(output)==model.model_json_schema()
    budget(command, output, baseline, ceiling)


def test_model_reservation_ceiling():
    fields = Settings.model_fields
    assert fields['gateway_model_start_timeout_seconds'].default == 120
    assert fields['gateway_model_idle_timeout_seconds'].default == 300
    assert fields['gateway_model_total_timeout_seconds'].default == 1200
    for remaining, explicit, expected in [(100000,None,32768),(63056,None,16384),(100000,512,512)]:
        payload = {} if explicit is None else {'max_output_tokens':explicit}
        reserved = model_token_reservation(payload,'/responses','generation',remaining,
                                           46672,default_output=32768)
        assert payload['max_output_tokens'] == expected
        assert reserved == 46672 + expected <= remaining


def test_audit_scope_and_counterexamples():
    scanner = Scan()
    scanner.visit(ast.parse("""
async def request():
    def offloaded():
        subprocess.run([])
    time.sleep(1)
    await db.events_after(turn, cursor)
    await db.events_after(turn, cursor, limit=100)
"""))
    assert [row[2] for row in scanner.findings] == ['blocking', 'unbounded replay']


def test_direct_blocking_and_replay_calls():
    count, rows = inventory(ROOT)
    print('Python files scanned', count)
    assert count and not rows, rows


def test_capacity_rollout_exhaustion():
    from capacity_budget import evaluate
    config = {'limit':100, 'reserved':10, 'consumers':[
        {'service':'api', 'processes':2, 'pools':2, 'size':8, 'overflow':2,
         'replicas':{'normal':2, 'rollout':3, 'failure':1, 'recovery':2}}]}
    assert evaluate(config) == {'normal':10, 'rollout':-30, 'failure':50, 'recovery':10}
    del config['consumers'][0]['replicas']['failure']
    with pytest.raises(ValueError):
        evaluate(config)


def test_review_navigation_and_evidence():
    import re
    docs = ROOT/'docs/development'
    assert 'coding-standards.md' in (docs/'README.md').read_text()
    assert 'docs/development/coding-standards.md' in (ROOT/'AGENTS.md').read_text()
    for name in ('coding-standards.md', 'completion-review.md'):
        source = (docs/name).read_text()
        links = re.findall(r'\]\(([^)#]+)', source)
        assert links
        for link in links:
            assert (docs/link).is_file(), link
    for section in ('正常', '失败', '恢复', '未验证'):
        assert section in (docs/'completion-review.md').read_text()


def test_capacity_snapshot_accounts_for_projector_processes():
    from capacity_budget import evaluate
    config = json.loads((ROOT/'docs/test-evidence/postgres-capacity-20261227.json').read_text())
    assert evaluate(config) == {'normal':16, 'rollout':8, 'failure':24, 'recovery':8}
    projector = next(c for c in config['consumers'] if c['service'] == 'task-projector')
    projector['replicas']['normal'] += 1
    assert evaluate(config)['normal'] == -8


@pytest.mark.parametrize('harness', ['codex','claude','deepseek'])
def test_native_guidance_only_elides_reviewed_duplicates(tmp_path,monkeypatch,harness):
    monkeypatch.delenv('HARNESS_CHILD_MODE',raising=False)
    monkeypatch.setenv('SANDBOX_RUNTIME_BUNDLE_ROOT', str(tmp_path))
    monkeypatch.delenv('HARNESS_COMMAND_JSON',raising=False)
    monkeypatch.delenv('HARNESS_TASK_MODE',raising=False)
    full=instructions.RUNTIME_GUIDANCE
    policy=instructions.RUNTIME_INSTRUCTIONS
    for base in (policy,policy.replace(instructions.EFFICIENCY_GUIDANCE,'')):
        (tmp_path/'instructions.txt').write_text(base)
        (tmp_path/'runtime_guidance.txt').write_text(full)
        value=instructions.input_guidance(harness)
        assert value==instructions.NATIVE_GUIDANCE and value.endswith('User message:\n')
        budget('native input guidance',value,1559,1000)
        assert instructions.runtime_instructions().startswith(instructions.RUNTIME_SECURITY_INSTRUCTIONS)
        for term in ('--replaces FAILED_JOB_ID','sandbox-background wait JOB_ID','sandbox-preview stop JOB_ID',
                     'sandbox-interact question','sandbox-browser-screenshot','sandbox-file allocate',
                     'status=stopped','--replaces REPLACEMENT_TARGET_ID','Silence grants nothing'):
            assert term in value
    assert instructions.input_guidance('future')==full
    (tmp_path/'instructions.txt').write_text(policy+'new')
    assert instructions.input_guidance(harness)==full
    (tmp_path/'instructions.txt').write_text(policy)
    (tmp_path/'runtime_guidance.txt').write_text(full+'new')
    assert instructions.input_guidance(harness)==full+'new'
    (tmp_path/'runtime_guidance.txt').write_text(full)
    monkeypatch.setenv('HARNESS_COMMAND_JSON','{}')
    assert instructions.input_guidance(harness)==full


def test_runtime_prefix_stable_across_processes_and_hash_seeds(monkeypatch):
    import os
    import subprocess
    import sys

    monkeypatch.delenv('SANDBOX_RUNTIME_BUNDLE_ROOT', raising=False)
    monkeypatch.delenv('HARNESS_COMMAND_JSON',raising=False)
    script="""from sandbox_runtime import instructions as ref,job_cli
import hashlib
print(hashlib.sha256((ref.runtime_instructions()+ref.input_guidance('codex')).encode()).hexdigest())
for name in ('prepare','delegate'):
    assert job_cli.main([name,'--schema'])==0
"""
    results=[subprocess.check_output([sys.executable,'-B','-c',script],
        env=dict(os.environ,PYTHONHASHSEED=seed,PYTHONPATH=str(ROOT/'src')),timeout=15)
        for seed in ('13','71')]
    assert results[0]==results[1]
