"""Restricted repository surface for the API service."""
from __future__ import annotations

from sandbox_harness.common.contracts.domain import TurnView
from .accounts import AccountsRepository
from .core import CoreRepository
from .cross_domain import CrossDomainCommands
from .media_repository import MediaRepository
from .site_repository import SiteRepository
from .lifecycle import LifecycleProposal
from .models import canonical_digest


ACCOUNT_METHODS = frozenset({
    "create_auth_session", "delete_auth_session", "get_user", "get_user_avatar",
    "get_user_by_username", "guest_owner_available", "rehash_password",
    "registration_replay_user", "resolve_auth_session", "set_user_avatar",
    "update_account", "update_password", "update_username",
})

MEDIA_METHODS = frozenset({
    "cancel_media_batch", "cancel_media_draft", "claim_media_batches",
    "confirm_media_batch", "confirm_media_draft", "create_media_reference_upload",
    "ensure_media_reference_asset", "finish_media_batch", "finish_media_reference_upload",
    "get_media_draft", "get_media_draft_snapshot", "get_media_job",
    "get_media_reference_upload", "list_media_drafts", "list_media_drafts_for_turn",
    "list_media_jobs", "media_batch_status", "media_batch_states", "media_continuation_group", "request_media_cancel",
    "request_media_refresh", "update_media_draft",
})

SITE_METHODS = frozenset({
    "activate_site_version", "cancel_site_draft", "confirm_site_draft",
    "get_site_draft_file", "get_site_job", "list_site_drafts", "list_site_jobs",
    "list_site_projects", "public_site_file", "retry_site_job", "site_draft_by_bundle",
    "unpublish_site",
})


class QueuedTurnView(TurnView):
    """Browser-only hints, derived on read rather than persisted in the Turn."""
    queue_reason: str
    queue_owner_limit: int


