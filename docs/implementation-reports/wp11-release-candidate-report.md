# WP11 发布候选（RC）构建与隔离 staging 冒烟报告（1.3.0-rc1）

- **任务**：tree `tree-3415291689184691` / tasks `wp10-report`、`wp11-acceptance` / 共享任务 `task-41`（owner `release-rc`）。
- **执行时间**：2027-01-01 03:31–03:41（Asia/Shanghai，+08；下文未注明均为 +08）。
- **执行者**：`release-rc`（受 `lead` 委托）。
- **授权与边界**：用户已授权联网/CI 与发布工程资源。本轮只读记录仓库与生产容器/镜像身份，仅在独立目录构建 RC、导出归档、用备份副本做隔离 staging；**未触碰生产运行栈**（未启动/停止/重建生产容器，未改 `E:\newsdocker\v3` 下任何文件/配置/数据/镜像标签，未读取生产 `.env`，未连接生产端口/活库）。未改业务源码，未 commit/push。
- **是否触生产**：**否**。
- **脱敏声明**：本报告及所有证据仅含聚合计数、文件哈希、镜像 ID、HTTP 状态/字段名；不含 `.env` 值、密钥、临时口令、正文、标题、URL、用户明细或原始日志内容。Web 生产镜像仓库名在环境中以占位符显示，本报告以其占位形式与中性归档文件名指代。

## 1. 结果摘要

