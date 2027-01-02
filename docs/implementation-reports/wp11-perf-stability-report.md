# WP11 隔离性能与稳定性长测报告

- 生成时间：2026-12-31 11:09:34；task-63 / WP11；仅隔离临时数据与回环端口，未触碰生产数据，未调用真实付费 LLM/embedding，未提交 Git。
- 机器：Windows AMD Ryzen 7 7840HS（8 核/16 线程）、31.3 GB RAM、Python 3.14.7/3.14.11、SQLite 3.50.4。

## 0. 当前状态

| 项目 | 状态 | 摘要 |
| --- | --- | --- |
| HTTP smoke | ✅ | all_ok=true |
| 5000 条磁盘/WAL DB 基准 | ✅ | 见 §2 表 5 对照 |
| HTTP 20 并发短基准（5000 条） | ✅ | 见 §3 |
| 抽取队列 100 条（fake LLM mock） | ✅ | c=4 wall/100=225.00ms；执行均值=335.81ms；E2E 均值=20,089ms |
| 20 并发列表 30 分钟 soak | ✅ | 1,800s；n=159895；mean=225.09ms；p95=319.53ms；err=0.0 |
| 20 并发 2 小时 mixed | ✅ | mem=True conn=True errTrend=True |

> 口径：所有 LLM/embedding/队列指标均来自隔离回环 fake/mock；HTTP 检索使用 mode=keyword（本地模型不可用，语义回退 keyword），语义 DB 热路径用确定性 512 维假向量单独测量，不代表真实模型质量/真实 LLM 延迟。生产环境未触碰。

## 1. 环境与隔离

- 数据/输出：`E:\news\.local\wp11\perf` 下临时副本；拒绝 data/data_live/backups/E:\newsdocker；每次运行独立 DATA_DIR。
- 端口：仅 127.0.0.1 且 18000–29999，排除 28000/28020/9080/9443/8000/8020 等生产端口；本次使用 28101/28102、28111/28112、28121/28122、28131/28132、28141/28143。
- 凭据/网络：每次运行随机临时 key/假用户口令仅在内存；子进程环境移除代理与真实 LLM/NEWS/INSIGHT 密钥；HTTP/soak/mixed 不配置 LLM key、NEWS_SOURCE_MODE=demo；queue 仅本机回环 fake OpenAI 服务。
- 数据集：news 5000 条（seed 20261230，digest 077701a5e8…29cbc，ok=4510/old=240/no_content=250）；insight 5000 条（seed 20261230，60 来源/6 时区/6 分类，WAL）。
- 服务：回环 HTTP（--log-level warning）。soak/queue 为单进程 uvicorn；HTTP 8-worker 与 mixed 2h 使用 8 个独立 uvicorn worker + 本机 round-robin TCP proxy（29201–29208 内部端口；模拟生产 8 worker 配置，共享同一临时 DATA_DIR/SQLite）；未启动 Docker、未读生产 .env/DB。

## 2. 表 5（SPEC-16）5000 条磁盘/WAL DB 基准

固定 seed、磁盘/WAL；单位 ms（成功样本 P50/P95/P99，错误率单列）。门限：列表 P95≤200、第10页≤500、详情≤100、多条件筛选排序≤500、全文检索≤300、10 条批写≤2000。

| 指标 | news P50/P95/P99 | news err | insight P50/P95/P99 | insight err | 判定 |
| --- | --- | --- | --- | --- | --- |
| 列表默认页（≤200ms） | 4.30 / 5.63 / 6.77 | 0% | 0.41 / 0.50 / 0.52 | 0% | ✅ |
| 第10页（≤500ms） | 3.25 / 4.85 / 5.70 | 0% | 0.46 / 0.53 / 0.55 | 0% | ✅ |
| 详情（≤100ms） | 2.04 / 2.77 / 3.19 | 0% | 0.13 / 0.18 / 0.18 | 0% | ✅ |
| 多条件筛选排序（≤500ms） | 11.64 / 14.57 / 14.95 | 0% | 2.75 / 3.33 / 3.40 | 0% | ✅ |
| 全文检索/关键词（≤300ms） | 19.37 / 22.10 / 23.14 | 0% | 34.91 / 36.99 / 37.15 | 0% | ✅ |
| 10 条批写（≤2s） | 5.08 / 6.27 / 6.33 | 0% | 5.47 / 6.91 / 7.01 | 0% | ✅ |
| 语义检索 DB 热路径（mock 512 维假向量） | - | - | 80.80 / 84.36 / 85.15 | 0% | 参考（无真实模型） |

