# WP5 缓存、输入预算、embedding 可重试阶段与近重复提示实施报告（2026-12-31）

## 交接摘要

- **WP 编号 / owner**：WP5 / `wp5-cache`（lead 调度；共享任务 `task-28`）。
- **开始 HEAD + 工作区状态（摘要）**：`E:\news-insight` HEAD `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef`，分支 `feat/semantic-search`；开始时工作区有 110 项未提交/未跟踪改动（既有 WP1–WP10 实现），按 WP0 记录保护，未 reset/clean/commit/push，未覆盖既有 dirty 改动。
- **结论**：既有 WP7 实现（阶段缓存七要素键、输入预算/分段、近重复提示、WP1 embedding 补偿与 stage embedding 可重试）经核对基本满足 WP5 要求；本轮补齐并验证了 4 个实际缺口：①query embedding 跨 uvicorn worker 共享缓存与跨 worker 命中率观测（SQLite，不引入 Redis）；②按 stage 统计“避免的 provider attempts / 估算 tokens”与 hit latency；③`prune` 清理过期共享 query 向量；④extraction stage 结果/缓存保留 evidence 原文 span。另补 3 个针对性测试。
- **是否触碰生产**：**否**。未修改 `.env`、生产 DB、容器、调度器/worker、生产配置；未向生产发请求；未启用 `STAGE_QUEUE_MODE=worker` 或任何规则/预算开关。

## 修改文件与行为变化

| 文件 | 变更 |
|---|---|
| `app/query_cache.py` | 新增共享 SQLite query embedding 缓存：`query_embedding_cache` 表读写、`<f` BLOB 向量校验、TTL+LRU 上限、损坏/过期回退重算、每次逻辑查询写入带 `worker_id` 的 `query_embedding` 指标事件（只存 hash 前缀，不存 query 原文）；`query_cache_stats(conn=...)` 聚合进程内与跨 worker 命中率/延迟/worker 分桶；`embed_query_vector` 支持 `settings/shared_conn`，共享 DB 只读/繁忙/不可用时静默退化到进程内缓存+模型计算 |
| `app/stage_cache.py` | 命中事件记录 `worker_id`、`avoided_attempts`、`avoided_tokens`；新增 `estimate_avoided_tokens()` 与 `cache_stats()["savings"]`（按 stage 汇总 avoided provider attempts / 估算 input tokens，并明确 `estimate_basis`）；`store_stage_cache` 持久化 `avoided_tokens_est`；`prune_stage_cache` 清理过期 `query_embedding_cache` 行 |
| `app/db.py` | additive schema：新表 `query_embedding_cache` + 3 个索引；`stage_cache.avoided_tokens_est`、`stage_cache_events.worker_id/avoided_attempts/avoided_tokens` 列（新库建表与老库 `_migrate_columns` 补列双路径） |
| `app/settings.py` | 新增 `QUERY_EMBED_CACHE_SHARED_ENABLED`（默认 1）；其余 WP5/缓存开关保持既有默认 |
| `app/search_semantic.py` | `search_semantic(..., settings=None)` 透传 settings、请求只读连接与 namespace 到 query cache |
| `app/main.py` | `/v1/search` 调用语义检索时传 `settings=s`，启用共享 query 缓存（`/v1/stats/llm` 经 telemetry 展示共享指标） |
| `app/stage_worker.py` | stage 成功写缓存时计算并传递 `avoided_tokens_est`（基于该 stage 生效预算与标题/正文 char/2 估算） |
| `app/stage_queue.py` | `store_stage_cache` 调用透传 `avoided_tokens_est` |
| `app/stage_executors.py` | extraction stage 结果字段保留可选 `evidence_span={start,end}`（原文范围，供缓存结果回溯原文，不存全文） |
| `app/telemetry.py` | `/v1/stats/llm` 的 `stage_cache.query_embedding` 传入 DB 连接，暴露共享/跨 worker 命中率与增量收益 |
| `tools/wp7_cache_report.py` | 报告工具默认聚合共享 query 缓存指标；summary 增加 cross-worker hit rate、worker 数、avoided attempts/估算 tokens |
| `docker-compose.yml`、`.env.example` | 透传/说明 `QUERY_EMBED_CACHE_SHARED_ENABLED`（默认 1） |
| `tests/test_wp7_embeddings.py` | 新增 `test_shared_query_cache_cross_worker_metrics_ttl_corrupt_and_privacy`、`test_search_semantic_cross_worker_shared_query_cache` |
| `tests/test_wp7_cache.py` | 新增 `test_stage_cache_savings_by_stage_and_evidence_span_persisted` |

