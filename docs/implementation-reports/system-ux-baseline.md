# 系统 UX 基线报告（WP0：工作区保护、现状重核与规范追踪）

- 报告日期：2026-12-31（Asia/Shanghai）
- 核验窗口：2026-12-31 16:05–16:14 +08:00
  - 四仓库 Git 快照：16:05–16:06
  - 生产容器/配置只读检查：16:05–16:07；配置哈希复核 16:07
  - 规范 PDF 定位、哈希与文本提取：16:07
  - 生产 SQLite 只读聚合查询：2026-12-31 16:10:23（末次轻量复核 16:12:20；查询脚本结束 16:10:23）
  - 离线测试：16:07–16:13（news 16:07–16:09；insight 16:07–16:11；Web 16:08–16:09；Android 16:09–16:12）
- 执行：wp0-baseline（独立只读核验；未修改业务代码、未改生产配置/容器/数据库/调度器、未 commit/push、未连接/清理 Android 设备、未运行 Web 带 `--fix` 的 lint、未向生产发送 HTTP 请求）
- 证据口径：本报告中的『本次现场复核值』均来自本轮实际命令输出、SQLite `mode=ro` 只读查询或 PDF 文本提取；历史值明确标注来源与时点，未用推测填平差异。
- 关联产出：`E:/news/docs/implementation-reports/wp0-system-ux-spec-matrix-2026-12-31.md`、`E:/news/docs/implementation-reports/wp0-open-issues-2026-12-31.md`。

## 1. 结论摘要

1. **四仓库均有未提交状态，HEAD 与 2026-12-30 旧基线一致但 dirty 范围显著扩大**：`E:/news` 13 个已跟踪文件修改、初始 2801 个未跟踪文件；`E:/news-insight` 33 个修改、99 个未跟踪文件；`E:/insight-web` 49 个修改、167 个未跟踪文件、相对 `origin/main` ahead 1；`E:/androidapp` 15 个修改、48 个未跟踪文件（旧基线记录为 clean，当前已不成立）。未执行 commit/push/reset/clean。
2. **生产四容器均为 1.2.0 且运行中**：`news-v3-insight` healthy、`news-v3-crawler-api` healthy、`news-v3-crawler-scheduler` Up、`insight-web`（容器/镜像名脱敏）Up；重启次数均为 0。配置哈希与 14:49 发布记录一致（`.env` `3a36b9cf565bcc07…`、compose `d7792ec2ad24612d…`、价格文件 `86d844b6ba0eef87…`）。
3. **分析链路仍暂停在 circuit_open**：最新分析 job `1631e89d…` 仍为 `queued` / `error_category=circuit_open`，`retry_after_at=2026-12-31T07:19:44Z`（15:19:44 +08）已过但未自动恢复；`analyzed_articles=1029`、`article_embeddings=967`（62 篇已分析无 embedding）；`articles ok=1186` 中 157 篇尚未分析；`article_outbox=219` 全部 `pending`、attempts 均为 0、`OUTBOX_DRAIN_ENABLED` 为空（关闭）。关键计数与 15:18:52/15:21:52 报告快照一致。
4. **当前生效配置仍为默认安全路线**：`STAGE_QUEUE_MODE=off`，五个引擎模式均 `legacy`，`STAGE_INPUT_BUDGET_MODE=legacy`、`STAGE_INPUT_NORMALIZE_MODE=off`，`LLM_KILL_SWITCH=0`，全部 LLM 预算/attempt 上限为 0，熔断开启（5 次/0.6/60s/30s）；`STAGE_CACHE_ENABLED=1` 但 `stage_cache` 表 0 行；`INSIGHT_API_WORKERS=1`（与成文报告里“生产默认 8 worker”的表述不一致，见开放问题）。
5. **离线测试本轮重跑结果**：news compileall/ruff/mypy + **607 tests OK (skipped=1)** + smoke + api_smoke 全部通过；insight **888 passed (158.55s)** + ruff/mypy/yaml_lint 通过；Web **Vitest 31 files / 458 tests passed** + typecheck 通过 + 只读 ESLint 通过，但只读 stylelint **16 errors**；Android JVM **22 suites / 142 tests** 强制复跑通过、lintRelease **0 errors / 383 warnings**。未运行 Web E2E/build/coverage、Android 仪器/Robolectric 设备测试、生产 HTTP 冒烟。
6. **规范 PDF 已重新核对**：位于用户微信下载目录（含个人标识的完整路径不写入报告，见 §7），文件 578,305 bytes、14 页、SHA-256 `24ca1b67091f69b45ed2d49a9a899a5ea01266350acc9bb3cb4179909c6078fd`；本轮重新提取文本层并逐页复核全部 14 页，页码/条款与原矩阵一致，并补入原矩阵漏列的条款（详见矩阵报告）。

## 2. 只读边界、隐私与证据

- 未打开或回显 `E:/newsdocker/v3/.env` 的敏感值、`sources.local.json`、数据库正文、token、Cookie、密码、用户信息、推送密钥；仅读取 `.env` 键名并对白名单键做安全模式摘要。
- SQLite 使用 `file:...?mode=ro` URI，仅执行 SELECT/PRAGMA 只读查询；只输出聚合计数、前 8 位脱敏 ID（run/job/attempt 相关）和表名。
- 未调用 resume/重启/重建/迁移/备份恢复；未对生产 API 发 HTTP 请求（容器健康取自 Docker healthcheck 状态）。
- 未运行 `npm run lint`（`package.json` 中该脚本带 `--fix`）；只运行只读 ESLint/Stylelint 命令。
- 未使用 adb、未连接/清理任何模拟器或真机；Android 仅执行 Gradle JVM 单测与 lintRelease。
- 所有路径仅出现在本报告与配套报告；规范 PDF 的原始路径含个人标识，未在报告中完整展开。

## 3. 四仓库只读快照（2026-12-31 16:05–16:06 +08:00）

