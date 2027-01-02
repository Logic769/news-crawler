# WP11 最终验收报告（2027-01-01）

- **任务**：WP11 质量基线、完整测试与最终验收；Timeline `tree=tree-3415291689184691`；本报告对应 shared task `task-40`（另关联 `wp11-acceptance`、`wp11-quality`、`wp10-report`）。
- **编制时间**：2027-01-01（Asia/Shanghai）；数据时点：本报告引用最新落盘证据的截止时点约为 2027-01-01 03:35（其中 WP9 真实隔离契约复跑完成于 03:31:24，Web E2E 修复后复跑完成于 03:29:39）。
- **范围与边界**：本报告仅汇总并核对既有工作区/证据与最新报告，只写本报告与《WP11 规范追踪矩阵（2027-01-01）》，未修改业务代码/测试/配置，未 commit/push，未连接 Android 设备，未访问/修改生产容器、配置或数据库。四仓库仍为未提交工作区（HEAD：`E:\news` `ab3f4fd`、`E:\news-insight` `2a4c55c`、`E:\insight-web` `397533e`、`E:\androidapp` `97fbf75`）。
- **证据口径**：数字均来自实际命令输出、机器结果 JSON 或专项报告；未能复跑/未授权/仅模拟/仅单测覆盖的项目明确标为未验证或残余，不把部分、模拟或未授权项写成通过。

---

## 1. 执行摘要

### 1.1 总体结论

**当前工作区的自动化门禁、隔离集成与 AVD 验收证据整体达到“可交接的工程完成度”，但不构成规范全项验收通过，也不构成生产验收通过。**

1. **自动化门禁在工作区全绿**：crawler 691 tests OK（skipped=1）+ compileall/smoke/api_smoke/ruff/mypy 全过；insight 1102 passed + ruff/mypy(83)/YAML 全过；Web Vitest 41 files/612 tests、typecheck、只读 ESLint/stylelint、build 全过，Playwright 115 passed（修复两处 E2E 测试夹具/日期基准后）；Android JVM 34 suites/218 tests、lint 0 errors/382 warnings、Espresso 6/6、AVD xmsb 真实 staging UI 28/28、logcat FATAL/ANR 0。
2. **隔离集成通过**：WP2 跨服务真实隔离 E2E 236/236；WP9 真实隔离 API 契约在修复 401 `WWW-Authenticate` 后复跑 434/434；WP10 备份副本迁移/幂等/旧镜像兼容/回滚 70/70。上述均为隔离临时 DB/回环端口/合成数据，非生产。
3. **生产恢复只完成“可授权范围内的一步”**：生产 `analyzed=1029`、`embeddings=1029/1029`（缺 0）、`llm_attempts=199`、累计费用 `1.630702 CNY`；但目标分析 job 仍 `queued/circuit_open`、`157` 篇 `ok` 未分析、`outbox 219 pending`、生产镜像仍 `1.2.0`（构建于 2026-12-31 14:51，早于 WP1/后续修复，未部署当前工作区新代码）。恢复尝试新增 2 次成功 LLM 调用但 `analyzed` 未增加（旧镜像暂停路径未持久化已完成结果）。
4. **真实模型/性能风险未关闭**：真实 BGE 模型/ONNX 并发无错误（0 errors/0 mismatch），但 5k 真实语义基准中 rerank P50 约 1.95s、hybrid P50 约 4.55s，显著超过 300ms 目标；每个加载双模型的 uvicorn worker 工作集约 1.5GB。不得用历史 fake 向量/假 rerank 数字代表真实部署。
5. **供应链 SCA 有未修复项**：已落盘基础镜像 digest/依赖锁/SBOM/模型清单/运行时 fail-closed 校验；OSV 扫描仍命中 insight `pillow` MEDIUM（无已发布修复）、news `lxml` HIGH（修复版本 6.1.0 未升级）、Web 17 项（含 1 CRITICAL、5 HIGH，`echarts` XSS 属运行依赖）、Android 0。完整 Docker 构建未执行，生产 1.2.0 镜像内未保留 `MODEL_MANIFEST.json`。
6. **质量门槛仍阻塞**：600 篇/50 来源样本已采集但 23 个来源可用量 <10、类别×时间部分交叉格 <10；仅 133 篇单人参考标签（已获业务 waiver 接受单人参考口径），但工具输出仍 `acceptance_eligible=false`/`final_report_eligible=false`；单参考诊断下分类 75.19%/79.70%、价值分 57.14%、抽取 macro F1 18.33%、rules-v2 11.57%，均低于规范 90%/95% 门槛，没有规范双人独立盲标+仲裁的冻结 gold，也没有正式甲方签核。
7. **多项规范强制项未验证/未满足**：2h mixed 之后的当前代码/生产等价重建未跑；真实 Nginx/HTTP2、TalkBack、物理真机/多品牌/移动浏览器、Wi-Fi/5G、真实多 worker 共享状态、OS 冷缓存、账号删除/导出、许可证法务审查等仍未完成。

### 1.2 关键结论一句话

> 工程实现与隔离验证完成度高，工作区自动化门禁全绿；**验收结论为“有条件通过工程门禁、未通过规范全项验收/生产上线验收”**。任何上线、灰度、保留期清理、CVE 升级、质量门槛豁免及 rerank 开关均需负责人按第 10 节批准，不得将本报告视为生产变更授权。

---

## 2. WP0–WP11 逐项状态表

