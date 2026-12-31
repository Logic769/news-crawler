# WP11 Android xmsb AVD 仪器化与真实 UI 路径验收报告

- 日期：2027-01-01（Asia/Shanghai）
- 任务：shared task-36「WP11 Android xmsb AVD 仪器化与真实 UI 路径验收（已授权）」
- Timeline：tree=tree-3415291689184691；task-36
- 范围：仅在 AVD **xmsb** 上启动/测试/关闭模拟器；仅本机回环隔离 staging/mock；未改业务源码，未 commit/push，未连接生产。
- 结论：**设备与隔离 staging 上的关键 UI 路径验收完成，28/28 脚本断言通过（含 2 处探针选择器修正后复验）；既有 Espresso 首次运行 4/6 通过（2 条测试断言漂移），经 §8 仅修改 androidTest 后以 `connectedDebugAndroidTest`（仅 xmsb serial）复跑 **6/6 通过**；管理员 403/401 的 UI 只读态未完成（仅 API 层核验 403/401）；模拟器已关闭并确认 qemu 退出。是否触碰生产：否。**

## 1. 设备与约束核验

- AVD：xmsb（`C:\Users\<redacted>\.android\avd\xmsb.avd`，android-35 google_apis x86_64，pixel_5 profile）。
- 启动命令（显式 -avd xmsb -port 5556）：
  `emulator.exe -avd xmsb -port 5556 -no-snapshot-load -no-snapshot-save -no-boot-anim -no-audio -no-window`
- 启动后只读核验：`adb -s <xmsb-serial> emu avd name` → `xmsb OK`；`getprop ro.boot.qemu.avd_name` → `xmsb`；`sys.boot_completed` → `1`；model `sdk_gphone64_x86_64`；Android 15 / API 35；x86_64；1080×2340 @440 dpi；boot completed in 28,755 ms。完整输出：`E:\news\.local\wp11-android-avd\device-info.txt`。
- **serial 脱敏**：报告不写实际 serial；所有 adb/am/input/screencap/logcat/uiautomator 命令均显式 `-s <xmsb-serial>`，Gradle 设 `ANDROID_SERIAL=<xmsb-serial>`。
- **MuMu 未触碰**：`adb devices -l` 只读列表中可见 `127.0.0.1:16384`（MuMu），但整个验收未对它执行任何 adb/安装/清理/配置/进程操作；本项目所有操作仅针对 xmsb 串口。结束时该无关设备仍在列表中（未触碰）。
- 模拟器为 xmsb 专属，无物理真机；仅 AVD 结果，不等同于真机。测试结束已执行 `pm clear com.xmsb.app` 清理本应用测试会话，再 `adb -s <xmsb-serial> emu kill`。

## 2. 隔离 staging 后端（不触生产、不调用真实 LLM）

- 代码：`E:\news-insight` 当前工作区代码（HEAD `2a4c55c`，原有 dirty 均保留，本轮未修改）。
- 临时 DATA_DIR：`E:\news\.local\wp11-android-avd\staging-data`（全新独立 SQLite/WAL）。
- 环境：`NEWS_SOURCE_MODE=demo`、`LLM_API_KEY=`（空）、`LLM_KILL_SWITCH=1`、`EMBEDDING_BACKEND=none`、`RERANK_ENABLED=0`、`STAGE_QUEUE_MODE=off`、`JOB_AUTO_RECOVERY_ENABLED=0`、`INSIGHT_REQUIRE_AUTH=1`、随机 `INSIGHT_API_KEY`、随机管理员密码。凭据仅存于本地 `.local\...\staging-credentials.json`，不写入本报告。
- 预置合成数据（均非生产数据）：
  - 2 个合成账号：`stagingadmin`（admin）、`staginguser`（user）；
  - 先以 demo 内置新闻跑 `python -m app analyze --limit 20`：5 篇合成文章、8 条标签/抽取、3 条未读通知（LLM 禁用，规则引擎）；
  - 另插入 2,005 篇合成“project 样本”文章（标题/正文/归一列）用于触发搜索候选上限截断；给 1 篇 demo 文章标题追加唯一 ASCII 词 `exacthit` 用于精确搜索（仅为让 adb input 输入 ASCII，不涉及真实数据）；
  - 收藏 1 条、浏览历史 2 条（每用户；验收前重置为确定性状态）、2 个 paused 作业：`wp11-paused-manual`（kill_switch，next_action=manual_resume）与 `wp11-paused-budget`（budget，next_action=manual_resume，retry_after 2027-01-01T02:00:00Z）。
