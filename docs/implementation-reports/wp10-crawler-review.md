# WP10 crawler 侧修复独立审查报告

- 共享任务：`task-19`（Timeline `tree=tree-3415291689184691`；tasks=`wp10,wp10-retention-privacy,wp10-report`）。
- 审查对象：`E:\news` 工作区（HEAD `ab3f4fdf0fb1e99514003b40282e8b18a31b8005`，branch `feat/site-adapters`）的 WP10 crawler 侧修复：422 校验脱敏、日志 URL/异常脱敏、管理接口错误收敛、`retention.py` 保留期 helper 及新增回归测试。
- 审查时点：2026-12-31 18:20–18:30（Asia/Shanghai）。行号与文件哈希为该时点快照；其他 WP 首先/并行修改工作区后须复核。
- 对照依据：`docs/superpowers/plans/2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP10）、`docs/implementation-reports/wp10-audit-plan.md` §3/§4.2/§9、`docs/implementation-reports/wp10-crawler-fix-report.md`。
- 只读边界：未修改任何代码/测试/配置/生产 DB；未打开 `.env`、`sources.local.json`、生产 DB，未使用真实密钥/用户信息；未 commit/push/reset/clean；未创建 subagent。唯一写入本报告；验证仅使用临时目录、临时 SQLite 与合成 canary（运行 unittest/compileall 更新了 `__pycache__` 运行期缓存，未改源码）。
- **最终判定：FAIL（CHANGES REQUIRED）**：1 项 Must-fix（日志脱敏遗漏，已用合成 canary 复现）；其余验收项通过，另有 5 项 Should-fix/加固建议与残余风险。修复 M1 并补对应回归后可转 PASS。

## 1. 结论摘要

| 类别 | 数量 | 要点 |
| --- | --- | --- |
| 门禁实测 | 全部通过 | 定向 20 tests OK；全量 `Ran 670 tests` / `OK (skipped=1)`；smoke、api_smoke、ruff、mypy、compileall 均 exit 0 |
| Must-fix | 1 | `_api_item_to_entry` 两条 WARNING 日志仍直接打印原始 `raw_url`（`news_crawler.py:3058-3063,3066-3071`），可泄漏 userinfo 与 query token；其余 28+19 处脱敏点与 422/保留期验收通过 |
| Should-fix | 5 | 前缀式密钥名未脱敏；URL/日志脱敏边界（相对 URL query、畸形 `?`/`#` 前 userinfo、误删尾随文本）；`--apply` 无内建备份与 WAL dry-run 侧车文件；失败清单 error 列未清洗；测试补充建议 |
| 核心实现 | 通过 | 422 白名单 `loc/type/msg` + 敏感字段名遮蔽 + `msg` 清洗；管理 500 受控消息；URL helper 保留 scheme/host/port/path 且 query/fragment/userinfo 脱敏；retention 默认 dry-run、显式 `--apply`、outbox 默认禁用且保护 pending/inflight、终态 runs 级联、trash 路径防护、未接入自动流程 |

## 2. 逐项验收表

| 验收项 | 结果 | 证据与说明 |
| --- | --- | --- |
| M1：422 `details` 仅 `loc/type/msg`，敏感字段名遮蔽，`msg` 清洗，canary 不回显 | 通过 | `news_api/app.py:176-208` 的 `_safe_validation_details()` 仅输出三项，`loc` 命中 `is_sensitive_field_name()` 替换为 `<redacted>`，`msg` 经 `sanitize_error_summary()`；`news_api/app.py:294-308` handler 使用该白名单。真实 `POST /v1/admin/sites` 与合成 `RequestValidationError`（`input/ctx/url/msg` 均带合成 canary）测试均通过；响应无 `input/ctx/url`、无密码/密钥字段名或 canary，状态码/`code`/`details` 数组结构保持 |
| HTTPException 与 `/v1/admin/sites` 500 收敛 | 通过 | `news_api/app.py:261-275` 对 `HTTPException.detail` 统一 `sanitize_log_text()` 后返回 `message`；`app.py:638-644,660-666,685-691,699-705` 四个管理路由 500 改为受控消息，底层异常仅经脱敏写 `LOG.warning`。测试覆盖 GET/POST/PUT/DELETE 四路由，响应不含 canary/磁盘路径/底层错误，日志保留 host/path 且 query 打码 |
| URL helper：userinfo、重复 query 参数、fragment、非 http scheme、相对/IPv6/畸形 URL | 通过（有边界加固建议） | `analysis_contract.py:223-280`：`urlsplit` 解析成功时 `netloc.rsplit('@',1)[-1]`、query 按 `&/;` 分段每个值/裸项打码、丢弃 fragment、保留 scheme/host/port/path；失败走 `_sanitize_url_fallback()`。独立探针验证标准 userinfo（含多 `@`/密码）、重复 `page`、空值/裸键、`??`、IPv6、相对路径、`ftp`/`javascript`/`data`/`file` scheme 均不泄 query 值/密码。畸形 `?` 或 `#` 先于 `@` 的输入、被保留的 path（如 `;jsessionid=`）见 Should S2 |
| 日志脱敏覆盖（28 处 news_crawler + 19 处 url_extract 及 scheduler/tasks/jobs/backfill） | **部分通过（Must M1）** | 已覆盖列表/分页、详情、接口详情、归档、项目申报、日期偏离、重复合并、站点异常、CLI `cmd_test`、浏览器回退/拒绝、SSL/EO_Bot/错误页、任务/作业错误落库等；但 `news_crawler.py:3058-3063,3066-3071` 两条 WARNING 仍输出原始 `raw_url`，已复现（见 §3） |
| 失败清单保留原始 URL 的合理/安全性 | 通过（附建议） | `backfill_raw_content.py:228-237,250-268` 控制台输出已用 `sanitize_url_for_log()`/`sanitize_log_text()`；`backfill_failed.txt` 保留原始 URL 用于 `--skip-file` 与 `articles.url` 精确匹配（既有测试依赖），作为 DB 同目录的本地运维文件属合理取舍；风险与 error 列原始异常见 Should S4 |
| retention 默认 dry-run、只读 URI、缺失库不创建 | 通过（附说明） | `retention.py:303-359` 默认 dry-run，仅 `--apply` 才删；`run_maintenance()` 先 `is_file()` 再 `_connect(read_only=not apply)`（`retention.py:41-50,261-268`），dry-run 用 `file:...?mode=ro` URI。探针验证：旧行/旧 archive_trash 保留；`mode=ro` 连接写操作报 `attempt to write a readonly database`；DB 文件内容哈希与行数不变；缺失 DB 返回 2 且不创建文件。WAL DB 的 dry-run 会生成 `-shm`/0 字节 `-wal` 侧车文件（SQLite WAL 只读访问机制），见 Should S3 |
| retention outbox 默认禁用、永不清 pending/inflight | 通过 | `retention.py:35-36,124-188`：两个窗口默认 0；仅 `delivered/superseded` 与显式 `dead` 窗口；`WHERE status IN ('delivered','superseded')` / `status='dead'`，不含 pending/inflight。测试验证默认 apply 不清 outbox、显式窗口仅删目标状态、老 pending/inflight 保留；与 `outbox.py` 实际状态集合一致 |
| retention runs 级联与 archive_trash 规则 | 通过 | `retention.py:38,75-121` 仅删 `status IN (succeeded/failed/partial/skipped/aborted)` 且 `started_at < cutoff`，同事务内先删 `crawl_run_sources` 再删 `crawl_runs`，异常 rollback；不删 running。`retention.py:191-247` 仅处理 `archive_trash/{YYYYMMDD}`（与 `article_archive.py:456` 写入目录一致），UTC 日期比较，跳过 symlink/非日期目录，`rmtree` 前 `resolve()` + `is_relative_to(root)` 防越界 |
| retention 是否误接自动流程 | 通过 | 全仓检索 `retention` 仅命中 `retention.py`、其测试、`pyproject.toml` mypy 文件列表与修复报告；未被 `news_crawler.py`/`scheduler.py`/`news_api`/`docker/entrypoint.sh` 导入或调度，不改变现有生产行为 |
| 测试质量（断言弱化/真实 canary/重放） | 通过（有补测建议） | 新增测试中 canary 均为合成标识；断言同时检查「敏感值不出现」和「可排障 host/path/type/loc 保留」，未见断言弱化；既有 6 项 WP10 安全测试仍保留并通过；已跟踪（tracked）测试文件无修改（`git status` 仅新增 untracked 测试）。测试未覆盖 M1 的 API `raw_url` 日志路径与部分 helper 边界，见 Should S5 |
| 既有错误 envelope / WP2 outbox 回归兼容 | 通过 | 422 仍返回 `{error:{code:'validation_error',status:422,message,details[]}}`；`HTTPException` 仍为 `code:'http_error'` + 字符串 `message`；全量 670 项通过，含 WP2 outbox 413/dead replay/scheduler gate/WP3 changes/scheduler ledger 等 |
| 全量门禁 | 通过 | 见 §5 实际命令与结果 |

