# WP10 安全修复报告（task-54）

- 任务：`task-54`（tree `tree-beec32e3d5753222`，WP10 Must-fix 修复）
- 完成时点：2026-12-31 03:34（Asia/Shanghai）
- 依据：`E:\news\docs\implementation-reports\wp10-audit.md`、`E:\news\regression\test_wp10_security.py`、`E:\news-insight\tests\test_wp10_security.py`
- 约束遵守：未执行 git commit/push/stash/reset/clean；未修改生产 `E:\newsdocker\v3`、生产 DB 或真实 `.env`；未回显密钥/正文/个人信息；未新增外部依赖；未下载模型；保留其他 WP 未提交改动；未改动 `input_budget.py`/`stage_cache.py`/`query_cache.py`，`settings.py` 仅追加模型供应链字段。

## 1. 修复清单

### M1 保留期（`E:\news-insight\app\db.py`、`app/prune.py`）

- `prune_old_data` 新增 `_prune_wp3_wp4_data()`，与既有清理处于同一事务；`prune.py::_DRY_RUN_TABLES` 同步补齐新表，dry-run 计数与真实删除同源。
- `analysis_article_inputs`：按 `updated_at/created_at < cutoff` 删除完整正文/标题/URL 快照；保护（a）当前投影仍存在的 `analyzed_articles` 对应 `(article_id, content_hash, hash_version)`，（b）活跃阶段（`queued`/`running`/`retryable`）所属 generation。
- `analysis_stage_runs`：仅删除终态（非活跃）且超期、且不属于当前投影 generation 的行；`analysis_stage_results` 仅删除超期且不再被任何保留阶段引用的行。
- `ingest_events`：仅删除超期且不被当前投影或活跃/保留阶段引用的行。
- `analysis_runs`：仅删除终态、超期、未被活跃 `analysis_jobs` 或任何保留阶段引用的 run。
- `operation_logs`：按保留期硬删除；`sessions`：过期（`expires_at <= now`）或已撤销（`revoked_at` 非空）立即删除。
- 说明：news 侧 `article_outbox`/`crawl_runs`/`archive_trash` 本轮未加自动清理（见第 4 节评估）。

### M2/S1 脱敏（`E:\news-insight\app\telemetry.py`、`E:\news\analysis_contract.py`）

- insight `redact_text`：先脱 `Authorization`/`Proxy-Authorization` 头（整值，含 `Bearer`/`Basic`/`token` 前缀），再单独脱 `bearer <token>`，最后按键值对脱敏；键值支持双/单引号包裹、包含空格的 secret，并补 `id_token`/`session_id`/`passwd` 等键。`_KEYLIKE_RE` 继续脱独立 `sk-` key；`settings` 精确值替换保留。
- crawler `sanitize_error_summary`：键值正则支持引号包裹含空格值（含未闭合引号），新增独立 `sk-` key 脱敏；保留原有 header/URL/多行语义。
- 新增/更新测试均使用假值，不回显真实 secret。

### M3 权限升级（`E:\news-insight\app\main.py`、`E:\insight-web\*`）

- 后端认证中间件：
  - `Authorization: Bearer <token>`：token 精确等于服务 key 时按旧兼容视为 `api_key`；否则只接受有效用户会话；无效/过期 Bearer **直接 401**，不再回落 `X-API-Key`、匿名或服务 principal。
  - 无 Bearer 时才读取 `X-API-Key`，仅精确匹配服务 key 才置 `auth_kind=api_key`；服务 key 比较改用 `secrets.compare_digest`。
  - `_require_admin`/`_require_operator`/`_require_service` 维持按明确 principal 判定：有效服务 key 可服务级访问；管理员用户可管理端点；普通用户不可越权；无鉴权本地模式保持旧行为。
- Nginx `deploy/nginx.conf.template`：`map "$http_authorization:$http_x_api_key" ...` 仅在既无 `Authorization` 又无 `X-API-Key` 时回落 `INSIGHT_API_KEY`，客户端显式 `X-API-Key` 始终透传；带 `Authorization` 的请求不再被注入服务 key。
- `E:\insight-web\docker-compose.yml`：`INSIGHT_API_KEY: ${WEB_INSIGHT_API_KEY:-}`（默认空，不再复用后端 `INSIGHT_API_KEY`）；README 与环境变量表同步说明。
- `tests/nginxTemplate.spec.ts` 更新模板/渲染断言，并新增 compose 默认值断言。