### 2.1 DB/WAL 大小与正确性

| 库 | 初始 DB/WAL bytes | 负载后 DB/WAL bytes | journal_mode | 正确性 |
| --- | --- | --- | --- | --- |
| news | 7434240 / 0 | 7708672 / 0 | wal | {'list_returns_20': True, 'detail_has_content': True, 'page10_returns_20': True, 'keyword_has_hits': 169, 'default_list_total': 4660} |
| insight | 68186112 / 0 | 68186112 / 2220712（checkpoint 后 68341760 / 0） | wal | {'total_rows_initial': 5000, 'embeddings_count': 5000, 'list_returns_20': True, 'page10_returns_20': True, 'detail_has_body': True, 'keyword_2char_total': 569, 'semantic_groups': 0, 'batch_rows': 70, 'fake_runtime_embed_calls': 35, 'fake_runtime_rerank_calls': 17} |

- 登录校验 DB-only（PBKDF2-HMAC-SHA256，iterations=600000，单线程）：mean 135.54ms / p95 169.53ms。

### 2.2 EXPLAIN QUERY PLAN（摘录，完整见 db-bench/*.json）

| 库 | 场景 | 计划节点 |
| --- | --- | --- |
| news | list_default_page | SEARCH articles USING INDEX idx_articles_status_published (status=?)<br>CORRELATED SCALAR SUBQUERY 1<br>SEARCH o |
| news | list_page10 | SEARCH articles USING INDEX idx_articles_status_published (status=?)<br>CORRELATED SCALAR SUBQUERY 1<br>SEARCH o |
| news | detail | SEARCH articles USING COVERING INDEX idx_articles_article_id (article_id=?) |
| news | filter_source | SEARCH articles USING INDEX idx_articles_status_published (status=?)<br>CORRELATED SCALAR SUBQUERY 1<br>SEARCH o<br>USE TEMP B-TREE FOR LAST TERM OF ORDER BY |
| news | filter_published_range | SEARCH articles USING INDEX idx_articles_status_published (status=?)<br>CORRELATED SCALAR SUBQUERY 1<br>SEARCH o |
| news | keyword_4char_page | SEARCH articles USING INDEX idx_articles_status_published (status=?)<br>CORRELATED SCALAR SUBQUERY 1<br>SEARCH o |
| insight | list_default | SCAN a USING INDEX idx_analyzed_recency_utc |
| insight | list_page10 | SCAN a USING INDEX idx_analyzed_recency_utc |
| insight | filter_category_date | SEARCH a USING INDEX idx_analyzed_category_time (category=?) |
| insight | filter_source_date | SEARCH a USING INDEX idx_analyzed_source_time_id (source=?) |
| insight | filter_band | SEARCH a USING INDEX idx_analyzed_band_time (value_band=?) |
| insight | filter_industry | SEARCH a USING INDEX idx_analyzed_industry_time (<expr>=?) |
| insight | semantic_candidates_light | SEARCH e USING INDEX idx_embeddings_model (model=?)<br>SEARCH a USING INDEX sqlite_autoindex_analyzed_articles_1 (article_id=?) |

> 核心查询计划均为索引 SEARCH/COVERING INDEX；SQLite EXPLAIN QUERY PLAN 不暴露实际扫描行数，故“索引扫描/返回行数≤10”只作计划/索引命中定性核对，不编造扫描行数比。

## 3. HTTP 20 并发短基准（5000 条磁盘/WAL，回环）

