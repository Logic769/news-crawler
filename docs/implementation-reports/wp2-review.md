# WP2 独立只读审查报告

- 审查时间：2026-12-30
- Timeline：tree=`tree-beec32e3d5753222`，任务=`task-7`（`wp2`）
- 被审仓库：`E:\news-insight`（只读；未修改代码/配置/生产/提交）
- 审查依据：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md` 的 WP2；`E:\news-insight\docs\implementation-reports\wp2-implementation-report.md`
- 本报告为唯一写入文件：`E:\news\docs\implementation-reports\wp2-review.md`
- 隔离验证：临时脚本只写在 `%TEMP%`；测试/检查均清除了大小写代理变量。未调用真实 LLM、未触碰生产 DB/容器/.env。

## 1. 结论

**有条件不通过（存在 Must-fix）。** 核心遥测（usage 优先/缺失 estimated、retry/429/5xx/timeout/parse_failed 逐次 attempt）、kill switch（真实 live 模式下 provider 调用 0 次）、熔断、日志/API/job 常规错误脱敏、健康/stats 聚合、cost-report CLI、迁移幂等与只读库读取，均实测通过；全量门禁通过（580 passed、ruff/mypy 0 问题）。但独立验证发现以下会破坏 WP2 验收语义或泄露信息的问题：

- **Must-fix 1**：批次中途触发 hard budget 时，`LLMBudgetExceeded` 被各 stage 的 `except LLMError` 降级分支吞掉，任务以成功状态落库降级结果，既不会抛回 JobManager 保留 queued，也不会阻止后续文章继续被降级持久化。
- **Must-fix 2**：`runs.detail` 仍保存未脱敏的原始异常文本，且 `GET /v1/runs` 会把它返回给调用方；已验证含 key 形态字符串和上游响应标记的合成文本可经该接口原样读出。
- **Must-fix 3**：价格文件缺少 `version` 等非法/未通过 valid 校验时，`price_attempt` 仍按单价计费，产生 `pricing_version=""` 的成本并被 report 标为 `cost_complete=true`，与实施报告“非法价格配置 cost=NULL、不可估价”矛盾。
- **Must-fix 4**：默认价格表为空（`models: {}`），预算汇总用 `COALESCE(SUM(cost),0)`；当 attempt 的 cost 全为 NULL（未定价）时 hard limit 完全不触发，开启预算阈值也无法兜底。

## 2. Must-fix

### M1. hard budget 在批次中途被 stage 降级分支静默吞掉，job 成功而非保留 queued

- 位置：
  - `app/llm.py:180-184`（`chat_json` 在预算 hard 时 raise `LLMBudgetExceeded`）
  - `app/tagging.py:267,390,499,678`、`app/relevance.py:115`、`app/extraction.py:904`、`app/checklist.py:287`、`app/valuation.py:455` 均只捕获父类 `LLMError` 并降级规则（`LLMBudgetExceeded` 是 `LLMError` 子类）
  - `app/pipeline.py:369-370` 只有批次开始前检查；`app/pipeline.py:574-599` 只有逃逸到外层的异常才会收尾
  - `app/jobs.py:180-184` 捕获 `LLMBudgetExceeded` 回写 queued 的逻辑因此无法在批次中途触发
- 复现（临时脚本 `%TEMP%\wp2_review_check.py` A 段，live 模式、测试单价、`LLM_BUDGET_GLOBAL_HARD=0.0005`、2 篇文章、concurrency=1、fake HTTP 第一次成功 usage 1000/1000）：
  - 实际输出：`analyze_batch: {'analyzed': 2, 'errors': 0, 'llm_enabled': True}`
  - `llm_attempts` 仅 1 条：`(attempt=1, status='success', cost=2.0)`
  - `llm_stage_events`：`classify=llm/success`，后续阶段为 `budget_rejected`/`local_inference`，但两篇文章仍写入 `analyzed_articles`（`analyzed rows: 2`）
  - 即：预算 hard 只把后续阶段降级成规则并持久化，HTTP 请求虽被阻止，但 job 最终走 succeeded，未保留可恢复 queued 状态；`/v1/analyze` 同步路径同样会返回成功而非 503。
- 影响：违反计划验收“hard limit 应阻止新请求并保留可恢复队列状态”“预算熔断不会丢 job”，也会把一半 LLM、一半规则的降级结果永久写为已分析；现有 `test_hard_budget_job_stays_queued_not_failed` 只在批次开始前预先 seed 超限 attempt，未覆盖批次中途。
- 建议修复：在 stage 降级处显式 `except LLMBudgetExceeded: raise`（其他 `LLMCircuitOpen` 是否继续本地降级需明确产品语义并统一测试）；或由 pipeline 在 LLM 调用边界把预算拒绝作为批次级控制流向上传递。修复后补“首篇成功后第二篇触发 hard”的端到端测试并断言 job 为 queued/未落库。

### M2. `/v1/runs` 回显未脱敏的原始异常（含 key/上游响应体/正文标记）

- 位置：
  - `app/pipeline.py:403`：`detail=str(exc)`（上游列表失败时直接写原始 UpstreamError 文本）
  - `app/pipeline.py:595`：`detail=f"{type(exc).__name__}: {exc}"`（批次异常收尾直接写原始异常）
  - `app/main.py:1946-1951`：`GET /v1/runs` 直接返回 `db.list_runs`（无 admin 校验；在未配置鉴权时公开，配置后任意已登录用户可读）
- 复现（`%TEMP%\wp2_review_check4.py`，monkeypatch `pipeline.NewsClient.list_articles` 抛出含合成响应标记与 key 形态字符串的 `UpstreamError`，`INSIGHT_REQUIRE_AUTH=0`、`INSIGHT_API_KEY=''` 后 `GET /v1/runs`）：
  - 输出：`batch raised: UpstreamError`；`GET /v1/runs status: 200 marker present: True keylike present: True`
  - 直接读取 DB 亦确认 `runs.detail` 原文为 Marker + key 形态字符串（此处不复述完整串）。
- 影响：与 WP2 报告 §2.5 “pipeline/job/main 错误存储与日志使用受控摘要”和计划“key/token/正文不会出现于 API 错误”冲突；上游错误体可能夹带内部信息或凭证。
- 建议修复：两处统一使用 `telemetry.safe_error_summary(exc, settings, keep_message=isinstance(exc, (LLMError, UpstreamError)))` 并 `redact_text`；或对 `runs.detail` 输出也做脱敏/仅保留类别。补 API 测试覆盖 `/v1/runs` 响应脱敏。

### M3. 非法价格文件（缺 version）仍计费，且 report 误报 cost_complete

- 位置：
  - `app/telemetry.py:376-381` 计算 `valid = bool(version and models)`，但 `app/telemetry.py:398-413` `price_attempt` 未检查 `pricing["valid"]`，只要 model 条目可解析就返回 cost
  - report 的 `cost_complete` 仅依据 `missing_cost_attempts==0`（`app/telemetry.py:1283`）
- 复现（`%TEMP%\wp2_review_check2.py`：价格文件为 `{"currency":"USD","models":{"test-model":{"input_per_mtok":2.0,"output_per_mtok":8.0}}}`，缺 `version`）：
  - `load_pricing valid: False version: ''`
  - `attempt cost: 0.0006 pricing_version: '' currency: USD`
  - `report cost_complete: True pricing_versions: {} notes: [...]`（notes 无缺价告警）
- 影响：无版本、非法的单价产生看似完整的成本，破坏版本化计价/审计和报告“非法配置 cost=NULL”的承诺。
- 建议修复：`price_attempt` 首先检查 `if not pricing.get("valid"): return None, currency, "", 0`（或 `load_pricing` 非法时清空 models）；补缺 version/非法 rates 的测试断言 cost is NULL、cost_complete false。

### M4. 默认价格表为空时 hard budget 永不触发（COALESCE NULL 为 0）

- 位置：
  - `app/vocab/llm_pricing.json`：`models: {}`（默认交付）
  - `app/telemetry.py:580-598` `budget_usage` 以 `COALESCE(SUM(cost),0)` 汇总，cost 为 NULL 的 attempt 对预算贡献 0；`evaluate_budget` 仅在 spent 与 hard 比较，不因 `unpriced_attempts>0` fail-closed
- 复现（`%TEMP%\wp2_review_check.py` B 段：定价文件缺失、`LLM_BUDGET_GLOBAL_HARD=0.000001`，写入一条 cost=NULL 的 success attempt）：
  - `hard_exceeded with NULL-cost attempt: False state: ok unpriced: 1`
- 影响：默认部署（report §4.2 也承认）价格表为空，即使运维设置了 hard/soft 阈值，预算保护实际上完全不生效；验收要求的预算兜底不能成立。
- 建议修复（需负责人决策）：在配置了任何预算阈值且存在 unpriced attempt 时采取保守策略（拒绝新请求并标记 `budget_unpriced`/返回 503）或在启动时强制校验已加载至少一条有效价格；若决定接受该限制，应把“预算开关在配置价格前不可用”写入发布门槛与健康检查显式状态，而非仅作为剩余风险。

## 3. Should-fix

1. **部署配置未透传（发布前应补齐）**：`docker-compose.yml:11-49` 未列入 WP2 新环境变量（`LLM_KILL_SWITCH`、`LLM_PRICE_*`、`LLM_PRICING_FILE`、`LLM_BUDGET_*`、`LLM_CIRCUIT_*`），`.env.example`/README 配置表也未同步（报告 §4.1 已声明不在写域）。在 compose 部署下这些开关无法通过环境配置生效；需在部署配置中显式透传并加配置测试/文档。
2. **未知 usage 边角**：`app/llm.py:68-69` 用 `usage.get("prompt_tokens", usage.get("input_tokens"))`；若 provider 返回 `prompt_tokens: null` 且同时给 `input_tokens`，会取到 None 而把整个 usage 判为缺失并走估算。建议逐字段回退 `or`/显式 None 判断，并补测试。
3. **统计口径一致性**：`collect_llm_stats` 在 0 attempts 时 `cost_complete=True`（`app/telemetry.py:1019`），而 `build_cost_report` 在 0 attempts 时为 False（`app/telemetry.py:1283`）；独立脚本确认 stats 返回 `cost_complete True total 0.0`。建议统一空窗口语义。
4. **预算并发竞态/跨币种**：`evaluate_budget` 每个 attempt 读库非原子，默认 `ANALYZE_CONCURRENCY=100` 下多个并发请求可在首批 cost 落库前同时通过 hard 检查并超限；`budget_usage` 将不同 `currency` 的 cost 直接相加（report 仅在 cost-report notes 提醒，预算侧未提醒）。建议明确并发超限容忍度/串行化或预扣，并对多币种 fail-closed/拒绝混算。
5. **熔断为进程内状态且无单探针门控**：`app/telemetry.py:679-744` 使用进程内 dict，多 worker 不共享（报告 §4.3 已披露）；冷却结束后 `circuit_allow` 并发线程可同时放行，不是严格的 half-open 单探针。建议至少在文档/health 显示进程级限制，或加探针锁。
6. **被 hard budget 暂停的 queued job 无恢复路径**：`app/jobs.py:221-228` 回写 queued 后无自动重试/reaper；`JobManager.submit` 对同 payload 会复用该 queued job（报告 §4.4 已披露）。当前只能由 WP4/运维恢复；建议明确恢复命令/超时策略，避免永久占队列槽位。
7. **遥测表保留期**：`llm_attempts`/`llm_stage_events` 未进入 `prune_old_data` 表清单（`app/db.py:1826` 附近只有 `article_value_scores` 等），长期运行会无限增长（报告 §4.5 已披露）。建议定义保留天数并纳入 prune。
8. **只读旧库升级前置**：当前 schema 只读库可正常 health/stats/report（已验证）；但缺少 WP2 新表的旧 schema 只读库会由 `db.init_db` 抛 `RuntimeError("只读数据库 schema 落后，缺少: 表 llm_attempts, 表 llm_stage_events")`（`app/db.py:530-552`）。这是既有安全护栏，但升级部署必须先以可写方式迁移一次；应在运维文档明确。
9. **测试覆盖补强**：`tests/test_wp2_telemetry.py:415-433` 的 pipeline kill switch 测试同时使用 `NEWS_SOURCE_MODE=demo`，demo 本身就会让 LLM 不可用，不能单独证明 kill switch 对 pipeline 的门控；虽然直接 client 测试覆盖了 kill switch，且本次独立 live 验证通过（0 HTTP/0 attempt），仍建议去掉 demo 依赖；另补 M1（批次中途预算）、M2（`/v1/runs` 脱敏）、M3（非法价格）、M4（未定价预算）回归测试。

## 4. 验证命令与真实结果

所有命令在 `E:\news-insight` 下运行，Python=`.venv\Scripts\python.exe`，pytest/ruff/mypy 前显式清除 `NO_PROXY/no_proxy/HTTP_PROXY/HTTPS_PROXY/http_proxy/https_proxy/ALL_PROXY/all_proxy`。

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest tests/test_wp2_telemetry.py tests/test_wp2_observability.py -q` | **18 passed in 4.04s** |
| `.venv\Scripts\python.exe -m pytest -q`（全量） | **580 passed in 85.24s** |
| `.venv\Scripts\python.exe -m ruff check app tests tools` | **All checks passed!** |
| `.venv\Scripts\python.exe -m mypy` | **Success: no issues found in 39 source files** |

