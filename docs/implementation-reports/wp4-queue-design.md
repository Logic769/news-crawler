# WP4 设计：可恢复阶段队列、lease 与有限重试

- 文档状态：设计草案（只读审计产出；未修改任何代码/配置/数据库，未提交）
- 对应计划：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md` WP4（§4 第 216–241 行）、§6（第 409–420 行）、§7 交付模板
- 前置契约：`E:\news\docs\implementation-reports\wp3-contract-design.md`（下称 WP3；stage_key、状态枚举、结果引用、ingest 幂等、API 增补原则以其为准，本文不重复）
- 主仓库：`E:\news-insight`；crawler 侧无 WP4 代码改动（`article_outbox` 由 WP3 负责）
- 核验时间：2026-12-30 22:01–22:06 +08:00
- 核验仓库状态：`E:\news-insight` HEAD `2a4c55c`，工作区脏（`git status --short` 40 项；WP2 正在并行修改 `app/db.py`、`app/jobs.py`、`app/pipeline.py`、`app/llm.py`、`app/main.py`、`app/settings.py`、`app/telemetry.py`，快照时 `app/jobs.py` 第 154 行处于半编辑缩进状态）。本文引用的行号/现状均为该快照时刻；实施前必须以 WP2 合并后的代码重新核对，本文不假设 WP2 的最终字段名。
- 安全边界：未触碰生产（`E:\newsdocker\v3`、生产 DB、`.env`、容器）；本文不含任何密钥、正文、prompt 或 URL 查询串。

---

## 0. 结论摘要

1. **不新增 insight 侧 `analysis_outbox`**：WP3 已确定 outbox 主副本在 crawler（`article_outbox`），insight 入站幂等由 `ingest_events` 承担，持久化阶段队列就是 `analysis_stage_runs` 的 `queued/retryable` 行（WP3 §3.2 说明）。WP4 只扩展 `analysis_stage_runs` 的 lease/重试/fencing 字段，并新增 `analysis_runs`（运行/作业账本）与 `analysis_article_inputs`（崩溃后可恢复的输入快照；见 §3.4，需与 WP3 对齐）。
2. **核心不变量**：同一 `stage_key` 只有一行；`succeeded/skipped` 为终态且永不重复执行（除非 `stage_version` 提升）；所有状态迁移与结果写入用**条件 UPDATE + `lease_epoch` fencing**；网络/LLM 调用绝不在 SQLite 写事务内进行；心跳/续租与 reaper 都是短事务。
3. **重试语义分离**：`attempt`（领取次数，审计）≠ `retry_count`（消耗重试额度的失败次数，决定退避与上限）≠ `provider_attempts`（物理 provider 尝试，来自 WP2/LLM 层计数）。429/网络/超时/5xx 可重试并指数退避+jitter+`max_attempts`；`schema_invalid`/输入不合法/4xx 配置错误直接 `failed`；预算 hard limit / 熔断 / kill switch 是 `retryable` 的**延迟（deferral）**，不增加 `retry_count` 与 `provider_attempts`，也不把 job 标 failed。
4. **续跑粒度到阶段**：kill/断网/SQLite busy 后由 reaper 把过期 `running` 置回 `retryable`（保留同一 `stage_key` 与已成功阶段），重启后只领取未完成阶段；相同 `(stage, stage_version, stage_input_hash)` 的已成功结果通过 `reuse_of` 复用，不调 LLM。
5. **兼容优先**：`/v1/jobs` 旧字段（`id/status/payload/result/error/created_at/started_at/finished_at`）与 4 种旧状态语义不变，只增可空/默认字段（`progress/attempts/retry_after/partial/degraded/...`）；默认 `STAGE_QUEUE_MODE=off`，不改变现行 `/v1/jobs` 与 `/v1/analyze` 路径；打开后新 ingest 阶段与（可选的）旧 batch 适配共用同一 worker。
6. **待协调缺口**：WP3 ingest 目前只定义事件/阶段表，未明确把文章正文快照持久化到哪里；阶段执行在崩溃恢复后必须有可读输入，本文 §3.4 给出最小 `analysis_article_inputs` 方案，提交 lead/WP3 确认归属（不改变 WP3 既有表与字段）。

---

## 1. 现状证据（快照时刻）

| 事实 | 证据（`E:\news-insight`，HEAD `2a4c55c` + WP2 脏工作区） |
|---|---|
| 迁移机制：`init_db` = `executescript(SCHEMA_SQL)` → `_migrate_columns()`（仅 `analyzed_articles` 的 `_ADDED_COLUMNS`，`BEGIN IMMEDIATE`）→ `_ensure_norm_version` → `_backfill_norms` → `executescript(_POST_MIGRATION_SQL)`；无通用 schema 版本号，`PRAGMA user_version` 只表示检索归一版本 `_NORM_VERSION=2` | `app/db.py:46-342`、`384-433`、`507-553`、`556-613` |
| 只读部署保护：`_missing_schema` 由 `_SCHEMA_TABLES`（从 `SCHEMA_SQL` 正则提取）与 `analyzed_articles` 列清单判断；缺表/缺列在只读库上启动失败并给出清晰错误 | `app/db.py:556-588` |
| 无外键、WAL、`busy_timeout=30000`；`connect()` 支持 `busy_timeout_ms` 覆盖（提交作业用 3000ms） | `app/db.py:464-504`；`app/jobs.py:33-36` |
| `analysis_jobs` 仅 `id/status/payload/result/error/created_at/started_at/finished_at`；状态 `queued/running/succeeded/failed`；`update_analysis_job` 用显式列清单 | `app/db.py:227-236`、`933-976` |
| `JobManager`：进程内 `ThreadPoolExecutor(max_workers=1)`；`submit()` 用 `BEGIN IMMEDIATE` 做同 payload 复用/排队上限/创建 + 文件租约；`_run_job` 拿 `ANALYZE_LOCK`，拿不到直接 `failed`；`analyze_batch` 抛 `LLMBudgetExceeded` 时 `_pause_budget` 把 job 置回 `queued` | `app/jobs.py:39-126`、`128-202`、`221-228` |
| 启动回收：`JobManager.start()` 在拿到 `ANALYZE_LOCK` 后调用 `mark_stale_jobs_failed`，仅对能拿到 `.insight.job-<id>.lock` 的 queued/running job 标 `failed`（进程重启即失败，无阶段续跑） | `app/jobs.py:49-75`；`app/db.py:1017-1058` |
| 流水线：每篇 `_analyze_one` 内依次执行 classify（`stage_scope`）→ relevance → tags → extract → value（`other` 规则短路）；全部在 worker 线程计算，主线程 `_persist_result` 写库；失败整篇计 `errors`，无阶段持久化/复用 | `app/pipeline.py:77-270`、`273-330`、`356-601` |
| WP2 遥测：`llm_attempts`/`llm_stage_events` 表；`telemetry.run_scope`/`stage_scope`、`evaluate_budget`、`circuit_allow`、`record_attempt`、`mark_blocked`；`LLMClient.chat_json` 在请求前检查 kill switch/预算/熔断，内部对 429/5xx/超时/解析失败重试 `retries+1` 次并尊重 `Retry-After` | `app/telemetry.py:104-245`、`514-539`、`553-662`、`713-766`；`app/llm.py:157-342` |
| WP2 队列统计：`collect_llm_stats` 调 `_attach_queue_stats`，当前只统计 `analysis_jobs` 的 `queued/running` 与最老 queued 等待 | `app/telemetry.py:1016-1049` |
| `LLMClient` 并发：`BoundedSemaphore(settings.llm_max_concurrency)`（默认 100，范围 1–200），httpx 连接池按 `analyze_concurrency*2`；无 per-model、无 per-source 限制 | `app/llm.py:128-146`；`app/settings.py:99-100`、`143-148` |
| 配置解析：`_env_int_range` 对越界值静默 clamp（如 0→1），无告警；`_env_float_nonneg` 对非法/负值回退默认；`load_settings()` 只在缺 API key 时告警 | `app/settings.py:16-80`、`199-206` |
| jobs API：`POST /v1/jobs`（`AnalyzeJobRequest{type,limit,force,concurrency}`，202，队列满 429 `too_many_jobs`）；`GET /v1/jobs`、`GET /v1/jobs/{id}` 直接返回 `db.list_analysis_jobs/get_analysis_job` 的行（`payload/result` 解析为对象）；404 为 `HTTPException`；写锁繁忙由全局处理器映射 503 + `Retry-After` | `app/main.py:228-232`、`1953-1992`、`2003-2030` |
| 清理：`prune_old_data` 按 `analyzed_at < cutoff` 删派生表/`analyzed_articles`/`runs`/已完成 `analysis_jobs`；`prune._DRY_RUN_TABLES` 缺表即跳过 | `app/db.py:1801-1895`；`app/prune.py:64-115` |
| 输入模型 `NewsArticle` 字段：`id/source/url/title/published_at/published_at_utc/timezone/content/raw_content/content_length/updated_at/body_html/body_ok/stored_category` | `app/news_client.py:55-71` |

---

## 2. 范围、命名与时间约定

- **时间**：新增表/列一律 RFC3339 UTC 带毫秒 `YYYY-MM-DDTHH:MM:SS.mmmZ`（与 WP3 一致，字符串字典序即时间序，可直接比较 lease/next_attempt）。既有 `analysis_jobs/runs/analyzed_articles` 的 `YYYY-MM-DD HH:MM:SS` 格式与语义不改。实现提供 `db._now_ms()`。
- **worker 标识**：`worker_id = f"{hostname}:{pid}:{session_uuid8}"`，进程启动时生成一次；写入 `lease_owner`。
- **状态枚举**：`analysis_stage_runs.status ∈ {queued,running,succeeded,retryable,failed,skipped}`（沿用 WP3）；`analysis_runs.status ∈ {queued,running,succeeded,partial,failed,cancelled,aborted}`；`analysis_jobs.status` 仍只有旧 4 值 `{queued,running,succeeded,failed}`。
- **错误类别**：`rate_limit | network | timeout | server_error | schema_invalid | input_invalid | auth_config | invalid_request | budget | circuit_open | kill_switch | lease_expired | dependency_failed | shutdown_released | db_busy | internal`。
- **所有新表/列 additive**；不改旧列类型/默认值，不删除/重命名任何旧字段；不创建触发器影响旧写入路径。

---

## 3. 数据模型与 DDL

> 说明：WP3 已定义 `analysis_stage_runs`（基础列）与 `analysis_stage_results`；本节给出 WP4 的**增量列**与新增表。合并时 `CREATE TABLE IF NOT EXISTS analysis_stage_runs` 以 WP3 版本为基础、把 WP4 增量列直接并入建表语句，同时写入 WP4 的 `_TABLE_ADDED_COLUMNS`（老库补列）。不要重复定义同名表。

### 3.1 `analysis_runs`（新增，运行/作业账本）

用途：一次分析执行（一个 `/v1/jobs` 作业、一次 ingest 批次、一次 reconcile/embed 运行）的持久化账本；把旧 `analysis_jobs`/`runs` 与阶段队列关联，支持进度聚合、心跳、错误分类与恢复。不替代旧 `runs`/`analysis_jobs`。

```sql
CREATE TABLE IF NOT EXISTS analysis_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_uid         TEXT NOT NULL UNIQUE,        -- uuid4 hex，对外/日志稳定标识
    job_id          TEXT,                        -- 关联 analysis_jobs.id（可空，无外键）
    legacy_run_id   INTEGER,                     -- 关联 runs.id（旧 /v1/runs 与 result.run_id 兼容）
    namespace       TEXT NOT NULL DEFAULT 'news',
    trigger         TEXT NOT NULL,               -- job | analyze_api | ingest | reconcile | embed | worker
    trigger_ref     TEXT,                        -- 事件/请求/作业引用（不含正文/密钥）
    mode            TEXT NOT NULL DEFAULT '',    -- live | demo | ''
    analysis_version TEXT NOT NULL DEFAULT '',
    params_json     TEXT NOT NULL DEFAULT '{}',  -- 非敏感参数摘要：limit/force/concurrency/stage 过滤
    status          TEXT NOT NULL,               -- queued|running|succeeded|partial|failed|cancelled|aborted
    lease_owner     TEXT,
    lease_until     TEXT,
    heartbeat_at    TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,  -- 驱动/执行轮次
    error_category  TEXT,
    error_summary   TEXT,                        -- 脱敏短摘要 <=400，不含正文/堆栈/密钥
    retry_after_at  TEXT,
    started_at      TEXT,
    finished_at     TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_analysis_runs_job ON analysis_runs(job_id);
