# LLM 成本与系统优化实施结果汇报（可核查版）

- 汇报生成时间：2026-12-31 15:22（Asia/Shanghai）；生产状态快照时间：2026-12-31 **15:18:52 +08:00**（15:21:52 复核状态未变；见 §6；后续运行状态以实时查询为准）。
- 对应计划：`E:/news/docs/superpowers/plans/2026-12-30-llm-cost-system-optimization.md`（WP0–WP11）。
- 汇报性质：把整个实施过程、交付物、实际执行结果、偏差和未完成项集中成一份供负责人核实的文档。**这不是独立规范签核报告**；原规范要求的双人独立盲标 + 仲裁未执行（负责人已 waiver 单人参考口径），各项“通过”均按其实际覆盖范围表述。
- 证据口径：除标明“文档/推断”外，数字来自本次实际命令输出、自动化测试、运行的 SQLite/容器/HTTP 响应或已落盘的复核报告；每节给出原始报告与证据路径。未回显密钥、正文或真实用户信息。
- 未 commit / 未 push；所有代码改动在当前四个仓库工作区中（仓库 HEAD 仍为 WP0 记录值），生产部署目录 `E:/newsdocker/v3` 也不在 Git 中。

## 1. 负责人核实摘要

| 事项 | 当前结果 | 核实要点 / 限制 |
|---|---|---|
| WP0–WP10 实现与独立复核 | **已完成**；各 WP 按“实现→独立审查→修复→复核”闭环，最终复核为 PASS（WP1/WP5/WP6 质量类结论受数据/授权限制） | 详见 §4；修复项、残余风险见各 WP 报告 |
| 最新离线门禁 | **全部通过（最新记录）**：insight 888 passed，news 607 tests OK（skipped=1），Web 458 tests，Android JVM 142 tests / lint 0 Error | 2026-12-31 最终验收报告 §6.5；详见 §5.1；生产发布前未再改业务代码，发布后未重跑全套离线门禁 |
| 规范性能/稳定性 | 隔离测试**表 5 全部达标、表 6 SPEC-18..23 按口径达标** | 5000 条合成数据；HTTP 用 8 worker/回环；LLM 队列用 fake LLM；详见 §5.2 的口径与单 worker/E2E 例外 |
| 客户端矩阵 | Web 462 用例 + Android xmsb AVD 验收通过；**无物理真机** | Web 全量 5 个时序失败已定向复跑/修复；原始全量日志丢失、摘要为重建；Android 早期误触 MuMu 已隔离作废并披露（§5.3） |
| 质量门槛（规范≥90% 等） | **未达到/无法正式宣称达标** | 只有负责人单人参考标签（133 篇，unfrozen 诊断，`acceptance_eligible=false`）；即使对照该参考，LLM baseline category 75.19%、industry 79.70%、extraction macro F1 18.33%、value_band 57.14%，rules 更低（§5.6） |
| 成本优化与价格 | WP2 遥测/保护设施上线；生产真实调用已计价（DeepSeek V4.1 Flash 官方 CNY 高峰静态价）；**未通过切换规则实现降本，缓存收益未量化** | 预算阈值/attempt 上限=0（仅遥测）；未启用 rules/shadow/queue/outbox drain；静态高峰价在空闲时段偏高最多 2 倍；实际生产批次因上游超时触发熔断暂停（§6） |
| 生产发布与回滚演练 | **完成**：`E:/newsdocker/v3` 四容器均为 1.2.0；备份/隔离副本/切换/回滚演练/恢复均实测通过 | 15:01:32 切回旧镜像、15:01:57 恢复 1.2.0；无数据丢失；旧栈容器未触碰；`.env` 未修改；旧镜像保留且 1.2.0 已归档 tar.gz（§6） |
| 当前生产分析批次 | **尚未完成，已被熔断安全暂停** | 15:10:38 启动的分析 job `1631e89d10a2430bbb2cc9b10f7bacbe` 于 15:18 左右变为 `queued`、`error_category=circuit_open`（`LLMCircuitOpen`），等待人工 `POST /v1/jobs/{id}/resume`；此前 analyzed 967→1,029，197 次 attempts（159 success / 37 timeout / 1 client_error 400），累计 1.58587 CNY（§6.4） |

**先看结论**：这轮工作交付的是“**可观测、可保护、可恢复、已安全发布并有回滚路径的系统能力 + 基准/评估/性能/客户端证据**”，不是“规则替代 LLM 已达标”或“已证明成本下降 x%”。任何把本轮表述为规范全项验收通过、规则可上线、双人 gold 已完成或生产批次已全部完成，均不属实。

## 2. 计划目标、基线与授权变化

### 2.1 优化前基线（WP0，实测）

- 计划与规范：实施计划含 WP0–WP11；规范 PDF 14 页经文本提取与关键页（4/7/8/9/10）目视核对，逐条映射见 `E:/news/docs/implementation-reports/wp0-spec-traceability-matrix.md`。
- 生产基线：`E:/newsdocker/v3` 使用 `news-v3-insight:1.1.0`、`news-v3-crawler:1.0.0`、`news-v3-web:1.1.0`；crawler `/v1/health` articles=6,269（当时快照），insight analyzed=475、users=3，库为 WAL。
- 成本基线：475 篇已分析文章按代码路径合计 **1,817 次逻辑 LLM 调用**（其他 186 篇×2 + 非其他 289 篇×5）；按失败阶段最多重试推算物理 attempts 约为 **≥1,864、≤4,687**；**真实 attempts/tokens/费用无法从旧库核实**，因为旧 `LLMClient` 不读 usage、不写 attempt、不落 token/耗时/费用，仅存最终 engine。
- 旧库表数口径：下文表数统一“排除 `sqlite_sequence` 等 SQLite 内部表”；按此口径基线业务表为 news 3 张、insight 18 张（WP0 报告中的 4/19 含内部表）。
- 初始离线门禁：news 536 tests OK、insight 530 passed、Web 293 tests、Android 142 tests（后续随 WP 增加至最终 607/888/458/142）。

### 2.2 授权与口径变化（按时间）

| 时间/事件 | 负责人决定 | 对交付的影响 |
|---|---|---|
| 初始只读阶段 | 不改生产、不提交、不推送、敏感信息不外泄；每阶段跑测试记录证据 | WP0–WP10 离线实现与独立复核；任何生产变更需另行批准 |
| 长测/客户端矩阵授权 | 允许隔离长测及 Web/Android 验证（Android 仅 xmsb AVD） | 产出性能/稳定性长测与客户端矩阵报告；早期误用 MuMu 设备事件被隔离披露 |
| 单参考标签授权 | 只采用单人参考标签（不要求双标/仲裁）；负责人确认 133 篇 `ai-codex` 文件是其本人标注、AI 仅处理/录入 | 以 `single_annotator` waiver 用于 WP5/WP6 诊断；不得标成规范双人/仲裁 human gold；工具保持 `acceptance_eligible=false` |
| 生产灰度/发布/回滚授权 | 批准生产 SQLite backup、镜像部署窗口、灰度观察与回滚演练 | 按 §6 执行；备份/回滚/恢复实测；默认安全开关，不擅启 rules/queue/预算 |
| 价格表更新（本会话后段） | “价格表采用 DeepSeek V4.1 Flash 的价格” | 官方 CNY 高峰价静态写入生产版本化价格文件并挂载；预算阈值仍 0；该文件不写入业务函数；分时计费未实现 |

### 2.3 仓库/工作区基线

- 四个仓库：`E:/news`（`feat/site-adapters` @ `ab3f4fdf`）、`E:/news-insight`（`feat/semantic-search` @ `2a4c55cf`）、`E:/insight-web`（`fix/nginx-api-key-passthrough` @ `397533e8`）、`E:/androidapp`（`main` @ `97fbf756`）。改动保留在各仓库工作区（未 commit/push）；WP0 记录了初始 dirty/untracked 状态，后续各 WP 只做增量并保留并行改动。
- 计划文档要求“每个 Agent 写交付模板、回写 checkbox 或报告”；本轮采用每 WP 落盘实施/修复/复核报告 + 最终验收报告 + 本汇报的方式。

## 3. 实施过程时间线（实际发生）