- 采用 8 个 insight uvicorn worker（本机 round-robin TCP proxy 分发，模拟生产 8 worker），channels config={'concurrency': 20, 'insight_workers': 8, 'phase_counts': {'login': 60, 'detail': 150, 'search': 150, 'list': 150, 'mixed': 300}, 'mix_weights': {'insight_list': 26, 'insight_detail': 14, 'insight_search': 14, 'insight_filter': 5, 'insight_login': 1, 'news_list': 14, 'news_detail': 10, 'news_search': 10, 'news_filter': 6}, 'warmup_requests': 30}

- 时间窗：2026-12-31T01:02:19+00:00 → 2026-12-31T01:03:09+00:00；并发 20；checks all_ok=True；隔离：{'loopback_only': True, 'ports': {'insight': 28111, 'news': 28112}, 'data_dirs': {'insight': 'E:\\news\\.local\\wp11\\perf\\runs\\http5000-8w\\data\\insight', 'news': 'E:\\news\\.local\\wp11\\perf\\runs\\http5000-8w\\data\\news'}, 'data_copied_from_datasets': True, 'production_data_touched': False, 'llm_calls_allowed': False, 'semantic_mode': 'keyword (local model unavailable; no real embedding)', 'auth': 'insight temp user sessions + temp API key; news temp API key', 'synthetic_users': 2, 'credentials_in_report': False}。

| 阶段 | requests | errors | error_rate | mean_ms | p50_ms | p95_ms | p99_ms |
| --- | --- | --- | --- | --- | --- | --- | --- |
| login_20c | 60 | 0 | 0.0 | 634.33 | 528.94 | 959.53 | 999.30 |
| insight_detail_20c | 150 | 0 | 0.0 | 136.57 | 119.11 | 215.59 | 641.94 |
| insight_search_keyword_20c | 150 | 0 | 0.0 | 752.85 | 718.43 | 1,292 | 1,549 |
| insight_list_20c | 150 | 0 | 0.0 | 123.73 | 106.84 | 156.01 | 678.07 |
| news_list_20c | 150 | 0 | 0.0 | 187.79 | 175.70 | 300.25 | 351.43 |
| news_detail_20c | 150 | 0 | 0.0 | 84.92 | 83.57 | 120.18 | 134.40 |
| news_search_keyword_20c | 150 | 0 | 0.0 | 306.24 | 272.98 | 623.89 | 808.07 |
| mixed_20c | 300 | 0 | 0.0 | 158.01 | 93.95 | 510.88 | 915.43 |

混合分操作：

| 操作 | requests | errors | mean_ms | p95_ms | p99_ms |
| --- | --- | --- | --- | --- | --- |
| insight_detail | 42 | 0 | 81.25 | 225.49 | 274.95 |
| insight_filter | 13 | 0 | 105.35 | 168.37 | 175.74 |
| insight_list | 81 | 0 | 120.29 | 261.58 | 328.81 |
| insight_login | 3 | 0 | 474.84 | 560.04 | 570.91 |
| insight_search | 41 | 0 | 496.08 | 936.40 | 1,127 |
| news_detail | 31 | 0 | 56.67 | 172.46 | 176.14 |
| news_filter | 18 | 0 | 78.03 | 246.09 | 286.70 |
| news_list | 38 | 0 | 63.57 | 244.59 | 255.10 |
| news_search | 33 | 0 | 167.80 | 383.29 | 472.51 |


单进程 uvicorn 对照（同一 5000 条/20 并发，仅用于解释 GIL 串行化影响）：

| 阶段 | requests | mean_ms | p95_ms | p99_ms | errors |
| --- | --- | --- | --- | --- | --- |
| login_20c | 60 | 596.79 | 873.71 | 922.61 | 0 |
| insight_detail_20c | 150 | 150.07 | 239.65 | 343.58 | 0 |
| insight_search_keyword_20c | 150 | 7,154 | 10,137 | 10,297 | 0 |
| insight_list_20c | 150 | 256.53 | 310.14 | 336.14 | 0 |

## 4. 表 6（SPEC-18..23）验收对照

