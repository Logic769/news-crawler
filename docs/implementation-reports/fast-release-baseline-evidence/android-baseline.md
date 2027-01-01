# Android 基线报告（WP0 / task-4 / 角色 H：QA/Performance 基线）

- 报告时间：2027-01-01（Asia/Shanghai）
- 共享任务：`task-4` — WP0 基线：androidapp 门禁与 WP6 差距盘点
- 隔离 worktree：`E:\news\.agents\worktrees\fast-release-2027-01-01\androidapp`
- 分支 / HEAD：`fast-release/2027-01-01` / `9a22ba92c5468e2d0ada8c46409f5ca26122c0d6`（`feat: jobs UI, null-safety and acceptance coverage (WP0-WP11)`）
- 原工作区 `E:\androidapp`、生产目录/容器/DB、真实 LLM/embedding/外部生产服务：**未改动、未连接**。未启动模拟器/真机，未运行 adb 清理，未构建签名 release。
- 本报告仅含汇总数字、脱敏 ID、命令、exit code、file:line 证据，不含秘密/正文/用户数据。

## 0. 结论摘要

1. 基线在 Windows 新 worktree 首次运行时 **218 个 JVM 测试中有 7 个失败**，全部集中在 `ContractV2Test.verifyMirror`：`manifest.sha256` 因 `core.autocrlf=true` 从 LF 变成 CRLF，字节哈希不符。这是行尾/检出环境问题，不是业务代码回归。
2. 按 lead 补充指示，仅在该 worktree 内把 `contract-v2` 49 个 tracked 文件按 LF 重新检出（`git diff --quiet` exit 0，索引 blob 一致）后复测：**218/218 通过（34 suites，0 failed，0 skipped），`lintRelease` exit 0（0 error / 382 warning）**。
3. 构建门禁耗时：首次冷测试阶段 129.8s（因失败未执行 lint）；单独冷 lint 197.4s；LF 后完整 `testDebugUnitTest + lintRelease` 55.2s（热 Gradle 缓存/UP-TO-DATE）；`compileDebugAndroidTestKotlin` 50.3s exit 0。
4. WP6 的 JVM 层实现度较高（统一错误解析/Retry-After/取消、轮询状态机、收藏批量对账、管理员单飞、SavedState 部分页面）；主要缺口是：**UI 状态/错误文案未完全统一**（Category/Todo/Login/Admin 仍透出原始 message；共享 `UiPhase` 无显式 STALE/job 状态）、**旧数据期间的 mutation 防护不足**、**无客户端 job 提交 UI/VM**、**部分页面缺状态恢复**、**48dp/错误焦点未达标或无测试**、**完全没有 Macrobenchmark/Perfetto/真机或 AVD 验收证据**。
5. 设备/性能/无障碍实测是 WP6 验收的硬阻塞；不能以 JVM 测试或历史文档代替真机/AVD 证据。

## 1. 仓库与环境快照

