# WP3 实施报告：持久分析队列/作业状态与 LLM 韧性

## WP 编号 / owner

- WP 编号：WP3（持久分析队列/作业状态与 LLM 韧性）
- owner：wp3-insight（子代理）
- 实施日期：2026-12-31
- 仓库：E:\news-insight（未修改 E:\news；未修改生产 .env/容器/DB/调度器；未 commit/push/reset/clean）

## 开始 HEAD + 工作区状态（摘要）

- 分支：feat/semantic-search
- HEAD：2a4c55cf64e6b743396b82924d0f2fb8f58be3ef
- 开工前工作区已有大量未提交变更（WP0 基线记录 33 个已跟踪修改 + 99 个未跟踪文件）；本任务只做增量编辑，未覆盖或清理既有变更。
- 本任务修改/新增的文件：
  - 修改：app/db.py、app/settings.py、app/concurrency.py、app/llm.py、app/news_client.py、app/telemetry.py、app/stage_queue.py、app/stage_worker.py、app/readiness.py、app/main.py、app/prune.py
  - 新增：tests/test_wp3_resilience.py
- 未修改任何生产配置；未启动/重启生产容器；未访问生产数据库；未打印敏感信息。

## 修改文件与 DB / API / 行为变化

### 1) 可查询 stage state model（additive）

- `app/stage_queue.py`
  - 保留既有 `analysis_stage_runs` 表/状态机（queued/running/succeeded/retryable/failed/skipped）与 claim/lease/fencing/retry/reaper 语义。
  - 新增 `STAGE_STATES` 与 `load_stage_state(conn, run_id=, namespace=, article_id=, status=, stage=, limit=, offset=)`：返回统一字段（stage_key、status/state、attempt、retry_count、lease_owner、lease_until、lease_epoch、stage_version、stage_input_hash、engine、model、prompt_version、error_category、error_summary、next_attempt_at、retry_after_at、retry_at、started_at、finished_at、queued_at、updated_at、duration_ms、provider_attempts、budget_deferrals、degraded、fallback_reason、analysis_run_id 等）。
- `app/main.py`
  - 新增 `GET /v1/jobs/{job_id}/stages`（operator/service 鉴权，与现有作业接口一致）：支持 `status`（非法值 422）、`stage`、`limit`（1..500）、`offset`；job 不存在 404；未关联 run 返回空列表；返回行把 `article_id` 映射为不可逆 `article_ref`（不返回原始 article_id/正文/提示词），错误摘要经 `telemetry.sanitize_stored_error` 脱敏。
- 现有 `analysis_stage_runs` 已具备所需 lease/hash/engine/error/timestamp 字段；本次无需破坏性重命名。

### 2) 用户可见 job projection（由 durable stage 表重建）

- `app/db.py` `_enrich_jobs`：在保持既有字段（status、progress、attempts、partial、degraded、recovery 等）兼容的基础上，新增 additive `projection`：
  - `state`：queued / running / succeeded / partial / degraded / failed / paused
  - `derived_from`：`stage_queue`（存在关联 analysis_run 的 stage 行）或 `job_row`（旧作业/无 stage）
  - `partial` / `degraded` / `paused`、`retry_after_at`、`next_retry_at`、`stage_counts`、`progress`
  - 关联 run 且存在 stage 行时，状态由 durable stage 行重建（running > 排队/重试 > failed(partial/failed) > degraded > succeeded），因此进程内 future 丢失或 job 行暂时滞后仍能反映阶段事实。
  - 保留 WP1 `recovery`/`recovery_attempts` 字段与暂停判定（budget/circuit_open）不冲突；paused job 的 projection.state=paused。
- jobs API 仍兼容旧结构；新增字段为 additive。

### 3) worker 启动/心跳/退出/异常 + reaper/queue lag 暴露 health/readiness

- `app/stage_worker.py`
  - 新增 `stage_worker_heartbeats` 写入：启动注册（worker_id/mode/started_at/heartbeat_at/pid/hostname/stopped_at=NULL）、空闲/活跃心跳刷新（heartbeat_once 即使无活跃 lease 也刷新）、reaper 运行记录（reaper_at/last_reaped_requeued/last_reaped_failed）、异常写入脱敏 last_error、优雅退出写 stopped_at；`run_once`（--once/测试）注册并在结束时标记 stopped；兼容老列（缺列回退最小列写入）。
  - `worker_status` 增加 additive `runtime`（readiness.operational_summary）。
