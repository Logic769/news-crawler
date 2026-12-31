# WP9 客户端审查修复报告（task-27）

- 实施时间：2026-12-30 23:52–2026-12-31 00:18（Asia/Shanghai）
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-27`（`wp9-client`）；审查依据：`E:\news\docs\implementation-reports\wp9-review.md`
- 写域：`E:\insight-web\src`、`E:\insight-web\tests`、`E:\androidapp\app\src`、`E:\news\docs\implementation-reports\wp9-fix-report.md`、`wp9-implementation-report.md`、`wp9-contract/`；**未改** `package.json`/`E2E` 目录（由另一子代理负责）、后端、生产、`.env`/密钥；未提交/push/stash/reset/clean；未发布 APK；未启动模拟器/真机；未安装新依赖。
- 结论（本报告为 task-27 修复记录；后续更新见 `wp9-null-safety-fix.md`）：**M-1 与全部 Should（S-1～S-9）已修复并有测试证据；M-3 代码部分（Android 作业页 + 导航入口 + repeatOnLifecycle 生命周期驱动 + JVM 测试）已交付；M-2（Web P0 E2E ≥80）后由 E2E 子代理交付 97 条并通过独立复核；Android 真机/模拟器/instrumentation 仍未执行（待授权）。**
- 后续 task-33 更新（2026-12-31 01:05）：S-4 的初版实现存在空值泄漏（见 `wp9-review-addendum.md`），已改为 `apiCall/apiCallRetry: Result<T?>` + `requireData()` 并更新真实调用方；Android 最终 **22 类 / 142 测试 / 0 失败**，lint 仍 **0 Error / 383 Warning**。本报告表格中 S-4 行保留 task-27 历史描述并标注已被 task-33 取代。

## 1. M-1 修复：共享 inflight 取消串扰（Must）

### 1.1 改动

- 新增 `E:\insight-web\src\api\sharedRequest.ts`：`createSharedRequest<T>(fetcher(signal))`。
  - 共享底层 fetch 使用内部 `AbortController`，**不绑定任何调用者的 signal**；
  - 每个调用者通过 `run({ signal })` 注册独立 waiter：自己 abort 只拒绝自己（`HttpError(0,'请求已取消',{machineCode:'canceled'})`），不影响其它调用者或底层请求；
  - 仅当该共享请求的**所有 waiter 都取消**（或显式 `cancel()`）时才 `controller.abort()` 中止底层请求；
  - 底层失败/成功通知全部剩余等待者并清理句柄；`fresh` 为强制刷新创建新一代请求（不取消旧调用者，旧结果只回旧调用者）；`detach()` 丢弃共享句柄但不影响旧等待者；预先已取消的 signal 不发请求。
- 重写 `E:\insight-web\src\api\sources.ts`、`industries.ts`：模块级 inflight 改为 `createSharedRequest`；`force=true` 使用 `fresh:true` 并推进 generation，旧响应不覆盖新缓存；`resetSourceCache/resetIndustryCache` 推进 generation + `detach()`；缓存与在飞合并语义保持。

### 1.2 确定性并发取消测试

- 新增 `E:\insight-web\tests\sharedRequest.spec.ts`（8 用例）：并发共享一次 fetch；单调用者 abort 只拒绝自己且底层 signal 不 abort；全部 abort 才 abort 底层并可重新发起；预取消不发请求；失败广播并清理；fresh 不取消旧调用者；detach/cancel 幂等；fetcher 同步抛错处理。
- 扩充 `tests/sources.spec.ts`（+3）与 `tests/industries.spec.ts`（+2）：
  - 两个调用者（c1/c2）→ `http.get` 仅调用 1 次；`c1.abort()` 后 p1 拒绝 canceled、底层 `signal.aborted=false`、`c2` 未取消仍 resolve 并写缓存；随后缓存命中不再请求；
  - c1+c2 全部 abort → 底层 `signal.aborted=true`，下一次调用重新发起；
  - 已取消 signal → 不发请求。
- 实跑结果：`tests/sharedRequest.spec.ts` 8 passed、`sources.spec.ts` 11 passed、`industries.spec.ts` 8 passed（单跑与全量均通过）。

## 2. Should 修复（S-1～S-9）

| ID | 修复内容 | 测试/证据 |
|---|---|---|
| **S-1** 显式 retryable=false | Web `src/api/http.ts` `isRetryableFailure` 增加 `httpError.retryable === false` 直接不重试（含 503），429 仍保留“只在有等待量时重试”的判定；Android 原已有 `isRetryableApiError` 尊重 `retryable==false`。新增共享 fixture `error-503-not-retryable.json`（503 + error.retryable=false）。 | Web `tests/http.spec.ts` 新增「S-1：显式 error.retryable=false 的 503 不自动重试」（requestMock 仅 1 次）；`contract.spec.ts` 错误表覆盖 fixture；Android `ApiCallContractTest` 新增 apiCallWithRetry 503 retryable=false 仅 1 次、无等待 |
| **S-2** 消息优先级 & details | 统一优先级：**顶层 `msg` > `error.message` > `detail` > 状态兜底**；Web `parseErrorPayload` 改为 `topMsg \|\| errorMessage \|\| detail`，Android `parseApiError` 已是 `topMsg ?: errorMsg ?: detailMsg`；两端均把 FastAPI `detail` 数组保留到 `details`（Web 新增，Android 原已有）；Web 默认文案补齐 400/409/422 与 Android 一致。新增 fixture `error-msg-priority.json`（msg 与 error.message 冲突）、`error-422-fastapi-detail.json`（detail 数组）。 | Web `contract.spec.ts` 新增优先级/detail 数组断言；Android `ApiCallContractTest.parseApiError_unifiesMessagePriorityAndFastApiDetailArray`；夹具 README 记录契约 |
| **S-3** Android statusToCode | 对齐后端 `wire.py _CODE_BY_STATUS`：Web `statusToBusinessCode` 与 Android `statusToCode` 均支持 400→40001、401→40101、403→40301、404→40400、405→40501、408→40801、409→40901、413→41301、422→42201、423→42301、429→42901、500→50001、502→50201、503→50301、504→50401，其余 5xx→50001、其它→40001；`BizCode` 补齐 40501/40801/41301/50401 常量。 | Web `http.spec.ts` statusToBusinessCode 全映射更新；Android `ApiCallContractTest.parseApiError_bareStatusMappingAlignedWithWire` 覆盖 17 个状态（含裸 423/503/504 等） |
| **S-4** code=0 data=null（**已被 task-33 取代**） | task-27 初版：`apiCallFull` 接受可空 block/null 信封；`apiCall/apiCallRetry` 对 data=null 返回 `Result.success(null as T)`（**空值泄漏缺陷**）。task-33 最终：`apiCall/apiCallRetry -> Result<T?>`，新增 `requireData()`；真实调用方按语义处理（清历史/写 204 成功回退、登录缺 token/user 失败、resumeSession 缺用户清会话失败、preferences null 明确失败、列表 null→空）。详见 `wp9-null-safety-fix.md`。 | `ApiCallContractTest`、`NullSafetyRepositoryTest`、`LoginViewModelNullSafetyTest`、`ProfileViewModelNullSafetyTest`、`PrefsSessionTest` 等（最终 Android 22 类/142 测试通过） |
| **S-5** listJobs 重试策略 | 统一为**作业相关请求（submit/get/list/resume）均不自动重试**：Web `jobs.ts` listJobs 已有 `retries:0`；Android `JobRepository.list` 从 `apiCallWithRetry` 改为单次 `apiCallFull`（失败由页面刷新/状态机退避）。 | Web `contract.spec.ts` 新增 listJobs 503 只请求 1 次；Android `JobRepositoryTest.list_isSingleAttemptWithoutAutoRetry_consistentWithWeb`（503 fixture 仅 1 次） |
| **S-6** CategoryView 非法区间 abort | `CategoryView.run()` 把 `requestController?.abort(); requestController=null; latest.next()` 移到 `rangeInvalid` 判断之前；非法区间不再让上一笔在途请求继续运行。 | `tests/category.spec.ts` 新增「S-6：切到起止倒置非法区间时先中止上一笔在途请求且不发新请求」 |
| **S-7** Android 请求代次/令牌 | `JobPollingSession` 新增 `currentRequestToken: Long?`、内部 `tokenSeq`：`preparePoll()` 放行时分配自增 token；`onSuccess(next, token)`/`onFailure(token, throwable, ...)` 强制校验 token 与 inFlight，不匹配直接返回 `None` 且不改状态；`onHidden(true)`/`stopPolling()`/`stop()`/`refreshNow()` 清空 token；旧回调在 hide/resume/停止/新请求在途时全部丢弃。 | `JobPollingSessionTest` 全部调用改为显式 token，新增 `staleResponseWithOldToken_isIgnoredAfterHideResumeAndStop`（hide 后迟到、resume 新 token 在途时旧 token 迟到、stopPolling 后旧 token 迟到均忽略，正确 token 才生效） |
| **S-8** 报告清单/计数 | 已修正 `wp9-implementation-report.md`：Web 新增 6 个测试文件（含新增的 `tests/sharedRequest.spec.ts`，非既有文件）+ 扩充 **14** 个既有测试文件（`tests/loginView.spec.ts`、`tests/sources.spec.ts`、`tests/industries.spec.ts` 等；明确 `tests/apiParams.spec.ts`、`tests/relevance.spec.ts` 为初始既有改动不属 WP9）；报告增加「最终状态勘误」并同步最终计数（Web 31/456；Android 22 类/142 用例/383 warning）。 | 报告行首勘误 + §1 摘要 + §2.2；task-33 后再次同步 |
| **S-9** ApiCallContractTest headers | `ApiCallContractTest.httpException` 改为构造带真实 `okhttp3.Headers` 的 okhttp `Response`，再经 Retrofit `Response.error(body, rawResponse)` 生成 `HttpException`，`headers` 参数真实生效；`fixtureHttpException` 透传 fixture 头。 | 新增经 `apiCallFull` 的 503 Retry-After 头路径断言（fixture body 无 retry_after_seconds，apiCallFull 得 `retryAfterSeconds=3`）；`apiCallWithRetry` 503 用 fixture 真实头得延迟 3000ms；429 用 `Headers.headersOf("Retry-After","2")` + 无等待字段 body 得延迟 2000ms；503 retryable=false 经头/体路径不重试 |

## 3. M-3 代码部分：Android 作业页面、导航入口与生命周期驱动

### 3.1 新增/修改文件

- 新增 `app/src/main/java/com/xmsb/app/data/job/JobPollingRunner.kt`
  - 单协程驱动 `JobPollingSession`：`Schedule(delay)` → `sleeper` → `preparePoll()` → `fetch(jobId)` → 带 token 调 `onSuccess/onFailure`；
  - 单飞：`cancel()` 取消旧协程；fetch 返回后 `coroutineContext.ensureActive()` 丢弃取消后的迟到结果；token 由 session 再校验一次；
  - `selectJob(scope,id)`、`onForeground(scope)`（PAUSED 时立即补拉）、`onBackground()`（取消协程/在途并 `onHidden(true)` 暂停）、`refreshNow(scope)`（在途忽略，不叠加）、`stopPolling()`（只置 MANUAL，不伪造 cancelled/成功）、`dispose()`（停止并禁后续刷新）。
- 新增 `app/src/main/java/com/xmsb/app/ui/job/JobsViewModel.kt`
  - 列表：GET /v1/jobs（`JobRepository.list`，单次不重试，失败显示 listError，右上角「刷新列表」重试）；
  - 当前作业：`selectJob(id)` 启动/切换轮询；`onForeground()`/`onBackground()` 由 Activity 生命周期调用；`refreshNow()`、`stopPolling()`；`UiState` 输出 statusLabel、progressPercent/progressText、attemptsText、retryText、jobError/pollError/errorCategory、partialWarning、degradedWarning、hintText、canStop/canRefresh、terminal 等；queued+retry_after 显示「排队等待重试，预计 HH:mm 后可继续（约 N 秒）」；partial 显示「部分完成（成功 X / 失败 Y）…」，degraded 显示「已降级完成（功能受限）…」；停止后保留 jobId 与 job.status，不伪造 cancelled。
- 新增 `app/src/main/java/com/xmsb/app/ui/job/JobsActivity.kt`
  - 管理员本地门槛（非管理员/临时密码未改提示并关闭），`ActivityJobsBinding`；
  - `repeatOnLifecycle(Lifecycle.State.STARTED)` 内：收集 `viewModel.state` 渲染；`try { viewModel.onForeground(); awaitCancellation() } finally { viewModel.onBackground() }` —— 离开前台取消协程/在途并暂停，回到前台立即恢复补拉；
  - 监听 `SessionBus.expired` 结束页面；
  - 渲染作业列表（点击切换并回填 ID）、输入作业 ID 查看、当前状态/进度条/进度文本/attempts/retry 提示/partial/degraded 警告/错误与错误分类/生命周期提示；「立即刷新」「停止刷新」按钮（停止按钮仅 POLLING 时显示；刷新在终态/不存在时禁用）。
- 新增布局：`res/layout/activity_jobs.xml`（顶栏返回/刷新列表、ScrollView 内容、列表容器、作业 ID 输入与查看、详情各区块与两个操作按钮）、`res/layout/item_job.xml`（作业 ID/状态/元信息：部分完成、已降级、错误分类、等待重试秒数）。
- 修改 `AndroidManifest.xml`：注册 `com.xmsb.app.ui.job.JobsActivity`（exported=false，Theme.Xmsb）。
- 修改 `ui/profile/ProfileFragment.kt` + `res/layout/fragment_profile.xml`：软件设置「通用」区新增「作业状态」行（仅管理员 render 时 VISIBLE；点击前再次校验管理员/未强制改密，跳转 JobsActivity 并应用 in_right/out_left 转场）；普通用户不可见且点击入口有 Toast 兜底。
- 不使用任何新依赖，沿用 ViewBinding + AppCompat + lifecycle-runtime-ktx + kotlinx.coroutines + 现有 colors/drawables/styles。

### 3.2 新增 JVM 测试

- `app/src/test/java/com/xmsb/app/data/job/JobPollingRunnerTest.kt`（6 用例）：
  1. selectJob 顺序轮询 running→partial，终态停止、单飞、无后续请求；
  2. 后台取消在途 fetch（协程取消）、进入 PAUSED、token 清空、回前台立即补拉并到终态；
  3. stopPolling 停止自动轮询但保留 job.status（不伪造 cancelled/成功）、无后续请求，refreshNow 后继续并到终态；
  4. 在途时重复 refreshNow 不叠加并发（maxActive=1）；
  5. 404 终止 not-found；网络失败达阈值转 MANUAL network 且保留 jobId、不伪造 job 状态；
  6. dispose 停止且 refreshNow 不再重启。
- `app/src/test/java/com/xmsb/app/ui/job/JobsViewModelTest.kt`（6 用例）：
  1. loadJobs 列表成功；列表 503 只请求 1 次并显示错误；
  2. selectJob → partial 终态：statusLabel「部分完成（成功 4 / 失败 1）」、progress 83%、progressText/attemptsText/partialWarning、canStop/canRefresh=false、终态提示；
  3. degraded：显示「已降级完成（功能受限）」与 degradedWarning，不显示 partial；
  4. queued+budget：排队等待重试/约 N 秒/errorCategory=budget；stopPolling 后仍 queued 且提示已停止自动刷新；refreshNow 继续并到 partial；
  5. onBackground → PAUSED/后台提示/不可 stop；onForeground 立即补拉到终态；
  6. 空/纯空格 ID 不发请求、初始文案正确；404 job 显示不存在、not-found 停止且不可刷新。
- 新增测试均纯 JVM（fake ApiService 动态代理 + TestFixtures + runBlocking/CompletableDeferred/真实短 delay），不访问网络/Android 设备。

### 3.3 未做（待授权，不虚报）

- **真实设备/模拟器/仪器测试未执行**：未新增 `app/src/androidTest`，未启动模拟器或连接真机；JobsActivity 的布局渲染、点击、旋转/后台恢复/杀进程重建、弱网/深色/软键盘矩阵仅通过编译 + lint + 纯 JVM 状态机/VM 测试验证，**无设备运行截图/证据**。需授权设备/模拟器后补 instrumentation 与脱敏设备/OS/build 证据。
- 后端 `GET /v1/jobs` 的 operator 权限、取消接口仍由后端 WP 负责；客户端仅本地管理员门槛 + 服务端 403 停止提示，取消只提供「停止刷新」，不伪造 cancelled。

## 4. 最终验证结果（清代理）

### 4.1 Web（`E:\insight-web`，清空大小写代理变量）

| 命令 | 真实结果 |
|---|---|
| `npm.cmd run test` | **exit 0**；**31 test files / 456 tests passed**（Duration 11.48s，最终复跑） |
| `npm.cmd run test:coverage` | **exit 0**；总语句 **91.79%**、分支 **87.63%**、函数 **90.92%**、行 **93.94%**（阈值 80/75/80/80）；各核心文件行覆盖 ≥90%（`http.ts` 98.66、`jobs.ts` 98.71、`sharedRequest.ts` 100、`sources.ts` 100、`industries.ts` 100、`SearchView` 96.84、`LoginView` 100、`CategoryView` 98.93、`auth.ts` 100、`router` 96.96、`useJobPolling` 93.11、`AppNav` 96.89 等） |
| `npm.cmd run typecheck` | **exit 0** |
| `npm.cmd run build` | **exit 0**（仅既有 chunk >500kB 提示） |
| `npm.cmd run lint`（全仓） | **最终 exit 0**：task-27 执行当时曾为 exit 1，仅因另一负责 E2E 的子代理新建的 `e2e/p0-home.spec.ts:10` `articleItems`、`:14` `ymd` 与 `e2e/probe.spec.ts:7` `api` 未使用（3 个 error、0 warning）；后续由该子代理清理上述 3 个 unused-vars 后，全仓 lint 通过（独立复核记录）。按任务约束本代理**未修改 E2E 目录/package.json**。 |
| `npx.cmd eslint src tests --ext .ts,.vue`（WP9 作用域） | **exit 0**（0 error / 0 warning） |

### 4.2 Android（`E:\androidapp`，JAVA_HOME=JDK21、ANDROID_HOME 已设、清代理）

| 命令 | 真实结果 |
|---|---|
| `gradlew.bat :app:testDebugUnitTest --offline --no-daemon` | **BUILD SUCCESSFUL**；**22 个测试类 / 142 tests / 0 failures / 0 errors / 0 skipped**（XML 汇总；task-33 后最终。基线 10 类 / 64 测试，WP9 新增 12 个测试类共 +78 用例；task-16 初版 17 类/111 用例、task-27 19 类/127 用例均为历史阶段值） |
| `gradlew.bat :app:lintRelease --rerun-tasks --offline --no-daemon` | **BUILD SUCCESSFUL in 1m54s**（28 tasks executed）；`lint-results-release.xml`：**0 Error / 383 Warning**（较基线 368 增加 15 条，来自新作业页/入口的 HardcodedText/Overdraw/TooManyViews/TooManyViews in profile 等既有风格类告警；0 error） |
| `gradlew.bat :app:assembleDebug --offline --no-daemon` | **BUILD SUCCESSFUL**（本地构建验证，未发布 APK；未改 release 签名配置/未打包发布） |
| 新依赖 | **无**（未改 build.gradle.kts / libs.versions.toml） |

### 4.3 共享 fixture

- 权威副本 `E:\news\docs\implementation-reports\wp9-contract\`、Web 镜像 `E:\insight-web\tests\fixtures\contract\`、Android 镜像 `E:\androidapp\app\src\test\resources\contract\` 各 **27 个文件**（26 JSON + README），逐文件 SHA256 全一致（`webMatches=True androidMatches=True`）。
- 新增 3 个错误 fixture：`error-503-not-retryable.json`、`error-msg-priority.json`、`error-422-fastapi-detail.json`；README 补充统一消息优先级/retryable 语义说明。

## 5. 未完成 / 风险与待办

1. **M-2（Web P0 浏览器 E2E ≥80）：已由 E2E 子代理交付 97 条并通过独立复核（不再阻塞）**。该工作不在本 task 写域；本报告执行期间 `E:\insight-web` 已出现其新增的 `e2e/`、`playwright.config.ts` 及 `package.json/package-lock.json` 变更，本代理未修改/未执行其 E2E。其清理 3 个 unused-vars 后全仓 `npm run lint` 已通过（独立复核记录；任务期间曾短暂 exit 1）；G08 墙钟阈值抖动等 E2E 侧 Should 由该负责人处理。最终证据见 `wp9-e2e-report.md` 与 `wp9-review-addendum.md`。
2. **Android 真机/模拟器与 instrumentation**：未执行（待授权）；JobsActivity 仅编译/lint/JVM 状态与 VM 测试通过，无设备运行证据。需授权后补 `androidTest` 最小 smoke 与脱敏设备/OS/build 证据（含旋转、后台/前台恢复、杀进程重建、弱网/深色/软键盘）。
3. **Android 204 经 Retrofit 的真实网络栈行为**：task-33 最终将 `apiCall/apiCallRetry` 改为 `Result<T?>` 并新增 `requireData()`，真实 Repository/ViewModel 调用链的 null/204 语义已有 JVM 测试覆盖（见 `wp9-null-safety-fix.md`）；未在真实 Retrofit/OkHttp 连接上模拟 HTTP 204 响应（无 instrumentation）。当前后端无 204 端点。
4. **服务端权限/取消**：按约束未改后端；`GET /v1/jobs` operator 限制与取消接口仍待后端 WP4；客户端只做本地管理员门槛与「停止刷新」，不伪造 cancelled/成功。
5. **未提交状态**：未执行任何 git 写操作；Web 既有未提交改动与 E2E 子代理新增文件均保持原样；Android 仅包含本轮 WP9 修改/新增；本代理新增/修改文件均在约定写域内。