| 时间（Asia/Shanghai） | 事件 | 实际产出/结果 |
|---|---|---|
| 2026-12-30 21:42–22:05 | WP0 只读基线 | 四仓库状态、旧门禁、生产只读核验、成本基线、规范矩阵、优先级评分 |
| 2026-12-30 晚—12-31 凌晨 | WP1–WP10 实现与独立复核迭代 | 各 WP 实施报告 + 独立 review + 修复报告 + 复核 addendum；WP2 4 Must、WP3 crawler/insight M1–M4、WP4 2 Must、WP5 7 Must、WP6 6 Must、WP7 4 Must、WP10 xfail 整改等均修复并复核 |
| 2026-12-31 00:31–03:07 | 隔离性能/稳定性长测 | 30 分钟列表 soak、2 小时 mixed、5000 条 DB 基准、队列 100 条（期间发现并修复 stage_queue 饿死） |
| 2026-12-31 上午 | Web/Android 客户端矩阵；WP9/WP10 收尾 | Web 462 矩阵、Android xmsb；axe 可访问性；MuMu 设备误用披露与旧证据作废 |
| 2026-12-31 约 11:09 | 性能/稳定性报告生成 | `wp11-perf-stability-report.md` |
| 2026-12-31 约 12:33 | 最终离线门禁复跑 | insight 888、news 607、Web 458、Android 142；全部 lint/typecheck/build/smoke 通过（§5.1） |
| 2026-12-31 下午 | WP1 gold 采集、冻结 LLM baseline、单人参考评估 | 600 篇/50 来源盲包；test 112/133 完整、21 extract timeout；train+dev 于 train 125/347、dev 0/120 停止；WP5/WP6 单参考诊断报告 |
| 14:49 前 | 生产 scheduler 优雅停止 | exit 0；避免 15:00 自动采集与部署窗口重叠 |
| 14:49:49 | 生产 SQLite backup API + Compose/.env 备份 | integrity ok、行数一致（§6.1） |
| 14:51–14:52 | 构建 new-v3 1.2.0 三镜像 | 覆盖层镜像 + 导入/哈希核对通过 |
| 14:57–14:58 | 隔离副本 staging 验证 | v12→v13 / 18→30 表、新/旧镜像兼容、Web/API 冒烟通过 |
| 14:59:54 / 15:00:43 / 15:00:49 | 生产依次切换 insight / crawler-api / web 到 1.2.0 | 启动、健康、只读冒烟通过 |
| 15:01:32–15:02:21 | 生产回滚演练（旧→恢复新） | 旧镜像与旧功能验证、数据完整、恢复 1.2.0 并重过冒烟 |
| 15:02:40 | 种入 scheduler 09:00 基线后启动 scheduler 1.2.0 | 15:02:42 以 `catch_up` 补跑 15:00 slot |
| 15:02:42–15:10:37 | 15:00 补跑抓取 | run `0669d676…`，partial exit 0：ok 219/dup 66/error 4 等；随后触发分析 |
| 15:10:38—15:18:52+ | 生产分析 job 运行 → 因上游超时熔断暂停 | 截至 15:18:52 analyzed 1,029；197 attempts；job queued 等待人工 resume（§6.4） |

## 4. 各工作包实施内容与结果

### WP0：只读基线、规范矩阵与成本基线 — 完成

- 实跑四仓库基线并记录生产容器/DB/配置键名（不回显值）；建立隔离实验目录与数据授权边界。
- 成本基线量化旧系统每 475 篇逻辑调用 1,817 次；明确旧系统无法核实真实 attempts/token/费用，作为 WP2 的必要性证据。
- 输出规范追踪矩阵（PDF 14 页映射），标出当时未测/阻塞项；这些未测项后续由长测、客户端矩阵、单参考评估、生产发布逐项更新，仍未达项的如实保留。
- 证据：`E:/news/docs/implementation-reports/wp0-baseline-report.md`、`wp0-spec-traceability-matrix.md`。

### WP1：隔离测试数据、金标准与冻结基线 — 自动化完成；规范双标/仲裁未做（负责人 waiver 单人参考）

- 新增 eval schema / manifest / 评分 / 5000 条确定性性能生成器及工具；独立审查发现的路径穿越、校验等问题已修复复核。
- 金标准样本：从 6,388 历史 analyzed + 475 生产副本并集（6,816 行、50 来源）去重（5,291 唯一指纹）后按来源分组采集 **600 篇 / 50 来源**，seed=20261230；split **train 347 / dev 120 / test 133**，同源不跨 split；六类每类≥66。
- 样本结构限制（如实）：23 个来源可用量 <10，无法同时满足“每来源≥10 且 50 来源”，采用来源下限 1、分层下限 10；单来源样本 1–60；category×time 部分交叉格不足 10；未编造/重复计数。
- 交付 600 行双盲包（annotator-a/b 顺序不同、隐藏模型输出/真实来源/split/分层）、仲裁模板、标签 schema、合并/仲裁/一致性工具；仓库仅留脱敏 manifest/summary/指南，正文与映射在受控本地 `.local/eval/gold/`。
- 单人参考流程：生成 133 篇 test 专用本地盲标页（`single-test/blind-review.html`）；负责人提供 `single-test-filled.jsonl`，**133/133 填写、JSON/schema（unfrozen 诊断）0 错误**；文件 `annotator_id=ai-codex`、`annotated_at` 同一分钟，负责人确认是其本人标注经 AI 处理。按 waiver 作为单人参考标签，生成 `gold.single-ai.diagnostic.jsonl`（`gold_frozen=false`，notes 标注 AI 参与/非规范双标）。
- 冻结 LLM baseline：固定 prompt/rubric/schema/config 哈希；runner 逐 attempt 记录真实 provider usage/估算/延迟/错误。test split 133 篇：**112/133 全阶段完成，21 篇仅 extract 上游 60s timeout（两轮有限重试后保留 failure）**；classify 133/relevance 133/tags 119+14 other deterministic/extract 98+14 n/a+21 failure/value 119+14 other deterministic。test 尝试统计：provider usage attempts 728、estimated 458；provider 返回 input 3,662,500 / output 673,366 / cache 2,775,744 tokens；estimated input 660,375 tokens。train+dev 续跑后于 train 125/347、dev 0/120 停止，checkpoint 可续跑（全量 600 篇未完成）。
- 证据：`wp1-gold-collection-report.md`、`wp1-frozen-llm-baseline-report.md`、`wp1-review*.md`、`E:/news-insight/.local/eval/gold/`（受控本地）、`E:/news-insight/fixtures/eval/wp1-gold-manifest.jsonl` 等。

### WP2：LLM 成本/延迟计量、预算与脱敏可观测 — 完成（独立复核 PASS）

- 新增/修改：`app/telemetry.py`（attempt/stage 遥测、价格表、预算、熔断、报表、脱敏）、`app/llm.py`（每物理 attempt 记录、usage 优先/估算标记、错误类别、kill switch/预算/熔断前置拒绝）、`app/settings.py`、`app/db.py`（`llm_attempts`/`llm_stage_events`）、`app/pipeline.py`、`app/jobs.py`、`app/main.py`（`/v1/stats/llm`、health 指标）、`app/__main__.py`（`cost-report`）等；保留旧函数/返回结构兼容。
- 能力：每次物理 HTTP attempt 一行（token/缓存/延迟/状态/估算标记/费用/币种/价格版本）；逻辑 stage 独立事件；预算支持全局/每日/单 job 软硬限和 attempt 硬上限；kill switch；熔断（closed/open/half-open）；预算/熔断/kill switch 不产生物理 attempt；脱敏；暂停 job 保留 queued 并支持 `POST /v1/jobs/{id}/resume`。
- 独立审查 Must M1–M4（中途拒绝被降级吞、错误泄露、非法价格仍计费、未定价绕过预算）均修复并由独立脚本复现；复核 PASS；WP2 定向 31 passed（当时全量 604 passed）。
- 默认空价格表行为安全（无价格→cost=NULL，不伪造 0）；硬成本预算在价格缺失/未定价/币种不一致时 fail-closed。
- 生产落地：价格表已配置（§5.5）；预算阈值仍 0（未启用金额/attempt硬限）；熔断默认启用并在真实生产批次中实际触发暂停（§6.4）。
- 残余限制：预算检查为请求前 DB 快照（并发在途可有限超限）；熔断/缓存为进程内状态（多 worker 不共享）；暂停需人工 resume；未做真实高并发预算竞态压测。
- 证据：`E:/news-insight/docs/implementation-reports/wp2-implementation-report.md`、`wp2-fix-report.md`、`E:/news/docs/implementation-reports/wp2-review*.md`。

### WP3：crawler→insight 增量、幂等与 freshness — 完成（两侧复核 PASS + 跨服务 E2E）

- crawler：`news_crawler.py` 等升级到 **schema v13**（幂等迁移）：`articles.analysis_hash/analysis_hash_version/last_run_id`、`crawl_runs`/`crawl_run_sources`/`crawl_source_state`/`scheduler_state`/`article_outbox`；`news-analysis-input-v1` 哈希（title/body/published_at/source + namespace）；保存文章与 outbox 同事务；锁共享、来源退避/最低间隔、scheduler misfire 合并补跑/失败退避、锁冲突 ledger；API 新增 `/v1/runs`、`/v1/articles/changes`（seq/updated_since、快照、分页），保持旧接口兼容。
- insight：`app/analysis_contract.py`、`app/ingest.py`、`app/reconcile.py`、`app/freshness*.py`、`app/db.py`、`app/main.py`；`POST /v1/ingest/articles` 服务级鉴权、逐条校验/幂等/排序/superseded、阶段键/复用/投影、批次账本；`reconcile` CLI 与 freshness 报表；只读部署缺表/列报警；正文仅存恢复快照表。
- 独立审查 M1–M4/S1–S5（crawler/insight）均修复复核；真实 crawler outbox→insight ingest 本地回环 E2E 覆盖幂等/更新/重放/投影/重试/dead/409 逐条；当前定向 WP3 43 passed，当时全量 647 passed。
- 生产实况：news 从 v12 迁到 v13（+5 业务表），`/v1/runs` 200、`/v1/articles/changes` 200；15:00 catch-up run 有 ledger 与 outbox 事件（pending 219）。**outbox drain 保持关闭**，未做生产增量投递。
- 未完成/决策项：30 分钟 freshness 目标与 09:00/15:00 调度不匹配（业务决策）；news `article_outbox`/`crawl_runs`/`archive_trash` 自动保留/轮转未实现；历史 outbox 回填策略未定。
- 证据：`E:/news/docs/implementation-reports/wp3-contract-design.md`、`wp3-crawler-*.md`、`wp3-insight-*.md`、`E:/news-insight/docs/implementation-reports/wp3-insight-*.md`。