- `app/readiness.py`
  - 新增共享 `_worker_health_rows` 与 `operational_summary(settings)`：只读（mode=ro）汇总 worker 心跳/停止/stale、reaper 新鲜度、queue lag（最老 queued/retryable 年龄、消费窗口、running fresh）、next_retry_at；不泄露主机名/worker_id/正文。
  - readiness 的 stage_worker 检查增加 reaper 新鲜度（`worker_reaper_stale`，旧手工心跳行 reaper_at 为空时保持向后兼容）；`stage_worker` 检查新增 `reaper_age_seconds`/`reaper_stale_after_seconds`。
  - 阈值使用已有 `STAGE_WORKER_STALE_SECONDS`/`READINESS_QUEUE_*` 与新增 `STAGE_WORKER_REAPER_STALE_SECONDS`（默认 120）。
- `app/main.py`
  - `/health` 新增 additive `stage_runtime`（operational_summary：mode/worker/queue/reaper/healthy/reasons），仍保持 200 存活探针语义，不因 worker 不健康把 /health 变 503。
  - `POST /v1/ingest/articles` 在 `STAGE_QUEUE_MODE=worker` 时先检查 operational_summary：worker 未启动/心跳过期/reaper 过期时返回 503（带 Retry-After），不写入 ingest/事件，避免 drain 把未被消费的事件当成功；读接口可继续降级服务。`off/enqueue_only` 行为不变。
  - `/v1/ingest/readiness` 原有 503 门禁保留（scheduler drain fail-closed）。

### 4) provider/model/source 并发限制跨 worker/跨进程共享

- `app/db.py` 新增 `concurrency_leases` 表（bucket、lease_key、slot、owner、acquired_at、expires_at；PK(bucket,lease_key,slot)）及过期索引。
- `app/concurrency.py`
  - 保留进程内 `get_semaphore` 作为 DB 不可用（缺文件/缺表/只读）时的安全回退。
  - 新增 `acquire(settings, bucket, key, limit, timeout=, lease_seconds=, now=, sleep_fn=)`：`BEGIN IMMEDIATE` 清理过期租约、选择空闲 slot 原子插入；等待不持 DB 事务；超时返 None；`SlotHandle.release()` 仅按 owner 删除自己的 slot（幂等），崩溃由 TTL 过期回收；`active_lease_count` 供诊断。
  - TTL 由 `CONCURRENCY_LEASE_SECONDS`（默认 300）与调用方请求超时*2+30 的较大值决定。
- `app/llm.py`：LLMClient 获取 provider/model 限额改用共享 DB 租约（跨进程）；等待超时语义保持 timeout；异常/退出 finally 释放。
- `app/news_client.py`：来源详情并发上限改用共享 DB 租约（跨进程），保持原有 min(news_detail_concurrency, ...) 与 per-source 语义。

### 5) LLM budget 原子预留/结算 + 安全余量

- `app/db.py` 新增 `llm_budget_reservations` 表（reservation_id 唯一、job_id、day_key、stage、reserved_global/daily/job、reserved_attempt、estimated_cost、settled_cost、currency、pricing_version、status=reserved/settled/released/expired、expires_at）。
- `app/telemetry.py`
  - 新增 `reserve_budget(settings, estimated_cost=, stage=, job_id=, now=, wall_now=)`：`BEGIN IMMEDIATE` 事务内读取 usage + 未过期预留，执行与既有相同优先级的原因判定（budget_pricing_missing / budget_currency_mismatch / budget_unpriced_attempts / budget_hard_limit / budget_attempts_limit）；对硬成本作用域按“剩余额度全额预留”作为安全余量（未知输出长度下避免并发超支），对 attempt 上限预占 1 次物理 attempt；无硬限制/上限时 fast-path 不写库（默认完全关闭）。
  - 新增 `settle_budget`（结算实际 cost，含 null/估算成本）与 `release_budget`（未发出物理请求时释放）；过期 reservation 下次预留时标记 expired；账本不可用且配置了硬限制时 fail-closed（budget_ledger_unavailable）。
  - `evaluate_budget`、`budget_usage`、`record_attempt` 既有 API/返回保持兼容；缺价格/币种不一致/provider usage 缺失显式估算标记逻辑保留。
