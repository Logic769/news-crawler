# WP9 最终独立复核报告（task-36）

- 复核时间：2026-12-31 01:04–01:20（Asia/Shanghai）
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-36`（`review-wp9`）
- 复核对象：`E:\insight-web`（HEAD `397533e81b5e81cf504fbafe41635130d4744753`）、`E:\androidapp`（HEAD `97fbf756066fb19da4cd017b01081ae74fbef403`）当前未提交工作区
- 参照：`wp9-null-safety-fix.md`、`wp9-e2e-report.md`（§4.3）、`wp9-review-addendum.md`、`wp9-fix-report.md`、`wp9-implementation-report.md`、`wp9-contract/`
- 约束执行：未改源码/配置/生产/提交，未发布 APK，未启动模拟器/真机，未回显 token/正文/个人信息；唯一写入为本文件。执行门禁产生 coverage/dist/Android build 报告/e2e artifacts 生成物；`npm run lint` 执行前后 diff stat 不变（Web 43 files / 3320 insertions / 360 deletions；Android 14 files / 546 insertions / 93 deletions）。

## 1. 结论

**CHANGES REQUIRED（仅 1 项 Must，位于 E2E 隔离守卫；Android 空安全与全部产品门禁通过）**

- **Android S-4 空安全**：独立审查通过。`apiCall`/`apiCallRetry` 已改为返回 `Result<T?>`，全部真实调用点均显式处理 null/204（不再存在非空强转/unsafe cast）；`NullSafetyRepositoryTest`、`LoginViewModelNullSafetyTest`、`ProfileViewModelNullSafetyTest`、`AuthRepositorySessionTest` 均实际执行通过，22 类 / 142 tests 全绿。
- **Web 全部门禁与 E2E**：`test` 456、coverage 91.79/87.63/90.92/93.94、typecheck/build/lint 全通过；E2E 加固后两次独立全量均 **97 passed（0 failed / 0 skipped / 0 flaky）**。
- **Must（1 项）**：E2E 的“外部请求全局失败断言”存在 host 绕过：API mock 路由 `^https?://[^/]+/api(?:/|$)` 不限定 E2E origin，且后注册优先级更高，会抢在外部拦截路由之前处理任意主机的 `/api/**` 请求。已独立探针复现：外部 URL `https://example.invalid/api/v1/x` 被 API 路由 mock 返回 200，`externalRequests` 仍为空，全局守卫不会失败（与 `wp9-e2e-report.md:210` “非 E2E origin 的 http(s) 请求 abort 并记入 externalRequests”不符）。虽不会真实访问外网（被 mock 满足），但隔离断言失去作用，意外调用外部 `/api/**` 会被静默吞掉。
- **Should**：`e2e/support/test.ts:17` 在未找到 MockApi 时直接 return（若新用例忘调 `mockApi` 会绕过全局守卫）；部分报告正文仍留旧计数（`wp9-fix-report.md:104` 19 类/127 测试；`wp9-implementation-report.md:186` “47 个新用例”与最终 142/新增 78 不符，§2.4 未列 job/null-safety 测试类；errata 已覆盖部分旧结论）。

## 2. Must

### M-1 E2E 外部请求守卫对 `/api/**` 外站 URL 失效

- **位置**：`E:\insight-web\e2e\support\mock-api.ts:151-166`；`e2e/support/test.ts:16-28`；报告 `wp9-e2e-report.md:210`。
- **原因**：`install()` 先注册外部拦截正则 `^https?:\/\/(?!(?:127\.0\.0\.1|localhost):${port}(?:\/|$))`（155-161），再注册 API 路由 `/^https?:\/\/[^/]+\/api(?:\/|$)/i`（164-166）。Playwright 多条 route 匹配时**后注册者优先**，而 API 正则对主机无限制，因此任意主机的 `/api/**`（含外站）都会命中 API 路由，不会进入 external 拦截路由，也不会写入 `externalRequests`。
- **独立探针复现**（Node + 系统 Chrome，直接复用两段等价正则，无仓库改动）：
  - 先注册 external 正则、后注册 API 正则；`page.setContent` 后执行 `fetch('https://example.invalid/api/v1/x')`；
  - 实测输出：`status=200`、`hits=["api:https://example.invalid/api/v1/x"]`（external 处理器未执行 → `externalRequests=[]`）。
  - 对照：非 `/api` 外站 URL（如 `https://example.invalid/leak`）才会走 external 路由被 abort/记录；E2E 报告中的受保护探针只覆盖了非 `/api` 路径。
