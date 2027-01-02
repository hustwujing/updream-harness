"""Streaming operator-side verification of authorized material exports."""
import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata
import zipfile
import zlib


CATALOG_FORMAT='vela.library-catalog/v1'
EXPORT_FORMAT='updream.material-export/v1'


class InvalidPackage(ValueError):
    """Messages must be stable codes, never archive contents."""


@dataclass(frozen=True)
class Limits:
    items: int = 50_000
    files: int = 500_000
    metadata: int = 8 << 20
    expanded: int = 256 << 30
    package: int = 2 << 30
    ratio: int = 500


def require(valid, code="reference_package_invalid"):
    if not valid:
        raise InvalidPackage(code)


def unique_dict(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def parse(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_dict,
                      parse_constant=lambda _: require(False))


def path_key(name):
    require(isinstance(name, str) and 0 < len(name) <= 1024 and not re.search(r'[\\:\x00-\x1f]', name))
    require(all(part not in ("", ".", "..") for part in name.split("/")))
    return unicodedata.normalize("NFC", name).casefold()


def members(archive, limits, remaining):
    seen, files = set(), {}
    for info in archive.infolist():
        remaining[0] -= 1
        require(remaining[0] >= 0, "reference_archive_limit")
        name = info.filename
        require(info.orig_filename == name and not info.flag_bits & 1)
        key = path_key(name[:-1] if info.is_dir() else name)
        require(key not in seen and stat.S_IFMT(info.external_attr >> 16) in
                (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG))
        seen.add(key)
        require(info.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED))
        require(info.file_size <= limits.package and
                info.file_size <= max(1, info.compress_size) * limits.ratio, "reference_archive_limit")
        remaining[1] -= info.file_size
        require(remaining[1] >= 0, "reference_archive_limit")
        if info.is_dir():
            require(not info.file_size)
        else:
            files[name] = info
    return files


def describe(kind, meta, names):
    require(isinstance(meta, dict))
    # Read only the source fields needed for identity, lookup and file resolution.
    # Camera, cast, appearance and audio choices are not admission criteria.
    schema, id_key, label = {
        "blueprint": ("template.blueprint/v3", "blueprint_id", "title"),
        "character": ("template.character/v2", "pack_id", "canonical_name"),
        "squad": ("template.character/v2", "pack_id", "canonical_name"),
    }[kind]
    require(meta.get("schema_version") == schema)
    identity, title = meta.get(id_key), meta.get(label)
    require(all(isinstance(v, str) and 0 < len(v.strip()) <= 512 for v in (identity, title)))
    aliases = meta.get("aliases", [])
    require(isinstance(aliases,list) and len(aliases)<=128 and
            all(isinstance(a,str) and 0<len(a.strip())<=128 for a in aliases))
    paths = meta.get("files", {})
    require(isinstance(paths, dict))
    for path in paths.values():
        path_key(path)
        require(path in names, "reference_member_missing")
    deps = meta.get("member_pack_ids", []) if kind == "squad" else meta.get("referenced_character_ids", [])
    require(isinstance(deps, list) and all(isinstance(v, str) and 0 < len(v) <= 512 for v in deps))
    return identity, title, deps


def read_package(stream, kind, limits, remaining):
    with zipfile.ZipFile(stream) as archive:
        files = members(archive, limits, remaining)
        require("library.json" in files and files["library.json"].file_size <= limits.metadata)
        meta = parse(archive.read("library.json"))
        require(isinstance(meta, dict) and meta.get("kind") == kind)
        names = set()
        for name, info in files.items():
            if name == "library.json":
                continue
            require(name.startswith("files/") and not name.lower().endswith((".zip",".tar",".gz",".7z",".rar")))
            names.add(name[6:])
            with archive.open(info) as member:
                while member.read(1024 * 1024):
                    pass
        require(names)
        if kind == "shared":
            slug = meta.get("slug")
            require(slug in ("shared_assets", "platform"))
            for name in names:
                if name.endswith(".json"):
                    require(files["files/"+name].file_size <= limits.metadata)
                    parse(archive.read("files/"+name))
            return slug, slug, [], []
        require([name for name in names if name.split("/")[-1] == "manifest.json"] == ["manifest.json"])
        require(files["files/manifest.json"].file_size <= limits.metadata)
        metadata = parse(archive.read("files/manifest.json"))
        return (*describe(kind, metadata, names), metadata.get("aliases", []))


