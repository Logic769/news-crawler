# WP8 数据库、搜索与 API 热路径只读审计与基准设计

- 文档状态：只读审计 + 基准设计；**未修改任何代码、配置、数据库或容器**，未执行 git 提交/推送/stash/reset/clean；唯一写入为本文件。
- 对应任务：Timeline tree tree-beec32e3d5753222 / task-5；计划：E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md 的 WP8（§4）与 §3、§6、§7。
- 核验时间：2026-12-30 22:09–22:20 +08:00。
- 仓库快照：
  - E:\news：HEAD ab3f4fd（feat/site-adapters），工作区含既有未跟踪 docs/、scripts/、.local/ 等；WP3 在 E:\news 尚未实施（仅有 WP3 设计文档 docs/implementation-reports/wp3-contract-design.md，没有 run ledger/outbox/调度改造代码）。本审计未改动任何仓库文件。
  - E:\news-insight：HEAD 2a4c55c（feat/semantic-search），WP2 正在并行修改 app/ 与 tests/。本审计基于核验时快照读取代码/运行内存重建；引用行号可能在 WP2 后续编辑中漂移，实施前须复核。
- 关键文件核验快照（SHA-256 前 16 位 + 修改时间）：
  - E:\news-insight\app\db.py：23E25644F3CB2281 @ 2026-12-30 22:11:16（22:11:18 首次核验时文件刚被 WP2 改动；22:14–22:20 复核哈希一致）
  - app\main.py：2AE7EA82245E2384 @ 22:06:31；app\search.py：4DFD61289B8E46F5 @ 12-20；app\search_semantic.py：98B6A815CB69D824 @ 09:47:08
  - app\telemetry.py：37B8961177F5D67F @ 22:13:25（审计过程中被 WP2 修改：22:11 时为 2AC4796A9D8C0779/51919 字节；本次未把 WP2 增量当作 WP8 结论）
  - tools\generate_perf_dataset.py：8D578A95E93FA053 @ 22:05:46；tools\benchmark_api.py：0D7DBB71DCAD64DD @ 22:05:46
  - E:\news\news_api\db.py：7A62C4C3EC4B53AB @ 12-20；news_api\app.py：5B378CF09C5D119F @ 12-21；news_crawler.py：3F9501FAEDE281AD @ 12-21
- 运行环境：Windows；E:\news-insight\.venv\Scripts\python.exe 与 E:\news\.venv\Scripts\python.exe；Python sqlite3 SQLite 3.50.4；PRAGMA compile_options 仅 ENABLE_FTS5 在本次检查项中出现，未启用 ENABLE_STMT_SCANSTATUS/DBSTAT。
- 安全边界：未触碰生产 E:\newsdocker\v3、生产 DB、.env、容器；未导出文章标题/正文、真实 URL 查询串、用户信息或密钥。所有 SQL 证据为 schema、索引元数据、EXPLAIN QUERY PLAN、聚合计数与内存合成数据计时；本地开发/快照库仅用 immutable=1 只读查看 PRAGMA/表计数/索引名（未读取内容）。

---

## 0. 结论摘要

1. **默认热路径在 5,000 条内存重建中很快**：insight /v1/articles 默认列表 0.42ms、第 10 页 0.41ms、详情 0.11ms；news /v1/articles 默认 0.90ms、第 10 页 0.78ms、详情 0.08ms（均为内存/无 HTTP 的投影，不能替代磁盘+20 并发验收）。默认列表/详情索引齐全，tie-breaker 均已存在（insight article_id；news source+url）。
2. **最明确的非默认慢点**：
   - insight 分类+日期筛选使用 idx_analyzed_category 后再 TEMP B-TREE（6.12ms，5,000 条内存）；加 (category, _TIME_EXPR DESC, article_id DESC) 后 3.40ms 且消除排序。
   - news 时间范围过滤是 OR 回退写法，无法利用 publish_time_utc 索引：5,000 条内存 count+page 4.17ms；改为拆分现代/历史两段 count（配 (status, publish_time_utc)）实测 1.10ms；但页面查询仍依赖 (status,publish_time...) 顺序索引。
   - news 按截止时间排序使用 idx_articles_status + TEMP B-TREE（4.73ms）；候选表达式索引 (status, (NULLIF(deadline,'') IS NULL), deadline DESC, source, url) 后 0.77ms。
   - news 关键字 q 使用三列 LIKE，count 必须扫描所有 status='ok' 行：5,000 条内存 q="人工智能" count+page 34.06ms（仅 91 命中）；q="申报" 6.82ms。FTS5 trigram 对 ≥3 字查询有效（"人工智能" 0.45ms 列表/0.36ms count，LIKE 约 30.9ms），但 2 字中文查询 "申报"/"补贴" 命中 0（必须保留 instr/LIKE 回退）。
3. **搜索正确性/规模风险**：insight db._CANDIDATE_LIMIT=2000（app/db.py:38），search_grouped 对 "申报"（4,517 行命中）只取最近 2,001 行后截断并返回 truncated=true（实测 total=2000）；这是既定行为但意味着泛词结果不完整。语义检索每次请求重新 embed（search_semantic.py:319）、SQL 取回匹配的全部 body+vector（:306-317）、Python 逐行 cosine（:327-339，O(E×d)，5,000×512 float32=约 10.24MB 向量 + 正文）；在假 runtime（零 embed/rerank 成本）下 5,000 条约 108ms；SQL 取 body 34.67ms，去掉 body 16.21ms。真实 embed/rerank 后需实测，不能拿该数字宣称达标。
4. **每请求重复开销**：登录用户访问 /v1/articles 时每次都 build_profile（main.py:1426）：500 收藏 + 500 浏览 + 100 搜索历史时约 10.32ms 及多条 JOIN 查询（recommend.py:191-305）；匿名基准覆盖不到这部分。/v1/search 的关键词路径与 /v1/articles 日期过滤各在带日期时多跑一次 undated COUNT（db.py:1295-1309、2477-2489），同一请求扫描两遍。
5. **FTS5 结论是"按门槛引入"，不是无条件替换**：5,000 条 WP1 数据集上 trigram FTS 构建 0.31–0.48s，但内存库体积从 45.66MB 增至 77.03MB（+31.37MB，约 +69%）；且 2 字查询无命中。只有在磁盘基准中关键词 P95 超 300ms、或数据规模增长证明需要时，才引入可回退的 FTS5（≥3 字走 FTS，<3 字走 instr/LIKE，保持评分与排序等价）。
6. **迁移风险（必须修）**：insight 新增索引若只加入 _POST_MIGRATION_SQL，只读部署在缺索引时 init_db 会走只读降级分支；_missing_schema（db.py:573-588）只检查表和列，不检查索引/虚拟表，因此可能静默带病运行。FTS5 虚拟表也不被 _SCHEMA_TABLES（CREATE TABLE 正则，db.py:568-570）识别。新增索引/虚拟表时须补 required-index 检查，或明确要求可写迁移并验证旧读路径。
7. **WP1 现状**：tools/generate_perf_dataset.py、benchmark_api.py、eval_search.py、stress_search.py 已在工作区出现，且 tests/tools 有对应单测；但核验时 task-1 仍 in_progress，E:\news-insight\.local 下没有 perf-eval/bench 产物。生成器只面向 insight schema，不覆盖 news articles/crawl_jobs；benchmark_api 当前 7 个只读关键词/列表场景（权重合计 400），不覆盖语义检索、写批、权限隔离、正确性校验。需要补齐后才能作为 WP8 最终验收。

---

## 1. 范围、方法与证据边界

### 1.1 已做
- 只读审查 E:\news 与 E:\news-insight 的 schema、索引、查询/搜索/写入实现。
- 用 WP1 的 _build_rows(20261230, 5000) + _insert_rows 在 **:memory: 数据库**重建 5,000 条（不落盘），插入合成 512 维单位向量用于语义路径计时；用当前 app.db.SCHEMA_SQL + _POST_MIGRATION_SQL 建库。计时为单进程、无网络、无磁盘 fsync、无 HTTP 的内存测量，仅用于筛选风险和验证计划形状，**不是验收结果**。
- 用当前 E:\news schema（含 v12 唯一索引、性能索引、触发器）在 :memory: 建库并插入 5,000 条独立合成新闻（50 来源、约 90% ok、180 天分布、关键词按 2%/20% 分布），通过 monkeypatch 的只读连接包装调用实际 news_api.db.query_articles/get_article/list_sources/stats，并保存 trace 中的实际 SQL 做 EXPLAIN QUERY PLAN。
- 用只读 immutable=1 打开本地 E:\news-insight\data_live\insight.db、data\insight.db、E:\news\data\news.db，仅查看 PRAGMA 与表/索引计数，未读取数据行。注意：本地 data\news.db 的 user_version=10（落后当前 SCHEMA_VERSION=12），data_live\insight.db 没有 WP2 新表，均不能代表当前 schema 或生产规模，本报告不据此下性能结论。
- 所有 EXPLAIN 摘要来自 SQLite 3.50.4；FTS5 可行性测试在独立内存连接中完成，未在生产 SQLite 构建上验证。

