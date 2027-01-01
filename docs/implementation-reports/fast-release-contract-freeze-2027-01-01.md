# WP0 合同冻结（2027-01-01，Run fr-20270101-1200）

- 采集时间：2027-01-01 12:04–12:23（Asia/Shanghai，本机时间）。
- 基线 worktree：`E:\news\.agents\worktrees\fast-release-2027-01-01\`；四仓 HEAD：news `0e9bbdcefadce4c94db05785216706cfd99a0cbf`、news-insight `6b0be4a9b7835d399d4f78db8bd9996ddbe00fa3`、insight-web `f751c6d1993da1a023a97a0a0d82842425238aa1`、androidapp `9a22ba92c5468e2d0ada8c46409f5ca26122c0d6`（分支均为 `fast-release/2027-01-01`）。
- 边界声明：未修改任何 tracked 文件；未触碰原工作区业务数据、`E:\newsdocker` 生产目录/容器/DB；未读取 `.env`、`sources.local.json`、token/Cookie、正文或用户数据；未调用真实 LLM/embedding/外部生产服务；未运行 `npm run lint`；未连接 Android 设备。所有生成物仅写入 `E:\news\.local\fast-release-2027-01-01\`。
- 说明：以下行号证据均指上述 worktree 基线 HEAD；快照生成期间已清空大小写代理变量并关闭 Python 字节码写出。

## 1. 规范 PDF 可获取性（结论：本机不可得）

在以下位置做了**有界**搜索（`Get-ChildItem -Force -Recurse -Depth 2 -File -Filter *.pdf`，不递归全盘）：

| 位置 | PDF 数 | 结论 |
|---|---:|---|
| `E:\news`（含 `.local`/`.agents` 隐藏目录） | 0 | 无规范 PDF |
| `E:\news-insight` | 0 | 无规范 PDF |
| `E:\insight-web` | 0 | 无规范 PDF |
| `E:\androidapp` | 0 | 无规范 PDF |
| `C:\Users\<user>\Downloads` | 0 | 无规范 PDF |
| `C:\Users\<user>\Documents` | 0 | 无规范 PDF |
| `C:\Users\<user>\Desktop` | 13 | 全部位于 `Desktop\homework\` 的课程作业文件，未打开、与规范无关，不当作规范 |
| `E:\newsdocker`（根下 2 层） | 0 | 无规范 PDF |

- 结论：**本机在任务限定范围内不可获得《政策情报与项目申报智能助手软件测试技术规范书-20261120》PDF 原文**，本次不能对 PDF 原文逐页复核，只能引用既有 WP0/WP11 复核记录。
- 既有记录出处：`E:\news\docs\implementation-reports\wp11-spec-traceability-2027-01-01.md:4`（PDF 14 页、578,305 bytes、SHA-256 `24ca1b67091f69b45ed2d49a9a899a5ea01266350acc9bb3cb4179909c6078fd`，并标注为历史复核口径）；`E:\news\docs\implementation-reports\wp0-system-ux-spec-matrix-2026-12-31.md:4-5` 记录 2026-12-31 16:07 逐页读取文本层、未做 OCR/图像复核。上述哈希本次**未对原文重新校验**，仅作为既有记录引用。
- 既有派生文本存在：`E:\news\.local\wp0\spec-20261120-text.txt`（20,110 bytes，SHA-256 `5f4adf3abf929329431583af0a5a7feeaff18aedf53db24e3fc232b1e1fe63f6`），是旧提取文本，不是 PDF 原文，本次未据此宣称完成原文复核。
- PDF 缺失阻塞项：`SPEC-07/11/16/21/22/29` 等原文页码/条款只能引用旧矩阵，无法在本轮确认原文口径；合同冻结不把旧报告当原文实测。
- 证据日志：`E:\news\.local\fast-release-2027-01-01\wp0\logs\pdf-search.log`（命令无异常退出；目录枚举命令未单独计时）。

## 2. 合同冻结快照（本地产物，尚未进入 git）

目录：`E:\news\.local\fast-release-2027-01-01\contracts\`。生成命令均先清除代理变量（`HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 及小写），使用合成空站点配置/临时 `DATA_DIR`/临时 SQLite，不启动生产配置，不触碰生产 DB。

| 产物 | 大小 | SHA-256 | 内容摘要 |
|---|---:|---|---|
| `news-openapi.json` | 56,427 | `bcc45d4064ada8d1e1760cf90b0d3f7b2ee561dc5ca303f6cbc620e7cff4314b` | OpenAPI 3.1.0；`news-crawler API` v1.1.2；17 paths / 20 schemas |
| `news-insight-openapi.json` | 288,618 | `a21278a4113586d9c05abdbcf53606f58e869c4dd0bba654f738007db4c0fb1f` | OpenAPI 3.1.0；`news-insight` v0.1.0；50 paths / 18 schemas |
| `news-schema.json` | 66,575 | `217e924ce4242588db6b1195b26fce28f216e6d1043db732498f6f0f6f688ce3` | 新库 `PRAGMA`/`sqlite_master` 全量只读导出；8 表/39 索引/1 触发器 |
| `news-insight-schema.json` | 218,726 | `904a3a198f5fb872e6c9b47660e08ed0a9b93d6e37ff6fe41f5fba39033f88c0` | 新库全量只读导出；39 表/113 索引/0 触发器 |
| `shared-fixtures-sha256.json` | 48,576 | `7457e595372a5e0b29646a47a51662a5281a7eefced4c3e153d60b1509c7a424` | 共享 fixtures/契约目录逐文件 SHA-256 与镜像差异 |
| `manifest.sha256` | — | — | 上述 5 个快照的 SHA-256 清单（不含自身） |

### 2.1 实际命令、耗时与退出码

