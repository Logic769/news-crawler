# 全系统提速与 LLM 降本版本：运行结果与执行结果汇报

- **报告日期**：2027-01-01（Asia/Shanghai）
- **Run ID**：fr-20270101-1200
- **文档定位**：汇总本轮 WP0–WP9 的实际运行结果、执行过程、审查闭环、性能/成本/质量数据、残余缺口与下一步方案设计输入。**供进一步设计下一步方案使用**。
- **事实口径**：除明确标注“历史/推断”外，本报告数字均来自本轮实际执行的命令输出、机器结果 JSON 或独立 reviewer 复核；未调用真实付费 LLM/embedding，未对生产写入。规范 PDF 原文本机不可得，相关规范条款仅引用既有 WP11 矩阵历史口径，未冒充本轮原文复核。
- **边界**：未改生产 E:\\newsdocker\\v3 容器/配置/DB；未部署、未迁移、未重启、未 resume、未 drain；原四仓工作区未清理/未 reset；所有改动仅存在于隔离 worktree 的本地分支 fast-release/2027-01-01（未 push）。

## 1. 执行摘要

| 维度 | 本轮结果 |
| --- | --- |
| 交付形态 | 四仓隔离 worktree + 本地集成分支提交 + 合同快照/基线/最终报告/版本 manifest + 可复跑 E2E harness |
| 最终门禁 | news 733 tests OK；insight 1180 passed；Web Vitest 651 + Playwright 115 passed；Android 246 tests/lint 0 error；均 exit 0 |
| 端到端验证 | WP7 合入后隔离 E2E：27 total / **23 passed / 0 failed / 4 blocked** / exit 0 |
| 独立审查 | WP1–WP6 全部实现均经独立 reviewer 审查；首轮发现的缺陷全部修复并复审通过（WP5/WP6 为代码 PASS，发布侧残余阻塞） |
| 合同兼容 | 仅 additive：insight 新增 POST /v1/jobs/{job_id}/cancel、llm_attempts 增 provider/operation；news API/schema 未变；Web/Android/权威 contract-v2 逐字节一致 |
| 备份/回滚 | 合成库备份恢复演练 ok=true；rollback dry-run 完成（默认 legacy/off；无破坏性 schema 降级） |
| RC_READY | **未授予（有条件）**：源码候选就绪，但容器镜像构建/干净 CI、Web 真实后端 E2E、Android 设备/性能、2h soak 未完成 |
| SPEC_ACCEPTED | **未授予**：PDF 原文缺失、无人工双人盲标 gold、真实 LLM 账单/成本与质量门未验证、残余 CVE/许可证/资源/retention 项 |
| PRODUCTION_DEPLOYED | **否**：未授权发布，生产仍 1.2.0 / news v13 / insight user_version 2 |

**给下一步设计的三句话结论**：
1. 工程侧已把 WP1–WP6 的核心缺口做成可测试、可回滚的代码与合同增量，默认开关不切换生产行为；下一步优先做“可发布 RC 化”与真实环境验证，而不是继续堆功能。
2. 最大性能未达标项明确为 **50k 规模语义检索 mock 端到端未达 ≤300ms**（瓶颈 vector fetch/decode），以及真实模型 rerank 2.0s 超时在目标硬件上的 p95 与 worker 不可强杀治理。
3. 成本/质量结论必须等**真实付费 provider 授权小样本 + 账单对账 + 人工双盲 gold**才能签核；目前只能证明机制与离线计数正确，不能宣称真实降本 ≥50% 或质量达标。

## 2. 执行范围与组织

- 隔离根：E:\\news\\.agents\\worktrees\\fast-release-2027-01-01\\（四仓分支均 fast-release/2027-01-01）。
- 原工作区 HEAD（执行前后均未变）：news feat/site-adapters 0e9bbdc；news-insight feat/semantic-search 6b0be4a；insight-web fix/nginx-api-key-passthrough f751c6d；androidapp main 9a22ba9。
- 执行流程：WP0 基线/合同冻结 → WP1–WP6 分角色并行实现（B crawler/outbound、C queue/runtime、D LLM/cost、E search、F Web、G Android）→ 独立 reviewer 两阶段/多轮审查与实现者修复 → lead 合入并重跑最终门禁 → WP7 隔离 E2E、WP8 安全复扫/加固、WP9 版本 manifest/备份恢复/回滚 dry-run/最终报告。
- 证据根目录：E:\\news\\.local\\fast-release-2027-01-01\\（wp0…wp9 各子目录）。

### 2.1 本地提交记录

| 仓库 | 提交 | 内容 |
| --- | --- | --- |
| news | cc65d94 | WP0 基线/合同冻结文档、计划与执行记录 |
| news | 6a8406d | WP8 基线证据与 news SBOM constraints LF 哈希修复 |
| news | ee7fedb | WP1 outbox 顺序/对账/总预算/busy 重试/基准（含两轮审查修复后的最终实现） |
| news | 6f84f90 | WP9 收尾文档、合同 additive 刷新、WP7 harness/结果 |
| news | f3401c1 | WP9 版本 manifest |
| news | 4617b3b | 最终报告引用修正 |
| news | 901ab0e | WP8 加固：归档 X-Content-Type-Options nosniff、配置备份 chmod 0600 与回归测试 |
| news-insight | 735002b | WP0 合同/SBOM/文档 |
| news-insight | 981f22b | WP2–WP4 实现（jobs/cancel/reconcile、legacy cache/成本治理、search 解耦/超时/基准） |
| insight-web | 4910957 | WP0 合同镜像与权威同步 + LF |
| insight-web | 39b89fc | WP5 实现 |
| androidapp | efc2350 | WP0 合同 fixture LF |
| androidapp | 827ce6c | WP6 实现 |

> 说明：WP2/WP3/WP4 因共享 worktree 的 settings.py/db.py/main.py/compose 等公共文件影响，整合为一个可构建提交 981f22b；各 WP 有独立报告、测试与审查证据，功能可由默认 legacy/off 开关及后续拆分回滚控制。

## 3. 最终运行结果（提交后集成树实测）

