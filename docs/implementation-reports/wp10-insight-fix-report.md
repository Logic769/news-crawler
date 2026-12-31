# WP10 insight 侧安全/隐私/保留修复报告

- 任务：`tree=tree-3415291689184691` / `tasks=wp10,wp10-retention-privacy,wp10-report` / shared task `task-31`。
- 仓库：`E:\news-insight`；HEAD `2a4c55c`（开工时工作区已有大量未提交变更，已保留；本轮未 commit/push/reset/clean）。
- 审计依据：`E:\news\docs\implementation-reports\wp10-audit-plan.md`（§3-§5、§9）与 `E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`。
- 测试环境：`E:\news-insight\.venv`；所有 pytest/检查都在 Python 进程内清空 `HTTP(S)_PROXY/ALL_PROXY/NO_PROXY`（含大小写与 `NODE_USE_ENV_PROXY`）后运行，隔离 tmp DB，不触生产、不联网、不调用真实 LLM/embedding。
- **是否触碰生产：否。** 未改 `E:\newsdocker\v3`、生产 DB/容器/compose/Nginx、未向生产 API 发请求；仅修改 `E:\news-insight` 代码/测试/文档并写本报告。

## 1. 结论与完成状态

全部 7 项完成（第 7 项供应链按离线约束记录缺口与方案，未改 Dockerfile/镜像）：

1. **M1 422 校验 details 脱敏**：当前基线中 WP9 已把处理器改为只保留 `loc/type/msg`；本轮进一步补敏感字段名遮蔽（`<redacted>`）、敏感字段 msg 固定安全文案、非敏感 msg 清洗与输入回显替换；长密码 canary 回归确认 422 响应不回显输入，并保持 WP9 错误信封/`Cache-Control: no-store`。
2. **M2 保留期**：prune 与 dry-run 同源覆盖 `stage_worker_heartbeats`、`ingest_article_seq_state`、全局 180 天 `user_search_history`、`extraction_shadow` 文件；`idempotency_keys` 既有 WP9 清理保持；受保护行（活跃/新鲜心跳、有保留事件/活跃阶段/当前投影依赖的水位、最近搜索记录、未过期幂等键）保留。账号删除/导出未擅自实现。
3. **认证响应缓存**：所有 `/v1/*` 响应统一 `Cache-Control: no-store`（含 login/me/admin/logout/错误/422 校验响应），由最外层 wire 中间件设置并在重建响应时保留。
4. **`/health` 暴露面**：匿名 `/health` 仅返回 `status/version/llm_enabled/news_source_mode/auth_enabled` 并保持轻量 DB 存活探测；旧详细字段 `llm_kill_switch/llm_metrics/embedding/stage_runtime` 移到需管理员或服务 API key 的 `GET /v1/health/details`（无鉴权本地模式保持开放；30s 聚合缓存保持）。
5. **可信代理 IP/登录限速**：新增显式 `INSIGHT_TRUSTED_PROXY_IPS`（兼容旧别名 `TRUSTED_PROXY_IPS`）IP/CIDR 白名单，默认空=不信任转发头。仅当 `request.client.host` 在可信白名单时才解析 `X-Forwarded-For`（右向左跳过可信代理）或回退 `X-Real-IP`；用于登录失败分桶与 `operation_logs.ip`。已补可信/不可信代理集成测试与 Nginx/uvicorn 部署文档。
6. **日志脱敏**：审计 §4.2 P3 列出的高风险管理日志点（各 backfill、ingest projection、db checklist 损坏、news_client 回退/详情失败、pipeline 缺失正文/清单/通知）改为 `article_ref=<不可逆短哈希>` + 受控错误摘要；不再直出原始 article_id、上游 URL/查询串或异常明细。补 canary 日志测试。
7. **供应链**：按离线约束未改 Dockerfile/未联网下载/未改生产镜像；已记录基础镜像 digest、依赖锁、模型 revision/sha 校验缺口与可执行方案（见 §5）。

## 2. 修改文件

