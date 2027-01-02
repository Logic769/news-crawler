# WP2 insight 侧实施报告：seq 状态机、capabilities/readiness 与契约测试

- 日期：2026-12-31（Asia/Shanghai）
- WP / owner：WP2 insight 侧 / `wp2-insight`（任务 `task-15`）
- 范围：仅 `E:\news-insight` 与 `E:\news\docs\implementation-reports\wp2-insight-implementation-report.md`；未修改 `E:\news` crawler 代码；未触碰生产 DB/容器/配置/flag
- 依据：`docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（WP2、§4）、`docs/implementation-reports/wp2-seq-413-contract.md`、`docs/implementation-reports/wp2-crawler-implementation-report.md`
- 状态：接收端实现、迁移、契约测试与全量门禁完成；跨服务真实 E2E、WP3 心跳写入与生产迁移演练未执行（见 §9）

## 1. 开始状态与工作区保护

- `E:\news-insight` 开始/结束 HEAD：`2a4c55c`，branch：`feat/semantic-search`
- 工作区开始即为大面积 dirty/untracked（98 条 status 条目，含 WP0–WP10 既有修改与新增文件）；全程未 commit/push/reset/clean/stash，未覆盖既有用户变更，仅对本任务文件做 additive/定点修改。
- `E:\news` 未做任何代码修改（除本报告新增文件）；仅只读参照 `outbox.py`/`analysis_contract.py` 与既有契约/报告。

## 2. 修改文件

| 文件 | 变更摘要 |
| --- | --- |
| `E:\news-insight\app\db.py` | `SCHEMA_SQL`：`ingest_events.source_seq INTEGER`、新表 `ingest_article_seq_state`（契约 §3.1）、新表 `stage_worker_heartbeats`（契约 §6.5 最小 DDL）；`_TABLE_ADDED_COLUMNS["ingest_events"]=("source_seq","INTEGER")`；`_POST_MIGRATION_SQL` 新增 `idx_ingest_events_source_seq`（部分索引）、`idx_stage_worker_heartbeats_active`、`idx_stage_runs_status_finished`；新增幂等 `_backfill_ingest_seq_state`（仅当存在带 source_seq 的 accepted/duplicate 且对应水位缺失时回填，正常旧库/只读完整库探测即早退） |
| `E:\news-insight\app\ingest.py` | `payload_version` 支持 1/2；v2 `outbox_seq` 严格校验（非 bool 正整数、SQLite INTEGER 上限、别名 `seq` 冲突/缺失 → `invalid_outbox_seq`）；`source_seq` 落库与结果 additive `outbox_seq`；`ingest_article_seq_state` 状态机（accepted/duplicate/superseded/conflict/滚动升级引导/v1 水位保护）；`event_id` 负载冲突 `event_id_payload_conflict`；`counts.conflict`；`effective_max_body_bytes(settings)` 供 body limit 共用 |
| `E:\news-insight\app\readiness.py`（新） | `capabilities(settings)`；只读 `mode=ro` `collect_readiness(settings)`（DB/ingest、worker 心跳、队列积压/消费、投影 pending/进展、failed stage 阈值、legacy job 交接；统一 reason 码，无正文/URL/密钥/路径） |
| `E:\news-insight\app\main.py` | 新增 `GET /v1/ingest/capabilities`、`GET /v1/ingest/readiness`（均 `_require_service`）；readiness 未就绪返回 503 `{"code":50301,"msg":"ingest 未就绪","data":{...}}`；ASGI body limit 中间件与 ingest 路由改用 `effective_max_body_bytes`（`INSIGHT_MAX_BODY_BYTES` 生效，兼容现有 `ingest.MAX_BODY_BYTES` monkeypatch 测试） |
| `E:\news-insight\app\settings.py` | 新增 `INSIGHT_MAX_BODY_BYTES`（默认 8388608，65536..33554432）、`STAGE_WORKER_STALE_SECONDS`（默认 60，5..3600；`normalize_stage_settings` 保证 ≥2×`STAGE_HEARTBEAT_SECONDS`）、`READINESS_QUEUE_MAX_OLDEST_SECONDS=300`、`READINESS_QUEUE_STALL_SECONDS=120`、`READINESS_PROJECTION_STALL_SECONDS=180`、`READINESS_FAILED_STAGES_WINDOW_SECONDS=300`、`READINESS_MAX_FAILED_STAGES=10`、`READINESS_MAX_ACTIVE_LEGACY_JOBS=0` |
| `E:\news-insight\tests\test_wp2_seq.py`（新） | T-SEQ-01..13、T-413-10、旧库 additive 迁移与水位幂等回填测试 |
| `E:\news-insight\tests\test_wp2_readiness.py`（新） | T-RDY-01..09、`INSIGHT_MAX_BODY_BYTES` 生效口径、stale 阈值跨字段校验；全部使用临时 DB/TestClient/手工心跳与队列行，不启动生产 worker |
| `E:\news-insight\docker-compose.yml` / `.env.example` | 透传/说明 8 个新增配置键（默认值保持旧行为） |
| `E:\news-insight\README.md` / `AGENTS.md` | 记录 capabilities/readiness 端点、payload v2/seq 状态机、DB additive 变更、配置与 WP3 依赖边界（新增 §24） |
| `E:\news\docs\implementation-reports\wp2-insight-implementation-report.md`（新） | 本报告 |

## 3. DB / API / 行为变化

### 3.1 DB（additive，幂等，旧库安全）

- `ingest_events` 增列 `source_seq INTEGER`（旧行保持 NULL；`_TABLE_ADDED_COLUMNS` 统一 ALTER；旧二进制忽略额外列可读）。
- 新表 `ingest_article_seq_state(namespace, article_id, max_accepted_seq, max_seq_event_id, max_seq_content_hash, max_seq_hash_version, updated_at, PRIMARY KEY(namespace, article_id))`。
- 新表 `stage_worker_heartbeats(worker_id PRIMARY KEY, mode, started_at, heartbeat_at, stopped_at, pid, hostname)`（契约 §6.5 最小 DDL；本包只建表/只读查询，WP3 负责写入心跳）。
- 新索引：`idx_ingest_events_source_seq(namespace, article_id, source_seq) WHERE source_seq IS NOT NULL`、`idx_stage_worker_heartbeats_active(stopped_at, heartbeat_at)`、`idx_stage_runs_status_finished(status, finished_at, updated_at)`、`idx_ingest_events_status_generation(status, namespace, article_id, content_hash, hash_version)`、`idx_analyzed_analyzed_at(analyzed_at)`（后两条为 readiness SQL 聚合/最近投影时间，additive）。`_missing_schema` 自动检查新表/列/索引。
- 不修改 `PRAGMA user_version`（仍是检索归一版本语义）。旧库升级：`CREATE TABLE IF NOT EXISTS` + ALTER + 补索引；已有 `source_seq` 灰度库在 `init_db` 按 `(namespace, article_id)` 取最高 accepted/duplicate seq 幂等 `INSERT OR IGNORE` 回填水位（`updated_at` 取 `received_at`）；正常旧库/只读完整库探测早退，不写库。
- `conflict` 事件也落 `ingest_events(status='conflict', source_seq=seq)`（`analysis_run_id=NULL`，result_summary 仅 reason/analysis_version/source_seq），不进入 `_latest_generation_event`（仅 accepted/duplicate）；不覆盖输入/投影/阶段/水位。

### 3.2 事件校验与状态机

- v1：行为保持（宽松 `seq` 别名、`updated_at` + 同秒 hash tie-break、不建/不改水位）；若 `outbox_seq` 与 `seq` 同时出现且都为整数但不相等 → `rejected/invalid_outbox_seq`。v1 携带的 `outbox_seq`/`seq` 仅在内存与 `result_summary.source_seq` 中保留用于旧 tie-break，`ingest_events.source_seq` 列写 NULL（因此 v1+seq 行属于 legacy `source_seq IS NULL`，参与 v2 滚动升级引导，不进入水位回填）。
- v2：`payload_version=2` 必须有合法 `outbox_seq`（非 bool 正整数，1..SQLite INTEGER 上限）；若同时带 `seq` 必须为相同正整数；缺失/非法/冲突 → 逐条 `rejected/invalid_outbox_seq`（HTTP 200，不落表、不建水位）。仅只带 `seq` 而无 `outbox_seq` 的 v2 视为缺失（严格 v2）。
- v2 决策顺序（同事务内逐条）：**先执行 `_validate_event` 完整校验**（hash/input_parts/source/namespace/outbox_seq；非法负载逐条 `rejected` 且不修改既有行），校验通过后若 `event_id` 既有且负载一致（namespace/article_id/content_hash/hash_version；v2 且既有 source_seq 非空时 seq 相同）→ 返回既有状态（`replayed+1`，不建 stage、不改 `received_at`/水位）；负载不一致 → `conflict/event_id_payload_conflict`（不覆盖既有行）。水位存在时：`seq<max` → `superseded/superseded_by_higher_outbox_seq`；`seq==max` 同 hash/version → `duplicate/duplicate_seq_generation`（不建新 stage，`analysis_run_id` 取当前代际）；`seq==max` 不同内容 → `conflict/outbox_seq_content_conflict`；`seq>max` 走现有代际接收逻辑并推进水位（投影已完成/同目标时返回 duplicate，仍推进水位）。`seq>max`（以及同 seq 同内容 duplicate / 引导期 duplicate）在阶段已全部终态但 `analyzed_articles` 未满足时，同事务自动 `project_generation(commit=False)`（M1，见 §12）。
- 滚动升级：无水位但已有 legacy accepted/duplicate（source_seq IS NULL）时，v2 `updated_at` 严格更旧 → `superseded/superseded_by_newer_legacy_event` 且不建水位；同时间同内容指纹 → `duplicate` 并建水位；否则按新代际接收并建水位。
- v1 与已有 v2 水位：时间戳更旧 → `superseded`；同秒同内容 → `duplicate`；同秒不同内容 → `superseded/superseded_by_outbox_seq`（不再用 hash tie-break 覆盖 v2）；时间戳更新 → 可按 legacy 接收但水位行完全不变。
- 响应：results 保持既有 `event_id/article_id/status/reason/analysis_run_id`，v2 事件追加 `outbox_seq`；summary.counts 新增 `conflict`（默认 0）；旧 run detail 增 conflict，skipped 计入 conflict。

### 3.3 API 与 413 口径

- `GET /v1/ingest/capabilities`：服务级鉴权（与 ingest 相同 `_require_service`；本地无鉴权模式开放；普通用户会话 403）。200 统一信封：`data={"service":"news-insight","ingest":{"schema_versions":[1],"payload_versions":[1,2],"ordering":"outbox_seq","max_body_bytes":<生效值>,"max_events_per_batch":100}}`。
- `GET /v1/ingest/readiness`：服务级鉴权。单只读连接/事务快照计算 6 项检查，字段与契约 §6.2 一致（`ready/checked_at/reasons/checks.{ingest,stage_worker,queue,projection,failures,legacy_handoff}/thresholds`）；就绪 HTTP 200 `{"code":0,"msg":"ok","data":...}`；未就绪 HTTP 503 `{"code":50301,"msg":"ingest 未就绪","data":{ready:false,reasons:[...],checks:{...},thresholds:{...}}}`；DB 读失败 → 503 `reasons=["db_unavailable"]` 且所有 checks.ok=false（不 500）。响应仅数字/时间/布尔/枚举码，不含密钥/URL/正文/路径。不初始化/迁移 DB、不启动 worker。主库以 `mode=ro` + `query_only=ON` 打开、字节不变；WAL 库只读访问可能创建/访问 `-shm/-wal` sidecar，因此要求 DB 目录可写（与现有 WAL 读连接一致；严格只读挂载应使用 checkpoint 后转 DELETE journal 的副本）。投影聚合为 SQL 侧完成（见 §12 S4）。
- 413：`INSIGHT_MAX_BODY_BYTES`（默认 8388608）统一驱动 ASGI body limit 中间件、ingest 路由 Content-Length 快拒与 chunked 流式计数、capabilities/readiness 的 `max_body_bytes`；恰好等于上限不 413；超限统一 `{"code":41301,"msg":"请求体过大","data":null}`（HTTP 413）；非法 JSON 仍 422 `42201`。测试 monkeypatch `ingest.MAX_BODY_BYTES` 仍生效（优先级：monkeypatch 常量 > settings）。
- `/health` 语义未改；统一响应信封/旧错误码未改。

## 4. 测试新增与覆盖矩阵

| 契约 ID | 覆盖测试（`tests/test_wp2_seq.py`） |
| --- | --- |
| T-SEQ-01 | `test_tseq_01_v2_accepted_persists_source_seq_and_watermark`：source_seq 落库、水位行、响应 outbox_seq/counts |
| T-SEQ-02 | `test_tseq_02_higher_then_lower_seq_superseded`：高后低 superseded、原因是 `superseded_by_higher_outbox_seq`、不改输入/不建 stage |
| T-SEQ-03 | `test_tseq_03_low_then_high_accepts_and_retires_old_stages`：旧事件 superseded、旧 queued stage 退役、水位=2 |
| T-SEQ-04 | `test_tseq_04_same_seq_same_content_duplicate`：同 event_id 重放既有结果/replayed；不同 event_id 同 seq 同内容 duplicate、无新 stage、run_id 指向既有代际 |
| T-SEQ-05 | `test_tseq_05_same_seq_different_content_conflict_does_not_overwrite`：conflict 原因/HTTP 200/counts.conflict；inputs/analyzed/stages/水位完全不变 |
| T-SEQ-06 | `test_tseq_06_conflict_then_higher_seq_continues`：conflict 后 seq6 accepted，旧 seq5 迟到 superseded，水位=6 |
| T-SEQ-07 | `test_tseq_07_same_event_id_different_payload_conflict`：同 event_id 改内容/改 seq → `event_id_payload_conflict`，不覆盖既有行/阶段/水位 |
| T-SEQ-08 | `test_tseq_08_same_second_hash_reverse_uses_seq_only`：同秒且旧内容 hash 字典序更大、新内容更小；[seq1,seq2] 与 [seq2,seq1] 最终 accepted/queued 均收敛到 seq2，水位=2 |
| T-SEQ-09 | `test_tseq_09_batch_out_of_order_and_replay`：单批 [seq2,seq1,seq2 重放] 收敛、replayed+1、DB 行与 counts 一致 |
| T-SEQ-10 | `test_tseq_10_source_and_namespace_isolation`：不同 source 同 seq 均 accepted；source mismatch rejected；不同 namespace 水位隔离/互不影响 |
| T-SEQ-11 | `test_tseq_11_v2_missing_or_invalid_outbox_seq_rejected`（9 参数）：缺失/0/负/bool/字符串/浮点/null/别名冲突/只带别名 → rejected `invalid_outbox_seq`；合法字段（含相等别名）不被误拒 |
| T-SEQ-12 | `test_tseq_12_v1_legacy_compatible_and_watermark_protected`：v1 兼容不建水位；已有 v2 水位时同秒不同内容 `superseded_by_outbox_seq`、同秒同内容 duplicate、更新时间戳可接收但水位不变、更旧 superseded |
| T-SEQ-13 | `test_tseq_13_rolling_upgrade_bootstrap`：v2 更旧 → `superseded_by_newer_legacy_event` 无水位；同时间同内容 → duplicate + 建水位；同时间不同内容/新库 → 新代际 + 建水位 |
| 迁移 | `test_wp2_insight_migration_additive_and_seq_state_backfill`：真实旧表 DROP 新列/表/索引后 `init_db` 幂等升级、旧行保留、水位幂等回填 |
| T-413-10 | `test_t413_10_ingest_body_limit_and_413_envelope`：monkeypatch 低阈值 + 恰好上限不 413 + Content-Length 快拒 + chunked 流式超限 + 统一 41301 信封 + 非法 JSON 422 + `INSIGHT_MAX_BODY_BYTES=65536` 生效并反映在 capabilities |

| 契约 ID | 覆盖测试（`tests/test_wp2_readiness.py`） |
| --- | --- |
| T-RDY-01 | `test_trdy_01_auth_capabilities_and_readiness_shape`：无 key/错 key 401、服务 key 200、普通用户会话 403；capabilities 精确字段；readiness 形状/6 checks/thresholds；响应不含 key/路径/标题/正文 |
| T-RDY-02 | `test_trdy_02_worker_not_started_returns_503`：mode=worker 无心跳 → 503/50301，reasons=`["worker_heartbeat_missing"]` |
| T-RDY-03 | `test_trdy_03_worker_stopped_and_stale_heartbeat`：stopped_at 行 → `worker_stopped`；超 stale 阈值 → `worker_heartbeat_stale`（fresh=0/stale=1/age≥60）；新心跳加入恢复 ready |
| T-RDY-04 | `test_trdy_04_healthy_idle_and_mode_requirement`：健康空闲 200 ready；checks 全 ok；mode off/enqueue_only 即使心跳存在仍 503 `stage_queue_mode_not_worker` |
| T-RDY-05 | `test_trdy_05_worker_consumes_queue_and_projection_progress`：入队积压时 queue_no_consumption；受控完成阶段+投影后队列清空、consumed≥7、pending=0、ready 200 |
| T-RDY-06 | `test_trdy_06_queue_backlog_stall_and_active_running`：最老年龄超阈值 `queue_oldest_too_old`；无终态消费 `queue_no_consumption`；running+fresh heartbeat 视为活跃消费；仍有活跃 running 时超龄仅报 oldest |
| T-RDY-07 | `test_trdy_07_projection_stall_and_recovery`：阶段全终态未投影 → pending=1/无进展 → `projection_stalled`；投影后恢复；新代际未投影但近期有进度 → 不误报；analyzed_at 超阈值 → 再报 stalled |
| T-RDY-08 | `test_trdy_08_failed_stage_and_legacy_job_thresholds`：窗口内 11 failed >10 → `failed_stages_threshold`；等于阈值通过；窗口外不计；queued/running analysis_jobs → `legacy_jobs_active`；阈值放宽/任务完成恢复 |
| T-RDY-09 | `test_trdy_09_db_unavailable_returns_503_and_empty_db_is_not_false_alarm`：空库+心跳 ready 200；mock DB 读失败 → 503 `db_unavailable` 且所有 checks.ok=false（不 500）；缺失 DB 文件直接只读探测不建文件 |
| 附加 | `test_capabilities_and_readiness_reflect_configured_max_body_bytes`、`test_stage_worker_stale_threshold_respects_heartbeat` |

既有兼容：`tests/test_wp3_ingest.py`（同秒 hash tie-break 与 v1 outbox_seq 覆盖测试保留）、`tests/test_wp3_migration.py`、`tests/test_wp10_security.py`（413 边界/信封/chunked 超限）全部通过。

## 5. 执行命令与实际结果（最终代码，全部实跑）

工作目录 `E:\news-insight`，解释器 `E:\news-insight\.venv\Scripts\python.exe`。说明：DSH 子进程会重新注入大小写 `HTTP_PROXY/HTTPS_PROXY/NO_PROXY/ALL_PROXY`，导致 httpx 解析 `NO_PROXY` 的 `[::1]` 时抛 `InvalidURL`（既有全量套件失败与本次改动无关）；因此最终 pytest 在 Python 进程启动前先 pop 全部大小写代理变量（`os.environ.pop(k) for k if k.lower() in ('http_proxy','https_proxy','all_proxy','no_proxy')`）再 `pytest.main`，等效于清空全部代理变量。

| 命令 | 实际结果 |
| --- | --- |
| `pytest tests/test_wp2_seq.py tests/test_wp2_readiness.py tests/test_wp3_ingest.py tests/test_wp3_migration.py tests/test_wp10_security.py -q`（清代理） | **97 passed in 21.75s**（exit 0） |
| `pytest -q`（全量，清代理） | **975 passed in 175.27s (0:02:55)**（exit 0） |
| `python -m ruff check .` | `All checks passed!`（exit 0） |
| `python -m mypy --no-incremental` | `Success: no issues found in 78 source files`（exit 0） |
| `python tools/yaml_lint.py` | `all 2 YAML files parsed`（exit 0） |

定向 WP2 测试数（含审查整改新增）：`tests/test_wp2_seq.py` 29 项（T-SEQ-01..13 含 9 个参数用例 + T-413-10 + 迁移 + 审查整改 6 项），`tests/test_wp2_readiness.py` 14 项（T-RDY-01..09 + 2 个附加 + 审查整改 3 项）；共 43 项。全量 975 项为最终代码结果（新增 43 项 + 既有 932 项，既有测试保持通过；目标 5 文件定向共 97 项 = 既有 WP3/安全 54 项 + 新增 43 项）。

## 6. 与设计偏差 / 实现说明

1. **v2 严格 `outbox_seq`，v1 保留宽松别名**：契约 §2.3 规定 v2 必须带 `outbox_seq`；实现为 v2 仅带 `seq` 而无 `outbox_seq` 也判 `invalid_outbox_seq`；v1 继续接受 `seq` 别名（非 bool int ≥0，非法类型仍按旧行为忽略为 None），仅在两别名同时出现且不等时判 `invalid_outbox_seq`。
2. **`invalid_outbox_seq` HTTP 状态**：按契约“rejected 且 200 或 422”，随现有逐条 rejected 约定返回 HTTP 200（仅 `unsupported_payload_version`/`unsupported_hash_version` 保留整批 422）。
3. **同 event_id 跨 payload_version 重放**：按契约“负载一致 = article_id/content_hash/hash_version 相同；v2 且已有 source_seq 时 seq 相同”，未比较 `payload_version`；因此 v1 已被接受的事件以同 event_id 的 v2 负载重放（同内容、原行 source_seq 为 NULL）返回既有状态，不判冲突；v2 已有 source_seq 时 seq 不同判 `event_id_payload_conflict`。
4. **滚动升级同时间同内容 duplicate 的 reason**：使用 `duplicate_generation`（新 seq 与 legacy 事件并非“同 seq”重复），状态/水位/不建新 stage 符合契约；同 seq 重复仍为 `duplicate_seq_generation`。
5. **readiness 投影 pending 口径**：从 accepted/duplicate ingest 代际（result_summary.analysis_version）+ 必需 6 阶段终态（排除 skipped/superseded）计算；analyzed_articles 不存在或 content_hash/hash_version/analysis_version/状态不满足 complete/degraded 均计 pending（覆盖新文章尚未首次投影的情况）。`last_progress_at=MAX(analyzed_articles.analyzed_at)`，`oldest_pending_age_seconds` 取各 pending 代际最晚 stage finish 的最小值。未新增业务表。
6. **readiness 队列消费窗口**：`consumed_in_window` 统计窗口内进入 succeeded/failed/skipped 终态且 `COALESCE(finished_at, updated_at)` 在窗口内的 stage 行；running 活跃判定要求 `heartbeat_at` 非空且年龄 ≤ `STAGE_WORKER_STALE_SECONDS`。
7. **DB 不可用的形状**：readiness 返回 503 `reasons=["db_unavailable"]`，6 个 checks 均输出完整字段且 `ok=false`（ingest.db=false），不返回 500；响应形状稳定便于探针排障。
8. **body limit 生效优先级**：测试 monkeypatch `ingest.MAX_BODY_BYTES` 时优先该常量（保持既有用例兼容），否则使用 `Settings.insight_max_body_bytes`（`INSIGHT_MAX_BODY_BYTES`）。中间件在 `create_app` 时取生效值，路由每次请求取生效值。
9. **`STAGE_WORKER_STALE_SECONDS` 跨字段校验**：低于 `2*STAGE_HEARTBEAT_SECONDS` 时告警并上调到该下限（不阻断启动）。
10. **迁移回填 updated_at**：取事件 `received_at`（为空时当前 UTC），`INSERT OR IGNORE` 幂等不覆盖既有水位；不自动重算/修改历史 `ingest_events.source_seq`（旧行保持 NULL）。

## 7. 隐私 / 迁移 / 部署影响

- 未打印/存储密钥、正文、标题、用户信息；readiness/capabilities 响应仅数字/时间/布尔/枚举码，测试断言响应不含 API key、路径、标题/正文。
- DB 变更全部 additive（新列/新表/新索引）；不修改 `user_version`；旧二进制可读新库（忽略额外列/表/索引）；新二进制可读旧库（init_db 补列/补表/补索引）。
- 部署需重新构建/重启 insight 才加载新路由与 DDL；配置键已加入 compose 透传与 `.env.example`，默认值保持旧行为（8MiB、60s、300/120/180/300/10/0）。
- 本次未在生产执行任何迁移/重启/配置修改；生产启用前需按计划做 SQLite backup API 备份与副本演练（见 WP10）。

## 8. 回滚

| 回滚项 | 效果 |
| --- | --- |
| 回退 insight 代码/镜像到旧版本 | 新端点 404/无；crawler `auto` 探测会回退 v1 旧负载（无 seq，排序退化为旧时戳+hash tie-break）；额外列/表/索引不阻碍旧二进制读取；无需回滚 DDL |
| 保留新代码但停止使用 v2 | 上游以 `OUTBOX_EVENT_SCHEMA=v1` 强制旧负载；接收端 v1 路径行为与旧版一致，不创建/修改水位 |
| 关闭 readiness 门禁决策 | 门禁由 crawler 侧 `OUTBOX_DRAIN_READINESS_GATE` 控制；insight 端点只读，不影响旧触发/API |
| 新增配置键 | 删除对应 env 即回退默认值（`INSIGHT_MAX_BODY_BYTES=8388608`、`STAGE_WORKER_STALE_SECONDS=60`、`READINESS_*` 默认）；无生产 flag 被修改 |
| 水位数据 | `ingest_article_seq_state` 可按需保留（不影响 v1）；不建议手工删除；若删除会按滚动升级引导重新建水位 |

## 9. 未验证项 / 依赖 crawler 与 WP3

- **跨服务真实 E2E 未执行**：未启动本地 `E:\news` 与 `E:\news-insight` 两进程做 T-E2E-01/02/03 与 T-DEAD-04 全链路（save→outbox→drain→ingest→stage worker→projection→API/search）；crawler 侧有 mock 契约测试，本侧有临时 DB 状态机/readiness 测试。真实环境需负责人按 §9.1 发布顺序在隔离 staging 验证。
- **WP3 心跳写入未实现**：本包仅建 `stage_worker_heartbeats` 最小 DDL 与 readiness 只读查询，未修改 `stage_worker.py` 启动/周期/停止写心跳；在 WP3 实现前，`STAGE_QUEUE_MODE=worker` 的 readiness 必然返回 `worker_heartbeat_missing`（fail-closed，有意不乐观放行）。测试用手工心跳行模拟。
- **生产 219 pending / legacy job 对账**：未连接生产；生产 `STAGE_QUEUE_MODE=off` + queued legacy job 下 readiness 预期返回 503（`stage_queue_mode_not_worker` + `worker_heartbeat_missing`/legacy 相关），保持旧触发路线；切换前仍需 WP1 只读对账与负责人批准。
- **WP3 投影函数复用**：readiness 当前以只读 SQL 聚合 pending/进度，未直接调用 WP3 投影 helper；WP3 若新增投影时间列需同步 readiness 口径。
- **保留策略/413/4xx/replay 客户端侧**：由 crawler 侧报告覆盖；本包仅验证接收端 413 信封/边界与逐条 conflict/rejected；T-RET-01 不在本包范围。
- **测试环境注意**：全量 pytest 需在当前环境清代理变量（见 §5 注）；未运行任何生产请求、容器操作或付费 LLM 调用。

## 10. 是否触碰生产

**否。** 未连接生产数据库/容器/服务，未修改生产配置/flag，未启动 worker/outbox drain，未执行任何生产迁移或备份操作；全部测试使用临时目录 SQLite 与本地 TestClient/手工注入心跳/队列数据。

## 11. 证据与交接

- 代码与测试：`E:\news-insight`（`app/readiness.py`、`tests/test_wp2_seq.py`、`tests/test_wp2_readiness.py` 及上表修改文件；均未 commit）。
- 契约与 crawler 报告：`E:\news\docs\implementation-reports\wp2-seq-413-contract.md`、`wp2-crawler-implementation-report.md`。
- 本报告：`E:\news\docs\implementation-reports\wp2-insight-implementation-report.md`。
- 最终门禁实跑：定向 97 passed；全量 975 passed；ruff/yaml/mypy 通过（见 §5）。

---

## 12. 独立审查整改（2026-12-31，M1 + S1–S6）

独立审查报告 `E:\news\docs\implementation-reports\wp2-insight-review.md` 结论 FAIL（1 Must M1 + 6 Should）。已全部修复并补回归，未改变契约字段/既有 v1 行为；未 commit/push，未触生产。

### 12.1 M1（Must）：更高 seq 回到曾完成并投影过的旧内容（A→B→A）时永久不投影

- **根因**：`seq>max` accepted 后 `ensure_stages` 复用同 `stage_key` 的全部 succeeded 阶段（`stages_created=0/queued=0`），原实现仅在 `stage_worker` 完成阶段时调用投影，因此该代际没有 stage 可领、`analyzed_articles` 停在旧版本且 `analysis_state='refreshing'`，最终 readiness `projection_stalled`。
- **修复**：`app/ingest.py` 的 `ingest_batch` 在 `ensure_stages`/`_emit_terminal`（落事件+推进水位）后调用 `_project_if_ready(ev)`：若当前代际必需 6 阶段均已成功/有效 skipped（非遗弃）且 `analyzed_articles` 尚未满足当前 `content_hash/hash_version/analysis_version` + `analysis_state IN ('complete','degraded')`，则**同一事务内**执行 `project_generation(..., commit=False)`（提交/回滚随外层 ingest 事务；复用阶段结果/不新建 stage、不重复调用 LLM）。覆盖 `seq>max` accepted、同 seq 同内容 duplicate、引导期 duplicate 及 v1 更新时间戳回退；event_id 既有重放仍按契约不改 analyzed。
- **run 归属（S2）**：`ensure_stages` 对复用终态行、复活 `skipped/superseded` 行、以及仍在 queued/running/retryable/failed 的同 `stage_key` 行均更新 `analysis_run_id=COALESCE(当前 run, 原值)`，避免阶段挂旧 run（如事件 run=3 但阶段仍 run=1、run3 空 succeeded、run1 cancelled 被刷新）。
- **回归**：`test_m1_reused_stages_a_b_a_projects_without_new_queued_stages`（seq1 A 完成投影 → seq2 B 完成投影 → seq3 A 复用 7 阶段自动投影；`stages_created=0`、queued=0、stage/result 行数不变；analyzed 内容/hash/state 收敛 A；readiness 200 pending=0；继续 A→B→A→B→A 往复；模拟 stale/refreshing 后 reconcile v1 重投自愈）、`test_m1_v1_newer_timestamp_return_to_old_content_projects`（v1 更新时间戳回旧内容自动投影）。`test_s2_revived_and_reused_stages_follow_current_run`（queued 路径复活 run 归属/旧 run 保持 cancelled；completed 路径复用阶段归当前 run3、run3 succeeded、run1 无阶段）。

### 12.2 S1：event_id 重放短路先于校验

- **修复**：`ingest_batch` 先执行 `_validate_event` 完整校验（hash/input_parts/source/namespace/outbox_seq），校验失败照常逐条 `rejected`（`hash_mismatch`/`namespace_mismatch`/`source_mismatch`/`invalid_outbox_seq` 等，历史 rejected 行清理逻辑保留），不再命中既有 event_id 就直接回放。校验通过后才查 `event_id`：`_existing_payload_conflict` 改为比较已校验负载的 `namespace/article_id/content_hash/hash_version` 及 v2 已有 `source_seq` 时的 seq；不一致 → `conflict/event_id_payload_conflict`（不覆盖既有行）；一致 → 回放既有状态。跨 namespace 同 event_id 有效负载也判 conflict，不借用其他 namespace 的事件。
- **回归**：`test_s1_event_id_replay_validates_payload_before_replay_shortcut`（同 event_id 篡改正文保持旧 hash → rejected/hash_mismatch；错 namespace → rejected/namespace_mismatch；错 source → rejected/source_mismatch；非法 outbox_seq → rejected/invalid_outbox_seq；合法改 seq/改内容哈希 → conflict/event_id_payload_conflict；跨 namespace 有效负载 → conflict；每步断言既有行/水位/输入/阶段未变）；`test_tseq_07` 既有正常差异用例保持通过。

### 12.3 S3：readiness 只读声明与 WAL sidecar

- **修复**：`app/readiness.py` 模块/连接 docstring 与实施报告明确：主库以 `mode=ro` + `query_only=ON` 打开、不跑 DDL/迁移、不写主库；WAL 库只读访问可能创建/访问 `-shm/-wal` sidecar，因此要求 DB 目录可写（与现有 WAL 读连接一致）；严格只读挂载应使用 checkpoint 后转 DELETE journal 的副本。
- **回归**：`test_s3_wal_readonly_main_db_unchanged_and_only_sidecars`（WAL 库 checkpoint 后删除 sidecar，调用 readiness，主库 sha256 不变、仅允许主库、-wal、-shm 文件存在、ingest.db 检查为真）；缺失 DB 文件不创建文件的断言见 `test_trdy_09`。

### 12.4 S4：readiness 投影检查全表拉取规模化风险

- **修复**：`_compute_projection` 改为单条 SQL CTE 聚合：仅对必需 6 阶段全部 succeeded/有效 skipped 的分组做 `GROUP BY ... HAVING COUNT(DISTINCT stage)=6`，用 `EXISTS` + `json_extract(result_summary,'$.analysis_version')` 关联 accepted/duplicate 事件，并 `LEFT JOIN analyzed_articles` 过滤已满足代际，只返回 pending 行（article_id,last_finished）；SQLite 若无 JSON1 则回退只对小范围 complete 代际联查的 fallback。新增 `idx_ingest_events_status_generation` 与 `idx_analyzed_analyzed_at` 支撑查询与最近投影时间。
- **回归**：`test_s4_projection_readiness_scales_with_unrelated_rows`（2000 条无关 superseded ingest_events + 1000 条无关 skipped/superseded stage + 100 组无 accepted/duplicate 事件的孤儿 complete stage 集 + 1 个真实待投影代际：断言 pending 恰为 1、仅 `projection_stalled`、readiness 耗时 < 5s）。

### 12.5 S5：v1 携带 outbox_seq/seq 的持久化与引导

- **修复**：`_persisted_source_seq` 仅对 `payload_version==2` 写 `ingest_events.source_seq`；v1 的别名 seq 只保留在内存与 `result_summary.source_seq` 供旧同秒 tie-break（既有 `test_same_second_outbox_seq_overrides_hash_tie` 仍通过），列写 NULL，不建/不改水位，并作为 legacy（source_seq IS NULL）参与 v2 滚动升级引导。报告 §3.2 同步明确。
- **回归**：`test_s5_v1_alias_seq_is_memory_only_and_enters_legacy_bootstrap`（v1+outbox_seq=5 accepted 后行 `source_seq IS NULL`、无水位；随后更旧时间戳 v2 seq=2 → `superseded_by_newer_legacy_event` 且不建水位/不建 stage；另验证跨请求 v1 别名 seq tie-break 仍生效）。

### 12.6 S6：测试盲点与强化

- T-SEQ-08（`test_tseq_08`）与既有 `test_wp3_ingest.py` 两处同秒顺序断言由 `in ("accepted","superseded")` 收紧为确定期望（seq1 先到→seq2 accepted；seq2 先到→seq1 superseded；hash 反序同理）。
- 并发：`test_s6_concurrent_seq_advance_and_same_seq_conflict`（3 轮不同 seq 10/11 并发 → 水位=11、仅 seq11 accepted、queued 仅 seq11；3 轮同 seq5 不同内容并发 → 恰一 accepted 一 conflict、输入/阶段仅胜者、无部分写入/锁错误）。
- readiness 异常：`test_s6_readiness_missing_tables_corrupt_empty_and_garbage_heartbeat`（缺 `analysis_stage_runs`/`ingest_events`/`analysis_jobs` → 503 db_unavailable 且所有 checks.ok=false；缺心跳表 → 503 且 ingest.db=true + `worker_heartbeat_missing`；垃圾心跳时间 → `worker_heartbeat_stale` 不 500；损坏文件/空文件 → 503 db_unavailable）。
- A→B→A / 重放非法负载 / run 归属 / v1+seq / WAL / 投影规模测试见上。

### 12.7 最终门禁（整改后最终代码实跑，清代理）

| 命令 | 实际结果 |
| --- | --- |
| 定向 5 文件（WP2 + WP3 ingest/migration/security） | **97 passed in 21.75s**（exit 0） |
| 全量 pytest | **975 passed in 175.27s (0:02:55)**（exit 0） |
| `python -m ruff check .` | `All checks passed!`（exit 0） |
| `python -m mypy --no-incremental` | `Success: no issues found in 78 source files`（exit 0） |
| `python tools/yaml_lint.py` | `all 2 YAML files parsed`（exit 0） |

修改文件（本轮）：`app/ingest.py`（M1 自动投影、S1 校验顺序/负载冲突、S2 run 归属、S5 source_seq 列）、`app/readiness.py`（S3 文档、S4 SQL 投影聚合）、`app/db.py`（S4 两条 additive 索引）、`tests/test_wp2_seq.py`（+6 项并收紧 T-SEQ-08）、`tests/test_wp2_readiness.py`（+3 项）、`tests/test_wp3_ingest.py`（既有断言收紧）、`AGENTS.md` 与本报告。未 commit/push/reset/clean；未触生产。
