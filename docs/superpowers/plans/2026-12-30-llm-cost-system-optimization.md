# LLM 成本与系统响应能力优化实施计划

> **面向执行 Agent：** 开始实施前先读取本文件、第 1 节所列仓库的 `AGENTS.md`，以及 `E:\news\HANDOFF.md`。按任务勾选状态推进。涉及跨仓库改动时，每个工作包结束后做独立只读审查和对应测试门禁。禁止清理、覆盖或提交现有工作区改动，除非用户另行授权。

**目标：** 在保持新闻采集、项目申报情报分析、搜索推荐和客户端行为正确的前提下，分阶段降低外部 LLM 调用量与费用、缩短延迟敏感链路、提高失败恢复和端到端可观测性，并完成技术规范要求的性能、质量、稳定性和客户端验收。

**架构：** 先建立可复现的数据、指标和契约基线，再将同步长链路改为持久化、幂等、可恢复的异步流水线。确定性规则和经过领域数据验证的本地模型优先承担稳定字段与高置信任务，LLM 仅处理低置信或确有语义价值的阶段；所有替换先离线评估，再 shadow、canary、灰度，最后按明确质量/成本/延迟门槛放量。

**技术栈：** Python 3.10+、FastAPI、SQLite、urllib、GNE、Playwright；`news-insight` 的 Python/FastAPI/SQLite/LLM 客户端；Vue 3/Vite；Android Kotlin/Compose；Docker Compose；pytest、ruff、mypy、前端测试与 Android lint/JVM 测试。

**依据：** `E:\news\HANDOFF.md`、`E:\news\AGENTS.md`、`E:\news-insight\AGENTS.md`、`E:\insight-web` 与 `E:\androidapp` 的项目说明，以及用户提供的《政策情报与项目申报智能助手软件测试技术规范书-20261120.pdf》。PDF 为扫描件，本文引用的验收数字需由验收负责人在实施 WP0 时再对照页面图像确认，不能仅依赖 OCR 文本。

## 全局约束

- 现有 `E:\news`、`E:\news-insight`、`E:\insight-web` 工作区存在用户变更；先保存只读状态清单，禁止 `git reset`、`git clean`、批量覆盖、擅自提交或推送。
- `sources.local.json`、`.env`、数据库、用户数据、密钥、Cookie、推送凭据、代理地址和备份不得回显、写入文档或提交。日志及测试报告必须脱敏。
- 生产变更前先只读巡检并使用 SQLite `Connection.backup()` 备份运行中的数据库。禁止直接复制活动 WAL 数据库文件作为可靠备份。
- 生产流量、生产数据库和真实用户数据不得作为压测/破坏性测试目标。性能数据、gold 标注集、故障注入均在隔离环境运行。
- 不以增加并发作为默认提速方式。历史交接记录指出上游模型在高并发下变慢和超时，历史线上并发值不得当作本次实时配置事实。
- 工作包按“实现 → 独立审查 → 定向测试 → 全量门禁 → 记录证据”执行。没有通过验收的优化不得进入下一流量阶段。
- 对模型或规则给出的结果保留 `engine`、`model_version`/`rule_version`、`prompt_version`、置信度、来源阶段和可追溯证据；严禁静默改变现有字段语义。
- 不将模型厂商、具体模型版本、硬件预算、准确率容忍区间或部署窗口写死为默认事实。缺少业务批准的阈值由 WP0 形成变更提案，批准后再冻结。

---

## 1. 仓库地图与交接起点

| 仓库/目录 | 核心职责 | 本计划涉及范围 |
|---|---|---|
| `E:\news` | 多站点采集、GNE 抽取、SQLite、新闻 API、scheduler、归档 | freshness、采集运行账本、增量事件契约、调度可靠性、API/数据库性能 |
| `E:\news-insight` | 分析流水线、LLM、分类/标签/相关性/价值分/要素抽取、搜索、jobs、SQLite | 成本计量、阶段恢复、缓存、抽取替换、模型路由、搜索与 DB |
| `E:\insight-web` | Web 前端、检索和 jobs 交互 | API 契约、加载/失败/重试/状态呈现、P0 自动化验收 |
| `E:\androidapp` | Android 客户端 | API 兼容、jobs 状态和弱网/超时交互、真机/模拟器验收 |
| `E:\newsdocker\v3` | 本机交接所述部署目录、Compose、镜像、数据与日志 | 只读核验当前栈；本计划不授权部署/覆盖该目录 |

### 1.1 审查时已知基线（均需现场复核）

- 交接文档记载 `news-insight` 普通非 `other` 单篇分析约 5 次逻辑 LLM 调用，`other` 约 2 次，失败重试会增加 HTTP 尝试。分类合并和 `other` 价值分 deterministic 短路已落地，清单已改为按需生成。这是现有降本成果，优化前需用当前代码确认仍成立。
- 交接记录称分类规则与 LLM 历史一致性不足、标签规则一致性不足，因此不能直接把关键词规则升级为主路径。历史样本评测不等同于人工金标准，需重新设计分层 gold 集。
- 交接记录称 `news-insight` jobs 由进程内 executor 执行、进程重启会将运行任务标记失败，阶段中断后无可靠断点续跑。需现场核验 `jobs.py` 及当前 DB migration 后实现恢复。
- 交接记录称语义查询每次重新计算 query embedding，并将匹配向量取到 Python 侧全量 cosine 计算。需确认当前数据规模和实现，再决定 SQLite 索引/预筛选或外部向量索引。
- 爬虫 scheduler 交接配置为每日 09:00/15:00，与规范所述平均 freshness ≤30 分钟不匹配。应通过采集增量调度或明确业务频率满足指标，不能仅改 cron 而忽略来源礼貌限速、容量和 LLM 下游背压。
- 交接记录当前样本约 475 篇，不能直接满足规范中的至少 500 篇质量评测样本和至少 5,000 条性能数据。需新建隔离、可复现测试数据集。
- Web 错误解析对 `{code,msg,data,meta}` 更友好，而后端错误体包含 `{error:{code,message,...}}`；前后端 job 完整交互不齐。需以现行 OpenAPI/响应实测做统一契约。
- 历史交接记录的测试数、镜像、生产容器、密钥和作业状态是 2026-12-30 时点信息，不保证当前有效。报告必须写核验时间和命令/证据位置。

### 1.2 首次执行的安全基线