- `app/llm.py`：每次物理 attempt 前 evaluate_budget + circuit + 共享并发 + `reserve_budget`，成功后/失败有 attempt 记录后 settle 实际 cost；未执行物理请求时 release；并发竞态下超出硬预算的请求在发送前被拒绝并记 budget_rejected 事件（不产生物理 attempt）。
- 默认所有 `LLM_BUDGET_*_{SOFT,HARD,MAX_ATTEMPTS}=0`，未默认开启硬预算；未改生产 .env。

### 6) 持久/共享 circuit breaker + 错误分类/重试

- `app/db.py` 新增 `llm_circuit_breakers`（breaker_key PK、opened_at、probe_owner、probe_until、updated_at）与 `llm_circuit_outcomes`（breaker_key、ts、ok）。
- `app/telemetry.py`
  - 生产路径（now=None 或 wall clock）使用 SQLite 持久状态：closed 状态读取为只读快路径不写库；`circuit_allow` 冷却后用 `BEGIN IMMEDIATE` 原子授予唯一 probe_owner（probe_until 防崩溃卡死）→ 单 probe half-open；其它并发请求返回 false/half_open；`circuit_record` 仅 probe token 持有者可关闭/重开，成功关闭清空 outcomes；窗口/阈值/冷却参数沿用现有 settings。
  - 为兼容既有确定性单测，显式传入“逻辑/单调小时间”（<1e8）时走进程内状态；真实运行（now=None/墙钟）持久化共享，跨进程可见。
  - 400/401 等 client_error 仍不重试（LLMClient 立即抛错）且不计入熔断失败；429 Retry-After、指数退避 + ±20% 抖动、有限 retries 保留；401/403 映射 auth_config、其余 4xx invalid_request 为非重试阶段失败。
  - `reset_circuit_breakers(settings=None)` 兼容旧调用（清内存；传 settings 时清 DB 状态）。
  - `provider_status` 增加 `state_store`（sqlite/memory）；持久状态只读查询，不在 /health 或 /v1/stats/llm 路径写库。
- 与 WP1 recovery/auto-resume 兼容：暂停 job/circuit_open 的 queued 语义、`recovery` 视图、`resume`/auto-resume 字段未改；阶段级 circuit_open 仍为 retryable deferral（不消耗重试额度）。

### 7) llm_attempts / llm_stage_events 计量与报表

- `llm_attempts` 仍为每物理 HTTP attempt 一行；`llm_stage_events` 仍为每逻辑 stage 一行（既有 stage_scope/record_attempt 语义未变）。
- `collect_llm_stats` additive 字段：
  - attempts：`failed`；
  - tokens：`provider_input/output`、`estimated_input/output`、`provider_usage_attempts`；
  - cache_hit：`cache_tokens`；
  - cost：`currencies`、`cost_by_currency`、`pricing_versions`；
  - budget：`reservations`（active、reserved_estimated_cost）；
  - provider：`state_store`（既有字段保留）。
- `build_cost_report` additive 字段：分组与 totals 增加 `failed_attempts`、`provider_usage_attempts`、`cache_tokens`、`cost_by_currency`、`currencies`、`pricing_versions`、`usage_quality`；失败 attempt 增加中文备注；既有分组/字段/`/v1/stats/llm`/cost-report 兼容。
- 统计输出仍不含 article_id/article_ref/trace_id/job_id（回归测试断言）。

### 8) 其他维护

- `app/prune.py`：清理过期 concurrency_leases、把过期 budget reservations 标 expired、删除 7 天前 circuit outcomes（失败忽略，不影响保留期主流程）。
- `app/settings.py` 新增加载的配置键（默认安全，未改生产配置）：
  - `LLM_BUDGET_RESERVATION_TTL_SECONDS`（默认 300，10..7200）
  - `CONCURRENCY_LEASE_SECONDS`（默认 300，10..7200）
  - `STAGE_WORKER_REAPER_STALE_SECONDS`（默认 120，5..7200）

### 9) 数据库变更（全部 additive，无破坏性重命名/删除）

- 新表：`concurrency_leases`、`llm_budget_reservations`、`llm_circuit_breakers`、`llm_circuit_outcomes`。
- 新列（`stage_worker_heartbeats`，经 `_TABLE_ADDED_COLUMNS` 在老库补齐）：`reaper_at`、`last_reaped_requeued`、`last_reaped_failed`、`last_error`。
- 新索引：`idx_concurrency_leases_expires`、`idx_concurrency_leases_bucket`、`idx_budget_reservations_active`、`idx_budget_reservations_job`、`idx_budget_reservations_day`、`idx_llm_circuit_outcomes_key`。
- 旧二进制读取新库不受额外表/列影响；新代码对旧库通过 init_db 幂等补表/补列/补索引；只读部署缺新表/列时由既有 `_missing_schema` 机制快速失败（需可写启动完成迁移）。

