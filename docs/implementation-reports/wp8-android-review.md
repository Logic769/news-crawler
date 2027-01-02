# WP8 Android 独立审查报告（规范符合性 + 代码质量）

- 审查日期：2026-12-31（Asia/Shanghai）
- 审查者：reviewer-wp8（独立只读审查；fresh context）
- 共享任务：`task-11`（tree `tree-3415291689184691`）
- 审查对象：`E:\androidapp` WP8 实施（报告 `E:\news\docs\implementation-reports\wp8-android-implementation-report.md`）
- 仅写入文件：本报告 `E:\news\docs\implementation-reports\wp8-android-review.md`；未改业务代码/测试/生产；未 commit/push/reset/clean/stash；未连接 adb/设备/模拟器；未向生产发请求。测试产生的 `app/build`、`.gradle` 缓存与 `%TEMP%` 日志为正常构建副作用。

## 1. 审查范围与方法

### 1.1 必读材料（已读）
- `E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP8、§4）
- `E:\news\docs\implementation-reports\system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`
- `E:\news\docs\implementation-reports\wp8-android-implementation-report.md`
- `E:\androidapp\README.md`
- 参考契约：`E:\news\docs\implementation-reports\wp9-contract-design.md`（total_scope / truncated 语义）、WP9 客户端审计；只读核验后端 `E:\news-insight\app\main.py:1965-2000`、`E:\news-insight\app\search_semantic.py:380-698`。

### 1.2 实际核查方式
1. `git status --short` / `git rev-parse HEAD` / `git diff --stat` 记录当前工作区：HEAD `97fbf756066fb19da4cd017b01081ae74fbef403`，39 个已跟踪修改 + 多个未跟踪 WP8/WP9 文件（与报告开始时 15 修改/48 未跟踪不同，其中多数为既有 WP9/WP8 已提交到工作区的累积改动）。
2. 用文件 mtime 区分 WP8 改动与既有 dirty：既有 dirty 文件（`ApiCall.kt`、`Envelope.kt`、`AuthRepository.kt`、`LoginViewModel.kt`、`Prefs.kt`、`AppContainer.kt`、`AndroidManifest.xml`、`build.gradle.kts`、`androidTest/`、`JobModels.kt`、`JobRepository.kt`、`JobPolling.kt` 等）mtime ≤ 2026-12-31 12:21；WP8 报告的改动集中在 16:25–16:52，与报告修改清单一致。未发现 WP8 覆盖/回退既有 dirty 文件的证据（无会话前快照，只能按 mtime+diff 核对）。
3. 逐文件精读：`ProfileViewModel/Fragment/FavoriteAdapter`、`SearchViewModel/Fragment`、`JobsViewModel/JobsActivity/JobPollingRunner`、`NotificationsViewModel/Activity/Adapter`、`ArticleViewModel/Activity/RenderCache/Payload`、`HomeViewModel/Fragment`、`AdminSupport/AdminSites|UsersViewModel|Fragment/UserCreateSheet`、`UiStateKit/Binder`、`AppMotion/NetworkWatcher`、相关布局/样式/Android 测试与共享 fixture。
4. 只读核对后端：`GET /v1/articles/{id}` 确实记录历史（`main.py:1998-1999` 调 `_record_history_quietly`）；语义检索 `truncated`/`semantic_candidates_truncated`/`total` 生成逻辑（`search_semantic.py:405-417,662-672`）。
5. 独立执行 Gradle：清空大小写代理变量，`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`、`ANDROID_HOME=D:\androidstudio\android-sdk`，不连设备/adb；先跑一次发现全部 UP-TO-DATE，再用 `--rerun-tasks` 强制全量执行（详见 §4）。

## 2. 逐项验收表

| # | WP8 交付项（计划 L204-221） | 结论 | 核查证据与说明 |
|---|---|---|---|
| 1 | Profile 收藏翻页 pending page、失败保留旧列表并标旧页数据 | 通过（含 Should S5/S6） | `ProfileViewModel.kt:294-368,398-486`：成功前只写 `favPendingPage/Size`、不改 `favPage/items`；失败保留旧列表/旧页/`favStale`；`ProfileFragment.kt:169-181,665-730` 禁用 pending 翻页、旧页提示与重试，`btnFavRetry` 重试 pending。测试 `ProfileViewModelFavoritesTest.kt:55-149` 覆盖。 |
| 2 | 删除按服务端 removed 对账、有效页刷新、限并发/去重、失败可重试 | 通过 | `ProfileViewModel.kt:398-486`：仅 `response.removed==true` 从本地移除/扣总数；`removed=false/null` 不扣并触发刷新对账；`favTotal` 扣除按当前页实际移除数；删除后刷新 `validPage`（含末页回退）；`Semaphore(3)` + `favRemoving` 单条去重；失败写 `favRemoveFailed` 可单条重试。`MeRepository.kt:43-48` 保留 `removed` 可空字段；`ProfileViewModelFavoritesTest.kt:151-329` 覆盖。 |
| 3 | Search 截断/total 展示（keyword/semantic 分别测试） | **不通过（Must M1）** | mode 标签、候选上限、可浏览条数、`count/returned` 兼容与 SavedState 已实现；但 semantic/hybrid 截断时 total 仍按精确“共找到 N 条”展示，且不识别契约冻结值 `total_scope=lower_bound`（详见 M1）。 |
| 4 | Jobs 列表 single-flight/seq/取消、详情 merge、SavedState 恢复 selectedJobId/polling intent、停止轮询不伪造 cancelled | 通过 | `JobsViewModel.kt:82-183,194-235`：`listJob` 单飞 + `listSeq` 换代 + force 取消旧请求；`publish()` 将 detail 合并到同 ID 列表项；`KEY_SELECTED_JOB_ID/KEY_POLLING_INTENT` 存 SavedState；`stopPolling` 只转 MANUAL/user，不改 `job.status`。`JobsViewModelWp8Test.kt:59-230` 覆盖；`JobPollingRunner.kt:104-148` 取消后 `ensureActive` 丢弃迟到结果。 |
| 5 | 通知乐观已读按 repository Result 对账/回滚并显示逐条重试 | 通过（含 Should S8） | `NotificationsViewModel.kt:136-242`：pending 去重；成功按服务端 `read` 对账；失败回滚 item/未读/notifyLastUnread 并记录 `readFailures` 逐条重试；`readAll` 失败保留未读并提示；刷新与 pending 互算；`NotificationAdapter/Activity` 显示逐条同步/失败 CTA。`NotificationsViewModelTest.kt:45-201` 覆盖。 |
| 6 | 历史单写：客户端不再 POST recordHistory | 通过 | `ArticleViewModel.kt:98-99` 已移除客户端 `recordHistory` 调用；全仓 grep 仅剩 ApiService/Repository 定义与注释，无调用点。后端 `main.py:1998-1999` 在详情 GET 对登录用户记录历史（单写 owner）；测试 `ArticleViewModelWp8Test.kt:41-67` 断言详情加载不发 `recordHistory`。 |
| 7 | 正文缓存/收藏切换不重建整页、不重 inflate | 通过（含 Should S7） | `ArticleRenderCache.kt:26-78` 主载荷按 detail 引用缓存、主 JSON 只编码一次；`ArticleActivity.kt:409-432` 仅在 `mainPushedFor` 变化时 render 主载荷，收藏切换只更新原生图标（模板 `article.js` 无收藏控件，不会陈旧）；清单/标签/相关公告按内容 diff 增量下发，`onPageStarted` 重置增量缓存。`ArticleViewModelWp8Test.kt:105-152` 400k 正文断言 build/encode 各 1 次；`ArticleActivity.kt:313-325` 收藏爆裂动画尊重 `AppMotion`。未发现当前路径下的正文/收藏陈旧（S7 为潜在维护风险）。 |
| 8 | 阅读位置/旋转恢复 | **不通过（Must M2）** | 已保存/恢复滚动位置且有 `pendingScrollRestore`（`ArticleActivity.kt:113-114,674-679,417-420`），但保存的是 WebView 物理像素、恢复给 `window.scrollTo` 的是 CSS 像素，密度>1 设备会按 density 倍偏移（详见 M2）。 |
| 9 | Home 四区块渐进加载：公告先显示、慢推荐/待办不阻塞；失败保旧+更新时间；单区块重试 | 通过（含 Should S3） | `HomeViewModel.kt:95-332` 四区块独立 `startBlock`/`seq`/取消/状态，`fetchLatest` 独立发布；失败保留旧数据与旧 `updatedAt`；`retryBlock` 只重跑目标区块；`HomeFragment.kt:251-260` 离线恢复只重试失败区块；`HomeViewModelTest.kt:59-186` 覆盖慢区块不阻塞与单区块重试。全局错误条仍 force 全量刷新（S3）。 |
| 10 | 管理写 401/403 统一 session invalid/permission UI；不 no-op 恢复；防重复提交；敏感表单清理 | 通过（含 Should S9） | `AdminSupport.kt:43-71` 统一 401/403 分类并触发 `SessionBus.expired`/`AdminUiBus`；`AdminSites/UsersViewModel.kt` 写入失败进入 `accessBlocked` 并拦截后续写/表单（`submitSite`/`submitCreateUser` 同步返回权限文案）；`AdminActivity.kt` 监听 401→登录、403→提示并 finish；两 Fragment blocked 态隐藏列表/禁用入口；`UserCreateSheet.kt:61-66,107-119` 关闭/失败/权限失效清空密码框；`ProfileViewModel.kt:723-738` 改密成功清空三个密码字段；`AdminAccessStateTest.kt:43-208` 覆盖 403/401/读失败/防重复。未发现“按钮恢复后必然失败重试”路径。 |
| 11 | 统一 Loading/Empty/Error/Partial/Offline 组件、retry-after、旧数据时间、无障碍公告 | 部分通过（Should S1/S2/S4；设备未验证） | 已新增 `UiStateKit/UiStateBinder`、`UiAnnouncer`、retry-after 文案、stale 文案（`UiStateKit.kt:22-110`）、多处 `contentDescription`/48dp 触控/`accessibilityLiveRegion`、`AppMotion`/`NetworkWatcher`。但调用点多以字符串传 `errorMessage` 导致 401/403/offline 分类失效（S1）；`UiStateBinder` 每次渲染重复播报（S2）；部分新 CTA 触控高度不足 48dp（S4）。 |
| 12 | 大字/横屏/窄屏/高对比度/动画关闭/键盘/离线恢复；TalkBack 实际朗读；RecyclerView/长正文 bind/scroll 性能 | 未验证 | 仅代码/布局层核查（多处 `wrap_content+minHeight`、`AppMotion`、`NetworkWatcher`、`tvFavNotice` liveRegion）；无设备/AVD/Espresso，未实测 TalkBack、字体 1.5x/2x、横屏、高对比度、动画关闭、键盘、离线恢复、WebView 帧率/内存。 |
| 13 | 兼容性/隐私/未误改既有 dirty | 通过 | `FavoriteResponse.removed/created` 为可空 additive；`SearchSemanticInfo/total_scope/has_more/candidate_limit/semantic*` 为可空 additive；未引入新依赖/DB/后端迁移/feature flag；未改变生产/密钥/用户数据；既有 dirty 文件 mtime 未被 WP8 触碰（见 §1.2）。 |

## 3. 问题清单

### Must（未修复则 FAIL）

#### M1 — semantic/hybrid 截断时 total 当成精确总数；冻结的 `total_scope=lower_bound` 未被识别
- 位置：
  - `app/src/main/java/com/xmsb/app/ui/search/SearchViewModel.kt:723-730`（`totalIsLowerBound` 只对 keyword 生效）、`:731-735`（`isTruncated` 已包含 `semanticCandidatesTruncated`）、`:799-810`（`headline`）、`:861-872`（`statusText` 结果句）
  - `app/src/main/java/com/xmsb/app/data/model/SearchModels.kt:83-84`（注释写 `candidate/exact`，未列 `lower_bound`）
  - `app/src/test/java/com/xmsb/app/ui/search/SearchViewModelTest.kt:155-203`（测试锁定错误预期）
- 证据：
  - 后端语义路径在某类候选数 > k 时置 `truncated=true`/`semantic_candidates_truncated=true`（`E:\news-insight\app\search_semantic.py:405-417`），最终 `total = len(public)`、`truncated = truncated`（同文件 `:662-672`）；被 top-K 截掉的命中不在 public 内，因此 `total` 只是下界（与 keyword 候选集 2000 截断同性质）。
  - Android `totalIsLowerBound` 在 semantic/hybrid 返回 false（即使 `truncated=true` 或 `semantic_candidates_truncated=true`），`headline` 输出“共找到 150 条结果”，`statusText` 走 `else -> 共找到 $total 条结果`，没有“至少/下界”；测试 `SearchViewModelTest.kt:181,187,195` 明确断言 `assertFalse(totalIsLowerBound)`、`assertEquals("共找到 150 条结果", headline)`、`assertFalse(text.contains("至少找到"))`。
  - 违反 WP8 要求（交接计划 L206：“按 mode 显示候选上限、total lower-bound/truncated、实际可浏览条数；keyword/semantic 分别测试”）与 WP9 契约（`wp9-contract-design.md:412,434`：`total_scope` 冻结 `exact|lower_bound`、`search` 在 `truncated=true` 时 `total_scope="lower_bound"`；SQL 原则“UI 在 truncated=true 或 total_scope!=exact 时不得显示无限定的‘共 N 条’”）。
  - 另外 keyword 分支只识别 `totalScope == "candidate" && hasMore == true`（`:727`），不识别冻结值 `"lower_bound"`；若后端按契约只发 `total_scope=lower_bound`（`truncated` 缺失/为 false 的边界），keyword 也会误报精确。
- 建议（小范围修复）：
  1. `totalIsLowerBound(s)` 统一按 `p.truncated || p.semanticCandidatesTruncated == true || p.totalScope == "lower_bound" || (p.totalScope == "candidate" && p.hasMore == true)`（按 mode 可保留 semantic 只在 truncated/flag/lower_bound 时为真；hybrid 的 keyword_truncated/complement_truncated 也经 `truncated` 覆盖）。
  2. `headline`/`statusText`/`resultScopeText` 在 lower-bound 时用“至少找到 N 条结果”“服务端 total=N 为下界”“结果可能不完整”；semantic 截断保留每类上限/无全局 2000 的说明。
  3. 更新 `SearchViewModelTest.kt:155-203` 的断言，并补 `search-semantic-truncated.json` 共享 fixture（含 `truncated/semantic_candidates_truncated/total_scope=lower_bound`）与 hybrid 截断用例。

#### M2 — 旋转/重建后阅读位置恢复单位不一致（物理像素当作 CSS 像素）
- 位置：
  - `app/src/main/java/com/xmsb/app/ui/article/ArticleActivity.kt:674-679`（`onSaveInstanceState` 保存 `binding.webView.scrollY`）
  - `app/src/main/java/com/xmsb/app/ui/article/ArticleActivity.kt:409-420`（`eval("try{window.scrollTo(0, $savedScrollY);}catch(e){}")`）
  - `app/src/main/assets/templates/article.html:5`（`viewport width=device-width, initial-scale=1`）
- 证据：`View.getScrollY()`/WebView 滚动位置以 View 物理像素计；模板是 `width=device-width, initial-scale=1`，JS `window.scrollY`/`window.scrollTo` 以 CSS 像素（=dp）计，二者相差 `resources.displayMetrics.density`。在 density=3 的设备保存 3000（≈1000 CSS px）后恢复执行 `window.scrollTo(0, 3000)` 会滚到 ≈9000 物理像素（被 clamp 到接近底部），阅读位置不是原位置。WP8 要求“大正文阅读位置…不跳回顶部 / 旋转、进程重建后的恢复”，此实现虽不回顶但会明显越位。
- 说明：这是静态代码/单位换算判定；本轮无设备/AVD，未实机复现，但逻辑确定。
- 建议：保存或恢复时做一次密度换算（例如 `savedScrollY = webView.scrollY / density` 保存，或恢复时 `window.scrollTo(0, savedScrollY / density)`）；并在 `render()` 之后等 DOM/布局稳定（同一 `evaluateJavascript` 队列后或 `requestAnimationFrame`）再滚动；补充滚动位置换算单测 + AVD 旋转/进程重建验收。

### Should（建议修复，不单凭此项判 FAIL）

1. **S1 — 统一状态组件在字符串错误路径丢失 401/403/offline 分类。** `UiStateKit.kt:56-109` 的 `present()` 仅对 `Throwable error` 判 `isOffline/isForbidden/isSessionExpired` 与 `retryAfterSeconds`；而 `ProfileFragment.kt:693-707,749-763`、`NotificationsActivity.kt:158-175` 等把已转成字符串的 `state.favError/histError/error` 以 `error=null, errorMessage=...` 传入，导致 401/403 也显示“加载失败 + 重试”，不是“登录状态已失效/当前账号无权限 + 重新登录/返回”；`UiStateKitTest.kt` 只覆盖 Throwable 路径。建议 VM 保存错误类型/Throwable 或 `UiError` 结构化字段，页面传对象；补字符串/typed 路径测试。
2. **S2 — `UiStateBinder` 每次渲染强制播报、未去重。** `UiStateBinder.kt:31` 每次 `bind()` 调 `announceForAccessibility`；`ProfileFragment.kt:707,763`、`NotificationsActivity.kt:175` 在每次 state 发射（包括 loading/同一错误重复发射）都会再次播报，容易打断 TalkBack；文件已有 `UiAnnouncer` 却未用于 binder。建议每屏维护 `UiAnnouncer` 或只依赖 `accessibilityLiveRegion=polite` 的文本变更播报，仅在阶段切换时 announce。
3. **S3 — 首页全局错误条点击仍全量强制刷新。** `HomeFragment.kt:143` `b.tvError.setOnClickListener { viewModel.load(force = true) }` 会重跑 4 个区块（5 个 API），与 WP8 “卡片独立重试不重跑全部 API”及实施报告“retryBlock 只重跑单区块”不一致；应复用同文件 `retryFailedBlocks()`（`:256-261`）或只重试失败区块。
4. **S4 — 新增 CTA 触控目标不足 48dp。** `item_notification.xml:77-85` 的 `tvReadRetry` `minHeight=32dp`；`fragment_profile.xml:391-402` 的 `tvFavNotice` 可点击但无 `minHeight`、仅 6dp 上下 padding（≈30dp）。不满足 WP8“点击目标至少规范目标”。建议 `minHeight=48dp` / `minWidth=48dp` 并补 padding。
5. **S5 — 收藏 pending 页/大小失败后的“卡住”边界。** (a) `ProfileViewModel.kt:408-410` 删除开始时取消在途 `favJob`；若此时正在加载另一 pending 页且本次删除全部失败（`:472-484` 不刷新），`favPendingPage` 保留而 `favLoading=false`，Fragment 以 pending 禁用翻页/隐藏重试（`:169,713-726`），用户只有重试删除成功才能脱困；(b) `changeFavPageSize` 在 `:364` 对当前显示尺寸提前 return、`:365` 对相同 pending 尺寸提前 return，失败的 pending 尺寸无法通过再点当前尺寸放弃。建议失败/取消时清理 pending（或提供取消/重试当前 pending 的显式 CTA），保留失败目标仅用于明确重试路径。
6. **S6 — `closePanel()` 返回上一 tab 时未 `persistNav()`。** `ProfileViewModel.kt:231-238` 走 backStack 分支只 `_state.update(tab=...)`，未写 SavedStateHandle；此时旋转/重建会恢复到旧 tab。建议在该分支末尾调用 `persistNav()`。
7. **S7 — 主载荷缓存与 `mainPushedFor` 的失效边界未绑定（潜在）。** `ArticleActivity.kt:409-421` 只在 `mainPushedFor != articleId` 时 render 主载荷；`renderCache.mainPayload` 在 `detail !== mainDetail` 时会重建（`ArticleRenderCache.kt:26-37`），但当前没有在 detail 引用变化时重置 `mainPushedFor`。现有唯一触发 `load()` 的 `retryAll()` 已显式重置，故当前无实际陈旧路径；但后续若增加“静默重载详情”会只发增量、不重渲正文。建议把 `mainPushedFor` 与 detail 引用/缓存代次绑定或抽成缓存方法。缓存当前正确性：收藏切换不重建/不重编码（`ArticleViewModelWp8Test.kt:105-152`）；`onPageStarted` 后增量 set* 会重发（`:143-147` 覆盖），未发现当前路径陈旧。
8. **S8 — 通知“服务端成功但 read=false”回滚没有逐条失败状态。** `NotificationsViewModel.kt:167-181` 对 `server.read == false` 回滚 item 与未读，但不写入 `readFailures`；只有异常路径（`:184-203`）显示“已读同步失败，点击重试”。虽然 item 回到未读可再点，但不符合“失败回滚或对账并显示逐条重试状态”的完整反馈。建议在该分支也写入失败说明（如“服务端未确认已读，点击重试”）。
9. **S9 — `launchMutation` 先 `start()` 后登记 map 的竞态（低风险）。** `AdminSitesViewModel.kt:226-236`、`AdminUsersViewModel.kt:351-361` 在 `mutation.start()` 之后才 `mutationJobs[key] = mutation`；若注入的 scope 使用立即/Unconfined 调度器，任务可能同步完成并在 `finally` 删除 key，随后 map 又被写回已完成的 Job（`onCleared` 时会多 cancel 一次，无功能错误但泄漏表项）。建议在 `start()` 前登记 map。

## 4. 独立测试命令与结果

### 4.1 环境
- 工作目录：`E:\androidapp`（Windows / PowerShell）
- `JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`ANDROID_HOME=D:\androidstudio\android-sdk`
- 已清除：`HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY`、`http_proxy`、`https_proxy`、`all_proxy`、`NO_PROXY`、`no_proxy`
- 未连接/调用 adb、模拟器、设备；未运行 Espresso/instrumented；未运行 `assembleRelease`

