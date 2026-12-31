# WP11 生产灰度、发布与回滚演练报告（2026-12-31）

## 0. 授权、范围与结论

- **授权记录**：业务负责人确认 ① 只采用单人参考标签（不要求双人独立标注与第三方仲裁，已记录为业务 waiver）；② 授权本计划范围内的生产灰度、发布与回滚演练；③ 价格表采用 **DeepSeek V4.1 Flash** 官方价格。
- **发布结果**：`E:\newsdocker\v3`（compose project `news-v3` / 网络 `news-v3_default`）已从旧镜像切换到 **1.2.0**：
  - `news-v3-insight`：`news-v3-insight:1.2.0`（`sha256:1c3d1ac30a5376707a94de42c715a460d060e5918c918600cd984cdd1b6e4834`）
  - `news-v3-crawler-api` / `news-v3-crawler-scheduler`：`news-v3-crawler:1.2.0`（`sha256:8550f3987e466c5e0e76d2967fc6df46488ab54fbac40e266c8c216aad8bb874`）
  - `news-v3-web`（compose 服务 `insight-web`）：`news-v3-web:1.2.0`（`sha256:e567a1a7b95b3dcdc16c5835a70c809801f17f28b7d07c982cd3c2da342136b8`）
- **发布前备份**：`E:\newsdocker\backups\wp11-release-20261231-144949`（SQLite backup API + 配置备份，见 §2）。
- **回滚演练**：15:01:32 切回旧镜像（crawler 1.0.0 / insight 1.1.0 / web 1.1.0）验证旧功能与数据完整，15:01:57 恢复 1.2.0；全程无数据丢失，scheduler 停止期间无采集写入。旧镜像在迁移后 DB 上兼容，回滚不需要恢复 DB 备份（备份仍作为兜底）。
- **运行开关**：阶段引擎/抽取全部 `legacy`，`STAGE_QUEUE_MODE=off`，`STAGE_INPUT_BUDGET_MODE=legacy`，`STAGE_INPUT_NORMALIZE_MODE=off`，outbox drain 关闭；未启用 rules/shadow/hybrid/canary；金额预算全部 `0`（关闭）。WP10 安全修复随镜像默认生效；**未触碰**旧栈 `news-insight` / `insight-web` / `news-crawler-scheduler` 容器。
- **价格表**：DeepSeek V4.1 Flash（`deepseek-flash` / DeepSeek-V4.1-Flash-1214）官方人民币**高峰价**作为保守静态单价：缓存命中 0.04、缓存未命中 2、输出 8 元/百万 tokens（见 §3；空闲价为 50%，本版本未实现分时段计费）。
- **未 commit / 未 push**；未回显任何密钥/正文/真实用户信息。

## 1. 发布前只读核验与备份

- 发布前状态：`news-v3-web:1.1.0`、`news-v3-insight:1.1.0`（healthy）、`news-v3-crawler-api:1.0.0`（healthy）、`news-v3-crawler-scheduler:1.0.0`；旧镜像 `1.0.0` 与历史 tar 保留在 `E:\newsdocker\v3\images`。
- 为避免 15:00 自动采集与部署窗口重叠，14:49 先执行 `docker stop -t 30 news-v3-crawler-scheduler`（exit 0，优雅停止）；随后进行在线备份。
- **备份目录**：`E:\newsdocker\backups\wp11-release-20261231-144949`

| 备份文件 | 大小 | SHA-256 前 16 位 | 校验 |
|---|---:|---|---|
| `news-pre-release.db`（SQLite backup API） | 38,006,784 bytes | `ee8e460ab199d08f` | `integrity_check=ok`；`user_version=12`；articles=7,254、article_archives=2,088、crawl_jobs=1；与源库各表行数一致 |
| `insight-pre-release.db`（SQLite backup API） | 15,724,544 bytes | `ae8791d717c028b9` | `integrity_check=ok`；`user_version=2`；18 张表（analyzed_articles=967、users=3、sessions=71、extractions=1,431 等）；与源库行数一致 |
| `docker-compose.yml.bak` | 6,095 bytes | `56e859d84e4b3a0e` | 与发布前 Compose 一致 |
| `.env.bak` | 2,194 bytes | `3a36b9cf565bcc07` | 仅权限内备份，未回显内容；本次发布**未修改 `.env`** |

