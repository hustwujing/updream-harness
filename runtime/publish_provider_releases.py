#!/usr/bin/env python3
"""Provider-neutral entry point for immutable Sandbox release publication."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from runtime.provider_release_publish import (ProviderPublishRequest,load_matrix,
    validate_overlay,validate_receipt)


def load_publisher(provider:str):
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,31}",provider):
        raise ValueError("provider_publish_provider_invalid")
    path=ROOT/"deploy"/"providers"/provider/"publisher.py"
    if not path.is_file():raise ValueError("provider_publish_adapter_missing")
    spec=importlib.util.spec_from_file_location("provider_release_"+provider,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    implementation=module.publisher()
    if implementation.provider!=provider:
        raise ValueError("provider_publish_adapter_identity_mismatch")
    return implementation


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--provider",required=True)
    parser.add_argument("--matrix",type=Path,required=True)
    parser.add_argument("--release",required=True)
    parser.add_argument("--image-release",required=True)
    parser.add_argument("--execute",action="store_true")
    parser.add_argument("--wait-seconds",type=int,default=900)
    args=parser.parse_args();request=ProviderPublishRequest(matrix=load_matrix(args.matrix),
        release=args.release,image_release=args.image_release,execute=args.execute,
        wait_seconds=args.wait_seconds);implementation=load_publisher(args.provider)
    if not request.execute:
        print(json.dumps({"provider":implementation.provider,"execute":False,
            "templates":implementation.plan(request)},sort_keys=True));return
    overlay=validate_overlay(implementation.publish(request),request,implementation.provider)
    receipt=validate_receipt(implementation.verify(request,overlay),implementation.provider)
    print(json.dumps(receipt,sort_keys=True,separators=(",",":")),file=sys.stderr)
    print(json.dumps(overlay,sort_keys=True,separators=(",",":")))


if __name__=="__main__":main()
