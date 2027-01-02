# WP9 客户端实现独立只读审查报告

- 审查时间：2026-12-30 23:39–23:55（Asia/Shanghai）
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-23`（`review-wp9`）
- 审查对象：`E:\insight-web`（HEAD `397533e81b5e81cf504fbafe41635130d4744753`，未提交工作区）、`E:\androidapp`（HEAD `97fbf756066fb19da4cd017b01081ae74fbef403`，未提交工作区）
- 参照文档：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md` WP9、`E:\news\docs\implementation-reports\wp9-client-audit.md`、`E:\news\docs\implementation-reports\wp9-implementation-report.md`、`wp9-contract/README.md`
- 约束执行：未修改源码/配置/生产/提交，未发布 APK，未启动模拟器/真机，未回显 token/正文/个人信息。除本文件外仅产生执行约定命令带来的生成物（`E:\insight-web\coverage`、`dist`、Android `app/build` 报告与测试结果；`npm run lint` 自带 `--fix`，执行前后 `git diff --stat` 均为 39 files / 3057 insertions / 322 deletions，未改动源码）。

## 1. 结论

**CHANGES REQUIRED（验收层面未达 WP9 门禁；核心逻辑与既有测试质量总体良好）**

- **代码层面的核心项**（错误解析、Retry-After/429、GET 退避上限、AbortSignal 主链路、作业轮询状态机、搜索历史隔离、checklist 业务码、HomeView 全失败判定、Android 日志脱敏）实测与用例均通过，未发现会破坏既有主流程的 Must 级逻辑错误（除 M-1 的取消作用域缺陷）。
- **Must 级问题**：
  1. **Web 共享缓存取消串扰（代码缺陷）**：`listSources`/`listIndustries` 的模块级 `inflight` Promise 绑定了首个调用者的 `AbortSignal`，第二个调用者会因第一个调用者取消而一起失败。
  2. **Web P0 浏览器 E2E ≥80 未交付（0 条）**：`package.json` 无 E2E 依赖/脚本，报告 §6.1 已如实披露，但该交付未完成前不能宣布 WP9 通过。
  3. **Android 作业状态 UX / 生命周期接线 / 真机或模拟器验收未交付**：`JobPollingSession`、`JobRepository` 仅存在于源码与单测，无任何生产调用/界面/生命周期绑定；无 `androidTest` 与设备证据。报告 §6.2/§6.3 已如实披露。
- **说明**：本报告不把 Web Vitest 437 条、覆盖率门禁、Android JVM 111 条或 lintRelease 通过写成 E2E/真机通过。若 lead 明确将 M-2/M-3 作为“已批准延期项（待授权安装 Playwright/启动设备）”，则需在验收记录中签核该延期；否则 WP9 结论维持 CHANGES REQUIRED。

## 2. Must（必须处理）

| ID | 位置/证据 | 问题与复现 | 影响/修复建议 |
|---|---|---|---|
| **M-1** | `E:\insight-web\src\api\sources.ts:44-65`、`src\api\industries.ts:27-47` | 模块级 `inflight` 在 49/32 行被所有调用者共用，而首请求在 52-54/35-37 行绑定首个调用者的 `options.signal`。复现：`const c1=new AbortController(), c2=new AbortController(); const p1=listSources(false,{signal:c1.signal}); const p2=listSources(false,{signal:c2.signal}); c1.abort(); await p2;` → `p2` 以“请求已取消”拒绝，尽管 `c2` 未中止。`listIndustries` 同构。 | 任一视图卸载/切换取消可连带打断另一调用者（如 SearchView/CategoryView 的元数据请求与 ProfileView 的 `listIndustries()` 并发时）。修复：共享请求不绑定单个调用者 signal（各调用者用自己的 signal 做 `Promise.race` 等待，或仅对无 signal 调用去重，或按 signal 维度拆分 inflight）；补“第一个调用者取消不影响第二个调用者”的单测。 |
| **M-2** | `E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md:340`、`E:\news\docs\implementation-reports\wp9-implementation-report.md:202-204`；`E:\insight-web\package.json:7-20`；实测 `node_modules/playwright=false`、`node_modules/@playwright=false` | WP9 要求“构建完整 P0 自动化清单达到至少 80 条”，当前浏览器 E2E 为 **0 条**；无 Playwright/Cypress 依赖与 E2E 脚本，仅存在 Vitest 逻辑锚点。 | 交付 96 条 P0 清单对应的 Playwright（或批准的替代方案）用例与 mock 后端；在此之前 WP9 验收门禁不通过。需要独立授权安装大型依赖或批准其他方案。 |
| **M-3** | `E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md:345-350`；`E:\news\docs\implementation-reports\wp9-implementation-report.md:205-209`；`E:\androidapp\app\src\main\java\com\xmsb\app\AppContainer.kt:91`；`E:\androidapp\app\src\main\java\com\xmsb\app\data\job\JobPolling.kt:184` | Android 仅有 `JobModels`/`JobRepository`/`JobPollingSession` 与 JVM 测试；全仓仅 `AppContainer.kt:91` 实例化 `jobRepository`，无 `JobPollingSession` 生产调用、无 job UI、无 `repeatOnLifecycle(STARTED)`/协程驱动/在途取消接线；`app/src/androidTest` 不存在，未在模拟器/真机验证核心链路和后台恢复。 | WP9 Android “job polling、生命周期恢复/后台恢复、异步状态 UX”未真正落地到可运行 App。需补 Activity/Fragment/ViewModel + `repeatOnLifecycle` 驱动、卸载/停止/隐藏时取消协程与定时器、UI 展示 queued/running/progress/partial/degraded/手动刷新；补 `androidTest` 与脱敏设备/OS/build 证据（需授权启动模拟器/真机）。 |

