# WP11 最终门禁报告：crawler + insight + Web

> 执行者：`wp11-gates-3`（受 `lead` 委派；tree `tree-3415291689184691`，shared task `wp11-gates-crawler` / `wp11-gates-insight` / `wp11-gates-web`，task-39）
> 执行窗口：2027-01-01 03:03 – 03:25（Asia/Shanghai）
> 执行边界：只执行门禁、落盘原始日志、写本报告。未修改任何业务代码/测试/配置，未 commit/push，未连接 Android 设备，未访问生产端口/数据，未启动生产服务。
> 证据目录：`E:\news\.local\wp11-gates\`（全部原始 stdout/stderr、退出码、耗时、结果 JSON、失败截图与 trace 副本）

---

## 1. 结论摘要

| 仓库 | 门禁结论 | 关键实际结果 | 失败/待办 |
| --- | --- | --- | --- |
| crawler（`E:\news`） | **最终态全部通过**（初次 ruff/mypy 失败，上游修复后复跑通过） | compileall exit 0；unittest **Ran 691 tests / OK (skipped=1)**；`SMOKE TEST PASSED`；`API SMOKE TEST PASSED`；ruff `All checks passed!`；mypy `Success: no issues found in 89 source files` | 无（初次失败的 3 条 ruff + 7 条 mypy 见 §3.2，均已由上游 WP10 供应链修复消除并复验） |
| insight（`E:\news-insight`） | **全部通过** | pytest **1102 passed in 403.48s (0:06:43)**；ruff `All checks passed!`；mypy `Success: no issues found in 83 source files`；`all 2 YAML files parsed` | 无（无 supply-chain 相关失败；定向 40 passed 复验） |
| Web（`E:\insight-web`） | **静态与构建通过；E2E 未全绿** | Vitest **41 files / 612 tests passed**；typecheck exit 0；只读 ESLint exit 0；只读 stylelint exit 0；build exit 0（dist 80 文件哈希前后完全一致）；Playwright **115 条：113 passed / 2 failed** | 2 条确定性 E2E 失败（C07 日期跨年；WP7-A11Y-PROFILE 未 mock batch-delete），已定向复现 2/2 failed，根因见 §5.4；**未擅自修复** |

**总体判断：** crawler 与 insight 门禁全绿；Web 静态/构建全绿，E2E 存在 2 条**确定性测试缺陷**（本轮两次运行均失败，非并发抖动），因此 WP11 门禁**不能标记为全绿**。两处失败均定位在测试夹具/断言层（日期基准、mock 路由契约），不涉及产品代码改动；需 Web owner 修复后重跑 `npm run test:e2e`。

---

## 2. 工作区基线、边界与代理处理

### 2.1 仓库基线（开工时记录，`git-baseline.txt`）

| 仓库 | branch | HEAD | `status --porcelain` 行数 |
| --- | --- | --- | --- |
| `E:\news` | `feat/site-adapters` | `ab3f4fdf0fb1e99514003b40282e8b18a31b8005` | 58 |
| `E:\news-insight` | `feat/semantic-search` | `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef` | 121 |
| `E:\insight-web` | `fix/nginx-api-key-passthrough` | `397533e81b5e81cf504fbafe41635130d4744753` | 86 |

- 门禁结束时三仓库的 `git status --porcelain` 与 `git diff --stat` 和基线**逐行一致**（`git-final.txt` 对比 `git-baseline.txt` 无差异）。
- 门禁窗口内上游（供应链子代理）修改了两个**未跟踪**文件：`scripts/check_supply_chain.py`（mtime 03:08:23）、`regression/test_supply_chain.py`（mtime 03:08:48）；均不在本轮门禁的写入范围内。其余仓库文件未被改动；`insight-web` 的 `auto-imports.d.ts` / `components.d.ts` mtime 被 Vite dev/test 刷新但 `git diff` 无差异。
- 运行期缓存/产物：`__pycache__`、`.pytest_cache`、`e2e/.artifacts` 属运行期产物；`dist` 为 gitignore 产物（`git ls-files dist` = 0），build 后可复现完全一致。
- 本报告为唯一文档写入；原始日志与脚本位于 `E:\news\.local\wp11-gates\`（`.local/` 已在基线中为未跟踪目录）。

### 2.2 代理变量处理

- 每个 runner 脚本启动时删除全部大小写代理变量：`HTTP_PROXY/HTTPS_PROXY/NO_PROXY/ALL_PROXY/http_proxy/https_proxy/no_proxy/all_proxy/NODE_USE_ENV_PROXY`；
- 三个 runner 均写出 `leftover_proxy_vars=0`：`crawler-proxy-cleared.txt`、`insight-proxy-cleared.txt`、`web-proxy-cleared.txt`、`web-e2e-proxy-cleared.txt`、`crawler-recheck-proxy-cleared.txt`；
- insight pytest 通过 `run_pytest_clean.py` 在 **Python 进程内**再次删除上述变量并打印 `[proxy-clean] remaining proxy env vars: []` 后才 `pytest.main()`；
- Web Playwright 配置自身也会在加载时删除全部代理变量（`playwright.config.ts:4-9`），并给 Chromium 传 `--no-proxy-server`。

### 2.3 环境与工具链

| 项 | 值 |
| --- | --- |
| OS / CPU / 内存 / 磁盘 | Windows，16 逻辑核，31.28 GB（开工时可用约 8.88 GB），E: 可用约 55.7 GB |
| crawler Python | `E:\news\.venv\Scripts\python.exe` — Python 3.14.11；ruff 0.17.3；mypy 2.4.1 |
| insight Python | `E:\news-insight\.venv\Scripts\python.exe` — Python 3.14.7；pytest 9.2.0；ruff 0.17.5；mypy 2.4.1 |
| Node | v26.15.0；npm 11.21.3 |
| Web 测试栈 | Vitest 5.1.0；Playwright 1.66.1（`channel: chrome`，系统 Chrome 159.0.8154.113，4 workers，retries=0） |

---

## 3. crawler 门禁（`E:\news`）

### 3.1 初次执行（03:05:39 – 03:07:16）

全部命令在清除代理后的独立 PowerShell 进程中运行，`PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1`。时间表：`summary-crawler.tsv`。

| 步骤 | 实际命令 | exit | 耗时(s) | 实际结果 | 原始日志 |
| --- | --- | --- | --- | --- | --- |
| compileall | `.venv\Scripts\python.exe -X utf8 -m compileall -q news_crawler.py url_extract.py smoke_fixture.py backfill_raw_content.py smoke_test.py verify_live_news.py api.py api_smoke.py news_api gne regression`（CI 既定文件列表） | 0 | 0.60 | 无输出，退出码 0 | `crawler-compileall.out.log` / `.err.log` |
| 全量回归 | `.venv\Scripts\python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | 0 | 77.36 | **Ran 691 tests in 74.706s / OK (skipped=1)** | `crawler-unittest.out.log` / `.err.log` |
| smoke | `.venv\Scripts\python.exe -X utf8 smoke_test.py` | 0 | 1.06 | `SMOKE TEST PASSED` | `crawler-smoke.out.log` |
| api_smoke | `.venv\Scripts\python.exe -X utf8 api_smoke.py` | 0 | 5.28 | `API SMOKE TEST PASSED`（stderr 内的 `RuntimeError: boom` 为用例主动注入的负例，不影响退出码） | `crawler-api-smoke.out.log` / `.err.log` |
| ruff | `.venv\Scripts\python.exe -X utf8 -m ruff check .` | **1** | 0.29 | `Found 3 errors.`（全部可 fix） | `crawler-ruff.out.log` |
| mypy | `.venv\Scripts\python.exe -X utf8 -m mypy --no-incremental` | **1** | 12.25 | `Found 7 errors in 1 file (checked 89 source files)` | `crawler-mypy.out.log` |

