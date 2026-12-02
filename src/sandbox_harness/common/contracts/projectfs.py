"""Provider-neutral contracts for lazy Project File materialization."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping


class ProjectFSErrorCode(StrEnum):
    UNSUPPORTED="projectfs_unsupported"
    MOUNT_UNAVAILABLE="projectfs_mount_unavailable"
    MANIFEST_INVALID="projectfs_manifest_invalid"
    TURN_IDENTITY_MISMATCH="projectfs_turn_identity_mismatch"
    ACCESS_DENIED="projectfs_access_denied"
    CAPABILITY_EXPIRED="projectfs_capability_expired"
    OBJECT_UNAVAILABLE="projectfs_object_unavailable"
    OBJECT_IDENTITY_MISMATCH="projectfs_object_identity_mismatch"
    CACHE_CAPACITY_EXCEEDED="projectfs_cache_capacity_exceeded"
    CHECKOUT_INVALID="projectfs_checkout_invalid"
    CHECKOUT_UNAVAILABLE="projectfs_checkout_unavailable"
    PUBLISH_INVALID="projectfs_publish_invalid"
    PUBLISH_UNAVAILABLE="projectfs_publish_unavailable"
    NOT_CONFIGURED="projectfs_not_configured"
    FILE_NOT_FOUND="projectfs_file_not_found"


@dataclass(frozen=True)
class ProjectFSFailure:
    code:ProjectFSErrorCode
    reason:str
    retryable:bool=False
    fallback_allowed:bool=False

    def to_mapping(self)->dict:
        return {"code":self.code.value,"reason":self.reason,
            "retryable":self.retryable,"fallback_allowed":self.fallback_allowed}

    @classmethod
    def from_mapping(cls,value:Mapping[str,object])->"ProjectFSFailure":
        return cls(code=ProjectFSErrorCode(str(value.get("code") or "")),
            reason=str(value.get("reason") or "Project File access failed")[:500],
            retryable=value.get("retryable") is True,
            fallback_allowed=value.get("fallback_allowed") is True)


@dataclass(frozen=True)
class ProjectFSConfiguration:
    mounted:bool
    files:int=0
    bytes:int=0
    failure:ProjectFSFailure|None=None


class ProjectFSError(RuntimeError):
    def __init__(self,failure:ProjectFSFailure):
        self.failure=failure
        super().__init__(failure.code.value)

    @property
    def code(self)->str:return self.failure.code.value

    @property
    def public_reason(self)->str:return self.failure.reason

    @property
    def retryable(self)->bool:return self.failure.retryable

    @property
    def fallback_allowed(self)->bool:return self.failure.fallback_allowed

    def public(self)->dict:return self.failure.to_mapping()


def projectfs_error(code:ProjectFSErrorCode,reason:str,*,retryable:bool=False,
                    fallback_allowed:bool=False)->ProjectFSError:
    return ProjectFSError(ProjectFSFailure(code=code,reason=reason,
        retryable=retryable,fallback_allowed=fallback_allowed))
