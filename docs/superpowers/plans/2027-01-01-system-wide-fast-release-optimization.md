# 全系统提速与 LLM 降本版本执行计划

> **给执行 Agent：** 必须先通读本计划以及四仓 `AGENTS.md`/README/项目开发约定；按工作包建立隔离 worktree，使用 `superpowers:subagent-driven-development` 或等价的多 Agent 流程逐项执行。每个任务均需要实现者、独立 reviewer、自动化证据。不得把本计划当作生产写入、密钥、真实付费模型流量或客户质量签核授权。

**目标：** 在保持核心数据正确性、用户可用性和现有 API 兼容的前提下，交付可回滚的新版本候选，使代表性工作负载的端到端响应显著加快、每篇成功分析的真实 LLM 成本显著下降，并能以可复现实测证明收益而不是只凭配置或代码推断。

**架构：** 以持久化事件/阶段作业为系统事实源，隔离抓取、分析、索引与交互式查询资源；请求热路径优先使用索引、规则、缓存和异步阶段结果，仅把高价值且质量门槛通过的阶段交给 LLM。保持旧分析路径和 API 兼容，按阶段 shadow→canary→小流量→全量推进；任一质量/成本/延迟门失败即自动回退。

**技术栈：** `E:\news` Python/FastAPI/SQLite/urllib/Playwright；`E:\news-insight` Python/FastAPI/SQLite/本地模型/LLM；`E:\insight-web` Vue 3/TypeScript/Vite/Vitest/Playwright；`E:\androidapp` Kotlin/Android Views/Coroutines/Retrofit/JUnit/Espresso；Docker Compose 与现有 CI。

**依据：** `docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`、`docs/implementation-reports/wp11-final-acceptance-2027-01-01.md`、`docs/implementation-reports/wp11-spec-traceability-2027-01-01.md`、`docs/implementation-reports/wp6-real-model-benchmark-report.md`、`docs/implementation-reports/llm-cost-optimization-result-report-2026-12-31.md`。这些是历史证据；执行开始必须重测并确认 PDF 原文口径。

## 全局硬约束

- **仓库边界：** 仅限 `E:\news`、`E:\news-insight`、`E:\insight-web`、`E:\androidapp`。运行目录 `E:\newsdocker\v3` 不作为源码工作区。任何 agent 开始前记录 HEAD/branch/dirty/untracked 和测试基线；只在独立 worktree 操作，不执行 `reset --hard`、`clean`、覆盖或移动原工作区文件。
- **生产边界：** 不默认启动 drain、stage queue、scheduler、作业恢复、模型调用、迁移、删除、重启或部署。新版本先在隔离环境和 RC 环境验证。生产发布需要既有授权/运维流程；没有授权时停在可发布 RC，不伪称已上线。
- **敏感数据：** 不将生产正文、URL 私有配置、DB、cookie、token、key、真实用户标识放入 git/测试报告/日志/截图。使用合成或经过批准的脱敏数据；证据只保留汇总、hash、脱敏 ID。确认本地 secret 文件忽略规则和扫描结果。
- **质量优先：** 单人标签不能作为规范 gold；模型输出不能自我充当金标。规则/小模型/缓存进入正式路径前，以冻结 holdout 的质量与业务非劣门为准；未过则该 stage 继续 legacy LLM 或明确标注未完成，不可把低质量猜测写成成功。
- **账单真实：** 所有 LLM 经济性按物理 provider attempts、输入/输出/cache tokens、失败重试、币种/价目版本及账单对账计量。模型调用没有授权或预算时用 mock/离线基准，不能声称已获得生产成本收益。
- **SQLite：** 同一 DB 单写者约束不变；有界批写、短事务、WAL checkpoint/备份与 busy/retry 必须一起测试。禁止靠无限 worker、无限并发或逐项并发 DELETE 提速。
- **兼容性：** 先冻结现有 OpenAPI/JSON fixtures/Android DTO；破坏性 schema、字段语义或状态改变需版本化及兼容窗口。客户端统一以服务端最终状态确认收藏、任务、权限和管理员操作。
- **依赖门禁：** 当前工作区有大量既有未跟踪报告、证据和 DB WAL/SHM；只新增本计划，不归档/删除/格式化这些文件。Web `lint` 若带 `--fix` 禁止用于只读检查；Android 设备不得未经授权清理或改动。
- **基准公正：** 新旧同一提交基线、数据集、机器、索引、模型权重、预热状态、并发、网络与统计定义；同时跑冷/热、P50/P95/P99、错误率、吞吐、资源峰值。性能环境不得与集成/生产共用。