未修改：`E:\news`（除本报告）、`E:\insight-web`、`E:\androidapp`；未修改生产 `.env`/DB/容器。

## 缓存键 / 失效矩阵

### Stage cache（`stage_cache`）

| 键组成 | 来源 | 变化时的行为 |
|---|---|---|
| `CACHE_VERSION` | `wp7-stage-cache-v1` | 升级自动 miss |
| `namespace` | 分析契约 namespace | 隔离不串用 |
| `content_hash` + `hash_version` | WP3 分析输入快照（含标题/正文/发布时间/来源） | 正文或元数据变化自动 miss |
| `stage` + `stage_version` | WP4 stage 版本 | stage 版本升级自动 miss |
| `schema_version` | 各 stage vocab/schema 文件摘要（`stage_schema_version`） | schema/词表变更自动 miss |
| `prompt_version` | 各 stage prompt 版本（`stage_prompt_version`） | prompt 变更自动 miss |
| `model_version` | LLM/本地 embedding 模型配置 | 模型变更自动 miss |
| `config_hash` | 输出相关非敏感配置摘要（预算/规范化/引擎路由/温度/阈值等；不含 secret） | 配置变化自动 miss |

- 存储内容：仅 schema 校验通过且主引擎（`llm` 或 `normalize`）非降级结果 + engine metadata（meta 禁止 body/prompt/secret 等键并 4KiB 上限）；不存 prompt/正文/密钥。
- 失效路径：TTL 过期（读到即删并计 `expired`）、`STAGE_CACHE_TTL_SECONDS=0` 显式禁用（不读存量）、容量上限（`max_entries` + `max_bytes` 按 `COALESCE(last_hit_at, created_at)` LRU 淘汰）、损坏 JSON/hash 不匹配/校验失败/非主引擎降级行（读到即删并 `corrupt`/`invalidate`/`fallback` 事件，回退正常执行）、删除/保留期级联（`stage_cache_articles` 关联，`prune_old_data` 删除仅剩该文章引用的 cache 条目与 near-duplicate hints；共享条目保留，移除关联）、隐私清理 API `purge_stage_cache` / `delete_article_cache` 可用。

### Query embedding cache（进程内 + 共享 SQLite）

| 键组成 | 变化时 |
|---|---|
| `model`（请求 embedding 模型）+ `embed_model`（runtime 模型） | 自动 miss |
| `preprocess_version`（`QUERY_EMBED_PREPROCESS_VERSION`，默认 `wp7-query-v1`） | 自动 miss |
| 规范化 query 的 sha256（NFKC + 折叠空白） | 不同查询不碰撞 |
| 实际嵌入文本的 sha256（保留原始输入语义） | 空白/全角变体不串用 |

- 共享表 `query_embedding_cache` 只存向量 BLOB、dim、模型/预处理版本与上述 hash；**不存 query 原文**；TTL（默认 300s）+ 条目上限（默认 256，超出 LRU 淘汰）；损坏 BLOB/维度不符/过期行删除并重算，不返回坏向量。
- 跨 worker 观测：每次逻辑查询（进程内命中、共享命中、合并等待、模型计算/失败）向 `stage_cache_events(kind='query_embedding')` 写 worker 标记事件；`query_cache_stats(conn=...)` 返回 `shared`/`cross_worker`（按 `worker_id` 分桶命中数/未命中/命中率、hit latency、entries/size）。production uvicorn 未显式设置 worker 名时用 `pid-<pid>` 区分。
- 失败/降级：共享 DB 只读/被锁/表缺失/写失败时，检索仍走进程内缓存或模型计算并返回原结果，不抛异常；`QUERY_EMBED_CACHE_SHARED_ENABLED=0` 一键恢复纯进程内缓存。

## 验收项对照