- **影响**：全局 afterEach 断言 `externalRequests==[]` 对该类请求永不失败；若未来用例/页面代码误请求外站 `/api/**`，会被 mock 静默返回 200，隔离门禁漏报（不会真实触网，但违反“外部请求全局失败断言”的目标与报告声明）。
- **修复建议**：将 API 路由限制到 E2E origin（如 `new RegExp('^https?://(?:127\\.0\\.0\\.1|localhost):' + port + '/api(?:/|$)')`），或调整注册顺序使 external 路由优先；并把受保护探针补上 `https://example.invalid/api/v1/x` 用例；修复后重跑两次全量 E2E。

## 3. Should

| ID | 位置 | 问题/建议 |
|---|---|---|
| **F-S1** | `E:\insight-web\e2e\support\test.ts:16-17` | `const api = getMockApi(page); if (!api) return`：若某条用例未调用 `mockApi(page)`，全局隔离守卫直接跳过（也不会有 route 拦截）。当前 97/97 均调用 `mockApi`，但建议 fixture 在 `api==null` 时直接失败（或 auto 安装 mock），避免未来新用例静默绕过。 |
| **F-S2** | `E:\news\docs\implementation-reports\wp9-fix-report.md:104`；`wp9-implementation-report.md:186,81-83` | 报告正文残留旧计数：fix-report §4.2 表仍写 19 类/127 测试；implementation-report §4.2 仍写“共 47 个新用例”（最终 142-64=78 个新增，22 类；应列 JobPollingRunnerTest/JobsViewModelTest/NullSafetyRepositoryTest/LoginViewModelNullSafetyTest/ProfileViewModelNullSafetyTest/AuthRepositorySessionTest 等）。顶部勘误已给出 22/142，但建议清理正文避免验收误读。 |
| **F-S3** | `E:\news\docs\implementation-reports\wp9-e2e-report.md:210` | “非 E2E origin 的 http(s) 请求（允许列表仅 127.0.0.1:4317/localhost:4317）abort 并记入 externalRequests”对 `/api/**` 外站 URL 不成立（见 M-1）；修复后同步修正表述并记录新增探针。 |

## 4. Android S-4 空安全复核（通过）

### 4.1 代码与全部调用点

- `ApiCall.kt:96-131`：`apiCall<T>`/`apiCallRetry<T>` 返回 `Result<T?>`；新增 `Result<T?>.requireData(message)`（成功但 data=null → 明确 `ApiException(SERVER_ERROR,message)`；保留原失败异常）；`apiCallFull` 对 null envelope（Retrofit 204/空 body）按 `ApiEnvelope(code=0,data=null)` 成功处理。
- 主源码中 `apiCall`/`apiCallRetry` 调用点全部在四个仓库且逐项处理：
  - `MeRepository.kt:43-98`：removeFavorite/recordHistory 写入忽略 null 成功；`clearHistory` → `it?.cleared ?: 0` 成功；`preferences` → `requireData("服务端未返回个性化设置")`；`savePreferences` null → 回退提交值；`industries` → 空列表；`markRead`/`markAllRead` null → 本地回退对象。
  - `AuthRepository.kt:64-126`：`resumeSession` 成功但 data=null → 清当前会话（token/user/搜索历史）+ `UNAUTHORIZED "登录状态已失效，请重新登录"`；失败分支保留 401 清理、网络错误不清；`login` data=null → 失败“登录响应缺少会话信息”且不写会话；token 空白或 user.username 空白 → `UNAUTHORIZED "登录响应缺少会话信息"`；`changePassword/logout` 空 data 视为成功。
  - `ArticleRepository.kt:153-228`：categories/categoryStats/sources/industries/tags null → 空列表；search/articleDetail/generateChecklist → `requireData` 明确失败；addFavorite/removeFavorite null → 回退 `FavoriteResponse(articleId, favorite=true/false)`；checklist 仍保留 40402/裸 404 业务区分；recordHistory 忽略结果。
  - `JobRepository.kt:24-41`：submit/get/resume → `requireData("服务端未返回作业信息")`；list（`apiCallFull`）null → 空列表；全部单次请求不重试。