执行 Agent 首先在四个 Git 仓库分别收集并保存以下只读证据至不提交的本地工作记录，输出中不得包含敏感值：

1. 当前绝对路径、分支、HEAD、`git status --short`、是否有 merge/rebase/cherry-pick 状态。
2. `AGENTS.md`、`README.md`、测试入口、依赖锁文件、Compose/部署说明的路径清单。
3. 当前测试命令和结果。只报告实际运行成功的测试，不沿用历史交接的通过数量。
4. `news-insight` 运行配置的键名和脱敏后的来源（默认值、compose、环境变量覆盖），不得打印值。确认实际分析/LLM 并发、超时、重试、批大小和模型路由。
5. 当前 API 版本、容器/进程身份、数据库 schema 版本、jobs 状态计数和最近采集时间；查询只读，敏感用户内容不导出。
6. 检查可用空间、CPU/RAM/SQLite journal mode、容器健康和本地依赖版本。不得为了“确认”而重启容器或改配置。

完成后建《规范追踪矩阵》，每条规范映射到实现位置、测试、证据文件、负责人、门槛和结果状态（未测/通过/失败/不适用）。PDF 数字由人对照扫描页确认并在矩阵记录页码。

## 2. 目标系统与关键契约

### 2.1 推荐处理链路

```text
采集器定时/事件触发
  → crawler run_id + article_id + content_hash + source/version
  → 可靠 outbox 或可重放的增量查询
  → insight ingest 幂等去重
  → 阶段 DAG（normalize → classify → relevance → tags → extraction → value → embedding）
  → 规则/缓存/本地模型高置信短路
  → 低置信或需生成的阶段才调用 LLM
  → 结果按阶段事务落库并记录成本/耗时/引擎/置信度
  → API jobs/status、Web/Android 查询与展示
```

当前具体阶段顺序、字段和 API 以代码为准。WP3 先将该图映射到真实实现，不应一开始重构全系统。

### 2.2 跨服务幂等键与事件

设计并在 WP3 定稿以下逻辑字段。应采用现有 API 兼容方式承载，先新增兼容字段，禁止直接破坏旧客户端：

- `run_id`: 一次 crawler 采集运行的稳定 ID。
- `article_id`: crawler 数据库内稳定 ID；需标明 source namespace，避免跨库冲突。
- `content_hash`: 标准化后标题/正文/来源等输入的 SHA-256 或等价内容指纹，明确算法版本。
- `analysis_version`: 分析 pipeline 版本，包括 rubric/prompt/schema/模型路由版本组合。
- `stage_key`: `(article namespace, article_id, content_hash, stage_name, stage_version)` 唯一键。
- `job_id`: 外部 API 可见作业标识，与内部 run/stage 状态关联。
- `trace_id`: 请求跨服务追踪 ID，不含用户私密信息。

重放相同事件必须返回既有结果或继续缺失阶段，不得重复扣费或创建重复清单、向量、评分。

## 3. 指标定义与全局验收门

所有指标按 source、阶段、引擎、模型版本、客户端/API 路由分组，同时报 count、均值、P50、P95、P99、错误率。统计时间窗和样本数必须随报表给出。

| 维度 | 规范或目标基线 | 验收口径 |
|---|---|---|
| 数据规模 | 性能验证不少于 5,000 条 | 在隔离 DB 使用固定生成器或脱敏样本，记录生成 seed、schema、索引和机器规格 |
| 质量样本 | 不少于 500 篇，覆盖不少于 50 个来源，每层不少于 10 篇 | 分层抽样、人工标注、双人复核/仲裁、盲测与数据集版本可追溯 |
| 清洗准确率 | ≥95% | 标注 HTML 噪声/正文、保留/去除要素，给出混淆矩阵与置信区间 |
| 要素抽取准确率 | ≥90% | 按字段分别报告 precision/recall/F1/exact match；同时报告字段覆盖率和空值率，不允许只报微平均掩盖弱字段 |
| 标注/分类准确率 | ≥90% | 与 PDF 的指标定义核对后按类别给宏/微指标和置信区间 |
| 抽取响应 | 队列单条平均 ≤5 秒 | 区分排队、执行、LLM/本地推理、落库耗时；说明冷/热状态与超时样本 |
| DB 列表 | P95 ≤200ms | 至少 5,000 条，分别测默认列表、过滤、排序、分页 |
| DB 详情 | P95 ≤100ms | 单 ID 详情，不将网络/客户端耗时混入 DB-only 指标 |
| 过滤排序 | P95 ≤500ms | 使用规范筛选组合和数据量；索引变更前后执行 `EXPLAIN QUERY PLAN` |
| 全文检索 | P95 ≤300ms | 固定 query corpus、结果数量与并发；报告冷/热缓存 |
| 批量写入 | 10 条 ≤2 秒 | 包含事务与索引维护，统计错误和重试 |
| 第 10 页 | P95 ≤500ms | 样本不少于 5,000 条，明确 order/filter/page_size |
| API 并发 | 20 并发满足 PDF 的各接口响应指标 | 采用隔离环境、固定时长和请求混合，错误率/资源占用同时报告 |
| 混合稳定性 | 20 并发持续 2 小时 | 记录 CPU/RAM/FD/连接/队列深度/SQLite busy/错误/延迟趋势，要求无持续退化和数据错乱 |
| 前端自动化 | P0 ≥80 条；核心模块覆盖 ≥90% | 测试清单映射到核心用户流程，不把测试数量当作唯一质量证明 |
| 费用 | 新基线后逐阶段下降 | 计真实请求 attempts、prompt/completion tokens、cache hit、重试、失败调用和本地推理资源；报告每篇费用/成本估算和成功率 |
| Freshness | 目标平均 ≤30 分钟（交接中引用） | 从发布时间或源可见时间到 API 可查/分析完成分开量；定义来源不可用和夜间窗口处理规则 |

所有 PDF 数值在 WP0 校对前标记为“待原页复核”。除规范明确数字外，任何质量不退化幅度、错误率、费用降幅、可用性目标均由业务在基线评估后批准，写入追踪矩阵后生效。

## 4. 执行工作包

### WP0：保护工作区、核验现状、规范矩阵

**优先级：** P0。**依赖：** 无。**交付：** 运行基线包、规范追踪矩阵、变更风险清单。**修改代码：** 否。

#### 步骤

