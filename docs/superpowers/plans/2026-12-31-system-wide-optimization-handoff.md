# 政策情报系统全链路优化执行交接计划

> **给接手 Agent：** 本文件是跨仓库执行计划，不是生产变更授权。先读本文件、`E:\news\HANDOFF.md`、`E:\news\AGENTS.md`、`E:\news\docs\implementation-reports\llm-cost-optimization-result-report-2026-12-31.md`，再读 `E:\news-insight`、`E:\insight-web`、`E:\androidapp` 各自现存的 README/项目说明。四仓库工作区都存在用户未提交变更；不得 reset、clean、覆盖、提交或推送这些既有变更。
>
> 本计划按 2026-12-31 结果报告与本轮代码只读复核编写。报告中的历史测试、生产状态、dirty 文件状态都要在执行开始时重新核验；不能将报告快照视为当前实时状态。

**目标：** 优化 crawler→分析→搜索/API→Web/Android 的用户完整链路，先修复数据未消费、状态误报、可见结果缺失和操作竞态，再以合格质量数据和端到端基准改善成本、响应速度、稳定性和可用性。

**架构：** 保留现有 FastAPI + SQLite 和客户端契约，采用兼容增量方式完善 outbox/inbox 顺序、幂等、作业阶段恢复与投影补偿。模型/规则/缓存只在离线质量和性能门槛通过后逐阶段灰度；前端采用区块级状态、请求单飞/取消/迟到响应防护、可恢复错误与可访问交互，不做脱离业务状态的纯视觉重构。

**技术栈：** Python 3.10+ / FastAPI / SQLite / urllib / Playwright / GNE；Vue 3 / TypeScript / Vite / Vitest / Playwright；Android Kotlin / XML Views / ViewModel / Coroutines / Retrofit / Espresso / JUnit；Docker Compose。

**依据：** `E:\news\docs\implementation-reports\llm-cost-optimization-result-report-2026-12-31.md`、`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md`、`E:\news\HANDOFF.md`、用户提供的 2026-11-20 软件测试技术规范书（扫描件）。规范条款/页码在 WP0 需重新逐页复核。

## 全局执行规则

- 只在 `E:\news`、`E:\news-insight`、`E:\insight-web`、`E:\androidapp` 实施；`E:\newsdocker\v3` 是运行目录，不得将其当 Git 仓库或随意清理。
- 开工记录每仓库 HEAD、branch、dirty/untracked 清单和当前测试结果。保护当前变更：`news-insight`、`news`、`insight-web`、`androidapp` 都有未提交状态。
- 不打印/复制/提交 `.env`、`sources.local.json`、数据库正文、token、Cookie、密码、用户信息、推送密钥或私有标注原文。测试输出、截图和日志同样检查脱敏。
- 任何生产动作（部署、改配置、启用 worker/outbox、resume 生产作业、迁移、重启、密钥轮换）需先只读巡检、SQLite backup API 备份、说明影响并取得对应授权。本计划本身不授权这些操作。
- SQLite WAL 允许并发读但仍只有一个写者。不要以对每条收藏并行 DELETE 或无上限增加 writer/LLM 并发作为优化。
- 先给现有行为加 characterization/regression test，再实现最小修改。跨服务 contract 变更必须先更新 OpenAPI/fixture/兼容策略，再同时更新 crawler、insight、Web、Android。
- `E:\insight-web\package.json` 的 `lint` 脚本带 `--fix`，可能写文件；只读/验证期间不要运行它。执行者要先检查脚本，再选不带 fix 的 ESLint 命令。
- 每个工作包：实现 → 独立审查 → 定向测试 → 全量门禁 → 记录证据。不能用单测通过替代真实契约或端到端验收。
- 未满足质量门槛时保留当前 legacy LLM 主路径；不允许把历史单人诊断标签改成规范 gold，不允许将模型候选低质量结果悄悄作为成功输出。

---

## 1. 系统现状与已核实阻塞

### 1.1 系统组件

| 组件 | 仓库/关键入口 | 当前职责 |
|---|---|---|
| 多源 crawler | `E:\news\news_crawler.py`、`scheduler.py`、`outbox.py`、`news_api/` | 抓取、清洗/抽取、SQLite、run ledger、outbox、新闻 API、scheduler |
| 分析/搜索后端 | `E:\news-insight\app\main.py`、`ingest.py`、`pipeline.py`、`stage_queue.py`、`stage_worker.py`、`search_semantic.py` | 幂等接收、阶段分析、LLM/规则/缓存、搜索、作业和用户 API |
| Web | `E:\insight-web\src\views`、`src/api`、`src/composables`、`tests` | 登录、首页、分类、搜索、详情、收藏/历史、作业、管理 |
| Android | `E:\androidapp\app\src\main\java\com\xmsb\app`、`app/src/test`、`app/src/androidTest` | 原生客户端相同业务流程、请求状态、导航、通知和管理 |
| 交付运行栈 | `E:\newsdocker\v3` | Compose、镜像、数据、配置和日志；敏感目录，生产写需授权 |

