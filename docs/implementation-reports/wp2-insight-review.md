# WP2 insight 侧独立审查报告

- 日期：2026-12-31（Asia/Shanghai）
- 审查角色：WP2 insight 侧独立审查子代理（fresh context，只读实现，只写本报告）
- Timeline：tree tree-3415291689184691；tasks wp2,wp2-insight,wp2-readiness,wp2-e2e；shared task task-18
- 范围：E:\news-insight WP2 insight 侧实现与测试（app/ingest.py、app/readiness.py、app/main.py、app/db.py、app/settings.py、tests/test_wp2_seq.py、tests/test_wp2_readiness.py 等），并只读核对 E:\news crawler 侧协商/门禁契约与 E:\news 文档；未修改任何源码/测试/生产。
- 依据：E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md（全局规则、WP2、§4）、E:\news\docs\implementation-reports\wp2-seq-413-contract.md（§2.5、§3、§5-§6、§8.2、§10.1）、wp2-insight-implementation-report.md、wp2-crawler-implementation-report.md、system-ux-baseline.md、wp0-open-issues-2026-12-31.md。
- 约束遵守：只写本报告；未改代码/测试/生产配置/DB；未 commit/push/reset/clean/stash；未创建额外 subagent；未打印密钥/正文/用户信息；git status 已跟踪修改仍为 33 个，与审查前一致。

> **复审更新（2026-12-31 18:43–18:52 +08，§8）：实现方已整改 M1 与 S1–S6，独立复验通过；最终结论更新为 PASS，详见 §8。以下 §1–§7 保留首次审查记录。**

- **首次审查结论（已由 §8 复审更新）：FAIL（不通过）**。核心状态机、事务/并发与门禁测试均实测通过，全量门禁 966 passed + ruff/mypy/yaml 通过；但发现 **1 项 Must-fix**：更高 seq 接受“曾完成并投影过的旧内容”时，所需阶段全部复用成功且无队列项，ingest 不触发投影、worker 也无阶段可领取，导致已接受代际永远不投影、analyzed_articles 停留旧内容且 analysis_state='refreshing'，readiness 最终报 projection_stalled。另有 6 项 Should（含 event_id 重放短路先于校验、复活/复用阶段 run 归属、readiness WAL sidecar/文档、投影检查全表扫描、v1 带 seq 的引导缺口、测试盲点）。

## 1. 审查范围与方法

1. 通读交接计划全局规则/WP2/§4、WP2 契约（重点 §2.5、§3、§5-§6、§8.2、§10.1）、两份 WP2 实施报告、WP0 基线与开放问题。
2. 逐段审阅 insight 实现：
   - app/ingest.py：事件校验（v1/v2、outbox_seq、hash/input_parts）、ingest_article_seq_state 状态机、event_id 幂等/冲突、source_seq 持久化、v1 旧顺序与 v2 水位保护、滚动升级引导、ensure_stages 复用/复活、ingest_batch 事务边界与提交/回滚。
   - app/readiness.py：capabilities、6 项 readiness 检查、只读连接/事务快照、DB 异常 503 形状、reason 码、阈值读取。
   - app/main.py：/v1/ingest/articles、/v1/ingest/capabilities、/v1/ingest/readiness 路由与鉴权、ASGI body limit 中间件、错误/统一信封、413 形状。
   - app/db.py：ingest_events.source_seq、ingest_article_seq_state、stage_worker_heartbeats、索引、_TABLE_ADDED_COLUMNS、_backfill_ingest_seq_state、只读 _missing_schema。
   - app/settings.py、docker-compose.yml、.env.example：新增 8 个配置键与跨字段校验。
3. 审阅新增测试 tests/test_wp2_seq.py（T-SEQ-01..13、T-413-10、迁移回填）与 tests/test_wp2_readiness.py（T-RDY-01..09 + 2 附加），以及相关既有 test_wp3_ingest.py、test_wp3_migration.py、test_wp10_security.py。
4. 只读核对 crawler 侧 E:\news\outbox.py（capabilities 探测、payload v1/v2、conflict 映射）与 E:\news\scheduler.py（readiness 请求/解析/门禁），确认两端字段、鉴权头、状态码与 reason 对齐。
5. 独立运行定向测试、全量 pytest、ruff、mypy、YAML lint（全部在 Python 进程内 pop 大小写代理变量）。
6. 用仅写入系统临时目录的独立探针脚本（未写仓库文件）验证：并发同/不同 seq 事务性、event_id 重放短路边界、v1 带 seq、A→B→A 内容回退、readiness 缺表/损坏/空库/只读副作用；并临时启动 127.0.0.1 隔离 insight 服务（临时 DATA_DIR，测完已停止并清理）让 crawler 客户端代码实测协商与 readiness 响应。

## 2. 逐项验收表

