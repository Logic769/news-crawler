# WP2 crawler 侧实施报告：outbox seq、真实字节分批/413 二分、dead/replay 与 readiness 门禁

- 日期：2026-12-31
- 范围：仅 `E:\news`（未修改 `E:\news-insight`；未触碰生产 DB/容器/配置；未启动 drain/worker；未 commit/push/reset/clean/stash）
- 依据：`docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（WP2/§1.2/§4）、`docs/implementation-reports/wp2-seq-413-contract.md`
- 状态：crawler 侧实现、回归与门禁完成；跨服务 E2E 与 insight 端契约（capabilities/readiness/seq 状态机/WP3 心跳）待另一子代理/负责人验收

## 1. 修改文件

| 文件 | 变更摘要 |
| --- | --- |
| `analysis_contract.py` | 新增事件 schema/版本常量（`EVENT_SCHEMA_VERSION=1`、`LEGACY_PAYLOAD_VERSION=1`、`ORDERED_PAYLOAD_VERSION=2`、默认 6 MiB 上限、能力/readiness 路径、接收端 8 MiB）；新增唯一编码函数 `encode_ingest_batch`（`ensure_ascii=False`、紧凑分隔符、UTF-8，含批量信封） |
| `outbox.py` | DrainConfig 新增 `max_batch_bytes`/`max_event_bytes`/`event_schema`/`capabilities_path`/`schema_negotiation_ttl` 与 env/校验；能力探测与缓存、强制 v2 fail-closed、auto 422 降级 v1 一次；v2 事件带 `outbox_seq`；同 seq 不可变（首次尝试原地刷新，已尝试过插入新 seq 并 supersede 旧行 `superseded_by_snapshot_change`）；真实 UTF-8 字节贪心分批；本地单事件 hard limit 直接 dead `event_too_large/permanent`；HTTP 413 对半二分（单条仍 413 才 dead）、每次子请求前续租、不重复递增 attempts；4xx fixable/permanent/retryable 全表分类与逐条 conflict/rejected 映射；dead 字段写入与 delivered 清理；summary 新字段；`list_dead_events`/`outbox_summary`/`plan_replay_dead`/`replay_dead_events`（CAS requeue、snapshot 校验） |
| `news_crawler.py` | `SCHEMA_VERSION=14`；`SCHEMA_SQL` 为 `article_outbox` 增 7 列、`scheduler_state` 增 3 列；`_PERFORMANCE_INDEX_SQL` 增 `idx_article_outbox_dead`；`_migrate_schema` additive ALTER、早退列检查、历史 dead 行 `dead_at` 回填；`drain-outbox` 增 `--max-batch-bytes/--max-event-bytes/--event-schema/--capabilities-path/--schema-negotiation-ttl/--list-dead/--replay-dead/--event-id/--all-dead/--requeue-only/--limit` 与只读/重放流程 |
| `scheduler.py` | readiness 门禁：`OUTBOX_DRAIN_READINESS_GATE` 等 8 个配置/env/parser/校验；`check_outbox_readiness`（insight GET + 本地 pending 计数/年龄/recent dead 阈值，fail-closed）；`_post_crawl_analysis_route` 路线状态机与 `scheduler_state.outbox_route_active` 锁存、`last_outbox_readiness_json`/`last_outbox_gate_at` 持久化；ready 时抑制 legacy 并记 `dual_trigger_blocked`；切换前失败保持旧触发路线；切换后失败不 drain 不回落旧路；`run_forever` 周期 drain 同门禁；`gate=0` 逃生口 |
| `news_api/settings.py` | 新增 `outbox_replay_api_enabled`（`NEWS_OUTBOX_REPLAY_API_ENABLED=0`） |
| `news_api/models.py` | 新增 `OutboxReplayRequest`（event_ids≤100、去重、dry_run 默认 true） |
| `news_api/app.py` | 新增 `GET /v1/outbox/summary`、`GET /v1/outbox/dead`、`POST /v1/outbox/replay`（复用鉴权；dry_run 始终可用；实际 requeue 受开关门控，仅 requeue 不直接 drain） |
| `docker-compose.yml` | scheduler 透传 13 个新 `OUTBOX_*` 配置；api 透传 `NEWS_OUTBOX_REPLAY_API_ENABLED` |
| `README.md` / `AGENTS.md` | 同步新契约、配置表、CLI、API、v14 迁移与回滚说明 |
| `regression/test_wp3_outbox.py` | 401 预期由 pending 改为 fixable dead `http_401`（按 WP2 契约）；其余断言保留 |
| `regression/test_wp3_migration.py` | `SCHEMA_VERSION` / `user_version` 预期 13→14 |
| `regression/test_wp8_query_performance.py` | 升级后 `user_version` 预期 13→14 |
| `regression/test_wp3_scheduler_ledger.py` | 旧的 drain hook 单测显式 `outbox_readiness_gate=False`（门禁默认改为开启；新增门禁测试覆盖 ready/fail-closed） |
| `regression/wp2_test_helpers.py` | 新：本地 mock insight（GET capabilities/readiness + POST 可编程响应）与 DB/配置辅助 |
| `regression/test_wp2_outbox_413.py` | 新：T-413-01..09、T-DEAD-10（协商/缓存/422 降级）与 v14 迁移（app 层 17 用例） |
| `regression/test_wp2_dead_replay.py` | 新：T-DEAD-01..09（dead 字段/观察、dry-run、定向 replay、幂等、snapshot 校验、conflict/too_large、并发 CAS、4xx 全表、同 seq 不可变） |
| `regression/test_wp2_api.py` | 新：T-DEAD-11（鉴权、summary/dead 字段与不泄露正文、dry_run/实际 replay 门控、幂等） |
| `regression/test_wp2_scheduler_gate.py` | 新：T-RDY-10..14（ready 切换/抑制双路、404/401/非法 JSON/超时/unreachable、route_active 切换后 fail-closed、逃生口、周期 drain、本地阈值、parser/env、compose 白名单） |

## 2. API / DB / 行为变化

### 2.1 DB v13→v14（additive，回滚安全）
- `article_outbox` 新增：`first_attempt_at`、`last_error_kind`、`last_http_status`、`payload_bytes`、`dead_at`、`replay_count INTEGER NOT NULL DEFAULT 0`、`last_replay_at`；索引 `idx_article_outbox_dead(status, dead_at, seq)`。
- `scheduler_state` 新增：`outbox_route_active INTEGER NOT NULL DEFAULT 0`、`last_outbox_readiness_json`、`last_outbox_gate_at`。
- 迁移在同一 `BEGIN IMMEDIATE` 内只做 ALTER/索引；早退条件校验两表新列；历史 `status='dead'` 行一次性回填 `dead_at=COALESCE(dead_at, updated_at)`；不改写 `article_outbox.payload_version` 旧值（发送时按协商结果在线决定 v1/v2）。旧二进制可忽略额外列/索引读取 v14 库。
- 未实现保留删除（仅设计提案 §7）；未添加任何自动清理/删除 helper，未触碰生产数据。

### 2.2 出站事件与协商
- 批量信封保持 `{"schema_version":1,"events":[...]}`；v2 事件 `payload_version=2` 且带 `outbox_seq=article_outbox.seq`；v1 事件 `payload_version=1` 不带 seq。
- `OUTBOX_EVENT_SCHEMA=auto`（默认）探测 `GET {INSIGHT_URL}{OUTBOX_CAPABILITIES_PATH}`：200 且 `ingest.payload_versions` 含 2 → v2；404/405 或 200 无 `ingest` 字段（未声明新协议）→ v1；`ingest` 已存在时 `payload_versions` 必须为非空 `list[int]`（bool 排除），合法列表不含 2（如 `[1]`）→ v1，而 `ingest={}`/非对象、`payload_versions` 缺失/空/类型错误、`data` 非对象、非 JSON → `capability_invalid_response`；401/403 → `capability_auth_failed`；其他任何状态（含 5xx/501）与网络/超时一律中止本轮：不 claim、不改行、不 dead、不消耗 attempts（errors 退出码 1）。强制 `v2` 不支持/不可达 → `receiver_supports_v1_only`/探测错误码，不 claim/dead。auto 下按 v2 收到 422 且逐条均为 `unsupported_payload_version` → 清缓存、本批降级 v1 重试一次（`event_schema_used=v1_fallback`）。缓存 TTL 默认 300s，进程内。
- 同 seq 内容不可变：首次未发送（claim 后 attempts==1 且 replay_count==0）快照变化可原地刷新同 seq 并轮换 event_id；已发送过（attempts>1 或 replay_count>0）必须 `superseded`（`superseded_by_snapshot_change`）并为新快照插入新 seq 行。

### 2.3 字节分批、hard limit、413 二分
- 请求体与度量共用 `analysis_contract.encode_ingest_batch`；默认 `OUTBOX_MAX_BATCH_BYTES=6291456`、`OUTBOX_MAX_EVENT_BYTES=6291456`（校验 1024–8388608，event ≤ batch）。
- 单事件编码字节 > max_event_bytes：不发 HTTP，直接 dead `event_too_large/permanent`（payload_bytes、dead_at 记录）；同 claim 其他事件照常发送。
- 贪心分批保持 seq 升序；HTTP 413 对半二分递归，单条仍 413 才 dead `event_too_large/permanent`（`last_http_status=413`、`http_413_single` 计数），不连带小事件；子批结果独立落库；同一次 drain 内拆批/二分/重发不递增 attempts；每次 POST 前续租 lease。
- summary 新字段：`requests_sent`、`bytes_sent`、`batches_planned`、`split_requests`（贪心分批相对单批的额外批数 = max(0, batches_planned-1)）、`bisect_requests`（413 二分期间发出的子请求数，根请求不计）、`http_413_single`、`event_schema_used`、`dead_by_kind`、`dead_by_code`；events 条目附 `payload_bytes`/`error_kind`。

### 2.4 4xx 分类与 dead/replay
- 400 → permanent dead `http_400`；401/403/404/405/415/423 及其他未列 4xx → fixable dead `http_<status>`；408/425/429 与 5xx/超时/网络 → retryable（429/5xx 保留 Retry-After，受 backoff_max 截断），达 max_attempts → dead `retryable_exhausted`；409 逐条可解析按逐条映射（缺失 dead `http_409_missing_result`），不可解析 dead `http_409/fixable`；422 逐条可解析按 rejected reason 分类（版本类 fixable、字段/哈希/顺序类 permanent；缺失项 dead `http_422/fixable`），不可解析 dead `http_422/fixable`；200/409 逐条 accepted/duplicate/superseded → delivered；conflict → dead permanent `seq_content_conflict`（reason=`event_id_payload_conflict` 时用该码）；rejected 版本类 fixable、其余 permanent。
- dead 写 `dead_at`/`last_error_kind`/`last_http_status`/`payload_bytes`；delivered 清 `dead_at/last_error_*/last_http_status`，保留 payload_bytes；summary 记录 `dead_by_kind`/`dead_by_code`。
- CLI（扩展现有 `drain-outbox`）：
  - `--list-dead [--event-id ID ...] [--limit N]`：只读（`mode=ro`）输出 `{"dead":[可观察字段...],"count":n,"limit":n}`。
  - `--replay-dead --dry-run [--event-id ...] [--all-dead]`：只读 plan（planned/skipped；校验 article ok 与快照 hash；conflict 标 `requires_new_seq`；跳过原因 `not_found/not_dead/skipped_snapshot_changed/skipped_article_not_ok/skipped_invalid_namespace`）。
  - `--replay-dead --event-id ID [--requeue-only] | --all-dead`：单个 `BEGIN IMMEDIATE` 内 CAS `WHERE event_id=? AND status='dead'`：`status=pending`、`attempts=0`、`replay_count+1`、`last_replay_at=now`、清 `dead_at/next_attempt_at/lease`，保留 `last_error_*` 供审计；默认随后 drain（`--requeue-only` 只 requeue）；无 event-id 且无 `--all-dead` 退出码 2。
  - 新增 `--max-batch-bytes/--max-event-bytes/--event-schema/--capabilities-path/--schema-negotiation-ttl`。
- API：`GET /v1/outbox/summary`（状态计数、最老 pending/inflight 年龄、dead_by_kind/code、recent_dead_24h、route_active、last_gate）、`GET /v1/outbox/dead`（可观察字段，limit 1–1000、event_id 可重复）、`POST /v1/outbox/replay`（`{"event_ids":[...],"dry_run":true}`；dry_run 始终可用；`dry_run=false` 需 `NEWS_OUTBOX_REPLAY_API_ENABLED=1` 否则 403；仅 requeue）。三端点复用 `dependencies=auth`，不返回正文/标题/URL/密钥。

### 2.5 scheduler readiness 门禁
- 新增配置/env/parser：`OUTBOX_DRAIN_READINESS_GATE=1`（`--outbox-readiness-gate/--no-outbox-readiness-gate`）、`OUTBOX_READINESS_PATH=/v1/ingest/readiness`、`OUTBOX_READINESS_TIMEOUT_SECONDS=5`（0.5–60）、`OUTBOX_READINESS_REQUIRE_SCHEMA_V2=1`、`OUTBOX_READINESS_MAX_PENDING_AGE_SECONDS=1800`（0 不检查）、`OUTBOX_READINESS_MAX_PENDING_COUNT=1000`（0 不检查）、`OUTBOX_READINESS_DEAD_WINDOW_SECONDS=3600`、`OUTBOX_READINESS_MAX_RECENT_DEAD=0`。
- 门禁只使用 `INSIGHT_URL`/`INSIGHT_API_KEY`，GET 不跟随重定向/不走环境代理；HTTP 200 且 `data.ready is true` 且 `reasons` 为空且（启用时）`checks.ingest.payload_versions` 含 2 且本地阈值通过才 ready；其余一律 not ready（reason 码：`readiness_timeout`/`readiness_unreachable`/`readiness_endpoint_missing`/`readiness_auth_failed`/`readiness_invalid_response`/`receiver_schema_v2_required`/`outbox_pending_count_threshold`/`outbox_pending_age_threshold`/`outbox_recent_dead_threshold`/`outbox_local_unavailable`）。
- 路线：ready → 先在同一事务内写入并校验落盘 `outbox_route_active=1` 与 gate 状态（`_persist_outbox_gate_state` 返回是否确认成功；`BEGIN IMMEDIATE` + commit + 回读校验），**确认成功后才允许 drain**；写失败/校验失败则本周期不 drain 也不回落旧触发（fail-closed，防双路），周期 drain 同样如此。本周期绝不调用旧 `trigger_analysis`（即使显式 legacy 也抑制并记录 `dual_trigger_blocked`）。not ready 且 `route_active=0` → 不 drain，按 `_legacy_trigger_enabled` 保持旧触发（触发前再读一次路线锁存，若已被并发切为 1 或不可读则跳过 legacy）；not ready 且 `route_active=1` → 不 drain、不回落旧触发；事件保持 pending。路线状态读取失败（DB 缺失/不可读/表异常）不再默认 `route_active=0`，而是标记 `available=False` 并按 fail-closed 中止（不 drain、不 legacy，记录 `route_state_unavailable`，写 gate 时保留既有锁存列不覆盖为 0）。`run_forever` 周期 drain 走同一门禁与锁存确认。`OUTBOX_DRAIN_READINESS_GATE=0` 恢复旧无门禁行为并记录 `gate_disabled=true`。
- 门禁结果 JSON（ready/checked_at/reasons/route_active/gate_disabled/本地计数）只含码与数字，写入 `scheduler_state.last_outbox_readiness_json` 并由 `/v1/outbox/summary.last_gate` 读取；未写密钥/URL。

## 3. 测试命令与实际结果（最终代码，全部实跑）

清空全部大小写代理变量后（`Get-ChildItem env: | Where-Object { $_.Name -match '^(http|https|all|no)_proxy$' } | Remove-Item Env:<name>`）执行：

| 命令 | 结果 |
| --- | --- |
| `E:\news\.venv\Scripts\python.exe -X utf8 -m compileall -q news_crawler.py outbox.py scheduler.py analysis_contract.py news_api regression` | exit 0 |
| `E:\news\.venv\Scripts\python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | **Ran 656 tests in 42.561s — OK (skipped=1)**，exit 0（含 WP2 新增 4 个测试文件共 49 个测试方法/复合子用例，以及更新后的既有 WP3/WP8 用例；第三轮 M5 整改后的最终结果） |
| `E:\news\.venv\Scripts\python.exe -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| `E:\news\.venv\Scripts\python.exe -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| `E:\news\.venv\Scripts\python.exe -m ruff check .` | `All checks passed!`，exit 0 |
| `E:\news\.venv\Scripts\python.exe -m mypy --no-incremental` | `Success: no issues found in 86 source files`，exit 0 |

