# WP7 Web 用户操作、状态反馈与页面设计实施报告

- 报告日期：2026-12-31（Asia/Shanghai）
- WP 编号 / owner：WP7 / wp7-web（共享任务 task-4；Timeline tree=tree-3415291689184691）
- 实施范围：仅修改 `E:/insight-web`；未修改 `E:/news`、`E:/news-insight`、`E:/androidapp` 代码；仅新增本报告到 `E:/news/docs/implementation-reports/`。
- 结论摘要：WP7 P0 操作逻辑（收藏/历史、作业轮询、搜索截断契约、详情目录与弹窗、首页分块加载）已实现并由 495 个 Vitest、110 个 Playwright 用例与 8 个矩阵单元状态截图验证；stylelint 16 errors 已手工修复为 0；首屏冷缓存传输 262→173 KB（登录）/273→181 KB（首页），降幅约 34%。未完成项见 §9（真实隔离后端联调、全量 12 投影矩阵、真实设备/性能实验室指标等）。

## 1. 开始 HEAD 与工作区保护

- 分支：`fix/nginx-api-key-passthrough`；HEAD：`397533e81b5e81cf504fbafe41635130d4744753`（与 WP0 基线一致）。
- 开始状态（WP0 16:05 基线）：49 个已跟踪修改、167 个未跟踪文件（`e2e/` 127、`tests/` 33、`src/` 4、根目录 3）；本工作包未执行 commit / push / reset / clean / stash，未覆盖既有 dirty 改动。
- 本工作包新增或修改的文件均为 WP7 范围；`dist/` 已按现有生产子路径参数重建（未提交，见 §6）。
- 未运行 `npm run lint`（脚本自带 `--fix`）；ESLint 全部使用 `node_modules/.bin/eslint . --ext .ts,.vue` 只读命令；stylelint 使用无 `--fix` 的 `npm run lint:style`。

## 2. 修改文件与 API/视觉行为变化

### 2.1 源码修改

| 文件 | 行为变化 |
|---|---|
| `src/api/account.ts` | `listFavorites/listHistory` 增加可选 `{ signal }`（仅传入时才附加 signal，保持旧调用形状）；`removeFavorite` 返回 `{article_id?,favorite?,removed?}`，供调用方以服务端 `removed` 为准。 |
| `src/utils/concurrency.ts`（新增） | `mapWithConcurrency(items, limit, worker)` 有界并发、保持输入顺序。 |
| `src/views/ProfileView.vue` | 收藏/历史加载 `requestId + AbortController`，切页/卸载中止旧请求、迟到响应丢弃；失败保留旧数据并提示「更新失败，显示上次结果」，页码/页大小回退到旧数据所属页；`data-state` 明确 initialLoading / refreshing / loaded / empty / partial / error / forbidden；401→重新登录、403→联系管理员。批量取消：全选文案写明「全选当前页（本页 N 条 / 共 M 条，不会选择其它页）」；单条 pending 去重（取消中…禁用）；批量操作 4 并发上限；`removed=false` 不扣总数不移除；部分失败汇总「成功 N / 失败 M」并列出失败原因，失败项可单独重试/全部重试；删除末页末条后回退有效页重取；批量取消与清空历史均需二次确认（取消可返回）。 |
| `src/composables/useJobPolling.ts` | 401/403 不再沿用服务端原文而给出「重新登录」/「联系管理员」；其余不可重试 4xx（除 408/425/429）立即以 `rejected` 停止，不再按网络错误重试 5 次；`refreshNow` 对 terminal/not-found/unauthorized/forbidden/rejected/disposed 均不重开；`stopPolling` 仍只进入 manual/user 并保留 job，不伪造 server cancelled。 |
| `src/views/JobsView.vue` | `data-state` 状态；401 提供「重新登录」按钮（跳登录并带 redirect）且刷新禁用；403/4xx 刷新禁用并提示联系管理员/检查作业 ID；`nextStepText` 为 paused/circuit/budget/partial/degraded/failed/cancelled/queued 给下一步；`aria-live` 状态说明；补充 rejected/paused `.jobs__note`。 |
| `src/views/HomeView.vue` | 四个数据块（公告列表、分类分布=分类+统计、推荐、待办）各自 AbortController/序号/单飞/错误/重试；公告块先到即可用，慢区块只显示局部骨架（卡片骨架 + 推荐/待办/分布骨架）；刷新失败保留旧数据并提示「更新失败，显示上次结果」，每块独立重试；顶部「刷新数据」可强制刷新并中止在途旧请求（latest-wins）；失败仍只保留一个顶部汇总 `el-alert`，各块用 `data-state`。 |
| `src/views/ArticleView.vue` | 目录滚动高亮（IntersectionObserver + 滚动兜底 + 点击后 500ms 锁定再定位，`aria-current="location"`）；窄屏目录横向滚动不撑破页面；清单弹窗开启 `trap-focus`/`close-on-press-escape` 并在 `closed` 后归还焦点到仍存在的入口（生成后原按钮被替换时回到「弹窗查看」）；收藏取消以 `removed=false` 为未生效，保持已收藏并提示；`data-state`。 |
| `src/views/SearchView.vue`、`src/api/search.ts` | 保留现有 AbortController/requestId/loadedCount/total/truncated；补充 mode/semantic/count/has_more/total_scope 可选契约字段；截断时 total 显示为「共找到至少 N 条」并按 keyword/semantic/hybrid 给不同截断说明；语义回退关键词给出明示；新增 `data-state`（idle/initialLoading/loaded/empty/partial/error/forbidden）。 |
| `src/styles/tokens.css` | 仅修复 stylelint：注释空行与 `#666666`→`#666`；未新建第二套 token。 |
| `src/styles/element.css` | 主色 link/text 按钮 hover 文本改用 `--color-primary-hover`（原映射到浅色 `primary-light-5` 在浅灰/白底对比度不足，由 axe 抓出）；未新增命名冲突 token。 |
| `vite.config.ts` | 取消把所有 Element Plus 强制合并为单一首屏 chunk；仅把 echarts、markdown-it 系列、axios、vue 家族单独成块，其余按路由/共享依赖由构建器自动切分。 |
| `eslint.config.js` | 为 `scripts/**/*.mjs` 声明 Node/浏览器回调全局变量（仅使新增测量脚本可只读通过 ESLint）。 |
| `playwright.config.ts` | `testIgnore: ['**/wp7-states.spec.ts']`：状态截图 spec 需要 matrix 项目元数据，只在 matrix 配置运行。 |
| `playwright.matrix.config.ts` | `CORE_GREP` 增加 `WP7(?:-STATE)?`，使非主矩阵单元也运行 WP7 状态截图。 |
| `scripts/wp7-cold-cache.mjs`（新增） | 隔离本地 gzip 静态服务器 + Playwright 无头 Chrome 的冷缓存首屏测量脚本（仅本机，不触外网/生产）。 |

