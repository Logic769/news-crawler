# WP10 独立复核报告（task-55）

- 任务：`task-55`（tree `tree-beec32e3d5753222`）；复核对象：`wp10-fix-report.md`（task-54）与工作区当前改动。
- 复核时点：2026-12-31 03:34–03:47（Asia/Shanghai）。
- 仓库 HEAD：`E:\news` `ab3f4fd`；`E:\news-insight` `2a4c55c`；`E:\insight-web` `397533e`；`E:\androidapp` `97fbf75`。
- 复核方式：只读审查 + 独立合成探针（临时 DB/临时目录/本地 TestClient，不触外网/不下载模型/不调用真实 LLM/不启动真机浏览器/不触生产）。
- 约束遵守：未修改任何代码、既有测试、生产目录/DB/`.env`；未 git commit/push/stash/reset/clean；未回显真实 secret（探针使用合成 canary 值）。本文件为唯一写入交付；复核用临时探针脚本、日志与 `insight-web/dist` 构建产物已清理。

## 0. 结论：CHANGES REQUIRED

WP10 的 M1（保留期）、M4（jobs 鉴权）以及 M3 的后端鉴权逻辑、S3 健康缓存、S6 清单字段均按预期修复，原 xfail/expectedFailure 已全部移除并真实通过，全部既有门禁通过。

但发现 **3 个需要修复的阻断/高优先级问题**（其中 1 个是本次修复引入的部署阻断回归）：
1. **Nginx 模板多了一个 `}`，模板本身语法非法（Must-fix 回归）**：`E:\insight-web\deploy\nginx.conf.template:22` 存在多余的 `}`（全文 `{` 17 个、`}` 18 个）。`npm test` 的 nginx 模板测试未校验括号平衡，因此仍通过；实际容器加载 Nginx 配置会因 unexpected "}" 启动失败。
2. **M2 脱敏仍有可复现泄漏（Must-fix 未闭环）**：crawler `analysis_contract.sanitize_error_summary` 对 JSON/字典引号键完全失效（如 `{"api_key": "<SYNTHETIC_SECRET>"}`、`{"password": "<SYNTHETIC_SECRET>"}`、`{"X-API-Key": "<SYNTHETIC_SECRET>"}`、单引号 dict repr 均原样保留 secret）；insight `telemetry.redact_text` 对单引号 dict 键（`{'password': '...'}`、`{'api_key': '...'}`）及 `Proxy-Authorization: Basic` 的 dict repr 泄漏，对 Digest Authorization 的 `response="..."` 只脱敏首词后泄漏其余值。
3. **S2 流式 body 上限未返回 413（Should/Must 修复不完整）**：带 `Content-Length` 的 >8MiB 请求返回 413，但无 `Content-Length` 的分块（chunked）请求：`/v1/auth/login` 9MiB 返回 **400**（`There was an error parsing the body`），`/v1/ingest/articles` 9MiB 返回 **500**（未处理 `ExceptionGroup`），与修复报告“流式计数双检查，超限 413”不符。

因此不能给 PASS；建议修复上述 3 项并补对应回归测试后再复核。其余残余风险见第 5 节。

## 1. M1 保留期复核（PASS）

代码审查：`E:\news-insight\app\db.py:2550-2685` 新增 `_prune_wp3_wp4_data()`，`db.py:2876` 在同一事务内调用；`prune.py:74-95` 的 `_DRY_RUN_TABLES` 已补齐新表；dry-run 使用只读连接且 helper 仅执行 SELECT。

独立探针（临时 DB，合成矩阵：旧 article/inputs/stage/results/events/runs、当前投影、fresh stage、active queued/running/retryable、active job 引用的 run、free run、旧/新 operation_logs、expired/revoked/live sessions）实际输出：
```text
DRY_NO_WRITE True
DRY_EQ_REAL True dry_keys 24 real_keys 24
inputs ['a-active:h-active', 'a-cur:h-cur', 'a-freshstage:h-freshstage', 'a-old:h-old']
stages ['k-active', 'k-cur', 'k-fresh', 'k-queued', 'k-running']
results ['k-active', 'k-cur', 'k-fresh', 'k-queued', 'k-running']
events ['e-active', 'e-cur', 'e-fresh', 'e-old']
runs ['r-job', 'r-old', 'r-running', 'r-stage']
oplogs ['fresh']
sessions ['live']
jobs ['job-active']
```
解读：旧未引用 generation/run/event/日志被删；当前投影（a-cur/a-freshstage）、活跃阶段（k-active/k-queued/k-running）及其 generation 的输入/事件、被活跃 job 引用的 run 保留；`a-old` 输入/事件因仍被 active 阶段引用而保留（符合“活跃阶段保护”设计）；dry-run 不改库且计数与真删一致；过期/撤销 session 删除、有效 session 保留；旧审计日志删除、新日志保留。

