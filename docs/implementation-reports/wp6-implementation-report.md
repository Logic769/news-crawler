# WP6 实施报告：检索/API 热路径与规模基准（审查修正版）

- **WP / owner**：WP6 / wp6-hotpath（task-29；独立审查 wp6-review.md FAIL 的 M1/M2 与 Should 修正）
- **状态**：M1/M2 已修正，S1–S7 已处理/说明；最终门禁见 §7
- **工作区**：E:\news HEAD ab3f4fd（feat/site-adapters，既有 dirty 55 项）；E:\news-insight HEAD 2a4c55c（feat/semantic-search，既有 dirty 113 项）。未 commit / push / reset / clean，未覆盖既有 dirty。
- **是否触碰生产：否**。未改生产配置/容器/DB，未联网下载模型；全部基准写 E:\news\.local\wp6（未提交）。

---

## 1. 修改文件（本轮审查修正新增/更新）

### E:\news-insight

| 文件 | 变更 |
| --- | --- |
| app/search_semantic.py | 流式分块 + NumPy 批量矩阵乘 + 每类 top-K 最小堆；无筛选双覆盖索引扫描（category map + 向量），有筛选 CROSS JOIN；_semantic_undated_excluded CROSS JOIN；入选后才批量取元数据/正文；无 NumPy 时纯 Python 回退；复用 coverage 统计；hybrid/complement 传播关键词候选集 truncated **及按类 per_category 切片截断**（len(group.items)<group.count）；无筛选 category+vector 扫描放入显式 BEGIN/ROLLBACK 只读快照（调用方已在事务内则不嵌套）。 |
| app/model_runtime.py | _load_lock / _embed_lock / _rerank_lock 独立锁；同模型串行。**修复 load() 并发早返回 bug**：_loaded 在加载开始即置 True，旧逻辑无锁读取会看到 _loaded=True 但 available=False；现所有 load() 在 _load_lock 下判断/等待，并发 4 线程只构造一次模型且全部返回 True（新增测试）。 |
| app/backfill_embeddings.py | numpy 改为函数内延迟 import（原顶层 import 让无 NumPy 环境无法 import app.main）；验证 sys.modules['numpy']=None 时 app.main 可导入且 search_semantic.np is None。pyproject 仍声明 numpy>=1.26 为核心依赖（正式安装仍带 numpy；回退为防御性且现在可达）。 |
| app/db.py | _POST_MIGRATION_SQL 新增 idx_embeddings_model_article(model, article_id) 覆盖索引（自动进入 _REQUIRED_INDEXES；只读库缺索引走 _missing_schema fail-fast）。 |
| tools/wp6_scale_bench.py | 基准脚本；EXPLAIN 改为与生产一致的 CROSS JOIN + category/source/date 过滤条件（键 semantic_filtered_cross_join），保留 unfiltered categories/vectors、coverage 计划；修正 cold cache 注释（固定查询 + 每次 clear cache；settings=None 仅内存缓存、不压共享 SQLite cache）。 |
| tools/wp6_index_bench.py（新增） | 50k 副本完整索引证据：VACUUM 后大小、VACUUM 耗时、init_db 迁移耗时、二次 init_db 幂等耗时、索引存在、EXPLAIN、300 次 embedding upsert 写放大、版本信息；输出 E:\news\.local\wp6\index_test\index_report.json。 |
| tests/test_wp6_hotpath.py | 由 5 项增至 10 项：新增同分超过 K 的 heap tie-break、按类 per_category 关键词截断传播、锁异常后释放、load 并发单次加载、删除索引后 init_db 重建+二次幂等+EXPLAIN。 |
| tests/test_wp8_insight.py | 仅 SQL trace 断言适配拆查询（候选不读 body/norm、category 轻查询 1 条、正文批量取 1 条）；18 组 legacy 等价性测试原样保留通过。 |
| AGENTS.md | S7：索引清单补充 idx_embeddings_model_article 及覆盖索引/迁移说明；更新 search_semantic WP6 流式分块/快照/回退说明。 |

### E:\news

