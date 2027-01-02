# WP11 客户端矩阵验收报告（Web 浏览器矩阵 + Android 模拟器）

> 验收日期：2026-12-31（Asia/Shanghai）。范围：`E:\insight-web` 与 `E:\androidapp` 客户端离线/隔离验收。**未修改后端 `E:\news`/`E:\news-insight`、未触碰生产 `E:\newsdocker\v3\.env`、未调用真实付费 LLM、未发布 APK、未 commit/push/stash/reset/clean**。测试数据均为合成 mock 数据。

## 0. 重要更正：Android 设备事件如实披露（先读）

1. **误用设备事实**：验收早期我将 `127.0.0.1:16384`（`product:York`、`model:YOK_AN10`、`manufacturer:HONOR`、Android 15/API 35、720×1280@240）误当作 AVD `xmsb`。经 lead 只读核验，该端口属于 **MuMuNxDevice**，不是 xmsb。
2. **在错误设备上执行过的操作类型**（约 09:10–10:27）：`adb -s 127.0.0.1:16384 install -r -t app-debug.apk`、`pm clear com.xmsb.app`、`pm grant com.xmsb.app android.permission.POST_NOTIFICATIONS`、`am start`、`input tap/text/keyevent`、`screencap`、`uiautomator dump`、`logcat -d`、`adb reverse` 未执行；以及**未指定 serial** 的 `gradlew :app:connectedDebugAndroidTest`（由 AGP 自行选中该已连接设备，在其上安装 debug APK + androidTest APK 并运行 Espresso 测试；早期运行曾失败，修正测试后曾 5/5 通过）。
3. **未执行**：未操作 MuMu 管理器/进程/端口/配置目录，未卸载或清理 MuMu 上的 APK/数据，未对 MuMu 之外的其他应用做任何操作；上述 `pm clear` 仅清除了 `com.xmsb.app` 自身沙箱。所有请求仅发往本机隔离 mock（127.0.0.1:18080）与 127.0.0.1 本地 Vite/Playwright，未连接生产/真实付费 LLM。
4. **处置**：收到 lead 更正后立即终止 host 端驱动脚本（不再向该 serial 发送任何命令），此后**未再触碰 127.0.0.1:16384 或任何 MuMu 进程/端口**。此前基于该设备的全部 Android 截图/XML/日志/测试结果已移入 `E:\news\docs\implementation-reports\evidence\wp11\android\_invalid-mumu-127.0.0.1-16384\` 并**全部作废，不纳入本报告验收结论**（保留仅为审计，未删除）。
5. **正确设备**：按指示执行 `D:\androidstudio\android-sdk\emulator\emulator.exe -avd xmsb -port 5556 -no-snapshot-load -no-snapshot-save -no-boot-anim -no-audio -no-window`，串口 `emulator-5556`。只读确认证据（`evidence/wp11/android/device-info.txt`、`emulator-xmsb.log`）：`adb -s emulator-5556 emu avd name` 返回 `xmsb OK`；`ro.boot.qemu.avd_name=xmsb`；`model=sdk_gphone64_x86_64`、`manufacturer=Google`、Android 15/API 35、x86_64、1080×2340@440；`sys.boot_completed=1`，冷启动 182,754 ms。**本机无物理真机，全部 Android 验收仅在 AVD `xmsb` 上完成；未触碰 MuMu（仅上述误操作历史已披露）。** 之后所有 adb 命令均显式 `-s emulator-5556`；instrumentation 改用 `adb -s emulator-5556 shell am instrument` 显式执行，不再使用无 serial 的 connected 任务。

## 1. Web 浏览器矩阵

### 1.1 环境与真实浏览器

| 项 | 值 |
|---|---|
| 系统 Chrome | 159.0.8154.113（Playwright `channel: 'chrome'`，真实系统 Chrome） |
| 系统 Edge | 159.0.4402.78（Playwright `channel: 'msedge'`，真实系统 Edge，UA 含 `Edg/159`） |
| Node / npm | v26.15.0 / 11.21.3 |
| Playwright | @playwright/test 1.66.1（既有锁定版本） |
| axe | `@axe-core/playwright` **4.14.1**（MPL-2.0，开源；依赖 `axe-core` 4.14.1，均锁定 exact 版本写入 package.json/lock） |

### 1.2 矩阵设计（`playwright.matrix.config.ts`，`npm run test:e2e:matrix`）

- 12 个 project：Chrome/Edge × 6 个 cell。
- cell：`desktop-1440x900`、`desktop-1920x1080`、`desktop-2560x1440`、`zoom125-1440x900`（CSS viewport 1152×720 + deviceScaleFactor 1.25）、`zoom150-1440x900`（960×600 + DSF 1.5）、`mobile-390x844`（390×844 + DSF 3）。缩放 cell 采用“物理 1440×900 屏幕 + 浏览器缩放”的有效视口模型；测试断言 `window.innerWidth/innerHeight`、`devicePixelRatio`、截图 PNG 实际像素（zoom125/150 均为 1440×900，mobile 为 1170×2532），并记录真实 `browser.version()` 与 UA，写入每个 cell 的 `runtime.json`。
- 分层：Chrome/Edge 的 1440×900 主视口各跑**全量 97 条 P0 E2E + 4 条矩阵/可访问性测试**；其余 10 个 cell 各跑**22 条核心 P0 用例（覆盖 A/B/C/D/E/F/G 关键路径）+ 4 条矩阵测试**。
- 总用例：`97×2 + 22×10 + 4×12 = 462`。`npm run test:e2e` 保持原 97 条口径不变；矩阵单独用 `test:e2e:matrix`。
- 截图证据：每 cell 8 张（登录/首页/分类/检索/详情/个人中心/作业/管理台）+ `runtime.json`，共 96 PNG + 12 JSON；位于 `E:\insight-web\e2e\evidence\matrix\<project>\`，并复制到 `E:\news\docs\implementation-reports\evidence\wp11\web\matrix\`。

### 1.3 可访问性检查

- **axe-core**：`e2e/matrix.matrix.ts` 对 8 条路由（`/login`、`/`、`/category`、`/search?q=项目申报`、`/article/art-001`、`/profile`、`/jobs?id=job-1`、`/admin`）扫描 WCAG 2.0/2.1 A+AA；axe 扫描在 `prefers-reduced-motion: reduce` 下执行以消除 Element Plus 300ms 标签缩放动画造成的瞬时透明度混色（不改变布局/语义）。
- **手写无依赖检查**（同样 8 路由 × 12 cell）：`html[lang]`、唯一可见 `<main>`、`<nav>` landmark（登录页豁免）、可见交互控件可访问名称、图片 alt、重复 id、标题层级不跳级、横向溢出 ≤1px、移动端底部导航触控目标 ≥44×44、键盘 skip-link → main → 主内容控件焦点可见。
- **修复的最小源码改动**（均保留 458 单测与 97 P0 E2E 通过）：
  - `src/styles/tokens.css`：主色/功能色/辅助灰按 WCAG AA 加深（primary `#0958d9`、success `#237804`、warning `#874d00`、error `#cf1322`、muted `#595959`、disabled `#666666`），解决全站大量 4.5:1 对比度不足；
  - `src/styles/element.css`：补 `--el-color-info` 映射；`src/components/AppNav.vue`：侧栏折叠按钮 `aria-label` 与可见文案一致（“收起侧边栏”）；
  - `src/views/HomeView.vue`：分类分布 `el-progress` 增加 `aria-label`；`src/views/JobsView.vue`：作业进度条增加 `aria-label="作业进度"`；
  - `src/views/SearchView.vue`：搜索输入保留 `aria-expanded`（E05 既有断言），`aria-controls` 仅在建议列表存在时输出；
  - `src/App.vue`：MutationObserver 为 Element Plus 分页内置无名称的 page-size combobox 补 `aria-label="每页条数"`，并给 `#search-input` 补 `role="combobox"`（ElInput 不透传 role 到内部 input）；
  - `src/views/AdminView.vue`：管理台图表标题 `h3`→`h2`，消除 h1→h3 跳级；
  - 测试/配置：新增 `playwright.matrix.config.ts`、`e2e/matrix.matrix.ts`；`package.json` 增加 `test:e2e:matrix` 与 `@axe-core/playwright: 4.14.1`。