| 项目 | 结论 | 关键证据 |
| --- | --- | --- |
| 三个 RC 镜像 | **已构建**（`1.3.0-rc1`，独立 tag，不覆盖生产 `1.2.0`） | 镜像 ID / 大小见 §3；关键文件 SHA 与主机逐项一致（9+6 个文件全部 `match=true`） |
| 镜像自检 | **通过** | crawler 全模块 import（`SCHEMA_VERSION 14`）；insight `import app.main` 成功；`verify-models` `ok=true`（10 文件 / 1,224,780,648 B）；Web `index.html` 资源全部 `/insight/assets/*` 且存在、nginx 渲染配置含 `client_max_body_size 9m` |
| 归档导出 | **完成** | `E:\newsdocker\release-candidates\20270101-rc1\` 三个 `.tar.gz` + `SHA256SUMS.txt` + JSON 清单/RC 清单；合计 1,750,750,756 B（约 1.75 GB）；导出后 E: 可用 50.13 GB |
| 隔离 staging 冒烟 | **全部核心项通过** | 备份副本 SHA 与 manifest 一致；news v13→v14、insight 30→39 表；健康/文章列表与详情/登录/搜索/readiness 503/模型校验/Web 代理全部符合预期；旧 1.2.0 镜像兼容 `rc=0`；临时容器与网络已清理 |
| 未完成项 | 完整 Dockerfile 从零构建、模型下载、CI、语义模型实时推理未跑 | 见 §6 |

## 2. 只读基线（开工时记录，未更改）

### 2.1 三仓库（`baseline.json`、`git-status-*.txt`）

| 仓库 | branch | HEAD | `git status --porcelain` 行数（开工/收尾） |
| --- | --- | --- | ---: |
| `E:\news` | `feat/site-adapters` | `ab3f4fdf0fb1e99514003b40282e8b18a31b8005` | 58 / 58（仅新增报告文档属未跟踪，业务文件未改） |
| `E:\news-insight` | `feat/semantic-search` | `2a4c55cf64e6b743396b82924d0f2fb8f58be3ef` | 121 / 121 |
| `E:\insight-web` | `fix/nginx-api-key-passthrough` | `397533e81b5e81cf504fbafe41635130d4744753` | 86 / 86（build 输出到 `.local`，未改仓库 `dist`） |

### 2.2 生产容器/镜像身份（只读 `docker ps` / `docker inspect`）

| 项 | 值 |
| --- | --- |
| `news-v3-crawler-api` | 容器 `27414883fe97…`，镜像 `news-v3-crawler:1.2.0`（`sha256:8550f3987e466c5e0e76d2967fc6df46488ab54fbac40e266c8c216aad8bb874`），状态 running/healthy |
| `news-v3-insight` | 容器 `b1b07da91466…`，镜像 `news-v3-insight:1.2.0`（`sha256:1c3d1ac30a5376707a94de42c715a460d060e5918c918600cd984cdd1b6e4834`），状态 running/healthy |
| Web 生产容器/镜像 | `news-v3-web:1.2.0`（`sha256:e567a1a7b95b3dcdc16c5835a70c809801f17f28b7d07c982cd3c2da342136b8`），容器 running；crawler scheduler 同样使用 `news-v3-crawler:1.2.0` |
| 收尾复核 | 上述四个生产容器仍在运行且镜像仍为 `1.2.0`；无 `rc1-*` 容器或 `rc1-net` 残留 |

## 3. RC 镜像构建与校验

### 3.1 构建方式与输入

采用任务允许的 **overlay 方式**，以本机既有 `1.2.0` 镜像为底座复用模型/Chromium/系统依赖与 Python 依赖；构建上下文置于 `E:\news\.local\wp11-rc\ctx-*`（扫描确认不含 `.env`、`sources.local.json`、`.db` 文件），镜像仅打独立新 tag。构建前已清除全部大小写代理变量。

- **crawler**：`FROM news-v3-crawler:1.2.0`；覆盖当前工作区根目录全部业务 `.py`（含更新的 `news_crawler.py`、`outbox.py`、`scheduler.py`、`analysis_contract.py`、新增 `retention.py` 等 18 个）、`news_api/`、`gne/`、`docker/entrypoint.sh`、`docker/constraints.txt`、`pyproject.toml`、`uv.lock`、`live_news_pool.json`；清理旧 `__pycache__` 后 `compileall -q /app`。
- **insight**：`FROM news-v3-insight:1.2.0`；覆盖当前 `app/`（含 `readiness.py` 等新模块）、`fixtures/`、`MODEL_MANIFEST.json`（复制到 `/app/models/MODEL_MANIFEST.json`）、`requirements.lock`、`pyproject.toml`、`README.md`；清理旧缓存、`compileall -q /app/app`、`chmod a+rX` 后构建期执行 `python -m app verify-models`（构建内已通过）。
- **web**：`FROM news-v3-web:1.2.0`；删除旧静态文件后复制新 `dist` 到 `/usr/share/nginx/html` 与 `/usr/share/nginx/html/insight`，并用当前 `deploy/nginx.conf.template`（SHA-256 `64cd8900…9ba46934`，含 `client_max_body_size 9m`）覆盖模板。
- **Web dist 重建**：在 `E:\insight-web` 以环境变量 `VITE_BASE=/insight/`、`VITE_API_BASE_URL=/insight/api` 执行 `npx vue-tsc --noEmit`（exit 0）与 `npx vite build --outDir E:\news\.local\wp11-rc\ctx-web\dist --emptyOutDir`（exit 0，78 个资源文件）；未污染仓库 `dist`。

实测构建命令：`docker build --pull=false -t <tag> <ctx>`（crawler/insight/web 均 exit 0）。

### 3.2 镜像身份

| 镜像 tag | 镜像 ID | 大小（bytes） | 基础镜像 |
| --- | --- | ---: | --- |
| `news-v3-crawler:1.3.0-rc1` | `sha256:4fd05caa29bd03d81b7afde0cfae642415dfcb0a4a93040aa48bb5b6122be9c3` | 1,894,050,865 | `news-v3-crawler:1.2.0` |
| `news-v3-insight:1.3.0-rc1` | `sha256:9cba73cf768240370e476699fe5683de4533e8792c975422a81ac6ad4fe1037f` | 2,837,266,494 | `news-v3-insight:1.2.0` |
| `news-v3-web:1.3.0-rc1` | `sha256:8a3dac09e99dbd22bc493b942faea617a8a2093c55fd062fac5f0eadbd55dbee` | 92,989,126 | `news-v3-web:1.2.0` |

### 3.3 关键文件 SHA-256（镜像内 vs 主机，全部一致）

| 镜像 | 文件 | 镜像内 SHA-256 | 主机一致 |
| --- | --- | --- | --- |
| crawler | `news_crawler.py` | `8fd49424066dba096d2df91bf0f2dbc070d243c7ec696ffd03963e29bc19733e` | 是 |
| crawler | `outbox.py` | `9e0579b32cdddb4d33aa07311b86ea08f6c15fb48114f82ee97e00fd687682f3` | 是 |
| crawler | `scheduler.py` | `5fd9509ead05f59ffdf16516ae71709f154fd5fcbde2520b5dd66d5545ad6c7a` | 是 |
| crawler | `analysis_contract.py` | `8b99262b2a31a2d6e21f3599b14e45edad0702697712e9d60f2c8c66726195f3` | 是 |
| crawler | `retention.py` | `7a1053b42165c4480b14359be3eb8fb72bc1a9fcbe42dd52412df9deff5ce730` | 是 |
| crawler | `news_api/app.py` / `db.py` / `tasks.py` | `63098ba5…` / `c8c33226…` / `29dbdf30…` | 是 |
| crawler | `docker/entrypoint.sh` | `7c87f2901631a3ceeeaea8d449cac9ce5e2dc280264563ff27fe15539ec846e8` | 是 |
| insight | `MODEL_MANIFEST.json` | `8dccd0e8bf78d9fd7db9d50648034314c80092b02518071ab98db02327d0f4b5` | 是 |
| insight | `requirements.lock` | `db2595899915655fe9f834a6db20986b6210610a39cdd48718f40c5ba2487b31` | 是 |
| insight | `app/main.py` / `db.py` / `readiness.py` / `accounts.py` | `177e9504…` / `a430c86c…` / `ecb968e8…` / `3f3a1520…` | 是 |

完整机器可读结果：`E:\news\.local\wp11-rc\evidence\image-verify.json`、`host-hashes.json`。

### 3.4 镜像自检实际结果

- **crawler**：`import news_crawler, outbox, scheduler, analysis_contract, retention, news_api.app, api, gne` exit 0，`SCHEMA_VERSION 14`。
- **insight**：`import app.main`、`from app import readiness` exit 0；`python -m app verify-models` exit 0，输出：
  `{"ok": true, "verified": true, "mode": "manifest", "manifest": "MODEL_MANIFEST.json", "files": 10, "bytes": 1224780648}`；
  embed `BAAI/bge-small-zh-v1.5`（5 文件 / 95,221,432 B / 主权重 `1294ea4b…`）、rerank `BAAI/bge-reranker-base`（5 文件 / 1,129,559,216 B / 主权重 `15b9a8c3…`）均校验通过。
- **web**：`index.html` 中 15 个引用全部以 `/insight/` 开头（入口 `/insight/assets/index-DoT5QFhm.js`），`/usr/share/nginx/html/index.html` 与 `/usr/share/nginx/html/insight/index.html` MD5 一致（`09c7bcf288b1793f3b49a9488604fdf8`），78 个 assets 全部存在；构建产物中可见 `/insight/api`（`http-0dBIJQ7u.js`）；模板中 `client_max_body_size 9m` 命中。

### 3.5 导出归档

导出目录（独立于 `E:\newsdocker\v3\images`，后者未写入）：`E:\newsdocker\release-candidates\20270101-rc1\`

| 文件 | 大小（bytes） | SHA-256 |
| --- | ---: | --- |
| `news-v3-crawler_1.3.0-rc1.tar.gz` | 532,632,230 | `d522498b300f877c69640db76f6f2552e27ddef93717b475b0be790030e5481f` |
| `news-v3-insight_1.3.0-rc1.tar.gz` | 1,193,968,841 | `d753d9ecb092dba6b1fd89bfce6bd962c43b03edb373ee8af179782be781a2d1` |
| `insight-web_1.3.0-rc1.tar.gz` | 25,251,685 | `ebb878e92d075636f8fbc54fb9b158b49a3fe2e7d2f2fe0c8a2959fa7898a00b` |

同目录另有 `SHA256SUMS.txt`、`image-tars-1.3.0-rc1.json`、`RC-MANIFEST-1.3.0-rc1.json`。磁盘在导出前 E: 可用 51.88 GB、导出后 50.13 GB，无空间问题。

## 4. 隔离 staging 冒烟（备份副本 + 独立网络/容器/回环端口）

### 4.1 隔离设置

- staging 目录：`E:\news\.local\wp11-rc\staging\rc1-20270101-033722`；复制自 `E:\newsdocker\backups\prod-recovery-20270101-014105\{news.db,insight.db}`；
  复制后 SHA-256 分别为 `008e1ab0e30bf917e15491f46cfb6ce6acfa989451764387e09f59f9ae92ed8f`（news）与 `8d0f6cbb70017e520c57c06fe5addf903b0b9ec6b4930e46f2354196a938fdf2`（insight），与恢复报告/manifest 一致。源备份只读。
- 独立网络 `rc1-net`；容器名 `rc1-crawler-api` / `rc1-insight` / `rc1-web`；仅绑定回环端口 `127.0.0.1:18100`（crawler API）、`127.0.0.1:18120`（insight）、`127.0.0.1:18180/18443`（web http/https），全部在 18xxx 段。
- 卷仅挂载 staging 副本：`news/`→`/app/data`、`insight/`→`/app/data`、合成的空站点配置 `sources.json`（`sources: []`）→ `/app/sources.local.json:ro`、staging `backups/`→`/app/backups`。**未复制或读取生产 `.env`/`sources.local.json`/价格或证书配置**。
- 临时凭据全部在脚本内随机生成：服务级 API key 两个、临时管理员一个（`role=admin`），仅通过临时 env-file 传入，脚本 `finally` 已删除这些 env 文件，未打印到 stdout/报告。
- 外部调用隔离：`LLM_API_KEY` 为空、`LLM_KILL_SWITCH=1`、`STAGE_QUEUE_MODE=off`、`EMBEDDING_BACKEND=none`、`SEARCH_MODE=keyword`、各 engine 走 legacy；无付费 LLM 调用，无对外抓取，无真实语义推理调用。

关键实际命令（由 `E:\news\.local\wp11-rc\staging_smoke.py` 执行，均先清代理变量）：

```text
docker network create rc1-net
docker run -d --name rc1-crawler-api --network rc1-net --network-alias news-crawler-api -p 127.0.0.1:18100:8000 --env-file <staging>/crawler.env -v <staging>/news:/app/data -v <staging>/config/sources.json:/app/sources.local.json:ro -v <staging>/backups:/app/backups news-v3-crawler:1.3.0-rc1 api
docker run --rm --network none -v <staging>/insight:/app/data --env-file <staging>/insight.env --entrypoint python news-v3-insight:1.3.0-rc1 -m app init
docker run --rm --network none -v <staging>/insight:/app/data --env-file <staging>/admin.env --env-file <staging>/insight.env --entrypoint python news-v3-insight:1.3.0-rc1 -c '<app.auth.create_user 临时管理员>'
docker run -d --name rc1-insight --network rc1-net --network-alias news-insight -p 127.0.0.1:18120:8020 --env-file <staging>/insight.env -v <staging>/insight:/app/data news-v3-insight:1.3.0-rc1
docker run -d --name rc1-web --network rc1-net -p 127.0.0.1:18180:80 -p 127.0.0.1:18443:443 -e SERVER_NAME=localhost -e INSIGHT_API_KEY= news-v3-web:1.3.0-rc1
docker exec rc1-insight python -m app verify-models
```

### 4.2 数据库迁移与行数变化

| 指标 | 迁移前（备份副本） | 迁移后（RC staging） | 变化 |
| --- | ---: | ---: | --- |
| news `user_version` | 13 | **14** | additive 迁移成功；`integrity_check=ok` |
| news 业务表数 | 8 | 8 | 无增删 |
| news `articles` | 7,601 | 7,601 | 0（另有只读健康/列表查询，无写入抓取） |
| news `article_outbox` | 219 | 219 | 0 |
| news `article_archives` | 2,366 | 2,366 | 0 |
| insight `user_version` | 2 | 2 | 未变；`integrity_check=ok` |
| insight 业务表数 | 30 | **39** | **+9**（见下） |
| insight `analyzed_articles` | 1,029 | 1,029 | 0 |
| insight `article_embeddings` | 967 | 967 | 0 |
| insight `analysis_jobs` | 5 | 5 | 0 |
| insight `users` | 3 | 4 | +1（仅本轮临时管理员） |
| insight `operation_logs` / `sessions` | 基线 | +1 / −1 | 登录/登出审计与临时会话清理 |

新增 9 表：`concurrency_leases, embedding_backfill_state, idempotency_keys, ingest_article_seq_state, llm_budget_reservations, llm_circuit_breakers, llm_circuit_outcomes, query_embedding_cache, stage_worker_heartbeats`。全表逐表计数对比中，除上述临时用户与登录相关行外，其余原有表计数均保持不变（无删除、无内容改写）。

### 4.3 HTTP / 功能冒烟结果（全部为实际响应）

| 检查项 | 请求 | 实际结果 |
| --- | --- | --- |
| crawler 健康 | `GET 127.0.0.1:18100/v1/health` | **200**，字段 `api_version, articles, database, status, time` |
| crawler 未鉴权保护 | `GET /v1/articles` 无 key | **401** |
| crawler 文章列表（服务 key） | `GET /v1/articles?page=1&page_size=2` | **200**，返回 2 条，`meta.total=1186`（`status=ok` 口径） |
| crawler 文章详情 | `GET /v1/articles/{article_id}` | **200**，含 `content`/`raw_content`/`body_html`/`title` 等详情字段（仅核对字段名，未记录值） |
| crawler outbox / changes | `GET /v1/outbox/summary`、`GET /v1/articles/changes?limit=1` | 均 **200** |
| insight 健康 | `GET 127.0.0.1:18120/health` | **200**，`status=ok`、`llm_enabled=false`、`auth_enabled=true`，仅 5 个轻量字段 |
| insight 详细健康 | `GET /v1/health/details` 匿名 / 服务 key | 匿名 **401**；服务 key **200**，`data` 含 `llm_metrics, embedding, llm_kill_switch, stage_runtime` 等 |
| 登录 | 临时管理员 `POST /v1/auth/login` | **200**，返回 token；`GET /v1/auth/me` **200** 且 `role=admin`、用户名匹配；`POST /v1/auth/logout` **200**，登出后 `/v1/auth/me` **401** |
| insight 文章列表 | `GET /v1/articles?limit=2` 服务 key | **200**，返回 2 条（总数 1029），不依赖生产配置 |
| insight 文章详情 | `GET /v1/articles/{article_id}` | **200**，含 `body`/`content`/`body_html` 等字段（仅字段名检查） |
| 搜索（关键词模式） | `GET /v1/search?q=<中文词>&mode=keyword&per_category=2` 服务 key | **200**，返回 6 个分类分组；未调用语义模型/LLM |
| readiness（预期未就绪） | `GET /v1/ingest/readiness` 服务 key | **503**，统一信封 `code=50301`，`data.ready=false`，`reasons=[stage_queue_mode_not_worker, worker_heartbeat_missing, legacy_jobs_active]`（对应 `STAGE_QUEUE_MODE=off`、无 stage worker、备份中遗留 legacy 排队 job，属预期且可解释） |
| ingest capabilities / LLM 统计 | `GET /v1/ingest/capabilities`、`GET /v1/stats/llm` | 均 **200** |
| 模型校验（运行中容器） | `docker exec rc1-insight python -m app verify-models` | **exit 0**，`ok=true`，10 文件 / 1,224,780,648 B |
| Web 静态入口 | `https://127.0.0.1:18443/insight/` | **200**，入口 `/insight/assets/index-DoT5QFhm.js`；该 JS **200**；`/insight/favicon.svg` **200**；含 CSP 与 `X-Content-Type-Options` |
| Web 反向代理 | `https://127.0.0.1:18443/insight/api/health` | **200**，`status=ok` |
| Web 代理鉴权 | `/insight/api/v1/articles?limit=1` 无 key / 带 key | 无 key **401**；带 `X-API-Key` **200** |
| Web HTTP→HTTPS | `http://127.0.0.1:18180/insight/` 原始响应 | **301**，`Location` 为 `https://…` 开头（首次脚本因 urllib 自动跟随自签证书 URL 被判 0，补用 `http.client` 不跟随复核确认） |
| nginx 限制 | `rc1-web` 渲染后配置 `grep client_max_body_size 9m /etc/nginx/conf.d/default.conf` | 命中 1 次（exit 0） |