- 服务：真实 news-insight `uvicorn app.main:app` 绑 `127.0.0.1:18083`；其前仅回环的故障注入代理 `127.0.0.1:18082`（正常透传，仅用于收藏/通知失败注入与离线测试，日志只记 method/path/status，不记 token/body）；既有 mock server 临时运行于 `127.0.0.1:18080`（仅用于原 Espresso，因其硬编码 mock token/art-001 合成数据）。`adb reverse tcp:18082 tcp:18082`、`tcp:18080`。
- API 探测证据（`staging-api-probe.json`）：`/health` → `news_source_mode=demo, llm_enabled=false, auth_enabled=true`；`/v1/search?q=项目&mode=keyword` → `truncated=true, total=2000, total_scope=lower_bound, has_more=true`，`project` 同；`exacthit` → `total=1, total_scope=exact`；`/v1/jobs` → 2 个 paused，`recovery.state=paused, next_action=manual_resume, resume_available=true`；普通用户访问 `/v1/admin/stats` → **403**；无凭据访问 `/v1/articles` → **401**。

## 3. 实际执行命令与结果

### 3.1 构建与安装（xmsb）

- 清空全部大小写代理变量，`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`，`ANDROID_HOME=D:\androidstudio\android-sdk`，`ANDROID_SERIAL=<xmsb-serial>`。
- mock 目标（既有 Espresso）：`gradlew.bat :app:assembleDebug :app:assembleDebugAndroidTest -Pxmsb.apiBaseUrl=http://127.0.0.1:18080/insight/api/ --no-daemon` → BUILD SUCCESSFUL in 1m10s；APK SHA-256 `AB18971BF8DC4A5E3B4A53419214EFC5C45DFF8E463AB6827A7622BFB5BAEA10`（`apk-mock/app-debug-mock.apk`）。
- staging 目标（真实后端 UI 验收）：`gradlew.bat :app:assembleDebug -Pxmsb.apiBaseUrl=http://127.0.0.1:18082/ --no-daemon` → BUILD SUCCESSFUL in 53s；APK SHA-256 `FAF2CBAFAE507F29639EFA9B295FBE45141D96F86DDF720F345FA77C98651A47`（`apk-staging/app-debug-staging.apk`）。
- 安装：`adb -s <xmsb-serial> install -r -t <apk>` 均 Success；`pm grant com.xmsb.app android.permission.POST_NOTIFICATIONS`。

### 3.2 既有 instrumented / Espresso（mock 目标）

- 命令：`adb -s <xmsb-serial> shell am instrument -w -r -e class com.xmsb.app.Wp11AcceptanceTest com.xmsb.app.test/androidx.test.runner.AndroidJUnitRunner`（未使用不带 serial 的 connected 任务）。
- 结果（首次，修复前；§8 已修复并复跑为 6/6 通过）：**6 条中 4 通过 / 2 失败**；日志 `androidtest-mock-instrument.log`、`logcat-espresso-mock-full.txt`（FATAL 0 / ANR 0）。通过：`adminLogin_AdminConsole`、`adminArticle_ChecklistGenerate`、`logout_clearsSessionAndSearchHistory`、`unauthorized401_clearsSessionAndHistory`。
- 失败 1：`editorHome_Category_Search_Detail_Favorite` — `onView(withText("2026 年度重点研发计划项目申报通知")).check(isDisplayed())` 抛 `NoMatchingViewException`；当前首页分块异步加载，旧测试在 `homeTabBar` 后无等待立即断言，属测试时序/断言漂移（非崩溃，logcat 无 FATAL/ANR）。
- 失败 2：`adminJobsPage_LifecycleAndStates` — 测试期待 `tvErrorText` 含原始 `upstream_timeout`，当前 WP9 审查 S1 已脱敏为 `上游分析超时 · 原因：作业执行异常`；属测试断言与已实施的安全文案行为不一致（非应用缺陷/非崩溃）。首次运行时未改测试/业务代码，如实记为失败；随后按 lead 授权仅在 §8 修改 androidTest 测试并复跑 6/6 通过。