### 4.2 命令与实际结果
1. **首次命令（发现未真正执行）**
   - 命令：`.\gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon`
   - 实际：exit code 0，耗时 25.9s，`BUILD SUCCESSFUL in 25s`，`54 actionable tasks: 1 executed, 53 up-to-date`；`:app:testDebugUnitTest` 与 `:app:lintAnalyzeRelease`/`:app:lintReportRelease` 均 `UP-TO-DATE`（复用实现者缓存，**不作为独立证据**）。
2. **强制重跑命令（独立证据）**
   - 命令：`.\gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`
   - 实际：exit code 0，墙钟耗时 211.6s，Gradle 输出 `BUILD SUCCESSFUL in 3m 31s`，`54 actionable tasks: 54 executed`。
   - JUnit XML（`app/build/test-results/testDebugUnitTest/*.xml`，重跑时间 2026-12-31 17:00 左右）：**30 suites / 178 tests / 0 failures / 0 errors / 0 skipped**。
   - WP8 8 个新增测试类：`ProfileViewModelFavoritesTest` 7/0/0、`SearchViewModelTest` 6/0/0、`JobsViewModelWp8Test` 5/0/0、`NotificationsViewModelTest` 4/0/0、`ArticleViewModelWp8Test` 3/0/0、`HomeViewModelTest` 2/0/0、`AdminAccessStateTest` 4/0/0、`UiStateKitTest` 5/0/0（合计 36）。
   - `lintRelease`（`app/build/reports/lint-results-release.txt`）：**0 errors, 382 warnings**（与报告一致；主要仍为 OldTargetApi/UnusedAttribute/SetTextI18n/Overdraw/HardcodedText/RtlSymmetry 等既有告警；未逐条分类清零）。
   - Kotlin 编译告警（日志）：`ArticleActivity.kt:337:17 Condition is always 'true'` 1 条；`announceForAccessibility` deprecated 6 处（UiStateBinder/HomeFragment/JobsActivity/NotificationsActivity/ProfileFragment/SearchFragment）。
