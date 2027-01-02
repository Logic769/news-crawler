# WP9 跨客户端共享契约 fixture v2

- **契约版本**：`2026-12-31.2`（`expectations.json.schema_version = 2`）
- **状态**：frozen（冻结候选，供 WP9 集成与 Web/Android 合约测试消费）
- **权威目录（唯一真源）**：`E:\news\docs\implementation-reports\wp9-contract-v2\`
- **待镜像目录（本轮不修改）**：
  - Web：`E:\insight-web\tests\fixtures\contract-v2\`
  - Android：`E:\androidapp\app\src\test\resources\contract-v2\`
- **旧契约**：`E:\news\docs\implementation-reports\wp9-contract\`（26 JSON + README）保持冻结，不修改、不重命名；v2 使用新目录、新文件名。
- **设计依据**：`E:\news\docs\implementation-reports\wp9-contract-design.md`（§3–§7）、`wp1-implementation-report.md`（recovery / embedding_coverage / semantic_status / fallback 字段）、`wp1-reconciliation-report.md`、`2026-12-31-system-wide-optimization-handoff.md`（WP9、§2、§4）。
- **数据声明**：所有 ID、标题、正文、URL、时间与计数均为合成脱敏示例（如 `demo-art-0001`、`demo_source_a`、`https://example.com/`），不来自生产数据、真实用户、密钥或任何私有配置；不包含 token、密码、手机号、邮箱或真实正文。

---

## 0. 快速校验

在本目录执行（Node.js 18+）：

```powershell
Set-Location E:\news\docs\implementation-reports\wp9-contract-v2
node verify.mjs
```

校验内容：

1. 目录内所有非 `manifest.sha256` 文件是否都在 `manifest.sha256` 中且 SHA-256 一致（多文件、缺文件、哈希不符均失败）；
2. 所有 `.json` 文件可解析；
3. `expectations.json` 是否引用每个 fixture 且引用的文件都存在；
4. 每个错误 fixture 的 `http_status` / 顶层业务码 / `error` 对象 / `retryable` / `retry_after_*` / `Retry-After` 头 / `recovery_class` 与期望一致；
5. 分页 `total/count/limit/offset/has_more/total_scope`、搜索字段与来源标记、批量删除计数恒等式、job `deriveJobViewState` 与 `recovery` 字段一致。

成功输出包含 `{"ok": true, ...}` 与 `ALL CHECKS PASSED`，退出码 0；任何不一致退出码非 0 并列出问题。修改任何文件后必须重新生成 `manifest.sha256` 再校验。

---

## 1. 目录与文件清单

共 44 个 fixture JSON + `expectations.json` + `README.md` + `verify.mjs` + `manifest.sha256`（manifest 覆盖除自身外的全部 47 个文件）。

| 主题 | 文件 | 说明 |
|---|---|---|
| 索引 | `expectations.json` | 所有 fixture 的端点、HTTP 状态、断言、recovery_class、分页/批量/job/搜索期望、幂等与历史 owner 规则 |
| 校验 | `verify.mjs` | 零依赖 Node 校验脚本（manifest、JSON、expectations 与契约不变量） |
| 清单 | `manifest.sha256` | `<sha256小写hex><两个空格><相对文件名>`，按文件名升序；不含自身 |
| 列表 | `articles-list.json` | `GET /v1/articles`，`total_scope=exact`、`has_more=false`、`as_of` |
| 列表 | `favorites-list.json` | `GET /v1/me/favorites`，`total_scope=exact`、`has_more=true`（total>count） |
| 列表 | `history-list.json` | `GET /v1/me/history`，`total_scope=exact` |
| 详情 | `article-detail.json` | `GET /v1/articles/{id}`，含 `is_favorite=true` 与合成正文；历史单写 owner 见 §7 |
| 搜索 | `search-keyword-exact.json` | keyword 精确分页，`semantic_status=not_requested` |
| 搜索 | `search-keyword-truncated.json` | keyword 截断，`total_scope=lower_bound`、`has_more=true` |
| 搜索 | `search-semantic-truncated.json` | 语义候选截断，`semantic_candidates_truncated=true` |
| 搜索 | `search-semantic-fallback.json` | 语义回退关键词，`semantic_status=fallback`、`fallback_reason` |
| 搜索 | `search-semantic-updating-complement.json` | 语义索引更新中 + 有界关键词补集（`retrieval=keyword_complement`） |
| 搜索 | `search-hybrid-truncated.json` | hybrid：语义候选未截断但关键词侧截断 |
| 批量 | `batch-delete-success.json` | `POST /v1/me/favorites/batch-delete` 200，含 removed/already_absent/invalid |
| 批量 | `batch-delete-replay.json` | 同 Idempotency-Key 重放，`idempotent_replay=true` |
| 批量 | `batch-delete-error-503.json` | 整批回滚 503 `db_busy` + `Retry-After: 1` |
| 任务 | `jobs-queued.json` / `jobs-running-progress.json` / `jobs-succeeded.json` | queued / running / succeeded |
| 任务 | `jobs-succeeded-partial.json` / `jobs-succeeded-degraded.json` | 旧 `status=succeeded` + `partial/degraded` 标志 |
| 任务 | `jobs-paused-budget.json` / `jobs-paused-circuit.json` | 旧 `status=queued` + `error_category` 派生 paused |
| 任务 | `jobs-failed.json` / `jobs-cancelled.json` | failed / 保留的未来显式 cancelled |
| 任务 | `jobs-submit-accepted.json` / `jobs-submit-replay.json` | `POST /v1/jobs` 202 首次与同 key 同 payload 重放 |
| 错误 | `error-*.json`（20 个） | 400/401/403/404/409/422/429/500/503 及旧形状兼容，统一 `{http_status,headers,body}` |

