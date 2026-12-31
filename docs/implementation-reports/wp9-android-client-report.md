# WP9 Android 客户端契约接入报告

- 日期：2026-12-31（Asia/Shanghai）
- 子代理：wp9-android
- Timeline：tree=tree-3415291689184691；tasks=wp9,wp9-fixture,wp9-batch-api,wp9-idempotency,wp9-contract-tests；shared task=task-23
- 状态：**完成**（本地实现 + JVM 契约/集成测试 + lintRelease 门禁通过；未触碰生产、未提交）
- 仓库：`E:\androidapp`（基线 branch=main，HEAD=`97fbf756066fb19da4cd017b01081ae74fbef403`，基线 dirty 73 项；本轮未 commit/push/reset/clean，原有 dirty/untracked 均保留）

## 1. 范围与约束

- 只修改 `E:\androidapp` 与新增本报告；未改后端 `E:\news-insight`、Web `E:\insight-web`、crawler `E:\news` 业务代码/配置/数据库。
- 未连接设备/adb/模拟器，未运行 Espresso/AVD；未访问生产或发送生产请求；未打印/写入密钥、token、用户信息或真实正文。
- 未创建额外 subagent；未 commit/push/reset/clean。
- 最终门禁前循环清空全部大小写代理环境变量并验证 `proxy_left=` 为空（该环境存在大小写重复项，单次删除会残留变体），设置 `JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`、`ANDROID_HOME=D:\androidstudio\android-sdk`。

## 2. 交付内容与契约覆盖

### 2.1 权威契约镜像 + manifest 校验

- 将 `E:\news\docs\implementation-reports\wp9-contract-v2` 全部 **48 个文件**（44 fixture + expectations.json + README.md + verify.mjs + manifest.sha256）逐字节镜像到 `E:\androidapp\app\src\test\resources\contract-v2`；镜像前后 SHA-256 一致，无多余/缺失文件。
- 权威 `manifest.sha256` 的 SHA-256：`5ec14584d5baacee8d6f4d58922197c2eeee1eb74628003fd927e03a3963477c`。
- 新增 `ContractV2Test` 先校验 `manifest.sha256` 固定哈希、覆盖 47 个非 manifest 文件且逐文件 SHA-256 匹配、无额外/缺失文件，再读取 `expectations.json` 消费断言。
- 旧 `app/src/test/resources/contract` 与旧契约测试未改动。

### 2.2 统一错误解析与 recovery 分类

- `ApiCall.parseApiError` 保持兼容旧顶层信封、旧 `error` 对象、FastAPI `detail`；解析 `error.code/status/message/details/retryable`、`retry_after_seconds`、`retry_after_at`（新增 `ApiException.retryAfterAt`）与响应头 `Retry-After`（头优先）。
- 新增 `RecoveryClass` 与 `recoveryClassOf/classifyRecovery`：401→`reauth`、403→`permission`、404/业务 not_found→`not_found`、409→`conflict`、400/422→`validation`、429/503/504 且 retryable=true 且有等待时间→`retry_wait`、其余 5xx/网络/超时/retryable=false→`retry_later`、2xx code=0→`none`。
- 新增 `BizCode.IDEMPOTENCY_KEY_CONFLICT=40904`、`BATCH_TOO_LARGE=42203`。
- `UiCopy.userSafeMessage/recoveryAction`：过滤 traceback/SQL/provider/内部 URL 等疑似内部内容并回退到分类安全文案；`errorText` 追加 retry-after；Article/Profile/Search/Jobs 关键错误路径改用安全文案。
- `ContractV2Test.errors_contractV2_parseAndRecoveryClassMatchExpectations` 遍历 expectations 的 20 个错误 fixture，断言 HTTP 状态、业务码、机器码、展示文案、retryable、retry_after_seconds/at、Retry-After 头、recovery_class、旧/top-level 与嵌套 error 形状、details、写请求不自动重试；非 batch 条目断言 GET 自动重试策略与 expectations 一致。

