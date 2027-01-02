# WP3 crawler 审查修复报告（task-17）

- 共享任务：`task-17`（Timeline `tree=tree-beec32e3d5753222` / `tasks=wp3`）
- 对照审查：`docs/implementation-reports/wp3-crawler-review.md`（M1–M3、S1–S7）
- 仓库：`E:\news`；未 commit/push/stash/reset/clean；未触碰 `E:\news-insight`、`E:\newsdocker\v3`、生产 DB、`.env`、密钥；测试仅使用临时目录/临时 SQLite/本地 `127.0.0.1` mock。

## 1. 修复摘要

### Must-fix

**M1 API crawl 与 scheduler 共享抓取锁 + 来源租约/退避**
- `news_api/settings.py` 新增 `crawl_lock_file`（`CRAWL_LOCK_FILE`，缺省按 DB 同目录 `.crawl.lock` 推导）；`docker-compose.yml` 的 scheduler 与 api 均透传同一 `CRAWL_LOCK_FILE`（默认 `/app/data/.crawl.lock`）。
- `news_api/tasks.py::execute_crawl` 在采集前通过 `FileLock` 获取与 scheduler 相同的抓取锁：拿不到锁时不调用 `collect_list_entries_detailed`、不并发抓取，返回 `{"status":"skipped","reason":"crawl_locked",...}`（保留旧 `config/cutoff/sources/totals` 字段），并写入 `crawl_runs(status=skipped, error_category=locked, trigger=api_job, trigger_ref=job_id)`；锁在 `finally` 释放。
- `news_crawler.py::run_source` 在 `BEGIN IMMEDIATE` 短事务里占位 `crawl_source_state.next_earliest_at`：尝试进行中按 `max(min_interval_seconds, lease_seconds)` 占位（`lease_seconds`/`CRAWL_SOURCE_LEASE_SECONDS` 默认 300s），其他进程即使 `min_interval_seconds=0` 也会 `skipped_backoff`；成功结束清除或按 `min_interval_seconds` 设置最早时间，失败退避与 `min_interval_seconds=0` 无关；compose crawler 透传 `CRAWL_SOURCE_*` 变量。
- 测试：`regression/test_wp3_review_fixes.py::SharedCrawlLockTests`（双向持锁互斥、释放后可执行、ledger skipped/locked）、`SourceFetchClassificationTests.test_list_429_and_403_keep_category_retry_after_and_backoff`（`min_interval=0` 下失败退避仍生效）、`test_source_lease_blocks_concurrent_attempt_even_with_zero_min_interval`（尝试期间并发调用被跳过，成功后清除）。

**M2 错误摘要完整脱敏**
- `analysis_contract.py::sanitize_error_summary` 改为按行/整头脱敏 `Authorization`、`Proxy-Authorization`、`Cookie`、`Set-Cookie`、`X-API-Key`（整行值替换），并对独立 `Bearer`/`Basic` token、常见 token/api_key/password/secret/session 赋值脱敏；替换前保留换行边界避免多行头串扰。新增大小写不敏感的 `header_value()`。
- `news_crawler.py::run_source` 的 `crawl_run_sources.error_summary`、`articles.error` 与相关日志统一走脱敏（含异常文本/URL 查询串）；`fetch_list_html` 警告日志也使用脱敏 URL。
- 测试：`test_wp3_review_fixes.py::SanitizeReviewTests` 覆盖 Authorization Bearer/Basic、Proxy-Authorization、Cookie、Set-Cookie、X-API-Key、多行头、独立 Bearer/token 形态，并断言 run_source ledger 与 `articles.error` 不含凭证；原有 `test_wp3_migration` 脱敏测试保留通过。

