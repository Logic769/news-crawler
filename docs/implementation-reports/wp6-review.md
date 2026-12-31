# WP6 独立审查报告：检索/API 热路径、向量与规模基准（2027-01-01）

- **Timeline**：tree=`tree-3415291689184691`；任务=`wp6` / `wp6-bench` / `wp6-semantic` / `wp6-model-runtime` / `wp6-api`；共享任务=`task-32`（已 claim → complete）
- **审查对象**：E:\news-insight（HEAD `2a4c55c` + 未提交工作区）；E:\news（HEAD `ab3f4fd` + 未提交工作区）；基准产物 E:\news\.local\wp6（只读）
- **审查方式**：只读审查实现/测试/基准脚本与产物；独立复算与差分探针只写 E:\news\.local\wp6-review；未修改任何业务代码、测试、配置、生产或提交；未联网、未调用真实模型/LLM。
- **旧文档处理**：按 lead 同意，上一轮（stage routing，task-59）的 `wp6-review.md` 已原样归档为 `docs/implementation-reports/wp6-review-stage-routing-2026-12-31.md`（SHA-256 `66BBDEDAAE0672D6…`），本文件为新写。
- **快照（审查开始/结束一致）**：`search_semantic.py 000BF03E9ACB4435`、`model_runtime.py F86CCA97B4CA4504`、`db.py 3873429CE5206A39`、`main.py 4F0D7E9C64F6F74C`、`tests/test_wp6_hotpath.py 13B32379B2588CC3`、`tests/test_wp8_insight.py 5A44CA48DF833C0E`、`tools/wp6_scale_bench.py 24AFA0E5E59B56E5`、`scripts/wp6_scale_bench.py E501A72FDD8777BC`。审查期间唯一被其他 agent 变更的相关文件是 `E:\news\regression\test_extract_job_dates.py`（00:20:43，见 §7）。

## 1. 最终结论

**最终结论：FAIL（CHANGES REQUIRED）— 仅 2 条基准/报告证据口径 Must，无代码功能性 Must。**

- 实现侧结论为 **通过**：语义检索优化与旧算法在 5k/50k 六场景逐字段等价、全量结果 digest 与基准产物一致；覆盖率覆盖索引/EXPLAIN/迁移幂等经独立复核；Lock 拆分保持同模型串行且无嵌套锁/死锁；定向 5/206 项与全量 1054 项测试、ruff/mypy/YAML 门禁全部通过；未发现测试弱化。
- 但按本任务把“基准口径误导/可复现”列为 Must 类别：报告 §2 的复现命令与实际产物参数不一致（50k final 实为 3 次、100k 实为 2 次，报告未披露样本数），且基准脚本保存的 filtered EXPLAIN 仍是优化前 plain JOIN、§4.2 的 50k 索引迁移/VACUUM 数值未保留在产物中。修正报告/基准证据后即可转 **PASS**（无需改业务代码）。

## 2. 审查范围与方法

