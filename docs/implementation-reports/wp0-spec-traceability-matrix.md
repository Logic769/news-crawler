# WP0 规范追踪矩阵（《政策情报与项目申报智能助手软件测试技术规范书-20261120》）

- 核对时间：2026-12-30 22:05（Asia/Shanghai）。
- 核对方式：PyMuPDF 提取 14 页文本层并渲染为 PNG；人工目视核对第 4、7、8、9、10 页图像，其余页核对文本层。PDF 实际含文本层（非纯扫描件），但图表数字仍按页面对照确认。
- 状态图例：`未测`=尚无对应证据；`基线部分`=已有相关单测通过但不能证明该规范指标；`阻塞`=依赖人工/授权/环境；`通过`=已有隔离环境证据达到门槛。
- 说明：PDF 未直接写“LLM 费用/缓存/阶段恢复”指标，这些来自实施计划第 3/4 节，单独列在本表末尾 P-* 行。

| ID | PDF 页 | 规范原句/摘要 | 工程验收映射（计划 WP） | 实现/证据位置（现状） | 当前状态 | 负责人/门槛 |
|---|---|---|---|---|---|---|
| SPEC-01 | p3 表1 | 需求覆盖率 100% | WP9/WP11；P0/P1 需求与用例双向映射 | 目前无用例管理系统/追踪矩阵 | 未测 | 负责人；100% |
| SPEC-02 | p3 表1 | 测试用例执行率 100% | WP11 全量执行记录 | 尚无逐条执行记录 | 未测 | 测试执行；100% |
| SPEC-03 | p3 表1、p7 2.4.5 | 核心模块覆盖率 ≥90%；前端 E2E 自动化用例 ≥80 条覆盖全部 P0 | WP9 补充 P0 自动化与核心模块映射；不能用总行覆盖率替代 | Web 现有 293 个 Vitest 单测通过；无 E2E 80 条清单/核心模块覆盖率映射 | 基线部分 / 未测 | WP9；≥80 条 P0、核心模块 ≥90% |
| SPEC-04 | p3 表1、p8 2.6.2 | 清洗准确率 ≥95% | WP1 金标准（500 篇、50 来源、每层≥10）+ WP5/6 质量评估 | 无人工标注 gold；现有 GNE 样本回归不是人工准确率 | 未测 / 阻塞人工标注 | WP1；≥95%，附混淆矩阵/CI |
| SPEC-05 | p3 表1、p8 2.6.2 | 标注/分类准确率 ≥90% | WP1 + WP6 离线评估与阈值批准 | 历史规则-LLM 一致率不等同人工准确率（HANDOFF 6.1）；当前无 500 篇 gold | 未测 / 阻塞人工标注 | WP6；≥90% 且业务批准非劣 |
| SPEC-06 | p3 表1、p8 2.6.2 | 要素抽取准确率 ≥90% | WP1 字段级 schema + WP5 抽取替换；分字段 P/R/F1/exact/空值率/覆盖率 | 现有 5 类 schema；无字段级人工准确率报告 | 未测 / 阻塞人工标注 | WP5；按字段 ≥90%，不只报微平均 |
| SPEC-07 | p3 表1、p9 2.7.2 | 性能与容量满足 2.7.2 全部指标 | WP8/WP11 隔离基准与压测 | 无 5000 条性能库与压测脚本 | 未测 | WP8/WP11 |
| SPEC-08 | p3 表1、p9 2.7.3 | 安全：高危漏洞 0，中危有明确处置计划 | WP10 安全检查表/故障与依赖审查 | 无本计划口径的安全清单/SBOM 报告 | 未测 | WP10；高危 0 |
| SPEC-09 | p3 表1 | 交付物齐套率 100% 且通过评审 | WP11 签核报告/部署包/回滚记录 | 无 WP11 交付包 | 未测 | 负责人 |
| SPEC-10 | p4 2.1.2 | 测试环境强制：版本一致、性能环境独立、可重建、网络访问受控、环境台账、移动终端/网络矩阵 | WP0 边界 + WP11 环境台账 | 本报告第 6 节给出隔离/脱敏边界；尚未搭建独立性能环境与移动真机矩阵 | 基线部分 | WP11；环境可重建，台账齐全 |
| SPEC-11 | p4 2.1.3 | 性能/索引测试单表 ≥5000 条、检索索引文档 ≥5000 条 | WP1 生成器 + WP8 基准 | 当前生产 6,269 行非隔离数据，不可作压测目标 | 未测 | WP1；固定 seed ≥5000 |
| SPEC-12 | p5-6 表2 | 前端 P0：登录/首页/分类浏览/公告详情/搜索等正常+边界+异常；P1 个人中心/管理员 | WP9 契约与组件测试 + Playwright E2E | Web 293 个 Vitest 通过（含 login/home/category/search/article/admin 等 spec），但属单测，无 P0 E2E 清单 | 基线部分 | WP9 |
| SPEC-13 | p6 表3 | 浏览器/分辨率/缩放/断网兼容：Chrome/Edge，Win10/11/macOS，1440/1920/2560，100/125/150%，移动 iOS/Android/HarmonyOS 真机 | WP9 真实浏览器与移动端验收 | 无浏览器矩阵/真机记录 | 未测 | WP9；真机不得用模拟器替代 |
| SPEC-14 | p8 2.5.1 表4 | 接口覆盖：认证、公告、检索、智能分析、操作、管理，含鉴权/越权/分页/排序/幂等/并发/跨用户隔离 | WP9 contract fixture + 现有 pytest | insight 530 passed、news 536 tests + api_smoke 通过（离线）；缺少逐接口/逐错误码契约矩阵与并发写/越权专项证据 | 基线部分 | WP9 |
| SPEC-15 | p8 2.5.3 | 集成测试覆盖采集→清洗→标注→入库→索引→检索→展示全链路，关注一致性、失败补偿、端到端时延、重复处理，至少保留一次完整任务 ID 追踪记录 | WP3/WP4 幂等与恢复 + WP11 全链路 | 目前无端到端 trace_id/task_id 追踪与失败补偿证据 | 未测 | WP3/WP4；≥1 条完整任务追踪 |
| SPEC-16 | p8 表5 | DB：列表分页 P95≤200ms；详情≤100ms；多条件筛选排序≤500ms；全文检索≤300ms；10 条批写≤2s；第10页≤500ms；核心查询索引扫描/返回行数≤10 | WP8 5000 条基准 + EXPLAIN QUERY PLAN | 无隔离 5000 条基准；现有生产行数远小于要求 | 未测 | WP8；全部达标且附执行计划前后 |
| SPEC-17 | p8 2.6.2 | 质量抽样：分层随机（分类/来源/时间），每层≥10，总≥500，覆盖≥50 来源；核对清洗、标注、抽取 | WP1 manifest + 双人标注 + 仲裁 + 盲测 | 当前生产 55 来源/475 篇不足 500；无 gold 集 | 未测 / 阻塞 | WP1；程序校验样本结构 |
| SPEC-18 | p9 表6 | 登录 20 并发：平均响应≤3s，错误率<0.1% | WP8/WP11 压测 | 无压测数据 | 未测 | WP8 |
| SPEC-19 | p9 表6 | 公告列表 20 并发持续 30 分钟：平均≤1s，错误率<0.1% | WP8/WP11 | 无压测数据 | 未测 | WP8 |
| SPEC-20 | p9 表6 | 公告详情 20 并发：平均≤1s | WP8/WP11 | 无压测数据 | 未测 | WP8 |
| SPEC-21 | p9 表6 | 全文检索 20 并发：平均≤1s | WP8/WP11 | 无压测数据 | 未测 | WP8 |
| SPEC-22 | p9 表6、p3 表1 | 要素抽取队列 100 条：单条平均≤5s | WP5/WP8；区分排队/执行/推理/落库，说明冷热与超时样本 | 现有分析作业串行执行且无阶段耗时统计 | 未测 | WP5/WP8 |
| SPEC-23 | p9 表6 | 混合场景 20 并发持续 2 小时：内存无持续增长、无连接泄漏、错误率不随时间上升 | WP11 稳定性测试 + WP2 指标 | 无 2 小时稳定性测试 | 未测 | WP11 |
| SPEC-24 | p9-10 2.7.4 | 数据质量六维：完整性（必填/正文/各分类要素填充率）、准确性、一致性（列表/详情/检索一致，报表与明细一致）、唯一性（重复率≤1% 且可追溯来源）、及时性（平均≤30 分钟、每日更新完成率 100%）、有效性（原文链接可访问≥98%，失效需标记且不推荐） | WP1 指标脚本 + WP3 freshness/对账 + WP8 检索一致性 | 当前无六维报表；crawler 调度 09:00/15:00 与平均 30 分钟不匹配（HANDOFF 已指出，需业务批准采集频率）；原文链接有效率无统计 | 未测 / 待业务定义 | WP3/WP8；及时性数值见计划第3节待批准 |
| SPEC-25 | p10 2.8.1 | 用例覆盖：P0/P1 需求 100%，整体≥95%，每条需求至少 1 正例+1 反例；含编号/需求/前置/数据/步骤/预期/优先级/类型 | WP9/WP11 测试用例资产 | 无规范格式用例库 | 未测 | 负责人 |
| SPEC-26 | p10 2.8.2、2.9 | 阶段报告/总结报告/交付物（测试代码、数据、用例、阶段报告、总结报告）齐套 | WP11 签核报告与交付包 | 尚未产出 WP1-WP11 报告；本文件为 WP0 阶段证据 | 未测 | WP11 |
| SPEC-27 | p9 2.7.3 | 安全测试：认证会话、访问控制、注入、文件安全、敏感信息、依赖组件、配置安全 | WP10 安全检查表 | 现有 news/insight 有 SSRF/鉴权单测（536/530 通过覆盖一部分），无专项渗透/依赖清单报告 | 基线部分 / 未测 | WP10 |
| PLAN-COST-01 | 计划 §3 | 费用：计真实 attempts、prompt/completion tokens、cache hit、重试、失败与本地推理资源；报每篇成本、成功率；新基线后逐阶段下降 | WP2 阶段/物理请求账 + WP7 缓存；费用降幅阈值待基线后业务批准 | 当前 DB 只存最终 engine，无 token/attempt/耗时；本报告给出逻辑调用 1,817 与估算 attempts 区间 ≥1,864–≤4,687 | 基线部分 | WP2；真实计量后冻结门槛 |
| PLAN-COST-02 | 计划 §4 WP2 | LLM kill switch、预算软/硬限制与熔断、脱敏日志、health/stats 指标、成本报表 CLI | WP2 | 无 kill switch/budget/token 指标；`/health` 仅支持 llm_enabled/version/mode/auth | 未测 | WP2 |
| PLAN-COST-03 | 计划 §4 WP4 | 持久 stage queue、lease/heartbeat/reaper、有限重试、job 兼容 API | WP4 | 当前 `jobs.py` 进程内单线程 executor；重启把 running 标 failed（HANDOFF 与代码注释确认），无 stage 断点 | 未测 | WP4 |
| PLAN-COST-04 | 计划 §4 WP3 | run_id/outbox/幂等 stage key/reconciliation/freshness 报表 | WP3 | 当前 crawler 无 run ledger 表；insight 仅 analyzed_ids 跳过，无 stage key 契约 | 未测 | WP3 |
| PLAN-COST-05 | 计划 §4 WP7 | 阶段缓存、HTML 规范化/输入预算、embedding 复用与 query embedding 缓存 | WP7 | 当前语义检索每次 query 重新 embedding 并 Python cosine（HANDOFF 记载，需 WP7 现场复核）；无阶段缓存 | 未测 | WP7 |
| PLAN-COST-06 | 计划 §4 WP5/WP6 | 字段级提取器/本地模型 benchmark/shadow/canary/按阶段回滚；质量非劣审批门槛 | WP5/WP6 | 当前 extraction 已含 4 个确定性字段规则；分类/标签规则历史精度不足，禁止直接替代 | 未测（待 WP1/WP2） | WP5/WP6 |
| PLAN-COST-07 | 计划 §4 WP9 | Web/Android API 错误 envelope/job 状态/弱网重试/取消/轮询契约一致 | WP9 | Web 单测 293 通过；Android JVM+lintRelease 通过；但现有错误解析对新旧 envelope 的覆盖与 job 交互未按本计划验收 | 基线部分 | WP9 |

