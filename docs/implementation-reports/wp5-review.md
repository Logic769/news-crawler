# WP5 独立只读审查报告（缓存键 / query embedding 共享缓存 / savings 口径 / 输入预算与向量补偿）

> 审查时间：2026-12-31 22:43–22:56（Asia/Shanghai）
> Timeline：tree=tree-3415291689184691；共享任务：task-30（reviewer-wp5）
> 审查对象：`E:\news-insight` 工作区未提交实现（HEAD `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef`，分支 `feat/semantic-search`）
> 审查方式：只读源码/测试 + 独立实跑测试与静态门禁 + `E:\news\.local\wp5-review` 只读探针；只写本报告与探针，未改业务代码/测试/生产，未 commit/push/reset/clean，未创建子代理。

## 1. 最终结论

**FAIL（需修复 3 个 Must 后再复审；未触碰生产）**

- 主实现与测试整体扎实：定向 41 passed、全量 **1039 passed**、ruff/mypy/YAML 全通过；stage cache 的基本七要素键、schema/engine 校验、TTL/LRU/损坏回退、prune 级联、默认 legacy/off 行为与 WP1/WP3 兼容均通过核验。
- 但存在 3 个影响正确性/指标可信度的 Must：
  1. **M1** 阶段缓存键未包含输出相关的路由 canary 配置与按 `article_id` 的 canary 决策，也未包含上游 stage 的路由模式：同一缓存键可对应不同主引擎/不同上游分类结果，导致陈旧或错配缓存命中。
  2. **M2** 分段/规范化模式下 extraction 结果（及缓存）的 `evidence_span` 是相对变换后 `extract_body` 的偏移，不能定位回原文；极小预算裁剪时 marker 声明的原文 `end` 也大于实际包含字符。
  3. **M3** 共享 query embedding 缓存把 single-flight 的 `coalesced` 等待者和进程内命中都计入 `hits`，且把等待计算耗时计入 `hit_latency_ms`；实测 2 并发同查时 `hit_rate=0.5`、`hit_latency=411ms`（实际只有模型计算一次、无共享命中），命中率与命中延迟口径失真。

## 2. 审查范围与方法

### 2.1 必读材料

