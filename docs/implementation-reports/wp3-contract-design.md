# WP3 契约设计：crawler→insight 增量、freshness、幂等事件与补偿

- 文档状态：设计草案（只读审计产出，未修改任何代码/配置/数据库）
- 对应计划：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md` WP3（§4，第 188–214 行）、§2.2（第 78–90 行）、§3（第 92–116 行）、WP4 依赖（第 216–241 行）
- 范围：`E:\news`、`E:\news-insight`；不改生产（`E:\newsdocker\v3`、生产 DB、`.env`、容器），不提交。
- 说明：本文中的表名/字段名为**最小契约草案**；WP4 可在不破坏本契约的前提下扩展 lease/重试字段。未确定的业务阈值（freshness 目标、调度频率、来源限速、保留期）在 §12 列为待批决策，不写成默认事实。

---

## 0. 结论摘要

1. 现链路是“crawler 全量 upsert → scheduler 成功后调 insight POST /v1/jobs → insight 自己按 `published_desc` 分页拉 `status=ok` 列表，仅按 `article_id` 是否已在 `analyzed_articles` 判断跳过”。没有跨服务事件、没有 run ledger、没有内容版本比较、没有补偿与 freshness 定义。
2. 最小可行契约：crawler 侧新增 `crawl_runs / crawl_run_sources / crawl_source_state / scheduler_state / article_outbox`；`save_article` 在同一写事务里写 outbox（只存指针和 hash，不存正文）；scheduler/独立命令按 lease 批量 drain 到 insight 的新增幂等 ingest 端点；insight 以 `stage_key` 持久化阶段运行状态与结果引用，按输入分组 hash 只复用/重跑受影响阶段；新增只读 reconciliation 与 freshness 报表命令。
3. 现有 `articles.content_hash` 是“正文去重指纹”（短正文才含标题，且不覆盖发布时间/来源），**不能直接当分析版本键**。本契约保留其语义不变，新增带算法版本的 `analysis_hash`（输入快照指纹）作为跨服务 `content_hash`；旧字段在 API/事件中以 `body_content_hash` 别名并存。
4. `E:\news` 现有 scheduler 只有 09:00/15:00 固定时刻、无 misfire 补跑、拿不到锁直接返回 1、触发 insight 失败只记日志；这些就是补跑/outbox/reconciliation 要填补的缺口。按现有 09:00/15:00 调度**不可能**达到平均 ≤30 分钟 freshness，必须由业务先决定目标口径与调度/来源限速策略（§12）。

---

## 1. 现状证据（文件:行号）

### 1.1 crawler 调度、入口与 Compose

| 事实 | 证据 |
|---|---|
| 默认调度 `09:00,15:00`、时区 `Asia/Shanghai`、days=3；`--once` 立即执行 | `E:\news\scheduler.py:26-28`、`243-255`、`266-271` |
| `next_run_at` 只是“严格晚于 now 的下一个时刻”，没有“上次计划时刻/错过补跑”状态；恰好等于触发时刻会跳到次日 | `E:\news\scheduler.py:49-58`（`candidate > now` 在第 54 行） |
| 主循环计算下一次时刻并 sleep；进程重启/停机期间错过的 slot 不会补跑 | `E:\news\scheduler.py:219-240` |
| 抓取成功后仅以 HTTP `POST {INSIGHT_URL}/v1/jobs`、payload `{"type":"analyze","limit":ANALYZE_LIMIT}` 触发分析；失败只 warning、不重试、不记录待办 | `E:\news\scheduler.py:86-113`、`190-208`（第 204-205 行） |
| 单实例锁 `FileLock` 在 `/app/data/.crawl.lock`；拿不到锁直接返回 1，**不记录被跳过的运行** | `E:\news\scheduler.py:116-169`、`193-196`；`docker-compose.yml:48` |
| 锁文件内容只写 pid；flock/msvcrt 随进程退出释放，但不会清理陈旧文件内容，也没有“持有者/启动时间/为何占用”的诊断字段 | `E:\news\scheduler.py:131-145`、`154-169` |
| SIGTERM 触发 `proc.terminate()`，10s 后 kill；compose `stop_grace_period: 30s` | `E:\news\scheduler.py:172-187`；`docker-compose.yml:60-62` |
| scheduler 环境变量白名单：`SCHEDULE_TIMES`、`SCHEDULE_TIMEZONE`、`CRAWL_DAYS`、`CRAWL_CONFIG`、`CRAWL_DB`、`CRAWL_LOCK_FILE`、`INSIGHT_URL`（默认 `http://host.docker.internal:8020`）、`INSIGHT_API_KEY`、`ANALYZE_LIMIT` | `docker-compose.yml:41-52` |
| entrypoint：`api` 以 `uvicorn --workers 1` 启动；`scheduler` 直接 exec `scheduler.py`；`run/init` 默认落到 `/app/data/news.db`；scheduler/api/crawler 共用 `./data` 卷 | `E:\news\docker\entrypoint.sh:17-18`、`38-48`、`53-65`；`docker-compose.yml:10-29`、`32-58`、`64-104` |
| scheduler 与 api 共享同一 news.db；scheduler 的锁只约束 scheduler 自己，**API 的 crawl 作业不拿这把锁**（`execute_crawl` 直接并发调用 `run_source`） | `E:\news\news_api\tasks.py:79-147`（114-126 行）、`scheduler.py:193-196` |
| API crawl 作业没有触发 insight（只有 scheduler 触发）；API extract 写入的文章也不会主动通知 insight | `news_api\tasks.py:79-147`、`154+`；`scheduler.py:204-205` |

### 1.2 crawler 数据/写路径/API

| 事实 | 证据 |
|---|---|
| `SCHEMA_VERSION = 12`；`articles` 主键 `(source, url)`，`crawl_jobs` 存作业；无 run/outbox/事件表 | `E:\news\news_crawler.py:60`、`64-132`（articles 第 65-102 行、crawl_jobs 第 114-124 行） |
| `article_id = sha256(source + "\x1f" + url).hexdigest()[:32]`，稳定、不随正文变化 | `news_crawler.py:171-174` |
| 既有 `content_hash_for(title, content)`：对 `clean_text(content)` 求 sha256；正文 < `MIN_CONTENT_LENGTH=100` 时把 `clean_title(title)` 纳入；空正文返回空串；**不包含 publish_time/source** | `news_crawler.py:177-194`；`url_extract.py:40` |
| 内容去重在 `BEGIN IMMEDIATE` 写事务中找同 `source`、`status='ok'`、同 `content_hash`、rowid 最小的规范行；其余写 `duplicate`；触发器 `trg_articles_content_hash_sync` 会在正文/短正文标题变化时把旧指纹清 NULL | `news_crawler.py:197-239`、`1022-1031` |
| `save_article` 使用 `INSERT ... ON CONFLICT(source,url) DO UPDATE` 偏更新：空串不覆盖旧值；`updated_at = now_iso()`（本机/容器本地墙钟，格式 `YYYY-MM-DD HH:MM:SS`，无时区）；`first_seen_at` 只在首次插入写 | `news_crawler.py:3260-3415`（upsert 3310-3369、stamp 3307、插入/更新 3395-3396） |
| `now_iso()` 使用 `dt.datetime.now().astimezone()`，是进程本地时区墙钟（容器 `TZ`），不是 UTC，也不带偏移 | `news_crawler.py:167-168`；`docker-compose.yml:20`、`42` |
| `save_article(commit=True)` 先 `conn.commit()`，commit 后才做 best-effort 原文归档；归档失败只记日志 | `news_crawler.py:3399-3414`、`3418-3440` |
| `run_source` 每个站点开独立 SQLite 连接、各自线程；异常被吞并计入 `error`；只返回 `counts`，没有站点开始/结束/耗时/停止原因/错误分类入库；`delay` 是单站点内请求间隔 | `news_crawler.py:4324-4455`（连接 4347、entries 排序 4401、delay 4405、异常 4447-4449） |
| `cmd_run` 在 `init_db` 后建 `workers` 线程池（默认配置 16，本机配置不硬编码在此）；只打印汇总；没有持久化 run 记录；退出码只在“有效产出为 0 且存在失败”时非 0 | `news_crawler.py:4477-4546`、`4464-4474` |
| 迁移方式：`executescript(SCHEMA_SQL)` → `BEGIN IMMEDIATE` → `_migrate_schema`（按 `PRAGMA user_version` 逐列 ALTER/回填/建索引/触发器）→ 置版本；早退条件逐项检查列、索引、触发器、指纹缺口 | `news_crawler.py:1069-1088`、`830-882`、`1022-1033` |
| WAL + `busy_timeout=30000`；迁移有短重试 | `news_crawler.py:57-59`、`1036-1066` |
| `articles` 已有索引 `idx_articles_status_updated(status, updated_at DESC, source, url)`，但没有按 `(updated_at, article_id)` 升序的稳定 keyset 索引 | `news_crawler.py:142-164`（149-150 行） |
| API 列表只支持 `page/page_size/order` 等，无增量游标；`row_to_article` 输出 `fetched_at`（first_seen_at）、`updated_at`、`status` 等；`/v1/articles` 用 `OFFSET` 分页 | `E:\news\news_api\db.py:117-188`、`191-319`（253-263、292-299）；`news_api\models.py:78-108` |
| API 详情/列表已返回 `publish_time_source/raw`、`deadline`、`content_length`、`body_html`（仅详情）、`timezone`；不返回 `content_hash`/分析版本 | `news_api\db.py:145-188`、`275-290` |
| `/v1/sources` 只返回 source/total/ok/latest_published_at/latest_updated_at；`/v1/stats` 无 freshness/队列信息 | `news_api\db.py:346-418` |
| `JobManager`：`crawl_jobs` 持久化；启动时把遗留 `running` 标 failed 并重新提交 `queued`；`create` 用 `BEGIN IMMEDIATE` 做同 type+payload 未完成作业复用与排队上限；`_run` 用条件 UPDATE 领取 queued→running；无 lease/heartbeat/退避/阶段进度；已完成作业保留 30 天 | `E:\news\news_api\jobs.py:26-29`、`82-103`、`120-141`、`143-181`、`196-235`、`259-299` |

### 1.3 insight 现状（ingest/分析/阶段/DB/API）