### 3.1 四仓门禁

| 仓/门禁 | 命令摘要 | exit | 实测结果 | 日志（E:\\news\\.local\\fast-release-2027-01-01\\wp9\\） |
| --- | --- | ---: | --- | --- |
| news compileall | python -m compileall -q <AGENTS 清单> | 0 | 成功 | final-news-compileall.log |
| news smoke | python smoke_test.py | 0 | SMOKE TEST PASSED | final-news-smoke.log |
| news api_smoke | python api_smoke.py | 0 | API SMOKE TEST PASSED | final-news-api-smoke.log |
| news ruff | ruff check . | 0 | All checks passed | final-news-ruff.log |
| news mypy | mypy | 0 | 91 source files no issues | final-news-mypy.log |
| news unittest | python -m unittest discover -s regression -t . -p test_*.py | 0 | **Ran 733 tests in 52.035s / OK (skipped=1)** | final-news-unittest.log |
| insight pytest | 进程内清代理 + sys.path 优先 worktree 后 pytest -q | 0 | **1180 passed, 1 warning in 275.08s** | final-insight-pytest.log |
| insight 静态 | compileall / ruff / mypy --no-incremental / yaml_lint | 0 | 4 项全过（mypy 85 files；YAML 2 files） | final-insight-*.log / static-gates.txt |
| Web Vitest | npm run test | 0 | **42 files / 651 tests passed** | final-web-vitest.log |
| Web 静态 | vue-tsc --noEmit / 只读 eslint / stylelint / build / git diff --check | 0 | 全过（build 既有 echarts >500kB warning） | final-web-*.log / static-gates.txt |
| Web Playwright | npx playwright test（全量 mock E2E） | 0 | **115 passed (2.6m)** | final-web-playwright.log |
| Android test+lint | gradlew :app:testDebugUnitTest :app:lintRelease --no-daemon --offline | 0 | **44 suites / 246 tests / 0 failed / 0 errors / 0 skipped**；lint **0 error / 384 warning** | final-android-test-lint.log |
| Android androidTest 编译 | gradlew :app:compileDebugAndroidTestKotlin --offline | 0 | 编译通过（6 个 Espresso 测试未运行，无设备） | final-android-androidtest-compile.log |
| WP7 E2E | run_e2e.py --run-id post-merge-final2-20270101 | 0 | **27 total / 23 passed / 0 failed / 4 blocked / 0 not_run** | wp7-post-merge-final.log；fast-release-wp7/results.json |
| 备份/恢复演练 | backup_restore_drill.py（合成临时库） | 0 | ok=true（news user_version=14；insight integrity ok；恢复前后行数/校验哈希一致） | fast-release-wp9/backup-restore-drill.json |
| 回滚 dry-run | compose config + 合同 delta + 演练 | n/a | 无破坏性 schema 降级；默认 legacy/off | fast-release-wp9/rollback-dry-run.json |

环境注意事项（非产品缺陷）：
- DSH pwsh 会向子进程重新注入本机代理变量（NO_PROXY 含 [::1]），导致 httpx 报 InvalidURL；insight 最终 pytest 使用 wp9/run_insight_pytest.py 在 Python 进程内清空代理并优先 worktree sys.path 后通过。
- 全新 Windows worktree 若未固化 LF，合同 fixture 哈希测试会在 CRLF 下失败；已用 .gitattributes -text 固化（news/insight/web/android 相关路径）。

### 3.2 WP7 隔离 E2E 逐用例结果（合入后最终运行）

| ID | 状态 | 用例 | 检查/说明 |
| --- | --- | --- | --- |
| E00 | passed | 隔离环境 readiness / ingest capabilities | 12 checks |
| E01 | passed | outbox 显式 v1 legacy drain → ingest → stage worker → projection | 11 checks |
| E02a | passed | outbox 默认模式保持 legacy v1（冻结契约） | 5 checks |
| E02b | passed | outbox 显式 OUTBOX_SEQ_V2=1 启用 v2 与稳定字段 | 8 checks（payload_version=2/source_seq/trace_id 实读） |
| E03 | passed | ingest seq 顺序/重复/乱序/冲突与不重复计费 | 27 checks |
| E04 | passed | 413 拆分：单条过大永久 dead，同批小事件不受影响 | 20 checks |
| E05 | passed | stage worker + fake LLM → analysis projection，物理调用数与账本一致 | 36 checks |
| E06 | passed | 关键词/语义/混合查询 API 与 coverage/fallback 字段 | 19 checks |
| E07 | passed | 收藏/历史/批量删除 mutation 与服务端幂等对账 | 24 checks |
| E08 | passed | 作业提交/幂等重放/状态轮询与错误态（stage ledger 投影） | 19 checks（独立 demo-mode job 服务） |
| E09 | passed | provider 503/非法 JSON/重试：失败或降级不伪造成功 | 21 checks |
| E10 | passed | provider circuit-open 与 cooldown 后 half-open 自愈 | 10 checks |
| E11 | passed | 预算耗尽：provider 零调用、阶段暂停不伪造成功 | 8 checks |
| E12 | passed | worker 强杀/重启：lease 过期回收续跑，不重复成功阶段 | 15 checks |
| E13 | passed | embedding 缺失：semantic 降级可见、embedding-health/补偿不伪造成功 | 9 checks |
| E13b | blocked | embedding 向量真实补偿（需 fake/local 模型后端） | 本轮 EMBEDDING_BACKEND=none 且禁真实 embedding；无 fake embedding 后端 |
| E14a | passed | reconciliation（reconcile CLI）零未解释 gap | 11 checks |
| E14b | passed | reconcile-health 只读检查：跨库 linkage 无未解释缺口 | 8 checks |
| E15 | passed | 共享 contract-v2 fixture 完整性/镜像一致性（权威+Web+Android） | 13 checks |
| E16 | passed | Web contract-v2 消费测试（Vitest） | 4 checks（64 tests） |
| E17 | passed | Android 契约/DTO 静态与既有 JVM 测试结果（不启动设备） | 3 checks |
| E17b | blocked | Android 真机/AVD Espresso、TalkBack、Macrobenchmark | 按边界未启动设备/AVD |
| E18 | passed | 实时隔离 API 响应与 contract-v2 expectations 核对（Web 真实后端契约） | 57 checks |
| E19 | blocked | Web 真实隔离后端 P0 E2E（Playwright） | 未执行真实后端 UI E2E；仅 E18 API 契约替代，不冒充 |
| E20 | passed | 秘密与边界扫描 | 3 checks |
| E21 | blocked | 20 并发 × 2h 稳定性/性能浸泡 | 需独立性能环境与连续 2 小时窗口，未跑 |
| E22 | passed | LLM 不可用（kill switch）时规则降级且明确非 LLM 引擎 | 11 checks |

