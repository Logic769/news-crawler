# 项目申报独立模块方案

> 状态：草案（已按只读评审修订），待评审
> 基准：master `e2bb4ab`（含 PR #32 申报模式、#33 正文容器 XPath、#34 列表发布日期与时区口径）
> 范围：同仓库独立模块（不拆独立 git 仓库），定时抓取 + 只读 HTTP API，与新闻共用同一 SQLite 库

## 1. 背景与目标

项目申报抓取目前是 news-crawler 的一个 `listing_type` 模式：站点配置写 `"listing_type": "project_application"` 后，列表解析会额外读取截止日期与申报状态列，入库后由 `_refresh_project_listing` 维护申报字段。它与新闻抓取共用配置加载、列表解析、GNE 正文抽取、SQLite 存储与 `/v1` API。

目标：

1. 以「同仓库独立模块」提供可独立部署的申报服务：一个定时抓取进程 + 一个只读 API 进程。
2. 复用现有采集 / 抽取 / 入库实现，不复制逻辑、不改新闻路径。
3. 与新闻共用 `data/news.db`，申报 API 只返回申报站点的数据（单向隔离，见 §4.3）。

非目标（本期不做）：

- 不拆独立 git 仓库、不引入新依赖、不改表结构（不新增 `listing_type` 列）。
- 不把申报 API 做成可触发抓取作业的写接口（见 §4.1 单写者约束）。

## 2. 现状与耦合点（master `e2bb4ab`）

| 组件 | 现状 | 对独立模块的影响 |
| --- | --- | --- |
| 配置 | `sources.local.json` 站点级 `listing_type`；`load_config()` 把非法值归一为 `news`（`news_crawler.py:995-1003`） | 申报配置需要独立文件并校验只含申报站点 |
| 列表解析 | `news_crawler.parse_list_items()` 按 `is_project` 分支读取截止日期 / 申报状态（`news_crawler.py:1119`、`:1167-1203`） | 直接复用 |
| 单条处理 | `process_entry()` → `_process_project_entry()` → `_refresh_project_listing()` → `save_article()`（`news_crawler.py:2415`、`:2293`、`:2327`） | 直接复用 |
| 站点调度 | `run_source()` 负责 `limit_per_source` / `delay` / `should_skip_stored` / 计数与错误隔离（`news_crawler.py:2618-2625`）；`cmd_run` 处理 `--days/--since` 与线程池（`:2734-2789`） | 直接复用，不要重写调度 |
| 存储 | `articles` 表共用；申报列 `deadline` / `deadline_raw` / `project_status` / `publish_time_source` / `publish_time_raw` / `list_publish_time` / `title_source`（v7 四列 `news_crawler.py:756-759`、v8 三列 `:760-763`） | 共用库，靠 source 区分 |
| API | `news_api.app.create_app()` 挂载 `/v1`；列表 `source` 参数单值（`app.py:297`、`db.py:200-202`） | 需要支持申报 source 集合过滤 |
| API 生命周期 | `create_app` 的 lifespan 无条件 `init_db` + 启动 `JobManager`（`app.py:132-138`、`:156`）；`JobManager.start()` 会把所有 running 作业标记失败、清理 30 天前记录、并执行遗留 queued 作业（`jobs.py:110-131`、`:86-91`） | 申报 API 必须禁用迁移与作业，否则会写库并污染新闻作业 |
| 详情查询 | `get_article` 仅按 `article_id` 查询，无 source 条件（`db.py:307-328`） | 需要加白名单过滤，否则详情可绕过隔离 |
| 健康检查 | `count_articles` 是全表 `COUNT(*)`（`db.py:415`、`app.py:255`） | 申报 API 的 health 需按白名单计数 |
| 迁移 | `news_crawler.init_db()` 按 `PRAGMA user_version`（`SCHEMA_VERSION = 8`，`news_crawler.py:56`、`:860`）迁移 | 只能有一个入口执行迁移 |
| 只读连接 | `news_api/db.py` 使用 `file:...?mode=ro`（`db.py:32-47`）；WAL 库仍要求目录可写（建 `-shm`/`-wal`） | 「只读」指连接模式，不是文件系统只读 |

## 3. 目标形态

### 3.1 模块结构

```text
project_application/
├── __init__.py
├── __main__.py   # python -m project_application 入口，转调 cli.main
├── config.py     # 加载 sources.project.json；校验全部站点 listing_type=project_application；导出申报 source 白名单
├── crawler.py    # 申报抓取：复用 news_crawler.run_source / cmd_run 的调度，不重写站点级逻辑
├── api.py        # 只读 API：基于 create_app 的受限参数（enable_jobs=False, migrate=False, sources=白名单）
└── cli.py        # 独立命令行入口：init / test / run
```