## 备注

- PDF 第 11–14 页为周期（180 天）、管理/运维/保密条款，无新增量化测试指标；不纳入技术门禁，但实施中须遵守保密要求（测试数据不外泄、生产数据不复制到仓库）。
- 所有“基线部分”只说明已有相关测试通过，不等同规范指标通过。
- 待业务确认/批准的阈值：采集频率能否满足平均 30 分钟 freshness 及对应来源容量/礼貌限速、质量非劣容忍区间、费用降幅目标与灰度观察周期。

---

## WP11 复核后状态更新（2026-12-31 05:40 Asia/Shanghai）

> 依据 `wp11-final-acceptance-report.md` 与 WP0–WP10 各实施/复核报告更新。未获授权或缺少人工数据的项不得标“通过”。

| ID | 最新状态 | 证据/说明 |
|---|---|---|
| SPEC-01 | 未测 | 无需求-用例双向追踪系统；WP9 仅交付 96 条 P0 E2E 清单（覆盖 95 条）。 |
| SPEC-02 | 未测 | 无逐条规范用例执行记录。 |
| SPEC-03 | 部分通过 | Web E2E 97 passed（P0 清单 95/96 + 2 扩展）；核心模块覆盖目标达成（语句 91.79%/分支 87.63%/函数 90.92%/行 93.94%，P0 核心文件行覆盖 ≥90%）；需求覆盖率 100% 未建立。 |
| SPEC-04 | 阻塞 | 清洗≥95% 无 500 篇人工 gold；WP5 评估脚本/合成自测 `acceptance_eligible=false`。 |
| SPEC-05 | 阻塞 | 分类/标注≥90% 无人工 gold/冻结 baseline；WP6 默认 legacy，规则不替代主路径。 |
| SPEC-06 | 阻塞 | 字段级抽取≥90% 无真实 500 篇 gold；WP5 字段级规则/评估基础设施/legacy 兼容复核通过但不得宣称达标。 |
| SPEC-07 | 部分/未测 | DB-only 5000 条基准已完成（WP8）；正式 HTTP 20 并发、30 分钟/2 小时稳定性未执行。 |
| SPEC-08 | 部分 | WP10 安全审计/修复/复核 PASS（无 Must，权限/脱敏/保留期/请求体上限/HTML 清洗等）；未做真实外网渗透与依赖漏洞全量扫描，不能宣称高危=0 的全部范围。 |
| SPEC-09 | 未测 | 无 WP11 签核/交付物评审；未发布。 |
| SPEC-10 | 部分 | WP0 隔离/授权边界、临时 DB/固定 seed/mock 测试体系已确立；独立性能环境、完整移动真机矩阵、环境台账未建。 |
| SPEC-11 | 部分通过 | WP1 生成器可确定性重建 5000 条（news/insight 两侧基线）；隔离库不触生产；检索索引文档 5000 已覆盖 DB-only，未做真实磁盘 HTTP 容量验收。 |
| SPEC-12 | 部分通过 | Web 458 Vitest + 97 E2E（95/96 P0 清单，含登录/首页/分类/搜索/详情/清单/弱网/作业轮询）；非全部 P0 逐条覆盖（G10 缺）。 |
| SPEC-13 | 未测 | 仅 Chrome 1440×900 与 390×844；Edge、1920/2560、缩放、macOS/移动真机、读屏/axe 未跑。 |
| SPEC-14 | 部分通过 | insight 872 tests + news 607 tests（含 API/auth/SSRF/越权/分页/排序/限流/429/jobs 鉴权/回滚）与契约夹具 27 文件；逐接口规范矩阵与全接口真实联调未完成。 |
| SPEC-15 | 部分通过 | 真实 crawler outbox→insight ingest 跨服务 E2E 通过（幂等/更新/失败重试/rejected/投影），trace/run 账本可追踪；尚未在生产灰度验证全链路与完整任务 ID 证据归档。 |
| SPEC-16 | 部分通过 | 5000 条隔离 DB-only：列表/详情/筛选排序/第10页/批写/关键词/语义候选均测得远低于门限（insight 872 tests 覆盖）+ EXPLAIN 命中；正式磁盘/HTTP/20 并发 P95 与索引扫描行数比 ≤10 未完成最终验收。 |
| SPEC-17 | 阻塞 | 真实 500 篇/50 来源/每层≥10 双标+仲裁未提供；manifest/校验工具与模板就绪。 |
| SPEC-18 | 未测 | 登录 20 并发平均≤3s、错误率<0.1% 未执行（仅有单测/门禁）。 |
| SPEC-19 | 未测 | 公告列表 20 并发 30 分钟未执行。 |
| SPEC-20 | 未测 | 公告详情 20 并发未执行。 |
| SPEC-21 | 未测 | 全文检索 20 并发未执行；WP1 早期自动化基准曾见 `search_keyword` P95 偏高需隔离复测。 |
| SPEC-22 | 部分 | WP4 阶段队列/执行器可将抽取任务持久化并可测（隔离 mock）；队列 100 条平均≤5s 的真实 HTTP/上游验证未做。 |
| SPEC-23 | 未测 | 20 并发 2 小时混合稳定性未执行。 |
| SPEC-24 | 部分/阻塞 | freshness 报表/reconcile/质量维度指标工具就绪；30 分钟平均目标与 09:00/15:00 调度不匹配（业务决策），原文链接可达≥98% 未统计。 |
| SPEC-25 | 未测 | 无规范格式的 P0/P1 正反例全量用例库与逐条执行记录（WP9 96 条 P0 清单/测试不等同全部规范用例）。 |
| SPEC-26 | 部分 | 各 WP 实施/复核报告、WP0 矩阵、WP11 汇总已产出；正式阶段/总结报告模板评审与交付物齐套评审未做。 |
| SPEC-27 | 部分通过 | WP10 认证/授权/注入/文件/敏感信息/配置/依赖许可审计与修复通过独立复核（860→最终 872 passed、607 news tests、Web 458）；未执行真实外网/渗透/全依赖 CVE 工具扫描。 |
| PLAN-COST-01 | 部分通过 | WP2 已实现逐 attempt/阶段遥测、usage 优先/estimated、预算/费用报表、prune；真实 provider token/cost/每篇成本未测（无真实付费调用，默认价格表空）。 |
| PLAN-COST-02 | 通过（离线） | WP2 复核 PASS：kill switch/预算软硬限/attempt 硬上限/熔断 half-open/脱敏/health+stats/cost-report；限制：预算非原子、熔断进程内、暂停 job 需显式 resume（WP4 已接续恢复路径）。 |
| PLAN-COST-03 | 通过（离线） | WP4 复核 PASS：持久阶段队列/lease/fencing/心跳/reaper/有限重试/shutdown 释放/jobs 兼容字段；默认 off，legacy analyze_batch 未阶段化、新表 prune 已由 WP10 补齐。 |
| PLAN-COST-04 | 通过（离线） | WP3 两侧复核 PASS + 真实跨服务 E2E：run ledger/outbox/幂等 ingest/affected stages/reconcile/freshness 报表；freshness 30 分钟 SLA 与 news outbox 审计轮转待业务确认。 |
| PLAN-COST-05 | 通过（离线） | WP7 复核 PASS：版本化阶段缓存/TTL/容量/损坏回退/撤销/清理、HTML 规范化与分段预算（默认兼容）、近重复仅提示、query embedding 缓存 + single-flight；真实命中率/成本收益待灰度。 |
| PLAN-COST-06 | 通过（基础设施）；质量阻塞 | WP5 字段级规则/适配器/路由/评估与 WP6 阶段级 legacy/shadow/rules/canary/回滚/shadow 表/评估均经复核 PASS；真实 500 gold、冻结 LLM baseline、阈值/观察周期/本地模型 license 未完成，默认 legacy。 |
| PLAN-COST-07 | 通过（离线） | WP9 复核 PASS：Web/Android 契约解析、Retry-After/429、共享请求取消、JobPolling 状态机/token、Android 作业页/生命周期、空安全；真机/仪器、真实后端联调、完整浏览器矩阵待授权。 |

