from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
import pytest


async def repositories(tmp_path):
    from sandbox_harness.common.db.core import CoreRepository
    from sandbox_harness.common.db.gateway_repositories import GatewayRepositories
    from sandbox_harness.common.db.media_repository import MediaRepository
    from sandbox_harness.common.db.site_repository import SiteRepository
    core=CoreRepository("sqlite+aiosqlite:///"+str(tmp_path/"core.db"),namespace="gateway")
    media=MediaRepository("sqlite+aiosqlite:///"+str(tmp_path/"media.db"))
    sites=SiteRepository("sqlite+aiosqlite:///"+str(tmp_path/"sites.db"))
    value=GatewayRepositories(core,media,sites);await value.initialize();return value


async def test_gateway_repository_surface_routes_only_declared_authorities(tmp_path):
    value=await repositories(tmp_path)
    try:
        assert value.owner_id_for_thread.__self__ is value.core
        assert value.get_media_job_for_thread.__self__ is value.media
        assert value.get_site_job_for_thread.__self__ is value.sites
        for forbidden in ("create_user","claim_media_jobs","claim_site_jobs","claim_available_jobs"):
            with pytest.raises(AttributeError):getattr(value,forbidden)
        assert await value.healthcheck()
    finally:await value.close()


async def test_reference_search_creates_draft_through_restricted_gateway(tmp_path):
    from types import SimpleNamespace
    from sandbox_harness.common.catalog.catalog import HarnessCatalog
    from sandbox_harness.common.catalog.reference_client import ResearchQuery
    from sandbox_harness.common.catalog.reference_import import import_catalog,prepare_research
    from sandbox_harness.common.contracts.domain import Harness,ThreadCreate,TurnCreate
    from sandbox_harness.common.jobs.job_coordinator import JobCoordinator
    store=await repositories(tmp_path)
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.core.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='reference'),profile,'owner')
        turn,_,_=await store.core.create_turn(thread.id,TurnCreate(message='example',
            idempotency_key='gateway-reference-test'),profile,'owner')
        reader=SimpleNamespace(visible=lambda owner:owner=='owner',switch=ReferenceSwitch(reference_search_limit=3,reference_search_backends='web'))
        result=await prepare_research(store,reader,JobCoordinator(store,import_catalog()),'owner',
            thread.id,turn.id,ResearchQuery(source='web',query='example',request_id='a'*32))
        assert result.mode=='draft'
        draft=await store.get_job_group_draft_request(result.draft.id,'owner')
        reservation,=draft.authorization_snapshot['budget_reservations']
        account=await store.core.get_budget_account(reservation['account_id'])
        assert (account.budget_key,account.limit,account.consumed)==('reference_queries',3,0)
        for method in ('configure_budget','consume_budget','release_budget'):
            assert not hasattr(store,method)
        with pytest.raises(ValueError):
            await store.reference_query_budget('other',thread.id,limit=3)
    finally:
        await store.close()
