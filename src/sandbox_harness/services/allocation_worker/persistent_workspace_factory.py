from sandbox_harness.common.contracts.persistent_workspace import (
    PersistentWorkspacePolicy,PersistentWorkspaceProvider)
from sandbox_harness.services.allocation_worker.aliyun_persistent_workspace import (
    AliyunAgenticFSProvider,AliyunWorkspaceOpenAPIClient)


def build_persistent_workspace_provider(settings,policy:PersistentWorkspacePolicy
                                        )->PersistentWorkspaceProvider:
    if policy.provider=='aliyun-agenticfs':
        client=AliyunWorkspaceOpenAPIClient(
            access_key_id=settings.aliyun_openapi_access_key_id,
            access_key_secret=settings.aliyun_openapi_access_key_secret,
            security_token=settings.aliyun_openapi_security_token,policy=policy,
            e2b_api_key=settings.aliyun_sandbox_api_key,
            e2b_api_url=settings.aliyun_sandbox_api_url,
            e2b_domain=settings.aliyun_sandbox_domain)
        return AliyunAgenticFSProvider(client)
    raise ValueError('persistent_workspace_provider_not_registered:'+policy.provider)