| 事实 | 证据 |
|---|---|
| `analyze_batch` 从上游拉 `status=ok`、`order=published_desc` 的分页列表；分页是 page 偏移，不是游标 | `E:\news-insight\app\news_client.py:121-128`、`182-207` |
| “是否已分析”只按 `article_id` 在不在 `analyzed_articles` 判断（除非 `force`）：`analyzed_set = db.analyzed_ids(conn)`；已分析即 skipped，不比较 hash/updated_at/版本 | `E:\news-insight\app\pipeline.py:344-358`；`app\db.py:821-831` |
| 只为未分析的 article 拉详情正文；正文缺失/空则计错误、不入库，下次重试 | `pipeline.py:349-368`（360-365 行） |
| 每篇在 worker 内依次执行：分类+行业（1 次 LLM）→ 语义相关性 → 类内打标（other 短路规则）→ 抽取（按命中 schema）→ 价值分（other 可 deterministic），失败各自降级；没有任何阶段结果持久化/复用 | `pipeline.py:56-190`（分类 81-112、相关性 116-126、打标 148-169、抽取 170-181、价值 128-147/187）、`131-147` |
| 主线程用 `SAVEPOINT` 写单篇，按 `ANALYZE_WRITE_BATCH` commit；`save_analysis` 是整篇“替换式”UPSERT：UPSERT 主行、DELETE+INSERT `article_tags`/`extractions`，同事务写价值分/清空旧价值分；**没有跨 hash 的旧结果保留** | `pipeline.py:193-228`、`375-407`、`450-451`；`db.py:639-818`（762-818） |
| 批次结束后 best-effort `embed_missing` 补向量，失败只记日志；嵌入表主键 `article_id`，只保留当前模型的一行 | `pipeline.py:468-477`；`db.py:255-263` |
| `runs` 只有 started/finished/mode/scanned/analyzed/skipped/errors/detail（detail 截断 2000）；无 trigger/游标/版本/错误分类/阶段耗时 | `db.py:99-109`、`850-872`；`pipeline.py:311-320`、`454-457` |
| `analysis_jobs` 进程内单线程执行器；提交持有 `.insight.job-<id>.lock` 租约；`start()` 仅在拿到分析锁时把 stale queued/running 标 failed；运行中再拿 `ANALYZE_LOCK`，拿不到直接标 failed（不排队等待）；无 heartbeat/阶段重试 | `app\jobs.py:28-74`、`82-125`、`127-207`；`db.py:960-1001` |
| `analyzed_articles` 主键仅 `article_id`；没有 content_hash/hash_version/analysis_version/source_updated_at/ingested_at；`analyzed_at` 由 `_now()` 生成，UTC `YYYY-MM-DD HH:MM:SS`（无 Z） | `db.py:46-77`（48、76 行）、`387-388`、`639-731` |
| 迁移：`executescript(SCHEMA_SQL)` → `_migrate_columns()` 用 `_ADDED_COLUMNS` 幂等 ADD COLUMN → `_ensure_norm_version`（`PRAGMA user_version=2` 用于检索归一化版本，不能当 schema 版本用）→ `_backfill_norms` → `_POST_MIGRATION_SQL`；没有通用 schema 版本号，无外键 | `db.py:43`、`353-376`、`450-496`、`499-556`、`558-636`；`E:\news-insight\AGENTS.md:432-436` |
| 保留期：`prune_old_data` 按 `analyzed_at < cutoff` 硬删除派生表/通知/价值分/嵌入/抽取/清单、`analyzed_articles`、`runs`、已完成 `analysis_jobs`；无 tombstone | `db.py:1738-1838`；`AGENTS.md:434`、`611` |
| 已分析列表返回字段由 `_LIST_COLUMNS` 固定（含 `analyzed_at`、不含正文）；详情返回整行（剔除归一列）并附 tags/extractions；API 统一信封 `{code,msg,data,meta}` | `db.py:1158-1165`、`1375-1405`；`main.py:1367-1474`、`1655-1690`；`app\wire.py:1-13` |
| `/v1/sources` 只按已分析文章聚合 count/avg_confidence/latest_published_at，无上下文表/分析时间 | `db.py:1520-1540`；`main.py:1285-1298` |
| `/v1/jobs`：POST 创建/复用同 payload 作业；GET 列表/详情；`/v1/runs` 只列 runs；`/v1/analyze` 同步接口 | `main.py:1330-1365`、`1922-1970` |
| 没有 ingest 端点、没有按事件拉取/推送、没有 freshness 字段；Web/Android 目前只读取既有 `analyzed_at`（以及文章基础字段），没有 freshness 对象 | `E:\insight-web\src\api\article.ts:52`、`articles.ts:23`；`E:\androidapp\...\ArticleDetailModels.kt:57`；`E:\news-insight\app\main.py` 路由清单 |

### 1.4 WP2 并行改动与接口边界（不等同于假设字段）

- WP2 会在 `app/pipeline.py` 阶段入口/退出、`app/llm.py` 物理请求、`app/jobs.py`、`app/settings.py` 与 schema/health/stats 上增加 trace/成本/预算字段（计划第 163–186 行）。本文**不假设**其表名、字段名或是否新增列；WP3 仅约定：
  - `stage` 枚举与 WP2 事件中的 `stage` 同名（见 §6）；`analysis_stage_runs` 是幂等状态与结果引用的唯一事实源，WP2 可按 `stage_key`/`stage`/`trace_id` 关联，不反向要求 WP3 读取成本字段。
  - `trace_id` 作为可空不透明字符串透传（ingest 请求/事件、`analysis_stage_runs`、`runs`），生产方由入口生成或透传；不含用户隐私。
  - 预算熔断/kill switch 返回“未执行”时，WP3 阶段状态记 `retryable`（`error_category='budget'`）或按降级规则成功并标注引擎，不得伪装成功；是否消耗 provider 重试额度由 WP2/WP4 分类决定。
  - 两个 WP 同时改 `db.py` 的风险：新表/新列都用 additive DDL（`CREATE TABLE IF NOT EXISTS`、`_ADDED_COLUMNS`）；`SCHEMA_SQL` 与 `_POST_MIGRATION_SQL` 的修改由集成 Agent 合并，避免同名表/索引；WP2 新增列不得设为 NOT NULL 导致旧写入失败。

---

## 2. 契约总览与标识符

### 2.1 逻辑字段（对齐计划 §2.2）

| 字段 | 定义 | 产生方/载体 |
|---|---|---|
| `namespace` | crawler 部署命名空间，默认 `"news"`（由配置 `NEWS_NAMESPACE` 固定；同一 insight 部署先只接受一个 namespace，多 namespace 需要把 `analyzed_articles` 主键迁移为复合键，列为后续工作） | crawler 事件/insight 表列，用于避免不同 crawler 库的 `article_id` 冲突 |
| `run_id` | crawler 一次运行的稳定 ID（`crawl_runs.run_id`，UUID hex 或 ULID TEXT） | crawler ledger、outbox 事件 |
| `article_id` | 沿用 `sha256(source + "\x1f" + url)[:32]`；不在本 WP 改变算法或语义 | crawler `articles.article_id`、insight `analyzed_articles.article_id` |
| `content_hash` | **跨服务分析输入指纹**（见 §2.2），带算法版本 `hash_version`；不是既有 `articles.content_hash` | crawler 新增 `articles.analysis_hash` → 事件/outbox → insight `analyzed_articles.content_hash` |
| `body_content_hash` | 既有 `articles.content_hash`（正文去重指纹，短正文含标题），保留原语义；事件/API 中显式改名暴露，避免两个 hash 混用 | `articles.content_hash`；API 增补字段 |
| `analysis_version` | 分析流水线契约版本：由 pipeline contract、词表指纹、prompt/schema/rubric/rule 版本、模型路由版本组成；不写死具体商业模型名为默认事实 | 配置/insight 生成，写入 `runs`/`analysis_stage_runs`/`analyzed_articles` |
| `stage_key` | `(namespace, article_id, content_hash, hash_version, stage, stage_version)` 的唯一键（落库为确定性 digest + 复合唯一约束，见 §6） | insight `analysis_stage_runs.stage_key` |
| `job_id` | 既有 `analysis_jobs.id` / crawler `crawl_jobs.id`；与内部 run 状态关联，不改变旧语义 | 既有 API；新增 `runs.trigger_ref`/`crawl_runs.trigger_ref` |
| `trace_id` | 跨服务追踪 ID，不含隐私/正文；可空 | 事件与阶段表透传，供 WP2 关联 |
| `event_id` | 单条 outbox 事件的幂等 ID（uuid hex），重复投递由 insight `ingest_events` 去重 | outbox/ingest |

### 2.2 输入 hash 规范（替代/扩展 noise：与现有 content_hash 分离）

`analysis_hash` 算法版本 `news-analysis-input-v1`（配置常量，版本号必须随定义变化而提升）：

```text
canonical = canonical_json({
  "v": 1,
  "namespace": <namespace>,
  "source": <source>,
  "title": <title or list_title or "">,     # 与 insight NewsArticle.title 的回退一致
  "body": <raw_content if raw_content != "" else content>,  # 与 insight NewsArticle.body 一致
  "published_at": <publish_time or "">,
  "published_at_utc": <publish_time_utc or "">
})
content_hash = "sha256:" + hex(sha256(canonical.encode("utf-8")))
hash_version = "news-analysis-input-v1"
```

- 包含项均来自当前流水线真实消费的输入：`title`、正文（`raw_content` 优先）、`source`（`valuation.score_article_value` 入参）、`published_at/_utc`（相对日期抽取与价值分入参）。依据：`pipeline.py:116-126`、`131-144`、`167-187`，`news_client.py:73-76`、`84-90`。
- 不包含：`author`、`images`、`url`、`body_html`、`deadline/project_status`、`status`、`updated_at`、`timezone` 等当前未进入分析提示词的字段；若未来某阶段消费它们，必须提升该阶段 `stage_version`（或 `hash_version`），不能静默扩大输入。
- 除哈希外，事件/状态表保存 `input_parts`（仅各组 hash，不存正文）：`title`、`body`、`published_at`（合并 `publish_time`/`_utc`）、`source`；用于确定“哪些阶段受影响”（§6）。
- insight 收到快照后必须用同一算法重算并核对 `content_hash`；不一致返回 `409 hash_mismatch`，不进入阶段队列（防跨版本/传输损坏）。旧 crawler 无本字段时由 API/事件适配层按当前行计算；无法计算（例如 `status != ok`）不发事件。
- `content_hash` 为空/不可用不得作为阶段键；项目申报列表行（`content_required=false`、正文为空）仍可用标题+来源+日期等生成合法 analysis_hash，按正常文章进入分类/抽取，不会因正文空被跳过（保留现有 pipeline 对空正文的“不入库、待重试”语义需与业务确认，见 §12）。

---

## 3. 表结构 / DDL 草案

> 时间戳约定：**新增字段一律 RFC3339 UTC 带毫秒/Z**（如 `2026-12-30T13:52:25.123Z`）；既有 `articles.updated_at/first_seen_at`、`analyzed_articles.analyzed_at` 的格式与语义不改，避免旧客户端/旧数据口径变化。旧字段仅用于展示/兼容，freshness 计算优先使用新 UTC 字段（§8）。

### 3.1 crawler（`E:\news\news_crawler.py`，`SCHEMA_VERSION` 12 → 13）

`articles` 增量列（全部可空或带默认，旧版本程序可忽略并继续读写）：

```sql
ALTER TABLE articles ADD COLUMN analysis_hash TEXT;
ALTER TABLE articles ADD COLUMN analysis_hash_version TEXT;
ALTER TABLE articles ADD COLUMN last_run_id TEXT;

CREATE INDEX IF NOT EXISTS idx_articles_updated_keyset
  ON articles(status, updated_at, article_id);          -- 无 outbox 历史行/旧写入者的游标回退
CREATE INDEX IF NOT EXISTS idx_articles_analysis_hash
  ON articles(analysis_hash);
```

运行账本/调度状态/outbox：