> 说明：WP 编号按交接计划 `E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md` 定义。表中“独立审查”结论以对应审查/复核报告最终结论为准；所有证据路径相对于 `E:\news\docs\implementation-reports\`（另有绝对路径注明）。

| WP | 范围 | 实现状态 | 独立审查结论 | 关键证据路径 | 未完成/阻塞/残余 |
| --- | --- | --- | --- | --- | --- |
| WP0 | 工作区保护、现状核对、PDF 规范追踪 | 完成基线、矩阵与开放问题清单 | 基线/矩阵（无独立审查项）；关键事实已被后续证据更新 | `wp0-baseline-report.md`、`system-ux-baseline.md`、`wp0-system-ux-spec-matrix-2026-12-31.md`、`wp0-open-issues-2026-12-31.md`、`wp0-spec-traceability-matrix.md` | 规范 PDF 已读 14 页文本层（SHA-256 `24ca1b67…078fd`）；未做逐页图像 OCR/甲方签核；旧矩阵中 OPEN-01..16 多数仍为生产/人员/设备待办 |
| WP1 | 数据可见性与分析恢复路径（insight） | 已实现 reconciliation、embedding health/补偿、搜索覆盖/回退字段、job recovery 视图与默认关闭自动恢复 | **PASS**（原 2 Must+Should 修复后复审；`wp1-review.md` §10） | `wp1-implementation-report.md`、`wp1-review.md`、`wp1-reconciliation-report.md`、`wp1-gold-collection-report.md`、`wp1-frozen-llm-baseline-report.md`、`wp1-production-recovery-2027-01-01.md` | 自动化 PASS；规范 gold 阻塞。生产恢复后仍有 157 篇 ok 未分析、219 pending、job 仍 queued/circuit_open、生产未升级新镜像/未迁移新列；自动恢复默认关闭；gold 仅 133 篇单人参考 |
| WP2 | crawler outbox seq/真实字节分批/413 二分/dead-replay/readiness 门禁 + insight 接收端 seq 状态机/capabilities/readiness | 已实现；crawler schema v14；接收端 v2 seq 状态机与 413/重放 | **PASS**：crawler 审查四轮（M1–M5 关闭，`wp2-crawler-review.md` §9.6）；insight 复审 PASS（M1+S1–S6 关闭，`wp2-insight-review.md` §8） | `wp2-seq-413-contract.md`、`wp2-crawler-implementation-report.md`、`wp2-crawler-review.md`、`wp2-insight-implementation-report.md`、`wp2-insight-review.md`、`wp11-integration-e2e-report.md` §1/§3、`E:\news\.local\wp11-integration\runs\wp2-20270101-021338\results.json` | 隔离 E2E 236/236 通过；2×5MiB 拆批、真实 timeout/5xx/429/401 注入仅在仓库单测覆盖；API replay 写入默认关闭（仅 CLI 实际 replay/API dry-run 验证）；生产 `OUTBOX_DRAIN_ENABLED` 关闭、219 pending、ingest_events=0 |
| WP3 | 持久分析队列/作业状态与 LLM 韧性（WP3 insight 侧；另 WP3 crawler 侧 run ledger/outbox 已由 WP2 v14 演进） | 已实现 stage state model、heartbeat/reaper、共享并发租约、预算预留/结算、持久熔断、计量与 prune；crawler v13 ledger/changes/runs 已落地并被 WP2 升级到 v14 | **PASS**（第二轮：M1–M3 修复，S1–S6/S8 关闭；`wp3-review.md` §8.4）；crawler 侧复核 PASS（`wp3-crawler-review-addendum.md`）；insight 侧 M1–M4 修复复核 PASS（`wp3-insight-review-addendum.md`，其入口为更早 WP3 阶段） | `wp3-implementation-report.md`、`wp3-review.md`、`wp3-crawler-report.md`、`wp3-crawler-review.md`、`wp3-crawler-review-addendum.md`、`wp3-crawler-fix-report.md`、`wp3-insight-review-addendum.md` | 生产 `STAGE_QUEUE_MODE=off`、五引擎 `legacy`、`stage_cache=0`；真实多 worker/真实 provider 长压测未做；S7（worker 模式 ingest 是否按 queue lag 拒绝）仍待负责人确认；R1–R4 非阻断边界保留 |
| WP4 | LLM 降本、要素抽取与模型评估（不绕质量） | 54 字段规则抽取/评估工具、本地模型准入门与运行时校验、span 映射修复完成 | **PASS**（M1/M2 及 S1–S10 复核；`wp4-review.md` §10、`wp4-implementation-report.md` §9） | `wp4-implementation-report.md`、`wp4-review.md`、`wp5-wp6-single-ref-eval-report.md`、`wp4-local-model-gate.md`（insight 仓库） | 质量门槛阻塞：分类/行业/相关性/价值分/rules 均未达 ≥90%；无规范双人 gold；baseline test 112/133（21 篇 extract timeout 保留失败）、train 125/347、dev 0/120；本地模型无候选通过准入、未下载/未入镜像；stage rules 低置信回退未实现（S6 明确阻塞） |
| WP5 | 阶段缓存、输入预算、向量/查询缓存与 embedding 可恢复补偿 | 已实现缓存键含路由/canary/上游依赖、分段可回溯 span、共享查询缓存口径修正、embedding 失败状态/补偿 | **PASS**（M1–M3 与 Should 修复；`wp5-review.md` §10.5；后续 addendum PASS） | `wp5-implementation-report.md`、`wp5-review.md`、`wp5-review-addendum.md`、`wp1-production-recovery-2027-01-01.md` | 生产缓存开关虽开但 `stage_cache=0`、legacy 路径未走 stage cache，生产缓存收益未量化；生产 1.2.0 没有 WP1 的 `embedding_backfill_state`/新 CLI；语义补偿只做了 62 条历史缺口的本地 CLI 回填；无多进程共享缓存压测 |
| WP6 | 检索与 API 热路径、分页/语义/索引一致性 | 已实现候选预筛/NumPy 矩阵乘、分页稳定 tie-break、语义候选/截断语义、锁与加载修复；真实模型基准完成 | **PASS**（最终 `wp6-review.md` 复审判定 PASS；`wp6-review-addendum.md` PASS；stage-routing 早期 6 Must 已关闭） | `wp6-implementation-report.md`、`wp6-review.md`、`wp6-review-addendum.md`、`wp6-review-stage-routing-2026-12-31.md`、`wp6-real-model-benchmark-report.md` | FTS5 未引入（50k+ keyword P95 超 300ms 风险）；真实 rerank/hybrid 超 300ms；每 worker ~1.5GB；生产 1 worker + keyword，无真实模型并发/多 worker 验收；真实语义质量（P/R/nDCG）未评估 |
| WP7 | Web 用户操作、状态反馈与页面设计 | 已实现核心七态、请求取消/单飞、收藏/历史对账、作业权限态、搜索截断、详情 TOC/焦点、首页分块、stylelint 修复、拆包与冷缓存优化 | **PASS**（首轮 4 Must 关闭后复审 PASS；`wp7-web-review.md` §8/§9） | `wp7-web-implementation-report.md`、`wp7-web-review.md`、`wp11-final-gates-news-insight-web.md`、`E:\news\.local\wp11-gates\web-e2e-afterfix.log`、`E:\insight-web\e2e\.artifacts\results.json` | 最终 Vitest 612 / E2E 115 passed（全 mock）；真实隔离后端 Web E2E 未跑；G10 最小提交 UI 由 WP9 补充并仅 Vitest/单测覆盖，未做真实 202 联调；完整 12 投影矩阵原始全量结果丢失（现存重建摘要，446 passed/11 flaky/5 failed 有定向复跑）；真实 Nginx/HTTP2/弱网/TalkBack/坐标缩放真机未做；Home 待办/分类空态区块按既有 P0 兼容保留 |
| WP8 | Android 用户操作、导航、恢复与可访问性 | 已实现统一 UiStateKit、收藏 pending-page/服务端 removed 对账、搜索下界、作业单飞/恢复、通知对账、历史单写、首页分块、管理员权限态、长正文缓存与滚动位置 | **PASS（仅代码级+JVM 门禁范围，非设备/真实后端签核）**（`wp8-android-review.md` §7.5）；AVD/staging 验收见 `wp11-android-avd-report.md` | `wp8-android-implementation-report.md`、`wp8-android-review.md`、`wp11-android-avd-report.md`、`E:\news\.local\wp11-android-avd\acceptance-results.json`、`junit-summary.json`、`lint-summary.json` | JVM 34 suites/218 tests，lint 0 errors/382 warnings（warnings 未清零）；Espresso 6/6（仅修改 androidTest 测试漂移后）；AVD xmsb staging 28/28，FATAL/ANR 0；无物理真机、TalkBack 实际朗读、高对比度/键盘/真实飞行模式/真实 30s 超时；管理员 403/401 UI 只读态未完成（仅 API 层 403/401）；无真实 LLM/embedding/生产后端；release APK/签名未构建 |
| WP9 | 跨客户端 UI/API 契约、批量操作 API、幂等与同步策略 | 后端 v2 契约/批量删除/幂等/历史单写/管理员用户幂等完成；Web/Android 客户端接入并修复多轮审查项 | **PASS**：后端复审 PASS（`wp9-backend-review.md` §8.5）；客户端第三轮复审 PASS（`wp9-clients-review.md` §10）；Web 客户端修复记录见 `wp9-web-client-report.md` | `wp9-contract-design.md`、`wp9-contract-v2/`、`wp9-backend-implementation-report.md`、`wp9-backend-review.md`、`wp9-web-client-report.md`、`wp9-android-client-report.md`、`wp9-clients-review.md`、`wp11-integration-e2e-report.md` §3、`E:\news\.local\wp11-integration\runs\wp9-20270101-033100\results.json` | 真实隔离 API E2E 434/434（原 F1 登录 401 缺 `WWW-Authenticate` 已在 `app/wire.py` 统一修复）；残余：管理站点写不接 Idempotency-Key（重复为上游 409，非重放）；`POST /v1/analyze`、通知等未全面幂等；部分 500/409/429/503 故障夹具仅在仓库测试注入，未在真实 uvicorn 服务级注入；搜索 live 截断未触发（5 篇小数据）；Web 真实后端联调未跑；Android 无作业提交 UI、管理员写 CRUD 未在 staging 真实联调 |
| WP10 | 性能、稳定性、隐私、保留期与部署/供应链 | 安全审计修复/保留期/422 脱敏/health 收敛/可信代理/供应链 digest+lock+SBOM+模型清单+CI 校验完成；生产 1.2.0 发布与回滚演练完成（12-31） | **PASS（分项）**：旧综合安全复核 PASS（`wp10-review-final.md`）；insight 安全修复复审 PASS（`wp10-insight-review.md`）；crawler 安全 R3 复审通过（`wp10-crawler-review.md` §9）；供应链无独立审查章节但已由门禁/测试验证 | `wp10-audit.md`、`wp10-audit-plan.md`、`wp10-review.md`、`wp10-fix-report.md`、`wp10-review-final.md`、`wp10-insight-fix-report.md`、`wp10-insight-review.md`、`wp10-crawler-fix-report.md`、`wp10-crawler-review.md`、`wp10-supply-chain-insight-report.md`、`wp10-supply-chain-client-report.md`、`wp10-sca-results.json`、`wp11-production-rollout-report.md`、`wp11-integration-e2e-report.md` §2 | 未修复 CVE：lxml HIGH、Web 17 项（1 CRITICAL/5 HIGH 等）、pillow MEDIUM（无修复版本）；完整 Docker build 未执行、锁定依赖容器内 pytest 未跑；生产 1.2.0 镜像缺模型清单（WP6 基准发现）；news constraints 未 `--require-hashes`；Web `Dockerfile.value-v2` 未固定 digest；Android dependency verification 未启用；保留期窗口未获批准/未自动应用到 news outbox/runs/archive_trash；账号删除/导出未实现；生产仍 1.2.0 未部署当前代码；2h mixed 重建未跑 |
| WP11 | 质量基线、完整测试、最终验收 | 门禁、隔离 E2E、AVD、真实模型基准、生产恢复、供应链 SCA 证据汇总；本报告与规范矩阵产出 | 无独立审查（本报告为汇总）；所引用子报告/审查见上 | `wp11-final-gates-news-insight-web.md`、`wp11-integration-e2e-report.md`、`wp11-android-avd-report.md`、`wp11-perf-stability-report.md`、`wp11-client-matrix-report.md`、`wp11-client-matrix-review.md`、`wp11-production-rollout-report.md`、`wp6-real-model-benchmark-report.md`、`wp1-production-recovery-2027-01-01.md`、本报告、`wp11-spec-traceability-2027-01-01.md` | 规范签核未完成；工作区未提交/未发布；未执行项见第 8 节；生产/灰度/保留/CVE/gold/rerank 决策待负责人批准 |

---

## 3. 最终门禁实际数字（2027-01-01 复跑）

> 证据总入口：`E:\news\.local\wp11-gates\`（原始 stdout/stderr、退出码、耗时、结果 JSON、失败截图/trace 副本）、`E:\news\docs\implementation-reports\wp11-final-gates-news-insight-web.md`。全部命令前清空大小写代理变量；insight pytest 在 Python 进程内再次清 proxy。

### 3.1 crawler（E:\news）

| 门禁 | 实际结果 | 证据 |
| --- | --- | --- |
| compileall | exit 0 | `crawler-final-compileall.log` |
| unittest（最终态） | **Ran 691 tests / OK (skipped=1)**，exit 0（65.86s wall） | `crawler-final-unittest.out.log` / `.err.log` |
| smoke | `SMOKE TEST PASSED`，exit 0 | `crawler-final-smoke.out.log` |
| api_smoke | `API SMOKE TEST PASSED`，exit 0（stderr 内 `RuntimeError: boom` 为主动负例） | `crawler-final-api-smoke.out.log` / `.err.log` |
| ruff | `All checks passed!`，exit 0（上游供应链文件修复后复验；初次 3 errors 已消除） | `crawler-recheck-ruff.out.log` |
| mypy | `Success: no issues found in 89 source files`，exit 0（初次 7 errors 已消除） | `crawler-recheck-mypy.out.log` |

### 3.2 insight（E:\news-insight）

| 门禁 | 实际结果 | 证据 |
| --- | --- | --- |
| 全量 pytest | **1102 passed in 403.48s (0:06:43)**，0 failed/0 skipped，exit 0 | `insight-pytest.out.log` / `.err.log` |
| ruff | `All checks passed!`，exit 0（`ruff check app tests tools` 与 `ruff check .` 均过） | `insight-ruff.out.log`、`insight-ruff-all-extra.out.log` |
| mypy | `Success: no issues found in 83 source files`，exit 0 | `insight-mypy.out.log` |
| YAML lint | `all 2 YAML files parsed`，exit 0 | `insight-yaml-lint.out.log` |
| 附加 compileall | `python -m compileall -q app tests tools` exit 0 | `insight-compileall-extra.out.log` |
| 供应链/模型定向 | `40 passed in 3.30s`，exit 0 | `insight-supplychain-targeted.out.log` |

### 3.3 Web（E:\insight-web）

| 门禁 | 实际结果 | 证据 |
| --- | --- | --- |
| Vitest | **Test Files 41 passed (41)；Tests 612 passed (612)**，exit 0 | `web-vitest.out.log` |
| typecheck | exit 0 | `web-typecheck.out.log` |
| 只读 ESLint（无 `--fix`） | exit 0，0 error/0 warning | `web-eslint.out.log` |
| 只读 stylelint | exit 0，0 error（WP0 基线 16 errors 已消除） | `web-stylelint.out.log` |
| build | exit 0；`2466 modules transformed`，`built in 1.94s`；dist 80 文件前后 SHA-256 逐文件一致（0 变化） | `web-build.out.log`、`dist-before/after.tsv`、`dist-diff.txt` |
| Playwright E2E（首次门禁） | 115 条：**113 passed / 2 failed**（C07 跨年日期基准；WP7-A11Y-PROFILE 未 mock 批删接口），exit 1 | `web-e2e.out.log`、`web-e2e-results-full.json` |
| Playwright E2E（修复后复跑） | **115 passed (3.1m)**；Playwright `results.json` stats：`expected=115, unexpected=0, skipped=0, flaky=0` | `E:\news\.local\wp11-gates\web-e2e-afterfix.log`、`E:\insight-web\e2e\.artifacts\results.json` |

说明：首次两处失败根因均在 E2E 测试夹具/日期基准（`p0-home.spec.ts` 的 fake clock 与 `atDay(0)` 真实日期不一致；`wp7-a11y.spec.ts` 只 mock 逐条 DELETE 未覆盖 `POST /api/v1/me/favorites/batch-delete`）。Web owner 修正两处 `e2e/*.spec.ts`（mtime 2027-01-01 03:26）后复跑 115 passed；未以修改产品逻辑或放宽产品断言掩盖失败。

### 3.4 Android（E:\androidapp）

| 门禁/验收 | 实际结果 | 证据 |
| --- | --- | --- |
| JVM 单测 + lintRelease | **34 suites / 218 tests / 0 failures / 0 errors / 0 skipped**；lintRelease **0 errors / 382 warnings**；exit 0 | `E:\news\.local\wp11-android-avd\junit-summary.json`、`lint-summary.json`、`android-final-gate.log` |
| Espresso（mock 目标） | 首次 4/6（2 条测试等待/文案断言漂移），仅修改 `androidTest` 后 `connectedDebugAndroidTest` 复跑 **6/6 通过**（0 skipped） | `connected-androidtest.log`、`connected-results/TEST-xmsb(AVD) - 15-_app-.xml` |
| AVD xmsb staging 真实隔离后端 UI | **28/28 脚本断言通过**（登录/首页分块、搜索下界、详情/收藏/历史单写、收藏失败重试、通知已读对账、普通用户 401 清会话、管理员作业恢复、横竖屏、进程重建、1.5× 字体、深色模式） | `E:\news\.local\wp11-android-avd\acceptance-results.json`、`acceptance-run.log`、`acceptance-tail*.log` |
| logcat | staging `FATAL EXCEPTION 0`、`ANR in com.xmsb.app 0`；Espresso 复跑同样 FATAL 0/ANR 0 | `logcat-staging-summary.txt`、`logcat-espresso-fixed-summary.txt` |
| 设备边界 | 仅 AVD `xmsb`（sdk_gphone64_x86_64 / Android 15 API35 / 1080×2340@440），无物理真机；MuMu 未被本阶段操作；模拟器已关闭并确认无残留进程 | `device-info.txt`、`shutdown-confirm*.txt` |

**Android 未完成项**：管理员 403/401 的 UI 只读态未完成（J 阶段，`30-admin-403-denied`/`31-admin-401-login` 截图不存在；仅完成 API 层普通用户 403 与无凭据 401 核验）；未做 TalkBack 实际朗读、高对比度、键盘、真实飞行模式/真实 30s Socket 超时；语义检索因 `EMBEDDING_BACKEND=none` 走关键词回退；无真实 LLM 调用；未执行 release 构建/签名。

### 3.5 隔离集成（非生产）

| 验证域 | 实际结果 | 证据 |
| --- | --- | --- |
| WP2 跨服务 E2E（crawler outbox→隔离 insight） | **236/236 通过**（seq 顺序/乱序/superseded/duplicate/conflict、413 二分、单条 dead 不连带、replay 幂等零新增业务效果、readiness fail-closed、scheduler 门禁） | `E:\news\.local\wp11-integration\runs\wp2-20270101-021338\results.json`；报告 `wp11-integration-e2e-report.md` §1 |
| WP9 真实隔离 API 契约 E2E | 首轮 433/434（F1：登录失败 401 缺 `WWW-Authenticate: Bearer`）；修复 `app/wire.py::http_error` 后复跑 **434/434** | `E:\news\.local\wp11-integration\runs\wp9-20270101-033100\results.json`（`summary: total 434, passed 434, failed 0`）；首轮 `runs\wp9-20270101-020242\results.json`；修复记录 `wp9-backend-implementation-report.md` §9 |
| WP10 备份副本迁移/幂等/旧镜像兼容/回滚 | **70/70 通过**；crawler v13→v14 additive，insight 30→39 表，旧镜像 1.2.0 可读新副本，回滚副本校验一致 | `E:\news\.local\wp11-integration\runs\wp10-20270101-021251\results.json`；报告 §2 |
| 补充定向回归 | insight 定向 87 passed；crawler 定向 49 tests OK；回环端口无残留 | `E:\news\.local\wp11-integration\logs\` |

隔离集成边界：`LLM_API_KEY=""`、`LLM_KILL_SWITCH=1`、`EMBEDDING_BACKEND=none`、`NEWS_SOURCE_MODE=demo`、合成数据、127.0.0.1 临时端口、临时 DATA_DIR；无真实付费 LLM/embedding、无生产读写；未启动独立常驻 `python -m app stage-worker` 进程（readiness worker 为进程内 StageWorkerPool）；旧镜像只做 DB init/count 冒烟，未启动旧镜像 HTTP 服务。

---

## 4. 生产恢复结果与残余（2027-01-01 01:37–01:47）

> 授权与边界：用户已授权“生产数据恢复”，含通过 SQLite Online Backup API 备份生产库、恢复暂停分析 job、之后用本地 embedding 补偿。实际生产写操作仅有：① 只读备份；② 单次 `POST /v1/jobs/1631e89d…/resume`（HTTP 202）；③ 容器内 `python -m app backfill-embeddings --limit 100 --batch 16`。未改配置/镜像/容器/DB schema，未启用 drain/stage worker，未二次 resume。证据：`wp1-production-recovery-2027-01-01.md`、`E:\news\.local\wp-recovery\`、`E:\newsdocker\backups\prod-recovery-20270101-014105\`。

| 指标 | 恢复前 | 恢复后 | 变化/说明 |
| --- | --- | --- | --- |
| news.db `articles` | 7,601（ok 1,186 / old 5,568 / duplicate 496 / no_content 351） | 7,601（同分布） | 生产 news.db 未写入（大小/mtime 不变） |
| insight `analyzed_articles` | 1,029 | 1,029 | 0（resume 未提交任何新分析文章） |
| insight `article_embeddings` | 967 | **1,029** | **+62**（`BAAI/bge-small-zh-v1.5` / dim 512） |
| analyzed 无 embedding | 62（other 53 / industry_policy 5 / project_application 4） | **0** | 补偿 `embedded=62, skipped=967, failed=0, remaining=0`，exit 0 |
| `analysis_jobs` 目标 job | queued / circuit_open | **仍 queued / circuit_open** | `retry_after_at=2026-12-31T17:43:48Z`，finished_at NULL；resume 后 run id=6 再次因 `LLMCircuitOpen` 暂停，scanned=1000 / analyzed=0 / skipped=843 / errors=1 |
| `llm_attempts` 总数/费用 | 197 / 1.585870 CNY | **199 / 1.630702 CNY** | +2 次 success（+0.044832 CNY）；input/output tokens +8,588/+3,457；cache tokens 0 |
| 新增生产尝试产出 | — | analyzed +0 | 旧镜像（1.2.0）暂停路径未持久化已完成文章结果；继续 resume 存在再次计费无产出风险 |
| `ok` 未分析 | 157 | **157** | news ok 1,186 − analyzed 1,029；reconcile-health 报告 `crawler_ok_not_analyzed=157`、`outbox_pending_not_analyzed=157` |
| `article_outbox` pending | 219 | **219** | attempts 全 0；`OUTBOX_DRAIN_ENABLED` 仍关闭；insight `ingest_events=0` |
| 生产镜像 | 1.2.0（crawler/insight/web） | **仍 1.2.0** | `news-v3-insight:1.2.0` 构建于 2026-12-31T06:51:35Z（+08 14:51），早于 WP1 及后续修复；容器无 WP1 新 CLI（`embedding-health`/`reconcile-health`）、insight 库无 `embedding_backfill_state`；未部署当前工作区新代码 |
| 备份/校验 | 无本次恢复前备份 | 备份已完成并复验 | `news.db` 44,576,768 B sha256 `008e1ab0…92ed8f`；`insight.db` 17,362,944 B sha256 `8d0f6cbb…38fdf2`；均 `integrity_check=ok`、全表行数与源一致；`all_ok=true` |

**生产残余风险**：
- 目标 job 仍 `queued/circuit_open`，没有自动恢复（旧镜像无该协议）；上游超时仍可能触发熔断；需负责人决定升级镜像/上游排查/是否再次有界 resume。
- 生产仍有 157 篇 ok 未分析与 219 条 pending outbox；新代码中的 outbox seq/v2/413、WP1 自动恢复、WP3/WP5 缓存/队列均未在生产启用。
- 生产库 schema 仍 news `user_version=13`、insight `user_version=2`（30 业务表）；当前代码的 additive 迁移（news v14、insight 39 表）只在副本验证（70/70），未在生产执行。
- 当前 1.2.0 镜像内 `/app/models` 无 `MODEL_MANIFEST.json`、无 revision/sha 环境变量（WP6 基准只读核实）；模型运行期哈希强校验只有把新代码重新构建进镜像才生效。

---

## 5. 真实模型 / ONNX 并发结果与性能风险

> 证据：`wp6-real-model-benchmark-report.md`、`E:\news\.local\wp6\real_model\`（`load_check.json`、`bench_micro_core.json`、`bench_threads_*.json`、`search_sanity.json`、`embeddings_meta.json`）。未触碰生产；权重从本地生产镜像只读提取到离线缓存。

| 项目 | 实测结果 | 风险/说明 |
| --- | --- | --- |
| 真实模型加载 | `LocalModelRuntime.load()` `available=True`、rerank 可用；加载 4438ms；工作集 46.83MB→**1513.23MB**（峰值 1996MB）；embed 512 维、L2=1.0、重复调用逐位一致；rerank 政策文档 0.999 / 无关体育 0.000037 | 每个 uvicorn worker 若加载双模型约需 **1.5GB+**；生产默认单 worker，扩容需按进程计内存 |
| 并发正确性（1/2/4/8/16 线程） | 同模型 ONNX 最大并发严格 1；embed↔rerank 跨模型最大并发 2（观测重叠 10–14 次）；5 档×3 模式 **0 mismatch / 0 error**；60s 8 线程压力 476 次真实调用 **0 错误/0 mismatch**，内存稳定（峰值 1997MB） | 锁行为符合设计；小样本无锁 raw 探针（最多 8 调用）不足以支持去锁，生产保留同模型串行锁 |
| 5k 真实文档向量 | 5000/5000 成功、失败 0、范数异常 0；耗时 315.7s，吞吐 15.84 docs/s；覆盖率 1.0、孤儿向量 0 | 仅隔离合成 5k 数据集、Windows 本机 CPU；未在 Linux 容器/生产磁盘/OS 冷缓存测 |
| 检索延迟（真实模型，threads=4） | keyword baseline P50 95.86ms；semantic_no_rerank P50 **47.10ms**/P95 50.37ms；semantic_filtered P50 7.88ms；semantic_with_rerank P50 **1953.62ms**/P95 1960.90ms；semantic_hybrid P50 **4552.32ms**/P95 4779.31ms；query cache 冷/热 P50 49.53/45.09ms（热 0 次模型调用） | **rerank/hybrid 明显超过规范 300ms，且超过 1s API 目标**；与历史 fake 向量基准（rerank P50 55.7ms）不可同日而语；不得用 fake 数字代表真实部署 |
| 线程配置 | threads=8 最快（embed_batch8 P50 117ms、rerank_2docs 163ms）；默认 threads=4 约慢 1.5×；threads=16 争用回退 | 生产未改 `LOCAL_MODEL_THREADS`；可选 8 线程或默认关闭/按需 rerank 需负责人决策 |
| 查询缓存 | 冷缓存每次实际 embed 1 次；热缓存 0 次模型调用、命中子延时 P50 0.174ms；共享 SQLite 缓存清本地缓存后仍 0 次调用；短查询真实 embed 仅约 4ms，5k no-rerank 端到端仅节省约 4–5ms | 缓存对重模型/跨 worker 更有价值；真实部署若开 rerank，重排成本才是主导 |
| 供应链缺口 | 1.2.0 镜像 `/app/models` 无 `MODEL_MANIFEST.json`、镜像 Env 无 revision/sha；运行期 `LocalModelRuntime.load()` 当时不校验哈希（仓库新代码已补清单+校验，但未构建进生产镜像）；离线缓存无 LICENSE/模型卡文件 | 模型许可仅为元数据证据；需重新构建镜像并做完整构建/加载验证 |

