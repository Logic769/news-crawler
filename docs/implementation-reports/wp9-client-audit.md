# WP9 客户端 API 契约与异步作业交互只读审计

- 审计时间：2026-12-30 22:42–23:00（Asia/Shanghai），以下为审计时点快照。
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-12`（`wp9-audit`）。
- 审计对象：`E:\insight-web`（Vue 3 + TypeScript + Vite）、`E:\androidapp`（Kotlin + ViewBinding/XML）、`E:\news-insight`（只读参考当前 `app/wire.py`、`app/main.py`、`app/jobs.py`、`app/db.py` 及本地只读 `127.0.0.1:28020/health`、`/openapi.json`）。
- 约束执行：未修改任何代码/配置/生产 DB/容器/`.env`，未提交、推送、stash、reset、clean，未接入真实付费 LLM，未回显密钥、token、正文、个人数据。本文件是唯一交付写入。
- 过程透明说明：运行 `npm run test:coverage` 时 Vitest 更新了 `E:\insight-web\coverage\` 下的生成物（非源码、已有目录）；`E:\news-insight` 在审计期间仍有其他 WP 代理修改（`wire.py` 等 mtime 22:34），本报告只记录 22:42–23:00 读到的快照。

## 1. 结论摘要

1. **真实技术栈与任务描述有偏差**：Web 是 Vue 3 + Element Plus + Axios + Pinia（不是 React）；Android 是 Kotlin + ViewBinding + XML/Fragment + OkHttp/Retrofit + kotlinx.serialization（**没有 Compose**）。审计按实际代码执行。
2. **当前后端统一信封（实测快照）**：`/v1/*` 成功为 `{code:0,msg:"ok",data,meta?}`，失败为 `{code:<整数业务码>,msg:"<安全消息>",data:null,details?}`；`wire.py` 还会把路由层的 `{error:{code,message}}` 统一改写为该信封。任务描述中的“当前 `{error:{code,message,details}}`”在审计时点只存在于路由内部响应/历史契约，**对外已被中间件包装**。`GET /health`、`/docs`、`/openapi.json` 不包。
3. **Web/Android 均没有 `/v1/jobs` 客户端、job 模型、轮询/退避/取消/卸载逻辑**：Web 只在注释里提到 `/v1/jobs`；Android `ApiService.kt` 完全没有 jobs 端点。WP4 计划的 `progress/attempts/retry_after/partial/degraded` 尚无任何客户端消费；检查清单生成是同步长请求（Web 90s、Android 120s，后端上限 60s），只有一个 loading 态。
4. **Web 既有测试基线通过，但验收门禁失败**：`npm.cmd run test` 25 文件/293 用例全部通过（12.24s）；`npm.cmd run test:coverage` 293 通过但退出码 1——总语句 76.01%、分支 74.47%、函数 72.09%、行 78.33%，低于配置的 80/75/80/80。核心 P0 模块中 `SearchView` 行 76.60%、`api/http.ts` 行 86.81%、`LoginView` 88.11%、`router` 81.25%、`auth.ts` 分支 71.02%、`AppNav` 分支 78.94%，均未达 ≥90% 目标。`package.json` 没有 Playwright/E2E 依赖或脚本，**“P0 E2E ≥80 条”目前为 0 条**。
5. **Android 基线通过**：`gradlew.bat :app:testDebugUnitTest --rerun-tasks` 通过（64 个 JVM 测试，10 个测试类，0 失败）；`:app:testDebugUnitTest :app:lintRelease` 成功，lint **368 warning / 0 error**（271 HardcodedText、44 SetTextI18n、30 GradleDependency 等）。无 `androidTest` 目录、无仪器测试、无真实设备证据（历史 `docs/16-里程碑验证记录.md` 仅记录模拟器 1080×2340 density 440，且原记录提示键盘可见性待真机复测）。
6. **主要风险**：错误解析丢弃业务码/`details`/`Retry-After`，无法对 40401/40402、40901/40902、422、429、503 做差异化恢复；GET 重试是固定 300/600ms 且无 jitter、无视 `Retry-After`，POST 一律不重试且无幂等键；Web 请求取消能力存在但所有页面都未传 `AbortSignal`；Web `HomeView` 自动刷新无并发/竞态守卫；双端本地搜索历史跨用户共享（Web 退出/401 不清，Android 仅显式退出清、401 不清）；后端 jobs 列表/详情未限定 operator，任意已登录用户可读；OpenAPI 的 `data` 结构几乎全部为 `{}`，不能生成可靠客户端类型。

## 2. 现状与证据

### 2.1 后端契约快照（只读）

| 项目 | 证据（行号） | 结论 |
|---|---|---|
| 成功信封 | `E:\news-insight\app\wire.py:64-70`、`:142-152` | `{code:0,msg:"ok",data:<原 data>,meta?:<原 meta>}`；已是统一包装 |
| 错误信封 | `E:\news-insight\app\wire.py:73-90`、`:146-149`；`main.py:2047-2085` | 路由 `{error:{code,message,details}}` 或 `{detail:...}` 被改写为 `{code:<int>,msg:<message>,data:null,details?}`；HTTP 状态保留；`/v1` 未捕获异常落 500 信封 |
| 业务码映射 | `wire.py:29-61` | `article_not_found=40401`、`checklist_not_found=40402`、`checklist_not_applicable=40902`、`too_many_jobs=42901`、`validation_error=42201`、`upstream_error=50201`；其余按 HTTP 状态兜底（401→40101 等） |
| OpenAPI | 本地 `http://127.0.0.1:28020/openapi.json`；`wire.py:180-275`；`tests/test_wire.py:183-205` | `/v1/*` 操作均声明 `{code,msg,data,meta?}` 外层与 `ApiError`；但 **`data` 普遍为 `{}`**（测试明确要求为空），无字段级 schema/示例；jobs 的 `data` 也为 `{}` |
| 健康检查 | `GET http://127.0.0.1:28020/health` → 200 `{status:"ok",version:"0.1.0",llm_enabled:true,news_source_mode:"live",auth_enabled:true}` | 不包信封；不含内部地址/密钥 |
| 鉴权 | `main.py:428-500`；OpenAPI 无 `securitySchemes` | 用户 Bearer 会话优先、服务 API Key 次之；未认证 401 `{error:{code:401,message}}` 经 wire 变 `{code:40101,msg:...,data:null}`，带 `WWW-Authenticate: Bearer`；`require_auth`/api_key 控制开放 |
| job 字段（当前） | `main.py:1988-2045`；`db.py:978-995`；`jobs.py:80-126,180-228` | `POST /v1/jobs` 202 `{data:job}`；`GET /v1/jobs`/`{id}` 返回 `{data:job}`；job 仅 `id,status,payload,result,error,created_at,started_at,finished_at`；状态仅 `queued/running/succeeded/failed`。WP4 的 `analysis_run_id/run_uid/heartbeat_at/progress/attempts/retry_after_at/retry_after_seconds/partial/degraded/error_category` **尚未出现在实现/OpenAPI/实测服务中** |
| 权限缺口（后端） | `main.py:1988-2029`（POST 要求 `_require_operator`，GET 列表/详情无校验）；`main.py:554-567` | 任意已登录普通用户可读全部作业列表/详情（含 payload 与 result 摘要）；`resume` 有 operator 校验（`main.py:2030-2045`） |
| Retry-After | `main.py:60-68`（LLM 暂停 503 + `Retry-After: 60`）、`:235-253`（DB busy/只读 503 + `Retry-After: 1/60`）、`:474-477`（会话查询忙 503 + `Retry-After: 1`）；`:1996-2005` 429 无 Retry-After；`:634` 登录 429 无 Retry-After | 503 有头；429/作业队列满无 `Retry-After`；当前 `/v1/jobs` 故障暂停为 `status=queued` + `error` 文本，没有 `retry_after_at` 字段 |
| 搜索分页语义 | `db.py:2600-2630`；`search_semantic.py:341-395,496-529`；`main.py:1406-1513,1551-1692`；`app/db.py:2516-2527` | 关键词：候选集上限 2000，`truncated=true` 时 `total` 是候选内命中（偏小/下界）；`count` 为每类封顶后实际返回数；`undated_excluded` 为 COUNT 全局统计。语义：`truncated` 表示某类 top-K 被截（或 hybrid keyword_top 被截），`total` 为 `selected` 数。`/v1/articles` 为 `limit/offset` + `meta.total` 精确、`undated_excluded`；无 cursor/keyset、无 `total_scope`/`has_more`。`wire.py` 未对 `total` 口径做统一字段 |
| 搜索排序稳定性 | `db.py:2550-2588`；`main.py:1442-1477` | 关键词带 `published_at_utc`/`relevance`/`article_id` 兜底；`/v1/articles` 的 `relevance_desc` 限前 2000 条并 Python 排序，超界 422；`total` 仍为 SQL 总数 |
| 清单语义 | `main.py:1731-1871`；`docs/api/api-contract.md:64-65,104` | 无清单/文章不存在分别 40402/40401；不适用 40902；并发锁 40901（通用 `detail` → `code=40901`）；POST 可复用现有清单（幂等），`force=true` 重新生成；生成失败 503 + Retry-After（LLM 暂停）或 502 |

> 注意：WP4 尚未落地。`E:\news\docs\implementation-reports\wp4-queue-design.md:515-561` 明确计划在保留旧 job 键的前提下，仅在 `data` 内追加 `progress/attempts/retry_after_at/retry_after_seconds/partial/degraded/error_category/heartbeat_at/analysis_run_id/run_uid`，并明确“不引入新的 `status` 字符串”。WP9 客户端必须按此兼容增量设计。

### 2.2 Web（`E:\insight-web`）

| 领域 | 证据（文件:行） | 现状与判断 |
|---|---|---|
| 技术栈 | `README.md:34-47`；`package.json` | Vue 3.5 + Pinia 3 + Vue Router 4.5 + Element Plus 2.14 + Axios 1.21 + ECharts；Vitest 5 + @vue/test-utils + jsdom；无 Playwright/Cypress |
| API 信封解包 | `src/api/http.ts:84-97,167-180` | 只认 `payload.code` 数字；非信封原样返回（供 `/health` 之类）；`code!==0` 抛 `HttpError(response.status, payload.msg)`；**用 `HTTP 状态` 当业务错误码**；不读 `details` |
| 错误解析 | `src/api/http.ts:108-120,140-156` | HTTP 错误只读 `response.data.msg`；不兼容 `{error:{code,message,details}}`（会丢 message 只留状态提示）；不读 `response.data.code`/`details`；`Retry-After` 头完全未读取；`ApiError`（`http.ts:13-16`）未使用 |
| 重试/退避 | `src/api/http.ts:28-33,122-138,158-165,194-237` | 默认超时 10s；GET/HEAD 默认 2 次重试，POST/PUT/PATCH/DELETE 0 次；可重试状态 `{408,425,429,500,502,503,504}` + 网络/超时；退避固定 `300*(attempt+1)`ms，无 jitter、无上限配置、**不尊重 Retry-After**；401 不重试；取消不重试；429 GET 会 300ms 后立即重试 |
| 取消/卸载 | `src/api/http.ts:78-80,122-137,189,218,227-235`；全仓 grep | `request()` 支持 `signal`，但 `api/*.ts` 的公开函数（`listArticles/searchArticles/getArticle/...`）均未暴露 signal 参数，视图也无一创建 `AbortController`；视图靠自增请求 ID 丢弃迟到响应。登录/搜索/详情/首页卸载时没有中止在途请求 |
| 认证存储 | `src/stores/auth.ts:1-20,100-111,196-225,306-315`；`src/utils/storageKeys.ts:7-22` | token 与 user 存 localStorage（非 httpOnly）；启动时 token+user 同时存在才注入；`clearSession()` 清 token/user；`logout()` 即使后端失败也清本地会话 |
| 401 全局处理 | `src/App.vue:24-43`；`http.ts:238-246` | 任意 401 广播 `insight:unauthorized`（登录端点除外），按请求时 token 匹配当前会话才清、重定向登录并保留 redirect；旧 token 迟到 401 不踢新会话 |
| 搜索历史/跨用户 | `src/views/SearchView.vue:111-117,336-346,889-919`；`src/stores/auth.ts:209-216` | 搜索历史固定写 `STORAGE_KEYS.SEARCH_HISTORY`（设备级、不按用户），登录、退出、401 都不清/不隔离；换账号后上一用户的搜索关键词仍显示并可复用 |
| 首页刷新 | `src/views/HomeView.vue:62-136,154-178` | 5 个请求 `Promise.allSettled` 分块降级；每 5 分钟自动刷新，`onBeforeUnmount` 清定时器；**无 in-flight 防重入、无请求序号守卫、无 abort**：慢响应可能覆盖更新结果，也可能与下一轮重叠 |
| 分类页 | `src/views/CategoryView.vue:357-405`；`composables/useLatestRequest.ts` | 请求序号防旧响应覆盖、页码越界自动回退、错误重试；无 abort；`useLatestRequest` 仅自增序号，无取消能力 |
| 搜索页 | `src/views/SearchView.vue:546-641,649-710,889-919` | 有请求序号、URL 状态签名去重、页码收敛、时间倒置拦截、`loading/error/empty` 三态；无 abort；卸载只清时钟定时器；`run()` 开始即覆盖 loading/error，错误时保留旧 `payload`?（`catch` 只设 error，`run` 未主动清空旧 payload，旧卡片可能在失败时残留；除搜索失败分支输出由模板控制需以测试确认） |
| 详情/清单 | `src/views/ArticleView.vue:328-341,375-400,429-490`；`src/api/article.ts:78-118` | 详情/推荐/标签/清单分块；清单生成用 `checklistLoading` 防重入 + 请求序号丢弃迟到响应，成功作废初始 GET；无 abort；`getChecklist` **任何 404 都当 null**（40401 文章不存在也会被吞成「没有清单」）；生成请求固定超时 90s，无取消按钮；普通用户不显示生成按钮但接口权限仍由后端保证 |
| 通知轮询 | `src/components/AppNav.vue:56-155,180-195` | 60s 轮询 `/v1/notifications`，`document.visibilityState==='hidden'` 跳过；`visibilitychange` 回前台立即拉；请求序号防旧响应覆盖已读；失败静默保留旧数据且 `retries:0`；无 `AbortSignal`、无失败退避/上限（持续离线仍每 60s 请求） |
| Job UI | `src/api/`、`src/views/` 全量 grep | 无 `src/api/jobs.ts`、无 job 路由/视图/进度条/部分成功/降级/取消/重试 UI；唯一异步概念是通知轮询与登录锁定倒计时 |
| 无障碍/响应式 | `src/App.vue:49-50`、`AppNav.vue`、`components.spec.ts`、`useNarrowViewport` | 有 skip-link、aria-current、aria-expanded、Progressbar、键盘 Esc/方向键、IME 处理、窄视口 hook；无 axe 自动化、无真实浏览器/读屏/缩放矩阵证据 |
| 测试 | `tests/*.spec.ts`（25 文件）；`vitest.config.ts:38-62`；`package.json` scripts | 293 个 Vitest 用例通过；coverage include `src/{utils,stores,api,components,views,router,composables,constants}`，阈值 lines/functions/statements 80、branches 75；当前未达阈值（见 §4.1） |
| 本土化/日志 | `src/api/http.ts`、全仓 grep `console.` | 源码中无 `console.log` 输出 token；token 只进 localStorage 与 Authorization 头，不进 URL；仍存在 localStorage XSS 暴露面 |

### 2.3 Android（`E:\androidapp`）

| 领域 | 证据（文件:行） | 现状与判断 |
|---|---|---|
| 技术栈/结构 | `README.md:18-25,27-43`；`app/build.gradle.kts:77-87,89-126` | Kotlin 2.1 + AGP 8.7.3 + ViewBinding + AppCompat/Fragment/RecyclerView + OkHttp 4.12 + Retrofit 2.11 + kotlinx.serialization 1.8；**无 Compose 依赖**；minSdk 21 / target 35 / compile 36；debug/release 两个 build type；release minify+shrink |
| 网络基座 | `AppContainer.kt:27-84` | Json `ignoreUnknownKeys=true`、`coerceInputValues=true`；connect 10s / read 30s / write 30s；无重试/退避拦截器；无缓存；longApi 读超时 120s（清单生成）；`apiHost` 仅允许该主机附加 Bearer 与触发 401 清理；release 增加 `HttpsOnlyInterceptor`；图片客户端不带鉴权 |
| 鉴权拦截 | `data/remote/AuthInterceptor.kt:14-66`；`HttpsOnlyInterceptor.kt:11-16` | 仅 API 主机注入 Bearer；仅 API 主机最终 URL 的 401 触发回调，排除 login/change-password/logout；外部 CDN 401 不清会话；Release 拦截非 HTTPS（含重定向目标） |
| 信封/错误解析 | `data/model/Envelope.kt:10-41`；`data/remote/ApiCall.kt:27-120` | 成功要求 `code==0 && data!=null`（若未来 204/`data:null` 的成功响应会被判失败）；HTTP 错误优先解析信封 `code/msg`，否则 fallback `detail` 或 `error.message`；**不保存 `details`**；`ApiException(code,message,httpStatus)` **无 retryAfter/requestId**；IO 错误统一文案含 `BuildConfig.API_BASE_URL`；日志只输出 `code/msg`/异常类名与 message，不含 token |
| 取消/生命周期 | `ApiCall.kt:52-53`；`SearchViewModel.kt:491-530,547,604`；`ArticleViewModel.kt:64-70,171-206`；`TodoFragment.kt:68,81`；`HomeFragment.kt:220-234` | Retrofit 挂起调用随 `viewModelScope` 取消；`CancellationException` 正确重抛；搜索用 `requestJob?.cancel()` + `requestSeq` 双层防旧响应；详情/清单用 seq；首页自动刷新仅在前台 `viewLifecycleOwner.lifecycleScope` 5 分钟循环，`onDestroyView` 取消；无 job 轮询 |
| 401/会话 | `MainActivity.kt:152-181,749-758`；`AuthRepository.kt:50-97,99-134`；`SessionBus.kt`；`LoginViewModel.kt` | SessionBus.expired → 清任务栈回登录；`resumeSession` 带 token+epoch+userRevision 检查，旧 token/旧 epoch 的 401 不清新会话；`AuthRepository` 会话读写加锁；启动缓存用户先入主壳再后台复核；`must_change_password` 强制「我的」页且后端 403 兜底；登录/改密/登出不触发 401 清理 |
| 会话存储 | `data/local/Prefs.kt:14-53,129-132`；`Dashboard`/profile | token/user 明文 SharedPreferences（注释称可后续叠 Keystore）；`clearSession` 清 token/user/通知基线/推送开关/mainTab，但 **不清搜索历史**；`clearSearchHistory` 仅在显式 `ProfileViewModel.logout()` 调用（`ProfileViewModel.kt:602-608`），401/会话过期/换账号不调用 → 上一位用户搜索历史残留 |
| 数据仓库 | `data/repo/ArticleRepository.kt:107-201`；`MeRepository.kt`；`AdminRepository.kt` | 解析 `meta` 为 `JsonObject` 手取 `total/limit/offset/undated_excluded/personalized`；`checklist()` **按 `httpStatus==404` 统一当 null**（同样掩盖 40401）；无 retry/backoff；`recordHistory` 静默失败；收藏/偏好等写操作无幂等键 |
| 搜索/分类/首页 | `ui/search/SearchViewModel.kt:491-644,756-774`；`ui/category/CategoryViewModel.kt`；`ui/home/HomeViewModel.kt:83-180`；`HomeFragment.kt:220-234` | 搜索取消前序 job + seq；失败清空旧卡片并给错误；分类/搜索有 `retry()`；首页 5 路并行 `async` 分块降级、inFlight+TLL；状态行说明 loaded/total/add `truncated`/`undated`；无自动网络重试（仅用户点重试/下拉刷新） |
| 异步作业/清单 | `data/remote/ApiService.kt:55-235`；`ui/article/ArticleViewModel.kt:171-206`；`ui/article/ArticleActivity.kt` | ApiService 无任何 `/v1/jobs`；清单生成 `POST v1/articles/{id}/checklist` 同步等待（longApi 120s），仅 loading 与失败文本；无 progress/queued/partial/degraded/retry-after/cancel；无「轮询卸载」对象（因为没有轮询） |
| 通知后台轮询 | `push/NotificationPollWorker.kt:22-86`；`MainActivity.kt:173-181` | 前台每 60s 未读刷新，`repeatOnLifecycle(STARTED)` 离开前台自动停，回到前台立即刷新；后台 WorkManager 15min 周期，需网络，失败静默不重试、不更新基线；无退避/jitter，离线时由 WorkManager 约束兜底 |
| 日志/安全 | `ApiCall.kt:36,46,50,55`；`AndroidManifest.xml:10-19`；`network_security_config.xml`；grep | 日志含业务 msg、异常 message、API base URL；不含 token/password；异常 message 可能带 URL/查询串（需脱敏）；manifest `allowBackup=false`、`usesCleartextTraffic=false`、dataExtractionRules；临时密码有 FLAG_SECURE/不落盘设计（docs/16） |
| 测试/CI | `app/src/test/java/...`（10 文件）；`docs/16`、`.github/workflows/android-ci.yml` | 64 个 JVM 测试（AppVocab 4、ValueModelSerialization 4、ApiServiceValueQuery 2、AuthInterceptor 7、SearchQuery 3、AdminWriteRules 14、ArticlePayloadValue 4、CategoryFilter 8、PasswordRules 5、Formats 13）全通过；无 `app/src/androidTest`、无 UI/仪器测试、无 job 测试；CI 仅 JVM + lintRelease + assembleRelease（不上传真机证据） |

## 3. 缺口与风险（P0 / P1）

### P0（阻断 WP9/WP11 验收或会造成错误行为/隐私泄露）

| ID | 缺口 | 证据 | 影响与修复方向 |
|---|---|---|---|
| P0-1 | **双端无 job API/模型/轮询/进度/部分成功/降级/取消 UX** | Web `src/api` 无 jobs；Android `ApiService.kt` 无 jobs；WP4 设计 §9 未实现 | 无法兑现计划“异步操作明示 queued/running/stage progress/succeeded/partial/failed/cancelled”“客户端不得把 HTTP 202 显示成任务完成”；需在 WP4 落地后新增 `jobs` 客户端、轮询状态机、UI 状态与测试 |
| P0-2 | **错误解析丢业务码/details/Retry-After，旧/新错误形状不统一** | Web `http.ts:108-156,167-180`；Android `ApiCall.kt:67-96`、`Envelope.kt:18-22` | 40401/40402、40901/40902、422 字段错误、429/503 的等待时间都无法区分/展示，错误恢复只能靠文案；Web 完全解析不了 `{error:{code,message,details}}`；需统一错误对象并保留 HTTP 状态兜底 |
| P0-3 | **弱网重试策略不符合契约**：Web GET 重试固定 300/600ms、无视 Retry-After、429 也立即重试；Android 无自动重试/退避；POST 全部不重试且无幂等键/不确定态处理 | `http.ts:33,194-237`；`ApiCall.kt`；`ApiContainer.kt:37-40` | 429 时加剧拥堵；503 Retry-After 被忽略；Android 弱网只能手动重试；需指数退避+jitter+上限、respect Retry-After、仅幂等请求自动重试、提交类操作明确「结果未知，请查询/重试」 |
| P0-4 | **取消/卸载未落地**：Web 所有业务 API 函数不暴露 signal，视图不创建 AbortController；HomeView 无竞态守卫/防重入；轮询卸载场景无 job 可测 | `http.ts:78-80`；`src/api/*.ts`；`HomeView.vue:66-136`；全仓无 AbortController | 卸载/切页后旧请求继续占资源并可能覆盖状态；自动刷新可能重叠；无法通过“轮询卸载”验收；需贯穿 signal + 清理定时器/监听器的统一生命周期封装 |
| P0-5 | **跨用户隔离缺口：本地搜索历史共享** | Web `SearchView.vue:111-117,336-346` + `auth.ts:209-216`；Android `Prefs.kt:43-53,129-132` + `ProfileViewModel.kt:602-608` | Web 退出/401/换号均不清搜索历史；Android 401 过期不清、只有显式退出清；同一浏览器/设备换用户可读到上一个用户搜索词；后端 jobs GET 也允许任意登录用户读取（`main.py:2008-2028`）；需按用户作用域存储或会话变更时清理，jobs 限 operator/owner |
| P0-6 | **无共享契约 fixture / 无真实契约测试**：Web/Android 单测都用自造 mock 信封；OpenAPI `data` 为空 schema；没有 OpenAPI 生成/对照或 golden JSON 共用 | `tests/http.spec.ts:34-48`；`ApiCall.kt`；本地 `/openapi.json` `data:{}`；`wire.py:218-233` | 任一后端字段漂移（如 WP4 新字段、错误形状切换）只能在联调时暴露，无法证明“Web/Android 对同一 contract fixture 行为一致”；需建立共享 JSON fixtures + 两端消费同一组样本 + OpenAPI 数据模型 |
| P0-7 | **Web P0 自动化验收未达标**：无 E2E ≥80；`npm run test:coverage` 失败；多个核心模块行/分支覆盖 <90% | `package.json`（无 Playwright）；`vitest.config.ts`；coverage 输出（§4.1） | SPEC-03/12/25 未通过；需补 96 条 P0 E2E 清单（§6.2）并提高核心模块至 ≥90%，修全局覆盖率门禁 |
| P0-8 | **Android 验收证据不足**：无 API 错误解析/job/生命周期 JVM 测试，无仪器测试，无真机矩阵；既有截图仅模拟器且用硬件键盘 | 10 个测试类清单；`docs/16:18,54,71`；无 `app/src/androidTest` | 计划要求“job polling、生命周期恢复、弱网重试、错误解析和空/部分成功场景测试”“模拟器或真机验证核心链路和后台恢复；保存测试设备/OS/app build 证据”；需新增测试与设备验收（§7） |
| P0-9 | **真实浏览器/真机兼容矩阵未执行**：无 Chrome/Edge、Windows/macOS、1440/1920/2560、100/125/150%、iOS/Android/HarmonyOS 真机记录 | `docs/implementation-reports/wp0-spec-traceability-matrix.md:22`；`README.md` 无 E2E | SPEC-13 未测；需按 §6.3/§7.3 执行并保存脱敏证据 |

### P1（应修但不阻断基本可用性）

| ID | 缺口 | 证据 | 建议 |
|---|---|---|---|
| P1-1 | Web `getChecklist` 与 Android `checklist()` 将任意 404 视为“无清单”，吞掉 40401 文章不存在 | `src/api/article.ts:89-101`；`ArticleRepository.kt:180-186` | 按统一 `error.code` 判断：仅 `40402`/`checklist_not_found` 返回 null；`40401` 继续抛错/报错 |
| P1-2 | Web 搜索失败时 `run()` 的 catch 只设 error，未清空上一轮 `payload`/`browseItems`；错误态与旧数据可能并存 | `SearchView.vue:560-641` | catch 中清空对应结果集或用状态机，补测试 |
| P1-3 | 搜索 total 语义不统一：关键词 `total` 是候选集内计数（truncated 时为下界），语义模式是 top-K 选择数；缺少 `total_scope`/`has_more`/cursor | `db.py:2608-2630`；`search_semantic.py:507-529`；Web `search.ts:80-103`；Android `SearchModels.kt` | 保留旧字段，新增 `total_scope`（exact/candidate_selected/lower_bound）与 `has_more`；UI 按 `truncated` 显示“结果可能不完整/至少 N 条”；后续 WP8 再评估 cursor/keyset，不破坏现有 page |
| P1-4 | Web 通知轮询失败无退避、无 abort；60s 持续请求；job 轮询也需同样治理 | `AppNav.vue:67-114` | 统一 `usePolling`：失败指数退避上限、恢复后重置、hidden/STOPPED 暂停、卸载 abort/clear、单飞防重叠 |
| P1-5 | Android 日志记录 `msg`/异常 message/API base URL，可能泄露查询词、内部地址或服务端错误细节 | `ApiCall.kt:36,46,50,55` | 只记录 HTTP 状态/业务码/错误类别/截断脱敏消息；URL 只留 host；禁止记录请求体/响应体/Authorization；补日志脱敏测试或 lint 规则 |
| P1-6 | Android `ApiEnvelope` 成功要求 `data != null`，对合法 `data:null`/204 不兼容 | `ApiCall.kt:33-43` | 以 HTTP 2xx + code==0 判成功，`data` 可空；调用方按 T? 处理；补 204/空 data 测试 |
| P1-7 | Web token 存 localStorage 明文；Android token 存 SharedPreferences 明文 | `auth.ts`；`Prefs.kt:10-23` | 记录风险与缓解（CSP、XSS 审计、短期 token/可撤销、Android 后续 Keystore 加密）；不把 token 写日志/URL；补检查 |
| P1-8 | 429 响应缺少 `Retry-After`（`too_many_jobs`、登录限速） | `main.py:634,1996-2005` | 统一 429 也返回 `Retry-After` 或 `error.meta.retry_after_seconds`；客户端按头/字段取较大者 |
| P1-9 | 清单/作业写请求无幂等键；`POST /v1/jobs` 依赖相同 payload 去重复用，但无客户端请求 ID；`resume` 非幂等且失败无明确恢复提示 | `main.py:1988-2045`；`jobs.py:230-260`；Web `article.ts:108-118` | 引入 `Idempotency-Key`（或等价 request_id）与服务端 24h 去重；客户端 409 时展示状态而不是重放；清单 `force=false` 已幂等，`force=true` 需明确「重新生成中」防重复 |
| P1-10 | 后端 jobs 列表/详情无 operator 校验；OpenAPI 无 job schema/示例与 securitySchemes | `main.py:2008-2028`；`wire.py:180-275`；本地 openapi | GET `/v1/jobs*` 加 `_require_operator` 或 owner 过滤；为 `/v1/jobs`、错误响应补响应模型/Pydantic schema 示例；无敏感字段 |
| P1-11 | Android lint 368 warnings（271 HardcodedText、44 SetTextI18n、30 GradleDependency 等），虽 0 error 但会淹没新告警；无 instrumentation Test | lint 报告 2026-12-30；无 `androidTest` | 清理或基线化已验证 warning，升级依赖评估；CI 保持 error 门禁并跟踪 warning；新增 `androidTest` 最小 smoke |
| P1-12 | `HomeView` 匿名访问文案/登录引导相关测试存在但首页无请求竞态守卫；`ProfileView` 覆盖率 0、`AdminView` 67.6 | coverage 输出；HomeView 6 个测试 | 增加 Home 竞态/自动刷新/卸载测试；为 P1 页面补基础交互测试使全局覆盖率门禁恢复绿色（或经负责人批准独立 P1 门禁，不得排除核心 P0） |

## 4. 测试基线实跑证据

### 4.1 Web

命令（清代理后）：

```powershell
cd E:\insight-web
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
npm.cmd run test
npm.cmd run test:coverage
```

- `npm.cmd run test`：**25 test files / 293 tests passed**，exit 0，12.24s。
- `npm.cmd run test:coverage`：**293 passed，但 exit 1（阈值失败）**：
  - 总：语句 76.01%、分支 74.47%、函数 72.09%、行 78.33%；阈值要求 80/75/80/80。
  - 分模块：`api` 行 94.64%（`http.ts` 行 86.81%、分支 77.64%、函数 77.27%）；`stores/auth.ts` 行 93.47%、分支 71.02%；`views` 行 71.29%（其中 `SearchView` 76.60%、`LoginView` 88.11%、`HomeView` 95.41%、`CategoryView` 98.14%、`ArticleView` 94.24%、`ProfileView` 0%、`AdminView` 67.60%）；`components` 97.19%（`AppNav` 95.71% 但分支 78.94%）；`router` 81.25%（函数 61.53%）；`composables/useNarrowViewport` 82.14%（分支 57.14%）；`utils/password.ts` 0%；`utils` 汇总 96.63%。
- 基线结论：既有 Vitest 单测质量尚可，但 **验收门禁当前红色**；`npm run test` 通过不能替代 `npm run test:coverage` 与 E2E。

### 4.2 Android

命令（清代理后）：

```powershell
cd E:\androidapp
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
.\gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon
.\gradlew.bat :app:testDebugUnitTest --rerun-tasks --no-daemon
```

- 首条命令 `BUILD SUCCESSFUL in 20s`（多数任务 UP-TO-DATE，lintRelease 执行）；为核对真实执行，第二条 `--rerun-tasks` 重跑，`BUILD SUCCESSFUL in 1m 16s`，26 tasks executed。
- JUnit XML 汇总：**10 个测试类 / 64 tests / 0 failures / 0 errors / 0 skipped**：AppVocab 4、ValueModelSerialization 4、ApiServiceValueQuery 2、AuthInterceptor 7、SearchQuery 3、AdminWriteRules 14、ArticlePayloadValue 4、CategoryFilter 8、PasswordRules 5、Formats 13。
- lint-release.xml：**368 issues，全部 severity=Warning，0 Error**；主要 issue：HardcodedText 271、SetTextI18n 44、GradleDependency 30、Overdraw 10。
- 现有 APK 产物（`app/build/outputs/apk/debug/app-debug.apk` 9.9MB、`release/app-release.apk` 3.0MB）为审计前（2026-12-30 09:32/10:09）构建，**本次未发布、未重新打包 APK**。

## 5. 统一契约建议（Web / Android / 后端共享）

> 以下为规范性建议；本轮只读审计未实施。目标：不破坏当前 Web/Android 已实现的 `{code,msg,data,meta}`，同时让旧 `{error:{code,message,details}}` 和 WP4 增量字段可被一致解析。

### 5.1 成功与错误信封

**成功（2xx）保持现状并补齐 meta 语义：**

```json
{
  "code": 0,
  "msg": "ok",
  "data": {},
  "meta": {
    "request_id": "req_...",
    "total": 100, "limit": 20, "offset": 0,
    "undated_excluded": 0, "total_scope": "exact", "has_more": true
  }
}
```

- `/v1/articles`：`meta` 保持 `total/limit/offset/sort/undated_excluded`；新增可选 `total_scope:"exact"`、`has_more`（不改变旧键）。
- `/v1/search`：保留 `total/count/truncated/undated_excluded/sort/mode/matched_tags/terms/groups`；新增可选 `total_scope`：`exact`（未截断且 total 为全库命中）|`candidate`（候选集/每类 top-K 截断，total 仅代表本次候选内）|`lower_bound`（明确下界）；`has_more = count < total || truncated`。**统一“truncated 表示结果集不完整/可能大于 total”这一语义**；关键词与语义两条路径使用同一口径；UI 在 `truncated=true` 或 `total_scope!=exact` 时不得显示无限定的“共 N 条”。
- 分页：v1 继续 `limit/offset`；深分页/搜索游标作为可选 `next_cursor` 增量出现，客户端无 cursor 时回退现有分页；排序必须有稳定 tie-breaker（`article_id`）并在契约测试断言跨页无重复/遗漏。

**错误（4xx/5xx，保留 HTTP 状态）：**

```json
{
  "code": 40402,
  "msg": "该文章没有申报准备清单",
  "data": null,
  "details": null,
  "error": {
    "code": "checklist_not_found",
    "status": 404,
    "message": "该文章没有申报准备清单",
    "retryable": false,
    "details": null
  },
  "meta": { "request_id": "req_..." }
}
```

- **兼容层**：顶层 `code` 保持整数（当前 wire 映射）、`msg` 保持可读消息、`data` 恒 null、422 继续带顶层 `details`；新增 `error` 为机器可读稳定字符串码 + status + message + details + retryable；新增 `meta.request_id`（服务端生成、不返回堆栈/内部路径/SQL）。Wire 中间件在生成时同时写入 `error` 与现有字段，即可向后兼容。
- 对旧格式的解析优先级：`HTTP status` 永远保留 > `body.error` 对象（若存在） > 顶层 `code/msg/data/details` > 文本/默认消息；**任何解析失败都不得丢失 HTTP 状态与至少一条消息**。如果上游仍是原始 `{error:{code:string,message,details}}}`（中间件之外/旧版），客户端也按上述规则解析。
- 业务码建议（在现有 `wire.py:29-61` 基础上增补，不改已有）：`article_not_found=40401`、`checklist_not_found=40402`、`job_not_found=40403`、`checklist_not_applicable=40902`、`job_not_resumable=40903`、`too_many_jobs=42901`、`validation_error=42201`、`upstream_error=50201`、`llm_paused=50302`。HTTP 401 强制 `WWW-Authenticate: Bearer`，403/404/409/422/429/5xx 各自保留状态。
- `Retry-After`：429/503 一律返回 RFC 7231 秒数（或 HTTP-date）；同时可在 `error.meta.retry_after_seconds`/`retry_after_at` 提供；客户端优先头，其次 body 字段，最后本地退避；不得把服务端 `Retry-After` 当无限等待（上限由客户端配置，建议 30–60s）。
- 映射表（客户端分支）：401→清会话（仅当前 token/epoch）并跳登录；403→无权限；404→按 `error.code` 区分资源不存在/无清单/作业不存在；409→按 code 区分锁/不适用/不可恢复；422→字段错误（details 可读展示，不自动重试）；429/503→显示等待秒数并退避；500/502/504→有限重试；网络/超时→可重试读、不自动重试写。
- **OpenAPI**：为 `/v1/jobs` 等响应补 Pydantic/response_model 或至少 `examples`/`schema`（不再全部 `data:{}`）；`ApiError` 加 `error` 子对象；增加 `securitySchemes` 声明 Bearer 与 `X-API-Key`。

### 5.2 Job 状态与进度（衔接 WP4 §9.1）

- **v1 旧状态不变**：`status ∈ {queued,running,succeeded,failed}`；旧客户端继续以 `status in {succeeded,failed}` 为终态。WP4 附加字段全部可空/默认：`analysis_run_id, run_uid, heartbeat_at, progress{total,succeeded,running,queued,retryable,failed,skipped,percent,by_stage}, attempts{max_attempts,max_retry_count,total_retries,provider_attempts,budget_deferrals,by_category}, retry_after_at, retry_after_seconds, partial, degraded, error_category`。旧 job 无阶段时 `progress=null`、计数 0、`partial/degraded=false`。
- **部分成功/降级**：`status=succeeded` 且 `partial=true` 表示部分目标失败但主流程完成；`degraded=true` 表示阶段降级/embedding 未完成。**UI 不得把 partial/degraded 显示为完全成功**：分别显示「部分完成（成功 X / 失败 Y）」与「已降级完成（功能受限）」并给出查看详情/重试入口。`status=failed` 时 `error` 为脱敏短句，`error_category` 机器分类；`status=queued` + `retry_after_at`（预算/熔断/容量延迟）显示「排队等待重试，预计 HH:mm 后可继续」，不是失败。
- **取消**（需要后端支持时）：建议新增 `POST /v1/jobs/{id}/cancel`（operator），返回 202 + job；终态返回 409 `job_not_resumable`。v1 兼容策略：不新增 `status` 字符串，增加 `cancel_requested_at`/`terminal_reason`（`budget_deferred` 等）或仅在客户端标记「已请求取消」；服务端只能在阶段边界协作取消，不能中止已发出的 LLM 请求。**后端未实现取消前，客户端只提供「停止刷新/停止轮询」，不得伪造 cancelled 状态**；停止后保留 job_id 可回查。取消后不得自动重提，需用户显式再次提交。
- **提交**：`POST /v1/jobs` 202 只代表已接收；客户端 UI 必须立即显示 queued，不得弹“分析完成”，不得因 HTTP 202 当作终态。相同 payload 未完成会复用同一 job（`db.py:998-1006`）：重复点击必须做单飞 + 禁用按钮；若后端返回同一 id，客户端按幂等结果处理，不生成重复 job。
- **轮询/退避状态机（Web/Android 共用语义，各自实现）**：
  - 起始间隔 1s；每次无状态变化 ×1.5（封顶 15s）；状态阶段变化（queued→running、stage 变化、attempt 增加）重置为 1s；`retry_after_seconds`/`retry_after_at` 给出时下一次等待至少其值（封顶 60s）；`Retry-After` 头同等生效。
  - 单飞：同一 job 同时最多 1 个在途请求（AbortController/协程取消 + in-flight 标志）；不可叠加重叠轮询。
  - 前后台：Web `document.hidden` 时暂停；`visibilitychange` 可见立即补一次；Android `repeatOnLifecycle(STARTED)`/`ProcessLifecycle` 暂停在 STOPPED、回前台立即拉取；后台不频繁轮询。
  - 卸载/离开：`onBeforeUnmount`/`onDestroy`/路由切换取消在途请求、清理定时器、移除 visibility 监听；取消不弹错误 toast；迟到响应不得写状态。
  - 网络错误：轮询请求本身按 1s→2s→4s→8s→16s→30s（±20% jitter，封顶 30s）退避；连续 5 次失败停在「连接中断，保留任务 ID，手动重试」而不是继续快速打点；恢复后回到 1s。
  - 停止条件：`status in {succeeded,failed}`（或后端未来扩展的 terminal + `cancel_requested` 确认）；404 作业过期 → 停止并提示；401 → 停止并走会话失效；403 → 停止提示无权限；超过客户端总等待时长（建议 30 分钟，可配置）→ 停止自动轮询，提示「任务仍在后台运行，稍后回来看」并保留手动刷新，不把 job 判失败。
  - GET 普通接口重试：只对幂等 GET/HEAD 自动重试，最多 2 次，退避 `min(30s, 500ms * 2^attempt)` × (0.8–1.2) jitter，取 `max(backoff, Retry-After)`；429/503 遵守 Retry-After；401/403/404/409/422 不自动重试；POST/PUT/PATCH/DELETE 默认不自动重试（清单 `force=false` 可按幂等接口显式允许，须有 Idempotency-Key）；超时/断网时写操作提示「结果未知，请先查询确认」而非直接重放。
  - 超时：普通请求保持 10s（可按端点 15s）；清单 POST 保持 Web 90s / Android 120s，均大于后端 60s；作业轮询 GET 用 10s；超时映射为可重试网络错误而不是业务失败。
- **弱网/离线**：全局 loading 保留但取消后计数必须归还；乐观更新（收藏、通知已读）失败时回滚或标注不确定；页面进入离线/恢复时重试当前只读数据；对 429/503 展示剩余等待时间（可用本地单调时钟，不用仅依赖服务端时钟）。

### 5.3 跨用户隔离与隐私

- 软清除（logout/401/改密/切换账号）时清理所有用户作用域本地数据：token/user、搜索历史（或改为按 `user_id` 命名空间存储）、未读通知/角标、当前用户偏好镜像、暂存收藏/历史；服务端 `/v1/me/*` 已按 user_id 隔离（`main.py` auth 中间件、accounts），客户端不得用设备级缓存串号。
- 建议 Web 搜索历史 key 改为 `insight-web.search.history.<userId>` 并在 `clearSession()`/切换用户时删除旧 key；Android 同样按用户 id 或会话代数隔离，`AuthRepository.clearSession()`/`invalidateSession` 时清理搜索历史，显式 logout 已清理路径保留。
- 后端 `/v1/jobs` 列表/详情加 `_require_operator` 或 owner 过滤，不向普通用户暴露 job payload/result/error；`/v1/runs` 同样复核权限（WP2 已报告 `/v1/runs` 泄露风险）。
- token/API key 永不进 URL、日志、分析埋点；Android `ApiCall` 日志脱敏 URL/查询串；Web 不新增 console 输出；测试断言 localStorage/logcat/URL 不含 token。

### 5.4 共享契约 fixture（建议落地位置）

- 新增一份跨端共享的 JSON fixtures（示例，非本轮写入）：`docs/contract/v1-fixtures/` 或各仓 `contract/fixtures/`（需 lead 定唯一源，避免复制漂移）：`articles-list.json`、`search-keyword-truncated.json`、`search-semantic-truncated.json`、`article-detail.json`、`error-401.json`、`error-403.json`、`error-404-article.json`、`error-404-checklist.json`、`error-409-lock.json`、`error-409-not-applicable.json`、`error-422-details.json`、`error-429-retry-after.json`、`error-503-retry-after.json`、`jobs-queued.json`、`jobs-running-progress.json`、`jobs-succeeded-partial.json`、`jobs-succeeded-degraded.json`、`jobs-failed.json`、`jobs-budget-deferred.json`（可选 `jobs-cancelled.json`）。
- Web Vitest 与 Android JVM 各写一个 fixture 消费测试：同一 fixture 断言解析出的 status/business code/message/details/retryAfter/progress/partial/degraded 一致；E2E 用同一 fixture 驱动 Playwright route mock；后端以 pytest 断言真实响应与 fixture 结构兼容（只增字段不破旧键）。

## 6. Web P0 自动化清单（96 条）与核心模块覆盖率映射

### 6.1 核心模块覆盖率（当前 VS 目标）

> 规范只写“核心模块覆盖率 ≥90%”；本报告建议按 **逐文件行覆盖 ≥90%** 作为硬门槛，并叠加函数 ≥85%、分支 ≥80%、语句 ≥90%（如规范口径不同由 lead 确认）。当前数据来自 2026-12-30 实测 `npm run test:coverage`（行/分支/函数/语句）。

| 核心模块（P0） | 当前行/分支/函数/语句 | 目标 | 主要缺口与补测方向 |
|---|---|---|---|
| `src/api/http.ts` | **86.81 / 77.64 / 77.27 / 84.15** | ≥90/80/85/90 | 枚举状态码映射、旧 error 形状、details、Retry-After、退避中 abort、非信封/204/非 JSON、401 事件只触发一次、loading 计数并发 |
| `src/stores/auth.ts` | 93.47 / **71.02** / 93.75 / 89.24 | ≥90/80/85/90 | 分支补齐：锁定计时器边界、persist 失败单边清理、logout 后端失败、迟到 refresh、账号切换清理 |
| `src/router/index.ts` | **81.25** / 93.54 / **61.53** / 81.25 | ≥90/80/85/90 | 未登录/角色/临时密码/已登录访问 login 的全部分支与动态重定向 |
| `src/views/LoginView.vue` | **88.11** / 83.16 / 84.00 / 85.71 | ≥90/80/85/90 | 网络异常、423 服务端时间、切换入口、双重提交、redirect 边界 |
| `src/views/HomeView.vue` | 95.41 / 82.05 / 87.87 / 93.60 | ≥90/80/85/90 | 已过行门槛；补并发刷新/竞态/卸载/空数据/全失败 |
| `src/views/CategoryView.vue` | 98.14 / 90.62 / 100 / 94.98 | ≥90/80/85/90 | 当前已过（保持）；补 abort/新错误形状 |
| `src/views/SearchView.vue` | **76.60** / 78.86 / **63.79** / 74.29 | ≥90/80/85/90 | 最大缺口：检索成功/失败/空、浏览模式、各类筛选应用/清除、历史、建议、分页收敛、全屏交互 |
| `src/views/ArticleView.vue` | 94.24 / 83.45 / 87.50 / 90.38 | ≥90/80/85/90 | 行已过；补 404 业务码、abort、清单错误态、下载/弹窗边界 |
| `src/components/*`（AppNav 等） | 汇总 97.19 / 82.65 / 94.80 / 92.24；`AppNav` 分支 **78.94** | ≥90/80/85/90 | AppNav 通知轮询失败/隐藏/账号切换/Esc 焦点；其余组件已过 |
| `src/composables/*` | 行 84.84 / 分支 **57.14** / 函数 88.88；`useLatestRequest` 100 | 各文件≥90/80 | `useNarrowViewport` 分支与监听清理；新增 `useJobPolling` 后必须 ≥90 |
| `src/utils/*`（P0 工具） | 汇总 96.63 / 94.95 / 91.66 / 96；`password.ts` **0%** | 各文件≥90/80 | format/dateRange/relevance/storage/ime 已高；补 `password.ts`（或注为 P1 但不要留 0%） |
| P1 页面 `ProfileView` / `AdminView` | **0%** / **67.60%** | 全局门槛恢复绿色 | 不纳入 P0 核心 ≥90 门槛，但必须补测试使 `npm run test:coverage` 全局 80/75/80/80 通过（不得把 P0 排除出 include） |

**核心模块结论**：当前仅 `HomeView`、`CategoryView`、`ArticleView`、`components` 汇总、`utils` 汇总达到行 ≥90；`http.ts`、`auth.ts`（分支）、`router`、`LoginView`、`SearchView`、`composables`、`AppNav`（分支）未达标；P1 页面导致全局阈值失败。需要新增约 80–120 个 Vitest 用例才能稳定达到核心文件 ≥90% 且全局阈值通过（具体数量以 `vitest --coverage` 实测迭代为准，不以总行覆盖率替代逐文件映射）。

### 6.2 P0 E2E 清单（96 条，全部待新增 Playwright 自动化）

> 说明：以下 96 条均为 **P0 浏览器 E2E 目标**（真实 Chromium/Edge + 可控 mock 后端 fixture，禁止访问真实生产/LLM）；现有 Vitest 只能作为逻辑锚点，不能替代 E2E。每条都应带需求 ID（对应 SPEC-12/25 用例编号）、前置、数据、步骤、预期、优先级、类型（正常/边界/异常/弱网/安全）。

| ID | 场景与预期 | 现有单测锚点（Vitest） |
|---|---|---|
| A01 | 普通用户登录成功：提交正确凭据→保存会话、跳转 redirect 或首页，导航显示登录态 | `loginView.spec.ts`、`auth.spec.ts` |
| A02 | 登录空账号/空密码：表单校验提示、不发请求、不进入 loading | `auth.spec.ts`（空参数） |
| A03 | 登录密码错误 401：展示后端消息、失败次数+1、未满 5 次不锁定 | `loginView.spec.ts`、`auth.spec.ts` |
| A04 | 连续 5 次失败：锁定 15 分钟，提交禁用/倒计时显示，期间不发登录请求 | `auth.spec.ts`、`loginView.spec.ts` |
| A05 | 服务端 423 锁定：使用服务端解锁时刻与本地较晚者，倒计时正确 | `auth.spec.ts`（423 文案/时刻） |
| A06 | 登录网络异常/超时：归类网络错误、不消耗失败次数、可重试 | `auth.spec.ts`（网络异常） |
| A07 | 临时密码账号登录：强制进入改密页，其他路由被守卫拦截 | `loginView.spec.ts`、`routerGuard.spec.ts` |
| A08 | 管理员入口：管理员成功进控制台；普通用户被清会话提示；管理员从普通入口登录被引导 | `loginView.spec.ts` |
| A09 | redirect 安全：站外/协议相对/未知 redirect 回退站内默认；站内路径保留 | `loginView.spec.ts` |
| A10 | 登录防重复提交：连续点击/Enter+点击只发一次请求，按钮 loading 禁用 | `loginView.spec.ts`（validate 双提交） |
| A11 | 退出登录：清 token/user/用户态数据并回登录页；浏览器后退不能进入受保护页 | `auth.spec.ts` |
| A12 | 任意业务请求 401：广播一次、清会话、跳登录并带当前 redirect；不产生跳转循环 | `http.spec.ts`、`auth.spec.ts` |
| A13 | 旧 token 迟到 401：用户已重新登录/换号时不清新会话 | `auth.spec.ts` |
| A14 | 账号 A→B 隔离：退出/切换后搜索历史、收藏/历史/通知/偏好视图不显示 A 的数据 | **现状缺口，新增**；`components.spec.ts` 账号切换部分覆盖通知 |
| B01 | 侧栏导航：普通用户 4 项、管理员 5 项，当前路由高亮正确 | `components.spec.ts` |
| B02 | 路由段边界：`/searchfoo` 不点亮检索；`/search` 点亮并 `aria-current=page` | `components.spec.ts` |
| B03 | 键盘跳转：首 Tab 出现 skip-link，Enter 焦点落到 `main-content` | `components.spec.ts`（无障碍） |
| B04 | 全局搜索：输入关键词 Enter 跳转 `/search?q=...`；IME composition Enter 不提前提交 | `components.spec.ts` |
| B05 | 通知铃铛：显示未读数，点击加载列表、未读数来自 meta | `components.spec.ts`、`notificationsApi.spec.ts` |
| B06 | 通知轮询生命周期：60s 定时、hidden 跳过、回前台立即刷新、卸载清定时器/监听 | `components.spec.ts`（需补卸载/hidden） |
| B07 | 点击未读通知：先乐观已读并跳详情，不等待标记接口；失败保留跳转 | `components.spec.ts` |
| B08 | 全部已读：角标归零、列表全部已读、迟到的轮询不冲回角标 | `components.spec.ts` |
| B09 | 通知请求竞态：先发后到旧响应不覆盖新请求/切换账号 | `components.spec.ts` |
| B10 | 铃铛交互可访问性：按钮 aria-expanded、Esc/外部点击关闭并归还焦点 | `components.spec.ts` |
| B11 | 响应式：窄视口（<768/≤移动断点）导航折叠/抽屉、筛选区不横向溢出、可键盘操作 | `useNarrowViewport.spec.ts`（逻辑）+ **E2E 视口新增** |
| B12 | 全局 loading 进度条：并发请求计数正确、完成归零、卸载移除监听不报错 | `http.spec.ts`（部分） |
| C01 | 首页首次加载：显示骨架/占位后渲染 5 个数据块，卡片数值非错误 0 | `homeView.spec.ts` |
| C02 | 首页统计口径：今日新增取最新 100 篇当日；近 7 天含今天；空表显示占位/空态 | `homeView.spec.ts` |
| C03 | 高价值统计优先 `value_band=high`，缺失回退显示分 ≥80；边界分数一致 | `homeView.spec.ts`、`relevance.spec.ts` |
| C04 | 待办卡片：总数来自 meta.total、明细只展示 Top5、链接到项目申报分类 | `homeView.spec.ts` |
| C05 | 推荐 Top10：请求 limit=10；个性化/匿名文案与 personalized 标志一致 | `homeView.spec.ts`、`dashboard.spec.ts` |
| C06 | 分块降级：仅推荐失败时其余块正常、错误提示含失败块名、失败块数值占位而非 0 | `homeView.spec.ts` |
| C07 | 全部接口失败：显示错误、不刷新“数据更新于”、可重试/自动重试 | `homeView.spec.ts`（部分） |
| C08 | 5 分钟自动刷新：假时钟推进触发刷新、卸载后不再请求 | `homeView.spec.ts` 未覆盖定时器，新增 |
| C09 | 首页并发/竞态：旧慢响应晚于新响应不覆盖新数据，刷新不重叠 | **现状缺口，新增** |
| C10 | 首页空数据：各块空态/引导可读、无 JS 异常 | `homeView.spec.ts`（部分） |
| D01 | 分类页默认：全部大类、`published_desc`、每页 10、offset=0 | `category.spec.ts` |
| D02 | 四个 Tab 文案/顺序与查询参数（政策类等）正确；再点全部不带 category | `category.spec.ts` |
| D03 | 二级大类 chip 直达人才申报，四个 Tab 均不高亮；点 Tab 同步 chip | `category.spec.ts` |
| D04 | 发布单位多选：多值重复参数、再点取消、不影响其它筛选 | `category.spec.ts` |
| D05 | 行业单选：选中/取消正确映射 industry 参数 | `category.spec.ts` |
| D06 | 时间范围：近 7/30 天含今天、自定义起止、清空为 null、跨月/跨年回退 | `dateRange.spec.ts`、`category.spec.ts` |
| D07 | 起止倒置：不发请求、显示错误、不叠加空结果/分页 | `category.spec.ts` |
| D08 | 排序：四种排序映射后端 sort；旧 `relevance_desc/relevance_score_desc` 归一化价值分 | `category.spec.ts` |
| D09 | 分页：默认 10、切 20/50 回第 1 页并改 offset；页码越界自动回末页并重取 | `category.spec.ts` |
| D10 | URL 状态：筛选/排序/分页写 URL；带参直达、刷新、前进后退还原且不重复请求 | `category.spec.ts` |
| D11 | 空结果：空态 + 「重置筛选」可恢复默认并重新请求 | `category.spec.ts` |
| D12 | 加载失败/迟到响应：错误态+重试；旧响应不覆盖新筛选；重试成功后恢复 | `category.spec.ts` |
| E01 | 搜索初始：无关键词不发请求，显示引导/热词/历史；历史仅字符串数组、截断 10 条 | `searchView.spec.ts`（部分） |
| E02 | 关键词检索成功：参数 `q/per_category=100/include_body=false`，渲染 groups/cards/状态行 | `apiParams.spec.ts`、`searchView.spec.ts` |
| E03 | 空白/纯空格关键词：不发送请求或提交后被拦截，不产生空查询 422 | 新增 E2E |
| E04 | 关键词清除/超长输入：清空后退出检索态、清 high 标志、非法长度输入不提交 | `searchView.spec.ts`（S16） |
| E05 | 建议下拉：历史+热词前缀最多 8 条；↑↓/Enter/Esc/Tab 键盘可达；IME 确认不误提交 | `searchView.spec.ts`、`ime.spec.ts` |
| E06 | 搜索历史：最多 10 条去重提升、持久化、清空历史后建议消失 | 新增 E2E |
| E07 | 搜索历史隔离：用户 A 的搜索词在 B 登录后不可见（或按 user 命名空间隔离） | **现状缺口，新增** |
| E08 | 分类多选：重复 `category` 参数、多选生效、结果分组与筛选一致 | `apiParams.spec.ts`、`searchView.spec.ts` |
| E09 | 浏览模式：无关键词+单选大类走 `/v1/articles?category=` 服务端分页，排序降级最新 | `searchView.spec.ts` |
| E10 | 浏览模式多选大类：收敛为第一个并显示提示，URL 与摘要一致 | `searchView.spec.ts`（部分） |
| E11 | 发布单位多选 + 行业单选：参数正确、空来源不传、不影响关键词/浏览其他条件 | `apiParams.spec.ts` |
| E12 | 时间筛选：全部/7d/30d/custom 参数；倒置区间不发请求且不显示分页器 | `searchView.spec.ts` |
| E13 | 仅看高价值：传 `value_band=high` 不再传 min_relevance；无关键词时禁用并清 URL high | `searchView.spec.ts`、`apiParams.spec.ts` |
| E14 | 排序：relevance/published_desc/published_asc 映射；浏览模式隐藏/降级相关度排序 | `apiParams.spec.ts`、`searchView.spec.ts` |
| E15 | 分组结果：组内顺序不重排、`count` 为候选命中数、`total`/实际返回数/分页口径说明 | `searchView.spec.ts` |
| E16 | 截断与无日期：`truncated` 提示结果可能不完整、`undated_excluded` 说明未计入条数 | `searchView.spec.ts`（N12） |
| E17 | 分页与深链：每页 10/20/50、`?high=1&page=2` 直达停第 2 页、越界回末页 | `searchView.spec.ts` |
| E18 | 空结果/错误/竞态：空态、错误可重试、旧响应不覆盖新检索、清除后不残留旧卡片 | `searchView.spec.ts`（需补错误清理/abort） |
| F01 | 详情首次加载：骨架→标题/来源/时间/分类/价值徽标/正文；请求 id 做 URL 编码 | `articleView.spec.ts`、`apiModules.spec.ts` |
| F02 | 文章不存在 40401：错误态、重试按钮、返回入口；不渲染空白正文 | `articleView.spec.ts`（部分） |
| F03 | 头部信息：标题、来源中文名、发布时间墙钟/UTC 回退、分类、价值分正确展示 | `articleView.spec.ts`、`format.spec.ts` |
| F04 | 价值口径：`value_band` 优先，high 才展示 AI 摘要；低价值不展示摘要但关键信息仍展示 | `articleView.spec.ts`、`relevance.spec.ts` |
| F05 | 关键信息：按分类字段模板展示；无抽取结果逐项「未提取到」；有值/核验状态正确 | `articleView.spec.ts` |
| F06 | 长字段：摘要截断且完整值在 title；不横向溢出 | `articleView.spec.ts` |
| F07 | 正文渲染：优先 `body_html`、生成目录锚点；TOC 点击/滚动定位可用 | `articleView.spec.ts` |
| F08 | 正文回退与安全：无 `body_html` 用 MarkdownIt 转义 HTML，脚本/事件属性不执行 | `articleView.spec.ts`（XSS） |
| F09 | 标签展示：词表中文名、未知标签退 id、置信度展示；词表失败不影响正文 | `articleView.spec.ts`、`apiModules.spec.ts` |
| F10 | 相关公告：同分类 limit=6 排除自身取 5；无分类不请求；失败静默不渲染 | `articleView.spec.ts` |
| F11 | 收藏：初始 `is_favorite`、点击 POST/DELETE、成功更新状态、快速重复点击防抖 | `articleView.spec.ts` |
| F12 | 收藏失败：内联错误提示、失败不错误翻转收藏态、再次点击可重试 | `articleView.spec.ts`（需补失败） |
| F13 | 清单适用性：仅项目申报请求 GET；非项目/不适用不请求且不显示区块 | `articleView.spec.ts` |
| F14 | 清单 404：仅 `checklist_not_found` 视为无清单空态；文章不存在/其他 404 按错误展示 | `articleView.spec.ts`（需按业务码补） |
| F15 | 清单生成/重新生成：管理员按钮、`force=false/true`、普通用户只读；空清单可重新生成 | `articleView.spec.ts`、`apiModules.spec.ts` |
| F16 | 清单生成防重：连点只发一次；生成中切换文章丢弃旧响应；迟到的初始 GET 404 不清新清单 | `articleView.spec.ts` |
| F17 | 清单生成失败：卡片内联错误、页面与正文不回退、可再次操作；409/503 消息可读 | `articleView.spec.ts` |
| F18 | 清单弹窗/下载：弹窗展示条目/basis/未核验提示；下载 Blob txt 含标题/来源/URL/条目 | `articleView.spec.ts` |
| G01 | 成功信封：`{code:0,data,meta}` 正确解包、meta 分页字段映射、204/空响应不崩 | `http.spec.ts` |
| G02 | 业务失败：HTTP 200 但 `code!=0` 抛错且保留业务码/消息 | `http.spec.ts` |
| G03 | 双形状错误解析：`{code,msg,data:null,details}` 与旧 `{error:{code,message,details}}` 都保留 HTTP 状态+消息+机器码 | **新增**（当前 Web 仅支持前者） |
| G04 | 422 参数校验：`details` 展示字段级错误，不自动重试；表单可修正后重交 | **新增**（当前丢弃 details） |
| G05 | 401/403：401 不重试并触发一次会话失效；403 不重试且提示无权限、不误清会话 | `http.spec.ts` |
| G06 | 404 业务码区分：文章 40401 vs 清单 40402 vs 作业 404；页面动作不同（错误重试/空清单/停止轮询） | **新增**（当前仅按 status） |
| G07 | 409 区分：清单锁 40901/不适用 40902/作业不可恢复 40903，分别给等待/禁用/返回，而非只显示同一句 | **新增** |
| G08 | 429/503 + Retry-After：GET 等待头指定时间后重试（不超过上限）；界面显示等待秒数；429 不立即重打 | **新增**（当前固定 300ms） |
| G09 | 断网/超时/恢复：离线提示、GET 有限重试带 jitter、POST 不自动重放、恢复后手动重试成功、无无限 loading | `http.spec.ts`（部分） |
| G10 | 提交异步 job：202 显示「已排队」而非完成；重复点击单飞/复用同 id；不自动重复提交 | **新增**（当前无 job） |
| G11 | job 轮询：queued→running→succeeded/failed；progress/attempt/partial/degraded 展示；hidden 暂停、回前台立即拉、卸载取消定时器与在途请求 | **新增** |
| G12 | 取消/停止与跨用户：无服务端取消时仅停止本地轮询并保留 job id；有取消时 202 后等终态；普通用户看不到他人/管理员 job 列表与详情 | **新增** |

计数：A 14 + B 12 + C 10 + D 12 + E 18 + F 18 + G 12 = **96 条 ≥ 80**。建议按模块拆为 `tests/e2e/p0-auth.spec.ts`、`p0-shell.spec.ts`、`p0-home.spec.ts`、`p0-category.spec.ts`、`p0-search.spec.ts`、`p0-article.spec.ts`、`p0-contract-resilience.spec.ts`，由 `npm run test:e2e` 统一执行；所有 API 均经 Playwright route 使用 §5.4 fixtures，不访问真实生产。

### 6.3 真实浏览器/响应式验收矩阵（SPEC-13）

- 浏览器：Chromium（最新稳定）、Edge（最新稳定）；若业务要求 Safari，追加 WebKit 并记录是否批准（当前规范只列 Chrome/Edge）。
- 桌面：Windows 10/11、macOS；分辨率 1440×900、1920×1080、2560×1440；缩放 100%/125%/150%；检查导航、筛选面板、表格/分页、弹窗、长标题/长字段不溢出。
- 移动真机：iOS Safari、Android Chrome、HarmonyOS 浏览器（真机，不以模拟器替代；至少各 1 台，记录型号/OS/浏览器版本）。检查侧栏、搜索、筛选、详情正文、清单弹窗/下载、触摸滚动、软键盘。
- 断网/弱网：离线、慢 3G/高延迟、请求挂起（route delay）、429/503/500、单接口失败；验证错误提示、重试、取消、无 JSON 泄露、无死循环。
- 无障碍：键盘 Tab 顺序、skip-link、aria-live/status 状态文案、对比度、200% 缩放不丢失操作；建议接入 axe-core 自动扫描并在 E2E 断言无 serious/critical。

## 7. Android 测试与真机/模拟器验收方案

### 7.1 JVM 测试补强（P0，全部离线，不连真实后端）

建议新增/扩充（均放 `app/src/test/java/com/xmsb/app/...`，使用 JUnit4 + coroutines-test + OkHttp MockWebServer，不改成 Compose）：

1. `data/remote/ApiCallTest.kt`：成功信封（data 非空/空/204）、业务 `code!=0`、HTTP 401/403/404/409/422/429/503 的信封与旧 `{error:{code,message,details}}`、HTTP 错误 body 非 JSON、`details` 保留、`Retry-After` 头解析、`IOException`/超时映射、`CancellationException` 重抛、日志不输出 token/query（可注入 logger 断言）。
2. `data/model/JobModelsTest.kt`：旧 4 字段 job 解码；WP4 增量字段（progress/attempts/partial/degraded/retry_after_at/error_category）存在与缺失默认值；未知字段忽略（`ignoreUnknownKeys`）；可选 `cancelled` 兼容。
3. `data/repo/JobRepositoryTest.kt`（新增）：提交 202、重复 payload 返回同 id、GET 轮询、404 作业过期、resume 202/409。
4. `ui/job/JobPollingViewModelTest.kt`（新增）：初始 1s、×1.5 封顶 15s、Retry-After/retry_after_seconds/at 优先、单飞、hidden/STOPPED 暂停与回前台立即拉、终态停止、卸载/销毁取消、404/401/403 停止、连续网络错误 1/2/4/8/16/30s 上限+第 5 次手动重试、30 分钟总等待不判失败。
5. `ArticleViewModelChecklistTest.kt`：40402→无清单、40401→错误、40901 锁与 40902 不适用文案、生成双点防重、迟到响应、force 重新生成、普通用户无按钮逻辑。
6. `SearchViewModelTest.kt`：成功/失败清旧卡片、取消前序请求不触发旧回调、浏览模式分页越界、分块/空数据；`HomeViewModelTest.kt`：部分失败保留旧数据/`refreshedAt`、全失败、`inFlight`、5 分钟缓存。
7. `AuthRepositoryTest.kt` / `PrefsTest.kt`：登出/401/会话过期清理搜索历史与用户态数据；旧 epoch 401 不清新会话；`Prefs` 不变量（清会话不残留上一位用户数据）。
8. 保留并扩充现有 64 个测试（AuthInterceptor 7 个、AdminWriteRules 14 个等）；每个新测试断言“无网络副作用、无真实 token”。

### 7.2 仪器/UI 自动化（建议 P1，当前无 `androidTest`）

- 新增 `app/src/androidTest` 最小 smoke（`ActivityScenario` + Espresso + MockWebServer/Dispatchers）：登录成功/失败、首页分块降级、搜索失败重试、详情加载/404、清单 40402/409、job 页面（若 WP4 提供 UI）状态与进度、旋转/后台恢复、401 跳登录。
- 若不以 Compose 重写，不引入 Compose 测试依赖；沿用现有 ViewBinding + Espresso/UIAutomator。CI 无模拟器时仪器测试单独标记为需设备环境，不阻塞 JVM/lint 门禁，但真机验收前必须执行。

### 7.3 真机/模拟器验收矩阵与证据

- **现有证据**：`docs/16-里程碑验证记录.md:18,54,71` 仅记录一台 Android 模拟器（1080×2340、density 440、硬件键盘配置），且明确软键盘可见性需真机/关闭硬件键盘复测；无真机型号/OS/构建指纹记录。
- **建议设备矩阵**（至少执行并记录；真机不可用则标注阻塞，不以模拟器冒充真机）：
  - 真机：至少 1 台 Android 12–15（API 31/33/34/35）主流品牌机，另 1 台低版本或低内存机（若业务覆盖 minSdk 21–23，需旧系统/模拟器补测 HttpsOnlyInterceptor 路径）。
  - 模拟器：API 21/24/30/35 各 1 个（覆盖 minSdk 21 与 Android 13+ 通知权限/API 35 预测性返回）。
  - 网络：Wi-Fi、蜂窝（4G/5G）、离线、Wi-Fi↔蜂窝切换、高延迟 500ms/1500ms、丢包/断网恢复。
  - 形态：浅色/深色、字体 1.0/1.5、横竖屏、分屏/小窗（若支持）、进程被杀/重建。
- **核心链路验收步骤（每条记录实际结果与截图）**：
  1. 冷启动未登录→登录（正确/错误/锁定/网络失败）→会话恢复；临时密码强制改密；401 过期清会话回登录。
  2. 首页三频道加载、下拉刷新、分块失败、自动刷新 5 分钟、切 Tab/后台再回前台。
  3. 分类筛选/排序/分页/URL 不适用（原生）、空态/错误重试；搜索输入/建议/筛选/历史/分页/错误；收藏/历史/偏好保存。
  4. 详情正文/价值/关键信息/相关公告/收藏；清单查看/管理员生成/重新生成/失败提示；弱网下等待与重试。
  5. 若新增 job UI：提交 202→queued→running(progress)→partial/degraded/succeeded/failed；退到后台/杀进程再回前台恢复；Retry-After 等待；卸载页面停止轮询；取消/停止语义；预算暂停 queued 不显示失败。
  6. 账号 A→退出→账号 B：无 A 的搜索历史/通知/收藏/偏好残留；服务端 `/me/*` 数据隔离。
  7. 通知：前台未读角标 60s、后台 WorkManager 15min（可缩短测试）、权限拒绝/关闭推送/未登录不通知；通知点击跳详情。
  8. 安全：Release 包仅 HTTPS（明文/自签/重定向到 http 被拒）、Logcat 无 token/查询串/正文、`allowBackup=false`、临时密码不落盘/不截屏；debug 仅允许 `10.0.2.2/localhost` 明文。
- **证据采集命令模板**（运行前记录 UTC/本地时间、git SHA、APK SHA256；输出脱敏，不截正文/账号）：

```bash
adb shell getprop ro.product.model
adb shell getprop ro.build.version.release
adb shell getprop ro.build.version.sdk
adb shell getprop ro.build.fingerprint
adb shell wm size; adb shell wm density
adb shell dumpsys package com.xmsb.app | Select-String versionName  # 或 PowerShell 等价命令
adb logcat -d -s XmsbNet:* | Select-Object -Last 200
adb exec-out screencap -p > evidence-<case>-<device>.png
```

- 证据保存：建议放 `E:\news\docs\evidence\wp9\` 或 `E:\androidapp\docs\evidence\wp9\`（需 lead 指定唯一写域；文件名含日期/设备/OS/build/用例 ID；截图与日志必须脱敏，不含账号、token、正文）。**不发布 APK**；Release 验收使用本地构建或 CI 未签名产物，发布动作另行授权。

## 8. 最小改动清单与写域（建议）

> 本轮不实施；以下为后续实现的最小写域，按仓库隔离以避免并行冲突。若 WP4 尚未合入，先冻结 §5 契约与 fixtures，再动客户端。

### 8.1 后端 `E:\news-insight`（与 WP4 协调，避免重复写 `db.py`/`jobs.py`）

| 文件 | 最小改动 |
|---|---|
| `app/wire.py` | 错误信封增补 `error{code,status,message,retryable,details}` + `meta.request_id`（保留现有 `code/msg/data/details`）；429/503 统一 `Retry-After`；OpenAPI `ApiError`/`data` 示例、`securitySchemes` |
| `app/main.py` | `/v1/jobs` GET 列表/详情加 operator/owner 校验；429 `too_many_jobs`/登录限速补 `Retry-After`；jobs 响应示例补字段；任何取消端点需与 WP4 约定，不先造状态 |
| `app/jobs.py`/`app/db.py` | 若 WP4 已实现则只消费其字段；否则 WP9 不独立复制，等 WP4 落地 `progress/attempts/retry_after/partial/degraded/error_category`（WP4 写域） |
| `tests/test_wire.py`、`tests/test_api.py`、新增 `tests/test_contract_fixtures.py` | 错误双形状/业务码/Retry-After/OpenAPI/job 字段兼容与 fixture 对照 |

### 8.2 Web `E:\insight-web`

| 文件 | 最小改动 |
|---|---|
| `src/api/http.ts` | `HttpError` 增加 `businessCode/errorCode/details/retryAfter/requestId`；解析双形状错误且永不丢 HTTP 状态；读取 `Retry-After`；GET 指数退避+jitter 上限、尊重 Retry-After；POST 默认不重试 + 幂等键选项；取消/超时语义 |
| `src/api/article.ts`、`articles.ts`、`search.ts`、`account.ts`、`dashboard.ts`、`notifications.ts`、`admin.ts`、`auth.ts` 等 | 公开函数增加可选 `signal`/`options`；`getChecklist` 仅对 `checklist_not_found` 返回 null；解析 `total_scope/has_more` |
| 新增 `src/api/jobs.ts`、`src/composables/useJobPolling.ts` | job 提交/查询/取消（按后端能力）、统一轮询状态机（退避/Retry-After/hidden/卸载/单飞/总超时） |
| 新增 job 视图/组件（如 `src/views/JobsView.vue` 或 Admin 页签） | queued/running 进度/attempt/partial/degraded/retry-after/failed/cancelled 展示；只对终态显示成功；取消只显示已请求 |
| `src/stores/auth.ts`、`src/views/SearchView.vue` | 搜索历史按 user id 命名空间或 `clearSession` 清理；用户态缓存清理；视图接 `signal`/卸载 abort |
| `src/views/HomeView.vue`、`SearchView.vue`、`ArticleView.vue`、`CategoryView.vue`、`AdminView.vue` | AbortController/请求竞态与错误态清理；Home 防重入；`article` 清单按业务码/取消；通知轮询统一退避 |
| `tests/e2e/**`、`playwright.config.ts`、`package.json` | 新增 96 条 P0 E2E + fixture route mock + 浏览器矩阵脚本；新增 `test:e2e`、`test:contract` 脚本 |
| `tests/*.spec.ts`、`vitest.config.ts` | 补核心模块用例达到 ≥90% 逐文件门禁；增加 per-file thresholds；补 P1 页面使全局阈值通过 |

### 8.3 Android `E:\androidapp`

| 文件 | 最小改动 |
|---|---|
| `app/src/main/java/com/xmsb/app/data/remote/ApiCall.kt` | 双形状错误解析、保留 `details`/业务码/httpStatus/`Retry-After`；成功允许 data 空/204；日志脱敏；错误模型加 `retryAfterSeconds`/`errorCode` |
| `data/model/Envelope.kt`、新增 `data/model/JobModels.kt`、`data/remote/ApiService.kt` | 解析 WP4 增量 job 字段（ignoreUnknownKeys 保持）；新增 jobs/resume/cancel 端点（若后端提供）；不改变现有端点 |
| 新增 `data/repo/JobRepository.kt`、`ui/job/JobViewModel.kt` 及 Activity/Fragment/布局（按现有 XML/ViewBinding 风格） | job 提交/轮询/退避/生命周期/取消/进度 UI；不引入 Compose |
| `data/repo/AuthRepository.kt`、`data/local/Prefs.kt` | 会话失效/切换清理搜索历史与用户态数据（或按 user id 隔离）；`retryAfter`/错误解析测试钩子 |
| `ArticleRepository.kt`、`ui/article/ArticleViewModel.kt`、`ArticleActivity.kt` | 404 按 `checklist_not_found` 判断；409/422/503 差异化错误与重试动作；清单生成取消/提示 |
| `AppContainer.kt` | 如需统一重试/退避，添加 OkHttp 重试仅限 GET/幂等并尊重 Retry-After；超时按端点配置；保留 longApi |
| `app/src/test/java/**`、新增 `app/src/androidTest/**` | §7.1/§7.2 测试；使用 MockWebServer/coroutines-test |
| `docs/api/api-contract.md`、`README.md` | 更新统一契约、job 字段、错误恢复、验证记录引用（实现时写，不由本审计改） |

## 9. 门禁命令

### 9.1 本次已执行（证据见 §4）

```powershell
# Web（清代理）
cd E:\insight-web
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
npm.cmd run test
npm.cmd run test:coverage

# Android（清代理）
cd E:\androidapp
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
.\gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon
.\gradlew.bat :app:testDebugUnitTest --rerun-tasks --no-daemon
```

### 9.2 实施后必跑门禁（本轮未执行项已标注；不要用会改文件的 `npm run lint` 做只读检查）

```powershell
# Backend（WP4 落地后；只跑测试，不触生产）
cd E:\news-insight
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
.venv\Scripts\python.exe -m pytest tests/test_wire.py tests/test_api.py tests/test_jobs_prune.py tests/test_contract_fixtures.py -q
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check app tests tools
.venv\Scripts\python.exe -m mypy

# Web（当前 test 通过；test:coverage 当前失败，实施后必须通过）
cd E:\insight-web
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
npm.cmd run test
npm.cmd run test:coverage
npm.cmd run typecheck
npm.cmd run build
npx.cmd eslint . --ext .ts,.vue
npx.cmd stylelint "src/**/*.{css,vue}"
npx.cmd prettier --check "src/**/*.{ts,vue,json,css}"
npm.cmd run test:e2e   # 新增后，需 ≥80 条 P0 且全部通过

