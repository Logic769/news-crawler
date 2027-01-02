# WP3 独立只读审查报告（持久队列/心跳/并发/预算/熔断）

- 审查日期：2026-12-31
- 审查角色：WP3 独立审查子代理 reviewer-wp3（只读实现；只写本报告与 `E:\news\.local\wp3-review` 只读探针）
- 被审仓库：`E:\news-insight`（分支 `feat/semantic-search`，HEAD `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef`；工作区含此前 WP 的未提交变更）
- 参考文档（只读）：`E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP3、§1.2、§2、§4）、`wp3-implementation-report.md`、`wp2-insight-implementation-report.md`、`wp1-implementation-report.md`、`system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`
- 被审关键源码（亲自读取）：`app/concurrency.py`、`app/llm.py`、`app/telemetry.py`、`app/stage_queue.py`、`app/stage_worker.py`、`app/readiness.py`、`app/main.py`、`app/db.py`、`app/jobs.py`、`app/prune.py`、`app/settings.py`、`app/news_client.py`、`app/stage_executors.py`、`tests/test_wp3_resilience.py`（并抽查 `tests/test_wp4_stage_queue.py`）
- 生产安全：未改业务代码/测试/配置/生产，未 commit/push/reset/clean，未连接生产 DB/容器/服务；探针仅在 `E:\news\.local\wp3-review` 下创建临时 SQLite 与脚本。未输出密钥、正文、用户信息。

## 1. 审查方法与独立探针

1. 逐文件核对 WP3 新增/修改实现（stage state、job projection、worker 心跳/reaper/readiness/ingest 门禁、共享并发租约、预算预留/结算/释放、持久熔断、计量与 prune、迁移兼容、默认 flag）。
2. 除运行既有测试外，在 `E:\news\.local\wp3-review` 写只读探针（临时 DB，不改实现）：
   - `probe_wp3.py`：半开探针 TTL 过期后并发放行、fresh heartbeat + `reaper_at=NULL` 的健康判定、category-only paused 作业的 projection/resume 行为。
   - `probe_stale.py`：`mark_stale_jobs_failed` 对 category-only paused 作业的回收行为。
3. 全部命令在 `E:\news-insight` 使用 `E:\news-insight\.venv\Scripts\python.exe`，并按任务要求在 **Python 进程内**清除大小写 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 等代理变量。

## 2. 逐项验收表

| 验收项 | 结果 | 证据与说明 |
| --- | --- | --- |
| 可查询 stage state model：状态/lease owner+until+epoch/attempt/input hash+version/engine/error category/retry time/started+finished | 部分通过 | `stage_queue.load_stage_state`、`_stage_state_row`（stage_queue.py:1271-1361）字段齐全；`GET /v1/jobs/{job_id}/stages`（main.py:2365-2435）支持 status/stage/limit/offset、422/404、article_id 伪名化、error_summary 脱敏。缺口：job 无关联 run 时提前返回空结果，未校验非法 `status`（见 S5） |
| job projection 由 durable stage 表重建；partial/degraded/paused 语义正确；兼容旧 status | 部分通过（Must M3） | `db._enrich_jobs`（db.py:1681-1833）确实用 stage 行聚合 running/queued/failed/degraded，测试验证滞后 job 行（running）在阶段全成功时投影 succeeded。但 paused 判定与恢复/清理门槛不一致（M3），且 paused 先于 durable 阶段事实（S1） |
| worker startup/heartbeat/reaper/queue lag 暴露 health/readiness；worker 未健康时 ingest 503 fail-closed | 部分通过（Must M2） | `stage_worker.py` 启动/空闲/停止写心跳，reaper 记录写入 `reaper_at`；`/health.stage_runtime`、`/v1/ingest/readiness`、`POST /v1/ingest/articles` worker 模式门禁均接入。但 fresh heartbeat 且 `reaper_at=NULL` 被判 healthy/ready（M2 探针复现）；queue lag 只在 readiness 503，不在 ingest 门禁（报告 §未验证 7 已声明为有意取舍，见 S7） |
| provider/model/source 并发限制跨 worker/跨进程共享上限 | 通过（有残余风险 S2） | `db.concurrency_leases` + `concurrency.acquire` BEGIN IMMEDIATE 原子清理过期/选空闲 slot/插入；等待不持事务；释放按 owner+slot+key 幂等；崩溃靠 TTL 回收；LLM/news_client finally 释放；DB 缺表/只读/异常回退进程内 semaphore（S2 残余风险） |
| LLM budget 原子预留/结算/释放；硬预算竞态；缺价格/币种/估算标记；默认关闭 | 通过（有残余风险 S3/S4） | `telemetry.reserve_budget` BEGIN IMMEDIATE 内读取 usage+active reservations 并插入，按 hard 剩余额度全额预留 + attempt 预占 1；`settle_budget`/`release_budget` 事务更新；默认所有 hard/attempt 上限为 0 走 fast-path 不写库；缺价格/币种/未计价 attempt 显式拒绝原因；8 线程竞态仅 1 个成功（测试复现）。残余：TTL 未绑定 LLM_TIMEOUT（S3）、依赖 fail-open llm_attempts 入账（S4） |
| 持久/共享 circuit breaker；冷却后 single probe；400 不重试不计失败；429 Retry-After+有限次数+jitter | 不通过（Must M1） | DB 持久化 + BEGIN IMMEDIATE 授予 probe_owner 已实现，跨进程 open/half-open/close 与 400/429 测试通过。但 `probe_until` 默认/配置可能短于请求与等待时长，过期后同进程/跨进程会再授予第二个 probe（探针复现两次 allow=True/half_open）；且 circuit_allow 早于并发/预算检查，提前退出会泄漏半开 probe_owner（M1） |
| llm_attempts 每物理 attempt、llm_stage_events 每逻辑 stage；报表区分 usage/估算/失败/缓存命中/币种/价格版本 | 通过 | llm.py 每次 HTTP 尝试调用 `record_attempt`（含 400/429/5xx/超时/解析失败），stage_scope 每逻辑阶段写 `llm_stage_events`；`collect_llm_stats`/`build_cost_report` additive 字段齐全且不含 job_id/article_ref/trace_id/article_id（测试断言） |
| 迁移 additive 与旧库/只读兼容；保留期清理 | 通过 | 新表/新列/索引进入 SCHEMA_SQL、`_TABLE_ADDED_COLUMNS`、`_POST_MIGRATION_SQL`；`_missing_schema` 自动校验；`test_wp3_migration.py` 与 `test_wp4_stage_queue.py` 迁移用例通过；`prune.py` 清理过期 lease/reservation/circuit outcomes，dry_run 提前返回不写库 |
| 默认 flag 安全、不改生产默认 | 通过 | `STAGE_QUEUE_MODE` 默认 off；全部 `LLM_BUDGET_*_(SOFT|HARD|MAX_ATTEMPTS)` 默认 0；`LLM_CIRCUIT_BREAKER_ENABLED` 保持既有默认 true；新增 TTL/阈值有默认值；未发现 .env/compose/生产配置改动 |
| 测试覆盖 kill/重启/lease/双 claim/超时/429/400/5xx/DB busy/预算竞态/breaker；未弱化既有断言 | 部分通过 | WP3 新测试 11 项覆盖 stage state/投影、worker 心跳/reaper/queue lag/ingest 门禁、共享租约崩溃 TTL 回收、跨实例 LLM 限流、OS kill 重启只跑未完成、失败阶段重跑不重复计费、预算竞态、400/429/half-open/跨进程 breaker、计量、worker status；WP4 测试覆盖双 worker claim/lease fencing/429 backoff/DB busy。缺口见 S6；未发现 WP3 弱化既有断言（新增独立测试文件，工作区既有 dirty 无法按 WP 归属逐行 diff） |

## 3. Must（需修复后复审）

### M1（高）持久熔断“single probe”在慢请求/并发等待下失效，且提前退出会泄漏半开 probe

- 位置：`app/telemetry.py:1476-1522`（`_db_allow` 授予 probe）、`1531-1579`（`_db_record` 按线程本地 token 消费 probe）、`app/llm.py:259-264`（`circuit_allow` 在获取并发槽/预算预留之前）、`283-292`（并发等待超时 `continue` 未调用 `circuit_record`）、`293-306`（预算拒绝直接 raise，未清理 probe）、`app/settings.py:247,278`（默认 `LLM_TIMEOUT=60`、`LLM_CIRCUIT_COOLDOWN_SECONDS=30`）。
- 证据：
  - `telemetry.py:1514-1519` 设置 `probe_seconds = max(5.0, min(cooldown_seconds, 120.0))`，默认只有 30s，而一次 LLM 请求超时为 60s，且 `circuit_allow` 之后还要等待共享并发槽（最长 60s）和预算预留；`probe_until` 到期后第 1509 行条件不再成立，会授予新的 `probe_owner`。
  - 独立探针（cooldown=10，wall=1800000000）：open 状态下首次 `circuit_allow(wall+11)` 返回 `allowed=True, state=half_open`；在首个 probe 未记录结果时，`circuit_allow(wall+42)` **再次返回 `allowed=True, state=half_open`**（即两个并发 probe）。
  - 提前退出路径：`_acquire_slots` 返回 None 后 `continue`，或 `reserve_budget` 抛 `LLMBudgetExceeded`，均不会调用 `circuit_record` 清除 `probe_owner/probe_until`，该 breaker 会在 `probe_until` 内持续返回 half_open 拒绝（或允许第二个 probe）。
- 建议：把 single-probe 语义做成真正的租约：`probe_until` 由请求超时/等待预算计算（≥ `llm_timeout` + 余量）；优先在拿到并发槽并完成预算预留后再 `circuit_allow`（或在所有提前退出/异常路径显式释放 probe，例如引入 `circuit_probe_release(settings, token)` 并在 finally 中调用）；`circuit_record` 仅在 token 匹配时消费，未匹配不误清。补充“probe 执行时间超过 probe_until”和“并发等待超时/预算拒绝后 probe 释放”的回归测试。

### M2（高）worker 心跳 fresh 但 `reaper_at=NULL` 被判 healthy/ready，reaper 从未成功也会通过 ingest 门禁

- 位置：`app/readiness.py:356-363`（`reaper_ok` 仅在 `reaper_invalid` 或 `reaper_age is not None and reaper_age > threshold` 时为 False）、`435-437`/`582`（`healthy`/`worker_ok` 直接采用 `reaper_ok`）、`app/stage_worker.py:158-182`（注册时 `reaper_at=NULL`）、`263-282`（仅 `_reap_once` 成功调用 `_heartbeat_reaper`）、`328-345`（`reap_expired` 的异常被吞掉/仅日志）。
- 证据：独立探针插入 fresh heartbeat（`stopped_at=NULL, reaper_at=NULL`），`readiness.operational_summary` 返回 `healthy=True, worker_reasons=[], reaper_age_seconds=None`，`collect_readiness` 返回 HTTP 200 `ready=True, reasons=[]`。因此 worker 启动后 `_reap_once` 持续失败（DB busy/异常/表问题）时，`reaper_at` 永远为 NULL，`worker_reaper_stale` 永远不会触发，ingest worker 门禁也放行。
- 建议：区分“旧手工心跳兼容行”与“worker 模式应有 reaper 的运行实例”：对 `mode='worker'` 且 heartbeat fresh 的行，若 `reaper_at IS NULL` 且 `now - started_at > reaper_stale_after_seconds`（或 worker 注册时即写入初始 `reaper_at`）则报 `worker_reaper_stale` 并使 `reaper_ok=False`/`healthy=False`/`ready=503`。补充 fresh heartbeat + NULL reaper 的 readiness/ingest 503 回归测试（注意旧 WP2 手工心跳测试需显式给 `reaper_at` 或保持兼容窗口）。

### M3（中高）category-only paused 作业：projection 显示 paused/resume_available，但 resume 返回 409，且 API 重启 stale 清理会把它标 failed

- 位置：`app/db.py:1777-1783`（projection paused 判定 = `status=queued` 且 `error_category in (circuit_open,budget)` **或** error 前缀）、`app/jobs.py:661-664`（`job_recovery_view` 同样按 category 判定 paused，`resume_available=True`）、`app/jobs.py:416-421`（`resume()` 只接受 error 前缀 `LLMBudgetExceeded/LLMCircuitOpen`）、`app/db.py:1907-1912`（`mark_stale_jobs_failed` 只跳过 error 前缀的 paused 作业）、`app/stage_queue.py:432-445`（`_sync_linked_job` 对 queued paused 状态写入 `error_category`，但 `error` 保持原值/空串）。
- 证据：
  - worker/stage 路径通过 `_classify_unexpected` 把 `LLMCircuitOpen/LLMBudgetExceeded` 归为 `StageExecutionError("circuit_open"/"budget")`；`_apply_failure` 使阶段 retryable，`_refresh_run_status`/`_sync_linked_job` 把关联 job 写为 `queued, error_category=circuit_open`，但 `error` 不写前缀。此前 WP1 测试/生产中的 paused 作业来自 legacy `_pause_for_llm`（error 带前缀），因此该分支未覆盖。
  - 独立探针：插入 `status='queued', error='', error_category='circuit_open'` 的 job，`db.get_analysis_job` 返回 `projection.state=paused, paused=True`，`job_recovery_view` 返回 `paused=True, resume_available=True`，但 `JobManager.resume(job_id)` 抛 `ValueError: 作业不是可恢复的预算/熔断暂停状态`（API 映射 409）。
  - 独立探针：对同样 `error='', error_category='circuit_open'` 的 queued job 调用 `db.mark_stale_jobs_failed(conn, data_dir=...)`，`marked=1`，该 job 变为 `failed`；对照带 `error='LLMCircuitOpen: paused'` 的作业保持 `queued` 未被回收。API 进程重启（`JobManager.start`/CLI）会触发该清理，与“暂停作业保留可恢复 queued”契约冲突。
- 建议：统一 paused 判定为一个共享 helper（`status='queued' and (error_category in ('circuit_open','budget') or error.startswith(...))`），让 `db._enrich_jobs`、`jobs.job_recovery_view`、`JobManager.resume`、`db.mark_stale_jobs_failed`、`db.list_paused_recovery_candidates/claim_paused_job_recovery` 共用；或在 `_sync_linked_job` 写 category 时同步写入该前缀/可恢复标记。补充 category-only paused 的 resume 成功、stale 清理不误杀回归测试。

## 4. Should（建议修复/记录风险）

### S1（中）projection 的 paused 优先于 durable stage 事实，阶段已运行/已成功时仍可能显示 paused

- 位置：`app/db.py:1777-1784`（先 `if paused`，之后才看 `info` 的 stage 聚合）；`app/stage_queue.py:639-644`（claim 时只更新 `analysis_runs.status='running'`，不更新 `analysis_jobs`；job 行要等阶段完成/失败经 `_refresh_run_status`/`_sync_linked_job` 才更新）。
- 说明：关联 stage 的 job 一旦处于 `queued + error_category=circuit_open`，worker 冷却后重新 claim 到 running 的整段时间，job 行仍是 queued/circuit_open，projection 仍显示 paused，且 `stage_counts` 中已有 running；若阶段全部成功但 job 行短暂滞后，也会显示 paused 而非 succeeded，与“durable stage 优先于滞后 job 行”的声明不一致（现有单测只验证了 job 行 running 时阶段全成功→succeeded，未覆盖 job 行 paused 的情形）。
- 建议：在 stage info 存在时先按 running/pending/failed/degraded/succeeded 重建；仅当 `pending>0 且无 running` 且暂停类别命中（或 run 状态为 queued 且阶段均为 retryable 暂停类别）时输出 paused；或者在 claim 阶段同步清除 job 的暂停 error_category/retry_after_at。

### S2（中）并发租约 DB 异常/繁忙时回退进程内 semaphore，跨进程上限可能失效且不可观测

- 位置：`app/concurrency.py:182-231`（`no such table`/只读/非 busy 错误/其他 sqlite.Error 直接 `_acquire_local`；busy 超过 deadline 返回 None）、`SlotHandle.release` 失败仅 debug 日志（concurrency.py:87-100）、`app/llm.py:158-161`/`app/news_client.py:327-330`（lease TTL 按请求超时计算，不续租）。
- 说明：符合报告 §未验证 3 的声明（缺表/只读回退），但 transient `database is locked` 在 `BEGIN IMMEDIATE` 1s 超时后若 deadline 未到会重试；若达到其他 sqlite 错误或只读/缺表，会在多进程下每个进程各自允许 `limit`，绕过全局上限。缺少日志/指标/health 提示。
- 建议：至少对回退加一次性 warning/计数器并暴露到 `/health.stage_runtime` 或 readiness；对生产可写库缺表/权限错误考虑 fail-closed 或显式降级状态；文档明确 TTL 与请求超时关系（LLM/news 已按 ≥2×timeout+30 设置，但外部自定义长请求仍需知悉）。

### S3（中低）预算预留 TTL 未与 LLM 请求超时绑定

- 位置：`app/telemetry.py:984-989`（`_reservation_ttl` 默认/配置 10..7200）、`1090,1218`（`expires_at=wall+ttl`）、`app/settings.py:247`（`LLM_TIMEOUT` 默认 60，可配置更大）；对照 `app/llm.py:158-161` 并发租约显式取 `max(concurrency_lease_seconds, llm_timeout*2+30)`。
- 说明：默认 300s > 60s 安全；若运维把 `LLM_TIMEOUT` 调到大于 `LLM_BUDGET_RESERVATION_TTL_SECONDS`（或 TTL 调小），在途请求的预留会提前过期，另一请求可再次预留剩余额度，硬预算可能并发超支。
- 建议：在 `llm.py` 调用 `reserve_budget` 时传入至少 `llm_timeout*2+30` 的 TTL（或 `_reservation_ttl` 取 settings 与 llm_timeout 的较大值），并加配置校验/测试。

### S4（中低）硬预算已花费依赖 fail-open 的 `llm_attempts` 写入；`settled_cost` 不参与用量统计

- 位置：`app/telemetry.py:473-478`（`_safe_insert` 吞掉写入异常只计 `write_failures`）、`671`（record_attempt 写 llm_attempts）、`1012-1056`（`_usage_on_conn` 只汇总 llm_attempts）、`1249-1270`（settle 只更新 reservations 表，未被预算读取）。
- 说明：如果某次物理尝试因 DB busy 导致 `llm_attempts` 插入失败，`record_attempt` 仍返回 cost 并 settle 预留；后续 `reserve_budget`/`evaluate_budget` 只从 llm_attempts 统计 spent，会丢失该次花费，硬预算可被逐步绕过。默认未启用硬预算不受影响。
- 建议：硬预算模式下 `settle_budget` 写失败或 `llm_attempts` 写入失败应使该 reservation 保持占用（或把 settled_cost 纳入 usage 汇总：`SUM(llm_attempts.cost)+SUM(settled reservations)`），并增加 DB 写失败下预算不放水的测试/指标。

### S5（低）`GET /v1/jobs/{job_id}/stages` 在 job 无关联 run 时不校验非法 `status`

- 位置：`app/main.py:2385-2397` 提前返回空列表并回显 `status`，只有 `run_id is not None` 才进入 `stage_queue.load_stage_state`（2400-2410，内部对非法 status 抛 ValueError→422，stage_queue.py:1342-1345）。
- 说明：对无 `analysis_run_id` 的旧 job，`?status=bogus` 返回 200 空数据而非 422，与有 run 的 job 不一致。
- 建议：在提前返回前校验 `status in STAGE_STATES`，非法直接 422。

### S6（低）测试覆盖缺口

- 位置：`tests/test_wp3_resilience.py`（全部 11 项）。
- 缺口：未覆盖长请求/并发等待超过 `probe_until` 时的 half-open 单探针（M1）、circuit_allow 后 lazy 退出（并发超时/预算拒绝）的 probe 释放（M1）、fresh heartbeat + `reaper_at=NULL` 的 readiness/ingest 门禁（M2）、category-only paused 作业的 resume/stale 清理（M3）、`analysis_run_id=NULL` 的 stages 非法 status（S5）、预算 TTL 小于 LLM 超时（S3）、遥测写入失败下硬预算结算（S4）。现有测试的 kill/重启/租约/双 claim（WP4）/超时/429/400/5xx 映射/DB busy/预算竞态/breaker 均有效，未发现空壳断言。

### S7（观察/决策项）worker 模式 ingest 门禁与 readiness 的队列积压口径不同

- 位置：`app/main.py:1595-1602` 只检查 `operational_summary.healthy`（= mode=worker + worker_ok + reaper_ok，不含 queue ok）；`app/readiness.py:478-483,631-638` 的 `collect_readiness` 把 `queue_oldest_too_old/queue_no_consumption` 纳入 503。
- 说明：实施报告 §未验证 7 明确选择“worker 健康但单纯 backlog 时不拒绝 ingest”，与 WP2 “scheduler drain 需 readiness（含队列有消费）”分工一致；但若要求 ingest 端与 `/v1/ingest/readiness` 完全一致需负责人确认。另每次 ingest 请求都会只读打开 DB 计算 operational_summary，存在热路径开销，可按需缓存/降频。

### S8（低）worker 心跳历史行未清理

- 位置：`app/stage_worker.py:158-182`（worker_id 含 uuid/pid，每次启动新增或按 worker_id upsert；不同进程重启会产生新行）、`app/prune.py:68-83` 未清理 `stage_worker_heartbeats`。报告 §未验证 6 已承认，属保留策略待决策项。

## 5. 实际命令结果

均在 `E:\news-insight`，使用 `.venv\Scripts\python.exe`，Python 进程内清除代理变量（大小写 HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY/FTP_PROXY）；`PYTHONUTF8=1`。

| 命令 | 实际结果 |
| --- | --- |
| `pytest -q tests/test_wp3_resilience.py` | **11 passed in 12.38s**，exit 0 |
| `pytest -q`（全量，后台 job `pwsh-b6237e1cc57e418c`） | **986 passed in 279.95s (0:04:39)**，exit 0 |
| `pytest -q tests/test_wp2_telemetry.py tests/test_wp2_readiness.py tests/test_wp4_stage_queue.py tests/test_wp3_migration.py tests/test_wp3_ingest.py tests/test_wp1_recovery_visibility.py`（进程内清代理） | **135 passed in 68.11s**，exit 0 |
| `python -m ruff check app tests tools` | **All checks passed!**，exit 0 |
| `python -m mypy app tools` | **Success: no issues found in 78 source files**，exit 0 |
| `python tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |

说明：兼容测试首次仅用 PowerShell 置空环境变量、未在 Python 进程内删除代理键时，4 个 WP4 测试因 httpx 读取到环境代理报 `httpx.InvalidURL: Invalid port: ':1]'`；按任务要求用 Python 进程内清除全部大小写代理键后同一命令 **135 passed**，确认是审查环境代理 artifact，不是代码失败。全量 pytest 同样使用进程内清代理版本。

## 6. 未验证项

1. 未在生产/多容器/真实 SQLite 多进程并发负载下验证（本轮仅临时 DB + 线程/子进程/TestClient；未启动生产 worker/服务，未访问生产 DB）。
2. 未做真实 LLM provider 的 400/429/5xx/超时/长响应（>probe_until）网络验证；M1/M2/M3 由代码审计 + 只读探针复现，未做真实网络压测。
3. 未验证 Docker compose 环境变量注入、容器重启策略、只读挂载库的实际迁移演练（仅用临时库测试迁移/additive schema）。
4. 未验证生产 219 pending outbox / queued circuit_open job 的恢复或自动 resume；WP3 默认 `STAGE_QUEUE_MODE=off`、硬预算全 0，本轮未改生产配置。
5. 未进行真实账单对账、真实 token usage 与估算比例统计（仅单测数据验证报表口径）。
6. 未对工作区既有未提交变更做逐行 git 归属核对（无法区分 WP1–WP10 与本轮 WP3 的既有 dirty 改动），因此“未弱化既有断言”基于 WP3 新增独立测试文件与全量回归通过。

