# WP9 客户端（Web + Android）契约接入独立审查报告

- 报告日期：2026-12-31（Asia/Shanghai，复跑门禁时点 21:14–21:16）
- Timeline：tree=tree-3415291689184691；shared task=task-26（WP9 客户端契约接入独立审查）
- 审查对象：`E:\insight-web`（Web）、`E:\androidapp`（Android）、权威契约 `E:\news\docs\implementation-reports\wp9-contract-v2\`
- 审查方式：只读实现审查 + 独立哈希核对 + 实际运行门禁；仅新增本报告，未修改业务代码/测试/配置/生产，未 commit/push/reset/clean，未创建额外 subagent，未连接设备/adb/模拟器，未访问生产。
 - **历史结论：第一轮 FAIL（§1–§8）；第二轮复审 FAIL（§9）。第三轮最终复审结论：PASS（§10，M1/M2/M3 全部关闭，无阻塞 Must）**

---

## 1. 审查范围与方法

### 1.1 已阅读材料

- 全局计划：`docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（全局规则、§2、WP9、§4、§5）。
- 契约设计/文档：`docs/implementation-reports/wp9-contract-design.md`、`wp9-contract-v2/README.md`、`expectations.json`、`manifest.sha256`、`verify.mjs`、全部 44 个 fixture JSON。
- 实施报告：`wp9-web-client-report.md`、`wp9-android-client-report.md`、`wp7-web-implementation-report.md`（含 §12 审查修复）、`wp8-android-implementation-report.md`（含 §9 审查修复），以及 WP7/WP8 审查关闭结论。
- Web 源码/测试：`src/api/http.ts`、`src/utils/pagination.ts`、`src/api/account.ts`、`src/api/search.ts`、`src/api/jobs.ts`、`src/components/AppPager.vue`、`src/views/ProfileView.vue`、`src/views/SearchView.vue`、`src/views/JobsView.vue`、`tests/contractV2.spec.ts`、`tests/wp9ProfileBatch.spec.ts`、`tests/wp9SearchContractView.spec.ts`、`tests/wp9JobsView.spec.ts`、`e2e/wp7-regression.spec.ts` 相关段落。
- Android 源码/测试：`Envelope.kt`、`ApiCall.kt`、`Pagination.kt`、`AccountModels.kt`、`SearchModels.kt`、`JobModels.kt`、`JobPolling.kt`、`ApiService.kt`、`MeRepository.kt`、`JobRepository.kt`、`UiStateKit.kt`、`ProfileViewModel.kt`、`ProfileFragment.kt`、`SearchViewModel.kt`、`JobsViewModel.kt`、`JobsActivity.kt`、`ContractV2Test.kt`、`ProfileViewModelBatchDeleteTest.kt`。

### 1.2 独立核对方法（不依赖实施报告结论）

- 未直接信任 `verify.mjs` 或报告数字；先自行用 SHA-256 逐文件对比权威目录与两个镜像目录（含多文件/缺文件/哈希不符检查），并独立核对 `manifest.sha256` 每一条目；随后运行三处 `verify.mjs` 交叉确认。
- 对契约测试，检查其是否真的「先验 manifest 再读 expectations」、是否读取真实 fixture 文件并调用真实解析/归一化/状态派生函数，而不是只断言 mock 返回值；同时检查页面整合测试是否覆盖失败/重试/下界等分支。
- 对批删、错误解析、分页、Jobs、历史单写逐项沿调用链阅读生产代码，并与冻结的 `README.md`/`expectations.json` 条款逐条比对。
- 所有测试命令前循环清空全部大小写 `HTTP(S)_PROXY/all_proxy/no_proxy`，确认 `proxy_left=empty`；Web 未运行带 `--fix` 的 `npm run lint`；Android 设置指定 `JAVA_HOME`/`ANDROID_HOME`，未连接设备。

### 1.3 实际执行的命令与结果

