# WP9 Web Playwright E2E 实施报告（P0 清单 ≥80 条）

- 实施时间：2026-12-31 00:00–00:36（Asia/Shanghai）；最终全量运行 00:33–00:35
- 加固时间（task-34）：2026-12-31 00:52–01:08（Asia/Shanghai）；加固后连续两次全量运行 00:55–00:59
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-28`（初始 E2E，已完成）、`task-34`（E2E 加固，已完成）、`task-39`（隔离守卫生效修复 M-1/F-S1，已完成；加固后最终运行 01:19–01:22）
- 实施仓库：`E:\insight-web`（Vue 3 + TS + Vite；真实浏览器为系统 Chrome，非下载的 Playwright 浏览器）
- 参照：`wp9-client-audit.md` §6.2（96 条 P0 E2E 清单）、`wp9-implementation-report.md`、`wp9-review.md`、`wp9-review-addendum.md`（A-S1/A-S2 加固项）、`wp9-review-final.md`（M-1/F-S1/F-S3）、`E:\news\docs\implementation-reports\wp9-contract\`（共享契约 fixture）
- 约束执行：未执行任何 git commit/push/stash/reset/clean；未修改 `E:\news-insight`、`E:\newsdocker\v3`、`.env`、密钥；未修改 `E:\insight-web\src` 或 `tests` 既有业务/测试源码（仅新增 `e2e/`、`playwright.config.ts`，修改 `package.json`/`package-lock.json`）；保留既有未提交改动（含 wp9-client 的 M-1/sharedRequest 修复），最终 E2E 是在当前工作区（含这些并行改动）上执行并全绿。

## 1. 结论

| 项目 | 结果 |
|---|---|
| E2E 用例数 | **97 条**（全部为真实浏览器 + 真实 Vite dev server + 逐条断言的 Playwright 测试，0 跳过） |
| 全量运行（task-39 最终修复后连续两次） | `npm run test:e2e` 两次均 **97 passed (1.7m)**，exit 0；run1：expected 97 / unexpected 0 / flaky 0 / skipped 0 / duration 100399 ms（墙钟 102.2s）；run2：同五项、duration 101250 ms（墙钟 103.0s）；run2 结果保存在 `results.json`（Playwright 每次运行开始清空 outputDir，run1 统计取自其运行期 JSON，随后被 run2 覆盖）。此前 task-34 加固后两次为 97/0/0/0（duration 108766/105085 ms） |
| 浏览器 | 系统 **Google Chrome 159.0.8154.113**（`channel: 'chrome'`，headless）；另确认系统 Edge 159.0.4402.78 可用，未在本次主跑中使用 |
| Playwright | `@playwright/test@1.66.1`（精确版本 devDependency；`PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1` 安装，未下载浏览器二进制） |
| Node / npm | Node v26.15.0 / npm 11.2.1 |
| 清单覆盖 | 审计 96 条中覆盖 **95 条**（A01–A14、B01–B12、C01–C10、D01–D12、E01–E18、F01–F18、G01–G09、G11、G12）；**G10 未覆盖**（见 §5），另含 2 条扩展用例（G09-timeout 真实 10s 超时、G11b 轮询生命周期）→ 97 条 |
| 回归门禁（加固后） | `npm run test` 31 文件 / **456 passed**，exit 0；`npm run lint`（全仓 `eslint . --ext .ts,.vue --fix`）exit 0、0 error/0 warning；`npx eslint . --ext .ts,.vue` 只读校验 exit 0；`npm run typecheck` exit 0；`npm run build` exit 0（仅既有 chunk 体积提示） |
| 外部网络（task-39 最终修复） | 无真实后端/外网请求：**API mock 严格限定 E2E origin**（`127.0.0.1`/`localhost:${port}` 的 `/api/**`，含非 v1 路径；同源未匹配返回 599 + `unmatched`，不转发 Vite 代理）；**external 拦截后注册（Playwright 先执行）并覆盖所有非 E2E origin 的 http(s)（含外站 `/api/**`）**：记录到 `externalRequests` 并 abort；**全局 auto fixture 在每个用例后断言 `unmatched==[]` 且 `externalRequests==[]`，缺失 MockApi 时直接抛错**；负向探针已验证外站 `/api/v1/x` 被拦截并失败、同源未 mock `/api` 599 并失败、缺失 MockApi 失败；无生产地址、无真实 LLM |

## 2. 新增/修改文件

| 文件 | 说明 |
|---|---|
| `E:\insight-web\package.json` | 新增 `"test:e2e": "playwright test"`；`devDependencies` 新增精确版本 `@playwright/test: 1.66.1` |
| `E:\insight-web\package-lock.json` | npm 安装同步的 lock（新增 3 个包：@playwright/test、playwright、playwright-core） |
| `E:\insight-web\playwright.config.ts` | 清全部大小写代理变量与 `NODE_USE_ENV_PROXY`；`testDir: ./e2e`；`workers: 4`；`timeout: 45s`；`expect.timeout: 8s`；`channel: chrome`；`locale zh-CN`；`timezoneId Asia/Shanghai`；`baseURL 127.0.0.1:4317`；webServer 自启 `npm run dev -- --port 4317 --strictPort --host 127.0.0.1`；`reporter: [list, json→e2e/.artifacts/results.json]`；`trace: retain-on-failure`、`screenshot: only-on-failure`、`video: off`、`outputDir: e2e/.artifacts`；Chromium 启动参数 `--no-proxy-server` |
| `e2e/support/mock-api.ts` | 单 catch-all 的 API 路由器：匹配 `GET/POST/...` + path 正则、记录每次请求（method/path/url/query/body/status/unmatched/**receivedAt** 时间戳）、默认合成响应（auth/me、notifications、tags/sources/industries/categories、articles、checklist、search、dashboard、profile、admin、jobs）；支持延迟、abort 网络错误、原始 body、非 JSON、状态码、响应头；支持共享契约 fixture（`contractError`/`contractOk`）；API mock 路由**仅限 E2E origin**（`^https?://(?:127\.0\.0\.1|localhost):${port}/api(?:/|$)`）；未 mock 的同源 `/api/*` 返回 599 并标记 unmatched（全局断言失败），不会触达 Vite 代理/真实后端；external 拦截路由**后注册（Playwright 后注册先执行）**且不限定路径，覆盖所有非 E2E origin 的 http(s)（含外站 `/api/**`），abort 并记入 `externalRequests` |
| `e2e/support/test.ts`（加固新增） | 共享 `test`/`expect`：注册 auto fixture `isolationGuard`，每个用例结束后断言 `unmatched == []`（含 599/598）且 `externalRequests == []`，否则该用例失败；**若用例未调用 `mockApi(page)`（`getMockApi` 为空）直接 throw，不再静默 return 绕过守卫**；7 个 spec 统一从 `./support/test` 导入 |
| `e2e/negative/isolation-negative.negative.ts` + `playwright.negative.config.ts`（task-39 新增） | 独立负向探针（文件名不以 `.spec.ts` 结尾，**不进入官方 `npm run test:e2e`**）：① 外站 `https://example.invalid/api/v1/x` 被 external 拦截/记录并使全局守卫失败；② 同源未 mock `/api/v2/unmocked-probe` 返回 599 + unmatched 并使全局守卫失败；③ 未调用 `mockApi` 的守卫用例直接失败。用 `npx playwright test --config=e2e/negative/playwright.negative.config.ts` 运行，预期 3 failed、exit 1（验证守卫有效） |
| `e2e/support/contract.ts` | 读取 `tests/fixtures/contract/*.json` 共享契约 fixture（错误与 job 状态） |
| `e2e/support/data.ts` | 合成数据工厂：用户/管理员/临时密码用户、合成 token（`e2e-fake-token-*`）、分类/来源/行业/标签、文章列表/详情/清单/抽取值、搜索 payload/groups、推荐/待办/通知、job 模型；日期统一按 Asia/Shanghai 生成 |
| `e2e/support/actions.ts` | `loginAs`（localStorage 写入合成 token/user 后打开目标 URL）、`loginViaForm`、`logoutViaNav`、`storageSnapshot` 等；不输出 token/密码/正文 |
| `e2e/p0-auth.spec.ts` | A01–A14，14 条 |
| `e2e/p0-shell.spec.ts` | B01–B12，12 条 |
| `e2e/p0-home.spec.ts` | C01–C10，10 条 |
| `e2e/p0-category.spec.ts` | D01–D12，12 条 |
| `e2e/p0-search.spec.ts` | E01–E18，18 条 |
| `e2e/p0-article.spec.ts` | F01–F18，18 条 |
| `e2e/p0-contract-resilience.spec.ts` | G01–G09、G09-timeout、G11a/G11b、G12，13 条 |
| `E:\insight-web\e2e\.artifacts\results.json` | task-39 最终修复后第 2 次全量运行 JSON（97 expected / 0 unexpected / 0 flaky / 0 skipped，duration 101250 ms）与 `.last-run.json`；全绿所以无失败 trace/截图。Playwright 每次运行开始会清空 outputDir，第 1 次运行同为 97/0/0/0、duration 100399 ms（运行期实测） |

> 说明：未修改 `src/`、`tests/`、`eslint.config.js`、`tsconfig.json`、`vite.config.ts`、`.gitignore`。`playwright.config.ts` 由 Playwright 自动加载，不需要加入 tsconfig；E2E 文件在 `e2e/` 下，Vitest 仍只收集 `tests/**/*.spec.ts`（437→456 条为 wp9-client 并行新增，非本次 E2E 影响）。

## 3. 测试清单与关键真实断言

所有用例的共同约束：
- 每个测试用 `mockApi(page)` 注册 `/api/**` 路由器，但**仅限 E2E origin**（`127.0.0.1`/`localhost:${port}`）：同源未显式 mock 的 `/api/*` 返回 599 并记录 `unmatched`；非 E2E origin 的**全部** http(s) 请求（含外站 `/api/**`）由后注册（先执行）的 external 路由 abort 并记入 `externalRequests`；`./support/test` 的全局 auto fixture 在每个用例后断言两者为空、未调用 `mockApi` 直接抛错，**任何真实后端/外网/未 mock 请求都会使测试失败**。
- 会话通过 localStorage 合成 token/user 注入（`insight-web.auth.token` / `insight-web.auth.user`），或通过真实登录表单走 `POST /api/v1/auth/login` mock（不出现真实账号/密码/token）。
- 每条用例都断言可观察 UI 结果、URL/localStorage 状态，以及至少一项请求参数/次数/时序/响应行为；无空断言、无仅“元素存在”凑数。

### 3.1 A 登录与会话（`e2e/p0-auth.spec.ts`，14 条：A01–A14）
- A01 登录成功：表单提交→保存会话→跳首页→导航显示用户名；登录请求 body 断言。
- A02 空账号/空密码：Element Plus 校验提示、POST 次数 0、按钮不进入 loading。
- A03 401 密码错误：后端消息展示、失败次数写入 lock localStorage（failed=1）、未锁定、POST 1 次。
- A04 连续 5 次失败：第 5 次 423→锁定 15 分钟倒计时/禁用/本地解锁时间≈15min；锁定期间程序化提交也不发请求（POST 仍 5 次）。
- A05 服务端 423 指定解锁时刻（now+20min）：按服务端时间锁定（>18min）、显示 20 分钟、禁用。
- A06 登录网络异常（route abort）：提示“网络异常”、不消耗失败次数、可重试成功（POST 2 次）。
- A07 临时密码账号：登录→强制 `/profile?tab=password`；访问 /category、/search 被守卫拦截回改密页。
- A08 管理员入口：普通入口登录管理员被引导且清会话；/admin-login 管理员进入控制台（5 项侧栏）；/admin-login 普通用户被拒且无会话。
- A09 redirect 安全：站内 `/category?cat=...` 保留；外站 https、协议相对 //、/login、/admin-login 回退首页；无外部请求。
- A10 防重复提交：延迟登录下点击+Enter+requestSubmit 只发 1 次 POST，按钮 loading 文案“登录中”。
- A11 退出：清 token/user/用户搜索历史（含旧设备级键）；浏览器后退回登录页，不能进入受保护页。
- A12 业务请求 401：仅广播 1 次 `insight:unauthorized`、清会话、带 redirect=/category 跳登录、401 不重试且不循环。
- A13 旧 token 迟到 401：A 的 `/auth/me` 延迟 401 到达前已退出并登录 B；旧 401 不清 B 会话、不跳转。
- A14 A→B 隔离：搜索历史、收藏、浏览历史、通知角标/列表、个性化偏好均不显示 A 的数据；A 的 history key 被清。

### 3.2 B 全局导航与外壳（`e2e/p0-shell.spec.ts`，12 条：B01–B12）
- B01 侧栏 4/5 项、当前路由高亮（aria-current）。
- B02 `/search` 高亮、`/searchfoo` 不点亮且显示 404 页。
- B03 首 Tab skip-link、Enter 焦点落到 `#main-content`。
- B04 全局搜索 Enter 跳转 `/search?q=...`；IME Enter（isComposing+keyCode 229）不提交。
- B05 铃铛未读数来自 `meta.unread`（5，与 items/read 状态无关），打开加载 2 条。
- B06 60s 定时轮询、hidden 跳过、回前台立即刷新、卸载后不再请求（`page.clock`）。
- B07 点击未读通知乐观已读并跳详情，不等待标记接口（接口延迟 500ms 且 500 失败）；跳转保留。
- B08 全部已读：角标归零、列表全已读；迟到的轮询响应（延迟 900ms）不冲回角标。
- B09 通知竞态：先发慢响应（unread 5） vs 后发快响应（unread 1）→ 最终显示 1。
- B10 铃铛 aria-expanded、Esc/外部点击关闭并归还焦点。
- B11 390×844 窄视口：侧栏改底部 fixed 导航、无横向溢出、键盘 Enter 可触发筛选并写 URL。
- B12 并发请求单条全局进度条、完成后归零；慢请求在途时切页卸载无 pageerror、进度条最终消失。

### 3.3 C 首页（`e2e/p0-home.spec.ts`，10 条：C01–C10）
- C01 首次加载骨架→5 个数据块（3 卡/推荐 10/待办 5/分类分布/快捷入口），数值断言 2篇/2篇/12项。
- C02 今日新增只数当日、近 7 天含今天不含第 7 天；空表（articles/stats/categories 均空）显示 0 与推荐空态。
- C03 value_band 优先（high 但分低仍计；low 但 95 分不计）；无 band 回退：0.8/0.795→80 计高、0.79 不计。
- C04 待办请求 limit=5、总数取 meta.total=12、展示 5 条、待办链接与“待办卡→/category?cat=project_application”跳转。
- C05 推荐请求 limit=10；personalized=true/false 文案切换（同一对象状态切换后 reload）。
- C06 仅推荐失败：错误提示含“推荐”、其他块正常、待办/分布仍展示；公告列表失败：今日/高价值卡显示“—”占位而非 0，待办卡仍有值。
- C07 全部失败：错误块名齐全、无“数据更新于”、3 卡占位；`page.clock.fastForward(5min)` 后自动刷新恢复并显示更新时间。
- C08 5 分钟自动刷新：299999ms 不触发、达 5 分钟触发 +1 次；离开首页后 5 分钟不再请求公告。
- C09 刷新不重叠：慢刷新在途时下一次 tick 不叠加请求；卸载后重进新快数据不被旧慢响应覆盖（将 Home 的 300000ms 间隔在测试页内替换为 800ms 加速验证，未改源码）。
- C10 空数据：0 值、合理空态、无错误、无 pageerror、无外部请求。

### 3.4 D 分类浏览（`e2e/p0-category.spec.ts`，12 条：D01–D12）
- D01 默认请求 category 缺省、sort=published_desc、limit=10、offset=0，tab=全部、共 25 条、第 1/3 页。
- D02 四 Tab 文案/顺序与 category/tab URL/请求参数；点全部不带 category。
- D03 二级大类 chip 人才申报直达、四 Tab 均不高亮、点 Tab 后 chip 同步高亮。
- D04 发布单位多选重复 source 参数、取消一个只保留另一个、不影响其他筛选。
- D05 行业单选：切换替换、再次点击取消、URL/摘要同步。
- D06 固定 2026-01-03 验证近 7 天跨年窗口（2025-12-28~2026-01-03）与近 30 天；自定义日期输入起止；键盘清空日期后参数被移除（null 归一）。
- D07 倒置区间：不请求文章、显示错误、无结果/分页/空态。
- D08 四种排序映射；旧 relevance_desc/relevance_score_desc 归一价值降序；confidence_desc 回落默认。
- D09 翻页 offset、切 20/50 条回第 1 页并改 limit/offset；page=9 越界先请求 offset=80 再自动回第 3 页 offset=20 并显示 5 条。
- D10 带多筛选/排序/来源/行业/7d/page/size 直达；切 Tab 写 URL 且仅 1 次请求；后退/前进各恢复状态并仅 1 次请求；刷新还原状态仅 +1 次。
- D11 空结果态、筛选摘要；点“重置筛选”清参数重新请求并恢复列表。
- D12 400 失败态“重试”恢复；慢的“全部”请求与快的“政策”请求竞态，只显示新结果。

### 3.5 E 信息检索（`e2e/p0-search.spec.ts`，18 条：E01–E18）
- E01 初始无 /search、/articles 请求；8 个热词；历史仅取前 10 条（12 条输入截为 10）。
- E02 请求 q/per_category=100/include_body=false/sort=relevance、无多余筛选；groups/cards/状态行/命中标签/耗时/命中词/仅高价值摘要/分类标签断言。
- E03 纯空格不请求、无 q、保持引导态；前后空格 trim 后正确提交。
- E04 清除退出检索态、清 q/high、无新请求、high 复选框未选且禁用；超长输入被 maxlength 限制为 100 并只提交 100 字。
- E05 建议最多 8 条（10 历史+热词前缀）；↑↓/Esc；IME Enter 不选中不提交，真实 Enter 选中并检索；Tab 失焦关闭建议、焦点离开输入框。
- E06 历史去重提升、最多 10 条、持久化 reload、清空历史后 localStorage=[] 且建议不再出现历史词。
- E07 A 历史在 B 登录后不可见；A 的 key 被清；B 搜索写入 B 的命名空间；无设备级残留。
- E08 多分类重复 category 参数、结果随选择过滤、URL 参数同步、aria-pressed 正确。
- E09 浏览模式走 /articles（category/limit/offset/sort=published_desc），不请求 /search；相关度排序按钮禁用、最新发布选中；翻页 offset=10。
- E10 浏览模式多选大类收敛第一个并显示提示；摘要/请求一致；后续点选写 URL 为单值。
- E11 来源多选（重复参数）+行业单选/切换/取消；q 保留；未选来源时不传 source。
- E12 7d/30d 日期参数；倒置自定义区间不发请求、不显示分页/结果、显示错误；合法自定义区间参数正确。
- E13 high=1 → value_band=high 且无 min_relevance；无关键词时复选框禁用未选、无搜索请求；选大类后 URL 清掉 high。
- E14 三种排序参数映射；relevance 默认时 URL 省略 sort；浏览模式禁用相关度并降级 published_desc。
- E15 分组合并顺序保持、total=15 与加载 5 条/“当前展示前 5 条”/分页按已加载计算。
- E16 truncated 提示“结果可能不完整”；undated_excluded=3 提示“另有 3 篇无发布时间未计入”。
- E17 25 条数据：page=2 直达 10 条；page=3 5 条；切 20 条回第 1 页并显示 20 条（本地分页不新增请求）；page=9 深链收敛第 3 页且只 1 次搜索请求。
- E18 空结果态；400 错误态清空旧结果/分页、可重试恢复；慢旧词 vs 快新词竞态只保留新结果。

### 3.6 F 公告详情与清单（`e2e/p0-article.spec.ts`，18 条：F01–F18）
- F01 特殊 id `art/special 01`（URL 编码 `%2F`+`%20`）请求路径正确；骨架→标题/头部/正文。
- F02 40401 错误态/重新加载/不渲染空正文；重试成功后渲染。
- F03 头部来源中文名、墙钟时间、分类、价值分/分类置信度、字数、原文链接；published_at 缺失回退 UTC 并换算东八区。
- F04 value_band=high 时低分也展示 AI 摘要；value_band=low 时高分也不展示摘要但关键信息仍在、徽标为低档。
- F05 项目申报 10 个字段顺序、已核验/待核验/置信度、8 个缺失项“未提取到”；行业政策空抽取 9 个字段全“未提取到”。
- F06 长字段截断省略号/完整值在 title/无横向溢出。
- F07 body_html 渲染、3 个目录项、标题锚点 id；点目录“联系方式”后滚动定位并产生滚动。
- F08 无 body_html 时 MarkdownIt 转义脚本/事件属性（无 img/script 节点、`window.__xss` 未定义、显示字面量），Markdown 加粗/链接正常。
- F09 标签词表中文名+未知标签退 id+置信度+title 依据；词表 400 失败时正文仍渲染、标签退 id。
- F10 相关公告请求 category/limit=6/sort=published_desc；排除自身取 5；无分类不请求；失败静默不渲染。
- F11 收藏初始态、POST body、204 空响应、快速重复点击只 1 次 POST、已收藏 aria-pressed、取消收藏 DELETE 路径。
- F12 收藏 503：内联错误、状态不翻转、POST 不重试（1 次）；恢复后重试成功并清错误。
- F13 项目申报触发 GET checklist 并展示说明；非项目文章不请求、不显示区块。
- F14 checklist 40402 视为无清单无错误；40401 与裸 404 均在卡片显示错误且正文仍在。
- F15 管理员首生成 force=false、已有清单重新生成 force=true 并替换；普通用户无重新生成按钮仅查看/下载/弹窗；空清单可重新生成。
- F16 连点只 1 次 POST；生成中切换文章丢弃旧响应（旧清单文案不出现）；迟到初始 GET 404 不清新生成清单。
- F17 生成失败 40901/503 消息内联显示、页面与正文不回退、按钮可再次操作（POST 2 次）。
- F18 弹窗展示标题/条目/依据/原文依据/建议步骤/已核验/待核验；关闭弹窗；下载 txt 文件名与内容包含标题、来源、原文 URL、两条条目。

### 3.7 G 契约、弱网与作业状态（`e2e/p0-contract-resilience.spec.ts`，13 条）
- G01 成功信封解包与 meta 分页（25 条/3 页）；收藏 POST 返回 204 空 body 不崩并更新状态。
- G02 HTTP 200 + code=40001：展示业务消息、不重试（1 次）。
- G03 旧 `{error:{code,message,details}}` 形状：文章 404 保留消息；checklist `checklist_not_found` 机器码按无清单处理、不报错。
- G04 422 契约 fixture：保留 msg/details（details 在 HttpError 内可从 fixture 验证）、POST 不重试、修正后可重交成功。
- G05 401 不重试并清会话+redirect；403 不重试展示无权限、不误清会话、停留 /category。
- G06 404 业务码区分：文章 40401 错误+重试；清单 40402 空态；job 40403 停止轮询并显示过期文案。
- G07 40901 锁与 40902 不适用分别展示不同可读消息；正文保留、按钮可再次操作。
- G08（加固后无墙钟阈值）：429+Retry-After:1 两次 mock 请求的 `receivedAt` 间隔 ≥900ms 且 <10s，最终成功（2 次）；503+Retry-After:1 同样用请求时间戳间隔验证；429 无 Retry-After 断言恰好 1 次请求（错误态可见后再等 1.2s 仍为 1 次，不重打）；Retry-After:40 超过 30s 上限：错误态在默认 8s 期望超时内可见（若等待 40s 则测试超时失败），且等 1.2s 后仍仅 1 次请求。
- G09 GET 断网恰好 3 次请求（首败+2 重试），用第 1→3 次请求 `receivedAt` 间隔 ≥1100ms 证明指数退避（不以 page.goto 墙钟计时）；错误后进度条归零；手动重试成功；POST 登录断网只 1 次不重放、重试成功。
- G09-timeout（扩展）：真实 10s XHR 超时归为“请求超时”，按钮恢复可点，再点成功。
- G11a 共享 fixture 驱动：queued→running(progress/attempts 文案)→succeeded+partial（显示“部分完成（成功 4 / 失败 1）”+错误说明，终态停止）；degraded 显示“已降级完成（功能受限）”；预算延迟 queued 显示“排队等待重试/约 57 秒/LLM 预算已达硬上限”且不显示失败；failed 显示 category+message，终态停止。
- G11b job 轮询生命周期：hidden 暂停（不再请求）、visible 立即补拉、卸载取消在途/定时器且无 pageerror。
- G12 点击“停止刷新”显示暂停提示、保留 job id、不再请求；点“立即刷新”恢复请求；普通用户访问 /jobs 被守卫送 /403 且不请求 jobs、不显示管理/作业菜单；job GET 403 停止轮询并显示无权限说明。

## 4. 实测结果与复现

### 4.1 最终修复（task-39）后连续两次全量 E2E（清代理）

命令（两次运行前均清理代理变量）：

```powershell
cd E:\insight-web
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy,Env:NODE_USE_ENV_PROXY -ErrorAction SilentlyContinue
npm.cmd run test:e2e
```

| 运行 | 输出 | Playwright JSON（expected / unexpected / skipped / flaky / duration） | 命令墙钟 | 结果文件 |
|---|---|---|---|---|
| task-39 run #1（01:19–01:21） | `97 passed (1.7m)`，exit 0 | 97 / 0 / 0 / 0 / 100399 ms | 102.2s（4 workers，含 Vite 启动） | 运行期 JSON（随后被 run2 清空 outputDir；统计已记录） |
| task-39 run #2（01:21–01:23） | `97 passed (1.7m)`，exit 0 | 97 / 0 / 0 / 0 / 101250 ms | 103.0s（4 workers，含 Vite 启动） | `e2e/.artifacts/results.json` |
| task-34 历史（00:55–00:59） | `97 passed (1.8m)` ×2，exit 0 | 两次 97 / 0 / 0 / 0；108766 / 105085 ms | 110.7s / 107.0s | 已被后续运行替换 |
| task-28 历史（00:33–00:35） | `97 passed (1.9m)`，exit 0 | 97 / 0 / 0 / 0 / 109821 ms | 113.6s | 已被后续运行替换 |

- 浏览器：Chrome 159.0.8154.113（headless，channel chrome）；启动验证 `chromium.launch({channel:'chrome'})` 返回 `159.0.8154.113`、`setContent` 读回 `ok`；未下载 Playwright 浏览器。
- task-39 两次运行均 97/97 通过、无 flaky、无重试（config `retries:0`）；每次运行全部 97 条用例均经过全局隔离守卫（unmatched=0 / externalRequests=0）；官方 testMatch 仅匹配 `**/*.spec.ts`，`e2e/negative/*.negative.ts` 负向探针不进入官方计数。

### 4.2 回归门禁（加固后，清代理）

```powershell
cd E:\insight-web
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy,Env:NODE_USE_ENV_PROXY -ErrorAction SilentlyContinue
npm.cmd run test          # Test Files 31 passed (31); Tests 456 passed (456); exit 0
npm.cmd run lint          # eslint . --ext .ts,.vue --fix（全仓，含 e2e + playwright.config.ts）；exit 0，无 error/warning
npx.cmd eslint . --ext .ts,.vue   # 只读复核全仓；exit 0
npm.cmd run typecheck     # exit 0（无输出）
npm.cmd run build         # exit 0（built in 1.08s；仅既有 >500kB chunk 提示）
```

| 命令 | 真实结果 |
|---|---|
| `npm run test` | 31 test files / **456 tests passed**，exit 0（Duration 13.50s；含 wp9-client 并行新增单测） |
| `npm run lint`（全仓） | exit 0，无输出（0 error / 0 warning）；执行前后本次相关文件 `e2e/`、`playwright.config.ts`、`package*.json` 状态未变化 |
| `npx eslint . --ext .ts,.vue`（只读复核） | exit 0 |
| `npm run typecheck` | exit 0 |
| `npm run build` | exit 0（仅既有 chunk 体积提示） |

### 4.3 加固项验证（task-34，对应 wp9-review-addendum A-S1/A-S2）

| 加固项 | 实施 | 验证证据 |
|---|---|---|
| A-S1 G08 去墙钟阈值抖动 | 删除 G08 中所有基于 `page.goto` 前后墙钟的 `<1500ms` 阈值（原 no-header/overCap 两处）。`MockApi` 为每条请求记录 Node 侧 `receivedAt`；429/503 Retry-After:1 改断言两次请求的 `receivedAt` 间隔 ≥900ms 且 <10s；429 无头与 Retry-After:40 改为断言请求次数恰为 1、错误态在默认 8s 期望超时内可见（若误等 40s 会失败）、错误出现后再等 1.2s 请求次数仍为 1（不重试）。顺带将 G09 GET 三次重试的退避也从 page.goto 墙钟改为第 1→3 次请求 `receivedAt` 间隔 ≥1100ms + 恰好 3 次请求。 | 代码审查 `e2e/p0-contract-resilience.spec.ts` G08/G09；加固后 resilience 套件单跑 13 passed（26.5s）；随后两次全量 97/97 通过（G08/G09 无失败、无重试） |
| A-S2 路由覆盖与全局隔离断言（task-34 首次加固；其中“任意源 /api 路由”在 task-39 被修正，见 §4.4） | `mock-api.ts` 路由由 `**/api/v1/**` 扩大为覆盖 `/api/**`（不会误拦 Vite 的 `/src/api/*.ts` 模块）；未匹配 `/api/*` 返回 599 并标记 `unmatched`，不再可能落到 Vite 代理；非 E2E origin 的 http(s) 请求 abort 并记入 `externalRequests`；新增 `e2e/support/test.ts` auto fixture，在每条用例结束后断言 `unmatched==[]` 且 `externalRequests==[]`，7 个 spec 全部改用该 `test`。 | task-34 临时探针验证后已删除；最终固定探针见 §4.4 与 `e2e/negative/`。 |
| A-S2 全仓 lint 保持 0 error | 新增 `e2e/support/test.ts`、`receivedAt` 字段与所有改动均通过 ESLint（无 unused、无 any）。 | `npm run lint` 全仓 exit 0；只读 `eslint . --ext .ts,.vue` exit 0 |

> 备注：加固仅改动 `E:\insight-web\e2e/`（`support/mock-api.ts`、新增 `support/test.ts`、7 个 spec 的导入与 G08/G09 断言）与本报告；未改 `playwright.config.ts`（无需改）、未改 `src/`、`tests/`、Android 或后端；未提交。

### 4.4 隔离守卫 M-1/F-S1 最终修复验证（task-39，对应 wp9-review-final）

| 项目 | 修复与证据 |
|---|---|
| M-1 外站 `/api/**` 绕过 | `mock-api.ts` 的 API mock 正则改为**仅匹配 E2E origin**：`^https?://(?:127\.0\.0\.1|localhost):${port}/api(?:/|$)`；external 拦截路由**改为后注册（Playwright 后注册先执行）**，正则 `^https?://(?!(?:127\.0\.0\.1|localhost):${port}(?:/|$))` 不限定路径，覆盖所有非 E2E origin 的 http(s)（含外站 `/api/**`）；命中后写入 `externalRequests` 并 `abort('failed')`。同源未 mock 的 `/api/*` 仍由 API 路由返回 599 + `unmatched`。 |
| F-S1 未调用 `mockApi` 绕过 | `e2e/support/test.ts`：`getMockApi(page)` 为空时直接 `throw new Error('isolation guard: mockApi(page) was not installed for this test; refusing to skip the network guard')`，不再静默 `return`。 |
| 固定负向探针 | 新增 `e2e/negative/isolation-negative.negative.ts` + `e2e/negative/playwright.negative.config.ts`（不匹配官方 `**/*.spec.ts`，不计入 97 条）。运行命令：`npx playwright test --config=e2e/negative/playwright.negative.config.ts`。实测 **3 failed / exit 1（全部按预期被守卫拦截）**：① 外站 `https://example.invalid/api/v1/x`：test body 断言 fetch 失败、API mock 未命中（`requests` 无 example.invalid）、`externalRequests` 包含该 URL；teardown 失败信息 `blocked non-app http(s) requests: https://example.invalid/api/v1/x`；② 同源未 mock `/api/v2/unmocked-probe`：body 断言响应 599 / code 59900 / `E2E unmocked request` 且 `requests` 标记 unmatched；teardown 失败信息 `unmatched /api requests (no mock route): GET /api/v2/unmocked-probe -> 599`；③ 守卫用例未调用 `mockApi`：teardown 失败信息 `isolation guard: mockApi(page) was not installed for this test; refusing to skip the network guard`。负向产物 `e2e/negative/.artifacts` 已在验证后清理。 |
| 官方回归 | task-39 修复后连续两次 `npm run test:e2e`：97 passed（1.7m）×2，exit 0；JSON 两次均 expected 97 / unexpected 0 / skipped 0 / flaky 0（duration 100399 / 101250 ms，墙钟 102.2s / 103.0s）。所有 97 条用例均通过全局守卫，无 unmatched / externalRequests。 |
| 全仓 lint 与单测 | `npm run lint`（`eslint . --ext .ts,.vue --fix`，含 e2e/negative 文件）exit 0；只读 `npx eslint . --ext .ts,.vue` exit 0；`npm run test` 31 files / 456 passed，exit 0。 |

