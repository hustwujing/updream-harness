import os
from datetime import datetime, timezone

from sandbox_harness.common.storage.object_gc import ObjectGarbageCollector
from sandbox_harness.common.storage.objects import ObjectStore


async def test_object_gc_dry_run_grace_and_second_reference_check(tmp_path):
    store=ObjectStore(tmp_path/"objects")
    kept,_=store.put(b"kept")
    rescued,_=store.put(b"rescued-on-second-check")
    deleted,_=store.put(b"delete-me")
    for value in (kept,rescued,deleted):
        path=store._path(value.removeprefix("sha256:"))
        os.utime(path,(1,1))
    calls=0
    async def references():
        nonlocal calls;calls+=1
        return {kept} if calls==1 else {kept,rescued}
    audit=[]
    async def record(value):audit.append(value)
    gc=ObjectGarbageCollector(store,references,audit=record)

    dry=await gc.run(grace_seconds=60,dry_run=True)
    assert dry["candidate_count"]==2 and dry["deleted_count"]==0
    assert store.size(deleted,maximum=100)>0

    calls=0
    result=await gc.run(grace_seconds=60,dry_run=False)
    assert result["candidate_count"]==2
    assert result["rescued_count"]==1 and result["deleted_count"]==1
    assert store.size(rescued,maximum=100)>0
    try:store.size(deleted,maximum=100)
    except FileNotFoundError:pass
    else:raise AssertionError("unreferenced object was not deleted")
    assert len(audit)==1 and audit[0]["object_ref"]==deleted


async def test_object_gc_never_selects_objects_inside_grace_window(tmp_path):
    store=ObjectStore(tmp_path/"objects")
    recent,_=store.put(b"recent")
    gc=ObjectGarbageCollector(store,lambda:set())
    result=await gc.run(grace_seconds=3600,dry_run=False)
    assert result["candidate_count"]==0 and store.size(recent,maximum=100)==6


async def test_streamed_inventory_has_bounded_candidates_and_failed_recheck_retains_source(tmp_path):
    import pytest
    store=ObjectStore(tmp_path/'objects')
    for i in range(12):
        ref,_=store.put(bytes([i]))
        os.utime(store._path(ref.removeprefix('sha256:')),(1,1))
    calls=0
    def refs():
        nonlocal calls
        calls+=1
        if calls>1:
            raise RuntimeError("authority_unavailable")
        return set()
    gc=ObjectGarbageCollector(store,refs)
    report=await gc.run(grace_seconds=1,dry_run=True,limit=3)
    assert report['object_count']==12 and report['candidate_bytes']==3
    calls=0
    with pytest.raises(RuntimeError,match='authority_unavailable'):
        await gc.run(grace_seconds=1,dry_run=False,limit=3)
    assert len(store.list_objects())==12


def test_gc_rejects_corrupt_media_snapshots():
    import pytest
    from sandbox_harness.common.storage.object_gc import _media_refs
    assert _media_refs('[{"object_ref":"ref"}]')==['ref']
    for value in ('{','null','{}','[1]','[{"object_ref":null}]'):
        with pytest.raises(ValueError,match='media_reference_snapshot_invalid'):
            _media_refs(value)


def test_boss_listing_ignores_noncanonical_keys_and_repeated_cursor():
    import pytest
    from sandbox_harness.common.storage.objects import S3ObjectStore
    class Remote:
        def list_objects_v2(self,**kwargs):
            return {'Contents':[{'Key':'root/objects/'+'1'*64,'LastModified':datetime.now(timezone.utc)}],
                'IsTruncated':True,'NextContinuationToken':'same'}
    store=S3ObjectStore(bucket='bucket',prefix='root',client=Remote())
    cursor=store.iter_objects()
    with pytest.raises(RuntimeError,match='cursor_missing'):
        next(cursor)