### 2.2 测试与证据新增

- 新增 Vitest：`tests/concurrency.spec.ts`、`tests/wp7ProfileRegression.spec.ts`、`tests/wp7JobsRegression.spec.ts`、`tests/wp7HomeRegression.spec.ts`、`tests/wp7ArticleRegression.spec.ts`、`tests/wp7SearchContract.spec.ts`；新增 web 专用 fixture `tests/fixtures/wp7/search-semantic-truncated.json`、`search-hybrid-truncated.json`、`search-semantic-fallback.json`（未改动共享 WP9 镜像约定：keyword 截断复用 `tests/fixtures/contract/search-keyword-truncated.json`）。
- 既有测试更新：`tests/profileView.spec.ts`（signal 第三参、二次确认、分页大小响应）、`tests/homeView.spec.ts`（分块独立 signal/卸载中止）、`tests/searchView.spec.ts`（截断下界文案「至少」）、`e2e/p0-home.spec.ts`（局部骨架 `.first()`；C09 在区块级渐进加载下放宽下一轮自动刷新等待窗口 3s→8s）、`e2e/p0-search.spec.ts`（E16 截断 total 改为「共找到至少 2 条结果」）。
- 新增 Playwright：`e2e/wp7-regression.spec.ts`（8 条：收藏批量/removed=false/重试、末页回退+旧数据保留、历史二次确认、首页分块与局部重试、作业 403/400/停止轮询/隐藏暂停/熔断、文章目录+窄屏滚动+收藏事实、弹窗焦点陷阱/Esc/焦点归还、搜索 semantic/hybrid 截断）、`e2e/wp7-a11y.spec.ts`（5 条 axe WCAG 2.0/2.1 A+AA 扫描：收藏部分失败/确认、首页局部失败与过期、作业 403/熔断、详情目录/弹窗、搜索截断）、`e2e/wp7-states.spec.ts`（矩阵状态截图：home loading/stale partial/error、profile partial/empty/forbidden、jobs forbidden、search truncated、article toc/dialog）。

## 3. 复现步骤 / 需求映射

### 3.1 需求 → 实现 → 测试/证据映射