| 验收项 | 结果 | 证据/说明 |
| --- | --- | --- |
| v2 outbox_seq 校验：必填、非 bool 正整数、上限、与 seq 别名冲突；非法 → rejected/invalid_outbox_seq | 通过 | app/ingest.py:64-65,359-398,1674-1679；T-SEQ-11 参数化通过 |
| v2 接受并持久化 source_seq、水位行、响应 outbox_seq、counts | 通过 | app/ingest.py:1573-1587,643-673,1921-1936；T-SEQ-01 通过 |
| 旧 seq 迟到 → superseded/superseded_by_higher_outbox_seq，不改输入/stage/水位 | 通过 | app/ingest.py:1700-1710；T-SEQ-02 通过 |
| 先低后高：旧事件 superseded、旧 queued stage 退役、水位推进 | 通过 | app/ingest.py:1845-1877；T-SEQ-03 通过 |
| 同 seq 同内容：同 event_id 重放既有状态；不同 event_id → duplicate/duplicate_seq_generation，不建新 stage | 通过 | app/ingest.py:1654-1660,1711-1730；T-SEQ-04 通过 |
| 同 seq 不同内容 → conflict/outbox_seq_content_conflict，不覆盖输入/analyzed/stage/水位，落 conflict 行 | 通过 | app/ingest.py:1731-1737,1573-1587（advance_seq=False）；T-SEQ-05 逐行断言不变通过；并发探针亦通过 |
| conflict 后更高 seq 新内容可继续、水位=高 seq | 通过 | app/ingest.py:1691-1931；T-SEQ-06 通过 |
| 更高 seq 接受“曾完成并投影过的旧内容”（A→B→A 回退）最终可投影 | **失败（M1）** | app/ingest.py:844-858,909-933,1865-1931；独立探针：stages_created=0/reused=7、queued=0、analyzed 停留 B、analysis_state=refreshing、readiness pending=1→projection_stalled |
| 同 event_id 不同负载 → conflict/event_id_payload_conflict，不覆盖 | 部分通过（正常差异内容/seq 通过；校验顺序缺陷见 S1） | app/ingest.py:607-631,1635-1653；T-SEQ-07 通过；独立探针显示同 event_id 篡改正文/错 namespace/错 source 被当作重放 accepted |
| 同秒 hash 反序以 seq 为准，两种到达顺序收敛 | 通过 | app/ingest.py:1691-1737；T-SEQ-08 通过（断言偏宽见 S6） |
| 批内乱序 + 重放（[seq2,seq1,seq2]）收敛、DB 与 counts 一致 | 通过 | T-SEQ-09 通过 |
| source/namespace 隔离；source mismatch rejected | 通过 | T-SEQ-10 通过；_latest_generation_event/_get_seq_state 均带 namespace 条件 |
| v1 旧客户端兼容（无 seq、updated_at+hash tie-break、不建水位） | 通过 | app/ingest.py:1013-1082,1779-1785；T-SEQ-12、既有 test_wp3_ingest 通过；v1 带 seq 细节见 S5 |
| 已有 v2 水位时 v1：更旧 superseded、同秒同内容 duplicate、同秒不同内容 superseded、更新可接收但不改水位 | 通过 | app/ingest.py:1032-1052；T-SEQ-12 通过 |
| 滚动升级引导：v2 更旧 → superseded 无水位；同时间同内容 → duplicate 建水位；否则新代际建水位 | 通过 | app/ingest.py:1738-1778；T-SEQ-13 通过；v1 带 seq 行不进入 legacy 引导见 S5 |
| 水位推进与事件落库同一事务；并发请求推进水位安全 | 通过 | app/ingest.py:1535-1537,1987-1992（BEGIN IMMEDIATE + commit/rollback）；独立并发探针 5+5 轮全部收敛；冲突不部分写入 |
| 413 与 MAX_BODY_BYTES/INSIGHT_MAX_BODY_BYTES 一致；边界不 413、超限 413、非法 JSON 422 | 通过 | app/ingest.py:44-61、app/main.py:75-145,643-646,1592-1608；T-413-10 通过；413 信封 {"code":41301,"msg":"请求体过大","data":null} 实测一致 |
| 统一错误信封/旧结构兼容；/health 语义未改 | 通过 | app/main.py:2371-2409,2413、app/wire.py:76-155；readiness 503 显式信封被 wire 保留；既有 test_wire/test_api 全量通过 |
| 旧库 additive 迁移（inspect source_seq/2 新表/3 新索引）幂等、不损坏旧行 | 通过 | app/db.py:417-459,735-742,797-847,929-1039,1078-1132；迁移测试 + 全量通过；只读早期回填边界见 S5/§4 |
| capabilities 结构与鉴权（_require_service、401/403/200、字段精确） | 通过 | app/main.py:737-748,1634-1639、app/readiness.py:39-50；T-RDY-01 通过；隔离 HTTP 探针确认 crawler outbox._probe_capabilities 识别为 v2、401 映射 capability_auth_failed |
| 与 crawler 协商/门禁契约一致（data.ingest.payload_versions、data.ready/reasons/checks.ingest、X-API-Key） | 通过 | E:\news\outbox.py:677-765、E:\news\scheduler.py:576-683；隔离 HTTP 实测 v2/503 解析正常 |
| readiness 6 项检查、reason 码、200/503 形状、排查字段 | 通过 | app/readiness.py:273-521；T-RDY-02..08 通过；公式与契约 §6.2 一致 |
| readiness DB 异常/缺表/损坏库不 500、不泄露内部信息 | 通过 | app/readiness.py:510-511；独立探针：缺 analysis_stage_runs/ingest_events/analysis_jobs 表、损坏/空文件、缺失文件均 503；缺心跳表 → 503 worker_heartbeat_missing；响应仅数字/时间/枚举 |
| readiness 只读安全 | 通过（有文档偏差 S3） | mode=ro+query_only+BEGIN+rollback；主 DB sha256 未变；但打开 WAL 库会新建 -shm/-wal sidecar，与 docstring “never creates files/WAL” 不符 |
| 隐私/敏感信息：新增端点与响应不含密钥、路径、正文、标题、hostname/pid | 通过 | app/readiness.py:39-50,113-174,442-508；T-RDY-01 断言；探针未见泄漏 |
| 既有 WP3/WP1 行为未破坏 | 部分（M1 + S2） | 既有 966 项测试全通过；A→B→A 场景暴露投影与 run 归属缺陷 |
| 测试覆盖 T-SEQ/T-RDY | 覆盖主矩阵，有盲点 | T-SEQ-01..13、T-413-10、T-RDY-01..09 均在；盲点见 S6 |
| 独立门禁 | 通过 | 定向 88 passed；全量 966 passed；ruff/mypy/yaml 通过（见 §5） |
| 是否触碰生产/commit | 未触碰 | 仅本地临时 DB/127.0.0.1 隔离服务 + 系统临时目录，测后停止/清理；未 commit/push/reset/clean |