### WP4：可恢复阶段队列、lease 与有限重试 — 完成（复核 PASS；默认 off）

- 新增/修改：`app/stage_queue.py`（依赖就绪 claim、`BEGIN IMMEDIATE`、lease_epoch/attempt、heartbeat、fenced complete、retry/退避/jitter/Retry-After、reaper、shutdown 释放、run 聚合、凭据复用）、`app/stage_executors.py`（7 阶段真实执行器复用业务函数/遥测）、`app/stage_worker.py`（worker/心跳/reaper/优雅停机/投影补偿 CLI）、`app/concurrency.py`（进程内 provider/model/source 并发语义）、DB 迁移（`analysis_runs`、jobs 新列/索引）、settings/jobs/main/CLI/compose/README 更新。
- 默认 `STAGE_QUEUE_MODE=off`，旧 `analyze_batch` 路径不变；仅显式 worker 启用；埋点/字段与旧 jobs API 兼容。
- 独立审查 M1/M2 修复后复核 PASS；修复后 WP4 定向当时 42 passed；**性能长测期间发现并修复 `_claim_once` 饿死 bug**（依赖层级分桶 + keyset 分页；原备份保留；复核 PASS；当前 `tests/test_wp4_stage_queue.py` 收集 45 tests，最终全量门禁 888 passed）。
- 生产：保持 off；不启用持久阶段队列。
- 残余：legacy 批处理未阶段化；队列吞吐口径 ≠ 单条入队端到端（§5.2）；真实上游生产队列未验证。
- 证据：`E:/news/docs/implementation-reports/wp4-queue-design.md`、`wp4-review*.md`、`wp4-queue-fix-review.md`、`E:/news-insight/docs/implementation-reports/wp4-*.md`、`wp11-perf-stability-report.md` §5。

### WP5：字段级抽取规则、适配器与 shadow/hybrid — 自动化完成；质量未达标，保持 legacy

- 新增/修改：抽取统一内部结构（原有位置构造兼容，追加 normalized/evidence/engine/version/warnings）、legacy 规则保持与旧实现 216+24 组零差异、rules-v2 强化金额/日期/联系人/文号/生效日期/有效期等、字段路由器（legacy/shadow/hybrid 阈值/降级）、`app/extractors/` 适配器接口（本地模型占位/懒加载/失败隔离）、shadow 脱敏 JSONL、评估工具；写入 `app/vocab/schemas/*.json` 等（原有 schema 不变）。
- 独立审查 7 个 Must + 关键 Should 修复后复核 PASS（WP5 定向 64 passed、当时全量 804 passed、ruff/mypy 通过）；legacy 默认输出与 HEAD 216+24 组 0 差异。
- 单参考对照（133 篇，54 字段，gold category 路由）：LLM extract macro F1 **18.33%**（21 篇 timeout 计缺失）；rules-v2 **6.22%**；legacy **3.69%**；rules-v2 仅少数日期/文号字段 F1 0.55–0.75。
- 结论：**规则不能替代 LLM 抽取主路径**；默认 `EXTRACTION_ENGINE_MODE=legacy`；仅可作为 shadow 或经人工复核的 hybrid 低风险字段试点；本地模型未下载、未评估、未引入。
- 证据：`E:/news-insight/docs/implementation-reports/wp5-report.md`、`wp5-fix-report.md`、`E:/news/docs/implementation-reports/wp5-review*.md`、`wp5-wp6-single-ref-eval-report.md`。

### WP6：阶段级 legacy/shadow/rules、canary 与评估 — 基础设施完成；规则远弱于 LLM，保持 legacy

- 新增/修改：阶段级引擎路由 `CLASSIFY/RELEVANCE/TAGS/VALUE_ENGINE_MODE=legacy|shadow|rules`；统一与阶段级 canary 来源/比例（确定性分桶）；shadow 脱敏表与 prune；分维 engine_metadata/rule_version 与回填；离线评估器 `tools/eval_stage_strategies.py`、质量评分工具接入（宏/微 F1、混淆、排序、切片、CI、缺失预测口径、覆盖门槛）。
- 独立审查 M1–M6 修复后复核 PASS（WP6 定向 20、评估定向 9，复核时全量 872 passed、ruff/mypy/yaml）。
- 单参考 WP6 对照（133 篇，覆盖率 100%）：category acc 75.19% vs rules 44.36%；industry 79.70% vs 55.64%；relevance MAE 18.21 vs 28.84；value_band acc 57.14% vs 23.31%；tags micro F1 41.41% vs 44.65%（但 precision 58.02% vs 46.22%，exact 4.51% vs 6.77%）。
- 结论：**禁止切换 rules/hybrid/canary 主路径**；生产全部 legacy；可继续 shadow 对照，但需更合格人工 gold 与业务批准；本次生产灰度也未启用 shadow/canary。
- 证据：`E:/news-insight/docs/implementation-reports/wp6-report.md`、`wp6-fix-report.md`、`E:/news/docs/implementation-reports/wp6-review*.md`、`wp5-wp6-single-ref-eval-report.md`。

### WP7：阶段缓存、输入规范化/预算、近重复与 embedding 复用 — 完成（复核 PASS）

- 阶段缓存：七要素键（content/hash/stage/stage_version/schema/prompt/model/config），仅存 schema 校验通过的派生结果+engine meta，不存 prompt/正文/密钥；TTL 7 天 + LRU（10,000 条 / 64MiB），损坏删除回退、共享条目隐私删除、prune 级联、指标事件；默认 `STAGE_CACHE_ENABLED=1`。
- 输入预算：默认 `STAGE_INPUT_BUDGET_MODE=legacy`、`STAGE_INPUT_NORMALIZE_MODE=off`（保持旧行为）；可选规范化/分段保留尾段；近重复提示（只提示不合并）；query embedding 短 TTL 缓存 + single-flight、embedding 复用签名。
- 独立审查 M1–M4（默认 legacy 不预截断、embedding token 预算、规范化独立、降级/规则结果不缓存）修复后复核 PASS；WP7 定向 38 passed（复核时全量 825+9 xfailed，xref 后续 WP10 全部转正）。
- 生产：沿用安全默认（`STAGE_INPUT_BUDGET_MODE=legacy`、normalize off；cache/query cache 默认 1；队列 off）；**真实 LLM/embedding 命中率、成本节省未在生产量化**；生产分析批次无 stage_cache 命中统计纳入本报告快照（queue 未启用）。
- 证据：`E:/news-insight/docs/implementation-reports/wp7-report.md`、`wp7-fix-report.md`、`E:/news/docs/implementation-reports/wp7-review*.md`。

### WP8：数据库/搜索/API 热路径 — 完成（复核 PASS；FTS5 未引入）

- news：新增 6 条部分/表达式索引（deadline/UTC/source+time 等）、时间范围 COUNT 拆分、5000 条隔离基准；修复审查发现的 source+时间 COUNT 回退（后续修复报告）。
- insight：4 条表达式复合索引（additive/幂等）、只读部署必需索引校验、`list_analyzed` offset 短路、语义候选去 body（20 组旧新等价）；`tools/wp11_db_bench.py` 基准。
- 隔离 5000 条磁盘结果：列表 P95 5.63ms（新闻）/0.50ms（insight）、详情 2.77/0.18ms、筛选排序 14.57/3.33ms、关键词检索 22.10/36.99ms、10 条批写 6.27/6.91ms、第10页 4.85/0.53ms；全部远低于表 5 门限，0 错误；EXPLAIN 计划命中索引。
- 复核 PASS（WP8 insight 定向 29 passed；news 修复后门禁记录 607 tests + smoke/api_smoke/ruff/mypy 通过）；未引入 FTS5（按 P2 条件暂不引入）；SQLite 不提供实际扫描行数，“扫描/返回≤10”只作索引计划定性核对；真实生产规模/写放大、磁盘冷缓存和 HTTP 压力另见 §5.2 限制。
- 证据：`E:/news/docs/implementation-reports/wp8-db-search-audit.md`、`wp8-insight-*.md`、`wp8-news-*.md`、`E:/news-insight/docs/implementation-reports/wp8-insight-report.md`。

### WP9：Web/Android 契约与异步作业体验 — 完成（复核 PASS；设备/集成项有限制）