### 1.2 未做 / 限制
- 未运行 HTTP 服务、未写入 .local/perf-eval 或 .local/bench、未运行 tools/benchmark_api.py（其自托管模式会写临时目录和报告，超出本次"唯一可写本文件"边界）；因此本报告只有内存 DB 投影，没有正式 P95/并发报告。
- 未加载真实 embedding/rerank 模型；语义计时用 FakeRuntime 仅提供固定 512 维查询向量、关闭 rerank，因此结果只覆盖 SQL+Python cosine 部分，不含模型推理和真实查询 embedding 时间。
- 未访问生产 SQLite 构建、未确认生产镜像是否启用 FTS5；未验证生产数据分布。
- 未修改任何代码、测试、数据库、配置或 git 状态；未运行可能写缓存的测试。

---

## 2. 现有 schema、索引与查询入口

### 2.1 E:\news-insight（主服务）

| 事实 | 代码位置 |
|---|---|
| 分析主表 analyzed_articles：article_id 主键，含 body/body_html/title_norm/body_norm/分类/价值分/analyzed_at 等 | app/db.py:47-77 |
| 标签 article_tags 主键 (article_id,tag)，另有 idx_tags_tag(tag) | app/db.py:79-86,238 |
| 抽取 extractions 主键 (article_id,schema_id,field)，另有 idx_extractions_schema(schema_id,field) | app/db.py:88-97,243 |
| 值分版本表 article_value_scores 主键 (article_id,score_version)，另 idx_value_scores_version_band(score_version,value_band) | app/db.py:267-284 |
| 向量表 article_embeddings 主键 article_id，含 model/dim/vector BLOB/text_hash；仅 idx_embeddings_model(model) | app/db.py:253-263 |
| 作业 analysis_jobs 主键 id，仅 idx_analysis_jobs_status(status, created_at)；无 created_at 单列/降序索引 | app/db.py:227-236,239 |
| 用户偏好/收藏/浏览/搜索历史/通知/会话等表及其索引 | app/db.py:134-224,238-251 |
| WP2 新增 llm_attempts / llm_stage_events（审计时点仍在 WP2 脏工作区） | app/db.py:286-341 |
| 搜索排序与过滤：_LIST_ORDERS、_TIME_EXPR、_DAY_EXPR、_LIST_COLUMNS | app/db.py:986-1222 |
| 列表查询 list_analyzed：先 COUNT 总数，再按需 COUNT undated，再 SELECT LIMIT/OFFSET，最后按 page 的 article_id IN 批量取标签 | app/db.py:1230-1341 |
| 关键词候选 search_candidates：instr(COALESCE(title_norm, py_norm(title))) OR instr(body_norm...) + ORDER BY time + LIMIT；_CANDIDATE_LIMIT=2000 | app/db.py:38,2009-2176 |
| 分组检索 search_grouped：候选 + undated 计数 + Python 评分/排序，返回 truncated 但 total 仅为候选集内数量 | app/db.py:2416-2604 |
| 语义检索 search_semantic：先 COUNT 覆盖，再 SELECT a.* + e.vector + body，随后 NP cosine、每类 top-k、rerank、tag 置信度与 undated 计数 | app/search_semantic.py:218-530 |
| 查询入口限额：/v1/articles limit 1..200、offset>=0 无上限；relevance 排序额外限制 offset+limit<=2000 | app/main.py:1391-1498 |
| 查询入口限额：/v1/search q 1..100、per_category 1..100、无 offset/分页；默认 mode 取 settings.search_mode（默认 semantic） | app/main.py:1536-1677 |
| 详情 get_article：主键查主表 + 标签 ORDER BY confidence + extractions | app/db.py:1432-1462 |
| 通知：列表 + total + unread 三条查询；通知/已读按用户 join | app/db.py:1688-1737 |
| 收藏/浏览/搜索历史：各自 count + join list；搜索历史 ORDER BY created_at DESC,id DESC | app/accounts.py:329-378,481-495 |
| /v1/articles 每次都 build_profile（登录态），与 sort 无关 | app/main.py:1425-1454；app/recommend.py:191-305 |
| 写入 save_analysis：SAVEPOINT；单篇 upsert 主表、DELETE/批量 INSERT tags、DELETE/批量 INSERT extractions、upsert 值分版本表并更新主表物化列；commit=False 供批量 | app/db.py:696-875 |
| 批量提交边界：pipeline 按 settings.analyze_write_batch（默认 50）在结果消费线程中提交，网络调用前会提交未提交写 | app/pipeline.py:462-525；app/settings.py:153 |

### 2.2 E:\news（crawler + /v1 API）

| 事实 | 代码位置 |
|---|---|
| articles 表、crawl_jobs 表基础 DDL；主键 articles(source,url) | news_crawler.py:64-132 |
| 基础索引：source/status/publish_time；crawl_jobs status/created_at/(type,payload,status) | news_crawler.py:104-109,126-131 |
| 性能索引：idx_articles_status_published(status,publish_time DESC,source,url)、idx_articles_source_cover(source,publish_time DESC,updated_at DESC,timezone,status)、idx_articles_status_updated、publish_time_utc、deadline、(source,content_hash)、content_hash 部分索引 | news_crawler.py:135-164 |
| 迁移 init_db：BEGIN IMMEDIATE；_migrate_schema 检查版本+14列+required_indexes（由 _PERFORMANCE_INDEX_SQL 推导）+触发器+指纹缺口；创建唯一 article_id 索引、去重索引、性能索引、content_hash 同步触发器 | news_crawler.py:830-882,1008-1033 |
| query_articles：状态/来源/时间(utc 或回退墙钟)/deadline/q(LIKE 三列)；先 COUNT，offset>=total 直接空页，再 SELECT LIMIT/OFFSET；列表列显式不含 raw_content | news_api/db.py:191-319 |
| 时间条件为 OR：publish_time_utc >= ? OR (COALESCE(publish_time_utc,'')='' AND publish_time >= ?)（上限同理） | news_api/db.py:221-236 |
| q 条件为 title LIKE ? ESCAPE '!' OR content LIKE ? OR list_title LIKE ?，通配符已转义 | news_api/db.py:99-102,244-250 |
| 排序：published_desc/asc、updated_desc、deadline_desc/asc（NULLIF(deadline,'') IS NULL 前缀）；tie-breaker source,url | news_api/db.py:253-263 |
| 详情按 article_id 查（唯一索引 idx_articles_article_id） | news_api/db.py:322-343；news_crawler.py:1008-1011 |
| /v1/sources：按 source 分组并对每 source 做两个相关子查询取最新 publish_time/timezone | news_api/db.py:346-384 |
| /v1/stats：total、按 status 分组、最新行、DISTINCT source 四条查询 | news_api/db.py:387-418 |
| /v1/articles 参数校验：page_size 1..100、page>=1、order 枚举；jobs 列表 page<=1,000,000、page_size<=100 | news_api/app.py:333-369,533-559 |
| jobs list：COUNT + OFFSET，ORDER BY created_at DESC,id DESC | news_api/jobs.py:264-299 |
| 写入 save_article：ON CONFLICT(source,url) 部分更新，content_hash 与服务端触发器协同；提交后归档 | news_crawler.py:3260-3408；触发器 1022-1032 |

### 2.3 WP1 工具现状（核验时点）
- tools/generate_perf_dataset.py：默认 seed=20261230、count=5000、60 来源、6 时区、类别/行业/长短正文/HTML 噪声/重复内容/缺失字段/关联 tags、extractions、value_scores、checklists（:34-51,273-465,468-515,622-654）。当前只创建 insight schema；不创建 embeddings，不创建 news articles/crawl_jobs。
- tools/benchmark_api.py：自托管 loopback（18000-29999）、临时目录、去密钥/代理环境，场景权重 list_default 90/list_page10 50/filter_category 50/filter_source_time 40/sort_value 40/detail 70/search_keyword 60；每场景仅输出汇总分位数（:57-68,262-296,535-762）。未含语义检索、批写、正确性断言、权限隔离、登录并发、30 分钟/2 小时稳定性脚本；self-hosted 使用 SEARCH_MODE=keyword。
- tools/eval_search.py/stress_search.py 依赖外部模型/已运行服务和文件输出，本次未执行。
- 核验时 task-1（WP1）仍 in_progress，未发现 .local/perf-eval 或 .local/bench 数据/报告；本报告的内存重建使用其 _build_rows/_insert_rows，但不把 WP1 视为已完成。