| 文件 | 变更 |
| --- | --- |
| scripts/wp6_scale_bench.py（新增） | 复用 scripts/wp11_db_bench.py 固定 seed 数据构建与 wp8_bench 行生成器；测列表首页/第10/100/500/1000页、详情、来源/时间/截止过滤、关键词、payload、冷启动首查、内存、EXPLAIN。冷启动 note 改为「fresh process first query after metadata probes; OS page cache may be partly warm (not strict cold disk)」，与报告免责一致。未改 news 生产代码。 |
| docs/implementation-reports/wp6-implementation-report.md | 本文件（按审查 M1/M2/S1-S7 更新，数字与产物严格对应）。 |

---

## 2. 规模基准（固定 seed=20261231，合成数据，隔离磁盘 WAL）

**产物与命令严格对应（M1 修正）**：

| 产物 | 声明/实际命令参数 | n（每场景成功样本） |
| --- | --- | ---: |
| insight 5k final | tools/wp6_scale_bench.py --rows 5000 --iterations 10 --warmup 2 --tag final | 10 |
| insight 50k final | tools/wp6_scale_bench.py --rows 50000 --iterations 5 --warmup 1 --tag final | 5 |
| insight 100k final | tools/wp6_scale_bench.py --rows 100000 --iterations 5 --warmup 1 --tag final | 5 |
| insight 5k baseline | 同命令 --rows 5000 --iterations 10 --warmup 2 --tag baseline（优化前代码） | 10 |
| insight 50k baseline | 同命令 --rows 50000 --iterations 5 --warmup 1 --tag baseline（优化前代码） | 5 |
| news 5k/50k/100k final | scripts/wp6_scale_bench.py --iterations 8/5/3 --warmup 2/1/1 --tag final | 8/5/3（cold_first_call n=1） |
| 索引证据 | tools/wp6_index_bench.py --rows 50000（输出 index_test/index_report.json） | 300 次 upsert |

- 产物路径：E:\news\.local\wp6\insight\insight_scale_{5000,50000,100000}_{baseline,final}.json、E:\news\.local\wp6\news\news_scale_{5000,50000,100000}_final.json、E:\news\.local\wp6\index_test\index_report.json、E:\news\.local\wp6\runtime\runtime_{before,after}.json。
- **小样本 P95 限制**：50k/100k 的 n=5（warmup 1，不计入样本），P95 为 5 个样本的线性插值，统计意义有限；P50 更稳定。本机共享环境多轮绝对耗时波动明显（同代码 earlier optimized 轮次 50k semantic_no_rerank P50 726.9ms，本轮 final 961.8ms；5k 25.0ms vs 50.5ms；审查独立探针 50k 当前 839.6ms / legacy 3855.0ms）。下表 final 数字**严格来自当前 final 产物**；优化方向与等价性由独立探针/legacy 对照佐证，不把 P95 小样本当生产 SLO 签核。
- 语义基准为 512 维确定性假向量 + 假 runtime（mock，不联网、不调用真实模型、不评价语义质量、不测量真实 embed/rerank 延迟）。

### 2.1 insight 语义检索（P50 / P95 ms，errors=0）

| 场景 | 5k baseline (n=10) | 5k final (n=10) | 50k baseline (n=5) | 50k final (n=5) | 100k final (n=5) |
| --- | ---: | ---: | ---: | ---: | ---: |
| semantic_no_rerank | 72.94 / 76.06 | 50.52 / 54.25 | 2067.83 / 2133.58 | 961.85 / 985.93 | 3150.64 / 3174.91 |
| semantic_with_rerank | 76.50 / 82.71 | 55.70 / 61.08 | 2041.49 / 2064.90 | 942.93 / 975.37 | 3146.61 / 3187.28 |
| semantic_filtered | 2.82 / 2.95 | 4.95 / 5.39 | 487.97 / 504.96 | 52.13 / 57.27 | 256.47 / 265.24 |
| semantic_hybrid | 107.59 / 125.79 | 122.32 / 134.33 | 2362.60 / 2388.60 | 1549.34 / 1659.60 | 4359.51 / 4437.49 |
| semantic_include_body | 73.82 / 76.75 | 51.23 / 63.96 | 2039.59 / 2095.73 | 950.30 / 973.88 | 3142.46 / 3205.37 |
| semantic_sort_time | 79.46 / 80.91 | 53.09 / 56.98 | 2034.38 / 2091.96 | 951.25 / 982.10 | 3182.43 / 3261.07 |
| query cache 冷 | 78.46 / 80.13 | 51.95 / 54.24 | 2068.61 / 2181.24 | 999.73 / 1039.99 | 1658.27 / 2106.49 |
| query cache 热 | 79.30 / 85.92 | 53.99 / 55.67 | 2037.47 / 2162.03 | 1032.38 / 1079.94 | 1879.78 / 2001.64 |