临时边界脚本（均在 `%TEMP%`，不写仓库）真实输出摘要：

- `wp2_review_check.py`
  - A 段 mid-batch hard budget：`analyze_batch: {'analyzed': 2, 'errors': 0, 'llm_enabled': True}`；`attempts: [(1, 'success', 2.0)]`；`analyzed rows: 2`（stage 出现 `budget_rejected` 但仍落库）→ **M1**。
  - B 段 unpriced hard budget：`hard_exceeded with NULL-cost attempt: False state: ok unpriced: 1` → **M4**。
  - C 段 runs detail：`runs.detail` 原样保存了合成上游标记文本与 key 形态字符串（验证脚本复现；完整串不回显）→ **M2**。
  - D 段只读连接（URI `mode=ro`）：`stats available: True attempts: 1 budget_available: True`；`report available: True attempts: 1`；无异常。
- `wp2_review_check2.py`
  - 非法价格无 version：`load_pricing valid: False version: ''`；`attempt cost: 0.0006 pricing_version: '' currency: USD`；`report cost_complete: True pricing_versions: {}` → **M3**。
  - 当前 schema 文件只读（Windows read-only 属性）：`run_cost_report available: True attempts: 1`；`health readonly status: 200 metrics available: True budget available: True`。
  - 旧 schema 只读缺失 WP2 表：`init_db readonly old raised: RuntimeError ...缺少: 表 llm_attempts, 表 llm_stage_events`。
  - 旧 schema 连接直接调 stats/report（缺表）：`stats available: False`（queue 仍返回）、`report available: False notes: ['遥测表不可读或未迁移: OperationalError']`，不抛异常。
