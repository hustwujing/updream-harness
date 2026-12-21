#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import subprocess


def output(command:list[str])->str:
    return subprocess.run(command,check=True,text=True,capture_output=True).stdout


def probe(harness:str,expected:str)->dict:
    if os.getuid()!=10001 or os.getgid()!=10001:
        raise RuntimeError("harness_probe_identity_invalid")
    output(["sandbox-fuse-probe","--import-only"])
    if os.path.isfile("/usr/local/bin/chromium"):
        subprocess.run(["node", "-e", """
        const {chromium} = require('playwright');
        (async () => {
          const browser = await chromium.launch({executablePath:'/usr/local/bin/chromium',
            headless:true, timeout:10000});
          try {
            const page = await browser.newPage();
            await page.setContent('<p id="check">ready</p>');
            if (await page.textContent('#check') !== 'ready') throw Error('browser_pipe_probe_failed');
          } finally { await browser.close(); }
        })().catch(() => { process.exitCode = 1; });
        """],check=True,capture_output=True,timeout=30)
    if harness=="codex":
        version=output(["codex","--version"]).strip()
        help_text=output(["codex","app-server","--listen","stdio://","--help"])
        if version!=f"codex-cli {expected}" or "--listen <URL>" not in help_text:
            raise RuntimeError("codex_client_contract_invalid")
    elif harness=="claude":
        version=output(["claude","--version"]).strip()
        help_text=output(["claude","--help"])
        required=("--input-format","--output-format","--include-partial-messages",
            "--replay-user-messages","--append-system-prompt","--disallowedTools","--resume")
        if expected not in version or any(value not in help_text for value in required):
            raise RuntimeError("claude_client_contract_invalid")
    elif harness=="deepseek":
        from deepseek_harness import DeepSeekHarness
        version=importlib.metadata.version("deepseek-harness-sdk")
        if version!=expected or any(not hasattr(DeepSeekHarness,value) for value in (
                "start","start_session","resume_session","close")):
            raise RuntimeError("deepseek_client_contract_invalid")
    else:raise ValueError("harness_probe_unknown")
    return {"harness":harness,"version":expected,"uid":os.getuid(),
        "fuse":"verified","contract":"verified"}


def main()->None:
    parser=argparse.ArgumentParser();parser.add_argument("harness",choices=("codex","claude","deepseek"))
    parser.add_argument("expected");args=parser.parse_args()
    print(json.dumps(probe(args.harness,args.expected),sort_keys=True))


if __name__=="__main__":main()