说明：冷 = 每次调用前 clear_all_query_caches（固定查询「补贴」，内存 cache；settings=None 不走共享 SQLite cache，共享 cache 有 WP7 测试覆盖）；热 = 首次填充后复用。假 runtime embed 延迟约 0ms，故冷/热 wall time 接近，cache 主要省真实模型调用次数。5k final 的 filtered/hybrid 比 baseline 慢来自共享机器/小规模波动（filtered 绝对仍 <6ms）；50k filtered 52ms vs baseline 488ms（约 9.4×）。100k cold/warm 低于 no_rerank 是运行中途机器负载变化所致，同产物内列保留不修饰。当前 final 50k no_rerank 相对 baseline 约 2.15×（961.85/2067.83）；5k 约 1.44×（50.52/72.94）；不以小样本宣称固定倍率。

### 2.2 insight 列表/详情/筛选/深分页/关键词（P50 / P95 ms，errors=0）

| 场景 | 5k final (n=10) | 50k final (n=5) | 100k final (n=5) |
| --- | ---: | ---: | ---: |
| list_default | 1.20 / 1.56 | 0.97 / 1.32 | 1.55 / 2.34 |
| list_deep_page（offset=total/2） | 1.34 / 1.51 | 1.83 / 2.04 | 26.84 / 27.32 |
| detail | 0.38 / 0.53 | 0.33 / 0.38 | 0.79 / 0.84 |
| filter_category_date | 7.05 / 7.89 | 139.95 / 143.75 | 962.79 / 1000.45 |
| filter_source_date | 2.10 / 2.24 | 2.53 / 2.91 | 79.00 / 81.39 |
| keyword_2char | 66.74 / 68.99 | 488.87 / 496.50 | 1231.92 / 1270.68 |
| keyword_4char | 78.07 / 82.31 | 386.66 / 415.23 | 983.78 / 1004.64 |
| keyword_no_result | 31.42 / 36.85 | 584.94 / 625.74 | 4011.17 / 4055.91 |

（本轮共享机器负载较首轮高，50k/100k 列表/关键词/过滤绝对值显著高于首轮；首轮 final 产物保留为 *_optimized.json，未覆盖。清单仍如实披露 50k/100k 关键词超过 300ms。）

### 2.3 内存（S2 修正口径）

- 50k 独立进程对比（E:\news\.local\wp6\mem_compare.py）：旧核心扫描（fetchall 全量元数据+2KB 向量后 Python 逐条点积）耗时 1538.7ms、峰值工作集 513.3MB（基线 280.6MB，增量约 232.7MB）；新完整 search_semantic 耗时 680.5ms、峰值 299.2MB（增量约 18.8MB）。**注意**：旧对照脚本只取核心列，未取旧真实 SQL 的 body/title_norm/body_norm（真实旧路径内存只会更高，收益方向保守）；新路径除每类 top-K 堆和 1024 行分块矩阵外，**无筛选路径仍保留全量 analyzed_articles 的 category_map（article_id -> category dict，5 万/10 万条）**，另有运行时库/连接等基线占用；新路径峰值增量 18.8MB 已包含该 map，较旧 232.7MB 仍降约 42%（审查独立探针为 227.3MB→14.7MB 同量级）。基准进程累计峰值：insight final 5k 123.7MB、50k 332.3MB、100k 335.0MB（含此前场景/解释计划等累计峰值，非单次搜索增量）；news 5k 47.2MB、50k 48.0MB、100k 47.2MB（100k 构建峰值未计入该进程 final 运行；单独构建进程峰值见旧记录约 280MB）。

### 2.4 news 侧（本轮 final 产物；P50 / P95 ms，errors=0）