### 1.2 结果报告记载的边界（非本轮实时证明）

- WP0–WP10 代码与独立复核大体完成，但规范质量签核没有完成：没有双人独立盲标/仲裁；133 篇单人参考为 unfrozen 且 `acceptance_eligible=false`。报告中的 category、industry、抽取、value 指标低于规范目标；不能声称系统质量已达标。
- WP5 规则抽取和 WP6 rules/shadow 路由的基础设施存在，但生产 extraction/classify/relevance/tags/value 仍为 legacy；rules 不能替代 LLM 主路径。没有真实本地模型 benchmark，也未证明净成本下降。
- WP4 持久化 stage queue 已实现但 `STAGE_QUEUE_MODE=off`。WP3 outbox drain 未启用。配置中 cache 开关开启不代表 legacy pipeline 已经使用 stage cache 或有真实命中收益。
- WP8 的 5,000 条 DB benchmark 是隔离合成数据；无真实生产规模/冷缓存/目标磁盘长测。全文检索单 worker对照不达标；抽取 100 队列按吞吐口径可以通过，但入队到完成均值约 20 秒，不满足端到端 5 秒。
- WP9 Web E2E 用 mock；Android 只有 AVD 验收，没有物理真机/真实弱网/生产后端联调。G10 作业提交 UI 未完成。客户端报告全量 Web matrix 原日志有丢失且摘要标记为 reconstructed。
- 生产快照（报告 15:18）称 outbox 219 pending、分析 job 因 circuit open 处于 queued。此次只读复核约 15:34 看到 219 pending、analyzed 1,029、embedding 967、latest job 仍 queued/circuit_open；insight `STAGE_QUEUE_MODE=off`，单 uvicorn worker 配置。重查时点和状态，不要直接恢复作业。
- 此次只读查询看到 **62 条 analyzed article 没有 embedding**。`pipeline.py` legacy 路径在整批成功尾部 best-effort 补 embedding，异常/暂停路径可能跳过；semantic 路径 inner join embeddings，会让这些文章不进入语义候选。
- crawler outbox seq 目前没有进入实际发送 payload；同秒多个版本可能由 hash 字典序替代真实来源顺序。对 413 的批次当前可整体 dead，正文大 payload 会影响同批小事件。
- Web/Android 有翻页期间旧数据仍可操作、作业列表竞态和详情浏览历史重复写等具体问题，详见 WP7/WP8。Android 收藏删除当前是串行且有全局 `favBusy` 防护，不应描述为无限并发；它仍需核对服务端 `removed` 结果和跨页数据一致性。

### 1.3 规范指标必须重新核对 PDF 原页

报告所引目标包括：质量集 ≥500 篇、≥50 个来源且每层 ≥10；清洗准确率 ≥95%、标注/分类 ≥90%、要素抽取 ≥90%；DB 列表 P95 ≤200ms、详情 ≤100ms、筛选排序 ≤500ms、全文检索 ≤300ms、10 条批写 ≤2s、第 10 页 ≤500ms；登录、公告列表、详情、全文检索按规范并发门槛验收；抽取队列 100 条单条平均 ≤5s；混合 20 并发持续 2 小时；核心覆盖率 ≥90%、前端 P0 E2E ≥80 条。执行前逐条核对 PDF 的页码/原文及指标统计定义，报告同时保存标准值、统计口径、环境、样本数和结果。

---

## 2. 目标架构和端到端产品行为

```text
crawler scheduler → source crawl run → article upsert + ordered outbox event
   → insight ingest idempotency/version check → durable stage DAG + queue/lease
   → deterministic/cache/local model when validated; LLM fallback where needed
   → article/search/checklist projections + embedding retryable stage
   → API jobs/search/detail/favorites/history
   → Web + Android progressive UI states and recoverable user actions
```

用户在任何页面必须能辨认：数据处于“加载、部分可用、完整可用、无结果、过期、暂时失败、无权限、任务排队/执行/暂停/完成/部分完成/失败”中的哪种状态；操作结果要以服务端最终事实为准，不根据 HTTP 成功就推断发生了业务变更。

统一的文章/job 身份与排序契约：crawler outbox `seq`、`article_id + namespace`、`content_hash + hash_version`、analysis `stage_key/version`、`job_id`、`trace_id`。客户端错误体保持兼容 `{error:{code,message,details,retryable,retry_after...}}` 与已存在的旧结构；不要改变已有 status/error 行为而不提供版本化迁移。

---

## 3. 工作包与交付标准

### WP0：工作区保护、现状重核与规范追踪

**顺序：** 首要。**修改代码：** 否。**产出：** `system-ux-baseline.md`、更新版规范矩阵、已确认的问题/未确认项清单。

