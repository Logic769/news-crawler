# WP2 crawler 侧独立审查报告

- 日期：2026-12-31
- 审查角色：WP2 crawler 侧独立审查子代理（fresh context，只读实现）
- 范围：`E:\news`（WP2 crawler 侧实现、测试、文档、部署白名单；只读审查，仅写本报告）
- 关联：tree `tree-3415291689184691` / tasks `wp2,wp2-crawler,wp2-readiness` / shared task `task-13`
- 依据：`docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（WP2/§4）、`docs/implementation-reports/wp2-seq-413-contract.md`、`wp2-crawler-implementation-report.md`、`system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`
- 结论：**FAIL（不通过）**。核心流程、全量门禁与绝大多数契约项实测通过，但存在 4 项 Must-fix（1 项 4xx 分类与契约/报告/README 不符，2 项能力协商 fail-open，1 项 readiness 路线锁存非原子导致双路风险）。
- 约束遵守：未修改任何源码/测试/其他文档；未 commit/push/reset/clean；未触碰生产 DB/容器/配置；未创建额外 subagent；未打印密钥或正文数据。工作区 `git status`/HEAD 在审查前后一致。

## 1. 审查范围与方法

1. 通读契约 §0–§13（含 v2 schema、seq 不可变、字节分批/413、4xx/replay、readiness 状态机、迁移与测试矩阵）。
2. 逐行审阅 WP2 关键实现：`analysis_contract.py`、`outbox.py`、`news_crawler.py`（v14 schema/迁移/drain CLI）、`scheduler.py`（门禁与锁存）、`news_api/app.py`/`models.py`/`settings.py`、`docker-compose.yml`、`docker/entrypoint.sh`。
3. 审阅新增 WP2 测试（`regression/test_wp2_outbox_413.py`、`test_wp2_dead_replay.py`、`test_wp2_api.py`、`test_wp2_scheduler_gate.py`、`wp2_test_helpers.py`）及既有 WP3/WP8 测试的相关改动。
4. 清除全部大小写代理变量后，使用 `E:\news\.venv` 实跑定向测试、全量 unittest、smoke、api_smoke、ruff、mypy。
5. 用仅写入临时目录/Heredoc 的独立脚本复现疑点（未修改仓库文件）：未单列 4xx、能力探测 501/非法响应、门禁锁存写入失败、非法 namespace dead 字段、真实 v13 形状库 ALTER 迁移、旧 v12 二进制读取 v14 库。

## 2. 逐项验收表

| 验收项 | 结果 | 说明 |
| --- | --- | --- |
| v2 事件 schema：批量信封 `schema_version=1`、v2 `payload_version=2` 且带 `outbox_seq`；v1 无 seq | 通过 | `analysis_contract.py:18-28,78-88`；`outbox.py:366-374`；T-413 与协商测试通过 |
| 能力协商 auto/v1/v2；404/405 回退 v1；401/403/5xx/非法响应 fail-closed；422 降级一次；缓存 | **部分失败** | 正常路径与 422 降级通过；但 501 与非法 200 能力响应按 v1 放行（M2/M3） |
| 同 seq 不可变：首次未发送可原地刷新；已尝试/已重放快照变化新 seq 并 supersede | 通过 | `outbox.py:464-548`；`test_tdead_09` 三场景通过；事件哈希/seq 实证一致 |
| 按真实 UTF-8 字节贪心分批、单事件 hard limit 本地 dead、不连带小事件 | 通过 | `outbox.py:1063-1080,1302-1345`；T-413-01/02/03/08/09 通过 |
| HTTP 413 二分：单条仍 413 才 dead；attempts 不重复；每请求前续租；子批独立落库 | 通过 | `outbox.py:1035-1060,1083-1194`；T-413-04/05/06/07 通过（租约测试仅计数调用，见 S5） |
| 4xx fixable/permanent/retryable 全表分类；409/422/200 逐条映射 | **失败** | 400/401/403/404/405/408/415/423/425/429/409/422/conflict 通过；402/406/410/418/451 等未单列 4xx 被错误 retry（M1） |
| dead 字段写入、delivered 清理、summary/list-dead 可观察、不含正文/标题/URL | 通过（一处边界缺陷） | 常规路径通过；`invalid_namespace` 边界 dead 缺 kind/dead_at 且不计数（S1） |
| replay：dry-run 只读、按 event_id、snapshot 校验、CAS 并发、幂等、conflict/too_large 再 dead | 通过（发送端） | `outbox.py:1500-1689`；T-DEAD-02..07 通过；接收端业务无重复效果依赖 insight 未验证 |
| readiness 门禁：切换前保留旧路线、ready 切换、切换后 fail-closed、禁止双路、周期 drain、本地阈值、gate=0 | **部分失败** | 正常门禁路径全部测试通过；锁存写入失败仍 drain、状态读取失败 fail-open（M4） |
| v14 迁移 additive、早退列/索引检查、历史 dead 回填、新库/老库一致 | 通过 | `news_crawler.py:1138-1281`；真实 v13 形状库 ALTER 独立实测通过（测试盲点见 S2） |
| 旧库/旧版本兼容 | 基本通过 | 旧 v12 二进制正常读取 v14 库保持 `user_version=14`；v13 旧二进制未在仓库中，未实测（见 §5） |
| API 端点鉴权、dry_run 始终可用、实际 replay 门控、输入校验、不泄露正文/密钥 | 通过 | `news_api/app.py:554-594`、`models.py:257-275`、`settings.py:41,72`；T-DEAD-11 通过 |
| 配置/compose/entrypoint/README/AGENTS 同步 | 部分 | 配置透传与测试通过；README 与实施报告对“未知 4xx fixable dead”的描述与实现不符（M1），且 README 写明 501 回退（M2） |
| 是否改写了无关既有测试/弱化断言 | 未发现（有核对限制） | `test_wp3_outbox.py` 401 预期改为 fixable dead 属契约要求；`test_wp3_migration.py`/`test_wp8_query_performance.py` 版本 13→14；`test_wp3_scheduler_ledger.py` 旧 drain 单测显式关闭门禁以保持原测试目的。上述 WP3/WP8 测试文件均为 git 未跟踪，无法用 `git diff` 对照原始断言（见 §5） |
| 敏感信息/生产触碰 | 通过 | 新测试仅用本地 127.0.0.1 mock 与临时 DB；未发现真实密钥/正文/URL 写入新增文件；默认开关保持关闭，未执行生产动作 |

## 3. Must-fix（阻断）

### M1. 未单列的 4xx 被错误归为 retryable，而不是契约要求的 fixable dead

- 位置：`outbox.py:41-43`、`outbox.py:913-932`。
- 证据：`FIXABLE_HTTP_STATUSES` 仅有 `{401,403,404,405,415,423}`；在 400/409/422/上述 fixable 之后，`outbox.py:924-932` 把**所有其余 4xx**（含 402/406/410/418/451 等）归为 `retry`，直到 `max_attempts` 才 `dead`。这与契约 §5.4 表格“423 Locked、其他 4xx → fixable，dead `http_<status>`”、README `README.md:204`“未知 4xx 为 fixable dead”以及实施报告 `wp2-crawler-implementation-report.md:51,104` 的声明直接矛盾。
- 独立复现：构造 mock 返回 HTTP 402，`drain_outbox` 后行状态为 `pending`、`last_error_code=http_402`、`last_error_kind=NULL`，summary `retried=1, dead=0`（应为 `dead/fixable`）。
- 测试盲点：`regression/test_wp2_dead_replay.py:467-524` 只覆盖 400/401/403/404/405/415/423/408/425/429/409/422，未包含未单列 4xx，因此全量测试未能暴露。
- 建议：在 `_apply_results` 中把 408/425/429 单独作为 retryable，其余未单列 4xx 全部 `dead` 且 `error_kind='fixable'`、`http_status=status`、`code=f'http_{status}'`；补充 402/406/410/418/451 子用例；无需改 README（改后与文档一致）。

### M2. 能力协商 auto 把 HTTP 501 当作旧接收端并静默降级 v1，不是 fail-closed

- 位置：`outbox.py:663-664`；文档同步处 `README.md:191`、实施报告偏差 #1。
- 证据：`if status in (404, 405, 501): return {"schema": "v1", ...}`。契约 §2.5 明确要求“网络错误/超时/**5xx**/非法响应 → 中止本轮（不 claim、不改行）”，501 属于 5xx。独立复现：capabilities 返回 501 时 auto 模式 `event_schema_used=v1` 且事件被投递（delivered=1），没有报错中止。
- 原因与冲突：既有 `regression/test_wp3_outbox.py` 的 mock Handler 只实现 `do_POST`（`test_wp3_outbox.py:38-74`），`BaseHTTPRequestHandler` 对未知 GET 自动返回 501，因此实现以放行 501 来避免旧测试失败；但这是测试桩行为，不是契约允许的旧接收端信号（真实旧接收端按契约返回 404/405）。
- 风险：网关/代理/错误路由返回 501 时，auto 会静默发送无 `outbox_seq` 的 v1 事件，丢失 WP2 的顺序契约且无告警。
- 建议：仅把 404/405（以及契约允许的 200 无 ingest 字段）视为旧接收端；所有 5xx（含 501）中止本轮并记录 `capability_probe_http_<status>`，不 claim/dead；同步在旧 mock 中补 `do_GET` 对未知路径返回 404/405，保留并强化既有断言。若负责人书面接受 501 兼容偏差，应同步修订契约并降级为 Should——按现行契约判 Must。

### M3. 能力协商 auto 对 200 但结构非法的 payload_versions 仍按 v1 放行（非法响应未中止）

- 位置：`outbox.py:680-690`。
- 证据：解析 200 JSON 后，只要 `ingest` 是 dict，`payload_versions` 非列表（如字符串 `"2"`）、缺字段、或 `ingest={}` 都走到 `outbox.py:690` 返回 `schema=v1`。契约 §2.5 要求“200 但无该字段（旧接收端）→ v1；非法响应 → 中止本轮”。独立复现三种响应：`payload_versions='2'`、`payload_versions=[]`、`ingest={}` 均 `event_schema_used=v1` 且成功投递。
- 说明：`payload_versions` 为合法列表但不含 2（如 `[1]`）可合理视为仅支持 v1 的旧接收端并回退 v1；但字段类型错误/缺失等结构非法属于“非法响应”，应 fail-closed。另 `outbox.py:680-684` 对 200 非预期 JSON 结构（无 `ingest`）回退 v1 符合契约“200 但无该字段”，但建议对 `data` 存在却非 dict/对象明显畸形的情况返回 `capability_invalid_response`。
- 建议：仅在 `ingest` 缺失（按旧端）或 `payload_versions` 为 list[int]（bool 排除）且不含 2 时回退 v1；类型错误/缺失 `payload_versions` 但 `ingest` 已声明新协议时返回 `capability_invalid_response` 并中止，不 claim、不 dead；补对应测试。

### M4. readiness 路线锁存写入失败后仍执行 drain；状态读取失败也会默认 route_active=0，存在双路风险

- 位置：`scheduler.py:771-821`（`_persist_outbox_gate_state` 捕获异常后仅记录日志并吞掉）、`scheduler.py:852-866`（ready 分支未检查持久化结果即 `_run_outbox_cycle`）、`scheduler.py:912-925`（周期 drain 同样忽略持久化失败）、`scheduler.py:743-758`（`_read_outbox_route_state` 遇 `sqlite3.Error` 返回 `route_active=0`）。
- 独立复现：ready 门禁下将 `_connect_ledger` 替换为只读连接（模拟锁存写入失败，实际日志 `attempt to write a readonly database`），调用 `_post_crawl_analysis_route` 后 `_run_outbox_cycle` 仍被调用 1 次、`scheduler_state` 无 `route_active=1` 记录。
- 后果：事件可在路线锁存未落盘时被 drain/delivered；下个周期若门禁失败，代码读到 `route_active=0` 会按“切换前”走 legacy trigger，而此前事件已投递，形成“已 drain + legacy 分析”双路/重复分析风险，违反契约 §6.3“ready=true：先将 outbox_route_active=1 持久化，再执行 _run_outbox_cycle”和“禁止双路”。`scheduler.py:743-758` 在锁存已为 1 但 DB 读失败时同样默认 0，也属 fail-open。
- 建议：让 `_persist_outbox_gate_state` 显式返回成功/失败或抛错；ready 分支必须先确认 `route_active=1` 已提交成功才可 drain，否则不得 drain（且不得回落会导致双路的路线）；周期 drain 同理。`_read_outbox_route_state` 读失败时按 fail-closed 处理（无法证明 route_active=0 时不得触发 legacy；可中止本周期 drain 并记录 `outbox_local_unavailable`/`route_state_unavailable`）。增加锁存写入失败与读取失败的门禁测试。

## 4. Should-fix / 非阻断建议

### S1. `invalid_namespace` 本地 dead 路径遗漏 dead 可观察字段与 summary 计数

- 位置：`outbox.py:421-430`、`outbox.py:267-272`。
- 证据：该分支直接 `_mark_event(conn, seq, owner, "dead", now=now, error_code="invalid_namespace")`，未传 `error_kind='permanent'`、`dead_at=now`、`payload_bytes`、`last_error_summary`，也未调用 `_note_dead`。独立复现（手动把 outbox 行 namespace 改为非法值）：行 `status=dead`、`last_error_code=invalid_namespace`，但 `last_error_kind=NULL`、`dead_at=NULL`、`last_http_status=NULL`，summary `dead_by_kind` 全 0、`dead_by_code={}`。
- 影响：正常情况下 namespace 在写入时已校验，只有手工/损坏库可触发；但违反“所有 dead 统一写字段、summary 正确计数”的契约不变量。
- 建议：复用 `_apply_outcomes`/统一 dead 写入 helper，设置 permanent、dead_at、payload_bytes（可用本地编码字节）并 `_note_dead`。

### S2. v14 迁移测试未覆盖真实 ALTER 加列路径

- 位置：`regression/test_wp2_outbox_413.py:430-473`。
- 证据：测试先由 `init_db` 建出 v14 新表（已含全部新列），再仅 `DROP INDEX idx_article_outbox_dead`、置 `user_version=13`；因此 `news_crawler.py:1259-1276` 的 ALTER 分支从未执行。`regression/test_wp3_migration.py:27-63` 虽构造 v12 库，但直接 DROP 了 `article_outbox`/`scheduler_state`，由 `SCHEMA_SQL` 新建，同样未测旧表的 ALTER。
- 独立验证：我另行构造了不含 7+3 新列、仅含旧列的 v13 形状 `article_outbox`/`scheduler_state` 表并置 `user_version=13`，`init_db` 后成功补齐 7 个 outbox 列、3 个 scheduler 列、`idx_article_outbox_dead` 索引、保留 `scheduler_state` 旧行并置 14；实现本身正确。
- 建议：把该真实旧表 fixture 固化为回归测试，防止以后早退条件/ALTER 列表不同步。

### S3. `--replay-dead --event-id ...` 默认随后 drain 不是事件级限定，会顺带发送其它到期 pending

- 位置：`news_crawler.py:5809-5842`、`outbox.py:1692-1743`。
- 证据：CLI requeue 指定 dead 行后默认调用普通 `drain_outbox`，其 claim 条件是全部到期 pending（`ORDER BY seq LIMIT batch_size`），若库里存在其它到期 pending 事件会一起发送，而非仅重放的目标事件；契约 T-DEAD-03 的“仅 D1 被 requeue/drain；其余不变”只有在其它 pending 被人工置为未到期时成立（现有测试 `test_wp2_dead_replay.py:219-222,251-261` 正是这样构造的）。
- 影响：不算数据错误（其它到期事件本就该被正常发送），但与“定向 replay 最小范围”语义存在歧义，输出 `drain` 汇总也无法区分目标事件与其他事件。
- 建议：在文档/测试明确“drain 为普通 drain”，或给 replay 增加只 drain 指定 event_id 的限定（例如 `--requeue-only` 提示/新增 `--drain-event-id`），并补一条存在其它到期 pending 的回归用例。

### S4. `_run_outbox_cycle` 忽略 `args.insight_api_key` 覆盖，仅使用环境变量

- 位置：`scheduler.py:466-477` vs `scheduler.py:663-667`、`scheduler.py:1213-1214`。
- 证据：门禁 `_fetch_readiness` 使用 `args.insight_api_key`，但 drain 通过 `DrainConfig.from_env(insight_url=...)` 只覆盖 URL，API key 仍从 `INSIGHT_API_KEY` 环境变量读取。若运维通过 CLI `--insight-api-key`（而非 env）传入，门禁能认证而 drain 可能缺 key → 401 fixable dead。compose 正常路径通过 env 传入，故不阻断本次；建议把 `api_key=getattr(args, "insight_api_key", "") or None` 一并传给 `DrainConfig.from_env`。

### S5. 测试深度/覆盖补充建议

- `regression/test_wp2_scheduler_gate.py` 未覆盖锁存写入失败/状态读取失败场景（对应 M4）。
- `regression/test_wp2_outbox_413.py` 未覆盖 405、200-without-ingest、以及 payload_versions 类型错误等能力响应（对应 M2/M3）。
- `test_t413_05` 通过 mock `_renew_leases` 调用次数验证续租，未断言 `lease_until` 实际被延长或二分期间 reaper 不会回收；建议补 DB 断言。
- 旧 WP3/WP8 测试文件为未跟踪状态，无法用 git diff 证明“仅改预期、不改断言”；建议后续纳入版本基线或在报告中给出原始/修改对照。

## 5. 实际测试命令与结果

环境：工作目录 `E:\news`；解释器 `E:\news\.venv\Scripts\python.exe`；每条命令前清空 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY/http_proxy/https_proxy/all_proxy/no_proxy`。