## 3. Must-fix（阻断）

### M1. 更高 seq 回退到“曾完成并投影过的旧内容”时，已接受代际永远不被投影（A→B→A）

- 位置：
  - E:\news-insight\app\ingest.py:1865-1931：seq > max 的 accepted 路径只做 _upsert_article_input / _supersede_old_events / _retire_old_stages / ensure_stages 后落事件、推进水位，**不触发 project_generation**；有 analyzed_articles 行时把 analysis_state 置为 refreshing（:1896-1908）。
  - E:\news-insight\app\ingest.py:844-858 与 :909-933：ensure_stages 发现同 stage_key 的 succeeded 行直接复用（仅更新 analysis_version），或将已 skipped/superseded 行复活为 queued；复用路径不产生任何新 queued stage。
  - E:\news-insight\app\stage_worker.py:187-267,620,655：全仓唯一调用 project_generation/on_generation_ready 的位置是 worker 完成某个 stage 之后；app/reconcile.py 的补投只重新 ingest_batch，同样只复用已完成阶段，不调用投影。
- 独立复现（临时 DB，手动完成阶段并投影；脚本未写入仓库）：
  1. seq=1 内容 A accepted → 7 个阶段完成并 project_generation 成功（analyzed_articles=A）。
  2. seq=2 内容 B accepted → 7 个阶段完成并投影成功（analyzed_articles=B，complete）。
  3. seq=3 内容 A 再次 accepted（合法既有水位推进）：结果 accepted、run=3、stages_created=0、stages_reused=7、queued stages=0；A 的 7 个阶段均保持 succeeded（analysis_run_id=1）。
  4. analyzed_articles 仍为 B 的 content_hash，且 analysis_state='refreshing'；无任何 queued/running 阶段可供 worker 领取，因此不会触发投影。
  5. readiness：checks.projection = {ok: true, pending: 1, last_progress_at: <B 的 analyzed_at>}；把 analyzed_at 拨到 600 秒前（模拟停滞）并注入健康心跳后，readiness 返回 503，reason 含 projection_stalled（再叠加 worker_heartbeat_missing 取决于心跳）。若不拨动，180 秒后同样进入 projection_stalled。