**WP7 harness 修正透明记录**：初始基线 E02b/E08/E14a 失败部分源于 harness 检查或环境偏差，而非产品回归——E02b 只在 outbox.py 搜 OUTBOX_SEQ_V2（实现移至 analysis_contract.py）；E08 主服务 live 模式指向不可达 NEWS_BASE_URL，改为独立 demo-mode job 服务（主服务保持 live 以不影响 E03/E05 的 LLM 引擎断言）；E14a/E14b CLI 未带与服务一致的 LLM_MODEL/LLM_API_KEY/EMBEDDING_BACKEND 导致 stage_versions 不同，已对齐 env；每次运行使用全新 --run-id（旧目录已 seed 用户随机密码会导致 401）。修正后最终结果为 23 passed/0 failed/4 blocked。

### 3.3 备份/恢复与回滚 dry-run

- **备份/恢复**：对合成 news/insight 临时 DB 执行 SQLite Online Backup API → integrity_check + 行数/内容哈希校验 → 删除原库（含 WAL/SHM）→ 从备份恢复 → 再次校验 → `init_db` 重复初始化幂等；news user_version=14，insight 恢复前后一致，`ok=true`；未触碰生产数据。
- **回滚 dry-run**：通过 `docker compose config` 渲染并核对默认 flag，结论：新路由默认 legacy/off（OUTBOX_SEQ_V2=0、OUTBOX_DRAIN_ENABLED 空、STAGE_QUEUE_MODE=off、*_ENGINE_MODE=legacy、LLM_ROUTE_* 空、SEARCH_CANDIDATE_K/SEARCH_RERANK_K=0），DB 只有 additive 列（llm_attempts.provider/operation），无 destructive downgrade；旧二进制可忽略额外列。特别提示：既有默认 `STAGE_CACHE_ENABLED=1`、`RERANK_ENABLED=1` 虽未变，但 legacy cache 接入与 2.0s rerank 超时是新行为；回滚可设 `STAGE_CACHE_ENABLED=0`、`RERANK_ENABLED=0` 或调高 `RERANK_TIMEOUT_SECONDS`（如 3600 恢复旧无上限）、`SEARCH_CANDIDATE_K=0/SEARCH_RERANK_K=0`。

## 4. 各工作包执行结果

| WP | 状态/审查 | 关键变更与行为前后差异 | 新增/相关测试与证据 |
| --- | --- | --- | --- |
| WP0 基线/合同 | 完成 | 四仓基线实测、合同冻结快照、生产只读快照；修复 Web 合同镜像 10+4 字节漂移、insight SBOM model_manifest 哈希、LF 固化；PDF 不可得=BLOCKED | 基线报告/合同冻结/证据；wp0/gates 日志；Web contractV2 64 tests；supply chain 10 passed |
| WP1 news | DONE / PASS（2轮） | v2 事件增 outbox_seq/event_schema_version/稳定 trace_id；OUTBOX_SEQ_V2 默认关（v1 旧字段兼容）；总墙钟预算（默认30s）不耗 attempt、413 二分受 deadline；DB busy 有界重试（2次/总35s）；reconcile-outbox 只读 CLI + --fix-plan 默认 dry-run（显式 ID+limit、脱敏）；summary 回滚计数 bug 修复 | 新增 24+16 tests；最终 733 tests OK；ruff/mypy；bench 3+3 runs：wp1/bench/summary.json |
| WP2 insight | DONE / PASS（3轮） | stage-mode job 从 ledger 入队/投影（空阶段正确终态）；POST /v1/jobs/{id}/cancel；resume 仅重排未完成阶段；ingest 直接写目标 run 原子归属（消除临时 run 并发窗口）；ANALYZE_LOCK 统一 finally 释放；reconcile 纳入 embedding/AUX gap + 单项补偿（默认 dry-run、显式 ids/limit）；job API 时间统一 RFC3339 UTC ms Z | 新增 WP2 测试（jobs_stage/job_time/reconcile/review_fixes/review2_fixes）；最终全量 1180 passed |
| WP3 insight | DONE / PASS（2轮） | legacy analyze_batch 5 阶段接入持久 stage cache，命中零物理 provider 调用；key 绑 article_id/input_hash/真实上游依赖摘要（v3）；仅主引擎非降级缓存、上游降级跳过下游 store；429 Retry-After 严格下界/超上限不提前重试；单 stage kill switch；llm_attempts 增 provider/operation；成本报表 per-1000/成功文章/失败重试/token/P50-P95/cache 命中/unreconciled；LLM_ROUTE_<stage> 别名 | test_wp7_cache/resilience/routing 更新 + 4 新测试文件；全量 1180 passed（含 WP2/4 合入后）；mypy/ruff/yaml 过 |
| WP4 insight | DONE / PASS（2轮） | candidate_k 与 rerank_k 解耦（候选上限不放大 rerank）；rerank 超时/锁等待/异常按稳定 cosine 顺序降级不返回空集，additive rerank_applied/fallback_reason/candidate_k/rerank_k；QUERY_EMBED_CACHE 别名；5k/50k 3 轮基准、RSS 分进程/流式 | 新 tests/test_fr_wp4_search.py 19 tests；定向 312 passed；基准 wp4/bench |
| WP5 web | DONE / 代码 PASS（3轮）；发布验收 BLOCKED | A09 时序修复（只改测试加固，安全断言保留）；X-Request-ID traceId 可复制展示+统一安全错误文案；429/503 Retry-After 有界退避；Search/Category/Admin/Profile/Article 保留旧数据/局部重试/取消/锁/幂等；通知服务端确认后更新；sources/industries/tags auth namespace 缓存隔离/tags 单飞；懒图；Web Vitals 脚本 | Vitest 42 files/651 tests；Playwright 115 passed；Vitals JSON；真实后端 E2E opt-in 骨架（未跑） |
| WP6 android | DONE / 代码/JVM PASS（2轮）；设备/性能/无障碍 BLOCKED | UiPhase 扩至 STALE/job 全态，Category/Todo/Login/Admin/Profile 安全文案；Admin/Profile stale mutation 防护；Login/Todo generation；Jobs submit VM 单飞/幂等 key/202 轮询（未接 UI）；SavedState Category/Todo/Notifications；callTimeout 45s/清单150s；48dp/焦点静态修复 | 44 suites/246 tests/0 failed；lint 0 error/384 warning；androidTest 编译通过未跑 |
| WP7 E2E | DONE | 隔离 loopback + 合成数据 + fake LLM；27 cases | 23 passed/0 failed/4 blocked；fast-release-wp7/ |
| WP8 安全/依赖/迁移 | 可闭环项完成 | SBOM 哈希 LF 化并 .gitattributes；归档 nosniff；配置备份 chmod 0600；Web 镜像一致；合成库备份/恢复演练 | WP8 addendum；2 新 hardening tests；残余见 §8 |
| WP9 RC/交付 | 完成源码级交付 | 最终门禁、合同 additive 刷新、manifest、rollback dry-run、最终报告；RC_READY/SPEC_ACCEPTED 未授予、PRODUCTION_DEPLOYED 否 | fast-release-final-report / fast-release-wp9 |

