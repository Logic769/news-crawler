# WP2 修复复核报告（Addendum）

- 复核时间：2026-12-30
- Timeline：tree=`tree-beec32e3d5753222`，任务=`task-13`（`wp2`）
- 被审仓库：`E:\news-insight`（只读；未修改代码/配置/生产/提交）
- 依据：`E:\news\docs\implementation-reports\wp2-review.md`（原审查）、`E:\news-insight\docs\implementation-reports\wp2-fix-report.md`（修复报告）
- 本报告为唯一写入文件：`E:\news\docs\implementation-reports\wp2-review-addendum.md`
- 隔离验证：临时脚本只写 `%TEMP%`；未调用真实 LLM、未触碰生产 DB/容器/真实 `.env`。

## 1. 结论

**PASS**（无剩余 Must-fix）。原审查的 4 个 Must-fix 已全部修复并由独立临时脚本逐项复现确认；中途 hard budget/熔断暂停、503+Retry-After、queued 保留、stale 不误回收、resume 实际恢复、runs/jobs 脱敏、非法/缺失/未定价/币种不一致价格与预算、attempt 硬上限、配置文档同步、prune/usage/half-open 测试均通过。WP2 定向测试、全量测试、ruff、mypy 全部通过。

保留少量非阻断 Should-fix/边界说明（见 §4），不影响本次验收结论。

## 2. 原 4 个 Must-fix 独立复现结果

所有复现使用 `%TEMP%` 下的独立脚本（`wp2_rereview.py`、`wp2_resume_check.py`、`wp2_circuit_check.py`），使用 fake HTTP/本地 SQLite，清除了大小写代理变量。

### M1. 批次中途 hard budget/熔断不再被降级吞掉

- 修复确认（代码位置）：`app/llm.py` 新增 `LLMPauseError`（`LLMBudgetExceeded`/`LLMCircuitOpen` 继承）；`app/tagging.py:267,392,503,684`、`app/relevance.py:115`、`app/extraction.py:904`、`app/checklist.py:287`、`app/valuation.py:455` 均在 `except LLMError` 前 `except LLMPauseError: raise`；`app/pipeline.py:537-598` 捕获 pause、取消剩余 future、提交已完成文章、记录 run 后抛回；`app/jobs.py:180-184,221-228` 捕获任意 `LLMPauseError` 回写 queued；`app/main.py:1373-1383,1856-1859` 映射 503+Retry-After；新增 `POST /v1/jobs/{id}/resume`。
- **独立复现（JobManager，2 篇文章、concurrency=1、单价测试价格、hard=1.35，第一篇 5 次调用成功，第二篇触发 hard）**：
  - `job status: queued`，`finished_at: None`，`error` 前缀为 `LLMBudgetExceeded: LLM 预算已达硬上限...（budget_hard_limit）`
  - `analyzed: ['mid1']`（仅暂停前已完成文章落库），`fake_calls: 7`，`attempts: 7`（暂停后零新增请求），`run_analyzed: 1`，`run_errors: 1`
  - `mid2` 的 `tag` stage：`status=budget_rejected, fallback_reason=budget_hard_limit`
  - `db.mark_stale_jobs_failed(...) == 0`，queued 未被误标 failed
- **同步接口**：
  - `POST /v1/analyze`（真实 hard + 缺失价格）→ `503`，`Retry-After: 60`，响应含 `budget_pricing_missing`
  - `POST /v1/articles/{id}/checklist`（模拟 `build_for_input` 抛 `LLMBudgetExceeded`）→ `503`，`Retry-After: 60`，响应含 `budget_hard_limit`
- **离线恢复接口实测**：暂停后以放宽预算的新 settings 创建 app，`POST /v1/jobs/{id}/resume` → `202`，轮询最终 `status=succeeded`、`error=''`，`analyzed_articles` 含 `['r1','r2']`。
- **熔断中途暂停独立复现**（`LLM_CIRCUIT_MIN_REQUESTS=1`，首次返回 500）：job 回写 `queued`，error 前缀 `LLMCircuitOpen`，`fake_calls=1`（后续不再发请求），`analyzed=[]`，attempts 为 1 条 `5xx/500`，stage `circuit_open`，`mark_stale_jobs_failed()==0`；`_safe_job` 输出无合成标记/key 形态泄露。
- **kill switch**：定向测试通过（已去掉 demo 依赖，live + fake provider），且独立 live 验证此前确认 0 HTTP/0 attempt、stage 显式 `kill_switch`。