| 仓库 | 分支 | HEAD（完整） | 最近提交时间 | 已跟踪修改 | 未跟踪文件（初始快照） | 对比 2026-12-30 旧基线 |
|---|---|---|---|---:|---:|---|
| `E:/news` | `feat/site-adapters` | `ab3f4fdf0fb1e99514003b40282e8b18a31b8005` | 2026-12-21T06:10:40+08:00 | 13 | 2801 | 旧：同分支/HEAD，已跟踪无修改、未跟踪大量。现：新增 13 个已跟踪修改；未跟踪目录结构变化；与旧记录“已跟踪文件无修改”不符 |
| `E:/news-insight` | `feat/semantic-search` | `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef` | 2026-12-29T23:13:58+08:00 | 33 | 99 | 旧：16 个已跟踪修改 + `app/valuation.py` 等新增。现：修改增至 33，未跟踪增至 99 |
| `E:/insight-web` | `fix/nginx-api-key-passthrough` | `397533e81b5e81cf504fbafe41635130d4744753` | 2026-12-25T19:39:38+08:00 | 49 | 167 | 旧：21 个已跟踪修改 + `Dockerfile.value-v2`。现：修改增至 49，未跟踪 167；ahead `origin/main` 1；`.git/REBASE_HEAD` 残留；stash 1 条 |
| `E:/androidapp` | `main` | `97fbf756066fb19da4cd017b01081ae74fbef403` | 2026-12-30T09:42:37+08:00 | 15 | 48 | 旧：clean。现：15 个已跟踪修改 + 48 个未跟踪文件（全部在 `app/` 下）；与 HANDOFF “Android 仓库是 clean 的”不符 |

补充：四个仓库均无活动 rebase/merge 目录；`E:/news` 与 `E:/insight-web` 存在残留 `.git/REBASE_HEAD`（仅历史标记，无 `rebase-merge/`、`rebase-apply/`）；所有变更均未暂存（工作区 ` M` / `??`）。`E:/news` 额外 worktree：`E:/news/.agents/worktrees/dsh-e24475cb-c2d9`（HEAD `b2bec59`，分支 `dsh-e24475cb-c2d9`），属既有工作区，未触碰。

### 3.1 已跟踪修改文件名清单

**E:/news（13）**：`AGENTS.md`、`README.md`、`docker-compose.yml`、`docker/entrypoint.sh`、`news_api/app.py`、`news_api/db.py`、`news_api/jobs.py`、`news_api/models.py`、`news_api/settings.py`、`news_api/tasks.py`、`news_crawler.py`、`pyproject.toml`、`scheduler.py`。

**E:/news-insight（33）**：`.env.example`、`AGENTS.md`、`Dockerfile`、`README.md`、`app/__main__.py`、`app/backfill_embeddings.py`、`app/backfill_industries.py`、`app/backfill_relevance.py`、`app/checklist.py`、`app/checklist_service.py`、`app/db.py`、`app/extraction.py`、`app/html_sanitize.py`、`app/jobs.py`、`app/llm.py`、`app/main.py`、`app/news_client.py`、`app/pipeline.py`、`app/prune.py`、`app/relevance.py`、`app/search_semantic.py`、`app/settings.py`、`app/tagging.py`、`app/wire.py`、`docker-compose.yml`、`tests/test_api.py`、`tests/test_audit_fixes.py`、`tests/test_checklist.py`、`tests/test_industries.py`、`tests/test_jobs_prune.py`、`tests/test_pipeline.py`、`tests/test_semantic_search.py`、`tests/test_wire.py`。

**E:/insight-web（49）**：`README.md`、`deploy/nginx.conf.template`、`docker-compose.yml`、`package-lock.json`、`package.json`、`src/App.vue`、`src/api/article.ts`、`src/api/articles.ts`、`src/api/category.ts`、`src/api/dashboard.ts`、`src/api/http.ts`、`src/api/industries.ts`、`src/api/notifications.ts`、`src/api/search.ts`、`src/api/sources.ts`、`src/api/tags.ts`、`src/components/AppNav.vue`、`src/components/ArticleCard.vue`、`src/components/ScoreBadge.vue`、`src/router/index.ts`、`src/stores/auth.ts`、`src/styles/element.css`、`src/styles/tokens.css`、`src/utils/format.ts`、`src/utils/relevance.ts`、`src/utils/storage.ts`、`src/utils/storageKeys.ts`、`src/views/AdminView.vue`、`src/views/ArticleView.vue`、`src/views/CategoryView.vue`、`src/views/HomeView.vue`、`src/views/SearchView.vue`、`tests/apiModules.spec.ts`、`tests/apiParams.spec.ts`、`tests/articleView.spec.ts`、`tests/auth.spec.ts`、`tests/category.spec.ts`、`tests/components.spec.ts`、`tests/homeView.spec.ts`、`tests/http.spec.ts`、`tests/industries.spec.ts`、`tests/loginView.spec.ts`、`tests/nginxTemplate.spec.ts`、`tests/relevance.spec.ts`、`tests/routerGuard.spec.ts`、`tests/searchView.spec.ts`、`tests/sources.spec.ts`、`tests/storage.spec.ts`、`tests/useNarrowViewport.spec.ts`。

**E:/androidapp（15）**：`app/build.gradle.kts`、`app/src/main/AndroidManifest.xml`、`app/src/main/java/com/xmsb/app/AppContainer.kt`、`app/src/main/java/com/xmsb/app/data/local/Prefs.kt`、`app/src/main/java/com/xmsb/app/data/model/Envelope.kt`、`app/src/main/java/com/xmsb/app/data/remote/ApiCall.kt`、`app/src/main/java/com/xmsb/app/data/remote/ApiService.kt`、`app/src/main/java/com/xmsb/app/data/repo/AdminRepository.kt`、`app/src/main/java/com/xmsb/app/data/repo/ArticleRepository.kt`、`app/src/main/java/com/xmsb/app/data/repo/AuthRepository.kt`、`app/src/main/java/com/xmsb/app/data/repo/MeRepository.kt`、`app/src/main/java/com/xmsb/app/ui/login/LoginViewModel.kt`、`app/src/main/java/com/xmsb/app/ui/profile/ProfileFragment.kt`、`app/src/main/java/com/xmsb/app/ui/profile/ProfileViewModel.kt`、`app/src/main/res/layout/fragment_profile.xml`。

### 3.2 未跟踪文件摘要（初始快照，文件名级）

**E:/news（2801 个未跟踪文件）**：按顶层目录聚合：`.local/` 2449、`docs/` 314、`regression/` 7、`scripts/` 6、`%SystemDrive%/` 5，根目录另有 `HANDOFF.md`、`analysis_contract.py`、`outbox.py`、`file_lock.py`、`news.db-shm`、`news.db-wal`、`.tmp_spec_page.png`、`.tmp_spec-02.png`…`.tmp_spec-14.png`。`regression/` 新增：`test_wp3_changes.py`、`test_wp3_migration.py`、`test_wp3_outbox.py`、`test_wp3_review_fixes.py`、`test_wp3_scheduler_ledger.py`、`test_wp8_query_performance.py`、`test_wp10_security.py`。

