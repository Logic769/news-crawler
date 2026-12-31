# WP11 发布工程：四仓库 selective commit / push / CI 观察报告

- 生成时间：2027-01-01 04:16（Asia/Shanghai）
- Timeline：tree-3415291689184691（wp10-report / wp11-acceptance）
- Shared task：task-42
- 范围：`E:\news`、`E:\news-insight`、`E:\insight-web`、`E:\androidapp`
- 是否触碰生产：**否**。本轮仅执行 git add / commit / push、`git ls-remote` 核对、只读 `gh run list/view/watch`；未部署、未重启或修改任何生产容器/数据库/配置；未 force push、未 amend 既有提交、未切换或新建分支、未创建 PR。
- 本报告本身：在 news 提交 `60243ef` 之后生成，与脱敏后的 `wp11-android-avd-report.md` 一起作为 news 的独立 docs 补充提交推送（不包含在 `60243ef` 中）。`wp11-release-candidate-report.md` 未修改（作为既有文本报告随 news 提交 `60243ef` 入库）。

## 1. 总览

| 仓库 | 远端 | 分支 | 基线 SHA | 新提交 SHA | 推送结果 | 变更文件 | push 触发 CI |
| --- | --- | --- | --- | --- | --- | --- | --- |
| news | origin (`Logic769/news-crawler`) | `feat/site-adapters` | `ab3f4fd` | `60243ef9346433ccf5f1a150607b0f630c28cbaf` | 成功（fast-forward `ab3f4fd..60243ef`） | 219 个（+72,272 / -318） | 无（仅 master 触发） |
| news-insight | origin (`Logic769/news-insight`) | `feat/semantic-search` | `2a4c55c` | `6b0be4a9b7835d399d4f78db8bd9996ddbe00fa3` | 成功（新远端分支并设 upstream） | 168 个（+84,381 / -796） | 无（仅 master 触发） |
| insight-web | fork (`Logic769/insight-web`) | `fix/nginx-api-key-passthrough` | `397533e` | `ecacdc0851a9e7f1f6c8d308319e1f3b905e44d0` | 成功（fast-forward `397533e..ecacdc0`，设 upstream） | 180 个（+26,218 / -589） | 无（仅 main/master 触发，且 workflow 仅在该分支） |
| androidapp | origin (`Logic769/xmsb-android`) | `main` | `97fbf75` | `9a22ba92c5468e2d0ada8c46409f5ca26122c0d6` | 成功（fast-forward `97fbf75..9a22ba9`） | 161 个（+17,482 / -524） | **成功**（1 个 run，全部步骤通过） |

提交信息：
- news：`feat: system-wide UX, cost and reliability optimization (WP0-WP11)`
- news-insight：`feat: semantic search, value pipeline and reliability hardening (WP0-WP11)`
- insight-web：`feat: jobs UI, contract v2 resilience and e2e coverage (WP0-WP11)`
- androidapp：`feat: jobs UI, null-safety and acceptance coverage (WP0-WP11)`

四个仓库提交后均用 `git ls-remote --heads <remote> <branch>` 核对远端 tip 与本地 HEAD 一致；提交后 tracked 修改数为 0。

## 2. 提交与暂存内容

### 2.1 E:\news

- 提交：`60243ef9346433ccf5f1a150607b0f630c28cbaf`（父 `ab3f4fdf0fb1e99514003b40282e8b18a31b8005`）；推送 `origin feat/site-adapters`，远端 tip 已核对。
- 暂存 219 个文件 = 19 个已跟踪修改 + 200 个新增文本文件（全部非二进制）：
  - 核心/API/脚本：`news_crawler.py`、`url_extract.py`、`scheduler.py`、`analysis_contract.py`、`outbox.py`、`retention.py`、`file_lock.py`、`backfill_*.py`、`news_api/*`、`docker/entrypoint.sh`、`docker-compose.yml`、`.github/workflows/deploy-test.yml`、`pyproject.toml`、`README.md`、`AGENTS.md`。
  - 测试：`regression/test_wp2_*`、`test_wp3_*`、`test_wp8_query_performance.py`、`test_wp10_*`、`test_supply_chain.py`、`test_extract_job_dates.py` 等。
  - 工具：`scripts/check_supply_chain.py`、`scripts/wp11_db_bench.py`、`scripts/wp11_final_report.py`、`scripts/wp6_scale_bench.py`、`scripts/wp8_bench.py`。
  - 文档与契约：`docs/implementation-reports/**` 文本报告（含 SBOM `.cdx.json`、`wp9-contract/`、`wp9-contract-v2/` 契约样例、`wp11-release-candidate-report.md`）、`docs/project-application.md`、`docs/superpowers/plans/*.md`。