## 默认 flag 与回滚

- `STAGE_QUEUE_MODE` 默认仍为 `off`；未开启 worker/持久队列。
- 全部 LLM 硬预算/attempt 上限默认 0；`LLM_CIRCUIT_BREAKER_ENABLED` 保持既有默认 true；kill switch 默认 0。
- 新增配置默认值只影响 TTL/阈值，不改变 legacy 主流程行为；所有新表/字段/API 为 additive。
- 回滚：
  - 保持/切回 `STAGE_QUEUE_MODE=off`（或 enqueue_only）即回退到旧分析路线；worker 模式下的 ingest 健康门禁仅在该模式生效。
  - 硬预算回滚：将 `LLM_BUDGET_*_HARD` / `*_MAX_ATTEMPTS` 设为 0（默认即关闭），reserve/settle 走无写库 fast-path。
  - 熔断回滚：`LLM_CIRCUIT_BREAKER_ENABLED=0`；持久表数据不影响旧代码。
  - 共享并发 DB 不可用/只读时自动回退进程内 semaphore；不阻塞旧部署。
- 未改生产 .env/compose/容器/DB；未启用任何新行为。

## 测试新增与结果

新增 `tests/test_wp3_resilience.py`（11 tests）：

1. `test_stage_state_model_query_and_job_projection_partial`：stage state 查询字段、失败/依赖级联、`/v1/jobs/{id}/stages` 过滤/422/404/脱敏、job projection partial/succeeded/degraded/paused 且 durable stage 优先于滞后 job 行。
2. `test_worker_heartbeat_reaper_readiness_queue_lag_and_ingest_gate`：worker 启动/空闲心跳/退出写 stopped、reaper 过期 503、queue lag 503、/health stage_runtime、worker 未健康 ingest 503 且不落事件、enqueue_only 正常。
3. `test_shared_concurrency_leases_cross_process_release_and_crash_expiry`：共享租约互斥、幂等释放/owner 保护、子进程 os._exit 后 TTL 过期回收、DB busy 超时干净返回。
4. `test_llm_client_cross_instance_shared_limit_uses_db_leases`：两个 LLMClient 实例共享 DB 租约并发上限，结束后无残留 lease。
5. `test_os_kill_lease_expiry_reaps_and_restart_only_runs_unfinished`：子进程 claim 后 OS kill、lease 未过期不回收、过期 reaper 回收为 retryable、重启 worker 只跑未完成阶段且 5 个 LLM stage 各 1 次。
6. `test_restart_reruns_only_failed_stage_without_double_billing`：tags 失败重试成功后，已成功阶段不再调用 LLM/不重复计费（尝试计数 classify=1/extract=1/relevance=1/tags=2/value=1）。
7. `test_budget_reservation_race_reserve_settle_release`：8 线程并发硬预算预留仅 1 个成功、其余 budget_hard_limit；active 时拒绝；release 释放；过期回滚。
8. `test_hard_budget_concurrent_llm_requests_only_one_attempt`：并发 LLMClient 硬预算仅发出 1 个物理 HTTP attempt，第二请求 budget_hard_limit；reservation 结算。
9. `test_persistent_circuit_breaker_half_open_single_probe_and_400_no_retry`：400 不重试/不计熔断；持久 breaker 打开；双线程 half-open 仅一个 probe；跨进程子进程读到 open/half-open 并可关闭；429 尊重 Retry-After + 抖动 + 最多 3 次。
10. `test_stats_and_cost_report_distinguish_usage_quality_and_currency`：区分 provider usage vs 估算 token、失败 attempt、缓存 token/命中、CNY 币种、价格版本、cost_by_currency、usage_quality，且统计不含 job_id/article_ref/trace_id/article_id；保留旧 keys。
11. `test_worker_status_and_health_expose_mode_and_limits`：/health stage_runtime 暴露 mode/worker/queue。

### 实际执行命令与结果（均在 E:\news-insight，清除全部大小写代理变量；Python 进程内清除 HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY 各大小写）

