# WP3 crawler 侧实现报告

- 任务：Timeline `tree-beec32e3d5753222` / shared task `task-9`（crawler 侧 WP3 子集）
- 仓库：`E:\news`；分支 `feat/site-adapters`；HEAD `ab3f4fdf0fb1e99514003b40282e8b18a31b8005`（未 commit/push/stash/reset/clean）
- 对照设计：`docs/implementation-reports/wp3-contract-design.md` §2–§4、§9、§10.1、§11；计划 §WP3/§2.2/§3
- 约束遵守：未触碰 `E:\newsdocker\v3`、生产 DB、`.env`、密钥；未修改 `E:\news-insight`；未真实联网抓取或调用真实 LLM/生产 insight；仅使用临时 SQLite 与 `127.0.0.1` 本地 mock HTTP；保留原有未跟踪文档/脚本/工作区改动。

## 1. 修改与新增文件

修改：
- `news_crawler.py`：schema v13、迁移、`analysis_hash`/outbox 同事务同步、run ledger、`run_source` 来源状态/退避/错误分类、`cmd_run` 账本、`drain-outbox` 子命令。
- `news_api/db.py`：`/v1/articles/changes` 查询、`/v1/runs` 查询、文章输出新增兼容字段与 `body_content_hash` 映射。
- `news_api/app.py`：新增 `GET /v1/articles/changes`（置于 `/{article_id}` 前）、`GET /v1/runs`、`GET /v1/runs/{run_id}`。
- `news_api/models.py`：`ArticleOut` 增补可空 `analysis_hash`/`analysis_hash_version`/`body_content_hash`/`last_run_id`/`ingested_event_seq`。
- `news_api/tasks.py`、`news_api/jobs.py`：API crawl 生成 `crawl_runs`（`trigger=api_job`, `trigger_ref=job_id`）并写来源账本；extract 传入 `origin=api_extract`；`execute_job` 透传 `job_id`。
- `scheduler.py`：misfire 合并补跑、锁冲突 skipped 账本+延迟重试、失败指数退避+jitter、来源级错误/退避、可选 outbox drain 后台循环、兼容原 CLI 与旧触发行为。
- `docker/entrypoint.sh`：增加 `drain-outbox` 入口并默认落 `/app/data/news.db`。
- `docker-compose.yml`：增加 outbox/drain 环境变量白名单与 `NEWS_NAMESPACE`（`OUTBOX_DRAIN_ENABLED` 默认空/关闭，不改默认调度频率/并发）。
- `pyproject.toml`：mypy 文件清单加入 4 个新模块；ruff `extend-exclude` 加入 `.local`（WP0 未跟踪本地记录，避免 `ruff check .` 扫描非仓库文件）。
- `AGENTS.md`、`README.md`：补充 v13 表/列/迁移、`analysis_hash` 契约、outbox/ledger、changes/runs 端点、调度退避、环境变量与 CLI 说明。

新增：
- `analysis_contract.py`：`news-analysis-input-v1` 哈希、`input_parts` 分组 hash、UTC 时间、namespace 校验、错误摘要脱敏、指数退避+jitter。
- `file_lock.py`：scheduler/outbox 共用跨平台文件锁，锁文件写 JSON 元数据（pid/host/started_at/component 等，不含敏感值）。
- `outbox.py`：outbox claim/lease/ack/retry/dead/reaper/dry-run、本地 HTTP POST 与逐条结果映射。
- `regression/test_wp3_migration.py`、`regression/test_wp3_outbox.py`、`regression/test_wp3_changes.py`、`regression/test_wp3_scheduler_ledger.py`（共 31 个新用例）。
- 本报告。

## 2. 行为与契约变化

### 2.1 Schema v13 迁移（幂等、旧库升级、只读友好）

