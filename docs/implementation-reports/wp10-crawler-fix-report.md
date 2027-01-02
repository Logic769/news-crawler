# WP10 Crawler 侧安全与隐私修复报告

- 日期：2026-12-31
- 范围：`E:\news`（crawler / API / 回归测试 / 文档）
- 协作上下文：tree=`tree-3415291689184691`；tasks=`wp10`、`wp10-retention-privacy`、`wp10-report`；shared task=`task-17`
- 结论：**完成（含独立复审 R2/R3 修复）**（M1 422 输入脱敏、日志 URL 脱敏、管理接口错误收敛、可选保留期维护 helper 已实现；已修复 `wp10-crawler-review.md` R1/R2 的 Must 与 Should，并通过最新全量门禁）
- 是否触碰生产：**否**。未执行任何生产查询/写入/部署/配置变更/轮换/重启；未连接生产服务。
- 仓库约束：未 `git commit/push/reset/clean`；保留工作区既有 dirty 改动；未创建额外 subagent；未修改 `E:\news-insight` 或其他仓库；未打印/复制真实密钥、数据库正文或用户信息。

## 1. 问题复现与测试先行

修改前先补充 characterization/回归用例，并在未实现时确认失败：

- 422 校验错误处理器直接返回 `jsonable_encoder(exc.errors())`，响应 `details` 含 `input` / `ctx` / `url`；在 `POST /v1/admin/sites` 提交含合成 canary 的超长输入和额外敏感字段时，响应体回显了 canary 与原始字段。
- 抓取/列表/归档/接口详情日志直接用原始 URL 打日志；URL 查询串中的合成 token 出现在日志与异常文本里。
- `/v1/admin/sites` 的 OSError/ValueError 分支把底层异常字符串拼进 500 响应 `message`；底层内容（可含路径/URL）会直接回给调用方。
- 审计 P1/P3/P6 的 crawler 侧缺口均有可复现失败用例后才修改实现。

## 2. 修改内容

### 2.1 M1：422 validation 错误脱敏

- [news_api/app.py](E:/news/news_api/app.py)
  - 新增 `_safe_validation_details()`（约 L176）：只输出 `loc` / `type` / `msg` 三项；剔除 `input` / `ctx` / `url` 及其他字段。
  - 对 `loc` 中的敏感字段名（password/passwd/pwd/secret/token/api_key/access_key/authorization/proxy-authorization/cookie/credential）替换为 `<redacted>`（返回字段路径仍可用于定位）。
  - 对 `msg` 调用 `analysis_contract.sanitize_error_summary()` 清洗，避免自定义 validator 消息夹带 URL/凭据。
  - `RequestValidationError` 处理器（约 L305）改为使用上述白名单；错误 envelope 保持 `{"error": {"code": "validation_error", "status": 422, "message": "请求参数不合法", "details": [...]}}` 不变。
- 注意：既有 422 响应兼容性依赖 `details` 数组及 `loc/type/msg`，未改变状态码、错误码或顶层结构；仅不再暴露原始输入与上下文。

### 2.2 日志 URL / 异常脱敏 helper

- [analysis_contract.py](E:/news/analysis_contract.py)
  - 新增 `is_sensitive_field_name()`（L209）。
  - 新增 `sanitize_url_for_log()`（L254）：保留 scheme/host/port/path（排障需要），丢弃 userinfo 与 fragment，查询参数值统一打码为 `<redacted>`（无等号查询项整体 `<redacted>`）；支持相对 URL、IPv6、畸形 URL 回退和长度上限。
  - 新增 `sanitize_log_text()`（L283）：在日志文本中保留 URL 的 host/path，同时清洗 Authorization/Proxy-Authorization/Cookie/X-API-Key 头、Bearer/Basic、含空格的引号密钥、JSON/dict 形态密钥与 `sk-` 形态 key；控制字符归一化。
  - 抽出 `_strip_control_chars()` 复用；`sanitize_error_summary()`（L315）保持“URL 整体替换为 `<url>`”的既有语义（用于入库的 `error_summary` 等），仅修正密钥替换避免出现双等号。
