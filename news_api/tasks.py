"""Asynchronous job executors (crawl + single-URL extraction)."""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import logging
from pathlib import Path
from typing import Any

import analysis_contract
import article_archive
import news_crawler
import url_extract
from file_lock import FileLock
from gne import GeneralNewsExtractor
from news_api.db import load_timezones
from news_api.netguard import ensure_url_allowed
from news_api.settings import Settings
from url_extract import close_thread_browser, normalize_images_for_update

LOG = logging.getLogger("news_api.tasks")
API_CRAWL_MAX_WORKERS = 4
API_CRAWL_MAX_DAYS = 3650



def execute_job(
    job_type: str,
    payload: dict[str, Any],
    settings: Settings,
    *,
    job_id: str | None = None,
) -> dict[str, Any]:
    if job_type == "crawl":
        return execute_crawl(payload, settings, job_id=job_id)
    if job_type == "extract":
        return execute_extract(payload, settings)
    raise ValueError(f"未知任务类型: {job_type}")


def _load_config_quietly(settings: Settings) -> dict[str, Any]:
    """读取站点配置；配置损坏时返回空字典（宁可拒绝自定义 source）。"""
    try:
        config = news_crawler.load_config(
            news_crawler.resolve_config_path(settings.config_path)
        )
    except Exception:
        LOG.warning("读取站点配置失败，extract 作业将退回 GNE 默认抽取", exc_info=True)
        return {}
    return config


def _configured_source_names(
    settings: Settings, config: dict[str, Any] | None = None
) -> set[str]:
    """已配置的站点名集合；配置损坏时返回空集（宁可拒绝自定义 source）。"""
    if config is None:
        config = _load_config_quietly(settings)
    return {
        str(item.get("name")).strip()
        for item in config.get("sources", [])
        if str(item.get("name") or "").strip()
    }


def _source_config_for(
    settings: Settings, source_name: str, config: dict[str, Any] | None = None
) -> dict[str, Any]:
    """站点配置字典；on_demand 或配置缺失时为空字典。"""
    if not source_name:
        return {}
    if config is None:
        config = _load_config_quietly(settings)
    for item in config.get("sources") or []:
        if str(item.get("name") or "").strip() == source_name:
            return item
    return {}


def _init_db(settings: Settings) -> None:
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = news_crawler.init_db(settings.db_path)
    conn.close()


