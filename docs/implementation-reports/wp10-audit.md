# WP10 安全、隐私、资源与故障注入审计报告

- 任务：`task-49`（tree `tree-beec32e3d5753222`，WP10）
- 审计/验证时点：2026-12-31 02:39–02:59（Asia/Shanghai）；WP7 并行修复于 02:47 落地，本报告已按修复后的 `app/prune.py`/`app/stage_cache.py` 等复核（见“核验时点”）。
- 仓库 HEAD：`E:\news` `ab3f4fd`；`E:\news-insight` `2a4c55c`；`E:\insight-web` `397533e`；`E:\androidapp` `97fbf75`。工作区已有其他 WP 未提交改动，本子代理未改动任何既有业务代码/测试。
- 新增文件（仅此三项）：
  - `E:\news\regression\test_wp10_security.py`
  - `E:\news-insight\tests\test_wp10_security.py`
  - `E:\news\docs\implementation-reports\wp10-audit.md`（本报告）
- 约束遵守：未执行 git commit/push/stash/reset/clean；未修改生产 `E:\newsdocker\v3`（仅只读查看 compose 以判断影响）、生产 DB、`.env`；未下载依赖/模型；未访问外网；未调用真实付费 LLM；未启动真机/真实浏览器；未回显任何密钥、正文、个人信息或真实配置值（命中只报位置与类型）。
- 核验时点说明：审计过程中 `wp7-cache` 于 2026-12-31 02:47 修改了 `app/prune.py`、`app/stage_cache.py`、`app/db.py` 等（`prune()` 已调用 `stage_cache.prune_stage_cache()`，`stage_cache_events` 现随 `prune()` 清理）。本报告的“现状”与全量门禁结果均为 02:52–02:59 复核后的状态；若 WP7 后续再改动，请重跑新增测试与全量门禁。

## 1. 检查表（对应 WP10 计划条目）

| # | 检查项 | 状态 | 结论/证据 |
| --- | --- | --- | --- |
| 1 | crawler SSRF/重定向/代理边界 | 通过（既有实现+既有测试） | `gne/netguard.py` 拒绝非 http(s)、userinfo、私网/回环/保留地址；`url_extract.py:257-343` 重定向逐跳校验、跨 origin 剥 Cookie/Authorization、连接层按真实解析 IP 钉扎；`news_api/app.py:141-148` 管理台 `list_url` 预校验；`tasks.py:299-366` extract 站点归属与最终跳转校验；既有 `test_security_hardening.py`、`test_v12_hardening.py` 全绿。 |
| 2 | API 认证授权 / admin 操作 / 归档访问 | **有缺口** | 见 M3（Nginx 服务 key 回落 + 无效 Bearer 回落导致权限升级链，生产 v3 目前以空 `WEB_INSIGHT_API_KEY` 规避）、M4（普通登录用户可读 `/v1/jobs`）。归档路径越界/损坏/权限处理与 API key 校验其余通过。 |
| 3 | 请求体/文件大小限制 | **有缺口** | 仅 `/v1/ingest/articles` 有 8MiB 流式上限（`main.py:1446-1457`）；未认证 `/v1/auth/login` 等端点无全局 body 上限，9MiB 请求返回 422 而非 413（S2）。news API 的 `/v1/admin/sites`、`/v1/jobs` 也无 body 上限（需 API key；代码审查）。 |
| 4 | HTML sanitization / XSS / 恶意 JSON / 超长输入 / 模型输出校验 / 错误消息泄漏 / 日志脱敏 | **有缺口** | 两套 HTML 白名单清洗器均能去除 script/事件属性/javascript:/data:/svg/iframe（新测试通过）；模型输出闭集/字段校验、ingest 单批 100 条/8MiB、错误信封脱敏已有测试。但 `telemetry.redact_text` 泄漏 Bearer token 与含空格引号 secret（M2），crawler `sanitize_error_summary` 部分泄漏（S1），insight URL 属性保留控制字符（S4）。 |
| 5 | key 是否进入 git diff/新增文件/测试 artifacts/客户端日志/localStorage 之外的非预期位置 | 通过（有限定） | 扫描 4 仓库 tracked/untracked（排除 venv/node_modules/backups/data 等）及 `.local`/dist/日志/临时产物：未在 diff、新增文件、测试 artifact、Web dist、`.local` 日志中发现真实密钥；客户端日志不打印 token/正文；Web 仅在 localStorage 存会话 token（设计），Nginx 模板有 CSP；Android `allowBackup=false`、`usesCleartextTraffic=false`、日志仅状态/类名。**本地被 gitignore 的 `.env` 中存在真实形态密钥**（S7，仅报位置/类型）。 |
| 6 | 数据保留（stage events/shadow payload/llm_attempts/analysis_stage_results/输入快照/缓存/outbox） | **有缺口** | WP2 `llm_attempts/llm_stage_events` 90 天清理通过；WP7 `stage_cache*`/`near_duplicate_hints`/`stage_cache_events` 清理通过（02:47 修复后）；`extraction_shadow` 7 天文件清理通过。**`analysis_article_inputs`（含正文/标题/URL 快照）与 WP3/WP4 阶段/运行/事件表从不清理（M1）**；`operation_logs`/过期 `sessions` 无清理；news `article_outbox`/`crawl_runs`/`archive_trash` 无上限（S5）。详见第 5 节。 |
| 7 | 故障注入（provider timeout/429/5xx、DNS/连接失败、进程 kill、SQLite busy、损坏 cache、慢来源、Playwright 卡死） | 部分通过/部分未验证 | 既有测试覆盖：429/5xx/超时/401 不重试/kill switch/预算/熔断（WP2）、强制退出后租约恢复与 shutdown 释放（WP4）、db_busy 不耗额度（WP4）、损坏/满缓存回退（WP7）、scheduler 与 API crawl 持锁互斥（WP3 review fixes）。真实网络/DNS、真实磁盘满、真实 OS kill、真实 Playwright 卡死、真实 fastembed 运行时未验证（约束禁止联网/下载/启动真机浏览器）。详见第 6 节。 |
| 8 | 依赖/license/SBOM（含本地模型/分词器权重许可与来源） | 完成离线盘点（有限定） | 直接依赖许可证见第 7 节；两个 bge 模型在 fastembed 0.10.0 元数据中均为 MIT；**镜像构建从可变 HF 镜像下载权重，无 revision/校验和固定（S6）**；未下载模型/未解包 Android AAR。 |
| 9 | 客户端 secret 扫描 | 完成 | Web/Android 源码、Manifest、strings、环境文件、dist、日志扫描；未发现硬编码真实 key；命中仅本地 gitignored `.env`（S7）。 |

