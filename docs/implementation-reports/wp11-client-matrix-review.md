# WP11 客户端矩阵验收独立复核报告（task-68）

- 复核时间：2026-12-31 12:04–12:18（Asia/Shanghai）
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-68`（`review-wp9`）
- 复核对象：`E:\news\docs\implementation-reports\wp11-client-matrix-report.md`、`E:\news\docs\implementation-reports\evidence\wp11\`、`E:\insight-web`、`E:\androidapp` 当前未提交工作区
- 约束执行：未改代码/配置/生产/提交，未发布 APK，未启动模拟器/真机，未回显 token/正文/个人信息；唯一写入为本文件。复核运行产生 `e2e/.artifacts-matrix` 与 coverage/dist 等生成物。

## 1. 结论

**PASS（无 Must；5 项 Should 非阻断，主要涉及 A13 抖动与报告/证据口径）**

- **xmsb 身份与 MuMu 隔离**：通过。正确设备证据全部为 AVD `xmsb`（`sdk_gphone64_x86_64`/Android 15/API 35/1080×2340@440）；误触 MuMu 的时间线与文件 mtime 一致（作废目录 09:11–10:23，xmsb 模拟器启动日志 10:27:21，根证据最早 10:27:21）；作废目录外仅 `device-info.txt` 有一句 MuMu 隔离说明，无 MuMu 设备/截图/结果混入验收。
- **Web 矩阵**：12 projects、462 条计数经 `playwright test --list` 独立复核为 462；96 PNG + 12 runtime.json 全部有效（Chrome/Edge 版本、UA、innerWidth/DPR、截图实际像素均匹配）；axe `@axe-core/playwright@4.14.1`（含 axe-core 4.14.1，MPL-2.0）精确锁定；最小源码改动合理，未破坏现有功能。Web 门禁独立实跑：`npm test` **31 files / 458 passed**、typecheck/lint/build 全 exit 0。
- **失败项定向复跑**：报告列出的 5 个全量失败项均有通过记录；独立复跑 A13+G11b（Chrome/Edge 1440）**4 passed**、axe 4 个目标 project **4 passed**。但证据日志实际包含报告未披露的 A13 再次失败（见 W-S1），且全量原始结果已丢失、仅剩“重建摘要”（报告已披露，见 W-S2）。
- **Android**：Espresso 日志真实记录 6 条测试 **OK (6 tests)**；adb 验收 `acceptance-results.json` **43/43 ok=true**；根目录 28 张验收 PNG（1080×2340×27 + 2340×1080×1）+ `_debug-failures/failure.png` 共 29 PNG；独立统计 `logcat-full.txt`：FATAL EXCEPTION 0、ANR in com.xmsb.app 0、com.xmsb.app 630 行；APK 大小/哈希与报告一致；深色首页平均亮度 34.4（浅色首页 244.0）佐证深色证据；报告如实声明无物理真机、仅模拟器，断网/超时用 mock 模拟。
- **工作区**：客户端 HEAD 未变（无 commit/push），新依赖精确版本；未发现真实密钥/token/生产地址；evidence 中 `password=...` 命中均为 UIAutomator XML 的 `password="true/false"` 属性（5 个明文/凭据模式中除 XML 属性外均 0 真实密钥）。

## 2. Must

无。

## 3. Should

| ID | 位置/证据 | 问题与建议 |
|---|---|---|
| **W-S1** | `evidence/wp11/web/matrix-rerun-timing.log:14-17,120-123`；`matrix-rerun-axe-a13.log:14-20,62-64`；`wp11-client-matrix-report.md:51-53` | 报告把 timing 日志描述为“2 passed”、axe-a13 日志描述为“4 passed”，但两份日志实际分别为 **2 passed / 2 failed**（A13 chrome-1440 与 edge-1440 均 2.0m 超时）和 **4 passed / 1 failed**（A13 edge-1440 再次 2.0m 超时）；A13 在报告中被列为“单独复跑通过（7.1s）”，未披露其在其他复跑日志中继续失败，也未提供 chrome-1440 A13 的单独通过记录。A13 根因是测试竞态（`p0-auth.spec.ts:323-332`：旧 `/auth/me` 延迟 2500ms，而高负载下退出/登录点击耗时超过 2500ms，迟到 401 把 A 踢下线导致“退出登录”节点 detached），非产品逻辑缺陷；本复核独立复跑 A13 两浏览器均通过（6.3s/5.4s）。建议：把延迟调大或显式等待旧 401 完成后再执行退出（使测试确定性），并在报告如实补充这两次 A13 失败/重试记录。 |
| **W-S2** | `wp11-client-matrix-report.md:48-49`；`matrix-full-run-summary.json:2` | 54.6 分钟全量运行的原始控制台日志与 Playwright JSON 已被后续定向运行清空，现存 `matrix-full-run-summary.json` 明确标注为“Reconstructed from archived full-run console output”，其 12 project 明细内部自洽（446+11+5=462），但无法独立核验原始全量输出（报告已披露，不构成隐瞒）。建议以后保留原始全量 JSON/日志副本（运行前设置独立 outputDir 或复制归档）再清理。 |
| **W-S3** | `evidence/wp11/web/matrix-summary.json:2-23` | 该文件与最终证据矛盾：`stats.expected=1/unexpected=0`，却列 `edge-desktop-1440x900 failed=1`（title A13，status expected）；而 `matrix-final-results.json` 显示 edge A13 passed（7.1s）。报告证据索引未引用该文件，但留在 evidence 目录易误读；建议删除或标注为已作废旧摘要。 |
| **W-S4** | `evidence/wp11/android/mock_server.py:4-5,648` | mock server 监听 `0.0.0.0:18080`（非仅 loopback）。虽然使用 `adb reverse` 走 127.0.0.1、数据全合成且无生产地址/LLM、日志仅 method/path/status，仍建议绑定 `127.0.0.1` 降低局域网暴露面；报告已写明 0.0.0.0，不属隐瞒。 |
| **W-S5** | `app/src/androidTest/java/com/xmsb/app/Wp11AcceptanceTest.kt:310-312`；`wp11-client-matrix-report.md:87`；evidence `__pycache__` | ① Espresso 收藏用例注释称“Server-side state really changed”，实际断言的是 `auth.token == editorToken`，并未校验服务端收藏状态（收藏行为仍由 UI “收藏→取消收藏”断言覆盖，非功能缺陷）；建议改为真实状态断言或修正注释。② 任务口径“29 截图”实际为 28 张验收 PNG（01–30 缺 06、12；报告已注明 12 为“若捕获”）+1 张 debug failure.png=29 张 PNG；建议报告明确计数。③ evidence 目录残留 `__pycache__` 两个目录，建议清理。 |

## 4. Android 设备证据与 MuMu 事件复核

- **xmsb 身份**：`device-info.txt`：`adb -s emulator-5556 emu avd name = xmsb OK`、`ro.boot.qemu.avd_name=xmsb`、`model=sdk_gphone64_x86_64`、`manufacturer=Google`、Android 15/API 35、x86_64、1080×2340@440、`physical device: none`；`emulator-xmsb.log`：`Hypervisor ... avd: xmsb`、boot completed 182754ms；根证据截图 27 张 1080×2340 + 1 张 2340×1080。
- **MuMu 误触披露与隔离**：`_invalid-mumu-127.0.0.1-16384/` 共 54 文件（22 PNG），mtime 09:11:15–10:23:28，样本 PNG 720×1280，与报告描述（MuMu 720×1280@240）一致；根证据最早 `emulator-xmsb.log` 10:27:21，晚于误触窗口；`android_drive.py:14` 固定 `SERIAL='emulator-5556'`，`run_acceptance.py`/`run_acceptance_tail.py` 均经该 `adb` 包装；全 evidence 除 invalid 目录外仅 `device-info.txt` 与 invalid 名称各一处提及 MuMu/16384（无设备数据混入）。报告 §0 披露的操作类型、时间线、未清理/未再触碰声明与现有证据一致，未将 MuMu 结果计入验收。
- **Espresso 6 tests**：`androidtest-instrument.log` 93 行，6 个唯一 test 名，`Time: 100.789`、`OK (6 tests)`；测试源码 `Wp11AcceptanceTest.kt` 6 个 @Test：管理员登录/控制台、作业页生命周期（queued→running→partial、failed、停止/刷新、queued retry、degraded、404）、管理员清单生成（WebView+XmsbBridge）、普通用户首页/分类/搜索/详情/收藏、退出清会话与搜索历史、无效 token 401 清会话与历史。作业页/生命周期/401 在 Espresso 内覆盖；**断网/超时/深色/1.5×字号由 adb/UIAutomator 验收步骤覆盖**（D1–D4、E1–E3 截图），Espresso 本身未覆盖这四项，报告未混称。
- **adb 43/43**：`acceptance-results.json` 43 项全部 `ok=true`（A1–A9、B1–B23、C1–C2、D1–D4、E1–E3、F1、G1）；`acceptance-run.log` 首轮在 E3 因 Profile 返回层级假设超时失败，`acceptance-tail.log` 修正后 E3/F1/G1 通过并合并，报告 §2.3 已如实说明；`acceptance-tail.log` 末行 `ALL 43 STEPS PASSED`。prefs keys 文件显示 401 前含 auth.token/auth.user/search.history，401 后为空，退出后仅 `notify.last_unread`。
- **截图/日志**：根目录 28 PNG（验收）+1 debug failure；全部验收 PNG 1080×2340（横屏 1 张 2340×1080）；深色首页平均亮度 34.4 vs 浅色首页 244.0，字体 1.5× 截图存在；`logcat-full.txt` 22228 行，独立统计 FATAL EXCEPTION 0、ANR in com.xmsb.app 0、com.xmsb.app 630、XmsbNet 0；`logcat-summary.txt` 与报告一致。APK 文件 9,926,701 bytes，SHA-256 `A62112799B7037DA2CDB29466AF666ED4C57FA57DD78885417A3440500C9D070` 与报告一致。
- **mock 隔离**：`mock_server.py` 仅 Python stdlib 合成数据（`example.invalid` 链接），无生产地址/API key/真实 LLM 调用；日志仅 method/path/status（266 行中仅 1 行启动提示）；device-info 记录 10.0.2.2 不可达后改用 `adb reverse tcp:18080` + 127.0.0.1，报告如实说明。残余建议见 W-S4。
- **未执行/限制**：无物理真机，仅 AVD；超时用 mock 立即 504，非真实 30s socket 超时；断网用连接重置，非飞行模式；未做真实后端联调/管理员写入 CRUD/真实 LLM；报告已如实披露。

## 5. Web 矩阵复核

### 5.1 计数与配置

- `playwright.matrix.config.ts`：2 浏览器（Chrome channel、Edge msedge）× 6 cell = 12 projects；primary（1440×900）不设 grep 跑全部 `*.spec.ts`（97 P0）+ `matrix.matrix.ts`（4）=101；其余 10 个 cell grep `CORE_GREP` 匹配 22 条核心 P0 + 4 条矩阵 =26。
- 独立 `node node_modules/@playwright/test/cli.js test -c playwright.matrix.config.ts --list`：**Total: 462 tests in 8 files**；分项目计数 101×2 + 26×10，与报告一致。
- 每个 cell 的 `runtime.json` 经独立校验全部有效：Chrome 6 个 cell 版本 159.0.8154.113、UA 不含 `Edg/`；Edge 6 个 cell 版本 159.0.4402.78、UA 含 `Edg/`；viewport/DPR/innerWidth/innerHeight/expectedScreenshotPixels 与配置一一匹配；96 PNG 实际像素：1440×900、1920×1080、2560×1440、zoom125/150 均 1440×900、mobile 1170×2532，与 runtime 一致。
- **axe**：`@axe-core/playwright` 精确 **4.14.1**（`axe-core@4.14.1`，license **MPL-2.0**，`@playwright/test@1.66.1` Apache-2.0，均锁定在 package.json/lock）；矩阵 axe 测试对 8 条路由以 `wcag2a/wcag2aa/wcag21a/wcag21aa` 扫描并断言 violations 为空；手写 a11y 测试检查 lang、main/nav、可访问名称、img alt、重复 id、标题层级、横向溢出、移动端 ≥44×44、skip-link 焦点与 Tab 焦点可见，断言真实。

### 5.2 全量结果与定向复跑

- 报告披露全量 462 = **446 passed / 11 flaky（重试通过）/ 5 failed**，耗时 54.6m；原始全量 JSON/日志已被后续定向运行清空，现存 `matrix-full-run-summary.json` 为按控制台输出重建（note 明示），12 project 分项加总自洽。因原始日志缺失，本复核**无法独立重证整场 54.6 分钟全量**，仅确认摘要内部一致且披露透明（W-S2）。
- 5 个全量失败与证据：
  1. G11b chrome-1440、edge-1440：`matrix-rerun-timing.log` 中两条 G11b 均 ok（15.4s/16.8s）；但同一日志还包含 A13 chrome/edge 两条失败（2.1m timeout），报告只引用了“2 passed”（W-S1）。
  2. A13 edge-1440：`matrix-rerun-a13-edge.log` 单跑 ok（7.1s，`matrix-final-results.json` 记录 projectName=edge、passed）；但 `matrix-rerun-timing.log` 与 `matrix-rerun-axe-a13.log` 中 A13 均再次失败，报告未披露（W-S1）。
  3. axe edge-1920、edge-mobile：`matrix-rerun-axe-a13.log` 中 axe 4 目标 project 全 ok；同日志 A13 edge 失败被省略（W-S1）。
- **独立定向复跑（清代理）**：
  - `node .../@playwright/test/cli.js test -c playwright.matrix.config.ts --project=chrome-desktop-1440x900 --project=edge-desktop-1440x900 --grep 'A13|G11b' --workers=2` → **4 passed (24.8s)**：A13 chrome 6.3s、G11b chrome 11.2s、A13 edge 5.4s、G11b edge 10.2s。
  - axe 目标 4 project（edge-1440、edge-1920、edge-mobile、chrome-zoom150）`--grep 'axe-core'` → **4 passed (30.6s)**。
  - 结合报告已有单跑通过记录，5 个全量失败项的当前代码均可通过；A13 是高负载下的时序脆弱点，不是稳定失败。
- `matrix-summary.json` 存在与最终结果矛盾的旧摘要（W-S3）；`matrix-first-run-results.json` 为更早 4 条矩阵测试运行，非全量结果，报告未误用。

### 5.3 Web 源码小改与门禁

- 复核源码改动：`tokens.css` 主色/功能色/灰阶加深满足 AA；`element.css` 补 `--el-color-info`；`App.vue` MutationObserver 为分页每页条数 combobox 补 `aria-label="每页条数"`、为 `#search-input` 补 `role="combobox"`；`AppNav` 折叠按钮 aria-label 改为“收起侧边栏”；`HomeView` 分类分布进度条、`JobsView` 作业进度条补 aria-label；`SearchView` 仅建议存在时输出 `aria-controls`；`AdminView` 图表 h3→h2。均为可访问性/颜色最小改动，未改变业务数据流；`App.vue` observer 在 unmount 断开。
- **独立门禁实跑（清全部大小写代理）**：
  - `npm run test`：**31 test files / 458 tests passed**，exit 0（15.68s）；
  - `npm run typecheck`：exit 0（无输出）；
  - `npm run lint`（全仓）：exit 0（无 error/warning 输出）；
  - `npm run build`：exit 0（`built in 1.07s`，仅既有 chunk >500kB 提示）。