def execute_crawl(
    payload: dict[str, Any], settings: Settings, *, job_id: str | None = None
) -> dict[str, Any]:
    lock: FileLock | None = None
    acquired = False
    try:
        config_path = news_crawler.resolve_config_path(settings.config_path)
        config = news_crawler.load_config(config_path)
        sources = list(config.get("sources") or [])
        source_filter = payload.get("source")
        if source_filter:
            sources = [item for item in sources if item.get("name") == source_filter]
            if not sources:
                names = [item.get("name") for item in config.get("sources", [])]
                raise ValueError(f"找不到站点 {source_filter}；已配置：{names}")
        if not sources:
            raise ValueError(f"{config_path} 里没有配置任何站点")

        tz_name = str(config.get("timezone") or settings.timezone)
        tz = news_crawler.get_timezone(tz_name)
        since = payload.get("since")
        if since:
            cutoff = dt.datetime.strptime(str(since), "%Y-%m-%d").replace(tzinfo=tz)
            earliest = (dt.datetime.now(tz) - dt.timedelta(days=API_CRAWL_MAX_DAYS)).date()
            if cutoff.date() < earliest:
                raise ValueError(f"since 不能早于 {API_CRAWL_MAX_DAYS} 天前")
        else:
            days = int(payload.get("days") or config.get("days", 3))
            days = max(1, min(days, API_CRAWL_MAX_DAYS))
            cutoff = dt.datetime.now(tz) - dt.timedelta(days=days)

        workers = int(payload.get("workers") or config.get("workers", 3))
        workers = max(1, min(workers, len(sources), API_CRAWL_MAX_WORKERS))
        limit_per_source = int(payload.get("limit_per_source") or 0)
        force = bool(payload.get("force"))

        Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
        lock_path = settings.crawl_lock_file or str(
            Path(settings.db_path).resolve().parent / ".crawl.lock"
        )
        lock = FileLock(
            Path(lock_path),
            metadata={
                "component": "api_crawl",
                "trigger": "api_job",
                "trigger_ref": job_id or "",
            },
        )
        acquired = lock.acquire()
        if not acquired:
            run_id = analysis_contract.new_id()
            ledger_conn = news_crawler.init_db(settings.db_path)
            try:
                news_crawler.create_crawl_run(
                    ledger_conn,
                    run_id,
                    namespace=analysis_contract.get_namespace(),
                    trigger="api_job",
                    trigger_ref=job_id,
                    cutoff_at=analysis_contract.format_utc(
                        cutoff.astimezone(dt.timezone.utc)
                    ),
                    force=force,
                    workers=workers,
                    limit_per_source=limit_per_source,
                    planned_sources=len(sources),
                )
                news_crawler.finalize_crawl_run(
                    ledger_conn,
                    run_id,
                    total={},
                    exit_code=1,
                    status="skipped",
                    error_category="locked",
                    error_summary="crawl lock held by another process",
                )
            finally:
                ledger_conn.close()
            LOG.warning("crawl 锁被占用，API crawl 作业 %s 跳过并发抓取", job_id or run_id)
            return {
                "config": config_path,
                "cutoff": cutoff.isoformat(),
                "run_id": run_id,
                "status": "skipped",
                "reason": "crawl_locked",
                "sources": [],
                "totals": {},
            }
        ledger_conn = news_crawler.init_db(settings.db_path)
        run_id = analysis_contract.new_id()
        namespace = analysis_contract.get_namespace()
        try:
            news_crawler.create_crawl_run(
                ledger_conn,
                run_id,
                namespace=namespace,
                trigger="api_job",
                trigger_ref=job_id,
                days=(
                    None
                    if since
                    else max(1, min(int(payload.get("days") or config.get("days", 3)), API_CRAWL_MAX_DAYS))
                ),
                since=str(since) if since else None,
                cutoff_at=analysis_contract.format_utc(cutoff.astimezone(dt.timezone.utc)),
                force=force,
                workers=workers,
                limit_per_source=limit_per_source,
                planned_sources=len(sources),
            )
        except Exception:
            ledger_conn.close()
            raise
        results: list[dict[str, Any]] = []
        totals: dict[str, int] = {}
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    pool.submit(
                        news_crawler.run_source,
                        raw_source,
                        config,
                        settings.db_path,
                        cutoff,
                        force,
                        limit_per_source,
                        run_id,
                        namespace,
                    ): raw_source
                    for raw_source in sources
                }
                for future in concurrent.futures.as_completed(futures):
                    raw_source = futures[future]
                    try:
                        name, counts = future.result()
                    except Exception as exc:  # noqa: BLE001 - isolate one bad site
                        LOG.exception("站点任务失败: %s", raw_source.get("name"))
                        name = str(raw_source.get("name") or "unknown")
                        counts = {"error": 1}
                        results.append(
                            {
                                "name": name,
                                "counts": counts,
                                "error": analysis_contract.sanitize_log_text(
                                    exc, limit=500
                                ),
                            }
                        )
                    else:
                        results.append({"name": name, "counts": counts})
                    for key, value in counts.items():
                        totals[key] = totals.get(key, 0) + value
            results.sort(key=lambda item: item["name"])
            code = news_crawler.run_exit_code(totals)
            news_crawler.finalize_crawl_run(
                ledger_conn, run_id, total=totals, exit_code=code
            )
            return {
                "config": config_path,
                "cutoff": cutoff.isoformat(),
                "run_id": run_id,
                "sources": results,
                "totals": totals,
            }
        except KeyboardInterrupt:
            try:
                news_crawler.finalize_crawl_run(
                    ledger_conn,
                    run_id,
                    total=totals,
                    exit_code=130,
                    status="aborted",
                    error_category="interrupted",
                    error_summary="crawl interrupted",
                )
            except Exception:
                LOG.exception("记录中断运行失败")
            raise
        except BaseException as exc:
            try:
                news_crawler.finalize_crawl_run(
                    ledger_conn,
                    run_id,
                    total=totals,
                    exit_code=1,
                    status="failed",
                    error_category="internal",
                    error_summary=analysis_contract.sanitize_error_summary(
                        f"{type(exc).__name__}: {exc}"
                    ),
                )
            except Exception:
                LOG.exception("记录失败运行失败")
            raise
        finally:
            ledger_conn.close()
    finally:
        if acquired and lock is not None:
            lock.release()
        # 无论前面哪一步抛错（配置加载/建库/并发执行），都释放本线程可能
        # 复用的浏览器，避免作业线程上的浏览器资源泄漏。
        close_thread_browser()