| 命令 | 实际结果 |
| --- | --- |
| `python -X utf8 -m unittest regression.test_wp2_outbox_413 regression.test_wp2_dead_replay regression.test_wp2_api regression.test_wp2_scheduler_gate -v` | **Ran 38 tests in 30.057s — OK**，exit 0 |
| `python -B -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | **Ran 645 tests in 70.221s — OK (skipped=1)**，exit 0（与实施报告数量一致） |
| `python -B -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| `python -B -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0（内部故障注入日志为预期） |
| `python -m ruff check --no-cache .` | `All checks passed!`，exit 0 |
| `python -m mypy --no-incremental --cache-dir <TEMP>` | `Success: no issues found in 86 source files`，exit 0 |

独立复现/探针（临时目录 + Heredoc，未写仓库）：

| 探针 | 结果 |
| --- | --- |
| HTTP 402 分类 | `pending / http_402 / retried=1 / dead=0 / kind=None`（应为 dead/fixable）→ 证实 M1 |
| capabilities HTTP 501（auto） | `event_schema_used=v1 / delivered=1 / errors=[]` → 证实 M2 |
| capabilities 200 且 `payload_versions` 为字符串 `"2"`、`[]`、缺失（auto） | 均为 `event_schema_used=v1 / delivered=1` → 证实 M3（非法类型/缺失应中止） |
| ready 门禁 + 只读连接使锁存写入失败 | 日志 `写入 outbox 门禁状态失败 ... attempt to write a readonly database`，`drain_calls=1`，`outbox_route_active` 无记录 → 证实 M4 |
| 非法 namespace 本地 dead | `status=dead, last_error_code=invalid_namespace, last_error_kind=None, dead_at=None`，`dead_by_kind` 全 0 → 证实 S1 |
| 真实 v13 形状旧表 ALTER 迁移 | `user_version=14`、7+3 新列齐全、`idx_article_outbox_dead` 存在、`scheduler_state` 旧行保留 → 实现通过（S2 测试缺口） |
| 旧 v12（HEAD）二进制 `init_db` 打开正常 v14 库 | `user_version` 保持 14、文章行保留、outbox 31 列未被破坏 → 正常态兼容通过（注：若人为制造 `content_hash` 缺口，旧 v12 会按其旧逻辑重跑迁移并写回 `user_version=12`；v14 新增列/表不丢失，这是旧二进制既有行为） |

## 6. 未验证 / 依赖 insight 与后续工作项

1. **insight 端契约未在本仓验证**：`GET /v1/ingest/capabilities`、`GET /v1/ingest/readiness` 的真实实现、v2 `outbox_seq` 状态机（`ingest_article_seq_state`、`source_seq`、duplicate/superseded/conflict）、`event_id_payload_conflict`、WP3 `stage_worker_heartbeats` 与投影进度；本仓全部用本地 mock 覆盖，无法证明真实接收端行为。
2. **replay 不重复业务效果**：发送端已验证同 event_id/seq/content_hash 重发、duplicate 响应映射 delivered、CAS 与无额外请求；但 T-DEAD-04 要求的 `analysis_article_inputs`/`analysis_stage_runs`/`analysis_runs`/`llm_attempts` 行数与计费不变属于 insight 侧断言，未在本仓验证，生产启用 replay 前必须在隔离 insight 上补测（T-E2E-01/02/03 同理）。
3. **生产迁移/回滚**：未在真实生产 DB 或容器执行迁移/回滚；v13 旧二进制不在仓库中（`HEAD` 为 v12），无法直接实测 v13 二进制读取 v14 库，仅静态核对早退条件、实测真实 v13 形状 ALTER 与旧 v12 正常读取。未构建 Docker 镜像/未做 compose 运行态验证，仅核对白名单与 parser/env 测试。
4. **保留策略**：契约 §7 明确仅提案；T-RET-01 未实现、未测试（符合“不执行生产”的约束，后续 WP10/负责人批准后另行实现）。
5. **既有测试改动核对限制**：`regression/test_wp3_*.py`、`test_wp8_query_performance.py`、`test_wp10_security.py` 等为 git 未跟踪文件（来自前序未提交工作），本审查无法用 `git diff` 独立验证实施报告所列“仅 401 预期/版本号/门禁开关”改动是否唯一；已逐行审阅相关断言，当前文件中未见弱化断言。
6. 其余残余风险（契约 §12 已列）：v1 回退丢失 seq 顺序、多生产者共享 namespace 的 seq 碰撞、6 MiB 单事件上限、生产 219 条历史 pending 切换前对账与成本确认、`OUTBOX_DRAIN_READINESS_GATE=0` 逃生口失去 fail-closed、API replay 防滥用等，均需负责人批准/后续验收，不在本次代码审查中视为通过。

## 7. 最终结论

**FAIL（不通过，存在 4 项 Must-fix）**。

- 通过面：v2 schema/outbox_seq、同 seq 不可变、真实 UTF-8 字节分批、hard limit、413 二分（attempts/续租/子批独立落库/单条 dead 不连带）、常规 4xx 与逐条 conflict/rejected 映射、dead 可观察与脱敏、replay dry-run/定向/CAS/快照校验/幂等（发送端）、v14 additive 迁移与旧库读取、API 鉴权与 replay 门控、compose/entrypoint 白名单，以及全量 645 项测试 + smoke + api_smoke + ruff + mypy 均通过。
- 阻断面：M1 未单列 4xx 被错误重试；M2 能力探测 501 静默降级 v1；M3 能力探测非法 200 payload_versions 未 fail-closed；M4 readiness 锁存写入失败仍 drain/状态读取失败默认未切换，可能造成双路或重复分析。
- 修复并独立复测 M1–M4（含补齐对应回归测试）后，可重新评估 PASS；在此之前不建议启用 `OUTBOX_DRAIN_ENABLED` 或生产 replay。

---

## 8. 复审（2026-12-31，第二轮：M1–M4 + Should 整改核验）

### 8.1 复审范围与方法

- 阅读 `wp2-crawler-implementation-report.md` 追加 §7（整改清单与测试声明），逐一核对 `outbox.py`、`scheduler.py`、`news_crawler.py`、README/AGENTS 与既有/新增测试。
- 清空全部大小写代理变量后，使用 `E:\news\.venv` 独立实跑：WP2 定向 4 个测试文件、全量 regression unittest、smoke、api_smoke、ruff、mypy；并用临时目录/Heredoc 探针复测原 M1–M4、S1 与并发锁存边界（未写仓库文件）。
- 工作区 `git status`/HEAD 在复审前后一致；仅修改本审查报告，未改代码/测试/生产，未 commit/push。

### 8.2 原 Must-fix 关闭核对

| 原项 | 状态 | 核对证据 |
| --- | --- | --- |
| M1 未单列 4xx 分类 | **已关闭** | `outbox.py:988-1009`：400→permanent；408/425/429→retryable；409/422 单独处理；其余所有 `400<=status<500`（413 由 `_send_batch` 先行处理）→ `dead/fixable http_<status>`。独立探针 402/418/451 均为 `dead/fixable/retried=0/dead=1`；`test_wp2_dead_replay.py:547-570` 已覆盖 402/406/410/411/418/451。 |
| M2 能力探测 501 静默降级 | **已关闭** | `outbox.py:710-720`：仅 404/405 回退 v1；401/403→`capability_auth_failed`；其他非 200（含 500/501/502/503）→`capability_probe_http_<status>` 中止。独立探针 501→`errors=[capability_probe_http_501]`、事件保持 pending/attempts=0/delivered=0；405→v1 正常投递。`test_wp2_outbox_413.py:345-381` 覆盖 500/501/502/503/401/403/405；旧 mock 已补 `do_GET` 404（`test_wp3_outbox.py:42-48`），未放宽生产 fail-closed。 |
| M3 畸形 200 capabilities | **已关闭** | `outbox.py:721-765`：非 JSON/非 dict/`data` 非对象/`ingest` 非对象或 `{}`/`payload_versions` 缺失、空、非 list、含非 int 或 bool → `capability_invalid_response` 中止；合法 list[int] 含 2→v2，不含 2→v1；无 `ingest` 字段→旧端 v1。独立探针 4 种畸形均 `capability_invalid_response/claimed=0/delivered=0/attempts=0`；`test_wp2_outbox_413.py:383-437` 覆盖 9 种畸形与 `[1]`/`[1,3]`/无 ingest 回退。 |
| M4 锁存写入失败仍 drain / 读失败默认 0 | **原失败场景已关闭** | `scheduler.py:781-862`：`BEGIN IMMEDIATE` + UPSERT + commit + 回读校验，返回 bool；`scheduler.py:908-928` ready 必须锁存成功才 drain；`scheduler.py:875-887`、`944-953`、`972-984` 状态不可读/不可用 fail-closed 不 drain 不 legacy；周期路径 `scheduler.py:967-1030` 同门禁。独立探针只读连接模拟锁存写失败：`drain=0, trigger=0`（上一轮为 `drain=1`）。`RouteLatchFailClosedTests` 覆盖写失败、读失败保留锁存、锁存先于 drain、args API key 透传。 |

### 8.3 Should-fix 抽查

| 项 | 状态 | 证据 |
| --- | --- | --- |
| S1 `invalid_namespace` dead 字段/summary | **已关闭** | `outbox.py:420-476` 补齐 permanent/dead_at/payload_bytes/error_summary 并 `_note_dead`；`test_wp2_dead_replay.py:157-176` 断言 dead_by_kind/code 与字段；独立探针确认。 |
| S2 真实 v13 ALTER 迁移测试 | **已关闭** | `test_wp2_outbox_413.py:574-710` 构造仅含旧列的 article_outbox/scheduler_state 旧表并置 `user_version=13`，验证 7+3 列、4 个索引、历史 dead 回填、旧行保留；通过。 |
| S3 replay 默认 drain 范围 | **已关闭** | `news_crawler.py:5843` 输出 `drain_scope: all_due_pending`；README:202/AGENTS:648 明确“普通 drain，只重放目标用 --requeue-only”；`test_wp2_dead_replay.py:465-520` 覆盖 dead+其它到期 pending 一并 delivered。 |
| S4 `args.insight_api_key` 透传 | **已关闭** | `scheduler.py:470-473` 传入 `api_key`；`test_wp2_scheduler_gate.py:593-606` 验证 CLI key 覆盖 env。 |
| S5 测试深度 | **已关闭** | `test_t413_05`（`test_wp2_outbox_413.py:126-175`）每次 POST 前查 DB 断言 `lease_until` 实际被续期；405/畸形 capabilities/锁存失败/并发场景均新增测试。 |

### 8.4 复审新发现 Must-fix（剩余 1 项）

#### M5. 并发场景下“陈旧 route_active=0”可覆盖已落盘的锁存 1，随后触发 legacy 造成双路

- 位置：`scheduler.py:806-812`（`_persist_outbox_gate_state` 在调用方传入 `route_active` 非 None 时直接采用该值，未与事务内读到的 `existing` 取单调或保留 1）；`scheduler.py:929-936`（not-ready 分支用先前读取的 `route_active` 写库）；周期路径 `scheduler.py:1018-1025` 同理；`scheduler.py:945-959` 的“触发前再读一次”发生在这笔可能回退锁存的写入之后。
- 独立复现（临时脚本）：DB 初始 `route_active=0`；当本路径（not-ready）在 `check_outbox_readiness` 期间模拟另一调度路径成功执行 `_persist_outbox_gate_state(... ready=True, route_active=1)` 完成锁存后，本路径继续执行 not-ready 写入 `route_active=0` 覆盖锁存，随后重读得到 0 并调用 `trigger_analysis`：结果 `drain_calls=0, trigger_calls=1, route_active=0`（而另一路径此前已锁存 1 并会/已经 drain）。
- 影响：单实例顺序路径不会触发；但存在重叠的调度决策路径时（如 daemon 周期 drain 与手动 `--once` 重叠、或多 scheduler 实例），只要两路径门禁结果在窗口内不一致（例如 A 已 ready 锁存并 drain 出 dead 使 B 的 recent_dead 阈值失败，或 readiness 瞬时翻转），就会把已生效的 `outbox_route_active=1` 回退为 0，并在 B 的 not-ready 分支触发 legacy，而 A 侧事件已投递 → 双路/重复分析计费，违反契约 §6.3“切换完成后不回退锁存、禁止双路”。新增的并发测试 `test_wp2_scheduler_gate.py:527-591` 中 not-ready 线程在 ready 锁存并进入 drain 之后才启动，读到的是 1，因此未覆盖“先读 0、后写入”的丢失更新交错。
- 建议：锁存改为单调（monotonic）：`_persist_outbox_gate_state` 在 `existing` 为 1 时永不写 0（`effective_active = 1 if existing_active == 1 else requested`），或 not-ready 持久化一律传 `route_active=None` 以保留既有锁存列（该函数已支持 `None` 语义）；触发 legacy 前的重读应基于这一不会回退的锁存。补充 stale-read 并发测试：B 读到 0 后在 gate check 期间由 A 锁存 1，断言 B 不把锁存写回 0、不调用 `trigger_analysis`。
- 分级说明：按“禁止双路/锁存原子性”的 P0 验收语义判 **Must**；若负责人书面接受“仅允许单 scheduler 进程且禁止与 `--once`/周期路径并发”的部署约束并记录豁免，可降级为 Should。

### 8.5 复审实际测试命令与结果

环境：`E:\news`；解释器 `E:\news\.venv\Scripts\python.exe`；每条命令前清空全部大小写代理变量。

| 命令 | 实际结果 |
| --- | --- |
| `python -B -X utf8 -m unittest regression.test_wp2_outbox_413 regression.test_wp2_dead_replay regression.test_wp2_api regression.test_wp2_scheduler_gate -v` | **Ran 47 tests in 17.152s — OK**，exit 0 |
| `python -B -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | **Ran 654 tests in 104.858s — OK (skipped=1)**，exit 0（与实施报告 654 项一致） |
| `python -B -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| `python -B -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| `python -m ruff check --no-cache .` | `All checks passed!`，exit 0 |
| `python -m mypy --no-incremental --cache-dir <TEMP>` | `Success: no issues found in 86 source files`，exit 0 |

