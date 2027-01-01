# 全系统提速与 LLM 降本版本：最终报告（2027-01-01）

- **Run ID**：fr-20270101-1200
- **执行方式**：执行 lead 统筹；四仓隔离 worktree（E:\\news\\.agents\\worktrees\\fast-release-2027-01-01\\<repo>，分支均 fast-release/2027-01-01）；WP0 基线/合同冻结 → WP1–WP6 并行实现 → 独立 reviewer 复核与多轮修复 → lead 合入/最终门禁 → WP7 E2E、WP8 安全、WP9 回滚/报告。
- **生产边界**：未触碰生产 E:\\newsdocker\\v3 的容器/配置/DB；未部署、未迁移、未重启、未 resume、未 drain、未调用真实付费 LLM/embedding；原四仓工作区未清理/未 reset。只读快照见 [baseline evidence](fast-release-baseline-evidence/production-readonly-snapshot.md)（生产仍 1.2.0、news v13、insight user_version=2、outbox pending 493、job queued/circuit_open，时间 2027-01-01 约 12:05 +08）。
- **规范原文限制**：规划 PDF 原文本机不可得（有界搜索 0 命中；仅有旧派生文本，非原文）；规范条款引用沿用既有 WP11 矩阵历史口径，本轮未宣称重新核对 PDF 原文。

## 1. 结论矩阵（明确区分）

| 结论 | 判定 | 依据 / 未满足项 |
| --- | --- | --- |
| **RC_READY** | **未授予（有条件）** | 源码候选已具备：四仓集成分支提交、最终全量门禁全绿、合同 additive 刷新、WP7 合入后 23 passed/0 failed/4 blocked、隔离备份恢复演练通过、rollback dry-run 完成。**未满足**：四仓干净容器镜像构建/镜像 digest 与 SBOM 绑定未执行（Docker 完整构建未跑）；未在全新 clone/CI 从零跑全部门禁；Web 真实隔离后端 P0 E2E 未执行（仅真实隔离 API 契约 E18 57 检查）；Android 真机/AVD/TalkBack/性能未测；20 并发 × 2h soak 未跑。 |
| **SPEC_ACCEPTED** | **未授予** | 规范 PDF 原文不可得；无合规人工双人盲标/仲裁 gold（≥500 篇/≥50 来源/每层≥10），历史单人诊断未达分类/抽取 ≥90%；真实 LLM 账单对账与 ≥50% 实际降本未验证；Web 真实后端 E2E/移动真机（含手机浏览器/应用内浏览器）未测；残余 CVE（Web echarts MEDIUM、insight pillow MEDIUM 无修复版本）与许可证/资源/retention 审批项未闭环。 |
| **PRODUCTION_DEPLOYED** | **否** | 未获发布授权，未改生产容器/配置/DB；所有新开关生产默认保持 legacy/off（见 §8）。 |

## 2. 集成分支提交

| 仓库 | 提交链 | 说明 |
| --- | --- | --- |
| E:\\news | cc65d94 → 6a8406d → ee7fedb → 901ab0e → 本文档提交 | WP0 基线/合同；WP8 基线/SBOM；WP1；WP8 加固；WP9 文档 |
| E:\\news-insight | 735002b → 981f22b | WP0 合同/SBOM/文档；WP2–WP4 实现（共享 worktree 并行开发；因 settings/db/main/compose 跨 WP 共享，整合为一个可构建提交；各 WP 有独立报告/测试/审查与按 WP 开关） |
| E:\\insight-web | 4910957 → 39b89fc | WP0 合同镜像/LF；WP5 |
| E:\\androidapp | efc2350 → 827ce6c | WP0 LF；WP6 |

> 注：四仓提交仅本地 integration 分支，未 push；每仓原工作区仍保留用户原有 dirty/untracked 状态。WP1–WP6 均有独立实现报告、独立 reviewer 首轮/复审报告与修复验证（证据在 E:\\news\\.local\\fast-release-2027-01-01\\<wp>\\）。

## 3. 最终门禁（提交后集成树，实际命令/exit/数量）