- 未提交（untracked 剩余 3483 个，均保留在工作区）：
  - `.local/**`：3224 个（模型/数据集/本地 venv/AVD/perf/integration/review 临时产物等，如 `.local/wp0/pylib`、`.local/wp6/real_models`、`.local/wp11/perf`）。
  - `docs/implementation-reports/evidence/**`：231 个（截图、UIAutomator XML、logcat、验收产物等）。
  - 含本机 Windows 用户目录路径的文本报告：`wp11-android-avd-report.md`（已将本机用户目录替换为 `%USERPROFILE%`，随补充 docs 提交入库）；`wp3-insight-review-addendum.md`、`wp5-review-addendum.md`（2 份仍保守排除、未修改内容，待脱敏后再决定是否入库）。
  - `HANDOFF.md`：1 个（含本机路径、生产运行状态/账号统计的本机交接文档；保守排除）。
  - `scripts/start-public-demo.ps1`、`scripts/tunnel-loop.sh`：2 个（硬编码本机 SSH 私钥路径、远端主机地址、禁用主机密钥校验；保守排除，未提交）。`scripts/.tunnel.pid`：1 个。
  - `%SystemDrive%/ProgramData/Microsoft/Windows/Caches/*.db`：5 个。
  - `.tmp_spec*.png`：14 个；`news.db-shm`、`news.db-wal`：2 个。
  - `.gitignore` 已覆盖的 `news.db`、`data/`、`.env`、`sources.local.json`、`*.log` 等未触碰、未暂存。

### 2.2 E:\news-insight

- 提交：`6b0be4a9b7835d399d4f78db8bd9996ddbe00fa3`（父 `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef`）；推送 `origin feat/semantic-search`（新远端分支，已 `-u` 设置 upstream），GitHub 返回的建 PR 链接为 https://github.com/Logic769/news-insight/pull/new/feat/semantic-search （**未创建 PR**）。
- 暂存 168 个文件 = 38 个已跟踪修改 + 130 个新增，全部为源码/测试/fixtures/工具/文档/lock：`app/**`（含 `extractors/*`、stage/queue/cache/telemetry 等）、`tests/**`、`tests/tools/**`、`tools/**`、`fixtures/eval/**`、`requirements.lock`、`MODEL_MANIFEST.json`、`.github/workflows/ci.yml`、`.env.example`、`Dockerfile`、`docker-compose.yml`、`README.md`、`AGENTS.md`、`docs/implementation-reports/**`、`docs/supply-chain/**`。
- 未提交：**untracked 0**；`.gitignore` 覆盖的 `.env`、`data/`、`*.db*`、`backups/`、`data_live/`、`.local/` 等未触碰、未暂存。
- 说明：`.env.example` 仅新增空值/默认值配置项（如 `INSIGHT_API_KEY=`、`ANALYSIS_SHADOW_REF_KEY=`），无真实密钥。

### 2.3 E:\insight-web

- 提交：`ecacdc0851a9e7f1f6c8d308319e1f3b905e44d0`（父 `397533e81b5e81cf504fbafe41635130d4744753`）；推送 `fork fix/nginx-api-key-passthrough`（已设 upstream 为 `fork/fix/nginx-api-key-passthrough`），远端 tip 已核对。
- 暂存 180 个文件 = 55 个已跟踪修改 + 125 个新增：`src/**`、`tests/**`（含 `tests/fixtures/contract`、`contract-v2`、`wp7`）、`e2e/**/*.ts` 测试代码与 `e2e/support/**`、`e2e/negative/**`、`playwright*.config.ts`、`scripts/wp7-cold-cache.mjs`、`deploy/nginx.conf.template`、`package.json`/`package-lock.json`、vite/vitest/eslint 配置、`Dockerfile`、`Dockerfile.value-v2`、`.github/workflows/ci.yml`、`docker-compose.yml`、`README.md`。
- 仓库预提交钩子（husky/lint-staged）在 commit 时对 60 个暂存前端文件自动执行并成功提交：提交前暂存 diffstat 为 180 files +25,033/-591，提交后为 180 files +26,218/-589（格式化增量 +1,185/-2）；提交后 `git status` 无残留 tracked 修改、无 staged 文件。除该仓库自带格式化钩子外，本轮未手动修改业务源码。
- 未提交（untracked 剩余 200 个）：`e2e/evidence/**` 196 个（截图与运行产物）、`e2e/.artifacts/**` 2 个、`e2e/.artifacts-matrix/**` 2 个。`.gitignore` 覆盖的 `node_modules/`、`dist/`、`coverage/`、证书等未触碰、未暂存。建议后续将 `e2e/evidence/`、`e2e/.artifacts*/` 加入 `.gitignore`（本轮未改源码/配置）。