## 现状判断与目标定义

历史验收报告显示：代码/离线测试较多，但若干验收未闭环；生产快照中曾有 outbox 积压、分析队列关闭、`circuit_open` queued job、analysis/embedding 缺口；旧数值不能当成现在仍然成立。旧基准还表明 semantic/hybrid 检索中 Python 向量全表扫描和 rerank 可能成为秒级热点；去掉 rerank 又可能破坏候选召回，所以必须把候选规模与重排质量/延迟分开测试。stage cache 开关为开不等于 legacy 主路径实际命中；生产成本优化必须通过真实 attempt/token/账单测量。

首个执行日建立基线并将下列目标作为版本门槛。若 PDF 原文指标更严格，采用更严格值；所有 p95 指标在固定测试环境按至少 3 次独立重复报告中位数及每次原始结果。

| 指标 | 发布目标 | 测量定义 |
|---|---:|---|
| LLM 单篇成功分析成本 | 相比冻结生产/legacy 基线降低 ≥50%（目标，不是预先承诺）；质量门不过的 stage 不计作可替换 | 对账后的 provider 费用 ÷ 成功完成分析的唯一文章数；另报 stage/来源/类别分层、attempts、缓存和失败成本 |
| LLM 无效调用 | 重复/重试造成的重复成功 stage 调用降低 ≥80% | 相同 `(article, stage, input_hash, model/config version)` 物理成功调用数；重放不能重复收费 |
| 数据库/API 热路径 | 达到 PDF 对 DB 列表 P95≤200ms、详情≤100ms、筛选排序≤500ms、全文检索≤300ms（按原文口径校准） | DB 计时与 HTTP 端到端分开；5k/50k/增长目标规模，cold/warm，分页/筛选组合 |
| 系统交互 | 对当前基线同负载，核心读取 HTTP P95 至少改善 30%；抽取 100 条入队到终态均值≤5s（需匹配 PDF 定义） | 登录、列表、详情、搜索、job submit/status 分开计时；队列端到端不能用单次处理耗时替代 |
| 稳定性 | 混合 20 并发连续 2h 无数据丢失；可恢复失败；5xx/超时及队列积压不恶化 | 独立性能环境；记录进程重启、慢查询、DB busy、队列 oldest age、内存/CPU |
| 质量 | 清洗≥95%、标注/分类≥90%、要素抽取≥90%（以 PDF 原文定义和分层为准） | ≥500 样本、≥50 来源、每个规定分层≥10；有冻结标注规范、双人盲标和争议仲裁证据 |
| Web/Android | 所有 P0 流程可用，错误/空/部分/过期/权限状态清楚；无 P0/P1 回归 | 真实隔离后端契约、弱网/超时/重试、关键页面性能； mock 测试不能替代联调 |

如果基线只差数个百分点、样本不足或测试环境不满足，报告真实结果并标记阻塞；不允许调整统计口径来制造通过。速度“全面大幅提升”不以一个均值概括：每项均需展示旧/新、差值、分位数、运行环境、CI artifact 与是否可复现。

## 目标系统决策

1. **事件与队列：** crawler outbox 使用稳定 `seq` 和版本化事件；insight durable stage ledger 以 `(namespace, article_id, stage, input_hash, stage_version)` 幂等。stage 可独立重试/取消/恢复；outbox、ingest、stage、projection、embedding 均可 reconciliation。API 读取数据与昂贵分析异步解耦。
2. **LLM 路由：** 每个 stage 由显式策略选择 `deterministic -> validated cache -> validated local model/rules -> LLM fallback`。每条路由记录原因、质量版本、费用、延迟和结果来源。仅成熟确定性字段（如明确格式金额/期限/文号）默认优先规则；复杂语义分类/价值分析不做未经验证的硬替换。
3. **成本控制：** stage 输入做 token-aware 预算和证据定位；内容/提示词/模型/schema/配置版本全入 cache key；错误分类和 retry-after 有界；provider concurrency/budget/circuit breaker 跨 worker 可见；按篇预算与 kill-switch 可审计。缓存不得存原文/secret。
4. **检索：** 查询 embedding cache 单飞；文章 embedding 是独立可补偿 stage；向量检索先收窄候选再有界批量相似度计算，rerank 仅用于小候选集且受预算/延迟阈值保护；搜索响应必须说明候选截断、索引覆盖和 fallback，不伪报 total。
5. **前端：** Web/Android 共用 API 语义和状态定义（loading/partial/loaded/empty/stale/error/unauthorized/queued/running/paused/succeeded/partial/failed）；页面分区加载，保留旧数据并支持局部重试；请求取消/latest-wins/single-flight；用户操作显示服务端确认结果，禁止乐观成功不对账。
6. **部署：** 进程/服务资源池分离：交互 API 不被抓取/LLM/embedding/rerank 挤占。容器先支持 worker health/readiness、优雅停机、资源限制、版本标记和回滚；是否拆部署/引入 Redis/向量库由压测证据决定，不以引入基础设施本身作为优化。

