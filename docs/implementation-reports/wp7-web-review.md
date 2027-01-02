# WP7 Web 独立审查报告

- 审查日期：2026-12-31（Asia/Shanghai）
- 审查人：reviewer-wp7（独立审查子代理，fresh context）
- Timeline：tree=tree-3415291689184691；共享任务：task-14（Subject：WP7 Web 独立审查）
- 被审仓库：`E:/insight-web`；HEAD `397533e81b5e81cf504fbafe41635130d4744753`，分支 `fix/nginx-api-key-passthrough`（工作区既有未提交改动保持不动）
- 结论：**FAIL**（核心实现与自动化门禁整体质量较高，但存在 4 项 Must：统一状态模型/权限态未完整落地、首页公告块首次失败无独立重试、收藏取消与列表加载竞态会重复扣减总数、Profile 在已加载数据后遇 401/403 仍显示并可操作旧列表。修复并复验后可转 PASS）

## 1. 审查范围与方法

- 阅读：`E:/news/docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（WP7 与 §4）、`system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`、`wp7-web-implementation-report.md`。
- 核查源码/配置：`src/views/{ProfileView,HomeView,JobsView,SearchView,ArticleView}.vue`、`src/composables/useJobPolling.ts`、`src/api/{account,article,articles,category,dashboard,jobs,search,sharedRequest,http}.ts`、`src/utils/concurrency.ts`、`src/styles/{tokens,element}.css`、`vite.config.ts`、`eslint.config.js`、`playwright*.config.ts`、`scripts/wp7-cold-cache.mjs`。
- 核查测试与证据：新增 6 个 Vitest spec、`e2e/wp7-{regression,a11y,states}.spec.ts`、`tests/fixtures/wp7/*`、既有 `tests/jobPolling.spec.ts` 等；核对 `.local/wp7/*` 与 `e2e/evidence/wp7-states/*`。
- 独立门禁：清大小写代理变量（实际移除 `HTTP_PROXY/HTTPS_PROXY/no_proxy`）；只读 ESLint；**未运行**带 `--fix` 的 `npm run lint`；build 写到 `%TEMP%` 不覆盖 `dist`；未连接生产、未启动访问生产端口的服务、未改业务代码/测试/其他报告、未 commit/push。

## 2. 逐项验收表

| WP7 验收项 | 结果 | 证据/说明 |
|---|---|---|
| 收藏/历史加载 requestId + abort、迟丢响应 | 通过 | `ProfileView.vue:161-216,218-270` 每次加载 abort 旧请求并递增序号；单测 `wp7ProfileRegression` 分页/卸载中止通过；E2E 通过 |
| 单条按钮 pending 去重 | 通过 | `ProfileView.vue:333-355,458-461,812-821`；单测重复点击只请求 1 次 |
| 批量取消有限并发 | 部分通过 | 单个批量调用内 `mapWithConcurrency(...,4)` 生效（`ProfileView.vue:70,387-407`，单测峰值=4）；但单条按钮与批量操作可各自成池，见 Should-2 |
| 批量部分失败汇总与失败项重试 | 通过 | `ProfileView.vue:413-455,774-795`；单测/E2E WP7-P1 断言成功 1/失败 2 与单条重试；失败列表仅限当前页，见 Should-8 |
| `removed=false` 不扣总数、不移除 | 通过（有兼容分支） | Profile `ProfileView.vue:394-401,415-437`；Article `ArticleView.vue:388-401`；E2E WP7-P1/A1、单测通过。旧体兼容 `{}` 视为已移除，见 Should-3 |
| 删除末页后回退有效页 | 通过 | `ProfileView.vue:176-182,450-455`；单测与 E2E WP7-P2 验证 offset 回退/第 1/1 页；列表请求与写操作竞态见 Must-3 |
| 全选范围写明当前页/所有页 | 通过 | `ProfileView.vue:748-751` 文案明确「全选当前页（本页 N 条 / 共 M 条，不会选择其它页）」；单测/E2E 断言 |
| 清空历史二次确认、失败保留数据 | 通过 | `ProfileView.vue:473-497,889-905`；单测与 E2E WP7-P3 通过 |
| Profile 加载失败保留旧数据并标 stale | 通过（网络错误） | `ProfileView.vue:193-215,259-269,712-720`；单测与 E2E 验证「更新失败，显示上次结果」与 page 回退。401/403 场景见 Must-4 |
| 作业 401/403 停止轮询且刷新禁用 | 通过 | `useJobPolling.ts:246-268`、`JobsView.vue:126-140,431-435`；单测 401/403/400-422 与 E2E WP7-J1（403/400）通过；401 在完整 App 由全局 `insight:unauthorized` 处理，报告已如实披露 |
| 仅网络/可重试开放刷新 | 通过 | `useJobPolling.ts:359-397`、`JobsView.vue:126-140`；单测网络失败转 manual 后刷新可用、成功后恢复轮询；E2E 通过 |
| 停止轮询不伪造 cancelled | 通过 | `useJobPolling.ts:228-240` 仅切 manual/user，不改 job.status；单测与 E2E 断言无「已取消」且状态仍运行中 |
| paused/circuit/budget/partial/degraded 下一步 | 通过 | `JobsView.vue:156-191` 与模板 `jobs__next`；单测/E2E/axe 通过 |
| 搜索保留 AbortController/requestId/loadedCount/total/truncated | 通过 | `SearchView.vue:90-93,591-699,220-228,264-295`；既有 29 条 + 新契约测试通过 |
| 搜索截断/total 下界语义 | 通过（mock 契约） | `SearchView.vue:264-295,297-347`；keyword/semantic/hybrid 截断与回退 fixture 测试通过；`truncated` 说明与后端 `db.py/search_semantic.py` 下界语义一致；真实后端联调未做 |
| 搜索 IME/提交/清空/返回/筛选/分页回归 | 通过 | `SearchView.vue:406-452,781-939`；`searchView.spec.ts` + `wp7SearchContract` + 全量 E2E 通过 |
| 详情详情请求取消/序号保护、长正文/空字段/按需清单 | 通过 | `ArticleView.vue:557-655,330-366,481-528,753-819`；既有 `articleView.spec` 36 条 + 新回归通过；E2E WP7-A1/A2 通过 |
| 详情收藏失败恢复/removed=false | 通过 | `ArticleView.vue:377-409`；单测与 E2E A1 验证失败不翻转、removed=false 不翻转且提示 |
| 窄屏 TOC/高亮/滚动跟随 | 通过 | `ArticleView.vue:205-286,838-855` + 样式；单测与 E2E A1 验证 390px 无横向溢出、目录可横向滚动、点击/滚动高亮与 aria-current |
| 清单弹窗焦点陷阱/Esc/归还焦点 | 通过 | `ArticleView.vue:443-467,887-936`；单测属性断言 + E2E A2 实测 Tab 6 次焦点留在弹窗、Esc 关闭且焦点回到触发按钮 |
| 首页分块加载/局部骨架/独立重试/保留旧数据 | 部分通过 | `HomeView.vue:56-108,119-161,163-277,430-636`；分段加载、局部骨架、推荐/待办/分布局部重试、stale 保留均通过单测/E2E H1；公告块首次失败无独立重试（Must-2） |
| 状态模型七态（initialLoading/refreshing/loaded/empty/partial/error/forbidden） | 不通过 | Profile 七态完整（`ProfileView.vue:51-58,112-131`）；Home 缺 forbidden（`HomeView.vue:56-57`）；Article 仅三态（`ArticleView.vue:326-328`）；Search 缺 refreshing 且权限态靠文案正则（`SearchView.vue:284-295`）；Jobs 用业务状态（`JobsView.vue:193-207`），详见 Must-1/Should-1 |
| 语义元素/aria-live/aria-pressed/aria-current/aria-busy | 通过 | 各页面状态属性与单测；axe 5 个新增状态 0 violations；E2E 全量通过 |
| axe WCAG 2.0/2.1 A+AA | 通过 | `e2e/wp7-a11y.spec.ts` 5 条 + 既有矩阵 axe 在本次全量默认套件中通过；未重跑 matrix 配置 |
| desktop/mobile/wide/125%-150% zoom 状态截图 | 证据存在；未复跑 | `e2e/evidence/wp7-states` 8 目录 ×10 PNG + `runtime.json`，共 80 PNG；本次未执行 states spec（报告已说明仅 1920 单元在 500ms 改动后复跑） |
| token 一致性/stylelint 修复 | 通过（有报告口径偏差） | `npm run lint:style` exit 0、0 errors；未运行 `--fix`；`tokens.css` 相对 HEAD 还含主色/功能色/中性色对比度调整，报告仅描述 stylelint 两处，需澄清是否前序工作区已有（见 §6） |
| 拆包与冷缓存测量可复现 | 通过 | 临时目录重建 78 文件与现有 dist 哈希完全一致；冷缓存脚本独立重跑登录 173KB/首页 181KB，与 `cold-final-*.json` 一致；基线 262/273KB 由 `cold-baseline-*.json` 记录（旧 dist 未保留） |
| Vitest/typecheck/ESLint/stylelint/build | 通过 | 见 §4；495 tests、typecheck/ESLint/stylelint exit 0、build exit 0 |
| Playwright 回归 + axe | 通过 | WP7 13 passed（24.1s）；默认全量 110 passed（2.2m） |
| 真实隔离后端契约 E2E | 未验证 | 报告 §9.1 已如实列为未做；本轮仅 mock 契约 E2E，不触真实服务 |

## 3. Must 问题（需修复/关闭后签核）

### Must-1 统一状态模型与权限态映射未按验收口径完整实现
- 位置：`src/views/HomeView.vue:56-57,96-116,430`；`src/views/ArticleView.vue:326-328,676-680`；`src/views/SearchView.vue:284-295,1218-1224`。
- 证据：
  - Home `PageState` 仅 `initialLoading|refreshing|loaded|empty|partial|error`，无 `forbidden` 状态；401/403 只映射为错误文案（`describeBlockError`），无独立权限态/重新登录入口。
  - Article `articleState` 只有 `initialLoading|error|loaded`（无 empty/partial/refreshing/forbidden）；403 只显示「公告加载失败」与「重新加载」，无权限态与登录引导。
  - Search `SearchState` 无 `refreshing`；`loading` 恒返回 `initialLoading`；权限态用错误文案正则 `/无权限|登录.*失效|重新登录/` 推断，而不是 `HttpError.status`。当前后端 403 文案为「不允许跨站请求」「请先修改初始密码」「需要管理员权限」「需要服务级 API Key」（`E:/news-insight/app/main.py:578,619,715,742`），均不匹配该正则，会落入 `error` 而非 `forbidden`；且错误态模板无「重新登录」按钮。
- 影响：违反交接计划 WP7「每个 page model 明确 initialLoading / refreshing / loaded / empty / partial / error / forbidden」及「权限失效引导登录」；401/403 状态机在 Home/Article/Search 不可靠。
- 建议：统一用 `HttpError.status`（401/403）映射 `forbidden`，不要依赖本地化文案；Home/Article/Search 补齐 `forbidden` 状态与重新登录/联系管理员入口；评估 Search 是否需要 `refreshing`（若要保留旧结果则补，若明确清空旧结果则在契约/文档中记录豁免），并为 Search 401/403 增加状态测试。

### Must-2 首页公告块首次加载失败没有独立重试，只能全量刷新或等 5 分钟
- 位置：`src/views/HomeView.vue:96-104,140-161,255-257,430,445-447,458-461`。
- 证据：公告块的局部重试/局部错误 UI 只在 `articlesBlock.stale` 为真时渲染（`v-if="articlesBlock.stale"`，模板 458-461）。而 `stale` 只在 `block.loaded` 为真时置位（`finishBlock` 140-151），即首屏公告请求失败时 `stale=false`、`loaded=false`、`error` 非空：卡片仅显示「—」（445-447），顶部只有一个无操作的错误 alert（430）；没有 `articlesBlock.error && !articlesBlock.loaded` 的 EmptyState/「重试公告」按钮。用户只能点「刷新数据」触发 `loadAll(true)`（重发公告+分类+统计+推荐+待办全部接口，255-257,248-253），或等待 5 分钟自动刷新。
- 影响：直接违反「卡片独立重试不重跑全部 API」；核心公告块在冷启动失败时没有局部恢复路径；同期推荐/待办/分类分布均有错误态重试，行为不一致。
- 建议：为公告块增加 `error && !loaded` 的局部错误态与 `重试公告`（调用 `loadArticles(true)`，不触碰其他块），保留现有 stale 重试；补单测断言仅 `listArticles` 被重发。

### Must-3 收藏取消与列表加载竞态会重复扣减总数（服务端 total 与前端不一致）
- 位置：`src/views/ProfileView.vue:161-192,272-278,373-455`（关键：`435` 本地扣减、`184-185` 用列表响应覆盖 total、`177-182` 空页回退重取）。
- 证据/复现：在第 1 页点击某条「取消收藏」发出 DELETE 后，未等响应就切到第 2 页（`changeFavoritesPage` 立即 `loadFavorites`）。若 DELETE 先于第 2 页 GET 在服务端完成，GET 返回的 `meta.total` 已是 N-1（并可能触发空页回退到第 1 页、再次写入 N-1）；随后 DELETE 响应到达，`removeFavorites` 仍按 `removedIds.length` 把 `favoritesTotal` 再减 1，得到 N-2，与服务端不一致。若顺序相反则结果正确——典型的迟到写响应覆盖新列表事实。现有单测/E2E 只覆盖无并发分页的删除与删除后重取，未覆盖该时序。
- 影响：收藏总数、分页页数/徽标与后端不一致（计划 §5 明确将「用户收藏总数与后端不一致」列为停止扩大灰度条件）；违背「操作结果以服务端最终事实为准」。
- 建议：协调写操作与列表加载（例如记录列表代次/请求序号，若在删除发出后有新列表请求开始或已完成，则不应用本地扣减/过滤，改为按当前页重取服务端事实；或在批量/单条删除期间禁止翻页并完成后重取当前有效页）；增加「DELETE 响应晚于新页 GET 返回」的竞态单测与 E2E。

### Must-4 已加载收藏/历史后遇到 401/403，旧列表与操作按钮仍显示且可操作
- 位置：`src/views/ProfileView.vue:197-209,251-263,712-737,748-823,854-935`。
- 证据：当已有数据（`favoritesLoaded=true`）时切页/改页大小触发请求返回 401/403，`favoritesForbidden` 置位（197-201），`favoritesState` 变为 `forbidden`（113），但 `favorites.value` 未清空/隐藏；模板 748-772 的工具栏、797-823 的列表与「取消收藏」按钮只受 `favorites.length` 控制，仍照常渲染且按钮未禁用；历史页同理（889-917 清空历史/链接仍可见）。现有 401/403 单测只覆盖首屏空数据（`wp7ProfileRegression.spec.ts:287-298`），此时工具栏因无数据本就不存在，未覆盖「有旧数据后再 403」。
- 影响：页面处于 `forbidden` 状态却仍可对旧数据发起删除/清空请求，状态与可操作能力自相矛盾；属于独立审查重点「失败后旧数据仍可操作」的遗漏路径。
- 建议：在 `favoritesState/historyState === 'forbidden'` 时隐藏或只读展示旧列表并禁用所有写操作/分页/清空入口（仅保留权限提示与重新登录/联系管理员）；补「先成功加载，再翻页 403」单测，断言旧列表不可操作。

## 4. Should 问题（建议改进，不单独阻塞签核）

1. **JobsView `data-state` 未使用统一页面状态命名**：`JobsView.vue:193-207` 输出 `running/succeeded/partial/degraded/unauthorized/forbidden/rejected/not-found/manual/paused` 等业务/错误值，而非七态模型；对作业页有一定语义合理性，但若验收要求统一 `data-state` 模型，应补充映射或文档豁免（`refreshing` 目前只以 `jobs__note` 文字体现）。
2. **Profile 删除写操作没有全局并发上限**：`ProfileView.vue:373-411,458-461` 的 4 并发只作用于单次 `removeFavorites` 调用；`removeOne` 每次单独调用（`isBatch=false`），快速点击多个不同条目的单条按钮可形成 N 个并发 DELETE；批量进行中（`favoriteRemoving=true`）仅禁用批量按钮/重试按钮，未禁用其他单条按钮，可能与批量池叠加超过 4。建议共享一个删除队列/信号量，或写操作期间统一禁用其他删除入口，并加单条并发峰值测试。
3. **`removeFavorite` 空响应兼容把「未知」当「已移除」**：`src/api/account.ts:76-81` 返回 `res?.data ?? {}`；`ProfileView.vue:394-401` 与 `ArticleView.vue:388-399` 仅在显式 `removed===false` 时视为未移除。当前后端固定返回 `removed`（`E:/news-insight/app/main.py:1029-1036`），风险较低；但若代理/旧后端丢 body，会乐观扣总数/翻转收藏，违背「以服务端最终事实为准」。建议仅在 `removed===true` 时确认成功，其余情况保持原状态并提示/重取。
4. **Search 权限态与登录引导不完整**（与 Must-1 同源）：`SearchView.vue:288-290` 依赖文案正则，`1218-1224` 错误态仅「重试」；建议按 HTTP status 判定并增加重新登录入口。
5. **Home 空态/提示细节**：`HomeView.vue:465,595` 的待办/分类分布区块在 `loaded && empty` 时整体不渲染（DOM 中无空态/`data-state`）；`HomeView.vue:430` 顶部汇总错误与各块 stale 提示/重试同时出现，存在重复提示噪音。建议补充轻量空态并限制重复告警层级。
6. **`useJobPolling.refreshNow` 在 `stop('user')` 后无效**：`useJobPolling.ts:233-240,359-397` 中 `stop()` 置 `phase='stopped'`，而 `refreshNow()` 对 `stopped` 仅处理 blocked reasons，`phase` 未被改回 `polling`，末尾 `poll()` 因 `phase!=='polling'` 直接返回；JobsView 使用的是 `stopPolling()`（转 manual）所以用户路径正常，但导出 API 存在该边界。建议 `stopped`+允许原因时同步回到 `polling` 或限制 `stop()` 用法并测试。
7. **Article TOC 定时器清理不完整**：`ArticleView.vue:181-182,269-282,641-655` 中 `tocScrollLockTimer` 在卸载/切文章时未 clear/重置；虽到期回调会因 `bodyRef=null` 安全返回，但切换文章后 500ms 内高亮锁仍可能残留。建议在 `load()`/`onBeforeUnmount` 清理并重置 `tocScrollLock`。
8. **Profile 失败项会随分页被清空但结果文案保留**：`ProfileView.vue:190-192` 成功后只保留当前可见页的 `failedFavoriteOps`，失败项列表消失，而 `favoriteActionMessage` 仍可能显示「成功 X / 失败 Y」；重试入口也只针对当前页可见项。建议翻页时同步清理/说明失败记录或集中保留失败项。
9. **测试覆盖缺口**：`tests/wp7ProfileRegression.spec.ts` 未覆盖「有旧数据后 401/403」「删除与翻页并发」；`tests/wp7HomeRegression.spec.ts` 未覆盖「公告块首次失败可局部重试」；`tests/wp7SearchContract.spec.ts` 未覆盖 401/403 权限态；E2E WP7 同样未覆盖上述路径。本次独立运行均通过，但上述 Must 正位于这些未覆盖分支。
10. **`element.css` 缩进不一致**：`src/styles/element.css:18-21` 出现 1 空格缩进（与其他声明 2 空格不一致），stylelint 未拦截；建议顺带格式化（注意勿用带 `--fix` 的 lint 覆盖其他文件）。

## 5. 实际测试命令与结果（本轮独立复跑）

环境：Windows；`E:/insight-web`；代理变量已按大小写不敏感清除（实际移除 `HTTP_PROXY`、`HTTPS_PROXY`、`no_proxy`）；日志保存于 `%TEMP%/wp7-review/`（临时目录，未写入仓库）。

| 命令 | 结果 | 证据/备注 |
|---|---|---|
| `npm.cmd run test` | **exit 0：37 files / 495 tests passed**（23.94s） | `%TEMP%/wp7-review/vitest.log`；与报告一致 |
| `npm.cmd run typecheck` | **exit 0**（约 7.5s） | `%TEMP%/wp7-review/typecheck.log` |
| `node_modules\.bin\eslint.cmd . --ext .ts,.vue`（只读，**未运行 `npm run lint`**） | **exit 0，无输出** | `%TEMP%/wp7-review/eslint.log`（0 字节） |
| `npm.cmd run lint:style`（只读，无 `--fix`） | **exit 0，0 errors / 0 warnings** | `%TEMP%/wp7-review/stylelint.log` |
| `VITE_BASE=/insight/ VITE_API_BASE_URL=/insight/api node_modules\.bin\vite.cmd build --outDir %TEMP%/wp7-review/dist --emptyOutDir` | **exit 0**；78 文件；与现有 `dist` 逐文件 SHA-256 完全一致；仅 echarts 507.71KB >500KB 警告 | 未覆盖仓库 `dist`；类型检查已由 typecheck 单独通过；`%TEMP%/wp7-review/build-temp.log`；现有 dist 78 files 与临时构建 78 files 一致 |
| `node scripts/wp7-cold-cache.mjs --dist=%TEMP%/wp7-review/dist --path=/login --runs=2` | exit 0；总传输 **173KB**（JS 155KB/解码 405KB，CSS 解码 82KB）；appMounted 220/168ms；fcp 0（未用于结论） | 与 `E:/news/.local/wp7/cold-final-login.json` 字节口径一致；`cold-baseline-login.json` 记录旧 262KB（旧 `element-plus-*.js` 184KB 可见） |
| `node scripts/wp7-cold-cache.mjs --dist=%TEMP%/wp7-review/dist --path=/ --runs=2` | exit 0；总传输 **181KB**（JS 156KB/解码 400KB，CSS 解码 92KB，38 resources）；appMounted 378/306ms；longTasks 1（147/133ms） | 与 `cold-final-home.json` 字节口径一致；`cold-baseline-home.json` 记录旧 273KB |
| `node_modules\.bin\playwright.cmd test wp7-regression wp7-a11y --reporter=line --output %TEMP%/wp7-review/pw-out` | **exit 0：13 passed（24.1s）** | `%TEMP%/wp7-review/e2e-wp7.log`；独立复跑 WP7 8 回归 + 5 axe |
| `E2E_PORT=4318 node_modules\.bin\playwright.cmd test --reporter=line --output %TEMP%/wp7-review/pw-out-full` | **exit 0：110 passed（2.2m）** | `%TEMP%/wp7-review/e2e-full.log`；含既有 P0 97 + WP7 13；未触生产（mock + 127.0.0.1） |
| 证据核对 | `e2e/evidence/wp7-states` 8 个单元目录，每目录 10 PNG + `runtime.json`，共 **80 PNG** | 未重新执行 states spec；`tests/fixtures/wp7` 3 个 fixture 存在 |

未运行：`npm run lint`（带 `--fix`，按要求禁止）、`npm run format:check`、`test:coverage`、`test:e2e:matrix`（12 投影）、`e2e/wp7-states.spec.ts`（仅核对既有产物）、真实隔离后端契约 E2E。

## 6. 报告准确性与证据核对

- 数量与门禁结论可复现：Vitest 495、Playwright 110、stylelint 0、80 PNG、冷缓存 173/181KB 均与 WP7 报告一致；`cold-baseline-*.json` 确含旧 `element-plus-*.js` 184KB，基线数据可信，但旧 dist 未保留，无法独立重跑基线构建。
- 「状态模型已实现」表述偏乐观：Profile 七态完整，Home/Article/Search/Jobs 未按七态完整落地（Must-1/Should-1）；报告 §3.1 将 Home/Article/Jobs/Search 的 `data-state` 一并列为已验证，未区分覆盖差异。
- `tokens.css` 报告称「仅修复 stylelint：注释空行与 #666666→#666」，但工作区相对 HEAD 的 diff 还包含 `--color-primary/success/warning/error/text-muted/text-disabled` 等对比度调整（`src/styles/tokens.css:19-46` 一带）。若这些为 WP7 之前已有 dirty 改动，应在报告中注明基线；若是 WP7 新增，应补入变更与视觉影响说明（当前 axe 与 E2E 通过，未发现功能回归）。
- `element.css` 报告只列 hover 对比度修复，但工作区 diff 还包含 `--el-color-info` 映射及 3 处缩进变化（`src/styles/element.css:18-21`）；同样建议说明来源。
- 报告已如实披露：真实隔离后端 E2E 未跑、全量矩阵未跑、edge 4 单元旧证据、搜索错误保留旧行为、G10 未做、覆盖率为门槛未跑等；这些未验证项在本审查中仍视为未验证，未用 mock 结果替代真实服务签核。

## 7. 未验证 / 依赖后端项

1. **真实隔离后端契约 E2E**：登录、列表/筛选、详情、搜索截断、收藏 add/remove/批量 `removed`、权限过期、job submit/status/paused/resume、管理员读写均未对真实 `news-insight` + disposable staging DB 运行；当前仅本地 mock 契约 E2E + fixtures。
2. **搜索语义/混合真实契约**：`total_scope`/`has_more`/`embedding_coverage`/`semantic_candidates_truncated` 等 WP1/WP6 字段前端尚未消费；当前后端响应缺少 `total_scope`/`has_more`（前端仅靠 `truncated` 判断下界），需待后端契约定稿后联调并补契约测试。
3. **浏览器矩阵与状态截图**：全量 12 投影未跑；`wp7-states.spec.ts` 仅核对既有 80 PNG/8 单元产物，未重跑；edge 1920/2560/zoom 未重新生成；真实 125%/150% 系统/浏览器缩放视觉未人工验收。
4. **性能口径边界**：冷缓存为本机 headless Chrome + 本地 gzip 静态服务器 + API mock；非生产 Nginx/HTTP2、真实网络节流或 Lighthouse；`appMountedAt` 不是 TTI/LCP；fcp 在 headless 下为 0。
5. **范围外/未做**：G10 作业提交 UI、通知/管理员写操作真实联调、Admin/Category/Login 七态模型、覆盖率测试、Prettier format check、真实设备/弱网。

## 8. 最终结论

**FAIL（有 4 项 Must 未关闭）**。WP7 的主体交付质量较高：请求取消/序号保护、`removed` 语义、末页回退、作业 401/403 与下一步、搜索截断下界、详情 TOC/焦点、axe、stylelint、拆包与冷缓存证据均经独立复核通过，495 Vitest + 110 Playwright 全绿且构建/测量可复现。但以下 Must 影响验收口径与数据/状态正确性，需修复并补对应测试后再签核：

1. Must-1 统一七态模型与 Home/Article/Search 权限态映射未完整落地（Search 权限态误判）。
2. Must-2 首页公告块首次失败无独立重试，只能全量刷新/等待自动刷新。
3. Must-3 收藏取消与分页加载竞态会导致总数重复扣减。
4. Must-4 已加载数据后遇 401/403 仍显示并可操作旧收藏/历史。

Should-1~10 及报告口径/未验证项见 §4、§6、§7。本轮仅新增本报告文件，未改动业务代码、测试、生产或其他报告，未 commit/push。

---

## 9. 第二轮复审记录（2026-12-31 18:05–18:20，Asia/Shanghai）

复审对象：实施方 `wp7-web-implementation-report.md` §12 的修复（M1–M4 与 8/10 Should）。本轮只读核查代码/测试并独立复跑门禁；仅追加本报告，未改代码/测试/生产，未 commit/push。

### 9.1 Must 关闭结论

| 原 Must | 复审结论 | 核查证据 |
|---|---|---|
| M1 统一七态/权限态 | **已关闭** | 新增 `src/utils/pageState.ts:3-31` 统一 `PageState` 七态、`forbiddenStatusOf` 仅按 `HttpError.status`(401/403)、`forbiddenMessage/Hint`；Home `BlockState.forbidden`/`homeState` 完整七态与顶部权限告警+重新登录（`HomeView.vue:56-116,307-346,484-492`），块级 401/403 不提供无效重试；Article `articleState` 七态（`ArticleView.vue:338-364`）、权限态隐藏旧详情并给出登录/联系管理员（`756-797`），次要失败/刷新保留旧详情标 `partial/refreshing`；Search 结构化权限态+登录/联系管理员（`SearchView.vue:290-308,1275-1287`），同查询上下文改筛选保留旧结果标 `refreshing`（`604-608,630-633,1264-1271`）；Jobs 统一 `jobPageState` 输出七态、业务状态放 `data-job-status`（`JobsView.vue:194-237,306-313`）。新增单测（Home 3、Article 4、Search 3、Jobs 3）与 E2E `WP7-S2/A3` 均独立通过。 |
| M2 Home 公告块首次失败独立重试 | **已关闭** | `HomeView.vue:520-527` 新增 `.block-error`（`articlesBlock.error && !loaded && !权限态`）与「重试公告」按钮，仅调用 `loadArticles(true)`；`tests/wp7HomeRegression.spec.ts:187-211` 断言其它四接口不再调用；E2E `WP7-H2`（`wp7-regression.spec.ts:458-489`）断言推荐/待办/统计请求计数不变并通过。 |
| M3 Profile 删除/翻页竞态 | **已关闭** | `ProfileView.vue:147-167` 全局 4 槽信号量；`169-170` 列表代次；`402-406,450-489` 写操作记录 epoch/加载状态，期间发生列表加载则跳过本地扣减并置 `favoritesReconcilePending`，所有写操作结束后按当前有效页重取服务端事实；新增单测 `wp7ProfileRegression.spec.ts:335-366`（total 保持 40、不出现 39、offset=20 重取≥2 次）与 E2E `WP7-P4`（`wp7-regression.spec.ts:393-429`）独立通过。 |
| M4 已有数据后 401/403 只读态 | **已关闭** | `ProfileView.vue:371-383,389-395,491-507,282-316` 对选择/删除/重试/清空/翻页全部加权限态守卫；模板在权限态隐藏工具栏/失败重试/分页/清空（`789,815,873-882,938-956,977-986`），旧列表保留只读提示（`771-778,921-928`），复选框/取消按钮 `disabled`（`840-862`），401 显示重新登录/403 联系管理员（`754-770,904-920`）；新增收藏/历史 403、401 单测与 E2E `WP7-P5`（`wp7-regression.spec.ts:431-456`，断言无工具栏/分页、取消按钮禁用、无 DELETE 请求）独立通过。 |

### 9.2 Should 复核

- 已修并复核：全局 4 并发槽（`ProfileView.vue:155-167,414-423`；单测 6 个单条并发峰值=4）；`removed===true` 严格确认（`ProfileView.vue:416-418,434-441`、`ArticleView.vue:435-443`、测试 mock 均改为显式 `{removed:true}`，新增空响应测试）；`stop('user')` 后 `refreshNow` 恢复（`useJobPolling.ts:359-399`，单测通过）；TOC 锁定清理（`ArticleView.vue:603-609,634,727`）；失败项裁剪时清空结果文案（`ProfileView.vue:201-204`）；`element.css:17-21` 缩进已恢复 2 空格；Home 有旧数据 stale 不再叠加顶部汇总（`HomeView.vue:296-306`）。
- 保留/豁免（不阻塞）：Should-5 中 Home 待办/分类分布 `loaded && empty` 仍不渲染空区块（实施报告 §12.2 说明为兼容既有 P0 C02/C10 断言，保留现状；本轮全量 E2E 通过）。另发现一个低优先级体验点：Search 旧结果为空时同上下文改筛选，`searchState=refreshing` 但模板仍会走 `!cards.length` 的「没有找到相关公告」空态（`SearchView.vue:1295-1306`），建议后续 refreshing 分支优先显示刷新占位；不影响本轮 Must 关闭。
- 口径澄清已采纳：`tokens.css`/`element.css` 的对比度映射为 WP7 前已有 dirty 改动，实施报告已补说明；本轮未再将其计入 WP7 缺陷。

### 9.3 第二轮独立门禁（2026-12-31 18:06–18:15）

环境同首轮：Windows；`E:/insight-web`；按大小写不敏感清除 `HTTP_PROXY/HTTPS_PROXY/no_proxy`；日志在 `%TEMP%/wp7-review-r2/`；未运行带 `--fix` 的 `npm run lint`。

| 命令 | 结果 | 备注 |
|---|---|---|
| `npm.cmd run test` | **exit 0：37 files / 514 tests passed**（19.64s） | 与实施报告 §12.4 一致；首轮 495 → +19 条新增修复回归 |
| `npm.cmd run typecheck` | **exit 0**（约 8.0s） | 无输出错误 |
| `node_modules\.bin\eslint.cmd . --ext .ts,.vue`（只读） | **exit 0，无输出** | 0 字节输出 |
| `npm.cmd run lint:style`（只读） | **exit 0，0 errors/0 warnings** | 未使用 `--fix` |
| `VITE_BASE=/insight/ VITE_API_BASE_URL=/insight/api node_modules\.bin\vite.cmd build --outDir %TEMP%/wp7-review-r2/dist --emptyOutDir` | **exit 0**；79 文件，与现有 `dist` 逐文件 SHA-256 完全一致；仅 echarts 507.71KB 警告 | 未覆盖仓库 dist；与 §12.4 的 79 文件一致 |
| `E2E_PORT=4319 node_modules\.bin\playwright.cmd test --reporter=line --output %TEMP%/wp7-review-r2/pw-out` | **exit 0：115 passed（1.8m）** | 含 P0 97 + WP7 回归 13 + axe 5；新用例 `WP7-P4/P5/H2/S2/A3` 均通过 |
| 测试弱化核查 | 未发现 `.skip/.only/.fixme`；旧 WP7 用例保留并新增 19 单测/5 E2E；既有 E2E 调整为等待窗口/选择器/截断文案（如「共找到至少」）与状态模型适配，未见断言删除或伪造 | `wp7*` 测试与 `e2e/*.spec.ts` 正则扫描 |
| 证据核对 | `e2e/evidence/wp7-states` 仍为 8 单元 ×10 PNG + runtime.json（80 PNG）；本轮未复跑 states 矩阵（按实施报告 §12.4 已 8/8 通过） | 冷缓存 182KB 本轮未复测 |

### 9.4 最终结论

**PASS**。首轮 4 项 Must 均已关闭并有对应单测/E2E 证据；Should-1~10 已处理（9 项修复复核通过，Should-5 的重复告警已修、Home 空区块按既有 P0 兼容保留）；另有 1 项本轮新发现的低优先级体验点（Search 空旧结果 refreshing 文案优先级），均不阻塞签核。第二轮独立复跑 Vitest 514、Playwright 115、typecheck/只读 ESLint/stylelint exit 0、临时构建产物与 dist 一致，未发现新回归或测试弱化。

仍保留的未验证/依赖项（不改变 PASS 结论，与首轮 §7 一致）：真实隔离后端契约 E2E 未跑；全量 12 投影矩阵未跑（仅状态 8 单元 + matrix 主单元既有证据）；真实 Nginx/HTTP2、弱网、Lighthouse/TTI、真实 125%/150% 缩放、`test:coverage`、`format:check`、G10 作业提交 UI、通知/管理员写操作真实联调未做。

