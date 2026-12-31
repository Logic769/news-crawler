# WP0 已确认问题、未确认项与阻塞清单（2026-12-31）

- 报告日期：2026-12-31（Asia/Shanghai）。
- 证据时点：四仓库/容器/配置 2026-12-31 16:05–16:07；生产 SQLite 只读查询 16:10:23（末次 16:12:20）；测试 16:07–16:13；规范 PDF 复核 16:07。
- 依据：`E:/news/docs/implementation-reports/system-ux-baseline.md`、`E:/news/docs/implementation-reports/wp0-system-ux-spec-matrix-2026-12-31.md` 及其中列出的历史报告。
- 严格区分：A 类是本轮直接证据（现场实跑/只读查询/PDF 原文）；B 类是历史报告载明、本轮未重跑；C 类是未确认/需授权/缺人工或设备。未把未运行项写成通过，未用推测填平历史差异。

## A. 已确认问题（本轮直接证据或明确历史记录）

| ID | 级别 | 已确认事实 | 证据/时点 | 影响 | 建议下一步（需授权后再做） |
|---|---|---|---|---|---|
| ISSUE-01 | P0 | 生产最新分析 job `1631e89d…` 仍为 `queued`、`error_category=circuit_open`、`finished_at=NULL`；`retry_after_at=2026-12-31T07:19:44Z`（+08 15:19:44）已过但未自动恢复；`analyzed_articles=1029`，`articles status=ok=1186` → **157 篇 ok 尚未分析**；`analyzed` 中 **62 篇缺 embedding**；`article_outbox=219 pending`（attempts 全 0）。`llm_attempts=197`（159 success/37 timeout/1 client_error）、总费用 1.585870 CNY 自 15:18 后未变化 | 本轮 SQLite 只读 16:10:23/16:12:20（A）；`llm_stage_events` 280（159 success/113 local_inference/8 circuit_open） | 新抓取内容未完整进入分析与语义索引；用户可见检索/推荐可能缺新内容；分析批次停摆需人工决策 | WP1：先做只读 reconciliation/health 指标与恢复协议；是否 `POST /v1/jobs/{id}/resume` 需负责人授权并确认上游可用；本轮未调用 |
| ISSUE-02 | P0 | crawler→insight 增量链路未启用：`OUTBOX_DRAIN_ENABLED` 为空（关闭）；`article_outbox` 219 行全部 pending、`seq 1–219`、`attempts=0`、`next_attempt_at` NULL、无 delivered/dead/lease；insight `ingest_events=0`、`analysis_article_inputs=0`、`analysis_runs=0`、`analysis_stage_runs=0`；`STAGE_QUEUE_MODE=off` | A（容器环境 16:06；DB 16:10:23）；历史报告确认 drain/queue 默认关闭 | 新文章只存在于 crawler/news DB，未通过 outbox 增量投递到 insight；分析仍走 legacy 批处理，无持久阶段恢复 | WP2/WP3/WP1：先评估 drain 就绪条件、413/payload 与消费者健康，再另行申请灰度；不得仅启动 worker 而跳过 readiness |
| ISSUE-03 | P0 | 历史数据/覆盖缺口与不完整状态：当前 `analyzed=1029`，`embeddings=967`，缺 embedding 62 篇（other 53、industry_policy 5、project_application 4）；`article_embeddings` 只有模型 `BAAI/bge-small-zh-v1.5`、dim 512；embedding 最新 `created_at=2026-12-31T02:17:58Z`（新分析的 62 篇未写入向量）；`stage_cache=0`；`article_checklists=0` | A（DB 16:10:23） | 语义检索与候选召回对 62 篇已分析文章缺失；新分析流程在中断/异常路径可能未补 embedding（根因未在 WP0 复核源码） | WP1/WP5：增加 embedding backlog/coverage health 与幂等补偿；先只读对账再在隔离验证 |
| ISSUE-04 | P1 | Web 只读 stylelint 失败：`npm.cmd run lint:style` exit 2，**16 errors / 0 warnings**；`src/styles/tokens.css` 2 errors（20:3 `comment-empty-line-before`、43:26 `color-hex-length`），`src/views/JobsView.vue` 14 errors（`rule-empty-line-before` 等）；`npm run lint` 自带 `--fix`（本轮未运行），`lint:style` 脚本无 `--fix`；ESLint 只读通过、Vitest 458/typecheck 通过 | A（16:08–16:09 本轮实跑）；历史报告未记录该失败 | 若按 README 提交前门禁执行 `lint:style`，当前工作区不通过；仅样式规则问题，未修改文件 | WP7：经授权后以最小改动修复并复跑只读 stylelint；不要用 `--fix` 直接批量改未审查文件 |
| ISSUE-05 | P1 | 生产实际 `INSIGHT_API_WORKERS=1`（容器环境），而旧矩阵/报告写“生产默认 8 worker”，且表6 性能证据基于隔离 8 worker；单 worker 对照全文检索 mean 7.154s、P95 10.137s > 1s；生产 `STAGE_QUEUE_MODE=off`、五引擎 legacy、`STAGE_CACHE_ENABLED=1` 但 stage cache 0 行 | A（容器环境 16:06；DB 16:10:23）；B（性能报告隔离 8 worker 数字） | 生产配置口径下 SPEC-21 不达标；不能以 8 worker 隔离结果宣称生产容量；当前检索模式/真实语义模型未在本轮生产请求验证 | 负责人/WP6/WP10：确认 worker 配置意图；隔离复测生产等价比配置；若改配置需按生产变更授权流程（本轮未改） |
| ISSUE-06 | P0（流程） | 四仓库均有大量未提交修改，且旧记录低估：`E:/news` 13 个已跟踪修改 + 2801 初始未跟踪；`E:/news-insight` 33 + 99；`E:/insight-web` 49 + 167（ahead origin/main 1，stash 1，REBASE_HEAD 残留）；`E:/androidapp` 15 + 48（旧记录为 clean）；四仓库 HEAD 与旧基线相同；所有改动未暂存/未提交 | A（16:05–16:06 与 16:12:08 复核；tracked 列表一致） | 工作区改动是当前唯一代码载体，reset/clean/误切分支会丢失；不能从 git HEAD 复现线上/工作区行为；Android 旧“clean”记录已失效 | 负责人/WP11：安排代码审查与提交/备份流程；实施阶段继续保护现有变更，不 reset/clean/commit/push |
| ISSUE-07 | P1 | 规范质量门槛未达标且无合格 gold：仅 133 篇单人参考标签（`annotator_id=ai-codex`、AI 辅助、unfrozen、`acceptance_eligible=false`），无规范双人独立盲标/仲裁；单参考下 LLM baseline category 75.19%、industry 79.70%、value_band 57.14%、抽取 macro F1 18.33%（21 篇 extract timeout 计缺失）；rules 更低（category 44.36%、industry 55.64%、extraction 6.22%）；生产所有引擎保持 legacy | B（历史报告/结果报告）；A（当前生产配置为 legacy） | 清洗≥95%、标注/分类≥90%、抽取≥90% 均不能宣称达标；不能把单参考诊断当规范 gold；rules 不可替代 LLM 主路径 | WP4/WP5/WP6/WP11：补合格人工 gold/双标仲裁或正式 waiver 记录；先修质量再谈降本与灰度 |
| ISSUE-08 | P1 | 性能/客户端证据边界（历史记录，本轮未重跑）：5000 条 DB 基准为隔离合成数据；表6 为隔离 8 worker + fake LLM/mock（检索 keyword 非真实语义模型）；SPEC-22 端到端含排队均值 20.089s>5s；Web 97 E2E/462 矩阵为 mock，原始全量日志丢失、摘要标注 RECONSTRUCTED；Android 仅 AVD xmsb（无物理真机、无真实后端联调）；G10 作业提交 UI 缺失；无 macOS/iOS/HarmonyOS 真机、无 Wi-Fi/5G 切换；Web build/coverage/axe 本轮未跑 | B；本轮 A 只重跑 news/insight/Web 单测/typecheck/Android JVM+lint | 不能用已通过数字宣称规范全项/生产容量/真实客户端验收；测试原始证据可信度需按报告限制 | WP7/WP8/WP10/WP11：按规范补可追溯矩阵、真机、真实后端隔离 E2E、真实模型基准；重跑并保存原始日志 |
| ISSUE-09 | P2 | 用户/行为聚合计数与 HANDOFF 记录存在差异：当前 `users=3`、`sessions=22`、`user_preferences=1`、`favorites=0`、`notifications=166`、`user_search_history=1`、`browse_history=2`、`operation_logs=5`；HANDOFF（12-30）记 `sessions=71`、搜索/浏览/收藏为 0，结果报告 14:49 备份记 sessions 71。当前 sessions 22、搜索/浏览非 0 | A（DB 16:10:23）；B（HANDOFF/结果报告） | 计数差异原因未核实（未读取用户明细）；若为真实用户使用/过期清理需确认；不能假设与旧环境完全一致 | 负责人/运维：如需审计，按隐私授权核对会话/日志保留与清理策略；本轮不读用户明细、不推断原因 |
| ISSUE-10 | P2 | 计价/预算状态：环境 `LLM_PRICE_INPUT_PER_MTOK=0`、`OUTPUT=0`、`CACHE_INPUT=0`，而实际价格来自挂载 `LLM_PRICING_FILE`（`version=2026-12-31.deepseek-v4.1-flash-1214.peak-cny`）；`llm_attempts` 197 条 cost 合计 1.585870 CNY，currency CNY、pricing_version 一致；预算/attempt 上限全为 0，`LLM_KILL_SWITCH=0`；熔断启用且已触发；价格表为高峰静态价、未分时空闲价 | A（容器环境/DB）；B（结果报告公式核对） | 无法把当前 1.58587 CNY 当最终供应商账单；空闲时段可能高估；无硬预算保护（仅熔断与遥测）；模型键 `group/freemodel` 的官方计费映射未核对 | WP2/负责人：对账官方账单；确定是否启用预算/分时计价；任何预算或熔断参数变更需授权与压测 |
| ISSUE-11 | P2 | 缓存/路由“开关开但实际未用/未量化”：`STAGE_CACHE_ENABLED=1`、`QUERY_EMBED_CACHE_ENABLED=1`、`NEAR_DUPLICATE_HINTS_ENABLED=1`，但 `stage_cache=0`、`stage_cache_events=0`、`analysis_shadow_results=0`；`STAGE_INPUT_BUDGET_MODE=legacy`、`STAGE_INPUT_NORMALIZE_MODE=off`；五引擎 legacy；生产无真实缓存命中/降本指标 | A（配置/DB 16:10）；B（历史报告：legacy 未接 stage cache） | 不能宣称缓存降本或规则/影子路由已产生收益；阶段缓存表为空不代表代码路径被调用，但无收益证据 | WP5/WP6：在隔离/灰度中采集命中率、节省 attempts/tokens 与质量变化后再报告 |
| ISSUE-12 | P2 | 规范 PDF 内部口径问题：p9 2.7.4(2) 引用不存在的 2.6.5（应为 2.6.2）；p9 2.7.2 表6 前写单表铺底≥500 条，而 p4 2.1.3/p8 2.6.1 要求≥5000；p7 2.4.6 明确移动端不含独立移动应用；p11–p14 为周期/管理/保密条款无新增量化指标 | A（本轮 PDF 文本层逐页复核 16:07；SHA-256 记录在基线报告） | 验收口径需统一，否则报告数字不可比；Android App 不能替代移动浏览器真机条款 | 负责人/测试：在测试方案中书面确认采用严格口径（5000、2.6.2）及 2.4.6 范围；保留 PDF 原文页码引用 |
| ISSUE-13 | P2 | 最近 crawl run 有 4 个来源失败：`crawl_runs` 最新 `0669d676…` partial、exit 0，`source_ok=54`、`source_failed=4`、`error_category=network`；4 条 `crawl_run_sources` 为 failed/network；`crawl_source_state` 4 个来源 `consecutive_failures=1`、最大 `next_earliest_at=2026-12-31T07:03:45.463Z`；该 run `ok=219, duplicate=66, old=3, no_content=270, skip=6554, error=4, list_empty=0, unknown_date=0`；`crawl_jobs=1` 为前一日手动作业 | A（news DB 16:10:23） | 4 个来源本轮抓取失败（network），可能影响覆盖完整性；`error_category=network` 但未记录具体原因（未导出日志） | Crawler 维护：查看本 run 的脱敏 error_summary/日志并重试；评估来源退避/最小间隔（当前 MIN_INTERVAL=0、backoff 30–3600s） |
| ISSUE-14 | P3 | 测试/核验副作用与证据边界：本轮未改业务源码、未提交、未触碰生产；写了 9 个临时证据到 `E:/news/.local/wp0/`；测试更新了缓存/Gradle 构建与 lint 报告；`news.db-shm` mtime 变为 16:13:52（只读 WAL 打开）；主 DB `news.db`/`insight.db` mtime 未变（15:10:37/15:18:44） | A（本轮文件/目录核验） | 临时证据未提交，`.local` 未跟踪文件数 +9；不影响 git 跟踪文件，但需在交接/清理时知道 | 保留为证据，验收后按负责人要求清理；不要将 `.local` 临时文件提交或外传 |