## 3. Should（建议修正）

| ID | 位置/证据 | 问题 | 建议 |
|---|---|---|---|
| **S-1** | `E:\insight-web\src\api\http.ts:446-459` vs `E:\androidapp\app\src\main\java\com\xmsb\app\data\remote\ApiCall.kt:162-174` | 两端对显式 `error.retryable=false` 的处理不一致：Android 在 `isRetryableApiError` 中尊重 `retryable==false`；Web 的 `isRetryableFailure` 只看状态码（503 等仍会自动重试）。当前 fixture 未覆盖“5xx + retryable=false”。 | Web 在自动重试判断中尊重解析出的 `httpError.retryable===false`（429 仍需单独判断等待量），并增加对应共享 fixture 断言两端一致。 |
| **S-2** | `E:\insight-web\src\api\http.ts:314-320` vs `E:\androidapp\app\src\main\java\com\xmsb\app\data\remote\ApiCall.kt:238-243` | 消息优先级不一致：Web 为 `error.message > msg > detail`，Android 为 `msg > error.message > detail`；`{detail:[...]}` 仅 Android 保留到 `details`，Web 丢弃。当前 fixture 中两字段文案一致，测试无法暴露。 | 统一优先级并补“msg 与 error.message 不同/ FastAPI detail 数组”的共享 fixture；至少写入契约文档。 |
| **S-3** | `E:\androidapp\app\src\main\java\com\xmsb\app\data\remote\ApiCall.kt:350-360`、`data\model\Envelope.kt:52`；对照 `E:\insight-web\src\api\http.ts:165-186` | Android `statusToCode` 缺 423→42301（同时缺 408/413/415/425/504 等后端兜底映射），Web 与后端 `wire.py` 有 423→42301；`BizCode.ACCOUNT_LOCKED` 定义但未使用。仅在 423 响应无/非 JSON 信封时触发。 | 按后端 `_CODE_BY_STATUS` 对齐两端 `statusToCode`，补裸 423/503 等无 body 用例。 |
| **S-4** | `E:\androidapp\app\src\main\java\com\xmsb\app\data\remote\ApiCall.kt:53-70`、`:89-125`、`:198-201`；测试 `ApiCallContractTest.kt:118-130` | “204/空响应不崩”只由直接构造 `ApiEnvelope(code=0,data=null)` 的 lambda 测试；未经过 Retrofit。Retrofit 对 204 空 body 可能返回 null，`block()` 为非空类型，`envelope.code` 会抛 NPE 并被兜底为“数据解析失败”；且 `apiCall`/`apiCallRetry` 仍把 `code==0,data==null` 成功响应判为失败（与审计 P1-6 “data 可空、调用方按 T? 处理”有差距）。当前后端无 204 端点，故未造成现网故障。 | 用可控的 Retrofit/Suspend 调用验证 204/空 body 路径；按需让 `apiCallFull` 接受可空返回或给 `apiCall` 增加可空变体，并明确哪些端点允许 `data:null`。 |
| **S-5** | `E:\insight-web\src\api\jobs.ts:322-330,333-350` vs `E:\androidapp\...\data\repo\JobRepository.kt:27-36` | Web `getJob`、`listJobs` 均传 `retries: 0`；Android `list` 使用 `apiCallWithRetry`，仅 `get` 不自动重试。两端对同一幂等 GET 列表行为不一致。 | 统一为“轮询单次不自动重试（由状态机退避）；列表 GET 可重试 2 次”，或两端都显式记录为 0；补对齐断言。 |
| **S-6** | `E:\insight-web\src\views\CategoryView.vue:362-376` | `rangeInvalid` 分支在 `requestController?.abort()` 之前提前 return，仅 `latest.next()` 丢弃结果但不取消上一在途请求；与 SearchView（先 abort 再判非法区间）不一致。 | 将 `requestController?.abort()` 移到方法开头并置空 controller；补“切到非法区间时上一请求 signal 被 abort”的用例。 |
| **S-7** | `E:\androidapp\...\data\job\JobPolling.kt:265-309,362-383` | 纯状态机没有请求代次/令牌：`onHidden(true)` 只置 `inFlight=false`，若驱动取消滞后、旧请求在恢复后回调 `onSuccess`，且期间已 `preparePoll()` 置 `inFlight=true`，旧响应会被当新响应接受；`onFailure` 也不校验是否在途。[注释：当前无驱动，所以未实际触发] | 给 `preparePoll` 返回请求 token 并在 `onSuccess/onFailure` 校验；或规定驱动必须取消并丢弃迟到回调，并补对应测试（Web 的 generation 机制可参考）。 |
| **S-8** | `E:\news\docs\implementation-reports\wp9-implementation-report.md:13,47-49`；`git -C E:\insight-web status --porcelain`/`diff --stat`；`tests/loginView.spec.ts`（+78 行，mtime 23:35） | 报告称“新增 5 个测试文件 + 扩充 7 个既有测试文件”，§2.2 扩充清单列 11 个、未列 `tests/loginView.spec.ts`；去除既有归属的 `tests/apiParams.spec.ts`、`tests/relevance.spec.ts` 后，实际 WP9 窗口修改的既有测试为 **12 个**（apiModules/articleView/auth/category/components/homeView/http/loginView/routerGuard/searchView/storage/useNarrowViewport）。 | 更新实现报告文件清单与计数，避免验收审计时归属不清。 |
| **S-9** | `E:\androidapp\app\src\test\java\com\xmsb\app\data\remote\ApiCallContractTest.kt:29-32,248-255` | `httpException(status, body, headers)` 的 `headers` 参数从未附加到 `Response`，注释也承认 429 用例实际走 body 字段；经 `apiCallFull` 的 Retry-After 头路径未被覆盖（仅 `parseApiError` 直接测试头/HTTP-date）。 | 修正测试助手在 `Response.error` 上附加 `Headers`（OkHttp `ResponseBody` 可配合构造 `Response.error(body, rawResponse)` 或直接调用 `parseApiError` 断言头优先），避免“看似覆盖、实际未覆盖”。 |
| **S-10** | 覆盖率：`AdminView.vue` 65.61/69.16/60.86/67.87，`ForbiddenView`/`NotFoundView` 0%；报告 §6.5 | P0 核心逐文件已达标、全局阈值通过；P1 页面与空交互页仍低于 90%。报告已披露，不阻断本任务，但若验收按“全部视图 ≥90%”执行仍不达标。 | 由 lead 确认 P1 口径；若需全视图门槛，补 AdminView 交互与静态错误页测试。 |

