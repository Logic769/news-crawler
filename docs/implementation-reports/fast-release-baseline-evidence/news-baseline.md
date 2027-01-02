# WP0 news crawler 基线与 WP1 差距盘点

- 生成时间：2027-01-01 12:03–12:09（UTC+08:00）
- 执行角色：H（QA/Performance 基线，独立只读盘点）
- 仓库 worktree：`E:\news\.agents\worktrees\fast-release-2027-01-01\news`
- 分支：`fast-release/2027-01-01`
- HEAD：`0e9bbdcefadce4c94db05785216706cfd99a0cbf`
- 工作区状态：门禁开始前与六项门禁结束时 `git status --porcelain=v1` 均为空（clean）。报告落盘后复查发现并行新增两个未跟踪文档（`docs/implementation-reports/fast-release-execution-log-2027-01-01.md`、`docs/superpowers/plans/2027-01-01-system-wide-fast-release-optimization.md`），非本任务创建，本任务未读取/修改/删除它们。未改动任何 tracked 文件，未实现修复；`compileall` 只生成被忽略的 `__pycache__`。
- 边界：未触碰原工作区、生产目录/容器/DB、私有配置、正文/用户数据；未调用真实外部 LLM/embedding/生产服务；原始日志仅含门禁输出。

## 1. 本机工具版本

| 工具 | 版本/路径 | 说明 |
|---|---|---|
| Python | 3.14.11（`C:\Python314\python.exe`） | 本机仅测 3.14；CI 矩阵为 3.10–3.14 |
| ruff | 0.17.3 | CI 固定 `ruff==0.17.5`，本机补丁版本略低 |
| mypy | 2.4.0（compiled: yes） | CI 固定 `mypy==2.4.1`（仅 3.12 跑），本机补丁版本略低 |
| SQLite（运行时） | Python 标准库 sqlite3 | 门禁未单独记录版本；历史脚本输出字段含 sqlite_version |

代理处理：`run-gates.ps1` 启动时移除大小写形式的 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 后再调用全部子进程。

## 2. 基线门禁实测

执行脚本：`E:\news\.local\fast-release-2027-01-01\wp0\run-gates.ps1`（后台 pwsh job `pwsh-2cfe981eec674801`，12:05:50 开始、12:08:18 结束）。

| 门禁 | 实际命令 | exit code | 耗时（wrapper） | 结果摘要 | 原始日志 |
|---|---|---:|---:|---|---|
| compileall | `python -m compileall -q news_crawler.py url_extract.py scheduler.py smoke_fixture.py backfill_raw_content.py backfill_body_html.py backfill_archives.py article_archive.py html_sanitize.py smoke_test.py verify_live_news.py api.py api_smoke.py news_api gne regression` | 0 | 6.299 s | 无输出，成功 | `wp0\compileall.log` |
| 离线回归 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | 0 | 121.992 s | `Ran 691 tests in 115.443s` / `OK (skipped=1)`；0 失败、0 错误 | `wp0\unittest.log` |
| 部署冒烟 | `python -X utf8 smoke_test.py` | 0 | 1.256 s | `SMOKE TEST PASSED` | `wp0\smoke_test.log` |
| API 冒烟 | `python -X utf8 api_smoke.py` | 0 | 4.813 s | `API SMOKE TEST PASSED` | `wp0\api_smoke.log` |
| Ruff | `ruff check .` | 0 | 0.196 s | `All checks passed!` | `wp0\ruff.log` |
| Mypy | `mypy` | 0 | 14.172 s | `Success: no issues found in 89 source files` | `wp0\mypy.log` |

说明：

- 汇总原始记录：`E:\news\.local\fast-release-2027-01-01\wp0\gate-summary.txt`。
- `api_smoke.log` 末尾包含一段预期的负向用例作业失败 traceback（`execute_extract` 在不可抽取页面记录 `error` 后抛出），但最终输出 `API SMOKE TEST PASSED` 且 exit 0，不是门禁失败。
- 1 个 skipped 测试未在非 `-v` 运行中显示名称；本报告不臆测其身份。
- 所有门禁 exit 0；**失败项为 0**。

## 3. WP1 逐项差距盘点（对照 2027-01-01 计划 WP1 第 1–5 项）

状态口径：**已实现** = 代码/测试可直接验证目标行为；**部分** = 主路径已有但目标缺口明确；**缺失** = 未找到实现。