### 2.3 分页 `total_scope/count/has_more`

- 新增 `PageMeta/parsePageMeta/normalizeTotalScope/totalScopeLabel/pageCountForScope`：
  - `exact` 精确；`lower_bound` 与旧 `candidate` 别名按下界；未知值保守按 `lower_bound`；缺失 `total_scope` 按旧服务兼容（不崩溃）。
  - `has_more` 优先服务端，其次 exact 用 `offset+count<total` 推算；lower_bound 保守。
- `MeRepository.favorites/history` 返回扩展 `MePage`（count/limit/offset/has_more/total_scope/as_of）并保留旧构造兼容。
- `ProfileViewModel/ProfileFragment`：收藏/历史记录 total_scope/has_more；下界显示“至少 N 条”，不显示精确“共 N 条”；lower_bound+has_more 允许翻到下一页；缺失字段兼容旧服务。
- `SearchModels/SearchViewModel`：新增 WP1 字段 `semantic_status/fallback_reason/fallback_message/embedding_coverage/semantic_candidates_truncated`、`semantic.candidates_truncated/keyword_truncated/keyword_complement_*`、item `retrieval`、`relevance.semantic_score`；`totalIsLowerBound/isTruncated` 覆盖 keyword/semantic/hybrid 与截断分项；补充回退文案（非失败）、语义索引更新中、关键词补集（非语义命中）提示；区分语义候选截断 / 关键词候选截断 / 关键词补集截断。
- 分页测试：`ContractV2Test.pagination...` 验证 articles/favorites/history fixture 的 meta、count/has_more 公式、IDs、as_of 与展示文案；搜索测试遍历 6 个 search fixture 并用真实 `SearchViewModel` 断言“至少找到”、fallback 文案、索引更新中、补集提示与截断区分。

### 2.4 收藏批量删除（`POST /v1/me/favorites/batch-delete`）

- `ApiService` 新增批量端点（带 `Idempotency-Key` 头）；`MeRepository.batchDeleteFavorites` 解析顶层 `data`，缺失视为失败不猜测成功；`BatchDeleteResponse/Item` 字段可空以兼容缺失字段。
- `ProfileViewModel.removeFavorites` 改造：
  - 优先批量端点，按 ≤100 分块，每块独立 key；同一块 503 重试复用同 key，用户重试失败项复用同 key；409 `idempotency_key_conflict` 不自动重试、不扣减、不换 key 地原样重试会冲突——冲突后清除该块 key，用户新动作生成新 key。
  - 200 仅 `results[].removed===true` 本地移除并计为已删；用 `data.favorite_total` 覆盖本地总数（并标 exact）；`already_absent` 不计本次删除（由刷新对账从视图移除）；`invalid` 逐项进入 `favRemoveInvalid` 并在页面提示；`failed` 仅 retryable=true 进入可重试 `favRemoveFailed`；未知 status 保留提示不猜成功；`results` 缺失不崩溃、不猜成功、若有 `favorite_total` 则据此刷新对账。
  - 503/网络/超时：不先扣减；503 retryable=true 按 `Retry-After`（上限 60s）同 key 有界重试 1 次；最终失败保留条目与可重试状态。
  - 409/404/405/不可解析等不猜测成功；端点 404/405（含客户端无法解析批量响应的安全降级）回退逐条 DELETE，限并发 3，仅 `removed===true` 扣减，false/null 交给刷新对账；回退后本 VM 生命周期不再打批量端点。
  - 与现有 pending page/过期响应 seq/单条去重/刷新有效页/末页回退/只读错误态整合。