**M3 Compose 白名单一致性**
- `docker-compose.yml`：api 增加 `NEWS_NAMESPACE`、`CRAWL_LOCK_FILE`；scheduler 增加 `OUTBOX_JITTER_RATIO`、`OUTBOX_INGEST_PATH` 并统一 `CRAWL_LOCK_FILE: ${CRAWL_LOCK_FILE:-/app/data/.crawl.lock}`；crawler 增加 `NEWS_NAMESPACE` 与 `CRAWL_SOURCE_*` 变量。
- `README.md` 补齐 scheduler/api 环境变量表、来源 `min_interval_seconds`/`lease_seconds`/`backoff_*` 字段、changes 新参数说明；`AGENTS.md` 同步锁共享、来源租约、parse_empty/retry、changes 契约、compose 白名单说明。
- 测试：`test_wp3_review_fixes.py::ComposeWhitelistTests` 解析 `docker-compose.yml` 断言三服务 `NEWS_NAMESPACE`/`CRAWL_LOCK_FILE` 一致、scheduler 全部 `OUTBOX_*` 键齐全、README 含相关变量。

### Should-fix

**S1 changes updated_since 不再为非 ok 行计算 hash**
- `news_api/db.py::query_changes`：`status != 'ok'` 行直接返回 `content_hash=None`、`hash_version=None`、`analysis_hash=None`；仅 `ok` 行保留已有 hash 或按契约兜底计算。
- 测试：`test_wp3_changes.py` 在 `status=all` 中断言 old 行 `content_hash/hash_version/analysis_hash` 为 None，历史 ok 行仍兜底计算。

**S2 dead/superseded 事件不再阻止同 hash 重发**
- `news_crawler.py::sync_article_analysis_state` 仅在存在同 `(namespace, article_id, hash, hash_version)` 的 `status='delivered'` 事件时跳过；`dead`/`superseded` 存在时同 hash 再次 `save_article(status=ok)` 会生成新的 pending 事件（新 seq/event_id），pending/inflight 仍原地更新不重复。
- 测试：`test_wp3_migration.py::SaveArticleOutboxTests.test_dead_or_superseded_event_allows_same_hash_reemit_delivered_blocks`。

**S3 列表/API/datastore 抓取失败分类、Retry-After 与 parse_empty 退避**
- `news_crawler.py`：`fetch_list_html` 通过线程本地状态记录失败明细（HTTPError/超时/浏览器失败的分类、Retry-After、脱敏摘要），HTML/API/datastore 采集结果失败时附带 `stop_detail`（不破坏既有 `items/pages/page_urls/stop_reason` 字段）；分页中部分页失败也会保留 detail。
- `run_source`：`fetch_failed` 使用 `stop_detail.error_category/retry_after/error_summary` 分类与退避；有待处理条目的部分页失败把来源标为 `partial` 并同样写错误类别/退避；`parse_empty` 改为 `status=failed`、`error_category=parse_empty` 并进入失败退避。
- 测试：`test_wp3_review_fixes.py::SourceFetchClassificationTests` 覆盖列表 429（Retry-After=120）/403 的 rate_limit/auth 分类与退避、API 429 与 datastore 第二页 500 的 `stop_detail`、部分列表失败 `partial/rate_limit`、`parse_empty` 失败退避与 `skipped_backoff`。

**S4 全 skipped / 无有效产出 run 不触发旧分析**
- `scheduler.py` 新增 `_crawl_run_outcome`/`_should_trigger_legacy_analysis`：`crawl_runs.status` 为 `skipped/failed/aborted` 时不调用 `trigger_analysis`；`partial` 且计数中没有 `ok`/`duplicate`（如仅 `list_empty`/`parse_empty` 失败）时同样跳过；`succeeded` 或 `partial` 有 ok/duplicate 时保持旧兼容触发（无 ledger 的旧 mock 场景仍默认触发）。
- 测试：`test_wp3_review_fixes.py::SchedulerBoundaryTests.test_skipped_and_empty_partial_runs_do_not_trigger_legacy_analysis`（含真实 run 收尾 skipped + mocked Popen 断言 trigger 未调用）。