## 授权补充验收后状态更新（2026-12-31 12:35）

| ID | 最新状态 | 新证据/说明 |
|---|---|---|
| SPEC-03 | 部分通过（提升） | Web 覆盖 P0 E2E 97 条 + 12 投影矩阵 462 用例（446 pass/11 flaky/5 时序失败定向复跑通过，A13 修成确定性 gate）；覆盖率语句 91.79%/分支 87.63%/函数 90.92%/行 93.94%，P0 核心模块 ≥90%；需求覆盖率 100% 仍无追踪系统。 |
| SPEC-10 | 部分通过（提升） | 隔离临时 DB/回环端口/真实 Chrome+Edge/AVD xmsb 矩阵已实际执行；无物理真机、独立性能环境台账/移动多品牌矩阵仍缺。 |
| SPEC-11 | 部分通过（提升） | 5000 条磁盘/WAL 隔离基准完成（news+insight）；检索索引文档覆盖 5000 DB-only；真实生产规模 HTTP 容量未做。 |
| SPEC-12 | 部分通过（提升） | Web 全矩阵实际运行（Chrome 159/Edge 159 等），458 单测+typecheck/lint/build 通过；Android xmsb AVD Espresso 6/6 + adb 43/43 步（登录/首页/分类/搜索/详情/收藏/历史/退出/管理员统计/作业页/生命周期/断网/深色/1.5× 字号等）通过；无物理真机、G10 缺。 |
| SPEC-13 | 部分通过 | Chrome/Edge 桌面 1440×900/1920×1080/2560×1440 + zoom125/150 + mobile 390×844 模拟矩阵实际通过；macOS/Windows 真机系统、iOS/Android/HarmonyOS 多品牌真机、读屏完整验收未做。 |
| SPEC-14 | 部分通过 | 872+新测试、607 news tests、Web 458/E2E、Android 142 tests 通过；契约夹具 27 文件；无真实全接口后端联调矩阵。 |
| SPEC-15 | 部分通过（提升） | 真实 crawler outbox→insight ingest E2E；2h mixed 数据一致性 238 轮/0 失败；生产全链路任务 ID 归档未做。 |
| SPEC-16 | 部分通过（DB-only 通过） | 5000 条磁盘 DB-only：列表 P95≤5.63ms、详情≤2.77ms、筛选排序≤14.57ms、全文检索≤36.99ms、10 条批写≤6.91ms、第10页≤4.85ms，全部远低表5门限且 EXPLAIN 命中索引；索引扫描行数/返回行数≤10 未逐查询量化，正式 HTTP 并发另见 SPEC-18..21。 |
| SPEC-17 | 阻塞（样本结构已满足） | 600 篇/50 来源/六类≥66/train-dev-test 按来源分组，盲标包/仲裁模板/校验工具完成；**人工标签尚未填写**，不得宣称质量验收。 |
| SPEC-18 | 通过（隔离 8 worker） | 登录 20 并发 mean 634.33ms≤3s、P95 959.53ms、err 0%（n=60，临时测试用户 PBKDF2 600k）。 |
| SPEC-19 | 通过（隔离 8 worker） | 公告列表 20 并发 30 分钟：159,895 请求、0 错误、mean 225.09ms≤1s、P95 319.53ms、P99 415.05ms、完整 1,800s；RSS 斜率 1.88MB/h、句柄无泄漏、正确性 60/60。 |
| SPEC-20 | 通过（隔离 8 worker） | 详情 20 并发 mean 137ms≤1s（2h mixed 内 insight_detail 122,991 请求 mean 87.8ms、P95 228ms、err 0%）。 |
| SPEC-21 | 通过（8 worker；单 worker 口径失败） | 全文检索 20 并发 8 worker+round-robin proxy mean 752.8ms≤1s、err 0%；单进程 uvicorn mean 7.15s（受 GIL 串行化）为已知限制，生产默认 8 worker。 |
| SPEC-22 | 部分通过（mock） | 抽取队列 100 条 fake LLM/mock、c=4：100 条 complete，wall/100=225ms/条≤5s（吞吐口径）；一次性入队端到端含排队均值 20.1s>5s（报告明确区分，若按端到端口径需调 worker/分批）；真实上游 LLM 抽取队列未验证。 |
| SPEC-23 | 通过（隔离 8 worker） | 20 并发 2 小时 mixed：7,200.47s 完整完成，877,564 请求、0 错误；私有内存斜率 40.54MB/h、RSS 斜率 -52.32MB/h；句柄斜率 -3.48/h、首末差 -3.51；TCP established max 36、首末 36.00/35.05；错误率 0/0；SQLite busy probe 4/239（max wait 115.8ms）；正确性 238 轮/0 失败。 |
| PLAN-COST-01 | 部分通过（提升） | 真实 LLM baseline test split 728 attempts 实测 usage（input 3,662,500/output 673,366/cache 2,775,744 tokens）+ estimated 458 attempts；train+dev 续跑中；费用估算/价格表与全量每篇成本仍未完成。 |