> 备注：task-39 仅改动 `E:\insight-web\e2e/`（`support/mock-api.ts`、`support/test.ts`、新增 `negative/` 两文件）与本报告；未改 `playwright.config.ts`、`src/`、`tests/`、Android、后端，未提交。

## 5. 未覆盖项、限制与诚实披露

1. **G10（提交异步 job：202 只显示已排队、重复点击单飞/复用同一 id、不自动重复提交）未实现 E2E**：
   - 当前 `E:\insight-web` 仅新增只读 `src/views/JobsView.vue`（输入 job id 轮询状态），**没有 job 提交表单/按钮/job 列表/取消/恢复 UI**；无法通过真实 UI 触发 `POST /v1/jobs` 的 202 响应并断言“已排队”展示。按任务约束未修改 `src/`，因此如实列为未覆盖，不计入 97 条。若后续补提交 UI，应增加 G10 用例。
2. **G04 字段级 details 未在 UI 展示**：`HttpError.details` 已从 422 契约 fixture 保留（fixture 断言 details 数组存在），但当前登录/业务页面只显示消息，不渲染 `details[].loc/msg` 字段级明细；另当前 `auth.login` 对非 401/423 的 422 错误会加“网络异常：”前缀（观察到的既有行为，测试仅断言保留“请求参数校验失败/不自动重试/修正后成功”）。若验收要求字段级展示，属客户端 UI 缺口。
3. **G07 作业 40903（job_not_resumable）没有对应 UI 操作**：JobsView 无恢复/重试按钮；已覆盖清单 40901/40902 的差异化消息，40903 仅能由 Android/JVM 或未来 UI 验证。
4. **G08 “界面显示等待秒数”未实现**：客户端按 `Retry-After` 等待并重试、超上限直接报错均已真实验证（加固后为 mock 请求 `receivedAt` 时间戳间隔 + 请求次数），但页面没有“剩余 N 秒”倒计时展示；429 无头/超上限错误文案可读。若验收要求倒计时 UI，属客户端缺口。
5. **G12 取消语义**：后端无取消端点，JobsView 仅有“停止刷新/立即刷新”；E2E 按现有语义验证停止后保留 job id、不再请求、手动刷新恢复；“有服务端取消时 202 后等终态”不适用，未伪造。
6. **E05 IME**：无真实输入法进程，使用合成的 `KeyboardEvent`（`isComposing:true` + `keyCode:229`）验证 Enter 不误选/不提交；真实中文输入法候选确认仍需人工/真机验证。
7. **时间控制的测试手段（未改业务源码）**：
   - B06/B08、C07/C08 使用 Playwright `page.clock` 加速 60s/5min 定时器；
   - C09 在测试页 `addInitScript` 中将 HomeView 的 300000ms 间隔替换为 800ms（仅测试页内、真实计时器）以验证 5 分钟刷新/竞态，避免 `page.clock.fastForward` 同时推进 axios 10s 超时造成失真；
   - D06 用 `page.clock.install({ time: '2026-01-03...' })` 固定“今天”验证跨年窗口。