## B. 未确认 / 需复核项（不能当作已确认事实）

| ID | 未确认事项 | 当前已知线索 | 需要的验证（建议） | Owner/前置 |
|---|---|---|---|---|
| OPEN-01 | 生产 job 是否应/可以 resume，以及 resume 后是否再次熔断 | job `1631e89d…` queued/circuit_open；retry_after 15:19:44 已过；197 attempts 中 37 timeout/1 client_error | 先确认上游可用与 400/超时原因；制定单次有界 resume/half-open 协议；授权后才可调用，不允许并发重复 resume | 负责人/WP1/WP3 |
| OPEN-02 | 157 篇 ok 未分析与 62 篇 embedding 缺口的逐篇原因/恢复路径 | 当前仅聚合：157=1186 ok−1029 analyzed；62=1029−967 embeddings（按类别拆分为 other53/industry_policy5/project_application4）；embedding 最新写入 02:17:58Z，最新分析 1029 的 analyzed_at 至 07:17:36 | 按 article_id/hash 只读对账、区分超时/失败/中断/未入队；验证 embedding 补偿幂等与不重复计费；不要在语义查询内同步回填 | WP1/WP5；需授权访问明细（仅聚合/脱敏） |
| OPEN-03 | 计划 §1.2 对 crawler outbox 的源码判断（seq 未进发送 payload、同秒多版本可能由 hash 字典序替代、413 整批 dead） | 本轮只读状态看到 219 pending、seq 1–219，但未审 outbox 发送代码/未复现 413 | 使用隔离环境与 fixture 复现同秒 A/B 乱序、2×5MiB、413 拆批与单条 dead；确认后才决定 WP2 修改 | WP2 |
| OPEN-04 | 生产 `INSIGHT_API_WORKERS=1` 是否为有意配置，还是遗留/部署差异；8 worker 证据是否可视为生产等价 | 容器 env 明确为 1；旧矩阵写“生产默认 8 worker”；本次未改 compose/env | 核对 compose/.env 的变更历史意图与部署约束，做生产等价隔离复测；由负责人决定是否变更 | 负责人/WP6/WP10 |
| OPEN-05 | `llm_attempts` 1.585870 CNY 与供应商实际账单是否一致；`group/freemodel` 在 DeepSeek 官方价格下如何计费；分时价格影响多少 | 结果报告记录静态高峰 CNY 价与公式核对一致；本轮只读确认 DB 值、currency、pricing_version 与容器价格文件哈希；未取供应商账单 | 由财务/运维对账；如需分时计价/预算硬限，先扩展价格 schema 与测试；不要把估算当账单 | WP2/负责人 |
| OPEN-06 | 会话 71→22、搜索历史 0→1、浏览历史 0→2 的原因 | 当前聚合计数与 HANDOFF/14:49 备份不同；本轮未读用户表或清理日志 | 核对登录/清理/真实使用事件与保留策略；确认是否有未授权访问或正常 prune；隐私边界内处理 | 运维/负责人 |
| OPEN-07 | Web 97 E2E / 462 矩阵当前是否仍通过；矩阵原始日志丢失/RECONSTRUCTED 的影响范围；Web build/coverage/axe 当前状态 | 本轮只跑 Vitest 458、typecheck、ESLint、stylelint；E2E/build/coverage/axe 未运行；历史报告记录日志丢失/摘要重建 | 在隔离环境复跑并保存原始 JSON/日志；对重建摘要作独立核对；修复 stylelint 后按门禁重跑 | WP7/WP11 |
| OPEN-08 | Android 设备/仪器测试与 383 lint warnings 的现状；AVD xmsb 是否仍可用；强制复跑只验证了 JVM 单测 | 本轮 JVM 22 suites/142 tests 通过、lintRelease 0 errors/383 warnings；未触碰设备/adb，未跑 Espresso/AVD；warnings 未分类 | 需授权后按 WP8/WP11 使用指定 AVD（仅 xmsb，切勿用 MuMu/未指定 serial）；分类 warnings，补真实后端/真机测试 | WP8/WP11/负责人 |
| OPEN-09 | 生产 HTTP/公网隧道健康与真实用户路径（登录/检索/详情/推荐）当前是否正常 | 本轮按计划未向生产发 HTTP 请求，仅确认容器运行与 Docker healthcheck；公网 HTML/assets 状态未检查 | 如负责人授权，再运行只读 `prod_smoke`/健康检查并保存脱敏结果；不要发压测/真实 LLM 付费请求 | 负责人/运维 |
| OPEN-10 | 备份/恢复制品当前完整性与可恢复性（本轮仅核对 `.env`/compose/价格文件哈希，未打开备份/未做恢复演练） | 结果报告记录 14:49 备份与回滚演练；备份目录路径存在与否本轮未全面核验 | 按 WP10 用 SQLite backup API 验证 integrity/rowcount；任何恢复演练先获授权并在隔离副本做 | WP10/运维 |
| OPEN-11 | `insight.db` `user_version=2` 与 30 张业务表的迁移版本语义；旧库升级/回滚兼容是否仍成立 | 本轮只读看到 user_version=2、30 业务表；结果报告 staging 记录 18→30 业务表；旧 WP0 记录 19 表（口径不同） | 核对 `init_db` 迁移/早退条件与版本写入逻辑；用副本验证新旧镜像兼容（勿在生产写） | WP3/WP10 |
| OPEN-12 | 测试结束后的数据清理与保留策略（outbox/runs/archives/stage/shadow/cache/user records） | 当前无清理记录；news `article_archives=2366`、`article_outbox=219`、insight `stage_cache=0`、`sessions=22`；`RETENTION_DAYS=90` 但从数据/日志未见策略执行证据 | 负责人确定保留窗口/删除级联/审计需求；WP10 出保留策略提案并隔离测试 prune | 负责人/WP10 |
| OPEN-13 | 规范 PDF 是否需逐页图像/OCR 级复核以满足甲方签核要求 | 本轮已读取 14 页文本层并核页码/条款；未逐页做图像视觉复核（PDF 非纯扫描件） | 如甲方要求扫描件目视复核，补渲染/逐页签字记录；保留 PDF SHA-256 | 负责人/测试 |
| OPEN-14 | 规范数据质量六维当前实测值（完整性/准确性/一致性/唯一性/及时性/有效性） | 当前只有 partial 聚合（ok 1186/analyzed 1029/embedding 967/outbox 219）；无 freshness、链接可访问率、重复率报表；准确率见 ISSUE-07 | 用脱敏样本与只读查询计算六维；先定义统计口径（2.7.4 原文）并由负责人确认 30 分钟 freshness 可行性 | WP1/WP3/WP11/负责人 |
| OPEN-15 | 旧栈容器/其他 Docker 资源是否仍在运行及是否与 v3 冲突 | 本轮只列出 news-v3 项目容器，未检查其他容器/旧栈 | 如运维需要，只读 `docker ps` 列出并确认项目隔离；不要启动/停止旧栈 | 运维 |
| OPEN-16 | 生产 `LLM_BASE_URL`/公网地址/密钥当前是否有效（本轮只确认主机脱敏、密钥不回显） | 容器 env 存在且服务健康；未发真实 LLM 请求；未读取 .env 敏感值 | 由运维在授权下做最小健康调用/轮换评估；不要把密钥写入报告或日志 | 运维/负责人 |