### 代码
- `E:\news-insight\app\main.py`：422 脱敏 helper、`_trusted_proxy_networks`/`_normalize_client_ip`/`_resolve_client_ip`、`_client_ip` 使用可信代理解析、`/health` 拆分、`/v1/health/details`、`Cache-Control`（经 wire）、日志调用点不变。
- `E:\news-insight\app\settings.py`：新增 `trusted_proxy_ips`、`ingest_seq_state_retention_days`、`user_search_history_retention_days`。
- `E:\news-insight\app\wire.py`：所有 `/v1/*` 响应（含异常兜底）设置 `Cache-Control: no-store`，保留既有错误信封与 headers 重建。
- `E:\news-insight\app\db.py`：`prune_user_search_history`、`_retention_cutoff_iso`、`_prune_wp3_wp4_data` 清理心跳与水位、`prune_old_data` 新参数与计数。
- `E:\news-insight\app\prune.py`：prune/dry-run 接入新表与 `metrics`/shadow 清理；`_DRY_RUN_TABLES` 补齐；`RETENTION_DAYS<=0` 时仍清理搜索历史与 shadow 文件；保留 `worker_heartbeats_pruned` 兼容字段。
- `E:\news-insight\app\extraction_shadow.py`：`_prune`/`prune_shadow_files` 支持 `dry_run` 只计数不删文件。
- `E:\news-insight\app\telemetry.py`：新增 `is_sensitive_field_name`（供校验脱敏复用）。
- `E:\news-insight\app\backfill.py`、`backfill_industries.py`、`backfill_relevance.py`、`backfill_value.py`、`ingest.py`、`pipeline.py`、`news_client.py`：高风险管理日志改为 `article_ref` 伪名/安全错误摘要；`news_client` 上游错误不再记录原始 URL/响应明细；`pipeline` 缺失正文日志同步收敛。
- `E:\news-insight\app\news_client.py`（导入整理）及 `app\db.py`（新增 telemetry 导入）。

### 测试
- 新增 `E:\news-insight\tests\test_wp10_insight_fix.py`（11 项）：422 长密码 canary 与敏感字段遮蔽、no-store 头、保留期 dry-run/真删一致与活跃保护、`RETENTION_DAYS=0` 独立清理、`/health` 最小化与 `/v1/health/details` 鉴权/权限、可信代理 IP 解析矩阵、可信代理分桶/审计 IP、不可信伪造头被忽略、日志 canary、可信代理 env 解析。
- 更新 `tests/test_wp10_security.py`、`tests/test_wp2_observability.py`、`tests/test_wp3_resilience.py`、`tests/test_wp3_review_fixes.py`、`tests/test_wp1_recovery_visibility.py`：健康详情改走 `/v1/health/details`；保留旧 `/health` 最小响应断言。

### 文档
- `E:\news-insight\README.md`：`/health` 与 `/v1/health/details` 说明、保留期新变量、`no-store`、可信代理/Nginx/uvicorn `--forwarded-allow-ips` 部署要求（含禁止 `*`、8020 不直接暴露、compose 需显式透传变量）。
- `E:\news-insight\AGENTS.md`：同步 API 表、关键语义、Docker 部署、WP10 记录。
- `E:\news-insight\.env.example`：新增 `INSIGHT_TRUSTED_PROXY_IPS`、`INGEST_SEQ_STATE_RETENTION_DAYS`、`USER_SEARCH_HISTORY_RETENTION_DAYS`、`STAGE_WORKER_HEARTBEAT_RETENTION_DAYS`、`EXTRACTION_SHADOW_RETENTION_DAYS`。
- 本报告：`E:\news\docs\implementation-reports\wp10-insight-fix-report.md`。

## 3. 复现、实现细节与测试证据

### 3.1 422 脱敏（M1）
- 开工读取时 `app/main.py` 的 `validation_handler` 已是 WP9 后的白名单 `loc/msg/type`；本轮仍按要求加固：敏感字段名判定覆盖 `password/current_password/new_password/token/api_key/secret/cookie/authorization/credential` 等，`loc` 中敏感段替换为 `<redacted>`，对敏感字段 `msg` 统一为「敏感字段校验失败」，非敏感 `msg` 走 `telemetry.redact_text` 并把 echo 的 input 标量替换为 `<redacted>`。
- 回归测试：`tests/test_wp10_insight_fix.py::test_validation_error_redacts_long_password_canary_and_keeps_wp9_envelope` 提交长度超过 200 的合成密码 canary，断言 HTTP 422、业务码 42201、`details == error.details`、details 仅 `loc/type/msg` 三键、无 canary/`input`/`ctx`、敏感字段 loc 为 `["body","<redacted>"]`、响应带 `no-store`。既有无鉴权/错误信封测试保持通过。