8. **未覆盖的浏览器矩阵**：仅用系统 Chrome 159 headless，M 默认 1440×900 + 一个 390×844 窄视口；未执行 Edge 实际跑、1920×2560、100/125/150% 缩放、真实 iOS/Android/HarmonyOS 设备、读屏、axe 自动扫描、200% 缩放。SPEC-13 的完整矩阵仍需人工/设备补证。
9. **未做真实后端联调**：按任务要求全部 `/api/**` 由 route mock（未匹配即 599 + 全局断言失败；非 E2E origin 请求直接 abort + 全局断言失败），使用共享契约 fixture（错误 401/403/404/409/422/429/503、jobs queued/running/partial/degraded/budget/failed）+ 合成业务数据；真实 news-insight 的 WP4 增量字段落库、429 无头、Retry-After 实际返回未在本次 E2E 验证（属于后端联调/契约测试范围）。
10. **未执行 git 提交/推送/清理**：工作区保留了 wp9-client 并行改动（`src/api/sharedRequest.ts`、`tests/sharedRequest.spec.ts` 等）与既有未提交改动；本次 E2E 是在该当前工作区上运行并全绿。最终 `git status` 中本次新增为 `e2e/`、`playwright.config.ts`，修改为 `package.json`/`package-lock.json`。

## 6. 证据索引

| 证据 | 位置 |
|---|---|
| task-39 最终第二次全量 E2E JSON（97 expected/0 unexpected/0 skipped/0 flaky） | `E:\insight-web\e2e\.artifacts\results.json` |
| E2E 测试源码（7 个官方 spec + 5 个 support，含 `e2e/support/test.ts` 全局守卫） | `E:\insight-web\e2e\` |
| 负向探针（不进入官方 97 条；预期 3 failed） | `E:\insight-web\e2e\negative\isolation-negative.negative.ts`、`E:\insight-web\e2e\negative\playwright.negative.config.ts` |
| Playwright 配置 | `E:\insight-web\playwright.config.ts` |
| package 改动 | `E:\insight-web\package.json`、`E:\insight-web\package-lock.json` |
| 共享契约 fixture（E2E 直接消费） | `E:\insight-web\tests\fixtures\contract\*`（权威副本 `E:\news\docs\implementation-reports\wp9-contract\`） |
| 审计 96 条清单 | `E:\news\docs\implementation-reports\wp9-client-audit.md` §6.2 |