说明：任务描述中的期望测试数为 686，实际执行为 **691**（报告当前最终工作区真实值；既有 686 项未被删除，为后续新增用例）。unittest 的 stderr 中有既有测试的预期错误日志与 `ResourceWarning`，最终 `OK (skipped=1)`。

### 3.2 初次失败详情（均位于上游新增的未跟踪供应链文件）

**ruff（`crawler-ruff.out.log`）—— `scripts\check_supply_chain.py`：**

- `I001 [*] Import block is un-sorted or un-formatted` → `scripts\check_supply_chain.py:13:1`
- `F401 [*] sys imported but unused` → `scripts\check_supply_chain.py:19:8`
- `F401 [*] typing.Any imported but unused` → `scripts\check_supply_chain.py:22:20`

**mypy（`crawler-mypy.out.log`）—— `regression\test_supply_chain.py`：**

- `regression\test_supply_chain.py:41: error: "type[SupplyChainCheckTest]" has no attribute "csc"  [attr-defined]`
- 同文件第 `44 / 58 / 69 / 78 / 89 / 100` 行同类 `attr-defined` 错误，共 7 条（`checked 89 source files`）。

该两文件当时均为未跟踪文件（`?? scripts/check_supply_chain.py`、`?? regression/test_supply_chain.py`，mtime 2027-01-01 02:35 左右）。失败与本轮清代理无关，未擅自修改。