- [news_crawler.py](E:/news/news_crawler.py)（28 处脱敏引用）
  - 列表页固定 URL/自动分页日志、`fetch_list_html` 失败日志、接口详情请求/失败日志、datastore/API 翻页失败日志、文章抓取失败/拒绝日志、归档失败日志、项目申报刷新与日期偏离告警、内容重复合并日志、文章处理失败与站点任务异常日志、`cmd_test` 输出均使用统一 URL/日志脱敏；异常文本也经 `sanitize_log_text()`。
- [url_extract.py](E:/news/url_extract.py)（19 处脱敏引用）
  - 浏览器回退目标/请求/WebSocket 拒绝日志、浏览器回退失败、SSL 校验失败/降级、EO_Bot 重试、错误页判定、正文 HTML 清洗失败、`extract_article` 开始抓取与网络失败日志均脱敏。
- [scheduler.py](E:/news/scheduler.py)
  - `trigger_analysis` 与 outbox drain 异常日志使用 `sanitize_log_text()`。
- [news_api/tasks.py](E:/news/news_api/tasks.py)
  - crawl 子任务异常写入结果摘要前清洗；extract 作业中“来源不属于站点/最终跳转不属于站点”的 ValueError 中 URL 先经 `sanitize_url_for_log()`，避免异常/作业错误/回溯携带查询串 token。
- [news_api/jobs.py](E:/news/news_api/jobs.py)
  - 作业领取失败与执行失败的持久化 `error` 文本经 `sanitize_log_text()` 处理后再落库/返回。
- [backfill_raw_content.py](E:/news/backfill_raw_content.py)、[backfill_body_html.py](E:/news/backfill_body_html.py)、[backfill_archives.py](E:/news/backfill_archives.py)
  - 控制台进度/失败输出中的 URL 与异常文本脱敏（保留 host/path）；`backfill_failed.txt` 仍保留原始 URL 以支持 `--skip-file` 重试（既有测试要求，见残余项）。

### 2.3 管理接口错误收敛与其他入口

- [news_api/app.py](E:/news/news_api/app.py)
  - `_http_error`（约 L262）对 `HTTPException.detail` 做日志脱敏清洗，避免异常消息夹带 URL 查询串/凭据。
  - `/v1/admin/sites` 列表/新增/更新/删除的 OSError/ValueError 500 分支改为受控消息（“读取站点配置失败”/“写入站点配置失败”），详细原因只写 `LOG.warning` 且经脱敏；既有 400/409 受控配置错误语义保留。
  - 管理站点响应仍由 `config_store._public()` / `SiteConfigOut` 白名单输出，`api.headers` 等敏感字段不回显（既有 `test_public_view_never_leaks_api_headers` 通过）。

### 2.4 可选：保留期维护 helper（默认关闭、显式 `--apply`、不自动运行）

- 新增 [retention.py](E:/news/retention.py)（独立脚本，未被 `news_crawler.py` / `scheduler.py` / API 导入或调度）：
  - `prune_crawl_runs()`（L75）：只清理终态 run（succeeded/failed/partial/skipped/aborted）且 `started_at` 超期的 `crawl_runs`，并级联删除对应 `crawl_run_sources`；不删 running。
  - `prune_outbox()`（L124）：`--outbox-delivered-days` 默认 **0（禁用）**，仅清理超期 delivered/superseded；`--outbox-dead-days` 默认 **0（禁用）**，仅清理超期 dead；永不清 pending/inflight。
  - `prune_archive_trash()`（L191）：仅处理 `archive_trash/{YYYYMMDD}/` 日期目录，按 UTC 日期保留窗口清理；已通过索引清理移入回收目录的旧快照。
  - `run_maintenance()`（L250）：dry-run 使用 SQLite 只读 URI（`mode=ro`），不创建缺失数据库、不写库；`--apply` 才打开读写连接并在事务中删除。
  - CLI `main()`（L303）：默认 dry-run；`--apply` 显式开启删除；默认参数 `crawl-runs-days=180`、`archive-trash-days=90`、outbox 两个窗口为 0；支持 `--now` 供演练/测试。
  - 示例：`python -X utf8 retention.py --db news.db --apply --crawl-runs-days 180 --archive-trash-days 90`（outbox 需先确认消费水位与 insight 幂等窗口后再显式加窗口参数）。
