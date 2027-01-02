# WP9 客户端实现报告：Web / Android 契约、错误解析与异步作业状态

- 实施时间：2026-12-30 22:53–23:40（Asia/Shanghai）；审查修复（task-27）：2026-12-30 23:52–2026-12-31 00:16（Asia/Shanghai）；空安全修复（task-33）：2026-12-31 00:52–01:08（Asia/Shanghai）
- 说明：本报告为初版实施记录；已按审查 S-8 修正文件清单/计数并同步最终验证数据。审查修复（task-27）见 `wp9-fix-report.md`，空安全修复（task-33）见 `wp9-null-safety-fix.md`。**§3–§7 中若与本节/勘误表冲突，以本节与两份修复报告为准。**

### 最终状态勘误（task-27 / task-33 后；task-40 仅同步正文）

- 共享契约 fixture 最终为 **27 个文件**（26 JSON + README），三处 SHA256 一致；初版正文出现的 23 JSON / 24 文件为历史快照。
- Web 最终 **31 test files / 456 tests passed**；覆盖率 91.79 / 87.63 / 90.92 / 93.94%；typecheck/build 通过；全仓 lint 在 E2E 子代理清理 unused-vars 后通过（独立复核记录）。
- Web P0 E2E 已由 E2E 子代理交付 **97 条**并通过独立复核（97 passed，两次干净复跑；G08 墙钟阈值抖动见 addendum A-S1），本报告初版“E2E 0 条”为历史快照。
- Android 最终 **22 个测试类 / 142 个 JVM 测试 / 0 失败**；`lintRelease` 0 Error / 383 Warning；未发布 APK。
- Android 作业 UI 已交付：`JobsActivity` / `JobsViewModel` / `JobPollingRunner` / `activity_jobs.xml` / `item_job.xml`，`repeatOnLifecycle(STARTED)` + `awaitCancellation/finally` 驱动取消/恢复，Profile「软件设置」管理员入口「作业状态」；缺真机/模拟器运行证据（待授权）。
- Android S-4 最终语义（task-33）：`apiCall`/`apiCallRetry` 类型改为 `Result<T?>`，新增 `requireData()`；真实调用方逐一处理：清历史/写操作 204 或 data:null 按成功回退（clearHistory 返回 0、savePreferences 回退提交值、markRead/markAllRead、收藏写回退），`resumeSession` 缺用户按未登录失败并清会话，`login` 缺 data/token/user 返回失败且不落会话，`preferences` 缺 data 转为明确失败（ProfileViewModel 显示读取失败不 NPE），列表接口 null→空列表；详见 `wp9-null-safety-fix.md`。初版“apiCall 对 data=null 返回 ApiException”已被该最终语义取代。
- Android `JobRepository.list` 最终为**单次请求不自动重试**（与 Web listJobs 一致），非初版 §2.3 所写“GET 幂等重试”。
- task-40 仅做报告正文勘误：统一正文计数（Android **22 类 / 142 用例**，较基线 +12 类 / +78 用例；Web **31 文件 / 456 用例**；E2E **97 条**；fixtures **27 文件**；Android lint **383 Warning / 0 Error**）并补充 job/null-safety 测试类清单；未改代码、未提交。

- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-16`（`wp9-client`）
- 实施仓库：`E:\insight-web`（Vue 3 + TS + Vite + Vitest）、`E:\androidapp`（Kotlin + ViewBinding/XML + OkHttp/Retrofit + kotlinx.serialization）
- 共享契约 fixture 权威副本：`E:\news\docs\implementation-reports\wp9-contract\`（26 个 JSON + README.md，共 27 个文件）
- 约束执行：未改 `E:\news-insight`、未碰生产 `E:\newsdocker\v3`、未改任何 `.env`/密钥；未执行 git commit/push/stash/reset/clean；未发布 APK、未安装任何新依赖、未下载模拟器镜像或操作真机；两仓既有未提交改动保留。

## 1. 结论摘要

| 项目 | 结果 |
|---|---|
| Web 单元测试 | **31 个测试文件 / 456 个用例全部通过**（基线 25 文件 / 293 用例；新增 6 个测试文件 + 扩充 14 个既有测试文件；不含初始既有改动 `tests/apiParams.spec.ts`、`tests/relevance.spec.ts`） |
| Web 覆盖率 | `npm run test:coverage` **exit 0**：语句 91.79%、分支 87.63%、函数 90.92%、行 93.94%（阈值 80/75/80/80）。P0 核心模块逐文件行覆盖均 ≥90%（AdminView 为审计定性 P1 页面，见 §6） |
| Web typecheck / lint / build | **全部 exit 0**（lint 0 error 0 warning；build 仅有既有 chunk >500kB 提示） |
| Android JVM 测试 | **22 个测试类 / 142 个测试全部通过**（task-33 后最终；基线 10 类 / 64 测试；无失败） |
| Android lintRelease | **BUILD SUCCESSFUL，0 Error**；lint-results-release.xml 共 383 条问题，全部 Warning（task-33 后复跑 --rerun-tasks 仍为 0 Error / 383 Warning） |
| Android 构建 | `:app:assembleDebug` **BUILD SUCCESSFUL**（仅本地构建验证，未发布 APK；Release 签名配置未改） |
| 共享 fixture 一致性 | 权威副本 / Web / Android 三处各 27 文件（26 JSON + README），逐文件 SHA256 完全一致（`webMatches=True androidMatches=True`） |
| P0 浏览器 E2E ≥80 | 已由 E2E 子代理交付 **97 条并通过独立复核**（本代理初版时 0 条；不持有其执行所有权，最终证据见 `wp9-e2e-report.md` 与 addendum） |
| Android 仪器/真机验收 | **未执行**：无 `androidTest` 用例与依赖；机器存在 adb/emulator 与 android-35 镜像，但按约束未启动模拟器/真机，列为待授权 |

## 2. 改动文件清单

### 2.1 `E:\insight-web`（源码）

| 文件 | 改动 |
|---|---|
| `src/api/http.ts` | 统一错误解析/重试核心：`HttpError` 增加 `code/machineCode/details/retryAfterSeconds/retryable`；新增`parseErrorPayload`、`parseRetryAfter`、`parseRetryAfter`、`computeRetryDelayMs`、`isCanceledError`、`statusToBusinessCode`；兼容当前 wire 信封与旧 `{error:{code,message,details}}`、FastAPI `detail`、非 JSON 错误体；HTTP 状态永不丢；GET/HEAD 重试最多 2 次，指数退避 500ms×2^attempt ×(0.8–1.2 jitter)，封顶 30s，取 `max(backoff, Retry-After)`；Retry-After 超上限不阻塞等待直接抛出并保留秒数；429 无 Retry-After 不重试；401/403/404/409/422 不重试；退避期间可 Abort；取消不广播 401；loading 计数归还 |
| `src/api/jobs.ts`（新） | `Job`/`Progress/Attempts` 模型、`normalizeJob` 容错、`jobStatusLabel`（partial/degraded 不显示为完全成功、queued+retry_after 不显示为失效）、`jobChangeFingerprint`（by_stage/by_category 键序不敏感）、`retryWaitMsOf/retryUntilMs`、`submitJob`（202 仅代表已接收、带 Idempotency-Key、不自动重试）、`getJob`（轮询单次请求不自动重试，单飞/退避由状态机控制）、`listJobs`（单次不自动重试，与 Android 一致）、`resumeJob` |
| `src/composables/useJobPolling.ts`（新） | `createJobPoller` 纯状态机 + `useJobPolling` Vue 封装：1s→×1.5 封顶 15s，状态/阶段进度/attempts 变化重置 1s；`retry_after_seconds/at` 至少等待其值封顶 60s；单飞；`visibilitychange` 隐藏暂停+取消在途、回前台立即补拉；卸载取消定时器/请求/监听；网络错误 1/2/4/8s 退避，连续 5 次转手动并保留 jobId；404/401/403 停止；30 分钟转手动不判失败；终态 succeeded/partial/failed/cancelled 停止；显式手动刷新重新计时 |
| `src/api/article.ts` | `getChecklist` 仅在 `452/40402/checklist_not_found` 时返回 null，40401/裸 404 继续抛错；`getArticle/getChecklist/generateChecklist` 支持可选 `signal`（无 signal 时保持原调用签名） |
| `src/api/articles.ts`、`search.ts`、`dashboard.ts`、`category.ts`、`tags.ts`、`sources.ts`、`industries.ts`、`notifications.ts` | GET 接口支持可选 `signal`；无 signal 时保持原参数，避免破坏既有 mock 断言 |
| `src/utils/storage.ts`、`src/utils/storageKeys.ts` | 新增 `removeKeysWithPrefix`、`searchHistoryKey(userId)`、`SEARCH_HISTORY_PREFIX`、`clearSearchHistoryStorage()` |
| `src/stores/auth.ts` | `clearSession()`（退出/401/换号）与登录成功时清除所有用户命名空间及旧设备级搜索历史；`logout()` 经 `clearSession` 同样清理 |
| `src/views/SearchView.vue` | 每次请求创建 AbortController，切换关键词/筛选或卸载中止上一请求；搜索失败清空旧结果、取消错误不显示；搜索历史按当前登录用户 id 命名空间读写（直接读取 AUTH_USER 持久化快照）；元数据请求可中止 |
| `src/views/CategoryView.vue` | 列表请求 AbortController；切换筛选/卸载取消；取消错误不显示为失败；词表请求带 signal |
| `src/views/ArticleView.vue` | 详情/相关/清单/生成清单请求 AbortController；切换文章/卸载中止；取消不报错；清单 404 非业务码错误在卡片内显式提示；卸载清理定时器与请求 |
| `src/views/HomeView.vue` | 单飞+请求序号+AbortController：自动刷新不重叠、卸载中止全部分块请求、迟到响应不写状态；修复「全部 4 个数据块失败时仍刷新数据更新于」的判定（块数为 4 而非 5） |
| `src/components/AppNav.vue` | 通知轮询请求 AbortController；隐藏时中止在途并跳过轮询、回前台立即刷新；切账号/全部已读/卸载取消；失败保留旧数据 |
| `src/views/JobsView.vue`（新） | 最小只读作业状态页：`/jobs?id=...` 或表单输入；展示 queued/running/succeeded/partial/failed/cancelled、progress/attempts、partial/degraded 提示、queued+retry_after 预计时间、入队重试说明、连接中断/30 分钟转手动提示、404/403/401 停止提示、停止刷新/立即刷新；不提供伪造取消；不提交新作业 |
| `src/router/index.ts` | 新增 `/jobs` 路由（`meta.roles=['admin']`，标题「作业状态」） |
| `src/views/AdminView.vue` | 头部增加「作业状态」链接到 `/jobs` |

### 2.2 `E:\insight-web`（测试 / fixture）

- 新增（6 个测试文件）：`tests/contract.spec.ts`（共享 fixture 消费 + jobs API 边界）、`tests/jobPolling.spec.ts`、`tests/jobsView.spec.ts`、`tests/password.spec.ts`、`tests/profileView.spec.ts`、`tests/sharedRequest.spec.ts`（M-1 共享请求取消作用域）；另新增 `tests/fixtures/contract/`（26 JSON + README）。
- 扩充（14 个既有测试文件，不含初始既有改动 `tests/apiParams.spec.ts`、`tests/relevance.spec.ts`）：`tests/http.spec.ts`、`tests/auth.spec.ts`、`tests/storage.spec.ts`、`tests/searchView.spec.ts`、`tests/articleView.spec.ts`、`tests/homeView.spec.ts`、`tests/category.spec.ts`、`tests/components.spec.ts`、`tests/routerGuard.spec.ts`、`tests/useNarrowViewport.spec.ts`、`tests/apiModules.spec.ts`、`tests/loginView.spec.ts`（锁定倒计时/校验失败/路由跳转异常）、`tests/sources.spec.ts`、`tests/industries.spec.ts`（M-1 并发取消）。
- 仅调整受影响断言（未弱化）：`tests/homeView.spec.ts` 对 `listRecommendations/listTodos` 断言增加 `signal: expect.any(AbortSignal)`；`tests/articleView.spec.ts` 对 `getChecklist/generateChecklist` 断言增加 signal 参数；`tests/apiModules.spec.ts` 原「任意 404 返回 null」用例改为明确 40402/checklist_not_found，并新增 40401/裸 404 必须抛错。

### 2.3 `E:\androidapp`（源码）

| 文件 | 改动 |
|---|---|
| `app/src/main/java/com/xmsb/app/data/model/Envelope.kt` | `ApiEnvelope.details`；`ApiException` 增加 `details/retryAfterSeconds/machineCode/retryable`（构造参数后置默认值，兼容旧调用）；`BizCode` 增加 JOB_NOT_FOUND=40403、JOB_NOT_RESUMABLE=40903、NETWORK_ERROR=0 |
| `.../data/remote/ApiCall.kt` | 成功判定改为 `code==0`（`data` 可为 null，204/空响应不崩）；`apiCall/apiCallRetry` 最终（task-33）返回 `Result<T?>`，新增 `requireData()` 供必需对象端点转明确失败；各真实调用方显式处理 null（写操作成功回退、鉴权缺失 token/user 失败、preferences null 明确失败、列表 null→空）；新增 `parseApiError`（当前信封/旧 error 对象/FastAPI detail/非 JSON；保留 HTTP status、业务码、machineCode、details、Retry-After 头优先于 body retry_after_seconds/at，支持 HTTP-date、ISO8601 偏移/毫秒）；新增 `apiCallWithRetry`/`apiCallRetry`/`isRetryableApiError`/`computeRetryDelayMs`（退避 500ms×2^attempt×jitter 封顶 30s，429 仅在给出等待时重试，401/403/404/409/422 不重试；协程 delay 可取消）；日志改为只记 HTTP 状态/业务码/异常类名，不记 msg/URL/查询串/token/请求体；`netLogger` 可替换以便测试脱敏 |
| `.../data/local/Prefs.kt` | 构造函数支持注入 SharedPreferences（便于纯 JVM 测试）；`clearSession()` 现在同时移除搜索历史键；更新注释 |
| `.../data/repo/AuthRepository.kt` | `login()` 成功后写入新会话前清空上一位用户的设备级搜索历史（退出/401/换号均经 `clearSession` 清理） |
| `.../data/model/JobModels.kt`（新） | `JobProgress/JobAttempts/JobInfo` kotlinx.serialization 模型：旧 8 字段兼容；`progress/attempts/retry_after_at/retry_after_seconds/partial/degraded/error_category/heartbeat_at/analysis_run_id/run_uid/cancel_requested_at/terminal_reason` 全部可空/带默认；status 保留字符串形态兼容 `partial/cancelled` 及未来状态；`JobStatuses` 终态集合 |
| `.../data/job/JobPolling.kt`（新） | `JobPollingConfig`、`JobPollingPolicy`（与 Web 一致常量/状态文案/指纹/retryWait/retryUntil/网络退避）、`JobPollingSession` 纯 JVM 状态机（返回 `JobPollDirective.Schedule/Pause/Stop/Manual/None`）：起始 1s、×1.5 封顶 15s、变化重置、服务端等待封顶 60s、单飞、隐藏暂停、404/401/403 停止、连续 5 次失败转手动、30 分钟转手动不判失败、终态停止、手动刷新重置预算、disposed 后不再刷新 |
| `.../data/repo/JobRepository.kt`（新） | submit（202 仅已接收、默认 UUID Idempotency-Key、带 payload）、get（单次请求不自动重试）、list（**单次请求不自动重试**，与 Web 一致；task-33 后 null data→空列表）、resume（单次不重试）；submit/get/resume data:null 经 requireData 明确失败 |
| `.../data/remote/ApiService.kt` | 新增 `submitJob`（@POST v1/jobs + @Header Idempotency-Key）、`getJob`（@GET v1/jobs/{jobId}）、`listJobs`（GET v1/jobs?limit/offset/status）、`resumeJob`（POST v1/jobs/{jobId}/resume） |
| `.../AppContainer.kt` | 暴露 `jobRepository`（JobRepository(api, json)） |
| `.../data/repo/ArticleRepository.kt`、`MeRepository.kt`、`AdminRepository.kt` | 幂等 GET 改用 `apiCallWithRetry/apiCallRetry`（`listArticles/recommendations/todos/categories/categoryStats/sources/industries/tags/search/articleDetail/checklist`、收藏/历史/偏好/行业/通知首页、管理统计/站点/用户/日志）；通知轮询保持 `maxRetries=0`；写请求保持不重试 |
| `.../data/repo/ArticleRepository.kt`（清单） | `checklist()` 仅当 404 且业务码 40402 或 machineCode=checklist_not_found 返回成功 null；40401/裸 404/其它错误继续返回失败，不吞文章不存在；成功响应 data 为空返回明确失败 |

### 2.4 `E:\androidapp`（测试 / fixture）

- **最终 22 个 JVM 测试类 / 142 个用例**（基线 10 类 / 64 用例 + WP9 新增 12 类 / +78 用例）。22 个类来自 21 个测试文件，其中 `PrefsSessionTest.kt` 含 `PrefsSessionTest` 与 `AuthRepositorySessionTest` 两个类；`TestFixtures.kt` 为测试辅助，不是测试类。
- **基线 10 类（10 个测试文件 / 64 用例，保留并通过）**：`AppVocabTest`、`ValueModelSerializationTest`、`ApiServiceValueQueryTest`、`AuthInterceptorTest`、`SearchQueryTest`、`AdminWriteRulesTest`、`ArticlePayloadValueTest`、`CategoryFilterTest`、`PasswordRulesTest`、`FormatsTest`。
- **WP9 作业（job）相关 5 类**：`JobModelsContractTest`（9）、`JobPollingSessionTest`（12）、`JobRepositoryTest`（4）、`JobPollingRunnerTest`（6）、`JobsViewModelTest`（6）。
- **WP9 空安全 / 契约 / 鉴权与清单相关 7 类**：`NullSafetyRepositoryTest`（7）、`LoginViewModelNullSafetyTest`（3）、`ProfileViewModelNullSafetyTest`（3）、`AuthRepositorySessionTest`（7，位于 `PrefsSessionTest.kt`）、`PrefsSessionTest`（3）、`ApiCallContractTest`（13）、`ArticleRepositoryChecklistTest`（5）。
  - 阶段归因：task-16 新增 7 类（job 3 类 `JobModelsContractTest`/`JobPollingSessionTest`/`JobRepositoryTest` + 契约/清单/鉴权 4 类 `ApiCallContractTest`/`ArticleRepositoryChecklistTest`/`PrefsSessionTest`（含 `AuthRepositorySessionTest`））；task-27 追加 job UI 2 类（`JobPollingRunnerTest`、`JobsViewModelTest`）并扩充 `JobPollingSessionTest`/`ApiCallContractTest` 等；task-33 新增空安全 3 类（`NullSafetyRepositoryTest`、`LoginViewModelNullSafetyTest`、`ProfileViewModelNullSafetyTest`）并扩充 `PrefsSessionTest` / `ApiCallContractTest`，覆盖真实 Repository/ViewModel 对 JSON `data:null` 与模拟 204 空 envelope 的消费。
- 新增 `app/src/test/resources/contract/`（与 Web/权威副本逐字节一致的 26 JSON + README，共 27 文件）。
- 测试全部为纯 JVM：SharedPreferences/ApiService 用动态代理、不访问真实网络/真实 token/设备；`netLogger` 断言日志不含业务 msg 敏感内容；未新增任何 Gradle 依赖或 build.gradle 改动。

## 3. 契约字段与行为

### 3.1 错误信封（Web `HttpError` / Android `ApiException`）

- 同时解析：
  - 当前 wire 信封：`{code:<int业务码>, msg, data:null, details?, meta?, error?:{...}}`
  - 旧路由错误：`{error:{code:<string|int>, message, details?, retryable?, retry_after_seconds?, retry_after_at?, meta?}}`
  - FastAPI `{detail:"..." | [...]}`、纯文本/非 JSON/空错误体
- 保留字段：
  - `httpStatus`/`status`：始终保留 HTTP 状态；HTTP 200 但业务码非 0 时 Web 保留 status=200，Android httpStatus=null（与既有 Android 语义一致），两者都保留业务码；
  - 业务码：顶层整数优先，其次 error.code 数字，否则按 HTTP 状态映射（400→40001、401→40101、403→40301、404→40400、409→40901、422→42201、423→42301、429→42901、5xx→50001）；
  - `machineCode`：error.code 字符串（如 `checklist_not_found`/`job_not_resumable`/`too_many_jobs`/`validation_error`）；
  - `details`：顶层 details 优先，其次 error.details，Android 还兼容 FastAPI detail 数组；
  - `retryAfterSeconds`：`Retry-After` 头优先（秒数或 HTTP-date），其次 body top/error/error.meta/meta 的 `retry_after_seconds`/`retry_after_at`（ISO8601，Android 手写 UTC/偏移解析避免 minSdk 21 的 java.time 依赖）；
  - `retryable`：error.retryable 显式值优先，否则按状态（408/425/429/500/502/503/504/0 可重试；401/403/404/409/422 不可重试）。
- 404 清单语义：仅 `status==404 && (code==40402 || machineCode==checklist_not_found)` 视为无清单；40401、裸 404、500 等继续作为失败。

### 3.2 作业字段（POST/GET /v1/jobs）

- 兼容旧字段：`id,status,payload,result,error,created_at,started_at,finished_at`。
- 兼容 WP4 增量字段：`analysis_run_id,run_uid,heartbeat_at,progress{total,succeeded,running,queued,retryable,failed,skipped,percent,by_stage},attempts{max_attempts,max_retry_count,total_retries,provider_attempts,budget_deferrals,by_category},retry_after_at,retry_after_seconds,partial,degraded,error_category,cancel_requested_at,terminal_reason`；缺失/未知字段/null 不崩。
- 状态：`queued/running/succeeded/partial/failed/cancelled`（未知字符串原样保留、不误判终态）；终态集合 `succeeded/partial/failed/cancelled`。`partial` 显示「部分完成（成功 X / 失败 Y）」或「部分完成（存在失败阶段）」；`succeeded+degraded` 显示「已降级完成（功能受限）」；`queued` 且带等待字段显示「排队等待重试，预计 HH:mm 后可继续」，不显示为失败。
- 提交：`POST /v1/jobs` 的 202 只代表已接收，状态仍为 queued/running；Web 带 `Idempotency-Key`（可传/默认生成）、`retries:0`；Android 默认 UUID 幂等键、不自动重试。
- 取消：后端未提供取消接口，客户端不伪造 `cancelled`；仅支持「停止刷新/停止轮询」并保留 jobId，可手动刷新；服务端若返回 `cancelled` 则按终态停止。

### 3.3 轮询状态机（Web `createJobPoller` / Android `JobPollingSession` 语义一致）

- 初始间隔 1000ms；状态/阶段进度/attempts/error_category/partial/degraded 指纹不变时 ×1.5 封顶 15000ms；变化或恢复后重置 1000ms。
- `retry_after_seconds/retry_after_at` 提供时下一次等待 = `min(60000, max(interval, wait))`；错误响应 `Retry-After` 同等生效。
- 单飞：同一时刻最多一个在途请求；重复刷新在途时忽略。
- 前后台：Web 可见性变化/Android 由调用方转发生命周期：隐藏/STOPPED 暂停并取消在途、清定时器；恢复可见立即补拉（0ms）。Web `useJobPolling` 已绑定 `visibilitychange` 与 `onBeforeUnmount`；Android 会话提供 `onHidden(true/false)`，Activity/Fragment 绑定未实施（见 §6）。
- 网络错误：按 1s→2s→4s→8s→16s→30s（±20% jitter，封顶 30s）退避，连续 5 次失败转手动重试并保留 jobId，不弹错误终止。
- 404/401/403 停止轮询并给出原因；总等待 30 分钟转手动刷新「任务仍在后台运行」，不判作业失败；刷新重新计时。
- 卸载/停止：取消在途请求、清定时器、移除监听；迟到响应不写状态；取消不按失败计数。
- 手动刷新 `refreshNow`：立即(0ms)发起一次；重置失败计数/间隔/总等待预算；终态/作业不存在/disposed 后不再自动恢复。

### 3.4 请求取消 / 重试 / 搜索历史

- Web GET/HEAD 自动重试最多 2 次（总计最多 3 次请求）；退避 `min(30s, 500ms*2^attempt)*(0.8–1.2)` 取 `max(backoff, Retry-After)`；超过 30s 上限不等待，错误对象保留等待秒数；429 无 Retry-After 直接失败；POST/PUT/PATCH/DELETE 默认 0 次重试。
- Web 搜索/分类/详情/首页/清单/相关/词表/通知 API 均支持并实际传入 `AbortSignal`；页面卸载或切换时中止；搜索失败清空旧结果；首页单飞防重叠。
- 搜索历史：Web 按登录用户 id 命名空间（`insight-web.search.history.<userId>`，未登录/旧版用基础键），退出/401/`clearSession`/新登录清理全部命名空间及旧键；Android 在 `clearSession`/401/换号/新登录清理设备级历史；跨用户测试断言 A 的历史在 B 登录后不可见/不残留。
- 日志：Android 不记录 msg/URL/查询串/token/请求体；Web 未新增 console 输出。

## 4. 实测验证结果

### 4.1 Web（清代理后执行）

```powershell
cd E:\insight-web
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
npm.cmd run test
npm.cmd run test:coverage
npm.cmd run typecheck
npm.cmd run lint
npm.cmd run build
```

| 命令 | 结果 |
|---|---|
| `npm run test` | **31 test files / 456 tests passed**，exit 0（task-27/33 后最终；初版为 30/437） |
| `npm run test:coverage` | **exit 0（通过全部阈值）**：总语句 91.75%、分支 87.55%、函数 90.74%、行 93.82%（阈值 80/75/80/80）；`coverage/coverage-summary.json` |
| `npm run typecheck` | exit 0 |
| `npm run lint` | exit 0（0 error 0 warning） |
| `npm run build` | exit 0（`vue-tsc --noEmit && vite build` 成功；仅 Vite chunk >500kB 提示） |

核心模块逐文件覆盖率（statements / branches / functions / lines，%）：

| 文件 | 覆盖率 |
|---|---|
| `src/api/http.ts` | 97.57 / 95.08 / 100 / 98.59 |
| `src/api/jobs.ts` | 98.96 / 92.75 / 100 / 98.71 |
| `src/stores/auth.ts` | 96.25 / 87.85 / 96.87 / 100 |
| `src/router/index.ts` | 96.96 / 96.77 / 92.85 / 96.96 |
| `src/components/AppNav.vue` | 91.35 / 80.80 / 93.75 / 96.89 |
| `src/composables/useJobPolling.ts` | 91.57 / 86.70 / 93.75 / 93.11 |
| `src/utils/password.ts` | 100 / 100 / 100 / 100 |
| `src/views/SearchView.vue` | 95.96 / 93.70 / 99.14 / 96.84 |
| `src/views/LoginView.vue` | 99.15 / 95.04 / 100 / 100 |
| `src/views/HomeView.vue` | 96.57 / 88.50 / 90.90 / 96.87 |
| `src/views/CategoryView.vue` | 95.79 / 90.15 / 100 / 98.93 |
| `src/views/ArticleView.vue` | 93.85 / 87.41 / 92.59 / 97.25 |
| `src/views/JobsView.vue`（新） | 91.17 / 83.33 / 96.55 / 94.28 |
| `src/views/ProfileView.vue` | 94.56 / 83.97 / 95.18 / 96.62 |
| `src/views/AdminView.vue`（审计定性 P1 页面） | 65.61 / 69.16 / 60.86 / 67.87（全局阈值仍通过，见 §6） |

### 4.2 Android（清代理后执行）

```powershell
cd E:\androidapp
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
$env:Path = "$env:JAVA_HOME\bin;" + (($env:Path -split ';' | Where-Object { $_ -and $_ -notmatch 'zulu.*jdk21' }) -join ';')
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
.\gradlew.bat :app:testDebugUnitTest --offline --no-daemon
.\gradlew.bat :app:lintRelease --offline --no-daemon
.\gradlew.bat :app:assembleDebug --offline --no-daemon
```

| 项目 | 结果 |
|---|---|
| `:app:testDebugUnitTest` | **BUILD SUCCESSFUL**；**22 个测试类 / 142 tests / 0 failures / 0 skipped**（task-33 后最终；基线 10 类 / 64 测试，WP9 新增 12 类 / +78 用例；历史阶段：task-16 17 类/111 用例、task-27 19 类/127 用例） |
| 新增测试类 | **12 类（11 个测试文件，+78 用例）**：`JobModelsContractTest`、`JobPollingSessionTest`、`JobRepositoryTest`、`JobPollingRunnerTest`、`JobsViewModelTest`（job 5 类）；`ApiCallContractTest`、`ArticleRepositoryChecklistTest`、`NullSafetyRepositoryTest`、`LoginViewModelNullSafetyTest`、`ProfileViewModelNullSafetyTest`、`PrefsSessionTest`、`AuthRepositorySessionTest`（空安全/契约/鉴权/清单 7 类；后两者同处 `PrefsSessionTest.kt`）；另 `TestFixtures.kt` 为测试辅助。分类与用例数见 §2.4 |
| 既有测试类 | 10 个 / 64 个用例全部保留并通过（未修改既有断言） |
| `:app:lintRelease` | **BUILD SUCCESSFUL**；`lint-results-release.xml`：0 Error，**383 Warning**（task-27/33 后最终；初版 368） |
| `:app:assembleDebug` | **BUILD SUCCESSFUL**（本地构建验证；未发布 APK，未改 Release 签名配置） |
| 新依赖 | **无**（仅使用缓存内既有依赖；测试用动态代理/协程库/JUnit） |

### 4.3 共享契约 fixture

- 权威副本：`E:\news\docs\implementation-reports\wp9-contract\`（26 JSON + README.md，共 27 文件）
- Web 镜像：`E:\insight-web\tests\fixtures\contract\`
- Android 镜像：`E:\androidapp\app\src\test\resources\contract\`
- 三处各 27 文件（26 JSON + README），逐文件 SHA256 校验一致（`webMatches=True androidMatches=True`）。
- 覆盖：`articles-list`（分页 meta）、`search-keyword-truncated`（truncated/total/count）、jobs 提交 202/queued/running+progress+attempts/partial/degraded/failed/cancelled/budget-deferred；错误 401/403/404-article/404-checklist/409-lock/409-not-applicable/409-job-not-resumable/422-details/429-retry-after/429-no-retry-after/503-retry-after/500/旧 error 对象。

## 5. task-16 逐项验收对照

| # | 要求 | 状态 | 证据 |
|---|---|---|---|
| 1 | 统一错误解析（当前信封+内层 error；保留 status/业务码/details/Retry-After；429 不盲目重试；Android data:null 不崩；Web 不丢业务详情） | 完成 | `http.ts`/`ApiCall.kt`、`tests/contract.spec.ts` 33 个错误/契约断言、`ApiCallContractTest`；Android task-33 最终 `apiCall/apiCallRetry: Result<T?>` + `requireData()`，真实调用方空安全由 `NullSafetyRepositoryTest`、`LoginViewModelNullSafetyTest`、`ProfileViewModelNullSafetyTest`、`AuthRepositorySessionTest` 等覆盖 |
| 2 | GET 重试尊重 Retry-After/退避/上限，支持并实际传入 AbortSignal（搜索/列表/详情卸载或切换中止、防竞态/重复点击） | 完成 | `http.ts` + 各 API signal；Search/Category/Article/Home/JobsView 测试断言 signal 被 abort/迟到响应丢弃/单飞；Android 协程取消由既有 viewModelScope + `apiCallWithRetry`/ApiCall 测试覆盖 |
| 3 | 新增 jobs API client 与轮询状态机（状态兼容、progress/attempts/retry_after/partial/degraded/error_category；1s→15s；hidden/STOPPED 暂停；卸载取消；30 分钟转手动；单飞；202 不当作完成），Web/Android 同 fixture 语义；补测试（Web 最小只读视图；Android 最小作业页） | 完成（task-27 + task-33 空安全） | `jobs.ts`、`useJobPolling.ts`、`JobsView.vue`、`/jobs` 路由与 Admin 链接；`tests/jobPolling.spec.ts`(14)、`tests/jobsView.spec.ts`(10)；Android `JobModels.kt`/`JobPolling.kt`/`JobRepository.kt`/`ApiService`、`JobPollingRunner.kt`/`JobsViewModel.kt`/`JobsActivity.kt` 与 Profile 管理员入口；`JobModelsContractTest`(9)、`JobPollingSessionTest`(12)、`JobRepositoryTest`(4)、`JobPollingRunnerTest`(6)、`JobsViewModelTest`(6) |
| 4 | 搜索历史：退出/401 清设备级历史（或用户命名空间），跨用户不串；checklist 404 只按业务码/明确 no-checklist，不吞其它 404 | 完成 | Web 按用户命名空间 + clearSession/login 清全部；Android clearSession/login 清历史；`auth.spec.ts`/`storage.spec.ts`/`searchView.spec.ts` 跨用户断言；Android `PrefsSessionTest`/`AuthRepositorySessionTest`；Web/Android checklist 40402 vs 40401/裸 404 测试 |
| 5 | 共享契约夹具（成功/分页/错误 401/403/404/409/422/429/5xx/job 状态/partial/degraded）Web Vitest 与 Android JVM 覆盖；修受影响既有断言不弱化 | 完成 | 26 JSON + README 共 27 文件三处一致；`tests/contract.spec.ts`(37)、`ApiCallContractTest`/`JobModelsContractTest` 等；既有断言只适配新增 signal/明确 404 业务码语义 |
| 6 | 核心模块覆盖率≥90% / P0 E2E≥80：先检查 Playwright/浏览器/模拟器；能做的 Vitest/JVM 补到目标；无法做的实机/真机/Playwright 明确记录阻塞与待授权，不虚报 | 覆盖率目标达成（P0 核心 ≥90% 行，全局阈值通过）；E2E 97 条由 E2E 子代理交付并独立复核通过；Android 仪器/真机仍未执行（待授权） | 见 §4 覆盖率；E2E 证据见 `wp9-e2e-report.md`；Android 无 `androidTest`/无设备证据（如实保留为待授权项） |
| 验收命令 | Web npm test/typecheck/build/lint/coverage；Android testDebugUnitTest/lintRelease/必要 build；清代理 | 本代理执行项全部通过；E2E 97 条由 E2E 子代理交付并通过独立复核（§6.1） | §4 实测结果 |

## 6. 未完成 / 阻塞项与原因（不虚报）

1. **Web P0 浏览器 E2E ≥80：已由 E2E 子代理交付 97 条并独立复核通过（最终状态）**
   - 初版时 0 条属历史快照；最终证据见 `wp9-e2e-report.md` 与 `wp9-review-addendum.md` §4.4。本代理未修改/执行 E2E 目录；G08 墙钟阈值抖动等 E2E 侧 Should 由其负责人处理。
2. **Android 仪器测试 / 模拟器 / 真机验收：未执行**
   - 原因：`app/src/androidTest` 不存在，依赖中无 Espresso 运行环境/测试脚手架（仅有 androidTestImplementation 声明但无测试）；任务约束不允许真机操作/下载镜像。机器已存在 adb/emulator 与 `android-35` 镜像（环境检查只读，未启动）。
   - 待授权：补最小 `androidTest`（登录、首页分块降级、搜索失败重试、详情/清单 404、作业状态如接 UI、旋转/后台恢复、401 跳登录），并在已批准设备/模拟器上保存脱敏设备/OS/build 证据；软键盘、深色、弱网、杀进程重建等矩阵需真机/模拟器执行。
3. **Android 作业状态 UI 与生命周期（已在 task-27 交付代码；仅真机/模拟器验证待授权）**
   - 已新增 `JobsActivity`/`JobsViewModel`/`JobPollingRunner`、`activity_jobs.xml`/`item_job.xml`、Manifest 注册与 Profile 管理员入口；`repeatOnLifecycle(STARTED)` + `awaitCancellation/finally` 在 STOPPED 取消协程与在途并暂停、STARTED 恢复立即补拉；展示 queued/running/succeeded/partial/failed/cancelled、progress/attempts/retry-after/error/partial/degraded，支持立即刷新/停止刷新（不伪造 cancelled）。真机/模拟器/instrumentation 仍未执行（待授权），详见 `wp9-fix-report.md` §3。
4. **服务端后端依赖未改（按约束只读/不改后端）**
   - `/v1/jobs` 的 operator 权限限制、取消接口、`error` 对象统一、WP4 新字段实际落库由后端 WP 负责；客户端已兼容“当前仅旧字段/无 error 子对象”与“未来新增字段/error 子对象”。
   - 未实现服务端取消前，客户端只做「停止刷新/停止轮询」；不伪造 `cancelled`。
5. **覆盖率剩余非核心项**
   - `AdminView.vue` 行 67.87%（审计 §6.1 将其列为 P1 页面、非 P0 核心模块；其既有 10 个用例未弱化，全局阈值 80/75/80/80 已通过）；`ForbiddenView`/`NotFoundView` 仍 0%（无交互页面，未在本轮补测）。若将「全部视图逐文件 ≥90%」作为额外门槛，AdminView 仍需补约 30+ 交互用例。
6. **P1 审计项未全部纳入本轮任务**
   - 如后端 429 无 Retry-After（P1-8）、客户端幂等键服务端去重实现（P1-9，客户端已带 Idempotency-Key）、Android lint 383 个风格类 warning 清理（P1-11）、Web token localStorage 风险（P1-7）等，除任务明确项外未做破坏性/越权改动。

## 7. 约束执行与工作区状态

- 未执行任何 git commit/push/stash/reset/clean；未改动 `E:\news-insight`、`E:\newsdocker\v3`、`.env`、密钥；未发布 APK；未安装大型依赖；未下载模拟器镜像/未连接真机。
- `E:\androidapp` 初始工作区无未提交改动；当前仅包含 WP9（task-16/27/33）的源码修改/新增文件 + 最终 22 个测试类（WP9 新增 12 类 / 11 个测试文件，含 `PrefsSessionTest.kt` 中两个类；另有测试辅助 `TestFixtures.kt`）+ `test/resources/contract`；未改 build.gradle/deps。
- `E:\insight-web` 初始已有未提交改动（README、ArticleCard、ScoreBadge、format、relevance、apiParams/relevance 测试、Dockerfile.value-v2 等）保持原样；本轮在 `src/`、`tests/` 下新增/修改文件见 §2.1/§2.2；未触碰 `README.md`、`Dockerfile.value-v2` 等既有改动。已删除本轮临时生成的 `E:\insight-web\coverage-json` 目录（保留必需 `coverage/` 生成物供报告证据；`dist/` 为 build 生成物）。
- `E:\news` 仅新增 `docs/implementation-reports/wp9-contract/`（共享夹具权威副本）与本报告；其余既有未提交改动（`AGENTS.md`/`README.md`/`news_api/*` 等）未触碰。
- 测试/夹具均为合成数据，不含真实 token/密码/正文/个人信息；Android 日志脱敏由 `ApiCallContractTest` 断言。

## 8. 关键证据索引

| 证据 | 位置 |
|---|---|
| Web 覆盖率汇总 | `E:\insight-web\coverage\coverage-summary.json`；HTML `E:\insight-web\coverage\index.html` |
| Web 新增/扩展测试 | 新增 6 个：`tests/contract.spec.ts`、`jobPolling.spec.ts`、`jobsView.spec.ts`、`profileView.spec.ts`、`password.spec.ts`、`sharedRequest.spec.ts`；扩充 14 个：`http.spec.ts`、`auth.spec.ts`、`storage.spec.ts`、`searchView.spec.ts`、`articleView.spec.ts`、`homeView.spec.ts`、`category.spec.ts`、`components.spec.ts`、`routerGuard.spec.ts`、`useNarrowViewport.spec.ts`、`apiModules.spec.ts`、`loginView.spec.ts`、`sources.spec.ts`、`industries.spec.ts`（不含初始既有改动 `apiParams.spec.ts`、`relevance.spec.ts`） |
| Android JUnit 报告 | `E:\androidapp\app\build\reports\tests\testDebugUnitTest\index.html`；XML `E:\androidapp\app\build\test-results\testDebugUnitTest\*.xml`（22 类 / 142 tests / 0 failures） |
| Android lint 报告 | `E:\androidapp\app\build\reports\lint-results-release.xml`（0 Error / 383 Warning）与 `lint-results-release.html` |
| Android 测试源码 | `E:\androidapp\app\src\test\java\com\xmsb\app\...`（最终 22 类：基线 10 类 + WP9 新增 12 类，详见 §2.4；job 5 类 `JobModelsContractTest`/`JobPollingSessionTest`/`JobRepositoryTest`/`JobPollingRunnerTest`/`JobsViewModelTest`；空安全/契约/鉴权/清单 7 类 `NullSafetyRepositoryTest`/`LoginViewModelNullSafetyTest`/`ProfileViewModelNullSafetyTest`/`AuthRepositorySessionTest`/`PrefsSessionTest`/`ApiCallContractTest`/`ArticleRepositoryChecklistTest`；辅助 `TestFixtures.kt`） |
| 共享 fixture 权威副本 | `E:\news\docs\implementation-reports\wp9-contract\`；镜像 `E:\insight-web\tests\fixtures\contract\`、`E:\androidapp\app\src\test\resources\contract\` |

## 9. 复现命令摘要

```powershell
# Web
cd E:\insight-web
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
npm.cmd run test
npm.cmd run test:coverage
npm.cmd run typecheck
npm.cmd run lint
npm.cmd run build

# Android
cd E:\androidapp
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
$env:Path = "$env:JAVA_HOME\bin;" + (($env:Path -split ';' | Where-Object { $_ -and $_ -notmatch 'zulu.*jdk21' }) -join ';')
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
.\gradlew.bat :app:testDebugUnitTest --offline --no-daemon
.\gradlew.bat :app:lintRelease --offline --no-daemon
.\gradlew.bat :app:assembleDebug --offline --no-daemon
```
