# WP1 生产数据恢复记录（2027-01-01）

- **任务**：共享任务 `task-34`（tree `tree-3415291689184691`；关联工作项 `wp1`、`wp1-recovery`、`wp1-embedding`）。
- **执行者**：`prod-recovery`（受 `lead` 调度）。
- **授权依据**：用户已明确授权“生产数据恢复”，范围包括对 `E:\newsdocker\v3` 生产 SQLite 做备份、恢复暂停的分析作业、分析完成后做 embedding 补偿。
- **是否触生产**：**是（已授权）**。具体写操作与边界见 §7。
- **执行时间窗**：2027-01-01 01:37–01:47（Asia/Shanghai，+08；下文时间未特别标注时均为 +08）。库内 UTC 存储值保留原样并注明。
- **脱敏声明**：本报告仅含聚合计数、表结构/版本、文件大小/哈希、脱敏 ID（前 8 位 + `…`）；不含任何密钥、口令、Token、请求头、正文、标题、URL、payload、用户明细或原始错误详情。验证用脚本从 `E:\newsdocker\v3\.env` 内部读取凭据，未回显。

## 1. 时间线

| 时间（+08） | 动作 | 结果 / 证据 |
|---|---|---|
| 01:40:46 | 只读巡检生产容器、health、news.db / insight.db | 两库仅以 `mode=ro` + `PRAGMA query_only=ON` 查询；证据 `inspect-20270101-014046.json` |
| 01:41:05–01:41:06 | SQLite Online Backup API 备份 `news.db` 与 `insight.db` | 新目录 `E:\newsdocker\backups\prod-recovery-20270101-014105\`；manifest 已写；详见 §3 |
| 01:41:39 | `GET /v1/jobs/1631e89d…`（带服务级 key，未回显） | HTTP 200；`status=queued`、`error_category=circuit_open`、`error_prefix=LLMCircuitOpen`、`retry_after_at=2026-12-31T07:19:44Z`（早已过期） |
| 01:41:47 | 单次 `POST /v1/jobs/1631e89d…/resume` | HTTP **202**；precondition 全部通过；防重 marker 已落盘；未再次调用 |
| 01:42:02 | 首次监控快照 | job `running`；新 `runs.id=6`；`analyzed=1029`、`embeddings=967`、缺 embedding 62；attempts 197→198（首条 LLM half-open 探测成功），cost 1.585870→1.593880 CNY |
| 01:42:22 | 监控快照 | 仍 `running`；attempts 198、analyzed 1029 |
| 01:42:48（库内 UTC 17:42:48.843Z heartbeat） | 作业再次因熔断暂停 | `status=queued`、`error_category=circuit_open`；`retry_after_at=2026-12-31T17:43:48.000Z`；`runs.id=6` finished、scanned 1000 / analyzed 0 / skipped 843 / errors 1，detail 为 `LLMCircuitOpen: ...已阻止新请求`；attempts 199、cost 1.630702 CNY |
| 01:43:02 | 监控脚本识别 `paused_again` 并停止 | 未循环 resume、未改并发/超时/熔断配置；证据 `monitor-20270101-014202.jsonl` |
| 01:43:48 | 只读精确 backlog 检查（`mode=ro` + `query_only`） | analyzed 1029 / embeddings 967 / 缺 62；精确 backlog=62（other 53、industry_policy 5、project_application 4） |
| 01:43:5x–01:44:04 | 生产容器执行有界本地 embedding 补偿 | `embedded=62, skipped=967, failed=0, remaining=0`，exit 0；详见 §5 |
| 01:44:11 | 复查只读计数 | analyzed 1029 / embeddings **1029** / missing **0**；attempts 仍 199、cost 仍 1.630702 CNY（补偿未调用 LLM） |
| 01:44:42 | 回验备份文件与 manifest | sha256、大小、`integrity_check=ok`、user_version、全表行数均匹配，`all_ok=true` |
| 01:44:43 | 运行只读 `reconcile-health` 复核 | analyzed_without_embedding=0；`embedding_backlog.missing_total=0`；outbox pending 219；157 篇 ok 未分析；job 仍 paused；`read_only=true` |

## 2. 只读巡检前后计数

巡检口径：`sqlite3` 只读 URI（`mode=ro`）+ `PRAGMA query_only=ON`；仅聚合查询，不读正文/标题/URL/用户明细。

| 指标 | 恢复前（01:40:46） | 恢复后（01:44:11） | 变化 | 说明 |
|---|---:|---:|---:|---|
| news.db `articles` 总数 | 7,601 | 7,601 | 0 | ok 1,186 / old 5,568 / duplicate 496 / no_content 351 均不变 |
| news.db `ok` 且 `analysis_hash` 非空 | 219 | 219 | 0 | news.db 未写入（文件大小/mtime 前后一致） |
| `article_outbox` pending | 219 | 219 | 0 | 全部 attempts=0、change_kind=created；未启用 drain |
| insight `analyzed_articles` | 1,029 | 1,029 | 0 | resume 未成功提交任何新分析文章 |
| insight `article_embeddings` | 967 | 1,029 | **+62** | 补偿写入 62 条；模型/维度均 `BAAI/bge-small-zh-v1.5` / 512 |
| analyzed 无 embedding | 62 | **0** | **−62** | other 53、industry_policy 5、project_application 4 → 全部清零 |
| embedding 无 analyzed | 0 | 0 | 0 | — |
| `analysis_jobs` 分布 | succeeded 3 / failed 1 / queued 1 | succeeded 3 / failed 1 / queued 1 | 0 | 唯一 queued 仍为 `1631e89d…` |
| 目标 job 状态 | queued / circuit_open | queued / circuit_open | 同状态 | retry_after 由旧值更新为 `2026-12-31T17:43:48Z`；finished_at 仍 NULL |
| `llm_attempts` 总数 | 197 | 199 | **+2** | 均为 resume 后新增的 success；timeout 37 / client_error 1 不变 |
| `llm_attempts` 总 cost（CNY） | 1.585870 | 1.630702 | **+0.044832** | 仅来自 resume 后 2 次成功 LLM 调用 |
| input / output tokens | 268,951 / 130,996 | 277,539 / 134,453 | +8,588 / +3,457 | cache tokens 仍为 0 |
| `llm_stage_events` 总数 | 280 | 296 | +16 | success 159→161、local_inference 113→115、circuit_open 8→16 |
| `runs` 最新 | id=5（2026-12-31 07:10:38–07:18:44） | id=6（2026-12-31 17:41:47–17:42:48） | 新增 1 条 | id=6：scanned 1000 / analyzed 0 / skipped 843 / errors 1 |
| `ingest_events` | 0 | 0 | 0 | outbox 未消费 |
| insight schema `user_version` / 业务表数 | 2 / 30 | 2 / 30 | 0 | 无迁移、无新表/新列；`embedding_backfill_state` 仍不存在 |
| news schema `user_version` | 13 | 13 | 0 | 无变化 |
| insight.db 文件大小 | 17,362,944 B | 17,620,992 B | +258,048 B | 由 resume 记录写入与 62 条向量写入导致；主文件 mtime 更新 |

注：恢复前 news.db 主文件 `size=44,576,768`、`mtime_ns=1798701037915166800`，恢复后完全一致；insight.db 文件变化仅来自已授权的 resume 尝试与 embedding 补偿，巡检本身未写入。

## 3. 备份与校验

- **备份目录**：`E:\newsdocker\backups\prod-recovery-20270101-014105\`
- **方式**：Python `sqlite3` 只读源连接（`file:...?mode=ro`）+ `backup()` Online Backup API；未直接复制活动 `-wal`/`-shm` 文件；备份目标执行 `wal_checkpoint(TRUNCATE)` 后切为 `journal_mode=DELETE`，为单文件自包含副本；备份源连接只读，源主文件大小/mtime 备份前后不变。
- **manifest**：`E:\newsdocker\backups\prod-recovery-20270101-014105\manifest.json`（含源/备大小、sha256、时间、integrity_check、user_version、全表行数、源/备行数一致性）。

| 备份文件 | 大小（B） | SHA-256 | integrity_check | user_version | journal_mode | 全表行合计 | 源/备行数一致 |
|---|---:|---|---|---:|---|---:|---|
| `news.db` | 44,576,768 | `008e1ab0e30bf917e15491f46cfb6ce6acfa989451764387e09f59f9ae92ed8f` | `ok` | 13 | delete | 10,305 | 是（无差异表） |
| `insight.db` | 17,362,944 | `8d0f6cbb70017e520c57c06fe5addf903b0b9ec6b4930e46f2354196a938fdf2` | `ok` | 2 | delete | 5,921 | 是（无差异表） |

关键表行数（备份内，与源一致）：news `articles` 7,601、`article_outbox` 219、`article_archives` 2,366、`crawl_runs` 1、`crawl_run_sources` 58；insight `analyzed_articles` 1,029、`article_embeddings` 967、`analysis_jobs` 5、`llm_attempts` 197、`llm_stage_events` 280、`runs` 5、`article_value_scores` 1,029、`extractions` 1,479、`article_tags` 730。

备份完成后于 01:44:42 再次回验：两文件存在、大小与 sha256 匹配 manifest、`integrity_check` 为 `ok`、user_version 与全表行数匹配，`all_ok=true`。

## 4. 分析 Job 恢复操作与结果

- **目标 job**：`1631e89d10a2430bbb2cc9b10f7bacbe`（报告内脱敏 `1631e89d…`），payload 为 `limit=1000, force=false, concurrency=null`。
- **恢复前条件核验**（01:41:39 API + DB 只读）：`status=queued`、`error_category=circuit_open`、`error` 前缀 `LLMCircuitOpen`、`retry_after_at=2026-12-31T07:19:44.000Z`（距操作时已过约 10 小时 22 分）、heartbeat `2026-12-31T07:18:44.876Z`。
- **调用**：仅 1 次 `POST http://127.0.0.1:28020/v1/jobs/1631e89d10a2430bbb2cc9b10f7bacbe/resume`，返回 **HTTP 202**；凭据在脚本内部从生产 `.env` 读取，未输出 key/请求头。防重 marker `E:\news\.local\wp-recovery\resume_attempted.json` 记录前置条件与调用结果；之后未再调用 resume。
- **执行观察**（`runs.id=6`）：
  - 01:41:47 作业转入 `running`，`started_at=2026-12-31 17:41:47`（UTC 存储值），心跳 `2026-12-31T17:41:47.496Z`。
  - 约 17:41:56 出现首条成功 LLM attempt（half-open 探测成功），随后未再出现其他成功文章落库。
  - 17:42:48 作业再次暂停：`status=queued`、`error_category=circuit_open`、`error` 前缀 `LLMCircuitOpen`、`retry_after_at=2026-12-31T17:43:48.000Z`、`finished_at=NULL`；`runs.id=6` 记录 `scanned=1000, analyzed=0, skipped=843, errors=1`，detail 为 `LLMCircuitOpen: ...已阻止新请求`。
  - 本次恢复窗口新增：`llm_attempts` **+2（均 success）**、cost **+0.044832 CNY**（1.585870→1.630702）、input +8,588 / output +3,457 tokens；`llm_stage_events` **+16**（success +2、local_inference +2、circuit_open +8）。
  - `analyzed_articles` 未增加（1,029→1,029）；2 次成功 LLM 调用未形成已落库分析结果（run 6 analyzed=0），说明生产镜像的暂停路径未持久化已完成文章（见 §6）。