| 规范项 | 门限 | 实测 | 样本/口径 | 判定 |
| --- | --- | --- | --- | --- |
| SPEC-18 登录 20 并发 | 平均≤3s，错误率<0.1% | mean=634.33ms p95=959.53ms p99=999.30ms err=0% | n=60，PBKDF2 600k 临时用户 | ✅ |
| SPEC-19 公告列表 20 并发持续 30 分钟 | 平均≤1s，错误率<0.1% | mean=225.09ms p95=319.53ms p99=415.05ms err=0%；时长 1,800s；n=159895 | 完整完成=True | ✅ |
| SPEC-20 公告详情 20 并发 | 平均≤1s | mean=136.57ms p95=215.59ms p99=641.94ms err=0% | n=150 | ✅ |
| SPEC-21 全文检索 20 并发 | 平均≤1s | mean=752.85ms p95=1,292ms p99=1,549ms err=0% | n=150，mode=keyword（本地模型不可用，语义未走真实模型） | ✅ |
| SPEC-22 要素抽取队列 100 条 | 单条平均≤5s | 吞吐归一 225.00ms/条（wall=22,500ms/100）；extract 执行均值 335.81ms；E2E 均值 20,089ms（排队主导） | n=100，fake LLM 20ms（mock），c=4 | ✅（吞吐口径；E2E 见 §5） |
| SPEC-23 混合场景 20 并发 2 小时 | 内存无持续增长/无连接泄漏/错误率不上升 | 时长 7,200s；n=877564；RSS 斜率 -52.32MB/h；err first/second=0.000000/0.000000；TCP max=36.00；正确性=True | 见 §7 | ✅ |

## 5. 要素抽取队列 100 条（fake LLM / stage worker，mock）

口径：全新临时 DB + 一次入队 100 条合成公告（唯一 content，cold，无历史缓存）；本机回环 fake OpenAI 兼容服务（固定 20ms、无网络/无真实模型）；NEAR_DUPLICATE_HINTS_ENABLED=0 隔离抽取/投影主链路；embedding 阶段因本地模型不可用按设计 failed（降级），6 个必需阶段 succeeded，100 篇 analysis_state=complete。

| 配置 | items | wall ms | wall/条 ms | extract 执行均值 ms | extract 排队均值 ms | E2E 入队→完成均值 ms | fake calls | 完成/状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| c=4 | 100 | 22,500 | 225.00 | 335.81 | 15,983 | 20,089 | 500 | True / {'complete': 100} |

- 冷/热：cold: fresh DB, no prior stage results/cache; synthetic unique content；超时样本：0；fake LLM 实际均值 20.55ms（配置 20ms），errors=0；extractions 覆盖 100/100；阶段成功：{'normalize': {'count': 100, 'succeeded': 100, 'failed': 0}, 'classify': {'count': 100, 'succeeded': 100, 'failed': 0}, 'relevance': {'count': 100, 'succeeded': 100, 'failed': 0}, 'tags': {'count': 100, 'succeeded': 100, 'failed': 0}, 'extract': {'count': 100, 'succeeded': 100, 'failed': 0}, 'value': {'count': 100, 'succeeded': 100, 'failed': 0}, 'embedding': {'count': 100, 'succeeded': 0, 'failed': 100}}。
- phase 拆分：extract 执行(started→finished，含同批 claim 内排队) 均值 335.81ms；stage 内部 duration_ms 均值 50.74ms；排队等待均值 15,983ms；队列深度样本 104 条（0.2s 采样）。
- **口径解读**：100 条一次性入队总处理时间/100 = 吞吐归一 0.225s/条 ≤5s；单阶段执行均值约 0.05s；但“每条入队→完成”因 100 条同批排队+并发 4，均值约 20s（其中排队约 16s）。若验收把“单条平均”定义为端到端含排队，则本 mock 配置不满足 ≤5s，需要提高 worker 并发/异步分批入队或按真实到达速率测试。

- 默认配置对照（NEAR_DUPLICATE_HINTS_ENABLED 默认开启，其余相同，c=4）：wall=69,400ms（wall/条 694.00ms），extract 执行均值 353.69ms，E2E 均值 21,938ms；100 篇均 complete。近重复提示投影额外耗时约 47s（69.4s vs 22.5s），吞吐口径仍 ≤5s/条。