- `E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP5 143–155、§4 277–290）
- `E:\news\docs\implementation-reports\wp5-implementation-report.md`
- `E:\news\docs\implementation-reports\wp1-implementation-report.md`
- `E:\news\docs\implementation-reports\wp3-implementation-report.md`
- `E:\news\docs\implementation-reports\wp0-open-issues-2026-12-31.md`

### 2.2 亲自阅读的关键实现/测试

- 缓存/指标：`app/stage_cache.py`（1611 行，全读）、`app/query_cache.py`（1040 行，全读）、`app/input_budget.py`（702 行，全读）、`tools/wp7_cache_report.py`
- 调用路径与集成：`app/stage_worker.py`（缓存查询/写入/循环 prune）、`app/stage_queue.py`（`complete_stage` 缓存同事务写入）、`app/stage_executors.py`（extract/embedding/normalize、`cached_stage_extra`）、`app/stage_routing.py`（canary 路由）、`app/ingest.py`（`stage_versions`）、`app/telemetry.py`（`/v1/stats/llm` 聚合）、`app/search_semantic.py` 与 `app/main.py`（query cache 调用与透出）、`app/settings.py`、`app/db.py`（schema/迁移/embedding reuse/prune 级联）、`app/prune.py`、`app/relevance.py`、`app/valuation.py`、`app/tagging.py`、`app/extraction.py`、`app/similarity.py`、`app/model_runtime.py`
- 测试：`tests/test_wp7_cache.py`、`tests/test_wp7_embeddings.py`、`tests/test_wp7_input_budget.py`、`tests/tools/test_wp7_cache_report.py`；并核对 WP1/WP3 相关测试随全量通过

### 2.3 只读探针（仅写入 `E:\news\.local\wp5-review`，合成数据，不打印真实正文/密钥）

- `probe.py`、`probe_span2.py`、`probe_latency.py`、`probe_key_route.py`（探针产生的临时 DB 均在 `.local\wp5-review\tmp` 下）
- 关键输出见第 4/5 节引用；探针未改动 `E:\news-insight` 跟踪文件。

## 3. 逐项验收表

| 验收点 | 结果 | 证据/说明 |
|---|---|---|
| stage cache key 含 content/hash_version、stage/version、schema、prompt、model、config、namespace | **通过（基础）/存在缺口（M1）** | `stage_cache.py:149-173,334-378`；`test_wp7_cache.py:151-228`；但 canary/上游路由未入键，见 M1 |
| 仅缓存校验通过的主引擎非降级结果 | **通过** | `is_cacheable_execution` `stage_cache.py:418-435`、`validate_stage_result` `438-532`、`store_stage_cache` `1033-1059`；降级/规则结果不缓存测试 `test_wp7_cache.py:668-755` |
| 不存 prompt/正文/secret | **通过（边界说明）** | 无 prompt/正文列；`meta` 过滤 + 4KiB 上限 `stage_cache.py:44-48,538-562`；但 `result_json` 内含派生字段的 `raw_text`/`evidence`/`relevance_reason` 片段（≤500/200/300 字，非全文/prompt），详见 §7 |
| TTL / 字节上限 / 损坏回退 / 版本失效 | **通过** | TTL=0 禁用 `stage_cache.py:747-757,1037-1043`；容量淘汰 `1126-1194`；损坏/哈希不符删除回退 `791-862`；测试 `test_wp7_cache.py:353-425,756-833` |
| 隐私/删除级联 | **部分通过（S3/S5）** | 文章 prune 级联删除独占缓存与 hints `db.py:3238-3348`、`prune.py:61-70`；`delete_article_cache/purge_stage_cache` 有单测但当前代码无文章/用户删除端点调用；query cache 只有 TTL，无按 namespace/用户清理钩子 |
| 共享 query embedding key 含 model/embed_model/preprocess_version/query hash/实际文本 hash | **通过** | `query_cache.py:46-66,910-916`；测试 `test_wp7_embeddings.py:560-696` |
| query cache 不存 query 原文 | **通过（附带隐私 S3）** | 表列 `db.py:676-692` 仅 hash+vector；测试断言原文不落库；但短 query 的无盐 SHA-256 可字典反推，事件保留 hash 前缀 30 天 |
| query cache 过期/LRU/损坏/只读 busy 回退 | **通过（性能见 S1）** | 过期/损坏/LRU `query_cache.py:138-153,241-256,533-555,641-717`；共享不可用/锁竞争静默回退（探针 busy 场景仍返回向量但耗时 1.268s）；只读真实文件未测 |
| query cache 跨 worker 命中与事件统计正确 | **不通过（M3）** | coalesced 等待者记为 hit 且等待耗时进 hit_latency；本地命中混入 `cross_worker.hit_rate`；详见 M3 |
| savings 按 stage / 估算标记 / 是否夸大 | **部分通过（M1 影响+ S2）** | `estimate_avoided_tokens` `stage_cache.py:623-649`；`cache_stats.savings` `1585-1593`；`avoided_provider_attempts` 为反事实估算但未以 estimated 命名；报告工具丢 savings 明细，见 S2 |
| legacy 路径未经过缓存不得宣称收益 | **通过（说明见 S2）** | 全仓 grep 仅 `stage_worker` 调用 `lookup_stage_cache/store_stage_cache`（`stage_worker.py:695-707,785-821`）；legacy pipeline 不调用；fresh DB savings=0 测试 `test_wp7_cache.py:1031-1042`；历史事件在 24h 窗口仍展示 |
| 文章 embedding 可重试 stage / 失败补偿与 WP1 兼容 | **通过（边界 S4）** | `stage_executors.py:993-1091`（内部异常 retryable=True；模型不可用 non-retryable）；WP1 补偿/覆盖率测试全量通过；但 legacy 空签名行在任意 preprocess 版本下被视为可复用（S4） |
| 输入预算/分段与 evidence 原文定位 | **不通过（M2）** | 默认 legacy/off 正常；segmented/normalize 下 span 非原文偏移；marker 裁剪时 end 不准，见 M2 |
| 默认不改 legacy 行为 | **通过** | 默认 `input_budget_mode=legacy`、`input_normalize_mode=off`、`stage_queue_mode=off`；`input_budget.py:354-397,655-669`；测试 `test_wp7_input_budget.py:132-160,192-234,243-315`；全量通过 |
| near duplicate 只提示不自动合并 | **通过** | `similarity.py:183-213` 仅写 `near_duplicate_hints`；`test_wp7_cache.py:579-667`；prune 级联删除 hints |
| /v1/stats/llm 透出兼容 | **通过** | `telemetry.py:2146-2164` 增 `stage_cache`；保留旧 keys；`test_wp2_telemetry.py` 等随全量通过；延迟/节省字段见 M3/S2 |
| 测试是否真实覆盖、未弱化 | **通过（存在测试缺口 S7）** | 测试走真实 SQLite/worker/stage executor，少数 monkeypatch 用于故障注入（store 抛错、schema 文件变更）；全量 1039 passed；未发现删除/放宽既有断言的证据；共享 query 跨 worker 为同进程模拟、非多进程/只读实测 |

## 4. Must（阻塞项）

### M1 阶段缓存键遗漏 canary/上游路由配置与按 article_id 的 canary 决策，导致陈旧/错配命中

- **位置**：`app/stage_cache.py:287-331`（`stage_config_hash` 仅含 `{stage}_engine_mode`，不含 `*_canary_percent`/`*_canary_sources`，也不含上游 stage 模式）、`app/stage_cache.py:334-378`（键不接收 article_id/路由决策）、`app/stage_cache.py:383-404`、`app/stage_worker.py:695-707`（先查缓存，不问当前路由）、`app/stage_routing.py:51-71,93-112`、`app/ingest.py:146-257`（`stage_versions` 未含任何 `*_engine_mode`/canary 配置）。
- **证据（只读探针 `probe_key_route.py`，合成数据）**：
  - `TAGS_ENGINE_MODE=rules`，`TAGS_CANARY_PERCENT=0.0` 改到 `100.0`：`canary_0_vs_100_same_key=true`、`same_config_hash=true`。
  - `TAGS_ENGINE_MODE=rules`、`TAGS_CANARY_PERCENT=50`：对同一 title/body/source 内容，`resolve_stage_route` 对不同 `article_id` 分别返回 primary=`rules` 与 `legacy`，但 `build_cache_key_for_stage` 生成的 key 完全相同（`same_cache_key_across_routes=true`，且函数无 article_id 参数）。
  - `CLASSIFY_ENGINE_MODE: legacy→rules`：`tags_stage_version_changed=false`、`tags_cache_key_changed=false`、`tags_config_hash_changed=false`（tags 依赖 classify 结果，但键未变）。
- **影响**：
  - 同一内容的不同文章（内容去重/多来源同文，正是缓存预期复用场景）在部分 canary 下主引擎不同；走 rules 的文章可能直接命中另一篇 legacy 文章缓存的 LLM 结果（跳过规则路由），或 canary 比例调整后继续使用旧的 LLM 结果。
  - classify/relevance/tags/value 的 canary 配置调整，以及上游 stage 路由模式变化，都不会令下游缓存键失效；tags/relevance/extract/value 依赖 `prior_results`，可能返回基于旧上游结果计算的陈旧值。
- **建议**：
  1. 将实际生效路由（至少 `route.primary`/`route.mode`/`canary_applied`；按 `article_id`+source 解析）纳入缓存 key 或查找条件；或当 `route.primary != legacy` 时跳过 cross-article LLM 缓存命中（并校验命中行底层 engine 与当前 route 兼容）。
  2. `stage_config_hash` 纳入该 stage 与其直接/间接上游的 `*_engine_mode`、`*_canary_percent`、`*_canary_sources`（以及 `STAGE_ENGINE_CANARY_*` 的生效值）；或统一写入 `stage_versions` 并 bump 版本，确保 WP3/WP4/WP5 失效一致。
  3. 增加回归测试：canary 0→100、50% 下不同 article_id、classify 模式变更后 tags/extract 键必须变化或拒绝命中。

### M2 分段/规范化模式下 evidence_span 不能定位原文；裁剪段 marker 的原文范围虚高

- **位置**：`app/stage_executors.py:811-832,847-861`（对 `extract_body` 抽取，再把 `evidence_span` 原样写入结果）；`app/extraction.py:474-486,844-875`（`locate_span(body, raw_text)` / `text[span]` 相对传入的 `extract_body`）；`app/input_budget.py:354-397`（`body_for_extract` 可返回规范化/带 `[段i/n 原文start-end]` marker 的文本）、`517-598`（裁剪逻辑）、`601-682`。
- **证据（`probe_span2.py`，合成正文 6297 字、含尾部事实，FakeLLM 返回 `raw_text='申报截止时间为2026年12月31日'`）**：
  - `legacy/off`：`has_span=true`，`in_extract_input=true`，**`in_original_body=true`**（当前测试覆盖的默认路径正确）。
  - `segmented/off`：`span={start:5940,end:5958}`，`in_extract_input=true`，**`in_original_body=false`**（`extract_input_len=5969` vs `original_len=6297`）。
  - `legacy/text`（含规范化降噪时同样会移位/删行）：span 只相对变换后的文本；代码路径未做偏移回映。
  - 极小预算裁剪（`stage_budget_relevance_chars=100`、长文本）：marker 为 `[段1/23 原文0-400]`，实际仅包含 84 个正文字符；`_try_add` 裁剪后改了 `chars`/`crop_end` 但未更新 `end`，`_marker` 仍输出 400（`input_budget.py:558-567,513-515`）。
- **影响**：WP5 要求“长正文按 stage tokenizer/context 做预算和可追溯分段…保留能定位 evidence 的原文 span”。一旦开启可选的 `STAGE_INPUT_BUDGET_MODE=segmented` 或 `STAGE_INPUT_NORMALIZE_MODE=text/html/auto`，缓存结果中的 `evidence_span` 不能用于回查原文，且注释声称的 “Original-character span”（`stage_executors.py:856-857`）不成立；当前新增测试只用默认 legacy/off，未覆盖该失败。
- **建议**：
  1. 在 `BudgetedInput`/分段选择时保留“变换后偏移→原文偏移”的映射（normalize 也需保留原文字符映射或禁用 span），抽取后将 evidence_span 映射回原文坐标；若无法映射，则不输出/明确标记 `span_space="transformed"`，不能冒充原文范围。
  2. 裁剪段时同步更新 `end`（或 marker 标注实际 included end）并在 `as_meta()` 体现。
  3. 增加 segmented + normalize(text/html/auto) + 裁剪场景的 evidence 回归测试，断言 `original_body[start:end] == raw_text` 或明确的降级标记。

### M3 共享 query 缓存把 coalesced 等待与本地命中计入命中率，并用计算等待污染 hit_latency

- **位置**：`app/query_cache.py:304-326`（等待 single-flight 的 waiter `_stats["hits"] += 1`）、`app/query_cache.py:986-1039`（本地命中/共享命中/coalesced 均写 `event='hit'`，`duration_ms` 从函数入口计时，coalesced 包含 owner 计算等待）、`app/query_cache.py:738-824`（`_shared_stats` 只统计 event=hit/miss，不区分 shared/process/coalesced）、`app/query_cache.py:852-858`（`cross_worker.hit_rate` 直接使用上述 hit_rate）、`tools/wp7_cache_report.py:229-235`。
- **证据（`probe_latency.py`，合成数据）**：
  - 两个并发相同查询、模型计算耗时 0.4s：`runtime_calls=1`；事件为 `miss/computed/duration_ms=400` 与 `hit/coalesced/duration_ms=411`；共享统计 `hit_rate=0.5`，`hit_latency_ms={count:1, mean:411, p50:411, p95:411, max:411}`。
  - 即共享缓存实际 **0 次命中**、模型仅计算 1 次，却报告 1 次 hit 且命中延迟 411ms。
  - 同进程后续本地命中同样以 `hit/process_cache` 写入 shared 事件并计入 `shared/cross_worker` 命中桶；无法仅凭 `cross_worker.hit_rate` 区分“共享层命中”和“进程内命中”。
- **影响**：WP5 要求“跨 worker 命中与事件统计正确”“缓存命中延迟统计”。当前 `/v1/stats/llm` 与 `wp7_cache_report` 的 query 缓存命中率、命中延迟会被高并发首查/本地命中明显夸大或污染，是该功能对外可观测性的核心指标失真。
- **建议**：
  1. 将 `coalesced` 作为独立事件/计数器（或 miss-coalesced），不计入缓存 hits，不把等待计算时长写入 `hit_latency_ms`（可另设 `coalesced_wait_ms`）。
  2. 分开统计 `shared_cache` 命中、`process_cache` 命中、模型计算/失败；提供 `shared_hit_rate`（shared hits / 真正查共享层的次数）与逻辑命中率两个字段，并在工具/文档中明确口径。
  3. 补充并发首查/本地命中/共享命中的指标断言测试，而不只断言 `coalesced>=1`。

## 5. Should（非阻塞但建议处理）

- **S1 检索热路径同步写指标可能伤延迟与 WAL（`query_cache.py:565-620,967-1039`）**：即使进程内命中，每次查询也新开连接 `INSERT stage_cache_events` 并 commit；共享命中和 miss 还会 UPDATE/LRU/额外 event。实测持有 SQLite 写锁时单次查询返回结果但耗时 **1.268s**（0.25s 模型计算 + 约 1s 两次 0.5s busy timeout），且 `stage_cache_events` 每查询一行、依赖 prune/worker 清理；生产 `STAGE_QUEUE_MODE=off` 时只有 prune/CLI 运行才清理。建议把 query 指标改为进程内计数/采样后台批量落库，或命中只读路径不写事件；对写锁竞争 fail-fast/降频，并提供定期清理的明确调度。
- **S2 savings 报告不完整/估算口径标示不足（`tools/wp7_cache_report.py:202-244,248-269,272-293`；`stage_cache.py:1585-1593`）**：`collect_cache_report()` 的 `report["stage_cache"]` 只含 `entries/events/storage/query_embedding`，**没有 `savings`**，丢失 `by_stage` 与 `estimate_basis`；JSON summary 只有两个总数且不含 `estimate_basis`；`render_table()` 不展示 savings（仅 markdown 显示总数+(estimated)）。另外 `avoided_provider_attempts` 是反事实估算（provider 熔断/降级时不一定本会成功发出物理 attempt），名称未标 `estimated`；窗口内历史事件在切回 legacy 后仍会显示。建议报告输出完整 `savings`（含 `by_stage`/`estimate_basis`/`avoided_provider_attempts_estimated` 或明确字段说明）并注明统计仅来自 stage worker 缓存命中事件、当前 `STAGE_QUEUE_MODE`。
- **S3 query cache 隐私与跨 namespace（`query_cache.py:46-66,657-680,738-824,1004-1010`；`db.py:676-692`）**：`query_hash`/`embed_text_hash` 为无盐 SHA-256，短查询可离线字典反推；共享 key 不含 namespace，但表有 namespace 列且 ON CONFLICT 会覆盖，`/v1/stats/llm` 与事件保留 30 天只有 TTL 无按 namespace/用户删除钩子。建议使用密钥化 HMAC 或移除多余 hash 列，namespace 入 key/清理条件，并提供按 namespace/用户清理 query 缓存与事件的方法并接入隐私删除流程。
- **S4 legacy embedding 空签名行在 preprocess 版本升级后仍被复用（`db.py:4254-4262,4282-4307`）**：`embedding_reusable`/`missing_embedding_ids` 对 `content_hash`/`hash_version`/`preprocess_version` 为空的历史行视为可复用；探针显示 `preprocess_version=''` 的旧行在 `article-embed-v2` 下 `reusable_under_v2=true`。当前 `article-embed-v1` 下可接受，但未来切换 preprocess 版本会静默复用旧向量且测试只覆盖非空签名行。建议版本变更时一次性强制重嵌 legacy 行，或记录 legacy 默认版本用于比较并补测试。
- **S5 worker 每轮 run_once 末尾执行 prune 写事务（`stage_worker.py:896-906`；`stage_cache.py:1197-1238`）**：`_worker_loop` 每 poll（默认 2s）调用 `run_once()`，即使无任务也打开连接执行 DELETE 过期行/事件/共享 query 行并 commit；空闲 worker 也持续制造写锁竞争。建议按时间间隔节流（如 ≥60s/仅在写事件后），容量清理保留必要触发。
- **S6 query cache 的 `put/invalidate` 与 `embed_query_vector` key 口径不一致（`query_cache.py:211-239,363-369,899-916`）**：`put/invalidate` 默认 `embed_text=None`（使用 normalized），`embed_query_vector` 用原始 `raw_query` 作 embed_text hash；带多余空白/全角差异的查询无法通过 `invalidate(model, query)` 删除。当前无调用方，但 API 易误用；建议统一 key helper 或移除未用方法。
- **S7 测试覆盖缺口**：跨 worker 测试为同进程清空本地 cache 后复用同一 `conn`，不是两个真实进程/两个连接；第二个 search 测试 `worker_count==1`（同 pid）；未直接测试 query shared 的真实只读 DB、写锁 busy 超时、`QUERY_EMBED_CACHE_ENABLED=0` 共享行为、进程内单飞并发指标；prompt/schema 失效只测 key builder（`test_wp7_cache.py:186-228`），未做 worker 端到端；evidence span 仅测默认 legacy/off。建议补多进程/只读/锁竞争、canary/路由失效、segmented+normalize span 与指标断言测试。

## 6. 实际命令与结果（独立执行，Python 进程内清除全部含 proxy 的环境变量）

| 门禁 | 命令（摘要） | 结果 |
|---|---|---|
| 定向 WP7/WP5 | `.venv\Scripts\python.exe -c "...清 proxy...; pytest.main(['-q','-p','no:cacheprovider','tests/test_wp7_cache.py','tests/test_wp7_embeddings.py','tests/test_wp7_input_budget.py','tests/tools/test_wp7_cache_report.py'])"` | **41 passed in 9.94s**，exit 0 |
| 全量 pytest | 同上，`pytest.main(['-q','-p','no:cacheprovider'])`（cwd=`E:\news-insight`） | **1039 passed in 200.59s (0:03:20)**，exit 0 |
| ruff | `.venv\Scripts\python.exe -m ruff check app tests tools --no-cache` | **All checks passed!**，exit 0 |
| mypy | `.venv\Scripts\python.exe -m mypy app tools` | **Success: no issues found in 80 source files**，exit 0 |
| YAML | `.venv\Scripts\python.exe tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |
| 只读探针 | `E:\news\.local\wp5-review\probe.py`、`probe_span2.py`、`probe_latency.py`、`probe_key_route.py`（`-X utf8`，清 proxy） | 见 §4 证据；均 exit 0，无真实正文/密钥输出 |