- [ ] 在四仓库记录 HEAD、分支、dirty/untracked 状态。只输出文件名，不打开或回显 secret 文件内容。
- [ ] 重新确认当前 API/Compose/模型/队列/worker/cache/outbox 配置的来源和键名。禁止直接打印环境变量全集；仅白名单键做安全布尔/模式摘要。
- [ ] 只读确认 active 容器身份/健康、DB schema 版本、作业状态、outbox pending/delivered/dead、分析与 embedding 覆盖数、最近 crawl run。记录时间戳，不调用 resume/重启。
- [ ] 阅读每仓库项目说明及测试命令。Web 不跑带 `--fix` 的 lint；Android 不连接/清理任何设备；不向生产发请求。
- [ ] 对规范 PDF 扫描页复核条款；每项都映射到 source、test、数据/环境、统计口径、负责人、结果状态。
- [ ] 把报告中“报告日期时点值”和现场“当前复核值”分栏；差异不能用推测填平。

**验收：** 当前工作区未变；所有系统状态都有核验时间；敏感配置不泄露；规范条款可追溯；实际未运行的测试标记未验证。

### WP1：生产数据可见性与分析恢复路径

**顺序：** WP0 后；需生产授权才处理数据。**仓库：** `news-insight` + 只读核对 `news`。**优先级：** P0。

- [ ] 通过只读 reconciliation 关联每个 crawler `article_id` / outbox seq 与 insight ingest、analysis stage、projection、embedding；输出计数和脱敏 ID，不输出正文。
- [ ] 为 legacy 分析新增 embedding backlog/coverage health 指标与有界补偿命令；补偿按 article_id/hash/model version 幂等执行，失败保留 retryable 状态。不要在语义搜索请求内同步全库回填。
- [ ] 搜索 API 明确报告 `embedding_coverage`、`semantic_candidates_truncated` 与 fallback reason。对无 embedding 但 keyword 命中的文章提供 hybrid 补集或明确“语义索引更新中”的可访问提示。
- [ ] 增加 queued+circuit_open 的恢复状态协议：服务端冷却到时自动调度一次有界 half-open/job resume 或提供明确的管理员恢复；防止多个 resume 触发重复执行。先只在 isolated test 验证，生产启用另行审批。
- [ ] 客户端把 retry-after、暂停原因和下一步呈现为用户语言；禁止仅展示 internal `error_category` 或等待一个没有自动行为的倒计时。

**测试：** 关/开 embedding runtime、stage queue off/on、LLM circuit open/close、连续 resume、worker restart；断言未丢已成功阶段、无重复计费、最终 embedding 覆盖恢复、搜索显示状态准确。

### WP2：crawler outbox 事件顺序、413 拆分和运维保留

**仓库：** `E:\news` + `E:\news-insight`。**优先级：** P0。**入口：** `news_crawler.py`、`outbox.py`、`analysis_contract.py`、`app/ingest.py`、`app/main.py`。

- [ ] 把稳定 outbox `seq` 加入受版本控制的出站事件 schema。insight 端持久化/比较该 seq；hash 不作为真实版本顺序的替代。
- [ ] 接收端同一 `(namespace, article_id)` 应只接受最高有效 seq；同序重复为 idempotent duplicate；旧序迟到记 superseded；同 seq 不同内容报 conflict，不静默覆盖。
- [ ] outbox 依据 JSON UTF-8 编码后真实字节数分批，保留单事件 hard limit。HTTP 413 时对 batch 二分重试；只有单条仍超限才进入明确 dead reason，不能连带小事件。
- [ ] 网络/429/5xx/timeout 继续退避，4xx 分为可修复/永久错误；dead 需要可观察、可 dry-run replay、可按 event ID 定向 replay，replay 不重复业务效果。
- [ ] 增加 outbox/crawl_runs/archive_trash 的保留策略提案：保留窗口、压缩/归档、用户审计需要、磁盘阈值、删除条件。策略由负责人批准后再写入生产。
- [ ] scheduler drain 切换需 readiness：目标 ingest 可达、stage worker 心跳健康、队列有消费、投影有进展、dead/lag 阈值通过；无法验证则 fail closed 并保持旧触发路线，不做双路重复分析。

**测试：** 事件 A/B 同秒 hash 反序、乱序和重放；不同来源 seq namespace；2×5 MiB、超限大+小 batch、接收 413、超限单条 dead；worker 未启动/启动失败/消费成功；scheduler 是否只在 readiness 真时切换。

### WP3：持久分析队列/作业状态和 LLM 韧性

**仓库：** `E:\news-insight`。**优先级：** P0。**入口：** `app/stage_queue.py`、`stage_worker.py`、`stage_executors.py`、`jobs.py`、`telemetry.py`、`llm.py`、`main.py`、`settings.py`。