### 1.4 实测结果

- 全量矩阵运行（`npm run test:e2e:matrix`，6 workers，`retries=1`，`timeout=120s`，`expect=15s`；主机同时承载其他 WP11 重负载，CPU 长期 100%）：**446 passed，11 flaky（重试后通过），5 failed，共 462；耗时 54.6 分钟**。
  - **重要（原始全量结果已丢失）**：完整运行控制台输出当时保存在 `e2e/.artifacts-matrix/run-final.log`，后续定向重跑时 Playwright 清理 outputDir，原始控制台日志与 Playwright JSON 均被移除；`evidence/wp11/web/matrix-full-run-summary.json` 是依据当时控制台输出重建的摘要（文件内 note 已醒目标注 RECONSTRUCTED），**不是原始机器输出，无法独立重证整场 54.6 分钟全量**；全量统计/失败/重试清单按真实输出逐项记录，未改写结果。`a13-edge-rerun-results.json` 为后续 A13 edge 单跑 JSON（非全量）。旧 `matrix-summary.json`（单次 A13 结果生成的矛盾旧摘要）与 `matrix-first-run-results.json`（早期 4 条测试快照）已移入 `evidence/wp11/web/_superseded/` 并在 README 标注作废，不作为验收依据。
- 全量运行中 5 个失败及处理（均有真实复跑证据）：
  1. `[G11b]`（chrome-1440 与 edge-1440）：既有轮询时序用例在主机 100% CPU 下 click 延迟超过 800ms/1300ms 窗口导致多一次 poll；`matrix-rerun-timing.log` 中 G11b 两条 **passed**（15.4s/16.8s），但同一日志还包含 A13 chrome/edge 两条 **failed（2.0m timeout）**，该日志真实结果为 **2 passed / 2 failed**（不是仅 2 passed）。
  2. `[A13]`（全量中 edge-1440 失败）：旧 `/auth/me` 固定延迟 2500ms 的 401 在高负载下晚于/早于退出登录点击到达，导致 Element Plus 菜单节点 detached（**测试时序竞态，非产品逻辑缺陷**）。真实复跑记录：`matrix-rerun-timing.log` 中 A13 chrome-1440 与 edge-1440 均失败（2.0m timeout）；`matrix-rerun-axe-a13.log` 中 A13 edge-1440 再次失败（2.0m timeout）；`matrix-rerun-a13-edge.log` 单跑 edge 通过（7.1s）；**独立复核（task-68）在 chrome/edge 复跑 A13 均通过（6.3s/5.4s）**。收尾修复：`e2e/p0-auth.spec.ts` A13 改为 mock 端 promise gate 挂起旧 `/auth/me`，先确认请求已到达（`meCalls==1`），完成退出→B 登录后再释放旧 401，去掉固定 2500ms 竞态；修复后 `matrix-rerun-a13-deterministic.log` 连续复跑 **4 passed（Chrome×2 4.3s/4.8s，Edge×2 4.1s/3.4s；12.0s）**。
  3. `[MATRIX][A11Y] axe-core`（edge-1920 与 edge-mobile）：axe 采样时 Element Plus 标签 enter 动画未结束导致前景/背景被瞬时 opacity 混合（并非真实对比度缺陷）；改为 axe 扫描使用 reduced-motion 后，4 个目标 project（含 edge-1440、edge-1920、edge-mobile、chrome-zoom150）全部通过；`matrix-rerun-axe-a13.log` 真实结果为 **4 passed / 1 failed**（同日志 A13 edge 2.0m timeout，已在上项披露，axe 4 条本身全部通过）。