## 7. 最终结论

**FAIL / CHANGES REQUIRED**。

WP3 主体实现质量较高：stage state model 与查询接口、job 投影的 partial/degraded/旧字段兼容、worker 心跳写入与 stop/stale/queue lag readiness、ingest worker 门禁、共享并发租约的事务原子性/TTL/崩溃回收、预算原子预留/结算/释放与并发竞态、持久熔断跨进程状态、400/429/5xx/超时分类与计量报表、additive 迁移、全量 986 项测试与 ruff/mypy/yaml 门禁均通过。

但存在 3 个需修复的 Must 问题，影响 WP3 的核心验收语义：
1. **M1** half-open 的 single-probe 在 probe_until 过期或 circuit_allow 后提前退出时失效/泄漏（探针复现第二次 half-open 放行）。
2. **M2** fresh heartbeat 且 `reaper_at=NULL` 时 worker 被判 healthy/ready，reaper 从未成功部署会 fail-open 通过 ingest 门禁（探针复现 ready=200）。
3. **M3** category-only paused 作业 projection/resume_available 声称可恢复，但 `JobManager.resume` 返回 409，且 `mark_stale_jobs_failed` 会把 queued/circuit_open 作业错误标 failed（探针复现）。

修复 M1–M3 并补充对应回归测试后，可复审转为 PASS；S1–S8 建议同批或后续处理。