- Web：统一错误/Retry-After 解析、请求取消与共享 inflight 解耦、JobPolling 状态机/token 防迟到、作业页、可访问性最小源码修复；Android：同语义 JobPollingSession/Result 空安全、作业页/生命周期/后台恢复、测试辅助；契约 fixture 27 文件三处 SHA 一致。
- 独立复核 PASS：Web 单测最终 458 passed（31 files）、typecheck/lint/build；E2E 97 条两次 clean 复跑通过；Android JVM 最终 22 类/142 tests、lint 0 Error/383 Warning；Espresso 6/6、adb 43/43、28 张验收截图（+1 调试=29）、logcat FATAL/ANR 0（只读摘要见 §5.3）。
- Web 矩阵：12 project（Chrome 159/Edge 159 × 6 投影）共 462 用例，记录 446 passed/11 flaky/5 时序失败（失败项后续定向复跑通过，A13 改为确定性 gate 后 Chrome/Edge 各 2 次通过；axe 4 条目标复跑通过）；**原始全量日志丢失，全量摘要为重建，已醒目标注**；axe 用 reduced-motion；无真实后端联调。
- Android：**仅 AVD xmsb（`emulator-5556`）**，无物理真机；早期误把 `127.0.0.1:16384` 当 xmsb（实为 MuMuNxDevice）执行过安装/启动/输入/截图/logcat/清沙箱等操作，发现后立即停止，未触碰 MuMu 进程/端口/配置/清理；旧证据移入 `_invalid-mumu-127.0.0.1-16384/` 并全部作废；有效证据均来自 xmsb。
- 未做：G10 作业提交 UI（仅只读页）、真实后端联调、Android 物理真机/真实读超时 30s/真实飞行模式、管理台写操作；模拟器环境 System UI ANR 已如实记录。
- 证据：`E:/news/docs/implementation-reports/wp9-implementation-report.md`、`wp9-*.md`、`wp11-client-matrix-report.md`、`evidence/wp11/`。

### WP10：安全、隐私、资源与故障注入 — 完成（复核 PASS；残余风险列于 §7）

- 保留期：insight prune 覆盖输入快照/阶段/事件/运行/日志/过期会话并保护活跃阶段；news 侧 outbox/crawl_runs/archive_trash 自动轮转未实现（业务决策）。
- 脱敏加固：telemetry/analysis_contract 脱敏（JSON/dict、多值 Authorization、token 形态）；crawler 同步。权限边界：无效/伪造 Bearer 不回落服务 key；Nginx 仅在同时缺 Authorization 和 X-API-Key 时回落到 `INSIGHT_API_KEY`；生产 compose `WEB_INSIGHT_API_KEY` 为空（已用生产匿名 API 401 验证）；jobs 管理员/服务 key；ASGI 8MiB 流式/Content-Length 413；HTML 控制字符、health 聚合缓存、非 ASCII 边界、依赖许可/模型清单。
- 最终 WP10 复核 PASS：全部 xfail 转真实通过（定向 `tests/test_wp10_security.py` 23 passed），工作区最终全量门禁并入 888 等；安全测试无 xfail。
- 残余风险：本地 Gitignored `.env` 存在密钥形值（未回显/未进入 diff/产物），建议按运维流程轮换；未执行真实外网/DNS/付费 LLM/磁盘满/OS kill/Playwright 卡死/生产规模 DB 锁故障注入；`MODEL_MANIFEST.json` revision/sha 未在 fastembed 下载时强制校验；预算硬限非原子、熔断/缓存进程内状态（多 worker 不共享）。
- 证据：`E:/news/docs/implementation-reports/wp10-audit.md`、`wp10-fix-report.md`、`wp10-review*.md`。

### WP11：完整验收、灰度、发布与回滚演练 — 离线与授权生产项完成；规范质量/长期项未完成

- 离线：最终门禁、5000 条性能/表 6 长测、客户端矩阵、规范矩阵、最终验收报告。
- 质量：600 篇样本/双盲包就绪，但双人标注/仲裁未执行；负责人 waiver 单人 133 篇参考标签并完成 WP5/WP6 诊断评估；baseline test 112/133、train+dev 未全量；质量门槛未验收。
- 生产：负责人授权后完成备份、镜像、隔离 staging、生产切换、回滚演练、价格表、15:00 catch-up 补跑与运行观察；当前生产 1.2.0 在线，分析批次被熔断暂停待恢复（§6）。
- 证据：`wp11-final-acceptance-report.md`、`wp11-perf-stability-report.md`、`wp11-client-matrix-report.md`、`wp11-production-rollout-report.md`、本汇报。

## 5. 验证与实测结果汇总

### 5.1 最新离线门禁（最终记录，2026-12-31，最终验收报告 §6.5）

| 仓库 | 实际执行结果 |
|---|---|
| `E:/news-insight` | **888 passed in 161.08s**；`ruff check app tests tools` All checks passed；`mypy app tools` Success（74 source files）；`tools/yaml_lint.py` all 2 YAML parsed |
| `E:/news` | compileall exit 0；**Ran 607 tests OK (skipped=1)**；`SMOKE TEST PASSED`；`API SMOKE TEST PASSED`；`ruff check .` All checks passed；`mypy` Success（81 source files）；`pyproject.toml` ruff extend-exclude 加入 `docs/implementation-reports/evidence` |
| `E:/insight-web` | `npm run test` **31 files / 458 tests passed**；typecheck/lint/build exit 0；E2E **97 passed**；12 投影矩阵 462 用例（446 passed / 11 flaky 重试通过 / 5 个时序失败定向复跑通过；A13 改确定性 gate 后 Chrome/Edge 各连续 2 次通过）；axe 4.14.1 可访问性检查与最小源码修复；`@playwright/test@1.66.1`、`@axe-core/playwright@4.14.1` 写入锁文件 |
| `E:/androidapp` | `:app:testDebugUnitTest :app:lintRelease` BUILD SUCCESSFUL；JVM **22 类 / 142 tests**；lint **0 Error / 383 Warning** |

- 阶段门禁数字随 WP 递增（如 insight 604→647→689→718→804→825+9xfail→838→860→888；news 536→599→601→606→607；Web 293→456→457→458）；上表是最终汇总记录，历史中间数以各 WP 报告为准。
- **发布与测试的关系**：生产发布用的是上述工作区当前代码的覆盖层镜像；构建时核对了关键文件 SHA 与模块导入，未重新跑 888/607/458 全套测试（发布前未再改业务代码）。本汇报的所有测试数字来自最终离线门禁记录，生产验证另见 §6 的 staging/冒烟/回滚实测。
- 测试注意：运行前必须清除所有大小写代理变量（httpx 在 `[::1]` 下会 `InvalidURL`）；多个报告已记录此环境陷阱与清除方式。

### 5.2 隔离性能与稳定性（WP11，`wp11-perf-stability-report.md`）

环境：Windows AMD Ryzen 7 7840HS（8 核/16 线程）、31.3GB RAM；隔离临时数据与回环端口；LLM/embedding/队列为 fake/mock，HTTP 检索为 keyword 模式（非真实语义模型），**不代表真实供应商延迟或模型质量**。

**表 5（SPEC-16）5000 条磁盘/WAL DB 基准（P95 ms，0% 错误）**

| 场景/门限 | news P95 | insight P95 | 判定 |
|---|---:|---:|---|
| 列表默认页 ≤200ms | 5.63 | 0.50 | 通过 |
| 第10页 ≤500ms | 4.85 | 0.53 | 通过 |
| 详情 ≤100ms | 2.77 | 0.18 | 通过 |
| 多条件筛选排序 ≤500ms | 14.57 | 3.33 | 通过 |
| 全文/关键词检索 ≤300ms | 22.10 | 36.99 | 通过 |
| 10 条批写 ≤2s | 6.27 | 6.91 | 通过 |
| 语义 DB 热路径（mock 512 维） | — | 84.36 | 参考（非真实模型） |

- EXPLAIN 计划：news 列表/详情/筛选命中索引或覆盖索引；insight 四类过滤+时间排序命中新索引、无 TEMP B-TREE；SQLite EXPLAIN 不提供实际扫描行数，“索引扫描/返回行数≤10”未作量比。

**表 6（SPEC-18..23）**

| 项 | 门限 | 实测 | 判定/口径 |
|---|---|---|---|
| SPEC-18 登录 20 并发 | 平均≤3s、err<0.1% | mean 634.33ms、P95 959.53ms、n=60、err 0% | 通过（8 worker） |
| SPEC-19 列表 20 并发 30 分钟 | 平均≤1s、err<0.1% | 1,800s、159,895 请求、mean 225.09ms、P95 319.53ms、err 0% | 通过 |
| SPEC-20 详情 20 并发 | 平均≤1s | mean 136.57ms、P95 215.59ms、n=150、err 0% | 通过 |
| SPEC-21 全文检索 20 并发 | 平均≤1s | **8 worker** mean 752.85ms、P95 1,292ms、err 0%；**单 worker 对照 mean 7,154ms、P95 10,137ms** | 生产等价 8 worker 口径通过；单 worker 受 GIL 限制不达标（已知限制） |
| SPEC-22 抽取队列 100 条 | 单条平均≤5s | **吞吐口径** wall/100=225ms（wall 22.5s/100）；E2E 入队→完成均值 **20,089ms**（排队约16s）；fake LLM 20ms/mock | 吞吐口径通过；若按端到端含排队口径**不满足**≤5s（需提高并发/分批/真实到达率复测） |
| SPEC-23 20 并发 2 小时 mixed | 内存/连接无泄漏、错误率不上升 | 7,200s、877,564 请求、0 错误；RSS 斜率 -52.32MB/h；私有内存斜率 40.54MB/h；句柄斜率 -3.48/h；TCP max 36；一致性 238 轮/0 失败 | 通过（隔离 8 worker/合成数据） |

