# WP8 news 审查修复报告（task-25：M1 source+时间 COUNT 回退修复）

- 对应任务：Timeline tree=tree-beec32e3d5753222 / task-25；审查报告：`docs/implementation-reports/wp8-news-review.md`。
- 目标：修复 M1（source+时间范围 COUNT 计划回退），补齐基准/回归覆盖，并处理 Should（注释版本号、旧 SQLite 兼容说明、报告更新）。
- 范围：仅 `E:\news`；未触碰 `E:\news-insight`、生产 `E:\newsdocker\v3`、生产 DB、`.env`；未执行 commit/push/stash/reset/clean；未新增依赖。
- 快照：HEAD 仍为 `ab3f4fd`（feat/site-adapters），工作区包含既有 WP3/文档等未提交改动与本次 WP8 修改；修正报告对应最终门禁运行时间 2026-12-30 23:52–00:00 +08:00。

## 1. 修改文件

| 文件 | 本次变更 |
| --- | --- |
| `news_crawler.py` | `_PERFORMANCE_INDEX_SQL` 新增 2 条 source 感知部分索引；删除 `v14` 注释，统一为“WP8（索引 DDL，无 schema 版本变更）”，与 `SCHEMA_VERSION=13` 对齐 |
| `news_api/db.py` | source+时间继续走现代/历史两段拆分并命中 source 前缀部分索引；无 source 但带 q/deadline+时间时保留原 OR COUNT 并显式 `INDEXED BY idx_articles_status`，避免新时间索引随机回表导致退化 |
| `regression/test_wp8_query_performance.py` | 新增 source+time 等价性/边界、source/post-time 索引计划与 q/deadline+time 等价性测试；WP8 用例 13→15 条；索引断言扩展到 6 条 |
| `regression/test_wp3_migration.py` | v13 迁移索引断言补充 2 条 source 索引 |
| `scripts/wp8_bench.py` | 增加 source+time（宽/窄/仅 from/仅 to/status=all）、source no-time、source+q+time、q+time（含无 status）、deadline+time、status=all/无 status+time 场景与对应 EXPLAIN；输出仍只含聚合指标/计划/摘要 |
| `docs/implementation-reports/wp8-news-fix-report.md` | 本报告 |
| `docs/implementation-reports/wp8-news-report.md` | 顶部补充审查修复索引说明并指向本报告 |

## 2. M1 修复实现

### 2.1 新增 source 感知部分索引

```sql
CREATE INDEX IF NOT EXISTS idx_articles_source_utc_status
  ON articles(source, publish_time_utc, status)
  WHERE publish_time_utc IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_articles_source_legacy_utc_status
  ON articles(source, publish_time, status, publish_time_utc)
  WHERE COALESCE(publish_time_utc, '') = '';
```

- 列顺序刻意采用 `source` 首列、时间第二列、`status` 尾列（而非 `status, source, time`）：这样 `source` 过滤无论 `status` 是 `ok`、`all` 还是未传，都能直接定位该来源再走时间范围；`status` 作覆盖列过滤，不改变结果集。
- 现代段 COUNT（`publish_time_utc IS NOT NULL` + from/to）命中 `idx_articles_source_utc_status` covering；历史段 COUNT（`COALESCE(publish_time_utc,'')=''` + 墙钟范围）命中 `idx_articles_source_legacy_utc_status` covering；source+q+time 的现代段同样命中 source 索引（非 covering，仅对该来源行回表判定 LIKE）。
- `SCHEMA_VERSION` 仍保持 13：仅新增索引 DDL，`required_indexes` 自动推导包含全部 6 条 WP8 索引；缺索引重建、v12 库升级与重复启动幂等已由回归测试覆盖。
- 未采用“source 时直接退回原 OR COUNT”作为最终方案：复测发现当前含新索引的库上原 OR COUNT 仍可能被规划器引到新时间索引（source+q+time 4.5→16.9ms）；source 前缀索引 + 拆分可稳定命中且 source+q+time 恢复至 4.61ms。

### 2.2 无 source 的 q/deadline + 时间组合