| 仓 | 门禁 | 结果 |
| --- | --- | --- |
| news | compileall / smoke_test.py / api_smoke.py / ruff check . / mypy / unittest discover regression | 全部 **exit 0**；Ran 733 tests in 52.035s / **OK (skipped=1)**（含新增 WP1 24+16 与 WP8 2 测试）；mypy 91 source files；证据 wp9/final-news-* |
| news-insight | pytest -q（进程内清代理 + worktree sys.path 优先）/ ruff / mypy / yaml_lint / compileall | **1180 passed, 1 warning in 275.08s, exit 0**；静态 4 项 **exit 0**（mypy 85 files；YAML 2 files）；证据 wp9/final-insight-* |
| insight-web | npm run test / vue-tsc --noEmit / 只读 eslint / stylelint / build / git diff --check / Playwright | Vitest **42 files / 651 tests passed**；全部静态 exit 0；Playwright **115 passed (2.6m), exit 0**；证据 wp9/final-web-* |
| androidapp | gradlew :app:testDebugUnitTest :app:lintRelease --no-daemon --offline；:app:compileDebugAndroidTestKotlin | **exit 0**；**44 suites / 246 tests / 0 failed / 0 errors / 0 skipped**；lint **0 error / 384 warning**；androidTest 仅编译 exit 0（未连设备/AVD）；证据 wp9/final-android-*、wp6 XML |
| WP7 隔离 E2E | run_e2e.py --run-id post-merge-final2-20270101 | **27 total / 23 passed / 0 failed / 4 blocked / 0 not_run，exit 0**；结果复制到 fast-release-wp7/results.json；4 blocked：E13b（未用真实/fake embedding 后端）、E17b（Android 设备/TalkBack/Macrobenchmark）、E19（Web 真实后端 Playwright P0 未跑，E18 真实隔离 API 契约 57 检查替代）、E21（20 并发×2h soak 未跑）。 |
| 备份/恢复演练 | 合成 news/insight 临时库 Online Backup→校验→删除→恢复→校验→重复 init | ok=true，news user_version=14 / insight 完整性 ok，无生产触碰；fast-release-wp9/backup-restore-drill.json |
| Rollback dry-run | compose config 渲染 + 合同 delta + 隔离演练 | 无破坏性 schema 降级；默认 legacy/off；fast-release-wp9/rollback-dry-run.json |

### 3.1 WP7 最终 E2E 覆盖（23 通过）

覆盖：默认 legacy v1 drain→ingest→stage worker→projection；显式 OUTBOX_SEQ_V2=1 v2（outbox_seq/event_schema_version/trace_id、source_seq）；ingest seq 乱序/重复/冲突与不重复计费；413 拆分单条 dead 不连带；stage worker+fake LLM 物理调用数=账本；关键词/语义/混合查询与 coverage/truncation/fallback；收藏/历史/批量删除/幂等/job 提交/stage ledger 投影/恢复字段；provider 503/非法 JSON/熔断 half-open/预算耗尽/kill switch 规则降级不伪造成功；worker SIGKILL 后 lease 回收续跑不重复成功阶段；embedding 缺失 semantic 降级可见与 health/补偿不伪造；reconcile 零未解释 gap（embedding_missing 解释为 backend none）；reconcile-health 跨库无 unexplained；contract-v2 三处逐字节一致 + verify + Web Vitest 64；Android 静态/既有 JVM 结果；真实隔离 API 与 contract-v2 expectations 57 检查；秘密/边界扫描；kill switch 规则降级。

**WP7 harness 修正说明（透明记录）**：基线跑出 E02b blocked、E08/E14a failed 部分属 harness 环境/检查偏差而非产品回归——E02b 只在 outbox.py 搜 OUTBOX_SEQ_V2（实现移至 analysis_contract.py）；E08 主 insight 以 live 模式指向不可达 NEWS_BASE_URL，改为独立 demo 模式 job 服务（保留主服务 live 以免影响 E03/E05 的 LLM 引擎断言）；E14a/E14b CLI 未携带与服务相同的 LLM_MODEL/LLM_API_KEY/EMBEDDING_BACKEND 导致 stage_versions 计算不一致，已对齐 env；每次运行使用全新 --run-id（避免旧 run 目录已 seed 用户随机密码导致 401）。修正后上述用例全部通过，最终 harness 副本与结果已入 fast-release-wp7/。

## 4. WP1–WP6 交付与独立审查结果