```sql
-- 一次 crawler 运行（scheduler 触发、补跑、API crawl 作业或手动 CLI）
CREATE TABLE IF NOT EXISTS crawl_runs (
    run_id            TEXT PRIMARY KEY,             -- UUID hex；事件与 freshness 引用
    namespace         TEXT NOT NULL DEFAULT 'news',
    schedule_key      TEXT,                         -- 计划 slot 的 UTC 时刻；非定时运行为 NULL
    trigger           TEXT NOT NULL,                -- schedule | catch_up | manual | api_job | test
    trigger_ref       TEXT,                         -- api crawl 作业 id 等，可空
    started_at        TEXT NOT NULL,                -- UTC RFC3339 ms
    finished_at       TEXT,
    status            TEXT NOT NULL,                -- running | succeeded | partial | failed | aborted | skipped
    exit_code         INTEGER,
    days              INTEGER,
    since             TEXT,
    cutoff_at         TEXT,                         -- 实际使用的抓取窗口起点
    force             INTEGER NOT NULL DEFAULT 0,
    workers           INTEGER,
    limit_per_source  INTEGER,
    planned_sources   INTEGER NOT NULL DEFAULT 0,
    source_ok         INTEGER NOT NULL DEFAULT 0,
    source_failed     INTEGER NOT NULL DEFAULT 0,
    source_skipped    INTEGER NOT NULL DEFAULT 0,
    counts_json       TEXT NOT NULL DEFAULT '{}',   -- 汇总计数：ok/old/skip/duplicate/no_content/unknown_date/error/list_empty
    error_category    TEXT,                         -- none | config | network | rate_limit | db_busy | interrupted | internal
    error_summary     TEXT,                         -- 脱敏短摘要（<=500，不含正文/URL 查询串/密钥）
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_crawl_runs_started ON crawl_runs(started_at);
CREATE INDEX IF NOT EXISTS idx_crawl_runs_status ON crawl_runs(status, started_at);

-- 每次运行内每个站点的结果（可重复运行/补跑，同一 run/source 一行）
CREATE TABLE IF NOT EXISTS crawl_run_sources (
    run_id            TEXT NOT NULL,
    source            TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT,
    status            TEXT NOT NULL,                -- running | ok | partial | failed | skipped_backoff | skipped_locked | timeout
    list_pages        INTEGER NOT NULL DEFAULT 0,
    stop_reason       TEXT,                         -- cutoff/known_pages/no_next/max_pages/empty/fetch_failed/done
    entries_seen      INTEGER NOT NULL DEFAULT 0,
    processed         INTEGER NOT NULL DEFAULT 0,
    counts_json       TEXT NOT NULL DEFAULT '{}',
    attempts          INTEGER NOT NULL DEFAULT 1,
    error_category    TEXT,
    error_summary     TEXT,
    duration_ms       INTEGER,
    PRIMARY KEY (run_id, source)
);
CREATE INDEX IF NOT EXISTS idx_crawl_run_sources_source
  ON crawl_run_sources(source, finished_at);

-- 跨 scheduler / API 进程共享的来源退避与限速状态
CREATE TABLE IF NOT EXISTS crawl_source_state (
    source                TEXT PRIMARY KEY,
    last_attempt_at       TEXT,
    last_success_at       TEXT,
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    next_earliest_at      TEXT,                     -- 退避/来源最小间隔的下一次允许开始时间
    last_error_category   TEXT,
    updated_at            TEXT NOT NULL
);

-- scheduler 单例行（job_name='crawl'），支撑 misfire 补跑与跨重启恢复
CREATE TABLE IF NOT EXISTS scheduler_state (
    job_name              TEXT PRIMARY KEY,
    last_scheduled_for    TEXT,                     -- 最近已消费的计划 slot（UTC）
    last_started_at       TEXT,
    last_finished_at      TEXT,
    last_run_id           TEXT,
    next_retry_at         TEXT,
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    updated_at            TEXT NOT NULL
);

-- 增量事件 + outbox + 可重放游标（同一序列即游标）
CREATE TABLE IF NOT EXISTS article_outbox (
    seq               INTEGER PRIMARY KEY AUTOINCREMENT, -- 单调递增、不复用；作为 changes 游标
    event_id          TEXT NOT NULL UNIQUE,              -- uuid hex
    namespace         TEXT NOT NULL DEFAULT 'news',
    run_id            TEXT,                              -- crawl_runs.run_id；API extract 可空
    origin            TEXT NOT NULL DEFAULT 'crawl',     -- crawl | api_extract | backfill
    article_id        TEXT NOT NULL,
    source            TEXT NOT NULL,
    content_hash      TEXT NOT NULL,                     -- analysis_hash（带 sha256: 前缀）
    hash_version      TEXT NOT NULL,
    body_content_hash TEXT,                              -- 既有 articles.content_hash 快照（旧语义）
    input_parts_json  TEXT NOT NULL DEFAULT '{}',         -- title/body/published_at/source 各组 hash，不存正文
    article_updated_at TEXT NOT NULL,                    -- 快照时的 articles.updated_at
    change_kind       TEXT NOT NULL,                     -- created | changed | metadata
    payload_version   INTEGER NOT NULL DEFAULT 1,
    status            TEXT NOT NULL DEFAULT 'pending',   -- pending | inflight | delivered | dead | superseded
    attempts          INTEGER NOT NULL DEFAULT 0,
    next_attempt_at   TEXT,
    lease_owner       TEXT,
    lease_until       TEXT,
    last_error_code   TEXT,
    last_error_summary TEXT,                             -- 脱敏短摘要
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    delivered_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_article_outbox_pending
  ON article_outbox(status, next_attempt_at, seq);
CREATE INDEX IF NOT EXISTS idx_article_outbox_article
  ON article_outbox(namespace, article_id, seq);
-- 同一文章同一内容版本同时只保留一个未完成事件，避免并发/重复保存放大事件
CREATE UNIQUE INDEX IF NOT EXISTS idx_article_outbox_active
  ON article_outbox(namespace, article_id, content_hash, hash_version)
  WHERE status IN ('pending', 'inflight');
```

写入规则（设计，不在本 WP 改码）：

1. `save_article` 增加可选参数 `run_id: str | None = None`、`emit_outbox: bool = True`、`namespace: str = "news"`（默认保持旧调用可用）；所有调用方（`run_source/process_entry/_process_project_entry/_refresh_project_listing`、`news_api.tasks.execute_extract`）在知道 run 时传入 `run_id`。API extract 没有 crawl_run 时 `run_id` 可空、`origin='api_extract'`，仍发事件。
2. `save_article` 在 **同一事务** 内：先读旧行 `status/analysis_hash/content_hash` → 执行既有的 upsert（保留偏更新/图片三态/去重/触发器语义）→ 若新行 `status='ok'` 且 `content_hash`（新算法输入）可生成，则写入/更新 `articles.analysis_hash/version/last_run_id` 并写 `article_outbox` 行 → 再 `commit`。若调用方 `commit=False`（外层事务/批量），outbox 行也留在同一事务，由外层提交；**禁止先 commit 再补写 outbox**。
3. 事件触发条件：首次 `ok`、或 `analysis_hash` 发生变化、或（同 hash 但上一 active/已投递事件之后需要同步元数据，如 `body_html`/展示字段变化——以 `change_kind='metadata'` 记录，不触发 LLM）。简单实现可用“新 analysis_hash 与当前行旧 analysis_hash 不同，或该 (article_id, hash, hash_version) 从未生成过 delivered 事件”；同一 hash 的重复抓取不再重复发事件。`status` 变为 `old/no_content/error/duplicate` 不发分析事件；若已投递过的文章后续变成非 ok，由 reconciliation 报告（现行系统也没有“撤回已分析”语义，见 §12）。
4. outbox 只存指针与 hash/parts，**绝不存正文、标题、raw_content、body_html、prompt 或密钥**。drain 时按 `article_id` 从 `articles` 读取当前快照；若当前行已非 ok 或不存在，事件标 `delivered`/`superseded` 并记 error_code（不重试）；若当前 `analysis_hash` 已比事件新，则把事件更新为当前 hash/parts（同一行，保持 seq 不变）后发送最新快照，旧版本自然被 supersede。
5. 原有 `POST /v1/jobs` crawl/extract 作业也接入：`execute_crawl` 生成 `run_id` 并写 `crawl_runs`（`trigger='api_job'`, `trigger_ref=job_id`，见 §9 对 API 与 scheduler 并发锁的建议）。
6. 已投递 outbox 行的清理：保留期可配置（建议默认 7–30 天，须业务批准），清理前必须确保游标/重放窗口覆盖；`dead` 行保留更久供排查。清理是维护动作，失败不影响抓取。

### 3.2 insight（`E:\news-insight\app\db.py`，采用当前 additive 迁移方式，不改 `PRAGMA user_version` 的检索归一含义）

新增列（同时写 `SCHEMA_SQL` 与 `_ADDED_COLUMNS`，见 `db.py:353-376`、`AGENTS.md:432`）：

```sql
ALTER TABLE analyzed_articles ADD COLUMN content_hash TEXT;         -- 当前投影对应的输入 hash（sha256:...）
ALTER TABLE analyzed_articles ADD COLUMN hash_version TEXT;
ALTER TABLE analyzed_articles ADD COLUMN analysis_version TEXT;
ALTER TABLE analyzed_articles ADD COLUMN input_parts_json TEXT;     -- 当前投影的输入分组 hash（无正文）
ALTER TABLE analyzed_articles ADD COLUMN source_updated_at TEXT;    -- 上游文章 updated_at 快照
ALTER TABLE analyzed_articles ADD COLUMN source_run_id TEXT;        -- 上游 run_id（可空）
ALTER TABLE analyzed_articles ADD COLUMN ingested_at TEXT;          -- 该版本进入 insight 的时间
ALTER TABLE analyzed_articles ADD COLUMN analysis_state TEXT NOT NULL DEFAULT 'legacy';
-- analysis_state: legacy（迁移前旧行）| pending | refreshing | complete | degraded
CREATE INDEX IF NOT EXISTS idx_analyzed_content_hash ON analyzed_articles(content_hash);
CREATE INDEX IF NOT EXISTS idx_analyzed_state ON analyzed_articles(analysis_state);
```

新表（WP3 幂等/事件/阶段）；`analysis_stage_runs` 字段按 WP4 推荐状态设计，WP4 可直接扩展 lease/队列字段而无需重命名：

```sql
-- 入站事件幂等记录（同一 event_id 或同一 (article,hash) 重放不重复扣费）
CREATE TABLE IF NOT EXISTS ingest_events (
    event_id         TEXT PRIMARY KEY,
    namespace        TEXT NOT NULL,
    article_id       TEXT NOT NULL,
    content_hash     TEXT NOT NULL,
    hash_version     TEXT NOT NULL,
    input_parts_json TEXT NOT NULL DEFAULT '{}',
    run_id           TEXT,
    origin           TEXT,
    payload_version  INTEGER NOT NULL,
    received_at      TEXT NOT NULL,
    status           TEXT NOT NULL,      -- accepted | duplicate | superseded | rejected
    analysis_run_id  INTEGER,            -- 关联 runs.id
    trace_id         TEXT,
    result_summary   TEXT                -- 小 JSON：状态/阶段键列表/计数，无正文
);
CREATE INDEX IF NOT EXISTS idx_ingest_events_article
  ON ingest_events(namespace, article_id, received_at);

-- 阶段运行/幂等状态（WP4 的 lease 字段也在此表；WP4 只加列/索引）
CREATE TABLE IF NOT EXISTS analysis_stage_runs (
    stage_key         TEXT PRIMARY KEY,  -- 确定性 digest，见 §6.1
    namespace         TEXT NOT NULL,
    article_id        TEXT NOT NULL,
    content_hash      TEXT NOT NULL,
    hash_version      TEXT NOT NULL,
    input_parts_json  TEXT NOT NULL DEFAULT '{}',
    stage             TEXT NOT NULL,     -- normalize/classify/relevance/tags/extract/value/embedding
    stage_version     TEXT NOT NULL,
    analysis_version  TEXT NOT NULL,
    stage_input_hash  TEXT NOT NULL,     -- 该阶段实际消费输入的 hash；未变则跨 content 复用结果
    status            TEXT NOT NULL,     -- queued|running|succeeded|failed|retryable|skipped
    attempt           INTEGER NOT NULL DEFAULT 0,
    next_attempt_at   TEXT,
    lease_owner       TEXT,
    lease_until       TEXT,
    heartbeat_at      TEXT,
    engine            TEXT,              -- llm/rules/deterministic/local/...
    model             TEXT,
    prompt_version    TEXT,
    result_ref        TEXT,              -- 指向 analysis_stage_results.stage_key；可空
    error_category    TEXT,              -- network|rate_limit|timeout|schema_invalid|budget|internal|...
    error_summary     TEXT,              -- 脱敏短摘要
    analysis_run_id   INTEGER,
    trace_id          TEXT,
    started_at        TEXT,
    finished_at       TEXT,
    updated_at        TEXT NOT NULL,
    UNIQUE(namespace, article_id, content_hash, hash_version, stage, stage_version)
);
CREATE INDEX IF NOT EXISTS idx_stage_runs_article
  ON analysis_stage_runs(namespace, article_id, status);
CREATE INDEX IF NOT EXISTS idx_stage_runs_reuse
  ON analysis_stage_runs(namespace, article_id, stage, stage_version, stage_input_hash, status);
CREATE INDEX IF NOT EXISTS idx_stage_runs_lease
  ON analysis_stage_runs(status, lease_until);

-- 阶段结果（按 stage_key 保存结构化结果；不含 prompt、原始正文、密钥、HTTP 头）
CREATE TABLE IF NOT EXISTS analysis_stage_results (
    stage_key     TEXT PRIMARY KEY,
    result_json   TEXT NOT NULL,         -- 归一化/分类/相关性/标签/抽取/价值分等结构化输出；embedding 复用 article_embeddings
    created_at    TEXT NOT NULL
);

-- 复用现有 runs 表作为分析批次/调度账本（id 仍是 run_id，兼容 /v1/runs 与 analysis_jobs.result.run_id）
ALTER TABLE runs ADD COLUMN run_key TEXT;              -- 可选稳定外部键
ALTER TABLE runs ADD COLUMN trigger TEXT;              -- analyze_api | job | ingest | reconcile | embed
ALTER TABLE runs ADD COLUMN namespace TEXT;
ALTER TABLE runs ADD COLUMN analysis_version TEXT;
ALTER TABLE runs ADD COLUMN cursor_from TEXT;          -- 入口游标/事件 seq（可空）
ALTER TABLE runs ADD COLUMN cursor_to TEXT;
ALTER TABLE runs ADD COLUMN heartbeat_at TEXT;
ALTER TABLE runs ADD COLUMN error_category TEXT;
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at);
```