- 未把此 helper 接入 scheduler/启动清理/任何自动任务；不改变现有生产行为。

### 2.5 测试与其他

- [regression/test_wp10_security.py](E:/news/regression/test_wp10_security.py) 新增 9 项：
  - URL helper：userinfo/query/fragment 脱敏、相对 URL/IPv6、日志文本脱敏；
  - 抓取/抽取日志 canary 断言（`fetch_article_html`、`extract_article`）；
  - 422 真实请求 canary 与敏感字段名不泄露、合成 `RequestValidationError` 的 input/ctx/url/msg 清洗、非敏感 loc/type/msg 保留；
  - 管理配置 4 个路由 500 响应受控且日志脱敏。
- 新增 [regression/test_wp10_retention.py](E:/news/regression/test_wp10_retention.py) 5 项：dry-run 只读与 outbox 默认禁用、crawl_runs 级联删除、outbox 显式窗口且保留活跃行、CLI 默认 dry-run/显式 apply、缺失数据库返回 2 且不创建文件。
- [pyproject.toml](E:/news/pyproject.toml)：mypy 检查列表加入 `retention.py`。

## 3. 验证记录（实际执行结果）

所有命令执行前均清理大小写不敏感的代理环境变量（`Get-ChildItem Env: | Where-Object { $_.Name -match '(?i)proxy' } | ForEach-Object { Remove-Item ... }`）。

| 门禁 | 命令 | 实际结果 |
|---|---|---|
| 复现失败 | `python -X utf8 -m unittest regression.test_wp10_security -v`（修改前） | 6 failures / 3 errors：details 含 input/ctx/url、canary 回显、日志含 token、管理 500 泄露底层错误、helper 尚未实现 |
| 定向安全测试 | `python -X utf8 -m unittest regression.test_wp10_security -v`（修改后） | Ran 15 tests ... OK |
| 定向保留期测试 | `python -X utf8 -m unittest regression.test_wp10_retention -v` | Ran 5 tests ... OK |
| compileall | `python -X utf8 -m compileall -q`（全部顶层 `*.py` + `news_api` + `gne` + `regression`） | exit 0 |
| 全量回归 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | **Ran 670 tests in 47.624s，OK (skipped=1)**，exit 0 |
| smoke | `python -X utf8 smoke_test.py` | **SMOKE TEST PASSED**，exit 0 |
| api_smoke | `python -X utf8 api_smoke.py` | **API SMOKE TEST PASSED**，exit 0 |
| ruff | `python -X utf8 -m ruff check .` | **All checks passed!**，exit 0 |
| mypy | `python -X utf8 -m mypy --no-incremental` | **Success: no issues found in 88 source files**，exit 0 |

补充：修改前基线定向测试 `test_wp10_security / test_config_store / test_wp3_changes` 共 19 项通过；修改后全量 670 项通过（包含并行 WP2 新增测试，未破坏现有错误 envelope 与调度/outbox 行为）。

## 4. 残余项、风险与待授权

1. **保留期策略仍需负责人/法务/运维批准**：`retention.py` 的 `crawl_runs=180d`、`archive_trash=90d` 为当前默认演练值；`article_outbox` 默认不清理（需与 insight `ingest_events`/消费水位/最大重放 lag 对齐后显式开启）；helper 未自动运行、未接入定时任务，生产库 dry-run/apply 均未执行（需授权）。
2. **配置备份/回收目录**：审计提到的 `backups/sources_local_*.json` 轮转不在本次实现范围；配置备份仍可能含 `api.headers` 凭据，需权限/保留策略。
3. **日志脱敏边界**：显式 URL/异常日志点已覆盖；第三方库异常通过 `LOG.exception` 输出的 traceback 文本仍可能包含库自身拼接的 URL，无法仅靠格式化参数彻底拦截。`verify_live_news.py` 的公开验证池 URL 输出未改（非管理/抓取运行日志）；`backfill_failed.txt`/失败清单按设计保留原始 URL 以便重试，需文件权限与保留管理。
4. **管理站点 list_url**：`/v1/admin/sites` 仍向已鉴权管理员返回编辑所需的原始 `list_url`（可能含站点自身查询参数）；`api.headers` 等凭据不回显。若 list_url 内嵌长期 token，建议改由密钥管理/轮换或不在 URL 放凭据（需产品决策）。
5. **范围外**：insight 侧 `/health` 详细指标、登录 `Cache-Control: no-store`、可信代理 IP、客户端错误透传、仓库供应链/镜像锁定等属于其他 WP 范围，本报告未修改 `E:\news-insight`。
6. 本次 422 清洗会把自定义错误消息中的嵌入 URL 替换为 `<url>`（字段 loc/type 保留），可能略降低极少数自定义校验消息的可读性，但满足不泄漏原则。


