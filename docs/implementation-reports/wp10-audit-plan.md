# WP10 只读审计与执行方案（供应链、保留期、隐私、安全、备份与基准）

- 任务：`tree=tree-3415291689184691` / `task-16`（WP10 只读审计子任务 `wp10-audit`）。
- 审计时点：2026-12-31 17:44–18:00（Asia/Shanghai）。本报告是唯一业务交付；只读证据脚本/临时数据在 `E:/news/.local/wp10/`（未提交）。
- 基线：`E:/news/docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP10、§4、§5）、`system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`、`llm-cost-optimization-result-report-2026-12-31.md`（§5.4/§6/§7）、`wp11-perf-stability-report.md`、`wp10-audit.md`、`wp10-fix-report.md`、`wp10-review.md`、`wp10-review-final.md`、`wp9-contract-design.md`。
- 只读边界：未改业务代码/测试/生产配置/生产 DB；未 commit/push/reset/clean；未创建 subagent；未向生产 API 发请求、未调用真实付费 LLM/embedding、未下载模型、未启动浏览器/真机；未打开或回显 `.env`、`sources.local.json`、密钥、正文、用户信息。读取 `E:/newsdocker/v3/docker-compose.yml` 仅限非密钥键名与端口/默认值。
- 工作区 HEAD（只读核对）：`news` `ab3f4fd`（`feat/site-adapters`，porcelain 49 项）、`news-insight` `2a4c55c`（`feat/semantic-search`，95 项）、`insight-web` `397533e`（`fix/nginx-api-key-passthrough`，76 项）、`androidapp` `97fbf75`（`main`，73 项）。四仓库仍是未提交工作区；本报告行号为 2026-12-31 17:44–18:00 快照，其他 WP 并行改动后须复核。

## 0. 结论摘要（先看）

1. **上轮 WP10 修复仍有效，但本轮发现新的代码级隐私/保留期缺口。** 定向测试：news `regression.test_wp10_security` **6 tests OK**；insight `tests/test_wp10_security.py` **23 passed**；扩展安全/保留矩阵 news **114 tests OK**、insight **122 passed**（均清代理变量，见 §1.3）。跨用户收藏/历史/通知隔离探针通过。
2. **新确认 Must（隐私响应泄漏）**：`RequestValidationError` 处理器把 Pydantic `exc.errors()` 原样放进 `details`；探针以合成 canary 作为超长密码调用 `POST /v1/auth/login`，422 响应体包含该 canary（`details[].input`）。见 §9 M1。
3. **新确认保留期缺口（P1/Must 待分派）**：`stage_worker_heartbeats`、`ingest_article_seq_state` 两表在 `db.py` 建表但不在 `prune_old_data`/`_prune_wp3_wp4_data`/dry-run 列表中，无任何 TTL；`user_search_history` 的 180 天 TTL 只在“写入新搜索”时顺手清理，沉默用户的查询原文可无限保留；无账号删除/导出接口（用户记录、偏好、收藏、历史无生命周期出口）。见 §3、§9 M2。
4. **脱敏与暴露面**：上轮修好的 `redact_text`/`sanitize_error_summary` 仍通过；但 crawler 多处日志直接打印原始 URL（含查询串）、insight 多处日志打印原始 `article_id`；未鉴权 `GET /health` 返回完整 24h LLM 指标与 embedding backlog（模型名、cost/tokens、熔断状态、队列/覆盖率，不含密钥/base URL/DB 路径）；`POST /v1/auth/login` 成功响应无 `Cache-Control: no-store`。见 §4。
5. **鉴权/CSRF/缓存/XSS 总体成立，存在 2 个需收敛点**：无 cookie 会话（Bearer 在 `Authorization`，CSRF 面小）；HTML 双端白名单清洗通过；但 `_client_ip()` 只取 `request.client.host` 且忽略 `X-Forwarded-For`，在 Nginx 反代部署下所有用户共享代理 IP 的登录失败桶（15 分钟 30 次即全员 429；`operation_logs.ip` 也只记录代理 IP）；登录锁定 5 次可被用于针对账号的 DoS。见 §5.4。
6. **供应链缺口最大在 insight 镜像与本地模型**：`news` 已固定基础镜像 digest 且 `constraints.txt` 锁版本，但未用 `--require-hashes`；`insight` 基础镜像/全部运行依赖未锁（本地 venv `fastapi 0.165.0` 已与 news 镜像约束 `0.162.0` 漂移），模型在构建期从 `hf-mirror.com` 下载，`LOCAL_*_REVISION/SHA256` 只写入 `MODEL_MANIFEST.json`，**未传给 fastembed、未校验权重哈希**；四仓库无 SBOM/许可证/Vuln 扫描；Web 无 CI；Android Gradle wrapper 无 `distributionSha256Sum`、无依赖校验元数据且使用 jitpack。见 §2。
7. **备份制品当前可读且完整，但迁移证据与当前代码存在版本差**：只读校验 14:49 备份：`news-pre-release.db`（38,006,784 bytes，`integrity=ok`，`user_version=12`，3 张业务表）、`insight-pre-release.db`（15,724,544 bytes，`integrity=ok`，18 张表）哈希与 manifest 一致，`.env.bak`/`docker-compose.yml.bak` 哈希一致。但结果报告 §6.3 记载 staging 从 news v12 升到 **v13**，当前代码 `SCHEMA_VERSION = 14`；insight 备份为 18 张表、结果报告 staging 记录 30 张业务表，而当前 `app/db.py` 有 33 条 `CREATE TABLE IF NOT EXISTS`——**当前工作区代码的迁移/回滚兼容尚未被已有演练覆盖**，需在副本上重做。见 §6。
8. **2 小时基准已有隔离证据，但还不是生产等价**：WP11 报告是 8 worker（生产实际 `INSIGHT_API_WORKERS=1`）、`SEARCH_MODE=keyword`（`LOCAL_MODEL_CACHE` 指向不存在的 `no_models`）、fake LLM、5000 条合成数据、`RETENTION_DAYS=0`、无 slow-reader/WAL checkpoint starvation 注入。`tools/wp11_perf_harness.py` 当前没有 slow-reader 参数，硬编码 `SEARCH_MODE=keyword`（`:412`）与 `LOCAL_MODEL_CACHE=no_models`（`:413`）。重跑方案与待实现项见 §7。

## 1. 审计方法、运行命令与实测结果

### 1.1 只读证据与脚本

| 证据 | 路径 | 说明 |
|---|---|---|
| 隐私/隔离探针 | `E:/news/.local/wp10/privacy_probe.py` | 隔离 `DATA_DIR=E:/news/.local/wp10/probe_data`、`NEWS_SOURCE_MODE=demo`、无 LLM key；仅合成用户/数据；TestClient 进程内，不触网络 |
| 备份校验脚本 | `E:/news/.local/wp10/verify_backup.py` | 只读比对 `E:/newsdocker/backups/wp11-release-20261231-144949/` 的 manifest SHA-256、`PRAGMA integrity_check/user_version`、表数 |
| 证据目录扫描 | 无落盘（PowerShell 只读） | `E:/news/docs/implementation-reports/evidence/` 共 252 文件（148 PNG、100 文本）；对文本按 Bearer/`sk-`/`password=` 等正则做模式扫描，命中 0 文件；PNG 未做像素级审计 |

### 1.2 代理变量与测试环境说明

- 运行测试前清理全部大小写 `HTTP_PROXY/HTTPS_PROXY/NO_PROXY/ALL_PROXY`（含 `NODE_USE_ENV_PROXY`）；首次用管道式 `Get-ChildItem Env: | ... | Remove-Item` 未生效（Python 子进程仍看到 proxy 变量），导致 insight 7 个走 `httpx.Client` 的测试（accounts_api 1、search_history_api 4、concurrency 2）出现 `httpx.InvalidURL: Invalid port: ':1]'`（非代码回归）。改为逐个 `Remove-Item -LiteralPath Env:<name>` 后复跑全部通过；下列结果是清理后的真实结果。

### 1.3 本轮实际运行的测试（命令与结果）

```powershell
# 先清理代理（每个命令前执行相同前缀）
foreach ($n in @('HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY','http_proxy','https_proxy','no_proxy','all_proxy','NODE_USE_ENV_PROXY')) { Remove-Item -LiteralPath "Env:$n" -ErrorAction SilentlyContinue }

# news 定向 WP10
E:\news\.venv\Scripts\python.exe -X utf8 -m unittest regression.test_wp10_security -v
# => Ran 6 tests in 0.001s / OK

# news 扩展安全/保留/归档/清理（WP10 + security_hardening + v12_hardening + html_sanitize + config_store + article_archive + job_cleanup + wp2_outbox_413）
E:\news\.venv\Scripts\python.exe -X utf8 -m unittest regression.test_wp10_security regression.test_security_hardening regression.test_v12_hardening regression.test_html_sanitize regression.test_config_store regression.test_article_archive regression.test_job_cleanup regression.test_wp2_outbox_413 -v
# => Ran 114 tests in 9.779s / OK