| 命令/检查 | 实际结果 | 备注 |
|---|---|---|
| 独立 PowerShell 全量 SHA-256 对比：权威目录 ↔ Web 镜像 ↔ Android 镜像 | 权威 48 文件、manifest 47 条目、manifest 自身 SHA-256=`5ec14584d5baacee8d6f4d58922197c2eeee1eb74628003fd927e03a3963477c`、problems=0；两镜像各 48 文件、extra=0/missing=0/mismatch=0 | 逐字节比对，不只看清单 |
| `node verify.mjs`（权威目录、Web 镜像、Android 镜像三处） | 三处均 exit 0，`ALL CHECKS PASSED`（files=48/json_files=45/manifest_entries=47/errors_checked=21/pagination=3/search=6/batch=2/jobs=11） | 与独立哈希一致 |
| Web：`npm run test -- --reporter=dot`（proxy_left=empty） | **exit 0；41 files / 591 tests passed**（Duration 18.10s） | 与实施报告 591 一致 |
| Web：`npm run typecheck` | exit 0，`vue-tsc --noEmit` 无错误 | proxy_left=empty |
| Web：`npx eslint . --ext .ts,.vue`（只读，无 `--fix`） | exit 0，无输出 | 未运行 `npm run lint` |
| Web：`npm run lint:style`（只读，无 `--fix`） | exit 0，无错误/警告输出 | proxy_left=empty |
| Android：`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`（proxy_left=empty；`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`ANDROID_HOME=D:\androidstudio\android-sdk`） | **exit 0，BUILD SUCCESSFUL in 2m 15s，54 actionable tasks executed** | 后台任务完整采集到 `GRADLE_EXIT=0` |
| Android JUnit XML 汇总（33 个 `TEST-*.xml`） | **33 suites / 203 tests / 0 failures / 0 errors / 0 skipped**；`ContractV2Test` 8 tests、`ProfileViewModelBatchDeleteTest` 6 tests，均 0 失败 | 与报告 203 一致 |
| Android lint 结果（`lint-results-release.xml/.txt`） | **0 errors / 382 warnings / 0 informational** | warning 未逐项分类，不宣称无问题 |
| 设备/模拟器/Espresso/adb/Playwright/生产请求 | **未运行** | 未连接设备、未写生产、未运行全量 E2E 或真实后端联调 |

> 说明：本轮 Android 门禁曾因上一轮被暂停/工具超时导致一次 daemon 异常；恢复后已清空代理并用 `--rerun-tasks` 全量重跑，结果为上面的可靠退出码。

---

## 2. 逐项验收表

| # | 验收项 | 结论 | 核查证据与说明 |
|---|---|---|---|
| 1 | 48 文件 fixture 镜像与权威 manifest SHA-256 完全一致 | **通过** | 见 §1.3；`manifest.sha256` 47 条全部匹配、无多缺文件；三处 `verify.mjs` 通过 |
| 2 | 契约测试先校验 manifest 再消费 expectations，并测真实解析/派生 | **通过** | Web `tests/contractV2.spec.ts:57-86,178-238` 先算 manifest issues，目录存在时再逐字节比权威目录；Android `ContractV2Test.kt:80-116,72-75` 懒加载 expectations 前 `verifyMirror()`（含固定权威 manifest SHA-256、47 文件逐哈希、无多缺）；两端均调用真实 `parseErrorPayload/parseApiError`、`normalizeBatchDeleteResponse`、`deriveJobViewState` 等解析 fixture，不是只断言 mock |
| 3 | 统一错误解析：旧顶层信封/旧 error 对象/FastAPI detail/新 error 对象；消息优先级；details 不渲染 | **通过（实现）** | Web `http.ts:388-468`、Android `ApiCall.kt:219-281`：顶层 msg > error.message > detail > 状态兜底；details 顶层 > error.details > detail 数组；两端 views 均未引用/渲染 `details`；21 个 error 条目在两端测试中被逐项断言（Web 全量 21；Android 遍历 expectations 全部 21 并对 batch 503 单独断言） |
| 4 | Retry-After 头/体、`retryable=false`、429 无 Retry-After、GET/写重试策略 | **通过（实现+主要测试）** | Web `http.ts:433-451,562-577,660-712` 头优先、explicit false 抑制、429 无等待不重试、写请求 `retries=0`；Web 对所有 `auto_retry_get=false` 45xx 条目走真实 `http.get` 断言只请求 1 次（`contractV2.spec.ts:289-302`）；Android `ApiCall.kt:139-180,255-261` 同样逻辑，且既有 `ApiCallContractTest` 覆盖 503 头等待、503 not-retryable、429 无头/有头、超长等待；仅测试缺口见 Should-7 |
| 5 | 错误/页面不泄漏 details、内部地址、provider 细节 | **部分通过** | 所有 details 不渲染；Web 502/503 兜底文案已移除本地地址；Android `UiCopy.userSafeMessage` 过滤 traceback/SQL/provider/http(s) 等（`UiStateKit.kt:24-46`）。但 Android Jobs 页面仍原样显示 `job.error`/`pollError`/`errorCategory`（`JobsViewModel.kt:221-223`、`JobsActivity.kt:157-169,195`），Web Jobs 也在标题直接显示 internal `error_category`（`JobsView.vue:242-247,584`），见 Should-1 |
| 6 | 分页 `total_scope` exact/lower_bound、`count`/`has_more` 语义，不把下界显示精确总数，缺字段兼容旧服务 | **不通过（Must-2）** | 显式 `lower_bound` 时 Web Profile/Search 与 Android favorites/Search 主文案正确显示“至少”；但 Android 历史头部 `ProfileFragment.kt:756` 固定显示“最近浏览 N 条”，忽略 `histTotalScope`，同页 pager（`:797`）却用 `totalScopeLabel`；此外缺失 `total_scope` 时两端均显示精确“共 N 条”，与冻结规则相悖（详见 Must-2/Should-2） |
| 7 | 批删 `POST /v1/me/favorites/batch-delete`、Idempotency-Key、≤100 分块 | **通过** | Web `account.ts:235-303`（POST、header、100 分块、每块 key）；Android `ApiService.kt:148-153`、`MeRepository.kt:90-95`、`ProfileViewModel.kt:559-645`（POST、header、分块、每块 key）；契约测试断言 POST URL/body/header（Web `contractV2.spec.ts:415-460,510-551`；Android `ContractV2Test.kt:382-450`、`ProfileViewModelBatchDeleteTest.kt:110-171`） |
| 8 | 批删 200 逐项结果：仅 `removed===true` 本地移除/计删除、`favorite_total` 覆盖、`already_absent`/`invalid`/`failed`/未知 status/缺 results 不猜成功 | **通过（主路径）** | Web `account.ts:132-162` 严格 `item.removed === true`；`ProfileView.vue:485-536,577-611` 以 `favorite_total` 覆盖总数、invalid/retryable 分流；Android `ProfileViewModel.kt:567-610,680-714` 仅 removed true 计删除、favorite_total 覆盖、invalid/failed/未知分流、results 缺失保留并刷新对账；两端均有 fixture/页面测试（Web `wp9ProfileBatch.spec.ts:139-195`；Android `ContractV2Test.kt:382-450`、`ProfileViewModelBatchDeleteTest.kt:110-171,450-528`） |
| 9 | 批删 409 幂等冲突：不自动重试、不扣总数、用户新动作换 key | **通过** | Web `ProfileView.vue:467-484`（recovery=conflict→retryable=false、不显示重试）；Android `ProfileViewModel.kt:635-645`（409 不自动重试并清除 key，用户重试新 key）、测试 `ProfileViewModelBatchDeleteTest.kt:318-382`；Web 测试 `wp9ProfileBatch.spec.ts:278-307`、`contractV2.spec.ts:462-476` |
| 10 | 批删 503：不先扣总数、同 key 有界重试/重试复用 key、遵循 Retry-After | **部分通过（Web Must-3）** | Android `ProfileViewModel.kt:625-634` 对 503 retryable 按 Retry-After（上限 60s）同 key 有界重试，失败后人工重试仍同 key（测试 `ProfileViewModelBatchDeleteTest.kt:173-316`）；Web 失败时保留列表/总数并记录 key（`ProfileView.vue:467-484`），“重试失败项”聚合按钮复用同 key（测试 `wp9ProfileBatch.spec.ts:197-276`），但单条“重试”按钮绕过批量端点/原 key 且不对账（见 Must-3） |
| 11 | 批删 404/405 灰度回退：逐条 DELETE，仅 `removed===true` 扣减并刷新对账 | **通过（主路径）** | Web `account.ts:188-225,269-274` 仅 404/405 触发，`removed===true` 才计删除；`contractV2.spec.ts:478-508` 覆盖 404/405；Android `ProfileViewModel.kt:616-624,649-678` 仅 removed true 删减，false/null 交刷新对账，404 回退测试 `ProfileViewModelBatchDeleteTest.kt:384-448`（405 未单测，代码同分支）；Web 缺失 `removed` 字段归类偏差见 Should-3 |
| 12 | 历史单写：Web/Android 详情正常流程不额外 POST `/v1/me/history` | **通过** | Web `ArticleView.vue` 无 `recordHistory`/`/v1/me/history`；Android `ArticleViewModel.kt:98` 不再调用，仅 Repository/ApiService 保留兼容入口；测试源码守卫/行为测试 `contractV2.spec.ts:623-645`、`ArticleViewModelWp8Test` |
| 13 | Job 9 级 `view_state` 派生、paused/partial/degraded/cancelled 不伪造、停止轮询不产生 cancelled、paused 不写入旧 status | **通过** | Web `jobs.ts:224-247,291-318`，Android `JobModels.kt:140-170`、`JobPolling.kt:210-232` 两端优先级与契约 §4.1 一致；11 个 job fixture 全量断言（Web `contractV2.spec.ts:571-621`、Android `ContractV2Test.kt:454-574`）；Android `JobsViewModel` tests 断言 stop 后 status 仍 queued 且无“已取消”；Web `wp9JobsView.spec.ts:82-137` 断言 9 态与文案 |
| 14 | 手动恢复入口（`next_action=manual_resume`，`ui_must_offer_manual_resume`） | **不通过（Must-1）** | Web 已提供“恢复作业”按钮、resume 调用与 403 文案（`JobsView.vue:109-126,680-690`，`wp9JobsView.spec.ts:139-161`）；Android 仅有 `recoveryNotice` 文案“可手动恢复作业”，没有任何恢复按钮/动作（详见 Must-1） |
| 15 | 作业提交 202、Idempotency-Key 与重放标记 | **通过（Web 最小提交 UI + Android 既有提交客户端）** | Web `jobs.ts:415-428`、`JobsView.vue:128-173`，`wp9JobsView.spec.ts:164-242` 覆盖防重复/失败同 key/改表单换 key/重放提示；Android 既有 `JobRepository.submit`/fixture `jobs-submit-replay` 断言（`ContractV2Test.kt:553-558`）；Android 端无提交 UI（报告/范围未承诺，见未验证项） |
| 16 | WP7/WP8 既有保护未破坏 | **通过（既有测试全绿，局部偏离见 Should）** | Web 全量 591 tests 通过（含 WP7 新增/回归/并发/权限/旧数据/七态）；Android 全量 203 tests 通过（含 WP8 单飞/迟到响应/收藏 pending/删除 removed/历史单写/长文缓存/权限）；WP7 批删 fallback 缺失字段偏差记为 Should-3，不构成现有测试回归 |
| 17 | 门禁复现 | **通过** | 见 §1.3：Web 591、typecheck、只读 ESLint/stylelint；Android 203、lintRelease 0 errors/382 warnings；全部清代理；未跑带 --fix lint |

---

## 3. Must（阻塞签核，需修复并补回归后复审）

### Must-1：Android 缺少 `manual_resume` 手动恢复入口，冻结 fixture 的 `ui_must_offer_manual_resume` 未落地

- **依据**：`wp9-contract-v2/README.md:234-240`（`next_action=manual_resume` 时“提供手动恢复入口（权限不足时说明联系管理员）”，并禁止“仅展示内部 error_category/等待没有自动行为的倒计时”）；`wp9-contract-v2/expectations.json:1241-1246`（`jobs-paused-circuit.json` 断言 `ui_must_offer_manual_resume: true`）。
- **证据**：Android `JobsViewModel.kt:189-310` 只有文案构造（`buildStatusLabel`/`buildRetryText`/`publish`），没有恢复调用；`JobsActivity.kt:97-177,189-204` 只渲染文本/刷新/停止，无恢复按钮；`JobRepository.kt:40-41` 的 `resume(jobId)` 与 `ApiService.kt:264-265` 的 `POST v1/jobs/{jobId}/resume` 在主代码中无任何调用点（全仓 grep `resume`/`resumeJob` 在 UI 仅命中登录 `resumeSession`）。`ContractV2Test.kt:546-550` 只断言 `recoveryNotice` 包含“手动恢复”，`jobsViewModel...` 测试（`:619-628`）也只断言提示文本，未验证可执行入口与权限失败处理。
- **影响**：`jobs-paused-circuit.json` 场景（`next_action=manual_resume`、`resume_available=true`）Android 用户只能看到“已暂停（模型服务熔断）：冷却已结束，需手动恢复/可手动恢复作业”，页面上没有任何操作可触发服务端恢复；违反冻结契约且阻断用户完成作业恢复。
- **建议**：在 Android Jobs 页面新增恢复操作（按钮/菜单），仅当 `deriveJobViewState=PAUSED` 且 `recovery.next_action=manual_resume`/`resume_available=true` 可用；调用 `JobRepository.resume`，处理 202 后 `session.start(resumed)`/合并列表、403 显示联系管理员、409 刷新对账、失败可重试提示与防重复点击；补充 JVM 测试覆盖成功、403/409、按钮可见性，并保留“停止轮询不伪造 cancelled”。

### Must-2：分页口径仍出现精确总数表述（`lower_bound` 被忽略、缺失 `total_scope` 被当作 exact）

- **依据**：`wp9-contract-v2/README.md:175-196`（`total` 语义由 `total_scope` 限定；`lower_bound` 时 UI 不得宣称精确；`total_scope` 缺失“新客户端不得宣称精确共 N 条，宜按‘至少 N 条/可能更多’处理”）；`expectations.json:131-149`（`pagination_meta_rules.legacy_missing_scope`）；`wp9-contract-design.md:412`。
- **证据（显式下界）**：Android `ProfileFragment.kt:756` 历史头部固定 `"最近浏览 ${state.histTotal} 条（按时间倒序）"`，未读取 `state.histTotalScope`；同一页面 `:793-797` 分页器却调用 `viewModel.totalLabelText(state.histTotal, state.histTotalScope)`，下界时显示“至少 N 条”。Web 对应位置 `ProfileView.vue:1090` 已按 `historyTotalIsLowerBound` 输出“至少”。
- **证据（缺失 scope）**：Web `src/utils/pagination.ts:17-19` 对 `undefined` 返回“共 N 条”，`ProfileView.vue:99-103,1090` 与 `SearchView.vue:283-289`（无 scope 且无 `has_more`/`truncated` 时）沿用精确口径；Android `Pagination.kt:59-61` 对 null 返回“共 N 条”，`SearchViewModel.kt:767-778` 对缺失 scope 返回非下界；Android `ContractV2Test.kt:256-259` 甚至显式断言 `totalScopeLabel(3, null) == "共 3 条"`，把与 `legacy_missing_scope` 相反的行为固化进测试。
- **影响**：服务端未升级/缺字段的灰度期或返回 `lower_bound` 时，页面会把未知/下界总量展示为“共 N 条/最近浏览 N 条”，与可分页/实际可浏览数不一致，诱导用户认为结果完整；这正是 WP9 要求不得出现的口径误报。
- **建议**：Android 历史头部改用 `totalScopeLabel(total, scope)`；两端新客户端对缺失 `total_scope` 保守输出“至少 N 条/可能更多”（至少不得宣称精确），或使用不声称精确的兼容文案，并同步更新 `ContractV2Test.kt:258` 等固化相反行为的断言；补充：缺失 scope、`candidate` 别名、未知 scope、explicit lower_bound、exact+has_more 的页面级测试（含 Android 历史与收藏）。

### Must-3：Web 批删 503 后，失败项「单条重试」绕过原 Idempotency-Key 与对账，产生陈旧列表/总数与误报失败

- **依据**：`wp9-contract-v2/README.md:313-322` 与 `expectations.json:1033-1040`（同一用户动作超时/503 不确定时重试必须复用同一 `Idempotency-Key`；失败项可单独重试；503 不先扣减，需同 key 重放或刷新对账）；WP9 任务验收点“503 retryable 同 key 重试”。
- **证据**：Web 503 失败时 `ProfileView.vue:467-484` 把该批 `idempotencyKey` 按目标 ID 存入 `failedFavoriteKeys`，并生成每项可重试失败项；`retryFailedFavorites`（`:641-646`）只要失败项 ≥2 才走批量端点复用 key。但每个失败项在 UI 都有独立“重试”按钮（`:958-976`），调用 `removeOne`（`:632-635`）→ `removeFavorites([id])`；`removeFavorites` 在 `:432-433` 定义 `isBatch = targets.length > 1`、`useBatchApi = isBatch && canUseBatchRemoveApi()`，因此单条重试走 `:537-572` 的逐条 `DELETE` 路径，不发送 `Idempotency-Key`、不重放原响应，且 `:555` 立即删除保存的 key；若服务端实际已提交而响应 503/丢失，旧后端单条 DELETE 返回 `removed:false`，Web 将其记为失败“服务端未确认移除”，不扣总数、不触发 `reconcileAfterBatch`（该分支仅在 200 批响应缺失 favorite_total 且有 absentIds 时触发），页面继续显示已删除条目与旧总数，直到用户手动刷新。
- **影响**：合法的可重试失败项场景（服务端已成功但客户端未收到响应）会因单条重试而丢失幂等重放能力，客户端继续展示错误事实；虽不直接多扣总数，但违反冻结契约的“同 key 重试/对账”要求，并让 WP7/WP9 的失败项重试流程对用户呈现假失败。
- **建议**：对来自批删失败的单个 ID，重试时仍调用 `batchRemoveFavorites([id], { idempotencyKey: 原 key })`（服务端 1..100 支持单元素）或至少携带原 key；若走单条 DELETE，则 `removed===false`/缺字段时必须触发服务端刷新对账而不是仅标失败；补充页面测试：批删 503 后点单条“重试”断言仍发送原 `Idempotency-Key`（或刷新对账）且最终依据服务端事实收敛。

---

## 4. Should（不单独判定 FAIL，但建议签核前/随后修复）

| 编号 | 问题与证据 | 影响与建议 |
|---|---|---|
| S1 | **Android Jobs 错误/分类原文展示，未走 `UiCopy` 安全过滤**：`JobsViewModel.kt:221-223` 直接赋 `jobError=job?.error`、`pollError=session.error`、`errorCategory`；`JobsActivity.kt:157-169,195` 原样拼接显示（如 `错误分类：provider_timeout`）；Web `JobsView.vue:242-247,584` 也在标题显示 `error_category` 与 raw `job.error`。与 Android 报告 §2.2“Jobs 关键错误路径改用安全文案”不符；`UiCopy.userSafeMessage` 仅在其他页面调用。 | 若后端异常 message/分类含 provider/SQL/内部细节，页面会原样透出。建议 Jobs 错误文案经 `UiCopy.userSafeMessage`/`errorText` 映射，错误分类仅作内部排障/日志或不直接展示给用户；补 canary（含 provider/SQL/traceback/内部 URL）UI 测试。 |
| S2 | **缺失 `total_scope` 的兼容策略与冻结契约冲突**（除 Must-2 已含的分页总述外，单独提示测试固化问题）：Web/Android 均把 null 当 exact；Android `ContractV2Test.kt:258` 显式断言 `共 3 条`，Web `wp9ProfileBatch.spec.ts:360-371` 只测 lower_bound、没有 null 用例。 | 统一改为保守文案并新增 null 测试；更新旧单测中断言“共 N 条”的 mock 形状（给显式 `totalScope:'exact'` 或旧兼容专用断言），避免新契约灰度期误报。 |
| S3 | **Web 404/405 回退把缺失 `removed` 归类为 `already_absent`**：`account.ts:188-225` 中 `removeFavorite` 返回空对象时 `removed===false`，`result` 恒为 truthy 导致 `code` 恒为 `not_favorited`、`status=already_absent`、`retryable=false`；`ProfileView.vue:577-589` 会把 `absentIds` 从本地列表移除。虽然有 `reconcileAfterBatch`（`:523-525,619-620`）随后重拉，但 WP7 明确保护“空响应/缺字段保持原状态并列为失败项”（WP7 报告 §12.2 Should-3）。 | 404/405 回退中区分“明确 `removed:false`”与“缺字段/空响应”：后者应为 failed/unconfirmed 且可重试、不要先本地移除；补回退路径 removed 缺失测试。 |
| S4 | **Web 批删 200 缺 `results` 但带 `favorite_total` 时不应用服务端总数/不自动对账**：`ProfileView.vue:485-536` 遍历 `response.results`（空数组）把全部目标列入 failures；`:521-525` 只设置 `batchFavoriteTotal` 与 `reconcileAfterBatch`（仅当存在 absentIds 且无 total）；`:581-589` 仅在 `removableIds.length` 时更新总数，`:619-620` 仅 `reconcileAfterBatch` 触发 load；因此 `favorite_total` 被丢弃。Android `ProfileViewModel.kt:570-577,716` 已应用并刷新。 | 200 但 results 缺失时，按契约“不猜测成功”保留状态，同时使用 `favorite_total` 覆盖总数并触发刷新对账；补页面级测试。 |
| S5 | **Web >100 分块中间失败丢弃已完成块结果**：`account.ts:245-275` 顺序循环，后续块抛 404/405 会回退，但 503/409/其他错误直接 throw，前面已成功提交的响应与 `favorite_total` 被丢弃；`ProfileView.vue:467-484` 将所有目标统一标失败/保留旧列表。当前 Web UI 页大小上限 50，正常 UI 不会触发，但 API 函数本身支持 >100 且测试只覆盖成功路径（`contractV2.spec.ts:510-551`）。 | 返回已处理块的部分结果+失败块，或由调用方按块记录结果并对已成功块立即应用/刷新；补“块1成功、块2 503/409”测试。 |
| S6 | **Web Profile 下界分页忽略 `has_more`，`AppPager` 页数仍由 `total` 推导**：`account.ts:112-116` 返回 `hasMore`，`ProfileView.vue:93-95` 计算页数未使用，`:1022-1032` 未传 `hasMore`；`AppPager.vue:35-47,67-82` 仅隐藏 total 布局，页数仍按 `total`。Android `Pagination.kt:63-72` 已为 `lower_bound && hasMore` 至少允许多翻一页。 | 若服务端对 favorites/history 返回 `lower_bound && has_more:true` 且 total 恰为页大小倍数，Web 会隐藏下一页入口；建议 `AppPager`/Profile 按 hasMore 扩展可翻页数（至少多一页）并测试。 |
| S7 | **两端 `recovery_class` 对旧形状/业务码边缘不一致**：Web `http.ts:53-72` 只按 HTTP status/machineCode 分类，未按顶层业务码（如 HTTP 200 envelope `code=40402/40904/42203` 会归 `retry_later`）；Android `Envelope.kt:83-86` 的 `CONFLICT_BIZ_CODES` 缺 `40904`、`VALIDATION_BIZ_CODES` 缺 `42203`（HTTP 409/422 时被 status 先命中，故 fixture 不受影响）；405 分类 Web→validation、Android→retry_later。 | 两端统一以状态+机器码+业务码映射并对齐 405/413 等边缘；补 HTTP 200 + 业务码旧 envelope 测试。 |
| S8 | **测试覆盖缺口（不否定主路径）**：Web 仅对所有 `auto_retry_get=false` 的错误走真实 `http.get` 断言不重试，`auto_retry_get=true`（429/500/503-retry-after）未走真实请求循环验证重试次数/延迟（`contractV2.spec.ts:289-302`）；两端 fixture 的 `Retry-After` 头与体不冲突，未覆盖“头优先于体”的差异用例（Web 无 header-only 503；Android `ApiCallContractTest.kt:266-273` 有 header-only）；Android 404 回退有测试但 405 无（`ProfileViewModelBatchDeleteTest.kt:384-448`）；Android `ContractV2Test.kt:156` 写“expected 20 error fixtures”但 expectations 实际 21（断言 >=20 通过，文案不精确）。 | 补 Web GET 重试成功、头/体冲突优先头、Android 405 回退、Android 错误过滤 canary；更新测试说明。 |
| S9 | **Android `changeFingerprint` 未包含 recovery 字段**：`JobPolling.kt:157-181` 只覆盖 status/progress/attempts/error_category/partial/degraded；Web `jobs.ts:321-364` 包含 recovery 的 state/paused/reason_code/next_action/retry_after_seconds/auto_resume_attempts。 | 若服务端只更新 recovery（如 manual_resume/冷却状态变化）而其他字段不变，Android 轮询退避不会重置，可能延迟反映暂停/恢复；建议将 recovery 关键字段纳入 fingerprint，补单测。 |
| S10 | **Web 旧服务 paused 无 recovery 时状态文案不一致**：`jobs.ts:232-243` 用 `error_category` 正确派生 `view_state=paused`，但 `jobStatusLabel`（`:305-315`）只在存在 `recovery.paused/state=paused` 时返回“已暂停”，否则落入 queued 的“排队等待重试”，与 `data-view-state=paused`/`nextStepText` 的暂停指引不一致。 | 旧服务无 recovery 时，`deriveJobViewState==='paused'` 也应显示“已暂停”并给原因/下一步；补无 recovery 的 queued+circuit/budget 页面测试。 |

---

## 5. 已验证通过项（摘要）

- **Fixture 契约**：权威/Web/Android 三处 48 文件逐字节一致，manifest 47 条无多缺，三处 `verify.mjs` 全过；两端测试均先校验 manifest 再读 expectations（Android 还固定校验权威 manifest SHA-256）。
- **错误解析**：旧/新 envelope 兼容、消息优先级、details 优先级、响应头 `Retry-After` 优先、`retryable=false` 压制自动重试、429 无等待不重试、GET 有限重试/写不自动重试（Android 批删 503 显式同 key 重试除外，属契约允许的有界重试）均实现并有 fixture/既有测试证据。
- **批删主路径**：POST batch-delete + Idempotency-Key、≤100 分块/每块 key、200 仅 `removed===true` 本地移除/计删除、`favorite_total` 覆盖、`already_absent/invalid/failed` 分流、未知状态/缺 results 不猜成功、404/405 回退仅 removed true、409 不自动重试、Web 重放标记与 Android 503 同 key 重试/Retry-After 均通过对应测试。
- **分页/搜索**：搜索 keyword/semantic/hybrid 截断下界、`semantic_status=fallback` 安全文案、embedding updating/complement、`truncated=true` 下界、`candidate` 别名、未知 scope、exact+has_more 已在 Web/Android 页面测试覆盖（显式 lower_bound 主路径正确，例外见 Must-2）。
- **Jobs**：9 态派生、paused 不写旧 status、partial/degraded 不当完全成功、停在轮询不产生 cancelled、Web submit UI 防重复与幂等重放、Android 既有 submit fixture 与轮询单飞/恢复测试通过。
- **历史单写**：Web ArticleView 与 Android ArticleViewModel 均不再额外 POST `/v1/me/history`；兼容入口保留。
- **WP7/WP8 回归**：Web 41 files/591 tests 全过；Android 33 suites/203 tests 全过；现有 WP7/WP8 行为（竞态/权限/旧数据/单飞/收藏 pending/长文缓存等）未见测试回归。
- **门禁**：见 §1.3，均 exit 0；Android lint 仅 0 errors/382 warnings（warnings 未逐项分类，不宣称无问题）。

---

## 6. 未验证 / 依赖后端项

1. **真实隔离 `news-insight` 后端联调未运行**：两端契约证据全部来自冻结 fixture + 本地 mock/网络层 mock；真实 `POST /v1/me/favorites/batch-delete` 的单事务回滚、Idempotency-Key 24h 重放、409 冲突、503 db_busy/Retry-After、404/405 灰度回退、`favorite_total` 口径、错误 envelope `error{...}`、`total_scope/count/has_more`、favorites/history JOIN COUNT 修复、job `recovery`/409 resume/202 重放均需后端部署后用 disposable DB 验证。
2. **Web 全量 Playwright E2E 未重跑**：本轮只跑了 Vitest/typecheck/只读 lint；未运行 `e2e/wp7-regression.spec.ts`、`p0-contract-resilience.spec.ts` 或全量 Playwright 矩阵；实施报告中的 26 passed 为报告时点证据，不是本次独立复跑结果。
3. **Android 设备/AVD/Espresso/TalkBack/真机弱网未验证**：未连接设备/adb/模拟器，UI 渲染、旋转/进程重建、字体缩放、TalkBack、真实网络切换均仅 JVM/代码层证据。
4. **未运行 `npm run build`**（避免写入 dist）及 Android release 打包；类型检查/lint 已验证，但构建产物与包体未独立复核。
5. **Android lint 382 warnings 未逐项分类**；`announceForAccessibility` 弃用等编译警告仍在。
6. **G10 客户端提交 UI 范围**：Web 已提供最小提交表单（limit/force）；Android 无提交 UI（现有 Jobs 页面仅查询/恢复能力缺口见 Must-1），本报告不把 Android 提交 UI 作为 WP9 已交付项。

---

## 7. 最终结论

**FAIL**。

- 主路径实现质量较高：48 文件 fixture 逐字节一致、契约测试真实消费 fixture 解析分支、两端门禁全绿（Web 591 tests；Android 203 tests + lint 0 errors）、WP7/WP8 既有测试未回归。
- 但存在 3 项必须修复的 Must：
  1. **Must-1**：Android 缺少 `manual_resume` 手动恢复入口（仅有文案，无操作控件/调用），冻结 fixture `ui_must_offer_manual_resume` 未满足。
  2. **Must-2**：分页口径仍出现精确总数表述——Android 历史头部忽略 `lower_bound`（`ProfileFragment.kt:756`）；两端缺失 `total_scope` 仍显示“共 N 条”（Android 测试还固化了该行为）。
  3. **Must-3**：Web 批删 503 失败后单条“重试”绕过原 Idempotency-Key 且不触发对账，导致已成功删除被误报失败并保留陈旧列表/总数。
- 复审通过条件：修复以上 3 项 Must 并补对应回归测试（Android manual_resume 成功/403/409；Android 历史 lower_bound + 两端缺 scope；Web 单条失败项同 key 重试/对账），重跑 Web/Android 门禁与契约 fixture 校验；真实后端联调另行在隔离 staging 完成并保留证据。

---

## 8. 证据索引

- 契约权威：`E:\news\docs\implementation-reports\wp9-contract-v2\`（`README.md`、`expectations.json`、`manifest.sha256`、`verify.mjs`、44 fixtures）；Web 镜像 `E:\insight-web\tests\fixtures\contract-v2\`；Android 镜像 `E:\androidapp\app\src\test\resources\contract-v2\`。
- Web：`E:\insight-web\src\api\http.ts`、`src\utils\pagination.ts`、`src\api\account.ts`、`src\api\jobs.ts`、`src\views\ProfileView.vue`、`src\views\SearchView.vue`、`src\views\JobsView.vue`、`src\components\AppPager.vue`、`tests\contractV2.spec.ts`、`tests\wp9ProfileBatch.spec.ts`、`tests\wp9SearchContractView.spec.ts`、`tests\wp9JobsView.spec.ts`、`e2e\wp7-regression.spec.ts`、`e2e\support\mock-api.ts`。
- Android：`E:\androidapp\app\src\main\java\com\xmsb\app\data\model\Envelope.kt`、`Pagination.kt`、`AccountModels.kt`、`SearchModels.kt`、`JobModels.kt`；`data\remote\ApiCall.kt`、`ApiService.kt`；`data\repo\MeRepository.kt`、`JobRepository.kt`；`data\job\JobPolling.kt`；`ui\common\UiStateKit.kt`；`ui\profile\ProfileViewModel.kt`、`ProfileFragment.kt`；`ui\search\SearchViewModel.kt`；`ui\job\JobsViewModel.kt`、`JobsActivity.kt`；`app\src\test\java\com\xmsb\app\ContractV2Test.kt`、`ui\profile\ProfileViewModelBatchDeleteTest.kt`。
- 门禁证据：Web 本轮命令输出（2026-12-31 21:15，41 files/591 tests；typecheck/ESLint/stylelint exit 0）；Android 本轮 Gradle 输出（2026-12-31 21:14–21:16，BUILD SUCCESSFUL 2m15s，JUnit 33 suites/203 tests/0 failures/0 errors/0 skipped，lint 0 errors/382 warnings，`E:\androidapp\app\build\test-results\testDebugUnitTest\`、`E:\androidapp\app\build\reports\lint-results-release.*`）；三处 `verify.mjs` 输出与本报告 §1.3。

---

## 9. 第二轮复审（2026-12-31 21:36–21:50，最终结论）

- **最终结论：FAIL**（M1、M3 已关闭；M2 在原报告指出的路径上已修复，但同类口径缺口仍在 Android 分类浏览 `/v1/articles` 存在，M2 未完全关闭；另有 1 项 Web 新分页回归与门禁时序稳定性问题需处理）。
- 复审方式：未只信报告；逐项抽查修复后的源码/测试、独立重跑门禁（清全部大小写代理变量、Android 指定 JAVA_HOME/ANDROID_HOME 且 `--rerun-tasks`、未连设备、未改代码/测试/生产）。

### 9.1 复审门禁实际结果

| 端 | 命令 | 实际结果 |
|---|---|---|
| Web | `npm run test -- --reporter=dot`（proxy_left=empty） | **exit 0：41 files / 606 tests passed**（21:48，Duration 17.75s） |
| Web | `npm run typecheck` | exit 0 |
| Web | `npx eslint . --ext .ts,.vue`（只读，无 `--fix`） | exit 0，无输出 |
| Web | `npm run lint:style`（只读） | exit 0 |
| Android | `gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`（run 1，21:37–21:40） | **失败**：214 tests / 1 failed（`ProfileViewModelNullSafetyTest.clearHistory_dataNull_isSuccess_clearsLocalList_andNoNpe` 的本地 2s `awaitUntil` 超时，`GRADLE_EXIT=1`） |
| Android | 上述精确命令（run 2，21:41–21:44） | **失败**：214 tests / 2 failed（`HomeViewModelTest.articleListPublishesBeforeSlowRecommendationsTodosAndDistribution` 在 `HomeViewModelTest.kt:122` `assertNotNull(st.refreshedAt)` 失败 + 同一 `ProfileViewModelNullSafetyTest` 2s 超时；`GRADLE_EXIT=1`） |
| Android | 单测复跑 `:app:testDebugUnitTest --tests "com.xmsb.app.ui.profile.ProfileViewModelNullSafetyTest" --no-daemon` | **exit 0，BUILD SUCCESSFUL 23s**（单独运行通过，确认是时序敏感而非确定性失败） |
| Android | 上述精确命令（run 3，21:44–21:47，清代理后单独运行，无并行其他任务） | **exit 0，BUILD SUCCESSFUL in 2m 43s，54 actions executed**；JUnit **34 suites / 214 tests / 0 failures / 0 errors / 0 skipped**（`ContractV2Test` 10、`ProfileViewModelBatchDeleteTest` 7、`SearchViewModelTest` 11、`JobsResumeTest` 6）；lintRelease **0 errors / 382 warnings** |
| Android 稳定性 | 三次精确全量门禁结果：1 失败、2 失败、1 通过 | **门禁存在时序不稳定**（失败均为既有测试在负载/竞态下偶发，非确定性；详见剩余项 R3）。不能把一次通过报告为“稳定全绿”。 |
| 未运行 | Web build/Playwright、Android 设备/AVD/Espresso、真实后端联调 | 本轮未运行；实施报告中的 build/56 Playwright/设备证据未作为本轮独立复跑结果。 |

### 9.2 三项 Must 复核结论

| Must | 复审结果 | 独立核查证据 |
|---|---|---|
| **Must-1 Android manual_resume 手动恢复入口** | **已关闭** | `activity_jobs.xml:282` 新增 `btnResumeJob`；`JobsActivity.kt:65,168-173` 绑定点击并按 `JobsUiPresenter.resumeButton` 设置可见/可用/无障碍文案；`JobsViewModel.kt:174-247` `resumeEligible/resumeAllowed/resumeJob`：仅 `paused` 且 `next_action=manual_resume` 或 `resume_available=true` 可触发、`resuming` 防重复、`persistPollingIntent(true)`、成功后 `runner.startWithJob(scope(), resumed)` 以服务端返回 JobInfo 继续轮询（`JobPollingRunner.kt:47-52`），400/409/401/403/404 走 user-safe 文案且 409 刷新对账，不写 cancelled；`JobsResumeTest.kt` 6 用例（成功/防重复/403/409/可见性/错误脱敏）在门禁中 0 失败；`JobsUiPresenter.kt:16-52` 按钮/错误/列表项呈现也不再透出 raw `error_category`。注意：Activity 绑定仅有 JVM Presenter 测试，仍无设备 UI 验证（见 §6）。 |
| **Must-2 分页 `lower_bound`/缺失 `total_scope` 精确总数** | **部分关闭（仍有同类缺口，阻塞）** | 已修复且验证：Web `pagination.ts:12-25`（仅显式 exact 为“共 N 条”、缺失“至少 N 条（总数未确认）”）、`ProfileView.vue:101-118`（收藏/历史统一 `formatTotalLabel`）、`SearchView.vue:283-289,399-404`（缺失 scope 显示“共找到至少 N 条结果（总数未确认）”）、`AppPager.vue:39-61,84-100`（非 exact 隐藏 Element total，支持 hasMore 额外一页）、`CategoryView.vue:139-143,187-193,413-420,821-828,827-828`（已处理 scope，但存在新页数双加，见 R2）；Android `Pagination.kt:33-37,67-68,74-82`（仅 exact 为“共”、缺失/lower_bound/candidate/未知均“至少”；`isLowerBound` 缺失为 true；hasMore 额外一页）、`ProfileFragment.kt:756` 改用 `historyHeaderText`（`ProfileViewModel.kt:163-164` → `totalLabelText`）、`SearchViewModel.kt:767-778,878-883`（缺失 scope 保守 lower-bound、resultScopeText 明示“未声明精确总数”）；`ContractV2Test.kt:256-259` 已改断言 null→“至少 3 条”并通过。**剩余缺口**：Android 分类浏览 `/v1/articles` 仍不解析 `total_scope/count/has_more`（`ArticlePage` 只有 total/limit/offset/undatedExcluded，`ArticleRepository.kt:43-49,126-133`），`SearchViewModel.kt:610-643` 取 `repository.listArticles` 后 `browseTotal=pageResult.total`，直到 `headline` `:861` 和 `statusText` `:947` 仍输出“「大类」共 N 篇文章”并只按 total 算页数；缺 `total_scope`/lower_bound 时仍宣称精确总数（Web Category 已按同一规则改为“至少”，Android 未同步）。 |
| **Must-3 Web 批删 503 单条重试同 key/重放** | **已关闭（主路径；多上下文边界见 R4）** | `ProfileView.vue:382-395` 新增 `failedBatchContexts{key,ids}`；`455-475` 单条重试若命中失败上下文会展开原批次全部可见项并令 `useBatchApi=true`（`isBatch = targets.length>1 || Boolean(replayContext)`）；`500-508` 使用 `replayContext.key` 且请求体 `requestBatchIds` 为原批次 ids，同 key 同 body 命中服务端重放；`531-603` 200 后清上下文、按 `removed===true`/`already_absent`/失败处理、用 `favorite_total` 覆盖总数；`648-667` 在无移除项时也应用 favorite_total、列表已重载时进入 reconcile；`wp9ProfileBatch.spec.ts:383-455` 断言单条重试仍调 `batchRemoveFavorites`、同 key/同原 ids、不调用 `removeFavorite` 且最终收敛。仅剩多失败批次聚合重试边界 R4。 |

### 9.3 第二轮发现/剩余项（Should；R1/R2/R4 为遗留或新发现）

| 编号 | 问题与证据 | 影响/建议 |
|---|---|---|
| R1 | **Android 分类浏览未消费 `/v1/articles` 的分页契约**（Must-2 同类）：`ArticleRepository.kt:43-49` `ArticlePage` 与 `:126-133` 仅解析 total/limit/offset/undatedExcluded；`SearchViewModel.kt:610-643,861,947` 固定“共 N 篇文章”/按 total 算 lastPage。 | 若严格要求 `legacy_missing_scope` 覆盖所有列表，该项应并入 Must-2 修复：`ArticlePage` 解析 `total_scope/count/has_more`，`browseTotalScope/browseHasMore` 驱动“至少…（总数未确认）”及额外一页；补 Android 分类浏览 missing/lower_bound 测试。Web `CategoryView` 已做同等处理。 |
| R2 | **Web CategoryView lower_bound+has_more 页数双加（新回归）**：`CategoryView.vue:140-143` `totalPages` 已加 `(totalIsLowerBound && hasMore ? 1 : 0)`，`:823-828` 同时把该 `totalPages` 作为 `:total-pages` 且又传 `:has-more="hasMore"`；`AppPager.vue:39-42` 再对非 exact+hasMore 加 1，结果多出 1 页（例 total=25、size=20、lower_bound+has_more：Category 页数=3，AppPager 显示 4 页；`CategoryView.changePage` 无上限校验，`:540-544`）。 | 统一 AppPager 语义：Profile（`ProfileView.vue:95-111,1098,1204`）传基础页数 + hasMore；Category 应传基础页数（去掉 `:140-143` 的 +1 或在模板传 `basePages` 并不再让 AppPager 双加），并补 CategoryView lower_bound+has_more 页数测试。当前 `/v1/articles` 契约 exact 时不会触发，属非 exact/旧服务/防御路径。 |
| R3 | **Android 全量门禁时序不稳定（既有测试）**：三次精确门禁 2 次失败：`ProfileViewModelNullSafetyTest.kt:56-59,95` 本地 `awaitUntil` 仅 2s，全量并行负载下偶发超时；`HomeViewModelTest.kt:122` `assertNotNull(st.refreshedAt)` 偶发失败，对应 `HomeViewModel.kt:92,127` 的 `activeBlocks` 普通 `mutableSetOf` 跨 `Dispatchers.Default` 无同步读写、`:305-331` `syncOverall` 在 `_state.update` 外读取 `activeBlocks`/预计算 `refreshedAt` 而 `loading=activeBlocks.isNotEmpty()` 在 update lambda 内读取，存在 refreshedAt=null 且 loading=false 的竞态窗口（WP8 既有代码，本轮新测试/执行时序更易暴露）。 | 不改变本轮 Must 判定，但门禁可靠性不足：建议 `awaitUntil` 超时提高到 ≥10s 或用确定同步事件；`syncOverall` 在同一快照内计算 loading/refreshedAt 并同步保护 `activeBlocks`，补并发回归测试；报告门禁结果时注明偶发失败，不能只报一次通过。 |
| R4 | **Web 多失败批次聚合重试边界**：`ProfileView.vue:463-472` `replayContext = targets.map(...).find(...)` 只取第一个失败上下文，`requestBatchIds` 仅该上下文原 ids；`:500-505` 复用该单一 key；`:533` 响应后清空 `targets+requestBatchIds` 所有上下文。若同一页面先后有两批不同 key 的 503 失败（如 `[a,b]` 与 `[c,d]`），点“重试失败项”会把 4 项一起提交但只发 `[a,b]` 的同 key 重放请求，`c,d` 无结果被列为失败且原 key 上下文被清掉。 | 按失败上下文分组重试（每组原 key/original ids），或一次只允许重试同一 context；补双 503 批次聚合重试测试。 |
| R5 | **旧 Should 复核**：Web S1（safeMessage/Jobs）、S3（404/405 缺字段 failed/unconfirmed_remove + 对账）、S4（favorite_total 应用 + missing results 对账）、S5（chunk_failures 保留成功块）、S7（业务码/405/413 recovery）、S8（真实 GET 重试/Retry-After 冲突测试）、S10（旧服务 paused 文案）已按报告实现并在 Vitest 606/新测试中通过；Android S1（`SafeUserText.kt` + `JobsViewModel.kt:299-304,326-329` + `JobsUiPresenter`）、S7（`Envelope.kt:60-98` 含 40904/42203/40501/41301 与 `*_not_found`）、S8（头/体冲突、canary、405 回退测试存在且门禁通过）、S9（`JobPolling.kt:164-198` recovery 入指纹）已修复。 | 原 Should 关闭；Web `pagination.ts:7`、Android `Pagination.kt:30` 注释仍描述旧行为（“缺失返回 undefined 让调用方走旧兼容逻辑”/“缺失返回 null（旧服务，不宣称新口径）”），建议同步注释避免误导。 |

### 9.4 复审通过条件

- 关闭 **Must-2 残余**：Android 分类浏览 `/v1/articles` 接入 `total_scope/count/has_more`，按“仅 exact 显示精确总数”处理并支持保守下界/hasMore 额外页与测试。
- 修复 **R2**（Web CategoryView 页数双加）与 **R4**（多失败批次聚合重试按 context 分组）；建议同时处理 **R3** 测试/状态竞态稳定性后再宣称稳定全绿。
- 真实隔离后端联调、Web 全量 E2E/Playwright、Android 设备/AVD/Espresso/TalkBack 与构建产物仍为未验证项（同 §6）。

### 9.5 第二轮证据索引（增量）

- Web 新/改：`src/utils/pagination.ts`、`src/utils/safeMessage.ts`、`src/api/http.ts`、`src/api/account.ts`、`src/api/articles.ts`、`src/api/jobs.ts`、`src/components/AppPager.vue`、`src/views/ProfileView.vue`、`src/views/SearchView.vue`、`src/views/JobsView.vue`、`src/views/CategoryView.vue`；测试 `tests/contractV2.spec.ts`、`tests/wp9ProfileBatch.spec.ts`、`tests/wp9SearchContractView.spec.ts`、`tests/wp9JobsView.spec.ts`、`tests/components.spec.ts` 等。
- Android 新/改：`data/model/Pagination.kt`、`SafeUserText.kt`、`Envelope.kt`、`ui/job/JobsViewModel.kt`、`JobsActivity.kt`、`JobsUiPresenter.kt`、`data/job/JobPollingRunner.kt`、`JobPolling.kt`、`ui/profile/ProfileViewModel.kt`、`ProfileFragment.kt`、`ui/search/SearchViewModel.kt`、`res/layout/activity_jobs.xml`；新增 `JobsResumeTest.kt`（6）、扩展 `ContractV2Test.kt`（10）、`ProfileViewModelBatchDeleteTest.kt`（7）、`SearchViewModelTest.kt`（11）。
- 门禁日志：Android 第三轮 JUnit XML `E:\androidapp\app\build\test-results\testDebugUnitTest\TEST-*.xml`（34 suites/214 tests/0 failures）、lint `E:\androidapp\app\build\reports\lint-results-release.xml`（0 errors/382 warnings）；Web 本轮运行输出（21:48，41 files/606 tests）；三次 Android 运行输出见上表。

---

## 10. 第三轮最终复审（2026-12-31 22:04–22:09，最终结论：PASS）

- **最终结论：PASS**。第二轮剩余 Must-2 同类缺口（Android 分类浏览 `/v1/articles` 分页口径）已修复；R2（Web CategoryView 页数双加）、R3（HomeViewModel 竞态与测试超时）、R4（Web 多失败批次聚合重放）、R5（注释）均已关闭；M1/M2/M3 全部关闭，无阻塞 Must。
- 复审方式：抽查源码/测试实现（不只信报告），独立复跑 Web 与 Android 门禁（清全部大小写代理变量；Android 指定 JAVA_HOME/ANDROID_HOME 且 `--rerun-tasks`；未连接设备；仅修改本报告，未改代码/测试/生产，未 commit/push）。

### 10.1 第三轮门禁实际结果

| 端 | 命令 | 实际结果 |
|---|---|---|
| Web | `npm run test -- --reporter=dot`（proxy_left=empty） | **exit 0：41 files / 609 tests passed**（22:06:46，Duration 15.80s） |
| Web | `npm run typecheck` | exit 0，`vue-tsc --noEmit` 无错误 |
| Web | `npx eslint . --ext .ts,.vue`（只读，无 `--fix`） | exit 0，无输出 |
| Web | `npm run lint:style`（只读，无 `--fix`） | exit 0 |
| Android | `gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`（proxy_left=empty；`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`ANDROID_HOME=D:\androidstudio\android-sdk`） | **exit 0，BUILD SUCCESSFUL in 2m 15s，54 actionable tasks**；本轮回跑一次即通过 |
| Android | JUnit XML 汇总 | **34 suites / 218 tests / 0 failures / 0 errors / 0 skipped**；`ContractV2Test` 10、`ProfileViewModelBatchDeleteTest` 7、`JobsResumeTest` 6、`SearchViewModelTest` 14、`HomeViewModelTest` 3、`ProfileViewModelNullSafetyTest` 3，均 0 失败 |
| Android | lintRelease | **0 errors / 382 warnings**（warnings 未逐项分类，不宣称无问题） |
| 未运行 | 真实后端联调、Web build/Playwright（独立复跑）、Android 设备/AVD/Espresso/TalkBack | 本轮未运行；分别仍是未验证/依赖后端项（见 §6 与 §10.4） |