## 多 Agent 组织方式

总协调 Agent（执行 lead）维护 contract、DAG、版本分支、风险和发布 gate；同时最多并行 8 个实现 Agent，另外安排独立审查 Agent。用户说执行体 token 充足，可将 token 用于独立代码审查、失败路径测试、性能复核和证据交叉验证，但不复制相同工作：每个 agent 必须有独立任务、文件 ownership、输入输出和退出条件。

| Agent 角色 | 独占工作范围 | 不得碰 |
|---|---|---|
| A Contract/Integration lead | 新建跨仓 contract/ADR、OpenAPI、fixture 和兼容表；分配冻结后的 schema | 各业务实现文件（除 contract 文件） |
| B Crawler/Data | `E:\news` crawler、outbox、SQLite、news API、对应 regression tests | insight 代码、共享 fixture；先向 A 提接口 PR |
| C Insight queue/runtime | `E:\news-insight` durable stage/ingest/reconcile/worker/lifecycle | LLM 策略文件由 D 负责；公共 contract |
| D LLM/quality | insight 抽取、路由、缓存、预算、模型评估及成本报表 | queue/schema/公共 contract；通过 C/A 接口工作 |
| E Search/API | insight search/query/model/index 与 benchmark | queue 和 LLM route；先消费冻结 contract |
| F Web | `E:\insight-web` 页面、组件、API client、Vitest/Playwright | Android、OpenAPI/fixture |
| G Android | `E:\androidapp` UI/ViewModel/repository/DTO/tests | Web、共享 API schema |
| H QA/Performance/Security | 只读测量、测试资产、质量集流程、端到端 harness、供应链复扫 | 业务实现；发现问题写报告/issue 不直接叠加修复 |
| I Independent reviewer(s) | 对每个工作包做契约、数据丢失、race、安全、回滚和性能复核 | 不与被审实现共用作者；不以另一份总结替代 diff review |

**冲突治理：** 一个文件仅一个 owner；同一仓库用各自 worktree/分支。共享 OpenAPI/fixtures 只由 A 修改。每个 PR 先 rebase 到 integration branch，由 lead 以依赖 DAG 合并；contract 冻结前业务任务只允许 characterization tests/独立基准。跨仓字段变化必须 A 发布契约版本、B/C/E/F/G 对照适配。没有 merge queue 时 lead 串行 cherry-pick，禁止同时直接写同一分支。

**每 agent 必交：** 变更文件列表；行为前后差异；测试命令和 exit code；至少一条失败路径验证；benchmark 原始 JSON/CSV+摘要（适用时）；schema/API 影响；数据迁移/回滚；剩余风险；commit SHA。Reviewer 独立检查 diff 和运行关键测试，给 `PASS`/`CHANGES_REQUIRED`/`BLOCKED` 及行号证据。agent 遇到生产授权、真实人工 gold、商业模型授权等边界必须停在隔离环境并准确标记，不得自行越权。

## 依赖 DAG 与里程碑

```text
R0 冻结基线/合同 ──┬── R1 crawler seq/outbox ─┬─ R3 stage durability/reconcile ─┬─ R6 灰度包
                   ├── R2 性能 harness       ├─ R4 LLM/抽取/cache             ├─ R7 e2e + 客户端联调
                   └── R5 search 热路径 ─────┘                                 └─ R8 RC/回滚演练
R0 ── R9 Web ────────────────────────────────────────────────────────────────┘
R0 ── R10 Android ───────────────────────────────────────────────────────────┘
R4/R5 的生产路由开关取决于独立质量与性能 gate；R8 不能把未过 gate 的优化硬推全量。
```