- 定向：`pytest -q tests/test_wp3_resilience.py` → **11 passed in 8.71s**
- 定向兼容（WP2/WP4）：`pytest -q tests/test_wp2_telemetry.py tests/test_wp2_readiness.py tests/test_wp4_stage_queue.py` → **82 passed in 30.26s**
- 全量：`pytest -q` → **986 passed in 223.22s (0:03:43)**（既有 975 + 新增 11；无失败/跳过新增）
- ruff：`ruff check app tests tools` → **All checks passed!**（exit 0）
- mypy：`mypy app tools` → **Success: no issues found in 78 source files**（exit 0）
- yaml lint：`python tools/yaml_lint.py` → **all 2 YAML files parsed**（exit 0）

## 未验证 / 残余风险 / 待决策

1. **未做真实生产/多容器压力验证**：多进程测试使用本机临时 SQLite + 子进程/线程模拟；未在 Docker 多副本、真实 LLM provider、真实 429/超时/网络故障下做 2h 压测；未验证容器环境变量注入/重启策略。
2. **硬成本预算的吞吐取舍（需负责人知悉）**：为在未知输出长度下保证并发不超支，配置硬成本预算时每个受限作用域按“剩余额度全额预留”，实际会把同一受约束作用域的在途请求串行化（同一时刻最多 1 个 in-flight）；默认所有硬预算为 0，不影响现状。如未来启用硬成本预算，需结合吞吐目标评估是否放宽为估算预留+对账/余量策略。
3. **共享并发回退语义**：DB 不可用/只读/缺表时，`concurrency.acquire` 回退为进程内 semaphore（保持单进程安全上限，但跨进程上限不生效）；生产为可写 SQLite，应保持幂等迁移完成。崩溃租约按 TTL 回收，若单次请求超过 TTL（默认 300s 或请求超时*2+30）可能出现短暂超限，需要按实际请求超时配置 TTL。
4. **持久熔断时钟与测试路径**：真实运行使用墙钟+SQLite 共享状态；显式注入 <1e8 的逻辑/单调时钟用于确定性单测时走进程内状态（仅测试/非生产调用）。如果未来生产代码传显式小数值 now 将不共享；当前生产调用均为 now=None。
5. **预算预留账本可用性**：配置硬限制但 SQLite 锁持续繁忙超过重试（4 次/约 5s busy_timeout）时按 fail-closed 返回 budget_ledger_unavailable，可能暂停分析（safety 优先）；默认未配置硬限制时不写账本、不受影响。
6. **worker 心跳表保留**：readiness 忽略 stopped/stale 行；prune 清理租约/预留/circuit outcomes，但历史 worker 心跳行未自动删除（按 worker_id 每次启动会新增行）。建议后续在保留策略中补充（业务决策）。
7. **ingest 健康门禁范围**：worker 模式下按 worker 心跳/reaper 健康拒绝 ingest；queue lag 阈值仍由 readiness 503 暴露给 scheduler drain 门禁，ingest 本身不因单纯 backlog 超阈值而拒绝（避免 worker 健康但暂时积压时误拒）。若要求 backlog 也拒绝入站，可再加严格模式配置（未默认开启）。
8. **旧库只读部署**：新增表/列/索引需要一次可写 init_db 迁移；只读部署若 schema 落后会在启动时明确失败，需先可写启动迁移；这是既有 `_missing_schema` 策略，已在报告中记录。
9. **未做**：真实 provider 400 原因审计、真实账单对账、生产恢复/resume 操作、生产 DB 迁移执行、E:\news 侧任何修改。

## 是否触碰生产

**否。** 本任务仅在 E:\news-insight 工作区修改/新增代码与测试，并写本报告；未修改 E:\news；未改生产 .env/compose/镜像/容器/数据库；未 commit/push/reset/clean；未向生产发送请求；未启用 STAGE_QUEUE_MODE=worker 或任何硬预算。

---

# WP3 审查修复追加说明（独立审查 FAIL 后修复）

- 审查依据：E:\news\docs\implementation-reports\wp3-review.md（3 Must + 8 Should）
- 修复日期：2026-12-31（第二轮）
- 修改范围：E:\news-insight 与报告/测试；未 commit/push/reset/clean；未触碰生产 .env/compose/容器/DB/服务；未打印敏感信息。
- 追加/修改文件：
  - 修改：app/telemetry.py、app/llm.py、app/settings.py、app/db.py、app/jobs.py、app/stage_queue.py、app/readiness.py、app/stage_worker.py、app/concurrency.py、app/prune.py、app/main.py
  - 新增：tests/test_wp3_review_fixes.py（6 个回归测试）