- 影响：seq > max 的合法更新（源站纠错、回滚到上一版本、内容在相邻版本间往复）一旦回到已成功分析过的内容，系统对外展示的仍是旧版本 B 的分析/投影，analysis_state 永久停在 refreshing；新代际永远不投影，readiness 最终 fail-closed 阻止 scheduler drain；reconcile 重投同内容也只会再次命中阶段复用，无法自愈。这直接违背 WP2 “seq 更大接受并推进水位”的端到端语义与 readiness “投影有进展”门禁的恢复路径。
- 原因：实现依赖“ingest 创建 queued stage → worker 完成时触发投影”这一单一路径；当某代际在 ingest 完成时所需阶段已全部处于终态（复用/复活前已 succeeded）时，没有代码在该事务内完成投影或安排一次投影。
- 建议：
  1. 在 ingest_batch 的 accepted/duplicate（尤其 advance_seq=True 与 status='accepted'）路径、ensure_stages 之后，检查当前代际 6 个必需阶段是否已全部 succeeded/skipped(非遗弃)；若已满足且 analyzed_articles 不满足，则在**同一事务内**调用 project_generation(... commit=False)（或写入一个明确的投影待办/事件由 worker 幂等消费）；至少保证 stages_created==0 的接受代际一定被投影。
  2. 复核复活分支（:844-881）与复用分支（:909-933）的 analysis_run_id 归属：复活/复用行应更新到当前代际 run，或至少避免把当前 run 在无阶段时标记 succeeded（见 S2）。
  3. 补回归测试：A→B(完整投影)→A（seq 1/2/3）在 v2 下 analyzed_articles 回到 A、analysis_state in (complete, degraded)、readiness 200；同理覆盖 v1 更新时间戳回到旧内容、以及同一内容多次往复；同时断言无新建 queued stage 时仍被投影、不重复调用 LLM（阶段结果复用）。
  4. 修复后复跑本报告 §5 全部门禁并重新独立复审。

## 4. Should-fix（非阻断，但建议合并前/紧随修复）

### S1. event_id 重放短路先于校验：篡改正文/错误 namespace/source 被当作重放 accepted（无覆盖，但绕过校验与拒绝语义）

- 位置：E:\news-insight\app\ingest.py:1623-1660（查 ingest_events 命中即进入重放/冲突判定）、app/ingest.py:607-631（_existing_payload_conflict 只比较 article_id/content_hash/hash_version 与原始 outbox_seq，不重算 hash、不比较 namespace/source/input_parts）、app/ingest.py:309-456（_validate_event 被跳过）。
- 独立探针（以已 accepted 的 v2 事件 e-base/seq=1 为基线）：
  - 同 event_id + 篡改 article.content/raw_content（仍填原 content_hash）→ HTTP 200、status=accepted（replayed），未走 hash_mismatch/input_parts_mismatch 校验。
  - 同 event_id + namespace="other-ns" → 200 accepted（应为 namespace_mismatch）；同 event_id + source="evil" → 200 accepted（应为 source_mismatch）。
  - 同 event_id + outbox_seq="abc" → 返回 conflict/event_id_payload_conflict，而非 rejected/invalid_outbox_seq。
  - 同 event_id 换 outbox_seq=99 → conflict/event_id_payload_conflict（符合预期）；上述探针后水位仍=1、输入/阶段/analyzed 未变（确认**没有错误覆盖**）。
  - 以 ingest_batch(..., namespace="other") 重放同一 event_id 会返回另一 namespace 已存事件的 accepted（ingest_events.event_id 为全局主键，跨 namespace 未检查；生产单 namespace 部署下影响低）。
- 建议：先执行 _validate_event（或至少重算 hash/校验 source/namespace/outbox_seq 与 input_parts）再做 event_id 查重；_existing_payload_conflict 补充 namespace、重算后的完整快照摘要比较；对非法 outbox_seq 保持 rejected/invalid_outbox_seq 语义。补对应回归测试。

### S2. 阶段复活/复用沿用旧 analysis_run_id：run 账本与已接受事件指向的 run 不一致

- 位置：app/ingest.py:844-881（superseded_skip 复活为 queued 时未更新 analysis_run_id）、:909-933（复用插入新行使用传入 analysis_run_id）；app/stage_queue.py:449-488（refresh_run_status 把无阶段 queued run 直接标 succeeded）、:303-388（_refresh_run_status 可覆盖 cancelled 状态）。
- 独立探针（A queued 未完成 → B accepted → A 再次 accepted）：e3 accepted 的 analysis_run_id=3，但 A 的 7 个复活 queued 阶段仍为 analysis_run_id=1；此时 analysis_runs 中 run 1=cancelled、run 2=cancelled、run 3=succeeded（无任何阶段）。后续 worker 领取 A 阶段时按 analysis_run_id=1 记进度并刷新 run 1（可能把 cancelled 改回 running/succeeded），run 3 始终空成功。
- 影响：/v1/runs/作业进度与排队统计失真；不影响 worker 领取阶段本身（领取按 stage 状态），阶段完成后投影仍可发生（与 M1 不同）。若未来按 run 状态做恢复/门禁会误判。
- 建议：复活/复用阶段时把 analysis_run_id 更新为当前代际 run；refresh_run_status 对“仍有 queued 阶段归属其他 run”或“已进入终态 cancelled 的 run”增加保护；补 A→B→A（阶段未完成）回归断言 run/stage 归属。

### S3. readiness “严格只读、不创建文件/WAL” 的声明与实际不符；WAL 库在只读目录可能失败

