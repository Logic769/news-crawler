"""Runtime settings for the news API."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

LOG = logging.getLogger(__name__)

_KNOWN_APP_ENVS = ("development", "production", "test")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    db_path: str = "news.db"
    config_path: str = "sources.json"
    api_key: str | None = None
    job_workers: int = 1
    timezone: str = "Asia/Shanghai"
    cors_origins: tuple[str, ...] = ()
    allow_private_urls: bool = False
    max_pending_jobs: int = 50
    extract_allow_browser: bool = False
    require_auth: bool = False
    crawl_lock_file: str | None = None
    outbox_replay_api_enabled: bool = False
    app_env: str = "development"

    @classmethod
    def from_env(cls) -> Settings:
        db_path = os.getenv("NEWS_DB") or os.getenv("DB_PATH") or "news.db"
        config_path = os.getenv("NEWS_CONFIG") or "sources.json"
        api_key = os.getenv("NEWS_API_KEY", "").strip() or None
        app_env = os.getenv("APP_ENV", "").strip().lower() or "development"
        origins = tuple(
            item.strip()
            for item in os.getenv("NEWS_CORS_ORIGINS", "").split(",")
            if item.strip()
        )
        tz_raw = os.getenv("NEWS_TIMEZONE", "Asia/Shanghai").strip() or "Asia/Shanghai"
        try:
            ZoneInfo(tz_raw)
        except Exception as exc:
            # 显式配置的时区非法时启动即失败，避免运行期静默回退把墙钟写错。
            raise ValueError(f"NEWS_TIMEZONE 非法时区: {tz_raw!r}（{exc}）") from exc
        settings = cls(
            db_path=db_path,
            config_path=config_path,
            api_key=api_key,
            job_workers=max(1, _env_int("NEWS_JOB_WORKERS", 1)),
            timezone=tz_raw,
            cors_origins=origins,
            allow_private_urls=_env_bool("NEWS_ALLOW_PRIVATE_URLS"),
            max_pending_jobs=max(1, _env_int("NEWS_MAX_PENDING_JOBS", 50)),
            extract_allow_browser=_env_bool("NEWS_EXTRACT_ALLOW_BROWSER"),
            require_auth=_env_bool("NEWS_REQUIRE_AUTH"),
            crawl_lock_file=os.getenv("CRAWL_LOCK_FILE", "").strip()
            or str(Path(db_path).parent / ".crawl.lock"),
            outbox_replay_api_enabled=_env_bool("NEWS_OUTBOX_REPLAY_API_ENABLED"),
            app_env=app_env,
        )
        validate_production_settings(settings)
        return settings


def validate_production_settings(settings: Settings) -> None:
    """Fail fast in production when the API would start without authentication."""
    app_env = (settings.app_env or "").strip().lower()
    if app_env not in _KNOWN_APP_ENVS:
        LOG.warning(
            "APP_ENV=%r 未知（可选 development/production/test），按非 production 处理",
            app_env,
        )
    if app_env != "production":
        return
    api_key = settings.api_key or ""
    if api_key.strip():
        return
    raise ValueError(
        "APP_ENV=production 时必须设置非空的 NEWS_API_KEY，拒绝以无鉴权方式启动 API"
    )