- `SCHEMA_VERSION 12 → 13`：`articles` 增补可空 `analysis_hash`、`analysis_hash_version`、`last_run_id`；历史行保持 NULL，不在迁移中重算全表正文 hash。
- 新表：`crawl_runs`、`crawl_run_sources`、`crawl_source_state`、`scheduler_state`、`article_outbox`（按设计 §3.1 字段，全部只在库内保存指针/hash/计数/脱敏摘要，不存文章标题/正文/prompt/密钥）。
- **最小调整**：在 `crawl_runs` 额外增加可空 `missed_slots_json`，用于记录停机跨多个计划 slot 时被合并的 missed slot 列表（设计 §9.1 建议记录 catch-up 跳过列表/计数，未突破既有列语义；已同步文档）。
- 新索引：`idx_articles_updated_keyset(status, updated_at, article_id)`、`idx_articles_analysis_hash(analysis_hash)`、`idx_crawl_runs_started`、`idx_crawl_runs_status`、`idx_crawl_run_sources_source`、`idx_article_outbox_pending(status, next_attempt_at, seq)`、`idx_article_outbox_article(namespace, article_id, seq)`、`idx_article_outbox_active` 部分唯一索引（`WHERE status IN ('pending','inflight')`）。索引均放在迁移事务内的 `_PERFORMANCE_INDEX_SQL` 中创建。
- 迁移早退条件校验：新增 3 列、5 张表、全部新索引、原触发器与 `content_hash` 缺口条件；缺一即进入迁移，完成后置 `user_version=13`。重复 `init_db` 幂等；已验证升级后的库可经 `file:...?mode=ro` 只读连接访问。

### 2.2 `news-analysis-input-v1` 哈希与 `input_parts`

- canonical JSON 固定为 `json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))`（UTF-8）。
- `content_hash = "sha256:" + sha256(canonical_json({v:1, namespace, source, title, body, published_at, published_at_utc}))`；`title = title or list_title or ""`；`body = raw_content if raw_content != "" else content`；`published_at = publish_time or ""`；`published_at_utc = publish_time_utc or ""`；`hash_version = "news-analysis-input-v1"`。
- `input_parts` 为 4 组 `sha256:` 前缀 hash（不存明文）：`title` 为 `canonical_json({"title": title})`、`body` 为 `canonical_json({"body": body})`、`published_at` 为 `canonical_json({"published_at": ..., "published_at_utc": ...})`、`source` 为 `canonical_json({"source": ...})` 的 SHA-256。
- namespace 默认取 `NEWS_NAMESPACE`（默认 `news`），仅允许 `[A-Za-z0-9_.-]{1,64}`；非法值抛 `ValueError`（安全校验，不回退到猜测值）。

### 2.3 `save_article` 与 outbox 同事务

- 新增可选参数 `run_id`、`emit_outbox`（默认 True）、`namespace`、`origin`（默认 `crawl`，API extract 传 `api_extract`）。现有调用方兼容。
- upsert 后在同一事务调用 `sync_article_analysis_state()`：仅结果行 `status='ok'` 时计算 hash、刷新 `articles.analysis_hash/version/last_run_id` 并写 outbox；`commit=False` 留在外层事务，`commit=True` 时 upsert+outbox 同事务提交，异常回滚（归档仍仅在 commit 后 best-effort 执行）。
- 事件语义：首次 ok/hash 变化/同 hash 但无历史事件时插入 `pending` 事件（`created`/`changed`）；同一 `(namespace, article_id, content_hash, hash_version)` 已有 pending/inflight 时原地更新该行不重复插入；相同 hash 已投递过不重复发；非 ok 状态不发事件且不改写已有 `analysis_hash`。`_refresh_project_listing` 的项目行刷新路径同样在事务内同步 hash/outbox。
- outbox 行只含指针/hash/input_parts/timestamps；测试断言 outbox 序列化内容不含标题与正文。

### 2.4 Run ledger 与来源状态