- [x] 在 `E:\news`、`E:\news-insight`、`E:\insight-web`、`E:\androidapp` 分别执行只读 Git 状态采集。不得暂存或修改用户已有文件。（2026-12-30 完成，见 `docs/implementation-reports/wp0-baseline-report.md` §1；原始清单 `.local/wp0/git-status.txt`）
- [x] 阅读各仓库 `AGENTS.md` 和本地运行/测试文档，列出有效命令及环境依赖。（见基线报告 §2–3）
- [x] 在生产环境仅做只读检查：服务身份/版本、健康、环境变量键名、最近采集时间、作业状态、数据库规模/表/索引、容器日志错误计数。所有环境值、请求头和文章正文均遮蔽。（见基线报告 §4；未重启/未改配置）
- [x] 确认 PDF 页码和指标原文。每条需求至少记录“PDF 页码 + 规范原句/准确摘要 + 工程验收映射”。（PDF 共 14 页，含文本层；第 4/7/8/9/10 页已渲染图像目视核对；矩阵见 `docs/implementation-reports/wp0-spec-traceability-matrix.md`）
- [x] 运行当前可安全运行的离线测试和静态检查，区分环境失败、已有失败、代码失败。（news 536 tests+smoke、ruff/mypy 70 文件；insight 530 passed、ruff/mypy 33 文件；web 293 passed；Android JVM+lintRelease BUILD SUCCESSFUL；均 exit 0）
- [x] 建立测试环境/数据授权边界，写明测试库位置、保留策略、脱敏方式、流量不得触达生产的验证办法。（见基线报告 §6）
- [x] 计算当前逻辑调用数和实际 HTTP attempts。按阶段统计，不用单一“每篇调用数”替代 tokens/失败重试成本。（逻辑 1,817 次/475 篇；HTTP attempts 推算 ≥1,864、最坏 ≤4,687；实际 attempts/tokens 因无 attempt/usage 记录不可核实，列 WP2 补口，见 §5）
- [x] 输出优化优先级评分：成本贡献 × 质量风险 × 延迟收益 × 实施复杂度。没有证据的项标注待测。（见基线报告 §7）

**验收：** 四仓库状态已记录且无状态变化；PDF 指标逐项可追溯；配置核验不含 secret；当前测试基线可复跑；未声称未经在线验证的状态。

### WP1：隔离测试数据、500 篇金标准与可复现基准

**优先级：** P0。**依赖：** WP0。**主仓库：** `E:\news-insight`；必要时生成器可放 `E:\news\tests` 或单独 `tools/`。**交付：** versioned manifest、数据生成/导入脚本、gold label schema、基准报告。

#### 数据与标注设计

- [ ] 建立 `fixtures/eval/`（若项目现有结构更适合则沿用）存放 schema、抽样 manifest 模板和不含生产密钥的数据说明。真实文章若不能公开入库，仅保存稳定 ID/hash 和受控本地位置映射，严禁提交正文。
- [ ] 构造性能数据生成器，至少生成 5,000 条，覆盖长短正文、中文标点、HTML 噪声、重复内容、缺失字段、多来源和时区。seed 固定、可重复、不会连接外网。
- [ ] 从至少 50 个来源分层抽取至少 500 篇质量样本，类别/来源/长短/HTML/正文质量分层；每层不少于 10 条。去标识后授权保存。
- [ ] 定义字段级标注 schema：清洗正文、类别、行业、标签、相关性、价值档位、每种抽取字段的标准化值/原文 span/空值原因。区分“原文没有”“解析失败”“不适用”。
- [ ] 两名标注者独立标注；冲突由第三方仲裁。保留原始两份、仲裁结果和一致性统计，模型输出在盲评前不可见。
- [ ] 建立 train/dev/test 按文章 hash 和来源分组切分，防止同源模板泄漏；拟合/调阈值仅用 train/dev，最终指标只在冻结 test 报告。
- [ ] 为每项指标实现脚本，输出 per-field/per-class precision、recall、F1、exact match、空值率、覆盖率、混淆矩阵、bootstrap 95% CI。
- [ ] 建立性能基准命令，固定 warmup、并发、数据量、请求分布和机器信息，输出 JSON/Markdown 两份结果。

#### 建议文件

- `E:\news-insight\tools\build_eval_manifest.py`
- `E:\news-insight\tools\generate_perf_dataset.py`
- `E:\news-insight\tools\score_quality_eval.py`
- `E:\news-insight\tools\benchmark_api.py`
- `E:\news-insight\fixtures\eval\README.md`、`schema.json`、`manifest.example.jsonl`
- `E:\news-insight\tests\tools\test_eval_dataset.py`（路径按仓库现行测试约定调整）

**验收：** 5,000+ 性能行可确定性重建；500+ gold 样本、50+ 来源和每层 10+ 均可程序校验；测试切分防泄漏；数据没有 secrets；指标脚本能在人工小样例上得到预期值。

### WP2：分析成本与延迟计量、预算保护和脱敏可观测性

**优先级：** P0。**依赖：** WP0。**主仓库：** `E:\news-insight`。**交付：** stage telemetry、费用估算、budget guard、LLM 全局开关、仪表盘/报告。

#### 文件审查入口

- `app/pipeline.py`：每阶段入口/退出、stage skip、stage result。
- `app/llm*.py` 或实际 LLM 客户端模块：每次物理 HTTP attempt、重试、超时、token usage、provider/model。
- `app/settings.py`：受控配置和安全默认值。
- `app/jobs.py`：job/run 关联和队列指标。
- 现有 DB migration/schema 和 API health/stats 路由。

#### 步骤

- [ ] 为每个 stage 定义统一事件：`trace_id/job_id/article_id(stage keyed pseudonym)/stage/engine/model_version/prompt_version/attempt/duration_ms/status/input_chars/input_tokens/output_tokens/cache_hit/fallback_reason`。不记录 prompt、正文、API key 或 Cookie。
- [ ] 区分逻辑阶段数与物理 provider attempt 数；retry 产生的新请求逐次记 attempt。成功、timeout、429、5xx、解析失败、预算拒绝和本地推理分别计数。
- [ ] 优先使用 provider 返回 token usage；缺失时将字符估算标明 `estimated=true`，不可冒充账单 token。配置价格表以版本化环境配置/本地文件提供，不把商业单价写死在业务函数里。
- [ ] 增加可切换的 LLM kill switch。关闭后每阶段按已有规则/缓存/本地模型/显式 `degraded` 路径处理；对必须 LLM 的能力应明确返回可理解降级状态，不得伪造成功。
- [ ] 实现预算阈值与熔断：全局/每日/单 job soft limit、hard limit、provider error-rate/circuit breaker、有限重试和 jitter。hard limit 应阻止新请求并保留可恢复队列状态。
- [ ] 结构化日志统一脱敏；记录异常类别和 request ID，不记录 prompt/文章原文/敏感头。写测试验证 key/token/正文不会出现于日志、API 错误或指标 label。
- [ ] `health`/`stats` 至少暴露阶段耗时分位数、attempts、token、fallback、队列长度/最老等待、cache hit、provider 状态。避免高基数 article_id 进入 metrics label。
- [ ] 增加小型成本报表 CLI，能按日期/job/stage/engine/model 分组输出总额和 per-success-item 成本，并标注数据缺失及估算比例。