| WP | 实现要点 | 独立审查 | 主要残余/限制 |
| --- | --- | --- | --- |
| WP1 news | OUTBOX_SEQ_V2 默认关（v2 含 outbox_seq/event_schema_version/稳定 trace_id）；v1 兼容；总墙钟预算与 413 二分 deadline 不耗 attempt；DB busy 有界重试；只读 reconcile-outbox CLI + dry-run fix-plan（脱敏/显式 ID+limit）；迁移/写放大基准；summary 回滚计数 bug 修复 | **PASS**（两轮：H1/H2/M1–M4 修复验证） | 活动 WAL 读仍可能更新 -shm（DB/WAL 字节不变，有 warning）；compose 仅 config+模拟验证未起容器；默认 30s 总预算/35s busy 预算最坏延迟需压测确认 |
| WP2 insight | stage-mode jobs 从 ledger 入队/投影；cancel API；stage-backed resume 仅重排未完成阶段；空阶段 job 正确终态；ingest 直接写目标 run 原子归属（消除临时 run 竞态）；ANALYZE_LOCK 统一所有权；reconcile embedding/AUX gap + 单项补偿（默认 dry-run）；job API RFC3339 UTC ms Z | **PASS**（三轮：4 P1+2 残余+锁/原子归属修复验证） | 重叠 job 共享 owner run 为既定语义；cancelled 无独立 DB 列（从 finished_at 派生）；legacy 运行中 cancel 不能中断已发同步分析调用；无多主机分布式 lease |
| WP3 insight | legacy analyze_batch 五阶段接入持久 stage cache（命中零物理调用；key 绑定 article_id/input_hash/真实上游依赖摘要，cache v3；仅主引擎非降级缓存；上游降级跳过下游 store）；严格 Retry-After 下界/超上限不提前重试；单阶段 kill switch；llm_attempts additive provider/operation；成本报表 per-1000/成功文章/失败重试/token/P50-P95/cache 命中/unreconciled；LLM_ROUTE_<stage> 别名 | **PASS**（两轮：下游缓存键绑定/降级守卫/P2/P3 修复验证） | 真实 LLM 账单未对账（报表明确 unreconciled）；真实供应商费用/降本未验证；worker 侧 stage_input_hash 与 legacy 下游 key 不共享（已披露）；质量 gold/规则阈值未过门，默认 legacy |
| WP4 insight | candidate_k 与 rerank_k 解耦（护栏防 candidate_k 放大 rerank）；rerank 超时/锁等待/异常按稳定 cosine 顺序降级、不返回空集、不泄漏线程，additive rerank_applied/fallback_reason 等；QUERY_EMBED_CACHE 别名；5k/50k 基准 3 轮（mock，RSS 分进程/流式） | **PASS**（两轮：P1-1/P1-2/P2-1+低风险修复验证） | **50k mock 端到端未达 ≤300ms**（cold P50 526.753 / warm P50 433.863ms；瓶颈向量读取+解码）；5k mock 函数级 P50/P95/P99 48.708/55.442/58.351（cold）、37.413/42.416/46.956（warm）；真实模型/HTTP/recall/nDCG 未测；2.0s rerank 超时需目标硬件验证 p95，超时 worker 不可强杀 |
| WP5 web | A09 时序稳定性修复（仅测试加固，redirect 安全断言保留）；X-Request-ID traceId 与统一安全错误文案；非作业 429/503 Retry-After 有界退避；Search/Category/Admin/Profile/Article 状态保留旧数据/局部重试/取消/锁/幂等；通知服务端确认后更新；词表缓存 auth namespace/tags single-flight；Web Vitals 脚本实跑 | **PASS（代码）**；发布验收 **BLOCKED** | 真实隔离后端 P0 E2E NOT_EXECUTED（提供 opt-in harness 骨架）；Web Vitals CLS 偏高（desktop ~0.24 / mobile ~0.52）未优化、缺 125–150% zoom/基线；A09 仍受 Vite 首次编译速度影响；安全文案为模式过滤非严格白名单 |
| WP6 android | UiPhase 覆盖 STALE/job 全态与 UiCopy 安全文案；Admin/Category/Todo/Login 错误统一；Profile/Admin stale mutation 防护；Login/Todo generation 丢弃迟到；Jobs submit VM 单飞/幂等 key/202→轮询（未接 UI）；SavedState Category/Todo/Notifications；HttpTimeouts callTimeout（普通 45s/清单 150s）；48dp/对话框焦点静态修复 | **PASS（代码/JVM）**；设备/性能/无障碍 **BLOCKED/NOT_MEASURED** | Jobs 提交 UI 未接（仅 VM+测试）；真机/AVD、旋转/杀进程、TalkBack、对比度/键盘/Macrobenchmark/Perfetto 未测；callTimeout 为单次调用上限；Login 仓库层取消竞态与 Todo SavedState Bundle 容量未真机验证 |