测试复核：`tests/test_wp10_security.py` 原 3 个 prune xfail 已去标记并真实通过；新增 `test_prune_keeps_active_stages_and_current_projection` 通过。结论 **PASS**。

## 2. M2 脱敏复核（CHANGES REQUIRED）

### 2.1 已通过的部分（独立合成探针）

- insight `telemetry.redact_text`：`Authorization: Bearer <tok>`、`authorization: bearer <tok>`、`AUTHORIZATION: BEARER <tok>`、`Proxy-Authorization: Basic <tok>`、`Authorization: token <tok>`、多行 Authorization、`password="<secret> with spaces"`、`password='<secret> with spaces'`、`api_key: "<secret> with spaces"`、双引号 JSON `{"password": "<secret> with spaces"}`、`{"Authorization": "Bearer <tok>"}`、`id_token/session_id/passwd`、URL 凭据、独立 `sk-` key、未闭合引号，均不含合成 canary。
- `sanitize_stored_error` / `sanitize_stored_detail` 对上述已覆盖格式未泄漏。
- crawler `analysis_contract.sanitize_error_summary`：标准 header（含大小写/Proxy-Authorization/Basic/multiline）、带空格单/双引号值、未闭合引号、`id_token/session_id/passwd`、URL、独立 `sk-` 均不含 canary。
- API/DB 端到端：插入含合成 canary 的 `analysis_jobs.error`（`JobQueueFull: password="<canary> with space"`）与 `runs.detail`（`UpstreamError: Authorization: Bearer <canary>`），以服务 key 读取 `/v1/jobs/{id}`、`/v1/runs`，响应均不含 canary（`api job leak? False run leak? False`）。
- 原 `test_redact_text_redacts_authorization_bearer_token`、`test_redact_text_redacts_quoted_secret_with_space` 及 news 两个 expectedFailure 已去标记并真实通过。

### 2.2 仍存在的可复现泄漏（阻断）

探针（合成 canary，非真实 secret）实际输出（`LEAK` 表示 canary 仍在输出中）：
```text
# crawler analysis_contract.sanitize_error_summary
LEAK '{"api_key": "<canary>"}' => '{"api_key": "<canary>"}'
LEAK '{"password": "<canary>"}' => '{"password": "<canary>"}'
LEAK '{"X-API-Key": "<canary>"}' => '{"X-API-Key": "<canary>"}'
LEAK "{'api_key': '<canary>'}" => "{'api_key': '<canary>'}"
LEAK "{'password': '<canary>'}" => "{'password': '<canary>'}"
# insight app.telemetry.redact_text
LEAK "{'api_key': '<canary>'}" => "{'api_key': '<canary>'}"
LEAK "{'password': '<canary>'}" => "{'password': '<canary>'}"
LEAK "{'password': '<canary> with spaces'}" => "{'password': '<canary> with spaces'}"
LEAK "{'Proxy-Authorization': 'Basic <canary>'}" => "{'Proxy-Authorization': 'Basic <canary>'}"
LEAK 'Authorization: Digest username="u", response="<canary>"' => 'Authorization: [REDACTED] username="u", response="<canary>"'
```

根因：
- crawler `analysis_contract.py:171-175` 的 `_SECRET_RE` 键名后只允许 `\s*[=:]`，遇到 JSON/字典键的引号（`"api_key":` / `'password':`）就匹配失败；因此 `_SECRET_RE` 完全不生效，连不含空格的 JSON secret 也泄漏。
- insight `telemetry.py:38-43` 的 `_SECRET_PAIR_RE` 键名只允许可选双引号（`"?...?"?`），单引号 dict 键不匹配；`_AUTH_HEADER_RE`（`:34-37`）的值只取 `[^\s,;]+`，Digest 头只脱敏 `Digest` 一词，`response="..."` 留在后面；`_BEARER_RE` 只处理 Bearer，不覆盖单引号 dict 中的 Basic。
- 影响：异常消息/日志/运行账本/LLM 错误常包含 JSON 或 Python dict 形式的请求头或配置（如 `headers={"X-API-Key": "..."}`、`{'password': '...'}`），可导致密钥/口令进入日志与 `runs.detail`/错误摘要；与 WP10 验收“错误消息/日志脱敏、无泄密”冲突。
- 建议：crawler 键名允许可选单/双引号再匹配 `[:=]`；insight 键名同时支持单/双引号，Authorization 头整行/整值截断（含 Digest/Basic 等任意 scheme 参数），并为 JSON/dict/Digest 形态补测试。