- `wp2_review_check3.py`
  - live 模式 + `LLM_KILL_SWITCH=1`：`analyzed=1 errors=0 http_calls=0 llm_enabled=False`；`attempts count: 0`；stage 均为 `kill_switch`（`value` 为 deterministic/kill_switch）。
  - 0 attempts stats：`stats cost_complete with 0 attempts: True total: 0.0` → 口径不一致（Should-fix 3）。
- `wp2_review_check4.py`
  - `GET /v1/runs` 返回 200，含原始异常 Marker 与 key 形态字符串（`marker present: True keylike present: True`）→ **M2**（脱敏 API 实证）。

既有测试覆盖且本次实际通过的关键点：usage 优先/缺失 estimated 标记、429/5xx/timeout/parse_failed 重试与逐次 attempt、401 不重试且日志脱敏、kill switch 直接 client 与 pipeline（demo 场景）、遥测写入失败不阻断业务、soft/hard 预算（预置超限场景）、job hard 限额保持 queued 且 stale 回收跳过、熔断打开/冷却、设置非法值回退、stage 事件与 `/health`+`/v1/stats/llm` 无原始 ID、job/analyze API 常规错误脱敏、cost-report CLI 分组/估算比例/缺失/除零、迁移表幂等、旧库测试（测试中 drop 表后 `init_db` 两次重建）。