---

## 3. EXPLAIN QUERY PLAN 与 5,000 条内存投影

### 3.1 内存重建数据集

- insight：gen._build_rows(20261230,5000) 后 _insert_rows：analyzed_articles 5,000、article_tags 11,388、extractions 31,458、article_value_scores 4,543、article_checklists 107；构建约 1.16s、插入约 0.31s（内存）。
- 合成 embeddings：5,000 条、512 维 float32 单位向量（仅用于测量 SQL/遍历成本，不代表真实语义质量）。
- news：独立合成 5,000 条（来源随机 50 个，status 分布 ok 4,521/old 233/no_content 246；180 天、随机时区偏移由墙钟/UTC 双列构造；500 条 crawl_jobs）；与 WP1 生成器不同，因此 news 数字为结构投影，最终需复用 WP1 风格数据的专用基准。
- 计时均为同一连接多次查询的中位数（除标注），内存库不包含真实磁盘 I/O、WAL、HTTP 序列化/网络、并发锁等待、模型推理。

### 3.2 insight 列表 / 计数

| 场景（当前 SQL 形状） | EXPLAIN QUERY PLAN 摘要 | 内存中位耗时 | 备注/改造证据 |
|---|---|---:|---|
| /v1/articles 默认 published_desc（limit 20 offset 0） | SCAN a USING INDEX idx_analyzed_recency_utc | 0.42ms（函数）/0.07ms（SQL） | 无 TEMP B-TREE；顺序与 article_id tie-breaker 命中索引 |
| 默认第 10 页（offset 180） | 同上 | 0.41ms | 索引扫描 200 行/返回 20 行 = 10（恰好等于门槛；需确认口径） |
| COUNT(*) 无条件 | SCAN analyzed_articles USING COVERING INDEX idx_analyzed_day | 0.00ms | 覆盖索引全扫；大表时仍是 O(N) |
| 按 category + published_from/to（day 过滤 + TIME 排序） | SEARCH a USING INDEX idx_analyzed_category (category=?) + USE TEMP B-TREE FOR ORDER BY | 6.12ms | 加候选 idx_cand_cat_time(category, TIME_EXPR DESC, article_id DESC) 后 SEARCH 该索引、无 TEMP B-TREE，3.40ms；索引构建约 5–6ms/条（内存） |
| 按 source + 日期范围 | SEARCH idx_analyzed_source_time (source=?) + USE TEMP B-TREE FOR LAST TERM OF ORDER BY | 0.89ms | 加候选 (source, TIME_EXPR DESC, article_id DESC) 后 0.69ms、无临时排序 |
| 按 value_score_desc | SCAN a USING INDEX idx_analyzed_value_score_desc | 0.44ms | 索引命中；NULL 排后已由 (score IS NULL) 前缀处理 |
| 按 value_band 过滤 + TIME 排序 | SEARCH idx_analyzed_value_band (value_band=?) + USE TEMP B-TREE FOR ORDER BY | 0.93ms | 候选 (value_band, TIME_EXPR DESC, article_id DESC) 后 0.80ms、无临时排序 |
| 按 industry 过滤 + TIME 排序 | SCAN a USING INDEX idx_analyzed_recency_utc（industry 无可用索引） | 未单独计时；候选索引后 0.40ms | 现有 COALESCE(a.industry,'') IN (...) 对表达式索引不匹配；候选 DDL 必须写 COALESCE(industry,'') |
| 按 tag 过滤 + TIME 排序 | SEARCH a USING PK article_id + LIST SUBQUERY idx_tags_tag + CREATE BLOOM FILTER + TEMP B-TREE | 2.46ms | 先由 tag 子查询取 article_id 再按时间排序；可候选 idx_tags_tag(tag, article_id) 或接受 5k 结果 |
| 带日期过滤时的 total 与 undated | 共两次 COUNT：一次带日期条件，一次带 _DAY_MISSING_SQL | 包含在上面的筛选耗时中 | 见 §4：可合并为一次条件聚合，避免重复扫描；当前口径是行为契约，改前需测试 total/undated 精确一致 |

### 3.3 insight 关键词搜索 / 详情 / 用户表 / 作业

| 场景 | 计划摘要 | 内存中位耗时 | 观察 |
|---|---|---:|---|
| 关键词候选（单 term，instr title/body，ORDER BY TIME DESC LIMIT 2001） | SCAN a USING INDEX idx_analyzed_recency_utc | 22.2ms（SQL） | 依赖顺序索引以免全量排序；_CANDIDATE_LIMIT 见下 |
| 候选 + tag OR + category/source/date 过滤 | SEARCH a USING INDEX idx_analyzed_source_time + LIST SUBQUERY idx_tags_tag + BLOOM FILTER + TEMP B-TREE FOR LAST TERM | 1.09ms | 有 source 条件时驱动索引好用；无 source 时退化为 recency 全扫 |
| 带日期时的 undated COUNT | SCAN a + LIST SUBQUERY idx_tags_tag + BLOOM FILTER | 18.8ms | 与候选查询重复扫描；泛词 5,000 行下成本明显 |
| search_grouped("申报") | 候选 SQL + Python 评分 + tag 批量 IN | 67.16ms（三次 67–100ms） | 命中 4,517 行，候选封顶 2,000/2,001，truncated=True，total=2000（候选集内） |
| search_grouped("专精特新") | 同上 | 30.44ms | 命中 619，truncated=False；带 category+日期过滤 28.52ms，total 99、undated=0 |
| search_grouped("人工智能") | 同上 | 72.37ms | 命中超限截断，truncated=True |
| search_grouped("光伏") | 同上 | 24.83ms | 命中 241，truncated=False |
| 详情主表 | SEARCH analyzed_articles USING sqlite_autoindex_analyzed_articles_1 (article_id=?) | 0.11ms（函数）/0.04ms（SQL） | 主键点查 |
| 详情 tag 查询 | SEARCH article_tags USING PK (article_id=?) + USE TEMP B-TREE FOR ORDER BY | 0.00ms | 单篇少量 tag，排序成本可忽略；可加 (article_id, confidence DESC)（低优先） |
| 详情 extractions | SEARCH extractions USING PK (article_id=?) | 0.02ms | 命中主键前缀 |
| 通知列表/总数/未读（登录用户） | 列表：SCAN n USING idx_notifications_created + join PK notification_reads + PK analyzed_articles；total 类似；unread：SCAN n USING COVERING idx_notifications_created + LIST SUBQUERY idx_notification_reads_user + BLOOM FILTER | 0.11 / 0.35 / 0.53ms（2,000 通知、1,500 已读） | 每个请求 3 次查询；5k 可接受，通知增长后 total/unread 线性；可合并/建覆盖索引（非当前瓶颈） |
| 收藏计数/列表（500 收藏） | COUNT：SEARCH favorites USING COVERING idx_favorites_user；列表：SEARCH f idx_favorites_user + SEARCH a PK | 0.02 / 0.08ms | 索引与主键覆盖，无 N+1 |
| 浏览历史计数/列表（500） | COUNT：idx_history_user covering；列表：idx_history_user + PK | 0.02 / 0.09ms | 无 N+1；record_history 每写会删超过 100 条的旧历史 |
| 搜索历史计数/列表/10 分钟去重（1,000 行） | 列表：SEARCH idx_search_history_user + TEMP B-TREE FOR LAST TERM OF ORDER BY；去重：SEARCH (user_id,created_at>=?) + TEMP B-TREE FOR ORDER BY id DESC | 0.08 / 0.03 / 0.00ms | 可选 (user_id, created_at DESC, id DESC) 与 (user_id, query, created_at)（低优先） |
| 分析作业列表/活跃计数（200 行） | 列表：SCAN analysis_jobs + TEMP B-TREE FOR ORDER BY；活跃：SEARCH idx_analysis_jobs_status [covering] | 0.05 / 0.00ms | 列表只有 (status,created_at) 索引；可加 (created_at DESC)（作业表小、低优先） |
| /v1/extractions（50 条） | SEARCH extractions USING idx_extractions_schema (schema_id=?) + SEARCH a PK + TEMP B-TREE FOR ORDER BY COALESCE(a.published_at,a.analyzed_at) DESC | 11.83ms（31,458 条 extractions） | 先按 schema 取所有抽取再 join 排序；数据增长后线性；非核心验收 |
| /v1/todos 未来截止日 | SEARCH extractions USING idx_extractions_schema (schema_id='project_application' AND field='deadline') + SEARCH a PK | 1.13ms（内存） | 全部 deadline 行读出后在 Python json.loads/日期解析/排序；每次请求重算 |
| tag/category 统计 | SCAN article_tags idx_tags_tag covering + TEMP B-TREE；SCAN analyzed_articles idx_analyzed_category covering + TEMP B-TREE | 0.69 / 0.31ms | 统计端点，非核心 |