## Must 修复

### M1 持久熔断 single-probe / probe 泄漏（已修复）
- telemetry._breaker_cfg 新增 probe_ttl_seconds：默认取 max(cooldown, llm_timeout*2+30, LLM_CIRCUIT_PROBE_TTL_SECONDS)（默认 LLM_TIMEOUT=60 → ≥150s），不再被 cooldown=30 或旧 120s 上限截断；新增可配置键 LLM_CIRCUIT_PROBE_TTL_SECONDS（默认 0=自动）。
- llm.LLMClient.chat_json 调整顺序：先 shared 并发槽 + 预算预留，再 final circuit_allow；预算拒绝/并发等待超时发生在 final allow 之前，不占用/泄漏 probe。
- 增加 telemetry.circuit_probe_release(settings, now=)：仅按当前线程的 probe token 匹配清除 probe_owner/probe_until（不误清他人 probe）；LLMClient 在 finally 中若已获得 half-open probe 但未调用 circuit_record（异常/提前退出）则释放。
- 内存逻辑时钟路径 probe 增加 probe_until 过期判断，release 同步清理。
- 回归（tests/test_wp3_review_fixes.py）：
  - test_m1_probe_lease_covers_timeout_and_second_probe_rejected：open 后 +11s 授权 probe，+42s 第二次仍被拒绝（旧实现会放行），probe TTL 到期后释放，显式 release 后可重新单 probe，success 关闭。
  - test_m1_early_exit_releases_probe_and_waits_before_final_allow：probe 授权后 HTTP 客户端意外异常 → finally 释放 probe；预算硬拒绝/并发槽等待超时发生在 final allow 之前，不持有 probe；随后可重新授权 half-open。

### M2 fresh heartbeat + reaper_at=NULL 被判 healthy/ready（已修复）
- stage_worker._heartbeat_register 启动注册即写入初始 reaper_at=now（不再是 NULL）；后续 _reap_once 成功/失败均保留初始时间戳并按周期刷新。
- readiness._worker_health_rows：fresh 心跳且 mode='worker' 的 NULL reaper 行增加 started_at 宽限窗口；若 started_at 缺失或年龄超过 STAGE_WORKER_REAPER_STALE_SECONDS（默认 120）则 reaper_null_stale=True → worker_reaper_stale、reaper_ok=False、healthy=False、readiness 503、worker 模式 ingest 503。旧 WP2 手工心跳行 started_at 新鲜仍在宽限窗口内保持兼容。
- 回归：test_m2_null_reaper_stale_after_grace_and_ingest_rejected 覆盖 fresh+NULL+新 started_at 兼容就绪、started_at 过旧→503/ingest 503 且不落事件、真实 worker run_once 注册非空 reaper_at。

### M3 category-only paused 作业契约不一致（已修复）
- db.py 新增共享判定：is_paused_job(status, error, error_category)（error 前缀 LLMCircuitOpen/LLMBudgetExceeded/LLMKillSwitch 或 error_category in circuit_open/budget/kill_switch）、is_auto_recoverable_paused_job（kill_switch 仅人工恢复，不自动）、pause_error_prefix。
- 统一使用：db._enrich_jobs（projection）、jobs.job_recovery_view（paused/resume_available/reason_code；kill_switch → llm_kill_switch 且 auto_resume=False）、JobManager.resume（category-only paused 可恢复，不再 409）、db.mark_stale_jobs_failed（category-only paused 不再被误标 failed）。
- stage_queue._sync_linked_job：run 处于 queued 且暂停类别时同步写入 error='LLMCircuitOpen/LLMBudgetExceeded/LLMKillSwitch: …' 前缀；claim_stages claim 到阶段时清除 run/job 的暂停 error/error_category/retry_after_at 并将 job 置 running。
- 回归：test_m3_category_only_paused_resume_stale_and_projection 覆盖 category-only circuit/budget/kill 的 projection/recovery 视图、stale 清理跳过、自动恢复候选只含 circuit/budget、API resume 返回 202 而非 409、_sync_linked_job 写 error 前缀、claim 清理暂停字段。

## Should 修复/处理