### 4.4 旧镜像兼容（隔离副本）

对迁移后的副本用 SQLite backup API 生成独立兼容副本，再以 `docker run --rm --network none` 调用旧 `1.2.0` 镜像：

- `news-v3-crawler:1.2.0` 对 v14 副本执行 `news_crawler.init_db`：**rc=0**，输出 `OLD_C_OK 14 ok 7601 219`（旧二进制未报错、未改版本/数据）。
- `news-v3-insight:1.2.0` 对 39 表副本执行 `app.db.init_db`：**rc=0**，输出 `OLD_I_OK 2 ok 1029 4`（行数与迁移后一致，含本轮临时管理员）。

### 4.5 清理与生产无影响复核

- `rc1-*` 容器全部 `docker rm -f`，`rc1-net` 已删除；复核 `containers_remaining_rc1=[]`、`network_remaining=[]`；staging 临时 env 文件（含临时凭据）已删除；证据日志与 summary JSON 保留在 staging/evidence（本地 `.local`，不提交）。
- 收尾 `docker ps --filter name=news-v3` 仍显示生产 `news-v3-crawler-api`/`news-v3-crawler-scheduler`/`news-v3-insight`/Web 均为 `1.2.0` 运行中，镜像身份与基线一致。生产备份文件 SHA 前后未变。