### 3.4 insight 语义检索（当前实现）

- 计划：覆盖计数 SELECT COUNT(*) FROM article_embeddings WHERE model = ? 走 idx_embeddings_model covering（0.18ms）；主查询 SELECT a.*, a.body, e.vector, e.dim FROM analyzed_articles a JOIN article_embeddings e ON e.article_id=a.article_id WHERE e.model=? [filters] 计划为 SEARCH e USING INDEX idx_embeddings_model (model=?) | SEARCH a USING INDEX sqlite_autoindex_analyzed_articles_1 (article_id=?)（5,000 行约 34.67ms 带 body；不带 body 同查询 16.21ms）。过滤条件在 join 后应用，不能减少 e 的 model 扫描；无 ANN/向量索引。
- 假 runtime（仅返回固定查询向量，不加载模型、不 rerank、不把真实 embed 时间计入）：search_semantic 5,000 条约 107.7ms（2 次测量，中位）。真实部署需加 query embedding、rerank（默认每类 top-k ≤3，6 类约 18 文档）、tag 查询；不能以 107ms 推算达标。
- 复杂度：E = 符合 model/过滤条件的文章数，d=512；每次请求 O(E×d) 点积、O(E) 次 frombuffer/循环、O(E log E) 类内排序；SQL 取回约 E×d×4 字节向量 + E 正文；混合模式（hybrid）还会再跑一次完整 db.search_grouped（search_semantic.py:350-370）。query embedding 无缓存（:319）。
- 与实际模型/缓存/WP7 的边界：query embedding 短 TTL 缓存、文章向量 content hash 复用属于 WP7，但 WP8 的语义基准必须与 WP7 接口对齐（命中/失效/模型版本隔离）；向量缓存不得跨 model/预处理版本复用。

### 3.5 news /v1/articles（5000 条合成）

| 场景 | 计划摘要 | 内存中位耗时（count+page） | 观察 |
|---|---|---:|---|
| 默认 status=ok, published_desc, page1 | count: SEARCH articles USING COVERING INDEX idx_articles_status (status=?)；page: SEARCH articles USING INDEX idx_articles_status_published (status=?) | 0.90ms | 4,521 条 ok；tie-breaker source,url 命中覆盖索引 |
| 第 10 页（page=10） | 同上 | 0.78ms | 200 扫描/20 返回；无 TEMP B-TREE |
| 深页 page=200（offset 3980，仍 < total 4521） | 同上 | 1.64ms | offset 随页线性；offset>=total 代码直接返回空页（db.py:291-299） |
| source 过滤（status=ok + source） | count: SEARCH idx_articles_status_updated (status=?)；page: SEARCH idx_articles_status_published + TEMP B-TREE FOR LAST TERM | 1.63ms | 85 条匹配；页面排序有临时 B-TREE；影响小 |
| 日期范围（published_from/to） | count: SEARCH idx_articles_status covering；page: SEARCH idx_articles_status_published | 4.17ms | OR 回退无法用 publish_time_utc 索引；扫描随 total 线性；见 §5 拆分 count |
| q="申报"（2 字，LIKE 三列） | count: idx_articles_status；page: idx_articles_status_published | 6.82ms | count 扫 4,521 行；合成正文多含 申报 字样；实际分布不同 |
| q="人工智能"（4 字，仅 91 命中） | 同上；count 4,521 行；page 取前 20 | 34.06ms | count 占主要成本；磁盘/更大表下风险显著 |
| q="人工智能" + 日期范围 | 同上 | 22.08ms | 两重线性扫描；FTS5 候选 0.36–0.45ms（见下） |
| updated_desc | page: idx_articles_status_updated | 1.27ms | 顺序索引命中 |
| deadline_desc | page: idx_articles_status + TEMP B-TREE FOR ORDER BY；count: idx_articles_status covering | 4.73ms | 缺 (status, deadline...) 表达式索引；候选索引后 0.77ms |
| deadline_from/to 过滤 | page: idx_articles_status_published（顺序扫描过滤 deadline，无专门索引命中） | 4.68ms | 386 命中；候选 (status, deadline) 可缩小过滤但仍按 publish_time 排序 |
| status=all | count: SCAN articles USING COVERING INDEX idx_articles_deadline；page: SCAN articles + TEMP B-TREE | 4.26ms | 默认不用 all；不作为主门槛 |
| include_content=true | 同默认 page | 1.12ms | 多选 content；row_to_article 每行 json.loads(images)；无 raw_content |

### 3.6 news 其它查询与 FTS5 对比

| 查询 | 计划摘要 | 内存耗时 |
|---|---|---:|
| get_article（article_id 唯一索引） | SEARCH articles USING INDEX idx_articles_article_id (article_id=?) | 0.08ms |
| list_sources（50 来源） | SCAN a USING COVERING INDEX idx_articles_source_cover + 两个 CORRELATED SCALAR SUBQUERY（同一覆盖索引按 source 查找） | 1.78ms |
| stats | COUNT total：idx_articles_deadline covering；status GROUP BY：idx_articles_status covering；最新行：SCAN idx_articles_source_cover + TEMP B-TREE；COUNT DISTINCT source：SCAN idx_articles_source | 1.31ms（总） |
| crawl_jobs 默认列表（500 行） | SCAN crawl_jobs USING INDEX idx_crawl_jobs_created_at + TEMP B-TREE FOR LAST TERM OF ORDER BY | 0.07ms（500 行）；候选 (created_at DESC, id DESC) 后 0.00–0.01ms |
| crawl_jobs 按 status 列表 | SEARCH idx_crawl_jobs_status (status=?) + TEMP B-TREE FOR ORDER BY | 0.12ms |
| crawl_jobs COUNT | SCAN/SEARCH covering idx_crawl_jobs_created_at/status | 0.00–0.01ms |
| FTS5 trigram（news 表含 article_id/title/content，5,000 条） | join: SCAN f VIRTUAL TABLE INDEX 0:M3 + SEARCH a USING idx_articles_article_id + TEMP B-TREE FOR ORDER BY | 构建 0.307s；4 字 "人工智能" 0.45ms（100 命中）/count 0.36ms，LIKE 27.6–30.9ms；2 字 "申报"/"补贴" FTS 0 命中（LIKE 8.0/27.4ms）；"专精特新" count 0.30ms |

补充：FTS5 trigram 的 2 字查询返回 0 是 tokenizer 特性（trigram 只索引三字片段），不是相关性差异；任何 FTS 替换必须对 query 长度/特殊字符做回退与转义，并保持与 LIKE/instr 语义一致。

### 3.7 批写（10 条）内存测量

| 路径 | 内存测量 | 说明 |
|---|---:|---|
| insight save_analysis ×10 + 单次 commit（单事务） | 1.19–2.52ms（3 轮） | 含 tags 3 条/篇、extractions 10 条/篇、value_result、正文约 400 字、SAVEPOINT；未含真实磁盘 fsync、WAL、WP2 遥测写入 |
| insight save_analysis ×10，每篇 commit | 1.09–1.50ms（内存） | 内存 commit 极快，不能代表磁盘事务开销；验收必须用磁盘/WAL 样本 |
| news save_article ×10 + 单次 commit（单事务） | 1.28–1.55ms（首轮冷 17.63ms） | 含唯一索引、性能索引、content_hash 触发器；归档在提交后，不含归档 I/O |
| news save_article ×10，每篇 commit | 约 1.0–1.03ms（内存） | 仅对照；磁盘每篇提交/fsync 才是风险点 |

结论：内存中 10 条批写远低于 2s，但必须按验收环境（磁盘、WAL、busy_timeout、归档、真实 WP2 遥测写入）复测；单事务批写与逐篇提交要分开报告。

---

## 4. 代码级问题、重复开销与风险

> 行号基于 §0 快照；WP2 并行编辑可能改变行号。以下除特别注明均为只读代码证据或内存实测，不宣称生产已发生故障。