错误 fixture 明细见 §2.4；每个文件的断言以 `expectations.json` 为准。

### 文件形状（两种）

- **成功/分页/搜索/批量/job 响应**：纯响应信封 `{code,msg,data,meta?}`；HTTP 状态与响应头记录在 `expectations.json`（如 202、`Idempotent-Replayed`）。客户端测试按 `expectations.json` 中对应条目的 `http_status`/`headers` 使用。
- **错误 fixture**：`{"http_status": <int>, "headers": {...}, "body": <错误响应体>}`，与旧 v1 错误 fixture 形状一致。

---

## 2. 通用响应契约

### 2.1 成功信封

```json
{ "code": 0, "msg": "ok", "data": {}, "meta": {} }
```

- `code=0`、`msg="ok"` 表示成功；`data` 必须存在（数组/对象/null），`meta` 可选。
- 分页列表把分页字段放在 `meta`；搜索把分页与语义状态字段放在 `data`（与现网 API 一致，见 §6）。

### 2.2 错误信封（兼容旧顶层 + additive `error` 对象）

HTTP >= 400 时响应体同时包含：

```json
{
  "code": 42901,
  "msg": "待处理作业过多，请稍后再试",
  "data": null,
  "details": null,
  "error": {
    "code": "too_many_jobs",
    "status": 429,
    "message": "待处理作业过多，请稍后再试",
    "details": null,
    "retryable": true,
    "retry_after_seconds": 2,
    "retry_after_at": "2026-12-31T08:00:02.000Z"
  }
}
```

| 位置 | 字段 | 说明 |
|---|---|---|
| 顶层（旧客户端可读） | `code` | 5 位整数业务码（见 §2.4），未知旧客户端可忽略 |
| 顶层 | `msg` | 用户安全短消息 |
| 顶层 | `data` | 固定 `null` |
| 顶层 | `details?` | 参数校验/结构化上下文；不含 stack/SQL/密钥/正文 |
| `error` | `code` | 稳定 snake_case 机器码；客户端分类与埋点优先使用 |
| `error` | `status` | HTTP 状态码（与响应状态一致） |
| `error` | `message` | 用户安全文案（一般与 `msg` 一致；顶层 `msg` 仍优先展示） |
| `error` | `details?` | 同顶层 `details`，可缺省或 `null` |
| `error` | `retryable` | 布尔；`false` 时即使 503 也不得自动重试（含 GET） |
| `error` | `retry_after_seconds?` | 非负整数；存在等待时间时给出 |
| `error` | `retry_after_at?` | RFC3339 UTC 时间；与 `retry_after_seconds` 对应 |
| 响应头 | `Retry-After` | 有等待时间时与 `error.retry_after_seconds` 一致；客户端等待计算头优先 |

规则：

- **消息优先级（两端一致）**：顶层 `msg` > `error.message` > 旧 FastAPI `detail` > 按 HTTP 状态兜底文案。
- **details 优先级**：顶层 `details`（非 null）> `error.details` > FastAPI `detail` 数组。
- **兼容旧形状**：客户端必须仍能解析（a）只有顶层 `{code,msg,data,details?}`（`error-legacy-top-level-404.json`）；（b）只有旧 `{error:{code,status,message,details,retryable}}`（`error-422-legacy-error-object.json`）；（c）只有 FastAPI `{detail:[...]}`（`error-422-fastapi-detail.json`）。新服务端输出以顶层 + `error` 为主。
- **禁止透出**：traceback、SQL、provider 原始响应、内部 URL、密钥、个人敏感信息；`error.details` 同样受限。
- **写请求重试**：任何写请求（POST/PUT/PATCH/DELETE）默认不自动重试；只有用户显式操作或复用同一 `Idempotency-Key` 时才允许有界重试。

### 2.3 `recovery_class` 映射（两端必须给出同一分类）

| recovery_class | 触发 | 用户动作 | 自动重试 GET | 自动重试写 |
|---|---|---|---|---|
| `reauth` | 401 / `unauthorized` | 会话过期，重新登录 | 否 | 否 |
| `permission` | 403 / `permission` | 无权限，联系管理员 | 否 | 否 |
| `not_found` | 404（article/checklist/job 按业务码细分） | 内容不存在/已下线，返回列表 | 否 | 否 |
| `conflict` | 409（lock/not_applicable/job_not_resumable/idempotency_key_conflict） | 状态已变化/操作冲突；刷新后重试或说明不可恢复 | 否 | 否 |
| `validation` | 400 / 422（含 batch_too_large） | 指出字段/批量上限/无效项，修正后由用户重提 | 否 | 否 |
| `retry_wait` | 429/503/504 且 `retryable=true` 且有 `retry_after_seconds` | 显示服务繁忙/暂停与等待秒数；写需用户确认或复用幂等键 | 有界（遵循 Retry-After，受上限约束） | 否（仅用户确认/同 key） |
| `retry_later` | 其他 5xx/网络/超时，或无等待时间的临时失败，或 `retryable=false` 的 5xx | 保留已加载/已提交状态并允许手动重试 | 仅 `retryable=true` 时有限退避 | 否 |
| `none` | 2xx 且 code=0 | 成功 | — | — |

补充：`error-429-no-retry-after.json` 无 `Retry-After` 且 `retryable=false`，不自动重试；`error-503-not-retryable.json` 虽有 `Retry-After: 60` 但显式 `retryable=false`，不得自动重试（含 GET）。`error-500.json` `retryable=true` 仅允许 GET 有限退避，写请求仍不自动重试。

### 2.4 错误 fixture 与机器码/业务码