| 项目 | 实测 |
|---|---|
| worktree HEAD / branch | `9a22ba92c5468e2d0ada8c46409f5ca26122c0d6` / `fast-release/2027-01-01` |
| 开始时 worktree status | 干净（无 tracked/untracked 变更输出） |
| 结束时 worktree status | `git diff --quiet` exit 0；`git status --short` 显示 48 个 `contract-v2` 文件 stat-dirty（仅行尾 LF 规范化，内容与 index blob 一致；未提交） |
| 目标仓库 AGENTS.md | worktree 内无 `AGENTS.md`；已读 `README.md`、`docs/api/api-contract.md`、`.github/workflows/android-ci.yml` |
| 默认环境 `JAVA_HOME` | `D:\java25`（Oracle JDK 25.0.2，不满足 README 的 JDK 21 要求） |
| 基线实际 JDK | `D:\zulu21.34.19-ca-jdk21.0.3-win_x64`（OpenJDK 21.0.3 LTS，Zulu），命令内设置 `JAVA_HOME` |
| 本机其它 JDK | `D:\Android\openjdk\jdk-17.0.12`（未用于基线） |
| `ANDROID_HOME` / `ANDROID_SDK_ROOT` | `D:\androidstudio\android-sdk` |
| SDK platforms / build-tools | `android-36`；`34.0.0`、`35.0.0` |
| Gradle | wrapper `gradle-8.12-bin.zip`（`gradle/wrapper/gradle-wrapper.properties`） |
| Android Gradle Plugin / Kotlin / SDK | AGP 8.7.3（README）、Kotlin 2.1.0（README）、compileSdk 36 / targetSdk 35 / minSdk 21（`app/build.gradle.kts:31-38`） |
| 代理变量 | 每个 Python/Node/Gradle 命令前清空 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY`（含大小写） |
| 测试/构建变更 | 未修改任何业务源码、测试或构建脚本；仅 worktree 内 `contract-v2` 行尾规范化（见 3.2 节） |

说明：原工作区 `.git/config` 的 local `core.autocrlf` 未设置（已恢复原状）；原仓库 `E:\androidapp` 未做任何文件/git 写操作。

## 2. 基线命令与实测结果

### 2.1 命令结果汇总

| # | 实际命令（workdir=worktree） | exit code | 耗时 | 结果 |
|---|---|---:|---:|---|
| A | `gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon`（CRLF 初始状态） | 1 | 129.8s | 34 suites / 218 tests；**211 通过，7 失败，0 跳过**；因 test 失败 lint 未执行 |
| B | `gradlew.bat :app:lintRelease --no-daemon`（CRLF 初始状态单独跑） | 0 | 197.4s | `BUILD SUCCESSFUL`；**0 error / 382 warning** |
| C | LF 规范化后：`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon` | 0 | 55.2s（热缓存，54 tasks：3 executed / 51 up-to-date） | **218/218 通过**，0 failed/0 skipped；lint **0 error / 382 warning** |
| D | `gradlew.bat :app:compileDebugAndroidTestKotlin --no-daemon` | 0 | 50.3s | androidTest Kotlin 编译通过（未运行设备测试） |

共同环境：`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`，`ANDROID_HOME=ANDROID_SDK_ROOT=D:\androidstudio\android-sdk`，清空代理变量。

### 2.2 测试计数

- 总数：**34 suites / 218 tests / 7 failed（修复前） / 0 skipped**；修复后 **218 passed / 0 failed / 0 skipped**。
- 7 个失败全部为 `com.xmsb.app.ContractV2Test` 的 `verifyMirror` 前置校验失败：`jobs_contractV2_viewStateRecoveryAndUiMatchExpectations`、`batchDelete_contractV2_fixturesAndInvariantsMatchExpectations`、`search_contractV2_parseAndUiNoticesMatchExpectations`、`pagination_contractV2_metaAndItemsMatchExpectations`、`contractV2_manifest_isByteExactMirror`、`errors_contractV2_parseAndRecoveryClassMatchExpectations`、`historyWriteOwner_andArticleDetailFixture_matchExpectations`。
- 关键测试套件（修复后全通过）：JobPollingSession 12、JobPollingRunner 6、JobsViewModelWp8 5、JobsResume 6、JobsViewModel 6、HomeViewModel 3、ProfileViewModelFavorites 10、ProfileViewModelBatchDelete 7、AdminAccessState 4、AdminWriteRules 14、ApiCallContract 13、UiStateKit 6、SearchViewModel 14、NotificationsViewModel 5、ArticleViewModelWp8 3、ContractV2 10。
- androidTest 源文件：`app/src/androidTest/java/com/xmsb/app/Wp11AcceptanceTest.kt`，共 6 个 `@Test`（Espresso，针对 `10.0.2.2:18080` 隔离 mock，含合成凭据；本报告不复制凭据值）。仅编译通过，未执行。

### 2.3 CRLF 根因与修复证据（重点）

- `ContractV2Test.kt:69-94` 先校验 `app/src/test/resources/contract-v2/manifest.sha256` 原始字节 SHA-256，期望值 `5ec14584d5baacee8d6f4d58922197c2eeee1eb74628003fd927e03a3963477c`。
- 初始 worktree 实测：`manifest.sha256` 长度 4311 字节，CR=47、LF=47，SHA-256=`ed4e3a2b49cca747a45c97a8204f4aa78136d20f07cde6a58a279c00d0dd8d17`；`git show HEAD:...` blob 为 4264 字节，CR=0、LF=47，SHA-256=`5ec14584d5baacee8d6f4d58922197c2eeee1eb74628003fd927e03a3963477c`。系统 git 配置 `core.autocrlf=true` 导致 Windows 检出为 CRLF。
- Lead 授权后，仅在 worktree 内用 `git -C <wt> -c core.autocrlf=false archive HEAD app/src/test/resources/contract-v2 | tar -xf - -C <wt>` 重新取出 LF 版本；未改原仓库。验证：manifest 4264 字节、CR=0、LF=47、SHA-256 回到 `5ec145...3477c`。
- 修复后 `git -C <wt> diff --quiet` 退出 0；`git status --short` 仍列 48 项（global `core.autocrlf=true` 的 stat/行尾提示），但 worktree 文件与 index blob 的 normal hash 一致，未提交、未 push。
- 风险：任何 Windows 全新 worktree 都会复现该 7 项失败；必须通过 `.gitattributes`/检出规范或契约测试读取规范化字节解决，否则会误伤门禁。

### 2.4 lint 结果明细

- `:app:lintRelease`：**0 error / 382 warning / 0 information（按 XML severity 汇总）**，exit 0。
- warning 分布：`HardcodedText` 285、`SetTextI18n` 41、`GradleDependency` 30、`Overdraw` 12、`RtlSymmetry` 4、`UnusedAttribute` 3、`AndroidGradlePluginVersion` 2、`AppBundleLocaleChanges` 1、`OldTargetApi` 1、`TooManyViews` 1、`UselessParent` 1、`VectorPath` 1。
- 注：lint 通过不等于无障碍/对比度/设备验收通过；当前没有对比度或 TalkBack 自动化测试。

### 2.5 证据文件（均在 `E:\news\.local\fast-release-2027-01-01\wp0\`）

| 文件 | 说明 |
|---|---|
| `android-baseline.gradle.crlf.log` | 命令 A 原始输出（exit 1，7 failures） |
| `android-baseline.lint.crlf.log` | 命令 B 原始输出（lint exit 0） |
| `android-baseline.gradle.lf.log` | 命令 C 原始输出（exit 0，218/218） |
| `android-baseline.androidtest-compile.log` | 命令 D 原始输出（exit 0） |
| `android-baseline-contractv2-crlf-failure.xml` | 修复前 ContractV2Test 失败明细 |
| `android-baseline-lint-release.xml` / `.html` | CRLF 状态 lint 报告 |
| `android-baseline-lint-release.lf.xml` / `.lf.html` | LF 状态 lint 报告 |
| `TEST-com.xmsb.app.*.xml` | LF 后 34 个 JVM 测试套件原始结果（已复制到证据目录） |

## 3. WP6 工作包逐项盘点（文件:行号 / 测试）

路径均相对于 worktree 根。状态：已实现 / 部分 / 缺失 / 阻塞。

### 3.1 WP6-1：统一错误语义、timeout、Retry-After、协程取消；离开页面≠取消 job；generation ID

| 子项 | 状态 | 代码与测试证据 | 差距/说明 |
|---|---|---|---|
| 统一错误语义（信封/旧 error/FastAPI detail/401/403/404/409/422/429/5xx/user-safe/recovery_class） | 已实现 | `app/src/main/java/com/xmsb/app/data/remote/ApiCall.kt:53-85,219-281`；`data/model/Envelope.kt`、`data/model/SafeUserText.kt`、`ui/common/UiStateKit.kt:24-66`；`data/remote/ApiCall.kt:365-395` 状态兜底；测试 `ApiCallContractTest`（13）、`ContractV2Test`（10）、`UiStateKitTest`（6） | 解析与分类齐全；但并非所有页面使用 `UiCopy`，见 3.2 |
| timeout | 部分 | `AppContainer.kt:38-41` connect 10s/read 30s/write 30s；`AppContainer.kt:76-85` 清单长请求 read 120s；无 `callTimeout`；Job 轮询有 30 分钟总时限 `data/job/JobPolling.kt:27-49,374-385` | 无每请求/总调用时限、无超时配置化或超时行为测试（当前仅 OkHttp 参数）；需明确长耗时清单与普通请求的预算边界 |
| Retry-After / 重试策略 | 已实现 | `ApiCall.kt:43-45,133-202,255-307`（响应头/body 秒/HTTP-date，429 仅在有 Retry-After 时重试，401/403/404/409/422 不重试，指数退避+jitter+30s 上限）；`data/job/JobPolling.kt:252-262,414-418,468-475`；`ui/profile/ProfileViewModel.kt:629-644`（503 同 key 有界重试；409 不重试）；测试 `ApiCallContractTest`、`ContractV2Test`、`JobPollingSessionTest.retryAfter*`、`ProfileViewModelBatchDeleteTest.batchDelete503*`/`409*` | 普通 GET 重试上限 2 次；mutation 默认不自动重试符合契约；注意 GET 429 无 Retry-After 不重试是既有设计 |
| coroutine cancellation | 已实现 | `ApiCall.kt:79-80` 重抛 `CancellationException`；`data/job/JobPollingRunner.kt:33-36,73-106,112-156` 取消协程并在 `ensureActive` 后丢弃迟到结果；测试 `ApiCallContractTest.apiCallFull_ioErrorAndUnexpectedErrorAndCancellation`、`JobPollingRunnerTest.backgroundCancelsInFlightFetch_pauseAndForegroundResumesImmediately`、`JobPollingSessionTest.cancellationDoesNotCountAsFailure_andBackoffJitterBounds` | 取消语义在公共层与轮询驱动层已测；Login/Todo 等页面仍见 3.1 generation 缺口 |
| 离开页面不等于取消 job | 已实现 | `JobPollingRunner.kt:73-106,501-517`（后台/停止/销毁只取消本地轮询并清 token，不改服务端 status）；`ui/job/JobsActivity.kt:68-80`（`repeatOnLifecycle(STARTED)`）；`ui/job/JobsViewModel.kt:100-123,249-285`（SavedState 持久化 polling intent；stop 保留 jobId，不伪造 cancelled）；测试 `JobsViewModelWp8Test.stopPolling_persistsIntentFalse_keepsQueuedServerStatus_andRestoresWithoutRequests`、`JobPollingSessionTest.*`、`JobPollingRunnerTest.*` | 语义正确；仅有“手动停止/离开页面”路径，无真实后台/进程 kill 的 instrumentation 证据 |
| 每屏/每请求 generation ID | 部分 | 已实现：Home 分区块 seq `ui/home/HomeViewModel.kt:89-156`；Search `ui/search/SearchViewModel.kt:158-159,516-519,576,638`；Category `ui/category/CategoryViewModel.kt:91-95,216-266,307-323`；Profile `ui/profile/ProfileViewModel.kt:128-132,357+`；Jobs 列表 `ui/job/JobsViewModel.kt:92-94,125-149`；轮询 token `data/job/JobPolling.kt:311-315,382-390,429`；Article `ui/article/ArticleViewModel.kt:60-78,127-128,187`；Notifications `ui/notification/NotificationsViewModel.kt:56-58,77-91`；AdminStats/Logs `ui/admin/AdminStatsViewModel.kt:31-58`、`AdminLogsViewModel.kt:50-160`。测试：Home 3、Search 14（含 savedState）、Profile 10、Jobs 5、JobPolling 12/6 | 缺口：`ui/login/LoginViewModel.kt:78-123` 登录无 seq/Job 取消，快速重登/登出后迟到响应可能覆盖状态；`ui/todo/TodoFragment.kt:75-107` 仅有 `loadJob?.cancel()` 无显式 request token（快速刷新/迟到回调无测试）；无跨屏统一请求代数抽象 |

### 3.2 WP6-2：统一 UiState/错误 copy 状态集合；首页区块独立刷新；旧数据可读但不误触发失效 mutation

| 子项 | 状态 | 代码与测试证据 | 差距/说明 |
|---|---|---|---|
| 统一 UiState 状态集合（loading/partial/stale/empty/error/unauthorized/offline/queued/running/paused/succeeded/partial/failed） | 部分 | `ui/common/UiStateKit.kt:9-21` 定义 `UiPhase`: LOADING, EMPTY, CONTENT, PARTIAL, ERROR, OFFLINE, FORBIDDEN, SESSION_EXPIRED（8 态，无显式 STALE/queued/running/paused/succeeded/failed）；`UiPresentation` 通过 `staleNote` 表示旧数据并在 `present` 中折叠为 PARTIAL `UiStateKit.kt:132-170`；Job 状态独立在 `data/model/JobModels.kt:127-170`（queued/running/paused/succeeded/partial/degraded/failed/cancelled/unknown）；测试 `UiStateKitTest`（6）覆盖 loading/empty/content/partial/offline/401/403/announcer | 共同 `UiPhase` 未覆盖 job 全态与独立 STALE；各页面 UiState 结构不统一（见下）；Web/Android 状态对齐缺乏同一枚举/契约测试 |
| 统一错误 copy / user-safe | 部分 | 统一入口 `UiStateKit.kt:24-66`（userSafeMessage/recoveryAction/errorText/isOffline/phaseOf）及 `SafeUserText.kt`；已接入 Home（`HomeViewModel.kt:201,231,262,304`）、Profile（`ProfileViewModel.kt:414,774`）、Notifications（`NotificationsViewModel.kt:131-132`）、Search（`SearchViewModel.kt:612,681`）、Jobs（`JobsViewModel.kt:143`）、Article（`ArticleViewModel.kt:145,170,206`）；测试 `UiStateKitTest`、`NotificationsViewModelTest.load401_savesTypedErrorPhase_forPermissionSessionUI`、`ContractV2Test.errors_*` | **未接入**：Category 直接用 `e.message`（`CategoryViewModel.kt:290,347`；Fragment 显示 `state.error` `CategoryFragment.kt:265-268`）；Todo 直接用 `e.message`（`TodoFragment.kt:104`）；Login 直接用 `e.message`（`LoginViewModel.kt:118`）；Admin 失败透出 `message`（`AdminSupport.kt:55-65`）而非 `UiCopy.userSafeMessage`；Search 未保存 `errorPhase`（`SearchViewModel.kt:149-150`） |
| 首页区块独立刷新 | 已实现 | `HomeViewModel.kt:45,101-156,169-310`（LATEST/RECOMMENDATIONS/TODOS/DISTRIBUTION 独立 job/seq/TTL，失败保留旧区块与 updatedAt）；`ui/home/HomeFragment.kt:144-147,257-260,294-352`（单区块重试与旧数据标记）；测试 `HomeViewModelTest` 3 个：`articleListPublishesBeforeSlowRecommendationsTodosAndDistribution`、`failedBlockKeepsOldContentAndUpdatedAt_retryOnlyRefetchesThatBlock`、`repeatedForceLoads_concurrentBlocks_neverExposeLoadingFalseWithoutRefreshedAt` | 首页满足；其它页面未普遍按区块建模（Profile 收藏/历史/偏好/账号各自字段但非统一 UiState） |
| 刷新期间旧数据可读 | 部分 | 已保留旧数据：Home `HomeViewModel.kt:197-206` 等失败分支；Profile `ProfileViewModel.kt:357-420`（`favStale = cur.favItems.isNotEmpty()`，测试 `failedPageChange_keepsOldListPageAndMarksStale_thenRetrySucceeds`）；Notifications `NotificationsViewModel.kt:126-134`（不清 items）；Jobs 列表 `JobsViewModel.kt:126-149` + `JobsViewModelWp8Test.loadJobs_failureKeepsOldListAndShowsError`；AdminSites/Users `AdminSitesViewModel.kt:74-100`、`AdminUsersViewModel.kt:152-191`（失败保留旧列表）；Category `CategoryViewModel.kt:239-251,283-292`（`refresh()` 保留 items；失败只设 error，不设 stale/phase）；AdminLogs/Stats 保留旧值 | **缺口**：Search 失败清空旧结果（`SearchViewModel.kt:607-622,677-690`），loading 时隐藏旧卡片（`SearchFragment.kt:703-707`）；Todo 失败清空 adapter（`TodoFragment.kt:101-105`）；Category 失败保留旧列表但无 `stale` 标记/`errorPhase`，且无 CategoryViewModel 单测；Admin 无 stale 标记 |
| 旧数据期间不误触发失效 mutation | 缺失/部分 | 目前仅按权限/在途态拦截：`AdminSitesViewModel.kt:110-118,162-166,185-189`（accessBlocked/inFlight）；`AdminUsersViewModel.kt:204-206,227-230,252-253`；`ProfileViewModel.kt:528-537` 只检查 `favRemoving` 与当前 `favItems`；Profile UI 全选/批量取消只看 ids/favRemoving/favBusy（`ProfileFragment.kt:655-665`），`favStale` 只用于提示文案（`ProfileFragment.kt:680-683`） | **缺口**：`favStale=true` 时仍允许选择/批量取消/单条删除；旧页未强制先刷新/对账；Admin 列表失败保留旧数据时无 stale guard；无对应测试 |

### 3.3 WP6-3：收藏/项目/管理员 mutation single-flight + 服务端最终对账；失败保留输入；批量按项错误；job 提交与轮询上限

| 子项 | 状态 | 代码与测试证据 | 差距/说明 |
|---|---|---|---|
| 收藏（详情）mutation single-flight + 服务端确认 | 已实现 | `ui/article/ArticleViewModel.kt:152-175`：`favoriteBusy` 防重入、以 `response.favorite` 为准、失败保留当前状态并给 `favoriteError`；测试 `ArticleViewModelWp8Test.toggleFavorite_usesServerFavoriteResult_withoutReloadingDetail`、`UiStateKitTest`、`NullSafetyRepositoryTest` | 仅 JVM 测试；未覆盖 401/429/503 下的收藏重试行为 UI |
| 收藏（列表）批量/单条取消：single-flight、服务端最终对账、幂等键 | 已实现（有轻微边界） | `ui/profile/ProfileViewModel.kt:140-153`（每块 Idempotency-Key）、`483-509`（选择/重试）、`511-516`（逐项文案）、`528-735`（分块≤100 `563`、单条去重 `533-537`、503 同 key 重试 `629-638`、409 不自动重试且换 key `639-644`、按 `results[].removed===true` 本地移除 `583-613`、失败/无效逐项映射 `594-606,685-697`、`favorite_total` 覆盖 `574,690-691`、删除后刷新对账 `720-733`、404/405 回退逐条 DELETE 且按 removed 扣减 `620-681`）；测试 `ProfileViewModelBatchDeleteTest` 7 个（含 503/409/404/405/invalid/missing results）、`ProfileViewModelFavoritesTest` 10 个 | 边界：多个不同 ID 的 `removeFavorites` 并发调用没有全局 single-flight（仅 per-ID `favRemoving` 与 UI `favBusy` 禁用）；无并发批量调用的单测 |
| 项目（项目申报清单生成）mutation | 已实现（核心）/部分测试 | `ArticleViewModel.kt:178-213`：`checklistLoading` 防重入、`generateSeq` 作废旧 GET、成功后清空/覆盖为服务端 `checklist`、失败保留旧 checklist 并给安全错误；`ArticleRepository.kt:241-243` 使用 `apiCall`（不自动重试）并走 `longApi` 120s；测试 `ArticleRepositoryChecklistTest` 5、`ContractV2Test`、`ArticleViewModelWp8Test` | 未发现独立 project CRUD 领域；项目相关仅清单生成。缺 generateChecklist 重复点击/失败后保留旧值的专门 ViewModel 单测 |
| 管理员 mutation single-flight + 服务端最终对账 | 已实现 | `ui/admin/AdminSitesViewModel.kt:41-72,106-249`（mutationJobs 与查询 job 分离、key inFlight、成功回调 `refresh()`、失败事件不污染列表）；`AdminUsersViewModel.kt:45-90,204-378`（role/status/reset/create 各自 key、自己不可重置、成功 refresh、临时密码一次性事件）；401/403 进入 `AdminAccess` 阻塞后续写入 `AdminSupport.kt:14-34,49-70`；测试 `AdminAccessStateTest` 4、`AdminWriteRulesTest` 14 | 单测只覆盖 createUser single-flight、403/401 阻塞；未覆盖 site 其他写操作/所有 key 的并发单飞与失败不污染 |
| 失败保留用户输入/选择 | 部分 | `SiteEditSheet.kt:102-143`（校验/请求错误显示在表单内、不关闭；字段在 ViewBinding 中保留；保存中禁用关闭/返回）；`UserCreateSheet.kt:70-114`（失败不关闭；密码清空 `110-111,117-119` 为安全取舍）；Profile 失败项保留 `favRemoveFailed` 可重试 `ProfileViewModel.kt:695-697`；Admin 表单错误事件 `AdminSitesEvent.FormError` / `AdminUsersEvent.FormError` | 缺少 UI/VM 测试证明“表单字段失败后保留”；错误对话框无焦点处理（见 3.4）；UserCreateSheet 密码不保留是明确取舍 |
| 批量按项错误 + 单项重试 | 已实现 | `ProfileViewModel.kt:583-613`（逐项 removed/already_absent/invalid/failed/缺失结果）；`685-718`（逐项 map + 汇总事件）；`506-509`（只重试失败项）；`ProfileFragment.kt:667-689`（逐项提示/失败项重试/旧页数据提示）；测试 `ProfileViewModelBatchDeleteTest.batchDeleteInvalidFailedAndMissingResults_doNotCrashOrGuessSuccess`、`ProfileViewModelFavoritesTest.failedRemoval_keepsItemAndTotal_thenPerItemRetrySucceeds` | 已覆盖主要错误；无 UI 层逐项展示的 Espresso 断言 |
| Job 提交与轮询上限 | 部分（轮询已实现，提交 UI/VM 缺失） | 提交仅到 repository：`data/repo/JobRepository.kt:13-27`（`submit` 带幂等 key，`apiCall` 不自动重试）；`data/remote/ApiService.kt:248-252`；主源码中 **无 `submitJob`/`JobRepository.submit` 调用**（grep 仅测试/DI 容器），`ui/job/JobsActivity.kt` 仅列表/按 ID 查询/停止刷新/恢复，没有提交表单；轮询上限：`JobPolling.kt:27-49`（1s→15s、总超时 30min、连续失败 5 次转 MANUAL、网络退避 30s 上限）、`374-385`、`461-475`、`478-517`；`JobsActivity.kt:68-80` 离开取消轮询；测试 `JobPollingSessionTest` 12、`JobPollingRunnerTest` 6、`JobRepositoryTest.submit_202QueuedIsNotComplete_andCarriesIdempotencyKeyAndPayload`、`JobsResumeTest` 6、`JobsViewModelWp8Test` 5 | **缺客户端 job 提交 ViewModel/UI**（单飞/幂等键复用/202→queued 轮询/重复点击）；仅 repository 层测试覆盖 202 不当作完成。轮询上限和离开页面取消轮询已实现并测试 |

### 3.4 WP6-4：旋转/进程重建/横竖屏/深色/大字体/键盘/TalkBack/48dp/对比度/错误焦点/性能基准/真机验证

| 子项 | 状态 | 代码与测试证据 | 差距/说明 |
|---|---|---|---|
| 旋转/进程重建 | 部分 | SavedStateHandle：Search `SearchViewModel.kt:108,179-214,216-234` + 测试 `SearchViewModelTest.savedState_recreation_restoresQueryPageAndRerunsVisibleResult`；Profile `ProfileViewModel.kt:177-210,324-329` + 测试 `savedState_restoresTabPageAndSize_forProcessRecreation`；Jobs `JobsViewModel.kt:100-123,435-439` + 测试 `JobsViewModelWp8Test.savedState_*`；Home tab `HomeFragment.kt:224-226`；MainActivity `MainActivity.kt:286-290`；AdminActivity `AdminActivity.kt:248-250`；Article 滚动 `ArticleActivity.kt:676-681` + `ArticleScrollPositionTest` | 缺：CategoryViewModel 无 SavedStateHandle/onSaveInstanceState（`CategoryViewModel.kt:68-95`；进程重建丢筛选/页码；旋转同进程因 VM 存活可能保留）；TodoFragment、NotificationsActivity 无状态恢复；无 Android instrumentation 的旋转/杀进程恢复测试（JVM 测试不能替代 Activity/View 层重建） |
| 横竖屏 | 缺失/未验证 | Manifest 未声明 `configChanges`/`screenOrientation`（`app/src/main/AndroidManifest.xml`）；res 下无 `layout-land` 等方向资源；未见方向相关测试 | 未在设备/AVD 上验证横竖屏布局、WebView/底部表单/键盘/对话框；无证据 |
| 深色模式 | 部分（静态实现，未验证） | `res/values/themes.xml:9-37` 使用 `Theme.Material3.DayNight.NoActionBar`；`res/values-night/themes.xml:1-8` 覆盖状态栏/导航栏图标；`res/values-night/colors.xml` 存在 | 无截图/对比度/设备深色切换测试；仅静态资源存在 |
| 大字体 | 部分（静态 sp，未验证） | 布局文字均用 `sp`（如 `res/layout/fragment_profile.xml:85` 26sp 等）；README 声称支持 1.5×（历史描述，非当前实测） | 无 fontScale=1.5/2.0 自动化或截图；固定 dp 高度/单行文本/胶囊可能截断；未验证 TalkBack 大字体 |
| 键盘 | 部分（静态实现，未验证） | Manifest Login/Main/Article/Admin/Jobs 均 `windowSoftInputMode="adjustResize"`；底部表单额外 IME insets：`ui/admin/SiteEditSheet.kt:84-94`、`UserCreateSheet.kt:51-60`；SearchFragment/CategoryFragment 的 BottomSheet 见相关 `setOnShowListener` | 无设备/AVD 实测软键盘遮挡、搜索/筛选/登录表单、IME 切换；无 instrumentation 覆盖 |
| TalkBack | 部分 | `ui/common/UiStateBinder.kt:7-34`（contentDescription + announceForAccessibility）；`UiStateKit.kt:188-200` `UiAnnouncer` 去重 + 测试 `UiStateKitTest.announcer_deduplicatesSameMessage_andResets`；Home `HomeFragment.kt:270,301-352`；Search `SearchFragment.kt:696-699`；Profile `ProfileFragment.kt:662,692-694`；Jobs `JobsActivity.kt:129-131,173`；Notifications `NotificationsActivity.kt:188,200`；Admin `AdminSitesFragment.kt:100`、`AdminUsersFragment.kt:296`；adapter/article contentDescription 见 `FavoriteAdapter.kt:65-74`、`NotificationAdapter.kt:63-69`、`ArticleActivity.kt:314` | 无 TalkBack/无障碍扫描或测试；部分动态表单错误/对话框未播报；大量 contentDescription 仍覆盖有限；不能宣称达标 |
| 48dp 触控目标 | 部分 | 主题默认 `res/values/styles.xml:240-241` 设置 minHeight/minWidth 48dp；但多处显式低于 48dp：`res/layout/fragment_category.xml:43`（46dp）、`res/layout/fragment_search.xml:121`（46dp）、`res/layout/item_home_dist.xml:40`（minWidth 36dp）、`res/layout/sheet_search_filter.xml:181`（minHeight 32dp）、`res/layout/sheet_admin_site_edit.xml:321,332`（minHeight 36dp）、`res/layout/fragment_profile.xml:362`（minHeight 32dp） | 未做触控目标测量/无障碍扫查；至少上述 CheckBox/过滤胶囊/次要按钮低于 48dp |
| 对比度 | 缺失/未验证 | 颜色资源 `res/values/colors.xml` + `res/values-night/colors.xml`；lint 未报对比度项；无对比度脚本/测试 | 需按 WCAG/设计令牌计算浅色/深色文字与背景对比度并在设备上确认；当前无证据 |
| 错误对话框焦点 | 缺失 | 错误对话框：`ui/admin/AdminSitesFragment.kt:202-213`、`AdminUsersFragment.kt:265-276`、`TempPasswordDialog.kt:30-64` 均未显式 `requestFocus()`/accessibility focus/焦点恢复；`LoginActivity.kt:58` 仅设置密码框焦点；无相关测试 | TalkBack/键盘场景下打开错误/临时密码对话框后焦点落点与关闭后恢复未验证；需显式聚焦标题/确认按钮并恢复触发控件 |
| 性能基准（cold start/screen render/列表 jank/长正文内存） | 缺失 | `settings.gradle.kts` 仅 `include(":app")`；全仓未发现 Macrobenchmark/BaselineProfile/Perfetto/benchmark 模块或调用（grep 0 命中）；仅有 `ui/article/ArticleRenderCache.kt` + `ArticleViewModelWp8Test.renderCache_longBody_buildsAndEncodesOnce_acrossFavoriteChange_andDiffsSecondary` 等局部渲染缓存单测 | 无 Macrobenchmark/Perfetto 基线数据、无 baseline profile、无 cold start/render/jank/内存测量脚本；无法证明“性能不退化”；WP0 要求的 benchmark harness 在 Android 侧缺位 |
| 真机/AVD 验收 | 阻塞/未运行 | `app/src/androidTest/java/com/xmsb/app/Wp11AcceptanceTest.kt:47-50` 说明针对 `10.0.2.2:18080` 隔离 mock、合成账号/数据；6 个 `@Test`（`adminArticle_ChecklistGenerate`、`adminLogin_AdminConsole`、`adminJobsPage_LifecycleAndStates`、`editorHome_Category_Search_Detail_Favorite`、`logout_clearsSessionAndSearchHistory`、`unauthorized401_clearsSessionAndHistory`）；命令 D 仅编译通过（50.3s exit 0） | **未执行** `connectedDebugAndroidTest`；无 AVD/物理设备分开报告；无真实 staging 联调；现有 instrumentation 未覆盖离线/慢响应/401/403/429/503/重复点击/旋转/杀进程；按约束不启动模拟器/不清理设备。设备验证正式标记 **BLOCKED/NOT_MEASURED** |

## 4. 缺口优先级与建议的最小改动（仅建议，本任务未实现）

| 优先级 | 任务 | 最小改动 | 验收/测试 | 风险 |
|---|---|---|---|---|
| P0 | Windows 行尾导致契约 fixture 门禁失败 | 由 A/契约 owner 在仓库添加 `.gitattributes`（至少 `app/src/test/resources/contract-v2/** -text`，保留原始 LF 字节），或用 CI/测试前规范化原始字节；**不要改 fixture 内容** | 全新 Windows worktree 不改 git 配置直接跑 `:app:testDebugUnitTest`，`ContractV2Test` 10/10 通过；manifest SHA-256 仍为 `5ec145...3477c`；Linux CI 同步验证 | 低；需跨仓契约 owner 同意，避免改动权威 fixture 哈希 |
| P0 | 统一 UiState/错误 copy | 扩展 `UiCopy`/`UiPhase`（显式 STALE 和 Job 状态映射，或提供统一 adapter 保持旧枚举兼容）；把 Category/Todo/Login/Search 的错误统一走 `UiCopy.errorText`/`phaseOf` 并保存 `errorPhase`；Search/Todo 失败时保留旧数据并标 stale | 新增 UiStateKit/各 VM 单测：深链状态集合、401/403/offline/stale/job paused/partial/degraded、user-safe 文案不泄露内部错误 | 中；枚举扩展可能影响 Web 对齐与既有 UI 判断，需先冻结状态映射；文案变化影响快照/验收 |
| P0 | 旧数据期间 mutation 防护 | Profile 在 `favStale` 时禁用批量/单条取消，或强制刷新对账后再允许写；Admin 列表跟踪 stale 并在写前刷新/拦截；补单测 | `favStale` 下 selection/batch/remove 被拒绝或触发刷新；Admin stale 写操作被拦截并提示 | 中；UX 需清晰提示“先刷新”，避免失败后用户无法操作 |
| P0 | Job 提交 UI/VM（若 WP6 “job 提交”确为客户端范围） | 在 JobsViewModel/新 VM 中增加 submit：按钮锁/single-flight、Idempotency-Key 生成与超时/503 复用、202 queued 不视完成、成功后进入既有 `JobPollingRunner` 轮询 | 新增 JVM 测试：重复点击只发一次、202 不完成、503 同 key 重试、终态停轮询、离开不取消 job；再补 Espresso | 中；需先向 lead/A 确认 product/contract 范围；不改变后端语义 |
| P1 | generation/cancellation 残余 | LoginViewModel 增加请求 seq/取消，登录成功/登出/切换模式使旧响应失效；TodoFragment 移入 VM 或加 request token/错误阶段 | 登录迟到自己响应/快速重登测试；Todo 快速刷新/迟到响应测试 | 低 |
| P1 | timeout 预算明确化 | 给 OkHttp 增加明确 `callTimeout`/总预算（保留清单 120s 特例）或配置化，记录普通/长请求边界 | 注入超时/慢响应测试（不依赖真实网络） | 中；过短会截断长清单生成与慢网用户，需与产品确认 |
| P1 | SavedState/旋转/进程重建补齐 | CategoryViewModel 接 SavedStateHandle 保存 filter/page；Notifications/Todo 补状态恢复；补 ActivityScenario.recreate()/process-death 风格 instrumentation | JVM SavedState 测试 + AVD/真机旋转/后台杀进程复测 | 低到中；状态恢复可能带来旧筛选残留，需清理策略 |
| P1 | 无障碍/触控/焦点/对比度 | 把低于 48dp 的控件提升到 48dp；错误/临时密码对话框显式设置初始焦点并在关闭后恢复；补齐动态错误播报；按设计令牌做对比度审计 | 静态检查 + Espresso 无障碍断言/人工 TalkBack + 浅/深色对比度表 | 中；布局改动可能影响视觉与截图；需 UI owner 复核 |
| P1 | Android 性能基准 | 新增 benchmark 模块（Macrobenchmark/Baseline Profile）与 Perfetto 采集脚本：cold start、screen render、列表滚动 jank、长正文内存；AVD 与物理设备分开报告；否则正式标 BLOCKED/NOT_MEASURED | 每次 3 次重复+P50/P95、原始输出归档；对比基线 | 高；需 benchmark 依赖/插件离线可用、设备授权与稳定 AVD；禁止用 JVM 微基准冒充 |
| P2 | 隔离后端 instrumentation 扩展 | Wp11AcceptanceTest 增加离线/慢响应/401/403/429/503、重复点击、旋转、杀进程、收藏批量逐项错误；保持合成数据，不连接生产 | AVD 与真机分别报告；真实 staging 另跑 E2E | 中到高；设备/环境依赖；不清理用户设备数据 |

## 5. 阻塞、风险与未验证项

1. **已解决但需制度化**：CRLF 契约 fixture 失败。当前 LF 规范化仅存在于本 worktree 文件系统（未提交）；新 Windows worktree 仍会复现 7 个失败，必须在 P0 中用 `.gitattributes` 或等价门禁固化。
2. **设备/真机验收阻塞**：本任务按约束未启动模拟器/真机、未运行 `connectedDebugAndroidTest`；`Wp11AcceptanceTest` 仅编译通过（6 tests）。WP6 的真机/AVD、旋转/杀进程、TalkBack、键盘、深色/大字体/横竖屏验收均为 `BLOCKED/NOT_MEASURED`。
3. **性能基准缺失**：无 Macrobenchmark/Perfetto/BaselineProfile，无法证明冷启动/渲染/jank/长正文内存不退化；WP0 基准 harness 在 Android 侧尚未建立。
4. **错误文案泄露风险**：Category/Todo/Login/Admin 仍展示原始 `message`，未统一过 `UiCopy.userSafeMessage`；若后端返回技术错误或内部细节，存在用户可读界面泄露风险（当前 JVM 层未覆盖这些页面的用户安全测试）。
5. **契约资源与共享所有权**：`contract-v2` fixture 为跨仓冻结契约（`docs/api/api-contract.md:126-134`），任何字节/行尾修复或期望变更只能由 A/契约 owner 决策，不能由实现 agent 自行修改期望哈希。
6. **androidTest 合成凭据**：`Wp11AcceptanceTest.kt` 内含合成测试 token/密码和 mock 地址，仅用于隔离测试；本报告未回显具体值。需确保这些测试凭据不用于生产、不进入公开日志/产物。
7. **未执行项**：未运行 `assembleRelease`/签名 Release（按约束）；未调用真实 LLM/embedding/外部生产服务；未触碰任何设备数据；未进行 lint `--fix` 或自动修复（本仓 lint 基线未运行 `--fix`）。
8. **仓库状态说明**：worktree 内 `contract-v2` 48 个 tracked 文件因 LF 规范化显示 stat-dirty（`git diff --quiet` exit 0）；未提交/未 push；原 `E:\androidapp` 未修改。

## 6. 可复现命令参考

```powershell
# 1) 清代理、设置 JDK 21 与 SDK（在 worktree 根执行）
'HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','http_proxy','https_proxy','all_proxy','no_proxy' | ForEach-Object { Remove-Item "Env:$_" -ErrorAction SilentlyContinue }
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
$env:ANDROID_SDK_ROOT=$env:ANDROID_HOME

# 2) 门禁（LF fixture 修复后预期 exit 0；热缓存约 55s，冷启动更久）
.\gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon

# 3) 仅当全新 Windows worktree 的 ContractV2Test 因 CRLF 失败时，worktree 内规范化 fixture（lead 已授权；不改原仓库）：
git -C <WORKTREE> -c core.autocrlf=false archive HEAD app/src/test/resources/contract-v2 | tar -xf - -C <WORKTREE>
# 验证 manifest 应为 4264 字节、SHA-256=5ec14584d5baacee8d6f4d58922197c2eeee1eb74628003fd927e03a3963477c

# 4) 仅编译 androidTest（不启动设备/模拟器）
.\gradlew.bat :app:compileDebugAndroidTestKotlin --no-daemon
```

## 7. 交付状态（task-4）

- 基线命令、结果、日志、lint/测试 XML 已落盘至 `E:\news\.local\fast-release-2027-01-01\wp0\`；本报告路径：`E:\news\.local\fast-release-2027-01-01\wp0\android-baseline.md`。
- 结论：**JVM 测试门禁（LF 规范化后）通过；lintRelease 无 error；README/CI 环境在 LF 前提下可复现。** WP6 尚不能判定通过：仍有 UI state/copy 统一、stale mutation、job 提交、状态恢复、无障碍/48dp/焦点、性能 baseline 与设备验收缺口；设备/性能项按 `BLOCKED/NOT_MEASURED` 记录，等待后续 WP6 实现与真机/AVD 验收。