建议尽快并行，按 gate 而非日历压缩工期：R0/R2/R9/R10 起步并行；R1/R3/R4/R5 接口冻结后并行；R6/R7/R8 串行依赖所有合入结果。每个工作包结束都可独立构建、测试，形成可回滚提交。

## 工作包执行卡

### WP0 — 四仓快照、规范/合同/基线（P0，lead+A+H）

**文件：** 新建 `docs/implementation-reports/fast-release-baseline-<run-id>.md`；按仓库读取 `AGENTS.md`、README、lockfiles、CI；不改业务文件。**动作：** 记录四仓 HEAD、clean/dirty 文件名、Python/Node/Gradle/Docker 版本、实际命令；重核当前部署版本和关键 feature flags（只读、变量白名单）；检查作业/outbox/analysis/embedding coverage/旧版本；采样 API contract fixtures 与 DB schema。逐页复核测试规范 PDF，保存 SHA-256、条款页码、样本口径、测试环境要求；把状态分成已验证/部分/未测/阻塞。对核心 API 建立 OpenAPI、错误、分页、job 与文章状态冻结快照。

**基准 harness：** 分别建立 crawler fetch/extract、DB query/write、ingest/stage、LLM fake+真实授权小样本、embedding/rerank/search、HTTP concurrency、Web Lighthouse/Playwright、Android Macrobenchmark/Perfetto 的命令和结果 schema。每项跑 3 次，不覆盖既有 artifact。真实模型/生产请求默认关闭。

**验收：** PDF 所有相关性能/质量/客户端条款能映射到脚本/数据/owner；基线可重跑；所有生产事实有时间戳；secrets 没出现在输出；所有 dirty 变化保持不动。R0 由 A 发布 contract freeze commit 和 ADR；后续 agent 以其为唯一接口基线。

### WP1 — crawler、SQLite、outbox 响应与事件可靠性（P0，B；`E:\news`）

**目标文件：** `outbox.py`、`analysis_contract.py`、`news_crawler.py`、`news_api/db.py`、`news_api/jobs.py`、对应 `tests/`/`regression/`、`api_smoke.py`；先由 B 盘点精确测试路径并在任务 PR 列全。

1. 增加 characterization：相同秒更新顺序、重复 run、断网/429/413、DB busy、部分 batch、scheduler stop/restart 的现有行为。
2. 在出站 schema 加 `event_schema_version`、稳定源端 `seq` 和 `trace_id`（不加正文）；seq 作为版本顺序，hash 只作内容同一判断。insight 尚未适配前保留旧字段和 feature flag，默认不切换出站模式。
3. batch 按 JSON UTF-8 实际字节数和单事件上限分组；413 二分，单事件仍超限记录可见 permanent reason，不影响同批其他事件。5xx/429/timeout 有界 exponential backoff+jitter/Retry-After；请求/响应总时限有上限。
4. SQLite 先用 `EXPLAIN QUERY PLAN` 和读写 profile 定位；只加被真实 query 使用的复合索引，测 DB size、insert/update、WAL、migration 时间；大列表查询保持稳定 tie-break。批写用短事务并明确 busy retry 上限。
5. 增加可只读跑的 reconciliation 命令，按 seq/article_id 输出各阶段计数和脱敏 gap 类型；修复命令 dry-run 默认，仅显式输入 ID/上限后生成操作计划。禁止自动全库重抓。

**测试：** 单元与临时 SQLite 集成；事件乱序/重复/冲突；2×大事件+小事件分批；413 拆分；进程中断与幂等重跑；10 篇批写≤2s 与索引前后查询基准；SSRF/重定向安全现有回归保持。**验收：** 旧 API fixture 不变或有兼容说明；outbox 仅在接收端新契约可用时允许灰度开启；reconcile 不泄漏 URL/正文。

### WP2 — durable stage queue、worker 和 job projection（P0，C；`E:\news-insight`）

**目标文件：** `app/stage_queue.py`、`app/stage_worker.py`、`app/ingest.py`、`app/jobs.py`、`app/telemetry.py`、`app/settings.py`、对应 migrations/tests。先画现有 stage/job 表状态图，禁止另造重复队列。