CREATE INDEX IF NOT EXISTS idx_analysis_runs_status ON analysis_runs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_analysis_runs_lease ON analysis_runs(status, lease_until);
```

### 3.2 `analysis_stage_runs`（WP3 表 + WP4 增量列）

WP3 基础列（原样保留）：`stage_key PK, namespace, article_id, content_hash, hash_version, input_parts_json, stage, stage_version, analysis_version, stage_input_hash, status, attempt, next_attempt_at, lease_owner, lease_until, heartbeat_at, engine, model, prompt_version, result_ref, error_category, error_summary, analysis_run_id, trace_id, started_at, finished_at, updated_at`，`UNIQUE(namespace, article_id, content_hash, hash_version, stage, stage_version)`。

WP4 增量列（全部可空或带默认，旧写入者可忽略）：

```sql
ALTER TABLE analysis_stage_runs ADD COLUMN created_at TEXT;            -- 行创建时间（UTC ms Z）
ALTER TABLE analysis_stage_runs ADD COLUMN queued_at TEXT;             -- 进入队列时间（freshness ingest_to_queue_wait 起点）
ALTER TABLE analysis_stage_runs ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0;    -- 消耗重试额度的失败次数（不含 budget/circuit/shutdown）
ALTER TABLE analysis_stage_runs ADD COLUMN provider_attempts INTEGER NOT NULL DEFAULT 0; -- 物理 provider 尝试次数（成功/失败都计；WP2 attempt 账的冗余汇总）
ALTER TABLE analysis_stage_runs ADD COLUMN budget_deferrals INTEGER NOT NULL DEFAULT 0;  -- 预算/熔断/kill switch 延迟次数
ALTER TABLE analysis_stage_runs ADD COLUMN lease_epoch INTEGER NOT NULL DEFAULT 0;      -- fencing token：每次 claim +1
ALTER TABLE analysis_stage_runs ADD COLUMN retry_after_at TEXT;        -- provider Retry-After 对应的最早重试时刻（已截断上限）
ALTER TABLE analysis_stage_runs ADD COLUMN reuse_of TEXT;              -- 复用来源 stage_key（同 stage_version+stage_input_hash 的已成功行）
ALTER TABLE analysis_stage_runs ADD COLUMN degraded INTEGER NOT NULL DEFAULT 0;        -- 1 = 规则/确定性/本地降级产出
ALTER TABLE analysis_stage_runs ADD COLUMN fallback_reason TEXT NOT NULL DEFAULT '',
ALTER TABLE analysis_stage_runs ADD COLUMN duration_ms INTEGER,
```

新增索引（放在 `_POST_MIGRATION_SQL`，因为老库先补列）：

```sql
CREATE INDEX IF NOT EXISTS idx_stage_runs_claim
  ON analysis_stage_runs(status, next_attempt_at, lease_until);
CREATE INDEX IF NOT EXISTS idx_stage_runs_run_status
  ON analysis_stage_runs(analysis_run_id, status);
CREATE INDEX IF NOT EXISTS idx_stage_runs_generation
  ON analysis_stage_runs(namespace, article_id, content_hash, hash_version, analysis_version, stage, status);
```

WP3 已有 `idx_stage_runs_lease(status, lease_until)`、`idx_stage_runs_reuse(...)`、`idx_stage_runs_article(...)` 保留；新索引与它们不重复语义。

### 3.3 `analysis_stage_results`（WP3 表，WP4 仅补审计列）

```sql
ALTER TABLE analysis_stage_results ADD COLUMN result_hash TEXT;   -- sha256(canonical result_json)
ALTER TABLE analysis_stage_results ADD COLUMN updated_at TEXT;
```

- 结果内容仅派生输出（分类/行业、相关性、标签、抽取字段、价值分等），**不存 prompt、正文、原始 HTTP 头、密钥**；单行 `result_json` 上限 `STAGE_RESULT_MAX_BYTES`（默认 64 KiB，超限按 `input_invalid`/`result_too_large` 失败并记摘要）。
- `embedding` 阶段结果引用 `article_embeddings`（`result_ref` 可为空，`result_json` 只存 `{model, text_hash, dim}` 指针摘要）。
- 复用不复制 `result_json`：新 `stage_key` 行 `result_ref` 指向原 `stage_key`、`reuse_of=原 stage_key`、`engine='cache'`、`fallback_reason='stage_reuse'`；投影读取时沿 `result_ref` 解引用一次（若指向行缺失则视为未完成，由 reconcile 重排）。

### 3.4 `analysis_article_inputs`（新增，WP4 恢复所需输入快照；需 lead/WP3 确认归属）

问题：阶段在崩溃后恢复执行时，需要 `title/body/published_at/published_at_utc/source/url/timezone/body_html`。WP3 的 `ingest_events` 只存 id/hash/parts/摘要，不存正文；`analyzed_articles` 又必须保留上一版投影直到全部阶段成功（WP3 §5.2），不能在 ingest 时提前覆盖。因此需要一个按 generation 保存的输入快照表（只存当前待处理 generation，不长期保留正文）。

```sql
CREATE TABLE IF NOT EXISTS analysis_article_inputs (
    namespace         TEXT NOT NULL,
    article_id        TEXT NOT NULL,
    content_hash      TEXT NOT NULL,
    hash_version      TEXT NOT NULL,
    input_parts_json  TEXT NOT NULL DEFAULT '{}',
    source            TEXT NOT NULL DEFAULT '',
    url               TEXT NOT NULL DEFAULT '',
    title             TEXT NOT NULL DEFAULT '',
    body              TEXT,
    body_html         TEXT,
    published_at      TEXT,
    published_at_utc  TEXT,
    timezone          TEXT NOT NULL DEFAULT '',
    content_length    INTEGER NOT NULL DEFAULT 0,
    source_updated_at TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    PRIMARY KEY (namespace, article_id, content_hash, hash_version)
);
CREATE INDEX IF NOT EXISTS idx_article_inputs_article ON analysis_article_inputs(namespace, article_id);
```

- 写入方：WP3 ingest 在幂等接收事件、入队阶段前，与 `analysis_stage_runs` 同事务写入/更新快照；`reconcile --apply` 同样写。读取方：WP4 阶段执行器在领取阶段后按 `(namespace, article_id, content_hash, hash_version)` 读取；缺失时把阶段置 `retryable(error_category='input_missing')` 并短退避（不消耗 retry_count，由 reconcile 补齐）。
- 保留期：投影完成（`analysis_state IN ('complete','degraded')` 且无同 article 活跃阶段）后延迟清理；至少保留到所属 `analysis_runs` 终态；随 `prune_old_data` 按 `RETENTION_DAYS` 删除。
- 若 lead 决定改由 WP3 的 `ingest_events` 扩列/独立表承载，则本表删除，仅保留 `load_article_input()` 适配接口不变。

### 3.5 `analysis_jobs` 增量列（兼容旧 API）

```sql
ALTER TABLE analysis_jobs ADD COLUMN analysis_run_id INTEGER;       -- 当前/最近 analysis_runs.id
ALTER TABLE analysis_jobs ADD COLUMN heartbeat_at TEXT;
ALTER TABLE analysis_jobs ADD COLUMN retry_after_at TEXT;
ALTER TABLE analysis_jobs ADD COLUMN error_category TEXT;
ALTER TABLE analysis_jobs ADD COLUMN partial INTEGER NOT NULL DEFAULT 0;
ALTER TABLE analysis_jobs ADD COLUMN degraded INTEGER NOT NULL DEFAULT 0;
ALTER TABLE analysis_jobs ADD COLUMN progress_json TEXT;            -- 最近一次聚合的进度摘要（小 JSON，无正文/ID 列表）
```

索引：`CREATE INDEX IF NOT EXISTS idx_analysis_jobs_run ON analysis_jobs(analysis_run_id);`（`_POST_MIGRATION_SQL`）。

**迁移机制改造（最小）**：现有 `_ADDED_COLUMNS` 只作用于 `analyzed_articles` 且 WP3 也在改它。WP4 新增：

```python
_TABLE_ADDED_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "analysis_stage_runs": ( ...增量列... ),
    "analysis_stage_results": (("result_hash", "TEXT"), ("updated_at", "TEXT")),
    "analysis_jobs": ( ...§3.5 列... ),
}
```

- `_migrate_columns()` 保留现有 `analyzed_articles` 循环（WP3 使用），追加对 `_TABLE_ADDED_COLUMNS` 各表的 `BEGIN IMMEDIATE` + `PRAGMA table_info(<table>)` + 缺列 `ALTER TABLE ... ADD COLUMN`；表不存在时跳过（新表由 `SCHEMA_SQL` 先建）。
- `_missing_schema()` 除 `analyzed_articles` 外，也检查 `_TABLE_ADDED_COLUMNS` 中各表缺失列（只读部署缺列时启动失败并报清楚缺什么）。`_SCHEMA_TABLES` 自动包含新表，无需另列清单。
- 新表建表语句直接写入 `SCHEMA_SQL`（`CREATE TABLE IF NOT EXISTS`）；新表上的索引也放 `SCHEMA_SQL`（表新建时即有）；对老表新增列的索引放 `_POST_MIGRATION_SQL`。**不触碰** `PRAGMA user_version`（仍是检索归一版本）。

### 3.6 关于 `analysis_outbox`

按 WP3 §3.2 决定：**不在 insight 新建 outbox**。理由：crawler `article_outbox` 是唯一事件源；insight 的入站幂等由 `ingest_events` 唯一键承担；阶段队列直接以 `analysis_stage_runs` 的 `queued/retryable` 行为准，避免双队列状态分叉。计划中“analysis_outbox（如果 WP3 选择同库 outbox）”的前提不成立。

---

## 4. 状态机、错误分类与退避

### 4.1 阶段状态机

```text
                 claim (BEGIN IMMEDIATE, attempt+1, lease_epoch+1)
  queued ───────────────────────────────► running
  retryable ────────────────────────────► running   （next_attempt_at 到期后同样可被 claim）
  running ── 结果写入成功 ──────────────► succeeded
  running ── 规则/确定性短路/无需执行 ──► skipped   （写 result_ref 可空；视为满足依赖）
  running ── 可重试失败 ────────────────► retryable （retry_count+1；next_attempt_at=now+backoff）
  running ── 预算/熔断/kill switch ─────► retryable （budget_deferrals+1；retry_count 不变）
  running ── 不可重试失败/达上限 ───────► failed    （error_category 保留；依赖阶段级联 failed/dependency_failed）
  running ── lease 过期（reaper） ──────► retryable （error_category='lease_expired'；retry_count+1）
  running ── 优雅停机超时释放 ──────────► retryable （error_category='shutdown_released'；retry_count 不变）
  succeeded / skipped / failed 为终态；仅提升 stage_version 生成新 stage_key 或 reconcile 显式重排才重新入队。