| WP7 需求 | 实现位置 | 自动化证据 | 状态 |
|---|---|---|---|
| 收藏/历史 requestId+abort | `ProfileView.vue` loadFavorites/loadHistory | `wp7ProfileRegression` 分页 AbortSignal/迟到响应、历史卸载中止 | 已验证 |
| 单条 pending、有限并发 | `pendingFavoriteIds` + `mapWithConcurrency(…,4)` | `wp7ProfileRegression` 单条 pending、批量峰值=4；`concurrency.spec`；E2E `WP7-P1` | 已验证 |
| 批量部分失败汇总成功 N/失败 M、失败项重试 | `removeFavorites`/`failedFavoriteOps`/`failed-ops` | 单测部分失败+重试；E2E `WP7-P1`、axe `WP7-A11Y-PROFILE` | 已验证 |
| HTTP 成功但 removed=false 不扣总数 | `removeFavorite` 返回 removed；Profile/Article 只认 removed!==false | 单测 Profile/Article；E2E `WP7-P1`、`WP7-A1` | 已验证 |
| 删除末页回退有效页 | `loadFavorites` 空页回退 + 失败回退已加载页 | 单测「删除末页最后一条后回退」；E2E `WP7-P2` | 已验证 |
| 全选范围写明当前页/所有页 | 工具栏文案「全选当前页（本页 N 条 / 共 M 条，不会选择其它页）」 | 单测与 E2E 断言 | 已验证 |
| 作业 401/403 区分重新登录/联系管理员且不开放必然失败重试 | `useJobPolling.handleFailure` + `JobsView` canRefresh/nextStep | `wp7JobsRegression` 单测；E2E `WP7-J1`（403/400 刷新禁用；401 单测+全局跳登录既有行为） | 已验证（401 在完整 App 中由全局 `insight:unauthorized` 跳登录，未写 E2E 页内按钮） |
| 仅网络/可重试开放刷新 | `canRefresh` 排除 terminal/not-found/unauthorized/forbidden/rejected/disposed | `wp7JobsRegression` 网络手动刷新仍可用；E2E J1 | 已验证 |
| 停止 polling 不伪造 server cancelled | `stopPolling` 仅 manual/user；不改 job.status | 单测 + E2E J1 断言页面无「已取消」且仍运行中 | 已验证 |
| paused/circuit/budget/partial/degraded 下一步 | `JobsView.nextStepText` + 既有提示增强 | `wp7JobsRegression` 四状态 + paused；E2E J1 circuit/paused；axe JOBS | 已验证 |
| 搜索保留 AbortController/requestId/loadedCount/total/truncated | `SearchView` 保留既有逻辑 | 既有 `searchView.spec` 29 条回归全部通过 | 已验证 |
| keyword/semantic/hybrid 截断/total 下界契约测试 | `SearchView` 下界文案 + 模式说明 | `wp7SearchContract` 5 条 + IME/返回/筛选 2 条；E2E WP7-S1；既有 E16 更新 | 已验证（fixture 为本地契约样本，待 WP6/后端真实契约联调） |
| IME/提交/清空/返回/过滤/分页不回归 | 原有实现保留 | `searchView.spec` 29 条 + `wp7SearchContract` 2 条（含 composition、router.back、筛选） | 已验证 |
| 详情取消/序列保护回归、长正文/空字段/按需清单/收藏失败恢复/窄屏 TOC 与高亮 | `ArticleView` 保留既有取消/序号，新增 TOC 高亮/窄屏滚动/焦点归还/removed=false | `articleView.spec` 36 条；`wp7ArticleRegression` 4 条；E2E A1/A2；axe ARTICLE | 已验证 |
| 首页五请求拆独立 load/error/retry、公告先可用、局部骨架、refresh 保留数据 | `HomeView` 四块状态机（分类+统计合为分类分布块） | `wp7HomeRegression` 4 条；E2E H1；axe HOME | 已验证（分类分布为两接口聚合块，符合原代码「4 个数据块」口径） |
| 页面模型 initialLoading/refreshing/loaded/empty/partial/error/forbidden | Home 块/Profile/Article/Jobs/Search `data-state` | 单测断言语义状态（如 profile partial/forbidden、home data-state）；E2E 断言 data-state | 部分页面（Admin/Category/Login）未新增 data-state（非 WP7 重点路径） |
| 保留旧内容提示「更新失败，显示上次结果」 | Home/Profile 旧数据保留 + `block-stale`/alert 文案 | 单测与 E2E `WP7-H1`、`WP7-P2` | 已验证；Search 按既有回归保持失败清空旧结果（见 §9 差异） |
| 统一 tokens（不建第二套） | `tokens.css`/`element.css` 仅修 lint 与 link hover 对比度；新样式均引用现有变量 | stylelint 0 errors；axe 5 条通过 | 已验证 |
| 语义元素/aria-live | status/alert 角色、aria-live、aria-current、aria-pressed、aria-busy | 单测属性断言；E2E axe + 手写 a11y 矩阵 | 已验证 |
| dialog focus trap/escape/return focus | `ArticleView` el-dialog `trap-focus`/`close-on-press-escape`/`@closed` 归还；E2E 实测 | `wp7ArticleRegression` props 校验 + E2E A2（Tab 6 次仍在弹窗内、Esc 关闭、焦点回触发按钮） | 已验证 |
| axe A/AA | 5 个新增状态 axe + 既有 8 路由 axe | `wp7-a11y.spec` 5 passed；matrix primary axe 1 passed | 已验证 |
| desktop/mobile/wide/125%-150% zoom 状态截图 | `wp7-states.spec` | chrome 6 单元（1440/1920/2560/zoom125/zoom150/mobile390）+ edge desktop1440/mobile390；每单元 10 张 PNG + runtime.json | 已验证（80 PNG；edge 其他 4 单元未跑新状态截图） |
| 首屏拆包并实测 | `vite.config.ts` | §5 冷缓存前后对比 | 已验证（仅本地 headless 测量口径） |
| Vitest 覆盖异步状态/竞态/错误/边界 | 6 个新 spec + 既有 | 37 文件 / 495 tests | 已验证 |
| Playwright E2E + 需求映射 | 8 回归 + 5 axe + 3 状态 + 既有 P0 97 | 默认配置 110 passed；matrix primary 4 passed；状态矩阵 8 单元通过 | 已验证 |
| 真实隔离后端契约 E2E | 未运行 | 仅 mock 契约（含共享 error/job/article fixtures） | **待联调**（见 §9） |

### 3.2 手动复现路径（全部可用本地 mock E2E 复现）

- `cd E:/insight-web && npx playwright test e2e/wp7-regression.spec.ts`
- `cd E:/insight-web && npx playwright test e2e/wp7-a11y.spec.ts`
- `cd E:/insight-web && npx playwright test -c playwright.matrix.config.ts e2e/wp7-states.spec.ts -g "WP7-STATE" --project=chrome-desktop-1920x1080`
- 只读门禁：`npm run test`、`npm run typecheck`、`node_modules/.bin/eslint . --ext .ts,.vue`、`npm run lint:style`。

## 4. 定向与全量命令、实际结果

环境：Windows；Node v26.15.0 / npm 11.21.3；Chrome（Playwright channel=chrome）/ Edge（matrix）；所有命令清除代理变量。

