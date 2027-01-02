from sandbox_harness.services.reference_service.main import ServiceSettings
from sandbox_harness.services.reference_service.preflight import readiness


def test_preflight_has_no_side_effects_or_secret_values(tmp_path, monkeypatch):
    for k in list(__import__('os').environ):
        if k.startswith('SANDBOX_HARNESS_REFERENCE_'):
            monkeypatch.delenv(k)
    assert not any(readiness(ServiceSettings(),None).values())
    secret='isolated-test-fixture'*3
    cfg=ServiceSettings(reference_enabled=True,reference_web_key=secret,
                        reference_worker_key=secret,reference_api_key=secret,
                        reference_gateway_key='g'*40,reference_bili_key=secret,
                        reference_object_root=tmp_path/'missing')
    checks=readiness(cfg,tmp_path/'no-export.zip')
    assert all(type(v) is bool for v in checks.values())
    assert checks['web_identity'] and not checks['bili_identity']
    assert not checks['service_identities'] and not checks['export_present']
    assert secret not in str(checks)
    assert not list(tmp_path.iterdir())


def test_service_credential_mount_is_opt_in_and_scoped(tmp_path,monkeypatch):
    from sandbox_harness.services.reference_service.main import service_settings
    import pytest
    monkeypatch.setenv('CREDENTIALS_DIRECTORY',str(tmp_path))
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_SEARCH_BACKENDS','web,bilibili')
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_SEARCH_LIMIT','1')
    for field in ('WEB_KEY','BILI_KEY','BILI_SECRET','BILI_SOURCE','DATABASE_URL'):
        name='SANDBOX_HARNESS_REFERENCE_'+field
        monkeypatch.delenv(name,raising=False)
        path=tmp_path/name
        path.write_text('fixture-'+field)
        path.chmod(0o400)
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_ENABLED','false')
    assert not service_settings().reference_web_key
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_ENABLED','true')
    cfg=service_settings()
    assert readiness(cfg,None)['web_identity'] and readiness(cfg,None)['bili_identity']
    assert not cfg.reference_database_url
    assert 'fixture-WEB_KEY' not in repr(cfg)
    web=tmp_path/'SANDBOX_HARNESS_REFERENCE_WEB_KEY'
    web.chmod(0o644)
    with pytest.raises(ValueError,match='reference_credential_invalid'):
        service_settings()
    web.unlink()
    web.symlink_to(tmp_path/'SANDBOX_HARNESS_REFERENCE_BILI_KEY')
    with pytest.raises(ValueError,match='reference_credential_invalid'):
        service_settings()


def test_systemd_acl_is_exactly_root_and_service_only(tmp_path,monkeypatch):
    import os
    import struct
    from sandbox_harness.services.reference_service.main import credential_readable
    from types import SimpleNamespace
    fd=5
    uid=7111
    monkeypatch.setattr(os,'geteuid',lambda:uid)
    info=SimpleNamespace(st_uid=0,st_mode=0o100440)
    def acl(entries):
        return struct.pack('<I',2)+b''.join(struct.pack('<HHI',tag,access,ident) for tag,access,ident in entries)
    nobody=2**32-1
    valid=[(1,4,nobody),(2,4,uid),(4,0,nobody),(16,4,nobody),(32,0,nobody)]
    for entries,expected in [(valid,True),([*valid[:1],(2,4,uid+1),*valid[2:]],False),
            ([*valid[:2],(4,4,nobody),*valid[3:]],False),([*valid,(8,4,99)],False),
            ([(1,4,nobody),(4,4,nobody),(32,0,nobody)],False)]:
        monkeypatch.setattr(os,'getxattr',lambda descriptor,key:acl(entries))
        assert credential_readable(fd,info) is expected
    def no_acl(*args):raise OSError
    monkeypatch.setattr(os,'getxattr',no_acl)
    assert not credential_readable(fd,info)


def test_preflight_needs_verified_full_export_and_complete_pair(tmp_path):
    from reference_packages_fixture import export,material
    settings=ServiceSettings()
    draft=tmp_path/'broken.zip'
    draft.write_bytes(b'not an archive')
    invalid=readiness(settings,draft)
    assert invalid['export_present'] and not invalid['full_export_verified']
    assert not invalid['bundle_pair_complete']
    subset=export(tmp_path,[('character',material())],header={'scope':'selected'})
    assert not readiness(settings,subset)['full_export_verified']
    package=export(tmp_path,[('character',material())])
    assert readiness(settings,package)['full_export_verified']


def test_web_only_mount_does_not_load_station_credentials(tmp_path,monkeypatch):
    from sandbox_harness.services.reference_service.main import service_settings
    monkeypatch.setenv('CREDENTIALS_DIRECTORY',str(tmp_path))
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_ENABLED','true')
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_SEARCH_LIMIT','1')
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_SEARCH_BACKENDS','web')
    for key in ('WEB_KEY','BILI_KEY','BILI_SECRET','BILI_SOURCE'):
        monkeypatch.delenv('SANDBOX_HARNESS_REFERENCE_'+key,raising=False)
    web=tmp_path/'SANDBOX_HARNESS_REFERENCE_WEB_KEY'
    web.write_text('fixture')
    web.chmod(0o400)
    (tmp_path/'SANDBOX_HARNESS_REFERENCE_BILI_KEY').symlink_to(web)
    cfg=service_settings()
    assert cfg.reference_web_key and not cfg.reference_bili_key
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_SEARCH_LIMIT','0')
    assert not service_settings().reference_web_key