WP2 定向矩阵运行（第二轮整改后最终，均通过）：
- `regression.test_wp2_outbox_413` 20 用例：T-413-01..09、T-DEAD-10（auto 旧端 404/405→v1、auto 新端→v2 带 outbox_seq、强制 v2 旧端不 claim、401/403/5xx/501/502/503/非法 JSON 中止、200 畸形 payload_versions/ingest/data 中止、合法 `[1]`/无 ingest 字段→v1、422 降级一次、能力缓存）、v14 迁移（新库、真实 v13 旧表 ALTER、索引/dead 回填/列齐全）。
- `regression.test_wp2_dead_replay` 13 用例：T-DEAD-01..09（dead 字段与观察视图、dry-run 只读、按 event-id 最小范围+CLI 参数校验、幂等同一 event_id/seq、snapshot 变化/文章非 ok 跳过、conflict/too_large replay、并发 CAS、4xx 全表含 402/406/410/418/451、已尝试快照变化新 seq、invalid_namespace dead 字段、replay 默认 drain 为普通 drain 语义）。
- `regression.test_wp2_api` 1 复合用例：T-DEAD-11（鉴权/脱敏、summary/dead、dry_run 与 403 门控、开启后 requeue 幂等、非法参数 400/422）。
- `regression.test_wp2_scheduler_gate` 15 用例：T-RDY-10..14（未 ready 保持旧路线且不 drain、ready 切换并抑制双路、404/401/非法 JSON/仅 v1/超时/不可达、route_active=1 后 fail-closed、gate=0 逃生口、周期 run_forever 门禁、本地阈值、parser/env、compose 白名单与文档、锁存写失败 fail-closed、状态读失败 fail-closed 且保留锁存、锁存提交先于 drain 与并发 not-ready 不双路、args.insight_api_key 传入 drain）。
- 第三轮全部门禁（最终代码）：`unittest discover` 656 tests OK (skipped=1)；`smoke_test.py` SMOKE TEST PASSED；`api_smoke.py` API SMOKE TEST PASSED；`ruff check .` All checks passed；`mypy --no-incremental` Success (86 files)；compileall exit 0。