- `create_crawl_run`/`finalize_crawl_run`：CLI `cmd_run` 与 API `execute_crawl` 均创建/收尾 `crawl_runs`，汇总 `crawl_run_sources` 统计到 `source_ok/source_failed/source_skipped`、`counts_json`、`status`、`exit_code`、总体 `error_category`/脱敏 `error_summary`；`run_source` 写每来源一行（页数/停止原因/条目数/处理数/计数/attempts/错误类别/耗时）。
- 状态区分：全部来源退避跳过 → ledger `status=skipped`、计数 `skipped_backoff`、退出码保持旧 `run_exit_code` 语义（0）；全部失败 → `failed`；部分成功/部分失败 → `partial`。
- 来源退避/限速：`run_source` 在 `BEGIN IMMEDIATE` 短事务内检查并占位 `crawl_source_state.next_earliest_at`（跨 scheduler/API 进程），未到期直接 `skipped_backoff` 且不触发网络；站点可选 `min_interval_seconds`（默认 0，维持原有行为）；失败按错误分类 + 指数退避+jitter+`Retry-After`（cap 截断）写入，成功清零；错误分类包括 `rate_limit`/`auth`/`timeout`/`network`/`db_busy`/`config`/`parse_empty`/`internal`。
- `run_source` 的 `error_summary` 经 `sanitize_error_summary` 处理（去控制字符、URL、明显 secret 赋值、截断）。

### 2.5 API：changes 与 runs（兼容旧 `/v1/articles`）

- `GET /v1/articles/changes`：
  - `cursor` 模式（默认无参时 cursor=0）：按 `article_outbox.seq > cursor` 升序返回事件，`meta.cursor_kind="seq"`、`next_cursor` 为最后 seq（空页保持原值）、`has_more`、`overlap_events`、`namespace`、`payload_version`；支持 `overlap_events` 回退游标重放。
  - `updated_since` 模式：`articles` 按 `(updated_at, article_id)` 稳定升序 keyset，`overlap_seconds` 回退下界吸收同秒/边界更新，`after_updated_at`/`after_article_id` 负责翻页与 tie-break；`meta.cursor_kind="updated_at"`、`last_key`、`next_updated_at`、`next_article_id`、`next_cursor`；默认 `status=ok`，`status=all` 可含旧状态；历史 `analysis_hash=NULL` 行读取时按当前契约兜底计算 `content_hash`，`body_content_hash` 映射旧去重指纹。
  - 默认 `include_content=false` 不含正文；`true` 提供 `content`/`raw_content`/`body_html`；`limit<=500`；`cursor` 与 `updated_since` 互斥，非法参数返回 400/422 统一错误信封；新旧端点均沿用鉴权。
- `GET /v1/runs`（分页/状态过滤）与 `GET /v1/runs/{run_id}`（附 sources）只读账本，不返回正文/密钥/配置值；未知 run 返回 404。
- 旧 `/v1/articles`、详情响应字段名/类型/格式不变，仅追加上述可空字段；`/v1/articles/changes` 路由注册在 `/{article_id}` 之前避免路径吞并。

### 2.6 Outbox drain 与配置