### 3.1 WP1-1 characterization 覆盖

| 要求行为 | 状态 | 现有证据（file:line） | 缺口 |
|---|---|---|---|
| 相同秒更新顺序 | 部分 | `outbox.py:365-373` v2 带 `outbox_seq`；`outbox.py:510-594` 首次尝试原地刷新、已尝试则 supersede 并分配新 seq；`regression/test_wp2_dead_replay.py:593`（`test_tdead_09...`）覆盖首次刷新/已尝试新 seq/replay 后新 seq；`regression/test_wp3_changes.py:162` 覆盖 `updated_since` 的 `(updated_at, article_id)` tie-break 与 overlap；`regression/test_wp8_query_performance.py:357` 仅是同秒时间边界过滤 | `test_tdead_09` 的两次更新用了不同 `updated_at`（12:00/13:00），缺少“同秒内多次更新/同秒 created_at 排序”的端到端 characterization |
| 重复 run | 已实现（有覆盖） | `regression/test_content_dedupe.py:190`（重复行重跑 skip、规范行删除后恢复）；`regression/test_wp3_outbox.py:156`（ack 后幂等重放）；`regression/test_wp2_dead_replay.py:310`（同 event 重放幂等） | 无阻塞缺口 |
| 断网 / 429 / 413 | 部分 | 413：`regression/test_wp2_outbox_413.py:23,42,98,177,243`（2×5MiB 分批、超限单事件、二分、单事件仍 413、UTF-8 字节）；429/Retry-After：`regression/test_wp2_dead_replay.py:602`（状态矩阵）、`regression/test_wp3_outbox.py:364,402`；5xx 耗尽：`test_wp2_dead_replay.py` 同矩阵 | 未见直接模拟 outbox `_post_batch` 传输层断网/超时（`transport_error`/`URLError`/`socket.timeout`）的单测；见 3.3 |
| DB busy | 部分 | `regression/test_v12_hardening.py:250` 两连接串行（第二连接 0.2s 超时抛 `OperationalError`）、`:267` 异常回滚；`regression/test_wp3_scheduler_ledger.py:337` 分类 `db_busy`；`regression/test_job_cleanup.py:35` 清理遇 locked 不阻断 | 无 busy_timeout 耗尽/重试上限/退避行为 characterization；写路径无显式重试循环 |
| 部分 batch | 已实现（有覆盖） | `regression/test_wp3_outbox.py:198` 部分 rejected 时健康事件 delivered；`regression/test_wp2_outbox_413.py` 含混合 5xx 子批（`test_t413_07`）；`regression/test_wp2_dead_replay.py:602` 状态矩阵 | 缺少响应缺少部分 event 结果（missing_result）时的独立断言，但主路径映射见 `outbox.py:828-861` |
| scheduler stop / restart | 部分 | stop：`regression/test_scheduler.py:152,163,178` terminate→超时 kill、stop_event 透传；`scheduler.py:1144-1149` SIGTERM/SIGINT；恢复：`regression/test_wp3_scheduler_ledger.py:152` catch_up 合并 missed slots 并推进 `scheduler_state`；`:236` 失败退避；`scheduler.py:1175-1209` 启动加载持久状态 | 无真实进程重启后从 `scheduler_state` 恢复并补跑的集成测试；`run_forever` 测试多为 mock 状态 |

### 3.2 WP1-2 出站 schema（event_schema_version / 稳定 seq / trace_id / feature flag）