- `ProfileFragment` 显示无效/未变更逐项提示与 lower-bound 总数文案；`retryFailedFavorites` 只重试可重试失败项。
- 测试：`ContractV2Test.batchDelete...` 验证 success/replay fixture 计数恒等式、逐项状态、removed/not_removed、meta、replay 头与 503 错误解析；`ProfileViewModelBatchDeleteTest` 6 个用例覆盖成功路径（仅 removed=true、favorite_total 覆盖、already_absent 不扣减、刷新）、503 同 key 重试且等待期不扣减、503 持续失败后用户重试复用 key、409 不自动重试且新动作换 key、404 回退逐条并缓存、invalid/failed/未知状态与 results 缺失不崩溃不猜成功。

### 2.5 作业契约

- `JobInfo` 新增 `recovery`（state/paused/reason_code/reason/retry_after/retry_after_seconds/next_action/resume_available/auto_resume/auto_resume_enabled/auto_resume_attempts/auto_resume_max_attempts/auto_resume_exhausted）、`idempotent_replay`、`recovery_attempts/last_recovery_at`；`analysis_run_id` 使用兼容数字/字符串的反序列化器（旧 fixture "ar-1"、新 fixture 101 均可解析）。
- 新增 `deriveJobViewState/isJobPaused`：按契约 9 条优先级派生 cancelled/failed/partial/degraded/succeeded/paused/queued/running/unknown；paused 由 queued + recovery.paused/error_category/正等待时间+error_category 派生；旧服务无 recovery 兜底；停止轮询不生成 cancelled。
- `JobPollingPolicy` 新增 `viewState/isPaused/pauseReason/pausedLabel/recoveryNotice`：paused 显示预算/熔断原因与下一步；budget wait 保留“排队等待重试/预计/约 N 秒”；circuit 冷却已过且 manual_resume 时显示“已暂停（模型服务熔断）：冷却已结束，需手动恢复”，不显示虚假自动倒计时；`recoveryNotice` 提供用户可操作下一步。
- `JobsViewModel` 暴露 `viewState`/`pausedWarning`，`buildRetryText` 优先展示 paused/手动恢复引导；保留 WP8 的列表 single-flight/seq/取消、详情 merge 列表、SavedState 恢复与停止轮询不伪造 cancelled。
- `JobRepository.submit` 既有 `Idempotency-Key` 保留；fixture 验证 accepted/replay 同 job_id 与 `idempotent_replay` false/true。
- 测试：`ContractV2Test.jobs...` 遍历全部 job fixture 断言 view_state、recovery 全字段、partial/degraded/succeeded/failed/cancelled/paused 展示、idempotent_replay、旧服务兜底与未知状态；`jobsViewModel...` 用真实 JobsViewModel 验证 paused 预算/熔断引导、无虚假倒计时、手动恢复提示与停止轮询不伪造 cancelled。

### 2.6 历史单写与详情 fixture

- 验证 `ArticleViewModel` 不在详情成功后 POST `recordHistory`；主代码中仅保留 Repository/ApiService 兼容入口（grep 确认无 ViewModel 调用），后端详情 GET 为唯一正常写者。
- `ArticleDetail` 增加 `content` 字段兼容契约 fixture；`ArticlePayload` 纯文本回退 `body ?: content`；`ContractV2Test` 解析 `article-detail.json` 并断言 `is_favorite=true`、正文/正文 HTML 存在、可生成非空主载荷、history_write_owner 规则。

## 3. 修改文件清单

### 3.1 生产代码（`app/src/main/java/com/xmsb/app/`）