- 位置：app/readiness.py:1-5 docstring（“opens the SQLite DB strictly read-only ... never creates files/WAL”）、:53-62（mode=ro）。
- 独立探针：对已 wal_checkpoint(TRUNCATE) 并关闭的健康 WAL 库，collect_readiness 返回 200/ready；主库文件 sha256 前后相同，但目录文件由 ['insight.db'] 变为 ['insight.db','insight.db-shm','insight.db-wal']（SQLite 只读打开 WAL 库需要创建/访问共享内存与 WAL sidecar）。
- 影响：主数据无写入；但在“DB 目录只读挂载”的部署形态下，readiness 可能因无法创建 sidecar 返回 503 db_unavailable（或需 immutable=1 等权衡）。当前生产目录可写，非 Must。
- 建议：修正 docstring/实施报告“never creates files/WAL”的措辞；明确 readiness 要求 DB 目录可写（与现有 WAL 读连接一致）或在只读挂载形态采用显式支持的方案并测试；补一条断言 sidecar 行为/只读目录行为的测试。

### S4. readiness 投影检查每次全量读取 ingest_events 与 6 阶段表到 Python，规模化后可能拖慢门禁

- 位置：app/readiness.py:177-270：_compute_projection 每次执行 SELECT ... FROM ingest_events WHERE status IN ('accepted','duplicate')（全表过滤，无 status 索引）、再拉取全部 6 类 analysis_stage_runs 行与全部 analyzed_articles 行，在 Python 中分组；collect_readiness 每次门禁请求都会调用。
- 影响：正确性当前无问题（测试/探针一致）；scheduler 每周期探测 + 生产 ingest_events 只增不删（保留策略未实现），数据量大时 CPU/内存/延迟上升，可能反过来影响 readiness 超时（门禁 fail-closed）。
- 建议：改为 SQL 侧聚合/分页或按 analysis_version 过滤的索引查询（可评估 ingest_events(status, namespace, article_id) 与已有 idx_stage_runs_generation 的命中），或缓存最近结果并用短 TTL；在 5k+ 合成数据上测 readiness 延迟与内存。

### S5. v1 携带 outbox_seq/seq 时仍持久化 source_seq，且不进入 legacy 滚动引导；与实施报告表述不符

- 位置：app/ingest.py:377-398（payload_version=1 解析别名 seq 赋给 source_seq）、:1555-1572（写入 ingest_events.source_seq）、:973-991（_latest_legacy_generation_event 过滤 source_seq IS NULL）、:1738-1742（引导查询）。
- 报告不符：wp2-insight-implementation-report.md:43 写“v1 ... source_seq 为 NULL、不建/不改水位”。
- 独立探针：payload_version=1 且带 outbox_seq=5 的事件 accepted，ingest_events.source_seq=5、水位表 0 行；随后 v2 seq=2（更旧时间戳）到达时因不满足 source_seq IS NULL 而未触发 superseded_by_newer_legacy_event，被 accepted 并建水位=2。
- 风险边界：真实旧 crawler 的 v1 负载不带 seq（E:\news\outbox.py:365-373），新 crawler v1 回退也不带，reconcile.build_reconcile_event 的 payload_version=PAYLOAD_VERSION=1 也不带；仅手工/既有测试 tests/test_wp3_ingest.py:1073-1105 构造了 v1+outbox_seq。因此生产旧客户端不受影响，但与报告/契约“legacy（source_seq IS NULL）”分类存在不一致。
- 建议：v1 仅在内存中保留 seq 用于旧 tie-break、落库 source_seq=NULL（或将带 seq 的 v1 行纳入 legacy 滚动引导/明确文档边界）；同步修正报告与补测试。

### S6. 测试覆盖盲点

- tests/test_wp2_seq.py:514 与既有 tests/test_wp3_ingest.py:1100 对“第二种顺序”的状态断言为 in ("accepted","superseded")，未固定期望（seq2 先到应 superseded、seq1 先到后 seq2 应 accepted），回归敏感度不足。
- 缺并发测试：两份连接/线程同时推进同文章水位（不同 seq 与同 seq 冲突）。本次独立探针各 5 轮通过，但未固化。
- 缺 A→B→A 回退用例（导致 M1 未被发现）与复活阶段 run 归属断言（S2）。
- 缺 event_id 重放携带非法负载（错 namespace/source/篡改正文/非法 outbox_seq）用例（S1）。
- readiness 测试仅 monkeypatch _connect_readonly 失败（tests/test_wp2_readiness.py:721-747），未覆盖缺表/损坏库/空库/复制的只读目录 WAL sidecar；本次探针验证当前缺表/损坏库确实返回 503，但建议固化。
- 缺 readiness 投影大表性能/延迟基线（S4）与 v1+seq 引导用例（S5）。
- 建议上述用例全部补为回归，特别在 M1 修复后覆盖“复用全部阶段但仍投影”和“重复回退不重复计费”。

## 5. 实际测试命令与结果（独立实跑）

工作目录 E:\news-insight，解释器 E:\news-insight\.venv\Scripts\python.exe（Python 3.14）。所有 pytest 均在 Python 进程内执行 os.environ.pop(k)（k.lower() in ('http_proxy','https_proxy','all_proxy','no_proxy')）清代理变量后通过 pytest.main([...]) 运行；使用 -p no:cacheprovider 避免写缓存。