## C. 当前阻塞/需授权事项（按类型）

| 类别 | 阻塞/需授权内容 | 影响的规范/计划项 | 本轮处理 |
|---|---|---|---|
| 人工数据与业务 waiver | 500 篇分层样本的规范双人独立盲标+仲裁（或正式 waiver 记录）；当前仅 133 篇单人 AI 辅助参考 | SPEC-04/05/06/17；PLAN-COST-01/06 | 未伪造人工标签；标阻塞 |
| 生产处置授权 | 是否 resume 暂停 job、是否变更 worker/熔断/预算/超时参数、是否启用 outbox drain/stage queue/rules/shadow/canary | ISSUE-01/02/05/10；SPEC-15/18–24；PLAN-COST-02/03/04/06 | 仅只读核验；未 resume/重启/改配置 |
| 代码提交/变更授权 | 四仓库 dirty 改动的审查/提交/备份、Web stylelint 修复、G10/客户端补测与源码改动 | ISSUE-04/06/08；SPEC-03/12/13/14/21/22 | 未 commit/push、未改源码；仅报告与临时证据 |
| 设备/人员/环境 | iOS/Android/HarmonyOS 真机多品牌、移动浏览器/应用内浏览器、Wi-Fi/5G/断网切换；≥3 名业务用户可用性测试；真实外网渗透/依赖 CVE 扫描；真实备份恢复演练 | SPEC-08/10/13/24/27/28/29/30/35；SPEC-03/12 | 标记未测/阻塞；未连接设备、未发生产请求 |
| 业务决策 | freshness 30 分钟目标与当前 09:00/15:00 调度的取舍；保留期/删除策略；价格分时与预算策略；是否采用 8 worker 生产配置 | SPEC-24；OPEN-04/05/12；PLAN-COST-01/02 | 需要负责人拍板；本轮未改调度/配置 |
| 签名/模板/交付流程 | 甲方统一模板的阶段/总结报告与交付物齐套评审、需求追踪与用例库、逐条执行记录 | SPEC-01/02/09/25/26/33/34/36 | 未冒充签核；待件明确 |

