# WP11 stage_queue 饿死修复独立复核报告

- 复核时间：2026-12-31（Asia/Shanghai）
- Timeline：tree=`tree-beec32e3d5753222`，任务=`wp4`，共享任务=`task-66`
- 被审仓库：`E:/news-insight`（只读复核；未修改代码/配置/生产/提交；仅写本报告）
- 对比基线：`E:/news/.local/wp11/perf/stage_queue.py.wp11.bak`（50818 bytes）与 `E:/news-insight/app/stage_queue.py`（53528 bytes）
- 隔离：临时脚本/临时 SQLite 均位于 `%TEMP%`（`wp4_queuefix_check2.py`、`run_pytest_clean.py` 等）；未调用真实 LLM/生产；未回显密钥/正文/prompt
- 本文件为唯一写入文件：`E:/news/docs/implementation-reports/wp4-queue-fix-review.md`

## 1. 结论

**PASS（该最小修复可接受，无 Must-fix）。**

`app/stage_queue.py` 相对 WP11 备份**仅改动 `_claim_once()`**（当前 518-662 行；备份对应 518-625 行）：候选筛选由固定 `LIMIT batch*4` 窗口改为**按依赖层级分桶 + 桶内 keyset 分页**，最多扫描填满 batch 或队列耗尽。修复正确消除了 100 条同事务入队时“未就绪阶段占满固定窗口、ready 阶段被饿死”的问题；claim 的依赖判断、`lease_epoch` 条件 UPDATE、失败级联、run 状态更新、重试/退避筛选、返回行字段与函数签名均保持不变。独立脚本验证 100 条同事务入队最终 700 阶段全部 succeeded、100 篇文章 complete；原备份在同一场景（构造 blocked 行排序在前）返回 0 个 claim，当前实现返回 4 个 ready 阶段。

存在若干非阻断的公平性/维护性/性能边界观察（见 §6），不影响当前 7 阶段契约与本次饿死修复验收。

## 2. 实际 diff 核对

`difflib.unified_diff` 结果仅一个 hunk（`@@ -528,98 +528,139 @@`）：

- 新增 `page_size = max(64, min(int(batch) * 8, 200))` 与 `order_expr = "COALESCE(next_attempt_at, queued_at, created_at, '')"`；
- 硬编码 4 个依赖桶：`('normalize','classify','embedding')` → `('relevance','tags')` → `('extract',)` → `('value',)`；
- 每桶首页查询 `... AND stage IN (...) ORDER BY order_expr ASC, stage_key ASC LIMIT page_size`；后续页追加 keyset 条件 `AND (order_expr > ? OR (order_expr = ? AND stage_key > ?))`，参数 `(last_order, last_order, last_key, page_size)`；
- 逐行处理逻辑（依赖检查、`dep_failed` 标记与级联、blocked 跳过、条件 UPDATE `lease_epoch`、更新 analysis_runs、构造返回 item）与备份逐行一致，仅缩进/包裹进分页循环；
- 桶内 `last_order/last_key` 更新发生在处理每行前（包括被 blocked 跳过的行），分页继续向后；`len(candidates) < page_size` 或空页退出内层，`len(claimed) >= batch` 退出外层/桶循环；
- 事务仍为单个 `BEGIN IMMEDIATE` 短事务，不引入网络/等待；`claim_stages()`、`_claim_once()` 签名不变，其余文件/函数未改。

## 3. 正确性 / 兼容 / 边界分析

### 3.1 依赖就绪与失败级联

- 桶顺序与 `STAGE_DEPENDENCIES` 拓扑一致：relevance/tags 依赖 classify（桶 0）；extract 依赖 classify+tags（桶 2 在桶 1 之后）；value 依赖 classify+tags+extract（桶 3 最后）；normalize/classify/embedding 无依赖（桶 0）。不会领取依赖未满足的阶段。
- 依赖查询、`dep_status == 'failed'` 判定、`_dep_satisfied()`（含 `skipped+superseded` 不算满足）、`dependency_failed` UPDATE、`_cascade_dependents()`、`_refresh_run_status()` 路径原样保留；只是在桶分页内执行。

### 3.2 lease_epoch fencing / 重试 / 退避

- `base_sql` 仍过滤 `status IN ('queued','retryable') AND (next_attempt_at IS NULL OR next_attempt_at <= now) AND (lease_until IS NULL OR lease_until <= now)`；未到期 retryable 行不会被领取。
- 条件 UPDATE 仍是 `WHERE stage_key=? AND status IN ('queued','retryable') AND lease_epoch=?`，`lease_epoch=lease_epoch+1`、`attempt=attempt+1`、`lease_owner/lease_until/heartbeat` 写入与备份一致；`complete_stage` 等 fencing 代码未改。
- 桶内排序仍按 `COALESCE(next_attempt_at, queued_at, created_at)` + `stage_key`；同桶内到期重试优先于新入队行，语义与旧实现一致。

### 3.3 并发 claim / 事务

