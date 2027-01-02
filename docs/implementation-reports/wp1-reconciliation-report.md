# WP1 生产数据可见性只读对账报告（2026-12-31）

- **任务**：WP1（数据可见性与分析恢复路径）— 只读 reconciliation。
- **执行者**：wp1-insight（受 lead 调度）。
- **对账时间（工具 generated_at）**：`2026-12-31T08:53:40.673Z`（Asia/Shanghai 16:53:40）；同一结果在 16:41–16:44 倍分核验一致。
- **证据对象**：`E:\newsdocker\v3\data\news\news.db`、`E:\newsdocker\v3\data\insight\insight.db`（只读 `mode=ro` + `PRAGMA query_only=ON`）。
- **工具**：`E:\news-insight\app\reconcile_health.py`（可复用只读审计 CLI/库函数）；实现与测试见 `tests/test_wp1_recovery_visibility.py`。
- **边界**：未访问任何生产 HTTP/服务，未调用 resume，未启动/重启容器或 worker，未改生产配置/flags，未对数据库执行任何写操作/迁移；仅读取聚合字段与脱敏 ID（前 8 位 + `…`），不读取/输出标题、正文、URL、payload、error、用户信息。

## 1. 复现命令

```powershell
Set-Location E:\news-insight
foreach($n in 'HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy','NO_PROXY','no_proxy'){ Remove-Item -Path Env:$n -ErrorAction SilentlyContinue }
.\.venv\Scripts\python.exe -X utf8 -m app reconcile-health `
  --insight-db E:\newsdocker\v3\data\insight\insight.db `
  --crawler-db E:\newsdocker\v3\data\news\news.db `
  --format json --sample 10