## 5. 独立审查发现与修复闭环（质量过程事实）

| WP | 首轮/复审判定 | 发现的主要问题 | 修复结果 |
| --- | --- | --- | --- |
| WP1 | CHANGES_REQUIRED → PASS | H1 总预算截断消耗 attempt 导致未发送事件 dead；H2 compose 默认仍 auto/v2 且缺新 flag；M1 parse truncated 被覆盖/article_ids 超限静默；M2 entrypoint 缺 --db；M3 bench 硬编码路径；M4 immutable=1 风险 | 修复后独立复现翻绿；定向 129 tests、全量 731→733 tests OK |
| WP2 | CHANGES_REQUIRED → CHANGES_REQUIRED → PASS（3轮） | 轮1：空阶段 job 永久 running、id>before 误收养并发 run、cancelled 投影矛盾、stage/legacy 恢复泄漏 ANALYZE_LOCK、P2 项；轮2：R1 legacy resume 后 executor 前 cancel 仍泄漏锁、R2 ingest 与 run 归属非原子窄窗口 | 统一锁所有权；ingest_batch 直接写目标 run 原子归属；adopt 校验非 aborted/有 stage；独立复现均翻绿；全量 1180 passed |
| WP3 | CHANGES_REQUIRED → PASS | P1 下游缓存键未绑定真实上游结果，提取降级/分类降级会污染下游缓存（value 过期/标签越类）；P2 成本报表 success_articles 口径混淆；P3 cache TTL/撤销/容量、别名、kill switch reason | 下游 stage_input_hash 绑定上游真实依赖并升 v3；上游降级不 store；两复现场景回归通过；P2/P3 修复 |
| WP4 | CHANGES_REQUIRED → PASS | P1-1 只设 candidate_k 会放大 rerank 预算绕过上限；P1-2 50k 仅 1 轮不满足 ≥3 轮；P2-1 RSS 被 stage probe 全量物化放大；低风险并发 runner/空查询 reason 等 | resolve_top_k 护栏；50k 补 3 轮；RSS 分进程/流式；并发私有 flight；worker.start 失败恢复；P3 项修复 |
| WP5 | CHANGES_REQUIRED → CHANGES_REQUIRED → PASS（代码） | 轮1：管理员幂等重放丢失临时密码、刷新失败误报未生效、脱敏正则与 Login 原始消息、traceId 未展示；轮2：填初始密码创建账号误报临时密码缺失（N1）；低风险 AppNav Retry-After/站点幂等/报告清单 | 全部修复并经复审：Vitest 651、Playwright 115、A09 安全断言保留；真实后端 E2E/Vitals 列残余 |
| WP6 | CHANGES_REQUIRED → PASS（代码/JVM） | F1 Admin stale 态隐藏唯一重试入口；F2 AdminActivity 直出原始 e.message；F3 Category 401/403 文案动作不一致；F4 弱断言 | 增加 stale 刷新按钮/接线；adminGateErrorText 走 UiCopy；Category 统一重试；断言加固；246 tests/lint 0 error |

## 6. 基准、性能、成本与质量数据

### 6.1 WP1 DB 基准（隔离合成 5000 行 + 3000 行旧库，3 次运行）

| 指标 | 改动前基线（中位数） | 改动后（中位数） | 目标/说明 |
| --- | ---: | ---: | --- |
| 旧库 init_db 迁移耗时 | 546.42 ms | 583.65 ms | 无 schema 变更，差异属波动；6 次均 <1s |
| 10 条批写 P50 / P95 / P99 | 13.71 / 31.13 / 31.82 ms | 21.77 / 84.56 / 107.44 ms | 目标 ≤2s；6/6 全部通过；写放大 79.1→76.4（WAL 字节比） |
| 列表默认 P95 | 8.96 ms | 14.91 ms | 目标 ≤200ms |
| 第10页 P95 | 8.77 ms | 11.52 ms | 目标 ≤500ms |
| 详情 P95 | 5.65 ms | 5.36 ms | 目标 ≤100ms |
| 来源过滤 P95 | 12.22 ms | 14.65 ms | 目标 ≤500ms |
| 发布时间范围 P95 | 27.81 ms | 44.53 ms | 目标 ≤500ms |
| updated_desc 排序 P95 | 9.04 ms | 13.95 ms | 目标 ≤500ms |
| deadline 排序 P95 | 12.53 ms | 16.85 ms | 目标 ≤500ms |
| 全文关键词（4字/2字/无结果）P95 | 43.21 / 37.81 / 33.64 ms | 63.26 / 50.72 / 53.10 ms | 目标 ≤300ms |