- 11 个 flaky（全量首轮失败、自动重试通过）：D09/B07(chrome-1440)、axe(chrome-zoom150)、G09(chrome-mobile)、手写 a11y(edge-1440/1920/2560)、A09/E10/B07(edge-1440)、G08(edge-2560)。均为重负载下时序/动画采样抖动；对应功能断言在重试或定向复跑中通过。
- 回归门禁（最终源码，清代理）：`npm run test` **31 files / 458 tests passed**（`unit-final.log`）；`npm run typecheck` exit 0；`npm run lint` exit 0（`eslint-final.log`）；`npm run build` exit 0（`build-final.log`）。
- 未执行/限制：未与真实后端联调（按约束全部 `/api` mock）；axe 扫描采用 reduced-motion；G10 作业提交仍为只读页（既有已知项，未新增提交表单）。

## 2. Android 模拟器验收（仅 AVD xmsb / `emulator-5556`）

### 2.1 设备、构建与隔离 mock

- 设备：AVD `xmsb`（`xmsb.avd`，pixel_5 profile，android-35 google_apis x86_64），serial `emulator-5556`，model `sdk_gphone64_x86_64`，Android 15/API 35，1080×2340 @440 dpi；**无物理真机，仅 AVD xmsb**。详见 `evidence/wp11/android/device-info.txt`。
- APK：`gradlew :app:assembleDebug -Pxmsb.apiBaseUrl=http://127.0.0.1:18080/insight/api/`（debug 明文白名单允许 127.0.0.1/localhost）；APK `app-debug.apk` 9,926,701 bytes，SHA-256 `A62112799B7037DA2CDB29466AF666ED4C57FA57DD78885417A3440500C9D070`。
- **mock 访问方式说明**：xmsb AVD 内 `10.0.2.2:18080` 实测不可达（host 侧 `/__state` 计数不增长；ping 通但 TCP/HTTP 无响应），按 README 允许的本地调试方式改用 `adb -s emulator-5556 reverse tcp:18080 tcp:18080`，app 基地址 `http://127.0.0.1:18080/insight/api/`；所有请求仍只到本机 Python 隔离 mock（`mock_server.py`，合成数据），不连生产/真实 LLM。
- mock 服务：`evidence/wp11/android/mock_server.py`（Python stdlib，**仅绑定回环 `127.0.0.1:18080`**；已实测监听地址为 127.0.0.1）；覆盖登录/me/logout/改密、分类/首页/推荐/待办/检索、详情/清单（GET 404→POST 生成）、收藏/历史/偏好/通知、管理员统计与 jobs；支持控制模式 `offline`（连接重置）、`timeout`（HTTP 504 上游超时）、`expire_next`（下一次业务请求 401）、`slow_once`；日志仅记录 method/path/status，不记录 token/密码/请求体/正文。
- 测试辅助：`app/src/androidTest/java/com/xmsb/app/Wp11AcceptanceTest.kt`（Espresso，6 条）；`app/build.gradle.kts` 增加 `testOptions.animationsDisabled = true`（仅测试配置）。