职责边界：

- `config.py`：只做「申报专用配置」的加载与校验，内部调用 `load_config` 后断言：
  1. 站点列表非空，且全部为 `project_application`；
  2. 每个 `name` 不得同时出现在 `sources.local.json`（若该文件存在）；
  3. 白名单集合非空。
  任一不满足即拒绝启动（退出码 2），不允许带着空白名单运行。
- `crawler.py`：复用 `news_crawler.run_source` 与 `cmd_run` 的窗口/并发/计数语义（`--days` / `--since` / `--workers` / `--limit-per-source` / `--force`），只额外做配置筛选与白名单导出。实现方式：阶段一把 `cmd_run(args)` 的主体抽为 `run(config_path, db_path, days=None, since=None, workers=None, force=False, limit_per_source=None)`，`cmd_run(args)` 与 `project_application/cli.py` 都调用它——现有 `news_crawler.py:2734` 的 `cmd_run` 只接收 `argparse.Namespace`，不能直接传 `config_path=`。
- `api.py`：调用 `create_app(settings, sources=白名单, enable_jobs=False, migrate=False)`；`create_app` 新增参数均带默认值，保持新闻 API 行为不变。
- `cli.py` / `__main__.py`：提供与现有 crawler 一致的子命令语义，便于运维沿用习惯。

### 3.2 配置

新增 `sources.project.json`（私有，`.gitignore` 逐条显式加入，不用 `sources.*.json` 通配以免误伤示例文件；仓库只留 `sources.project.example.json`）：

```json
{
  "workers": 2,
  "days": 3,
  "timezone": "Asia/Shanghai",
  "delay": 0.5,
  "sources": [
    {
      "name": "example-project",
      "listing_type": "project_application",
      "list_url": "https://example.com/project/",
      "item_xpath": "//ul/li",
      "date_xpath": ".//td[1]",
      "deadline_xpath": ".//td[2]",
      "project_status_xpath": ".//td[3]"
    }
  ]
}
```

加载规则：路径由 `--config` 或 `NEWS_PROJECT_CONFIG` 指定，默认 `sources.project.json`；顶层 `timezone` 继承与站点时区归一沿用 `load_config`。

### 3.3 部署拓扑

```text
docker compose
├── project-crawler    # 定时执行：docker compose run --rm -T project-crawler run --days 3
│                       # 由宿主机 cron / systemd timer 触发（推荐），容器本身无常驻进程
└── project-api        # uvicorn project_application.api:app --port 8010（只读连接）
                        挂载同一个 ./data/news.db，绑定 127.0.0.1
```

- 镜像：复用同一 Dockerfile；`docker/entrypoint.sh` 增加 `project-run` / `project-init` / `project-test` / `project-api` 子命令。**现有 `entrypoint.sh:41` 的 `--port 8000` 与 `docker-compose.yml:62` healthcheck 均硬编码 8000，project-api 分支必须读 `NEWS_PROJECT_API_PORT`（默认 8010）并配置自己的 healthcheck。**
- 挂载：`./sources.project.json:/app/sources.project.json:ro` 与 `./data:/app/data`（两个服务都要）；`sources.project.json` 必须先在宿主机创建（可复制 example），否则 compose 会把缺失的源路径建成目录。
- 环境变量（compose 白名单透传，`docker-compose.yml:41-53` 目前不含这些）：
  - `NEWS_CONFIG=/app/sources.project.json`：`news_api/db.py:59-79` 的 `load_timezones(settings.config_path)` 读它，不指过去会按新闻配置解释申报行时间；
  - `NEWS_DB=/app/data/news.db`；
  - `NEWS_PROJECT_API_PORT=8010`、`NEWS_PROJECT_API_BIND=127.0.0.1`；
  - `NEWS_API_KEY` 透传，`NEWS_REQUIRE_AUTH` 默认设为 `1`（申报数据含主体与材料信息，project-api 默认强制鉴权；未提供 `NEWS_API_KEY` 时业务请求一律 401）。
- 绑定：`NEWS_PROJECT_API_BIND` 只用于 compose 的**宿主侧端口绑定**（默认 `127.0.0.1`，避免未设 `NEWS_API_KEY` 时暴露到局域网）；容器内 uvicorn 固定 `--host 0.0.0.0`（与新闻 API 的 `entrypoint.sh:41` 同口径），healthcheck 用容器内 `http://127.0.0.1:8010/v1/health`。
- 日志：宿主机先 `mkdir -p logs`，用 `docker compose run --rm -T ... >> ./logs/project-crawler.log 2>&1` 落盘（容器销毁后 `docker logs` 不可用；若改用 `/var/log/news` 需先建目录并确认 cron 运行用户可写）。