原始 JSON：E:\\news\\.local\\fast-release-2027-01-01\\wp1\\bench\\（baseline-run1..3、optimized-run1..3、summary.json、portable-smoke.json）。结论：全部查询与批写目标在 6/6 运行通过；改动后的 busy 重试/预算逻辑目前只在隔离脚本验证，未压测极端争用。

### 6.2 WP4 搜索基准（mock 合成向量，3 轮独立重复；真实模型未调用）

| 规模/指标 | 5,000 行 | 50,000 行 |
| --- | ---: | ---: |
| 数据集 digest / DB bytes | 534c5128… / 30,851,072 | 140c9215… / 303,538,176 |
| e2e 独立子进程峰值 RSS（max / median） | 82.14 / 81.38 MB | 252.59 / 252.36 MB |
| stage probe 父进程峰值（流式，非生产 e2e RSS） | 98.14 MB | 272.57 MB |
| e2e cold P50 / P95 / P99 | 48.708 / 55.442 / 58.351 ms | **526.753 / 550.573 / 559.117 ms** |
| e2e warm P50 / P95 / P99 | 37.413 / 42.416 / 46.956 ms | **433.863 / 516.875 / 537.786 ms** |
| 主要瓶颈（50k warm） | — | vector_fetch_decode P50 309.594ms（vector_fetch 279.367 + decode 30.8）、merge 29.494、keyword_sql 44.905、cosine 13.352 |
| 达标判定 | mock/函数级 P50/P95/P99 <300ms（**非真实模型/非 HTTP 达标声明**） | **未达 ≤300ms**（mock/函数级 cold/warm P50 均 >300ms） |

口径限制：synthetic_fake_mock（fake runtime，rerank 仅 runner 开销）；cold = 新连接+清进程内 query cache，未丢弃 OS page cache；50k 在 Windows 本机 CPU 实测，非 Linux 容器/生产磁盘/真实模型，不代表真实语义质量（recall/nDCG/MRR 未测）。原始 JSON/MD/EXPLAIN：wp4\\bench\\size-5000、size-50000（旧全量物化探针归档 bench-initial-v1，不可当生产 e2e RSS）。

### 6.3 Web Vitals（最终 dist + mock API，2 profile × 3 次冷缓存中位数；本机非真实网络/未节流）

| Profile | appMountedAt | FCP | LCP | CLS | INP proxy | route transition | long tasks | 滚动堆增量 | JS transfer |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| desktop 1440×900 | 237 ms | 188 ms | 180 ms | **0.2397** | 16 ms | 312 ms | 1 (91ms) | 23,480 B | 226,385 B |
| mobile 390×844 | 211 ms | 172 ms | 172 ms | **0.52374** | 16 ms | 308 ms | 1 (82ms) | 23,490 B | 226,385 B |

结论：LCP/route/长任务/传输入有真实本地数据；**CLS 偏高是明确残余**（desktop 0.24 / mobile 0.52 均远高于常见 good 阈值 0.1），且缺 125–150% zoom 档位与基线对比；未优化/未 waiver。数据：wp5/web-vitals-results.json。

### 6.4 成本与质量（不能宣称已达标）

- 本轮未调用真实付费 LLM/embedding，无供应商账单/真实失败重试花费对账；成本报表新增 analyzed_success_articles/cost_per_success_article 口径并明确 unreconciled。
- 生产只读快照（历史时点 12:05 +08）：llm_attempts 199（success 161）、累计费用 1.630702 CNY、pricing 2026-12-31.deepseek-v4.1-flash-1214.peak-cny；该数字不是本轮产生的收益。
- 既有规范质量门（历史证据）未达：无合规人工双人 blind gold；单人参考诊断分类/行业/价值/要素抽取均低于 90% 目标；本轮未生成/伪造新 gold，保持 legacy/shadow 默认。
- 机制已就绪：stage cache key 全因子与命中零物理调用测试、provider/operation 成本账本、预算/并发/熔断/kill switch、降级可见不伪造成功；可在获得小样本真实调用授权后做账单对账与每篇成功成本对比。

## 7. 合同、数据库与开关变化

### 7.1 合同快照（WP0 冻结 → WP1–WP6 additive 刷新）

| 文件 | WP0 SHA-256 | 集成后 SHA-256 | 变化 |
| --- | --- | --- | --- |
| news-openapi.json | bcc45d4064ada8d1e1760cf90b0d3f7b2ee561dc5ca303f6cbc620e7cff4314b | 同左 | 未变（17 paths/20 schemas） |
| news-insight-openapi.json | a21278a4113586d9c05abdbcf53606f58e869c4dd0bba654f738007db4c0fb1f | 722b5050544f81b1c3cf4108942e87239b1bb02dc86a5f3dbf4208fd8e8e32db | +1 path POST /v1/jobs/{job_id}/cancel（51 paths/18 schemas） |
| news-schema.json | 217e924ce4242588db6b1195b26fce28f216e6d1043db732498f6f0f6f688ce3 | 同左 | 未变（user_version=14，8 表/39 索引） |
| news-insight-schema.json | 904a3a198f5fb872e6c9b47660e08ed0a9b93d6e37ff6fe41f5fba39033f88c0 | 2b5fb4a34e3eb9dc872770d82a923e780a067bb89ed9e8cfe4b9c3c1ca103326 | 39 表/113 索引不变；llm_attempts 增 provider/operation |
| shared-fixtures-sha256.json | 7457e595372a5e0b29646a47a51662a5281a7eefced4c3e153d60b1509c7a424 | 同左 | 该清单为同步前基线，仍记录当时 Web v1 4 个 / v2 10 个字节差异，不能单独证明最终一致；同步后仅由 WP7 E15 复验 **contract-v2** 镜像：权威/Web/Android contract-v2 逐字节一致、三处 `node verify.mjs` exit 0、无多余文件（`fast-release-wp7/results.json` E15，13 checks passed；E16 仅运行 Web contractV2 Vitest passed）；**v1（contract/）镜像同步后未复验**，不据此宣称一致 |
| contracts/manifest.sha256 | e65ce90b800e3fb0294b32f0543316d2966fa4f07f123bcb6b735d7be47c8411 | 41887965fb04bc3ac1f94826ec4053ff77ec71b55c4fa4b0b65a3c8cd9a17339 | 上列 5 文件清单 |