## 5. 复现路径与证据

| 路径 | 说明 |
| --- | --- |
| `E:\news\.local\wp11-rc\prepare_rc.py` | 只读基线采集 + 三镜像构建上下文生成 + 主机哈希 |
| `E:\news\.local\wp11-rc\verify_images.py` | 镜像内哈希比对、import、verify-models、Web 静态/模板校验 |
| `E:\news\.local\wp11-rc\export_rc.py` | `docker save` + gzip 导出与 SHA-256 清单 |
| `E:\news\.local\wp11-rc\staging_smoke.py` | 隔离 staging 全流程冒烟（副本、迁移、HTTP、旧镜像兼容、清理） |
| `E:\news\.local\wp11-rc\evidence\baseline.json`、`git-status-*.txt` | 基线仓库/容器/镜像与源状态 |
| `E:\news\.local\wp11-rc\evidence\host-hashes.json`、`image-verify.json` | 关键文件 SHA 与镜像验证原始结果 |
| `E:\news\.local\wp11-rc\evidence\web-build.log` | VITE_BASE=/insight/ 构建日志 |
| `E:\news\.local\wp11-rc\evidence\staging-summary.json`、`staging\rc1-20270101-033722\summary.json` | staging 全部检查结果（无凭据） |
| `E:\newsdocker\release-candidates\20270101-rc1` 同目录 `SHA256SUMS.txt`、`image-tars-1.3.0-rc1.json`、`RC-MANIFEST-1.3.0-rc1.json` | 导出归档校验清单与镜像元数据 |