# insight 定向 WP10
E:\news-insight\.venv\Scripts\python.exe -m pytest tests/test_wp10_security.py -q -p no:cacheprovider
# => 23 passed in 5.22s

# insight 扩展安全/用户隔离/保留/缓存/可观测（wp10_security + accounts_api + search_history_api + notifications + jobs_prune + wp7_cache + wp2_observability + wire + concurrency）
E:\news-insight\.venv\Scripts\python.exe -m pytest tests/test_wp10_security.py tests/test_accounts_api.py tests/test_search_history_api.py tests/test_notifications.py tests/test_jobs_prune.py tests/test_wp7_cache.py tests/test_wp2_observability.py tests/test_wire.py tests/test_concurrency.py -q -p no:cacheprovider
# => 122 passed in 56.86s
```

探针输出（摘要，完整值见脚本；未使用真实密钥）：
- `login_oversize_password_status 422`、`validation_body_contains_canary True`、`details_has_input_field True`；
- 用户 B 看不到用户 A 的收藏/历史（`favB_list_total 0`、`histB_list_total 0`、`favA_list_total 1`）；用户 B 删除用户 A 的收藏返回 `removed: False` 且不改变 A；用户 B 对通知的未读状态不受 A 标记影响（`notifB_list_unread 1`）；
- `/health` 200，顶层 `auth_enabled/embedding/llm_enabled/llm_kill_switch/llm_metrics/news_source_mode/status/version`；`llm_metrics.provider` 含 `model/state/error_rate/...`；`embedding` 含 `model/backlog/coverage/runtime/...`；响应大小 3,508 bytes；不含服务 key/DB 路径/news_base_url（既有测试断言）。

备份校验输出：
```text
news exists True size 38006784 sha_matches_manifest True  integrity=ok user_version=12 tables=3
insight exists True size 15724544 sha_matches_manifest True  integrity=ok user_version=2 tables=18
docker-compose.yml exists True size 6095 sha_matches_manifest True
.env exists True size 2194 sha_matches_manifest True
```

## 2. 供应链与模型清单

### 2.1 四仓库现状

| 组件 | 构建/依赖锁定现状 | hash/校验 | license 现状 | SBOM/扫描 | 缺口 |
|---|---|---|---|---|---|
| crawler（`E:/news`） | `Dockerfile:12` 基础镜像 `python:3.12-slim@sha256:5e2b…` 固定 digest；`docker/constraints.txt` 固定 22+ 运行依赖（lxml 6.0.2、pyyaml 6.0.3、playwright 1.62.0、fastapi 0.162.0、starlette 1.10.0、uvicorn 0.54.0、pydantic 2.14.2 等）；`uv.lock` 在仓库 | 约束只锁版本，`Dockerfile:39` `pip install --constraint` **未 `--require-hashes`**；Chromium 由 `playwright install`（`:44`）构建期下载，无哈希；`PLAYWRIGHT_DOWNLOAD_HOST` 可改下载源 | 项目 GPL-3.0-only（`pyproject.toml`）；运行依赖以宽松许可为主（lxml BSD-3、PyYAML MIT、playwright Apache-2.0、FastAPI MIT、uvicorn BSD-3 等），无自动许可证清单 | 无 SBOM；CI 校验 digest/constraints 存在（`deploy-test.yml` docker-build），无 CVE/许可证扫描 | 依赖包哈希未强制；Chromium 二进制来源/哈希未固定；`uv.lock` 未作为安装输入 |
| insight（`E:/news-insight`） | `Dockerfile:2` `FROM python:3.12-slim` **无 digest**；`Dockerfile:28` `pip install ".[models]"` 只锁 `fastembed==0.10.0`，fastapi/uvicorn/httpx/pydantic/numpy 及传递依赖未锁；无锁文件/constraints | 无 wheel 哈希；模型权重在 `Dockerfile:28-29` 构建期由 `HF_ENDPOINT` 默认 `https://hf-mirror.com`（`:13`）下载；`LOCAL_*_REVISION/SHA256`（`:14-21`）只传环境变量 | 项目 MIT；fastembed 0.10.0 元数据中两个 bge 模型记为 MIT（来自 `wp10-audit.md`，本轮未联网/未重新解包验证）；onnxruntime 等传递依赖许可证未盘点 | 无 SBOM；CI `ci.yml` 跑单测/ruff/mypy/YAML/docker smoke，无 SCA/许可证/哈希校验 | 版本漂移：本地 venv 实测 `fastapi 0.165.0 / pydantic 2.14.4`，与 news 镜像约束 `0.162.0 / 2.14.2` 不同；镜像重建结果不可复现 |
| Web（`E:/insight-web`） | `Dockerfile:2` `node:22-alpine`、`:18/:27` `nginx:1.27-alpine` 均为浮动 tag；`npm ci`（`:12`）使用 `package-lock.json` `lockfileVersion 3`（含 integrity） | `package-lock.json` 有 integrity 哈希；基础镜像与 nginx 无 digest；`Dockerfile.value-v2` 基于既有本地镜像增量覆盖，非从源码可重建 | 依赖为 MIT/Apache-2.0 等（Vue/Element Plus/axios/Markdown-it/Pinia；echarts Apache-2.0），未生成 NOTICE/许可证清单 | 仓库无 `.github/workflows`，无 SBOM/SCA/audit；本轮未运行 `npm audit`（需网络） | 无 CI 门禁；基础镜像不可复现；`Dockerfile.value-v2` 依赖外部基础镜像 |
| Android（`E:/androidapp`） | `gradle/libs.versions.toml` 固定版本（Kotlin 2.1.0、AGP 8.7.3、AndroidX、OkHttp 4.12.0、Retrofit 2.11.0 等）；`gradle-wrapper.properties:3` Gradle 8.12 | `gradle-wrapper.properties` **无 `distributionSha256Sum`**；Gradle 无 `verification-metadata.xml`/依赖锁定；`settings.gradle.kts` 使用 google/mavenCentral **jitpack.io**；根目录有 51 MB `base.apk.1`（来源/归属未在仓库说明） | 未盘点（AndroidX/Kotlin/OkHttp/Retrofit 等 Apache-2.0 为主），无 SBOM/NOTICE | `android-ci.yml` 跑 JVM 单测/lintRelease/assembleRelease，无 SCA/SBOM/依赖校验 | wrapper 与依赖哈希未固定；jitpack 供应链风险；大二进制制品卫生问题 |

### 2.2 模型与外部模型服务清单

| 项 | 版本/来源 | 用途 | revision/sha 强制校验 | 镜像内 | 备注 |
|---|---|---|---|---|---|
| `BAAI/bge-small-zh-v1.5` | `settings.py:403` 默认；`Dockerfile:29` 构建期从 `HF_ENDPOINT`（默认 hf-mirror）下载到 `/app/models` | 文章/查询 embedding，dim 512 | **否**。`backfill_embeddings.py:897-934` 调 `TextEmbedding(model_name, cache_dir, threads)`，未传 revision、未校验权重哈希；`LOCAL_EMBED_REVISION/SHA256` 只写入 `MODEL_MANIFEST.json`（`:915-931`） | 是（构建期下载） | 运行期 `model_runtime.py:78-83` 用 `local_files_only=True`，不联网；但加载时不校验权重完整性 |
| `BAAI/bge-reranker-base` | `settings.py:404` 默认；同上 | cross-encoder 重排 | **否**。`backfill_embeddings.py:910-924` 同上 | 是 | 许可：fastembed 元数据记 MIT（上轮）；需随 SBOM 固化模型卡与许可证据 |
| DeepSeek LLM（`LLM_MODEL` / 生产键 `group/freemodel`） | 外部 API；`docker-compose.yml` 默认 `deepseek-chat` | 分类/相关性/标签/抽取/价值分 | 不适用（无本地权重）；价格文件以只读挂载，`LLM_PRICING_FILE` | 否 | 不在镜像内；本轮未调用真实 LLM；价格表/模型键需与供应商对账（见结果报告 §5.5/R4） |

**未审查模型入镜像可能性**：代码检索到的本地模型仅上述两个（`app/model_runtime.py`、`app/backfill_embeddings.py`、`settings.py:401-410`）；未发现其它本地权重下载路径。但 `fastembed` 的默认缓存/模型解析行为未逐版本审计，若未来新增 `LOCAL_*_MODEL` 或修改 `download-models` 而不过清单，会把未审查模型带入镜像——需要构建门禁（§2.3）。

### 2.3 可执行供应链清单（本轮不联网、不改镜像；供 lead 分派）