| 文件 | 变更 |
|---|---|
| `data/model/Envelope.kt` | `ApiException.retryAfterAt`、`RecoveryClass/classifyRecovery/recoveryClassOf`、新增业务码 |
| `data/remote/ApiCall.kt` | 解析 `retry_after_at`/嵌套 error/头优先等待，保持旧形状兼容 |
| `data/model/Pagination.kt`（新增） | `PageMeta/parsePageMeta/normalizeTotalScope/totalScopeLabel/pageCountForScope` |
| `data/model/AccountModels.kt` | `BatchDeleteRequest/Item/Response` |
| `data/model/ArticleDetailModels.kt` | `content` 兼容字段 |
| `data/model/SearchModels.kt` | WP1 搜索 additive 字段、embedding_coverage、retrieval、semantic_score |
| `data/model/JobModels.kt` | `JobRecovery`、recovery/idempotent_replay 字段、FlexibleStringSerializer、`deriveJobViewState/isJobPaused` |
| `data/job/JobPolling.kt` | `viewState/isPaused/pauseReason/pausedLabel/recoveryNotice`、paused 状态文案 |
| `data/remote/ApiService.kt` | 批量删除收藏端点 |
| `data/repo/MeRepository.kt` | 分页 meta 解析、`batchDeleteFavorites` |
| `ui/common/UiStateKit.kt` | `userSafeMessage/recoveryAction/errorText` 安全文案 |
| `ui/profile/ProfileViewModel.kt` | 批量删除、幂等 key/重试/回退、分页口径与状态 |
| `ui/profile/ProfileFragment.kt` | lower-bound 页签文案、无效/未变更逐项提示 |
| `ui/search/SearchViewModel.kt` | 截断/下界口径、fallback/索引更新/补集提示与截断区分 |
| `ui/job/JobsViewModel.kt` | viewState/pausedWarning/retry 引导 |
| `ui/article/ArticlePayload.kt` | `body/content` 正文回退 |
| `ui/article/ArticleViewModel.kt` | 安全错误文案 |
| `docs/api/api-contract.md` | 记录契约 v2 增量（错误信封/批量删除/分页/Job/历史单写/幂等） |

### 3.2 测试与资源

- 新增 `app/src/test/resources/contract-v2/**`：48 个文件（逐字节镜像）。
- 新增 `app/src/test/java/com/xmsb/app/ContractV2Test.kt`（8 个测试）。
- 新增 `app/src/test/java/com/xmsb/app/ui/profile/ProfileViewModelBatchDeleteTest.kt`（6 个测试）。
- 修改 `app/src/test/java/com/xmsb/app/TestFixtures.kt`（增加 contract-v2 读取辅助，旧 contract 读取不变）。
- 证据日志：`E:\androidapp\logs\wp9-android-final-gate.log`。

> 说明：仓库原有未提交改动（含 WP8 修改）均保留；上表为本轮新增/改动部分。未 commit/push/reset/clean。

## 4. 测试命令与结果

### 4.1 最终门禁（实跑）

```powershell
# 循环清空全部大小写代理变量（已验证 proxy_left 为空）
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks
```

结果：
- **BUILD SUCCESSFUL in 5m 13s**（54 tasks executed，`--rerun-tasks` 全量重跑）
- JVM 单测：**33 suites / 203 tests / 0 failures / 0 errors / 0 skipped**
  - 原有测试 189 个全部通过；新增 14 个测试全部通过（`ContractV2Test` 8、`ProfileViewModelBatchDeleteTest` 6）
- `lintRelease`：**通过，0 errors / 382 warnings**（均为 Warning；告警未逐项分类，见未验证项）
- 证据：`E:\androidapp\app\build\test-results\testDebugUnitTest\TEST-*.xml`、`E:\androidapp\app\build\reports\lint-results-release.html/xml`、`E:\androidapp\logs\wp9-android-final-gate.log`

### 4.2 契约校验

- 镜像复制后脚本核对：48 文件、manifest SHA-256 与权威一致、所有文件哈希匹配、无多余/缺失。
- JVM `ContractV2Test` 每次先跑 manifest 校验（固定权威 manifest 哈希 + 逐文件哈希 + 文件集合相等）再读取 expectations。

## 5. 未验证项 / 边界