### 3.3 真实 staging 的 adb/UIAutomator 流程

- 驱动：`drive_staging.py` + 续跑脚本 `drive_tail*.py`；结果文件 `acceptance-results.json`，日志 `acceptance-run.log` / `acceptance-tail*.log`。
- **最终结果：28 步 / 28 通过**（含以下探针修正后复验）。覆盖：
  - A 登录与首页分块：user 登录 → 主壳；最新/推荐/概览三 Tab 分块可见（最新列表、推荐+分类分布、概览统计+待办空态），`02-home-top.png`、`03-home-recommend.png`、`04-home-overview.png`。
  - B 搜索下界：`project` → `tvStatus=至少找到 2000 条结果`；`tvStatusDetail` 明确“关键词检索（语义不可用，已回退） · 候选上限 2000 条（每类最多返回 100 条） · 服务端 total=2000 为下界，候选集已截断（结果可能不完整） · 实际可浏览 100 条…”，分页“第 1 / 10 页”；`04-search-lower-bound.png/.xml`。
  - C 详情/收藏/历史：`exacthit` 精确搜索 `共找到 1 条结果`；打开详情 WebView；浏览历史行数 1→2 且 `POST /v1/me/history` 计数 0→0（单写 owner 为后端详情 GET）；收藏 POST → UI `取消收藏` + DB 有记录；收藏 DELETE → UI `收藏` + DB 删除；历史页显示该文章；收藏页显示预置收藏。
  - D 收藏失败重试：代理注入 `POST /v1/me/favorites/batch-delete 503` → 条目保留、`tvUnfavorite=重试取消`、提示“有 1 条取消失败，点击重试”、DB 未变；恢复 normal 后点重试 → DB 收藏 0、UI 空态。
  - E 通知已读对账：3 条未读；代理注入 `POST /v1/notifications/{id}/read 503` → 提示“已读同步失败，点击重试”、`notification_reads=0`；normal 后点重试 → `notification_reads=1`；点“全部已读” → `notification_reads=3`，UI/DB 一致。观察：从通知点击会同时进入文章详情；返回通知页后失败态/重试可见（已按此验证，不掩盖该产品行为）。
  - F 401（普通用户）：DB 撤销 user 会话后触发搜索请求 → 返回登录页；prefs 仅余 `home.tab`，`auth.token/auth.user/search.history` 均清除（`prefs-keys-after-user-401.json`）。
  - G 管理员作业：管理员登录 → 管理控制台统计（文章总量 2010）→ 主壳 → 个人中心/软件设置/作业状态 → “共 2 个作业”；点击 `wp11-paused-manual` → `tvStatus=已暂停（服务已停用）：冷却已结束，需手动恢复`，`btnResumeJob` 文案“恢复作业”且 enabled；点击 → proxy 记录 `POST /v1/jobs/wp11-paused-manual/resume -> 202`（1 次），DB 作业 `status=succeeded, error_category=None, finished_at=2026-12-31 18:56:20`。
  - G5/G6 旋转：JobsActivity 横屏内容 bounds `[136,0][2340,1080]`，作业输入框保留 `etJobId=wp11-paused-manual`（首次断言用 `tvSelectedTitle` 因横屏详情摘要位于折叠下方而失败；修正探针为读取 `etJobId` 后复验通过）；转回竖屏 bounds `[0,0][1080,2340]`，`tvSelectedTitle=当前作业：wp11-paused-manual`。
  - H 进程重建：搜索 `project` 结果页 → HOME → `am kill com.xmsb.app`（pid 26352→空）→ 启动器重进 → 关键词/结果恢复；Profile 收藏面板 → 同样杀进程（pid 28488→空）→ 重进 → 收藏面板+条目恢复。
  - I 大字体/深色：`font_scale=1.5` 重启后首页正常（`homeTabBar` 可见）；`cmd uimode night yes` 首页正常；随后已恢复 1.0/浅色。