| # | 动作 | 验收 | 优先级 |
|---|---|---|---|
| SC-1 | insight：`Dockerfile:2` 固定 `python:3.12-slim@sha256:<digest>`；引入锁定文件（`uv.lock`/`constraints.txt`/`pip` hash 锁）并用 `pip install --require-hashes` 或 `uv sync --frozen`；补 CI 漂移检查（对齐 news `docker-build` 的 digest/constraints 断言） | 同一 commit 两次构建 wheel 集合/版本一致；CI 失败于未锁依赖 | P0 |
| SC-2 | news：保留 `constraints.txt`，追加 hash 校验（`pip install --require-hashes -r requirements.lock` 或 uv 导出的 hashed lock）；固定 Playwright Chromium 版本/下载源并记录二进制哈希（构建后生成校验清单） | 镜像构建在镜像源不可信/被替换时可失败；哈希清单入 release evidence | P1 |
| SC-3 | 模型供应链：构建期不联网或只从内部受控仓拉取**带 sha256 的离线权重归档**；把 `LOCAL_*_REVISION/SHA256` 变成硬校验（构建时校验权重文件/目录哈希，运行 `model_runtime.load()` 再校验），失败即 fail closed；`MODEL_MANIFEST.json` 增列文件级哈希、来源 URL、revision、许可证；未在允许清单的模型不得入镜像 | 篡改一个权重文件时构建/加载失败；manifest 哈希可复现；许可证据随 release 存档 | P0 |
| SC-4 | SBOM：为 attempt 两镜像（Python）、Web（npm）、Android（Gradle）生成 CycloneDX/SPDX，合并为系统 SBOM；Web 补 CI（仅只读检查，注意 `npm run lint` 带 `--fix`，CI 用无 fix 命令）；Android 固定 wrapper `distributionSha256Sum`、添加 Gradle dependency verification/lock、评估移除/固定 jitpack；清理 `base.apk.1` 或移出仓库并记录来源 | 每个发布制品附 SBOM + 许可证清单；CI 有依赖校验失败用例 | P1 |
| SC-5 | 漏洞/许可证门禁：对 SBOM 跑离线可审计的 SCA（OSV/Trivy 等，CI 联网拉漏洞库；不得在运行时联网），定义允许许可证与高危阻断策略；输出报告入 `docs/implementation-reports/`。 | 新高危依赖可阻断发布；许可证冲突有结论 | P1 |
| SC-6 | Web 基础镜像（node/nginx）固定 digest；`Dockerfile.value-v2` 记录基础镜像 digest 或退役；确认 `.dockerignore` 不含 secrets（现状 `E:/insight-web/.dockerignore` 显式排除 `.env*`、证书与 `backups`，仅保留 `.env.production`；需确认该文件只有 `VITE_*` 非敏感变量） | 基础镜像不可变性；镜像内无密钥/证书文件扫描证据 | P1 |

## 3. 保留期矩阵（逐表 owner / TTL / 级联 / 决策 / 磁盘阈值）

说明：owner 列为建议责任方（Crawler=news 维护者，Insight=news-insight 维护者，Ops=运维，Owner/业务=负责人/业务/法务）。`RETENTION_DAYS` 默认 90（`settings.py:394`，0=永久）；清理入口为启动、每批分析成功、`prune` CLI（`main.py:473,1578`、`jobs.py:319`、`__main__.py:233/276`）。SQLite 无外键，级联靠显式 DELETE。

### 3.1 Crawler（`E:/news`）

| 对象 | Owner | 当前 TTL/清理（证据） | 级联/保护 | 状态 | 需业务/法务决策 |
|---|---|---|---|---|---|
| `articles`（含 `content/raw_content/body_html/images`） | Crawler | 无 TTL；仅 `--force`/重抓 upsert（`news_crawler.py` schema `:77`） | 供列表/详情/归档/outbox 读；正文永久保留 | 已实现（无保留期） | 文章正文是否永久保留？隐私删除/来源下架请求如何执行（当前无按 URL 删除流程） |
| `article_archives` + `archive/**/*.gz` + `.meta.json` | Crawler | 365 天（`article_archive.py:33`）；`cmd_run` 末尾与 `JobManager._cleanup_finished` 调 `prune_expired_archives`（`news_crawler.py:5658`、`news_api/jobs.py:96-101`） | 过期文件移入 `archive_trash/{日期}/` 后再删索引；**prune 只看有索引行，孤儿文件永不清理**（`article_archive.py:237` 注释） | 已实现（365d） | 确认 365 天；孤儿文件补偿扫描是否要做 |
| `archive_trash/**` | Ops | **无清理**（只移动不删除） | 独立目录，无索引 | 未实现 | 保留窗口（建议 30–90 天后删除）与法务保留；磁盘阈值 |
| `crawl_runs` | Crawler | **无清理**（schema `news_crawler.py:151-177`） | 含 `error_summary`（已脱敏）、计数 JSON；run 账本跨分析任务读取 | 未实现 | 建议保留 90–180 天或最近 N 次；失败取证是否延长 |
| `crawl_run_sources` | Crawler | **无清理**（`:179-195`） | 随 run 产生，按 `(run_id, source)` | 未实现 | 建议随 `crawl_runs` 同窗口级联删除 |
| `crawl_source_state` / `scheduler_state` | Crawler | 覆盖更新，固定行数（来源数 / job_name 数；`scheduler_state` 含 `last_outbox_readiness_json`） | 无增长 | 已实现（无需 TTL） | 无 |
| `article_outbox` | Crawler | **无清理**（schema `:221-253`）；只存指针/hash（`content_hash/input_parts_json`），不存正文；payload 发送时从 `articles` 取正文（`outbox.py:406-408,1606`） | 同时是增量游标/重放源；删除 delivered 会让落后 cursor 无法重放；与 insight `ingest_events`/`ingest_article_seq_state` 幂等窗口耦合 | 未实现 | **需联调**：建议 delivered/superseded 保留 ≥90 天且 ≥ 最大消费 lag；dead 需人工可观察后清理；需消费者水位/归档方案 |
| `crawl_jobs` | Crawler | 30 天已结束作业清理（`news_api/jobs.py:26,82-101`，JobManager 启动/提交时触发） | 运行中保留 | 已实现（30d） | 确认 30 天；`crawl_jobs` 与 `crawl_runs` 统计口径 |
| `backups/sources_local_*.json` | Crawler/Ops | **无清理**；每次配置写前 `shutil.copy2` 全量备份（`news_api/config_store.py:62-68`） | 备份含 `api.headers` 凭据（config_store.py 注释 `:70`）；`NEWS_BACKUP_DIR` 默认 `/app/backups` | 未实现 | 备份保留 N 份/天数、权限、是否加密；含凭据的旧备份需清理策略 |
| `data/*.db-wal/-shm` 与 DB 体积 | Ops | SQLite WAL + `busy_timeout`（AGENTS §7.3）；无磁盘阈值/告警 | 长读可能拖住 checkpoint | 未实现（阈值） | 见 §3.3 阈值提案需批准 |

### 3.2 Insight（`E:/news-insight`）

统一清理函数：`db.py:2851-3070`（`prune_old_data`，单事务）与 `:2690-2816`（`_prune_wp3_wp4_data`，保护活跃阶段 `queued/running/retryable` 与当前投影 generation）；`prune.py:81-103` 为 dry-run 表清单；`stage_cache.prune_stage_cache`（`stage_cache.py:1137-1162`）。