### 2.2 Instrumentation（Espresso）实测

- 构建：`gradlew :app:assembleDebug :app:assembleDebugAndroidTest -Pxmsb.apiBaseUrl=http://127.0.0.1:18080/insight/api/ --no-daemon` → BUILD SUCCESSFUL（`build-debug-androidtest.log`、`build-androidtest.log`）。
- 安装（显式 serial）：`adb -s emulator-5556 install -r -t app-debug.apk`、`... app-debug-androidTest.apk` 均 Success。
- 运行：`adb -s emulator-5556 shell am instrument -w -r -e class com.xmsb.app.Wp11AcceptanceTest com.xmsb.app.test/androidx.test.runner.AndroidJUnitRunner` → **OK (6 tests)**（`evidence/wp11/android/androidtest-instrument.log`）。6 条：
  1. `adminLogin_AdminConsole`：普通入口拒绝管理员、管理员模式登录 → 管理控制台，统计 12 篇；
  2. `adminJobsPage_LifecycleAndStates`：Profile→软件设置→作业状态（管理员入口）；`job-lifecycle` 经 queued→running→partial（成功4/失败1、partial 提示、attempts、终态停止）；failed 错误分类；running 停止刷新→保留 job id→立即刷新恢复→再停；queued retry_after；degraded 降级提示；`job-404` not-found 停止；
  3. `adminArticle_ChecklistGenerate`：管理员打开 `art-001` 详情 WebView，等待正文渲染，通过 JS bridge `XmsbBridge.toggleChecklist(true)` 生成清单，校验清单条目“准备营业执照复印件并加盖公章 / 核对截止时间并提前提交”渲染；
  4. `editorHome_Category_Search_Detail_Favorite`：普通用户首页→分类列表→搜索 project→结果→详情 WebView→收藏 POST/DELETE 文案切换；
   - 收藏断言说明（复核 W-S5）：UI 已断言原生 `ivFavorite` 内容描述 收藏→取消收藏→收藏，覆盖服务端 POST/DELETE round-trip；测试末尾的 `assertEquals(editorToken, tokenAfterFavorite)` 仅验证合成 editor 会话仍为当前会话，原注释“Server-side state really changed”已改为与实际断言一致的表述（不再暗示断言校验了服务端收藏集合）。
  5. `logout_clearsSessionAndSearchHistory`：退出登录清 auth.token/auth.user/search.history；
  6. `unauthorized401_clearsSessionAndHistory`：无效 token 启动触发 `/auth/me` 401 → 清会话+搜索历史并回登录页。