无破坏性 API/schema 变更；旧字段/错误 envelope/分页契约保持；旧客户端兼容。

### 7.2 关键 Feature Flag 默认值（compose config 实测）

| 服务 | Flag | 默认值 | 回滚/备注 |
| --- | --- | --- | --- |
| news | OUTBOX_DRAIN_ENABLED | 空（关） | 保持关闭；开启需 readiness 门通过 |
| news | OUTBOX_SEQ_V2 | 0（legacy v1） | 显式 1 才协商/使用 v2；OUTBOX_EVENT_SCHEMA 显式覆盖仍兼容 |
| news | OUTBOX_EVENT_SCHEMA / OUTBOX_READINESS_REQUIRE_SCHEMA_V2 | 空 | 默认不强制 v2；回滚设 v1/空 |
| news | OUTBOX_TOTAL_TIMEOUT_SECONDS | 30 | 总墙钟预算；可按网络调优 |
| news | DB_BUSY_RETRY_* | 2 次 / 0.05 / 0.5s / 总 35s | 显式有界重试；耗尽抛 DbBusyRetryExhausted |
| insight | STAGE_QUEUE_MODE | off | 回滚/默认 legacy analyze_batch |
| insight | CLASSIFY/RELEVANCE/TAGS/EXTRACTION/VALUE_ENGINE_MODE / LLM_ROUTE_* | legacy / 空 | 默认不走 rules/canary；显式配置才改变 |
| insight | LLM_KILL_SWITCH / LLM_KILL_SWITCH_<STAGE> | 0 / 未启 | 单 stage kill switch 默认关 |
| insight | STAGE_CACHE_ENABLED / QUERY_EMBED_CACHE_ENABLED | 1 / 1 | 既有默认；**legacy cache 接入是新行为**，回滚设 STAGE_CACHE_ENABLED=0 |
| insight | RERANK_ENABLED / RERANK_TIMEOUT_SECONDS | 1 / 2.0 | 既有开启；**2.0s 超时是新行为**，回滚设 RERANK_ENABLED=0 或调高超时（如3600） |
| insight | SEARCH_CANDIDATE_K / SEARCH_RERANK_K | 0 / 0 | 0=legacy 回退（rerank_k 回退 min(per_category,rerank_max)） |
| insight | SEARCH_MODE / EMBEDDING_BACKEND | semantic / local | compose/.env.example 已透传；默认未变 |

## 8. 残余缺口/阻塞登记（下一步方案设计输入）

| ID | 领域 | 当前证据/状态 | 是否阻断 | 下一步建议/验收口径 | 依赖/授权 |
| --- | --- | --- | --- | --- | --- |
| G1 | RC 构建/CI | 四仓本地提交、门禁绿、manifest 为源码级；未构建四容器镜像/digest，未在干净 clone CI 从零跑 | **阻断 RC_READY** | 从提交干净 clone/CI 构建 news/insight/web 镜像并记录 digest/SBOM；全部门禁从零重跑；产出可复现 RC 制品 | 授权环境/网络/镜像仓库；insight 模型下载与许可 |
| G2 | Web 真实后端 E2E | WP5 提供 playwright.real.config.ts + 4 个骨架用例（未实跑），E19 blocked；E18 API 契约 57 检查通过 | 阻断发布验收（非代码回归） | 启动隔离 insight 临时 DB/合成用户，补齐登录/列表/搜索/详情/收藏（含取消）/job/管理员 CRUD，真实后端跑通并保存日志/截图 | 隔离后端环境/合成种子；无生产 |
| G3 | Web 性能 | Vitals 本地 mock 实测：desktop CLS 0.2397 / mobile 0.52374；缺 125–150% zoom、无基线对比 | 阻断性能验收 | 定位 CLS 来源（字体/异步区块骨架/图片占位），补 zoom 档位与基线，3 次中位数复测/设门限；否则负责人 waiver | 前端性能预算/产品确认 |
| G4 | Android 设备/性能/无障碍 | 仅 JVM 246 tests + lint + androidTest 编译；无 AVD/真机、TalkBack/对比度/键盘、Macrobenchmark/Perfetto；Jobs submit 仅 VM 未接 UI；callTimeout 单次调用上限；Login 仓库层取消竞态、SavedState Bundle 容量未真机验证 | 阻断 WP6 全量验收 | 在可用 AVD/物理设备运行 Espresso/旋转/杀进程/弱网/无障碍；加 Macrobenchmark/BaselineProfile/Perfetto；如产品需要再接 Jobs submit UI | 设备授权/AVD；产品范围确认 |
| G5 | 搜索 50k 性能/真实 rerank | 50k mock e2e warm P50 433.9ms/cold P50 526.8ms（>300ms）；瓶颈 vector_fetch 279ms/decode 30.8ms（warm）；真实模型/HTTP/recall/nDCG 未测；2.0s rerank 超时需目标硬件 p95；超时 worker 不可强杀 | 阻断性能/真实模型门 | 优化向量读取/解码（列式/分块/量化/二进制/候选前置过滤/FTS/ANN 评估，先 ADR+benchmark），并在目标硬件测真实模型 rerank p95、设计超时不可杀 worker 的隔离/进程边界与监控 | 性能环境、真实模型权重/授权；ANN 决策 |
| G6 | 稳定性/真实 embedding | 20 并发×2h mixed soak 未跑（E21）；E13b 真实/fake embedding 补偿未跑；无生产等价单/多 worker HTTP P95 | 阻断稳定性/性能门 | 建独立性能环境跑 2h soak（20 并发、冷/热、慢读者、worker 重启）；提供 fake/授权本地 embedding 后端跑 E13b（缺 embedding 补偿、语义 fallback、coverage） | 独立 perf 环境；embedding 后端/权重授权 |
| G7 | LLM 成本/质量 | 无真实付费调用/账单对账；无合规人工双盲 gold；既有单人诊断分类/抽取等低于目标；本地模型权重/许可未准入 | 阻断 SPEC_ACCEPTED/降本声明 | 获取 PDF 原文；组织人工双盲标注+仲裁 frozen gold；获授权小样本真实 provider 基准+账单对账；按 stage 设 canary/回滚门；未过质量门保持 legacy/shadow | 人工标注资源、预算/密钥授权、法务/负责人签核 |
| G8 | 安全/依赖/运维 | Web echarts MEDIUM、insight pillow MEDIUM 未处置；Android 未重扫；web/android 无 LICENSE/NOTICE、SBOM/SCA 未入 CI；compose 无 mem/cpu/pids/ulimits，news 容器 root；retention 策略冲突（insight 自动硬删除）；账号导出/删除缺失；news admin CRUD 无幂等/审计；真实 nginx/外网渗透/慢读者未测 | 阻断 SPEC_ACCEPTED/发布 | 处置/接受 CVE 并记录 owner；SBOM/许可证/SCA 入 CI；补资源上限与非 root；retention 改 policy+dry-run 待批；补账号导出/删除与 admin 幂等/审计；真实 nginx -t/安全回归 | 运维/法务/安全负责人决策；可能需生产只读演练授权 |
| G9 | 规范原文 | PDF 原文本机不可得；仅旧派生文本/旧矩阵历史口径 | 阻断规范原文验收 | 提供 PDF 原文或正式接受引用限制；逐页复核并更新矩阵 | 负责人提供文件/签核 |
| G10 | 一致性/技术债 | worker/ingest 的 stage_input_hash 与 legacy 下游 key 不共享；stage_queue Retry-After 上限与 LLM 客户端策略需对齐；reconcile 只读活动 WAL 仍可能更新 -shm（有 warnings）；WP2 重叠 job 共享 owner run 语义；cancelled 无独立 DB 列 | 非阻断但需跟踪 | 统一 stage key/版本模型与 Retry-After 策略；在文档/监控明确 reconcile shm 限制；如需独立 cancel 审计增 additive 列 | 架构评审/后续迭代 |
| G11 | 证据/可复现 | WP7 harness 需修正环境后跑（见 §3.2）；测试环境代理注入导致 httpx InvalidURL；WP7 每次需全新 run-id | 不阻断 | 固化 CI/脚本的进程内清代理与 worktree sys.path；CI 缓存干净 run 目录；harness 已入库 fast-release-wp7/ | 测试基础设施 |