- 现象：全局 `idx_articles_status_utc` 按 UTC 索引顺序回表，q（三列 LIKE）或 deadline 过滤需要取行内字段；宽时间范围下随机回表慢于原 OR COUNT 按 `idx_articles_status` 的 rowid 顺序扫描（q+time 14.0→17.4ms、deadline+time 15.0→16.7ms）。
- 修复：`query_articles` 在 `time_where and not source and (q or deadline_from or deadline_to)` 时保留原 OR COUNT 语义，并显式 `FROM articles INDEXED BY idx_articles_status`（`idx_articles_status` 由 `SCHEMA_SQL` 始终创建）；其余时间范围仍走现代/历史两段拆分。
- 结果集严格等价（同一 WHERE/参数、仅指定索引），回归包含 source 无、status ok/all/None 下的 q+time、deadline+time 与混合条件对照原 OR 参照实现。

## 3. 修复后隔离基准（固定 seed=20261230、5000 条合成数据）

- 命令：`E:\news\.venv\Scripts\python.exe -X utf8 scripts/wp8_bench.py --iterations 100 --warmup 10 --write-rounds 20`（执行前清除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 全部大小写变量）。
- 与环境：临时目录 SQLite 文件，合成数据（ok=4510、old=240、no_content=250），dataset SHA-256 `077701a5e80a73b3229a787a9f50759ed517eb8f719ec86f7665185a07629cbc`；Windows-11-10.0.26300-SP0、16 CPU、Python 3.14.11、SQLite 3.50.4、WAL、busy_timeout=30000ms；每场景 10 warmup + 100 次计时；输出未包含合成标题/正文。
- 正确性：新增后共 24 个 correctness 条目（23 个列表/计数场景 + detail）全部 total/有序摘要一致，时间范围 total 基线/拆分/query_total 均为 1527。

### 3.1 source/时间/关键词组合（median / p95，ms；同一轮 baseline→optimized）

| 场景 | 修复前（baseline）median / p95 | 修复后 median / p95 | 中位变化 | total |
| --- | --- | --- | --- | ---: |
| source+宽时间 03-01~08-01 | 3.9051 / 4.6778 | 3.4546 / 4.4635 | 0.88× | 40 |
| source+窄时间 05-01~05-05 | 4.5285 / 5.2136 | 4.2631 / 4.9266 | 0.94× | 2 |
| source+仅 published_from | 3.8325 / 4.4307 | 3.0492 / 3.5237 | 0.80× | 40 |
| source+仅 published_to | 4.4264 / 5.3954 | 3.5648 / 4.3072 | 0.81× | 73 |
| source（无时间） | 4.0870 / 4.7381 | 3.7591 / 4.2119 | 0.92× | 85 |
| source+status=all+时间 | 4.4708 / 5.7201 | 3.5442 / 4.3948 | 0.79× | 50 |
| source+q+时间 | 4.7317 / 5.4089 | 4.6143 / 5.0610 | 0.98× | 13 |
| q+时间（status=ok） | 14.0299 / 15.1733 | 14.2863 / 15.6271 | 1.02× | 77 |
| q+时间（未传 status） | 57.5680 / 68.7076 | 40.6164 / 46.3386 | 0.71× | 87 |
| deadline+时间 | 14.9751 / 16.6194 | 15.0387 / 16.8507 | 1.00× | 220 |
| status=all+时间 | 41.5514 / 53.6958 | 37.7285 / 46.3514 | 0.91× | 1705 |
| 未传 status+时间 | 48.4989 / 60.8406 | 46.2105 / 63.6103 | 0.95× | 1705 |

其余回归确认场景：default 列表 2.8182→2.7999ms（0.99×）、第 10 页 2.9520→2.8310ms（0.96×）、详情 2.1383→2.2455ms（1.05×）、source 过滤 4.0344→3.8601ms（0.96×）、updated_desc 2.8399→2.7868ms（0.98×）、deadline_desc 11.6144→2.8782ms（0.25×）、deadline_asc 11.4954→3.2076ms（0.28×）、deadline 过滤+排序 18.5133→3.7139ms（0.20×）、关键词 q=人工智能 14.9520→14.8155ms（0.99×）、q=申报 11.8574→12.1254ms（1.02×）、时间范围过滤 page1 14.5740→8.4654ms（0.58×）、时间范围 COUNT-only 17.4139→3.0382ms（0.17×）。