## 3. Must-fix

### M1. `_api_item_to_entry` 两条 WARNING 日志仍打印原始 `raw_url`（可泄漏 userinfo / query token）

- 位置：`news_crawler.py:3058-3063`（链接无法解析分支，`paths=ValueError`）与 `news_crawler.py:3066-3071`（链接非 http(s) 分支）；两处 format 参数均为 `raw_url`，未经过 `analysis_contract.sanitize_url_for_log()`。这两行在 HEAD `ab3f4fd` 已存在，本次日志脱敏 sweep（修复报告声称覆盖接口详情请求/失败等日志）未覆盖到它们。
- 复现（只读、仅合成值，临时进程内调用 `_api_settings()` + `_api_item_to_entry()` 并开启 logging）：
  - 输入接口条目链接 `ftp://user:<synthetic-pass>@host/x?token=<synthetic-token>` → WARNING 输出完整包含 `<synthetic-pass>`、`<synthetic-token>` 与 userinfo 的原始 URL；
  - 输入畸形链接 `https://[bad/p?token=<synthetic-token>` → WARNING 输出完整原始 URL（含 query token）。
- 影响：`_api_item_to_entry` 处理来自站点接口的不可信条目；当接口返回非 http(s) 或畸形链接且带凭据/一次性 token/用户标识查询参数时，原始 URL 进入 WARNING 日志（并同时打印了 `title`）。与 WP10「日志中不泄漏 query/token/userinfo」目标及修复报告 §2.2/§4 的覆盖声明不一致；属于本次审计 P3 同类问题的遗漏点。
- 建议：两处 `LOG.warning` 的 URL 参数改为 `analysis_contract.sanitize_url_for_log(raw_url)`（必要时对 `title` 截断或省略，避免把文章标题写入运行日志）；保留 `source.get('name')` 与字段名用于排障。补充回归测试：构造 API 条目经 `_api_item_to_entry()` 触发两个分支，断言合成 userinfo/token canary 不出现在 `assertLogs('news_crawler', level='WARNING')` 输出中，且 host/path（或脱敏后的 URL）仍可定位。
- 验收：上述两条日志不再出现原始 userinfo/query 值；旧/新增测试通过。修复量约 2 行 + 1 条测试。

## 4. Should-fix / 加固建议

### S1. 前缀式密钥名/请求头名未被脱敏正则覆盖

- 位置：`analysis_contract.py:189-200`（`_HEADER_SECRET_RE` 仅列 `authorization|proxy-authorization|set-cookie|cookie|x-api-key`；`_SECRET_RE` 的 `_KEY_NAME` 带前后边界，负向前瞻/后顾 `(?<![A-Za-z0-9_-])`）。
- 实测（合成值）：`X-Auth-Token: <canary>`、`X-CSRF-Token: <canary>`、`client_secret=<canary>`、`{"client_secret": "<canary>"}`、`db_password=<canary>`、`oauth_token=<canary>`、`my-secret: <canary>` 经 `sanitize_log_text()` 与 `sanitize_error_summary()` 后均原样保留；`access_token`/`refresh_token`/`token`/`password`/`X-API-Key` 正常脱敏。
- 影响：当前仓库 validator 未在 `msg` 中回显这些值，crawler 运行日志也未直接打印这些头，因此不是当前主路径泄漏；但两个 helper 的契约是通用日志/错误文本脱敏，且本次新增的 `sanitize_log_text` 已用于异常文本、`HTTPException.detail` 与 422 `msg`，后续调用或上游异常文本出现此类名称会漏过。属于既有 `sanitize_error_summary` 弱点的延续。
- 建议：对密钥名改为「后缀/前缀容忍」匹配（如 `[A-Za-z0-9_.-]*(?:token|secret|password|passwd|api[_-]?key|access[_-]?key)[\"']?\s*[=:]\s*`，并扩充常见头名 `x-auth-token`/`x-csrf-token` 等），注意避免误伤普通词；补表驱动测试。

### S2. URL/日志脱敏边界与误删观察

- 位置：`analysis_contract.py:188-202,238-297,315-328`。
- 实测（合成值）：
  - 相对 URL 在 `sanitize_log_text()` 中不按 URL 处理：`/rel/path?id=<canary> 抓取失败` 原样保留（`_LOG_URL_RE` 只匹配 `https?://`；`sanitize_error_summary` 的 `_URL_RE` 同样只匹配绝对 http(s) URL）。虽然显式 URL 日志都先走 `sanitize_url_for_log()`，但异常文本/422 自定义 `msg` 若嵌入相对 URL，查询值可能保留；建议对相对 http 路径的 `?` 查询段也套用 `_redact_query_string` 或至少在文档中限定。
  - 畸形 URL 的伪 userinfo：`https://user:<synthetic-pass>?@host/path` 与 `https://user:<synthetic-pass>#@host/path?token=x` 经 `sanitize_url_for_log()` 后仍保留 `user:<synthetic-pass>`（`?`/`#` 先结束 authority，`urlsplit` 不再把其视为 userinfo）。标准带 `userinfo@host` 的 http(s) URL 处理正确（userinfo 被移除）；如日志可能包含攻击者构造的字符串，建议在 `://` 后先按首个 `/`、`?`、`#` 前若含 `@` 再做一次基于字符串的 userinfo 剥离，或至少对此类畸形串采用更保守的输出。
  - 路径按需求保留用于排障，因此矩阵参数/路径 token 仍可见（探针 `https://host/a;jsessionid=<canary>` 保留 path 中 session id；`%40` 编码的 userinfo 也不被识别）。这是「保留 host/path」的已知取舍；建议在文档明确，并考虑对 `;jsessionid=` 等已知会话参数或长高熵路径段做额外遮蔽。
  - 误删正常信息：`_HEADER_SECRET_RE` 的 `[^\n]*` 会把同一行 `Authorization:`/`Cookie:` 之后的所有内容（含后续 host/path/status）一并替换为 `Authorization=[redacted]`；`_LOG_URL_RE` 会把紧跟 URL 且无空格的中文标点及其后文本吞入 URL 并打码（探针 `https://host/a?token=<canary>，失败` → 只剩 `https://host/a?token=[redacted]`，丢失「，失败」）。安全性优先的取舍可接受，但若日志依赖同行的后续诊断信息，建议将 headers 单独成行/限定分隔符，或接受此行为并写入说明。