1. **无设备/AVD/真机/Espresso/instrumented**：未验证真实 UI 渲染、TalkBack、旋转/进程重建、字体缩放、横屏/窄屏、弱网/飞行模式、实际点击与滚动；新增文案/布局仅通过编译、JVM 测试与 lint（无 UI 截图/仪器测试证据）。
2. **无真实后端/隔离 staging 联调**：契约由权威 fixture + expectations 驱动；批量删除端点、统一 `error` 对象、recovery 字段、`total_scope`、幂等键重放等需后端实际部署后做真实 HTTP/数据库断言；当前客户端对旧服务/未部署端点做了兼容（404/405 回退、缺失字段兜底、409/503 处理）。
3. **真实弱网/超时重试时序未实测**：503 重试等待在 JVM 测试注入 sleeper 以立即返回；生产实现按 Retry-After（上限 60s）真实 delay。未做物理网络切换/30s 超时真实验证。
4. **未运行 assembleRelease / CI 全流程**：按任务仅运行 `:app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`；未做 Release 打包/签名/CI。
5. **lint 382 warnings 未分类**：无 error；warning 为既有存量及弃用 API 等（本轮未逐项清理）。
6. **未做生产/后端/Web 改动与验证**：未触碰生产配置、数据库、容器、后端/Web 代码；未运行后端/Web 测试。
7. **未提交**：工作区改动仍未提交，等待 lead 统一审查/集成/提交。

## 6. 是否触碰生产

**否。** 未向生产环境发送请求、未修改生产配置/数据库/容器/密钥，未连接设备/adb/模拟器；未 commit/push/reset/clean。

---

## 7. 独立审查（wp9-clients-review.md）修复记录（2026-12-31 晚）

复审结论 FAIL（Android 相关 2 Must + 多项 Should）；本轮已完成 Android 侧全部 Must 与建议 Should 修复，并重跑门禁。报告正文 §1–§6 为第一轮实施记录，本节为复审修复增量。

### 7.1 Must 修复

- **M1 手动恢复入口（manual_resume / ui_must_offer_manual_resume）**：
  - `activity_jobs.xml` 新增 `btnResumeJob`（“恢复作业”，默认 gone，最小高度 48dp）；`JobsActivity` 绑定点击 → `viewModel.resumeJob()`，按 `JobsUiPresenter.resumeButton(state)` 设置可见/可用/文案/无障碍描述。
  - `JobPollingRunner.startWithJob(scope, job)` 支持以 resume 返回的 `JobInfo` 继续轮询；`JobsViewModel.resumeJob()` 仅在 `view_state=paused` 且 `recovery.next_action=manual_resume` 或 `recovery.resume_available=true` 时可用；`resuming` 防重复点击；成功后持久化轮询意图、以返回 JobInfo 恢复轮询并合并列表，不伪造 cancelled/成功。
  - 错误处理：403 → “当前账号无权限恢复该作业，请联系管理员”；409 / `job_not_resumable` → “作业当前状态不可恢复，已刷新最新状态”并调用 `refreshNow` 对账；401 → 重新登录提示；404 → 不存在/已过期；其他走 `UiCopy.errorText` user-safe 文案；`resume_available=false` 时入口可见但禁用并提示联系管理员。
  - 新增 `JobsUiPresenter`（纯 Kotlin UI 呈现层，Activity 使用、JVM 可测）与 `JobsResumeTest`（6 用例）：成功调用 + 返回 JobInfo 继续轮询 + 停止不伪造 cancelled；在途防重复；403 权限安全文案；409 刷新对账；显示条件（paused+budget/manual、resume_available=false 禁用、queued 隐藏）；错误脱敏。