- [ ] 建立一个可查询的 stage state model：queued/running/succeeded/retryable/failed/skipped，含 lease owner/until/epoch、attempt、stage input hash/version、engine、error category、retry time、started/finished。
- [ ] 允许用户可见 job projection 反映 stage 进度与部分完成；状态投影由 durable stage table 重建，不以进程内 future 为唯一事实。
- [ ] worker startup/heartbeat/reaper/queue lag 暴露 health/readiness。API 可以降级提供读取服务，但 ingest drain 不能把 worker 未健康视作成功消费。
- [ ] provider/model/source 并发限制支持跨 worker/跨进程共享上限，或部署层保证只有一个 owner；当前 `app/concurrency.py` 是进程内 semaphore，不能假设多进程全局限额生效。
- [ ] LLM budget 做原子预留/结算或保留额外安全余量；预算缺价格、币种不一、provider usage 缺失均显式显示估算状态。不要默认打开硬预算值，先对账官方账单。
- [ ] circuit breaker 提供持久/共享状态，冷却后 single probe；provider client 400 等非 retryable 错误不应被归入超时重试。保留 429 Retry-After、有限次数+jitter。
- [ ] `llm_attempts` 与 `llm_stage_events` 对每物理 attempt/逻辑 stage 计量，仪表/报表区分实时 token usage、估算、失败、缓存命中、费用币种和价格版本。

**测试：** OS kill、进程重启、lease 过期、双 worker claim、超时/429/400/5xx、数据库 busy、硬预算竞态、breaker half-open；确保只重跑失败阶段、已有阶段不重新收费。

### WP4：LLM 降本、要素抽取和模型评估（不绕过质量）

**仓库：** `E:\news-insight`。**优先级：** P1。**入口：** `app/extraction.py`、`app/extractors/`、`app/stage_routing.py`、`app/tagging.py`、`app/relevance.py`、`app/valuation.py`、`tools/eval_stage_strategies.py`。

- [ ] 补规范 gold：至少按原 PDF 要求双人独立盲标与仲裁（或明确正式 waiver 不再称 gold），按来源分组冻结 train/dev/test；单参考 133 篇仅诊断不可签核。
- [ ] 抽取 54 字段逐字段报告 precision/recall/F1/exact match/覆盖率/空值原因/证据 span。先做稳定字段的规则：金额/单位、截止时间、文号、联系人、机构；每条规则都有负例、不同来源、长文、格式错误回归。
- [ ] GLiNER/UIE/小型中文 encoder 只在有离线权重、license/hash、资源预算、模型启动/CPU/GPU benchmark 的条件下进入候选；不得生产启动临时联网下载。
- [ ] 评估清洗、分类、行业、标签、相关性、价值分分阶段做，shadow 不改用户正式字段；规则输出低置信时回退 legacy；按来源/类别/正文长度做误差切片和置信区间。
- [ ] 禁止恢复全量自动清单生成。清单为用户主动请求的按需能力，应走 job 状态/缓存幂等，提供明确等待/失败提示。
- [ ] 任何 stage 切换需先过规范 ≥90% 对应准确率（若规范定义适用）和业务批准的非劣门槛，且报出节省 attempts/tokens、P95、质量变化；未达标维持 legacy。

**测试：** 用冻结 test 评估，不能在 test 调阈值；场景覆盖 timeout 缺预测、HTML 坏样本、中文单位、多个候选值、schema 版本更改、模型不可用与 fallback。

### WP5：缓存、输入预算、向量与分析阶段可恢复补偿

**仓库：** `E:\news-insight`。**优先级：** P1。

- [ ] stage cache key 至少由 content/hash version、stage/version、schema、prompt、model、config 组成；缓存仅保存验证过的派生结果，禁止 prompt/正文/secret；保留 TTL、字节上限、隐私删除和版本失效。
- [ ] 指标必须能回答 cache hit count、hit latency、避免的 provider attempts/tokens 与 stage；legacy 路径没有经过缓存时不得宣称缓存降本。
- [ ] query embedding cache key 含模型和 preprocess version；跨 uvicorn worker 命中率需观测。若多进程共享缓存是需要的，再评估 SQLite cache；不为小流量引入 Redis。
- [ ] 文章 embedding 作为可重试 stage；失败不能只记日志。分析写入和向量写入分开时确保 search/API 给出索引延迟。
- [ ] 长正文按 stage tokenizer/context 做预算和可追溯分段，不按固定字符盲截断；保留能定位 evidence 的原文 span。输入规范化默认行为改变需独立 shadow 和质量证据。
- [ ] near duplicate 只提示；不自动合并用户可见的不同公告。

**验收：** 相同 stage key 只执行一次；改变内容、prompt、模型或 schema 自动 miss；失败能补偿；损坏 cache 回退；数据删除能清 cache 关联；报告 cache 实际收益。