**验收：** 模拟 provider 返回不同 token、timeout、429、无 usage；阶段账与物理请求账一致；关闭 LLM 后 provider mock 调用数为零；预算熔断不会丢 job；日志脱敏用测试覆盖；监控本身不会在失败时阻断业务。

### WP3：crawler→insight 增量、freshness、幂等事件与补偿

**优先级：** P0。**依赖：** WP0、WP2 定义的 trace 字段可并行，但实施需 WP3 先定契约。**仓库：** `E:\news`、`E:\news-insight`。**交付：** run ledger、增量处理协议、reconciliation job、freshness 报表。

#### crawler 侧审查入口

- `scheduler.py`：schedule、misfire、重叠运行、触发分析。
- `news_crawler.py`：`run_source`、`save_article`、article ID/hash 语义。
- `news_api/jobs.py` 与 `news_api/db.py`：crawl job 持久状态、分页查询与更新时间。
- `docker/entrypoint.sh`、Compose：运行方式和环境变量来源。

#### insight 侧审查入口

- API article ingest、`app/jobs.py`、`app/db.py`、pipeline 已分析判断逻辑。

#### 步骤

- [ ] 明确“freshness 起点”和“已可用终点”：建议分别记录源发布时间/首次发现、crawler 完成入库、insight ingest、各核心分析阶段完成、Web/Android API 可查。报告用端到端和分段时延。
- [ ] 设计 crawler run ledger：run_id、计划/开始/结束、source 结果、条目数、新增/更新/重复/失败、截止时间、状态和 error category。不得将原文放入 ledger。
- [ ] 设计可重放增量游标。优先采用稳定 `article_id + updated_at`/content hash 查询或 outbox 表。分页需要稳定排序和重叠窗口，避免 timestamp 同值漏项。
- [ ] 加入 outbox 或事务后扫描补偿方案，明确 crawler 入库成功但事件发布失败时如何修复。若没有消息 broker，先用 SQLite outbox + 定时 drain；不为了“架构完整”引入未批准的外部服务。
- [ ] insight ingest 采用幂等 stage key；相同 hash 跳过已完成阶段，不同 hash 仅重跑受输入影响阶段，保证用户数据/历史版本保留策略明确。
- [ ] 提供 reconciliation 命令，按时间窗找 crawler 有而 insight 缺的记录、hash 不一致、长期 queued/stale job，并输出 dry-run 修复计划。
- [ ] scheduler 增加 misfire 补跑、重叠锁、退避和来源级限速；调度频率满足 PDF freshness 目标，同时压测 crawler 与分析 backpressure。不能用固定 30 分钟 schedule 直接宣称满足平均 30 分钟。
- [ ] Web/Android 返回统一 freshness 元数据或提供清晰的更新时间字段，不暴露内部敏感日志。

**验收：** 注入发布中断后 reconciliation 可找回；重复事件不会重复分析/扣费；文章改动只触发依赖阶段；schedule miss 可恢复；freshness 按定义计算且在隔离模拟负载中达标。

### WP4：可恢复的阶段队列、lease 和有限重试

**优先级：** P0。**依赖：** WP3 stage key 和状态契约。**主仓库：** `E:\news-insight`。**交付：** 持久化 stage queue、worker lease、恢复/reaper、job 兼容 API。

#### 推荐数据状态

沿用现有 schema/migration 方式新增表或扩表，不直接破坏现行 clients：

- `analysis_runs`: job/run 来源、参数摘要、状态、created/started/finished、heartbeat、错误类别、版本。
- `analysis_stage_runs`: stage key 唯一约束、状态（queued/running/succeeded/retryable/failed/skipped）、attempt、lease owner/until、started/finished、result reference、engine/version、耗时、fallback。
- `analysis_outbox`（如果 WP3 选择同库 outbox）：事件 id、payload schema version、状态、attempt、next_attempt_at、last_error_code。

禁止存储原始 prompts 或 secret。结果可使用现有业务表关联。

#### 步骤

- [ ] 增加迁移和迁移前后 schema/version 测试。迁移需可在备份 DB 副本上重复验证，若 SQLite 不支持安全逆向迁移则提供明确向前兼容和镜像回滚方案。
- [ ] Worker claim 使用事务完成 queued→running 和 lease 写入，避免多 worker 重复运行；SQLite 下使用短事务，不在事务中等待网络请求。
- [ ] heartbeat 续租；超过 lease 的 stage 由 reaper 置回 retryable/queued，保持原 stage key 和已有成功阶段。
- [ ] 错误按可重试/不可重试分类。429/暂时网络错误有指数退避 + jitter + 最大 attempts；schema invalid/输入不合法不无限重试；预算熔断不消耗 provider retry quota。
- [ ] 先实现 stage 粒度重试；失败文章可恢复到第一个未成功 stage。成功 stage 输入 hash/version 一致则复用。
- [ ] jobs API 保持现有状态字段，增加兼容的 stage progress、attempt summary、retry-after/partial/degraded 详情。错误体遵守统一 envelope，不输出内部异常堆栈。
- [ ] shutdown 时停止领取新任务、在期限内完成/释放 lease、写 heartbeat；异常 kill 后由 reaper 恢复。
- [ ] 并发限制分为 analyze worker、per-provider concurrency、per-model concurrency 和 per-source fetch。通过配置校验保证非正数/异常值被拒绝或安全回退。

**验收：** 在隔离环境强制 kill worker、断网、provider 429、SQLite busy；重启后仅未完成阶段续跑；无重复结果或额外重复 provider 调用；积压可观测；旧 Web/Android 仍能轮询原 job API。

### WP5：离线抽取替代方案 benchmark 与确定性字段扩展