| fixture | HTTP | 顶层 code | `error.code` | recovery_class | retryable | retry_after | 备注 |
|---|---:|---:|---|---|---|---|---|
| `error-400-msg-priority.json` | 400 | 40001 | `bad_request` | validation | false | — | 顶层 `msg` 必须优先于 `error.message` |
| `error-401.json` | 401 | 40101 | `unauthorized` | reauth | false | — | 头 `WWW-Authenticate: Bearer` |
| `error-403.json` | 403 | 40301 | `permission` | permission | false | — | |
| `error-404-article.json` | 404 | 40401 | `article_not_found` | not_found | false | — | |
| `error-404-checklist.json` | 404 | 40402 | `checklist_not_found` | not_found | false | — | |
| `error-404-job.json` | 404 | 40403 | `job_not_found` | not_found | false | — | |
| `error-409-lock.json` | 409 | 40901 | `checklist_locked` | conflict | false | — | 正在生成，用户可稍后手动重试 |
| `error-409-not-applicable.json` | 409 | 40902 | `checklist_not_applicable` | conflict | false | — | |
| `error-409-job-not-resumable.json` | 409 | 40903 | `job_not_resumable` | conflict | false | — | |
| `error-409-idempotency-conflict.json` | 409 | 40904 | `idempotency_key_conflict` | conflict | false | — | 同 key 不同 body；不执行、不重试 |
| `error-422-details.json` | 422 | 42201 | `validation_error` | validation | false | — | `details` 数组（loc/msg/type） |
| `error-422-batch-too-large.json` | 422 | 42203 | `batch_too_large` | validation | false | — | `details:{max_batch:100,requested:101}` |
| `error-429-retry-after.json` | 429 | 42901 | `too_many_jobs` | retry_wait | true | 2s + at | 头 `Retry-After: 2` |
| `error-429-no-retry-after.json` | 429 | 42901 | `rate_limited` | retry_later | false | — | 无 Retry-After 不自动重试 |
| `error-500.json` | 500 | 50001 | `internal_error` | retry_later | true | — | GET 可有限退避；写不自动 |
| `error-503-retry-after.json` | 503 | 50301 | `llm_paused` | retry_wait | true | 60s + at | 头 `Retry-After: 60` |
| `error-503-not-retryable.json` | 503 | 50301 | `db_readonly` | retry_later | false | 60s + at | 显式 false 压制自动重试 |
| `batch-delete-error-503.json` | 503 | 50301 | `db_busy` | retry_wait | true | 1s + at | 整批回滚，无部分 results |
| `error-422-fastapi-detail.json` | 422 | — | — | validation | false | — | 仅 `detail` 数组（旧形状） |
| `error-422-legacy-error-object.json` | 422 | — | `validation_error` | validation | false | — | 仅旧 `error` 对象，无顶层 envelope |
| `error-legacy-top-level-404.json` | 404 | 40401 | — | not_found | false | — | 仅旧顶层 envelope，无 `error` 对象 |

> 新增 fixture 专属机器码（`checklist_locked`、`batch_too_large` 等）与 §2.4 映射需与 WP9 后端集成同步；旧客户端只读顶层 `code/msg` 仍可用。

---

## 3. 分页契约：exact vs lower_bound

所有列表分页响应冻结以下字段（additive）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `total` | int | 命中总数；语义由 `total_scope` 限定 |
| `count` | int | 本页 `data` 实际返回条数；search 为 `groups[].items` 实际渲染总条数 |
| `limit` / `offset` | int | 当页分页参数（search 同样给出 `offset`，可为 0；建议统一存在） |
| `has_more` | bool | exact 时 `offset + count < total`；lower_bound/截断时保守为 `true`（除非确定无更多） |
| `total_scope` | string | 仅 `"exact"` 或 `"lower_bound"` |
| `as_of?` | string | RFC3339 UTC 生成时刻；articles 必有，其他列表 additive |

规则与兼容：

- `GET /v1/articles`：`total_scope=exact`，`total` 与列表同筛选的 COUNT。
- `GET /v1/search`：`truncated ? "lower_bound" : "exact"`；`truncated=true` 时 `total` 只是候选范围下界，UI 必须提示“结果可能不完整/还有更多”，不能宣称精确总数。旧 v1 的 `total_scope="candidate"` 仅作为 `lower_bound` 兼容别名读取，新响应不再输出 `candidate`。
- `GET /v1/me/favorites`、`GET /v1/me/history`：为 `exact`，但前提是 `total` 与数据行使用同一 JOIN 口径（修复孤儿收藏/历史导致 total 漂移）；fixture 中 favorites `total=3,count=2,has_more=true` 就要求客户端按这个口径消费。
- `total_scope` 缺失：旧客户端按旧逻辑展示；新客户端不得宣称精确共 N 条，宜按“至少 N 条/可能更多”处理。
- 缺失/未知 `total_scope` 不崩溃；未知值按 `lower_bound` 保守处理。

fixture：`articles-list.json`（exact, has_more=false）、`favorites-list.json`（exact, has_more=true）、`history-list.json`（exact）。搜索分页见 §6。

---

## 4. Job 状态契约与 WP1 recovery

### 4.1 服务端旧 `status` 不变；客户端派生 `view_state`

- 服务端持久 `status` 仅 `queued | running | succeeded | failed`；`cancelled` 仅为未来显式取消保留（当前无取消接口），**客户端“停止轮询/离开页面”绝不生成 `cancelled`**。
- `partial` / `degraded` 不写入旧 `status`，由 `partial`/`degraded` 布尔字段表达，客户端视图分别显示为 `partial` / `degraded`，不得当完全成功。
- `paused` **不写入旧 `status`**：保持 `status="queued"`，由 `error_category`（`budget`/`circuit_open`，客户端纯函数同时兼容 `kill_switch`）或 WP1 `recovery.paused=true` 派生；旧服务无 `recovery` 时按字段兜底。
- 终态：`succeeded`（含 partial/degraded 标志）、`partial`、`failed`、`cancelled`；`queued`/`running`/`paused` 非终态。

