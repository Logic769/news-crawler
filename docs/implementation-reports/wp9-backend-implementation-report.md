# WP9 后端实施报告：统一错误信封、分页口径、幂等键、批量收藏删除、历史单写

- 日期：2026-12-31（Asia/Shanghai）
- 任务：tree=tree-3415291689184691 / task-21（wp9-backend）
- 仓库：`E:\news-insight`（分支 `feat/semantic-search`，开始 HEAD `2a4c55c`）
- 状态：已完成实现与本地隔离测试；未 commit/push/reset/clean；**未触碰生产**（未改生产 .env/容器/DB、未发生产请求、未运行生产 migration）。
- 范围：仅修改 `E:\news-insight` 业务代码/测试/文档/仓库内 compose 环境变量白名单；按任务要求在 `E:\news\docs\implementation-reports\` 生成本报告。未修改 `E:\news/Web`、`E:\androidapp`、`E:\newsdocker`、生产配置或生产数据库。

## 1. 开始状态与保护

- 开始工作区已存在 WP1/WP2/WP3/WP4/WP7/WP8 等未提交修改与未跟踪文件；全程保留，未 reset/clean/覆盖既有 dirty 变更，未 commit/push。
- 新增代码均为 additive：新模块 `app/idempotency.py`、`app/batch_api.py`，新测试 `tests/test_wp9_*.py`；对既有文件的修改限定在 WP9 契约接入点。
- 调研阶段启动的 baseline pytest 因用户要求暂停而被终止；恢复后重新确认工作区无冲突改动后继续。暂停期间生成的临时文件 `baseline_pytest.log` 已清理。

## 2. 修改文件清单

### 新增文件
- `app/idempotency.py`：Idempotency-Key 上下文构建、key/body hash、TTL 查询/过期清理、响应落库、重放响应、过期清理函数；主键 `(actor_key, method, route, key_hash)`，仅存 key hash、请求体 hash 与脱敏响应（不存原始 key/请求体/明文临时密码）。
- `app/batch_api.py`：收藏批删请求验证（1..100、超限 422 `batch_too_large` details `{max_batch,requested}`、按首次出现去重、单项 ID 合法性）与逐项结果整形（`removed/already_absent/invalid` + `removed/removed_count/code/retryable`）。
- `tests/test_wp9_error_envelope.py`：错误 envelope、机器码/业务码、details 白名单、Retry-After 头体一致、db_readonly/db_busy/llm_paused/too_many_jobs/rate_limited、500 不泄露内部信息、旧顶层信封保留、顶层 msg/details 冲突优先、非 JSON 错误安全文案。
- `tests/test_wp9_pagination.py`：articles/search/favorites/history/jobs/notifications/admin users/logs/search-history 的 `total_scope/count/has_more/as_of`；favorites/history 孤儿行 COUNT JOIN 修复；search truncated `lower_bound`；jobs status/offset/meta。
- `tests/test_wp9_batch_delete.py`：批删混合结果、去重、跨用户隔离、max 100/422 校验、Idempotency-Key 重放/冲突/TTL 过期重执行、同 key 跨用户隔离、busy 503 整批回滚+同 key 重试、readonly/审计失败回滚、prune 清理过期幂等键、`RETENTION_DAYS=0` 清理与 dry-run 统计。
- `tests/test_wp9_idempotency.py`：jobs 终态后同 key 重放同 job/不新建、checklist force 只调一次生成器、admin 建用户临时密码不落明文/重放脱敏、显式密码完整重放、重置密码不二次重置、改密重放（旧密码失效后仍成功）、key 格式校验、login 不可重放；新增同 key 并发 checklist force / batch-delete / 跨 JobManager jobs / admin reset 回归与跨资源 route template 冲突回归。
- `tests/test_wp9_history_owner.py`：详情 GET 单写 upsert、重复 GET 更新 viewed_at、匿名不写、兼容 POST、`record_history=false/0` 跳过、留痕失败不影响详情 200。
- `tests/test_wp9_contract.py`：读取 `wp9-contract-v2`（本机不存在时 skip）校验错误机器码/业务码/retryable/retry_after/旧形状归一、顶层 msg/details 优先冲突、batch max=100、契约版本；新增真实 TestClient 路由对照（错误 fixture 子集 + 分页/详情字段/batch replay/jobs replay/历史状态）与 article-detail 字段对齐断言。

### 修改文件
- `app/wire.py`：错误信封 additive 升级：顶层保留 `{code,msg,data,details}`，追加 `error{code,status,message,details,retryable,retry_after_seconds?,retry_after_at?}`；顶层 `msg`/非 null `details` 优先、嵌套 error 只作缺省回填；机器码→业务码映射（含 `batch_too_large=42203`、`idempotency_key_conflict=40904`、`job_not_resumable=40903`、`job_not_found=40403`、`checklist_locked=40901`、`db_busy/db_readonly/llm_paused=50301` 等）；Retry-After 只从/写回 body 的 `retry_after_seconds`（头体一致、去重）；旧顶层/pre-wrapped/Starlette detail 均兼容补齐；非 JSON 错误仅输出固定安全文案（不回显原文本/HTML/堆栈）；提供 `wire.http_error()` 携带机器码/retryable/retry_after/details；OpenAPI `ApiError` 增加 `error` schema。
- `app/main.py`：接入上述错误码/机器码与统一异常处理器（validation details 仅保留 loc/msg/type，sqlite 503 映射 db_busy/db_readonly，HTTPException 透传机器码/重试字段）；分页 meta 统一（articles/search/favorites/history/search-history/notifications/admin users/operation-logs/jobs）；新增 `POST /v1/me/favorites/batch-delete`；接入 jobs/checklist force/change-password/admin create+reset/batch-delete 幂等；checklist force 持锁后再次幂等复查；`GET /v1/articles/{id}` 增加 `record_history`（默认 true）及 additive `content/raw_content/images` 字段；jobs list 支持 `status/offset` 与 meta；jobs submit 响应 `idempotent_replay`；上游错误/分析错误信息脱敏（`/v1/analyze` 失败统一 502 `upstream_error`/50201、安全文案，不返回异常类名/provider 原文/堆栈）。
- `app/db.py`：SCHEMA_SQL 新增 `idempotency_keys` 表；`_POST_MIGRATION_SQL` 新增 `idx_idempotency_keys_expires`；新增 `list_analysis_jobs_page()`（status/offset 过滤 + COUNT + 稳定 tie-break `created_at DESC, id DESC`），`list_analysis_jobs()` 委托保持原调用兼容。
- `app/accounts.py`：`create_user(..., commit=True)` 支持外层事务；`list_favorites`/`list_history` COUNT 改为与列表一致的 `JOIN analyzed_articles`（孤儿行不再虚增 total）；新增 `count_favorites`、`existing_favorites`、`delete_favorites`（不自行 commit，供单事务批删使用）。
- `app/auth.py`：`create_user(..., commit=True)` 透传到 accounts，供管理员建用户与幂等记录同事务。
- `app/jobs.py`：`JobManager.submit()` 支持可选幂等上下文与响应构建器：`BEGIN IMMEDIATE` 内先查幂等命中/冲突→再自然去重/排队检查/创建 job→同一事务写入幂等响应→commit；未传上下文时保持原返回 dict 行为；自然去重同 payload 活跃 job 也会为该 key 落记录。
- `app/prune.py`：prune 成功流程清理过期 `idempotency_keys`，结果记 `idempotency_keys_pruned`（失败忽略不阻塞清理；dry-run 不写库）；`RETENTION_DAYS<=0` 早退路径同样清理过期幂等键，dry-run 只读统计。
- `app/settings.py`：新增 `idempotency_ttl_seconds`（`IDEMPOTENCY_TTL_SECONDS`，默认 86400，范围 1..604800）。
- `tests/test_wire.py`、`tests/test_wp2_seq.py`：仅更新精确 body 断言为“旧顶层 + 新增 error”新形状，未弱化旧字段/状态码断言；`tests/test_wp2_observability.py` 更新 /v1/analyze 502 断言为契约统一 `upstream_error/50201` + 彻底脱敏（断言不再包含异常类名）。
- `README.md`、`AGENTS.md`：补充批删端点、错误信封/机器码、分页口径、幂等键语义、jobs status/offset/meta/重放、历史单写与 `record_history=false`、prune 幂等键清理、WP9 测试说明。
- `.env.example`、`docker-compose.yml`：新增 `IDEMPOTENCY_TTL_SECONDS` 透传（默认 86400）；未改生产配置。

## 3. API 契约实现摘要

### 3.1 成功/错误信封
- 成功保持 `{"code":0,"msg":"ok","data":...,"meta"?}`。
- HTTP>=400：
  ```json
  {"code":42203,"msg":"批量操作最多 100 条","data":null,"details":{"max_batch":100,"requested":101},
   "error":{"code":"batch_too_large","status":422,"message":"批量操作最多 100 条",
            "details":{"max_batch":100,"requested":101},"retryable":false}}
  ```
- `Retry-After` 与 `error.retry_after_seconds` 同源一致，`retry_after_at` 为 RFC3339 UTC 毫秒 Z；使用 `retryable=false` 压制只读 503 的自动重试语义。
- 兼容：旧顶层字段保留；ingest 预封装顶层 `data` 保留；旧 `{detail:[...]}` 与旧 `{error:{...}}` 仍可由客户端解析；未匹配路由/方法也落统一错误对象。
- 优先级：顶层 `msg` > `error.message` > `detail`；顶层非 null `details` > `error.details`；归一后的 `error.message` 与最终 `msg` 一致。非 JSON 错误响应只返回固定安全文案（按状态码映射，长度有界）。
- `/v1/analyze` 未处理失败：HTTP 502 + `upstream_error`/50201 + `retryable=true` + 安全文案 `分析失败，请稍后再试`，不返回异常类名/堆栈/provider 原文。
- 机器码/业务码：`unauthorized/40101`、`permission/40301`、`not_found/40400`、`article_not_found/40401`、`checklist_not_found/40402`、`job_not_found/40403`、`method_not_allowed/40501`、`checklist_locked/40901`、`checklist_not_applicable/40902`、`job_not_resumable/40903`、`idempotency_key_conflict/40904`、`payload_too_large/41301`、`validation_error/42201`、`unsupported_hash_version/42202`、`batch_too_large/42203`、`rate_limited|too_many_jobs/42901`、`internal_error/50001`、`upstream_error/50201`、`llm_paused|db_busy|db_readonly/50301`。

### 3.2 分页
- 所有列表 meta 统一 `total/count/limit/offset/has_more/total_scope/as_of`（旧客户端使用的兼容计数键在受影响列表继续保留同值；实现见 `app/main.py::_page_meta`）。
- exact：`has_more = offset + count < total`。search：`truncated=true` 时 `total_scope=lower_bound` 且 `has_more=true`；`data.count` 为 groups[].items 实际渲染总数；分组封顶或 count<total 时保守 has_more。
- favorites/history 的 total 与 rows 使用相同 `JOIN analyzed_articles`，孤儿收藏/历史不再造成 total 大于可浏览项。
- `GET /v1/jobs`：支持 `limit/offset/status`（白名单 `queued/running/succeeded/failed/cancelled`，非法 422 `validation_error`）；返回 `meta`。

### 3.3 批量收藏删除 `POST /v1/me/favorites/batch-delete`
- 登录用户限定；body `{"article_ids":[...]}` 1..100（>100 → 42203 `batch_too_large` details；空/非数组/非字符串 → 42201 `validation_error`）；按首次出现去重。
- 单连接 `BEGIN IMMEDIATE` 单事务；查询当前用户已有收藏、批量 DELETE、统计同 JOIN `favorite_total`、写一条脱敏审计（`action=favorite.batch_remove`、`target=count=N`、detail 仅数量，不含 ID 列表/标题/正文）并提交；任何异常整批回滚。
- 响应 data：`requested_count/unique_count/removed_count/not_removed_count/failed_count/favorite_total/idempotent_replay/results[]`；meta：`favorite_total/count`；每项 `article_id/status/removed/removed_count/code/retryable`。
- 不存在/非本人收藏一律 `already_absent` + `not_favorited`，不删除/不泄露他人；invalid ID 逐项 invalid 不阻塞其余。
- DB 忙 → 503 `db_busy`（Retry-After 1，retryable true）；只读 → 503 `db_readonly`（Retry-After 60，retryable false）；错误响应无部分 results。
- `Idempotency-Key` 命中重放原 results/count（`idempotent_replay=true`、`Idempotent-Replayed: true`）；同 key 不同 body → 409 `idempotency_key_conflict`；过期后可重新执行。

### 3.4 幂等键
- 作用域 `(actor, method, route template, key)`：actor 为登录 `u:<user_id>` 或服务 key 的 `key:<sha256(api_key)>`（不存明文 key）；请求头 8–128 位可见 ASCII，非法 400 `bad_request`。含资源 ID 的路由（`/v1/articles/{article_id}/checklist`、`/v1/admin/users/{user_id}/reset-password`）使用路由模板作为 route，并把 `article_id`/`user_id` 一并纳入请求 hash，因此同 key 跨不同资源返回 409 `idempotency_key_conflict`，不会把 A 资源响应重放给 B。
- 默认 TTL 24h（`IDEMPOTENCY_TTL_SECONDS`）；查找/写入与业务同事务；过期按未命中并清理；`prune` 清理过期行。
- 覆盖：`POST /v1/jobs`（含终态后重放同一 job_id；首次 202 data `idempotent_replay=false`、重放 true+header，不新建/不重复 LLM）、`POST /v1/articles/{id}/checklist` 且 `force=true`（重放原清单，不重复调用生成器；拿到全局锁后、调用生成器前再次幂等复查，保证并发同 key 只生成一次）、`POST /v1/me/favorites/batch-delete`、`POST /v1/admin/users`、`POST /v1/admin/users/{id}/reset-password`、改密。
- 临时密码：管理员创建（未显式传密码）/重置密码仅首次响应返回临时密码；表内 response_json 脱敏为 `temporary_password:null`+`temporary_password_redacted:true`+`temporary_password_only_once:true`+`replayed:true`，重放不二次重置；测试断言临时密码明文不在 idempotency_keys 中。
- `POST /v1/auth/login` 明确不可重放（同 key 两次仍新建会话/返回不同 token）。

### 3.5 历史单写
- `GET /v1/articles/{article_id}` 保持后端自动 `record_history` 为正常流程唯一写 owner（默认 true，沿用独立连接/200ms busy_timeout/失败静默）；新增 query `record_history=false`（含 0）跳过。
- 详情响应 additively 返回 `content`（映射 `body`）、`raw_content`（映射 `body`）、`images`（默认 `[]`）以对齐 `wp9-contract-v2/article-detail.json`，同时保留既有 `body`/`body_html`/其他字段。
- `POST /v1/me/history` 保留兼容/显式回补；upsert 不产生重复行。
- Web/Android 仓未在本任务修改；客户端按 v2 契约移除 Android 额外 POST 的动作由客户端 owner 负责。

## 4. 迁移与兼容

- `idempotency_keys` 为新表，`init_db()` 通过 `SCHEMA_SQL CREATE TABLE IF NOT EXISTS` 自动创建；索引由 `_POST_MIGRATION_SQL` 创建并纳入 `_REQUIRED_INDEXES`/只读 schema 检查，无需 ALTER 旧表、不改变既有 schema 版本语义。
- 旧库/只读部署：可写启动一次即补建新表/索引；只读且缺少新表的旧库会按既有只读 schema 检查明确报错（需先可写启动迁移），与既有只读迁移策略一致。
- 幂等键只影响带 `Idempotency-Key` 的写请求；未带 key 的旧客户端保持原自然幂等行为（batch-delete 旧客户端不存在，404 时客户端可按设计回退单条删除；本服务实际已提供新端点）。
- 旧顶层错误/旧响应字段/旧 STATS/旧 jobs status 语义均保留；新增字段均为 additive。
- `IDEMPOTENCY_TTL_SECONDS` 已加入仓库 `.env.example` 与 `docker-compose.yml` 环境白名单；生产环境变量/容器/DB 未修改。

## 5. 测试与门禁结果（隔离临时库，本机）

在 `E:\news-insight`、`.venv` 下执行；PowerShell 命令中删除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY`（大小写）后运行 Python 进程：