说明：全量 1039 passed 与实现报告一致（报告 1039 passed in 197.64s）；未出现失败/跳过；测试期间未修改业务代码/测试，未启用生产 flag。

## 7. 已通过项与兼容性核验（补充）

- **Stage cache 基础键/校验/失效/回退**：见 §3；`test_wp7_cache.py` 覆盖内容/模型变化（worker 端到端，`:427-471`）、prompt/schema/config 组件（`:186-228`）、namespace 隔离与 purge（`:793-833`）、TTL=0、容量、损坏与写失败回退（`:353-425,474-514,756-832,958-977`）、降级不缓存（`:668-755`）。
- **legacy 不宣称收益**：`stage_cache` 仅由 `stage_worker` 调用（全仓 grep：`lookup_stage_cache/store_stage_cache` 只在 `app/stage_worker.py:695-707,785-821` 与 `stage_queue.py:849` 写入路径）；legacy pipeline 无调用；`test_wp7_cache.py:1031-1042` 断言 fresh DB savings=0/hit_rate=0；生产 `STAGE_QUEUE_MODE=off` 时 stage cache 不产生新 hits，报告未宣称生产收益（实现报告 §实测收益与未量化项明确标注）。
- **WP1/WP3 兼容**：stage cache 写入与阶段结果同事务（`stage_queue.py:843-894`），失败被吞不影响阶段成功；WP1 embedding 可重试/失败补偿测试随全量通过（`tests/test_wp1_recovery_visibility.py` 等）；WP3 迁移/worker/resilience 测试随全量通过；`cached_stage_extra` 保留 engine metadata/shadow 重建路径（`:1122-1448`）。
- **query cache 基础**：key 含模型/预处理版本/两个 hash；TTL=0 禁用、模型/版本变化 miss、损坏重算、共享不可用回退（单测 `:560-696`；锁竞争探针返回正确向量）；默认开关 `QUERY_EMBED_CACHE_SHARED_ENABLED=1` 且可一键降级纯进程内。
- **输入预算默认行为**：默认 legacy/off 未改旧行为（`test_wp7_input_budget.py:132-160,192-234,243-315`）；分段在 relevance/value/embedding 的真实 prompt/runtime 已接入（`:192-234,343+`）；near duplicate 仅 hints 不合并（`test_wp7_cache.py:579-667`）。
- **隐私/数据内容边界**：stage_cache 无 body/prompt/secret 列，meta 过滤；但 cached `result_json` 含派生字段的原文片段（extraction `raw_text` ≤500 字/字段、tags/classify `evidence` ≤200、relevance_reason ≤300、value reason 等）——这是阶段结果本身（也存于 `analysis_stage_results`），不是全文/prompt，但若“禁止正文”按最严格子串口径理解需注意；删除独占文章缓存/清理 helper 已有，但当前无在线文章/用户删除端点调用，仅 prune 自动级联。