| ID | 位置 | 发现 | 证据/影响 | 等级 |
|---|---|---|---|---|
| I-01 | app/db.py:38,2457-2501,2588-2596 | 候选集上限 2,000，按时间截断而非全库命中；total 只统计候选集内；truncated 告知 | 5k 数据 "申报" 命中 4,517 但只取 2,000；泛词/常见词会漏结果；是产品语义和验收正确性问题，不只是性能 | P1（确认口径后修/文档化；不能静默改 API total 语义） |
| I-02 | app/db.py:1295-1309；2477-2489；1717-1736 | 同一请求重复 COUNT：列表 total+undated 两次；搜索候选+undated 两次；通知列表 total+unread 三次 | 5k 内存 search undated COUNT 18.8ms、候选 SQL 22.2ms；日期筛选或泛词下重复扫描明显；可合并条件聚合或复用 total 查询 | P1（先测再改，保持 total/undated 定义） |
| I-03 | app/db.py:1318-1323；app/main.py:1430-1462 | list_analyzed 先 COUNT 后总是执行 OFFSET 查询（未像 news 在 offset>=total 时空页短路）；relevance 排序固定拉最多 2,000 行再 Python 排序，offset+limit>2000 返回 422 | 5k 第 200 页 0.13ms（排序索引压力小），但超大 offset/大结果时浪费扫描；/v1/articles?sort=relevance 在 >2000 行时受限 | P2（偏移短路低风险；相关性排序牵涉产品/权限，需另行设计） |
| I-04 | app/search_semantic.py:306-339,350-370,517-528 | 每次请求重新 embed（:319）；SQL 取全部匹配 body+vector（:306-317）；Python 逐行 frombuffer+dot（:327-339）；默认每类 top-k=min(per_category, rerank_max_per_category)=3；hybrid 叠加完整关键词检索 | 5k 假 runtime 108ms（不含 embed/rerank）；带 body SQL 34.7ms vs 无 body 16.2ms；E/数据增长时线性；模型推理和 rerank 可能让 300ms 风险升高 | P1（改查询取列 + 缓存复用；ANN/外部向量库暂不默认） |
| I-05 | app/main.py:1425-1454；app/recommend.py:191-305 | 每次登录用户 /v1/articles 都 build_profile：偏好、收藏/历史 JOIN tags、搜索历史（含 JSON 解析）、点击文章批次查询；即使 sort=published_desc 也执行 | 500 收藏+500 历史+100 搜索记录时 10.32ms/次；并发 20 时挤占 CPU/SQLite；建议短 TTL 用户画像缓存或仅在 relevance 排序/推荐接口构建（注意 relevance/profile_reason 字段契约） | P1/P2（先做 auth-on 基准，再决定；缓存失效须绑定用户写操作） |
| I-06 | app/db.py:384-408 | 组合筛选/排序索引缺口：category/value_band/industry 与 _TIME_EXPR 排序不匹配；source_time 无 article_id 尾项 | 见 §3.2 前置/后置耗时；新增表达式索引对 5k 构建约 5–6ms/索引（内存），写放大需实测；必须复用 _TIME_EXPR 文本，禁止手抄表达式 | P1（高收益、低风险，逐条基准验证） |
| I-07 | app/db.py:1976-1997,2065-2142 | 关键词搜索用 instr(COALESCE(norm, py_norm(raw))) 全表候选；无 FTS5；py_norm UDF 对 null_norm 行逐行执行；2 字/泛词时候选封顶但扫描仍大 | 5k 候选 SQL 22ms；FTS5 可加速但 2 字无效、+31MB/5k 指标、需回退与等价测试 | P2（按门槛引入，不做无证据替换） |
| I-08 | app/db.py:1688-1737 | 通知每次 3 条查询；未读/总数按用户 JOIN 或 NOT IN；数据增长到十万通知后线性 | 2k 通知 <1ms；5k 当前非瓶颈；保留为容量观察项 | P3 |
| I-09 | app/db.py:1606-1645；app/recommend.py:397-431 | /v1/extractions 31k 抽取中 TEMP B-TREE（11.8ms）；/v1/todos 扫描全部 project_application deadline 抽取并逐行 json.loads（1.1ms） | 非核心验收指标，但随数据线性；可物化 deadline/按文章时间预筛 | P3（仅在基准显示超标时） |
| I-10 | app/db.py:507-553,568-588 | 只读部署降级只查表/列；_POST_MIGRATION_SQL 新索引不在 _missing_schema；CREATE VIRTUAL TABLE 不在 _SCHEMA_TABLES 正则 | 缺索引时服务可启动但查询静默退化；缺 FTS 表时相关代码需 fallback 或启动失败；必须补结构校验/迁移说明 | P1（迁移安全） |
| I-11 | app/telemetry.py（WP2 脏工作区；快照 22:13:25）:566-607,867-934,1156-1163 | budget_usage 对 llm_attempts 做全表 COUNT/SUM(cost)（每次 LLM 调用前可能触发）；collect_llm_stats 将 24h/720h 全部 attempts/stage_events SELECT * 到 Python 聚合 | 属 WP2 代码；5k 文章×多阶段会到数万行，全局 SUM 与 /v1/stats/llm 随历史增长；与 WP8 的"监控不能阻断业务"目标相关，建议 WP2/后续加汇总表或分页聚合（不改变本审计只读边界） | P2（跨 WP 协调，不归 WP8 擅自修改） |
| N-01 | news_api/db.py:221-236 | 时间过滤 OR 回退不能使用 publish_time_utc 索引；count/page 均按 status 扫描全部再过滤 | 5k 4.17ms；拆 count 1.10ms（见 §5）；大表上随 ok 总数线性 | P1（count 拆分 + 索引；page 再基准确定是否需改写） |
| N-02 | news_api/db.py:244-250,267-299 | q 为三列 LIKE '%...%'，count 必扫所有 status 行；越界 offset 已有短路 | 5k q4char count+page 34.06ms；q 加日期 22.08ms；磁盘/更大表会放大；FTS5 候选可用但对 2 字失效 | P1/P2（先测 5k 磁盘 P95；若超 300ms 上 FTS5+回退） |
| N-03 | news_api/db.py:253-263 | deadline_desc/asc 排序表达式无索引匹配，使用 TEMP B-TREE；deadline 过滤也无 (status,deadline) 支持 | baseline 4.73ms，候选表达式索引后 0.77ms；候选 DDL 必须与 NULLIF 表达式逐字一致 | P1（有查询证据的索引） |
| N-04 | news_api/jobs.py:264-299；news_crawler.py:126-131 | jobs 列表无 (created_at,id) 复合索引，用 created_at 单列索引 + TEMP B-TREE；默认 500 行 0.07ms | 小表低优先；数据增长/高频轮询时改善；候选索引实测 0.00–0.01ms | P3 |
| N-05 | news_crawler.py:104-109,142-164 | 单列 source/status/publish_time 与多列覆盖索引前缀重叠（source、status 明显）；先不删除，需审查所有查询+测试后评估写放大 | 索引越多批写/迁移越慢；只在有基线后清理；不要直接删 | P3（候选清理，禁止直接删） |
| N-06 | news_api/db.py:99-102,273-299；news_api/app.py:335-349 | page_size 校验 le=100、page>=1、offset>=total 短路已具备；q 通配符转义正确；列表不返回 raw_content；未发现 N+1 | 可保持；page 没有上限但 total 短路；极端 page 值需确认整数/Python 运算安全（当前安全） | 已确认/无需改 |
| C-01 | 两库列表/详情 | 分页 tie-breaker：insight TIME DESC + article_id DESC；news publish_time/updated_at/deadline + source,url；搜索类内 score/time/article_id；未发现翻页重复/漏行的排序缺项（但 OFFSET 深页在大数据集仍是线性） | 计划形状验证通过；仍需在基准中断言跨页无重复且全量排序可拼接 | 正确性基线 |
| C-02 | app/db.py:1324-1340,2154-2175,1606-1645 | 列表/详情未发现 N+1：tags 与 highlights 按 500 一批 IN；详情固定约 4 查询；每页 images json.loads 约 20 次、highlights 每个字段 json.loads；/v1/extractions 每行 value_json 解码 | 5k 列表无 highlights 0.4ms；attach_highlights 仅 include_highlights/高价值行触发；不建议为省 JSON 解码引入跨请求缓存（一致性风险） | 观察 |
| C-03 | app/search_semantic.py:341-348 | 语义模式 k=min(per_category, rerank_max_per_category)，默认 3；per_category=20 时每类实际最多返回 3 且 truncated 取决于此 | 属于现有产品行为/正确性契约，不是 DB 性能；WP9/WP8 基准必须按语义模式实际返回计数验收，不能在报告里把 per_category 当最终每类条数 | 需产品确认 |

---

## 5. 最小改造清单（按证据与优先级）

> 原则：只做有 EXPLAIN/基准证据的改动；保持现有响应 schema、排序 tie-breaker、过滤语义与权限边界；不改生产、不直接跑迁移；所有索引变更先备份副本验证并记录前后 EXPLAIN。