# Android（当前 JVM/lint 通过；新增测试后保持通过；不发布 APK）
cd E:\androidapp
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
.\gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon
.\gradlew.bat :app:assembleDebug :app:assembleRelease --no-daemon   # 只构建，不发布
.\gradlew.bat :app:connectedDebugAndroidTest --no-daemon           # 仅当已分配模拟器/真机
```

## 10. 未决项 / 需 lead 或业务确认

1. **契约权威**：WP4 实际合入前需锁定错误信封是“保持当前 `{code,msg,data}` + 增补 `error` 对象”，还是改为纯 `{error:{...}}`；两者都要客户端双解析并可切回，但共享 fixture 必须单源。
2. **核心模块覆盖率口径**：规范只写“核心模块覆盖率 ≥90%”，本报告按逐文件行覆盖 ≥90% 提议；需负责人确认是否同时约束函数/分支及 P1 页面的处理方式（不得用总行覆盖率替代）。
3. **E2E 运行环境**：需批准在 Web 仓库引入 Playwright 及浏览器二进制/离线镜像；E2E 必须指向本地 mock/fixture，不得访问生产/真实 LLM。
4. **真实设备**：需提供/授权 Android 真机（至少 Android 12–15）与 iOS/Android/HarmonyOS 真机矩阵；当前仅有模拟器证据，且历史记录存在键盘可见性缺口。
5. **取消语义**：WP4 当前设计未定义取消端点；若产品要求用户可取消作业，需要后端新增协作式取消 contract（并明确不能中止已发 LLM 请求），否则客户端只能“停止轮询”，不得显示“已取消”。
6. **跨用户搜索历史**：历史搜索是设备级便利还是用户级隐私数据需确认；本报告按隐私隔离建议按用户命名空间/会话清理。
7. **发布授权**：APK/镜像/生产部署不在本任务范围；任何发布动作需独立授权。
