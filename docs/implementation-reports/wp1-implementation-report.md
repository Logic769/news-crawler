# WP1 数据可见性与分析恢复路径实施报告（2026-12-31）

## 交接摘要

- **WP 编号 / owner**：WP1 / `wp1-insight`（lead 调度；共享任务 `task-3`）。
- **开始 HEAD + 工作区状态（摘要）**：`E:\news-insight` HEAD `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef`，分支 `feat/semantic-search`；开始时工作区已有大量未提交修改与未跟踪文件（含既有 WP3–WP10 实现），按 WP0 记录保护，不 reset/clean/commit/push，不覆盖既有 dirty 改动。实施期间观察到共享工作区有并行编辑迹象（`app/extractors/organizations.py`、`tools/score_quality_eval.py` 的 mtime 变化）；本次只做最小改动。
- **结论**：WP1 代码与测试完成；生产侧仅做只读对账与 UI/API 契约输出，未修复生产数据缺口（留给负责人授权的运维动作）。

## 修改文件与 API/视觉行为变化

### 修改/新增文件

| 文件 | 变更 |
|---|---|
| `app/backfill_embeddings.py` | 新增 `embedding_health()`、`compensate_embeddings()`；重写 `backfill_embeddings()`/`embed_missing()` 为有界、按 `article_id`/hash/model/preprocess 幂等补偿；失败写 `embedding_backfill_state`（`status=retryable`、attempts、退避 retry_after，不存 provider/正文）；成功清除状态；无模型/关闭返回结构化不可用，不抛未处理异常（CLI 兼容保留） |
| `app/pipeline.py` | 分析成功尾部与 `LLMPauseError` 暂停分支均执行有界本地补嵌入（`EMBEDDING_TAIL_LIMIT`，默认 64）；暂停分支先提交已完成文章并尽量补向量，再上抛暂停；不调用付费 LLM |
| `app/search_semantic.py` | 纯语义模式在有缺失向量时并入有界关键词补集（最多 `HYBRID_KEYWORD_TOP` 篇，article 项 `retrieval="keyword_complement"`）；显式 `semantic_candidates_truncated`/`semantic.*` 截断字段；`embedding_coverage`；不在请求内同步回填 |
| `app/main.py` | `/v1/search` 输出 `embedding_coverage`、`semantic_status`、`fallback_reason`/`fallback_message`、`semantic.fallback_code`，将内部异常映射为用户安全码/文案；`/health` 增 `embedding` 块；新增 `GET /v1/stats/embeddings`；`_safe_job` 输出用户安全 `recovery` 结构 |
| `app/jobs.py` |  paused single-probe 恢复协议：`recover_due_jobs()` + 默认关闭的后台恢复线程；`JOB_AUTO_RECOVERY_ENABLED`、`JOB_RECOVERY_INTERVAL_SECONDS`、`JOB_RECOVERY_MAX_ATTEMPTS`；跨进程分析锁 + 作业租约 + `BEGIN IMMEDIATE` 条件 claim 防重；`resume()` 清理 error_category/retry_after/recovery_attempts；`job_recovery_view()` 仅输出用户安全字段 |
| `app/db.py` | additive schema：`analysis_jobs.recovery_attempts/last_recovery_at`、新表 `embedding_backfill_state`、索引 `idx_analysis_jobs_recovery`/`idx_embedding_backfill_state_retry`；embedding 状态/coverage/retry 与暂停 job 候选/claim helper；`save_embedding` 成功清状态；prune 级联清理状态 |
| `app/prune.py` | `_DRY_RUN_TABLES` 增 `embedding_backfill_state`（保留期清理与 dry-run 覆盖） |
| `app/settings.py` | 新增安全的 WP1 配置（全部默认保守）：`EMBEDDING_TAIL_LIMIT=64`、`EMBEDDING_RETRY_MAX_ATTEMPTS=3`、`EMBEDDING_RETRY_BASE_SECONDS=300`、`EMBEDDING_RETRY_MAX_SECONDS=3600`、`JOB_AUTO_RECOVERY_ENABLED=0`、`JOB_RECOVERY_INTERVAL_SECONDS=15`、`JOB_RECOVERY_MAX_ATTEMPTS=3` |
| `app/__main__.py` | 新 CLI：`reconcile-health`、`embedding-health`；`backfill-embeddings` 增 `--max-attempts/--retry-base-seconds/--retry-max-seconds/--dry-run/--report`；默认输出仍为旧 4 键（可用时），unavailable 时 stderr+exit 2，`--report` 输出完整报告 |
| `app/reconcile_health.py`（新） | 可复用只读对账模块/CLI：`mode=ro`+`query_only`，不迁移不写盘；解析 crawler ok/outbox 与 insight analyzed/embedding/ingest/stage/projection/job，输出聚合与脱敏 ID（前 8 位+`…`）；无正文/标题/URL/error/payload |
| `tests/test_wp1_recovery_visibility.py`（新） | 15 个 WP1 针对性测试（见下） |
| `tests/test_wp8_insight.py`（既有未跟踪文件） | 仅调整 legacy 等价性测试：比较前剥离 WP1 新增 additive 字段，保留原排序/过滤/分数/分页守卫 |
| `app/extractors/organizations.py`、`tools/score_quality_eval.py`（既有未跟踪文件） | 仅最小类型注解修复以通过 `mypy`（不涉及行为） |