说明：
- `analysis_stage_results` 只存派生输出（分类/标签/置信度/抽取 JSON/价值分维度等），不存原始正文或 prompt；正文仍在既有 `analyzed_articles.body/body_html`，其保留期由既有 prune 管理。阶段结果的保留期/版本数由业务决定（§12）。
- 不新增 `analysis_outbox` 于 insight：outbox 主副本在 crawler（SQLite outbox），入站幂等由 `ingest_events` + `analysis_stage_runs` 唯一约束承担；若 WP4 需要独立 stage 队列，直接用 `analysis_stage_runs` 的 queued/retryable 状态，不复制第二份事件。
- `analysis_jobs` 不改旧字段；可在结果 JSON 中继续带 `run_id`；WP4 可加阶段进度字段而不破坏旧 Web/Android。
- 旧版 insight 写入 `analyzed_articles` 时不会写新列（保持旧值/NULL）；新版本读取时把 NULL 视为 `legacy`。旧版本 `save_analysis` 仍可工作（新列 nullable）。

### 3.3 迁移与回滚

**迁移顺序与安全**：

1. 只读巡检与备份：先 `sqlite3` 只读检查 `PRAGMA user_version`/`journal_mode`/表与行数；对运行中库使用 `sqlite3.Connection.backup()` 生成副本（不得直接复制活动 WAL 文件），在副本上演练双向兼容。
2. crawler：`SCHEMA_VERSION 12→13`。在既有 `SCHEMA_SQL`/`_migrate_schema` 模式内加表/列/索引（索引放在 `_PERFORMANCE_INDEX_SQL` 或迁移事务内，避免 `executescript` 隐式提交）。新增列可空；`analysis_hash` 对历史行可先留 NULL：由首次新写、`save_article`、`reconcile --apply` 或显式 `backfill_analysis_hash` 命令按 §2.2 计算回填（分批键集 UPDATE，避免长写锁）；不要在一次迁移中全表重算大库正文 hash。早退条件加入新表/新列/新索引检查（保持 `_migrate_schema` 第 860-882 行的“缺一即迁移”语义）。
3. insight：新表加入 `SCHEMA_SQL`（`CREATE TABLE IF NOT EXISTS`）；新列同时加入 `SCHEMA_SQL` 与 `_ADDED_COLUMNS`；新索引放 `_POST_MIGRATION_SQL`（老库补列后才能建）。保持只读部署行为：`init_db` 对只读库在 schema 齐全时不写，缺表/缺列时报清晰错误（现有 `_missing_schema` 逻辑需把新表/新列纳入，见 `db.py:499-531`）。**不改变** `PRAGMA user_version=2` 的检索归一含义；若需要 schema 版本，另用表 `schema_migrations(id, applied_at)` 或仅靠幂等 DDL。
4. 发布顺序（建议）：先升级 crawler 代码/迁移（旧 insight 忽略新增 API 字段与 outbox 表；新 `article_outbox` 会积累但尚未被消费，或先开 feature flag 关闭 drain）→ 升级 insight（新增表/端点和 ingest）→ 开启 crawler outbox drain 与新的调度游标 → 观察后执行一次性历史回填/reconcile（显式批准，不自动对旧 475/6269 行重跑 LLM）。
5. 旧客户端兼容：所有旧 API 字段保持类型/语义/格式不变，只增不删；crawler `/v1/articles` 及详情新增字段为附加可空字段；insight 的 `/v1/articles` 列表仍按 `_LIST_COLUMNS` 返回旧字段，新增 freshness 字段以可选对象补充；旧 Web/Android 忽略未知字段（现有模型仅读取已有键，如 Web `analyzed_at`、Android `analyzedAt`）。统一错误信封不变。

**回滚**：

- 代码回滚优先：关闭 outbox drain/新 worker/新调度模式的 feature flag，恢复旧 scheduler 配置；旧代码可安全读写新库（新列可空、旧 INSERT 列清单不引用新列；旧代码不认识新表但不会损坏）。
- 数据回滚只在确认 schema/写入兼容与备份完整后进行，优先 forward fix；不回滚删表/删列，不在活动库直接覆盖文件。确需清理时用单独脚本在停机/备份副本验证后执行。
- 混合版本窗口风险：旧 crawler 写入不会产生 outbox/analysis_hash（reconciliation 覆盖）；旧 insight writer 改写 `analyzed_articles` 时不会更新 `content_hash/analysis_version/ingested_at`，导致版本元数据过期。缓解：insight 容器整体重启切换（多 worker 不长期混跑）、reconciliation 以 `content_hash/analysis_version` 不一致报告并重新入队；不在旧 writer 上强行加触发器（会误清新 writer 的同事务写入）。crawler 侧旧 writer 可能把 `analysis_hash` 留旧值：reconcile 用重算比对发现并修复；新 `save_article` 每次写入同步。

---

## 4. 增量游标、outbox/drain 与补偿

### 4.1 可重放增量游标

- **主游标**：`article_outbox.seq`（AUTOINCREMENT，单调不复用）。`GET /v1/articles/changes?cursor=<seq>&limit=<=500` 按 `seq > cursor ORDER BY seq ASC LIMIT` 返回该 seq 之后的 outbox 事件；返回 `meta.next_cursor = 最后一条 seq`（无记录时原游标不变）、`has_more`、`generated_at`、`server_time`、`namespace`、`payload_version`。`seq` 只在提交事务中可见，不会漏已提交；回滚产生空洞不影响“大于游标”语义。
- **重叠窗口**：消费者保存 `last_cursor` 并按需回退 `overlap_events`（例如重放最近 N 条或最近 120–300 秒的 `created_at`，大小由配置决定，不写死为事实），重复事件由 `event_id`/`stage_key` 幂等吸收；`/v1/articles/changes` 另支持 `overlap_seconds` 与 `created_at >= since` 过滤以便人工重放。
- **无 outbox 的旧数据/回退游标**：`GET /v1/articles/changes?updated_since=...` 走 `articles` 稳定 keyset：`WHERE status='ok' AND (updated_at > ? OR (updated_at = ? AND article_id > ?)) ORDER BY updated_at ASC, article_id ASC LIMIT ?`（需新增 §3.1 的 `idx_articles_updated_keyset`，旧库用 `idx_articles_status_updated` 只能部分覆盖）。时间窗口查询必须把下界回退 `overlap_seconds`（重叠窗口）吸收同秒更新/并发提交；记录 `last_key=(updated_at, article_id)`。**局限**：`articles.updated_at` 是本机墙钟秒精度，更新会把行移到窗口后方，纯时间游标在长分页/并发写入下可能漏或重；因此推荐主路径只用 `seq` 游标，时间游标用于首次历史对账/无 outbox 兜底，并在元数据中显式返回 `cursor_kind='updated_at'` 与警告。
- **客户端/服务实现**：crawler API 层只读查询 `article_outbox`；insight 的 legacy 拉取（`news_client.list_articles`）保留以兼容现有 `analyze_batch`，新增 ingest/pull 逻辑优先走 changes/outbox。分页不得再以 `published_desc` 的 OFFSET 作为增量依据（新文章插入会让页偏移漂移；现有 `pipeline.py:327-334` 仅按 id 去重，无法发现已分析文章内容更新）。

### 4.2 outbox drain 流程（crawler 侧，无外部 broker）

1. **触发**：scheduler 每次抓取完成后立即 drain；`run_forever` 循环在等待下一次抓取期间按 `OUTBOX_DRAIN_INTERVAL_SECONDS`（可配置，建议先按分钟级评估，最终值业务批准）定时 drain；`--once` 执行一次抓取+一次 drain；提供独立命令 `drain-outbox`（例如从 `scheduler.py --drain-once` 或独立脚本入口，便于 cron/运维）。drain 前用单独文件锁/DB lease（如 `.outbox.drain.lock` 或 outbox claim lease）保证同一时刻一个 drainer；lock 不阻塞抓取（抓取只写 outbox，drain 只读 outbox + 更新状态，SQLite 短事务）。
2. **claim（短事务，不跨网络）**：
   `BEGIN IMMEDIATE` → 选出 `status='pending' AND (next_attempt_at IS NULL OR next_attempt_at <= now)` 或 `status='inflight' AND lease_until < now` 的前 N 条（`ORDER BY seq LIMIT N`）→ 条件 UPDATE 为 `inflight`，写 `lease_owner=host:pid:session`、`lease_until=now+lease_seconds`、`attempts=attempts+1` → commit。SQLite 3.40+ 可用 `UPDATE ... RETURNING`，否则 SELECT+UPDATE 同在 IMMEDIATE 事务内。`N` 批量上限可配置（如 20–50），避免长时间占锁。
3. **构造批次**：对每条 claim 的 `article_id` 读 `articles` 当前行（独立只读查询/连接），按 §3.1 规则核对当前 hash/status，生成 ingress payload 批（见 §10.2）；不含日志正文。
4. **发送**：`POST {INSIGHT_URL}/v1/ingest/articles`，带服务级 API key（`INSIGHT_API_KEY`）；超时与重试配置化。不持有 SQLite 写事务等待网络。
5. **确认/重试**：
   - 逐条响应映射：`accepted`/`duplicate` → `delivered`（记录 `delivered_at`，清 lease/错误）；`rejected` 中 4xx 永久错误（schema/hash 不支持）→ `dead`；`409 hash_mismatch`/5xx/网络超时 → 可重试；
   - 可重试：`status='pending'`、`next_attempt_at=now + min(cap, base * 2^(attempts-1)) ± jitter`（jitter 用随机比例，避免惊群）；支持 `Retry-After`（上限截断）；达到 `max_attempts` 后 `dead`，记 `last_error_code` 并告警；
   - 部分成功：仅更新已确认条目，未成功条目保持/回退 `pending`，不重复发送已确认项（重复发送也由 insight 幂等承担）。