**优先级：** P1。**依赖：** WP1 gold set、WP2 指标、WP4 stage 可路由。**主仓库：** `E:\news-insight`，爬虫字段则 `E:\news`。**交付：** 候选 benchmark、字段路由器、shadow 结果、可回滚开关。

#### 方案对比必须覆盖

1. 正则/词典/日期和金额标准化：日期、截止时间、金额/单位、文号、机构、联系人/电话/邮箱等边界较清楚字段。
2. PaddleNLP UIE（中文信息抽取/可微调）：模型、许可证、模型文件来源和离线分发、CPU/GPU 内存、吞吐/单条时延、schema 适配和导出维护需实测。
3. GLiNER/GLiNER2（多语言/零样本实体 schema）：中文表现、tokenizer/chunker、span 对齐、CPU 吞吐与模型许可证需实测。
4. 轻量中文 encoder/token classification 或蒸馏模型：仅在标注量、训练/维护能力和跨来源泛化有证据后评估。
5. 继续用 LLM 的复杂语义字段作为对照组。第三方模型不得在没有离线包和 license 审查时引入生产。

#### 实施步骤

- [ ] 把 `extraction.py` 中现有规则拆成字段级 extractor，统一返回 `{value, normalized_value, evidence_span, confidence, engine, version, warnings}` 的内部结构，并兼容当前外部 API schema。
- [ ] 建立候选模型适配器接口（如 `extract_fields(text, schema, context) -> ExtractionResult`），模型初始化懒加载且进程复用；禁止每条文章重复加载模型。
- [ ] 基准 CPU-only 冷启动、热推理、并发吞吐、RSS/峰值内存、模型磁盘占用、长文分块、中文 span 回映射、空/畸形输入和批量效果。
- [ ] 在冻结 test split 上按字段报告质量、覆盖、超时、单位/日期归一正确率及 p50/p95。与 LLM 和现有 rules 对比；禁止仅凭 demo 样例决定。
- [ ] 对可确定字段先强化规则：金额含中文单位、区间、多个金额、上限/比例；日期的“工作日/自然日/长期有效”；联系人和电话上下文区分；文号模式。每项新增规则配正负样例和多来源回归。
- [ ] 引入分字段路由：确定性高置信→直接写；本地模型达到按字段批准阈值→写；否则调用 LLM 或标记 review。阈值从 dev 校准，冻结 test 验收。
- [ ] Shadow 阶段只记录模型输出摘要/得分和 span 供离线比较，不影响用户响应和 DB 正式字段。脱敏并限制保存期。
- [ ] Canary 按低风险字段/少量流量开启，增加 `EXTRACTION_ENGINE_MODE=legacy|shadow|hybrid` 一类配置；精确命名沿用项目设置模式。
- [ ] 镜像包含已审查模型文件或可验证离线挂载；生产启动不得临时联网下载模型；给出模型 hash、license 和 rollback 参数。

**验收：** 字段级质量达到规范门槛；任何字段未达门槛时仍路由到旧高质量方案；抽取队列平均 ≤5 秒并报告 P95；模型缺失/加载失败不会让整条分析失效；内存/CPU在目标部署机可承载；license 明确。

### WP6：分类、相关性、标签、价值分分阶段去 LLM

**优先级：** P1。**依赖：** WP1、WP2、WP4。**主仓库：** `E:\news-insight`。**交付：** 每阶段独立模型/规则策略、离线报告、影子比较、阶段开关。

#### 逐阶段策略

- **分类/行业：** 现有关键词规则历史指标不足以直接替代。先训练/评估轻量中文分类器或 UIE 分类头；低置信回退 LLM。优先使用确定性来源映射、标题模式与文章结构作为高置信特征，避免把某个站点模板错误推广到全域。
- **相关性：** 历史交接显示 rules 与旧 LLM 有一定相关但会影响推荐顺序。先用 gold set 评排序相关性（NDCG/MRR/Kendall/Spearman，依规范确认），保持推荐旧路径直到排序门槛通过。
- **标签：** 规则可做候选生成，不可直接覆盖主标签。先评候选召回，再让轻量模型/现有 LLM 判定；标签本体、同义词、来源标签和版本需稳定。
- **价值分：** 保留已上线 rubric 作为 baseline。`other` deterministic 短路保持；非 `other` 先测试特征模型/校准后的回归/ordinal classifier，以人工盲评为唯一准入依据。新近 7 天等当前数据不能用来宣称历史盲评性能。
- **清单生成：** 保持显式用户/管理员按需生成；禁止恢复自动生成全量清单，除非业务另行审批和成本证明。

#### 步骤

- [ ] 每阶段写单独 offline evaluator 和误差切片，记录 LLM baseline 的版本、温度/参数与数据快照。
- [ ] 用 train/dev 训练/调阈值，用冻结 test 做一次最终对照。按类别、来源、文本长度、发布日期、HTML 质量、行业分别切片。
- [ ] 每个候选先 shadow，计算一致性、覆盖、低置信路由率、LLM 节省比例、tokens、延迟和人工 review 率。
- [ ] 引入 stage-level engine routing，不要用一个全局规则开关同时替换全部能力。存储实际 engine/version/confidence/fallback reason。
- [ ] Canary 观察至少一个业务周期（周期由来源更新频率和用户行为确定），在无回归后逐步放大。定义自动回滚触发条件，如准确率下界不达标、错误率升高或 freshness 超时。
- [ ] 检查重分析时历史结果的覆盖语义：版本化保留/新版本替换/客户端读最新的行为必须有测试。

**验收：** 每一阶段单独达到规范精度且业务批准的质量非劣门槛；报告 LLM calls/tokens 减少和端到端时延收益；不达标阶段继续使用旧路线；支持按阶段即时回滚。

### WP7：阶段缓存、内容去重、输入裁剪与 embedding 复用

**优先级：** P1。**依赖：** WP3/4 stage key。**主仓库：** `E:\news-insight`。**交付：** 安全版本化 cache、prompt payload 预算器、embeddings 复用。

#### 步骤