- 备份元数据：`backup-manifest.json`；发布证据汇总：`release-evidence.json`（同一目录）。
- 备份脚本：`E:\news\.local\wp11\prod\backup_prod.py`（Python `sqlite3.Connection.backup()`，对源库使用只读 URI，不复制活动 WAL 文件）。

## 2. 1.2.0 镜像构建与校验

采用**基于生产基础镜像的增量覆盖层**构建，避免重新下载 fastembed 权重与 Playwright，也未将任何私有配置/密钥纳入构建上下文：

- insight：`FROM news-v3-insight:1.1.0` + 覆盖当前 `app/`（56 个 .py 与词表 JSON）；`python -m compileall` 因基础镜像以非 root `insight` 用户运行而移除以保持镜像构建通过；运行时 `PYTHONDONTWRITEBYTECODE=1`。已核对镜像内模块清单与主机一致，`telemetry.py` / `stage_queue.py` / `vocab/llm_pricing.json` 的 SHA-256 与主机一致，`import app.main, app.stage_queue, app.stage_cache, app.telemetry, app.stage_routing, app.stage_worker, app.shadow_results, app.ingest, app.analysis_contract` 通过。
- crawler：`FROM news-v3-crawler:1.0.0` + 覆盖当前运行时 `.py`、`news_api/`、`gne/` 与 `docker/entrypoint.sh`（仅显式白名单文件，不含 `sources.local.json` / 数据库 / `.env`）；`outbox.py` 哈希与主机一致，`import news_crawler, scheduler, outbox, analysis_contract, file_lock, api, news_api.app` 通过。
- web：使用当前 `E:\insight-web` 重新 `npm run build`（`VITE_BASE=/insight/`、`VITE_API_BASE_URL=/insight/api`，与生产 `.env` 实际值一致；此前交接摘要中的 `/api` 为旧记录，已按生产实际值构建），覆盖 `dist` 到 `/usr/share/nginx/html` 与 `/insight/`，并替换为当前 `deploy/nginx.conf.template`；镜像内 `index.html` 引用 `/insight/assets/index-iEWLOJNP.js`，模板包含 5 处 `X-Content-Type-Options` 与鉴权头 map 修复。
- 构建上下文位于 `E:\news\.local\wp11\prod\build-{insight,crawler,web}`；旧镜像标签与镜像 ID 均保留。
- 已将新镜像归档为 gzip tar（供发布包/离线恢复，原旧 tar 保持不动）：`news-v3-insight_1.2.0.tar.gz` 1,192,654,025 bytes（sha256 `be0c0725…`）、`news-v3-crawler_1.2.0.tar.gz` 532,056,578 bytes（sha256 `0bc56417…`）、`news-v3-web_1.2.0.tar.gz` 24,106,733 bytes（sha256 `e3a0a6e2…`）；完整哈希见 `E:\newsdocker\backups\wp11-release-20261231-144949\image-tars-1.2.0.json`。

### 2.1 新旧镜像清单

| 镜像标签 | 镜像 ID | 大小（字节） | 说明 |
|---|---|---:|---|
| `news-v3-insight:1.2.0` | `sha256:1c3d1ac30a53…` | 2,831,711,778 | 新发布 |
| `news-v3-insight:1.1.0` | `sha256:c85022539438…` | 2,830,083,814 | 回滚用 |
| `news-v3-crawler:1.2.0` | `sha256:8550f3987e46…` | 1,891,731,651 | 新发布 |
| `news-v3-crawler:1.0.0` | `sha256:5c97abbcbb76…` | 1,889,832,272 | 回滚用 |
| `news-v3-web:1.2.0` | `sha256:e567a1a7b95b…` | 87,788,303 | 新发布 |
| `news-v3-web:1.1.0` | `sha256:d9b5f7aebe59…` | 82,956,940 | 回滚用 |

