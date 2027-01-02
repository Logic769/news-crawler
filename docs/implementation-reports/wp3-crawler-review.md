# WP3 crawler 侧独立审查报告

- 共享任务：`task-14`（Timeline `tree=tree-beec32e3d5753222` / `tasks=wp3`）
- 审查对象：`E:\news` 当前相对 `HEAD ab3f4fdf0fb1e99514003b40282e8b18a31b8005` 的 WP3 crawler 改动与新增回归测试
- 对照：计划 `docs/superpowers/plans/2026-12-30-llm-cost-system-optimization.md` WP3/§2.2/§3、`docs/implementation-reports/wp3-contract-design.md`、`docs/implementation-reports/wp3-crawler-report.md`
- 方式：独立只读审查；未修改任何代码/配置/生产 DB/提交；仅用临时目录、临时 SQLite 与 `127.0.0.1` mock HTTP 复现，唯一写入本文件。
- **结论：`CHANGES REQUIRED`**（3 项 Must-fix，若干 Should-fix；核心实现与全部门禁通过，但存在契约/安全/部署一致性缺口）。

## 1. 结论摘要

| 类别 | 数量 | 要点 |
| --- | --- | --- |
| 门禁实测 | 全部通过 | compileall / unittest 567 / smoke / api_smoke / ruff / mypy 均 exit 0 |
| Must-fix | 3 | API crawl 未与 scheduler 共享锁/跨进程租约；错误摘要脱敏遗漏 Bearer/Cookie；Compose 白名单与 README 不一致（NEWS_NAMESPACE、OUTBOX_JITTER_RATIO、OUTBOX_INGEST_PATH） |
| Should-fix | 7 | `changes` 对非 ok 行计算 content_hash；dead 事件阻止同 hash 重发；来源列表抓取失败丢失 429/403/Retry-After 分类且 parse_empty 不退避；全跳过 run 仍触发旧分析；changes 契约/字段不一致；Retry-After 头部大小写；DB 不可用时的调度重跑边界 |
| 核心实现 | 通过 | v13 additive 迁移/幂等/旧库升级/只读访问、canonical hash/input_parts、save_article 同事务 outbox、非 ok 不发事件、active 唯一索引、outbox 无标题/正文、drain claim/lease/ack/重试/退避/Retry-After 截断/死信/superseded/reaper/锁/dry-run、changes seq 无漏重、updated_at tie-break、/v1/runs 脱敏、scheduler misfire 合并补跑与锁冲突账本 |

## 2. 门禁实测（清空代理变量，使用 `E:\news\.venv`）

