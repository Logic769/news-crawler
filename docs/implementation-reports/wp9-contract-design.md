# WP9 跨客户端契约与批量操作 API 设计评估（只读设计稿）

- 报告日期：2026-12-31（Asia/Shanghai）
- 任务：tree=tree-3415291689184691 / task-7（wp9-design 只读设计子任务）
- 作者：wp9-design（只读评估；未改业务代码、测试、数据、生产，未 commit/push；仅新增本文档）
- 代码证据时点：2026-12-31 16:2x–16:3x 只读读取工作区；行号是当时快照。WP1/WP7/WP8 正在并行改动，`main.py`、`db.py`、Web/Android 视图与测试行号可能随其提交漂移，实施前须以最新文件复核。
- 结论依据：`E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP9、§2、§4）、`system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`、`wp9-implementation-report.md`、`wp9-contract/README.md`、`wp9-review.md`、`wp11-client-matrix-report.md`，以及四仓库当前源码。
- 约束：只读评估，不执行生产请求、不运行可能写文件的测试/构建；历史报告中的测试/矩阵数字仅作背景，不代表本设计重新执行过。

## 1. 结论摘要（先看）

1. **现有 `DELETE /v1/me/favorites/{article_id}` 不能作为“安全批量删除”的契约**：单条接口本身是自然幂等的（重复删返回 `removed=false`），但客户端批量删除实际是 N 个独立请求/N 个写事务，存在部分失败、无每 ID 结果、Web 把“HTTP 成功”误当“已删除”（忽略 `removed=false`）、`removed=false` 时总数漂移、SQLite 写放大与无最大批量上限、超时重试无法区分“上一次是否已生效”等风险。
2. **建议 additive 新端点 `POST /v1/me/favorites/batch-delete`**（max 100 ID/请求；单事务 `BEGIN IMMEDIATE`；每 ID 返回 `status/removed/removed_count/code/retryable`；顶层返回 `removed_count/not_removed_count/favorite_total/results`；支持 `Idempotency-Key` 重放）。选择 POST 而非带 body 的 DELETE，避免代理/Retrofit/浏览器对 DELETE body 支持不一致。
3. **历史/通知/管理写评估**：`DELETE /v1/me/history`、`POST /v1/notifications/read-all`、`POST /v1/notifications/{id}/read`、`PUT /v1/me/preferences`、`PATCH /v1/me/profile` 基本是自然幂等（但重试后返回的 `cleared/updated/created/removed` 计数可能变成 0/false，UI 不得据此反向扣减）；`/v1/auth/login`（新建会话）、`POST /v1/admin/users/{id}/reset-password`、`POST /v1/admin/users`（自动生成临时密码）、`POST /v1/articles/{id}/checklist`（`force=true` 调用 LLM）、`POST /v1/jobs`（仅排队/运行中按同 payload 复用）、`POST /v1/analyze` 等**不是自然幂等的**，必须由服务端 `Idempotency-Key` 或客户端禁止自动重试来兜底。当前后端完全没有实现 `Idempotency-Key`（grep 仅见测试/工具/客户端），Web/Android 已发送该头但服务端忽略。
4. **历史写入单一 owner 推荐保留“后端详情 GET 自动 record_history”**：Web 已完全依赖它，Android 额外 POST 造成双写；移除 Android `ArticleViewModel` 的 `recordHistory` 调用即可，保留 `POST /v1/me/history` 作为兼容/显式回补入口（不作为正常详情流程的第二写者）。同时给详情 GET 增加可选 `record_history=0` 供预取/后台请求跳过（可选增强）。
5. **统一错误信封必须 additive 补齐**：保留现有顶层 `{code,msg,data,details?}` 供旧客户端解析，同时在 HTTP>=400（或业务码!=0）响应中补 `error:{code:<机器字符串>,status,message,details?,retryable,retry_after_seconds?,retry_after_at?}`，并让 `Retry-After` 头与 body 一致。现有 `wire.py` 会把路由的 `error` 对象压扁丢失 machine code/retryable/retry_after（`wire.py:76-93`），需修改并同步更新精确断言 `tests/test_wire.py`。
6. **分页契约冻结 `total_scope: exact | lower_bound` + `count` + `has_more`**：`/v1/articles` 为 exact；`/v1/search` 在 `truncated=true` 时 `total` 只是 lower-bound；`/v1/me/favorites`、`/v1/me/history` 当前 `total` 用不带 JOIN 的 COUNT 而数据行 JOIN `analyzed_articles`（`accounts.py:332-343,369-378`），存在 total 大于可浏览项的口径缺陷，须先统一 JOIN 或明确 lower-bound。旧 fixture 的 `total_scope:candidate` 迁移为 `lower_bound`（或客户端按 truncated 兼容别名）。
7. **Job 视图状态冻结为客户端纯函数映射，不改变服务端旧 `status` 语义**：覆盖 `queued/running/succeeded/partial/degraded/paused/failed/cancelled`；`paused` 由 `status=queued + error_category∈{budget,circuit_open,kill_switch}`（或明确 retry_after）派生，要求服务端不把 paused 写入旧 status（保持 WP4 §9.1 兼容）；客户端“停止轮询”永远不等于服务端 `cancelled`。
8. **共享 fixture 采用版本化 v2 目录**：权威副本 `E:\news\docs\implementation-reports\wp9-contract-v2\`；Web 镜像 `E:\insight-web\tests\fixtures\contract-v2\`；Android 镜像 `E:\androidapp\app\src\test\resources\contract-v2\`。旧 `wp9-contract/`（27 文件）冻结留作历史，不在 WP7/WP8 并行期间改其镜像，避免三处 SHA256/测试冲突。

## 2. 现状代码证据（只读快照）

### 2.1 后端 `E:\news-insight`

| 主题 | 证据位置 | 当前行为/风险 |
|---|---|---|
| 收藏列表/新增/删除 | `app/main.py:968-1018` | `GET /v1/me/favorites` 返回 `{data,meta:{total,count,limit,offset}}`；`POST` 先查文章存在再 `accounts.add_favorite`，返回 `{article_id,favorite:true,created}`；`DELETE /v1/me/favorites/{article_id}` 返回 `{article_id,favorite:false,removed}`，HTTP 200 即使 `removed=false`。 |
| 收藏 SQL | `app/accounts.py:301-316` | `add_favorite`: `INSERT ... ON CONFLICT(user_id,article_id) DO NOTHING` 后立即 `conn.commit()`；`remove_favorite`: `DELETE ...` 后 `commit()` 返回 `rowcount>0`。每条收藏写是独立事务；重复删自然幂等但第二次 `removed=false`。 |
| 收藏列表口径 | `app/accounts.py:329-344` | `total = COUNT(*) FROM favorites WHERE user_id=?`；数据行 `favorites JOIN analyzed_articles`。若文章已不在 `analyzed_articles`，total 会大于实际可返回条目，分页/UI 总数可能永久对不上。 |
| 历史记录/清空 | `app/main.py:1020-1064`；`app/accounts.py:348-384` | `record_history` upsert `(user_id,article_id)` 更新 `viewed_at` 并 trim 保留 100 条后提交；`clear_history` 单条 `DELETE ... WHERE user_id=?` 原子且自然幂等（重试 `cleared=0`）。 |
| 详情 GET 自动写历史 | `app/main.py:1909-1944`，`282-304`；`_record_history_quietly` | 已登录用户 `GET /v1/articles/{article_id}` 成功返回前调用独立连接、200ms busy_timeout 的静默 `record_history`；写失败/只读/锁忙全部吞掉不影响详情。GET 有副作用但已被 Web 依赖。 |
| 通知已读 | `app/main.py:2088-2145`；`app/db.py:2582-2639` | 单条 `INSERT notification_reads ... ON CONFLICT DO NOTHING`，首次已读时间保留（幂等）；`read-all` 用 `INSERT ... SELECT ... WHERE NOT EXISTS` 单语句，重试返回 `updated=0` 但状态正确；均立即提交。 |
| 管理写 | `app/main.py:1210-1299`（用户）、`1304-1376`（站点代理） | 创建用户未传密码时每次生成随机临时密码并返回一次；`reset-password` 每次生成新随机密码并 revoke 会话；重试会二次重置、使第一次密码失效；站点 CRUD 代理 crawler，crawler `news_api/app.py:564-613` 创建重复 name 返回 409、删除已不存在返回 404。 |
| 偏好/资料 | `app/main.py:947-966,1154-1184` | `PUT preferences` 全量覆盖、`PATCH profile` 部分更新，业务状态自然幂等；审计日志会重复一次。 |
| 搜索历史 | `app/main.py:1066-1152`；`app/accounts.py:393-522` | `POST /v1/me/search-history` 10 分钟内同词 UPDATE 时间/结果数、否则 INSERT，再按 180 天/200 条清理（`BEGIN IMMEDIATE`/SAVEPOINT，`425-477`）；重复重试会改变 `created_at`（非严格幂等）。`/v1/search` GET 也会静默写搜索历史（`main.py:1902-1906`）。 |
| 清单生成 | `app/main.py:1983-2086` | 默认复用已有清单，`force=true` 重新调 LLM；持有 `analyze_lock` 时 409；超时重试 `force=true` 可再次计费。 |
| 作业提交 | `app/main.py:2203-2221`；`app/jobs.py:81-141`；`app/db.py:1597-1607` | 仅当相同 payload 存在 `status IN ('queued','running')` 的作业时复用；终态后重试同 Idempotency-Key 仍会新建 job，可能重复 LLM 计费。`JobManager.submit` 用 `BEGIN IMMEDIATE` 串行读检插入。 |
| 作业恢复 | `app/jobs.py:353-395`；`app/main.py:2247-2262` | 仅 `queued` 且 error 以 `LLMBudgetExceeded/LLMCircuitOpen` 开头可恢复；重复恢复/已运行返回 409；客户端已带幂等键习惯但服务端未实现。 |
| 作业暂停 | `app/jobs.py:231-235,298-331` | 预算/熔断暂停时保留 `status='queued'`，写 `error_category='budget'|'circuit_open'`、`retry_after_at`；没有 `status='paused'`。 |
| 作业字段整形 | `app/db.py:1480-1572`；`app/main.py:154-159` | `partial/degraded` 从运行状态/阶段汇总；`retry_after_seconds` 由 `retry_after_at` 计算；`_safe_job` 做错误脱敏；旧 `status` 不写新状态。 |
| 统一响应信封 | `app/wire.py:67-93,105-155` | 成功包装 `{code:0,msg:'ok',data,meta?}`；错误只输出顶层 `{code(5位),msg,data:null,details?}`，丢弃路由 `error.code` 字符串/`retryable`/`retry_after`；`wire.py:29-38` 只有少量机器码映射；测试 `tests/test_wire.py:50-55,87-99,102-121,124-143` 对精确 body 有断言。 |
| 统一异常处理器 | `app/main.py:2264-2302` | `HTTPException` 只序列化 `{"error":{"code":<HTTP 状态>,"message":detail}}` + headers；`OperationalError` 映射 503 + `Retry-After`（只读 60s/忙 1s，`main.py:318-337`）。 |
| 分页元数据 | `app/main.py:1711-1724`（articles）、`3705-3746`（search）、`app/main.py:968-986,1020-1038`（favorites/history） | articles 有 `total/limit/offset/sort/undated_excluded/as_of/latest_analyzed_at`，无 `count/has_more/total_scope`；search 有 `total/count/truncated/undated_excluded`，无 `total_scope/has_more`；favorites/history 只有 `total/count/limit/offset`。 |
| jobs 列表/详情 | `app/main.py:2223-2245` | `GET /v1/jobs` 只接受 `limit`，返回 `{data:[...]}` 无 `meta`、未实现 `offset/status` 查询参数（客户端会发送但被忽略）；`GET /v1/jobs/{id}` 无 `meta`。 |
| 数据库/事务 | `app/db.py:833-867`、`188-212`、`246-262` | SQLite WAL + `busy_timeout`（默认 30s；写端点 `_WRITE_BUSY_TIMEOUT_MS=3000`，`main.py:307-315`）；收藏/历史/通知/偏好/管理写各自 autocommit/隐式单事务；表无外键。 |

### 2.2 Web `E:\insight-web`

| 主题 | 证据位置 | 当前行为/风险 |
|---|---|---|
| 收藏/历史 API | `src/api/account.ts:48-80` | `removeFavorite` 是逐条 `DELETE`（`retries:0`）；`recordHistory` 存在（`account.ts:70-76`）但 `ArticleView.vue` 并未调用（grep 仅定义）；`listFavorites` 只取 `meta.total`，不校验 `removed` 响应。 |
| 批量取消收藏 | `src/views/ProfileView.vue:202-216` | `removeFavorites(ids)` 对所有 ID `Promise.allSettled(ids.map(id => removeFavorite(id)))`；`results[i].status === 'fulfilled'` 就加入 `removed` 并按此扣 `favoritesTotal`（205-211），**忽略 `data.removed=false`**，HTTP 200/已不存在也扣总数；无并发上限、无每 ID pending、无逐项失败展示。 |
| 错误解析 | `src/api/http.ts:297-374` | 兼容顶层 wire 信封、旧 `error` 对象、FastAPI detail；消息优先级已统一 `msg > error.message > detail`；`machineCode` 只从 `error.code` 字符串读，但当前后端不输出 `error`，因此线上 machineCode 实际为空（清单 404 靠顶层业务码 40402 工作）。 |
| 重试/写请求 | `src/api/http.ts:465-480,547-551` | GET/HEAD 最多重试 2 次；POST/PUT/PATCH/DELETE 默认 0 次；尊重显式 `error.retryable=false`；429 仅在存在 Retry-After 时重试。 |
| 作业客户端 | `src/api/jobs.ts:306-320,352-360` | `submitJob` 发送 `Idempotency-Key` 但后端未消费；202 只当已接收；`resumeJob` 不自动重试；`normalizeJob` 保留未知 status 字符串。 |

### 2.3 Android `E:\androidapp`

| 主题 | 证据位置 | 当前行为/风险 |
|---|---|---|
| 详情双写历史 | `ui/article/ArticleViewModel.kt:93-94`；`data/repo/ArticleRepository.kt:224-228` | 详情 `repo.articleDetail` 成功后 `launch { repo.recordHistory(detail.articleId) }`；后端详情 GET 已写一次，实际每次打开发生两次写（与计划 §1.2 一致）。 |
| 收藏单条与批量 | `ui/profile/ProfileViewModel.kt:381-484`；`data/repo/MeRepository.kt:44-48`；`data/model/ArticleDetailModels.kt:86-96` | 当前已改成分组有限并发（`MAX_REMOVE_CONCURRENCY`）且只在 `response.removed == true` 时扣减（428-432）；没有 `removed` 时刷新对账（469-482）；仍逐条 `DELETE`，无批量端点、无 per-ID 失败服务端结果。 |
| 错误解析 | `data/remote/ApiCall.kt:204-271` | 保留 `httpStatus/code/details/machineCode/retryAfterSeconds/retryable`；解析 `error.retryable`；当前服务端不输出 `error`，machineCode 同样拿不到。 |
| 作业模型 | `data/model/JobModels.kt:38-70`；`data/repo/JobRepository.kt:24-41`；`data/job/JobPolling.kt` | `JobInfo` 有 `status/error_category/partial/degraded/retry_after_*` 可空字段；`submit` 带 UUID `Idempotency-Key`；`status` 为字符串保留未知值；无 `paused` 正式枚举，需由字段派生。 |
| 契约文档 | `docs/api/api-contract.md:54-76` | 记录了旧收藏/历史/通知/管理端点，但未包含批删接口、Idempotency-Key 语义、统一 `error` 对象和分页 `total_scope`。 |

### 2.4 历史 WP9/WP11 限制（不可当现状）

- `wp9-contract/README.md:1-10` 声称 27 文件（26 JSON + README）三处逐字节一致，但 `wp9-review.md:137` 明确：Web/Android 只按合成 fixture 验证，未与真实 `news-insight` 联调，`error` 子对象/`Retry-After`/新 job 字段实际落库未验证；当前代码证据也显示 fixture 中 `error` 对象、`job_not_resumable` 40903、`total_scope/has_more` 并未由后端实际发出（见 §2.1）。
- `wp11-client-matrix-report.md:56,97-103`：Web E2E 全部 mock，Android 仅 AVD xmsb（无物理真机/真实后端），P0 作业提交 UI 仍只读（G10 缺失）；不能把矩阵通过当作 WP9 契约已联调。
- `wp9-implementation-report.md:8-19,216-228`：历史报告已列入 P1 未做项（服务端幂等键去重、429 无 Retry-After 等）；本次设计不重复声称完成。

## 3. 现有收藏/历史/通知/管理写能否安全批量删除？

### 3.1 结论与风险矩阵

| 对象 | 现状能力 | 能否直接用于批量删除 | 主要风险 |
|---|---|---|---|
| 收藏 `DELETE /v1/me/favorites/{id}` | 单条自然幂等，返回 `removed` | **不能作为安全的批量契约**（只能逐条循环） | 每 ID 独立事务/提交（N 次 fsync、N 次 busy_timeout 等待）；部分失败只能靠客户端拼 `allSettled`；Web 忽略 `removed=false` 扣总数；超时重试若不带幂等键，第二次 `removed=false` 无法区分“已删/原本没有”；无批量上限；审计 N 行；并发下 N 个请求可能与其他写锁竞争。 |
| 收藏 `POST /v1/me/favorites` | `ON CONFLICT DO NOTHING` 返回 `created` | 单条安全（自然幂等） | 超时重试 `created` 变 false，客户端若依赖 created 做提示/总数会误判；无批量新增需求，暂不做 batch-add。 |
| 历史 `DELETE /v1/me/history` | 单条 `DELETE WHERE user_id` + 提交 | **可安全清空**（不是按 ID 批删） | 原子、自然幂等；重试 `cleared=0`，UI 不应因 0 认为没清；无按 ID 删除接口，若未来要“选中删除”需新接口。 |
| 历史 `POST /v1/me/history` | upsert + trim | 自然幂等（业务状态） | 重试刷新 `viewed_at`（排序变化）；双写问题见 §5。 |
| 通知 `POST /v1/notifications/{id}/read`、`read-all` | upsert / `WHERE NOT EXISTS` | 单条/全量已读安全；无删除接口 | 重试 `updated=0`；无按 ID 批量删除需求；若未来批量已读，可复用本批处理模式。 |
| 管理用户/站点删除 | 单条删除/无删除 | **不建议做通用批删** | 管理操作影响账号/配置，风险高；需管理员确认、审计、幂等和失败逐项结果；WP9 仅记录原则，不扩 scope。当前用户无删除接口、站点删除按 name 且不存在返回 404（需校准成 204/幂等或明确 404）。 |

**结论：收藏批量删除需要 additive 批量端点；其他“清空/全量已读”现状已原子可重复，不需要 batch-delete；管理批删不在本次范围。**

### 3.2 建议端点（additive）

- 路径：`POST /v1/me/favorites/batch-delete`（备选 `DELETE /v1/me/favorites/batch` 不推荐：DELETE body 在代理/旧 HTTP 栈/Retrofit 上支持不一致，且现有 `DELETE /v1/me/favorites/{article_id}` 路径参数冲突风险高）。
- 认证：必须登录，沿用 `_current_user(request)`；只能操作用户自己的收藏（SQL 永远带 `user_id`，不接受客户端传 user_id）。
- 最大批量：**100 个 article_id/请求**（原始数组长度上限；客户端按 50 或 100 分块）。理由：常见收藏页 max 50/200（`main.py:971` limit<=200），100 覆盖当前页选择并给余量；单事务 100 行删除写入量小，p99 可控；超过即 422 `batch_too_large`。
- 请求 schema：`{"article_ids":["<id>", ...]}`；`article_ids` 必须是数组、非空（1..100）、元素必须为字符串；服务端按首次出现顺序去重；重复 ID 只产生一条结果（`requested_count` 保留原始数，`unique_count` 去重后数）。
- 语义：单请求单事务；有效且存在的收藏被删除；不存在/已删除返回 `already_absent`（不报错）；畸形 ID 逐项 `invalid`（不阻塞同批其他 ID）；DB 锁/只读错误整批回滚并返回 503 错误 envelope（不返回部分 results）。不提供“部分提交”模式，客户端通过小批量分块自然获得批间部分成功。
- 幂等：支持 `Idempotency-Key` 头（推荐客户端始终发送；同一 key+同一 body 在 TTL 内重放原响应；不同 body 同 key 返回 409 `idempotency_key_conflict`）。无 key 时依赖删除的自然幂等（第二次为 `already_absent`），但丢失原 `removed_count`，因此客户端做“超时自动重试”时必须复用同一 key；否则只能重新拉列表对账。
- 审计：一个成功事务写一条 `operation_logs`（action=`favorite.batch_remove`，target=`count=N`，detail 仅数量/必要脱敏信息，不写文章标题/正文/整段 ID 列表）；失败回滚不写业务审计（可写服务日志但脱敏）。

### 3.3 请求/响应 JSON 示例

```http
POST /v1/me/favorites/batch-delete HTTP/1.1
Authorization: Bearer <token>
Idempotency-Key: 8f2c1c0e-6a2d-4e9a-9d0e-2f6c1b7a1e33
Content-Type: application/json