客户端纯函数 `deriveJobViewState(job)` 的冻结优先级（Web/Android 同一逻辑、同一 fixture）：

| 优先级 | 条件 | view_state |
|---:|---|---|
| 1 | `status == "cancelled"` | `cancelled` |
| 2 | `status == "failed"` | `failed` |
| 3 | `status == "partial"` 或 (`status == "succeeded"` 且 `partial == true`) | `partial` |
| 4 | `status == "succeeded"` 且 `degraded == true` | `degraded` |
| 5 | `status == "succeeded"` | `succeeded` |
| 6 | `status == "queued"` 且（`recovery.paused == true` 或 `error_category ∈ {budget,circuit_open,kill_switch}` 或（`retry_after_seconds > 0` 且 `error_category` 非空）） | `paused` |
| 7 | `status == "queued"` | `queued` |
| 8 | `status == "running"` | `running` |
| 9 | 其他未知字符串 | `unknown`（原样保留文本，不判终态、不崩溃） |

> 若存在 WP1 `recovery` 对象，客户端可优先用 `recovery.state`（`queued|active|paused|terminal`）辅助提示；但 `view_state` 仍按上表由顶层字段派生，保证旧服务与未知状态不崩溃。

### 4.2 WP1 `data.recovery` 字段（additive，所有 job 返回）

| 字段 | 类型 | 说明 |
|---|---|---|
| `state` | `queued \| active \| paused \| terminal` | 用户可见阶段；暂态 paused；succeeded/failed/cancelled 为 terminal |
| `paused` | bool | 是否暂停（WP1：queued + error_category budget/circuit_open 或暂停类 error 前缀） |
| `reason_code` | string | `""` / `llm_circuit_open` / `budget_limit` / `job_failed`（不透出 provider/stack/error 原文） |
| `reason` | string | 用户安全中文说明 |
| `retry_after` | string\|null | ISO UTC 冷却到期时间（沿用顶层 `retry_after_at`） |
| `retry_after_seconds` | int\|null | 剩余秒数；0 表示冷却已过但作业仍暂停 |
| `next_action` | `none \| wait \| auto_resume \| manual_resume` | 客户端下一步：等待冷却 / 自动恢复（flag 开启且未达上限）/ 管理员手动恢复 / 无 |
| `resume_available` | bool | 当前操作员可调用 `POST /v1/jobs/{id}/resume`（权限仍由服务端校验） |
| `auto_resume` / `auto_resume_enabled` | bool | 本次是否满足自动恢复条件 / 服务端是否开启自动恢复 |
| `auto_resume_attempts` / `auto_resume_max_attempts` / `auto_resume_exhausted` | int/int/bool | 自动恢复已尝试次数、上限与是否耗尽（耗尽后 `next_action=manual_resume`） |

展示要求：不得仅展示内部 `error_category` 或等待一个没有自动行为的倒计时；`paused` 需呈现原因用户文案与下一步（等待/管理员恢复）；`next_action=manual_resume` 时提供手动恢复入口（权限不足时说明联系管理员）；有 `retry_after` 时轮询间隔遵循它（上限 60s），`paused` 不当失败；停止轮询不等于服务端取消。

### 4.3 Job fixtures 断言

| fixture | endpoint / HTTP | 旧 status | 关键字段 | 期望 view_state | recovery 关键断言 |
|---|---|---|---|---|---|
| `jobs-queued.json` | GET /v1/jobs/{id} 200 | queued | progress null | `queued` | state=queued, paused=false, next_action=none |
| `jobs-running-progress.json` | GET 200 | running | progress + attempts | `running` | state=active, paused=false |
| `jobs-succeeded.json` | GET 200 | succeeded | partial=false, degraded=false | `succeeded` | state=terminal |
| `jobs-succeeded-partial.json` | GET 200 | succeeded | `partial=true`, `error_category=partial_failure` | `partial` | state=terminal；UI 必须提示部分完成 |
| `jobs-succeeded-degraded.json` | GET 200 | succeeded | `degraded=true`, result.degraded_stages=["embedding"] | `degraded` | state=terminal；UI 必须提示功能受限 |
| `jobs-paused-budget.json` | GET 200 | queued | error_category=budget, retry_after_seconds=57 | `paused` | paused=true, reason_code=budget_limit, next_action=wait, resume_available=true, auto_resume=true |
| `jobs-paused-circuit.json` | GET 200 | queued | error_category=circuit_open, retry_after_seconds=0 | `paused` | paused=true, reason_code=llm_circuit_open, next_action=manual_resume, auto_resume=false, attempts=1；不得显示虚假自动倒计时 |
| `jobs-failed.json` | GET 200 | failed | error 为用户安全文案 | `failed` | state=terminal, reason_code=job_failed, next_action=none |
| `jobs-cancelled.json` | GET 200 | cancelled（保留） | cancel_requested_at/terminal_reason | `cancelled` | state=terminal；仅服务端显式取消；客户端停止轮询不得生成 |
| `jobs-submit-accepted.json` | POST /v1/jobs 202 | queued | data.idempotent_replay=false | `queued` | 202=已接收，未完成，需轮询；带示例 `Idempotency-Key` |
| `jobs-submit-replay.json` | POST /v1/jobs 202 | queued | `idempotent_replay=true`，同 job_id | `queued` | 同 key 同 payload 重放同 job，不创建第二个；响应头 `Idempotent-Replayed: true` |

> 说明：`jobs-cancelled.json` 为未来显式取消保留；当前后端尚无取消接口且 `job_recovery_view` 未显式处理 `cancelled`，未来实现取消时应让 `recovery.state=terminal`、`paused=false`、`reason_code=""`、`next_action=none`（与 fixture 对齐）。