| 命令 | 时点 | 实际结果 | 证据 |
|---|---|---|---|
| 基线 `npm run test` | 2026-12-31 16:20 | 31 files / **458 passed** | 本报告 §1；WP0 基线同值 |
| 基线只读 ESLint / typecheck | 16:20 | exit 0 | 同上 |
| 基线 `npm run lint:style`（只读） | 16:20 | **16 errors**：`tokens.css` 2（comment-empty-line-before、color-hex-length）、`JobsView.vue` 14（rule-empty-line-before） | WP0 ISSUE-04 |
| 新回归测试先跑（TDD 红灯） | 16:26 | `tests/concurrency.spec.ts`、`wp7ProfileRegression.spec.ts`、`wp7JobsRegression.spec.ts`：3 files failed / 18 failed + 2 passed | 保留为过程事实；不作为最终结果 |
| 最终 `npm run test` | 17:24 | **37 files / 495 passed**（exit 0） | `E:/news/.local/wp7/vitest-final.log` |
| 最终 `npm run typecheck` | 17:20 | exit 0 | 命令输出；本报告 |
| 最终只读 ESLint `node_modules/.bin/eslint . --ext .ts,.vue` | 17:23 | exit 0，无输出 | 命令输出 |
| 最终只读 stylelint `npm run lint:style` | 17:24 | **0 errors / 0 warnings，exit 0**（手工最小修复，未用 `--fix`） | 命令输出 |
| 最终生产构建 `VITE_BASE=/insight/ VITE_API_BASE_URL=/insight/api npm run build` | 17:23 | exit 0；仅剩 echarts 507.7KB >500KB 的已知警告（按需懒加载，未为消警告再拆） | `E:/news/.local/wp7/dist-after.txt` |
| 既有 P0 Playwright 全量（改动后） | 17:12 | **97 passed（3.3m）** | `E:/news/.local/wp7/e2e-p0-after.log` |
| 最终默认 Playwright 全量（P0 97 + WP7 回归 8 + WP7 axe 5） | 17:22 | **110 passed（2.9m），exit 0** | `E:/news/.local/wp7/e2e-final.log` |
| 既有矩阵主单元 `chrome-desktop-1440x900 -g "\[MATRIX\]"` | 17:05 | **4 passed**：运行时/截图、8 路由 axe A+AA、手写语义/焦点/溢出、关键页面截图 | `E:/news/.local/wp7/e2e-matrix-primary.log` |
| WP7 状态截图矩阵（8 单元） | 16:56–17:23 | **8/8 单元通过**：chrome-desktop-1440x900 / 1920x1080 / 2560x1440 / zoom125 / zoom150 / mobile-390x844；edge-desktop-1440x900 / edge-mobile-390x844；每单元 10 张 PNG + runtime.json | `e2e/evidence/wp7-states/<cell>/`（共 88 文件，80 PNG） |
| 冷缓存首屏测量脚本 | 17:24 | 基线 2 次、拆包后 2 次（另有 3 次与 2 次复测），结果见 §5 | `E:/news/.local/wp7/cold-*.json` |

说明：状态矩阵在 17:00–17:05 用点击后 800ms TOC 锁定跑通 8 单元；其后将锁定时长改为 500ms 并在解锁时重算高亮（修复 1920 宽屏目录点击后高亮被滚动事件抢回），修改后复跑 chrome-desktop-1920x1080 通过（24.0s），未重新逐一跑其余 7 个单元；其余单元不涉及宽屏点击后立即滚动场景。

## 5. 性能/质量/操作次数对比

### 5.1 首屏构建与冷缓存（`npm run build` + `scripts/wp7-cold-cache.mjs`）

测量口径：本地 gzip level 6 静态服务器（对齐 Nginx gzip 配置）、Playwright headless Chrome、1440×900、全新 context（冷缓存）、API 全 mock；`appMountedAtMs` 为首屏关键标题（`.login__title`/`.home__title`）出现时的 `performance.now()` 近似交互就绪代理，不是 Lighthouse TTI；headless 下 FCP 多次为 0（无 paint entry），不用于结论。

| 指标（冷缓存） | 基线 dist（旧拆包） | 新 dist（按路由拆包） | 变化 |
|---|---|---|---|
| 资产文件数 / dist 总字节 | 42 files / 1,697,167 B | 76 files / 1,750,341 B | +34 files / +3.1%（切包开销） |
| 登录页 JS 传输（gzip） | 233 KB | **155 KB** | **-33.5%** |
| 登录页 JS 解码 | 687 KB | **405 KB** | **-41.0%** |
| 登录页 CSS 解码 | 195 KB | **82 KB** | **-57.9%** |
| 登录页总传输 | 262 KB | **173 KB** | **-34.0%** |
| 登录页 appMounted（2 次/3 次） | 301 / 242 ms | 231–239 ms（末次 280/185） | 约 -15%~-25%（受机器负载波动） |
| 登录页长任务（count / 总时长） | 2 / 106–109 ms | 0–1 / 0–67 ms | 主线程阻塞下降 |
| 首页总传输 | 273 KB | **181 KB** | **-33.7%** |
| 首页 JS 解码 | 694 KB | **400 KB** | **-42.4%** |
| 首页 appMounted（2 次） | 607 / 437 ms | 368–530 ms（末次 397/343） | 约 -12%~-40% |
| 首页请求数（资源条目） | 23 | 38 | 路由级 CSS/JS 小块增加；本地 HTTP/1.1 下仍更快，生产 HTTP/2 可多路复用（未在真实 Nginx/HTTP2 复测） |