## D. 本轮明确未运行/未验证的测试与操作

- Web：`test:e2e`（97 条）、`test:e2e:matrix`（462 用例 12 投影）、`test:coverage`、`build`、axe 可访问性、`format:check`、`npm run lint`（带 `--fix`，按要求禁止）；stylelint 只读已跑但失败未修复。
- Android：Espresso/instrumented/AVD、adb/真机/模拟器操作、assembleRelease/Release 签名、lint 383 warnings 分类、真实后端联调；本轮只做 JVM 单测强制复跑 + lintRelease。
- 生产：HTTP 健康/业务冒烟、公网隧道、job resume、容器重启/重建、配置变更、DB 写/迁移/备份恢复、真实 LLM/embedding 请求、压测。
- 测试基线：insight 长测（8 worker 20 并发 30 分钟/2 小时）、5000 条 DB 基准、客户端矩阵、WP5/WP6 质量评估、真实上游抽取队列——均为历史证据（B），本轮未重跑；见矩阵报告证据等级。
- 规范 PDF：逐页文本复核已做（14 页）；未做逐页图像 OCR/视觉渲染复核与甲方签核记录。
- 代码审计：本轮只读 `git status`/HEAD/文件名与必要配置，未对未提交 diff 做逐行业务逻辑审查。