## 4. 数据与并发设计

### 4.1 共用库的前提

SQLite（WAL）支持多读单写。共用 `data/news.db` 时：

- **只允许一个写进程**：申报抓取只由 `project-crawler` 执行；`project-api` 使用只读连接（`news_api.db` 已是 `file:...?mode=ro`），不提供写接口。**`project-api` 必须禁用 `JobManager`**：`create_app(..., enable_jobs=False)`，否则 `JobManager.start()` 会把新闻 API 正在跑的作业标记失败、清理作业记录，并执行遗留 queued 作业变成第二个写者。
- **迁移单点**：`init_db()` 只由 `project-crawler init`（或 `run` 启动前）执行；`project-api` 传 `migrate=False`，在 `create_app` 的 `migrate=False` 分支内（每个 worker 启动时各执行一次，不放在模块级 import）调用新增的只读校验 `ensure_schema_version(db_path)`：以 `mode=ro` 打开、读取 `PRAGMA user_version`；**仅当 `user_version < SCHEMA_VERSION` 时退出**并提示先跑 `project-init`，`>`（库比镜像新）放行——迁移只加列，旧只读查询对新库兼容。
- **只读 ≠ 只读文件系统**：WAL 库需要目录可写以创建 `-shm`/`-wal`；`./data` 不能以 `:ro` 挂载，容器 rootfs 只读也会导致启动失败。
- **忙等**：沿用 `DB_BUSY_TIMEOUT_MS`（默认 30000）与 WAL；API 只读不受写锁影响。

### 4.2 申报行识别（source 白名单，fail-closed）

`articles` 表没有 `listing_type` 列，申报行与新闻行同表。独立 API 通过「申报 source 集合」过滤：

- 来源：`sources.project.json` 中所有站点的 `name` 列表；
- **fail-closed**：白名单为空或配置缺失时 `config.py` 直接拒绝启动；API 层把 `sources` 当作必填参数，空集合短路为「空结果/404」，**绝不允许 `sources or None` 这类默认不过滤写法**；
- 约束：source 改名必须同步白名单（配置即白名单，避免硬编码）；新增申报站点只改配置，不改代码；
- 唯一性：申报 `name` 与 `sources.local.json` 的站点名不得重复（重复会让新闻抓取按新闻语义 UPSERT 同一 `(source,url)` 并覆盖申报字段）。

### 4.3 隔离方向（单向）

- 申报 API：只返回白名单 source 的文章（列表、详情、来源、统计、健康计数全部限定）；
- 新闻 API：保持现状，不感知申报配置，**仍会返回申报行**；
- 因此说「申报 API 看不到新闻行」成立，反向不成立，验收按单向口径写。

### 4.4 查询层改动清单

以下函数增加可选 `sources: list[str]` 参数（默认 `None` 表示不过滤，保持新闻 API 契约）：

| 函数 | 位置 | 改动 |
| --- | --- | --- |
| `query_articles` | `news_api/db.py:200-202` | `WHERE source IN (...)`；空集合直接返回空页 |
| `get_article` | `news_api/db.py:307-328` | `WHERE article_id = ? AND source IN (...)`；空集合直接返回 None → 404 |
| `list_sources` | `news_api/db.py:335-354` | `GROUP BY source` 与两个相关子查询都加 `source IN (...)` |
| `stats` | `news_api/db.py:376-391` | 四条查询（含 `COUNT(DISTINCT source)` 与最新行 `:384-387`）都加过滤 |
| `count_articles` | `news_api/db.py:415` | health 计数按白名单过滤（否则返回全库文章数） |

参数校验放在 `project_application/api.py`，避免影响现有 API 契约。

## 5. 接口设计

### 5.1 CLI

```bash
# 初始化（唯一执行迁移的入口）
python -m project_application init --config sources.project.json --db /app/data/news.db
# 列表解析自检
python -m project_application test --config sources.project.json --limit 2
# 抓取
python -m project_application run --config sources.project.json --days 3
```

`__main__.py` 转调 `cli.main`；参数语义与 `news_crawler.py` 保持一致（`--days` / `--since` / `--workers` / `--limit-per-source` / `--force`）。

### 5.2 HTTP API（只读）