### S3. `retention.py --apply` 缺少内建备份/确认门槛；WAL dry-run 会创建侧车文件

- 位置：`retention.py:107-120,171-187,234-243,303-359`；`_connect()` `retention.py:41-50`。
- 现状：删除按表使用 `BEGIN IMMEDIATE` + `DELETE`/`commit`，异常 `rollback`；`archive_trash` 的 `rmtree` 无法回滚，失败仅计入 `failed`。脚本没有在 `--apply` 前创建 SQLite backup API 快照，也没有交互确认或「先打印计划再执行」的强制步骤；对 `crawl_runs`、`article_outbox`、`archive_trash` 分属不同事务，不是跨存储原子操作。按交接计划全局规则，生产破坏性操作需先做 SQLite backup API 备份并取得授权；`--apply` 一旦运行，archive_trash 删除不可恢复。
- 建议：在 `--apply` 前用 SQLite `backup()` 生成带时间戳副本（可选 `--backup-to`，或至少校验/提示 `--backup-created`），并在文档/报告明确生产执行顺序：dry-run → 备份 → 授权 → apply；若暂不内建，应把外部备份列为强制前置并在 `--help` 中说明。
- dry-run 只读实测补充：对 WAL 库（`journal_mode=wal`）执行 `run_maintenance(apply=False)` 时，DB 文件哈希/大小/行数未变，但 SQLite 只读连接为建立共享内存索引在库目录创建了 `news.db-shm`（32768 字节）和空的 `news.db-wal`（0 字节）。这不是业务写入、不会改数据，但意味着严格只读目录下 dry-run 可能无法打开（SQLite WAL 只读要求 `-shm` 可写或已存在）；`mode=ro` 连接写操作被拒绝。建议在文档说明该行为；不要对可能有并发写者的生产库使用 `immutable=1` 绕过。

### S4. `backfill_raw_content.py` 失败清单的 error 列未脱敏；原始 URL 保留需配权限/保留策略

- 位置：`backfill_raw_content.py:225-231`（`failures.append((source, url, str(exc)))`）、`401-407`（写清单）。
- 现状：控制台已打印脱敏 URL 与 `sanitize_log_text(exc)`，但落盘的 `backfill_failed.txt` 第三列仍是原始 `str(exc)`；异常若来自意外库/上游并夹带 URL 查询值或凭据，会绕过控制台脱敏进入本地文件。第一/二列保留原始 `(source, url)` 是为 `--skip-file` 与 DB 精确匹配，修复报告已说明；风险来自文件权限/保留期与 URL 本身含 token。
- 建议：清单 error 列在写入前调用 `sanitize_log_text()`（保持 `load_skip_list()` 只读前两列即可兼容）；明确该文件与 DB 同权限保护、按保留期清理，或提供脱敏失败清单选项（代价是 `--skip-file` 仅能按 `(source, host/path)` 匹配时需谨慎）。

### S5. 建议补充的回归测试

- 覆盖 M1：`_api_item_to_entry()` 非 http / urllib.parse 抛 `ValueError` 两条日志，断言合成 canary 不出现在 `assertLogs('news_crawler', 'WARNING')`。
- 覆盖 S1/S2：`sanitize_log_text`/`sanitize_error_summary` 的表驱动用例（`X-Auth-Token`、`client_secret`、JSON、相对 URL query、畸形 `?`/`#` userinfo、header 后同行文本）；`sanitize_url_for_log` 的路径保留/畸形输入断言。
- 覆盖 retention：dry-run 前后 DB 文件哈希/大小不变（或断言 `mode=ro` 连接拒绝写）；WAL 侧车行为若保留需在文档/测试中固定预期；显式 `--apply` 默认 outbox 不变；`--apply` 备份路径（若实现）。
- 既有测试质量总体良好：合成 canary、真实 HTTP 422、合成 handler、四管理路由、keep-host/path 断言均在；未发现断言弱化或复放真实 canary。

## 5. 实际测试命令与结果

所有命令运行前清除大小写代理变量（`HTTP_PROXY/HTTPS_PROXY/NO_PROXY/ALL_PROXY` 及小写、`NODE_USE_ENV_PROXY`），使用 `E:\news\.venv\Scripts\python.exe`，`PYTHONUTF8=1`，工作目录 `E:\news`。

| 门禁 | 实际执行命令 | 真实结果 |
| --- | --- | --- |
| 定向 WP10 | `python -X utf8 -m unittest regression.test_wp10_security regression.test_wp10_retention -v` | `Ran 20 tests in 1.170s` / `OK`，exit 0（安全 15 + 保留 5） |
| 全量回归 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 670 tests in 46.001s` / `OK (skipped=1)`，exit 0（总耗时 47.36s） |
| smoke | `python -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| api_smoke | `python -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0（输出中的 traceback 为测试主动注入异常用例，最终通过） |
| ruff | `python -X utf8 -m ruff check .` | `All checks passed!`，exit 0 |
| mypy | `python -X utf8 -m mypy --no-incremental` | `Success: no issues found in 88 source files`，exit 0 |
| compileall | `python -X utf8 -m compileall -q news_crawler.py url_extract.py analysis_contract.py scheduler.py retention.py outbox.py backfill_raw_content.py backfill_body_html.py backfill_archives.py news_api gne regression` | exit 0 |

独立只读探针（进程内/临时目录，无仓库文件写入，合成 canary）：

- URL 脱敏探针：标准 userinfo（含多 `@`/密码）、重复 query（`page=2&page=3`）、空值/裸键、fragment、相对路径、IPv6、`ftp/javascript/data/file` scheme 均处理通过；暴露的边界问题见 S2。
- API 条目日志探针（§3 M1）：`_api_item_to_entry()` 两条分支输出 `ftp://user:<synthetic-pass>@host/x?token=<synthetic-token>` 与 `https://[bad/p?token=<synthetic-token>` 原始串 → **不通过**。
- retention 探针：初始化临时 WAL 库 + 旧 runs/outbox/archive_trash → dry-run 后 DB 哈希不变、行数不变、旧 trash 目录保留、`mode=ro` 写操作抛 `OperationalError: attempt to write a readonly database`；同时观察到新建 `news.db-shm`/`news.db-wal` 侧车（见 S3）。

## 6. 未验证 / 残余风险 / 待授权