未修改生产配置、`.env`、`sources.local.json`、数据库内容、容器、调度器或 worker；未新增/修改 `.env.example`/`docker-compose.yml`（部署时如需启用新 env，需在批准后显式透传）。

### API 变更（全部 additive，旧字段/排序/过滤/错误信封保持兼容）

#### `GET /v1/search`（keyword / semantic / hybrid 均带顶层状态字段）

| 字段 | 类型 | 说明 |
|---|---|---|
| `semantic_status` | `"ok" \| "fallback" \| "not_requested"` | 语义/混合成功=`ok`；请求语义但回退关键词=`fallback`；显式 `mode=keyword`=`not_requested` |
| `fallback_reason` | string 枚举 | 空串或 `embedding_backend_disabled` / `local_model_unavailable` / `embeddings_missing` / `hybrid_rerank_unavailable` / `semantic_unavailable` / `semantic_error`；不输出异常类型/堆栈/provider 细节 |
| `fallback_message` | string | 用户安全展示文案；回退时 `semantic.fallback_reason` 仍含人类可读原因，另加 `semantic.fallback_code`/`semantic.fallback_message` |
| `embedding_coverage` | object | `{model,total,covered,missing,coverage,retryable,index_state,runtime_available}`；`index_state`: `ready`/`updating`/`empty`（缺模型向量或有 retryable 补偿状态时为 `updating`）；`runtime_available`: 当前 runtime 是否可用 |
| `semantic_candidates_truncated` | bool | 仅表示语义候选每类 top-K 截断；旧 `truncated` 仍保留（含 hybrid keyword/complement 截断） |
| `semantic.candidates_truncated` / `semantic.keyword_truncated` | bool | 分项截断 |
| `semantic.keyword_complement_candidates` / `semantic.keyword_complement_truncated` | int / bool | 纯语义关键词补集数量/是否达上限（仅非 hybrid） |
| `groups[].items[].retrieval` | `"semantic" \| "keyword" \| "keyword_complement"` | 结果来源；补集项 `relevance.semantic_score=null`，无重排时 `relevance.score` 使用关键词分 |

行为说明：纯语义且 `embedding_coverage.missing>0` 时，额外执行一次有界关键词查询，把**无当前模型向量但关键词命中**的文章补入结果（最多 `HYBRID_KEYWORD_TOP`，默认 10），并保留 `embedding_coverage.index_state="updating"` 供 Web/Android 显示“语义索引更新中”；请求内不写 `article_embeddings` / 不跑模型回填。索引完整时不执行该额外关键词查询。

#### 作业 API `GET /v1/jobs`、`GET /v1/jobs/{id}`、`POST /v1/jobs`、`POST /v1/jobs/{id}/resume`

