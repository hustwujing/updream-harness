from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


DEVELOPMENT_SECRETS = {
    "development-only-change-me", "development-control-change-me", "development-session-change-me",
}


class ConnectionPoolSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SANDBOX_HARNESS_", env_file=None, extra="ignore",
                                      hide_input_in_errors=True)

    database_pool_size: int = Field(default=2, ge=1, le=32,
        description="每个进程、每个数据库权威域保留的 SQLAlchemy 常驻连接数。")
    database_max_overflow: int = Field(default=0, ge=0, le=32,
        description="每个连接池允许临时超出常驻连接数的连接数；生产默认 0 以形成硬预算。")
    database_pool_timeout_seconds: float = Field(default=2, ge=.1, le=60,
        description="等待数据库连接池空闲连接的最长秒数，超时后快速失败。")
    database_pool_recycle_seconds: int = Field(default=1800, ge=60, le=86400,
        description="数据库连接在复用前允许存活的最长秒数，用于淘汰陈旧连接。")
    gpu_database_pool_size: int = Field(default=2, ge=1, le=32,
        description="GPU 调度器每进程连接上限，同时受全局池大小限制，不允许溢出。")
    task_projection_read_pool_size: int = Field(default=1, ge=1, le=32,
        description="每个投影子进程分别用于 Media 和 Sites 的只读池上限，不允许溢出。")

    def pool_limits(self, service: str, domain: str) -> tuple[int, int]:
        if service == "gpu-scheduler":
            return min(self.database_pool_size, self.gpu_database_pool_size), 0
        if service == "task-projector" and domain in {"media", "sites"}:
            return min(self.database_pool_size, self.task_projection_read_pool_size), 0
        return self.database_pool_size, self.database_max_overflow