### WP6：检索和 API 热路径与数据一致性

**仓库：** `E:\news`、`E:\news-insight`。**优先级：** P1。

- [ ] 扩展规模 benchmark 至 5,000、50,000、以及根据负责人数据增长计划选定的下一规模；测 cold/warm cache、真实 semantic model、混合搜索、筛选和深分页。
- [ ] `search_semantic.py` 当前把所有筛选后的 vector BLOB fetchall 后逐条 Python cosine 并按 category sort。先测 CPU/memory 随向量数增长，再采用 NumPy batch matrix multiply、候选预筛或 ANN 索引；保持 rerank 质量与候选截断语义。
- [ ] `LocalModelRuntime` 当前 embed/rerank 使用同一 lock 串行。实测线程安全、推理服务耗时后，选择有界独立锁、单模型队列/批处理或专用推理 worker；禁止未经 benchmark 去掉锁导致模型并发不安全。
- [ ] API 分页稳定 tie-break，明确 total exact/lower-bound/truncated，统一 keyword/semantic/hybrid candidate 语义。query/filter/sort 保持兼容。
- [ ] 只在 `EXPLAIN QUERY PLAN` 证明瓶颈后建索引，测写放大/DB 大小/migration；评估中文 FTS5/分词须同时测搜索质量，不以 P95 单一指标上线。
- [ ] API 按页面需要避免重复读、N+1、过大 payload、长事务和重复 count；列表默认不带正文，详情才带完整正文。

**验收：** 规范所有 DB/API 数字在隔离、生产等价参数和报告数据量条件下达标；20 并发2小时无错误趋势/连接泄漏；搜索候选、分页、权限和结果顺序一致。

### WP7：Web 用户操作、状态反馈与页面设计

**仓库：** `E:\insight-web`；可依赖 API additive contract 任务。**优先级：** P0/P1。

#### 页面现状与建议代码范围

- 首页 `[HomeView.vue](/E:/insight-web/src/views/HomeView.vue:70)` 五类请求在 `Promise.allSettled` 后才结束全页 loading。按“最新公告/统计/推荐/待办”拆独立 load/error/retry，核心公告到达就可用；慢区块维持局部 skeleton。
- 收藏/历史 `[ProfileView.vue](/E:/insight-web/src/views/ProfileView.vue:94)` requestId 可挡迟到响应，但部分分页请求没有 abort；批量取消 `[ProfileView.vue](/E:/insight-web/src/views/ProfileView.vue:202)` 对全量 ID `Promise.allSettled`，单条按钮未按 ID pending 去重。新增每条 pending、有限并发、部分失败结果、删除后刷新有效页。后端 HTTP 成功但实际 removed=false 时不能扣总数。
- 作业 `[useJobPolling.ts](/E:/insight-web/src/composables/useJobPolling.ts:352)` / `[JobsView.vue](/E:/insight-web/src/views/JobsView.vue:113)`：401/403 stop 后刷新按钮仍允许必然失败重试。权限状态映射到“重新登录/联系管理员”；只有网络/可重试状态开放刷新。
- 搜索 `[SearchView.vue](/E:/insight-web/src/views/SearchView.vue:557)` 已有 AbortController + requestId，且区分 loadedCount/total/truncated；保留这种实现，不整页重写。对 keyword、semantic、hybrid 各自的截断/total 下界做契约测试。
- 详情 `[ArticleView.vue](/E:/insight-web/src/views/ArticleView.vue:444)` 已有详情请求取消和序列保护；核验长正文、空结构化字段、清单按需、收藏失败恢复、窄屏 TOC/高亮，避免破坏现有保护。
- 首屏构建：报告记过大 chunk 和预载 Element Plus/vendor；先对当前 `dist` 重新分析 chunk。仅对管理/二级路由和非首屏依赖拆分，使用按需组件/图标，实测 cold cache transfer/parse/interactive，不为消除 warning 做无收益拆包。

#### Web 操作契约

- [ ] 每个 page model 明确 `initialLoading / refreshing / loaded / empty / partial / error / forbidden`；保留旧内容时标“更新失败，显示上次结果”，不将网络错误渲染成空列表。
- [ ] 同资源请求做到 single-flight 或 latest-wins；切 route/unmount/filter change abort 过期请求；按钮重复点击只有一次副作用请求。
- [ ] 收藏批量反馈“成功 N / 失败 M”，失败项可单独重试；全选范围写清楚是当前页还是所有页；删除末页后回退有效页。
- [ ] Job list 和 detail 状态合并；paused/circuit/budget/partial/degraded 分别提供下一步；停止 polling 不伪造 server job cancelled。
- [ ] Search 输入保留 IME 组合输入、提交/清空/返回、过滤器、分页、截断提示；total 与可浏览数量不一致必须明示。
- [ ] 首页核心数据渐进加载；卡片独立重试不重跑全部 API；pull/refresh 中保留已加载数据。
- [ ] 全局 error toast 不遮挡/重复打断；表单保留输入、指出字段、权限失效引导登录；危险操作需确认且确认文案可理解。