## 8. 未验证 / 收益边界

1. **未做真实多进程/生产压测**：跨 uvicorn worker 共享 query cache 仅以清本地缓存 + 同进程/同连接模拟；未在真实多进程、8 worker、20 并发 2h、只读挂载、SQLite 锁竞争下测量命中率/延迟/WAL。
2. **无真实 tokenizer/真实 provider 计费**：`estimated_avoided_tokens` 与 `stage_budget.tokens` 均为 `chars/2` 估算；`avoided_provider_attempts` 为每 hit 计 1 的反事实估算，不是 provider 账单或物理 attempt 记录；未接入离线 tokenizer（报告已说明）。
3. **无生产收益证据**：未读取/修改生产 DB、未启用 `STAGE_QUEUE_MODE=worker`、未跑真实 LLM/embedding 缓存命中；生产当前 stage cache 0 行，不能宣称真实降本/延迟收益；合成测试中的 5 avoided attempts/115 tokens 仅证明口径可计算，不代表生产。
4. **隐私删除仅单测 helper**：未发现现有文章/用户删除 API，`delete_article_cache/purge_stage_cache` 仅被测试调用；query cache 无按用户/namespace 清理；未做真实数据删除演练。
5. **未验证质量门**：缓存仅做 schema/engine 非降级校验，不是内容质量/人工验证；WP4 质量门槛与生产灰度仍受 WP0 记录约束。
6. **未触碰生产/未写业务文件**：本审查未改 `E:\news-insight` 代码或测试，未改配置/容器/DB；仅在 `.local\wp5-review` 写临时探针/临时 DB（合成数据）并写本报告。

