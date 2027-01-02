# WP8 insight 侧独立只读审查报告

- 任务：Timeline `tree=tree-beec32e3d5753222` / shared task `task-43`（独立只读审查 WP8 insight 优化）
- 审查对象：`E:\news-insight` 的 WP8 改动（`app/db.py`、`app/search_semantic.py`、`tools/wp8_insight_bench.py`、`tests/test_wp8_insight.py`、`tests/tools/test_wp8_insight_bench.py`）
- 依据：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md` §WP8（308–322）、`E:\news\docs\implementation-reports\wp8-db-search-audit.md` §5 P1-A/P1-B、§6、§7、`E:\news-insight\docs\implementation-reports\wp8-insight-report.md`
- 约束：只读审查；未修改代码/配置/生产/提交；未联网/调 LLM/访问生产库；唯一写入为本文件；临时脚本与临时 DB 均在 `%TEMP%` 并在脚本内清理，未回显真实正文/密钥。
- 核验窗口：2026-12-31 01:31–01:39 +08:00（文件哈希在窗口首尾一致）。

## 0. 结论

**PASS**（无 Must 项；4 条 Should/观察项见 §5）。

实际执行证据：全量 `pytest` **718 passed**（115.91s）、WP8 专项 **29 passed**（27+2，5.28s）、`ruff` All checks passed、`mypy` 50 files 无问题；独立 `git HEAD` 旧语义实现对照 20 组场景逐字典一致；只读缺索引/完整只读/可写升级幂等/offset 短路/EXPLAIN 命中全部复现；5000 条隔离基准独立复跑退出 0、正确性断言全过、库体积增量与实现报告逐字节一致。

## 1. 核验快照（核验时点）

- 仓库 HEAD：`2a4c55cf64e6b743396b82924d0f2fb8f58be3ef`（工作区含 WP1–WP4/WP8 未提交改动）。
- 文件 SHA-256 前 16 位 / 字节 / 修改时间（01:31 与 01:38 两次一致）：
  - `app/db.py` `A0B287F5869F68CE` / 151003 / 2026-12-31 01:14:31
  - `app/search_semantic.py` `B261561C1ED94DF3` / 21186 / 2026-12-31 01:14:38
  - `tests/test_wp8_insight.py` `09DD3D196D3A798A` / 32262 / 2026-12-31 01:19:46
  - `tests/tools/test_wp8_insight_bench.py` `7D23138D7C9766A0` / 4055 / 2026-12-31 01:20:12
  - `tools/wp8_insight_bench.py` `94FC6F611427E080` / 37047 / 2026-12-31 01:29:46
  - `app/extraction.py`（WP5 可能改动）`1F76DE7BFEF633F9` / 42901 / 2026-12-30 22:32:02——核验窗口内未变化，未将 WP5 临时改动计入 WP8。
- 环境：Windows AMD64、16 CPU、Python 3.14.7、SQLite 3.50.4。

## 2. 全量门禁（清代理后实际运行）

在 Python 进程内清空所有大小写代理变量（不依赖 PowerShell `$env:HTTP_PROXY=''`）：

```powershell
$env:PYTHONUTF8='1'; $env:PYTHONDONTWRITEBYTECODE='1'
.venv\Scripts\python.exe -c "import os,sys; [os.environ.pop(k,None) for k in list(os.environ) if 'proxy' in k.lower()]; import pytest; sys.exit(pytest.main(['-q','-p','no:cacheprovider']))"
```

| 门禁 | 命令 | 实际结果 |
| --- | --- | --- |
| 全量单测 | 上述 pytest | **718 passed in 115.91s** |
| WP8 专项 | 同上 + `tests/test_wp8_insight.py tests/tools/test_wp8_insight_bench.py` | **29 passed in 5.28s**（27+2） |
| lint | `.venv\Scripts\ruff.exe check app tests tools` | All checks passed!（exit 0） |
| 类型 | `.venv\Scripts\mypy.exe app tools` | Success: no issues found in 50 source files（exit 0） |

测试弱化检查：`git diff -- tests/` 中被删除的断言仅涉及 checklist/pipeline 等非 WP8 改动；`tests/test_semantic_search.py` 仅新增 WP2 价值分过滤测试；WP8 新增测试无 skip/xfail。全量 718 与实现报告一致（报告 128.03s，本次 115.91s，耗时差异属环境波动）。

## 3. 静态与行为审查要点

### 3.1 表达式复合索引（`app/db.py:552-563`）

- 4 条索引均由 `_TIME_EXPR` 常量拼接，`sqlite_master.sql` 实际为 `COALESCE(NULLIF(published_at_utc, ''), published_at) DESC, article_id DESC`，与 `_LIST_ORDERS['published_desc']`（`app/db.py:1772-1773`）一致；`industry` 索引表达式 `COALESCE(industry, '')` 与 `list_analyzed` 的 `COALESCE(a.industry, '') IN (...)` 一致。
- 用 `list_analyzed` 实际 trace 出的 SQL 做 EXPLAIN（非测试内手写 SQL）：单值过滤全部命中新索引且无 `TEMP B-TREE`；删除 4 条新索引后同一 SQL 退回 `TEMP B-TREE` 或 `SCAN ... recency_utc`：

| 场景 | 无新索引 | 有新索引 |
| --- | --- | --- |
| category+date | `SEARCH ... idx_analyzed_category | TEMP B-TREE` | `SEARCH ... idx_analyzed_category_time` |
| source+date | `SEARCH ... idx_analyzed_source_time | TEMP B-TREE` | `SEARCH ... idx_analyzed_source_time_id` |
| band（value_active） | `SEARCH ... idx_analyzed_value_band | TEMP B-TREE` | `SEARCH ... idx_analyzed_band_time` |
| industry | `SCAN ... idx_analyzed_recency_utc` | `SEARCH ... idx_analyzed_industry_time (<expr>=?)` |
| category + min_relevance | `TEMP B-TREE` | `idx_analyzed_category_time`，无 TEMP B-TREE |

- 未改变默认列表/第 10 页计划（仍 `idx_analyzed_recency_utc`），未改 `user_version`（仍 2），未删除旧索引。
- **限制（非阻断，见 S1）**：单值 `IN (?)` 才走新索引；多值 `category/source/industry IN (?,?)` 仍出现 `USE TEMP B-TREE FOR ORDER BY`（category/source 用旧单列索引，industry 用新索引但排序临时树）；`sources` 含 `__unlabeled__` 混选时 `SCAN idx_analyzed_recency_utc`。结果正确、无退化，但与单值场景的收益不同；报告只声称覆盖的四个单值场景，未过度声明。

### 3.2 只读索引校验与升级（`app/db.py:815-855, 746-792`）

- 新建库：`_REQUIRED_INDEXES` 25 条全部存在，`_missing_schema()` 返回 `[]`。
- 只读缺索引：临时库删除 `idx_analyzed_band_time`、切 `journal_mode=DELETE` 并置只读后调用 `init_db`，抛出 `RuntimeError`：`只读数据库 schema 落后，缺少: 索引 idx_analyzed_band_time：无法提供服务...`；名称与修法均明确。
- 只读完整库：置只读后 `init_db` 正常通过。
- 可写旧库：删除 4 条新索引后 `_missing_schema` 精确列出 4 条；`init_db` 一次恢复全部 4 条，连续重复调用幂等；表/其它索引对象不变、数据行数不变、`user_version=2` 不变。既有 WP3/WP4 表与索引在 `init_db` 前后保留（全量测试含 WP3/WP4 全绿）。
- **缺口（非阻断，见 S2）**：`_REQUIRED_INDEXES` 仅解析 `_POST_MIGRATION_SQL`，`SCHEMA_SQL` 中定义的索引（如 `idx_tags_tag`）不在校验内。实测只读库删除 `idx_tags_tag` 后 `init_db` 静默启动、`_missing_schema=[]`、索引仍未恢复；这是既有设计边界，不影响 WP8 新增 4 条索引的验收。

### 3.3 `list_analyzed` offset 短路（`app/db.py:1896-1900`）

360 行临时库 trace 实测：

- `offset==total(360)` 与 `offset=9999`：均只执行 1 条 `SELECT COUNT(*)`，无 `LIMIT`，返回 `rows=[]`、`total=360`。
- `offset=359`（total-1）：返回 1 行，且等于全量排序快照 `snapshot[359:]`；未被短路吞掉。
- 日期过滤且窗口无命中（total=0）：执行 2 条 COUNT（total 与 undated），无分页 SELECT，返回 `rows=[]`、`total=0`、`undated=7`（与独立 SQL 一致）。
- 空 rows 无 tags（tags 由 rows 自然产出）；`/v1/articles` 响应形状（`data/meta.total/limit/offset/undated_excluded/as_of/latest_analyzed_at/sort`）由 `tests/test_wp8_insight.py:294-316` TestClient 用例覆盖并通过；`recommend`/relevance 路径不受影响。

### 3.4 语义检索去 body（`app/search_semantic.py:218-243, 327-435`）

独立对照方法：用 `git show HEAD:app/search_semantic.py` 载入改动前真实模块（不是复用仓库测试内的复制函数），在同一临时库对 20 组场景分别运行新旧实现并逐字典比较（新实现仅剔除其它 WP 新增的 6 个 `value_*` 展示字段）：

- 场景：default / include_body / rerank / rerank 失败降级 / per_category 上限 / rerank_max_per_category 截断 / 分类/来源/多来源/行业/日期/min_relevance/组合/空分类过滤 / published_desc / published_asc / rerank_min_score 截断 / 空查询 / hybrid / hybrid 重排失败异常。
- 结果：**20/20 输出完全一致**（分数、排序、分组、`total/count/truncated/undated_excluded/semantic`、`include_body` 字段有无与值均一致）；`rerank` 传入文档逐字一致；异常场景新旧均抛同一 `SemanticSearchUnavailable`。
- trace 断言：首轮候选 SQL 仅 1 次、SELECT 列表不含 `a.body/a.title_norm/a.body_norm`；正文补取 1 次，参数 ID 集合与入选集合完全相等（6=6），所有返回项带 body（`include_body=True`）；`include_body=False` 时输出无 `body` 键。
- 分批：构造 91 类×6=546 篇全部入选，正文查询分 2 批（500+46），所有入选均补全 body，输出与旧实现完全一致（覆盖 `>500` 分批，仓库测试未覆盖此边界）。
- 观察（S5）：候选查询与正文补取是 autocommit 连接上的两条 SELECT，非同一读事务；并发写入在两句之间改 body 时，重排/include_body 可能看到新正文而 cosine 来自旧向量。属低概率瞬时不一致（embedding 本就异步更新），不阻断。

## 4. 5000 条隔离基准独立复跑

命令（E:\news-insight，`--no-files` 不写仓库文件）：

```powershell
.venv\Scripts\python.exe tools\wp8_insight_bench.py --rows 5000 --seed 20261230 --iterations 20 --warmup 2 --write-rounds 20 --no-files
```

- 退出 0；`correctness.passed=true`；`write_batch.inserted_rows=200`、`replay_idempotent=true`、`tags_replaced_not_accumulated=true`、`extractions_present=true`。
- 隔离：`tempfile` 临时库；确定性 8 维假向量（报告明确标注非语义质量评估）；脚本及 `generate_perf_dataset.py` 无网络/LLM 调用；输出目录守卫拒绝仓库 `data/data_live/backups/.env` 与非 `.local` 的仓库内路径。报告 JSON/MD 仅聚合指标/EXPLAIN/计数，测试断言不含合成正文、标题、URL、筛选词。
- 库体积：`46,137,344 → 48,271,360 bytes`（+2,134,016 / +4.62%），与实现报告完全一致。
- 本轮独立测得（ms，20 采样；before=同代码+去掉 4 条新索引的库）：

| 场景 | before median / p95 | after median / p95 |
| --- | ---: | ---: |
| list_default | 0.7704 / 0.8175 | 0.4287 / 0.8532 |
| list_page10 | 0.7839 / 0.8337 | 0.4312 / 0.6318 |
| filter_category_date | 2.5561 / 4.5193 | 2.5360 / 4.9272 |
| filter_source_date | 0.8642 / 1.4238 | 0.6822 / 0.7985 |
| filter_band | 1.8027 / 2.3431 | 0.4676 / 0.5866 |
| filter_industry | 1.8953 / 3.6183 | 0.5216 / 0.7488 |
| offset_past_end_new（短路路径） | 0.0077 / 0.0110 | 0.0089 / 0.0093 |
| offset_past_end_legacy_select（旧等价 SELECT） | 0.1415 / 0.2046 | 0.1533 / 0.2037 |
| semantic_candidates_light | 31.6119 / 42.7416 | 30.9241 / 37.2107 |
| semantic_candidates_with_body | 73.9395 / 90.0612 | 70.1442 / 81.9305 |
| batch_write_10 | 6.6266 / 27.5725 | 7.1982 / 9.0660 |
| keyword_2char / 4char / no_result | 35.39 / 38.79 / 17.26 | 36.98 / 41.59 / 16.80 |

- 解读与报告一致：band/industry/source 明确收益（带宽/体积/写放大代价可接受：批写 median +8.6%，库 +4.62%）；category+date 在噪声内（本次略快 0.02ms，报告轮次略慢 0.18ms），均远低于 500ms 目标；offset 短路仅 1 条 COUNT（约 0.009ms）对比旧等价 SELECT（约 0.15ms）；语义候选去 body 后（约 31ms）显著低于含 body（约 70–74ms），但基准只测 SQL 形状，不含 Python cosine/真实 embed/rerank。
- 说明（S4）：基准中 `before` 是“新代码 + 旧索引集”，不是旧代码；`offset_past_end_new` 的 before/after 都是短路路径；`semantic_candidates_*` 是手写镜像 SQL 而非调用 `search_semantic`。实现报告正文有解释，但工具生成的 Markdown 标题未写明，建议补一句口径说明。

## 5. Should / 观察项（均非阻断）

- **S1 多值过滤未受益**（`app/db.py:556-563, 1850-1867`）：`category/source/industry` 传多值时 EXPLAIN 仍 `USE TEMP B-TREE FOR ORDER BY`，含 `__unlabeled__` 的 source 混选退回 recency 扫描。结果与 total 正确；建议在报告/索引注释中写明单值收益范围，后续如有生产多选热点再评估（如按选择值拆分 UNION ALL 或保持现状）。
- **S2 SCHEMA_SQL 索引未纳入只读校验**（`app/db.py:815-827, 848-854`）：`_REQUIRED_INDEXES` 仅解析 `_POST_MIGRATION_SQL`；实测只读缺 `idx_tags_tag` 静默启动。建议后续从 `SCHEMA_SQL`+`_POST_MIGRATION_SQL` 联合推导（或文档明确只保证 `_POST_MIGRATION_SQL` 索引）。WP8 新增 4 条索引均已覆盖。
- **S3 测试可再增强**（`tests/test_wp8_insight.py`）：(a) `:727-786` rerank/hybrid 场景未断言 `semantic.reranked is True`（若候选数变化导致重排降级，旧/新会同样降级而测试仍通过）；(b) `:789-834` 未覆盖 >500 入选分批（本次独立验证 546 入选=500+46 通过）；(c) `:214-238` EXPLAIN 用拼装 SQL，而非 trace 实际 `list_analyzed` SQL（本次独立 trace 验证一致）；(d) `:435-721` 旧实现副本复用当前 `sl._ITEM_FIELDS/_common_filter_clauses`，共享 helper 改动不会被该对照捕获（WP8 仅改正文取回，已由本次 `git HEAD` 独立对照补足）。
- **S4 基准口径/覆盖**（`tools/wp8_insight_bench.py:200-216, 291-329, 807-854`）：生成的 Markdown 建议注明 before=同代码旧索引集、语义候选为裸 SQL 形状（不含 cosine/rerank/真实模型）；如需验收完整语义路径，另补调用 `search_semantic` 的场景。
- **S5 读快照一致性（观察）**（`app/search_semantic.py:427-435`）：两段式查询在并发写 body 时非同一快照；如需严格等价旧单查询快照，可在同一读事务内执行（低优先级）。

## 6. 复核范围与未做项

- 未执行真实 LLM/embedding/rerank 模型质量评估、HTTP 20 并发、2 小时稳定性、生产备份副本迁移耗时/锁时间（实现报告 §5 已列为未完成项，超出本次只读审查与授权）。
- 未修改任何仓库文件（除本报告）、未触碰生产 `E:\newsdocker\v3`、未读取 `.env`/生产 DB。
- 临时脚本：`%TEMP%\wp8_review_check.py`、`%TEMP%\wp8_followup.py`、`%TEMP%\wp8_ro_schema_index.py`（均在仓库外，临时 DB 已清理）。