- 其余 envelope 调用方 `AdminRepository.write/page`、`MeRepository.favorites/history/notifications`、`ArticleRepository.listArticles/recommendations/todos` 均用 `env.data ?: 默认值` 或显式失败；全仓 main 源码 grep 未发现 `getOrNull()!!`/`getOrThrow()`/`.data!!`/unsafe `as T` 残留（仅常规 Android 组件类型转换）。
- `LoginViewModel.kt`/`ProfileViewModel.kt` 仅增加可选 `scopeProvider`（默认 `viewModelScope`）用于 JVM 注入，所有协程经 `scope()`；未改生产默认行为。Profile 的 clearHistory/preferences/savePreferences/industries 空 data 路径分别走成功清空、读取失败提示、回退提交值、空列表；Login 的 resume/login 空 data 走失败且不进入已登录。

### 4.2 测试与实跑

- 独立实跑 `gradlew.bat :app:testDebugUnitTest --rerun-tasks --offline --no-daemon`（JAVA_HOME/ANDROID_HOME 前置、清代理）：**BUILD SUCCESSFUL in 1m6s**，26 tasks executed；JUnit XML 汇总 **22 classes / 142 tests / 0 failures / 0 errors / 0 skipped**（mtime 01:05:42）。
- 与空安全直接相关并已实际执行的类：`NullSafetyRepositoryTest` 7、`LoginViewModelNullSafetyTest` 3、`ProfileViewModelNullSafetyTest` 3、`AuthRepositorySessionTest` 7（含 login/resume null data 2 条）、`ApiCallContractTest` 13；全部 0 失败。测试使用真实 Repository/ViewModel 调用链 + 动态代理 ApiService（JSON data:null 与 suspend 返回 null 模拟 204 空信封），断言无 NPE 且语义正确（清历史返回 0、preferences 明确失败、写回退、登录缺会话失败、resume 清 token、列表空、必需对象失败）。
- 全仓 main 无强解非空残留；`JobRepositoryTest` 4 通过（list 单次 503 等）。

## 5. E2E 加固与实跑复核

- **G08/G09 去墙钟**：`p0-contract-resilience.spec.ts:262-270,285-289,340-347` 改用 `MockApi.receivedAt`（Node 侧接收时间戳）验证 429/503 Retry-After:1 间隔 ≥900ms <10s、G09 第 1→3 次请求间隔 ≥1100ms；429 无头/Retry-After:40 改为恰好 1 次请求 + 错误在默认 8s 期望内可见 + 再等 1.2s 仍 1 次。文件中不再有基于 `page.goto` 的 `<1500ms` 墙钟断言（残留 `p0-article.spec.ts:260` 是目录锚点 DOM 位置 <300px，非时间）。
- **路由与全局守卫**：`mock-api.ts:151-166` 外部拦截 + `/api/**` 路由；`support/test.ts:12-32` auto fixture 在每个用例 teardown 断言 `unmatched==[]`、`externalRequests==[]`；7 个 spec 全部改用 `./support/test` 的 `test`（grep 确认），97/97 均调用 `mockApi`，无 skip/only/fixme。外部 `/api` host 绕过见 M-1；未调用 mockApi 的绕过见 F-S1。
- **两次独立全量 E2E（清全部大小写代理 + `NODE_USE_ENV_PROXY`）**：
  - Run 1：`97 passed (1.6m)`，exit 0；results.json **expected=97 unexpected=0 skipped=0 flaky=0 duration=98491.51ms**。
  - Run 2：`97 passed (1.6m)`，exit 0；results.json **expected=97 unexpected=0 skipped=0 flaky=0 duration=98583.626ms**（最终保留）。
  - 0 重试（config `retries:0`）；G08/G09 两次均通过，无历史墙钟抖动。
