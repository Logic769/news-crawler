# WP8 news 审查修复复核（addendum）

- 对应任务：Timeline tree=tree-beec32e3d5753222 / task-30；被复核实现：task-25（`docs/implementation-reports/wp8-news-fix-report.md`）；原审查：`docs/implementation-reports/wp8-news-review.md`；原实现报告：`docs/implementation-reports/wp8-news-report.md`。
- 复核时间：2026-12-31 00:03–00:09 +08:00。
- 边界声明：全程只读代码/文档/差异；未修改代码、配置、生产库、容器或提交；唯一写入为本 addendum。所有实验使用 `tempfile.TemporaryDirectory()` 的临时 SQLite 文件，仅使用合成数据，未读取生产 DB/真实数据，未回显正文、真实配置或密钥。
- 结论：**PASS**（原审查 M1“source+时间范围 COUNT 计划回退”已修复；扩展复核未发现新的阻塞问题；全部门禁通过）。残余风险见 §6。

## 1. 实际执行门禁（清全部大小写代理变量）

先循环清除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 所有大小写项，并经子进程 `os.environ` 复核仅剩无关的 `NODE_USE_ENV_PROXY` 标志；使用 `E:\news\.venv\Scripts\python.exe`（Python 3.14.11、SQLite 3.50.4）。

