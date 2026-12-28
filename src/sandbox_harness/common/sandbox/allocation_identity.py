"""Pure allocation identity and immutable request encoding shared by authorities."""
from dataclasses import asdict
import hashlib
import json
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateRequest, SandboxProfile


def allocation_key(namespace,provider,allocation_id):
    return hashlib.sha256(json.dumps([namespace,provider,allocation_id],separators=(',',':')).encode()).hexdigest()


def encode_request(request):
    return json.dumps({'harness':request.harness.value,'profile':asdict(request.profile),
        'environment':dict(request.environment),'ttl_seconds':request.ttl_seconds,
        'allocation_id':request.allocation_id,
        'workspace':request.workspace.to_mapping() if request.workspace else None},
        sort_keys=True,separators=(',',':'))


def decode_request(encoded):
    value=json.loads(encoded)
    from sandbox_harness.common.contracts.persistent_workspace import (PersistentWorkspaceMount)
    return SandboxCreateRequest(harness=Harness(value['harness']),profile=SandboxProfile(**value['profile']),
        environment=value['environment'],ttl_seconds=value['ttl_seconds'],allocation_id=value['allocation_id'],
        workspace=(PersistentWorkspaceMount.from_mapping(value['workspace'])
            if value.get('workspace') else None))



def create_failure_kind(error):
    """Bounded diagnostic category only. Never infer acceptance or retry from it."""
    import asyncio
    import httpx
    from sandbox_harness.common.contracts.sandbox_contracts import (
        SandboxCreateOutcomeUnknown, SandboxProviderError, SandboxEndpointUnavailable)
    if isinstance(error,asyncio.CancelledError):
        return "interrupted"
    cause=error
    for _ in range(4):
        if isinstance(cause,(TimeoutError,httpx.TimeoutException)):
            return "timeout"
        if isinstance(cause,httpx.TransportError):
            return "transport"
        if isinstance(cause,SandboxEndpointUnavailable):
            return "endpoint"
        if cause.__cause__ is None:
            break
        cause=cause.__cause__
    if isinstance(error,SandboxCreateOutcomeUnknown):
        return "provider_unknown"
    if isinstance(error,SandboxProviderError):
        return "provider_error"
    return "internal_error"