`data.idempotent_replay` 为 additive 可选字段，旧服务不返回时客户端按首次响应处理；`jobs-submit-replay` 的 job_id 与 `jobs-submit-accepted` 相同（`job-demo-0002`）。

---

## 5. 收藏批量删除（`POST /v1/me/favorites/batch-delete`）

- 请求：`Content-Type: application/json`，body `{"article_ids":["...", ...]}`，非空字符串数组，长度 1..100；服务端按首次出现顺序去重；超限 422 `batch_too_large`（`details:{max_batch:100,requested}`）。
- 语义：单请求单事务（`BEGIN IMMEDIATE`），整批成功或整批回滚；不存在/已删除项不报错；畸形 ID 逐项 `invalid` 不阻塞同批其他 ID；DB 锁/只读等事务级失败返回 503 错误 envelope，**不返回部分 results**，业务数据无变化。
- 审计：一次成功事务写一条（action=`favorite.batch_remove`，仅数量/脱敏信息）。

### 5.1 成功响应字段（`batch-delete-success.json`）

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "requested_count": 4, "unique_count": 3,
    "removed_count": 1, "not_removed_count": 2, "failed_count": 0,
    "favorite_total": 4, "idempotent_replay": false,
    "results": [
      {"article_id":"demo-art-0001","status":"removed","removed":true,"removed_count":1,"code":null,"retryable":false},
      {"article_id":"demo-art-0002","status":"already_absent","removed":false,"removed_count":0,"code":"not_favorited","retryable":false},
      {"article_id":"not a valid id!!","status":"invalid","removed":false,"removed_count":0,"code":"invalid_article_id","retryable":false}
    ]
  },
  "meta": {"favorite_total": 4, "count": 3}
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `requested_count` | int | 原始 `article_ids` 元素数（含重复） |
| `unique_count` | int | 去重后元素数 = `results.length` |
| `removed_count` | int | 本次事务实际 DELETE 行数（真正变更数，非 HTTP 成功数） |
| `not_removed_count` | int | `unique_count - removed_count`（含 already_absent/invalid/failed） |
| `failed_count` | int | `status==failed` 项数；当前单事务 200 恒为 0，预留 |
| `favorite_total` | int | 事务提交后该用户剩余收藏总数（与列表同 JOIN 口径，覆盖本地总数） |
| `idempotent_replay` | bool | true 表示来自 Idempotency-Key 缓存重放；首次 false |
| `results[].article_id` | string | 原样返回（去重后首次出现顺序） |
| `results[].status` | enum | `removed / already_absent / invalid / failed`（failed 预留） |
| `results[].removed` | bool | 该 ID 本次是否实际删除；只有 true 才能本地移除/算已删 |
| `results[].removed_count` | int | 该 ID 实际删除行数 0/1 |
| `results[].code` | string\|null | removed 为 null；否则 `not_favorited` / `invalid_article_id` / `db_busy` 等 |
| `results[].retryable` | bool | 该项是否可重试；already_absent/invalid 为 false |
| `meta.favorite_total` / `meta.count` | int | 与 data 冗余；count 为结果条数 |

### 5.2 重放与幂等冲突

- `batch-delete-replay.json`：同 `Idempotency-Key` + 同 body 重放原响应，`idempotent_replay=true`、`Idempotent-Replayed: true` 响应头，results/计数与首次完全相同。
- `error-409-idempotency-conflict.json`：同 key 不同 body → 409 `idempotency_key_conflict`，`retryable=false`，不执行第二次写，客户端不得自动重试，应视为编程错误/新操作换新 key。
- 无 key 时删除本身自然幂等：第二次同 ID 为 `already_absent`，但会丢失首次 `removed_count/favorite_total`，因此**超时自动重试必须复用同一 key**，否则只能刷新列表对账。
- 事务级失败 `batch-delete-error-503.json`：503 `db_busy`、`Retry-After: 1`、`retryable=true`；整个请求无部分结果；客户端不得先扣总数，使用同 key 有界重试或刷新对账。

### 5.3 客户端断言（`expectations.batch_delete` 冻结）

1. 只对用户明确选择的当前页/集合执行；按 <=100 分块，每块独立 key；不得逐条 `Promise.all` 并发 DELETE 替代批量端点。
2. 收到 200 后：仅 `results[].removed === true` 的项从本地列表移除；用 `data.favorite_total` 覆盖本地总数；`removed_count` 是唯一变更计数依据。
3. `already_absent` 视为已不存在（不显示在列表但不算本次删除）；`invalid` 逐项提示；`failed` 仅在 `retryable=true` 时提供逐项重试（当前 200 不应出现）。
4. 恒等式：`removed_count + not_removed_count == unique_count`；`sum(results[].removed_count) == removed_count`；`results.length == unique_count`。
5. 展示成功/未变更/无效分类，禁止用 HTTP 200 代表全部成功。
6. 503/超时/网络错误：提示“未确认是否删除成功”，不先扣减；同 key 有界重试（遵循 Retry-After）或刷新有效页（末页回退）对账。
7. 服务端未部署批删端点（404/405）时，灰度期回退逐条 DELETE，但必须只按 `removed===true` 扣减并刷新对账；不得把 HTTP 成功直接当删除成功。
8. `results` 缺失/字段缺失不崩溃，未知 status 原样保留并提示，不猜测成功。

---

## 6. 搜索契约（WP1 additive 字段）