## 4. 逐项审查结论（按 task-23）

| 审查项 | 结论 | 关键证据 |
|---|---|---|
| Web `http.ts` 错误解析（当前信封/旧 error/业务码/details/Retry-After/429 不盲目重试） | **通过（有 S-1/S-2）** | `http.ts:297-358` 解析器；`tests/contract.spec.ts:126-257` 覆盖 12 个错误 fixture + 旧 error + 422 details + 非 JSON/空 body + Retry-After 秒/HTTP-date；`isRetryableFailure:446-459` 429 仅在 `retryAfterSeconds!==undefined` 时重试；`computeRetryDelayMs:462-484` 500ms×2^attempt×(0.8–1.2)，上限 30s；`http.spec.ts` 另有退避中 abort、Retry-After 超上限、取消不广播 401 等用例。 |
| Web GET 退避上限与 AbortSignal 实际传入/卸载取消/迟到丢弃 | **部分通过（M-1/S-6）** | 所有业务 API 公开函数接受并透传 `signal`（`src/api/*.ts` grep）；Search/Category/Article/Home/AppNav 均创建 AbortController 并在卸载/切换 abort；`latest.isCurrent`/请求序号丢弃迟到响应；HomeView 单飞+请求序号+abort（`HomeView.vue:70-159`）。但 `listSources/listIndustries` 共享 inflight 绑首个 signal（M-1），CategoryView 非法区间分支未 abort（S-6）。 |
| Web `jobs.ts`/`useJobPolling.ts` 状态机：1s→15s、服务端等待封顶、单飞、hidden 暂停、5 次失败手动、30 分钟手动、202 不完成、卸载取消 | **通过（S-5/S-7 对端参考）** | `useJobPolling.ts:100-425`：1s×1.5 封顶 15s、变化重置、服务端等待 `min(60s,max(interval,wait))`、generation+AbortController+inFlight 单飞、5 次失败→manual、30 分钟→manual/timeout、终态停止；`jobs.ts:307-331` submit 202 返回 queued、不终态、带幂等键、POST retries=0；卸载 `useJobPolling.ts:448-459` 监听移除+dispose。`tests/jobPolling.spec.ts` 14 个用例、`tests/jobsView.spec.ts` 覆盖 hidden/visibilitychange/卸载/手动刷新/终态文案。 |
| 搜索历史按用户命名空间与退出/401/换号清理 | **通过** | Web `storageKeys.ts:27-40` 用户键 `insight-web.search.history.<id>` + 全量清理；`auth.ts:210-216` clearSession、`:244` 登录成功清理；`App.vue:24-33` 401→clearSession；`SearchView.vue:117-128,348-357` 按当前持久化用户读写；`tests/auth.spec.ts`、`tests/searchView.spec.ts:552-588` 跨用户断言。Android `Prefs.kt:42-56` clearSession 移除搜索历史；`AuthRepository.kt:50-58,101-108,131-136` 401/登录/清会话路径；`PrefsSessionTest.kt` 断言跨 token/epoch 不误清、匹配当前会话才清。 |
| checklist 404 只按业务码 | **通过** | Web `article.ts:97-119` 仅 `status===404 && (code===40402 || machineCode==='checklist_not_found')` 返回 null；`tests/apiModules.spec.ts` 40402/40401/裸 404/500 分支。Android `ArticleRepository.kt:180-204` 同条件；`ArticleRepositoryChecklistTest.kt` 4 个分支 + data 空失败。 |
| HomeView 全部失败判定 | **通过** | `HomeView.vue:92-134` 按 4 个数据块计 `failed.length`（公告列表/推荐/待办/分类分布；分类分布聚合两接口），仅 `failed.length < 4` 更新 `refreshedAt`；`tests/homeView.spec.ts` 覆盖全失败、部分失败、单飞、卸载中止、迟到丢弃。 |
| Android ApiException/details/Retry-After/HTTP-date | **通过（有 S-3/S-4）** | `ApiCall.kt:213-266` 保留 httpStatus/code/details/machineCode/retryAfter/retryable；`parseRetryAfterHeader:269-292` 秒/小数/三种 HTTP-date；头优先 body；`parseIsoMillis:318-348` 支持 Z/偏移/1–3 位小数；`ApiCallContractTest.kt:35-116` 12 个错误 fixture + HTTP-date/body retry_after_at + 非 JSON/空 body。 |
| Android data:null/204、apiCallWithRetry | **部分通过（S-4）** | `ApiCall.kt:53-70` code==0 且 data 可空；`apiCall:89-106` 对 data:null 返回明确 ApiException 而非 NPE；`ApiCallContractTest.kt:118-130` 断言。`apiCallWithRetry:133-159` 最多 2 次、500/1000ms、Retry-After、429 条件重试、401/403/404/409/422 不重试、可取消；`ApiCallContractTest.kt:200-301` 覆盖。204 经 Retrofit 未真测（S-4）。 |
| Android JobModels/JobRepository/JobPollingSession 状态机 | **模型/仓库/状态机通过；端到端未交付（M-3）** | `JobModels.kt:15-70` 字段可空/默认、未知字段忽略；`JobRepository.kt:22-36` submit/get 不重试、list 重试、resume 不重试；`JobPolling.kt:33-159,184-427` 与 Web 对齐常量/指纹/文案/退避/隐藏/超时/手动/单飞；`JobPollingSessionTest.kt` 14 用例、`JobModelsContractTest.kt` 9 用例、`JobRepositoryTest.kt` 3 用例。无生产接线/UI（M-3）。 |
| Android 401 清搜索历史 | **通过** | `AppContainer.kt:50-51` 401→`invalidateSession`→`AuthRepository.clearSessionIfCurrent:50-58`→`Prefs.clearSession:42-56` 移除 `KEY_SEARCH_HISTORY`；`AuthRepository.resumeSession:93-95` 401 同样清；`PrefsSessionTest.kt:248-331` 覆盖旧 token/旧 epoch、匹配 401、resumeSession 401、网络错误不清。 |
| Android 日志脱敏 | **通过** | `ApiCall.kt:38-40` `netLogger` 可替换；`:62,73,76,81` 仅记业务码/HTTP 状态/异常类名；不记 msg/URL/查询串/请求体/token；`ApiCallContractTest.kt:132-158` 断言日志不含敏感 msg 与真实错误文本；全 data 包 grep 仅此 4 处日志。Web 源码无 console 输出。 |
| 共享契约 fixture 与镜像 SHA256 | **通过** | 权威副本/Web/Android 三处各 24 文件（23 JSON + README.md），逐文件 SHA256 完全一致（3×24=72 次比对全部相等）。 |
| 测试是否弱化/真实通过 | **通过（S-8/S-9）** | 既有测试未弱化：受影响断言均补强（如 articleView 检查 signal 与 40401 抛错；apiModules 将“任意 404 返回 null”改为仅 40402，并新增 40401/裸 404 必抛错）；既有 293 条 Web 用例与 64 条 Android 用例保留并通过。测试计数/文件清单报告有遗漏（S-8）；Android header 测试助手有无效参数（S-9）。 |
| 是否破坏既有功能与未提交改动归属 | **未发现破坏；归属基本清楚（S-8）** | Web 既有测试、typecheck、build 全通过；Android 既有 10 类 64 用例全通过。`E:\androidapp` 工作区仅 WP9 相关 9 修改 + 新增；`E:\insight-web` 既有改动 README/ArticleCard/ScoreBadge/format/relevance/apiParams/relevance 测试/Dockerfile.value-v2 保持未提交（git 无法单独证明其来源，mtime 与报告一致：relevance.ts 09:14）；`tests/loginView.spec.ts` 的 78 行属 WP9 窗口但报告未列（S-8）。 |