### 3.2 保留期（M2）
- `stage_worker_heartbeats`：删除条件 `COALESCE(stopped_at, heartbeat_at) < cutoff`（默认保留 7 天，`STAGE_WORKER_HEARTBEAT_RETENTION_DAYS`）；新鲜心跳/活跃 worker 保留。dry-run 与真删共用 `_prune_wp3_wp4_data` 计数。
- `ingest_article_seq_state`：默认设置 180 天，实际窗口 `max(RETENTION_DAYS, INGEST_SEQ_STATE_RETENTION_DAYS)`；删除前检查同一 `(namespace, article_id)` 仍存在未被 prune 的 `ingest_events`、存在 `queued/running/retryable` 阶段或仍存在保留期内的 `analyzed_articles` 投影则保护；dry-run 使用与真删相同的 `ingest_events` cutoff 语义，避免旧事件先删后水位可删但预览不一致。
- `user_search_history`：新增全局按 `created_at < now - 180d` 清理（`USER_SEARCH_HISTORY_RETENTION_DAYS` 默认 180），不依赖用户再次搜索；`RETENTION_DAYS<=0` 保留文章时仍清理该隐私表（与既有每用户写入清理语义一致）。
- `extraction_shadow`：`prune_shadow_files(..., dry_run=...)`；dry-run 只统计不 unlink；`prune`/dry-run 无论 `RETENTION_DAYS` 是否为 0 都覆盖，独立于文章保留期；保留未来/未过期日期文件与非匹配文件名。
- `idempotency_keys`：既有 WP9 `cleanup_expired` 保持，dry-run/真删计数一致；测试覆盖过期行删除、未过期保留。
- 测试 `test_prune_dry_run_and_real_cover_new_retention_targets`：dry-run 计数 `stage_worker_heartbeats=2, ingest_article_seq_state=2, user_search_history=2, extraction_shadow_files_pruned=1, idempotency_keys_pruned=1`，真删计数一致；验证受保护行（fresh-active/fresh-stopped、retained-event/active-stage/current-article/recent 水位、2 条近期搜索、live idempotency、future shadow）保留，dry-run 不改库/不删文件。`test_retention_zero_still_cleans_silent_search_history_and_shadow` 覆盖 `days=0` 独立清理且文章/旧心跳保留。

### 3.3 `/health` 与缓存头
- `/health` 现在每次仅做一次 `SELECT 1 FROM analyzed_articles LIMIT 1` 存活探测，返回固定 5 个字段；不再触发 `collect_llm_stats`/embedding 聚合；Docker `HEALTHCHECK` 与基准脚本仍请求 `/health`，返回 200 兼容。
- `/v1/health/details` 走 auth middleware + `_require_operator`，返回 `{"data": {旧 /health 兼容字段}}`，保留 30 秒进程内聚合缓存；无鉴权本地模式按 `_require_operator` 既有语义开放。
- `wire.UnifiedResponseMiddleware` 对 `/v1/*` 响应（含 auth 中间件直接返回的 401/403、wire 异常兜底、错误重建与成功包装）统一加 `Cache-Control: no-store`。
- 测试：`test_health_is_minimal_anonymous_and_details_requires_operator` 断言匿名健康字段集合、`llm_metrics/embedding/stage_runtime/llm_kill_switch` 不在公开响应；匿名 details=401、普通用户=403、服务 key=200 且无 key/DB 路径/上游地址；`test_v1_auth_and_sensitive_responses_have_no_store` 覆盖登录失败/成功、me、favorites、admin、422 与未登录业务 401；`test_wp10_security.py` 缓存测试断言 `/health` 不调用聚合、两次 details 只聚合一次。

### 3.4 可信代理与登录限速
- `settings.trusted_proxy_ips` 支持 `INSIGHT_TRUSTED_PROXY_IPS` / `TRUSTED_PROXY_IPS`（IP 或 CIDR，逗号分隔；非法项仅告警并忽略）；默认空。
- `_resolve_client_ip(peer, headers, trusted_entries)`：peer 不在白名单直接返回 peer（忽略 `X-Forwarded-For`/`X-Real-IP`）；peer 在名单时解析 XFF，右向左跳过可信代理返回第一个不可信地址；XFF 缺失/畸形回退 `X-Real-IP`，再回退 peer；`_client_ip` 接入登录限速查询与 `_audit` 写入 `operation_logs.ip`。
- 测试：`test_resolve_client_ip_only_trusts_configured_proxies` 覆盖默认不信任、可信代理右向左、伪造左侧条目、可信链、X-Real-IP 回退、畸形头回退；集成测试用 `TestClient(client=(...))` 验证可信代理下不同真实 IP 分桶（IP1 第二次 429、IP2 仍 401）且审计 IP 为真实 IP；不可信 peer 下不同伪造头仍共享 peer 桶（第二次 429）且审计 IP 仅 peer。
- 部署文档（README/AGENTS/.env.example）说明：生产 Docker compose 显式 environment 需透传新变量；Nginx 设置 `X-Real-IP $remote_addr` 与 `X-Forwarded-For $proxy_add_x_forwarded_for`；uvicorn 可选 `--forwarded-allow-ips <Nginx IP/CIDR>` 或 `FORWARDED_ALLOW_IPS`，禁止 `*`；8020 不得直接暴露。**本轮未改生产配置或 Nginx 模板。**

