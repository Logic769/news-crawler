# WP3 crawler 审查复核补充报告（task-18）

- 共享任务：`task-18`（Timeline `tree=tree-beec32e3d5753222` / `tasks=wp3`）
- 复核对象：`E:\news` 当前 WP3 修复，对照 `docs/implementation-reports/wp3-crawler-fix-report.md` 与 `docs/implementation-reports/wp3-crawler-review.md`。
- 方式：独立只读复核；未改代码/配置/生产/提交；仅临时目录、临时 SQLite、`127.0.0.1` mock HTTP；唯一写入本文件。
- **结论：`PASS`**（M1–M3 全部修复并通过独立复现；S1–S7 实现/测试通过；仅余 3 项轻微非阻塞残余观察，见 §4）。

## 1. 全部门禁实测（清空全部大小写代理变量，使用 `E:\news\.venv`）

前置：移除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 及 `http_proxy/https_proxy/all_proxy/no_proxy`。

| 命令 | 真实结果 |
| --- | --- |
| `.venv\Scripts\python.exe -X utf8 -m compileall -q .` | exit 0（无错误输出） |
| `.venv\Scripts\python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 583 tests in 24.908s` / `OK (skipped=1)`，exit 0 |
| `.venv\Scripts\python.exe -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| `.venv\Scripts\python.exe -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| `.venv\Scripts\ruff.exe check .` | `All checks passed!`，exit 0 |
| `.venv\Scripts\mypy.exe --no-incremental` | `Success: no issues found in 79 source files`，exit 0 |

## 2. 独立复现（`%TEMP%\wp3_review_addendum.py`，临时 DB / 本地 mock）

运行命令：

```powershell
# 先清除全部大小写代理变量
& E:\news\.venv\Scripts\python.exe -X utf8 "$env:TEMP\wp3_review_addendum.py"
```

### M1（共享抓取锁 + 来源租约/退避）— 通过

| 探针 | 实际结果 |
| --- | --- |
| 持有 scheduler `.crawl.lock` 时调用 API `execute_crawl` | 采集调用 `0` 次；返回 `status=skipped`, `reason=crawl_locked`；账本行 `trigger=api_job, trigger_ref=probe-lock, status=skipped, error_category=locked, exit_code=1` |
| 释放锁后再次 API `execute_crawl` | 采集调用 `1` 次；新 run `status=succeeded`；锁文件可再次获取 |
| 持有 API 锁时调用 scheduler `execute_once` | 返回码 `1`；`subprocess.Popen` 调用 `0` 次；产生 `status=skipped, error_category=locked` 的 scheduler 账本行（1 条） |
| `min_interval=0` 来源租约 | 尝试期间 `next_earliest_at` 位于未来；嵌套/并发 `run_source` 返回 `skipped_backoff=1`；外层成功后 `next_earliest_at=None, consecutive_failures=0` |
| 列表页 429（`Retry-After: 120`，`min_interval=0`） | `counts.error=1`；行 `status=failed, error_category=rate_limit`；`next_earliest_at` 相对现在 >100s；第二次立即返回 `skipped_backoff=1` 且 fetch 仅 1 次；账本脱敏后不含测试 URL 查询串凭证 |
| 列表页 403 | 行 `status=failed, error_category=auth` |
| `parse_empty`（stop_reason=empty） | 行 `status=failed, error_category=parse_empty`；`consecutive_failures=1`；有 `next_earliest_at`；第二次 `skipped_backoff=1` 且采集仅 1 次 |
| API 429 `stop_detail` | `stop_reason=fetch_failed`；`stop_detail.error_category=rate_limit`；`stop_detail.retry_after=90.0` |

实现位置核对：`news_api/tasks.py:87-174`（锁获取/冲突分支/账本）、`news_api/settings.py:40,69-70`（`CRAWL_LOCK_FILE` 默认按 DB 目录 `.crawl.lock`）、`news_crawler.py:5024-5060`（`BEGIN IMMEDIATE` 内租约占位）、`news_crawler.py:4933-4979`（成功清除/失败退避）、`news_crawler.py:2107-2212`/`5106-5133`/`5194-5207`（失败明细分类）、`docker-compose.yml:53,104`（scheduler/api 同一锁变量）。

### M2（错误摘要脱敏）— 通过（标准头格式全部脱敏；另有非阻塞残余见 §4）

独立探针输入（合成凭证）与输出：

