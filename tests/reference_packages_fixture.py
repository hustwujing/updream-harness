"""Synthetic material exports for isolated tests and service probes."""
import hashlib
import io
import json
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED


def archive(entries):
    out = io.BytesIO()
    with ZipFile(out, 'w', compression=ZIP_DEFLATED) as z:
        for path, data in entries:
            z.writestr(path, data)
    return out.getvalue()


def material(kind='character', **changes):
    meta = dict(schema_version='template.character/v2', entry_type='单角色', pack_id='sample',
                canonical_name='角色一', visual_domain='2d', aliases=['别名'])
    if kind == 'blueprint':
        meta = dict(schema_version='template.blueprint/v3', blueprint_id='example', title='样片',
                    template_category='test', source_video_mode='none', sound_mode='none',
                    default_aspect_ratio='16:9', slots=[{'slot_id':'A'}], variants={'v1':{}})
    if kind == 'squad':
        meta.update(pack_id='team', entry_type='多人小队', member_pack_ids=['sample'])
    meta.update(changes)
    name = 'files/styles.json' if kind == 'shared' else 'files/manifest.json'
    return archive([('library.json', json.dumps(dict(kind=kind,slug='shared_assets' if kind=='shared' else 'sample'))),
                    (name,json.dumps(meta if kind!='shared' else {'styles':[]}))])


def export(tmp_path, items, *, header=None, change=None, extras=()):
    rows, entries = [], []
    for n,(kind, data) in enumerate(items,1):
        row = dict(path=f'{kind}/素材-{n}.zip', id=f'{n:032x}', version=1, title='示例',
                   kind=kind, size=len(data), sha256=hashlib.sha256(data).hexdigest())
        entries.append((row['path'],data))
        if change:
            change(row)
        rows.append(row)
    meta = dict(format='updream.material-export/v1', revision=42, scope='all', total=len(rows))
    meta.update(header or {})
    entries.append(('manifest.jsonl','\n'.join(json.dumps(v) for v in [meta,*rows])+'\n'))
    path = tmp_path/'materials.zip'
    path.write_bytes(archive([*entries,*extras]))
    return path