**E:/news-insight（99 个未跟踪文件）**：按目录：`tests/` 32、`app/` 30、`tools/` 15、`docs/` 14、`fixtures/` 8。`app/` 新增包含：`analysis_contract.py`、`backfill_value.py`、`concurrency.py`、`extraction_shadow.py`、`extractors/`、`freshness.py`、`freshness_report.py`、`ingest.py`、`input_budget.py`、`query_cache.py`、`reconcile.py`、`shadow_results.py`、`similarity.py`、`stage_cache.py`、`stage_executors.py`、`stage_queue.py`、`stage_routing.py`、`stage_worker.py`、`telemetry.py`、`valuation.py`、`vocab/llm_pricing.json`、`vocab/value_rubrics.json` 等；`tools/` 含 `wp11_db_bench.py`、`wp11_perf_harness.py`、`generate_perf_dataset.py`、`eval_stage_strategies.py` 等。

**E:/insight-web（167 个未跟踪文件）**：按目录：`e2e/` 127、`tests/` 33、`src/` 4、根目录 3。`src/` 新增：`src/api/jobs.ts`、`src/api/sharedRequest.ts`、`src/composables/useJobPolling.ts`、`src/views/JobsView.vue`；根目录新增：`Dockerfile.value-v2`、`playwright.config.ts`、`playwright.matrix.config.ts`；`tests/` 新增 `contract.spec.ts`、`fixtures/`、`jobPolling.spec.ts`、`jobsView.spec.ts`、`password.spec.ts`、`profileView.spec.ts`、`sharedRequest.spec.ts` 等；`e2e/` 为 127 个 Playwright 用例/夹具文件。

**E:/androidapp（48 个未跟踪文件，全部在 `app/` 下）**：`app/src/androidTest/`、`app/src/main/java/com/xmsb/app/data/job/`、`app/src/main/java/com/xmsb/app/data/model/JobModels.kt`、`app/src/main/java/com/xmsb/app/data/repo/JobRepository.kt`、`app/src/main/java/com/xmsb/app/ui/job/`、`app/src/main/res/layout/activity_jobs.xml`、`app/src/main/res/layout/item_job.xml`、`app/src/test/java/com/xmsb/app/TestFixtures.kt`、`app/src/test/java/com/xmsb/app/data/job/`、`app/src/test/java/com/xmsb/app/data/local/`、`app/src/test/java/com/xmsb/app/data/model/JobModelsContractTest.kt`、`app/src/test/java/com/xmsb/app/data/remote/ApiCallContractTest.kt`、`app/src/test/java/com/xmsb/app/data/repo/ArticleRepositoryChecklistTest.kt`、`app/src/test/java/com/xmsb/app/data/repo/JobRepositoryTest.kt`、`app/src/test/java/com/xmsb/app/data/repo/NullSafetyRepositoryTest.kt`、`app/src/test/java/com/xmsb/app/ui/job/`、`app/src/test/java/com/xmsb/app/ui/login/`、`app/src/test/java/com/xmsb/app/ui/profile/ProfileViewModelNullSafetyTest.kt`、`app/src/test/resources/` 等。

## 4. 测试入口与本次实跑基线

环境：Windows；news `.venv` Python 3.14.11；insight `.venv` Python 3.14.7；Node v26.15.0 / npm 11.21.3；JDK 21.0.3（Zulu）；Android SDK platforms/android-36；Docker 29.9.3；Git 2.56.1.windows.2。运行前已清除全部大小写代理变量（`NO_PROXY/no_proxy/HTTP_PROXY/http_proxy/HTTPS_PROXY/https_proxy/ALL_PROXY/all_proxy`，通过 `Remove-Item Env:...`）。