## E. 本轮产出、副作用与清理提示

- 正式产出（允许写入，均未提交）：
  - `E:/news/docs/implementation-reports/system-ux-baseline.md`
  - `E:/news/docs/implementation-reports/wp0-system-ux-spec-matrix-2026-12-31.md`
  - `E:/news/docs/implementation-reports/wp0-open-issues-2026-12-31.md`
- 临时证据（`E:/news/.local/wp0/`，未提交；共 9 个新文件）：`android-gradle-20261231.txt`、`android-unittest-rerun-20261231.txt`、`extract_spec_20261231.py`、`final_state_check.py`、`insight-pytest-20261231.txt`、`news-unittest-20261231.txt`、`prod_readonly_20261231.py`、`prod_schema_20261231.py`、`spec-20261120-text.txt`。
- 正常测试副作用：`E:/news` 编译/测试缓存（`__pycache__` 等，忽略/未跟踪）；`E:/news-insight/.pytest_cache`、`__pycache__`；`E:/androidapp/app/build/` 单测结果 XML 与 lint 报告更新、`.gradle` 缓存；Web 未改源码、未生成构建产物（`dist` 未重构建）。
- 生产只读接触：Docker `ps/inspect`、SQLite `mode=ro` SELECT/PRAGMA；未发生产 HTTP、未 resume/重启/改配置；`news.db-shm` mtime 因只读 WAL 打开更新，`news.db`/`insight.db` 主文件 mtime 未变。
- 工作区保护：四仓库已跟踪修改数与文件名在测试前后一致（news 13、insight 33、web 49、Android 15）；未 commit/push/reset/clean；`.local` 未跟踪文件数增加 9（临时证据）。
- 清理：在负责人验收后如需删除临时证据，仅删除 `E:/news/.local/wp0/` 下上述 9 个新文件（不要误删既有 `.local/wp0` 的 pdf/pylib/旧脚本）；三份报告按交接流程保留。