| 输入形态 | 实际清洗输出 | 残留凭证 |
| --- | --- | --- |
| `Authorization: Bearer ...` / 小写 `authorization: ...` | `Authorization=<redacted>` / `authorization=<redacted>` | 无 |
| `Proxy-Authorization: ...` | `Proxy-Authorization=<redacted>` | 无 |
| `Cookie: sid=...; csrf=...` | `Cookie=<redacted>` | 无 |
| `Set-Cookie: ...; Path=/; HttpOnly` | `Set-Cookie=<redacted>` | 无 |
| `X-API-Key: ...` | `X-API-Key=<redacted>` | 无 |
| 多行 `before\nAuthorization: Bearer ...\nafter` | `before Authorization=<redacted> after` | 无 |
| 独立 `prefix Bearer ... suffix` | `prefix <redacted> suffix` | 无 |
| `token: ... rest` | `token=<redacted> rest` | 无 |
| `HTTP 500 https://x.example/p?token=... failed` | `HTTP 500 <url> failed` | 无 |

`header_value` 大小写不敏感：`{'Retry-After':'9'}`→`9`，`{'retry-after':'7'}`→`7`。实现：`analysis_contract.py:166-209`；`run_source` 日志/`articles.error` 脱敏：`news_crawler.py:5157-5168, 5225-5228`。

### M3（Compose 白名单一致性）— 通过

| 检查项 | 实际结果 |
| --- | --- |
| `api` 环境含 `NEWS_NAMESPACE`/`CRAWL_LOCK_FILE` | 均 `True`（`docker-compose.yml:103-104`） |
| `scheduler` 缺失的必需 `OUTBOX_*`/锁/命名空间键 | `[]`（含 `OUTBOX_JITTER_RATIO`/`OUTBOX_INGEST_PATH`，`docker-compose.yml:53,57-69`） |
| `crawler` 环境含 `NEWS_NAMESPACE` 与 `CRAWL_SOURCE_{BACKOFF_BASE,BACKOFF_MAX,MIN_INTERVAL,LEASE}_SECONDS` | 均 `True`（`docker-compose.yml:23-27`）；`crawler` 无 `CRAWL_LOCK_FILE`，因其 `run` 子命令不走 scheduler/API 抓取锁，属预期 |
| 三服务 `NEWS_NAMESPACE` 一致 | `True` |
| `api` 与 `scheduler` 的 `CRAWL_LOCK_FILE` 一致 | `True`，值 `${CRAWL_LOCK_FILE:-/app/data/.crawl.lock}` |
| README 提及相关变量 | `NEWS_NAMESPACE`/`CRAWL_LOCK_FILE`/`OUTBOX_JITTER_RATIO`/`OUTBOX_INGEST_PATH`/`CRAWL_SOURCE_LEASE_SECONDS` 均 `True` |

### S1–S7 复核 — 通过

| 项 | 独立复现结果 |
| --- | --- |
| **S1** 非 ok 不算 hash | `updated_since` + `status=all`：`old` 行 `content_hash=None, hash_version=None, analysis_hash=None`；`ok` 行 `content_hash`/`hash_version` 非空。实现：`news_api/db.py:652-679` |
| **S2** dead/superseded 可重发 | 初始 1 条事件 → 置 `dead` 后同内容保存 → 2 条（新事件 `pending`）；同内容再保存复用 active（仍 2 条）；置 `delivered` 后再保存仍 2 条；独立场景仅 `superseded` 同 hash 保存后 1→2 条 `[superseded, pending]`；非 ok 保存不发事件。实现：`news_crawler.py:396-403` |
| **S3** 分类/退避 | 见 M1：429→`rate_limit`+`Retry-After` 生效于 `min_interval=0`，403→`auth`，`parse_empty`→`failed/parse_empty` 且退避；API 429 `stop_detail` 保留（`rate_limit`, 90.0）。|
| **S4** 全 skipped 不触发分析 | 纯函数：`skipped/failed/aborted/partial(list_empty)`→`False`，`partial(ok=1)`/`succeeded`→`True`；真实 `execute_once`（mock 子进程收尾为 `status=skipped`，exit 0）→`trigger_analysis` 调用 `0` 次，账本 `skipped`。实现：`scheduler.py:514-552, 648-652` |
| **S5** changes seq/updated_since | seq 默认事件不含 `content/raw_content/body_html`；`include_content=true` 三项内容匹配合成正文/原文/HTML；`created_since` 仅返回最近 2 个 seq `[2,3]`；`overlap_seconds=60` 返回 `[2,3]`（2 天前事件被排除）；非法 `created_since` 与 `created_since+updated_since` 均返回 400；`updated_since` 的 `ok` 行 `ingested_event_seq=2` 正确。实现：`news_api/db.py:475-488, 563-636`、`news_api/app.py:377-440` |
| **S6** Retry-After 大小写 | 本地 mock 返回小写 `retry-after: 120`，`backoff_max=100`：`status=pending, error_code=http_429, delay=100.0s`（cap 截断，证明读取生效）。实现：`outbox.py:397-418, 472` |
| **S7** DB 不可用不重复抓取 | mock `_connect_ledger=None`/`load_scheduler_state=None` + fake clock/stop：成功场景 `execute_once` 1 次；失败场景 `execute_once` 1 次（进入重试等待即被 stop），`rc=0`。实现：`scheduler.py:683-776` |

