# WP11 集成验证报告：跨服务 E2E、WP9 真实隔离 API 契约、WP10 备份迁移与回滚副本验证

- **时间**：2027-01-01 01:51–02:16（Asia/Shanghai，+08）
- **执行者**：wp11-integration（受 lead 调度）
- **Timeline**：tree=`tree-3415291689184691`；task=`task-35`（wp11-gates-insight / wp11-gates-crawler / wp2-e2e / wp10-backup）
- **环境与边界**：仅使用 `E:\news\.venv`（crawler/驱动）与 `E:\news-insight\.venv`（insight）；所有服务监听 `127.0.0.1:18600–18603`；临时 DATA_DIR / SQLite 副本位于 `E:\news\.local\wp11-integration\runs\`；随机 API key/临时口令只在进程内与 stdin 传递，不落报告/日志；Python 进程内与子进程均清除所有代理变量；演示/合成数据，无真实 LLM（`LLM_API_KEY=""`、`LLM_KILL_SWITCH=1`、`EMBEDDING_BACKEND=none`）；未读取生产容器配置、未触碰生产目录/容器/数据；未修改业务代码、未 commit/push。
- **总体结论**：
  - WP2 跨服务真实隔离 E2E：**236/236 通过**。
  - WP9 真实隔离 API 契约 E2E：初跑 **433/434**（1 项契约差异 F1：`POST /v1/auth/login` 失败 401 缺少 `WWW-Authenticate: Bearer` 头）；**wp9-backend 修复后于 2027-01-01 03:31 复跑 434/434 通过，F1 已关闭（见 §8）**。
  - WP10 备份副本迁移/幂等/旧镜像兼容/回滚：**70/70 通过**。
  - 补充回归：insight 定向 87 passed、crawler 定向 49 tests OK；检查 18600–18699 无残留监听。

---

## 0. 结果与证据总览

| 验证域 | 脚本 | 结果证据 | 结论 |
|---|---|---|---|
| WP2 跨服务 E2E | `E:\news\.local\wp11-integration\wp2_cross_e2e.py` | `E:\news\.local\wp11-integration\runs\wp2-20270101-021338\results.json`（236/236）及同目录 `logs\\` | PASS |
| WP9 API 契约 E2E | `E:\news\.local\wp11-integration\wp9_api_e2e.py` | `E:\news\.local\wp11-integration\runs\wp9-20270101-020242\results.json`（初跑 433/434；修复后复跑见 §8：runs/wp9-20270101-033100/results.json，**434/434** 通过）及 `logs\\` | PASS（F1 已关闭） |
| WP10 迁移/回滚 | `E:\news\.local\wp11-integration\wp10_migration_e2e.py` | `E:\news\.local\wp11-integration\runs\wp10-20270101-021251\results.json`（70/70）及 `logs\\` | PASS |
| 辅助 harness | `common.py`、`seed_insight.py`、`probe.py`、`probe_cross.py`、`inspect_last_wp2.py` | 同目录 | 工具脚本 |
| 仓库定向回归 | pytest / unittest（见 §4） | `E:\news\.local\wp11-integration\logs\insight_targeted_20270101-021425.log`、`news_targeted_20270101-021425.log` | PASS |

复现命令（PowerShell，先清代理；脚本内部也会清理并只用回环端口）：

```powershell
$env:PYTHONUTF8 = "1"
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
E:\news\.venv\Scripts\python.exe E:\news\.local\wp11-integration\wp2_cross_e2e.py
E:\news\.venv\Scripts\python.exe E:\news\.local\wp11-integration\wp9_api_e2e.py
E:\news\.venv\Scripts\python.exe E:\news\.local\wp11-integration\wp10_migration_e2e.py
```

各脚本每次生成新的 `runs/<prefix>-<时间戳>/`，内含 `results.json`（逐项 checks、summary、failures、meta/evidence）、`logs/`（服务日志与 CLI 原始输出）。服务进程在 `finally` 中终止；本轮结束复查 18600–18699 无监听。

---

## 1. WP2 跨服务 E2E（crawler outbox → 隔离 insight）

隔离拓扑（全部 `127.0.0.1`）：

| 组件 | 配置 | 端口 |
|---|---|---:|
| insight A（E2E 主服务） | 临时 DATA_DIR、`STAGE_QUEUE_MODE=worker`（进程内隔离 StageWorkerPool 自动注册心跳）、`INSIGHT_MAX_BODY_BYTES=65536`、demo、无 LLM/嵌入 | 18600 |
| insight N（未就绪/门禁靶） | 独立临时 DATA_DIR、`STAGE_QUEUE_MODE=off`、无 worker 心跳 | 18601 |
| crawler outbox DB | `news_crawler.init_db` 新库 + 合成文章 `save_article` 生成事件 | — |
| crawler API（只读 outbox 观察） | 指向同一 outbox DB，`NEWS_OUTBOX_REPLAY_API_ENABLED=0` | 18602（实际分配同段） |
| scheduler 门禁 | 独立 `gate_news.db` + `scheduler.build_parser()/_post_crawl_analysis_route` | — |

### 1.1 capabilities 协商与真实投影

- `GET /v1/ingest/capabilities`（service API key）：200，`schema_versions=[1]`、`payload_versions=[1,2]`、`ordering="outbox_seq"`、`max_body_bytes=65536`、`max_events_per_batch=100`；无 key/错 key 均 401。
- CLI 首批真实 drain：`news_crawler.py drain-outbox` → 摘要 `claimed=1, delivered=1, dead=0, requests_sent=1, bytes_sent=1254, batches_planned=1, split_requests=0, bisect_requests=0, event_schema_used="v2"`。
- outbox 行 `delivered`；insight `ingest_events` 恰 1 行 `status=accepted, payload_version=2, source_seq=1`；`ingest_article_seq_state.max_accepted_seq=1` 且 `max_seq_content_hash` 与 outbox 事件 hash 一致。
- 隔离 worker 实际消费 7 个阶段并投影：`analyzed_articles` 出现该文章且 `content_hash` 一致；`llm_attempts=0`（无付费 LLM 调用）。

### 1.2 outbox seq 顺序（同秒 hash 反序 / 乱序 / superseded / duplicate / conflict）

**同秒 hash 反序（真实 crawler outbox 两次 drain）**

- 同一文章连续保存两个内容版本，构造 `hash(seq1) > hash(seq2)`（严格字典序），并把文章 `updated_at` 与两事件 `article_updated_at` 固定为同一秒 `2026-12-30T10:00:05.000Z`；seq 2 先 drain（首次 accepted），seq 3 后 drain。
- 实际：两次 drain 均 `rc=0`；首次事件状态 accepted；seq 3 accepted 后 seq 2 事件行转为 `superseded`（新代际退役，符合 T-SEQ-03 语义）；水位 `max_accepted_seq=3` 且指向 seq3 内容 hash；`analysis_article_inputs.source_updated_at=2026-12-30T10:00:05.000Z`（同秒）；最终 `analyzed_articles.content_hash` 等于 seq2（较新）版本 hash，**未**按 hash 较大的 seq1 胜出（旧 hash tie-break 会选错的反例成立）。
- 说明：接收端 `analysis_article_inputs` 保留各代际输入行（按 content_hash），当前代际以 `ingest_article_seq_state.max_seq_content_hash` + `analyzed_articles` 对齐验证，而不是按单行 upsert。

**乱序/高 seq 先到（直接 HTTP v2 事件）**

- 高 seq 10 先到：`accepted`，水位 10；随后 seq 9 旧事件：`superseded / superseded_by_higher_outbox_seq`，水位、当前输入、投影 hash 均未变；旧事件落 `ingest_events(status=superseded, source_seq=9)`。
- 同一请求 batch `[seq21, seq20]`（高在前）：响应状态 `["accepted","superseded"]`；最终水位 21、当前输入/投影为 seq21 内容。
- 同一请求 batch `[seq30, seq31]`（低在前）：响应 `["accepted","accepted"]`，但最终 `ingest_events` 行 seq30=`superseded`、seq31=`accepted`，水位 31、当前输入/投影为 seq31 内容（两种到达顺序最终一致，与契约 §3.6 及既有 T-SEQ-09 一致）。

**同 seq 同内容 duplicate / 同 seq 不同内容 conflict / 同 event_id 异负载**

- 新 event_id、同 seq 10、同内容：`duplicate / duplicate_seq_generation`；水位 10 不变；该文章 stage 行数与 analyzed 行数不变（不新建分析）。
- 相同 event_id 完全重放：响应沿用既有 `accepted`，`counts.replayed>=1`；`ingest_events` 行数/阶段/运行/输入/投影/llm_attempts 全部不变，`received_at` 不变。
- 新 event_id、同 seq 10、不同内容：`conflict / outbox_seq_content_conflict` 且 `analysis_run_id=null`；落 `ingest_events(status=conflict, source_seq=10)`；水位保持 seq10/旧 hash，`analysis_article_inputs` 中**无**冲突内容行，`analyzed_articles` 仍为旧 hash（不覆盖）。
- 相同 event_id、不同负载：`conflict / event_id_payload_conflict`，不覆盖当前输入。
- 冲突后更高 seq 11 正常 `accepted`，水位 11，输入与投影更新到 seq11 内容（冲突不阻断后续）。

### 1.3 413 二分、单条 dead 与不连带小事件

- 构造：小事件 S1（seq 4）、大事件 BIG（`content="B"*70000`，单事件编码后 **71,189 字节** > 隔离接收端 65,536）、小事件 S2（seq 6）处于同一 claim；客户端默认 6 MiB 上限故先整批发送（>65,536）触发 413 二分。
- 实际摘要：`claimed=3, delivered=2, dead=1, requests_sent=5, bisect_requests=4, split_requests=0, bytes_sent=219844, event_schema_used="v2", dead_by_kind={permanent:1, fixable:0, retryable_exhausted:0}`；`rc=0`。
- outbox 行：S1/S2 `delivered`；BIG `dead`，`last_error_code=event_too_large`、`last_error_kind=permanent`、`last_http_status=413`、`payload_bytes=71189`、`dead_at` 非空、`last_error_summary` 已脱敏。
- insight 侧：S1/S2 `accepted` 并被 worker 投影；BIG 无 `ingest_events` 行、无 `ingest_article_seq_state` 行、无 `analyzed_articles` 行；既有文章投影不受影响。
- 直接超限 POST（Content-Length > 65,536）：HTTP 413，统一信封 `code=41301`、`error.code="payload_too_large"`、`data=null`、msg 含“过大”。

### 1.4 dead 可观察、replay 幂等与不重复业务效果

- CLI `--list-dead`：列出 BIG，字段为可观察集合，**不含** title/url/content/raw_content/body；`last_error_code/kind` 正确。
- crawler API（真实 HTTP，服务级 key）：
  - `GET /v1/outbox/summary`：200；`status_counts.dead>=1, delivered>=5`、`dead_by_kind.permanent>=1`、`dead_by_code.event_too_large>=1`、`recent_dead_24h>=1`；响应文本无 title/url/raw_content。
  - `GET /v1/outbox/dead?event_id=<BIG>`：200、恰 1 行、无可观察字段之外内容。
  - `POST /v1/outbox/replay {"event_ids":[BIG],"dry_run":true}`：200，`planned` 含 `snapshot_matches=true, action=requeue`；DB 仍 dead、replay_count 0。
  - 同请求 `dry_run=false`：`NEWS_OUTBOX_REPLAY_API_ENABLED=0` → HTTP 403（仅 dry-run 可用），DB 未变。
- **已 accepted 事件被模拟误判 dead 后 replay（核心幂等验证）**：将已 delivered 的 S1 事件行在**隔离 crawler DB**中改为 `dead`（模拟客户端超时误判），记录 insight 业务计数后：
  - CLI `--replay-dead --dry-run --event-id S1`：计划 requeue、`snapshot_matches=true`；DB/insight 均未变。
  - CLI `--replay-dead --event-id S1`（真实 requeue+drain）：`requeued=1`；drain `event_schema_used="v2"`、`delivered>=1`；outbox 行 `delivered, replay_count=1, dead_at=NULL, last_replay_at 非空`。
  - insight 业务效果**零新增**：`ingest_events`（13 行等各表计数）与 replay 前完全相同；`analysis_article_inputs`、`analysis_stage_runs`、`analysis_runs`、`analyzed_articles`、`llm_attempts` 计数全部不变；事件行 status/received_at 不变；水位不变；输入行集合不变。接收端按 event_id 回放既有 accepted 结果，不创建新 run/stage/projection，不产生 LLM 计费。
  - 再次 `--replay-dead --dry-run`：`skipped: not_dead`；再次真实 replay：`requeued=0`、无 drain、replay_count 仍为 1。
  - BIG 事件 replay：requeued=1 后再发仍单条 413 → 再 `dead / event_too_large`（replay_count=1）、无 ingest/投影行、S1 仍 delivered（不连带、不自愈）。
- 日志/结果文件中未出现随机 insight API key 或 crawler API key（脚本内扫描通过）。

### 1.5 readiness 与 scheduler 门禁（fail-closed）

- N（`STAGE_QUEUE_MODE=off`）：`GET /v1/ingest/readiness` → **HTTP 503**，`code=50301`，`data.ready=false`，reasons 含 `stage_queue_mode_not_worker`、`worker_heartbeat_missing`；`checks.stage_worker.ok=false, fresh_workers=0`；checks 含 ingest/stage_worker/queue/projection/failures/legacy_handoff。
- A（`stage_queue_mode=worker`，隔离进程内 StageWorkerPool 启动）：readiness → **HTTP 200**，`ready=true, reasons=[]`，`checks.stage_worker.ok=true, mode="worker", fresh_workers=1`；`stage_worker_heartbeats` 表存在未停止心跳行。
- scheduler 门禁（独立 `gate_news.db`，初始 1 条 pending；通过 `scheduler._post_crawl_analysis_route` 驱动）：
  1. 未就绪 N + `--no-legacy-trigger`：`outbox_route_active=0`、门禁 `ready=false`（reasons 含 stage_queue_mode_not_worker）、事件仍 pending、attempts=0、N 无 ingest；**不 drain**。
  2. 不可达 URL：`reasons=["readiness_unreachable"]`、route_active 仍 0、事件 pending；fail-closed。
  3. A ready + `--legacy-trigger`（验证不双路）：route_active 锁存为 **1**、门禁 ready=true/reasons=[]、`last_outbox_gate_at` 已写；事件 delivered 且被 A accepted、worker 最终投影；A 的 analyzed 总数仅 +1（未触发演示数据的 legacy `/v1/analyze`），确认 `dual_trigger_blocked`。
  4. 已锁存后再次指向未就绪 N 并带 `--legacy-trigger`（新增第 2 条 pending）：`outbox_route_active` 保持 **1**（不回退），门禁 ready=false，新事件保持 pending/attempts=0；A 无新 ingest；N 的 `analysis_runs=0, analyzed_articles=0`（未回落 legacy 触发）。
- `outbox.outbox_summary(gate_news.db)`：`route_active=1`、`status_counts.pending=1`、`last_gate.ready=false`；无密钥字段。

### 1.6 WP2 未验证/残余

- 未重复验证 2×5 MiB 大报文拆批（本轮用 71,189 B vs 65,536 B 接收端上限构造 413 二分；仓库 `regression/test_wp2_outbox_413.py` 覆盖 2×5 MiB、本地 hard limit 等 413 矩阵）。
- 未注入真实传输超时/5xx/429/401 至 drain（仓库 `test_wp3_outbox.py` / `test_wp2_outbox_413.py` 覆盖）。
- 未启用 `NEWS_OUTBOX_REPLAY_API_ENABLED=1` 测试 API 实际 replay（仅 CLI 实际 replay；默认关闭已验证 403；API dry-run 已验证）。
- 未单独启动独立常驻 `python -m app stage-worker` 进程；readiness 的 worker 为隔离 insight 服务进程内真实 StageWorkerPool（已写入心跳并完成投影）。
- 未在 E2E 中显式验证“切换前不走 outbox 且保留 legacy 触发”分支（为避免污染未就绪靶库；由仓库 `regression/test_wp2_scheduler_gate.py` 覆盖，本轮定向回归通过）。
- 全程无 LLM key、嵌入禁用；无真实付费调用，亦未验证真实语义模型/LLM 阶段成功率（属 WP1/WP6 基准范围）。

---

## 2. WP10 备份副本迁移、幂等、旧镜像兼容与回滚

- 源备份目录只读：`E:\newsdocker\backups\prod-recovery-20270101-014105\`（`news.db`、`insight.db`、manifest）。复制后校验两份副本 SHA-256 均与 manifest 一致：
  - `news.db`：`008e1ab0…92ed8f`（44,576,768 B）
  - `insight.db`：`8d0f6cbb…38fdf2`（17,362,944 B）
- 整个验证前后源备份文件 SHA-256、size、mtime_ns 均未变化；未打开生产活库、未挂载生产目录。
- 迁移命令（真实 CLI，均针对副本）：
  - `E:\news\.venv\Scripts\python.exe E:\news\news_crawler.py init --db <run>\news\data\news.db`
  - `DATA_DIR=<run>\insight\data E:\news-insight\.venv\Scripts\python.exe -m app init`
  - 各执行两次，第二次验证幂等。

### 2.1 crawler：v13 → v14（additive）

| 指标 | 迁移前 | 第一次 init 后 | 第二次 init 后 |
|---|---:|---:|---:|
| user_version | 13 | **14** | 14 |
| integrity_check | ok | ok | ok |
| 表数 | 8 | 8（无增删） | 8 |
| 总行数（按表） | 见下 | **完全一致** | 完全一致 |

- 行数（前后一致）：`articles=7601, article_outbox=219, article_archives=2366, crawl_jobs=1, crawl_runs=1, crawl_run_sources=58, crawl_source_state=58, scheduler_state=1`。
- schema 增量（无删表/删索引）：`article_outbox` +7 列（`first_attempt_at, last_error_kind, last_http_status, payload_bytes, dead_at, replay_count, last_replay_at`）；`scheduler_state` +3 列（`outbox_route_active, last_outbox_readiness_json, last_outbox_gate_at`）；新增索引 `idx_article_outbox_dead`。`article_outbox` 状态均为 pending 219 不变。
- 二次 init：schema 签名、列集合、逐表行数与第一次完全一致（幂等）。

### 2.2 insight：additive schema（user_version 不变）

| 指标 | 迁移前 | 第一次 init 后 | 第二次 init 后 |
|---|---:|---:|---:|
| user_version | 2 | 2 | 2 |
| integrity_check | ok | ok | ok |
| 业务表数 | 30 | **39**（+9，0 删除） | 39 |
| 关键行数 | analyzed=1029, embeddings=967, users=3, jobs=5, llm_attempts=197 等 | **逐表完全一致** | 完全一致 |

- 原有 30 表逐表行数与迁移前一致（全部 preexisting keys 对比通过）；包含 `article_tags=730, article_value_scores=1029, extractions=1479, runs=5, sessions=22, notifications=166, operation_logs=5` 等。
- 新增表（9）：`concurrency_leases, embedding_backfill_state, idempotency_keys, ingest_article_seq_state, llm_budget_reservations, llm_circuit_breakers, llm_circuit_outcomes, query_embedding_cache, stage_worker_heartbeats`。必需项 `idempotency_keys/stage_worker_heartbeats/ingest_article_seq_state` 均存在。
- 新增列：`analysis_jobs(+recovery_attempts,last_recovery_at)`、`ingest_events(+source_seq)`、`llm_attempts(+reservation_id)`、`stage_cache(+avoided_tokens_est)`、`stage_cache_events(+worker_id,avoided_attempts,avoided_tokens,namespace)`；新增索引 20 个，0 删除。
- 二次 init：schema 签名、列集合、逐表行数与第一次完全一致（幂等）。

### 2.3 旧镜像兼容（本地既有 1.2.0 镜像，隔离副本，无网络/无端口）

使用 `docker run --rm --network none -v <隔离副本目录>:/data --entrypoint python <image> ...`，只挂载 `runs/wp10-…/docker/` 下的副本，不触碰生产容器/端口/卷。

- `news-v3-crawler:1.2.0`（镜像内旧代码 `SCHEMA_VERSION=13`）：
  - 对当前代码迁移后的 v14 副本执行 `news_crawler.init_db`：`rc=0`；
  - 读回 `pre_user_version=14, post_user_version=14, integrity=ok, articles=7601, outbox=219, outbox_statuses={pending:219}`；旧二进制未报错、未破坏新列/数据。
- `news-v3-insight:1.2.0`：
  - 对当前代码迁移后的 insight 副本执行 `app.db.init_db`：`rc=0`；
  - 读回 `pre/post user_version=2, integrity=ok, analyzed_articles=1029, users=3, article_embeddings=967`；旧镜像初始化后全表行数与迁移后一致。

### 2.4 回滚路径核对（仅隔离副本）

- 从备份重新复制到 `runs/wp10-…/rollback/`：两份 SHA-256 均等于备份 sha；`integrity=ok`；`user_version` 恢复为 13（news）/2（insight）；逐表行数等于迁移前；可被旧镜像直接读取（§2.3 已证旧镜像可读新库，回滚到旧备份更无兼容问题）。
- 推荐回滚路径（本轮**未**对生产执行）：
  1. 首选镜像回滚：停新写者 → 切回 `news-v3-crawler:1.2.0` / `news-v3-insight:1.2.0`（已验证旧镜像可读/初始化迁移后的 additive 新库）；
  2. 若必须回退数据：停写者（禁止直接覆盖活动 WAL 库）→ 用 `prod-recovery-20270101-014105` 备份副本恢复 → 校验 `integrity_check` 与关键行数（本副本已证：1029 analyzed / 967 embeddings / 3 users / 7601 articles / 219 outbox）→ 启动旧镜像。
- 本轮未执行生产切换、未重启任何生产容器、未改生产配置/数据库；旧镜像只做 DB init/count 冒烟，未启动旧镜像 HTTP 服务或跑完整查询。

---

## 3. WP9 真实隔离 API 契约 E2E

- 隔离 insight uvicorn（`NEWS_SOURCE_MODE=demo`、`STAGE_QUEUE_MODE=off`、`EMBEDDING_BACKEND=none`、`INSIGHT_MAX_BODY_BYTES=65536`、独立 DATA_DIR/临时 DB、随机 API key），另起隔离 crawler API（18603）+ live 模式 insight 代理（用于 admin sites）；通过 `seed_insight.py` 在临时 DB 创建 3 个合成账号（admin / user-a / user-b）。演示数据 5 篇合成文章由 `POST /v1/analyze?limit=5` 生成（`analyzed=5, mode=demo, llm_enabled=false`）。
- 逐项断言 434 项，433 通过，1 失败（F1）。`contract version = 2026-12-31.2`；在权威 fixture 目录执行 `node verify.mjs` 返回 `ALL CHECKS PASSED`（exit 0）。

### 3.1 登录 / 鉴权 / no-store / 错误信封

- `/health` 匿名 200 且仅返回轻量 5 字段（`status,version,llm_enabled,news_source_mode,auth_enabled`），无 llm_metrics/embedding/llm_kill_switch。
- `GET /v1/health/details`：匿名 401、普通用户 403（permission）、admin/服务 key 200 且含 `llm_metrics/embedding/llm_kill_switch`；全部 `Cache-Control: no-store`。
- 登录成功 200：data 含 `token/expires_at/user`，no-store；`GET /v1/auth/me` 200；`POST /v1/auth/logout` 后原 Bearer 再访问 401（会话撤销）。
- 401/403/404/409/422/400/429 均命中旧顶层 + additive `error{code,status,message,details,retryable,...}` 信封（无 `Retry-After` 时头与 body 均无）：
  - 未带凭据 401：`40101/unauthorized`，带 `WWW-Authenticate: Bearer`；
  - 普通用户访问 `/v1/admin/users`：`40301/permission`；
  - 不存在文章/清单/作业：`40401 article_not_found` / `40402 checklist_not_found` / `40403 job_not_found`；
  - 非申报类文章生成清单：`40902 checklist_not_applicable`；
  - 已失败作业 resume：`40903 job_not_resumable`；
  - 同 Idempotency-Key 不同 body（批删/作业/建用户/重置密码）：`40904 idempotency_key_conflict`；
  - 参数校验 422：`42201 validation_error`，`details` 仅 `loc/msg/type`，响应中不回显输入标记（`LEAKMARK` 不存在，WP10 M1 验证）；
  - 批量删除 101 条：422 `42203 batch_too_large`，`details={max_batch:100,requested:101}`；空数组 422 validation_error；
  - 管理员建用户弱密码：400 `40001 bad_request`；
  - 连续 30 次同 IP 登录失败后第 31 次：429 `42901/rate_limited`、`retryable=false`、无 `Retry-After`（与 `error-429-no-retry-after` 一致，测试放在最后避免锁定后续登录）。
- **F1（差异）**：`POST /v1/auth/login` 密码错误 401 的响应缺少 `WWW-Authenticate: Bearer` 头（`error-401.json` 期望该头；同一 401 由鉴权中间件返回时具备该头）。见 §5。

### 3.2 分页口径

- `GET /v1/articles`：total=5；limit=2 offset=0 → count=2、limit=2、offset=0、has_more=true、total_scope=exact、as_of(Z)、sort/undated_excluded 存在，列表行无 body/content；offset=4 → count=1、has_more=false；offset=10 → count=0、has_more=false。
- `GET /v1/me/favorites`（3 项收藏，limit=2）→ total=3,count=2,has_more=true,total_scope=exact,as_of；
- `GET /v1/me/history`（2 条，limit=1）→ total=2,count=1,has_more=true,total_scope=exact,as_of；
- `GET /v1/jobs`、`GET /v1/jobs?status=succeeded`、`GET /v1/admin/users`、`GET /v1/me/search-history` 均含统一 meta 字段（total/count/limit/offset/has_more/total_scope/as_of）；非法 `jobs?status=bogus` → 422 validation_error。

### 3.3 详情 additive 与历史单写

- `GET /v1/articles/{id}`（登录用户）：200；data 同时含旧 `body/body_html` 与 additive `content/raw_content/images`；`content==body`、`raw_content==body`、`images` 为 list；`article-detail.json` 中所有期望字段在真实响应中存在；no-store。
- 历史单写：首次 GET 后 `browse_history` 恰 1 行；等待 1.15s 再次 GET 仍 1 行且 `viewed_at` 变化；`?record_history=false` 200 且不写；匿名 GET 因鉴权配置返回 401 且不写；兼容 `POST /v1/me/history` 两次仅 1 行（upsert）；user-b 历史 total=0（隔离）；用户 A 首次收藏后详情 `is_favorite=true`。

### 3.4 收藏 / 批量删除

- 添加 3 条收藏成功，重复添加 `created=false`；添加不存在文章 404。
- 批删请求 `["id0","id1","not a valid id!!","id0"]` + Idempotency-Key：
  - 首次 200：`requested=4, unique=3, removed=2, not_removed=1, failed=0, favorite_total=1, idempotent_replay=false`；results 状态 `["removed","removed","invalid"]`、code `[null,null,"invalid_article_id"]`、retryable 全 false；恒等式与 meta `{favorite_total:1,count:3}` 成立；DB 收藏 1、审计 `favorite.batch_remove` 1 条；无 `Idempotent-Replayed`。
  - 同 key 同 body 重放 200：`Idempotent-Replayed: true`、`idempotent_replay=true`、results/计数/favorite_total 与首次完全一致；DB 收藏仍 1、审计仍 1（不重复业务/审计）。
  - 同 key 不同 body → 409 idempotency_key_conflict，无副作用。
  - 跨用户：user-b 收藏的 id3 被 user-a 批删 → 200 `already_absent/not_favorited, removed_count=0`，user-b 收藏仍在；user-b 使用与 user-a **相同 key** 的独立请求正常执行（不重放 user-a 响应，actor 作用域生效），user-b 收藏清空、user-a 不受影响。
  - 单条 DELETE 自然幂等（首次 removed true、再次 false）；删除未收藏 id 返回 200 removed=false。

### 3.5 搜索

- `q=项目申报&mode=keyword`：200；mode=keyword、semantic_status=not_requested、total_scope=exact、truncated=false、has_more/count/offset/total 存在；`count == sum(groups[].items)`；`embedding_coverage` 含 model/total/covered/missing/coverage/retryable/index_state/runtime_available；`semantic_candidates_truncated=false`。
- `mode=semantic`（隔离环境禁用嵌入，`EMBEDDING_BACKEND=none`）：200 可用结果，`semantic_status=fallback`、`fallback_reason="embedding_backend_disabled"`、`fallback_message` 非空、无 error envelope。此为契约枚举内的合法环境分支；fixture 的 `local_model_unavailable` 是另一原因码。
- 纯空白 q 返回 422；搜索历史列表 meta 统一。
- 未在 live 中触发 keyword/semantic 截断（5 篇文章规模不达候选上限；由仓库 `test_wp9_pagination.py`、`test_search_api.py` 等覆盖），也未跑真实语义命中（嵌入禁用，模型命中属 WP1/WP6 基准范围）。

### 3.6 Jobs

- `POST /v1/jobs`（Idempotency-Key，body `{type:"analyze",limit:1,force:false,concurrency:null}`）：202；data 含 id/status/progress/attempts/created_at/恢复对象字段（state/paused/reason_code/reason/retry_after/retry_after_seconds/next_action/resume_available/auto_resume* 等）；`idempotent_replay=false`、无 replay 头。
- 同 key 同 body 立即重放：202、`Idempotent-Replayed: true`、同 job id、`idempotent_replay=true`、不新建 job（DB 计数不变）。
- 同 key 不同 body：409 idempotency_key_conflict。
- 轮询至终态：`succeeded`；终态后同 key 再 POST：202、重放同一 id、不新建 job（满足“即使首个 job 已终态”）。
- 作业详情/列表恢复字段、status 过滤、非法 status 422、缺失 job 404 均验证。

### 3.7 管理员用户与幂等

- 建用户（不带密码，Idempotency-Key）：200，首次返回 `temporary_password`（≥8 位）与 id；DB users +1；`idempotency_keys.response_json` **不含**临时密码明文。
- 同 key 重放：200、`Idempotent-Replayed: true`、`temporary_password=null`、`temporary_password_redacted=true`、`temporary_password_only_once=true`、`replayed=true`、同 id、不新建用户。
- 同 key 改 body：409 conflict，无新用户。
- 重置密码（Idempotency-Key）：首次返回临时密码；重放返回 null/redacted/replayed 且 DB `password_hash` 与首次重置后一致（不二次重置/不改密）。
- 同 key 跨资源（换 user_id 调 reset-password）：409 idempotency_key_conflict，目标用户密码摘要不变、未返回临时密码；随后对原资源同 key 仍可正常重放（未被冲突覆盖）。
- 管理员用户列表分页 meta 统一；普通用户访问 403。

### 3.8 管理员站点代理（独立 crawler API + live insight）+ capabilities/readiness

- 隔离 crawler API（`NEWS_API_KEY`、`NEWS_REQUIRE_AUTH=1`、临时 `NEWS_CONFIG`/`NEWS_DB`/`NEWS_BACKUP_DIR`）+ insight live 模式（`NEWS_BASE_URL` 指向该 crawler API）：
  - `GET /v1/admin/sites` 无鉴权 401；初值 total=0。
  - `POST /v1/admin/sites`（Idempotency-Key 也带上）：201，返回站点；隔离 `sources.json` 写入该站点；`backups` 目录生成写前备份文件；响应不含接口源 headers。
  - `PATCH /v1/admin/sites/wp11-site` 改 category/enabled：200 且配置落盘（policy/false）。
  - 删除：200 且配置 sources 为空；再次删除 404 统一信封（`40400/not_found`）。
  - **残余差异（非 §8 重点幂等端点）**：重复 create 即使携带同一 Idempotency-Key 也不走幂等重放，而是转发上游“站点已存在”409（`code=40901, error.code="conflict"`，无 `Idempotent-Replayed`）。`app/main.py:1771/1791` 未接 Idempotency-Key；与 `wp9-backend-implementation-report.md §6` 记录的 residual 一致。
- capabilities：无 key 401、普通用户 403（需 service key）、service key 200；`data.service="news-insight"`、`ingest.schema_versions=[1]`、`payload_versions=[1,2]`、`ordering="outbox_seq"`、`max_body_bytes=65536`（与 `INSIGHT_MAX_BODY_BYTES` 一致）、`max_events_per_batch=100`。
- readiness：off 模式 503（50301，data.ready=false，reasons 含 stage_queue_mode_not_worker + worker_heartbeat_missing）；另起 worker 模式隔离 insight（进程内 worker 启动并写心跳）→ 200、ready=true、reasons=[]、stage_worker.ok=true/fresh_workers≥1。

### 3.9 与 wp9-contract-v2 expectations 对照差异

1. **F1（真实差异，1 项失败；wp9-backend 已修复，2027-01-01 03:31 复跑 434/434 关闭，见 §8）**：`error-401.json` 的 headers 约定 `WWW-Authenticate: Bearer`。中间件产生 401（无 token/无效 Bearer）带该头；`POST /v1/auth/login` 失败 401 不带（`www-authenticate: null`）。定位：`E:\news-insight\app\main.py` 登录处理器第 1062/1084/1101/1105/1115 行的 `wire.http_error(401, "用户名或密码错误", code="unauthorized", retryable=False)` 未传 headers；建议补充 `headers={"WWW-Authenticate": "Bearer"}` 或明确 fixture 仅约束鉴权中间件 401。契约机器码/业务码/retryable/数据结构均正确，客户端主要按 `error.code` 处理，属低风险契约一致性缺口。
2. **环境性差异（非缺陷）**：`mode=semantic` 的 `fallback_reason` 实测 `embedding_backend_disabled`（本隔离设置禁用嵌入）；fixture `search-semantic-fallback.json` 展示 `local_model_unavailable`；契约枚举两者皆允许。
3. **管理站点写无幂等缓存**（见 §3.8）：不属于契约 §8“重点端点”，但若期望“admin 站点写幂等”需另行实现/明确语义；当前重复请求为上游 409，不是静默重放。
4. **未通过公开 HTTP 直接构造的 fixture 场景**：`error-500` 内部异常、`409 checklist_locked`（需持有分析锁）、`429 too_many_jobs`、`503 db_busy/db_readonly/llm_paused`、`batch-delete-error-503` 整批回滚、`error-405` 等需故障注入/特定状态；本轮未 monkeypatch 服务端，改由仓库 `test_wp9_*` 定向回归覆盖（§4 全部通过）。`error-400-msg-priority` 仅校验了错误信封/机器码/业务码/retryable 结构，不要求相同中文展示文案（登录/弱密码等路由安全文案不同）。
5. 未在 live 中验证搜索截断（`total_scope=lower_bound`）与真实语义候选（5 篇文章 + 禁用嵌入）；由仓库测试覆盖。幂等 TTL 过期后重执行、审批性 24h 等待未在真实时间尺度验证（仓库测试用调整 expires_at 方式覆盖）。

---

## 4. 补充：仓库定向回归（作为 E2E 的交叉佐证）

命令（清代理后执行，完整日志在 `E:\news\.local\wp11-integration\logs\`）：

```powershell
# insight
Push-Location E:\news-insight
.\.venv\Scripts\python.exe -m pytest -q tests/test_wp2_seq.py tests/test_wp2_readiness.py tests/test_wp9_contract.py tests/test_wp9_error_envelope.py tests/test_wp9_batch_delete.py tests/test_wp9_idempotency.py tests/test_wp9_history_owner.py tests/test_wp9_pagination.py
Pop-Location
# crawler
Push-Location E:\news
.\.venv\Scripts\python.exe -m unittest regression.test_wp2_outbox_413 regression.test_wp2_dead_replay regression.test_wp2_scheduler_gate regression.test_wp2_api
Pop-Location
```

- insight：`87 passed in 58.29s`（日志 `insight_targeted_20270101-021425.log`）。
- crawler：`Ran 49 tests in 23.479s — OK`（日志 `news_targeted_20270101-021425.log`）。
- 说明：这两组为仓库既有/当前工作区测试，仅作为本轮真实 E2E 的补充证据；未修改任何测试/业务文件。

---

## 5. 差异/失败项定位与建议

| 编号 | 级别 | 现象 | 证据 | 定位/建议 |
|---|---|---|---|---|
| F1 | Should（契约一致性）→ 已关闭 | 登录失败 401 缺 `WWW-Authenticate: Bearer` | 初跑 WP9 results failure `login.wrong_password.www_authenticate_present`；复跑同项 PASS（header=Bearer）；`error-401.json` headers | `E:\news-insight\app\main.py:1062,1084,1101,1105,1115` `wire.http_error(401,...)` 未传 headers；中间件 401（`main.py:807-822`）有该头。补 headers 或明确 fixture 适用面；未擅自改业务代码。 |
| F2 | 残余（已知） | 管理站点写不接 Idempotency-Key，重复请求为上游 409 非重放 | WP9 `sites.create_duplicate_same_key.*` | `app/main.py:1771/1791`；与 WP9 后端报告 §6 residual 一致，非 §8 重点幂等端点；如需幂等需上游/代理层统一支持。 |
| F3 | 说明 | 语义回退原因码因环境为 `embedding_backend_disabled` | WP9 `search.semantic.fallback_reason` | 非缺陷；隔离禁用嵌入，契约枚举允许；模型可用性测试属 WP1/WP6。 |

其余 WP2、WP10 无失败项。WP9 除 F1 外 433 项检查全部通过（含 `verify.mjs` 全绿）。

---

## 6. 未验证项与残余风险汇总

1. **无真实付费 LLM / 真实嵌入**：所有 E2E 关闭 LLM 与嵌入（合成数据、无 key），未验证真实模型质量/成本/计费，只验证“llm_attempts=0/重放无新增计费记录”的隔离路径。
2. **故障注入类契约**：500 内部错误、409 锁、429 队列满、503 DB busy/readonly/LLM paused、batch 503 回滚等未在真实 uvicorn 进程中注入；由既有仓库测试覆盖。若需真实服务级故障演练，需允许在隔离进程注入/只读挂载等额外权限与时间。
3. **超大报文与网络极端**：未真实发送 5 MiB/8 MiB 级报文或制造超时/断连/5xx/429（仓库单测覆盖字节拆分/二分/租约续期矩阵）。本轮 413 使用 65,536 B 接收端上限 + 71,189 B 事件，真实走完 5 次请求二分链路。
4. **旧镜像仅 DB 冒烟**：1.2.0 镜像验证了 init_db + 计数 + integrity，未启动旧镜像 HTTP 端口/跑列表详情查询，也未做真实多容器 compose 回滚演练；生产回滚仍需按 WP10 计划由负责人授权窗口执行。
5. **WP2 API replay 实际写入**：默认 `NEWS_OUTBOX_REPLAY_API_ENABLED=0` 下仅验证 403 与 dry-run；实际 replay 用 CLI 验证。启用 API 写入属于生产门控事项。
6. **多 namespace / 多生产者并发**：本轮为单 namespace(`news`)单 outbox DB；namespace 隔离、并发同 seq 竞争等由仓库 `test_wp2_seq.py` 覆盖，未在真实多进程/多主机下复测。
7. **目标端通知/其他写端点幂等**：按 WP9 报告范围，`POST /v1/analyze`、admin sites、通知等未全面覆盖 Idempotency-Key；本轮没有扩大验证范围。
8. **未落仓库的新回归文件**：跨服务 E2E 驱动依赖两个仓库的 venv 绝对路径、回环端口与真实子进程，直接写入仓库测试容易在 CI/他机变脆；本轮按任务“脚本/日志放 `.local/wp11-integration/`”保留可复现脚本，未改业务/测试代码。若 lead 需要，可将其中纯契约段（例如 wp9 的 HTTP 断言）整理成无外部依赖的回归用例另行评审。

---

## 7. 约束遵守声明

- 未修改 `E:\news` 业务源码/测试/配置（本报告除外）；未修改 `E:\news-insight` 任何文件；未 commit/push/reset/clean。
- 未访问/写入 `E:\newsdocker\v3` 或生产配置/数据库/容器；未向生产端口 28000/28020/9080/9443/8000/8020 发请求；所有测试服务只在 127.0.0.1:18600–18603，结束已确认无监听残留。
- 源备份 `E:\newsdocker\backups\prod-recovery-20270101-014105` 只读；迁移、旧镜像挂载、回滚均仅使用 `.local\wp11-integration\runs\` 副本。
- 未输出/落盘 API key、临时口令、Token、生产正文、真实用户信息；测试数据均为合成。

---

## 8. 复跑记录（2027-01-01 03:31，F1 关闭确认）

- **触发**：lead 通知 F1 已由 wp9-backend 修复（`wire.http_error` 对所有 401 补齐 `WWW-Authenticate: Bearer` 并新增回归测试），要求仅复跑 WP9 隔离 API 契约 E2E 确认。
- **范围**：仅重跑 `wp9_api_e2e.py`（WP2/WP10 未重跑）；新建临时 DATA_DIR/临时 SQLite、随机 API key、回环端口 18600–18603、清代理、demo + 无 LLM + `EMBEDDING_BACKEND=none`；合成数据；未改业务代码/未触生产/未 commit/push。
- **命令**：

```powershell
$env:PYTHONUTF8 = "1"
E:\news\.venv\Scripts\python.exe E:\news\.local\wp11-integration\wp9_api_e2e.py
```

- **实际结果**：`passed=434 failed=0 total=434`（exit 0），**434/434 全部通过**；`failures=[]`；`ports=[18600,18601,18602,18603]`；完成时间 `2027-01-01 03:31:24 +08`。
- **证据路径**：`E:\news\.local\wp11-integration\runs\wp9-20270101-033100\results.json` 及同目录 `logs\`（4 个服务日志）。
- **F1 关闭实证**：
  - `login.wrong_password.www_authenticate_present`：PASS，`header="Bearer"`；
  - `login.wrong_password_401.machine_code`：PASS，`unauthorized`；
  - `errors.unauth.www_authenticate`：PASS，`Bearer`（鉴权中间件 401 保持）；
  - `contract.verify_mjs.exit`：PASS（0）；`readiness.off.status`=503、`readiness.worker.status`=200、`throttle.eventual_429`=429 等其余检查全部保持通过；
  - 代码核对：`E:\news-insight\app\wire.py:348-350` 在 `status == 401` 且尚无 `WWW-Authenticate` 时补 `Bearer`。
- **收尾**：复跑结束后 18600–18699 无残留监听。
- **残余**：F1 之外报告 §3.9/§5 记录的已知残余不变（admin sites 写不接 Idempotency-Key、semantic fallback_reason 的环境差异、故障注入类 fixture 由仓库测试覆盖、搜索截断/真实语义与真实 LLM 未在 live 覆盖）；本轮未发现新的差异。