### M4 jobs 鉴权（`E:\news-insight\app\main.py`）

- `GET /v1/jobs` 与 `GET /v1/jobs/{job_id}` 增加 `_require_operator(request)`：管理员或有效服务 key 可读，普通登录用户 403，无鉴权本地模式保持开放；`POST /v1/jobs` 与 `resume` 原有同等限制不变。

### Should 项

- S2：新增全局请求体上限中间件（`MAX_BODY_BYTES=8MiB`，Content-Length 预检 + 流式计数双检查，超限 413）；未认证 `/v1/auth/login` 9MiB 请求现返回 413。
- S3：`GET /health` 的 24h 遥测聚合改为 30 秒进程内缓存；每次请求仍执行轻量 DB 存活探测，仅缓存聚合结果。
- S4：`app/html_sanitize.py::_safe_url` 拒绝包含 `<0x20` 或 `0x7f` 控制字符的 URL 属性；与 news 侧剥离控制字符行为一致。
- S5（部分）：`operation_logs` 按保留期清理、过期/撤销 `sessions` 清理（见 M1）。
- S6：新增 `LOCAL_EMBED_REVISION`/`LOCAL_RERANK_REVISION`/`LOCAL_EMBED_SHA256`/`LOCAL_RERANK_SHA256` 配置；`download-models` 写入 `MODEL_MANIFEST.json` 并回显字段（不触发额外下载）；Dockerfile/compose build args/.env.example/README/AGENTS 同步。
- S8（部分）：insight 服务 key 比较改为恒定时间。

## 2. 去 xfail / expectedFailure 清单

`E:\news-insight\tests\test_wp10_security.py`（9 项全部去标记，真实通过）：
1. `test_redact_text_redacts_authorization_bearer_token`
2. `test_redact_text_redacts_quoted_secret_with_space`
3. `test_html_sanitizer_strips_control_chars_from_url_attributes`
4. `test_prune_deletes_article_input_snapshots`
5. `test_prune_deletes_wp3_wp4_stage_metadata`
6. `test_prune_deletes_old_audit_logs_and_expired_sessions`
7. `test_jobs_list_requires_operator`
8. `test_invalid_bearer_does_not_escalate_to_service_key`
9. `test_login_rejects_oversized_body_with_413`

`E:\news\regression\test_wp10_security.py`（2 项去 `@unittest.expectedFailure`）：`test_quoted_secret_with_space_is_not_partially_leaked`、`test_standalone_provider_key_is_redacted`。

新增回归：insight 4 项（active 阶段/当前投影保留与 dry-run 一致性、错误 key/无效 Bearer 401、普通用户/管理员/服务 key 越权矩阵、health 缓存只聚合一次）；news 1 项（Proxy-Authorization 与含空格单引号 secret）。

## 3. 门禁真实结果

- 代理变量清理：测试均在清除全部大小写代理变量后运行（Python 侧 pop `*proxy*` 并显式传入干净 env；本机存在大小写重复代理环境变量，纯 shell clear 不彻底）。
- insight：`pytest -q -p no:cacheprovider` => **838 passed**（142.08s）；`ruff check app tests tools` => All checks passed；`mypy` => Success: no issues found in 66 source files；`python tools/yaml_lint.py` => all 2 YAML files parsed。
- news：`compileall` 通过；`unittest discover -s regression -t . -p "test_*.py"` => **Ran 606 tests / OK (skipped=1)**；`smoke_test.py` => SMOKE TEST PASSED；`api_smoke.py` => API SMOKE TEST PASSED；`ruff check .` => All checks passed；`mypy` => Success: no issues found in 81 source files。
- insight-web：`npm test` => **31 test files / 457 tests passed**；`npx eslint . --ext .ts,.vue`（无 --fix，避免改动其他 WP 文件）=> exit 0；`npm run build` => 成功（vue-tsc + vite build）。
- 定向 WP10 测试：insight `tests/test_wp10_security.py` 18 passed；news `regression.test_wp10_security` 5 tests OK。

## 4. 未完成 / 评估说明