1. **未执行生产 retention**：未对生产库运行 dry-run 或 `--apply`（按约束）；`crawl_runs=180d`、`archive_trash=90d` 为默认演练值，`article_outbox` 两窗口默认 0；启用 outbox 清理前须与 insight 消费水位/幂等窗口对齐并经负责人/法务批准。`retention.py` 不处理 `articles`、配置备份目录（`backups/sources_local_*.json`）或 `archive` 孤儿文件（既有已知边界）。
2. **备份/授权**：`--apply` 前无内建备份；生产使用必须遵守「dry-run → SQLite backup API 备份 → 授权 → apply」，并记录执行前后计数/时间点；archive_trash 删除不保留回收副本。
3. **日志残余**：`LOG.exception(...)` 仍会输出未经过格式参数脱敏的 traceback（含第三方库/异常自身拼接的 URL/文本）；`scheduler.py:184` 仍打印 insight 响应体前 500 字节（当前仅 analyze 作业响应，风险低）；`backfill_raw_content.py` 失败清单 error 列与原始 URL 需按 S4 处理。路径保留策略下，路径内嵌 token/session 不在 URL query 打码范围（按需求保留 path 的取舍）。
4. **未做真实外网/安全验证**：未做真实外网抓取、DNS rebinding/重定向链、Playwright 浏览器、真实 LLM/embedding、真实生产数据库或容器运行；未做依赖 CVE/SBOM 扫描（属其他 WP/待授权）。
5. **并行改动**：审查时点工作区 HEAD `ab3f4fdf0fb1e99514003b40282e8b18a31b8005`（`feat/site-adapters`），工作区有 17 个已修改 tracked 文件及多项 untracked 测试/模块（含其他 WP）；行号/哈希为 18:20–18:30 快照，合并前需按最新工作区复核。审查期间未修改这些文件。
6. **测试环境**：Windows + `E:\news\.venv`，未覆盖项目 CI 的多 Python 版本（3.10–3.14）矩阵；`compileall`/unittest 会产生 `__pycache__` 运行期缓存。

## 7. 审查证据索引（快照 SHA-256 前 16 位）

| 文件 | SHA-256 前缀 |
| --- | --- |
| `news_api/app.py` | `63098BA522F87A75` |
| `analysis_contract.py` | `A2283B73008D8F61` |
| `news_crawler.py` | `AE9FB172BE17E24A` |
| `url_extract.py` | `8B0A05E832D5110D` |
| `scheduler.py` | `5FD9509EAD05F59F` |
| `news_api/tasks.py` | `29DBDF30E1DB638E` |
| `news_api/jobs.py` | `F24DC4AB5C357854` |
| `backfill_raw_content.py` | `7FA917B6144D4984` |
| `backfill_body_html.py` | `5F0085EA4255308B` |
| `backfill_archives.py` | `352138594C838E57` |
| `retention.py` | `307EF0AB58A3F7F9` |
| `regression/test_wp10_security.py` | `B9BA0EA0171FF10E` |
| `regression/test_wp10_retention.py` | `E8276953639D939F` |

参考报告：`docs/implementation-reports/wp10-crawler-fix-report.md`、`docs/implementation-reports/wp10-audit-plan.md`。

---

## 8. R2 复审结论（2026-12-31 18:40–18:50 Asia/Shanghai）

- 复审对象：实现方对 R1 报告 M1、S1–S5 的修复（`wp10-crawler-fix-report.md` §5「R2」），以及当前工作区源码/测试。HEAD 仍为 `ab3f4fdf0fb1e99514003b40282e8b18a31b8005`（branch `feat/site-adapters`）；R2 快照哈希见 §8.6。§1–§7 为 R1 当时快照的审查记录，不追溯改写。
- 复审边界：独立只读复跑 + 临时目录/临时 SQLite 合成 canary 探针；未修改任何代码/测试/配置/生产 DB，未 commit/push/reset/clean，未创建 subagent；唯一写入仍是本报告。
- **R2 最终判定：FAIL（仍有 2 项 Must-fix，另有 3 项 Should-fix/残余）**。R1 的 Must（API 条目原始 URL 日志）已修复；S1/S2/S4/S5 的主体验收通过；但 S1 的「候选键 + 回调」改写引入**嵌套/复合赋值敏感值漏脱敏回归**（R2-M1），S3 的 `--backup-to` 未避开 DB 侧车/`archive_trash`，备份可被静默删除而删除照常成功（R2-M2）。

### 8.1 R2 逐项复核表

| 项 | 结果 | 证据与实测 |
| --- | --- | --- |
| R1-M1：`_api_item_to_entry` 两条 WARNING 脱敏 + 回归 | **通过** | `news_crawler.py:3058-3063,3066-3071` 两处均改用 `analysis_contract.sanitize_url_for_log(raw_url)`，`title` 截止 100 字符；独立探针（非 http(s) 与畸形 IPv6 两条分支）输出仅含脱敏 URL（`ftp://files.example/x?token=…`、`[bad/p?token=…`），合成 userinfo/query canary 均不出现；新增 `regression/test_wp10_security.py:358-410` 两项覆盖，通过 |
| R2-S1：敏感字段分段/后缀匹配，不误伤普通词，8 类样本 | **部分通过（Must R2-M1）** | `analysis_contract.py:230-280` 的 `is_sensitive_field_name()` 对 `X-Auth-Token`、`X-CSRF-Token`、`client_secret`、`db_password`、`oauth_token`、`my-secret`、`clientSecret`、`apiKey`、`MY_APIKEY`、`accesskey` 均判敏感；`monkey`、`secretary`、`tokenizer`、`author`、`client`、`event_id`、`url`、`hash_version` 等均不误伤；独立探针 8 类独立样本在两 helper 中均无 canary，普通词文本原样保留。但嵌套/复合赋值漏脱敏，见 §8.2 M1（R2-M1） |
| R2-S2：相对 URL / 畸形 userinfo / `;jsessionid` / 中文标点 / 认证头保留诊断字段 | **部分通过（Should R2-S1/S2）** | `analysis_contract.py:188-228,292-307,331-365`：`/rel/path?...`、`//host/path?...`、`./api/path?...` 的 query 在 log/error 中均打码；`https://user:…?@host/path` 与 `#@host/path?…` 两种畸形 userinfo 均去掉；`;jsessionid`、`;JSESSIONID`、`;sid`、`;token` 等打码而 `;foo=bar` 保留；中文 `，。；` 等标点不再被吞（`?token=… ，失败` 保留后续文字）；`Authorization`、`X-Auth-Token` 等头部保留同行 `status=500`/`host=`/`url=`/`path=` 等诊断字段。发现无路径 URL 的 `@` 查询/片段被误当 userinfo 截断（Should R2-S1）及无前导 `/` 相对引用仍漏 query（Should R2-S2），见 §8.3 |
| R2-S3：retention `--apply` 确认/备份/校验/失败不删除；dry-run 说明 | **部分通过（Must R2-M2）** | `retention.py:301-353`：`apply=True` 无 `confirm` 抛 `ValueError` 且未创建备份/未改任何行；CLI `--apply` 无 `--yes` 返回 2（stderr 含 `--yes`）。`confirm=True` 时先经 `_create_backup()`（SQLite backup API + `PRAGMA quick_check`）生成备份：探针验证备份含删除前全量行（`crawl_runs`/`article_outbox`）且 `quick_check=ok`，主库随后只删目标行；目标已存在 → `FileExistsError` 且不改数据；目标等于主 DB → `ValueError`；备份目标为目录导致失败时，主库哈希/行数/trash 均不变（删除前中止）。dry-run 主 DB SHA-256 不变、`mode=ro` 写操作被拒绝，WAL 侧车行为已在模块 docstring/CLI epilog 说明（`retention.py:16-25,371-375`）；测试 `regression/test_wp10_retention.py:103-191,253-317` 覆盖。**但自定义 `--backup-to` 与 DB 侧车/`archive_trash` 重叠时备份会静默消失**，见 §8.2 M2 |
| R2-S4：失败清单 error 列脱敏、URL 列保留 | **通过** | `backfill_raw_content.py:231-233,120-138`：异常先 `sanitize_log_text(exc)` 入内存 failures 与打印，`write_failed_list()` 再经 `_clean_error()`（脱敏 + 压单行）写 TSV；URL 列保留原始值以兼容 `--skip-file`，docstring 已说明该文件与 DB 同级权限保护。`regression/test_wp10_security.py:541-598` 覆盖控制台/内存/落盘三处错误列无合成 token/Bearer canary、URL 列与原始 URL 相等，通过 |
| R2-S5 / 测试质量与门禁 | **通过（补测建议见 §8.3）** | 定向 `security+retention` 30 tests OK（1.013s）；全量 `Ran 680 tests in 44.680s` / `OK (skipped=1)`；smoke `SMOKE TEST PASSED`；api_smoke `API SMOKE TEST PASSED`；ruff `All checks passed!`；mypy `Success: no issues found in 88 source files`；compileall exit 0（全部清代理，`E:\news\.venv`，命令见 §8.5）。既有断言未被削弱，原 15+5 项仍全部保留/增强；新增 10 项安全测试（`ApiItemEntryLogRedactionTest` 2、`SecretNameAndUrlBoundaryTest` 7、`BackfillFailureListRedactionTest` 1）；canary 均为合成值 |