class Settings(ConnectionPoolSettings):
    model_config = SettingsConfigDict(env_prefix="SANDBOX_HARNESS_", env_file=".env", extra="ignore")

    data_root: Path = Path(".data")
    service_instance_count: int = Field(default=1, ge=1, le=64,
        description="该服务部署的独立实例总数；与实例序号一起把集群全局并发预算精确拆分到各进程。")
    service_instance_index: int = Field(default=0, ge=0, le=63,
        description="当前服务实例从 0 开始的稳定序号；同一服务的实例不得重复。")
    database_deploy_reserve: int = Field(default=8, ge=0,
        description="Ali 发布检查为运维及其他客户端保留的普通 PostgreSQL 连接数。")
    redis_event_url: str = Field(default="",
        description="执行唤醒与短期事件流使用的 Redis URL；为空时沿用 REDIS_URL。")
    task_projection_redis_url: str = Field(default="",
        description="B 端任务投影、批量状态和队列 ZSET 专用 Redis URL；为空时沿用 REDIS_URL。")
    internal_task_nonce_redis_url: str = Field(default="",
        description="B 端写请求防重放 nonce 专用 Redis URL；为空时沿用事件 Redis。")
    api_read_global_concurrency: int = Field(default=128, ge=1, le=8192,
        description="全部 API 实例合计允许同时处理的普通读取请求数。")
    api_task_create_global_concurrency: int = Field(default=32, ge=1, le=2048,
        description="全部 API 实例合计允许同时执行的新建任务请求数。")
    api_control_global_concurrency: int = Field(default=32, ge=1, le=2048,
        description="全部 API 实例合计为取消、暂停、恢复和确认保留的并发请求数。")
    api_upload_global_concurrency: int = Field(default=4, ge=1, le=256,
        description="全部 API 实例合计允许同时接收的上传请求数。")
    api_debug_global_concurrency: int = Field(default=8, ge=1, le=256,
        description="全部 API 实例合计允许同时生成运行图和调试活动的请求数。")
    request_admission_wait_milliseconds: int = Field(default=50, ge=0, le=5000,
        description="HTTP 请求等待对应准入槽位的最长毫秒数；超过后返回 429。")
    request_admission_retry_after_seconds: int = Field(default=1, ge=1, le=60,
        description="准入拒绝时 Retry-After 响应头建议客户端等待的秒数。")
    internal_task_queue_global_limit: int = Field(default=3000, ge=1, le=1_000_000,
        description="全系统尚未结束的 B 端任务硬上限，避免有限资源下无限积压。")
    internal_task_queue_app_limit: int = Field(default=2000, ge=1, le=1_000_000,
        description="单个 appid 尚未结束的 B 端任务硬上限。")
    internal_task_queue_owner_limit: int = Field(default=20, ge=1, le=100_000,
        description="单个 extern_user_id 映射用户尚未结束的 B 端任务硬上限。")
    internal_task_queue_max_wait_seconds: int = Field(default=86400, ge=60, le=30*86400,
        description="任务允许保持排队状态的最长秒数；超时任务由维护流程收敛。")
    internal_task_auto_continuation_limit:int=Field(default=8,ge=1,le=32,
        description="主 Agent 未提交有效完成回执或显式继续时，单任务允许的自动续接 Turn 上限。")
    user_skill_max_count:int=Field(default=50,ge=1,le=500,
        description="单个 owner 可保留的未删除私有 Skill 数量上限。")
    user_skill_max_versions:int=Field(default=20,ge=1,le=100,
        description="单个私有 Skill 可保留的不可变发布版本数。")
    user_skill_max_files:int=Field(default=100,ge=1,le=1000,
        description="单个私有 Skill 草稿或版本允许的文件数。")
    user_skill_max_file_bytes:int=Field(default=10*1024*1024,ge=1024,le=100*1024*1024,
        description="私有 Skill 单文件允许的最大字节数。")
    user_skill_max_archive_bytes:int=Field(default=20*1024*1024,ge=1024,le=200*1024*1024,
        description="私有 Skill ZIP 导入包允许的最大压缩字节数。")
    user_skill_max_unpacked_bytes:int=Field(default=50*1024*1024,ge=1024,le=500*1024*1024,
        description="私有 Skill ZIP 或链接导入解包后的最大总字节数。")
    user_skill_max_turn_count:int=Field(default=20,ge=1,le=64,
        description="单个 Turn 最多冻结的私有 Skill 数量。")
    user_skill_max_turn_bytes:int=Field(default=20*1024*1024,ge=1024,le=200*1024*1024,
        description="单个 Turn 冻结私有 Skill 文件的最大总字节数。")
    user_skill_import_concurrency:int=Field(default=2,ge=1,le=16,
        description="平台同时处理的私有 Skill 公共链接导入任务数。")
    user_skill_import_scan_seconds:float=Field(default=1,ge=.1,le=60,
        description="私有 Skill 链接导入持久队列的兜底扫描间隔秒数。")
    user_skill_import_lease_seconds:int=Field(default=60,ge=10,le=600,
        description="私有 Skill 链接导入任务的数据库领取租约秒数。")
    user_skill_import_max_attempts:int=Field(default=5,ge=1,le=50,
        description="私有 Skill 链接导入在进入稳定失败前允许的最大领取尝试数。")
    user_skill_deleted_retention_days:int=Field(default=7,ge=1,le=365,
        description="已删除私有 Skill 在物理清理前可恢复保留的天数。")
    user_skill_gc_scan_seconds:int=Field(default=300,ge=30,le=86400,
        description="私有 Skill 删除保留和对象引用清理的扫描间隔秒数。")
    task_poll_running_min_milliseconds: int = Field(default=5000, ge=250, le=300_000,
        description="运行中任务建议轮询间隔下限，客户端在上下限间加入抖动。")
    task_poll_running_max_milliseconds: int = Field(default=10000, ge=250, le=300_000,
        description="运行中任务建议轮询间隔上限。")
    task_poll_queued_min_milliseconds: int = Field(default=15000, ge=250, le=300_000,
        description="排队任务建议轮询间隔下限。")
    task_poll_queued_max_milliseconds: int = Field(default=30000, ge=250, le=300_000,
        description="排队任务建议轮询间隔上限。")
    task_poll_waiting_min_milliseconds: int = Field(default=30000, ge=250, le=300_000,
        description="等待用户确认或暂停状态的建议轮询间隔下限。")
    task_poll_waiting_max_milliseconds: int = Field(default=60000, ge=250, le=300_000,
        description="等待用户确认或暂停状态的建议轮询间隔上限。")
    task_poll_hidden_min_milliseconds: int = Field(default=60000, ge=1000, le=600_000,
        description="浏览器页面不可见时建议轮询间隔下限。")
    task_poll_hidden_max_milliseconds: int = Field(default=120000, ge=1000, le=600_000,
        description="浏览器页面不可见时建议轮询间隔上限。")
    task_poll_list_min_milliseconds: int = Field(default=10000, ge=500, le=300_000,
        description="可见任务列表批量状态刷新间隔下限。")
    task_poll_list_max_milliseconds: int = Field(default=30000, ge=500, le=300_000,
        description="可见任务列表批量状态刷新间隔上限。")
    task_projection_redis_failure_threshold: int = Field(default=5, ge=1, le=100,
        description="连续多少次投影 Redis I/O 失败后打开本地快速失败电路。")
    task_projection_redis_circuit_seconds: int = Field(default=10, ge=1, le=300,
        description="投影 Redis 快速失败电路保持打开的秒数。")
    task_projection_redis_retry_seconds: int = Field(default=10, ge=1, le=300,
        description="projector 写 Redis 失败后重新领取同一 dirty 的最短秒数。")
    task_debug_session_seconds: int = Field(default=1800, ge=60, le=86400,
        description="B 端运行图调试会话允许持续打开的最长秒数。")
    task_debug_poll_min_milliseconds: int = Field(default=3000, ge=500, le=300_000,
        description="运行图打开时建议轮询间隔下限。")
    task_debug_poll_max_milliseconds: int = Field(default=6000, ge=500, le=300_000,
        description="运行图打开时建议轮询间隔上限。")
    task_action_detail_max_bytes: int = Field(default=128*1024, ge=16*1024, le=1024*1024,
        description="用户按需展开确认卡时，权威详情响应允许的最大编码字节数。")
    task_retention_success_days: int = Field(default=30, ge=1, le=3650,
        description="成功 B 端任务在可清理前至少保留的天数。")
    task_retention_failed_days: int = Field(default=30, ge=1, le=3650,
        description="失败 B 端任务在可清理前至少保留的天数。")
    task_retention_cancelled_days: int = Field(default=7, ge=1, le=3650,
        description="已取消 B 端任务在可清理前至少保留的天数。")
    task_retention_artifact_days: int = Field(default=30, ge=1, le=3650,
        description="任务制品引用在进入对象 GC 前至少保留的天数。")
    task_retention_anonymous_principal_days: int = Field(default=90, ge=1, le=3650,
        description="没有任务引用的匿名外部用户映射在可清理前保留的天数。")
    task_retention_scan_seconds: int = Field(default=300, ge=30, le=86400,
        description="任务保留维护器扫描到期候选的间隔秒数。")
    task_retention_batch_size: int = Field(default=100, ge=1, le=1000,
        description="每轮保留维护最多领取的任务数，限制单次数据库工作量。")
    task_retention_concurrency: int = Field(default=2, ge=1, le=32,
        description="任务保留维护同时推进的持久化删除流程数。")
    domain_receipt_retention_scan_seconds: int = Field(default=300,ge=30,le=86400,
        description="跨域已确认命令和幂等回执保留维护的扫描间隔秒数。")
    domain_outbox_retention_days: int = Field(default=7,ge=1,le=3650,
        description="源域已确认 Outbox 命令在分批删除前至少保留的天数。")
    domain_inbox_retention_days: int = Field(default=14,ge=2,le=3650,
        description="目标域 Inbox 幂等回执保留天数，必须大于 Outbox 保留期。")
    domain_receipt_retention_batch_size: int = Field(default=500,ge=1,le=10000,
        description="单域每轮最多删除的 Outbox 和 Inbox 行数，分别应用该上限。")
    domain_receipt_backlog_warning_rows: int = Field(default=100000,ge=1000,le=100000000,
        description="单域 Inbox 或 Outbox 行数达到该值时记录容量告警。")
    internal_task_clients: dict[str, dict[str, object]] = Field(default_factory=dict, repr=False)
    task_projection_enabled: bool = False
    task_projection_processes: int = Field(default=4, ge=1, le=32)
    task_projection_global_concurrency: int = Field(default=32, ge=1, le=512)
    task_projection_coalesce_milliseconds: int = Field(default=800, ge=0, le=10_000)
    task_projection_claim_lease_seconds: int = Field(default=30, ge=5, le=300)
    task_projection_dirty_poll_seconds: float = Field(default=1, ge=.05, le=60)
    task_projection_active_ttl_seconds: int = Field(default=86400, ge=60, le=7 * 86400)
    task_projection_terminal_ttl_seconds: int = Field(default=3600, ge=60, le=7 * 86400)
    task_status_terminal_ttl_seconds: int = Field(default=30*86400, ge=3600, le=365*86400,
        description="终态完整投影过期后，任务列表使用的小型状态摘要在 Redis 保留的秒数。")
    task_projection_max_bytes: int = Field(default=16 * 1024, ge=4096, le=256 * 1024)
    task_projection_recent_steps_limit: int = Field(default=6, ge=1, le=50)
    task_projection_latest_message_max_characters: int = Field(default=4000, ge=0, le=32_000)
    task_projection_pending_actions_limit: int = Field(default=20, ge=1, le=100)
    deployment_environment: Literal["local","test","production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_file_enabled: bool = True
    log_stdout_enabled: bool = False
    log_dir: Path = Path("logs")
    log_file_template: str = Field(default="{service}-{instance}.telemetry.jsonl", min_length=1, max_length=180)
    log_queue_size: int = Field(default=8192, ge=1, le=65536)
    log_ring_capacity: int = Field(default=8192, ge=128, le=65536)
    log_max_bytes: int = Field(default=2 * 1024 * 1024 * 1024, ge=1024)
    runtime_log_max_bytes: int = Field(default=16 * 1024 * 1024, ge=1024)
    log_segment_bytes: int = Field(default=8 * 1024 * 1024, ge=1024)
    log_segment_max_age_seconds: int = Field(default=86400, ge=60, le=7 * 86400)
    log_retention_days: int = Field(default=7, ge=1, le=3650)
    log_otlp_timeout_seconds: float = Field(default=2, ge=0.1, le=60)
    log_schema_strict: bool = False
    diagnostic_capture: Literal["off", "metadata", "payload"] = "off"
    diagnostic_dir: Path = Path("diagnostics")
    diagnostic_file_template: str = Field(default="{service}-{instance}-{session}.diagnostic.jsonl", min_length=1, max_length=180)
    diagnostic_capture_session: str = Field(default="", pattern=r"^$|^[A-Za-z0-9._-]{1,80}$")
    diagnostic_trace_id: str = Field(default="", pattern=r"^$|^[0-9a-f]{32}$")
    diagnostic_max_body_bytes: int = Field(default=256 * 1024, ge=0, le=16 * 1024 * 1024)
    diagnostic_max_bytes: int = Field(default=256 * 1024 * 1024, ge=1024)
    diagnostic_ttl_hours: int = Field(default=24, ge=1, le=168)
    api_bind_host: str = "127.0.0.1"
    api_bind_port: int = Field(default=24767, ge=1024, le=65535)
    database_url: str = "sqlite+aiosqlite:///.data/platform.db"
    namespace: str = Field(default="sandbox-harness-platform-parallel-ali", pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    backend: Literal["opensandbox", "aliyun", "fake"] = "opensandbox"
    job_allocation_dispatcher_enabled: bool = False
    allocation_lease_seconds: float = Field(default=30,ge=3,le=300)
    allocation_max_overlaps: int = Field(default=1,ge=0,le=256,
        description="Concurrent replacement Jobs allowed to overlap unresolved previous allocations per namespace and provider.")
    allocation_recovery_seconds: float = Field(default=90,ge=10,le=900)
    allocation_provision_ttl_seconds: int = Field(default=300,ge=60,le=3600)
    provider_circuit_failure_threshold: int = Field(default=3,ge=1,le=100)
    provider_circuit_open_seconds: int = Field(default=30,ge=1,le=3600)
    provider_circuit_probe_seconds: int = Field(default=15,ge=1,le=300)
    opensandbox_url: str = "http://127.0.0.1:28090"
    opensandbox_api_key: str = ""
    aliyun_sandbox_api_url: str = "https://api.cn-shanghai.sandbox.aliyuncs.com"
    aliyun_sandbox_domain: str = "cn-shanghai.sandbox.aliyuncs.com"
    aliyun_sandbox_data_domain: str = Field(default="",
        pattern=r"^$|^[a-z0-9-]+-vpc\.sandbox\.aliyuncs\.com$")
    aliyun_sandbox_api_key: str = ""
    aliyun_openapi_access_key_id:str=""
    aliyun_openapi_access_key_secret:str=""
    aliyun_openapi_security_token:str=""
    aliyun_sandbox_request_timeout_seconds: float = Field(default=60, ge=1, le=300)
    aliyun_sandbox_gateway_url:str=""
    aliyun_sandbox_proxy_url:str=""
    persistent_workspace_enabled:bool=False
    persistent_workspace_policy_path:Path=Path(
        ".data/config/persistent-workspace-policy.yaml")
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_prefix: str = "sandbox-harness-platform-parallel-ali:"
    job_catalog_path: Path = Path("deploy/job-catalog.example.json")
    job_catalog_digest: str = Field(default="", pattern=r"^$|^[0-9a-f]{64}$")
    profile_catalog_path: Path = Path("deploy/profile-catalog.example.json")
    profile_catalog_digest: str = Field(default="", pattern=r"^$|^[0-9a-f]{64}$")
    object_backend: Literal["local", "s3"] = "local"
    object_endpoint: str = ""
    browser_transfer_enabled: bool = Field(default=False, description="允许浏览器分片上传和临时公开下载副本，限明确允许持链接访问的 BOSS 部署。")
    browser_transfer_ttl_seconds: int = Field(default=86400,ge=600,le=604800,description="未完成分片和公开下载副本保留秒数，后台每十分钟清理。")
    browser_part_mib: int = Field(default=8,ge=5,le=32,description="浏览器分片大小（MiB），代理回退使用相同分片。")
    browser_download_global_concurrency: int = Field(default=16,ge=1,description="所有 API 实例共享的文件下载及预览请求并发预算。")
    object_bucket: str = ""
    object_prefix: str = "sandbox-harness-platform-parallel-ali/"
    object_region: str = "updream"
    object_gc_enabled: bool = True
    object_gc_dry_run: bool = True
    object_gc_grace_seconds: int = Field(default=30*86400,ge=60,le=365*86400)
    object_gc_interval_seconds: int = Field(default=3600,ge=60,le=86400)
    object_public_endpoint: str = "https://boss-shjd.biliapi.net"
    media_reference_prefix: str = "aniforge"
    ark_control_endpoint: str = "https://ark.cn-beijing.volcengineapi.com"
    ark_access_key: str = ""
    ark_secret_key: str = ""
    ark_project_name: str = "default"
    ark_asset_group_id: str = ""
    ark_asset_group_type: str = "AIGC"
    ark_asset_poll_seconds: float = Field(default=2, ge=0.1, le=30)
    ark_asset_max_wait_seconds: int = Field(default=900, ge=5, le=3600)
    gateway_url: str = "http://172.31.0.1:29882"
    gateway_bind_host: str = "172.31.0.1"
    gateway_bind_port: int = Field(default=29882, ge=1024, le=65535)
    gateway_proxy_port: int = Field(default=29883, ge=1024, le=65535)
    public_proxy_allowlist: list[str] = Field(default_factory=list)
    public_proxy_denylist: list[str] = Field(default_factory=list)
    gateway_signing_key: str = Field(default="development-only-change-me", min_length=16)
    gateway_signing_key_id: str = Field(default="current",
        pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    gateway_previous_signing_key: str = ""
    gateway_previous_signing_key_id: str = Field(default="previous",
        pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    gateway_control_key: str = Field(default="development-control-change-me", min_length=16)
    session_signing_key: str = Field(default="development-session-change-me", min_length=16)
    auth_session_ttl_seconds: int = Field(default=30 * 86400, ge=300, le=365 * 86400)
    gateway_model_start_timeout_seconds: float = Field(default=120, ge=5, le=600)
    gateway_model_total_timeout_seconds: float = Field(default=1200, ge=10, le=7200,
        description="单次模型上游请求总时限（秒），受授权剩余时间限制，心跳不续期")
    gateway_model_idle_timeout_seconds: float = Field(default=300, ge=10, le=1800)
    stream_live_publish_seconds: float = Field(default=.1, ge=.05, le=5)
    stream_persist_seconds: float = Field(default=5, ge=.5, le=60)
    runtime_model_start_timeout_seconds: float = Field(default=150, ge=10, le=900)
    runtime_event_idle_timeout_seconds: float = Field(default=900, ge=60, le=3600)
    runtime_metrics_enabled: bool = False
    runtime_stderr_log_max_bytes: int = Field(default=1024,le=1024*1024)
    runtime_stream_reattach_attempts: int = Field(default=8, ge=2, le=12)
    runtime_stream_reattach_max_delay_seconds: float = Field(default=4, ge=0.1, le=10)
    runtime_request_retry_attempts: int = Field(default=6, ge=1, le=10)
    runtime_request_retry_initial_delay_seconds: float = Field(default=1, ge=0.1, le=60)
    runtime_request_retry_backoff_multiplier: float = Field(default=2, ge=1, le=4)
    runtime_request_retry_max_delay_seconds: float = Field(default=10, ge=0.1, le=300)
    runtime_checkpoint_upload_concurrency: int = Field(default=4, ge=1, le=16)
    runtime_checkpoint_download_concurrency: int = Field(default=4, ge=1, le=16)
    runtime_checkpoint_download_timeout_seconds: int = Field(default=900, ge=60, le=7200)
    runtime_project_file_concurrency: int = Field(default=2, ge=1, le=4)
    runtime_projectfs_enabled:bool=True
    runtime_projectfs_cache_max_bytes:int=Field(default=4*1024*1024*1024,
        ge=64*1024*1024,le=64*1024*1024*1024)
    runtime_projectfs_fetch_timeout_seconds:int=Field(default=300,ge=10,le=3600)
    runtime_projectfs_mount_timeout_seconds:int=Field(default=10,ge=1,le=120)
    runtime_projectfs_fetch_concurrency:int=Field(default=4,ge=1,le=16)
    runtime_projectfs_fetch_chunk_bytes:int=Field(default=8*1024*1024,
        ge=1024*1024,le=64*1024*1024)
    runtime_projectfs_eager_fallback_enabled:bool=True
    runtime_bundle_dir: Path = Path(".data/runtime-bundles")
    runtime_bundle_digest: str = Field(default="", pattern=r"^$|^[0-9a-f]{64}$")
    runtime_code_bundle_dir: Path = Path(".data/runtime-code-bundles")
    runtime_code_bundle_digest: str = Field(default="", pattern=r"^$|^[0-9a-f]{64}$")

    @property
    def public_proxy_url(self) -> str:
        return f"http://{self.gateway_bind_host}:{self.gateway_proxy_port}"
    runtime_image_codex: str = ""
    runtime_image_claude: str = ""
    runtime_image_deepseek: str = ""
    warm_pool_codex: int = Field(default=2, ge=0, le=32)
    warm_pool_claude: int = Field(default=2, ge=0, le=32)
    warm_pool_deepseek: int = Field(default=1, ge=0, le=32)
    max_sandboxes: int = Field(default=13, ge=1, le=128)
    primary_sandbox_reconcile_seconds: float = Field(default=5, ge=1, le=60,
        description="Delay between read-only Primary sandbox creation checks, in seconds.")
    primary_sandbox_provision_ttl_seconds: int = Field(default=120, ge=60, le=3600,
        description="Maximum initial Primary sandbox lifetime before handle persistence and renewal, in seconds.")
    primary_sandbox_allocation_timeout_seconds: float = Field(default=60, ge=1, le=900)
    sandbox_cleanup_retry_seconds:float=Field(default=1,ge=.1,le=60)
    session_keepalive_seconds: int = Field(default=900, ge=0, le=3600)
    sandbox_control_ttl_seconds: int = Field(default=3000, ge=300, le=86400)
    sandbox_port_grant_ttl_seconds: int = Field(default=3000, ge=60, le=86400)
    sandbox_expiry_safety_seconds:int=Field(default=300,ge=30,le=3600)
    aliyun_session_keepalive_seconds: int | None = Field(default=None, ge=0, le=3600)
    aliyun_sandbox_control_ttl_seconds: int | None = Field(default=None, ge=300, le=86400)
    aliyun_sandbox_port_grant_ttl_seconds: int | None = Field(default=None, ge=60, le=86400)
    aliyun_sandbox_expiry_safety_seconds:int|None=Field(default=None,ge=30,le=3600)
    aliyun_sandbox_timeout_seconds: int | None = Field(default=None, ge=60, le=86400)
    aliyun_sandbox_renew_interval_seconds: int | None = Field(default=None, ge=1, le=43200)
    aliyun_sandbox_renew_before_expiry_seconds: int | None = Field(default=None, ge=2, le=86399)
    opensandbox_session_keepalive_seconds: int | None = Field(default=None, ge=0, le=3600)
    opensandbox_sandbox_control_ttl_seconds: int | None = Field(default=None, ge=300, le=86400)
    opensandbox_sandbox_port_grant_ttl_seconds: int | None = Field(default=None, ge=60, le=86400)
    opensandbox_sandbox_expiry_safety_seconds:int|None=Field(default=None,ge=30,le=3600)
    opensandbox_sandbox_timeout_seconds: int | None = Field(default=None, ge=60, le=86400)
    opensandbox_sandbox_renew_interval_seconds: int | None = Field(default=None, ge=1, le=43200)
    opensandbox_sandbox_renew_before_expiry_seconds: int | None = Field(default=None, ge=2, le=86399)
    sandbox_terminal_ticket_seconds: int = Field(default=60, ge=10, le=300)
    sandbox_inspect_max_file_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=16 * 1024 * 1024)
    sandbox_timeout_seconds: int = Field(default=3600, ge=60, le=86400)
    sandbox_renew_interval_seconds: int | None = Field(default=None, ge=1, le=43200)
    sandbox_renew_before_expiry_seconds: int | None = Field(default=None, ge=2, le=86399)
    sandbox_username: str = Field(default="updream", pattern=r"^[a-z_][a-z0-9_-]{1,31}$")
    turn_lease_seconds: int = Field(default=30, ge=10, le=300)
    turn_heartbeat_seconds: int = Field(default=10, ge=2, le=60)
    recovery_scan_seconds: int = Field(default=15, ge=5, le=300)
    job_claim_poll_seconds: float = Field(default=15, ge=1, le=300)
    job_status_poll_seconds: float = Field(default=1, ge=0.1, le=60)
    job_allocation_poll_seconds: float = Field(default=1, ge=0.1, le=60)
    orphan_reaper_seconds: int = Field(default=60, ge=15, le=3600)
    platform_leader_lease_seconds: int = Field(default=30, ge=6, le=300)
    max_attachment_count: int = Field(default=64,ge=1,le=64,
        description="每次消息、追加输入或独立任务允许的附件数，不能超过 Runtime 协议上限 64。")
    max_attachment_bytes: int = Field(default=512 * 1024 * 1024, ge=1)
    max_artifact_bytes: int = Field(default=2 * 1024 * 1024 * 1024, ge=1)
    max_checkpoint_bytes: int = Field(default=4 * 1024 * 1024 * 1024, ge=1)
    capability_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    capability_request_limit: int = Field(default=200, ge=1, le=10000)
    capability_public_request_limit: int = Field(default=5000, ge=1, le=100000)
    model_token_budget: int = Field(default=20_000_000, ge=1)
    model_default_output_tokens: dict[
        Annotated[str, Field(pattern=r"^(codex|claude|deepseek)/[^\s]+$", max_length=256)],
        Annotated[int, Field(strict=True, ge=1, le=262144)],
    ] = Field(default_factory=dict, max_length=256,
        description="按 harness/model 精确匹配的单次生成默认输出 token 数。仅在请求未指定输出上限时使用，未配置的路由默认 8192，实际预留受剩余预算约束。")
    model_input_calibration_routes: list[str] = Field(
        default_factory=lambda: ["claude/claude-opus-5-6", "codex/gpt-6.3-astra",
                                 "deepseek/deepseek-v4.1-flash"], max_length=256,
        description="允许按上次实际输入和新增内容预留的 harness/model 精确列表。空列表只记录对比。按模型验证后启用，任一请求不满足历史前缀检查时使用全量估算。")
    model_cache_read_budget_percent: int = Field(default=10,ge=0,le=100)
    model_cache_write_budget_percent: int = Field(default=125,ge=0,le=500)
    gateway_request_max_bytes: int = Field(default=16 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    gateway_model_request_max_bytes: int = Field(default=64 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    gateway_body_idle_timeout_seconds: float = Field(default=15, ge=1, le=120)
    gateway_body_total_timeout_seconds: float = Field(default=120, ge=5, le=600)
    public_proxy_request_max_bytes: int = Field(default=16 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    public_proxy_connect_timeout_seconds: float = Field(default=10, ge=1, le=60)
    public_proxy_body_idle_timeout_seconds: float = Field(default=15, ge=1, le=120)
    public_proxy_body_total_timeout_seconds: float = Field(default=120, ge=5, le=600)
    job_node_id: str = Field(default="local-sandbox",pattern=r"^[A-Za-z0-9._-]{1,160}$")
    job_node_cpu_limit: int = Field(default=8,ge=1,le=1024)
    job_node_memory_mb_limit: int = Field(default=32768,ge=128)
    job_node_heartbeat_seconds: float = Field(default=10,ge=1,le=60)
    job_worker_concurrency: int = Field(default=8,ge=1,le=128)
    job_owner_concurrency: int = Field(default=4,ge=1,le=128)
    turn_owner_concurrency: int = Field(default=3,ge=1,le=128,
        description="同一账号可并行执行的主会话数，默认 3。单个会话仍串行，子任务并发由 JOB_OWNER_CONCURRENCY 控制。")
    turn_global_concurrency: int = Field(default=8, ge=1, le=128)
    turn_priority_levels: int = Field(default=3, ge=1, le=32)
    turn_priority_max_wait_seconds: int = Field(default=120, ge=1, le=86400)
    job_recovery_concurrency: int = Field(default=1,ge=1,le=128)
    job_lease_seconds: int = Field(default=60,ge=15,le=600)
    controlled_runtime_root: Path = Path(
        "/data/wujing02/sandbox-harness-platform-parallel-ali/.data/controlled-runtime")
    controlled_runtime_digest: str = Field(default="",pattern=r"^$|^[0-9a-f]{64}$")
    controlled_node_id: str = Field(default="local-controlled",pattern=r"^[A-Za-z0-9._-]{1,160}$")
    controlled_worker_concurrency: int = Field(default=2,ge=1,le=16)
    controlled_node_cpu_limit: int = Field(default=8,ge=1,le=128)
    controlled_node_memory_mb_limit: int = Field(default=65536,ge=4096)
    gpu_scheduler_url: str = "http://127.0.0.1:8913"
    gpu_scheduler_enabled: bool = False
    gpu_scheduler_bind_host: str = "127.0.0.1"
    gpu_scheduler_bind_port: int = Field(default=8913,ge=1,le=65535)
    gpu_scheduler_token: str = ""
    gpu_scheduler_node_id: str = Field(default="local-gpu-node",pattern=r"^[A-Za-z0-9._-]{1,160}$")
    gpu_scheduler_policy_path: Path = Path(
        "/data/wujing02/sandbox-harness-platform-parallel-ali/.data/config/gpu-scheduler-policy.yaml")
    image_decompose_base_url: str = "http://127.0.0.1:8912"
    upstream_codex: str = ""
    upstream_claude: str = ""
    upstream_deepseek: str = ""
    upstream_image: str = ""
    upstream_video: str = ""
    upstream_audio: str = ""
    dashscope_video_create_url: str = "https://bashscope.bilibili.co/api/v1/services/aigc/video-generation/video-synthesis"
    dashscope_video_task_url: str = "https://bashscope.bilibili.co/api/v1/tasks"
    tripo_base_url: str = "https://openapi.tripo3d.com/v3"
    tripo_api_key: str = ""
    tripo_worker_concurrency: int = Field(default=2, ge=1, le=5)
    tripo_poll_seconds: float = Field(default=2, ge=1, le=30)
    tripo_submit_max_retries: int = Field(default=5, ge=0, le=10)
    tripo_task_timeout_seconds: int = Field(default=1800, ge=60, le=7200)
    tripo_max_output_bytes: int = Field(default=512 * 1024 * 1024, ge=1024 * 1024)
    media_catalog_json: str = ""
    pixverse_base_url: str = "https://app-api.pixverseai.cn"
    media_job_lease_seconds: int = Field(default=60, ge=10, le=600)
    provider_output_allowlist: list[str] = Field(default_factory=lambda:[
        "*.biliapi.net","*.volces.com","*.volccdn.com","*.aliyuncs.com",
        "*.dashscope.aliyuncs.com","*.minimax.io","*.minimaxi.com","*.hailuoai.com",
        "speechres.cdn.minimax.cn",
        "*.tripo3d.ai","*.tripo3d.com","media.pixverseai.cn"])
    media_draft_ttl_seconds: int = Field(default=24 * 3600, ge=600, le=7 * 86400)
    media_worker_concurrency: int = Field(default=6, ge=1, le=32)
    media_provider_global_inflight_limit: int = Field(default=30,ge=1,le=100000,
        description="Cluster-wide maximum admitted external media generation tasks in the Media database, including durable submission intents. UNKNOWN tasks, status queries and output collection do not consume these slots. Defaults to 30; lowering the limit retains accepted work and blocks new submissions until enough slots are released.")
    media_reconciliation_interval_seconds: int = Field(default=3600,ge=0,le=86400,
        description="Seconds between reconciliation queries for accepted media executions past their normal polling window; 0 disables automatic late reconciliation. Queries reuse the original Provider task ID and never resubmit generation.")
    audio_worker_concurrency: int = Field(default=6, ge=1, le=16)
    image_task_timeout_seconds: int = Field(default=300, ge=60, le=3600)
    audio_task_timeout_seconds: int = Field(default=2 * 3600, ge=600, le=24 * 3600)
    video_task_timeout_seconds: int = Field(default=2 * 3600, ge=600, le=24 * 3600)
    site_worker_concurrency: int = Field(default=2, ge=1, le=16)
    site_job_lease_seconds: int = Field(default=60, ge=10, le=600)
    site_job_max_attempts: int = Field(default=4, ge=1, le=20)
    site_job_retry_base_seconds: int = Field(default=5, ge=1, le=300)
    supervisor_retry_initial_seconds: float = Field(default=.5, ge=.01, le=30)
    supervisor_retry_max_seconds: float = Field(default=30, ge=.02, le=300)
    handoff_delivery_max_attempts: int = Field(default=8, ge=1, le=100)
    handoff_delivery_max_age_seconds: int = Field(default=900, ge=1, le=86400)
    site_draft_ttl_seconds: int = Field(default=24 * 3600, ge=600, le=7 * 86400)
    site_public_base_path: str = Field(default="/vela/sites",
        pattern=r"^/[A-Za-z0-9/_-]+$")
    web_dist_digest: str = Field(default="", pattern=r"^$|^[0-9a-f]{64}$")
    gateway_telemetry_fallback_capacity: int = Field(default=4096, ge=64, le=65536)
    reviewer_harness: str = Field(default="codex", pattern=r"^(codex|claude|deepseek)$")
    reviewer_model: str = Field(default="gpt-5.6", min_length=1, max_length=160)
    child_input_max_count: int = Field(default=100, ge=1, le=1000)
    child_input_max_total_bytes: int = Field(default=8 * 1024 * 1024 * 1024, ge=1)
    model_routes_json: str = ""
    harness_catalog_json: str = ""
    model_catalog_discovery: bool = True
    model_catalog_snapshot_path: Path | None = None
    model_catalog_refresh_seconds: int = Field(default=300, ge=30, le=86400)
    model_catalog_timeout_seconds: float = Field(default=10, ge=1, le=60)
    model_probe_enabled: bool = Field(default=False,
        description="是否定时发送真实推理请求探测大模型。默认关闭，仅同步模型目录并保留同一路由已确认的不可用状态。")
    model_probe_timeout_seconds: float = Field(default=20, ge=2, le=120)
    model_probe_unavailable_retry_seconds: int = Field(default=3600, ge=60, le=86400,
        description="Minimum seconds before retrying access denial or other unavailable model routes without an unsupported-model or missing-route diagnosis.")
    model_probe_unsupported_retry_seconds: int = Field(default=0, ge=0, le=86400,
        description="Minimum seconds between inference probes for unsupported models and missing routes. Zero stops periodic retries until inventory re-entry or route or credential change.")
    model_probe_failure_threshold: int = Field(default=3, ge=1, le=10)
    model_probe_recovery_threshold: int = Field(default=2, ge=1, le=10)
    model_probe_concurrency: int = Field(default=6, ge=1, le=32)
    model_catalog_max_models_per_harness: int = Field(default=30, ge=1, le=30)

    def image_for(self, harness: str) -> str:
        return {
            "codex": self.runtime_image_codex,
            "claude": self.runtime_image_claude,
            "deepseek": self.runtime_image_deepseek,
        }[harness]

    @property
    def handoff_options(self) -> dict[str, int]:
        return {
            "handoff_max_attempts": self.handoff_delivery_max_attempts,
            "handoff_max_age_seconds": self.handoff_delivery_max_age_seconds,
        }

    @property
    def gateway_previous_signing_keys(self) -> dict[str, str]:
        return ({self.gateway_previous_signing_key_id:self.gateway_previous_signing_key}
            if self.gateway_previous_signing_key else {})


_SANDBOX_DURATION_FIELDS = frozenset({
    "sandbox_timeout_seconds", "session_keepalive_seconds",
    "sandbox_control_ttl_seconds", "sandbox_port_grant_ttl_seconds",
    "sandbox_expiry_safety_seconds",
    "sandbox_renew_interval_seconds", "sandbox_renew_before_expiry_seconds",
})


def sandbox_duration(settings: Settings, provider: str, field: str) -> int:
    """Resolve a provider override while preserving the shared configuration default."""
    if field not in _SANDBOX_DURATION_FIELDS:
        raise ValueError("sandbox_duration_field_invalid")
    override = getattr(settings, f"{provider}_{field}", None)
    if override is not None:
        return override
    shared = getattr(settings, field)
    if shared is not None:
        return shared
    ttl = sandbox_duration(settings, provider, "sandbox_timeout_seconds")
    if field == "sandbox_renew_interval_seconds":
        return max(1, min(300, ttl // 4))
    if field == "sandbox_renew_before_expiry_seconds":
        return max(2, ttl // 2)
    raise ValueError("sandbox_duration_field_invalid")


def load_settings() -> Settings:
    value = Settings()
    validate_service_settings(value)
    value.data_root.mkdir(parents=True, exist_ok=True)
    return value


def load_persistent_workspace_policy(value:Settings):
    if not getattr(value,'persistent_workspace_enabled',False):return None
    path=getattr(value,'persistent_workspace_policy_path',Path(''))
    if not path.is_file():
        raise ValueError("persistent_workspace_policy_unavailable")
    from sandbox_harness.common.contracts.persistent_workspace import (
        PersistentWorkspacePolicy)
    policy,_=PersistentWorkspacePolicy.load(path)
    if not policy.enabled:
        raise ValueError("persistent_workspace_policy_disabled")
    return policy


def validate_service_settings(value: Settings) -> None:
    load_persistent_workspace_policy(value)
    if value.task_projection_global_concurrency < value.task_projection_processes:
        raise ValueError("task_projection_concurrency_invalid")
    if value.task_status_terminal_ttl_seconds < value.task_projection_terminal_ttl_seconds:
        raise ValueError("task_status_terminal_ttl_invalid")
    if value.service_instance_index >= value.service_instance_count:
        raise ValueError("service_instance_index_invalid")
    if (value.object_gc_enabled and value.object_gc_grace_seconds
            < value.task_retention_artifact_days*86400):
        raise ValueError("task_artifact_retention_invalid")
    for global_limit in (value.api_read_global_concurrency,
            value.api_task_create_global_concurrency,value.api_control_global_concurrency,
            value.api_upload_global_concurrency,value.api_debug_global_concurrency):
        if global_limit < value.service_instance_count:
            raise ValueError("service_instance_concurrency_invalid")
    for minimum,maximum in (
            (value.task_poll_running_min_milliseconds,value.task_poll_running_max_milliseconds),
            (value.task_poll_queued_min_milliseconds,value.task_poll_queued_max_milliseconds),
            (value.task_poll_waiting_min_milliseconds,value.task_poll_waiting_max_milliseconds),
            (value.task_poll_hidden_min_milliseconds,value.task_poll_hidden_max_milliseconds),
            (value.task_poll_list_min_milliseconds,value.task_poll_list_max_milliseconds),
            (value.task_debug_poll_min_milliseconds,value.task_debug_poll_max_milliseconds)):
        if minimum > maximum:raise ValueError("task_poll_interval_invalid")
    import re
    for appid, client in value.internal_task_clients.items():
        appkey=client.get("appkey","");network=client.get("network_access","restricted")
        maximum=client.get("max_priority",value.turn_priority_levels)
        if (not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", appid)
                or set(client) - {"appkey", "network_access", "max_priority"}
                or not isinstance(appkey,str) or len(appkey)<32
                or network not in {"restricted","public"}
                or type(maximum) is not int or not 1<=maximum<=value.turn_priority_levels):
            raise ValueError("internal_task_client_invalid")
    for provider in ("fake", "aliyun", "opensandbox"):
        ttl = sandbox_duration(value, provider, "sandbox_timeout_seconds")
        interval = sandbox_duration(value, provider, "sandbox_renew_interval_seconds")
        threshold = sandbox_duration(value, provider, "sandbox_renew_before_expiry_seconds")
        safety=sandbox_duration(value,provider,"sandbox_expiry_safety_seconds")
        keepalive=sandbox_duration(value,provider,"session_keepalive_seconds")
        control=sandbox_duration(value,provider,"sandbox_control_ttl_seconds")
        port_grant=sandbox_duration(value,provider,"sandbox_port_grant_ttl_seconds")
        if not 0 < interval < threshold < ttl:
            raise ValueError("sandbox_renew_timing_invalid")
        if not interval<=safety<threshold:
            raise ValueError("sandbox_expiry_safety_invalid")
        if keepalive+safety>ttl:
            raise ValueError("sandbox_keepalive_timing_invalid")
        if control+safety>ttl:
            raise ValueError("sandbox_control_timing_invalid")
        if port_grant>control or port_grant+safety>ttl:
            raise ValueError("sandbox_port_grant_timing_invalid")
        if value.sandbox_cleanup_retry_seconds>=safety:
            raise ValueError("sandbox_cleanup_retry_timing_invalid")
        if value.sandbox_terminal_ticket_seconds>=control:
            raise ValueError("sandbox_terminal_ticket_timing_invalid")
    if not value.turn_heartbeat_seconds<value.turn_lease_seconds:
        raise ValueError("turn_lease_timing_invalid")
    if not value.job_node_heartbeat_seconds<value.job_lease_seconds:
        raise ValueError("job_lease_timing_invalid")
    if not (value.allocation_lease_seconds<value.allocation_recovery_seconds
            <value.allocation_provision_ttl_seconds):
        raise ValueError("allocation_recovery_timing_invalid")
    if value.gateway_previous_signing_key and len(value.gateway_previous_signing_key)<16:
        raise ValueError("Previous gateway signing key is too short")
    if (value.gateway_previous_signing_key
            and value.gateway_previous_signing_key_id==value.gateway_signing_key_id):
        raise ValueError("Gateway signing key ids must be distinct")
    if (value.deployment_environment=="production" and value.backend!="fake"
            and not value.gateway_url.startswith("https://")):
        raise ValueError("Production Sandbox Gateway URL must use HTTPS")
    if value.backend != "fake":
        configured = (value.gateway_signing_key, value.gateway_control_key, value.session_signing_key)
        if any(secret in DEVELOPMENT_SECRETS for secret in configured):
            raise ValueError("Production sandbox deployment requires explicit signing and control secrets")
        if not value.runtime_bundle_digest:
            raise ValueError("Production sandbox deployment requires a frozen Runtime Bundle digest")
        if not value.runtime_code_bundle_digest:
            raise ValueError("Production sandbox deployment requires a frozen Runtime Code Bundle digest")
        if not value.job_catalog_digest or not value.profile_catalog_digest:
            raise ValueError("Production sandbox deployment requires frozen Job and Profile Catalog digests")
        if value.gpu_scheduler_enabled and (len(value.gpu_scheduler_token)<32
                or not value.gpu_scheduler_policy_path.is_file()):
            raise ValueError("Production deployment requires GPU Scheduler configuration")
        bundle = value.runtime_bundle_dir / (value.runtime_bundle_digest + ".tar")
        code_bundle = value.runtime_code_bundle_dir / (value.runtime_code_bundle_digest + ".tar")
        if not bundle.is_file():
            raise ValueError("Configured Runtime Bundle is unavailable")
        if not code_bundle.is_file():
            raise ValueError("Configured Runtime Code Bundle is unavailable")