- **停止决策**：按任务约束“再次暂停则停止并报告，不循环 resume/不盲目提高并发或改 timeout/breaker 配置”，监控脚本在 01:43:02 检测到 `paused_again` 后退出，未再进行第二次 resume。

为什么只调用一次仍未成功：生产 `news-v3-insight` 镜像为 `news-v3-insight:1.2.0`（镜像构建时间 `2026-12-31T06:51:35Z`，即 +08 14:51:35），早于 WP1 实现/修复（如暂停分支持久化已完成结果、`JOB_AUTO_RECOVERY_ENABLED`、embedding-health 等）。本次只执行了被授权的 API resume；没有修改容器、镜像或配置。

## 5. Embedding 补偿

- **生产容器现状**：`docker exec news-v3-insight python -m app --help` 仅列出 `analyze, prune, backfill-bodies, backfill-industries, backfill-relevance, backfill-value, backfill-embeddings, download-models, cost-report, init, health`；**不含** WP1 新增的 `embedding-health`/`reconcile-health`，`backfill-embeddings` 也**无** `--dry-run`/`--report`/`--max-attempts` 参数；生产 insight 库无 `embedding_backfill_state` 表。因此未在生产容器内运行不存在的命令，也未为启用新 CLI 而迁移/改镜像。
- **只读 backlog（dry-run 等价检查）**：使用本地 WP1 `app.db.missing_embedding_ids` 通过 `sqlite3` 只读连接（`mode=ro` + `query_only=ON`，不写库、不建表）并配合聚合 SQL：01:43:48 时 `analyzed_articles=1029`、`article_embeddings=967`、LEFT JOIN 缺失 `62`、按签名/max_chars/preprocess_version 计算的精确 backlog `62`（industry_policy 5、other 53、project_application 4）。
- **有界补偿命令**（生产容器内现有 CLI，仅本地嵌入模型，不调用付费 LLM）：
  - `docker exec news-v3-insight python -X utf8 -m app backfill-embeddings --limit 100 --batch 16`
  - 输出：`{"embedded": 62, "skipped": 967, "failed": 0, "remaining": 0}`，exit 0。