说明：测试使用临时 DB 与本地 127.0.0.1 mock HTTP 服务；未连接生产 insight/DB/容器，未执行任何生产动作。

## 4. 回滚 / 开关

| 开关 | 效果 |
| --- | --- |
| `OUTBOX_DRAIN_ENABLED=0`（保持默认） | 不 drain，事件保留在 outbox；scheduler 按旧触发路线（当前生产状态不变） |
| `OUTBOX_EVENT_SCHEMA=v1` | 强制旧 v1 负载（无 seq，排序退化为旧行为），用于接收端不兼容/应急 |
| `OUTBOX_DRAIN_READINESS_GATE=0` | 仅应急逃生口：恢复旧无门禁 drain 行为（需负责人批准） |
| `NEWS_OUTBOX_REPLAY_API_ENABLED=0`（默认） | API 实际 replay 关闭；`dry_run` 与 summary/dead 读取仍可用 |
| DB v14 | additive 列/索引，旧 crawler 二进制可读 v14 库；无需回滚 DDL |

未更改生产 `article_outbox.payload_version` 历史值；未执行任何生产迁移。

## 5. 设计偏差与实现说明

1. **能力探测无 501 例外（第二轮审查 M2/M3 已修复）**：仅 404/405 或 200 无 `ingest` 字段按旧接收端回退 v1；5xx（含 501）、401/403、网络/超时与结构非法的 200 响应一律 fail-closed 中止本轮不 claim 不 dead。旧回归 mock 已在 `test_wp3_outbox.py` 补 `do_GET` 返回 404，不再以放宽生产逻辑迁就测试桩。
2. **summary 字段口径**：`split_requests = max(0, batches_planned - 1)`；`bisect_requests` 为 413 二分期间发出的子请求数；单条 413 dead 用 `http_413_single` 与 `last_http_status=413` 区分于本地 hard limit（`last_http_status IS NULL`）。
3. **413 单条判定不重复请求**：`_handle_413` 对 `len==1` 直接按已有 413 标 dead（不再多发一次），最坏请求数 ≤ 2n-1。
4. **422/409 逐条缺失项**：422 可解析但缺某事件结果时该事件 dead `http_422/fixable`；409 缺失项维持既有 `http_409_missing_result`（fixable）。未单列的 4xx（如 402/406/410/418）按设计“其他 4xx”归 fixable dead；3xx 因禁用重定向按可重试处理。
5. **replay CLI/API 输出**：CLI `--list-dead` 输出 `{"dead":[...],"count":n,"limit":n}`；requeue 后默认 drain 输出在原 replay 结果上附 `"drain"`；API 实际 replay 仅 requeue 不直接 drain（由 scheduler/CLI 下一轮投递），与“API 重放同样走 snapshot 校验与 replay_count 递增”一致。
6. **replay 保留审计字段**：requeue 保留 `last_error_code/last_error_kind/last_error_summary`，清 `dead_at/next_attempt_at/lease_owner/lease_until`，`attempts=0`、`replay_count+1`、`last_replay_at=now`；下一次结果覆盖错误字段，delivered 清空错误与 `dead_at`。
7. **scheduler last_gate 存储形状**：除设计示例的 ready/checked_at/reasons/route_active 外附 `gate_disabled` 与 `local`（仅计数/年龄），均为脱敏值；`/v1/outbox/summary.last_gate` 原样返回该 JSON。
8. **门禁未 ready 时本地阈值仍评估**；布尔/环境变量解析沿用 scheduler 既有 `_env_bool` 语义（“1/true/yes/on”）。
9. **保留策略**：仅设计提案，未实现任何删除/归档/磁盘阈值逻辑，未添加 dry-run retention helper。
10. **未修改 `news_api/db.py` 的读模型**：新 outbox 查询函数放在 `outbox.py` 并由 API 复用，避免重启/迁移副作用；API 只读查询不写库。