- 仍用 `BEGIN IMMEDIATE` 串行化写入；候选读取与条件 UPDATE 在同一事务；无条件 UPDATE rowcount!=1 跳过；多 worker 不会重复领取同一 stage。
- 独立实测（C）：两线程 barrier 同时对 100 条入队队列 `limit=4` claim → `claimed=8, unique=8, stages=['classify','embedding','normalize'], running_rows=8, epochs=[1]`，无重复/无越权阶段。

### 3.4 keyset 分页与终止性

- 首页 `LIMIT page_size`；后续页 `(order_expr, stage_key)` 字典序严格递增，`stage_key` 为唯一主键，故不会漏行/重复行；`page_size >= batch`（batch≤100，page_size≤200），一页足够填满 batch。
- 独立实测（E）：桶 1 中 198 条 blocked（classify 未完成）行的 `stage_key` 排在前、仅 2 条 chosen 文章 ready 行的 `stage_key` 排在后；`limit=1`、page_size=64 时越过 4 页（64+64+64+6）后准确 claim 到 chosen 文章的 `relevance`（`claimed=1, is_chosen=True`），未把 blocked 行错误领取。
- 终止性：空页 `break`；不足一页 `break`；单桶无候选时顺序进入下一桶；4 桶都空返回 `[]`。独立实测（D）：空库 `claim` 返回 0（0.0012s）；100 条入队后把 bucket0 全部置为 running/未来 lease、仅保留 400 条 blocked queued 时 `claim` 返回 0 并在 0.027s 终止，无死循环/无写入。

### 3.5 空队列与大 backlog

- 空队列仅多 4 次桶查询（每桶一次首页），返回值/事务行为不变。
- 100 条同事务入队（B）：`ingest_batch` 单批 100 事件 accepted=100，初始 700 阶段全部 `queued`（每阶段 100）；当前 `StageWorkerPool` 处理结果 `claimed=700, succeeded=700, failed=0, projected=100`，最终 `analysis_stage_runs` 全部 700 succeeded、`analyzed_articles` 100 条且全部 `complete`、`active_runs=0`。未出现饿死或漏处理。
- 对照实验（A）：同一 100 条入队 DB 上把 400 条 blocked 行 `stage_key` 置前（`0...`）、300 条 ready 行置后（`f...`），加载备份模块 `stage_queue.py.wp11.bak` 调用 `claim_stages(limit=4)` 返回 **0**（固定前 16 窗口全为 blocked，饿死）；当前实现同一 DB 返回 **4** 个 ready 阶段（classify/embedding/normalize），证明修复命中根因。

## 4. 独立脚本实测结果（`%TEMP%/wp4_queuefix_check2.py`，临时 DB，未改仓库）

| 场景 | 真实输出（摘要） | 结论 |
| --- | --- | --- |
| A 旧备份 vs 当前（100 条同事务入队 + blocked 排序在前） | stages=700, blocked=400, ready=300；`old_claimed=0`；`new_claimed=4`，new_stages=`['classify','embedding','normalize','normalize']` | 修复有效 |
| B 100 条同事务入队全部处理 | accepted=100；初始 queued 每阶段 100；summary `claimed=700, succeeded=700, failed=0, projected=100`；stage_status `succeeded:700`；articles `complete:100`；active_runs=0 | 无饿死 |
| C 两线程并发 claim | claimed=8, unique=8；stages 仅 bucket0；running_rows=8；epochs=[1] | 互斥正确 |
| D 空队列 / 仅 blocked 队列 | empty_claimed=0（0.0012s）；blocked_only_claimed=0（0.027s），remaining_queued=400 | 终止正确 |
| E keyset 跨页 tie-break（198 blocked + 2 ready 越过首页） | blocked_rows=198, ready_rows=2；claimed=1，stage=relevance，article=`...0099`，is_chosen=True | 分页无漏/无错领 |
| F lease/reaper/fencing/重试 | reaped=1；stale_applied=False；fresh_applied=True；rate_limit retryable retry_count=1，Retry-After=12 截断为 5.0s；到期前同 key 不可 claim，到期后 reclaimed attempt=2 | 语义保持 |

说明：B 在复核时机器有大量其它 Python/测试进程并发运行，耗时约 280.65s，仅作正确性证据，不能当作性能基线；实际 WP11 长测数据以 WP11 报告为准。

## 5. 门禁命令与真实结果（Python 进程内清空所有含 proxy 环境键）

使用 `%TEMP%/run_pytest_clean.py`（`os.environ.pop` 所有含 `proxy` 的键并断言清空后调用 `pytest.main`）与 `E:/news-insight/.venv/Scripts/python.exe`。