```

- 依赖：`classify ← normalize（若启用）`、`relevance ← classify`、`tags ← classify`、`extract ← classify + tags`、`value ← classify + extract`、`embedding ← normalize/无硬依赖`（依据 WP3 §6.2）。claim 前在同一事务内检查同 generation 的前置阶段是否全部 `succeeded/skipped`；未就绪不领取（避免占 lease 空等）。
- 前置阶段终态 `failed`：同事务把同 generation 中依赖它的 `queued/retryable` 阶段置 `failed`、`error_category='dependency_failed'`、`error_summary='dependency:<stage>'`，避免队列永久悬挂；`skipped` 不算失败。
- 投影（`analyzed_articles` 切换）由 WP3 在“全部必需阶段 succeeded/skipped”时于短事务执行；WP4 在每次阶段终态提交后调用 `wp3_projection.on_generation_ready(...)` 钩子（若 WP3 尚未实现则跳过并留 TODO，不阻塞阶段表落库）。`embedding` 非阻塞：失败不阻止投影，只影响 run 的 `degraded` 标记与 embedding 队列。

### 4.2 错误分类表

| 类别 | 来源（快照代码） | 可重试 | `retry_count` | `provider_attempts` | 处理 |
|---|---|---|---|---|---|
| `rate_limit` | `LLMError(status='429')` / HTTP 429 | 是 | +1 | +1 | 退避；有 `Retry-After` 时 `delay=max(backoff, min(retry_after, STAGE_RETRY_AFTER_MAX_SECONDS))`，写 `retry_after_at` |
| `timeout` / `network` | `httpx.TimeoutException` / `httpx.HTTPError`，`LLMError(status='timeout'/'network_error')` | 是 | +1 | +1（请求已发出/超时） | 指数退避 + jitter |
| `server_error` | HTTP 5xx（`status='5xx'`） | 是 | +1 | +1 | 指数退避 + jitter |
| `schema_invalid` | 输出无法解析为约定 JSON/schema 校验失败（`status='parse_failed'` 冒泡到阶段） | 否 | 0 | 已发生的物理尝试计入 | 直接 `failed`；不无限重试 |
| `input_invalid` | 输入缺失/为空/超长/`stage_key` 校验失败/结果超限 | 否 | 0 | 0 | 直接 `failed`（`input_missing` 例外见 §3.4，按 `retryable` 短退避） |
| `auth_config` / `invalid_request` | HTTP 400/401/403/404（`status='client_error'`） | 否 | 0 | +1 | 直接 `failed`；错误摘要脱敏（不记录 key/URL query） |
| `budget` | `LLMBudgetExceeded`（`status='budget_rejected'`，物理请求未发出） | 是（延迟） | **0** | **0** | `retryable`；`budget_deferrals+1`；`next_attempt_at = now + min(STAGE_BUDGET_DEFER_MAX_SECONDS, STAGE_BUDGET_DEFER_BASE_SECONDS * 2^(budget_deferrals-1)) ± jitter`；`STAGE_BUDGET_MAX_DEFERRALS>0` 达到后改为固定最大间隔继续延迟（**不转 failed**，保留可恢复队列状态）；job 置 `queued` + `retry_after_at` |
| `circuit_open` | `LLMCircuitOpen`（未发请求） | 是（延迟） | 0 | 0 | 同 budget 延迟；基础间隔取 `max(STAGE_BUDGET_DEFER_BASE_SECONDS, LLM_CIRCUIT_COOLDOWN_SECONDS)` |
| `kill_switch` | `LLMError(status='kill_switch')` / `LLMClient.available=False` | 是（延迟） | 0 | 0 | 同 budget 延迟；若阶段可规则降级则按降级成功（`degraded=1`） |
| `lease_expired` | reaper 发现 `lease_until < now` | 是 | +1 | 0（无法确认是否已发请求；由 WP2 attempt 账记录实际物理尝试） | 回到 `retryable`，退避后重领；若 `retry_count >= max_attempts` → `failed` |
| `shutdown_released` | 优雅停机超时主动释放 lease | 是 | 0 | 0 | `retryable`，`next_attempt_at=now`（部署重启不应消耗重试额度） |
| `db_busy` | `sqlite3.OperationalError` 含 locked/busy | 不改变阶段终态 | 0 | 0 | claim/heartbeat/持久化写事务按短退避重试（见 §5.5）；不抛未捕获异常 |
| `internal` | 其他异常 | 是（有限） | +1 | 0 | 指数退避；达 max_attempts → `failed`；`error_summary` 只记类别+脱敏短文本，不含堆栈 |

**关键点**：

1. `LLMClient.chat_json` 内部已有 `retries+1` 次物理重试（默认 2 次重试，见 `app/llm.py:180-340`），这些重试发生在**同一个阶段 attempt 内**，每次成功/失败都经 WP2 `telemetry.record_attempt` 记账；阶段级 `retry_count` 只在阶段最终抛错后 +1。因此“阶段 attempt”与“物理 provider attempt”严格分离，`provider_attempts` 可由 WP2 `llm_attempts` 按 `trace_id+stage` 汇总核对（实现上阶段完成时把本次物理次数写入行，测试断言两者一致）。
2. 退避公式：`delay = min(STAGE_RETRY_MAX_SECONDS, STAGE_RETRY_BASE_SECONDS * 2 ** max(0, retry_count - 1))`；jitter：`delay *= 1 + uniform(-STAGE_RETRY_JITTER, +STAGE_RETRY_JITTER)`，再 `max(0.1, delay)`；`next_attempt_at = now + delay`。`Retry-After` 上限 `STAGE_RETRY_AFTER_MAX_SECONDS`。测试用可注入随机源/固定 seed 保证确定性。
3. 达上限判定：在写 `retryable` 之前判断 `retry_count + 1 >= STAGE_MAX_ATTEMPTS` → 直接写 `failed`（`error_category` 为最后一次错误），`finished_at=now`，并级联依赖失败。
4. `error_summary` 统一经 `telemetry.redact_text(exc_message, settings, max_chars=400)`；禁止写入 `str(exc)` 中可能含的 SQL/路径/URL query；HTTP 错误只记状态码与类别。日志同样不含正文/prompt/key。

---

## 5. Worker claim / heartbeat / reaper / fencing（SQL 与事务边界）

### 5.1 连接与事务约定

- 每类短操作独立连接、用完即关；**绝不在持有 `BEGIN IMMEDIATE` 时调用 LLM/HTTP/等待信号量**。
- 写操作统一 `BEGIN IMMEDIATE`；`busy_timeout`：claim `STAGE_CLAIM_BUSY_TIMEOUT_MS`（默认 3000），heartbeat `STAGE_HEARTBEAT_BUSY_TIMEOUT_MS`（默认 1000），persist/reaper 用 5000；连接 timeout 同步（参考现有 `db.connect(busy_timeout_ms=...)`）。
- 时间由 Python 生成 UTC ms 字符串作为参数传入 SQL（`now` 可注入用于测试）；部署假设单主机/时钟同步（多主机需改用 DB 时钟或 NTP 约束，列为风险）。

### 5.2 Claim（`stage_queue.claim_stages`）

```sql
-- 事务外：now = utc_ms()
BEGIN IMMEDIATE;
-- 1) 取候选（限制放大系数，避免一次取太多）
SELECT stage_key, namespace, article_id, content_hash, hash_version, analysis_version,
       stage, stage_version, status, attempt, retry_count, lease_epoch, queued_at, created_at
  FROM analysis_stage_runs
 WHERE namespace = ?
   AND status IN ('queued','retryable')
   AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
   AND (lease_until IS NULL OR lease_until <= ?)
 ORDER BY COALESCE(next_attempt_at, queued_at, created_at) ASC, stage_key ASC
 LIMIT ?;   -- 参数 = min(STAGE_CLAIM_BATCH * 4, 200)
