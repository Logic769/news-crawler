# WP8 news 侧实现报告（deadline/UTC 索引、COUNT 拆分与 5000 条隔离基准）

> 审查修复（task-25，M1 source+时间 COUNT 回退等）：见 `docs/implementation-reports/wp8-news-fix-report.md`。最终索引为 6 条（新增 2 条 source 前缀部分索引），基准场景与数字以修复报告为准。

- 对应任务：Timeline tree=tree-beec32e3d5753222 / task-19；计划 WP8（P1-C 9/10/12）。
- 完成时间：2026-12-30 23:25–23:45 +08:00。
- 仓库：`E:\news`；开始时 HEAD `ab3f4fd`（feat/site-adapters），工作区含既有未提交 WP3/文档/脚本等改动。本次未提交、未 push、未 stash/reset/clean，未触碰 `E:\news-insight`、生产 `E:\newsdocker\v3`、生产 DB、`.env`；未新增外部依赖。
- 范围：仅 news 侧查询索引、`query_articles` 时间范围 COUNT 拆分、回归测试与隔离基准脚本。

## 1. 修改文件

| 文件 | 变更 |
| --- | --- |
| `news_crawler.py` | `_PERFORMANCE_INDEX_SQL` 新增 4 条 WP8 索引；required_indexes 自动覆盖 |
| `news_api/db.py` | `query_articles` 时间范围 COUNT 拆为现代/历史两段，页面查询/排序/分页/响应不变 |
| `regression/test_wp8_query_performance.py` | 新增 13 条 WP8 回归测试（索引/迁移/等价性/边界/计划/分页） |
| `regression/test_wp3_migration.py` | v13 迁移测试补充 WP8 索引存在断言 |
| `scripts/wp8_bench.py` | 新增不依赖外部包的隔离基准脚本（固定 seed、临时 DB、只输出聚合指标/EXPLAIN） |
| `docs/implementation-reports/wp8-news-report.md` | 本报告 |

既有未提交改动均保留；基准 JSON 产物只写入被忽略的 `.local/wp8-bench-result.json`，不进入仓库跟踪。

## 2. 实现细节

### 2.1 索引（`news_crawler.py::_PERFORMANCE_INDEX_SQL`）

```sql
CREATE INDEX IF NOT EXISTS idx_articles_status_deadline
  ON articles(status, (NULLIF(deadline, '') IS NULL), deadline DESC, source, url);
CREATE INDEX IF NOT EXISTS idx_articles_status_deadline_asc
  ON articles(status, (NULLIF(deadline, '') IS NULL), deadline ASC, source, url);
CREATE INDEX IF NOT EXISTS idx_articles_status_utc
  ON articles(status, publish_time_utc) WHERE publish_time_utc IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_articles_status_utc_legacy
  ON articles(status, publish_time, publish_time_utc)
  WHERE COALESCE(publish_time_utc, '') = '';
```

- deadline 表达式与 `query_articles` 的 `ORDER BY` 逐字一致；ASC 版本为证据支持的新增项：同一 DESC 索引反向扫描无法同时满足 `NULLIF(deadline,'') IS NULL` 前缀与 source/url 升序 tie-breaker，临时验证 deadline_asc 仍走 TEMP B-TREE，故加 ASC 对应索引。
- UTC 索引初版按审计候选建为全量 `(status, publish_time_utc)`，首次基准发现 SQLite 在纯 status 关键词 COUNT 上误选更宽索引（q 从 14.7ms 退化到 32.4ms），且历史段用 `COALESCE` 无法命中索引会扫描现代行（时间范围 COUNT 10.25→15.35ms）。改为两个部分索引并在查询中显式写匹配条件后：关键词 COUNT 回到 `idx_articles_status`，现代段命中 `idx_articles_status_utc` covering，历史段命中 `idx_articles_status_utc_legacy` covering，不再线性回表。
- 未提高 `SCHEMA_VERSION`（保持 13）：仅索引 DDL 变更，`required_indexes` 由 `_PERFORMANCE_INDEX_SQL` 自动推导；`init_db` 早退条件会发现缺失并补建，user_version=13 的库缺索引也会恢复，v12 老库升级同样补建，重复启动幂等。
- 可选 P3 `idx_crawl_jobs_created_id` 未加入：audit 测得 500 行 jobs 列表 0.07ms，当前非瓶颈；避免无必要的写放大，留待后续容量证据触发。