---

## 8. 第二轮复审（修复验证，2026-12-31）

- 复审范围：`wp3-implementation-report.md` 追加说明（L168-L229）、新增 `tests/test_wp3_review_fixes.py`（6 项）、修改后的 `telemetry.py/llm.py/settings.py/db.py/jobs.py/stage_queue.py/readiness.py/stage_worker.py/concurrency.py/prune.py/main.py`。
- 复审方法：逐项读修复实现；Python 进程内清代理独立运行定向/兼容/全量测试与 ruff/mypy/yaml；新增独立只读探针 `E:\news\.local\wp3-review\probe_recheck.py`、`probe_legacy_settled.py` 复现原 Must 场景及迁移边界。未改代码/测试/生产，未 commit/push。

### 8.1 逐项复核表

| 项目 | 结果 | 独立证据 |
| --- | --- | --- |
| M1 probe TTL/单探针/probe 释放 | 通过 | `telemetry.py:1307-1346` probe_ttl=max(cooldown, llm_timeout*2+30, conf)，默认 60s 超时→150s；`llm.py:279-318,473-485` 先并发槽+预算预留再 final circuit_allow，finally 释放未消费 probe；`telemetry.py:1763-1800` circuit_probe_release 按线程 token+probe_owner 匹配清除。独立探针：open 后 allow1=True/half_open，DB probe_until-probe 时间=150.0s；+31s 第二次 allow=False/half_open 且 half_open_probe=True；release=True 后再次 allow=True 并 success 关闭，final_state=closed。回归测试覆盖异常 early exit、预算拒绝、并发等待超时三种无残留路径 |
| M2 fresh heartbeat + NULL reaper | 通过 | `stage_worker.py:158-183` 注册写入 reaper_at=now；`readiness.py:335-375` fresh+mode=worker 且 reaper_at NULL 时按 started_at 宽限，缺失或超 reaper_stale_after_seconds → reaper_null_stale → worker_reaper_stale。独立探针：started_at 新鲜时 healthy=True、readiness 200；started_at 改为 300s 前时 healthy=False、worker_reasons=['worker_reaper_stale']、readiness 503 且 reasons 含 worker_reaper_stale；真实 `StageWorkerPool.run_once` 注册行 reaper_at 非空 |
| M3 paused 契约统一 | 通过 | `db.py:956-990` 统一 is_paused_job/is_auto_recoverable_paused_job/pause_error_prefix（含 kill_switch 仅人工恢复）；`db.py:1821/1957/4469-4523`、`jobs.py:419/660-708` 共用；`stage_queue.py:432-458` 暂停写 error 前缀、`660-667` claim 清暂停字段置 running。独立探针：cat-circuit/cat-budget/cat-kill 的 projection=paused、resume_available=True、reason_code 分别正确；stale_marked=0、三作业保持 queued；自动恢复候选仅 {cat-budget,cat-circuit}（不含 kill）。测试覆盖 API resume 202（monkeypatch analyze_batch）与 _sync_linked_job/claim |
| S1 durable stage 优先 + claim 清暂停 | 通过 | `db.py:1824-1867` stage info 存在时 running > pending(paused 才 paused) > failed > degraded > succeeded；`stage_queue.py:653-667` claim 同步清 run/job 暂停字段。测试 `test_wp3_review_fixes.py:443-485` 覆盖 running/succeeded/claim；全量通过 |
| S2 concurrency fallback 可观测 | 通过 | `concurrency.py:23-92,242-278` fallback_count/release_failures/last_reason/last_at/degraded + 60s 限频 WARNING；`readiness.py:398-413` operational_summary['shared_concurrency']，/health stage_runtime 透出。测试覆盖 db_missing 回退/告警/字段 |
| S3 reservation TTL 绑定 timeout | 通过 | `telemetry.py:934-945` max(配置 TTL, llm_timeout*2+30, 10)；测试 timeout=500/TTL=10 断言 expires_at-wall≥1030 |
| S4 settled 无 attempt 计入 spent | 通过（新装入；见 R1 迁移边界） | `db.py:387,831-832,928` llm_attempts.reservation_id + 部分索引；`telemetry.py:623/659` 写入；`telemetry.py:999-1050` _settled_extra 仅在无同 reservation_id attempt 行时补计 cost/unpriced/attempts/currency，budget_usage/evaluate_budget 均走 _usage_on_conn。测试证明 _insert_row 失败+settle 后下一请求 hard 阻止、成功写入不双计 |
| S5 stages 无 run 非法 status | 通过 | `main.py:2386-2387` 提前校验，非法 422；测试断言 422/200 |
| S6 新增测试 | 通过 | `tests/test_wp3_review_fixes.py` 6 项，含 2 项 M1、1 项 M2、1 项 M3+S1、1 项 S2/S3/S4、1 项 S5/S8；定向 17 passed；未见空壳或弱化既有断言 |
| S7 ingest 与 readiness 队列口径 | 已记录，待负责人决策 | 保持 worker 模式 ingest 只按 worker 心跳/reaper 门禁，queue lag 由 /v1/ingest/readiness 503 暴露给 drain 门禁（实现报告 L222）；非本轮阻塞项 |
| S8 心跳历史 prune | 通过 | `settings.py:534-537` STAGE_WORKER_HEARTBEAT_RETENTION_DAYS 默认 7；`prune.py:85-99` 按 COALESCE(stopped_at,heartbeat_at)<cutoff 删除并输出 worker_heartbeats_pruned；测试覆盖旧行删除/fresh active 保留。dry_run 仍在 prune.py:32-35 提前返回，不写库 |