- SQLite busy（2h mixed 探针）：insight 239 probes / 4 busy / max wait 115.8ms；news 0 busy；错误日志 0。
- 单进程混合前 54s 曾见 15s 超时（5/860 错误），因此正式 HTTP/mixed 用 8 worker 生产等价配置；真实生产多 worker/容器/存储/冷缓存未做新一轮并发压测。
- 队列活性缺陷：100 条一次入队时 `_claim_once` 固定窗口被 blocked 阶段占满导致 extract/value 饿死；修复为依赖层级分桶 + keyset 分页；复核 PASS、补回归测试；当前 WP4 测试收集 45 项。修复备份在 `E:/news/.local/wp11/perf/stage_queue.py.wp11.bak`。
- 复现命令与原始 CSV/JSON 见 `wp11-perf-stability-report.md` §8 与 `E:/news/.local/wp11/perf/`。

### 5.3 客户端矩阵（WP11，`wp11-client-matrix-report.md`）

- **Web**：系统 Chrome 159.0.8154.113 / Edge 159.0.4402.78；12 project（6 投影含 1440/1920/2560、zoom125/150、mobile 390×844）× 全量/核心用例 = 462；记录 446 passed、11 flaky（重试通过）、5 个时序失败（G11b、A13、axe 等，定向复跑/修复后通过，详见报告）；axe-core 4.14.1 扫描 8 路由 A/AA（reduced-motion），修复对比度/aria/h2 等最小源码问题。
- **Web 证据瑕疵（必须知悉）**：完整 54.6 分钟运行的控制台日志与 Playwright JSON 在后续定向重跑清 outputDir 时被删除；`matrix-full-run-summary.json` 是依据当时控制台输出重建的摘要（文件内 `RECONSTRUCTED` 标注），不能独立重证整场全量；96 张矩阵截图 + 12 runtime.json 保留在实际运行目录/证据目录；定向复跑日志、A13 确定性 4 passed 日志保留。
- **Android**：仅 AVD xmsb（`emulator-5556`，sdk_gphone64_x86_64，Android 15/API 35，1080×2340@440，无物理真机）；Espresso **6/6 OK**；adb/UIAutomator **43/43 步**；验收截图 28 张（01–30 缺 06/12；+1 调试失败图共 29）；logcat FATAL 0 / ANR 0；mock 绑定 127.0.0.1:18080，经 adb reverse 访问；不连生产/真实 LLM。
- **MuMu 设备事件披露**：验收早期误将 `127.0.0.1:16384`（MuMuNxDevice/HONOR）当作 xmsb，约 09:10–10:27 在其上执行过 `install/pm clear/pm grant/am start/input/screencap/uiautomator/logcat` 及未指定 serial 的 connected Espresso；发现后立即停止，未碰 MuMu 管理器/进程/端口/配置目录、未卸载/清理；相关旧证据移入 `evidence/wp11/android/_invalid-mumu-127.0.0.1-16384/` 全部作废；有效结果均来自 xmsb。
- 未做/限制：Web 无真实后端联调（全部 mock）；G10 作业提交 UI 未实施（只读页）；Android 无物理真机、无真实 30s 读超时/真实飞行模式、无管理台写 CRUD、无真实后端联调；模拟器 System UI ANR/焦点问题已在报告记录。
- 证据：`E:/news/docs/implementation-reports/wp11-client-matrix-report.md`、`wp11-client-matrix-review*.md`、`evidence/wp11/`。

### 5.4 安全与数据保护验证摘要

- WP10 独立复核 PASS：认证/授权/无效 Bearer 不误用服务 key、Nginx 注入 map、jobs 管理员/服务 key、ASGI 8MiB 流式与 Content-Length 413、脱敏 canary（含 JSON/dict/多值头/token）、HTML 控制字符、非 ASCII header、health 缓存、prune 保护活跃阶段；xfail 全部转真实通过。
- 生产实测：匿名 `/insight/api/v1/articles` 401、带服务 key 200；crawler 匿名 401、带 key 200；Nginx 安全响应头 CSP/XCTO 存在；登录/me/logout 200；未回显任何密钥/正文。
- 备份实测：SQLite backup API 产物 integrity_check=ok 且表行数与源库一致（§6.1）；未直接复制活动 WAL 文件。
- 残余风险见 §7（本地 .env、保留期、未做故障注入、预算并发原子性、进程内熔断/缓存、模型清单强制校验等）。

### 5.5 价格表与生产成本遥测（DeepSeek V4.1 Flash）

- 来源：[DeepSeek 模型 & 价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)（2026-12-31 查询；当前 `deepseek-flash` 版本 **DeepSeek-V4.1-Flash-1214**；官方页面会变，核验时请重查）。
- 官方人民币单价（元/百万 tokens）：

| 计费项 | 空闲时段 | 高峰时段 | 本价格表采用 |
|---|---:|---:|---:|
| 输入（缓存命中） | 0.02 | 0.04 | **0.04** |
| 输入（缓存未命中） | 1 | 2 | **2** |
| 输出 | 4 | 8 | **8** |

- 官方高峰：北京时间周一至周五 9:00–12:00、14:00–18:00（不含中国法定节假日）；其余时段/周末/节假日为空闲，空闲为高峰 50%。
- **本实现的取舍**：WP2 价格表 schema 仅支持单模型静态三费率，无时段/节假日维度；本次用官方高峰价静态计费，成本为保守上界（空闲时段可能高估最多 2 倍）。这是需要负责人知悉的偏差；若要做精确分时/节假日计费，需扩展 schema/计费引擎并测试。
- 生产文件：`E:/newsdocker/v3/config/llm_pricing.deepseek-v4.1-flash.json`（只读挂载到 `/app/config/llm_pricing.deepseek-v4.1-flash.json`；sha256 `86d844b6ba0eef87645a971fab3aef65029616b80459afa097bd3bb2c78a63a9`）；`version=2026-12-31.deepseek-v4.1-flash-1214.peak-cny`；`currency=CNY`；模型键 `group/freemodel`（生产配置）+ `deepseek-flash` + `deepseek-v4.1-flash`。
- 容器内实测：`load_pricing` valid=true；样例 1,000 输入（200 缓存命中）+500 输出 = 0.005608 CNY（公式见 `telemetry.price_attempt`）。
- **生产真实计价核对（截至 15:18:52 快照）**：`llm_attempts=197`（success 159、timeout 37、client_error 1）；input 268,951 tokens、output 130,996 tokens、cache 0；按静态高峰价 `268,951×2/1e6 + 130,996×8/1e6 = 1.585870 CNY`，与数据库 `sum(cost)=1.585870 CNY` 一致；全部 `currency=CNY`、`pricing_version` 匹配、success 159 条 `cost_estimated=0`、38 条失败/超时 `cost_estimated=1`（按字符估算且明确标记）。
- 金额预算：`LLM_BUDGET_GLOBAL/DAILY/JOB_{SOFT,HARD}=0`、attempt 上限 0（关闭）；未启用硬成本预算（价格表存在但阈值 0）。`LLM_KILL_SWITCH=0`；熔断启用（min=5、err_rate=0.6、window=60s、cooldown=30s）并在生产触发（§6.4）。

### 5.6 金标准、冻结 baseline 与单参考评估结果

- 样本：600 篇/50 来源，六类≥66，train/dev/test=347/120/133（同源不跨 split）；限制见 §4 WP1。
- 人工状态：**无规范双人独立标签、无仲裁、无 gold_frozen=true 的人工 gold**；负责人 waiver 单人参考，133/133 填写、`annotator_id=ai-codex`、同一分钟，按“其本人标注经 AI 处理”使用；schema 仅以 unfrozen 诊断保存。
- 冻结 LLM baseline：test 112/133 全阶段完成；21 篇仅 extract timeout（保留 failure，两轮有限重试）；train 125/347、dev 0/120 停止、可续跑；试次用量：728 provider usage / 458 estimated；provider input 3,662,500 / output 673,366 / cache 2,775,744 tokens；estimated input 660,375。

**WP6 阶段级（n=133，单参考）**