## 5. 实际执行结果（清代理；2026-12-30 23:40–23:50）

### 5.1 Web（`E:\insight-web`）

命令：

```powershell
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
npm.cmd run test
npm.cmd run test:coverage
npm.cmd run typecheck
npm.cmd run lint
npm.cmd run build
```

| 命令 | 真实结果 |
|---|---|
| `npm run test` | **exit 0**；`Test Files 30 passed (30)`、`Tests 437 passed (437)`（复跑 17.64s） |
| `npm run test:coverage` | **exit 0**；30 files / 437 tests passed；总语句 **91.75%**、分支 **87.55%**、函数 **90.74%**、行 **93.82%**（阈值 80/75/80/80） |
| `npm run typecheck` | **exit 0**（无输出） |
| `npm run lint` | **exit 0**，输出仅 npm 头部（0 error / 0 warning） |
| `npm run build` | **exit 0**；`built in 1.05s`；仅既有 chunk >500kB 提示 |

核心逐文件覆盖率（语句/分支/函数/行，%）：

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
| `src/views/JobsView.vue` | 91.17 / 83.33 / 96.55 / 94.28 |
| `src/views/ProfileView.vue` | 94.56 / 83.97 / 95.18 / 96.62 |
| `src/views/AdminView.vue`（P1） | 65.61 / 69.16 / 60.86 / 67.87 |