- **未完成项（不得视为通过）**：J 阶段管理员 403/401 的 UI 只读态未完成——在深色重置后尝试打开 AdminActivity 时 25s 内未出现“管理控制台”（`am start` 对非导出 Activity 受系统限制；随后仅执行了 API 层 401/403 核验）。因此 `30-admin-403-denied`、`31-admin-401-login` 截图不存在；已保留 staging API 层 403/401 结果，不把该 UI 路径记为通过。

## 4. 失败/漂移与证据索引

### 4.1 失败/异常项
1. 既有 Espresso 2 条失败（见 §3.2）：旧测试等待/文案断言漂移；首次 4/6，已按 §8 仅修复 androidTest 后复跑 6/6 通过。
2. G5 首次断言失败：横屏后 `tvSelectedTitle` 不在当前视口 XML（详情摘要在折叠下方），使用 `etJobId` 复核确认状态保留；最终结果记为通过并保留原始失败日志 `acceptance-tail2.log`。
3. J 管理员 UI 403/401 只读态未完成（见 §3.3）；API 层核验为 403（普通用户/管理接口）与 401（无凭据）。
4. 测试脚本本身经历多次选择器修正（首页按 Tab 显隐、搜索按钮 `ivSearch/btnSearch`、精确结果 `tvTitle`、通知失败后返回、通知/文章返回键），均未改业务源码；最终结果 28/28。原始失败运行日志保留在 `acceptance-run.log`/`acceptance-tail*.log`。

### 4.2 脱敏证据索引（均在 `E:\news\.local\wp11-android-avd\`）
- 设备/环境：`device-info.txt`、`staging-init.log`、`staging-analyze.log`、`staging-seed.log`、`staging-api-probe.json`、`staging-server.log/.err.log`、`staging-proxy.log`、`mock-server.log`、`build-mock.log`、`build-staging.log`、`install-mock.log`、`install-staging.log`。
- 仪器化：`androidtest-mock-instrument.log`、`logcat-espresso-mock-full.txt`。
- UI 结果/日志：`acceptance-results.json`（28/28）、`acceptance-run.log`、`acceptance-tail.log`、`acceptance-tail2.log`、`acceptance-tail3.log`、`server-evidence-summary.json`、`prefs-keys-after-user-401.json`。
- 截图（PNG，全部 xmsb 截屏，无真实用户数据；对应 XML 同名）：
  - `01-login.png` 登录页；`02-home-top.png` 首页最新；`03-home-recommend.png` 推荐/分类分布；`04-home-overview.png` 概览统计/待办空态；`03-home-blocks.png`（返回最新后的复拍）。
  - `04-search-lower-bound.png` 搜索下界提示；`05-search-exact.png` 精确 1 条；`06-article-detail.png` 文章详情 WebView；`07-favorited.png` 收藏成功；`08-history.png` 浏览历史；`09-favorites.png` 收藏列表。
  - `10-favorite-fail.png` 取消失败/重试；`11-favorite-removed.png` 重试后空态；`12-notifications.png` 未读列表；`13-notify-fail.png` 已读失败重试；`14-notify-read.png` 单条对账；`15-notify-allread.png` 全部已读。
  - `16-401-login.png` 会话失效回登录；`17-admin-console.png` 管理控制台；`18-admin-main.png` 管理员主壳；`19-jobs-list.png` 2 个作业；`20-jobs-paused.png` 暂停态+恢复按钮；`21-jobs-resumed.png` 恢复后终态；`22-jobs-landscape.png` 横屏；`23-jobs-portrait.png` 竖屏恢复。
  - `24-search-before-kill.png`、`25-search-after-kill.png` 进程重建（搜索）；`26-profile-before-kill.png`、`27-profile-after-kill.png` 进程重建（收藏面板）；`28-font15-home.png` 1.5× 字体；`29-dark-home.png` 深色首页。
  - `failure.png/.xml` 为 J 阶段未达管理台的当前屏快照（不作为通过证据）。
- 日志汇总：`logcat-staging-full.txt`（8.0 MB，已脱敏仅设备日志）、`logcat-staging-summary.txt`：**FATAL EXCEPTION 0；ANR in com.xmsb.app 0；XmsbNet 6 行（仅状态）**。仪器化 logcat 亦 FATAL 0 / ANR 0。
- 服务端证据：`server-evidence-summary.json` 记录 `post_me_history_total=0`、`post_favorites_batch_delete_total`（成功/失败合计）、`post_resume_202_total=1`、`admin_users_total`、代理 `CTL`/`synthetic` 行、最终 job 状态。