**决策项**：是否默认开启 rerank、候选 K（`rerank_max_per_category`/文档数）、线程数、是否独立推理 worker/扩容、是否按需/缓存重排结果，均需负责人批准；在 300ms 目标未达成或未获业务豁免前，不应把真实 rerank 视为达标。

---

## 6. 供应链与 SCA（未修复项清单）

> 证据：`wp10-supply-chain-insight-report.md`、`wp10-supply-chain-client-report.md`、`wp10-sca-results.json`（SHA-256 `1EA3D43D…1B63FC`）、`wp10-insight-sbom.cdx.json`、`wp10-news-sbom.cdx.json`、`wp10-web-sbom.cdx.json`、`wp10-android-sbom.cdx.json`、`wp10-news-licenses.md`、`wp10-android-sbom.md`、`wp10-web-sbom.md`。

### 6.1 已实施
- **基础镜像 digest**：insight `Dockerfile` 固定 `python:3.12-slim@sha256:aa943ce4…d159`（本机 RepoDigest 多架构索引）；Web `Dockerfile` 固定 `node:22-alpine@sha256:1314fb30…481a` 与 `nginx:1.27-alpine@sha256:65645c7b…2a10`（`Dockerfile.value-v2` 未固定，列为待决）。
- **依赖锁**：insight `requirements.lock` 48 包全部 `==` + `--hash=sha256`（SHA-256 `DB259589…87B31`；linux/amd64 CPython3.12 实际安装 45 包；容器内 `pip install --require-hashes` 实测 exit 0）；news `docker/constraints.txt` 19 包锁版本（无 `--require-hashes`）；Web `package-lock.json`、Android `libs.versions.toml` 固定直接版本/Gradle Wrapper 8.12 增加官方 `distributionSha256Sum`（依赖校验元数据未启用）。
- **SBOM/许可**：insight CycloneDX 1.5 45 组件（45 个实际 wheel 精确 SHA-256）、news 19 组件、Web 492 组件/479 唯一、Android 118 组件（107 带缓存 artifact SHA-256）；许可证分布已列出（Web/Android 无 GPL/AGPL/SSPL；Android 运行期全 Apache-2.0；insight 有 MPL-2.0 certifi 等文件级义务）。
- **模型清单**：仓库 `MODEL_MANIFEST.json`（10 文件、1,224,780,648 bytes，固定 bge-small-zh-v1.5 revision `46fbe…`、bge-reranker-base revision `2cfc…` 与主权重 SHA-256）；`LocalModelRuntime.load()` 无清单/哈希不符时 fail-closed（权重篡改不构造 fastembed）；构建期 `download-models && verify-models`；CLI `verify-models` 正例 exit 0/空缓存反例 exit 1。
- **CI 只读门禁**：insight `supply-chain` job、news `supply-chain` job、Web 新增只读 CI（Vitest/typecheck/只读 ESLint/stylelint/build）。