其他 P0 相关文件：`useNarrowViewport.ts` 93.93/80.95/100/100、`api/article.ts` 100/81.25/100/100、`api/notifications.ts` 100/75/100/100、`components/SearchHighlight.vue` 100/78.57/100/100（组件聚合行覆盖 ≥90%）。`ForbiddenView.vue`/`NotFoundView.vue` 0%。

### 5.2 Android（`E:\androidapp`）

命令（环境变量前置；清全部大小写代理）：

```powershell
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
$env:Path = "$env:JAVA_HOME\bin;" + (($env:Path -split ';' | Where-Object { $_ -and $_ -notmatch 'zulu.*jdk21' }) -join ';')
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
.\gradlew.bat :app:testDebugUnitTest --rerun-tasks --offline --no-daemon
.\gradlew.bat :app:lintRelease --rerun-tasks --offline --no-daemon
```

| 命令 | 真实结果 |
|---|---|
| 首次 `:app:testDebugUnitTest`（无 `--rerun-tasks`） | BUILD SUCCESSFUL，但任务全部 `UP-TO-DATE`，不足以证明本次重跑 |
| `:app:testDebugUnitTest --rerun-tasks --offline --no-daemon` | **BUILD SUCCESSFUL in 1m 15s**；`Task :app:testDebugUnitTest` 实际执行；JUnit XML 汇总 **17 classes / 111 tests / 0 failures / 0 errors / 0 skipped**（XML mtime 23:42:33） |
| `:app:lintRelease --rerun-tasks --offline --no-daemon` | **BUILD SUCCESSFUL in 1m 46s**；`lintAnalyzeRelease`/`lintReportRelease` 实际执行；`lint-results-release.xml` **368 issues / 0 Error / 368 Warning**（与审计基线一致；mtime 23:44:20） |
| `assembleDebug` | 本次按 task-23 未执行（报告 §4.2 声称成功，未在本审查复核；未发布 APK） |

