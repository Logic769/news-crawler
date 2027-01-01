# WP0 生产只读快照（2027-01-01 约 12:05 Asia/Shanghai）

- 采集方式：本机 `docker ps` / `docker inspect`（仅镜像、启动时间、挂载、白名单环境变量）与容器内 `sqlite3` 只读 URI（`mode=ro`）SELECT；未执行写入、迁移、重启、resume、drain、模型调用。
- 运行目录：E:\\newsdocker\\v3（按计划为运行目录，不作源码工作区）。

## 容器（v3 栈）

| 容器 | 镜像 | 镜像 ID/启动 | 状态 |
| --- | --- | --- | --- |
| news-v3-crawler-api | news-v3-crawler:1.2.0 | sha256:8550f39… / 2026-12-31T07:02:00Z | Up 21h healthy |
| news-v3-crawler-scheduler | news-v3-crawler:1.2.0 | sha256:8550f39… / 2026-12-31T07:02:41Z | Up 21h |
| news-v3-insight | news-v3-insight:1.2.0 | sha256:1c3d1ac… / 2026-12-31T07:02:05Z | Up 21h healthy |
| news-v3-web | news-v3-web:1.2.0 | sha256:e567a1a… / 2026-12-31T07:02:17Z | Up 21h |

另存在旧栈容器 insight-web / news-insight / news-crawler-scheduler（非 v3 镜像）：本快照只记录其存在，不将其当作 v3 当前版本；未触碰。

## v3 白名单环境（仅列已设置键）

- news-v3-crawler-scheduler: `OUTBOX_DRAIN_ENABLED=`（空）
- news-v3-insight: `STAGE_QUEUE_MODE=off`、`LLM_KILL_SWITCH=0`、`STAGE_CACHE_ENABLED=1`、`QUERY_EMBED_CACHE_ENABLED=1`、`INSIGHT_API_WORKERS=1`、`EMBEDDING_BACKEND=local`、`NEWS_SOURCE_MODE=live`、`INSIGHT_REQUIRE_AUTH=1`、`ANALYZE_CONCURRENCY=8`、`RETENTION_DAYS=90`、`LOCAL_EMBED_MODEL=BAAI/bge-small-zh-v1.5`、`LOCAL_RERANK_MODEL=BAAI/bge-reranker-base`、`SEARCH_MODE=semantic`
- 其余白名单键未设置；未打印任何 key/token/password。

## crawler 库（/app/data/news.db，只读）

- `PRAGMA user_version=13`（当前代码为 v14，未迁移）
- articles：ok 1460 / old 5776 / duplicate 660 / no_content 390（合计 8286）
- article_outbox：pending 493（最早 created 2026-12-31T07:02:46.923Z，最新 2027-01-01T01:05:29.190Z，max seq 493）；无其他状态行
- crawl_runs：2 条；最新 2027-01-01T01:00:00.092Z 开始、2027-01-01T01:05:29.443Z 结束

## insight 库（/app/data/insight.db，只读）

- `PRAGMA user_version=2`（与冻结的 `news-insight-schema.json` 新库同为 2，版本号不能区分后续增量结构）；按表/列与冻结新库基线只读复核对比：生产 30 表/85 索引 vs 基线 39 表/113 索引，缺 9 张表（`concurrency_leases`、`embedding_backfill_state`、`idempotency_keys`、`ingest_article_seq_state`、`llm_budget_reservations`、`llm_circuit_breakers`、`llm_circuit_outcomes`、`query_embedding_cache`、`stage_worker_heartbeats`），5 张既有表缺列（`analysis_jobs`: `recovery_attempts`/`last_recovery_at`；`ingest_events`: `source_seq`；`llm_attempts`: `provider`/`operation`/`reservation_id`；`stage_cache`: `avoided_tokens_est`；`stage_cache_events`: `worker_id`/`avoided_attempts`/`avoided_tokens`/`namespace`）；据此判定为未迁移（只读对比输出见 `insight-schema-diff.txt`）
- analyzed_articles：1029；article_embeddings：1029；analysis_runs 0；ingest_events 0
- analysis_jobs：succeeded 3 / failed 1 / queued 1；queued 的 `1631e89d…` error 摘要为 `LLMCircuitOpen: LLM 供应商错误率熔断开启，已阻止新请求`，created_at 2026-12-31 07:10:38，finished_at NULL
- llm_attempts：199（success 161；按阶段：classify 66 success/24 timeout、extract 11/3、relevance 64/1 client_error/7 timeout、tags 11/1、value 9/2）；费用合计 1.630702 CNY，pricing_version `2026-12-31.deepseek-v4.1-flash-1214.peak-cny`
- 说明：这些只证明当前容器/库快照状态，不代表规范质量或生产验收。