### M2. `runs.detail` / `/v1/runs` / job error 脱敏

- 修复确认：`app/telemetry.py` 新增 `sanitize_upstream_text`/`sanitize_stored_error`/`sanitize_stored_detail`/`sanitize_llm_message`，`redact_text` 覆盖 JSON/键值形态凭证；`app/pipeline.py:408-418,495-512,584-597,649-651` 存储前脱敏；`app/main.py:1969-1977,2003-2030` 输出前再脱敏；`app/wire.py` 未处理异常日志仅记录类别。
- **独立复现**：让 `pipeline.NewsClient.list_articles` 抛出含合成响应标记与 key 形态字符串的 `UpstreamError`；另向 DB 插入含 `Traceback (most recent call last)`、合成堆栈标记和 key 形态的历史 `runs`/job 行：
  - DB `runs.detail`: 合成标记/key 均 `False`，值为 `UpstreamError: 新闻 API 返回 500`
  - `GET /v1/runs` `200`：合成标记 `False`、key `False`、`Traceback` `False`、堆栈标记 `False`
  - `GET /v1/jobs/{id}` 与 `GET /v1/jobs` `200`：合成标记/key 均 `False`
  - 暂停 job 的 API error 保留 `LLMCircuitOpen` 受控消息且无合成标记/key。
- 说明：历史/人为构造的任意 `<前缀>: text` 形态仍会保留 1-64 位字母数字前缀（见 §4 Should-fix 2），但本次真实 pipeline 路径与新增测试覆盖的旧错误形态均不泄露；不构成阻断项。

### M3. 非法/无 version 价格文件

- 修复确认：`app/telemetry.py:560-577` 在计费前校验 `pricing["valid"]` 与 `version`；`collect_llm_stats` 空窗口 `cost_complete=false`。
- **独立复现**（价格文件缺 `version`，有 model 单价）：
  - `load_pricing valid/version: False ''`
  - `record_attempt(...): cost=None, currency='', pricing_version=''`
  - `report: missing_cost_attempts=1, cost_complete=False, cost=None`
  - `stats: missing_cost_attempts=1, cost_complete=False`
- 无 version 价格不再计费，也不再误报 `cost_complete=true`。

### M4. hard budget fail-closed 与 attempt 硬上限

- 修复确认：`app/telemetry.py:730-809` 统计 scope attempts/unpriced/currencies；`816-939` 在配置 hard 成本预算时对无有效价格（`budget_pricing_missing`）、未定价 attempt（`budget_unpriced_attempts`）、币种不一致（`budget_currency_mismatch`）fail-closed；新增 `LLM_BUDGET_*_MAX_ATTEMPTS`（`budget_attempts_limit`）；`app/settings.py:125-127` 解析。
- **独立复现**（均 fake HTTP、`fake.calls` 校验）：
  - 缺失/空价格 + hard 成本预算：`reason=budget_pricing_missing`，`fake_calls=0`，`llm_attempts=0`，stage `budget_rejected/budget_pricing_missing`
  - 有效价格 + 预置 NULL-cost attempt：`reason=budget_unpriced_attempts`，`fake_calls=0`，无新增 attempt
  - 有效 USD 价格 + 历史 EUR attempt：`reason=budget_currency_mismatch`，`fake_calls=0`，无新增 attempt
  - 无价格 + `LLM_BUDGET_GLOBAL_MAX_ATTEMPTS=2`：0 条时 `hard_exceeded=False`；2 条后 `hard_exceeded=True reason=budget_attempts_limit`；`chat_json` 0 次 HTTP、无新增 attempt（共 2 条）
  - 默认空价格表行为由定向测试 `test_hard_cost_budget_fails_closed_when_pricing_missing` 覆盖并通过（31 passed 的一部分）。

## 3. 验证命令与真实结果

均在 `E:\news-insight`，Python `.venv\Scripts\python.exe`；pytest/ruff/mypy 前清除 `NO_PROXY/no_proxy/HTTP_PROXY/HTTPS_PROXY/http_proxy/https_proxy/ALL_PROXY/all_proxy`。