3. 日志存放（临时，非仓库）：`%TEMP%\wp8-review-gradle.log`、`%TEMP%\wp8-review-gradle-rerun.log`。

### 4.3 测试覆盖评价
- 新增测试真实覆盖了 pending page/失败保旧、removed 对账/末页回退、并发 3/去重、单条重试、SavedState（Profile/Search/Jobs）、作业 single-flight/迟到响应/详情 merge/停止轮询、通知回滚/重试/服务端对账、历史单写、正文缓存 400k 构建计数、首页慢区块不阻塞/单区块重试、管理 401/403 与防重复、UiStateKit 分类。
- 缺口：`SearchViewModelTest.kt:155-203` 把 semantic 截断的非下界展示写死为期望（M1 因此未被测试发现）；无 Article 滚动位置恢复/密度换算测试（M2）；无真实 Retrofit/后端契约测试（全为 `TestSupport.apiProxy` 假 ApiService）；无 `UiCopy.present` 字符串路径 401/403/offline 测试（S1）；无 Activity/Fragment 旋转/进程重建/无障碍仪器测试。

## 5. 未验证项（不得视为通过）

- 设备/模拟器：未运行 Espresso、androidTest、AVD、adb、真机；未验证旋转、进程杀死/Full 恢复、弱网/离线恢复、系统返回、横屏、折叠屏/窄屏。
- 可访问性：未实测 TalkBack 朗读/焦点顺序/checkbox 状态播报/重复播报、48dp 点击目标测量、1.5x/2x 大字、高对比度、系统动画关闭、键盘弹出布局。
- 真实后端/隔离 staging 联调：未向任何 API 发请求；`removed` 对账、搜索 `total_scope/semantic*`、通知 `read` 对账、管理写 401/403、历史 GET 单写均只做代码级只读核验（后端代码在 `E:\news-insight`，未改）。
- 性能：未测 WebView 长正文 bind/scroll 帧时间、内存、冷启动；仅有 JVM 缓存构建/编码计数。
- `assembleRelease`、Release 签名、CI workflow 未运行；lint 382 warnings 未分类。
- 共享 fixture `search-keyword-truncated.json` 中 `count=2` 与 `groups[].items` 合计 1 的差异未由 WP8 裁定（实施报告已交 WP9 owner；Android 优先用 count/returned、缺失才求和）。
- 无 WP8 开始前的源码快照，无法逐行证明既有 dirty 文件中 WP8 未做细微改写；仅以 mtime 与报告清单佐证（既有 dirty 文件 mtime 均早于 WP8 实施窗口）。

