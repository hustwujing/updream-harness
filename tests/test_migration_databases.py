from sandbox_harness.common.configuration.migration_databases import migration_database_urls


def test_migration_database_urls_use_root_held_override(monkeypatch):
    runtime="postgresql+asyncpg://runtime:secret@127.0.0.1:5432/core"
    owner="postgresql+asyncpg://owner:secret@127.0.0.1:5432/core"
    monkeypatch.setenv("SANDBOX_HARNESS_CORE_DATABASE_URL",runtime)
    monkeypatch.setenv("SANDBOX_HARNESS_CORE_MIGRATION_DATABASE_URL",owner)
    monkeypatch.setenv("SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL",runtime.replace("core","accounts"))
    monkeypatch.setenv("SANDBOX_HARNESS_MEDIA_DATABASE_URL",runtime.replace("core","media"))
    monkeypatch.setenv("SANDBOX_HARNESS_SITES_DATABASE_URL",runtime.replace("core","sites"))
    monkeypatch.setenv("SANDBOX_HARNESS_GPU_DATABASE_URL",runtime.replace("core","gpu"))
    values=migration_database_urls()
    assert values["core"]==owner
    assert values["accounts"].startswith("postgresql+asyncpg://runtime:")