{"article_ids":["a1f0c3e2b7d94a51","c3a2e5f4d9b06c73","not a valid id!!","a1f0c3e2b7d94a51"]}
```

成功（HTTP 200；`favorite_total` 为事务提交后该用户剩余收藏总数，与列表同口径）：

```json
{
  "code": 0,
  "msg": "ok",
  "data": {
    "requested_count": 4,
    "unique_count": 3,
    "removed_count": 1,
    "not_removed_count": 2,
    "failed_count": 0,
    "favorite_total": 4,
    "idempotent_replay": false,
    "results": [
      {"article_id": "a1f0c3e2b7d94a51", "status": "removed", "removed": true, "removed_count": 1, "code": null, "retryable": false},
      {"article_id": "c3a2e5f4d9b06c73", "status": "already_absent", "removed": false, "removed_count": 0, "code": "not_favorited", "retryable": false},
      {"article_id": "not a valid id!!", "status": "invalid", "removed": false, "removed_count": 0, "code": "invalid_article_id", "retryable": false}
    ]
  },
  "meta": {"favorite_total": 4, "count": 3}
}
```

字段冻结：

| 字段 | 类型 | 说明 |
|---|---|---|
| `requested_count` | int | 原始 `article_ids` 元素数 |
| `unique_count` | int | 去重后的元素数（结果数组长度） |
| `removed_count` | int | 本次事务实际 DELETE 行数（**真正变更数**，非 HTTP 成功数） |
| `not_removed_count` | int | `unique_count - removed_count`（含 already_absent/invalid/failed） |
| `failed_count` | int | `status==failed` 项数；v1 单事务实现恒为 0，保留兼容 |
| `favorite_total` | int | 事务内查询的剩余收藏总数（修复 JOIN 口径后与 `GET /v1/me/favorites` 的 `meta.total` 一致） |
| `idempotent_replay` | bool | true 表示 200 来自 Idempotency-Key 缓存重放；首次为 false |
| `results[].article_id` | string | 原样返回（去重后首次出现顺序） |
| `results[].status` | enum | `removed` / `already_absent` / `invalid` / `failed`（`failed` 预留，不出现于正常单事务 200） |
| `results[].removed` | bool | 该 ID 本次是否实际删除；只有 true 才能从 UI 列表移除/扣减 |
| `results[].removed_count` | int | 该 ID 实际删除行数 0/1 |
| `results[].code` | string|null | `removed` 为 null；否则 `not_favorited`/`invalid_article_id`/`db_busy` 等 |
| `results[].retryable` | bool | 该 ID 是否可重试（already_absent/invalid 为 false；failed 可按 code 判定） |
| `meta.favorite_total` | int | 与 data 冗余方便统一分页/总数契约；`meta.count` 为结果条数 |

错误示例（整批回滚/幂等冲突/超限）：

```json
{
  "code": 50301,
  "msg": "数据库繁忙，请稍后重试",
  "data": null,
  "error": {
    "code": "db_busy",
    "status": 503,
    "message": "数据库繁忙，请稍后重试",
    "retryable": true,
    "retry_after_seconds": 1
  }
}
```

```json
{
  "code": 42203,
  "msg": "批量操作最多 100 条",
  "data": null,
  "details": {"max_batch": 100, "requested": 101},
  "error": {
    "code": "batch_too_large",
    "status": 422,
    "message": "批量操作最多 100 条",
    "details": {"max_batch": 100, "requested": 101},
    "retryable": false
  }
}
```

```json
{
  "code": 40904,
  "msg": "幂等键已用于不同的请求",
  "data": null,
  "error": {
    "code": "idempotency_key_conflict",
    "status": 409,
    "message": "幂等键已用于不同的请求",
    "retryable": false
  }
}
```

### 3.4 事务/并发/写放大实现算法（单事务）

```sql
-- 连接：_write_conn（busy_timeout=3000ms），必须显式事务
BEGIN IMMEDIATE;
SELECT article_id FROM favorites
 WHERE user_id = ? AND article_id IN (?,?,...);      -- 有效 ID 集合（去重后）