### 6.2 SCA 实际结果（OSV.dev，2027-01-01）

| 目标 | 组件数 | OSV 命中（条目） | 严重级别 | 未修复项 | 处置建议/状态 |
| --- | ---: | ---: | --- | --- | --- |
| insight runtime | 45 | 1 | MEDIUM 1 | `pillow==13.0.0` `CVE-2026-137940`/`GHSA-rr9w-vmjp-9cg9`；OSV `last_affected=13.0.0`，**无已发布 fixed 版本**，PyPI 最新即 13.0.0 | 暂风险接受/监控；insight 仅文本嵌入、不将用户图片送 Pillow，暴露面低；待上游修复后刷新锁/SBOM |
| news runtime | 19 | 2 条（同一 CVE 的 GHSA+PYSEC 别名） | HIGH 1 + UNKNOWN 1 | `lxml==6.0.2` `CVE-2026-41066`/`GHSA-vfmq-68hx-4jfw`/`PYSEC-2026-87`（iterparse/ETCompatXMLParser 默认配置 XXE 读本地文件），**修复版本 6.1.0，尚未升级** | 建议升级 `lxml>=6.1.0` 到 `pyproject.toml`/`uv.lock`/`docker/constraints.txt`，重跑离线 GNE 回归/浏览器/API 冒烟；本轮未改依赖 |
| Web npm | 479 | **17** | CRITICAL 1、HIGH 5、MEDIUM 10、LOW 1 | `cross-spawn==7.0.6`（CRITICAL CVE-2026-137199 + HIGH 137198/137197）、`domutils==3.2.2`（HIGH 145165/145164 + MEDIUM 145166/145167/145158/145168）、`js-yaml==4.3.2`（HIGH CVE-2026-162278）、`axios==1.21.1`（MEDIUM CVE-2026-144616）、`echarts==5.6.0`（MEDIUM CVE-2026-45249 XSS，**属前端运行依赖**，修复 6.1.0）、`glob==13.0.7`（MEDIUM 162270/137196 + LOW 162268）、`minimatch==10.2.6`（MEDIUM 140006/118764） | 多数为构建/开发工具链依赖，但 `echarts` XSS 为运行依赖需优先评估；建议 Web owner 分批升级并重生成 lock/SBOM/许可清单；本轮未改 Web 依赖 |
| Android Maven | 118 | 0 | — | 无 OSV 命中 | 仍需注意 dependency verification/lock 未启用、release 构建未验证 |
| **合计** | **661** | **20 条** | **CRITICAL 1、HIGH 6、MEDIUM 11、LOW 1、UNKNOWN 1** | 高危未清零：news `lxml` HIGH、Web 含 CRITICAL/HIGH | **SPEC-08“高危漏洞为0”未达**；中危已有处置说明，但未完成修复 |