- [ ] 基于 `(content_hash, stage_name, stage_version, schema_version, prompt_version, model_version, config_hash)` 建立阶段缓存键。任何重要输入/提示/模型/规则版本变化必须自然 cache miss。
- [ ] 缓存优先落持久 DB，与结果写入保持事务/幂等。明确 TTL、容量上限、淘汰、隐私删除、按文章撤销策略。不得把用户个性化结果跨用户共享，除非结果明确为纯文章级。
- [ ] LLM cache 只存经过 schema 校验的结果及 engine metadata，不存 secret；决定是否存完整原文证据需隐私审查，默认不存 prompt。
- [ ] 规范化 HTML、去导航/重复 footer、保留有用正文段落和标题；按阶段定义最大输入 token/字符预算。不得盲目截断关键信息，长文使用可回溯分段并合并证据。
- [ ] 对重复文章做 hash/近重复候选检测。严格 hash 可直接复用纯内容阶段；相似 hash 仅提示，不自动合并用户可见的不同公告。
- [ ] query embedding 按模型/预处理版本和 query hash 做短 TTL 缓存；文章 embedding 在 content hash/version 改变时重算，不重复生成。
- [ ] 比较 provider token 实际 usage、cache hit、输出质量、数据库空间和 cache hit latency。

**验收：** 同输入相同版本命中缓存且 provider mock 调用为零；修改 prompt/model/schema/content 失效；缓存损坏/满时回退正常执行；清理文章可按策略清缓存；重复并发请求只产生一次计算。

### WP8：数据库、搜索与 API 热路径性能

**优先级：** P1。**依赖：** WP1、WP3。**仓库：** `E:\news`、`E:\news-insight`。**交付：** SQL/索引变更、搜索实现、benchmark 对比。

#### 步骤

- [ ] 对 articles、jobs、stage runs、scores、embeddings、user scoped filters 的高频查询逐项运行 `EXPLAIN QUERY PLAN`，记录扫描/临时排序和现有索引命中。
- [ ] 建立固定 5,000+ 数据量下的列表/详情/过滤排序/全文检索/10 条写入/第 10 页基准。分页排序必须有稳定 tie-breaker，避免翻页重复或漏行。
- [ ] 根据查询证据添加复合/部分索引，评估写放大、库大小、migration 时间和旧 SQLite 版本兼容；禁止无查询证据堆索引。
- [ ] 检查 N+1、重复 count、重复 JSON 解码、详情正文误入列表、未限制 page_size、深 offset。对深分页评估 keyset pagination 并保持旧 API 兼容。
- [ ] 语义检索先比较当前 Python cosine 和 SQLite SQL/向量索引候选预筛；如果需要外部向量数据库，必须单列运维成本/备份/一致性/部署授权，不纳入默认方案。
- [ ] 关键词全文检索评估 SQLite FTS5、中文分词策略和 fallback；以中文 query gold set 测 precision/recall 与规范 latency，不能只以速度替代相关质量。
- [ ] 分析写入采用短事务和批处理。网络推理不在 DB 写事务中执行；设置 busy timeout/retry 但避免无限等待。

**验收：** 对应规范 P95 全部达标；结果正确性、权限隔离、排序、总数、分页一致；迁移在备份副本成功且可回滚到旧镜像/旧 DB 副本；benchmark 附执行计划前后对照。

### WP9：Web/Android API 契约、异步作业和错误体验

**优先级：** P1。**依赖：** WP4 API schema 定稿。**仓库：** `E:\insight-web`、`E:\androidapp`、后端。**交付：** 契约测试、job 状态 UX、错误/弱网测试。

#### API 统一

- [ ] 从 FastAPI OpenAPI 和真实响应定义 schema：成功 envelope、分页 meta、错误 envelope、401/403/404/409/422/429/5xx、job 状态和部分失败。
- [ ] 统一错误 parse，支持当前 `{error:{code,message,details}}`，并在兼容必要时解析旧 `{code,msg,data,meta}`。不要因 parse 失败吞掉 status code/message。
- [ ] 对异步操作明示 queued/running/stage progress/succeeded/partial/failed/cancelled（若后端支持）；客户端不得把 HTTP 202 显示成任务完成。
- [ ] 定义 poll interval、退避、停止条件、应用后台/前台切换、超时、取消语义。轮询不能造成过量请求或重复提交。
- [ ] Search 统一候选截断和分页语义：total 是精确还是估计、cursor/page 是否一致、score/filter 顺序如何；跨 Web/Android 共用契约用例。

#### Web

- [ ] 盘点 API client、error handler、search/list/detail/checklist/job views 和现有 P0 tests。
- [ ] 增加 API contract tests 与 job 交互组件测试；测试网络超时、429、服务降级、空列表、重复点击、轮询卸载。
- [ ] 构建完整 P0 自动化清单达到至少 80 条，核心模块 coverage ≥90%（按规范原定义核对，不能用总行覆盖率替代核心模块映射）。
- [ ] 验证桌面/移动布局、屏幕阅读器可访问状态文案、token/key 不进入 local logs 或 URL。

#### Android

- [ ] 盘点 Retrofit/HTTP client、repository、ViewModel、Compose screens、现有 JVM tests、lint 和 build variants。
- [ ] 增加 job polling、生命周期恢复、弱网重试、错误解析和空/部分成功场景测试。
- [ ] 不把 API key/token 写入日志；处理 session 过期和重新登录时不重复提交有副作用请求。
- [ ] 在模拟器或真机验证核心链路和后台恢复；保存测试设备/OS/app build 证据，不需要或未获授权时不发布 APK。

**验收：** Web/Android 对同一 contract fixture 行为一致；job 状态真实准确；错误有可恢复操作；P0/coverage 达标；Android lint、JVM tests、Web tests/build 全通过；发布动作需独立授权。

### WP10：安全、隐私、资源与故障注入

**优先级：** P1。**依赖：** WP2-9。**交付：** 安全检查表、故障测试报告、数据保留策略。

- [ ] 检查 crawler SSRF/重定向/代理边界、API 认证授权、admin 操作、导出/归档访问权限、请求体/文件大小限制。
- [ ] 核对 article HTML sanitization、XSS、恶意 JSON/超长输入、模型输出校验和错误消息泄露。
- [ ] 以测试验证 key 不在 git diff、镜像层、测试 artifacts、客户端日志、浏览器 local storage 之外的非预期位置。
- [ ] 设定 stage event 和 shadow payload retention、权限、删除流程；按最小化原则保存。
- [ ] 注入 provider timeout/429/5xx、DNS 失败、断电/进程 kill、磁盘满、DB locked、损坏 cache、慢来源、Playwright 卡死。
- [ ] 验证 scheduler 与手工 job 重叠时不会重复采集/分析；检查线程/浏览器 close、executor shutdown、文件句柄和连接释放。
- [ ] 进行依赖/license/SBOM 审查，特别是本地模型、分词器、模型权重和商用部署约束。