## 5. 独立审查（wp10-crawler-review.md）修复记录（R2）

审查报告：[wp10-crawler-review.md](E:/news/docs/implementation-reports/wp10-crawler-review.md)（shared task `task-19`，结论 FAIL：1 Must + 5 Should）。本轮仅修改 `E:\news` 代码/测试/报告，未 commit/push/reset/clean，未触碰生产，未创建 subagent。

### 5.1 M1（Must）：`_api_item_to_entry` 两条 WARNING 原始 raw_url

- [news_crawler.py](E:/news/news_crawler.py)：`_api_item_to_entry` 的“链接无法解析”和“链接不是 http(s)”两条 WARNING 的 URL 参数改为 `analysis_contract.sanitize_url_for_log(raw_url)`；同时把接口条目告警中的 `title` 截断到 100 字符，保留站点名/字段名用于排障。
- 新增回归 [regression/test_wp10_security.py](E:/news/regression/test_wp10_security.py) `ApiItemEntryLogRedactionTest` 两项：
  - `ftp://user:<canary>@files.example/x?token=<canary>` 触发非 http(s) 分支，WARNING 不含 userinfo/token，保留脱敏 URL；
  - `https://[bad/p?token=<canary>` 触发 urlsplit ValueError 分支，WARNING 不含 token、保留 host/path 与打码 query。

### 5.2 S1：前缀/后缀式密钥名与头名脱敏

- [analysis_contract.py](E:/news/analysis_contract.py)：`is_sensitive_field_name()` 改为按驼峰/分隔符分段 + 常见后缀匹配，覆盖 `X-Auth-Token`、`X-CSRF-Token`、`client_secret`、`db_password`、`oauth_token`、`my-secret`、`clientSecret`、`apiKey`、`MY_APIKEY` 等；普通词 `monkey/secretary/tokenizer/author/client` 等不误伤。
- `_SECRET_RE` 改为“候选键名 + 回调判定是否敏感”，敏感时才脱敏，避免扩大正则后误伤普通 `key: value` 文本；`_HEADER_AUTH_RE` 名单扩充并统一通过回调处理。
- 新增表驱动测试：正/负字段名清单、8 类样本在 `sanitize_log_text` 与 `sanitize_error_summary` 中均不出现合成 canary，普通词不被过度脱敏。

### 5.3 S2：URL/日志边界与误删改进

- 相对 URL query：`sanitize_log_text` 与 `sanitize_error_summary` 均新增相对路径 `/path?...` / protocol-relative `//host/path?...` 查询串脱敏（保留 path 用于排障，query 值/裸项打码；error_summary 中绝对 URL 仍替换为 `<url>`）。
- 畸形 userinfo：`sanitize_url_for_log` 在 `urlsplit` 前先按 authority 路径前缀剥离 `@` 前内容，覆盖 `https://user:pass?@host/path`、`https://user:pass#@host/path?token=...` 等 `?`/`#` 先于 `@` 的畸形串。
- 路径矩阵参数：`;jsessionid=`、`;sessionid=`、`;phpsessid=`、`;aspsessionid=`、`;sid=` 以及敏感名（`;token=` 等）打码；其他路径/矩阵参数保留用于排障（普通高熵路径段仍保留，属明确取舍）。
- 中文标点边界：绝对/相对 URL 正则排除常见中英文标点（`，。；：！？、（）【】「」『』《》`），`https://host/a?token=x，失败` 保留“，失败”；`sanitize_error_summary` 同样保留后续文本。
- 头部误删：`Authorization/Proxy-Authorization/X-*Token` 等改为保留可识别的同行后续诊断字段（`status/host/path/url/method/error/code/elapsed/...`）；`Cookie/Set-Cookie` 仍按整行脱敏以避免多 cookie 对泄漏（建议日志中 header 独立成行）。
- 新增边界测试覆盖：相对 URL（log/error 两 helper）、中文标点、畸形 userinfo 两种、`;jsessionid` 矩阵参数与非敏感 `;foo=bar` 保留、认证头后同行 `status=500 host=...` 保留。