#### Web 设计与验收

- [ ] 先盘点 `src/styles/tokens.css`、`main.css`、`element.css` 现有 token。只统一 spacing/字体/颜色/边框/状态色/焦点/disabled/hover，不创建第二套冲突 token。
- [ ] 覆盖首页、分类浏览、搜索、详情、收藏/历史、作业、通知、管理员等 P0/P1 路径，提供 desktop/mobile/wide/125%-150% zoom 的 loading/empty/error/partial 成功稿/截图。
- [ ] 对可见状态使用语义元素和 `aria-live`，dialog focus trap/escape/return focus，键盘完整操作。运行 axe A/AA 并人工检查焦点/对比度/缩放。
- [ ] Vitest 覆盖异步状态、竞态、错误、边界；Playwright E2E 用例和需求双向映射。现报告有 97 E2E、P0 ≥80 目标，但其主要使用 mock，不等于真实服务整链。
- [ ] 添加隔离后端真实契约 E2E：登录、列表/筛选、详情、搜索截断、收藏 add/remove/批量、权限过期、job submit/status/paused/resume 权限、管理员读写（写操作用 disposable staging DB）。

### WP8：Android 用户操作、导航、恢复和可访问性

**仓库：** `E:\androidapp`。**优先级：** P0/P1。**实现用 XML/Fragment/ViewModel 为主，不因该计划无业务理由整体迁移 Compose。

- [ ] `ProfileViewModel.kt:274-280` 收藏翻页先发布新页码，旧列表保留；失败时 `ProfileFragment.kt:635-685` 只有无条目才展示 error/loading，旧列表仍可删，可能在错误页码下执行操作。改为 pending page、不改当前显示页直至成功；请求失败保留旧列表并明确标“旧页数据”。
- [ ] `ProfileViewModel.kt:312-342` 当前依据 Result.success 更新总数，只在页空时重取。删除任意记录会改变 OFFSET，可能漏看原末尾项。成功后读取服务端实际删除数量并刷新有效页；限并发/去重；失败项可重试。
- [ ] `SearchViewModel.kt:531-571,685-691` 请求每类 `per_category=100` 后本地翻页，UI 可能显示服务端大于 loadedCount 的总量但无法翻到完整命中。按 mode 显示候选上限、total lower-bound/truncated、实际可浏览条数；keyword/semantic 分别测试。
- [ ] `JobsViewModel.kt:73-87` `loadJobs()` 请求无 single-flight/sequence/cancel，慢旧响应能覆盖新列表；`:139-170` 详情 publish 不更新列表 item；selectedJobId 不保证进程死亡后恢复。加请求序列/取消、把 detail merge 到列表、用 SavedStateHandle 或等价小状态存 selected job ID/polling intent。不能把“停止轮询”误显示为服务端取消。
- [ ] `[NotificationsViewModel.kt:114-126](/E:/androidapp/app/src/main/java/com/xmsb/app/ui/notification/NotificationsViewModel.kt:114)` 乐观标记已读忽略 repository Result；失败保持 false success。失败回滚或对账并显示逐条重试状态。
- [ ] `ArticleViewModel.kt:93-95` 客户端在详情 GET 后又 POST `recordHistory`，而后端详情 GET 也调用 `record_history`。后端按 `(user_id, article_id)` upsert，因此会产生重复写操作但通常不会形成重复历史行；选择一个写入 owner 并用请求/DB 断言验证。`ArticleActivity.kt:337-340` 收藏等状态变化反复生成/推送完整 payload，缓存 immutable 正文 payload、对收藏/次要区域增量更新。
- [ ] HomeViewModel 启五请求但等待全部 await 后统一发布页面；拆区块 state，让文章列表先显示。测试慢推荐/待办不阻塞首屏。
- [ ] 管理写操作对 401/403 要统一 session invalid/permission UI；禁止 no-op 后按钮恢复、用户无反馈。密码/用户管理写请求要防重复提交并清理表单敏感内容。

#### Android 页面设计与验收