| 子项 | 状态 | 证据（file:line） | 说明/差距 |
|---|---|---|---|
| 版本字段 | 部分 | `analysis_contract.py:23` `EVENT_SCHEMA_VERSION = 1`；`analysis_contract.py:79-89` 请求信封 `{"schema_version":1,"events":[...]}`；`outbox.py:365-373` 事件内 `payload_version` 1 或 2；`outbox.py:370` v2 写 `outbox_seq` | 未找到 `event_schema_version` 字段（grep 全仓仅上述 `schema_version`/`payload_version`）；若计划要求逐事件/信封明确 `event_schema_version`，需加兼容字段或对齐命名 |
| 稳定源端 seq | 已实现（v2 出站） | `news_crawler.py:222` `article_outbox.seq INTEGER PRIMARY KEY AUTOINCREMENT`；`outbox.py:370` v2 payload `outbox_seq=int(seq)`；`outbox.py:1140-1157` 按 seq 分批；`regression/test_wp2_outbox_413.py:317` v2 接收端断言 `outbox_seq == seq`；`:328` 强制 v2 对旧接收端不 claim | v1 保留旧字段、不带 `outbox_seq`（`test_wp2_outbox_413.py:313`）；兼容窗口符合计划“保留旧字段” |
| trace_id | 缺失 | `outbox.py:444`、`outbox.py:606` 两处 `"trace_id": None`；全仓无生成/透传/接收回显逻辑 | 出站事件只有空 `trace_id`，尚无 trace 生成/传播；也无测试断言非空或跨批次稳定 |
| feature flag 默认不切换 | 部分 | `outbox.py:209` `OUTBOX_EVENT_SCHEMA` 默认 `auto`；`outbox.py:175` 允许 `auto/v1/v2`；`outbox.py:768-795` 协商 v2；`scheduler.py:1334-1337` `OUTBOX_DRAIN_ENABLED` 默认 `False`；`scheduler.py:665,677-683` readiness 默认要求对端 `payload_versions` 含 2；计划 WP9 提到的 `OUTBOX_SEQ_V2` 名称在本仓未出现 | drain 总开关默认关，但一旦开启且对端声明 v2，默认 `auto` 会切到 v2，不是“显式 flag 默认不切换”；若要求灰度默认 v1，需要把默认/显式开关语义收紧并保留能力协商回退（`outbox.py:1244-1270` 已有 422 回退 v1） |

### 3.3 WP1-3 按真实 UTF-8 字节分批 / 413 / 5xx·429·timeout

| 子项 | 状态 | 证据（file:line） | 说明/差距 |
|---|---|---|---|
| JSON UTF-8 实际字节分批 | 已实现 | `analysis_contract.py:79-89` `ensure_ascii=False` 编码唯一来源；`outbox.py:78-84` 字节计数复用同一函数；`outbox.py:1140-1157` 贪心按 `max_batch_bytes`（默认 6291456，`analysis_contract.py:27`）；`outbox.py:1383-1413` 单事件硬上限/UTF-8 不可编码转 permanent dead；测试 `test_wp2_outbox_413.py:23,42,243` | 无阻塞缺口 |
| 413 二分 / 单条永久 reason / 不影响同批 | 已实现 | `outbox.py:1160-1202` 递归二分；`outbox.py:1173-1188` 单条 413 → dead `event_too_large` `permanent` HTTP 413；`outbox.py:1400-1411` 本地超 `max_event_bytes` → permanent dead；测试 `test_wp2_outbox_413.py:98,177`、`:42`（大事件死、小事件继续）；dead 可见字段 `outbox.py:46-68`、API `news_api\app.py:594-608` | 无阻塞缺口；注意 413 二分最坏 2n-1 次同步请求，放大延迟（见总时限） |
| 5xx / 429 / timeout 有界退避 + jitter + Retry-After | 已实现（状态机层） | `outbox.py:41-42` permanent={400}、retryable={408,425,429}；`outbox.py:993-1016` 429 解析 Retry-After、其余 5xx/网络走 retry；`outbox.py:1056-1059` `attempts>=max_attempts`（默认 8，`outbox.py:143`）转 dead `retryable_exhausted`；`outbox.py:1081-1088` 调用 `analysis_contract.backoff_delay`（`analysis_contract.py:499-514` 指数上限+±jitter_ratio）；`outbox.py:1084-1085` Retry-After 取 max 后受 `backoff_max` 封顶；测试 `test_wp3_outbox.py:242,364,402`、`test_wp2_dead_replay.py:602` | 状态机层完整；但传输层 timeout 路径无直接单测（mock server 只造 HTTP 状态，未造 `_post_batch` 的 `transport_error`/socket 超时） |
| 请求/响应总时限上限 | 部分 | `outbox.py:144` 默认 `timeout=10.0`（`_env_float` 范围 0.1–300，`outbox.py:199`）；`outbox.py:644` `opener.open(..., timeout=config.timeout)`；`outbox.py:645` 响应体 `read(4_000_000)`；`outbox.py:696` capabilities `read(1_000_000)`；`outbox.py:694` 探测也只用同一 socket timeout | `timeout` 是逐 socket 操作超时，不是整次请求/响应墙钟总预算；慢速滴流正文/多次读取、连接+首包+正文叠加、413 二分多次请求均无整体 deadline；响应超限直接截断读取，未显式标记/校验超限 |