| 验收点 | 结果与证据 |
|---|---|
| 七要素 key；仅存验证过的派生结果；无 prompt/正文/secret | 既有 `stage_cache` 校验 + `test_cache_key_changes_for_every_semantic_component`、`test_store_lookup_idempotent_validation_and_privacy_meta`；本轮未改 key 语义 |
| 相同 stage key 只执行一次 | `test_worker_stage_cache_hit_zero_provider_calls_and_invalidation`（相同内容不同 article_id 零 LLM 调用）+ 既有 stage reuse 测试 |
| 改内容/prompt/model/schema 自动 miss | `test_cache_components_invalidate_on_prompt_schema_and_config`、`test_worker_stage_cache_hit...`（model/content 变化）；prompt/schema 组件由 `stage_prompt_version`/`stage_schema_version` 摘要参与 key |
| 失败补偿 / embedding 可重试 stage | WP1 `test_stage_queue_on_embedding_failure_is_retryable_and_coverage_recovers`、`test_embedding_health_and_bounded_retryable_compensation`、`test_job_pause_restart_auto_recovery...` 本轮回归通过；stage executor 保持 retryable 分类 |
| 损坏 cache 回退 | 既有 `test_stage_cache_ttl_capacity_corrupt_and_article_revoke`、`test_worker_cache_corrupt_and_full_falls_back_to_normal_execution`；本轮新增共享 query 损坏 BLOB 重算断言 |
| 删除/隐私级联 | 既有 `test_prune_old_data_cascades_article_cache_and_hints`、namespace purge 测试；本轮新增 `prune_stage_cache` 清理过期共享 query 向量断言 |
| TTL/LRU/字节上限 | 既有 `test_stage_cache_ttl_capacity...`、`test_ttl_zero_disables_cache_never_eternal`、`test_prune_stage_cache_evicts_expired...`；本轮共享 query TTL/容量断言 |
| query embedding 跨 worker/共享 | 新增 `test_shared_query_cache_cross_worker_metrics_ttl_corrupt_and_privacy`、`test_search_semantic_cross_worker_shared_query_cache`（worker-a 计算、worker-b 零模型调用命中；共享 stats workers=2 hit_rate=0.5） |
| 输入预算/分段/evidence span | 既有 `test_prepare_stage_input_verbatim_boundaries_and_legacy_slicing`、`test_long_document_segments_are_traceable_and_keep_tail_and_key_facts`、`test_llm_prompts_use_segmented_budget_and_legacy_mode_stays_compatible`、`test_embedding_token_budget_is_applied_to_actual_runtime_input`；本轮新增 cached extraction `evidence_span` 指回原文断言 |
| 输入规范化默认保守 | `STAGE_INPUT_BUDGET_MODE=legacy`、`STAGE_INPUT_NORMALIZE_MODE=off` 默认；既有 `test_normalize_mode_is_independent_of_legacy_budget`、`test_extraction_default_legacy_keeps_full_body_for_rules`；未悄悄改 legacy 行为 |
| near duplicate 只提示不合并 | 既有 `near_duplicate_hints` 表/开关；`test_near_duplicate_hints_are_metrics_only_and_never_merge`（用户可见行逐字节不变、不合并、exact/near 只写 hint）；`test_prune_old_data...` 级联提示 |
| 指标：hit count、hit latency、avoided provider attempts/tokens 与 stage | `stage_cache.cache_stats()["savings"]` 按 stage 输出 `avoided_provider_attempts`/`estimated_avoided_tokens`，`events.hit_latency_ms` 输出 count/mean/p50/p95/max；新增 `test_stage_cache_savings_by_stage_and_evidence_span_persisted`；`/v1/stats/llm` 与 `tools/wp7_cache_report.py` 透出 |
| legacy 路径未走缓存不得宣称收益 | 阶段缓存仅在 stage worker（`STAGE_QUEUE_MODE != off` 的完整路径）与显式 stage 调用中生效；legacy pipeline 不经该缓存，报告/demo 单独用 `savings` 事件统计（无事件即 0）；新增 fresh DB 断言 savings=0/hit_rate=0 |
| 分析/向量分离的索引延迟明示 | 既有 WP1 `embedding_coverage`（含 `index_state=updating/empty/ready`、`retryable/missing`）与 `/v1/search` `semantic_status`/`fallback_reason`/`fallback_message`、`/health.embedding`、`/v1/stats/embeddings` 保持；本轮未修改字段，回归通过 |

## 测试命令与实际结果

均在 `E:\news-insight` 执行；Python 进程内清除全部 `*proxy*` 环境变量并设 `STAGE_QUEUE_MODE=off`（命令：`python -c "...os.environ.pop...; pytest.main(...)"`）。