新增 `data.recovery`（所有 job 返回；不改变旧字段）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `state` | `"queued" \| "active" \| "paused" \| "terminal"` | 用户可见阶段；暂停态为 `paused`，终态 succeeded/failed 为 `terminal` |
| `paused` | bool | `queued` 且 `error_category in (circuit_open,budget)` 或错误前缀为 LLM 暂停类 |
| `reason_code` | string | `""` / `llm_circuit_open` / `budget_limit` / `job_failed`（不含 provider/stack/error 原文） |
| `reason` | string | 用户安全中文说明（如“LLM 服务暂时不可用，作业已暂停，将在冷却结束后重试”） |
| `retry_after` / `retry_after_seconds` | ISO string / int 或 null | 冷却到期时间与剩余秒数（沿用顶层 `retry_after_at`/`retry_after_seconds`） |
| `next_action` | `"none" \| "wait" \| "auto_resume" \| "manual_resume"` | 客户端下一步：等待冷却 / 自动恢复（flag 开启且未达上限）/ 管理员手动恢复 / 无 |
| `resume_available` | bool | 暂停态可由当前操作员调用 `POST /v1/jobs/{id}/resume`（权限仍由现有 `_require_operator` 控制） |
| `auto_resume` / `auto_resume_enabled` | bool | 本次是否满足自动恢复条件 / 服务端是否开启自动恢复 |
| `auto_resume_attempts` / `auto_resume_max_attempts` / `auto_resume_exhausted` | int/int/bool | 自动恢复已尝试次数、上限与是否耗尽（耗尽后 `next_action=manual_resume`） |

恢复防重与计费：后台恢复循环默认 `JOB_AUTO_RECOVERY_ENABLED=0`；开启后每个间隔最多单探针（`limit=1`），需同时持有 `ANALYZE_LOCK`、作业租约 `job-lease` 与 `BEGIN IMMEDIATE` 条件 claim，并受 `JOB_RECOVERY_MAX_ATTEMPTS` 限制；多 worker/显式 resume 并发时仅一个成功，其他返回 409/不执行。显式 `resume` 仍可用并重置 `recovery_attempts`/清理 `error_category`/`retry_after_at` 与关联 run 状态。

#### health / stats / CLI

- `GET /health`：新增 `embedding` 对象（字段同 `embedding_health()`）；使用既有 30s 聚合缓存，存活探测保留；不含 ID/正文/内网地址。
- `GET /v1/stats/embeddings`：`{"data": embedding_health}`（鉴权同其他 `/v1` 端点）。
- `python -m app embedding-health [--no-probe]`：只读健康统计 JSON；`state`: `ready`/`updating`/`empty`/`unavailable`；`runtime`: `{available,reason}`，reason 枚举含 `embedding_backend_disabled`/`embedding_model_unavailable`/`embedding_runtime_uninitialized`。
- `python -m app backfill-embeddings ...`：有界批量/重试；`--dry-run` 只读统计；`--report` 输出完整补偿报告（含 `status`、`embedded/skipped/failed/remaining`、`attempted`、`skipped_backoff`、`skipped_exhausted`、`retryable`、`backlog_before/after`、`coverage_after`、`unavailable_reason`）；无模型/关闭时不会调用 LLM，默认可用时保持 4 键输出。
- `python -m app reconcile-health --insight-db ... [--crawler-db ...] [--format json|table] [--sample N] [--fail-on-findings]`：只读对账；不读取/输出正文与敏感字段。

## 复现步骤 / 测试新增

生产对账复现见 `wp1-reconciliation-report.md`（命令 + 输出计数 + DB mtime 校验）。本地验证：

```powershell
Set-Location E:\news-insight
foreach($n in 'HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy','NO_PROXY','no_proxy'){ Remove-Item -Path Env:$n -ErrorAction SilentlyContinue }
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check app tests tools
.\.venv\Scripts\mypy.exe
.\.venv\Scripts\python.exe tools/yaml_lint.py
```

新增 `tests/test_wp1_recovery_visibility.py`（15 项）覆盖：

