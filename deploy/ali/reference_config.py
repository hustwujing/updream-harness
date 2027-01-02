"""Validate a private configuration directory. Print only systemd property paths."""
import os
import json
from urllib.parse import urlsplit
from pathlib import Path
import stat
import sys


PREFIX='SANDBOX_HARNESS_REFERENCE_'
MOUNTS=tuple(PREFIX+x for x in ('WEB_KEY','BILI_KEY','BILI_SECRET','BILI_SOURCE'))
FIELDS={
    'common':{'ENABLED','SWITCH_FILE','OWNERS','PORT','SEARCH_LIMIT','SEARCH_BACKENDS','CODE_DIGEST','CONTENT_DIGEST','SKILL_DIGESTS'},
    'api':{'API_KEY'},'gateway':{'GATEWAY_KEY'},'job-worker':{'WORKER_KEY'},
    'service':{'DATABASE_URL','OBJECT_ROOT','NONCE_REDIS_URL','API_KEY','WORKER_KEY','GATEWAY_KEY'},
    'sync':{'IMPORT_DATABASE_URL','OBJECT_ROOT'},
}
ROLES={'api-0':'api','api-1':'api','reference-service':'service','reference-sync':'sync',
       'platform-worker':'common','platform-worker-1':'common',
       'job-worker':'job-worker','job-worker-1':'job-worker',
       **{'sandbox-gateway-'+provider+suffix:'gateway'
          for provider in ('aliyun','opensandbox') for suffix in ('','-1')}}


def validate(path):
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077
            or info.st_nlink!=1 or not 0<info.st_size<=65536):
        raise ValueError('reference_config_invalid')


def fields(folder,role):
    path=folder/(role+'.env')
    validate(path)
    allowed=FIELDS[role] | ({"SOURCE_CONCURRENCY"} if role=="service" else set())
    seen={}
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        key,_,value=line.partition('=')
        if (not value or not key.startswith(PREFIX) or key[len(PREFIX):] not in allowed
                or key in seen or value.endswith('\\') or not value.isprintable()):
            raise ValueError('reference_config_invalid')
        if value.startswith("'") and value.endswith("'") and len(value)>=2:
            value=value[1:-1]
        if not value or "'" in value or '\\' in value or value.strip()!=value:
            raise ValueError('reference_config_invalid')
        seen[key]=value
    if role!='common' and not all(PREFIX+key in seen for key in FIELDS[role]):
        raise ValueError('reference_config_missing')
    return seen


def enabled(folder):
    try:
        info=folder.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise ValueError('reference_directory_invalid')
    if not (folder/'common.env').exists() and not (folder/'common.env').is_symlink():
        return False
    value=fields(folder,'common').get(PREFIX+'ENABLED')
    if value not in ('true','false'):
        raise ValueError('reference_enablement_invalid')
    return value=='true'


def selected_mounts(folder):
    values=fields(folder,'common')
    if not int(values.get(PREFIX+'SEARCH_LIMIT','0')):
        return ()
    selected=values.get(PREFIX+'SEARCH_BACKENDS')
    if selected not in ('web','bilibili','web,bilibili'):
        raise ValueError('reference_search_backend_required')
    return tuple(key for key in MOUNTS
                 if ('web' if key==PREFIX+'WEB_KEY' else 'bilibili') in selected.split(','))


def arguments(folder,unit):
    role=ROLES.get(unit)
    if not role or not enabled(folder):
        return []
    result=['--property=EnvironmentFile='+str(folder/'common.env')]
    if role!='common':
        fields(folder,role)
        result.append('--property=EnvironmentFile='+str(folder/(role+'.env')))
    if role=='service':
        for name in selected_mounts(folder):
            path=folder/name
            if path.exists() or path.is_symlink():
                validate(path)
                result.append('--property=LoadCredential='+name+':'+str(path))
    return result


def check_activation(folder):
    if not enabled(folder):
        return False
    from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
    common=fields(folder,'common')
    values={k.removeprefix('SANDBOX_HARNESS_').lower():v for k,v in common.items()}
    values['reference_skill_digests']=json.loads(values.get('reference_skill_digests','{}'))
    switch=ReferenceSwitch(**values)
    if (not switch.complete() or not switch.reference_owners.strip()
            or not switch.reference_switch_file or not switch.reference_switch_file.is_absolute()):
        raise ValueError('reference_activation_incomplete')
    service=fields(folder,'service')
    importer=fields(folder,'sync')
    if not 1<=int(service.get(PREFIX+'SOURCE_CONCURRENCY','4'))<=64:
        raise ValueError('reference_source_concurrency_invalid')
    identities=set()
    for role in ('api','job-worker','gateway'):
        key,value=next(iter(fields(folder,role).items()))
        if service[key]!=value or len(value)<32 or value in identities:
            raise ValueError('reference_caller_mismatch')
        identities.add(value)
    database='sandbox_harness_ali_reference'
    for value,suffix in [(service[PREFIX+'DATABASE_URL'],''),(importer[PREFIX+'IMPORT_DATABASE_URL'],'_import')]:
        url=urlsplit(value.replace('postgresql+asyncpg://','postgresql://',1))
        if (url.scheme!='postgresql' or url.username!=database+suffix or url.path!='/'+database
                or url.hostname!='127.0.0.1' or url.port!=28433 or url.query or url.fragment):
            raise ValueError('reference_database_scope')
    if (service[PREFIX+'OBJECT_ROOT']!=importer[PREFIX+'OBJECT_ROOT']
            or not Path(service[PREFIX+'OBJECT_ROOT']).is_absolute()):
        raise ValueError('reference_object_scope')
    if switch.reference_search_limit:
        for name in selected_mounts(folder):
            path=folder/name
            if not path.exists():
                raise ValueError('reference_search_binding_incomplete')
            validate(path)
            value=path.read_text().removesuffix('\n')
            if not value or not value.isprintable() or value.strip()!=value or path.stat().st_size>8192:
                raise ValueError('reference_search_binding_invalid')
    return True


if __name__=='__main__':
    root=Path(__file__).resolve().parents[2]/'.data/config/reference'
    try:
        if sys.argv[1]=='check':
            sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
            print('enabled' if check_activation(root) else 'disabled')
        else:
            for value in arguments(root,sys.argv[1]):
                print(value)
    except (OSError,ValueError):
        sys.exit('reference_configuration_invalid')