| 门禁 | 命令 | 结果 |
|---|---|---|
| 定向 WP7/WP5 测试 | `pytest -q -p no:cacheprovider tests/test_wp7_cache.py tests/test_wp7_embeddings.py tests/test_wp7_input_budget.py tests/tools/test_wp7_cache_report.py` | **41 passed**（约 10.3s） |
| 相关回归子集 | WP7 4 文件 + `test_wp1_recovery_visibility.py` + `test_wp4_stage_queue.py` + `test_jobs_prune.py` + `test_search_api.py` + `test_semantic_search.py` + `test_wp2_telemetry.py` | **216 passed**（64.04s） |
| 全量 pytest | `pytest -q -p no:cacheprovider`（清代理、队列 off） | **1039 passed in 197.64s（0:03:17）** |
| ruff | `.venv/Scripts/python.exe -m ruff check app tests tools --no-cache` | **All checks passed!** |
| mypy | `.venv/Scripts/python.exe -m mypy app tools --cache-dir <TEMP>\wp5-mypy-cache` | **Success: no issues found in 80 source files** |
| YAML | `pytest -q -p no:cacheprovider tests/test_yaml_lint.py` | **37 passed**（含新增 compose env 透传） |

## 实测收益与未量化项

**隔离用例实测（合成数据，非生产）**：
- stage cache：2 篇同内容文章（不同 article_id，7 stage）首篇执行 5 次 LLM + 1 次 embedding，第二篇 0 次 LLM 调用；`cache_stats.savings` 实测 `avoided_provider_attempts=5`、`estimated_avoided_tokens=115`（classify/extract/relevance/tags/value 各 1 次、各估算 23 tokens），hit latency `p50=2ms / p95=3ms`（本机 SQLite，6 次 hit，命中率 0.5 含 normalize）；属于合成用例与本地计时，**不代表生产延迟或真实 tokenizer 计数**。
- shared query embedding：两 worker 模拟下 worker-a 计算 1 次，worker-b 从共享 SQLite 命中（runtime 0 次调用），共享 stats `hit_rate=0.5`、`worker_count=2`、按 worker 分桶可观测；共享缓存不存 query 原文。
- 输入预算/分段：分段输出带 `[段i/n 原文start-end]` 可定位原文 span，超长正文保留尾段截止时间/联系方式/金额等关键事实；默认 legacy 与 off 保持旧行为。

**未量化 / 限制**：
- 生产真实 LLM/embedding cache 命中率、节省 attempts/tokens/费用、真实 P95 延迟未量化：生产 `STAGE_QUEUE_MODE=off`，legacy pipeline 不走 stage cache；本轮未读取/修改生产 DB，未启用 worker。
- token 预算使用保守 `chars/2` 估算（项目未引入模型 tokenizer 权重，避免网络下载/新依赖）；报告中的 `estimated_avoided_tokens` 与 `budget.tokens` 均为估算口径，不是 provider 账单 usage。`estimate_basis` 字段已显式标注。
- shared query cache 的跨 worker single-flight 未全局化（每个 worker 进程内 single-flight；跨进程并发首查可能各自计算一次后落同一行，幂等 upsert）。

## 隐私 / 迁移 / 部署影响

- **隐私**：`query_embedding_cache` 仅存向量 BLOB + 模型/版本 + query/embed hash，不存 query 原文；指标事件仅存 16 位 hash 前缀与 worker 标签，不存 query/正文/标题/secret；`stage_cache` 规则保持仅存校验通过的派生结果，meta 过滤禁止键并限 4KiB；extraction evidence_span 只存原文 start/end 整数，不额外存正文。
- **迁移（additive）**：新表 `query_embedding_cache` 与 3 个索引；`stage_cache`/`stage_cache_events` 新列通过 `_migrate_columns` 幂等补列，新库 `SCHEMA_SQL` 直接包含；不重写历史数据、不改 `user_version`。旧版本代码忽略新增表/列，向后兼容；只读部署仍由 `_missing_schema` 快速失败提示先可写启动一次。
- **部署**：所有代码改动仅在 `E:\news-insight` 工作区；`docker-compose.yml`/`.env.example` 仅新增 `QUERY_EMBED_CACHE_SHARED_ENABLED=1` 透传/默认值，未部署、未重启生产。

