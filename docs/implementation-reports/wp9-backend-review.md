# WP9 后端独立审查报告

- 日期：2026-12-31（Asia/Shanghai）
- 角色：WP9 后端独立审查（fresh context，只读实现）
- Timeline：tree=`tree-3415291689184691`；tasks=`wp9,wp9-batch-api,wp9-idempotency,wp9-contract-tests`；shared task=`task-27`（reviewer-wp9-backend）
- 审查仓库：`E:\news-insight`（HEAD `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef`，branch `feat/semantic-search`，dirty/untracked 110 项）
- 契约/报告仓库：`E:\news`（HEAD `ab3f4fdf0fb1e99514003b40282e8b18a31b8005`，branch `feat/site-adapters`）
- 约束遵守：未改业务代码/测试/生产，未 commit/push/reset/clean，未触碰生产或容器；只新增本报告与 `E:\news\.local\wp9-review\` 下的只读探针/日志。
- **最终结论：PASS（复审后）**。首轮审查为 FAIL（2 个 Must：同 key 并发 checklist force 重复调用生成器；错误信封归一丢失旧顶层 `msg`/`details`）；实现方修复后经 §8 独立复审 2 Must + 6 Should 均验证通过，最终判定 PASS。首轮 FAIL 详情保留于 §3–§7 供追溯。

## 1. 审查范围与方法

### 1.1 已阅读材料
- 交接计划 `E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP9、§2、§4）。
- 契约设计 `E:\news\docs\implementation-reports\wp9-contract-design.md`；冻结契约 `wp9-contract-v2/{README.md,expectations.json,manifest.sha256,verify.mjs}` 及关键 fixture。
- 实施报告：`wp9-backend-implementation-report.md`、`wp9-web-client-report.md`、`wp9-android-client-report.md`、`wp1-implementation-report.md`、`wp2-insight-implementation-report.md`、`wp3-implementation-report.md`。
- 源码：`E:\news-insight\app\{wire,idempotency,batch_api,main,db,accounts,auth,jobs,prune,settings}.py`；测试 `tests\test_wp9_*.py`、`test_wire.py`、`test_wp2_seq.py`、相关既有测试。
- 客户端只读核对：Android `ArticleViewModel.kt` 无 `recordHistory` 调用；Web `src` 仅保留兼容导出；两端 `contract-v2` 镜像 48 文件逐字节一致。