| 命令 | 真实结果 |
| --- | --- |
| `python -X utf8 %TEMP%/run_pytest_clean.py tests/test_wp4_stage_queue.py -q` | **42 passed in 93.49s**（exit 0，满足 >=42） |
| `python -X utf8 %TEMP%/run_pytest_clean.py -q`（全量） | **879 passed, 5 failed in 665.72s**；5 个失败为 `test_wp4_stage_queue.py::test_transient_provider_errors_map_to_retryable_categories[network_error]`、`[5xx]`、`test_wp6_routing.py::test_settings_defaults_and_invalid_canary_fallback`、`test_wp6_routing.py::test_canary_invalid_sources_fail_closed`、`tests/tools/test_benchmark_api.py::test_self_hosted_isolated_smoke` |
| 失败项逐个复跑 | WP4 两个参数化测试 3 项 `3 passed in 12.65s`；WP6 两项 + benchmark 一项 `3 passed in 7.26s`；均无法复现失败 |
| `python -m ruff check app/stage_queue.py tests/test_wp4_stage_queue.py` | **All checks passed!**，exit 0（本次改动文件） |
| `python -m mypy app/stage_queue.py` | **Success: no issues found in 1 source file**，exit 0（本次改动文件） |
| `python tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |
| 全仓 `ruff check app tests tools` / `mypy` | 失败来自其它并发新增文件：`tools/wp11_perf_harness.py`（如 F821 `tempfile` 未导入、E702 分号等）、`tools/wp11_db_bench.py`、`tests/tools/test_wp1_gold_collect.py`、`tools/build_annotation_packets.py`、`tools/run_frozen_baseline.py`（24 个 ruff / 56 个 mypy，均为 tools 新文件）；`app/` 与 `tests/test_wp4_stage_queue.py` 无新增问题 |

全量失败分析：当前工作区全量测试已从上次 689 增至 **884** 项（含其它并行 WP 新测试与 WP11 tools 测试）。5 个失败全部在单独复跑时通过：WP4 两项位于 `test_transient_provider_errors_map_to_retryable_categories`（WP4 整文件 42 项已独立全绿）；WP6 两项为设置/canary 环境顺序相关；benchmark 一项为 Windows 临时 `server.log` 被并发进程占用导致清理 `PermissionError`。这些失败与 `_claim_once` 的 SQL/分桶改动无调用链关联，判断为并行测试负载/顺序/Windows 文件锁导致；全量未达到全绿如实记录。

## 6. 残余风险 / 非阻断观察（Should，供后续改进）

1. **跨层严格优先级与公平性**：桶按依赖层级严格顺序扫描，低层桶（尤其 bucket0）有持续 backlog 时，高层（relevance/tags/extract/value）会整体排在低层之后；独立脚本 G（20 条，`limit=4`）首次执行顺序 `classify/normalize/embedding` 在前，`relevance/tags/extract/value` 在 22 步后才开始（注：当前工作区已并行接入 WP7 stage_cache，相同内容会命中缓存，G 仅用于观察层级顺序）。对有限 backlog 会完整处理、不会死锁；但持续高速入队时高层阶段可能被长期延迟，且跨桶到期重试（如 bucket1 的 Retry-After 到期）会排在低层新任务之后。若 WP11 延迟指标要求更严格，可考虑在 batch 内保留低层配额上限/跨层轮转。
2. **桶列表硬编码**：`buckets` 是 `STAGE_DEPENDENCIES` 的镜像常量。将来新增阶段若忘记加入 buckets，`claim_stages` 会**永远不领取该阶段**（旧实现曾可领取无依赖的新 stage）；当前契约固定 7 阶段无影响。建议由 `STAGE_DEPENDENCIES` 自动推导层级/加入一致性断言或单测。
3. **keyset 排序表达式与 Python 取值在空字符串边界不一致**：SQL `COALESCE(next_attempt_at, queued_at, created_at, '')` 对 `next_attempt_at=''` 取 `''`，而 Python `str(row["next_attempt_at"] or row["queued_at"] or ...)` 会把 `''` 当假回退到 `queued_at`；若历史/外部数据写入空字符串而非 NULL，跨页 keyset 条件可能漏/重扫。当前代码所有写入均为 `NULL` 或合法 ISO 字符串，无实际触发路径；建议统一用 `if is not None else` 或 SQL `NULLIF` 加固。
4. **大 backlog 性能**：keyset 分页 `page_size<=200`，但缺少 `(namespace, stage, status, order)` 复合索引，且每次 claim 从桶首页重新扫描；当某高层桶存在大量 blocked 行、每次只有少量 ready 或全被跳过时，单次 claim 会扫描整个桶（多次 SELECT）。本次 100 条/D 场景很快（0.027s），WP11 规模未见阻塞；若未来出现 10^5 级 blocked 堆积，建议评估复合索引或持久化游标。
5. **缺少仓库内 starvation 回归测试**：`tests/test_wp4_stage_queue.py` 当前 42 项覆盖既有 lease/retry/复现语义，但本次 `_claim_once` 分桶/keyset 改动未新增对应单元测试（文件 mtime 早于 stage_queue 改动）。建议补：100 条同事务入队、blocked 行排序在 ready 前时旧窗口会饿死的回归；以及跨页 keyset（>page_size blocked + 1 ready）测试。

## 7. 未验证范围

- 未重跑 WP11 2h 长测/生产规模性能与资源曲线；本复核只验证正确性/边界与 100 条入队复现。
- 未验证分布式/多主机 SQLite（既有单机假设不变）。
- 全量测试中的 5 个失败均单独复跑通过，但未在隔离干净工作区重跑完整 884 项（工作区同时有其它 WP 改动与 WP11 tools 测试）；本次结论以 WP4 42 项全绿 + stage_queue 定向验证为准。