## 默认 flag / 回滚

| Flag | 默认 | 说明与回滚 |
|---|---|---|
| `STAGE_CACHE_ENABLED` | 1 | 设为 0 完全回退旧执行路径（不读不写缓存） |
| `STAGE_CACHE_TTL_SECONDS` | 604800（7d） | 0=禁用持久缓存（不读存量、不永不过期）；调短即回滚 TTL |
| `STAGE_CACHE_MAX_ENTRIES/MAX_BYTES` | 10000 / 64MiB | 容量护栏；调小立即触发 LRU 清理 |
| `QUERY_EMBED_CACHE_ENABLED` | 1 | 0=关闭 query 缓存（含 shared） |
| `QUERY_EMBED_CACHE_SHARED_ENABLED` | 1（本轮新增） | 0=回退纯进程内 query 缓存（兼容旧行为）；DB 繁忙/只读自动降级 |
| `QUERY_EMBED_CACHE_TTL_SECONDS/MAX_ENTRIES` | 300 / 256 | shared 与进程内同时生效；TTL=0 禁用 |
| `STAGE_INPUT_BUDGET_MODE` | legacy | 回退旧 `body[:limit]`；segmented 仅在显式开启且配置预算/超长时使用 |
| `STAGE_INPUT_NORMALIZE_MODE` | off | 独立开关；默认不改变 legacy 输入字节 |
| `NEAR_DUPLICATE_HINTS_ENABLED` | 1 | 只写 hints 指标，不合并/隐藏/删除文章；设 0 关闭提示写入 |
| `STAGE_QUEUE_MODE` | off | 默认仍为 off；开启 worker 后 stage cache 才在分析主链路产生命中 |

## 未达标、待决策与证据路径

- **未做真实 tokenizer**：按 stage 的 context 字符/估算 token 预算与原文 span 分段已具备；若要求按供应商真实 tokenizer 精确计费，需要引入离线 tokenizer 资产/许可并通过质量/成本评估（当前未擅自新增依赖或联网下载）。
- **生产收益待量化**：需在授权窗口、备份生产 DB 并以 `STAGE_QUEUE_MODE` 隔离/灰度后，用新增 `savings`/`query_embedding.shared` 指标观察真实命中与成本；当前不得把合成用例数字当作生产降本。
- **shared query cache 写入开销**：默认每个查询最多一次最佳努力写事务（store + miss 事件已合并；hit 更新计数 + 事件合并），0.5s busy_timeout 并失败吞掉；若高并发检索写锁竞争明显，可先关闭 `QUERY_EMBED_CACHE_SHARED_ENABLED`（回退进程内）。
- 证据：`E:\news-insight\tests\test_wp7_cache.py`、`tests\test_wp7_embeddings.py`、`tests\test_wp7_input_budget.py`、`tests\tools\test_wp7_cache_report.py`；报告 `E:\news\docs\implementation-reports\wp5-implementation-report.md`。

## 是否触碰生产

**否。** 仅在 `E:\news-insight` 工作区代码/测试与 `E:\news\docs\implementation-reports\wp5-implementation-report.md` 写入；未改 `E:\news` 其他文件、Web、Android；未改生产 `.env`/compose 运行栈/数据库/容器/服务；未 commit/push/reset/clean；未启用任何生产 flag 或向生产发送请求。


---

## 复审修复记录（WP5 独立审查 FAIL → 修复后待复审）

审查报告：`E:\news\docs\implementation-reports\wp5-review.md`（3 Must + 7 Should）。以下均为在 `E:\news-insight` 工作区的最小修复，不触碰生产、不 commit/push/reset/clean。

### Must 修复

