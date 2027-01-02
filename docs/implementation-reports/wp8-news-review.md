# WP8 news 侧独立只读审查报告

- 审查任务：Timeline tree=tree-beec32e3d5753222 / task-24（共享任务已认领并完成）。
- 审查对象：`E:\news` 当前工作区（HEAD `ab3f4fd` 之上含 WP3/文档等既有未提交改动；本审查按 WP8 范围隔离阅读，不评价 WP3）。
- 审查时间：2026-12-30 23:40–23:48 +08:00。
- 边界声明：全程只读代码/文档/差异；未修改代码、配置、生产库、容器或提交；唯一写入为本报告。所有实验使用 `tempfile.TemporaryDirectory()` 创建的临时 SQLite 文件，未读取生产 DB/真实数据，未回显正文、真实配置或密钥。
- 参考依据：计划 `docs/superpowers/plans/2026-12-30-llm-cost-system-optimization.md` WP8；审计 `docs/implementation-reports/wp8-db-search-audit.md` §5 P1-C/§6；实现报告 `docs/implementation-reports/wp8-news-report.md`；`regression/test_wp8_query_performance.py`、`scripts/wp8_bench.py`、`news_crawler.py`、`news_api/db.py` 及当前 diff。

## 结论

**CHANGES REQUIRED（1 项 Must，另有多项 Should/剩余风险）。**

核心实现（4 条索引、v13 迁移补建/幂等、COUNT 拆分严格等价、分页/tie-breaker/offset 越界、隔离基准脚本、全部门禁）经独立复现通过；但发现一个未被实现报告覆盖的性能回退：**`source` 与 `published_from/published_to` 组合查询的 COUNT 拆分会让 SQLite 弃用高选择性的 source 索引，改走新 UTC 范围索引并回表，随数据规模线性放大**。5k 合成库上该组合 COUNT 由约 0.04ms 升至约 15ms（端到端 3.8→17ms，部分边界 5.1→26.6ms）；20k 合成库上现代段 COUNT 达约 84ms（旧路径约 0.08ms）。5k 绝对耗时仍低于 500ms 门槛，但在更大数据集上会持续增长并可能突破 P95 目标，且实现报告的基准场景未覆盖该组合。

## 1. 实际执行的门禁与结果

所有命令均在先清除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 全部大小写变量后执行（PowerShell 环境存在大小写重复项，已循环清除并经子进程 `os.environ` 复核；只保留无关的 `NODE_USE_ENV_PROXY` 标志位，无代理地址）。使用 `E:\news\.venv\Scripts\python.exe`（Python 3.14.11，SQLite 3.50.4）。