（完整镜像 ID/时间见 `release-evidence.json`。）

## 3. 价格表：DeepSeek V4.1 Flash（官方价格，2026-12-31 查询）

- 官方来源：<https://api-docs.deepseek.com/zh-cn/quick_start/pricing/>（模型 `deepseek-flash`，模型版本 **DeepSeek-V4.1-Flash-1214**；查询日期 2026-12-31）。
- 官方人民币单价（每百万 tokens）：

| 计费项 | 空闲时段 | 高峰时段 | 本价格表采用（保守静态） |
|---|---:|---:|---:|
| 输入（缓存命中） | 0.02 元 | 0.04 元 | **0.04 元** |
| 输入（缓存未命中） | 1 元 | 2 元 | **2 元** |
| 输出 | 4 元 | 8 元 | **8 元** |

- 官方高峰时段：北京时间周一至周五（不含中国法定节假日）9:00–12:00、14:00–18:00；其余时段（含周末与法定节假日全天）为空闲时段，空闲价为高峰的 50%。
- **当前实现限制与取舍**：WP2 既有价格表 schema 只支持每个模型单一 `input_per_mtok` / `output_per_mtok` / `cache_input_per_mtok`，没有时段/节假日维度。因此本次将官方**高峰价**作为静态单价，成本为保守上界（空闲时段会比官方账单高最多 2 倍），不伪造分时段精度。若后续需要精确分时/节假日计费，需另立变更扩展价格表 schema 与计费逻辑。
- **配置文件（受控生产配置，不在仓库）**：`E:\newsdocker\v3\config\llm_pricing.deepseek-v4.1-flash.json`（只读挂载到 `/app/config/llm_pricing.deepseek-v4.1-flash.json`，SHA-256 `86d844b6ba0eef87645a971fab3aef65029616b80459afa097bd3bb2c78a63a9`）。
  - `version=2026-12-31.deepseek-v4.1-flash-1214.peak-cny`，`currency=CNY`，模型键包含生产 `LLM_MODEL=group/freemodel` 以及 `deepseek-flash`、`deepseek-v4.1-flash`；`price_attempt` 对 `group/freemodel` 成功解析。
- **容器内实测**：`telemetry.load_pricing(Settings())` 返回 `valid=True`、version 如上、currency `CNY`；样例 1,000 输入（200 缓存命中）+ 500 输出 = **0.005608 CNY**（800×2/1e6 + 200×0.04/1e6 + 500×8/1e6），`cost_estimated=0`。
- **预算**：`LLM_BUDGET_GLOBAL/DAILY/JOB_{SOFT,HARD}=0`、`*_MAX_ATTEMPTS=0`，金额预算与 attempt 硬上限均未启用；仅开启用量/费用遥测。`LLM_KILL_SWITCH=0`；熔断默认开启（`LLM_CIRCUIT_BREAKER_ENABLED=1`，min_requests=5、error_rate=0.6、window=60s、cooldown=30s）。
- 价格文件本身不包含密钥；`.env` 未写入任何单价或预算值。

## 4. 隔离副本验证（未触碰生产数据）