| 对象 | 命令（摘要） | 本次实跑结果 | 耗时 | 与历史记录对照 |
|---|---|---|---|---|
| news compileall | `.venv/Scripts/python.exe -X utf8 -m compileall -q news_crawler.py url_extract.py smoke_fixture.py backfill_raw_content.py smoke_test.py verify_live_news.py api.py api_smoke.py news_api gne regression` | exit 0 | 0.28s | 旧 WP0 12-30 亦 exit 0 |
| news ruff | `.venv/Scripts/ruff.exe check .` | `All checks passed!` exit 0 | 0.07s | 旧/最终报告均通过 |
| news mypy | `.venv/Scripts/mypy.exe --no-incremental` | `Success: no issues found in 81 source files` exit 0 | 5.35s | 最终报告 81 source files 一致 |
| news regression unittest | `.venv/Scripts/python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | **Ran 607 tests in 22.349s；OK (skipped=1)**；exit 0 | 23.23s（含启动/输出） | 旧 WP0：536；最终报告：607；当前与最终报告一致 |
| news smoke | `.venv/Scripts/python.exe -X utf8 smoke_test.py` | `SMOKE TEST PASSED` exit 0 | 0.49s | 旧/最终通过 |
| news api_smoke | `.venv/Scripts/python.exe -X utf8 api_smoke.py` | `API SMOKE TEST PASSED` exit 0（输出含一个负例作业预期的 `RuntimeError` 日志，不影响退出码） | 2.84s | 最终报告通过；本轮重新实际运行 |
| insight pytest 全量 | `.venv/Scripts/python.exe -m pytest -q` | **888 passed in 158.55s (0:02:38)**；exit 0 | 161.15s | 旧 WP0：530；最终报告：888；一致 |
| insight ruff/mypy/yaml | `ruff.exe check app tests tools`；`mypy.exe`；`python tools/yaml_lint.py` | ruff `All checks passed!`；mypy `Success: no issues found in 74 source files`；yaml `all 2 YAML files parsed`；均 exit 0 | 0.19s / 1.00s / 0.63s | 最终报告一致 |
| Web Vitest | `npm.cmd run test`（= `vitest run`，不带 fix） | **31 files / 458 tests passed**；exit 0 | 14.58s（wall 15.86s） | 旧 WP0：293；最终报告：458；一致 |
| Web typecheck | `npm.cmd run typecheck`（`vue-tsc --noEmit`） | exit 0，无错误输出 | 6.44s | 最终报告通过 |
| Web 只读 ESLint | `node_modules/.bin/eslint.cmd . --ext .ts,.vue`（不带 `--fix`） | exit 0，无输出（全通过） | 4.31s | 最终报告 lint 通过 |
| Web 只读 Stylelint | `npm.cmd run lint:style`（= `stylelint "src/**/*.{css,vue}"`，脚本本身无 `--fix`） | **exit 2：16 errors, 0 warnings**；`src/styles/tokens.css` 2 条（20:3 comment-empty-line-before、43:26 color-hex-length），`src/views/JobsView.vue` 14 条（rule-empty-line-before 等）；均标为可 `--fix`，**未执行修复** | 1.60s | 旧 WP0/最终报告未记录 stylelint 失败；本轮发现，见开放问题 |
| Android JVM + lintRelease | `ANDROID_HOME=D:/androidstudio/android-sdk`、`JAVA_HOME=D:/zulu21.34.19-ca-jdk21.0.3-win_x64`；`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon` | `BUILD SUCCESSFUL in 20s`；exit 0；测试任务被 Gradle 判为 up-to-date，因此随后强制复跑单测 | 21.33s | 最终报告：BUILD SUCCESSFUL；lint 0 errors/383 warnings |
| Android JVM 强制复跑 | `gradlew.bat :app:testDebugUnitTest --rerun-tasks --no-daemon` | `BUILD SUCCESSFUL in 1m 15s`；exit 0；XML 结果 **22 suites / 142 tests / 0 failures / 0 errors / 0 skipped**；lint 报告 **0 errors, 383 warnings**（lint 报告来自本轮首条命令生成的 `lint-results-release.txt`） | 75.59s | 最终报告：142 tests、0 Error/383 Warning；一致 |

**未运行的测试 / 未验证项（不得视为通过）**：Web Playwright E2E（`test:e2e`/`test:e2e:matrix`）、Web 覆盖率、Web build、axe 可访问性、Android instrumented/Espresso/AVD、任何 adb/真机操作、真实后端/生产 HTTP 联调、真实 LLM/embedding/队列长测、生产备份恢复演练。Web `npm run lint`（带 `--fix`）按要求未运行。本轮所有测试命令的实际输出日志保存在 `E:/news/.local/wp0/`（见 §8）。

## 5. 生产只读核验（2026-12-31 16:05–16:12 +08:00）

### 5.1 Active 容器（`docker ps` / `docker inspect`，16:05–16:06）

| Compose service | 容器 | 镜像 | 状态 / 健康 | 端口映射 | 启动时间（+08） | RestartCount |
|---|---|---|---|---|---|---:|
| `news-crawler-api` | `news-v3-crawler-api` | `news-v3-crawler:1.2.0` | running / **healthy** | 127.0.0.1:28000→8000 | 15:02:00 | 0 |
| `news-crawler-scheduler` | `news-v3-crawler-scheduler` | `news-v3-crawler:1.2.0` | running / 无 healthcheck | 无映射 | 15:02:41 | 0 |
| `news-insight` | `news-v3-insight` | `news-v3-insight:1.2.0` | running / **healthy** | 127.0.0.1:28020→8020 | 15:02:05 | 0 |
| `insight-web` | web 容器（名称在环境输出中脱敏） | 镜像名脱敏，tag `1.2.0` | running / 无 healthcheck | 127.0.0.1:9080→80、127.0.0.1:9443→443 | 15:02:17 | 0 |

说明：本次仅查询 `news-v3` 项目容器，未触碰旧栈或其他容器；未发送生产 HTTP 请求，健康状态来自容器 healthcheck。

### 5.2 配置键名与非敏感模式值

- 来源：`E:/newsdocker/v3/.env` 键名（65 个键）、`docker inspect` 容器实际环境（仅白名单键输出值）、`E:/newsdocker/v3/docker-compose.yml` 哈希。未打印任何密钥/密码/Token/URL 凭据值；`WEB_INSIGHT_API_KEY` 确认为空。
- 配置哈希（16:07 复核，与 `wp11-release-20261231-144949` 记录一致）：`.env` `3a36b9cf565bcc07…`（2,194 bytes）；`docker-compose.yml` `d7792ec2ad24612d…`（13,482 bytes）；`config/llm_pricing.deepseek-v4.1-flash.json` `86d844b6ba0eef87…`（825 bytes）。

**关键非敏感生效值（容器环境实测）**：

| 范围 | 键 = 生效值 |
|---|---|
| crawler-api/scheduler 通用 | `TZ=Asia/Shanghai`、`NEWS_NAMESPACE=news`、`NEWS_JOB_WORKERS=1`、`ANALYZE_LIMIT=1000`、`SCHEDULE_TIMES=09:00,15:00`、`SCHEDULE_TIMEZONE=Asia/Shanghai`、`CRAWL_DAYS=3`、`OUTBOX_DRAIN_ENABLED=<空/关闭>`、`OUTBOX_DRAIN_BATCH_SIZE=20`、`OUTBOX_DRAIN_MAX_BATCHES=1`、`OUTBOX_MAX_ATTEMPTS=8`、`OUTBOX_INGEST_PATH=/v1/ingest/articles`、`CRAWL_SOURCE_MIN_INTERVAL_SECONDS=0`、`CRAWL_SOURCE_BACKOFF_BASE_SECONDS=30`、`CRAWL_SOURCE_BACKOFF_MAX_SECONDS=3600`、`CRAWL_SOURCE_LEASE_SECONDS=300`；`NEWS_REQUIRE_AUTH`、`NEWS_INSECURE_SSL`、`NEWS_ALLOW_PRIVATE_URLS`、`NEWS_EXTRACT_ALLOW_BROWSER` 未设置/为空 |
| crawler 其他（`.env` 安全键） | `NEWS_API_BIND=127.0.0.1`、`NEWS_API_PORT=28000`、`NEWS_MAX_PENDING_JOBS=50` |
| insight 运行/队列/模型 | `INSIGHT_REQUIRE_AUTH=1`、`INSIGHT_API_WORKERS=1`、`NEWS_DETAIL_CONCURRENCY=4`、`ANALYZE_CONCURRENCY=8`、`ANALYZE_WRITE_BATCH=20`、`ANALYZE_MAX_PENDING_JOBS=5`、`LLM_MODEL=group/freemodel`、`LLM_TIMEOUT=60`、`LLM_MAX_CONCURRENCY=16`、`LLM_TEMPERATURE=0.1`、`LLM_KILL_SWITCH=0` |
| insight 检索/价值分/缓存 | `VALUE_SCORE_ACTIVE=v2`、`SEARCH_MODE=semantic`、`EMBEDDING_BACKEND=local`、`LOCAL_EMBED_MODEL=BAAI/bge-small-zh-v1.5`、`LOCAL_RERANK_MODEL=BAAI/bge-reranker-base`、`LOCAL_MODEL_THREADS=12`、`EMBED_MAX_CHARS=500`、`RETENTION_DAYS=90`、`NEWS_SOURCE_MODE=live`、`NEWS_PAGE_SIZE=50`；`NEAR_DUPLICATE_HINTS_ENABLED=1`、`QUERY_EMBED_CACHE_ENABLED=1`、`QUERY_EMBED_CACHE_TTL_SECONDS=300`、`QUERY_EMBED_CACHE_MAX_ENTRIES=256`、`STAGE_CACHE_ENABLED=1`、`STAGE_CACHE_STATS_ENABLED=1`、`STAGE_QUEUE_STATS_ENABLED=1` |
| insight 阶段/引擎开关 | `STAGE_QUEUE_MODE=off`、`STAGE_INPUT_BUDGET_MODE=legacy`、`STAGE_INPUT_NORMALIZE_MODE=off`、`EXTRACTION_ENGINE_MODE=legacy`、`CLASSIFY_ENGINE_MODE=legacy`、`RELEVANCE_ENGINE_MODE=legacy`、`TAGS_ENGINE_MODE=legacy`、`VALUE_ENGINE_MODE=legacy` |
| insight 预算/熔断 | `LLM_BUDGET_GLOBAL_SOFT=0`、`GLOBAL_HARD=0`、`GLOBAL_MAX_ATTEMPTS=0`、`DAILY_SOFT=0`、`DAILY_HARD=0`、`DAILY_MAX_ATTEMPTS=0`、`JOB_SOFT=0`、`JOB_HARD=0`、`JOB_MAX_ATTEMPTS=0`；`LLM_CIRCUIT_BREAKER_ENABLED=1`、`LLM_CIRCUIT_MIN_REQUESTS=5`、`LLM_CIRCUIT_ERROR_RATE=0.6`、`LLM_CIRCUIT_WINDOW_SECONDS=60`、`LLM_CIRCUIT_COOLDOWN_SECONDS=30` |
| insight 价格/版本 | `LLM_PRICING_FILE=/app/config/llm_pricing.deepseek-v4.1-flash.json`、`LLM_PRICE_CURRENCY=CNY`、`LLM_PRICE_INPUT_PER_MTOK=0`、`LLM_PRICE_OUTPUT_PER_MTOK=0`、`LLM_PRICE_CACHE_INPUT_PER_MTOK=0`（环境变量为 0；实际费率来自挂载价格文件 `version=2026-12-31.deepseek-v4.1-flash-1214.peak-cny`，本轮未重新验证文件内容）；`EMBEDDING_PREPROCESS_VERSION=article-embed-v1`、`QUERY_EMBED_PREPROCESS_VERSION=wp7-query-v1`；`LLM_BASE_URL` 主机已脱敏（`https://<redacted-host>`） |
| web 构建/密钥安全项（`.env` 安全键） | `VITE_BASE=/insight/`、`VITE_API_BASE_URL=/insight/api`、`WEB_INSIGHT_API_KEY=<empty>` |