| 对象（表） | Owner | 当前 TTL / 触发（证据） | 删除级联/保护 | 状态 | 需业务/法务决策 |
|---|---|---|---|---|---|
| `analyzed_articles` 及其投影：`article_tags`、`extractions`、`article_checklists`、`favorites`、`browse_history`、`notifications`(+`notification_reads`)、`article_embeddings`、`article_value_scores`、`embedding_backfill_state`、`near_duplicate_hints`、`stage_cache_articles`/独占 `stage_cache` | Insight | `RETENTION_DAYS=90`（`settings.py:394`）；`db.py:2868-2995,3029-3058`；`favorites/browse_history` 也随文章到期被删 | 按 `article_id` 显式级联；同 `stage_cache` 仅当无其它文章关联时删条目；`RETENTION_DAYS<=0` 全部保留 | 已实现（90d） | 收藏/历史/通知随文章 90 天删除是否符合产品预期？用户长期收藏是否应独立保留？ |
| `analysis_article_inputs`（完整 title/body/body_html/url 快照） | Insight | 90 天；`db.py:2715-2733`（`_prune_wp3_wp4_data`） | 保护当前投影 generation 与活跃/被投影引用阶段的 generation | 已实现（上轮修复，定向测试通过） | 正文快照 90 天是否符合隐私政策；是否需按文章立即删除接口 |
| `analysis_stage_runs` / `analysis_stage_results` | Insight | 90 天；`db.py:2735-2762` | 仅终态超期；保护活跃阶段/当前投影引用；结果按保留阶段保护 | 已实现 | 阶段结果含抽取派生片段/证据，保留期与文章一致 |
| `ingest_events` | Insight | 90 天；`db.py:2764-2782` | 保护当前投影与活跃阶段 generation；**删除后旧 outbox 重放会失去幂等记录** | 已实现（与 outbox 保留耦合） | 需与 crawler outbox 保留窗口对齐（见 §3.1） |
| `ingest_article_seq_state` | Insight | **无清理**（schema `db.py:439-448`；仅 `ingest.py:638-655` upsert 水位） | 每 `(namespace, article_id)` 一行，永不删除 | **未实现（缺口）** | 建议随文章/保留期清理，或仅在 waterline 窗口外归档；与 outbox 重放窗口联动（§9 M2） |
| `analysis_runs` | Insight | 90 天，终态且未被活跃 job/保留阶段引用；`db.py:2784-2800` | 有引用保护 | 已实现 | 运行账本保留时长/审计要求 |
| `analysis_jobs` | Insight | 90 天，仅 `succeeded/failed`；`db.py:3035-3042` | `queued/running` 永不删；被活跃 job 引用的 run 保护 | 已实现 | 长期审计/成本对账是否需保留更久（当前成本主表是 `llm_attempts`） |
| `runs` | Insight | 90 天，`started_at < cutoff`；`db.py:3032-3033` | 无保护（阶段/作业引用在其它表） | 已实现 | 同上 |
| `llm_attempts` / `llm_stage_events` | Insight | 90 天；`db.py:3043-3052` | 无级联；含 tokens/cost/估算标记/错误类别（脱敏文本） | 已实现（90d） | 成本对账/财务审计可能要求 1 年+；需负责人定 |
| `operation_logs` | Insight | 90 天；`db.py:2802-2807` | 含 username、ip、action、target（可含 article_id）、detail | 已实现（90d） | 审计日志合规保留期（可能长于 90 天）与 IP 脱敏/访问控制需确认 |
| `sessions` | Insight | 有效会话 TTL 7 天（`settings.py:288`）；过期或 `revoked_at` 非空在 prune 删除（`db.py:2809-2815`）；dry-run 测试通过 | 注销/改密撤销；禁用用户撤销全部会话（`main.py:1288-1289,1316`） | 已实现 | 无 |
| `stage_cache` / `stage_cache_articles` | Insight | TTL 7 天（`STAGE_CACHE_TTL_SECONDS`）、最大 10000 条 / 64 MiB（`settings.py:530-539`、`stage_cache.py:1070-1134`）；`prune_stage_cache` 淘汰过期/超限；文章到期级联 | 仅存派生结果+metadata（无 prompt/正文，`stage_cache.py:43`）；共享条目按引用保留 | 已实现 | 缓存结果含 OCR/抽取派生片段，隐私保留与 TTL 需确认 |
| `stage_cache_events` | Insight | 30 天（`STAGE_CACHE_EVENT_RETENTION_DAYS`，`stage_cache.py:1147-1155`） | 无正文；`prune` 与 worker 触发 | 已实现 | 无 |
| `analysis_shadow_results` | Insight | 7 天（`ANALYSIS_SHADOW_RETENTION_DAYS`，`prune.py:160-208`、`db.py:2819-2848`），独立于 `RETENTION_DAYS` | 存脱敏/伪名 ref 与标签 JSON；无正文 | 已实现（7d） | 是否需更长影子审计 |
| `extraction_shadow` 文件目录 | Insight | 7 天（`extraction_shadow.py:41-80,161-170`），**延迟清理：仅在写入/读取时顺手 prune** | 目录内文件按天分片；无独立定时任务 | 部分实现（缺口：无新流量时旧文件不清理） | 纳入统一 maintenance 或定期 prune；保留期确认 |
| `user_search_history`（查询原文、结果数、点击） | Insight | 180 天 / 每用户最多 200 条，但**只在 `record_search()` 内清理**（`accounts.py:389-465`） | 单条/全部删除接口存在（`main.py:1148-1161`）；不随文章级联 | **部分实现（缺口）**：沉默用户旧查询无限保留 | 需全局 prune（按用户/全局 180 天）；查询原文属敏感个人数据，保留期需负责人批准 |
| `favorites` / `browse_history` / `user_preferences` / `users` | Insight | 无独立 TTL；仅随文章 90 天删除收藏/历史；用户/偏好无删除接口 | 用户禁用只撤销会话，不删数据；无账号删除/导出 API（路由清单 `main.py:903-1204` 无 delete user/export） | **未实现（隐私权利缺口）** | 需产品/法务决定账号注销、数据导出、删除级联；`search-history` 可单独清空 |
| `stage_worker_heartbeats` | Insight | **无清理**（schema `db.py:451-459`；仅插入/更新 heartbeat，无 DELETE） | 每个 worker 进程一行；进程重启产生新行 | **未实现（缺口）** | 建议删除 `stopped_at` 非空且超 7–30 天、或 last heartbeat 超 1 天的行（§9 M2） |
| `query_embed_cache`（进程内） | Insight | TTL 300 秒、最多 256 条（`settings.py:549-556`） | 仅内存，按进程；多 worker 不共享 | 已实现 | 无（仅观测说明） |
| `sites` | Insight | 只存本地配置镜像？`main.py` 路由显示站点代理到 crawler；表不参与抓取（注释 `:1323-1325`） | 配置数据，无 TTL | 已实现（无需删除） | 无 |

### 3.3 缺口汇总与磁盘阈值提案（需负责人批准）

**已实现**：insight 文章/阶段/输入/事件/日志/会话/缓存/shadow 的 TTL 与活跃保护；crawler 归档 365 天移动、`crawl_jobs` 30 天。
**未实现/部分实现**：crawler `article_outbox`、`crawl_runs`、`crawl_run_sources`、`archive_trash`、配置备份；insight `stage_worker_heartbeats`、`ingest_article_seq_state`、`user_search_history` 全局清理、`extraction_shadow` 定时清理、账号删除/导出与用户数据生命周期。
**磁盘/资源阈值（当前代码无实现；grep 未发现 `disk_usage`/剩余空间/大小上限检查）——以下为建议默认值，需负责人批准后实现**：

| 指标 | 告警（建议） | 自动缓解（建议） | 依据/备注 |
|---|---|---|---|
| 宿主磁盘已用率 | ≥75% | ≥85% 暂停新 crawl/analyze job；≥90% 拒绝新写/只读降级并人工处置 | 两个 SQLite + 归档/备份/镜像同盘；须以实际挂载点为准 |
| `news.db` + WAL / `insight.db` + WAL | 单库 WAL ≥256 MiB 或 ≥DB 25%；DB 日增 >10% | 触发被动 checkpoint + 慢读排查；WAL 连续 10 分钟不回落则停写调查 | SQLite WAL 文档约束；需结合 §7 慢读注入验证 |
| `archive_trash` / `backups/sources_local_*` / `archive` | 目录 >2 GiB 或 >磁盘 10% | 按批准窗口轮转/删除最旧 | 当前只增不减 |
| outbox pending 最老 age / pending 数 | age >30 分钟或 pending >1000（默认 readiness 阈值已存在） | drain 暂停并告警，不盲目扩并发 | 与结果报告 219 pending/`OUTBOX_DRAIN_ENABLED` 关闭现状对应 |
| stage queue lag / oldest queued / dead 增速 | oldest >5 分钟或 retryable 连续增长 | 暂停新入队/降级读取 | 当前 `STAGE_QUEUE_MODE=off`，启用后生效 |
| archive 孤儿文件比 | 孤儿文件数 >0 或体积 >100 MiB | 输出清单人工/脚本清理（prune 不扫孤儿） | `article_archive.py:237` |

## 4. 脱敏与隐私审计

### 4.1 已通过项（本轮复核/测试）

- `telemetry.redact_text`（`telemetry.py:34-81`）对 Authorization/Proxy-Authorization 整头、Bearer、JSON/单双引号键值、含空格值、`sk-` 等通过 `tests/test_wp10_security.py` 合成 canary 用例；`sanitize_error_summary`（`analysis_contract.py:218-236`）通过 news 6 项 WP10 测试。
- 指标：`collect_llm_stats`（`telemetry.py:1181-1341`）按 stage/engine/status 聚合，不写高基数 article ID；`article_ref` 使用 `pseudonym()`（`:254-260`）不可逆短哈希；成本报表 `job` 分组只在已鉴权 API 按需返回（非持久 metrics label）。
- 日志未发现真实密钥/token：测试与历史复核扫描；本轮对 `docs/implementation-reports/evidence` 100 个文本文件按 Bearer/`sk-`/`password=` 模式扫描 0 命中（148 张 PNG 未做像素审查，属未验证项）。
- HTML 清洗：crawler `html_sanitize.py` 剥离 script/style/iframe/form/事件属性/危险 URL（`:26-53`）；insight `html_sanitize.py:17-53,124-136` 再白名单+转义，读写 DB 均调用（`db.py:1141/1151,2243-2244,3573`）；Web 仅 `ArticleView.vue:857-858` 用 `v-html` 渲染清洗后的 `bodyHtml`，并有 CSP 兜底（`nginx.conf.template:6-8,49`）。

### 4.2 确认的隐私/脱敏缺口