**S5 changes seq 模式契约与 ingested_event_seq**
- `news_api/db.py::query_changes` + `news_api/app.py`：seq/cursor 模式实现 `overlap_seconds`（按 `created_at >= now-overlap` 过滤）与新增 `created_since`（归一化为 UTC RFC3339 并按 `created_at >= ?` 过滤，仅 cursor 模式允许，与 `updated_since` 互斥）；`include_content=true` 时附加当前文章快照 `content`/`raw_content`/`body_html`（默认仍不返回正文）。
- `updated_since` 查询加入 `latest_outbox_seq` 子查询，`row_to_article` 正确输出 `ingested_event_seq`；`normalize_changes_created_since` 处理日期/ISO/Z/偏移。
- 测试：`test_wp3_changes.py::ChangesCursorTests.test_seq_mode_include_content_overlap_seconds_and_created_since` 与 updated_since 中 `ingested_event_seq` 断言；README/AGENTS 同步更新。

**S6 Retry-After 头大小写不敏感**
- `outbox.py::_post_batch` 将响应头统一小写键，`_apply_results` 读取 `retry-after`；`news_crawler.classify_source_error` 通过 `analysis_contract.header_value` 大小写不敏感读取，兼容 `HTTPMessage` 与普通 dict。
- 测试：`test_wp3_outbox.py::test_lowercase_retry_after_header_is_honored`（mock 返回小写 `retry-after: 120`，断言受 `backoff_max=100` 截断）及 `header_value` 大小写断言。

**S7 DB 不可用调度重复抓取与日志/错误敏感文本**
- `scheduler.py::run_forever` 增加内存调度状态（`memory_state`）：DB/ledger 不可用时仍记住已消费 `last_scheduled_for`、失败退避 `next_retry_at` 与连续失败数，成功推进/失败等待重试，避免 60s 窗口内重复抓取；新增测试注入用的 `now_fn`/`stop_event` 参数（CLI 行为不变）。
- 日志与 `articles.error` 脱敏见 M2/S3。
- 测试：`test_wp3_review_fixes.py::SchedulerBoundaryTests.test_run_forever_uses_memory_state_when_ledger_db_unavailable` 与 `test_run_forever_failure_waits_before_retry_without_db`（fake clock/fake stop，断言同一窗口只抓取一次）。

## 2. 修改文件

- 修改：`news_crawler.py`、`news_api/tasks.py`、`news_api/settings.py`、`news_api/db.py`、`news_api/app.py`、`scheduler.py`、`outbox.py`、`analysis_contract.py`、`docker-compose.yml`、`README.md`、`AGENTS.md`。
- 测试：新增 `regression/test_wp3_review_fixes.py`；补充 `regression/test_wp3_migration.py`、`test_wp3_outbox.py`、`test_wp3_changes.py`。

## 3. 门禁结果（清空大写与小写全部代理变量，`.venv`）

| 命令 | 实际结果 |
| --- | --- |
| `python -X utf8 -m compileall -q .` | exit 0 |
| `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 583 tests in 23.257s` / `OK (skipped=1)`，exit 0（原 567 + 新增 16） |
| `python -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| `python -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| `ruff.exe check .` | `All checks passed!`，exit 0 |
| `mypy.exe --no-incremental` | `Success: no issues found in 79 source files`，exit 0 |

## 4. 安全、兼容与回滚

- 未触碰生产 DB/容器/`.env`/密钥/`E:\news-insight`；未执行 git 提交/推送/清理/重置；测试均离线本地 mock。
- API 锁冲突返回旧作业 result 兼容字段，仅新增 `status`/`reason`；scheduler 无 ledger 的旧 mock/兼容路径保持原触发行为；旧 `/v1/articles` 契约未破坏。
- 新增 `stop_detail`、`created_since`、内存调度状态均 additive/向后兼容；回滚可恢复旧 `news_crawler.py`/`scheduler.py`/`news_api` 代码，schema 无新增列/表变更（仍为 v13）。

## 5. 未完成/剩余事项

