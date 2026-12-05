"""Read-only cross-domain view used only to build public task projections."""
from .api_repositories import ApiRepositories, MEDIA_METHODS, SITE_METHODS


class TaskProjectionRepositories:
    execution_stage = staticmethod(ApiRepositories.execution_stage)
    project_turn_stages = ApiRepositories.project_turn_stages

    def __init__(self, core, media, sites):
        self.core, self.media, self.sites = core, media, sites

    def __getattr__(self, name):
        if name in MEDIA_METHODS:
            return getattr(self.media, name)
        if name in SITE_METHODS:
            return getattr(self.sites, name)
        if not name.startswith("_") and hasattr(type(self.core), name):
            return getattr(self.core, name)
        raise AttributeError(name)

    async def initialize(self):
        for repository in (self.core, self.media, self.sites):
            await repository.initialize()

    async def close(self):
        for repository in (self.sites, self.media, self.core):
            await repository.close()