## 6. 工作区卫生与依赖

- 客户端 HEAD 未变：`E:\insight-web` `397533e`（2026-12-25）、`E:\androidapp` `97fbf75`（2026-12-30 09:42）；无 commit/push 痕迹。工作区含其他并行 WP 的未提交改动（如 insight-web 的 deploy/nginx、README 等）以及既有 WP9 改动；本复核未发现 WP11 引入的后端/生产运行时修改。
- 新依赖仅 `@axe-core/playwright: "4.14.1"`（精确版本，含 axe-core 4.14.1）；`@playwright/test: "1.66.1"` 未变；Android `app/build.gradle.kts` 仅新增 `testOptions.animationsDisabled = true`（无新依赖，`xmsb.apiBaseUrl` 属性既有）。
- 密钥扫描（evidence 根，排除 invalid MuMu）：JWT 形态 0、`Authorization: Bearer` 0、`X-API-Key` 0、`e2e-fake-token` 0；`password=` 命中全部来自 UIAutomator XML 的 `password="true/false"` 属性，无明文口令/真实 token/正文。Android Espresso 源码内含合成 mock 登录凭据（与 mock_server 对应，仅本地测试数据），非真实密钥；报告未回显正文/token。
- 证据目录存在两处 `__pycache__`（含 invalid 目录内），建议清理（W-S5）。