## 6. 未验证项 / 依赖 insight 与 WP3 的待验收项

- **insight 端**（由另一子代理后续实现，本仓库无改动）：`GET /v1/ingest/capabilities`、`GET /v1/ingest/readiness`、`payload_version=2`/`outbox_seq` 校验与状态机、`conflict/duplicate/superseded` 语义、`ingest_article_seq_state`/`source_seq`、`GET /v1/ingest/readiness` 503 形状、WP3 `stage_worker_heartbeats` 与投影进度。所有 crawler 测试仅用本地 mock 桩验证。
- **跨服务矩阵**：T-SEQ-01..13、T-413-10、T-RDY-01..09、T-E2E-01..03 中的 insight/worker/投影/全链路部分未在本仓执行；其中 T-DEAD-04 的“无重复业务效果”仅验证客户端同 event_id/seq 映射 duplicate→delivered 与幂等不重复请求，insight 侧 `analysis_article_inputs/analysis_stage_runs/analysis_runs/llm_attempts` 行数不变的断言待 insight 测试补齐。
- **生产相关**：未做生产 DB 备份/迁移/副本演练（仅在临时隔离库验证 v13→v14 标记升级与回滚可读性）；未在生产启用 drain/门禁/worker；未做真实 insight 端到端与真实网络/代理环境验证。
- **保留策略**：T-RET-01 未实现（仅提案）。
- **已知边界**：`OUTBOX_DRAIN_READINESS_GATE=0` 为逃生口会失去 fail-closed；v1 回退会失去 outbox_seq 顺序保证；生产 219 pending 的切换前对账与 legacy 结果复用仍需 WP1/负责人按设计 §9.5 确认。