### 3.5 日志脱敏
- 新增 `telemetry.is_sensitive_field_name`；高风险管理日志点改 `article_ref=%s`（`telemetry.pseudonym` 16 位不可逆短哈希），异常改用 `safe_error_summary`（`UpstreamError` 映射受控短语、其它仅类名）或 `type(exc).__name__`，不再带堆栈/原始异常文本。
- 测试 `test_logs_use_article_ref_and_redact_upstream_details` 使用合成 article_id canary、含 token 的 URL canary 与异常 canary，覆盖 `db.get_checklist`、`backfill_industries` 失败、`NewsClient.list_articles` 回退、`hydrate_bodies` 详情失败日志，断言 raw article_id/URL/token 不出现在日志且伪名出现。

## 4. 实际运行命令与结果

所有 pytest/检查命令均在 `E:\news-insight` 下用 `.venv\Scripts\python.exe`，并在 Python 进程内清除代理变量后执行（避免 `NO_PROXY=[::1]` 触发 httpx 解析失败）：

```python
import os, subprocess
for k in ('HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY',
          'http_proxy','https_proxy','no_proxy','all_proxy','NODE_USE_ENV_PROXY'):
    os.environ.pop(k, None)
```

| 检查 | 命令要点 | 实际结果 |
| --- | --- | --- |
| 开工基线定向测试 | `pytest tests/test_wp10_security.py tests/test_wp9_error_envelope.py tests/test_wp9_idempotency.py tests/test_jobs_prune.py tests/test_wp2_observability.py` | **69 passed in 28.61s** |
| 新增/相关定向测试 | `pytest tests/test_wp10_insight_fix.py tests/test_wp10_security.py tests/test_wp9_error_envelope.py` 等 | **88 passed in 43.56s**（首轮相关子集）；最终新增/相关合集 **42 passed in 15.95s**（含最终修正后 test_wp10 三个文件） |
| 全量 pytest | `python -X utf8 -c "...清代理...; pytest.main(['-q','-p','no:cacheprovider'])"` | **1070 passed, 1 warning in 241.05s (0:04:01)**；基线 1059 + 新增 11；唯一 warning 为既有 `test_wp3_resilience.py` 子进程 reader 线程 UnicodeDecodeError 警告，与本改动无关 |
| ruff | `python -m ruff check .` | **All checks passed!** |
| mypy | `python -m mypy` | **Success: no issues found in 82 source files** |
| YAML lint | `python tools/yaml_lint.py` | **all 2 YAML files parsed** |

补充：开工时运行 69 项基线定向用例全通过；`main.py` 已有 WP9 的 `loc/type/msg` 白名单（与本轮新增长密码 canary 断言一致）。实现过程中发现并修正了一处 `pipeline.py` 日志改动缩进（ruff 立即捕获），最终全量/静态检查均通过。

## 5. 供应链缺口与离线方案（第 7 项，未改镜像）

### 5.1 当前证据（只读检查）
- `E:\news-insight\Dockerfile:2`：`FROM python:3.12-slim` **未固定 digest**；`Dockerfile:28-29` 在构建期 `pip install ".[models]"` 并从 `HF_ENDPOINT`（默认 `https://hf-mirror.com`）执行 `python -m app download-models`。
- 依赖：`pyproject.toml` 仅 `fastembed==0.10.0` 精确锁版本；`fastapi/uvicorn/httpx/pydantic/numpy` 为范围约束；仓库无 `uv.lock`、`requirements*.txt`、`constraints.txt`，无 wheel hash，`pip install` 未用 `--require-hashes`。
- 模型：`app/backfill_embeddings.py::download_models` 调用 `TextEmbedding(model_name=..., cache_dir=..., threads=...)` / `TextCrossEncoder(...)`，**未把 revision 传给 fastembed 下载调用**；`LOCAL_EMBED_REVISION/LOCAL_RERANK_REVISION/LOCAL_EMBED_SHA256/LOCAL_RERANK_SHA256` 仅写入 `MODEL_MANIFEST.json` 作为记录，未在下载/构建/`model_runtime.load()` 阶段强制校验权重文件哈希。`app/model_runtime.py` 运行期 `local_files_only=True` 不联网，但不校验权重完整性。
- 无 SBOM、许可证清单、CVE/SCA 扫描；当前离线环境无真实 digest/权重哈希/网络，无法安全补齐锁文件或修改生产镜像。

