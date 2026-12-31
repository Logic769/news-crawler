# WP8 Android 用户操作、导航、恢复与可访问性实施报告

- 报告日期：2026-12-31（Asia/Shanghai）
- WP 编号 / owner：WP8 / wp8-android（共享任务 `task-5`，tree `tree-3415291689184691`）
- 范围：仅 `E:\androidapp` 与本报；未修改 `E:\news-insight` 或其他仓库；未 commit / push / reset / clean / stash。

## 1. 开始状态与工作区保护

- 开始 HEAD：`97fbf756066fb19da4cd017b01081ae74fbef403`，分支 `main`。
- 开始工作区：WP0 记录的 15 个已跟踪修改 + 48 个未跟踪文件（`app/` 下）。本轮全部保留，没有 reset/clean/覆盖；在其上做最小修改并新增文件。
- 本轮未连接任何设备/模拟器，未运行 adb、Espresso、instrumented test、AVD；未访问生产服务或数据库；未发送后端 HTTP 请求。
- 未读取/打印密钥、用户信息或私有配置；测试只使用合成 fixture/假 ApiService。

## 2. 修改文件（本轮）

### 新增主代码
- `app/src/main/java/com/xmsb/app/ui/common/UiStateKit.kt`：统一 `UiPhase`（LOADING/EMPTY/CONTENT/PARTIAL/ERROR/OFFLINE/FORBIDDEN/SESSION_EXPIRED）、`UiPresentation`、`UiCopy`（retry-after、离线/权限/会话文案、旧数据+更新时间）与 `UiAnnouncer` 去重。
- `app/src/main/java/com/xmsb/app/ui/common/UiStateBinder.kt`：把统一状态绑定到已有状态标题/描述/重试控件并发起无障碍 announcement。
- `app/src/main/java/com/xmsb/app/util/AppMotion.kt`：系统动画关闭（动画时长 0）时跳过装饰性动效。
- `app/src/main/java/com/xmsb/app/util/NetworkWatcher.kt`：默认网络恢复回调，用于离线恢复重试。
- `app/src/main/java/com/xmsb/app/ui/article/ArticleRenderCache.kt`：详情主载荷/JSON 与清单/标签/相关公告增量缓存。