## 7. 第二轮独立审查整改（2026-12-31，M1–M4 + Should）

独立审查（`docs/implementation-reports/wp2-crawler-review.md`）结论 FAIL（4 Must）。已全部修复并补回归测试：

| 项 | 修复 | 回归测试 |
| --- | --- | --- |
| M1 未单列 4xx 被 retry | `_apply_results` 重排：400→permanent dead；408/425/429→retryable（保留 Retry-After）；**其余全部 4xx（401/403/404/405/415/423 及 402/406/410/411/418/451 等）→ fixable dead `http_<status>`**；5xx/网络→retryable | `test_tdead_08` 扩展 402/406/410/411/418/451（dead/fixable，retried=0） |
| M2 capabilities 501 静默降级 v1 | 仅 404/405（或 200 无 ingest 字段）视为旧接收端回退 v1；**任何其他非 200（含 501/502/503）→ `capability_probe_http_<status>` 中止，不 claim 不 dead 不投递**；旧 `test_wp3_outbox.py` mock 补 `do_GET` 返回 404，不放宽生产 fail-closed | `test_capability_auth_or_5xx_or_invalid_aborts_round_without_claim`（500/501/502/503/401/403）；405 作为旧端 v1 成功用例；强制 v2 旧端仍不 claim |
| M3 capabilities 200 畸形放行 | 严格校验：`data` 存在必须为对象；`ingest` 缺失→v1（旧端），存在必须为对象；`payload_versions` 必须为非空 `list[int]`（bool 排除）；合法但不含 2（如 `[1]`/`[1,3]`）→v1；缺失/空/类型错误/`ingest={}`/`ingest` 非对象/`data` 非对象/非 JSON→`capability_invalid_response` 中止（不 claim/dead/投递） | `test_malformed_200_capabilities_fail_closed_no_claim_no_send`（9 种畸形）；`test_capability_v1_only_or_missing_ingest_field_falls_back_to_v1`（`[1]`/`[1,3]`/无 ingest 字段→v1 成功） |
| M4 锁存非原子/读取失败默认 0 | `_persist_outbox_gate_state` 改为 `BEGIN IMMEDIATE` + UPSERT + commit + **回读校验**，返回 bool；写失败/校验失败一律 False。ready 分支（execute 与 periodic）必须确认锁存 `route_active=1` 已落盘才 drain，否则不 drain 也不 legacy；`route_active=None` 时保留既有锁存列不覆盖。`_read_outbox_route_state` 返回 `available`；DB 缺失/不可读/表异常时 available=False，按 fail-closed 不 drain 不 legacy（记录 `route_state_unavailable`），不再默认 0；not-ready 且 route_active=0 触发 legacy 前再读一次锁存，若并发切为 1 或不可读则跳过 legacy | `RouteLatchFailClosedTests`：只读连接模拟锁存写失败（execute/periodic 均不 drain、不 legacy、gate 未写、pending 不动）；状态读失败（目录路径 + 已锁存 1 时模拟 unavailable）不 drain/不 legacy且保留 route_active=1；锁存提交先于 drain（drain 内查询 DB 断言 route_active=1/ready=true）；并发 ready（drain 阻塞中）与 not-ready 路线不双路；`_run_outbox_cycle` 传入 args.insight_api_key |
| S1 invalid_namespace dead 缺字段 | 该分支补齐 `last_error_kind=permanent`、`dead_at=now`、`payload_bytes`（按本地可编码事件实测）、`last_error_summary`，并 `_note_dead` 计入 summary dead_by_kind/dead_by_code | `test_invalid_namespace_local_dead_has_fields_and_summary_counts` |
| S2 真实 v13 ALTER 迁移测试 | 新测试实际构造仅含旧列的 `article_outbox`（23 列）与 `scheduler_state`（8 列）旧表 + 旧行，置 `user_version=13`，走 `init_db` ALTER 分支，验证 7+3 新列补齐、4 个 outbox 索引重建、历史 dead 回填、旧行保留 | `MigrationV14Tests.test_real_v13_shaped_old_tables_get_altered_not_recreated` |
| S3 replay 默认 drain 范围歧义 | 明确保留“随后执行普通 drain（发送所有到期 pending）”语义；README/AGENTS/CLI help 写清，CLI 输出新增 `drain_scope: all_due_pending`；仅重放目标用 `--requeue-only` | `ReplayDrainScopeTests.test_replay_dead_default_drain_is_regular_drain_with_all_due_pending`（dead+其它到期 pending 一并 delivered，requeued 仅 1） |
| S4 drain 忽略 args.insight_api_key | `_run_outbox_cycle` 调用 `DrainConfig.from_env(insight_url=..., api_key=getattr(args,"insight_api_key","") or None)`，与门禁认证一致 | `test_run_outbox_cycle_passes_args_api_key_override`（env 与 CLI 不同 key 时取 CLI） |
| S5 测试深度 | 405/畸形 capabilities、锁存失败、租约实际续期均已补：`test_t413_05` 注入 2020 时钟并包裹 `_post_batch` 在每次 POST 前查询 DB 断言当前批次所有 seq 的 `lease_until` 已从 claim 的 `2020-01-01T00:01:00.000Z` 被续期到更晚时间（15 次请求全过） | 见上 |
| **M5 复审：stale-read 覆盖锁存**（第三轮） | `_persist_outbox_gate_state` 锁存改为**单调 0→1**：在 `BEGIN IMMEDIATE` 内读取既有列，`effective_active = 1 if (existing_active == 1 or requested_active == 1) else 0`，任何调用方（旧读值 0 或 None）都不能把已提交的 1 写回 0；not-ready 与 gate-disabled 持久化一律传 `route_active=None` 保留既有锁存（execute + periodic）。not-ready 触发 legacy 前重读锁存，读到 1 或不可读则跳过 legacy。 | `test_route_latch_is_monotonic_never_1_to_0`；`test_m5_stale_read_interleave_execute_and_periodic_no_writeback_no_legacy`（not-ready 先读 0 → 在 `check_outbox_readiness` 期间另一路径提交锁存 1 → 本路径不写回 0、不 drain、不 legacy，execute 与 periodic 两分支；最终 `route_active=1`、last_gate `route_active=1`、pending 事件保持 pending） |