-- 2) 在 Python 内按 §4.1 依赖表过滤出最多 STAGE_CLAIM_BATCH 个就绪阶段
--    （依赖状态从同表按 (namespace, article_id, content_hash, hash_version, analysis_version) 查询）
-- 3) 逐个条件更新（fencing：仅当仍是 queued/retryable 且 epoch 未变）
UPDATE analysis_stage_runs
   SET status = 'running',
       lease_owner = ?, lease_until = ?, heartbeat_at = ?,
       lease_epoch = lease_epoch + 1,
       attempt = attempt + 1,
       started_at = COALESCE(started_at, ?),
       updated_at = ?
 WHERE stage_key = ?
   AND status IN ('queued','retryable')
   AND lease_epoch = ?;   -- 期望 rowcount = 1
COMMIT;
```

- 任何一步 `rowcount != 1` 表示被其他 worker 抢先/状态变化：跳过该条，不视为错误。
- 不在事务内执行依赖判断以外的重活；候选过滤依赖查询走 `idx_stage_runs_generation`。
- 若 `BEGIN IMMEDIATE` 因 busy 失败：关闭连接，`sleep(min(2, 0.1 * 2^try)) + jitter` 后重试；**不增加 attempt/retry_count**，不记阶段错误；连续 busy 超过 `STAGE_CLAIM_MAX_BUSY_RETRIES`（默认 10）仅告警并回到 poll 循环。
- 同一进程 worker 线程各自 claim；不同进程/容器靠 SQLite 写锁 + 条件 UPDATE 互斥；测试用两个独立连接并发 claim 验证只有一个成功。

### 5.3 执行与心跳

- 每个 worker 进程启动一个 daemon 心跳线程（或复用主循环），维护 `active: dict[stage_key, LeaseHandle(lease_owner, lease_epoch, lease_until)]`；默认每 `STAGE_HEARTBEAT_SECONDS`（lease/3）执行一次：

```sql
BEGIN IMMEDIATE;
-- 对每个 active 句柄：
UPDATE analysis_stage_runs
   SET lease_until = ?, heartbeat_at = ?, updated_at = ?
 WHERE stage_key = ? AND status = 'running'
   AND lease_owner = ? AND lease_epoch = ?;
-- rowcount=0 → 失去 lease：置本地 cancel 标志（停止该阶段，丢弃结果，不再写库）
UPDATE analysis_runs SET heartbeat_at = ?, updated_at = ? WHERE id = ?;
COMMIT;
```

- 心跳失败（busy）：记 debug 计数，下个周期重试；若 `now + heartbeat_interval >= lease_until` 仍失败，主动停止该阶段（视为 lease 将失）。
- 阶段执行线程在调用 LLM 前/后检查 cancel 标志；LLM 调用本身不可中断时，完成后因 fencing 更新失败而丢弃结果（见 §5.4），不会产生重复结果。

### 5.4 完成/失败写入（fenced，结果与状态同事务）

```sql
BEGIN IMMEDIATE;
-- 1) 先条件更新阶段行（fencing）
UPDATE analysis_stage_runs
   SET status = ?,                    -- succeeded | skipped | retryable | failed
       engine = ?, model = ?, prompt_version = ?,
       result_ref = ?,                -- succeeded/skipped 时为 stage_key 或复用来源
       error_category = ?, error_summary = ?,
       degraded = ?, fallback_reason = ?, duration_ms = ?,
       retry_count = ?, provider_attempts = ?, budget_deferrals = ?,
       next_attempt_at = ?, retry_after_at = ?,
       lease_owner = NULL, lease_until = NULL,
       finished_at = CASE WHEN ? IN ('succeeded','skipped','failed') THEN ? ELSE NULL END,
       updated_at = ?
 WHERE stage_key = ? AND status = 'running'
   AND lease_owner = ? AND lease_epoch = ?;
-- rowcount 必须为 1；否则 ROLLBACK 并丢弃结果（zombie worker）
-- 2) rowcount=1 且 status=succeeded/skipped 且有结果：
INSERT INTO analysis_stage_results (stage_key, result_json, result_hash, created_at, updated_at)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT(stage_key) DO UPDATE SET result_json=excluded.result_json,
  result_hash=excluded.result_hash, updated_at=excluded.updated_at;
-- 3) 若 status=failed：把同 generation 依赖阶段置 failed/dependency_failed（条件 UPDATE）
-- 4) 更新 analysis_runs 聚合状态/计数/心跳（同一事务）
COMMIT;
```

- **为什么先 UPDATE 再写结果**：zombie worker 的 UPDATE 会因 `lease_epoch` 不匹配返回 0，从而不会写入/覆盖 `analysis_stage_results`；新 worker 已写入的结果不会被旧 worker 污染。
- 结果写入后阶段行 `result_ref=stage_key`；复用行 `result_ref=原 stage_key`，不写结果表。
- 写入 busy 重试：在 lease 仍有效时对上述事务整体重试（指数短退避，最多 `STAGE_PERSIST_MAX_RETRIES` 默认 5 次，总时长不超过 lease 剩余时间）；仍失败则放弃写入并让 lease 自然过期（reaper 重排），记录 warning；不重复调用 LLM（结果可短暂保留在内存，但进程退出即丢，属可接受重放）。

### 5.5 Reaper

运行时机：worker 启动时一次 + 每 `STAGE_REAPER_INTERVAL_SECONDS`（默认 30）一次；由独立连接短事务执行；多 worker 并发安全（条件 UPDATE）。

```sql
BEGIN IMMEDIATE;
-- 1) 过期 running 阶段
UPDATE analysis_stage_runs
   SET status = CASE WHEN retry_count + 1 >= ? THEN 'failed' ELSE 'retryable' END,
       retry_count = retry_count + 1,
       lease_owner = NULL, lease_until = NULL,
       error_category = CASE WHEN retry_count + 1 >= ? THEN 'lease_expired' ELSE 'lease_expired' END,
       error_summary = 'lease expired',
       next_attempt_at = CASE WHEN retry_count + 1 >= ? THEN NULL ELSE ? END,
       finished_at = CASE WHEN retry_count + 1 >= ? THEN ? ELSE NULL END,
       updated_at = ?
 WHERE status = 'running'
   AND (lease_until IS NULL OR lease_until < ?);
-- 2) 级联：第 1 步变成 failed 的 generation 的依赖阶段 → failed/dependency_failed
-- 3) 过期 analysis_runs：status='running' 且 lease_until < now → 'aborted' 或按是否仍有活跃阶段置 'running'/'partial'/'failed'
-- 4) 释放孤立的 analysis_runs（无活跃阶段、无终态聚合）
COMMIT;
```

- reaper 不删除 `analysis_stage_results`；不修改 `succeeded/skipped` 行；不增加 `attempt`（claim 已计）。
- reaper 的 `next_attempt_at` 使用 §4.2 退避公式（`retry_count` 为更新后的值）。
- `running` 但 `lease_until IS NULL` 的行（异常写入）同样按过期处理。
- 对 `analysis_runs`：若某 run 下仍有 queued/running/retryable 阶段，保持 `running` 并刷新聚合；若全部终态且有失败 → `partial/failed`；无失败 → `succeeded`。

---

## 6. 阶段执行、续跑与成功复用

### 6.1 模块职责归属（新文件为主，降低与 WP2 冲突）

| 模块 | 职责 | 归属 |
|---|---|---|
| `app/stage_queue.py` | 纯 DB 操作：`enqueue_stages`、`claim_stages`、`heartbeat_stages`、`complete_stage`、`fail_stage`、`reap_expired`、`aggregate_run`、`load_run_progress`；全部短事务、fencing、可注入 `now`/随机源 | WP4 新建 |
| `app/stage_worker.py` | 线程模型：`StageWorker`（poll → claim → 执行 → 持久化）、心跳线程、reaper 周期、stop event、shutdown grace；`WorkerPool` 生命周期挂到 `lifespan`（仅在 `STAGE_QUEUE_MODE=worker` 启动） | WP4 新建 |
| `app/stage_executors.py` | 阶段函数映射：`normalize/classify/relevance/tags/extract/value/embedding` → 调用现有 `tagging/relevance/extraction/valuation/backfill_embeddings` 的纯函数；输出结构化 dict；不直接写业务表 | WP4 新建（WP2 只改 telemetry 调用点，避免改 pipeline.py 大段） |
| `app/stage_inputs.py` | `save_article_input` / `load_article_input` 适配 `analysis_article_inputs`（或 WP3 等价存储） | WP4 新建 |
| `app/concurrency.py` | 分层并发：`ConcurrencyRegistry`（provider/model/source 信号量）、配置校验 `effective_worker_settings` | WP4 新建；`LLMClient`/`NewsClient` 各加 1 处 acquire（与 WP2 协调） |
| `app/db.py` | 仅 additive：`SCHEMA_SQL` 新表、`_TABLE_ADDED_COLUMNS`、`_migrate_columns`/`_missing_schema` 扩展、`_POST_MIGRATION_SQL` 索引、`analysis_jobs` 聚合写入辅助、prune 扩展 | WP4 小改；与 WP2/WP3 合并时逐段核对 |
| `app/jobs.py` | 保持旧 `JobManager` 语义；`STAGE_QUEUE_MODE=off` 时行为完全不变；`on` 时把 job 关联到 `analysis_runs`（新建 run、提交后由 worker 执行或适配旧 batch 入队），并更新 job 聚合字段；预算暂停仍 `queued` | WP4 小改；WP2 正在改该文件，需合并 |
| `app/main.py` | `/v1/jobs` 返回增补字段（在 DB 层 `_job_row` 兼容输出，端点尽量少改）；`/v1/stats/llm`/`/health` 队列统计扩展；可选 `GET /v1/analysis-runs/{run_uid}`（operator/admin） | WP4 小改；WP2 正在改 |
| `app/settings.py` | 新增 §8 配置项与校验 helper；不改旧默认值 | WP4 小改；WP2 正在改 |
| `app/telemetry.py` | `_attach_queue_stats` 增补 `stage_queue` 子对象（不删旧 `queue` 字段）；提供 `redact_text` 复用 | WP4 小改；WP2 正在改 |
| `app/pipeline.py` | **不改核心流程**；仅在 `STAGE_QUEUE_MODE=off` 保持旧路径。`on` 时新 ingest/适配器走 `stage_executors`；旧 `analyze_batch` 可保留为 legacy 模式 | WP2 主改；WP4 不抢 |

### 6.2 入队与复用（`enqueue_stages`，由 WP3 ingest / reconcile / batch 适配器调用）

输入：`analysis_run_id`、`namespace`、`article_id`、`content_hash`、`hash_version`、`analysis_version`、`input_parts_json`、阶段列表及各自 `stage_version`/`stage_input_hash`、`trace_id`。

对每个阶段：
1. 计算 `stage_key = sha256("v1\x1f" + namespace + "\x1f" + article_id + "\x1f" + content_hash + "\x1f" + hash_version + "\x1f" + stage + "\x1f" + stage_version).hexdigest()`（WP3 §6.1 原式）。
2. 若该 `stage_key` 已存在：不改写终态（`succeeded/skipped` 保持；`failed` 仅在 reconcile 显式重排时重置；`running` 不重复插入）；`INSERT ... ON CONFLICT(stage_key) DO NOTHING`。
3. 复用查找（同事务）：查 `analysis_stage_runs` 中 `namespace, article_id, stage, stage_version, stage_input_hash` 相同且 `status IN ('succeeded','skipped')` 且 `result_ref` 有效（结果行存在或 `skipped`）的最新一行；命中则插入新 `stage_key` 行：`status='succeeded'`、`result_ref=旧.stage_key`、`reuse_of=旧.stage_key`、`engine='cache'`、`fallback_reason='stage_reuse'`、`attempt=0`、`provider_attempts=0`、`finished_at=now`、`queued_at=now`、`created_at=now`；**不调 LLM、不复制结果**。
4. 未命中则插入 `status='queued'`、`attempt=0`、`retry_count=0`、`provider_attempts=0`、`budget_deferrals=0`、`lease_epoch=0`、`queued_at=now`、`created_at=now`、`updated_at=now`。
5. 与 WP3 `ingest_events` 状态更新、`analysis_article_inputs` 写入同一短事务提交（或同一 `BEGIN IMMEDIATE`）；失败整体回滚，HTTP 由 WP3 返回可重试。

### 6.3 阶段执行上下文与接口

```python
@dataclass(frozen=True)
class StageContext:
    settings: Settings
    llm: LLMClient
    input: ArticleInput          # 来自 analysis_article_inputs
    trace_id: str
    job_id: str                  # analysis_jobs.id 或 run_uid（用于 WP2 telemetry job_id）
    article_ref: str             # telemetry.pseudonym(article_id)
    analysis_run_id: int
    stage_key: str
    stage: str
    stage_version: str
    prior_results: dict[str, Any]  # 已成功前置阶段的解析结果（classify/tags/extract...）
    limiter: ConcurrencyRegistry