### 3.4 WP1-4 SQLite EXPLAIN / 复合索引 / DB size / insert·WAL·migration / tie-break / 短事务 busy retry 上限

| 子项 | 状态 | 证据（file:line） | 说明/差距 |
|---|---|---|---|
| EXPLAIN 与复合索引 | 已实现（有基线资产） | `news_crawler.py:264-335` `_PERFORMANCE_INDEX_SQL`（列表/来源/deadline/时间部分索引/outbox 等）；`scripts/wp8_bench.py:434` EXPLAIN；`scripts/wp11_db_bench.py:202` EXPLAIN；`regression/test_wp8_query_performance.py:742` 断言 deadline 排序无临时 B-tree、`:764+` EXPLAIN 断言；`regression/test_wp8_query_performance.py` 15 用例 | 现有索引已很多（约 25 条 DDL，含部分索引）；本 WP 未新增索引，应先以现有 EXPLAIN/读写基准证明缺口再改 |
| 测 DB size / insert·update / WAL / migration 时间 | 部分 | `scripts\wp11_db_bench.py:112-136` 采集 db/wal/shm bytes、journal_mode、busy_timeout；`:309-345` 10 条真实 `save_article` 批写（`BEGIN IMMEDIATE` + commit）P50/P95/P99；`:389-393` 写入前后 DB size；`scripts\wp8_bench.py:1199-1202` baseline/optimized 10 条批写对比、`:1215-1216` DB bytes 与 `index_build_ms`；`scripts\wp11_db_bench.py:151-157` 建库/建索引/批量插入 | **没有 migration 耗时专项指标**（wp8 仅 `index_build_ms`，wp11 仅初始/写入后 size；无旧库 `init_db` 升级 wall-clock）；两脚本未在本次门禁中重跑（仅做代码盘点与已有测试） |
| 大列表稳定 tie-break | 已实现 | `news_api\db.py:276-286` `publish_time/updated_at/deadline` 后均追加 `source ASC, url ASC`；`news_api\db.py:707-718` `updated_since` keyset 追加 `COALESCE(article_id,'')`；`news_api\jobs.py:301` 作业列表 `created_at DESC, id DESC`；测试 `test_wp3_changes.py:162`、`test_wp8_query_performance.py` deadline/分页 tie-break | 无阻塞缺口 |
| 短事务与 busy retry 上限 | 部分 | `news_crawler.py:550-574` `write_transaction` 用 `BEGIN IMMEDIATE`；`news_crawler.py:3845-3846` `save_article` 自身 `BEGIN IMMEDIATE`；`news_crawler.py:69-72` `DB_BUSY_TIMEOUT_MS=30000`；连接 timeout 与 `PRAGMA busy_timeout` 一致（`news_api\db.py:43-49`、`outbox.py:234-238`）；`news_crawler.py:1407-1437` WAL 切换 3 次×0.2s 重试；`tests\test_v12_hardening.py:250` 仅验证第二个连接超时抛错 | 写事务/outbox 批量结果落地是短事务，但 busy 等待只依赖 SQLite `busy_timeout=30s`，无显式应用层重试次数/退避/jitter/上限配置；无“等待耗尽后分类/重试有界”测试；`jobs.py:63-66` 线程池建议保持默认单 worker（`settings.py:33,63`） |
| schema 迁移版本 | 已实现（v14） | `news_crawler.py:72` `SCHEMA_VERSION=14`；`news_crawler.py:1440-1459` `init_db` 在 `BEGIN IMMEDIATE` 内迁移并置版本；`regression/test_wp2_outbox_413.py` fresh/v13 重建；`test_wp3_migration.py` v12 升级幂等与只读友好 | 迁移正确性有测试；迁移耗时无基准（见上） |

### 3.5 WP1-5 只读 reconciliation + dry-run 修复计划