### P1-A（insight，低风险索引与查询）
1. **新增表达式复合索引**（加入 app/db.py 的 _POST_MIGRATION_SQL，复用 _TIME_EXPR 常量，保证与 _LIST_ORDERS 文本完全一致）：
   ```sql
   CREATE INDEX IF NOT EXISTS idx_analyzed_category_time
     ON analyzed_articles(category, COALESCE(NULLIF(published_at_utc, ''), published_at) DESC, article_id DESC);
   CREATE INDEX IF NOT EXISTS idx_analyzed_source_time_id
     ON analyzed_articles(source, COALESCE(NULLIF(published_at_utc, ''), published_at) DESC, article_id DESC);
   CREATE INDEX IF NOT EXISTS idx_analyzed_band_time
     ON analyzed_articles(value_band, COALESCE(NULLIF(published_at_utc, ''), published_at) DESC, article_id DESC);
   CREATE INDEX IF NOT EXISTS idx_analyzed_industry_time
     ON analyzed_articles(COALESCE(industry, ''), COALESCE(NULLIF(published_at_utc, ''), published_at) DESC, article_id DESC);
   ```
   - 证据：见 §3.2；5k 内存分类+日期 6.12→3.40ms，无 TEMP B-TREE；source 0.89→0.69ms；band 0.93→0.80ms；industry 0.40ms。
   - 风险：每条索引构建约 5–6ms（5k 内存）；生产写放大、迁移锁时间需在副本测；若保留旧 idx_analyzed_source_time，可先并存观察，不直接删除旧索引。
   - 迁移/回滚：先加入 _POST_MIGRATION_SQL 并在可写副本启动重跑；回滚 = DROP 新索引（或恢复备份 DB 副本/旧镜像）。注意 §I-10 只读部署检查。
2. **list_analyzed offset 短路**：在 COUNT 之后、SELECT 之前，若 offset >= total 直接 rows=[]（保持 tags 返回空/现有响应形状）；避免深 offset 空跑。需测试 offset==total、offset>total、limit 边界、total=0。
3. **可选合并 total+undated**：日期过滤时把两次 COUNT 改成一次 SELECT COUNT(*), SUM(CASE WHEN <date missing> THEN 1 ELSE 0 END) ...（或保留独立查询先用基准证明成本）；必须保持当前 total 仅计日期有效行的语义（undated 是排除行数，不是总数）。改前为搜索/列表加对比测试。
4. **只读结构校验修正**：若保留只读部署能力，扩展 _missing_schema/启动校验以检查新增必需索引；否则显式文档要求先可写迁移。此项与具体索引同批实施最安全。

### P1-B（insight，语义与每请求开销）
5. **语义 SQL 去掉全量 body**：search_semantic 的首个查询只取 article_id/元数据/e.vector/e.dim，不取 a.body；余弦 top-k 后仅对 selected IDs 批量取 body 再喂 rerank/score_article；保留 include_body 响应逻辑（未选中不返回）。同步调整 _ITEM_FIELDS 构造。证据：SQL 34.67→16.21ms（5k 内存），内存峰值下降；须用测试证明候选分数/排序与旧实现一致（body 只用于选中项评分/重排时等价）。若某条评分路径需要非选中 body 的全文信号，不能用截断假数据替代，需在选中项上保持完整逻辑。
6. **查询 embedding 缓存与模型版本键**：属于 WP7，但 WP8 基准/接口需对齐：cache key 至少含 embedding_model、预处理版本、query 原文（或规范化文本+版本）；TTL/容量与失败回退写入方案由 WP7 定义；缓存命中不改变结果/顺序；失效可回退重新 embed。本文不重复设计 WP7。
7. **构建画像按需/缓存**：为登录态 /v1/articles 增加基准场景（500 收藏/500 历史）；若 P95 超标，优先在仅 relevance 排序/推荐路径构建，或做用户键短 TTL 缓存并在收藏/历史/偏好写入时失效。注意：即使 published_desc 当前也会返回 relevance/profile_reason 字段，不能悄悄置空破坏契约；需要产品/契约确认后再做（或先缓存）。此项目标是消除重复 JOIN/JSON 解析，不是靠增加并发。
8. **不默认引入外部向量库/ANN**：5k 精确余弦在 DB+余弦约 0.1s；ANN 引入新依赖、备份一致性、召回评估成本。仅当真实模型后的语义 P95 或数据规模（E、d、过滤选择性）证明必要，另立运维/质量评估；先做 WP7 缓存 + 去 body + 过滤前置。

### P1-C（news）
9. **截止时间排序表达式索引**（加入 news_crawler.py 的 _PERFORMANCE_INDEX_SQL，使 required_indexes 自动覆盖；表达式与 query_articles.deadline_desc 文本一致）：
   ```sql
   CREATE INDEX IF NOT EXISTS idx_articles_status_deadline
     ON articles(status, (NULLIF(deadline, '') IS NULL), deadline DESC, source, url);
   ```
   - 证据：§3.6 deadline_desc 4.73ms→0.77ms（5k 内存），消除 TEMP B-TREE；需确认 deadline_asc 是否需要对应 ASC 索引或双向利用（SQLite 可反向扫描 ASC/DESC；上界表达式前缀含 IS NULL 时升序/降序行为需在 5k 基准验证，必要时加 ASC 版本并只保留证据支持的）。
   - 风险：仅对 deadline 非空/空混合数据有效；表达式索引大小/写放大需在副本测量。
10. **时间范围 count 拆分 + publish_time_utc 索引**：
    - 添加 CREATE INDEX IF NOT EXISTS idx_articles_status_utc ON articles(status, publish_time_utc);（_PERFORMANCE_INDEX_SQL）。
    - query_articles 的 COUNT 在现代段与历史回退段分别计数再相加（两段必须严格等价于原 OR 条件：现代 status=? AND publish_time_utc >= ? AND publish_time_utc <= ?；历史 status=? AND COALESCE(publish_time_utc,'')='' AND publish_time >= ? AND publish_time <= ?；边界保留原 _wall_bound_to_utc 输出，不改时区语义）。
    - 证据：§3.6 count 拆分 1.10ms vs 基线 4.17ms；现代 count 使用候选 covering (status,utc)。页面查询暂时保持原 SQL（按 status_published 顺序可提前 LIMIT；若基准显示窄日期窗口 page 变慢，再评估 UNION ALL 后排序并加对比测试）。
11. **news deadline_from/to 过滤优化（可选）**：若副本基准显示 deadline_filter 超 500ms，再加 (status, deadline) 或结合发布顺序做计划验证；5k 内存 4.68ms，不是当前必须。
12. **jobs 索引（可选低优先）**：CREATE INDEX IF NOT EXISTS idx_crawl_jobs_created_id ON crawl_jobs(created_at DESC, id DESC);（按证据 0.07→0.00ms；小表可延后）。
13. **不要直接删除单列索引**：source/status 与覆盖索引前缀可能重叠，但删除前需全量查询/EXPLAIN/回归与写放大评估；列为 P3 候选清理，不属于本次最小改造。

### P2（条件触发，需基准证据）
14. **FTS5 trigram + 回退**（news 先评估；insight 关键词同样可选）：
    - 触发条件：隔离磁盘+HTTP 基准中关键词全文检索 P95 > 300ms，或数据规模增长使线性 LIKE/instr 不可接受；先以 WP8 benchmark 的 q 场景证明。
    - 设计要点（不直接改）：独立 fts 表（包含 title、content/list_title 或 title_norm/body_norm，按目标库语义），article_id 关联；查询长度 ≥3 用 FTS5 MATCH（短语/转义），<3 或 FTS 不可用/解析失败回退原 LIKE/instr；保持过滤、排序、total 与评分逻辑不变，FTS 仅作为候选超集预筛；对词项/特殊字符（引号、%、_、空白、Unicode 大小写/空白归一）做等价测试；建表/回填/双写（触发器或事务内同步）与只读降级方案；内容变更/删除同步。
    - 成本：5k insight 内存 FTS 表 +31.4MB（约 +69%），build 0.31–0.48s；news 内存 build 0.31s；写入放大和迁移时间必须实测；不要把 FTS 数量/速度写成质量替代。
    - 中文分词备选：trigram 对 2 字无效；若 2 字查询占主导，评估 bigram shadow / 自定义分词前必须先有中文 query gold 集的 precision/recall 与延迟证据；不能直接用 unicode61 整串 token 替代子串语义。
15. **WP2 遥测聚合**：与 WP2 协调 budget_usage 全表 SUM / collect_llm_stats SELECT * 的规模问题（见 I-11）；WP8 可提供索引/基准数据但不改 WP2 文件；建议 5k 基准额外记录写入 WP2 事件后的批写耗时与 /v1/stats/llm P95。

---

## 6. 5,000 条隔离基准投影与验收设计