## 2. 新增测试与实际运行结果

### 2.1 新增测试

- `E:\news-insight\tests\test_wp10_security.py`（14 项：5 通过 + 9 个 `xfail(strict=False)` 记录缺陷）：
  - 通过：简单凭据脱敏、HTML 活跃内容剥离、WP2/WP7 prune 清理、admin 无凭据 401、`/health` 不回显内部配置。
  - xfail：Bearer token 脱敏、引号+空格 secret 脱敏、URL 属性控制字符、`analysis_article_inputs` 保留期、WP3/WP4 阶段元数据保留期、审计日志/过期会话保留期、普通用户读 `/v1/jobs`、无效 Bearer 回落服务 key、未认证登录超大请求体 413。
- `E:\news\regression\test_wp10_security.py`（4 项：2 通过 + 2 个 `@unittest.expectedFailure`）：
  - 通过：标准 Authorization/URL/简单 secret 脱敏、HTML 危险标签/URL 剥离。
  - expectedFailure：引号+空格 secret 部分泄漏、独立 `sk-` key 未脱敏。

### 2.2 新增测试命令与实际输出

```powershell
# insight
Remove-Item Env:NO_PROXY,Env:no_proxy,Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:http_proxy,Env:https_proxy -ErrorAction SilentlyContinue
E:\news-insight\.venv\Scripts\python.exe -m pytest tests/test_wp10_security.py -q -p no:cacheprovider
# 实际：5 passed, 9 xfailed in 3.42s

# news
E:\news\.venv\Scripts\python.exe -X utf8 -m unittest regression.test_wp10_security -v
# 实际：Ran 4 tests in 0.005s / OK (expected failures=2)
```

### 2.3 全量门禁（含新增测试）

```powershell
# news
python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"
# 实际：Ran 605 tests in 27.327s / OK (skipped=1, expected failures=2)  [>=601]
python -X utf8 smoke_test.py        # SMOKE TEST PASSED (exit 0)
python -X utf8 api_smoke.py         # API SMOKE TEST PASSED (exit 0)
python -m ruff check .              # All checks passed! (exit 0)
python -m mypy                      # Success: no issues found in 81 source files (exit 0)

# insight（清除全部大小写代理变量后）
python -m pytest -q -p no:cacheprovider
# 实际：822 passed, 9 xfailed in 146.48s  [>=804；9 xfailed 为本次新增的已知缺陷测试]
python -m ruff check .              # All checks passed! (exit 0)
python -m mypy                      # Success: no issues found in 66 source files (exit 0)
python tools/yaml_lint.py           # all 2 YAML files parsed (exit 0)
```

结论：新增测试与全量门禁均未破坏既有基线；WP7 并行修复后全量通过。

## 3. Must-fix 缺陷（未修改业务代码，由 lead 决定修复）

### M1. `analysis_article_inputs` 保存完整正文/标题/URL 且永不清理；WP3/WP4 阶段元数据无保留期