| ID | 事实与证据 | 影响 | 建议 |
|---|---|---|---|
| P1 | **422 校验错误回显原始输入**：`app/main.py:2346-2353` 返回 `details: exc.errors()`；`app/wire.py:76-93` 保留 `details`；探针用合成 canary 作为超长密码得到 422 且响应体包含 canary（`details[].input`）。crawler `news_api/app.py:258-272` 同样返回 `jsonable_encoder(exc.errors())`（需 API key，但同样回显输入）。 | 密码/凭据/敏感请求字段进入响应体，可能被浏览器缓存、代理/网关日志、客户端错误上报或调试工具记录；破坏“错误消息不泄漏凭据”。 | 统一 `validation_handler` 只输出 `{loc, type, msg}` 白名单，剔除 `input/ctx/url`；对 `password/token/...` 字段额外脱敏；补 canary 回归（§9 M1）。 |
| P2 | **未鉴权 `/health` 暴露运行详情**：`main.py:644-684` 返回完整 `llm_metrics`（provider 的 `model/state/error_rate/kill_switch`、attempts/tokens/cost、cache_hit、queue、stage_cache、stages/by_stage）与 `embedding`（`model/backlog/backlog_by_category/coverage/runtime`）；探针确认 3.5 KB 响应含模型名等，不含 API key/base_url/DB 路径。 | 匿名者可探测内部模型、成本/调用量、队列/积压、熔断状态与更新节奏；属信息暴露面，且每次都做聚合（虽 30s 缓存，`main.py:537-673`）。 | 拆分为公开轻量 `/health`（status/version/存活）与需鉴权/服务 key 的详细 `/health/details` 或 `/v1/stats/llm`；保留既有字段到鉴权端点；补测试（§9 S1）。 |
| P3 | **日志中的原始 URL / article_id**：crawler `news_crawler.py:3596,3707-3716,3955,2983` 用 `url`/`page_url` 直接打日志（仅列表路径用了 `safe_url`，`:2240,2266`；URL 查询串可能含一次性 token/用户标识）；insight `backfill_industries.py:98,110`、`backfill_relevance.py:105,117,130`、`backfill_value.py:219,313,316`、`backfill.py:160,163`、`ingest.py:1409,1421`、`db.py:2504` 打印原始 `article_id`（可关联 source/URL 的稳定哈希）；`news_client.py:212,305` 日志含 `exc` 文本（`UpstreamError` 可能含内部 URL/截断响应体）。 | 日志/聚合平台可长期保留 URL 参数与文章关联标识；高基数 ID 让日志检索成本增大；`news_client.py:212` 的 `exc` 若含上游响应片段可能带正文/配置片段（`_live_detail` 只带状态码，`_admin_call` 带 detail）。 | 日志中统一用 `sanitize_error_summary(url)`（去 query/userinfo）或仅记录 host/path 哈希；article_id 用 `telemetry.pseudonym` 或仅日志级别 debug；`UpstreamError` 日志先经 `redact_text`/`sanitize_upstream_text`；日志保留期对日志系统另定。 |
| P4 | **登录/认证响应无 `Cache-Control: no-store`**：探针 `login_resp_cache_control None`；`/v1/auth/login` 返回 token（`main.py:893-899`），`/v1/auth/me`、`/v1/me/*`、`/v1/admin/*` 也无显式禁止缓存头；Nginx `/api/` 不缓存但未加 `proxy_no_cache`/响应头。 | 共享缓存/浏览器历史/中间代理在异常配置下缓存 token/个人数据；与“缓存安全”验收项相关。 | 在统一中间件对 `/v1/auth/*`、`/v1/me/*`、`/v1/admin/*` 及带 Authorization 的响应加 `Cache-Control: no-store`（至少 `private, no-store`）；测试断言；Nginx 加 `proxy_cache_bypass $http_authorization`/不缓存。 |
| P5 | **`operation_logs` 记录 username/ip/target/detail**：`main.py:760-779`、登录失败 `:822-891`；`ip` 在 Nginx 后是代理 IP（见 §5.4）；保留 90 天（`db.py:2802-2807`）。 | 管理员可读审计日志（属设计），但 IP 失真降低审计价值；日志中可能有 article_id/favorite 操作目标。 | 修正可信代理 IP 解析；评估日志字段最小化与保留期；限制 `/v1/admin/operation-logs`（目前 `_require_admin`）。 |
| P6 | **客户端错误展示**：Web 统一解析 `msg > error.message > detail`（`src/api/http.ts:307-370`），AdminView 直接显示 `describeError` 的 `err.message`（`AdminView.vue:76,307`）；Android `ApiCall.kt:245-267` 同样取 `msg/error.message/detail` 并展示。后端大多数错误为受控中文消息，但：insight 管理员站点代理把 `UpstreamError` 原文（含 `news_client.py:242-255` 的内部 URL/上游响应截断 300 字）作为 `HTTPException(detail=str(exc))` 返回（`main.py:1334-1389`）；news `/v1/admin/sites` 缺省把 `OSError/ValueError` 字符串拼进 500（`news_api/app.py:604,622,643,653`）。 | 管理员界面可看到内部地址/文件路径/上游错误；若未来普通用户触发同路径或错误被日志采集，会扩大暴露。 | 管理接口只返回受控错误码与用户可读提示，详细原因只写脱敏日志；客户端对 `details` 不直接渲染；补错误映射测试。 |

**其他残余风险（未改/待确认）**：`E:/news/.env` 与 `E:/news-insight/.env` 本地存在真实形态值时（上轮 WP10 记录，未回显、本轮未打开），须确认权限/备份/轮换；图片来自文章外部 https 源（CSP `img-src https:`）会在阅读时向第三方发起请求（IP/UA/Referer 泄露），可评估图片代理或更严格来源白名单；`/docs`、`/openapi.json` 匿名开放为既有设计；`/v1/jobs` 等已按上轮修复。

## 5. 安全复核

### 5.1 Crawler SSRF / 重定向 / 代理边界（代码复核 + 既有测试通过）

- `gne/netguard.py:43-75` 拒绝非 http/https、userinfo、控制字符、回环/私网/保留地址（`ipaddress.is_global`），DNS 解析后逐地址判断；HTTP 连接层 `url_extract.py:291-343` 用解析出的真实 IP 钉扎连接（`_validated_create_connection`），重定向每跳复用校验（`:257-279`），跨 origin 剥离敏感头（`:132-150,273-278`）。
- `fetch_html`（`url_extract.py:1265-1310+`）对 `url_validator` 开启 `_ValidatingRedirectHandler` + `_PinnedHTTP(S)Handler`；`fetch_json`（`:1081-1138`）同样；浏览器路径对每个请求/WS 目标校验（`:850,869`），但 Playwright 自解析 DNS，残余重解析/DNS rebinding 需出口策略兜底（AGENTS §6 已披露）。
- `news_api/tasks.py:283-369`：extract 作业校验 source 存在与 URL 主机归属（`url_host_belongs_to_source`）、最终跳转地址归属、`ensure_url_allowed` 初始与逐跳 validator、默认禁止浏览器回退（`settings.extract_allow_browser`，浏览器禁用由 `NEWS_EXTRACT_ALLOW_BROWSER` 控制），拒绝私网/回环；`news_api/app.py:143-150` 管理站点 `list_url` 预校验。
- 管理 CRUD：`news_api/app.py:598-656` 全部挂 `auth`（API key/Bearer，`require_api_key` `:89-112`，恒定时间比较）；配置写入原子且备份；接口型源/未知键限制由 `config_store.py` 处理（既有测试通过）。
- 归档下载：`article_archive.py:385-420` 用 `resolve()` + `is_relative_to(root)` 防路径穿越，解压上限 `MAX_ARCHIVE_BYTES`，损坏转 404；`list_archives` 按 article_id 参数化查询；路由 `news_api/app.py:475-483` 有 `dependencies=auth`。测试 `test_article_archive`（路径穿越/损坏/权限/回填）通过。
- 结论：SSRF/重定向/归档路径主链路与既有测试通过；未做真实外网/DNS rebinding/重定向链实网验证（约束禁止）。

### 5.2 Insight 鉴权、越权、CSRF、缓存、XSS