所有命令的输出/原始日志保存在 `E:\news\.local\fast-release-2027-01-01\wp0\logs\`。

| # | 命令（摘要） | exit | 耗时 | 结果/日志 |
|---:|---|---:|---:|---|
| 1 | 有界 PDF 搜索（PowerShell 枚举上述 8 个位置 + 记录派生文本哈希） | 0 | 未单独计时（本地枚举） | `pdf-search.log`；规范 PDF 0 个 |
| 2 | `E:\news\.venv\Scripts\python.exe wp0\scripts\gen_news_openapi.py <news-wt> contracts\news-openapi.json wp0\tmp\news-openapi` | 0 | 2,144 ms | `news-openapi.log`；17 paths/20 schemas |
| 3 | `E:\news-insight\.venv\Scripts\python.exe wp0\scripts\gen_insight_openapi.py <insight-wt> contracts\news-insight-openapi.json wp0\tmp\insight-openapi` | 0 | 2,503 ms | `news-insight-openapi.log`；50 paths/18 schemas；仅两行缺 `INSIGHT_API_KEY` 警告 |
| 4 | `E:\news\.venv\Scripts\python.exe wp0\scripts\gen_news_schema.py <news-wt> wp0\tmp\news-schema\news.db contracts\news-schema.json` | 0 | 917 ms | `news-schema.log`；`user_version=14`，8 表/39 索引/1 触发器 |
| 5 | `E:\news-insight\.venv\Scripts\python.exe wp0\scripts\gen_insight_schema.py <insight-wt> wp0\tmp\insight-schema\insight.db contracts\news-insight-schema.json` | 0 | 875 ms | `news-insight-schema.log`；`user_version=2`，39 表/113 索引/0 触发器 |
| 6 | `python wp0\scripts\hash_shared_fixtures.py wp0 contracts\shared-fixtures-sha256.json` | 0 | 2,647 ms | `shared-fixtures.log`；见 §3 |
| 7 | `node verify.mjs`（权威 `E:\news\docs\implementation-reports\wp9-contract-v2`） | 0 | 443 ms | `wp9-contract-v2-verify.log`；48 files / 45 JSON / 47 manifest 项；21 errors、3 pagination、6 search、2 batch、11 jobs；`ALL CHECKS PASSED` |
| 8 | `node verify.mjs`（Web 镜像 `E:\insight-web\tests\fixtures\contract-v2`） | **1** | 449 ms | `contract-v2-web-verify.log`；10 个 `sha256 mismatch` |
| 9 | `node verify.mjs`（Android 镜像 `E:\androidapp\app\src\test\resources\contract-v2`） | 0 | 260 ms | `contract-v2-android-verify.log`；`ALL CHECKS PASSED` |
| 10 | `node node_modules/vitest/vitest.mjs run tests/contractV2.spec.ts`（Web worktree） | **1** | 5,229 ms | `web-contractV2-vitest.log`；1 个 suite 失败、0 test（manifest 不一致导致 `EXPECT` 为 null，收集期 TypeError） |
| 11 | `python -m pytest -q -p no:cacheprovider regression/test_wp2_outbox_413.py regression/test_wp2_api.py regression/test_wp3_outbox.py`（news worktree，系统 Python/pytest 9.2.0） | 0 | 27,964 ms（pytest 自报 25.58s） | `news-contract-pytest.log`；**33 passed, 34 subtests passed** |
| 12 | `E:\news-insight\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_wire.py tests/test_wp9_error_envelope.py tests/test_wp9_contract.py tests/test_wp3_ingest.py tests/test_jobs_prune.py tests/test_wp2_readiness.py`（insight worktree） | 0 | 62,664 ms（pytest 自报 58.14s） | `insight-contract-pytest.log`；**86 passed** |
| 13 | `E:\news-insight\.venv\Scripts\python.exe wp0\scripts\probe_insight_job_time.py <insight-wt> wp0\tmp\probe-time` | 0 | 未单独计时（<2s） | `probe-insight-job-time.log`；实测 job `created_at=2027-01-01 04:16:00`（naive UTC 空格格式）；429 信封含顶层+error 对象 |

测试汇总：本次定向 pytest 共 **119 passed / 0 failed**（news 33 + insight 86）；契约校验：权威 v2 与 Android v2 **PASS**，Web v2 **FAIL（10 issues）**；Web `contractV2.spec.ts` **1 suite FAIL、0 tests**。未运行全仓测试、Web 全量 Vitest、Android Gradle/JVM/Espresso（不属于本次合同快照范围）。

## 3. 现有共享 fixtures / 契约文件清单与 SHA-256

完整逐文件清单及哈希见 `contracts/shared-fixtures-sha256.json`，摘要如下：

| 目录 | 文件数 | 关键 SHA-256 / 结果 |
|---|---:|---|
| `E:\news-insight\fixtures` | 10 | `articles.json`（9,520 bytes）`61881426f13ea3f3c359c33e1e65b168551ec6fa0aff2fa207395c8bc5c7c97d`；另有 `eval/` 9 个模板/示例/gold manifest 文件（详见 JSON） |
| `E:\news\docs\implementation-reports\wp9-contract`（v1 权威） | 27 | 26 JSON + README；README SHA-256 `7835f1ee9371e18333aaeed2fcc3fb765beef031a21a8042059bdff8ac535cd9` |
| `E:\news\docs\implementation-reports\wp9-contract-v2`（v2 权威） | 48 | 45 文件为 JSON（44 fixtures + expectations）；`expectations.json` SHA-256 `154deb3b627d4d36e229d08aa7dd31033463605d93662baad4c0ea338cc6293b`；`manifest.sha256` SHA-256 `5ec14584d5baacee8d6f4d58922197c2eeee1eb74628003fd927e03a3963477c`；契约版本 `2026-12-31.2`，`schema_version=2` |
| `E:\insight-web\tests\fixtures` | 78 | `contract/` 27、`contract-v2/` 48、`wp7/` 3；v2 `manifest.sha256` 哈希与权威相同，但 **10 个文件字节不一致** |
| `E:\androidapp\app\src\test\resources` | 76 | `contract/` 28、`contract-v2/` 48；v2 与权威逐字节一致且 `node verify.mjs` PASS；v1 比权威多 1 个 `search-semantic-truncated.json` |
| `E:\androidapp\docs\api\api-contract.md` | 1 | 16,222 bytes；SHA-256 `83169d92a220f57089ad23f4f8fd39ef7cc520f654a16fa1da0d9a9407db3e8d` |

**镜像差异（必须冻结前解决）**：
- Web v2 差异 10 个：`error-422-details.json`、`error-422-fastapi-detail.json`、`expectations.json`、`jobs-succeeded-degraded.json`、`search-hybrid-truncated.json`、`search-keyword-exact.json`、`search-keyword-truncated.json`、`search-semantic-fallback.json`、`search-semantic-truncated.json`、`search-semantic-updating-complement.json`。它们**规范化 JSON 语义相等但字节不同**（Web 更短，疑为重新序列化/压缩格式），导致 Web 镜像相对自己的 `manifest.sha256` 校验失败（`node verify.mjs` exit 1），并进而使 Web `tests/contractV2.spec.ts` 在收集期失败（`EXPECT` 为 null）。
- Web v1 差异 4 个：`error-422-details.json`、`error-422-fastapi-detail.json`、`jobs-succeeded-degraded.json`、`search-keyword-truncated.json`，同样为语义相等、字节不同（无 v1 manifest，故未被 manifest 校验捕获）。
- Android v2 与权威完全一致（0 differing / 0 missing / 0 extra），`verify.mjs` exit 0。
- 权威 v2 README 声明“三处逐字节一致”（`wp9-contract-v2/README.md:490-494`），与当前 Web 镜像实测不符。

## 4. 关键 API 路由与兼容约束

### 4.1 news-crawler（`news-openapi.json`，Base `/v1`，17 paths）

| 方法 | 路径 | 冻结要点 |
|---|---|---|
| GET | `/v1/health` | 免鉴权；返回 `status/api_version/database/articles/time`；DB 异常 503 `{error:{code:"database_unavailable",status:503,message}}` |
| GET | `/v1/articles` | 列表；`status` 白名单 `ok/old/duplicate/no_content/unknown_date/error/all`（默认 `ok`）；`page/page_size(1..100)/source/published_from/to/deadline_from/to/q/order/include_content`；order 白名单 `published_desc/published_asc/updated_desc/deadline_desc/deadline_asc`；meta 为 `{page,page_size,total,total_pages,has_next}`（页码分页，不是 offset/total_scope） |
| GET | `/v1/articles/{article_id}` | 详情，始终含 `content`、`raw_content`、`body_html` |
| GET | `/v1/articles/changes` | 增量游标：`cursor`（outbox `seq`）或 `updated_since` + keyset（`after_updated_at/after_article_id`）二选一；`limit<=500`、`status` 默认 `ok`、`include_content` 默认 false、overlap/created_since/namespace；meta 区分 `cursor_kind`/`next_cursor` 或 `last_key/next_updated_at/next_article_id` |
| GET | `/v1/articles/{article_id}/archives`、`/v1/archives/{archive_id}` | 归档列表/下载；下载带 `X-Archive-SHA256` 与 RFC 5987 `Content-Disposition` |
| GET | `/v1/sources`、`/v1/stats`、`/v1/runs`、`/v1/runs/{run_id}` | 只读聚合/运行账本；不含正文/密钥 |
| GET | `/v1/outbox/summary`、`/v1/outbox/dead`；POST `/v1/outbox/replay` | 状态计数/最老 pending/inflight/dead 分类/最近 readiness gate；dead 列表只返回脱敏可观察字段；replay 默认 `dry_run=true`，`dry_run=false` 受 `NEWS_OUTBOX_REPLAY_API_ENABLED=0` 门控 |
| GET/POST | `/v1/jobs`；GET `/v1/jobs/{job_id}` | 提交返回 202；作业状态仅 `queued/running/succeeded/failed`；单进程执行；同类型+参数未完成作业复用；排队+运行上限 `NEWS_MAX_PENDING_JOBS=50`，超出 429（当前**无** `Retry-After` 头、无 `Idempotency-Key`） |
| GET/POST/PUT/DELETE | `/v1/admin/sites`、`/v1/admin/sites/{name}` | 站点配置 CRUD；写前备份；接口型源仅允许改非接口字段；SSRF 校验 |

**兼容约束（news）**
- 成功不是 v2 信封：列表为 `{data,meta}`，详情/统计/健康为对应对象，`/v1/sources` 为 `{data:[...]}`。冻结时不得把 insight 的 `{code,msg,data,meta}` 强加给旧客户端；新增字段只能 additive。
- 错误体：`{"error":{"code","status","message","details"?}}`；422 校验错误 `code=validation_error` 且带脱敏 `details`（`news_api/app.py:261-308`）。当前错误体**没有** `retryable`、`retry_after_seconds`、`retry_after_at`、顶层 `code/msg/data`（与 insight v2 不同，见风险）。
- 鉴权：`NEWS_API_KEY` 设置后除 `/v1/health` 与文档外要求 `X-API-Key` 或 `Authorization: Bearer`；`NEWS_REQUIRE_AUTH=1` 且未配 key 时业务请求 401 并带 `WWW-Authenticate: Bearer`。
- 文章状态：DB/响应 `status` 取值 `ok/old/duplicate/no_content/unknown_date/error`；`next` 等字段不存在。`deadline` 为项目申报墙钟，`published_from/to` 与 `deadline_from/to` 语义不同（`news_api/app.py:379-413`；`news_api/db.py:119-203`）。
- 时间格式：`published_at` 为带站点偏移的 ISO8601；`published_at_utc` 为 UTC ISO（`Z` 后缀）；`fetched_at/updated_at` 为服务器本地时区 ISO 偏移时间；`deadline` 为 `YYYY-MM-DD HH:MM:SS` 墙钟；`/v1/health.time` 带服务时区偏移（`news_api/timeutil.py:60-86`；`news_api/db.py:142-189`；`news_api/app.py:355-357`）。
- 分页：news 继续使用 `page/page_size/total/total_pages/has_next`；不要改造成 offset/total_scope，除非新加字段并保留旧字段。

### 4.2 news-insight（`news-insight-openapi.json`，Base `/v1`，50 paths）

**核心路由分组（OpenAPI 全量 50 条路径）**
- 认证/个人：`POST /v1/auth/login`、`GET /v1/auth/me`、`POST /v1/auth/logout`、`POST /v1/auth/password`（冻结 OpenAPI 路径）、`GET/PATCH /v1/me/profile`、`GET/POST/DELETE /v1/me/favorites`、`POST /v1/me/favorites/batch-delete`、`GET/POST/DELETE /v1/me/history`、`GET/POST/DELETE /v1/me/search-history` 及 `/{history_id}/click`、`GET/PUT /v1/me/preferences`。
- 文章/检索：`GET /v1/articles`、`GET /v1/articles/{article_id}`、`GET/POST /v1/articles/{article_id}/checklist`、`GET /v1/search`、`GET /v1/categories(/stats)`、`GET /v1/industries`、`GET /v1/tags(/stats)`、`GET /v1/sources`、`GET /v1/extractions`、`GET /v1/schemas`、`GET /v1/recommendations`、`GET /v1/todos`。
- 作业/分析：`POST /v1/analyze`、`POST/GET /v1/jobs`、`GET /v1/jobs/{job_id}`、`GET /v1/jobs/{job_id}/stages`、`POST /v1/jobs/{job_id}/resume`、`GET /v1/runs`。
- 入站/健康：`POST /v1/ingest/articles`、`GET /v1/ingest/capabilities`、`GET /v1/ingest/readiness`、`GET /health`、`GET /v1/health/details`、`GET /v1/stats/llm`、`GET /v1/stats/embeddings`。
- 管理：`GET/POST/PATCH /v1/admin/users...`、`GET/POST/PATCH/DELETE /v1/admin/sites...`、`GET /v1/admin/stats`、`GET /v1/admin/operation-logs`；通知 `GET /v1/notifications`、`POST /v1/notifications/read-all`、`POST /v1/notifications/{notification_id}/read`。

**成功/错误信封**
- 成功：`{"code":0,"msg":"ok","data":...,"meta":...}`（`meta` 可选）；`/v1/*` 由最外层 `wire.install` 包装，`/health`、`/docs`、`/redoc`、`/openapi.json` 不包装（`app/wire.py:1-20, 445-530`）。
- 错误：HTTP >= 400 保留顶层 `{code:<五位业务码>, msg, data:null, details?}`，并追加 `error:{code:<machine snake_case>, status, message, details?, retryable, retry_after_seconds?, retry_after_at?}`；`Retry-After` 头与 body 等待秒数同源；客户端消息优先级：顶层 `msg` > `error.message` > 旧 FastAPI `detail` > 状态兜底；旧三种形状必须继续可解析（`app/wire.py:202-330`；`tests/test_wp9_error_envelope.py`）。
- 业务码：40101、40301、40401/40402/40403、40901-40904、41301、42201/42202/42203、42301、42901、50001/50201/50301；`error.code` 例如 `too_many_jobs`、`job_not_found`、`idempotency_key_conflict`、`batch_too_large`、`payload_too_large`、`db_busy`、`db_readonly`、`llm_paused`。

**分页契约**
- 统一 `meta` 形状：`{total, count, limit, offset, has_more, total_scope: exact|lower_bound, as_of?}`（`app/main.py:488-518`）；articles/favorites/history/search-history/notifications/admin users/admin logs/jobs 等列表为 exact；搜索在 `truncated=true` 时 `total_scope=lower_bound` 且 `has_more=true`，`data.count` 为分组 items 实际渲染总数（`app/main.py:2460-2480`）。
- 旧兼容计数键继续保留（`include_legacy_count_key`，`app/main.py:511-513`）；旧搜索 `candidate` 仅作兼容别名，不应用新响应输出。fixture exact/lower_bound 断言见 `wp9-contract-v2/expectations.json`。

**时间与时区**
- `as_of`/`retry_after_at`/WP4 新字段使用 RFC3339 UTC 带毫秒 `Z`（`app/analysis_contract.py:38-57`；`app/db.py:1011-1013`）。
- 通知/会话等旧接口使用 `YYYY-MM-DDTHH:MM:SSZ` 秒级 UTC（`app/db.py:1006-1008`）；文章 `published_at`/`published_at_utc`/`analyzed_at` 保留数据库墙钟字符串（fixture 例：`2026-11-13 09:00:00` / `2026-11-13 01:00:00`）；**注意**：分析作业 `created_at/started_at/finished_at` 当前用 `_now()` 生成 naive UTC 空格格式 `YYYY-MM-DD HH:MM:SS`（`app/db.py:1002-1003, 1700-1703, 1738-1743`），与 v2 fixture 的 RFC3339 毫秒 `Z` 不一致（见 §6 风险）。
- 日期过滤语义：news `published_from/to` 按真实时刻 UTC（`publish_time_utc` 优先，旧行回退墙钟）；insight 列表/搜索按 `published_at` 墙钟日期字符串做边界，排序按 `published_at_utc`；不得在优化中改变排序 tie-break（`article_id` 兜底，见 `app/db.py:2352-2364, 2385`）。

**Job 状态 / recovery**
- 持久 `status` 白名单 `queued/running/succeeded/failed/cancelled`（`app/db.py:1958`）；历史旧客户端只依赖四态；`partial`/`degraded` 是布尔标志，不写入旧 status（`app/db.py:1815-1818, 1926-1927`）。
- `paused` 由 `status=queued` + `error_category`（`budget/circuit_open/kill_switch`）或 `recovery.paused` 派生；`job_recovery_view` 输出 `state/paused/reason_code/reason/retry_after/retry_after_seconds/next_action/resume_available/auto_resume*`（`app/jobs.py:676-745`；`app/main.py:296-303`）。
- 客户端 `deriveJobViewState` 冻结优先级：cancelled → failed → partial → degraded → succeeded → paused → queued → running → unknown；Web 与 Android 同逻辑（`insight-web/src/api/jobs.ts:218-239`；`androidapp/.../JobModels.kt:140-171`）；停止轮询/离开页面不得生成 cancelled。

**Outbox / ingest seq 与 413**
- 事件信封：`{"schema_version":1,"events":[...]}`（`news/analysis_contract.py:19-29, 79-89`）；单事件 `event_id` 必填、`namespace` 默认 `news`；`payload_version=1` 兼容旧接收端，`payload_version=2` 必须带正整数 `outbox_seq`（可带 `seq` 别名但两者必须相等；bool/越界拒绝），接收端把它持久化为 `source_seq` 并做水位/冲突判断（`news-insight/app/ingest.py:334-417, 606-647`）。
- news 投递：`OUTBOX_EVENT_SCHEMA=auto` 先探测 `GET /v1/ingest/capabilities` 协商 v1/v2；探测失败/畸形 200 为 fail-closed；只有明确 404/405 或 200 无 ingest 字段才按 v1（`news/outbox.py:677-794`）。`max_batch_bytes=6,291,456`、`max_event_bytes=6,291,456`、接收端上限 `8,388,608`（`news/analysis_contract.py:27-29`；`news/outbox.py:136-220`）；按真实 UTF-8 编码字节贪心分批（`outbox.py:1140-1157`）；本地超单事件上限直接 permanent dead `event_too_large`（`outbox.py:1374-1413`）；收到 413 二分拆分，单个事件仍 413 则 dead permanent `event_too_large` 并记录 `payload_bytes/http_status=413`（`outbox.py:1160-1202`）。
- 重试：`OUTBOX_MAX_ATTEMPTS=8`、退避 base 30s/max 3600s、jitter 0.2、总超时 10s；408/425/429 重试并优先遵守 `Retry-After`；5xx/网络退避；不可重试 4xx 记 dead/fixable 或 permanent（`outbox.py:118-132, 801-1095, 1244-1271`）。
- 接收端 413：`INSIGHT_MAX_BODY_BYTES=8,388,608`，Content-Length 与流式字节双检查，超限 413 `payload_too_large`/retryable=false（`app/main.py:2036-2075`；`app/ingest.py:45-54`）；`STAGE_QUEUE_MODE=worker` 时 worker 不健康则 ingest 返回 503 `service_unavailable`/retryable=true/Retry-After=2。
- 事件幂等/顺序：`event_id` 主键幂等；v2 同 `event_id` 的 `outbox_seq`/payload 不一致 → `conflict`；同 `(namespace, article_id)` 的 seq 水位冲突有 `superseded_by_higher_outbox_seq`、`outbox_seq_content_conflict` 等状态；重放由 `event_id`/`outbox_seq` 与 `ingest_article_seq_state` 共同约束（`app/ingest.py:330-475, 626-647, 1089-1110, 1564-1860`）。

**搜索契约字段**
- `GET /v1/search` 响应 data 保留旧字段并冻结 additive：`total_scope/has_more/semantic_status(ok|fallback|not_requested)/fallback_reason/fallback_message/embedding_coverage{semantic model,total,covered,missing,coverage,retryable,index_state,runtime_available}/semantic_candidates_truncated/semantic.*/groups[].items[].retrieval`（`app/main.py:2397-2480`；`app/search_semantic.py`；契约 fixture 6 个搜索场景）。
- 关键词候选上限 `_CANDIDATE_LIMIT=2000`；语义候选每类 top-K = `min(per_category, rerank_max_per_category)`（`app/db.py`/`app/search_semantic.py:531`）；`rerank_enabled` 默认 True（`app/settings.py:452-457`）；`RERANK_ENABLED` 可关；搜索回退为可用结果不得抛 500（`app/main.py:2381-2441`）。

**幂等键、批删、历史单写**
- `Idempotency-Key` 作用域 `(actor, method, route template, key)`；TTL `IDEMPOTENCY_TTL_SECONDS=86400`；同 key 同 body 重放原响应 + `Idempotent-Replayed: true`，不同 body 409 `idempotency_key_conflict`；覆盖 jobs、batch-delete、checklist force、admin create/reset、change-password（`app/idempotency.py`；`app/main.py:1157-1208, 1305-1364, 1596-1648, 1697-1737, 2906-2931`）。
- `POST /v1/me/favorites/batch-delete`：1–100，按首次出现去重；单事务整批成功/回滚；结果每项 `status/removed/removed_count/code/retryable`；顶层计数恒等式 + `favorite_total` + `idempotent_replay`；503 整批回滚无部分 results（`app/batch_api.py`；`app/main.py:1303-1364`；fixture `batch-delete-*`）。
- 历史写入唯一正常 owner：`GET /v1/articles/{article_id}` 成功后自动记历史（可传 `record_history=false`）；`POST /v1/me/history` 仅兼容/显式回补；Android 不再多发 POST（`app/main.py:2496-2545`；`wp9-contract-v2/README.md:363-372`）。

### 4.3 Web / Android 客户端语义基线
- **Web**：`classifyRecovery` 输出 `reauth/permission/not_found/conflict/validation/retry_wait/retry_later/none`（`insight-web/src/api/http.ts:52-105`）；`deriveJobViewState` 同 Android（`jobs.ts:218-239`）；`total_scope` 规范化消费；`Idempotency-Key` 用于批删/作业（`account.ts:290-319`、`jobs.ts:407`）；`npm run lint` 未执行。**实测失败**：Web `contractV2.spec.ts` 因镜像 manifest 不一致在收集期失败（exit 1，0 tests，日志 `web-contractV2-vitest.log`），必须先同步镜像。
- **Android**：`ApiEnvelope`、`ApiException`、`recoveryClassOf`/`classifyRecovery`（`data/model/Envelope.kt:12-98`）；`parseApiError` 解析顶层/嵌套 error、Retry-After/retry_after_at、消息优先级（`data/remote/ApiCall.kt:219-281`）；`deriveJobViewState`（`data/model/JobModels.kt:140-171`）；`ContractV2Test.kt` 先校验 manifest 字节级一致（`app/src/test/java/com/xmsb/app/ContractV2Test.kt:61-117`）；Android mirror `node verify.mjs` PASS。Android Gradle/JVM 测试本轮未执行，不能用镜像通过替代测试执行。

## 5. DB schema 与 migration 版本基线

### 5.1 news
- 新库实测：`user_version=14`、`SCHEMA_VERSION=14`（`news_crawler.py:72`）、`journal_mode=wal`、`encoding=UTF-8`、`page_size=4096`、`foreign_keys=0`；**8 表 / 39 索引（含 autoindex）/ 1 触发器**。
- 表与列数：`articles`(29)、`article_outbox`(31)、`article_archives`(10)、`crawl_jobs`(9)、`crawl_runs`(25)、`crawl_run_sources`(14)、`crawl_source_state`(7)、`scheduler_state`(11)；触发器 `trg_articles_content_hash_sync`（`articles`）。
- 关键列：`articles.article_id` 稳定 ID、`content_hash`、`analysis_hash/analysis_hash_version/last_run_id`、`publish_time`/`publish_time_utc`、`deadline`；`article_outbox.seq` 主键（增量游标）、`event_id` 唯一、`payload_version`、`status`（pending/inflight/delivered/dead/superseded）、v14 新增 `first_attempt_at/last_error_kind/last_http_status/payload_bytes/dead_at/replay_count/last_replay_at`、`trace_id` 不在 outbox 表（事件 payload 里当前恒 null）；`scheduler_state.outbox_route_active/last_outbox_readiness_json/last_outbox_gate_at`。
- 迁移：`init_db()` 按 `PRAGMA user_version` 在 `BEGIN IMMEDIATE` 内 additive `ALTER TABLE` + 索引/触发器补齐；正文/全文 schema 版本必须升 `SCHEMA_VERSION`；不得 destructive downgrade（`news_crawler.py:1440` 起；`AGENTS.md:505-511`）。完整列/索引见 `contracts/news-schema.json`。

### 5.2 news-insight
- 新库实测：`user_version=2`（无 `SCHEMA_VERSION` 常量）、`journal_mode=wal`、`encoding=UTF-8`、`page_size=4096`、`foreign_keys=0`；**39 表 / 113 索引 / 0 触发器**。
- 关键表/列数：`analyzed_articles`(38)、`analysis_jobs`(17)、`analysis_runs`(22)、`analysis_stage_runs`(40，含 `stage_key`、`stage_input_hash`、`stage_version`、`attempt/retry_count/provider_attempts/budget_deferrals/lease_owner/lease_until/lease_epoch/epoch 相关字段`、`trace_id`、`engine/model/prompt_version/rule_version/confidence/degraded/fallback_reason`)、`analysis_stage_results`(5)、`analysis_article_inputs`(17)、`ingest_events`(15)、`ingest_article_seq_state`(7)、`article_outbox` 对应的接收状态、`article_embeddings`(9)、`stage_cache`(26)、`stage_cache_articles`(5)、`stage_cache_events`(13)、`query_embedding_cache`(15)、`idempotency_keys`(10)、`llm_attempts`(26)、`llm_stage_events`(18)、`llm_budget_reservations`(17)、`llm_circuit_breakers`(5)、`llm_circuit_outcomes`(4)、`analysis_shadow_results`(21)、`near_duplicate_hints`(11)、`users`(15)、`sessions`(5)、`favorites`(3)、`browse_history`(3)、`operation_logs`(8) 等。
- 迁移：无版本号，`init_db` 顺序为 `executescript(SCHEMA_SQL)` → `_migrate_columns()`（`_ADDED_COLUMNS` 幂等补列）→ `executescript(_POST_MIGRATION_SQL)`（依赖新列的索引）→ commit；只读库缺表/列/必需索引启动即 `RuntimeError`；新增列必须同时修改 `SCHEMA_SQL` 与 `_ADDED_COLUMNS`（`news-insight/app/db.py:1041-1290`；`AGENTS.md` §7.1/§7.2）。
- 风险：`user_version=2` 不能区分 WP4/WP7/WP10 additive 表/列之外的未来结构变化，合同冻结必须依赖 `contracts/news-insight-schema.json` 的列/索引基线哈希并在 CI/迁移测试校验。

## 6. Feature flag 默认值清单（只列名称/默认值/模式；不打印 secret 值）

> 说明：下表来自源码 `Settings` 与 compose/.env.example 模板；**未读取生产 `.env` 或生产进程环境**。v14 历史报告（`wp11-spec-traceability-2027-01-01.md:62-66`）声称生产 `OUTBOX_DRAIN_ENABLED` 关闭、`STAGE_QUEUE_MODE=off`、`STAGE_CACHE_ENABLED=1`、`QUERY_EMBED_CACHE_ENABLED=1`、`LLM_KILL_SWITCH=0`，该等生产事实本轮**未复核**。含 key/password/token/hash_key 的变量只列名称，值不输出。

### 6.1 news（`news_api/settings.py:28-73`、`outbox.py:136-220`、`docker-compose.yml:19-120`）

| 变量 | 默认/模式 | 说明 |
|---|---|---|
| `NEWS_DB` / `DB_PATH` | news.db /（compose `/app/data/news.db`） | DB 路径 |
| `NEWS_CONFIG` | sources.json / compose `/app/sources.local.json` | 配置路径 |
| `NEWS_API_KEY` | 空（无鉴权） | 入站 API key；不输出值 |
| `NEWS_REQUIRE_AUTH` | 空/false（compose 空） | 强制鉴权 |
| `NEWS_JOB_WORKERS` | 1 | 异步作业并发 |
| `NEWS_TIMEZONE` | Asia/Shanghai | 默认时区 |
| `NEWS_CORS_ORIGINS` | 空 | CORS |
| `NEWS_ALLOW_PRIVATE_URLS` | 空/false | SSRF 放开开关 |
| `NEWS_EXTRACT_ALLOW_BROWSER` | 空/false | extract 浏览器回退 |
| `NEWS_MAX_PENDING_JOBS` | 50 | 排队+运行上限（429） |
| `CRAWL_LOCK_FILE` | `<DB目录>/.crawl.lock`（compose `/app/data/.crawl.lock`） | 抓取锁 |
| `NEWS_OUTBOX_REPLAY_API_ENABLED` | 0/false | outbox dead 重放执行门控 |
| `NEWS_NAMESPACE` | news | outbox/ingest 命名空间 |
| `NEWS_INSECURE_SSL` | 空/false | 证书校验降级 |
| `NEWS_BACKUP_DIR` | compose `/app/backups` | 配置备份目录 |
| `OUTBOX_DRAIN_ENABLED` | 空/关闭（compose） | scheduler drain 总开关 |
| `OUTBOX_EVENT_SCHEMA` | auto（v1/v2/v1 回退） | 出站事件 schema 协商 |
| `OUTBOX_DRAIN_BATCH_SIZE` | 20 | 单批事件数上限 100 |
| `OUTBOX_MAX_BATCH_BYTES` | 6291456 | 批次硬上限（<=8388608） |
| `OUTBOX_MAX_EVENT_BYTES` | 6291456 | 单事件硬上限 |
| `OUTBOX_MAX_ATTEMPTS` | 8 | 重试上限 |
| `OUTBOX_LEASE_SECONDS` | 60 | inflight 租约 |
| `OUTBOX_BACKOFF_BASE_SECONDS` / `MAX` | 30 / 3600 | 指数退避 |
| `OUTBOX_JITTER_RATIO` | 0.2 | 抖动 |
| `OUTBOX_TIMEOUT_SECONDS` | 10 | HTTP 总超时 |
| `OUTBOX_INGEST_PATH` | /v1/ingest/articles | 入站路径 |
| `OUTBOX_CAPABILITIES_PATH` | /v1/ingest/capabilities | schema 协商路径 |
| `OUTBOX_SCHEMA_NEGOTIATION_TTL_SECONDS` | 300 | schema 缓存 |
| `OUTBOX_DRAIN_READINESS_GATE` | 1 | readiness 门禁 |
| `OUTBOX_READINESS_PATH` / `TIMEOUT_SECONDS` | /v1/ingest/readiness / 5 | readiness 探测 |
| `OUTBOX_READINESS_REQUIRE_SCHEMA_V2` | 1 | readiness 要求 v2 |
| `OUTBOX_READINESS_MAX_PENDING_AGE_SECONDS` / `MAX_PENDING_COUNT` | 1800 / 1000 | pending 阈值 |
| `OUTBOX_READINESS_DEAD_WINDOW_SECONDS` / `MAX_RECENT_DEAD` | 3600 / 0 | dead 阈值 |
| `CRAWL_SOURCE_BACKOFF_BASE_SECONDS` / `MAX` | 30 / 3600 | 来源退避 |
| `CRAWL_SOURCE_MIN_INTERVAL_SECONDS` / `LEASE_SECONDS` | 0 / 300 | 来源限速/租约 |
| `SCHEDULE_TIMES` / `SCHEDULE_TIMEZONE` / `CRAWL_DAYS` | 09:00,15:00 / Asia/Shanghai / 3 | 调度 |
| `NEWS_API_BIND` / `NEWS_API_PORT` | 127.0.0.1 / 8000 | 宿主机监听 |

**与计划 WP9 旗标名称差异**：计划要求 `OUTBOX_SEQ_V2`，当前源码未定义该变量（对应行为由 `OUTBOX_EVENT_SCHEMA=auto|v1|v2` 承担）；`EVENT_SCHEMA_VERSION=1` 只是信封 schema 版本，无 per-event `event_schema_version`；`OUTBOX_DRAIN_ENABLED` 默认关闭。

### 6.2 news-insight（`app/settings.py:238-802`、`docker-compose.yml:19-170`、`.env.example`）

| 变量 | 默认/模式 | 说明 |
|---|---|---|
| `NEWS_BASE_URL` / `NEWS_SOURCE_MODE` / `NEWS_PAGE_SIZE` / `NEWS_TIMEOUT` | host.docker.internal:8000 / auto / 20 / 15 | 上游 |
| `NEWS_API_KEY` | 空（出站） | 上游凭证，不输出值 |
| `NEWS_DETAIL_CONCURRENCY` / `NEWS_SOURCE_MAX_CONCURRENCY` | 16 / 2 | 抓取并发 |
| `LLM_BASE_URL` / `LLM_MODEL` / `LLM_TIMEOUT` / `LLM_TEMPERATURE` | api.deepseek.com / deepseek-chat / 60 / 0 | LLM 配置 |
| `LLM_API_KEY` | 空（未配即不可用/规则降级） | 不输出值 |
| `LLM_MAX_CONCURRENCY` / `LLM_MODEL_MAX_CONCURRENCY` | 100 / 0 | 并发 |
| `LLM_KILL_SWITCH` | 0/false | 全局 kill switch |
| `LLM_PRICING_FILE` / `LLM_PRICE_*` / `LLM_BUDGET_*` | 空/0；`LLM_PRICE_CURRENCY=USD` | 价格与预算（全 0 = 关闭阈值）；`LLM_BUDGET_RESERVATION_TTL_SECONDS=300`、`CONCURRENCY_LEASE_SECONDS=300` |
| `LLM_CIRCUIT_BREAKER_ENABLED` / `MIN_REQUESTS` / `ERROR_RATE` / `WINDOW` / `COOLDOWN` / `PROBE_TTL` | 1 / 5 / 0.6 / 60 / 30 / 0（自动） | 熔断 |
| `STAGE_QUEUE_MODE` | off（`off\|enqueue_only\|worker`） | 持久阶段队列总开关 |
| `STAGE_LEASE_SECONDS` / `HEARTBEAT_SECONDS` / `REAPER_INTERVAL_SECONDS` | 60 / 20 / 30 | lease 参数 |
| `STAGE_CLAIM_BATCH` / `CLAIM_BUSY_TIMEOUT_MS` / `CLAIM_MAX_BUSY_RETRIES` | 4 / 3000 / 10 | claim |
| `STAGE_HEARTBEAT_BUSY_TIMEOUT_MS` / `PERSIST_BUSY_TIMEOUT_MS` / `PERSIST_MAX_RETRIES` | 1000 / 5000 / 5 | 忙重试 |
| `STAGE_MAX_ATTEMPTS` / `RETRY_BASE` / `RETRY_MAX` / `RETRY_JITTER` / `RETRY_AFTER_MAX` | 3 / 2.0 / 300 / 0.2 / 600 | 重试退避 |
| `STAGE_BUDGET_DEFER_BASE_SECONDS` / `MAX` / `MAX_DEFERRALS` | 30 / 900 / 0（不封顶） | 预算/熔断延迟 |
| `STAGE_SHUTDOWN_GRACE_SECONDS` / `WORKER_POLL_SECONDS` / `WORKER_CONCURRENCY` | 20 / 2.0 / 1 | worker |
| `STAGE_RESULT_MAX_BYTES` / `STAGE_QUEUE_STATS_ENABLED` | 65536 / 1 | 阶段结果/统计 |
| `STAGE_WORKER_STALE_SECONDS` / `WORKER_REAPER_STALE_SECONDS` / `WORKER_HEARTBEAT_RETENTION_DAYS` | 60 / 120 / 7 | worker 健康 |
| `INSIGHT_MAX_BODY_BYTES` | 8388608 | 请求体上限 |
| `READINESS_*`（QUEUE_MAX_OLDEST/STALL/PROJECTION_STALL/FAILED_STAGES_WINDOW/MAX_FAILED_STAGES/MAX_ACTIVE_LEGACY_JOBS） | 300 / 120 / 180 / 300 / 10 / 0 | ingest readiness |
| `STAGE_CACHE_ENABLED` / `TTL_SECONDS` / `MAX_ENTRIES` / `MAX_BYTES` / `STATS_ENABLED` / `EVENT_RETENTION_DAYS` / `PRUNE_INTERVAL_SECONDS` | 1 / 604800 / 10000 / 67108864 / 1 / 30 / 60 | WP7 持久阶段缓存 |
| `QUERY_EMBED_CACHE_ENABLED` / `TTL_SECONDS` / `MAX_ENTRIES` / `SHARED_ENABLED` / `HASH_KEY` / `PREPROCESS_VERSION` | 1 / 300 / 256 / 1 / 空（不输出值） / wp7-query-v1 | 查询向量缓存 |
| `EMBEDDING_PREPROCESS_VERSION` / `EMBEDDING_TAIL_LIMIT` / `RETRY_MAX_ATTEMPTS` / `BASE` / `MAX` | article-embed-v1 / 64 / 3 / 300 / 3600 | embedding 版本/补偿 |
| `JOB_AUTO_RECOVERY_ENABLED` / `INTERVAL_SECONDS` / `MAX_ATTEMPTS` | 0 / 15 / 3 | 暂停作业自动恢复默认关 |
| `STAGE_INPUT_BUDGET_MODE` / `STAGE_INPUT_NORMALIZE_MODE` | legacy / off | 输入预算/规范化；`STAGE_BUDGET_{TAG,RELEVANCE,EXTRACT,VALUE,EMBEDDING}_{CHARS,TOKENS}` 全 0（继承） |
| `NEAR_DUPLICATE_HINTS_ENABLED` / `SIMHASH_THRESHOLD` | 1 / 8 | 仅指标 |
| `CLASSIFY_ENGINE_MODE` / `RELEVANCE_ENGINE_MODE` / `TAGS_ENGINE_MODE` / `VALUE_ENGINE_MODE` | legacy（`legacy\|shadow\|rules`） | WP6 阶段路由 |
| `EXTRACTION_ENGINE_MODE` / `VALUE_SCORE_ACTIVE` | legacy / legacy | 抽取路由/价值分版本 |
| `STAGE_ENGINE_CANARY_SOURCES/PERCENT` 及各阶段 `*_CANARY_SOURCES/PERCENT` | 空 / 空（空 percent 语义为 100%） | canary，仅在非 legacy 生效 |
| `EXTRACTION_SHADOW_RETENTION_DAYS` / `ANALYSIS_SHADOW_RETENTION_DAYS` / `ANALYSIS_SHADOW_REF_KEY` | 7 / 7 / 空（不输出值） | shadow |
| `SEARCH_MODE` / `EMBEDDING_BACKEND` / `LOCAL_EMBED_MODEL` / `LOCAL_RERANK_MODEL` | semantic / local / BAAI/bge-small-zh-v1.5 / BAAI/bge-reranker-base | 仅 settings.py；**未在 compose/.env.example 暴露** |
| `RERANK_ENABLED` / `RERANK_MAX_PER_CATEGORY` / `RERANK_MIN_SCORE` / `RERANK_DOC_CHARS` / `HYBRID_KEYWORD_TOP` | 1 / 3 / 0.2 / 300 / 10 | `RERANK_ENABLED` 仅 settings.py，**未在 compose/.env.example 暴露** |
| `LOCAL_MODEL_CACHE` / `LOCAL_MODEL_THREADS` / `EMBEDDING_DIM` / `EMBED_MAX_CHARS` | /app/models / 4 / 512 / 500 | 本地模型 |
| `MAX_TAGS_PER_ARTICLE` / `TAG_BODY_CHARS` / `EXTRACT_BODY_CHARS` / `RELEVANCE_BODY_CHARS` / `VALUE_BODY_CHARS` | 5 / 1200 / 6000 / 4000 / 4000 | 截断 |
| `ANALYZE_CONCURRENCY` / `ANALYZE_WRITE_BATCH` / `ANALYZE_MAX_PENDING_JOBS` | 100 / 50 / 50 | 分析批 |
| `IDEMPOTENCY_TTL_SECONDS` | 86400 | 幂等键 TTL |
| `RETENTION_DAYS` / `INGEST_SEQ_STATE_RETENTION_DAYS` / `USER_SEARCH_HISTORY_RETENTION_DAYS` | 90 / 180 / 180 | 保留期 |
| `INSIGHT_API_KEY` / `INSIGHT_REQUIRE_AUTH` / `INSIGHT_TRUSTED_PROXY_IPS` / `INSIGHT_ADMIN_USERNAME` / `INSIGHT_ADMIN_PASSWORD` / `INSIGHT_SESSION_TTL_DAYS` | 空 / 0 / 空 / admin / 空（不输出值） / 7 | 入站认证/账号 |
| `INSIGHT_API_WORKERS` / `INSIGHT_BIND` / `INSIGHT_PORT` / `DATA_DIR` / `INSIGHT_DATA_DIR` | 8（compose；直接 docker run 1）/ 127.0.0.1 / 8020 / `/app/data`（compose）/ `insight_data` 卷 | 部署 |
| `FIXTURES_DIR` / `VOCAB_DIR` | 仓库 `fixtures` / `app/vocab` | 演示/词表 |

**与计划 WP9 旗标名称差异**：计划要求 `LLM_ROUTE_<stage>`，当前实现是 `{CLASSIFY,RELEVANCE,TAGS,VALUE}_ENGINE_MODE` + `EXTRACTION_ENGINE_MODE` + `VALUE_SCORE_ACTIVE`；计划 `QUERY_EMBED_CACHE` 实际为 `QUERY_EMBED_CACHE_ENABLED`（另有 `QUERY_EMBED_CACHE_SHARED_ENABLED`）；`RERANK_ENABLED` 名称存在但未被 compose/.env.example 透传；`STAGE_QUEUE_MODE` 名称存在且默认 `off`。

## 7. 与目标工作包逐项差距（已实现/部分/缺失，file:line 证据）

> 角色 A 基线范围为合同/规范/快照/兼容性；未实施任何修复。以下为“当前基线已具备/尚缺”的对照，不把历史报告当实测。

| 工作包 / 目标项 | 状态 | 当前基线证据 | 差距 / 最小后续动作 |
|---|---|---|---|
| WP0 规范 PDF 原文复核 | **缺失（阻塞）** | 本机有界搜索 0 命中（`pdf-search.log`）；仅旧 WP11/WP0 哈希记录 | 需补 PDF 或由负责人确认仅引用旧矩阵；不得把派生文本当原文 |
| WP0 OpenAPI/DB/共享 fixture 快照 | **已实现（本地）** | `contracts/*.json`、`manifest.sha256`；生成命令见 §2 | 进入 tracked 合同目录并提交 contract freeze commit/ADR；CI 纳入 hash 校验 |
| WP0 Web/Android 共享 fixture 一致性 | **部分/失败** | 权威 v2 PASS、Android v2 PASS；Web v2 verify exit 1（10 mismatch）且 `contractV2.spec.ts` exit 1 | 同步 Web 镜像 10 个文件字节（保留权威格式），重跑 verify/Vitest；同步 v1 4 个差异 |
| WP1 outbox 稳定 seq / v2 协商 | **部分已实现** | `news/analysis_contract.py:21-29,79-89`（schema_version=1、v1/v2）；`news/outbox.py:365-373,768-794`（v2 加 outbox_seq、capabilities 协商）；接收端 `news-insight/app/ingest.py:334-417` 校验 outbox_seq/alias | 计划要求的 `OUTBOX_SEQ_V2` 旗标未定义（现为 `OUTBOX_EVENT_SCHEMA=auto`）；per-event `event_schema_version` 缺失；`trace_id` 在 `outbox.py:444,606` 恒 null（接收端支持 `ingest.py:377,471`） |
| WP1 字节分批 / 413 拆分 / 单事件永久 | **已实现（基线先有）** | `news/outbox.py:1140-1157` 按真实 UTF-8 字节；`:1160-1202` 413 二分；`:1173-1187,1400-1412` 单事件 dead `event_too_large`；`:1374-1413` 本地超限 | 需 WP1 characterization 锁定；注意 413 重试/校验测试已存在（本报告 `test_wp2_outbox_413.py` 通过） |
| WP1 退避/Retry-After/总超时 | **已实现（基线先有）** | `outbox.py:118-132,136-220,994-1015,1081-1085`；`analysis_contract.py:27-29` | 仍需验证与本次改动的兼容；保持默认 `OUTBOX_DRAIN_ENABLED` 关闭 |
| WP1 可读 reconciliation 命令 | **缺失** | `news` 源码无 reconcile 实现（仅 `outbox_summary`/`list_dead_events`/`plan_replay_dead` 等，outbox.py:1452-1760）；insight 有 `app/reconcile.py` | news WP1 需新增只读 reconcile，默认 dry-run、脱敏输出 |
| WP2 durable stage queue / lease / fencing | **部分（默认关闭）** | `STAGE_QUEUE_MODE=off`（`news-insight/app/settings.py:492-497`、compose:71）；表字段已含 lease/epoch/attempt/retry 等（`contracts/news-insight-schema.json` 的 `analysis_stage_runs` 40 列、`analysis_runs` 22 列）；worker 模块存在；`analysis_jobs` 状态 `db.py:1958`；`job_recovery_view` `jobs.py:676-745` | WP2 实施时以冻结 schema/字段为准；需补/验证 epoch fencing、双 worker 竞争、reaper、恢复；不得默认开启 |
| WP3 LLM 成本治理/路由/缓存 | **部分** | 预算/熔断/遥测/路由/cache 代码与表已存在（`settings.py:249-296,343-401,474-487`；schema 中 `llm_attempts`/`llm_stage_events`/`llm_budget_reservations`/`llm_circuit_breakers`/`stage_cache*`）；默认 legacy（`*_ENGINE_MODE=legacy`）、stage queue off、stage cache enabled | 计划旗标 `LLM_ROUTE_<stage>` 未定义；需统一旗标映射/默认值；真实账单/成本门未验证；本轮未调 LLM |
| WP4 Search/API 热路径 | **部分** | 搜索 additive 字段与回退/截断/覆盖实现（`main.py:2397-2480`）；`QUERY_EMBED_CACHE_ENABLED=1`；`RERANK_ENABLED=1`（`settings.py:452-457`）；候选上限 `_CANDIDATE_LIMIT=2000`；每类 top-K `min(per_category, rerank_max_per_category)`（`search_semantic.py:531`）；`_LIST_ORDERS` 无 `updated_desc`（`db.py:2352-2364`） | 计划 `candidate_k`/`rerank_k` 独立参数未以 Settings 暴露；`RERANK_ENABLED`/`SEARCH_MODE`/`EMBEDDING_BACKEND` 未在 compose/.env.example 透传；性能门未在本报告测量 |
| WP5 Web 交互/契约 | **部分/失败** | `http.ts:52-105` 错误分类；`jobs.ts:218-239` job view；`account.ts:290-319` 批删幂等；`SearchView` total_scope 消费；但 Web mirror verify exit 1、`contractV2.spec.ts` 收集失败 | 先修镜像字节一致性；再补真实后端 E2E；不得改权威 fixture 迁就 Web |
| WP6 Android UX/DTO | **部分（契约镜像已过）** | Android v2 mirror `node verify.mjs` exit 0；`Envelope.kt:12-98`；`ApiCall.kt:219-281`；`JobModels.kt:140-171`；`ContractV2Test.kt:61-117`；`docs/api/api-contract.md` 已含 v2 增量 | 未执行 Gradle/JVM/真机；文档行 128 断言 v2 镜像与权威一致，但 Web 侧不一致；需在合同冻结中记录 |
| WP9 版本 manifest / 旗标 freeze | **缺失/待发布** | 已有 OpenAPI/schema/fixture hash 与 flags 清单（本草案）；未生成提交版版本 manifest | 需 lead/A 将合同快照与 flags 清单入 tracked 文档并生成 version manifest；真正生产部署/门禁不在本任务授权 |

## 8. 发现的文档/实现/夹具不一致（file:line）

1. **Web contract-v2 镜像字节漂移（高优先级）**：权威目录 `wp9-contract-v2` 与 Android mirror 逐字节一致、verify PASS；Web mirror 10 个文件字节不同（语义相等），导致 `node verify.mjs` exit 1、`tests/contractV2.spec.ts` 收集失败。权威 README `wp9-contract-v2/README.md:490-494` 要求三处 SHA-256 完全相同；Web spec `insight-web/tests/contractV2.spec.ts:218-219` 明确要求 manifest 无 issue。证据日志 `contract-v2-web-verify.log`、`web-contractV2-vitest.log`。
2. **insight list 排序文档与代码不一致**：`news-insight/AGENTS.md:224` 写 `/v1/articles` 支持 `updated_desc`，但白名单 `news-insight/app/db.py:2352-2364` 的 `_LIST_ORDERS` 无 `updated_desc`；`main.py:2138` 描述也未列它；`androidapp/docs/api/api-contract.md:116` 反而正确写明“不支持 updated_desc，会 422”。需冻结实际白名单（以代码为准）并修文档。
3. **Job 时间格式夹具/服务端不一致**：v2 fixture `wp9-contract-v2/jobs-queued.json` 的 `data.created_at` 为 RFC3339 毫秒 `Z`（如 `2026-12-31T07:55:00.000Z`），但服务端 `news-insight/app/db.py:1002-1003,1700-1703,1738-1743` 生成/返回 `YYYY-MM-DD HH:MM:SS` naive UTC；隔离探针实测 `created_at=2027-01-01 04:16:00`（`probe-insight-job-time.log`）。同样影响 `started_at/finished_at`；需 A 决策统一格式并通过契约测试。
4. **news 错误信封/分页与 insight v2 不统一（现状需冻结为两个服务各自契约）**：news `{error:{code,status,message,details?}}`、`{data,meta:{page,page_size,total,total_pages,has_next}}`（`news_api/app.py:261-308,372-413`；`models.py:116-126`）；无 `retryable/retry_after_seconds/retry_after_at`，429 无 `Retry-After`（`news_api/app.py:731` 仅 HTTPException，`jobs.py:166-170`）；insight 有完整 v2 信封与 offset/total_scope 分页。若计划要求“四处一致”，需在合同版本中明确 news 与 insight 的兼容映射，不得直接破坏 news 旧客户端。
5. **v1 资源多文件**：Android `app/src/test/resources/contract` 比权威 `wp9-contract` 多 `search-semantic-truncated.json`（28 vs 27），无 v1 manifest 校验；不阻塞 v2，但 freeze 清单需注明。
6. **配置文档不完整**：`SEARCH_MODE`、`EMBEDDING_BACKEND`、`LOCAL_*` 模型、`RERANK_ENABLED`、`RERANK_*`、`LOCAL_MODEL_*` 等在 `app/settings.py:434-457` 有默认值，但不在 `docker-compose.yml` environment 白名单（compose 没有 env_file），也不在 `.env.example`；通过 compose 部署时无法仅靠 `.env` 切换这些开关。
7. **历史证据非本轮实测**：`wp11-spec-traceability-2027-01-01.md:4-7` 的 PDF 哈希与页码复核、§§62-66 的生产旗标状态均为历史记录；本轮 PDF 不可得、未读生产环境，不能把它们写成本轮验证结果。

## 9. 建议冻结条款（最小改动与风险）

### 9.1 必须先解决的冻结阻塞（顺序）
1. **同步 Web contract-v2 镜像**：从权威目录复制 10 个字节不同文件到 `E:\insight-web\tests\fixtures\contract-v2\`（以及 v1 4 个差异到旧 contract/），保持权威 `manifest.sha256` 不变；重跑 `node verify.mjs`（期望 exit 0）和 `vitest run tests/contractV2.spec.ts`（期望通过）。风险：Web 测试若依赖旧字节格式需同步调整，但权威为唯一真源（README:490-494），禁止反向修改权威/Android。
2. **Job 时间格式决策**：建议以 v2 fixture 的 RFC3339 UTC 毫秒 `Z` 为对外契约，在 API 序列化边界将 `analysis_jobs.created_at/started_at/finished_at` 规范化为 `...Z`（保留 DB 原值），并新增 freeze 回归（可逆、旧客户端读取字符串更安全）；若要求绝对不改任何输出，则必须把 fixture 改成当前 `YYYY-MM-DD HH:MM:SS` 并在契约版本中记录；两者不可同时保持现状。风险：Web/Android 都可能仅保存/展示字符串，需跑双端契约测试；涉及 `jobs` 夹具 11 个样例。
3. **发布合同冻结 commit**：将 `contracts/*.json`、`manifest.sha256`、本草案中的 flags/兼容矩阵由 A 落到 tracked 合同目录并生成 ADR/版本 manifest；本轮本地文件未提交。

### 9.2 冻结条款（建议写入 ADR/合同文档）
- **API 兼容原则**：news 保持 `/v1` 旧字段/错误体/页码分页不变；insight 保持 v2 顶层成功信封、错误 envelope（含 `retryable/retry_after_*`）、分页 `total/count/limit/offset/has_more/total_scope` 与 3 种旧错误形状可解析；新增一律 additive，删除/语义变更需版本化与兼容窗口。
- **状态与幂等**：冻结文章状态 `ok/old/duplicate/no_content/unknown_date/error`（news）与 `analysis_state: legacy|pending|refreshing|complete|degraded`（insight）；job 旧四态 `queued/running/succeeded/failed` 不改，`cancelled` 仅显式服务端取消，`partial/degraded` 用标志，`paused` 仅由派生字段表达；`Idempotency-Key` 仅用于已冻结端点，作用域/TTL/409 语义不变。
- **Outbox 顺序与 413**：冻结 event envelope `schema_version=1`、`event_id` 幂等、v2 `outbox_seq` 正整数/别名一致、v1 兼容回退、字节分批（6 MiB 默认、8 MiB 接收上限）、413 二分与单事件 permanent dead `event_too_large`、`Retry-After` 服从；在 WP1 适配完成前默认不改 `OUTBOX_EVENT_SCHEMA=auto`、不开启 `OUTBOX_DRAIN_ENABLED`。
- **DB 迁移**：news 任何 schema 变更必须升 `SCHEMA_VERSION` 并 additive expand→backfill→verify→contract，禁止 destructive downgrade；insight 无版本号，必须同时更新 `SCHEMA_SQL` 与 `_ADDED_COLUMNS` 并更新 `contracts/news-insight-schema.json` 基线哈希/必需索引校验；单写者/短事务/WAL/busy_timeout 约定不变。
- **Feature flags**：为本计划新增的统一旗标建立映射表而不悄悄改名：`OUTBOX_SEQ_V2` ↔ `OUTBOX_EVENT_SCHEMA`（默认 auto 保持旧行为）；`LLM_ROUTE_<stage>` ↔ 现有 `*_ENGINE_MODE`（默认 legacy）；`QUERY_EMBED_CACHE` ↔ `QUERY_EMBED_CACHE_ENABLED`（默认 1）；`RERANK_ENABLED`（默认 1）与 `STAGE_QUEUE_MODE`（默认 off）必须显式进入 compose/.env.example 后再作为发布开关；任何默认开启均需独立 gate。
- **客户端冻结**：Web/Android 共用 v2 fixture；Android mirror 为逐字节唯一；Web 修复后同样逐字节；`deriveJobViewState` 优先级、`classifyRecovery` 分类、`total_scope` 保守展示、历史单写 owner、写请求默认不自动重试等语义冻结。

### 9.3 风险登记（最小改动前需负责人确认）
- PDF 原文缺失使规范性能/质量条款无法在本轮重新确认；需授权补文件或明确接受引用旧矩阵的限制。
- Web 镜像漂移若不修，WP5/契约测试在 CI 中必然失败（本轮实测 exit 1/0 tests），且可能掩盖真实契约回归。
- Job 时间格式若不统一，跨时区客户端可能误解析 `created_at`（naive UTC 空格字符串在 JS 中会被当本地时间），且契约测试与实际响应不一致。
- 新增 flags 若只在 settings.py 存在而 compose/.env.example 不暴露，发布/回滚时无法通过模板切换，易造成生产与预期不一致。
- DB/事件协议若在多个 agent 并行实现中未按本合同冻结，会出现 v1/v2 字段、seq、413、错误信封双重实现冲突；建议 A 独占合同文件并先发布冻结 commit。

## 10. 证据路径与限制

- 本草案：`E:\news\.local\fast-release-2027-01-01\wp0\contract-freeze-draft.md`。
- 快照：`E:\news\.local\fast-release-2027-01-01\contracts\`（`news-openapi.json`、`news-insight-openapi.json`、`news-schema.json`、`news-insight-schema.json`、`shared-fixtures-sha256.json`、`manifest.sha256`）。
- 脚本：`E:\news\.local\fast-release-2027-01-01\wp0\scripts\`（生成/哈希/探针脚本；均为本轮新建，不在四个仓库内）。
- 原始日志：`E:\news\.local\fast-release-2027-01-01\wp0\logs\`（`pdf-search.log`、`news-openapi.log`、`news-insight-openapi.log`、`news-schema.log`、`news-insight-schema.log`、`shared-fixtures.log`、`wp9-contract-v2-verify.log`、`contract-v2-web-verify.log`、`contract-v2-android-verify.log`、`web-contractV2-vitest.log`、`news-contract-pytest.log`、`insight-contract-pytest.log`、`probe-insight-job-time.log`）。
- 未做：未重跑全仓测试/性能基准/真实模型；未测量生产；未运行 Android Gradle/Espresso；未修改任何 tracked 文件；未执行 commit/push。

---

## 11. Lead 冻结决定与修复合入（2027-01-01 12:25–12:32 +08）

1. **Web 镜像漂移已修复**：从权威 `wp9-contract-v2` 48 文件和 `wp9-contract` 27 文件同步到 `insight-web/tests/fixtures/`；`node verify.mjs` exit 0（ALL CHECKS PASSED）；`tests/contractV2.spec.ts` 64 tests passed；全量 Vitest 41 files / 612 tests passed（在隔离 worktree 实测）。权威与 Android 文件字节未改。
2. **行尾固化**：三仓新增 `.gitattributes`（news `wp9-contract*/** -text`、insight-web `tests/fixtures/contract*/** -text`、androidapp `app/src/test/resources/contract*/** -text`）；insight 另固化 `requirements.lock`、`MODEL_MANIFEST.json`、`docs/supply-chain/**` `-text`。这保证 Windows 新 worktree 也检出 LF，不改 fixture 内容。
3. **insight SBOM 已修复**：`docs/supply-chain/insight-sbom.cdx.json` 的 `wp10:model_manifest_sha256` 更新为 HEAD 规范 LF 哈希 `79d7a1f9ead9fc63dbd725b52eeae82f6153928eb7cf271297ae27d4d03fcf27`；`tests/tools/test_check_supply_chain.py` 10 passed。
4. **Job 时间格式决策**：以 v2 fixture 的 RFC3339 UTC 毫秒 `Z` 为对外契约；WP2 在 API 输出边界规范化 `analysis_jobs.created_at/started_at/finished_at`，不改数据库存量格式/排序语义；加入合同回归。
5. **Feature flag 决策**：`OUTBOX_SEQ_V2` 默认 0（legacy v1），显式 1 才启用 v2（`outbox_seq`/`event_schema_version`/稳定 `trace_id`）；`OUTBOX_EVENT_SCHEMA` 保留为兼容覆盖。`LLM_ROUTE_<stage>` 作为现有 `{STAGE}_ENGINE_MODE` 的可选别名，默认 legacy。`QUERY_EMBED_CACHE` 作为 `QUERY_EMBED_CACHE_ENABLED` 别名。`RERANK_ENABLED`/`SEARCH_MODE`/`EMBEDDING_BACKEND` 等补入 compose/.env.example 透传，默认值不变，不自动开启生产新路由。
6. **PDF 阻塞**：本机不可得，规范原文复核标为 BLOCKED；引用既有矩阵时只标注为历史证据，不宣称重新核对。
7. **其他合同不一致**：`news-insight/AGENTS.md` 删除/更正 `/v1/articles` 支持 `updated_desc` 的错误说明（以代码白名单为准）；纪实差异见本报告 §8。

## 12. 合入验证

- `node verify.mjs`（权威、Android、Web）均 exit 0；Web 全量 Vitest 612 passed；insight supply chain 10 passed。
- 以上修改均为 WP0 合同/基线修复，不含业务逻辑变更；后续业务改动从本 commit 之后的 `fast-release/2027-01-01` 分支继续。

## 13. WP1–WP6 集成交付后的合同 additive 刷新（2027-01-01 14:05 +08）

- **刷新方式**：对已提交的四仓 worktree 重新运行 WP0 的 OpenAPI/schema 生成脚本（隔离临时目录、无生产/无真实 LLM），更新 `docs/implementation-reports/fast-release-contracts/`；旧快照保留在 `.local/fast-release-2027-01-01/contracts/` 供差异对照。
- **news**：`news-openapi.json` SHA-256 `bcc45d40…4314b` 与 `news-schema.json` `217e924c…8ce3` **未变**（WP1 的 outbox 变更不改变现有 /v1 HTTP 合同与 SQLite schema）。
- **news-insight OpenAPI**：51 paths / 18 schemas（原 50/18）；**additive 新增** `POST /v1/jobs/{job_id}/cancel`，无路径删除/既有路径 schema 破坏；新 SHA-256 `722b5050544f81b1c3cf4108942e87239b1bb02dc86a5f3dbf4208fd8e8e32db`。
- **news-insight schema**：39 表 / 113 索引保持；仅 `llm_attempts` **additive 增列** `provider`、`operation`（WP3 成本账本）；新 SHA-256 `2b5fb4a34e3eb9dc872770d82a923e780a067bb89ed9e8cfe4b9c3c1ca103326`。
- **共享 fixtures**：`shared-fixtures-sha256.json`（`7457e595…a424`）是同步前基线，其中仍记录当时 Web v1 4 个 / v2 10 个字节差异，不能单独证明修复后一致；同步后由 WP7 E15 复验 **contract-v2**：权威/Web/Android 三处 `node verify.mjs` 均 exit 0 且 contract-v2 镜像逐字节一致、无多余文件（`fast-release-wp7/results.json` E15，13 checks passed，run `post-merge-final2-20270101`），E16 仅运行 Web `tests/contractV2.spec.ts` 且 Vitest passed；**v1（contract/）镜像同步后未独立复验，不能据此宣称 v1 逐字节一致**。
- **新 contracts manifest**：`41887965fb04bc3ac1f94826ec4053ff77ec71b55c4fa4b0b65a3c8cd9a17339`。
- **兼容结论**：所有变更为 additive；新增开关默认 legacy/off（`OUTBOX_SEQ_V2=0`、`STAGE_QUEUE_MODE=off`、`*_ENGINE_MODE=legacy`）；旧字段/错误信封/分页契约保持；Web/Android 合同 fixture 未改。