### 6.3 供应链未完成项
- 完整 `docker build` 未执行（insight 需下载约 1.2GB 模型；已验证 digest/锁安装层/离线清单校验等价步骤）；锁定依赖容器内 pytest 未跑（本地 1102 passed 用 Python 3.14 venv，不是容器 3.12 锁定依赖）。
- 生产 1.2.0 镜像是 12-31 基于 1.1.0 的增量覆盖层构建，未走新 Dockerfile 的模型清单复制/校验，因此镜像内仍无 `MODEL_MANIFEST.json`；当前工作区新代码未重新构建/部署。
- news `constraints.txt` 未强制 `--require-hashes`；Web `Dockerfile.value-v2` 未固定基础镜像 digest；Android 未启用 dependency verification/locking；`Gradle distributionSha256Sum` 本机缓存已存在未实际触发首次下载校验。
- 许可证仅为元数据/文件文本证据（fastembed/HF API/PyPI/wheel LICENSE），未经法务审查；模型权重许可（上游 BAAI/Qdrant 元数据均标 MIT）未获法务确认；镜像不含上游 LICENSE/NOTICE 原文；MPL-2.0 文件级义务需确认。
- 未扫描 insight dev/test 依赖、系统层 Debian 包、Playwright Chromium 二进制（news 构建期 `playwright install` 未固定下载哈希）。