| 项 | 修复内容 | 回归测试 |
|---|---|---|
| **M1 缓存键漏路由/canary/上游依赖** | `app/stage_cache.py`：新增 `_routing_config_fingerprint`（包含各路由 stage 的 `*_engine_mode`、`*_canary_percent`、`*_canary_sources`、全局 canary 配置及上游 prompt/schema/model）与 `route_decisions_for_stage`（按 `article_id+source` 调用 `stage_routing.resolve_stage_route` 得到 mode/primary/shadow/canary_applied），纳入 `stage_config_hash(..., article_id, source)`；`build_cache_key_for_stage`/`cache_key_for_stage_row` 接收 `article_id/source`；新增 `cache_hit_route_compatible` 防御性校验（rules 路由不会命中 llm 缓存）。`app/stage_worker.py` 透传 `input_row.source` 并在命中后校验路由兼容；`app/ingest.py` `stage_versions` 纳入路由/canary 配置使 WP3/WP4/WP5 失效一致（上游 classify 模式/路由变化 → 下游 stage_version、cache key 全部变化）。 | `test_canary_routing_and_upstream_mode_invalidate_stage_cache`（canary 0 vs 100、50% rules/legacy 不同 key、legacy 缓存对 rules miss、classify 模式切换下游 key/version 变化）、`test_worker_canary_rules_article_does_not_reuse_legacy_llm_cache`（worker 端到端 rules 文章不命中 legacy LLM 缓存）、`test_worker_prompt_change_misses_cache_end_to_end` |
| **M2 分段/规范化 evidence span 不可定位原文；裁剪 marker 范围虚高** | `app/input_budget.py`：`BudgetedInput` 增加 `positions/output_spans/mapping_kind` 与 `map_span()`，为分段/纯文本规范化建立“输出偏移→原文偏移”映射；分段裁剪时同步更新 `seg["end"]`（marker 声明范围=实际包含字符）并重算 marker；新增 `prepare_extract_input` 返回带映射的提取输入；`app/stage_executors.py`：extraction 字段先尝试在原始 body 定位 `raw_text`，否则用映射回映并校验文本；能定位则输出原文坐标 `evidence_span`+`evidence_span_space="original"`，html-only 无法定位时明确 `evidence_span_space="unavailable"` 且不伪造 span/verified。 | `test_segmented_and_normalized_extraction_spans_map_to_original_body`（segmented/off、normalize=text、auto/html、html-only 降级、tiny-budget marker 全部逐行断言 `body[start:end]==content` 且标记范围=实际长度）；既有 `test_long_document_segments_are_traceable_and_keep_tail_and_key_facts` 等保持通过 |
| **M3 共享 query 缓存命中率/延迟口径失真** | `app/query_cache.py`：进程内 single-flight waiter 不再计为 hits；共享事件拆分为 `hit(shared_cache)`、`miss(computed/shared_expired/shared_corrupt/compute_failed)`、`local_hit(process_cache)`、`coalesced(single_flight)`；`shared_hit_rate = 共享 hits / (共享 hits+共享 misses)`，`logical_hit_rate` 单独给出；`hit_latency_ms` 只统计真实共享命中的共享查找耗时（不再含等待计算/本地命中）；`cross_worker` 暴露 `shared_hit_rate`、`local_hits`、`coalesced` 与 `workers` 分桶。 | `test_shared_query_cache_concurrent_metrics_distinguish_coalesced_and_local_hits`（并发同查 runtime_calls=1、shared_hits=0、shared_hit_rate=0、hit_latency.count=0、coalesced≥1；本地命中只记 local_hit；新 worker 真正共享命中 hit_rate=0.5 且延迟<100ms）；既有跨 worker 测试更新断言 |

### Should 修复

