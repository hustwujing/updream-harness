#!/usr/bin/env python3
"""Ali implementation of the provider-neutral Sandbox release contract."""
from __future__ import annotations

import asyncio
import os
import time
from uuid import uuid4

from runtime.provider_release_publish import ProviderPublishRequest

TEAM_ID="3464a337-0bd0-4874-846d-0bc3ef00859c"
REGION="cn-shanghai"
ENDPOINT="sandbox.cn-shanghai.aliyuncs.com"
VPC_ID="vpc-uf6vyypwp2gwxeyz9zg8q"
VSWITCH_ID="vsw-uf61eit3xy63ge7rzpmdn"
SECURITY_GROUP_ID="sg-uf68z63kpqcjike1dx9f"
ACR_INSTANCE_ID="cri-3ncfg1216b7f9l94"
ACR_IMAGE=("ali-sh-updream-acr-registry-vpc.cn-shanghai.cr.aliyuncs.com/"
           "updream-sandbox/sandbox-runtime")
LOG_PROJECT="serverless-cn-shanghai-44adb73a-03fc-5cc6-9848-b8a35ef04a87"
LOGSTORE="default-logs"
def template_name(profile:str,harness:str,release:str)->str:
    return f"updream-{profile}-{harness}-{release}"


def build_request(models,profile:str,harness:str,release:str,image_release:str):
    network=models.CreateTemplateRegistryNetworkConfig(vpc_id=VPC_ID,
        v_switch_id=VSWITCH_ID,security_group_id=SECURITY_GROUP_ID)
    image=f"{ACR_IMAGE}:{profile}-{harness}-{image_release}"
    return models.CreateTemplateRequest(body=models.CreateTemplateInput(
        name=template_name(profile,harness,release),team_id=TEAM_ID,
        runtime_config=models.CreateTemplateRuntimeConfig(cpu=8,memory_size=8192,
            disk_size=30720,internet_access=True,
            log_config=models.CreateTemplateLogConfig(project=LOG_PROJECT,logstore=LOGSTORE),
            vpc_config=models.CreateTemplateVPCConfig(vpc_id=VPC_ID,
                v_switch_ids=[VSWITCH_ID],security_group_id=SECURITY_GROUP_ID),
            sandbox_config=models.CreateTemplateSandboxConfig(image=image,
                registry_type="acree",acr_instance_id=ACR_INSTANCE_ID,
                registry_config=models.CreateTemplateRegistryConfig(network_config=network),
                generation=2,os_type="linux-amd64",
                start_command="/usr/local/bin/sandbox-harness-runtime",
                ready_command=("/usr/bin/curl -fsS http://127.0.0.1:8080/health "
                               ">/dev/null"))),
        build_config=models.CreateTemplateBuildConfig(install_storage_clients=True)))


def client():
    from alibabacloud_tea_openapi import models as open_api
    from alibabacloud_sandbox20260820.client import Client
    key=os.environ.get("SANDBOX_HARNESS_ALIYUN_OPENAPI_ACCESS_KEY_ID","")
    secret=os.environ.get("SANDBOX_HARNESS_ALIYUN_OPENAPI_ACCESS_KEY_SECRET","")
    if not key or not secret:raise ValueError("aliyun_openapi_credentials_required")
    return Client(open_api.Config(access_key_id=key,access_key_secret=secret,
        security_token=(os.environ.get("SANDBOX_HARNESS_ALIYUN_OPENAPI_SECURITY_TOKEN")
                        or None),region_id=REGION,endpoint=ENDPOINT))