6. **reaper**：drain 开始/结束时回收过期 `inflight`（lease 超时）为 `pending` 并增加重试计数；进程崩溃后最多等一个 lease 周期。insight 不可用期间 outbox 积压只增长行数，不阻塞抓取（阈值为可见性告警，非硬阻断；达到上限是否暂停由业务决定）。

### 4.3 补偿/恢复流程

```text
正常：save_article(文章 upsert + analysis_hash + outbox) 同一事务提交
      → scheduler/CLI drain(oldest pending) → insight POST /v1/ingest/articles
      → ingest_events 幂等落库 + 差异计算 → 复用未变阶段 / enqueue 受影响阶段
      → WP4 worker 领取阶段（lease）→ 阶段结果按 stage_key 落库 → 全阶段完成后原子切换投影
      → /v1/articles 可查（freshness 记录）

故障 A：文章提交成功、drain 未执行/失败
      → outbox 仍 pending/inflight；下一轮 drain/重启/定时任务重试；reconciliation 报告 backlog
故障 B：outbox 丢失/过期/旧写入者未产生事件
      → reconciliation 以 crawler 快照（API 或只读 DB）对比 insight.content_hash 发现缺失/不一致
      → dry-run 输出计划；--apply 只在 insight 侧幂等入队缺失阶段（不删数据）
故障 C：insight 收到事件但阶段执行中崩溃/超时
      → WP4 lease 过期 reaper 置 retryable/queued；同 stage_key 不新建第二份结果，成功阶段复用
故障 D：同一事件重复投递/用户重复触发 analyze
      → ingest_events(event_id) + stage_key 唯一约束吸收；相同 hash 且已完成 → duplicate/no-op
故障 E：文章内容在 insight 处理期间又更新
      → outbox 新事件生成新 hash；旧 generation 不覆盖已完成的更新版本（按 ingested_at/seq 排序，
        insight 只允许更高 content_hash 事件推进当前目标；旧事件标 superseded，不重复扣费）
```

- **直接读取 DB 的边界**：scheduler 容器已挂载 `./data`，可直接读 crawler DB 构造快照；也可选择调用 crawler API `GET /v1/articles/{id}`（需配置 NEWs API key 与可访问地址）。设计默认 scheduler 侧直读 DB（避免额外网络与鉴权），但所有共享 DB 访问遵守 SQLite `busy_timeout` 与短事务；生产多容器路径以部署 review 为准。若采用 API 方式，drain 只依赖 `/v1/articles/{id}` 的稳定字段。
- **不以固定 30 分钟 schedule 宣称达标**：drain 是解耦后的可靠性层，不等于 freshness 目标；调度与限速见 §9。

---

## 5. 幂等 ingest 语义

### 5.1 入站请求（建议）

`POST /v1/ingest/articles`（或 `/v1/ingest/events`；需服务级 API key，沿用现有 auth middleware）：

```json
{
  "schema_version": 1,
  "events": [
    {
      "event_id": "…",
      "payload_version": 1,
      "namespace": "news",
      "run_id": "crawl-run-uuid",
      "origin": "crawl",
      "article_id": "32hex",
      "content_hash": "sha256:…",
      "hash_version": "news-analysis-input-v1",
      "body_content_hash": "…",
      "input_parts": {"title": "…", "body": "…", "published_at": "…", "source": "…"},
      "trace_id": null,
      "article": {
        "id": "32hex", "source": "…", "url": "https://…",
        "title": "…", "list_title": "…",
        "published_at": "…", "published_at_utc": "…", "timezone": "…",
        "content": "…", "raw_content": "…", "body_html": "…",
        "content_length": 1234, "updated_at": "…"
      }
    }
  ]
}
```

- 批量上限（如 100/批，422 拒绝超限）、请求体大小限制；响应统一 `{code,msg,data}`（既有 `wire.py` 规则），`data` 含逐条 `{event_id, article_id, status, reason, analysis_run_id}`（`accepted|duplicate|superseded|rejected`），不返回正文/内部堆栈。
- 幂等处理（单条逻辑，短写事务）：`INSERT OR IGNORE ingest_events`；若 event_id 已存在 → 返回既有状态（不重算/不扣费）；重算规范化 `content_hash` 与请求不一致 → `409 hash_mismatch`/逐条 rejected；若该 `(namespace, article_id)` 已有更高的 `ingested_at`/`seq` 且 hash 不同 → 该事件标 `superseded`（或仅当调用方为补历史时按 `force=false` 策略拒绝覆盖新内容；reconcile 显式参数可强制以 snapshot 为准）。相同 `(article_id, content_hash, hash_version)` 且当前投影已完成 → `duplicate`，只允许刷新非旧字段的元数据（如 source_updated_at/ingested_at 不重写 analyzed_at？定为仅更新 freshness 元数据，不触发阶段）。
- 触发阶段：对目标 generation 计算 `input_parts` 与每组差异，按 §6 复用已有 `analysis_stage_runs` 结果，为缺失/受影响阶段创建 `queued` 行（同一唯一键 `INSERT ... ON CONFLICT DO NOTHING` 竞争安全）；不在此 HTTP 请求内跑 LLM。返回 `analysis_run_id`（关联 `runs`）；是否创建 `analysis_jobs` 兼容记录由实现决定（不要为每篇文章生成可见 job 污染旧 jobs 列表；批量运行用 `runs` + 阶段表，必要时新建对内 run 记录）。

### 5.2 阶段幂等与状态机

- 唯一约束保证同一 `stage_key` 只有一行；所有更新用条件 UPDATE（`WHERE status='queued'/'retryable' AND lease...`），多 worker 竞争只有一个成功，防止重复 LLM 调用。
- 状态：`queued → running → succeeded`；可重试失败 `retryable → queued/running`（保留 attempt 与同一 stage_key）；永久失败 `failed`；规则短路/不需要执行 `skipped`（记录 engine=rules/none/deterministic，区别于未执行）。`budget` 拒绝 → `retryable` 不增加 provider 重试计数的语义由 WP4/WP2 对齐。
- 每阶段结果写入 `analysis_stage_results`（与状态变更同事务），再释放 lease；`succeeded` 行永不重复执行，除非提升 `stage_version`/`analysis_version`。失败重试用 WP4 指数退避+jitter+最大次数；输入不合法/schema invalid 不无限重试。
- 投影切换：当当前 generation 的必需阶段集合（`normalize`、`classify`、`relevance`、`tags`、`extract`、`value`；`skipped` 视为满足）全部成功/跳过时，在**一个短事务**中按既有 `_replace_analysis` 语义写 `analyzed_articles/article_tags/extractions/article_value_scores`（UPSERT 当前值），同时写入 `content_hash/hash_version/analysis_version/input_parts_json/source_updated_at/source_run_id/ingested_at/analyzed_at/analysis_state`；失败回滚保持上一版可读。`embedding` 为**非阻塞辅助阶段**：只更新 `article_embeddings`（按 text_hash/model 判定，已有则跳过），不阻塞投影完成；语义检索可暂时回退关键词，状态以 `degraded` 或独立 freshness 标记体现。项目类通知仅在投影首次成为 project_application 且无通知时创建（沿用 `notifications.article_id UNIQUE`，重分析不重复提醒）；旧清单在分类变化时失效（派生视图，按需重建）。
- 失败/降级：LLM 失败按现有规则降级（分类规则、相关性规则、标签规则/空、抽取规则/none、价值 deterministic）时，记录真实 `engine` 与 `status='succeeded'` 或 `degraded` 由业务定义——**不得把规则降级伪装成 LLM 成功**；建议 `analysis_state='degraded'` 且 stages 记录 engine，并在 freshness 中可见。硬失败（无规则兜底、schema invalid）保持旧投影，状态 `refreshing/failed`，由 reconcile 报告。
- `runs` 记录：每次批次/消费轮写 `trigger/analysis_version/cursor_from/cursor_to/started/finished/scanned/analyzed/skipped/errors/detail`（detail 仍脱敏截断）；不存正文/提示词。

---

## 6. stage_key、版本与受影响阶段矩阵

### 6.1 键构造

```text
stage_key = sha256(
  "v1\x1f" + namespace + "\x1f" + article_id + "\x1f" + content_hash + "\x1f" +
  hash_version + "\x1f" + stage + "\x1f" + stage_version
).hexdigest()
```

表上保留全部组成列并加 `UNIQUE(namespace, article_id, content_hash, hash_version, stage, stage_version)`，便于查询与审计；`content_hash` 已带算法版本前缀。

- `analysis_version`：描述一次完整分析的版本集合，建议规范化字符串/JSON（如 `"pipeline-contract-v1;vocab=<sha>;prompts=<ver>;rubric=<ver>;route=<ver>"`），由配置/文件指纹计算，具体构成由 WP0/业务确认；不写死模型厂商/型号。
- `stage_version`：按阶段各自的确定性输入版本构造（`stage_schema_version` + 该阶段 `prompt_version` + 相关词表/规则/rubric 版本 + 影响选择的路由版本）；实际调用的 `engine/model/prompt_version` 另外记录在 `analysis_stage_runs` 作为溯源。更换模型但不改变输出契约时，由业务决定是否提升 `stage_version` 触发重跑；不自动假设模型变化即版本变化（§12）。
- `stage_input_hash`：只对**该阶段实际消费的输入** + 该阶段版本取 hash；用于跨 content_hash 复用（同一 title/body/date/source 下未受影响的阶段直接复制结果引用/插入 `succeeded` 复用行，不调 LLM）。复用查找需要索引 `(namespace, article_id, stage, stage_version, stage_input_hash, status='succeeded')`，结果从 `analysis_stage_results` 取；无结果引用才重新执行。

### 6.2 阶段与依赖（映射现有代码）

阶段名（WP2 事件同名）：`normalize`（确定性，不做 LLM）、`classify`（大类+行业组合）、`relevance`（语义相关性）、`tags`（类内打标；other 规则）、`extract`（按命中 schema 抽取）、`value`（价值分 v2/deterministic）、`embedding`（非阻塞辅助）。

依赖（依据 `pipeline.py:81-187`）：
- `relevance` 消费 title/body + `classify` 的 category/confidence；`tags` 消费 classify 的 category + title/body；`extract` 消费 category + tags hits + title/body + published_at；`value` 消费 category/confidence + extractions + title/body + source + published_at；`embedding` 消费 title/body。
- 因此若 `classify` 因输入变化重跑，则依赖它的 `relevance/tags/extract/value` 通常都需要重算；但如果只是 prompt 变化导致类别不变，缓存层面仍按各阶段 `stage_version` 管：分类 prompt 变更只提升 classify 的 stage_version（及需要时下游）；是否下游失效由业务/实现按 `analysis_version` 一致提升，不靠隐式假设。

### 6.3 受影响阶段矩阵

输入分组变更（比较 crawler 事件 `input_parts` 或 insight 快照）→ 需要重跑；其余阶段复用旧结果：

| 变更组 | normalize | classify | relevance | tags | extract | value | embedding |
|---|---|---|---|---|---|---|---|
| `title` | 重算快照 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `body`（raw_content/content 优先选择） | 重算快照 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `published_at`/`published_at_utc` | 重算快照 | — | — | — | ✅（相对日期） | ✅（评分入参） | — |
| `source` | 重算快照 | — | — | — | — | ✅（评分入参） | — |
| `author/images/url/deadline/project_status/body_html` 等非分析输入 | —（仅元数据/展示同步） | — | — | — | — | — | — |
| 词表 `categories.json` 变化 | — | ✅ | ✅（category 先验/阈值） | ✅（白名单） | ✅（schema 路由） | ✅（category） | — |
| 词表 `tags.json` 变化 | — | — | — | ✅ | ✅（hits→抽取路由） | ✅（间接） | — |
| 抽取 schema/校验版本变化 | — | — | — | — | ✅ | ✅（extractions 入参） | — |
| 相关性评分规则/prompt 版本变化 | — | — | ✅ | — | — | — | — |
| 价值分 rubric/版本变化 | — | — | — | — | — | ✅ | — |
| embedding 模型/维度/文本截断变化 | — | — | — | — | — | — | ✅（非阻塞） |
| 仅 `updated_at`/状态变化且 hash 未变 | — | — | — | — | — | — | —（只刷新 freshness 元数据，不扣费） |

