"""Project public material facts at import time. No package paths leave the service."""
import hashlib
from contextlib import contextmanager
import tempfile
from pathlib import PurePosixPath
from zipfile import ZipFile

from .packages import InvalidPackage, Limits, describe, members, parse, require


MEDIA = {'.png', '.jpg', '.jpeg', '.webp', '.mp4', '.mov', '.webm', '.wav', '.mp3', '.m4a'}


def media_id(digest, path):
    return hashlib.sha256((digest + '\0' + path).encode()).hexdigest()


def label(value):
    return value[:100] if isinstance(value, str) and '://' not in value else ''


def media_labels(meta):
    labels={}
    def views(rows, prefix=''):
        if isinstance(rows,list):
            for row in rows:
                if isinstance(row,dict) and isinstance(row.get('path'),str):
                    parts=[prefix,label(row.get('role_tag') or row.get('audio_type'))]
                    labels[row['path']]=' · '.join(filter(None,parts))[:100]
    views(meta.get('views'))
    views(meta.get('preloaded_audio'),'声音')
    for variant in meta.get('style_variants') or []:
        if isinstance(variant,dict):
            views(variant.get('views'),label(variant.get('label')))
    return labels


def project(meta, timeline, files, digest, shots=()):
    labels=media_labels(meta)
    media = []
    lookup = {}
    for name, info in files.items():
        suffix = PurePosixPath(name).suffix.lower()
        if name.startswith('files/') and suffix in MEDIA:
            identity=media_id(digest,name)
            if len(media)<100:
                lookup[name[6:]]=identity
            media.append(dict(id=identity,format=suffix[1:],size=info.file_size,label=labels.get(name[6:],'')))
    by_id={row['shot_id']:row for row in shots if isinstance(row,dict) and isinstance(row.get('shot_id'),str)}
    left=80
    slots = meta.get('slots', [])
    variants = meta.get('variants', {})
    require(isinstance(slots, list) and isinstance(variants, (dict, list)))
    if isinstance(variants, list):
        require(all(isinstance(v, dict) for v in variants))
        variants = {v.get('variant_id') or v.get('id'): v for v in variants}
    summary = []
    for key, value in list(variants.items())[:32]:
        require(isinstance(key, str) and isinstance(value, dict))
        track = timeline.get(value.get('timeline_variant_key', key), {})
        require(isinstance(track, dict))
        duration = track.get('target_total_duration_ms')
        sequence = track.get('video_sequence', [])
        require(isinstance(sequence, list))
        scenes=[]
        for segment in sequence[:left]:
            require(isinstance(segment,dict))
            shot_id=label(segment.get('shot_id'))
            shot=by_id.get(shot_id,{})
            clip=label(shot.get('clip_path'))
            ms=segment.get('target_duration_ms',shot.get('duration_ms'))
            present=shot.get('present_slots') or []
            require(isinstance(present,list))
            scenes.append(dict(id=shot_id,title=label(shot.get('title'))[:48],
                               duration_ms=ms if type(ms) is int and ms>=0 else None,
                               slots=[label(v)[:32] for v in present[:12]],media_id=lookup.get(clip)))
        left-=len(scenes)
        summary.append(dict(id=label(key),title=label(value.get('title')),
                            duration_ms=duration if type(duration) is int and duration>=0 else None,
                            segments=len(sequence),shots=scenes))
    return dict(variants=summary,traits=['源模板标为占位'] if meta.get('asset_readiness')=='placeholder' else [],
                slots=[{k:label(row.get(k)) for k in ('slot_id','role_name','layer_kind')}
                       for row in slots[:64] if isinstance(row,dict)],
                media=media[:100], media_count=len(media),
                appearances=[label(row.get('label')) for row in (meta.get('style_variants') or [])[:32]
                             if isinstance(row,dict)],
                aspect=label(meta.get('default_aspect_ratio')), sound=label(meta.get('sound_mode')))


def describe_package(stream, kind, digest=None):
    if digest is None:
        stream.seek(0)
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
    limits=Limits()
    with ZipFile(stream) as archive:
        files=members(archive,limits,[limits.files,limits.expanded])
        def metadata(path):
            require(path in files and files[path].file_size<=limits.metadata)
            value=parse(archive.read(path))
            require(isinstance(value,dict))
            return value
        require(metadata('library.json').get('kind')==kind)
        meta=metadata('files/manifest.json')
        describe(kind,meta,{name[6:] for name in files if name.startswith('files/')})
        relative=meta.get('files',{}).get('timeline')
        timeline=metadata('files/'+relative).get('variants',{}) if relative else {}
        require(isinstance(timeline,dict))
        shot_file=meta.get('files',{}).get('shots')
        shots=metadata('files/'+shot_file).get('shots',[]) if shot_file else []
        require(isinstance(shots,list))
        return project(meta,timeline,files,digest,shots)


@contextmanager
def extract_member(objects, digest, key, *, maximum):
    """Use the complete verified object for random ZIP reads, with bounded memory."""
    limits=Limits()
    with tempfile.TemporaryFile() as temp:
        for block in objects.iter_bytes('sha256:'+digest,maximum=limits.package):
            temp.write(block)
        temp.seek(0)
        with ZipFile(temp) as archive:
            files=members(archive,limits,[limits.files,limits.expanded])
            for name,info in files.items():
                if (name.startswith('files/') and PurePosixPath(name).suffix.lower() in MEDIA
                        and media_id(digest,name)==key):
                    require(0<info.file_size<=maximum,'reference_member_size_invalid')
                    with archive.open(info) as stream:
                        yield stream
                    return
            raise InvalidPackage('reference_member_missing')


SHARED = {
    'styles.json': ('styles','style','style_id',('visual_domain',)),
    'editing_presets.json': ('presets','preset','preset_id',('export_aspect_ratio','duration_align_mode')),
    'subtitles.json': ('styles','subtitle','style_id',('position','font_family')),
    'audio_sfx.json': ('items','sound','asset_id',('type',)),
}


def shared_entries(path, item):
    if item['entity_id']!='shared_assets':
        return
    seen=set()
    with ZipFile(path) as archive:
        for name,(field,kind,identity,properties) in SHARED.items():
            key='files/'+name
            if key not in archive.namelist():
                continue
            value=parse(archive.read(key))
            require(isinstance(value,dict) and isinstance(value.get(field),list))
            for row in value[field]:
                require(isinstance(row,dict))
                uid,title=row.get(identity),label(row.get('name'))
                require(isinstance(uid,str) and 0<len(uid)<=160 and title)
                record=hashlib.sha256(f"{item['item_id']}:{kind}:{uid}".encode()).hexdigest()[:32]
                require(record not in seen and len(seen)<10000)
                seen.add(record)
                traits=[label(row.get(prop)) for prop in properties if label(row.get(prop))]
                details=project({}, {}, {}, item['sha256'])
                details['traits']=traits
                yield {**item,'item_id':record,'kind':kind,'title':title,
                       'entity_id':uid,'aliases':[uid,*traits],'details':details}