注：不同运行轮次宿主机负载导致绝对毫秒有波动（例如 time_range_count baseline 在多次运行中出现 9.7–17.4ms、optimized 1.8–3.0ms；source 组合各轮趋势稳定），上表为最终 100 次迭代同轮并排结果，关注同轮前后比值；所有场景均远低于 500ms 筛选目标。

### 3.2 EXPLAIN QUERY PLAN（关键修复证据）

| 查询 | 修复前/基线 | 修复后 |
| --- | --- | --- |
| source+time 现代段 COUNT | `SEARCH articles USING INDEX idx_articles_source_content_hash (source=?)` | `SEARCH articles USING COVERING INDEX idx_articles_source_utc_status (source=? AND publish_time_utc>? AND publish_time_utc<?)` |
| source+time 历史段 COUNT | `SEARCH articles USING INDEX idx_articles_status_published (status=? AND publish_time>?)` | `SEARCH articles USING COVERING INDEX idx_articles_source_legacy_utc_status (source=? AND publish_time>?)` |
| source+q+time 现代段 COUNT | `idx_articles_source_content_hash (source=?)` | `SEARCH articles USING INDEX idx_articles_source_utc_status (source=? AND publish_time_utc>? AND publish_time_utc<?)` |
| source+time 页面查询 | `idx_articles_status_published` + `TEMP B-TREE FOR LAST TERM OF ORDER BY` | 同左（页面 SQL 未改，分页排序计划不变） |
| q+time COUNT（有 q 且无 source） | 旧 OR 路径 `idx_articles_status` | `SEARCH articles USING INDEX idx_articles_status (status=?)`（显式 INDEXED BY，rowid 顺序） |
| deadline+time COUNT（无 source） | 旧 OR 路径 `idx_articles_status` | `SEARCH articles USING INDEX idx_articles_status (status=?)` |
| 无 source 时间范围现代段 COUNT | — | `SEARCH articles USING COVERING INDEX idx_articles_status_utc (status=? AND publish_time_utc>? AND publish_time_utc<?)` |
| 无 source 时间范围历史段 COUNT | — | `SEARCH articles USING COVERING INDEX idx_articles_status_utc_legacy (status=? AND publish_time>?)` |
| 关键词 q COUNT（无时间） | `idx_articles_status (status=?)` | 同左（未被 UTC 索引误选） |

全部 source+时间 COUNT 不再对时间范围内所有来源的现代行回表；source+q+time 也只扫描该来源行。

### 3.3 DB 体积与写放大（6 条 WP8 索引）

- 临时 5000 条库体积：baseline `6,352,896` bytes → optimized `7,335,936` bytes（+983,040 B，约 +15.5%；原 4 索引版本 +12.4%，source 两条索引额外约 +3.0%）。
- 索引构建总耗时（临时副本 5000 条）：`60.7308ms`（source_utc_status 10.6462 / source_legacy 7.5311 / deadline 13.5511 / deadline_asc 11.3408 / status_utc 9.9943 / status_utc_legacy 7.5528）；仅临时副本测量，不宣称生产迁移锁时间。
- 10 条批写（warmup 2 轮 + 计时 20 轮）：baseline median 5.6130ms / p95 6.8083ms；optimized median 6.5053ms / p95 8.6177ms（median +15.9%、p95 +26.6%，仍远低于 2s；不同轮次绝对值有波动，需在 WP11 备份副本/真实写入负载复测）。

## 4. 回归与门禁（最终代码）

所有命令均先清除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 全部大小写变量，并使用 `E:\news\.venv\Scripts\python.exe`：