**验收：** 故障符合规定重试/降级/恢复；无数据损坏、无限 retry、泄密或跨用户数据泄露；模型依赖具有明确许可和来源校验。

### WP11：完整验收、灰度、发布和回滚演练

**优先级：** P0 最终门。**依赖：** WP0-WP10 所有适用任务通过。**交付：** 签核报告、部署包/镜像清单、回滚记录。

#### 发布前门禁

- [ ] 复核所有未提交修改归属；新改动只包含本计划所需，敏感/临时文件未进入 diff。
- [ ] 执行 crawler 全量测试、ruff/mypy、Docker build/离线 smoke；insight 全量 pytest/ruff/mypy；Web tests/build/coverage；Android JVM tests/lint/build。记录精确命令、版本、结果。
- [ ] 运行 500+ gold 质量验收和 5,000+ 数据性能/20 并发验收；运行 2 小时 20 并发混合稳定性测试。隔离环境隔绝生产地址并验证。
- [ ] 逐条关闭规范追踪矩阵：清洗≥95%、抽取≥90%、标注≥90%、抽取平均≤5s、DB/API P95、批写、第10页、前端 P0/覆盖等。
- [ ] 计算每阶段 LLM attempts/tokens/费用估算/缓存命中/本地资源成本；说明基线、测量窗口、样本量、减少比例和质量变化。
- [ ] 建立灰度方案：单阶段开关、比例、样本数、观察时间、停止阈值、值班负责人、日志/仪表盘链接。实际上线时间需要负责人批准。
- [ ] 备份数据库（SQLite backup API）、配置和旧镜像；校验备份可打开并核对表/行数摘要。secret 备份不进入报告。
- [ ] 演练代码镜像回滚和数据兼容回滚；如果 schema 无法逆向回滚，明确 forward-fix 路线和不可恢复风险。

#### 线上灰度门

- [ ] 先只部署兼容代码/观察指标，不先切换所有 engine。
- [ ] 按低风险阶段/小流量开启；确认质量、fallback、provider cost、queue age、freshness、API P95 和客户端错误均在批准阈值内。
- [ ] 每扩大一档流量都重新留证；触发阈值时自动/人工立即切回旧 stage engine 并暂停新模型路由。
- [ ] 完成一个来源刷新周期和一个用户关键路径验收后签核；线上结果不可用本地单元测试替代。

**最终验收报告必须包含：** 版本和 commit（仅记录，不代表授权提交）、部署环境、基线/优化对比、规范矩阵、测试命令与原始摘要、质量指标及置信区间、性能分位数、LLM calls/tokens/费用变化、降级/错误、灰度时间和回滚演练、未达项/风险/责任人。所有敏感数据脱敏。

## 5. 依赖关系与建议交接顺序

```text
WP0 → WP1 ───────────────┐
  ├→ WP2 → WP3 → WP4 ────┼→ WP5 → WP6 → WP7 ─┐
  │       └→ WP8 ─────────┘                   ├→ WP10 → WP11
  └──────────────────────────────→ WP9 ───────┘
```

推荐按以下可独立验收的交付批次推进：

1. **批次 A（基线）：** WP0、WP1、WP2。没有质量/成本基线，不批准替换模型。
2. **批次 B（可靠性）：** WP3、WP4。先保障端到端增量、幂等和中断恢复。
3. **批次 C（降本）：** WP5 抽取试点 → WP6 分阶段模型路由 → WP7 缓存/输入优化。每一模块有单独开关和质量报告。
4. **批次 D（响应与客户端）：** WP8、WP9。前后端契约冻结后一起验收。
5. **批次 E（交付）：** WP10、WP11。仅通过完整门禁后申请生产灰度。

跨仓库工作不要由多个 Agent 同时编辑同一个文件或同一 DB migration。可并行的只读审查先发出文件所有权和接口约定；每个执行 Agent 领取单一 WP 或明确子任务，并交付改动文件、测试、风险和未解决问题。集成 Agent 负责合并前审查，不做未经授权的 git commit/push。

## 6. 回滚与停止条件

出现任一情况立即停止扩大流量，并切回最近稳定阶段策略：

- gold test 任一必需规范指标未达标，或业务质量门槛无审批记录。
- 新阶段导致错误率、fallback 率、队列最老等待、freshness 或 API P95 超过批准上限。
- 成本计量无法覆盖 retry/provider attempts，无法证明降本，或成本反增且无批准理由。
- 数据重复、丢失、跨用户泄露、结果无法追溯、状态卡死或缓存污染。
- 本地模型在目标机器超出资源预算、license 不清、镜像启动需要未批准联网下载。
- DB migration 不能在备份副本验证，或旧客户端/旧镜像无法安全读写。

**代码回滚：** 关闭该阶段 engine switch，恢复旧模型/规则路由；保留失败 stage 记录以供诊断，不删除用户数据。**数据回滚：** 只有在确认 schema/写入兼容和备份完整后执行；优先 forward fix，禁止直接覆盖运行中的生产 DB 文件。**调度回滚：** 恢复既有 schedule/限速，保持 crawler 和 insight job 幂等。

## 7. 每个 Agent 的任务交付模板

```text
WP / 子任务编号：
开始时仓库 HEAD 与工作区状态：
修改文件：
行为/契约变化：
新增或更新测试：
执行命令与实际结果：
质量/成本/延迟数据：
安全与数据迁移影响：
回滚开关/步骤：
未解决问题/需业务决策：
是否触碰生产：否/是（如是，附授权与影响说明）
```

工作完成时回写本文件的 checkbox 和证据索引，或在每个仓库新增对应 `docs/implementation-reports/<wp>.md`。不要把 tokens、prompt、原文、账号或密钥写入报告。

## 8. 明确不在本交接授权范围内的动作

- 直接更改生产 `.env`、scheduler 频率、模型路由、并发、数据库或容器。
- 清空/重建生产数据库、覆盖用户表、删除历史数据或移动备份。
- 提交、推送、创建 PR、发布 APK/镜像或对外发送文件。
- 自动采购/下载带许可风险的模型权重，或把私有数据上传到第三方标注/推理服务。
- 将未测的历史值写成当前现状，或把离线指标宣称为线上验收结果。

