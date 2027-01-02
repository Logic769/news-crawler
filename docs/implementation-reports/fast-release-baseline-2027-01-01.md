# 全系统提速与 LLM 降本版本：WP0 基线报告（2027-01-01）

- **Run ID**：`fr-20270101-1200`
- **执行 lead**：`lead`（root agent）；基线子代理：wp0-news / wp0-insight / wp0-web / wp0-android / wp0-contract；WP8 安全复扫单独见 `wp8/security-baseline.md`（证据目录）。
- **基线采集时间**：2027-01-01 12:03–12:30（Asia/Shanghai）。
- **范围**：四仓 HEAD 基线门禁、现有实现与计划差距盘点、OpenAPI/DB/fixture 合同冻结、生产只读快照、规范 PDF 可获取性核查。
- **边界**：未改生产（`E:\newsdocker\v3`）容器/配置/DB；未启用 drain/stage worker/resume；未调用真实付费 LLM/embedding；未连接 Android 设备；未修改原工作区；未提交人工 gold 或宣称质量达标。
- **隔离 worktree 根**：`E:\news\.agents\worktrees\fast-release-2027-01-01\`：
  - `news` @ `0e9bbdcefadce4c94db05785216706cfd99a0cbf`，分支 `fast-release/2027-01-01`
  - `news-insight` @ `6b0be4a9b7835d399d4f78db8bd9996ddbe00fa3`，分支 `fast-release/2027-01-01`
  - `insight-web` @ `f751c6d1993da1a023a97a0a0d82842425238aa1`，分支 `fast-release/2027-01-01`
  - `androidapp` @ `9a22ba92c5468e2d0ada8c46409f5ca26122c0d6`，分支 `fast-release/2027-01-01`
- **原工作区快照**：见 [fast-release-baseline-evidence/repo-snapshot.md](fast-release-baseline-evidence/repo-snapshot.md)（四仓分支/HEAD/完整 dirty/untracked 与 worktree 列表）。原工作区未清理、未 reset、未 commit。
- **证据总目录**：`E:\news\.local\fast-release-2027-01-01\`（原始日志/脚本/JSON）；本报告与合同快照已复制入 `docs/implementation-reports/`。

## 1. 工具链与环境

| 项 | 实测 |
| --- | --- |
| Python（系统） | 3.14.11；`E:\news\.venv` 与 `E:\news-insight\.venv` 用于项目依赖（insight 3.14.7，ruff 0.17.5 / mypy 2.4.1 / pytest 9.2.0） |
| news 本机工具 | ruff 0.17.3，mypy 2.4.0，python 3.14.11 |
| Node / npm | v26.15.0 / 11.21.3 |
| JDK / Android SDK | Zulu OpenJDK 21.0.3（`D:\zulu21.34.19-ca-jdk21.0.3-win_x64`）；`ANDROID_HOME=D:\androidstudio\android-sdk`，platform 36，build-tools 34/35；默认 `JAVA_HOME=D:\java25` 不用于 Android 基线 |
| Docker | 29.9.3（仅只读检查） |
| 代理 | 所有 Python/Node/Gradle 基线命令前清空大写/小写 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` |

## 2. 基线门禁结果（实际命令 / exit code / 数量）

> 修复前结果保留在原始日志；下表“最终基线”为修正工作树行尾与合同镜像后的可重复结果。

### 2.1 `E:\news`（crawler）