1. 只读 reconciliation：关联计数、脱敏 ID、禁止正文/标题/URL/error 泄漏、前后 DB mtime/size 不变、CLI JSON。
2. reconciliation 对缺失表/空库容忍与 stage_runs 聚合。
3. embedding health + 有界补偿：失败保留 `retryable`/attempts/退避、退避期内跳过、成功后清除状态与 coverage 恢复、重复运行幂等、runtime 调用次数受限、不产生 `llm_attempts`。
4. max_attempts 上限/`--force`、模型/preprocess 版本切换不被旧模型退避阻塞、backend 关闭/模型不可用结构化报告。
5. 分析暂停分支：仅提交已完成文章、用本地 runtime 有界补嵌入、无额外 LLM 计费。
6. 真实分析 job 暂停→DB 冷却过期→新 `JobManager`（worker restart）自动单探针恢复：只补跑未完成文章、已完成文章不重复分析/不重复 `llm_attempts`、最终 embedding 覆盖恢复、`recovery_attempts=1`。
7. 后台自动恢复循环：到点单次执行，额外等待后不重复执行。
8. 并发 resume：两个 manager 同时恢复只执行一次，第二次失败；完成后再次 resume 返回不可恢复。
9. job `recovery` 视图/API 用户安全字段：冷却倒计时、manual/auto next_action、耗尽转 manual、失败终态无恢复，且不泄漏 traceback/provider/key 文本。
10. search API：coverage、keyword complement、`retrieval` 标记、无请求内回填；显式 keyword 仍无 `semantic` 块；回退码/文案不泄漏内部异常；runtime 不可用/`semantic_error` 分类。
11. 语义候选截断与 hybrid keyword 截断字段区分。
12. stage queue on：embedding 阶段失败保持 `retryable` 且不阻塞 6 必需阶段投影；补齐后 coverage 恢复、stage 成功。
13. `/v1/stats/embeddings`、`/health.embedding` 与 `embedding-health` CLI。
14. 自动恢复开关关闭不动作、达到 `max_attempts` 不自动恢复、显式管理员 resume 仍可执行。
15. reconciliation 缺失表兼容（同上合并计数）。

## 定向与全量命令、实际结果

| 命令 | 结果 | 备注 |
|---|---|---|
| 基线相关子集（`test_jobs_prune/test_search_api/test_semantic_search/test_wp7_embeddings`） | 95 passed (23.97s) | 修改前基线 |
| 修改后相关既有套件（search/jobs/pipeline/telemetry/wp3_migration/wp4_stage_queue/wp7_embeddings） | 185 passed (55.41s) | 回归通过 |
| `tests/test_wp1_recovery_visibility.py` | **15 passed** (17.23s) | 本次新增 |
| `tests/test_wp8_insight.py` | 27 passed (8.15s) | legacy 等价性比较已剥离 WP1 additive 字段 |
| 全量 `pytest -q`（最终） | **917 passed in 218.46s (0:03:38)** | 清空全部大小写代理变量；无 fail/skip 报错 |
| `ruff check app tests tools` | `All checks passed!` | 最终 |
| `mypy` | `Success: no issues found in 77 source files` | 最终 |
| `python tools/yaml_lint.py` | `all 2 YAML files parsed` | 最终 |
| 生产只读 `reconcile-health` | exit 0；两库主文件 mtime/size 前后不变；脱敏输出无完整 ID/正文 | 见对账报告 |

说明：WP0 基线记录 888 passed（16:07）；本轮新增 15 项测试、最终 917 passed。工作区为多会话共享且期间观察到其他文件 mtime 变化，917−888=29 的差值不全部归因本次修改；本报告只对本次可复现命令与 15 项新增测试负责。

## 性能 / 质量 / 操作次数对比

- **不改变 LLM 质量与计费路径**：补嵌入只使用本地 `model_runtime`；暂停分支有界（默认 64 篇/批）；测试断言补嵌入不增加 `llm_attempts`。已有语义排序/过滤/分数与旧实现等价（`test_wp8_insight.py` 27 项通过）。
- **搜索热路径**：仅增加轻量 SQL COUNT 覆盖率统计；`missing>0` 的纯语义搜索才额外执行有界关键词查询并最多补 `HYBRID_KEYWORD_TOP`（默认 10）篇；索引完整时无额外关键词查询；不在请求内写向量/回填。语义候选 top-K 语义不变。
- **健康指标**：`/health` 的 `embedding` 与 `/v1/stats/embeddings` 使用 `embedding_health()`（仍需一次 analyzed 扫描计算精确签名 backlog，/health 使用 30s 缓存）；大数据量下如需常驻指标可后续物化，本轮未做压测。
- **恢复操作**：自动恢复默认关闭；开启后每间隔最多 1 个探针，受 `JOB_RECOVERY_MAX_ATTEMPTS`（默认 3）限制；文件锁+租约+条件更新防并发重复执行，测试断言并发只执行一次、已完成文章不重复调用 LLM。