### 5.4 S3：retention apply 确认/备份门槛与 WAL dry-run 说明

- [retention.py](E:/news/retention.py)：
  - `run_maintenance(apply=True)` 现要求 `confirm=True`；CLI `--apply` 必须同时传 `--yes`，否则返回 2 且不修改任何数据/文件（`--help`/epilog 说明生产顺序：dry-run → 审核计划 → 备份/授权 → apply）。
  - apply 前强制通过 SQLite backup API 创建一致备份并执行 `PRAGMA quick_check` 校验；默认路径 `<db>.retention-<UTC时间>.bak`，可用 `--backup-to` 指定；拒绝覆盖已存在备份、拒绝与 DB 同路径；失败时清理未完成备份并中止（任何 DB/trash 删除之前）；备份文件尝试设 0600；报告返回实际 `backup` 路径。
  - dry-run 仍用只读 URI（`mode=ro`），未使用不安全 `immutable=1`；文档/CLI help 明确 WAL 只读访问可能创建/使用 `-shm` 与 0 字节 `-wal` 侧车、需库目录可写且主 DB 内容不变。
- [regression/test_wp10_retention.py](E:/news/regression/test_wp10_retention.py) 更新/新增断言：无 `confirm` 的 apply 抛错且无备份/无删除；apply 备份包含删除前行数且可打开；重复备份路径拒绝覆盖；CLI 无 `--yes` 返回 2；dry-run 前后主 DB SHA-256 不变、行数不变、`mode=ro` 写操作抛只读错误；WAL 侧车行为注释固定。
- 仍未接入 scheduler/启动清理/自动任务；生产 dry-run/apply 未执行（未授权）。

### 5.5 S4：`backfill_failed.txt` error 列脱敏

- [backfill_raw_content.py](E:/news/backfill_raw_content.py)：`failures.append((source, url, safe_error))` 使用 `sanitize_log_text(exc)`；`_clean_error()` 在写 TSV 前再次脱敏并压单行；URL 列保留原始值用于 `--skip-file` 与 DB 精确匹配，文档明确该文件含原始 URL、应与 DB 同级权限保护并按保留期清理。
- 新增回归测试：模拟 `extract_article` 抛出带 URL token 与 Bearer canary 的异常，断言控制台、失败明细内存值与落盘 error 列均无 canary、保留脱敏后的 host/path；落盘 URL 列仍等于原始 URL。

### 5.6 S5：验证结果（R2 重跑）

所有命令前清空大小写代理变量（`Get-ChildItem Env: | Where-Object { $_.Name -match '(?i)proxy' } | ForEach-Object { Remove-Item ... }`）。

| 门禁 | 命令 | 实际结果 |
|---|---|---|
| 定向 WP10 | `python -X utf8 -m unittest regression.test_wp10_security regression.test_wp10_retention -v` | **Ran 30 tests in 1.077s，OK**（安全 25 + 保留 5），exit 0 |
| 全量回归 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | **Ran 680 tests in 43.718s，OK (skipped=1)**，exit 0 |
| compileall | 全部顶层 `*.py` + `news_api` + `gne` + `regression` | exit 0 |
| smoke | `python -X utf8 smoke_test.py` | **SMOKE TEST PASSED**，exit 0 |
| api_smoke | `python -X utf8 api_smoke.py` | **API SMOKE TEST PASSED**，exit 0 |
| ruff | `python -X utf8 -m ruff check .` | **All checks passed!**，exit 0 |
| mypy | `python -X utf8 -m mypy --no-incremental` | **Success: no issues found in 88 source files**，exit 0 |

### 5.7 R2 新增/更新残余说明