## 6. 结论

**最终结论：FAIL（存在 2 个 Must 未修复）**

- 实现质量总体较高：Profile 收藏 pending/removed 对账/有效页/限并发去重、Jobs single-flight/迟到防护/SavedState、通知回滚重试、历史客户端双写消除（后端 GET 单写已核验）、Article 正文主载荷缓存（收藏切换不重建/不重编码）、Home 分块渐进加载、管理 401/403 统一态与密码表单清理均已落地并有针对性的 JVM 测试；未发现误改既有 dirty 文件的证据。
- 但以下 2 个 Must 使其不能判定 PASS：
  1. **M1**：semantic/hybrid 截断时 `total` 仍按精确“共找到 N 条结果”展示，不识别冻结的 `total_scope=lower_bound`，且测试锁定该错误预期——违反 WP8“按 mode 显示 total lower-bound/truncated”及 WP9 契约。
  2. **M2**：文章阅读位置保存（View 物理像素）与恢复（JS CSS 像素）单位不一致，高密度设备旋转/重建后会偏移 density 倍（接近底部），违反阅读位置恢复要求；无设备未实机复现，但代码级确定。
- 独立门禁结果：强制重跑 `:app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks` exit 0，30 suites/178 tests/0 失败，lint 0 errors/382 warnings。测试通过不抵消上述 Must（尤其 M1 被错误测试固化）。
- 建议：修复 M1（含更新测试与共享 fixture）与 M2（含密度换算与设备验证）后重跑全量门禁；再按 WP11/设备授权补 Espresso/TalkBack/大字/横屏/真实后端隔离联调。Should 项可在同一修复窗口择机处理，至少优先 S1/S2/S4。
---