| 命令 | 实际结果 |
| --- | --- |
| pytest tests/test_wp2_seq.py tests/test_wp2_readiness.py tests/test_wp3_ingest.py tests/test_wp3_migration.py tests/test_wp10_security.py -q（清代理） | **88 passed in 20.16s**（exit 0） |
| pytest -q（全量，清代理） | **966 passed in 199.88s (0:03:19)**（exit 0） |
| ruff.exe check . | All checks passed!（exit 0） |
| mypy.exe --no-incremental | Success: no issues found in 78 source files（exit 0） |
| python tools/yaml_lint.py | all 2 YAML files parsed（exit 0） |

独立探针与隔离 HTTP 检查（均使用系统临时目录/临时 DB 或 127.0.0.1 临时端口；未写仓库源码/测试/生产）：
- 并发：10 轮（5 轮 seq10/seq11 并发 + 5 轮同 seq5 不同内容并发），使用独立 sqlite3 连接 + busy_timeout=3000：不同 seq 全部收敛水位=11、仅 seq11 accepted（先 seq10 后 seq11 时旧事件 superseded）、旧阶段 skipped/新阶段 queued；同 seq 冲突每轮恰一 accepted 一 conflict，输入/阶段仅含胜者内容。未出现部分写入/锁错误。
- 状态机 A→B→A 回退探针：见 M1（stages_created=0、queued=0、analyzed 停留 B、analysis_state=refreshing、pending=1→projection_stalled）。
- event_id 重放探针：见 S1（5 种负载均无状态副作用；tampered/namespace/source 被误判重放；invalid_outbox_seq 归 conflict）。
- v1+outbox_seq 探针：见 S5。
- readiness 异常探针：健康 DB 200（ready=true）；缺 stage_worker_heartbeats → 503 worker_heartbeat_missing；缺 analysis_stage_runs/ingest_events/analysis_jobs 表 → 503 db_unavailable 且 checks.ingest.db=false；损坏文件/空文件/缺失文件 → 503 db_unavailable；garbage 心跳 → 503 worker_heartbeat_stale（不 500）；健康 WAL 库主文件 sha256 前后一致，但新建 -shm/-wal（见 S3）。
- 隔离 HTTP 契约探针：临时启动 uvicorn app.main:app --host 127.0.0.1 --port 28099（临时 DATA_DIR，INSIGHT_REQUIRE_AUTH=1、STAGE_QUEUE_MODE=off，测完已停进程并清理临时目录）：
  - 用 E:\news\.venv 的 outbox._probe_capabilities（正确 key）→ schema=v2, http_status=200；无 key/错误 key → capability_auth_failed, 401；_resolve_event_schema auto/v2 → v2。
  - 用 scheduler._fetch_readiness（正确 key）→ ready=false, http_status=503, reasons=['stage_queue_mode_not_worker','worker_heartbeat_missing'], payload_versions=[1,2]；无 key → readiness_auth_failed, 401。证明两端字段/路径/鉴权/503 形状对齐。

## 6. 未验证项 / 依赖与边界

- **真实跨服务全链路 E2E 未执行**：未运行 T-E2E-01（save→outbox→真实 drain→ingest→真实 stage worker→projection→API/搜索）、T-E2E-02（413→修复→replay）、T-E2E-03（回滚演练）。本报告仅做了单机隔离 HTTP capabilities/readiness 契约探针与直接函数级状态机/投影探针。
- **WP3 worker 心跳写入未实现**：本包只建 stage_worker_heartbeats 表与只读查询，stage_worker.py 未写心跳；STAGE_QUEUE_MODE=worker 下真实 readiness 必为 worker_heartbeat_missing，测试均用手工心跳行。真实 worker 启动/退出/崩溃心跳行为依赖 WP3，未验证。
- **真实 stage worker 进程完成阶段后的投影/run 状态联动**未在本报告运行（仅直接调用 ensure_stages/project_generation 模拟完成状态）；M1 的修复需在真实 worker 路径复验。
- **生产迁移/备份/回滚**：未在副本或生产执行任何迁移；旧库迁移仅在测试与临时库验证（init_db 幂等、DROP 列/表/索引后重建）。只读部署（文件只读 ACL）下 readiness/WAL 行为未实测。
- **旧 crawler 真实旧二进制 v1 负载**仅由既有测试/静态核对覆盖（新 crawler v1 回退不带 seq；旧 crawler 不在本仓库历史可执行产物中）。
- **crawler 侧实现与测试**：由 crawler 审查子代理负责；本报告只读核对协商/映射/门禁字段，未重跑 E:\news regression/全量门禁。
- **生产状态与 219 pending 对账**：未连接生产；切换前 WP1 只读对账、legacy 活跃 job 清理与负责人审批仍未完成，不在本审查范围。

## 7. 最终结论