class ApiRepositories:
    def __init__(self, accounts: AccountsRepository, core: CoreRepository,
                 media: MediaRepository, sites: SiteRepository):
        self.accounts, self.core, self.media, self.sites = accounts, core, media, sites
        self.commands = CrossDomainCommands(core, media, sites)
        self.admission_limits = None

    @property
    def events(self):
        return self.core.events

    def __getattr__(self, name):
        if name in ACCOUNT_METHODS:
            return getattr(self.accounts, name)
        if name in MEDIA_METHODS:
            return getattr(self.media, name)
        if name in SITE_METHODS:
            return getattr(self.sites, name)
        if not name.startswith("_") and hasattr(type(self.core), name):
            return getattr(self.core, name)
        raise AttributeError(name)

    async def initialize(self):
        for repository in (self.accounts, self.core, self.media, self.sites):
            await repository.initialize()

    async def close(self):
        for repository in reversed((self.accounts, self.core, self.media, self.sites)):
            await repository.close()

    async def healthcheck(self):
        return all([
            await self.accounts.healthcheck(), await self.core.healthcheck(),
            await self.media.healthcheck(), await self.sites.healthcheck(),
        ])

    async def list_thread_summaries(self, owner_id, *, archived=False):
        threads = await self.core.list_thread_summaries(owner_id, archived=archived)
        deletions = await self.core.committing_thread_deletions(owner_id)
        tasks = await self.core.internal_task_ids(owner_id)
        return [thread for thread in threads if thread["id"] not in deletions and thread["id"] not in tasks]

    async def get_visible_thread(self, thread_id, owner_id):
        thread = await self.core.get_thread(thread_id, owner_id)
        if thread and not await self.core.committing_thread_deletions(owner_id, thread_id=thread_id):
            return thread
        return None

    async def create_media_draft(self, *args, **kwargs):
        return await self.commands.create_media_draft(*args, **kwargs)

    async def seal_media_batch(self, *args, **kwargs):
        return await self.commands.seal_media_batch(*args, **kwargs)

    async def create_site_draft(self, *args, **kwargs):
        return await self.commands.create_site_draft(*args, **kwargs)

    async def promote_media_job_for_thread(self, *args, **kwargs):
        return await self.commands.promote_media_job_for_thread(*args, **kwargs)

    async def relay_pending(self, limit=100):
        return await self.commands.relay_pending(limit)

    @staticmethod
    def execution_stage(turn,jobs,media,sites):
        if turn.state.value in {"FAILED","PAUSED"}:return "blocked"
        if turn.state.value=="CANCELLED":return "cancelled"
        if turn.state.value=="COMPLETED":return "completed"
        if turn.recovery_generation>1:return "recovery"
        if turn.state.value=="QUEUED":return "queued"
        if turn.state.value=="RESTORING":return "sandbox_wait"
        if turn.state.value=="STARTING":return "environment_restore"
        if turn.state.value in {"CHECKPOINTING","CLEANING"}:return "collection"
        media_rows=[value for value in media if value.turn_id==turn.id]
        site_rows=[value for value in sites if value.turn_id==turn.id]
        job_rows=[value for value in jobs if value.origin_turn_id==turn.id]
        if any(value.phase.startswith(("download","object_store","provider_output"))
                or value.phase in {"response_received","object_staged"} for value in media_rows):
            return "collection"
        if any(value.phase in {"uploading","activating","verifying_files"} for value in site_rows):
            return "collection"
        if any(value.status in {"submitted","running","unknown"} for value in media_rows):
            return "provider"
        if any(value.state in {"WAITING_EXTERNAL","CANCELLING"}
                or value.kind=="provider" and value.state=="RUNNING"
                for value in job_rows):return "provider"
        return "harness"

    async def project_turn_stages(self,thread_id,owner_id,*,turns=None):
        if turns is None:turns=await self.core.list_turns(thread_id,owner_id)
        # Fixed stages need no Job, Media or Sites scans. Load dynamic inputs
        # only if execution_stage can use them for at least one Turn.
        stages = [self.execution_stage(t, (), (), ()) for t in turns]
        dynamic=[t.id for t,stage in zip(turns,stages) if stage=="harness"]
        jobs=await self.core.list_jobs_for_thread_stages(thread_id,owner_id,dynamic) if dynamic else []
        media=await self.media.list_media_jobs_stages(thread_id,owner_id,dynamic) if dynamic else []
        sites=await self.sites.list_site_jobs_stages(thread_id,owner_id,dynamic) if dynamic else []
        preparing = [t.id for t,stage in zip(turns,stages) if stage in {"sandbox_wait","environment_restore"} or t.state.value=="CHECKPOINTING"]
        phases = await self.core.latest_turn_environment_phases(preparing) if preparing else {}
        limits=getattr(self,"admission_limits",None)
        queued=[t.id for t,stage in zip(turns,stages) if stage=="queued" and not t.admitted_at
                and not t.cancel_requested] if limits else []
        reasons=await self.core.turn_queue_reasons(thread_id,owner_id,queued,**limits) if queued else {}
        result=[]
        for turn,stage in zip(turns,stages):
            if stage == "harness":
                stage = self.execution_stage(turn,jobs,media,sites)
            phase=phases.get(turn.id,{})
            closing=phase.get('environment_phase') in {
                'saving_outputs','saving_checkpoint','verifying_checkpoint'}
            if closing!=(turn.state.value=="CHECKPOINTING"):
                phase={}
            detail=({key:phase.get(key,0 if key!="environment_phase" else "")
                for key in ("environment_phase","environment_current","environment_total",
                    "environment_bytes_current","environment_bytes_total")}
                if stage in {"sandbox_wait","environment_restore","collection"} else {})
            if turn.id in reasons:
                result.append(QueuedTurnView(**dict(turn.model_copy(update={"execution_stage":stage})),
                    queue_reason=reasons[turn.id],queue_owner_limit=limits["owner_limit"]))
            else:
                result.append(turn.model_copy(update={"execution_stage":stage,**detail}))
        return result

    @property
    def lifecycle_targets(self):
        return {"accounts": self.accounts.handoff, "media": self.media.handoff,
                "sites": self.sites.handoff}

    async def advance_lifecycle_operations(self, limit=100):
        await self.accounts.handoff.relay({"core": self.core.handoff}, limit=limit)
        await self.media.handoff.relay({"core":self.core.handoff},limit=limit)
        initial = await self.core.handoff.relay(self.lifecycle_targets, limit=limit)
        results = []
        for operation_id in await self.core.pending_lifecycle_operations(limit):
            results.append(await self.core.coordinator.advance(operation_id))
        if results or initial.delivered or initial.failures:
            await self.core.handoff.relay(self.lifecycle_targets, limit=limit)
        return results

    async def drive_lifecycle(self, operation_id, rounds=6):
        for _ in range(rounds):
            await self.advance_lifecycle_operations()
            try:
                result = await self.core.coordinator.status(operation_id)
            except KeyError:
                continue
            if result.state in {"completed", "refused"}:
                return result
        return await self.core.coordinator.status(operation_id)

    async def begin_thread_lifecycle(self, thread_id, owner_id, action):
        target = {"archive":"archived", "unarchive":"open", "delete":"deleted"}.get(action)
        if target is None:
            raise ValueError("lifecycle_action_unsupported")
        version = await self.core.lifecycle_version(owner_id, thread_id)
        operation_id = canonical_digest([
            "thread-lifecycle", owner_id, thread_id, action, version.thread_generation])
        proposal = LifecycleProposal(operation_id, owner_id, thread_id,
            version.thread_generation, action, target, owner_generation=version.owner_generation)
        result = await self.core.coordinator.start(proposal, {"media", "sites"})
        return result if result.state != "pending" else await self.drive_lifecycle(operation_id)

    async def lifecycle_status(self, operation_id, owner_id):
        return await self.core.coordinator.status(operation_id, owner_id)

    async def begin_registration(self, operation_id, owner_id, username, password_hash, *,
                                 session_token_hash, session_expires_at):
        version = await self.core.lifecycle_version(owner_id, "")
        await self.accounts.begin_registration(operation_id, owner_id, username, password_hash,
            session_token_hash=session_token_hash, session_expires_at=session_expires_at,
            owner_generation=version.owner_generation)
        await self.drive_lifecycle(operation_id)
        return await self.accounts.registration_result(operation_id, owner_id)