- 验证目录：`E:\newsdocker\staging\wp11-20261231-145731`（生产备份副本 + 临时端口 28100/28120/28180/28443 与旧镜像 28101/28121/28444，独立网络 `wp11-stage-net`；完成后已移除 staging 容器与网络，保留副本与 `stage-summary.json`）。
- **news 1.2.0**：启动后 DB 从 `user_version=12` 迁移到 **13**，新增 `article_outbox` / `crawl_run_sources` / `crawl_runs` / `crawl_source_state` / `scheduler_state` 5 张表，articles 7,254 篇、article_archives 2,088 行无变化；`/v1/health`、`/v1/articles`、`/v1/runs`、`/v1/articles/changes` 均 200（带临时 API key），无 key 401。
- **insight 1.2.0**：启动后 18 → **30** 张表，新增 `analysis_article_inputs`/`analysis_runs`/`analysis_shadow_results`/`analysis_stage_results`/`analysis_stage_runs`/`ingest_events`/`llm_attempts`/`llm_stage_events`/`near_duplicate_hints`/`stage_cache`/`stage_cache_articles`/`stage_cache_events`；analyzed_articles 967、users 3 无变化；`/health` 200、带 key 的文章列表 200、无 key 401、管理员登录 200、`/v1/auth/me` 200、`/v1/stats/llm` 200。
- **web 1.2.0**：`/insight/` 200、引用 `/insight/assets/index-iEWLOJNP.js` 且资源 200、CSP 与 X-Content-Type-Options 存在、`/insight/api/health` 200、无凭据 `/insight/api/v1/articles` 401、带临时 key 200。注：staging 的 HTTP 80 到 HTTPS 重定向测试脚本因 urllib 自动跟随到了错误端口记 0，非业务失败；HTTPS 443 实测正常。
- **旧镜像兼容性**：旧 crawler 1.0.0 API 读迁移后 v13 DB `/v1/health`、`/v1/articles` 200；旧 `init_db` 在副本上 rc=0、保持 `user_version=13`（额外统计含 `sqlite_sequence` 表）；旧 insight 1.1.0 读迁移后 DB `/health`、`/v1/articles` 200；旧 web 1.1.0 静态与反代 200。旧 API 按预期没有新增 `/v1/runs`、`/v1/articles/changes`、`/v1/stats/llm`（404）。

## 5. 生产切换与回滚演练

### 5.1 Compose 变更（`E:\newsdocker\v3\docker-compose.yml`，SHA-256 `d7792ec2ad24612d…`）

- 四个服务镜像标签 1.0.0/1.1.0 → 1.2.0；新镜像 ID 见 §2.1。
- crawler API 增加 `NEWS_NAMESPACE`、`CRAWL_LOCK_FILE`；scheduler 增加 WP3 `CRAWL_SOURCE_*`、`OUTBOX_*` 白名单（`OUTBOX_DRAIN_ENABLED` 默认空=关闭）。
- insight 增加 WP2/4/6/7 全部安全默认环境变量白名单（价格文件路径、CNY、预算/attempt=0、熔断、队列 off、缓存/输入预算默认、阶段 legacy/无 canary），并只读挂载价格文件；`WEB_INSIGHT_API_KEY` 仍为空。
- `docker compose ... config -q` 通过；发布前 Compose 已备份为 `docker-compose.yml.bak`。

### 5.2 切换顺序与结果

| 时间（+08:00） | 动作 | 结果 |
|---|---|---|
| 14:49:21 前 | 优雅停止旧 scheduler（`-t 30`） | exit 0；其余容器保持运行 |
| 14:49:49 | SQLite 在线备份 + 配置备份 | integrity ok、行数一致 |
| 14:51–14:52 | 构建/校验 1.2.0 三镜像 | 构建成功、导入与哈希核对通过 |
| 14:59:54 | `docker compose up -d --no-deps news-insight` | 1.2.0 启动，随后 healthy |
| 15:00:43 | `up -d --no-deps news-crawler-api` | 1.2.0 启动，迁移到 v13，healthy |
| 15:00:49 | `up -d --no-deps insight-web` | 1.2.0 启动，HTTPS/静态/API 冒烟通过 |
| 15:01:32–15:02:21 | 回滚演练（见 §5.3） | 旧→新均通过，数据不变 |
| 15:02:40 | 写入 `scheduler_state` 09:00 基线并启动 scheduler 1.2.0 | 15:02:42 触发 15:00 slot 的 `catch_up` 运行 |

