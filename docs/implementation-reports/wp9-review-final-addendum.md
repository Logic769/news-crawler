# WP9 最终确认补充报告（task-41）

- 确认时间：2026-12-31 01:25–01:33（Asia/Shanghai）
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-41`（`review-wp9`）
- 复核对象：`E:\insight-web` 当前未提交工作区（HEAD `397533e81b5e81cf504fbafe41635130d4744753`）
- 参照：`wp9-review-final.md`、`wp9-e2e-report.md`、`wp9-fix-report.md`、`wp9-implementation-report.md`、`wp9-null-safety-fix.md`
- 约束执行：未改代码/配置/生产/提交，未发布 APK；唯一写入为本文件。执行 E2E 产生 `e2e/.artifacts` 生成物；负向探针产生的 `e2e/negative/.artifacts` 已清理。全仓 lint 前后 diff stat 不变（Web 43 files / 3320 insertions / 360 deletions）。

## 1. 结论

**PASS**

上一轮 Must（E2E 外站 `/api/**` 绕过隔离守卫）与两条 Should（缺失 MockApi 跳过守卫、报告旧计数）均已修复并经独立实跑确认；无新增 Must。WP9 本轮确认范围全部通过。

## 2. 逐项确认

### 2.1 mock-api.ts 同源限定与 external 后注册

- `E:\insight-web\e2e\support\mock-api.ts:151-173`：
  - `appOrigin = (?:127\.0\.0\.1|localhost):${port}`（`port = process.env.E2E_PORT ?? '4317'`）；
  - API 路由**先注册且限定 E2E origin**：`^https?://<appOrigin>/api(?:/|$)`（156-161）；同源任意 `/api/**` 由 `handleApiRoute` 处理，未匹配返回 599 并标 `unmatched`，不会转发 Vite 代理；
  - external 拦截**最后注册**（Playwright 后注册先执行）且**不限定路径**：`^https?://(?!(?:<appOrigin>)(?:/|$))`（166-172），覆盖所有非 E2E origin 的 http(s)（含外站 `/api/**`、其他 loopback 端口），记录到 `externalRequests` 后 `abort('failed')`。
- 与上轮实证对照：上轮探针 `https://example.invalid/api/v1/x` 命中 API mock 返回 200；本轮修复后该 URL 由 external 路由拦截并进入全局守卫失败（见 §2.3 探针 1 实际输出）。

### 2.2 test.ts 缺 mock 抛错

- `E:\insight-web\e2e\support\test.ts:16-21`：`getMockApi(page)` 为空时不再 `return`，改为 `throw new Error('isolation guard: mockApi(page) was not installed for this test; refusing to skip the network guard')`；其余 teardown 仍断言 `unmatched==[]`、`externalRequests==[]`（22-32）。
- 已由负向探针 3 实际触发（见 §2.3）。

### 2.3 负向探针 3 条按预期失败（独立实跑）

命令（清全部大小写代理）：

```powershell
cd E:\insight-web
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy,Env:NODE_USE_ENV_PROXY -ErrorAction SilentlyContinue
npx playwright test --config=e2e/negative/playwright.negative.config.ts
```

实测：`Running 3 tests using 1 worker` → **3 failed，NEG_EXIT=1**（预期失败），失败原因逐条匹配：

| 探针 | 测试体断言 | teardown 实际失败信息 |
|---|---|---|
| 1 外站 `/api/v1/x` | fetch 未 resolve、API mock 未记录 example.invalid、`externalRequests` 含该 URL | `Error: blocked non-app http(s) requests: https://example.invalid/api/v1/x` |
| 2 同源未 mock `/api/v2/unmocked-probe` | 响应 599 / code 59900 / “E2E unmocked request”、记录 unmatched、`externalRequests==[]` | `Error: unmatched /api requests (no mock route): GET /api/v2/unmocked-probe -> 599` |
| 3 未调用 `mockApi` | 页面正常可见（`.login__title`） | `Error: isolation guard: mockApi(page) was not installed for this test; refusing to skip the network guard` |

- 负向探针文件为 `*.negative.ts`，官方配置 `testMatch: '**/*.spec.ts'` 不收集（负向配置 `testDir` 指向 `e2e/negative` 且 `testMatch: '**/*.negative.ts'`）；官方 97 条计数不受影响（见 §2.4）。
- 复核执行产生的 `e2e/negative/.artifacts`（10 文件）已删除，未改源码。

### 2.4 正式 E2E 97 条全过（独立实跑）

命令（清全部大小写代理 + `NODE_USE_ENV_PROXY`）：`npm.cmd run test:e2e`

- 实测：`Running 97 tests using 4 workers` → **`97 passed (1.7m)`**，**E2E_EXIT=0**。
- `E:\insight-web\e2e\.artifacts\results.json`：**expected=97 / unexpected=0 / skipped=0 / flaky=0 / duration=100302.596ms**。
- 官方套件仍为 97 条（7 个 `*.spec.ts`），无 skip/only；7 个 spec 全部从 `./support/test` 导入全局守卫，97/97 调用 `mockApi`。
- 本次按 task-41 要求至少独立运行 1 次即通过；上一轮（task-36）在修复前也已两次 97/97，G08/G09 无墙钟抖动问题。

### 2.5 全仓 lint 0 error（独立实跑）

命令：`npm.cmd run lint`（`eslint . --ext .ts,.vue --fix`，含 `e2e/`、`e2e/negative/`、`playwright.config.ts`）

- 实测：**LINT_EXIT=0**，输出仅 npm 脚本头（0 error / 0 warning）；执行前后 `git diff --stat` 均为 `43 files changed, 3320 insertions(+), 360 deletions(-)`，未改动源码。
- `git status` 仍为既有未提交业务/测试改造 + `e2e/`、`playwright.config.ts` 未跟踪，无额外临时文件残留。

### 2.6 报告计数统一核对

| 报告 | 最终计数/结论 | 结论 |
|---|---|---|
| `wp9-fix-report.md:104` | Android **22 类 / 142 tests / 0 failures / 0 skipped**；注明 task-16 17/111、task-27 19/127 为历史阶段值 | 一致 |
| `wp9-implementation-report.md:190-191`、§2.4（82-86） | 22 类 / 142 用例；12 个新增测试类 / +78 用例，列明 job 5 类 + 空安全/契约等 7 类，阶段归因清晰；早期 23 JSON/24 文件、E2E 0 条均显式标注历史快照/由勘误覆盖 | 一致 |
| `wp9-null-safety-fix.md:66` | 22 类 / 142 tests（较 task-27 19/127 增加 3 类/15 用例） | 一致 |
| `wp9-e2e-report.md:15,21,30-32,179-180,217-225` | 官方 97 条（不含 negative 探针）；隔离修复 M-1/F-S1 与负向 3 failed 记录完整；97/0/0/0 | 一致 |
| `wp9-contract/` 与两仓镜像 | 各 27 文件（26 JSON + README），SHA256 全一致（上一轮实跑） | 一致 |

- 检索 `19 类|127|47 个新用例|23 个 JSON|24 文件|E2E 0 条` 等旧值：仅作为带“历史阶段/历史快照/初版”标注的值出现，无需再改。

## 3. 残余未验证项（沿用并如实保留）

1. Android 仪器测试、模拟器/真机、页面真实渲染/旋转/后台恢复/杀进程重建/弱网/深色/软键盘（无 `androidTest`、无设备证据）。
2. Android 204/空响应经真实 Retrofit/OkHttp 网络栈（当前仅 JVM 以动态代理 + suspend 返回 null 模拟）；真实后端联调（WP4 字段、operator 权限、Retry-After 实际返回）未执行。
3. E2E 的真实后端联调（全部 route mock）、G10 提交 job（无 job 提交 UI）、真实 IME、Edge/多分辨率/缩放/读屏/axe/真实移动设备矩阵。
4. `:app:assembleDebug`/Release 打包与签名（本轮未执行，未发布 APK）。

## 4. 最终结论

**PASS**（task-41 范围内：同源限定 + external 后注册、缺 mock 抛错、负向 3 条预期失败、官方 E2E 97 passed 0 skip/fail/flaky、全仓 lint 0 error、报告计数统一，均经代码核对与独立实跑确认；无遗留 Must/Should）。