1. 每个 stage 持久记录 `stage_key,input_hash,version,status,attempt,lease_owner,lease_until,epoch,next_retry_at,started_at,finished_at,error_class,engine`；lease 过期 reaper 只能重新领失败/超时阶段，epoch fencing 防旧 worker 覆盖新结果。
2. worker 有启动 readiness/心跳/队列 oldest age、吞吐、租约回收、stage duration；graceful shutdown 停止 claim、完成短事务并释放/过期 lease。API 读取仍工作，ingest readiness 不能虚报成功消费。
3. jobs 从 stage ledger 派生阶段进度/部分完成/暂停原因；同请求幂等 key 防止重复提交。暂停/取消语义明确：客户端停止轮询不等于任务取消；resume 仅调度未完成 stage。
4. worker 与 API 资源隔离参数化，单写者 SQLite 下禁止多 worker 同时无界写；实测 1/2/4 worker 后选最大稳定吞吐。若多进程共享 claim 不能证明正确，先保持单 owner。
5. 新增只读 reconciliation 检查 crawler seq→ingest→stage→projection→embedding；每处缺失有可单项补偿入口和 idempotency。

**测试：** 双 worker 抢同 stage、process kill/restart、lease 过期、fencing、数据库 busy、重复 ingest、partial stage、reaper、worker 不健康 readiness、job polling、旧 API 状态兼容。**验收：** 相同 input/stage 只成功一次；失败阶段可恢复，已成功阶段不重新计费；能以指标证明 queue 没有永久饥饿。

### WP3 — LLM 费用治理、抽取与质量路由（P0/P1，D+H；`E:\news-insight`）

**目标文件：** `app/extraction.py`、`app/extractors/`、`app/stage_routing.py`、`app/llm.py`、`app/concurrency.py`、`app/settings.py`、评估与成本工具/fixtures。

1. 先建立 stage cost ledger：每个物理 provider call 存 provider/model/operation、input/output/cache token（未知则 null）、duration、retry ordinal、status/category、price version/currency、stage key；日志只存脱敏 ID/hash。对账 provider 账单后才报告费用绝对值。
2. 增加成本优化前后的离线计数：attempts/1000 篇、成功 stage/1000 篇、cache hit、重试损耗、失败花费、token/篇、P50/P95 和成本/成功文章。对不支持 usage 的 provider 用明确“估算”字段。
3. stage 预算和 provider 并发原子预留/结算；按 provider/model 独立限流；非 retryable 4xx 不重试，429 服从 Retry-After、网络/5xx 有界重试+jitter；持久 circuit breaker half-open 只有单 probe；全局/单 stage kill switch 立即阻止新调用但不丢已有结果。
4. cache key 必须含 `namespace/article_id + input_hash/hash_version + stage + stage_version + schema + prompt_hash + model + route/config version`；支持有界容量、TTL、损坏回退、失效和删除；cache 不保存正文/prompt/secret。明确 legacy pipeline 的实际接入点，通过测试证明命中减少物理调用。
5. 规则只用于精确格式字段，返回 evidence span/source/confidence；建立正负例。分类/相关性/industry/value 先 shadow 比对，不影响正式输出。小模型候选（UIE/GLiNER/encoder）必须离线权重、许可证、hash、冷启动/内存/吞吐基准；无法启动即 fail-closed fallback。
6. 建立人工金标流水线：≥500、≥50 来源、按规范分层每层≥10；双人独立盲标、仲裁、规范版本、样本 hash、脱敏和 split 隔离。人工质量标注是不可自动伪造的输入依赖；执行 agent 能自动准备和校验流程，但没有真实标注授权/标注者时不能宣称达标，也不能把模型评估集当 gold。
7. 在 frozen train/dev 选策略与阈值，holdout 只跑一次；分别报告字段 precision/recall/F1/exact match/coverage/null reason、分类等准确率，按来源/类别/长度切片及置信区间。切换 gate 为规范门槛+和 legacy 非劣置信区间+收益门槛；未过则该 stage 保持 legacy。

**测试：** fake provider 验证 budget 竞态、重试物理次数、retry-after、breaker、cache key 全因子和缓存损坏；真实模型只在授权隔离 run 上调用并保存汇总；无效/超长输入、多个候选、缺证据、模型不可用/超预算 fallback。**验收：** 至少一个通过质量门的 stage 证明成本下降才可将其设为 canary；没有通过 stage 也仍能交付治理/测量能力，但不得声明 ≥50% 实际降本。

### WP4 — Search、embedding、查询 API（P1，E；`E:\news-insight`）

**目标文件：** `app/search_semantic.py`、search/index/embedding/query cache 模块、API routes、数据库索引、benchmark 工具。