## 5. 性能与成本/质量证据摘要

- **WP1 DB 基准**（隔离合成 5000 行 + 3000 行旧库，3 次）：旧库 init_db 迁移中位数 546.42→583.65ms（无 schema 变更，波动）；10 条批写 P95 31.13→84.56ms（6/6 均远低于 2s）；列表 P95 8.96→14.91ms（≤200）、详情 5.65→5.36ms（≤100）、筛选/来源/排序 12–45ms（≤500）、全文 34–64ms（≤300）。原始 JSON：wp1/bench/。
- **WP4 搜索基准**（mock 合成，3 轮）：数字见 WP4 行；原始 JSON/Markdown/EXPLAIN：wp4/bench/size-5000、size-50000，旧全量物化探针数字归档在 bench-initial-v1，明确不可当生产 e2e RSS。
- **Web Vitals 实测**（本地 dist + mock，2 profile × 3 次冷缓存，非真实网络/未节流）：desktop LCP ~180ms、CLS 0.2397、route ~312ms；mobile LCP ~172ms、CLS 0.52374、route ~308ms；JSON 见 wp5/web-vitals-results.json。CLS 偏高列残余。
- **LLM 成本/质量**：本轮未调用真实付费 LLM、无供应商账单对账；不得宣称真实单篇成本降低 ≥50% 或质量 ≥90%/95%。已交付成本账本字段/基线缓存命中零物理调用/报表口径，为后续授权环境验证提供能力；人工双人盲标/仲裁 gold 与本地模型准入仍阻塞。生产旧数值（1.630702 CNY / 199 attempts）仅作历史只读快照，不代表本轮收益。

## 6. 安全/依赖/迁移/资源（WP8 摘要，详见 WP8 补充报告）

- 已闭环：SBOM 哈希 LF 化（news constraints a59d06…、insight MODEL_MANIFEST 79d7a1…）+ .gitattributes；归档下载 X-Content-Type-Options: nosniff；配置备份 chmod 0600；Web 合同镜像一致性；合成库备份/恢复演练 ok。
- 残余：Web echarts 5.6.0 MEDIUM（受影响 LinesChart 当前未引用，需 owner 风险接受/升级验证）；insight pillow 13.0.0 MEDIUM（无修复版本，传递依赖，需接受/跟踪）；Android 未联网重扫（历史 0 命中）；web/android 缺 LICENSE/NOTICE、SBOM/SCA 未入 CI；compose 无资源上限、news 容器 root；insight 自动硬删除与计划 retention 审批门冲突；账号导出/删除未实现；news admin CRUD 无幂等/审计；外网渗透/真实 nginx -t/真实慢读者未测。

## 7. 合同变更（additive）

WP0 冻结 → 集成后刷新（contract freeze §13）：news OpenAPI/schema 未变（bcc45d40… / 217e924c…）；news-insight OpenAPI 50→51 paths 新增 POST /v1/jobs/{job_id}/cancel（722b5050…），schema 39 表/113 索引不变，仅 llm_attempts 增 provider/operation（2b5fb4a3…）；shared fixtures/contract-v2 权威、Web、Android 逐字节一致（manifest 5ec145…3477c）；合同 snapshots 新 manifest 41887965…17339；无破坏性 schema/API 变更；旧客户端兼容。

## 8. Feature flag 默认值与回滚（dry-run 已演练）