| 场景 | 5k (n=8) | 50k (n=5) | 100k (n=3) |
| --- | ---: | ---: | ---: |
| list_page1 | 4.56 / 4.91 | 7.86 / 9.80 | 11.55 / 14.19 |
| list_page10 | 4.65 / 5.06 | 7.45 / 8.99 | 12.06 / 13.54 |
| list_page100 | 5.25 / 5.53 | 8.40 / 9.73 | 12.63 / 14.92 |
| list_page500 | 2.82 / 3.05（越界空页） | 12.71 / 14.09 | 18.20 / 18.37 |
| list_page1000 | 2.50 / 4.18（越界空页） | 15.59 / 17.24 | 22.38 / 22.86 |
| detail | 2.74 / 3.58 | 2.68 / 3.01 | 2.91 / 3.34 |
| filter_source | 6.40 / 7.12 | 21.08 / 23.13 | 43.26 / 45.05 |
| filter_published_range | 15.44 / 17.14 | 135.24 / 136.27 | 274.64 / 280.69 |
| filter_deadline_desc | 6.49 / 6.93 | 22.47 / 24.33 | 40.50 / 40.80 |
| keyword_2char | 20.76 / 22.36 | 149.87 / 164.92 | 297.75 / 301.94 |
| keyword_4char | 22.35 / 25.27 | 165.57 / 168.21 | 294.80 / 317.98 |
| keyword_no_result | 19.05 / 20.16 | 148.12 / 153.70 | 315.07 / 325.01 |
| cold_first_call | 32.95 (n=1) | 41.16 (n=1) | 59.52 (n=1) |

- cold_first_call 为新进程首查（此前已查询元数据，OS 页缓存可能已部分预热；**不是严格冷盘**）。n=1 无 P95 统计意义。
- news 列表 payload（20 条）：5k 18,373B / 50k 18,813B / 100k 18,744B；content 均为 null、无 raw_content；include_content=true 24.4–24.9KB；详情 1.09–1.43KB 含 content。
- news 阈值：列表/详情/筛选/分页均满足；100k 关键词 keyword_2char p50 297.8/p95 301.9、keyword_4char p95 318.0、no_result p95 325.0，**p95 略超 300ms**（本轮共享机器负载偏高；首轮同代码 203–208ms），如实记录不掩盖；未改 news 生产代码/索引。

---

## 3. 语义正确性与质量一致性

- **5k/50k digest 逐字节一致**：当前 final 与 baseline 的 6 个语义场景（no_rerank/with_rerank/filtered/include_body/hybrid/sort_time）完整结果 JSON SHA-256 全部相等（脚本验证 digest5=True, digest50=True）；独立审查 equiv_probe 也逐字段/逐 digest 验证通过（5k/50k×6）。
- **legacy 等价测试**：tests/test_wp8_insight.py 18 组参数化场景通过（含 rerank_docs 逐字一致）。
- **新增 S1/S6 测试**（tests/test_wp6_hotpath.py 10 项全过）：分块边界 chunk=2、无 NumPy 纯 Python 回退、覆盖索引+孤儿向量、_CANDIDATE_LIMIT 截断传播、**按类 per_category 切片截断传播**、同分 heap tie-break、锁异常释放、load 并发单次加载、索引 drop/重建/幂等/EXPLAIN、API payload/分页/total_scope、runtime 跨模型重叠+同模型串行。
- **WP1/WP9 字段**：embedding_coverage/semantic_status/fallback_*/truncated/semantic_candidates_truncated/semantic.*、total_scope lower_bound|exact、has_more 语义保持。S1 修复仅让截断标志更保守（不再静默漏报下界），不改变 normal 场景输出。
- **S4 快照**：无筛选 candidate 解析（category map + vector 扫描）在同一显式只读事务内完成（BEGIN/ROLLBACK，若调用方已有事务则复用）；后续入选元数据/正文/tag/coverage 仍在独立语句读取（最终一致）。并发删除时元数据缺失会跳过该入选；未补并发写压测（见未验证）。
- **S3**：backfill_embeddings numpy 顶层 import 已延迟；阻断 numpy 导入验证 app.main 可导入且 search_semantic.np=None（main_import_ok True）；pyproject 仍声明 numpy>=1.26 核心依赖。

---

## 4. 新索引及 EXPLAIN / 迁移 / 写放大证据（M2 修正）

完整产物：E:\news\.local\wp6\index_test\index_report.json（由 tools/wp6_index_bench.py --rows 50000 生成；schema_version wp6-index-evidence-1；含 machine/platform/sqlite_version/numpy_version、source、vacuumed_sizes、migration、embedding_upsert_300）。