### 8.2 Must-fix（R2）

#### M1（R2，S1 回归）：`_SECRET_RE` 回调「整段返回」导致嵌套/复合赋值中的敏感值不再脱敏
- 位置：`analysis_contract.py:224-228`（`_SECRET_RE` 改为匹配任意候选键，再由 `_redact_secret_match` 判断是否敏感）与 `analysis_contract.py:310-313`（非敏感键时 `return match.group(0)`）。
- 实测（合成 canary，`sanitize_log_text` 与 `sanitize_error_summary` 结果相同；用 R1 旧正则在同进程对照）：
  - 外层非敏感键的值里再出现敏感赋值（如 `note=` 后接 `token=`，或双引号包裹的同类串）：R1 旧正则能脱敏，R2 输出原样保留 canary；
  - JSON 嵌套对象（外层 `data`/`request`，内层 `password`/`db_password`/`token`）：R1 旧正则能脱敏内层，R2 输出保留内层 canary；
  - 多重赋值链（`outer=inner=client_secret=…`）同样保留 canary；R2 对顶层 `client_secret` 等前缀键虽已覆盖，但嵌套时因外层匹配被消费而失效。
- 根因：新正则先把「任意键=值」整体匹配掉，再由回调判断键名；非敏感键命中后返回原串但**匹配区间已消费**，正则不会进入其 value 内部再匹配敏感键。
- 影响：`sanitize_log_text` 现用于日志、`HTTPException.detail`、422 `msg` 与 backfill 失败 error；`sanitize_error_summary` 用于 `crawl_runs`/`crawl_run_sources` 错误摘要、作业错误与 outbox summary。只要异常/上游响应体以嵌套 JSON 或复合 `key=value` 形式携带敏感字段（常见于 API 错误体、配置/参数 dump），敏感值会重新进入日志/API 错误/账本，属于隐私控制回归。
- 建议：不要用「匹配任意键后在回调跳过」的写法；让正则直接只匹配敏感键（可用分段/后缀 alternation 加边界，继续保留 `monkey`/`secretary`/`tokenizer` 负例），或在非敏感匹配的回调里对其 value 段继续做敏感键替换且不吞掉内层匹配。补充表驱动测试：外层非敏感键包裹内层敏感键、双引号值内嵌、嵌套 JSON（含空格/紧凑两种）、多重赋值、URL 内层等，断言两种 helper 均不出现合成 canary。
- 验收：上述 R2 回归样例在 log/error 两 helper 中均无 canary，且 §8.1 中 S1 正/负字段名与普通词用例继续通过。

#### M2（R2，S3 安全边界）：`--backup-to` 未避开 DB 侧车/`archive_trash`，备份可静默消失而删除照常成功
- 位置：`retention.py:91-123` `_create_backup()` 仅拒绝「与主 DB 同路径」与「目标已存在」；`retention.py:301-353` `run_maintenance()` 在备份返回后打开主库并执行删除；`retention.py:388-392` CLI 允许任意 `--backup-to`。
- 实测（临时 WAL 库，1 条旧终态 `crawl_runs` + `crawl_run_sources`，初始无 `-wal/-shm`；清代理运行 CLI）：
  - `--apply --yes --backup-to <db>-wal`：命令 **exit 0**，JSON 报告 `backup` 为 `news.db-wal` 且 `applied=true`、`crawl_runs.runs=1`；但 `_connect()` 打开主库后 SQLite 消费/重置同路径 WAL 侧车，命令结束后该备份文件**不存在**，主库 `crawl_runs` 已从 1 条删到 0 条，目录只剩 `news.db` 与 `archive_trash`。
  - `--backup-to <db目录>/archive_trash/20200101/backup.db`：备份先创建，随后 `prune_archive_trash` 按默认 90 天规则删除 `20200101/`（连同刚创建的备份），报告仍返回该 `backup` 路径，实际文件已不存在。
  - 对照：不指定 `--backup-to` 的默认路径、已存在目标、与主 DB 同路径均正常拒绝/保护，备份可用。
- 影响：违背 S3「apply 前强制备份、备份失败/不可用不删除」的安全承诺；在自定义备份路径与 SQLite 侧车同名或位于将被清理的 `archive_trash` 目录时，可以在**没有可恢复备份**的情况下成功删除生产数据（exit 0 且无告警）。`backfill_raw_content.py` 已对 DB/WAL/SHM 路径做过防呆，retention 应保持一致。
- 建议：`_create_backup()` 拒绝目标是主 DB 或其 SQLite 侧车（`-wal`/`-shm`/`-journal`），拒绝位于 `article_archive.trash_root_for_db(db_path)` 内；在 DB 删除开始前（以及全部删除结束后）复核备份文件存在且 `quick_check=ok`，不满足则中止并返回非 0；补上述两条路径的回归测试，并在 `--backup-to` help 中说明禁止位置。
- 验收：两类危险目标在打开主库/删除之前被明确拒绝（或清理后备份仍完好），主库行数不变、退出码非 0；默认与正常自定义备份路径行为不变。

### 8.3 Should-fix（R2）

#### S1（R2-S2 回归）：`_strip_authority_userinfo()` 对「无路径且 query/fragment 含 `@`」的有效 URL 误改 host
- 位置：`analysis_contract.py:354-365`：只按 `rest.find("/")` 切分 authority；当 URL 无 `/`（如根路径带 query/fragment）且 query/fragment 中含 `@` 时，把 `@` 之后的内容当成 host 保留。
- 实测（合成值）：`https://example.com?email=<合成邮箱>` 输出 host 变成邮箱域名（`https://other.com`）；`https://example.com?email=user@example.com/profile` 输出 `https://example.com/profile`（query 丢失且 path 被改写）；`https://example.com#@frag.example/x` 输出 `https://frag.example/x`。标准带路径的 `https://example.com/path?email=...` 正常。
- 影响：不泄漏 secret（query 被丢/清空），但会**伪造 host 并丢失 query 诊断值**，违反「保留 host/path 可排障」；属于 S2 修复引入的有效 URL 回归。
- 建议：authority 终点取 `/`、`?`、`#` 三者最早出现位置，只对 authority 子串执行 `@` 剥离；补「无路径 + query/fragment 含 `@`」有效 URL 用例（含 host 保留、query 打码）。