DELETE FROM favorites
 WHERE user_id = ? AND article_id IN (?,?,...);      -- 真正删除；rowcount 即 removed_count
SELECT COUNT(*) FROM favorites
  JOIN analyzed_articles a ON a.article_id = favorites.article_id
 WHERE favorites.user_id = ?;                     -- favorite_total（与列表同 JOIN 口径）
-- 同一事务内写一条 operation_logs(action='favorite.batch_remove')
COMMIT;
```

- 使用 `BEGIN IMMEDIATE` 在事务开始即拿写锁，避免“先读后写升级锁”的 busy/死锁窗口；任何 `OperationalError('locked'/'busy'/只读)` → rollback → 503 `db_busy`/`db_readonly` + Retry-After，不返回半批结果。
- 不需要 `DELETE ... RETURNING`（避免依赖 SQLite 版本）；用 `SELECT` 现有集合与 `DELETE rowcount` 即可得出每 ID `removed`；`DELETE rowcount` 应等于现有集合大小（在 `BEGIN IMMEDIATE` 串行化下成立）。
- 100 个 ID 一次事务仅一次 WAL 提交/fsync；相比 N=100 单条请求，大幅降低 SQLite 写放大和锁等待。若客户端分块（如 >100 或 UI 分批），每块独立事务、独立 Idempotency-Key；UI 汇总每块 results 并以最后成功的 `favorite_total`/重新拉列表为准，失败块只重试失败块。
- 并发：两个 batch 并发被 `BEGIN IMMEDIATE` 串行化，后到者看到 `already_absent`；与 `POST favorite` 并发也是线性化（先加后删则删掉，先删后加则收藏保留），客户端成功后刷新列表即可收敛。
- 列表 `GET` 与批删并发：读取可继续走 WAL 读快照；批删提交后列表 `meta.total` 与 `favorite_total` 同口径。

### 3.5 客户端消费规则（Web/Android 共用）

- 批量选中只对当前页/用户明确选择范围执行；请求前记录 `selectedIds`，发 `batchRemoveFavorites(ids, {idempotencyKey})`；不并发 `Promise.all` 逐条 DELETE。
- 收到 200 后：只对 `results[i].removed === true` 的项从本地列表移除；`removed_count` 才是扣减依据；`favorite_total` 直接覆盖本地总数；`already_absent` 也当成功对账（不再显示于列表）；`invalid` 逐项提示并允许用户修正/重试；`failed` 可按 `retryable` 重试。
- 收到全局 503/超时：UI 显示“未确认是否删除成功”，不先扣减；用相同 `Idempotency-Key` 重试（有限次数，遵循 Retry-After）；若无法重试或 key 丢失，刷新当前有效页（末页回退：`ceil(favorite_total/pageSize)`）再显示。
- 若服务端尚未部署 batch 端点（404/405）：客户端可临时回退逐条 DELETE，但必须过滤 `removed===true` 并结合刷新对账（兼容旧后端灰度期）。
- 响应无 `results`/字段缺失时不得崩溃；未知 status 原样保留并提示，不猜测成功。

### 3.6 历史/通知/管理：是否需要批量接口

- `DELETE /v1/me/history`：清空全部，单语句原子、自然幂等；**不需要新增 batch**。响应 `cleared` 仅在首次准确；重试 `0` 不表示失败。若未来 UI 提供“选中删除历史”，再新增 `POST /v1/me/history/batch-delete`（同一 schema/事务模式，max 100）并单独评审。
- `POST /v1/notifications/{id}/read` / `read-all`：已读状态自然幂等；无删除接口；**不需要批量删除**。若未来要“批量标记已读”，可复用 batch 模式返回 `updated_count` + 每 ID `updated`，但当前 UI 只需 read-all。
- 管理用户/站点：**不提供通用批量删除**；单条写保留现有权限/审计；`reset-password`、`create user` 等非幂等写见 §4。站点代理的超时/重试限制记录为未确认项（跨服务无法保证原子）。

## 4. 所有写入的幂等设计与自然幂等矩阵

### 4.1 原则

1. **自然幂等优先**：业务状态与主键/唯一约束天然去重的写（收藏增删、历史 upsert、通知已读、偏好覆盖、资料部分更新）保持现状，不强制所有请求带幂等键，但服务端应为可重试写支持 `Idempotency-Key` 以重放“原响应”（尤其计数/时间/一次性结果）。
2. **非自然幂等写必须加键或禁止自动重试**：登录（有意每次新会话）、改密、管理建用户/重置密码、清单 `force=true`、`POST /v1/jobs`、`POST /v1/analyze` 等。客户端写请求默认不自动重试（现有 Web/Android 已如此），仅在用户明确重试或带同一 Idempotency-Key 时有界重试。
3. **同一键重放原响应，不同请求体冲突**；键只作用在认证主体 + HTTP method + 路由模板范围，不能跨用户复用。
4. **不存敏感明文**：幂等表只存请求体 hash 与可重放响应；含一次性临时密码/令牌的响应做脱敏重放策略（见 §4.3）。

### 4.2 逐端点矩阵

| 端点/写操作 | 证据 | 自然幂等？ | timeout/重复调用风险 | 建议 |
|---|---|---|---|---|
| `POST /v1/auth/login` | `main.py:764-883` | 否（每次新建 session 行；token 只存 hash） | 重试产生多条 session，但不至于重复计费；响应 token 只返回一次无法重放 | 明确列为**不可重放认证操作**：客户端禁止自动重试；UI 超时提示重新登录；不存 token 到幂等表。 |
| `POST /v1/auth/logout` | `main.py:889-901`；`accounts.py:280-284` | 是（`COALESCE(revoked_at,?)`） | 重复注销仍成功 | 发幂等键可选；自然幂等即可。 |
| `POST /v1/auth/change-password` | `main.py:903-944` | 否（成功后旧密码不再匹配，重复返回 400；revoke 其他会话重复无副作用） | 超时重试可能报“原密码不正确”，用户误以为失败；不重复扣费但状态不确定 | 支持 Idempotency-Key 缓存成功响应（不存密码明文）；同 key 重放返回 `changed:true`；无 key 则客户端提示先试登录确认。 |
| `PATCH /v1/me/profile` | `main.py:947-966` | 是（目标状态幂等） | 审计重复；响应相同 | 可选幂等键去重审计；自然幂等可接受。 |
| `POST /v1/me/favorites` | `main.py:988-1003`；`accounts.py:301-308` | 是（`DO NOTHING`，`created` 首次 true 后 false） | 重试后 `created:false`；客户端若用 created 提示“已存在”可能误报 | 支持可选 Idempotency-Key 重放首次 `created:true`；单条 UI 以 `favorite:true` 为最终状态；不靠 created 扣总数。 |
| `DELETE /v1/me/favorites/{article_id}` | `main.py:1005-1018`；`accounts.py:311-316` | 是（第二次 `removed:false`） | 重试丢首次 `removed:true`；Web 当前把 200 当 removed | 可选幂等键重放；Web 修复为仅 `removed===true` 扣减/刷新；灰度期兼容旧服务。 |
| `POST /v1/me/favorites/batch-delete`（新） | 本设计 §3 | 是（自然幂等状态）+ key 重放原 count | 重试丢首次 removed_count/已扣总数 | **P0：支持 Idempotency-Key**；客户端超时自动重试必须复用同 key；max 100、单事务。 |
| `POST /v1/me/history` | `main.py:1040-1053`；`accounts.py:348-360` | 状态幂等（upsert），非“写入次数幂等” | 重试更新 `viewed_at` 为更晚时间，影响历史排序 | 推荐单一 owner 后正常流程不再调用；保留兼容/回补，可选 key 重放原时间；重试不产生重复行。 |
| `DELETE /v1/me/history` | `main.py:1055-1064`；`accounts.py:381-384` | 是（第二次 cleared=0） | 首次 cleared>0 丢，重试 0 被误当失败 | 清空后 UI 直接按本地空状态；可选 key 重放 cleared；不得根据 0 重试循环。 |
| `POST /v1/me/search-history` | `main.py:1086-1106`；`accounts.py:393-478` | 近幂等（10 分钟同词 UPDATE 更新时间/count；新词 INSERT） | 重试可能刷新 created_at/排序，或跨 10 分钟窗口插新行；`GET /v1/search` 也会自动记录 | 该端点仅用于离线/补录；支持可选 key 重放 id；自动搜索留痕与显式记录保留 id 归因，不在 UI 重试。 |
| `POST /v1/me/search-history/{id}/click` | `main.py:1108-1128`；`accounts.py:498-507` | 状态幂等（同值更新 clicked_at 变化） | 重试刷新 clicked_at | 可选 key；对归因影响小。 |
| `DELETE /v1/me/search-history/{id}` / 清空 | `main.py:1130-1152`；`accounts.py:510-522` | 是（第二次 false/0） | 计数丢失 | 同收藏删除/清空；UI 对 false/0 按已不存在处理。 |
| `PUT /v1/me/preferences` | `main.py:1165-1184` | 是（全量覆盖） | 审计重复；无数据风险 | 可选 key；自然幂等即可。 |
| `POST /v1/notifications/{id}/read` | `main.py:2130-2145`；`db.py:2582-2619` | 是（`ON CONFLICT DO NOTHING`，保留首次 read_at） | 重复成功；无计数风险 | 自然幂等即可。 |
| `POST /v1/notifications/read-all` | `main.py:2117-2128`；`db.py:2622-2639` | 是（第二次 updated=0） | UI 可能把 updated=0 当失败 | 响应语义：`unread=0` 是最终事实；可选 key 重放 updated；客户端用 `unread===0` 判定成功。 |
| `POST /v1/articles/{id}/checklist` | `main.py:1983-2086` | 默认（无 force 且已有清单）幂等；`force=true` 非幂等（LLM） | 超时重试 `force=true` 重复调 LLM/计费；锁只防并发不防事后重试 | **P0：`force=true` 支持 Idempotency-Key**（按 article_id+key+force 存响应，不存正文/摘要；同 key 重放原清单）；无 key 时 UI 禁止自动重试 force。 |
| `POST /v1/jobs` | `main.py:2203-2221`；`jobs.py:81-141`；`db.py:1597-1607` | 否（仅 queued/running 同 payload 复用；终态后新建） | 超时重试在首个 job 完成后新建第二个 job → 重复分析/LLM 计费；当前客户端已发 key 被忽略 | **P0：服务端实现 Idempotency-Key**：`(actor, 'POST /v1/jobs', key)` → 存 job_id/响应；同 key+同 payload 重放同 job（首次 202，重放 202 + `idempotent_replay:true` 或在 meta），即使 job 已终态；不同 payload → 409 `idempotency_key_conflict`；TTL 24h（可配置）。 |
| `POST /v1/jobs/{id}/resume` | `main.py:2247-2262`；`jobs.py:353-395` | 状态机自然：首次 202，之后运行/终态 409 | 首个 202 丢失后重试得到 409，但 job 实际已恢复；不会重复扣费（同一 job） | 支持可选 key 重放 202；或客户端收到 409 后 GET job 对账；建议 key。 |
| `POST /v1/analyze` | `main.py:1522` 起 | 否（每次实际分析/LLM，锁仅并发互斥） | 超时重试重复跑整批/计费 | P1：支持 key 重放结果或强制客户端不自动重试；同步接口本就无自动重试，需在契约写明。 |
| `POST /v1/admin/users` | `main.py:1210-1244` | 部分：用户名 UNIQUE 防重复用户；但自动临时密码每次生成 | 超时重试返回 409 且首个临时密码丢失（管理员看不到密码） | **P0/P1：key 重放**；响应含 `temporary_password` 不返回二次明文：重放返回 `{user_id, username, status:'active', created:true, temporary_password:null, replayed:true}` + 提示 `temporary_password_only_once`，引导管理员用新 key 走 reset-password；客户端建议显式传 password 时完整重放。 |
| `PATCH /v1/admin/users/{id}` | `main.py:1246-1272` | 是（状态幂等；禁用时 revoke 重复无副作用） | 审计重复；无数据风险 | 可选 key；自然幂等可接受。 |
| `POST /v1/admin/users/{id}/reset-password` | `main.py:1274-1299` | 否（每次新随机密码 + revoke 会话） | 超时重试二次重置，第一次临时密码失效；管理员拿到两个不同密码混乱 | **P0：key 支持**；不存明文临时密码：首次返回密码；同 key 重放返回 `{user_id, reset:true, temporary_password:null, replayed:true}` + 需重置提示；不允许无 key 自动重试；审计记录 request id。 |
| `POST/PATCH/DELETE /v1/admin/sites` | `main.py:1304-1376`；`news_client`；crawler `news_api/app.py:564-613` | 创建：重复 name 409；PATCH/PUT：状态幂等；DELETE：第二次 404 | 超时后可能已写入；重试 create 得 409（可 GET 对账），PATCH 可重试，DELETE 得 404 需当已删 | 代理层支持 key（成功响应缓存）；失败/超时客户端用 GET 对账；不要自动重试 delete 以外写；跨服务无法保证与 crawler 原子，列为未确认项。 |
| `POST /v1/ingest/articles` | 不在 WP9 客户端写；WP2/WP3 | 已按事件 id/seq 幂等（参见 WP2） | 不改变 | WP9 不重复设计；沿用 WP2 契约。 |

### 4.3 通用幂等键方案（建议实现边界）

- 请求头：`Idempotency-Key: <8..128 位可见 ASCII/字符串>`（客户端通常 UUID；Web `crypto.randomUUID`，Android UUID；同一个用户动作+超时重试复用同一 key，新用户点击生成新 key）。
- 范围：`(actor_key, method, route_template)`。`actor_key`：登录用户 `user_id`；服务 key 用 `api_key:<hash>`；匿名端点（login）不纳入。禁止跨用户/跨路由重放。
- 新表（由唯一 migration owner 加，不要与 WP1/WP3 并行抢 `db.py` 迁移号；具体表名待负责人确认）：

```sql
CREATE TABLE IF NOT EXISTS idempotency_keys (
  actor_key      TEXT NOT NULL,          -- 'u:<user_id>' 或 'key:<sha256(api_key)>'，不存明文 token
  method         TEXT NOT NULL,
  route          TEXT NOT NULL,          -- 路由模板，如 '/v1/jobs' / '/v1/me/favorites/batch-delete'
  key_hash       TEXT NOT NULL,          -- sha256(key)，不存原 key
  request_hash   TEXT NOT NULL,          -- sha256(canonical JSON body)，不存原 body
  status_code    INTEGER NOT NULL,       -- 原响应 HTTP 状态
  response_json  TEXT NOT NULL,          -- 原响应 body（wire envelope；secret 字段脱敏/置 null）
  response_headers_json TEXT,            -- 仅必要头（如 Retry-After/Content-Type 白名单）
  created_at     TEXT NOT NULL,          -- RFC3339 UTC
  expires_at     TEXT NOT NULL,
  PRIMARY KEY (actor_key, method, route, key_hash)
);
CREATE INDEX IF NOT EXISTS idx_idempotency_expires ON idempotency_keys(expires_at);
```

- 执行流程（在业务同一连接/事务中，避免“写成功但 key 未记录”的窗口）：
  1. 请求带 key：规范化 body → hash；`BEGIN IMMEDIATE`（或复用外层事务）查询主键。
  2. 命中且 `request_hash` 相同且未过期：直接返回缓存 `status_code + response_json`（加 `Idempotency-Replayed: true` 响应头；body 中 `data.idempotent_replay`/`meta` 可选），不执行动作。
  3. 命中但 hash 不同：回滚/不执行，HTTP 409 + `error.code='idempotency_key_conflict'`，`retryable:false`。
  4. 未命中：执行业务写；成功后将 `response_json`（脱敏后）与业务写同事务写入 idempotency 表并提交。若业务失败（4xx 业务校验/503 busy）不缓存（或仅缓存确定性 4xx 如 validation），客户端可修正后重试。
  5. 业务当前已有事务/commit 的函数（如 `accounts.add_favorite` 自行 commit）需要改造为可传入 `commit=False`，或提供新 bulk/带事务函数；不得在外层写后再补 key 记录（否则崩溃窗口造成重复业务效果）。
- 过期清理：默认 TTL 24h（可按端点配置；jobs 至少覆盖“客户端超时+人工重试窗口”，建议 24h）；由 `prune`/定时任务按 `expires_at` 删除；索引支持清理；不参与 analytics。
- 敏感响应处理：`POST /v1/admin/users`（临时密码）、`reset-password` 不持久化明文临时密码；重放响应将密码字段置 null 并返回 `temporary_password_redacted:true`/`replayed:true`（客户端提示用户重新生成或手动设置密码）。`login` 不进入幂等表（token 不落缓存）。`POST /v1/jobs`/checklist 只存 job id/planner 结果（可含用户可见清单，不含正文/prompt/密钥？checklist 可能含文章摘要；若担心隐私，仅存 article_id+generated_at+engine 或允许短 TTL；实施前确认）。
- 客户端规则：
  - 写请求默认不自动重试；用户点重试或超时不确定时，**同一操作复用同一 key**，成功后清理；新操作新 key。
  - 收到 409 `idempotency_key_conflict` 视为编程错误/不自动重试；读 GET 重试保持现状（幂等读，不影响写 key）。
  - 服务端未实现的旧版本（无幂等表）返回正常 2xx/错误；客户端可继续用自然幂等 + 对账，不假设 key 一定生效。

## 5. 历史写入单一 owner（后端详情 GET vs 客户端 POST）

### 5.1 现状证据

- 后端 `GET /v1/articles/{article_id}` 在返回前对已登录用户调用 `_record_history_quietly`（`main.py:1942-1943`→`282-304`），upsert `browse_history` 并 trim 到 100 条（`accounts.py:348-360`）。
- Web：`ArticleView.vue` 只 GET 详情，不调用 `recordHistory`（`account.ts:70-76` 有函数但无调用）；Web 完全依赖后端 GET 自动写。
- Android：`ArticleViewModel` 在详情成功后 `launch { repo.recordHistory(detail.articleId) }`（`ArticleViewModel.kt:93-94`），同时 `ArticleRepository.recordHistory` POST `/v1/me/history`（`ArticleRepository.kt:224-228`）；后端 GET 也写一次，形成双写。
- `POST /v1/me/history` 本身 upsert（同一 `(user_id, article_id)` 只留一行），所以一般不会出现重复历史行，但会多一次写事务、更新时间/排序抖动、只读/锁忙时多一次无效请求，且未来若改为“只追加事件”会造成重复事件。

### 5.2 方案比较

| 方案 | 优点 | 缺点/风险 |
|---|---|---|
| **A：后端详情 GET 单写（推荐）** | Web 零改动；Android 只需删一次 POST 调用；详情成功与历史记录在同一请求链；客户端无需处理历史写失败；现有后端已实现并绕过读锁（独立 200ms 连接、只读/锁忙静默） | GET 有副作用（非严格只读）；预取/重试/爬虫式 GET 也会留痕；只读部署下历史无法记录（可接受）；需文档明确并加 `record_history=0` opt-out |
| B：客户端 POST 单写，后端 GET 移除自动写 | 严格 GET 只读；写失败可由客户端重试/提示 | Web 需新增 POST（Android 已有），多一次请求；详情成功但历史 POST 失败/超时时历史丢失或需额外重试；改后端 GET 影响现有 Web 行为与已有测试；工作量更大 |
| C：客户端 POST 为 owner + 后端 GET 保留但用 header 去重 | 两者兼容 | 仍需双请求/去重协议，复杂且不必要 |

**推荐 A**：后端详情 GET 为唯一正常写 owner；`POST /v1/me/history` 保留为兼容/显式回补（并非正常详情流程的第二写者）。理由：改动最小、Web 行为不变、`record_history` upsert 自然幂等、Android 只需删除调用即可消除双写；与现有详情契约最兼容。

### 5.3 兼容/迁移步骤

1. **后端（additive，可选增强）**：详情端点增加 query `record_history: bool = True`（`GET /v1/articles/{id}?record_history=false` 时不写历史）；默认行为保持 true，不改旧客户端。响应可加 `history_recorded: true|false`（可选，不暴露时间戳/用户信息）？为避免响应变化影响已有断言可不加，仅加 query；若要可观测，meta/header 可选。
2. **Android**：删除 `ArticleViewModel.kt:93-94` 的 `repo.recordHistory(...)` 启动块；保留 `ArticleRepository.recordHistory`/`MeRepository.recordHistory` 与 ApiService 定义作为显式兼容 API（或标记 deprecated 注释，不删端点）；新增测试断言打开详情只触发 `GET articles/{id}`、不触发 `POST me/history`；如果未来离线/补偿需要，由显式用户动作调用并带幂等键。
3. **Web**：无需改调用；可在 `account.ts` 将 `recordHistory` 标为 legacy/compat（若确认无调用可保留导出，避免破坏测试/外部引用）；新增文档说明正常阅读不手动 POST。
4. **契约文档/测试**：`docs/api/api-contract.md` §3 历史行更新为“详情 GET 自动记录（owner）；POST 仅兼容/显式回补”；共享 fixture 增加 `article-detail.json`（含 `is_favorite:true`）及可选 `history-write-owner` 说明；后端测试断言：首次 GET 后 history 恰好 1 行；同一文章连续 GET 仍 1 行且 `viewed_at` 更新；不带登录 GET 不写；只读库 GET 成功且 history 为空；`POST /v1/me/history` 单独调用仍可写（兼容）；Android JVM 测试断言不再发 POST。
5. **回滚**：客户端删除 POST 后，旧后端仍由 GET 写，不丢历史；若后端未来加 `record_history=false`，回滚时默认 true 即可。无需数据迁移；历史表已有行不清理。
6. **未确认**：是否把详情 GET 改为严格只读（方案 B）需要产品/负责人拍板；本设计按 A 推荐。预取/后台自动打开详情是否要传 `record_history=false` 由客户端实现决定。

## 6. 冻结的共享契约（v2，建议 2026-12-31.2）

### 6.1 成功信封

```json
{"code": 0, "msg": "ok", "data": {}, "meta": {}}
```

- `code=0` 成功；`msg="ok"`；`data` 必须存在（可为对象/数组/null 仅 204 类）；`meta` 可选。
- `/health`、`/docs`、`/redoc`、`/openapi.json` 不包装（保持现状，`wire.py:122-124`）。

### 6.2 错误信封（兼容旧 wire + 新增嵌套 error）

规则：HTTP>=400（或业务码非 0 但 HTTP 200）响应同时包含：
- 顶层（旧客户端可读）：`code` 5 位业务码（整数）、`msg` 用户安全短消息、`data:null`、`details?`（仅参数校验/结构化上下文，不含内部 stack/token/正文）。
- 嵌套 `error`（新客户端统一读取）：`code` 稳定机器字符串（snake_case）、`status` HTTP 状态、`message` 与 `msg` 相同或更精确的用户安全文案、`details?`、`retryable` bool、`retry_after_seconds?` int>=0、`retry_after_at?` RFC3339 UTC。
- 若 `retryable=true` 且有等待时间：同时设置 HTTP `Retry-After` 头（秒数）与 body `retry_after_seconds`；两者取一致（客户端头优先，与现有 Web/Android 解析一致）。
- 禁止：`error.details`/`msg` 暴露 Python traceback、SQL、provider 原始响应、内部 URL、密钥；LLM 暂停只显示用户安全文案 + `retryable/retry_after` 与 `error_category`（若提供）。

JSON 示例（429 作业过多；兼容旧顶层 + 新 error）：

```json
{
  "code": 42901,
  "msg": "待处理作业过多，请稍后再试",
  "data": null,
  "error": {
    "code": "too_many_jobs",
    "status": 429,
    "message": "待处理作业过多，请稍后再试",
    "details": null,
    "retryable": true,
    "retry_after_seconds": 2,
    "retry_after_at": "2026-12-31T08:00:02Z"
  }
}
```

机器码/业务码冻结表（`wire.py:29-38` 基础上 additive 扩充；数值码是新顶层五位数，未知旧客户端只使用 status/msg 也不崩）：

| machine code (`error.code`) | 顶层 `code` | HTTP | retryable 默认 | 场景 |
|---|---|---|---|---|
| `validation_error` | 42201 / 422 | 422 | false | 参数校验/body 形状错误（保留 `details`） |
| `batch_too_large` | 42203 | 422 | false | 收藏批删 >100；`details:{max_batch,requested}` |
| `invalid_article_id` | —（item 级） | 200（batch results） | false | 批删单项畸形 ID |
| `not_favorited` | —（item 级） | 200（batch results） | false | 批删单项原本不存在 |
| `unauthorized` | 40101 | 401 | false | 未登录/会话失效 |
| `forbidden` | 40301 | 403 | false | 无权限 |
| `not_found` | 40400 | 404 | false | 路由/资源不存在 |
| `article_not_found` | 40401 | 404 | false | 文章不存在 |
| `checklist_not_found` | 40402 | 404 | false | 清单不存在 |
| `checklist_not_applicable` | 40902 | 409 | false | 非项目申报/不可生成 |
| `job_not_found` | 40403 | 404 | false | 作业不存在 |
| `job_not_resumable` | 40903 | 409 | false | 作业当前状态不可恢复 |
| `idempotency_key_conflict` | 40904 | 409 | false | 同 key 不同 body |
| `payload_too_large` | 41301 | 413 | false | 请求体过大 |
| `rate_limited` | 42901 | 429 | true（有 retry-after 时） | 限流/登录失败过多 |
| `too_many_jobs` | 42901 | 429 | true（带 retry-after） | 作业队列满 |
| `llm_paused` | 50301 | 503 | true | 预算/熔断暂停；`retry_after_seconds` 给等待 |
| `db_busy` | 50301 | 503 | true | SQLite 写锁忙；`Retry-After:1` |
| `db_readonly` | 50301 | 503 | false 或 true（按现有 60s 等待；建议 false 表示实例只读、人工处理） | 只读部署写入 |
| `internal_error` | 50001 | 500 | true（GET 可重试；写不自动） | 未处理异常（脱敏） |
| `upstream_error` | 50201 | 502 | true | crawler/上游失败 |
| `method_not_allowed` | 40501 | 405 | false | 方法不允许 |

说明：`error.retryable=false` 对 503 也必须压制 GET 自动重试（当前 Web `http.ts:465-480` 与 Android `ApiCall.kt:168-180` 已实现，保持）；没有 retry_after 的 429 不自动重试（现有行为）。`job_not_resumable` 等现有 fixture 要求的机器码/数值码在实现中需由对应路由显式设置（当前 HTTPException 只给通用 40901/409，见 `main.py:2255-2258`）。

### 6.3 分页字段：exact vs lower_bound

所有列表分页响应冻结以下字段（additive；旧客户端可忽略新增）：

- `total`：服务端统计的命中总数；语义由 `total_scope` 限定。
- `count`：本页 `data` 实际返回条数（search 为 `groups[].items` 总渲染条数）。
- `limit`、`offset`：当页分页参数（search 无 offset 时可用 `offset:0` 或省略；本设计建议统一存在）。
- `has_more`：是否可能有下一页/更多结果；exact 时 `offset + count < total`；lower_bound/被截断时保守设为 `true`（除非确定没有更多）。
- `total_scope`：只允许 `"exact"` 或 `"lower_bound"`；缺失时旧客户端按旧逻辑显示，新客户端不得宣称“精确共 N 条”；`search` 旧值 `candidate` 视为 `lower_bound` 别名（仅兼容读取）。
- `as_of`：服务端生成时刻（已有 `/v1/articles` 的 `as_of`；其他列表可选 additive）。

示例（articles）：
```json
{
  "code": 0, "msg": "ok",
  "data": [{"article_id": "a1"}],
  "meta": {
    "total": 2, "count": 1, "limit": 20, "offset": 0,
    "has_more": true, "total_scope": "exact",
    "sort": "published_desc", "undated_excluded": 1,
    "as_of": "2026-12-31T08:00:00.000Z"
  }
}
```

各端点规则：

| 端点 | 当前/目标 | `total_scope` | 实现要求/备注 |
|---|---|---|---|
| `GET /v1/articles` | 当前有 total/limit/offset，无 count/has_more/scope | `exact` | SQL COUNT 与列表同筛选；`has_more=offset+len(rows)<total`；`count=len(rows)`；relevance 排序的 2000 候选上限另由 422 提示，不改变 total 精确性说明。 |
| `GET /v1/search` | 当前 total=候选池命中数、truncated；无 scope/has_more | `truncated ? "lower_bound" : "exact"` | `truncated=true` 时 total 只是候选范围命中数（下界），UI 必须显示“可能还有更多/结果不完整”；`has_more=true` 若 truncated 或任一 group `len(items)<count` 或 `count<total`；否则按分组封顶判断；保留 `truncated/count`。 |
| `GET /v1/me/favorites` | 当前 total 不 JOIN、rows JOIN | `exact`（修复后） | 先修 `list_favorites` 的 COUNT 为与数据相同 JOIN（或计 `orphan_count` 并明确 total=可浏览数）；否则只能标 `lower_bound`/暴露 orphan；建议修复为同 JOIN，避免 total 长期漂移。 |
| `GET /v1/me/history` | 同上 | `exact`（修复后） | 同 favorites：`list_history` COUNT 需 JOIN `analyzed_articles`。 |
| `GET /v1/me/search-history` | 有 total/limit/offset | `exact` | 补 count/has_more/scope；确认 total 与 rows 同条件。 |
| `GET /v1/admin/users`、`/v1/admin/operation-logs` | 有 total/limit/offset | `exact` | 补 count/has_more/scope；确认筛选条件一致。 |
| `GET /v1/notifications` | total/unread，无 count/offset | `exact` | 补 count/has_more/total_scope；`has_more = total > count`（当前无 offset，属于 limit 截断）。 |
| `GET /v1/jobs` | 当前只 `limit`，无 meta，忽略 status/offset | `exact` | additive：接受 `offset`（0..）、`status`（白名单/校验），返回 `meta:{total,count,limit,offset,has_more,total_scope:"exact"}`；若暂不实现 status/offset，则 meta 只能描述当前 limit 切片（`offset:0`、`has_more` 无法得知），须明确标注而不是伪造 exact；建议一并实现。 |

### 6.4 Job 契约：queued / running / partial / degraded / paused / failed / cancelled

**保持服务端旧 `status` 兼容**：`analysis_jobs.status` 继续只写 `queued|running|succeeded|failed`（`cancelled` 为未来显式取消/analysis_runs 终态，当前无取消接口，客户端不得伪造）。`partial`/`degraded` 保持可空/默认字段；`paused` 由字段派生。

冻结的客户端纯函数 `deriveJobViewState(job)`（Web/Android 同逻辑，测试同一 fixture）：

| 优先级 | 条件 | `view_state` | 显示/动作 |
|---|---|---|---|
| 1 | `status == "cancelled"` | `cancelled` | 服务端明确取消；停止轮询；“停止刷新”永远不产生此状态 |
| 2 | `status == "failed"` | `failed` | 显示用户安全失败原因 + 重试/刷新（按业务端点权限） |
| 3 | `status == "partial"` 或 (`status == "succeeded"` 且 `partial == true`) | `partial` | 部分完成（成功 X / 失败 Y 或存在失败阶段），不显示完全成功 |
| 4 | `status == "succeeded"` 且 `degraded == true` | `degraded` | 已降级完成（功能受限）；不显示完全成功 |
| 5 | `status == "succeeded"` | `succeeded` | 已完成 |
| 6 | `status == "queued"` 且 (`error_category ∈ {budget,circuit_open,kill_switch}` 或 (`retry_after_seconds` 非空且 >0 且 `error_category` 非空)) | `paused` | 排队等待重试/暂停（显示暂停原因用户文案、预计继续时间、下一步：等待/管理员恢复；不得无行为倒计时） |
| 7 | `status == "queued"` | `queued` | 排队中 |
| 8 | `status == "running"` | `running` | 运行中（可带 progress/attempts） |
| 9 | 其他未知字符串 | `unknown` | 原样保留文本，不判终态、不崩溃 |

- 终态集合：`succeeded`（含但标记 partial/degraded 时 UI 不得省略提示）、`partial`、`failed`、`cancelled`；`queued`/`running` 非终态。`degraded`/`partial` 是标志位，不改变旧 `status` 轮询停止条件（succeeded 即停止轮询；但可继续手动刷新）。
- 轮询等待：`retry_after_seconds/retry_after_at` 优先；上限 60s（现有 Web/Android 一致）；`paused` 不当作失败；持续 30 分钟转手动刷新不算失败；停止轮询（卸载/用户停止）不等于服务端 `cancelled`。
- `error` 文本仅使用服务端脱敏后的用户安全文案；`error_category` 只作内部映射 key，不直接展示 provider/堆栈。

### 6.5 批量结果与部分失败契约

- Batch 200 响应见 §3.3；服务端不做半提交；“部分失败”在单请求内表现为 `removed_count < unique_count`（already_absent/invalid），整体 HTTP 仍 200；客户端分别展示成功数/未变更数/无效数，只有 `removed=true` 才更新本地删除与总数。
- 事务级失败（503/429/401/403/超时）：整个请求无业务变更（或超时情况未知），错误 envelope 不包含 items；客户端重试同 `Idempotency-Key` 或刷新对账。
- 禁止用 HTTP 200 代表全部成功：必须在 UI 汇总 `removed_count` 与 `not_removed_count`/逐项状态。

### 6.6 错误提示分类（两端统一消费，不透出内部信息）

在共享 fixture 的 expectation 中为每个错误 fixture 冻结 `recovery_class`：

| `recovery_class` | 触发 | 用户安全提示/动作 | 是否自动重试 GET |
|---|---|---|---|
| `reauth` | 401/40101/unauthorized | 会话已过期，请重新登录 | 否 |
| `permission` | 403/40301/forbidden | 当前账号无权限，联系管理员 | 否 |
| `not_found` | 404（article/checklist/job 具体码按业务处理） | 内容不存在/已下线，返回列表 | 否 |
| `conflict` | 409（lock/not_applicable/job_not_resumable/idempotency_key_conflict） | 状态已变化/操作冲突，刷新后重试/不可恢复 | 否 |
| `validation` | 422（含 batch_too_large/invalid_article_id） | 指出字段/最大批量/无效项 | 否 |
| `retry_wait` | 429/503/504 且 retryable=true 且有 retry_after | 服务繁忙/暂停，稍后重试（显示等待秒数；不自动无限等） | 依据状态/上限；写需用户确认或 key |
| `retry_later` | 5xx/网络/timeout 无明确等待 | 暂时失败，可重试；保留已加载/已提交状态 | GET 可退避有限重试；写不自动 |
| `none` | 2xx 业务码 0 | 成功 | — |

规则：客户端 UI 只显示 `error.message`/映射后的 user-safe 文案与 recovery 动作；不得显示 `details` 里的原始字段堆栈/provider 细节（422 字段错误可按白名单字段名展示）；`Retry-After` 只用于等待提示/退避计算，不展示内部 header 原文。

## 7. 共享 fixture 放置路径、文件清单与两端消费

### 7.1 目录与版本

- 权威副本：`E:\news\docs\implementation-reports\wp9-contract-v2\`（新目录；不修改历史 `wp9-contract/`）。
- Web 镜像：`E:\insight-web\tests\fixtures\contract-v2\`。
- Android 镜像：`E:\androidapp\app\src\test\resources\contract-v2\`。
- 三处文件必须逐字节一致（每个 JSON + README + `manifest.sha256`），建议 WP9-fixture 任务生成 manifest，客户端测试先校验 SHA256 再消费；若客户端 owner 改镜像需同步权威副本，禁止只改一处。
- 版本字段：`expectations.json` 顶层 `contract_version: "2026-12-31.2"`；后续不兼容变更升 `2026-12-31.3`/新目录，旧目录保留。

### 7.2 文件清单（建议最小集）

| 文件 | 形状 | 覆盖契约 |
|---|---|---|
| `README.md` | 说明 | 版本、来源、消费规则、SHA256、不来自真实生产数据 |
| `manifest.sha256` | 文本 | 各文件 SHA256（两端测试校验） |
| `expectations.json` | 索引 JSON | 每个 fixture 的 `http_status/headers/body` 位置、`business_code/machine_code/recovery_class/retryable/retry_after_seconds/expected_view_state/expected_batch_counts` 等断言元数据 |
| `articles-list.json` | 响应信封 | `code=0`、`data[]`、`meta.total/count/limit/offset/has_more/total_scope:"exact"/undated_excluded/as_of` |
| `favorites-list.json` | 响应信封 | 收藏分页 meta + item 字段，`has_more`、`total_scope:"exact"` |
| `history-list.json` | 响应信封 | 历史分页 meta 同上 |
| `search-keyword-truncated.json` | 响应信封 | `truncated=true`、`total_scope:"lower_bound"`、`has_more:true`、`total/count/undated_excluded/mode` |
| `search-keyword-exact.json` | 响应信封 | `truncated=false`、`total_scope:"exact"`、`has_more` 边界 |
| `error-*.json`（401/403/404-article/404-checklist/409-job-not-resumable/409-idempotency-conflict/422-details/422-batch-too-large/429-retry-after/503-retry-after/503-not-retryable/500） | `{http_status,headers,body}` | 统一错误 envelope（顶层+`error` 对象）、Retry-After、retryable=false、recovery_class |
| `batch-delete-success.json` | 响应信封 | §3.3 成功，含 removed/already_absent/invalid、actual count、favorite_total |
| `batch-delete-replay.json` | 响应信封 | `idempotent_replay:true`、同 removed_count 重放 |
| `batch-delete-error-503.json` | 错误 fixture | 整批忙 503 + Retry-After + retryable true |
| `jobs-queued.json` | 响应信封 | `view_state=queued`、无 paused 标志 |
| `jobs-running-progress.json` | 响应信封 | `view_state=running` + progress/attempts |
| `jobs-succeeded-partial.json` | 响应信封 | 旧 `status=succeeded` + `partial=true` → `view_state=partial` |
| `jobs-succeeded-degraded.json` | 响应信封 | 旧 `status=succeeded` + `degraded=true` → `view_state=degraded` |
| `jobs-paused-budget.json` | 响应信封 | `status=queued` + `error_category=budget` + `retry_after_*` → `view_state=paused` |
| `jobs-paused-circuit.json` | 响应信封 | `status=queued` + `error_category=circuit_open` → `view_state=paused`；`retry_after_seconds` 为 0/已过时 UI 显示“等待管理员恢复/有效期已过” |
| `jobs-failed.json` | 响应信封 | `view_state=failed`、脱敏 error、error_category |
| `jobs-cancelled.json` | 响应信封 | 仅服务端显式 `status=cancelled` → `view_state=cancelled`（客户端停止轮询不生成） |
| `jobs-submit-accepted.json` | 响应信封 | 202 响应仍 queued/running，不直接完成；可含 `idempotent_replay` |

（旧 v1 的 26 JSON 继续留作历史，不重命名；v2 用新文件名/目录，避免与 WP7/WP8 并行改旧 fixtures。）

### 7.3 两侧消费方式

**Web（Vitest）**：
```ts
// 伪代码：tests/contractV2.spec.ts
const EXPECT = JSON.parse(readFileSync('tests/fixtures/contract-v2/expectations.json', 'utf8'))
for (const c of EXPECT.errors) {
  const fx = JSON.parse(readFileSync(join(FIXTURE_DIR, c.file), 'utf8'))
  const err = parseErrorPayload(fx.body, fx.http_status, { headers: fx.headers })
  expect(err.code).toBe(c.business_code)
  expect(err.machineCode).toBe(c.machine_code)
  expect(err.retryable).toBe(c.retryable)
  expect(err.retryAfterSeconds).toBe(c.retry_after_seconds)
  expect(classifyRecovery(err)).toBe(c.recovery_class) // 新增纯函数/映射表
}
// 成功/分页：normalize meta → expect total_scope/has_more/count
// batch：fake http 200 fixture → expect 仅删除 removed===true 的项、用 removed_count/favorite_total 对账
// jobs：expectations.jobs[file].expected_view_state === deriveJobViewState(normalizeJob(fixture.data))
```

**Android（JVM，无设备依赖）**：
```kotlin
// 伪代码：app/src/test/java/com/xmsb/app/ContractV2Test.kt
val exp = json.parseToJsonElement(resource("contract-v2/expectations.json"))
for (c in exp.errors) {
  val fx = resource("contract-v2/${c.file}") // {http_status,headers,body}
  val err = parseApiError(json, fx.httpStatus, okHeaders(fx.headers), fx.body.toString())
  assertEquals(c.businessCode, err.code)
  assertEquals(c.machineCode, err.machineCode)
  assertEquals(c.retryable, err.retryable)
  assertEquals(c.retryAfterSeconds, err.retryAfterSeconds)
  assertEquals(c.recoveryClass, classifyRecovery(err))
}
// batch：解析 BatchDeleteResponse，断言 removed/removedCount/favoriteTotal；不依赖真实网络
// jobs：JobViewState.derive(jobInfo) == expectations.jobs[file].expectedViewState
// 历史 owner：ArticleViewModel/Repository 测试断言不调用 recordHistory POST
```

- 共享原则：两端把错误分类映射到同一 `recovery_class`（§6.6）；UI 文案可各自本地化但同一 class 必须同一动作/是否可重试；fixture 不含真实 token/密码/正文/用户信息（合成数据即可）。
- 历史 owner/批量响应测试：Web 与 Android 使用同一个 `batch-delete-success.json`/`error` fixtures，保证 `.removed`/`.removed_count`/`favorite_total`/重试分类一致。

## 8. 任务拆分、文件 owner 与并行冲突控制

### 8.1 任务拆分（对应 lead 提供的 tasks）

| task ID | 范围/交付 | 允许写文件（建议 write scope） | 依赖/冲突规则 |
|---|---|---|---|
| `wp9-design`（task-7，本任务） | 只读评估 + 本文档 | `docs/implementation-reports/wp9-contract-design.md` | 不改任何代码/测试/fixture；完成即 complete |
| `wp9-fixture` | 新增冻结 v2 fixtures、README、manifest、expectations | 仅 `docs/implementation-reports/wp9-contract-v2/**` | 不碰旧 `wp9-contract/`；不与 Web/Android 并行改镜像；先产出权威副本，镜像由各客户端 owner 在测试任务复制 |
| `wp9-batch-api` | 后端批删端点、单事务函数、批量结果/错误、审计；历史 GET owner 测试 | 新文件 `news-insight/app/batch_api.py`（建议）、新测试 `news-insight/tests/test_wp9_batch.py`；`accounts.py` 仅新增 bulk 函数（不改现有单条语义） | 不改 `main.py` 与 `db.py` 迁移号；路由挂载/迁移由 `wp9` 集成 owner 在 WP1/WP3 稳定后统一加一行；避免与 `wp9-idempotency` 同文件 |
| `wp9-idempotency` | 新 `Idempotency-Key` 模块/表/清理；先覆盖 `/v1/jobs`、`/v1/articles/{id}/checklist`、batch、admin reset/create/change-password 挂钩 | 新文件 `news-insight/app/idempotency.py`、新测试 `news-insight/tests/test_wp9_idempotency.py`；`db.py` 迁移（**需 migration owner 协调/按现有 WP1/WP3 schema 版本串行**） | 不与 `main.py` 并行改；端点实际接入由 `wp9` 集成 owner 或各端点 owner 在 `main.py` 的单次合并提交完成 |
| `wp9-contract-tests` | 后端契约/客户端契约测试、v2 镜像加载、历史单写/批量客户端行为断言 | 新测试文件：`news-insight/tests/test_wp9_contract.py`、`insight-web/tests/contractV2.spec.ts`、`androidapp/app/src/test/java/com/xmsb/app/ContractV2Test.kt` + 各自 v2 镜像目录 | 不改现有业务视图（由 WP7/WP8 owner 改），不改现有测试断言（`test_wire.py` 精确 body 由 `wp9` 集成 owner 更新）；不并行改旧 fixtures |
| `wp9`（lead/integration follow-up） | 集成 `main.py`/`wire.py`/分页 meta/错误对象/端点接入/文档同步；最终全量门禁 | `news-insight/app/wire.py`、`main.py` 仅集成段、`tests/test_wire.py`、`docs/api/api-contract.md`（Android 文档如由 WP8 owner 持有时交其改） | 单写者：等 WP1/WP3 对 `main.py`/`db.py` 的阶段性写入稳定；WP7/WP8 完成页面/测试改动后再改客户端业务代码；禁止并行编辑同一文件 |

### 8.2 与 WP1/WP7/WP8 冲突规避

- **WP1/WP3（news-insight）**：`app/main.py`、`app/db.py` 是热点文件；WP9 后端实现全部放新模块，`db.py` 迁移/路由挂载只做一次串行合并，先确认 WP1/WP3 是否仍占用 schema 迁移版本；不与它们同时改 `main.py`。
- **WP7（insight-web）**：正在改 `src/views/ProfileView.vue`、`ArticleView.vue`、`src/api/*`、`tests/*`。WP9 不直接改这些运行中文件；先交付 `wp9-contract-v2` 与纯函数/契约测试（新测试文件），批量 UI 接入（`removeFavorites` 改调 batch、仅 `removed===true` 扣减、错误 recovery_class）由 WP7 owner 在其任务内完成，或等 WP7 完成后再由 WP9 follow-up 接入；两方不能同时改 `ProfileView.vue`/`account.ts`。
- **WP8（androidapp）**：正在改 `ProfileViewModel.kt`、`ArticleViewModel.kt`、`MeRepository.kt` 等。WP9 只新增 JVM 契约测试与 v2 镜像目录；删除详情 POST `recordHistory` 与批量调用接入由 WP8 owner 在其任务内完成（或 WP9 wait 后接入），避免并行改同一 ViewModel/Repository。
- **共享 fixture**：旧 `wp9-contract/` 与两端旧 `contract/` 不动；v2 新目录按 owner 各自新增，不改旧文件。

### 8.3 建议实施顺序（依赖）

1. `wp9-design`（本任务）→ 批准设计/关键决策（max batch、历史 owner、错误 envelope、是否 v2 目录）。
2. `wp9-fixture` 产出 v2 权威副本 + manifest（可与 WP7/WP8 并行，不碰旧文件）。
3. `wp9-idempotency`（新模块/表）+ `wp9-batch-api`（新批删模块/测试）并行开发（新文件不冲突；`db.py` 迁移/`main.py` 挂载等 lead 安排单写者）。
4. `wp9` 集成：`wire.py` 统一错误 envelope、分页 meta、注册路由、历史 GET 可选参数/文档；更新 `tests/test_wire.py` 及 API 契约文档；运行 news-insight 全量 pytest/ruff/mypy（隔离，不碰生产）。
5. `wp9-contract-tests` + WP7/WP8 owner：镜像 fixtures、扩展 Web Vitest/Android JVM、接入 batch/历史单写/错误分类；WP7/WP8 完成各自门禁后由 lead 复核无并发写冲突。
6. 隔离真实契约 E2E（WP7/WP11 的 disposable staging backend）：batch 删除（含 removed false/already_absent/invalid/超时重放）、历史单写、错误分类、jobs paused/partial/degraded；最后才评估灰度（本任务不执行生产）。

## 9. 测试计划

### 9.1 后端（news-insight，隔离临时库 TestClient/pytest；不触碰生产）

- **Batch 收藏**：
  - 正常：用户 A 收藏 3 条，删除其中 2 条 → 200，`removed_count=2`，`unique_count=2`，`results` 两项 removed true，`favorite_total` 剩余正确；再次同 body → 200 `removed_count=0` 两项 already_absent + `not_favorited`；原始重复 ID 去重；空数组/非数组/缺字段 422；101 个 ID → 422 `batch_too_large`；畸形 ID 与正常 ID 混排 → 正常删除、畸形 invalid；不存在文章 ID → already_absent。
  - 隔离/权限：A 不能删 B 的收藏（带 user_id 条件；B 总数不变）；未登录 401；只读/无权限 403（若适用）。
  - 事务/故障：外部连接持写锁 → 503 + `Retry-After:1` + `error.retryable=true` + 整批无变化；只读库 → 503 + `Retry-After:60` + `db_readonly`；事务异常回滚不部分删除；并发两个 batch / batch+add 结果线性化且 removed_count 之和正确；审计一条/批。
  - 幂等：同 key 同 body 重放 `idempotent_replay=true` 与相同 results/removed_count；同 key 不同 body → 409 `idempotency_key_conflict`，不二次删除；过期 key 可重新执行；同 key 不同用户隔离；无 key 重试自然幂等。
  - 分页口径：收藏引用已删除/未分析文章时 `total` 与 rows 一致（修复后 JOIN），`has_more` 正确。
- **错误 envelope**：更新 `tests/test_wire.py:50-55,87-99,102-121,124-143` 精确断言为含 `error` 对象的新 shape（保留顶层 code/msg/data）；401/403/404/409/422/429/503/500 的 `error.code/status/message/retryable/retry_after_seconds` 与 header 一致性；503 retryable=false 不被 GET 自动重试（客户端契约测试）；旧 `error` 对象/FastAPI detail 仍被客户端解析。
- **分页 meta**：articles exact count/has_more；search truncated → lower_bound + has_more；favorites/history JOIN 修复；notifications/search-history/admin users/logs 的 count/has_more/scope；jobs list `offset/status/meta`（若纳入实现）。
- **幂等**：`POST /v1/jobs` 同 key 同 payload 在 job 完成后仍返回同一 job id、只创建 1 行/1 次执行；不同 payload 409；`force=true` checklist 同 key 只调 1 次 LLM（stub 计数）；admin create/reset-password 重放不二次重置且响应中明文密码仅首次；改密同 key 重放 `changed:true`。
- **历史 owner**：详情 GET 一次 → browse_history 1 行；连续 GET 仍 1 行且 `viewed_at` 更新；匿名 GET 不写；只读部署 GET 200 且不写；`record_history=false` 不写；显式 POST 兼容可写/自然幂等。
- **Jobs 状态**：fixture 对应后端字段（queued/running/succeeded+partial/succeeded+degraded/queued+budget/queued+circuit_open/failed/cancelled）映射纯函数测试（前端/JVM fixture 同时断言）；后端不写 `paused` 进 status、不新增未经批准的 status。

### 9.2 Web（Vitest，新增测试文件；不运行带 --fix 的 lint）

- `tests/contractV2.spec.ts`：加载 v2 `expectations.json` + 全部错误/成功/分页/batch/jobs fixture；断言错误 code/machineCode/retryable/retry_after/recovery_class 与共享期望一致；articles/favorites/history/search meta `total_scope/count/has_more`；batch 客户端函数解析 200 并只核对 removed 项；jobs deriveJobViewState 与 fixture expected 一致。
- 页面层（由 WP7 owner 接）：`removeFavorites` 调 batch API 而非逐条 DELETE；`removed=false` 不扣总数、用 `favorite_total` 对账；部分失败（invalid/already_absent）提示；超时复用同 key 重试；末页回退有效页；停止轮询不产生 cancelled；历史不额外 POST。
- 错误分类一致性：`classifyRecovery` 纯函数单测覆盖 401/403/404/409/422/429/503 retryable true/false/timeout/network。

### 9.3 Android（JVM 单测；本阶段不连设备/模拟器）

- `ContractV2Test.kt`：与 Web 同一 v2 目录 fixture/manifest 校验；`parseApiError` 的 code/machineCode/retryable/retryAfter/classification；batch DTO 字段解析（removed_count/removed/status/code/retryable/favorite_total）；`deriveJobViewState` 7 状态映射与 expected 一致；缺字段/null/未知 status 不崩。
- `ArticleViewModel`/`ArticleRepository`（若由 WP8 owner 修改）：打开详情成功仅 1 次 GET、0 次 POST recordHistory；显式兼容 POST 仍可工作；历史回滚不受影响。
- `ProfileViewModel`（WP8 owner 接）：batch 成功仅移 removed true 项并按服务器 total 对账；超时/503 保留旧数据并可同 key 重试；无效项逐项提示。

### 9.4 验证边界

- 本设计任务没有运行任何测试/构建/生产命令；上述测试为待实现与待运行计划。
- 合成 fixture 通过不等于真实服务联调；真实隔离后端 E2E 必须使用 disposable DB（WP7/WP11 计划）；不得以 mock 结果宣称契约真实验证。

## 10. 兼容、灰度、回滚与迁移

1. **服务端先 additive 发布**：新增 batch 端点、`error` 嵌套对象、分页新增字段、jobs list meta/offset/status（可选）均为 additive；旧 `code/msg/data/details` 与旧 `status` 语义保留；旧客户端应忽略未知字段。
2. **错误 envelope 变更**：新增 `error` 不删除旧字段；旧客户端解析顶层仍工作；新客户端兼容旧后端（仅顶层、无 error/retryable/retry_after，使用状态码兜底）。回滚：服务端停止输出 `error` 即可，新客户端不假设必有。
3. **批删灰度**：服务端部署批删端点后，客户端可按构建开关/版本先小范围启用；未启用或服务端 404/405 时回退逐条 DELETE（修复 removed 语义后）并刷新对账；服务端端点保留不删，回滚客户端只需关闭调用开关，无数据迁移。
4. **历史 owner**：Android 删除 POST 调用是无数据迁移的客户端改动；后端 GET 自动写保持默认；回滚客户端 POST 也不会造成行重复（upsert），但会恢复双写。
5. **幂等表**：纯新增表/索引，旧数据不迁移；不启用端点的旧路径不受影响；清理任务失败不影响业务；回滚可停用幂等逻辑，表留待清理（不删除用户业务数据）；不要直接把含临时密码/正文的响应写入表。
6. **数据库迁移**：由唯一 migration owner 串行执行；禁止与 WP1/WP3 并行改 `db.py` 的 schema 版本/早退条件；先在副本验证新旧镜像兼容（WP10 备份/回滚流程），生产变更不在本任务授权范围。
7. **观测与停止条件（灰度时）**：按 `error.code` 统计 5xx/409/422/503 分类；batch p95/大小/回滚次数/重复 key 命中；收藏 total 与 UI 差异；DB busy/WAL 增长；如果 503 busy 上升、partial/already_absent 异常增长、用户总数不一致或出现二次扣费/重复 job，则停止客户端启用并回滚开关（不删数据）。
8. **生产操作边界**：本任务不部署、不重启、不改配置、不碰 `E:\newsdocker\v3`、不发生产 HTTP、不执行生产 migration；实际灰度需负责人授权与隔离验证证据。

## 11. 未确认项 / 待负责人拍板

| ID | 未确认事项 | 当前建议/影响 | Owner/决定点 |
|---|---|---|---|
| OPEN-1 | 批量删除路径名与 max batch | 建议 `POST /v1/me/favorites/batch-delete`，max 100/请求；若产品要求一次 200+ 需改上限或分块策略 | API owner/产品 |
| OPEN-2 | 是否要求批删必须带 Idempotency-Key | 建议客户端始终带、服务端可选（无 key 自然幂等但丢原 count）；是否做强制 400 待定 | API owner |
| OPEN-3 | 幂等表 TTL/存储内容 | 建议 24h、只存 hash+脱敏响应；checklist 响应含用户可见内容是否需要短存/只存元数据待隐私评审 | 负责人/隐私/WP10 |
| OPEN-4 | 含临时密码的管理写重放策略 | 建议不存明文，重放密码置 null + 提示重新生成；可能影响管理员体验，需产品确认 | 负责人/管理端 owner |
| OPEN-5 | 历史写入最终 owner | 本设计推荐 A（后端详情 GET）；若负责人坚持 GET 严格只读则改方案 B（Web 需新增 POST，Android 已有） | 负责人/WP7/WP8 |
| OPEN-6 | `record_history=false` 是否需要/命名 | 建议 additive query，默认 true；不传保持兼容 | API/客户端 |
| OPEN-7 | 分页 `total_scope` 是否保留 `candidate` 别名 | 建议冻结 exact/lower_bound，旧 candidate 客户端兼容为 lower_bound；需同步旧 fixture 测试 | API/契约 owner |
| OPEN-8 | favorites/history total JOIN 修复是否影响历史脏数据 | 修复后 total 可能变小（隐藏孤儿收藏）；需确认是否另外清理孤儿，不做数据删除 | WP1/DB owner |
| OPEN-9 | `/v1/jobs` 是否实现 `status/offset` 与 meta | 当前被客户端发送但忽略；若纳入本次需改 handler + 测试，否则 docs 标注 unsupported | API owner |
| OPEN-10 | Jobs paused 判定边界 | 是否额外把 `status=queued` + `retry_after_seconds>0` 且无 error_category 也判 paused；当前建议只在明确 error_category/retry 等待时判 paused | 客户端/API |
| OPEN-11 | 取消接口/服务端 cancelled 语义 | 当前无取消接口；fixture 仅保留未来显式 cancelled；不要在客户端伪造 | 负责人/WP4/API |
| OPEN-12 | 管理站点代理超时/幂等跨服务 | insight→crawler 写非原子；当前仅 `GET /v1/admin/sites` 对账；是否实现请求幂等/补偿待定 | API/crawler owner |
| OPEN-13 | v2 fixture 目录 vs 覆盖旧目录 | 本设计推荐新目录避免并行冲突；若必须沿用旧 `wp9-contract/`，须等 WP7/WP8 完成并三处同步替换 | lead/契约 owner |
| OPEN-14 | 真实后端契约 E2E 的 staging DB 与凭据 | 需 disposable 数据库/隔离服务；本任务不执行；Android 真机/AVD 按 WP8/WP11 授权流程另定 | lead/WP7/WP8/WP11 |
| OPEN-15 | SQLite 版本/部署 Python 是否支持新特性 | 本设计避免依赖 `RETURNING`；使用 SELECT+DELETE 可移植；迁移前在副本验证 | 后端 owner/运维 |

## 12. 交付与证据边界

- 本任务产出仅：`E:\news\docs\implementation-reports\wp9-contract-design.md`。
- 未修改任何业务源码、测试、fixture、数据库、生产配置/容器；未 commit/push/reset/clean；未发生产请求；未运行测试/构建/设备操作。
- 代码证据为只读快照；历史报告数字/测试结论来自既有文档，未在本任务重跑。
- 实施完成后按交接模板记录：WP 编号/owner、开始 HEAD+工作区状态、修改文件与 API/视觉行为、复现/测试命令与结果、性能/质量/操作次数对比、隐私/迁移/部署影响、feature flag/回滚、未达标/证据路径、是否触碰生产。