| 子项 | 状态 | 证据 | 说明/差距 |
|---|---|---|---|
| 按 seq/article_id 跨阶段只读 reconciliation（阶段计数 + 脱敏 gap 类型） | **缺失** | 全仓 grep `reconcil` 仅命中日期对齐变量 `reconciled`（`news_crawler.py:4745`、`news_api\tasks.py:430`）；`news_crawler.py:5926-5992` 子命令只有 `init` / `run` / `test` / `drain-outbox` | 没有 crawler outbox → insight ingest → stage → projection → embedding 的只读对账命令/函数；无法满足 WP1 第 5 项与 WP7“零未解释 gap” |
| 修复命令 dry-run 默认 + 显式 ID/上限操作计划 | 部分（仅 dead outbox 局部能力） | `outbox.py:1577-1685` `plan_replay_dead` 只读 dry-run；`outbox.py:1688-1707` `plan_replay_dead` 只读连接；`outbox.py:1710-1766` `replay_dead_events` 默认 `dry_run=True`，需显式 event_ids 或 `all_dead`，单事务 CAS，limit 1–1000；CLI `news_crawler.py:5980-5990`；API `news_api\app.py:610-627` 默认 dry-run、写开关 `NEWS_OUTBOX_REPLAY_API_ENABLED` | 只能重放 dead outbox 事件，且仅校验本地快照 hash；不覆盖 missing/delayed 阶段事件，也没有“按 stage gap 生成修复计划、默认 dry-run、显式 ID+上限才执行”的统一入口 |

### 3.6 旧 API fixture 兼容

| 子项 | 状态 | 证据 | 说明/差距 |
|---|---|---|---|
| 旧 `/v1` 字段/元数据兼容断言 | 已实现（内联断言） | `regression/test_wp3_changes.py:490` 断言 `/v1/articles` `meta` 仅 5 键、旧字段齐全、新字段为 additive、默认不返回正文；`test_wp3_changes.py:99,162` 增量游标/keyset；`test_wp2_api.py` 鉴权/outbox API 门控；`api_smoke.py` 全链路并通过 | 在仓内未找到已提交的 OpenAPI/JSON contract fixture 文件（glob `**/*fixture*` 仅 `smoke_fixture.py` 与 pyc；无 `contracts/`、`tests/fixtures`）；验收口径若要求“fixture 冻结快照”或跨仓 fixture，则 **缺失**，只有测试内联断言 |

## 4. 前 5 个最高优先级缺口

1. **WP1-5 reconciliation 完全缺失（P0）**：无跨阶段只读对账命令/接口，无 gap 类型汇总与 dry-run 修复计划；直接阻塞 WP7 端到端“零未解释 gap”验收。
2. **出站 schema 缺 `trace_id`（恒 null）与 `event_schema_version`；默认 `auto` 在开启 drain 后会对支持 v2 的对端直接切 v2（P0/P1）**：`outbox.py:444,606`、`outbox.py:209`、`scheduler.py:665,677-683`；计划 WP9 的 `OUTBOX_SEQ_V2` 语义/名称未落地，存在契约/灰度预期偏差。
3. **请求/响应无总墙钟时限（P1）**：`timeout` 仅逐 socket 操作，413 二分可同步放大请求数；需单调时钟总预算与测试，否则 outbox drain 单轮时延不可控。
4. **SQLite busy 重试上限与迁移耗时证据不足（P1）**：仅依赖 `busy_timeout=30000`，无应用层重试上限/退避测试；`scripts` 未测旧库 `init_db` 迁移耗时；索引数量多，写入放大需持续以基准回归。
5. **characterization 缺口与 API 契约冻结缺失（P1）**：缺同秒多次更新排序、outbox 传输层断网/超时、scheduler 真实进程重启恢复测试；无提交式 OpenAPI/JSON fixture（只有内联字段断言），跨仓契约回归缺锚点。

## 5. 建议的最小改动与拆分任务（只给计划，不实现）