### 1.2 方法
- 逐行核对实现与冻结契约/报告声明，重点检查错误信封兼容与泄漏、分页口径、幂等事务与并发、批删事务与跨用户、历史单写、迁移与清理。
- 在 `E:\news-insight\.venv` 独立执行定向/全量 pytest、ruff、mypy、yaml_lint；所有 Python 进程内清除全部大小写 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY`。
- 在 `E:\news\.local\wp9-review\` 编写只读临时探针（临时 SQLite，不写仓库数据），验证并发幂等、错误归一、迁移重建、清理行为和实际响应字段。
- 未采信报告数字为结论；以下测试结果均为本次实跑。

## 2. 逐项验收表

| 编号 | 契约/任务项 | 结论 | 关键证据 |
|---|---|---|---|
| 1 | additive 错误 envelope 保留旧顶层字段并追加 `error{...}` | **FAIL（Must-1）** | 常规路由输出符合新信封；但 `wire.error_body` 在旧顶层+嵌套 `error` 同时存在时会用嵌套 `message`/`details` 覆盖顶层 `msg`/`details`（`app/wire.py:209-231`），探针复现；`tests/test_wp9_contract.py:68` 反而把二者归一为相等，未断言保留顶层 `msg`。 |
| 2 | `Retry-After` 头与 body 一致；机器码映射与旧测试兼容 | PASS | 429/503/413/401/404/405/409/422/500 实跑信封正确；`wire._error_rebuild` 由 `error.retry_after_seconds` 回写头；`test_wire.py` 精确断言已扩为含 `error` 的新形状且保留原状态码/顶层字段；`test_wp2_seq.py` 413 精确断言同步扩展。 |
| 3 | 错误不泄漏 stack/provider/DB/密钥；FastAPI 校验脱敏 | PASS（有残余 Should） | 500 中间件固定文案；422 handler 仅保留 `loc/msg/type`（`app/main.py:2933-2957`）；测试断言登录校验错误不回显用户提交的值与 input 字段；`/v1/analyze` 502 仍保留异常类名属既有约定（见 Should-4）。 |
| 4 | 分页 `total_scope/count/has_more/as_of`；favorites/history JOIN；search truncated `lower_bound`；jobs `status/offset/meta` | PASS | `app/main.py:361-391`、`:1971-2087`、`:2307-2341`；`accounts.py:331-390` COUNT 与 rows 均 `JOIN analyzed_articles`；`jobs` 列表 `JOB_STATUSES/status/offset/total`（`db.py:1914-1937`）；定向测试与实测均通过。 |
| 5 | 幂等键表/模块、key+body 冲突 409、TTL、同事务、并发同 key | **FAIL（Must-2，仅 checklist force）** | jobs（跨 manager 并发探针 1 job + 1 replay）、batch（并发探针 1 次删除 + 1 replay）、admin create/reset/change-password 均在 `BEGIN IMMEDIATE` 内查/写；**checklist force 的初始 lookup 在锁外，拿到锁后仅 `force=False` 复查，生成后才再次 lookup**（`main.py:2436-2458,2493-2538,2543-2570`）。探针让同 key 两次请求串行交接锁，生成器被调用 **2 次**，第二次返回 `Idempotent-Replayed:true`；真实 LLM 下即重复扣数。 |
| 6 | TTL/清理 | PASS（默认配置）/ SHOULD（Should-1） | 默认 `IDEMPOTENCY_TTL_SECONDS=86400`（`settings.py:410-412`），lookup 过期按未命中并删行；`prune` 成功路径清理过期键（`prune.py:100-107`）。但 `RETENTION_DAYS<=0` 早退跳过幂等清理（`prune.py:24-31`），探针确认过期行留存。 |
| 7 | jobs 终态重放同 job 不重复 LLM | PASS | `jobs.py:112-208` 同事务 lookup/去重/store；`main.py:2721-2761`；测试 `test_wp9_idempotency.py:71-105` 与本次跨 `JobManager` 并发探针（`analysis_jobs=1`）通过。 |
| 8 | checklist force 只生成一次 | **FAIL（Must-2）** | 串行同 key 测试通过（`test_wp9_idempotency.py:114-145`）；并发同 key 探针生成器调用 2 次（见 §3 Must-2）。 |
| 9 | admin 创建/重置临时密码不落盘明文；改密；login 不可重放 | PASS | `main.py:1439-1506,1541-1600,1001-1066`；存储响应中临时密码置 null/redacted；测试断言明文不在 `response_json`，改密旧密码失效后同 key 可重放，login 同 key 产生不同 token/会话。 |
| 10 | 批量收藏删除：max 100、去重、单事务、逐项 status/removed/removed_count/code/retryable、favorite_total/meta | PASS | `batch_api.py`、`main.py:1151-1222`、`accounts.py:399-436`；测试混合结果/去重/跨用户/100 上限/42203/`favorite_total` 与 fixture 字段一致；`removed=false`/`already_absent`/`invalid` 语义正确。 |
| 11 | 批删跨用户/不存在不泄露、回滚/503、幂等重放/冲突 | PASS | `existing_favorites`/`delete_favorites` 均带 `user_id`；删除/计数/审计同事务，计数不等抛错回滚；busy/readonly/audit 失败测试通过；同 key 冲突 40904 不执行第二次写。 |
| 12 | 历史单写：GET 默认写、`record_history=false` 跳过、POST 兼容、不产生重复行 | PASS | `main.py:299-321,2343-2385,1251-1278`；`accounts.record_history` upsert；测试覆盖首次/连续 GET、匿名、0/false、失败不影响 200；Android 主代码无 `recordHistory` 调用、Web 仅兼容导出。 |
| 13 | 迁移/表结构/旧库兼容 | PASS | `db.py:235-247,849` 新表/索引在 `SCHEMA_SQL`/`_POST_MIGRATION_SQL`，`_missing_schema` 自动覆盖；探针删除表/索引后再次 `init_db` 均重建成功；未改既有 schema 版本语义。 |
| 14 | 既有 1026 tests 是否被弱化；全量门禁 | PASS（1 非 WP9 warning） | 全量 **1026 passed**；`test_wire.py` 精确断言由旧形状扩展为新形状（未删除旧状态码/字段断言），`test_wp2_seq.py` 413 精确断言扩展；WP9 新增 34 tests；工作区其它删断言 diff 属 on-demand checklist 等既有他人改动，未发现 WP9 弱化。 |
| 15 | 共享 fixture / 客户端镜像一致 | PASS / SHOULD（Should-2） | `node verify.mjs` `ALL CHECKS PASSED`（48 文件/47 manifest/21 errors）；权威与 Web/Android 镜像 48 文件 SHA-256 全一致。但 `article-detail.json` 字段与后端实际详情响应不一致（Should-2）。 |

## 3. Must（必须修复）

### Must-1 错误信封归一丢失旧顶层 `msg`/`details`，违反 additive 兼容与冻结优先级

- **位置**：`E:\news-insight\app\wire.py:209-231`（`message` 先取 `error.message`，仅当嵌套无 message 才用顶层 `msg`；`if "details" in error` 无条件覆盖顶层 details）。
- **契约依据**：`wp9-contract-design.md:348-354` 与 `wp9-contract-v2/README.md:124-126` 明确消息优先级“顶层 `msg` > `error.message` > `detail`”，details 顶层优先；additive 必须保留旧顶层字段供旧客户端读取。
- **实测证据（探针）**：
  - 冻结 fixture `error-400-msg-priority.json` 经 `wire.error_body` 归一后输出 `msg="内层 error.message 不应覆盖"`，丢弃顶层 `msg="顶层 msg 优先"`。
  - 混合旧信封 `{code:42203,msg:'TOP-MSG',details:{top:true},error:{message:'INNER-MSG',details:{inner:true},...}}` 归一后 `msg=INNER-MSG`、`details={inner:true}`，顶层值均丢失。
- **为何测试未发现**：`tests/test_wp9_contract.py:50-68` 只断言 `normalized["msg"] == normalized["error"]["message"]`，没有断言等于 fixture 顶层 `msg`/`details`，归一函数把二者改写成内层后断言反而通过。
- **建议修复**：在 `error_body` 中先记录顶层 `payload.get("msg")` 与顶层 `details`（存在且非空优先），嵌套 `error` 只作缺省回填，且让 `error.message` 与最终 `msg` 一致；补充“顶层+error 冲突”回归测试与 `error-400-msg-priority` 保留顶层 `msg` 断言。
- **影响**：当前内置路由大多只输出单一形状，但任何既有 pre-wrapped/兼容响应或代理失败体一旦同时带两套字段，旧客户端会看到被更改的 `msg`/`details`；属冻结契约兼容性缺陷，必须修。

### Must-2 同 `Idempotency-Key` 并发 `POST /v1/articles/{id}/checklist`（force=true）重复调用生成器/LLM

- **位置**：`E:\news-insight\app\main.py:2436-2458`（锁前 lookup，随后 `BEGIN IMMEDIATE` 并 `rollback()`）、`:2490-2505`（获取 `analyze_lock` 后仅 `if not force:` 复查，force 不复查幂等）、`:2538-2570`（生成器在锁内执行，事务内 store 前才再次 lookup；此时重复生成已发生）。
- **契约依据**：`wp9-contract-v2/expectations.json` idempotency.rules：“`POST /v1/articles/{id}/checklist 且 force=true 同 key 只调用一次 LLM`”；`wp9-contract-design.md:263,300` 明确该端点非自然幂等，必须由服务端幂等防止超时重试重复计费。
- **实测证据（`probe_checklist_race.py`）**：两个同 key、同 body `{force:true}` 的 `POST /v1/articles/a1f0c3e2b7d94a51/checklist` 并发；通过钩子让请求 B 在初始 lookup miss 后阻塞到请求 A 完成并释放 `analyze_lock`，再让 B 进入。结果：
  - `build_calls = 2`（生成器被调用两次）；
  - A 返回 200 `Idempotent-Replayed` 无；B 返回 200 `Idempotent-Replayed: true`，`generated_at` 与 A 相同；
  - `idempotency_keys` 行数 1。即响应被正确重放，但**第二次生成已经发生**（真实 LLM 下即重复调用/重复扣费）。
- **根因**：锁前 lookup 命中不了尚未提交的记录；A 完成释放锁后，B 获取锁成功，因 `force=true` 跳过所有复查直接再次 `build_for_input`，直到生成结束才在事务中命中幂等记录。报告 §6 也承认未做并发同 key 压测。
- **建议修复**：在 `analyze_lock` 获取成功后、调用 `build_for_input` 前，再次 `idempotency.lookup`（并可对照当前 manifest/版本）；force 路径同样需要持锁后的幂等复查；或增加按 key 的 in-flight 状态/唯一占位，让并发同 key 请求等待/返回 409/重放而不是再次生成。补充并发同 key force 只调用生成器 1 次的回归测试。
- **残余**：LLM 返回后、事务提交前进程崩溃的窗口仍无法靠现有 DB 事务完全消除（可接受为已记录风险，但需在报告中明确）。

## 4. Should（建议修复/确认）

### Should-1 `RETENTION_DAYS<=0` 时跳过幂等键清理，过期 `idempotency_keys` 可无界增长
- **位置**：`E:\news-insight\app\prune.py:24-31` 在 `retention <= 0` 直接返回 `_shadow_only_cleanup`，未执行 `prune.py:100-107` 的 `cleanup_expired`；`_DRY_RUN_TABLES` 也未包含 `idempotency_keys`。
- **证据**：探针插入 `expires_at=2000-...` 行后 `prune(settings, days=0)` 返回 `skipped=True`，无 `idempotency_keys_pruned`，过期行仍残留（默认 `RETENTION_DAYS=90` 时清理测试通过）。
- **建议**：把幂等键 TTL 清理从业务保留期分支中解耦（`retention<=0` 时也清理过期键；dry-run 报告其数量），或明确记录该配置组合下的运维清理方式。

### Should-2 `article-detail.json` 与后端真实详情响应字段不一致，客户端契约测试未覆盖真实形状
- **证据**：探针实测 `GET /v1/articles/{id}` 返回键含 `body`/`body_html`/`extractions`/`freshness` 等，**不含** `content`/`raw_content`/`images`；而 `wp9-contract-v2/article-detail.json` 使用 `content`/`raw_content`/`images` 且无 `body`。Android 报告显示其为 fixture 额外加了 `content` 兼容字段并做 `body ?: content` 回退；Web/Android 契约测试均消费合成 fixture，未对真实后端形状断言。
- **建议**：二选一并对齐并加服务端响应契约测试：要么后端 additive 补 `content`（映射 `body`）/`raw_content`/`images` 字段，要么修正 fixture/客户端为真实字段（保留 `body ?: content` 兼容），避免“fixture 通过但真实响应字段缺失”。报告已声明无真实 staging E2E，此项应在 E2E 中核实。

### Should-3 非 JSON 的 `/v1/*` 错误响应会把原始文本直接放入 `msg`/`error.message`（潜在泄漏面）
- **位置**：`app/wire.py:352-355`：`content-type` 非 JSON 且 HTTP>=400 时 `message = raw.decode(...).strip()`，随后 `_error_rebuild` 将其作为用户可见 `msg` 和 `error.message`。
- **风险**：若未来路由返回 `PlainTextResponse`/代理返回 HTML 错误页（含 traceback、内部 URL、上游信息），会违反“错误禁止透出内部信息”；当前内置 `/v1` 路由均输出 JSON，故为防御性缺口。
- **建议**：非 JSON 错误只返回固定用户安全文案（或按状态码映射），原文本仅服务端日志脱敏记录。

### Should-4 `/v1/analyze` 502 保留异常类名，且顶层业务码与 HTTP 状态不一致
- **位置**：`app/main.py:1855-1859,1869-1873`（消息含 `{type(exc).__name__}`，`code="internal_error"`）；`wire._CODE_BY_NAME["internal_error"]=50001`，HTTP 502 时顶层 code=50001，而契约表 HTTP 502 对应 `upstream_error/50201`。
- **说明**：报告 §6 已披露为兼容既有脱敏测试 `test_wp2_observability.py:308-310`（断言响应含 `RuntimeError`）而保留；不含 stack/SQL/provider 原文。
- **建议**：负责人确认是否继续暴露异常类名与 50001/502 组合；若冻结契约要求严格状态前缀，需同步调整该既有测试并统一返回 `upstream_error/50201` 或 `internal_error/50001` + 500。

### Should-5 幂等作用域对含资源 ID 的路由使用具体路径而非路由模板
- **位置**：`app/main.py:1548`（`route=f"/v1/admin/users/{user_id}/reset-password"`）、`:2442`（`route=f"/v1/articles/{article_id}/checklist"`）；README/expectations 写 `scope=(actor, method, route template, key)`。
- **行为**：同一 key 用在两个不同 article/user 上不会 409，而是各自执行/各自缓存（避免了把 A 文章的清单重放给 B 文章，实际更安全）。
- **建议**：明确文档语义（按具体路径计 scope）或按设计在路由模板层加跨资源冲突约束；若保持现实现，更新 README，避免契约与实现表述不一致。

### Should-6 契约测试强度/并发测试缺口
- `tests/test_wp9_contract.py` 仅 3 个测试，主要把 fixture 的 body 再喂给 `wire.error_body` 做归一比较，不启动 app 验证各路由真实产出；且 `:68` 掩盖 Must-1。建议增加真实 TestClient 路由产出对照（至少错误/分页/batch/jobs replay/历史状态），并修正顶层字段断言。
- WP9 测试无同 key 并发（jobs/batch/checklist/admin）用例；本次探针证明 jobs/batch 并发正确、checklist 并发存在 Must-2。建议将并发探针固化为回归测试。

## 5. 实际命令与结果

全部在 `E:\news-insight` 执行，Python 进程内清除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 大小写变量。

| 命令/探针 | 结果 |
|---|---|
| 定向 pytest：`tests/test_wp9_error_envelope.py test_wp9_pagination.py test_wp9_batch_delete.py test_wp9_idempotency.py test_wp9_history_owner.py test_wp9_contract.py test_wire.py test_wp2_seq.py test_wp2_observability.py test_jobs_prune.py test_accounts_api.py test_notifications.py test_search_history_api.py` | **143 passed in 56.03s**（exit 0） |
| 全量 `python -m pytest -q` | **1026 passed, 1 warning in 244.04s**（exit 0）；warning 为 `test_wp3_resilience.py::test_persistent_circuit_breaker...` 子进程 `_readerthread` 在中文 Windows 解码非 UTF-8 输出，非 WP9 失败 |
| WP9 测试收集 | **34 tests collected**（6 个新测试文件） |
| `ruff check .` | **All checks passed!**（exit 0） |
| `mypy --no-incremental` | **Success: no issues found in 80 source files**（exit 0） |
| `python tools/yaml_lint.py` | **all 2 YAML files parsed**（exit 0） |
| `node verify.mjs`（`wp9-contract-v2`） | **ALL CHECKS PASSED**：files=48, json=45, manifest=47, errors=21, pagination=3, search=6, batch=2, jobs=11 |
| 权威 vs Web/Android `contract-v2` 镜像 SHA-256 | 三处均 48 文件，无缺失/多余/差异 |
| `probe_checklist_race.py` | **build_calls=2**；A 200 首次，B 200 `Idempotent-Replayed:true`；`idempotency_keys=1` → Must-2 |
| `probe_race_batch_jobs.py` | batch 并发：首请求 removed=2，次请求 replay removed=2、header true，剩余收藏 0；jobs 跨两个 `JobManager` 并发：`analysis_jobs=1`，一创建一命中 → PASS |
| `probe_shapes.py` | `/v1/articles` list meta 含 `count/has_more/total_scope/as_of`；detail 实际键为 `body/body_html/...`（无 `content/raw_content/images`）；jobs submit 202 data 含 `idempotent_replay`、`recovery` 全字段 → Should-2 |
| `probe_migration_prune.py` | 删除 `idempotency_keys` 表/索引后 `init_db` 重建成功（table=1/index=1）；`prune(days=0)` 未清理过期幂等行；`IDEMPOTENCY_TTL_SECONDS=120` 正确解析 → 迁移 PASS，Should-1 复现 |

探针与日志保存在 `E:\news\.local\wp9-review\`（只读验证用，不改仓库实现/测试）。

## 6. 未验证 / 残余风险
1. 未运行真实隔离 staging/生产后端 E2E；所有请求为 TestClient + 临时 SQLite，未验证真实 uvicorn 多 worker 并发下的幂等竞态（本次用线程/双 `JobManager` 近似，SQLite `BEGIN IMMEDIATE` 逻辑已核对）。
2. 未调用真实 LLM/付费 provider；checklist 竞态探针用本地 rules 生成器计数两次，未测量真实 token/费用（同一代码路径在启用 LLM 时会执行两次生成请求）。
3. 未做真实 24h TTL 等待；通过改 `expires_at`/prune/探针验证过期与清理行为。
4. 未对真实只读挂载文件系统验证旧库缺 `idempotency_keys` 的只读启动失败文案（代码路径与既有 `_missing_schema` 测试逻辑已核对，可写重建用探针验证）。
5. 未重跑 Web/Android 的 Vitest/Gradle 门禁（本轮只读核对客户端镜像哈希与历史写入调用点；客户端门禁以各自报告为准）。
6. 全量 pytest 有 1 个非 WP9 的 Windows 子进程解码 warning（见上），不阻塞但建议后续测试显式 UTF-8 启动子进程。

## 7. 结论
- **最终判定：FAIL**。
- 阻塞项：**Must-1**（`wire.error_body` 丢失旧顶层 `msg`/`details`，违背 additive 兼容与冻结 fixture 优先级）与 **Must-2**（同 key 并发 `force=true` checklist 调用生成器两次，真实 LLM 下重复扣费）。
- 其余核心目标（统一错误信封、Retry-After 一致、分页口径与 JOIN 修复、批删单事务/跨用户/回滚/幂等、jobs/admin/改密幂等、历史单写、旧库迁移、全量门禁）经独立实跑与探针验证通过。
- 修复 Must-1/Must-2 并补充对应回归测试后，建议复审该项并重新跑全量门禁；Should-1..6 可随修复一并处理或明确接受残余。

## 8. 复审（2026-12-31 晚，修复后独立复验）

- 复审对象：`wp9-backend-implementation-report.md` §8 修复记录，及当前 `E:\news-insight` 工作区代码/测试（HEAD 未变，dirty 110 项；未改代码/测试/生产，未 commit/push）。
- **复审最终结论：PASS**（取代首轮 FAIL；首轮 2 Must + 6 Should 均已修复并经独立实跑/探针复验，无新增 Must）。

### 8.1 Must 复验

| 项 | 修复证据 | 独立复验 | 结果 |
|---|---|---|---|
| M1 顶层 `msg`/`details` 优先 | `app/wire.py:214-261`：分别提取 `top_message`/`error_message`/`top_details`/`error_details`，按顶层非空 msg > error.message > detail，顶层非 null details > error.details；`error.message` 与最终 `msg` 一致。`tests/test_wp9_contract.py:47-115` 修正弱断言并新增 `error-400-msg-priority` 与混合冲突回归。 | 独立探针 `probe_verify_fixes.py`：fixture 输出 `msg=error.message=顶层 msg 优先`；混合信封输出 `msg=TOP-MSG`、顶层/嵌套 details 均为 `{top:true}`；顶层空 msg + null details + 嵌套值回退为 `INNER` 与嵌套 details。 | PASS |
| M2 同 key 并发 checklist force 只生成一次 | `app/main.py:2510-2527`：获取 `analyze_lock` 后、调用 `build_for_input` 前在 `BEGIN IMMEDIATE` 内再次 `idempotency.lookup`，命中即回放并释放锁；force 同样复查。新增 `tests/test_wp9_idempotency.py:329-386`。 | 原样复跑 `E:\news\.local\wp9-review\probe_checklist_race.py`：`build_calls 1`；A 200 首次、B 200 + `Idempotent-Replayed:true`，`generated_at` 相同；`idempotency_keys=1`；`blocked_b True`（原交错已复现）。 | PASS |

### 8.2 Should 复验

| 项 | 修复证据 | 独立复验 | 结果 |
|---|---|---|---|
| S1 prune 幂等 TTL 独立清理 | `app/prune.py:24-33` 在 `RETENTION_DAYS<=0` 也调用 `_idempotency_cleanup`；`prune.py:258-310` 新增 dry_run 只读计数与真实清理；`_dry_run` 也附带计数；`tests/test_wp9_batch_delete.py:440-478` 覆盖 days=0 dry-run 不删/真实删。 | 复跑 `probe_migration_prune.py`：`prune_days0_keys True`、`expired_rows_left 0`；定向测试中 dry_run 返回 1 且保留 2 行、真实清理后仅留未过期行。 | PASS |
| S2 详情 additive 对齐 | `app/main.py:2363-2370` 补 `content=body`、`raw_content=body`、`images=[]`，保留 `body`/`body_html`；`tests/test_wp9_contract.py:362-393` 对 `article-detail.json` 全字段做真实路由断言。 | 复跑 `probe_shapes.py`：`detail_has_content True True True True True`（content/body/raw_content/body_html/images 均存在），仍保留 `body_html`/`freshness` 等旧字段。 | PASS（`content`/`raw_content` 为 `body` 别名、`images` 默认 `[]` 的兼容语义已明确） |
| S3 非 JSON 错误安全文案 | `app/wire.py:83-105,381-392` 使用固定状态文案，不把原文本写入响应；`tests/test_wp9_error_envelope.py:343-372` 覆盖 502 纯文本含 Traceback/secret/内部路径。 | 独立探针注册 502 纯文本错误路由：响应 `msg=上游服务暂时不可用`、`code=50201`、`error.code=upstream_error`，`Traceback/secret-internal` 均不在响应中。 | PASS |
| S4 /v1/analyze 502 契约与脱敏 | `app/main.py:1855-1874` 改为 `upstream_error/50201`、`分析失败，请稍后再试`，移除异常类名；`tests/test_wp2_observability.py:298-321` 同步收紧断言（code/error.code/retryable/类名不出现/marker 不出现在响应与日志）。 | 定向套件含 `test_wp2_observability.py` 通过；代码与测试断言核对无泄漏。 | PASS |
| S5 幂等 route 模板 + 资源 ID 入 hash | `app/main.py:1545-1550` reset 使用 route 模板 + `payload={"user_id": user_id}`；`app/main.py:2446-2455` checklist 使用 route 模板 + `payload={"article_id","force"}`；新增 `tests/test_wp9_idempotency.py:552-596`。 | 独立探针：同 key 先 force 文章 A 得 200，再 force 文章 B 得 409 `idempotency_key_conflict`；测试同时覆盖 admin reset 跨用户 409 且第二用户密码未变。 | PASS |
| S6 真实路由契约与并发测试 | `tests/test_wp9_contract.py:191-466` 新增真实 TestClient 错误/成功形状对照；`tests/test_wp9_idempotency.py:329-596` 新增 checklist/batch/jobs/admin reset 并发与跨资源冲突 5 项回归。 | WP9 测试收集 **44 tests**（原 34，+10）；本次定向 **153 passed**；全量 **1036 passed**。 | PASS |

### 8.3 复审实际命令与结果（清代理，`E:\news-insight\.venv`）

| 命令/探针 | 结果 |
|---|---|
| 定向 pytest（6 个 `test_wp9_*.py` + `test_wire/test_wp2_seq/test_wp2_observability/test_jobs_prune/test_accounts_api/test_notifications/test_search_history_api`） | **153 passed in 58.63s**（exit 0） |
| 全量 `pytest -q` | **1036 passed, 1 warning in 197.62s**（exit 0）；warning 仍为既有 `test_wp3_resilience` 子进程中文解码，非 WP9 失败 |
| `ruff check .` | **All checks passed!**（exit 0） |
| `mypy --no-incremental` | **Success: no issues found in 80 source files**（exit 0） |
| `python tools/yaml_lint.py` | **all 2 YAML files parsed**（exit 0） |
| WP9 测试收集 | **44 tests collected** |
| `probe_checklist_race.py`（原探针） | `build_calls 1`；A 200 首次 / B 200 + `Idempotent-Replayed:true`，`generated_at` 相同；`idempotency_keys=1` → M2 PASS |
| `probe_verify_fixes.py`（新增） | M1 顶层优先级/回退正确；S3 非 JSON 502 安全文案且无泄漏；S5 同 key 跨文章 409 → PASS |
| `probe_shapes.py` / `probe_migration_prune.py`（复跑） | 详情含 `content/raw_content/images/body/body_html`；`prune days=0` 清理过期键（`expired_rows_left 0`）、表/索引重建成功 → S2/S1 PASS |

### 8.4 剩余项（非阻塞，未发现新增 Must）
1. 未运行真实隔离 staging/生产 E2E，也未调用真实付费 LLM；M2 并发探针以本地 rules 生成器计数验证生成器仅 1 次，真实 provider 下同一路径应只发 1 次。
2. 全量 pytest 仍有 1 个既有非 WP9 warning（`test_wp3_resilience` 子进程 `_readerthread` 在中文 Windows 解码）；不阻塞，建议后续显式 UTF-8。
3. LLM 生成成功后、事务提交前若进程崩溃仍可能丢失幂等记录并重试生成（分布式外部调用的固有窗口），已在首轮报告列为残余风险；并发竞态本身已验证消除。
4. S2 中 `content`/`raw_content` 均为现有 `body` 的 additive 别名，`images` 默认 `[]`（analyzed_articles 当前无独立 raw/images 列）；若未来需要真实原始正文/图片元数据，应另行建模，不回退现有兼容字段。
5. 未重跑 Web/Android 客户端门禁（本回复审未改客户端/契约 fixture；前端镜像哈希在首轮已核对一致）。
6. S5 同 key 跨资源返回 409 `idempotency_key_conflict` 为契约预期行为；客户端新资源动作应生成新 key。

### 8.5 复审结论
- **最终判定：PASS**。首轮 2 Must（M1/M2）与 6 Should（S1–S6）均已修复并由独立探针、真实路由测试及全量门禁复验；无新增 Must。剩余项均为已披露的非阻塞残余/未验证边界，可交接。