- **补偿后验证**（01:44:11 只读巡检 + 01:44:43 reconcile-health）：
  - `analyzed_articles=1029`、`article_embeddings=1029`、`analyzed_without_embedding=0`、`embeddings_without_analyzed=0`、精确 backlog=0、覆盖率 100%。
  - 全部 1,029 条向量均为 `BAAI/bge-small-zh-v1.5`、dim 512；最新向量 `created_at=2026-12-31T17:44:04Z`；自 resume 以来新增向量 62 条，均已写入非空 `text_hash`。
  - 补偿前后 `llm_attempts=199`、cost=1.630702 CNY 未变化，确认补偿未产生 LLM 计费。
  - schema 未变化：insight `user_version=2`、业务表 30 张、`article_embeddings` 列集合不变、无 `embedding_backfill_state`。

## 6. 残余问题与风险

| 残余项 | 当前值 / 证据 | 说明与建议 |
|---|---|---|
| 157 篇 `ok` 未分析 | news `ok=1186` − insight `analyzed=1029` = **157**；`reconcile-health` 报告 `crawler_ok_not_analyzed` 157、`outbox_pending_not_analyzed` 157 | 本次未新建批次；resume 的 run 6 `analyzed=0`，未减少缺口。需 lead 决定后续处理路径（不得擅自新建未授权批次） |
| outbox pending 219 | news `article_outbox` 仍 219 pending、attempts 全 0；insight `ingest_events=0` | 未启用 `OUTBOX_DRAIN_ENABLED`、未启 stage worker、未改配置；按授权范围保持原样 |
| 目标分析 job 再次暂停 | `1631e89d…` 仍 `queued/circuit_open`，`retry_after_at=2026-12-31T17:43:48Z`，heartbeat `2026-12-31T17:42:48.843Z`，finished NULL；`recovery_attempts` 列不存在 | 生产镜像无 WP1 自动恢复协议；按约束未二次 resume。再次恢复前需确认上游 LLM 可用性/超时问题（恢复前已有 37 timeout，本次 2 次 success 后仍触发熔断），并评估升级到包含 WP1 持久化/恢复修复的镜像 |
| 恢复尝试成本与无落库 | attempts 197→199（+2 success）、cost 1.585870→1.630702 CNY（+0.044832），但 run 6 `analyzed=0`、`analyzed_articles` 仍 1029 | 生产旧镜像的暂停路径未提交已完成文章结果（WP1 报告指出该问题并在后续代码修复）；继续 resume 可能再次计费而无产出，建议先由 lead 决策镜像/上游处理 |
| 生产容器缺少 WP1 新 CLI/观测 | 容器 `--help` 无 `embedding-health`/`--dry-run`/`reconcile-health`；insight 库无 `embedding_backfill_state` | 本次用只读 SQL/本地只读工具替代 dry-run 与覆盖核对；未迁移/未重建/未改镜像。后续如需生产原生命令与 retryable 状态，需经审批部署新镜像并迁移 additive schema |
| 备份可回滚性 | `prod-recovery-20270101-014105` 两库备份校验 `all_ok=true` | 本次无破坏性操作、未删除数据；备份保留作为审计与回滚制品 |