搜索响应 `data` 中除既有 `query/mode/matched_tags/terms/sort/groups/total/count/truncated/undated_excluded` 外，冻结以下字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `total_scope` | `exact \| lower_bound` | 分页口径；`truncated=true` 时必须是 `lower_bound` |
| `has_more` | bool | 截断或还有未渲染项时为 true |
| `semantic_status` | `ok \| fallback \| not_requested` | 语义/混合成功=ok；请求语义但回退关键词=fallback；显式 mode=keyword=not_requested |
| `fallback_reason` | string 枚举 | 空串或 `embedding_backend_disabled` / `local_model_unavailable` / `embeddings_missing` / `hybrid_rerank_unavailable` / `semantic_unavailable` / `semantic_error`；不输出异常类型/堆栈/provider 细节 |
| `fallback_message` | string | 用户安全展示文案（回退时有用） |
| `embedding_coverage` | object | `{model,total,covered,missing,coverage,retryable,index_state,runtime_available}`；`coverage=covered/total`（total=0 时为 0）；`index_state`：`ready`（完整）/ `updating`（缺向量或有 retryable 补偿状态）/ `empty`（无 analyzed）；`runtime_available` 当前 runtime 是否可用 |
| `semantic_candidates_truncated` | bool | 仅表示语义候选每类 top-K 截断；与旧 `truncated`（含 hybrid keyword/补集截断）区分 |
| `semantic.candidates_truncated` / `semantic.keyword_truncated` | bool | 分项截断 |
| `semantic.keyword_complement_candidates` / `semantic.keyword_complement_truncated` | int / bool | 纯语义模式下有界关键词补集数量/是否达上限 |
| `semantic.fallback_code` / `fallback_message` / `fallback_reason` | string | 回退时存在；`fallback_code` 与顶层 `fallback_reason` 一致，`fallback_reason` 为人类可读原因 |
| `groups[].items[].retrieval` | `semantic \| keyword \| keyword_complement` | 结果来源；补集项 `relevance.semantic_score=null` |

行为与 UI 断言：

- **纯语义 + 缺失向量**：`embedding_coverage.missing > 0` 时请求内做有界关键词补集（最多 `HYBRID_KEYWORD_TOP`，默认 10）并保留 `index_state="updating"`；请求内不写向量、不回填、不调用付费 LLM。UI 显示“语义索引更新中”，不得把补集项当语义命中。
- **回退**：`semantic_status=fallback` 是可用结果（关键词检索兜底），不是请求失败；UI 展示 `fallback_message`，不要显示内部异常。
- **截断区分**：`truncated=true` 或 `semantic_candidates_truncated=true` 或 `semantic.keyword_truncated=true` 时 UI 必须提示结果可能不完整/还有更多；`truncated=true` 时 `total` 只是下界，不得展示为“共 N 条”的精确总数。
- **分项覆盖**：可结合 `count`、`total`、分组 `count` 与实际渲染条数解释“可浏览数量”；
- **关键词模式**：`semantic_status=not_requested`，可无 `semantic` 块；`embedding_coverage` 仍可存在。

| fixture | mode | semantic_status | truncated | semantic_candidates_truncated | total_scope | embedding_coverage.index_state | 关键断言 |
|---|---|---|---|---:|---|---|---|
| `search-keyword-exact.json` | keyword | not_requested | false | false | exact | ready | 精确分页，has_more=false |
| `search-keyword-truncated.json` | keyword | not_requested | true | false | lower_bound | updating | total 仅下界，UI 提示不完整 |
| `search-semantic-truncated.json` | semantic | ok | true | true | lower_bound | ready | 语义候选截断与结果截断同时显示 |
| `search-semantic-fallback.json` | keyword | fallback | false | false | exact | updating | fallback_reason=local_model_unavailable，UI 显示回退非失败 |
| `search-semantic-updating-complement.json` | semantic | ok | false | false | exact | updating | retrieval 含 semantic 与 keyword_complement，缺向量提示更新中 |
| `search-hybrid-truncated.json` | hybrid | ok | true | false | lower_bound | ready | semantic.keyword_truncated=true，候选未截断 |

---

## 7. 历史写入单一 owner

**决定**：保留“后端详情 GET 自动记录历史”作为唯一正常写入 owner。

- `GET /v1/articles/{article_id}`：已登录用户成功后由后端自动 upsert 历史（并 trim 到 100 条）；预取/后台请求可传 `record_history=false` 跳过（additive 可选参数，默认 true）。
- `POST /v1/me/history`：保留为兼容/显式回补入口，**不是正常详情流程的第二写者**。
- **Web**：只调用详情 GET；详情成功后不得额外 POST `/v1/me/history`（现有 Web 已满足）。
- **Android**：打开详情只触发一次 `GET /v1/articles/{id}`；`ArticleViewModel` 不得在详情成功后启动 `recordHistory` POST；仅显式回补/离线补偿时调用兼容 POST（可带 Idempotency-Key）。
- 后端断言：已登录首次 GET 后历史恰 1 行；连续 GET 仍 1 行且 `viewed_at` 更新；匿名 GET 不写；只读库 GET 仍 200 且不写；显式 POST 仍可写。
- `article-detail.json` 提供含 `is_favorite=true` 与合成正文的详情样例，供两端详情解析与历史单写测试使用。

---

## 8. 幂等键（Idempotency-Key）

- 请求头：`Idempotency-Key: <8..128 可见 ASCII 字符串>`（客户端通常用 UUID；同一个用户动作+超时重试复用同一 key，新动作生成新 key）。
- 作用域：`(actor, method, route template, key)`，TTL 默认 24h；同 key 同 body 重放原响应，不同 body 返回 409 `idempotency_key_conflict`，不重复执行业务写。
- 重点端点：
  - `POST /v1/me/favorites/batch-delete`：重放原 results/计数；同 key 冲突 409（见 §5）。
  - `POST /v1/jobs`：同 key 同 payload 重放同一 job_id（即使首个 job 已终态），不创建第二个 job；不同 payload 409；重放可带 `data.idempotent_replay=true` 和 `Idempotent-Replayed: true`（fixture `jobs-submit-replay.json`）。
  - `POST /v1/articles/{id}/checklist` 且 `force=true`：同 key 只调用一次 LLM。
  - 管理端创建用户/重置密码：不缓存明文临时密码，重放返回 `temporary_password=null`、`replayed=true` 并提示重新生成。