（staging 目录下另保留了两库的隔离副本与容器日志；均为本地 `.local` 临时证据，含备份数据副本，未提交、未外传；临时凭据未落盘。）

## 6. 未完成项 / 限制（不得当作已通过）

1. **完整 Dockerfile 从零构建未执行**：crawler/insight/web 均为基于本机 `1.2.0` 镜像的 overlay，未从 `python:3.12-slim`/`node:22-alpine` 重新构建，也未执行 `download-models`（约 1.2 GB 模型下载已跳过，复用镜像内模型并通过 `verify-models` 校验）。首次完整构建应由 CI 或后续发布流程验证。
2. **CI 未执行**：未触发 GitHub Actions；仅完成本地 TypeScript typecheck + Vite build、镜像构建/自检与隔离 staging 冒烟。仓库门禁报告中的 Web E2E 2 条既有确定性失败属前序门禁结论，本轮未重跑。
3. **insight 运行依赖未按 requirements.lock 重装**：`requirements.lock` 已打入镜像且 SHA 与主机一致，但 overlay 复用 `1.2.0` 底座已装包；45 个 Linux 运行包中 42 个与锁一致，差异为 `anyio 4.16.0 vs 4.17.0`、`fastapi 0.170.2 vs 0.170.9`、`huggingface-hub 2.8.0 vs 2.9.0`（锁中另有 3 个 win32/emscripten 专属包未在 Linux 安装）。正式 GA 建议做一次 `pip install --require-hashes -r requirements.lock` 的从零构建。
4. **staging 未覆盖真实语义检索/LLM/抓取**：为保证隔离与不产生费用，`LLM_API_KEY` 为空、`LLM_KILL_SWITCH=1`、`EMBEDDING_BACKEND=none`、`SEARCH_MODE=keyword`；未实际调用本地嵌入/重排推理（仅 `verify-models` 验证模型文件与 manifest）、未触发真实采集/分析作业。readiness 的未就绪 503 属预期（`STAGE_QUEUE_MODE=off` 且无 worker 心跳），worker 就绪路径未在本轮验证。
5. **未部署、未提交**：未向生产/正式 staging 切换，未 commit/push；归档仅落盘在 release-candidates 目录，未在干净环境做 `docker load` 回灌验证（`docker save` 产物与 SHA 清单已生成）。