### 10.2 修复实现抽查（逐项验证）

| 项 | 结论 | 独立核查证据 |
|---|---|---|
| **Android 分类浏览分页口径（原 Must-2 残余）** | **已关闭** | `ArticlePage` 新增 `totalScope/count/hasMore/asOf` 及 `pageMeta`（`ArticleRepository.kt:47-76`），`listArticles` 用 `parsePageMeta(env.meta)` 解析（`:150-163`）；`SearchViewModel.kt:141-144` 新增 `browseTotalScope/browseHasMore`，`:641-655` 解析 `effectiveHasMore` 与 non-exact lastPage 处理，`:667-669` 写入状态；`:837-855` `browseIsLowerBound/browseScopeMissing/browseTotalText/totalPages`：仅显式 exact 为“共 N 篇文章”，缺失为“至少 N 篇文章（总数未确认）”，lower_bound/candidate/未知为“至少 N 篇文章”，总页数走 `pageCountForScope`；`:913,999` headline/status 均用 `browseTotalText`；`SearchViewModelTest` 14 用例（含 3 个分类浏览用例）与 `ContractV2Test` 10 用例通过。 |
| **R2 Web CategoryView 页数双加** | **已关闭** | `CategoryView.vue:140` 新增 `baseTotalPages`，`:141-144` 保留带额外页的 `totalPages` 用于内部 guard，`:823-828` 向 `AppPager` 传 `:total-pages="baseTotalPages"` 与 `:has-more="hasMore"`（只让 AppPager 加一次）；`changePage` 增加 `next<1 || next>totalPages` 拒绝（`:540-543`）；`category.spec.ts:524-527` 覆盖 total=20/pageSize=10/lower_bound+has_more 显示 3 页、第 3 页 offset=20、越界 99 拒绝；`AppPager` 仍按 base+1 语义（`tests/components.spec.ts:204-219`），Vitest 609 通过。 |
| **R3 HomeViewModel 竞态与测试时序** | **已关闭** | `HomeViewModel.kt:89-96` 新增 `lock` 与 `isCurrentSeq`；`load/retryBlock/cancelBlock/startBlock` 均 `synchronized(lock)`（`:103-154`），各 fetch 开始处做 stale seq 检查（`:171,212,242,277`）；`finishBlock` 在锁内移除 activeBlocks/blockJobs 并判定 when sync（`:312-323`）；`syncOverall` 在同一把锁+同一快照内算 `idle/failed/refreshedAt` 并单次 `_state.update { loading=!idle, refreshedAt }`（`:330-359`），消除 loading=false/refreshedAt=null 窗口；`HomeViewModelTest.kt:129-159` 增加 60 轮并发回归；`TestSupport.kt:38` 与 `ProfileViewModelNullSafetyTest.kt:56` 的 `awaitUntil` 超时提高到 10s，后者 `called` 改为 `ConcurrentHashMap.newKeySet()`（`:79`）；本轮全量门禁 34/218 全过（上一轮曾因 2s 超时/竞态失败，现已稳定）。 |
| **R4 Web 多失败批次聚合重试** | **已关闭** | `ProfileView.vue:462-482` 按 `failedBatchContexts` 收集 `selectedContexts`；当存在多个 context 或混合新选择时按 context 分组（每组过滤当前可见/非 pending 项），串行 `await removeFavorites(groupIds)`；单 context 路径仍展开原批次并用原 key + 原 `requestBatchIds`（`:483-529`）；200 仅清本组 `targets/requestBatchIds` 上下文（`:554`）；`wp9ProfileBatch.spec.ts:589+` 新增 [a,b]/[c,d] 两批 503 聚合重试用例并通过。 |
| **R5 注释同步** | **已关闭** | Web `pagination.ts:7` 说明缺失仍按“至少/总数未确认”保守处理；Android `Pagination.kt:30-34` 说明缺失返回 null 标识“未声明”，但 isLowerBound/totalScopeLabel/pageCountForScope 均保守处理。 |
| **M1 Android manual_resume** | **保持关闭** | 第二轮已核查 `btnResumeJob`/`JobsActivity`/`JobsViewModel.resumeJob`（`:174-247`）/`JobsResumeTest` 6 用例；本轮门禁仍 6/6 通过。 |
| **M2 其余原路径** | **保持关闭** | Web `formatTotalLabel`/Profile/Search/AppPager/Category；Android `Pagination`/ProfileFragment 历史头部/Search 搜索与分类浏览均为仅 exact 精确；Vitest 609 与 Android 218 通过。 |
| **M3 Web 503 单条重试** | **保持关闭** | 第二轮已核查 `failedBatchContexts` 原 key+原请求体重放；R4 修复扩展多组场景；`wp9ProfileBatch.spec.ts` 相关用例通过，Vitest 609。 |