**`.env` 键名（65 个，仅键名，不含值；敏感键值未读取/未回显）**：`TZ, NEWS_API_KEY, NEWS_API_BIND, NEWS_API_PORT, NEWS_JOB_WORKERS, NEWS_TIMEZONE, NEWS_MAX_PENDING_JOBS, NEWS_REQUIRE_AUTH, NEWS_INSECURE_SSL, SCHEDULE_TIMES, SCHEDULE_TIMEZONE, CRAWL_DAYS, ANALYZE_LIMIT, INSIGHT_API_KEY, INSIGHT_REQUIRE_AUTH, INSIGHT_ADMIN_USERNAME, INSIGHT_ADMIN_PASSWORD, INSIGHT_SESSION_TTL_DAYS, INSIGHT_API_WORKERS, INSIGHT_BIND, INSIGHT_PORT, NEWS_SOURCE_MODE, NEWS_PAGE_SIZE, NEWS_TIMEOUT, NEWS_DETAIL_CONCURRENCY, ANALYZE_CONCURRENCY, ANALYZE_WRITE_BATCH, ANALYZE_MAX_PENDING_JOBS, RETENTION_DAYS, LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, LLM_TIMEOUT, LLM_TEMPERATURE, LLM_MAX_CONCURRENCY, MAX_TAGS_PER_ARTICLE, TAG_BODY_CHARS, EXTRACT_BODY_CHARS, RELEVANCE_BODY_CHARS, SERVER_NAME, WEB_INSIGHT_API_KEY, WEB_HTTP_PORT, WEB_HTTPS_PORT, NEWS_BASE_URL, INSIGHT_URL, VITE_API_BASE_URL, VITE_BASE, PUBLIC_URL, TUNNEL_REMOTE, TUNNEL_REMOTE_PORT, TUNNEL_KEY, SEARCH_MODE, EMBEDDING_BACKEND, LOCAL_EMBED_MODEL, LOCAL_RERANK_MODEL, LOCAL_MODEL_THREADS, EMBED_MAX_CHARS, RERANK_MAX_PER_CATEGORY, RERANK_DOC_CHARS, RERANK_MIN_SCORE, HYBRID_KEYWORD_TOP, HF_ENDPOINT, VALUE_SCORE_ACTIVE, VALUE_BODY_CHARS, VALUE_BACKFILL_WORKERS`。

注：`LLM_PRICE_*_PER_MTOK=0` 是容器环境变量值；结果报告记载实际计价来自价格文件（`version=2026-12-31.deepseek-v4.1-flash-1214.peak-cny`），本轮仅核对价格文件存在与哈希，未重新加载校验其内容或核对供应商账单。

### 5.3 生产 SQLite 只读核验（2026-12-31 16:10:23 +08:00；末次复核 16:12:20）

只读连接：`sqlite3.connect("file:...?mode=ro", uri=True)`；仅 SELECT/PRAGMA。`news.db` 与 `insight.db` 主文件 mtime 核验时分别为 15:10:37、15:18:44（未发生写入）；`news.db-shm` mtime 在只读访问期间变为 16:13:52（WAL 共享内存协调文件，见副作用）。

#### 5.3.1 `E:/newsdocker/v3/data/news/news.db`