## 9. 复审建议（最小修复顺序）

1. 修 M1：把路由/canary 决策与上游配置纳入 key 或查询条件，并校验命中行底层 engine 与当前 route 一致；补 canary/上游模式回归测试。
2. 修 M2：为 segmented/normalize 建立原文坐标映射并修正裁剪 marker end；补对应 evidence 原文定位测试。
3. 修 M3：拆分 shared/process/coalesced 计数与延迟口径，避免 coalesced 进入 hit_latency/hit_rate；补并发首查/本地命中/共享命中指标测试。
4. 处理 S1/S2/S3（热路径写、报告 savings 完整性/估算标注、query 隐私清理），再复跑定向+全量+静态门禁并复审。

---

## 10. 复审结论（2026-12-31 23:14–23:25，WP5 修复后独立复核）

**最终结论：PASS（3 Must 已修复并经独立探针复现；S1–S7 已处理；残余 1 项非阻塞 Should 见 §10.4）**

> 本节覆盖 §1 原始 FAIL 结论。复审依据 `E:\news\docs\implementation-reports\wp5-implementation-report.md` 追加“复审修复记录”；只读复核源码/测试，独立运行门禁与探针（`E:\news\.local\wp5-review\rereview_probe.py`，合成临时 DB），仅追加本报告，未改代码/测试/生产，未 commit/push/reset/clean。