- 位置：`E:\news-insight\app\db.py:419-440`（表含 `title/body/body_html/url`）；`db.py:2550-2745` `prune_old_data` 的删除列表仅 `article_tags/extractions/.../analyzed_articles/runs/analysis_jobs/llm_attempts/llm_stage_events`，未包含 `analysis_article_inputs`、`ingest_events`、`analysis_stage_runs`、`analysis_stage_results`、`analysis_runs`；`ingest.py:507-546` 每次内容变化按 `(namespace, article_id, content_hash, hash_version)` 追加快照，旧 generation 不删除。
- 复现（隔离临时库，`tests/test_wp10_security.py::test_prune_deletes_article_input_snapshot` / `test_prune_deletes_wp3_wp4_stage_metadata`）：插入 2000 年的 `analyzed_articles` + `analysis_article_inputs`（含 body/body_html/url/title）+ `ingest_events` + `analysis_stage_runs` + `analysis_stage_results`，执行 `prune(settings, days=90)` 后：
  - `analyzed_articles` 删除 1 行；`llm_attempts/llm_stage_events/stage_cache*` 删除正常；
  - `analysis_article_inputs` 仍剩 1 行（正文/标题/URL 仍在）；`ingest_events`、`analysis_stage_runs`、`analysis_stage_results` 各剩 1 行。
  - 命令：`python -m pytest tests/test_wp10_security.py::test_prune_deletes_article_input_snapshots -q -rxX`（当前 XFAIL）。
- 影响：`RETENTION_DAYS=90` 对正文快照不生效；文章被 prune 后原文仍长期留在 `analysis_article_inputs`（隐私/合规风险），且每轮内容更新累积一份完整正文，DB 无界增长。WP4 报告也明确披露“新表未纳入 prune”（`E:\news-insight\docs\implementation-reports\wp4-fix-report.md:59,85-86`）。
- 建议：为 `analysis_article_inputs` 设保留期/按文章删除/被新 generation 取代后清理旧快照（需处理阶段复用引用）；为 `ingest_events`/`analysis_stage_runs`/`analysis_stage_results`/`analysis_runs` 设保留期或归档策略，并纳入 `prune_old_data` 与 dry-run 计数。

### M2. `telemetry.redact_text` 泄漏 `Authorization: Bearer <token>` 与引号/含空格 secret

- 位置：`E:\news-insight\app\telemetry.py:34-52`。`_SECRET_PAIR_RE` 先于 `_BEARER_RE` 执行：对 `Authorization: Bearer <token>` 先把 `Bearer` 当值替换为 `[REDACTED]`，留下完整 token；`_BEARER_RE` 随后已无 `Bearer` 可匹配。带引号且含空格的 secret（`password="correct horse battery"`、`api_key: 'abc def'`）因正则 `[^"'s,;}]+` 无法匹配整段，整条不脱敏或只脱敏首词。
- 复现：
```powershell
E:\news-insight\.venv\Scripts\python.exe -m pytest tests/test_wp10_security.py::test_redact_text_redacts_authorization_bearer_token tests/test_wp10_security.py::test_redact_text_redacts_quoted_secret_with_space -q -rxX
# 当前均 XFAIL；直接调用输出仍包含完整 Bearer token / "correct horse battery"（报告不复述真实值）
```
- 影响：`redact_text` 是 WP2 日志、`safe_error_summary(keep_message=True)`、`sanitize_stored_error/detail`、`sanitize_llm_message` 等的基础脱敏函数；任何进入异常/日志/`runs.detail`/job error 的 Authorization 头或带空格口令会泄漏。`_KEYLIKE_RE` 也只覆盖 `sk-` 前缀（其他 provider key 依赖 settings 精确替换）。
- 建议：先执行 Bearer/Basic 脱敏再处理键值对；键值对允许引号包裹值（含空格）直到匹配引号；支持 `Authorization` 整行/整值截断；补充其他常见 key 形态与单测。

### M3. Nginx 服务 key 回落 + 无效 Bearer 回落服务 key 的权限升级链（生产 v3 当前以空 key 规避）