- `PRAGMA user_version=13`；`journal_mode=wal`；表总数 9（含 SQLite 内部 `sqlite_sequence`），业务表 8：`articles`、`article_archives`、`article_outbox`、`crawl_jobs`、`crawl_run_sources`、`crawl_runs`、`crawl_source_state`、`scheduler_state`。
- 表行数：`articles` 7601；`article_archives` 2366（`raw_html` 1320、`api_response` 1046）；`article_outbox` 219；`crawl_jobs` 1；`crawl_runs` 1；`crawl_run_sources` 58；`crawl_source_state` 58；`scheduler_state` 1。
- `articles` 状态分布：**old 5568、ok 1186、duplicate 496、no_content 351**（合计 7601）；来源数：全部 56、`ok` 31（互不重复统计口径见查询：`count(distinct source)`）；`ok` 的发布时间范围 `2026-01-20 00:00:00`–`2026-12-31 15:01:00`，最大 `updated_at=2026-12-31 15:09:10`。
- `ok` 行 `analysis_hash` 覆盖：非空 219、为空 967（合计 1186）。
- 最近 crawl run：`run_id=0669d676…`（前 8 位）、`namespace=news`、`schedule_key=2026-12-31T07:00:00.000Z`、`trigger=catch_up`、`status=partial`、`exit_code=0`、`started_at=2026-12-31T07:02:42.100Z`、`finished_at=2026-12-31T07:10:37.692Z`（+08 为 15:02:42–15:10:37）、`days=3`、`planned_sources=58`、`source_ok=54`、`source_failed=4`、`source_skipped=0`、`counts_json={"ok":219,"duplicate":66,"old":3,"no_content":270,"skip":6554,"error":4,"list_empty":0,"unknown_date":0}`、`error_category=network`、`missed_slots_json=NULL`。
- `crawl_run_sources`：54 ok / 4 failed；4 条 failed 的 `error_category` 均为 `network`。`crawl_source_state`：58 个来源，其中 4 个 `consecutive_failures>0`，最大 `consecutive_failures=1`，最大 `next_earliest_at=2026-12-31T07:03:45.463Z`。
- `scheduler_state`：`job_name=crawl`、`last_scheduled_for=2026-12-31T07:00:00.000Z`、`last_started_at=2026-12-31T07:02:42.100Z`、`last_finished_at=2026-12-31T07:10:37.878Z`、`last_run_id=0669d676…`、`next_retry_at=NULL`、`consecutive_failures=0`。
- `crawl_jobs`：1 行，`type=crawl`、`status=succeeded`，`id=e3fa69b2…`、`created_at=2026-12-30 15:45:25`、`finished_at=2026-12-30 16:02:47`（为前一日手动作业；非本轮新增）。
- `article_outbox`：总 219，**全部 `pending`（219），`delivered=0`、`dead=0`**；`seq` 1–219；`namespace=news`；`origin=crawl`；`change_kind` 全部 `created`；`created_at` 范围 `2026-12-31T07:02:46.923Z`–`2026-12-31T07:09:10.433Z`；`attempts` 全部 0；`next_attempt_at` 全为 NULL；`lease_owner/lease_until` 为空。
- `article_archives`：`raw_html` 1320、`api_response` 1046；最新 `created_at=2026-12-31T07:09:10.475945Z`。

#### 5.3.2 `E:/newsdocker/v3/data/insight/insight.db`

- `PRAGMA user_version=2`；`journal_mode=wal`；表总数 31（含 `sqlite_sequence`），业务表 30（结果报告 staging 口径为 30 业务表，与本次一致；旧 WP0 报告记为 19 张，未按排除内部表口径）。
- 覆盖与计数：`analyzed_articles` **1029**（`analysis_state` 全部 `legacy`）；`article_embeddings` **967**；覆盖关系：`analyzed_without_embedding=62`（other 53、industry_policy 5、project_application 4），`embeddings_without_analyzed=0`；覆盖率 967/1029=93.97%。embedding 模型 `BAAI/bge-small-zh-v1.5`、`dim=512`、`count(distinct model)=1`；`preprocess_version` 列在 967 行中均为 NULL（distinct=0）；embedding `created_at` 范围 `2026-12-30T08:54:59Z`–`2026-12-31T02:17:58Z`。
- `analyzed_articles` 分类分布：other 632、project_application 166、industry_policy 149、talent_application 36、enterprise_certification 31、funding_subsidy 15；`analyzed_at` 库内存储值范围 `2026-12-30 08:54:30`–`2026-12-31 07:17:36`（UTC 风格存储；对应 +08 约 16:54:30–15:17:36，仅按存储值记录）。
- 引擎分布（`analyzed_articles`）：分类/行业 llm 1012、rules 17；相关性 llm 1008、rules 21；标签 空 358、llm 396、rules 275；抽取 llm 367、none 632、rules 30；价值分 deterministic 632、llm 394、rules 3。
- `article_value_scores` 1029 行，均为 `value-v2`：确定性 low/review 632；llm high/ok 98、high/review 1、low/ok 84、low/review 148、medium/ok 59、medium/review 4；rules low/review 2、medium/review 1。汇总：high 99、medium 64、low 866；status ok 241、review 788；engine deterministic 632、llm 394、rules 3。
- `analysis_jobs` 共 5 行：succeeded 3、failed 1、queued 1（`error_category=circuit_open`）。最新 5 行（前 8 位 ID，时间为库内存储值）：

| id | status | error_category | created_at | started_at | finished_at | heartbeat_at | retry_after_at | partial/degraded |
|---|---|---|---|---|---|---|---|---|
| 1631e89d | **queued** | **circuit_open** | 2026-12-31 07:10:38 | 2026-12-31 07:10:38 | NULL | 2026-12-31T07:18:44.876Z | 2026-12-31T07:19:44.000Z | 0/0 |
| 31fead23 | succeeded | NULL | 2026-12-31 01:14:38 | 2026-12-31 01:14:38 | 2026-12-31 02:18:03 | NULL | NULL | 0/0 |
| 0e208038 | succeeded | NULL | 2026-12-30 10:05:11 | 2026-12-30 10:05:11 | 2026-12-30 11:41:59 | NULL | NULL | 0/0 |
| a9f4381f | failed | NULL | 2026-12-30 08:55:11 | 2026-12-30 08:55:12 | 2026-12-30 10:04:51 | NULL | NULL | 0/0 |
| 1c386c5d | succeeded | NULL | 2026-12-30 08:54:17 | 2026-12-30 08:54:17 | 2026-12-30 08:54:59 | NULL | NULL | 0/0 |

- `runs` 表最新 5 行：id 5（live，scanned 1000 / analyzed 62 / skipped 781 / errors 1，started 2026-12-31 07:10:38，finished 07:18:44）；id 4（scanned 967 / analyzed 492 / skipped 475 / errors 0，01:14:41–02:16:46）；id 3（475 / analyzed 352 / skipped 123 / errors 0）；id 2（全 0，未完成）；id 1（scanned 3 / analyzed 3 / errors 0）。
- `llm_attempts` 共 **197**：success 159（input 230,663 / output 130,996 / cache 0 / cost 1.509294 CNY / cost_estimated=0）；timeout 37（input 37,676 / output 0 / cache 0 / cost 0.075352 / cost_estimated=37）；client_error 1（input 612 / output 0 / cache 0 / cost 0.001224 / cost_estimated=1）。合计 tokens：input 268,951、output 130,996、cache 0；**总 cost 1.585870 CNY**；currency 全部 CNY；`pricing_version=2026-12-31.deepseek-v4.1-flash-1214.peak-cny`；`created_at` 范围 `2026-12-31 07:10:46`–`2026-12-31 07:18:44`。
- `llm_stage_events` 共 280：success 159、local_inference 113、circuit_open 8（`error_type=LLMCircuitOpen`）。
- 其他只读计数：`users=3`、`sessions=22`、`user_preferences=1`、`favorites=0`、`browse_history=2`、`user_search_history=1`、`notifications=166`、`article_checklists=0`、`extractions=1479`、`article_tags=730`、`ingest_events=0`、`analysis_runs=0`、`analysis_article_inputs=0`、`analysis_stage_runs=0`、`stage_cache=0`、`stage_cache_events=0`、`stage_cache_articles=0`、`analysis_stage_results=0`、`analysis_shadow_results=0`、`near_duplicate_hints=0`、`sites=0`、`operation_logs=5`。

