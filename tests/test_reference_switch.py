import os
from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch


def test_default_and_live_disable(tmp_path, monkeypatch):
    path = tmp_path/'reference.enabled'
    monkeypatch.delenv('SANDBOX_HARNESS_REFERENCE_ENABLED',raising=False)
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_SWITCH_FILE',str(path))
    path.write_text('on\n')
    assert not ReferenceSwitch().enabled()
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_ENABLED','true')
    switch = ReferenceSwitch()
    assert switch.enabled()
    replacement=tmp_path/'next'
    replacement.write_text('off\n')
    replacement.replace(path)
    assert not switch.enabled()
    path.write_text('on\n')
    assert switch.enabled()
    assert not switch.permits('unknown')
    assert switch.permits('new')
    path.unlink()
    assert not switch.permits('new')
    assert not switch.permits('collect')
    for action in ('status','reconcile','cancel','collect','cleanup'):
        assert switch.permits(action,accepted=True)
    assert not switch.permits('submit',accepted=True)


def test_untrusted_operational_override(tmp_path):
    path=tmp_path/'flag'
    switch=ReferenceSwitch(reference_enabled=True,reference_switch_file=path)
    path.write_text('on\nextra')
    assert not switch.enabled()
    path.write_text('on\n')
    path.chmod(0o666)
    assert not switch.enabled()
    path.chmod(0o600)
    assert switch.enabled()
    path.rename(tmp_path/'real')
    path.symlink_to(tmp_path/'real')
    assert not switch.enabled()
    path.unlink()
    os.mkfifo(path)
    assert not switch.enabled()


def test_opt_in_never_degrades_to_another_pair(tmp_path):
    import pytest
    flag=tmp_path/'flag'
    flag.write_text('on')
    switch=ReferenceSwitch(reference_switch_file=flag,reference_enabled=True,reference_owners='owner',
                           reference_code_digest='f'*64)
    with pytest.raises(ValueError,match='reference_bundle_unavailable'):
        switch.select('owner','a'*64,'b'*64)
    assert switch.select('other','a'*64,'b'*64)==('a'*64,'b'*64)


def test_per_backend_discovery_requires_explicit_approvals(tmp_path):
    flag=tmp_path/'enabled'
    flag.write_text('on')
    settings=dict(reference_enabled=True,reference_switch_file=flag,reference_owners='owner',reference_search_limit=2)
    switch=ReferenceSwitch(**settings)
    assert not switch.search_sources() and '/v1/references/discover' not in switch.routes('owner')
    switch=ReferenceSwitch(**settings,reference_search_backends='web')
    assert set(switch.search_sources())=={'web','moegirl','bwiki','images','douyin','xiaohongshu','bilibili_web','bilibili_opus_web'}
    assert '/v1/references/discover' in switch.routes('owner')
    assert not switch.routes('other')
    switch=ReferenceSwitch(**settings,reference_search_backends='bilibili')
    assert set(switch.search_sources())=={'bilibili','bilibili_opus'}
    switch.reference_search_limit=0
    assert not switch.search_sources()


def test_authenticated_audience_requires_account_at_admission(tmp_path):
    path = tmp_path / "switch"
    switch = ReferenceSwitch(reference_enabled=True, reference_switch_file=path, reference_owners="pilot")
    path.write_text("authenticated\n")
    assert switch.enabled()
    assert switch.admit("member", account_owner="member")
    for owner, account in [("", ""), ("guest", ""), ("guest", "member"), ("pilot", "")]:
        assert not switch.admit(owner, account_owner=account)
    assert switch.select("guest", "code", "content") == ("code", "content")
    assert switch.visible("member")
    assert not switch.visible("")
    path.write_text("on")
    assert switch.admit("pilot", account_owner="pilot")
    assert not switch.admit("member", account_owner="member")
    for value in ("authenticated\nextra", "all", "*", "authenticated ", "off"):
        path.write_text(value)
        assert not switch.enabled()
        assert not switch.admit("member", account_owner="member")
    path.write_text("authenticated")
    switch.reference_enabled = False
    assert not switch.admit("member", account_owner="member")


def test_everyone_includes_real_browser_guests_only(tmp_path):
    flag = tmp_path / "enabled"
    switch = ReferenceSwitch(reference_enabled=True, reference_switch_file=flag)
    flag.write_text("everyone\n")
    assert switch.admit("guest", account_owner="", browser_owner="guest")
    assert switch.admit("member", account_owner="member")
    assert not switch.admit("task", account_owner="")
    assert not switch.admit("guest", account_owner="", browser_owner="someone-else")
    assert not switch.admit("", account_owner="", browser_owner="")
    assert switch.visible("guest", restricted=True)
    flag.write_text("authenticated\n")
    assert not switch.admit("guest", account_owner="", browser_owner="guest")
    assert not switch.visible("guest", restricted=True)
    flag.write_text("everyone\nextra")
    assert not switch.enabled()