### 2.2 `query_articles` 时间范围 COUNT 拆分（`news_api/db.py`）

- 无 `published_from/published_to`：仍走单条 `COUNT(*)`（复用 status/source/deadline/q 静态过滤）。
- 有时间边界：现代段 `publish_time_utc IS NOT NULL` + `>= from_utc` / `<= to_utc`；历史段按原 OR 条件精确展开：
  - 同时有上下界：`COALESCE(publish_time_utc,'') = '' AND publish_time >= ? AND (publish_time_utc = '' OR publish_time <= ?)`；
  - 仅下界：`COALESCE(publish_time_utc,'') = '' AND publish_time >= ?`；
  - 仅上界：`COALESCE(publish_time_utc,'') = '' AND publish_time_utc IS NULL AND publish_time <= ?`。
- 保留原 OR 语义的全部边界（包括历史/空串差异）：仅上界时 `publish_time_utc = ''` 满足 `'' <= 非空上界`，归现代段且不重复计数；同时有上下界时 `''` 行只受墙钟下界约束；NULL UTC 仍受墙钟上下界约束。测试用改造前 OR SQL 作参照逐组合比对 total 与有序结果。
- 页面查询 SQL、ORDER BY（含 source/url tie-breaker）、`LIMIT/OFFSET`、offset>=total 空页短路、响应 schema 均未改变；仅 COUNT 路径拆分。

## 3. 隔离基准结果

- 脚本：`scripts/wp8_bench.py`；命令：`E:\news\.venv\Scripts\python.exe -X utf8 scripts/wp8_bench.py --iterations 100 --warmup 10 --write-rounds 20`（测试/基准前清除全部大小写代理变量）。
- 隔离：`tempfile.TemporaryDirectory`；仅合成数据（seed=20261230、5000 条、50 来源、6 时区、180 天、status ok=4510/old=240/no_content=250），不读取生产库/真实数据；脚本断言临时目录不在 `data/data_live/backups/E:\news-insight/E:\newsdocker` 下；输出不含正文/标题。
- 数据集 digest：`077701a5e80a73b3229a787a9f50759ed517eb8f719ec86f7665185a07629cbc`。
- 环境：Windows-11-10.0.26300-SP0、16 CPU、Python 3.14.11、SQLite 3.50.4、WAL、busy_timeout=30000ms、disk file + 热缓存（每场景 10 次 warmup + 100 次计时）。
- DB 大小：6,352,896 → 7,139,328 bytes（+786,432 B，约 +12.4%）；5000 条上新建 4 条索引总耗时 43.55ms（deadline 13.69 / deadline_asc 12.00 / utc 9.91 / utc_legacy 7.87ms），仅临时副本测量，不代表生产锁时间。

### 3.1 DB-only 延迟（median / p95，ms）