- **未覆盖/诚实披露**：G10 提交 job（无 job 提交 UI）未覆盖；G04 字段级 details 不在 UI 渲染；G07 job 40903 无对应操作；G08 无剩余秒数倒计时；真实后端联调、真实 IME、完整浏览器/读屏矩阵未执行；`wp9-e2e-report.md` §5 已逐条披露，未虚报。
- 说明：复核中一次“Web test + 两次 E2E 合并前台命令”因复核工具单次 120s 上限被中断（未产出结果，随后已分别独立完整执行并通过）；不计入通过证据。

## 6. 全部门禁实跑（清所有大小写代理）

### Web（`E:\insight-web`）

| 命令 | 独立实跑结果 |
|---|---|
| `npm.cmd run test` | **exit 0**；`Test Files 31 passed (31)`、`Tests 456 passed (456)`（11.60s） |
| `npm.cmd run test:coverage` | **exit 0**；总语句 **91.79%**、分支 **87.63%**、函数 **90.92%**、行 **93.94%**（阈值 80/75/80/80） |
| `npm.cmd run typecheck` | **exit 0**（无输出） |
| `npm.cmd run build` | **exit 0**；`built in 1.06s`，仅既有 chunk >500kB 提示 |
| `npm.cmd run lint`（全仓含 e2e） | **exit 0**，无 error/warning |
| `npm.cmd run test:e2e` ×2 | **97 passed / 97 passed**，两次 exit 0；JSON 均 97/0/0/0（见 §5） |

### Android（`E:\androidapp`；ANDROID_HOME/JAVA_HOME 前置）

| 命令 | 独立实跑结果 |
|---|---|
| `gradlew.bat :app:testDebugUnitTest --rerun-tasks --offline --no-daemon` | **BUILD SUCCESSFUL in 1m6s**（26 tasks executed）；**22 classes / 142 tests / 0 failures / 0 errors / 0 skipped** |
| `gradlew.bat :app:lintRelease --rerun-tasks --offline --no-daemon` | **BUILD SUCCESSFUL in 2m5s**（28 tasks executed）；`lint-results-release.xml`：**0 Error / 383 Warning**（mtime 01:07:47） |
| `:app:assembleDebug` | 按 task-36 未要求/未执行；未发布 APK |

- 共享契约 fixture：权威副本/Web/Android 三处各 **27 文件**（26 JSON + README），逐文件 SHA256 全部一致（counts=27/27/27 allMatch=True）。
- 报告计数核对：三份报告顶部/摘要最终计数与实测一致（Web 31/456、Android 22/142、E2E 97、lint 0 Error/383 Warning、fixture 27）；正文遗留旧计数见 F-S2。

## 7. 未验证项（不得视为通过）

1. Android 仪器测试、模拟器/真机、JobsActivity/Login/Profile 页面真实渲染与旋转/后台恢复/杀进程重建/弱网/深色/软键盘（无 `androidTest`、无设备证据）。
2. Android 204/空响应经真实 Retrofit/OkHttp 网络栈（仅 JVM 以动态代理 + suspend 返回 null 模拟空信封）；真实后端联调（WP4 字段、operator 权限、Retry-After 实际返回）未执行。
3. E2E 的真实后端联调（全部 route mock）、G10 提交 job、真实 IME、Edge/多分辨率/缩放/读屏/axe/真实移动设备矩阵。
4. `:app:assembleDebug`/Release 打包与签名（本轮未跑、未发布 APK）。

## 8. 建议处置顺序

1. 修复 Must M-1（API 路由限定 E2E origin 或调整 external 路由优先级；补外站 `/api` 受保护探针），并顺手让 `support/test.ts` 在缺失 MockApi 时失败（F-S1）；重跑两次 E2E。
2. 清理 F-S2/F-S3 报告旧计数与隔离声明。
3. 其余门禁与 Android 空安全已达到本 task 要求；Android 真机/模拟器与真实后端联调仍需负责人授权后补证。