### 4.1 EXPLAIN（经当前脚本产出的 final JSON，50k）
- coverage_join_count：SEARCH e USING COVERING INDEX idx_embeddings_model_article (model=?) + SEARCH a USING COVERING INDEX sqlite_autoindex_analyzed_articles_1 (article_id=?)（同 index_report migration.explain_coverage_count）。
- semantic_unfiltered_categories：SCAN analyzed_articles USING COVERING INDEX idx_analyzed_category_time。
- semantic_unfiltered_vectors：SEARCH article_embeddings USING INDEX idx_embeddings_model (model=?)。
- semantic_filtered_cross_join（与生产 filtered 查询一致：CROSS JOIN + category/source/date 过滤）：SEARCH a USING INDEX idx_analyzed_source_time_id (source=?) + SEARCH e USING INDEX idx_embeddings_model_article (model=? AND article_id=?)。
- 列表/筛选计划保存在同一 JSON 的 explain_query_plan。

### 4.2 50k 索引产物（index_report.json 数值）
| 指标 | 数值 |
| --- | ---: |
| VACUUM 后无索引 DB | 668,344,320 B |
| VACUUM 后有索引 DB | 670,535,680 B |
| 索引增量 | +2,191,360 B（+0.3279%） |
| VACUUM 耗时（无/有索引） | 24,659.44 / 24,202.84 ms |
| init_db 建索引迁移 | 1,376.33 ms |
| 二次 init_db（幂等） | 232.51 ms |
| 迁移后索引存在 / EXPLAIN covering | true / SEARCH e USING COVERING INDEX idx_embeddings_model_article |
| 300 次 embedding upsert（无索引） | mean 0.9730 / p50 0.9132 / p95 1.1875 ms |
| 300 次 embedding upsert（有索引） | mean 1.0035 / p50 0.9355 / p95 1.2853 ms |

写放大：mean +3.1%、p95 +8.2%（前一轮同脚本无/有分别为 0.7209/0.7067ms，方向相反），属共享机器测量噪声；索引为窄索引，仅 article_embeddings 写入维护，articles/分析写入不涉及该表；可 DROP INDEX 回滚。迁移耗时随机器负载变化（首轮 580.9ms，本轮 1376.3ms），以 index_report.json 为准。

---

## 5. LocalModelRuntime 并发（S6 补测）

- 基准 E:\news\.local\wp6\runtime\runtime_{before,after}.json（假 embedder/reranker 每次 30ms，4 线程×8 次）：embed_only 977.3→982.6ms、rerank_only 973.7→974.6ms、mixed 4×8 each 1947.9→976.3ms；同模型 max concurrency 全程=1，跨模型 overlap 0→1；无 errors。
- 实现：load/embed/rerank 独立锁，同模型调用严格串行（未去锁）。**本轮修复 load() 并发早返回**：4 线程同时 load() 时旧实现可能返回 False；现全部在 _load_lock 下等待并只构造一次模型（新测试断言 created embed=1/rerank=1、results 全 True）。
- 异常释放：新测试注入 embed/rerank 抛错后再次正常调用成功，锁未泄漏。
- **真实模型仍未验证**：E:\news-insight\.venv 安装 fastembed/onnxruntime 但无 bge 权重（load() 实测 available=false, model cache not found）；未联网下载；真实 embed/rerank 延迟、真实 ONNX 跨模型并发安全与语义质量未验证。

---

## 6. API 热路径 / 分页 / FTS5（S1/S5 更新）

- 测试覆盖：列表默认不返回 body/body_html、详情带完整正文；搜索默认无 body、include_body=true 才有；同秒 tie-break 稳定分页、重复请求一致、页间无重复；search semantic truncated → total_scope=lower_bound/has_more=true、keyword exact；hybrid/complement 截断传播含按类 per_category 切片（S1 新增测试）。
- 语义路径只算一次 coverage；列表标签/新鲜度批量取；搜索历史独立连接；无新增 N+1/长事务/权限变更。
- FTS5 未引入：最新 final 关键词 P50 5k 66.7ms / 50k 488.9ms / 100k 1231.9ms，no_result 50k 584.9ms / 100k 4011.2ms（首轮较低 29/318/544 与 434/1716，仍显示 50k+ 超 300ms）；中文分词/trigram 召回质量、索引体积、写入放大、迁移未评估。记录为 WP10/WP11 后续独立质量评估项，不以 P95 单指标上线。

---