| 指标 | 冻结 LLM baseline | rules 候选 | 差异/说明 |
|---|---:|---:|---|
| category accuracy | **75.19%** | 44.36% | -30.83pp |
| category macro F1 | **74.14%** | 44.72% | -29.42pp |
| industry accuracy | **79.70%** | 55.64% | -24.06pp |
| industry macro F1 | **70.60%** | 40.58% | -30.03pp |
| relevance MAE（低好） | **18.21** | 28.84 | +10.63 |
| relevance ±10 命中率 | **60.90%** | 18.80% | -42.10pp |
| relevance Spearman | **0.5847** | 0.4611 | -0.1236 |
| tags micro F1 | 41.41% | **44.65%** | +3.24pp；但 precision 58.02% vs 46.22%、exact 4.51% vs 6.77% |
| value_band accuracy | **57.14%** | 23.31% | -33.83pp |
| value_band macro F1 | **56.57%** | 17.06% | -39.51pp |

**WP5 抽取（54 字段，gold category 路由，单参考）**

| 方案 | macro P | macro R | macro F1 | micro F1 | coverage | 非零字段 |
|---|---:|---:|---:|---:|---:|---:|
| 冻结 LLM baseline（21 extract timeout 计缺失） | 21.10% | 17.05% | **18.33%** | 21.14% | 8.12% | 30 |
| WP5 legacy rules | 5.96% | 2.72% | 3.69% | 4.25% | 1.73% | 5 |
| WP5 rules-v2 | 9.05% | 4.88% | **6.22%** | 5.77% | 1.84% | 7 |

- 结论：即使按单参考口径，LLM baseline 也远低于规范≥90%质量目标；rules 更低，因此禁止规则主路径替换，生产保持 legacy。评估器给出 `acceptance_eligible=false` / `final_report_eligible=false`，不是规范质量验收。
- 产物：`E:/news-insight/.local/eval/gold/single-test/` 的 gold/预测/评估 JSON/MD；汇总 `E:/news/docs/implementation-reports/wp5-wp6-single-ref-eval-report.md`。

## 6. 生产发布、回滚与当前运行状态

### 6.1 发布前备份与恢复点

- 目录：`E:/newsdocker/backups/wp11-release-20261231-144949/`；`backup-manifest.json`、`release-evidence.json`、`rollback-drill.json`、`catch-up-watch.json`、`image-tars-1.2.0.json`。

| 文件 | 大小/哈希 | 校验/内容 |
|---|---|---|
| `news-pre-release.db` | 38,006,784 bytes；SHA-256 `ee8e460ab199d08f…` | integrity_check=ok；user_version=12；articles 7,254、article_archives 2,088、crawl_jobs 1；各表行数与源库一致 |
| `insight-pre-release.db` | 15,724,544 bytes；SHA-256 `ae8791d717c028b9…` | integrity_check=ok；user_version=2；18 张业务表；analyzed_articles 967、users 3、sessions 71、extractions 1,431 等 |
| `docker-compose.yml.bak` | 6,095 bytes；SHA-256 `56e859d84e4b3a0e…` | 发布前 compose |
| `.env.bak` | 2,194 bytes；SHA-256 `3a36b9cf565bcc07…` | **本次未修改 `.env`**；仅权限内备份，不展示内容 |
| `image-tars-1.2.0.json` | 归档三镜像 tar.gz（见 §6.2） | 含大小/sha256 |

### 6.2 1.2.0 镜像与归档

采用基于原生产基础镜像的**增量覆盖层**（避免重下模型/浏览器，且不在构建上下文放密钥/配置）：insight `FROM news-v3-insight:1.1.0 + COPY app /app/app`；crawler `FROM news-v3-crawler:1.0.0 + 显式白名单代码/news_api/gne/entrypoint`；web 当前 `npm run build`（`VITE_BASE=/insight/`、`VITE_API_BASE_URL=/insight/api`，与生产 `.env` 实际一致——旧交接摘要把该值写为 `/api` 已更正）后覆盖 dist + nginx 模板。构建后核对镜像内关键文件 SHA（telemetry.py、stage_queue.py、llm_pricing.json、outbox.py 等）与主机一致，并验证 Python 模块导入；生产未改应用代码。

| 镜像 | 镜像 ID | 大小 bytes | 归档 tar.gz（`E:/newsdocker/v3/images/`） |
|---|---|---:|---|
| `news-v3-insight:1.2.0` | `sha256:1c3d1ac30a5376707a94de42c715a460d060e5918c918600cd984cdd1b6e4834` | 2,831,711,778 | `news-v3-insight_1.2.0.tar.gz` 1,192,654,025 bytes（sha256 `be0c0725…`） |
| `news-v3-crawler:1.2.0` | `sha256:8550f3987e466c5e0e76d2967fc6df46488ab54fbac40e266c8c216aad8bb874` | 1,891,731,651 | `news-v3-crawler_1.2.0.tar.gz` 532,056,578 bytes（sha256 `0bc56417…`） |
| `news-v3-web:1.2.0` | `sha256:e567a1a7b95b3dcdc16c5835a70c809801f17f28b7d07c982cd3c2da342136b8` | 87,788,303 | `news-v3-web_1.2.0.tar.gz` 24,106,733 bytes（sha256 `e3a0a6e2…`） |

- 回滚旧镜像保留且 ID：insight 1.1.0 `c85022539438…`、crawler 1.0.0 `5c97abbcbb76…`、web 1.1.0 `d9b5f7aebe59…`；旧 1.0.0 tar 仍在 `v3/images`。
- 生产 compose 变更：四服务标签→1.2.0；crawler 增加 namespace/lock + scheduler 的 WP3 `CRAWL_SOURCE_*`/`OUTBOX_*` 白名单（drain 默认空=关）；insight 增加 WP2/4/6/7 全部安全默认 env 白名单，并只读挂载价格文件；`WEB_INSIGHT_API_KEY` 保持空；`docker compose config -q` 通过；compose sha256 `d7792ec2ad24612d…`；`.env` 哈希与备份一致。

### 6.3 隔离 staging 与回滚演练（生产窗口）

- staging 目录 `E:/newsdocker/staging/wp11-20261231-145731/stage-summary.json`：使用备份 DB 副本、独立网络与临时端口。news 1.2.0 迁移 v12→v13（+5 表，7,254 篇不变）；insight 1.2.0 迁移 18→30 业务表（analyzed 967、users 3 不变）；新栈 health/articles/runs/changes/auth/login/stats、web HTTPS/静态/API/401/200/CSP/XCTO 通过。旧 crawler 1.0.0 读迁移后 DB health/articles 200、旧 `init_db` rc=0 保持 v13；旧 insight 1.1.0 health/articles 200；旧 web 1.1.0 静态/反代 200（旧版缺 `/v1/runs`、`/v1/changes`、`/v1/stats/llm` 属预期 404）。
- 生产切换：14:59:54 insight→15:00:43 crawler-api→15:00:49 web；健康与冒烟通过（health/列表/详情/搜索/推荐/登录/me、带 key 200/匿名 401、stats/llm、新资源 `index-iEWLOJNP.js`、浏览器登录页 0 error/0 bad request）。
- **回滚演练**（`rollback-drill.json`，15:01:32–15:02:21）：`docker-compose.rollback-1.1.0.yml` 切回旧三镜像，验证旧功能与 DB 完整（news v13/8 表/7,254 篇；insight 30 表/967 篇），随后切回 1.2.0 并重过冒烟；无数据丢失；scheduler 当时保持停止，所以窗口内无采集写入。回滚决策：镜像回滚已验证；若未来需要 DB 回退，用 6.1 备份（需停机并接受备份后数据丢失，本次未使用）。

### 6.4 15:00 补跑与当前分析批次（截至 2026-12-31 15:18:52 +08:00）

- 为避免新 scheduler 首启把当前时段当基线、跳过 15:00，启动前在 `scheduler_state` 种入 09:00 基线 `2026-12-31T01:00:00.000Z`；15:02:40 启动 scheduler 1.2.0 后，15:02:42 以 `catch_up` 执行。
- 抓取 run：`crawl_runs.run_id=0669d67613474eedb0470ee69c2aa7fa`，`schedule_key=2026-12-31T07:00:00.000Z`，planned_sources=58，15:02:42.100–15:10:37.692，`status=partial`、`exit_code=0`、`error_category=network`；计数 `ok=219, duplicate=66, old=3, no_content=270, skip=6554, error=4, list_empty=0, unknown_date=0`；articles 7,254→**7,601**，ok 967→**1,186**；outbox pending **219**（drain 关）。
- 分析 job：`1631e89d10a2430bbb2cc9b10f7bacbe`，`created_at=started_at=15:10:38`，payload limit=1000/force=false；截至 15:18:52：
  - `analyzed_articles` 967→**1,029**；
  - `llm_attempts` **197**：success **159**、timeout **37**、client_error **1**（relevance HTTP 400，1 次，非重试）；`llm_stage_events` 另有 `circuit_open=8`、`local_inference=113`、`success=159`；
  - 总 tokens input **268,951** / output **130,996** / cache 0；费用 **1.585870 CNY**（公式核对一致，见 §5.5）；success 159 条 `estimated=0`，timeout/client_error 38 条 `estimated=1`；
  - 阶段成功/超时：classify 65/24、relevance 63/7（+1 client_error）、tags 11/1、extract 11/3、value 9/2；平均耗时 classify 22.8s、extract 28.0s、relevance 10.0s、tags 10.9s、value 28.1s；
  - **job 当前为 `queued`、error=`LLMCircuitOpen: LLM 供应商错误率熔断开启，已阻止新请求`、`error_category=circuit_open`、`retry_after_at=2026-12-31T07:19:44.000Z`**。原因：真实上游大量 60s 超时使 60s 窗口错误率超过 0.6，熔断触发并按 WP2 设计安全暂停作业（不是 failed、未丢已完成结果）。按代码 `JobManager.resume`，该暂停态**不会自动恢复**，需操作者显式 `POST /v1/jobs/1631e89d10a2430bbb2cc9b10f7bacbe/resume`（服务/管理员鉴权，冷却后再试；本次未自动 resume，等待负责人决定）。
  - 这是**真实生产限制/待处置事项**：该批 219 篇新文章尚未全部分析；后续是否 resume、调低并发、调高 timeout 或调整熔断参数需运维决策，不能宣称“生产分析全量完成”。