| 门禁 | 命令 | 结果 |
|---|---|---|
| 全量 pytest | `.\.venv\Scripts\python.exe -m pytest -q` | **1036 passed**，197.34s；基线为 992 tests，新增 44 个 WP9 测试（6 个新测试文件） |
| ruff | `.\.venv\Scripts\ruff.exe check .` | **All checks passed!** |
| mypy | `.\.venv\Scripts\mypy.exe` | **Success: no issues found in 80 source files** |
| YAML lint | `.\.venv\Scripts\python.exe tools\yaml_lint.py` | **all 2 YAML files parsed** |

定向验证（修复后）：`tests/test_wp9_*.py` + `test_wire.py` + `test_wp2_seq.py` + `test_wp2_observability.py` + `test_jobs_prune.py` 共 **111 passed**（37.44s）。首轮实现后全量 1025 passed/1 failed（既有脱敏测试要求 /v1/analyze 502 保留异常类名），恢复消息后首轮全量 1026 passed；独立审查后按 Must/Should 修复并补充 10 个回归测试，全量 **1036 passed**。

## 6. 未验证 / 残余 / 偏差

- **未做真实生产/隔离 staging 服务端到端联调**：仅 TestClient + 临时 SQLite；未向生产发请求、未在生产或 staging 迁移/部署/重启。客户端 Web/Android 对 v2 fixture 的消费测试由客户端仓库 owner 执行，本任务未修改客户端。
- **未跑真实 24h TTL 等待**：通过直接改 `expires_at` 与 `prune()` 验证过期重执行/清理；`IDEMPOTENCY_TTL_SECONDS` 环境变量解析已通过 settings 实现，但未做跨进程 TTL 计时集成测试。
- **未做真实多进程/多 worker 长时压测**：已新增同 key 并发回归（checklist force 锁后复查、batch-delete 单事务、跨 JobManager jobs、admin reset）；并发回归用线程 + 临时 SQLite 近似，未在真实 uvicorn 多 worker/长时压测下验证。SQLite 单写者 + `BEGIN IMMEDIATE` + 唯一主键提供串行化基础。
- **未覆盖** `POST /v1/analyze`、admin sites 代理、历史/通知等所有其他写端点的 Idempotency-Key（设计标注为 P1/未确认；`POST /v1/analyze` 仍依赖锁与客户端不自动重试）；admin sites 跨服务非原子问题仍为设计 OPEN-12。
- `/v1/analyze` 502 已按审查 S4 统一为 HTTP 502 + `upstream_error`/50201 + 安全文案，不再返回异常类名；`test_wp2_observability.py` 已更新为断言 `RuntimeError` 不在响应内且秘密/正文/prompt 标记不泄露。checklist force 并发同 key 现在只生成一次；LLM 返回后、事务提交前进程崩溃的极小窗口仍未由现有 DB 事务消除，属已记录残余风险。
- **search 截断测试**通过 monkeypatch `_CANDIDATE_LIMIT=1` 验证 `lower_bound/has_more`，未在 2000 候选规模上重复规模基准（WP6/WP8 范围）。
- **只读真实文件系统写入**：批删只读场景以 monkeypatch 抛 `OperationalError('attempt to write a readonly database')` 验证映射/回滚；未更改实际文件权限；既有只读部署测试仍覆盖连接层只读行为。
- **checklist 幂等键只在 force=true 时生效**（按设计与任务要求）；非 force 请求即使带 key 也不缓存。
- 本报告写入 `E:\news\docs\implementation-reports\` 是任务明确要求的交付路径；除此之外未修改 `E:\news` 下其他文件。

## 7. 结论

- WP9 后端范围已实现并通过本机全量 pytest/ruff/mypy/YAML lint；未触碰生产、未 commit/push/reset/clean，未改 Web/Android 仓。
- 证据路径：本报告；实现与测试见 `E:\news-insight\app\{wire,main,db,accounts,auth,jobs,prune,settings,idempotency,batch_api}.py` 与 `E:\news-insight\tests\test_wp9_*.py`。


## 8. 独立审查修复记录（2026-12-31 晚，审查结论 FAIL → 修复）

审查报告：`E:\news\docs\implementation-reports\wp9-backend-review.md`（2 Must + 6 Should）。

### Must 修复
- **M1 顶层 msg/details 优先级**：`app/wire.py::error_body` 改为顶层非空 `msg` 优先于 `error.message`、顶层非 null `details` 优先于 `error.details`，嵌套 error 只作缺省回填；顶部 code/data 仍保留旧顶层。新增回归：
  - `test_wp9_contract.py::test_top_level_msg_and_details_take_priority_over_nested_error` 直接覆盖 `error-400-msg-priority.json`（归一后 msg/error.message 均为“顶层 msg 优先”）与自定义混合顶层/嵌套冲突（TOP-MSG/TOP details 保留，不丢）。
  - `test_wp9_contract.py::test_error_machine_codes_match_frozen_contract` 改为断言归一后顶层 `msg` 等于 fixture 顶层 msg、details 遵循顶层非 null 优先、`error.message==最终 msg`（修复原先掩盖问题的 `normalized.msg == normalized.error.message` 弱断言）。
- **M2 并发 checklist force 重复生成**：`app/main.py::generate_article_checklist` 在成功获取 `analyze_lock` 后、调用 `checklist_service.build_for_input` 前对 `ctx` 再做一次事务内 `idempotency.lookup`（force=true 同样复查）；命中即释放锁/返回重放响应，不再调用生成器。新增回归 `test_wp9_idempotency.py::test_checklist_force_concurrent_same_key_builds_once`：按审查探针交错（B 锁外 lookup miss 后阻塞至 A 完成释放锁）运行，断言生成器只调用 1 次、A 首次 200、B 200 + `Idempotent-Replayed: true` 且 generated_at/items 一致、`idempotency_keys=1`。

### Should 修复
- **S1 RETENTION_DAYS<=0 清理**：`app/prune.py` 将幂等键 TTL 清理与业务保留期解耦，新增 `_idempotency_cleanup(settings, dry_run)`；`retention<=0` 早退路径也执行清理（dry-run 只读统计 `idempotency_keys_pruned`）；正常 dry-run 结果同样附带该计数；`_DRY_RUN_TABLES` 保持不变以避免旧库缺表预览回归。新增 `test_wp9_batch_delete.py::test_prune_zero_retention_still_cleans_expired_idempotency_keys`（dry-run 报 1 且不删，真实 `days=0` 删过期保留未过期）。
- **S2 article-detail 字段对齐**：`app/main.py::article_detail` 在详情响应 additively 补 `content`（映射 `body`）、`raw_content`（映射 `body`）、`images`（默认 `[]`），保留既有 `body`/`body_html`；新增真实路由契约测试 `test_wp9_contract.py::test_live_success_shapes_match_frozen_fixtures` 断言 `wp9-contract-v2/article-detail.json` 的全部 data 字段在真实响应中存在且 `content==body`、`raw_content==body`、`images` 为 list。
- **S3 非 JSON 错误安全文案**：`app/wire.py` 增加状态码安全文案映射；非 JSON 错误响应只返回固定安全文案（长度有界），服务端仅记录 method/path/status/bytes，不回显原文本/HTML/堆栈。新增 `test_wp9_error_envelope.py::test_non_json_error_uses_safe_bounded_message`（502 纯文本含 Traceback/secret/内部路径，响应仅“上游服务暂时不可用”且 marker 不在响应内）。
- **S4 /v1/analyze 502 契约统一+脱敏**：`app/main.py` 分析未处理失败改为 HTTP 502 + `upstream_error`/50201 + `retryable=true` + `分析失败，请稍后再试`，移除异常类名；更新 `tests/test_wp2_observability.py` 精确断言 50201/upstream_error/安全文案且 `RuntimeError` 与秘密/正文/prompt marker 均不出现（测试未弱化，收紧为不得泄露类名）。
- **S5 幂等作用域路由模板**：`app/main.py` checklist/admin reset 的 idempotency route 改为路由模板（`/v1/articles/{article_id}/checklist`、`/v1/admin/users/{user_id}/reset-password`），并把 `article_id`/`user_id` 纳入请求 hash；同 key 跨资源返回 409 conflict，不把 A 资源响应重放给 B，也不重复执行 B。新增 `test_wp9_idempotency.py::test_idempotency_route_template_scopes_conflict_across_resources`；README/AGENTS 同步说明。
- **S6 真实路由契约与并发回归**：
  - `test_wp9_contract.py` 新增 2 个真实 TestClient 契约测试：`test_live_error_routes_match_frozen_error_expectations` 对照 20 个错误 fixture 中的真实可达路由（401/403/404 文章/清单/作业/409 不适用/不可恢复/锁/幂等冲突/422 校验/批量超限/429 限流/队列满/500/503 db_readonly/db_busy/llm_paused/400 bad_request），断言 status/顶层 code/机器码/retryable/retry_after/Retry-After 头均与 expectations 相符；`test_live_success_shapes_match_frozen_fixtures` 校验真实分页 meta、详情字段、历史写入/record_history=false、batch-delete 成功/重放与 jobs submit 成功/重放。
  - `test_wp9_idempotency.py` 新增 5 个并发/隔离回归：checklist force 并发、batch-delete 并发同 key（删一次+一次重放+审计 1 行）、跨 JobManager jobs 并发同 key（仅 1 job/1 replay）、admin reset-password 并发同 key（仅一次重置/临时密码仅首次返回）、跨资源 route template 冲突。

### 修复后门禁实跑
- 定向：上述文件 + wire/wp2_seq/wp2_observability/jobs_prune 共 **111 passed in 37.44s**。
- 全量：`python -m pytest -q`（清代理变量）**1036 passed in 197.34s**（新增 10 个回归测试；既有 1026 全部保留，`test_wp2_observability` 按 S4 收紧）。
- ruff：**All checks passed!**；mypy：**Success: no issues found in 80 source files**；yaml_lint：**all 2 YAML files parsed**。
- 约束：未 commit/push/reset/clean、未触碰生产、未改 Web/Android、未弱化既有断言（仅按 S4 更新既有 502 测试意图）。


## 9. 真实隔离 API E2E 契约差异修复（2027-01-01）

- **差异**：真实隔离 API E2E 434 项仅 1 项失败——`POST /v1/auth/login` 密码错误返回 401 时缺少 `WWW-Authenticate: Bearer`（`wp9-contract-v2/error-401.json` headers 要求；鉴权中间件 401 已有该头）。
- **根因**：`app/main.py` 登录失败分支使用的 `wire.http_error(401, ...)` 未传 `headers`。
- **修复**：在 `app/wire.py::http_error` 统一为所有 `status == 401` 补齐 `WWW-Authenticate: Bearer`（若调用方未显式提供，大小写不敏感检查），覆盖登录未知用户/密码错误/锁定/禁用账号及 `_current_user` 的 401；不改变错误体、状态码、业务码与 retryable。
- **回归测试**：
  - `tests/test_wp9_error_envelope.py::test_all_401_responses_include_www_authenticate_bearer`：未知用户登录 401、存在用户密码错误 401、服务 key 访问需登录端点 401 均断言 `WWW-Authenticate: Bearer` + 统一错误体。
  - `tests/test_wp9_contract.py::test_live_error_routes_match_frozen_error_expectations`：真实路由错误密码登录 401 对照 `error-401.json` expectations，并断言响应头 `WWW-Authenticate: Bearer`。
- **门禁实跑**（清代理变量，Python 进程内无 proxy 环境）：
  - WP9 定向（error_envelope/idempotency/contract/wire/accounts_api）：**53 passed in 45.78s**。
  - WP9 测试收集：**45 tests**（6 个文件）。
  - 全量 pytest：**1071 passed in 344.39s**（当前工作区同时包含其他任务的并行新增测试；本次修复未弱化任何既有断言）。
  - ruff：**All checks passed!**；mypy：**Success: no issues found in 82 source files**；yaml_lint：**all 2 YAML files parsed**。
- **约束**：只修改 `E:\news-insight\app\wire.py`、测试文件与本报告；未 commit/push/reset/clean，未触碰生产，未改 Web/Android。