1. `Cookie/Set-Cookie` 头仍按整行脱敏（防止多 cookie 对泄漏）；若同日志行在 Cookie 后追加诊断字段，建议将 header 单独成行或使用 `status=... host=...` 等已支持字段格式；认证类 header 已保留已识别同行诊断字段。
2. retention 的 apply 备份是整库 SQLite 备份，包含文章正文与历史数据；默认落在 DB 同目录并尝试 0600，运维需按敏感文件保护并清理历史 `.bak`。`archive_trash` 的删除不在 SQLite 备份内；`crawl_runs/outbox` 与 `archive_trash` 为分表/分步事务，非跨存储原子；失败或中断后以 backup + dry-run 重新核对，apply 可重复运行（删除条件幂等）。
3. `--yes` 是显式非交互标志而非交互式提示，适合 cron/运维脚本；生产执行仍需负责人授权并先审阅 dry-run。
4. 路径保留策略：除矩阵会话参数（`;jsessionid` 等）打码外，路径中的普通高熵段不自动遮蔽（保持排障可用），如站点把 token 放 path 需额外脱敏/改 URL 设计。


## 6. 第二次复审修复记录（R3，对应 wp10-crawler-review.md §8 R2 复审 FAIL）

审查依据：`E:\news\docs\implementation-reports\wp10-crawler-review.md` §8（R2 复审：2 Must + 3 Should）。本轮仅修改 `E:\news` 代码/测试/报告，未 commit/push/reset/clean，未触碰生产，未创建 subagent。

### 6.1 Must R2-M1：嵌套/复合赋值敏感值漏脱敏

- 根因：上一版 `_SECRET_RE` 先匹配任意候选键，再由回调对非敏感键返回原串，但匹配区间已被消费，导致值内部的敏感赋值/嵌套 JSON 不再扫描。
- [analysis_contract.py](E:/news/analysis_contract.py)：
  - 重写 `_SECRET_RE` 为**只匹配敏感键**（分段/后缀式键名：`passwords?/pass[_-]?words?/passwd/pwd/secrets?/tokens?/api[_-]?keys?/access[_-]?keys?/credentials?`，允许前缀、引号键与驼峰/分隔符形式），由正则引擎继续扫描嵌套位置；`monkey/secretary/tokenizer` 等普通词仍不匹配。
  - 值字符类排除 `<`/`>`，避免已脱敏 `<redacted>` 再次被敏感键正则吞并后续文本；引号值内的 `token=` 可在不破坏引号的情况下内层脱敏。
  - `is_sensitive_field_name()` 补充复数后缀与 `pass_word`（`password` compact）识别。
- 回归覆盖（`R2NestedSecretAndBoundaryTest.test_nested_and_composite_secrets_are_redacted`）：`note=token=…`、双/单引号内嵌、`data={"password": ...}`（含空格/紧凑）、`{"data":{"password":"…"}}`、`request.db_password + nested.client_secret`、`outer=inner=client_secret=…`、`payload=token=…`、`note=https://…?token=…`、`auth.access_token`；两种 helper 均无合成 canary。

### 6.2 Must R2-M2：`--backup-to` 避开 DB 侧车与 archive_trash，删除前后复核

- [retention.py](E:/news/retention.py)：
  - `_create_backup()` 在打开主库/写任何数据前拒绝：主 DB 同路径、主 DB 的 `-wal/-shm/-journal` 侧车、`article_archive.trash_root_for_db(db_path)` 目录本身及其任意子路径；路径比较使用解析后 `os.path.normcase`，Windows 大小写安全。
  - 新增 `_verify_backup()`（存在、非空、只读打开 + `PRAGMA quick_check=ok`）；apply 在删除前与全部删除完成后各复核一次；复核失败抛 `MaintenanceError`（携带已创建备份路径）且 CLI 退出 2。
  - 清理阶段异常统一包装为 `MaintenanceError`，保留原始 cause 与 `backup` 属性；CLI 错误 JSON 在已创建备份时附带 `"backup"` 路径（修复 S3 残余），未创建备份时仅输出脱敏 error。
  - 拒绝类错误消息不拼接用户提供的危险目标路径，CLI stderr 不回显完整侧车/trash 目标路径。