独立探针结果：402/418/451 → `dead/fixable/retried=0`；501 → `capability_probe_http_501/pending/attempts=0/delivered=0`；405 → v1 delivered；4 种畸形 200 → `capability_invalid_response/claimed=0/delivered=0`；只读连接锁存写失败 → `drain=0, trigger=0`；invalid_namespace → permanent/dead_at/payload_bytes 齐全且 summary 计数为 1；并发 stale-read 探针 → `drain=0, trigger=1, route_active=0`（M5 复现）。

### 8.6 复审未验证/延续项

- 原 §6 的 insight 依赖项全部延续：capabilities/readiness 真实实现、v2 seq 状态机、T-DEAD-04 接收端业务副作用不变、T-E2E-01..03、WP3 worker 心跳与投影；本仓仍仅 mock 验证。
- 生产迁移/回滚、Docker 运行态、保留策略 T-RET-01、既有 WP3/WP8 未跟踪测试的基线 diff 限制延续，未变化。

### 8.7 复审结论

**FAIL（原 M1–M4 与 S1–S5 均已关闭；仅剩 1 项 Must-fix：M5 并发锁存丢失更新/双路风险）**。

- 原审查的 4 项 Must 与 5 项 Should 已逐项修复并有对应测试，WP2 定向 47 项、全量 654 项、smoke、api_smoke、ruff、mypy 全部通过。
- 唯一阻断面为 M5：`_persist_outbox_gate_state` 会把调用方先前读到的 0 写回，覆盖另一路径已提交的 1，并可能继续触发 legacy。修复成本很小（锁存单调/not-ready 传 `None` + 并发 stale-read 测试）；修复后重跑定向 + 全量门禁即可判 PASS。
- 若负责人确认部署严格单 scheduler 实例且不与 `--once`/周期路径并发并书面豁免，则 M5 可降级为 Should，其余全部通过。