- 首屏 `dist/index.html` 预载：`index-*.js`(46.9KB)、`vue-*.js`(112KB)、`_plugin-vue_export-helper`(71.8KB)、`browser`、`focus-trap`、`css-*` 若干、`axios`(57.4KB)、`http`(8.2KB) 及 4 个 CSS；**不再预载 element-plus 577KB/181KB 单文件**。
- 懒加载生效：`echarts-DE-XYDI-.js` 507.7KB（gzip 169.4KB）仅管理台按需；`markdown-it-*.js` 103.4KB（gzip 46.4KB）仅详情按需；`AdminView` 98KB。首屏不含二者（由 `dist/index.html` 预载列表与 `cold-*.json` 资源清单核对）。
- 未进一步拆分 echarts 以消除 >500KB 警告：它是管理台专属懒加载块，对首屏无收益，符合「不为消除 warning 做无收益拆包」。

### 5.2 质量门禁

- Vitest：458 → **495**（+37 条：并发 2、Profile 10、Jobs 10、Home 4、Article 4、Search 7）。
- Playwright 默认套件：97 → **110**（+13：WP7 回归 8 + WP7 axe 5）；另有 matrix 主单元 4 条、状态截图矩阵 8 单元 ×1。
- stylelint：**16 errors → 0**（`tokens.css` 2、`JobsView.vue` 14 均为手工最小修改；新代码样式一次通过）。
- axe：新增 5 个状态扫描 0 violations；既有 8 路由扫描 0 violations；期间真实修复了主色 link 按钮 hover 文本对比度（`--el-button-hover-link-text-color` 原为 #69c0ff on #f5f5f5 = 1.81:1，改为深色主色）。

## 6. 构建产物（dist）变化与可接受性

- 构建命令：`$env:VITE_BASE='/insight/'; $env:VITE_API_BASE_URL='/insight/api'; npm run build`（与当前 dist 中既有 `/insight/` 子路径及 `/insight/api` 一致；`npm run build` 内含 `vue-tsc --noEmit`）。
- 旧 dist 资产清单与 SHA256 前缀已保存：`E:/news/.local/wp7-dist-baseline-20261231.txt`；新清单：`E:/news/.local/wp7/dist-after.txt`。旧 `dist/` 文件被新构建覆盖，未保留旧二进制副本；如需回退，撤销 `vite.config.ts` 拆包改动并重新构建即可恢复旧产物（旧单文件 hash 未变逻辑可复现）。
- dist 位于 `.gitignore`（未出现在 git status），不提交；部署镜像需重新执行 Docker build 才会带上新产物。
- 结论：可接受。首屏传输/解码大幅下降、懒加载边界清晰；代价是文件数与请求数增加、单文件 echarts 仍 >500KB（已说明）。

## 7. 隐私 / 迁移 / 部署影响

- 无数据库/后端/migration 改动；未修改 `E:/news-insight`、`E:/news`、`E:/androidapp`。
- API 契约仅前端消费侧兼容扩展：`listFavorites/listHistory` 可选 signal；`removeFavorite` 读取既有 `{removed}`；`SearchPayload` 增加可选字段（mode/semantic/count/has_more/total_scope）；job stopReason 增加前端内部值 `rejected`。对旧后端无破坏（字段缺失有默认值）。
- 未打印/写入任何密钥、token、用户信息或生产数据；E2E/单元全部使用合成 fixture（`e2e/support/data.ts`、`tests/fixtures`）。
- 未向生产发送任何 HTTP 请求；未触碰 Docker/生产配置；未连接 Android 设备。
- 新增 `scripts/wp7-cold-cache.mjs` 只在 `127.0.0.1` 临时端口起本地静态服务器并拦截/模拟 `/insight/api`，不访问外网。
- 未提交 commit/push；工作区既有 dirty 改动保持原样，仅追加 WP7 修改/新增文件（见 `git status`）。

## 8. feature flag / 回滚

- 无运行时 feature flag；纯前端行为修复与构建拆包。
- 回滚：撤销本报告 §2.1 所列源码与配置改动并重新构建 dist；无数据与 API 迁移需要回滚。若仅构建拆包出现问题，可单独回退 `vite.config.ts` 的 `manualChunks` 并重建。

## 9. 未达标、待决策与未验证项（如实列出）

