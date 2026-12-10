"""Shared PostgreSQL DDL conventions for every authoritative metadata set."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime,timezone

from sqlalchemy import (CheckConstraint, ColumnDefault, DateTime, DefaultClause, Index,
                        PrimaryKeyConstraint, Text, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeDecorator


class CanonicalJSONString(TypeDecorator):
    """JSONB on PostgreSQL and canonical JSON text at the application boundary."""
    impl=Text
    cache_ok=True

    class comparator_factory(TypeDecorator.Comparator):
        def like(self,other,escape=None):
            return self.expr.cast(Text).like(other,escape=escape)
        def ilike(self,other,escape=None):
            return self.expr.cast(Text).ilike(other,escape=escape)

    def load_dialect_impl(self,dialect):
        return dialect.type_descriptor(JSONB() if dialect.name=="postgresql" else Text())

    def process_bind_param(self,value,dialect):
        if value is None:return None
        parsed=("" if value=="" else json.loads(value)) if isinstance(value,str) else value
        return parsed if dialect.name=="postgresql" else json.dumps(
            parsed,ensure_ascii=True,sort_keys=True,separators=(",",":"),default=str)

    def process_result_value(self,value,dialect):
        if value is None:return None
        if value=="":return ""
        parsed=json.loads(value) if isinstance(value,str) else value
        if parsed=="":return ""
        return json.dumps(parsed,ensure_ascii=True,sort_keys=True,separators=(",",":"),default=str)


TABLE_PURPOSES={
    "threads":"用户会话及其当前执行指针", "turns":"会话中的串行执行轮次",
    "internal_tasks":"B端独立任务权威状态", "task_projection_dirty":"任务投影待计算队列",
    "jobs":"通用异步任务权威状态", "job_attempts":"任务执行尝试及外部接受身份",
    "media_drafts":"待用户确认的媒体生成草稿", "media_jobs":"媒体Provider任务权威状态",
    "site_drafts":"待用户确认的站点发布草稿", "site_deploy_jobs":"站点部署任务",
    "domain_outbox":"跨权威域有序待投递命令", "domain_inbox":"跨权威域幂等消费回执",
    "domain_lifecycles":"跨权威域生命周期决策", "sandbox_ownership":"沙箱资源持久所有权",
    "gpu_nodes":"GPU节点资源清单", "gpu_reservations":"GPU资源围栏租约",
    "schema_migrations":"数据库结构迁移历史", "gpu_schema_migrations":"GPU数据库结构迁移历史",
    "uploads":"用户上传对象的所有权记录", "project_files":"托管项目文件不可变版本",
    "artifacts":"Turn交付制品记录", "usage_ledger":"幂等追加的资源使用记录",
}

COMMON_COLUMN_COMMENTS={
    "id":"稳定记录标识", "owner_id":"资源所属用户标识", "thread_id":"所属Thread标识",
    "turn_id":"所属Turn标识", "job_id":"所属Job标识", "group_id":"所属JobGroup标识",
    "state":"状态机当前状态", "status":"当前处理状态", "phase":"当前处理阶段",
    "kind":"记录类型", "type":"记录类型", "generation":"写入围栏代次",
    "created_at":"记录创建时间", "updated_at":"记录最后更新时间",
    "finished_at":"处理完成时间", "expires_at":"有效期截止时间",
    "idempotency_key":"调用方幂等键", "sha256":"内容SHA-256摘要",
    "size":"内容字节数", "mime":"内容MIME类型", "object_ref":"对象存储不可变引用",
    "error_code":"稳定错误码", "error_detail":"内部错误详情",
    "request_digest":"冻结请求摘要", "traceparent":"W3C链路上下文",
}

REDUNDANT_INDEXES={
    ("child_job_continuations",("group_id",)),
    ("gpu_reservations",("idempotency_key",)),
    ("job_outbox",("group_id",)),
    ("media_jobs",("draft_id",)),
    ("site_deploy_jobs",("draft_id",)),
}

ADDITIONAL_INDEXES={
    "internal_tasks":(("idx_internal_tasks_retention",("projected_status","finished_at","id")),),
    "domain_outbox":(("idx_domain_outbox_delivery",("target","state","next_attempt_at","created_at")),),
}

CHECK_VALUES={
    ("internal_tasks","projected_status"):("QUEUED","RUNNING","PAUSING","PAUSED","RESUMING",
        "ACTION_REQUIRED","CANCELLING","SUCCEEDED","FAILED","CANCELLED"),
    ("turns","state"):("QUEUED","RESTORING","STARTING","RUNNING","DRAINING_INPUTS",
        "AWAITING_USER","CHECKPOINTING","WAITING_USER","CLEANING","COMPLETED","FAILED",
        "CANCELLED","PAUSED"),
    ("jobs","state"):("CREATED","QUEUED","RUNNING","WAITING_EXTERNAL","PAUSING","PAUSED",
        "CANCELLING","SUCCEEDED","FAILED","CANCELLED","BLOCKED","UNKNOWN"),
    ("jobs","kind"):("harness","provider","operation","site","document"),
    ("media_jobs","status"):("created","submitted","running",
        "cancel_requested","succeeded","failed","cancelled","unknown"),
    ("media_jobs","kind"):("image","video","audio","model3d"),
    ("gpu_reservations","state"):("reserved","running","released"),
    ("checkpoint_versions","state"):("STAGING","VERIFIED","ACTIVE","SUPERSEDED","INVALID"),
    ("thread_controls","state"):("RUNNING","PAUSING","PAUSED","RESUMING"),
    ("pause_participants","state"):("REQUESTED","QUIESCED","CHECKPOINTED","PAUSED","RESUMED","FAILED"),
    ("events","kind"):("item.updated","text_delta","step_started","step_progress","step_finished","tool_started","tool_output","tool_finished","artifact_created","warning","error","waiting_user","done","state","public_activity"),
    ("items","type"):("user_message","agent_message","reasoning","plan","command","tool","file_change","artifact","approval","warning","error"),
    ("items","status"):("pending","in_progress","completed","failed","interrupted"),
    ("interactions","kind"):("approval","question"),
    ("interactions","status"):("pending","responding","responded","expired"),
    ("job_group_drafts","state"):("DRAFT","AWAITING_CONFIRMATION","REJECTED","EXPIRED","CONFIRMED"),
    ("job_groups","state"):("COMMITTED","RUNNING","TERMINAL","CONTINUED"),
    ("provider_circuits","state"):("closed","open","half_open"),
    ("account_registrations","state"):("waiting","committed","aborted","completed","refused"),
    ("domain_outbox","state"):("pending","waiting_dependency","acknowledged","failed"),
}

CHECK_EXPRESSIONS={
    "threads":(("priority IS NULL OR (priority >= 1 AND priority <= 32)","priority"),),
    "owner_admission":(("priority >= 1 AND priority <= 32","priority"),),
    "domain_streams":(("sequence >= 0","sequence"),),
    "domain_outbox":(("sequence >= 1","sequence"),("attempts >= 0","attempts")),
    "domain_inbox":(("sequence >= 1","sequence"),),
    "uploads":(("size >= 0","size"),),
    "artifacts":(("size >= 0","size"),),
    "project_files":(("version >= 1","version"),("size >= 0","size")),
    "turn_project_files":(("version >= 1","version"),("size >= 0","size")),
    "job_artifacts":(("position >= 0","position"),("size >= 0","size")),
}

# Mutable rows must have both audit timestamps. This registry is also the exact
# additive migration plan from the preceding schema digest.
MUTABLE_AUDIT_TIMESTAMP_ADDITIONS={
    "account_registrations":("updated_at",),
    "artifacts":("updated_at",),
    "auth_sessions":("updated_at",),
    "domain_barriers":("created_at","updated_at"),
    "domain_lifecycles":("created_at","updated_at"),
    "domain_outbox":("updated_at",),
    "domain_scopes":("created_at","updated_at"),
    "domain_streams":("created_at","updated_at"),
    "internal_task_webhooks":("created_at","updated_at"),
    "internal_tasks":("updated_at",),
    "job_artifacts":("updated_at",),
    "job_attempts":("created_at","updated_at"),
    "job_leases":("created_at",),
    "owner_admission":("created_at",),
    "platform_leaders":("created_at",),
    "provider_circuits":("created_at",),
    "resource_reservations":("updated_at",),
    "sandbox_port_grants":("updated_at",),
}

# Only append-only, immutable or schema-identity rows may omit the generic
# created_at/updated_at pair. Tests require this set to match metadata exactly.
TIMESTAMP_EXEMPTIONS={
    "authorization_snapshots":"immutable authorization snapshot",
    "budget_ledger":"append-only ledger",
    "domain_identity":"singleton schema identity",
    "domain_inbox":"append-only receipt",
    "events":"append-only ordered event",
    "external_task_principals":"immutable external identity mapping",
    "gpu_schema_identity":"singleton schema identity",
    "gpu_schema_migrations":"append-only GPU schema history",
    "internal_task_nonces":"immutable replay nonce deleted at expiry",
    "media_job_outputs":"immutable content-addressed output",
    "project_files":"immutable version row",
    "registration_intents":"immutable intent deleted after use or expiry",
    "sandbox_audit_events":"append-only audit event",
    "schema_migrations":"append-only domain schema history",
    "site_draft_files":"immutable draft file",
    "site_files":"immutable deployed version file",
    "site_versions":"immutable deployed version",
    "turn_order":"immutable queue position",
    "turn_project_files":"immutable frozen Turn snapshot",
    "uploads":"immutable upload ownership receipt",
    "usage_ledger":"append-only idempotent ledger",
}


def safe_identifier(value:str)->str:
    value=re.sub(r"[^a-z0-9_]","_",value.lower())
    if len(value)<=63:return value
    digest=hashlib.sha256(value.encode()).hexdigest()[:10]
    return value[:52]+"_"+digest


def _humanize(value:str)->str:
    return value.replace("_"," ")


def _audit_timestamp():
    return datetime.now(timezone.utc)


def _default_sql(value):
    if isinstance(value,bool):return text("TRUE" if value else "FALSE")
    if isinstance(value,(int,float)):return text(str(value))
    if isinstance(value,str):return text("'"+value.replace("'","''")+"'")
    return None


def _json_default_sql(value):
    parsed="" if value=="" else json.loads(value) if isinstance(value,str) else value
    encoded=json.dumps(parsed,ensure_ascii=True,sort_keys=True,separators=(",",":"),default=str)
    return text("'"+encoded.replace("'","''")+"'")


def apply_metadata_conventions(metadata)->None:
    """Mutate SQLAlchemy metadata idempotently before shape/DDL generation."""
    for table in metadata.tables.values():
        table.comment=table.comment or TABLE_PURPOSES.get(
            table.name,_humanize(table.name)+" 权威业务记录及生命周期状态")
        for column in table.columns:
            if column.name=="updated_at" and column.onupdate is None:
                column.onupdate=ColumnDefault(_audit_timestamp)
            if column.name.endswith("_json") and isinstance(column.type,Text):
                column.type=CanonicalJSONString()
                if column.server_default is not None:
                    column.server_default=DefaultClause(_json_default_sql(
                        str(column.server_default.arg)))
            column.comment=column.comment or COMMON_COLUMN_COMMENTS.get(
                column.name,f"{table.name} 中 {_humanize(column.name)} 的权威持久化值")
            if (not column.nullable and not column.primary_key and column.server_default is None):
                default=(text("CURRENT_TIMESTAMP") if isinstance(column.type,DateTime)
                    else _json_default_sql(column.default.arg)
                    if isinstance(column.type,CanonicalJSONString) and column.default is not None
                    and column.default.is_scalar else _default_sql(column.default.arg)
                    if column.default is not None and column.default.is_scalar else None)
                if default is not None:column.server_default=DefaultClause(default)
        for constraint in list(table.constraints):
            columns="_".join(column.name for column in getattr(constraint,"columns",()))
            if isinstance(constraint,PrimaryKeyConstraint) and not constraint.name:
                constraint.name=safe_identifier("pk_"+table.name)
            elif isinstance(constraint,UniqueConstraint) and not constraint.name:
                constraint.name=safe_identifier("uk_"+table.name+"_"+columns)
        for index in list(table.indexes):
            columns=tuple(column.name for column in index.columns)
            if (table.name,columns) in REDUNDANT_INDEXES and not index.unique:
                table.indexes.discard(index);continue
            if index.name and index.name.startswith("ix_"):
                index.name=safe_identifier("idx_"+index.name[3:])
        existing_checks={constraint.name for constraint in table.constraints
            if isinstance(constraint,CheckConstraint)}
        for (table_name,column_name),values in CHECK_VALUES.items():
            if table_name!=table.name or column_name not in table.c:continue
            name=safe_identifier("ck_"+table.name+"_"+column_name)
            if name not in existing_checks:
                constraint=CheckConstraint(table.c[column_name].in_(values),name=name)
                constraint.ddl_if(dialect="postgresql")
                table.append_constraint(constraint)
        for expression,suffix in CHECK_EXPRESSIONS.get(table.name,()):
            name=safe_identifier("ck_"+table.name+"_"+suffix)
            if name not in existing_checks:
                constraint=CheckConstraint(expression,name=name)
                constraint.ddl_if(dialect="postgresql");table.append_constraint(constraint)
        existing_indexes={index.name for index in table.indexes}
        for name,columns in ADDITIONAL_INDEXES.get(table.name,()):
            if name not in existing_indexes:
                Index(name,*(table.c[column] for column in columns))
