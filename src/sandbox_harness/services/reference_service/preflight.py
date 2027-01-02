"""Local checks only. Never print private values or contact an upstream."""
import argparse
import json
import os
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import SettingsError

from .main import service_settings
from .packages import InvalidPackage,inspect_export


def readiness(settings, archive):
    root=settings.reference_object_root
    present=bool(archive and archive.is_file() and not archive.is_symlink())
    verified=False
    if present:
        try:
            verified=inspect_export(archive)['scope']=='all'
        except InvalidPackage:
            pass
    keys=[value.get_secret_value() if value else '' for value in
          (settings.reference_api_key,settings.reference_gateway_key,settings.reference_worker_key)]
    return {
        'admission_enabled':settings.enabled(),
        'audience_configured':bool(settings.reference_owners.strip()),
        'service_identities':len(set(keys))==3 and all(len(key)>=32 for key in keys),
        'database_configured':bool(settings.reference_database_url),
        'nonce_cache_configured':bool(settings.reference_nonce_redis_url),
        'private_store_present':bool(root and root.is_absolute() and root.resolve()==root
                                     and root.is_dir() and not root.stat().st_mode & 0o077
                                     and os.access(root,os.R_OK|os.X_OK)),
        'export_present':present,
        'full_export_verified':verified,
        'bundle_pair_complete':settings.complete(),
        'search_quota_configured':bool(settings.search_sources()),
        'web_identity':bool(settings.reference_web_key),
        'bili_identity':bool(settings.reference_bili_key and settings.reference_bili_secret
                             and settings.reference_bili_source),
    }


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--export',type=Path)
    args=parser.parse_args()
    try:
        settings=service_settings()
        checks=readiness(settings,args.export)
    except (OSError,RuntimeError,ValueError,ValidationError,SettingsError):
        parser.exit(2,'reference_configuration_invalid\n')
    print(json.dumps(checks,sort_keys=True))
    required={k for k in checks if k not in ('web_identity','bili_identity','search_quota_configured')}
    if settings.reference_search_limit:
        required.add('search_quota_configured')
        for source,check in [('web','web_identity'),('bilibili','bili_identity')]:
            if source in settings.search_sources():
                required.add(check)
    return 0 if all(checks[k] for k in required) else 1


if __name__=='__main__':
    raise SystemExit(main())