完成本计划需要的生产变更时，必须由项目负责人根据该工作包的证据另行批准，并遵守各仓库 `AGENTS.md` 的本机运维要求。

---

## 9. 实施证据索引（WP11 回写，2026-12-31 05:40 Asia/Shanghai）

> 说明：WP0 步骤已在原处勾选；WP1–WP11 的逐项交付、复核与未完成项以各仓库 `docs/implementation-reports/` 报告为准（计划允许的另一种回写方式）。未获授权/缺少人工数据的条目保持未完成，不得当作已验收。

| 工作包 | 实施状态 | 复核结论 | 主要证据（相对 `E:\news\docs\implementation-reports\`，另注明者除外） | 未完成/阻塞 |
|---|---|---|---|---|
| WP0 | 完成 | 基线/矩阵落盘 | `wp0-baseline-report.md`、`wp0-spec-traceability-matrix.md` | 无 |
| WP1 | 自动化完成 | WP1 修复复核 PASS | `wp1-review.md`、`wp1-review-addendum.md`、`E:\news-insight\fixtures\eval\README.md` | 真实 500+ 篇授权、双人盲标/仲裁、冻结 test |
| WP2 | 完成 | review PASS（两轮） | `wp2-review.md`、`wp2-review-addendum.md`、`E:\news-insight\docs\implementation-reports\wp2-implementation-report.md`、`wp2-fix-report.md` | 真实 token/费用、价格表、并发原子预算 |
| WP3 | 完成 | crawler+insight 复核 PASS + 跨服务 E2E | `wp3-contract-design.md`、`wp3-crawler-*.md`、`wp3-insight-*.md` | 30 分钟 freshness 业务决策、历史回填/outbox 轮转策略 |
| WP4 | 完成 | review PASS（修复后） | `wp4-queue-design.md`、`wp4-review*.md`、`E:\news-insight\docs\implementation-reports\wp4-*.md` | legacy 批处理未阶段化、默认 `STAGE_QUEUE_MODE=off` |
| WP5 | 自动化完成 | review PASS（修复后） | `wp5-review*.md`、`E:\news-insight\docs\implementation-reports\wp5-*.md` | 500 篇 gold、冻结 LLM 基线、本地模型 license/资源、阈值批准 |
| WP6 | 基础设施完成 | review PASS（修复后） | `wp6-review*.md`、`E:\news-insight\docs\implementation-reports\wp6-*.md` | 真实 gold/阈值/一个业务周期 canary/线上灰度 |
| WP7 | 完成 | 最终复核 PASS | `wp7-review*.md`、`E:\news-insight\docs\implementation-reports\wp7-*.md` | 真实 LLM/embedding 命中率与质量、灰度验证 |
| WP8 | 完成 | news/insight 均复核 PASS | `wp8-db-search-audit.md`、`wp8-news-*.md`、`wp8-insight-*.md` | 正式 HTTP 20 并发/2 小时稳定性、磁盘写放大；FTS5 条件触发未引入 |
| WP9 | 完成（设备项阻塞） | 最终复核 PASS | `wp9-client-audit.md`、`wp9-implementation-report.md`、`wp9-fix-report.md`、`wp9-null-safety-fix.md`、`wp9-e2e-report.md`、`wp9-review*.md` | Android 真机/仪器/后台、G10 提交作业 UI、完整浏览器矩阵/读屏 |
| WP10 | 完成 | 最终复核 PASS | `wp10-audit.md`、`wp10-fix-report.md`、`wp10-review*.md` | news outbox/审计保留策略、模型权重强校验、真实外网/OS 故障注入 |
| WP11 | 离线门禁与汇总完成 | — | `wp11-final-acceptance-report.md`、本矩阵更新 | 500 gold/质量门槛、完整并发/稳定性、生产灰度/发布/回滚演练（均需另行授权） |

最终集成门禁（05:40 历史记录）：news 607 tests OK + smoke/api_smoke + ruff/mypy(81)；insight 872 passed + ruff/mypy(69) + yaml；Web 458 tests + typecheck/lint/build + E2E 97；Android testDebugUnitTest+lintRelease BUILD SUCCESSFUL；生产只读健康正常且未改动。

### 9.1 2026-12-31 后续授权与生产发布回写（15:15 Asia/Shanghai）

- 负责人确认：① 只采用单人参考标签，不要求双标/仲裁（业务 waiver）；② 授权生产灰度/发布/回滚演练；③ 价格表采用 DeepSeek V4.1 Flash 官方价。
- 生产 `E:\newsdocker\v3` 已发布 **1.2.0**（insight/crawler api+scheduler/web）：`news-v3-insight:1.2.0`、`news-v3-crawler:1.2.0`、`news-v3-web:1.2.0`；默认 legacy/queue off/outbox drain off/金额预算 0。
- 发布前 SQLite backup API 备份：`E:\newsdocker\backups\wp11-release-20261231-144949`（news 7,254 篇、insight 967 篇，integrity ok，表行数一致）；Compose/.env 备份；旧镜像保留。
- 隔离副本验证、生产发布、回滚演练（旧 1.0.0/1.1.0/1.1.0 → 恢复 1.2.0，无数据丢失）、15:00 `catch_up` 补跑与真实生产 LLM 成本遥测（截至 15:14:43：127 attempts，112 success/15 timeout，累计 1.027058 CNY，批次继续）详见 `wp11-production-rollout-report.md` 与 `wp11-final-acceptance-report.md` §6.6–§6.7。
- 价格表：`E:\newsdocker\v3\config\llm_pricing.deepseek-v4.1-flash.json`（官方 CNY 高峰静态价：缓存命中 0.04 / 未命中 2 / 输出 8 元每百万；空闲价 50% 未分时建模），只读挂载；金额预算仍关闭。
- 单人参考评估：133 篇 test 由负责人确认（AI 仅处理），作为 single-annotator waiver 用于诊断；WP5/WP6 对照仍显示 rules 候选显著弱于冻结 LLM（category 44.36% vs 75.19%，extraction rules-v2 6.22% vs 18.33%），保持 legacy、仅可 shadow；详见 `wp5-wp6-single-ref-eval-report.md`。
- 未完成/限制：全量 600 篇 baseline train+dev 未续跑、21 个 extract 超时保留、规范双人/仲裁未做（waiver 单人）、生产分析批次在报告截点时仍在运行、outbox 219 条 pending、rules/shadow/queue/金额预算未启用、未 commit/push。