## 9. 下一步方案设计建议（供讨论/决策）

### 9.1 需要负责人先决策的点

| 决策 | 选项 | 建议/影响 |
| --- | --- | --- |
| D1 RC 构建环境 | A) 授权在隔离环境构建四镜像+干净 CI B) 仅源码候选暂缓 | 选 A 才能申请 RC_READY；需确定镜像仓库/网络/模型权重下载方式 |
| D2 质量门槛 | A) 正式人工双盲标注+仲裁（约数百人时） B) 业务 waiver 接受单人参考/降低门槛并书面签核 | 无 gold 无法 SPEC_ACCEPTED；建议先锁定规范分层口径与预算 |
| D3 真实 LLM 小样本 | A) 授权预算内小样本真实调用+账单对账 B) 继续 mock/离线 | 只有 A 能证明真实每篇成功成本降幅；需约定 provider/模型/预算上限/kill switch |
| D4 50k 性能路线 | A) 先优化读取/解码/索引并复测 B) 评估 ANN/向量库（需 ADR） C) 接受当前延迟并明示 | 当前 mock P50 >300ms 未达；建议先做 A（量化/列式/FTS/hybrid 候选过滤）拿到 profile 再决定 B |
| D5 Retention/资源上限 | 是否将 insight 自动硬删除改为 policy+dry-run 审批门、是否补 compose limits/非 root | 涉及生产行为/运维，需负责人/运维批准，建议先在 RC 配置中显式设置 |
| D6 客户端范围 | Android Jobs submit UI 是否纳入；真实后端 Web E2E 与设备矩阵资源 | 影响 WP6/WP5 验收关闭时间；建议先完成真实后端 E2E 骨架补齐与至少一台 AVD+一台物理设备 |

### 9.2 建议分期路线（按门禁，不按日历）

**Phase A — 收口 RC（目标：从“源码候选”到 RC_READY）**
- A1 在授权隔离环境从四仓提交干净 clone 构建镜像（news/insight/web）并生成 digest/OpenAPI hash/SBOM/迁移版本 manifest；CI 从零跑 lint/type/test/contract/security/build。
- A2 补齐并实跑 Web 真实隔离后端 P0 E2E（登录、列表、搜索、详情、收藏/取消、job、管理员 CRUD），保留原始日志/截图。
- A3 Android 在可用 AVD + 物理设备运行 Espresso/旋转/杀进程/弱网，补 TalkBack/对比度/键盘/字体检查与 Macrobenchmark/Perfetto 基线（或明确 waiver）。
- A4 独立性能环境跑 20 并发×2h mixed soak 与生产等价 1-worker HTTP P95；跑 E13b（fake/授权 embedding 后端）与慢读者/重启故障注入。
- A5 安全收口：CVE 处置/接受记录、web/android SBOM+LICENSE 入 CI、compose 资源上限/非 root 草案、retention policy+dry-run 草案；产出 RC 回滚 runbook 演练报告。
- 出口门：上述全部有原始机器结果与证据、无 P0/P1、默认 flag legacy/off、回滚演练通过、数据无丢失 → 方可授予 RC_READY。