1. **真实隔离后端契约 E2E 未运行（待联调）**：未启动 `E:/news-insight` 的 disposable staging DB，原因是后端仓库正由并行 WP 修改、本轮未获得/未建立隔离联调实例且不修改后端仓库。当前契约证据为 mock 契约 E2E（8 条 WP7 回归 + 97 条既有 P0）+ 共享 fixtures 单元；登录、列表/筛选、详情、搜索截断、收藏 add/remove/批量、权限过期、job submit/status/paused/resume、管理员读写的真实服务联调仍待 WP9/后端就绪后补齐。
2. **全量 12 投影浏览器矩阵未重跑**：仅重跑 `chrome-desktop-1440x900` 的 `[MATRIX]` 4 条与 8 个单元的状态截图（chrome 6 + edge desktop1440/mobile390）；edge 的 1920/2560/zoom125/zoom150 旧成功稿未重新生成；完整 `npm run test:e2e:matrix`（含全部 p0 × 12 投影）未跑。
3. **真实后端/真实弱网/真机性能未验证**：冷缓存测量是本机 headless Chrome + 本地 gzip 服务器 + API mock，不是生产 Nginx/HTTP2、真实网络节流或 Lighthouse；`appMountedAtMs` 不是 TTI/LCP；FCP 数据不稳定未采用。未测真实 125%/150% 浏览器缩放视觉（矩阵用 CSS 视口+DPR 模拟 OS 缩放）。
4. **语义/混合搜索真实响应未联调**：semantic/hybrid 截断与 `total_scope/has_more/fallback` 文案已按现有后端字段（`mode/semantic/total/count/truncated`）和新 fixture 做契约测试；后端 WP1/WP6 若新增 `embedding_coverage/semantic_candidates_truncated/total_scope` 等字段，前端尚未消费（当前只消费 `truncated`、`total_scope`、`has_more`、`semantic.fallback_reason`）。
5. **Search 错误态旧行为保留**：既有回归测试要求检索失败时清空旧卡片、错误与空态互斥；因此 Search 未改为「保留旧结果 + 更新失败提示」，而是显式 `data-state=error/forbidden` 并保持错误清理。若产品希望搜索也保留旧结果，需要另开需求并同步修改既有回归。
6. **Admin / Category / Login 未逐一新增 `data-state` 与局部块模型**：本轮聚焦 WP7 指定的首页/收藏历史/作业/搜索/详情；这些页面沿用既有加载/错误/空态，仅共享 tokens、对比度修复与矩阵/axe 回归覆盖。
7. **首页「pull-to-refresh」手势未实现**：Web 以实现顶部「刷新数据」+ 5 分钟自动刷新保留旧数据/单飞/latest-wins；未做移动端下拉手势（非既有交互，如需应单独立项）。
8. **G10 作业提交 UI 仍缺**：`JobsView` 仍为只读查询页（与既有报告一致），未新增提交 crawl/extract 作业入口；后端提交/权限联调未做。
9. **通知/管理员写操作**：未新增真实后端联调；原有通知轮询/管理员 E2E 仍通过。
10. **测试覆盖率为门槛未跑**：未执行 `npm run test:coverage`；仅跑全量 Vitest。
11. **`npm run lint`（带 --fix）按要求未运行**；`npm run format:check` 未运行；新增文件按现有 Prettier/ESLint 规则只读 ESLint 通过（未做 Prettier 检查）。
12. **兼容旧后端字段**：`removeFavorite` 在旧后端/桩返回空体时按「已移除」处理（仅显式 `removed=false` 视为未移除）；真实后端固定返回 `removed`（已核对 `E:/news-insight/app/main.py` DELETE `/v1/me/favorites/{id}`），实际联调时可去掉该兼容分支。

## 10. 证据路径

- 本报告：`E:/news/docs/implementation-reports/wp7-web-implementation-report.md`
- 测试/门禁原始日志（`E:/news/.local/wp7/`）：`vitest-final.log`、`e2e-p0-after.log`、`e2e-final.log`、`e2e-matrix-primary.log`、`e2e-wp7-regression.log`、`e2e-wp7-a11y.log`、`e2e-wp7-j1.log`、`e2e-wp7-states.log`。
- 性能证据：`cold-baseline-login.json`、`cold-baseline-home.json`、`cold-after-login.json`、`cold-after-home.json`、`cold-final-login.json`、`cold-final-home.json`；dist 清单 `E:/news/.local/wp7/dist-after.txt` 与 `E:/news/.local/wp7-dist-baseline-20261231.txt`；测量脚本 `E:/insight-web/scripts/wp7-cold-cache.mjs`。
- 状态截图与运行时元数据：`E:/insight-web/e2e/evidence/wp7-states/<project>/`（8 个单元 × 10 PNG + runtime.json；共 80 PNG）。既有成功稿：`E:/insight-web/e2e/evidence/matrix/<project>/*.png`（本次仅 `chrome-desktop-1440x900` 重新生成）。
- 共享契约 fixtures：`E:/insight-web/tests/fixtures/contract/*`（既有，未改动）；WP7 新增 fixtures：`E:/insight-web/tests/fixtures/wp7/*`。
- 轨迹/失败现场：`E:/insight-web/e2e/.artifacts/`、`E:/insight-web/e2e/.artifacts-matrix/`（临时，可清理；最终全量运行 110 passed 无失败）。

## 11. 是否触碰生产

- 否。未向生产/公网发请求；未改生产配置/容器/数据库；未触发真实 LLM/embedding/队列；仅本地静态服务器、Playwright mock 与本地 Vite dev server（127.0.0.1 临时端口）。

---

## 12. 独立审查修复说明（2026-12-31 18:05，追加；覆盖/修正前文对应表述）

独立审查报告：`E:/news/docs/implementation-reports/wp7-web-review.md`（结论 FAIL：4 Must + 10 Should）。本轮按审查逐项修复并补回归测试；**§12 的门禁数字、状态模型覆盖与证据口径为最新结果**，与 §3.1/§4/§5 不一致处以本节为准。

### 12.1 Must 修复