### 2.4 E:\androidapp

- 提交：`9a22ba92c5468e2d0ada8c46409f5ca26122c0d6`（父 `97fbf756066fb19da4cd017b01081ae74fbef403`）；推送 `origin main`，远端 tip 已核对。
- 暂存 161 个文件 = 42 个已跟踪修改 + 119 个新增：`app/src/main/**`（Kotlin 源码与 layout/values/manifest）、`app/src/test/**`、`app/src/androidTest/**`、`app/build.gradle.kts`、`gradle/wrapper/gradle-wrapper.properties`、`docs/api/api-contract.md`。
- 未提交：**untracked 0**；`.gitignore` 覆盖的 `base.apk.1`、`logs/`、`app/build/`、`.gradle/`、`*.apk`、`*.jks`、`*.keystore`、`/docs/evidence/` 等未触碰、未暂存。

## 3. 敏感扫描与脱敏结论

方法：未执行 `git add -A`；按显式路径清单 `git add --pathspec-from-file`；只对暂存区执行 `git diff --cached --name-only` / `--numstat` / 仅新增行的模式扫描（未对 `.local` 等大目录做全量读取）。扫描模式包括：`sk-*`、`ghp_/gho_/ghu_/ghs_/ghr_/github_pat_`、`AKIA*`、`AIza*`、Slack token、私钥块、JWT、Bearer 实值、password/pwd 赋值、api/service/secret key / token 赋值、`X-API-Key`、数据库 DSN 等。