- 位置：`E:\insight-web\deploy\nginx.conf.template:18-20`（`map $http_x_api_key $insight_api_key_header { "" "${INSIGHT_API_KEY}"; default $http_x_api_key; }`）、`:89,:129`（`proxy_set_header X-API-Key $insight_api_key_header;`）；`E:\insight-web\tests\nginxTemplate.spec.ts:42-52` 断言“未带头回落服务 key”；`E:\insight-web\docker-compose.yml:17` 默认透传 `${INSIGHT_API_KEY:-}`；`E:\news-insight\app\main.py:489-517` 在 Bearer 无效/缺失时回落到 `X-API-Key` 并置 `auth_kind=api_key`；`main.py:567-602` 的 `_require_admin/_require_operator/_require_service` 对 `api_key` 一律放行。
- 影响：若 Web 容器注入了非空 `INSIGHT_API_KEY`（使用仓库 compose 或运维设置了 `WEB_INSIGHT_API_KEY`），匿名请求不带 `X-API-Key` 会被 Nginx 自动注入服务 key，后端视为服务级凭据：可访问 `/v1/admin/users`、重置密码、站点配置、`/v1/ingest/articles` 等全部管理/服务端点，绕过登录。即使浏览器带过期/伪造 Bearer，也会回落到注入的服务 key。
- 现状限定：只读查看生产 `E:\newsdocker\v3\docker-compose.yml:139-146` 可见生产已将 web 的 `INSIGHT_API_KEY` 设为 `${WEB_INSIGHT_API_KEY:-}` 并注释“留空：避免 Nginx 给匿名请求注入服务级 API Key 而绕过登录”，即生产当前以空值规避；但仓库模板/测试/compose 默认值仍保留该危险行为，任何复用仓库部署或设置该变量即触发。
- 复现（后端侧隔离 TestClient，`tests/test_wp10_security.py::test_invalid_bearer_does_not_escalate_to_service_key`）：`Authorization: Bearer <invalid>` + `X-API-Key: <service key>` 请求 `GET /v1/admin/users`，当前返回 200（应为 401/403）；`test_admin_requires_credentials` 无凭据返回 401 证明基线。
- 建议：Nginx 不要给匿名/浏览器请求回落服务 key（或仅对明确白名单只读路径/带独立 header 的内部调用）；后端在存在 `Authorization` 但校验失败时不得回落 `X-API-Key`；为 web 层凭据与用户会话建立隔离；更新 nginx 模板测试。

### M4. 普通登录用户可读全部 `/v1/jobs` 与 `/v1/jobs/{job_id}`（WP9 P0-5 仍未修复）

- 位置：`E:\news-insight\app\main.py:2099-2119`（`list_jobs`/`get_job` 无 `_require_operator`）；对照 `main.py:2079-2083` `POST /v1/jobs` 与 `2121-2123` `resume` 有 `_require_operator`。`E:\news\docs\implementation-reports\wp9-client-audit.md:31,89` 已将其列为权限缺口/P0-5。
- 复现：`tests/test_wp10_security.py::test_jobs_list_requires_operator`（临时库、普通用户登录后 `GET /v1/jobs` 当前返回 200，预期 403；当前 XFAIL）。
- 影响：任何普通登录用户可读全部分析作业的 payload/result/error/progress/run 关联信息，跨角色信息暴露。
- 建议：列表/详情按 `_require_operator`（或仅返回当前用户/管理员可见字段）限制；保持现有字段兼容。

## 4. Should-fix 缺陷与风险

### S1. crawler `sanitize_error_summary` 对含空格引号 secret 与独立 `sk-` key 脱敏不完整

- 位置：`E:\news\analysis_contract.py:166-209`（`_SECRET_RE` 只取 `[^\s,;&]+`；无 `sk-` 形态规则）。
- 复现：`E:\news\.venv\Scripts\python.exe -X utf8 -m unittest regression.test_wp10_security -v` 中两个 expectedFailure：`password="correct horse battery"` 输出仍含 ` horse battery"`；`provider rejected sk-...` 原样保留。
- 影响：爬虫错误摘要/日志/运行账本 `error_summary` 可能泄漏多词口令或供应商 key 片段。
- 建议：引号感知取值；增加 `sk-`/其他 key 形态脱敏；与 insight 侧共享测试用例。

### S2. 未认证 `/v1/auth/login` 等端点缺少请求体大小限制

- 位置：`E:\news-insight\app\main.py:1446-1457` 仅 `/v1/ingest/articles` 检查 `MAX_BODY_BYTES`；`main.py:640-759` 登录直接由 FastAPI 解析 body；全应用无 `Content-Length`/流式 body 上限中间件。
- 复现：`tests/test_wp10_security.py::test_login_rejects_oversized_body_with_413`：向 `/v1/auth/login` 发送 9MiB JSON，当前返回 422（完整解析后字段校验失败），预期 413；当前 XFAIL。
- 现状限定：生产 v3 将 API 绑定 `127.0.0.1:28020`（compose:132），Web Nginx 默认 `client_max_body_size` 1m 提供部分缓解；但直连 API 或未配置该限制的反代/内网暴露仍可被大 body 消耗内存/CPU。news API `/v1/admin/sites`（`news_api/app.py:567-603`）与 `/v1/jobs`（`:621-636`）同样无 body 上限（Pydantic 字段有 max_length，但整包先读入内存；需 API key）。
- 建议：加全局请求体上限中间件（按路由区分，登录/JSON 小上限，ingest 保留 8MiB 流式）；Nginx 显式配置 `client_max_body_size`。

### S3. 未鉴权 `/health` 每次请求全量聚合 24h 遥测表

