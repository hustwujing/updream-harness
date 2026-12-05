#!/usr/bin/env python3
"""Real Media continuation chaining two registered Operations under fresh Turn identities."""
import argparse
from pathlib import Path
import subprocess
import sys


ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base-url',default='http://127.0.0.1:24767/')
    parser.add_argument('--report',required=True)
    parser.add_argument('--timeout',type=int,default=2400)
    args=parser.parse_args()
    base=('http://127.0.0.1:24768/' if ':24767' in args.base_url else
        args.base_url.rstrip('/')+'/task-client/')
    command=[sys.executable,str(ROOT/'tests/run_real_internal_task_cases.py'),
        '--case','podcast-to-social-video','--base-url',base,
        '--report',args.report,'--timeout',str(args.timeout)]
    raise SystemExit(subprocess.run(command).returncode)


if __name__=='__main__':main()