- **M2 分页下界/缺失口径**：
  - `Pagination.kt`：仅显式 `total_scope=exact` 显示“共 N 条”；`lower_bound`、`candidate`、未知值以及旧服务**缺失 `total_scope`** 一律保守显示“至少 N 条”；`PageMeta.isLowerBound()` 对缺失 scope 返回 true；`pageCountForScope` 对非 exact + `has_more=true` 至少多给一页，exact 仍按 total 推导。
  - `SearchViewModel`：缺失 `total_scope` 走保守 lower-bound（`totalIsLowerBound=true`，标题/状态“至少找到 N 条结果”，`resultScopeText` 输出“服务端未声明精确总数（total=N）”），不再宣称精确“共找到 N 条”。
  - `ProfileFragment` 历史头部改用 `viewModel.historyHeaderText(total, scope)`（内部调用 `totalLabelText`，与分页器同一口径）；收藏/历史分页器与头部对 lower_bound/缺失 scope 均显示“至少 N 条”。
  - 测试：`ContractV2Test` 更新 `totalScopeLabel(3,null)="至少 3 条"` 及 missing/candidate/unknown/lower_bound/exact+has_more 断言；新增 `profilePagination_historyHeaderAndMissingScopePages_areConservative` 页面级 ViewModel 测试（missing scope 收藏、lower_bound 历史头部/翻页、exact 头部、无 scope 头部）；`SearchViewModelTest` 原 exact 用例显式传 `totalScope="exact"`，新增 missing scope 保守断言与 candidate/未知 scope 用例。
- **Web Must-3** 属 Web 侧，不在本 Android 任务范围，未修改 Web。

### 7.2 Should 修复（Android）

- **S1 Jobs 错误/分类原文展示**：新增 `SafeUserText.kt`（`safeUserText` 过滤 traceback/SQL/provider/http(s)/internal server error 等；`errorCategoryUserLabel` 将内部 error_category 映射为安全标签，未知分类显示“作业执行异常”）；`UiCopy.userSafeMessage` 复用该过滤。`JobsViewModel` 对 `jobError/pollError` 脱敏并新增 `errorCategoryLabel`（保留原始 `errorCategory` 仅内部/测试使用）；`JobsUiPresenter.errorText/itemMeta` 与 `JobsActivity` 不再显示任何 raw error_category 或 raw error；`JobPollingPolicy.recoveryNotice` 失败/暂停原因同样过滤。补 canary 测试（provider/SQLSTATE/Traceback/internal URL）。
- **S7 业务码/边缘分类**：`CONFLICT_BIZ_CODES` 增加 `40904`；`VALIDATION_BIZ_CODES` 增加 `42203/40501/41301`；`NOT_FOUND` 支持 `*_not_found` 机器码；405/413 对齐 Web 归 `validation`；补 HTTP 200 旧 envelope 仅业务码 40904/42203/40402 及 405/413/404 分类测试。
- **S8 测试缺口**：新增 Retry-After 头/体冲突头优先测试（头 3s vs body 10s → 3s）；错误过滤 canary 用例；`ProfileViewModelBatchDeleteTest` 新增 405 回退逐条 DELETE 测试（只 removed===true 扣减、缓存回退）；`ContractV2Test` 错误 fixture 数量断言修正为 21 并文案一致。
- **S9 changeFingerprint**：加入 recovery（state/paused/reason_code/next_action/retry_after_seconds/auto_resume_attempts/auto_resume*/resume_available/exhausted），补“仅 recovery 变化指纹必变、未变副本指纹相同”测试。
- S3–S6/S10 为 Web 侧 Should，未在本 Android 任务范围修改。

### 7.3 本轮新增/修改文件（增量）

- 新增：`app/src/main/java/com/xmsb/app/data/model/SafeUserText.kt`、`app/src/main/java/com/xmsb/app/ui/job/JobsUiPresenter.kt`、`app/src/test/java/com/xmsb/app/ui/job/JobsResumeTest.kt`。
- 修改：`Pagination.kt`、`Envelope.kt`、`UiStateKit.kt`、`JobPolling.kt`、`JobPollingRunner.kt`、`JobsViewModel.kt`、`JobsActivity.kt`、`activity_jobs.xml`、`SearchViewModel.kt`、`ProfileViewModel.kt`、`ProfileFragment.kt`、`docs/api/api-contract.md`、`TestFixtures.kt`、`ContractV2Test.kt`、`SearchViewModelTest.kt`、`ProfileViewModelBatchDeleteTest.kt`。
- Fixture 镜像未改动，manifest SHA-256 仍为 `5ec14584d5baacee8d6f4d58922197c2eeee1eb74628003fd927e03a3963477c`。
- 旧 `contract/` 镜像与 WP7/WP8 既有测试未破坏。