1. 基线分解 keyword SQL、vector fetch/decode、cosine、merge、rerank 各段耗时和峰值 RSS；5k/50k/增长目标规模，冷/热 cache、50/100/500 候选、真实模型需显式授权。
2. 用 SQL 前置过滤+top-K 有界候选；优先评估 NumPy batch matrix multiplication（若已有依赖可用）、确保 lock/线程安全后单模型 batch；ANN/专用向量 DB 只有 50k+实测证明简单方案不足且总运维成本可接受才提 ADR，不在本版本直接引入。
3. 解耦 `candidate_k` 和 `rerank_k`。rerank 是可关、可超时、可预算的最后阶段；超时按稳定的 pre-rerank 相关性顺序返回并标 `rerank_applied=false`，不可返回空集。用冻结 query set 比对 recall@k、nDCG/MRR 与延迟。
4. embedding 每文章独立、持久、可补偿；model/preprocess version 进 key。查询 embedding cache single-flight；缺 embedding 的候选用 keyword 补集，响应含 coverage/truncation/fallback reason。禁止 semantic inner join 静默丢文章。
5. 对全文/列表/详情/筛选分页用 EXPLAIN 调索引，测 5k/50k、write amplification、migration、DB 大小。total 是精确还是截断/下界要明示。保持稳定排序 tie-break 和 timezone。

**测试/验收：** 空索引、缺 embedding、模型不可用、rerank 超时、部分候选、筛选为空/大量结果、cache 并发；搜索质量不退化超业务门且满足 PDF P95 目标，否则保留 legacy 算法并报告瓶颈。

### WP5 — Web 交互与前端性能（P1，F；`E:\insight-web`）

**目标文件：** `src/api/**`、`src/composables/**`、`src/views/**`、`src/components/**`、`tests/**`、Playwright 配置与性能脚本；不修改 contract fixture。

1. 用冻结 contract 定义统一请求错误/401/403/429/retry-after/job 状态；一个 API client 负责 auth、timeout、AbortController、错误映射、trace ID 和脱敏。
2. Home/Search/Article/Jobs/Favorites/Admin/Category 建统一异步状态；页面分区并行加载，已显示数据 refresh 时保留旧内容；每个区块独立 retry；路由卸载/filter 变化取消过期请求并 latest-wins；同资源 GET single-flight，mutation 由幂等 key 或按钮锁防重复。
3. 收藏/管理/任务操作仅在服务端确认后更新；批量显示成功 N/失败 M，可单项 retry；删除后页码和 selection 校正；401 清 session 并给重登录路径，403 说明无权限；429 使用 retry-after 不连续轮询。
4. 首页/列表拆 chunk 与慢图；长列表采用虚拟化只在 profiler 显示瓶颈时启用；搜索输入 debounce 与显式 submit 兼容 IME/清空/快速变更；请求合并和缓存需保持 auth namespace/失效正确。
5. Web Vitals: LCP/INP/CLS、JS transfer、route transition、long task、列表滚动内存；按 desktop/mobile/125–150% zoom 与三次清缓存中位数测试；a11y keyboard/focus/axe。既有 `lint --fix` 不可用于验证。

**测试：** Vitest 覆盖状态/竞态/迟到响应/重试；Playwright mock 仅作为组件回归，再增加隔离真实后端 P0 E2E（登录、列表、搜索、详情、收藏、job、权限）。**验收：** P0 E2E 与需求追踪 100% 映射、没有 P0/P1、首屏/route 指标与基线比较，截图和 runtime 原始日志完整保存。

### WP6 — Android UX 与性能（P1，G；`E:\androidapp`）

**目标文件：** `app/src/main/java/com/xmsb/app/**`、`app/src/test/**`、`app/src/androidTest/**`、Macrobenchmark/基准模块（如现有 gradle 结构允许）。

1. Retrofit/repository 采用同一错误语义、timeout、Retry-After、coroutine cancellation；ViewModel 生命周期停止不等于后台 job 取消；每个 screen request 有 generation ID 防迟到响应覆盖。
2. 统一 UiState/错误 copy：loading/partial/stale/empty/error/unauthorized/offline/queued/running/paused/succeeded/partial/failed；首页区块独立刷新；旧数据在刷新期间可读但不能误触发已失效 mutation。
3. 收藏/项目/管理员 mutation single-flight + 服务端最终对账；失败保留用户输入/选择；批量错误按项展示；job 提交和状态轮询有上限、页面离开取消轮询。
4. 验证旋转/进程重建/横竖屏/深色/大字体/键盘/ TalkBack/48dp/对比度和错误对话框焦点；使用 Macrobenchmark/Perfetto 记录 cold start、screen render、列表滚动 jank、长正文内存；在可用设备矩阵上自动跑，不清理用户设备数据。