## 7. 复审（2026-12-31 17:21–17:27，M1/M2 与 S1–S9 修复后）

- 复审者：reviewer-wp8（仍为只读审查；仅追加本报告，未改代码/测试/生产，未 commit/push，未连设备/adb）。
- 复审输入：实施报告 `wp8-android-implementation-report.md` 第 9 节；当前 `E:\androidapp` 源码/测试/fixture；独立强制重跑 Gradle。
- 变更核对：本轮 WP8 修复文件 mtime 为 17:08–17:16，集中在报告 §9 所列文件（SearchModels/SearchViewModel、ArticleScrollPosition+test、ArticleActivity、UiStateKit/Binder、ProfileViewModel/Fragment/test、NotificationsViewModel/Activity/test、HomeFragment、两处布局、AdminSites/UsersViewModel、ArticleViewModelWp8Test、SearchViewModelTest、新增 `search-semantic-truncated.json`）；未触碰既有 dirty 的 ApiCall/AuthRepository/LoginViewModel 等文件，未改后端。

### 7.1 Must 复核

| Must | 结论 | 复核证据 |
|---|---|---|
| M1 搜索下界/截断语义 | **已修复/关闭** | `SearchViewModel.kt:723-730`：`totalIsLowerBound` 统一为 `truncated || semanticCandidatesTruncated == true || totalScope == "lower_bound" || (totalScope == "candidate" && hasMore == true)`；`:799-806` headline 用“至少找到 N 条结果”；`:814-835` `resultScopeText` 输出“服务端 total=N 为下界”、truncated/仅 lower_bound 的“结果可能不完整”、按 mode 候选上限与可浏览/服务端返回数；`:869-873` statusText 同样用“至少找到”。`SearchModels.kt` 注释更新为 `exact | lower_bound` 并兼容旧 `candidate`。测试 `SearchViewModelTest.kt:156-210`（semantic 截断）、`:212-251`（hybrid 截断）、`:253-281`（keyword 仅 lower_bound 无 truncated）、`:283-317`（新 fixture）均断言下界且否定“共找到 N 条”；新增 `app/src/test/resources/contract/search-semantic-truncated.json` 含 mode=semantic、truncated/semantic_candidates_truncated=true、total_scope=lower_bound、has_more=true。后端语义路径仍为下界来源（`news-insight/app/search_semantic.py:405-417,662-672`，未改）。 |
| M2 阅读位置单位换算 | **已修复/关闭（代码+JVM；设备未验证）** | 新增 `ui/article/ArticleScrollPosition.kt`：`cssYFromPhysical(physicalY,density)` 做物理像素→CSS 像素换算并处理非法/负值；`restoreScrollJs(cssY)` 双 `requestAnimationFrame` 后 `window.scrollTo` 并 clamp 负值。`ArticleActivity.kt:676-687` `onSaveInstanceState` 保存换算后的 CSS 像素；`:114-115` 恢复该 CSS 值；`:411-422` 主载荷 render 后以 `mainPushedGeneration` 判断并调用双 rAF 恢复；`:174-177`/`:207` 在 retryAll/onPageStarted 重置状态。`ArticleScrollPositionTest` 3 用例覆盖 density 3/2.75/2、非法/负 density、双 rAF 与负值 clamp，独立重跑通过。仍未在真机/AVD 做旋转/进程重建实测。 |