前置：移除 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY` 及小写同名变量。

| 命令 | 真实结果 |
| --- | --- |
| `.venv\Scripts\python.exe -X utf8 -m compileall -q .` | exit 0（无输出） |
| `.venv\Scripts\python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 567 tests in 25.012s` / `OK (skipped=1)`，exit 0（基线 536 + 新增 31） |
| `.venv\Scripts\python.exe -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| `.venv\Scripts\python.exe -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| `.venv\Scripts\ruff.exe check .` | `All checks passed!`，exit 0 |
| `.venv\Scripts\mypy.exe --no-incremental` | `Success: no issues found in 78 source files`，exit 0 |
| `python -c "import yaml; yaml.safe_load(open('docker-compose.yml', encoding='utf-8'))"` | 解析通过；services = `api/crawler/scheduler`；实测 `api` 无 `NEWS_NAMESPACE`、`scheduler` 无 `OUTBOX_JITTER_RATIO` |

## 3. 独立复现（临时目录 / 临时 DB / 本地 mock）

临时脚本位于 `%TEMP%\wp3_review_repro.py` 与 `%TEMP%\wp3_review_repro2.py`（未写入仓库），运行命令：

```powershell
# 先 Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy
& E:\news\.venv\Scripts\python.exe -X utf8 "$env:TEMP\wp3_review_repro.py"
& E:\news\.venv\Scripts\python.exe -X utf8 "$env:TEMP\wp3_review_repro2.py"
```

| 复现场景 | 实际结果（合成数据） | 判定 |
| --- | --- | --- |
| 旧库 v12→v13：构造 v12 表结构+`user_version=12`，连续两次 `init_db`；再用 `file:...?mode=ro` 打开；删除 `idx_article_outbox_active` 后再次 `init_db` | `version=13`；新列/5 张新表/新索引齐全；历史行 `analysis_hash`/`last_run_id` 为 NULL；只读连接可查询（count=1）；被删索引自动补建 | 通过 |
| outbox 幂等：同内容重复保存、内容变更、回退旧内容、同 hash 再次保存；`commit=False` 外层回滚；非法 namespace；dead 事件后同 hash 再保存 | 事件数序列 `[1,1,2,2,3,3,3]`；`run_id` 更新为 `r2`；outbox 行不含合成标题/正文标记；非 ok 保存不改写 `analysis_hash` 且不发事件；`commit=False` 回滚无文章无事件；非法 namespace 抛 `ValueError` 并回滚；**dead 事件后同 hash 再保存仍为 1 条事件（不重发）** | 通过（dead 不重发见 Should-fix） |
| `/v1/articles/changes`：5 篇 ok 文章 + 1 篇 old；seq 游标 `limit=2` 翻页；`updated_since` 同秒 tie 用 `limit=1` 翻页；未带 key 鉴权 | seq = `[1,2,3,4,5]`、3 页无重复；seq 事件不含 `content`/`title`；未鉴权 401、带 key 200；tie 翻页 6 行且唯一；**`status=all` 下 old 行返回非空 `content_hash`** | 通过（非 ok hash 见 Should-fix） |
| drain mock：`127.0.0.1` HTTP 服务 200 `accepted`/`duplicate`，重放 drain；部分成功（accepted / rejected temporary / rejected schema_invalid）；429 + `Retry-After: 120`（`backoff_max=60`、`max_attempts=2`）；超时；空 `INSIGHT_URL`；dry-run | 2 条均 delivered，重放 claimed=0 且仅 1 次请求；路径 `/v1/ingest/articles`、`schema_version=1`、`X-API-Key` 已发送（HTTP 头大小写不敏感）；请求体含文章快照、outbox 不含正文；partial = delivered/pending/dead；429 首次 pending（`attempts=1`、重试延迟约 59.9996s 受 cap 截断、`http_429`），第二次 dead（`attempts=2`）；超时 pending/`timeout`；空 URL claimed=0 + `insight_url_not_configured`；dry-run due=1、0 请求、不改状态 | 通过 |
| 锁共享探针：持有 scheduler `.crawl.lock` 时调用 `execute_crawl`（mock 列表采集），检查 `crawl_runs`/`crawl_source_state` | API crawl 仍执行（采集调用=1），生成 `trigger=api_job` run（`planned_sources=1, source_ok=1`）；成功后 `crawl_source_state.next_earliest_at` 为 NULL | **不通过，见 Must-fix 1** |
| 脱敏探针：`sanitize_error_summary('Authorization: Bearer <demo-token>')`、`Cookie: demo=1` | 实际输出 `Authorization=<redacted> DEMO_TOKEN`（token 未脱敏）；`Cookie: demo=1` 原样保留 | **不通过，见 Must-fix 2** |

## 4. Must-fix

### M1. API crawl 与 scheduler 未共享抓取锁/跨进程来源租约，可并发抓取同一来源

- 证据：
  - `scheduler.py:524-539` 用 `FileLock(args.lock_file)` 保护 scheduler 抓取；`record_lock_conflict` 记录 skipped。
  - `news_api/tasks.py:86-149` 的 `execute_crawl` 直接 `init_db` → `create_crawl_run` → `ThreadPoolExecutor` 调 `run_source`，**未获取同一把 `.crawl.lock`，也无 DB lease**。
  - `news_crawler.py:4896-4930` 的来源占位把 `next_earliest_at` 设为 `now + min_interval_seconds`；而 `min_interval_seconds` 默认 0（`news_crawler.py:4744-4747`），成功后 `_finish_source_state` 也写 NULL（`news_crawler.py:4819-4824`），因此默认配置下 `crawl_source_state.next_earliest_at` 不构成任何互斥。
  - 复现探针（§3）：持有 scheduler 锁期间 `execute_crawl` 仍执行并完成一轮抓取；`crawl_source_state.next_earliest_at` 为 NULL。
- 影响：调度容器与 API 容器（或手动/并发触发）可以同时抓同一来源，放大请求与 SQLite 写冲突，违背契约 §9.2（“锁范围覆盖所有 crawler 入口：API execute_crawl 与 scheduler 共享同一把日/周/全局 crawl 锁（或 DB lease）……否则两者可同时抓同一来源”）与 §11.2 #4（“API 并发 crawl……无并发重叠抓取”）。实现报告 §5.3 只声明了“来源级最大并发 lease 未实现”，未披露 API/scheduler 锁未共享。
- 建议：`execute_crawl` 获取与 scheduler 同一把 `CRAWL_LOCK_FILE`（可配置）或 DB lease；拿不到锁时返回可识别的 busy/skipped 结果（不破坏旧 job 状态字段）或延迟重试；来源级可增加真正带租约/并发上限的 claim；补充“锁被占时 API crawl 不抓取”的确定性测试。

### M2. 错误摘要脱敏遗漏 `Authorization: Bearer <token>` 的 token 本体与 `Cookie` 头

- 证据：`analysis_contract.py:166-181` 的 `_SECRET_RE` 为 `(?i)(api[_-]?key|token|authorization|password|secret)\s*[=:]\s*\S+`：
  - `Authorization: Bearer <demo-token>` 只匹配到 `Bearer`，替换后残留 `DEMO_TOKEN`；
  - `Cookie: ...` 不在关键字列表，原样保留；
  - 现有测试 `regression/test_wp3_migration.py:209-216` 只覆盖 URL 查询串与 `api_key=SECRET`。
- 实测输出：`Authorization=<redacted> DEMO_TOKEN`、`Cookie: demo=1`（合成值）。
- 影响：该函数用于 `crawl_run_sources.error_summary` 与 `article_outbox.last_error_summary`；若异常文本带认证头发言或 Cookie，敏感值会进入账本/`/v1/runs` 响应，违背契约 §11.2 #7（“错误摘要脱敏测试覆盖；……不含……密钥、Cookie”）及报告 §4 的安全声明。
- 建议：按“整行/整头”脱敏（例如对 `Authorization\s*[:=].*`、`Cookie\s*[:=].*`、`(?:Bearer|Basic)\s+\S+` 整体替换为 `<redacted>`），并增加 Bearer/Cookie/带空格 token 用例；不要把“正文内容”类任意文本作为安全样例保留在账本。

### M3. `docker-compose.yml` 环境变量白名单与 README/AGENTS 不一致，非默认 `NEWS_NAMESPACE` 会造成命名空间分裂

- 证据：
  - `docker-compose.yml:52-63` 的 scheduler 白名单未包含 `OUTBOX_JITTER_RATIO`、`OUTBOX_INGEST_PATH`，而 `README.md:183-190` 与报告 §2.6 声明二者可通过 `OUTBOX_*` 配置（`outbox.py:128-136` 确实读取）。
  - `docker-compose.yml:84-97` 的 `api` 服务未透传 `NEWS_NAMESPACE`；只有 scheduler 透传（`docker-compose.yml:62`）。
  - `news_api/app.py:411-413` 的 `/v1/articles/changes` 默认 namespace 来自 `analysis_contract.get_namespace()`（读 `NEWS_NAMESPACE`）；`execute_extract` 也使用默认 namespace。
- 影响：按 README 设置 `NEWS_NAMESPACE=prod` 时，Compose 下 scheduler/crawler 写入 `prod` 事件，API 容器默认仍查 `news`（默认 `/v1/articles/changes?cursor=...` 返回空）；API extract 的 outbox/事件仍写 `news`，同一部署出现两套 namespace。`OUTBOX_JITTER_RATIO`/`OUTBOX_INGEST_PATH` 在 Compose 中无法按文档配置。
- 建议：为 `api` 增加 `NEWS_NAMESPACE: ${NEWS_NAMESPACE:-news}`，为 `scheduler` 增加 `OUTBOX_JITTER_RATIO`、`OUTBOX_INGEST_PATH`（并核对 report/AGENTS/README 的其他环境变量清单）；增加 compose 配置断言测试或在文档中明确非透传变量。

## 5. Should-fix

### S1. `changes?updated_since` 在 `status!=ok`（或 `status=all`）时仍计算并返回 `content_hash`

- 位置：`news_api/db.py:603-625`（无 `analysis_hash` 时对任意行调用 `compute_analysis_snapshot`），与 `news_api/db.py:546-570` 的 seq 模式不同。
- 实测：`status=all` 下 `status=old` 行返回非空 `content_hash` 与 `hash_version=news-analysis-input-v1`。
- 契约 §2.2 明确“无法计算（例如 `status != ok`）不发事件”“`content_hash` 为空/不可用不得作为阶段键”。默认 `status=ok` 避免了默认路径暴露，但显式 `status=all`/非 ok 过滤会让下游把非 ok 行当成可分析输入。
- 建议：兜底计算前判断 `row["status"] == "ok"`；非 ok 行返回 `content_hash=None`（或明确标记不可用），并补 `status=all` 断言。

### S2. dead 事件阻止同 hash 重复保存时重新发事件，恢复只能靠改内容

- 位置：`news_crawler.py:395-406`：`old_hash == new_hash` 时只要存在任意状态事件（含 `dead`/`superseded`）就返回、不插入新事件。
- 实测（§3）：事件置为 `dead` 后，同内容再次 `save_article(status='ok')`，事件数保持 1，仍为 dead。
- 契约 §3.1 写入规则 3 的简单实现是“hash 变化，或该 `(article_id, hash, hash_version)` 从未生成过 **delivered** 事件”；实现报告/AGENTS 表述为“相同 hash 已投递过不重复发”。当前实现把 dead/superseded 也当作“已投递”。
- 影响：insight 短暂不可用/永久 4xx 修复后，原文未变的文章重抓不会生成新事件；当前 WP3 未在 crawler 侧提供 reconcile/重发命令，运维只能改内容或手写 SQL。
- 建议：仅当存在 `status='delivered'` 事件时跳过；允许 dead 后同 hash 重发（新事件或重置原行为由设计定），并补测试；或在文档明确 dead 恢复流程要求 reconcile。

### S3. 来源级错误分类/退避对列表/接口/datastore 抓取失败基本失效，`parse_empty` 不退避

- 位置：`news_crawler.py:2114-2125`（`fetch_list_html` 把 `HTTPError`/其他异常吞为 `None` 或浏览器回退）、`3093-3096`（datastore）、`3210-3213`（API）、`3385`/`3449`（HTML 模板/next 分页）统一返回 `stop_reason='fetch_failed'`；`run_source` 在 `news_crawler.py:4974-4981` 对所有 `fetch_failed` 一律记 `error_category='network'`，拿不到 429/403/超时的原始异常与 `Retry-After`。另外 `news_crawler.py:4982-4989` 把 `parse_empty` 只写进 `error_category`，`source_status` 保持默认 `ok`（4886），`_finish_source_state(failed=False)`（4819-4832）仍清零失败计数、不写退避。
- 影响：列表页 429/403 反爬不会进入 `rate_limit`/`auth` 长退避，也没有 `Retry-After`；持续空列表的来源不会退避，与契约 §9.3 及报告 §2.4 “失败按错误分类+指数退避+jitter+Retry-After”不一致。
- 建议：在采集层保留失败异常/状态码/Retry-After 元数据（如 `stop_detail`）供 `run_source` 分类；`parse_empty` 至少标记为失败/可重试来源并走退避；补充列表 429/403/超时与空列表的 run_source 级测试。

### S4. 全部来源退避跳过的 run 仍可能触发旧 `POST /v1/jobs` 分析，并推进调度 slot

- 位置：`news_crawler.py:5118-5128` 的 `run_exit_code` 忽略 `skipped_backoff`（effective=0、failed=0 → 返回 0）；`scheduler.py:607-610` 只要 `code == 0` 就执行 `_run_outbox_cycle` 且（默认 legacy 模式）`trigger_analysis`；`record_scheduled_success`（`scheduler.py:579-583`）把该 slot 记为已消费。
- 影响：所有来源都在退避期时，旧模式仍会提交一次无意义的 insight 分析作业；契约 §9.3 要求“整轮退出码/状态区分‘全部源跳过’与‘全部失败’，避免触发无意义分析/告警”。`crawl_runs.status='skipped'` 已正确落账，但 scheduler 未读取该状态。
- 建议：`execute_once` 在 `code == 0` 后查询本次 `crawl_runs.status`/counts，`skipped`（仅 skipped_backoff）时不执行 legacy `trigger_analysis`（并按业务决定是否推进 `last_scheduled_for`）；补测试。

### S5. `/v1/articles/changes` 契约/报告细节不一致

- `news_api/db.py:495-517, 546-570`：seq（`cursor`）模式忽略 `include_content`，事件永远只有指针/hash，不返回正文快照；报告 §2.5 称 `include_content=true` 提供 `content`/`raw_content`/`body_html`（仅 `updated_since` 模式成立）。
- `overlap_seconds` 仅在 `updated_since` 模式生效；契约 §4.1 提到的“`overlap_seconds` 与 `created_at >= since` 过滤”在 seq 模式未实现（meta 仍回显 `overlap_seconds`）。
- `news_api/db.py:584` 的 `SELECT * FROM articles` 不含 `latest_outbox_seq`，而 `row_to_article`（`db.py:200-202`）只在存在该列时填 `ingested_event_seq`，因此 `updated_since` 模式该字段恒为 null；与 `/v1/articles` 的兼容增补不一致。
- 建议：要么在 seq 模式（`include_content=true` 时）补文章快照、实现 seq 的 overlap_seconds/created_at 过滤；要么修正 README/报告描述。`updated_since` 查询增加 `(SELECT MAX(seq) FROM article_outbox ...) AS latest_outbox_seq`。

### S6. `Retry-After` 响应头大小写敏感（HTTP 头应不区分大小写）

- 位置：`outbox.py:397, 409` 把 `HTTPMessage` 转成普通 `dict`（丢失大小写不敏感）；`outbox.py:464` 固定 `.get("Retry-After")`。
- 若 insight/代理返回小写 `retry-after`，将解析不到，退避只按本地指数值，可能早于服务端要求重试。
- 建议：保留 `HTTPMessage` 或构造小写归一化字典后再取 `retry-after`；补大小写用例。

### S7. 调度状态数据库不可用时，slot 附近可能连续重复抓取；以及既有日志/错误字段的敏感信息风险

- 位置：`scheduler.py:639-677`：首次无状态且距最近 slot ≤60s 时基线设为上一 slot；若 `_connect_ledger` 始终返回 None（`db` 路径/权限不可用），`record_scheduled_success` 无法推进基线，`continue` 后循环再次以同一基线触发 catch_up，直至 60s 窗口结束；可能在同一窗口内连续跑多次抓取。
- 建议：ledger 不可用时在内存中维护已消费 slot/退避，或本轮失败后等待下次 slot，不要立即重入；补 fake-clock 测试。
- 既有行为（非 WP3 引入）：`news_crawler.py:5013-5018`、`5064` 的 `LOG.exception` 会输出带查询串的原始 URL/异常（单测输出可见带假 `token=` 的 URL），`5026` 把 `str(exc)[:500]` 原样写 `articles.error`；WP3 的脱敏只覆盖 `crawl_run_sources`/`outbox` 摘要。建议对日志与 `articles.error` 也走脱敏或明确此限制（若只按契约范围可标为剩余风险）。

## 6. 已验证通过的关键点（正向证据）

- **Schema/migration**：`SCHEMA_VERSION=13`；v13 列表/5 张表/索引/触发器齐全，早退条件包含新列、新表、索引、触发器与 `content_hash` 缺口（`news_crawler.py:1088-1155, 1184-1187, 1294-1310`）；历史 `analysis_hash` 保持 NULL（语义为不自动全表重算）；v12 升级与重复 `init_db` 幂等；升级后可只读连接查询。
- **analysis contract**：canonical JSON/`sha256:` 前缀/title fallback/`raw_content` 优先/UTC 格式/input_parts 4 组 hash 与契约 §2.2 一致（`analysis_contract.py:92-163`）；namespace 校验严格。
- **save_article 同事务**：`save_article`（`news_crawler.py:3537-3713`）先 upsert 再 `sync_article_analysis_state`（318-452），`commit=False` 留在外层事务；`commit=True` 同事务提交，异常回滚；归档仍在 commit 后 best-effort。非 ok 不发事件且不改写已有 `analysis_hash`；active pending/inflight 同版本原地更新；`idx_article_outbox_active` 部分唯一索引生效；outbox 实测不含标题/正文。
- **outbox drain**：claim/reaper 在 `BEGIN IMMEDIATE` 短事务（`outbox.py:584-621`），网络请求不持锁；逐条 ack/retry/dead/superseded 条件带 lease_owner 防越权覆盖；accepted/duplicate/superseded → delivered；rejected 可重试 reason 退避、其余 dead；400/405/413/415/422 → dead；429 `Retry-After` 与退避取大并受 `backoff_max` 截断；attempts 达 `max_attempts` → dead；使用 `ProxyHandler({})` + 禁重定向；请求体仅发往 insight，不写库/不落日志；空 `INSIGHT_URL` 不 claim；dry-run 只读；文件锁防并发 drain。
- **changes/runs API**：路由 `/v1/articles/changes` 在 `/{article_id}` 前注册（`news_api/app.py:376-430`），鉴权沿用；seq 游标按 `seq > cursor` 升序、limit<=500、next_cursor 保持、has_more、overlap_events 重放；`updated_since` 按 `(updated_at, article_id)` keyset、overlap_seconds 下界回退、默认 status=ok、默认不含正文；`/v1/runs`、`/v1/runs/{run_id}` 只读、404、无正文/密钥；旧 `/v1/articles` 字段保留且新增字段可空（`news_api/models.py:105-110`）。
- **scheduler**：`scheduler_state` 持久化基线/失败/重试；多 missed slot 合并一次补跑并记 `missed_slots_json`；锁冲突写 `crawl_runs(skipped/locked)` 并设置 60s 重试；子进程失败指数退避+jitter、中断兜底；`--once` 不推进 `last_scheduled_for`、失败不写调度退避；`OUTBOX_DRAIN_ENABLED` 默认关闭，启用后默认关闭旧触发且支持 `--legacy-trigger` 覆盖；未提高默认调度频率/并发。
- **安全与隔离**：drain 发送 `X-API-Key`（实测已发送）、不跟随重定向、不走环境代理；outbox/ledger/runs/changes 不存/不返回正文与密钥；新增测试 31 个，覆盖迁移、outbox、drain、changes、runs、scheduler、source ledger、cmd_run/execute_crawl/execute_extract。

## 7. 剩余风险与已声明的未完成项

1. insight 侧 `POST /v1/ingest/articles` 与幂等阶段尚未落地/联调（报告 §5.1 已声明）；本审查仅对本地 mock 验证 crawler 侧 wire contract，不能宣称 WP3 端到端验收通过。
2. reconciliation / freshness 报表 / 历史回填 / outbox delivered/dead 清理不在本次实现中；dead 事件的运维恢复路径需在 insight 侧 reconcile 或 crawler 侧重发机制落地后闭环。
3. 契约 §9.4 的每源最大并发 lease 未实现；来源最小间隔默认 0 保持旧行为；业务阈值（调度频率、来源间隔、保留期、deadline）仍待业务批准。
4. `missed_slots_between` 在超过 500 个 slot 时只返回最近 500 个（`scheduler.py:86-118`）；DST 不存在/重复本地时刻未显式处理（默认 `Asia/Shanghai` 无 DST，风险低）。
5. `init_db` 对只读文件/卷不具备“schema 齐全则不写”的只读友好分支（`news_crawler.py:1346-1365`），且 API 启动 lifespan 会调用 `init_db`（`news_api/app.py:177-181`）；只读部署需先完成迁移或使用可写卷（既有部署约束，非本 WP 改动）。
6. 旧 `/v1/articles` 与 `/v1/articles/{id}` 的新增字段需要 v13 schema；若 API 连接未迁移的 v12 库，lifespan 的 `init_db` 会尝试迁移（需要写权限），否则查询会因新列/outbox 表缺失报错，发布时需按契约 §3.3 顺序先迁移。
7. 列表抓取失败日志/`articles.error` 的敏感文本（见 S7）为既有风险，建议纳入统一脱敏治理。

## 8. 复现命令汇总（本次实际执行）

```powershell
# 门禁
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
& E:\news\.venv\Scripts\python.exe -X utf8 -m compileall -q .
& E:\news\.venv\Scripts\python.exe -X utf8 -m unittest discover -s regression -t . -p "test_*.py"
& E:\news\.venv\Scripts\python.exe -X utf8 smoke_test.py
& E:\news\.venv\Scripts\python.exe -X utf8 api_smoke.py
& E:\news\.venv\Scripts\ruff.exe check .
& E:\news\.venv\Scripts\mypy.exe --no-incremental