### 3.3 上游修复后的复验与最终态（03:11:52 – 03:16:20）

lead 通知供应链子代理已修复上述两个文件；复验前记录新 mtime：`scripts/check_supply_chain.py` = `2027-01-01T03:08:23.4984711+08:00`，`regression/test_supply_chain.py` = `2027-01-01T03:08:48.3720571+08:00`。复验日志：`summary-crawler-recheck.tsv`、`crawler-recheck-*.out.log`；最终态全量补跑日志：`summary-crawler-final.tsv`、`crawler-final-*.log`。

| 步骤 | 实际命令 | exit | 耗时(s) | 实际结果 | 证据 |
| --- | --- | --- | --- | --- | --- |
| **ruff（修复后）** | `.venv\Scripts\python.exe -X utf8 -m ruff check .` | **0** | 0.86 | `All checks passed!` | `crawler-recheck-ruff.out.log` |
| **mypy（修复后）** | `.venv\Scripts\python.exe -X utf8 -m mypy --no-incremental` | **0** | 18.77 | `Success: no issues found in 89 source files` | `crawler-recheck-mypy.out.log` |
| compileall（最终态） | 同 3.1 | 0 | 0.55 | 退出码 0 | `crawler-final-compileall.log` |
| unittest（最终态） | `.venv\Scripts\python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | 0 | 65.86 | **Ran 691 tests in 64.084s / OK (skipped=1)** | `crawler-final-unittest.out.log` / `.err.log` |
| smoke（最终态） | `.venv\Scripts\python.exe -X utf8 smoke_test.py` | 0 | 1.08 | `SMOKE TEST PASSED` | `crawler-final-smoke.out.log` |
| api_smoke（最终态） | `.venv\Scripts\python.exe -X utf8 api_smoke.py` | 0 | 3.95 | `API SMOKE TEST PASSED` | `crawler-final-api-smoke.out.log` |

**crawler 最终结论：6 项门禁全部 exit 0（compileall / unittest 691 OK skipped=1 / smoke / api_smoke / ruff / mypy）。**

---

## 4. insight 门禁（`E:\news-insight`）

执行窗口 03:07:37 – 03:14:58；此处 Web 静态门禁同时运行（16 核），因此 pytest 墙钟略长于 WP10 报告中的 336s。全部 runner 清代理 + pytest 进程内再清代理。时间表：`summary-insight.tsv`。

| 步骤 | 实际命令 | exit | 耗时(s) | 实际结果 | 原始日志 |
| --- | --- | --- | --- | --- | --- |
| compileall（附加） | `python -X utf8 -m compileall -q app tests tools` | 0 | 2.12 | 退出码 0 | `insight-compileall-extra.out.log` |
| **全量 pytest** | `python -X utf8 E:\news\.local\wp11-gates\run_pytest_clean.py -q -p no:cacheprovider`（等价 `pytest -q -p no:cacheprovider`，wrapper 先清进程内代理） | **0** | 406.91 | **`1102 passed in 403.48s (0:06:43)`**（0 failed / 0 skipped / 无 warning 行） | `insight-pytest.out.log` / `.err.log`（err 为空）；首行 `[proxy-clean] remaining proxy env vars: []` |
| **ruff** | `python -X utf8 -m ruff check app tests tools` | **0** | 0.21 | `All checks passed!` | `insight-ruff.out.log` |
| ruff（附加，CI 写法） | `python -X utf8 -m ruff check .` | 0 | 0.21 | `All checks passed!` | `insight-ruff-all-extra.out.log` |
| **mypy** | `python -X utf8 -m mypy --no-incremental app tools` | **0** | 30.29 | `Success: no issues found in 83 source files` | `insight-mypy.out.log` |
| **YAML lint** | `python -X utf8 tools/yaml_lint.py` | **0** | 1.13 | `all 2 YAML files parsed` | `insight-yaml-lint.out.log` |
| 供应链/模型定向（附加） | `python -X utf8 run_pytest_clean.py -q -p no:cacheprovider tests/tools/test_check_supply_chain.py tests/test_model_integrity.py tests/test_model_runtime.py` | 0 | 4.28 | `40 passed in 3.30s` | `insight-supplychain-targeted.out.log` |

**insight 结论：全量 pytest 1102 passed + ruff + mypy + yaml_lint 全部 exit 0；未出现任何 supply-chain 相关失败，定向 40 项亦全部通过。**

---

## 5. Web 门禁（`E:\insight-web`）

### 5.1 单元测试 / 类型 / 只读 lint / 构建

全部经 `cmd.exe /d /s /c` 以清除代理后的环境运行；日志 `web-*.out.log` / `.err.log`。注意：`package.json` 的 `lint` 带 `--fix`，**未运行**；本轮使用只读的 `npx eslint . --ext .ts,.vue` 与只读 `npm run lint:style`。

| 步骤 | 实际命令 | exit | 耗时(s) | 实际结果 | 原始日志 |
| --- | --- | --- | --- | --- | --- |
| Vitest 全量 | `npm run test`（`vitest run`） | **0** | 33.98 | **Test Files 41 passed (41)；Tests 612 passed (612)**；Vitest 自报 Duration 31.17s | `web-vitest.out.log`（stderr 见 §5.5 非致命告警） |
| typecheck | `npm run typecheck`（`vue-tsc --noEmit`） | **0** | 15.19 | 无错误输出 | `web-typecheck.out.log` |
| 只读 ESLint | `npx eslint . --ext .ts,.vue`（**无 `--fix`**） | **0** | 10.45 | 无输出（0 error / 0 warning） | `web-eslint.out.log`（0 字节） |
| 只读 stylelint | `npm run lint:style`（`stylelint "src/**/*.{css,vue}"`） | **0** | 2.57 | 无错误输出（WP0 基线的 16 errors 已消除） | `web-stylelint.out.log` |
| 构建 | `npm run build`（`vue-tsc --noEmit && vite build`） | **0** | 15.49 | `✓ 2466 modules transformed`，`✓ built in 1.94s`；stderr 仅 chunk >500 kB 提示（见 §5.5） | `web-build.out.log` / `.err.log` |

> 证据口径说明：`summary-web.tsv` 在 `run-web-build.ps1` 重新初始化后仅保留 `web-build` 行；静态四步的耗时取自各自 runner 的当次 stdout 回显（已在本会话记录），合并时间表见 `summary-web-all.tsv`，各步骤原始输出见对应 `web-*.log`。

### 5.2 build 对 dist 的影响（前后清单 + SHA-256）

- 构建前：`dist-before.tsv`，**80** 个文件（相对路径 / 字节数 / SHA-256）；构建后：`dist-after.tsv`，**80** 个文件；
- `dist-diff.txt`：`before_files=80 after_files=80 added=0 removed=0 changed=0 unchanged=80` —— 本次 build 产物与既有 dist **逐文件 SHA-256 完全一致**（可复现）；
- `git -C E:\insight-web ls-files dist` = 0 个文件（dist 未被跟踪/被忽略）；`web-git-before-build.txt` 与 `web-git-after-build.txt` 行数一致（86），build 前后 `git status` 无变化；
- 未提交任何构建产物。

### 5.3 Playwright E2E（全量，非 matrix）

- 执行命令：`npm run test:e2e`（`playwright test`；配置 `testDir: ./e2e`、`testMatch: **/*.spec.ts`、忽略 `wp7-states.spec.ts`、`channel: chrome`、`workers: 4`、`fullyParallel`、`retries: 0`、`timeout 45s`，`e2e/.artifacts` 输出 JSON/list）；
- 执行结果（`summary-web-e2e.tsv`、`web-e2e.out.log`、`web-e2e-results-full.json`）：**exit 1，耗时 191.66s**，`Running 115 tests using 4 workers`，`113 passed (3.2m)`，`2 failed`；`results.json.stats`：`expected=113, unexpected=2, skipped=0, flaky=0`；
- 端口 4317：运行前/后均无监听（`port4317_listening_before=0` / `after=0`），无残留 dev server；
- 定向复跑（`web-e2e-retest.out.log` / `web-e2e-retest-results.json`）：`npx playwright test e2e/p0-home.spec.ts:212 e2e/wp7-a11y.spec.ts:28` → **exit 1，20.62s，2 failed**（`expected=0, unexpected=2`）。两条失败**确定性复现**，不是并发/负载抖动；未通过改代码或放宽断言掩盖；
- 原始失败产物（完整运行）已保留：`e2e-artifacts-full\`（含两条失败的 `error-context.md`、`test-failed-1.png`、`trace.zip`，共 8 文件约 2.78 MB）与 `web-e2e-results-full.json`。

### 5.4 E2E 两条失败详情与根因定位（只读分析，未改代码）

#### 失败 1：`e2e\p0-home.spec.ts:212` — `[C07] 全部接口失败：显示错误、不刷新更新时间，下一轮自动刷新恢复`

- 实际断言失败：`expect.poll(cardValueText(page, 0)).toBe('1篇')` 超时 8000ms，**Expected "1篇" / Received "0篇"**（`p0-home.spec.ts:240-242`）；页面快照确认顶部时间为 `2026/12/31 10:05`、卡片为「今日新增公告 0 篇」「近 7 天高价值公告 0 篇」，而推荐/待办已恢复（说明 5 分钟自动刷新本身已触发并恢复数据）。
- 根因（**测试日期基准缺陷，确定性**）：
  - 测试用 `page.clock.install({ time: new Date('2026-12-31T10:00:00+08:00') })` 固定浏览器时钟（`p0-home.spec.ts:230`），但 mock 数据 `atDay(0)` 来自 `e2e/support/data.ts` 的 `daysAgo(0)` → `ymd(new Date())`，取的是 **Node 真实系统日期**；本轮执行时系统日期为 `2027-01-01`（+08:00），因此文章 `published_at` 为 `2027-01-01 09:00:00`。
  - `HomeView.vue:358-361` 的 `todayCount` 用页面时钟下的 `new Date()` 计算 `today = 2026-12-31`，`2027-01-01` 的文章不计入「今日新增」，同理也不落入以 2026-12-31 为终点的「近 7 天」，于是显示 `0篇`。
  - 该测试在系统日期为 2026-12-31 时可通过；跨到 2027-01-01 后必现。复跑再次同样失败。
- 证据：`web-e2e.out.log`、`web-e2e-results-full.json`、`e2e-artifacts-full\p0-home-...\error-context.md` / `test-failed-1.png` / `trace.zip`、`web-e2e-retest.out.log`。
- 建议修复（供 Web owner）：让测试数据与 fake clock 对齐（例如 C07 的 mock 文章用固定 `2026-12-31 09:00:00`，或 `atDay` 支持传入 base 日期使用 `2026-12-31`，或把 clock 安装为与 `atDay(0)` 同一日期）。

#### 失败 2：`e2e\wp7-a11y.spec.ts:28` — `[WP7-A11Y-PROFILE] 收藏部分失败/失败项重试/确认态 axe`

- 实际断言失败：`expect(page.locator('.failed-ops')).toBeVisible()` 超时 8000ms，元素不存在（`wp7-a11y.spec.ts:49`）。失败快照显示页面状态行：`取消收藏已对账：实际删除 0 / 未删除 2（成功 0 / 未变更 2 / 无效或失败 0）`，收藏列表变为空。
- 根因（**测试夹具未跟上 WP9 批删接口，确定性**）：
  - 该测试只 mock 了逐条 `DELETE /api/v1/me/favorites/{id}`（`wp7-a11y.spec.ts:35-40`），期望 f1 成功、f2 失败。
  - 但当前 `ProfileView.vue` 在选中 2 条批量取消时走 `batchRemoveFavorites`（`ProfileView.vue:515-529`），向 `POST /api/v1/me/favorites/batch-delete` 发请求（`src/api/account.ts:289-323`）；`e2e/support/mock-api.ts:355-381` 已为这个路由注册了**默认处理器**，对每个 id 返回 `status: already_absent, removed: false, favorite_total: 0`，因此测试内的逐条 DELETE mock 永远不会被调用，UI 将其按「已对账/未变更」处理，不会产生 `failed-ops`。
  - 对照组：`e2e/wp7-regression.spec.ts:61` 已显式 `api.onPost(/^\/api\/v1\/me\/favorites\/batch-delete$/, ...)` 覆盖该路由，对应 `[WP7-P1]` 用例本次通过。复跑同样失败。
- 证据：`web-e2e.out.log`、`web-e2e-results-full.json`、`e2e-artifacts-full\wp7-a11y-...\error-context.md` / `test-failed-1.png` / `trace.zip`、`web-e2e-retest.out.log`。
- 建议修复（供 Web owner）：在该测试内注册 `api.onPost(/^\/api\/v1\/me\/favorites\/batch-delete$/, ...)`（或扩展 `mockApi` 让 DELETE mock 生效前覆盖默认 handler），返回 f1 `removed:true/status:removed`、f2 `removed:false/status:failed`（带 retryable/code），再运行 axe 检查。

### 5.5 非致命告警/说明（未判失败）

- Vitest stderr（`web-vitest.err.log`）：jsdom `Not implemented: Window.scrollTo()`、Vue `[Vue warn]: Component emitted event "change"/"update:page-size" ...` 等运行期告警，未影响 612 条通过；
- `vite build` stderr（`web-build.err.log`）：`Some chunks are larger than 500 kB after minification`（`echarts` 507.71 kB 等），仅为 chunk 体积提示；
- `api_smoke.py` stderr 含预期负例 traceback（`RuntimeError: boom` / 抓取失败任务），stdout 为 `API SMOKE TEST PASSED` 且 exit 0；
- unittest stderr 为既有负例日志与 `ResourceWarning`，最终 `OK (skipped=1)`。

---

## 6. 未执行范围 / 限制（不得当作已通过）

- **Android**：按分工由另一子代理执行，本轮未连设备、未运行 Gradle/仪器测试；
- Web 未运行：`npm run test:coverage`（覆盖率门槛）、`npm run test:e2e:matrix`（12 投影矩阵）、独立 axe CLI/整页扫描（仅运行了 E2E 内的 `wp7-a11y.spec.ts`）；
- 未与真实 insight 后端做隔离联调（Web E2E 全为 `page.route` mock）；未做生产/真实弱网/外网验证；
- 未执行 Docker 构建/容器内测试；Python 门禁在宿主机 Python 3.14（crawler 3.14.11 / insight 3.14.7）运行，未覆盖 CI 的 3.10–3.13 矩阵；
- 未验证 E2E 的 `wp7-states.spec.ts`（配置显式忽略，矩阵专用）；
- 未修复任何失败：按职责只报告与定位。

---

## 7. 证据清单（`E:\news\.local\wp11-gates\`）

| 文件 | 说明 |
| --- | --- |
| `git-baseline.txt` / `git-final.txt` | 三仓库开工/收尾 branch、HEAD、porcelain 状态、diff stat |
| `baseline.ps1` / `run-crawler.ps1` / `run-insight.ps1` / `run-web-static.ps1` / `run-web-build.ps1` / `run-web-e2e.ps1` / `run-crawler-recheck.ps1` / `run-crawler-finaltest.ps1` / `run-web-e2e-retest.ps1` / `final-state.ps1` / `dist-diff.ps1` | 可复现 runner 脚本（均清代理） |
| `run_pytest_clean.py` | insight pytest 进程内清代理 wrapper |
| `summary-crawler.tsv` / `summary-crawler-recheck.tsv` / `summary-crawler-final.tsv` | crawler 初次 / 上游修复后复验 / 最终态 步骤-退出码-耗时 |
| `crawler-compileall.*` / `crawler-unittest.*` / `crawler-smoke.*` / `crawler-api-smoke.*` / `crawler-ruff.out.log` / `crawler-mypy.out.log` | crawler 初次门禁原始日志（含失败详情） |
| `crawler-recheck-ruff.out.log` / `crawler-recheck-mypy.out.log` | crawler 修复后 ruff/mypy 通过日志 |
| `crawler-final-*.log` | crawler 最终态 unittest/compileall/smoke/api_smoke 日志 |
| `crawler-*-proxy-cleared.txt` | 各 crawler runner 代理残留计数（均为 0） |
| `summary-insight.tsv` | insight 步骤-退出码-耗时 |
| `insight-pytest.out.log` / `.err.log` / `insight-ruff.out.log` / `insight-ruff-all-extra.out.log` / `insight-mypy.out.log` / `insight-yaml-lint.out.log` / `insight-supplychain-targeted.out.log` | insight 门禁原始日志 |
| `summary-web.tsv` / `summary-web-all.tsv` | Web 步骤时间表（合并视图见 `summary-web-all.tsv`） |
| `web-vitest.out.log` / `.err.log`、`web-typecheck.*`、`web-eslint.*`、`web-stylelint.*` | Web 静态门禁日志 |
| `web-build.out.log` / `.err.log`、`web-git-before-build.txt`、`web-git-after-build.txt` | Web build 日志与 build 前后 git 状态 |
| `dist-before.tsv` / `dist-after.tsv` / `dist-diff.txt` | Web dist 80 文件前后 SHA-256 清单与差异统计（0 变化） |
| `web-e2e.out.log` / `.err.log`、`web-e2e-results-full.json`、`summary-web-e2e.tsv` | Web E2E 全量原始输出与 Playwright JSON 结果（113 passed / 2 failed） |
| `web-e2e-retest.out.log` / `.err.log`、`web-e2e-retest-results.json` | 两条失败定向复跑（2 failed，确定性） |
| `e2e-artifacts-full\` | 全量 E2E 失败产物副本：两条失败的 `error-context.md`、`test-failed-1.png`、`trace.zip`、`.last-run.json`、`results.json` |
| `web-git-before-e2e.txt` / `web-git-after-e2e.txt` / `web-git-before-build.txt` | E2E/build 前后 Web git 状态（行数一致，无变更） |

---

## 8. 待办与交接

1. **Web owner（阻塞 WP11 Web 全绿）**：修复 `e2e\p0-home.spec.ts` 的 C07 日期基准（对齐 fake clock 与 mock 日期）与 `e2e\wp7-a11y.spec.ts` 的 `[WP7-A11Y-PROFILE]`（mock `POST /api/v1/me/favorites/batch-delete` 返回 1 成功 1 失败）后重跑 `npm run test:e2e`；当前基线为 `113 passed / 2 failed`（115 条）。
2. **crawler**：复核已通过；无需后续门禁动作。注意上游 WP10 供应链文件修改后需保持 `ruff check .` 与 `mypy --no-incremental` 绿（本轮已复验）。
3. **insight**：全绿；注意全量 pytest 用时 403.48s（并发运行 Web 门禁时），单跑预期约 5–6 分钟。
4. 本报告未提交；按交接规则由 lead 决定是否纳入后续提交。