- **15:21:52 +08:00 只读复核**：上述计数与 job 状态未变（job 仍 `queued`/`circuit_open`/`LLMCircuitOpen`，未被自动恢复；197 attempts、1.58587 CNY、analyzed 1,029；outbox pending 219）。
- 四容器现状：`news-v3-insight:1.2.0` healthy、`news-v3-crawler-api:1.2.0` healthy、`news-v3-crawler-scheduler:1.2.0` Up、`news-v3-web:1.2.0` Up；15:00 起 insight/crawler-api/web 日志 ERROR 计数在 15:18 前检查为 0（超时/熔断为 warning/状态记录，不是应用崩溃）。旧栈 `news-insight`/`insight-web`/`news-crawler-scheduler` 仍在运行、未触碰。
- 事后核验实时状态可查：`E:/news/.local/wp11/prod/prod_smoke.py`（只读冒烟，无密钥输出）、`monitor_run.py`/`analyze_status.py`（只读 SQLite 汇总）。

## 7. 偏差、未完成项与风险台账（建议重点核实）

| 编号 | 事项 | 当前真实状态 | 影响/建议 |
|---|---|---|---|
| R1 | 规范要求双人独立盲标+第三方仲裁 | **未执行**；负责人明确 waiver，仅采用单人参考；标签文件 `annotator_id=ai-codex`，负责人确认 AI 仅处理其本人标注；保存为 unfrozen 诊断，`acceptance_eligible=false` | 不能宣称完成规范金标准/质量验收；如需规范签核，需补第二标注者+仲裁或正式记录 waiver 偏差 |
| R2 | 规范质量阈值（清洗≥95%、分类/抽取≥90% 等） | **未达标/未验收**；单参考下 LLM category 75.19%、industry 79.70%、extraction macro F1 18.33%、value_band 57.14%；rules 更低；clean_body 未进入本评分（baseline 不产出） | 规则不能上线；LLM 本身也未达 ≥90% 目标；需改进模型/提示/数据或业务重新定标 |
| R3 | “降本”结果 | 成本遥测/价格/预算/熔断/缓存/队列等能力已实现并发布；**未通过切换 rules/hybrid 降本，真实缓存命中率/节省未量化**；生产实际已产生 LLM 费用（截至 15:18:52 累计 1.58587 CNY，批次未完） | 本轮交付是基础设施与评估结论，不是已实现的净成本下降；继续 legacy；shadow/后续优化需新评估 |
| R4 | 价格表口径 | 官方 CNY 高峰价静态：缓存命中 0.04 / 未命中 2 / 输出 8 元每百万；空闲价（0.02/1/4）未分时；无法定节假日建模；预算阈值/attempt 上限=0；使用的是生产 `group/freemodel` 模型键映射 | 空闲时段成本会高估；实际供应商账单需与遥测核对（尤其 `group/freemodel` 是否按 DeepSeek 官方计费）；如需硬预算/分时，需变更与批准 |
| R5 | 生产分析批次当前暂停 | 15:10:38 启动的 job `1631e89d…` 于 15:18 左右因上游大量超时触发熔断，`queued` / `circuit_open`；analyzed 1,029（未完成），197 attempts（159 success/37 timeout/1 client_error 400），8 个 circuit_open 事件；`retry_after_at=15:19:44`；**未自动恢复** | 新文章尚未全部分析完；需等待上游恢复后人工 `POST /v1/jobs/{id}/resume`，否则可能影响下次分析排队；建议同时评估真供应商超时/并发/熔断阈值并查 client_error 400 原因 |
| R6 | outbox 增量链路 | 生产 `OUTBOX_DRAIN_ENABLED` 关闭，`article_outbox` pending=219；真实 E2E 仅隔离回环验证 | 新事件尚未投递到 insight ingest；需业务批准后开启 drain 并验证消费/保留策略；`article_outbox`/`crawl_runs`/`archive_trash` 自动轮转未实现 |
| R7 | WP4 持久阶段队列 | 已实现/复核 PASS/默认 `STAGE_QUEUE_MODE=off`；性能测试中修过 `_claim_once` 饿死（复核 PASS、当前定向 45 tests）；生产未启用 | 当前分析仍走 legacy 批处理，重启中断需整批重跑；如需启用 worker 需另行灰度与压测 |
| R8 | WP1 冻结 baseline | test 112/133 全阶段完成；21 篇 extract 真实 timeout 保留 failure；train+dev 在 train 125/347、dev 0/120 停止；全量 600 篇未跑完 | 后续规范/对比若需全量 baseline 可 `--split all --concurrency 4` 续跑（checkpoint 保留）；不要将 21 篇失败改写成成功 |
| R9 | 600 篇样本代表性 | 50 来源/600 篇满足总量与类别下限；但 23 个低量来源仅 1–9 条/来源、单来源 1–60；category×time 部分交叉格<10；单人参考可能有偏差 | 统计需按来源聚类/报告限制；若要规范验收，需独立双标+仲裁并披露样本量缺口 |
| R10 | WP5 候选本地模型 | 仅适配器接口/失败隔离；未下载、未许可审查、未评估本地模型 | 不引入未审查第三方模型；后续引入需离线包/hash/license/质量论证 |
| R11 | 性能结论边界 | 表5/表6均为隔离合成数据；LLM/embedding/队列为 fake/mock；HTTP 检索 keyword（无语义真实模型）；表6 SPEC-21 单 worker 7.15s 不达标；SPEC-22 端到端含排队 20s>5s；生产未做 20 并发长测；SQLite 扫描行数比未测量；FTS5 未引入 | 不要把隔离通过等同于生产容量/真实语义/真实 LLM SLA；上生产前需隔离真实模型/真实到达率/生产等价配置复测 |
| R12 | 客户端验收边界 | Web 全量矩阵原日志丢失、摘要重建（`RECONSTRUCTED`）；11 flaky + 5 时序失败经复跑/修复；Web 全部 mock 无真实后端；G10 只读；Android 仅 AVD xmsb、无真机；504 为 mock 立即返回非真实 30s 读超时；管理台无真实写 CRUD；**MuMu 误触事件已披露** | 证据可信度按报告限制使用；需要真机/真实后端/G10/真机网络专项后再宣称完整客户端验收 |
| R13 | 安全残余 | WP10 复核 PASS；但本地 `.env` 仍有密钥形值（只读扫描、未回显）建议轮换；未做真实外网/DNS/磁盘满/OS kill/Playwright 卡死/生产规模锁故障注入；`MODEL_MANIFEST.json` 下载强制校验未实现；预算并发非原子；熔断/缓存进程内多 worker 不共享 | 由运维安排密钥轮换/保留期决策/故障演练；硬预算前需评估并发超限风险 |
| R14 | freshness/调度 | freshness 30 分钟目标与现行 09:00/15:00 调度不一致，业务未决策；来源退避/限速已有默认值；outbox 保留期未定 | 需负责人决定目标 SLA/调度频率/保留期；不要宣称 30 分钟 freshness 达标 |
| R15 | 部署与制品 | 1.2.0 为基于旧生产镜像的覆盖层构建（未从头 Dockerfile 重装依赖/模型）；完整镜像 tar.gz 已归档；生产 compose 已改、`.env` 未改；旧栈容器未动；scheduler 15:00 轮次由种入 09:00 基线的 catch-up 承接 | 覆盖层依赖基础镜像持续可用；重装环境需按 Dockerfile 重新构建并重验；旧栈与新栈并存需保持隔离 |
| R16 | 代码状态 | **所有改动未 commit/push**，位于四仓库 dirty 工作区；生产配置/脚本/报告在非 Git 或 docs 目录 | 负责人核实后需决定是否由专人审查并提交；当前状态若被 git reset/clean/切换会丢失工作区改动（风险） |
| R17 | 生产运行观察截止 | 本汇报生产快照为 2026-12-31 15:18:52；之后批次可能被人工处理或继续变化；若恢复后需重新核对 attempts/cost/job 状态 | 以实时查询为准；勿把 15:18 状态当成最终批处理结果 |

## 8. 建议的核实步骤（只读优先）