| 命令 | 真实结果 |
| --- | --- |
| `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 601 tests in 22.188s`，`OK (skipped=1)`，exit 0（审查时点 599 + 本次新增 2 条 WP8 测试） |
| `python -X utf8 -m unittest regression.test_wp8_query_performance regression.test_wp3_migration` | `Ran 23 tests in 1.712s`，`OK`（WP8 15 条 + WP3 migration 8 条） |
| `python -X utf8 smoke_test.py` | `SMOKE TEST PASSED` |
| `python -X utf8 api_smoke.py` | `API SMOKE TEST PASSED` |
| `python -m compileall -q news_crawler.py url_extract.py smoke_fixture.py backfill_raw_content.py smoke_test.py verify_live_news.py api.py api_smoke.py news_api gne regression scripts` | exit 0 |
| `python -m ruff check .` | `All checks passed!` |
| `python -m mypy --no-incremental` | `Success: no issues found in 80 source files` |

新增/强化测试覆盖：
- source+时间等价矩阵：`s_zh/s_utc/proj` × 无界/仅 from/仅 to/双界/同秒边界 × `status=ok/all/None`，以及 source+q+时间（`标题`、`人工智能`），逐项对比改造前 OR 参照的 total/有序结果；
- 无 source 的 q/deadline+时间组合：`status=ok/all/None` × 仅 from/仅 to/双界 × q/ deadline/混合条件，覆盖显式 `idx_articles_status` 路径与边界；
- EXPLAIN 断言：`idx_articles_source_utc_status`、`idx_articles_source_legacy_utc_status` 分别命中现代/历史与 source+q 计数，且 source 现代计数不落入 `idx_articles_status_utc`；旧 6 条索引存在/缺失重建/v12 升级/幂等/无 TEMP B-TREE 断言保持；
- 基准 24 个 correctness 场景全部 total 与有序结果摘要一致，覆盖 source+time 宽/窄/from/to、source no-time、source+status all+time、source+q+time、q+time 有无 status、deadline+time、status all/None+time。

## 5. Should 项处理

1. **注释版本号**：`news_crawler.py` 中 WP8 索引注释已删除 `v14`，统一写“WP8（索引 DDL，无 schema 版本变更）”，与 `SCHEMA_VERSION=13` 及早退逻辑一致；grep 已确认 `.py` 中无 `v14` 残留。
2. **旧 SQLite 最低版本**：表达式索引要求 SQLite ≥3.9、部分索引 ≥3.8，因此本实现（含 `(NULLIF(deadline, '') IS NULL)` 表达式索引 + 部分索引）最低需 **SQLite ≥3.9**；本次仅在 SQLite 3.50.4 实测，**未在旧版本/旧基础镜像 libsqlite3 上验证**。上线前需确认目标镜像的 libsqlite3 ≥3.9，或增加最低版本 CI 验证；低于 3.9 时建索引/迁移会失败，需作为前置约束。
3. **基准场景覆盖**：已在 `scripts/wp8_bench.py` 增加审查指出的全部组合及跨页之外的总数/有序摘要断言；页面级逐页等价继续由回归测试覆盖。
4. **生产规模迁移与写放大**：+15.5% 库体积与批写中位约 +15.9% 仅来自 5k 临时库；真实库备份副本迁移锁时间、WAL 增长、磁盘 I/O、20 并发及回滚演练仍需 WP11 复测。
5. **报告时点**：本报告记录最终门禁 601 tests / 22.188s（当前工作区并行新增测试后的快照；审查报告时点为 599）；原始实现报告保留为第一版记录，本报告为审查修复后最终数据。

## 6. 回滚与剩余风险

- 回滚：回退 `news_api/db.py` 分支并移除 2 条 source 索引（或仅 DROP 新索引）即可恢复原实现；新增索引均为 `IF NOT EXISTS`、无数据改写，旧代码读写新库兼容。
- 剩余风险：仅单进程热缓存临时库 DB-only 基准；生产规模/HTTP/20 并发/冷缓存/旧 SQLite 版本未验证；历史空串 UTC 既有上界语义继续按等价保留；页面时间过滤仍保留原 OR SQL 与既有 TEMP B-TREE（未改排序语义）。