## 7. 未验证项（如实保留）

1. 未独立重跑 54.6 分钟全量 12-project 矩阵（原始全量结果已不在，仅重建摘要；本次独立复跑关键失败子集 4+4 条通过）。
2. 未启动/操作 Android 模拟器或真机；Android Espresso 6 tests 与 adb 43/43 基于现有 evidence/log/截图/哈希与日志计数核验，未独立重跑设备流程。
3. 真实后端联调、真实 LLM、物理真机、真实 Socket 超时/飞行模式、完整浏览器（Edge 全量、多缩放 100/125/150 实测矩阵本次仅定向复跑）等限制与报告 §1.4/§2.4 一致。
4. `E:\insight-web` 中其他并行 WP 的 deploy/nginx 等改动不属 WP11 客户端矩阵复核范围。

## 8. 复核命令与真实结果摘要

| 命令 | 结果 |
|---|---|
| `npm run test` | 31 files / 458 tests passed，exit 0 |
| `npm run typecheck` / `lint` / `build` | 均 exit 0；build 1.07s（仅 chunk 提示） |
| `node .../cli.js test -c playwright.matrix.config.ts --list` | Total: 462 tests in 8 files；12 projects 计数 101×2+26×10 |
| 定向矩阵 A13+G11b（chrome/edge 1440） | 4 passed（24.8s），exit 0 |
| 定向矩阵 axe-core 4 个目标 project | 4 passed（30.6s），exit 0 |
| 运行时/截图校验 | 12 runtime.json 全部有效；96 PNG 像素匹配；28 验收安卓 PNG 1080×2340/横屏 1 张 + 1 debug 失败图 |
| logcat 独立统计 | 22228 行；FATAL EXCEPTION 0、ANR in com.xmsb.app 0、com.xmsb.app 630、XmsbNet 0 |
| Android Espresso 证据 | instrument log 6 唯一测试名，`OK (6 tests)`；acceptance-results.json 43/43 ok=true |
| APK | 9,926,701 bytes；SHA-256 与报告一致 |

**最终结论：PASS**（无 Must；建议按 W-S1～W-S5 修复 A13 测试确定性/补充披露、保留原始全量证据、清理旧 summary/绑定 loopback/修正测试注释，均为非阻断改进）。
