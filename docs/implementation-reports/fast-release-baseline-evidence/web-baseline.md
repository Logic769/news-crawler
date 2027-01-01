# WP0 Web 基线报告：insight-web（task-3）

- 生成时间：2027-01-01（Asia/Shanghai）
- 角色：H（QA/Performance 基线），执行者 `wp0-web`
- 仓库/隔离 worktree：`E:\news\.agents\worktrees\fast-release-2027-01-01\insight-web`
- 分支 / HEAD：`fast-release/2027-01-01` / `f751c6d1993da1a023a97a0a0d82842425238aa1`
- 原始工作区 `E:\insight-web` 未执行 reset/clean/checkout/commit/push；未读取 `.env*`、token、用户数据或调用真实后端/LLM。
- 证据目录：`E:\news\.local\fast-release-2027-01-01\wp0\`（本报告及原始日志均在此）

## 1. 环境与 worktree 状态

| 项 | 实测 |
|---|---|
| Node / npm | `v26.15.0` / `11.21.3` |
| 初始 HEAD / branch / status | `f751c6d` / `fast-release/2027-01-01` / 干净（有未跟踪的既有启动批处理文件 `启动网站.bat`） |
| 依赖安装 | `npm ci`（清空大小写代理变量）：exit 0，60,589 ms，`added 463 packages`；`prepare` 执行 husky |
| 行尾修正 | 初始 worktree 继承 `core.autocrlf=true`，47 个 contract-v2 fixture 为 CRLF 与 LF manifest 不符；已仅在 worktree 局部配置 `core.autocrlf=false`，从 HEAD 重新落盘 tracked 文件为 LF，并用 `git add -u` 仅刷新 index stat（`git diff --cached --raw` 为空） |
| 配置影响 | 共享 `E:/insight-web/.git/config` 仅新增 `extensions.worktreeConfig=true`，`core.autocrlf` 已恢复为原值 `true`；本 worktree 的 `.git/worktrees/insight-web/config.worktree` 为 `core.autocrlf=false`。未修改任何 tracked 文件内容 |
| 最终 tracked status | 干净（无 M/A/D/R）；仅 untracked：既有 `启动网站.bat` 与 Playwright 生成的 `e2e/.artifacts/` |

## 2. 门禁与基线实测

日志文件均在 `E:\news\.local\fast-release-2027-01-01\wp0\`。

| 命令 | Exit | 耗时 (ms) | 结果摘要 | 日志 |
|---|---:|---:|---|---|
| `npm ci` | 0 | 60,589 | 463 packages，husky prepare 成功 | `insight-web-npm-ci.log`、`insight-web-npm-ci.meta.txt` |
| `npm run test`（首次，CRLF） | 1 | 67,981 | 41 文件中 40 通过、1 失败；548 tests passed；`tests/contractV2.spec.ts` 加载失败 `EXPECT=null`（47 个 manifest 哈希全不符） | 首次同名日志被后续覆盖；耗时/exit 见 `insight-web-gates.meta.txt` |
| `npm run test`（CRLF，隔离复跑） | 1 | 39,211 | 548 tests passed、1 suite 失败（同上） | `insight-web-test-crlf-fixed.log` |
| `npm run test`（LF 修正后） | 1 | 55,904 | 40 files passed / 1 failed；548 tests passed / 0 failed assertions；contractV2 仍加载失败：10 个 fixture 哈希不符 | `insight-web-test.log` |
| `node tests/fixtures/contract-v2/verify.mjs` | 1 | — | `VERIFY FAILED (10 issue(s))`，仅 sha256 mismatch 10 项 | 见第 3 节 |
| `npm run typecheck`（LF 后） | 0 | 13,793 | `vue-tsc --noEmit` 通过（CRLF 时 17,527 ms 也通过） | `insight-web-typecheck.log` |
| `npx eslint . --ext .ts,.vue`（只读，LF 后） | 0 | 9,199 | 无输出/无错误（CRLF 时 15,831 ms 同样通过）；未使用 `npm run lint`/`--fix` | `insight-web-eslint.log` |
| `npm run lint:style`（LF 后） | 0 | 2,710 | stylelint 通过（CRLF 时 2,848 ms） | `insight-web-stylelint.log` |
| `npm run build`（LF 后） | 0 | 16,971 | 构建成功（CRLF 时 20,912 ms）；有 chunk >500 kB 警告 | `insight-web-build.log` |
| `npx playwright --version` / `--list` | 0 | — | Playwright 1.66.1；系统 Chrome/Edge 可用；列出 115 tests / 9 files | 见会话/日志 |
| `npx playwright test` | 1 | 330,438 | 115 项：114 passed / 1 failed / 0 skipped / 0 flaky；失败 `e2e/p0-auth.spec.ts:223` A09 | `insight-web-playwright.log`、worktree `e2e/.artifacts/results.json` |

未运行项：`npm run test:e2e:matrix`（矩阵 config 覆盖 Chrome+Edge × 6 视口/缩放，默认未要求且耗时大）；`npm run test:coverage`；`scripts/wp7-cold-cache.mjs` 实测；真实后端 P0 E2E（仓库尚无此套件）。

### 2.1 构建产物与告警（实测）

- 路由按页面动态 import（`src/router/index.ts:15-84`），`vite.config.ts:49-77` 拆分 echarts / markdown-it / axios / vue。
- `dist/assets` 主要 chunk：`echarts` 507.71 kB（gzip 169.39 kB，触发 >500 kB 警告）、`vue` 112.04 kB（43.19 kB）、`markdown-it` 103.41 kB（46.44 kB）、`AdminView` 98.14 kB（32.58 kB）、`axios` 62.72 kB（22.93 kB）、`index` 46.94 kB（17.77 kB）、`ProfileView` 41.08 kB（14.50 kB）、`JobsView` 28.20 kB（9.34 kB）、`SearchView` 24.24 kB（8.56 kB）、`ArticleView` 21.33 kB（8.20 kB）、`HomeView` 17.25 kB（6.21 kB）、`CategoryView` 13.86 kB（5.28 kB）。

### 2.2 Playwright 失败项

- `e2e/p0-auth.spec.ts:223` `[A09] redirect 安全：站内路径保留；站外/协议相对/登录页回退首页`：第一个用例 `redirect=/category?cat=project_application` 期望 pathname `/category`，实际在 10s 内保持 `/login`。
- 原始证据：`insight-web-playwright.log`；截图/error-context/trace 位于 `e2e/.artifacts/p0-auth-A-登录与会话-A09-redirect-安全：站内路径保留；站外-协议相对-登录页回退首页/`。
- 其余 114 项（含 5 个 axe a11y 用例、P0 认证/首页/检索/详情/分类/弱网/作业/收藏回归）通过。E2E 全部走 `e2e/support/mock-api.ts` 的本地拦截 mock，不触真实后端。

## 3. contract-v2 既有红基线（非本 worktree 引入）

- 行尾修正前：worktree 47/47 fixture 为 CRLF，全部哈希不符；修正为 LF 后 37/47 一致，仍有 10 个文件哈希与 `manifest.sha256` 不符。
- 这 10 个文件的 HEAD 内容与原始 `E:\insight-web\tests\fixtures\contract-v2\` 字节一致（已抽检 `expectations.json`=05e3fd15…、`error-422-details.json`=67862c22…、`search-keyword-exact.json`=84800d81…），不是 worktree 行尾或本地改动。
- `E:\news\docs\implementation-reports\wp9-contract-v2\` 权威目录与 manifest 一致（如 `expectations.json`=154deb3b…、47136 字节）；HEAD fixture 为同语义 JSON 的紧凑格式（如 `error-422-details.json` JSON 语义相等但数组排版不同），manifest 未随 HEAD 重新生成。
- 10 个不符文件（`node tests/fixtures/contract-v2/verify.mjs` 输出）：
  1. `error-422-details.json`
  2. `error-422-fastapi-detail.json`
  3. `expectations.json`
  4. `jobs-succeeded-degraded.json`
  5. `search-hybrid-truncated.json`
  6. `search-keyword-exact.json`
  7. `search-keyword-truncated.json`
  8. `search-semantic-fallback.json`
  9. `search-semantic-truncated.json`
  10. `search-semantic-updating-complement.json`
- 影响：`tests/contractV2.spec.ts:176-180` 在 manifest 有 issue 时把 `EXPECT` 置 null，导致整个 contract-v2 套件加载失败（其余 40 个单测文件 548 项通过）。未修改任何 tracked fixture/manifest。

## 4. WP5 逐项差距盘点（file:line 为 worktree 内行号）

### WP5.1 统一请求错误/401/403/429/retry-after/job 状态/auth/timeout/AbortController/trace ID/脱敏

**已实现**
- 单一 Axios 客户端：`src/api/http.ts:260-263`（实例）、`:267-272`（Bearer 注入）、`:185/:685`（默认 10s 超时）、`:241/:719/:728-749`（外部 AbortSignal 与取消错误）、`:695-698`（GET 最多重试 2 次，写请求不自动重试）、`:612-652`（429 需 Retry-After、指数退避+jitter、30s 上限）、`:310-328/:374-404/:423-515`（解析 Retry-After 头/体、错误消息优先级、details）、`:53-105`（统一 recoveryClass）、`:139-167`（HttpError）、`:654-679`（HTTP 200 业务失败解包抛错）、`:756-760`（401 广播）。
- 401 清会话：`src/App.vue:24-37` 监听 `insight:unauthorized`，校验请求 token 后 `auth.clearSession()` 并跳登录携带 redirect；`src/stores/auth.ts:209-218` 清 token/user/搜索历史；`http.ts:699-700` 防止迟到 401 踢掉新会话。
- Job 状态模型：`src/api/jobs.ts:161-239`（normalize、terminal/partial/degraded、view_state 派生）、`:282-305`（状态文案）；`src/composables/useJobPolling.ts:101-444`（单飞、退避、隐藏暂停、卸载取消、401/403/404/4xx 停止、429/503 Retry-After、30 分钟转手动）；`src/views/JobsView.vue:135-194`（resume/submit 锁与幂等 key）。
- 测试：`tests/http.spec.ts`（POST 不重试、401 广播、429/Retry-After、503 退避、403 不重试等，如 :78/:170/:194/:204/:223/:294）、`tests/contract.spec.ts:243/:481/:530/:537`、`tests/jobPolling.spec.ts:200/:218/:247/:306`、`tests/jobsView.spec.ts:170/:228`、`tests/wp7JobsRegression.spec.ts:78/:91/:145/:166`；`tests/contractV2.spec.ts:289-353` 覆盖 auto_retry/Retry-After 头优先（当前因红基线未执行）。

**部分/缺失**
- **无 trace ID**：全 `src/` 未发现 `X-Request-ID`/`traceId`/request correlation id（仅 `safeMessage.ts` 正则含 traceback）；错误对象/UI/日志无 trace 标识（WP5.1 明确要求）。
- **脱敏未统一**：`userSafeMessage`（`src/utils/safeMessage.ts:1-11`）仅在 `JobsView.vue:39-40,52,71-76,263,267` 使用；Home/Search/Article/Profile/Admin/Category 直接展示 `error.message`（`HomeView.vue:127-130`、`SearchView.vue:775-785`、`ProfileView.vue:160-166`、`AdminView.vue:75-77`、`CategoryView.vue:427-430`）。虽然 `http.ts` 对网络错误有安全兜底，但后端返回的任意 `msg` 会原样进入页面，未在客户端统一过滤。
- **429 Retry-After 仅作业轮询遵循**：视图层无 `retryAfterSeconds` 消费（grep `src/views` 0 命中）；`AppNav.vue:122-125` 通知固定 60s 定时轮询，`notifications.ts:37-46` 重试 0，不按 Retry-After 调整；Home 5 分钟自动刷新（`HomeView.vue:104-106,311-314`）也不会因 429 暂停/退避。

### WP5.2 统一异步状态、分区并行/保留旧数据/独立重试/取消/latest-wins/GET single-flight/mutation 幂等或锁

**已实现**
- 统一状态模型 `src/utils/pageState.ts:3-27`（initialLoading/refreshing/loaded/empty/partial/error/权限态）。
- **Home**：四块独立 BlockState/AbortController/seq/单飞（`HomeView.vue:62-102,136-209,211-297`），并行加载（`:299-305`），刷新失败保留旧数据并标 stale/partial（`:161-185,563-566,588-591`），独立重试按钮（`:555-566,588-600,641-740`），卸载中止并清理定时器（`:316-329`）；测试 `tests/homeView.spec.ts:283/:318`、`tests/wp7HomeRegression.spec.ts:226/:324/:338`、E2E C06/C09/C10/H1/H2。
- **Search**：检索/浏览统一页状态 `SearchView.vue:349-357`，请求取消+latest 守卫（`:97-100,665-795`），词表请求独立 controller（`:1062-1084`），路由变化重放/卸载取消（`:1046-1058`）；测试 `tests/searchView.spec.ts:474/:521/:594/:672`、`tests/wp7SearchContract.spec.ts`、E2E E 系列/S1/S2。
- **Article**：主详情保留同 id 旧内容并标 partial（`ArticleView.vue:355-364,700-703`），详情/相关/清单/生成均独立 controller 与 requestId（`:200-203,459-481,541-574,612-709`），卸载中止（`:723-738`）；测试 `tests/articleView.spec.ts:628/:675/:727/:765/:790`、`tests/wp7ArticleRegression.spec.ts:114/:217`、E2E A1/A2/A3/H2。
- **Jobs**：单一作业页状态派生（`JobsView.vue:372-414`），轮询状态机单飞/取消/退避/隐藏暂停；测试 `tests/jobPolling.spec.ts`、`tests/wp9JobsView.spec.ts`、`tests/wp7JobsRegression.spec.ts`、E2E G11a/G11b/G12/J1。
- **Profile 收藏/历史**：独立 controller/requestId/loading/stale/页回退（`ProfileView.vue:120-309`），刷新失败保留旧列表并标 stale（`:243-247,298-302`），翻页清 selection（`:311-328`），列表加载后校正 selection/页码（`:210-231,272-278`）；测试 `tests/profileView.spec.ts:183`、`tests/wp7ProfileRegression.spec.ts:128/:339/:402/:441/:472/:487`。
- **补丁/幂等**：收藏批删幂等 key/同 key 重放/分块/失败项重试（`ProfileView.vue:452-731`、`src/api/account.ts:288-390`、`tests/wp9ProfileBatch.spec.ts`、`tests/wp7ProfileRegression.spec.ts:164/:237/:517`、E2E P1/P2/P4/P5）；任务提交/恢复按钮锁与幂等 key（`JobsView.vue:135-194`、`jobs.ts:379-415`）；登录提交锁（`LoginView.vue:270`）。
- **GET single-flight**：仅 `listSources` / `listIndustries` 使用 `createSharedRequest`（`src/api/sources.ts:33-65`、`src/api/industries.ts:22-47`、`src/api/sharedRequest.ts:39-141`），测试 `tests/sharedRequest.spec.ts:21-126`、`tests/sources.spec.ts:51-146`、`tests/industries.spec.ts:54-118`。

**部分/缺失**
- **Search 刷新失败丢旧数据**：同 scope 刷新时标 `refreshing` 保留旧结果，但 catch 分支清空 `payload/browseItems/browseTotal`（`SearchView.vue:775-791`），与 WP5.2「已显示数据 refresh 时保留旧内容」不一致；`tests/searchView.spec.ts:521` 目前断言「清空旧卡片」。
- **Search 词表区块无独立重试**：tags/sources/industries 失败静默（`SearchView.vue:1068-1084`），无每块错误/重试入口。
- **Category 状态与权限映射缺失**：虽有 controller/latest-wins（`CategoryView.vue:93-94,375-434`），但没有 `data-state`/PageState，catch 仅普通错误（`:427-430`），未按 401/403 映射重登录/无权限；错误时模板用 `v-else-if="error"` 替换列表（`:778-784`），不保留旧数据；sources/industries 失败无独立重试（`:552-573`，模板仅展示部分错误提示）。
- **Admin 区块状态不统一**：仅按 tab loading/error + requestId 防迟到（`AdminView.vue:56-64,92-120,229-243,365-389,495-518`），无 `data-state`、无 AbortController 取消在途、无错误重试按钮（模板 `:604-620` 只展示 alert）；删除/启停/改角色/重置密码无按钮锁或幂等 key（`removeSite:316-326`、`toggleSite:328-336`、`patchUser:451-463`、`resetPassword:465-477`），仅弹窗确认，操作可重复触发；新增站点/账号有锁（`:274,413`、模板 `:931,:972`）。
- **Profile 列表加载无重试按钮**：收藏/历史 error alert 无重新加载按钮（`ProfileView.vue:963-1013,1119-1168`，grep 重试只命中失败项重试）；设置首次加载失败也无按钮（`:807-827`），需切 tab 重进。
- **Article 次要区块无独立重试**：相关推荐/标签词表/清单失败仅 `markPartial`，无单块重试入口（`ArticleView.vue:459-481,656-689`；模板 `:789` 只能整页重新加载，`:890/:900` 仅清单生成）；测试未覆盖单块重试。
- **GET single-flight 不完整**：`listTags` 只有模块级缓存无在飞合并（`tags.ts:21-35`）；`listCategories/categoryStats` 无合并；只对 sources/industries 做了共享请求。

### WP5.3 服务端确认后更新、批量成功 N/失败 M/单项重试、删除页码与 selection、401 清 session、403、429 retry-after

**已实现**
- 收藏操作服务端确认：详情页收藏成功后翻转，取消必须 `removed===true`（`ArticleView.vue:422-450`；测试 `articleView.spec.ts:765`、`wp7ArticleRegression.spec.ts:114`）。
- 批删结果：`removed===true` 才计删除；展示实际删除/未删除/成功/未变更/失败汇总（`ProfileView.vue:543-615`），失败项单项/批量重试（`:717-731,1040-1066`），成功/失败计数测试 `wp9ProfileBatch.spec.ts`、`profileView.spec.ts:183`、E2E P1；同 key 同 body 重放（`:476-545`）。
- 删除后页码/selection 校正、页空回退/重取（`ProfileView.vue:210-231,311-328,706-713`）；401 全局清 session+跳登录（`App.vue:24-37`、`http.ts:756-760`）；401/403 结构化态覆盖 Home/Search/Article/Profile/Jobs（`pageState.ts:8-23`），403 文案引导联系管理员；`useJobPolling.ts:247-276` 对 401/403 停止轮询且不开放无效刷新。
- 429/Retry-After：作业轮询按服务端等待并上限 60s（`useJobPolling.ts:283-295,341-345`），HTTP 自动重试只对带 Retry-After 的 GET 429 生效（`http.ts:622-625`），测试 `jobPolling.spec.ts:200`、`http.spec.ts:194-234`。

**部分/缺失**
- **通知点击乐观已读**违反「仅在服务端确认后更新」：`AppNav.vue:147-160` 先本地扣未读并置已读再 fire-and-forget `markNotificationRead`，失败静默；E2E `p0-shell.spec.ts:133` B07 还断言了该乐观行为。
- **非作业页面 429 无 retry-after 处理**：见 WP5.1；通知固定 60s 轮询无 Retry-After 退避。
- **Admin 写操作无锁/无幂等**：见 WP5.2（并发重复点击/超时重试可能重复提交）。
- **Category 无 403 权限态**：见 WP5.2。
- **Profile 列表/Article 次要块失败重试缺失**：见 WP5.2。
- **contract-v2 批删/错误 fixture 测试未执行**：`tests/contractV2.spec.ts` 因 manifest 红基线加载失败；批删行为主要由 `wp9ProfileBatch` 等替代覆盖。

### WP5.4 chunk/慢图/虚拟化/debounce 与 IME/缓存 auth namespace

**已实现**
- 路由级拆包：所有页面动态 import（`src/router/index.ts:15-84`）；Vite 手动拆 echarts/markdown-it/axios/vue（`vite.config.ts:49-77`）；构建产物见 §2.1。
- IME：`src/utils/ime.ts:11-13` + `SearchView.vue:482-486`（Enter 确认候选不提交），`AppNav.vue` 全局搜索同样使用；测试 `tests/ime.spec.ts`、`searchView.spec.ts`（IME 行为）、E2E E04/E05、B04。
- 快速变更/清空：Search 显式提交前 abort 旧请求 + latest 守卫（`SearchView.vue:665-679,1048-1053`）；清除关键词清 high 等有测试（`tests/searchView.spec.ts` S16/S17、E2E E04）。
- 搜索历史按用户 id 命名空间隔离，登录/登出/401 清理（`src/utils/storageKeys.ts:26-40`、`SearchView.vue:124-135`、`stores/auth.ts:209-218`；测试 `auth.spec.ts:272`、E2E A14/E07）。
- 通知在切换用户时清空并作废旧请求（`AppNav.vue:131-145`）。

**部分/缺失**
- **慢图未处理**：`src/` 无 `<img>` 标签，也无 `loading="lazy"`/`decoding="async"`；详情正文由 `v-html` 渲染后端 `body_html`（`ArticleView.vue:210-215,984-985`），后端 HTML 内图片未前端补懒加载/尺寸占位；仅有登录页 CSS background-image（`LoginView.vue:355`）。
- **虚拟化未实现**：无虚拟列表代码；当前使用分页（Search `pageSize` 10/20/50、Profile 20、Admin 10/20、Category 分页），但没有 profiler 证据/长列表滚动内存基线，WP5.4 要求的启用条件评估未做。
- **debounce 未实现**：当前无输入即搜；检索仅显式 submit（`SearchView.vue:879-893`），suggestions 是本地 computed（`:434-447`），不需要请求 debounce；若要求「输入 debounce 自动检索」，该项缺失。显式提交、IME、清空、快速变更均已覆盖。
- **缓存 auth namespace/失效不完整**：模块级 `sources/industries/tags` 缓存不随登录/登出/切换用户清空（`sources.ts:33-72`、`industries.ts:22-54`、`tags.ts:21-35`），`reset*Cache` 仅测试/手动刷新调用；数据为公共词表/统计，不含用户私有数据，但不满足「缓存需保持 auth namespace/失效正确」的严格定义。

### WP5.5 Web Vitals、a11y 与真实后端 E2E

**已实现/现状**
- 性能脚本仅 `scripts/wp7-cold-cache.mjs`：本地静态服务器+gzip 6、mock API、单页 `/login` 默认 1 次（可 `--runs`），采集 FCP、DOMContentLoaded/Load、资源传输/解码字节、long tasks、app mount（`:4-5,89-192`）；使用系统 Chrome。
- a11y：`e2e/wp7-a11y.spec.ts:40-260` 用 `@axe-core/playwright` 扫描 profile/home/jobs/article/search 新增状态；`e2e/matrix.matrix.ts:216-245` 有全路由 axe（WCAG 2.0/2.1 A/AA）；另有键盘/焦点测试（A2 清单弹窗焦点陷阱、B10 铃铛 aria、E05 等）。本次 `npx playwright test` 包含 wp7-a11y 5 项并全部通过（仅 A09 失败）。
- 仓库有 7 张页面截图（`screenshots/`），无已提交的 Web Vitals 结果 JSON/报告。

**缺失/未测**
- **Web Vitals 不完整**：无 LCP、INP、CLS 测量；无 route transition 耗时、无列表滚动内存；脚本默认仅 1 次非 median；无 desktop/mobile/125–150% zoom 的性能矩阵（`playwright.matrix.config.ts:26-71` 是功能/截图矩阵，非 Web Vitals）；无机器可读基线结果。该项本次**未测**（未运行 `scripts/wp7-cold-cache.mjs`，未改范围）。
- **无隔离真实后端 P0 E2E**：所有 E2E 通过 `e2e/support/mock-api.ts` 拦截 `/api/**`，`e2e/support/test.ts` 还断言无非应用外部请求；grep 仅注释提到真实后端（`wp7-regression.spec.ts:52`），无真实后端基址/启动/DB/假 LLM 的 E2E 配置或用例。WP5 要求的登录、列表、搜索、详情、收藏、job、权限真实隔离后端联调 **缺失**。
- 矩阵套件（Chrome+Edge × 6 视口/缩放）本次未运行；P0/P1 回归结论仅覆盖默认 Chrome 1440×900 与 mock 数据。

## 5. 建议的最小改动与风险

1. **P0 红基线先行（不改业务实现）**：由契约 owner 重新生成或统一 `tests/fixtures/contract-v2` 与 `manifest.sha256`（当前 HEAD 紧凑格式与权威目录 pretty 格式语义等价），恢复 `contractV2.spec.ts` 整套执行；A09 redirect 失败需先看 trace 判断产品缺陷或测试竞态。风险：强改 fixture 掩盖真实契约漂移；须由 A 确认权威源。
2. **客户端 trace ID + 统一脱敏**（F）：`src/api/http.ts` 为每次请求生成/透传 `X-Request-ID`，纳入 `HttpError` 并在错误展示/日志中带脱敏 ID（不记录 token/body/正文）；把 `userSafeMessage` 应用到统一错误解析或各页面错误展示。风险：后端 CORS/日志字段不识别自定义头；须与 A 冻结头名/响应回显约定。
3. **视图状态补洞**（F）：Search 刷新失败保留旧数据改 stale/partial（需同步变更 `searchView.spec.ts:521` 期望）；Category 增加 `data-state` + 401/403 结构化映射 + 刷新保留旧数据/独立 meta 重试；Profile 收藏/历史加载失败加重试按钮；Article related/tags/checklist 增加区块级重试；Admin 每 tab 加 retry、AbortController、写操作 in-flight 锁。风险：改变现有测试断言与 UI 文案，需同步 WP7/E2E。
4. **429/Retry-After 与通知确认语义**（F）：抽统一退避/倒计时工具或在各轮询/自动刷新点读取 `retryAfterSeconds`，通知轮询按 Retry-After 重排定时器；点通知改服务端确认后更新（或显式 pending 并可对账），同步改 E2E B07。风险：改变轮询时序与用户可见行为，需更新定时器测试。
5. **缓存 auth 边界与 single-flight**（F）：登出/切换用户时清空 sources/industries/tags 缓存或按 auth scope 键控；`listTags` 接 `createSharedRequest`。风险：清缓存引发切页重取，需保持登录后首屏缓存命中。
6. **Web Vitals 与真实后端 E2E**（H 主导测量，F 提供隔离配置）：扩展性能脚本覆盖 LCP/INP/CLS、route transition、长任务、列表滚动内存，3 次冷启动取中位数，输出 JSON；新增显式 opt-in 的真实后端 E2E（隔离 DB+假 LLM+脱敏用户，不连生产），默认仍跑 mock 套件。风险：新增依赖/环境成本，真实后端测试若误连生产将是严重事故，必须硬门控 URL/环境变量。

## 6. 建议任务拆分与 ownership（文件不重叠）

| 任务 | 内容 | Ownership | 写范围 | 验收 |
|---|---|---|---|---|
| T-Web-1 | 契约红基线（manifest/fixture 对齐 + A09 调查） | Lead/A + F 复核 | `tests/fixtures/contract-v2/**`（仅 A 授权）、`e2e/p0-auth.spec.ts`（F） | `npx vitest run tests/contractV2.spec.ts` 全通过；A09 通过或确认产品缺陷 |
| T-Web-2 | API 客户端 trace ID/统一脱敏/429 工具 | F1 | `src/api/http.ts`、`src/utils/safeMessage.ts`、`tests/http.spec.ts` | 新增 trace 头/错误脱敏/429 单测 |
| T-Web-3 | 页面状态与重试补洞 | F2 | `src/views/{Search,Category,Admin,Profile,Article}View.vue`、`src/components/AppNav.vue` 及对应 tests | 各页 unified state、保留旧数据、独立重试、E2E 回归 |
| T-Web-4 | 缓存命名空间与 single-flight | F3 或 F1 | `src/api/{sources,industries,tags}.ts`、`src/stores/auth.ts`、tests | 切换用户/登出后缓存失效与共享请求单测 |
| T-Web-5 | Web Vitals 与真实后端 E2E harness | H（测量）+ F（集成配置） | `scripts/`、`e2e/` 新文件、性能报告（不改业务实现） | 3 次冷启动 P50/原始 JSON、LCP/INP/CLS、axe、真实隔离后端 P0 E2E |
| T-Web-6 | 独立审查 | I（非作者） | 只读 diff/日志 | 对 T-Web-2/3/4 PASS/CHANGES_REQUIRED |

## 7. 证据文件索引（均位于 `E:\news\.local\fast-release-2027-01-01\wp0\`）

- `insight-web-npm-ci.log` / `insight-web-npm-ci.meta.txt`
- `insight-web-gates.meta.txt`（全部命令 exit/耗时，含修正前后）
- `insight-web-test.log`（LF 后 Vitest）、`insight-web-test-crlf-fixed.log`（CRLF 时）
- `insight-web-typecheck.log`、`insight-web-eslint.log`、`insight-web-stylelint.log`、`insight-web-build.log`
- `insight-web-playwright.log`；worktree `e2e/.artifacts/results.json`、失败截图/trace
- `E:\news\.local\fast-release-2027-01-01\wp0\web-baseline.md`（本报告）