## 3. M3 权限复核（后端 PASS；Nginx 模板 CHANGES REQUIRED）

### 3.1 后端鉴权（PASS）

独立 TestClient 探针（临时 DB，合成服务 key/普通用户/admin）实际结果：
```text
anon admin 401
wrong xkey admin 401
invalid bearer admin 401
invalid bearer + valid xkey 401
expired bearer + valid xkey 401      # 使用真实过期 session token
valid xkey admin 200
valid bearer service 200
regular admin 403 / regular jobs 403 / regular job detail 403
regular resume 403 / regular post jobs 403 / regular analyze 403 / regular ingest 403
admin admin 200 / admin jobs 200 / admin job detail missing 404 / admin resume missing 404
service jobs 200 / service ingest empty 422
```
代码核对：`main.py:503-555` 中 Bearer 存在时无效/过期直接 401，不回落 `X-API-Key`；`_api_key_ok` 使用 `secrets.compare_digest`（:503-507）；无 Bearer 时仅精确匹配服务 key 才置 `api_key`。

### 3.2 Nginx 模板与 compose（CHANGES REQUIRED）

- compose：`E:\insight-web\docker-compose.yml:17` 已改为 `INSIGHT_API_KEY: ${WEB_INSIGHT_API_KEY:-}`，默认空，不再复用后端 `INSIGHT_API_KEY`；符合要求。
- Nginx map 逻辑：`deploy/nginx.conf.template:18-21` 使用 `map "$http_authorization:$http_x_api_key"`，仅当两者皆空（`~^:$`）才注入 `INSIGHT_API_KEY`，带 Authorization 或客户端 X-API-Key 时不注入/透传；逻辑符合要求。
- **阻断缺陷**：`deploy/nginx.conf.template:22` 多出一个孤立 `}`（来自本次 diff 新增行）。全文统计 `{`=17、`}`=18；Nginx 配置解析会报 unexpected "}"，容器启动/ reload 失败。现有 `tests/nginxTemplate.spec.ts`（含新增 compose 断言）只做正则匹配，未校验括号平衡或 `nginx -t`，因此 `npm test` 仍 457 全绿，未能拦截。
- 建议：删除第 22 行孤立 `}`；在 `nginxTemplate.spec.ts` 增加渲染后括号平衡/指令结构检查（或 CI 用 `nginx -t` 校验渲染配置）；修复后重跑 Web 测试与构建。

## 4. M4 jobs 鉴权复核（PASS）

- 代码：`main.py:2175-2196` 的 `list_jobs`/`get_job` 已加 `_require_operator(request)`；`POST /v1/jobs`、`resume` 原有限制保持。
- 独立探针：普通用户 `GET /v1/jobs`=403、`GET /v1/jobs/missing`=403、`POST /v1/jobs/missing/resume`=403；管理员=200/404；服务 key=200；无鉴权本地模式由 `_require_operator` 保持放行（代码路径未变）。
- 原 `test_jobs_list_requires_operator` 已去 xfail 并真实通过；新增越权矩阵测试通过。结论 **PASS**。

## 5. Should 项复核与残余风险

| 项 | 复核结果 | 证据/说明 |
| --- | --- | --- |
| S2 全局 body 上限 | **不完整（CHANGES REQUIRED）** | 带 Content-Length 的 9MiB 登录请求返回 413（通过）；但 chunked 9MiB 登录返回 400，chunked 9MiB `/v1/ingest/articles` 返回 500（`ExceptionGroup`，wire 记录未处理异常）。`_RequestBodyTooLarge`（`main.py:455`）在 FastAPI body 解析被转为 400、在 ingest 的异步流中被包成 ExceptionGroup，未被 `request_body_limit` 的 `except _RequestBodyTooLarge`（:581-584）捕获。内存读取仍被限制在约 8MiB，但状态码契约与“双检查 413”声明不符；建议改为 HTTPException(413) 或 ASGI 层统一处理并补 chunked 测试。 |
| S3 /health 缓存 | PASS（有边界） | 探针连续两次 `/health` 均 200，`collect_llm_stats` 仅调用 1 次；缓存命中仍执行 `SELECT 1` 存活探测（`main.py:591-607`）。TTL 30s 进程内 per-app；并发首次未加锁（可重复聚合一次，非安全问题）。 |
| S4 HTML URL 控制字符 | 基本 PASS，留有低风险边角 | `_safe_url` 已拒绝 `<0x20`/`0x7f`（`html_sanitize.py:33-42`）；但 `raw.startswith("#")` 在控制字符检查前直接返回 True（`:38-39`），探针 `href="#\x00x"` 仍保留控制字符。属纵深防御边角，建议先做控制字符检查再处理 `#`。 |
| S6 模型清单 | PASS（记录字段），残余供应链风险 | 用假 fastembed 类调用 `download_models`（不下载），`MODEL_MANIFEST.json` 存在且字段齐全：`embed_model/embed_revision/embed_sha256/rerank_model/rerank_revision/rerank_sha256/cache_dir/seconds`，与配置一致。但 revision/sha256 仅写入清单，未传给 fastembed、未校验实际权重；修复报告已披露。 |
| 恒定时间比较 | PASS（有非 ASCII 边角） | insight 已改用 `secrets.compare_digest`；但 `compare_digest(str, str)` 对非 ASCII 抛 `TypeError`（实测），若服务 key 配置含非 ASCII 会导致认证 500；建议 `.encode("utf-8")` 后比较。 |
| 保留期剩余项 | 已知/接受 | news `article_outbox`（游标日志）、`crawl_runs`/`crawl_run_sources`、`archive_trash`/配置备份仍未加自动清理，修复报告已说明需业务/运维确认轮转策略。 |
| 本地 `.env` secret | 未改（符合约束） | 修复报告确认未动 `.env`；仍建议负责人确认权限/备份范围并按流程轮换（本报告不复述值）。 |