### 5.3 环境/阻塞核验（只读）

- `E:\insight-web\node_modules\playwright` = False、`node_modules\@playwright` = False；`package.json` 无 E2E 依赖/脚本。
- `E:\androidapp\app\src\androidTest` = False。
- 机器存在 `adb.exe`、`emulator.exe`、`system-images\android-35`、Chrome、Edge；审查未启动任何模拟器/真机/浏览器自动化。

## 6. 未验证项（不得视为通过）

1. Web 真实浏览器 E2E（A01–G12 96 条）、真实 Chrome/Edge、响应式布局、键盘/读屏/缩放可访问性；当前 0 条。
2. Android 仪器测试、模拟器/真机核心链路与后台恢复、旋转/杀进程重建、弱网/深色/软键盘矩阵；当前无 `androidTest`，无设备证据。
3. Web/Android 与真实 `news-insight` 服务的契约联调（含 WP4 新 job 字段实际落库、`error` 子对象、`Retry-After` 头实际返回、429 无头行为）；本审查仅验证共享合成 fixture 与单测。
4. Android 204/空 body 经 Retrofit 的真实行为（见 S-4）；Android `apiCall` 系列在真实 okhttp 栈上的重试/取消时序（本次仅 JVM 纯逻辑测试）。
5. Android `:app:assembleDebug` 与 Release 签名/打包（按约束不发布 APK；报告所述构建结果未复核）。
6. 真实 token/URL 未进入日志的运行时验证（仅代码审查 + JVM 日志断言，无 E2E/抓包证据）。

## 7. 工作区与改动归属说明

- `E:\insight-web`：`git diff --stat` 39 files / 3057 insertions / 322 deletions；另有 10 个未跟踪项（WP9 新增 3 源码 + 8 测试/夹具相关，加上既有 `Dockerfile.value-v2`）。既有未提交项（README/ArticleCard/ScoreBadge/format/relevance/tests/apiParams/tests/relevance/Dockerfile.value-v2）未被本审查改动；本审查未证明其初始来源，仅确认与实现报告声明一致且不在 WP9 文件清单内。
- `E:\androidapp`：9 个已修改文件 + 新增 `data/job/`、`JobModels.kt`、`JobRepository.kt`、6 个测试文件/辅助与 `test/resources/contract`；未改 `build.gradle.kts`/依赖，无既有未提交改动。
- 审查执行产生的生成物：`E:\insight-web\coverage`、`dist`（`build` 命令）、Android `app/build`（JUnit/lint 报告与编译产物，非 APK 发布）；未改源码（lint --fix 后 diff stat 与执行前一致）。
- 审查过程未执行 git commit/push/stash/reset/clean，未修改 `E:\news-insight`、`E:\newsdocker`、`.env`、数据库或配置，未回显 token/正文/个人信息。

## 8. 建议处置顺序

1. 修复 **M-1**（共享 inflight 与调用者 signal 解耦）并补两端并发取消用例；同步处理 S-1/S-3/S-6/S-7 的低成本一致性修正。
2. 更新实现报告（S-8）并修正测试助手（S-9）。
3. 由项目负责人决定/授权：安装 Playwright 并补 ≥80 条 P0 E2E（M-2）；实现 Android 作业 UI+生命周期驱动、补 `androidTest` 并在授权设备/模拟器验收（M-3）。
4. 上述完成后重新跑 Web test/test:coverage/typecheck/lint/build 与 Android testDebugUnitTest/lintRelease/assembleDebug，并更新验收证据。
