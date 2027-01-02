"""Host-only admission boundary. Recovery callers must also validate the original receipt."""
import os
import re
from pathlib import Path
import stat
from typing import Literal

from pydantic import Field, StrictBool, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# Only stable source names cross the Sandbox boundary.
WEB_SOURCES=('web','moegirl','bwiki','images','bilibili_web','bilibili_opus_web','douyin','xiaohongshu')
STATION_SOURCES=('bilibili','bilibili_opus')


class ReferenceSwitch(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SANDBOX_HARNESS_", env_file=None,
                                      extra="ignore", hide_input_in_errors=True)
    reference_enabled: StrictBool = Field(False, description="允许此部署启用素材检索，缺省关闭。")
    reference_switch_file: Path | None = Field(None, description="每次新请求检查的本机只读运维开关。")

    reference_owners: str = Field("",repr=False,description="允许读取共享素材的精确 owner ID 列表，逗号分隔，默认不开放。")
    reference_port: int = Field(24831,ge=1024,le=65535,description="本机素材服务端口。")

    reference_search_limit: int = Field(0,ge=0,le=10000,description="每个会话可使用的外部查询次数，零表示禁止外部查询。")

    reference_search_backends: Literal['','web','bilibili','web,bilibili'] = Field(
        '',description="明确启用的检索后端。未配置时不开放外部检索。")

    reference_code_digest: str = Field("",pattern=r"^$|^[a-f0-9]{64}$",description="可选检索代码包的签名版本摘要。")
    reference_content_digest: str = Field("",pattern=r"^$|^[a-f0-9]{64}$",description="配套的可选检索内容包摘要。")
    reference_skill_digests: dict[str,str] = Field(default_factory=dict,
        description="随检索内容包发布的系统 Skill 摘要集合，缺项不启用。")

    def select(self, owner_id, code, content, *, account_owner='', browser_owner=''):
        """Freeze one complete pair at admission. The default pair stays clean."""
        if ((code and code == self.reference_code_digest) or
                (content and content == self.reference_content_digest)):
            raise ValueError("reference_bundle_default_conflict")
        if self.admit(owner_id, account_owner=account_owner, browser_owner=browser_owner):
            if not self.complete():
                raise ValueError("reference_bundle_unavailable")
            return self.reference_code_digest, self.reference_content_digest
        return code, content

    def complete(self):
        return (bool(self.reference_code_digest and self.reference_content_digest)
                and set(self.reference_skill_digests) == {
                    "vela-reference", "vela-template", "vela-cast", "vela-research",
                    "vela-shot-plan", "vela-screenwriting", "vela-cut-review"}
                and all(re.fullmatch("[a-f0-9]{64}", d) for d in self.reference_skill_digests.values()))

    def grant(self, owner_id, code, content, *, restricted=False):
        code_matches = bool(code and code == self.reference_code_digest)
        content_matches = bool(content and content == self.reference_content_digest)
        if not code_matches and not content_matches:
            return {}
        if not (code_matches and content_matches and self.complete() and self.visible(owner_id, restricted=restricted)):
            raise ValueError("reference_bundle_unavailable")
        return dict(self.reference_skill_digests)

    def admit(self, owner_id: str, *, account_owner: str, browser_owner: str = "") -> bool:
        """New browser/Turn admission. Anonymous sessions also have an owner ID."""
        mode = self.audience()
        if mode == "everyone":
            return bool(owner_id and owner_id in (browser_owner, account_owner))
        if mode == "authenticated":
            return bool(owner_id and owner_id == account_owner)
        return bool(mode == "on" and owner_id and owner_id in self.reference_owners.split(","))

    def visible(self, owner_id: str, *, restricted=False) -> bool:
        """Recheck an already admitted owner on signed calls and frozen work."""
        return self.admit(owner_id, browser_owner=owner_id,
                          account_owner="" if restricted else owner_id)

    def search_sources(self) -> tuple[str,...]:
        if not self.reference_search_limit:
            return ()
        backends=self.reference_search_backends.split(',')
        return ((WEB_SOURCES if 'web' in backends else ())
                + (STATION_SOURCES if 'bilibili' in backends else ()))

    def routes(self, owner_id: str) -> tuple[str, ...]:
        if not self.visible(owner_id):
            return ()
        base=("/v1/references/search","/v1/references/resolve","/v1/references/import","/v1/references/sources")
        if 'bilibili' in self.search_sources():
            base=(*base,"/v1/references/video","/v1/references/clip")
        return (*base,"/v1/references/discover") if self.search_sources() else base

    @field_validator("reference_enabled", mode="before")
    @classmethod
    def explicit_opt_in(cls, value):
        return value is True or value == "true"

    def enabled(self) -> bool:
        return self.audience() != "off"

    def audience(self) -> Literal["off", "on", "authenticated", "everyone"]:
        path = self.reference_switch_file
        if not self.reference_enabled or path is None or not path.is_absolute():
            return "off"
        try:
            if path.resolve(strict=True) != path:
                return "off"
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022):
                    return "off"
                value = os.read(fd, 32)
                if value in (b"everyone", b"everyone\n"):
                    return "everyone"
                if value in (b"authenticated", b"authenticated\n"):
                    return "authenticated"
                return "on" if value in (b"on", b"on\n") else "off"
            finally:
                os.close(fd)
        except (OSError, RuntimeError, ValueError):
            return "off"

    def permits(self, action: str, *, accepted: bool = False) -> bool:
        if action in {"status", "reconcile", "cancel", "collect", "cleanup"}:
            return accepted
        return action in {"new", "submit", "activate"} and self.enabled()