- 客户端规则：写请求默认不自动重试；用户重试/超时不确定时复用同一 key；409 `idempotency_key_conflict` 不自动重试；旧服务忽略 key 时仍依赖自然幂等+刷新对账。

---

## 9. 与旧 `wp9-contract/`（v1）的差异

| 主题 | v1（旧目录，冻结） | v2（本目录） |
|---|---|---|
| 目录 | `wp9-contract/`，三处镜像 `contract/` | `wp9-contract-v2/`，待镜像 `contract-v2/`；旧目录不改 |
| 契约版本 | 未显式版本化 | `expectations.json.contract_version="2026-12-31.2"`，schema_version=2 |
| 错误信封 | 顶层 `{code,msg,data,details?}`；少数 fixture 带旧 `error` 对象；无统一 `error.code`/`retryable`/`retry_after_at` | 顶层旧字段保留 + 每个 HTTP>=400 响应统一 additive `error{code,status,message,details?,retryable,retry_after_seconds?,retry_after_at?}`；`Retry-After` 与 body 一致；新增 recovery_class 断言 |
| 错误机器码 | `checklist_not_found`、`job_not_resumable`、`too_many_jobs` 等零散 | 冻结 20+ 机器码映射（含 `batch_too_large`、`idempotency_key_conflict`、`job_not_found`、`db_busy`、`db_readonly` 等）与 3 种旧形状兼容样例 |
| 分页 meta | 有 `total`，无 `count/has_more/total_scope`；search 旧 `total_scope="candidate"` | 统一 `total/count/limit/offset/has_more/total_scope(exact\|lower_bound)`（`as_of`）；`candidate` 仅作 `lower_bound` 兼容别名 |
| 搜索 | `search-keyword-truncated.json` 仅基础字段 | 6 个搜索 fixture：keyword exact/truncated、semantic truncated/fallback/updating-complement、hybrid truncated；新增 `embedding_coverage`/`semantic_status`/`fallback_*`/`semantic_candidates_truncated`/`semantic.*`/`retrieval` |
| Job | 旧 job fixture 无 `recovery`；paused 无正式样例；partial/degraded 是 status=succeeded + 标志 | 保留旧 status 语义 + WP1 `recovery` 对象；`deriveJobViewState` 9 条优先级；`jobs-paused-budget`/`jobs-paused-circuit` 演示 paused 派生；`jobs-succeeded` 补齐；submit 新增幂等重放样例 |
| 批量收藏删除 | 无 | `batch-delete-success.json`/`batch-delete-replay.json`/`batch-delete-error-503.json`，含每 ID status/removed/removed_count/code/retryable、顶层计数、`favorite_total`、整批回滚与幂等重放/冲突 |
| 幂等键 | v1 未覆盖服务端行为 | 新增 `idempotency` 规则与 `error-409-idempotency-conflict.json`、job replay fixture、batch replay fixture |
| 历史写入 | 仅后台 GET 自动写、Android 额外 POST（未在契约说明） | `history_write_owner` 规则与 `article-detail.json`；后端详情 GET 为唯一正常 owner，Android 删除额外 POST |
| 成功/列表 fixture | `articles-list.json`、`search-keyword-truncated.json` | 新增 `favorites-list.json`、`history-list.json`、`article-detail.json`，articles-list 增加完整分页 meta |
| 索引与校验 | 无 `expectations.json`/`manifest.sha256` | 新增 `expectations.json`、`manifest.sha256`、`verify.mjs`，可自动校验 JSON/哈希/字段不变量 |

v1 的 26 个 JSON + README 继续保留；客户端旧 `contract/` 镜像与测试不在本轮改动范围内。

---

## 10. 客户端消费方式

### 10.1 通用步骤（Web/Android 相同）

1. 先校验镜像目录文件 SHA-256 与 `manifest.sha256` 一致（或直接运行 `node verify.mjs`）；哈希不符即测试失败，禁止修改镜像单侧。
2. 读取 `expectations.json`；遍历 `errors` 验证错误解析/分类，遍历 `pagination` 验证分页 meta，遍历 `search` 验证语义字段，遍历 `batch_delete.fixtures` 验证批量结果，遍历 `jobs` 验证 `deriveJobViewState` 与 `recovery` 字段。
3. 错误 fixture 读取 `http_status/headers/body` 作为响应输入；成功类 fixture 直接读取响应体，`http_status`/`headers` 取 `expectations.json` 对应条目。
4. 所有断言以 `expectations.json` 为单一事实来源，避免两端各写一套期望。

### 10.2 Web（Vitest）伪代码

```ts
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
const DIR = 'tests/fixtures/contract-v2'
const exp = JSON.parse(readFileSync(join(DIR, 'expectations.json'), 'utf8'))

for (const c of exp.errors) {
  const fx = JSON.parse(readFileSync(join(DIR, c.file), 'utf8'))
  const err = parseErrorPayload(fx.body, fx.http_status, { headers: fx.headers })
  expect(err.code).toBe(c.business_code)
  expect(err.machineCode).toBe(c.machine_code)
  expect(err.retryable).toBe(c.retryable)
  expect(err.retryAfterSeconds).toBe(c.retry_after_seconds)
  expect(classifyRecovery(err)).toBe(c.recovery_class)
}
for (const p of exp.pagination) {
  const body = JSON.parse(readFileSync(join(DIR, p.file), 'utf8'))
  const meta = p.meta_path.split('.').reduce((o, k) => o?.[k], body)
  expect(meta.total_scope).toBe(p.total_scope)
  expect(meta.count).toBe(p.count)
  expect(meta.has_more).toBe(p.has_more)
}
for (const j of exp.jobs) {
  const body = JSON.parse(readFileSync(join(DIR, j.file), 'utf8'))
  const job = normalizeJob(body.data)
  expect(deriveJobViewState(job)).toBe(j.expected_view_state)
  for (const [k, v] of Object.entries(j.expected_recovery)) expect(job.recovery[k]).toBe(v)
}
// batch：resolve results，移除仅 removed===true 项；用 favorite_total 覆盖总数
// search：断言 semantic_status / embedding_coverage / retrieval / truncated 提示
```