- 位置：`E:\news-insight\app\main.py:524-542` 的 `health()` 每次调用 `telemetry.collect_llm_stats(conn, s, hours=24)`；`app/telemetry.py:1224-1235` 以 `SELECT * FROM llm_attempts ...` / `llm_stage_events ...` 拉取窗口内全部行到 Python 列表再统计，`_attach_queue_stats` 再查阶段表。无缓存/限频。
- 影响：匿名高频请求 `/health`（Docker healthcheck 每 30s 也在打）在遥测行多时放大 CPU/内存/DB 读；属于未鉴权资源放大面。
- 建议：`/health` 只做轻量存活+计数缓存；完整 `llm_metrics` 移到需鉴权的 `/v1/stats/llm` 或加短 TTL 缓存/采样。

### S4. insight HTML 清洗器保留 URL 属性控制字符（纵深防御）

- 位置：`E:\news-insight\app\html_sanitize.py:34-46` `_safe_url` 未剥离 `\x00`/`\x0c` 等控制字符；`sanitize_body_html('<a href="java\x00script:alert(1)">x</a>')` 输出保留 `\x00`。
- 影响：现代浏览器会把属性中的 NUL 替换为 U+FFFD、form-feed 也不构成 `javascript:` scheme，**未证明可利用 XSS**；但清洗器输出仍带控制字符，属纵深防御缺口，且与 news 侧 `html_sanitize.py`（剥离 `<0x20`）不一致。
- 复现：`tests/test_wp10_security.py::test_html_sanitizer_strips_control_chars_from_url_attributes`（XFAIL）。
- 建议：`_safe_url` 先删除/拒绝 `<0x20` 与 `0x7f` 控制字符，仅保留白名单 scheme。

### S5. 其他保留期/无界增长缺口

- `operation_logs`（含 username/IP，`db.py:221-231`）与 `sessions`（过期/撤销行，`db.py:170-177`）无清理：`tests/test_wp10_security.py::test_prune_deletes_old_audit_logs_and_expired_sessions` 当前 XFAIL。
- news：`article_outbox` 作为增量游标日志只增不减（含 hash 指针，无正文）；`crawl_runs`/`crawl_run_sources`/`crawl_source_state`/`scheduler_state` 无清理；`archive_trash/` 只移入不删除（归档保留期后仍长期占盘）；`backups/sources_local_*.json` 每次写配置新增备份且无轮转；`archive/` 孤儿文件不在 prune 可见范围（AGENTS 已说明）。
- 建议：为审计/会话/运行账本设保留期或归档；为 outbox 设游标窗口/归档；trash 与配置备份设轮转；在文档中明确各表 retention 与删除流程。

### S6. 本地模型权重来源未固定/无校验和；许可证已核对为 MIT

- 位置：`E:\news-insight\Dockerfile:13,20-21` 默认 `HF_ENDPOINT=https://hf-mirror.com`，构建期 `python -m app download-models`；`app/backfill_embeddings.py:196-217` 调用 fastembed `TextEmbedding/TextCrossEncoder` 下载，未指定 revision/commit、未校验 sha256；运行期 `app/model_runtime.py:78-83,93-98` 使用 `local_files_only=True`（离线加载，正确）。
- 许可证（从已安装 fastembed 0.10.0 元数据只读核对）：`BAAI/bge-small-zh-v1.5` license=`mit`（来源 `Qdrant/bge-small-zh-v1.5`，512 维）、`BAAI/bge-reranker-base` license=`mit`；fastembed Apache-2.0、onnxruntime MIT。
- 风险：构建期从可变镜像拉取最新权重，供应链/可复现性风险（权重被替换或版本漂移）；`Qdrant/bge-small-zh-v1.5` 为第三方重打包源，需在 SBOM/许可清单记录来源与校验和。
- 建议：固定模型 revision/文件 sha256（构建后校验并写入 SBOM）；镜像构建使用受信源/内部缓存；记录模型许可与来源。

### S7. 本地被 gitignore 的 `.env` 中存在真实形态密钥（仅报位置/类型）

- 命中位置（未回显值）：`E:\news-insight\.env:8` 为 `LLM_API_KEY` 赋值，值形态为 `sk-` 前缀、长度 62、非占位符（文件被 `.gitignore:1` 忽略、未跟踪）；`E:\insight-web\.env.development.local:4` 为 `INSIGHT_API_KEY` 赋值（被 `*.local` 忽略）；`E:\news\.env:2,5` 为环境变量赋值（被 `.gitignore:88` 忽略）。
- 扫描结论：上述密钥未出现在 git diff、跟踪文件、新增测试文件、Web dist、`.local` 日志/测试产物或客户端源码/日志中；`E:\insight-web\.env`/`.env.production` 已跟踪但只含非密钥配置项；`docs/README/tests` 命中均为示例/测试假值。
- 建议：确认 `.env` 权限/ACL 仅服务账号可读、排除出备份/镜像/诊断包；若该 `sk-` key 曾用于外部或共享环境，按流程轮换；扫描器/CI 增加 secret 检测但只输出位置/类型。