| 检查 | 实际命令 | 真实结果 |
| --- | --- | --- |
| 编译 | `python -X utf8 -m compileall -q news_crawler.py url_extract.py smoke_fixture.py backfill_raw_content.py smoke_test.py verify_live_news.py api.py api_smoke.py news_api gne regression scripts` | exit 0 |
| 全量单测 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 599 tests in 27.562s`，`OK (skipped=1)`，exit 0（报告时点 596；审查时点并行工作区已有新增测试，故为 599） |
| WP8 定向单测 | `python -X utf8 -m unittest regression.test_wp8_query_performance -v` | `Ran 13 tests in 0.812s`，`OK`，exit 0 |
| 离线冒烟 | `python -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| API 冒烟 | `python -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| Ruff | `python -m ruff check .` | `All checks passed!`，exit 0 |
| Mypy | `python -m mypy --no-incremental` | `Success: no issues found in 80 source files`，exit 0 |

说明：`api_smoke.py`/测试日志中的预期异常栈和临时路径属于测试自身负向用例输出，已检查不含正文、密钥或真实配置。

## 2. COUNT/page 等价性独立复现

独立编写临时脚本（不写工作区文件），在 `init_db` 创建的临时库中注入 **581 行**混合数据：含现代 UTC 行、`publish_time_utc` 为 `NULL`/`''`/`'   '`/合法值、`publish_time` 为 `NULL`/`''`/合法值、4 个时区、多种 status/deadline、特殊字符关键词；随后对改造前 OR SQL（逐字复现原 COUNT/页面条件与排序）与当前 `query_articles` 逐项比较 total、total_pages、has_next 与有序结果 ID。

- 覆盖矩阵：3 个默认时区（Asia/Shanghai、UTC、America/New_York）× 6×6 上/下界组合（含 `None`、边界秒、非法日期串、远端年份）× status（None/ok/old/all）× source（None/s0/s1）以及随机 800 组 q/deadline/status/source/order/page/page_size 组合。
- 结果：**checks=1232，mismatches=0，paging_bad=[]，EQUIVALENCE_PASS**。
- 边界样本计数：`utc_null=44`、`utc_empty=42`、`utc_blank=39`、`pt_null=32`、`pt_empty=39`，全部参与比对。
- 额外验证：所有 5 种排序（published_desc/asc、updated_desc、deadline_desc/asc）在 4 组时间范围组合下逐页拼接与参考全量一致（无重复/遗漏）；offset 越界返回空页且 meta（total/total_pages/has_next/page）与参考一致。
- 结论：在当前实现语义下，现代 UTC 段 + 历史 NULL/空串段的拆分与原 OR 严格等价，包含 `published_to` 仅上界时空串 UTC 自动命中、双界时仅受墙钟下界约束等边界；未发现参数顺序/重复计数错误。

## 3. EXPLAIN QUERY PLAN 独立证据

在独立 3,000 行临时库（含 NULL/空串 UTC 历史行）上用当前 schema 执行实际 SQL，得到：

| 查询 | 实际计划（摘要） |
| --- | --- |
| 默认 COUNT | `SEARCH articles USING COVERING INDEX idx_articles_status (status=?)` |
| 默认分页 page10 | `SEARCH articles USING INDEX idx_articles_status_published (status=?)` |
| deadline_desc 分页 | `SEARCH articles USING INDEX idx_articles_status_deadline (status=?)`，无 TEMP B-TREE |
| deadline_asc 分页 | `SEARCH articles USING INDEX idx_articles_status_deadline_asc (status=?)`，无 TEMP B-TREE |
| deadline 范围过滤 + deadline_desc | `SEARCH articles USING INDEX idx_articles_status_deadline (status=?)`，无 TEMP B-TREE |
| 现代段时间 COUNT | `SEARCH articles USING COVERING INDEX idx_articles_status_utc (status=? AND publish_time_utc>? AND publish_time_utc<?)` |
| 历史段 COUNT（双界/仅下界/仅上界） | 均命中 `COVERING INDEX idx_articles_status_utc_legacy`（范围约束分别为 `publish_time>?` / `publish_time<?`） |
| 关键词 COUNT | `SEARCH articles USING INDEX idx_articles_status (status=?)`（未被 UTC 索引误选） |
| 原 OR 时间过滤分页面 | `SEARCH articles USING INDEX idx_articles_status_published (status=?)`，页面计划未变 |
| 无 status 的现代段 COUNT | `SEARCH articles USING COVERING INDEX idx_articles_publish_time_utc (publish_time_utc>? AND publish_time_utc<?)` |
| `status=? AND source=?` + 现代段 COUNT | **`SEARCH articles USING INDEX idx_articles_status_utc (status=? AND publish_time_utc>? AND publish_time_utc<?)`（非覆盖，需回表过滤 source）** |

迁移/结构独立检查：临时库包含 4 条新索引；删除 `idx_articles_status_deadline_asc` 后重新 `init_db` 自动补建且 `user_version` 保持 13；再次打开幂等保持 4 条索引。

## 4. 隔离基准脚本复核

- 代码审查：`scripts/wp8_bench.py` 使用 `tempfile.TemporaryDirectory(prefix='wp8-news-bench-')`；`_assert_isolated_path` 拒绝 `data/`、`data_live/`、`backups/`、`E:/news-insight`、`E:/newsdocker`；固定 seed 20261230、5000 行合成数据（50 来源/6 时区/180 天），不读取生产库；只输出聚合统计、explain 与摘要 digest，不输出标题/正文；`save_article(commit=False, emit_outbox=False)` 不触发归档，写入仅落在临时 DB。
- 实际以较小参数复跑：`python -X utf8 scripts/wp8_bench.py --iterations 5 --warmup 2 --write-rounds 2`，exit 0。
- 复核值：seed=20261230、rows=5000、dataset_sha256 前缀 `077701a5e80a`（与报告一致）；DB 大小 `6352896 -> 7139328` bytes（+12.4%）；journal_mode=wal、busy_timeout=30000；correctness 12 个场景全部 total/ordered digest 相等；时间范围 count baseline/optimized/query_total = `1527/1527/1527`；输出中未出现合成标题/合成正文原文。
- 小样本复跑中位数与报告趋势一致（如 deadline_asc 12.2→2.7ms、time_range_count 10.7→1.9ms、time_range_page 14.6→9.6ms、deadline 范围过滤 23.1→4.1ms）。未在本审查中重跑完整 100 次迭代的正式基准，故报告中的完整 P95 数值仍以原报告为准。

## 5. Must（阻塞）

### M1. 修复 `source` + 时间范围组合的 COUNT 计划回退，并补齐基准/回归覆盖

**现象（独立实验，临时库、同一 5,000 行 seed=20261230 合成数据）：** 以去掉 4 条新索引的库 + 改造前 OR COUNT（`wp8_bench._baseline_query_articles`）为基线，对比加入新索引后的当前 `query_articles`：

| 场景（status=ok，page_size=20） | 优化前中位 ms | 优化后中位 ms | 倍数 | total 一致 |
| --- | ---: | ---: | ---: | --- |
| source + 宽时间范围 (2026-03-01~08-01) | 3.799 | 16.951 | 4.46× | 40/40 |
| source + 窄时间范围 (05-01~05-05) | 4.931 | 6.163 | 1.25× | 2/2 |
| source + 仅 published_from (03-01) | 4.258 | 16.737 | 3.93× | 40/40 |
| source + 仅 published_to (05-01) | 5.096 | 26.624 | 5.22× | 73/73 |
| source（无时间过滤，对照） | 4.510 | 3.767 | 0.84× | 85/85 |
| q + 时间范围 | 16.296 | 17.596 | 1.08× | 549/549 |
| source + q + 时间范围 | 4.569 | 14.118 | 3.09× | 9/9 |
| deadline + 时间范围 | 15.077 | 16.789 | 1.11× | 220/220 |
| status=all + 时间范围 | 41.935 | 38.170 | 0.91× | 1705/1705 |
| status 不传 + 时间范围 | 42.903 | 36.995 | 0.86× | 1705/1705 |
| 仅时间范围（无 source） | 10.554 | 2.905 | 0.28× | 2307/2307 |

**根因定位（5k 分解）：** 页面 SQL 未变且计划仍为 `idx_articles_status_published`（page 0.198→0.186ms）；历史段命中 `idx_articles_status_utc_legacy`（0.005ms）；退化全部来自现代段 COUNT：旧 OR COUNT 选 `idx_articles_source_content_hash (source=?)`（0.035ms），新现代段查询因 `publish_time_utc IS NOT NULL AND >= AND <=` 被规划器选中 `idx_articles_status_utc (status=? AND publish_time_utc>? AND ...)`，该索引不含 source 且非覆盖，导致对时间范围内的所有现代行回表再过滤 source。

**规模验证：** 将同一合成数据重复 4 倍至 20,000 行（临时库、复用连接），`source + 宽时间范围` 的现代段 COUNT：基线路径约 **0.08ms**，当前实现约 **84.0ms**（约 1000×），且随命中时间范围的行数线性增长；5k→20k 约 5.5×。5k 绝对耗时仍远低于 WP8 的 500ms 筛选 P95 门槛，但该组合是 `/v1/articles` 支持的常见筛选，按当前增长趋势在更大的生产库上可能突破目标。

**要求：**
1. 修正 source + 时间范围组合的执行计划/查询路径（可选方向：仅在指定 source 时保留原 OR COUNT 以利用 source 索引；或为 UTC 索引增加可覆盖 source 的尾列/建立 source 感知的部分索引并通过 EXPLAIN 验证；不要只靠扩大测试数据掩盖）。
2. 修改后用 EXPLAIN 证明 source + 时间范围不再对时间范围内全部现代行回表；在 `wp8_bench.py` 增加 source+time（宽/窄、仅 from/仅 to、source+q+time）场景并断言前后 total/有序结果一致，同时补充对应回归测试。
3. 重新运行完整门禁与基准，更新实现报告；在此之前不建议将 WP8 news 侧标记完成/PASS。

## 6. Should（建议改进，不单独阻塞）

1. **基准场景覆盖**：当前 `wp8_bench.py` 的场景只包含“source 无时间”“时间无 source”“q 无 source”等；建议加入第 5 节列出的组合，以及 `deadline + time`、`status=all + time`，避免再次遗漏组合退化。基准目前只对比各场景第 1 页与 total（页面级逐页等价由回归测试覆盖），可考虑补充跨页摘要校验。
2. **注释版本号一致性**：`news_crawler.py` 新索引注释写 `v14`，但 `SCHEMA_VERSION` 仍为 13（报告说明刻意不升版）。建议改为“WP8/索引 DDL（无 schema 版本变更）”或统一版本描述，避免后续维护误判迁移版本。
3. **旧 SQLite 兼容门槛**：表达式索引与部分索引分别要求 SQLite ≥3.9 / ≥3.8；本次只在 SQLite 3.50.4 实测。建议在文档/CI 明确最低 SQLite 版本（或增加最低版本验证），尤其是镜像基础镜像可能代入旧版 libsqlite3 的场景。
4. **生产规模迁移与写放大**：报告已注明 +12.4% 库体积、批写约 +15% 中位耗时仅为 5k 临时库；真实库备份副本迁移锁时间、磁盘 I/O、WAL 增长与 20 并发验收仍需在 WP11 复测，不能以本次内存/临时库数据替代。
5. **报告数据时点**：实现报告记录全量单测 596 条，本次审查为 599 条（工作区并行新增测试导致差异，非 WP8 缺陷）；建议最终报告附精确命令与工作区快照时间/提交或 diff 摘要，便于复现。

## 7. 已确认无问题的部分

- `news_crawler.py::_PERFORMANCE_INDEX_SQL` 4 条 WP8 索引与 `query_articles` ORDER BY 表达式逐字一致；`required_indexes` 自动推导包含 4 条索引；v13 库缺索引重建、普通升级路径与重复启动幂等均实测通过。
- `query_articles` 的 COUNT 拆分严格等价原 OR，覆盖 NULL/空串/空白 UTC、仅上界空串语义、跨时区边界、status/source/q/deadline 组合；页面 SQL、ORDER BY tie-breaker、LIMIT/OFFSET、offset≥total 短路与响应 meta/schema 未被 WP8 改变（WP3 新增字段属于工作区并行改动，不在 WP8 范围）。
- 新索引未误伤关键词 COUNT（仍用 `idx_articles_status`）和默认列表/详情计划；deadline 升/降序均消除 TEMP B-TREE。
- `scripts/wp8_bench.py` 隔离路径检查、固定 seed、无正文输出、无生产路径依赖成立；小参数复跑通过且关键摘要与报告一致。
- 全部门禁实际通过（compileall、599 tests/OK(skipped=1)、13 条 WP8 定向测试、smoke、api_smoke、ruff、mypy）。

## 8. 剩余风险汇总

- **M1 未修复前**：source + 时间范围过滤在大表上的 COUNT 耗时会线性放大；5k 仍达标，但无法据此证明更大规模/生产副本 P95 达标。
- 页面查询时间过滤仍保留原 OR SQL（实现报告已说明）；本轮未做页面 UNION/排序重写，未发现页面计划退化，但若后续改写需重新做逐页等价与计划验证。
- 历史空串 UTC 的既有上界语义被刻意保留（等价原 OR），若未来统一清洗语义需单独迁移/兼容评估。
- 仅单进程热缓存临时库 DB-only 测量；HTTP/20 并发/冷缓存/真实写入负载与旧镜像回滚演练未在本审查范围完成。
