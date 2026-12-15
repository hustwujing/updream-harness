#!/usr/bin/env python3
"""Fail closed when catalog, Provider releases and live node profiles diverge."""
import argparse,json
from pathlib import Path


def releases(value,provider):
    return {(profile["id"],harness):(row["ref"],row["artifact_digest"])
        for profile in value["runtime_dependency_profiles"]
        for harness,row in profile.get("provider_releases",{}).get(provider,{}).items()}


def overlay_releases(value):
    return {(profile,harness):(row["ref"],row["artifact_digest"])
        for profile,rows in value["profiles"].items() for harness,row in rows.items()}


def node_releases(value):
    nodes=value.get("nodes",value if isinstance(value,list) else [value])
    result={}
    for node in nodes:
        for row in node.get("profiles",[]):
            result.setdefault((row["runtime_profile_id"],row["harness"]),set()).add(
                (row.get("image_ref",""),row["image_digest"]))
    return result


def verify(catalog,overlay,inventory):
    provider=overlay.get("provider")
    if not provider:raise ValueError("profile_rollout_provider_missing")
    expected=releases(catalog,provider);published=overlay_releases(overlay)
    if expected!=published:raise ValueError("profile_rollout_catalog_overlay_mismatch")
    live=node_releases(inventory);missing=[];stale=[]
    for identity,release in expected.items():
        values=live.get(identity,set())
        if release not in values:missing.append(identity)
        if values-{release}:stale.append(identity)
    if missing:raise ValueError("profile_rollout_node_profile_missing:"+
        ",".join(f"{profile}/{harness}" for profile,harness in sorted(missing)))
    if stale:raise ValueError("profile_rollout_node_profile_stale:"+
        ",".join(f"{profile}/{harness}" for profile,harness in sorted(stale)))
    return {"provider":provider,"profiles":len(expected),"nodes":len(
        inventory.get("nodes",inventory if isinstance(inventory,list) else [inventory]))}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--profile-catalog",type=Path,required=True)
    parser.add_argument("--provider-overlay",type=Path,required=True)
    parser.add_argument("--node-inventory",type=Path,required=True)
    args=parser.parse_args()
    value=verify(json.loads(args.profile_catalog.read_text()),
        json.loads(args.provider_overlay.read_text()),json.loads(args.node_inventory.read_text()))
    print(json.dumps({"status":"converged",**value},sort_keys=True))


if __name__=="__main__":main()