| 场景 | 优化前 median | 优化前 p95 | 优化后 median | 优化后 p95 | 中位变化 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 默认列表 page1 | 2.8836 | 3.7087 | 2.8833 | 3.6326 | 1.00× |
| 第 10 页 page10 | 2.7557 | 3.2564 | 2.8153 | 3.5215 | 1.02× |
| 详情 | 1.6735 | 2.1089 | 1.7169 | 2.1294 | 1.03× |
| source 过滤 + published_desc | 4.0914 | 4.8316 | 3.8279 | 4.3685 | 0.94× |
| updated_desc 排序 | 2.9727 | 3.8424 | 2.7839 | 3.3503 | 0.94× |
| deadline_desc 排序 | 11.0835 | 12.5908 | 2.8203 | 3.3050 | 0.25× |
| deadline_asc 排序 | 11.0192 | 11.7783 | 2.7277 | 3.3521 | 0.25× |
| deadline 范围过滤 + deadline_desc | 18.0358 | 20.6108 | 3.9466 | 4.8790 | 0.22× |
| 关键词 q=人工智能（4 字） | 14.6790 | 15.4242 | 14.7905 | 15.9781 | 1.01× |
| 关键词 q=申报（2 字） | 12.1735 | 13.6043 | 12.4726 | 15.6618 | 1.02× |
| 时间范围过滤 page1 | 14.1499 | 17.8152 | 8.2756 | 9.2065 | 0.58× |
| 时间范围 COUNT-only | 9.6185 | 10.3668 | 1.7849 | 2.3199 | 0.19× |

- 正确性：所有场景优化前后 total 与有序结果摘要一致；时间范围 total 基线/拆分/query_articles 均为 1527。
- 关键词 q 保持原速（仍为线性 LIKE，约 12–15ms，5k 磁盘热缓存）；未触发 P2 FTS5 门槛（300ms），故不引入 FTS5。

### 3.2 10 条批写（10 行/事务，warmup 2 轮 + 计时 20 轮；ms）

| 指标 | 优化前 | 优化后 |
| --- | ---: | ---: |
| median | 4.3330 | 4.9620 |
| p95 | 6.2212 | 5.7428 |
| mean | 4.8451 | 5.3820 |

均远低于 2s 门槛；新索引带来约 15% 中位写耗时上升与约 12% 库体积增长，需在 WP11 的备份副本/真实写入负载中复测写放大。

### 3.3 EXPLAIN QUERY PLAN 前后（关键场景）

| 场景 | 优化前 | 优化后 |
| --- | --- | --- |
| 默认列表 count | `SEARCH articles USING COVERING INDEX idx_articles_status (status=?)` | 同左 |
| 默认列表 page1/page10 | `SEARCH articles USING INDEX idx_articles_status_published (status=?)` | 同左 |
| 详情 | `SEARCH articles USING COVERING INDEX idx_articles_article_id (article_id=?)` | 同左 |
| updated_desc page | `SEARCH articles USING INDEX idx_articles_status_updated (status=?)` | 同左 |
| deadline_desc page | `SEARCH articles USING INDEX idx_articles_status (status=?)` + `USE TEMP B-TREE FOR ORDER BY` | `SEARCH articles USING INDEX idx_articles_status_deadline (status=?)`，无 TEMP B-TREE |
| deadline_asc page | `SEARCH articles USING INDEX idx_articles_status (status=?)` + `USE TEMP B-TREE FOR ORDER BY` | `SEARCH articles USING INDEX idx_articles_status_deadline_asc (status=?)`，无 TEMP B-TREE |
| deadline 范围过滤 + deadline_desc | `idx_articles_status` + TEMP B-TREE | `idx_articles_status_deadline`，无 TEMP B-TREE |
| 时间范围 COUNT（旧 OR） | `SEARCH articles USING INDEX idx_articles_status (status=?)` | 旧 SQL 在新区索引下为 `MULTI-INDEX OR`（应用已不执行） |
| 时间范围 COUNT（新拆分现代段） | — | `SEARCH articles USING COVERING INDEX idx_articles_status_utc (status=? AND publish_time_utc>? AND publish_time_utc<?)` |
| 时间范围 COUNT（新拆分历史段） | — | `SEARCH articles USING COVERING INDEX idx_articles_status_utc_legacy (status=? AND publish_time>?)` |
| 关键词 q count | `SEARCH articles USING INDEX idx_articles_status (status=?)` | 同左（未被新索引误选） |
| 关键词 q page | `idx_articles_status_published` | 同左 |
| 时间范围过滤 page（未改 OR 页面 SQL） | `idx_articles_status_published` | 同左（总耗时下降主要来自 COUNT 拆分） |