## 7. 回滚说明（本轮未对生产执行任何变更）

- RC 使用独立 tag `1.3.0-rc1`，生产 `1.2.0` 镜像与运行容器从未被替换，因此当前无需回滚。
- 若后续经批准部署 RC 后需要回滚：
  1. **优先按镜像/tag 回滚**：停止新版本写者（crawler API/scheduler、insight、web），切回 `news-v3-crawler:1.2.0`、`news-v3-insight:1.2.0`、`news-v3-web:1.2.0`；本轮已证旧 `1.2.0` 二进制可读取/初始化迁移后的 v14 news 与 39 表 insight 库（rc=0、`integrity=ok`、行数不变）。
  2. **若需回退数据**：先停写者（禁止直接覆盖活动 WAL 库），使用已验证的备份 `E:\newsdocker\backups\prod-recovery-20270101-014105\{news.db,insight.db}`（SHA-256 见 §4.1）恢复，校验 `integrity_check` 与关键行数（news articles 7601 / outbox 219；insight analyzed 1029 / embeddings 967 / users 3）后再启动旧镜像。
- 归档回灌命令：`docker load -i E:\newsdocker\release-candidates\20270101-rc1\news-v3-crawler_1.3.0-rc1.tar.gz`（同理 insight/web；只加载 `1.3.0-rc1` tag，不覆盖 `1.2.0`）。

## 8. 是否触生产与边界确认

- **是否触生产**：**否**。未对 `E:\newsdocker\v3` 下任何文件/容器/镜像标签/网络做写操作；未启动或停止生产容器；未读取生产 `.env`、生产 `sources.local.json`、生产活库或生产端口；仅只读查看生产容器/镜像身份，并只读复制 `E:\newsdocker\backups\prod-recovery-20270101-014105` 的备份文件到 `.local` staging 副本。
- 所有写操作仅限：`E:\news\.local\wp11-rc\`（上下文、证据、staging 副本）、`E:\newsdocker\release-candidates\20270101-rc1\`（RC 归档）、本地 Docker 的 `1.3.0-rc1` 新 tag 与临时 `rc1-*` 资源（已清理）、本报告文件。未 commit/push，未改业务源码。