## 隐私 / 迁移 / 部署影响

- **隐私**：新表 `embedding_backfill_state` 仅存 article_id/model/preprocess/content_hash/hash_version/status/attempts/错误类别枚举/retry_after_at/updated_at，不存正文、标题、provider 错误原文或密钥；`recovery` 字段固定文案，不返回堆栈/provider 细节；对账工具只输出前 8 位掩码 ID 与聚合计数；未写 `.env`/`sources.local.json`/生产 DB 正文/用户数据。
- **迁移（additive）**：`analysis_jobs` 增 `recovery_attempts`（默认 0）、`last_recovery_at`；新表 `embedding_backfill_state`；两个新索引；通过既有 `init_db`/`_TABLE_ADDED_COLUMNS`/`_POST_MIGRATION_SQL` 幂等补列/建表/建索引，不改检索归一 `user_version`，不重写历史数据。可写旧库启动时自动升级；只读旧库仍按原机制缺 schema 快失败（需先可写启动一次）；旧版本代码读取新库会忽略新增列/表，向后兼容。
- **部署**：初版未修改 `docker-compose.yml`/`.env.example`/生产配置；审查修复后已将 7 个 WP1 env 加入 news-insight 的 `docker-compose.yml`/`.env.example`（见文末审查修复说明），默认值仍保守；生产 `.env` 未改。若要在容器内显式启用自动恢复或调整补偿上限，需经批准后设置 env。生产 DB 未迁移（只读巡查未写）；启用新镜像后首次可写启动会自动补 schema。
- **操作风险**：生产仍 219 outbox pending、157 未分析、62 缺 embedding、job 暂停；本 WP 未执行任何生产恢复/回填/resume。启用自动恢复前建议先确认上游 LLM 可用并备份 DB。

## feature flag / 回滚

- `JOB_AUTO_RECOVERY_ENABLED=0`（默认关闭）：关闭时仅提供 `recovery` 用户安全状态与显式 `POST /v1/jobs/{id}/resume`；回滚设为 0 即可停止自动探针，已排队作业保留 queued 状态，不丢数据。
- `EMBEDDING_TAIL_LIMIT=0` 可关闭分析尾部补嵌入（仍可用 `backfill-embeddings` 有界补偿）；`EMBEDDING_RETRY_*` 控制退避/重试上限。
- 搜索响应/`recovery` 字段均为 additive；客户端可忽略未知字段；回滚到旧代码不会破坏旧客户端/旧 DB（新增表/列可保留；旧代码不读取）。
- `embedding_backfill_state` 可按现有保留期随 `prune` 清理（已加入 `_DRY_RUN_TABLES`/article 级联删除）。

## 未达标、待决策和证据路径