## 5. 未覆盖/限制

- 无物理真机；仅 AVD xmsb，结果不等同真机。Release APK/签名、生产后端、真实 LLM/embedding、真实 30s Socket 超时、飞行模式、TalkBack 实际朗读、高对比度/窄屏矩阵、真实管理员写入类 CRUD 均未执行。
- 管理员 403/401 的 **UI 只读态**未完成（仅 API 403/401 与普通用户 401 UI 验证）。
- 既有 Espresso 2 条失败（测试漂移），未修改测试代码；如要全绿需同步断言/等待并重跑（不在本任务“不改业务源码”范围）。
- 搜索下界使用合成 2005 篇样本触发；语义检索因 `EMBEDDING_BACKEND=none` 走关键词回退路径，语义/混合检索与 embedding 覆盖未验证。
- 通知失败场景观察到点击会同时跳转文章详情，返回后展示失败重试；未据此判定为缺陷。

## 6. 关闭确认

- `adb -s <xmsb-serial> emu kill` → `OK: killing emulator, bye bye  OK`（2027-01-01 03:01 左右）。
- 之后 `adb devices -l` 仅剩无关的 MuMu `127.0.0.1:16384`（未触碰）；xmsb serial 已消失；`Win32_Process` 查询 `-avd xmsb` / `qemu-system-x86_64*` 无残留 → **NONE**。
- 本次启动的三个本地测试服务端口 18080（mock）/18082（代理）/18083（staging）已全部停止，监听查询 → **NONE**；`shutdown-confirm.txt` 已落盘。

## 7. 是否触碰生产

**否。** 未连接生产、未读写生产数据库/配置/密钥/真实用户数据，未调用真实付费 LLM，未改业务源码，未 commit/push；全部网络交互仅在本机回环 18080/18082/18083 与 xmsb 模拟器之间；MuMu 从未被任何命令寻址。

## 8. 补充：既有 Espresso 测试漂移修复与 connectedDebugAndroidTest 复跑（2027-01-01 追加）

- 授权范围：仅修改 `E:\androidapp\app\src\androidTest\java\com\xmsb\app\Wp11AcceptanceTest.kt`（该目录在仓库中为未跟踪 `?? app/src/androidTest/`）与本报告；未改业务源码，未 commit/push。
- 修改内容：
  1. 新增轮询辅助 `waitForText(text, timeoutMs = 25_000)`：每 250ms 对 `onView(withText(text)).check(matches(isDisplayed()))` 重试，超时抛出含文本的 AssertionError。`editorHome_Category_Search_Detail_Favorite` 在 `waitForId(R.id.homeTabBar)` 后改用 `waitForText("2026 年度重点研发计划项目申报通知", 25_000)`，保留原“标题必须显示”的业务断言，仅增加对首页分块异步加载的等待。
  2. `adminJobsPage_LifecycleAndStates` 在失败作业分支保留“上游分析超时”断言，将原期待原始 `upstream_timeout` 改为 `waitForTextContains(R.id.tvErrorText, "原因：作业执行异常")`，对齐 WP9 S1 的 user-safe 文案；保留失败状态、停止按钮 GONE 等权限/状态断言。
- 重启设备与隔离后端：`emulator -avd xmsb -port 5556 -no-snapshot-load -no-snapshot-save -no-boot-anim -no-audio -no-window`；启动后确认 `getprop ro.boot.qemu.avd_name=xmsb`、`emu avd name=xmsb OK`、`sys.boot_completed=1`、boot completed in 54,403 ms。临时 DATA_DIR 隔离 staging 在 `127.0.0.1:18083` 正常（demo/规则、无 LLM）；既有 Espresso 硬编码 mock token/art-001 数据，因此测试目标仍为隔离 `mock_server.py`（`127.0.0.1:18080`）+ `adb reverse tcp:18080 tcp:18080`，不连生产。
- **connectedDebugAndroidTest 执行**：先确认 AGP 8.7.3 `gradle-8.7.3.jar` 的 `DeviceProviderInstrumentTestTask`/`InstallVariantTask`/`UninstallTask` 包含 `ANDROID_SERIAL` 过滤支持；清空代理后设置 `ANDROID_SERIAL=<xmsb-serial>`、`JAVA_HOME`/`ANDROID_HOME`，运行：
  `gradlew.bat :app:connectedDebugAndroidTest -Pxmsb.apiBaseUrl=http://127.0.0.1:18080/insight/api/ --no-daemon --console=plain`