- news 侧 `article_outbox`/`crawl_runs`/`archive_trash` 未加自动清理：`article_outbox` 兼作增量游标（删除旧事件会让落后游标无法重放，需配套游标窗口/归档设计）；`crawl_runs`/`crawl_run_sources` 是审计/排障账本且目前无独立保留期配置；`archive_trash` 与 `backups/sources_local_*` 需要运维确认取证/回滚保留要求后再做轮转。本轮按「可做则做并说明」保留现状并在 README/AGENTS 记录评估结论。
- S6：revision/校验和已进入配置、构建参数与 `MODEL_MANIFEST.json`，但 fastembed 下载调用本身未绑定上游 commit/未强制校验权重文件哈希（需上游支持或新增外部工具/依赖，且约束禁止下载验证），仍建议在受信构建流水线中固定 revision 并核对清单。
- S7：本地 gitignored `.env` 内真实形态密钥未改动（禁止改 `.env`），仍建议负责人确认权限/备份范围并按流程轮换。
- S8 剩余低风险项未改：news `admin/sites` 读取异常直接返回 `str(exc)`、news API 归档响应未统一补 `X-Content-Type-Options` 等；不影响本次 Must 验收。
- 未执行真实外网/真实付费 LLM/真实模型下载/真实浏览器/真机验证（约束禁止）。

## 5. 复核整改（task-57，2026-12-31 03:55）

复核报告：`E:\news\docs\implementation-reports\wp10-review.md`（CHANGES REQUIRED）。已修复三项 Must 与可行 Should：

- **Must1 Nginx 语法**：删除 `deploy/nginx.conf.template` 中多余孤立 `}`（修复后 `{`/`}` 17/17，顶层块 4 个）；`tests/nginxTemplate.spec.ts` 新增渲染后配置的引号/注释感知花括号平衡与顶层块数量检查（孤立 `}` 会抛错），保留并强化 map 注入逻辑断言（仅 `~^:$` 即无 Authorization 且无 X-API-Key 时回落 `INSIGHT_API_KEY`，客户端 X-API-Key 透传；带 Authorization 不注入；compose 默认 `WEB_INSIGHT_API_KEY` 为空）。
- **Must2 脱敏全覆盖**：`analysis_contract.sanitize_error_summary` 与 `telemetry.redact_text` 的敏感 key 正则支持 JSON/Python dict 引号键（单/双引号、含空格值）并新增 `x-api-key/api_key/password/...` 通用匹配；insight 的 `Authorization`/`Proxy-Authorization` 整头脱敏覆盖 Digest/Basic 等参数列表与 `response="..."` 后续参数（`Authorization: Bearer "u", response=...` 整行截断）；单独 bearer/basic 正则不再吞掉 JSON 闭合引号/括号。两仓库均补合成 canary 回归（JSON、单/双引号 dict、Proxy-Authorization、参数化 Authorization），不包含真实 secret。
- **Must3 分块/大请求 413**：用纯 ASGI `_BodyLimitMiddleware` 替换 BaseHTTPMiddleware 版本：在路由解析前累计 body 字节，`Content-Length` 超 8MiB 直接快拒；chunked 流式读取超限时在 ASGI 层直接发送 413 JSON 响应并丢弃下游后续输出/异常（不再被 FastAPI body 解析映射为 400，也不会在 ingest 异步流中变成 ExceptionGroup/500），经 wire 中间件统一包为 `{"code":41301,...}` 信封。8MiB 边界放行；`/v1/auth/login` 与 `/v1/ingest/articles` 的 Content-Length 9MiB 与 chunked 9MiB 均返回 413；补边界/流式回归测试。
- **Should**：`html_sanitize._safe_url` 在任何片段/空值短路之前先拒绝控制字符（`href="#\x00x"` 不再保留）；`_api_key_ok` 将 candidate/expected 编码 UTF-8 后 `secrets.compare_digest`，非 ASCII 服务 key/非法 header 不再 TypeError→500（返回 401）；S6 已记录 `MODEL_MANIFEST.json` 字段并在报告/文档说明 revision/sha256 仅记录、未在 fastembed 下载中强制绑定和校验实际权重（残余供应链风险）。
- **本轮门禁（清代理）**：insight `pytest` **843 passed**；ruff、mypy（69 source files）、yaml lint 通过；news compileall、unittest **607 tests OK (skipped=1)**、smoke_test、api_smoke、ruff、mypy 通过；insight-web `npm test` **31 files / 458 tests passed**、eslint（无 `--fix`）、`npm run build` 通过；定向 `tests/test_wp10_security.py` 23 passed、news WP10 6 tests OK。
- **仍保留的残余项**：news 侧 `article_outbox`/`crawl_runs`/`archive_trash` 自动轮转未加（需业务确认游标/取证保留策略）；S6 revision/sha256 未强制校验实际权重；S7 本地 `.env` 未触碰；S8 两项 news 低风险未改。