## F. 建议处理顺序（仅建议，未执行）

1. **WP1（P0，需授权）**：只读对账 157 篇 ok 未分析、62 篇 embedding 缺口、219 条 pending outbox 与 job `1631e89d…`；明确 resume/补偿协议与 health 指标。先不改生产。
2. **配置/容量口径（P1，需决策）**：确认 `INSIGHT_API_WORKERS=1` 意图；在隔离环境以生产等价配置复测 SPEC-21/P95；确认后再谈 worker/缓存/队列灰度。
3. **Web 门禁（P1，需授权）**：修复 stylelint 16 errors（tokens.css/JobsView.vue），复跑只读 stylelint、Vitest、typecheck、E2E 与 build；重存原始日志；补 G10 与真实后端 E2E。
4. **WP2/WP3（P0，隔离）**：复现并修复 outbox seq/同秒版本/413 拆分与死信/保留策略；恢复 crawler→insight 增量就绪门；任何生产启用需 readiness 与审批。
5. **质量（P1，人工）**：补规范双人盲标/仲裁或正式 waiver；冻结 test 与 baseline；在达到门槛前保持 legacy，不宣称质量/降本达标。
6. **工作区与制品（P0 流程）**：负责人审查四仓库未提交改动并制定提交/备份计划；保持当前工作区不被 reset/clean；核对备份与回滚制品。
