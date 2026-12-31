# WP0 运行基线报告（LLM 成本与系统响应能力优化）

- 采集时间：2026-12-30 21:42–22:05（Asia/Shanghai）
- 执行人：lead（只读核验；未修改生产配置/容器/数据库，未提交/推送）
- 证据口径：以下每条均来自本次实际命令输出；历史 HANDOFF 数字只作对照，不当作现状。

## 1. 四仓库只读状态（TaskStartSnapshot）

| 仓库 | 分支 / HEAD | 工作区状态 | 合并/变基状态 |
|---|---|---|---|
| `E:\news` | `feat/site-adapters` / `ab3f4fdf` (2026-12-21) | 大量未跟踪：`.local/`、`docs/`、`scripts/`、`HANDOFF.md`、`news.db-shm/wal`、`.tmp_*.png`、`%SystemDrive%/` 等；已跟踪文件无修改 | `.git/REBASE_HEAD` 存在但 `rebase-merge/`、`rebase-apply/` 均不存在（残留标记，无活动变基） |
| `E:\news-insight` | `feat/semantic-search` / `2a4c55cf` (2026-12-29) | 16 个已跟踪文件修改（AGENTS/README/app/*.py/tests/*），新增 `app/valuation.py`、`app/backfill_value.py`、`app/vocab/value_rubrics.json` 及 4 个测试 | 无活动操作 |
| `E:\insight-web` | `fix/nginx-api-key-passthrough` / `397533e8` (2026-12-21)，相对 `origin/main` ahead 1 | 21 个已跟踪文件修改（README/src/*/tests/*），新增 `Dockerfile.value-v2` | `.git/REBASE_HEAD` 残留，无 `rebase-merge/`/`rebase-apply/` |
| `E:\androidapp` | `main` / `97fbf756` (2026-12-30) | clean | 无活动操作 |
| `E:\newsdocker\v3` | 非 Git 部署目录 | 只读检查，未改动 | — |

额外 worktree：`E:\news\.agents\worktrees\dsh-e24475cb-c2d9`（HEAD `b2bec59c`，分支 `dsh-e24475cb-c2d9`），属既有工作区，未触碰。
完整未跟踪/修改清单见 `.local/wp0/git-status.txt`。

## 2. 文档、测试入口与依赖锁

- `E:\news`：`AGENTS.md`、`README.md`、`pyproject.toml`、`uv.lock`、`Dockerfile`、`docker-compose.yml`、`.github/workflows/deploy-test.yml`、`regression/`、`smoke_test.py`、`api_smoke.py`。
- `E:\news-insight`：`AGENTS.md`、`README.md`、`pyproject.toml`、`Dockerfile`、`docker-compose.yml`、`tests/`（pytest）、宿主 venv `.venv`。
- `E:\insight-web`：`README.md`、`package.json`、`package-lock.json`、`vite.config.ts`、`vitest.config.ts`、`tests/`。
- `E:\androidapp`：`README.md`、`gradle/libs.versions.toml`、`.github/workflows/android-ci.yml`、`app/src/test`。
- 部署与运行：`E:\newsdocker\v3\README.md`、`docker-compose.yml`、`.env`（只读键名，未回显值）。

## 3. 离线测试与静态检查基线（本次实跑）

测试前清理大小写 `NO_PROXY/HTTP_PROXY/HTTPS_PROXY/ALL_PROXY` 等代理变量（历史已知 httpx `[::1]` InvalidURL 陷阱）。

| 对象 | 命令（摘要） | 实际结果 |
|---|---|---|
| news 回归 + 冒烟 | `.venv\Scripts\python.exe -X utf8 -m compileall -q ...`；`python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"`；`python -X utf8 smoke_test.py` | compileall exit 0；**Ran 536 tests in 27.927s, OK (skipped=1)**；`SMOKE TEST PASSED`；exit 0 |
| news 静态检查 | `.venv\Scripts\ruff.exe check .`；`.venv\Scripts\mypy.exe --no-incremental` | `All checks passed!`；`Success: no issues found in 70 source files`；exit 0 |
| insight 全量 pytest | `.venv\Scripts\python.exe -m pytest -q` | **530 passed in 59.48s**；exit 0 |
| insight 静态检查 | `.venv\Scripts\ruff.exe check app tests tools`；`.venv\Scripts\mypy.exe` | `All checks passed!`；`Success: no issues found in 33 source files`；exit 0 |
| insight Web 单测 | `npm.cmd run test`（Vitest） | **25 files / 293 tests passed**，15.85s；exit 0 |
| Android JVM 单测 + lintRelease | `ANDROID_HOME=D:\androidstudio\android-sdk`、`JAVA_HOME=D:\zulu21.34.19-ca-jdk21.0.3-win_x64`；`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon` | `BUILD SUCCESSFUL in 1m 38s`；lint 报告另行生成；exit 0（未发布 APK） |

本环境：Python 3.14.7（insight venv）、Node v26.15.0 / npm 11.21.3、JDK 21.0.3（Android 用）、Docker 29.9.3 / Compose v5.7.0。

## 4. 生产只读核验（脱敏，不重启、不改配置）

### 4.1 容器与健康

- `news-v3-web`：Up 2 hours，`news-v3-web:1.1.0`，127.0.0.1:9080/9443。
- `news-v3-insight`：Up 2 hours (healthy)，`news-v3-insight:1.1.0`，127.0.0.1:28020。
- `news-v3-crawler-api`：Up 4 hours (healthy)，`news-v3-crawler:1.0.0`，127.0.0.1:28000。
- `news-v3-crawler-scheduler`：Up 2 hours。
- crawler `/v1/health`：`{"status":"ok","api_version":"1.1.2","database":"ok","articles":6269}`。
- insight `/health`：`{"status":"ok","version":"0.1.0","llm_enabled":true,"news_source_mode":"live","auth_enabled":true}`。

### 4.2 数据库（SQLite 只读 URI）

| 项 | 原始库 `...\data\news\news.db` | 分析库 `...\data\insight\insight.db` |
|---|---|---|
| user_version / journal_mode | 12 / WAL | 2 / WAL |
| 表数 | 4 | 19 |
| 主要数据 | articles：old 5548、ok 475、duplicate 193、no_content 53；ok 发布时间 2026-12-23 16:11:35 至 2026-12-30 15:46:00；`updated_at` 最大 2026-12-30 15:52:44；来源数 55 | analyzed_articles 475；article_value_scores 475（value-v2；llm 289 / deterministic 186；high 72 / medium 50 / low 353；ok 189 / review 286）；embeddings 475；checklists 0；users 3 |
| 引擎分布 | — | 分类/行业 llm 469 / rules 6；相关性 llm 468 / rules 7；价值 llm 289 / deterministic 186；标签 llm 288 / rules 78 / 空 109；抽取 llm 276 / none 186 / rules 13 |
| 作业 | crawl_jobs：succeeded crawl 1，最新 finished_at 2026-12-30 16:02:47 | analysis_jobs：succeeded 2、failed 1，最新 2026-12-30 11:41:59 |

### 4.3 配置键名与实际生效值（仅非敏感项）

`.env` 键名已核对（crawler/insight/web/scheduler 容器 env 键名一致；未回显值）：`LLM_MODEL`、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_TIMEOUT`、`LLM_MAX_CONCURRENCY`、`ANALYZE_CONCURRENCY`、`ANALYZE_WRITE_BATCH`、`ANALYZE_MAX_PENDING_JOBS`、`ANALYZE_LIMIT`、`VALUE_SCORE_ACTIVE`、`VALUE_BODY_CHARS`、`TAG_BODY_CHARS`、`RELEVANCE_BODY_CHARS`、`EXTRACT_BODY_CHARS`、`SEARCH_MODE`、`EMBEDDING_BACKEND`、`LOCAL_EMBED_MODEL`、`LOCAL_RERANK_MODEL`、`NEWS_DETAIL_CONCURRENCY`、`NEWS_JOB_WORKERS`、`INSIGHT_API_WORKERS`、`CRAWL_DAYS`、`SCHEDULE_TIMES`、`SCHEDULE_TIMEZONE` 等。

当前生产非敏感生效值（来自 v3 `.env`）：

- 分析并发 `ANALYZE_CONCURRENCY=8`（代码默认 100）；批写入 `ANALYZE_WRITE_BATCH=20`（默认 50）；排队上限 `ANALYZE_MAX_PENDING_JOBS=5`（默认 50）；`ANALYZE_LIMIT=1000`。
- LLM 并发上限 `LLM_MAX_CONCURRENCY=16`（默认 100）；超时 `LLM_TIMEOUT=60`；模型 `group/freemodel`；温度 0.1。
- `VALUE_SCORE_ACTIVE=v2`；语义检索 `SEARCH_MODE=semantic`；向量/重排本地模型 `BAAI/bge-small-zh-v1.5` / `BAAI/bge-reranker-base`；`LOCAL_MODEL_THREADS=12`。
- crawler：`NEWS_JOB_WORKERS=1`、`NEWS_DETAIL_CONCURRENCY=4`、`SCHEDULE_TIMES=09:00,15:00`、`SCHEDULE_TIMEZONE=Asia/Shanghai`、`CRAWL_DAYS=3`；`RETENTION_DAYS=90`。
- 提示：HANDOFF 写的“当前策略 ≤4 并发”是操作建议；生产实际配置为分析并发 8 / LLM 16，本报告以配置为准。

### 4.4 重试与分段逻辑（源码核对）

- `app/llm.py::chat_json`：`retries` 默认 2（最多 3 次 HTTP attempt）；`429/500/502/503/504` 可重试，其余 4xx 立即抛出；退避 `0.5 * 2^attempt` 秒，±20% 抖动，优先 `Retry-After`，单次退避封顶 30s；单请求超时 60s。
- 调用参数：组合分类/行业、标签、抽取、清单 `retries=2`（最多 3 次）；相关性、价值分 `retries=1`（最多 2 次）。
- 组合分类失败 → 大类与行业同时降级规则，不二次请求；相关性/价值/抽取/标签失败各自降级规则/空结果。
- 当前 `LLMClient` 不读取 `usage`、不记录每次 attempt、不落库 token/耗时；DB 仅有最终 `engine`。

### 4.5 资源与日志错误计数

- 主机：16 逻辑 CPU（AMD Ryzen 7 7840HS），内存 31.28 GB（空闲 11.25 GB）；磁盘 C 剩余 142.2 GB、D 210.5 GB、E 65.5 GB。
- 容器日志（自容器启动）：crawler-api 5396 行、errorish 492；scheduler 1427 行、errorish 492、WARNING 440；insight 297 行、errorish 0；web 44 行、errorish 0。crawler 的 492 条未做敏感内容导出/根因分类，列为待排查观察项（不阻塞 WP0）。

## 5. 成本基线（当前代码 + 当前数据）

### 5.1 每篇逻辑调用（不含重试与按需清单）

| 路径 | 组合分类/行业 | 相关性 | 标签 | 抽取 | 价值分 | 合计 |
|---|---:|---:|---:|---:|---:|---:|
| `other`（186 篇） | 1 | 1 | 0（规则） | 0（无 schema） | 0（deterministic） | **2** |
| 非 `other`（289 篇） | 1 | 1 | 1 | 1 | 1 | **5** |
| 管理员按需清单 | — | — | — | — | — | 额外 1（当前 0 条） |

### 5.2 结合当前 475 篇的逻辑调用账

- 逻辑调用总数（已尝试，不含重试） = 475 分类 + 475 相关性 + 289 标签 + 289 抽取 + 289 价值 = **1,817 次**。
- 结果引擎：分类 rules 6、相关性 rules 7、抽取 rules 13 说明至少 26 个阶段耗尽重试；标签另有规则回退（非 other 约 1 个）。按“失败阶段耗尽最大 attempt、成功阶段至少 1 次”推算，HTTP attempts **≥ 1,864 次**（分类 469+6×3=487；相关性 468+7×2=482；标签 288+1×3=291；抽取 276+13×3=315；价值 289）。
- 若所有逻辑调用都耗尽重试，最坏上限 = 475×3 + 475×2 + 289×3 + 289×3 + 289×2 = **4,687 次**。
- **实际物理 attempts 与 tokens 无法从现有 DB/日志核实**：LLM 层无 usage/attempt 记录，容器日志在重启后仅覆盖当前 2 小时且无 LLM 告警（475 篇分析发生在重启前）。需 WP2 补齐后才可宣称真实费用。

## 6. 测试环境与数据授权边界（WP0 产出）

- 隔离位置：性能与质量实验一律使用 `E:\news\.local\wp0\` 或 `E:\news-insight\.local\eval\`（均不提交）；不得指向生产容器端口/目录。
- 生产只读边界：只允许 `docker ps/logs/inspect`、HTTP GET `/health`、SQLite `mode=ro` 或 `Connection.backup()`；禁止改动 v3 `.env`、容器、调度器、运行库、用户表。
- 数据脱敏：性能数据由固定 seed 生成器构造，不含真实正文；质量样本只保存稳定 ID/hash 与受控本地映射，不提交正文/标题/URL 中的敏感参数；报告只出现聚合计数与脱敏样本。
- 保留策略：本地隔离数据保留至项目验收结束，随后按负责人要求删除；任何测试不得把生产用户数据复制到仓库或日志。
- 流量隔离验证：测试脚本启动前校验 `NEWS_BASE_URL`/`INSIGHT_URL` 非生产地址，LLM 使用 mock/provider 测试端点；`NEWS_SOURCE_MODE=demo` 或显式 mock 保证不触达生产与外部付费模型。
- 人工依赖：500 篇人工双层标注/仲裁需项目负责人提供人员与授权；自动化部分可先准备 schema、manifest 与工具，不能伪造人工标签。

## 7. 优化优先级评分（证据驱动；无证据项标待测）

| 排序 | 项 | 成本贡献 | 质量风险 | 延迟收益 | 实施复杂度 | 结论 |
|---:|---|---|---|---|---|---|
| 1 | WP2 成本计量/预算/LLM 开关/脱敏可观测 | 基线必需（当前 attempts/tokens 不可测） | 低（不改变输出） | 中（可定位慢阶段） | 中 | P0 立即做 |
| 2 | WP4 持久 stage 队列 + lease 恢复 | 失败重试与中断重复成本（当前重启标 failed，已见 1 次 failed） | 低-中 | 高（避免整批重跑） | 中-高 | P0 依赖 WP3 契约 |
| 3 | WP3 增量/幂等/freshness | 重复分析成本 | 中（哈希/阶段依赖） | 高 | 中-高 | P0 跨仓库 |
| 4 | WP7 阶段缓存 + 输入预算 | 重复/相似文章可省整段调用 | 低-中 | 中 | 中 | P1，依赖 stage key |
| 5 | WP5 确定性字段扩展 + 本地抽取 | 历史口径：规则已覆盖 4 字段占 25.7% 字段值，其余 74.3% 语义字段仍靠 LLM（旧 6388 篇口径，待 WP1 复核） | 高（抽取准确率≥90%） | 中 | 高 | P1，先 WP1 金标准 |
| 6 | WP6 分类/相关性/标签/价值分去 LLM | 非 other 5 次/篇；但历史规则非 other 精确率 40.8%（分类）、46.9%（行业）、标签精确率 37.4% | 高 | 中 | 高 | P1，禁止直接规则替换；当前 other deterministic 保留 |
| 7 | WP8 DB/搜索/API 热路径 | 不直接降 LLM 费用 | 中 | 高 | 中 | P1，待 5000 数据基准 |
| 8 | WP9 Web/Android 契约与作业体验 | 不直接降费用 | 中 | 中-高 | 中 | P1，待 WP4 schema |

## 8. WP0 验收对照

- [x] 四仓库状态已记录且无状态变化（本次仅查询；未暂存/未提交）。
- [x] 文档与有效命令已列出，四仓库离线测试本次实际通过。
- [x] 生产只读核验完成，未回显 secret，未重启容器。
- [x] 规范 PDF 已定位、14 页渲染并核对关键页面（4/7/8/9/10），逐项映射见 `wp0-spec-traceability-matrix.md`。
- [x] 测试环境与数据授权边界已写明。
- [x] 逻辑调用数与 attempts 区间已给出；真实 attempts/tokens 不可得的原因与 WP2 补口已标注（未虚报）。
- [x] 优先级评分已给出；无证据项明确标待测。
