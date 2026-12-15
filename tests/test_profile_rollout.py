import importlib.util
from pathlib import Path
import pytest


ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("profile_rollout",ROOT/"tools/verify_profile_convergence.py")
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


def values(digest="a"*64):
    release=lambda:{"ref":"template","revision":"sha256:"+digest,"artifact_digest":digest}
    catalog={"runtime_dependency_profiles":[{"id":"media-cpu",
        "provider_releases":{"aliyun":{"codex":release()}}}]}
    overlay={"provider":"aliyun","profiles":{"media-cpu":{"codex":release()}}}
    inventory={"nodes":[{"profiles":[{"runtime_profile_id":"media-cpu","harness":"codex",
        "image_ref":"template","image_digest":digest}]}]}
    return catalog,overlay,inventory


def test_profile_rollout_requires_catalog_overlay_and_node_convergence():
    catalog,overlay,inventory=values();assert module.verify(catalog,overlay,inventory)["profiles"]==1
    overlay["profiles"]["media-cpu"]["codex"]["artifact_digest"]="b"*64
    with pytest.raises(ValueError,match="catalog_overlay_mismatch"):
        module.verify(catalog,overlay,inventory)


def test_profile_rollout_rejects_stale_live_node_digest():
    catalog,overlay,inventory=values()
    inventory["nodes"][0]["profiles"][0]["image_digest"]="b"*64
    with pytest.raises(ValueError,match="node_profile_missing"):
        module.verify(catalog,overlay,inventory)