- 入站鉴权 `main.py:542-638`：Bearer 存在且无效/过期直接 401，不回落到 X-API-Key（上轮修复保持）；无 Bearer 时仅精确 `X-API-Key` 服务 key（UTF-8 字节 `compare_digest`，`secrets` 模块，`:581-590`）；`/v1/auth/login` 与 `/health`、docs 公开。
- 授权：`_require_admin` 允许管理员或服务 key（`:709-716`）；`_require_operator` 用于 analyze/jobs/ingest（`:718+`）；`/v1/jobs`、`/v1/jobs/{id}` 已限 operator（上轮 WP10 M4 修复，`tests/test_wp10_security.py` 23 passed 含越权矩阵）；探针普通用户访问 admin/jobs=403、服务 key=200。
- 跨用户收藏/历史/通知：探针验证 A/B 隔离；SQL 均以 `user_id` 限定（`accounts.py:301-384`；路由 `main.py:986-1161`）；通知读写按 `_notification_reader`（`:693-707`）用户隔离；`search-history/{history_id}/click` 按 `user_id`（`accounts.py:502`）。
- CSRF：会话不落 cookie，客户端用 `Authorization: Bearer`（`insight-web/src/api/http.ts`），跨站表单无法附加该头；无鉴权本地模式对写请求有 Origin/Sec-Fetch-Site 校验（`main.py:559-580`）。登录接口无凭据 cookie，无登录 CSRF 会话固定问题。**缓存**：见 §4 P4（缺 no-store）。
- XSS：见 §4.1；CSP `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; ... frame-ancestors 'self'`（`nginx.conf.template:6-8`）限制脚本；`v-html` 仅用于清洗后的正文；`SearchHighlight.vue` 不用 v-html。
- 批量写/幂等：`wp9-contract-design.md` 指出的缺口仍存在——代码中无 `Idempotency-Key`/`batch-delete` 实现（grep 无结果；路由清单无 `POST /v1/me/favorites/batch-delete`）；收藏批量取消仍由客户端逐条 DELETE；`POST /v1/jobs` 仅在 queued/running 同 payload 复用；登录每次都新建会话；收藏/历史/通知各写各自事务。SQLite 单写者 + 高并发批删仍有写放大/部分失败风险（见 WP9 设计稿，未在本轮实现）。
- 管理 CRUD：`_require_admin` 保护用户/站点/统计/操作日志；管理员不可禁用/降级自己（`main.py:1272-1274`），禁用/重置密码撤销会话（`:1288-1289,1316`）；用户创建/重置临时密码仅返回一次；未发现普通用户越权路径。残余：可降级/禁用其它管理员（无最后管理员保护，需产品决定）；无管理员删除用户接口。
- `GET /v1/articles/{id}` 自动记录历史为已知设计；Android 双写历史仍由 WP8/WP9 处理（本轮未改）。

### 5.3 请求体/资源限制

- 全局 ASGI 8 MiB 上限（`main.py:640-642`；`_BodyLimitMiddleware` 同时处理 Content-Length 与 chunked，超限 413 统一信封）已由上轮修复；`tests/test_wp10_security.py` 含 8MiB 边界/chunked 测试通过。
- Nginx 模板未显式设置 `client_max_body_size`（默认 1m；grep 无该指令）；经 Web 反代访问 `/insight/api/v1/ingest/articles` 时 >1m 会由 Nginx 返回 HTML 413 而非统一 JSON 信封；crawler outbox 走直连 `INSIGHT_URL` 不受此影响。建议显式设 `client_max_body_size`（与 API 8MiB 对齐并说明策略）并在客户端处理非 JSON 413。
- `/health` 聚合每请求前有 30s 缓存 + 轻量 `SELECT 1`（`main.py:649-673`）；仍匿名可触发聚合刷新（30s 一次），可接受但建议与详细指标拆开（§4 P2）。

### 5.4 登录限速与可信代理 IP（新发现，部署条件性）

- `main.py:746-747`：`_client_ip(request)` 只取 `request.client.host`，忽略 `X-Forwarded-For`/`X-Real-IP`；`main.py:788-811` 以 `(ip, username)` 统计 15 分钟失败：每 IP+用户名 30 次、每 IP 总 120 次触发 429；`LOGIN_MAX_ATTEMPTS=5` 账号锁定 15 分钟（`:61-64,853-857`）。
- 仓库部署中浏览器经 Web Nginx（`nginx.conf.template:82-90,122-130` 设置 `X-Forwarded-For`）再经 `uvicorn app.main:app --host 0.0.0.0 --port 8020 --workers …`（`news-insight/Dockerfile:45`）转发；uvicorn 默认只信任 127.0.0.1 的转发头（未在 Dockerfile/compose 设置 `--forwarded-allow-ips`/`FORWARDED_ALLOW_IPS`），因此容器网络内 Nginx 的 `X-Forwarded-For` 默认不被采信，`request.client.host` 对所有公网用户都是同一 Nginx 容器 IP。
- 影响：①任意人制造 30 次失败即可在 15 分钟内让**所有用户**登录 429（全局 DoS）；②`operation_logs.ip` 只记录代理 IP，审计失真；③针对单个账号 5 次失败可锁定 15 分钟（常见防爆破取舍，但需评估对管理员账号的 DoS）。
- 建议（需部署/安全评审）：仅在来自可信代理的请求上解析 `X-Forwarded-For`（uvicorn `--forwarded-allow-ips` 限定为反代网段，或中间件采用显式可信跳数/最右可信 IP），并让 Nginx 覆盖而非追加客户端可控头；对账号锁定采用延迟/验证码/管理员解锁或 IP+账号组合限速；为限速测试补“不同真实 IP 共享代理”的回归。

### 5.5 本轮未验证的安全项

- 未发真实外网/DNS rebinding/重定向链/慢速攻击/超大并发攻击；未做真实 `nginx -t`/容器启动（本机无 nginx 二进制）；未做真实 TLS/HSTS/证书链扫描；未验证生产 `INSIGHT_REQUIRE_AUTH`/`NEWS_REQUIRE_AUTH` 与 CORS 实际值（引用 WP0 只读结论）；未做依赖 CVE 扫描（需漏洞库/网络）；未做浏览器 CSRF/XSS 实机渗透；Android 未装/未跑设备；未审截图像素内容。

## 6. 备份、迁移与回滚

### 6.1 当前证据复核（只读）

- `E:/newsdocker/backups/wp11-release-20261231-144949/`：`news-pre-release.db` 38,006,784 bytes、`integrity=ok`、`user_version=12`、3 张表；`insight-pre-release.db` 15,724,544 bytes、`integrity=ok`、`user_version=2`、18 张表；两者 SHA-256 与 `backup-manifest.json` 记录一致；`docker-compose.yml.bak`、`.env.bak` 哈希一致（未打印内容）。
- 结果报告 §6.1–6.3：备份使用 SQLite backup API（只读连接），staging 用备份副本验证：news v12→v13（+5 表，7,254 篇不变）、insight 18→30 业务表（967 篇/3 用户不变；当前 `db.py` 33 条 CREATE TABLE，需对账），旧镜像可读迁移后库；images 1.2.0 tar 归档存在；回滚演练切回 1.1.0 并可切回 1.2.0（`rollback-drill.json`）。
- **缺口/待重验**：①结果报告记载 news 迁移到 **v13**，当前工作区 `news_crawler.py:72` 声明 `SCHEMA_VERSION = 14`，且 backup 是 v12/3 表——当前工作区代码（含 v14/WP2 变更）的迁移与旧镜像兼容未由 14:49 staging 覆盖；②insight 当前 `db.py` 表数（含 `ingest_article_seq_state`、`stage_worker_heartbeats` 等）与备份 18 表/演练 30 表需逐表对账；③本轮只验证了备份文件完整性与哈希，**未做恢复打开后的业务校验/旧镜像回读**；④`backup_prod.py` 硬编码 `E:/newsdocker/v3` 并写生产备份目录（`E:/news/.local/wp11/prod/backup_prod.py:5-7`），只能由获授权操作者在生产窗口运行；不要直接复制活动 WAL 文件；⑤`.env.bak` 含生产配置/密钥，需限制权限与保存期限。

### 6.2 可重复执行的隔离方案（本轮不执行生产动作）

**A. 备份与验证（首次生产备份需负责人书面授权；已有备份可只读复核）**
```powershell
# 只读复核已有备份（本轮已跑）：
E:\news\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp10\verify_backup.py
# 期望：所有 sha_matches_manifest True；两个 DB integrity=ok；记录 user_version/tables 与 manifest
```
新增生产备份时只使用 SQLite Online Backup API（`sqlite3.connect('file:...?mode=ro', uri=True).backup(dst)`），目标目录带时间戳、校验 `PRAGMA integrity_check` 与源/目标行数（参考 `backup_prod.py` 的 `backup_db()` 模式）；同时保存 compose/.env 备份但不在日志/报告输出值，备份目录权限收紧。

**B. 隔离迁移/兼容/回滚验证（用备份副本 + 隔离网络/端口，禁止写生产目录）**
1. 准备：把备份 DB 复制到 `E:/news/.local/wp10/stage-<ts>/`（只读源），复制当前 compose 到隔离目录并改卷路径/端口（使用 18xxx–29xxx 且避开 28000/28020/9080/9443/8000/8020）；禁止挂载生产 `data/`；日志中不打印 env 值。
2. 新镜像迁移验证：用当前工作区构建镜像（或已授权制品）在隔离容器启动 `init`/`api`，检查 `user_version`（news 期望 14）、业务表清单/行数、`/v1/health`、`/v1/articles` 抽样（脱敏聚合）。
3. 旧镜像兼容回读：分别用 1.1.0/1.0.0 镜像挂同一迁移后副本，验证能启动、健康、列表/详情 200；确认旧二进制不会破坏新列（当前已有 v13→旧兼容证据，需为 v14 重测）。
4. 回滚路线：首选镜像回滚（切回旧镜像，旧镜像可读新库）；若必须回退 DB，停止写者 → 用备份覆盖/恢复 → 启动旧镜像 → 校验健康/行数；记录时间点、影响窗口与数据丢失范围；不得直接覆盖活动 WAL DB。
5. 生产窗口：任何 `docker compose` 切换/恢复/迁移/重启/备份写入都需负责人授权；本轮未执行（只读命令与副本验证可先做）。