## 7. 是否触生产与边界

- **是否触生产**：**是（用户已授权）**。
- **实际生产写操作**（仅以下三类）：
  1. SQLite Online Backup API 从只读源连接备份 `E:\newsdocker\v3\data\news\news.db` 与 `E:\newsdocker\v3\data\insight\insight.db` 到备份目录（不改源库）；
  2. 单次 `POST /v1/jobs/1631e89d10a2430bbb2cc9b10f7bacbe/resume`（HTTP 202），触发 job 运行一次并因熔断再次暂停；
  3. 生产容器内 `backfill-embeddings --limit 100 --batch 16` 写入 62 条 `article_embeddings`（失败 0、剩余 0）。
- **未做**：未修改 `.env`/compose/镜像/容器配置/业务源码；未重启任何容器；未执行 DB 迁移/重建（schema、user_version、表/列集合前后一致）；未启用 outbox drain 或 stage worker；未新建分析批次；未第二次 resume；未 commit/push；embedding 补偿未调用 LLM（仅 resume 过程按授权产生 LLM 调用与费用）。
- **数据敏感性**：报告与所有本地证据 JSON 未保存 key、口令、请求头、文章正文/标题/URL、用户明细；ID 均为前 8 位脱敏；库内错误原文仅保留分类前缀（`LLMCircuitOpen`）。