### 修改主代码
- 数据/仓库：`data/model/ArticleDetailModels.kt`（FavoriteResponse 增加 `removed: Boolean?`/`created: Boolean?`）、`data/model/SearchModels.kt`（mode/count/returned/total_scope/has_more/candidate_limit/semantic 等 additive 字段）、`data/repo/MeRepository.kt`（removeFavorite 返回服务端 FavoriteResponse，不再丢 removed）、`data/repo/ArticleRepository.kt`（空响应 removed 保留 null）、`data/job/JobPollingRunner.kt`（restoreManual 恢复手动停止态且 refreshNow 可用）。
- 收藏/个人中心：`ui/profile/ProfileViewModel.kt`（pending page/size 成功后才改显示页；失败保留旧列表+旧页+stale 标记并保留待重试目标；按服务端 removed 扣总数；删除后刷新有效页；逐条在途去重；Semaphore 限并发 3；失败项记录/重试；tab/page/pageSize SavedStateHandle 恢复）、`ui/profile/ProfileFragment.kt`（旧页数据/重试提示、pending 页码禁用翻页、per-item 重试状态、checkbox contentDescription、无障碍播报）、`ui/profile/FavoriteAdapter.kt`（逐条取消中/失败重试显示与点击禁用）。
- 搜索：`ui/search/SearchViewModel.kt`（keyword/semantic/hybrid 模式、候选上限（keyword 2000/每类 100；semantic 每类 100 无全局 2000）、total 下界/truncated、服务端返回数/实际可浏览数、headline/resultScopeText/statusText、scope/clock 注入、显式 SavedState 持久化）、`ui/search/SearchFragment.kt`（按 mode 展示主标题与范围说明、播报）。
- 作业：`ui/job/JobsViewModel.kt`（loadJobs 单飞 + seq + 取消防迟到覆盖；详情结果 merge 到列表同 ID 项；SavedStateHandle 保存 selectedJobId/polling intent；停止轮询恢复为 MANUAL 且不伪造 cancelled；错误保留旧列表+retry-after 文案）、`ui/job/JobsActivity.kt`（旧列表更新失败提示与状态播报）。
- 通知：`ui/notification/NotificationsViewModel.kt`（乐观已读进入 pending；按 repository 成功/服务端 read 值/失败对账或回滚，恢复未读数与 notifyLastUnread；逐条失败记录/重试；重复点击去重；markAllRead 文案）、`ui/notification/NotificationsActivity.kt`（逐条同步/失败重试、离线恢复监听、stale footer、空态统一组件与播报）、`ui/notification/NotificationAdapter.kt`（逐条同步/失败重试 CTA、TalkBack 阅读描述）。
- 文章：`ui/article/ArticleViewModel.kt`（移除客户端 POST recordHistory；浏览历史单写 owner 为后端详情 GET；收藏以服务端 favorite 为准；scope 注入）、`ui/article/ArticlePayload.kt`（抽取 buildTagPayloads/buildRelatedPayloads 供增量更新复用）、`ui/article/ArticleActivity.kt`（缓存不可变正文主载荷/JSON，收藏切换不重建/不重编码/不重渲染正文；清单/标签/相关公告仅在变化时增量 set*；保存/恢复阅读位置，旋转/重建后滚动不回顶；动画关闭时跳过收藏爆裂）。
- 首页：`ui/home/HomeViewModel.kt`（四区块独立 job/加载/失败/updatedAt，公告先发布，慢推荐/待办不阻塞；失败保留旧区块和旧更新时间；retryBlock 只重跑单区块；整体 loading/error/refreshedAt 由区块汇总；可注入 scope/clock）、`ui/home/HomeFragment.kt`（区块级 stale 文案+更新时间+点击重试、span 占位、网络恢复只重试失败区块、错误播报）。
- 管理：`ui/admin/AdminSupport.kt`（AdminAccess: NONE/SESSION_INVALID/PERMISSION_DENIED 统一状态与文案）、`AdminSitesViewModel.kt`/`AdminUsersViewModel.kt`（401/403 统一写入 accessBlocked 并发出 AccessBlocked 事件；读写失败不再静默 no-op；blocked 后拒绝后续写请求、表单提交同步返回权限文案；保留 inFlight 防重复提交）、`AdminSitesFragment.kt`/`AdminUsersFragment.kt`（权限/会话失效统一状态 UI、禁用操作、关闭表单、播报）、`UserCreateSheet.kt`（关闭/失败清空初始密码输入）。
- 资源：`res/layout/fragment_profile.xml`（tvFavNotice、liveRegion）、`activity_notifications.xml`、`item_notification.xml`（逐条已读重试文案）、`activity_article.xml`、`activity_jobs.xml`、`fragment_search.xml`（48dp 触控目标/可伸缩顶栏）、`values/styles.xml`（PagerButton/StateRetry 48dp/最小宽度）。

### 新增测试（8 类 / 36 用例）
- `app/src/test/java/com/xmsb/app/TestSupport.kt`（假 ApiService proxy、awaitUntil、新测试 scope、fixture 构造）。
- `ui/profile/ProfileViewModelFavoritesTest.kt`（7）：pending page 成功前不改显示页；失败保留旧页/旧列表并标 stale，重试成功；removed=true 才扣总数、removed=false 不扣；删末页最后一项回退有效页；批量限并发 3 且去重；单条失败保留并可重试；SavedState 恢复 tab/page/size。
- `ui/search/SearchViewModelTest.kt`（6）：keyword 截断下界/候选上限/可浏览数；keyword 非截断+语义回退文案；semantic 截断每类上限/无全局 2000 下界；semantic 非截断；共享 fixture 与 returned 兼容字段；SavedState 重建恢复关键词/页码并重跑。
- `ui/job/JobsViewModelWp8Test.kt`（5）：loadJobs 单飞/force 取消/late response 不覆盖；失败保留旧列表；详情 merge 列表；停止轮询持久化 intent=false、不伪造 cancelled、恢复不自动请求且可 refresh；intent=true 重建继续轮询。
- `ui/notification/NotificationsViewModelTest.kt`（4）：乐观成功对账/在途去重；失败回滚未读+单条重试；服务端返回未读时回滚；全部已读失败保持/成功清零。
- `ui/article/ArticleViewModelWp8Test.kt`（3）：详情加载不 POST recordHistory；收藏以服务端结果为准且不重载详情；400k 长正文主载荷只构建/编码一次，收藏切换命中缓存，次增量仅在变化/页面重载后重发。
- `ui/home/HomeViewModelTest.kt`（2）：慢推荐/待办/分布不阻塞公告先显示；失败区块保留旧内容与旧 updatedAt、retryBlock 只重取该区块。
- `ui/admin/AdminAccessStateTest.kt`（4）：创建账号在途防重复提交+一次性临时密码；用户写 403 保持 PERMISSION_DENIED 并拦截后续写/表单；站点写 401 保持 SESSION_INVALID 并拦截；读 401 不再卡 loading 或进入空列表假象。
- `ui/common/UiStateKitTest.kt`（5）：Loading/Empty/Content/Partial/Offline 分类、retry-after 文案、403/401 CTA、旧数据+更新时间、播报去重。