- [ ] 维护统一 Loading/Empty/Error/Partial/Offline 组件样式；保留 stale content 时标记更新时间；提供 retry CTA、retry-after 文案和无障碍 announcement。
- [ ] 检查返回导航、搜索状态保留、当前 tab/page/筛选在旋转/进程重建后的恢复；大正文阅读位置/TOC/收藏状态变化不跳回顶部。
- [ ] TalkBack：图标按钮 contentDescription、卡片标题/摘要阅读顺序、收藏 checkbox 状态、错误/进度可播报、点击目标至少规范目标、焦点不被刷新重置。
- [ ] 大字体/字体缩放、横屏、窄屏、高对比度、系统动画关闭、键盘打开、网络离线/恢复下检查布局；不要把关键文本固定成截断高度而无查看全文操作。
- [ ] 确保 RecyclerView/文章长正文不会在收藏/次要状态更新时重新 inflate 整个正文；基准长正文 bind/scroll frame 和内存。
- [ ] 使用 ViewModel coroutine/test dispatcher 测迟到响应、并发、重试、Activity recreation；AVD instrumented/Espresso 做真实 UI 路径。无设备授权时不擅自碰连接设备；真实后端只连隔离 staging。
- [ ] 现报告为 JVM 142 tests、AVD xmsb 6 Espresso；没有物理真机/真实飞行模式/30s timeout/管理写联调。新增证据分开标注，不沿用旧数宣称覆盖。

### WP9：跨客户端 UI/API 契约、批量操作 API 与同步策略

**依赖：** WP2+WP7+WP8。**仓库：** backend + 两客户端。

- [ ] 冻结 shared fixture contract：success/data/meta、分页 exact/lower-bound、错误 retryable/retry_after、job queued/running/partial/degraded/paused/failed/cancelled，收藏删除实际变更数与部分失败。
- [ ] 先评估 `/v1/me/favorites` 的现有 API 能否安全批量删除；若不行，新增 additive `POST/DELETE batch` endpoint，响应每个 article ID status + removed flag + actual count + retryable code；设置最大 batch，服务端单事务或有界分批。
- [ ] API 所有写入支持幂等键或自然 idempotency；客户端 timeout 重试不能二次扣数、重建 job 或重复历史事件。
- [ ] 同一个响应 fixture 由 Web 和 Android contract tests 消费，保证错误提示分类一致；页面只映射 user-safe text，不透出 internal stack/LLM provider detail。
- [ ] 不让每次文章打开同时产生 GET 自动历史与客户端 POST 两次写。更新 API docs、Web/Android tests 和 migration note。

### WP10：性能、稳定性、隐私与部署

- [ ] 生产等价隔离基准：API 20 并发、冷/热语义搜索、目标数据规模、LLM provider 用受控 mock/sandbox、客户端冷首屏/网络节流。严禁生产付费 provider/真实用户账号做压测。
- [ ] 2h mixed 测试监视 CPU/RSS/private bytes、DB busy、WAL size/checkpoint、FD/TCP、队列 lag、最老 age、错误/重试趋势；注入 slow reader 识别 checkpoint starvation。
- [ ] SQLite backup API 备份、验证可打开/integrity/row summary；DB migration 在副本测新旧镜像兼容及回滚路线；保留可恢复制品。
- [ ] 依赖和模型文件锁版本、hash/license、下载来源、SBOM；模型清单下载需强制 hash/revision 校验。未授权/未评估模型不入镜像。
- [ ] 保留期覆盖 crawler outbox/runs/trash 和 insight stage/cache/shadow/job/user records；逐表写 owner、TTL、删除级联、legal/业务保留决策。
- [ ] 脱敏日志/指标/截图，不将高基数 article IDs 放 metrics label；客户端错误页面不得暴露后端异常或 provider 信息。
- [ ] 安全复核 crawler SSRF/redirect、鉴权、跨用户收藏/历史、CSRF/缓存、XSS sanitized HTML、管理 CRUD。任何外网/DNS/磁盘满/OS kill 注入先在隔离环境。

### WP11：质量基线、完整测试和最终验收

- [ ] 质量样本 500+、≥50 来源、来源/类别/时间分层每层≥10；双人独立标注/仲裁，冻结 test，报告每字段/类别 P/R/F1/exact/覆盖与置信区间。
- [ ] 5,000+ synthetic performance rows 可重建，固定 seed、schema 和机器；再按实际增长目标做更大规模测试。
- [ ] crawler：compileall、regression unittest、smoke、api_smoke、ruff、mypy；验证出站 payload/ingest/恢复 E2E。
- [ ] insight：pytest、ruff、mypy、YAML lint、stage worker off/on、API contract、目标容量与故障测试。
- [ ] Web：Vitest、typecheck、非改文件 ESLint、style lint（先确定命令是否 fix）、build、Playwright browser matrix、axe、真实隔离 API E2E。
- [ ] Android：`:app:testDebugUnitTest`、`:app:lintRelease`、instrumented AVD、TalkBack/字体缩放/旋转/后台恢复、隔离后端联调。报告 warnings，不把“0 errors”说成无问题。
- [ ] 全系统验收报告逐条对照规范；标注未达/不适用/环境不一致。分别报告 API P95、用户操作完成时间、job 入队到终态、freshness、LLM attempts/tokens/费用、cache hit、quality；不得用吞吐除数伪装单条 E2E 时延。
- [ ] 先 canary 非生产，再小范围生产灰度；每档需明确负责人、观察窗口、停止条件、回滚开关。生产开 drain 需要消费者健康和投影前进；切换模式后可回到 legacy 不丢数据。