### S8. 低风险项（记录）

- insight API key 比较使用 `==`（`main.py:490,513`），非恒定时间；news API 已用 `secrets.compare_digest`（`news_api/app.py:103-105`）。token 高熵，风险低，建议统一恒定时间比较。
- `news_api/app.py:559-561` 管理端读取配置失败时返回 `str(exc)`，可能包含本机路径（仅认证管理员可见）；建议只返回受控消息。
- 归档下载设置 `Content-Disposition: attachment`，但 API 响应未统一加 `X-Content-Type-Options: nosniff`（`news_api/app.py:473-498`）；建议补安全头。
- `download_archive` 将 gzip 解压上限限制为 `MAX_ARCHIVE_BYTES`（`article_archive.py:401-415`），无解压炸弹风险；归档 trash 长期保留见 S5。

## 5. 数据保留现状与缺口

| 数据 | 位置/内容 | 当前清理 | 缺口/建议 |
| --- | --- | --- | --- |
| `analyzed_articles` 及 tags/extractions/checklists/favorites/history/notifications/embeddings/value_scores | insight | `prune_old_data` 按 `analyzed_at < cutoff` 级联删除（`db.py:2561-2679,2712-2714`），默认 90 天 | 基本通过；`analysis_article_inputs` 未级联（M1） |
| `llm_attempts` / `llm_stage_events` | WP2 遥测（无 prompt/正文/key，`article_ref` 短哈希） | 随 `prune_old_data` 按 `created_at` 删除（`db.py:2726-2735`）；dry-run 计数 | 通过（WP2 修复已生效） |
| `stage_cache` / `stage_cache_articles` / `near_duplicate_hints` | WP7 派生结果与文章关联 | `prune_old_data` 级联独占缓存/关联/提示；`prune()` 调 `prune_stage_cache` 清 TTL/容量/事件（`prune.py:50-59`，02:47 后） | 通过（02:47 修复后复核）；事件 30 天清理已接入 |
| `stage_cache_events` | 缓存指标事件（无正文/query） | `prune_stage_cache` 按 `STAGE_CACHE_EVENT_RETENTION_DAYS`（默认 30 天）删除 | 通过（02:47 修复后） |
| `analysis_article_inputs` | **完整正文/body_html/标题/URL 输入快照**（`db.py:419-440`） | **无** | **M1 Must**：按文章/版本/保留期清理；当前 prune 后仍保留 |
| `ingest_events` / `analysis_stage_runs` / `analysis_stage_results` / `analysis_runs` | WP3/WP4 事件/阶段/运行账本（结果含派生字段，无 prompt/key） | **无** | **M1 Must/Should**：无界增长；纳入保留期或归档，注意阶段复用引用 |
| `runs` / `analysis_jobs` | 旧运行/作业 | 90 天（`runs.started_at`、已完成 job） | 通过 |
| `operation_logs` / `sessions` | 账号审计（username/IP）与会话 | **无**（`user_search_history` 仅按用户 180 天/200 条在写入时清理） | S5：设审计/会话保留期与清理 |
| `extraction_shadow` 文件 | WP5 影子摘要（仅字段/哈希/span） | 写入时 `_prune` 按 `EXTRACTION_SHADOW_RETENTION_DAYS`（默认 7 天）删 `shadow-YYYY-MM-DD.jsonl` | 通过（`extraction_shadow.py:41-83,149-177`；`FieldRouter.extract` 调用） |
| 进程内 `query_cache` | 查询向量缓存（无正文） | TTL 默认 300s/容量 256 LRU，失败不缓存 | 通过（WP7 测试） |
| news `articles` / `crawl_jobs` | 抓取文章 / 作业 | `crawl_jobs` 完成态 30 天清理（`jobs.py:82-103`）；`articles` 无删除（业务数据） | 接受；文档说明 |
| news `article_outbox` / `crawl_runs` / `crawl_run_sources` / `crawl_source_state` / `scheduler_state` | 增量游标指针/运行账本/来源退避 | **无**（outbox 需保留游标可重放） | S5：游标窗口/归档策略，避免无界增长 |
| news `archive/` / `archive_trash/` / `backups/sources_local_*` | 原文归档 365 天、回收目录、配置备份 | 过期归档移入 trash；trash/备份不删；孤儿文件不被 prune 看见 | S5：trash/备份轮转；定期清理孤儿文件 |
| 权限 | 数据目录/配置/归档文件 | 配置临时文件 0600（`config_store.py:70-82`）；生产 compose API 绑 127.0.0.1；归档走 API key | 未在本次验证宿主机 ACL；`.env` 见 S7 |

## 6. 故障注入覆盖矩阵

