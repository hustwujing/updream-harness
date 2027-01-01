#!/usr/bin/env python3
"""Print the complete service configuration reference as Markdown or JSON."""
import argparse
import json

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.configuration.reference import model_configuration
from updream_task_client.app import ClientSettings
from sandbox_harness.services.reference_service.main import ServiceSettings as ReferenceSettings


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--json",action="store_true")
    args=parser.parse_args()
    rows=[]
    for scope,model in (("platform",Settings),("database",DatabaseSettings),
                        ("reference-service",ReferenceSettings),("task-client",ClientSettings)):
        rows.extend({"scope":scope,**row} for row in model_configuration(model))
    if args.json:
        print(json.dumps(rows,ensure_ascii=False,indent=2,default=str));return
    print("| Scope | Environment | Default | Purpose |")
    print("| --- | --- | --- | --- |")
    for row in rows:
        default=json.dumps(row["default"],ensure_ascii=False,default=str)
        print(f'| {row["scope"]} | `{row["environment"]}` | `{default}` | {row["purpose"]} |')


if __name__=="__main__":main()