说明：`—` 表示可复用；任何阶段 `stage_version` 提升视为该列 ✅（并可能按依赖传递）；`normalize` 是输入规范化的确定性步骤，其输出随快照变化但无 LLM 成本。若未来阶段新增/改变输入，必须同步更新本矩阵与 `hash_version/stage_version`，并在代码评审中核对 `pipeline.py` 调用签名。

---

## 7. reconciliation 命令规格（默认 dry-run）

**归属与调用**：建议放在 insight 仓库（它拥有阶段/队列状态，且可在不写 crawler DB 的前提下修复自身入队），命令示例（名称待实现确定，建议 `python -m app.reconcile`）：

```bash
# 默认 dry-run：只读 crawler（HTTP API 或只读 DB）与 insight DB，打印计划，不写任何库
python -m app.reconcile --window-minutes 1440 --format table
# 只用只读本地库做离线审计（不访问网络）
python -m app.reconcile --crawler-db /path/news.db --insight-db /path/insight.db --dry-run
# 显式应用（只写 insight 侧的幂等队列/事件表；不修改 crawler、不删数据）
python -m app.reconcile --window-minutes 1440 --apply --max-enqueue 100
```

参数（全部可审计输出）：`--namespace`（默认 `news`）、`--from/--to` 或 `--window-minutes`（按 crawler `articles.updated_at`/outbox `seq` 或运行时间窗过滤，明确闭开区间并打印）、`--source` 过滤、`--include-legacy`（是否把旧无版本行算入候选，默认报告不自动重跑）、`--stale-minutes`（queued/running/stale 阈值，业务批准）、`--max-enqueue`、`--apply`、`--json`、`--fail-on-findings`（可选退出码）。默认 **dry-run**；`--apply` 必须显式传入，且只做“幂等入队/记录事件”，不删除、不直接调用 LLM。

输出（表 + JSON 两种，均不含正文/URL 查询串/密钥）：

| 检查类 | 判定 | dry-run 输出 | `--apply` 动作 |
|---|---|---|---|
| `missing_in_insight` | 窗口内 crawler `status='ok'` 且 `analysis_hash` 非空，insight 无 `analyzed_articles` 行（或 ingested 事件未完成） | count、按 source 分组、样本 `article_id/source`、原因（无事件/hash 旧） | 构造 event + 幂等入队阶段（`ingest_events` + `analysis_stage_runs`），受 max/预算限制 |
| `hash_mismatch` | insight 投影的 `content_hash` ≠ crawler 当前 `analysis_hash`（或 `analysis_version` 旧） | count、样本 article_id、两侧 hash 前缀（不输出正文） | 按 crawler 当前快照入队受影响阶段（复用未变阶段） |
| `stage_incomplete` | 投影 hash 一致但必需阶段未全 succeeded/skipped（含 failed/retryable 超阈值） | 阶段/状态分组、最老等待 | 重排缺失阶段（保持 stage_key/attempt） |
| `queued_stale` | insight `analysis_jobs` 或 `analysis_stage_runs` 中 queued/running 超过阈值、lease 过期、无 heartbeat；crawler `crawl_jobs` 长期 queued/running | job id、状态、年龄、lease 状态 | 仅在 WP4 reaper 允许时释放/重排；report-only 默认 |
| `outbox_backlog/dead` | crawler outbox pending/inflight 超过阈值或 lease 过期、dead 行、最老 pending 年龄 | count/est 年龄/错误分类 | 报告并建议 drain；不直接跨库写 crawler |
| `orphan_insight` / `unmapped` | insight 有行但 crawler 窗口/全库无对应 ok 行、或 namespace/hash_version 不识别 | count、样本（仅 id/source） | 不删除、不改写；报告供人工决定（保留策略§12） |
| `legacy_unversioned` | `content_hash IS NULL` 或 `analysis_version IS NULL` 的旧行 | count（默认不计入自动修复） | 仅在 `--include-legacy` 时按当前 crawler 快照入队；否则只报告 |
| 汇总 | `planned_repairs / skipped / errors`、时间窗、参数、起止时间、退出码 | 人类可读摘要 + JSON | 幂等、可重复执行；二次运行应为 0 新入队 |

约束：只读连接用于 `--dry-run`；`--apply` 仍只对 insight DB 做短事务写入，遇到 crawler API 失败/快照不可取只跳过该条并计数；不输出文章正文/标题全文；样本上限（如每类 20）与总量计数同时输出。定期自动运行属于运维决策，若启用需独立锁 + 与 WP2 预算保护协同，避免补偿风暴。

---

## 8. freshness 定义、数据来源与报表

### 8.1 定义（起点/终点与分段）

统一定义（时间为 UTC；显示/报表注明时区；旧字段按既有含义换算）：

- **T0 起点（二选一，标记 `start_kind`）**：
  - `published`：上游发布时间 `published_at_utc`（缺失/不可信/未来异常时降级为 `discovered`）；这是“源发布时间到可用”的口径。
  - `discovered`：系统首次看到该条目的时间：crawler `article_outbox.created_at`（提交时刻），旧行/无 outbox 用 `articles.first_seen_at` 换算（若无法可靠换算则标记 `missing_start`）；这是“发现到可用”的口径。项目申报行无 `publish_time` 时使用此口径。
- **终点**：
  - `T_commit`：crawler 事务提交（outbox `created_at`；旧行 `first_seen_at`/`updated_at`）；
  - `T_ingest`：insight 接收并记录事件（`ingest_events.received_at` / `analyzed_articles.ingested_at`）；
  - `T_stage_done[stage]`：阶段 `finished_at`（succeeded/skipped）；
  - `T_analyzed`：投影提交完成（既有 `analyzed_articles.analyzed_at`；新写入为 UTC；亦可取 `runs.finished_at`）；
  - `T_available`：API 可查时间 = `T_analyzed`（同一提交即可见；外部探测可另测 API 暴露延迟，不混入 DB 分析口径）；仅在 `analysis_state IN ('complete','degraded')` 时算“可用”，degraded 单独标注。
- **分段指标**（按 source、stage、engine、model/prompt version、client/API 路由分组；报表同时给 count/mean/P50/P95/P99/错误率、统计时间窗与样本数，符合计划 §3）：
  - `published_to_commit = T_commit - T0`（若 T0=published；否则为 missing/不计算并报缺失率）
  - `commit_to_ingest = T_ingest - T_commit`
  - `ingest_to_queue_wait[stage] = stage.started_at - stage_enqueued_at`（WP4 需记录 queued_at/created_at）
  - `stage_exec[stage] = stage.finished_at - stage.started_at`
  - `ingest_to_analyzed = T_analyzed - T_ingest`
  - `end_to_end_published = T_available - T0`（或 `discovered_to_available`）
  - `retry/backoff 等待`：由 attempts/next_attempt_at/lease 记录，单列统计，不计入“纯执行”耗时。
- **口径规则**：
  - 平均目标 ≤30 分钟（计划 §3，标为待原页复核/业务批准）；必须同时报告 **全量/按来源/按优先级**、平均值与 P95，不得只用平均值或固定 schedule 名义值宣称达标。
  - 来源不可用：记录 `source_failure`（来源侧/网络/反爬）并在报表单列；可用 SLA 是否排除及排除上限由业务定义（不能静默剔除）。
  - 夜间/维护窗口：定义可配置的 `QUIET_WINDOW`（按源以来源时区/全局配置），报表同时输出 raw 与“排除已声明维护窗口后的 adjusted”两个口径，并列出被排除样本/时间；不得默认把夜间排除当事实。
  - 发布时钟偏斜（未来时间、明显异常早于抓取）单列 `suspect_published`，不作为达标样本；`published_at_utc` 缺失率单列。
  - 负值/时钟漂移：新旧时间统一 UTC，转换失败样本进 `invalid_timestamp`，不得静默丢弃。

### 8.2 数据来源映射

| 指标环节 | 字段/来源 | 说明 |
|---|---|---|
| 源发布时间 | `articles.publish_time_utc`（crawler），事件 `article.published_at_utc` | 现有字段，保持语义；无值时用发现时间并标注 |
| 首次发现/提交 | `article_outbox.created_at`；历史行回退 `articles.first_seen_at`（本地墙钟需按记录时区换算，存疑时标 missing） | outbox 是权威新数据源；旧字段只兼容 |
| 爬取运行/分段完成 | `crawl_runs.started_at/finished_at`、`crawl_run_sources.started_at/finished_at`、`articles.last_run_id` | 用于来源级成功率/耗时，不含正文 |
| 发布/投递排队 | `article_outbox.created_at/delivered_at/attempts/next_attempt_at/last_error_code` | 计算投递延迟/积压/重试 |
| 接收/入队 | `ingest_events.received_at`、`runs.started_at`、`analysis_stage_runs.created/queued（WP4 可加）` | 入站延迟 |
| 阶段耗时 | `analysis_stage_runs.started_at/finished_at/attempt/status/engine/model` | 与 WP2 事件按 trace_id/stage_key 对齐；WP2 可提供更细 token/耗时审计 |
| 投影可用 | `analyzed_articles.analyzed_at/ingested_at/analysis_state`、`runs.finished_at` | API 列表/详情可查；detail 触发历史记录不影响 analysis 口径 |
| 队列/积压 | `analysis_jobs` 旧状态、`analysis_stage_runs` queued/retryable、`article_outbox` pending；`runs` | 报表输出队列长度/最老等待 |

### 8.3 报表命令与 API 元数据

- CLI 建议：`python -m app.freshness_report --since ... --until ... --group-by source,stage,engine --format table|json`（insight 侧；读取 insight DB 与可选 crawler 只读 API/DB；输出上述分位数、样本数、缺失/异常计数；不输出正文/标题/URL 查询串/密钥）。crawler 侧可提供运行成功率/来源限速/outbox 积压摘要（复用 `crawl_runs`）。
- 输出示例字段：`window`、`group`、`metric`、`count`、`mean_s`、`p50_s`、`p95_s`、`p99_s`、`error_rate`、`missing_start_count`、`degraded_count`、`note`。
- 客户端 freshness 见 §10.3（Web/Android 只读元数据，不暴露内部日志/地址/密钥）。

---

## 9. scheduler：misfire、重叠锁、退避与来源限速

### 9.1 misfire 补跑

- 在共享 crawler DB 新增 `scheduler_state(job_name='crawl')`：记录最近消费的 `last_scheduled_for`（UTC）、最近 run 与连续失败数。每次调度循环/启动时：
  1. 计算“当前应触发的最近 plan slot”（由 `SCHEDULE_TIMES/SCHEDULE_TIMEZONE` 生成；支持扩展为间隔模式时必须保持旧 `SCHEDULE_TIMES` 行为兼容）；
  2. 若存在晚于 `last_scheduled_for` 且已到期的 slot：选择一个待执行 slot（**合并策略**：多个 missed slot 只补跑一次，使用最新/最早 slot 由业务定，建议记录 `catch_up=` 被跳过 slot 列表/计数且不隐式丢弃诊断）；
  3. 写 `crawl_runs`（`trigger='catch_up'`、`schedule_key=<slot>`）后执行；完成后推进 `last_scheduled_for` 并清失败计数；失败按退避写 `next_retry_at`，不立刻连续重试；
  4. 运行跨过下一个 slot 时：由于单实例锁/运行中标记，下一轮检测到 missed 后按补跑策略处理；不并发叠加。
