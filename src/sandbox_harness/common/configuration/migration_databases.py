"""Root-only database URLs used by explicit schema migration tools."""
from __future__ import annotations

import os

from .databases import DatabaseSettings


def migration_database_urls()->dict[str,str]:
    runtime=DatabaseSettings()._configured()
    return {domain:os.getenv(
        f"SANDBOX_HARNESS_{domain.upper()}_MIGRATION_DATABASE_URL",url)
        for domain,url in runtime.items()}