| 门禁 | exit | 结果 | 证据日志 |
| --- | ---: | --- | --- |
| compileall（AGENTS 清单） | 0 | 成功 | `wp0/compileall.log` |
| `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | 0 | `Ran 691 tests ... OK (skipped=1)` | `wp0/unittest.log` |
| `python -X utf8 smoke_test.py` | 0 | `SMOKE TEST PASSED` | `wp0/smoke_test.log` |
| `python -X utf8 api_smoke.py` | 0 | `API SMOKE TEST PASSED` | `wp0/api_smoke.log` |
| `ruff check .` | 0 | All checks passed | `wp0/ruff.log` |
| `mypy` | 0 | Success: 89 source files | `wp0/mypy.log` |

基线后新增 WP1 characterization：`regression/test_fr_wp1_characterization.py` 16 tests OK；全量离线回归 `Ran 707 tests ... OK (skipped=1)`（`wp1/characterization-report.md`）。

### 2.2 `E:\news-insight`（分析服务）

| 门禁 | exit | 结果 | 证据日志 |
| --- | ---: | --- | --- |
| `pytest -q`（初始全量，LF 修正前） | 1 | **1101 passed, 1 failed**；失败 `tests/tools/test_check_supply_chain.py::test_repo_passes_supply_chain_check`：`SBOM wp10:requirements_lock_sha256 does not match requirements.lock`（worktree CRLF） | `wp0/insight-pytest.log` |
| 行尾对齐 LF 后定向复测 `pytest -q tests/tools/test_check_supply_chain.py` | 1 | **9 passed, 1 failed**；`requirements_lock_sha256` 已匹配，仍失败 `SBOM wp10:model_manifest_sha256 does not match MODEL_MANIFEST.json` | `wp0/insight-supply-chain-retest.log` |
| 修复 SBOM `model_manifest_sha256` 为 HEAD LF blob 哈希后定向复测 `pytest -q tests/tools/test_check_supply_chain.py` | 0 | **10 passed**（对提交 `735002b` 干净快照重跑） | `fast-release-baseline-evidence/insight-supply-chain-final.txt`；另见 `fast-release-contract-freeze-2027-01-01.md` §11–§12 |
| 全量 `pytest -q` 二次重跑 | — | 基线阶段按 lead 收口口径未重跑；后续集成后全量见执行结果报告（1180 passed） | `wp0/insight-baseline.md` 限制说明 |
| `ruff check app tests tools` | 0 | All checks passed | `wp0/insight-ruff.log` |
| `mypy` | 0 | Success: 83 source files | `wp0/insight-mypy.log` |
| `python tools/yaml_lint.py` | 0 | 2 YAML parsed | `wp0/insight-yaml-lint.log` |
| `python -m compileall -q app tests tools` | 0 | 成功 | `wp0/insight-compileall.log` |

说明：系统 Python 3.14.11 缺 `httpx`，pytest collection 失败日志仅作环境对照；有效基线使用项目 venv。工作树行尾已按 HEAD LF blob 对齐（`git status` clean）。

### 2.3 `E:\insight-web`

| 门禁 | exit | 结果 | 证据日志 |
| --- | ---: | --- | --- |
| `npm ci`（清代理） | 0 | added 463 packages，60.6s | `wp0/insight-web-npm-ci.log` |
| `npm run test`（行尾+镜像修复后） | 0 | **41 files / 612 tests passed**（修复前 40 files 通过、contractV2 suite 因 47/10 个哈希问题失败） | `wp0/insight-web-test.log`；本轮合同镜像修复后复跑见第 5 节 |
| `npm run typecheck` | 0 | 通过 | `wp0/insight-web-typecheck.log` |
| `npx eslint . --ext .ts,.vue`（只读） | 0 | 通过（未用 `npm run lint --fix`） | `wp0/insight-web-eslint.log` |
| `npm run lint:style` | 0 | 通过 | `wp0/insight-web-stylelint.log` |
| `npm run build` | 0 | 构建成功；echarts chunk 507.71kB 告警 | `wp0/insight-web-build.log` |
| `npx playwright test` | 1 | 114 passed / 1 failed / 115：`p0-auth.spec.ts:223` A09（登录 redirect 站内路径未回到 `/category`，保持 `/login`）；全部 E2E 为本地 mock | `wp0/insight-web-playwright.log`、worktree `e2e/.artifacts/` |

### 2.4 `E:\androidapp`

| 门禁 | exit | 结果 | 证据日志 |
| --- | ---: | --- | --- |
| `gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon`（初始 CRLF 工作树） | 1 | 218 tests / 211 pass / 7 failed（全部为 `ContractV2Test.verifyMirror` CRLF 哈希）；lint 未执行 | `wp0/android-baseline.gradle.crlf.log` |
| `gradlew.bat :app:lintRelease --no-daemon` | 0 | **0 error / 382 warning** | `wp0/android-baseline.lint.crlf.log` |
| LF 规范化 worktree 后复跑 test+lint | 0 | **218/218 tests passed（34 suites）**；lint 0 error / 382 warning | `wp0/android-baseline.gradle.lf.log`、`wp0/TEST-*.xml` |
| `gradlew.bat :app:compileDebugAndroidTestKotlin --no-daemon` | 0 | androidTest 6 个 Espresso 仅编译通过，未运行（未启动设备/AVD） | `wp0/android-baseline.androidtest-compile.log` |

### 2.5 隔离集成/合同定向测试

- news 合同定向 pytest：33 passed（34 subtests），日志 `wp0/logs/news-contract-pytest.log`。
- insight 合同定向 pytest：86 passed，日志 `wp0/logs/insight-contract-pytest.log`。
- 权威/Android/Web contract-v2 镜像 `node verify.mjs`：修复后三处 `ALL CHECKS PASSED`（48 files / 45 JSON / 47 manifest entries）。

## 3. 基线失败项与已处理环境问题

1. **Windows 新 worktree CRLF**（已在隔离 worktree 修复并加 `.gitattributes` 固化）：系统 `core.autocrlf=true` 使 Starlette 合同 fixture 以 CRLF 检出，触发哈希测试失败。已为 news `wp9-contract*/`、insight-web `tests/fixtures/contract*/`、androidapp `app/src/test/resources/contract*/` 增加 `-text` 属性；未改 fixture 内容。
2. **Web contract-v2 镜像漂移**（已在 WP0 修复）：Web mirror 的 10 个 v2 文件与权威字节不同（语义相等、格式不同），且 v1 有 4 个差异；已从权威 `E:\news\docs\implementation-reports\wp9-contract-v2` / `wp9-contract` 同步到 Web worktree；contract-v2 复验 `verify.mjs` exit 0、`tests/contractV2.spec.ts` **64 tests passed**、全量 Vitest **41 files / 612 tests passed**（v1 同步后未独立复验；WP7 E15 也仅覆盖 contract-v2）。权威/Android 未改内容。
3. **insight SBOM 哈希口径**（已在 WP0 修复）：`docs/supply-chain/insight-sbom.cdx.json` 的 `wp10:model_manifest_sha256` 从 CRLF checkout哈希 `8dccd0…` 修正为 HEAD LF blob 哈希 `79d7a1f9…`；`tests/tools/test_check_supply_chain.py` 10 passed（`fast-release-baseline-evidence/insight-supply-chain-final.txt`）。
4. **Web Playwright A09 仍失败**：114/115，登录后 `redirect=/category?cat=project_application` 停留在 `/login`；非基线环境问题，作为 WP5 待修真实失败保留。
5. **规范 PDF 本机不可得**：有计划搜索四仓、Downloads/Documents/Desktop、`E:\newsdocker` 两层内 PDF=0（Desktop 13 个为无关课程作业）；仅存在旧派生文本 `E:\news\.local\wp0\spec-20261120-text.txt`（SHA-256 `5f4adf3a…`），不能当原文复核。既有 WP11 矩阵记录的 PDF SHA-256 `24ca1b67…078fd` 本轮未重新校验。

## 4. 生产只读快照（2027-01-01 约 12:05 +08，仅记录事实）

详见 [fast-release-baseline-evidence/production-readonly-snapshot.md](fast-release-baseline-evidence/production-readonly-snapshot.md)。要点：
- v3 容器 `news-v3-*` 镜像均为 `1.2.0`（`news-v3-crawler`、`news-v3-insight`、`news-v3-web`，启动于 2026-12-31T07:02Z 左右）；另有旧非 v3 容器（news-insight/news-crawler-scheduler 等）存在，未触碰。
- `news-v3-crawler`：`user_version=13`（当前代码 v14，未迁移）；articles 8286（ok 1460 / old 5776 / duplicate 660 / no_content 390）；outbox **pending 493**（最早 2026-12-31T07:02:46.923Z，max seq 493）；crawl_runs 2 条，最新结束 2027-01-01T01:05:29Z。
- `news-v3-insight`：`user_version=2`（当前代码建表 39 表，未迁移）；analyzed 1029、embeddings 1029、analysis_runs 0、ingest_events 0；analysis_jobs succeeded 3 / failed 1 / **queued 1（1631e89d…，`LLMCircuitOpen`，finished_at NULL）**；llm_attempts 199（success 161），费用合计 1.630702 CNY（pricing `2026-12-31.deepseek-v4.1-flash-1214.peak-cny`）。
- 白名单 flag：`STAGE_QUEUE_MODE=off`、`LLM_KILL_SWITCH=0`、`STAGE_CACHE_ENABLED=1`、`QUERY_EMBED_CACHE_ENABLED=1`、`INSIGHT_API_WORKERS=1`、`EMBEDDING_BACKEND=local`、`NEWS_SOURCE_MODE=live`、`INSIGHT_REQUIRE_AUTH=1`、`ANALYZE_CONCURRENCY=8`、`RETENTION_DAYS=90`、`SEARCH_MODE=semantic`、`LOCAL_EMBED_MODEL=BAAI/bge-small-zh-v1.5`、`LOCAL_RERANK_MODEL=BAAI/bge-reranker-base`；crawler scheduler `OUTBOX_DRAIN_ENABLED=` 空。
- 该快照不等同规范验收或生产授权；任何生产部署/迁移/恢复仍需负责人按授权流程批准。

## 5. 合同冻结摘要

完整内容见 `fast-release-contract-freeze-2027-01-01.md` 与 `fast-release-contracts/`。冻结快照（SHA-256）：

| 文件 | 大小 | SHA-256 | 内容 |
| --- | ---: | --- | --- |
| `news-openapi.json` | 56,427 | `bcc45d40…4314b`（全 `bcc45d4064ada8d1e1760cf90b0d3f7b2ee561dc5ca303f6cbc620e7cff4314b`） | OpenAPI 3.1.0 / v1.1.2 / 17 paths / 20 schemas |
| `news-insight-openapi.json` | 288,618 | `a21278a4113586d9c05abdbcf53606f58e869c4dd0bba654f738007db4c0fb1f` | OpenAPI 3.1.0 / v0.1.0 / 50 paths / 18 schemas |
| `news-schema.json` | 66,575 | `217e924ce4242588db6b1195b26fce28f216e6d1043db732498f6f0f6f688ce3` | 新库 user_version=14，8 表/39 索引/1 触发器 |
| `news-insight-schema.json` | 218,726 | `904a3a198f5fb872e6c9b47660e08ed0a9b93d6e37ff6fe41f5fba39033f88c0` | 新库 user_version=2，39 表/113 索引 |
| `shared-fixtures-sha256.json` | 48,576 | `7457e595372a5e0b29646a47a51662a5281a7eefced4c3e153d60b1509c7a424` | 共享 fixture/契约目录哈希清单 |

**冻结的核心兼容约束**：
- news 保持 `{data,meta}`（页码分页）与 `{error:{code,status,message,details?}}`；insight 保持 `{code:0,msg:'ok',data,meta}` 与 v2 错误 envelope（含 `retryable`/`retry_after_*`）+ 旧 3 种错误形状可解析；不得互相强加信封或分页语义。
- 文章状态、job 四态/派生 paused/partial/degraded、`Idempotency-Key` 作用域/TTL/409、`deriveJobViewState` 优先级、历史单写 owner 均冻结；新增仅 additive。
- 出站事件：`schema_version=1`、`event_id` 幂等、v2 `outbox_seq`；`OUTBOX_DRAIN_ENABLED` 默认关闭。计划新增 `OUTBOX_SEQ_V2`，**决定**：默认 0=legacy v1；显式 1 才协商/启用 v2（含 `outbox_seq`、`event_schema_version`、稳定 `trace_id`）；显式 `OUTBOX_EVENT_SCHEMA` 仍可作为兼容覆盖但默认不切 v2。
- Job 时间格式：以 v2 fixture 的 RFC3339 UTC 毫秒 `Z` 为对外契约；WP2 在 API 序列化边界将 `analysis_jobs.created_at/started_at/finished_at` 规范为 `Z`（不改数据库存量格式与 SQL 排序），并用合同测试覆盖；旧客户端字符串兼容。
- Feature flag 映射（不静默改名）：`OUTBOX_SEQ_V2`↔`OUTBOX_EVENT_SCHEMA`（默认 off/legacy）；`LLM_ROUTE_<stage>`↔现有 `*_ENGINE_MODE`（默认 `legacy`，仅显式 `rules/shadow` 生效）；`QUERY_EMBED_CACHE`↔`QUERY_EMBED_CACHE_ENABLED`；`RERANK_ENABLED`、`SEARCH_MODE`、`EMBEDDING_BACKEND` 补入 compose/.env.example 透传，默认值不改生产。
- `insight AGENTS.md` 中 `/v1/articles` 支持 `updated_desc` 与代码不一致：以代码白名单为准（不支持），修文档；Android contract doc 已正确。

## 6. 各仓差距与后续工作包（按计划编号）

### 6.1 `E:\news` — WP1（详见 evidence/news-baseline.md）

- 已实现：UTF-8 实际字节分批/413 二分/单条 permanent dead；5xx/429/timeout 状态机退避+jitter+Retry-After+最大尝试；v14 迁移与性能索引/EXPLAIN/稳定 tie-break；旧 /v1 字段兼容断言。
- 缺口：B1 缺只读 reconciliation CLI 与 dry-run 修复计划；B2 缺 `trace_id`/`event_schema_version`，v2 默认 auto 需改显式 `OUTBOX_SEQ_V2` 默认关；B3 无请求/响应总墙钟预算与 413 二分预算；B4 无应用层 busy 重试上限/退避测试，迁移耗时未进基准；B5 characterization 已补 16 项；合同 fixture 冻结已有快照。
- 另发现缺陷候选：`_apply_outcomes` 中途失败回滚时内存 summary 计数已部分增加（见 `wp1/characterization-report.md`）。

### 6.2 `E:\news-insight` — WP2/WP3/WP4（详见 evidence/insight-baseline.md）

- 已实现：stage lease/epoch fencing/heartbeat/reaper；readiness/graceful shutdown；物理 attempt 账本、预算原子预留/并发租约/持久单 probe 熔断；规则 span/shadow、有界候选+NumPy 批量余弦+无 numpy 回退、查询 embedding 单飞、缺 embedding 关键词补集与 coverage/truncation/fallback 字段、索引/总数字段。
- 最高优先级缺口：
  - WP3.4（P0）stage cache 只在 worker 路径，legacy pipeline 未接入、默认 queue=off 时零收益；cache key 缺 article_id/stage_input_hash 等因子 → **T1**。
  - WP2.3（P0）stage 模式 `POST /v1/jobs` 仍执行 legacy analyze_batch、不产生 stage 行，`/stages` 为空；无 cancel API，resume 非仅调度未完成 stage → **T2**；同时 WP2 的 job 时间格式化与 `/v1/jobs` 合同回归。
  - WP4.3（P0）`candidate_k` 与 `rerank_k` 未解耦；rerank 无 timeout/deadline；响应用 `reranked` 非 `rerank_applied`；无真实 5k/50k 查询/延迟/recall 实测 → **T3**。
  - WP3.3/3.1（P0）`Retry-After` 被 ±20% jitter 打折且封顶 30s；无单 stage kill switch；`llm_attempts` 无 provider/operation 字段；成本报表缺每千篇/成功文章/延迟/重试口径 → **T4**。
  - WP2.5/WP4.4（P1）reconcile 缺 embedding gap 与单项 stage 补偿；T2 补齐。
  - WP3.6/3.7/质量门阻塞：无合规双人盲标人工 gold、本地模型准入/权重未完成；真实 500 篇 gold 与付费模型费用/账单未授权，不得宣称 ≥90% 质量或 ≥50% 真实降本 → 记为 BLOCKED（需负责人/人工）。

### 6.3 `E:\insight-web` — WP5（详见 evidence/web-baseline.md）

- 已实现：统一 Axios 客户端/错误恢复分类/取消/GET 重试策略/job 轮询与视图态、Home/Search/Article/Jobs/Profile 分区状态与单飞、批删幂等与对账、401 清会话。
- 缺口：无 trace ID；`userSafeMessage` 未全页面应用；非作业页面 429 Retry-After 未消费；Search 刷新失败清旧数据、词表失败无独立重试；Category 无 pageState/401/403 且错误替换旧列表；Admin 无 AbortController/重试/mutation 锁或幂等；Profile 列表/Article 次要块无独立重试；通知点击乐观已读；`listTags` 无单飞、词表缓存不随 auth namespace 失效；无 LCP/INP/CLS/route transition/long task/3 次中位数 Web Vitals 与真实隔离后端 P0 E2E；E2E A09 失败（1/115）；matrix 套件未跑。

### 6.4 `E:\androidapp` — WP6（详见 evidence/android-baseline.md）

- 已实现：统一错误解析/Retry-After/取消、Job 轮询状态机、收藏单飞与服务端对账、批删分块/幂等 key/逐项错误重试、管理员写单飞/刷新对账；JVM 218 通过、lint 0 error/382 warning。
- 缺口：Category/Todo/Login/Admin 仍透出原始 message；`UiPhase` 缺显式 STALE/job 状态；`favStale`/Admin stale 下 mutation 未拦截；无客户端 job 提交 UI/VM；Login/Todo 缺 generation；无明确 callTimeout 总预算；Category/Todo/Notifications 缺 SavedState；多处触控 <48dp；对话框焦点/对比度/TalkBack 未验；无 Macrobenchmark/Perfetto/BaselineProfile；真机/AVD Espresso 未运行 → 设备/性能项 BLOCKED/NOT_MEASURED。

### 6.5 跨仓 — WP7/WP8/WP9

- WP7：待各实现合入后建隔离 compose/临时 DB/假 provider 的端到端 harness，输出 `results.json`；现有历史 WP2/WP9/WP10 隔离脚本可参考但须重跑本轮代码。
- WP8：`wp8/security-baseline.md` 输出中；历史未闭环项包括 lxml（已升级 6.1.0 复核）、Web CVE 残余 1 MEDIUM、insight pillow MEDIUM、SBOM 口径、迁移/回滚演练、retention 策略与无授权清理边界。
- WP9：版本 manifest、干净构建、rollback dry-run 与 `RC_READY/SPEC_ACCEPTED/PRODUCTION_DEPLOYED` 区分的最终报告；生产发布不在本次授权内。

## 7. 基准 / harness 现状与后续结果 schema

- 既有可复用资产：news `scripts/wp11_db_bench.py`、`scripts/wp8_bench.py`；insight `tools/wp11_db_bench.py`、`tools/wp11_perf_harness.py`、`tools/wp6_index_bench.py`、`tools/wp6_scale_bench.py`、`tools/wp8_insight_bench.py`、`tools/benchmark_api.py`、`tools/stress_search.py`、`tools/eval_search.py`；Web `scripts/wp7-cold-cache.mjs` + Playwright；Android Gradle JVM/lint（缺设备 benchmark）。
- 基线报告阶段未并行跑性能测量（避免与全量测试争 CPU）；后续在独立 perf 环境/串行测量按计划每项 3 次独立重复，输出 machine-readable JSON（冷/热、P50/P95/P99、错误率、吞吐、RSS/CPU、环境/数据 SHA、git SHA）并保存原始 JSON（不覆盖旧 artifact）。真实模型调用默认关闭；若使用真实本地模型需只读权重并注明与 mock 区别。

## 8. 剩余风险与阻塞

1. 规范 PDF 原文不可得 → 原文页码/口径复核无法在本轮完成，既有矩阵仅作历史引用；需负责人提供 PDF 或接受限制。
2. 人工双人盲标/仲裁 gold（≥500 篇/≥50 来源/分层≥10）与本地模型许可/权重准入缺失 → 质量门（≥95%/≥90%）及真实 LLM 成本降本 50% 不能签核；保持 legacy/shadow 默认，不得宣称达标。
3. 生产待审批：v3 仍 1.2.0、schema 未迁移、outbox 493 pending、job queued/circuit_open；本轮不授权发布/迁移/resume/drain。
4. 物理真机/TalkBack/键盘/对比度/弱网与 Web 真实隔离后端 E2E 未完成；AVD/设备测试需可用设备环境。
5. Web A09 与 Android/Macrobenchmark 等基线红项需在实现包中处理/明确阻塞，不得隐藏。

## 9. 本轮 WP0 新增/修改文件

- news worktree：`docs/superpowers/plans/2027-01-01-system-wide-fast-release-optimization.md`（复制计划）、`docs/implementation-reports/fast-release-execution-log-2027-01-01.md`、本报告、`fast-release-contract-freeze-2027-01-01.md`、`fast-release-contracts/*`、`fast-release-baseline-evidence/*`、`.gitattributes`（contracts `-text`）。
- insight-web worktree：`.gitattributes`、同步 `tests/fixtures/contract-v2/` 10 个文件与 `tests/fixtures/contract/` 4 个文件（来自权威）。
- androidapp worktree：`.gitattributes`。
- news-insight worktree：`.gitattributes`、`docs/supply-chain/insight-sbom.cdx.json`（model_manifest_sha256 修正）。