## 3. 行为/契约变化与兼容性

- 浏览历史单写 owner：后端 `GET /v1/articles/{id}` 已调用 `record_history`（只读核验 `E:\news-insight\app\main.py:1942-1943`），Android 详情页不再 POST `/v1/me/history`。后端契约未改；`ArticleRepository.recordHistory` / `MeRepository.recordHistory` 保留供其他调用/兼容，但 ArticleViewModel 不再使用。
- 收藏删除：消费后端既有 `data.removed`（bool）；`created`、`removed` 都是 additive 可空字段，旧响应缺失时按 null 处理（不擅自扣总数，由刷新对账）。
- 搜索：兼容后端当前 `returned` 与共享 fixture 的 `count`，并解析 `mode/total_scope/has_more/candidate_limit/semantic*`；旧响应无 mode 时按是否含 semantic 块回退 keyword/semantic 判断。共享 fixture `search-keyword-truncated.json` 中 `count=2` 而 `groups[].items` 合计为 1（已记录，交给 WP9 契约 owner 核对）；Android 优先使用 count/returned，缺失才按 groups 求和。
- 未引入新依赖、无数据库/后端迁移、无 feature flag；所有变化可通过还原 Android 文件回滚。

## 4. 验证证据（实际运行）

环境：Windows；`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`ANDROID_HOME=D:\androidstudio\android-sdk`；已清除大小写全部代理环境变量（HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/http_proxy/https_proxy/all_proxy/NO_PROXY/no_proxy）。

- 定向新增测试：`gradlew.bat :app:testDebugUnitTest --no-daemon --tests ...`（8 个新测试类）先经历 1 次失败修复后全部通过；最终全量 XML 中 8 个新类 **36 tests / 0 failures / 0 errors**。
- 全量门禁：`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon`
  - 实际结果：**BUILD SUCCESSFUL in 2m 21s**，exit 0。
  - JUnit XML：**30 suites / 178 tests / 0 failures / 0 errors / 0 skipped**（基线 22 suites / 142 tests；本轮 +8 suites / +36 tests）。
  - lintRelease：**0 errors, 382 warnings**（基线 383 warnings；报告文件 `app/build/reports/lint-results-release.txt`）。主要 warning 类别仍为 SetTextI18n（拼接文案）、Overdraw、HardcodedText（既有硬编码中文）、RTL padding 等；未逐条清零，未将 0 errors 当作无问题。
  - Kotlin 编译告警：`announceForAccessibility` deprecated（系统 API 弃用，仍可用）与 `ArticleActivity` 的冗余条件判断 1 条，共约 10 条；未阻断构建。
- 产物证据（本地未提交）：`E:\news\.local\wp8-android-gradle-20261231.txt`（最终 Gradle 日志）。

## 5. 性能/质量/操作次数对比

- JVM 覆盖：新增加 36 个行为测试，覆盖迟到响应、单飞/换代、并发上限、失败回滚/重试、removed 对账、SavedState 重建与长正文缓存复用。
- 文章详情：收藏切换从每次重建整页 payload/编码改为命中不可变缓存（JVM 400k 正文字符串测试断言 mainBuildCount=1、mainEncodeCount=1）；WebView 实际帧率/内存未测。
- 收藏批量：从全局 favBusy 串行改为单批并发上限 3、同 ID 去重、失败保留重试；总请求数仍按每条一次 DELETE（未新增后端批量 API）。
- 首页：公告区块结果不再等待推荐/待办/分布；失败区块可单独重试，避免重跑全部 5 个 API。

## 6. 未验证/未完成项（不得视为通过）

- 设备/模拟器：未运行 Espresso、instrumented、AVD、adb、真机；没有任何真实 UI 路径/旋转/进程杀死/弱网测试结果。
- 可访问性：TalkBack 实际朗读/焦点顺序、checkbox 状态播报、48dp 点击目标测量、大字体（1.5x/2x）、横屏/窄屏、高对比度、系统动画关闭、键盘弹出布局、离线恢复，仅做了代码层与布局属性调整，未做设备目视/自动验证。
- 性能：未测 WebView 长正文 bind/scroll 帧时间与内存，仅做了纯 JVM 缓存复用结构测试；无法替代 WP11 的客户端性能验收。
- 真实后端/隔离 staging 联调：未启动或连接任何 API；搜索/收藏/管理写/历史的真实 HTTP 契约未验证。历史单写 owner 依赖只读核验到的后端 GET 行为，若后端后续改变需同步 WP9。
- 搜索 fixture：`count=2` 与 `groups.items` 长度 1 的差异未由本轮裁定；Android 已兼容两种计数字段并记录。
- 进程重建 Full 恢复：Search/Profile/Jobs 仅覆盖 SavedStateHandle 可保存的筛选/页码/selectedJobId/polling intent；未保存瞬时列表数据（重建后重新请求，符合本计划最小状态要求）；Profile 历史翻页仍沿用原有立即翻页模型（本轮按 WP8 条目只重做收藏翻页）。
- Android lint 仍有 382 warnings 未清零；Kotlin 弃用 API 告警未全部消除。

## 7. 隐私/迁移/部署影响与回滚

- 无部署、无生产写、无后端改动、无密钥/用户信息输出；仅为 Android 源码/资源与 JVM 测试。Gradle 构建产生的 `app/build` 产物和 `.local` 日志为本地证据。
- 回滚：按文件撤销本轮 Android 修改即可；无 schema/存储迁移/feature flag。新增可空字段均向后兼容旧服务端响应。

## 8. 结论

- 完成 WP8 的 P0/P1 代码层实施与 JVM 证据：收藏 pending/removed 对账、搜索 mode/截断、作业单飞与恢复、通知回滚重试、文章历史单写与渲染缓存、首页分块、管理权限态与敏感表单清理、统一状态/旧数据/retry-after/无障碍辅助组件。
- 全量 JVM 178 tests 通过，lintRelease 0 errors/382 warnings；设备/Espresso/AVD/真实后端联调与视觉可访问性验收均**未验证**（本轮无设备授权）。
---

## 9. 独立审查修复说明（2026-12-31 复核后追加）

审查报告：`E:\news\docs\implementation-reports\wp8-android-review.md`（结论 FAIL：M1/M2）。本轮已修复 M1/M2 及 S1–S9，未修改后端仓库，未 commit/push/reset/clean，未连接设备。

### Must 修复
- **M1（搜索下界/截断语义）**：
  - `SearchViewModel.totalIsLowerBound` 统一判定 `payload.truncated || payload.semanticCandidatesTruncated == true || payload.totalScope == "lower_bound" || (payload.totalScope == "candidate" && payload.hasMore == true)`，不再仅 keyword 生效。
  - `headline`/`statusText` 在 lower-bound 时输出「至少找到 N 条结果」；`resultScopeText` 输出「服务端 total=N 为下界」、按 mode 的候选上限/实际可浏览条数/服务端返回条数；仅 lower_bound 无 truncated 标记时也追加「结果可能不完整」。semantic/hybrid 截断保留每类上限与无全局 2000 条截断说明。
  - `SearchModels.kt` 注释更新为冻结契约 `exact | lower_bound`（兼容旧 `candidate`）。
  - 测试：更新 semantic 截断断言为下界「至少找到 150 条」；新增 hybrid 截断下界测试、keyword `total_scope=lower_bound`（truncated=false）测试、共享形状 fixture 测试；新增 Android 镜像 fixture `app/src/test/resources/contract/search-semantic-truncated.json`（含 `mode=semantic`、`truncated=true`、`semantic_candidates_truncated=true`、`total_scope=lower_bound`、`has_more=true`、`semantic.candidates=150`）。按约束未改 `E:\insight-web` 权威副本，需 WP9/lead 同步镜像。
- **M2（阅读位置物理/CSS 像素）**：
  - 新增 `ui/article/ArticleScrollPosition.kt`：`cssYFromPhysical(scrollY, density)` 用 density 将 `WebView.scrollY` 物理像素换算为 CSS 像素；`restoreScrollJs(cssY)` 在 render 后以双 `requestAnimationFrame` 等布局稳定再 `window.scrollTo(0, cssY)`。
  - `ArticleActivity.onSaveInstanceState` 保存换算后的 CSS 像素；`onCreate` 恢复该值；`pushToWebIfReady` 主载荷 render 后执行双 rAF 恢复；`retryAll` 重置恢复状态。
  - 新增 `ArticleScrollPositionTest`（3 用例）：density=3/2.75/2 换算、非法/负值安全归零、restore JS 双 rAF 与负值 clamp。

### Should 修复
- **S1**：`UiCopy` 新增 `phaseOf(Throwable)`、`phaseOfMessage(String)`、`present(..., errorPhase)` 与 `retryLabel(phase)`；字符串错误路径可识别 401/403/离线，typed phase 优先。Profile 收藏/历史与 Notifications 状态保存 `favErrorPhase/histErrorPhase/errorPhase`，Fragment/Activity 透传给统一状态组件；补字符串/typed 路径测试与通知 401 测试。
- **S2**：`UiStateBinder.bind` 增加 `announcer: UiAnnouncer?`，仅当 `UiAnnouncer.shouldAnnounce` 通过时才 `announceForAccessibility`；Profile 收藏/历史与 Notifications 空态各使用独立去重器，避免每次渲染重复打断 TalkBack。
- **S3**：`HomeFragment` 全局错误条点击改为 `retryFailedBlocks()`（只重试失败区块），不再 `load(force=true)` 全量重跑 4 区块/5 API。
- **S4**：`item_notification.xml` `tvReadRetry` 由 minHeight=32dp 改为 minHeight/minWidth=48dp；`fragment_profile.xml` `tvFavNotice` 增加 minHeight=48dp、gravity=center_vertical、clickable/focusable。
- **S5**：
  - 删除开始取消在途收藏列表请求时，若处于 `favLoading` 同步清理 `favPendingPage/favPendingPageSize`，删除全部失败也不会留下 pending 卡死翻页；失败项仍保留逐条重试。
  - `changeFavPageSize` 再点当前显示尺寸会调用 `cancelFavPendingNavigation()` 放弃失败的 pending 尺寸/页码；`changeFavPage` 再点当前显示页同样取消失败 pending，再点失败目标页则明确重试；新增 `cancelFavPendingNavigation()` 取消在途请求并清理 pending/error/stale。
  - 新增 2 个测试：删除取消在途翻页且全部失败后 pending 被清理、仍可继续翻页；失败 pending 尺寸被当前尺寸点选放弃后可继续翻页。
- **S6**：`ProfileViewModel.closePanel()` 的 backStack 返回分支补 `persistNav()`，并新增测试验证返回上一 tab 后 SavedStateHandle 更新。
- **S7**：`ArticleActivity` 用 `mainPushedGeneration` 绑定 `ArticleRenderCache.mainBuildCount`（detail 实例变化推进代次并失效主 JSON），不再仅比较 articleId；`onPageStarted`/`retryAll` 重置代次；测试断言新 detail 后 mainBuildCount/mainEncodeCount 均递增且新 JSON 含新标题。
- **S8**：`NotificationsViewModel` 在 repository 成功但 `server.read == false` 回滚分支写入 `readFailures[target.id] = "服务端未确认已读，点击重试"`，适配器显示逐条重试 CTA；测试补断言。
- **S9**：复查当前 `AdminSitesViewModel/AdminUsersViewModel.launchMutation`，`mutationJobs[key] = mutation` 已在 `mutation.start()` 之前（当前文件顺序已满足要求）；补充注释明确先登记 map 再启动，未做破坏性改动。

### 复核后实际门禁结果
- 全量命令：`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon`（清代理，JAVA_HOME/ANDROID_HOME 同前）
  - `BUILD SUCCESSFUL in 2m 41s`，exit 0；日志：`E:\news\.local\wp8-android-gradle-review-fix-20261231.txt`。
  - JUnit XML：**31 suites / 189 tests / 0 failures / 0 errors / 0 skipped**（审查前 30/178；本轮 +1 suite / +11 tests）。
  - WP8 相关测试：Profile 10、Search 9、Jobs 5、Notifications 5、ArticleViewModel 3、ArticleScrollPosition 3、Home 2、AdminAccess 4、UiStateKit 6，合计 **47**，全部 0 失败。
  - lintRelease：**0 errors, 382 warnings**（警告数与审查前持平；主要为既有 SetTextI18n/Overdraw/HardcodedText/RtlSymmetry 等；未逐条清零）。
  - Kotlin 编译告警：`announceForAccessibility` deprecated 4 处、`ArticleActivity` 冗余条件 1 条，未阻断构建。

### 仍未验证（不变）
- 无设备/AVD/Espresso/adb/真机：M2 密度换算仅 JVM 单测，旋转/进程重建仍待设备验收；TalkBack/大字/横屏/高对比/动画关闭/键盘/离线恢复仍未设备验证。
- 无真实后端/隔离 staging 联调；共享 fixture 的 Web 权威副本需 WP9 同步；长正文 WebView 帧率/内存未实测。