- 新模块 `outbox.py`：`drain_once` / `drain_outbox`；流程为 reaper（过期 inflight → pending）→ `BEGIN IMMEDIATE` claim（条件 UPDATE + lease/attempts）→ 构建当前文章快照（刷新 hash/parts；文章不存在/非 ok/已有更高 seq 活动事件 → superseded）→ 释放事务后 POST（经 `ProxyHandler({})` + 禁重定向，超时/API key 走配置）→ 短事务逐条 ack。
- 请求：`POST {INSIGHT_URL}/v1/ingest/articles`，`{"schema_version":1,"events":[...]}`，事件字段按设计 §5.1（`event_id/payload_version/namespace/run_id/origin/article_id/content_hash/hash_version/body_content_hash/input_parts/trace_id/article`），`article` 含当前快照（正文仅在发往 insight 的请求体内，不写 ledger/outbox/日志）。
- 响应解析容忍 `data.results` / `data.events` / `data` 列表 / 顶层 `results`；`accepted`/`duplicate`/`superseded` → delivered；逐条 `rejected` 可重试 reason（`hash_mismatch`/`rate_limited`/`timeout`/`server_busy`/`conflict`/`temporary`）按退避重试，其余 rejected → dead；HTTP 400/405/413/415/422 → dead，401/403/404/408/409/425/429/5xx/传输失败/无效响应/缺失逐条结果 → 可重试；`Retry-After` 与退避取较大值并受 `backoff_max` 截断；attempts 达 `max_attempts` → dead。
- 配置：`INSIGHT_URL`、`INSIGHT_API_KEY`、`OUTBOX_DRAIN_BATCH_SIZE`（1–100，默认 20）、`OUTBOX_LEASE_SECONDS`（默认 60）、`OUTBOX_BACKOFF_BASE_SECONDS`/`MAX`（默认 30/3600）、`OUTBOX_MAX_ATTEMPTS`（默认 8）、`OUTBOX_TIMEOUT_SECONDS`（10）、`OUTBOX_JITTER_RATIO`（0.2）、`OUTBOX_LOCK_FILE`、`OUTBOX_INGEST_PATH`（默认 `/v1/ingest/articles`）；非法值在运行前抛 ValueError，空 `INSIGHT_URL` 时不 claim、不发送；dry-run 只读、不写库/不发请求；单实例文件锁防止并发 drain。
- CLI：`python news_crawler.py drain-outbox [--dry-run --max-batches --batch-size ...]`，entrypoint 支持 `drain-outbox` 并默认 DB `/app/data/news.db`；输出 JSON 摘要（仅 id/seq/状态/错误码，无正文）。
- scheduler：`--outbox-drain` / `OUTBOX_DRAIN_ENABLED`（默认关闭）：抓取成功后先 drain，等待下一 slot 期间按 `OUTBOX_DRAIN_INTERVAL_SECONDS` 周期 drain；启用时默认关闭旧 `POST /v1/jobs` 触发，可用 `--legacy-trigger`/`OUTBOX_LEGACY_TRIGGER` 显式开启（未启用 outbox 时保持旧触发行为不变）。

### 2.7 Scheduler 可靠性

- `scheduler_state(job_name='crawl')` 持久化 `last_scheduled_for`、`last_run_id`、`next_retry_at`、`consecutive_failures`；首次启动建立基线（不补创世以来所有 slot）；停机跨多个 slot 时计算 missed 列表、只合并补跑一次（`trigger=catch_up`，`schedule_key` 为最新到期 slot，`missed_slots_json` 记录全部被合并 slot），成功后推进基线并清零失败；`--once` 手动运行不推进 `last_scheduled_for`，失败也不写调度退避状态。
- 锁冲突：保留 `FileLock`，拿不到锁时写 `crawl_runs(status=skipped, error_category=locked, exit_code=1)` 并设置 `scheduler_state.next_retry_at = now + SCHEDULER_LOCK_RETRY_SECONDS`（默认 60s），循环会等到重试时间再补跑；不热循环、不静默丢弃。
- 子进程失败：指数退避+jitter 写 `next_retry_at`/`consecutive_failures`；子进程异常退出未收尾时账本兜底标 `failed`/`aborted`（`interrupted`）。
- 保持原 CLI 参数与 `--once`/`trigger_analysis` 默认兼容；旧测试全部通过。

## 3. 测试与验收证据

新增测试覆盖：v12→v13 迁移/幂等/只读访问、outbox active 唯一约束、canonical hash/分组 hash/脱敏、save_article 同事务/回滚/故障注入/项目行刷新、outbox drain 成功/部分成功/重试/dead/Retry-After/lease reaper/锁互斥/dry-run/配置校验/快照刷新/最新事件覆盖旧事件/非 ok supersede、changes seq 与 updated_at 游标无漏无重/重叠窗口/历史 hash/兼容字段/鉴权/校验、runs 端点、scheduler slot/missed/补跑/锁冲突/退避/中断/outbox hook、来源分类/退避/限流/部分失败、cmd_run/execute_crawl/execute_extract 账本与 outbox origin。

