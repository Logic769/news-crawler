# WP11 最终验收报告（截至 2026-12-31 05:40 Asia/Shanghai）

> 范围说明：本报告汇总 WP0–WP10 的离线实施、独立复核与 WP11 可执行的离线门禁。**未修改生产目录/数据库/.env/容器，未 commit/push，未发布 APK/镜像，未调用真实付费 LLM，未下载模型权重**。生产灰度、发布、回滚演练与人工金标准等需另行授权，尚不能宣称规范全部达标。

> **后续授权更新（2026-12-31 15:15 +08:00）**：业务负责人已书面确认 ① 仅采用单人参考标签、不要求双人独立标注/仲裁（业务 waiver，均已如实标注为非规范双标）；② 授权生产灰度、发布与回滚演练；③ 价格表采用 DeepSeek V4.1 Flash 官方价。原离线阶段交付保持有效；生产 1.2.0 已发布并完成回滚演练，证据与限制详见 §6.6、§6.7 及 `wp11-production-rollout-report.md`。

## 1. 最终集成门禁（本次 lead 实跑，清所有大小写代理变量；insight 在 Python 进程内移除 *proxy*）

| 仓库 | 命令/范围 | 真实结果 |
|---|---|---|
| `E:\news` | compileall；unittest discover regression；smoke_test.py；api_smoke.py；ruff check .；mypy --no-incremental | compileall exit 0；**Ran 607 tests, OK (skipped=1)**；`SMOKE TEST PASSED`；`API SMOKE TEST PASSED`；`All checks passed!`；`Success: no issues found in 81 source files` |
| `E:\news-insight` | pytest -q（干净环境）；ruff check app tests tools；mypy app tools；python tools/yaml_lint.py | **872 passed in 151.45s**；`All checks passed!`；`Success: no issues found in 69 source files`；`all 2 YAML files parsed` |
| `E:\insight-web` | npm run test；typecheck；lint；build；test:e2e | **31 files / 458 tests passed**；typecheck exit 0；lint exit 0（0 error/0 warning）；build 成功；**97 E2E passed (1.9m)**（系统 Chrome，`page.route` 全 mock，无外网） |
| `E:\androidapp` | gradlew :app:testDebugUnitTest :app:lintRelease --no-daemon | **BUILD SUCCESSFUL in 1m 29s**（独立复核 JUnit 22 classes/142 tests/0 failures；lint 0 Error / 383 Warning 风格类） |

- 覆盖率（WP9 复核实测）：Web `test:coverage` exit 0，语句 91.79%、分支 87.63%、函数 90.92%、行 93.94%，P0 核心模块逐文件行覆盖 ≥90%（AdminView 67.87% 属 P1 已披露）。
- E2E 负向探针（预期失败、不进入 97 条）：外站 `https://example.invalid/api/v1/x`、同源未 mock `/api/v2/...`、缺失 mockApi 共 3 项按预期失败。
- 卫生：四仓库 `git diff --check` exit 0；未发现新增受跟踪/未跟踪的 `.env`/`sources.local.json`/`.db` 敏感文件；`E:\news\%SystemDrive%/` 为 WP0 前既有未跟踪目录（Windows 缓存 `.db`，非本轮产物）。
- 生产只读复核（未改动）：crawler `/v1/health` 200（api_version 1.1.2, database ok, articles 6269）、insight `/health` 200（version 0.1.0, llm_enabled true, auth_enabled true）；四容器 `news-v3-*` 仍在线、镜像不变。

## 2. 各工作包交付与验收证据

