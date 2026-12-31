# WP9 修复与 E2E 独立复核补充报告（task-31）

- 复核时间：2026-12-31 00:37–00:58（Asia/Shanghai）
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-31`（`review-wp9`）
- 复核对象：`E:\insight-web`（HEAD `397533e81b5e81cf504fbafe41635130d4744753`）、`E:\androidapp`（HEAD `97fbf756066fb19da4cd017b01081ae74fbef403`）当前未提交工作区
- 参照：`wp9-review.md`、`wp9-fix-report.md`、`wp9-e2e-report.md`、`wp9-implementation-report.md`、`wp9-contract/`
- 约束执行：未改任何源码/配置/生产/提交，未发布 APK，未启动模拟器/真机，未回显 token/正文/个人信息；唯一写入为本文件。执行门禁产生的生成物（coverage/dist/Android build 报告/e2e artifacts）除外；`npm run lint` 执行前后 `git diff --stat` 均为 Web 43 files / 3319 insertions / 360 deletions、Android 12 files / 461 insertions / 69 deletions，未改源码。

## 1. 复核结论

**CHANGES REQUIRED**

- **M-1、S-1/S-2/S-3/S-5/S-6/S-7/S-9、Android 作业 UI/生命周期代码、E2E 97 条、全仓 lint 与全部 Web/Android 门禁**：独立复核通过。
- **Must（1 项）**：**S-4 的 Android 修复引入空值泄漏**。`apiCall`/`apiCallRetry` 现在对 `{code:0, data:null}` 返回 `Result.success(null as T)`，但调用方签名仍是 `Result<T>`（非空 T），多处下游直接解引用；一旦后端返回 204/空 data（例如 E2E 已按 204 mock 的 `DELETE /v1/me/history`），会从“明确失败”退化为运行时 NPE。
- **Should**：E2E G08 存在墙钟阈值抖动（本次首轮并发门禁运行 96/97，G08 因 `page.goto` 1972ms > 1500ms 失败；两次独立干净复跑 97/97）；E2E 隔离断言仅 2 条用例显式检查 `externalRequests`，route 仅覆盖 `/api/v1/**`；`wp9-implementation-report.md` 多处旧结论未同步（fixture 24、E2E 0、Android 无 UI、apiCall data=null 失败、list 重试等）。
- **未验证项**：Android 仪器测试/模拟器/真机/后台恢复及 JobsActivity 真机渲染仍无设备证据；Android 204 经真实 Retrofit/OkHttp 连接未测；未做真实后端联调；未复跑 `:app:assembleDebug`（task-31 门禁只要求 testDebugUnitTest/lintRelease，且不发布 APK）。

## 2. Must

### M-1（本轮新增 Must）：S-4 Android 空值泄漏，调用方存在 NPE 路径

- **位置**：`E:\androidapp\app\src\main\java\com\xmsb\app\data\remote\ApiCall.kt:96-121`；测试 `ApiCallContractTest.kt:191-212`；调用方 `AuthRepository.kt:100-108`、`MeRepository.kt:55`、`LoginViewModel.kt:48-58,80-82`、`ProfileViewModel.kt:430-442`。
- **问题**：`apiCall<T>` / `apiCallRetry<T>` 在 `envelope.code == 0` 时执行 `Result.success(envelope.data as T)`（`ApiCall.kt:103,118`）。当 `data` 为 null 且 T 为非空类型（所有现有调用方的推断类型）时，Kotlin 泛型擦除不会阻止 null 进入 `Result<T>`；下游按非空 T 消费即 NPE：
  - `MeRepository.clearHistory() = apiCall(json) { api.clearHistory() }.map { it.cleared }`（`MeRepository.kt:55`）：`data:null` 时 `it` 为 null，`it.cleared` 直接 NPE；而 E2E mock 已将 `DELETE /api/v1/me/history` 设为 204（`e2e/support/mock-api.ts:339`）。
  - `AuthRepository.login` 的 `result.onSuccess { resp -> ... resp.token ... }`（`AuthRepository.kt:101-106`）`data:null` 时 NPE；`LoginViewModel.login` 的 `onSuccess { user -> user.isAdminRole }`（`LoginViewModel.kt:81-82`）同样。
  - `AuthRepository.me()` 在 `data:null` 时 `getOrNull()==null`、`exceptionOrNull()==null`，最终仍返回 `Result.success(null)`（`AuthRepository.kt:70-96`），`LoginViewModel.checkSession` `user.mustChangePassword`（`LoginViewModel.kt:48-54`）NPE。
  - `ProfileViewModel.loadPreferences` 的 `onSuccess { p -> p.industries ... }`（`ProfileViewModel.kt:432-442`）在 `GET /v1/me/preferences` 空 data 时 NPE。
- **复现路径**：令 `apiCall` 的 block 返回 `ApiEnvelope(code=0, msg="ok", data=null)`（或 Retrofit 204 -> `block()` 返回 null，`ApiCall.kt:59` 以 `ApiEnvelope()` 兜底），调用任一上述仓库方法即可在结果消费处触发 NPE；现有测试只用 `ApiCall(String)` 断言 `single.getOrNull()==null`，未经过任何真实调用方。
- **修复建议**：二选一并保持类型诚实：
  1) 将 `apiCall`/`apiCallRetry` 改为返回 `Result<T?>` 并逐一更新所有调用点（至少 `AuthRepository`、`MeRepository`、`JobRepository`、`ArticleRepository` 及其 ViewModel 消费处）；或
  2) 保持 `apiCall` 要求非空 data（`data==null` 返回明确失败），仅 `apiCallFull` 走可空/204 语义，需要可空的端点显式改用它。
  同时补经 `MeRepository.clearHistory()`、`AuthRepository.login()` 等真实调用方的 data:null/204 JVM 测试（断言不 NPE、以失败或明确空语义返回）。

## 3. Should

| ID | 位置/证据 | 问题与建议 |
|---|---|---|
| **A-S1** | `E:\insight-web\e2e\p0-contract-resilience.spec.ts:297-314`；本次实跑记录 | G08 用 `page.goto('/category')` 到错误可见的墙钟耗时断言 `< 1500ms`（line 313）；并发运行 Android 门禁时实测 **1972ms → 失败**（首轮全量 E2E：96 passed / 1 failed，`e2e/.artifacts/results.json` 当时记录 unexpected=1）。随后两次独立干净复跑均 97/97。该阈值测入了 Vite 页面加载/调度时间而非纯重试等待，易抖动。建议改为断言请求次数+服务端 mock 记录的时间间隔/未等待 30s（如 `< 5000ms` 并配合 mock 调用时间），避免 `page.goto` 墙钟阈值。 |
| **A-S2** | `E:\insight-web\e2e\support\mock-api.ts:149-158,243-247`；全仓 grep | 隔离路由只注册 `**/api/v1/**`；非 loopback 外网请求会被 abort，但 loopback 上的非 v1 `/api/*` 请求会绕过 mock 命中 Vite 代理（默认 target 真实后端）。经静态核对当前 `src/api` 的业务路径全部为 `/api/v1/**`，且把 `INSIGHT_API_URL` 指向不可达 `127.0.0.1:9` 运行 auth+resilience 27 条子集全部通过（54.1s）；仍建议把 mock 路由扩大为 `**/api/**`，并在全局 fixture/afterEach 对所有用例断言 `externalRequests==[]` 且无 `unmatched` 请求（当前仅 `p0-auth.spec.ts:242`、`p0-home.spec.ts:356` 两处断言 `externalRequests`；报告 §1“断言为空”表述偏强）。 |
| **A-S3** | `E:\news\docs\implementation-reports\wp9-implementation-report.md:7,20-22,57,62-66` | S-8 只同步了摘要与 §2.2；正文仍写“fixture 23 JSON/24 文件”“E2E 未完成（0 条）”“无 Android 作业 UI”“apiCall 对 data=null 返回 ApiException”“list（GET 幂等重试）”“Android 测试仅 10 类/64”，与当前 27 文件、97 E2E、Android 作业页、S-4 新语义、list 单次、19 类/127 不一致。建议统一更新或标注历史快照，避免验收误读。 |
| **A-S4** | `E:\insight-web\src\api\http.ts:305-308` | 解析器注释仍写“解析优先级：error 对象 > 顶层 code/msg/details”，与实际实现及修复报告（顶层 msg > error.message > detail）不一致；仅注释问题，建议同步。 |
| **A-S5** | `E:\news\docs\implementation-reports\wp9-fix-report.md:39` | S-8 行把 `tests/sharedRequest.spec.ts` 归入“补列”的既有文件，实际它是新增测试文件（6 个新文件之一）；措辞小误，计数 6+14 正确。 |

## 4. 逐项复核结果

### 4.1 M-1 共享取消串扰（独立复现）

- 代码：`src/api/sharedRequest.ts:43-141` 使用内部 `controller`，`waitFor` 为每个调用者独立注册 waiter，单调用者 abort 只移除/拒绝自己，仅 `entry.waiters.size === 0` 才 `controller.abort()`；`fresh` 新建 entry 不取消旧 entry；`sources.ts:40-71`、`industries.ts:29-54` 用 `shared.run({signal, fresh:force})` 并以 generation 防旧响应覆盖缓存。
- **独立实测（清代理）**：`npx vitest run tests/sharedRequest.spec.ts tests/sources.spec.ts tests/industries.spec.ts --reporter=verbose` → **3 files / 27 tests passed，exit 0，1.18s**。其中确定性用例：
  - `sharedRequest.spec.ts` 8 条：单调用者 abort 仅自己拒绝且底层 `signal.aborted=false`、剩余调用者成功；全部 abort 才中止底层并可重新发起；fresh 不取消旧调用者；detach/cancel/同步抛错。
  - `sources.spec.ts` 11 条 / `industries.spec.ts` 8 条：两调用者共享 1 次 `http.get`，`c1.abort()` 后 p1 以 `machineCode:'canceled'` 拒绝、底层未 abort、p2 正常 resolve 并写缓存；全部取消后底层 abort、下次重新请求；预取消不发请求。
- 结论：M-1 已修复，行为与报告一致。

### 4.2 S-1～S-9

| ID | 复核结论 | 证据 |
|---|---|---|
| S-1 retryable=false | **通过** | `http.ts:464-479` 在重试判定前检查 `httpError.retryable===false`；新增 `error-503-not-retryable.json`；Web `http.spec.ts`/contract 测试与 Android `ApiCallContractTest` 503 retryable=false 仅 1 次、无等待，均随门禁通过。 |
| S-2 消息优先级/details | **通过** | Web `http.ts:326-352` 改为 `topMsg > error.message > detail`，并保留 FastAPI `detail` 数组到 details；Android `ApiCall.kt:234-243` 同序并保留数组；`error-msg-priority.json`、`error-422-fastapi-detail.json` 两端测试通过。 |
| S-3 Android 423/状态映射 | **通过** | Web `http.ts:165-198` 与 Android `ApiCall.kt:350-364` 对齐 400/401/403/404/405/408/409/413/422/423/429/500/502/503/504（含裸 423→42301、504→50401）；Android 测试覆盖 17 个状态。 |
| S-4 data:null/204 | **未通过（Must，见 §2）** | `ApiCall.kt:53-121` 虽不再崩于 null envelope/data，但 `apiCall`/`apiCallRetry` 返回 `Result.success(null as T)`；`ApiCallContractTest.kt:191-212` 只验证泛型 `String` 返回 success(null)，未覆盖真实调用方；下游非空消费会 NPE。 |
| S-5 listJobs 策略一致 | **通过** | Web `jobs.ts:323-360` get/list/resume 均 `retries:0`；Android `JobRepository.kt:28-39` list 改为单次 `apiCallFull`，get/submit/resume 单次；`JobRepositoryTest.list_isSingleAttemptWithoutAutoRetry_consistentWithWeb` 与 Web list 503 单次测试通过。 |
| S-6 CategoryView 先 abort | **通过** | `CategoryView.vue:362-375` 在 rangeInvalid 判断前 `abort()+null+latest.next()`；`tests/category.spec.ts:478` 新增用例，全量 456 tests 通过。 |
| S-7 JobPolling 令牌 | **通过** | `JobPolling.kt:207-209,270-282,284-326,374-413` 增加 `currentRequestToken/tokenSeq`，onSuccess/onFailure 校验 token 与 inFlight；hide/resume/stop/refresh 清 token；`JobPollingSessionTest.staleResponseWithOldToken...` 通过（12 条 session 测试）。 |
| S-8 报告清单/计数 | **部分完成（Should A-S3/A-S5）** | 摘要与 §2.2 已改为 31 文件/456、6 新+14 扩充并补列 `loginView`/`sources`/`industries`/`sharedRequest`；但 implementation-report 正文多处旧结论未同步。 |
| S-9 真实 headers 测试 | **通过** | `ApiCallContractTest.kt:32-50` 用 okhttp `Response.Builder`+`Headers` 构造 `Response.error(body, raw)`；`fixtureHttpException` 透传 fixture 头；经 `apiCallFull` 的 503 Retry-After 头路径得 retryAfterSeconds=3，429 仅头等待 2s，503 retryable=false 不重试，均实测通过。 |

### 4.3 Android 作业 UI/生命周期（M-3 代码部分）

- **代码审查通过**：
  - `JobPollingRunner.kt:22-139`：单协程驱动；`preparePoll` 放行后读取 token；fetch 后 `coroutineContext.ensureActive()` 丢弃取消后迟到结果；`onBackground` 取消协程并 `onHidden(true)`；`onForeground` 仅 PAUSED 恢复并补拉；`stopPolling` 只置 MANUAL 不改 job.status；`dispose` 置 disposed 后不可刷新；`refreshNow` 在途忽略。
  - `JobsViewModel.kt:30-248`：列表单次 GET、失败显示 listError；列表项/输入框选择作业；partial/degraded/queued retry/attempts/errorCategory/pollError 文案；canStop/canRefresh/terminal；Activity 生命周期转发；`onCleared` 取消 runner。
  - `JobsActivity.kt:43-84`：本地管理员+未强制改密门槛；`repeatOnLifecycle(STARTED)` 内收集 state，`try { onForeground(); awaitCancellation() } finally { onBackground() }`，离开前台取消/暂停、回前台补拉；处理 `SessionBus.expired`；`render` 按状态显示进度/attempts/retry/partial/degraded/错误/提示；停止按钮仅 POLLING 显示，刷新在终态/不存在时禁用。
  - `AndroidManifest.xml:51-55` 注册 `.ui.job.JobsActivity`（exported=false，Theme.Xmsb）；`ProfileFragment.kt:417-431,547-550` 与 `fragment_profile.xml` 新增管理员可见「作业状态」入口（点击前再次校验管理员/临时密码），普通用户不可见。`activity_jobs.xml`/`item_job.xml` 已新增；未改依赖/签名配置。
- **JVM 测试**：`JobPollingRunnerTest` 6 条、`JobsViewModelTest` 6 条、`JobPollingSessionTest` 12 条（含 stale token），均通过；未发现伪造 cancelled/成功或空转用例。
- **仍未验证**：无 `androidTest`，未启动模拟器/真机；JobsActivity 布局渲染、点击、旋转、后台恢复、杀进程重建、弱网/深色/软键盘无设备证据（报告 §3.3 已如实披露）。

### 4.4 E2E 97 条真实性、隔离性与实跑

- **依赖/浏览器**：`package.json:37` 精确版本 `@playwright/test: 1.66.1`（`npm ls` 确认 1.66.1），`test:e2e: playwright test`；`playwright.config.ts` 使用 `channel: process.env.E2E_CHANNEL ?? 'chrome'`、headless、locale zh-CN、timezone Asia/Shanghai、清全部大小写代理 + `NODE_USE_ENV_PROXY`、`--no-proxy-server`、`retries:0`；`%LOCALAPPDATA%\ms-playwright` 不存在，未下载 Playwright 浏览器。
- **用例数与真实性**：7 个 spec，`test(` 计数 18+14+12+13+10+18+12 = **97**；无 `.skip/.fixme/.only`、无 `expect(true)`；`expect(` 总数 885+，每条用例都有 UI/URL/请求次数/时序断言（逐条抽读 G07/G08/G09/G09-timeout/G11a/G11b/G12 及 A/B 部分用例）；test ID 覆盖 A01–A14、B01–B12、C01–C10、D01–D12、E01–E18、F01–F18、G01–G09、G09-timeout、G11a/G11b、G12；G10 未覆盖已如实披露（无提交作业 UI）。`mockApi` 在 97 条用例中逐条调用（97/97）。
- **隔离性**：所有应用业务 API 字面量经静态扫描均为 `/v1/**`（浏览器侧 `/api/v1/**`），全部命中 `page.route('**/api/v1/**')`；非 loopback http(s) 由第二条 route 直接 `abort('failed')` 并记录；未 mock 请求返回 599 并标记 `unmatched`。**独立隔离实验**：设置 `INSIGHT_API_URL=http://127.0.0.1:9`（令 Vite 代理指向不可达地址）运行 `p0-auth.spec.ts`+`p0-contract-resilience.spec.ts` 子集 → **27 passed (54.1s)，exit 0**，证明这些路径没有逃逸到真实后端。注意：仅 2 条用例显式断言 `externalRequests==[]`，且 route 仅 `/api/v1/**`（见 A-S2）。
- **独立实跑**：
  - 首轮（与 Android test/lint 并行）：**96 passed / 1 failed**，失败为 `[G08]` `expect(elapsedOverCap).toBeLessThan(1500)` 实得 **1972ms**（overCapCalls=1 断言通过）；随后 results.json 被 JSON 记录 expected=96/unexpected=1。
  - 干净复跑 #1（无并行负载）：`Running 97 tests using 4 workers → 97 passed (1.8m)`，exit 0；results.json expected=97/unexpected=0/skipped=0/flaky=0，duration 107102.7ms。
  - 干净复跑 #2（最终）：`97 passed (1.6m)`，exit 0；当前 `e2e/.artifacts/results.json` 记录 **expected=97 unexpected=0 skipped=0 flaky=0**。
  - 结论：功能断言与隔离成立；G08 的墙钟阈值存在抖动（A-S1）。

### 4.5 全仓门禁实跑（清全部大小写代理）

**Web（`E:\insight-web`）**

| 命令 | 独立实跑结果 |
|---|---|
| `npm.cmd run test` | **exit 0**；`Test Files 31 passed (31)`、`Tests 456 passed (456)`（12.49s） |
| `npm.cmd run test:coverage` | **exit 0**；总语句 **91.79%**、分支 **87.63%**、函数 **90.92%**、行 **93.94%**（阈值 80/75/80/80）；`sharedRequest.ts` 100% 行 / 82.14% 分支，`sources.ts`/`industries.ts` 100%，`http.ts` 98.66% 行、`jobs.ts` 98.71% 行、`useJobPolling.ts` 93.11% 行、`CategoryView` 98.93%、`JobsView` 94.28%、`SearchView` 96.84%、`auth.ts` 100% 行、`router` 96.96%；P1 `AdminView` 67.87% |
| `npm.cmd run typecheck` | **exit 0**（无输出） |
| `npm.cmd run build` | **exit 0**；`built in 1.05s`，仅既有 chunk >500kB 提示 |
| `npm.cmd run lint`（全仓） | **exit 0**，无 error/warning（修复报告所记 E2E 3 个 unused-var 已由 E2E 侧清理；当前含 e2e 全仓通过） |
| `npm.cmd run test:e2e` | 干净两次 **97 passed**（1.8m / 1.6m），exit 0；并行负载首轮 96/97（见 A-S1） |

**Android（`E:\androidapp`；ANDROID_HOME/JAVA_HOME 前置、清代理）**

| 命令 | 独立实跑结果 |
|---|---|
| `gradlew.bat :app:testDebugUnitTest --rerun-tasks --offline --no-daemon` | **BUILD SUCCESSFUL in 1m31s**（26 tasks executed）；JUnit XML 汇总 **19 classes / 127 tests / 0 failures / 0 errors / 0 skipped**（mtime 00:38:56） |
| `gradlew.bat :app:lintRelease --rerun-tasks --offline --no-daemon` | **BUILD SUCCESSFUL in 2m39s**；`lint-results-release.xml`：**0 Error / 383 Warning**（较基线 368 增加 15 条新页面风格类 warning；mtime 00:41:36） |
| `:app:assembleDebug` | 按 task-31 门禁未执行（不发布 APK）；修复报告声称成功未在本轮复核 |

**共享契约 fixture**：权威副本/Web/Android 三处各 **27 文件**（26 JSON + README），逐文件 SHA256 全部一致（`webMatches=True androidMatches=True`）；新增 `error-503-not-retryable.json`、`error-msg-priority.json`、`error-422-fastapi-detail.json` 已同步。

## 5. 未验证项（不得视为通过）

1. Android 仪器测试、模拟器/真机运行、JobsActivity 实际渲染/旋转/后台恢复/杀进程重建/弱网/深色/软键盘；当前无 `androidTest`、无设备证据。
2. Android 204/空响应经真实 Retrofit/OkHttp 网络栈的行为（仅 JVM 通过 lambda/null envelope 模拟）；且 S-4 空值泄漏需修复后重测真实调用方。
3. 真实 `news-insight` 后端联调（WP4 job 字段落库、429 无头、Retry-After 实际头、operator 权限、取消端点）；E2E 全部基于 route mock 与共享 fixture。
4. `:app:assembleDebug`/Release 打包与签名（本轮未跑，未发布 APK）。
5. 浏览器完整矩阵（Edge、1920/2560、缩放过缩放、读屏、axe、真实移动设备/HarmonyOS）；当前仅系统 Chrome 159 headless 1440×900 + 390×844 一条窄视口用例。
6. 真实 IME 交互（E05 使用合成 KeyboardEvent）。

## 6. 建议处置

1. **修复 Must M-1（S-4）**：让 `apiCall`/`apiCallRetry` 的类型与空 data 语义一致（推荐 `Result<T?>` 并更新全部调用点，或恢复非空 data 约束、仅 `apiCallFull` 承接 204/空 data），补经 `MeRepository.clearHistory`/`AuthRepository.login`/`ProfileViewModel.loadPreferences` 的空 data JVM 测试；修复后重跑 Android 19+ 测试与 lint。
2. 处理 Should：G08 去墙钟阈值抖动（可用 mock 调用时间戳/请求次数断言）；E2E 路由扩大到 `**/api/**` 并在全局 afterEach 断言 `externalRequests==[]` 与无 `unmatched`；同步 `wp9-implementation-report.md` 历史结论与 `http.ts` 注释。
3. Android 真机/模拟器验收与 `assembleDebug` 仍由负责人授权后补证；本轮不宣称通过。