## 4. 回归测试

- 新增 `regression/test_wp8_query_performance.py`（13 条）覆盖：
  - 新库索引存在及表达式文本、v13/user_version=13 缺索引重建、v12→v13 升级补建、重复初始化幂等；
  - 索引/部分索引命中与无 TEMP B-TREE（deadline desc/asc、现代/历史 COUNT、关键词 COUNT 不被 UTC 索引误选）；
  - 时间范围 COUNT 与原 OR 条件严格等价（无界/仅下界/仅上界/双界、status/source/deadline/q 组合、默认时区 Shanghai/UTC 差异、NULL 与空串 UTC、仅上界空串不重复计数）；
  - deadline asc/desc 排序、过滤组合、空值/空串后置、source/url tie-breaker、分页无重复/无遗漏、offset 越界空页 meta 不变；
  - published_desc/published_asc/updated_desc 稳定分页 tie-breaker。
- 更新 `regression/test_wp3_migration.py` 的 v13 迁移断言，覆盖 4 条 WP8 索引。
- 所有命令均在清除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY`（大小写）后使用 `E:\news\.venv\Scripts\python.exe` 执行：

| 命令 | 实际结果 |
| --- | --- |
| `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 596 tests in 24.664s`，`OK (skipped=1)`（原 583 + 新增 13） |
| `python -X utf8 smoke_test.py` | `SMOKE TEST PASSED` |
| `python -X utf8 api_smoke.py` | `API SMOKE TEST PASSED` |
| `python -m compileall -q news_crawler.py url_extract.py smoke_fixture.py backfill_raw_content.py smoke_test.py verify_live_news.py api.py api_smoke.py news_api gne regression scripts` | exit 0 |
| `python -m ruff check .` | `All checks passed!` |
| `python -m mypy` | `Success: no issues found in 80 source files` |

## 5. 安全、数据迁移与回滚

- 安全/边界：未访问生产 DB/容器/`.env`/`E:\news-insight`；未回显密钥、真实配置或正文；基准只写系统临时目录与被忽略的 `.local`，报告与输出只有聚合指标/计划/合成数据摘要。
- 迁移影响：仅新增索引 DDL，不重写/删除业务数据；`init_db` 在既有 `BEGIN IMMEDIATE` 事务内建索引，`required_indexes` 早退校验自动包含新索引；旧库升级与重复启动已测。新建索引会增加 12.4% 库体积与约 15% 中位批写耗时（5000 条合成磁盘副本）。
- 回滚：回退 `query_articles` 与新索引常量即可恢复旧 SQL；临时可 `DROP INDEX` 4 条新索引（旧 SQL 仍正确，索引无破坏性），优先 forward-fix；无需 schema 版本回退，旧代码/旧镜像可读写新库。

## 6. 未完成项 / 需关注

1. FTS5 关键词检索仍按 P2 条件触发：本次 5k 磁盘基准 q P95 约 15–16ms，远低于 300ms 门槛，未引入 FTS5/外部依赖。
2. 可选 P3 `idx_crawl_jobs_created_id` 未加入（jobs 500 行非瓶颈，控制写放大）。
3. 本次为单进程热缓存 DB-only 隔离基准，未测 HTTP/并发/冷缓存/生产副本；最终 P95/20 并发与写放大需由 WP11 在备份副本/隔离环境复验。
4. 保留了历史空串 UTC 在上界比较中的既有语义（严格等价原 OR 条件），未在本次顺手修正；若未来要统一 `''` 与 NULL 语义，应单独做数据清洗与兼容评估。
5. 页面查询时间过滤仍为原 OR SQL（未改为 UNION/排序重写）；本轮仅按证据拆分 COUNT，避免改变分页排序计划。