- **news**（compose config 实测）：OUTBOX_DRAIN_ENABLED=空、OUTBOX_SEQ_V2=0、OUTBOX_EVENT_SCHEMA=空、OUTBOX_READINESS_REQUIRE_SCHEMA_V2=空、OUTBOX_TOTAL_TIMEOUT_SECONDS=30；DB_BUSY_RETRY 默认 2 次/0.05/0.5/35s。回滚：保持 OUTBOX_SEQ_V2=0、OUTBOX_EVENT_SCHEMA=v1（或空）、drain 关闭。
- **news-insight**（compose config 实测）：STAGE_QUEUE_MODE=off、CLASSIFY_ENGINE_MODE=legacy（其余 *_ENGINE_MODE legacy / LLM_ROUTE_* 空）、LLM_KILL_SWITCH=0、STAGE_CACHE_ENABLED=1、QUERY_EMBED_CACHE_ENABLED=1、RERANK_ENABLED=1、RERANK_TIMEOUT_SECONDS=2.0、SEARCH_MODE=semantic、EMBEDDING_BACKEND=local、SEARCH_CANDIDATE_K=0、SEARCH_RERANK_K=0。**注意**：STAGE_CACHE_ENABLED=1/RERANK_ENABLED=1 是既有默认，但 legacy cache 接入与 2.0s rerank 超时是本次新行为；回滚可设 STAGE_CACHE_ENABLED=0、RERANK_ENABLED=0 或 RERANK_TIMEOUT_SECONDS 调大（如 3600 恢复旧无上限）、SEARCH_CANDIDATE_K=0/SEARCH_RERANK_K=0。
- **DB**：仅 additive（insight llm_attempts 两列）；不回滚删列/降级；旧二进制忽略额外列。回滚与检查详情见 fast-release-wp9/rollback-dry-run.json。

## 9. 未闭环/阻塞与建议下一步（需授权/负责人）

1. **RC 环境/镜像**：在授权环境从四仓提交干净 clone 构建 Docker 镜像（news/insight/web），记录 digest/OpenAPI hash/SBOM/迁移版本 manifest；执行干净 CI 从零门禁。
2. **Web 真实隔离后端 P0 E2E**：启动隔离 insight 临时 DB/合成用户并运行 playwright.real.config.ts 骨架（需补收藏/取消、job、管理员 CRUD 用例）；当前仅 API 契约 E18 57 检查。
3. **Android 设备/性能/无障碍**：物理/AVD 运行 Espresso、旋转/杀进程、TalkBack/对比度/键盘、Macrobenchmark/BaselineProfile/Perfetto；Jobs submit UI 接入（如需产品范围）。
4. **性能**：在独立性能环境复测 50k 搜索（mock 未达 300ms；需索引/读取优化或 ANN ADR 证据）、真实模型 rerank 2.0s p95 与 worker 不可强杀治理、20 并发×2h mixed soak、生产等价单/多 worker HTTP P95。
5. **质量/成本**：补规范 PDF 原文或正式接受引用限制；如要宣称质量/降本，需真实双人盲标+仲裁 frozen gold、真实 provider 授权小样本与账单对账、目标硬件真实模型基准；未过质量门保持 legacy/shadow。
6. **安全/运维**：处理两项残余 MEDIUM CVE/许可证与 web/android SBOM 入 CI；补 compose 资源上限/非 root；按审批流程决定 retention 策略（insight 自动硬删除改为 policy+dry-run 待批）；补账号导出/删除与 news 管理 CRUD 幂等/审计；真实 nginx -t/外网渗透/慢读者/FD 上限测试。
7. **WP7 残余 blocked**：E13b 真实/fake embedding 后端补偿、E21 2h soak，在合适环境补跑。

## 10. 证据索引

- WP0：E:\\news\\.local\\fast-release-2027-01-01\\wp0\\；已跟踪 fast-release-baseline-2027-01-01.md、fast-release-contract-freeze-2027-01-01.md、fast-release-baseline-evidence/、fast-release-contracts/。
- WP1–WP6：wpN/implementation-report.md、review*.md、日志与基准 JSON。
- WP7：wp7/results.json（副本 fast-release-wp7/results.json）、harness 源码 fast-release-wp7/*.py、runs/post-merge-final2-20270101/evidence/。
- WP8：fast-release-baseline-evidence/wp8-security-baseline.md、fast-release-wp8-security-addendum-2027-01-01.md。
- WP9：wp9/final-*-gates.txt、final-*.log、fast-release-wp9/backup-restore-drill.json、rollback-dry-run.json、version-manifest-2027-01-01.json、final-gates.md。