---

## 7. 质量门槛与 gold 阻塞

### 7.1 样本与标签现状
- 已采集 **600 篇、覆盖 50/50 来源**（seed 20261230），六类：enterprise_certification 70、funding_subsidy 75、industry_policy 108、other 172、project_application 109、talent_application 66（均 ≥10）；split train 347 / dev 120 / test 133，按来源整组切分防泄漏；正文仅存受控本地 `.local/eval/gold/`，仓库仅有脱敏 manifest/summary 与盲标包模板。
- 分层限制：原始 50 来源中仅 27 个 ≥10 行，23 个低量来源合计 65 行（1–9 行），**无法同时满足“每来源≥10 且覆盖 50 来源”**；类别×时间交叉格（如 far_pre2026×industry_policy=1、enterprise_certification=6；mid_2026jan_sep×talent_application=3）不足 10，采用“每类别整体≥10、每时间层整体≥10”的口径并如实披露。
- 双盲标包（annotator-a/b 各 600 行）与仲裁模板已生成，但 `annotation.status=pending`、`gold=null`、`human_gold_present=false`，**真实人工双标/仲裁未执行**。
- 业务负责人已确认接受**单人参考标签**（133 篇 test，`annotator_id=ai-codex`，由用户本人标注、AI 仅处理），不要求双人独立标注/第三方仲裁；该业务 waiver 已记录，但工具输出仍为 `acceptance_eligible=false`、`final_report_eligible=false`，blockers 含 `unfrozen_gold_included`、`sample_size_below_500`、`sources_below_50`、`min_per_source_below_10`、`min_per_layer_below_10` 等。**waiver 不使单参考标签成为规范意义上的 frozen human gold。**
- 冻结 LLM baseline（`group/freemodel`，temperature 0.1，timeout 60s）：test split 133 篇中 **112/133 全阶段完成**；classify/relevance 133 success、tags 119 success+14 other deterministic、extract 98 success+14 not_applicable+**21 failure（上游 60s timeout，保留失败不伪造）**、value 119 success+14 other deterministic；train+dev 可选续跑停在 train 125/347、dev 0/120（checkpoint 保留）。

### 7.2 单参考诊断指标（`wp5-wp6-single-ref-eval-report.md`、WP4 更新）
| 阶段/指标 | 冻结 LLM baseline | rules 候选 | 规范门槛 | 结论 |
| --- | ---: | ---: | ---: | --- |
| category accuracy / macro F1 | 75.19% / 74.14% | 44.36% / 44.72% | ≥90% | **未达**；rules 显著更低 |
| industry accuracy / macro F1 | 79.70% / 70.60% | 55.64% / 40.58% | ≥90% | **未达** |
| relevance MAE ↓ / ±10 命中率 / Spearman | 18.21 / 60.90% / 0.5847 | 28.84 / 18.80% / 0.4611 | 规范质量门槛 | 未达；rules 更差 |
| tags micro P/R/F1 | 58.02% / 32.20% / 41.41% | 46.22% / 43.19% / 44.65% | — | 均低；exact match 4.51% vs 6.77% |
| value_band accuracy / macro F1 | 57.14% / 56.57% | 23.31% / 17.06% | ≥90% | **未达** |
| 要素抽取（54 字段，gold category 路由）macro P/R/F1 | 21.10% / 17.05% / **18.33%**（micro F1 21.14%，coverage 8.12%，exact 88.60%） | rules-v2：16.76% / 9.18% / **11.57%**（micro F1 14.68%，coverage 2.56%，exact 90.21%）；legacy rules macro F1 3.69% | ≥90% | **远未达**；21 篇 timeout 计缺失已使 baseline 偏保守但仍显著高于 rules |
| 清洗准确率 | 未进入人工评分；无 500 篇双人 blind gold 口径 | 未评 | ≥95% | 阻塞/未测 |