### 10.1 Must 修复独立复现

| 项 | 修复位置（复核） | 独立探针结果 | 结论 |
|---|---|---|---|
| **M1 缓存键路由/canary/上游要素** | `app/stage_cache.py:287-347,350-412,415-520`；`app/stage_worker.py:696-723,810`；`app/ingest.py:146-284` | `canary 0→100`：`key_changed=true`、`config_changed=true`；50% canary 下对不同 article_id 分别为 `rule_route=rules` / `legacy_route=legacy`，`keys_differ=true`，`cache_hit_route_compatible(..., cached_engine='llm')` 在 rules 文章上为 `false`；`CLASSIFY_ENGINE_MODE: legacy→rules` 后 tags/extract/relevance/value 的 `stage_version_changed=true` 且 `key_changed=true`；端到端改 `EXTRACTION_PROMPT_VERSION`：7 阶段成功，唯一 LLM 调用为 `['extract']`（其余命中旧缓存，runtime 1 次），prompt 变更自动 miss 生效 | **通过** |
| **M2 原文 evidence span / 裁剪 marker** | `app/input_budget.py:489-580,583-766,769-948`；`app/stage_executors.py:810-898` | 合成正文含导航/样板/尾事实与 6297 字：`segmented_off`、`legacy_text`、`segmented_text` 均 `space=original`、`has_span=true`、`in_original=true`（`body[start:end]==raw_text`）、`verified=true`；html-only（body 为空、仅 body_html）：`space=unavailable`、`has_span=false`、`verified=false`（不伪造 span）；tiny-budget（100 字）marker：`declared_start=0`、`declared_end=84`、`included_chars=84`、`end_matches=true` | **通过** |
| **M3 query 缓存命中率/延迟口径** | `app/query_cache.py:284-388,1004-1123,1193-1411` | 2 并发同查（模型 0.4s）：`runtime_calls=1`、`shared_hits=0`、`shared_misses=1`、`shared_hit_rate=0.0`、`coalesced=1`、`hit_latency.count=0`；本地命中阶段：`shared_hits=0`、`local_hits=1`、`hit_latency.count=0`；新 worker 共享命中：`runtime_calls_b=0`、`shared_hits=1`、`shared_misses=1`、`shared_hit_rate=0.5`、`hit_latency.count=1`、`mean=0.0ms`（<100ms） | **通过** |