def execute_extract(payload: dict[str, Any], settings: Settings) -> dict[str, Any]:
    """执行 extract 作业：校验来源与 URL，抽取正文后写库并返回结果摘要。"""
    url = str(payload["url"])
    requested_source = str(payload.get("source") or "").strip()
    config = _load_config_quietly(settings)
    if requested_source:
        # 只允许写入真实存在的站点，否则任意调用方都能把任意 URL 记成别的
        # 站点，污染 /v1/sources 与 /v1/stats 的统计。
        allowed = _configured_source_names(settings, config)
        if requested_source not in allowed:
            raise ValueError(
                f"source={requested_source!r} 不是已配置的站点；"
                f"留空表示 on_demand。已配置：{sorted(allowed)}"
            )
        source = requested_source
        source_config = _source_config_for(settings, source, config)
        if news_crawler.source_configured_origins(source_config) and not (
            news_crawler.url_host_belongs_to_source(url, source_config)
        ):
            raise ValueError(
                f"url={analysis_contract.sanitize_url_for_log(url)!r} "
                f"不属于站点 {source!r} 配置的域名/源站；"
                "请留空 source 以 on_demand 记录，或使用该站点配置中的地址"
            )
    else:
        source = "on_demand"
    # extract 落库的墙钟/时区必须与该 URL 所属站点一致：source 为配置站点时用
    # 站点自身 timezone，否则（on_demand）才回落到全局 settings.timezone。
    if requested_source:
        tz_name = load_timezones(settings.config_path, settings.timezone).get(
            requested_source, settings.timezone
        )
    else:
        tz_name = settings.timezone
    ensure_url_allowed(url, allow_private=settings.allow_private_urls)
    validator = lambda target: ensure_url_allowed(  # noqa: E731
        target, allow_private=settings.allow_private_urls
    )
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = news_crawler.init_db(settings.db_path)
    try:
        source_config = _source_config_for(settings, source, config)
        title_xpath = str(source_config.get("article_title_xpath") or "").strip()
        publish_time_xpath = str(
            source_config.get("article_publish_time_xpath") or ""
        ).strip()
        body_xpath = str(source_config.get("article_body_xpath") or "").strip()
        body_mode = str(source_config.get("article_body_mode") or "").strip().lower()
        try:
            date_skew_days = max(
                0, min(365, int(source_config.get("date_skew_days", 7)))
            )
        except (TypeError, ValueError):
            date_skew_days = 7
        final_urls: list[str] = []
        result = url_extract.extract_article(
            url,
            GeneralNewsExtractor(),
            allow_browser=settings.extract_allow_browser,
            url_validator=validator,
            pin_connection=not settings.allow_private_urls,
            title_xpath=title_xpath,
            publish_time_xpath=publish_time_xpath,
            body_xpath=body_xpath,
            body_mode=body_mode,
            final_url_sink=final_urls,
        )
        if result is None:
            # 只标记错误：save_article 是部分更新，已有正文不会被清空。
            news_crawler.save_article(
                conn,
                source,
                url,
                status="error",
                error="无法抓取或抽取正文",
                origin="api_extract",
            )
            raise RuntimeError("无法抓取或抽取正文，已记录为 error，可稍后重试")
        final_url = final_urls[-1] if final_urls else (
            str(result.get("_final_url") or url)
        )
        if requested_source and news_crawler.source_configured_origins(
            source_config
        ) and not news_crawler.url_host_belongs_to_source(final_url, source_config):
            raise ValueError(
                f"url={analysis_contract.sanitize_url_for_log(final_url)!r} "
                f"最终跳转到的站点不属于 source={source!r}；"
                "已拒绝以该站点名义写入"
            )

        raw_content = str(result.get("content") or "").strip()
        publish_raw = news_crawler.clean_text(result.get("publish_time"))
        raw_publish_source = str(result.get("publish_time_source") or "")
        publish_source = news_crawler.publish_source_for(raw_publish_source)
        # 与 crawler 的 process_entry 保持一致：重抓已入库文章时，若详情日期
        # 与库里的列表日期相差过大，说明详情抽到了正文/模板里的错误日期，
        # 回退到列表日期，避免把已校准的时间改坏；详情日期完全解析失败时，
        # 也用库里的列表日期兜底。
        stored_list_dt: dt.datetime | None = None
        if requested_source:
            row = conn.execute(
                "SELECT list_publish_time FROM articles WHERE source = ? AND url = ?",
                (source, url),
            ).fetchone()
            stored_list_time = str(row[0] or "").strip() if row else ""
            if stored_list_time:
                list_dt = news_crawler.parse_datetime(
                    stored_list_time, None, tz_name, allow_year_adjust=False
                )
                if list_dt is not None:
                    stored_list_dt = list_dt
        # 无年份的“12月01日 09:30”必须先用库内列表日期解析，
        # 否则当前年构造出的未来日期会在 _finalize 里直接返回 None，
        # 后续只能回退列表日期并丢掉详情时刻与来源。跨年（列表 1 月初、
        # 详情写去年 12 月）时按列表日期前后年份取最近结果。
        publish_dt = news_crawler.parse_datetime(
            publish_raw, None, tz_name, allow_year_adjust=False
        )
        around_applied = False
        if stored_list_dt is not None and news_crawler.is_yearless_month_day(publish_raw):
            around = news_crawler.parse_yearless_around(publish_raw, stored_list_dt, tz_name)
            if around is not None:
                publish_dt = around
                around_applied = True
        publish_text = (
            news_crawler.format_publish_time(publish_dt, tz_name)
            if publish_dt is not None
            else ""
        )
        # 先按库内列表日期年份补齐无年份详情时间，再计算偏差：
        # “09月30日 09:30”若先按当前年解析，会与 2025-09-30 相差一年，
        # 偏差校验会直接换成列表日期，导致详情时分和来源丢失。
        if (
            stored_list_dt is not None
            and publish_dt is not None
            and publish_source != "list"
            and news_crawler.is_yearless_month_day(publish_raw)
            and not around_applied
        ):
            reconciled = news_crawler.align_yearless_datetime(
                publish_dt, stored_list_dt, tz_name
            )
            if reconciled is not None:
                publish_dt = reconciled
                publish_text = news_crawler.format_publish_time(reconciled, tz_name)
            else:
                publish_dt = stored_list_dt
                publish_text = news_crawler.format_publish_time(stored_list_dt, tz_name)
                publish_source = "list"
        if publish_dt is None and stored_list_dt is not None:
            publish_dt = stored_list_dt
            publish_text = news_crawler.format_publish_time(stored_list_dt, tz_name)
            publish_source = "list"
        elif (
            stored_list_dt is not None
            and publish_dt is not None
            and publish_source != "list"
        ):
            skew = abs(
                (
                    publish_dt.astimezone(news_crawler.get_timezone(tz_name)).date()
                    - stored_list_dt.astimezone(news_crawler.get_timezone(tz_name)).date()
                ).days
            )
            if skew > date_skew_days:
                LOG.warning(
                    "extract 作业详情日期 %s 与列表日期 %s 相差 %d 天，改用列表日期",
                    publish_dt.isoformat(),
                    stored_list_dt.isoformat(),
                    skew,
                )
                publish_dt = stored_list_dt
                publish_text = news_crawler.format_publish_time(stored_list_dt, tz_name)
                publish_source = "list"
        # 没有库内列表日期时，真正缺年份的月日才记 unknown_date；
        # 相对时间（昨天/3小时前）已解析为完整日期，不能误清空。
        if (
            publish_dt is not None
            and publish_source != "list"
            and stored_list_dt is None
            and news_crawler.is_yearless_month_day(publish_raw)
        ):
            LOG.warning("extract 作业发布时间缺少年份，记为 unknown_date: %r", publish_raw)
            publish_dt = None
            publish_text = ""
            publish_source = ""
        if publish_dt is None:
            publish_source = ""
        title_source = str(result.get("title_source") or "gne_default")
        if title_source not in ("article_title_xpath", "gne_default"):
            title_source = "gne_default"
        status = "ok" if publish_dt is not None else "unknown_date"
        error = "" if publish_dt is not None else "无法解析发布日期"
        # 回退到列表日期时详情原文不再对应当前发布时间，清空避免误导下游。
        publish_raw_for_save = "" if publish_source == "list" else publish_raw
        source_html = str(result.get("_source_html") or "")
        cleaned_title = news_crawler.clean_title(result.get("title"))
        cleaned_content = news_crawler.clean_text(raw_content)
        archive_payload: str | None = source_html or None
        archive_kind = article_archive.KIND_RAW_HTML if source_html else ""
        archive_to_write: dict[str, Any] | None = None
        with news_crawler.write_transaction(conn):
            content_hash, canonical_url = news_crawler.find_duplicate_target(
                conn, source, url, cleaned_title, cleaned_content
            )
            if status == "ok" and canonical_url:
                # 与 process_entry 一致：同站点已有同内容的规范 ok 行时记 duplicate，
                # 不产生第二个 ok 行，也不重复归档原文。
                status = "duplicate"
                error = f"内容与 {canonical_url} 重复"
                archive_payload = None
                archive_kind = ""
            article_id = news_crawler.save_article(
                conn,
                source,
                url,
                title=cleaned_title,
                publish_time=publish_text,
                publish_time_source=publish_source,
                publish_time_raw=publish_raw_for_save,
                title_source=title_source,
                # unknown_date 没有可信发布时间，不写站点时区；与 crawler 保持一致。
                timezone=tz_name if status in ("ok", "duplicate") else "",
                author=news_crawler.clean_text(result.get("author")),
                content=cleaned_content,
                content_hash=content_hash,
                raw_content=raw_content,
                body_html=str(result.get("body_html") or ""),
                images=normalize_images_for_update(result.get("images"), url),
                status=status,
                error=error,
                commit=False,
                origin="api_extract",
            )
            if archive_payload is not None and archive_kind:
                archive_to_write = {
                    "article_id": article_id,
                    "source": source,
                    "url": url,
                    "payload": archive_payload,
                    "kind": archive_kind,
                }
        if archive_to_write is not None:
            news_crawler.archive_saved_article(conn, **archive_to_write)
        return {
            "article_id": article_id,
            "source": source,
            "url": url,
            "status": status,
            "title": news_crawler.clean_title(result.get("title")),
            "published_at": publish_dt.isoformat() if publish_dt else None,
            "content_length": len(cleaned_content),
            "is_video": bool(result.get("is_video")),
            "error": error or None,
        }
    finally:
        conn.close()
        # extract 默认禁用浏览器回退；开启后同样要在作业结束时释放，
        # 否则长期运行的 API 进程会在线程局部一直挂着一个 Chromium。
        close_thread_browser()