```

- 执行：`with telemetry.run_scope(trace_id=ctx.trace_id, job_id=ctx.job_id, article_ref=ctx.article_ref):` 内调用阶段函数；每个阶段内部使用现有 `telemetry.stage_scope(stage, prompt_version=..., settings=...)`（WP2 已埋点）。
- 阶段输出（result_json，字段与现有业务表对应，便于 WP3 投影）：
  - `normalize`: `{title, body, published_at, published_at_utc, source}`（规范化后，非必须持久化正文——输入表已存；可只存 hash/长度）。
  - `classify`: `{category, category_confidence, category_engine, industry, industry_confidence, industry_engine}`（与 `_AnalysisResult`/`save_analysis` 字段同名）。
  - `relevance`: `{relevance_score, relevance_engine, relevance_reason}`。
  - `tags`: `{hits: [{tag, confidence, evidence, engine}], tag_engine}`（evidence 截断 ≤200 字，不含正文）。
  - `extract`: `{results: [{schema_id, fields:[{name,value,raw_text,confidence,verified}]}], extract_engine}`。
  - `value`: `{score_version, value_score, value_band, category_fit, dimensions, evidence, reason, engine, model, prompt_version}`（沿用 `valuation` 输出，不存正文）。
  - `embedding`: `{model, dim, text_hash}`；实际向量写 `article_embeddings`（沿用 `save_embedding`）。
- 降级：阶段函数若因 LLM 不可用/预算/kill switch 走规则/确定性路径，仍可 `succeeded`，但必须 `degraded=1`、`engine` 记录真实引擎（`rules/deterministic/local`）、`fallback_reason` 记录原因；**不得把规则结果标成 `llm`**。若该阶段没有规则兜底且 LLM 被预算阻止 → 按 §4.2 `budget` 延迟。
- 与 WP2 的 `llm_attempts` 核对：阶段完成时把本次阶段内 WP2 记录的物理尝试次数（可从 `StageState.attempts` 或 `llm_attempts` 按 `trace_id+stage` 统计）写入 `provider_attempts`；预算拒绝/熔断拒绝不产生 `llm_attempts` 成功记录（`mark_blocked` 只写 `llm_stage_events`），因此自然为 0。

### 6.4 续跑与“仅未完成阶段”验收语义

- kill 发生在阶段 `running` 期间：lease 未释放 → 最长 `STAGE_LEASE_SECONDS` 后被 reaper 置 `retryable`；重启 worker 领取该阶段（`attempt+1`），已 `succeeded/skipped` 阶段不再领取、不再调用 provider。
- kill 发生在阶段完成提交之后：阶段已 `succeeded`，重启零调用。
- 同一 generation 内多个阶段并发（worker 并发 >1）：依赖未就绪阶段不会被领取；无重复结果（`stage_key` PK + fencing）。
- 跨 generation 复用：`title/body` 未变仅 `published_at/source` 变 → 按 WP3 矩阵只重跑 `extract/value`（`classify/relevance/tags/embedding` 复用）；WP4 只负责按 `stage_input_hash` 复用，矩阵由 WP3 入队方计算。

---

## 7. Shutdown 排空与恢复

`StageWorkerPool` 挂到 FastAPI `lifespan`（`main.py:337-382`）：

1. **启动**：`STAGE_QUEUE_MODE=worker` 时创建 `StageWorkerPool(settings, worker_count=STAGE_WORKER_CONCURRENCY)`；先 `reap_expired()` 一次；再启动 N 个 worker 线程 + 心跳线程 + reaper 线程；不阻塞启动（失败只告警，健康检查可见）。`off` 时完全不启动、不建连接。
2. **停止信号（SIGTERM / lifespan 退出）**：
   - 置 `stop_event`，worker 立即停止 claim 新阶段；
   - 已在执行的阶段：继续执行直到完成并 fenced 持久化（正常释放 lease），最多等待 `STAGE_SHUTDOWN_GRACE_SECONDS`（默认 20s，应 < compose `stop_grace_period` 与 `STAGE_LEASE_SECONDS`）；
   - 超时未完成：停止心跳，执行一次短事务 `UPDATE ... SET status='retryable', lease_owner=NULL, lease_until=NULL, next_attempt_at=now, error_category='shutdown_released', retry_count 不变 WHERE stage_key=? AND lease_owner=? AND lease_epoch=?`；执行线程若之后返回，fencing 失败会丢弃结果；
   - 关闭心跳/reaper 线程并 `join(timeout=...)`；关闭 HTTP 客户端（`llm.close()`）。
3. **异常 kill（SIGKILL/断电）**：不做任何清理；lease 过期后由任一存活 worker 的 reaper 或下次启动恢复。
4. **启动时旧 job 处理（兼容）**：`STAGE_QUEUE_MODE=off` 保持现有 `mark_stale_jobs_failed`；`on` 时：对关联 `analysis_runs` 且仍有 `queued/running/retryable` 阶段的 job，不标 failed，而是置回 `queued`（`error` 清空或保留脱敏说明），由 worker 继续；仅当 run 无阶段/全部终态且失败时才标 failed/partial。避免“重启即失败”与阶段续跑矛盾。

---

## 8. 并发分层与配置校验

### 8.1 分层模型

| 层 | 配置 | 默认 | 范围/校验 | 作用点 |
|---|---|---|---|---|
| stage worker | `STAGE_WORKER_CONCURRENCY` | 1 | 1–64；非整数/越界→默认+warning | worker 线程数/同时在途阶段数 |
| 旧 batch 篇级 | `ANALYZE_CONCURRENCY`（已有） | 100 | 1–200（保持） | `analyze_batch`（legacy，不改默认） |
| provider | `LLM_MAX_CONCURRENCY`（已有） | 100 | 1–200；非正数/非法→默认+warning（不再静默 clamp） | `LLMClient._semaphore` 或 `ConcurrencyRegistry` provider 信号量 |
| per-model | `LLM_MODEL_MAX_CONCURRENCY` | 0（继承 provider） | 0–200；0=不额外限制；负/非法→0+warning | 信号量 key=`llm_base_url\|llm_model` |
| per-source fetch | `NEWS_SOURCE_MAX_CONCURRENCY` | 2 | 1–32；非法→2+warning | `NewsClient.hydrate_bodies` 按 `article.source` 的信号量；与已有 `NEWS_DETAIL_CONCURRENCY`（1–64）共同生效（有效并发=min） |
| 详情拉取总并发 | `NEWS_DETAIL_CONCURRENCY`（已有） | 16 | 1–64 | `hydrate_bodies` 线程池 |
| LLM 超时 | `LLM_TIMEOUT`（已有） | 60 | >0；非法→60 | httpx timeout |

### 8.2 新增配置项（安全默认与校验）

| 配置项 | 默认 | 合法范围 | 非法处理 | 说明 |
|---|---|---|---|---|
| `STAGE_QUEUE_MODE` | `off` | `off|enqueue_only|worker` | 非法→`off`+warning | off=完全旧行为；enqueue_only=ingest/入队但不启动 worker（灰度/压测入队）；worker=启动阶段 worker |
| `STAGE_LEASE_SECONDS` | 60 | 10–3600 | 回退 60 | 阶段 lease 时长 |
| `STAGE_HEARTBEAT_SECONDS` | 20 | 1–1800 且 `< lease/2` | 回退 `max(1, lease//3)` | 心跳周期 |
| `STAGE_REAPER_INTERVAL_SECONDS` | 30 | 5–3600 | 回退 30 | reaper 周期 |
| `STAGE_CLAIM_BATCH` | 4 | 1–100 | 回退 4 | 单次 claim 上限（同时不超过 worker 数*2 时更保守） |
| `STAGE_CLAIM_BUSY_TIMEOUT_MS` | 3000 | 100–30000 | 回退 3000 | claim 写锁等待 |
| `STAGE_HEARTBEAT_BUSY_TIMEOUT_MS` | 1000 | 100–10000 | 回退 1000 | 心跳写锁等待 |
| `STAGE_PERSIST_BUSY_TIMEOUT_MS` | 5000 | 100–30000 | 回退 5000 | 结果写入等待 |
| `STAGE_PERSIST_MAX_RETRIES` | 5 | 0–20 | 回退 5 | 持久化 busy 重试次数 |
| `STAGE_MAX_ATTEMPTS` | 3 | 1–10 | 回退 3 | `retry_count` 上限（预算/熔断/shutdown 不计） |
| `STAGE_RETRY_BASE_SECONDS` | 2.0 | 0.1–600 | 回退 2.0 | 退避基数 |
| `STAGE_RETRY_MAX_SECONDS` | 300 | 1–86400 且 `>= base` | 回退 300 或取 max(base,300) | 退避上限 |
| `STAGE_RETRY_JITTER` | 0.2 | 0–1 | 回退 0.2 | 相对抖动比例 |
| `STAGE_RETRY_AFTER_MAX_SECONDS` | 600 | 0–86400 | 回退 600 | `Retry-After` 截断上限 |
| `STAGE_BUDGET_DEFER_BASE_SECONDS` | 30 | 1–3600 | 回退 30 | 预算延迟基数 |
| `STAGE_BUDGET_DEFER_MAX_SECONDS` | 900 | 1–86400 且 `>= base` | 回退 900 | 预算延迟上限 |
| `STAGE_BUDGET_MAX_DEFERRALS` | 0 | 0–1000（0=不限） | 回退 0 | 达上限后仍保持 retryable，固定最大间隔（不 failed） |
| `STAGE_SHUTDOWN_GRACE_SECONDS` | 20 | 0–300 且 `<= lease` | 回退 `min(20, lease)` | 优雅停机等待 |
| `STAGE_WORKER_POLL_SECONDS` | 2.0 | 0.1–60 | 回退 2.0 | 无任务轮询间隔（带 jitter） |
| `STAGE_RESULT_MAX_BYTES` | 65536 | 1024–1048576 | 回退 65536 | 单阶段结果上限 |
| `LLM_MODEL_MAX_CONCURRENCY` | 0 | 0–200 | 回退 0 | 每模型并发上限 |
| `NEWS_SOURCE_MAX_CONCURRENCY` | 2 | 1–32 | 回退 2 | 每来源抓取并发 |
| `STAGE_QUEUE_STATS_ENABLED` | 1 | 0/1 | 回退 1 | `/v1/stats/llm` 是否附带 `stage_queue`（关闭可省查询） |

**实现**：在 `app/settings.py` 增加 `_env_choice(name, default, allowed)`、`_env_int_valid(name, default, lo, hi)`、`_env_float_valid(...)`（非法时 `logging.getLogger('news_insight.settings').warning(...)` 并返回默认，不静默 clamp）；`Settings` 增加对应字段；`Settings.__post_init__`（frozen dataclass 用 `object.__setattr__` 或改为 `effective_*` 属性）做跨字段校验（heartbeat<lease/2、shutdown<=lease、base<=max）。或提供 `validate_settings(settings) -> list[str]` 在 `load_settings()` 与 worker 启动时调用并记录。旧配置项的默认值保持不变；`LLM_MAX_CONCURRENCY` 的越界处理改为回退默认并告警（不再 clamp，行为对正常值不变）。

### 8.3 并发获取顺序与死锁/锁约束

- 顺序固定：stage 执行槽（worker 数）→ provider 信号量（`LLMClient` 内已有）→ per-model 信号量（新增）→ HTTP；任何信号量等待**不持有 DB 事务/写锁**。
- 获取信号量用 `acquire(timeout=LLM_TIMEOUT)`；超时抛 `LLMError(status='timeout')` 归 `timeout` 可重试（不产生 HTTP 请求，`provider_attempts` 不增；与网络超时区分可加 `concurrency_timeout` 类别或记 `timeout`+`error_summary='semaphore_timeout'`）。
- `NewsClient.hydrate_bodies` 按来源分组用 `NEWS_SOURCE_MAX_CONCURRENCY` 信号量，不改变现有 `NEWS_DETAIL_CONCURRENCY` 线程池上限。

---

## 9. Jobs API 兼容增量与旧 Web/Android

### 9.1 `GET /v1/jobs`、`GET /v1/jobs/{job_id}` 增量字段（全部附加在 `data` 内）

保留旧键及类型：`id:str, status:str(queued|running|succeeded|failed), payload:dict, result:dict|null, error:str|null, created_at:str, started_at:str|null, finished_at:str|null`。新增：

```json
{
  "analysis_run_id": 12,
  "run_uid": "…",
  "heartbeat_at": "2026-12-30T14:02:03.123Z",
  "progress": {
    "total": 24, "succeeded": 18, "running": 2, "queued": 2,
    "retryable": 1, "failed": 1, "skipped": 0, "percent": 75.0,
    "by_stage": {"classify": {"succeeded": 4, "running": 0, "queued": 0, "retryable": 0, "failed": 0} }
  },
  "attempts": {
    "max_attempts": 3, "max_retry_count": 2, "total_retries": 3,
    "provider_attempts": 27, "budget_deferrals": 1,
    "by_category": {"rate_limit": 2, "network": 1}
  },
  "retry_after_at": "2026-12-30T14:03:00.000Z",
  "retry_after_seconds": 57,
  "partial": false,
  "degraded": false,
  "error_category": null
}
```

- 字段均为可空/默认值（`partial/degraded=false`、计数 0、`progress=null` 于无阶段旧 job），旧客户端反序列化忽略未知字段即可（WP3 §10.3 已确认现有 Web/Android 仅读旧键；联调时仍需核对 Android 序列化是否 `ignoreUnknownKeys`）。
- 旧 job 无 `analysis_runs` 时，新字段为 null/0/false，不查询阶段表（避免给旧数据加开销）。
- 新字段由 `db._job_row`/专用 `get_analysis_job` 组装：查询 `analysis_jobs` 行 + `analysis_runs` + 阶段聚合（`GROUP BY stage, status`，走 `idx_stage_runs_run_status`），小结果集；列表接口 `limit≤100` 用一次聚合查询按 `analysis_run_id IN (...)` 批量取，避免 N+1。
- `status` 语义映射（保持旧 4 值）：
  - `queued`：run 已创建但无阶段 running，或预算/熔断延迟中（沿用 `_pause_budget`）；
  - `running`：至少一个阶段 running，或有 queued/retryable 且正在推进；
  - `succeeded`：run 全部必需阶段终态，且无 `failed`；有部分失败时仍 `succeeded` 但 `partial=true`（与旧 `analyze_batch` 单篇失败仍返回成功一致）；`degraded=true` 当任一阶段 `degraded=1` 或 embedding 未完成；
  - `failed`：run 致命失败或全部目标失败（无 succeeded）或显式错误；`error` 为脱敏短句（≤2000，现有上限），`error_category` 机器可读。
- 预算/熔断延迟：job 置 `queued`，`retry_after_at` 给出下次最早重试时间，`error` 保留脱敏说明（“LLM 预算已达硬上限，已阻止新请求”），`error_category='budget'`；不标 failed、不删除阶段。
- 错误体：HTTP 层保持现有错误信封（`main.py` 全局处理器/`wire.py`）；jobs 的 `error` 只放脱敏摘要，**绝不返回堆栈/traceback/SQL/内部路径**；`analysis_runs.error_summary` 与阶段 `error_summary` 同样脱敏。`GET /v1/jobs/{id}` 404 保持现有行为。
- 提交接口：`POST /v1/jobs` 请求/响应结构不变（202 `{"data": job}`，429 `too_many_jobs` 结构不变）；同 payload 未完成作业复用逻辑不变（`find_active_job` 仍按 `status IN ('queued','running')` 与 payload 字符串匹配）。

### 9.2 旧 Web/Android 轮询兼容

- 轮询 `GET /v1/jobs/{id}` 的客户端只看 `status` 与 `result/error`：新实现不得引入新状态字符串（如 `partial/degraded/retryable` 只作为附加字段或 `result` 内字段，不写进 `status`）。
- 旧客户端可能以 `status in (succeeded, failed)` 作为终态：预算延迟期间保持 `queued`（旧代码已有此语义，见 `jobs.py:_pause_budget`），不会让客户端误以为结束；worker kill 后重启恢复期间保持 `queued/running`，最终才进入 `succeeded/failed`。
- 若需要展示“部分成功/降级/重试中”，由 WP9 在 Web/Android 读取新增可选字段；WP4 不改客户端。
- 兼容测试：对新增字段前后的 `/v1/jobs/{id}` JSON 做键集合 diff（旧键必须存在且类型不变）；用旧 Web/Android 的解析模型/单测（隔离环境）跑一遍；`result` 旧键（`run_id/mode/scanned/analyzed/skipped/errors/tag_engines/llm_enabled`）在 batch 适配路径仍存在。

### 9.3 可选诊断端点（非必须，按需实现）

- `GET /v1/analysis-runs/{run_uid}`（operator/admin 或服务 key）：返回 `analysis_runs` 摘要 + 阶段聚合（不含 article_id 列表/正文）；供运维与 WP2 成本报表关联。
- `GET /v1/analysis-runs?status=running&limit=...`：积压排查；仅服务 key/管理员。
- `/v1/stats/llm` 与 `/health` 的 `llm_metrics.queue` 保留旧 4 键（`queued/running/pending/oldest_queued_wait_seconds`），新增 `stage_queue: {queued, running, retryable, failed, oldest_queued_wait_seconds, active_runs}`；health 不返回内部地址/密钥。

---

## 10. 与 WP2 / WP3 的接口对接点

### 10.1 WP2（成本/遥测/预算）

| 接口 | WP4 用法 | 约束 |
|---|---|---|
| `telemetry.run_scope(trace_id, job_id, article_ref)` | 阶段执行线程内进入；`trace_id` 来自阶段行/ingest 事件；`job_id` 用 `analysis_jobs.id`（无 job 时用 `run_uid`）；`article_ref=telemetry.pseudonym(article_id)` | 不把 article_id 原文写进 metrics label；上下文在 worker 线程显式设置（不依赖线程继承） |
| `telemetry.stage_scope(stage, prompt_version=..., settings=...)` | 由阶段执行器/现有业务函数内部进入（WP2 已埋点）；WP4 不重复写 `llm_stage_events` | stage 名与 WP3 枚举一致（`normalize/classify/relevance/tags/extract/value/embedding`） |
| `LLMBudgetExceeded` / `LLMCircuitOpen` / `LLMError(status='kill_switch')` | 分类为 `budget/circuit_open/kill_switch` 延迟，不消耗 `retry_count/provider_attempts`；不把 job 标 failed | 依赖 WP2 在物理请求前抛出的行为（快照 `llm.py:158-192` 已具备） |
| `telemetry.evaluate_budget(settings)` | 仅 WP2 内部使用；WP4 不重复判断，只捕获异常 | 预算 hard limit 不在 WP4 绕过 |
| `llm_attempts` 表 | 阶段完成时汇总本次 `provider_attempts`（或由 WP2 提供 `StageState.attempts` 读取）；对账测试断言 `analysis_stage_runs.provider_attempts` 与 `llm_attempts` 按 `trace_id+stage` 计数一致（重试时） | 不读取 prompt/正文；不把成本字段写入阶段表（保持职责分离） |
| `_attach_queue_stats` | 扩展 `stage_queue` 子对象；保留旧 `queue` 键与语义 | 查询失败吞掉不影响 stats/health（沿用现有 try/except） |
| `telemetry.redact_text` | 所有 `error_summary`/job.error/日志使用 | 上限 400（job.error 保持 2000 截断） |

### 10.2 WP3（stage_key/幂等/投影）

- 入队方（WP3 ingest / reconcile）负责计算 `stage_key`、`stage_version`、`stage_input_hash`、`analysis_version`、受影响阶段矩阵；WP4 `enqueue_stages` 只做校验（`stage_key` 重算必须一致，否则拒绝该条 `input_invalid`，不建行）与复用查找/插入。
- `analysis_stage_runs` 的 `input_parts_json` 原样保存 WP3 传入值（仅各组 hash，无正文）；WP4 不解释其内容。
- WP3 `ingest_events` 与阶段入队在同一事务或“先落事件再入队、失败可重放”的顺序：重复 ingest 时 `INSERT ... ON CONFLICT DO NOTHING` 保证不重复建阶段；已终态阶段不被覆盖。
- 投影钩子：阶段全部必需阶段终态后，WP4 调用 WP3 提供的 `on_generation_ready(conn, namespace, article_id, content_hash, hash_version, analysis_version)`（同一短事务或紧随的短事务）；投影失败不把已成功阶段改回失败（保持 `succeeded`，由 WP3/reconcile 重试投影），避免重复 LLM 调用。
- `embedding` 阶段：不阻塞投影；WP3 投影完成后可独立入队；失败达上限仅 `failed` 阶段 + run `degraded=true`，不改变 `analyzed_articles.analysis_state='complete'`（或按 WP3 约定标 degraded，需与 WP3 统一）。
- 旧 `runs` 表：WP4 在 run 终态时写一条 `runs` 汇总（`scanned/analyzed/skipped/errors/detail` 脱敏），`analysis_runs.legacy_run_id` 关联，`analysis_jobs.result.run_id` 保持旧 `runs.id`；避免 `admin_summary` 双重计数（沿用 WP3/现有逻辑）。
- crawler 侧 `article_outbox`/drain 由 WP3 负责；WP4 不新增 crawler 代码。

---

## 11. 保留期与清理（与既有 prune 协作）

- `prune_old_data` 现有顺序先删派生表再删 `analyzed_articles`/`runs`/已完成 `analysis_jobs`；WP4 增加：
  1. 先删 `analysis_article_inputs` 中属于将被清理文章（`analyzed_at < cutoff` 且无活跃阶段）的行；
  2. 删 `analysis_stage_results` 时只删“所属 stage 行属于被清理文章且无其他行 `result_ref` 引用它”的结果；
  3. 删 `analysis_stage_runs` 中属于被清理文章且 `status IN ('succeeded','skipped','failed')` 的终态行；**永不**按时间删 `queued/running/retryable`（活跃/待重试），这些由 reaper/运维处理；
  4. 删 `analysis_runs` 中 `status IN ('succeeded','partial','failed','cancelled','aborted')` 且 `finished_at < cutoff` 的行；活跃 run 不删；
  5. `analysis_jobs` 删除条件保持现状（仅 succeeded/failed 且 finished_at < cutoff）。
- 配置：`STAGE_RETENTION_DAYS` 默认 0（跟随 `RETENTION_DAYS`，在 `prune_old_data` 的 cutoff 内清理）；若业务批准独立保留期，再新增 cutoff（WP3 §12.4 待批，不写死）。`RETENTION_DAYS=0` 时全部保留。
- `prune._DRY_RUN_TABLES` 保持现状清单（新增表不是必删项，旧库 dry-run 仍可工作）；`db.prune_old_data` 在表不存在时用 `sqlite_master` 探测跳过（兼容尚未迁移的库），或用 `_table_exists(conn, name)` 辅助。
- `analysis_runs`/stage 表体积控制：`result_json` 不存正文；输入快照在投影完成后可删（保留期到 run 终态后即清也可，按 `STAGE_RETENTION_DAYS`）；`error_summary` 截断。

---

## 12. 迁移、发布与回滚

### 12.1 迁移步骤（在隔离副本演练后再上线）

1. 只读检查：`PRAGMA user_version`（应仍为 2）、`journal_mode`、现有表/行数；用 `sqlite3.Connection.backup()` 生成副本（禁止直接复制活动 WAL 文件）。
2. 在副本上运行新版 `db.init_db()`：`SCHEMA_SQL` 建新表/索引 → `_migrate_columns()` 补 `analysis_stage_runs/analysis_stage_results/analysis_jobs` 新列（`BEGIN IMMEDIATE`）→ `_ensure_norm_version`/`_backfill_norms`（不变）→ `_POST_MIGRATION_SQL` 建新索引；重复运行幂等。
3. 只读部署验证：以只读挂载启动，schema 齐全时不写库可启动；缺新表/新列时 `_missing_schema` 报清晰错误（需把 `_TABLE_ADDED_COLUMNS` 纳入检查）。
4. 混合版本验证：旧代码（当前 HEAD 构建）读写新库：`save_analysis`、`update_analysis_job`、`JobManager`、`prune`、`GET /v1/jobs` 均正常（新表/新列 nullable/default，旧 INSERT 显式列清单不引用新列）；新代码读写旧库：先迁移再运行。
5. 发布顺序：WP2 合并 → WP4 迁移（`STAGE_QUEUE_MODE=off` 上线，仅建表/补列/字段兼容，无行为变化）→ 开 `enqueue_only` 验证入队/API 字段 → 开 `worker`（小并发 `STAGE_WORKER_CONCURRENCY=1`）→ 观察积压/错误率/成本后再调。

### 12.2 回滚

- **代码回滚优先**：`STAGE_QUEUE_MODE=off`（立即停止 claim/心跳/reaper；新表保留无害）；恢复旧镜像/代码；旧代码可安全读写新库（additive）。若已产生 `analysis_jobs` 处于 queued/running 且带 `analysis_run_id`，旧代码启动时 `mark_stale_jobs_failed` 会按旧语义标 failed（可接受的回滚行为，阶段表保留供排查）。
- **不删表/不删列**；不做 destructive down migration。需要清理数据时在停机窗口、备份副本验证后用独立脚本执行；优先 forward fix。
- **回滚开关**：`STAGE_QUEUE_MODE=off` 立即停 worker；`STAGE_QUEUE_STATS_ENABLED=0` 关闭新增队列统计（减少查询）；预算/熔断仍由 WP2 开关控制。
- **混合版本窗口**：旧 worker 不会领取新阶段（不识别表）→ 阶段滞留 queued，属预期；旧代码的 `init_db` 不会删新表/新列；旧 `prune_old_data` 不清理新表（需新代码 prune 或手工）。旧 `mark_stale_jobs_failed` 可能把新代码 queued/running 的 job 标 failed（滚动重启窗口）→ 建议整容器切换、避免新旧 worker 长期混跑；若被误标，新代码 worker 仍可继续阶段，但 job 状态需 reconcile 修复（设计 `reconcile`/启动修复：run 仍活跃时把 job 状态恢复为 running/queued）。

---

## 13. 测试用例清单与验收命令

### 13.1 测试资产（全部隔离 tmp_path 临时 DB + mock LLM/HTTP；不访问真实模型/网络/生产）

建议新增：`tests/test_wp4_migration.py`、`tests/test_wp4_stage_queue.py`、`tests/test_wp4_worker_lease.py`、`tests/test_wp4_retry_backoff.py`、`tests/test_wp4_resume_reuse.py`、`tests/test_wp4_shutdown.py`、`tests/test_wp4_concurrency.py`、`tests/test_wp4_jobs_api_compat.py`。共享 `tests/conftest.py` 已有 `settings` fixture；新增 fake clock/随机源 fixture。

### 13.2 用例清单（对应验收：kill/断网/429/SQLite busy/重启续跑/无重复/旧客户端）

| # | 场景 | 断言 |
|---|---|---|
| M1 | 旧 schema 副本执行 `init_db` 两次 | 新表/列/索引齐全；第二次无变化；`PRAGMA user_version==2`；旧表数据不变 |
| M2 | 旧代码写入模拟（按旧列清单 INSERT/UPDATE `analysis_jobs`、`save_analysis`） | 成功；新列保持默认/NULL；新代码读取兼容 |
| M3 | 只读库缺新表/新列 | `init_db` 抛清晰错误含缺失表/列名；schema 齐全只读库可启动且不写 |
| M4 | `prune` dry-run 旧库缺新表 / 新库 | 不迁移不写；新库按规则删终态不删活跃阶段 |
| C1 | 两连接并发 claim 同一阶段 | 恰一个 rowcount=1；另一个无任务；`attempt=1`、`lease_epoch=1`、`lease_owner/lease_until` 正确 |
| C2 | lease 未过期再次 claim | 不可领取；reaper 后过期才可 |
| C3 | 依赖未就绪（classify 未完成 claim relevance） | 不领取；classify 失败→relevance/tags/extract/value 级联 `failed/dependency_failed`；classify `skipped`→依赖可领取 |
| H1 | 心跳续租 | `lease_until` 延长、`heartbeat_at` 更新、`lease_epoch` 不变；过期 lease 心跳 rowcount=0 → 本地 cancel |
| H2 | reaper | 过期 running → retryable（保留 stage_key/结果），`retry_count+1`；达 max → failed；重复 reaper 幂等；不触碰 succeeded |
| H3 | zombie worker（lease 过期后被重领，旧 worker 晚到提交） | 旧 worker fenced UPDATE rowcount=0，不覆盖结果；新结果保留 |
| R1 | 429 + `Retry-After` | `retryable`；`next_attempt_at >= now + min(retry_after, cap)`；`retry_count+1`、`provider_attempts+1`；`retry_after_at` 记录 |
| R2 | 网络/超时/5xx 退避+jitter（固定 seed） | 指数序列与上限正确；`next_attempt_at` 单调退避；达 `STAGE_MAX_ATTEMPTS` → `failed`（不无限重试） |
| R3 | `schema_invalid` / 输入不合法 / 401/400 | 直接 `failed`，无第二次 claim/无额外 provider 调用 |
| R4 | 预算 hard limit（mock `LLMBudgetExceeded`，无 HTTP） | 阶段 `retryable`、`error_category='budget'`、`retry_count` 与 `provider_attempts` 均 0、`budget_deferrals+1`、退避至 `next_attempt_at`；job 保持 `queued` + `retry_after_at`；预算恢复后可继续 |
| R5 | 熔断 `LLMCircuitOpen` / kill switch | 同 R4 延迟语义；不消耗 provider 重试额度；有规则兜底的阶段降级成功且 `degraded=1`、`engine` 非 llm |
| K1 | kill 模拟（线程中止/独立子进程 `terminate` 后丢弃连接） | lease 过期→reaper→重启 worker 只领取未完成阶段；已 succeeded 阶段 provider mock 调用数不增加；最终每个 stage_key 恰一结果行 |
| K2 | kill 在“LLM 返回后、持久化前” | 阶段重试一次（attempt+1），结果最终唯一；文档记录此窗口可能重复一次 provider 调用（可接受残余） |
| N1 | 断网（mock httpx 连接错误）→恢复 | 阶段 retryable network；恢复后成功；不卡 running；job 不误标 failed |
| B1 | SQLite busy：另一连接持有 `BEGIN IMMEDIATE` | claim 在 busy_timeout 内重试/退避，不增加 attempt/retry_count；持有期间不调用 LLM；释放后成功 |
| B2 | 持久化时 busy（结果已算出） | 在 lease 内重试写；最终成功或释放 lease 由 reaper 重排；无未捕获异常/无重复结果行 |
| S1 | 优雅 shutdown | 停止新 claim；在途阶段在 grace 内完成并释放 lease；超时释放为 `retryable/shutdown_released`、`retry_count` 不变；线程有界退出 |
| S2 | 启动恢复 job | 有活跃阶段的 job 不被 `mark_stale_jobs_failed` 标 failed，恢复 queued/running 由 worker 续跑；无阶段的旧 job 行为不变 |
| U1 | 复用：同 article 新 content_hash 但 `stage_input_hash/stage_version` 相同 | 新 stage 行直接 `succeeded`、`reuse_of` 指向旧行、`engine='cache'`、provider 调用 0；结果引用可解引用 |
| U2 | `stage_version` 提升 | 新 stage_key 重新 queued 执行；旧行保留 |
| A1 | jobs API 兼容 | 旧键集合/类型与基线一致；新字段存在且 nullable/默认；`status` 仅旧 4 值；`result.run_id` 保留；`error` 无堆栈/key/正文；列表与详情一致；404/429 不变 |
| A2 | 部分成功/降级/重试中 | job `partial=true`（有 failed 且有 succeeded）、`degraded=true`（规则降级）、`retry_after_at` 非空；旧客户端按 4 状态轮询可到终态 |
| A3 | 旧 Web/Android 契约 | 现有前端/Android 模型解析新增字段不失败（隔离运行对应单测）；JSON 旧字段逐键 diff |
| P1 | 并发配置校验 | 0/-1/abc/越界/heartbeat>=lease/ jitter>1 均安全回退默认并 warning；provider/model/source 信号量在 mock 下最大并发不超过配置；等待信号量时不持 DB 写锁 |
| P2 | 队列可观测 | `/v1/stats/llm` `queue` 旧键保留 + `stage_queue` 计数/最老等待正确；`/health` 不泄露内部地址/密钥；查询失败不影响健康返回 |
| P3 | 隐私 | 阶段表/结果/错误/日志断言不含正文、prompt、API key、Cookie、URL query |

### 13.3 验收命令（实施后执行；当前未改码，不声称已运行通过）

```powershell
cd E:\news-insight
.venv\Scripts\python.exe -m pytest -q tests/test_wp4_migration.py tests/test_wp4_stage_queue.py tests/test_wp4_worker_lease.py tests/test_wp4_retry_backoff.py tests/test_wp4_resume_reuse.py tests/test_wp4_shutdown.py tests/test_wp4_concurrency.py tests/test_wp4_jobs_api_compat.py
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check app tests tools
.venv\Scripts\mypy.exe
# 迁移/回滚演练（仅在临时副本目录执行，不触碰生产）
# 1) 用 sqlite3.Connection.backup() 复制测试库 2) 新版 init_db 两次 3) 旧代码读写 4) STAGE_QUEUE_MODE=off 回滚启动
```

- 说明：本地 `.venv` 为 Python 3.14.7（已确认存在）；CI 覆盖 3.10–3.14。测试不得访问真实 LLM/爬虫/生产站点。
- 故障注入（kill/断网/429/busy）全部在测试内 mock/子进程/临时 DB 完成；验收口径见 §13.2 K/R/N/B。

---

## 14. 风险、未决项与交接

1. **并行编辑冲突（高）**：WP2 正在修改 `db.py/jobs.py/pipeline.py/llm.py/main.py/settings.py/telemetry.py`（快照时 `jobs.py:154` 半编辑）。WP4 应以新模块（`stage_queue.py/stage_worker.py/stage_executors.py/stage_inputs.py/concurrency.py`）为主，`db.py`/`settings.py`/`jobs.py`/`telemetry.py` 只做可定位的小段 additive 修改；合并顺序在 WP2 之后，逐段核对字段名与 `_ADDED_COLUMNS` 机制，避免同名表/列/索引冲突。
2. **输入快照归属（需 lead/WP3 确认）**：§3.4 `analysis_article_inputs` 是崩溃恢复的必要条件；若 WP3 ingest 采用其他存储，保持 `stage_inputs.load_article_input()` 接口即可，表可移除。未确认前不得假设 `analyzed_articles` 可提前写入（会破坏旧投影可读）。
3. **SQLite 单写者争用（中）**：心跳/结果写入/reaper/投影/API 写共享单写锁；通过短事务、分离 busy_timeout、心跳周期≥lease/3、reaper 周期、`busy_timeout` 重试降低风险；WAL 下读不阻塞写。若心跳写入频繁导致 busy，可把同进程多阶段心跳合并为一次事务（已在 §5.3 设计）。
4. **崩溃窗口重复 provider 调用（中，可接受）**：LLM 返回后、结果提交前崩溃会重放一次阶段；无法在不依赖 provider 幂等键的情况下完全消除。缓解：立即持久化、lease 心跳、fencing 防覆盖；验收要求“已成功阶段不重复调用”，不承诺“在途崩溃零重复”。
5. **时钟与多主机（中）**：lease/next_attempt 比较依赖 UTC 时钟；当前单主机部署假设。多主机需 NTP 或改用 SQLite 时钟/集中时间源；测试注入 now。
6. **旧客户端行为变化（低）**：预算暂停/恢复期间 job 可能在 `running→queued` 间回退（现有 `_pause_budget` 已存在）；`partial/degraded` 仅附加字段；不得改变 4 状态语义。回滚时旧 `mark_stale_jobs_failed` 可能把新队列 job 标 failed，需整容器切换或 reconcile 修复。
7. **prune 与复用引用（低）**：删结果时需检查 `result_ref` 引用，避免悬空；投影读取遇缺失引用按未完成处理并由 reconcile 重排（不崩）。保留期策略（`STAGE_RETENTION_DAYS`、结果保留多少 generation）属 WP3 §12.4 待业务批准，默认跟随 `RETENTION_DAYS`，不写死。
8. **配置默认保守**：`STAGE_QUEUE_MODE=off`、`STAGE_WORKER_CONCURRENCY=1`、不提高任何既有并发默认值；符合“不以增加并发作为默认提速”。
9. **未决业务决策（沿用 WP3 §12，不擅自冻结）**：`max_attempts`/退避基数与上限、预算延迟上限、结果/阶段保留期、是否启用旧 batch 适配（`/v1/jobs` 走阶段队列）与灰度比例；本文给出的是安全默认草案，需业务/运维批准后冻结。

---

## 15. 证据索引

- 计划：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md:216-241`（WP4）、`409-420`（§6 回滚）、`438`（报告模板）。
- WP3：`E:\news\docs\implementation-reports\wp3-contract-design.md` §3.2（`analysis_stage_runs/results` DDL）、§5.2（状态机）、§6（stage_key/依赖/矩阵）、§10.3（API 增补原则）、§13（给 WP4 交接）。
- insight 现状（HEAD `2a4c55c` + WP2 脏工作区，2026-12-30 22:01–22:06）：`app/db.py:46-342,384-433,464-613,696-1058,1795-1895`；`app/jobs.py:28-228`；`app/pipeline.py:77-601`；`app/llm.py:36-342`；`app/telemetry.py:104-245,514-662,713-766,1016-1049`；`app/main.py:228-232,337-382,473-491,1953-2030`；`app/settings.py:16-206`；`app/prune.py:14-115`；`app/lockfile.py:54-116`；`app/news_client.py:55-71`；`E:\news-insight\AGENTS.md:191-198,237-260,329-437,550-578`。

（完）