- 回归覆盖：`test_wp10_retention.py` 新增
  - `test_apply_rejects_backup_sidecars_and_archive_trash_targets`：`-wal/-shm/-journal`、`archive_trash/.../backup.db` 均被拒绝且 DB 行数/trash 目录不变；CLI 对应返回 2 且不回显完整目标路径；
  - `test_failure_after_backup_reports_backup_and_preserves_data`：模拟备份后 `prune_crawl_runs` 抛错，直调抛 `MaintenanceError` 且备份可用、数据/trash 未删；CLI 退出 2 且 JSON 含 `backup` 路径、备份 quick_check=ok；
  - `test_backup_verification_runs_before_and_after_deletion`：删除前校验失败不删除；删除后校验失败抛错并携带备份路径。

### 6.3 Should S1/S2：URL 边界与伪 userinfo 回归

- [analysis_contract.py](E:/news/analysis_contract.py) `_strip_authority_userinfo()`：
  - authority 终点改为 `/`、`?`、`#` 三者最早位置；仅当 `?@`/`#@` 前的前缀不像合法 host（含端口/IPv6/点分主机判断）时才视为畸形 userinfo 并剥离。
  - 修复 `https://example.com?email=user@example.com/profile` 被误改 host/丢 path 的问题（现保留 `example.com` 且 query 打码），`https://example.com#@frag.example/x` 保留 host 并丢弃 fragment；`https://user:pass?@host/path`、`https://user:pass#@host/path?token=…` 仍剥离 userinfo。
- 相对引用：`_REL_URL_QUERY_RE` 扩展到无前导 `/` 的相对路径（如 `api/path?id=…`，含 `./api/path?...`），并排除绝对 URL 内域名后缀误匹配（lookbehind 增加 `.`）。
- ASCII 标点/URL 边界：`_URL_RE` 使用条件字符类：逗号/分号仅在后面紧跟 URL 安全 ASCII 字符时视为 URL 内字符，`,失败`/`;失败` 等标点及后续文本保留；同时避免吞掉 `<redacted>` 前后的诊断文本。
- 新增测试：`test_no_path_url_with_at_in_query_or_fragment_keeps_host`、`test_schemeless_relative_queries_and_ascii_comma_boundary`（覆盖 log/error 两种 helper）；既有相对 URL/中文标点/畸形 userinfo/矩阵参数/认证头保留字段测试继续通过。

### 6.4 R3 实际验证结果（清全部大小写代理变量）

| 门禁 | 命令 | 实际结果 |
|---|---|---|
| 定向 WP10 | `python -X utf8 -m unittest regression.test_wp10_security regression.test_wp10_retention -v` | **Ran 36 tests in 1.386s，OK**（安全 28 + 保留 8），exit 0 |
| 全量回归 | `python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"` | **Ran 686 tests in 41.549s，OK (skipped=1)**，exit 0 |
| compileall | 全部顶层 `*.py` + `news_api` + `gne` + `regression` | exit 0 |
| smoke | `python -X utf8 smoke_test.py` | **SMOKE TEST PASSED**，exit 0 |
| api_smoke | `python -X utf8 api_smoke.py` | **API SMOKE TEST PASSED**，exit 0 |
| ruff | `python -X utf8 -m ruff check .` | **All checks passed!**，exit 0 |
| mypy | `python -X utf8 -m mypy --no-incremental` | **Success: no issues found in 88 source files**，exit 0 |

### 6.5 R3 残余

1. 备份路径拒绝错误不回显完整危险目标路径；备份成功但后续失败时 CLI stderr JSON 会包含已创建 `backup` 路径以便恢复，该备份含完整 DB（正文/历史），需按敏感文件保护并清理。
2. `Cookie/Set-Cookie` 仍整行脱敏（防止多 cookie 对泄漏）；`LOG.exception` 第三方 traceback、`scheduler.py:184` insight 响应体日志、路径内普通高熵 token（除矩阵会话参数）等既有残余保持。
3. retention 的 `archive_trash` 删除不包含在 SQLite 备份内，DB 删除与 trash 删除分属不同事务/存储，非跨存储原子；按 dry-run → 审核/授权 → apply 顺序执行，失败后以备份与重新 dry-run 核对。
4. 未对生产库执行 retention dry-run/apply，未做真实外网/容器/依赖 CVE 扫描（约束/其他 WP）。