#### S2（R2-S2 残余）：无前导 `/` 的相对引用仍漏 query；ASCII 标点边界仍偏宽
- 位置：`analysis_contract.py:189-192` `_REL_URL_QUERY_RE`（仅匹配以 `/` 或 `//` 开头，且前一位不能是字母数字/`:`/`/`）；`analysis_contract.py:188` `_URL_RE` 仅排除中文标点与引号/尖括号，未排除 ASCII `,` 等。
- 实测：`GET api/path?id=<合成值> 抓取失败` 经 `sanitize_log_text`/`sanitize_error_summary` 后 `id` 值原样保留（非敏感键不会被 `_SECRET_RE` 兜底；`token=` 等敏感键仍会脱敏）；`https://host/a?token=<合成值>,失败`（ASCII 逗号且无空格）仍吞掉 `,失败`；中文 `，失败` 已正确保留。
- 建议：如要覆盖通用相对引用，可将相对 URL 识别扩展到 `scheme-less` 的 `[A-Za-z0-9._~-]+/…?...` 或至少在文档明确仅覆盖 `/`、`//` 形式；ASCII 逗号/分号是否纳入边界按日志格式决定并补测试。

#### S3（测试与运维残余）
- 补测：嵌套/复合 secret 回归（M1）、无路径 `@` URL（S1）、backup 目标为 `-wal/-shm/-journal` 或 `archive_trash` 内（M2）、无前导 `/` 相对引用（S2）。
- `_create_backup()` 成功但后续删除抛错时，CLI 只输出 `{error: ...}` 而不回报已创建的备份路径；备份默认文件名含 UTC 毫秒时间戳，运维需自行发现 `.retention-*.bak`。建议出错消息/日志附带 backup 路径（若有）。`archive_trash` 删除与 DB 删除分属不同存储/事务，非跨存储原子（实现报告 R2 §5.7 已说明）。
- `Cookie`/`Set-Cookie` 仍整行脱敏（防多 cookie 对泄漏；建议 header 独立成行，已在 R2 报告说明）；`LOG.exception` traceback、`scheduler.py:184` 响应体日志、路径内普通高熵 token 保留等 R1 残余不变。`is_sensitive_field_name('pass_word')` 为 False（旧实现同样 False，非本次回归；可按需把组合分段纳入）。

### 8.4 R2 明确通过项（摘要）
- R1-M1 日志脱敏与两条回归测试：通过（探针 + 定向测试）。
- S1 顶层前缀/后缀字段名识别与普通词不误伤：通过（`X-Auth-Token`、`X-CSRF-Token`、`client_secret`、`db_password`、`oauth_token`、`my-secret`、`clientSecret`、`apiKey`、`MY_APIKEY` 等 8 类样本均脱敏；`monkey`、`secretary`、`tokenizer`、`author`、`client` 等均不误伤）；嵌套/复合场景问题见 M1。
- S2 已覆盖的标准场景：相对 URL `/rel/path?...`、protocol-relative `//host/...?...`、`./api/path?...`；两种畸形 userinfo（`?@`/`#@`）；`;jsessionid`/`;JSESSIONID`/`;sid`/`;token` 且保留 `;foo=bar`；中文标点；认证头保留同行 `status`/`host`/`path`/`url` 等；`Cookie` 整行脱敏按说明保留。
- S3：`confirm`/`--yes` 门槛、SQLite backup API + `quick_check`、默认备份路径与权限尝试、拒绝覆盖/拒绝主 DB 路径、备份失败前不删除、dry-run 主 DB 哈希不变且 `mode=ro` 拒绝写、WAL 侧车文档化、未接入自动流程 —— 均通过；危险自定义备份路径例外见 M2。
- S4：失败清单 error 列控制台/内存/落盘均脱敏，URL 列保留原始值供 `--skip-file`，通过。
- S5：新增/增强测试与全部门禁通过（见 §8.5）。

### 8.5 R2 实际测试命令与结果

所有命令前清空大小写代理变量（`HTTP_PROXY/HTTPS_PROXY/NO_PROXY/ALL_PROXY` 及小写、`NODE_USE_ENV_PROXY`），`PYTHONUTF8=1`，`E:\news\.venv\Scripts\python.exe`，工作目录 `E:\news`：

| 门禁 | 命令 | 实际结果 |
| --- | --- | --- |
| 定向 WP10 | `python -X utf8 -m unittest regression.test_wp10_security regression.test_wp10_retention -v` | `Ran 30 tests in 1.013s` / `OK`，exit 0（安全 25 + 保留 5） |
| 全量回归 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 680 tests in 44.680s` / `OK (skipped=1)`，exit 0（总耗时 45.89s） |
| smoke | `python -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| api_smoke | `python -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| ruff | `python -X utf8 -m ruff check .` | `All checks passed!`，exit 0 |
| mypy | `python -X utf8 -m mypy --no-incremental` | `Success: no issues found in 88 source files`，exit 0 |
| compileall | `python -X utf8 -m compileall -q news_crawler.py url_extract.py analysis_contract.py scheduler.py retention.py outbox.py backfill_raw_content.py backfill_body_html.py backfill_archives.py news_api gne regression` | exit 0 |

独立探针（临时目录/进程内，无仓库文件写入，合成 canary）：
- M1 探针：两条 API 条目告警输出 `ftp://files.example/x?token=…` 与 `[bad/p?token=…`（均无 canary，URL 脱敏）→ 通过。
- S1 探针：顶层前缀/JSON/普通词样例全部符合预期；嵌套/复合赋值样例在 log/error 两 helper 均保留 canary（与 R1 旧正则对照确认回归）→ 不通过（M1）。
- S2 探针：`/rel`、`//host`、`./api`、`;jsessionid`、中文标点、认证头保留字段均通过；无路径 query 含 `@` 的 host 被改写、`api/path?id=…` 与 ASCII 逗号边界不通过（Should S1/S2）。
- S3 探针：无 confirm → `ValueError` 且无备份/无改动；CLI 无 `--yes` → exit 2；confirm+备份 → 备份含删除前行且 `quick_check=ok`、主库仅删目标行；目标已存在/等于 DB → 拒绝；目录目标失败 → 主库哈希/行数/trash 不变；WAL 侧车 behavior 与 docstring 一致；`-wal`/`archive_trash` 内 backup 路径 → 备份消失而 CLI exit 0、数据已删（M2，不通过）。

### 8.6 R2 快照（SHA-256 前 16 位）

| 文件 | R2 SHA-256 前缀 |
| --- | --- |
| `analysis_contract.py` | `36C18F3B82B5C60C` |
| `retention.py` | `5C77FE88CC9B3F59` |
| `news_crawler.py` | `8FD49424066DBA09` |
| `backfill_raw_content.py` | `4D2D7A5CA5B430D5` |
| `regression/test_wp10_security.py` | `C23A37A3EB192C43` |
| `regression/test_wp10_retention.py` | `041E262737FEA7E5` |
| `docs/implementation-reports/wp10-crawler-review.md`（追加前） | `F0F0CE636FA40606` |