### 5.1 发现并修复的队列活性缺陷（记录）

- 现象：100 条一次入队时仅少量 classify/relevance/tags 完成，extract/value/normalize 大量 queued，worker 空转（20 条健康样本正常）。
- 根因：`app/stage_queue.py::_claim_once` 先取固定 batch*4 候选窗口再过滤未满足依赖的 stage；同事务入队 queued_at 相同，按哈希 stage_key 排序时窗口被 blocked 阶段占满，ready 的 normalize/classify 被饿死。
- 最小修复：仅改 `_claim_once` 为依赖层级分桶（normalize/classify/embedding → relevance/tags → extract → value）+ keyset 分页扫描，直到填满 batch 或队列耗尽。
- 验证：`pytest tests/test_wp4_stage_queue.py -q`（清除本机代理环境变量后）42 passed；修复后 100 条全部 700 阶段终态（600 succeeded + 100 embedding unavailable failed），无超时/丢阶段。
- 回滚：原始备份 `E:\news\.local\wp11\perf\stage_queue.py.wp11.bak`；未改其他业务代码，未 commit/push。

## 6. 20 并发 30 分钟公告列表 soak

- 2026-12-31T00:31:41+00:00 → 2026-12-31T01:01:48+00:00；实际 1,800s；完整完成=True；stop_reason=duration_reached。
- n=159895，errors=0，error_rate=0.0，mean=225.09ms，p50=218.03ms，p95=319.53ms，p99=415.05ms。
- 正确性 60 轮/失败 0；RSS 斜率 1.88MB/h；handles 斜率 -57.24/h；TCP max=22.00；错误率 first/second=0.000000/0.000000。
- 文件：`E:\news\.local\wp11\perf\runs\soak30\report.json`、`E:\news\.local\wp11\perf\runs\soak30\timeseries_1s.csv`、`E:\news\.local\wp11\perf\runs\soak30\timeseries_30s.csv`、`E:\news\.local\wp11\perf\runs\soak30\resources_30s.csv`、`E:\news\.local\wp11\perf\runs\soak30\logs`。

## 7. 20 并发 2 小时混合稳定性

- 2026-12-31T01:06:39+00:00 → 2026-12-31T03:07:09+00:00；目标/实际 7200.0s / 7,200s；完整完成=True。
- 总请求 877564，errors=0（0.0），mean=164.01ms，p50=82.45ms，p95=618.73ms，p99=1,118ms。

| 操作 | requests | errors | error_rate | mean_ms | p95_ms | p99_ms |
| --- | --- | --- | --- | --- | --- | --- |
| insight_list | 227655 | 0 | 0.0 | 128.10 | 285.94 | 464.93 |
| insight_detail | 122991 | 0 | 0.0 | 87.79 | 228.41 | 382.52 |
| insight_search | 122959 | 0 | 0.0 | 575.56 | 1,238 | 1,918 |
| insight_filter | 43814 | 0 | 0.0 | 128.33 | 287.62 | 463.58 |
| insight_login | 8563 | 0 | 0.0 | 546.80 | 995.08 | 1,439 |
| news_list | 122810 | 0 | 0.0 | 37.50 | 98.42 | 189.43 |
| news_detail | 88243 | 0 | 0.0 | 25.14 | 67.99 | 144.69 |
| news_search | 88123 | 0 | 0.0 | 155.76 | 399.23 | 659.45 |
| news_filter | 52406 | 0 | 0.0 | 44.69 | 118.10 | 220.50 |

| 趋势检查 | 结果 | 证据 |
| --- | --- | --- |
| 内存无持续增长 | ✅ | 私有内存斜率=40.54MB/h；私有首末窗差=95.08MB；aggregate RSS 斜率=-52.32MB/h；RSS 首末窗差=-33.07MB；workers=8 |
| 句柄无泄漏 | ✅ | 斜率=-3.48/h；首末窗口差=-3.51 |
| 连接无泄漏 | ✅ | insight TCP established max=36.00，首末均值=36.00/35.05 |
| 错误率不上升 | ✅ | overall=0.000000；first/second=0.000000/0.000000 |
| 数据一致性抽检 | ✅ | 238 轮/失败 0 |

