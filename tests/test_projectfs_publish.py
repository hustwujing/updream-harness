import hashlib
from pathlib import Path

from sandbox_runtime.projectfs import ProjectFS,ProjectFSCache,ProjectFSManifest
from sandbox_runtime.projectfs_publish import ProjectFSPublishStore


def filesystem(tmp_path):
    data=b"base";digest=hashlib.sha256(data).hexdigest()
    def fetch(entry,target):target.write_bytes(data)
    fs=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=1024,
        boundary=tmp_path),tmp_path/"work",fetch)
    fs.activate(ProjectFSManifest.parse("turn",1,[{"id":"file","path":"assets/a.txt",
        "object_ref":"sha256:"+digest,"sha256":digest,"size":len(data),
        "mime":"text/plain","version":1}]))
    checkout=fs.checkout("assets/a.txt","a"*32,"a.txt")
    store=ProjectFSPublishStore(tmp_path/"state"/"projectfs-publishes",tmp_path/"work",
        maximum_bytes=1024)
    return fs,checkout,store


def test_multiple_publishes_are_ordered_idempotent_and_acknowledged(tmp_path):
    fs,checkout,store=filesystem(tmp_path);work=Path(checkout.work_path)
    turn="b"*32;work.write_bytes(b"version-two");first=store.publish(fs,"assets/a.txt",turn)
    repeated=store.publish(fs,"assets/a.txt",turn)
    assert first["staged"] is True and repeated["publish_id"]==first["publish_id"]
    assert repeated["staged"] is False
    work.write_bytes(b"version-three");second=store.publish(fs,"assets/a.txt",turn)
    assert second["sequence"]==first["sequence"]+1
    restored=ProjectFSPublishStore(store.root,tmp_path/"work",maximum_bytes=1024)
    assert [row["publish_id"] for row in restored.records()]==[
        first["publish_id"],second["publish_id"]]
    path,item=restored.content(first["publish_id"])
    assert path.read_bytes()==b"version-two" and item.sha256==first["sha256"]
    first_ack=restored.acknowledge(first["publish_id"],first["sha256"],fs)
    assert first_ack=={"acknowledged":True,"absent":False,"checkout_cleaned":False}
    assert work.exists()
    second_ack=restored.acknowledge(second["publish_id"],second["sha256"],fs)
    assert second_ack=={"acknowledged":True,"absent":False,"checkout_cleaned":True}
    assert not work.exists() and restored.records()==[]
    assert restored.acknowledge(second["publish_id"],second["sha256"],fs)["absent"] is True


def test_turn_seal_skips_unchanged_checkout_and_stages_latest_edit(tmp_path):
    fs,checkout,store=filesystem(tmp_path)
    unchanged=store.seal(fs,"b"*32)
    assert unchanged==[{"source_path":"assets/a.txt",
        "sha256":hashlib.sha256(b"base").hexdigest(),"size":4,
        "unchanged":True,"staged":False}]
    Path(checkout.work_path).write_bytes(b"edited")
    sealed=store.seal(fs,"b"*32)
    assert len(sealed)==1 and sealed[0]["staged"] is True
    assert store.records()[0]["sha256"]==hashlib.sha256(b"edited").hexdigest()