# 独立复现（临时脚本，仅临时目录/临时 DB/127.0.0.1 mock）
& E:\news\.venv\Scripts\python.exe -X utf8 "$env:TEMP\wp3_review_repro.py"
& E:\news\.venv\Scripts\python.exe -X utf8 "$env:TEMP\wp3_review_repro2.py"
```

关键复现断言摘要：
- 迁移：`version=13`、新列/新表/新索引均 True、`legacy_hash_null=True`、`readonly_count=1`、`index_rebuilt_after_drop=True`。
- outbox：事件数 `[1,1,2,2,3,3,3]`、`commit_false_rollback=True`、`invalid_namespace_raises_and_rolls_back=True`、`dead_event_blocks_reemits_same_hash=True`、合成标题/正文不在 outbox（复核脚本 `wp3_review_repro2.py` 输出 `outbox_title_or_body_leak=false`）。
- changes：seq 游标 3 页 `[1..5]` 无重复、`seq_mode_hides_content=True`、`auth_statuses=[401,200]`、tie 分页 6 行唯一。
- drain：成功 2 条 delivered/重放 claimed=0、partial 1/1/1、429 退避 59.9996s 后第二次 dead（attempts=2）、timeout pending、空 URL claimed=0、dry-run due=1 无请求。
- 锁与脱敏：`api_crawl_calls_while_scheduler_lock_held=1`、`source_state_next_earliest_at_after_success=None`；`sanitize_error_summary('Authorization: Bearer <demo-token>')` 残留 `DEMO_TOKEN`，Cookie 原样保留。

## 9. 最终结论

**CHANGES REQUIRED**：核心 WP3 crawler 能力（schema v13/迁移、analysis hash、同事务 outbox、drain、changes/runs、scheduler misfire/账本）已完整落地且全部门禁与独立复现通过；但 M1（API/scheduler 锁共享，契约 §9.2/§11.2 #4）、M2（错误摘要脱敏，契约 §11.2 #7）与 M3（Compose 白名单/文档一致性）需在合并/交付前修复，S1–S7 建议同批修正或明确登记为业务/设计接受的剩余项。