第二轮修改文件：`outbox.py`（M1/M2/M3/S1）、`scheduler.py`（M4/S4）、`news_crawler.py`（S3 drain_scope/help）、`README.md`/`AGENTS.md`（docs 同步去掉 501 例外、说明畸形响应 fail-closed 与 replay drain 语义）、`regression/test_wp3_outbox.py`（mock `do_GET` 404）、`regression/test_wp2_outbox_413.py`、`regression/test_wp2_dead_replay.py`、`regression/test_wp2_scheduler_gate.py`（新增/扩展用例）。未弱化既有断言（旧 401 预期变更仍为 WP2 契约要求，旧回退 mock 显式返回 404 属测试桩补全）。

**第二轮最终门禁实跑结果（清空全部代理变量，`E:\news\.venv`）**：
- compileall exit 0
- `unittest discover -s regression -t . -p "test_*.py"`：**Ran 656 tests in 42.561s — OK (skipped=1)**，exit 0
- `smoke_test.py`：SMOKE TEST PASSED，exit 0
- `api_smoke.py`：API SMOKE TEST PASSED，exit 0
- `ruff check .`：All checks passed!，exit 0
- `mypy --no-incremental`：Success: no issues found in 86 source files，exit 0
- 证据路径同 §8（`.local/wp2-evidence/*.log` 已用第二轮最终结果覆盖）。

## 8. 证据路径（本地未提交）

- `E:\news\.local\wp2-evidence\compileall.log`
- `E:\news\.local\wp2-evidence\regression-full.log`
- `E:\news\.local\wp2-evidence\smoke.log`
- `E:\news\.local\wp2-evidence\api-smoke.log`
- `E:\news\.local\wp2-evidence\ruff.log`
- `E:\news\.local\wp2-evidence\mypy.log`
- 新增/更新测试：`regression/test_wp2_outbox_413.py`、`regression/test_wp2_dead_replay.py`、`regression/test_wp2_api.py`、`regression/test_wp2_scheduler_gate.py`、`regression/wp2_test_helpers.py`