```

只读校验：执行前后两个主数据库文件的 `(mtime_ns, size)` 完全一致（`news.db`：`(1798701037915166800, 44576768)`；`insight.db`：`(1798701524888118800, 17362944)`；最后一次复核 `unchanged=True`）。工具不连接 crawler API/insight API，不读取 `.env`，不输出正文。

## 2. 聚合计数（对账时点）

### 2.1 crawler `news.db`

| 指标 | 值 | 说明 |
|---|---:|---|
| `articles` 总数 | 7,601 | 全状态 |
| `ok` / `old` / `duplicate` / `no_content` | 1,186 / 5,568 / 496 / 351 | 与 WP0 一致 |
| `ok` 行 `analysis_hash` 非空 / 为空 | 219 / 967 | 新抓取 219 条带 hash；历史 967 条未带 |
| `ok` 行最大 `updated_at` | 2026-12-31 15:09:10 | — |
| `article_outbox` 总数 / `pending` | 219 / **219** | `delivered=0`、`dead=0`、`inflight=0` |
| outbox `seq` 范围 | 1–219 | 无缺口（按 seq 读取聚合） |
| pending `attempts=0` | 219 | 从未尝试投递 |
| pending `change_kind` | created 219 | 无 changed |
| pending 最早/最新 `created_at` | `2026-12-31T07:02:46.923Z` / `2026-12-31T07:09:10.433Z` | 最早 age=5,802s（对账时点） |

### 2.2 insight `insight.db`

| 指标 | 值 | 说明 |
|---|---:|---|
| `analyzed_articles` | **1,029** | 全部 `analysis_state=legacy` |
| 分类分布 | other 632、project_application 166、industry_policy 149、talent_application 36、enterprise_certification 31、funding_subsidy 15 | 合计 1,029 |
| `article_embeddings` | **967** | 模型 `BAAI/bge-small-zh-v1.5`、dim 512（967 行均同模型/维度） |
| 最新 embedding `created_at` | `2026-12-31T02:17:58Z` | — |
| 已分析但无 embedding | **62** | other 53、industry_policy 5、project_application 4 |
| 有 embedding 但无 analyzed | 0 | — |
| 缺向量文章 `analyzed_at` 范围 | `2026-12-31 07:10:48` – `2026-12-31 07:17:36` | 62 篇均晚于最后 embedding 写入 |
| 缺向量文章中已有价值分 / 标签 / 抽取 | 62 / 27 / 9 | 价值分覆盖 62/62，证明分析已落库 |
| 投影总行数 | value_scores 1,029、article_tags 730、extractions 1,479 | 对应 analyzed 1,029 / 508 / 338 |
| `ingest_events` | **0** | 无任何 outbox 事件进入 insight |
| `analysis_runs` / `analysis_stage_runs` / `analysis_article_inputs` | 0 / 0 / 0 | 持久阶段队列未使用（`STAGE_QUEUE_MODE=off`） |
| `analysis_jobs` | 5（succeeded 3、failed 1、queued 1） | 最新见下 |
| 最新 `runs` | id=5，live，scanned 1000，analyzed 62，skipped 781，errors 1，07:10:38–07:18:44 | 对应最新 job |

最新分析 job（脱敏 ID `1631e89d…`）：

| 字段 | 值 |
|---|---|
| status / error_category | `queued` / `circuit_open` |
| created_at / started_at | 2026-12-31 07:10:38 / 2026-12-31 07:10:38 |
| finished_at | NULL |
| heartbeat_at | `2026-12-31T07:18:44.876Z` |
| retry_after_at | `2026-12-31T07:19:44.000Z`（已过期） |
| recovery_attempts / last_recovery_at | 生产库该列在迁移前不存在；对账工具按 0 / NULL 报告 |

## 3. 关联对账（linkage）

| 关联指标 | 值 | 含义 |
|---|---:|---|
| crawler `ok` 总数 | 1,186 | 当前有效文章 |
| insight `analyzed` 总数 | 1,029 | — |
| crawler `ok` 未进入 insight analyzed | **157** | 1,186 − 1,029；ID 全部属于 pending outbox |
| insight analyzed 不在 crawler `ok` | 0 | 无孤儿分析投影 |
| outbox pending 总数 | 219 | — |
| pending 且已分析 | **62** | 与“缺 embedding 62 篇”完全同一集合 |
| pending 且未分析 | **157** | 与 crawler `ok` 未分析集合完全一致 |
| pending 已分析且无 embedding | 62 | 62/62 |
| pending 已分析 hash 对比 | match 0 / mismatch 0 / unknown 62 | 62 篇 analyzed 行 `content_hash` 为空（legacy 分析路径），故无法比对，非 mismatch |
| 已分析无 embedding | 62 | 967/1,029 覆盖 = 93.97% |
| 缺 embedding 且晚于最后 embedding 写入 | **62 / 62** | 时间线强关联 |
| 最新 job 处于 paused（queued+circuit_open） | 是 | retry_after 已过期且未自动恢复 |

## 4. Findings 与原因分析

### 4.1 Findings（与报告工具输出一致）

| code | 级别 | 计数 | 摘要 |
|---|---|---:|---|
| `outbox_pending_unconsumed` | P0 | 219 | article_outbox 219 pending，ingest_events=0；已分析 62、未分析 157 |
| `crawler_ok_not_analyzed` | P0 | 157 | crawler ok 1,186 篇，157 篇未进入 insight analyzed_articles |
| `analyzed_embedding_missing` | P0 | 62 | analyzed 1,029 / embeddings 967，缺 62 条向量（other 53、industry_policy 5、project_application 4） |
| `analysis_job_paused` | P0 | 1 | 最新 job `1631e89d…` queued/circuit_open，retry_after 已过期 |

脱敏样例（工具输出前 10 个，完整列表可按同命令复现；仅前缀 8 位 + `…`）：

- 缺 embedding / pending 已分析：`07021d4d…`、`093bf357…`、`0f131ee2…`、`1058bf5e…`、`129f758c…`、`191db594…`、`19f953a5…`、`1ea8d196…`、`248bbcc4…`、`40a4a129…`
- crawler ok 未分析 / pending 未分析：`02365570…`、`02bf6c25…`、`0500e12a…`、`061869ce…`、`0634a9d6…`、`06b2a337…`、`0711f676…`、`0780b838…`、`07eca82c…`、`088294ee…`

### 4.2 原因分析（基于对账证据与代码事实，非猜测）

1. **157 篇 `ok` 未分析**：crawler `ok` 1,186，insight analyzed 1,029，差集 157 与 pending outbox 中未分析集合**逐 ID 一致**；outbox 219 条全部 `pending`、`attempts=0`、`delivered=0`，且 `ingest_events=0`。说明 outbox drain 从未消费（WP0 记录 `OUTBOX_DRAIN_ENABLED` 未启用），legacy 分析路径通过 crawler `/v1` 直接拉取文章，不经过 outbox；最新 run 只分析了 219 条新 `ok` 中的 62 条后暂停，余下 157 条未进入分析。
2. **62 篇 analyzed 缺 embedding**：缺口集合恰好等于最新分析 run（id=5，analyzed=62）新落库的 62 篇；其 `analyzed_at`（07:10:48–07:17:36）全部晚于该库最后一条 embedding 写入（02:17:58Z）。当前 job 于 07:18:44 进入 `queued/circuit_open`（run errors=1），而 WP1 前 `pipeline.analyze_batch` 只在批次正常完成尾部调用 `embed_missing`，`LLMPauseError` 暂停分支在补嵌入之前直接 `raise`，因此 62 篇已成功分析并写入 value_scores（62/62 存在）却未写入向量。WP1 已在暂停分支补上有界本地补嵌入（默认 64 篇/批）并用 `embedding_backfill_state` 记录 retryable，防止再发生。
3. **job 长期暂停未恢复**：`1631e89d…` 的 `retry_after_at=2026-12-31T07:19:44.000Z` 已过期，但仍为 `queued/circuit_open`、`finished_at=NULL`，无任何恢复尝试。WP1 前不存在自动恢复循环；本次实现恢复状态协议与默认关闭的自动 single-probe（`JOB_AUTO_RECOVERY_ENABLED=0`），仍保留显式管理员 resume；未在生产启用或调用。
4. **62 条 pending 已分析**：同一批新 `ok` 既通过 legacy 分析被消费，又仍在 outbox pending（`content_hash` 对比因 legacy analyzed 行无 `content_hash` 而为 unknown 62，不是 mismatch）。这是双路径并存结果；outbox 启用后需按 WP2 的 seq/幂等/版本规则去重，避免重复分析。
5. **hash unknown 说明**：`analyzed_articles.content_hash` 在这 62 行均为空；因此本工具报告 hash 对比 unknown=62，不据此推断内容不一致。

### 4.3 当前生产数据缺口是否已修复

**否（只读阶段）**：本次未调用生产 resume、未运行生产 `backfill-embeddings`、未启用任何 flag/队列/worker，因此对账时点生产仍为 219 pending / 157 未分析 / 62 缺 embedding / job paused。生产处理需负责人授权，按顺序：备份 → 审批后执行 resume/补嵌入/outbox readiness（WP2/WP3）→ 复核计数。

## 5. 边界与未验证项

- 仅聚合与脱敏 ID；未尝试恢复/关联任何正文或用户数据。
- 未验证 stop-the-world 一致性快照：两个数据库分别只读打开，业务在审计窗口内如被外部写入可能产生极小时间差；本次对账前后两库主文件 mtime/size 未变化。
- 未读取容器日志或 HTTP 状态，未验证上游 LLM/outbox 服务可用性。
- 时间解析按工具 UTC helper 解析库内存储值；`analyzed_at` 为 SQLite 墙钟格式，时间线结论基于“同一库内字符串/UTC 解析后的相对先后”，与 WP0 观察一致。
- 62 篇缺 embedding 的分类与 WP0（other 53 / industry_policy 5 / project_application 4）一致。

## 6. 证据路径

- 对账工具：`E:\news-insight\app\reconcile_health.py`
- 测试：`E:\news-insight\tests\test_wp1_recovery_visibility.py`（含只读、脱敏、缺表容忍、stage 聚合断言）
- 本报告：`E:\news\docs\implementation-reports\wp1-reconciliation-report.md`
- 实现报告：`E:\news\docs\implementation-reports\wp1-implementation-report.md`