# WP3 insight 侧独立只读审查报告

- 审查时间：2026-12-30
- Timeline：tree=`tree-beec32e3d5753222`，共享任务=`task-20`（`wp3`）
- 被审仓库：`E:\news-insight`（只读审查；未修改代码/配置/生产/提交；仅写本报告）
- 参考（只读）：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md` WP3/§2.2/§3/WP4；`wp3-contract-design.md` §2–§8/§10–§12；`wp4-queue-design.md` §3/§6/§10.2；`E:\news-insight\docs\implementation-reports\wp3-insight-report.md`；`E:\news\docs\implementation-reports\wp2-review-addendum.md`；crawler 侧 `E:\news\outbox.py`、`analysis_contract.py`、`news_crawler.py`（仅只读核对契约）
- 隔离验证：临时脚本与临时 SQLite 全部位于 `%TEMP%`（`wp3_review_part1.py`、`wp3_review_part2.py`、`wp3_review_part3.py`、`wp3_review_part4b.py`、`wp3_review_part5.py` 及其 `wp3_review*_*` 目录）；未调用真实 LLM/真实站点/生产流量，未触碰生产 DB/容器/`.env`/`E:\news`。

## 1. 结论

**CHANGES REQUIRED**。只读门禁本身全部通过（全量 pytest 627、ruff、mypy、23 项 WP3 新测试），ingest 的鉴权/边界/幂等/409/去重/supersede/复用/degraded/投影守卫/脱敏、reconcile dry-run 零写入与 --apply 幂等、freshness 分段与 quiet-window、只读库缺表清晰报错等均经独立复现确认。

但独立复现发现 **4 个 Must-fix 级问题**（1 个跨服务契约协同），集中在“版本变化后的 generation 生命周期”和“reconcile 时区/阶段口径”：

1. **M1**：旧 generation 的 queued 阶段被退役为 `skipped/error_category=superseded` 后，新 generation 投影把 `skipped` 当作满足必需阶段，静默产出缺失分类/标签/相关性/抽取结果的 `complete` 投影。
2. **M2**：仅上游 prompt/配置版本变化时，依赖矩阵的级联失效（如 classify prompt 变化只重排 classify、不重排 relevance/tags/extract/value；tags prompt 变化只重排 tags），与实现报告 §2.3 的“classify 级联下游；tags→tags/extract/value”声明不符。
3. **M3**：reconcile 把 UTC 窗口边界直接与 crawler 本地墙钟 `articles.updated_at`/`crawl_jobs.created_at` 比较；生产 crawler 容器 `TZ=Asia/Shanghai`、insight 未设 TZ，默认窗口漏掉最近 8 小时的新文章并纳入窗口外旧文章（DB/API 两种模式均复现）。
4. **M4（跨服务契约）**：409 `hash_mismatch` 被按 `event_id` 永久记录为 `rejected`，且整批返回 409；crawler outbox 将 `hash_mismatch` 视为可重试、整批重试且复用同一 `event_id`（内容更新时也会原地更新同一 outbox 行），导致错误批次中健康事件被连坐重试直至 dead、同一事件修正后也无法自愈。

另有 3 项 Should-fix（见 §4）：reconcile 对“跨 analysis_version 复用的阶段行”误报 `stage_incomplete`；`/v1/articles` freshness 元数据把上游 `updated_at` 标成 `first_seen_at` 且 `crawler_committed_at` 恒为 null；freshness 报表 stage group 的 `count` 为各指标计数之和、缺分组级 missing/degraded/error_rate。

## 2. 实际执行的验证命令与结果

均在 `E:\news-insight`，先清除大小写代理变量（`HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY/http_proxy/https_proxy/all_proxy/no_proxy`），使用 `E:\news-insight\.venv\Scripts\python.exe`。

| 命令 | 真实结果 |
| --- | --- |
| `.venv\Scripts\python.exe -m pytest -q`（后台 Job `pwsh-716d21ce5cbc4870`） | **627 passed in 99.04s (0:01:39)**，exit 0（与报告一致；604 基线 + 23 新增） |
| `.venv\Scripts\python.exe -m ruff check app tests tools` | **All checks passed!**，exit 0 |
| `.venv\Scripts\python.exe -m mypy` | **Success: no issues found in 45 source files**，exit 0 |
| `pytest tests/test_wp3_migration.py tests/test_wp3_ingest.py tests/test_wp3_reconcile.py tests/test_wp3_freshness.py --collect-only -q` | **23 tests collected** |

说明：WP3 新测试 23 项均为有实际断言的有效测试，分支可运行、非空壳；但未覆盖下述 M1/M2/M3/M4/S1 场景（详见 §5）。

## 3. 独立复现结果（符合预期项）

复现脚本均只写 `%TEMP%` 临时目录与临时 SQLite；`load_settings()` 用 `news_source_mode=demo`、空 `llm_api_key`，不触网。

### 3.1 鉴权与请求边界
- 配置 `api_key` 时：无 Key → **401**；错误 Key → **401**；`Authorization: Bearer <key>` → **200**；普通登录用户会话 → **403**（新增测试 `test_ingest_auth_accepts_service_key_only_in_auth_mode` 实跑通过）。
- `require_auth=True` 且未配置 key：无凭据 → **401**；未配置 key 且 `require_auth=False`（本地开放模式）→ **200**。
- 实际常量边界（未 monkeypatch）：单批 **100** 事件 → **200** `accepted=100`；**101** 事件 → **422**（业务码 42201，`单批事件数不能超过 100`）。
- 请求体 **恰好 8,388,608 字节（8MiB）** 的合法事件（精确构造并校验字节数）→ **200 accepted**；**8,388,609 字节（+1）** → **413**（业务码 41301，`请求体过大`）。非法 JSON → 422；缺 `schema_version`/`events` 为空 → 422。

### 3.2 hash 校验、幂等、duplicate、superseded
- 篡改 `content_hash` → **409**，业务码 40903，逐条 `rejected/hash_mismatch`，`analysis_run_id=null`；篡改 `input_parts` → 409 `input_parts_mismatch`；不支持的 `hash_version` → 422（42202）；以上均无 `analysis_stage_runs`/`analysis_article_inputs` 写入（`hash_mismatch` 只落 `ingest_events` rejected）。
- 同一 `event_id` 重放 → 返回既有 `accepted` 结果，`analysis_stage_runs` 仍为 7 行、`ingest_events` 仍 1 行、`runs` 仍 1 行、`analysis_jobs` 0 行（不重复入队/扣费、不污染旧 jobs）。
- 同 hash 新 `event_id` 且投影未完成 → `duplicate`，不新增阶段/run；投影完成后同 hash 新 event → `duplicate`，不新增阶段、不改写 `analyzed_at`，仅刷新 freshness 元数据。
- 旧 generation：先发旧标题事件，再发新标题事件 → 新事件 `accepted`，旧 `ingest_events` 标 `superseded`、旧阶段置 `skipped/superseded`、新 generation 7 个阶段 `queued`；随后到达的更旧 `updated_at` 事件 → `superseded`，`analysis_run_id=null`，不新建阶段。

### 3.3 阶段矩阵与复用（已通过部分）
- `published_at` 变化：`normalize/extract/value` 3 个新阶段入队，`classify/relevance/tags/embedding` 复用（`engine=cache`、`reuse_of`/`result_ref` 指向原阶段），总 7 行不重复。
- `source` 变化：`normalize/value` 2 个新阶段，其余复用；`title` 变化：7 个阶段全部新建（0 复用）。
- 词表文件变化：`tags.json` 变化 → 3 新建（tags/extract/value）；`categories.json` 变化 → 5 新建（classify/relevance/tags/extract/value）；与测试一致。
- 复用不复制 `result_json`，`result_ref` 经 `_resolve_result_key` 可解析；同 `stage_key` 终态行不覆盖。

### 3.4 degraded 与投影守卫
- 全部阶段 `engine=rules`（正常归一化/embedding 除外）→ 投影 `analysis_state=degraded`；缺失 `analysis_stage_results` → 投影拒绝（`result_missing:<stage>`），不写 `analyzed_articles`。
- 跨 generation 复用场景（仅改 `published_at`，`classify/relevance/tags` 以 `engine=cache` 复用且继承 `degraded=1`）→ 新投影仍为 `degraded`，没有伪装成 `complete`（独立复现 `G1/G2`）。
- 新 generation accepted 后，旧 generation 调用 `project_generation` → `{projected: false, reason: superseded}`，不覆盖旧投影；旧投影行在 transition 期间保持可读、`analysis_state=refreshing`。

### 3.5 Reconcile（除时区外）
- 固定 `now=2026-12-30T12:00:00Z`、24h 窗口，对同一 crawler DB：`dry-run` 前后 insight DB 文件 **SHA-256 完全一致**（`true`），crawler DB SHA-256 一致，`ingest_events/analysis_stage_runs/runs` 均为 0（未写库）。
- `--apply` 第一次：`selected=1, events_created=1, stages_created=7`；第二次：`events_created=0, stages_created=0, replayed=1`，表行数不变（`ingest_events=1, stages=7, runs=1`）；crawler DB 字节不变。
- `--apply` 与 `--dry-run` 同时指定 → exit 2；缺 crawler 来源 → exit 2；`--fail-on-findings` 有发现 → exit 1（测试实跑通过）。
- 分类 `missing_in_insight/hash_mismatch/stage_incomplete/queued_stale/outbox_backlog/orphan/legacy` 的样本/计数由 `test_reconcile_classifies_all_finding_kinds` 覆盖并通过；输出无正文/标题/正文 URL 标记。

### 3.6 只读库行为
- `chmod(S_IREAD)` 后直接对 DB 执行 `CREATE TABLE` 实测抛 `OperationalError: attempt to write a readonly database`，证明只读测试非空壳。
- 只读库缺 `analysis_stage_runs` 表时 `init_db` 抛 `RuntimeError: 只读数据库 schema 落后，缺少: 表 analysis_stage_runs`；缺 `analyzed_articles.analysis_state` 列时抛缺列错误（测试通过）；只读且 schema 完整时 `init_db` 成功（空操作）。

### 3.7 Freshness 报表
- 独立构造样本验证分段与分位数：`source=A` 的 `published_to_commit` 为 60/300s（mean 180、p50 60、p95/p99 300），`end_to_end_published` 300/480s（mean 390、p50 300、p95/p99 480），`ingest_to_analyzed` 120/180s（mean 150）；stage `classify`：`stage_queue_wait=10s`、`stage_exec=30s`、`ingest_to_stage_done=110s`（与手工预期一致）。
- `degraded` 单独计数（1）并计入 `available`；`legacy` 单独计数且不进入端到端可用指标；无发布时间/未来发布时间/super suspect/负时长/缺失 commit/缺失 ingest 均有独立计数。
- crawler 无 outbox 时 `first_seen_at` 按 `Asia/Shanghai` 本地墙钟换算 UTC 正确：`10:50` → `02:50Z`，legacy 行 `published_to_commit=6600s`（01:00Z→02:50Z）；`r6` `12:00` → `04:00Z`，`end_to_end_discovered=900s`。
- quiet window `08:30-08:31 UTC`：`excluded=1`，adjusted 中 source B 从 2 降为 1；raw 保持不变，`quiet_window.windows/timezone` 输出正确；报告与 CLI JSON/table 均不含标题/正文/URL 标记。

## 4. Must-fix（阻断验收）

### M1. 退役为 `skipped/superseded` 的旧阶段被投影当作有效完成，静默产出空结果投影

- **位置**：`app/ingest.py:693-714`（`_retire_old_stages` 把旧 queued/retryable 置 `skipped` + `error_category='superseded'`）、`app/ingest.py:568-577`（`ensure_stages` 对已存在 `stage_key` 的 `succeeded/skipped` 直接计为复用、不重建）、`app/ingest.py:765-790`（`_resolve_required_results` 对 `skipped` 直接 `continue`，不校验 `error_category`）、`app/ingest.py:800-1021`（投影按上述结果写 `analyzed_articles`）。
- **复现**（`wp3_review_part1.py` 场景 E）：`settings` 仅将 `value_body_chars` 从 4000 改为 4001（`analysis_version` 改变，`content_hash`/`hash_version` 不变）。
  1. 用旧 settings 入队同一文章，7 个阶段全 `queued`（未执行）；
  2. 用新 settings 入队同内容新事件：旧 generation 的 `normalize/classify/relevance/tags/extract/embedding` 因 `analysis_version` 变化被 `_retire_old_stages` 标为 `skipped/superseded`；`value` 新 `stage_key` 入队；`ensure_stages` 对上述 6 个已存在旧 `stage_key` 直接复用，`gen2` 仅 `value` 为 queued；
  3. 仅完成 `value` 并写结果，调用 `project_generation(..., analysis_version=av2)`。
- **真实结果**：`project_generation` 返回 `{'projected': True, 'analysis_state': 'complete', ...}`；`analyzed_articles` 投影行：`category=None, tag_engine='', extract_engine='none', relevance_score=None, analysis_state='complete'`。即必需阶段 `normalize/classify/relevance/tags/extract` 从未在新 generation 执行，却被当作 `skipped` 满足投影，写出“已完成”的空分析。
- **影响**：部署或词表/配置升级（仅某阶段 stage_version 变化、同内容 hash）与队列积压/中途切换叠加时，会静默丢弃分类、标签、相关性、抽取结果并标记 `complete`；用户看到的是空结果却被 freshness 计为可用，且旧 `superseded` skipped 行还可能在 `attach_freshness.stage_completed_at` 中被展示为已完成阶段。
- **修复建议**：`_retire_old_stages` 不应把 `stage_key` 仍属于新 generation 的阶段退役（同 `content_hash/hash_version/stage/stage_version` 的行应保留/重新入队为 queued），或 `ensure_stages` 发现 `status='skipped' AND error_category='superseded'` 且 `stage_key` 被当前 generation 命中时重置为 `queued`；`_resolve_required_results`/投影必须把 `skipped+superseded` 视为未完成并拒绝投影（返回 `stage_incomplete`/`superseded_stage`）；`attach_freshness` 不应把 `superseded` 的 skipped 行计入 `stage_completed_at`。补回归测试：旧 generation queued → 仅局部版本变化 → 新 generation 入队 → 仅完成新阶段后投影必须返回未完成/或已重新排队旧阶段，绝不能产出空字段 `complete`。

### M2. 上游 prompt/配置版本变化不级联下游（`stage_key` 命中旧行即跳过，`stage_input_hash` 被忽略）

- **位置**：`app/ingest.py:109-181`（`stage_versions`；relevance/tags/extract/value 的版本只包含自身 prompt 常量与自身配置，不包含上游 prompt/配置版本）、`app/ingest.py:39-47`（`_STAGE_DEPS` 仅用于 `stage_input_hash` 的 upstream 摘要）、`app/ingest.py:190-199`（`stage_input_hash` 含 upstream 版本摘要）、`app/ingest.py:560-577`（`stage_key` 不含 `stage_input_hash`；`ensure_stages` 只按 `stage_key` 查已存在行，`succeeded/skipped` 直接计为复用）。
- **复现**（`wp3_review_part2.py` 场景 C1–C4，`wp3_review_part5.py`）：gen1 全阶段完成并投影；仅 monkeypatch `tagging.CLASSIFY_PROMPT_VERSION = old + '-x'`（对抗性模拟 prompt 常量升级，等同于改 prompt 版本但不改词表文件）。
- **真实结果**：
  - classify prompt 变化：新 generation `status=accepted, stages_created=1, stages_reused=6`；仅 `classify` 新 `queued`，`relevance/tags/extract/value` 仍是 `old_av` 的 `succeeded` 旧行，未重新入队、未重算。
  - tags prompt 变化：`stages_created=1, stages_reused=6`；仅 `tags` 新 `queued`，`extract/value` 未重排（`extract/value` 的旧行 `old_av` 直接复用）。
  - 根因：`relevance` 自身 `stage_version` 不含 `CLASSIFY_PROMPT_VERSION`，`extract`/`value` 自身 `stage_version` 不含 `TAGGING_PROMPT_VERSION`；这些上游版本只进入 `stage_input_hash` 的 `upstream` 摘要，但 `ensure_stages` 在 `existing_row is not None`（按不包含 `stage_input_hash` 的 `stage_key` 命中）时直接复用，从不比较 `stage_input_hash`。
- **影响**：实现报告 §2.3 明确声称“词表/提示/配置/embedding 版本按阶段及依赖传递（classify 级联下游；tags→tags/extract/value；schemas→extract/value；…）”，但实际只有“词表文件变化”因下游自身 `stage_version` 也包含该词表摘要而级联；仅 prompt 版本变化（真实部署中常见）或 `max_tags_per_article`/`tag_body_chars`/`extract_body_chars` 等设置变化时，下游阶段保留旧结果，产生与新 prompt 不一致的旧抽取/标签/价值分，并再次触发 S1 的 reconcile 误报。
- **修复建议**：二选一并补测试：(a) 在 `stage_versions` 中让依赖阶段（如 extract 依赖 tags 版本、value 依赖 classify/tags/extract 版本）把上游 `stage_version` 摘要纳入自身 `stage_version`，使 `stage_key` 随之变化；或 (b) `ensure_stages` 对命中 `stage_key` 但 `stage_input_hash` 不同的行不得视为已完成，应新建/重排受影响阶段（注意 `stage_key` 唯一约束需同步设计，如将 `stage_input_hash` 纳入 key 或清理旧行）。至少新增 `classify prompt-only`、`tags prompt-only`、`max_tags_per_article`、`tag_body_chars`、`extract_body_chars` 的矩阵测试，断言受依赖阶段均被 `queued`、其余阶段 `cache` 复用。

### M3. Reconcile 时间窗/陈旧判断把 crawler 本地墙钟当 UTC，生产时区下漏掉最近 8 小时

- **位置**：`app/reconcile.py:162-166`（`from_dt`/`to_dt` 以 UTC 直接 `strftime('%Y-%m-%d %H:%M:%S')` 后与 crawler `articles.updated_at` 比较）、`app/reconcile.py:231-234`、`app/reconcile.py:269-273`（API 模式 `updated_at >= to_crawl` 即提前 `break`）、`app/reconcile.py:111-139`（`crawl_jobs.created_at` 直接用 `parse_utc` 按 UTC 解析算年龄）。证据：crawler `E:\news\news_crawler.py:299-300` `now_iso()` 返回本地时区墙钟；`E:\news\docker-compose.yml:20,47,92` 设置 `TZ: ${TZ:-Asia/Shanghai}`；`E:\news-insight\docker-compose.yml` 未设置 TZ（通常 UTC）。
- **复现**（`wp3_review_part3.py` 场景 R1/R4）：固定 `now=2026-12-30 12:00:00Z`（上海本地 20:00），默认 1440 分钟窗口；crawler DB 写入两条真实 `status=ok` 文章：
  - 新鲜文章：真实更新 `11:00Z`（now-1h），crawler 本地墙钟 `2026-12-30 19:00:00`；
  - 旧文章：真实更新 `2026-12-29 11:00Z`（now-25h，窗口外），crawler 本地墙钟 `2026-12-29 19:00:00`；
  - 新鲜 queued `crawl_jobs`：本地 `2026-12-30 19:00:00`（真实 1h 前）；旧 job `2020-01-01`。
  窗口边界为 `2026-12-29 12:00:00 .. 2026-12-30 12:00:00`，与本地墙钟字符串直接比较。
- **真实结果**：`crawler_rows=1`，`missing_in_insight` 仅命中旧文章 `2222…`（真实 25h 前、本应在窗口外）；新鲜文章 `1111…` 被排除（0 命中）；`queued_stale=1` 仅命中 `job-old`，新鲜 queued job 因 `parse_utc('2026-12-30 19:00:00')` 被当成未来 UTC 时间（age 为负）而未命中。API 模式（`wp3_review_part3.py` R4）对同一新鲜本地 `19:00:00` 行返回 `crawler_rows=0`（`updated_at >= to_crawl` 提前 break）。
- **影响**：默认 `--window-minutes 1440` 在 Asia/Shanghai crawler + UTC insight 部署下实际只覆盖本地窗口前 16 小时（漏掉最近 8 小时的新入库/更新与补偿候选），并在窗口左边界多纳入 8 小时旧数据；`--fail-on-findings`/自动补偿会漏掉刚发生的发布中断。`crawl_jobs` 的 stale 判断同样偏移 8 小时（需 >8h+阈值才报）。
- **修复建议**：明确 `--from/--to/--window-minutes` 的时区口径；对 crawler 墙钟字段按来源时区（`TZ`/配置，默认 Asia/Shanghai，或站点 `timezone` 列）换算为 UTC 后再比较，或统一在 crawler 侧存储/提供 UTC；API `/v1/articles/changes` 的 `updated_since`/`to_crawl` 同理；`crawl_jobs.created_at` 按 crawler 本地时区解析。补充非 UTC 时区下的窗口左右边界与 stale 测试（测试环境进程 TZ=Asia/Shanghai 时运行也应通过）。

### M4（跨服务契约，需 WP3 crawler/insight 协同修复）：409 `hash_mismatch` 的“整批 409 + rejected 永久幂等”与 crawler outbox 重试契约冲突

- **位置（insight）**：`app/ingest.py:1094-1115`（`event_id` 已存在时先返回既有结果，不再重新校验/接受）、`app/ingest.py:1116-1143`（`hash_mismatch/input_parts_mismatch` 以 `status='rejected'` 写入 `ingest_events`，同一 `event_id` 永久保留）、`app/main.py:1459-1472`（任一事件 409 则整批 HTTP 409，`data.results` 带逐条结果）。
- **位置（crawler，只读核对）**：`E:\news\outbox.py:25-32`（`RETRYABLE_REASONS` 含 `hash_mismatch`）、`E:\news\outbox.py:336-350`（内容变更时原地更新 outbox 行的 `content_hash`，保留 `event_id`）、`E:\news\outbox.py:402-419`（`_post_batch` 对 `HTTPError` 丢弃响应体返回 `raw=''`）、`E:\news\outbox.py:470-478`（非 2xx 且非 `{400,405,413,415,422}` 时整批所有事件 `retry`）。
- **复现**（`wp3_review_part1.py` 场景 C）：先 POST 一个篡改 `content_hash` 的事件 `event_id='retry-evt'` → HTTP 409 `rejected/hash_mismatch`；随后将同一事件修正为正确 hash（相同 `event_id`、相同文章内容）再 POST → 仍返回 HTTP 409 `rejected/hash_mismatch`，`analysis_stage_runs` 仍为 0。
- **额外影响（契约核对）**：一个批次只要包含一条 hash_mismatch，insight 返回整批 HTTP 409；crawler 的 `_post_batch` 在 409 时不解析响应体，`_apply_results` 把该批所有事件（包括已被 insight `accepted` 并已入队的健康事件）全部置 `retry`，健康事件无法被确认，反复重试直至 `attempts` 耗尽变 `dead`；同时 crawler 在文章内容更新时会原地更新 outbox 的 `content_hash` 但复用同一 `event_id`，而 insight 已经将该 `event_id` 永久记为 rejected，即使 crawler/insight 版本修正后也无法自愈（只能等 dead 后靠 reconcile 新事件 ID 补偿）。
- **修复建议**：跨服务二选一或同时：(1) insight 对 `hash_mismatch/input_parts_mismatch/unsupported_*` 等可重试拒绝不写入 `ingest_events` 的永久 rejected 行（或重放同一 `event_id` 时重新校验 payload，允许纠正/升级后接受）；(2) crawler `_post_batch` 对 409 解析 `data.results` 逐条映射（`rejected/hash_mismatch` 只重试该条，健康条 `accepted` 正常 delivered），且整批响应语义与设计 §4.2/§5.1 统一。补一条跨服务契约测试：批内含 1 条坏 hash + 1 条好事件 → 好事件可 delivered、坏事件重试后可恢复（或明确 dead 且可 reconcile 找回）。

## 5. Should-fix（不阻断本轮门禁，但建议修复）

### S1. Reconcile 对“跨 analysis_version 复用的阶段行”误报 `stage_incomplete`，且修复事件恒为 duplicate no-op

- **位置**：`app/reconcile.py:378-390`（`stage_map` key 含 `analysis_version`）、`app/reconcile.py:438-465`（只按当前 `analysis_version` 查阶段，缺阶段即 `stage_incomplete` 并加入 repairs）。
- **复现**（`wp3_review_part5.py`）：tags prompt 变化后新 generation 只新建 `tags` 阶段，其余阶段复用旧的 `succeeded` 行（`analysis_version` 仍为旧值）；完成 `tags` 后 `project_generation` 返回 `projected=True, analysis_state=complete`，`analyzed_articles.analysis_version` 已是新值；但 `reconcile.build_plan` 输出 `stage_incomplete=1`，样本 `missing_stages=[normalize, classify, relevance, extract, value]`，`repairs=[('stage_incomplete','stages_missing_or_incomplete')]`。
- **影响**：任何仅部分阶段 `stage_version` 变化（value-only、embedding settings、prompt-only）且同内容 hash 的投影完成后，`reconcile` 每次都会误报 `stage_incomplete`，`--fail-on-findings` 长期非零；`--apply` 发送的确定性 event_id 已是 duplicate，不新增阶段，但报告永不清零。
- **修复建议**：阶段完成度按 `(namespace, article_id, content_hash, hash_version, stage)` 取“最新终态行”判断（跨 `analysis_version` 容忍复用行），或 `ensure_stages` 在复用旧行时为新 generation 插入带当前 `analysis_version` 的复用行；补“部分阶段版本升级后投影完成 → reconcile 零 `stage_incomplete`”测试。

### S2. `/v1/articles` 的 freshness 元数据字段语义错位

- **位置**：`app/db.py:1715-1716`：`freshness.first_seen_at` 取 `item.get('source_updated_at')`（上游 `articles.updated_at` 快照，不是首次发现时间），`freshness.crawler_committed_at` 恒为 `None`。
- **复现**（`wp3_review_part4b.py` G7）：投影行返回 `freshness={'first_seen_at': '2026-12-30 10:10:00', 'crawler_committed_at': None, ...}`，而 `source_updated_at` 正是 crawler 更新时间；crawler commit/outbox 时间在设计 §10.3 属可返回值，这里没有。
- **影响/建议**：客户端按字段名会把“上游更新时间”误读为“首次发现时间”，且无法获得 crawler 提交时间；建议将 `first_seen_at` 置为可得的 first_seen/未提供则 null（或改字段名并在契约文档说明），并考虑在 insight 有 `analysis_article_inputs` 的情况下存储/暴露 `crawler_committed_at`，或明确文档其为 null。

### S3. Freshness 报表 stage group 的 `count` 语义与分组级缺失指标

- **位置**：`app/freshness.py:468`：stage group 的 `count = sum(m['count'] for m in metrics.values())`。
- **复现**（`wp3_review_part3.py` F3）：只有 1 条 `classify` 阶段样本，但 stage group `count=3`（因为同时统计了 `ingest_to_stage_done/stage_exec/stage_queue_wait` 三个指标各 1 条）；容易把“指标样本数之和”误读为阶段行数。
- **建议**：stage group 单独给 `samples`/`stage_rows` 计数（或明确 `count` 为 metrics 样本总和），并按组输出 `missing_commit/missing_ingest/degraded/suspect_published` 与 `error_rate`（设计 §8.3 期望字段，当前仅全局 counts 有缺失/degraded，无 error_rate）。

### S4. 同秒 `updated_at` 重排时较旧事件可能重新成为当前 generation

- **位置**：`app/ingest.py:677-690`（`_is_superseded` 使用 `incoming < existing` 严格小于；相等不判旧）、`app/ingest.py:1271-1279`（同 hash 且 latest_av 相同才 duplicate；不同 hash 直接 accepted 并 supersede 旧事件）。
- **说明**：crawler `articles.updated_at` 为秒精度本地墙钟，同秒两次保存会产生相同 `updated_at` 的不同 hash；若两个事件到达顺序与保存顺序相反，后到的旧版本因时间戳相等会被 accepted 并覆盖新版本。建议在事件中携带 outbox `seq` 作为排序/幂等依据，或同时间戳时采用确定性 tie-break（并拒绝旧版本覆盖新版本）；至少补同秒不同 hash 的乱序测试。

### S5. 测试真实性与覆盖缺口

- 23 项 WP3 新测试均实跑通过，断言多数落到 DB 行与响应，不是空壳；但存在以下缺口：未测 prompt-only / 配置项-only 级联（M2）、未测旧 queued 阶段退役后投影（M1）、未测非 UTC 本地墙钟下 reconcile 窗口（M3）、未测 409 跨服务重试（M4）、未测跨 `analysis_version` 复用的 reconcile 分类（S1）。
- `tests/test_wp3_ingest.py:251` 对拒绝事件重放使用 `assert replay.status_code in (200, 409)` 偏宽（实际确定返回 409）；建议收紧为 409 并断言业务码 40903。
- 建议补齐上述场景的回归用例，并把 `value_body_chars`/prompt 常量变化、Asia/Shanghai 墙钟、跨版本复用后的 reconcile 纳入 `tests/test_wp3_*.py`。

## 6. 其他核实结论 / 非阻断说明

- `analysis_contract.py` 与 crawler `E:\news\analysis_contract.py` 的 canonical JSON、`effective_title`/`effective_body`、`input_parts`、`stage_key` 公式逐字一致（`stage_key = sha256('v1\x1f'+namespace+\x1f+article_id+\x1f+content_hash+\x1f+hash_version+\x1f+stage+\x1f+stage_version)`）；crawler outbox payload 字段与新 ingest 校验字段对齐（`event_id/payload_version/namespace/run_id/origin/article_id/source/content_hash/hash_version/body_content_hash/input_parts/trace_id/article`）。
- 题述“不存正文/密钥”：`ingest_events`、`analysis_stage_runs`、`analysis_stage_results`、`runs` 均无标题/正文/密钥（现有测试与独立请求均无标记泄漏）；但 `analysis_article_inputs` 按 WP4 设计 §3.4 存储 `title/body/body_html/url` 供阶段恢复，响应与错误体不返回这些值。这是 WP3/WP4 设计的明确例外，需在隐私/保留期审批中保留关注（报告 §5.8 已列未决）。
- 只读库缺失新表/新列时报错清晰且包含表名/列名；`PRAGMA user_version` 保持检索归一版本 2，不被 WP3 schema 覆盖。
- WP4 预留列/索引（`analysis_stage_runs` 的 created_at/queued_at/retry_count/provider_attempts/budget_deferrals/lease_epoch/retry_after_at/reuse_of/degraded/fallback_reason/duration_ms 与 claim/run_status/generation 索引；`analysis_stage_results.result_hash/updated_at`）在新建库和老库补列路径均已存在并通过迁移测试。
- `/v1/articles` 旧字段/旧信封保持兼容（627 项全量测试含既有 604 项通过）；新增 `content_hash/hash_version/analysis_version/source_updated_at/ingested_at/analysis_state/freshness` 与列表 `meta.as_of/latest_analyzed_at`；`/v1/sources` 形状未改。
- 未验证范围：未做真实 LLM/付费调用、真实站点/生产流量、多进程高并发竞态、生产大库迁移；所有结论基于临时 SQLite、TestClient/localhost mock 与源码审阅。

## 7. 建议处理顺序

1. **M1 + S1 + M2** 一起修（同属 generation/阶段复用模型）：先保证旧 skipped 不被当作完成或重新排队，再修正依赖版本进入 `stage_key`/`stage_version` 的级联，最后统一 reconcile 的阶段完成度口径。
2. **M3**：统一 reconcile 两侧时区口径并补 Asia/Shanghai 回归测试。
3. **M4**：与 crawler 侧对齐 409/逐条结果/`event_id` 重试契约（建议同时改 insight rejected 持久化策略与 crawler `_post_batch` 解析）。
4. S2/S3/S4/S5 作为后续清理与测试补强。

## 8. 审查结论

**CHANGES REQUIRED**。门禁命令与现有 23 项测试通过，但 M1/M2/M3/M4 均在隔离环境真实复现，涉及静默错误投影、版本升级后阶段结果陈旧、补偿窗口漏项与跨服务重试死循环，修复并补回归测试后再行验收；S1–S5 建议同批处理。