- **1.2.0 生产冒烟**（`prod_smoke.py`，不输出凭据）：insight `/health` 200（auth/llm enabled，kill_switch=false）、带 key 的文章列表 200（5 条、total 98）、无 key 401、`/v1/stats/llm` 200（attempts 0、含 cost/budget/queue 字段）、关键字搜索 200、推荐 200、管理员登录 200、`/v1/auth/me` 200；crawler `/v1/health` 200（api_version 1.1.2、database ok、articles 7,254）、带 key 文章列表 200、`/v1/articles/changes` 200、`/v1/runs` 200、无 key 401；web `/insight/` 200、新资源 `index-iEWLOJNP.js` 200、CSP/XCTO 存在、`/insight/api/health` 200、匿名业务 API 401、带 key 200。
- **浏览器冒烟**：Chrome headless 访问 `https://127.0.0.1:9443/insight/`，登录页标题“登录 - 政策情报与项目申报智能助手”，`#app` 正常渲染（2 inputs / 1 button），0 pageerror / 0 console error / 0 个 ≥400 请求；截图 `E:\news\docs\implementation-reports\evidence\wp11\prod-web-login.png`。
- **有效配置实测**（容器内）：pricing `valid=True`、version/currency/模型如 §3；flags = kill False、queue off、extract/classify/relevance/tags/value 全 legacy、budget_hard 0.0/0.0/0.0、circuit True。
- **日志扫描**：自 15:00 起 insight / crawler-api / web 容器 ERROR/CRITICAL/Traceback/Exception 行数均为 **0**（截至检查时）。

### 5.3 回滚演练（生产，受控窗口）

- 回滚套件：`E:\newsdocker\v3\docker-compose.rollback-1.1.0.yml`（由发布前备份复制，旧标签；与原数据目录相对路径一致）。证据：`E:\newsdocker\backups\wp11-release-20261231-144949\rollback-drill.json`。
- 演练期间 scheduler 保持停止，避免回滚窗口写入；无用户主动写操作；web/API 仅只读。
- **回退（15:01:32 开始）**：`docker compose -f docker-compose.rollback-1.1.0.yml --project-directory E:\newsdocker\v3 up -d --no-deps news-insight news-crawler-api insight-web`。
  - 容器镜像回到 `news-v3-insight:1.1.0`（`c85022539438…`）、`news-v3-crawler:1.0.0`（`5c97abbcbb76…`）、`news-v3-web:1.1.0`（`d9b5f7aebe59…`）。
  - 冒烟：insight `/health` 200、文章 200、登录/me 200、搜索/推荐 200；`/v1/stats/llm` 404（旧版无此端点，预期）；crawler `/v1/health` 200、文章 200；`/v1/runs`、`/v1/articles/changes` 404（旧版无，预期）；web `/insight/` 200、旧资源（`index-CGLU9Suc.js`）200、API 反代/鉴权 200/401、CSP/XCTO 存在。
  - DB 状态：news `user_version=13`、8 张表、articles 7,254；insight `user_version=2`、30 张表、analyzed_articles 967——旧代码没有降级/破坏新 schema。
- **恢复（15:01:57 开始）**：`docker compose -f docker-compose.yml ... up -d --no-deps news-insight news-crawler-api insight-web`。15:02:05–15:02:17 三个容器回到 1.2.0 镜像 ID（`1c3d1ac30a53…` / `8550f3987e46…` / `e567a1a7b95b…`）；重新通过完整冒烟；`/v1/stats/llm` 200、新资源 `index-iEWLOJNP.js` 200、新端点 `/v1/runs`、`/v1/articles/changes` 200；DB 行数/表数/Schema 版本不变。
- **回滚决策路径**：镜像级回滚（已验证）→ 若未来出现 schema/数据异常，再用 `E:\newsdocker\backups\wp11-release-20261231-144949` 的 SQLite 备份恢复（需停机并接受备份时间点之后的数据丢失）；本次演练未使用 DB 恢复。