- **生产数据缺口未修复（需授权）**：219 pending outbox / 157 未分析 / 62 缺 embedding / `queued+circuit_open` job 仍在；本轮严格遵守“不调用生产 resume、不改生产 flag/配置/DB”，未启动 worker/队列。后续需负责人授权：备份 → 恢复/补嵌入/outbox readiness（WP2/WP3）。
- **自动恢复生产启用待审批**：默认关闭；生产中尚未验证真实 LLM 恢复探针与多 uvicorn worker 并发（隔离测试用两个 `JobManager` + 进程文件锁/租约模拟跨 worker）。
- **circuit breaker 仍为进程内状态（WP3 范围）**：本 WP 的恢复协议持久化了 job 的暂停/冷却/恢复尝试，但 `telemetry` 熔断器仍是进程内；若某 worker 的熔断状态未过冷却，恢复后的首个 LLM 调用可能再次暂停并由 attempts 上限止损。共享熔断状态留待 WP3。
- **未验证真实本地模型推理**：embedding 测试均用假 runtime（含失败/维度不符/不可用），未加载真实 fastembed 权重；`EMBEDDING_BACKEND=none`/无法加载模型的结构化不可用路径已测。
- **性能边界**：未做新增 health/对账查询在 5,000+ 真实规模的长测；未对 `/health` 的精确 backlog 扫描做压测。
- **共享工作区**：未 commit/push/reset/clean；`tests/test_wp8_insight.py` 与两个既有未跟踪文件的微小改动需 lead 最终 diff 审核；其他并行会话活动已如实记录。
- **证据路径**：
  - 对账报告：`E:\news\docs\implementation-reports\wp1-reconciliation-report.md`
  - 本报告：`E:\news\docs\implementation-reports\wp1-implementation-report.md`
  - 代码/测试：`E:\news-insight\app\reconcile_health.py`、`app/backfill_embeddings.py`、`app/pipeline.py`、`app/search_semantic.py`、`app/main.py`、`app/jobs.py`、`app/db.py`、`app/settings.py`、`app/__main__.py`、`app/prune.py`、`tests/test_wp1_recovery_visibility.py`、`tests/test_wp8_insight.py`
  - 全量结果：`917 passed in 218.46s`；ruff/mypy/yaml 最终结果见上。

## 是否触碰生产（本计划默认否）

**未写生产**：仅以 SQLite `mode=ro` + `query_only=ON` 只读查询 `E:\newsdocker\v3\data\news\news.db` 与 `E:\newsdocker\v3\data\insight\insight.db`（对账前后主文件 mtime/size 未变）；未发生产 HTTP、未调用 `/v1/jobs/{id}/resume`、未启动/停止容器或 worker、未改生产环境变量/flag/数据库/调度器。未触碰 `E:\newsdocker\v3` 之外的运行配置；未 commit/push。

---

## 审查修复说明（2026-12-31，响应 `wp1-review.md` FAIL）

独立审查 Must-1/Must-2 与 Should-1..6 已全部处理；本轮只改 `E:\news-insight` 与 WP1 报告/测试，未触碰生产。以下为追加修复记录（与上文冲突处以本节为准）。

### M1（Must）恢复作业 ANALYZE_LOCK 所有权与二次释放

- `jobs.py`：`recover_due_jobs()` 获取 `self._lock` 后，成功提交后台 `_run(..., lock_held=True)` 即设置 `lock_handed_off=True`，`finally` 只在**未成功提交**时释放锁；后台 `_run_job(lock_held=True)` 全程持有该锁并在终态写入后**仅释放一次**；future 在启动前被取消时由取消回调释放一次（不会与 `_run_job` 重复）。提交失败时释放作业租约/分析锁并 `_restore_paused_job()` 回滚暂停状态。
- 回归测试：`test_recovered_job_holds_analyze_lock_until_completion_and_blocks_others` —— 恢复作业阻塞在 `analyze_batch` 期间，独立 `ProcessFileLock(data_dir=tmp)` 获取返回 False；并发 `recover_due_jobs()` 返回 `busy`；并发 `resume()` 被拒；执行次数=1；作业完成后锁可正常获取一次、再次获取也无二次释放异常，`recovery_attempts=1`。

### M2（Must）并行暂停未消费已完成结果导致重复分析/重复计费

- `pipeline.py`：并行分支遇到任一 future 抛 `LLMPauseError` 时，记录首个暂停错误；**取消尚未开始的 future**，对同批 `done_set` 其余结果与已经在途/已完成的 future 继续等待并 `_consume_result()` 落库；全部回收后提交事务，再上抛暂停错误进入暂停分支（仅对已提交文章补嵌入）。非暂停异常同样先回收/提交再上抛。
- 回归测试：`test_parallel_pause_persists_completed_results_and_does_not_rebill` 参数化 `pause_delay=[0.0, 0.6]`（暂停先于/晚于另一篇完成），concurrency=2：run1 暂停后 `analyzed_articles` 已包含 a1、`runs.analyzed=1`、a1 已写 embedding、a1 `llm_attempts` 成功数 >0；run2 只分析 a2（skipped=1），a1 的 `article_ref` attempts 不增加、真实分析调用 a1 仍为 1、最终 2 篇 analyzed + 2 条 embedding。