| 项 | 修复内容 | 回归测试 |
|---|---|---|
| **S1 热路径同步写事件/锁竞争** | `query_cache.py`：查询指标事件改为进程内缓冲（阈值 32 条或 5s 批量落库，`flush_query_cache_events`）；共享写使用短超时 0.05s 并把写失败退避 5s（不每请求等待 busy_timeout）；本地命中/coalesced/共享命中不再同步写库，只有缓存未命中写共享向量行（store+miss 事件同一事务）；`query_cache_stats` 读取前 flush；`stage_worker` 维护清理节流。 | `test_shared_query_cache_lock_contention_fail_fast_and_readonly_fallback`（持写锁时本地命中<0.25s、新查询<0.6s、stats<0.6s；只读 DB 文件可读回退、写失败不抛错） |
| **S2 savings 报告不完整/估算标注不足** | `app/stage_cache.py`：savings 增加 `avoided_provider_attempts_estimated`、按 stage 的估算字段、`source_scope`（仅 stage worker 缓存命中事件，legacy 不计、窗口内历史事件保留）；`tools/wp7_cache_report.py` 输出完整 `stage_cache.savings`（含 by_stage/estimate_basis/source_scope）到 JSON/table/markdown，summary 增加 estimate_basis/source_scope/stage_queue_mode/query shared 指标口径；`render_table` 展示 savings。 | `tests/tools/test_wp7_cache_report.py` 增加 savings/by_stage/estimated 字段与渲染断言 |
| **S3 query hash 隐私/namespace/清理钩子** | `query_cache.py`：query key 加入 namespace 域隔离，可选 `QUERY_EMBED_CACHE_HASH_KEY` 做 HMAC-SHA256；事件表增加 `namespace` 列（additive migration）；新增 `purge_query_cache(namespace=...)` 清理共享 query 向量与事件并清进程内缓存；`stage_cache.purge_stage_cache(namespace=...)` 接入该隐私钩子。 | `test_query_cache_namespace_hash_key_and_privacy_purge`（同 query 不同 namespace 不同 hash/key；HMAC key 生效；按 namespace 清理条目+事件；stage_cache namespace purge 级联） |
| **S4 legacy 空 preprocess 版本升级后仍复用** | `app/db.py`：新增 `LEGACY_EMBEDDING_PREPROCESS_VERSION="article-embed-v1"`；`embedding_reusable` 与 `missing_embedding_ids` 将空 `preprocess_version` 视为 v1 参与比较，preprocess 升到 v2 时 legacy 空签名行强制重嵌。 | `test_legacy_empty_preprocess_embedding_not_reused_after_preprocess_upgrade`（v1 可复用/v2 不可复用，missing_embedding_ids 包含） |
| **S5 worker 每轮 run_once 末尾 prune 写事务** | `app/stage_worker.py`：`_last_cache_prune_at` + `STAGE_CACHE_PRUNE_INTERVAL_SECONDS`（默认 60s，首次执行后按间隔节流）；`app/settings.py`/`.env.example`/`docker-compose.yml` 增加该配置；`prune_stage_cache` 同时清理过期共享 query 向量。 | `test_worker_prune_throttled_between_run_once_calls`（连续 3 次仅首次 prune，越过间隔后再执行） |
| **S6 put/invalidate 与 embed_query_vector key 口径** | `QueryEmbeddingCache.put/invalidate` 增加 `embed_text/namespace/hash_key` 参数，默认 `embed_text=原始 query`，与 `embed_query_vector(key_embed_text=raw_query)` 一致；`get_or_compute` 也透传 namespace/hash_key。 | `test_query_cache_put_invalidate_match_embed_raw_query_key`（含双空格 raw query put 后 embed 命中、invalidate 后重算） |
| **S7 测试覆盖缺口** | 新增 M1/M2/M3/S1/S3/S4/S5/S6 及 worker 路由/提示词端到端测试；覆盖真实只读文件、写锁竞争、查询缓存关闭、并发单飞指标、分段/规范化/极小预算 span。 | 见上；另更新 `test_shared_query_cache_cross_worker_metrics_ttl_corrupt_and_privacy` 断言新 worker 分桶字段 |

### 复审后门禁（实际执行）

所有 pytest 仍在 Python 进程内清除全部含 `proxy` 环境变量、`STAGE_QUEUE_MODE=off`，使用 `E:\news-insight\.venv`：

| 门禁 | 结果 |
|---|---|
| 定向 WP7/WP5/WP6/报告/YAML | **107 passed**（修复后首轮；新增 canary worker 测试后受影响套件 **71 passed**） |
| 全量 pytest | **1049 passed in 203.55s (0:03:23)** |
| ruff | **All checks passed!** |
| mypy | **Success: no issues found in 80 source files** |
| YAML | **all 2 YAML files parsed**（`tools/yaml_lint.py` / `tests/test_yaml_lint.py` 37 passed） |

### 复审修复涉及文件

`app/stage_cache.py`、`app/stage_worker.py`、`app/stage_queue.py`、`app/stage_executors.py`、`app/stage_routing.py`（只读依赖）、`app/ingest.py`、`app/input_budget.py`、`app/query_cache.py`、`app/db.py`、`app/settings.py`、`tools/wp7_cache_report.py`、`docker-compose.yml`、`.env.example`、`tests/test_wp7_cache.py`、`tests/test_wp7_embeddings.py`、`tests/test_wp7_input_budget.py`、`tests/tools/test_wp7_cache_report.py`、`tests/test_wp6_routing.py`（无修改，仅回归）。

**是否触碰生产：否。** 未改生产配置/DB/容器，未 commit/push/reset/clean。