### 10.3 最终 Must/Should 状态

- **Must：0 项开放**。原 M1（Android 手动恢复入口）、M2（分页 lower_bound/缺失 scope 精确总数，含 Android 分类浏览残余）、M3（Web 503 单批/多批重试同 key 重放）均关闭并有测试/门禁证据。
- **Should：第二轮 R1–R5 全部关闭**；未发现新的阻塞 Must。仍有以下非阻塞观察：
  1. Android lintRelease 仍为 **0 errors / 382 warnings**（既有存量，未逐项分类；不把 0 errors 说成无问题）。
  2. Android `SearchViewModel.kt:648-654` 浏览模式 lastPage 使用 `pageCountForScope(..., currentPage)`，非 exact+hasMore 时页数随当前页增长（保证至少可多翻一页），不同于 Web 固定 base+1；两者均无精确总数误导，属实现差异非缺陷。
  3. 真实后端联调、设备 UI 路径与构建产物仍需后续验收（见 §10.4）。

### 10.4 仍未验证 / 依赖后端项（不因 PASS 而消失）

1. **真实隔离 `news-insight` 后端联调未运行**：批删真实事务/幂等重放/409/503/404-405、统一 `error` 对象、`total_scope/count/has_more`（含 favorites/history JOIN COUNT 修复）、job `recovery`/manual_resume/202 重放等仍需 disposable staging HTTP+DB 断言；客户端证据仍为冻结 fixture + mock。
2. **Web 全量 Playwright/E2E 与 build 未在本轮独立复跑**：本轮独立运行 Vitest/typecheck/只读 ESLint/stylelint；实施方第三轮报告称 `npm run build` 与定向 Playwright 38 passed，未作为本轮独立证据。
3. **Android 设备/AVD/Espresso/TalkBack/真机弱网未验证**：未连接设备/adb/模拟器；新增手动恢复按钮 Activity 绑定、分类浏览文案/分页仅 JVM Presenter/ViewModel 测试，无设备 UI 实测。
4. **Android lint 382 warnings、Kotlin 弃用告警未清理/分类**；未跑 assembleRelease/CI 全流程。

