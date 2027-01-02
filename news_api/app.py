"""FastAPI application exposing the news-crawler read model and jobs."""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import secrets
import threading
import time
import urllib.parse
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

import analysis_contract
import article_archive
import news_crawler
import outbox
from news_api import __version__, config_store
from news_api.db import (
    count_articles,
    get_article,
    get_run,
    list_runs,
    list_sources,
    load_timezones,
    normalize_changes_created_since,
    normalize_changes_since,
    ping_database,
    query_articles,
    query_changes,
    stats,
)
from news_api.jobs import JobManager, JobQueueFull
from news_api.models import (
    ArchiveListResponse,
    ArticleListResponse,
    ArticleOut,
    HealthOut,
    JobCreate,
    JobCreateResponse,
    JobListResponse,
    JobOut,
    OutboxReplayRequest,
    SiteConfigCreate,
    SiteConfigListResponse,
    SiteConfigOut,
    SiteConfigUpdate,
    SourceListResponse,
    StatsOut,
)
from news_api.netguard import UnsafeUrlError, ensure_url_allowed
from news_api.settings import Settings, validate_production_settings
from news_api.timeutil import normalize_db_bound, resolve_timezone

LOG = logging.getLogger("news_api")

# health 的 COUNT(*) 缓存需要锁：多个请求同时发现缓存过期时，只允许一个真正
# 执行全表计数，其余复用刚写回的结果。
_HEALTH_COUNT_LOCK = threading.Lock()


def _cors_headers_for(request: Request) -> dict[str, str] | None:
    """Return CORS headers for responses produced outside CORSMiddleware.

    Starlette calls the generic Exception handler from ServerErrorMiddleware,
    which sits outside user middleware, so a 500 response would otherwise miss
    the CORS headers that normal responses get. Keep the same origin allow-list.
    """
    origin = request.headers.get("origin")
    if not origin:
        return None
    allowed = request.app.state.settings.cors_origins
    if "*" in allowed:
        return {"Access-Control-Allow-Origin": "*"}
    if origin in allowed:
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
    return None


def require_api_key(request: Request) -> None:
    settings: Settings = request.app.state.settings
    expected = settings.api_key
    if not expected:
        if settings.require_auth:
            raise HTTPException(
                status_code=401,
                detail="服务未设置 NEWS_API_KEY，已按 NEWS_REQUIRE_AUTH 拒绝未鉴权访问",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return
    provided = request.headers.get("x-api-key", "").strip()
    if not provided:
        auth = request.headers.get("authorization", "").strip()
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
    if not provided or not secrets.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(
            status_code=401,
            detail="缺少或无效的 API Key",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _attachment_disposition(filename: str) -> str:
    """构造 attachment 头，兼容非 ASCII 文件名。

    HTTP 头只能承载 latin-1：`filename="..."` 里出现中文/全角字符会让 Starlette
    在响应编码阶段抛 UnicodeEncodeError（表现为 500）。这里给两份名字：
    `filename` 放纯 ASCII 兜底（非 ASCII 与引号替换成下划线），
    `filename*` 按 RFC 5987 放 UTF-8 百分号编码的原始名字，现代浏览器优先用后者。
    """
    fallback = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in filename
    )
    # 全被替换成下划线时兜底名不唯一（「公告abc」和「通知abc」都成了 __abc...），
    # 同一浏览器下载多个归档会互相覆盖/重名。用原始名的短哈希做区分，保证
    # 不同 filename 得到不同 fallback。只有真的含非 ASCII 时才加，避免把
    # 正常文件名也改得面目全非。
    if fallback != filename:
        digest = hashlib.sha256(filename.encode("utf-8")).hexdigest()[:8]
        stem, dot, suffix = fallback.rpartition(".")
        fallback = f"{stem or fallback}-{digest}{dot}{suffix}" if dot else f"{fallback}-{digest}"
    quoted = urllib.parse.quote(filename, safe="")
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quoted}"