补充（历史，12:35 状态）：人工 gold/仲裁未完成、生产灰度未授权仍是当时最终验收阻塞；基线 train+dev 后台续跑中（截至 12:24 183/600 全阶段完成）。

## 2026-12-31 后续授权与生产 1.2.0 发布更新

- 业务负责人确认：**只采用单人参考标签**（不要求双标/仲裁，业务 waiver；不得宣称为规范双人 human gold）；**授权生产灰度/发布/回滚演练**；**价格表采用 DeepSeek V4.1 Flash 官方价**。
- 生产 1.2.0 已发布至 `E:\newsdocker\v3`（insight/crawler/web），完成 SQLite 备份、隔离副本迁移兼容验证、生产回滚演练（旧镜像→恢复新镜像）与首次 `catch_up` 补跑；证据见 `wp11-production-rollout-report.md`、`E:\newsdocker\backups\wp11-release-20261231-144949\`。

| ID | 最新状态 | 新证据/说明 |
|---|---|---|
| PLAN-COST-01 | 部分通过（提升：真实生产费用遥测已生效） | 价格表按 DeepSeek V4.1 Flash 官方 CNY 高峰价静态配置（缓存命中 0.04/未命中 2/输出 8 元每百万；空闲价 50% 未分时建模）；生产 1.2.0 首次真实分析截至 15:14:43：127 attempts（112 success、15 timeout，无 5xx/parse/预算/熔断）、input 186,473/output 81,764 tokens、timeout 15 条 estimated=1、累计 1.027058 CNY（success 0.99413 + timeout 估算 0.032928）、currency=CNY/version 匹配；预算阈值/attempt 上限仍为 0；219 篇批次在观察截止时仍运行。 |
| PLAN-COST-06 / SPEC-17 | 业务 waiver 单人参考（非规范双标） | 133/133 单人参考标签（负责人确认其标注经 AI 处理；`annotator_id=ai-codex`），schema unfrozen 诊断 0 错误；`acceptance_eligible=false`/`final_report_eligible=false`。WP6 单人参考对照 rules 44.36% vs LLM 75.19%（category）等显著弱于 LLM；WP5 抽取 rules-v2 6.22% vs LLM 18.33%；结论默认保持 legacy，未启用 rules/shadow/canary/queue；完整数字见 `wp5-wp6-single-ref-eval-report.md`。 |
| SPEC-15 | 部分通过（提升：生产全链路任务 ID 可追踪） | 生产 1.2.0：`crawl_runs.run_id=0669d6761347…`（catch_up, 15:00 slot）→ `analysis_jobs.id=1631e89d…` → `llm_attempts` 21 条真实 attempt（CNY 费用）；outbox 219 条 pending（drain 保持关闭），未做增量投递全链路。 |
| SPEC-11 / SPEC-14 / SPEC-24 | 保持此前状态，未因本次发布改变 | 本次仅生产发布/回滚与其直接证据；未重新执行规范全量接口矩阵、freshness SLA 决策、双标/仲裁等；limit 见发布报告 §8。 |