- **判定：FAIL（不通过）**。
- 阻断项：M1（更高 seq 回退到已成功分析过的旧内容时无任何投影触发，已接受代际永久停留未投影/旧投影，readiness 最终 projection_stalled；同时暴露阶段 run 归属问题 S2）。
- 非阻断建议：S1（event_id 重放先于校验/负载比较不全，无覆盖但需修补）、S2（复活/复用阶段 run 归属）、S3（readiness WAL sidecar 与“零写”声明不一致）、S4（投影检查全量扫描的可扩展性）、S5（v1 带 seq 的持久化/引导与报告不符）、S6（测试盲点）。
- 通过项：v2 outbox_seq 校验/状态机（接受、duplicate、superseded、conflict 不污染、乱序/同秒 hash 反序、批内乱序/重放）、v1 兼容与水位保护、事务原子性与并发、413/body limit/统一信封、additive 迁移/幂等回填、capabilities 结构与鉴权及两端协商、readiness 6 项/503 形状/鉴权/DB 异常不 500/隐私脱敏、既有 966 项测试与 ruff/mypy/yaml 门禁。
- 建议下一步：优先修复 M1（在 ingest_batch 阶段终态/复用完成后于同一事务投影，并修正复活/复用阶段 analysis_run_id），同步处理 S1/S2；补 A→B→A、并发、重放非法负载、缺表/损坏库与 WAL 行为回归测试；修复后重跑全部门禁并独立复审再放行。

## 8. 复审（2026-12-31 18:43–18:52 +08，整改后独立复验）

- 复审对象：实现方整改后的 WP2 insight 侧代码与测试（见 E:/news/docs/implementation-reports/wp2-insight-implementation-report.md §12）。
- 复审范围：
  - app/ingest.py：先 _validate_event 后 event_id 幂等/负载冲突（:1705-1772）、_existing_payload_conflict 比较 namespace/article_id/content_hash/hash_version/v2 seq（:607-621）、_persisted_source_seq 仅 v2 写列（:624-629,1611）、_project_if_ready 同事务投影（:1662-1702, 调用点 :1814,1862,2017）、ensure_stages 复用/复活/未完成行更新 analysis_run_id（:848-881）、_generation_required_stages_ready（:995-1031）。
  - app/readiness.py：WAL 只读 docstring 更新（:1-13,60-65）、_compute_projection SQL CTE + 无 JSON1 回退（:188-298）。
  - app/db.py：新增 idx_ingest_events_status_generation、idx_analyzed_analyzed_at（:743-745）。
  - tests/test_wp2_seq.py 新增 M1/S1/S2/S5/S6 与重复路径用例（:1059-1424+）；tests/test_wp2_readiness.py 新增 S3/S4/S6 用例（:783-960）；tests/test_wp3_ingest.py 收紧同秒断言。
  - 未修改任何代码/测试/生产配置/DB；未 commit/push/reset/clean。
- 独立门禁（E:/news-insight/.venv，Python 进程内清大小写代理变量）：
  - 定向 5 文件（test_wp2_seq/test_wp2_readiness/test_wp3_ingest/test_wp3_migration/test_wp10_security）：**97 passed in 21.56s**（exit 0）。
  - 全量 pytest：**975 passed in 181.80s (0:03:01)**（exit 0）。
  - ruff check .：All checks passed!（exit 0）；mypy --no-incremental：Success no issues in 78 source files（exit 0）；python tools/yaml_lint.py：all 2 YAML files parsed（exit 0）。

### 8.1 整改项复验结果