---

## 9. 复审（2026-12-31，第三轮：M5 修复核验与最终结论）

### 9.1 复审范围与方法

- 阅读实施报告新增 M5 整改行（`wp2-crawler-implementation-report.md:137`），核对 `scheduler.py` 锁存与路线选择实现、`regression/test_wp2_scheduler_gate.py` 新增测试与文档。
- 清空全部大小写代理变量后，使用 `E:\news\.venv` 独立实跑 WP2 定向 4 文件、全量 regression unittest、smoke、api_smoke、ruff、mypy。
- 用临时脚本独立复现上一轮的 stale-read 交错（execute 与 periodic 两条路径）及直接单调写回测试；未写仓库文件。
- 仅修改本审查报告；未改代码/测试/生产，未 commit/push。

### 9.2 M5 关闭核对

| 检查点 | 状态 | 证据 |
| --- | --- | --- |
| 锁存单调 0→1，永不 1→0 | **已关闭** | `scheduler.py:806-813`：`BEGIN IMMEDIATE` 内读取 `existing_active`，`effective_active = 1 if (existing_active == 1 or requested_active == 1) else 0`；即使调用方传入旧读值 0 或 `None`，已提交的 1 也不会被覆盖。 |
| not-ready / gate_disabled 不再写回陈旧值 | **已关闭** | `scheduler.py:894-900`（gate_disabled execute）、`scheduler.py:932-938`（not-ready execute）、`scheduler.py:990-996`（gate_disabled periodic）、`scheduler.py:1022-1028`（not-ready periodic）均传 `route_active=None` 保留既有列。 |
| legacy 前重读锁存 | **已关闭** | `scheduler.py:950-956` 在写入之后重读，读到 1 或不可读即跳过 legacy；实测 execute 路径在另一路径锁存 1 后输出 `outbox route state changed/unavailable before legacy trigger; fail-closed: skip legacy trigger`，不调用 `trigger_analysis`。 |
| 新增测试覆盖 | **通过** | `test_route_latch_is_monotonic_never_1_to_0`（`test_wp2_scheduler_gate.py:593-631`）覆盖 1 后传 0/None 不回退；`test_m5_stale_read_interleave_execute_and_periodic_no_writeback_no_legacy`（`:633-698`）分别覆盖 execute 与 periodic 在 `check_outbox_readiness` 期间另一路径锁存 1 的交错，断言不 drain、不 legacy、最终 `route_active=1`、gate `route_active=1`、pending 保持 pending/attempts=0。 |
| 独立探针复现 | **通过** | 复现上一轮相同脚本：execute 交错结果 `drain=0 trigger=0 route_active=1 row_status=pending attempts=0`；periodic 交错结果 `drain=0 trigger=0 route_active=1 row_status=pending attempts=0`（上一轮为 `trigger=1, route_active=0`）。直接写回探针：先锁存 1 后分别传 `route_active=0` 与 `None`，最终 `route_active` 均保持 1。 |