| 仓库 | 禁用文件名（.env/sources.local/*.db/*.log/图片/apk/模型等） | 二进制文件 | 暂存 diff 模式命中（文件/模式组） | 结论 |
| --- | --- | --- | --- | --- |
| news | 0 | 0 | 6 | 均为测试占位值与文档说明文本 |
| news-insight | 0 | 0 | 34 | 均为测试占位凭据/脱敏测试用假值 |
| insight-web | 0 | 0 | 3 | 均为 e2e/Vitest 假密码与 localStorage 键名 |
| androidapp | 0 | 0 | 2 | 均为测试假凭据 |

- 命中复核（脱敏查看，不打印真实值）：测试中的 `wp2-*`/`Wp10-*`/`sk-test*`/`sk-yao*`/`sk-utm*`/`Aa1!*`/`Fake*`/`OldP*`/`NewP*`/`Temp*`/`Stro*` 均为测试合成值；`X-API-Key` 命中为短测试头值（如 wrong-key / secret-key）或仅文档中的键名；`docs/implementation-reports/wp11-client-matrix-review.md` 的 password 命中为 UIAutomator XML 属性 password=true 的说明文字。
- 对 insight 测试常量 `SERVICE_KEY`/`TEST_PASSWORD`/`CANARY_PASSWORD` 与 4 个本地 `.env`（`E:\news\.env`、`E:\news-insight\.env`、`E:\insight-web\.env`、`E:\newsdocker\v3\.env`）做了程序化比对：均未出现（未输出任何值）。
- PII 扫描：暂存内容中的邮箱形态仅见示例域（`example.com`/`example.invalid`）及既有公开项目维护者邮箱；电话形态命中来自 SBOM/manifest 中数字串，非真实用户信息。未提交任何真实用户数据、数据库正文或日志。
- 未发现疑似真实密钥，故未触发“unstage 并停止”的条件；四仓均已推送。

## 4. GitHub Actions 观察

观察窗口：自推送后（约 04:05 +08）开始，按 `gh run list --commit <sha>` 与 `gh run watch --interval 15` 查询，未超过 15 分钟。

| 仓库 | Workflow 触发规则 | 新提交对应 run | 结果 |
| --- | --- | --- | --- |
| androidapp | `android-ci.yml`：push（任意分支）/ PR / workflow_dispatch | [Android CI #53030275127](https://github.com/Logic769/xmsb-android/actions/runs/53030275127) | **success**（2026-12-31T20:05:01Z → 20:10:25Z，约 5 分 24 秒） |
| news | `deploy-test.yml`：`push`/`pull_request` 仅 `master`，另 schedule / workflow_dispatch | `gh run list --commit 60243ef` → `[]` | 未触发（feature 分支 push 不匹配分支过滤；未创建 PR） |
| news-insight | `ci.yml`：`push`/`pull_request` 仅 `master`，另 workflow_dispatch | `gh run list --commit 6b0be4a` → `[]` | 未触发（新分支 push 不匹配；未创建 PR） |
| insight-web | 新增 `ci.yml`：`push` 仅 `main`/`master`，PR，workflow_dispatch | `gh run list --commit ecacdc0` → `[]` | 未触发；workflow 仅存在于 feature 分支，fork 默认分支无 `.github/workflows`（API 404）；未创建 PR |

Android CI 详情（run 53030275127）：
- event=push、branch=main、headSha=`9a22ba92c5468e2d0ada8c46409f5ca26122c0d6`、workflow=Android CI、job `build` 全部关键步骤 success：Set up job / Checkout / Set up JDK 21 / Set up Android SDK / Install Android SDK components / Make Gradle wrapper executable / **JVM unit tests** / **Lint and build unsigned Release** / **Upload unsigned Release APK** / Post steps；`Upload test and lint reports on failure` 按设计 skipped。
- 失败 job：无。
- 非阻断注解（不导致失败）：GitHub 提示 `actions/checkout@v4`、`actions/setup-java@v4`、`actions/upload-artifact@v4`、`android-actions/setup-android@v3` 仍基于 Node.js 20（被强制用 Node 24 运行）；`setup-java v4` 已弃用、建议升级 v5。可后续跟进 workflow 依赖版本（本轮未改源码）。
- news 分支此前的最新 PR run 为旧提交 `ab3f4fd` 的成功记录，不代表 `60243ef`；`60243ef` 无对应 run。news-insight/insight-web 均无新 run。
- 未手动 `workflow_dispatch`、未创建 PR、未向其他分支推送；如需验证这三个仓库的 CI，可由维护者在授权后创建 PR 或手动 dispatch（注意 news 的 `workflow_dispatch` 会额外运行 `docker-build-full` 与 live-news 抓取任务）。

## 5. 残余与后续建议

1. 本报告 `E:\news\docs\implementation-reports\wp11-release-commit-ci-report.md` 与脱敏后的 `wp11-android-avd-report.md` 已作为 news 的 docs 补充提交推送（不在 `60243ef` 中），提交信息 `docs: add WP11 release commit/CI report and redact AVD report local path`。AVD 报告仅将本机用户目录替换为 `%USERPROFILE%`，其余内容未改。补充说明：首次 docs 补充提交 `904ce5a` 中脱敏正则未命中，AVD 报告在该提交内仍含本机用户目录路径；随后提交 `1c9861c` 已将该路径替换为 `%USERPROFILE%`（仅 1 行变更）。遵守不 force push / 不改写已推送历史的约束，未 amend/重写 `904ce5a`；最新 HEAD `1c9861c` 及后续提交的文件内容均不含该路径。
2. news 在补充 docs 提交后仍有 3482 个排除的 untracked 文件（见 2.1）；其中 2 份含本机路径的文本报告、`HANDOFF.md`、2 个隧道/演示脚本若需入库，需先脱敏本机用户路径、主机地址与安全选项后再单独提交。
3. insight-web 剩余 200 个 e2e evidence/artifacts 文件未提交；建议后续补充 `.gitignore` 规则并清理本地产物。
4. news / news-insight / insight-web 本次推送未触发 CI（分支过滤）；android 已通过。未做生产部署或任何生产环境变更。
5. 失败 job：无；未读取或输出 CI 日志中的敏感信息。