1. insight 侧 `POST /v1/ingest/articles` 与端到端联调仍待 `E:\news-insight` 侧落地；本次未修改该仓库，仍仅本地 mock 验证。
2. reconciliation/freshness 报表/历史 `analysis_hash` 回填/outbox dead 清理仍不在 task-17 范围；dead 事件可通过同 hash 重抓 `save_article(ok)` 重发，但仍缺少独立补偿/重发命令，需结合 insight reconcile 落地。
3. 来源并发控制以现有 `crawl_source_state.next_earliest_at` 的尝试租约（默认 300s）实现，未新增独立 lease 列/队列；若进程在抓取中崩溃，该来源会等到租约到期后才可重试（可由 `CRAWL_SOURCE_LEASE_SECONDS`/站点 `lease_seconds` 调整）。
4. 审查报告 §7 已列出的 `init_db` 只读卷限制、超过 500 slot 的 missed 列表截断、DST 非默认时区边界仍为已知剩余风险，本次未改动。
5. 生产默认仍不开启 outbox drain、不改变调度频率与并发；业务阈值待批准。

## 6. task-22 / M4 跨服务契约兼容（后续修复）

- 对照：`docs/implementation-reports/wp3-insight-review.md` M4；目标：配合 insight 改为逐条 `rejected` + HTTP 200，同时 crawler 在 HTTP 409 下逐条解析、不整批无限重试。
- **event_id 轮换**：`outbox.py::_build_send_batch` 在发送前发现当前文章 `analysis_hash`/`hash_version` 与 outbox 行不同、需要原地刷新同一 `seq` 行时，生成新的 `event_id` 并写回 outbox 行与发送 payload（避免同一 event_id 对应不同 payload 被 insight 永久去重/拒绝）；同 hash 的 pending 原地更新（`sync_article_analysis_state`）继续复用原 `event_id`。
- **逐条 rejected**：`_apply_results` 对 HTTP 200 的逐条 `rejected` 一律标 `dead`，`last_error_code=rejected_<reason>`（如 `rejected_hash_mismatch`/`rejected_input_parts_mismatch`），不再按 `RETRYABLE_REASONS` 重试；同批 `accepted`/`duplicate`/`superseded` 正常 delivered；`hash_mismatch`/`input_parts_mismatch` 等从可重试集合移入非重试集合（`status=retryable` 等伪状态也不会把这些原因当可重试）。
- **HTTP 409 非重试并解析**：`_post_batch` 保留 `HTTPError` 响应体（不再丢弃 `raw`）；`_apply_results` 将 409 作为不可重试分支解析 `data.results`：健康项 delivered、逐条 rejected 按 `rejected_<reason>` dead、缺失项 dead `http_409_missing_result`；响应体无逐条 results 时整批 dead `http_409`，不会整批无限重试拖死健康事件；HTTP 500/429/超时/网络仍按退避重试。
- **测试更新/新增**：`test_wp3_outbox.py` 新增/调整 `test_partial_rejected_marks_dead_without_retry_healthy_delivered`、`test_http_error_retries_until_max_attempts_dead`、`test_http_409_parses_per_item_results_and_keeps_healthy_delivered`、`test_http_200_handles_all_healthy_states_and_rejected_variants`；现有 status 矩阵中 409 期望改为 dead；`test_stale_snapshot_refresh_and_latest_event_wins` 断言刷新 payload 的 event_id 变化且与 outbox 行一致；`test_wp3_migration.py` 断言同 hash pending 复用 event_id、hash 变化事件 event_id 不同、dead/superseded 重发规则不回退。
- **文档**：README/AGENTS 更新 outbox 响应契约（逐条 rejected=dead、409 解析逐条、event_id 轮换规则）。
- **最终门禁（清空大小写全部代理变量，`.venv`）**：`compileall` exit 0；`unittest discover` `Ran 599 tests in 19.440s` / `OK (skipped=1)` exit 0（本工作区包含并行任务新增的 `regression/test_wp8_query_performance.py`）；`smoke_test.py` `SMOKE TEST PASSED`；`api_smoke.py` `API SMOKE TEST PASSED`；`ruff check .` `All checks passed!`；`mypy --no-incremental` `Success: no issues found in 80 source files`。
- **未完成/限制**：仍仅对本地 mock 验证，未与 `E:\news-insight` 真实 ingest 联调；insight 侧逐条 rejected 持久化策略与 event_id 重放契约由 insight 侧实现；reconciliation/独立重发命令仍待后续。未触碰 E:\news-insight/生产/未提交。