- 必读：`docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（WP6/§4/§5）、`wp6-implementation-report.md`、`wp1-implementation-report.md`、`wp5-implementation-report.md`、`wp9-backend-implementation-report.md`、`wp11-perf-stability-report.md`、`wp10-audit-plan.md` §7。
- 源码：E:\news-insight 的 `app/search_semantic.py`、`app/model_runtime.py`、`app/db.py`（schema/索引/迁移/coverage/search_grouped）、`app/main.py`（`/v1/search`、`/v1/articles`、lifespan）、`app/query_cache.py`、`tools/wp6_scale_bench.py`、`tests/test_wp6_hotpath.py`、`tests/test_wp8_insight.py`、`tests/test_semantic_search.py`、`tests/test_model_runtime.py`；E:\news 的 `scripts/wp6_scale_bench.py`、`scripts/wp11_db_bench.py`、`regression/test_extract_job_dates.py`。
- 基准产物：`E:\news\.local\wp6\{insight,news,runtime,index_test,datasets}`、`mem_compare.py`、`index_bench.py`、`index_write_bench.py`、`runtime_bench.py`；另核对 `.local\wp6` 基准脚本与当前报告产物时间线（报告 00:18:54，final 产物 00:11–00:12，脚本 00:05:04）。
- 独立探针（均在 `E:\news\.local\wp6-review`）：
  - `equiv_probe.py`：对 5k/50k 数据集，把当前 `search_semantic` 与 `tests/test_wp8_insight.py` 中保留的旧算法 `_legacy_search_semantic` 在 6 个基准场景逐字段比较，并复算完整结果 digest 对比基准 JSON；
  - `explain_probe.py`：只读 `immutable=1` 连接 50k 数据集，独立核对索引、EXPLAIN 与 coverage COUNT 耗时；
  - `index_probe.py`：5k 数据集双副本 VACUUM/删索引/`db.init_db` 迁移/二次幂等实测；
  - `mem_probe.py`：50k 旧核心扫描与当前完整 `search_semantic` 独立进程峰值工作集对比；
  - `complement_edge_probe*.py`：hybrid/keyword_complement 的按类截断边界；`nonumpy_probe.py`：真实阻断 NumPy 导入；`run_pytest.py` / `run_unittest.py`：Python 进程内清空所有名字含 `proxy` 的环境变量后运行测试。

## 3. 逐项验收表

| 检查项 | 结果 | 证据/说明 |
| --- | --- | --- |
| 1) 语义检索正确性（候选/排序/tie/rerank/category/filters/truncated/coverage/fallback/hybrid/complement/无 NumPy/空库边界） | **PASS**（2 条 Should：per-category 截断传播、并发快照） | 差分探针 5k/50k×6 场景 `equiv=True` 且 `digest_matches_artifact=True`；18 组 legacy 参数化测试通过；chunk=2 与纯 Python 回退测试通过；零向量/坏维度/孤儿向量/空查询/fallback 测试通过；详见 §6.1–§6.2、§5 S1/S4/S5 |
| 2) 索引/迁移（additive/idempotent/旧库升级/EXPLAIN/写放大/DB 大小） | **PASS**（证据留存 1 条 Should，已并入 M2） | `idx_embeddings_model_article(model, article_id)` 在 `_POST_MIGRATION_SQL`，自动进入 `_REQUIRED_INDEXES`；5k 独立实测 +0.3276%、迁移 33.66ms、二次 11.64ms；EXPLAIN 走 COVERING INDEX；50k 覆盖查询 22.45ms；未改业务查询与既有索引；详见 §6.3 |
| 3) LocalModelRuntime 锁拆分（并发安全/死锁/异常释放/同模型串行/基准可信/真实模型缺失标注） | **PASS**（1 条 Should 测试补充） | `_embed_lock`/`_rerank_lock` 分离、无嵌套锁；同实例同模型仍串行；fake 基准 mixed 1947.93→976.28ms、cross_model_overlap 0→1；报告明确真实 ONNX 并发与真实模型未验证；本机确认 `/app/models` 不存在且 `load()` 返回 available=false；详见 §6.4 |
| 4) 基准可信度（5k/50k/100k 合成数据/假向量/假 runtime、复现命令、digest 等价、内存/冷热、生产等价表述、news 脚本只读） | **FAIL（M1/M2）** | digest 等价、内存收益、mock 边界如实标注、隔离 guard 均通过；但复现命令与产物参数不一致、filtered EXPLAIN 存旧 query、§4.2 50k 索引指标无留存产物；详见 §4、§6.5 |
| 5) 测试/门禁（test_wp6 覆盖、既有测试是否弱化、定向+全量 pytest/ruff/mypy/yaml、news 2027 日期测试） | **PASS**（测试补充 1 条 Should） | `test_wp6_hotpath.py` 5 passed；相关 8 文件 206 passed；全量 1054 passed（1 个无关 warning）；ruff/mypy/YAML 全过；`test_wp8_insight.py` trace 断言改写后仍强校验；news 日期测试已被他人在 00:20 固定为历史日期现通过；详见 §6.6、§7 |

## 4. Must（阻断项；均为基准/报告证据口径，不涉及运行时业务代码缺陷）

### M1 — 基准复现命令与实际产物参数不一致，P95 样本数未披露

- **位置**：`E:\news\docs\implementation-reports\wp6-implementation-report.md:33-38`（复现命令与产物）；`:44-53`、`:59-71`（P50/P95 表）。
- **证据**：报告给出的复现命令为 `wp6_scale_bench.py --rows 50000 --iterations 5 --warmup 1 --tag final`；但产物 `E:\news\.local\wp6\insight\insight_scale_50000_final.json` 的 `config` 为 `{"iterations": 3, "warmup": 1}`，各场景 `samples=3`（`baseline` 为 5、`optimized` 为 5）。`insight_scale_100000_final.json` 为 `iterations=2, warmup=1`、`samples=2`；`insight_scale_5000_final.json` 为 `iterations=10, warmup=2`；news final 分别为 5k=8/2、50k=5/1、100k=3/1。报告表内未标 n，50k 的 P95 `753.79ms` 与 100k 的 P95 `1463.51ms` 分别由 3、2 个样本线性插值得到。
- **影响**：按报告命令重跑不会得到同一样本数/同一 P95，100k 的 P95 统计意义很弱；“复现命令”与产物不符属于基准口径错误（结论方向不受影响：digest 与性能提升方向已独立复核）。
- **建议**：在报告中为每个规模写明实际命令、`iterations/warmup` 与 n；对 50k/100k 将 `iterations` 提升到 ≥5 并以新产物更新数字，或明确标注现有 50k n=3、100k n=2 的 P95 仅供参考。

### M2 — 基准脚本保存的 filtered EXPLAIN 仍是旧 plain JOIN；§4.2 索引迁移/大小数值未保留在产物

- **位置**：`E:\news-insight\tools\wp6_scale_bench.py:358-366`（`semantic_sql_rank` 用 `JOIN` 且无筛选条件）与 `:394-399`（写入 `explain_query_plan["semantic_filtered_join"]`）；当前生产查询在 `app/search_semantic.py:150-160` 使用 `CROSS JOIN ... ON e.article_id = a.article_id` 且带 filters。报告 `:112-132` §4.1/§4.2。
- **证据**：`insight_scale_50000_final.json` 中 `semantic_filtered_join` 为 `SEARCH e USING INDEX idx_embeddings_model (model=?) | SEARCH a USING INDEX sqlite_autoindex_analyzed_articles_1 (article_id=?)`（优化前计划，不含过滤列）；它不能证明报告 §4.1 的“过滤路径走 `idx_embeddings_model_article`”。独立探针实测当前 filtered CROSS JOIN 计划为 `SEARCH a USING INDEX idx_analyzed_source_time_id (source=?) | SEARCH e USING INDEX idx_embeddings_model_article (model=? AND article_id=?)`，并验证 coverage 计划为 `SEARCH e USING COVERING INDEX idx_embeddings_model_article (model=?) | SEARCH a USING COVERING INDEX sqlite_autoindex_analyzed_articles_1 (article_id=?)`。另：`E:\news\.local\wp6\index_test\index_report.json` 只剩 `embedding_insert_300` 写入计时（`index_write_bench.py:33-35` 读旧报告更新，但当前文件无旧字段）；报告 §4.2 的 `VACUUM 668,344,320 vs 670,535,680 B`、`+2,191,360 B`、`init_db 580.9ms` 无留存产物可核（`index_bench.py:63` 本应写出）。独立 5k 探针只能旁证比例：删/建索引 VACUUM 后 67,510,272 vs 67,731,456 B（+221,184 B，+0.3276%），迁移 33.66ms、二次 init_db 11.64ms、索引存在。
- **影响**：基准产物自身不能证明当前过滤查询与迁移成本；按图索骥的审计会读到旧计划。
- **建议**：将 `semantic_filtered_join` 改为记录实际 CROSS JOIN + filters 的 SQL/参数（或新增字段），并保留/重跑 `index_bench.py` 的完整 JSON（含迁移耗时、VACUUM 前后大小、EXPLAIN）到 `.local\wp6\index_test`；报告中标注 50k 索引数据来自哪个产物。

## 5. Should（非阻断，但建议修正/补测）

1. **S1（截断传播边界，`app/search_semantic.py:626-630,689-692`）**：`keyword_result.get("truncated")` 只覆盖 `_CANDIDATE_LIMIT=2000` 候选集截断（`app/db.py:4027`），不覆盖 `search_grouped` 的按类 `per_category` 切片（`db.py:4111-4118`，`count` 保留全量而 `items` 被切）。独立探针：`per_category=1, keyword_top=1`，1 篇有向量 s1 + 1 篇无向量 k1 同关键词；`db.search_grouped(per_category=1)` 返回 `count=2, items=['s1'], truncated=False`；`search_semantic` 纯语义返回 `total=1, count=1, truncated=false, keyword_complement_candidates=0`（k1 被静默漏掉且声明 exact）；hybrid 同样 `total=1, keyword_candidates=0, truncated=false`。默认 `per_category=20` 下仅当同类别关键词命中 >20 且无向量命中排在后面时触发（补嵌入/索引更新期可能发生）。建议把 `len(group.items) < group.count` 纳入 `keyword_truncated`/`keyword_complement_truncated` 与 `truncated`，或为 hybrid/complement 单独取足够候选；并补该边界测试。属 WP1 既有实现边界，WP6 新增传播未覆盖，非本次回归。
2. **S2（内存/扫描口径表述，`wp6-implementation-report.md:75`；`search_semantic.py:125-127`）**：报告称新路径“只保留每类 top-K 堆 + 1 个 1024 行分块矩阵”，实际无筛选路径还持有全部 `analyzed_articles` 的 `category_map`（`article_id -> category`，5 万/10 万条 dict）。独立 50k 探针仍证实内存收益：旧核心扫描峰值增量 227.3MB（总峰值 280.3MB）→ 新完整 `search_semantic` 增量 14.7MB（总峰值 67.7MB）；报告数字 232.7MB/18.8MB 同量级（环境差异）。建议修正文字并注明旧对照脚本 `mem_compare.py` 未取 `body/title_norm/body_norm` 列（真实旧路径只会更高，收益方向保守）。
3. **S3（无 NumPy 回退可达性，`search_semantic.py:32-35`；`app/backfill_embeddings.py:22`）**：模块级回退逻辑正确（阻断 numpy 导入探针：`sl.np is None`、`array('f')` 余弦 `[1.0, 0.0]`、零向量抛 `SemanticSearchUnavailable`），但完整 `import app.main` 会先在 `app/backfill_embeddings.py` 顶层 `import numpy as np` 失败；`pyproject.toml:17` 也把 `numpy>=1.26` 列为必需依赖。即 API 进程实际无法在无 NumPy 环境启动，回退仅为防御性/单测可达。建议 `backfill_embeddings` 延迟导入或明确报告只承诺模块级回退。
4. **S4（多语句读取快照，`search_semantic.py:124-148,562-573,693-701`）**：无筛选路径拆成 category 扫描、向量扫描、元数据批量取、正文批量取、tag 置信度、coverage/undated 等多条独立 SELECT，未包在显式读事务内；并发写入/删除/改分类时，各语句可能看到不同快照（如 article 在向量扫描后、元数据读取前被删/改类）。基线用一次 JOIN 取候选；WP6 后一致性窗口变大。建议在 `with conn`/`BEGIN` 只读快照内完成主要读取（注意不要长时间持写锁），或明确允许这种最终一致并加并发测试。
5. **S5（基准标签/注释细节）**：① `tools/wp6_scale_bench.py:543` 注释称“unique query per call”，实际是固定查询 + 每次 `clear_all_query_caches`，且 `settings=None` 不走共享 SQLite 缓存（报告已披露未压共享缓存；请改注释）。② `scripts/wp6_scale_bench.py:185-197` 在 `cold_first_call`（`:221-224`）之前已打开/查询 DB 两次，且同进程可能刚建数据集；JSON `note`（`:261`）“OS page cache not pre-warmed”不是严格冷盘，建议改称“新连接/进程首查（OS 缓存可能已热）”，与报告 §6 的 OS 冷缓存未测免责声明保持一致。③ 报告 `:178` 的 50k 提升“约 2.9×”实为 2067.83/726.87≈2.84×（5k 72.94/25.04≈2.91×），建议写 2.8×。
6. **S6（测试补强，`tests/test_wp6_hotpath.py`）**：现有 5 项扎实（chunk=2、纯 Python 回退 ID/顺序/分数容差；覆盖索引/孤儿向量；`_CANDIDATE_LIMIT` 传播；API payload/分页/`total_scope`；runtime 跨模型重叠+同模型串行）。建议补：① 同分超过 K 的堆截断 tie-break 与旧排序对照；② S1 的按类截断；③ lock 内异常后释放、`load()` 与 embed 并发（或明确仅启动期调用）；④ 单独 drop `idx_embeddings_model_article` 后 `init_db` 重建与只读缺失 fail-fast（现有 WP8 通用测试已覆盖机制，但无该索引专测）；⑤ 并发写期间搜索快照。
7. **S7（文档同步）**：`AGENTS.md`/README 未见 `idx_embeddings_model_article` 与覆盖索引说明（当前 `db.py:826-830` 仅代码注释）；如按项目惯例需在文档索引清单补一行。非阻断。

## 6. 通过项与独立验证证据

### 6.1 语义等价性（独立差分，真实 5k/50k 数据集）

`equiv_probe.py` 使用只读 `immutable=1` 连接，当前 `search_semantic`（`query_cache_enabled=False`）与 `tests/test_wp8_insight.py::_legacy_search_semantic`（保留旧 SQL：一次 JOIN、fetchall、Python 逐条点积、按类 sort）使用同一 `wp6_scale_bench.FakeRuntime`、同一参数，对 6 个场景比较（剥离 WP1/WP6 新增 additive 字段后逐字段相等，同时复算当前完整结果 SHA-256 与基准 `semantic_results[*].digest`）：

| 规模 | semantic_no_rerank | with_rerank | filtered | include_body | hybrid | sort_time |
| --- | --- | --- | --- | --- | --- | --- |
| 5k | equiv=True / digest=True | True/True | True/True | True/True | True/True | True/True |
| 50k | equiv=True / digest=True | True/True | True/True | True/True | True/True | True/True |

- 当前运行耗时（本机，仅方向参考）：5k no_rerank 113.2ms vs legacy 456.9ms；50k no_rerank 839.6ms vs legacy 3855.0ms；50k filtered 80.5ms vs 2024.4ms；50k hybrid 1513.3ms vs 4386.6ms。
- 结果集合/顺序/`total`/`count`/`truncated`/`semantic`/每项 relevance 分数完全一致；`test_wp8_insight.py::test_new_semantic_matches_legacy_implementation` 18 组参数化场景与 rerank_docs 逐字一致断言通过。
- 边界核对：`bad_dim`（`dim=3` 但 blob 8B）与 `zero_vec` 两实现均跳过/同口径；空 `categories`/`industries` 走 `clauses=['0']` 等空集；孤儿向量（有 embedding 无 analyzed）不导致 `SemanticSearchUnavailable`（覆盖 0 时回查原 COUNT，保持旧语义）；`query.is_empty` 返回 additive 空结果；零查询向量抛 `SemanticSearchUnavailable` 回退。
- **数值/tie 稳定性**：heap key `(float(cosine), aid)` 与旧排序 `(cos, article_id)` 降序一致；同一 article_id 唯一（`article_embeddings.article_id PRIMARY KEY`），无相等 key。矩阵乘与逐行点积的 float32 舍入差异在 5k/50k digest 中未出现；纯 Python 回退用 float64 与 NumPy 路径允许 ≤1e-4 容差（测试已断言）。

### 6.2 索引与查询计划（只读独立探针）

- `db._REQUIRED_INDEXES` 自动从 `_POST_MIGRATION_SQL` 解析，包含 `idx_embeddings_model_article`（探针输出 `required has index: True`）；该索引为窄索引 `(model, article_id)`，仅 `article_embeddings` 写入需维护。
- 50k 计划：
  - coverage：`SEARCH e USING COVERING INDEX idx_embeddings_model_article (model=?)` + `SEARCH a USING COVERING INDEX sqlite_autoindex_analyzed_articles_1 (article_id=?)`；50k COUNT 独立平均 **22.45ms**（报告约 17ms，同量级）。
  - 无筛选 categories：`SCAN analyzed_articles USING COVERING INDEX idx_analyzed_category_time`；vectors：`SEARCH article_embeddings USING INDEX idx_embeddings_model (model=?)`（需回表取 vector，不读正文）。
  - 有筛选（source+category+date）：`SEARCH a USING INDEX idx_analyzed_source_time_id (source=?)` + `SEARCH e USING INDEX idx_embeddings_model_article (model=? AND article_id=?)`。
- 迁移：5k 双副本实测，VACUUM 后无/有索引 `67,510,272` vs `67,731,456` B（+221,184 B，+0.3276%）；删索引后 `db.init_db` **33.66ms** 重建、索引存在；再次 `init_db` **11.64ms**（幂等，全部 `CREATE INDEX IF NOT EXISTS`）。与报告 50k `+2.09MiB/+0.33%`、580.9ms 一致（线性比例；50k 绝对值本身缺留存产物，见 M2）。
- 写放大：`index_test/index_report.json` 保留了 300 次单条 upsert 对照（无索引 p50 0.6684/mean 0.7209/p95 0.9058ms；有索引 0.6648/0.7067/0.8794ms，差异在噪声内）；`article_embeddings` 仅多维护窄索引，`articles`/分析写入不涉该表。
- 未改既有查询/索引：WP6 只新增该索引；`_missing_schema` 对只读库缺索引走既有 fail-fast（WP8 通用测试通过）。

### 6.3 语义函数实现细节核查

- 无筛选路径两次轻扫描（`SELECT article_id, category FROM analyzed_articles` + `SELECT article_id, vector FROM article_embeddings WHERE model=? AND dim=? AND vector IS NOT NULL AND length(vector)=?`）与旧 JOIN 候选集等价；旧实现的 `dim != qdim` 与 `blob.shape != qdim` 过滤被 SQL 的 `dim=?` + `length(vector)=?` 精确覆盖。
- 每类 top-K 用最小堆 O(n log K)，`counts` 记录该类别有效候选总数，`len(heap) < counts` 等价旧 `len(items) > k`；`k=0`、类别顺序、`truncated` 均一致。
- 入选后才 `_load_item_metadata`（500 一批 IN 查询）与 `_load_selected_bodies`；`_ITEM_FIELDS` 的 24 列与 SQL 列逐项一致；keyword 侧 `title_norm/body_norm=None`、`body` 来自 `search_grouped(include_body=True)` 与旧一致；tag 置信度、rerank 文档、分数/过滤/排序代码等价。
- coverage 统计复用：`db.embedding_coverage_summary`（`db.py:4345-4384`）在主路径只算一次；仅 `covered<=0` 时回查 raw `COUNT(*)` 维持旧“孤儿向量存在则不抛缺向量”语义。
- API：`/v1/search`（`main.py:2173-2327`）保留 `semantic_status/fallback_*/semantic_candidates_truncated/total_scope/has_more` 传播；semantic 成功走 `ok`，异常/缺向量/重排缺失回退 keyword 并带用户安全码；`truncated=true` → `total_scope=lower_bound` 且 `has_more=true`；`/v1/articles` 列表不带 body/body_html、详情带完整正文；同秒并列按 `article_id` 稳定 tie-break（`_LIST_ORDERS` 均带 `a.article_id`），`tests/test_wp6_hotpath.py:211-265` 实测两页无重复且重查顺序一致。

### 6.4 LocalModelRuntime 锁拆分公司

- 静态：`model_runtime.py:56-58` 三个独立 Lock；`embed_texts` 只在 `self._embedder.embed(cleaned)` 外层持 `_embed_lock`（:118-119），向量归一化在锁外仅操作局部变量；`rerank` 只在 `self._reranker.rerank` 外层持 `_rerank_lock`（:140-141）；`load` 用 `_load_lock` 双检（:71-76）；不存在嵌套加锁或跨对象共享可变状态，异常经 `with` 自动释放。
- 语义：同一 `LocalModelRuntime` 实例的 embedder 被所有搜索/批处理共用同一 `_embed_lock`，同模型调用严格串行；reranker 独立实例/锁；不同实例无共享模型对象（与多进程各自加载等价）。真实 fastembed/ONNX 跨模型并发安全性未验证，报告 §5/§6 已如实标注，未冒充。
- 基准：`runtime_before.json`（`runtime_file_has_embed_lock=false`）mixed 4×8 each wall 1947.93ms、同模型 max concurrency=1、跨模型 overlap=0；`runtime_after.json` wall 976.28ms、同模型仍 max 1、overlap=1；embed-only/rerank-only 保持 ~975–983ms；无 errors。`tests/test_wp6_hotpath.py:268-346` 用 Barrier+0.12s fake 复测跨模型重叠与同模型串行，通过。
- 真实模型：本机默认 `local_model_cache=/app/models`（解析为 `E:\app\models`）不存在，`LocalModelRuntime.load()` 实测 `available=false, load_error=model cache not found: /app/models`；`fastembed`/`onnxruntime` 已安装但无权重，未联网、未做真实推理/质量/线程安全验证，与报告 §5/§6 一致。

### 6.5 基准可信度逐项

- **数据与隔离**：insight 脚本 `guard_path` 拒绝 `E:\news\{data,data_live,backups}`、insight `data*`、`E:\newsdocker`；`isolation` 字段声明 `production_data_touched=false, network_used=false, real_model_calls=0, embedding_kind=deterministic_fake_512d`；news 脚本复用 `wp11_db_bench.guard_path` + `.local` 限制，只读 `news_api.db.query_articles` 与合成 DB，未触碰生产；`random` 固定 seed；脚本为新增文件，不改 news 生产代码（已核对源码与报告）。
- **digest 等价**：5k/50k baseline vs final 六场景 digest 在产物中逐一相等；独立 `equiv_probe.py` 用当前代码复算的完整 digest 也逐一等于产物；旧算法对照（tests 内 `_legacy_search_semantic`）等价。
- **内存**：独立 `mem_probe.py` 50k 复测确认新路径峰值增量远低于旧核心扫描（227.3MB→14.7MB，报告 232.7→18.8MB），比例方向可信；`peak_working_set_bytes` 是进程生命周期峰值（含此前场景/构建），报告 §2.3 将其称为“基准进程峰值工作集”正确，但 §2.4 对 news 100k 已注明含数据集构建，insight 100k 未注明（其数据集构建时间 00:02:21 与 final 00:12:35 分离，应不含构建；如需可补一句口径）。
- **冷/热**：报告 §2.1/§6 明确假 runtime embed 约 0ms、冷热差异小、OS 文件缓存为热态、共享 SQLite query cache 本轮未压测——诚实；见 S5 的标签/注释细节。
- **生产等价边界**：报告 §6 明确未跑真实模型推理/语义质量、FTS5 中文质量、OS 冷盘、HTTP 20 并发 2 小时 soak；未把合成 DB 结果冒充 HTTP/真实模型验收，符合计划 §5“仅有 mock/合成结果却被当作真实服务签核”停止条件之外的如实披露要求。
- **FTS5**：未悄然上线；40k/100k 关键词与无结果扫描超 300ms 的现状已在 §6 如实记录并留作后续独立评估。

### 6.6 测试与门禁核查

- `tests/test_wp6_hotpath.py` 5 项均通过（verbose 列表见日志 `E:\news\.local\wp6-review\wp6_hotpath_verbose.log`）：chunk 边界/纯 Python 回退、覆盖索引+孤儿向量、hybrid/complement 截断、API payload/分页/total_scope、runtime 锁并发。
- `tests/test_wp8_insight.py` 改动未弱化：`test_new_semantic_matches_legacy_implementation` 保留 18 组参数化场景并比较剥离 additive 后完整结果 + rerank_docs；`test_semantic_candidate_query_omits_body_and_fetches_only_selected`（:809-866）从“1 条候选 SQL”更新为分别断言：候选向量查询不含 `a.body/a.title_norm/a.body_norm`、category 轻查询恰 1 条、正文批量取恰 1 条且 IN 的 ID 数=选中数=返回 items 的 ID 集合、总数 <7；断言强度未降低且与新双扫描实现吻合。
- `test_semantic_unavailable_behavior_unchanged` 仍断言缺模型与零向量抛 `SemanticSearchUnavailable`。

## 7. 实际命令结果（独立运行，E:\news-insight\.venv，Python 3.14.7）

统一通过 `E:\news\.local\wp6-review\run_pytest.py` 启动：在 Python 进程内 `del os.environ[k]`（名字含 `proxy`，不区分大小写）后再 `import pytest`。工作目录 `E:\news-insight`。

| 命令 | 结果 |
| --- | --- |
| `run_pytest.py -v -p no:cacheprovider tests/test_wp6_hotpath.py` | **5 passed in 2.95s**，exit 0 |
| `run_pytest.py -q tests/test_wp6_hotpath.py tests/test_semantic_search.py tests/test_wp8_insight.py tests/test_wp1_recovery_visibility.py tests/test_wp9_pagination.py tests/test_search.py tests/test_search_api.py tests/test_model_runtime.py` | **206 passed in 38.55s**，exit 0 |
| `run_pytest.py -q -p no:cacheprovider`（全量） | **1054 passed, 1 warning in 232.18s**，exit 0（与报告 1054 passed/216.58s 一致；唯一 warning 来自 `tests/test_wp3_resilience.py::test_persistent_circuit_breaker_half_open_single_probe_and_400_no_retry` 的子进程 reader 线程 `UnicodeDecodeError`，测试仍通过，与 WP6 无关） |
| `python -m ruff check app tests tools --no-cache` | `All checks passed!`，exit 0 |
| `python -m mypy app tools` | `Success: no issues found in 81 source files`，exit 0 |
| `python tools/yaml_lint.py` | `all 2 YAML files parsed`，exit 0 |
| E:\news：`run_unittest.py regression.test_extract_job_dates.ExtractJobDatesTest.test_extract_job_cross_year_yearless_detail_keeps_clock` | **Ran 1 test, OK**（exit 0） |

- **news 2027 日期边界说明**：WP6 报告 §7 记录的 686 测试唯一失败（`test_extract_job_cross_year_yearless_detail_keeps_clock`，2027-01-01 运行时 `today.replace(month=1,day=3)` 落到未来日期）与 WP6 无关（WP6 未改 news 生产代码/该测试）。审查期间该测试文件于 **2027-01-01 00:20:43** 被他人修改（`git diff`：`reference = today.replace(month=1, day=3)` → 固定历史日期 `reference = dt.date(2024, 1, 3)`，`:357-360`），修改后单测通过；非本审查所改。
- **未运行**：news 全量 regression/smoke/api_smoke/ruff/mypy（本任务只要求记录该失败；WP6 未改 news 生产代码）；真实模型/真实语义质量/真实 ONNX 并发、FTS5 评估、OS 冷缓存、HTTP 20 并发 2 小时 soak（见 §8）。

## 8. 未验证 / 资源受限 / 基准边界

1. **真实模型**：E:\news-insight 无 bge 权重，未下载、未联网；`LocalModelRuntime` 真实 embed/rerank 延迟、ONNX 跨模型并发安全性、真实语义召回/重排质量均未测（报告 §5/§6 已如实标注）。
2. **真实服务压测**：未跑 HTTP 多 worker、20 并发 2 小时 mixed、slow-reader/WAL checkpoint starvation、OS 冷磁盘缓存；WP11 既有 2h 结果为 8 worker/keyword/fake，不能当生产等价签核（报告 §6 与 wp10 §7 已说明）。
3. **100k 基准**：仅 2 次迭代（M1），无 baseline 100k 产物（仅有 final 与参考 50k baseline）；100k 结果只作趋势参考。
4. **50k 索引迁移绝对值**：未重跑 50k `index_bench.py`（需复制约 1.3GB DB）；仅以 5k 实测旁证比例/幂等，50k 580.9ms 与 VACUUM 值缺留存产物（M2）。
5. **FTS5/中文分词**：未引入、未评估质量；insight 关键词/无结果在 50k/100k 超过 300ms 的记录如实保留（报告 §6）。
6. **并发写一致性**：未做并发 writer 下的 snapshot 测试（S4）。
7. **资源受限**：本机独立重跑 50k/5k 差分耗时高于原报告（共享机器负载/磁盘缓存差异），仅用于等价性与方向验证，不替代原绝对性能数字。

## 9. 证据索引

- 实现报告与依据：`E:\news\docs\implementation-reports\wp6-implementation-report.md`、`wp1-implementation-report.md`、`wp5-implementation-report.md`、`wp9-backend-implementation-report.md`、`wp11-perf-stability-report.md`、`wp10-audit-plan.md` §7；`E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`。
- 基准产物：`E:\news\.local\wp6\insight\insight_scale_*_{baseline,optimized,final}.{json,md}`、`news\news_scale_*_final.json`、`runtime\runtime_{before,after}.json`、`index_test\index_report.json`、`mem_compare.py`、`runtime_bench.py`、`index_bench.py`、`index_write_bench.py`。
- 独立探针/日志（只读产出）：`E:\news\.local\wp6-review\{equiv_probe.py,equiv_probe.log,explain_probe.py,explain_probe.log,index_probe.py,index_probe.log,mem_probe.py,mem_old.log,mem_new.log,complement_edge_probe.py,complement_edge_probe2.py,nonumpy_probe.py,run_pytest.py,run_unittest.py,targeted_pytest.log,wp6_hotpath_verbose.log,full_pytest.log,news_date_test.log}`。

---

# 复审结论（2027-01-01 复审，M1/M2 与 S1–S7 修正复核）

- **复审范围**：更新后的 `docs/implementation-reports/wp6-implementation-report.md`（2027-01-01 00:56:25，SHA-256 前缀 `CEEE4EABF4B812EE`）、E:\news-insight 更新实现/测试/工具、E:\news\scripts\wp6_scale_bench.py、E:\news\.local\wp6 新产物（insight 5k/50k/100k final、news 5k/50k/100k final、index_test/index_report.json、runtime JSON）。
- **复审快照（审查期间未变）**：`search_semantic.py 45FA7A8BCEE4D324`、`model_runtime.py DC6308D35676D8A0`、`backfill_embeddings.py 9A2451BE22776CC4`、`db.py 3873429CE5206A39`（未变）、`tools/wp6_scale_bench.py C6D6D295373700B8`、`tools/wp6_index_bench.py D6C3792548C63BBC`、`tests/test_wp6_hotpath.py 3A9CEE3959D02C8B`、`tests/test_wp8_insight.py 5A44CA48DF833C0E`（未变）、`AGENTS.md EC8940B3F83DCFCD`、`scripts/wp6_scale_bench.py EECBC6B4CE9A6249`。
- **约束遵守**：本复审只读实现/测试/产物，仅追加本审查报告与 `.local\wp6-review` 探针/日志；未修改代码/测试/配置/生产，未 commit/push/reset/clean；未联网、未调用真实模型/LLM。

## 复审最终结论

**PASS**（无遗留 Must / 阻断 Should）。M1、M2 已修复并独立核实；S1–S7 已修复或按边界如实处理。剩余仅为此前已披露的环境未验证项与非阻断残余（见下）。

## 复审逐项状态

| 项 | 结果 | 独立核对证据 |
| --- | --- | --- |
| M1 基准命令/n/表格与产物一致 | **通过** | 读取全部新产物：insight 5k final `iterations=10,warmup=2,n=10`；50k final `5/1,n=5`；100k final `5/1,n=5`；news 5k/50k/100k `iterations=8/5/3,warmup=2/1/1,n=8/5/3`；cold_first_call n=1 标注。脚本自动比对报告 §2.1/2.2/2.4 表格所有数值与 JSON 四舍五入结果：仅允许的“（越界空页）”文字注释差异，数值 **全部一致**。5k/50k baseline 与 final 六场景 digest 逐项相等；报告已写明 n=5 的 P95 小样本限制与共享机器波动。 |
| M2 filtered EXPLAIN + 50k 索引完整产物 | **通过** | `tools/wp6_scale_bench.py:358-414` 现以 `search_semantic._common_filter_clauses(categories/sources)` + time clauses 生成与生产一致的 CROSS JOIN 查询，键名 `semantic_filtered_cross_join`；新 final JSON 实测计划 `SEARCH a USING INDEX idx_analyzed_source_time_id (source=?) | SEARCH e USING INDEX idx_embeddings_model_article (model=? AND article_id=?)`（100k/50k/5k final 均含）。`index_report.json`（15 个字段含 schema/machine/source/vacuumed_sizes/migration/embedding_upsert_300）完整；与报告 §4.2 逐项一致：668,344,320 vs 670,535,680 B、+2,191,360 B、delta_ratio 0.003279（+0.3279%）、VACUUM 24,659.44/24,202.84ms、init_db 1,376.33ms、二跑 232.51ms、index_present=true、COVERING INDEX 计划、300 upsert 无索引 mean 0.9730/p50 0.9132/p95 1.1875ms、有索引 1.0035/0.9355/1.2853ms（+3.1%/+8.2%，报告注明共享机器噪声）。 |
| S1 按类 per_category 截断传播 | **通过** | `app/search_semantic.py:637-646`（hybrid）与 `:705-712`（complement）计算 `len(group.items) < group.count` 并置 `keyword_truncated`/`keyword_complement_truncated`/`truncated`；新增 `test_per_category_keyword_truncation_propagates`（tests/test_wp6_hotpath.py:361-377）通过；独立复跑此前失败边界探针：complement 现 `truncated=True, keyword_complement_truncated=True`，hybrid 现 `truncated=True, keyword_truncated=True`。 |
| S2 内存口径披露 | **通过** | 报告 §2.3 已写明旧对照未取 body/norm、新路径保留全量 `category_map` dict、峰值含运行时基线；新产物峰值（十进制 MB）：insight 5k 123.7/50k 332.3/100k 335.0，news 5k 47.2/50k 48.0/100k 47.2，与报告一致。 |
| S3 无 NumPy 回退可达性 | **通过** | `app/backfill_embeddings.py` 顶层 numpy import 已移除（仅函数内 `:499` 延迟 import）；独立 `nonumpy_probe.py`（meta_path 阻断 numpy）结果：`np is None; cosines [1.0, 0.0]`、零向量抛 `SemanticSearchUnavailable`、`app.main import ok without numpy`（exit 0）。报告仍注明 pyproject 声明 numpy 为必需依赖，口径准确。 |
| S4 无筛选扫描快照 | **部分修复（可接受）** | `search_semantic.py:125-159` 在无外部事务时显式 `BEGIN`/`finally ROLLBACK` 覆盖 category map + vector 扫描；调用方已有事务时不嵌套/不回滚外部事务。独立 `s4_probe.py`：搜索后 `in_transaction=False`；外部 `BEGIN` 中搜索后事务仍开启且外部未提交删除保留，外部 rollback 后恢复（mark_rows 1）。报告如实写明后续元数据/正文/tag/coverage 仍是独立语句（最终一致）、未做并发 writer 压测。 |
| S5 标签/注释/倍数 | **通过** | `tools/wp6_scale_bench.py:554-574` 注释改为固定查询+每次 clear cache；`scripts/wp6_scale_bench.py:221-264` note 改为“fresh process first query after metadata probes; OS page cache may be partly warm (not strict cold disk)”；报告 §2.1/§2.4 用当前 final 数字并说明共享机器方差、P95 小样本、cold n=1；不再出现旧“2.9×”断言，改为 50k 2.15×/5k 1.44×并注明不以小样本宣称固定倍率。 |
| S6 测试补强 + load 并发修复 | **通过** | `tests/test_wp6_hotpath.py` 由 5 增至 10 项：新增 tie-break（:351）、per_category 截断（:361）、锁异常释放（:380）、load 并发（:411）、索引 drop/重建/幂等/EXPLAIN（:457）；`model_runtime.py:68-77` `load()` 全路径在 `_load_lock` 下判断/等待，修复旧无锁早返回 `available=False` 竞态；独立 verbose 运行 **10 passed in 2.37s**。 |
| S7 文档索引清单 | **通过** | `E:\news-insight\AGENTS.md:419,779` 已补 `idx_embeddings_model_article` 与 article_embeddings/语义说明。 |

## 复审独立验证结果

- **语义与产物等价**：复跑 `equiv_probe.py`（当前代码 vs `tests/test_wp8_insight.py::_legacy_search_semantic`，5k/50k × 6 场景）：全部 `equiv=True`、`digest_matches_artifact=True`；当前 final 的 5k/50k 六场景 digest 与 baseline 逐项相等（100k 仍只有 final，无 baseline 对照）。
- **报告表格核对**：脚本逐行比对 §2.1（5 列×8 场景）、§2.2（3 列×8 场景）、§2.4（3 列×13 场景）与 JSON `p50/p95` 两位小数；数值零差异（仅 news 越界空页两格带说明文字）。
- **新产物检查**：insight final 生成时间 16:42–16:48 UTC（5k/50k/100k），news final 16:48–16:49 UTC，index_report 16:41:50 UTC；`runtime_{before,after}.json` 未被覆盖（mixed 1947.93→976.28ms、overlap 0→1、同模型并发 1）。
- **测试/门禁（独立运行）**：

| 命令 | 结果 |
| --- | --- |
| `run_pytest.py -v -p no:cacheprovider tests/test_wp6_hotpath.py` | **10 passed in 2.37s**，exit 0 |
| `run_pytest.py -q tests/test_wp6_hotpath.py tests/test_semantic_search.py tests/test_wp8_insight.py tests/test_wp1_recovery_visibility.py tests/test_wp9_pagination.py tests/test_search.py tests/test_search_api.py tests/test_model_runtime.py` | **211 passed in 39.58s**，exit 0 |
| `run_pytest.py -q -p no:cacheprovider`（全量） | **1059 passed, 1 warning in 249.46s**，exit 0（与报告 1059/250.71s 一致；warning 仍为既有的 `tests/test_wp3_resilience.py` 子进程 reader `UnicodeDecodeError`，与 WP6 无关） |
| `python -m ruff check app tests tools --no-cache` | `All checks passed!`，exit 0 |
| `python -m mypy app tools` | `Success: no issues found in 82 source files`，exit 0（与报告 82 一致） |
| `python tools/yaml_lint.py` | `all 2 YAML files parsed`，exit 0 |
| E:\news：date unittest（清 proxy） | `Ran 1 test, OK`（`test_extract_job_dates.py` 哈希 `0B750D420C7CCC5A` 与上轮复审一致） |

## 复审剩余项（非阻断）

1. **真实模型/真实 ONNX 并发/语义质量**：仍无离线 bge 权重（`/app/models` 不存在），未联网、未验证；报告 §5/§7 如实标注。
2. **真实服务压测边界**：OS 冷盘、HTTP 多 worker、20 并发 2 小时 mixed、slow-reader/WAL starvation 仍未跑（与 WP10/WP11 范围一致）。
3. **基准绝对耗时波动**：本轮 final（50k no_rerank 961.85ms、100k 3150.64ms）与本轮前次 optimized/首轮 absolute 值差异明显；报告已披露共享机器波动、n=5、P95 小样本限制，不将 P95 当生产 SLO，基线/最终不是同进程交替 A/B，倍数仅作方向参考。
4. **S4 边界**：仅无筛选 `category_map + vector` 扫描在同一只读事务；后续元数据/正文/tag/coverage 读取为最终一致，且未做并发 writer 压测；报告 §3/§8 已如实列为部分修复/未验证。
5. **100k 基准**：仅 final（n=5），无 baseline 100k 产物；仍只作趋势参考。
6. **news 侧**：本轮未独立重跑 news 全量 unittest/compileall/ruff/mypy/smoke/api_smoke（报告 §7 已列各结果）；独立复核了 news final 产物、cold note 与跨年日期测试；news 生产代码未改。

**最终判定：PASS。** 首轮报告（含 FAIL 结论）保留在上文，旧 stage-routing 报告保留在 `wp6-review-stage-routing-2026-12-31.md`。

复审新增探针/日志：`E:\news\.local\wp6-review\{nonumpy_probe.py,s4_probe.py,equiv_probe_rerun.log,wp6_hotpath_rerun_verbose.log,targeted_pytest_rerun.log,full_pytest_rerun.log}`。