### 9.3 无新回归检查

- 未发现 M5 修复引入的新回归：ready 路径仍先锁存 1 再 drain；写失败/读失败 fail-closed 逻辑保持不变；gate_disabled 逃生口与旧测试预期一致（初始 route_active=0 保持 0，drain 正常）；单调锁存语义符合契约“切换完成后不回退锁存”。
- 既有测试预期未变弱；`test_tready_12`、锁存写失败/读失败、ready/not-ready 并发等原测试全部通过。

### 9.4 第三轮实际测试命令与结果

环境：`E:\news`；解释器 `E:\news\.venv\Scripts\python.exe`；每条命令前清空全部大小写代理变量。

| 命令 | 实际结果 |
| --- | --- |
| `python -B -X utf8 -m unittest regression.test_wp2_outbox_413 regression.test_wp2_dead_replay regression.test_wp2_api regression.test_wp2_scheduler_gate -v` | **Ran 49 tests in 17.405s — OK**，exit 0（含两项新增 M5 测试） |
| `python -B -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | **Ran 656 tests in 43.562s — OK (skipped=1)**，exit 0（与实施报告 656 项一致） |
| `python -B -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| `python -B -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| `python -m ruff check --no-cache .` | `All checks passed!`，exit 0 |
| `python -m mypy --no-incremental --cache-dir <TEMP>` | `Success: no issues found in 86 source files`，exit 0 |

### 9.5 剩余项（均非阻断）

1. **依赖 insight 侧验收**（延续 §6/§8.6）：真实 `GET /v1/ingest/capabilities`、`GET /v1/ingest/readiness`、v2 `outbox_seq` 状态机与 duplicate/superseded/conflict、T-DEAD-04 接收端业务副作用断言（`analysis_article_inputs`/`analysis_stage_runs`/`analysis_runs`/`llm_attempts` 不变）、T-RDY-01..09、T-SEQ-01..13、T-E2E-01..03、WP3 worker 心跳/投影。本仓仍仅本地 mock，生产启用前必须在隔离 insight 完成验收。
2. **生产迁移/回滚与运行态**：未在生产 DB/容器执行 v14 迁移或回滚；v13 旧二进制不在仓库（HEAD 为 v12），未实测 v13 二进制读取 v14 库；未构建镜像/未做 compose 运行态验证。生产启用 `OUTBOX_DRAIN_ENABLED`/`NEWS_OUTBOX_REPLAY_API_ENABLED` 仍需负责人批准并先备份。
3. **保留策略 T-RET-01**：契约 §7 仅提案，未实现/未测试，后续由负责人批准后另行实施。
4. **既有测试基线限制**：`regression/test_wp3_*.py`、`test_wp8_query_performance.py` 等为未跟踪文件，无法用 `git diff` 独立比对最初断言；当前已逐项审阅相关断言，未发现弱化。
5. **低优先级既有注意点（不阻断）**：`OUTBOX_DRAIN_READINESS_GATE=0` 逃生口仍允许显式 legacy + drain 双路（契约明示的应急行为）；能力探测缓存 TTL 内强制 v2 可能复用先前 v1 缓存（≤300s）；dead 列表/replay 未按当前 namespace 过滤（契约假设单 namespace 单 outbox 库）；多生产者共享 namespace 的 seq 碰撞与 6 MiB 单事件上限等契约 §12 残余风险仍然适用。

### 9.6 最终结论（覆盖 §7/§8 结论）

**PASS（通过，无剩余 Must-fix）**。

- 原始 4 项 Must（M1–M4）、复审新增 M5 与 5 项 Should（S1–S5）均已关闭，并有独立探针与回归测试佐证；未发现新回归。
- 第三轮门禁：WP2 定向 49 项、全量 656 项（skipped=1）、smoke、api_smoke、ruff、mypy 全部通过。
- 放行范围仅限 crawler 侧代码与本地/隔离验证；依赖 insight 的真实契约/E2E 验收、生产迁移与启用开关仍须按 §9.5 与交接计划另行审批，不因本次 PASS 而自动授权生产动作。