| 检查 | 实际命令/结果 |
| --- | --- |
| 编译 | `python -X utf8 -m compileall -q news_crawler.py url_extract.py smoke_fixture.py backfill_raw_content.py smoke_test.py verify_live_news.py api.py api_smoke.py news_api gne regression scripts` → exit 0 |
| 全量单测 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` → `Ran 601 tests in 19.524s`，`OK (skipped=1)`，exit 0（满足任务要求 ≥601） |
| 定向迁移/性能测试 | `python -X utf8 -m unittest regression.test_wp8_query_performance regression.test_wp3_migration` → `Ran 23 tests in 1.685s`，`OK`，exit 0（WP8 15 + WP3 migration 8） |
| 冒烟 | `python -X utf8 smoke_test.py` → `SMOKE TEST PASSED`，exit 0 |
| API 冒烟 | `python -X utf8 api_smoke.py` → `API SMOKE TEST PASSED`，exit 0 |
| Ruff | `python -m ruff check .` → `All checks passed!`，exit 0 |
| Mypy | `python -m mypy --no-incremental` → `Success: no issues found in 80 source files`，exit 0 |

## 2. 独立等价性复现（含 source+time / q、deadline+time 等组合）

在临时库注入 681 行混合边界数据：现代 UTC、`publish_time_utc` 为 NULL/空串/空白/合法值、`publish_time` 为 NULL/空串/合法值、4 时区、多 status/deadline、特殊字符关键词；以原 OR SQL（逐字复现旧 COUNT/页面条件与排序）为参照，对比当前 `query_articles` 的 total、meta 与有序结果 ID。

- 定向矩阵：source ∈ {None, s0, s1} × 默认时区 ∈ {Asia/Shanghai, UTC} × 6×6 上/下界（含 None、边界秒、非法日期串、远端年份）× status ∈ {None, ok, old, all} × q/deadline 组合 × 5 种排序 × 多页。
- 随机矩阵：900 组随机 q/deadline/status/source/时间边界/排序/分页/时区组合。
- 逐页拼接：source ∈ {None, s0} × {无附加, q, deadline} × 4 组时间范围 × 5 种排序，逐页结果与参照全量一致。
- 结果：**rows=681，checks=1764，mismatches=0，paging_bad=[]，EQUIVALENCE_PASS**。
- 确认：`source+时间` 走 source 部分索引的新拆分路径仍与原 OR 严格等价；无 source 的 `q+时间`/`deadline+时间` 走 `INDEXED BY idx_articles_status` 的原 OR COUNT 亦严格等价；`status=all/None`、NULL/空串/空白 UTC、仅上界空串语义均一致。

## 3. 独立 EXPLAIN 与性能复现（5k 临时合成库，seed=20261230）

数据由 `scripts/wp8_bench.py::generate_rows(20261230, 5000)` 生成（50 来源、6 时区、180 天、ok=4510/old=240/no_content=250）。对比三种库：
- `base`：移除全部 6 条 WP8 新索引 + 改造前 OR COUNT（`wp8_bench._baseline_query_articles`），代表原实现基线；
- `prefix_4idx`：仅保留原 4 条 WP8 索引（移除 2 条 source 索引）并运行当前代码，用于独立复现原审查 M1 的 source+时间回退路径；
- `fixed`：当前完整 6 条 WP8 索引 + 当前 `query_articles`。

### 3.1 EXPLAIN QUERY PLAN（独立临时库）

| 查询 | 实际计划（fixed，摘要） | 对比 |
| --- | --- | --- |
| source 现代段 COUNT | `SEARCH articles USING COVERING INDEX idx_articles_source_utc_status (source=? AND publish_time_utc>? AND publish_time_utc<?)` | `prefix_4idx` 为 `USING INDEX idx_articles_status_utc (status=? AND publish_time_utc>? AND publish_time_utc<?)`（非覆盖，原 M1 根因） |
| source 历史段 COUNT | `SEARCH articles USING COVERING INDEX idx_articles_source_legacy_utc_status (source=? AND publish_time>?)` | `prefix_4idx` 为 `idx_articles_status_utc_legacy` |
| source + status=all 现代段 COUNT | `SEARCH articles USING COVERING INDEX idx_articles_source_utc_status (source=? AND publish_time_utc>? AND publish_time_utc<?)` | 覆盖命中，不再依赖 status 前缀 |
| source+q+时间 现代段 COUNT | `SEARCH articles USING INDEX idx_articles_source_utc_status (source=? AND publish_time_utc>? AND publish_time_utc<?)` | 仅扫描该来源行后再回表判 LIKE |
| 无 source 的 q+时间 COUNT | `SEARCH articles USING INDEX idx_articles_status (status=?)`（含显式 `INDEXED BY idx_articles_status`） | 保持原 OR rowid 顺序扫描 |
| 无 source 的 deadline+时间 COUNT | `SEARCH articles USING INDEX idx_articles_status (status=?)`（含显式 `INDEXED BY idx_articles_status`） | 同上 |
| 仅时间范围现代段 COUNT | `SEARCH articles USING COVERING INDEX idx_articles_status_utc (status=? AND publish_time_utc>? AND publish_time_utc<?)` | 覆盖命中 |
| 仅时间范围历史段 COUNT | `SEARCH articles USING COVERING INDEX idx_articles_status_utc_legacy (status=? AND publish_time>?)` | 覆盖命中 |
| source+时间页面查询 | `SEARCH articles USING INDEX idx_articles_status_published (status=?)` + `TEMP B-TREE FOR LAST TERM OF ORDER BY` | 页面 SQL 未改，与修复前一致 |

补充：`deadline_desc/asc` 分页在独立小参数 benchmark 复跑中仍命中 `idx_articles_status_deadline(_asc)` 且无 TEMP B-TREE（见 §4）。

### 3.2 耗时复现（交错 25 轮中位数，ms；同轮 base/fixed 交替执行以避免负载漂移）

> 绝对值受宿主机并行负载影响明显（本轮整体约为修复报告的 2 倍），因此以下以同轮相对比值和计划为准；交错执行降低漂移。

| 场景 | base（旧实现） | fixed（修复后） | fixed/base | 原 M1 路径（prefix_4idx） | fixed / prefix_4idx | total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| source+宽时间 (03-01~08-01) | 8.425 | 7.027 | 0.83× | 37.260 | 0.19× | 40 |
| source+窄时间 (05-01~05-05) | 8.561 | 9.150 | 1.07× | 11.205 | 0.82× | 2 |
| source+仅 published_from | 10.106 | 7.867 | 0.78× | 40.439 | 0.19× | 40 |
| source+仅 published_to | 7.840 | 6.720 | 0.86× | 47.474 | 0.14× | 73 |
| source+status=all+时间 | 8.144 | 6.453 | 0.79× | 7.840 | 0.82× | 50 |
| source+q+时间（03-01~05-01） | 9.394 | 9.483 | 1.01× | 29.493 | 0.32× | 9 |
| q+时间（status=ok） | 29.598 | 29.334 | 0.99× | —（该库仍走当前分支，非原 M1） | — | 549 |
| q+时间（未传 status） | 63.015 | 46.211 | 0.73× | — | — | 614 |
| deadline+时间 | 29.325 | 29.000 | 0.99× | — | — | 220 |
| 仅时间范围 | 25.674 | 7.680 | 0.30× | — | — | 2307 |

- 本表时间窗为本复核定制的 2026-03-01~08-01（宽）/05-01~05-05（窄）/03-01~05-01 等；total 仅用于本表内三方一致性核对，与修复报告不同窗口场景的 total 不作横向比较。
- 结果正确性：上表全部场景 base/fixed（及 source 场景 prefix_4idx）的 total 与有序结果 ID 全部一致。
- 20k 规模复核（同一 5k 数据复制 4 倍，临时库）：`source+宽时间` 的端到端中位 `base=11.023ms`、`fixed=5.276ms`（total=160）；原审查在该规模记录到的现代段 COUNT 约 84ms 已不再出现。
- 原 M1 结论已修复：source+时间/仅 from/仅 to/source+q+时间的 fixed 相对原 M1 路径提升约 3–7 倍（0.14–0.32×），且相对原实现基线无系统性回退（多数场景 0.73–1.01×；窄窗口 1.07× 属本轮噪声范围）。
- 修复报告的绝对中位数（如 source+宽时间 3.91→3.45ms）与本次同轮绝对数不同，主要来自宿主机负载差异；比值方向一致（本轮回退修复比例 0.19–0.32×，修复报告 0.88× 等不同量级基线也均为正收益）。

## 4. 迁移 / 结构 / 基准脚本复核

- `SCHEMA_VERSION` 保持 13；`_PERFORMANCE_INDEX_SQL` 6 条 WP8 索引均在 `required_indexes` 自动推导集合中（含 `idx_articles_source_utc_status`、`idx_articles_source_legacy_utc_status`）。
- 新建库 `init_db` 含 6 条索引；删除全部 6 条后重新 `init_db` 两次，均自动补建 6 条且 `user_version` 保持 13。
- 以 `regression.test_wp3_migration._make_v12_db` 构造 v12 库后 `init_db` 两次：6 条 WP8 索引均补齐、`user_version=13`、幂等通过。
- `news_crawler.py` / `news_api/db.py` 中已无 `v14` 残留；注释与 `SCHEMA_VERSION=13` 一致（原审查 Should 已处理）。
- `scripts/wp8_bench.py` 小参数复跑：`python -X utf8 scripts/wp8_bench.py --iterations 5 --warmup 2 --write-rounds 2` → exit 0；`meta.seed=20261230`、`rows=5000`、digest 前缀 `077701a5e80a`、DB 大小 `6352896 -> 7335936` bytes（与修复报告一致）；correctness 条目 24 个（23 个列表/计数场景 + detail）全等；`time_range_count` baseline/optimized/query_total=`1527/1527/1527`；输出未包含合成标题/正文；新增 source/time 场景与查询计划均出现（如 `source_q_time_modern_count`、`source_time_historical_count`、`source_time_modern_count`）。
- 完整 100 次迭代的正式基准未在本复核中重跑；本复核以独立交错计时与 EXPLAIN 验证修复方向与正确性，完整 P95 以修复报告为准。

## 5. 结论与 Must/Should

**PASS**：原审查 Must M1 已关闭；无新增 Must。Should/残余风险均属于已披露的后续验证或低风险维护项：

1. 生产规模（备份副本）迁移锁时间、WAL 增长、写放大（+15.5% 库体积、10 条批写中位约 +15.9%）与 20 并发/HTTP/冷缓存 P95 仍需 WP11 复测。
2. SQLite 最低版本约束（表达式/部分索引需 ≥3.9）仍未在旧版本验证；上线前需确认镜像 libsqlite3 版本。
3. `INDEXED BY idx_articles_status` 依赖基础索引 `idx_articles_status` 存在（正常 `SCHEMA_SQL`/`init_db` 始终创建）；若运维人工删除该基础索引，无 source 的 q/deadline+时间 COUNT 会直接报错而非退化，建议避免手工删基础索引（低概率）。
4. 页面时间过滤仍保留原 OR SQL 与 `TEMP B-TREE FOR LAST TERM OF ORDER BY`（设计未改、语义等价）；未来若改页面计划需重新做逐页等价验证。
5. 绝对耗时对宿主机负载敏感；正式验收应在隔离/固定负载环境按完整 100+ 迭代与 20 并发口径执行。