| 故障 | 既有/新增证据 | 结果/限制 |
| --- | --- | --- |
| provider 429/5xx/超时 | `tests/test_wp2_telemetry.py:371,411,460`（假 HTTP/受控响应）；`tests/test_llm.py` | 通过：重试/退避/状态统计/不泄漏；未触真实 provider |
| 401 不重试 / kill switch / 预算 hard / 熔断 | `tests/test_wp2_telemetry.py:460,491,547,643,759,799,824,854` | 通过：fail-closed、零物理调用、暂停传播；多 worker 熔断为进程内（已文档化） |
| DNS/连接失败 | 代码审查 `llm.py:270-281` 捕获 `httpx.TimeoutException/HTTPError` 记 network_error；无专门真实 DNS 失败测试 | **未验证真实网络/DNS**（约束禁止外网）；建议补 mock ConnectError 用例 |
| 进程 kill/重启续跑 | `tests/test_wp4_stage_queue.py:841`（SystemExit 模拟强退 + 租约过期恢复）、`:894`（shutdown 释放）、`:1331`（grace） | 通过（进程内模拟）；**未验证真实 OS kill/断电** |
| SQLite busy/locked | `tests/test_wp4_stage_queue.py:1895`（db_busy 不耗额度）、`tests/test_jobs_prune.py:208,233,287`、`test_search_history_api.py:238` | 通过；未做生产规模锁竞争压测 |
| 损坏/满 cache | `tests/test_wp7_cache.py:350,471`（损坏 JSON/哈希/schema 不合法/写入失败回退） | 通过（WP7 修复后） |
| 磁盘满 | 代码审查：telemetry `_safe_insert` 吞写入失败并计数；archive/缓存写失败降级；`article_archive` 磁盘满异常处理 | **未做真实磁盘满注入**（不创建满盘）；建议临时目录配额/权限测试 |
| 慢来源 | `news_crawler` 源级租约/退避/超时；`tests/test_wp3_review_fixes.py:493` 来源租约；`tests/test_wp3_scheduler_ledger.py` | 通过（逻辑测试）；未做真实慢源/长跑 |
| Playwright 卡死/关闭释放 | `url_extract.py:726-916` 线程浏览器按线程复用、失败回收 driver、page/context finally 关闭、`run_source` finally `close_thread_browser`；既有测试 mock 浏览器路径 | **未启动真实浏览器验证卡死/释放**（无真机/浏览器，且不下载） |
| scheduler 与手工 API crawl 重叠 | `regression/test_wp3_review_fixes.py:108,156`（同一 `.crawl.lock` 互斥，锁释放后继续） | 通过；锁路径默认与 `CRAWL_LOCK_FILE` 一致 |
| 线程/executor/FD 释放 | `pipeline.py:572,595-597,707-710`（executor shutdown、LLM/News client close）；`stage_worker.py` shutdown/心跳 join；`JobManager.shutdown` | 既有测试通过；未做 FD 泄漏压测 |
| 调度器/API 分析重叠 | insight 共用 `ANALYZE_LOCK` 文件锁（`main.py:1406-1408`、`jobs.py`）；既有 `test_jobs_prune.py:67,92,343,415` | 通过 |

## 7. 依赖 / 许可证 / SBOM 摘要（离线，不下载）

### 7.1 Python

| 项目 | 直接依赖（版本） | 许可证 |
| --- | --- | --- |
| news（项目自身 GPL-3.0-only，GNE 派生） | lxml 6.1.3 / PyYAML 6.0.3 / tzdata 2026.6；可选 playwright 1.62.0 / fastapi 0.162.0 / uvicorn 0.54.0；dev ruff 0.17.3 / mypy 2.4.1 | BSD-3-Clause / MIT / Apache-2.0；Apache-2.0 / MIT / BSD-3-Clause；MIT / MIT |
| news-insight（项目 MIT） | fastapi 0.165.0 / uvicorn 0.54.0 / httpx 0.28.1 / pydantic 2.14.4 / numpy 2.6.0；models 可选 fastembed 0.10.0 + onnxruntime 1.32.0；dev pytest 9.2.0 / ruff 0.17.5 / mypy 2.4.1 / pyyaml 6.0.3 | MIT / BSD-3-Clause / BSD-3-Clause / MIT / BSD-3-Clause AND 0BSD AND MIT AND CC0-1.0；Apache-2.0 / MIT；MIT / MIT / MIT / MIT |
| 本地模型权重 | `BAAI/bge-small-zh-v1.5`（Qdrant 重打包源，512 维）、`BAAI/bge-reranker-base`（约 1.04GB） | 两者在 fastembed 0.10.0 元数据中均为 **MIT**；来源/校验见 S6（未固定 revision/无 sha256） |

注：版本来自本地 venv 的 `importlib.metadata` 与 `package-lock.json`（未联网、未安装新包）。