- 调试过程（真实）：xmsb 冷启动曾出现 System UI ANR 对话框抢焦点，手动点 Wait 后窗口恢复焦点；首次未唤醒/无焦点时 Espresso 报 `has-window-focus=false` 全部失败，属模拟器环境问题，非应用缺陷；另有一次作业列表瞬时网络失败，测试对“刷新列表”恢复路径做了重试加固。

### 2.3 adb/UIAutomator 真实流程验收

- 脚本：`evidence/wp11/android/android_drive.py`（所有 adb 均 `-s emulator-5556`）与 `run_acceptance.py`；结果 JSON `acceptance-results.json`、日志 `acceptance-run.log`、截图/XML `NN-*.png/.xml`、脱敏 prefs keys `prefs-keys-*.json`、logcat `logcat-full.txt`/`logcat-summary.txt`。
- 最终结果：**43/43 步全部通过**（`acceptance-results.json` 全部 `ok=true`；`acceptance-run.log` 记录 A1–E2，因脚本对“深色切换后返回层级”的假设修正后，E3–G 在 `acceptance-tail.log` 连续执行并合并入同一结果文件；同一 AVD/同一 mock 状态）。
- 覆盖流程（真实 xmsb 运行）：
  - A 登录/首页/分类/检索/详情/收藏/浏览历史/退出：`01-login.png`、`02-editor-home.png`、`03-category.png`、`04-search-results.png`、`05-article-detail.png`、`07-history.png`、`08-logged-out.png`；退出后 prefs 仅余 `notify.last_unread`（auth.token/auth.user/search.history 已清）。
  - B 管理员控制台与作业页：`09-admin-stats.png`、`10-admin-main.png`、`11-jobs-list.png`；作业状态 `12-jobs-running.png`（若捕获）、`13-jobs-partial.png`、`14-jobs-failed.png`、`15-jobs-running.png`、`16-jobs-stopped.png`、`17-jobs-queued-retry.png`、`18-jobs-degraded.png`；终态通过 mock `job_gets` 计数稳定验证（4→4）；停止刷新保留 job id、立即刷新恢复轮询；**后台/前台**：息屏后轮询暂停（计数 12→12 稳定），亮屏解锁后立即补拉（12→14）；**旋转**：横屏 rotation=1 截图 `19-jobs-landscape.png`，恢复竖屏 `20-jobs-portrait.png`；
  - C 会话中 401：先搜索写入 search.history（keys 含 auth.token/auth.user/search.history），mock 置 `expire_next` 后触发检索 → 回登录页 `22-401-login.png`，prefs keys 为空（全部清除）；
  - D 断网/超时：`offline` 模式连接重置 → 分类页 `23-offline-error.png`（`网络连接失败，请检查网络后重试`）→ 恢复 normal 点“重新加载”成功 `24-offline-recovered.png`；`timeout` 模式返回 HTTP 504 上游超时 → 搜索页 `25-timeout-error.png`（`上游超时`）→ 恢复点“重试”成功 `26-timeout-recovered.png`；
  - E 深色/1.5×字号：设置面板切深色并重建 `27-dark-settings.png`、首页 `28-dark-home.png`，再切回浅色；`font_scale=1.5` 重启后首页 `29-font15-home.png`，再恢复 1.0；
  - F 非管理员：Profile→软件设置中不出现“作业状态”行（`30-nonadmin-jobs-hidden.png`，无 JobsActivity）。