def _timezones(request: Request) -> tuple[dict[str, str], str]:
    settings: Settings = request.app.state.settings
    return load_timezones(settings.config_path, settings.timezone), settings.timezone


def _validate_admin_list_url(value: str | None, settings: Settings) -> None:
    """Admin 可配的 list_url 会进入 crawler 的 trusted origin，必须先过 SSRF 校验。"""
    if value is None:
        return
    try:
        ensure_url_allowed(value, allow_private=settings.allow_private_urls)
    except UnsafeUrlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _bound(value: str | None, tz_name: str, *, end_of_day: bool) -> str | None:
    if not value:
        return None
    try:
        return normalize_db_bound(value, tz_name, end_of_day)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"时间参数不合法: {value}") from exc


def _wall_bound(value: str | None, *, end_of_day: bool) -> str | None:
    """项目截止时间边界：deadline 存的是站点墙钟，不做时区换算。"""
    if not value:
        return None
    raw = value.strip()
    try:
        if len(raw) == 10:
            day = dt.date.fromisoformat(raw)
            return f"{day.isoformat()} {'23:59:59' if end_of_day else '00:00:00'}"
        parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"时间参数不合法: {value}") from exc
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def _safe_validation_details(errors: Any) -> list[dict[str, Any]]:
    """Whitelist validation errors to loc/type/msg and mask sensitive fields.

    Pydantic errors include the raw ``input``, ``ctx`` and ``url`` fields; those
    can echo passwords/tokens back into the response (and downstream logs).
    """
    details: list[dict[str, Any]] = []
    for error in errors or []:
        if not isinstance(error, dict):
            continue
        raw_loc = error.get("loc", ())
        if isinstance(raw_loc, (list, tuple)):
            loc_items = list(raw_loc)
        else:
            loc_items = [raw_loc]
        loc: list[Any] = []
        for item in loc_items:
            if isinstance(item, str) and analysis_contract.is_sensitive_field_name(item):
                loc.append("<redacted>")
            elif isinstance(item, (str, int)):
                loc.append(item)
            else:
                loc.append(str(item))
        details.append(
            {
                "loc": loc,
                "type": str(error.get("type") or "value_error"),
                "msg": analysis_contract.sanitize_error_summary(
                    error.get("msg", ""), limit=300
                ),
            }
        )
    return details


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    validate_production_settings(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        validate_production_settings(settings)
        Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = news_crawler.init_db(settings.db_path)
        conn.close()
        manager = JobManager(settings)
        app.state.settings = settings
        app.state.jobs = manager
        if not settings.api_key:
            if settings.require_auth:
                LOG.warning(
                    "NEWS_API_KEY 未设置且 NEWS_REQUIRE_AUTH=1：业务接口将返回 401"
                )
            else:
                LOG.warning(
                    "NEWS_API_KEY 未设置：/v1 接口无鉴权，仅在可信网络中暴露"
                )
        timezones = load_timezones(settings.config_path, settings.timezone)
        foreign = sorted({tz for tz in timezones.values() if tz != settings.timezone})
        if foreign:
            LOG.warning(
                "站点时区 %s 与 NEWS_TIMEZONE=%s 不一致：列表排序按站点本地墙钟，时间过滤按真实时刻(UTC)",
                ",".join(foreign),
                settings.timezone,
            )
        manager.start()
        try:
            yield
        finally:
            manager.shutdown()

    app = FastAPI(
        title="news-crawler API",
        version=__version__,
        description="新闻抓取与标准结构化查询接口",
        lifespan=lifespan,
    )
    app.state.settings = settings

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["*"],
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": "http_error",
                    "status": exc.status_code,
                    "message": analysis_contract.sanitize_log_text(
                        exc.detail, limit=1000
                    ),
                }
            },
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        # 兜底：未捕获异常也必须返回统一的 JSON 错误体，而不是 Starlette
        # 默认的纯文本 "Internal Server Error"（下游无法按 code 处理）。
        LOG.exception("未处理异常: %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "status": 500,
                    "message": "服务器内部错误",
                }
            },
            headers=_cors_headers_for(request),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "status": 422,
                    "message": "请求参数不合法",
                    "details": _safe_validation_details(exc.errors()),
                }
            },
        )

    auth = [Depends(require_api_key)]

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {
            "name": "news-crawler API",
            "version": __version__,
            "docs": "/docs",
            "openapi": "/openapi.json",
            "health": "/v1/health",
        }

    @app.get("/v1/health", response_model=HealthOut)
    def health(request: Request) -> Any:
        runtime: Settings = request.app.state.settings
        state = request.app.state
        try:
            # 先做 O(1) 的存活探测：数据库不可用时立刻 503，不受计数缓存影响。
            ping_database(runtime.db_path)
            database = "ok"
            # COUNT(*) 是全表扫描，健康检查又无需鉴权，任何客户端都能靠高频
            # 轮询把数据库打满。这里只缓存计数结果 30s，存活状态仍然每次实测。
            cached = getattr(state, "health_count_cache", None)
            now = time.monotonic()
            if cached is None or now - cached[0] >= 30:
                with _HEALTH_COUNT_LOCK:
                    # 锁内二次检查：并发请求同时看到过期时，只让第一个计数。
                    cached = getattr(state, "health_count_cache", None)
                    now = time.monotonic()
                    if cached is None or now - cached[0] >= 30:
                        total = count_articles(runtime.db_path)
                        state.health_count_cache = (now, total)
                    else:
                        total = cached[1]
            else:
                total = cached[1]
        except Exception as exc:  # noqa: BLE001 - health reports degradation
            LOG.warning("健康检查读取数据库失败: %s", exc)
            total = 0
            database = "error"
        payload = {
            "status": "ok",
            "api_version": __version__,
            "database": database,
            "articles": total,
            "time": dt.datetime.now(resolve_timezone(runtime.timezone))
            .replace(microsecond=0)
            .isoformat(),
        }
        if database != "ok":
            return JSONResponse(
                status_code=503,
                content={
                    "error": {
                        "code": "database_unavailable",
                        "status": 503,
                        "message": "数据库不可用",
                    }
                },
            )
        return payload

    @app.get(
        "/v1/articles",
        response_model=ArticleListResponse,
        dependencies=auth,
    )
    def articles(
        request: Request,
        status: str = Query(
            "ok", pattern="^(ok|old|duplicate|no_content|unknown_date|error|all)$"
        ),
        source: str | None = Query(None, max_length=100),
        published_from: str | None = Query(None, max_length=40),
        published_to: str | None = Query(None, max_length=40),
        deadline_from: str | None = Query(None, max_length=40),
        deadline_to: str | None = Query(None, max_length=40),
        q: str | None = Query(None, max_length=200),
        page: int = Query(1, ge=1),
        page_size: int = Query(20, ge=1, le=100),
        order: str = Query(
            "published_desc",
            pattern="^(published_desc|published_asc|updated_desc|deadline_desc|deadline_asc)$",
        ),
        include_content: bool = False,
    ) -> dict[str, Any]:
        timezones, default_tz = _timezones(request)
        data, meta = query_articles(
            request.app.state.settings.db_path,
            status=status,
            source=source,
            published_from=_bound(published_from, default_tz, end_of_day=False),
            published_to=_bound(published_to, default_tz, end_of_day=True),
            deadline_from=_wall_bound(deadline_from, end_of_day=False),
            deadline_to=_wall_bound(deadline_to, end_of_day=True),
            q=q,
            page=page,
            page_size=page_size,
            order=order,
            include_content=include_content,
            timezones=timezones,
            default_tz=default_tz,
        )
        return {"data": data, "meta": meta}

    @app.get(
        "/v1/articles/changes",
        dependencies=auth,
    )
    def article_changes(
        request: Request,
        cursor: int | None = Query(None, ge=0),
        updated_since: str | None = Query(None, max_length=40),
        after_updated_at: str | None = Query(None, max_length=40),
        after_article_id: str | None = Query(None, max_length=64),
        created_since: str | None = Query(None, max_length=40),
        limit: int = Query(100, ge=1, le=500),
        overlap_seconds: int = Query(0, ge=0, le=86400),
        overlap_events: int = Query(0, ge=0, le=1000),
        status: str = Query(
            "ok", pattern="^(ok|old|duplicate|no_content|unknown_date|error|all)$"
        ),
        include_content: bool = False,
        namespace: str | None = Query(None, max_length=64),
    ) -> dict[str, Any]:
        if cursor is not None and updated_since is not None:
            raise HTTPException(status_code=400, detail="cursor 与 updated_since 不能同时提供")
        if after_article_id and not after_updated_at:
            raise HTTPException(status_code=400, detail="after_article_id 需要配合 after_updated_at")
        if after_updated_at and updated_since is None:
            raise HTTPException(status_code=400, detail="after_updated_at 需要配合 updated_since")
        if created_since and updated_since is not None:
            raise HTTPException(status_code=400, detail="created_since 仅用于 cursor 模式")
        try:
            since_norm = (
                normalize_changes_since(updated_since) if updated_since is not None else None
            )
            after_norm = (
                normalize_changes_since(after_updated_at) if after_updated_at else None
            )
            created_norm = (
                normalize_changes_created_since(created_since) if created_since else None
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            ns = analysis_contract.validate_namespace(
                namespace if namespace is not None else analysis_contract.get_namespace()
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        timezones, default_tz = _timezones(request)
        data, meta = query_changes(
            request.app.state.settings.db_path,
            cursor=cursor,
            updated_since=since_norm,
            after_updated_at=after_norm,
            after_article_id=after_article_id,
            created_since=created_norm,
            limit=limit,
            overlap_seconds=overlap_seconds,
            overlap_events=overlap_events,
            status=status,
            include_content=include_content,
            namespace=ns,
            timezones=timezones,
            default_tz=default_tz,
        )
        return {"data": data, "meta": meta}

    @app.get(
        "/v1/articles/{article_id}",
        response_model=ArticleOut,
        dependencies=auth,
    )
    def article_detail(article_id: str, request: Request) -> dict[str, Any]:
        timezones, default_tz = _timezones(request)
        article = get_article(
            request.app.state.settings.db_path,
            article_id,
            timezones=timezones,
            default_tz=default_tz,
        )
        if article is None:
            raise HTTPException(status_code=404, detail="文章不存在")
        return article

    @app.get(
        "/v1/articles/{article_id}/archives",
        response_model=ArchiveListResponse,
        dependencies=auth,
    )
    def article_archives(article_id: str, request: Request) -> dict[str, Any]:
        """列出某篇文章的原文快照（最新在前），供追溯与核对。"""
        items = article_archive.list_archives(
            request.app.state.settings.db_path, article_id
        )
        for item in items:
            item["download_url"] = f"/v1/archives/{item['id']}"
        return {"data": items, "meta": {"total": len(items)}}

    @app.get("/v1/archives/{archive_id}", dependencies=auth)
    def download_archive(archive_id: int, request: Request) -> Response:
        """下载解压后的原文快照；文件名带上文章与归档类型便于人工核对。"""
        try:
            item, data = article_archive.get_archive(
                request.app.state.settings.db_path, archive_id
            )
        except article_archive.ArticleArchiveError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        suffix = {
            "raw_html": ".html",
            "body_html": ".html",
            "api_response": ".json",
        }.get(str(item.get("kind")), ".txt")
        filename = f"{item['article_id']}_{item['kind']}{suffix}"
        return Response(
            content=data,
            media_type=str(item.get("content_type") or "application/octet-stream"),
            headers={
                # HTTP header 只能是 latin-1，article_id 若含非 ASCII 字符，
                # 直接拼进 filename="" 会让 Starlette 在编码阶段抛错变成 500。
                # 按 RFC 5987 同时给 ASCII 兜底名和 UTF-8 的 filename*。
                "Content-Disposition": _attachment_disposition(filename),
                "X-Archive-SHA256": str(item.get("sha256") or ""),
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/v1/sources", response_model=SourceListResponse, dependencies=auth)
    def sources(request: Request) -> dict[str, Any]:
        timezones, default_tz = _timezones(request)
        return {
            "data": list_sources(
                request.app.state.settings.db_path,
                timezones=timezones,
                default_tz=default_tz,
            )
        }

    @app.get("/v1/stats", response_model=StatsOut, dependencies=auth)
    def statistics(request: Request) -> dict[str, Any]:
        return stats(
            request.app.state.settings.db_path,
            default_tz=request.app.state.settings.timezone,
        )

    @app.get("/v1/runs", dependencies=auth)
    def runs(
        request: Request,
        status: str | None = Query(
            None, pattern="^(running|succeeded|partial|failed|aborted|skipped)$"
        ),
        page: int = Query(1, ge=1, le=1_000_000),
        page_size: int = Query(50, ge=1, le=200),
    ) -> dict[str, Any]:
        data, total = list_runs(
            request.app.state.settings.db_path,
            status=status,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {
            "data": data,
            "meta": {
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": total_pages,
                "has_next": page * page_size < total,
            },
        }

    @app.get("/v1/runs/{run_id}", dependencies=auth)
    def run_detail(run_id: str, request: Request) -> dict[str, Any]:
        run = get_run(request.app.state.settings.db_path, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="运行记录不存在")
        return run

    @app.get("/v1/outbox/summary", dependencies=auth)
    def outbox_summary_route(request: Request) -> dict[str, Any]:
        return {"data": outbox.outbox_summary(request.app.state.settings.db_path)}

    @app.get("/v1/outbox/dead", dependencies=auth)
    def outbox_dead_route(
        request: Request,
        limit: int = Query(50, ge=1, le=1000),
        event_id: Annotated[list[str] | None, Query()] = None,
    ) -> dict[str, Any]:
        rows = outbox.list_dead_events(
            request.app.state.settings.db_path,
            event_ids=event_id or None,
            limit=limit,
        )
        return {
            "data": rows,
            "meta": {"count": len(rows), "limit": limit},
        }

    @app.post("/v1/outbox/replay", dependencies=auth)
    def outbox_replay_route(
        payload: OutboxReplayRequest, request: Request
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        if not payload.event_ids:
            raise HTTPException(status_code=400, detail="event_ids 不能为空")
        if payload.dry_run:
            plan = outbox.plan_replay_dead(
                settings.db_path, event_ids=payload.event_ids, limit=100
            )
            return {"data": plan}
        if not settings.outbox_replay_api_enabled:
            raise HTTPException(
                status_code=403,
                detail="outbox replay API 已关闭（NEWS_OUTBOX_REPLAY_API_ENABLED=0）；仅 dry_run 可用",
            )
        result = outbox.replay_dead_events(
            settings.db_path, event_ids=payload.event_ids, dry_run=False, limit=100
        )
        return {"data": result}

    # ---- 站点配置管理：管理台通过 news-insight 代理调用，最终落盘到 crawler 的
    # sources.local.json。响应有意不返回 api.headers，避免把接口源密钥带到浏览器。
    @app.get(
        "/v1/admin/sites", response_model=SiteConfigListResponse, dependencies=auth
    )
    def admin_list_sites(request: Request) -> dict[str, Any]:
        try:
            sites = config_store.list_sites(request.app.state.settings.config_path)
        except (OSError, ValueError) as exc:
            LOG.warning(
                "读取站点配置失败: %s",
                analysis_contract.sanitize_log_text(f"{type(exc).__name__}: {exc}"),
            )
            raise HTTPException(status_code=500, detail="读取站点配置失败") from exc
        return {"data": sites}

    @app.post(
        "/v1/admin/sites", response_model=SiteConfigOut, status_code=201, dependencies=auth
    )
    def admin_create_site(payload: SiteConfigCreate, request: Request) -> dict[str, Any]:
        settings = request.app.state.settings
        _validate_admin_list_url(payload.list_url, settings)
        try:
            return config_store.create_site(
                settings.config_path,
                payload.model_dump(),
                admin_managed=not settings.allow_private_urls,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OSError as exc:
            LOG.warning(
                "写入站点配置失败: %s",
                analysis_contract.sanitize_log_text(f"{type(exc).__name__}: {exc}"),
            )
            raise HTTPException(status_code=500, detail="写入站点配置失败") from exc

    @app.put(
        "/v1/admin/sites/{name}", response_model=SiteConfigOut, dependencies=auth
    )
    def admin_update_site(
        name: str, payload: SiteConfigUpdate, request: Request
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        _validate_admin_list_url(payload.list_url, settings)
        values = payload.model_dump(exclude_none=True)
        try:
            updated = config_store.update_site(
                settings.config_path,
                name,
                values,
                admin_managed=not settings.allow_private_urls,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            LOG.warning(
                "写入站点配置失败: %s",
                analysis_contract.sanitize_log_text(f"{type(exc).__name__}: {exc}"),
            )
            raise HTTPException(status_code=500, detail="写入站点配置失败") from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="站点不存在")
        return updated

    @app.delete("/v1/admin/sites/{name}", dependencies=auth)
    def admin_delete_site(name: str, request: Request) -> dict[str, Any]:
        try:
            removed = config_store.delete_site(request.app.state.settings.config_path, name)
        except (OSError, ValueError) as exc:
            LOG.warning(
                "写入站点配置失败: %s",
                analysis_contract.sanitize_log_text(f"{type(exc).__name__}: {exc}"),
            )
            raise HTTPException(status_code=500, detail="写入站点配置失败") from exc
        if not removed:
            raise HTTPException(status_code=404, detail="站点不存在")
        return {"data": {"name": name, "deleted": True}}

    @app.post(
        "/v1/jobs",
        response_model=JobCreateResponse,
        status_code=202,
        dependencies=auth,
    )
    def create_job(payload: JobCreate, request: Request) -> dict[str, Any]:
        body = payload.model_dump(mode="json", exclude_none=True)
        job_type = str(body.pop("type"))
        if job_type == "extract":
            try:
                ensure_url_allowed(
                    str(body.get("url", "")),
                    allow_private=request.app.state.settings.allow_private_urls,
                )
            except UnsafeUrlError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            job = request.app.state.jobs.create(job_type, body)
        except JobQueueFull as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        return {"data": job}

    @app.get("/v1/jobs", response_model=JobListResponse, dependencies=auth)
    def jobs(
        request: Request,
        status: str | None = Query(
            None, pattern="^(queued|running|succeeded|failed)$"
        ),
        type: str | None = Query(None, pattern="^(crawl|extract)$"),
        page: int = Query(1, ge=1, le=1_000_000),
        page_size: int = Query(20, ge=1, le=100),
    ) -> dict[str, Any]:
        rows, total = request.app.state.jobs.list(
            status=status,
            job_type=type,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {
            "data": rows,
            "meta": {
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": total_pages,
                "has_next": page * page_size < total,
            },
        }

    @app.get("/v1/jobs/{job_id}", response_model=JobOut, dependencies=auth)
    def job_detail(job_id: str, request: Request) -> dict[str, Any]:
        job = request.app.state.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return job

    return app


app = create_app()
