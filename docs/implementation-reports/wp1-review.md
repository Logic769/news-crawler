# WP1 独立审查报告（规范符合性 + 代码质量）

- 审查日期：2026-12-31（Asia/Shanghai）
- 审查人：`reviewer-wp1`（独立只读审查，fresh context；不修改业务代码/测试/生产）
- 共享任务：`task-9`（tree `tree-3415291689184691`；关联任务 `wp1`/`wp1-reconcile`/`wp1-embedding`/`wp1-search-api`/`wp1-recovery`/`wp1-ui-copy`）
- 审查对象：`E:\news-insight` HEAD `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef`（分支 `feat/semantic-search`）工作区中的 WP1 实现；`E:\news` 仅作只读对照
- 依据：`E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP1、§1.2、§2、§4）、`E:\news\docs\implementation-reports\system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`、`wp1-implementation-report.md`、`wp1-reconciliation-report.md`
- 边界：未改业务源码/测试/生产配置/数据库/容器；未 commit/push/reset/clean；未创建额外 subagent；仅写入本报告。生产数据库仅以 SQLite `mode=ro` + `PRAGMA query_only=ON` 读取聚合计数/状态，未读取正文/标题/URL/用户明细。

## 1. 结论摘要

**最终结论：FAIL**（存在 2 个未修复的 Must 级问题，见 §4.1）。

- WP1 主体功能（只读脱敏对账、embedding health/有界重试补偿、搜索状态字段与 keyword 补集/fallback、job recovery 视图与默认关闭的自动恢复、用户安全字段）已实现且有 15 个新增测试覆盖；定向测试 15/15、全量 917/917、ruff/mypy/yaml 均通过。
- 但独立复现发现两块关键缺陷：
  1. **Must-1**：`JobManager.recover_due_jobs()` 在把恢复作业提交到后台线程后立即释放了 `ANALYZE_LOCK`，而作业以 `lock_held=True` 跳过自身取锁；整个恢复执行期全局分析锁处于空闲，其他进程/任务可并发执行分析并触发重复 LLM 调用；作业结束时还会再次 `release()` 同一锁对象，存在释放其他持有者 fd/锁的二次释放风险。
  2. **Must-2**：`pipeline.analyze_batch()` 并行分支在某个 future 抛出 `LLMPauseError` 时直接取消剩余 future 并上抛，**未消费同一批已成功/在途已完成的结果**；这些文章的 LLM attempt 已产生费用却未落库，恢复/重启后会被重新分析并再次计费，违背 WP1 验收“未丢已成功阶段、无重复计费”。
- 另有 5 项 Should 级问题（手动 resume 遇锁忙会丢失暂停作业、WP1 CLI 测试污染全局 `ANALYZE_LOCK` 导致测试顺序相关失败、embedding dry-run/health 在缺失库上创建文件并抛未捕获异常、并发补偿的 retryable 状态竞态、健康/搜索热路径的未压测开销）与部署/报告差异，见 §4.2。
- 默认开关安全已核实：`JOB_AUTO_RECOVERY_ENABLED` 默认 `False`（`app/settings.py:438-440`）；`JOB_RECOVERY_MAX_ATTEMPTS` 默认 3；`EMBEDDING_TAIL_LIMIT` 默认 64 且只走本地模型、不调用付费 LLM。
- “未触碰生产”声明与只读证据一致：两库主文件 `mtime_ns/size` 与实现报告对账值一致且审查前后未变，生产仍为 219 pending / analyzed 1029 / embeddings 967 / latest job `1631e89d…` queued+circuit_open、llm_attempts 197 / cost 1.585870 CNY，`.env` 哈希前缀与 WP0 基线一致；WP1 新列/新表在生产库尚不存在（未迁移）。

## 2. 审查范围与方法

- 阅读计划/基线/开放问题/WP1 两份报告，逐项提取 WP1 交付与验收要求。
- 亲自阅读核心实现（不只信报告）：`app/reconcile_health.py`（全 737 行）、`app/backfill_embeddings.py`（全 769 行）、`app/jobs.py`（全 643 行）、`app/lockfile.py`、`app/search_semantic.py`（WP1 相关段）、`app/main.py`（`/health`、`/v1/search`、`/v1/stats/embeddings`、jobs 路由与 `_safe_job`）、`app/pipeline.py`（暂停/收尾嵌入分支）、`app/db.py`（schema/迁移/embedding 与 recovery helper/prune 级联）、`app/settings.py`（WP1 默认值）、`app/__main__.py`（WP1 CLI）、`app/prune.py`、`app/analysis_contract.py`（时间解析）、`tests/test_wp1_recovery_visibility.py`（全部 15 项）。
- 独立运行：WP1 测试、相关回归测试、全量 pytest、ruff、mypy、yaml_lint。
- 独立复现（临时目录/临时 DB，脚本经 stdin 运行，不写仓库文件）：① 自动恢复期间的 `ANALYZE_LOCK` 占用状态；② 并行暂停时已完成结果的落库与 LLM attempts 变化；③ 缺失库上的 dry-run/embedding-health 行为；④ 分析锁被占用时管理员 resume 的终态。
- 只读核验生产 DB 文件元数据/聚合计数与 `.env` 哈希前缀（不打印内容），核对“未触碰生产”。

## 3. 逐项验收表

| WP1 交付/验收项 | 结论 | 独立证据（代码/测试/复现） |
|---|---|---|
| 只读 reconciliation 关联 crawler article_id / outbox seq 与 insight ingest、analysis stage、projection、embedding；输出计数与脱敏 ID，不输出正文 | **通过** | `app/reconcile_health.py:29-37` 用 `file:...?mode=ro` + `PRAGMA query_only=ON`，不调 `init_db`/不建表；`:104-459` 仅选择聚合列与脱敏 ID（`_mask` 前 8 位+…）；`:675-687` 输出聚合/前缀/原因，未选 `error`/标题/正文/URL/payload；`tests/test_wp1_recovery_visibility.py:164-246` 断言两库 mtime/size 不变且 SECRET_TITLE/BODY/URL/ERROR/provider detail 均不出现在 JSON；`:248-277` 缺表/旧库容忍与 stage 聚合通过。 |
| legacy 分析 embedding backlog/coverage health 指标 | **通过（有 Should）** | `app/backfill_embeddings.py:118-174` `embedding_health()` 输出 total/covered/missing/stale/backlog/by_category/retryable/state/runtime，不输出 ID/正文；`/health`（`main.py:644-661`，30s 聚合缓存）与 `GET /v1/stats/embeddings`（`main.py:2259-2270`）及 `embedding-health` CLI（`__main__.py:84-86,113-118`）已接入；测试 `:1064-1089`、`:282-357` 覆盖。注意缺失库副作用与全表扫描见 Should-3/5。 |
| 有界补偿命令，按 article_id/hash/model/preprocess 幂等，失败保留 retryable 且退避，不抛未处理异常 | **通过（有 Should）** | `app/backfill_embeddings.py:176-301`（按 model/preprocess/content_hash/hash_version 签名、attempts/退避）、`:304-389`（批次嵌入/落库/失败记 retryable）、`:503-638`（limit/batch/max_attempts/force/dry_run/结构化 unavailable）、`:641-729`（分析尾部有界 best-effort，只本地模型）；`app/db.py:3819-3861` `save_embedding` 成功清状态、`:4043-4131` 状态/退避/摘要、`:416-...`（测试 `:282-430` 验证失败→retryable→退避跳过→成功清除、模型切换不被旧退避阻塞、force、无 `llm_attempts` 增加）。并发状态竞态见 Should-4。 |
| 搜索 API 报告 `embedding_coverage`、`semantic_candidates_truncated`、fallback reason；无 embedding 但 keyword 命中提供 hybrid 补集或“索引更新中”提示；请求内不同步回填 | **通过** | `app/search_semantic.py:288-317,407-530,662-698`；`app/main.py:1832-1946`；测试 `:848-884` 断言 semantic status ok、coverage total3/covered2/missing1/index_state=updating、complement 项 `retrieval=keyword_complement`、`semantic_score=None`、请求后 `article_embeddings` 仍为 2 条；`:887-921` 断言 runtime 异常/provider 文本不外泄、fallback code/message 与 `embedding_coverage.runtime_available` 正确；`:923-954` 断言 semantic vs hybrid keyword 截断位分别准确。 |
| queued+circuit_open/budget 恢复状态协议：冷却到期单次有界 half-open/resume，防止多 resume 重复执行，默认关闭，生产启用另审批 | **不通过（Must-1/Must-2）** | 协议骨架存在：`app/jobs.py:465-570` 用 `ANALYZE_LOCK` + `job_lease_lock` + `BEGIN IMMEDIATE` 条件 `claim_paused_job_recovery`（`db.py:4175-4208`）；同作业并发 resume 在 `job_lease_lock` 下仅一个成功（测试 `:705-758`）；默认关闭与 attempts 上限测试 `:1091-1147` 通过。**但** `recover_due_jobs()` 成功后仍在 `:542-545` finally 释放 `ANALYZE_LOCK`，而 `_run_job` 以 `lock_held=True` 跳过取锁（`:267-270`），并在完成时再次 `release`（`:315-316`）；独立复现见 §4.1 Must-1。恢复后同一 job 不重复分析已落库文章（`:539-656`）只在串行 concurrency=1 场景成立；并行暂停会丢已完成结果并重复计费（§4.1 Must-2）。 |
| 客户端用户安全字段：retry-after、暂停原因、下一步；不展示 internal error_category/provider/stack | **通过** | `app/jobs.py:577-643` `job_recovery_view()` 固定中文文案/枚举，不拼 DB error/provider；`state/paused/reason_code/reason/retry_after/retry_after_seconds/next_action/resume_available/auto_resume*/auto_resume_exhausted` 字段齐全；`main.py:160-167` `_safe_job` 加 `recovery` 且对 `error` 做 `sanitize_stored_error`；测试 `:761-847`（含 API 响应不含 traceback/provider/key 文本）与 `:887-921`（搜索 fallback 不泄漏内部异常）通过；`/health.embedding` 仅输出模型名/计数/枚举原因（无内网地址/ID/正文）。 |
| 默认 flag 安全（自动恢复默认关闭） | **通过** | `app/settings.py:422-446`：`JOB_AUTO_RECOVERY_ENABLED` 默认 `False`、`JOB_RECOVERY_INTERVAL_SECONDS=15`、`JOB_RECOVERY_MAX_ATTEMPTS=3`；`EMBEDDING_RETRY_MAX_ATTEMPTS=3`、base=300/cap=3600；`_env_bool` 对空/非法值回退默认（`settings.py:40-48`）。`EMBEDDING_TAIL_LIMIT=64` 仅本地嵌入、只读 runtime 不可用即返回，不调用 LLM（`backfill_embeddings.py:656-672`）。未修改/未启用生产配置。 |
| 兼容性/迁移风险 | **通过（有部署 Should）** | additive schema：`db.py:262-263,325-337`、`_TABLE_ADDED_COLUMNS` `:801-811`、新索引 `:701-704`、prune 级联 `:2878` 与 `_DRY_RUN_TABLES` `prune.py:102`；`save_embedding` 兼容旧签名（`:3819-3861`）；搜索/job API 新增字段均为 additive，旧字段保留；`reconcile_health` 对缺列/缺表容忍（测试 `:248-277`）；只读已迁移前旧库启动会按 `init_db/_missing_schema`（`db.py:917-939,978-1003`）快失败，需先可写启动一次迁移（实现报告已说明）。未把新环境变量加入 compose/.env.example 见 Should-6。 |
| 测试覆盖：embedding runtime 开关、stage queue off/on、circuit open/close、连续 resume、worker restart、不重复计费、搜索状态 | **部分通过** | 15 项新增测试通过；覆盖 runtime 不可用/后端禁用（`:359-429`）、stage queue on + embedding retryable/恢复（`:959-1061`）、暂停分支补嵌入（`:433-465`）、重启后自动恢复不重分析已落库文章（`:539-656`）、后台单探针一次（`:659-703`）、并发 resume 单执行（`:705-758`）、attempt cap/默认关闭（`:1091-1147`）、搜索状态（`:848-954`）。**缺口**：自动恢复执行期间锁未保持（无测试断言）；并行（concurrency>1）暂停丢失已完成结果/重复计费（未测试）；新增 CLI 测试污染全局锁导致顺序相关失败（Should-2）。 |
| 未触碰生产 | **通过（只读核验）** | 见 §5 生产只读核验；两库主文件 `mtime_ns/size` 与 `wp1-reconciliation-report.md` 记录一致且审查前后未变；counts/job/llm_attempts/cost 未变；`.env` SHA-256 前缀 `3a36b9cf565bcc07`、大小 2194 与 WP0 基线一致；生产库无 `recovery_attempts` 列/`embedding_backfill_state` 表，未执行 WP1 迁移。本审查自身也未写生产。 |

## 4. 问题清单

### 4.1 Must（必须修复；存在未修复 Must 故结论 FAIL）

#### Must-1 自动恢复提交作业后立即释放 `ANALYZE_LOCK`，恢复执行期无全局互斥且存在二次释放

- **严重级别**：Must（P0；并发重复执行/重复计费风险，直接破坏 WP1 恢复协议核心承诺）
- **位置**：`E:\news-insight\app\jobs.py:477-479`（获取 `self._lock`）、`:495-522`（lease + 条件 claim + 提交 `_run(..., True)`）、`:542-545`（`finally: self._lock.release()` 在 `recover_due_jobs` 返回前执行）、`:267-270`（`_run_job` 在 `lock_held=True` 时跳过 `self._lock.acquire`）、`:315-316`（作业结束时再次 `self._lock.release()`）、`:530-538`（取消回调也释放 `_lock`）；`E:\news-insight\app\lockfile.py:98-111`（`release()` 以对象当前 `_fd` 释放 fd 并 `threading.Lock.release()`，非 token 归属，二次释放可能关闭/解锁同进程其他线程刚持有的 fd）。
- **问题说明**：`recover_due_jobs()` 将恢复作业提交给执行器后以 `lock_held=True` 交由后台线程执行，但自己的 `finally` 立即 `self._lock.release()`，此时后台线程往往还没开始或仍在分析。之后：① 其他 worker 的 `recover_due_jobs()`、`POST /v1/jobs` 提交的新作业、同步 `/v1/analyze` 或 CLI 都能再获取 `.insight.analyze.lock` 并发跑分析，可能对同一批未分析文章重复调用 LLM；② 恢复作业结束时 `_run_job` 再调一次 `release()`，若期间同一 `JobManager._lock` 已被本进程其他线程获取，会按当前 `_fd` 释放别人的锁。
- **复现（实际命令输出节选）**：隔离临时目录建库，插入 `queued/circuit_open` 且 `retry_after_at` 已过期的 job，`analyze_batch` 阻塞在 `release` 事件；调用 `JobManager.recover_due_jobs()` 后待 `analyze_batch` 已开始（`started.wait(5)` 成功），用独立 `ProcessFileLock(data_dir=tmp)` 尝试获取同一分析锁：
  ```text
  recover_outcome {'enabled': True, 'recovered': 1, 'job_ids': ['paused-locked…'], 'reason': ''}
  cross_process_ANALYZE_LOCK_acquirable_during_recovered_job = True
  final_status succeeded calls 1
  ```
  另：读取 `_run_job`/`recover_due_jobs` 代码确认恢复线程 `lock_held=True` 且未取锁；`release()` 在 `recover_due_jobs` 返回前已置 `_fd=None` 并可被其他实例获取。
- **影响**：默认关闭时不影响生产；一旦按 WP1 目标启用 `JOB_AUTO_RECOVERY_ENABLED`，恢复期间无法保证“同一时刻只有一个分析批次”，会违背“防止多个 resume 触发重复执行/不重复计费”的上线停止条件；多 worker 部署风险更高。
- **建议修复**：在 `recover_due_jobs()` 中把锁所有权明确移交给后台作业线程：只有未成功提交（或提交失败回滚）时才在本地 `finally` 释放 `ANALYZE_LOCK`；成功提交后设置 `handed_off=True` 跳过 `finally` 释放，由 `_run_job` 最终 `release` 一次（并让取消回调只释放它自己持有的所有权）；或让 `_run_job` 始终自己获取锁，`recover_due_jobs` 仅做短临界区探测/claim；为 `ProcessFileLock` 增加 owner token/重入计数防止误释放他人锁。补充测试：恢复作业阻塞在 `analyze_batch` 期间，外部 `ANALYZE_LOCK.acquire(blocking=False)` 必须返回 False；第二次 `recover_due_jobs` 返回 `busy`；作业完成后锁可获取且只释放一次。

#### Must-2 并行分析暂停时丢弃已完成/在途 future 的结果，恢复后重复分析并重复产生 LLM attempts/费用

- **严重级别**：Must（P0；违反 WP1 验收“worker restart/暂停恢复：未丢已成功阶段、无重复计费”）
- **位置**：`E:\news-insight\app\pipeline.py:914-939`（并行分支 `while remaining`：`done_set` 中任一 future 抛 `LLMPauseError` 时直接 `for pending_future in remaining: pending_future.cancel(); raise`，同一 `done_set` 中尚未遍历到的成功结果及已启动且会完成的其他文章结果不会被 `_consume_result`）、`:937-939`（`executor.shutdown(wait=True)` 等待在途调用完成但结果丢弃）、`:940-969`（暂停分支只提交已消费结果，再补嵌入并上抛）；`:730-` `analyze_batch` 恢复时按 `analyzed_set` 跳过已落库文章（未落库者会重新 `_analyze_one`）。
- **复现（实际命令输出节选）**：2 篇文章、`concurrency=2`；a2 立即抛 `LLMCircuitOpen`（`LLMPauseError` 子类），a1 延迟 0.4s 后调用真实 `_analyze_one`（fake LLM HTTP，每次产生 5 次 `llm_attempts`）；第一次 `analyze_batch` 暂停后检查 DB，再把 `allow` 置真重跑（模拟恢复/重启）：
  ```text
  run 1 PAUSED LLMCircuitOpen calls {'a1…': 1, 'a2…': 1} http_calls 5
    analyzed_rows 0 llm_attempts_by_ref [('19740acb38576ad1', 5)]
  run 2 completed {'scanned': 2, 'analyzed': 2, 'errors': 0} calls {'a1…': 2, 'a2…': 2} http_calls 15
    analyzed_rows 2 llm_attempts_by_ref [('19740acb38576ad1', 10), ('4eebfe1f6b8c258b', 5)]
  ```
  即 a1 的 LLM 调用已成功并记入 `llm_attempts` 5 次，但 `analyzed_articles=0`；恢复后 a1 再次被分析，attempts 由 5 增至 10。
- **影响**：熔断/预算暂停常发生在多篇并发时（某篇触发 `LLM_PauseError`，同批其他篇的已付费调用可能已成功或在途）；恢复/重启后这些文章未落库被重新分析，重复计费且丢已成功阶段。WP1 的 `recover_due_jobs()`/job 恢复只会跳过已落库文章，无法避免此重复。
- **建议修复**：暂停时先耗尽已完成的 future（`done_set` 全部结果 + `remaining` 中 `done()` 的结果）并 `_consume_result` 落库；对未开始的 future 才取消；对已运行在途 future 等待完成并消费其结果（或至少将已完成成功结果提交后再上抛暂停），确保 `_commit_progress()` 在 `_run_embedding_tail` 之前完成；暂停分支继续只对已提交文章补嵌入。补充并发暂停/恢复测试（2+ 篇、concurrency>=2、同时完成/先失败/先成功三种时序），断言恢复后每篇真实 `_analyze_one`/LLM attempts 不再增加、`analyzed_articles` 覆盖 done_set 内所有成功结果。

### 4.2 Should（建议修复/改进；不单独阻断 PASS，但与 Must 一起应处理）

#### Should-1 管理员显式 `resume()` 遇分析锁被占用时，202 后把暂停作业直接标为 failed，丢失 queued/paused 状态

- **位置**：`app/jobs.py:399-463`（resume 先 claim 并重置错误/冷却，再提交 `_run` 且 `lock_held=False`）、`:267-270`（`_run_job` 取 `self._lock` 失败即 `_finish_failed(..., JobQueueFull)`）、`app/main.py:2316-2331`（resume 返回 202）。
- **复现输出**：临时库插入 `queued/circuit_open` 作业，另一 `ProcessFileLock(data_dir=tmp)` 持有分析锁，调用 `manager.resume('paused-busy')`：
  ```text
  resume_http_status queued
  final_state failed internal None JobQueueFull: 已有分析任务正在运行，请稍后再试
  ```
- **说明/影响**：自动恢复路径在锁忙时返回 `busy` 不 claim（无此问题），但管理员手动 resume（或恢复作业提交的 202 后）在另一分析批次运行时会把原本可恢复的暂停作业变成 `failed/internal`，操作员需要重新提交且历史暂停状态丢失；实现报告“显式 resume 并发时其他返回 409/不执行”只对同一作业 lease 成立，对锁被其他批次占用不成立。
- **建议**：resume 在 `BEGIN IMMEDIATE` claim 前先尝试/等待获取分析锁（拿不到返回 409 且不改 DB），或在 `_run_job` 因锁忙失败时对恢复作业回滚为 queued/paused（不置 failed）；补充测试断言锁忙时 resume 返回 409 且 DB 保持 `queued/circuit_open`。

#### Should-2 WP1 新增 CLI 测试污染全局 `ANALYZE_LOCK` 绑定，造成测试顺序相关失败

- **位置**：`tests/test_wp1_recovery_visibility.py:1064-1089`（`test_embedding_health_endpoint_and_cli` 直接 in-process 调 `app.__main__.main()`，`sys.argv=[...,'embedding-health']`）；`app/__main__.py:105-106`（`main()` 无条件 `ANALYZE_LOCK.bind_data_dir(settings.data_dir)`，测试结束后不恢复）；`tests/test_jobs_prune.py:67-115,300-325,386-411` 与 `tests/test_api.py:119-127` 依赖全局 `ANALYZE_LOCK` 解析当前 `DATA_DIR`。
- **独立复现**：单独跑 `tests/test_jobs_prune.py` = **17 passed**；把该 CLI 测试放在前面再跑 `tests/test_jobs_prune.py::test_job_fails_fast_when_analyze_lock_is_held` = **1 failed, 1 passed**（全局锁被绑到上一测试临时目录，导致当前测试获取/互斥语义错位；组合 `test_wp1_recovery_visibility.py test_jobs_prune.py` 得到 **4 failed, 28 passed**）。全量 `pytest -q` 因默认收集顺序恰好让 test_wp1 排在后面而 **917 passed**，但该顺序依赖是真实测试隔离缺陷。
- **建议**：测试中恢复 `ANALYZE_LOCK` 的 `_data_dir`（例如在 `tests/conftest.py` 加 autouse fixture 保存/还原，或 CLI 测试改用子进程/monkeypatch `ANALYZE_LOCK.bind_data_dir` 为无副作用）；或让 `app.__main__.main()` 在 `embedding-health` 等不跑分析的命令分支前不绑定全局锁。

#### Should-3 `embedding-health` / `backfill-embeddings --dry-run` 在缺失库上创建空 DB 文件并抛出未捕获 `OperationalError`；且非严格只读

- **位置**：`app/backfill_embeddings.py:127-128`（`embedding_health` 用 `db.connect`）、`:519-521`（`compensate_embeddings` dry_run 跳过 `init_db` 后仍 `db.connect`）；`app/db.py:857-891`（`connect` 会 `db_path.parent.mkdir(parents=True, exist_ok=True)`、可能执行 `PRAGMA journal_mode=WAL` 写操作）；`app/__main__.py:113-118`（embedding-health 无异常处理）、`:180-196`（backfill-embeddings 仅捕获 `RuntimeError/ValueError`）。
- **复现输出**（`data_dir` 指向不存在子目录，`embedding_backend=local`，未触碰真实库）：
  ```text
  dry_run_missing_raised OperationalError no such table: analyzed_articles db_created= True
  health_missing_raised OperationalError no such table: analyzed_articles db_created= True
  ```
- **影响**：实现报告称 `embedding-health` 为“只读健康统计”、backfill `--dry-run` 为只读统计；实际在数据库路径拼错/尚未初始化时会创建 DB 文件并输出 traceback（CLI 退出非结构化 2 码），对非 WAL 库还可能触发 journal_mode 写入。日常生产库已存在时影响较小。
- **建议**：健康/dry-run 先检查 `settings.db_path.exists()`，内部以 `mode=ro` URI 打开（或至少不创建父目录/不切 WAL），缺表/缺失库返回结构化 `status=unavailable`/`dry_run` 报告并返回明确退出码；`__main__` 捕获 `sqlite3.Error` 输出安全错误。

#### Should-4 并发嵌入补偿的 retryable 状态竞态可留下永久“更新中”状态

- **位置**：`app/backfill_embeddings.py:243-301`（失败后 `_mark_failures` 无条件 upsert retryable）、`:304-389`（批次嵌入与落库）、`app/db.py:3853-3859`（`save_embedding` 成功删 state）、`:3864-3914`（候选只取 signature 缺失文章）、`:3987-3997`/`:4107-4131`（health/coverage 按 state status+model 计 retryable，不校验对应 embedding 是否已有效）。
- **说明**：补偿命令与分析尾部 `embed_missing()` 均无跨进程锁；若两个调用重叠，B 的成功 `save_embedding` 删除了状态后，A 的失败 `_mark_failures` 再把该 article 写为 `retryable`；该 article 已有有效 embedding，不再进入 `missing_embedding_ids` 候选，状态行不会被后续补偿清除，`embedding_health.state`/`search embedding_coverage.index_state` 长期显示 `updating` 且 `retryable>0` 直到文章被 prune（或重嵌）。属于边界竞态，不造成付费 LLM 调用。
- **建议**：补偿命令加分析锁/专用文件锁单实例；或 `_mark_failures`/retry 摘要排除已有有效 embedding 的文章并在 health 清理这类陈旧 state；在 `test_wp1_recovery_visibility.py` 增加并发/交错补偿测试。

#### Should-5 健康/搜索热路径新增未压测开销（5k+ 规模残留风险）

- **位置**：`app/main.py:644-661`（`/health` 每 30s 调 `embedding_health`）、`app/backfill_embeddings.py:133-143` 与 `app/db.py:3864-3914`（`missing_embedding_ids` 全表读取 `analyzed_articles` 的 title/body 并在 Python 计算 sha256，含内容/预处理签名比对；`embedding_retry_summary` 再查 state）、`app/search_semantic.py:473-530`（纯语义搜索在 `missing>0` 时额外执行一次 `db.search_grouped(... include_body=True)`，且 `main.py:1944` 再查一次 coverage；`search_semantic.py:288` 已查过一次）。
- **说明**：实现报告已承认未做 5,000+ 规模压测；当前生产 1,029 analyzed 可承受，但 `/health` 是免鉴权高频端点，全表读取正文并在 Python 哈希会随数据量线性增加 CPU/内存；backlog 期间每次纯语义搜索增加全量 keyword 查询与重复 coverage COUNT，可能影响 SPEC P95（WP0 已记录单 worker 检索超时问题）。
- **建议**：补 5k 规模基准；`/health` 改为缓存/物化或只查廉价 coverage（精确签名 backlog 放到 `/v1/stats/embeddings`/CLI 或低频刷新）；避免在搜索请求内重复计算 coverage；按索引/缓存优化 keyword 补集条件。

#### Should-6 部署透传与文档口径差异（不阻断代码结论，但启用前需补齐）

- **位置/证据**：`app/settings.py:422-446` 新增 7 个 WP1 env；`docker-compose.yml` 与 `.env.example` 检索 `JOB_AUTO_RECOVERY|JOB_RECOVERY|EMBEDDING_TAIL|EMBEDDING_RETRY` 均无匹配（`Select-String` 输出为空），实现报告也已说明“未新增/修改 compose/.env.example，启用需部署侧显式透传”。若运维只在 `.env` 设置 `JOB_AUTO_RECOVERY_ENABLED=1`，当前 compose 白名单不会传入容器，自动恢复仍关闭（安全但功能不可用）；启用前须走审批并补 compose 透传 + `.env.example` 说明。
- **报告口径**：`wp1-implementation-report.md` 称“`backfill_embeddings()`/`embed_missing()` 重写为…无模型/关闭返回结构化不可用，不抛未处理异常”；实际 `backfill_embeddings()`（`app/backfill_embeddings.py:444-449`）在 backend=none/模型不可用时仍抛 `RuntimeError`，结构化 unavailable 只在 `compensate_embeddings()`（CLI 使用）提供；`embed_missing()` 不可用返回 `remaining=-1`（`:657-672`）而非统一报告。建议更新报告或统一 API，避免运维直接调用 `backfill_embeddings()` 时行为不符。

## 5. 生产只读核验（“未触碰生产”声明的独立证据）

- 核验时间：2026-12-31 约 17:04–17:05 +08:00；仅 `os.stat`、文件哈希（只算 `.env` 哈希前缀，不输出内容）及 SQLite `mode=ro` + `PRAGMA query_only=ON` 聚合查询；查询前后主库 `mtime_ns/size` 一致。
- 文件元数据与对账报告一致：
  - `E:\newsdocker\v3\data\news\news.db`：size `44,576,768`，mtime_ns `1798701037915166800`（2026-12-31T07:10:37.915167Z）
  - `E:\newsdocker\v3\data\insight\insight.db`：size `17,362,944`，mtime_ns `1798701524888118800`（2026-12-31T07:18:44.888119Z）
  - `E:\newsdocker\v3\.env`：SHA-256 前缀 `3a36b9cf565bcc07`，size `2194`（与 `system-ux-baseline.md` 记录的配置哈希前缀一致）
- 生产只读聚合：crawler `articles status=ok=1186`；`article_outbox` 仅 `pending=219`；insight `analyzed_articles=1029`、`article_embeddings=967`；最新 job `1631e89d…` 仍 `queued/circuit_open`、`retry_after_at=2026-12-31T07:19:44.000Z`、`finished_at=NULL`；`llm_attempts=197`、`cost_sum=1.585870` CNY；`analysis_jobs` 无 `recovery_attempts` 列、库中无 `embedding_backfill_state` 表（WP1 迁移尚未应用）。
- 结论：审查开始/结束时生产文件元数据、聚合计数与 WP0/对账报告一致；没有 WP1 代码/数据/配置/迁移写入生产的证据；本审查未调用任何生产 HTTP/resume/容器操作，也未写生产 DB。

## 6. 实际执行的命令与结果

（均在 `E:\news-insight`，`.venv`，先清除大小写代理变量）

| # | 命令 | 结果 |
|---|---|---|
| 1 | `foreach($n in 'HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy','NO_PROXY','no_proxy'){ Remove-Item Env:$n -ErrorAction SilentlyContinue }; .\.venv\Scripts\python.exe -m pytest -q tests/test_wp1_recovery_visibility.py` | **15 passed in 10.20s** |
| 2 | `.\venv\Scripts\python.exe -m pytest -q tests/test_wp1_recovery_visibility.py tests/test_wp8_insight.py tests/test_semantic_search.py tests/test_jobs_prune.py tests/test_pipeline.py` | **4 failed, 100 passed in 40.83s**（4 个失败均为此顺序下全局 `ANALYZE_LOCK` 被 WP1 CLI 测试绑定污染，见 Should-2；单独跑 `test_jobs_prune.py` 为 **17 passed**） |
| 3 | 上述 pair 隔离复现：`pytest -q tests/test_wp1_recovery_visibility.py::test_embedding_health_endpoint_and_cli tests/test_jobs_prune.py::test_job_fails_fast_when_analyze_lock_is_held` | **1 failed, 1 passed**（验证测试污染根因） |
| 4 | `.\venv\Scripts\python.exe -m pytest -q` | **917 passed in 228.26s (0:03:48)**（当前默认收集顺序下全绿，与实现报告一致） |
| 5 | `.\venv\Scripts\ruff.exe check app tests tools` | **All checks passed!**（exit 0） |
| 6 | `.\venv\Scripts\mypy.exe` | **Success: no issues found in 77 source files**（exit 0） |
| 7 | `.\venv\Scripts\python.exe tools/yaml_lint.py` | **all 2 YAML files parsed**（exit 0） |
| 8 | 独立脚本：自动恢复期间锁状态（见 Must-1） | `cross_process_ANALYZE_LOCK_acquirable_during_recovered_job = True`；job 最终 `succeeded calls 1` |
| 9 | 独立脚本：并行暂停/恢复计费（见 Must-2） | run1 `PAUSED`、`http_calls 5`、`analyzed_rows 0`、a1 attempts 5；run2 `completed`、a1 calls 2、同一 `article_ref` attempts **5→10**、`http_calls 15` |
| 10 | 独立脚本：缺失库 dry-run/health（见 Should-3） | `OperationalError: no such table: analyzed_articles`，且 `db_created=True` |
| 11 | 独立脚本：锁忙时 resume（见 Should-1） | resume 返回 202/`queued`，最终 `failed internal`、`error` 以 `JobQueueFull:` 开头、`retry_after_at=None` |
| 12 | 只读生产核验（§5） | 两库 mtime_ns/size 前后不变且与对账报告一致；计数/job/attempts/cost 与 WP0 基线一致；生产无 WP1 schema |

说明：所有临时复现脚本通过 stdin 运行于系统临时目录并自行清理，未写入 `E:\news-insight` 或 `E:\news` 源码/测试；pytest 运行只产生常规缓存/临时文件。

## 7. 已通过项与正面质量评价

- `reconcile_health.py` 的只读构造（专用 `_ro_connect`，不调 `init_db`）+ 脱敏输出实现扎实，测试用 SECRET 哨兵与文件 mtime/size 双重断言，未发现正文/标题/URL/error/payload 泄漏，缺表/旧库兼容良好。
- embedding 补偿设计的 signature（content_hash/hash_version/title+body digest + model + preprocess_version）与 attempts 退避/上限/force/结构化报告完整；`save_embedding` upsert 幂等、成功清状态；暂停分支补嵌入只用本地模型且测试断言不新增 LLM attempts；`prune` 已纳入状态表及 article 级联。
- 搜索 API 的 additive 字段设计兼容旧字段，fallback 统一映射为用户安全中文码/文案且不泄漏异常/provider 文本；keyword 补集仅在有缺口时有界执行且不写向量；截断语义（`semantic_candidates_truncated` / `semantic.candidates_truncated` / `semantic.keyword_truncated` / `truncated`）区分清晰并被测试覆盖。
- job recovery 的用户安全视图、默认关闭开关、`queued+circuit_open` 冷却到期判定、条件 claim/lease 设计方向正确；`_safe_job` 对旧 `error` 做脱敏；并发 resume 同一 job 仅执行一次测试通过。
- schema 变更全部为 additive（新列/新表/新索引），旧代码可忽略新字段；只读旧库在迁移前快失败并有明确提示，符合既有迁移策略。

## 8. 未验证项与残余风险

- 未在生产启用 `JOB_AUTO_RECOVERY_ENABLED=1`、未调用生产 resume、未运行生产 backfill-embeddings；生产真实 LLM 恢复探针、多 uvicorn worker 真实并发下的锁/租约行为未验证（隔离测试用同进程多 `JobManager` 模拟，不能替代跨进程实测）。
- 未加载真实 fastembed 权重做真实模型推理/维度/耗时验证；WP1 测试使用假 embedding runtime；真实模型下 `/health` 与补偿的内存/CPU 开销未压测。
- 未验证 5,000+ / 50,000 规模下 `/health`、`/v1/search` 补集与 coverage 查询、`reconcile-health` 的 P95/内存；仅做了 1,029 规模生产只读聚合检查。
- 未实测 SQLite busy/locked 时 `/health.embedding` 与 `/v1/stats/embeddings` 的降级（`embedding_health` 若遇 DB busy 可能让 `/health` 返回 500，未做异常兜底验证）；也未验证只读挂载库上 `embedding-health` CLI（预期可能受 `db.connect` WAL 切换失败/只读保护影响，见 Should-3）。
- circuit breaker 自身仍为进程内状态（WP3 范围，实现报告已列）；恢复后的首个 LLM 调用可能再次触发暂停并由 attempts 上限止损，未在生产做 half-open 实测。
- 生产 `.env`/配置未变与只读证据一致，但无法仅靠只读证明历史上从未有人调用过 resume/HTTP；只能证明审查时点状态/元数据与 WP0/对账记录一致且未发生 WP1 schema 迁移。
- 测试顺序污染（Should-2）意味着报告中的全量 917 通过依赖收集顺序；在并行/随机顺序/单独文件组合下可能暴露失败。

## 9. 最终判定与建议下一步

**FAIL** —— 依据任务规则“有 Must 未修复则 FAIL”。WP1 常规交付质量总体良好（reconciliation、embedding 补偿、搜索状态、用户安全字段、默认开关均合格且测试/门禁通过），但 **Must-1（恢复执行期全局分析锁提前释放/二次释放）** 与 **Must-2（并行暂停丢失已完成结果导致恢复重复计费）** 直接违背 WP1 的恢复协议与“不重复计费”验收，需修复并补针对性测试后再复审。

建议修复顺序：① Must-1（锁所有权交接，补锁持有断言/并发恢复测试）；② Must-2（暂停前消费所有已完成结果，补并发暂停恢复计费测试）；③ Should-1（resume 遇忙返回 409/保留 paused）；④ Should-2（修测试隔离）；⑤ Should-3/4（只读边界与并发状态）；⑥ 5k 基准与部署透传（Should-5/6）在启用生产 flag 前完成。生产侧继续维持默认安全（自动恢复关闭、未迁移、未 resume），任何生产恢复/补偿/flag 启用仍需按计划 §全局规则取得授权并先备份。

---

## 10. 复审结论（2026-12-31，响应实现方修复）

- 复审时间：2026-12-31 约 17:32–17:52 +08:00
- 复审人：`reviewer-wp1`（仍为只读审查；只追加本报告，未改业务代码/测试/生产，未 commit/push）
- 复审范围：`wp1-implementation-report.md` 文末“审查修复说明”、`app/jobs.py`、`app/pipeline.py`、`app/backfill_embeddings.py`、`app/db.py`、`app/main.py`、`app/__main__.py`、`docker-compose.yml`、`.env.example`、`tests/test_wp1_recovery_visibility.py`，并重跑原始复现探针、组合测试、全量与静态门禁。

### 10.1 复审结论摘要

**最终结论：PASS**（原 2 个 Must 与 S1–S5 均已修复并经独立验证；无剩余 Must）。

| 原问题 | 修复核查（代码） | 独立验证证据 | 结论 |
|---|---|---|---|
| Must-1 自动恢复提前释放 ANALYZE_LOCK / 二次释放 | `app/jobs.py:587-609`：提交成功后 `lock_handed_off=True`，`finally` 仅在未成功提交时释放锁；后台 `_run(..., lock_held=True)` 由 `_run_job` 全程持有并在终态后唯一释放（`:256-260` 早期失败路径与 `:315-316` 正常路径各释放一次）；取消回调仅在 future 未启动被取消时释放（`:593-601`）。 | 重跑原探针：`recover_due_jobs()` 成功且 `analyze_batch` 阻塞期间，独立 `ProcessFileLock(data_dir=tmp).acquire(blocking=False)` = **False**；并发 `recover_due_jobs()` → `busy`；作业 `succeeded`、调用次数 1；完成后锁可获取一次且再次获取正常（无二次释放异常）。新增测试 `test_recovered_job_holds_analyze_lock_until_completion_and_blocks_others` 通过。 | **通过** |
| Must-2 并行暂停丢已完成结果导致恢复重复计费 | `app/pipeline.py:920-958`：记录首个 `LLMPauseError`/`BaseException`，取消尚未开始的 future，继续等待并 `_consume_result()` 回收同批 done_set 与在途/已完成结果；全部回收后提交并上抛暂停（`:958-987` 暂停分支只补嵌入已提交文章）。 | 重跑原并发探针（2 篇、concurrency=2、a1 延迟成功、a2 暂停）：**run1 PAUSED → analyzed_rows=1、embeddings=1、a1 llm_attempts=5、http_calls=5**；**run2 completed analyzed=1/skipped=1，a1 calls 仍为 1，a1 article_ref attempts 仍为 5（5→5，不翻倍），总 http_calls=10**。新增参数化测试 `test_parallel_pause_persists_completed_results_and_does_not_rebill`（pause_delay=0.0/0.6）通过。 | **通过** |
| S1 锁忙 resume 丢失暂停作业 | `app/jobs.py:399-492`：在 `BEGIN IMMEDIATE` 校验 paused 后、改库前非阻塞获取 `self._lock`；忙则抛 `RuntimeError`（API 409），事务回滚且 DB 保持 `queued/circuit_open`；成功后锁所有权交后台线程；提交失败释放租约/锁并 `_restore_paused_fields`（`:494-519`）。 | 重跑探针：外部锁占用时 `resume()` 抛 `RuntimeError`，DB 保持 `status=queued/category=circuit_open/retry_after_at=2026-12-31T08:20:00.000Z`、error 仍 `LLMCircuitOpen:…`；释放锁后 resume 正常执行并 `succeeded`。新增测试 `test_resume_when_analyze_lock_busy_keeps_paused_and_api_returns_409`（含 API 409）通过。 | **通过** |
| S2 WP1 测试污染全局 ANALYZE_LOCK | `app/__main__.py:108-237` 各非分析命令提前返回，仅在 analyze 分支前 `bind_data_dir`/acquire（`:239-248`）；`tests/test_wp1_recovery_visibility.py:46-49` 增加 autouse fixture 保存/还原 `ANALYZE_LOCK._data_dir`。 | 反向组合 `test_jobs_prune.py + test_wp1_recovery_visibility.py` = **39 passed**；正向污染对 `test_embedding_health_endpoint_and_cli + test_job_fails_fast_when_analyze_lock_is_held` = **2 passed**（原为 1 failed）；`test_wp1 + test_api`（wp1 在前）= **47 passed**。 | **通过** |
| S3 embedding-health / dry-run 严格只读与缺库结构化 | `app/backfill_embeddings.py:40-49` 专用 `_ro_connect`（检查 exists、`mode=ro`、`query_only=ON`，不 mkdir/WAL）；`embedding_health`（`:205-302`）与 `compensate_embeddings(dry_run=True)`（`:643-777`）使用只读连接并返回 `database_available=false/error_code` 或 `status=unavailable/unavailable_reason=database_missing|database_uninitialized`；`__main__.py:113-118,180-225` 输出结构化 JSON 并返回 2，捕获 `sqlite3.Error`；`backfill_embeddings()` 不可用改为结构化返回。 | 重跑探针：缺失目录 `dry_run_missing={status:unavailable, unavailable_reason:database_missing, db_created:False}`、`health_missing={state:unavailable, error_code:database_missing, database_available:False, db_created:False}`；已有空 DB 上 `status/reason=uninitialized`、`health.state=unavailable`、**文件 size/mtime 不变**；`backfill_embeddings(disabled)` 返回 `status=unavailable, embedded=0, failed=0, remaining=-1`。新增测试 `test_embedding_health_and_dry_run_missing_db_is_readonly_and_structured` 通过。 | **通过** |
| S4 并发补偿 retryable 状态竞态 | `app/db.py:4045-4128` `record_embedding_failure` 增加 `text_hash` 条件 SQL `WHERE NOT EXISTS`（匹配有效同模型/同 text_hash/签名兼容 embedding 时跳过并删除陈旧 state）；`app/backfill_embeddings.py:372-432` `_mark_failures` 传入 `text_hash`；`db.py:4149-4188` `embedding_retry_summary` 与 `:3976-4015` `embedding_coverage_summary` 排除已有同模型 embedding 的陈旧 retryable 行。 | 新增测试 `test_concurrent_embedding_success_then_slow_failure_leaves_no_stale_retryable_state` 通过（慢失败与先成功交错后 `embedding_backfill_state=0`、health `ready/backlog=0/retryable=0`；强制写陈旧 state 后摘要仍排除）；WP1 全 22 项通过。 | **通过** |
| S5 热路径开销与环境变量透传 | `app/main.py:644-664` `/health` 调 `embedding_health(..., lightweight=True)`（`backfill_embeddings.py:236-295` 仅廉价 SQL，`backlog_exact=false`）；`main.py:1947-1959` 复用 semantic 已算 coverage，仅 keyword fallback 计算一次；`docker-compose.yml:105-111` 与 `.env.example:134-142` 已加入 7 个 WP1 env（自动恢复默认 `0`）。 | grep 确认 7 key 同时在 compose 与 `.env.example`；新增 `test_wp1_env_exposed_in_compose_and_env_example` 通过；`/health` 与 `/v1/stats/embeddings` 测试通过。实现方 5k 合成基准（精确 health 中位 168.4ms、轻量 health 25.0ms、coverage 4.1ms、缺向量补集搜索 259.8ms vs 全覆盖 120.6ms）为报告记录，本复审未重跑该基准。 | **通过** |

### 10.2 复审实际命令与结果

（均在 `E:\news-insight`，`.venv`，先清除大小写代理变量）

| # | 命令/探针 | 实际结果 |
|---|---|---|
| 1 | `pytest -q tests/test_wp1_recovery_visibility.py` | **22 passed in 10.75s** |
| 2 | `pytest -q tests/test_jobs_prune.py tests/test_wp1_recovery_visibility.py`（反向） | **39 passed in 13.34s** |
| 3 | `pytest -q tests/test_wp1_recovery_visibility.py::test_embedding_health_endpoint_and_cli tests/test_jobs_prune.py::test_job_fails_fast_when_analyze_lock_is_held` | **2 passed in 1.66s** |
| 4 | `pytest -q tests/test_wp1_recovery_visibility.py tests/test_api.py` | **47 passed in 42.02s** |
| 5 | `pytest -q`（全量） | **932 passed in 340.62s (0:05:40)** |
| 6 | `ruff check app tests tools` | **All checks passed!**（exit 0） |
| 7 | `mypy` | **Success: no issues found in 77 source files**（exit 0） |
| 8 | `python tools/yaml_lint.py` | **all 2 YAML files parsed**（exit 0） |
| 9 | 独立探针 M1（恢复作业阻塞期间锁状态） | `cross_process_ANALYZE_LOCK_acquirable_during_recovered_job = False`；`second_recover_reason = busy recovered= 0`；`final_status succeeded calls 1`；作业后 `lock_acquirable_after_job = True`、`lock_reacquirable_after_release = True` |
| 10 | 独立探针 M2（并行暂停/恢复） | run1 `PAUSED`、`analyzed_rows 1`、`embeddings 1`、a1 attempts=5、http_calls=5；run2 `completed analyzed 1 skipped 1`、a1 calls 仍 1、a1 attempts 仍 5（5→5）、http_calls=10 |
| 11 | 独立探针 S1（锁忙 resume） | `RuntimeError`；DB `queued/circuit_open/retry_after_at=2026-12-31T08:20:00.000Z`；释放锁后 resume 成功 `succeeded` |
| 12 | 独立探针 S3（缺失/未初始化库） | `db_created=False`；`database_missing`/`database_uninitialized` 均为 `unavailable`，已有空 DB `file_unchanged=True`；直接 `backfill_embeddings` 返回结构化 unavailable |
| 13 | 只读生产复核（只 stat/哈希前缀/SQLite `mode=ro` 聚合） | news.db `(44576768, 1798701037915166800)`、insight.db `(17362944, 1798701524888118800)` 与初次审查及 WP0/对账记录一致且查询前后未变；`.env` 前缀 `3a36b9cf565bcc07`/2194；ok 1186、pending 219、analyzed 1029、embeddings 967、attempts 197、latest job `queued/circuit_open`、无 WP1 新列/新表（未迁移）。 |

### 10.3 剩余 Must / Should 与残余风险

- **剩余 Must：无。** 原 Must-1/Must-2 已修复并由独立探针与新增回归测试验证。
- **剩余阻断性 Should：无。** 原 S1–S5（含原 Should-6 部署透传与报告口径）已闭环：compose/.env.example 已补 7 个 env（默认保守 `JOB_AUTO_RECOVERY_ENABLED:-0`）；`backfill_embeddings()` 不可用返回结构化；5k 基准已由实现方记录（本复审未独立重跑）。
- **非阻断性残余观察（可留待后续，不影响本次 PASS）**：
  1. `resume()` 在 `executor.submit` 失败的极少数路径中，`_restore_paused_fields()`（`app/jobs.py:494-519`）恢复了 `analysis_jobs` 的 paused 字段，但未恢复同一事务里已重置的关联 `analysis_run` 状态/error 字段；正常运行时 executor 已启动不会触发，建议后续一并回滚 run 字段并补测试。
  2. `/health` 的 `embedding` 现为轻量近似（`backlog_exact=false`，`backlog` 仅按同模型缺行计）；需要精确签名 backlog 的运维/客户端应使用 `GET /v1/stats/embeddings` 或 `embedding-health` CLI（报告与字段已说明）；确认下游未把 `/health.embedding.backlog` 当精确值使用。
  3. 未做真实 fastembed 权重、真实多 uvicorn worker 跨进程自动恢复、生产等价 5k+ 压测与只读挂载 WAL 库上 `embedding-health` 的进一步验证；实现方 5k 合成基准为报告证据（非本复审重跑）；启用生产自动恢复/补偿/迁移仍需授权、备份与 readiness 观察。
  4. `ProcessFileLock` 仍无 owner token/重入计数；本次修复已通过所有权交接、单次释放与取消回调覆盖当前使用路径并通过锁探针，后续若复用该锁对象应补充归属保护。
- **生产未触碰复核**：修复后再次只读检查两库主文件 size/mtime_ns、`.env` 哈希前缀与聚合计数，均与初次审查/WP0 一致；生产仍 219 pending / analyzed 1029 / embeddings 967 / latest job `1631e89d…` queued+circuit_open / llm_attempts 197；生产库仍无 `recovery_attempts` 列与 `embedding_backfill_state` 表；本复审未调用任何生产 HTTP/resume/回填/容器操作。
- **复审边界**：本轮仅追加 `E:\news\docs\implementation-reports\wp1-review.md`；未改业务代码、测试、配置、数据库或生产；未 commit/push/reset/clean。

**复审最终结论：PASS。** WP1 满足本轮规范符合性与代码质量验收（原 Must 已修复并经独立复现验证；默认开关安全；生产未触碰；残余观察与未验证项已明确记录，启用生产自动恢复/迁移前仍需按计划授权与备份）。