### 8.7 R2 未验证 / 残余 / 待授权

1. 未对生产库执行 retention dry-run/apply（约束）；`crawl_runs=180d`、`archive_trash=90d` 与 outbox 0 默认需负责人/法务/运维批准，启用 outbox 清理前仍需对齐 insight 消费水位/幂等窗口；apply 备份包含完整 DB（正文/历史），需按敏感文件保护并清理历史 `.bak`；`archive_trash` 不在 SQLite 备份内，跨存储非原子。
2. 未做真实外网/ DNS rebinding/重定向链/Playwright/真实 LLM/生产容器验证；未做依赖 CVE/SBOM 扫描（其他 WP/待授权）；未覆盖 CI 多 Python 版本矩阵。
3. 既有残余保持：`LOG.exception` traceback 文本、`scheduler.py:184` insight 响应体日志、`Cookie/Set-Cookie` 整行脱敏、路径普通高熵 token（除矩阵会话参数）保留；`retention --apply` 备份成功但后续删除失败的 CLI 错误输出不回显 backup 路径。
4. R2 工作区与其他 WP 并行改动共存；行号/哈希为 2026-12-31 18:40–18:50 快照，最终合并前以最新文件复核。

---

## 9. R3 复审结论（2026-12-31 18:55–19:02 Asia/Shanghai）

- 复审对象：实现方对 R2 报告 2 项 Must + 3 项 Should 的修复（`wp10-crawler-fix-report.md` §6「R3」）及当前源码/测试。HEAD 仍为 `ab3f4fdf0fb1e99514003b40282e8b18a31b8005`（branch `feat/site-adapters`）；R3 快照见 §9.5。
- 复审边界：独立只读复跑 + 临时目录/临时 SQLite 合成 canary 探针；未修改任何代码/测试/配置/生产 DB，未 commit/push/reset/clean，未创建 subagent；唯一写入仍是本报告。
- **R3 最终判定：PASS（R2 的 2 项 Must 与 3 项 Should 均闭合；定向 36 / 全量 686 门禁通过）**。R2-M1 嵌套/复合敏感值漏脱敏、R2-M2 危险备份路径均已修复并有回归覆盖；S1/S2/S3 边界与测试项闭合。§9.4 所列残余均为非阻断加固项/既有边界。

### 9.1 R2 项复核表

| R2 项 | R3 结果 | 独立验证证据 |
| --- | --- | --- |
| R2-M1：`_SECRET_RE` 只匹配敏感键，嵌套/复合赋值均脱敏且普通词不误伤 | **通过** | `analysis_contract.py:227-235` 改为敏感后缀键正则（`passwords?/pass[_-]?words?/passwd/pwd/secrets?/tokens?/api[_-]?keys?/access[_-]?keys?/credentials?` + 前缀/引号），由正则引擎继续扫描嵌套位置；`is_sensitive_field_name()` 补充复数与 `pass_word`（`:237-290`）。独立探针（`sanitize_log_text` 与 `sanitize_error_summary` 两种 helper）：`note=` 内嵌 `token=`、单/双引号内嵌、`data={"password": …}`（含空格/紧凑）、`{"data":{"password":…}}`、`{"request":{"db_password":…,"nested":{"client_secret":…}}}`、`outer=inner=client_secret=…`、`payload=token=…`、`note=https://…?token=…`、`{"auth":{"access_token":…}}` 均无合成 canary；二次清洗幂等（已脱敏标记不被吞并后文）。普通词 `monkey=3 secretary: ok tokenizer=yes compass=4 bypass=5 author=6 client=7` 原样保留；`is_sensitive_field_name`：`pass_word` 为 True，`monkey/secretary/tokenizer` 为 False。新增 `R2NestedSecretAndBoundaryTest.test_nested_and_composite_secrets_are_redacted`（`regression/test_wp10_security.py:600-632`）覆盖 |
| R2-M2：`--backup-to` 拒绝 DB 侧车/`archive_trash`（大小写归一）、删前删后复核、拒绝错误不回显危险路径、删除失败保留 backup 路径 | **通过** | `retention.py:102-149`：`_path_key()` 使用 `resolve()+normcase`；`_create_backup()` 在任何 mkdir/打开主库/删除之前拒绝主 DB、`-wal/-shm/-journal` 侧车、`trash_root_for_db` 目录及其任意子路径；拒绝消息固定文案不含目标路径；`_verify_backup()`（`:152-168`）检查存在、非空、只读打开 + `PRAGMA quick_check=ok`；`run_maintenance()`（`:346-418`）删除前、全部删除后各复核一次，清理失败包装为携带 `backup` 的 `MaintenanceError`；CLI（`:430-517`）错误 JSON 在有备份时附 `backup` 路径。独立探针（临时 WAL 库）：主 DB、`-wal/-shm/-journal`、全大写 `-WAL`、`archive_trash` 根/既有目录/新目录/大写路径全部抛 `ValueError` 且 DB 哈希不变、行数不变（`crawl_runs=2`、`article_outbox=1`）、旧 trash 保留、无目标文件创建；直接异常与 CLI stderr 均不含完整目标路径；CLI 对应 exit 2。mock `prune_crawl_runs` 抛错：直调抛 `MaintenanceError` 且 `backup` 属性等于创建路径、备份存在且 `_verify_backup=True`、数据/trash 未删；CLI exit 2、stderr JSON 含 `backup` 且备份存在。删除前 `_verify_backup=False`：抛 `MaintenanceError`、无删除、备份存在；删除后复核失败（`[True, False]`）：抛 `MaintenanceError` 且携带备份路径；正常 apply：备份 `quick_check=ok`、包含删除前行、主库仅删目标行、旧 trash 删除。新增 3 项 retention 测试（`regression/test_wp10_retention.py:330-479`）通过 |
| R3-S1：无路径且 query/fragment 含 `@` 的 URL 保留 host | **通过** | `analysis_contract.py:364-386` 先按 `/`、`?`、`#` 最早位置切 authority，仅在 head 非 `_PLAIN_HOST_RE` 时把 `?@`/`#@` 当畸形 userinfo。探针：`https://example.com?email=user@example.com/profile` 与不同域名邮箱均输出 `https://example.com?email=[R]`；`https://example.com#@frag.example/x` 输出 `https://example.com`（fragment 丢弃）；`https://example.com/path?email=user@other-domain.example` 保留 host/path 并脱敏 query；两种畸形 userinfo（`?@`/`#@`）仍剥离为 `https://host.example/path[?token=[R]]`。新增 `test_no_path_url_with_at_in_query_or_fragment_keeps_host`（`test_wp10_security.py:634-654`）通过 |
| R3-S2：`api/path?...` 相对 query 脱敏与 ASCII 逗号/分号边界 | **通过** | `analysis_contract.py:188-195` 的 `_URL_CHAR` 条件包含 `,;`（仅后跟 URL 安全 ASCII 字符时属于 URL），`_REL_URL_QUERY_RE` 支持无前导 `/` 的相对路径并排除绝对 URL 内后缀误匹配。探针（log/error 两 helper）：`api/path?id=…`、`./api/path?id=…`、`//host.example/path?id=…`、`/rel/path?id=…`、`api/path?token=…` 的 query 值均脱敏且保留 `抓取失败`/`失败`；`?token=…,失败` 与 `?token=…;失败` 保留 ASCII 标点及后续中文；`。后续`、`，失败` 保留；`?x=1,next,失败` 中 `next` 随 URL 值脱敏、尾随 `,失败` 保留；`Authorization`/`X-Auth-Token` 仍保留同行 `status`/`host`，`Cookie` 整行脱敏按设计保留。新增 `test_schemeless_relative_queries_and_ascii_comma_boundary`（`test_wp10_security.py:656-678`）通过 |
| R3-S3：测试补充与回归 | **通过** | 定向 `regression.test_wp10_security` + `regression.test_wp10_retention` 共 36 项全部通过（安全 28 + 保留 8，较 R2 增加 6 项）；既有 30 项测试保留/继续通过；新增测试使用合成 canary 且同时断言「不含 canary」与「保留可排障字段/脱敏 URL」，未发现断言弱化 |