**C. 验收制品**：`backup-manifest`、SHA-256、`integrity_check`、表/行数摘要、迁移前后 schema diff、旧镜像回读状态、回滚演练日志；保留至发布后批准窗口。

## 7. 2 小时 mixed / 生产等价基准执行方案

### 7.1 现有证据与差距

- 已有：`wp11-perf-stability-report.md`——5000 条合成数据集（seed 20261230）、DB 基准表 5、HTTP 20 并发（**8 worker**、keyword、fake/mock）、30 分钟 soak、**2h mixed 8 worker**（877,564 请求，0 错误，RSS/句柄/TCP/错误趋势通过，busy 4 次）、队列 100 条 fake LLM。
- 与生产等价性的差距（对照 `docker-compose.yml` 与 `E:/newsdocker/v3/docker-compose.yml` 只读键）：①生产 `INSIGHT_API_WORKERS=1`（compose 默认 1，WP0 容器实测 1），历史 2h/HTTP 用 8 worker；②历史 `SEARCH_MODE=keyword`、`LOCAL_MODEL_CACHE=no_models`（harness `:412-413`），未走真实 bge 模型/重排；③LLM/embedding 队列为 fake loopback，不代表真实供应商；④`RETENTION_DAYS=0`（harness `:416`），未覆盖保留清理对锁/WAL 的影响；⑤无 slow-reader/WAL checkpoint starvation 注入，仅记录 WAL 字节与 busy 探针；⑥生产同步写入/outbox drain/stage queue 均关闭（`OUTBOX_DRAIN_ENABLED` 空、`STAGE_QUEUE_MODE=off`），构成与压测流量不同的负载组合；⑦历史 E2E 含排队均值 20s 未达 5s 目标；单 worker 对照 keyword 搜索曾达 7.15s（报告 §9）。

### 7.2 建议执行计划（隔离；生产等价配置 = 1 worker；需先分派工具增强）

**前置条件**：冻结代码快照并记录四仓库/相关文件 SHA-256；清除代理变量；只在 `E:/news/.local/wp10/` 生成数据与输出；端口显式绑定 `127.0.0.1` 的 18xxx–29xxx 且排除生产端口；不配置真实 LLM/NEWS key（除临时随机 key），不触 `E:/newsdocker`；如需真实模型，**从授权镜像/受控离线目录复制**模型权重到隔离 run 目录（不联网下载）；如需生产规模/脱敏生产数据，需负责人授权只在隔离副本使用。

**步骤 A：合成数据（固定 seed，可复现）**
```powershell
foreach ($n in @('HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY','http_proxy','https_proxy','no_proxy','all_proxy','NODE_USE_ENV_PROXY')) { Remove-Item -LiteralPath "Env:$n" -ErrorAction SilentlyContinue }
E:\news\.venv\Scripts\python.exe E:\news\scripts\wp11_db_bench.py --build-only --dataset-out E:\news\.local\wp10\datasets\news --rows 5000 --seed 20261230 --force
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\generate_perf_dataset.py --out-dir E:\news\.local\wp10\datasets\insight --count 5000 --seed 20261230 --force
```

**步骤 B：生产等价 2h mixed（当前脚本可跑，但只覆盖 keyword/fake 部分）**
```powershell
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode mixed --concurrency 20 --insight-workers 1 --duration-seconds 7200 --sample-interval 30 --out-dir E:\news\.local\wp10\runs\mixed2h-w1
# 对照（仅解释配置差异，不作为生产验收）：
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode mixed --concurrency 20 --insight-workers 8 --duration-seconds 7200 --out-dir E:\news\.local\wp10\runs\mixed2h-w8
# 30 分钟列表 soak / 100 队列（fake LLM，非真实语义）：
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode soak --duration-seconds 1800 --out-dir E:\news\.local\wp10\runs\soak30
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode queue --items 100 --queue-configs 4 --out-dir E:\news\.local\wp10\runs\queue100
```
**必须增强后再作为“生产等价”验收（待 lead 分派实现，属 WP10/WP11 工具改动，不改业务默认）**：
1. `wp11_perf_harness.py` 增加 `--model-cache DIR`（或 `--semantic-mode`）与 `SEARCH_MODE` 参数，读取真实 bge 权重（离线授权目录）；在 `insight_env` 中不把 `LOCAL_MODEL_CACHE` 写死为 `no_models`（`:413`），并让检索阶段覆盖 semantic/hybrid 真实路径；将运行模式写入 report（避免 keyword 伪称语义）。
2. 增加 slow-reader 注入模式：在 mixed 期间启动独立只读连接（`BEGIN` → 读取大表/慢聚合 → 持锁 N 秒，可重复），同时高频写入/更新；采集 `PRAGMA wal_checkpoint(PASSIVE)` 返回的 busy/log/checkpointed 帧、WAL 字节随时间、读 p95、写 busy/错误、checkpoint 追赶时间；验收参考：停止慢读后 WAL 在 10 分钟内回落到阈值、期间无不可恢复锁错误/无数据不一致、内存/句柄无泄漏；若 WAL 持续增长或 checkpoint 长期 busy>0 则判 checkpoint starvation 失败并输出证据。
3. 压测/资源采集：按真实长测要求保存 1s/30s 时间序列（CPU、RSS/private、handles、TCP、DB/WAL bytes、队列 lag/最老 age、busy、错误/重试趋势）、原始 report JSON/日志；2h 结束生成与规范表 6 对照表（login/list/detail/search/filter、队列 100 条含 E2E 排队口径、错误率趋势）。
4. 真实 LLM 边界：仍用 loopback fake LLM（不付费）；若需验证真实供应商超时/熔断，需单独授权、预算上限与 sandbox key，不能混入 2h 压测。

**隔离与停止条件**：只写 `.local/wp10`；拒绝 `E:/newsdocker`、生产 `data/`、生产端口；若发现请求命中非 127.0.0.1、读取了真实 `.env`/密钥、或错误率/内存/WAL 触发 §5 停止条件则立即停并保留现场。若生产配置改为 8 worker，应先获批准再以 8 worker 复测；当前按生产实际 1 worker 出结论，不得用 8 worker 结果签核生产容量。

## 8. 已实现 / 未实现 / 阻塞 / 需授权清单（供 lead 分派与 WP11 验收）

### 8.1 已实现并已复核

| 项 | 证据 |
|---|---|
| 认证硬边界（无效 Bearer 不回落服务 key、X-API-Key 恒定时间比较）、jobs 管理员/服务 key 鉴权、Nginx map 不注入服务 key | `main.py:542-638,709+`；`wp10-review-final.md`；本轮 23 passed |
| 全局 8MiB 请求体（CL/chunked 413）、HTML 控制字符、非 ASCII key、health 缓存 | `main.py:640-684,2346-2388`；`tests/test_wp10_security.py` 23 passed |
| 日志/错误脱敏 `redact_text`/`sanitize_error_summary`；JSON/dict/Digest/Proxy-Authorization canary | `telemetry.py:34-81`；`analysis_contract.py:218-236`；news 6 + insight 23 |
| 保留期：文章级联、analysis_article_inputs/stage runs/results/ingest_events/analysis_runs/operation_logs/sessions/shadow/stage_cache | `db.py:2674-3070`；`prune.py`；`tests/test_wp10_security.py` 保留期测试通过 |
| 跨用户收藏/历史/通知隔离；HTML 清洗与 CSP | 探针结果；`accounts.py`；`html_sanitize.py`；`nginx.conf.template` |
| 备份制品完整性与哈希（当前时点） | `verify_backup.py` 输出；`wp11-release-20261231-144949` |

### 8.2 未实现 / 缺口（建议分派）