**测试：** JVM ViewModel/repository、Espresso/Compose 等现有 UI framework、隔离后端真实 staging 流程、网络断开/慢响应/401/403/429/503/重复点击/旋转/杀进程；AVD 与物理设备分开报告。**验收：** 关键流程无 ANR/crash、状态语义对齐 Web、性能不退化，物理设备/无障碍若无法自动达成须标明验证阻塞，不用 AVD 冒充真机证据。

### WP7 — 端到端集成与数据恢复测试（P0，H+A+B+C+E+F+G）

**文件：** 各仓隔离集成测试、contract fixtures；新建 `docs/implementation-reports/fast-release-e2e-<run-id>.md` 与 machine-readable `results.json`。按合约启动临时 compose/DB/假 provider，不连接生产。

端到端用例：crawler 抓取模拟文章→upsert/outbox→seq 接收/重复/乱序→stage queue→规则/LLM fake→analysis+embedding projection→keyword/semantic/hybrid query→Web/Android 页面显示→收藏/job mutation→worker crash 与 recovery→reconciliation 零未解释 gap。额外验证 413 拆分、provider circuit-open、预算耗尽、模型不可用、partial analysis、embedding 缺失、权限/弱网/超时。

**验收：** 所有 API contract fixtures 双向兼容；合成数据端到端成功率≥99.9% 且无丢事件/重复计费/越权；错误态准确；性能负载结果独立记录；任一组件失败时其他可读 API 降级且可自愈。禁止把 mock E2E 计入真实服务联调通过数。

### WP8 — 安全、依赖、迁移和资源（P0，H；跨仓）

复扫 SCA/SBOM/许可证/容器；所有 HIGH/CRITICAL CVE 有修复或明确不可达证据/风险接受者，不以扫描命令 exit 0 代替解释。对 SSRF、认证、管理 CRUD、日志脱敏、用户数据导出/删除、备份访问边界做回归。检查依赖 license 与离线构建。验证 SQLite migration 的前向、旧数据、锁、备份恢复和回滚；Docker 镜像 digest/构建可复现；记录 CPU/RAM/disk/FD/worker 上限。任何删除/retention 只生成 policy 和 dry-run，需独立审批后才可实施。

### WP9 — 新版本构建、灰度 gate、回滚和交付（lead+H，串行）

1. 生成版本 manifest：四仓 commit SHA、容器 digest、OpenAPI hash、迁移版本、依赖 SBOM、feature flag 默认值、测试集版本、数据 schema 兼容矩阵。
2. 干净 clone/worktree 从锁文件构建所有四仓和镜像；CI 从零跑 lint/type/test/unit/contract/security/build。环境变量只打印 allowlist 摘要。
3. 发布顺序：只读 preflight/备份验证→新代码在隔离 RC 启动→健康/worker/数据库迁移检查→synthetic canary→内部少量文章/用户→对照 legacy 指标→扩大比例。每个阶段有自动停机条件；默认只读客户端可先升级，写入/LLM 路由逐步开。
4. 功能开关分组：`OUTBOX_SEQ_V2`、`STAGE_QUEUE_MODE`、`LLM_ROUTE_<stage>`、`QUERY_EMBED_CACHE`、`RERANK_ENABLED`。默认值不得偷偷改变既有生产；兼容数据库迁移须 expand→dual-read/write where needed→verify→contract 后续版本。
5. 自动回滚条件：错误率、队列 oldest age、unexplained reconciliation gap、质量指标、每篇成本、P95、内存任一超过阈值或数据错误。回滚只关新路由/停止 claim、恢复旧版本兼容读取；不自动 destructive downgrade DB。runbook 明确顺序、负责人/命令、健康检查、证据位置和停止条件。
6. 最终报告包含：旧/新对照表，所有未达规范条款，真实成本账单对账状态，标注/gold状态，测试日志链接，生产是否发布，回滚演练结果和已知风险。明确区分 `RC_READY`、`SPEC_ACCEPTED`、`PRODUCTION_DEPLOYED` 三种结论。