### 10.5 最终结论

**PASS**（WP9 客户端 Web + Android 契约接入，在冻结 fixture + mock 契约 + 本轮实测门禁范围内通过；真实后端联调与设备验收按 §10.4 另行完成）。

### 10.6 第三轮证据索引（增量）

- Web：`src/views/CategoryView.vue`、`src/views/ProfileView.vue`、`src/utils/pagination.ts`、`src/components/AppPager.vue`、`tests/category.spec.ts:510-530`、`tests/wp9ProfileBatch.spec.ts:589+`、`tests/components.spec.ts:197-220`；本轮输出：41 files/609 tests、typecheck/ESLint/stylelint exit 0。
- Android：`data/repo/ArticleRepository.kt:47-76,150-163`、`ui/search/SearchViewModel.kt:141-144,641-669,837-855,913,999`、`ui/home/HomeViewModel.kt:89-154,171,212,242,277,312-360`、`TestSupport.kt:38`、`ui/home/HomeViewModelTest.kt:129-159`、`ui/profile/ProfileViewModelNullSafetyTest.kt:56,79`、`ContractV2Test.kt`（10）、`SearchViewModelTest.kt`（14）；本轮输出：`BUILD SUCCESSFUL in 2m 15s`，JUnit 34 suites/218 tests/0 fail/0 error/0 skipped，lint 0 errors/382 warnings，`E:\androidapp\app\build\test-results\testDebugUnitTest\TEST-*.xml`、`E:\androidapp\app\build\reports\lint-results-release.xml`。