| 任务 | 范围（唯一 owner 内） | 最小改动 | 风险/回滚 | 验收测试 |
|---|---|---|---|---|
| B1 reconciliation CLI | 新文件（如 `reconcile.py`）+ `news_crawler.py` 子命令 + 测试 | 只读打开 DB，按 seq/article_id 汇总 outbox 状态计数与脱敏 gap 类型；不输出 URL/正文/标题；`--fix-plan` 默认 dry-run，需显式 `--event-id`/`--article-id` 与 `--limit` 才输出操作计划，绝不自动全库重抓 | 只读查询对 WAL/锁的影响；默认不写；风险低 | 临时 SQLite 构造 missing/dead/in-flight；断言无 URL/正文泄漏；dry-run 字节不变；`--help` 与旧命令兼容 |
| B2 outbox schema 补齐与灰度开关 | `analysis_contract.py`、`outbox.py`、`scheduler.py`、测试 | 在 v2 增加 `trace_id`（每事件/每轮生成非空、可透传，不含正文）与明确 `event_schema_version`（保留旧字段）；把 v2 发送改为显式开关默认关（或默认 `OUTBOX_EVENT_SCHEMA=v1`，提供 `OUTBOX_SEQ_V2` 别名），能力协商失败回退 v1 | 接收端未适配时字段新增可能触发 422；保持 v1 默认与回退，可即时关开关回滚 | 旧对端 v1 不变；v2 字段与 `outbox_seq` 断言；默认配置不出现 v2；trace_id 非空且脱敏；422 降级测试 |
| B3 总时限预算 | `outbox.py`、`analysis_contract.py` 可选 | 用 `time.monotonic()` 给单次请求/响应与整批 bisect 设总预算（如 `OUTBOX_TOTAL_TIMEOUT_SECONDS`），超时归类 `timeout` 并进入有界退避；保留单次 socket timeout 下限 | 过紧预算会把慢网络打成重试；默认应大于单请求 timeout 并允许关闭；可灰度调参 | 慢 socket/慢滴流 mock 触发总预算；413 二分累计预算；确认超时后事件进入 pending 退避 |
| B4 SQLite busy 与迁移基准补齐 | `news_crawler.py`/`outbox.py` 写入口（按证据决定是否加）+ `scripts`+测试 | 在 `write_transaction`/`save_article`/outbox 结果落地加显式有界重试（次数+退避上限可配，默认不改变 busy_timeout 语义）；补 `init_db` 旧版迁移耗时与 10 条批写/索引写入放大基准脚本输出 | 应用层重试会延长持锁请求延迟；必须总耗时上限并保持单写者；默认保守可回滚 | 两连接锁释放后成功、耗尽后返回可识别错误；迁移耗时脚本产出 machine-readable 结果；无“无限重试” |
| B5 characterization + 契约 fixture 冻结 | `regression/` 新增测试与 `docs/`/fixtures（不改业务逻辑） | 新增：同秒两次 upsert 的 outbox seq/状态顺序；`_post_batch` 传输层断网/超时；scheduler 进程重启后 catch_up；从当前 API 冻结 OpenAPI/JSON fixture（先断言旧字段/状态码/错误结构不变） | 纯测试/文档改动风险低；fixture 需避免写入正文/URL；后续变更必须以兼容说明更新 | 新测试先红后随 B1–B4 变绿；fixture 快照与 `api_smoke.py` 双重校验 |

建议按依赖顺序：B5（先补 characterization/fixture 锁定现状）→ B2/B3（出站契约与时延）→ B4（SQLite 证据与重试）→ B1（reconciliation，可并行于 B5 之后）。所有任务保持 `OUTBOX_DRAIN_ENABLED` 默认关闭与旧 v1 字段兼容。

## 6. 证据清单

- `E:\news\.local\fast-release-2027-01-01\wp0\run-gates.ps1`：门禁执行脚本（清代理变量、逐项计时、记录 exit code）。
- `E:\news\.local\fast-release-2027-01-01\wp0\gate-summary.txt`：门禁命令/exit code/耗时汇总。
- `E:\news\.local\fast-release-2027-01-01\wp0\compileall.log`（0 字节，成功）
- `E:\news\.local\fast-release-2027-01-01\wp0\unittest.log`（含 `Ran 691 tests ... OK (skipped=1)`）
- `E:\news\.local\fast-release-2027-01-01\wp0\smoke_test.log`（`SMOKE TEST PASSED`）
- `E:\news\.local\fast-release-2027-01-01\wp0\api_smoke.log`（`API SMOKE TEST PASSED`）
- `E:\news\.local\fast-release-2027-01-01\wp0\ruff.log`（`All checks passed!`）
- `E:\news\.local\fast-release-2027-01-01\wp0\mypy.log`（`Success: no issues found in 89 source files`）

未修改文件：无 tracked 变更；未运行任何实现修复、生产访问、真实外部服务调用或 Android 设备操作。