### S1（Should）分析锁忙时管理员 resume 保持 paused / 409

- `jobs.py`：`resume()` 在 `BEGIN IMMEDIATE` 校验 paused 状态后、改动数据库前非阻塞获取 `self._lock`；锁被其他批次占用时抛 `RuntimeError`（API 映射 409），回滚事务，DB 保持 `queued/circuit_open` 与原 `retry_after_at`；成功后锁所有权同样交给后台 `_run(..., lock_held=True)`，提交失败则释放锁并回滚暂停字段。
- 回归测试：`test_resume_when_analyze_lock_busy_keeps_paused_and_api_returns_409` —— 外部锁占用时直接 `resume()` 抛 RuntimeError、API `POST /v1/jobs/{id}/resume` 返回 409，job 仍为 queued/circuit_open、`retry_after_at` 不变、`analyze_batch` 调用 0 次；释放锁后显式 resume 成功且仅执行 1 次。

### S2（Should）WP1 CLI 测试污染全局 ANALYZE_LOCK

- `app/__main__.py`：不再在参数解析后无条件 `ANALYZE_LOCK.bind_data_dir(...)`，仅在实际执行 `analyze` 分支前绑定/获取全局分析锁；`embedding-health`/`backfill-embeddings`/`prune`/`init` 等命令不再修改进程全局锁绑定。
- `tests/test_wp1_recovery_visibility.py`：增加 autouse fixture 保存/还原 `ANALYZE_LOCK._data_dir`，并断言 CLI 调用后全局锁绑定未变化。
- 组合验证：`tests/test_wp1_recovery_visibility.py + test_jobs_prune.py + test_pipeline.py + test_semantic_search.py` = **84 passed**；反向 `test_jobs_prune + test_wp1_recovery_visibility` = **39 passed**。

### S3（Should）embedding-health / --dry-run 严格只读与缺失库结构化错误

- `backfill_embeddings.py`：新增只读 `mode=ro` + `PRAGMA query_only=ON` 连接（不 mkdir、不创建 DB、不切 WAL）；`embedding_health()` 与 `compensate_embeddings(dry_run=True)` 使用只读连接；缺失库返回 `database_available=false/error_code=database_missing` 或 `status=unavailable/unavailable_reason=database_missing`，存在但未初始化返回 `database_uninitialized`；`/health` 等传入已有连接时捕获 `sqlite3.Error` 返回结构化不可用。
- `app/__main__.py`：`embedding-health` 缺库时打印结构化 JSON 并返回 2；`backfill-embeddings --dry-run` 缺库时打印结构化报告并返回 2；捕获 `sqlite3.Error`；`backfill_embeddings()` 直接调用 backend=none/模型不可用改为返回 `{embedded:0, skipped:0, failed:0, remaining:-1, status:"unavailable", unavailable_reason:...}`（不再抛 RuntimeError；`embed_missing()` 内部收尾仍保留 `remaining=-1` 形状）。
- 回归测试：`test_embedding_health_and_dry_run_missing_db_is_readonly_and_structured` —— 缺失目录/未初始化空 DB 均不创建/不修改文件（size/mtime 不变）；health 与 dry-run 均结构化 unavailable；CLI 返回码 2 且 JSON 可解析；direct `backfill_embeddings()` 结构化返回。

### S4（Should）并发补偿 retryable 状态竞态

- `db.py`：`record_embedding_failure(..., text_hash=...)` 改为 SQL 条件 upsert：`WHERE NOT EXISTS` 同 article/model/text_hash 且签名兼容的有效 `article_embeddings` 行；若已有有效向量则跳过并清理该 key 的陈旧 state（单条 SQL 在 SQLite 写序列化下与 `save_embedding` 的成功删状态形成两种顺序都干净）。`embedding_retry_summary` 支持仅统计仍缺向量的 article_ids，并在未指定时排除已有同模型 embedding 的陈旧 state；`embedding_coverage_summary` 的 retryable 同样排除已有同模型 embedding 的行。
- 回归测试：`test_concurrent_embedding_success_then_slow_failure_leaves_no_stale_retryable_state` —— 线程 A 失败 runtime 等待，主线程 B 先成功写 embedding 并清 state，A 随后失败进入 `_mark_failures`：最终 `embedding_backfill_state=0`、health `state=ready/backlog=0/retryable=0`；再手工写入陈旧 retryable 行验证摘要仍排除已有效 embedding 的文章。