class AliyunRuntimeTemplatePublisher:
    provider="aliyun"

    def plan(self,request:ProviderPublishRequest)->list[dict]:
        return [{"profile":profile,"harness":harness,
            "name":template_name(profile,harness,request.release),"digest":digest,
            "install_storage_clients":True}
            for (profile,harness),digest in sorted(request.matrix.items())]

    def publish(self,request:ProviderPublishRequest)->dict:
        from alibabacloud_tea_util import models as tea_util
        from alibabacloud_sandbox20260820 import models
        api=client();runtime=tea_util.RuntimeOptions(connect_timeout=10_000,
            read_timeout=60_000,autoretry=False);created={};existing={};token=None
        while True:
            body=api.list_templates_with_options(models.ListTemplatesRequest(team_id=TEAM_ID,
                max_results=100,next_token=token),{},runtime).body.to_map()
            for template in body.get("templates",[]):existing[template["name"]]=template
            token=body.get("nextToken")
            if not token:break
        for row in self.plan(request):
            template=build_request(models,row["profile"],row["harness"],request.release,
                request.image_release);current=existing.get(row["name"])
            if current:
                actual=current.get("runtimeConfig",{}).get("sandboxConfig",{}).get("image")
                expected=template.body.runtime_config.sandbox_config.image
                if actual!=expected:raise RuntimeError("aliyun_template_name_conflict")
                template_id=current["templateID"]
            else:
                response=api.create_template_with_options(template,{},runtime).body.to_map()
                if response.get("code")!="200":
                    raise RuntimeError("aliyun_template_create_failed:"+str(response.get("code")))
                template_id=response["templateID"]
            created[(row["profile"],row["harness"])]=template_id
        deadline=time.monotonic()+request.wait_seconds;pending=set(created)
        while pending and time.monotonic()<deadline:
            for identity in tuple(pending):
                body=api.get_template_with_options(created[identity],
                    models.GetTemplateRequest(team_id=TEAM_ID),{},runtime).body.to_map()
                state=body.get("status",{}).get("state")
                if state=="ready":pending.remove(identity)
                elif state in {"error","updateFailed"}:
                    raise RuntimeError("aliyun_template_build_failed:"+created[identity])
            if pending:time.sleep(5)
        if pending:raise TimeoutError("aliyun_template_build_timeout")
        profiles={}
        for (profile,harness),digest in request.matrix.items():
            profiles.setdefault(profile,{})[harness]={"ref":created[(profile,harness)],
                "revision":"sha256:"+digest,"artifact_digest":digest}
        return {"schema_version":1,"provider":self.provider,"profiles":profiles}

    def verify(self,request:ProviderPublishRequest,overlay:dict)->dict:
        return asyncio.run(self._verify(overlay))

    async def _verify(self,overlay:dict)->dict:
        from e2b import AsyncSandbox
        template_id=overlay["profiles"]["primary-full-cpu"]["codex"]["ref"]
        api_key=os.environ.get("SANDBOX_HARNESS_ALIYUN_SANDBOX_API_KEY","")
        api_url=os.environ.get("SANDBOX_HARNESS_ALIYUN_SANDBOX_API_URL","")
        domain=os.environ.get("SANDBOX_HARNESS_ALIYUN_SANDBOX_DOMAIN","")
        if not api_key or not api_url or not domain:
            raise ValueError("aliyun_sandbox_canary_credentials_required")
        sandbox=None
        try:
            sandbox=await AsyncSandbox.create(template=template_id,timeout=600,
                metadata={"sandbox-harness.io/namespace":"template-fuse-canary-"+uuid4().hex},
                envs={},secure=True,network={"allow_public_traffic":False},api_key=api_key,
                api_url=api_url,domain=domain,request_timeout=90)
            result=await sandbox.commands.run("sandbox-fuse-probe --mount",timeout=60)
            if result.exit_code!=0 or "fuse mount ok" not in result.stdout:
                raise RuntimeError("aliyun_template_fuse_canary_failed")
            return {"schema_version":1,"provider":self.provider,"status":"passed",
                "checks":{"fuse_mount":"passed"},"template_id":template_id}
        finally:
            if sandbox is not None:await sandbox.kill()


def publisher():return AliyunRuntimeTemplatePublisher()