## 3. 新测试与回归

- 新增 `regression/test_wp3_review_fixes.py`（SharedCrawlLockTests、SanitizeReviewTests、ComposeWhitelistTests、SourceFetchClassificationTests、SchedulerBoundaryTests 等）+ 补充 `test_wp3_changes.py`/`test_wp3_outbox.py`/`test_wp3_migration.py`，全量 unittest 从 567 增至 583，全部通过（skipped=1 既有跳过）。
- 原有 567 用例无回归；ruff/mypy（新增 settings.py 后 79 files）通过。

## 4. 非阻塞残余观察（不改变 PASS 结论，建议后续跟进）

1. **固定 `list_urls` 部分失败仍丢 `stop_detail`**（`news_crawler.py:3495-3507` 记 `failure_detail`，但 `3579-3580` 仅当 `stop_reason=='fetch_failed'` 才写入结果；`run_source` 在 `5194` 也只在该 stop_reason 下读取）。独立探针：`list_urls=['u1','u2']`、u1 返回 429、u2 正常解析出 1 条 → `stop_reason='done', items=1, has_stop_detail=False`，该页 429 不会进入 `rate_limit`/退避。默认单 `list_url` 失败和非固定分页部分失败路径已正确；建议后续在 `fixed_failed` 且有 items 时也附带 `stop_detail` 并将来源标 `partial`。
2. **`sanitize_error_summary` 对 Python headers dict repr 仍可能泄漏**（`analysis_contract.py:167-174` 头正则要求 `名称[:=]`，不匹配 `'Cookie': '...'`/`'Authorization': '...'`）。独立探针：`headers={'Cookie': '...'}`, `headers={'Authorization': '...'}`, `headers={'X-API-Key': '...'}` 的合成凭证均原样保留（`leaked=True`）。标准 HTTP 头行形态已全部脱敏；若异常文本可能包含 headers dict repr，建议补充对带引号头键的脱敏。
3. **锁冲突 skipped 账本的 `source_failed` 计数**：API 持锁冲突时 `execute_crawl` 写入 `planned_sources=len(sources)`（`news_api/tasks.py:152`），`finalize_crawl_run` 的 `planned > seen` 分支把未执行来源计入 `source_failed`；独立探针得到 `status=skipped, error_category=locked, planned_sources=1, source_failed=1`。状态与错误类别清晰，但建议显式 `status='skipped'` 时不要累计 `source_failed`（`news_crawler.py:finalize_crawl_run`）。
4. **锁路径默认推导差异（非 Compose）**：`Settings.from_env` 默认锁为 DB 同目录 `.crawl.lock`（`news_api/settings.py:69-70`），scheduler CLI 默认锁仍为 `/app/data/.crawl.lock`；Compose 中两服务均显式 `CRAWL_LOCK_FILE` 已一致，非 Compose 本地自定义 `--db` 且不设 `CRAWL_LOCK_FILE/--lock-file` 时可能不同路径，部署时需显式一致。
5. 原审查 §7 已列剩余风险未变：insight ingest 端点/端到端未联调、reconciliation/freshness/历史回填/outbox dead 清理未实现、来源尝试租约崩溃后需等租约到期（默认 300s）、`init_db` 只读卷限制、>500 missed slot 截断、DST 非默认时区边界。

## 5. 最终结论

**PASS**：M1（API/scheduler 共享 `.crawl.lock` + 冲突 ledger；`min_interval=0` 下来源租约/失败退避生效 + 列表/API/datastore 失败分类）、M2（标准头与 token 形态完整脱敏 + 日志/`articles.error` 同步脱敏）、M3（Compose 白名单与 README 一致）均已独立复现通过；S1–S7 均通过独立探针与全量回归（583 tests）。§4 为轻微非阻塞残余，不阻断本次修复验收。
