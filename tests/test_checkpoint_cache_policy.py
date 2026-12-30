import hashlib
import tarfile
import pytest
from sandbox_runtime.checkpoint_snapshots import CheckpointSnapshots
from sandbox_runtime.persistent_workspace import PersistentWorkspaceMirror
from sandbox_harness.common.storage.checkpoints import verify_checkpoint_archive


@pytest.mark.parametrize("harness,cache",[
    ("deepseek","state/home/.cache/pkg/node/modules/file.js"),
    ("codex","state/codex/.tmp/plugins/marketplace/bundle"),
    ("codex","state/codex/.tmp/plugins.sha"),
    ("codex","state/codex/logs_2.sqlite-wal"),
    ("claude","state/claude/telemetry/data.json"),
])
def test_regenerated_cache_not_archived_or_restored(tmp_path,harness,cache):
    workspace=tmp_path/'workspace'
    protected=['state/dsh/sessions/abc','state/codex/state_5.sqlite-wal','state/codex/state_5.sqlite-shm',
               'state/codex/thread_history_1.sqlite','state/claude/projects/native.jsonl',
               'project/work/.cache/pkg/file','project/telemetry/report','state/home/.cache/user-data',
               'state/codex/.tmp/plugins-user/file','state/codex/skills/user--skill/SKILL.md']
    for path in [*protected,cache]:
        target=workspace/path
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(b'x'*1024**2 if path==cache else b'keep')
    archive=tmp_path/'saved.tar'
    CheckpointSnapshots(workspace,('project','state'),tmp_path/'snapshots',1024**3).build_archive(archive)
    with tarfile.open(archive) as saved:
        names=set(saved.getnames())
        assert cache not in names and set(protected)<=names
    assert archive.stat().st_size<128*1024 and (workspace/cache).exists()
    assert PersistentWorkspaceMirror._safe_member(tarfile.TarInfo(cache),None) is None
    result=verify_checkpoint_archive(archive,expected_size=archive.stat().st_size,
        expected_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),harness=harness,native_thread_id='')
    assert 0<sum(result['area_bytes'].values())<=archive.stat().st_size
    assert set(result['area_bytes'])=={'project','home','codex','claude','dsh','other_state'}