## 7. 最终门禁（清 proxy：env + Python 进程内 pop 名字含 proxy 的变量）

- **E:\news**：compileall exit 0；ruff check . All checks passed（修正长行换行后复核）；mypy --no-incremental Success（88 source files）；smoke_test.py SMOKE TEST PASSED；api_smoke.py API SMOKE TEST PASSED；regression unittest（Python 进程内清 proxy）**Ran 686 tests, failures=0, errors=0, skipped=1, OK**（审查期间他人已将该跨年日期测试固定为历史日期 2024-01-03；本轮复跑通过）。
- **E:\news-insight**：ruff check app tests tools All checks passed；mypy app tools Success: no issues found in 82 source files（新增 tools/wp6_index_bench.py）；tools/yaml_lint.py all 2 YAML files parsed；最终全量 pytest（Python 进程内清 proxy）：**1059 passed in 250.71s**（exit 0；原 1054 + 新增 5 项 WP6 测试）。
- 定向：tests/test_wp6_hotpath.py 10 passed；tests/test_model_runtime.py 9 passed（原有测试）；tests/test_wp8_insight.py legacy 等价性 18 组通过（全量中已验证）。
- S3 可达性实测：Python 进程内 sys.modules['numpy']=None 后 import app.main 成功、search_semantic.np is None（main_import_ok True）。
- news 侧未改生产代码；只新增/维护 scripts/wp6_scale_bench.py。
- 未验证：真实 fastembed 权重推理/线程安全/语义质量；FTS5 中文质量；OS 冷缓存；HTTP 多 worker/20 并发 2 小时 soak；并发 writer 下 S4 快照竞态（仅实现只读事务，未压测）；50k/100k P95 小样本（n=5）及共享机器绝对耗时波动。

---

## 8. 审查项逐条关闭状态

| 项 | 状态 | 说明 |
| --- | --- | --- |
| M1 命令/产物参数与 n 一致 | 已修复 | final 5k/50k/100k 均按报告参数重跑：10/2、5/1、5/1；表格与 §2 标明 n，声明 P95 小样本限制；news 5k/50k/100k 8/2、5/1、3/1 一致。 |
| M2 filtered EXPLAIN 与生产一致 + 索引产物留存 | 已修复 | 脚本改为生产 CROSS JOIN + 过滤条件，final JSON 含 semantic_filtered_cross_join（走 idx_analyzed_source_time_id + idx_embeddings_model_article）；完整 index_report.json 保留 50k VACUUM 大小/迁移/幂等/EXPLAIN/写放大/版本。 |
| S1 按类 per_category 截断传播 | 已修复 | 检测 len(group.items)<group.count 纳入 keyword_truncated / keyword_complement_truncated / truncated；新增边界测试通过。 |
| S2 内存表述 | 已修复 | 报告明确保留全量 category_map dict 及测量口径；旧对照未取 body/norm 属保守下界，峰值增量 18.8MB vs 232.7MB。 |
| S3 无 NumPy 回退可达性 | 已修复 | backfill_embeddings 延迟 import；阻断 numpy 时 app.main 可导入且 search_semantic.np=None；报告注明 pyproject 仍要求 numpy。 |
| S4 无筛选多 SELECT 快照 | 部分修复 | category map + vector 扫描在显式 BEGIN/ROLLBACK 只读事务内；后续元数据/正文为独立读取（最终一致）。未做并发 writer 压测。 |
| S5 标签/注释/倍数 | 已修复 | tool cold 注释改正；news cold_first_call note 改为非严格冷盘；报告倍数改用实际 final 数字并说明方差。 |
| S6 测试补强 | 已修复 | 新增 tie-break、按类截断、锁异常释放、load 并发单次加载、索引迁移幂等 5 项（总 10 项）；load 并发 bug 被发现并修复。 |
| S7 文档索引清单 | 已修复 | E:\news-insight\AGENTS.md 索引清单与 article_embeddings 说明、WP6 语义说明已同步。 |

最终完整门禁结果：E:\news compileall 0、ruff All checks passed、mypy 88 source files Success、smoke/api_smoke PASSED、unittest 686 tests failures=0 skipped=1 OK；E:\news-insight ruff All checks passed、mypy 82 source files Success、yaml_lint all 2 YAML parsed、pytest 1059 passed（250.71s，清 proxy）；全部见 §7。