| 编号 | 审查问题 | 修复内容 | 回归测试/证据 |
|---|---|---|---|
| M1 | 七态模型/权限态不完整：Home 缺权限态且 401/403 靠文案；Article 只有 3 态；Search 缺 refreshing 且权限态用文案正则、无登录引导 | 新增共享 [pageState.ts](E:/insight-web/src/utils/pageState.ts)：`PageState` 统一七态、`forbiddenStatusOf` 仅按 `HttpError.status`(401/403)、`forbiddenMessage/forbiddenHint`；Home 每个 BlockState 增结构化 `forbidden`，`blockState` 与页面 `homeState` 输出七态，顶部权限告警+重新登录/联系管理员，各块错误 UI 按权限态禁用重试；Article `articleState` 完整七态：403/401→权限态（隐藏旧详情、登录/联系管理员引导、无普通重试）、`refreshing`（保留旧详情刷新）、`partial`（标签/清单/同分类次要失败）、`empty`（无可展示内容）、`loaded`/`error`/`initialLoading`；Search `searchState` 使用七态：结构化权限态（不依赖后端文案，403「需要服务级 API Key」也能识别）+重新登录/联系管理员，同查询上下文内筛选/翻页刷新保留旧结果并标记 `refreshing`（新增旧结果保留文案），错误仍按既有回归在失败时清空旧结果。 | `tests/wp7HomeRegression` 新增 403/401 权限态；`tests/wp7ArticleRegression` 新增 403/401、refreshing、partial、empty 4 条；`tests/wp7SearchContract` 新增 403（后端文案不匹配）、401、refreshing 3 条；E2E `WP7-S2`（403 后端文案 `需要服务级 API Key`）、`WP7-A3`（详情 403）；全量 Vitest 514 通过，E2E 115 通过，axe 通过 |
| M2 | Home 公告块首次失败无独立错误/重试，只能全量刷新或等 5 分钟 | Home 模板新增 `articlesBlock.error && !loaded && !权限态` 的 `.block-error`（role=alert，文案「公告列表加载失败：…」）+「重试公告」按钮，只调用 `loadArticles(true)`；保留 stale 行重试；单测断言重试仅重发 `listArticles`，不重发推荐/待办/分类/统计。 | `tests/wp7HomeRegression` 新增「公告块首次失败显示独立错误 UI，重试只重发公告请求」；E2E `WP7-H2`（统计其它接口计数不变） |
| M3 | 收藏 DELETE 与翻页 GET 竞态导致总数重复扣减 | Profile 引入 `favoritesListEpoch`（每次列表加载开始递增）、`favoritesMutationActive`、`favoritesReconcilePending`：写操作开始时记录 epoch 与 `favoritesLoading`；完成时若期间有列表加载在途/启动/完成，则不本地过滤/扣减，标记对账，待所有写操作结束后按当前有效页重取服务端事实；仅无列表活动时才本地应用并按既有规则处理空页回退。 | `tests/wp7ProfileRegression` 新增「删除与翻页竞态：新页 GET 已含扣减后 DELETE 返回，不再二次扣总数」（断言总数保持 40、不出现 39、offset=20 重取≥2 次）；E2E `WP7-P4` 真实浏览器时序复现 |
| M4 | 已加载数据后翻页遇 401/403，旧列表与写操作仍可继续 | Profile 权限态生效时：隐藏工具栏/全选/批量确认、失败项重试、分页器与清空历史按钮；列表保留只读并显示「权限已失效，以下为上次加载结果（只读）…」；复选框/取消收藏按钮 disabled；`removeOne/removeFavorites/toggleSelect/toggleSelectAll/retryFailedFavorites/clearHistory/changePage` 全部增加权限态守卫，直接调用也不会发写请求；401 显示重新登录按钮，403 提示联系管理员。 | `tests/wp7ProfileRegression` 新增「已加载收藏后翻页遇 403」「已加载后遇 401」「已加载历史后翻页遇 403」；E2E `WP7-P5`（403 后只读、无工具栏/分页、取消按钮 disabled、无 DELETE 请求） |

### 12.2 Should 处理情况

| Should | 处理 | 说明/证据 |
|---|---|---|
| 1 Jobs `data-state` 未统一七态 | **已修** | `JobsView` 输出 `data-state=jobPageState`（统一七态：如 running→loaded、轮询在途→refreshing、partial/degraded→partial、failed/rejected→error、not-found→empty、401/403→forbidden），业务子状态保留在 `data-job-status`；新增 `wp7JobsRegression` 七态映射与 refreshing 用例；既有 E2E/axe 的 403 `data-state=forbidden` 仍通过 |
| 2 Profile 删除缺全局并发上限 | **已修** | 单条与批量共享全局 4 槽信号量（`acquireFavoriteSlot/releaseFavoriteSlot`），单一 `mapWithConcurrency` 之上再全局限流；新增单测「多条单条取消共享全局 4 并发上限」（6 个单条并发峰值=4、全部完成） |
| 3 `removeFavorite` 空响应当已移除 | **已修（收紧）** | 仅 `result?.removed === true` 确认移除；`false`/空响应/缺字段均保持原状态、不扣总数并列入失败项（Profile/Article 同步）；既有/新增测试 mock 改为显式 `{removed:true}`；新增 `removed` 缺失用例；E2E 默认 DELETE 改为真实后端形状 `{removed:true}` |
| 4 Search 权限态/登录引导 | **已修** | 见 M1：结构化 status + 登录/联系管理员 + 错误模板专属权限态区块 |
| 5 Home 空态与重复告警 | **部分修** | 已修重复告警：有旧数据的 stale 刷新不再叠加顶部汇总，只保留区块级「更新失败，显示上次结果」+ 重试；顶部汇总仅用于首次无数据失败；权限态使用独立告警。**待办/分类分布 `loaded && empty` 仍不渲染空区块**：既有 P0 E2E `C02/C10` 明确断言空数据时无 `.todo/.dist` 区块，保持既有验收；空态可由 `homeState=empty`（页面 data-state）与顶部无错误展示识别，如需新增空区块需同步修订 P0 用例 |
| 6 `refreshNow` 在 `stop('user')` 后无效 | **已修** | `useJobPolling.refreshNow` 对 `stopped` 但非阻断原因（user/network/timeout 等且非 hidden）恢复 `phase='polling'` 后再发起请求；新增单测 `stop('user')` 后 refresh 真正重发并到达终态 |
| 7 Article TOC 定时器清理不完整 | **已修** | 新增 `clearTocScrollLock()`，在 `load()` 开始（含切文章/刷新）与 `onBeforeUnmount` 清理定时器并复位 lock；`buildToc`/滚动回调维持锁定逻辑 |
| 8 失败项随分页清空但文案仍保留 | **已修** | `loadFavorites` 成功时裁剪失败项；若原有失败项被全部裁掉，同步清空 `favoriteActionMessage`；失败项仍保留当前页可见条目的重试 |
| 9 测试覆盖缺口 | **已补** | Vitest 495→**514**（+19）：Profile 6（竞态、403、401、history-403、removed 缺失、全局并发）、Home 3（公告首次失败重试、403、401）、Article 4（403/401、refreshing、partial、empty）、Search 3（403 文案不匹配、401、refreshing）、Jobs 3（七态映射、refreshing、stop(user) refresh）；E2E 110→**115**（+5：`WP7-P4/P5/H2/S2/A3`）；更新了受严格 removed/状态模型/选择器影响的既有用例（F11/F12/G01/B12、P1/H1 等） |
| 10 `element.css` 缩进不一致 | **已修** | `element.css` 18–21 行 1 空格缩进修正为 2 空格（未用 `--fix` 批量改其他文件） |

