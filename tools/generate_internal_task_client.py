#!/usr/bin/env python3
"""Generate one internal-task application credential for secret-managed configuration."""
import argparse
import json
import re
import secrets


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--name",required=True,help="Stable application label")
    parser.add_argument("--with-webhook-secret",action="store_true")
    values=parser.parse_args()
    name=values.name.strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,48}",name):
        parser.error("name must contain 1-48 letters, digits, dot, underscore or hyphen")
    appid=f"{name}.{secrets.token_hex(6)}"
    result={"appid":appid,"appkey":secrets.token_urlsafe(32)}
    if values.with_webhook_secret:
        result["webhook_secret"]=secrets.token_urlsafe(32)
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    main()