### 7.4 复审修复后门禁结果

- 环境：循环清空全部大小写代理变量（`proxy_left=` 为空）；`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`ANDROID_HOME=D:\androidstudio\android-sdk`。
- 命令：`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`
- 结果：**BUILD SUCCESSFUL in 3m 4s**（54 tasks executed）。
  - JVM 单测：**34 suites / 214 tests / 0 failures / 0 errors / 0 skipped**（原 203 + 新增/扩展 11：`ContractV2Test` 8→10、`ProfileViewModelBatchDeleteTest` 6→7、`SearchViewModelTest` 9→11、新增 `JobsResumeTest` 6）。
  - `lintRelease`：**0 errors / 382 warnings**（均为 Warning，未逐项分类）。
- 证据：`E:\androidapp\logs\wp9-android-review-fixes-gate.log`、`E:\androidapp\app\build\test-results\testDebugUnitTest\TEST-*.xml`、`E:\androidapp\app\build\reports\lint-results-release.html/xml`。
- 仍未验证项与 §5 相同：无设备/AVD/Espresso/TalkBack/真机弱网（本轮新增为 JVM ViewModel + 纯 UI Presenter 测试，Activity 绑定未在设备上执行）；无真实后端/staging 联调；未跑 assembleRelease/CI；lint 382 warnings 未分类；未触碰生产、未 commit/push/reset/clean。

---

## 8. 第二轮复审（§9）修复记录与连续稳定性门禁（2026-12-31 22:0x）

复审残余：Must-2 在 Android 分类浏览 `/v1/articles` 未消费 `total_scope/count/has_more`；R3 全量门禁时序不稳定（ProfileViewModelNullSafetyTest 2s 超时、HomeViewModelTest refreshedAt 竞态）；R5 Pagination 注释旧口径。

### 8.1 Must-2 残余：分类浏览 `/v1/articles` 分页口径

- `ArticleRepository.kt`：`ArticlePage` 新增 `totalScope/count/hasMore/asOf` 与 `pageMeta/isLowerBound/effectiveHasMore`；`listArticles` 使用 `parsePageMeta(env.meta)` 解析 `total/count/limit/offset/has_more/total_scope/as_of`，缺失字段保留默认值兼容旧服务。
- `SearchViewModel.kt`：`UiState` 新增 `browseTotalScope/browseHasMore`；所有退出/重置路径清空；浏览成功写入服务端 scope/hasMore（缺失 has_more 时由 `ArticlePage.effectiveHasMore()` 推算）。
  - 新增 `browseIsLowerBound/browseScopeMissing/browseTotalText`：仅显式 exact 显示“共 N 篇文章”；lower_bound/candidate/未知显示“至少 N 篇文章”；缺失 scope 显示“至少 N 篇文章（总数未确认）”。`headline` 与 `statusText` 统一使用 `browseTotalText`。
  - `totalPages` 浏览模式改用 `pageCountForScope`（exact 按 total；非 exact + has_more 至少多一页；已显示页不因 total 只是下界而收缩）；浏览结果越界回退仅 exact 按 total 或非 exact 空页越界时触发，非 exact 已返回条目的当前页不会被下界 total 回退。
  - `Pagination.pageCountForScope` 非 exact 且 has_more=false 时返回 `max(base, currentPage)`，避免下界 total 使已翻到的页收缩。
- 测试：`SearchViewModelTest` 新增 3 个分类浏览用例（exact+has_more 忽略额外页并显示“共 5 篇”；lower_bound+has_more 至少 10 篇并允许第 2 页、返回 11 篇仍显示“至少 11 篇”；缺失 scope 显示“至少 N 篇（总数未确认）”、has_more 保守多一页、第 2 页不宣称精确/不回退）；`ContractV2Test` 增加 `pageCountForScope` 非 exact 当前页保底断言。

### 8.2 R3：HomeViewModel 并发竞态与测试稳定性

- `HomeViewModel.kt`：引入 `lock` 统一保护 `activeBlocks/blockJobs/blockSeq/lastAttemptAt` 跨线程读写（协程运行在 Dispatchers.Default）；`load/retryBlock/cancelBlock/startBlock/finishBlock` 的读取-判断-修改在同一锁内完成；新增 `isCurrentSeq` 供 4 个 fetch 分支做线程安全 stale 检查。
- `syncOverall` 在同一把锁 + 同一状态快照内计算 `failed/errorText/anyLoaded/idle/refreshedAt/lastAttemptAt` 并执行单次 `_state.update`，消除“activeBlocks 在 update 外读取、loading 在 lambda 内读取”导致的 `loading=false` 但 `refreshedAt=null` 竞态窗口。
- 测试：`HomeViewModelTest` 新增 `repeatedForceLoads_concurrentBlocks_neverExposeLoadingFalseWithoutRefreshedAt`（60 轮并发强制加载，每轮断言 loading=false 时 refreshedAt 非空且 error=null）；`TestSupport.awaitUntil` 默认超时 4s→10s、`ProfileViewModelNullSafetyTest` 本地 awaitUntil 2s→10s 且 `called` 改线程安全 Set，避免全量并行负载下的假失败（正常路径仍 2ms 轮询立即返回）。
- 全量门禁连续运行两次均通过（见 §8.4）。

### 8.3 R5：Pagination 注释同步

- `Pagination.kt` 注释更新：归一化口径仅显式 exact 为 exact；lower_bound/旧 candidate/未知返回 lower_bound；缺失 total_scope 返回 null 以标识“未声明”，但 `isLowerBound/totalScopeLabel/pageCountForScope` 均把缺失按保守下界处理，不得宣称精确“共 N 条”。

### 8.4 连续两次全量门禁结果

- 环境：每次运行前循环清空全部大小写代理变量并确认 `proxy_left=` 为空；`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`ANDROID_HOME=D:\androidstudio\android-sdk`。
- 命令：`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`
- **Run 1**：**BUILD SUCCESSFUL in 2m 18s**，54 actionable tasks executed；日志 `E:\androidapp\logs\wp9-android-round3-gate-run1.log`。
- **Run 2**（紧接着独立重跑）：**BUILD SUCCESSFUL in 2m 8s**，54 actionable tasks executed；日志 `E:\androidapp\logs\wp9-android-round3-gate-run2.log`。
- 两次结果一致：JVM 单测 **34 suites / 218 tests / 0 failures / 0 errors / 0 skipped**（`ContractV2Test` 10、`ProfileViewModelBatchDeleteTest` 7、`JobsResumeTest` 6、`SearchViewModelTest` 14、`HomeViewModelTest` 3）；`lintRelease` **0 errors / 382 warnings**（未逐项分类）。
- Fixture 镜像未改，manifest SHA-256 仍为 `5ec14584d5baacee8d6f4d58922197c2eeee1eb74628003fd927e03a3963477c`。
- 本轮修改文件：`ArticleRepository.kt`、`Pagination.kt`、`SearchViewModel.kt`、`HomeViewModel.kt`、`TestSupport.kt`、`ContractV2Test.kt`、`SearchViewModelTest.kt`、`HomeViewModelTest.kt`、`ProfileViewModelNullSafetyTest.kt`、`docs/api/api-contract.md`、本报告。
- 未验证项不变：无设备/AVD/Espresso/TalkBack/真机弱网；无真实后端/staging 联调；未跑 assembleRelease/CI；lint 382 warnings 未分类；未触碰生产、未 commit/push/reset/clean（Web 侧 R2/R4 由 Web 任务处理，本任务未改 Web）。