### 7.2 Should S1–S9 复核

| 项 | 结论 | 复核证据/说明 |
|---|---|---|
| S1 字符串错误路径分类 | 已修复 | `UiStateKit.kt:41-63,79-83,86-135` 新增 `phaseOf(Throwable)`/`phaseOfMessage(String)`/`errorPhase`/`retryLabel(phase)`；`present` 对字符串错误回退识别 401/403/离线，typed phase 优先。`ProfileViewModel.kt:64,80,352,579` 保存 `favErrorPhase/histErrorPhase`；`ProfileFragment.kt:695-701,758-764` 与 `NotificationsActivity.kt:162-168` 传入；`NotificationsViewModel.kt:42,86,116,132` 保存/清理 `errorPhase`。`UiStateKitTest` 新增字符串/typed 分类用例；`NotificationsViewModelTest` 新增 401 phase 用例。 |
| S2 播报去重 | 已修复 | `UiStateBinder.kt:14,25,28-33` 增加可选 `UiAnnouncer` 并在 `shouldAnnounce` 通过后才 `announceForAccessibility`；`ProfileFragment.kt:95-96,710-716,773-779` 使用 `favStateAnnouncer/histStateAnnouncer`；`NotificationsActivity.kt:46,177-183` 使用 `emptyStateAnnouncer`。 |
| S3 首页全局重试 | 已修复 | `HomeFragment.kt:143` 改为 `b.tvError.setOnClickListener { retryFailedBlocks() }`，只重试失败区块，复用 `:255-260`。 |
| S4 触控目标 | 已修复 | `item_notification.xml:77-85` `tvReadRetry` 增加 `minHeight/minWidth=48dp`；`fragment_profile.xml:391-399` `tvFavNotice` 增加 `clickable/focusable/minHeight=48dp`。 |
| S5 pending 卡住边界 | 主路径已修复（残余低优先边界见下） | `ProfileViewModel.kt:470-472` 删除开始取消在途翻页时清理 pending；`:361-402` 再点当前显示页/尺寸可 `cancelFavPendingNavigation()` 放弃失败 pending，再点失败目标明确重试；`:405-419` 取消在途并清理 pending/error/stale。新增测试 `ProfileViewModelFavoritesTest.kt:379,432`。残余：若 pending 页已失败（`favLoading=false`）后用户从旧页删除且删除也全部失败，`removeFavorites` 不清理 pending（仅 `favLoading=true` 时清），pager 仍禁用，需先重试删除成功触发刷新才能恢复翻页；属低优先级 Should，不阻塞 PASS。 |
| S6 closePanel SavedState | 已修复 | `ProfileViewModel.kt:232-237` backStack 分支补 `persistNav()`；新增测试 `ProfileViewModelFavoritesTest.kt:480`。 |
| S7 主载荷缓存代次 | 已修复 | `ArticleActivity.kt:82-83,413-422` 用 `mainPushedGeneration` 对比 `renderCache.mainBuildCount`，detail 变化推进代次并重渲主载荷；`onPageStarted`/`retryAll` 重置为 -1。`ArticleViewModelWp8Test.kt:148-157` 断言新 detail 后 build/encode 各递增且新 JSON 含新标题；原有收藏切换不重建（encode=1）测试保留通过。 |
| S8 read=false 逐条重试 | 已修复 | `NotificationsViewModel.kt:184-188` 在服务端成功但 read=false 的回滚分支写入 `readFailures[target.id]="服务端未确认已读，点击重试"`；`NotificationsViewModelTest.kt:145-171` 断言 `readFailures` 含“未确认”。 |
| S9 launchMutation 登记顺序 | 已修复 | `AdminSitesViewModel.kt:236-237`、`AdminUsersViewModel.kt:361-362` 均为 `mutationJobs[key] = mutation` 在 `mutation.start()` 之前。 |