### S5（Should）健康/搜索热路径与部署透传、5k 评估

- `/health` 的 `embedding` 改为 `embedding_health(..., lightweight=True)`：仅做廉价 SQL 覆盖率/状态计数（`backlog_exact=false`，不再每次全表读取 title/body 计算签名）；精确签名 backlog 由 `GET /v1/stats/embeddings` 与 `embedding-health` CLI 提供（两者仍完整扫描，建议按运维频率调用）。
- `/v1/search` 复用 `search_semantic` 已计算的 `embedding_coverage`，不再对 semantic 结果重复执行 coverage COUNT；仅在 keyword fallback 时计算一次。
- 隔离合成 **5,000 analyzed 行 / 100 缺向量** 基准（临时目录，无网络/无真实模型；仅评估，未改生产）：精确 `embedding_health` 中位 **168.4 ms**（max 313.6ms）；轻量 `/health` 路径中位 **25.0 ms**（max 30.2ms）；`embedding_coverage_summary` 中位 **4.1 ms**；纯语义含 100 缺向量的 bounded keyword 补集搜索中位 **259.8 ms** vs 全覆盖 **120.6 ms**（合成数据全部命中关键词、触发 2,000 候选上限，补集带来约 +120ms 的最坏侧开销；生产 1,029 行可承受，50k+ 或高 QPS 下建议将底层关键词/向量候选进一步索引化并单独压测）。
- 部署透传：7 个 WP1 env（`EMBEDDING_TAIL_LIMIT`、`EMBEDDING_RETRY_MAX_ATTEMPTS`、`EMBEDDING_RETRY_BASE_SECONDS`、`EMBEDDING_RETRY_MAX_SECONDS`、`JOB_AUTO_RECOVERY_ENABLED`、`JOB_RECOVERY_INTERVAL_SECONDS`、`JOB_RECOVERY_MAX_ATTEMPTS`）已加入 `E:\news-insight\.env.example` 与 `E:\news-insight\docker-compose.yml` 白名单（默认保守：自动恢复仍 0）；未修改生产 `.env`，未触碰 `E:\news` 的 compose（WP2 范围）。新增测试 `test_wp1_env_exposed_in_compose_and_env_example` 校验键同时出现于两文件。
- 为通过 ruff，仅修正并行会话留下的 `app/extractors/adapters.py` import 排序（无行为变化）；未改其它无关逻辑。

### 修复后门禁与测试结果（最终）

| 命令 | 结果 |
|---|---|
| `pytest -q tests/test_wp1_recovery_visibility.py` | **22 passed in 9.67s**（原 15 + 新增 7） |
| `pytest -q tests/test_wp1_recovery_visibility.py tests/test_jobs_prune.py tests/test_pipeline.py tests/test_semantic_search.py` | **84 passed in 18.13s** |
| `pytest -q tests/test_jobs_prune.py tests/test_wp1_recovery_visibility.py`（反向顺序） | **39 passed** |
| 全量 `pytest -q` | **932 passed in 189.77s (0:03:09)** |
| `ruff check app tests tools` | `All checks passed!` |
| `mypy` | `Success: no issues found in 77 source files` |
| `python tools/yaml_lint.py` | `all 2 YAML files parsed` |

说明：全量测试运行期间共享工作区有并行会话修改抽取器，曾出现一次瞬时失败（`test_organization_malformed_and_overlong_candidates_rejected`），随后单测复跑通过并完成最终 932 passed；本轮 WP1 修复不涉及该模块行为。原始审查记录见 `E:\news\docs\implementation-reports\wp1-review.md`。生产仍未触碰（未 resume/未回填/未迁移/未改配置），两库主文件状态与此前对账一致。