### 9.2 独立探针摘要（仅临时目录/内存，合成 canary，无仓库写入）

- M1 嵌套/复合探针：11 类嵌套/复合赋值 + 4 类前缀/派生键在两种 helper 中均无 canary；普通词文本不变；二次清洗输出与一次一致。
- S1/S2 URL 探针：无路径 `@` query/fragment 保留 host；畸形 userinfo 两类仍剥离；`api/path`、`./api/path`、`//host`、`/rel` 相对 query 均打码；ASCII `,`/`;` 与中文 `，`/`。` 标点后文本保留；认证头诊断字段保留。
- S3 retention 探针：9 类危险备份目标（DB、`-wal/-shm/-journal`、大写路径、trash 根/既有/新/大写子路径）全部拒绝且无数据/文件变更、无完整路径回显；备份后失败/删前复核失败/删后复核失败/正常 apply 行为均符合 §9.1 描述。

### 9.3 R3 实际测试命令与结果

所有命令前清空大小写代理变量（`HTTP_PROXY/HTTPS_PROXY/NO_PROXY/ALL_PROXY` 及小写、`NODE_USE_ENV_PROXY`），`PYTHONUTF8=1`，`E:\news\.venv\Scripts\python.exe`，工作目录 `E:\news`：

| 门禁 | 命令 | 实际结果 |
| --- | --- | --- |
| 定向 WP10 | `python -X utf8 -m unittest regression.test_wp10_security regression.test_wp10_retention -v` | `Ran 36 tests in 1.381s` / `OK`，exit 0（安全 28 + 保留 8） |
| 全量回归 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | `Ran 686 tests in 41.882s` / `OK (skipped=1)`，exit 0（总耗时 42.99s） |
| smoke | `python -X utf8 smoke_test.py` | `SMOKE TEST PASSED`，exit 0 |
| api_smoke | `python -X utf8 api_smoke.py` | `API SMOKE TEST PASSED`，exit 0 |
| ruff | `python -X utf8 -m ruff check .` | `All checks passed!`，exit 0 |
| mypy | `python -X utf8 -m mypy --no-incremental` | `Success: no issues found in 88 source files`，exit 0 |
| compileall | `python -X utf8 -m compileall -q news_crawler.py url_extract.py analysis_contract.py scheduler.py retention.py outbox.py backfill_raw_content.py backfill_body_html.py backfill_archives.py news_api gne regression` | exit 0 |

### 9.4 剩余项 / 残余风险（非阻断加固项）

1. **派生键/非后缀敏感名脱敏缺口（建议 Should，非本次 R3 回归项）**：`_SECRET_RE` 为后缀式匹配，`is_sensitive_field_name()` 判为敏感但敏感段后还有派生后缀的键不被文本脱敏，独立探针确认 `password_hash=…`、`token_id=…`、`secret_name=…`、`api_key_id=…`、`client_secret_hash=…` 原样保留；`session_id`/`session_key`/`sessionId` 在 `is_sensitive_field_name` 与文本 helper 中均不识别（R1 旧键列表含 session id/key）。当前 crawler 主路径日志/异常极少出现这些派生名，422 `loc` 仍由 `is_sensitive_field_name()` 遮蔽，故不阻断 R3；建议后续把文本正则扩展为「任意分段敏感 + 可选派生后缀（hash/id/name/value/file 等）」或明确文档，并补上述用例。
2. **JSON 转义/特殊字符值边界**：引号包裹的值内含转义引号（如 JSON `\"`）时，`_SECRET_RE` 的 `"[^"]*"?` 在转义引号处截断，尾部可能保留；未加引号值排除 `<`/`>`/引号后，含这些字符的未加引号值仅前缀被脱敏。属既有边界，建议后续按 JSON 字符串语义解析或扩大值匹配同时保护已脱敏标记。
3. **备份校验可能留下侧车**：`_verify_backup()` 以只读 URI 打开 WAL 模式备份时，备份旁可能留下 `-shm` 与 0 字节 `-wal`（探针在失败备份旁观察到 `fail-backup*.db-shm/-wal`）；主 `.bak` 仍自包含可恢复且 `quick_check=ok`，`chmod 0600` 仅作用于主备份文件。建议校验后清理侧车或在运维文档中说明备份目录整体按敏感文件保护。
4. **既有残余保持**：`LOG.exception` 第三方 traceback 文本、`scheduler.py:184` insight 响应体日志、`Cookie/Set-Cookie` 整行脱敏（建议 header 独立成行）、路径普通高熵 token（除矩阵会话参数外保留）；`retention` 的 `archive_trash` 不在 SQLite 备份内、DB 与 trash 分属不同事务/存储非跨存储原子。
5. **未验证/待授权**：未对生产库执行 retention dry-run/apply；`crawl_runs=180d`、`archive_trash=90d` 与 outbox 0 默认仍需负责人/法务/运维批准，启用 outbox 清理前对齐 insight 消费水位/幂等窗口；备份含完整 DB（正文/历史），需按敏感文件保护并清理历史 `.bak`；未做真实外网/ DNS rebinding/重定向链/Playwright/真实 LLM/生产容器、依赖 CVE/SBOM、CI 多 Python 版本矩阵验证。
6. **畸形 userinfo 数值口令歧义**：`https://user:12345?@host/path` 的 `user:12345` 与合法 `host:port` 形状相同，`_PLAIN_HOST_RE` 按保留 host 优先处理；如业务包含此类畸形 URL，建议文档说明/如需更强剥离可另行设计。

### 9.5 R3 快照（SHA-256 前 16 位）

| 文件 | R3 SHA-256 前缀 |
| --- | --- |
| `analysis_contract.py` | `8B99262B2A31A2D6` |
| `retention.py` | `7A1053B42165C448` |
| `news_crawler.py` | `8FD49424066DBA09` |
| `backfill_raw_content.py` | `4D2D7A5CA5B430D5` |
| `regression/test_wp10_security.py` | `A27923F5DCCEB64A` |
| `regression/test_wp10_retention.py` | `D37A5471A875D043` |
| `docs/implementation-reports/wp10-crawler-review.md`（追加前） | `FE01B910A4986B2D` |

R3 复审最终结论：**PASS**。R2 的 2 项 Must 与 3 项 Should 全部闭合，门禁通过；上面 §9.4 四项残余为非阻断加固项/既有边界，建议后续排期处理。