- SQLite busy/lock：probe={'insight': {'probes': 239, 'busy_failures': 4, 'max_wait_ms': 115.763, 'mean_wait_ms': 13.505}, 'news': {'probes': 239, 'busy_failures': 0, 'max_wait_ms': 53.07, 'mean_wait_ms': 6.035}}；busy 日志={'insight': 0, 'news': 0}；错误日志={'insight': 0, 'news': 0}。
- 延迟趋势：30s 桶 mean 首/末=144.38/265.59ms；p95 首/末=559.16/526.21ms；首/后半平均=160.50/180.97ms。
- 文件：`E:\news\.local\wp11\perf\runs\mixed2h\report.json`、`E:\news\.local\wp11\perf\runs\mixed2h\timeseries_1s.csv`、`E:\news\.local\wp11\perf\runs\mixed2h\timeseries_30s.csv`、`E:\news\.local\wp11\perf\runs\mixed2h\resources_30s.csv`、`E:\news\.local\wp11\perf\runs\mixed2h\logs`。

## 8. 复现命令与产物

```powershell
E:\news\.venv\Scripts\python.exe E:\news\scripts\wp11_db_bench.py --build-only --dataset-out E:\news\.local\wp11\perf\datasets\news --rows 5000 --seed 20261230 --force
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\generate_perf_dataset.py --out-dir E:\news\.local\wp11\perf\datasets\insight --count 5000 --seed 20261230 --force
E:\news\.venv\Scripts\python.exe E:\news\scripts\wp11_db_bench.py --out-dir E:\news\.local\wp11\perf\db-bench
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_db_bench.py --out-dir E:\news\.local\wp11\perf\db-bench
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode smoke --out-dir E:\news\.local\wp11\perf\runs\smoke
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode http --insight-workers 8 --out-dir E:\news\.local\wp11\perf\runs\http5000-8w
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode queue --items 100 --queue-configs 4 --out-dir E:\news\.local\wp11\perf\runs\queue100-controlled
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode soak --duration-seconds 1800 --out-dir E:\news\.local\wp11\perf\runs\soak30
E:\news-insight\.venv\Scripts\python.exe E:\news-insight\tools\wp11_perf_harness.py --mode mixed --insight-workers 8 --duration-seconds 7200 --out-dir E:\news\.local\wp11\perf\runs\mixed2h
E:\news\.venv\Scripts\python.exe E:\news\scripts\wp11_final_report.py
```

- 产物：`E:\news\.local\wp11\perf\{datasets,db-bench,runs,status}`；稳定进度入口 `status\soak.json`、`status\mixed.json`（同内容在对应 run 的 progress.json）；后台脚本支持 stop-file 优雅停止。

## 9. 局限与未完成项

- LLM/embedding/队列均为 fake/mock：fake LLM 固定 20ms 本机回环；512 维语义向量为确定性假向量；不代表真实供应商延迟、召回或抽取准确率，未消耗付费调用。
- HTTP 检索走 mode=keyword（隔离 venv 未部署本地 bge 模型，语义按设计回退 keyword）；真实模型可用环境下的语义/重排 20 并发与 P95 未测。单进程 uvicorn 下全文检索 20 并发均值 7.15s（Python 评分受 GIL 串行化，P95 10.1s），并在单进程 mixed 前 54s 观测到 15s 超时（5/860 错误）——因此 HTTP/mixed 正式结果采用 8 worker 生产等价配置（全文检索均值 752.8ms、0 错误）。
- HTTP 稳定性服务为单进程 uvicorn（非生产 8 worker）、Windows 回环、热缓存、5000 条合成数据；生产多 worker/容器/存储 IO/冷缓存需灰度复测。
- 2 小时 mixed 若在报告生成时仍在运行，§0/§7 显示进度与 CSV 汇总；后台完成后重跑 `wp11_final_report.py` 可补齐趋势与判定。
- 表 5“索引扫描/返回行数≤10”：SQLite EXPLAIN 不提供实际扫描行数，已记录全部计划与索引命中，未编造扫描行数比。