## 6. 首次生产补跑与运行观察

### 6.1 15:00 窗口补跑（scheduler 1.2.0）

- 启动：15:02:40 启动 `news-v3-crawler-scheduler:1.2.0`（在 `scheduler_state` 种入 09:00 基线 `2026-12-31T01:00:00.000Z`，使新调度器把 15:00 未跑 slot 识别为 `catch_up`，而不是首次启动时直接以当前时段建基线跳过）。
- 结果（`crawl_runs` + `catch-up-watch.json`）：run_id `0669d67613474eedb0470ee69c2aa7fa`，`trigger=catch_up`，`schedule_key=2026-12-31T07:00:00.000Z`（北京时间 15:00），planned_sources=58，started `15:02:42.100`，finished `15:10:37.692`，`status=partial`、`exit_code=0`、`error_category=network`。
- 抓取计数：`ok=219, duplicate=66, old=3, no_content=270, skip=6554, error=4, list_empty=0, unknown_date=0`。4 条 source 级 error 属外站网络/内容错误，主体运行 exit 0 并已进入分析；文章总数 **7,254 → 7,601（+347）**，`ok` **967 → 1,186（+219）**；无文章被删除。
- `article_outbox`：新事件全部 **pending=219**；`OUTBOX_DRAIN_ENABLED` 保持关闭，未投递（符合灰度默认）。

### 6.2 分析作业与真实 LLM 成本遥测（观察截至 15:11:14 +08:00，批次仍在运行）

- 抓取结束后 scheduler 自动 `POST /v1/analyze`（limit=1000）；新作业 `analysis_jobs.id=1631e89d10a2430bbb2cc9b10f7bacbe`，`status=running`、`created_at=started_at=2026-12-31 07:10:38`（UTC），无历史错误。
- 截至观测点：`analyzed_articles` 967 → **975**；`llm_attempts` 共 **21** 条，全部 `status=success`（success rate 100%；无 blocked/error/circuit/预算触发）；输入 30,082 tokens、输出 13,786 tokens、缓存命中 0 tokens。
- **费用遥测已生效**：21 条 attempt 全部 `currency=CNY`、`pricing_version=2026-12-31.deepseek-v4.1-flash-1214.peak-cny`、`cost_estimated=0`（使用 provider 返回 usage，非字符估算）；累计 **0.170452 CNY**。按 §3 高峰单价核对：`(30082-0)×2/1e6 + 13786×8/1e6 = 0.060164 + 0.110288 = 0.170452`，与数据库记录一致。
- 各阶段（成功 attempt）：classify n=11、平均 8.27s（max 14.90s）、费用 0.11543 CNY；relevance n=9、平均 4.31s（max 12.91s）、费用 0.04593 CNY；tags n=1、平均 5.26s、费用 0.009092 CNY。`llm_stage_events` 成功事件 21 条。
- 容器健康：四容器运行中（insight/crawler-api healthy）；自 15:10:30 起 insight ERROR/CRITICAL/Traceback/Exception 计数 0；LLM kill switch=false、预算硬限 0、队列模式 off。
- **延续观察（15:14:43 +08:00）**：分析批次仍在运行；`analyzed_articles=1,012`（+45/219）；`llm_attempts=127`，其中 **success=112、timeout=15**（成功率 88.2%，无 5xx/parse_failed/预算/熔断触发）；输入 186,473 tokens、输出 81,764 tokens、缓存 0；累计 **1.027058 CNY**（success 0.99413 + timeout 估算 0.032928）；timeout 15 条 `cost_estimated=1`（按字符估算）并如实标注，其余 112 条使用 provider usage；`llm_stage_events` 成功事件 112 条；insight/crawler-api healthy、insight ERROR 日志计数 0。
- **观测边界**：本报告保存时该批 219 篇新文章的分析**仍在进行**（非失败）；以上为真实生产调用结果，不宣称全批已完成。后续可在生产继续通过 `GET /v1/stats/llm`、`analysis_jobs.status` 与 `llm_attempts` 观察完整批次耗时、成功率与最终费用。
- **后续状态更新（2026-12-31 15:21:52 只读复核）**：分析作业在 15:18 左右因真实上游大量 60s 超时触发熔断，状态转为 `queued`、`error=LLMCircuitOpen`、`error_category=circuit_open`、`retry_after_at=2026-12-31T07:19:44.000Z`；截至 15:21:52 未被自动恢复，需人工 `POST /v1/jobs/1631e89d10a2430bbb2cc9b10f7bacbe/resume`（本次未自动调用）。最终快照：analyzed 1,029；197 attempts（159 success / 37 timeout / 1 client_error HTTP 400）；input 268,951 / output 130,996 / cache 0；累计 **1.58587 CNY**（159 条 estimated=0、38 条 estimated=1）；`llm_stage_events` circuit_open=8。该项已列入综合汇报 §6.4、§7 R5：`llm-cost-optimization-result-report-2026-12-31.md`。