### 12.3 审查报告 §6 口径澄清

- `tokens.css` 中 `--color-primary/success/warning/error/text-muted/text-disabled` 等对比度调整与 `element.css` 中 `--el-color-info` 等映射**在 WP7 开工前就已存在于工作区 dirty 改动**（WP0 基线已把两文件列在 49 个已跟踪修改内；WP7 首次读取即为此值）。WP7 对 `tokens.css` 仅改注释空行与 `#666666`→`#666`，对 `element.css` 仅新增主色 link/text hover 对比度覆盖块与修正 4 行缩进。
- §3.1 早期把 Home/Article/Jobs/Search 的 `data-state` 一并列为「已验证七态」不够准确；本轮修复后 Home/Article/Jobs/Search/Profile 均明确输出七态模型（Admin/Category/Login 仍不在 WP7 范围，未加 `data-state`）。Search 明确保留「失败清空旧结果」既有回归，同查询上下文刷新新增 `refreshing` 保留旧结果。

### 12.4 审查修复后最终门禁与证据（2026-12-31 18:00–18:05）

| 命令 | 实际结果 | 证据 |
|---|---|---|
| `npm run test` | **37 files / 514 tests passed**，exit 0 | `E:/news/.local/wp7/vitest-review-fix.log` |
| `npm run typecheck` | exit 0 | 命令输出 |
| 只读 ESLint `node_modules/.bin/eslint . --ext .ts,.vue` | exit 0（未运行带 `--fix` 的 `npm run lint`） | 命令输出 |
| 只读 stylelint `npm run lint:style` | exit 0，0 errors / 0 warnings | 命令输出 |
| `VITE_BASE=/insight/ VITE_API_BASE_URL=/insight/api npm run build` | exit 0；仅 echarts >500KB 懒加载块警告；dist 共 79 文件（assets 77），较上版 78/76 因新增共享 `pageState` 等少量代码增长 | `E:/news/.local/wp7/dist-after.txt` |
| 默认 Playwright 全量（P0 97 + WP7 回归 13 + WP7 axe 5） | **115 passed（2.4m）**，exit 0 | `E:/news/.local/wp7/e2e-review-fix.log` |
| 状态截图矩阵（8 单元：chrome 1440/1920/2560/zoom125/zoom150/mobile390 + edge desktop1440/mobile390） | **8/8 单元通过**，重新生成 80 PNG + runtime.json；修复后 TOC 锁定 500ms 解锁重算在 1920/2560 单元验证通过 | `E:/news/.local/wp7/e2e-wp7-states-review-fix.log`、`e2e/evidence/wp7-states/` |
| 矩阵主单元 `chrome-desktop-1440x900 -g "\[MATRIX\]"` | **4 passed**（成功稿重生成、8 路由 axe、手写语义/焦点/溢出） | `E:/news/.local/wp7/e2e-matrix-primary-review-fix.log` |
| 冷缓存复测（构建后） | 登录总传输 **173KB**（JS 155/解码 405，CSS 解码 82，appMounted 215/155ms）；首页总传输 **182KB**（JS 157/解码 402，CSS 解码 93，39 资源，appMounted 340/278ms） | `E:/news/.local/wp7/cold-review-fix-{login,home}.json` |

### 12.5 修复后仍未验证/保留项

1. **真实隔离后端契约 E2E 仍未运行**：未启动 `news-insight` disposable staging DB；本轮新增/更新均为 mock 契约 E2E + 共享 fixtures；登录/列表/详情/搜索截断/收藏 add/remove/批量 removed/权限过期/job submit-status-paused-resume/管理员读写真实联调待 WP9/后端就绪。
2. **全量 12 投影矩阵未跑**：仅 matrix 主单元 4 条 + 状态矩阵 8 个单元；edge 1920/2560/zoom125/zoom150 与 chrome/edge 全量 p0 交叉投影未跑（`npm run test:e2e:matrix` 未执行）。
3. **Home 待办/分类分布空态区块**按 Should-5 未新增（需同步修订既有 P0 C02/C10 断言，见 §12.2）。
4. **真实 Nginx/HTTP2、弱网、Lighthouse/TTI、真实 125%/150% 浏览器缩放、覆盖率 `test:coverage`、Prettier `format:check`、G10 作业提交 UI、通知/管理员写操作真实联调**仍未验证/未做；`npm run lint`（带 `--fix`）按要求未运行。
5. **dist 已重建未提交**（旧 dist 被覆盖，旧/新哈希清单与基线冷缓存 JSON 保留于 `E:/news/.local/wp7/`）；回滚方式仍为撤销源码/配置改动后重建。