最终门禁（先清 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`/`NO_PROXY`，使用 `E:\news\.venv\Scripts\python.exe`）：

| 命令 | 实际结果 |
| --- | --- |
| `python -X utf8 -m compileall -q .` | exit 0（无错误） |
| `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 567 tests in 22.574s` / `OK (skipped=1)`，exit 0（基线 536 + 新增 31） |
| `python -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| `ruff.exe check .` | `All checks passed!`，exit 0 |
| `mypy.exe --no-incremental` | `Success: no issues found in 78 source files`，exit 0 |
| `python -X utf8 api_smoke.py`（补充） | `API SMOKE TEST PASSED`，exit 0 |
| `python -c "yaml.safe_load(docker-compose.yml)"` | YAML 解析通过 |

说明：环境没有可用 Git Bash（`bash` 仅 WSL stub，`bash -n` 未实际执行）；`docker/entrypoint.sh` 新增分支为与原 `run/init` 相同的参数透传结构。`ruff check .` 曾因 WP0 未跟踪本地记录 `.local/` 产生 2 万余条非仓库文件告警，已在 `pyproject.toml` 的 `ruff.extend-exclude` 排除 `.local`（未改动 `.local` 内任何文件）。

## 4. 安全、数据迁移与回滚

- 全部测试使用临时目录/临时 SQLite 与本地 `127.0.0.1` mock HTTP；未访问生产 DB、未访问真实站点/LLM、未修改 `.env`/密钥/`E:\newsdocker\v3`/`E:\news-insight`。
- ledger/outbox/changes/runs 不返回或存储正文、prompt、密钥、Cookie；drain 错误摘要经脱敏；请求体（含文章快照）只在网络请求中存在，不落账本/日志；drain 不跟随重定向且不走环境代理，避免 API key 泄漏。
- 迁移为 additive（新列可空、新表 `IF NOT EXISTS`、索引幂等），旧版本代码可继续读写 `articles` 并忽略新表；回滚可先关闭 `OUTBOX_DRAIN_ENABLED`/旧触发保持、恢复旧 scheduler 参数；schema 本身向前兼容，生产执行前仍按约定用 `Connection.backup()` 在副本演练，不做破坏性逆向删表/删列。
- 未提高默认 workers/调度频率；新增的退避/lease/重试/interval 默认值属于安全初值，业务阈值（调度频率、来源间隔/并发、保留期、deadline）仍待业务批准（设计 §12）。

## 5. 未完成项与端到端联调说明

1. **insight 侧 ingest 端点未实现/未联调**：本任务只允许修改 `E:\news`。crawler 侧按契约实现并仅对本地 mock 验证；`E:\news-insight` 的 `POST /v1/ingest/articles`、`ingest_events`/阶段表、幂等重算 hash 与逐条响应格式尚未落地，端到端联调（真实 insight、阶段复用/扣费验证）待 insight 侧完成后再做。请求/响应/哈希规范见本报告 §2.2、§2.6 与契约 §5/§6。
2. **reconciliation / freshness 报表 / 历史回填**：不在 task-9 的 1–6 项验收清单内（属于设计 §7/§8 及 insight 侧职责）；历史行 `analysis_hash` 按契约留 NULL，未自动重算/重发事件，后续需显式 backfill/reconcile（避免对旧数据自动触发 LLM 成本）。
3. **来源级最大并发 lease**：已实现跨进程持久 `next_earliest_at` 退避/最小间隔（原子占位）且不提高默认并发；契约 §9.4 的每源并发上限/lease 尚未单独建表实现，仅依赖现有站点级串行与默认作业并发；需要业务批准阈值后再补。
4. **真实时钟 `run_forever` 长跑**：其计划/补跑/锁冲突/退避决策由纯函数和 `execute_once`/状态辅助函数的确定性测试覆盖；未做真实数小时等待的墙钟测试（不触生产、不 sleep 抖动）。
5. **业务未决参数**：outbox 保留期清理（delivered/dead 行清理）、调度频率与 freshness 目标、来源间隔/最大 attempts/暂停策略等仍为待批业务决策；当前实现不开启生产 drain、不自动改生产频率。

## 6. 结论

task-9 的 crawler 侧 1–6 项已实现并有离线测试证据，全量门禁通过；未修改 insight 侧，端到端联调与 reconciliation/freshness 整体验收尚未完成，不能据此宣称整个 WP3 端到端验收通过。
