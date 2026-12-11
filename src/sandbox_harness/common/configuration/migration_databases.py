"""Root-only database URLs used by explicit schema migration tools."""
from __future__ import annotations

import os


MIGRATION_DOMAINS=("accounts","core","media","sites","gpu")


def migration_database_urls()->dict[str,str]:
    values={}
    for domain in MIGRATION_DOMAINS:
        value=os.getenv(f"SANDBOX_HARNESS_{domain.upper()}_MIGRATION_DATABASE_URL")
        if not value:raise ValueError("migration_database_connection_missing:"+domain)
        values[domain]=value
    return values