- S1：projection 改为 durable stage 事实优先：running > (pending 且 paused 才 paused，否则 queued) > failed(partial/failed) > degraded > succeeded；阶段已 running/succeeded 时不再显示 paused；claim 同步清除暂停字段。测试在 M3 回归中覆盖。
- S2：concurrency.fallback_stats() 记录 fallback_count/release_failures/last_reason/last_at/degraded，回退时 rate-limited WARNING（60s）；通过 readiness.operational_summary()['shared_concurrency'] 与 /health.stage_runtime.shared_concurrency 暴露；reset() 同步清零。测试 test_s2_s3_s4_* 覆盖 DB 缺失回退、warning、可观测字段。生产可写 DB 仍使用共享租约；回退语义与限制写入报告。
- S3：_reservation_ttl = max(配置 TTL, llm_timeout*2+30, 10)；测试设置 llm_timeout=500/TTL=10 验证 expires_at-wall ≥1030；默认安全值不变。
- S4：llm_attempts additive 增加 reservation_id 列（+ partial index idx_llm_attempts_reservation）；record_attempt 写 reservation_id；budget_usage/_usage_on_conn 在汇总 llm_attempts 之外，对 status='settled' 且无对应 llm_attempts 行的 reservation 计入 spent cost、unpriced 次数、attempt 次数和币种（有对应 attempt 行时不重复计数）。测试模拟 _insert_row 写 llm_attempts 失败后 settle，仍触发 hard budget 阻止下一请求；成功写入时不双计；settled 未匹配也计入 attempts。
- S5：GET /v1/jobs/{job_id}/stages 在无关联 run 提前返回前校验 status，非法返回 422；测试 test_s5_s8_* 覆盖。
- S6：新增 tests/test_wp3_review_fixes.py 6 项覆盖长 probe/二探针拒绝、提前退出清理、NULL reaper 宽限/过期、category-only paused 恢复/stale/S1、S2/S3/S4、S5/S8。
- S7：保持当前设计：worker 模式 ingest 仅按 worker 心跳/reaper 门禁；queue lag/消费停滞由 /v1/ingest/readiness 503 暴露给 scheduler drain 门禁（与 WP2 分工一致）。是否要求 ingest 因 backlog 拒绝入站待负责人确认（不阻塞本轮）。
- S8：新增设置 STAGE_WORKER_HEARTBEAT_RETENTION_DAYS（默认 7，1..3650）；prune 按 COALESCE(stopped_at, heartbeat_at) < cutoff 删除历史心跳行，返回 worker_heartbeats_pruned 计数；测试覆盖旧 stopped/旧 heartbeat 被删、fresh active 保留。

## 修复后门禁结果（实际命令，Python 进程内清大小写代理变量）

- pytest -q tests/test_wp3_review_fixes.py tests/test_wp3_resilience.py → 17 passed in 12.00s
- 兼容套件（test_wp2_telemetry/test_wp2_readiness/test_wp4_stage_queue/test_wp3_migration/test_wp3_ingest/test_wp1_recovery_visibility/test_wp10_security/test_wp3_resilience/test_wp3_review_fixes）→ 175 passed in 80.46s
- 全量 pytest -q → 992 passed in 279.35s (0:04:39)（新增 6 项回归 + 既有全部通过）
- ruff check app tests tools → All checks passed!（exit 0）
- mypy app tools → Success: no issues found in 78 source files（exit 0）
- python tools/yaml_lint.py → all 2 YAML files parsed（exit 0）

## 残余风险（更新）

- S7 待负责人确认是否让 worker 模式 ingest 同时拒绝 queue lag 超阈值请求；当前依赖 readiness 503 给 drain 门禁。
- kill_switch paused 作业支持 projection paused 与手动 resume，但不自动恢复（避免全局 kill switch 开启时 auto-resume 循环）。
- S4 的 settled reservation 计入在 reservation_id 关联存在时生效；直接手工改库/旧库无 reservation_id 行的历史数据仍按 llm_attempts 统计。
- 其余原残余项（未做真实多容器/真实 provider 长压测、probe TTL 需大于实际最长请求+重试等待、只读 DB 并发回退进程内等）保持；本次已用显式告警与指标暴露回退，并绑定默认 TTL 到 LLM_TIMEOUT。

## 是否触碰生产

**否。** 第二轮修复仍仅修改 E:\news-insight 与 E:\news\docs\implementation-reports 报告/测试工作区；未 commit/push/reset/clean，未触碰生产。