### 6.1 数据集与隔离
- 复用 WP1：固定 seed=20261230、count=5000、60 来源、6 时区、类别/行业/长短/HTML/重复/缺失字段；WP1 完成后以其确定性摘要（meta.database_digest）作为数据集版本。当前需补：embeddings（语义场景可用真实本地模型生成或在独立测试库注入固定向量，但质量评估必须用真实向量，不得用随机向量报告语义质量）；news schema 的数据集需转换/新增生成选项（保留同一 seed/分布与 article_id 派生规则，补 status/deadline/content_hash/publish_time_utc 等）。
- 隔离约束（沿用 WP0/WP1 并固化到基准脚本）：
  - 只写临时目录/仓库 .local 下（禁止 data/data_live/backups/.env）；运行前后校验目标路径；不复制生产 DB；若需生产规模参考只用 SQLite backup API 生成脱敏副本（WP8 不执行）。
  - HTTP 只允许回环 127.0.0.1/localhost/::1 且端口 18000–29999；剔除 HTTP(S)_PROXY/API keys/LLM/NEWS/INSIGHT secrets；固定 SEARCH_MODE=keyword 做基线，语义模式单独用受控本地模型环境（明确模型版本、冷/热、GPU/CPU）。
  - 基准报告只保存聚合指标、机器规格、seed/digest、命令；不保存文章正文、真实 URL query、用户信息或 headers。
  - 每轮记录机器 CPU/RAM/OS/Python/SQLite 版本、journal_mode、busy_timeout、WAL 大小、数据集行数/digest、冷/热缓存状态；结果 JSON+Markdown 双份。
- 当前 WP1 benchmark_api 的补口（不改变其已有测试断言前提下扩展）：
  - 场景加入 semantic（或单独 benchmark_semantic，记录 fallback/模型版本）、search 2 字与 4 字分项、category+source+date 组合、deadline sort、updated sort、登录态/收藏/历史/搜索接口、错误路径（422/404/401）。
  - 增加 --auth/隔离用户 fixture 验证用户隔离；登录接口并发单列（20 并发，假账号/临时 DB，不记录密码）。
  - 增加 correctness 断言（见 6.3）与每 scenario 最小样本数（例如每场景 ≥100 次成功请求或按 P95 置信需要至少 200 次，由验收负责人确定；当前 400 总量下 detail/search 仅 60–70 次，不足稳健 P95）。
  - 固定 warmup 与并发模型：单次 20 并发；列表 30 分钟稳态、混合 2 小时由 WP11 调度执行并记录时间序列（RSS/FD/连接/错误率随窗口变化）。

### 6.2 验收指标与当前投影（PDF 表 5/表 6 对应）

> 下表的"当前投影"仅为 §3 的 5,000 条内存值，**不是**磁盘/HTTP/并发验收结论；所有目标按 WP0 matrix SPEC-16/18-23，PDF 数值需最终由验收负责人复核。

| 指标（PDF/计划） | 目标 | 精确场景/口径 | 当前 5,000 条内存投影 | 风险与待办 |
|---|---|---|---|---|
| DB 列表分页 | P95 ≤200ms | insight /v1/articles 默认 published_desc（insight 无 status 过滤）limit=20 offset=0；news status=ok published_desc limit=20；含 HTTP/DB 则另列 API 口径 | insight 0.42ms；news 0.90ms（DB-only） | 需磁盘+HTTP 正式跑；news 列表每行 json.loads(images) 应计入 |
| DB 详情 | P95 ≤100ms | GET /v1/articles/{id}，分别 insight/news，DB-only 与 API 分列 | insight 0.11ms；news 0.08ms | 详情返回正文/HTML 的 JSON 大小和序列化成本在 HTTP 层未测 |
| 多条件筛选排序 | P95 ≤500ms | category+date、source+date、value_score_desc、value_band；news source+time、date_range、deadline_sort/filter、updated_desc；固定 20 条/页 | 5k 内存：insight 分类日期 6.12ms（新索引 3.40ms）；news date 4.17ms、deadline 4.73ms（新索引 0.77ms） | 需覆盖过滤组合最坏选择性；索引前后对照；写放大检查 |
| 全文检索 | P95 ≤300ms | 关键词模式两库，固定 query corpus（2 字、4 字、专有词、无结果、特殊字符），记录每 query 的 P95/命中数/truncated；语义模式单列并明确是否纳入"全文检索" | insight 关键词 25–72ms（截断 2,000 候选）；news q 2 字 6.82ms、4 字 34.06ms（假 runtime 语义 108ms 不含模型） | 磁盘/WAL/20 并发下重测；FTS 仅条件触发；真实 embed/rerank 必测；确认全文口径 |
| 10 条批写 | ≤2s | 隔离库事务内 10 篇：insight save_analysis(commit=False)×10 + commit；news save_article(commit=False)×10 + commit；至少 20 轮 P95/错误率；分别报告含/不含 WP2 遥测与归档 | 内存 1.2–2.5ms（insight）/1.3–1.6ms（news）；不含磁盘 fsync、WAL、归档 | 必须磁盘文件库复测；索引增加后复测；单篇提交对照；失败回滚/幂等验证 |
| 第 10 页 | P95 ≤500ms | limit=20 offset=180（page 10），两库默认排序；同时测 page1/page10/deep 以观察 offset 线性 | insight 0.41ms；news 0.78ms（DB-only 内存） | 正式磁盘/HTTP；深页/大 offset 另报不作为第 10 页替代 |
| 核心查询扫描行数/返回行数 | ≤10（PDF 表 5 原文；定义待确认） | 建议口径：核心点查/默认列表/第 10 页的索引访问行数 ÷ 返回行数；例：detail 1/1=1；page1 20/20=1；page10 200/20=10。范围筛选需单列实际比例，不能与点查混报 | 内存计划：详情 1/1；默认列表 page1 1；page10 10（恰好边界）；news 默认 page1 1、page10 10 | 本机 SQLite 未启用 stmt_scanstatus/Python 未暴露；正式基准需用支持 scanstatus 的 SQLite CLI/扩展或用 EXPLAIN+范围计数同口径，并在报告写明。若把任意过滤查询都套 ≤10，不现实，必须先向验收负责人确认条款 |
| API 20 并发（PDF 表 6） | 登录平均 ≤3s；公告列表 20 并发持续 30 分钟平均 ≤1s；详情 20 并发平均 ≤1s；全文检索 20 并发平均 ≤1s；错误率 <0.1% | 隔离环境，固定时长/请求混合，回环端口；auth-on 使用临时假用户/固定口令（不记录 secret）；记录平均/P95/错误/连接/RSS | 未运行；内存单请求均远低于目标 | 必须 WP11/隔离环境跑；当前 benchmark_api 只做单轮 400 请求、未含登录/30 分钟/2 小时 |
| 混合稳定性（PDF 表 6） | 20 并发持续 2 小时：内存无持续增长、无连接泄漏、错误率不随时间上升，数据无错乱 | 混合列表/详情/搜索/筛选用例 + 资源采样 | 未运行 | WP11；需把手动/调度作业、SQLite busy、WAL checkpoint 纳入 |
| 结果正确性 | 与基线一致 | total/filter/排序/分页 tie-breaker/权限隔离/搜索截断/详情一致性 | 见 6.3 断言设计 | 必须在磁盘+HTTP 基准同批执行；不能只看延迟 |

### 6.3 结果正确性校验清单（必须随基准运行）
1. **分页一致性**：默认 + 每个筛选场景取 page 1..N（含 page10 和末页）拼接的 ID 序列 = 全量同排序快照（小规模/有限候选）的 ID 序列；每页无重复 ID、无漏行；total 与全量 COUNT 相等；undated_excluded 与独立 SQL 一致；page_size 边界 1/20/100/200 与 offset=0/total/total+1；insight relevance 排序的 offset+limit>2000 返回 422 行为覆盖。
2. **排序 tie-breaker**：构造同发布时间/同分数/同 deadline 的行，验证 article_id（insight）或 source,url（news）稳定；切换 page 不抖动；NULL 时间在 asc/desc 下的位置符合现有 SQL 语义。
3. **列表/详情一致性**：同一 article_id 在列表与详情的 title/source/url/publish_time/category/value 字段一致；列表不含 body/raw_content（默认）、详情含 body/body_html；news 列表不返回 raw_content；images JSON 解析/归一结果一致。
4. **过滤语义**：insight category/source/industry/value_band/min_relevance/tag/date 与 news status/source/date/deadline/q 以及组合筛选；混时区（published_at vs utc）边界；项目申报（无 publish_time，有 deadline）不被 publish_from/to 误命中；空列表筛选（category=""、多选）语义保持。
5. **搜索正确性**：同一 corpus 上关键词搜索与旧实现/基线结果集合、组内顺序、分组计数、total、truncated、undated_excluded 一致；若引入 FTS5，≥3 字命中集合与 instr/LIKE 等价（验证超集不改变最终 score/has_signal），<3 字走回退，引号/%/_/空白/大小写/全角字符测试；空查询 422/空结果形状一致；语义模式覆盖 fallback keyword、无 embedding、模型不可用、dim 不匹配、rerank 失败、hybrid 关键词并集去重；语义 per_category/top-k 行为确认。
6. **权限/用户隔离**：创建两个临时用户，互相不可读/改对方收藏、历史、搜索历史、点击归因；匿名只读边界；admin 路由非管理员 403；搜索自动留痕只写当前用户；基准中不输出用户名/口令/令牌；确认 20 并发不同用户不会串数据。
7. **写入正确性与幂等**：10 条批写后逐条读取验证 tags/extractions/value 关联、content_length/content_hash 同步；重复批写幂等（同 article_id upsert、tag/extract 替换）；单条异常只回滚该篇（savepoint）；news content_hash 触发器在内容变化但未同步时清 NULL；归档只在提交后发生；写入期间并发读不返回半成品。
8. **契约回归**：现有 tests/test_search.py、test_search_api.py、test_search_semantic.py、test_search_history_api.py、tests/test_api.py 及 news api_smoke/regression 全量通过；响应键名/错误 envelope 不变（WP9 的契约工作另管）。

