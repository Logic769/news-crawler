# WP0 基线报告：news-insight（门禁 + WP2/WP3/WP4 差距盘点）

- 生成时间：2027-01-01（本地）
- 仓库/worktree：`E:\news\.agents\worktrees\fast-release-2027-01-01\news-insight`
- 分支：`fast-release/2027-01-01`
- HEAD：`6b0be4a9b7835d399d4f78db8bd9996ddbe00fa3`（2027-01-01 04:04:24 +0800，`feat: semantic search, value pipeline and reliability hardening (WP0-WP11)`）
- 初始 `git status --porcelain=v1`：空（clean）。未改动/未 reset/未 clean/未 commit/push 原工作区 `E:\news`、`E:\news-insight`、`E:\insight-web`、`E:\androidapp`；未接触 `E:\newsdocker`、生产容器/DB、真实 LLM/embedding 外部服务。
- 证据目录：`E:\news\.local\fast-release-2027-01-01\wp0\`。本报告只含汇总数字、脱敏路径、命令与 exit code，不含密钥/正文/用户数据。

## 1. 环境与版本

| 项 | 值 | 说明 |
|---|---|---|
| 系统默认 Python | 3.14.11（`C:\Python314\python.exe`） | 缺 `httpx`，无法收集测试；仅用于对照 |
| 项目 venv Python（实际执行） | 3.14.7（`E:\news-insight\.venv\Scripts\python.exe`，`-B` 不写字节码） | 只读使用原仓库已有 venv；CWD 固定为 worktree |
| ruff | 0.17.5（venv，与 pyproject/CI 固定一致）；全局 `ruff.exe` 为 0.17.3 | venv 结果为准 |
| mypy | 2.4.1（venv，固定）；全局为 2.4.0 | venv 结果为准 |
| pytest | 9.2.0 | venv |
| 依赖 | fastapi 0.165.0、httpx 0.28.1、numpy 2.6.0、PyYAML 6.0.3 | 均来自既有 venv，未安装新包 |

所有命令执行前清除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 及对应小写变量；未设置/调用任何真实 LLM key。测试套件本身离线（CI 注释亦声明 LLM/上游 HTTP 均由测试替身替换），未额外注入 `LLM_KILL_SWITCH`/`EMBEDDING_BACKEND=none`（测试内按用例 `monkeypatch` 设置）。

## 2. 实测命令、exit code、耗时与结果

| # | 命令（worktree 根目录） | exit | 耗时 | 结果 | 原始日志 |
|---|---|---:|---:|---|---|
| 1 | 默认 `python -X utf8 -m pytest -q`（3.14.11） | 2 | 39.28s | 61 collection errors：`ModuleNotFoundError: No module named 'httpx'`；环境缺依赖，不能作为基线 | `insight-pytest-globalpy-collection-failed.log` / `.meta.txt` |
| 2 | `& E:\news-insight\.venv\Scripts\python.exe -B -X utf8 -m pytest -q` | 1 | 486.79s（pytest 报 481.71s） | **1101 passed, 1 failed, 1 warning**；失败 `tests/tools/test_check_supply_chain.py::test_repo_passes_supply_chain_check`：`SBOM wp10:requirements_lock_sha256 does not match requirements.lock`（初始 CRLF checkout） | `insight-pytest.log` / `insight-pytest.meta.txt` |
| 3 | `ruff check app tests tools`（venv 0.17.5） | 0 | 0.63s | All checks passed! | `insight-ruff.log` |
| 4 | `mypy`（venv 2.4.1） | 0 | 62.26s | Success: no issues found in 83 source files | `insight-mypy.log` |
| 5 | `python -X utf8 tools/yaml_lint.py`（venv） | 0 | 0.29s | all 2 YAML files parsed | `insight-yaml-lint.log` |
| 6 | `python -X utf8 -m compileall -q app tests tools`（venv） | 0 | 0.42s | exit 0，无输出 | `insight-compileall.log` |
| 7 | 对照：全局 ruff 0.17.3 / mypy 2.4.0 | 0 / 0 | 0.41s / 30.49s | 同样全过（版本与固定值不同，仅记录） | `insight-*.globalpy.log` |
| 8 | LF 修正后定向：`pytest -q tests/tools/test_check_supply_chain.py` | 1 | 2.31s | **9 passed, 1 failed**；`requirements_lock_sha256` 已匹配；仍失败 `SBOM wp10:model_manifest_sha256 does not match MODEL_MANIFEST.json` | `insight-supply-chain-retest.log` |

### 2.1 CRLF 处理与前后结果（按 lead 指示，仅 worktree）

- 初始 worktree 因全局 `core.autocrlf=true` 检出 CRLF；`git config --worktree core.autocrlf false` 失败（exit 128：未启用 `extensions.worktreeConfig`；为避免修改原仓库共享配置，未启用扩展），改用逐命令 `-c core.autocrlf=false` + 从 Git index blob 精确重写 worktree 内全部 tracked 文件（210 个），不触碰原工作区。
- 重写后：所有 tracked 文件与 HEAD blob 逐字节一致（脚本比对 210/210，mismatch=0）；`git -c core.autocrlf=false add -u` 仅刷新 index stat 缓存（`git diff --cached` 0 行），最终 `git status --porcelain=v1` 为 0 行（clean）。
- 前后对比：初始全量 1101 passed / 1 failed（requirements.lock CRLF 哈希不匹配）；LF 后 `requirements.lock` 匹配（LF sha256 `db2595…` 与 SBOM 一致），但暴露出 **`MODEL_MANIFEST.json` 的 SBOM 记录哈希为 CRLF 哈希 `8dccd0…`，而 HEAD 规范 blob（LF）哈希为 `79d7a1…`**。即仓库 SBOM 自身口径不一致：`requirements_lock_sha256` 记 LF 哈希，`model_manifest_sha256` 记的是 Windows CRLF 工作区哈希。原始 `E:\news-insight\MODEL_MANIFEST.json` 实测 CRLF（6075 字节，sha256 `8dccd0…`），与 SBOM 对上；纯净 LF checkout/CI 上该测试也会失败。该问题不是本 worktree 引入，属于仓库基线缺陷（需 A/lead 修 SBOM 或生成流程）。

### 2.2 关键日志路径

`E:\news\.local\fast-release-2027-01-01\wp0\` 下：
- `insight-pytest.log`、`insight-pytest.meta.txt`（最终全量基线）
- `insight-pytest-globalpy-collection-failed.log`（环境缺 httpx 对照）
- `insight-supply-chain-retest.log`（LF 后定向复测）
- `insight-ruff.log`、`insight-mypy.log`、`insight-yaml-lint.log`、`insight-compileall.log`、`insight-gates.meta.txt`
- 辅助脚本：`recheckout_lf.py`、`compare_head_blobs.py`（仅 worktree 重检出与 HEAD 字节比对）

## 3. 测试证据索引（本次实际通过）

- WP2/3 阶段队列、租约、fencing、reaper、关闭、重试：`tests/test_wp4_stage_queue.py`（42 个测试，含 `test_two_workers_compete_and_only_one_claims_each_stage`、`test_heartbeat_renews_lease_and_fencing_blocks_stale_worker`、`test_429_backoff_retry_after_jitter_and_max_attempts`、`test_budget_circuit_pause_defers_without_retry_quota`、`test_forced_kill_then_restart_resumes_only_unfinished_stages`、`test_shutdown_releases_inflight_lease_without_consuming_retry`、`test_graceful_shutdown_finishes_inflight_within_grace`、`test_claim_100_same_transaction_blocked_rows_do_not_starve_ready`）。
- 降级/并发/预算/熔断：`tests/test_wp3_resilience.py`（11 个，含 `test_os_kill_lease_expiry_reaps_and_restart_only_runs_unfinished`、`test_restart_reruns_only_failed_stage_without_double_billing`、`test_budget_reservation_race_reserve_settle_release`、`test_persistent_circuit_breaker_half_open_single_probe_and_400_no_retry`）。
- 就绪：`tests/test_wp2_readiness.py`（14 个，含 worker stopped/stale heartbeat、队列/投影阈值、缺表/垃圾心跳）；`tests/test_wp2_seq.py`（21 个，seq 幂等/乱序/水位）。
- 接收与对账：`tests/test_wp3_ingest.py`（18 个，含幂等不重复建 stage）；`tests/test_wp3_reconcile.py`（7 个，dry-run/apply 幂等、gap 分类、API/DB 模式）。
- 缓存/embedding/预算输入：`tests/test_wp7_cache.py`（21 个，含 key 因子、TTL/容量/损坏、worker 命中零物理调用、降级不缓存、TTL=0 禁用）；`tests/test_wp7_embeddings.py`（17 个，single-flight、共享查询缓存、embedding stage 复用）；`tests/test_wp7_input_budget.py`（11 个）。
- 路由/热路径/索引：`tests/test_wp6_routing.py`（20 个）、`tests/test_wp6_hotpath.py`（10 个）、`tests/test_wp8_insight.py`（10 个，含 EXPLAIN 无 TEMP B-TREE、只读缺索引 fail-fast、语义查询不取全量正文）；`tests/test_wp9_pagination.py`（total_scope）。
- 规则深测：`tests/test_extraction_field_extractors.py`（652 行）、`tests/test_extraction_rules.py`（552 行）、`tests/test_extraction_routing.py`（628 行）；本地模型准入 `tests/tools/test_local_model_admission.py`。

## 4. 对目标工作包逐项差距（已实现 / 部分 / 缺失）

### WP2 — durable stage queue、worker、job projection（C）

| 条目 | 状态 | 代码证据（file:line） | 测试/差距 |
|---|---|---|---|
| 2.1 持久 stage 字段、lease、epoch fencing、心跳、reaper | **已实现** | 表字段：`app/db.py:557-605`（`attempt/lease_owner/lease_until/lease_epoch/heartbeat_at/next_attempt_at/started_at/finished_at/error_category/engine` 等）；CAS claim：`app/stage_queue.py:531-684`（`WHERE status IN (...) AND lease_epoch=?`，epoch+1）；心跳续租校验 owner+epoch：`stage_queue.py:686-725`；完成/失败按 `stage_key+status='running'+lease_owner+lease_epoch` 栅栏：`stage_queue.py:741-900`、`903-994`；reaper 只动过期 running 且带 epoch 条件：`stage_queue.py:1071-1153` | `test_wp4_stage_queue.py` 相关测试全过；schema 中 epoch 字段名为 `lease_epoch`（计划写 `epoch`，语义等价）。 |
| 2.2 worker readiness/心跳/队列 oldest age/吞吐/租约回收/优雅关闭 | **已实现** | 心跳注册/刷新/停止/reaper 记录：`app/stage_worker.py:159-308`；`StageWorkerPool.start/stop/run_once`：`stage_worker.py:843-1001`；CLI：`stage_worker.py:1044-1094`；readiness 只读检查 capability→worker→queue→projection→failures→legacy，未就绪 503：`app/readiness.py:549-770`，`/v1/ingest/readiness` 路由 `app/main.py:2110-2115`；优雅停机接入 lifespan：`app/main.py:677-696`，compose `stop_grace_period: 30s`（`docker-compose.yml:14-15`） | `test_wp2_readiness.py`、`test_wp3_resilience.py`、`test_wp4_stage_queue.py` 全过。残风险：worker 与 API 同进程时由独立心跳线程续心，单 stage 卡死若心跳仍新鲜，队列 `running_fresh` 分支可能弱化 `queue_no_consumption` 告警（见 `readiness.py:641-657`）。 |
| 2.3 jobs 从 stage ledger 派生进度/部分完成/暂停原因；请求幂等 key；暂停/取消/恢复语义 | **部分** | 已有：`POST /v1/jobs` 幂等 key + 相同 payload 复用：`app/jobs.py:112-149`、`app/main.py:2919-2923`；暂停仅 LLM 预算/熔断/kill switch：`app/jobs.py:380-413`，恢复 `jobs.py:435-527`，自动恢复默认关：`settings.py:475-483`；阶段进度查询 `GET /v1/jobs/{id}/stages`：`app/main.py:3003-3084`；stage run 状态→job 投影 `stage_queue.py:205-268`、`391-459` | **缺口**：`POST /v1/jobs` 在 `stage_queue_mode != off` 只建 `analysis_runs` 关联（`jobs.py:163-176`），实际执行仍固定走 `analyze_batch`（`jobs.py:309-312`），`pipeline.py` 中完全没有 `stage_queue/ensure_stages` 引用；该 run 不会生成 stage 行，`/v1/jobs/{id}/stages` 为空，job 不是从 ledger 派生。**没有取消 API**（`main.py` 仅 `POST /v1/jobs/{job_id}/resume`，`main.py:3086`）；resume 重新跑 legacy `analyze_batch`，不是“仅调度未完成 stage”。 |
| 2.4 worker/API 资源隔离参数化；单写者约束；1/2/4 worker 选最大稳定吞吐 | **部分** | 参数：`STAGE_WORKER_CONCURRENCY`（`settings.py:602-604`，1–64）、`STAGE_CLAIM_BATCH`、`LLM_MAX_CONCURRENCY`、`NEWS_SOURCE_MAX_CONCURRENCY`；SQLite 多 worker claim 用 `BEGIN IMMEDIATE`+epoch CAS（`stage_queue.py:543,643-651`）；共享并发额度 SQLite 租约（`app/concurrency.py:171-283`） | **缺口**：`docker-compose.yml:1-18` 只有单个 `insight` 服务，无独立 worker 服务；`STAGE_QUEUE_MODE` 默认 `off`（`docker-compose.yml:71` / `settings.py:492-497`），worker 仅在 API 进程内启动（`main.py:677-689`），无 CPU/内存/进程级资源隔离；未发现 1/2/4 worker 稳定性/吞吐实测产物。 |
| 2.5 只读 reconciliation（crawler seq→ingest→stage→projection→embedding）与单项补偿 | **部分** | `app/reconcile.py:371-624` 分类 `missing_in_insight/hash_mismatch/stage_incomplete/queued_stale/outbox_backlog/orphan/legacy`；stage 缺口按 `stage_version/status` 比对 `reconcile.py:467-509`；显式 apply 默认关闭、按上限重放事件：`reconcile.py:627-670`、`673-788`；CLI 与试验 `test_wp3_reconcile.py` 7 项通过 | **缺口**：`REQUIRED_STAGES = ingest.STAGES_REQUIRED`（`reconcile.py:25`），而 `STAGES_REQUIRED` 不含 AUX `embedding`（`app/ingest.py:33-35`），reconcile 无 `embedding_missing` 分类/嵌入覆盖率补偿；apply 只能整事件 re-ingest，无“单项 stage/embedding 重排”入口（补偿依赖 `backfill-embeddings` 或整事件重放，见 `ingest.py:2189`）。 |

### WP3 — LLM 费用治理、抽取与质量路由（D+H）

| 条目 | 状态 | 代码证据（file:line） | 测试/差距 |
|---|---|---|---|
| 3.1 物理 provider attempt 成本账本（尝试/token/时长/retry ordinal/status/价格版本/币种/stage key） | **部分** | 表 `llm_attempts`：`app/db.py:378-408`（trace/job/article_ref/stage/engine/model_version/prompt_version/attempt/duration/status/http_status/input_chars/input+output+cache tokens/estimated/usage_missing/cost/currency/cost_estimated/pricing_version/reservation_id）；写入 `telemetry.record_attempt`：`app/telemetry.py:650-725`；实际在每次物理 HTTP 结果/超时/网络错误后记录：`app/llm.py:392-455`；未知 usage 用字符估算并标 `estimated/usage_missing`（`llm.py:387-391,425-429`）；被 kill/预算/熔断拒绝且未发请求只记阻断不记 attempt（`telemetry.py:728-762`）；价格表版本化/环境变量：`telemetry.py:544-646` | `test_wp2_telemetry.py` 等通过。**缺口**：账本无 `provider`/base_url 字段与 `operation` 字段，仅 `model_version`（`db.py:385-386`），跨 provider 同模型名无法区分；无与供应商账单自动对账产物，费用绝对值未经账单核验（计划要求对账后才报告）。 |
| 3.2 离线成本计数（attempts/1000 篇、成功 stage/1000 篇、cache hit、重试损耗、失败花费、tokens/篇、P50/P95、成本/成功篇） | **部分** | `build_cost_report`：`telemetry.py:2239-2493` 输出 attempts/tokens/cache_hit/failed/priced/missing_cost/cost_per_success_item、按 date/stage/engine/model 分组；P50/P95 延迟在 `collect_llm_stats`：`telemetry.py:1904-1922`（独立聚合） | **缺口**：成本报表未直接输出 per-1000 归一（可由外部脚本派生）、未联合输出延迟 P50/P95、未单列重试损耗/失败花费拆分（仅 failed_attempts 总数）；无 provider usage 时用估算并已标注。 |
| 3.3 预算与并发的原子预留/结算；按 provider/model 独立限流；非 retryable 4xx 不重试；429 服从 Retry-After；有界重试+jitter；持久 circuit half-open 单 probe；kill switch | **部分** | 原子预留 `telemetry.reserve_budget`：`telemetry.py:1118-1305`（`BEGIN IMMEDIATE`、过期回收、global/daily/job 维度、hard 成本+attempt 上限、定价缺失/币种不一致阻塞）；结算/释放：`telemetry.py:1308-1348`；跨进程并发租约 `app/concurrency.py:171-283`（provider/model/source bucket，DB 忙/只读回退本地 semaphore 并记 `fallback_stats`）；`llm.py:179-206` 获取 provider+model slot；429/5xx 退避+jitter：`llm.py:467-472`；非 retryable 4xx：`llm.py:460-466` 立即抛错；熔断 half-open 单 probe：`telemetry.py:1553-1605`（DB `BEGIN IMMEDIATE`+probe_owner/probe_until）、`_db_record` `1608-1700`、`circuit_allow` `1775-1792` | **缺口 1**：`llm.py:470-472` 将 `retry_after` 作为 base 再乘 `0.8–1.2` 抖动并上限 30s，实际等待可短于 429 `Retry-After` 且忽略 >30s 的 Retry-After；违反“429 服从 Retry-After”。**缺口 2**：kill switch 只有全局 `LLM_KILL_SWITCH`（`settings.py:261`、`llm.py:225-227`、`stage_routing.py:168-169`），无单 stage kill switch。 |
| 3.4 cache key 全因子、容量/TTL/损坏回退/失效，**legacy pipeline 实际接入并减少物理调用** | **部分** | 表/事件/关联：`db.py:618-672`；key 组成：`app/stage_cache.py:149-173` = `v+namespace+content_hash+hash_version+stage+stage_version+schema_version+prompt_version+model_version+config_hash`；config 指纹含输入预算/模型/路由/canary：`stage_cache.py:296-412`；TTL/容量/损坏回退/逐条/命名空间 purge：`stage_cache.py:838-1310`、`1379-1514`；缓存命中跳过执行用 `engine=cache`/`provider_attempts=0`：`stage_worker.py:696-765`；降级结果不入缓存：`stage_cache.py:943-949,1148-1151`；旧 pipeline stage 路由见 `stage_routing.py:93-113` | **关键缺口**：`grep stage_cache app` 仅在 `stage_worker.py`、`stage_queue.py`、`stage_cache.py`、`db.py`、`query_cache.py`、`telemetry.py`、`settings.py` 出现；`pipeline.py`/`jobs.py`/`main.py` 的 legacy `analyze_batch` 路径完全不查/不写 stage_cache。默认 `STAGE_QUEUE_MODE=off` 下缓存不减少任何物理 LLM 调用，“开关为开≠legacy 命中”。**次缺口**：key 未含 `article_id` 和 `stage_input_hash`（`stage_input_hash` 仅存表列 `stage_cache.py:63,427`，未进 key 哈希），为内容寻址跨文章复用；计划要求包含 `namespace/article_id + input_hash/hash_version`。测试 `test_worker_stage_cache_hit_zero_provider_calls_and_invalidation` 只覆盖 worker 路径。 |
| 3.5 规则 evidence span/source/confidence 与正负例；分类/相关性/行业/value shadow；本地模型准入/离线权重/许可证/基准/fail-closed | **部分（框架已实现，准入证据不足）** | 规则统一结构含 `evidence_span/confidence/engine/version/warnings`：`app/extractors/base.py:24-53`；`extract_with_rules_v2` 走字段抽取器：`app/extraction.py:933-948`；legacy 规则保持兼容：`extraction.py:879-930`；shadow/hybrid 字段路由：`app/extractors/router.py:45-136,160-245`；阶段路由 legacy/shadow/rules+canary 确定性分桶：`app/stage_routing.py:45-113`；模型文件 size/sha256/revision 校验与加载失败 fail-closed：`app/model_runtime.py:81-292,364-412`；本地模型准入工具：`tools/local_model_admission.py` | 正负例/路由/证据 span 测试：`test_extraction_field_extractors.py`、`test_extraction_rules.py`、`test_extraction_routing.py`、`test_local_model_admission.py` 通过；`docs/implementation-reports/wp5-report.md:92,109` 明示本地模型 license/资源/离线包未核验未安装，真实权重准入与基准未完成；默认全部 legacy/shadow，未启用正式路由。 |
| 3.6 人工金标流水线（≥500、≥50 来源、分层≥10、双人盲标、仲裁、hash/脱敏/split 隔离） | **缺失/阻塞** | `tools/wp1_gold_collect.py:1-8` 注释明确“不生成任何人工标签：annotation.status=pending、gold=null、gold_frozen=false”；工具与 packet 脚本 `tools/build_annotation_packets.py`、`tools/eval_agreement.py` 存在；`docs/implementation-reports/wp5-report.md:92-93` 明示真实 500 篇授权、双人盲标+仲裁、冻结 test gold 仍缺失 | `.local/eval/gold` 有 62 个文件及 `annotator-a/annotator-b/arbiter` 目录，但无授权/冻结人工 gold 证据，且不能以模型标注或旧 AI 标注充当人工 gold；属明确人工依赖阻塞，不宣称达标。 |
| 3.7 frozen train/dev 选策略，holdout 一次；字段 P/R/F1/exact/coverage；置信区间与 gate | **部分（工具齐但缺真实 frozen gold）** | 评估脚本/工具：`tools/eval_extraction_rules.py`、`tools/eval_stage_strategies.py`、`tools/eval_agreement.py`、`tools/score_quality_eval.py`、`tools/eval_schema.py`；测试 `tests/tools/test_eval_extraction_rules.py` 等通过 | 缺授权 500+ 人工冻结 gold 与冻结真实 LLM baseline，`acceptance_eligible` 无法成立；`docs/implementation-reports/wp5-report.md:92,146-147` 说明真实指标不可执行，规则阈值 0.75/0.80 为暂定。未过质量门不得将 rules/hybrid 设正式默认。 |

### WP4 — Search、embedding、查询 API（E）

| 条目 | 状态 | 代码证据（file:line） | 测试/差距 |
|---|---|---|---|
| 4.1 基线分解 keyword SQL/vector decode/cosine/merge/rerank 耗时与峰值 RSS；5k/50k 冷热、候选 50/100/500 | **缺失（本轮未重测）** | 已有可运行脚本：`tools/wp11_db_bench.py`、`tools/wp6_scale_bench.py`、`tools/wp6_index_bench.py`、`tools/generate_perf_dataset.py`、`tools/stress_search.py`、`tools/eval_search.py`；代码注释含历史 50k 数据（`search_semantic.py:117-123,161-168`） | **缺口**：本轮按 lead 收口要求未启动 5k/50k 基准与 RSS 采样；无本机当前代码的分解耗时/冷热/3 次重复原始 CSV/JSON 证据。历史注释不能作为本次验收数据。 |
| 4.2 SQL 前置过滤+有界候选；NumPy batch matmul；线程安全；不直接上 ANN/向量库 | **已实现（代码/正确性）** | 候选 SQL 仅取元数据/向量：`search_semantic.py:46-53,90-104`；未筛选时拆两条 covering 读避免随机回表：`107-159`；有筛选时 `CROSS JOIN` 先收窄 analyzed_articles 再取向量：`161-184`；分块 `_SEMANTIC_SCAN_CHUNK=1024` 与 `np.frombuffer(...).reshape(...) @ qvec`，无 numpy 纯 Python 回退：`43-44,56-87`；模型 runtime embed/rerank 分锁串行：`model_runtime.py:338-339,414-447` | 测试 `test_wp6_hotpath.py`（分块/回退/covering index）、`test_wp8_insight.py`（语义查询不取全量正文）通过；50k 实际收益本机未重测。 |
| 4.3 解耦 `candidate_k` 与 `rerank_k`；rerank 可关/超时/预算最后阶段；超时按 pre-rerank 稳定顺序返回且标示 `rerank_applied=false`；recall@k/nDCG/MRR | **部分** | rerank 可关（`settings.py:455`、`search_semantic.py:724-730`）；异常回退保留 cosine 分（`search_semantic.py:742-746`），`semantic.reranked` 标志（`457-470,871-879`）；hybrid 需 rerank（`748-749`）；`per_category` 与 `rerank_max_per_category` 均在 settings：`settings.py:452-455` | **缺口**：两者未解耦，实际 `k = min(per_category, rerank_max_per_category)`（`search_semantic.py:531`），rerank 候选集与每类最终条数被绑定；**无 rerank 超时/预算/deadline**（`search_semantic.py:735-746` 仅 try/except；`model_runtime.py:436-447` 持锁同步调用，无 timeout）；响应字段叫 `reranked` 而非 `rerank_applied`；无冻结 query set 的 recall@k/nDCG/MRR 对照实测。 |
| 4.4 embedding 每文章独立、持久、可补偿；version 进 key；查询 embedding cache single-flight；缺 embedding keyword 补集；响应 coverage/truncation/fallback；不静默丢文章 | **部分（主体已实现，缺 reconcile 补偿闭环）** | `embedding` 为 AUX stage 独立入队：`ingest.py:33-35`，`ensure_stages` 遍历 `ALL_STAGES`：`ingest.py:822-974`；embedding 版本含 model/embed_chars/dim/backend/preprocess：`ingest.py:266-275`；worker 复用已存在 embedding：`stage_worker.py:691-695`；查询缓存 single-flight（`QueryEmbeddingCache.get_or_compute`）：`query_cache.py:284-388`；缓存 key 含 namespace/model/embed_model/preprocess/query hash：`query_cache.py:50-73`；跨 worker SQLite 共享向量缓存：`query_cache.py:1193-1411`；缺 embedding 时候选关键词补集：`search_semantic.py:647-712`；响应 `embedding_coverage/semantic_candidates_truncated/semantic/fallback_reason`：`search_semantic.py:441-470,844-879`、`main.py:2337-2478`；语义失败回退 keyword：`main.py:2381-2437` | 测试 `test_wp7_embeddings.py`、`test_wp1_recovery_visibility.py`（coverage/complement/fallback/stage embedding 失败可重试）通过。**缺口**：reconcile 不统计/不补偿缺 embedding（同 WP2.5）；没有按“单篇/单 stage”触发 embedding 的 HTTP/CLI 补偿入口（整事件重放或 legacy `backfill-embeddings` CLI）。跨进程查询缓存未做 single-flight（仅缓存已算结果，进程内 single-flight），高并发冷查询会重复 embed。 |
| 4.5 EXPLAIN 调索引、5k/50k 增长规模、write amplification/migration/DB size；total 精确/下界与稳定排序 | **部分** | 列表复合索引与 `_REQUIRED_INDEXES`、只读缺索引 fail-fast、`idx_embeddings_model_article` 覆盖索引：`app/db.py` 索引段（`idx_analyzed_category_time/source_time_id/band_time/industry_time`、`idx_embeddings_model_article`）；筛选查询 `CROSS JOIN` 顺序注释（`search_semantic.py:161-171`）；`/v1/search` 截断时 `total_scope=lower_bound`：`main.py:2466-2478`；稳定 tie-break 注释/排序 `search_semantic.py:805-822` | 测试 `test_wp8_insight.py`（EXPLAIN 无 TEMP B-TREE、旧库补索引幂等、只读缺索引报错）、`test_wp9_pagination.py` 通过；**缺**本机 5k/50k migration/DB size/write amplification 新测数据；`category+date` 仍有回表残余（文档已注明）。 |

## 5. 最高优先级缺口（按工作包）

1. **WP3.4（P0）legacy 路径未接入 stage cache**：`pipeline.py`/`jobs.py` 的 `analyze_batch` 完全不使用 `stage_cache`，默认 `STAGE_QUEUE_MODE=off`，无法证明缓存减少物理 LLM 调用；且 cache key 缺 `article_id`/`stage_input_hash`（`stage_cache.py:149-173`）。
2. **WP2.3（P0）jobs 未由 stage ledger 驱动**：`POST /v1/jobs` 只建关联 run 仍跑 legacy `analyze_batch`（`jobs.py:163-176,309-312`），无 cancel API，resume 非“仅调度未完成 stage”；关联 run 无 stage 行导致 `/v1/jobs/{id}/stages` 空。
3. **WP4.3（P0/P1）rerank 候选/超时/解耦缺失**：`candidate_k` 与 `rerank_k` 绑定为 `min(...)`（`search_semantic.py:531`），无 rerank deadline/预算（`search_semantic.py:723-749`、`model_runtime.py:436-447`），无冻结 query recall/nDCG 对照。
4. **WP3.3（P0）429 Retry-After 不严格 + 无单 stage kill switch**：`llm.py:470-472` 抖动/30s 上限可早于 Retry-After 重试；`settings.py:261` 仅全局开关。
5. **WP2.5/WP4.4（P1）reconcile 无 embedding 缺口/单项补偿**：`reconcile.py:25` 只用 `STAGES_REQUIRED`（不含 embedding，`ingest.py:33-35`），apply 只能整事件重放入口。
6. **WP3.1/3.6/3.7（P0 阻塞）成本对账缺 provider 标识，人工 gold/本地模型准入未闭环**：`llm_attempts` 无 provider/operation（`db.py:378-405`）；`docs/implementation-reports/wp5-report.md:92-93` 真实 500 篇双盲 gold 与本地模型许可/权重基准缺失，规则/本地模型不得切正式路径，不得宣称 ≥50% 实际降本或质量达标。
7. **WP0 基线测试门禁（新发现，直接阻断 CI）**：`docs/supply-chain/insight-sbom.cdx.json` 的 `wp10:model_manifest_sha256` 记录 CRLF 哈希 `8dccd0…`，与 HEAD LF blob 哈希 `79d7a1…` 不符，干净 LF 检出下 `test_repo_passes_supply_chain_check` 失败（`tools/check_supply_chain.py:477-480`）。

## 6. 建议的最小任务拆分与文件 ownership（仅建议，未实现）

| 任务 | 最小改动 | 建议 owner（角色） | 文件 ownership（互不重叠） | 验收证据 |
|---|---|---|---|---|
| T0 修 SBOM 基线 | 用 LF 规范文件重生成 SBOM 或修正 `wp10:model_manifest_sha256`；CI 明确 LF 口径 | lead/A（H 复核） | `docs/supply-chain/insight-sbom.cdx.json`（+ 生成脚本若需要） | `pytest -q tests/tools/test_check_supply_chain.py` 全过；LF 干净检出可复现 |
| T1 legacy stage cache + cache key 补全 | 在 `pipeline.py` 每个 stage 调 LLM 前 look up/成功后 store；key 纳入 `article_id`/`stage_input_hash`（或 RFC 说明内容寻址例外并加防冲突 test）；补“命中减少物理调用”的 legacy 测试 | D（涉及 pipeline 接口与 C/A 对齐） | `app/pipeline.py`、`app/stage_cache.py`、`tests/test_wp7_cache.py`（+ `app/extraction.py` 若注入点） | fake provider 物理调用计数下降；key 全因子/损坏回退测试；旧行为兼容 |
| T2 WP2 jobs/ledger + reconcile embedding | `stage_queue_mode != off` 时 `POST /v1/jobs` 走 `ingest.ensure_stages` 入队并由 `_sync_linked_job` 投影；新增 `POST /v1/jobs/{id}/cancel`；resume 仅重排未完成 stage；reconcile 增加 `embedding_missing` 与单 stage 补偿入口 | C | `app/jobs.py`、`app/ingest.py`、`app/stage_queue.py`、`app/reconcile.py`、`app/main.py`（仅 job/reconcile 路由段）、`tests/test_wp4_stage_queue.py`、`tests/test_wp3_ingest.py`、`tests/test_wp3_reconcile.py` | 双 worker 抢领/restart/cancel/resume 测试；job 进度来自 ledger；reconcile embedding gap 可单补且幂等 |
| T3 WP4 rerank 解耦/超时与基准 | 新增 `candidate_k`/`rerank_k` 独立设置，rerank 线程池/超时保护（超时返回 pre-rerank 稳定序并 `rerank_applied=false`），补 EXPLAIN+5k/50k 3 次基准与 RSS | E | `app/search_semantic.py`、`app/model_runtime.py`、`app/settings.py`（仅检索段，先与 A 冻结字段）、`tools/eval_search.py`、`tools/stress_search.py`、`tools/wp11_db_bench.py`、`tests/test_semantic_search.py`、`tests/test_wp6_hotpath.py` | 超时/异常回退非空且稳定；候选/重排参数分离；5k/50k 冷热 P50/P95/P99 原始 JSON+摘要 |
| T4 WP3 LLM 治理小修 | 429 Retry-After 严格下限（不缩短、允许长等待上限独立配置）；单 stage kill switch（配置+路由+阻断不入账）；`llm_attempts` 增 provider/operation（兼容 expand）；成本报表补 per-1000 与延迟/重试拆分 | D | `app/llm.py`、`app/telemetry.py`、`app/settings.py`（仅 LLM 段）、`app/db.py`（迁移段，需 A 契约）、`tests/test_llm.py`、`tests/test_wp2_telemetry.py` | fake 429 Retry-After 下界/长值；kill switch 单 stage 阻断零物理调用；账本字段与报表断言 |
| T5 WP3 质量门（阻塞项） | 推进真实 500+ 人工双盲 gold/仲裁/冻结测试集与本地模型许可/权重/基准准入；未获授权前保持 legacy/shadow | D+H+lead（需用户/标注授权） | `tools/wp1_gold_collect.py`、`tools/build_annotation_packets.py`、`tools/eval_agreement.py`、`docs/implementation-reports/*`（只新增报告，不动既有产品默认） | 人工签核与冻结 gold hash；未通过前 `acceptance_eligible=false`，不切正式路由 |

## 7. 风险与限制

- 本报告只做基线测量与只读代码盘点，未实现任何修复；未运行真实 LLM/embedding 外部服务或付费调用，因此成本数字未对账单验证，5k/50k 性能未在本机重测。
- 系统 Python 缺依赖导致首次全量收集失败；后续全部基线数字均使用既有 `E:\news-insight\.venv` 的 3.14.7 + 固定 dev 版本，已单独记录全局/venv 版本差。
- CRLF 处理只在 worktree 内操作；最终 worktree `git status` clean 且文件与 HEAD blob 逐字节一致；原工作区未触碰。`MODEL_MANIFEST.json` 的 SBOM 哈希不一致是仓库基线问题，需 lead/A 决策修复。
- 全量 pytest 在 LF 修正后未二次重跑（按 lead 收口要求）；已定向复测 supply-chain 并确认失败原因从 `requirements_lock` 转为 `model_manifest`，其余 1101 项在初始全量中通过。