1. **读报告与对账**：从本文件、`wp11-final-acceptance-report.md`、`wp11-production-rollout-report.md`、`wp0-spec-traceability-matrix.md` 开始；按 §9 打开原始 WP 报告与复核报告。
2. **验证备份与配置哈希**（不会触碰生产数据）：
   - 备份文件位于 `E:/newsdocker/backups/wp11-release-20261231-144949/`；用 `Get-FileHash -Algorithm SHA256` 与 `backup-manifest.json`/`release-evidence.json` 对比；SQLite 产物已记录 integrity_check=ok 与行数。
   - 不直接 `cat .env`；确认 `.env` 哈希仍为 `3a36b9cf565bcc07…`（与备份一致），Compose 哈希仍为 `d7792ec2ad24612d…`。
3. **检查运行态**（只读命令）：
   ```powershell
   docker ps --filter 'name=news-v3' --format '{{.Names}}|{{.Image}}|{{.Status}}'
   docker inspect news-v3-insight --format '{{.State.Status}} health={{.State.Health.Status}}'
   docker inspect news-v3-crawler-api --format '{{.State.Status}} health={{.State.Health.Status}}'
   & 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 'E:\news\.local\wp11\prod\prod_smoke.py'
   & 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 'E:\news\.local\wp11\prod\analyze_status.py'
   ```
   `prod_smoke.py` 会读取生产 `.env` 内部使用凭据并执行只读 API + 一次管理员登录/登出（不打印密钥/正文）；如不希望产生登录会话，可仅手查 `/health`/`/v1/health` 和 DB 只读脚本。
4. **核对价格与开关**（容器内只打印配置，无密钥）：
   ```powershell
   docker exec news-v3-insight python -c "from app.settings import Settings; from app import telemetry; s=Settings(); p=telemetry.load_pricing(s); print('pricing', p['valid'], p['version'], p['currency'], sorted(p['models'])); print('flags', s.llm_kill_switch, s.stage_queue_mode, s.extraction_engine_mode, s.classify_engine_mode, s.relevance_engine_mode, s.tags_engine_mode, s.value_engine_mode, s.llm_budget_global_hard, s.llm_budget_daily_hard, s.llm_budget_job_hard)"
   ```
   预期 `pricing True 2026-12-31.deepseek-v4.1-flash-1214.peak-cny CNY [...]`、全部引擎 legacy、队列 off、三个 hard 预算 0.0。
5. **核对分析 job / 成本**：
   ```powershell
   & 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 'E:\news\.local\wp11\prod\attempt_detail.py'
   ```
   或用只读 SQLite 查看 `analysis_jobs` 最新行、`llm_attempts` 的 status/cost/currency/pricing_version、`llm_stage_events` 的 circuit_open；如负责人决定恢复暂停批次，先确认上游可用，再以服务/管理员凭据调用 `POST /v1/jobs/1631e89d10a2430bbb2cc9b10f7bacbe/resume`（本次未自动调用），并观察 `retry_after_at`/熔断窗口。
6. **复核离线门禁**（可在不触碰生产的环境复跑；运行前清除所有大小写代理变量）：
   - insight：`E:/news-insight/.venv/Scripts/python.exe -m pytest -q`；`ruff check app tests tools`；`mypy app tools`；`tools/yaml_lint.py`。
   - news：`.venv/Scripts/python.exe -X utf8 -m compileall -q ...`；`python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"`；`smoke_test.py`；`api_smoke.py`；`ruff check .`；`mypy --no-incremental`。
   - Web：`npm run test`、`typecheck`、`lint`、`build`、`test:e2e`（系统 Chrome/Edge；耗时较长）。
   - Android：按 `wp11-client-matrix-report.md` §3 命令使用 `xmsb` AVD 与显式 `-s emulator-5556`；不要使用 MuMu。
   - 单参考评估：`tools/eval_stage_strategies.py`、`tools/score_quality_eval.py` 与 `E:/news-insight/.local/eval/gold/single-test/`（需要对应 gold/预测文件；不要改写 `acceptance_eligible` 标志）。
7. **回滚核验**：不要在生产写入窗口随意演练；如确需回滚，先停止 scheduler、记录时间，使用 `docker compose -f E:/newsdocker/v3/docker-compose.rollback-1.1.0.yml --project-directory E:/newsdocker/v3 up -d --no-deps news-insight news-crawler-api insight-web`（旧镜像已验证兼容迁移后 DB；或先停容器再从 6.1 备份恢复 DB，接受数据丢失风险），恢复 1.2.0 用当前 `docker-compose.yml`；保留备份与回滚日志。

## 9. 证据索引（按核实优先级）

**核心报告（`E:/news/docs/implementation-reports/`）**

- `wp11-final-acceptance-report.md`（最新总表 §6.5、§6.6、§6.7；旧头部已加后续授权更新说明，历史段落保留）
- `wp11-production-rollout-report.md`（备份/镜像/staging/切换/回滚/价格表/生产快照）
- `wp11-perf-stability-report.md`（表 5/表 6/长测/队列缺陷）
- `wp11-client-matrix-report.md`（Web 矩阵/Android/MuMu 披露/证据索引）
- `wp0-baseline-report.md`、`wp0-spec-traceability-matrix.md`（基线、规范状态与后续更新）
- `wp1-gold-collection-report.md`、`wp1-frozen-llm-baseline-report.md`、`wp5-wp6-single-ref-eval-report.md`
- WP2–WP10 过程报告：`wp2-review*.md`、`wp3-*.md`、`wp4-*.md`、`wp5-*.md`、`wp6-*.md`、`wp7-*.md`、`wp8-*.md`、`wp9-*.md`、`wp10-*.md`；以及 `E:/news-insight/docs/implementation-reports/wp2-*.md`～`wp8-*.md`（WP2–WP8 实施/修复报告）。

**受控本地/证据目录**

- 金标准与单参考（含真实正文，勿提交/勿外传）：`E:/news-insight/.local/eval/gold/`（含 `articles.private.jsonl`、`manifest.private.jsonl`、annotator 包、`single-test/single-test-filled.jsonl`、`gold.single-ai.diagnostic.jsonl`、baseline 与评估 JSON/MD）。
- 脱敏仓库产物：`E:/news-insight/fixtures/eval/wp1-gold-manifest.jsonl`、`wp1-gold-summary.json`、`wp1-annotation-guide.md`、`label-schema.template.json`、`arbitration.template.json`；`E:/news-insight/.local/eval/gold/articles.private.jsonl`（仅本地）。
- 性能长测原始产物：`E:/news/.local/wp11/perf/`（datasets、db-bench、runs、status、CSV/JSON/日志）；队列修复备份 `E:/news/.local/wp11/perf/stage_queue.py.wp11.bak`。
- 客户端证据：`E:/news/docs/implementation-reports/evidence/wp11/web/`（含 `matrix/` 96 PNG + 12 runtime.json、重跑日志、重建摘要 note、`_superseded/`）；`evidence/wp11/android/`（xmsb 设备信息/截图/XML/日志/仪器日志；`_invalid-mumu-127.0.0.1-16384/` 仅审计不作验收）。
- 生产发布/回滚证据：`E:/newsdocker/backups/wp11-release-20261231-144949/`（备份文件、`backup-manifest.json`、`release-evidence.json`、`rollback-drill.json`、`catch-up-watch.json`、`image-tars-1.2.0.json`）。
- 生产 staging 证据：`E:/newsdocker/staging/wp11-20261231-145731/stage-summary.json`。
- 生产配置/制品：`E:/newsdocker/v3/docker-compose.yml`、`.env`（勿回显）、`docker-compose.rollback-1.1.0.yml`、`config/llm_pricing.deepseek-v4.1-flash.json`、`images/news-v3-*_1.2.0.tar.gz`。
- 本会话执行脚本：`E:/news/.local/wp11/prod/`（`backup_prod.py`、`prepare_contexts.py`、`stage_validate.py`、`prod_smoke.py`、`rollback_drill.py`、`collect_release_evidence.py`、`monitor_run.py`、`watch_run.py`、`analyze_status.py`、`attempt_detail.py`、`prod_web_ui_smoke.js`、`export_images.py` 等）。
- 本汇报文件：`E:/news/docs/implementation-reports/llm-cost-optimization-result-report-2026-12-31.md`。

## 10. 声明

- 本汇报尽量把所有“通过/部分/未完成/偏差”并列呈现，不把诊断数字冒充规范验收，不把计划目标冒充已实现结果，不把失败/超时改写成成功。
- 敏感边界：未回显任何密钥值、生产 `.env` 值、文章正文或真实用户信息；生产 API 冒烟由脚本内部读取凭据，只输出状态与聚合字段。
- 生产影响（授权范围内）：`E:/newsdocker/v3` 的四个 active 容器已切换 1.2.0；数据库发生了 additive 迁移并新增 15:00 补跑数据/事件/遥测；旧栈容器未触碰；生产分析 job 当前处于熔断暂停等待人工决定（§6.4）。
- 如需进一步核实，建议先按 §8 的只读命令复核，再决定是否恢复暂停的分析 job、是否开启 outbox drain/预算/规则灰度，以及是否将本次未提交工作区改动交给代码审查流程。