### 7.3 复审独立测试命令与结果

- 环境：`E:\androidapp`；清空大小写 8 个代理变量；`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`ANDROID_HOME=D:\androidstudio\android-sdk`；未连设备/adb。
- 命令：`.\gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`
- 结果：**exit code 0**，墙钟耗时 **210.8s**，Gradle 输出 `BUILD SUCCESSFUL in 3m 29s`，`54 actionable tasks: 54 executed`（全部任务强制重跑，非缓存）；日志 `%TEMP%\wp8-review-gradle-round2.log`。
- JUnit XML（`app/build/test-results/testDebugUnitTest/*.xml`，最新 2026-12-31 17:23:58）：**31 suites / 189 tests / 0 failures / 0 errors / 0 skipped**（较首轮 30/178 +1 suite/+11 tests，与实施报告一致）。
- WP8 相关测试类：Profile 10、Search 9、Jobs 5、Notifications 5、ArticleViewModel 3、ArticleScrollPosition 3、Home 2、AdminAccess 4、UiStateKit 6，合计 47，全部 0 失败；首轮既有 178 测试全部保留通过，未发现回归。
- `lintRelease`（`app/build/reports/lint-results-release.txt`）：**0 errors, 382 warnings**（与首轮持平）；Kotlin 编译告警仍有 `announceForAccessibility` deprecated（UiStateBinder/HomeFragment/JobsActivity/NotificationsActivity/ProfileFragment/SearchFragment 等）与 `ArticleActivity` 冗余条件 1 条，不阻断构建。

### 7.4 复审后仍未验证项与遗留

- 设备/模拟器/AVD/Espresso/adb/真机仍全部未运行：M2 仅 JVM 单位换算与 JS 字符串测试，旋转/进程重建/弱网/离线/横屏/大字/TalkBack/焦点顺序/触控实测仍待设备授权验收。
- 真实后端/隔离 staging 联调仍未做（removed 对账、search total_scope/semantic、通知 read 对账、管理 401/403、历史单写仍为代码级/假 ApiService 验证）。
- `assembleRelease`/Release 签名/CI workflow 未运行；lint 382 warnings 未分类清零；WebView 长正文帧率/内存未测。
- 新增的 `search-semantic-truncated.json` 为 Android 镜像 fixture，权威副本在 `E:\insight-web` 尚未同步，需 WP9/lead 按共享 fixture 流程同步；`search-keyword-truncated.json` 的 `count=2` 与 `groups.items` 合计 1 差异仍交 WP9 裁定。
- S5 残余组合边界（失败 pending 未在途时删除也全失败，pending 保留导致 pager 暂不可用，重试删除成功后可恢复）为低优先级 Should，不阻塞本轮结论。
- 本轮仅写本报告；未改任何实现文件/测试/生产，未 commit/push/reset/clean。

### 7.5 复审最终结论

**最终结论：PASS（仅代码级审查 + JVM 门禁范围；不是设备/真实后端验收签核）**

- 首轮 2 个 Must（M1、M2）均已真实修复并有关键测试/新 fixture 佐证；S1–S9 主项均已修复且未发现回归；独立强制重跑 `:app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks` 通过：31 suites / 189 tests / 0 failures / 0 errors / 0 skipped，lint 0 errors / 382 warnings。
- 剩余：S5 的低优先残余组合边界（建议后续修）；§5 列出的设备/AVD/TalkBack/大字/横屏/真实后端联调/长正文性能与 `assembleRelease` 仍未验证；lint warnings 未清零。
- 上述未验证项不改变本轮针对 M1/M2/S1–S9 的复审结论，但不得据此宣称 WP8 已完成真机/生产联调或 WP11 最终验收。