| 编号 | 缺口 | 优先级 | 建议 owner/任务 |
|---|---|---|---|
| G1 | 422 校验 details 回显原始输入（含密码 canary） | P0/Must | insight + news API 修复 + 回归（§9 M1） |
| G2 | 保留期缺口：`stage_worker_heartbeats`、`ingest_article_seq_state` 无清理；`user_search_history` 仅写入触发；`extraction_shadow` 仅写触发；无账号删除/导出 | P1/Must | insight 保留期实现 + 策略批准（§9 M2） |
| G3 | crawler `article_outbox`/`crawl_runs`/`crawl_run_sources`/`archive_trash`/配置备份无轮转；与 insight 幂等窗口耦合 | P1 | crawler + insight 联调 + 负责人定窗口（§3） |
| G4 | 供应链：insight 依赖/基础镜像未锁、模型 hash/revision 未强制、四仓库无 SBOM/SCA、Android wrapper/jitpack、Web 无 CI | P0/P1 | 平台/各仓库（§2.3） |
| G5 | 未鉴权 `/health` 暴露详细运行指标；登录响应缺 `no-store`；日志原始 URL/article_id；客户端错误透传内部错误 | P1 | insight/web 安全收敛（§4 P2/P3/P4/P6） |
| G6 | 可信代理 IP/登录限速（Nginx 后全体共享 IP 桶、审计 IP 失真） | P1 | insight 部署/安全修复（§5.4） |
| G7 | 生产等价 2h mixed：1 worker + 真实 bge/rerank + slow-reader/WAL checkpoint 注入 + 原始时序证据 | P0/P1 | WP10/WP11 工具增强后执行（§7） |
| G8 | 当前工作区 v14 迁移/回滚/旧镜像兼容重验；staging 数据与当前表清单对账 | P0（发布前） | WP10/发布负责人（§6） |
| G9 | Nginx 未显式 `client_max_body_size`（默认 1m 与 API 8MiB 不一致，HTML 413） | P2 | web/部署（§5.3） |
| G10 | 批量收藏/幂等键（WP9 设计稿：batch-delete、Idempotency-Key 未实现） | P1 | 按 WP9 实施（跨仓库契约） |

### 8.3 阻塞 / 需授权（本轮未执行）

| 项 | 阻塞原因/需要的授权 |
|---|---|
| 生产备份/恢复/迁移/发布/回滚/重启/配置变更 | 需负责人按全局规则授权；本轮仅只读核对 |
| 真实模型/LLM/embedding 基准或联网下载 | 约束禁止付费/联网；需沙箱 key、预算与受控离线模型包 |
| 真实代理/设备/浏览器渗透与 `nginx -t` | 无 nginx 二进制；设备/浏览器约束；需指定隔离环境 |
| 保留期窗口、日志/审计/Cost 保留、账号注销与用户数据权利 | 需业务/法务/负责人拍板；`RETENTION_DAYS`、`ARCHIVE_TRASH`、`outbox`、`operation_logs`、`user_search_history` 等 |
| 磁盘/资源阈值与告警 | 需运维给出实际磁盘/增长预算后实现（§3.3 为建议值） |
| 规范质量金标准/验收 | WP4/WP11 负责；本轮不涉及（结果报告 R1/R2） |

## 9. Must-fix 清单（代码级，本轮不改代码；供 lead 分派）

### M1（P0，已复现）422 校验错误回显原始输入（密码 canary）
- 位置：`E:/news-insight/app/main.py:2346-2353`（`details: exc.errors()`）；`E:/news-insight/app/wire.py:76-93` 原样保留 `details`；同类 `E:/news/news_api/app.py:258-272`（`jsonable_encoder(exc.errors())`）。
- 复现：`E:/news/.local/wp10/privacy_probe.py`（合成 canary，非真实密码）：`POST /v1/auth/login` 提交超长 `password` → 422 响应体含 canary；`details_types ['string_too_long']`、`details_has_input_field True`。
- 影响：密码/凭据出现在错误响应；违反 WP10“错误消息/隐私不泄漏”。
- 修复建议：validation handler 统一白名单 `loc/type/msg`，剔除 `input/ctx/url`，对敏感字段名（password/token/api_key/secret…）遮蔽；news API 同步；补 canary 回归并断言响应不含 canary。
- 验收：新增测试在 422 响应中不出现 canary；既有 23/6 测试仍通过。

### M2（P1，代码缺口）保留期未覆盖 `stage_worker_heartbeats`、`ingest_article_seq_state`、沉默用户 `user_search_history`
- 位置：`app/db.py:439-459` 两表建表；`db.py:2690-2816,2851-3070` 与 `prune.py:81-103` 均无两表；`accounts.py:389-465` 搜索历史只在 `record_search` 内清理；`extraction_shadow.py:41-80,161-170` 仅写触发。
- 影响：worker/文章水位与查询原文无界增长；沉默用户查询历史超 180 天仍保留；`analysis_article_inputs` 正文快照/用户数据生命周期仍无账号级删除出口。
- 修复建议：把 `stage_worker_heartbeats`（old/stopped）与 `ingest_article_seq_state`（超期且无 outbox 重放窗口依赖）纳入 `_prune_wp3_wp4_data` + dry-run；增加全局 `user_search_history` 180 天清理（或登录/维护任务），并把查询原文纳入隐私策略；评估账号注销/导出接口（需产品/法务）。同时定义 outbox 与 `ingest_events`/seq 的联合保留窗口。
- 验收：隔离库分别插入旧行，dry-run 与真实 prune 计数一致；活跃/在线/最近数据保留；测试覆盖新表与沉默用户场景。

### Must-other（若负责人判定为阻断）
- `/health` 未鉴权详细指标（§4 P2）：若“不得暴露后端/provider 细节”按严格口径执行，应拆公开轻量/鉴权详情；否则记录为已接受风险。
- 可信代理 IP/登录限速（§5.4）：若生产经 Web Nginx 暴露登录，建议作为 P1 修复并做部署验证。

## 10. 未验证项与残余风险

1. 未复审/未重跑四仓库全量门禁（本轮只跑安全/保留相关 114+122+23+6 项）；其他 WP 并行改动后全量结果需在 WP11 重跑。
2. 未做真实外网/DNS rebinding/重定向/Playwright 浏览器/真实 LLM/真实模型加载/真机/AVD 验证；未做真实 `nginx -t` 或容器启动；未向生产发送 HTTP。
3. 未做依赖漏洞库/许可证自动扫描（SCA/SBOM）；模型许可 MIT 依据上轮 fastembed 元数据，未联网复核；未审 Android 第三方依赖许可证与 `base.apk.1` 来源。
4. 未做截图像素级隐私检查（仅文本模式扫描 0 命中）；未审生产日志/宿主磁盘现状（磁盘阈值仅提案）。
5. 未验证生产 `INSIGHT_REQUIRE_AUTH`/`NEWS_REQUIRE_AUTH`/CORS 实际值；未验证生产 `INSIGHT_API_WORKERS=1` 决策；未验证 `E:/newsdocker/v3` 当前容器/DB 最新计数（引用 WP0 16:05–16:12 基线）。
6. 备份只验证完整性与哈希，未做恢复演练；v14 迁移/回滚兼容未覆盖；`.env.bak`/配置备份含敏感信息，需权限与保留策略。
7. 搜索历史/账号数据/GDPR 式删除、日志保留、outbox 与幂等窗口、审计日志期限均待负责人/法务决策；真实压测的 slow-reader/磁盘满/OS kill 尚未执行。
8. 本报告行号基于 17:44–18:00 工作区快照；其他 agent 并行修改文件后须以 `git diff`/当前文件复核再实施。

## 11. 证据索引

- 本报告：`E:/news/docs/implementation-reports/wp10-audit-plan.md`
- 只读脚本/探针数据：`E:/news/.local/wp10/privacy_probe.py`、`verify_backup.py`、`probe_data/`（临时合成 DB，未提交）。
- 前置报告：`wp10-audit.md`、`wp10-fix-report.md`、`wp10-review.md`、`wp10-review-final.md`、`wp11-perf-stability-report.md`、`llm-cost-optimization-result-report-2026-12-31.md` §5.4/§6/§7、`wp0-open-issues-2026-12-31.md`、`system-ux-baseline.md`、`wp9-contract-design.md`。
- 备份制品：`E:/newsdocker/backups/wp11-release-20261231-144949/`（只读哈希/完整性验证；未修改）。
- 代码证据：`E:/news`（`Dockerfile`、`docker/constraints.txt`、`news_crawler.py`、`news_api/app.py`、`news_api/config_store.py`、`news_api/jobs.py`、`outbox.py`、`article_archive.py`、`analysis_contract.py`、`url_extract.py`、`gne/netguard.py`、`html_sanitize.py`、`scripts/wp11_db_bench.py`）、`E:/news-insight`（`Dockerfile`、`pyproject.toml`、`app/main.py`、`app/db.py`、`app/prune.py`、`app/telemetry.py`、`app/accounts.py`、`app/html_sanitize.py`、`app/stage_cache.py`、`app/extraction_shadow.py`、`app/backfill_embeddings.py`、`app/model_runtime.py`、`app/settings.py`、`app/news_client.py`、`tools/wp11_perf_harness.py`、`tools/generate_perf_dataset.py`、`tests/test_wp10_security.py`、`regression/test_wp10_security.py`）、`E:/insight-web`（`Dockerfile`、`package.json`、`package-lock.json`、`deploy/nginx.conf.template`、`docker-compose.yml`、`src/api/http.ts`、`src/views/*`）、`E:/androidapp`（`gradle/libs.versions.toml`、`gradle/wrapper/gradle-wrapper.properties`、`app/build.gradle.kts`、`app/src/main/AndroidManifest.xml`、`app/src/main/res/xml/network_security_config.xml`）。