## 7. 证据与产物索引

- 发布/回滚证据：`E:\newsdocker\backups\wp11-release-20261231-144949\`（`backup-manifest.json`、`rollback-drill.json`、`release-evidence.json`、`catch-up-watch.json`、`image-tars-1.2.0.json`）。
- 价格表：`E:\newsdocker\v3\config\llm_pricing.deepseek-v4.1-flash.json`。
- 回滚 Compose：`E:\newsdocker\v3\docker-compose.rollback-1.1.0.yml`。
- Staging 证据：`E:\newsdocker\staging\wp11-20261231-145731\stage-summary.json`。
- 发布脚本（本地）：`E:\news\.local\wp11\prod\`（backup_prod.py、prepare_contexts.py、stage_validate.py、prod_smoke.py、rollback_drill.py、collect_release_evidence.py、monitor_run.py、watch_run.py、prod_web_ui_smoke.js）。
- Web 登录页截图：`E:\news\docs\implementation-reports\evidence\wp11\prod-web-login.png`。
- 关联报告：`wp11-final-acceptance-report.md`、`wp0-spec-traceability-matrix.md`、`wp5-wp6-single-ref-eval-report.md`、`wp1-frozen-llm-baseline-report.md`、`wp11-perf-stability-report.md`。

## 8. 限制与后续事项

1. **成本精度**：采用官方 CNY 高峰价静态计费，未实现分时/节假日浮动（空闲时段偏高最多 2 倍）；金额预算/attempt 上限仍为 0（仅遥测）。如需精确成本或硬预算，需要扩展计费与审批预算阈值。
2. **灰度范围**：本次仅做“兼容代码 + 安全默认 + 遥测/成本”灰度；rules/shadow/hybrid/canary 与 persistent stage queue 均未启用。单人参考评估中 rules 候选显著弱于 LLM，继续默认 legacy 符合评估结论。
3. **outbox drain**：保持关闭；新事件在 `article_outbox` 累积供后续增量消费/验证，未投递到 insight ingest。
4. **未执行/观测边界**：未运行新的 20 并发长测于生产环境（仅既有隔离长测与生产只读冒烟）；新镜像已归档 tar.gz（见 §2；旧镜像 tar 保持不动）；截至 15:14 观察点新批次（219 篇）仍在运行，全批耗时与最终费用未在本报告截止前收口；观察数据见 §6.2、`catch-up-watch.json` 与 `llm_attempts`/`analysis_jobs`（数据库持续写入）。
5. 旧栈 `news-insight` / `insight-web` / `news-crawler-scheduler` 保持运行未触碰；scheduler 在 15:00 前的停止造成 15:00 自动轮次由 1.2.0 scheduler 的 catch-up 补跑承接，未丢失该 slot。
6. 未 commit/push；未回显任何密钥或正文。