| 命令 | 真实结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest tests/test_wp2_telemetry.py tests/test_wp2_observability.py -q` | **31 passed in 6.63s** |
| `.venv\Scripts\python.exe -m pytest -q` | **604 passed in 101.60s** |
| `.venv\Scripts\python.exe -m ruff check app tests tools` | **All checks passed!** |
| `.venv\Scripts\python.exe -m mypy` | **Success: no issues found in 40 source files** |

补充检查（只读）：
- 配置同步：`tests/test_wp2_observability.py::test_compose_and_env_example_expose_wp2_variables` 通过（31 项之一）；`docker-compose.yml`、`.env.example` 已含 WP2 全部变量；`README.md` 与 `AGENTS.md` 已包含 `LLM_KILL_SWITCH`、预算/attempt 上限、`cost-report`、`/v1/stats/llm`、`/v1/jobs/{id}/resume`、`llm_attempts`、只读旧库迁移前置等说明。
- `.env.example` 检查：`LLM_API_KEY`/`NEWS_API_KEY`/`INSIGHT_API_KEY`/`INSIGHT_ADMIN_PASSWORD` 均无非空真实值，未发现 key 形态字符串。
- `prune` 遥测表、usage null 回退、half-open 单探针、resume/503 测试均在上述 31 项定向测试中通过；新增测试计数为 31（原 18 + 新增/扩展 13）。

## 4. 剩余 Should-fix / 边界说明（不阻断验收）

1. **backfill CLI 对 pause 的顶层处理**：`app/backfill_industries.py`、`backfill_relevance.py`、`backfill_value.py` 的循环已传播 `LLMPauseError`，但 `app/__main__.py` 的 `backfill-industries`/`backfill-relevance` 未捕获 pause（`backfill-value` 仅捕获 `ValueError`）。若 CLI 回填中途触发 budget/熔断，会以未捕获异常退出（而非受控 JSON 错误 + exit 2）。建议与 `analyze` 子命令一致捕获 `LLMPauseError`。
2. **`sanitize_stored_detail` 的任意 ASCII 前缀边角**：直接调用实测，对“由 1-64 位字母数字下划线连字符组成的前缀 + 冒号 + 任意文本”的输入，输出会保留该前缀并只脱敏冒号后的文本（其中“前缀”被当作 article_id 形态处理）。当前真实 pipeline/旧错误格式不会产生该攻击形态，但若要防御人为写入/未知历史格式，建议仅保留真实 article_id 形态（如十六进制/已知前缀）或对未知前缀也整体丢弃。
3. **half-open 探针异常清理**：`circuit_allow` 设置 `probe=True` 后，如果 `chat_json` 在调用 `circuit_record` 之前抛出非 httpx 的意外异常，探针标志不会被清除，后续请求会持续被判 `half_open`；建议用 `try/finally` 兜底清理探针。
4. **预算检查并发快照**：仍为每次请求前 DB 快照，非原子预扣；默认 `ANALYZE_CONCURRENCY=100` 下并发在途请求可能有限超限，下一次检查止损（修复报告/README/AGENTS 已如实标注）。如需严格不超限需 WP4/网关层配额。
5. **历史 unpriced 行的影响**：配置 hard 成本预算后，只要历史 `llm_attempts` 仍存在 `cost IS NULL` 行，global 预算会持续 fail-closed（`budget_unpriced_attempts`），直到价格补齐后新行写入且旧行经 prune/人工清理；这是保守安全行为，但运维需知悉。
6. **多 worker 熔断状态**：仍为进程内状态，多 uvicorn worker/健康检查各进程状态不共享（已文档化）；自动定时重试/Reaper 仍属 WP4 范围（当前显式 resume 接口可用）。
7. **未验证范围**：未做真实 provider/付费调用、真实高并发预算竞态压测、生产容器/Docker compose 运行验证、大型生产库快照迁移验证；所有结论基于 fake HTTP、本地 SQLite 与隔离测试。

## 5. 审查结论

原 4 个 Must-fix 已全部修复并通过独立复现；WP2 定向 31 项、全量 604 项、ruff、mypy 均通过；剩余仅为上述非阻断 Should-fix/边界风险。**PASS。**