---

## 4. 任务依赖、并行分工和交付格式

```text
WP0
 ├─ WP1 (当前数据/用户可见性) → WP2 (事件顺序/413) → WP3 (持久作业/LLM韧性)
 ├─ WP4 (质量/降本评估) ─────┐
 ├─ WP5 (cache/embedding) ────┼→ WP6 (检索/API)
 ├─ WP7 (Web UX) ─────────────┤
 └─ WP8 (Android UX) → WP9 (共享契约/批操作 API)
                 WP1-WP10 → WP11 验收/灰度
```

建议分工：

1. **Integration lead：** WP0/跨服务契约/WP11，唯一 owner 是 API/状态 schema 与 release gate。
2. **Crawler agent：** WP2 crawler 侧 seq/byte batch/dead-letter/retention，限定 `E:\news`。
3. **Insight agent：** WP1/WP3-WP6 后端，限定 `E:\news-insight`，先不启 production flags。
4. **Web agent：** WP7，仅 `E:\insight-web`，先 P0 操作逻辑再页面设计/性能。
5. **Android agent：** WP8，仅 `E:\androidapp`，先 ViewModel 状态正确再 UI polish/设备测试。
6. **API contract integration：** WP9 先评估 additive endpoint；任何改变要由各仓库 owner 分批完成，不允许多人同时改同一 migration/文件。

每个 agent 认领 WP 前在共享任务记录声明文件 owner。禁止两个 agents 并行编辑相同文件、同一 Compose、同一 route、同一 API contract fixture。Agent 不做 commit/push。统一交接记录：

```text
WP 编号 / owner：
开始 HEAD + 工作区状态（摘要）：
修改文件与 API/视觉行为变化：
复现步骤 / 测试新增：
定向与全量命令、实际结果：
性能/质量/操作次数对比：
隐私/迁移/部署影响：
feature flag / 回滚：
未达标、待决策和证据路径：
是否触碰生产（本计划默认否）：
```

---

## 5. 上线停止条件与回滚

停止扩大灰度或关闭新路线，如果：

- worker 未健康、outbox consumer lag 超过批准值、dead 增长、projection 没有前进或 219 类历史 pending 无法解释。
- 出现同文章乱序覆盖、重复 job/扣费、失去已成功 stage、向量/搜索缺失未提示、用户收藏总数与后端不一致。
- 指标/数据不足以证明达到规范质量/性能，或仅有 mock/合成结果却被当作真实服务签核。
- 质量低于规范或批准非劣门槛、LLM provider error/超时/成本显著上升、作业长期 queued、客户端错误状态误报成功。
- SQLite lock/busy/WAL 长期增长、内存/FD 持续上升、客户端页面冻结/请求风暴、权限/隐私泄露。

回滚优先关闭 stage route/cache/worker/drain feature flag 并恢复旧 API 读路径；保留队列/事件作为可重放事实，不删除用户数据。DB 使用备份副本和明确 migration 兼容方案，不直接覆盖活动 WAL DB。生产回滚前由负责人批准并保存时间点、影响窗口、验证证据。

## 6. 外部方案资料和选型边界

- SQLite WAL 的并发、checkpoint、同库单 writer 约束以[SQLite 官方 WAL 文档](https://www.sqlite.org/wal.html)为准。已核验：WAL 可改善 reader/writer 并行，但仍只有一个 writer；长读可能阻塞 checkpoint 进展。
- 本计划不预先要求引入 Kafka/Redis/独立向量库/Paging 迁移/Compose 重构。先测当前 SQLite/HTTP/本地模型瓶颈；只有明确吞吐、部署或功能需求证明收益后，另做迁移设计、运维成本和回滚评估。
- 搜索引擎联网查询曾遇验证阻断，未用未经核验的厂商文章支撑设计；本计划的具体建议优先来自当前源码、测试和本次实际状态核对。

## 7. 第一周执行顺序建议

1. WP0 核对当前状态并审阅报告证据。
2. P0 数据链路只读对账：暂停 job、pending outbox、embedding 缺口逐条数清楚；不做生产 resume。
3. WP2 seq + 413 的隔离 E2E；WP7/8 客户端收藏翻页、403、列表竞态、首页渐进加载添加 characterization tests。
4. WP1/3 设计并实现队列健康门和恢复/embedding 补偿；本地 staging 做故障注入。
5. 先完成 Web/Android 低风险用户操作改进，再推进批量 API contract；真实后端 E2E 使用 disposable DB。
6. WP4 质量数据后再判断规则/本地模型能否降本；不得为了成本数字把规则放主路。
7. WP6 目标数据量性能测试，再进行 WP10/WP11 的安全/稳定性/全量验收。