- 首次启动且无状态：建立基线（不把“创世以来所有 slot”全补），可配置启动宽限（如仅当停机超过一个 slot 才补）；停机/重启后从 DB 状态恢复；`--once` 明确为手动运行，不改变 `last_scheduled_for`（或按参数决定，默认不推进调度基线，避免掩盖 missed）。时钟回拨/时区/DST：按 UTC instant 存 `schedule_key`，本地时区仅用于生成 slot；DST 重复本地时刻去重并记录。
- 补跑触发分析：新架构由 outbox drain/ingest 驱动，成功抓取后先 drain；旧的 `POST /v1/jobs` 触发保留为兼容/兜底（可配置关闭或改为触发 reconcile 扫描），失败重试纳入退避而非只记 warning。

### 9.2 重叠锁

- 保留 `FileLock` 作为 scheduler 单实例锁，但改进语义：
  - **拿不到锁不静默失败**：写一条 `crawl_runs`（`status='skipped'`、`error_category='locked'`、`started_at/finished_at`）或 `scheduler_state` 计数 + 指标，并设置一个短的延迟重试（受退避约束），而不是只返回 1；避免每 30 分钟 repeated skip 刷日志。
  - **锁范围覆盖所有 crawler 入口**：API `execute_crawl` 与 scheduler 共享同一把日/周/全局 crawl 锁（或 DB lease），否则两者可同时抓同一来源、放大请求与写冲突；API 作业拿不到锁应返回明确的 `skipped/busy` 结果或可重试状态（不破坏既有 job 状态字段语义，结果 JSON 增加 reason）。
  - 锁元数据：锁文件写 JSON（pid/host/started_at/run_id，不含敏感），用于诊断；flock/msvcrt 仍由 OS 保证进程死亡释放；真正互斥不依赖文件内容。锁文件路径可配置；per-source 锁/lease 处理来源并发。
- 进程退出/崩溃：`crawl_runs` 中 `running` 超过阈值由下次启动/reconcile 标记 `aborted/interrupted`（记录 error_category），不重复使用其 run_id；`article_outbox` 未 drain 行仍保留。

### 9.3 退避与错误分类

- 来源级错误分类（写入 `crawl_run_sources.error_category`/`crawl_source_state`）：`config`（坏配置/缺配置，不重试直到配置变更）、`network`/`timeout`（可重试）、`rate_limit`（429/Retry-After，长退避）、`auth/blocked`（403/验证码，需人工/降频）、`render`（浏览器失败）、`parse_empty`（可重试/告警）、`db_busy`（短退避）、`internal`。
- 退避：`next_earliest_at = now + min(cap, base * 2^(consecutive_failures-1)) ± jitter`；成功清零；`Retry-After` 存在时取较大值并受 cap 约束；jitter 防多 source 同步重试。连续失败达到阈值产生告警并继续指数退避/暂停该源（暂停策略与阈值待业务批准，不默认永久禁用）。
- 每个运行开始时按 `crawl_source_state.next_earliest_at` 跳过尚未到期的源，结果记 `skipped_backoff`（计入 ledger，不算整轮失败），并在后续 tick/调度补跑。整轮退出码/状态区分“全部源跳过”与“全部失败”，避免触发无意义分析/告警；保留旧 `run_exit_code` 语义给旧 API/作业（新增字段不破坏）。

### 9.4 来源级限速

- 现状只有站点配置 `delay`（单站点内串行请求间隔，`run_source` 第 4405 行；列表/详情请求内部消费）。新增：
  - 每源 `min_interval_seconds` 与最大并发（默认沿用现有行为、不新增默认加强；具体值业务按来源合规/反爬评估后批准）。限速至少覆盖列表页、详情页、接口型源与浏览器回退请求；同一来源跨 scheduler/API 进程通过 `crawl_source_state.next_earliest_at` / 每源 DB lease 协调（或至少进程内+持久状态）。
  - 调度频率与限速联动：当 `SCHEDULE_INTERVAL` 小于来源最小间隔时，该源按 `next_earliest_at` 跳过并在下一可行窗口处理，不因为提高调度频率而提高来源请求频率；不通过提高 workers 默认值来“提速”。调度频率、来源间隔、并发需要一起做压力/反爬评估（计划全局约束“不以增加并发作为默认提速方式”）。
  - 保留现有 `delay` 配置兼容；`crawl_run_sources` 记录实际请求数/页数/停止原因，便于验证限速生效与 freshness 权衡。

---

## 10. API 兼容字段（最小增补，不破坏旧客户端）

### 10.1 crawler API

保持现有响应结构、字段名/类型/格式不变，只**新增可空字段/新端点/新 meta 键**：

- `GET /v1/articles`、`GET /v1/articles/{article_id}`（`ArticleOut`，`news_api/models.py:78-108`）增补可选字段：
  - `analysis_hash: str | None`、`analysis_hash_version: str | None`、`body_content_hash: str | None`（映射既有 `content_hash`，不改旧字段语义）、`last_run_id: str | None`、`ingested_event_seq: int | None`（若有 outbox 最新事件）。
  - 可选 `freshness: {"published_at": ..., "first_seen_at": ..., "updated_at": ..., "commit_at": ..., "last_run_id": ...}`（仅元数据；旧字段 `fetched_at/updated_at` 原样保留）。
  - 老爬虫库/旧行这些字段为 null/空，Pydantic 默认值保证稳定。
- `GET /v1/articles/changes`（新，需鉴权，参数 `cursor`/`updated_since`/`limit<=500`/`overlap_seconds`/`status` 默认 ok）：稳定游标端点，返回 `{"data": [events 或 article 摘要], "meta": {"next_cursor", "has_more", "cursor_kind", "overlap_seconds", "generated_at", "server_time", "namespace"}}`；默认不返回正文（`include_content=true` 限制/需权限），详情按 id 取；旧端点不受影响。
- `GET /v1/runs`、`GET /v1/runs/{run_id}`（新，只读运行账本摘要，不含正文/配置值），供运维、reconciliation 与 freshness 报表；`Error` 信封/鉴权沿用现有。
- `/v1/jobs` 的 `JobOut` 字段保持；crawl job 结果可新增 `run_id`（结果 JSON 内附加，不改旧字段）；`/v1/stats`、`/v1/sources` 可加可选 freshness/最近运行时间字段，旧字段不变；`/v1/health` 不新增敏感信息（不回显内部地址/密钥/配置）。
- 管理/未知参数：新参数均为可选且带默认；旧客户端不传仍按原语义（`status` 默认等）。

### 10.2 insight 新增 ingest 端点

- `POST /v1/ingest/articles`（或等价命名）：服务级 API key 鉴权（复用 `INSIGHT_API_KEY` 的 `X-API-Key`/`Authorization` 路径；建议只允许 service key，不向普通用户开放）；请求/响应见 §5.1；统一 `{code,msg,data}`，错误保留 HTTP 状态与业务码，不泄漏内部异常/堆栈/正文；对 `hash_mismatch`/`unsupported_hash_version` 使用 409/422 语义并在 `data/error` 给可机器识别原因。旧端点 `/v1/analyze`、`/v1/jobs` 保持现状作为兼容批处理/扫描。
- 新内部只读/诊断端点（可选）：`GET /v1/ingest/events`、`GET /v1/stages`（仅管理员/服务 key，输出状态/计数，不返回正文/成本敏感值；WP2 可能另建成本接口，避免重复）。

### 10.3 对外读取 API（Web/Android）

仅增补、不改变旧字段语义/格式：

- 文章列表项（`_LIST_COLUMNS`，`db.py:1158-1165`）与详情（`get_article`，`db.py:1375-1405`）增加可空字段：
  - `content_hash`、`hash_version`、`analysis_version`、`source_updated_at`、`ingested_at`、`analysis_state`（`legacy|pending|refreshing|complete|degraded`，旧行默认 `legacy`）。
  - `freshness` 对象（只含公开时间元数据与状态，不含内部错误/日志/地址）：
    `{"published_at": "...", "first_seen_at": "...", "crawler_committed_at": "...", "ingested_at": "...", "analyzed_at": "...", "stage_completed_at": {"classify": "...", ...}, "age_seconds": 123, "state": "complete", "as_of": "..."}`
    其中缺失字段为 null；`age_seconds` 可由客户端按 `as_of` 重算，服务端提供便于一致性。
  - 既有 `analyzed_at` 保留且仍为新写入投影完成时间（格式不改）；Web/Android 旧代码已读取 `analyzed_at`（`insight-web/src/api/article.ts:52` 等），不需要改动即可继续工作。
- 列表 `meta` 可增补 `as_of`/`latest_analyzed_at`；`/v1/sources` 可增补 `latest_analyzed_at/latest_ingested_at`（不替换 `latest_published_at`）；`/v1/jobs` 后续由 WP4 增补阶段进度/attempt/retry-after/partial/degraded，但保留 `queued/running/succeeded/failed` 旧状态与既有字段；不要为每篇文章创建旧 `analysis_jobs` 行。
- 旧客户端兼容性测试：Web/Android 现有类型/解析在新增字段下不失败（JSON 忽略未知字段；新增字段 nullable/可选）；不改变 `code/msg/data/meta` 信封与既有错误码（`wire.py:29-61`）。
- 注意 Android 端若使用严格序列化配置需确认 ignoreUnknownKeys；本 WP 不修改客户端，字段只增不改，必要时在联调时验证。

---

## 11. 分阶段测试计划与验收标准

### 11.1 分阶段实施/测试（均隔离环境、临时 DB；不触生产）

| 阶段 | 测试内容 | 关键回归 |
|---|---|---|
| P0 契约/迁移 | 在旧 schema 副本（crawler v12、insight 当前）执行 v13/additive 迁移；重复启动幂等；只读库缺 schema 行为；旧版代码读写新库（crawler/insight）兼容；`analysis_hash` 计算与 canonical JSON 稳定 | schema 版本/表/列/索引/触发器早退检查；旧 API 快照对比无字段破坏；`PRAGMA user_version` 检索归一含义不被覆盖 |
| P1 crawler ledger/outbox | save_article 与 outbox 同事务（故障注入 commit 前/后）；重复保存同 hash 不重复事件；hash 变化/恢复旧 hash 的事件语义；outbox 无正文/标题检查；并发保存（crawler/API/scheduler）唯一约束与锁等待；`run_source/cmd_run/execute_crawl` 记录完整 ledger、退出码兼容 | 现有 536 tests 回归 + smoke；新增迁移/ledger/outbox 单测 |
| P2 drain/补偿 | mock insight：2xx/逐条 partial/429/5xx/超时/4xx/409；退避+jitter+max attempts→dead；lease 过期 reaper；kill 在 claim 后/发送中/ack 前恢复；两个 drainer 互斥；outbox 积压不阻塞抓取 | 不重复发送已确认；重试不改写已 delivered；错误摘要脱敏测试 |
| P3 ingest 幂等与阶段矩阵 | 同 event 重投、同 hash 重投、不同 event 同 hash、并发同 event（唯一约束）、hash 版本不支持、hash mismatch；mock LLM 计数验证：相同 hash 0 调用、仅 title/published_at/source 变更时只触发矩阵阶段、词表/阶段版本变化只触发对应阶段；阶段失败/重试/成功阶段复用；投影原子切换与旧值可读；degraded 状态标注 | 断言 LLM 调用次数与阶段 status；重复无重复 tag/extraction/notification；`analysis_stage_runs` 唯一键竞争 |
| P4 reconciliation | 构造 missing/hash_mismatch/stage_incomplete/stale queued/outbox backlog/legacy/orphan；dry-run 只读（文件/查询计数验证无写）；输出计数/样本正确；`--apply` 只幂等入队且重复执行无新增；时间窗边界、API 模式与 DB 只读模式一致；中断/部分失败 | 无删除/无 crawler 写；不输出正文/密钥；退出码/JSON schema |
| P5 scheduler | fake clock：停机跨 1/多 slot 补跑一次并记录 missed；运行跨 slot；锁被占不静默丢弃；退避 jitter/上限；Retry-After；来源最小间隔跨 tick/跨进程（DB state）；DST/时区；API crawl 与 scheduler 锁互斥；`--once` 不污染调度基线 | 现有 `regression/test_scheduler.py` 全通过；新 misfire/backoff 用例确定性无 sleep 抖动 |
| P6 freshness/API | 固定时间戳数据构造各分段；P0/P50/P95/P99/缺失率/降级/夜间窗口双口径；API 新增字段与旧响应 diff；Web/Android 契约（旧字段不变、未知字段忽略）；`/v1/articles/changes` keyset 稳定排序、同更新时间 tie、并发更新/重叠窗口、游标耗尽/回退；只读端点 | 5000+ 条隔离 DB 性能回归（列表/详情/过滤/批量写入对既有门槛，计划 §3）；不输出敏感信息 |
| P7 端到端/验收 | 隔离 compose/进程：crawler→outbox→drain→ingest→（WP4 worker）阶段→API；注入发布中断/insight 停机/worker kill/重复事件/内容更新；reconcile 找回；旧 Web/Android/API 全链路 | 验收清单 §11.2 |