复用 `/v1` 契约，去掉作业接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/v1/articles` | 申报文章分页，强制限定 source 白名单；请求的 `source` 参数不在白名单时返回 400 |
| GET | `/v1/articles/{article_id}` | 申报文章详情（白名单外返回 404，含新闻行的 article_id） |
| GET | `/v1/sources` | 申报站点统计（仅白名单内、有数据的 source） |
| GET | `/v1/stats` | 申报范围统计 |
| GET | `/v1/health` | 健康检查（articles 计数按白名单） |

`/v1/jobs`、`/v1/jobs/{job_id}` 不注册（404）；`/docs`、`/openapi.json` 保留。鉴权沿用 `NEWS_API_KEY` / `NEWS_REQUIRE_AUTH`，project-api 默认 `NEWS_REQUIRE_AUTH=1`。

## 6. 分阶段实施

### 阶段一：模块与入口

- 新增 `project_application/` 包（含 `__main__.py`）与 `sources.project.example.json`；
- `config.py` 校验：全部 `project_application`、白名单非空、name 不与 `sources.local.json` 重叠；
- `cli.py` 实现 init/test/run，内部调用 `news_crawler` 现有函数（`cmd_run` / `run_source`）；
- 同步 `pyproject.toml` 的 `[tool.mypy] files` 加入 `project_application`；
- 验收：申报配置可跑通列表解析与单站点抓取；新闻配置误入、空白名单、与新闻源重名三种情况均启动即报错。

### 阶段二：部署

- `docker/entrypoint.sh` 增加 project 子命令（`project-api` 读 `NEWS_PROJECT_API_PORT`，修正 8000 硬编码）；
- `docker-compose.yml` 增加 `project-crawler` 与 `project-api`（8010，绑定 127.0.0.1，独立 healthcheck），挂载 `sources.project.json` 与 `./data`，透传 `NEWS_CONFIG` / `NEWS_DB` / `NEWS_PROJECT_API_*` / `NEWS_API_KEY`；
- 验收：两个容器可同时运行；`project-api` 只读连接、无写锁错误；healthcheck 走 8010。

### 阶段三：数据与并发

- `create_app` 增加 `sources` / `enable_jobs` / `migrate` 参数（默认值保持新闻行为）；实现注意：`enable_jobs=False` 时 `manager` 不创建，lifespan 末尾 `manager.shutdown()` 必须条件化，否则启动 `AttributeError`；`migrate=False` 时跳过 `Path(db_path).parent.mkdir` 与 `init_db`，改调 `ensure_schema_version`；
- `news_api/db.py` 按 §4.4 完整清单加过滤；
- 新增 `ensure_schema_version(db_path)` 只读校验，`project-api` 启动调用；
- 验收：申报 API 查不到新闻行（列表/详情/来源/统计/health）；新闻 API 行为零变化（回归全绿）；`/v1/jobs`、`/v1/jobs/{job_id}` 404。

### 阶段四：验证与上线

- 回归：`python -X utf8 -m unittest discover -s regression -t . -p 'test_*.py'`；
- API 冒烟：扩展 `api_smoke.py` 覆盖申报白名单、详情 404、health 计数、`create_app` 默认参数兼容；
- 上线演练：小批量抓取 → 申报 API 核对 → 定时任务接入。

## 7. 风险与开放问题

| 风险 | 说明 | 缓解 |
| --- | --- | --- |
| 共用库写竞争 | 新闻 API 的 `/v1/jobs` 已能触发抓取；若申报 crawler 同时跑，仍是两写者 | 申报只读 API 不暴露 jobs；生产上错峰执行新闻与申报抓取（或统一由一个写队列串行） |
| 迁移竞争 | 新闻 API 启动也会调用 `init_db()` | 生产上固定先执行 `project-init`；`project-api` 只校验版本，不迁移 |
| source 白名单漂移 | 申报站点改名后 API 查不到数据 | 配置即白名单；上线检查清单加入 source 一致性核对 |
| source 重名 | 同一 name 同时出现在新闻与申报配置，UPSERT 会互相覆盖字段 | `config.py` 启动硬校验（阶段一） |
| 打包登记 | `pyproject.toml` 的 mypy files 未含新包；hatch 打包未显式声明 packages | 阶段一同步 mypy files；如走 wheel 分发再核实 hatch 配置 |
| 配置分叉 | `sources.local.json` 与 `sources.project.json` 可能重复维护 | 申报站点只放 project 配置；新闻配置不写申报站点 |

## 8. 验收标准

1. `python -m project_application run` 只抓申报站点，入库行可被申报 API 查到；新闻 API 行为与现状一致（含仍可返回申报行）。
2. `project-api` 列表、详情、`/v1/sources`、`/v1/stats`、`/v1/health` 全部只统计/返回白名单 source；用任一新闻行 `article_id` 调详情返回 404；`/v1/jobs` 返回 404。
3. 白名单为空或配置缺失时 `project-api` 拒绝启动；新闻/申报 source 重名时 `project-crawler` 拒绝启动。
4. 两个容器同时运行 24 小时无 `database is locked`；`project-api` 启动不执行迁移、不改变 `crawl_jobs`。
5. 全量回归与 `api_smoke.py` 通过；`create_app` 新参数默认值保持新闻 API 兼容。