### 5.2 待办方案（需负责人/发布流程批准后执行）
1. **固定基础镜像**：从受信构建环境解析并写入 `FROM python:3.12-slim@sha256:<digest>`（与 news 镜像一致做法）；CI 校验 digest 非浮动 tag。
2. **依赖锁定**：离线/受控环境导出 `uv.lock` 或 hashed `requirements.lock`/`constraints.txt`（固定所有传递依赖 + wheel sha256），镜像改用 `uv sync --frozen` 或 `pip install --require-hashes`；CI 增加依赖漂移/未锁失败检查。
3. **模型供应链**：构建期改为只拉取受控离线权重包（记录来源 URL/revision/文件级 sha256/许可证），`download-models` 传 revision 并在构建后校验；`model_runtime.load()` 读取 manifest 校验权重文件哈希，失败 fail-closed；未在允许清单的新模型不得入镜像。
4. **SBOM/许可证/SCA**：为 Python 镜像生成 CycloneDX/SPDX SBOM 与许可证清单，CI 离线/受控库执行漏洞与高危策略；补齐 base deps 的许可审视。
5. **发布验收**：同一 commit 两次构建 wheel 集合/版本一致；篡改任一权重文件时构建或加载失败；manifest 可复现；本项未在离线会话中执行。

## 6. 残余风险、待决策/待授权项

1. **账号删除/导出与用户数据生命周期**：按任务要求未擅自实现；`users/user_preferences/favorites/browse_history` 的注销、导出、级联删除策略需产品/法务决定后另立任务（`user_search_history` 已有用户单条/清空接口与本次全局 180d 清理）。
2. **保留期窗口默认值需负责人批准**：现有 `RETENTION_DAYS=90`、新增 `INGEST_SEQ_STATE_RETENTION_DAYS=180`、`USER_SEARCH_HISTORY_RETENTION_DAYS=180`、`STAGE_WORKER_HEARTBEAT_RETENTION_DAYS=7`、`EXTRACTION_SHADOW_RETENTION_DAYS=7` 为代码默认/保守值；`RETENTION_DAYS<=0` 时文章/seq/心跳保持「全保留」语义，搜索历史/shadow 文件/idempotency 仍独立清理。crawler 侧 `article_outbox`/crawl_runs/trash 保留仍未实现，启用 outbox 重放前需与 `INGEST_SEQ_STATE_RETENTION_DAYS` 对齐。
3. **可信代理部署生效条件**：代码默认不信任任何转发头；生产/隔离部署需由授权运维在运行配置中显式设置 `INSIGHT_TRUSTED_PROXY_IPS`（以及可选 uvicorn `--forwarded-allow-ips`），并确认 Nginx 覆盖头、8020 不直连公网。未改生产 compose/`.env`/Nginx；若运维只配了 uvicorn 而应用 peer 不在白名单，仍按安全默认回退 peer。
4. **`/v1/health/details` 与 `/v1/stats/*`**：详细模型/成本/队列信息仍对管理员或服务 key 开放（无鉴权本地模式保持开放是既有测试/本地使用契约）；如需更细粒度 RBAC 或对服务 key 隐藏 provider 细节，需后续授权设计。
5. **日志残余**：本轮收敛了审计 P3 的 raw article_id/URL/异常明细高风险点；仍有少量低风险内部异常日志（如 schema/路由/LLM 客户端错误文本）与管理员 `admin/sites` 代理返回的 `UpstreamError` 详情（审计 P6）未在本任务范围全面改写；建议后续统一日志过滤器/错误映射并做日志保留策略。
6. **测试范围**：仅隔离 tmp DB/TestClient/假模型，无真实外网/Nginx/容器/真实模型权重/生产数据验证；全量 pytest 的 1 个 warning 为既有测试子进程解码告警，不视为本改动引入。
7. **供应链**：见 §5；未改 Dockerfile/镜像/依赖锁，仅记录缺口与方案，需联网/受控构建环境与负责人批准后实施。

## 7. 交接状态

- 实现、新增/更新测试、文档与报告均已完成；未 commit/push、未改生产。
- 全量门禁：**pytest 1070 passed (1 unrelated warning)**；**ruff All checks passed**；**mypy no issues in 82 source files**；**yaml 2 files parsed**。
- 建议 lead 复核本报告 §6 的待批准项（保留窗口、部署白名单、账号生命周期、供应链）后再进入 WP11 汇总。