- **结果**：exit 0，`BUILD SUCCESSFUL in 2m 33s`；Gradle 日志明确 `Starting 6 tests on xmsb(AVD) - 15`、`Tests 6/6 completed. (0 skipped) (0 failed)`、`Finished 6 tests on xmsb(AVD) - 15`。JUnit XML（`TEST-xmsb(AVD) - 15-_app-.xml`）：**tests=6, failures=0, errors=0, skipped=0**；用例耗时：
  - `logout_clearsSessionAndSearchHistory` 7.514s
  - `editorHome_Category_Search_Detail_Favorite` 10.772s
  - `unauthorized401_clearsSessionAndHistory` 1.540s
  - `adminLogin_AdminConsole` 5.267s
  - `adminJobsPage_LifecycleAndStates` 38.067s
  - `adminArticle_ChecklistGenerate` 3.022s
- 复跑期间 logcat（`logcat-espresso-fixed-full.txt` / `logcat-espresso-fixed-summary.txt`）：`com.xmsb.app` 相关 1,928 行，**FATAL EXCEPTION 0、ANR in com.xmsb.app 0**。
- 证据（`E:\news\.local\wp11-android-avd\`）：`connected-androidtest.log`、`connected-androidtest-summary.txt`、`connected-results/`（XML 等结果副本）、`logcat-espresso-fixed-full.txt`、`logcat-espresso-fixed-summary.txt`、`emulator-xmsb-rerun.log`、`start-staging-rerun.log`、`mock-server-rerun.log`、`shutdown-confirm-rerun.txt`。
- **MuMu 声明**：全程未对 `127.0.0.1:16384`（MuMu）发送任何 adb/安装/清理命令；Gradle 仅选择/安装/测试 `xmsb(AVD) - 15`，MuMu 仅出现在未操作的 `adb devices -l` 只读列表中。
- **关闭确认（复跑结束）**：执行 `adb -s <xmsb-serial> emu kill` → `OK: killing emulator, bye bye  OK`；随后无 `-avd xmsb` / `qemu-system-x86_64*` 残留进程（NONE）；`adb devices -l` 仅剩未触碰的 MuMu；本次的 18080（mock）与 18083（staging）进程已终止，18080/18083/5556 监听查询为 NONE；先执行了 `pm clear com.xmsb.app`。是否触碰生产：**否**。

## 9. 补充：WP11 Android 最终 JVM / lint 门禁（2027-01-01 追加）

- 范围：仅运行 JVM 单测与 lintRelease，**未启动 AVD/设备、未执行 adb 安装/清理**；未改源码，未 commit/push。
- 环境：清空全部大小写代理变量（含 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/http_proxy/https_proxy/all_proxy/NO_PROXY/no_proxy`，进程内 `NO_PROXY=*`）；`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`ANDROID_HOME=D:\androidstudio\android-sdk`（`ANDROID_SDK_ROOT` 同值）；工作目录 `E:\androidapp`。
- 实际命令：
  `gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`
- 结果：**exit code 0**，`BUILD SUCCESSFUL in 4m`（54 actionable tasks: 54 executed，实际耗时 241s）。
- JUnit（`app/build/test-results/testDebugUnitTest/TEST-*.xml`）：**34 suites / 218 tests / 0 failures / 0 errors / 0 skipped**（摘要 `E:\news\.local\wp11-android-avd\junit-summary.json`）。
- lintRelease（`app/build/reports/lint-results-release.xml` 与 `.txt`）：**0 errors / 382 warnings**（XML 逐条 severity：382 条均为 Warning；`lint-summary.json`）。
- 日志：`E:\news\.local\wp11-android-avd\android-final-gate.log`（完整 Gradle 输出）。
- 设备状态：本轮无 AVD/模拟器启动；收尾查询无 xmsb/qemu 进程（`xmsb_qemu=NONE`），MuMu 未触碰。
- 是否触碰生产：**否**。
