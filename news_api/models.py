"""Pydantic request/response models for the public API."""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

JobType = Literal["crawl", "extract"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]


class JobCreate(BaseModel):
    """Create an asynchronous crawl or single-URL extraction job."""

    model_config = ConfigDict(extra="forbid")

    type: JobType
    source: str | None = Field(default=None, max_length=100)
    url: str | None = Field(default=None, max_length=2048)
    days: int | None = Field(default=None, ge=1, le=365)
    since: dt.date | None = None
    force: bool = False
    limit_per_source: int | None = Field(default=None, ge=1, le=1000)
    workers: int | None = Field(default=None, ge=1, le=16)

    @field_validator("source")
    @classmethod
    def _normalize_source(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
            raise ValueError("url 不允许包含控制字符")
        if not re.match(r"^https?://", value, re.IGNORECASE):
            raise ValueError("url 必须是 http:// 或 https:// 开头")
        try:
            parts = urlsplit(value)
        except ValueError as exc:
            raise ValueError(f"url 格式不合法: {exc}") from exc
        if parts.username is not None or parts.password is not None:
            raise ValueError("url 不允许包含用户信息(user:pass@)")
        if not parts.hostname:
            raise ValueError("url 缺少主机名")
        return value

    @model_validator(mode="after")
    def _check_type_fields(self) -> JobCreate:
        if self.type == "extract":
            if not self.url:
                raise ValueError("extract 任务必须提供 url")
            # extract 只抓单个 URL，crawl 的窗口/并发/批量参数对它无意义；
            # 显式传入（而非默认值）时一律拒绝，避免静默忽略造成预期落空。
            crawl_only = {"days", "since", "force", "limit_per_source", "workers"}
            extra = sorted(
                field
                for field in crawl_only & set(self.model_fields_set)
                if getattr(self, field) not in (None, False)
            )
            if extra:
                raise ValueError(f"extract 任务不接受字段：{extra}")
        elif self.url:
            raise ValueError("crawl 任务不接受 url 字段")
        return self


class ArticleOut(BaseModel):
    id: str
    source: str
    url: str
    title: str
    list_title: str
    author: str
    published_at: str | None = None
    published_at_utc: str | None = None
    published_raw: str
    publish_time_source: str = ""
    publish_time_raw: str = ""
    list_publish_time: str = ""
    title_source: str = ""
    # 项目申报列表特化字段：新闻站点为空字符串。
    deadline: str = ""
    deadline_raw: str = ""
    project_status: str = ""
    timezone: str
    content: str | None = None
    # 保留段落换行的原始正文：只在详情返回，列表接口（include_content=false）为 null。
    raw_content: str | None = None
    # 清洗后的正文 HTML（白名单标签/属性）：只在详情返回，前端据此渲染富文本。
    body_html: str | None = None
    content_length: int = 0
    images: list[str] = Field(default_factory=list)
    status: str
    error: str | None = None
    fetched_at: str | None = None
    updated_at: str | None = None
    # WP3 兼容增补（全部可空，旧客户端可忽略）：分析输入指纹与最近运行。
    analysis_hash: str | None = None
    analysis_hash_version: str | None = None
    body_content_hash: str | None = None
    last_run_id: str | None = None
    ingested_event_seq: int | None = None


class PageMeta(BaseModel):
    page: int
    page_size: int
    total: int
    total_pages: int
    has_next: bool


class ArticleListResponse(BaseModel):
    data: list[ArticleOut]
    meta: PageMeta


class ArchiveOut(BaseModel):
    id: int
    article_id: str
    source: str
    url: str
    kind: str
    size_bytes: int
    content_type: str
    created_at: str
    download_url: str


class ArchiveListResponse(BaseModel):
    data: list[ArchiveOut]
    meta: dict[str, Any]


class SourceOut(BaseModel):
    source: str
    total: int
    ok: int
    latest_published_at: str | None = None
    latest_updated_at: str | None = None


class SourceListResponse(BaseModel):
    data: list[SourceOut]


class StatsOut(BaseModel):
    total: int
    by_status: dict[str, int]
    sources: int
    latest_published_at: str | None = None
    generated_at: str


class JobOut(BaseModel):
    id: str
    type: str
    status: JobStatus
    request: dict[str, Any]
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class JobCreateResponse(BaseModel):
    data: JobOut


class JobListResponse(BaseModel):
    data: list[JobOut]
    meta: PageMeta


class SiteConfigOut(BaseModel):
    """Admin-facing view of one crawler source; never includes api headers."""

    name: str
    list_url: str = ""
    category: str = ""
    region: str = ""
    timezone: str = ""
    render: bool = False
    enabled: bool = True
    item_xpath: str = ""
    title_xpath: str = ""
    url_xpath: str = ""
    date_xpath: str = ""
    has_api: bool = False


class SiteConfigListResponse(BaseModel):
    data: list[SiteConfigOut]


class SiteConfigCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    list_url: str = Field(min_length=1, max_length=2048)
    category: str = Field(default="", max_length=50)
    region: str = Field(default="", max_length=100)
    timezone: str = Field(default="Asia/Shanghai", max_length=100)
    render: bool = False
    enabled: bool = True
    item_xpath: str = Field(default="//li", max_length=1000)
    title_xpath: str = Field(default=".//a", max_length=1000)
    url_xpath: str = Field(default=".//a/@href", max_length=1000)
    date_xpath: str = Field(default="", max_length=1000)

    @field_validator("list_url")
    @classmethod
    def _validate_list_url(cls, value: str) -> str:
        value = value.strip()
        if not re.match(r"^https?://", value, re.IGNORECASE):
            raise ValueError("list_url 必须是 http:// 或 https:// 开头")
        return value


class SiteConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_url: str | None = Field(default=None, max_length=2048)
    category: str | None = Field(default=None, max_length=50)
    region: str | None = Field(default=None, max_length=100)
    timezone: str | None = Field(default=None, max_length=100)
    render: bool | None = None
    enabled: bool | None = None
    item_xpath: str | None = Field(default=None, max_length=1000)
    title_xpath: str | None = Field(default=None, max_length=1000)
    url_xpath: str | None = Field(default=None, max_length=1000)
    date_xpath: str | None = Field(default=None, max_length=1000)

    @field_validator("list_url")
    @classmethod
    def _validate_list_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not re.match(r"^https?://", value, re.IGNORECASE):
            raise ValueError("list_url 必须是 http:// 或 https:// 开头")
        return value


class OutboxReplayRequest(BaseModel):
    """WP2 outbox dead replay request (dry_run always allowed; mutate is gated)."""

    model_config = ConfigDict(extra="forbid")

    event_ids: list[str] = Field(default_factory=list, max_length=100)
    dry_run: bool = True

    @field_validator("event_ids")
    @classmethod
    def _validate_event_ids(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            text = str(item).strip()
            if not text or len(text) > 128:
                raise ValueError("event_id 长度必须在 1-128 之间")
            if text not in cleaned:
                cleaned.append(text)
        return cleaned


class HealthOut(BaseModel):
    status: str
    api_version: str
    database: str
    articles: int
    time: str