| WP | 状态 | 核心交付 | 证据/报告（`E:\news\docs\implementation-reports\` 或 `E:\news-insight\docs\implementation-reports\`） |
|---|---|---|---|
| WP0 | 完成 | 四仓库保护、运行/测试/配置基线、PDF 14 页核对（4/7/8/9/10 页目视）、规范追踪矩阵、成本基线（475 篇逻辑 LLM 1,817 次，attempts 推算 ≥1,864–≤4,687） | `wp0-baseline-report.md`、`wp0-spec-traceability-matrix.md` |
| WP1 | 自动化完成；人工金标准阻塞 | fixtures/eval schema、5000 条确定性性能生成器、500 篇分层 manifest 工具、质量评分（P/R/F1/exact/空值率/覆盖/混淆/CI/kappa）、隔离基准；路径穿越等审查问题已修复 | `wp1-review.md`、`wp1-review-addendum.md`、`E:\news-insight\fixtures\eval\README.md` |
| WP2 | 完成（复核 PASS） | `llm_attempts`/`llm_stage_events` 物理/逻辑计量、usage 优先与 estimated、版本化价格表、全局/每日/单 job 软硬预算与 attempt 硬上限、熔断/half-open、kill switch、脱敏日志、`/v1/stats/llm`、`cost-report` CLI、暂停/恢复 job；4 Must 修复并复核 | `E:\news-insight\docs\implementation-reports\wp2-*.md`、`wp2-review*.md` |
| WP3 | 完成（复核 PASS + 跨服务 E2E） | crawler v13：run ledger/outbox/source_state/scheduler_state、analysis_hash、changes 游标、runs API、锁共享/退避/脱敏；insight：`POST /v1/ingest/articles` 幂等/逐条 rejected、stage_key/受影响矩阵/复用、reconcile、freshness 报表；真实 outbox→ingest E2E | `wp3-contract-design.md`、`wp3-crawler-*.md`、`wp3-insight-*.md` |
| WP4 | 完成（复核 PASS） | `analysis_runs`/阶段队列复用、事务 claim、lease_epoch fencing、heartbeat/reaper、有限重试/退避/jitter/Retry-After、budget/circuit 不耗配额、shutdown 释放、并发分层、真实阶段执行器、jobs 兼容字段与批量聚合；默认 `STAGE_QUEUE_MODE=off` | `wp4-queue-design.md`、`E:\news-insight\docs\implementation-reports\wp4-*.md`、`wp4-review*.md` |
| WP5 | 自动化完成；金标准/模型阻塞 | 字段级规则抽取+统一结构、金额/日期/联系人/文号强化、适配器接口（本地模型占位/懒加载/失败隔离）、legacy/shadow/hybrid 路由与脱敏 shadow JSONL、评估脚本；legacy 与旧实现 216+24 组 0 差异 | `E:\news-insight\docs\implementation-reports\wp5-*.md`、`wp5-review*.md` |
| WP6 | 基础设施完成；金标准/灰度阻塞 | 阶段级 legacy/shadow/rules、来源/比例 canary 与回滚、shadow 脱敏表与 prune、分维 engine_metadata/rule_version、backfill 同步、离线评估（宏微 F1/混淆/排序/切片/CI/缺失预测口径/覆盖门槛）；默认全 legacy | `E:\news-insight\docs\implementation-reports\wp6-*.md`、`wp6-review*.md` |
| WP7 | 完成（复核 PASS） | 版本化阶段缓存（七要素键/TTL/容量/损坏回退/撤销/清理）、HTML 规范化与按阶段输入预算（legacy 默认兼容、显式预算保尾段）、近重复仅提示、query embedding 短 TTL 缓存 + single-flight、离线缓存报表 | `E:\news-insight\docs\implementation-reports\wp7-*.md`、`wp7-review*.md` |
| WP8 | 完成（复核 PASS） | news：6 条部分/表达式索引、时间 COUNT 拆分、deadline/source+time 基准；insight：4 条表达式索引、只读缺索引校验、offset 短路、语义候选去 body（20 组等价）、5000 条基准；FTS5 按 P2 条件暂不引入 | `wp8-db-search-audit.md`、`wp8-news-*.md`、`wp8-insight-*.md` |
| WP9 | 完成（复核 PASS，设备项阻塞） | Web/Android 统一错误/Retry-After 解析、请求取消与共享 inflight 解耦、JobPolling 状态机/token 防迟到、Android 作业页面与生命周期接线、契约 fixture 27 文件三处 SHA 一致；Web 97 E2E（P0 清单 95/96 + 2 扩展）；Android 空安全 `Result<T?>` 与真实调用方测试；lint/构建/覆盖率门禁 | `wp9-client-audit.md`、`wp9-implementation-report.md`、`wp9-fix-report.md`、`wp9-null-safety-fix.md`、`wp9-e2e-report.md`、`wp9-review*.md` |
| WP10 | 完成（复核 PASS） | 保留期清理（输入快照/阶段/事件/运行/日志/过期会话，保护活跃阶段）、脱敏加固（JSON/dict/多值 Authorization/crawler 同步）、权限边界（无效 Bearer 不回落服务 key、Nginx 仅同缺两 key 才回落、compose 默认空服务 key、jobs 管理员/服务 key）、ASGI 8MiB 流式/Content-Length 413、HTML 控制字符、health 聚合缓存、依赖许可与模型清单；全部安全测试去 xfail 真实通过 | `wp10-audit.md`、`wp10-fix-report.md`、`wp10-review*.md` |
| WP11 | 离线门禁与汇总完成；发布门禁部分阻塞 | 本报告 + 规范矩阵更新 + 计划证据索引 | `wp11-final-acceptance-report.md` |

## 3. 尚未执行/需业务或负责人批准（不得宣称达标）

> 说明：本节为 05:40 原始离线阶段清单，保留作历史记录；其中“人工金标准/价格表/生产发布”阻塞已由 2026-12-31 后续授权部分更新（单人参考 waiver、真实 LLM baseline 与生产费用遥测、1.2.0 发布/回滚），最新状态以 §6.6–§6.7 为准；“双标+仲裁规范签核”和未启用的规则/预算/outbox 等项目并不因此变为通过。

### 3.1 质量与成本验收（外部依赖）
1. **500+ 篇人工金标准**（≥50 来源、每层≥10、双人盲标+第三方仲裁+冻结 test）未提供；因此清洗≥95%、标注/分类≥90%、字段级抽取≥90%、价值分非劣门槛均**未验收**，WP5/WP6 评估脚本的合成自测 `acceptance_eligible=false`。
2. **真实冻结 LLM baseline 与 MC 报价**未执行；默认 `llm_pricing.json` 为空，真实 token/cost/cache hit/每篇成本未测量；启用金额硬预算前需业务提供经批准的价格表或用 attempt 硬上限。
3. **本地模型权重**（GLiNER2/UIE/中文小模型等）未下载、license/资源/离线包未核验；fastembed 的 bge 模型清单已记录 revision/sha 字段但未强制校验下载；WP6 rules/canary 未在真实流量观察一个业务周期。
4. **线上灰度/生产发布/回滚演练**未执行（计划明确需另行批准）；生产 `.env`/容器/数据库未改。生产灰度前应使用 SQLite `Connection.backup()` 备份并按 WP11 灰度方案观察质量/成本/延迟/队列/freshness/API P95。

### 3.2 性能与稳定性验收
1. **5000 条隔离 DB-only 基准**已由 WP8 完成（news 与 insight 列表/详情/筛选排序/第10页/批写/关键词/语义候选），但**正式 HTTP 20 并发**（登录平均≤3s、列表 20 并发 30 分钟平均≤1s、详情/全文检索 20 并发平均≤1s、要素抽取队列 100 平均≤5s）与**20 并发 2 小时混合稳定性**未执行，需隔离环境、固定时长与监控。
2. WP1 早期基准曾观察到 `search_keyword` P95 偏高（约 5–6s，HTTP/自动化层），WP8 的 DB-only 关键词 P95 为 46–53ms；两者口径不同，**尚未完成最终 HTTP 性能验收**，需在隔离磁盘/WAL/20 并发下复测并定位 HTTP 层开销。
3. **FTS5** 未默认引入（关键词 DB P95 远低于 300ms 触发条件；5k 库体积约 +69%，2 字中文需回退）；若 HTTP 验收显示关键词 P95 超 300ms 再按 P2 方案评估。
4. **freshness 平均≤30 分钟**与现有 scheduler 09:00/15:00（每日 2 次）不匹配；未改生产调度频率（需业务批准来源礼貌限速/容量/backpressure 与 SLA 口径）。
5. **旧 SQLite 版本/生产镜像**未验证（表达式索引要求 SQLite≥3.9，实测 3.50.4）；真实磁盘写放大/迁移锁时间未测。

### 3.3 客户端与设备验收
1. Android **真机/模拟器/仪器测试/后台恢复**未执行（无 `androidTest`、无设备截图/日志）；`JobsActivity` 仅 JVM 状态机/ViewModel 与编译/lint 证据；真实 Retrofit 204 未实测。
2. Web E2E 覆盖 P0 清单 95/96（缺 G10 job 提交 202：JobsView 当前只读，无提交表单）；仅 Chrome 桌面 1440×900 与移动 390×844，未跑 Edge、1920/2560、缩放 125/150%、真实 IME、读屏/axe；未与真实后端联调。
3. 未发布 APK/镜像；未提交/推送/创建 PR。

### 3.4 安全/保留期残余
1. 本地 gitignored `.env` 存在密钥形值（WP10 只读扫描，未回显、未进入 diff/测试产物/dist/客户端日志）；建议负责人按运维流程轮换/保管，本计划未触碰。
2. news 侧 `article_outbox`/`crawl_runs`/`archive_trash` 自动轮转未实现（游标重放/审计保留策略待业务确认）；insight 新表已纳入 prune。
3. 未做真实外网/DNS/付费 LLM/磁盘满/OS kill/Playwright 卡死/生产规模 DB 锁等故障注入；`MODEL_MANIFEST.json` revision/sha 未在 fastembed 下载时强制校验。
4. 预算硬限为请求前 DB 快照（并发在途可有限超限）；熔断与 query cache 为进程内状态（多 uvicorn worker 不共享）。

## 4. 关键开关与回滚路径（默认即安全）

- 阶段路由：`CLASSIFY/RELEVANCE/TAGS/VALUE_ENGINE_MODE=legacy|shadow|rules`（默认 legacy）；canary 来源/百分比关闭即回滚；`other` 价值分 deterministic 短路保持不变。
- 抽取：`EXTRACTION_ENGINE_MODE=legacy|shadow|hybrid`（默认 legacy；legacy 与旧实现 216+24 组输出 0 差异）。
- 队列：`STAGE_QUEUE_MODE=off|worker`（默认 off）；新表迁移为 additive；回滚先关 worker/开关，失败 stage 保留诊断，不删除用户数据。
- 输入/缓存：`STAGE_INPUT_BUDGET_MODE=legacy`、`STAGE_INPUT_NORMALIZE_MODE=off`（默认关闭）；阶段/query 缓存可 TTL=0 禁用或清理表；近重复仅提示不合并。
- 成本保护：`LLM_KILL_SWITCH`、预算软硬限/attempt 硬上限、熔断、`/v1/jobs/{id}/resume`；价格缺失时 hard 成本预算 fail-closed。
- 数据库：备份用 SQLite backup API；forward-fix 优先，禁止直接复制活动 WAL 文件；生产回滚需按负责人批准的备份/镜像流程。

## 5. 建议下一步（需负责人决策）
1. 批准并组织 **500+ 篇双人盲标/仲裁**与冻结 LLM baseline；用 WP5/WP6 评估脚本给出规范准确率/置信区间后，才能批准 rules/hybrid/shadow 灰度阈值。
2. 批准隔离环境执行 **20 并发 30 分钟/2 小时稳定性、HTTP 性能与 5000 条磁盘基准**，并处理 `search_keyword` HTTP 层 P95；决定是否引入 FTS5。
3. 明确 **freshness 30 分钟目标**与来源限速/调度频率；批准 news outbox/审计保留期策略。
4. 提供经批准的价格表/币种与真实 LLM 隔离观测预算；在灰度前完成生产 DB 备份、镜像回滚与数据兼容演练。
5. 授权 Android 真机/模拟器与 Web 完整浏览器矩阵验证（含 G10），以及本地模型权重 license/离线包审查。

**结论：** 代码与离线验收工作包 WP0–WP10 已实现、独立复核并全部通过当前离线门禁；WP11 的离线集成门禁通过。规范要求的 500 篇人工质量验收、完整 HTTP 并发/2 小时稳定性、freshness 30 分钟目标、真机验收与生产灰度/发布**尚未完成/未获授权**，不能对外宣称规范全项达标或已上线。

## 6. 用户授权后的补充验收进展（2026-12-31 12:25 更新）

### 6.1 500+ 样本与盲标资源（WP1，已完成自动化部分）
- 已抽取 **600 篇、覆盖 50/50 来源**，六类 66–172 篇，train/dev/test=347/120/133，按来源整组切分防泄漏；正文仅保存在受控本地 `.local/eval/gold/`，仓库仅脱敏 manifest/summary/标注指南/盲包模板。
- 工具：`tools/wp1_gold_collect.py`、`tools/build_annotation_packets.py`、`build_eval_manifest.py --min-per-source`；测试 `tests/tools/test_wp1_gold_collect.py`、`test_annotation_packets.py`，`pytest tests/tools` 71 passed；全量 877 passed（含当时并行新增）。
- 两套盲标包（annotator-a/b 各 600 行、独立打乱、隐藏模型输出/真实来源/split）与仲裁模板已生成，`annotation.status=pending`、`gold=null`、`human_gold_present=false`。**真实人工双标/仲裁尚未执行**（估算 110–180 人时），冻结 test 与规范质量指标仍需真实人工标注人员完成；不得以 AI 标签冒充 human gold。报告：`wp1-gold-collection-report.md`。

### 6.2 冻结 LLM baseline（WP1，后台续跑中）
- 冻结配置（不暴露值）：`group/freemodel`、temperature 0.1、timeout 60s、concurrency 4；prompt versions classify-445c8998 / relevance-689b7b53 / tags-af8090a7 / extract-48c3c185 / value-v2.1；配置与 17 个文件 SHA 记录在受控 `.local/eval/gold/baseline/config.json`。
- test split（133 篇）：**112/133 全阶段完成**；21 篇仅 extract 阶段上游 timeout（多轮有限重试后仍失败，保留 failure 不伪造）；classify 133 success、relevance 133 success、tags 119 success+14 other deterministic、extract 98 success+14 not_applicable(other)+21 failure、value 119 success+14 other deterministic。真实 API 尝试级累计（含重试）：provider 728 attempts（input 3,662,500 / output 673,366 / cache 2,775,744 tokens）+ estimated 458 attempts（失败无 usage，input 660,375 / output 0，已标 estimated）；latest avg latency 35.9s、p95 147.3s、max 180.8s。
- train+dev 后台 `--split all --concurrency 4` 续跑因上游 60s 超时吞吐低（每 9 分钟约 3 篇，预计剩余十余小时），已于 13:07 在 **train 125/347、dev 0/120** 处停止；test split 112/133 已完整保留，checkpoint 可续跑（见 `wp1-frozen-llm-baseline-report.md` 收尾记录）。规范最终质量指标仅使用冻结 test split，train+dev 为可选补充。
- 说明：真实人工 gold 尚未就绪，因此 baseline 尚无质量分数；train+dev 完成前不得宣称全部 600 篇 baseline 完成。

### 6.3 隔离性能与稳定性长测（WP11，全部完成且表 6 通过）
- 5000 条磁盘/WAL DB 基准（news+insight，seed 20261230）：列表 P95≤5.63ms（门限 200）、详情≤2.77ms（100）、筛选排序≤14.57ms（500）、全文检索≤36.99ms（300）、10 条批写≤6.91ms（2000）、第 10 页≤4.85ms（500），0 错误，EXPLAIN 命中索引。
- HTTP 20 并发短基准（8 worker + 本机 round-robin proxy，模拟生产 8 worker）：登录 mean 634ms（≤3s）、详情 137ms、全文检索 752.8ms（≤1s）、列表 124ms、混合 P95 511ms，错误率 0%；单进程全文检索 mean 7.15s（GIL 串行化）作为对比记录，生产等价容器 8 worker 达标。
- 公告列表 20 并发 30 分钟 soak：159,895 请求、0 错误、mean 225.1ms、P95 319.5ms、P99 415.1ms、RSS 斜率 +1.9MB/h、TCP 稳定 22、正确性 60/60。
- 抽取队列 100 条（fake LLM 20ms/mock，c=4）：100 条全部 complete（600 必需阶段 succeeded，embedding 无本地模型按设计 failed）；wall/100=225ms/条 ≤5s、extract 执行均值 335.8ms；一次性入队到完成均值 20.1s（排队占约 16s），该口径若按端到端含排队则不等同 ≤5s，报告已明确区分。期间发现并修复 `_claim_once` 饿死 bug（最小改动，独立复核 PASS，WP4 回归 45 passed）。
- 20 并发 2 小时 mixed：**877,564 请求、0 错误、7,200.47s 完整完成**；overall mean 164ms、P95 618.7ms、P99 1118ms；内存私有斜率 40.54MB/h、RSS 斜率 -52.32MB/h；句柄斜率 -3.48/h、首末差 -3.51；insight TCP established max 36、首末均值 36.00/35.05；错误率 first/second=0/0；SQLite busy probe insight 4/239（max wait 115.8ms），日志错误 0；正确性 238 轮/0 失败。SPEC-23 判定通过。

### 6.4 客户端矩阵验收（WP11，独立复核 PASS）
- Web：Chrome 159.0.8154.113 / Edge 159.0.4402.78；12 投影（Chrome/Edge × 1440×900/1920×1080/2560×1440/zoom125/zoom150/mobile 390×844）；共 462 用例：446 passed、11 flaky（重试后通过）、5 个时序/动画失败定向复跑全部通过；axe-core 4.14.1（MPL-2.0）可访问性检查修复对比度/ARIA/进度条标签/标题层级/分页 select 标签；Web 458 单测、typecheck、lint、build 通过；A13 改为确定性 promise gate 后 Chrome/Edge 各连续 2 次 4 passed。证据 96 PNG+12 runtime.json + axe/可访问性日志。全量 54.6 分钟原始结果被后续定向运行覆盖，已如实标注为重建摘要（未改写结果）。
- Android：**仅 AVD `xmsb`（`emulator-5556`，sdk_gphone64_x86_64，Android 15/API35，1080×2340@440，无物理真机）**；Espresso 6/6 OK（管理员登录/作业页生命周期/失败重试/degraded/404/详情清单/普通用户首页分类搜索详情收藏/退出清历史/401 清历史）；adb 验收脚本 43/43 步通过（含旋转、后台恢复、断网/504 超时恢复、深色模式、1.5× 字号等）；logcat FATAL 0、ANR 0；29 张截图（28 验收+1 debug failure 归档）；本地 mock 服务已绑定 127.0.0.1。
- 设备事件披露：早期子代理误将 `127.0.0.1:16384`（MuMuNxDevice）当作 xmsb，执行过 APK 安装/启动/输入/截图/UI dump/logcat/pm clear/pm grant 与 connected Espresso 测试；经核对端口/进程确认后立即停止，未操作 MuMu 进程/端口/配置目录，未卸载或清理 MuMu 上 APK/数据；旧证据已隔离至 `_invalid-mumu-127.0.0.1-16384/` 作废，全部有效 Android 证据来自 xmsb（1080×2340）；报告与复核附录已如实记录。

**更新结论：** 授权后的 500+ 样本采集、盲标包、冻结 baseline（test 完成，train+dev 续跑中）、隔离性能/稳定性长测（表 6 全部通过）、Web/Android 客户端矩阵（独立复核 PASS）均已完成或按计划运行。仍待完成：真实人工双标/仲裁与冻结 test（外部人工 110–180 人时）、baseline train+dev 全量完成、规范质量指标验收；生产灰度/发布仍需另行授权。

### 6.5 授权补充后的最终门禁复跑（2026-12-31 12:33）
- `E:\news-insight`：**888 passed in 161.08s**；`ruff check app tests tools` All checks passed；`mypy app tools` Success 74 source files；`tools/yaml_lint.py` all 2 YAML parsed。
  - 修复记录：`tools/run_frozen_baseline.py` 的 `_setup_logging` 原先把 `news_insight` 等 logger 全局设为 CRITICAL 且运行后不恢复，导致全量测试顺序中后续 `tests/test_wp6_routing.py` 的 caplog 断言失败（单测单独跑可通过）；已实现可逆恢复 `_restore_logging`（保存/恢复 logger 级别、propagate、handlers），`test_run_frozen_baseline.py + test_wp6_routing.py` 联合 28 passed，全量 888 passed；同时修复该工具 4 个 mypy 类型错误。
- `E:\news`：compileall exit 0；**Ran 607 tests OK (skipped=1)**；`SMOKE TEST PASSED`；`API SMOKE TEST PASSED`；`ruff check .` All checks passed（`pyproject.toml` ruff `extend-exclude` 增加 `docs/implementation-reports/evidence`，避免证据附件中的 Android 采集脚本被当业务代码扫描）；`mypy --no-incremental` Success 81 source files。
- `E:\insight-web`：`npm run test` **31 files / 458 tests passed**；typecheck/lint/build exit 0；A13 确定性修复后 Chrome/Edge 各 2 次 4 passed；E2E 97 条 + 12 投影矩阵 462 用例证据见 `wp11-client-matrix-report.md` 与 `evidence/wp11/`。
- `E:\androidapp`：`:app:testDebugUnitTest :app:lintRelease` BUILD SUCCESSFUL（JVM 22 类/142 tests，lint 0 Error/383 Warning）。
- `E:\news` / `E:\news-insight` 新增，**性能/稳定性长测**（`wp11-perf-stability-report.md`）：5000 条磁盘/WAL DB 基准全部低于表 5；20 并发 30 分钟 soak、HTTP 20 并发短基准、100 条抽取队列 mock、20 并发 2 小时 mixed（877,564 请求/0 错误/7200s，SPEC-23 通过）均已实测；报告与原始 JSON/CSV 位于 `.local/wp11/perf/`。
- 冻结 baseline：test split 最终 112/133 完整（21 篇 extract 上游 timeout 保留 failure）；train+dev 可选续跑已在 train 125/347、dev 0/120 停止（checkpoint 保留可续跑），见 §6.2。

### 6.6 单人参考标签与 WP5/WP6 对照（负责人 waiver，2026-12-31）
- 负责人提供的 `single-test-filled.jsonl`：test split **133/133** 填写完整、schema（unfrozen 诊断模式）0 错误；文件 `annotator_id=ai-codex`，负责人确认是其本人标注、AI 仅做录入/处理，并明确接受**单人参考口径**、不要求双人独立标注与第三方仲裁。因此该口径已有业务 waiver，但**不构成**规范要求的双人独立盲标+仲裁 human gold；评估工具仍标 `acceptance_eligible=false` / `final_report_eligible=false`（unfrozen、样本 133<500、来源 10<50 等）。
- 产物（受控本地 `.local/eval/gold/single-test/`）：`gold.single-ai.diagnostic.jsonl`、`baseline_test_predictions.jsonl`、`wp6_rules_candidate_predictions.jsonl`、`wp5_rules_legacy_extractions.jsonl`、`wp5_rules_v2_extractions.jsonl` 及对应评估 JSON/MD；汇总报告 `wp5-wp6-single-ref-eval-report.md`。
- WP6 阶段对照（冻结 LLM baseline vs rules 候选，n=133，均 100% 覆盖）：category acc 75.19% vs 44.36%（-30.83pp，macro F1 74.14% vs 44.72%）；industry acc 79.70% vs 55.64%（-24.06pp，macro F1 70.60% vs 40.58%）；relevance MAE 18.21 vs 28.84（±10 命中 60.90% vs 18.80%，Spearman 0.5847 vs 0.4611）；tags micro F1 41.41% vs 44.65%（precision 58.02% vs 46.22%，exact 4.51% vs 6.77%）；value_band acc 57.14% vs 23.31%（macro F1 56.57% vs 17.06%）。
- WP5 字段级抽取（54 字段、gold category 路由）：冻结 LLM baseline macro F1 **18.33%**（21 篇 extract 上游 timeout 计缺失，偏保守）；legacy rules **3.69%**；rules-v2 **6.22%**。
- **结论**：即使在单人参考口径下，rules 候选在分类/行业/相关性/价值分上仍显著弱于 LLM，抽取 rules-v2 也远弱于 LLM；**默认保持 legacy，禁止切换 rules/hybrid/canary 主路径**，仅允许继续 shadow 观察（本次生产灰度也未启用 shadow/queue）。

### 6.7 生产灰度、发布、回滚演练与价格表（2026-12-31，负责人授权）
- **价格表**：官方来源 <https://api-docs.deepseek.com/zh-cn/quick_start/pricing/>（DeepSeek-V4.1-Flash-1214 / `deepseek-flash`）；生产 `group/freemodel` 映射官方 **CNY 高峰价**：缓存命中 0.04、缓存未命中 2、输出 8 元/百万 tokens（空闲价为 50%，现有单一费率 schema 未实现分时/节假日，采用保守上界）。配置 `E:\newsdocker\v3\config\llm_pricing.deepseek-v4.1-flash.json` 只读挂载；预算阈值/attempt 上限均为 0（关闭）。
- **备份**：`E:\newsdocker\backups\wp11-release-20261231-144949`（SQLite backup API：news 7,254 篇/38,006,784 bytes/sha `ee8e460a…`；insight 967 篇/15,724,544 bytes/sha `ae8791d7…`；均 integrity ok、行数一致；Compose/.env 已备份且 `.env` 未修改）。
- **发布镜像**：`news-v3-insight:1.2.0`（`1c3d1ac30a53…`）、`news-v3-crawler:1.2.0`（`8550f3987e46…`）、`news-v3-web:1.2.0`（`e567a1a7b95b…`）；旧镜像 1.0.0/1.1.0 保留。隔离副本验证通过：news v12→v13（+5 表，数据不变）、insight 18→30 表（数据不变）、旧镜像在迁移后 DB 上回滚兼容；生产 15:00 左右完成切换，冒烟/登录/搜索/详情/健康/安全头/匿名 401 均通过（无凭据输出）。
- **回滚演练**：15:01:32 切回旧镜像（crawler 1.0.0 / insight 1.1.0 / web 1.1.0）验证旧接口、旧 Web、DB 表/行数完整（旧版无 `/v1/runs`、`/v1/articles/changes`、`/v1/stats/llm` 属预期），15:01:57 恢复 1.2.0 并重新通过冒烟；全程 scheduler 停止，无数据丢失。回滚套件 `docker-compose.rollback-1.1.0.yml`，证据 `rollback-drill.json`。
- **15:00 补跑**：scheduler 1.2.0 以 `catch_up` 补跑 15:00 slot（run `0669d6761347…`，15:02:42–15:10:37，exit 0，status partial，ok=219、duplicate=66、old=3、no_content=270、skip=6554、error=4；articles 7,254→7,601，ok 967→1,186；outbox pending=219，drain 关闭）。
- **真实生产 LLM 遥测（观察截至 15:14:43，批次仍在运行）**：分析 job `1631e89d…` 运行中；analyzed 967→1,012；`llm_attempts` 127 条（success 112、timeout 15，无 5xx/parse_failed/预算/熔断），input 186,473 / output 81,764 / cache 0 tokens；全部 CNY、`pricing_version=2026-12-31.deepseek-v4.1-flash-1214.peak-cny`；累计 **1.027058 CNY**（success 0.99413 + timeout 估算 0.032928；timeout 15 条 `cost_estimated=1` 如实标注，success 112 条使用 provider usage）；insight/crawler-api healthy、ERROR 计数 0。**后续 15:18 左右因真实上游大量超时触发熔断，job 转 `queued`/`circuit_open`，截至 15:21:52 未自动恢复（197 attempts：159 success/37 timeout/1 client_error 400；累计 1.58587 CNY；analyzed 1,029）**，需人工决定 resume；全批未完成，完整汇总见 `llm-cost-optimization-result-report-2026-12-31.md` §6–§7。
- **限制**：未启用 rules/shadow/hybrid/canary、stage queue、outbox drain、金额/attempt 预算；价格静态高峰价；旧栈容器未触碰；未 commit/push。新镜像 tar.gz 已归档到 `E:\newsdocker\v3\images\news-v3-{insight,crawler}_1.2.0.tar.gz` 与 `news-v3-web_1.2.0.tar.gz`（清单 `image-tars-1.2.0.json`）。完整证据与后续观察项见 `wp11-production-rollout-report.md`。