## 8. 证据路径

- 备份目录：`E:\newsdocker\backups\prod-recovery-20270101-014105\`（`news.db`、`insight.db`、`manifest.json`）
- 恢复记录（本文件）：`E:\news\docs\implementation-reports\wp1-production-recovery-2027-01-01.md`
- 临时证据（未提交，位于 `E:\news\.local\wp-recovery\`）：
  - `inspect-20270101-014046.json`（恢复前只读巡检）
  - `inspect-20270101-014411.json`（恢复后只读巡检）
  - `monitor-20270101-014202.jsonl`（job 运行/再次暂停逐次快照）
  - `resume_attempted.json`（单次 resume 前置条件、HTTP 状态与防重记录）
  - `backlog-before-20270101-014348.json`、`backlog-before-20270101-014411.json`（补偿前后精确 backlog 检查）
  - `post_recovery_summary.json`（恢复后关键状态汇总）
  - `backup_verify.json`（备份 sha256/大小/integrity/行数二次回验）
  - `reconcile-health-after.json`（只读 reconciliation 输出，`read_only=true`）
  - 辅助脚本：`inspect_prod.py`、`backup_prod_recovery.py`、`prod_api.py`、`monitor_job.py`、`backlog_check.py`、`verify_backup.py`、`post_summary.py`