结论：生产必须继续保持 legacy 主路径，禁止切换 rules/hybrid/canary 为主路；需负责人决定是补充规范人工双标/仲裁并提升质量，还是形成正式的规范偏离 waiver 与甲方签核；在未达标前不得声称质量达标或降本已获净收益。

---

## 8. 未验证项（不得当作已通过）

| 类别 | 未验证/未完成项 | 说明 |
| --- | --- | --- |
| 性能长测 | **2h mixed 重建未跑**；仅在 12-31 有历史隔离 8-worker、fake LLM/mock、5000 合成数据、keyword 模式（本地模型不可用）的 2h 结果（877,564 请求/0 错误/7200s）；之后代码变更与真实模型未重跑；无 slow-reader/WAL checkpoint starvation 注入 | `wp11-perf-stability-report.md`、`wp10-audit-plan.md`；不得把历史 8-worker fake 结果当作生产等价验收 |
| 生产等价配置 | 生产 `INSIGHT_API_WORKERS=1`、`STAGE_QUEUE_MODE=off`、五引擎 legacy；HTTP 20 并发数字来自隔离 8-worker+round-robin proxy，不是生产实测；单 worker 检索 mean 7.15s 不达 1s；多 worker 真实模型需按每 worker ~1.5GB 评估，未做多 worker 真实并发/共享 breaker/budget/cache 验证 | SPEC-18..23；需负责人决定 worker 配置 |
| Web/真实 Nginx | 未在真实 Nginx 反代/HTTP2/TLS/真实网络下跑 E2E；Playwright 115 与矩阵均 mock；Web 真实隔离后端 E2E 未跑（仅 API 直接契约 434/434）；真实 IME、读屏、axe 全路由仅部分（矩阵 8 路由 axe）；未跑 `test:coverage`（旧覆盖率数字为 WP9 复核时一次实测，最新 612 tests 未重跑覆盖） | Web 115 passed ≠ 真实服务签核 |
| 客户端矩阵 | 12 投影矩阵全量 54.6 分钟原始机器结果丢失，现存 `matrix-full-run-summary.json` 为重建摘要（标注 RECONSTRUCTED），无法独立重证整场；仅定向复跑 A13 确定性修复 4 passed、axe 4 目标通过；无 macOS、无 iOS/HarmonyOS/Android 真机多品牌、无厂商浏览器/微信内置浏览器、无移动浏览器真机（规范 2.4.6 明确不含独立 App）；无真实 Wi-Fi/5G 切换/飞行模式/真实 30s Socket 超时 | SPEC-10/13/30 |
| Android | 仅 AVD xmsb；无物理真机、无 TalkBack 实际朗读、无高对比度/键盘/真实弱网、无 release APK/签名/发布；管理员 403/401 UI 只读态未完成（仅 API 层）；真实后端仅 staging demo/规则（LLM/embedding 关闭）；语义模式走关键词回退 | 不得把 AVD 28/28 写成真机/无障碍全签核 |
| 数据与 OS | 未测 OS 冷磁盘缓存/目标生产磁盘/真实规模 50k/100k 正式验收（仅小样本基准，50k+ keyword P95 超 300ms 风险）；未测真实数据分布上的语义质量 P/R/nDCG；未测生产迁移锁时间/写放大/磁盘满；未见测试结束后的数据清理/销毁记录（`.local` 证据仍保留，待负责人确认清理） | SPEC-11/13/16/36 |
| 账户/隐私 | **账号删除/导出接口未实现**；insight 保留期已覆盖若干新表但 news `article_outbox`/`crawl_runs`/`archive_trash` 自动轮转未实现；保留窗口未获负责人批准、未在生产应用；用户数据删除的 cache/shadow/embedding/stage 关联清理仅有设计/部分测试，未做端到端账号删除演练 | 计划 WP10 保留期；用户需求/隐私 |
| 生产/故障 | 未做真实外网渗透、DNS rebinding、重定向链、真实 DNS/磁盘满/OS kill/Playwright 卡死/生产规模 DB 锁等故障注入；WP9 部分 500/409/429/503 契约夹具未在真实 uvicorn 注入；生产 1.2.0 未部署新代码；2×5MiB 等只在仓库单测；生产恢复未修复 job | 不得据此声称生产稳定性/安全全通过 |
| 真实 LLM/成本 | 生产真实调用仅到 199 attempts/1.630702 CNY（且其中 2 次成功未产出分析）；基线 frozen LLM 有 21 篇 extract timeout；无 100 条真实上游抽取队列验收；费用是数据库按静态高峰价/`usage` 记录，未与供应商正式账单逐笔对账、未实现分时空闲价；未量化全量每篇成本与缓存净降本 | PLAN-COST-01/02、SPEC-22 |
| 交付/流程 | 无甲方统一模板的阶段/总结报告评审与签核；无规范格式用例库/编号/正反例/逐条执行记录/需求—用例双向追踪；无 ≥3 名业务用户可用性测试；无页面性能 FCP/LCP/CLS 3 次中位数测量；无正式测试工具清单/部署/升级报备记录；无测试数据清理/销毁确认 | SPEC-01/02/09/25/26/28/29/33/34/36 |
| 许可证/合规 | 仅元数据证据，未经法务审查；上游模型 LICENSE/README 未入离线缓存/镜像；Web/Android/insight 的 MPL/第三方声明义务待法务确认 | PLAN/SPEC-08、WP10 |

---

## 9. 上线停止条件、回滚与需负责人批准项

### 9.1 停止扩大灰度/关闭新路线的条件（任一满足即停止）
- worker 未健康、outbox consumer lag 超过批准值、dead 增长、projection 没有进展，或 219 类历史 pending 无法解释；
- 出现同文章乱序覆盖、重复 job/重复扣费、丢失已成功 stage、向量/搜索缺失未提示、用户收藏总数与后端不一致；
- 指标/数据不足以证明达到规范质量/性能，或仅有 mock/合成结果却被当作真实服务签核；
- 质量低于规范或批准的非劣门槛、LLM provider error/timeout/成本显著上升、作业长期 queued、客户端错误状态误报成功；
- SQLite lock/busy/WAL 长期增长、内存/FD 持续上升、客户端页面冻结/请求风暴、权限或隐私泄露。