def inspect_stream(source, limits, on_verified):
    remaining = [limits.files, limits.expanded]
    counts, seen, used, entities, required = Counter(), set(), set(), set(), set()
    digest = hashlib.file_digest(source, "sha256").hexdigest()
    source.seek(0)
    with zipfile.ZipFile(source) as archive:
        files = members(archive, limits, remaining)
        require("manifest.jsonl" in files and files["manifest.jsonl"].file_size <= limits.metadata * 8)
        with archive.open("manifest.jsonl") as listing:
            header = parse(listing.readline(65536))
            require(isinstance(header, dict) and header.get("format") in (EXPORT_FORMAT,CATALOG_FORMAT))
            scope, revision, total = (header.get(k) for k in ("scope","revision","total"))
            require(scope in ("all","selected") and type(revision) is int and 0 <= revision < 2**63)
            base=header.get('base_snapshot')
            if header['format']==CATALOG_FORMAT and scope=='selected':
                require(isinstance(base,str) and re.fullmatch('[a-f0-9]{64}',base),'reference_base_invalid')
            else:
                require(base is None,'reference_base_invalid')
            require(type(total) is int and 1 <= total <= limits.items and len(files) == total + 1)
            for _ in range(total):
                row = parse(listing.readline(65536))
                require(isinstance(row, dict))
                name, kind, key, size, version = (row.get(k) for k in ("path","kind","id","size","version"))
                require(isinstance(name,str) and name.endswith(".zip") and name in files and name not in used)
                require(kind in ("blueprint","character","squad","shared"))
                require(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}", key) and key not in seen)
                require(type(version) is int and 0 < version < 2**63)
                if header['format']==CATALOG_FORMAT:
                    require(version<=revision)
                require(type(size) is int and size == files[name].file_size)
                require(isinstance(row.get("title"), str) and row["title"].strip())
                seen.add(key)
                used.add(name)
                sha = hashlib.sha256()
                with tempfile.NamedTemporaryFile() as temp, archive.open(name) as package:
                    while chunk := package.read(1024 * 1024):
                        temp.write(chunk)
                        sha.update(chunk)
                    require(temp.tell() == size and sha.hexdigest() == row.get("sha256"), "reference_digest_mismatch")
                    temp.seek(0)
                    identity, title, deps, aliases = read_package(temp, kind, limits, remaining)
                    if on_verified:
                        on_verified(Path(temp.name), dict(item_id=key, version=version, kind=kind, entity_id=identity,
                                               title=title, sha256=row["sha256"], aliases=aliases, dependencies=deps))
                require((kind,identity) not in entities)
                entities.add((kind,identity))
                required.update(deps)
                counts[kind] += 1
            require(not listing.read(1))
    missing = required - {key for kind,key in entities if kind == "character"}
    return dict(origin=header['format'],base_snapshot=base,scope=scope, revision=revision, counts=dict(counts), sha256=digest, unresolved_members=len(missing))


def inspect_export(path: Path, *, limits=Limits(), on_verified=None):
    try:
        before=path.lstat()
        require(stat.S_ISREG(before.st_mode))
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as source:
            opened=os.fstat(source.fileno())
            require(os.path.samestat(before,opened) and stat.S_ISREG(opened.st_mode),"reference_source_changed")
            result=inspect_stream(source, limits, on_verified)
            source.seek(0)
            require(os.path.samestat(opened,path.lstat()) and
                    hashlib.file_digest(source, "sha256").hexdigest()==result["sha256"], "reference_source_changed")
            return result
    except InvalidPackage:
        raise
    except (ValueError, OSError, RuntimeError, EOFError, RecursionError, zipfile.BadZipFile, zlib.error):
        raise InvalidPackage("reference_archive_invalid") from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    try:
        print(json.dumps(inspect_export(parser.parse_args().archive)))
    except InvalidPackage as error:
        parser.exit(1, str(error)+"\n")