**关键只读结论（16:10:23 与 16:12:20 两次结果一致）**：分析 job 仍暂停在 `queued/circuit_open`，`retry_after_at` 已过期但未自动恢复；`outbox` 219 条 pending 未投递；`1186 ok - 1029 analyzed = 157` 篇 `ok` 文章尚未分析；`62` 篇已分析文章缺 embedding；attempts 计数与费用自 15:18:52 快照后未变化（仍为 197 / 1.585870 CNY）。

## 6. 历史时点值 vs 本次现场复核值（分栏，不推测填平差异）

历史值来源：`E:/news/HANDOFF.md`（2026-12-30 晚）、`E:/news/docs/implementation-reports/llm-cost-optimization-result-report-2026-12-31.md`（结果报告；生产快照 2026-12-31 15:18:52 +08，15:21:52 复核；§1/§6）、计划 §1.2（约 15:34 复核记录）与旧 `wp0-baseline-report.md`（2026-12-30 21:42–22:05）。本次现场复核时间为 2026-12-31 16:10:23（末次 16:12:20）。

| 指标 | HANDOFF（2026-12-30 晚） | 结果报告 / 计划（2026-12-31 15:18:52 快照；15:21:52 复核；§1.2 约 15:34） | 本次现场复核（2026-12-31 16:10:23 / 16:12:20） | 差异说明（不推测） |
|---|---|---|---|---|
| 线上镜像/容器 | crawler 1.0.0 / insight 1.1.0 / web 1.1.0；四容器运行 | 四容器均 1.2.0；insight/crawler-api healthy、scheduler/web Up | 四容器均 1.2.0；`news-v3-insight` healthy、`news-v3-crawler-api` healthy、scheduler Up、web 容器 Up；RestartCount 均 0 | 一致；仅本轮通过 Docker healthcheck 读取，未发 HTTP |
| news DB `user_version` / 表数 | v12；4 表（旧口径含内部表） | v13；8 业务表（staging 记载 v12→v13、+5 表） | **user_version=13；业务表 8（总表 9）** | 与结果报告 staging 口径一致（旧 WP0 的 4 表为 v12 旧口径） |
| `articles` / `ok` | 6,269 / 475 | 7,601 / 1,186（7,254→7,601；967→1,186） | **7,601 / 1,186** | 一致；本次补充当前全状态分布：old 5,568、duplicate 496、no_content 351；报告未列这三项拆分 |
| `analyzed_articles` | 475/475 | 1,029（975→1,029？报告记录 967→1,029） | **1,029** | 一致 |
| `article_embeddings` / 缺口 | 475/475 | 结果报告未直接列 embedding 数；计划 §1.2 记“62 条 analyzed 没有 embedding” | **967；缺口 62**（other 53、industry_policy 5、project_application 4） | 与计划 §1.2 的 62 缺口一致；结果报告未逐项列出，不能把“未列”当一致 |
| `article_outbox` | 未记录 | 219 pending（drain 关闭） | **219 pending；delivered 0、dead 0、attempts 全 0；seq 1–219** | 一致；本次补充 attempts/lease/change_kind 细节 |
| 最新分析 job | 475 篇已完成（历史作业） | `1631e89d…` queued / `circuit_open`；`retry_after_at=15:19:44`；等待人工 resume | **`1631e89d…` 仍 queued / circuit_open；finished_at NULL；heartbeat 15:18:44.876 +08；retry_after 15:19:44 已过，未自动恢复** | 一致（仍暂停；未调用 resume） |
| LLM attempts / tokens / cost | 无遥测数据 | 197（success 159 / timeout 37 / client_error 1）；input 268,951 / output 130,996 / cache 0；1.585870 CNY | **197（159/37/1）；input 268,951 / output 130,996 / cache 0；1.585870 CNY** | 一致；`llm_stage_events` 280（159 success/113 local_inference/8 circuit_open） |
| 最近 crawl run | 历史抓取作业记录 | `0669d676…` catch_up 15:02:42–15:10:37，partial，exit 0，58 planned，ok 219/dup 66/old 3/no_content 270/skip 6554/error 4/unknown 0 | **`0669d676…` partial，exit 0，58 planned，source_ok 54/source_failed 4，error_category network；counts 完全同上** | 一致；4 个 failed 来源均为 network |
| 配置哈希 | `.env` 与发布记录 | `.env` 3a36b9cf…；compose d7792ec2…；pricing 86d844b6…（14:49 备份记录） | **相同前缀、长度一致（.env 2194、compose 13482、pricing 825）** | 一致；未改配置 |
| 关键运行开关 | 旧 1.1.0 未列全部 | 1.2.0 安全默认：规则/影子/队列/outbox drain 关闭，预算阈值 0，熔断启用 | **`STAGE_QUEUE_MODE=off`；五引擎 legacy；`OUTBOX_DRAIN_ENABLED` 空；`LLM_KILL_SWITCH=0`；预算/attempt 均 0；熔断 1/5/0.6/60/30；`INSIGHT_API_WORKERS=1`；`STAGE_CACHE_ENABLED=1`** | 一致；额外记录 `INSIGHT_API_WORKERS=1` 与报告“生产默认 8 worker”表述不一致（见开放问题） |
| 用户/会话数据（仅聚合） | 3 用户；71 会话；偏好 1；收藏 0；搜索历史 0；浏览 0 | 备份记录：users 3、sessions 71（14:49 备份）；其他未列 | **users 3、sessions 22、preferences 1、favorites 0、user_search_history 1、browse_history 2、notifications 166、operation_logs 5** | **会话数 71→22；搜索历史 0→1、浏览历史 0→2**：差异已确认，原因本轮未核实（未读取用户明细） |
| 线上价值分（475 篇时） | 475 条：LLM 289 / deterministic 186 / rules 0；high 72 / medium 50 / low 353 | 未给出 1,029 篇口径价值分汇总 | **1,029 条：deterministic 632 / llm 394 / rules 3；high 99 / medium 64 / low 866；ok 241 / review 788** | 统计口径文章数不同（475→1,029），不能直接相减；本轮数据仅作当前值 |
| 离线测试数字 | insight pytest 530 passed；news 等见旧报告 | 最终报告：news 607、insight 888、Web 458、Android 142；lint 0 Error/383 Warning | **news 607（skipped=1）、insight 888、Web 458 + typecheck 通过 + ESLint 通过；stylelint 16 errors；Android 142 / lint 0 errors 383 warnings** | 测试数字与最终报告一致；新增 stylelint 16 errors 未在旧记录中 |

