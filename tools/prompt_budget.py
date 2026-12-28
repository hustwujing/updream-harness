"""Report only byte counts of controlled prompt surfaces. No model calls."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

from sandbox_runtime import instructions as prompts
from sandbox_runtime.job_cli import DelegationGroupSpec, JobGroupCreate
from sandbox_runtime.tool_guides import GUIDES


def sizes():
    root=Path(__file__).resolve().parents[1]
    entries={path.parent.name:path.stat().st_size
             for path in sorted((root/'runtime/skills').glob('*/SKILL.md'))}
    texts={'primary':prompts.RUNTIME_INSTRUCTIONS,'native_reminder':prompts.NATIVE_GUIDANCE,
           'security':prompts.RUNTIME_SECURITY_INSTRUCTIONS,'deepseek_guidance':prompts.NATIVE_GUIDANCE,'legacy_guidance':prompts.RUNTIME_GUIDANCE,
           'task':prompts.RUNTIME_INSTRUCTIONS+prompts.TASK_MODE_INSTRUCTIONS,
           'child':prompts._COMMON+prompts._CHILD,'reviewer':prompts.RUNTIME_SECURITY_INSTRUCTIONS+prompts._REVIEWER}
    for model,name in ((JobGroupCreate,'prepare'),(DelegationGroupSpec,'delegate')):
        texts['schema.'+name]=json.dumps(model.model_json_schema(),ensure_ascii=False,separators=(',',':'))+'\n'
    texts.update({'guide.'+k:v for k,v in GUIDES.items()})
    return {**{k:len(v.encode()) for k,v in texts.items()},'skill_total':sum(entries.values()),
            **{'skill.'+k:v for k,v in entries.items()}}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous',type=Path,help='Prior JSON report from this command')
    args=parser.parse_args()
    current=sizes()
    previous=json.loads(args.previous.read_text())['bytes'] if args.previous else {}
    changes={k:current.get(k,0)-previous.get(k,0) for k in current.keys()|previous.keys()
             if previous and current.get(k)!=previous.get(k)}
    print(json.dumps({'bytes':current,'delta':changes},ensure_ascii=False,sort_keys=True))