| 项 | 结果 | 独立证据 |
| --- | --- | --- |
| M1 A→B(完整投影)→A（seq 1/2/3）自动投影 | **通过** | 独立探针（非复用测试代码）：seq3 accepted、run=3、stages_created=0、stages_reused=7、queued=0；analyzed_articles 立即变为 A 的 content_hash、analysis_state=complete；7 个 A 阶段 analysis_run_id 均已归到 run3；注入健康心跳后 readiness 200/ready=true/pending=0；继续 A→B→A→B→A（seq4/5/6）每轮 stages_created=0 且 analyzed 均立即匹配当轮内容、state=complete |
| 同 seq duplicate 与引导期 duplicate 触发投影 | **通过** | 独立探针 F：seq5 A 阶段完成未投影 → 同 seq 新 event_id duplicate/duplicate_seq_generation 后 analyzed=A、state=complete、水位保持 5；探针 G：legacy v1 阶段完成未投影 → v2 同时间同内容 seq8 duplicate/duplicate_generation 后 analyzed=A、state=complete、水位=8 |
| v1 时间戳回退投影 | **通过** | 新回归 test_m1_v1_newer_timestamp_return_to_old_content_projects + 全量通过 |
| S1 event_id 重放先校验 | **通过** | 独立探针 B：同 event_id 篡改正文保持旧 hash → rejected/hash_mismatch；错 namespace → rejected/namespace_mismatch；错 source → rejected/source_mismatch；非法 outbox_seq "abc" → rejected/invalid_outbox_seq；改 seq=99 → conflict/event_id_payload_conflict；事件行/水位/输入/阶段均未变 |
| S2 run 归属 | **通过** | 独立探针 D：A→B→A（A 阶段 queued 未完成）run1=cancelled、run2=cancelled、run3=queued；A 的 7 个复活阶段 status=queued 且 analysis_run_id 均为 run3（旧 run 保持 cancelled）。完成路径亦由 test_s2 断言复用阶段归 run3、run3 succeeded、run1 无阶段 |
| S3 readiness WAL 文档/测试 | **通过** | app/readiness.py:1-13,60-65 明确主库 mode=ro 不写、不跑 DDL，WAL sidecar 可能创建、目录需可写、严格只读用 DELETE 副本；test_s3 断言主库 sha256 不变且仅允许 insight.db/-wal/-shm |
| S4 投影检查规模化 | **通过** | 独立探针 H（2000 条无关 superseded ingest_events + 1000 条 skipped/superseded 阶段 + 100 组孤儿 complete 阶段 + 1 个真实待投影代际）：readiness 耗时 0.008s、pending=1、reasons=['projection_stalled']；测试同场景断言 <5s。SQL CTE 逻辑与旧 Python 语义对齐（必需 6 阶段均 succeeded/有效 skipped、匹配 accepted/duplicate 事件 analysis_version、LEFT JOIN analyzed_articles 未满足才计入） |
| S5 v1 带 seq 不入水位/进引导 | **通过** | 独立探针 C：v1+outbox_seq=5 accepted 后 ingest_events.source_seq 列为 NULL、result_summary.source_seq=5、水位表 0 行；随后更旧时间戳 v2 seq=2 → superseded/superseded_by_newer_legacy_event 且水位仍 0 行；同秒 v1 tie-break 由 test_s5 覆盖仍生效 |
| S6 测试收紧/并发/异常/盲点 | **通过** | T-SEQ-08 与既有 test_wp3_ingest 断言已收紧为确定状态；新增并发（3+3 轮不同 seq/同 seq 冲突）、A→B→A、replay 非法负载、v1+seq、WAL、缺表/损坏/空库/垃圾心跳测试；独立探针与测试均通过 |

### 8.2 复审说明与残余观察（非阻断）

1. **关于首次 M1“永久不投影”的措辞修正**：复审发现 app/stage_worker.py:228-267 已存在 _project_completed 周期 sweep（_reaper_loop :327-333 与 run_once :717 调用），健康常驻 worker 的 sweep 可作为第二恢复路径；首次审查时用直接 ingest_batch + 手工完成阶段探针，未启动该 sweep。因此原缺陷更准确的表述是：在无 sweep 的调用路径/窗口内已接受代际会停留在 pending/refreshing，readiness 可能报 projection_stalled；整改后在 ingest 同事务内即时投影，不再依赖 worker sweep。该修正不改变整改价值，M1 修复已验证。
2. **M1 修复的事务语义**：_project_if_ready 在 _emit_terminal（事件+水位）之后、外层 BEGIN IMMEDIATE 事务内调用 project_generation(..., commit=False)；投影异常会使整批回滚（含事件/水位），保持原子性。已通过全量测试；未观察锁/性能退化。
3. **S1 边界**：历史 rejected 行清理仍在校验前（:1712-1716），仅删除旧 rejected 行并重新校验，无业务副作用；跨 namespace 同 event_id 有效负载现判 conflict（test_s1 覆盖），符合“不借用其他 namespace 事件”的加固目标。
4. **S4 SQL 依赖**：主路径使用 SQLite JSON1 json_extract；若构建无 JSON1 会捕获缺失函数回退 Python 分组（:226-230,243-298）。对畸形 result_summary 的独立探针未导致 500/误报（readiness 正常返回 503 仅因未注入心跳）；若未来存在畸形历史 JSON，SQLite 报 JSON 错误会由 collect_readiness 兜底为 503 db_unavailable（fail-closed），范围极小，留作观察。
5. **既有未验证边界不变**：真实跨服务全链路 E2E（T-E2E-01/02/03）、WP3 worker 心跳真实写入与真实进程完成阶段后的投影联动、生产迁移/备份/回滚、只读目录部署下的 WAL 行为仍未执行；见 §6。本次复审未启动真实 worker 进程，仅直接函数级与临时 DB 探针。

### 8.3 复审结论

- **最终判定：PASS（通过）**。首次审查的 1 项 Must（M1）与 6 项 Should（S1–S6）均已按报告建议修复，独立复验与全量门禁通过，无新增 Must/Should 阻断项。
- 剩余项：仅 §6 所列未验证项（真实跨服务 E2E、WP3 心跳写入、真实 worker 进程联动、生产迁移/回滚演练、只读目录 WAL 实测）与 §8.2 的观察性说明；建议在隔离 staging 做一次真实 worker 全链路 E2E 后按 WP2 §9.1 发布顺序推进生产灰度。
- 本轮只改本审查报告；未改代码/测试/生产，未 commit/push。