### 8.2 独立命令结果（均在 E:\news-insight\.venv，Python 进程内清大小写代理）

| 命令 | 实际结果 |
| --- | --- |
| `pytest -q tests/test_wp3_review_fixes.py tests/test_wp3_resilience.py` | **17 passed in 15.31s**，exit 0 |
| `pytest -q`（全量，后台 job `pwsh-f32b00fc68764021`） | **992 passed in 212.36s (0:03:32)**，exit 0 |
| `pytest -q tests/test_wp2_telemetry.py tests/test_wp2_readiness.py tests/test_wp4_stage_queue.py tests/test_wp3_migration.py tests/test_wp3_ingest.py tests/test_wp1_recovery_visibility.py tests/test_wp10_security.py tests/test_wp3_resilience.py tests/test_wp3_review_fixes.py` | **175 passed in 66.72s**，exit 0 |
| `python -m ruff check app tests tools` | **All checks passed!**，exit 0 |
| `python -m mypy app tools` | **Success: no issues found in 78 source files**，exit 0 |
| `python tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |

独立探针输出摘要：
- M1：`allow1=true state=half_open ttl=150.0 allow2_at_+31s=false state2=half_open half_open_probe=true release=true allow3=true final_state=closed`。
- M2：`fresh_started_healthy=true fresh_started_ready=200 old_started_healthy=false old_started_worker_reasons=["worker_reaper_stale"] old_started_ready=503 registered_reaper_at=true`。
- M3：`projection={cat-circuit:paused,cat-budget:paused,cat-kill:paused} resume_available 全 true reason_code={llm_circuit_open,budget_limit,llm_kill_switch} stale_marked=0 states 全 queued auto_candidates=[cat-budget,cat-circuit]`。

### 8.3 剩余项 / 残余风险（不阻塞本轮 PASS）

1. **R1（迁移边界，建议后续修复）**：S4 的 `_settled_extra` 依赖 `llm_attempts.reservation_id` 关联去重。升级前已存在的 `status='settled'` 预留（旧代码写入的 attempt 行 reservation_id 为空串）在升级后会被当作“无匹配 attempt”再计一次。独立探针 `probe_legacy_settled.py`：attempt_cost=0.002 且存在同额旧 settled reservation（attempt.reservation_id=''）时 `budget_usage.global=0.004`（double_count=true）。生产默认硬预算全 0 且 WP0 基线未见历史 reservations，影响面仅限曾启用硬预算的旧库；建议增加一次迁移把升级前 settled 预留标记为 legacy 排除，或回填关联，并补迁移回归。
2. **R2（低）**：持久熔断 DB 异常时 `circuit_allow/circuit_record` 回退进程内状态属 fail-open（内存初始 closed，不会继承 DB 已 open 状态）；且 `circuit_probe_release(now=None)` 只释放 DB token，若 probe 是在 DB 异常回退的进程内半开路径获得，则 early exit 不会清理内存 probe（等 probe TTL）。可补 fallback 指标/释放内存 probe。
3. **R3（低）**：`stage_worker._heartbeat_register` 的 ON CONFLICT 分支未重置 `reaper_at`（也不清 last_reaped 计数），复用的 worker_id 在旧 reaper_at 超过阈值且首次 reaper 失败时会短暂报 stale；默认 `make_worker_id` 每次启动含 UUID，实际影响很小，建议 conflict 时更新 `reaper_at=excluded.reaper_at`。
4. **R4（低）**：新增可调设置键 `LLM_CIRCUIT_PROBE_TTL_SECONDS`、`STAGE_WORKER_HEARTBEAT_RETENTION_DAYS`、`STAGE_WORKER_REAPER_STALE_SECONDS` 未出现在 `.env.example/README/compose` 白名单；默认值可用，若要运维可调需补文档/透传。
5. **S7 待负责人确认**：worker 模式 ingest 是否也要因 queue lag 超阈值返回 503（当前依赖 `/v1/ingest/readiness` 503 给 scheduler drain 门禁）。
6. **未验证项保持**：真实生产/多容器多进程压测、真实 LLM 长响应/429/5xx/超时网络验证、生产 DB 迁移演练、生产 resume/outbox drain、账单对账；本轮未触碰生产与业务代码。

### 8.4 第二轮最终结论

**PASS**。

第一轮 3 个 Must（M1 单探针/半开泄漏、M2 NULL reaper fail-open、M3 category-only paused 契约不一致）均经代码核对、独立探针与回归测试确认修复；S1–S6、S8 已落实并有测试/实现证据，S7 已按设计记录待产品确认。全量 992 项、兼容 175 项、定向 17 项测试与 ruff/mypy/yaml 全部通过。剩余 R1–R4 为非阻塞的迁移/低概率边界与文档项，建议在启用硬预算或后续迭代中处理，不改变本轮 PASS 结论。