## 合并与验收总门

每个工作包按：`characterization test → failing regression test → 最小实现 → 定向测试 → 独立 review → 全仓测试 → evidence artifact → merge`。合并顺序依 DAG，不跳过失败的必要测试。禁止只以 agent 摘要/截图/绿色摘要作证，保留命令、commit、exit code 和原始 machine-readable 结果。

新版本必须同时满足：

1. contract、schema、错误、时间/分页、幂等在 crawler/insight/Web/Android 一致；无旧客户端阻断。
2. 端到端数据闭环无未解释的丢失/重复；stage 重启可恢复，embedding 缺失可补偿，用户可读状态与服务端一致。
3. LLM 成本报告对账、route attribution 清楚；任何质量不达标的模型/规则仍 shadow 或禁用；没有账单权限则降本数字标为未验证。
4. SQL/HTTP/检索/端到端性能分别达到对应目标，报告冷/热和真实/模拟区别；旧 vs 新至少三次公平比较，关键业务质量没有统计显著退化。
5. Web、Android 隔离真实契约 P0 流程通过；设备/规范要求未测不冒充通过；security/SBOM 有可追踪结论。
6. 干净构建、备份恢复、flag rollback 和服务恢复至少演练一次；没有破坏性 schema downgrade。
7. 没有 P0/P1 未关闭缺陷；未达项具有 owner、影响、是否阻止发布、最小安全默认值和复测计划。

## 执行启动清单（按序，逐条勾选）

- [ ] lead 复制本计划到执行记录并创建 integration branch/worktree；记录四仓当前 HEAD/dirty 清单，不触碰原工作区。
- [ ] A/H 完成 WP0，发布 contract freeze、PDF 条款矩阵、旧/新基准 harness 和风险登记。
- [ ] lead 按表格分配每个 agent 的独占路径/测试/交付物；agent 在各自 worktree 使用小提交，绝不同时改共享文件。
- [ ] WP1/WP2/WP3/WP4/WP5/WP6 并行开发；任何接口变更先回 A 更新契约和通知消费者。
- [ ] 独立 reviewer 对每个 PR 做两阶段复核：代码/数据/安全；再运行定向测试与跨仓消费者检查。
- [ ] WP7 跨仓端到端和 20 并发 2h 性能/稳定性测试；出现证据丢失、状态不一致或不可复现先修复再继续。
- [ ] WP9 干净 RC 构建与 rollback dry-run；所有指标和 blocker 汇总，由 lead 生成最终 release decision matrix。
- [ ] 只交付 RC 和明确门禁结论；生产上线、真实 LLM 花费、质量规范签核分别遵守各自授权和证据流程。

## 主要风险与自动化降级策略

| 风险 | 自动降级/停止条件 |
|---|---|
| 规则/本地模型质量不过关 | 继续 legacy stage；保存 shadow 差异，不写正式字段 |
| LLM 供应商超时/429/熔断/预算不足 | 有界重试；暂存 queued/paused 和 retry-after；不能让失败变“空值成功” |
| embedding/rerank 变慢或失效 | 返回 keyword+可用语义候选，标注 fallback/coverage；不等模型阻塞读 API |
| outbox consumer 未 ready | 不开启 drain/切换旧调度；只保留 pending 并报警 |
| API schema 不兼容 | 阻止合并/发布；保留旧字段及 contract fixtures |
| SQLite 写争用上升 | 降低 writer/批次/worker，退回单写者安全配置；不丢请求 |
| 性能测试或数据集不合格 | `BLOCKED/NOT_MEASURED`，不伪造目标通过，不启用对应生产优化 |
| 新版性能改善但成本/质量恶化 | 自动禁用对应 route flag，保留其他已通过优化 |

---

## 计划自检记录

- 覆盖：crawler/outbox/SQLite、durable queue、LLM/抽取/cache/成本、search/embedding、Web、Android、跨服务集成、安全/依赖、发布/回滚/验收均有独立任务。
- 证据限制：所有 2027-01-01 报告/生产状态作为历史上下文，未声称为当前生产实测；执行前 WP0 必须刷新。
- 人工边界：软件工程任务尽可能由 agent+自动化端到端完成；真实双人标注、授权的付费模型/生产流量、生产发布或甲方签核缺少授权时为明确 blocker，不可由执行体臆造。
- 工作区保护：计划只新增本文件；不改变或清理已有 dirty/untracked 文件。