### 10.2 Should 修复复核

- **S1 热路径写/锁竞争（通过，留有界说明）**：`query_cache.py:38-41,608-808,1193-1411`（缓冲阈值 32/5s、共享写 50ms 超时、5s 写失败退避）；`stage_worker.py:126,911-929`（prune 按 60s 节流）。独立探针持有 `BEGIN IMMEDIATE` 写锁时：本地命中 **0.054s**、新查询 **0.003s**、stats **0.058s**（均 <0.6s，未再出现原约 1.27s 阻塞）。说明：首次/每 5s 缓冲 flush 在持锁时仍可能等约 50ms（受 50ms timeout 限制），属可接受有界代价。
- **S2 savings 报告/估算标注（通过）**：`stage_cache.py:1545-1578,1720-1733`；`tools/wp7_cache_report.py:211,250-268,295,324-325`。探针 `collect_cache_report` 的 `stage_cache` 已含 `savings`（`avoided_provider_attempts`/`avoided_provider_attempts_estimated`/`estimated_avoided_tokens`/`by_stage`/`estimate_basis`/`source_scope`），summary 含 `stage_cache_savings_estimate_basis` 与 `stage_queue_mode`，`render_table` 含 savings。
- **S3 query 隐私/namespace/HMAC/purge（通过）**：`query_cache.py:50-83,811-880,1239-1250,1314-1319`；`db.py:658-671,980-984`（事件表 namespace 迁移）；`stage_cache.py:1453`（namespace purge 接入 query 清理）。探针：不同 namespace key 不同、HMAC key `key-1` vs `key-2` key 不同；两个 namespace 各 1 条，purge `ns-a` 返回 `entries_deleted=1, events_deleted=1`，`ns-b` 条目/事件保留（`events_ns_b=1`）。
- **S4 legacy embedding 版本比较（主体通过，残余 1 项见 §10.4）**：`db.py:4143-4145,4260-4270,4290-4317`。探针：legacy 空 `preprocess_version` 在 v1 下 `reusable_v1=true`，在 v2 下 `reusable_v2=false`（主复用/补偿发现已修复）。
- **S5 worker prune 节流（通过）**：`stage_worker.py:126,911-929`；`settings.py:611-612`（默认 60s）；回归测试 `test_worker_prune_throttled_between_run_once_calls` 随定向套件通过。
- **S6 put/invalidate key 口径（通过）**：`query_cache.py:237-253,390-412`（默认 `embed_text=原始 query` 并支持 namespace/hash_key）；回归 `test_query_cache_put_invalidate_match_embed_raw_query_key` 通过。
- **S7 测试补强（通过，边界仍有说明）**：新增 M1/M2/M3/S1/S3/S4/S5/S6 与 worker canary/prompt 端到端回归；本次独立运行 WP5 四文件 **51 passed**、扩展（含 `test_wp6_routing.py`、`test_yaml_lint.py`）**108 passed**、全量 **1049 passed**。仍属合成/单机测试，未做真实多进程/生产压测（沿用 §8 边界）。