## 6. 测试与门禁复核（清代理 + Python pop *proxy*）

代理清理方式：PowerShell 先删除全部名称匹配 `(?i)proxy` 的环境变量；所有 Python 命令通过包装器 `env={k:v for k,v in os.environ.items() if "proxy" not in k.lower()}` 再启动子进程；npm 命令在同一清理后的 shell 中执行。

### 6.1 原 xfail/expectedFailure 与定向测试

```text
# 标记检查：两份 WP10 测试文件中无 xfail / expectedFailure / skip 标记（仅注释提及 xfail 历史）
E:\news-insight\tests\test_wp10_security.py  -> 18 passed in 4.56s
E:\news\regression\test_wp10_security.py   -> Ran 5 tests in 0.001s / OK
```

### 6.2 全量门禁实际结果

```text
# insight（E:\news-insight，清代理）
python -m pytest -q -p no:cacheprovider   => 838 passed in 144.83s   [>=838，0 xfailed]
python -m ruff check .                    => All checks passed!
python -m mypy                            => Success: no issues found in 66 source files
python tools/yaml_lint.py                 => all 2 YAML files parsed

# news（E:\news，清代理）
python -m compileall -q ...               => exit 0
python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"
                                          => Ran 606 tests in 28.522s / OK (skipped=1)   [>=606，无 expected failures]
python -X utf8 smoke_test.py              => SMOKE TEST PASSED
python -X utf8 api_smoke.py               => API SMOKE TEST PASSED
python -m ruff check .                    => All checks passed!
python -m mypy                            => Success: no issues found in 81 source files

# insight-web（E:\insight-web，清代理）
npm test                                  => Test Files 31 passed (31), Tests 457 passed (457)   [>=457]
npx eslint . --ext .ts,.vue               => exit 0
npm run build                             => 成功（vue-tsc + vite build，built in 1.04s；dist 为忽略产物，复核后已清理）
```

注：`npm test` 虽全绿，但如第 3.2 节所述未覆盖 Nginx 模板括号平衡，因此不能证明模板可加载。

## 7. 未验证项

1. 未运行真实 `nginx -t`/容器启动（本机无 nginx 二进制，约束不启动容器）；Nginx 模板问题由静态括号计数与 diff 直接证明。
2. 未触真实外网/真实 LLM/真实模型下载/真实浏览器/真机；所有探针均为本地合成数据、临时 DB/目录。
3. 未修改或验证生产 `E:\newsdocker\v3`、生产 DB、`.env`；生产当前 `WEB_INSIGHT_API_KEY` 为空仅来自此前只读查看与修复报告。

## 8. 复核交付与后续建议

- 复核报告：本文件（唯一写入）。
- 建议修复顺序：先删除 Nginx 模板多余 `}` 并加括号/`nginx -t` 测试；再修复 M2 的 JSON/dict 引号键与 Digest 整头脱敏并补探针测试；最后修复 S2 分块 body 的 413 映射（含 ingest 500）并补 chunked 测试。
- 修复后请重跑：定向 WP10 测试、insight 全量 pytest（>=838）、news 全量 unittest（>=606）+ smoke/api_smoke/ruff/mypy、insight-web npm test/build/lint，并重新复核本报告第 2/3/5 节对应探针。