### 9.2 回滚
- **功能开关回滚优先**：关闭 stage route/cache/worker/outbox drain 等 feature flag，恢复旧 API 读路径；队列/事件作为可重放事实保留，不删除用户数据。
- **生产镜像回滚**：已演练的路径为切回 `news-v3-crawler:1.0.0` / `news-v3-insight:1.1.0` / Web `1.1.0`（12-31 15:01 演练成功，旧镜像可读当时数据库）；当前生产 1.2.0 的新代码发布前应重新做备份与可回滚镜像包。
- **数据库回滚**：禁止直接覆盖活动 WAL 库；使用 SQLite Online Backup API 备份副本；已保留 `E:\newsdocker\backups\prod-recovery-20270101-014105\`（恢复前 01:41:05 通过 SQLite Online Backup API 备份）与 `wp11-release-20261231-144949`。副本验证证明旧镜像可读 additive 新库；生产回滚前仍需负责人批准并记录时间点、影响窗口、证据。

### 9.3 仍需负责人/业务批准的项
1. **生产发布/灰度窗口**：将当前工作区新代码构建为新镜像、备份、在隔离验证后部署；是否启用 `OUTBOX_DRAIN_ENABLED`、`STAGE_QUEUE_MODE=worker`、`JOB_AUTO_RECOVERY_ENABLED`、worker 数（1 vs 8）、rules/shadow/hybrid/canary、预算阈值等。需明确观察窗口、指标门限、回滚开关与责任人。
2. **生产暂停 job 后续处置**：是否再次 resume（可能再次计费无产出）、何时升级镜像以包含 WP1 持久化/embedding-health/自动恢复修复、上游 LLM 超时/400 原因排查；是否补跑 157 篇未分析文章与 219 条 outbox。
3. **保留窗口**：news `article_outbox`/`crawl_runs`/`archive_trash` 的 TTL、归档/清理策略与删除条件；insight 各表/缓存/shadow/日志保留；当前仅提供 helper/部分 prune，未获批准写入生产。
4. **CVE 修复**：`lxml>=6.1.0` 升级及回归；Web 17 项（优先 `echarts` XSS、`cross-spawn` 等）升级与 lock/SBOM 重生成；`pillow` 监控/风险接受或待上游修复；是否将高危清零作为上线前置门槛。
5. **gold/质量门槛**：是否补充规范双人独立盲标+仲裁并冻结 test（需人工 110–180 人时量级）或形成正式的规范偏离 waiver 与甲方签核；是否以单参考诊断作为决策依据；是否继续默认 legacy；rules/shadow/canary 开关与阈值。
6. **rerank 开关与资源**：是否默认关闭/按需开启 rerank、`rerank_max_per_category`/文档数/候选 K、`LOCAL_MODEL_THREADS`（8 线程实测更快）、是否独立推理 worker/增加内存预算（每 worker ~1.5GB）、是否接受 300ms 不达标或需优化/豁免。
7. **其他**：预算硬限/软限阈值、分时计价与官方账单对账；账号删除/导出功能与数据生命周期；许可证法务审查；Android 真机/TalkBack/无障碍/弱网测试与 release 签名；Web 真实 Nginx/HTTP2/弱网/axe 全量与真实后端 E2E；测试结束 `.local` 证据与合成数据清理。

---

## 10. 证据索引（主要）

- 门禁：`E:\news\docs\implementation-reports\wp11-final-gates-news-insight-web.md`、`E:\news\.local\wp11-gates\`（含 `web-e2e-afterfix.log`、`summary-*.tsv`、`crawler-final-*`、`insight-*.log`、`web-*.log`、`dist-diff.txt`）。
- 集成：`E:\news\docs\implementation-reports\wp11-integration-e2e-report.md`、`E:\news\.local\wp11-integration\runs\wp2-20270101-021338\results.json`、`runs\wp9-20270101-033100\results.json`、`runs\wp10-20270101-021251\results.json`。
- Android：`wp11-android-avd-report.md`、`wp11-client-matrix-report.md`、`wp11-client-matrix-review.md`、`wp11-client-matrix-review-addendum.md`、`E:\news\.local\wp11-android-avd\`、`E:\news\docs\implementation-reports\evidence\wp11\`。
- 生产恢复与发布：`wp1-production-recovery-2027-01-01.md`、`wp11-production-rollout-report.md`、`E:\newsdocker\backups\prod-recovery-20270101-014105\`、`E:\newsdocker\backups\wp11-release-20261231-144949\`、`E:\news\.local\wp-recovery\`。
- 真实模型：`wp6-real-model-benchmark-report.md`、`E:\news\.local\wp6\real_model\`、`E:\news\.local\wp6\real_models\models`。
- 供应链：`wp10-supply-chain-insight-report.md`、`wp10-supply-chain-client-report.md`、`wp10-sca-results.json`、各 `wp10-*-sbom.cdx.json`、`wp10-news-licenses.md`。
- 质量/gold：`wp1-gold-collection-report.md`、`wp1-frozen-llm-baseline-report.md`、`wp5-wp6-single-ref-eval-report.md`、`wp4-implementation-report.md`、`E:\news-insight\.local\eval\gold\`（受控本地）。
- 各 WP 实施/审查：`wp0-*`、`wp1-*`、`wp2-*`、`wp3-*`、`wp4-*`、`wp5-*`、`wp6-*`、`wp7-*`、`wp8-*`、`wp9-*`、`wp10-*` 报告（同目录）；规范逐条状态见 `wp11-spec-traceability-2027-01-01.md`。

---

**声明**：本报告只汇总证据，不替代负责人签核、甲方验收或生产变更授权；对未运行、仅模拟、仅单测或仅隔离验证的项目未写作通过。

## 补充更新（2027-01-01）：news lxml CVE 修复状态

- news `lxml` HIGH `CVE-2026-41066` 已通过升级至 **6.1.0** 修复（`pyproject.toml`、`docker/constraints.txt`、`uv.lock` 与 SBOM/许可证/SCA 已同步；离线回归 691 tests OK skipped=1、冒烟、ruff/mypy、供应链门禁通过）。
- news 运行约束 19 个包 OSV 复扫 **0 命中**；此前“lxml HIGH 未升级”的表述已由本更新覆盖，Web/pillow 等其它未修复项及本报告其它结论保持不变。
- 详见：`E:/news/docs/implementation-reports/wp10-lxml-cve-fix-report.md`。

## 补充更新（2027-01-01）：Web 依赖 CVE 修复状态

- Web 依赖 CVE 已通过升级/最小 `overrides`（`htmlparser2 → domutils 4.1.2`）从 OSV **17 项降至 1 项 MEDIUM**（`npm audit` 21 → 1；16/17 项已修复：`axios` 1.23.0、`cross-spawn` 7.1.2、`js-yaml` 4.3.3、`glob` 15.0.20、`minimatch` 11.0.31 等）。
- 剩余 `echarts 5.6.0`（`GHSA-fgmj-fm8m-jvvx` / CVE-2026-45249）修复需 6.1.0 大版本，无法安全大版本升级，未升级；当前代码仅使用 `LineChart/PieChart/GaugeChart`，不可达受影响的 `Lines` 系列，风险保留并建议后续单独立项评估。
- 全量门禁通过：Vitest 41 files / 612 passed、E2E 115 passed、typecheck/只读 ESLint/Stylelint/build/契约校验 exit 0。详见 `E:/news/docs/implementation-reports/wp10-web-cve-fix-report.md`、`wp10-web-sbom-after.cdx.json`/`wp10-web-sbom-after.md` 与 `wp10-sca-results.json` 的 `web_after`。此前 §9.3 第 4 项关于 Web 17 项 CVE 的状态由本补充更新；`pillow` 等其它未修复项及本报告其它结论保持不变。
