# WP10 insight 侧安全/隐私/保留修复独立审查报告

- 任务：`tree=tree-3415291689184691` / `tasks=wp10,wp10-retention-privacy,wp10-report` / shared task `task-33`。
- 审查者：`reviewer-wp10i`（独立 fresh context，只读实现；只写本报告与 `E:/news/.local/wp10-insight-review/` 下只读探针）。
- 审查时点：2027-01-01 01:30–01:48（Asia/Shanghai）。
- 仓库：`E:/news-insight`，HEAD `2a4c55c`（`feat/semantic-search`），工作区保留既有未提交变更；本轮未 commit/push/reset/clean，未改业务代码/测试/生产。
- 依据：`E:/news/docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP10）、`E:/news/docs/implementation-reports/wp10-audit-plan.md`（§3–§5、§9）、`wp10-insight-fix-report.md`、`wp9-backend-implementation-report.md`、`wp0-open-issues-2026-12-31.md`。

## 1. 结论摘要

- **最终结论：PASS**（未发现 Must 级阻断问题；6 项 Should 均为残余/加固项，不阻断本轮安全修复验收）。
- **Must：0 项。** 逐项复核 422 回显、prune 活跃/依赖保护与 dry-run、`/health` 匿名暴露、可信代理伪造、`no-store` 覆盖/误伤、测试弱化与既有 WP 回归，均未发现 Must。
- **Should：6 项。** 重点：S1 仍有若干 ERROR/INFO 日志与 `runs.detail` 保留原始 `article_id`（URL/token 未再发现原始输出）；S2 仓库 `docker-compose.yml` 未透传新环境变量；S3 `/v1/stats/*` 与 `/v1/runs` 任意登录用户可读（修复报告 §6.4 表述不准确）；其余为测试覆盖、WAL dry-run 副作用、全局搜索历史清理索引等低风险项。
- **独立门禁结果（进程内清空代理环境变量）：**
  - 定向 `tests/test_wp10_insight_fix.py` + `tests/test_wp10_security.py` + `test_wp9_error_envelope.py` + `test_wp9_idempotency.py` + `test_jobs_prune.py` + `test_wp2_observability.py` + `test_wire.py`：**93 passed in 25.82s**。
  - 全量 `pytest`：**1070 passed, 1 warning in 203.84s**（唯一 warning 为 `test_wp3_resilience.py` 既有子进程 reader 线程 UTF-8 解码告警，与本改动无关）。
  - `ruff check .`：**All checks passed!**
  - `mypy`：**Success: no issues found in 82 source files**。
  - `tools/yaml_lint.py`：**all 2 YAML files parsed**。

## 2. 审查范围与方法

### 2.1 阅读与核对对象
- 文档：交接计划 WP10、审计计划 §3–§5/§9、insight 修复报告、WP9 报告、WP0 open issues。
- 实现：`app/main.py`（422 处理、可信代理 IP、`/health` 拆分、`/v1/health/details`）、`app/wire.py`（最外层信封与 `no-store`）、`app/telemetry.py`（敏感字段判定/脱敏）、`app/settings.py`（新保留期与可信代理配置）、`app/db.py`（prune/保留期）、`app/prune.py`（dry-run/cleaning 编排）、`app/extraction_shadow.py`（shadow 文件清理）、`app/backfill*.py`、`app/ingest.py`、`app/pipeline.py`、`app/news_client.py`、`app/jobs.py`、`app/__main__.py`、`Dockerfile`、`docker-compose.yml`、`.env.example`、`README.md`、`AGENTS.md`。
- 测试：`tests/test_wp10_insight_fix.py`（新增 11 项）、`tests/test_wp10_security.py`、`tests/test_wp9_*`、`tests/test_wp1_*`/`wp2_*`/`wp3_*`、`tests/test_jobs_prune.py`、`tests/test_wire.py`、`tests/test_accounts_api.py`、`tests/test_search_history_api.py`、`tests/test_notifications.py`、`tests/test_wp7_cache.py`、`tests/test_api.py` 等。
- 客户端/部署交叉核对：`E:/insight-web/deploy/nginx.conf.template` 的 `X-Real-IP`/`X-Forwarded-For` 设置；`E:/insight-web/src` 与 `E:/androidapp/app/src` 对 `/health` 的引用；`E:/news-insight/Dockerfile:41` 健康检查仍请求 `/health`。

### 2.2 独立探针（只读，临时 DB，位于 `E:/news/.local/wp10-insight-review/`）
- `probe.py`：422 长密码/非敏感字段回显、`Cache-Control` 响应矩阵、匿名 `/health` 字段与关键词、`/v1/health/details` 权限、可信代理矩阵、prune dry-run/real 计数与文件哈希。
- `probe2.py`：管理员建用户/改密 422 敏感字段、shadow 文件 dry-run/real 与主 DB 哈希。
- `probe3.py`：畸形 JSON、缺失字段、错误类型、空 body、坏 UTF-8 等 422/400 边界是否回显 canary。
- 临时脚本仅含合成 canary/合成用户；未读取或输出 `.env`、真实用户数据或生产 DB；未联网/未调用真实 LLM/embedding。

### 2.3 实际运行命令与结果

统一做法：`E:/news-insight/.venv/Scripts/python.exe -X utf8` 启动，在 **Python 进程内**先删除 `HTTP_PROXY/HTTPS_PROXY/NO_PROXY/ALL_PROXY`（大小写）与 `NODE_USE_ENV_PROXY`，再在同进程调用 `pytest.main([...])`。
说明：首次用子进程包装 runner 时，子进程仍继承宿主代理变量，2 条既有测试（`test_jobs_prune.py`）出现 `httpx.InvalidURL: Invalid port: ':1]'`；改为进程内清空后全部通过，确认这是环境代理问题而非代码回归。

| 检查 | 命令要点 | 结果 |
|---|---|---|
| 定向测试 | `pytest -q -p no:cacheprovider tests/test_wp10_insight_fix.py tests/test_wp10_security.py tests/test_wp9_error_envelope.py tests/test_wp9_idempotency.py tests/test_jobs_prune.py tests/test_wp2_observability.py tests/test_wire.py`（进程内清代理） | **93 passed in 25.82s** |
| 全量 pytest | `pytest -q -p no:cacheprovider`（进程内清代理） | **1070 passed, 1 warning in 203.84s** |
| ruff | `python -m ruff check .` | **All checks passed!** |
| mypy | `python -m mypy` | **Success: no issues found in 82 source files** |
| YAML lint | `python tools/yaml_lint.py` | **all 2 YAML files parsed** |

## 3. 逐项验收表

| # | 验收项 | 结果 | 关键证据 |
|---|---|---|---|
| 1 | 422 校验错误 details 白名单 `loc/type/msg`、敏感字段/msg/输入遮蔽、符合 WP9 envelope | **PASS** | `app/main.py:170-198`（`_sanitize_validation_details`）、`:3112-3126`（handler）；`app/telemetry.py:89-104`（敏感字段判定）、`:107-132`（文本脱敏）。探针：超长 password、管理员建用户 password、改密双侧超长、嵌套 dict password、畸形 JSON、缺失字段均 422（或 400）且响应不含 canary/`input`/`ctx`；details 仅三键；login 超长密码 loc 为 `[body, <redacted>]`、msg 为“敏感字段校验失败”；`no-store` 存在；`details == error.details`。`tests/test_wp10_insight_fix.py:81-107` 覆盖超长密码不回显；`tests/test_wp9_error_envelope.py` 通过。 |
| 2 | prune/dry-run 覆盖心跳、seq 水位、搜索历史、shadow 文件、幂等键；保护活跃/依赖；dry-run 只计数不写；days=0 行为 | **PASS（附 S5/S6 观察）** | `app/db.py:3053-3072`、`:3084-3249`、`:3284-3525`；`app/prune.py:16-49,130-220,223-384`；`app/extraction_shadow.py:41-90`。探针：dry-run 与真删计数一致（心跳 1、seq 1、搜索历史 1、shadow 1），主 DB 哈希与 shadow 文件内容在 dry-run 前后不变，旧 shadow 真删、未来/非匹配文件保留；活跃/新鲜心跳、保留事件/活跃阶段/当前投影依赖的水位、近期搜索、未过期幂等键均保留。`tests/test_wp10_insight_fix.py:155-372`、`test_wp10_security.py:272-404` 覆盖保护矩阵；`days=0` 仅清搜索历史/shadow/幂等键，文章/心跳/seq 保留且文档说明一致（README:146-149）。探针观察到只读 WAL 打开会创建 `insight.db-wal/-shm` sidecar（数据与主库未变，见 S5）。 |
| 3 | `/v1/*` `Cache-Control: no-store` 覆盖登录/me/admin/422/401，且不误伤 `/health`/文档/静态 | **PASS（测试覆盖见 S4）** | `app/wire.py:356-382`（最外层中间件，重建响应保留头）；探针：`/v1/schemas` 401、登录失败 401、普通用户访问 admin 403、`/v1/auth/login` 405、9MiB 请求 413、422 校验错误、登录/me/favorites/admin/health details 200 均为 `no-store`；`/health`、`/docs`、`/openapi.json` 无该头（未被误伤）。`tests/test_wp10_insight_fix.py:113-150` 覆盖 login/me/favorites/admin/422。 |
| 4 | 匿名 `/health` 仅必要字段；详细指标迁至鉴权 `/v1/health/details`；鉴权/本地无鉴权规则、Docker/readiness/客户端兼容、无 provider/cost 泄露 | **PASS（附 S3 观察）** | `app/main.py:874-889`（仅 `status/version/llm_enabled/news_source_mode/auth_enabled`，只做轻量 `SELECT 1 FROM analyzed_articles LIMIT 1`）、`:955-959`（details 走 `_require_operator`）、`:838-872`（原详细聚合与 30s 缓存保留）。探针：匿名 `/health` 恰好 5 字段且无 provider/cost/model/tokens 字样；匿名 details=401、普通用户=403、服务 key=200；服务 key 响应不含 key/DB 路径/`news_base_url`。`Dockerfile:41` 仍检查 `/health` 200；Web/Android 未依赖旧详细字段；相关测试已迁移到 details 且保留细节断言。 |
| 5 | 可信代理 IP：默认不信任转发头；仅白名单 peer 解析 XFF（右向左跳过可信代理）/回退 X-Real-IP；用于限速分桶与 `operation_logs.ip` | **PASS** | `app/main.py:77-167`（解析/规范化/右向左遍历）、`:961-964`（`_client_ip`）、`:1009`/`:1020`（审计与登录限速）；`app/settings.py:65-68,301-304`；文档 `README.md:452`、`AGENTS.md:249`。探针：默认 peer 忽略 XFF；可信 peer + `XFF: spoof, real` 返回 real；可信链返回首个不可信；畸形 XFF 回退 X-Real-IP/peer；不可信 peer 的 X-Real-IP 被忽略；`X-Forwarded-For` 中的伪造左侧条目不可生效。`tests/test_wp10_insight_fix.py:428-547` 含解析矩阵与分桶/审计集成测试；Nginx 模板 93-94 行覆盖 `X-Real-IP`/XFF（部署须设置白名单且 8020 不直连，本次未改生产配置）。 |
| 6 | 高风险管理日志脱敏与 canary 测试；无原始 article_id/URL token 泄漏 | **PASS（部分收敛，残余见 S1）** | 已改点：`backfill.py:160-171`、`backfill_industries.py:98-118`、`backfill_relevance.py:105-141`、`backfill_value.py:219-331`、`ingest.py:1468-1488`、`pipeline.py:439-443,679-701,848-851`、`news_client.py:213-216,309-313`、`db.py:2766-2769` 均用 `article_ref`/伪名、`safe_error_summary` 或受控异常类型；未再发现原始 URL/token/密码进入这些日志。canary 测试 `tests/test_wp10_insight_fix.py:560-654` 通过（覆盖 db checklist、backfill_industries、news_client 回退/详情失败）。**残余：** `pipeline.py:883,895,1038` 与 `ingest.py:1723` 仍输出原始 `article_id`；`pipeline.py:847,882,892` 的 `error_notes` 含原始 ID 并写入 `runs.detail`（`db.py:1679-1691`），`/v1/runs` 读取时 `telemetry.sanitize_stored_detail` 保留该 ID 形状（`telemetry.py:263-274`）。详见 S1。 |
| 7 | 测试质量（是否弱化既有断言）、独立定向/全量 pytest/ruff/mypy/YAML | **PASS（覆盖建议见 S4）** | 全量 1070（基线 1059 + 新增 11，与修复报告一致），无测试删除；WP10 相关既有测试迁移健康详情断言到 `/v1/health/details` 时保留了字段级断言（`tests/test_wp2_observability.py:201-239`、`test_wp3_resilience.py:446-456`、`test_wp1_recovery_visibility.py:1085-1092`、`test_wp3_review_fixes.py:508-511`），未见通过放宽断言掩盖问题；定向 93 passed、ruff/mypy/YAML 均通过。新增测试仍存在少量覆盖空白（S4），但不影响 Must 判定。 |

## 4. 逐项关键细节与证据

### 4.1 422 校验脱敏（M1）
- 处理器仅输出 `loc/type/msg`；`input/ctx/url` 全部丢弃；敏感字段名按分段/后缀识别（`password/current_password/new_password/token/api_key/authorization/cookie/credential/secret` 等），`loc` 敏感段替换为 `<redacted>`，敏感字段统一 `msg="敏感字段校验失败"`；非敏感字段 `msg` 经 `redact_text` 清洗，并将该条 `input` 标量在 `msg` 中的出现替换为 `<redacted>`。
- 探针结果（合成 canary）：`POST /v1/auth/login` 超长密码 → 422、canary 不在响应、`details=[{"loc":["body","<redacted>"],"type":"string_too_long","msg":"敏感字段校验失败"}]`；`username` 传数组 → 422 且 canary 不回显；`POST /v1/admin/users` 超长 password、改密接口双侧超长均脱敏；畸形 JSON（422 `json_invalid`，`msg="JSON decode error"`）、缺失字段、错误类型、空 body、坏 UTF-8（400）均不回显 canary。
- WP9 envelope 保持：`code=42201`、`error.code=validation_error`、`error.status=422`、`retryable=false`、顶层 `details` 与 `error.details` 一致（`tests/test_wp10_insight_fix.py:90-106` 及本次探针）。

### 4.2 保留期（M2）
- `stage_worker_heartbeats`：删除条件 `COALESCE(stopped_at, heartbeat_at) < cutoff`，默认 7 天（`STAGE_WORKER_HEARTBEAT_RETENTION_DAYS`）；新鲜活跃/已停止在窗口内保留。时间统一 RFC3339 毫秒 Z（`analysis_contract.format_utc` 写入，cutoff 同格式）。
- `ingest_article_seq_state`：默认窗口 `max(RETENTION_DAYS, INGEST_SEQ_STATE_RETENTION_DAYS=180)`；删除前排除：同 `(namespace, article_id)` 仍有保留范围内的 `ingest_events`（与 ingest_events 删除同 cutoff 谓词）、存在 `queued/running/retryable` 阶段、或同文章仍有 `analyzed_at >= cutoff` 的当前投影。删除顺序（先 ingest_events/阶段，后水位）与 dry-run 共用同一查询，计数一致；`ingest_events` 旧 cutoff 因格式差异最多多保留一个自然日，不会误删。
- `user_search_history`：全局按 `created_at < cutoff`（默认 180 天）清理，不依赖用户再次搜索；使用与写入一致的无毫秒 Z 格式；对沉默用户同样生效。
- `extraction_shadow`：按 `shadow-YYYY-MM-DD.jsonl` 文件名日期清理，dry-run 只计数不 unlink；非匹配文件、未来日期保留；`prune`/dry-run 均纳入；`RETENTION_DAYS=0` 时仍清理 shadow 与搜索历史（文档 README:146-149 与测试一致）。
- `idempotency_keys`：保持 WP9 的 `expires_at <= now` 清理，dry-run 只读计数，真删计数一致。
- `RETENTION_DAYS=0` 路径：`prune.py:24-42` 仍独立清理搜索历史/shadow/幂等键，文章/心跳/seq 保留；测试 `test_retention_zero_still_cleans_silent_search_history_and_shadow` 通过；与既有 WP9 `days=0` 清理语义兼容。
- 探针中 dry-run 后主库 `insight.db` SHA-256 未变、shadow 文件哈希未变、各表行数未变；仅 SQLite 因 WAL 模式新建 `-wal/-shm` sidecar（见 S5）。

### 4.3 缓存头（no-store）
- `wire.UnifiedResponseMiddleware` 位于最外层（`main.py:3197` 最后 `wire.install(app)`），对 `path.startswith("/v1/")` 在读取响应体前即设置 `Cache-Control: no-store`，`_rebuild`/`_stream` 重建响应时保留非 `content-length/content-type` 头；异常兜底分支也带 `no-store`（`wire.py:370-374`）。
- 探针矩阵：`/v1/schemas` 未认证 401、登录失败 401、普通用户访问 `/v1/admin/users` 403、`DELETE /v1/auth/login` 405、9MiB 请求 413、422、登录/me/favorites/admin/details 200 均为 `no-store`；`/health`、`/docs`、`/openapi.json` 无 `Cache-Control`，未被误伤。

### 4.4 `/health` 暴露面
- `/health` 返回固定 5 字段，只执行一次轻量 `SELECT 1 FROM analyzed_articles LIMIT 1`，不调用 `collect_llm_stats`/embedding 聚合；`/v1/health/details` 保留旧详细结构与 30 秒进程内缓存，需管理员或服务 API key（无鉴权本地模式按 `_require_operator` 既有契约开放）。
- 探针匿名响应文本不含 provider/cost/model/embedding/tokens/llm_metrics；details 匿名 401/普通用户 403/服务 key 200，details 响应不含 service key、DB 路径、`news_base_url`。
- `Dockerfile:41` 健康检查仍为 `/health` 200，兼容；`tools/benchmark_api.py` 仅要求 `/health` 返回 JSON 对象，`wp11_perf_harness.py` 仅看 200；Web/Android 不依赖原详细字段。

### 4.5 可信代理 IP
- 默认 `trusted_proxy_ips=()` 时 `_resolve_client_ip` 直接返回 peer（规范化后的地址），不读取任何转发头；仅当 peer 本身属于白名单 IP/CIDR 时解析 XFF，从右向左跳过白名单内地址取第一个不可信地址；XFF 缺失/任一 token 畸形时回退 `X-Real-IP`，再回退 peer；所有地址经 `ipaddress` 规范化（IPv4-mapped IPv6、端口/方括号形式）。
- 集成测试（`tests/test_wp10_insight_fix.py:480-547`）：可信 peer 下不同真实 IP 分桶、审计写真实 IP；不可信 peer 下不同伪造头仍共享 peer 桶、审计只记 peer。探针补充默认/伪造左侧/可信链/全可信/畸形 XFF/不可信 X-Real-IP/IPv4-mapped 场景均符合预期。
- 部署依赖：Nginx 模板两处 location 均设置 `X-Real-IP $remote_addr` 与 `X-Forwarded-For $proxy_add_x_forwarded_for`（`E:/insight-web/deploy/nginx.conf.template:92-96,132-136`）；README/AGENTS 明确要求生产显式配置白名单、禁止 uvicorn `--forwarded-allow-ips *`、8020 不直连。malformed XFF 回退 X-Real-IP 的安全性依赖代理覆盖客户端同名头（当前模板满足）。

### 4.6 日志脱敏
- 审计 §4.2 P3 列出的高风险管理点已按要求改为 `article_ref=` 伪名 + 受控错误摘要；`news_client` 的上游异常经 `sanitize_upstream_text` 映射为受控短语；`ingest` 投影清单/通知失败仅记异常类名；`backfill` 系列失败不再输出原始 URL/响应/异常明细。
- canary 测试覆盖：db checklist 损坏、backfill_industries 异常、news_client 回退、hydrate_bodies 详情失败；断言原始 article_id、URL token、异常文本不出现且伪名出现。
- 残余（S1）：`pipeline.py:883/895` ERROR 日志与 `ingest.py:1723` INFO 日志仍直接记录原始 `article_id`；`pipeline.py:1038` DEBUG 同样；`error_notes` 中的原始 ID 会落 `runs.detail` 并经 `/v1/runs` 返回（`sanitize_stored_detail` 保留该形态）。URL/token/密钥类原始文本在检查范围内未再发现。

### 4.7 测试与回归
- 全量 1070 passed，包含 WP1/WP2/WP3/WP5/WP7/WP9 既有测试；未发现回归。测试总数相对修复报告基线 1059 增加 11，恰为新增 `test_wp10_insight_fix.py` 的 11 项，无删除/跳过。
- 既有测试调整均为适配 `/health` 拆分，细节断言移入 `/v1/health/details` 后继续检查具体指标值，非弱化。`tests/test_wire.py:190-198` 仍断言 `/health` 不被信封包装；`tests/test_api.py:26-27` 仍断言 `/health` 200。
- 新增测试整体有效，但存在覆盖空白（S4）：未断言匿名业务 401/403 与 `/health`/`/docs` 不带 `no-store`（探针已实测），canary 未覆盖 pipeline/ingest 残余路径，未覆盖 `/v1/stats/llm` 对普通登录用户的访问策略。

## 5. Must 清单

**无。** 逐项排查结论：
- 422 仍回显输入：**否**（普通/敏感/嵌套/畸形/缺失/空 body/非 UTF-8 均探针验证不含 canary；details 仅 `loc/type/msg`）。
- prune 误删活跃/依赖数据：**否**（新鲜心跳、活跃阶段、保留事件、当前投影、未过期幂等键、近期搜索均保留；测试 + 探针双验）。
- dry-run 写入（数据/删除）：**否**（主库字节与行数未变、shadow 文件未删；仅 WAL sidecar 文件被 SQLite 创建，S5 记录）。
- `/health` 仍匿名泄露 provider/cost：**否**（最小 5 字段；详细指标仅 `/v1/health/details` 且需 operator，匿名 401/普通 403）。
- 可信代理解析可伪造：**否**（默认忽略转发头；仅白名单 peer 解析；右向左跳过可信层；左侧伪造无效；不可信 peer 伪造无效）。
- `no-store` 缺失/误伤：**否**（`/v1/*` 全路径含错误/413/401/403/422 均带；`/health`、`/docs`、`/openapi.json` 不带）。
- 测试弱化：**否**（既有断言保留/迁移而非删除；全量 1070 与基线增量一致）。
- 既有 WP1/WP2/WP3/WP5/WP9 回归：**否**（全量 pytest 1070 passed；WP9 幂等/信封/分页/批删测试通过）。

## 6. Should 清单（不阻断，但建议在 WP11/发布前评估）

### S1（中）日志与 runs.detail 仍残留原始 `article_id`
- 位置/证据：
  - `E:/news-insight/app/pipeline.py:883` `LOG.error("分析文章失败 %s: %s", result.article.id, safe_error)` 与 `:895` `LOG.error("落库失败 %s: %s", result.article.id, safe_db_error)`：ERROR 级别直出原始 ID。
  - `E:/news-insight/app/pipeline.py:1038` DEBUG 日志记录 `getattr(art, "id", "")`。
  - `E:/news-insight/app/ingest.py:1723-1727` INFO 日志输出 `ev["article_id"]`。
  - `E:/news-insight/app/pipeline.py:847,882,892` 的 `error_notes` 含原始 `art.id`/`result.article.id`，随后 `pipeline.py:1006-1009` 通过 `db.record_run_finish`（`app/db.py:1679-1691`）写入 `runs.detail`；`/v1/runs` 输出时 `telemetry.sanitize_stored_detail`（`app/telemetry.py:263-274`）仅清洗错误文本而保留 `[A-Za-z0-9_-]{1,64}` 前缀（即仍保留原始 ID）。
- 影响：与 WP10“脱敏日志/不暴露高基数 article ID”的审计 P3 建议不一致；虽非明文口令，稳定哈希 ID 仍可跨日志关联文章。
- 建议：这四处日志统一改用 `telemetry.pseudonym(...)` 或 `article_ref=`；明确 `runs.detail` 是否需要保留原始 ID（若需排障关联，改为伪名并在需要时由受权查询反查），同时把 canary 测试扩展到 pipeline 失败（日志 + `runs.detail`）与 ingest 投影跳过路径。

### S2（中，部署）仓库 `docker-compose.yml` 未透传 WP10 新增环境变量
- 证据：`.env.example:59,87-93` 新增 `INSIGHT_TRUSTED_PROXY_IPS`、`INGEST_SEQ_STATE_RETENTION_DAYS`、`USER_SEARCH_HISTORY_RETENTION_DAYS`、`STAGE_WORKER_HEARTBEAT_RETENTION_DAYS`、`EXTRACTION_SHADOW_RETENTION_DAYS`；`README.md:146-149,452` 与 `AGENTS.md:249` 说明其语义并要求生产 compose 显式透传；但 `E:/news-insight/docker-compose.yml` 的 `environment`（19–170 行）对这 5 个变量 **0 处匹配**（该文件仅在 WP9 加入 `IDEMPOTENCY_TTL_SECONDS`），且无 `env_file`。
- 影响：直接用仓库 compose + `.env` 时，上述变量只存在于 `.env` 而不会进入容器；`INSIGHT_TRUSTED_PROXY_IPS` 未生效（安全默认为空，不会伪造，但功能未启用），保留期也仍用默认值。生产 compose 另行手工透传可规避，但易漏配。
- 建议：在本仓库 compose 增加显式透传（trusted proxy 默认空、保留期使用与 Settings 一致的默认值），或在 README 醒目说明“本仓库 compose 也需手动添加”；生产 compose 的修改仍按授权流程由运维执行（本轮未改）。

### S3（中/低）`/v1/stats/llm`、`/v1/stats/embeddings`、`/v1/runs` 对任意已登录用户开放；修复报告 §6.4 表述不准确
- 证据：`app/main.py:2863-2898` 三个路由未调用 `_require_operator`/`_require_admin`；认证中间件仅要求有效凭据。探针中用普通用户（role=user）Bearer token 请求 `/v1/stats/llm`、`/v1/runs` 均返回 **200**（带 `no-store`）；匿名请求因鉴权中间件为 401。修复报告 §6.4 写“`/v1/stats/*` 详细模型/成本/队列信息仍对管理员或服务 key 开放”，与实现不符。
- 影响：不构成匿名 `/health` 泄露，但普通登录用户可读取 provider/模型/成本/队列和运行详情；若产品/合规期望仅管理员/服务 key 可见，应补授权。README/AGENTS 的鉴权章节只列 `/v1/jobs*` 为管理员/服务 key 专属，因此也可能是有意保留“任意登录可读”。
- 建议：明确策略——若按修复报告口径，则三路由加 `_require_operator` 并补普通用户 403 测试；若维持现状，修正修复报告 §6.4 的表述并在 README 写明认证即可读。

### S4（低）测试覆盖空白（未发现弱化）
- `tests/test_wp10_insight_fix.py:113-150` 只对 login/me/favorites/admin/422 断言 `no-store`；未断言匿名业务 401/403、404/405/413 的 `no-store`，也未断言 `/health`、`/docs`、`/openapi.json` **不带** `no-store`（本次探针已实测通过，建议固化）。
- canary 测试（`:560-654`）只覆盖 db/backfill_industries/news_client 四处；现有残余 S1 的点未纳入测试。
- 代理测试未覆盖畸形 XFF 与 `X-Real-IP` 同时出现且 `X-Real-IP` 由不可信上游提供时的行为（当前安全依赖 Nginx 覆盖头）。
- 建议：为上述边界补轻量断言，避免后续回归；不要求阻塞本轮。

### S5（低）dry-run 打开 WAL 数据库会新建 `-wal`/`-shm` sidecar，与注释“不写入任何字节”不符
- 证据：`app/prune.py:159` 注释称只读预览“不创建、不迁移、不写入任何字节”；本次探针在关闭所有连接后对 WAL 模式库执行 `prune(..., dry_run=True)`，`insight.db` 主文件 SHA-256 不变、行数不变、shadow 文件未删，但目录中新出现 `insight.db-wal` 与 `insight.db-shm`（探针输出 `changed_files: [insight.db-shm, insight.db-wal]`）。
- 影响：无业务数据写入/删除；但严格意义的“零文件系统写入”不成立，且只读挂载目录下 `mode=ro` 打开 WAL 库可能依赖 -shm 存在。生产服务运行时 WAL/SHM 通常已存在，影响很小。
- 建议：修正注释/文档表述为“不修改数据/不迁移”；如确需零文件写入，评估 SQLite `immutable=1` 的并发一致性代价后另行处理，不建议本轮贸然修改。

### S6（低）全局 `user_search_history` 清理缺少 `created_at` 索引
- 证据：`app/db.py:319` 仅有 `idx_search_history_user ON user_search_history(user_id, created_at DESC)`；新增全局清理 `DELETE ... WHERE created_at < ?`（`app/db.py:3071`，及 dry-run 的 `COUNT(*)`）无法利用该索引前导列，将扫描整表；同表还有 `created_at` 排序的每用户清理也仅走 `user_id` 前缀。
- 影响：当前用户/搜索量小（每用户上限 200 条）可忽略；长期多用户下每次启动/批次后 prune 产生全表扫描写放大。
- 建议：增加 `CREATE INDEX IF NOT EXISTS idx_search_history_created ON user_search_history(created_at)`（或与 retention 设计一并评估），并纳入迁移索引清单。

## 7. 残余风险与未验证
1. **生产与部署未验证**：未改/未读生产 `E:/newsdocker/v3` 的 compose/.env/Nginx/DB；未在真实 Nginx/容器内验证 `INSIGHT_TRUSTED_PROXY_IPS` 生效、uvicorn `--forwarded-allow-ips` 与 8020 暴露面；文档要求生产显式配置白名单，当前代码默认安全（不信任转发头）。
2. **账号生命周期未实现**：按任务要求未擅自实现注销/导出/级联删除；`users/preferences/favorites/browse_history` 仍无账号级删除出口，`user_search_history` 已有全局 180d 清理；需产品或法务决策后另立任务（修复报告 §6.1 已列）。
3. **跨服务保留窗口耦合**：crawler `article_outbox` 目前无保留清理；`ingest_article_seq_state` 在 180 天后删除后，若未来启用 outbox 重放且重放超过 180 天的旧事件，可能失去水位幂等保护；启用 outbox 重放前须与 `INGEST_SEQ_STATE_RETENTION_DAYS`/`ingest_events` 联合定窗（修复报告 §6.2 已提示）。
4. **`RETENTION_DAYS=0` 语义变化**：现在仍会清搜索历史/shadow/幂等键（文档与测试一致），若运营以 0 期望“绝对不删任何数据”，需负责人确认保留期默认值与 0 语义。
5. **日志残余**：见 S1；另有部分内部异常日志仍记录异常文本（如 `checklist.py:290`、`tagging.py:278/411/532/730`、`relevance.py:151`、`main.py:784` 的 sqlite 错误文本），修复报告 §6.5 已承认未全面改写，本轮未扩大审计范围逐条判定其是否可能含上游响应片段。
6. **未执行真实外部/性能验证**：未联网/未调用真实 LLM/embedding/模型权重/真实 Nginx/浏览器；未做磁盘满/慢读/长时间维护并发下 prune 的锁竞争/性能测试；`user_search_history` 全表扫描风险见 S6。
7. **生产保留期窗口参数**：`RETENTION_DAYS=90`、`INGEST_SEQ_STATE_RETENTION_DAYS=180`、`USER_SEARCH_HISTORY_RETENTION_DAYS=180`、心跳 7 天、shadow 7 天为代码默认/保守值，仍属修复报告 §6.2 的待负责人批准项。
8. **未审供应链项**：本任务清单聚焦 1–7 项（422/prune/no-store/health/proxy/logs/tests）；修复报告 §5 的镜像/依赖/模型供应链缺口本轮未复核/未验证。

## 8. 最终判定

- **PASS（无 Must；6 项 Should 不阻断，其中 S1/S2/S3 建议在 WP11/发布前确认或收敛）。**
- 证据路径：本报告；独立探针与临时数据 `E:/news/.local/wp10-insight-review/`（仅合成数据，未提交）；相关源码/测试见上文行号。
- 本轮未 commit/push/reset/clean，未修改业务代码/测试/生产配置/生产 DB。