### 6.4 建议命令与产出（尚未执行，需获授权）
- WP1 生成与 HTTP 基准（在 E:\news-insight，隔离临时/ .local 目录；不要连接生产）：
  ```bash
  .\.venv\Scripts\python.exe tools\generate_perf_dataset.py --out-dir .local\perf-eval --seed 20261230 --count 5000 --force
  .\.venv\Scripts\python.exe tools\benchmark_api.py --out-dir .local\bench --rows 5000 --seed 20261230 --concurrency 20 --warmup 30 --requests-total 400 --port 28021
  ```
  语义/权限/30 分钟/2 小时/写批建议新增隔离基准入口（例如 tools/benchmark_db.py 与 benchmark_api.py 扩展），本轮只设计不改代码；测试放在 tests/tools 并纳入 pytest。
- 正式验收需要保存：JSON+Markdown 报告、EXPLAIN QUERY PLAN 前后文本、每场景 P50/P95/P99/错误率、数据集 seed/digest、机器信息、并发时间序列走势、迁移前后索引清单；报告不得包含正文/URL query/用户信息。

---

## 7. 迁移、回滚与测试门禁

### 7.1 insight
- 纯索引变更：建议追加到 _POST_MIGRATION_SQL；init_db 每次启动 executescript IF NOT EXISTS；无 schema 版本递增时需新增"必需索引"检查（见 I-10/§5.4），否则只读部署缺索引静默降级。测试需覆盖：
  - 新建库具备全部索引；
  - 旧库（缺新索引）可写启动后补齐；
  - 只读库缺索引时的明确行为（失败或明确告警，不能静默）；
  - 升级前后数据/查询结果一致。
- FTS5 若实施：需要新表/同步机制/回填/只读 fallback/功能开关；必须作为独立迁移，先在副本验证回填时间和库体积（按 5k 估算 +31MB）；回滚优先开关关闭+回退旧查询，旧库副本回滚需确认写入兼容；禁止生产直接覆盖 DB 文件。
- 备份：使用 SQLite backup API 对运行库备份（不直接复制活动 WAL 文件）；本次未执行。迁移前在备份副本用 EXPLAIN 验证新索引被命中、在旧代码+新库副本上跑回归（确认旧代码不依赖被删除对象；本方案不删索引/表，仅加索引或可选 FTS）。
- 回滚：索引可 DROP（先确认无查询依赖/性能回退可接受）或恢复备份副本/旧镜像；FTS 功能通过配置关闭；代码回滚需保留向前兼容数据结构。

### 7.2 news
- 新增索引加入 _PERFORMANCE_INDEX_SQL；_migrate_schema 的 required_indexes 自动从该元组推导（news_crawler.py:845-846），可在 user_version=12 的旧库上触发补齐；测试覆盖 required_indexes 缺失检测、只读库迁移失败/提示、索引创建期间锁。
- 时间 count 拆分必须保留旧 OR 的边界、时区换算与 NULL/空串语义；需要新增 SQL/语义对比测试（新旧实现同库随机样本结果逐行相等），先上线代码再评估是否切换页面查询；回滚可恢复旧 COUNT 实现（保持索引无害）。
- FTS5 若实施与 insight 相同门禁；news 的 LIKE 语义（ASCII 大小写不敏感、%/_ 转义）需在 FTS fallback/等价测试中覆盖。
- 写入路径不改事务边界；归档在 commit 后；若为 FTS 增加同步，必须明确是否与主事务同提交，失败时回退/重建流程。

### 7.3 回归/性能门禁
- 先运行现有全量测试（E:\news 的 api_smoke/regression；news-insight 的 pytest 及 WP2 新增测试），不把测试数量当唯一证明；再跑新增 benchmark 正确性，最后跑隔离 20 并发与写批。
- 对每个新增索引：记录创建前/后 EXPLAIN、库文件大小、批量写耗时、迁移时间；超过预算则回退该索引。
- 性能验收失败处理：关闭 FTS/不改排序策略、回退到旧查询路径，保留基准报告；不得以增加并发掩盖单请求慢点。

---

## 8. 待确认/未解决问题
1. **PDF 表 5 "核心查询索引扫描行数/返回行数≤10" 的精确定义**：对象范围（默认列表/详情/所有筛选/全文？）、分子分母口径（逻辑行/物理页/EXPLAIN 估计、LIMIT 提前终止如何计），需要验收负责人确认；本机 Python SQLite 未编译 scanstatus/dbstat，需在正式环境选定测量方式。当前报告给出可复现的计划与边界比值，不把任意过滤查询套用该阈值。
2. **"全文检索"是否包含语义检索**：PDF/矩阵将其列为一个指标；当前系统默认 search_mode=semantic、关键词/语义/hybrid 三种模式成本不同，需产品/验收确认；若包含，必须提供本地模型可用环境的 20 并发与冷/热测量，并明确 rerank 是否计入。
3. **WP1 最终交付与 news 数据**：核验时 task-1 仍进行中，生成器只有 insight schema、无 embeddings/perf 产物；需完成 WP1 并约定是否扩展生成器或新增 news 转换器，固定 seed/digest 后再冻结基准。
4. **WP2 并发变更**：app/db.py 在审计开始时刻刚改动、app/telemetry.py 在审计中再次改动（哈希见 §0）；本报告引用行号/表结构须在 WP2 完成后复核；I-11 属 WP2 范围，需与 WP2 负责人协调，不能直接修改。
5. **WP3 依赖**：E:\news 的 WP3 尚未实施（本审计未见 run ledger/outbox/调度变更），WP8 计划依赖 WP3 的增量/freshness 目标；本报告可先落地 DB/search 改造，但端到端 freshness/重放验收需 WP3 完成后另测。
6. **生产 SQLite 能力**：未验证生产镜像/容器的 SQLite 是否启用 FTS5、版本与只读挂载状态；任何 FTS/索引迁移必须在隔离副本和目标镜像版本上验证后另行审批。
7. **权限与缓存**：登录态 benchmark 需临时用户 fixture 且不泄漏口令；build_profile 缓存/语义 embedding 缓存涉及用户数据与失效语义，需与 WP7/WP9/隐私要求一起评审，不在本次只读审计中实现。
8. **索引写放大**：本报告只测内存构建；生产迁移锁时间、DB 体积增长、WAL checkpoint、每篇写入放大需在备份副本/隔离盘复测后决定是否合并部分索引（如只保留收益最高的 category_time/deadline/status_utc）。

---

## 附录 A：证据文件与定位
- 关键代码：E:\news-insight\app\db.py（schema 46-342；迁移/连接 507-613；list 1230-1341；search 1906-2604；写入 696-875）；app\search.py（评分/归一 103-314）；app\search_semantic.py（过滤/查询/embed/dot/rerank 127-530）；app\main.py（列表/搜索/详情/通知/作业 1391-2005）；app\recommend.py（画像/候选 191-431）；app\accounts.py（收藏/历史/搜索历史 329-520）；app\telemetry.py（WP2 快照 566-607,867-934）；tools\generate_perf_dataset.py、tools\benchmark_api.py。
- E:\news：news_crawler.py（schema/索引 64-164；迁移 830-1033；save_article 3260-3408）；news_api\db.py（191-419）；news_api\app.py（333-369,533-559）；news_api\jobs.py（143-299）。
- 本轮所有耗时/行数为内存测量与只读代码推导，报告未保存原始输出文件；复现需按 §6.4 在授权后运行隔离基准。


