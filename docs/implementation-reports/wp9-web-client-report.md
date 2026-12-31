# WP9 Web 客户端契约接入报告（v2 fixture / 错误分类 / 分页 / 批量删除 / 幂等）

- **WP 编号 / owner**：WP9 / wp9-web（子代理）
- **任务**：tree=tree-3415291689184691；task-22（shared task，claim 后完成 complete）
- **仓库范围**：仅 `E:\insight-web` 与报告；未修改后端、Android、生产配置/容器/DB
- **开始状态**：branch `fix/nginx-api-key-passthrough`，HEAD `397533e`；工作区存在 WP7 既有未提交改动（protected，未 reset/clean/覆盖）；本轮未 commit/push/reset/clean
- **基线测试**：`npm run test` 37 files / 514 tests passed（改前实测）
- **结束状态**：同 HEAD、同既有 dirty 基础 + 本轮修改；`npm run test` 41 files / 591 tests passed
- **是否触碰生产**：否（未发生产请求、未部署/重启/改配置、未运行生产 migration）
- **约束执行**：未运行带 `--fix` 的 `npm run lint`；ESLint 使用只读 `npx eslint . --ext .ts,.vue`；stylelint 使用无 `--fix` 的 `npm run lint:style`；所有测试命令前清除全部大小写代理变量

## 1. 修改文件清单