### 10.3 复审门禁实际结果（独立执行；Python 进程内清除全部含 proxy 变量；`E:\news-insight\.venv`）

| 门禁 | 命令（摘要） | 结果 |
|---|---|---|
| WP5 四文件定向 | `pytest.main(['-q','-p','no:cacheprovider','tests/test_wp7_cache.py','tests/test_wp7_embeddings.py','tests/test_wp7_input_budget.py','tests/tools/test_wp7_cache_report.py'])` | **51 passed in 14.83s**，exit 0 |
| 扩展定向（WP5 四文件 + `test_wp6_routing.py` + `test_yaml_lint.py`） | 同上额外加入两个文件 | **108 passed in 20.49s**，exit 0 |
| 全量 pytest | `pytest.main(['-q','-p','no:cacheprovider'])` | **1049 passed in 203.93s (0:03:23)**，exit 0 |
| ruff | `.venv\Scripts\python.exe -m ruff check app tests tools --no-cache` | **All checks passed!**，exit 0 |
| mypy | `.venv\Scripts\python.exe -m mypy app tools` | **Success: no issues found in 80 source files**，exit 0 |
| YAML | `.venv\Scripts\python.exe tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |

说明：实现报告记“定向 71 / 扩展 107 / 全量 1049”，本次独立计数为 51（四文件）/108（含 wp6+yaml）/1049（全量）；差异来自纳入的测试文件集合/计数口径，不影响全量 1049 passed 与新增回归均被收集通过。

### 10.4 剩余项（非阻塞 Should，不改变 PASS）

1. **S4 残余：`record_embedding_failure` 仍把空 preprocess 视为当前版本**（`app/db.py:4461-4466`）：其 SQL 条件仍为 `COALESCE(e.preprocess_version,'')='' OR e.preprocess_version=?`。独立探针：legacy 空 `preprocess_version` 的 embedding 行在 `preprocess_version='article-embed-v2'` 下调用 `record_embedding_failure(..., text_hash=th)` 返回 **attempts=0、failure_state_rows=0**（未记录 retryable/退避状态）。影响有限：`missing_embedding_ids` 已能识别该 legacy 行不可复用，后续补偿仍会重算；但在升级窗口内失败不进入 WP1 retryable/backoff/覆盖率 retryable 统计。建议将该 SQL 的 legacy 空版本按 `LEGACY_EMBEDDING_PREPROCESS_VERSION` 比较（与 `embedding_reusable`/`missing_embedding_ids` 一致），并补一条失败状态回归。
2. **S3 隐私 purge 的缓冲副作用（提示）**：`purge_query_cache(namespace=...)` 会清空全部进程内待刷 query 事件缓冲（`query_cache.py:870-878`），可能丢弃其他 namespace 尚未 flush 的指标（只影响可观测计数，不影响向量/业务）；可接受，若希望精确按 namespace 清理可给缓冲行保留 namespace 过滤。
3. **S1 首次 flush 仍有界等待**：本地命中后首个缓冲事件在持写锁时可能等到 50ms busy_timeout 后失败退避（探针 local_hit 0.054s）；已远低于原 1.27s 且受 0.6s 容忍门槛内，无需阻塞。
4. **未验证边界沿用 §8**：真实多进程/生产等价压测、真实 tokenizer/provider 账单、生产 cache 实际收益与生产启用均未验证；本次未触碰生产。

### 10.5 复审状态

- 本报告仅追加 §10；未改实现/测试/配置/生产，未 commit/push/reset/clean。
- 最终判定：**PASS**（3 Must 已消除；S1–S3/S5–S7 已处理；S4 主复用逻辑已修复，仅余上述非阻塞失败状态一致性 Should）。