- 调试与修正（真实记录）：xmsb 冷启动时 System UI ANR 对话框抢焦点，点 Wait 后恢复；首次 instrumentation 因窗口无焦点全失败，属模拟器环境；`10.0.2.2:18080` 在 xmsb 内不可达，改用 `adb reverse tcp:18080 tcp:18080` + `127.0.0.1`（README 允许的本地调试路径）；mock 管理员 stats 的 `jobs.success_rate` 类型错误（应为 Int map）修正；作业页固定布局在 1080×2340 上底部提示不可见，终态停止改用 mock `job_gets` 计数稳定验证；息屏暂停测试需等待在途 poll 结束后再比较计数；401 触发改为新搜索请求；深色切换后返回需连续关闭两层 Profile 子面板；1.5× 字号重启后恢复上次 Profile tab，先回首页再断言 `homeTabBar`。
- 截图/日志证据均在 `E:\news\docs\implementation-reports\evidence\wp11\android\`（`_invalid-mumu-127.0.0.1-16384/` 除外）。**截图计数口径**：验收 PNG 共 28 张（`01`–`30` 中未捕获 `06`、`12`；27 张竖屏 1080×2340 + 1 张横屏 2340×1080），另有 1 张调试失败图 `_debug-failures/failure.png`，合计 29 张 PNG（其中验收证据为 28 张）。`logcat-summary.txt` 实测：FATAL EXCEPTION 0、ANR in com.xmsb.app 0、XmsbNet 0 行（本次应用无网络异常日志；`com.xmsb.app` 相关行 630）。
- logcat 汇总：`logcat-summary.txt` 记录 FATAL EXCEPTION/ANR 计数与 `XmsbNet` 状态行（不含 token/正文）；验收脚本末断言应用 FATAL/ANR 为 0。

### 2.4 未执行/限制（Android）

- 无物理真机，仅 AVD xmsb；不将模拟器结果表述为真机结果。
- 超时场景用 mock 立即返回 HTTP 504（上游超时）触发客户端重试与错误提示，**未执行真实 Socket 读超时 30s**（会叠加 3 次 GET 重试 ≈90s）；断网用 mock 连接重置模拟，未做真实飞行模式/物理断网。
- 未做真实管理员写入类管理台操作（站点/账号 CRUD）与真实后端联调；管理台仅验证统计加载与作业页入口。
- 未在 MuMu 上继续任何验收/清理；旧 MuMu 证据全部作废并隔离，仅保留审计。

## 3. 复现命令摘要

```powershell
# Web 矩阵（清代理；按 task-64）
cd E:\insight-web
$env:HTTP_PROXY='';$env:HTTPS_PROXY='';$env:ALL_PROXY='';$env:NO_PROXY=''
npm run test:e2e:matrix   # 12 projects, 462 tests
npm run test              # 458 unit tests
npm run typecheck; npm run lint; npm run build

# Android xmsb（仅 emulator-5556；启动 mock 后）
& 'D:\androidstudio\android-sdk\emulator\emulator.exe' -avd xmsb -port 5556 -no-snapshot-load -no-snapshot-save -no-boot-anim -no-audio -no-window
adb -s emulator-5556 reverse tcp:18080 tcp:18080
cd E:\androidapp
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'; $env:ANDROID_HOME='D:\androidstudio\android-sdk'
.\gradlew.bat :app:assembleDebug :app:assembleDebugAndroidTest -Pxmsb.apiBaseUrl=http://127.0.0.1:18080/insight/api/ --no-daemon
adb -s emulator-5556 install -r -t app\build\outputs\apk\debug\app-debug.apk
adb -s emulator-5556 install -r -t app\build\outputs\apk\androidTest\debug\app-debug-androidTest.apk
adb -s emulator-5556 shell am instrument -w -r -e class com.xmsb.app.Wp11AcceptanceTest com.xmsb.app.test/androidx.test.runner.AndroidJUnitRunner
python E:\news\docs\implementation-reports\evidence\wp11\android\run_acceptance.py
```

## 4. 证据索引

- Web：`evidence/wp11/web/matrix-full-run-summary.json`（重建摘要，见 §1.4 重要说明）、`matrix-rerun-timing.log`、`matrix-rerun-axe-a13.log`、`matrix-rerun-a13-edge.log`、`matrix-rerun-a13-deterministic.log`（修复后 A13 连续 4 passed）、`a13-edge-rerun-results.json`、`matrix/`（96 PNG + 12 runtime.json）、`unit-final.log`、`typecheck-final.log`、`eslint-final.log`、`build-final.log`、`_superseded/README.md`（作废旧摘要隔离说明）。
- Android：`evidence/wp11/android/device-info.txt`、`emulator-xmsb.log`、`mock_server.py`、`mock-server-final-state.json`、`androidtest-instrument.log`、`acceptance-results.json`、`acceptance-run.log`、`acceptance-tail.log`、`run_acceptance.py`、`run_acceptance_tail.py`、`NN-*.png/.xml`、`prefs-keys-*.json`、`logcat-full.txt`/`logcat-summary.txt`、`build-*.log`。
- 作废隔离：`evidence/wp11/android/_invalid-mumu-127.0.0.1-16384/`（仅审计，不作验收依据）。