### 7.2 Web（`package-lock.json` 解析）

- 运行时：vue 3.5.45 MIT、vue-router 4.6.4 MIT、pinia 3.0.4 MIT、axios 1.21.1 MIT、element-plus 2.14.8 MIT、echarts 5.6.0 Apache-2.0、markdown-it 14.3.3 MIT、@element-plus/icons-vue 2.3.2 MIT。
- 开发：vite 8.3.8 MIT、vitest 5.1.0 MIT、typescript 6.0.3 Apache-2.0、eslint 10.14.0 MIT、@playwright/test 1.66.1 Apache-2.0、jsdom 31.0.1 MIT。

### 7.3 Android（`gradle/libs.versions.toml`）

- AndroidX（core/appcompat/material/activity/fragment/lifecycle/savedstate/recyclerview/swiperefresh/work/startup/profileinstaller/interpolator/viewpager）、Kotlin 2.1.0、Material 2.7.0、okhttp 4.12.0、retrofit 2.11.0、kotlinx-serialization 1.8.0、coil 2.7.0、flexbox 3.0.0、lottie 6.4.0、flycoTabLayout 3.0.0、Joda-Time 2.12.7：公开声明以 Apache-2.0 为主（Joda-Time Apache-2.0；Flyco 为 Apache-2.0 衍生）；测试 JUnit 4.13.2 为 EPL-1.0（仅测试）。
- 限定：未联网、未解包 AAR/jar 逐个核验许可证，以上为上游公开声明；本地 Gradle 缓存存在但未逐 POM 解析。建议 CI 增加许可证/SBOM 扫描并记录模型权重哈希。

## 8. 客户端 secret/日志/localStorage 扫描结论

- Web：`src` 无 `console.log` 打印 token/正文；会话 token 存 `localStorage` 键 `insight-web.auth.token`（`src/utils/storageKeys.ts:11`、`stores/auth.ts:100-214`），由 Nginx 模板 CSP（`deploy/nginx.conf.template:6-8`）与 HTML 清洗共同降低 XSS 风险；`VITE_*` 产物仅含 API base URL/标题，无服务 key（Nginx 注入，见 M3）。
- Android：`ApiCall.kt:35-39` 日志仅 HTTP 状态/业务码/异常类名；`Prefs.kt` 仅存 token/用户快照，不存密码/密钥；Manifest `allowBackup=false`、`usesCleartextTraffic=false`、`networkSecurityConfig`；未见硬编码真实 key。
- 全仓扫描（不含 venv/node_modules/backups/data 等）及 `.local`/dist/日志/临时产物：真实形态密钥仅命中 gitignored `.env`（S7）；跟踪的 README/docs/tests/settings 命中均为示例/测试假值；新增测试与报告不含真实密钥。

## 9. 未验证 / 需授权项

1. 真实 LLM provider（含真实 429/5xx/超时/DNS 失败）与费用行为：约束禁止触外网/真实付费 LLM；仅由 FakeHTTP/本地 SQLite 验证。
2. 真实 Playwright/Chromium 卡死、崩溃、关闭释放：本机未启动真实浏览器，未下载浏览器/模型；仅代码审查与既有 mock 测试。
3. 真实 OS 进程 kill/断电、真实磁盘满、生产规模 SQLite busy/locked、大库 prune/VACUUM 耗时：未执行（隔离环境仅覆盖逻辑层/临时库）。
4. 本地 fastembed 权重加载/推理：本机无 `/app/models` 缓存，约束禁止下载；运行期离线加载参数已核对，实际推理未验证。
5. Web/Android 测试与构建（vitest/lint/build/gradle JVM/lint/真机）未在本 WP10 重跑（属 WP9/客户端门禁）；仅做源码/配置/依赖清单只读审计。
6. 生产 `.env`/DB/容器未读取值（仅只读查看生产 compose 判断 M3 影响）；生产 ACL/密钥暴露历史未审计，S7 建议负责人确认/轮换。
7. Android 依赖许可证未逐个解包核验；模型权重未计算本地 sha256（未下载）。

## 10. 结论

- 既有安全加固（SSRF/重定向/代理、归档路径、HTML 清洗、API key/登录锁定、错误信封脱敏、WP2/WP7 清理、调度/分析锁、故障重试/租约）整体扎实，全量门禁通过（news 605 tests / insight 822 passed + 9 xfailed）。
- **不建议直接进入 WP11 签核**：需先处理 M1（正文输入快照无保留期）、M2（Bearer/引号 secret 脱敏泄漏）、M3（Nginx/无效 Bearer 回落服务 key 权限升级链，生产当前配置已规避但仓库默认仍危险）、M4（普通用户可读 jobs）；并评估 S2/S3/S5/S6/S7 的修复或书面风险接受。
- 本子代理未修改任何业务代码/既有测试，未提交；新增测试与报告可供 lead 决定修复范围后复核。