### 镜像 fixture（新增，48 文件）
- `tests/fixtures/contract-v2/**`：从权威目录 `E:\news\docs\implementation-reports\wp9-contract-v2\` 逐字节复制全部文件（44 个 fixture JSON + `expectations.json` + `README.md` + `verify.mjs` + `manifest.sha256`）
- 权威目录与镜像 `node verify.mjs` 均输出 `ok: true`（files=48、json_files=45、manifest_entries=47、errors=21、pagination=3、search=6、batch=2、jobs=11）与 `ALL CHECKS PASSED`

### 业务源码
- `src/utils/pagination.ts`（新增）：`TotalScope`、`normalizeTotalScope`（`candidate`→`lower_bound`，未知值保守为 `lower_bound`，缺失返回 `undefined` 兼容旧服务）、`totalScopeIsLowerBound`、`formatTotalLabel`
- `src/api/http.ts`：
  - 新增 `RecoveryClass` / `classifyRecovery`（reauth/permission/not_found/conflict/validation/retry_wait/retry_later/none）与 `RECOVERY_ACTION_TEXT` / `recoveryActionText`；
  - `ParsedErrorBody` 与 `HttpError` 增加 `status`/`recoveryClass`/`retryAfterAt`；
  - 兼容旧顶层 `{code,msg,data,details}`、旧 `error` 对象、FastAPI `detail` 与新增 `error{code,status,message,details,retryable,retry_after_seconds,retry_after_at}`；`Retry-After` 头优先于 body；
  - 显式 `error.retryable=false`（含 503）压制自动重试；429 无 Retry-After 不自动重试；
  - 500/502/503 用户安全提示移除本地后端地址等内部信息；不把 `details` 渲染到页面。
- `src/api/account.ts`：
  - `PageMeta` 扩展 `count/has_more/total_scope/as_of`；`ListResult` 增加 `totalScope/count/hasMore`（仅服务端给出 v2 字段时附加，旧形状/旧测试兼容）；
  - 新增 `BatchDeleteResponse` / `BatchDeleteResultItem`、`normalizeBatchDeleteResponse`（缺字段不崩、`removed` 严格 `=== true`、未知 status 原样保留）、`createIdempotencyKey`；
  - 新增 `batchRemoveFavorites`：`POST /v1/me/favorites/batch-delete` + `Idempotency-Key`，按 ≤100 分块、每块独立 key；409/503 抛出带分类与 `retryAfterSeconds` 的 `HttpError`；404/405 灰度回退逐条 `DELETE`，仅 `removed===true` 计为删除；合并 `favorite_total`/`meta.favorite_total`；
  - `recordHistory` 保留为兼容/回补入口并标注非正常详情流程第二写者。
- `src/api/search.ts`：补充 `semantic_status`、`fallback_reason`、`fallback_message`、`semantic_candidates_truncated`、`embedding_coverage`、`semantic.*` 截断/补集字段、`retrieval`、`relevance.semantic_score` 类型；`total_scope` 说明更新为 exact/lower_bound（candidate 兼容别名）。
- `src/api/jobs.ts`：新增 `JobRecovery`、`JobViewState`、`deriveJobViewState`（9 级优先级：cancelled→failed→partial→degraded→succeeded→paused→queued→running→unknown）、`isPausedJob`；`normalizeJob` 保留 `recovery`、`idempotent_replay`、`recovery_attempts`、`last_recovery_at`；`jobStatusLabel` 对 recovery 暂停显示“已暂停”；`jobChangeFingerprint` 纳入 recovery 关键字段；导出 `createIdempotencyKey`。
- `src/components/AppPager.vue`：新增 `totalScope` prop（默认 undefined）；`lower_bound` 时不渲染 Element Plus “共 N 条”，改为“至少 N 条”，隐藏精确总数宣称。
- `src/views/ProfileView.vue`：
  - 收藏/历史列表保存 `totalScope`；`lower_bound` 展示“至少 N 条”（工具栏、分页、历史提示），缺失 `total_scope` 保持旧展示；
  - 批量取消（>1 条）优先调用 `batchRemoveFavorites`（带每次操作 key；旧 mock/缺导出时回退逐条路径）；单条仍走 `DELETE` 且仅 `removed===true` 才移除/扣减；
  - 批量响应：只移除 `removed===true` 与 `already_absent`，但仅 `removed_count` 计删除；用 `favorite_total` 覆盖总数；`invalid`/失败项保留并提示、不可重试项不显示重试按钮；缺 results 不猜测成功；
  - 503/超时/网络等不确定结果：不先扣总数、保留旧列表、失败项可重试且复用同一 `Idempotency-Key`；200 已提交响应后的失败重试生成新 key；409 `idempotency_key_conflict` 非重试、提示冲突；
  - 与现有 pending/去重/有限并发/删除与翻页竞态/末页回退有效页/401-403 只读权限态整合；列表受服务端事实对账。
- `src/views/SearchView.vue`：
  - `total_scope` 统一解析：exact/lower_bound/candidate 别名/未知值；`truncated=true` 视为下界；`has_more=true` 在 exact 下不再误判下界；缺失 scope 保持旧逻辑；
  - 截断提示区分 keyword 打满、semantic 候选 top-K、hybrid 关键词侧截断（不冒充语义候选截断）、语义补集上限；
  - 回退 (`semantic_status=fallback`/`fallback_reason`) 显示 user-safe `fallback_message`，不展示内部枚举/异常；`embedding_coverage.index_state=updating` 或 missing>0 时显示“语义索引更新中”。
- `src/views/JobsView.vue`：
  - 卡片输出 `data-view-state`（派生 view_state），保留旧 status 语义（paused 不写入 status）；
  - recovery 暂停显示“作业已暂停”、用户安全 reason、下一步（等待/自动恢复/手动恢复/管理员）、`auto_resume_attempts/max`；`retry_after_seconds=0` 或 manual_resume 时不显示虚假倒计时；
  - `manual_resume`/`resume_available` 提供“恢复作业”按钮（调用 `resumeJob`，403/失败显示 user-safe 文案）；
  - G10 最小提交 UI：分析条数 1–1000、强制重新分析开关、提交分析作业；提交中防重复；失败重试复用同一 `Idempotency-Key`，修改表单生成新 key；202 仅表示已接收并跳转作业 ID；`idempotent_replay` 显示“幂等重放”提示与标签；
  - 停止轮询不伪造 cancelled，保留既有 401/403/网络重试语义。
- `eslint.config.js`：忽略 `tests/fixtures/**`（逐字节契约镜像含 `verify.mjs`，不参与本地 ESLint；避免修改镜像破坏哈希一致性）。

### 测试与 E2E
- `tests/contractV2.spec.ts`（新增，57 tests）：先校验 `manifest.sha256`（47 文件哈希、无多缺文件）再消费 `expectations.json`；权威目录存在时逐字节比对；遍历 errors（21 个）断言业务码/机器码/user-safe message/retryable/retry_after_seconds/retry_after_at/recovery_class，及 `auto_retry_get=false` 全部只请求 1 次；pagination（3）、responses（1）、search（6）字段与 retrieval；batch_delete（2 fixture 恒等式、POST/key/replay/503/409、404/405 回退、>100 分块、缺 results 容错）；jobs（11 fixture view_state/recovery/source_status 不变、未知状态、submit replay）；历史单写（ArticleView 不引用 recordHistory、兼容 POST 仍可用）。
- `tests/wp9SearchContractView.spec.ts`（新增）：挂载 SearchView 消费 6 个 v2 搜索 fixture，验证 keyword exact/truncated、semantic truncated/fallback/updating-complement、hybrid 关键词截断文案、candidate 别名/未知 scope/exact+has_more。
- `tests/wp9ProfileBatch.spec.ts`（新增）：挂载 ProfileView 验证 batch-delete 优先与 Idempotency-Key、removed/already_absent/invalid/favorite_total 对账、invalid 不可重试、503 保留列表/总数/不泄漏 details/重试复用同 key、409 无重试、200 中 retryable failed 项重试、lower_bound 展示“至少 N 条”。
- `tests/wp9JobsView.spec.ts`（新增）：挂载 JobsView 验证 paused-budget/paused-circuit/queued/running/succeeded/partial/degraded/failed/cancelled 的 `data-view-state` 与文案、无虚假倒计时、恢复作业按钮与 403、提交 202/防重复点击/幂等重放提示/失败同 key 重试/修改表单换 key。
- `e2e/wp7-regression.spec.ts`、`e2e/support/mock-api.ts`（更新）：WP7-P1 的批量取消 mock 改为 v2 `POST /api/v1/me/favorites/batch-delete` 契约（带 Idempotency-Key 断言、逐项 removed/failed 结果），保留部分失败/逐项重试/removed=false 不扣总数断言；mock-api 增加批删默认路由。

## 2. 契约覆盖对照

| 契约项 | 状态 | 证据 |
|---|---|---|
| v2 全部文件逐字节镜像 + manifest 校验 | 已实现 | `tests/fixtures/contract-v2/` 48 文件；`node verify.mjs`；`contractV2.spec.ts` manifest/权威比对 |
| 错误 envelope 旧/新兼容 + recovery_class | 已实现 | `http.ts`；21 个 error fixture 全部断言；`auto_retry_get=false` 单请求测试 |
| Retry-After 头/体一致、retryable=false 压制 | 已实现 | `parseErrorPayload`/`HttpError`；503-not-retryable、429-no-retry-after、batch 503 测试 |
| 分页 exact/lower_bound/count/has_more、candidate 兼容 | 已实现 | `pagination.ts`、SearchView/ProfileView/AppPager；分页/搜索/页面测试 |
| 批量收藏删除（POST、key、逐项结果、favorite_total、重放/冲突/503/404-405 回退） | 已实现（客户端） | `account.ts`、`ProfileView.vue`；`contractV2.spec.ts`、`wp9ProfileBatch.spec.ts` |
| Job view_state 9 态派生 + paused/partial/degraded/cancelled 不伪造 | 已实现 | `jobs.ts`、`JobsView.vue`；`contractV2.spec.ts` 11 fixture、`wp9JobsView.spec.ts` |
| 幂等键重放标记 / G10 提交 UI | 已实现（最小表单） | `jobs.ts`、`JobsView.vue`、`wp9JobsView.spec.ts` |
| 历史单写：Web 只 GET，不额外 POST | 已实现（保持） | `ArticleView.vue` 无 recordHistory；`contractV2.spec.ts` 源码守卫 + 兼容 POST 测试 |

## 3. 测试命令与实际结果

所有命令均在 `E:\insight-web` 执行，执行前清除全部大小写 proxy 环境变量：

| 命令 | 结果 | 备注 |
|---|---|---|
| `node E:\news\docs\implementation-reports\wp9-contract-v2\verify.mjs` | exit 0，`ALL CHECKS PASSED` | files=48 / manifest_entries=47 |
| `node tests/fixtures/contract-v2/verify.mjs` | exit 0，`ALL CHECKS PASSED` | 镜像一致 |
| `npm run test -- --reporter=dot` | **exit 0：41 files / 591 tests passed** | 基线 37/514；新增 4 个 spec（77 tests） |
| `npm run typecheck` | **exit 0** | vue-tsc 无错误 |
| `npx eslint . --ext .ts,.vue`（只读，无 --fix） | **exit 0** | 无 error/warning |
| `npm run lint:style`（只读，无 --fix） | **exit 0** | 0 errors |
| `npm run build` | **exit 0** | 仅既有 chunk >500kB 警告（echarts 507.71kB / gzip 169.39kB）；已重建 dist |
| `E2E_PORT=4322 npx playwright test e2e/wp7-regression.spec.ts e2e/p0-contract-resilience.spec.ts --reporter=line --output %TEMP%\wp9-web-pw-out2` | **exit 0：26 passed (40.0s)** | 首次运行 WP7-P1 因 mock 未覆盖新批删端点失败 1 项；更新 mock/P1 后复跑全过 |

说明：Playwright E2E 均为本地 mock 契约（webServer 本地 Vite 127.0.0.1），不代表真实后端联调；未触生产或真实服务。

## 4. 隐私 / 迁移 / 部署影响

- 隐私：错误解析只保留 user-safe message 与结构化字段；页面不渲染 `error.details`；移除 502/503 文案中的本地后端地址；测试用合成 fixture 数据，无真实 token/正文/用户信息；测试断言不泄漏内部 details（503 用例带 canary 字段并断言页面不显示）。
- 迁移：纯客户端 additive 适配；旧服务缺 `error`/`total_scope`/`recovery`/`idempotent_replay`/批删端点时全部有兼容/回退路径；旧 `tests/fixtures/contract/` 与旧测试未改。
- 部署/回滚：无需数据迁移。批删端点不可用（404/405）自动回退逐条 DELETE（仅 `removed===true` 计删除并刷新对账）；可通过回滚前端构建关闭批删/提交 UI；后端无需配合回滚；未改任何生产配置。
- 既有工作区：保留 WP7 未提交改动，仅在其上做最小增量；未 commit/push/reset/clean。

## 5. 未验证 / 残余事项

1. **真实隔离后端联调未运行**：后端 WP9 batch-delete/error envelope/分页字段/幂等键实现（task-21）尚未完成/部署；本轮仅使用冻结 v2 fixture + 本地 mock（Vitest/Playwright），未对真实 `news-insight` + disposable DB 发请求。批删真实 200/409/503、idempotent_replay、jobs paused/manual_resume 等需后端落地后联调验证。
2. **全量 Playwright/E2E 矩阵未重跑**：本轮只定向跑 `wp7-regression.spec.ts` + `p0-contract-resilience.spec.ts`（26 passed）；其余 P0/a11y/states/matrix 未重跑，不沿用历史结果宣称覆盖。
3. **G10 提交 UI 为最小表单**：仅支持 `limit`(1–1000) 与 `force`（对齐当前后端 `POST /v1/jobs` 字段）；未做复杂参数/并发度配置；真实 202/幂等重放联调待后端。
4. **手动恢复按钮**：调用 `resumeJob` 后以返回 job 状态接管轮询；真实管理员权限/重复恢复 409 的服务端行为待联调（当前仅测 403 文案）。
5. **构建警告**：echarts chunk >500kB 为既有警告，未在本任务处理。

## 6. 结论

WP9 Web 客户端契约接入完成并通过本轮门禁（591 Vitest、typecheck、只读 ESLint、只读 stylelint、build、定向 Playwright 26、fixture verify）。真实后端契约 E2E 与全量 E2E 矩阵明确列为未验证；未触碰生产。

---

## 7. 独立审查（wp9-clients-review.md）修复记录（第二轮）

- **审查结论来源**：`E:\news\docs\implementation-reports\wp9-clients-review.md`（Web + Android 合并审查，Web 1 Must + 多项 Should；Android Must-1 属 Android 侧，不在本 Web 报告范围）。
- **本轮仅改 `E:\insight-web` 与报告/测试**；未 commit/push/reset/clean；未运行带 `--fix` 的 npm run lint；未触生产；未改后端/Android。

### 7.1 Must 修复

1. **Must-2（Web 分页缺失 `total_scope` 仍显示“共 N 条”）→ 已修复**
   - `src/utils/pagination.ts`：`formatTotalLabel` 仅在显式 `total_scope==='exact'` 时返回“共 N 条”；`lower_bound`/`candidate`/未知值返回“至少 N 条”；缺失 scope 返回“至少 N 条（总数未确认）”。`totalScopeIsLowerBound` 对缺失/未知保守为 true；新增 `isMissingTotalScope`。
   - `src/views/SearchView.vue`：缺失 scope 时不宣称精确总数，状态行显示“共找到至少 N 条结果（总数未确认）”；`total_scope!=='exact'` 或 `truncated` 均按保守下界处理；显式 exact + has_more 不误判为下界。
   - `src/views/ProfileView.vue`：收藏/历史总数改用统一 `formatTotalLabel`；缺失 scope 展示“至少 N 条（总数未确认）”，历史头部同步保守文案；不再固定“共 N 条”。
   - `src/components/AppPager.vue`：非 exact（含缺失）不渲染 Element Plus “共 N 条”，按口径显示保守文案；新增 `hasMore`，`lower_bound && hasMore` 时允许额外一页并同步页数/分页总数/边界校验。
   - 附带同步 `src/api/articles.ts` 透传 `/v1/articles` 的 `total_scope/count/has_more`，`CategoryView.vue` 状态行与分页同样保守处理，避免其他列表残留精确口径。
   - 旧测试 mock 补齐显式 `totalScope:'exact'`（Profile/Search/E2E mock），新增缺失 scope、`lower_bound+has_more` 页数、AppPager 保守文案等回归测试。

2. **Must-3（Web 批删 503 后单条重试绕过原 Idempotency-Key 且不对账）→ 已修复**
   - `src/views/ProfileView.vue`：新增 `failedBatchContexts` 记录失败批次 `{key, ids}`；503/超时等不确定失败后，点击任一失败项的**单条“重试”**会展开为原批次全部当前可见项，以**原始请求体 + 原 Idempotency-Key** 调用 `batchRemoveFavorites` 命中服务端重放；不再退化为无 key 单条 DELETE。
   - 重放响应按服务端事实处理 `removed===true`/`already_absent`/失败项，并用 `favorite_total` 覆盖总数；200 响应后清理该批次 key/context（后续无效项重试属新操作）；重放成功后清除失败项并展示“服务端幂等重放”。
   - 新增 `wp9ProfileBatch.spec.ts` 用例：503 后点单条重试断言第二次调用仍为 `batchRemoveFavorites`、ids/body 与原批次一致、key 相同、最终列表/总数按重放结果收敛且不调用 `removeFavorite`。

### 7.2 Should 处理结果（Web 范围）

| 编号 | 处理 | 证据 |
|---|---|---|
| S1 Jobs 原文/内部分类展示 | **已修复** | 新增 `src/utils/safeMessage.ts`（过滤 traceback/SQL/provider/内部 URL/key 特征）；`JobsView.vue` 的 `job.error`、轮询错误、恢复/提交错误均走 user-safe 过滤；失败标题不再展示 `error_category`；新增 canary 页面测试断言不出现 `provider_timeout`/Traceback/SQL/internal URL |
| S2 缺失 scope 测试固化 | **已修复** | 见 Must-2；旧测试 mock 显式 exact，新增缺失 scope 的 Search/Profile 收藏/Profile 历史/AppPager 用例 |
| S3 404/405 回退缺 `removed` 归 already_absent | **已修复** | `account.ts` 回退逐条 DELETE 时区分 `removed===true` / 显式 `removed:false` / 缺字段或空响应；缺字段归 `failed/unconfirmed_remove/retryable=true`，不擅自确认移除；`ProfileView` 对 `unconfirmed_remove` 触发重拉对账并保留失败项；补 account 与页面级回退缺字段测试 |
| S4 200 缺 results 但带 favorite_total 不应用/不对账 | **已修复** | `ProfileView.vue` 在无移除项时也应用 `favorite_total`（覆盖总数并置 exact），缺 results/缺单项结果时触发 `loadFavorites` 对账；新增页面测试 |
| S5 >100 分块后续块失败丢弃前面成功块 | **已修复** | `account.ts` 后续块失败时保留已完成块结果与 `favorite_total`，生成失败块 pseudo results 与 `chunk_failures`（含原 ids/key/retryable/retry_after），首块/单块失败仍抛原 HttpError；`ProfileView` 消费 `chunk_failures` 记录重放上下文；新增“块1成功、块2 503”测试 |
| S6 下界+has_more 页数/AppPager | **已修复** | `AppPager` 新增 `hasMore`，`lower_bound && hasMore` 允许额外一页；`ProfileView` 下界+has_more 传递并允许翻页；新增 AppPager 与 Profile 页面测试（第 1/2 页、offset=20 请求） |
| S7 recovery_class 业务码/边缘 | **已修复** | `http.ts` 的 `classifyRecovery` 支持顶层五位数业务码前缀（HTTP 200 的 40402/40904/42203/42901 等）与 machine code 映射，405/413 归 validation；补 HTTP 200 旧 envelope 业务码、405/413、success none 等测试 |
| S8 Web 测试缺口 | **已修复** | 新增真实 GET 重试循环测试（429 Retry-After 2s、500 无等待指数退避 2 次、503 Retry-After 60s 在提高上限后按头等待）；新增 Retry-After 头/体冲突头优先测试；`header-only 503` 已由既有 `http.spec.ts` 覆盖，404/405 回退均补缺字段场景 |
| S9 Android fingerprint | 不适用（Web 已在 `jobChangeFingerprint` 包含 recovery 字段；Android 侧不在本任务范围） | `src/api/jobs.ts` |
| S10 Web 旧服务无 recovery paused 文案不一致 | **已修复** | `jobs.ts` 对 `deriveJobViewState==='paused'` 统一返回“已暂停”；`JobsView.vue` 对无 recovery 的旧服务按 `error_category` 派生安全暂停原因/下一步/预计时间，不显示“排队等待重试”；暂停/恢复/下一步文案与 `data-view-state=paused` 一致；补旧服务无 recovery budget/circuit 页面测试并同步旧单测/E2E 断言 |

### 7.3 本轮修改文件（追加）

- 源码：`src/utils/pagination.ts`、`src/utils/safeMessage.ts`（新增）、`src/api/http.ts`、`src/api/account.ts`、`src/api/articles.ts`、`src/api/jobs.ts`、`src/components/AppPager.vue`、`src/views/ProfileView.vue`、`src/views/SearchView.vue`、`src/views/JobsView.vue`、`src/views/CategoryView.vue`
- 测试：`tests/contractV2.spec.ts`、`tests/wp9ProfileBatch.spec.ts`、`tests/wp9SearchContractView.spec.ts`、`tests/wp9JobsView.spec.ts`、`tests/components.spec.ts`、`tests/profileView.spec.ts`、`tests/wp7ProfileRegression.spec.ts`、`tests/searchView.spec.ts`、`tests/wp7SearchContract.spec.ts`、`tests/contract.spec.ts`、`tests/jobsView.spec.ts`、`tests/wp7JobsRegression.spec.ts`、`tests/fixtures/wp7/search-semantic-fallback.json`
- E2E mock/断言：`e2e/support/mock-api.ts`（分页 mock 默认显式 exact）、`e2e/support/data.ts`（searchPayload 默认 total_scope exact）、`e2e/wp7-regression.spec.ts`（旧服务 paused 文案）、`e2e/p0-contract-resilience.spec.ts`（G11a paused/user-safe 文案）
- 仍保留既有 WP7 未提交工作区改动；未 commit/push/reset/clean。

### 7.4 第二轮门禁结果（清全部大小写代理变量）

| 命令 | 实际结果 |
|---|---|
| `node tests/fixtures/contract-v2/verify.mjs` | exit 0，`ALL CHECKS PASSED`（48 files / 47 manifest / 21 errors / 3 pagination / 6 search / 2 batch / 11 jobs） |
| `npm run test -- --reporter=dot` | **exit 0：41 files / 606 tests passed**（较上轮 591 新增 15 项回归） |
| `npm run typecheck` | **exit 0** |
| `npx eslint . --ext .ts,.vue`（只读，无 --fix） | **exit 0**（无输出） |
| `npm run lint:style`（只读，无 --fix） | **exit 0** |
| `npm run build` | **exit 0**（仅既有 echarts >500kB 警告） |
| `E2E_PORT=4323 npx playwright test e2e/wp7-regression.spec.ts e2e/p0-contract-resilience.spec.ts e2e/p0-search.spec.ts e2e/p0-category.spec.ts --reporter=line` | **exit 0：56 passed (1.0m)** |

### 7.5 仍列未验证

- 真实隔离 `news-insight` 后端联调仍未运行（后端 task-21 WP9 实现未落地/未部署）；本轮仍为冻结 fixture + 本地 mock 契约验证。
- Playwright 仍只跑上述 4 个定向 spec（56 passed）；其余 P0/a11y/states/matrix 未重跑。
- Android 侧 Must-1（manual_resume 入口）与 Android 相关 Should 属 Android 任务/报告范围，未在本 Web 任务修改。
- 未触碰生产；未 commit/push；构建仍仅既有 echarts chunk 警告。

---

## 8. 第二轮复审 R2/R4/R5 修复记录（第三轮）

- 复审依据：`wp9-clients-review.md` §9（Web R2 新分页回归、R4 多失败批次聚合重试边界、R5 旧注释口径）。
- 本轮仅改 `E:\insight-web` 与报告/测试；未 commit/push/reset/clean；未运行带 `--fix` 的 npm run lint；未触生产；未改后端/Android。

### 8.1 R2：CategoryView lower_bound+has_more 页数双加
- 修复：`CategoryView.vue` 新增 `baseTotalPages`；`totalPages` 仅在内部保留“基础页数 + has_more 额外一页”用于页码守卫/越界请求回退；传给 `AppPager` 的 `:total-pages` 改为 `baseTotalPages`，由 `AppPager` 统一只加一次 `hasMore` 额外页。
- `CategoryView.changePage` 增加 `next < 1 || next > totalPages` 上限/下限校验，越界 emit 不再发请求/改页码。
- 新增 `tests/category.spec.ts` 用例：total=20 / pageSize=10（基础 2 页）+ lower_bound + has_more 时只显示 3 页（不是 4 页）、第 3 页可翻且请求 offset=20、越界页码 99 被拒绝；另补缺失 `total_scope` 状态行“至少 N 条公告（总数未确认）”测试。

### 8.2 R4：ProfileView 多失败批次聚合重试只重放第一批
- 修复：`ProfileView.vue` 在 `removeFavorites` 入口识别所选目标涉及的 `failedBatchContexts`：当存在 **>1 个不同 key 的失败上下文**，或失败上下文项与全新选择混合时，按上下文 key 分组（每组包含该上下文原 ids 中当前可见项；无上下文的新选择单独成组），逐组串行调用 `removeFavorites(groupIds)`，每组走既有单上下文重放逻辑，使用各自的**原 key + 原请求体（原批次 ids）**；只有该组响应/失败后清理该组上下文，不再误用第一批 key 或清空其他批次上下文。
- 新增 `tests/wp9ProfileBatch.spec.ts` 用例：同一页先后两次不同 key 批次 `[a,b]`、`[c,d]` 各 503 后点击“重试失败项”（4 项）→ 断言追加两次 `batchRemoveFavorites` 调用分别为 `(['a','b'], key-batch-1)` 与 `(['c','d'], key-batch-2)`，最终 4 项全部移除、空态、失败列表清空且未调用单条 `removeFavorite`。

### 8.3 R5：旧分页注释同步
- 修复：`src/utils/pagination.ts` 注释改为“未知值保守按 lower_bound；缺失返回 undefined，但展示函数仍按‘至少/总数未确认’保守处理，不宣称精确总数”，与实现一致（Android `Pagination.kt` 注释属 Android 范围，本任务未改）。

### 8.4 第三轮门禁（清全部大小写代理变量）
| 命令 | 实际结果 |
|---|---|
| `npm run test -- --reporter=dot` | **exit 0：41 files / 609 tests passed**（第二轮 606，+3 新增回归） |
| `npm run typecheck` | **exit 0** |
| `npx eslint . --ext .ts,.vue`（只读，无 --fix） | **exit 0** |
| `npm run lint:style`（只读，无 --fix） | **exit 0** |
| `npm run build` | **exit 0**（仅既有 echarts >500kB 警告） |
| `node tests/fixtures/contract-v2/verify.mjs` | **exit 0 / ALL CHECKS PASSED** |
| `E2E_PORT=4324 npx playwright test e2e/wp7-regression.spec.ts e2e/p0-contract-resilience.spec.ts e2e/p0-category.spec.ts --reporter=line` | **exit 0：38 passed (56.5s)** |

### 8.5 仍列未验证
- 真实隔离 `news-insight` 后端联调仍未运行；仍为冻结 fixture + 本地 mock 契约验证。
- Playwright 仅定向运行上述 3 个 spec（38 passed）；其余 P0/a11y/states/matrix 未重跑。
- Android Must-2 残余（分类浏览分页口径）与 Android 注释 R5、Android 门禁时序 R3 属 Android 任务范围，本 Web 任务未修改。
- 未触碰生产；未 commit/push；构建仅既有 echarts chunk 警告。

---

## 9. WP10 审计补充项 G9：Nginx `client_max_body_size` 与客户端非 JSON 413 处理

- 依据：`E:\news\docs\implementation-reports\wp10-audit-plan.md` §5.3（Nginx 模板未显式设置 `client_max_body_size`，默认 1m，经 Web 反代的大请求会在 Nginx 层返回 HTML 413 而非 API 统一 JSON envelope）。
- **Nginx 模板** `deploy/nginx.conf.template`：在 http 顶层（对两个 server 及 `/insight/api/`、`/api/` 反代 location 均生效）新增 `client_max_body_size 9m;` 并附注释说明策略：后端全局上限 8 MiB（8388608 字节）；设为略高的 9m 使 8–9 MiB 请求仍能到达 API 并由后端返回统一 JSON 413/41301；超过 9m 时 Nginx 才直接返回 HTML 413，由客户端 http.ts 安全映射。仅改模板，未部署/未改生产容器或运行配置。
- **客户端 `src/api/http.ts`**：非 JSON 字符串响应处理——`413` 不再把 HTML/英文错误页作为 message 展示，统一走用户安全兜底文案；其他 HTML 网关错误先去标签保留纯文本（保持既有 502 测试行为）；`defaultStatusMessage(413)` 与 `describeStatus(413)` 返回“请求内容过大，请减少内容或分批后重试”；`413` 业务码 41301、`recoveryClass='validation'`、`retryable=false`，不自动重试（含 GET）；API 统一 JSON 413（`payload_too_large`）仍保留服务端业务消息与机器码。
- **测试**：
  - `tests/nginxTemplate.spec.ts`：断言渲染后去注释指令中唯一显式配置为 `client_max_body_size 9m;`（9m > 8 MiB），注释说明 8 MiB/JSON 413 策略，顶层指令不破坏原有块结构（仍为 4 个顶层块）。
  - `tests/contractV2.spec.ts`：新增非 JSON HTML 413 解析测试（安全中文 message 不含 `<`/HTML/nginx 原文、`code=41301`、`recoveryClass=validation`、`retryable=false`）与真实 `http.get` 不自动重试测试（仅 1 次请求、HttpError 属性正确）；新增 API 统一 JSON 413 `payload_too_large` 解析测试。
- **本轮门禁（清全部大小写代理变量）**：`npm run test -- --reporter=dot` **41 files / 612 tests passed**；`npm run typecheck` exit 0；`npx eslint . --ext .ts,.vue`（只读无 --fix）exit 0；`npm run lint:style`（只读）exit 0；`npm run build` exit 0（仅既有 echarts >500kB 警告）；`node tests/fixtures/contract-v2/verify.mjs` exit 0 `ALL CHECKS PASSED`。
- **未验证/边界**：本机无 nginx 二进制，未执行 `nginx -t` 或容器启动/真实反代联调；未触生产、未部署、未 commit/push。模板需在获授权的发布流程中重建/重启 Web 容器后生效。
- **修改文件**：`deploy/nginx.conf.template`、`src/api/http.ts`、`tests/nginxTemplate.spec.ts`、`tests/contractV2.spec.ts`、本报告。

---

## 10. WP11 最终门禁 Web 全量 E2E 两条确定性失败修复

- 依据：`E:\news\docs\implementation-reports\wp11-final-gates-news-insight-web.md`（原全量 115 条：113 passed / 2 failed；定向复现 2/2 failed）。仅改 Web E2E 测试/mock，不改业务逻辑/后端/Android/生产，未 commit/push，未运行带 `--fix` 的 lint。

### 10.1 修复内容
1. **`e2e/p0-home.spec.ts` C07（以及 C08 同类日期对齐）**：测试用 `page.clock.install({ time: new Date('2026-12-31T10:00:00+08:00') })` 固定页面时钟，但原 mock 用 `atDay(0)` 取 Node 真实日期（跨年后为 2027-01-01），导致首页“今日新增”按页面时钟统计为 0。将安装 fake clock 的 C07/C08 mock 文章 `published_at` 固定为与时钟一致的 `2026-12-31 09:00:00`（不改 HomeView 业务逻辑，标题/卡片显示与 fake clock 对齐）。
2. **`e2e/wp7-a11y.spec.ts` WP7-A11Y-PROFILE**：该测试原先只 mock 逐条 `DELETE /api/v1/me/favorites/{id}`，但批量取消已走 v2 `POST /api/v1/me/favorites/batch-delete`。在测试内新增 batch-delete mock：`f1` 返回 `status=removed, removed=true, removed_count=1`，`f2` 返回 `status=failed, removed=false, code=db_busy, retryable=true`，顶层计数与 `favorite_total=1`；保留原确认态/部分失败 axe 扫描、`.failed-ops` 可见、失败项“重试”按钮可见与 `aria-live=polite` 断言；操作结果文案按 v2 批删汇总断言“实际删除 1 / 未删除 1”与“成功 1 / 未变更 0 / 无效或失败 1”。原逐条 DELETE mock 保留作兼容。

### 10.2 验证结果（清全部大小写代理变量）
| 步骤 | 结果 |
|---|---|
| 定向复跑 `npx playwright test e2e/p0-home.spec.ts:212 e2e/wp7-a11y.spec.ts:28` | **exit 0：2 passed (10.6s)** |
| 全量 `npm run test:e2e`（`E2E_PORT=4325`，4 workers，retries=0） | **exit 0：115 passed (3.1m)**，0 failed / 0 skipped |
| 日志 | `E:\news\.local\wp11-gates\web-e2e-afterfix.log`（20,208 bytes，含完整 115 条结果与 `115 passed`） |
| `npm run typecheck` | exit 0 |
| `npx eslint . --ext .ts,.vue`（只读无 --fix） | exit 0 |

### 10.3 修改文件
- `e2e/p0-home.spec.ts`、`e2e/wp7-a11y.spec.ts`、本报告。
- 未修改任何 `src/` 业务代码、后端、Android、生产配置或容器；未 commit/push/reset/clean。