## 5. 未验证 / 剩余风险

- 未做真实 LLM/provider 契约/付费调用；全部为 fake HTTP、本地 SQLite 与临时脚本，不能证明真实 usage 字段变体、真实 429/5xx 行为。
- 未做真实并发 hard budget 竞态压测（100 并发下超额幅度未量化）；未验证多 uvicorn worker 下熔断状态与 health 返回的对应关系（报告已声明进程内状态）。
- 未部署/验证 Docker 容器与 compose 环境（compose 未透传新变量，见 Should-fix 1）；未触碰生产 DB/服务。
- 未对大型生产库快照跑迁移耗时/锁竞争验证；只验证了临时库幂等、当前 schema 只读读取与旧 schema 只读保护行为。
- 未覆盖所有第三方异常文本形态下的脱敏（如 JSON 形态的 `"api_key": "..."` 不在当前 `redact_text` 规则内；报告仅按现有测试与实际 runs 泄露项标注）。
- `article_ref` 为无盐 sha256 前 16 hex，对低熵/可枚举 article id 理论上可被字典还原；若需要严格不可逆/防跨库关联，建议引入服务端密钥 HMAC（现有测试只校验不等于原始 ID 和长度为 16）。
- 遥测写入 SQLite 失败会累计 `write_failures` 但不阻断业务（已验证）；读取预算失败 fail-open 仅做代码检查，未单独做故障注入测试。
- 实施报告 §4 已声明的限制（多 worker 熔断、默认空价格表、无自动恢复调度、遥测无 prune、cache_hit 语义）仍然成立，不因本次审查重复验证而消除。