**差异处理原则**：上述“一致”仅表示两栏数字相同，不代表本轮重复验证了历史所有实验（大量性能/质量数字来自结果报告，未在 WP0 重跑，见未验证项）；会话/历史计数差异未做原因推断。未对“结果报告未给出的项”补填推测值。

## 7. 规范 PDF 复核（2026-12-31 16:07）

- 文件：《政策情报与项目申报智能助手软件测试技术规范书-20261120.pdf》，位于用户微信下载目录 `E:/微信下载/.../2026-11/`（完整目录含个人标识，不写入报告）；**文件存在**；大小 578,305 bytes；页数 14；SHA-256 `24ca1b67091f69b45ed2d49a9a899a5ea01266350acc9bb3cb4179909c6078fd`。
- 复核方式：用 PyMuPDF 读取 PDF 文本层并逐页输出；PDF 含文本层（非纯扫描件），14 页全部读取复核；本轮未逐页做图像 OCR/视觉复核。提取文本临时保存在 `E:/news/.local/wp0/spec-20261120-text.txt`（仅本地临时证据，不提交）。
- 页码/条款核对结果：原 `wp0-spec-traceability-matrix.md` 所引页码（p3 表1、p4 2.1.2、p5-6 表2、p6 表3、p7 2.4.5、p8 2.5.1/2.5.3/2.6.1 表5/2.6.2、p9 2.7.2 表6/2.7.3/2.7.4、p10 2.8.1/2.8.2/2.9）与原文一致；另补入原矩阵未单列的 2.2、2.3、2.4.3、2.4.4、2.4.6、2.5.2、2.7.1 及 2.1.2 移动端/移动网络强制项（见更新版矩阵 SPEC-28..35）。
- 规范内部口径/交叉引用问题：① p9 2.7.4(2) 引用“按 2.6.5 抽样核对执行”，但全文无 2.6.5（实际为 2.6.2 清洗标注结果测试）；② p9 2.7.2 表6 写“测试前完成数据铺底（单表不少于500条）”，而 p4 2.1.3 与 p8 2.6.1 要求单表/索引文档不少于5000 条，性能铺底门槛存在 500 与 5000 的口径不一致；③ p7 2.4.6 明确移动端指手机浏览器/应用内置浏览器访问 Web，不包含独立移动应用，Android 原生 App 不在该条范围；④ 规范 p3 表1 与 p8/p9 各项指标需按原文定义统计，不能用单测通过替代。
- 更新版矩阵见 `E:/news/docs/implementation-reports/wp0-system-ux-spec-matrix-2026-12-31.md`；已确认/未确认阻塞见 `E:/news/docs/implementation-reports/wp0-open-issues-2026-12-31.md`。

## 8. 副作用、工作区保护与证据路径

- **业务源码未改**：测试前后四仓库已跟踪修改数/文件名一致：news 13（清单同上）、insight 33、web 49、Android 15（清单同上）；未 commit/push/reset/clean，未改生产配置/容器/DB/调度器。
- **未跟踪数量变化**：`E:/news` 未跟踪文件从 2801 变为 2810（+9），全部为本轮写入 `E:/news/.local/wp0/` 的临时证据文件：`android-gradle-20261231.txt`、`android-unittest-rerun-20261231.txt`、`extract_spec_20261231.py`、`final_state_check.py`、`insight-pytest-20261231.txt`、`news-unittest-20261231.txt`、`prod_readonly_20261231.py`、`prod_schema_20261231.py`、`spec-20261120-text.txt`。这些文件未提交、不含密钥/正文/用户信息。
- **测试缓存/构建产物（正常副作用）**：`E:/news` 的 `__pycache__`/`.pytest_cache` 等（若生成）仅为忽略/未跟踪缓存；`E:/news-insight/.pytest_cache` 与 `__pycache__` 更新；`E:/insight-web` 未写源码（Vitest/类型检查/ESLint 只读，未跑带 `--fix` 的 lint，未跑 build）；`E:/androidapp/app/build/` 更新单测结果 XML 与 lint 报告（`build/reports/lint-results-release.txt/html/xml`）、`.gradle` 缓存更新；无业务源文件改动。
- **生产只读接触**：仅 `docker ps/inspect` 与 SQLite `mode=ro` 查询；未发生产 HTTP、未调用 resume、未重启容器、未改配置。`news.db-shm` 的 mtime 因 WAL 只读打开更新至 16:13:52；`news.db` 主文件与 `insight.db` 主文件 mtime 未变化（15:10:37 / 15:18:44），无写入/DDL/事务提交。
- **未验证项**：见 §4 末段与开放问题报告；本报告未将未运行项标记为通过。
- **本地产出证据（均在 `E:/news/.local/wp0/`，未提交）**：上述 9 个临时文件；另外本轮新增三份交付文档：`E:/news/docs/implementation-reports/system-ux-baseline.md`、`E:/news/docs/implementation-reports/wp0-system-ux-spec-matrix-2026-12-31.md`、`E:/news/docs/implementation-reports/wp0-open-issues-2026-12-31.md`。

## 9. 引用与后续

- 计划：`E:/news/docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（未编辑，checkbox 由 lead 维护）。
- 历史基线：`E:/news/HANDOFF.md`、`E:/news/docs/implementation-reports/wp0-baseline-report.md`、`E:/news/docs/implementation-reports/wp0-spec-traceability-matrix.md`、`E:/news/docs/implementation-reports/llm-cost-optimization-result-report-2026-12-31.md`。
- 本轮结论：生产分析停在 `queued/circuit_open` 未恢复、outbox 219 pending 且 drain 关闭、157 篇 ok 未分析、62 篇已分析无 embedding；Web 只读 stylelint 16 errors；四仓库 dirty 且未提交；规范质量/人工 gold/移动真机/性能口径等仍未完成。详见开放问题报告。
