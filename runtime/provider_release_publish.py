"""Provider-neutral contract for publishing immutable Sandbox releases."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Mapping,Protocol


_IDENTIFIER=re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_HARNESSES=frozenset({"codex","claude","deepseek"})


@dataclass(frozen=True)
class ProviderPublishRequest:
    matrix:Mapping[tuple[str,str],str]
    release:str
    image_release:str
    execute:bool=False
    wait_seconds:int=900

    def __post_init__(self):
        if (not self.matrix or not _IDENTIFIER.fullmatch(self.release)
                or not _IDENTIFIER.fullmatch(self.image_release)
                or not 30<=self.wait_seconds<=7200):
            raise ValueError("provider_publish_request_invalid")


class ProviderReleasePublisher(Protocol):
    provider:str
    def plan(self,request:ProviderPublishRequest)->list[dict]:...
    def publish(self,request:ProviderPublishRequest)->dict:...
    def verify(self,request:ProviderPublishRequest,overlay:dict)->dict:...


def load_matrix(path:Path)->dict[tuple[str,str],str]:
    result={}
    for line in path.read_text().splitlines():
        profile,harness,reference=line.split("\t")
        match=re.search(r"@sha256:([0-9a-f]{64})$",reference)
        if (not _IDENTIFIER.fullmatch(profile) or harness not in _HARNESSES
                or not match or (profile,harness) in result):
            raise ValueError("provider_publish_matrix_invalid")
        result[(profile,harness)]=match.group(1)
    if not result:raise ValueError("provider_publish_matrix_empty")
    return result


def validate_overlay(value:dict,request:ProviderPublishRequest,provider:str)->dict:
    if value.get("schema_version")!=1 or value.get("provider")!=provider:
        raise ValueError("provider_publish_overlay_invalid")
    expected={identity:digest for identity,digest in request.matrix.items()}
    actual={}
    for profile,releases in value.get("profiles",{}).items():
        for harness,release in releases.items():
            if (set(release)!={"ref","revision","artifact_digest"}
                    or release["revision"]!="sha256:"+release["artifact_digest"]):
                raise ValueError("provider_publish_overlay_invalid")
            actual[(profile,harness)]=release["artifact_digest"]
    if actual!=expected:raise ValueError("provider_publish_overlay_incomplete")
    return value


def validate_receipt(value:dict,provider:str)->dict:
    if (value.get("schema_version")!=1 or value.get("provider")!=provider
            or value.get("status")!="passed" or not isinstance(value.get("checks"),dict)
            or not value["checks"]):
        raise ValueError("provider_publish_verification_failed")
    return value