测试资产位置建议：crawler 新增 `regression/test_wp3_outbox.py`、`test_wp3_ledger_scheduler.py`、`test_wp3_freshness.py`；insight 新增 `tests/test_wp3_ingest_idempotency.py`、`tests/test_wp3_stage_matrix.py`、`tests/test_wp3_reconcile.py`、`tests/test_wp3_freshness.py`、`tests/test_wp3_migration.py`。测试统一使用临时目录/临时 SQLite 副本，mock LLM/HTTP，不访问生产站点或真实模型；任何日志断言检查不出现正文/密钥/URL 查询串。

### 11.2 验收标准（映射 WP3 计划验收）

1. **注入发布中断后 reconciliation 可找回**：在 outbox 写入后拒绝/中断 drain、删除或过期事件、旧写入者绕过 outbox 的场景下，`reconcile --dry-run` 能列出缺失/hash 不一致且样本准确；`--apply` 仅入队缺失项，随后阶段完成、API 可查；二次 dry-run 归零；期间不写 crawler DB、不删数据。
2. **重复事件不重复分析/扣费**：同一事件并发/顺序重放、`/v1/analyze` 重复、同 hash 重投在 mock LLM 计数上不增加调用，标签/抽取/价值分/嵌入/通知无重复行；同 stage_key 仅一行 succeeded；唯一键/事务竞争测试通过。
3. **文章改动只触发依赖阶段**：对 title/body/published_at/source/词表/schema/rubric/embedding 模型变化逐项构造变更，断言仅矩阵中 ✅ 阶段执行/新增 attempt，其余阶段复用旧结果且结果引用一致；仅 updated_at 变化 0 次 LLM 调用。
4. **schedule miss 可恢复**：停机跨过 1 个或多个 slot、运行跨 slot、锁竞争、API 并发 crawl 场景下，至多一次补跑、ledger 记录 missed/skipped 且无并发重叠抓取；退避/限速生效且没有热循环。
5. **freshness 按定义计算并在隔离模拟负载中达标**：报表能给出分段/端到端 quantiles、样本数、缺失/异常/降级计数；在隔离模拟负载（例如受控发布的测试源/队列）下测量达标；**是否 “平均 ≤30 分钟” 以业务批准的来源范围/目标口径/维护窗口为准**（当前 09:00/15:00 调度不能宣称达标，见 §12）。
6. **兼容性**：旧 crawler API 字段/格式/错误信封不变；旧 insight API/旧 `/v1/jobs` 状态与字段不变；Web 现有 293 个单测与 Android JVM 测试在新增字段下通过；迁移可在备份副本重复验证，回滚方案验证（旧代码读写新库）。
7. **安全/隐私**：ledger/outbox/ingest/stage 表及报表/API 不含正文、prompt、密钥、Cookie、内部地址；错误摘要脱敏测试覆盖；ingest 端点仅服务级鉴权可达（按部署要求）。

### 11.3 验收命令（参考 WP0 已实跑命令；实施后重跑）

```powershell
# crawler（E:\news；先清理代理变量，使用仓库 venv）
.venv\Scripts\python.exe -X utf8 -m compileall -q .
.venv\Scripts\python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"
.venv\Scripts\python.exe -X utf8 smoke_test.py
.venv\Scripts\ruff.exe check .
.venv\Scripts\mypy.exe --no-incremental

# insight（E:\news-insight）
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check app tests tools
.venv\Scripts\mypy.exe

# 客户端契约回归（本 WP 不改客户端，仅做兼容验证；命令来自 WP0 基线）
# insight-web: npm.cmd run test
# Android: gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon
```

迁移/修复演练命令示意（仅在隔离副本执行，不在本 WP 执行）：对备份副本分别运行新版 crawler/insight 初始化、重复初始化、旧版程序读写、`reconcile --dry-run/--apply` 两次、freshness 报表；确认无生产路径被触碰。

---

## 12. 未决业务决策（需业务/运维批准后再冻结阈值）

1. **30 分钟 freshness 与来源频率/调度冲突（P0）**：现 scheduler 仅 `09:00,15:00`（`docker-compose.yml:43`），相邻间隔 6h/18h；提高频率到 30 分钟意味着抓取轮次/请求量/浏览器启动次数显著增加，并可能触发来源反爬/合规风险。需决定：SLA 目标口径（平均 vs P95、全来源 vs 核心来源）、允许的调度频率/间隔、各来源最小请求间隔与并发上限、夜间/维护窗口是否排除；不能用固定 30 分钟 schedule 直接宣称达标（还要覆盖抓取耗时、队列、分析耗时）。
2. **freshness 起点的业务口径**：以源发布时间还是“系统可见时间”为主；发布时刻缺失/不可信/项目申报行如何归类；`published_at_utc` 的来源可信度冻结；维护窗口排除上限与报告方式。
3. **来源限速/退避参数**：每源最小间隔、最大并发、失败退避基数/上限/最大 attempts、是否暂停连续失败来源、429/Retry-After 上限；需结合各来源合规要求逐一审批，不写死默认商业/站点策略。
4. **保留期与历史版本**：crawler `crawl_runs/outbox` 保留多久（影响游标重放窗口与 reconciliation 窗口）；insight `analysis_stage_results` 保留多少历史 generation（当前 prune 按 90 天硬删且 analyze 表无版本；保留旧结果可支持回退 hash 复用，但增加存储）；`ingest_events` 保留期；旧结果清理是否需 tombstone。
5. **旧数据是否回填/重分析**：现有 475 篇已分析行和 6269 行 crawler 文章没有 `analysis_hash/analysis_version`。是否对历史行自动重算 hash/重跑 LLM（成本与质量收益），还是只计算 hash、标记 legacy、由人工/业务按范围触发；`--include-legacy` 的默认策略需批准。
6. **模型/规则/版本升级策略**：同一 prompt 换模型是否必须提升 `stage_version` 重算；哪些版本变化允许复用、哪些必须重跑（成本 vs 质量/合规审计）；`analysis_version` 的具体组成与发布门禁由 WP0/WP2 质量评估后冻结。
7. **降级/不可用语义**：LLM kill switch/预算熔断时，规则降级结果是否计入“已分析可用”与 freshness（建议 `degraded` 分列）；何时允许把 `failed/retryable` 暴露给用户；空正文文章（尤其项目申报 `content_required=false`）是否进入分析、是否可仅标题打标——现有 pipeline 对空正文选择不入库待重试（`pipeline.py:360-365`），需与业务确认新契约是否保持。
8. **补偿自动化范围**：reconcile 是人工运行还是定时自动 `--apply`；是否受 WP2 预算硬限制约；一次补偿最大入队量/并发；通知行为（重新分类后旧通知是否保留/撤回，现有通知按 article_id 仅一次，`notifications` UNIQUE + `pipeline.py:238-249`）。
9. **多 namespace / 多 crawler 部署**：是否长期只允许单 namespace（当前 insight 主键只有 article_id）；若未来多库，需决定主键迁移与保留期策略。
10. **鉴权与网络路径**：ingest 端点/crawler changes 端点的服务级鉴权与网络暴露范围（内部 compose/主机网络）、INSIGHT_URL/NEWS_API_KEY 管理方式；outbox drain 默认直读 crawler DB 还是仅走 HTTP（涉及 volume 共享与最小权限）。
11. **通知/外部可见性**：在新文章尚未完成分析期间，API 是否继续只展示已分析/完整投影（当前语义）还是展示 pending 条目（影响用户端 freshness 与“可查”定义）。

---

## 13. 交接与依赖

- **给 WP4**：直接以 `analysis_stage_runs`（本 WP §3.2）为 stage queue/lease 表基础，扩展 claim、heartbeat/reaper、retry/next_attempt、attempt 上限与错误分类；沿用 `stage_key` 唯一约束和 `analysis_stage_results` 结果引用；jobs API 增补 stage progress/attempt/retry-after/partial/degraded，同时保持旧状态字段与旧客户端轮询；worker claim 用短事务、网络调用不持锁（对齐 `AGENTS.md:191-198` 单写者约定）。
- **给 WP2**：`trace_id` 由事件/ingest/阶段表透传；阶段名与 `analysis_stage_runs` 对齐；预算/kill switch 结果映射为 `retryable(error_category='budget')` 或明确降级，不把未执行记 succeeded；新 schema 合并时遵守 additive 规则，避免与 WP3 同表/同列冲突。
- **给 WP5–WP8**：`stage_version/stage_input_hash` 与版本化 `analysis_stage_results` 已为规则/缓存/输入裁剪预留复用边界；改变抽取规则或缓存 key 时必须提升对应 `stage_version`。
- **给 WP9**：对外只增字段（§10.3），freshness 元数据可直接渲染；旧 Web/Android 字段与错误体兼容；jobs 进度字段由 WP4 补充。
- **给 WP11/发布**：先按 §3.3 顺序灰度；生产 DB 操作前必须用 `Connection.backup()` 备份副本演练；回滚按 feature flag/旧代码兼容路径；不把未批准的阈值写死。

---

## 14. 主要证据索引（便于复核）

- crawler：`scheduler.py:49-58,86-113,116-169,190-208,219-240,243-255`；`news_crawler.py:60,64-132,142-164,167-194,197-239,243-260,3260-3415,4324-4455,4464-4546,830-1033,1069-1088`；`news_api/jobs.py:26-29,82-103,120-181,196-235,259-299`；`news_api/db.py:117-188,253-319,346-418`；`news_api/tasks.py:79-147`；`docker/entrypoint.sh:17-18,38-65`；`docker-compose.yml:20,41-62,64-104`。
- insight：`app/pipeline.py:56-190,193-249,276-508`；`app/news_client.py:121-128,182-207,282-324`；`app/db.py:43-284,353-376,450-556,639-872,960-1001,1158-1165,1375-1405,1520-1540,1738-1838`；`app/jobs.py:28-207`；`app/main.py:337-381,1285-1365,1367-1474,1655-1690,1922-1970`；`app/wire.py:1-61`。
- 计划/约定：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md:78-116,163-241`；`E:\news-insight\AGENTS.md:166-198,329-437`。
- 客户端字段：`E:\insight-web\src\api\article.ts:52`、`src\api\articles.ts:23`；`E:\androidapp\...\ArticleDetailModels.kt:57`。

（完）