**Phase B — 性能与成本/质量验证（目标：把优化收益变成可签核数据）**
- B1 50k 搜索：按 profile 结果优化向量读取/解码（如按需列投影、分块解码、量化/紧凑存储、预过滤后 top-K、批量矩阵乘优化）和评估 ANN（写 ADR），冻结查询集与 recall/nDCG/MRR 质量门；在目标 Linux 环境复测 cold/warm P95 与 RSS。
- B2 真实模型 rerank：在目标硬件测 p95，决定超时阈值/进程隔离/可取消设计（避免超时 worker 长期占用导致后续 rerank_busy）；覆盖真实模型不可用/超时的降级与监控。
- B3 成本/质量：在授权预算内跑小样本真实 LLM（含失败/重试/缓存命中场景），用 provider 账单对账；人工双盲 gold+仲裁按规范分层冻结；按 stage 评估 rules/cache 质量与业务非劣门，未过保持 legacy/shadow。
- B4 生产只读/灰度预演：只读 preflight/备份验证、flag canary 小比例、自动停机条件（错误率/队列 oldest age/unexplained gap/质量/成本/P95/内存）与回滚演练；生产发布另行授权。

**Phase C — 生产发布（不在当前授权内）**
- 按既有运维流程分批灰度（只读客户端→写入/LLM 路由逐步），每步核对指标与停止条件；PRODUCTION_DEPLOYED 只能由授权发布流程确认。

### 9.3 可直接立项的下一步工作包草案（供筛选）

| 建议编号 | 工作包 | 范围/验收 | 估测依赖 |
| --- | --- | --- | --- |
| N1 | RC 镜像与干净 CI 构建 | 四仓干净 clone + Docker build/digest/SBOM + CI 从零门禁全绿；生成 RC manifest/制品 | D1、环境/网络 |
| N2 | Web 真实后端 E2E 补齐 | 真实隔离 insight + 合成用户/数据，覆盖登录/列表/搜索/详情/收藏取消/job/管理员 CRUD；保存原始结果/截图 | 隔离后端、N1 前后均可 |
| N3 | Android 设备/性能/无障碍实测 | AVD+物理设备 Espresso/生命周期/弱网；Macrobenchmark/Perfetto；TalkBack/对比度/焦点；Jobs submit UI 视范围 | D6/设备 |
| N4 | 2h soak/性能环境/E13b | 独立 perf 环境 20 并发×2h、生产等价 worker、embedding 补偿、慢读者/重启注入 | 性能环境、授权 |
| N5 | 50k 搜索优化 + 真实模型 rerank 治理 | profile→优化/ADR→benchmark 3 轮；目标 ≤300ms 或明确未达；真实模型 p95/降级/worker 隔离 | D4、真实模型 |
| N6 | 人工 gold 与真实成本对账 | 规范 PDF 原文/签核口径；双盲标注+仲裁 frozen gold；授权真实 provider 小样本+账单对账+每篇成本报表 | D2/D3、人工预算 |
| N7 | 安全/运维收口 | CVE 处置/接受、SBOM/许可证 CI、compose limits/非 root、retention 审批、账号导出/删除、admin 幂等/审计、真实 nginx/渗透回归 | 安全/运维/法务 |
| N8 | 一致性与技术债小包 | worker/legacy stage key 统一、Retry-After 策略对齐、cancel 审计列评估、reconcile WAL -shm 限制文档/测试 | 架构评审 |

## 10. 复现命令与注意事项

- 四仓提交与工作树：E:\\news\\.agents\\worktrees\\fast-release-2027-01-01\\{news,news-insight,insight-web,androidapp}。
- news：E:\\news\\.venv\\Scripts\\python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"；smoke_test.py；api_smoke.py；ruff check .；mypy。
- insight：E:\\news-insight\\.venv\\Scripts\\python.exe，须在 Python 进程内清空代理并设 NO_PROXY=localhost,127.0.0.1,::1（或使用 wp9/run_insight_pytest.py），cwd=worktree；pytest -q；ruff check app tests tools；mypy --no-incremental；tools/yaml_lint.py。
- Web：npm run test；npx vue-tsc --noEmit；npx eslint . --ext .ts,.vue（只读，勿用带 --fix 的 npm run lint）；npm run lint:style；npm run build；npx playwright test。
- Android：JAVA_HOME=D:\\zulu21.34.19-ca-jdk21.0.3-win_x64；ANDROID_HOME=D:\\androidstudio\\android-sdk；gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --offline；:app:compileDebugAndroidTestKotlin。
- WP7：在 E:\\news\\.local\\fast-release-2027-01-01\\wp7（或 fast-release-wp7 副本）运行 E:\\news\\.venv\\Scripts\\python.exe -B -X utf8 run_e2e.py --run-id 全新ID；必须用新 run-id。
- 详细证据/审查/实现报告在 E:\\news\\.local\\fast-release-2027-01-01\\（wp0…wp9）；已纳入 git 的关键文档在 news worktree docs/implementation-reports/fast-release-*。

## 11. 交付文档索引

| 文档 | 路径 |
| --- | --- |
| 最终报告 | E:\\news\\.agents\\worktrees\\fast-release-2027-01-01\\news\\docs\\implementation-reports\\fast-release-final-report-2027-01-01.md |
| 本汇报 | E:\\news\\.agents\\worktrees\\fast-release-2027-01-01\\news\\docs\\implementation-reports\\fast-release-run-execution-results-2027-01-01.md（另复制 E:\\news\\docs\\implementation-reports\\） |
| 基线报告 | ...\\fast-release-baseline-2027-01-01.md |
| 合同冻结 | ...\\fast-release-contract-freeze-2027-01-01.md |
| 执行记录 | ...\\fast-release-execution-log-2027-01-01.md |
| WP7 harness/结果 | ...\\fast-release-wp7\\README.md、results.json、run_e2e.py、common.py、fake_llm.py、news_helper.py、seed_insight_users.py |
| WP8 安全补充 | ...\\fast-release-wp8-security-addendum-2027-01-01.md |
| WP9 门禁/manifest/回滚/演练 | ...\\fast-release-wp9\\final-gates.md、version-manifest-2027-01-01.json、rollback-dry-run.json、backup-restore-drill.json |
| 合同快照 | ...\\fast-release-contracts\\（README、OpenAPI/schema、manifest.sha256） |