### 10.3 Android（JVM，无设备依赖）伪代码

```kotlin
// app/src/test/java/com/xmsb/app/ContractV2Test.kt
val exp = json.parseToJsonElement(resource("contract-v2/expectations.json"))
for (c in exp.errors) {
  val fx = resourceJson("contract-v2/${c.file}") // {http_status,headers,body}
  val err = parseApiError(fx.body.toString(), fx.httpStatus, fx.headers)
  assertEquals(c.businessCode, err.code)
  assertEquals(c.machineCode, err.machineCode)
  assertEquals(c.retryable, err.retryable)
  assertEquals(c.retryAfterSeconds, err.retryAfterSeconds)
  assertEquals(c.recoveryClass, classifyRecovery(err))
}
for (j in exp.jobs) {
  val body = resourceJson("contract-v2/${j.file}")
  val job = parseJob(body.data)
  assertEquals(j.expectedViewState, deriveJobViewState(job))
}
// batch：解析 BatchDeleteResponse，断言 removed/removedCount/favoriteTotal/meta.favoriteTotal
// search：断言 semantic_status / embedding_coverage / retrieval
```

### 10.4 兼容/灰度注意点

- **新客户端必须兼容旧服务**：缺失 `error` 对象时回退顶层 `msg/code` 与 HTTP 状态；缺失 `retry_after_seconds` 时使用 `Retry-After` 头；缺失 `recovery` 时按 §4.1 字段派生；缺失 `total_scope` 时不宣称精确总数；缺失 `embedding_coverage` 时按旧搜索展示，不崩溃。
- **旧客户端兼容新服务**：顶层 `code/msg/data/details` 与旧 `status` 语义保留；新增字段可忽略。
- **批删端点未部署（404/405）**：临时回退逐条 DELETE，但仅 `removed===true` 才扣减并刷新对账；端点部署后优先批量端点。
- **错误提示**：UI 只展示 `error.message`/`msg` 与 `recovery_class` 对应动作；不展示 `details` 原始堆栈、provider、SQL 或内部字段；422 可展示白名单字段名与批量上限。
- **历史**：Android 移除额外 POST；Web 保持仅 GET；预取请求使用 `record_history=false`。

---

## 11. 镜像计划（本轮不执行）

后续由客户端 owner 在各自仓库创建（本轮只建权威目录，不修改 Web/Android）：

1. `E:\news\docs\implementation-reports\wp9-contract-v2\`（权威，已存在）
2. `E:\insight-web\tests\fixtures\contract-v2\`（复制本目录全部文件，逐字节一致）
3. `E:\androidapp\app\src\test\resources\contract-v2\`（复制本目录全部文件，逐字节一致）

要求：三处所有文件（fixtures、`expectations.json`、`README.md`、`verify.mjs`、`manifest.sha256`）SHA-256 完全相同；客户端测试先对 `manifest.sha256` 校验；任何变更必须在权威目录修改、重新生成 manifest、同步三处，禁止只改镜像。旧 `wp9-contract/` 与两端旧 `contract/` 保持不变，待 WP7/WP8 并行期结束后再评估退役。

---

## 12. 待接入清单（后续任务，不在本 fixture 交付范围）

- **`wp9-contract-tests` / Web**：新增 `tests/contractV2.spec.ts`；镜像 `tests/fixtures/contract-v2/`；实现/接入 `classifyRecovery`、`deriveJobViewState`、批删解析与 UI 行为（仅 removed 项移除、`favorite_total` 对账、invalid 逐项提示、超时同 key 重试、末页回退）。
- **`wp9-contract-tests` / Android**：新增 `ContractV2Test.kt`；镜像 `app/src/test/resources/contract-v2/`；`parseApiError` / `BatchDeleteResponse` / `JobViewState` 与 shared expectations 对齐；`ArticleViewModel` 不再额外 POST recordHistory。
- **`wp9` 后端集成**：统一 `wire.py` 错误 envelope（保留顶层 + 输出 `error` 对象/retry_after）、分页 `count/has_more/total_scope`、`/v1/jobs` 列表 meta（可选）、batch-delete 端点、Idempotency-Key 表与清理、job submit 重放标记、详情 `record_history=false`、search 已由 WP1 输出的字段保持一致；更新 `tests/test_wire.py` 与 API 文档。
- **隔离真实契约 E2E**：使用 disposable staging DB 验证 batch（含 replay/冲突/503 回滚）、错误分类、paused/partial/degraded、历史单写；不以 mock 通过宣称真实服务已验证。
- **生产**：本 fixture 任务未触碰生产、未改业务代码/测试/旧 fixture/配置、未 commit/push。

---

## 13. 维护规则

- 本目录为唯一权威；版本不兼容变更应升 `contract_version`（如 `2026-12-31.3`）或新建目录，旧目录保留。
- 修改任意 fixture/README/expectations 后：重新生成 `manifest.sha256`（覆盖除自身外所有文件，按文件名升序，`<hex>  <name>`），运行 `node verify.mjs` 必须 `ALL CHECKS PASSED`，再同步两端镜像。
- 新增 fixture 必须同步更新 `expectations.json`（文件引用、断言、必要规则），否则 `verify.mjs` 会报未引用/缺失。
- 继续遵守脱敏：只使用合成 ID/标题/正文/时间，不写真实用户、密钥、生产正文或内部 URL。
